# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Fast single-pass Turkish pronunciation preprocessor with:
# 1. Per-voice & common isolated NVDA live dictionaries (/static/netses_nvda/)
# 2. Built-in fallback lexicon (data/pronunciation_tr.tsv)
# 3. Local-only user overrides (user_pronunciation.tsv) & disabled words (disabled_words.txt)
# 4. Automatic handling of NVDA's builtin.dic CamelCase splitting (e.g. "YouTube" -> "You Tube").

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set, Tuple

from . import liveDictionary
from . import voiceCatalog

SOURCE_USER = "user"
SOURCE_LIVE = "live"
SOURCE_COMMON = "common"
SOURCE_BUILTIN = "builtin"
SCOPE_ALL = "*"
_PASSTHROUGH = "\x00PASSTHROUGH"

_lock = threading.Lock()
_cached_processors: Dict[str, Tuple[Tuple[Tuple[int, int], ...], float, "PronunciationProcessor"]] = {}
_SIG_CHECK_INTERVAL_S = 0.25

# Mirrors NVDA's builtin.dic splitting rules so CamelCase keys match even after NVDA splits them.
_NVDA_BUILTIN_SPLIT_1 = re.compile(r"(?<=[a-z])(?=[A-Z])")
_NVDA_BUILTIN_SPLIT_2 = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_NVDA_BUILTIN_SPLIT_3 = re.compile(r"(?<=[^\W\d])(?=\d)", re.UNICODE)
_DOT_COM_RE = re.compile(r"(?<=\.)com(?![^\W\d_])", re.IGNORECASE | re.UNICODE)
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)

# Context-aware Turkish measurement/unit abbreviations expanded ONLY when preceded by a digit.
# Prevents collisions like "30 sn" -> "30 sayın" (from sn=sayın) and "100 w" -> "100 dabılyu"
# (from w=dabılyu), handles NVDA builtin.dic splits ("100 m 2", "5000 m Ah", "5 k Wh"),
# and fills gaps that NetOkurTts.dll does not expand natively ("1 gr" -> "1 ge re", "1 lt" -> "1 le te").
_DIGIT_UNITS: Dict[str, str] = {
	"km/sa": "kilometre bölü saat",
	"km/s": "kilometre bölü saat",
	"kwh": "kilovat saat",
	"mah": "miliamper saat",
	"kcal": "kilokalori",
	"gbps": "gigabit",
	"cm2": "santimetrekare",
	"cm3": "santimetreküp",
	"mm2": "milimetrekare",
	"km2": "kilometrekare",
	"m2": "metrekare",
	"m3": "metreküp",
	"cal": "kalori",
	"gr": "gram",
	"lt": "litre",
	"cl": "santilitre",
	"dl": "desilitre",
	"sn": "saniye",
	"dk": "dakika",
	"sa": "saat",
	"kr": "kuruş",
	"usd": "dolar",
	"eur": "avro",
	"gbp": "sterlin",
	"ad": "adet",
	"w": "vat",
	"v": "volt",
}
_DIGIT_UNIT_RE = re.compile(
	r"(?<=\d)[ \t]*(km/sa|km/s|k[ \t]*wh|m[ \t]*ah|kcal|gbps|cm[ \t]*2|cm[ \t]*3|mm[ \t]*2|km[ \t]*2|m[ \t]*2|m[ \t]*3|cal|gr|lt|cl|dl|sn|dk|sa|kr|usd|eur|gbp|ad\.|w|v)(?:\.(?!\d))?(?![^\W_])",
	re.IGNORECASE | re.UNICODE,
)

# Shield lowercase tokens matching word_lexicon.tsv 'D' day-name rules (Ct/Cu/Pa/Pe/Pt/Sa/Ça).
# NetOkurTts.dll's WordLexicon::ApplyDayRules is case-insensitive and otherwise turns "pe" inside
# 144 spelled acronyms (e.g. "pe de fe", "a pe ka", "je pe ge", "ve pe ne") into "Perşembe"!
# FrontEnd.cpp drops '\'' before Phonemize(), so "p'e" synthesizes identically to "p" ("pe").
_ENGINE_DAY_LOWER_RE = re.compile(r"(?<![^\W\d_])(ct|cu|pa|pe|pt|sa|ça)(?![^\W\d_])", re.UNICODE)
_ENGINE_DAY_SAFE = {
	"ct": "ce te",
	"cu": "c'u",
	"pa": "p'a",
	"pe": "p'e",
	"pt": "p'e te",
	"sa": "s'a",
	"ça": "ç'a",
}

# Raw literal mode neutralizers for NetOkurTts.dll's hardcoded TurkishTextRules.cpp patterns
# (29 unit suffixes + TL/TRY + 26 abbreviations + T.C.). Inserted '\u200b' is dropped silently
# by Phonemize.cpp, and '\'' is dropped silently by FrontEnd.cpp before synthesis.
_ENGINE_UNIT_NEUTRALIZE_RE = re.compile(
	r"(?<![^\W\d_])(\d+(?:[.,]\d+)*)\s*(km/sa|km/h|m/s|kwh|mhz|ghz|khz|m²|m³|m2|m3|km|cm|mm|kg|mg|ml|kw|hz|gb|mb|kb|tb|sn|dk|tl|try|w|g|l|m)(?![^\W_])",
	re.IGNORECASE | re.UNICODE,
)
# Strictly in raw literal mode: prevent NetOkurTts.dll's hardcoded date, dot-clock-time, and
# number-range rules from turning version/dotted numbers like "2.3.10" into "2 mart 10",
# "2.10" / "3.14" into "2 10" / "3 14" (swallowing "nokta"), or "355-654" / "2026-12-29"
# into "355 ile 654" / "29 aralık 2026".
_ENGINE_RAW_DATE_RE = re.compile(
	r"(?<![\d.,/])(\d{1,2})([./])(\d{1,2})([./])(\d{4}|\d{2})(?!\d|[.,]\d)"
)
_ENGINE_RAW_DOT_TIME_RE = re.compile(
	r"(?<![^\W_]|[\d.])([01]?\d|2[0-3])\.([0-5]\d)(?!\d|\.\d)",
	re.UNICODE,
)
_ENGINE_RAW_DIGIT_HYPHEN_RE = re.compile(r"(?<=\d)(?:[-–—]+|[ \t]+[-–—]+[ \t]+)(?=\d)")
_ENGINE_RAW_ABBREV_MAP: Dict[str, str] = {
	"ltd. şti.": "le te de ş'ti",
	"prof. dr.": "p'rof de re",
	"doç. dr.": "d'oç de re",
	"op. dr.": "o'p de re",
	"a.ş.": "a şe",
	"tübitak": "t'übitak",
	"tüik": "t'üik",
	"tbmm": "te be me me",
	"yök": "y'ök",
	"prof.": "p'rof",
	"doç.": "d'oç",
	"dr.": "de re",
	"uzm.": "u ze me",
	"av.": "a'v",
	"bkz.": "be ke ze",
	"cad.": "c'ad",
	"bulv.": "b'ulv",
	"mah.": "m'ah",
	"sok.": "s'ok",
	"apt.": "a'pt",
	"ltd.": "le te de",
	"şti.": "ş'ti",
	"vb.": "ve be",
	"vd.": "ve de",
	"vs.": "ve se",
	"no.": "n'o",
	"sf.": "se fe",
}
_ENGINE_RAW_ABBREV_RE = re.compile(
	r"(?<![^\W_])(?:"
	+ "|".join(
		re.escape(k).replace(r"\ ", r"\s+") + (r"(?![^\W_])" if k[-1].isalnum() else "")
		for k in sorted(_ENGINE_RAW_ABBREV_MAP.keys(), key=len, reverse=True)
	)
	+ r"|t\.\s*c\.|t\.\s*c(?![^\W_]))",
	re.IGNORECASE | re.UNICODE,
)

# Acoustic diphone-selection fixes for the 16 kHz Sestek Gül voice family.
# Visible and disableable in Dictionary Manager; active even in raw literal mode unless disabled.
# Note: gul_premium (HD 3.0) already reads gazete, izliyorum, and kipini cleanly without splitting.
_GUL_FAMILY_VOICE_IDS = frozenset({"gul16k", "klasik_gul", "gul_plus"})
_GUL_ACOUSTIC_VOICE_ID = "gul16k"
_GUL_FAMILY_ACOUSTIC_DEFAULTS: Dict[str, Tuple[str, str]] = {
	"pardösü": ("pardösü", "par dösü"),
	"izliyorum": ("izliyorum", "iz liyorum"),
	"gazete": ("gazete", "gaze te"),
}
_GUL16K_ONLY_ACOUSTIC_DEFAULTS: Dict[str, Tuple[str, str]] = {
	"kip": ("kip", "kkip"),
}
_GUL_ACOUSTIC_DEFAULTS: Dict[str, Tuple[str, str]] = {
	**_GUL_FAMILY_ACOUSTIC_DEFAULTS,
	**_GUL16K_ONLY_ACOUSTIC_DEFAULTS,
}
_GUL_PARDOSU_RE = re.compile(r"(?<![^\W\d_])[pP][aA][rR][dD][öÖ][sS][üÜ]", re.UNICODE)
_GUL_IZLIYORUM_RE = re.compile(r"(?<![^\W\d_])[iİI][zZ][lL][iİ][yY][oO][rR][uU][mM](?![^\W\d_])", re.UNICODE)
_GUL_GAZETE_RE = re.compile(r"(?<![^\W\d_])[gG][aA][zZ][eE][tT][eE](?![^\W\d_])", re.UNICODE)
_GUL_KIP_RE = re.compile(
	r"(?<![^\W\d_])[kK][iİ][pP](?=(?![^\W\d_])|[eE](?![^\W\d_])|[iİ](?:(?![^\W\d_])|[nNmMyYdDsS])|[lL][eEiİ]|[tT][eEiİ]|[sS][eEiİ]|[mM][iİ]|[kK][eE])",
	re.UNICODE,
)

# Core single-letter names and Turkish-spelled acronyms kept active across all voices and modes
# (including dictionary-off and raw literal mode) unless explicitly disabled or overridden in
# Dictionary Manager. Avoids NetOkurTts.dll's raw fallbacks ("çift ve", "kü", "nvda", "ocır").
_ALWAYS_ON_WORDS: Dict[str, Tuple[str, str]] = {
	"w": ("w", "dabılyu"),
	"q": ("q", "kyu"),
	"x": ("x", "iks"),
	"nvda": ("NVDA", "ne ve de a"),
	"ocr": ("OCR", "o ce re"),
}

# Turkish circumflex vowels: NetOkurTts.dll's LetterNameOf/Phonemize otherwise reads them
# identically to plain a/i/u. Announced as "düzeltme işaretli a/i/u" in character mode and
# when appearing as isolated single letters (all voices and modes, including raw literal mode),
# unless disabled or overridden locally. Words like "hâlâ", "kâğıt", "resmî", "sükûnet" are untouched.
_CIRCUMFLEX_LETTER_NAMES: Dict[str, str] = {
	"â": "düzeltme işaretli a",
	"î": "düzeltme işaretli i",
	"û": "düzeltme işaretli u",
}
_CIRCUMFLEX_CHARS = frozenset("âÂîÎûÛ")
_STANDALONE_CIRCUMFLEX_RE = re.compile(r"(?<![^\W\d_])([âÂîÎûÛ])(?![^\W\d_])", re.UNICODE)
# Boundary between consecutive 'o'/'O' letters (used only when default dictionary is disabled
# or raw literal mode is active, so voices with very short 'oo' transitions clearly articulate
# both 'o' vowels without inserting extra silence).
_DOUBLE_O_BOUNDARY_RE = re.compile(r"(?<=[oO])(?=[oO])")
# Strictly in raw literal mode: hyphen and apostrophe separation helpers.
# Hyphens/dashes (-, –, —) strictly between two letters are converted to a space first because
# NetOkurTts.dll strips them silently and glues adjacent words ("ev-de" == "evde",
# "e-posta" == "eposta", "Ankara-İstanbul" == "Ankaraİstanbul"). Hyphens/dashes between two
# numbers ("355-654", "10-20", "20-3", "2026-12-29") are converted to ", " so NetOkurTts.dll
# neither inserts "ile" ("355 ile 654") nor expands ISO dates, while keeping adjacent numbers
# like "20-3" acoustically distinct from "23". Negative numbers ("-5"), standalone dashes
# ("-Kur'an", "Kur'an-"), and mixed tokens ("16-bit", "UTF-8") remain untouched.
# Apostrophes:
# 1. Single consonant after an apostrophe (following vowel OR consonant): "Hoca'm" -> "Hoca m",
#    "lugati't-türk" -> "lugati t türk", "book's" -> "book s", "don't" -> "don t".
# 2. Leading single letter before an apostrophe:
#    - Single consonant uses '\u200b' ("N'olur" -> "N\u200bolur", "n'için" -> "n\u200biçin",
#      "n'ola" -> "n\u200bola", "m'ola" -> "m\u200bola"), which triggers NetOkurTts.dll's short,
#      unstressed letter-name reading so "N'olur" stays clearly distinct from both merged
#      "Nolur" and spaced "Ne olur" across all speeds and voices.
#    - Single vowel keeps a space ("o'clock" -> "o clock", "a'dan" -> "a dan") because '\u200b'
#      after a vowel is either ignored or drops the vowel inside NetOkurTts.dll.
# 3. Mid-word apostrophe: lowercase words always split consistently ("ab'da" -> "ab da",
#    "ev'e" -> "ev e", "kel'im" -> "kel im"). Capitalized words preserve Turkish proper nouns +
#    standard inflectional suffixes ("Ahmet'i", "Ömer'i", "Ali'ye", "Ankara'da", "Türkiye'nin",
#    "Kur'an'da" -> "Kur an'da"), while still splitting non-suffix tails ("San'at") and known
#    Ottoman/Arabic ayın/hemze pairs ("Kur'an", "Kıt'a", "Neş'e").
_TR_CONS_LOWER = frozenset("bcçdfgğhjklmnprsştvyzqwx")
_RAW_HYPHEN_RE = re.compile(
	r"(?<=[A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû])[-–—]+(?=[A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû])",
	re.UNICODE,
)
_RAW_APOS_WORD_RE = re.compile(
	r"(?<![^\W\d_])([A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû]+(?:['’][A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû]+)+)(?![^\W\d_])",
	re.UNICODE,
)
_RAW_APOS_SPLIT_RE = re.compile(r"(['’])")
# Known Ottoman/Arabic ayın/hemze pairs whose tail looks like a Turkish suffix or is commonly written with '.
_RAW_APOS_MIDWORD_ALLOW = frozenset({
	("kur", "an"), ("kur", "a"),
	("kıt", "a"), ("neş", "e"), ("neş", "et"), ("def", "a"), ("def", "aten"),
	("kat", "i"), ("kat", "iyen"), ("şer", "i"), ("şer", "iye"), ("şer", "an"),
	("cüz", "i"), ("cüz", "iyat"), ("mer", "a"), ("mer", "i"), ("mer", "iyet"),
	("tel", "in"), ("te", "min"), ("te", "sir"), ("te", "lif"), ("te", "kit"), ("te", "sis"), ("te", "vil"),
	("ta", "lim"), ("ta", "dil"), ("ta", "yin"), ("ta", "mir"), ("ta", "un"), ("ta", "am"),
	("san", "at"), ("sa", "at"), ("sa", "di"), ("ca", "iz"), ("da", "im"),
	("mes", "ut"), ("mes", "ele"), ("mes", "ul"), ("cür", "et"), ("sür", "at"), ("vüs", "at"), ("bid", "at"),
	("hey", "et"), ("mel", "un"), ("me", "lun"), ("meb", "us"), ("me", "mur"), ("me", "zun"), ("me", "yus"), ("me", "sul"), ("me", "al"), ("me", "va"),
	("ma", "lum"), ("ma", "kul"), ("ma", "ruf"), ("ma", "zi"), ("ma", "sum"), ("ma", "zur"), ("ma", "na"), ("ma", "un"),
	("ra", "na"), ("ref", "et"), ("ken", "an"), ("cüm", "a"), ("rük", "u"), ("ye", "is"), ("is", "af"), ("bi", "at"),
	("cem", "iyet"), ("cem", "an"), ("tab", "iyet"), ("tab", "an"), ("mir", "at"), ("müş", "ir"), ("meş", "ale"), ("meş", "um"), ("la", "net"),
	("rü", "ya"), ("ru", "ya"), ("su", "al"), ("fu", "at"), ("in", "am"), ("ih", "ya"),
})
# Fixed-slot (non-backtracking) Turkish inflectional suffix matcher for proper-noun protection.
_TR_PROPER_SUFFIX_RE = re.compile(
	r"^(?:"
	r"(?:c[ıiuü](?:ğ[ıiuüae](?:m(?:[ıiuü]z)?|n(?:[ıiuü]z)?)?|k(?:l[ae]r)?))?"
	r"(?:l[ıiuü]|s[ıiuü]z|l[ıiuü]k|l[ıiuü]ğ[ıiuüae])?"
	r"(?:l[ae]r)?"
	r"(?:[ıiuü]m[ıiuü]z|[ıiuü]n[ıiuü]z|m[ıiuü]z|n[ıiuü]z|[ıiuü]m|s[ıiuü]|n)?"
	r"(?:n?[ıiuü]n|n?[dt][ae]n|n?[dt][ae]ki(?:l[ae]r)?(?:n?[ıiuü]n|n?[dt][ae]n|n?[dt][ae]|y?[ıiuüae])?|n?[dt][ae]|y?l[ae]|[cç][ae]|y?[ıiuüae]|ki(?:l[ae]r)?)?"
	r"(?:[dt][ıiuü]r|y?m[ıiuü]ş|y?[dt][ıiuü](?:m|n|k|n[ıiuü]z)?|y?s[ae](?:m|n|k|n[ıiuü]z)?|y?ken|y?[ıiuü]m|y?[ıiuü]z|s[ıiuü]n(?:[ıiuü]z)?)?"
	r")$"
)

# Turkish/English safe lowercasing (avoids Python's "İ".lower() -> "i\u0307" 2-char quirk).
_LOWER_TRANS = str.maketrans(
	{
		"İ": "i",
		"I": "i",
		"Ç": "ç",
		"Ğ": "ğ",
		"Ö": "ö",
		"Ş": "ş",
		"Ü": "ü",
		"Â": "â",
		"Î": "î",
		"Û": "û",
		**{chr(c): chr(c + 32) for c in range(ord("A"), ord("Z") + 1) if c != ord("I")},
	}
)
_TR_LOWER_I_TRANS = str.maketrans(
	{
		"İ": "i",
		"I": "ı",
		"Ç": "ç",
		"Ğ": "ğ",
		"Ö": "ö",
		"Ş": "ş",
		"Ü": "ü",
		"Â": "â",
		"Î": "î",
		"Û": "û",
		**{chr(c): chr(c + 32) for c in range(ord("A"), ord("Z") + 1) if c != ord("I")},
	}
)


def _normalize_raw_apostrophes(text: str) -> str:
	"""Separate apostrophes in raw literal mode while keeping capitalized Turkish proper-noun suffixes intact."""

	def _repl(match: re.Match) -> str:
		tokens = _RAW_APOS_SPLIT_RE.split(match.group(1))
		is_capitalized = bool(tokens[0]) and tokens[0][0].isupper()
		out_parts = [tokens[0]]
		for idx in range(0, len(tokens) - 2, 2):
			left = tokens[idx]
			sep = tokens[idx + 1]
			right = tokens[idx + 2]
			l_low = left.translate(_TR_LOWER_I_TRANS)
			r_low = right.translate(_TR_LOWER_I_TRANS)
			is_single_cons = len(r_low) == 1 and r_low in _TR_CONS_LOWER
			is_leading_single = idx == 0 and len(l_low) == 1
			is_midword_split = False
			if not is_single_cons and not is_leading_single and len(l_low) >= 2 and len(r_low) >= 1:
				if not is_capitalized:
					is_midword_split = True
				elif (l_low, r_low) in _RAW_APOS_MIDWORD_ALLOW:
					is_midword_split = True
				elif len(r_low) > 18 or not _TR_PROPER_SUFFIX_RE.match(r_low):
					is_midword_split = True
			if is_single_cons or is_midword_split:
				out_parts.append(" ")
			elif is_leading_single:
				out_parts.append("\u200b" if l_low in _TR_CONS_LOWER else " ")
			else:
				out_parts.append(sep)
			out_parts.append(right)
		return "".join(out_parts)

	return _RAW_APOS_WORD_RE.sub(_repl, text)


@dataclass(frozen=True)
class DictEntryRow:
	key: str
	display_key: str
	spoken: str
	source: str
	disabled: bool
	default_spoken: str
	default_source: str
	is_phrase: bool
	disabled_all: bool = False
	disabled_voices: Tuple[str, ...] = ()


def _ascii_lower(text: str) -> str:
	"""ASCII/Turkish-safe lowercase (maps both ASCII I and Turkish İ to 'i')."""
	return text.translate(_LOWER_TRANS).replace("\u0307", "")


def _tr_lower(text: str) -> str:
	"""Turkish-locale lowercase (maps ASCII I -> 'ı', İ -> 'i') for lookup fallback."""
	return text.translate(_TR_LOWER_I_TRANS).replace("\u0307", "")


def normalize_key(text: str) -> str:
	return " ".join(_ascii_lower((text or "").strip()).split())


def _nvda_builtin_split(text: str) -> str:
	s = _NVDA_BUILTIN_SPLIT_1.sub(" ", text)
	s = _NVDA_BUILTIN_SPLIT_2.sub(" ", s)
	s = _NVDA_BUILTIN_SPLIT_3.sub(" ", s)
	return " ".join(s.split())


def split_variants(raw_key: str) -> List[str]:
	base = normalize_key(raw_key)
	if not base:
		return []
	out = [base]
	split = normalize_key(_nvda_builtin_split(raw_key))
	if split and split != base:
		out.append(split)
	return out


def _get_builtin_lexicon_path() -> str:
	base = os.path.dirname(os.path.abspath(__file__))
	return os.path.join(base, "data", "pronunciation_tr.tsv")


def get_user_lexicon_path() -> str:
	return os.path.join(voiceCatalog.get_data_dir(), "user_pronunciation.tsv")


def get_disabled_words_path() -> str:
	return os.path.join(voiceCatalog.get_data_dir(), "disabled_words.txt")


def _load_tsv_canonical(path: str) -> Dict[str, Tuple[str, str]]:
	"""Return norm_key -> (display_key, spoken) without expanding CamelCase aliases."""
	entries: Dict[str, Tuple[str, str]] = {}
	if not os.path.isfile(path):
		return entries
	try:
		with open(path, "r", encoding="utf-8-sig") as f:
			for raw in f:
				line = raw.strip()
				if not line or line.startswith("#") or "\t" not in line:
					continue
				raw_key, spoken = line.split("\t", 1)
				raw_key = " ".join(raw_key.strip().split())
				spoken = " ".join(spoken.strip().split())
				if not raw_key or not spoken:
					continue
				norm = normalize_key(raw_key)
				if norm:
					entries[norm] = (raw_key, spoken)
	except OSError:
		pass
	return entries


def _write_user_tsv(entries: Dict[str, Tuple[str, str]]) -> None:
	path = get_user_lexicon_path()
	tmp = path + ".tmp"
	lines = [
		"# Net Ses TTS - Personal Pronunciation Dictionary (local only)",
		"# Format: word_or_phrase<TAB>spoken_text",
	]
	for norm in sorted(entries.keys()):
		disp, spoken = entries[norm]
		disp_clean = disp.replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()
		spoken_clean = spoken.replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()
		if disp_clean and spoken_clean:
			lines.append(f"{disp_clean}\t{spoken_clean}")
	with open(tmp, "w", encoding="utf-8", newline="\n") as f:
		f.write("\n".join(lines) + "\n")
	os.replace(tmp, path)


def load_user_entries() -> Dict[str, Tuple[str, str]]:
	return _load_tsv_canonical(get_user_lexicon_path())


def upsert_user_entry(raw_key: str, spoken: str) -> str:
	"""Add or update a local-only personal pronunciation rule; re-enables it if disabled."""
	disp = " ".join((raw_key or "").strip().split())
	val = " ".join((spoken or "").strip().split())
	norm = normalize_key(disp)
	if not norm or not val:
		raise ValueError("Both word and pronunciation must be non-empty")
	entries = load_user_entries()
	entries[norm] = (disp, val)
	_write_user_tsv(entries)
	# Automatically un-disable across all voices so an explicit edit takes immediate effect.
	dmap = load_disabled_map()
	targets = set(split_variants(disp))
	changed_disabled = False
	for scope in list(dmap.keys()):
		before = len(dmap[scope])
		dmap[scope].difference_update(targets)
		if len(dmap[scope]) != before:
			changed_disabled = True
		if not dmap[scope]:
			del dmap[scope]
	if changed_disabled:
		_write_disabled_map(dmap)
	invalidate_cache()
	return norm


def delete_user_entry(raw_key: str) -> bool:
	norm = normalize_key(raw_key)
	if not norm:
		return False
	entries = load_user_entries()
	if norm not in entries:
		return False
	del entries[norm]
	_write_user_tsv(entries)
	invalidate_cache()
	return True


def load_disabled_map() -> Dict[str, Set[str]]:
	"""
	Load disabled entries keyed by scope:
	  - '*' (SCOPE_ALL): disabled for all voices (plain line 'key' or '*\\tkey').
	  - '<voice_id>': disabled only for that voice ('<voice_id>\\tkey').
	"""
	path = get_disabled_words_path()
	dmap: Dict[str, Set[str]] = {}
	if not os.path.isfile(path):
		return dmap
	try:
		with open(path, "r", encoding="utf-8-sig") as f:
			for raw in f:
				line = raw.strip()
				if not line or line.startswith("#"):
					continue
				if "\t" in line:
					raw_scope, raw_key = line.split("\t", 1)
					scope = raw_scope.strip().lower() or SCOPE_ALL
				else:
					scope = SCOPE_ALL
					raw_key = line
				norm = normalize_key(raw_key)
				if norm:
					dmap.setdefault(scope, set()).add(norm)
	except OSError:
		pass
	return dmap


def _write_disabled_map(dmap: Dict[str, Iterable[str]]) -> None:
	path = get_disabled_words_path()
	tmp = path + ".tmp"
	lines = [
		"# Net Ses TTS - Disabled pronunciation entries (local only; spoken literally)",
		"# Format: word_or_phrase (all voices) OR voice_id<TAB>word_or_phrase",
	]
	global_keys = sorted({normalize_key(x) for x in dmap.get(SCOPE_ALL, ()) if normalize_key(x)})
	for k in global_keys:
		lines.append(k)
	for scope in sorted(s for s in dmap.keys() if s != SCOPE_ALL):
		clean_scope = scope.strip().lower()
		if not clean_scope:
			continue
		for k in sorted({normalize_key(x) for x in dmap[scope] if normalize_key(x)}):
			if k not in global_keys:
				lines.append(f"{clean_scope}\t{k}")
	with open(tmp, "w", encoding="utf-8", newline="\n") as f:
		f.write("\n".join(lines) + "\n")
	os.replace(tmp, path)


def load_disabled_keys(voice_id: Optional[str] = None) -> Set[str]:
	"""Return disabled normalized keys effective for voice_id (or global-only when voice_id is None)."""
	dmap = load_disabled_map()
	keys = set(dmap.get(SCOPE_ALL, ()))
	if voice_id:
		vid = voice_id.strip().lower()
		if vid and vid != SCOPE_ALL:
			keys.update(dmap.get(vid, ()))
	return keys


def _write_disabled_keys(keys: Iterable[str]) -> None:
	_write_disabled_map({SCOPE_ALL: set(keys)})


def _collect_targets(raw_key: str, alias_keys: Optional[Iterable[str]] = None) -> Set[str]:
	targets = set(split_variants(raw_key))
	if alias_keys:
		for ak in alias_keys:
			targets.update(split_variants(ak))
	return targets


def set_word_disabled_voices(
	raw_key: str,
	disabled_voices: Optional[Iterable[str]] = None,
	all_voices: bool = False,
	alias_keys: Optional[Iterable[str]] = None,
	known_voice_ids: Optional[Iterable[str]] = None,
) -> None:
	"""Set exact per-voice (or all-voice) disabled status for a word/phrase locally."""
	targets = _collect_targets(raw_key, alias_keys)
	if not targets:
		return
	dmap = load_disabled_map()
	for scope in list(dmap.keys()):
		dmap[scope].difference_update(targets)
		if not dmap[scope]:
			del dmap[scope]

	selected = {v.strip().lower() for v in (disabled_voices or ()) if v and v.strip().lower() != SCOPE_ALL}
	known = {v.strip().lower() for v in (known_voice_ids or ()) if v and v.strip().lower() != SCOPE_ALL}
	if all_voices or (known and selected >= known):
		dmap.setdefault(SCOPE_ALL, set()).update(targets)
	else:
		for vid in selected:
			dmap.setdefault(vid, set()).update(targets)

	_write_disabled_map(dmap)
	invalidate_cache()


def set_word_disabled(
	raw_key: str,
	disabled: bool,
	alias_keys: Optional[Iterable[str]] = None,
	voice_id: Optional[str] = None,
	known_voice_ids: Optional[Iterable[str]] = None,
) -> None:
	"""Disable (speak literally) or re-enable a word/phrase locally (all voices when voice_id is None)."""
	targets = _collect_targets(raw_key, alias_keys)
	if not targets:
		return
	vid = (voice_id or "").strip().lower()
	if not vid or vid == SCOPE_ALL:
		set_word_disabled_voices(raw_key, disabled_voices=(), all_voices=bool(disabled), alias_keys=alias_keys)
		return

	all_ids = [v.strip().lower() for v in (known_voice_ids or liveDictionary.KNOWN_VOICE_IDS) if v and v.strip()]
	if vid not in all_ids:
		all_ids.append(vid)
	dmap = load_disabled_map()
	was_all = bool(dmap.get(SCOPE_ALL, set()) & targets)
	current_voices: Set[str] = set(all_ids) if was_all else {
		s for s, ks in dmap.items() if s != SCOPE_ALL and (ks & targets)
	}
	if disabled:
		current_voices.add(vid)
	else:
		current_voices.discard(vid)
	set_word_disabled_voices(
		raw_key,
		disabled_voices=current_voices,
		all_voices=False,
		alias_keys=alias_keys,
		known_voice_ids=all_ids,
	)


def clear_disabled_keys() -> None:
	_write_disabled_map({})
	invalidate_cache()


def _is_simple_word(key: str) -> bool:
	"""True if key is a single alphanumeric word without whitespace, underscore, or punctuation."""
	if not key or " " in key or "_" in key or key.isdigit():
		return False
	return key.isalnum()


_END_ALNUM = "\x00A"
_END_OTHER = "\x00O"


def _escape_char_class(ch: str) -> str:
	if ch in ("\\", "-", "]", "[", "^"):
		return "\\" + ch
	return ch


def _build_trie_regex(keys: Iterable[str]) -> str:
	"""
	Compile normalized lowercase keys into a single greedy-longest regex trie.
	Spaces match '\\s+', and alphanumeric-ending keys emit '(?![^\\W_])' right at the leaf
	so longer keys (e.g. 'google play store' or 'add-on+') always beat shorter prefixes.
	"""
	root: dict = {}
	for k in keys:
		if not k:
			continue
		node = root
		for ch in k:
			node = node.setdefault(ch, {})
		node[_END_ALNUM if k[-1].isalnum() else _END_OTHER] = True

	def emit(node: dict) -> str:
		end_alnum = _END_ALNUM in node
		end_other = _END_OTHER in node
		child_keys = sorted(c for c in node.keys() if c not in (_END_ALNUM, _END_OTHER))
		alts: List[str] = []
		single_alnum: List[str] = []
		single_other: List[str] = []

		for ch in child_keys:
			child = node[ch]
			has_grand = any(gc not in (_END_ALNUM, _END_OTHER) for gc in child)
			if not has_grand and ch != " ":
				c_alnum = _END_ALNUM in child
				c_other = _END_OTHER in child
				if c_alnum and not c_other:
					single_alnum.append(ch)
					continue
				if c_other and not c_alnum:
					single_other.append(ch)
					continue
			esc = r"\s+" if ch == " " else re.escape(ch)
			alts.append(esc + emit(child))

		if len(single_alnum) == 1:
			alts.append(re.escape(single_alnum[0]) + r"(?![^\W_])")
		elif len(single_alnum) > 1:
			alts.append("[" + "".join(_escape_char_class(c) for c in single_alnum) + r"](?![^\W_])")
		if len(single_other) == 1:
			alts.append(re.escape(single_other[0]))
		elif len(single_other) > 1:
			alts.append("[" + "".join(_escape_char_class(c) for c in single_other) + "]")

		# Prefer longer continuations before terminating at this node.
		if end_alnum:
			alts.append(r"(?![^\W_])")
		if end_other:
			if not alts:
				return ""
			if len(alts) == 1:
				return "(?:" + alts[0] + ")?"
			return "(?:" + "|".join(alts) + ")?"

		if len(alts) == 1:
			return alts[0]
		return "(?:" + "|".join(alts) + ")"

	return emit(root)


class PronunciationProcessor:
	"""
	Fast single-pass pronunciation replacer supporting 5,000+ entries with zero double-substitution.
	- Multi-word phrases and keys containing punctuation/hyphens are compiled into a regex trie.
	- Unmatched gaps are scanned once with O(1) dictionary lookup per alphanumeric word.
	- Turkish apostrophe suffixes (e.g. "YouTube'da" -> "yutup'da") work automatically.
	"""

	def __init__(
		self,
		entries: Dict[str, str],
		apply_dot_com: bool = True,
		apply_digit_units: bool = False,
		disabled_units: Optional[Set[str]] = None,
		raw_literal_mode: bool = False,
		gul_acoustic_fixes: Optional[Set[str]] = None,
		circumflex_names: Optional[Dict[str, str]] = None,
		split_double_o: bool = False,
	) -> None:
		self._apply_dot_com = apply_dot_com
		self._apply_digit_units = apply_digit_units
		self._disabled_units = set(disabled_units) if disabled_units else set()
		self._raw_literal_mode = bool(raw_literal_mode)
		self._gul_acoustic_fixes = set(gul_acoustic_fixes) if gul_acoustic_fixes else set()
		self._circumflex_names = dict(circumflex_names) if circumflex_names else {}
		self._split_double_o = bool(split_double_o)
		self._simple_words: Dict[str, str] = {}
		self._special_entries: Dict[str, str] = {}
		for k, v in entries.items():
			if not k or not v:
				continue
			if _is_simple_word(k):
				self._simple_words[k] = v
			else:
				self._special_entries[k] = v

		if not self._special_entries:
			self._special_pattern: Optional[re.Pattern[str]] = None
		else:
			starts_alnum = [k for k in self._special_entries if k[0].isalnum()]
			starts_other = [k for k in self._special_entries if not k[0].isalnum()]
			branches: List[str] = []
			if starts_alnum:
				branches.append(r"(?<![^\W_])" + _build_trie_regex(starts_alnum))
			if starts_other:
				branches.append(_build_trie_regex(starts_other))
			self._special_pattern = re.compile("|".join(branches), re.UNICODE)

	def _replace_word(self, match: re.Match) -> str:
		raw = match.group(0)
		norm = _ascii_lower(raw)
		hit = self._simple_words.get(norm)
		if hit is not None:
			return hit
		if "I" in raw:
			tr_norm = _tr_lower(raw)
			hit2 = self._simple_words.get(tr_norm)
			if hit2 is not None:
				return hit2
		# Expand repeated single-letter sequences like 'ww', 'wwww', 'qq', 'xx', 'xxx'
		# when the base letter has an active single-letter rule (e.g. 'w' -> 'dabılyu').
		if 2 <= len(norm) <= 6 and len(set(norm)) == 1 and norm[0] in ("w", "q", "x"):
			ch_hit = self._simple_words.get(norm[0])
			if ch_hit is not None and ch_hit != _PASSTHROUGH:
				return " ".join([ch_hit] * len(norm))
		return raw

	def _replace_special(self, raw: str) -> str:
		norm = " ".join(_ascii_lower(raw).split())
		hit = self._special_entries.get(norm)
		if hit is not None:
			return raw if hit == _PASSTHROUGH else hit
		if "I" in raw:
			tr_norm = " ".join(_tr_lower(raw).split())
			hit2 = self._special_entries.get(tr_norm)
			if hit2 is not None:
				return raw if hit2 == _PASSTHROUGH else hit2
		return raw

	def _replace_digit_unit(self, match: re.Match) -> str:
		raw_unit = match.group(1)
		key = re.sub(r"[ \t]+", "", _ascii_lower(raw_unit)).rstrip(".")
		if key in self._disabled_units:
			return match.group(0)
		spoken = _DIGIT_UNITS.get(key)
		if not spoken:
			return match.group(0)
		return " " + spoken

	def apply(self, text: str) -> str:
		if not text:
			return text
		if self._apply_digit_units and any("0" <= ch <= "9" for ch in text):
			text = _DIGIT_UNIT_RE.sub(self._replace_digit_unit, text)
		if self._special_pattern is None:
			out = _WORD_RE.sub(self._replace_word, text) if self._simple_words else text
		else:
			parts: List[str] = []
			pos = 0
			# 1-to-1 length-preserving lowercase so Turkish 'İ'/'I' match lowercase keys in phrases too.
			lower_text = text.translate(_LOWER_TRANS)
			for m in self._special_pattern.finditer(lower_text):
				start, end = m.span()
				if start > pos:
					gap = text[pos:start]
					parts.append(_WORD_RE.sub(self._replace_word, gap) if self._simple_words else gap)
				raw_span = text[start:end]
				rep = self._replace_special(raw_span)
				# Avoid gluing replacements of punctuation-bounded keys (e.g. ".com" -> "nokta kom",
				# "www." -> "dabılyu dabılyu dabılyu nokta") onto adjacent alphanumeric characters.
				if rep and rep != raw_span:
					if start > 0 and text[start - 1].isalnum() and rep[0].isalnum():
						if not (parts and parts[-1] and parts[-1][-1].isspace()):
							parts.append(" ")
					parts.append(rep)
					if end < len(text) and text[end].isalnum() and rep[-1].isalnum():
						parts.append(" ")
				else:
					parts.append(rep)
				pos = end
			if pos < len(text):
				tail = text[pos:]
				parts.append(_WORD_RE.sub(self._replace_word, tail) if self._simple_words else tail)
			out = "".join(parts)
		if self._apply_dot_com:
			out = _DOT_COM_RE.sub("kom", out)
		if self._circumflex_names and any(ch in _CIRCUMFLEX_CHARS for ch in out):
			out = _STANDALONE_CIRCUMFLEX_RE.sub(
				lambda m: self._circumflex_names.get(_ascii_lower(m.group(1)), m.group(1)),
				out,
			)
		if self._gul_acoustic_fixes:
			if "pardösü" in self._gul_acoustic_fixes:
				out = _GUL_PARDOSU_RE.sub("par dösü", out)
			if "izliyorum" in self._gul_acoustic_fixes:
				out = _GUL_IZLIYORUM_RE.sub("iz liyorum", out)
			if "gazete" in self._gul_acoustic_fixes:
				out = _GUL_GAZETE_RE.sub("gaze te", out)
			if "kip" in self._gul_acoustic_fixes:
				out = _GUL_KIP_RE.sub("kkip", out)
		return out

	def prepare_for_engine(self, text: str) -> str:
		"""Apply pronunciation rules plus engine-facing shields for NetOkurTts.dll."""
		out = self.apply(text)
		if not out:
			return out
		if self._raw_literal_mode:
			if "-" in out or "–" in out or "—" in out:
				out = _RAW_HYPHEN_RE.sub(" ", out)
			if "'" in out or "’" in out:
				out = _normalize_raw_apostrophes(out)
			if any("0" <= ch <= "9" for ch in out):
				out = _ENGINE_UNIT_NEUTRALIZE_RE.sub(lambda m: f"{m.group(1)} \u200b{m.group(2)}", out)
				if "." in out or "/" in out:
					out = _ENGINE_RAW_DATE_RE.sub(_replace_raw_date, out)
				if "." in out:
					out = _ENGINE_RAW_DOT_TIME_RE.sub(r"\1 nokta \2", out)
				if "-" in out or "–" in out or "—" in out:
					out = _ENGINE_RAW_DIGIT_HYPHEN_RE.sub(", ", out)
			out = _sub_with_trans(_ENGINE_RAW_ABBREV_RE, _TR_LOWER_I_TRANS, out, _replace_raw_abbrev)
			out = _sub_with_trans(
				_ENGINE_DAY_LOWER_RE,
				_TR_LOWER_I_TRANS,
				out,
				lambda m, raw, s, e, t: _ENGINE_DAY_SAFE.get(m.group(1), raw),
			)
		else:
			# Prevent NetOkurTts.dll's case-insensitive day rules from turning lowercase "pe" etc.
			# (e.g. inside "pe de fe", "a pe ka", "je pe ge") into "Perşembe".
			out = _ENGINE_DAY_LOWER_RE.sub(lambda m: _ENGINE_DAY_SAFE.get(m.group(1), m.group(0)), out)
		return out


def _sub_with_trans(pattern: re.Pattern[str], trans: dict, text: str, repl) -> str:
	"""Run regex replacement on a 1-to-1 length-preserving lowercase view so Turkish İ/I/Ç/Ş/Ö/Ü always match."""
	lower_text = text.translate(trans)
	parts: List[str] = []
	pos = 0
	for m in pattern.finditer(lower_text):
		start, end = m.span()
		if start > pos:
			parts.append(text[pos:start])
		rep = repl(m, text[start:end], start, end, text)
		parts.append(rep)
		pos = end
	if pos == 0:
		return text
	if pos < len(text):
		parts.append(text[pos:])
	return "".join(parts)


def _replace_raw_date(match: re.Match) -> str:
	d1, s1, d2, s2, d3 = match.group(1), match.group(2), match.group(3), match.group(4), match.group(5)
	sep1 = " nokta " if s1 == "." else ", "
	sep2 = " nokta " if s2 == "." else ", "
	return f"{d1}{sep1}{d2}{sep2}{d3}"


def _replace_raw_abbrev(match: re.Match, raw_span: str, start: int, end: int, full_text: str) -> str:
	norm = " ".join(match.group(0).split())
	if norm.startswith("t.") and norm.rstrip(".").endswith("c"):
		rep = "te ce"
	else:
		rep = _ENGINE_RAW_ABBREV_MAP.get(norm, raw_span)
	if rep and rep != raw_span and end < len(full_text) and full_text[end].isalnum() and rep[-1].isalnum():
		rep += " "
	return rep


def _collect_default_canonical(voice_id: Optional[str]) -> Tuple[Dict[str, Tuple[str, str, str, bool]], Dict[str, Set[str]]]:
	"""
	Collect canonical default entries across layers (lowest -> highest):
	  1. builtin (data/pronunciation_tr.tsv)
	  2. common (cached common_rules.json)
	  3. voice (cached <voice_id>_rules.json)
	Returns:
	  - canonical: norm_key -> (display_key, spoken, source, is_phrase)
	  - aliases: norm_key -> set of CamelCase split alias keys mapped to this canonical entry
	"""
	canonical: Dict[str, Tuple[str, str, str, bool]] = {}
	aliases: Dict[str, Set[str]] = {}

	def _put(raw_key: str, spoken: str, source: str, is_phrase: bool) -> None:
		norm = normalize_key(raw_key)
		if not norm or not spoken or norm.isdigit():
			return
		# Keep a nicer mixed-case display key if already registered (e.g. "YouTube" from builtin).
		prev = canonical.get(norm)
		disp = raw_key
		if prev is not None and raw_key == raw_key.lower() and prev[0] != prev[0].lower():
			disp = prev[0]
		canonical[norm] = (disp, spoken, source, is_phrase or (" " in norm))
		variants = split_variants(raw_key)
		if prev is not None:
			variants.extend(split_variants(prev[0]))
		for v in variants:
			if v != norm:
				aliases.setdefault(norm, set()).add(v)

	# 1. Built-in fallback lexicon
	for norm, (disp, spoken) in _load_tsv_canonical(_get_builtin_lexicon_path()).items():
		_put(disp, spoken, SOURCE_BUILTIN, " " in norm)
	for norm, spoken in _CIRCUMFLEX_LETTER_NAMES.items():
		if norm not in canonical:
			_put(norm, spoken, SOURCE_BUILTIN, False)
	for norm, (disp, spoken) in _ALWAYS_ON_WORDS.items():
		if norm not in canonical:
			_put(disp, spoken, SOURCE_BUILTIN, False)

	# 2. Common NVDA live dictionary
	common = liveDictionary.load_cached_dict(liveDictionary.COMMON_DICT_ID)
	if common:
		for k, v in (common.get("words") or {}).items():
			_put(k, v, SOURCE_COMMON, False)
		for k, v in (common.get("phrases") or {}).items():
			_put(k, v, SOURCE_COMMON, True)

	# 3. Per-voice NVDA live dictionary
	vid = (voice_id or "").strip().lower()
	if vid:
		vdict = liveDictionary.load_cached_dict(vid)
		if vdict:
			for k, v in (vdict.get("words") or {}).items():
				_put(k, v, SOURCE_LIVE, False)
			for k, v in (vdict.get("phrases") or {}).items():
				_put(k, v, SOURCE_LIVE, True)
		if vid in _GUL_FAMILY_VOICE_IDS:
			for norm, (disp, spoken) in _GUL_FAMILY_ACOUSTIC_DEFAULTS.items():
				if norm not in canonical:
					_put(disp, spoken, SOURCE_BUILTIN, False)
		if vid == _GUL_ACOUSTIC_VOICE_ID:
			for norm, (disp, spoken) in _GUL16K_ONLY_ACOUSTIC_DEFAULTS.items():
				if norm not in canonical:
					_put(disp, spoken, SOURCE_BUILTIN, False)

	return canonical, aliases


def _build_disabled_set(raw_disabled: Set[str], aliases: Dict[str, Set[str]]) -> Set[str]:
	if not raw_disabled:
		return set()
	expanded: Set[str] = set()
	for k in raw_disabled:
		expanded.update(split_variants(k))
	# If either a canonical key or its CamelCase split alias is disabled, disable both.
	for norm, alset in aliases.items():
		if norm in expanded or (alset & expanded):
			expanded.add(norm)
			expanded.update(alset)
	return expanded


def _build_processor(voice_id: Optional[str]) -> PronunciationProcessor:
	raw_literal = liveDictionary.is_raw_literal_mode()
	use_defaults = (not raw_literal) and liveDictionary.is_dict_enabled()
	raw_disabled = load_disabled_keys(voice_id)
	user_entries = load_user_entries()

	canonical: Dict[str, Tuple[str, str, str, bool]] = {}
	aliases: Dict[str, Set[str]] = {}
	if use_defaults:
		canonical, aliases = _collect_default_canonical(voice_id)

	# Register user aliases too
	for norm, (disp, _spoken) in user_entries.items():
		for v in split_variants(disp):
			if v != norm:
				aliases.setdefault(norm, set()).add(v)

	disabled = _build_disabled_set(raw_disabled, aliases)

	flat: Dict[str, str] = {}
	# Populate defaults (if enabled)
	for norm, (disp, spoken, _src, _is_p) in canonical.items():
		if norm in disabled:
			continue
		flat[norm] = spoken
		for al in aliases.get(norm, ()):
			if al not in disabled and al not in canonical:
				flat[al] = spoken

	# Overlay local user overrides (always higher priority than defaults)
	for norm, (disp, spoken) in user_entries.items():
		if norm in disabled:
			continue
		flat[norm] = spoken
		for al in aliases.get(norm, ()):
			if al not in disabled and al not in user_entries:
				flat[al] = spoken

	# Keep core letter names (w/q/x) and Turkish-spelled acronyms (NVDA/OCR) active even when
	# default dictionaries are off or raw literal mode is enabled, unless disabled/overridden.
	for norm, (_disp, spoken) in _ALWAYS_ON_WORDS.items():
		if norm not in disabled and norm not in user_entries and norm not in flat:
			flat[norm] = spoken

	# Protect disabled multi-word/special entries (e.g. NVDA-split "you tube" from "YouTube")
	# with a passthrough guard so sub-word rules like "you" -> "yu" never rewrite them.
	for dk in disabled:
		if dk and not _is_simple_word(dk):
			flat[dk] = _PASSTHROUGH

	# Respect user disabling ".com" or turning off default dictionary.
	# Note: disabling standalone "w" ("dabılyu") should still keep "100 w" -> "100 vat" (native NetOkur behavior).
	apply_dot_com = use_defaults and ".com" not in disabled and "com" not in disabled
	disabled_units = {u for u in disabled if u in _DIGIT_UNITS and u != "w"}
	vid = (voice_id or "").strip().lower()
	gul_fixes: Set[str] = set()
	if vid in _GUL_FAMILY_VOICE_IDS:
		for key in _GUL_FAMILY_ACOUSTIC_DEFAULTS:
			if key not in disabled and key not in user_entries:
				gul_fixes.add(key)
	if vid == _GUL_ACOUSTIC_VOICE_ID:
		for key in _GUL16K_ONLY_ACOUSTIC_DEFAULTS:
			if key not in disabled and key not in user_entries:
				gul_fixes.add(key)
	circumflex_active = {
		k: v
		for k, v in _CIRCUMFLEX_LETTER_NAMES.items()
		if k not in disabled and k not in user_entries
	}
	return PronunciationProcessor(
		flat,
		apply_dot_com=apply_dot_com,
		apply_digit_units=use_defaults,
		disabled_units=disabled_units,
		raw_literal_mode=raw_literal,
		gul_acoustic_fixes=gul_fixes,
		circumflex_names=circumflex_active,
		split_double_o=not use_defaults,
	)


def _file_sig(path: str) -> Tuple[int, int]:
	try:
		st = os.stat(path)
		return (st.st_mtime_ns, st.st_size)
	except OSError:
		return (0, 0)


def _compute_cache_sig(voice_id: str) -> Tuple[Tuple[int, int], ...]:
	data_dir = voiceCatalog.get_data_dir()
	dicts_dir = os.path.join(data_dir, "dictionaries")
	paths = [
		os.path.join(data_dir, "settings.json"),
		os.path.join(data_dir, "disabled_words.txt"),
		os.path.join(data_dir, "user_pronunciation.tsv"),
		os.path.join(dicts_dir, f"{liveDictionary.COMMON_DICT_ID}_rules.json"),
	]
	if voice_id:
		paths.append(os.path.join(dicts_dir, f"{voice_id}_rules.json"))
	return tuple(_file_sig(p) for p in paths)


def get_processor(voice_id: Optional[str] = None) -> PronunciationProcessor:
	cache_key = (voice_id or "").strip().lower()
	now = time.monotonic()
	with _lock:
		cached = _cached_processors.get(cache_key)
		if cached is not None and (now - cached[1]) < _SIG_CHECK_INTERVAL_S:
			return cached[2]
		sig = _compute_cache_sig(cache_key)
		if cached is not None and cached[0] == sig:
			_cached_processors[cache_key] = (sig, now, cached[2])
			return cached[2]
		proc = _build_processor(cache_key or None)
		_cached_processors[cache_key] = (sig, now, proc)
		return proc


def invalidate_cache() -> None:
	with _lock:
		_cached_processors.clear()


def apply_pronunciation(text: str, voice_id: Optional[str] = None) -> str:
	if not text:
		return text
	return get_processor(voice_id).apply(text)


def apply_for_engine(text: str, voice_id: Optional[str] = None) -> str:
	"""Apply pronunciation rules plus NetOkurTts.dll-specific shields before synthesis."""
	if not text:
		return text
	return get_processor(voice_id).prepare_for_engine(text)


def split_for_engine(text: str, voice_id: Optional[str] = None) -> List[str]:
	"""
	Prepare text for NetOkurTts.dll and return adjacent SPVA_Speak chunk strings.
	When the default dictionary is off or raw literal mode is enabled, splits consecutive
	'o'/'O' vowels across separate fragments (with zero extra silence) so voices with short
	'oo' transitions (e.g. gul16k, klasik_gul, levent16k) clearly articulate each 'o'.
	"""
	if not text:
		return []
	proc = get_processor(voice_id)
	out = proc.prepare_for_engine(text)
	if not out:
		return []
	if proc._split_double_o and ("o" in out or "O" in out):
		parts = _DOUBLE_O_BOUNDARY_RE.split(out)
		if len(parts) > 1:
			return parts
	return [out]


def split_char_mode(text: str, voice_id: Optional[str] = None) -> List[Tuple[bool, str]]:
	"""
	Split a CharacterModeCommand(True) span into (is_spell_out, chunk) tuples.
	Single characters with an active single-letter dictionary entry (e.g. 'w' -> 'dabılyu')
	are emitted with is_spell_out=False so the engine speaks the letter name rather than
	saying the native fallback ('çift ve') or spelling out 'd-a-b-ı-l-y-u'.
	Multi-character words are never replaced as whole words in character mode.
	"""
	if not text:
		return []
	proc = get_processor(voice_id)
	simple = proc._simple_words
	circumflex = proc._circumflex_names
	if not simple and not circumflex:
		return [(True, text)]
	segments: List[Tuple[bool, str]] = []
	spell_buf: List[str] = []
	for ch in text:
		norm = _ascii_lower(ch)
		hit = simple.get(norm)
		if hit is None and ch == "I":
			hit = simple.get("ı")
		if hit is None and circumflex:
			hit = circumflex.get(norm)
		if hit is not None and hit != _PASSTHROUGH:
			if spell_buf:
				segments.append((True, "".join(spell_buf)))
				spell_buf.clear()
			if segments and segments[-1][0] is False:
				segments[-1] = (False, segments[-1][1] + " " + hit)
			else:
				segments.append((False, hit))
		else:
			spell_buf.append(ch)
	if spell_buf:
		segments.append((True, "".join(spell_buf)))
	return segments


def list_effective_entries(
	voice_id: Optional[str] = None,
	known_voice_ids: Optional[Iterable[str]] = None,
) -> List[DictEntryRow]:
	"""Return deduplicated, sorted dictionary rows with per-voice disable status."""
	canonical, aliases = _collect_default_canonical(voice_id)
	user_entries = load_user_entries()
	for norm, (disp, _spoken) in user_entries.items():
		for v in split_variants(disp):
			if v != norm:
				aliases.setdefault(norm, set()).add(v)

	all_vids: List[str] = []
	for v in (known_voice_ids or liveDictionary.KNOWN_VOICE_IDS):
		cv = (v or "").strip().lower()
		if cv and cv != SCOPE_ALL and cv not in all_vids:
			all_vids.append(cv)
	cur_vid = (voice_id or "").strip().lower()
	if cur_vid and cur_vid != SCOPE_ALL and cur_vid not in all_vids:
		all_vids.append(cur_vid)

	dmap = load_disabled_map()
	disabled_global = _build_disabled_set(set(dmap.get(SCOPE_ALL, ())), aliases)
	disabled_per_voice: Dict[str, Set[str]] = {
		v: _build_disabled_set(set(dmap.get(v, ())), aliases) for v in all_vids
	}

	all_keys = set(canonical.keys()) | set(user_entries.keys())
	rows: List[DictEntryRow] = []
	for norm in sorted(all_keys):
		def_entry = canonical.get(norm)
		usr_entry = user_entries.get(norm)
		key_group = aliases.get(norm, set()) | {norm}
		is_all_dis = bool(key_group & disabled_global)
		if is_all_dis:
			dis_vids = tuple(all_vids)
		else:
			dis_vids = tuple(v for v in all_vids if key_group & disabled_per_voice.get(v, set()))
			if all_vids and len(dis_vids) == len(all_vids):
				is_all_dis = True
		is_dis_here = is_all_dis or (cur_vid in dis_vids if cur_vid else bool(dis_vids))
		if usr_entry is not None:
			disp = usr_entry[0]
			if def_entry is not None and disp == disp.lower() and def_entry[0] != def_entry[0].lower():
				disp = def_entry[0]
			rows.append(
				DictEntryRow(
					key=norm,
					display_key=disp,
					spoken=usr_entry[1],
					source=SOURCE_USER,
					disabled=is_dis_here,
					default_spoken=def_entry[1] if def_entry else "",
					default_source=def_entry[2] if def_entry else "",
					is_phrase=" " in norm,
					disabled_all=is_all_dis,
					disabled_voices=dis_vids,
				)
			)
		elif def_entry is not None:
			rows.append(
				DictEntryRow(
					key=norm,
					display_key=def_entry[0],
					spoken=def_entry[1],
					source=def_entry[2],
					disabled=is_dis_here,
					default_spoken=def_entry[1],
					default_source=def_entry[2],
					is_phrase=def_entry[3],
					disabled_all=is_all_dis,
					disabled_voices=dis_vids,
				)
			)
	return rows
