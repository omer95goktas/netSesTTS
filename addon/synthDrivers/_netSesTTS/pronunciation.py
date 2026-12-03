# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Clean-room Turkish pronunciation preprocessor for common foreign, tech, and app words.
# Automatically handles NVDA's builtin.dic CamelCase splitting (e.g. "YouTube" -> "You Tube",
# "WhatsApp" -> "Whats App", "WiFi" -> "Wi Fi", "iPhone" -> "i Phone").

from __future__ import annotations

import os
import re
import threading
from typing import Dict, Optional

from . import voiceCatalog

_lock = threading.Lock()
_cached_processor: Optional["PronunciationProcessor"] = None

# Mirrors NVDA's builtin.dic splitting rules so CamelCase keys match even after NVDA splits them.
_NVDA_BUILTIN_SPLIT_1 = re.compile(r"(?<=[a-z])(?=[A-Z])")
_NVDA_BUILTIN_SPLIT_2 = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_NVDA_BUILTIN_SPLIT_3 = re.compile(r"(?<=[^\W\d])(?=\d)", re.UNICODE)
_DOT_COM_RE = re.compile(r"(?<=\.)com(?![^\W\d_])", re.IGNORECASE | re.UNICODE)


def _ascii_lower(text: str) -> str:
	"""ASCII-only lowercase so English I/i matches identically under Turkish locale."""
	return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)


def _nvda_builtin_split(text: str) -> str:
	s = _NVDA_BUILTIN_SPLIT_1.sub(" ", text)
	s = _NVDA_BUILTIN_SPLIT_2.sub(" ", s)
	s = _NVDA_BUILTIN_SPLIT_3.sub(" ", s)
	return " ".join(s.split())


def _get_builtin_lexicon_path() -> str:
	base = os.path.dirname(os.path.abspath(__file__))
	return os.path.join(base, "data", "pronunciation_tr.tsv")


def _get_user_lexicon_path() -> str:
	return os.path.join(voiceCatalog.get_data_dir(), "user_pronunciation.tsv")


def _load_tsv_entries(path: str) -> Dict[str, str]:
	entries: Dict[str, str] = {}
	if not os.path.isfile(path):
		return entries
	try:
		with open(path, "r", encoding="utf-8-sig") as f:
			for raw in f:
				line = raw.strip()
				if not line or line.startswith("#") or "\t" not in line:
					continue
				raw_key, spoken = line.split("\t", 1)
				raw_key = raw_key.strip()
				spoken = spoken.strip()
				if not raw_key or not spoken:
					continue
				# Register canonical form (e.g. "youtube", "whatsapp")
				base_key = " ".join(_ascii_lower(raw_key).split())
				entries[base_key] = spoken
				# Also register NVDA builtin.dic CamelCase-split form (e.g. "you tube", "whats app")
				split_key = " ".join(_ascii_lower(_nvda_builtin_split(raw_key)).split())
				if split_key and split_key != base_key:
					entries[split_key] = spoken
	except OSError:
		pass
	return entries


class PronunciationProcessor:
	"""
	Fast single-pass compiled regex replacer for foreign/tech terms.
	Handles standalone words, multi-word phrases, NVDA builtin.dic CamelCase-split words,
	and Turkish apostrophe suffixes (e.g. "You Tube'da" -> "yutup'da", "Whats App'tan" -> "vatsap'tan").
	"""

	def __init__(self, entries: Dict[str, str]) -> None:
		self._entries = entries
		if not entries:
			self._pattern = None
			return
		# Longest keys first so multi-word phrases ("you tube music", "whats app web") match before parts.
		keys = sorted(entries.keys(), key=len, reverse=True)
		escaped = []
		for k in keys:
			parts = [re.escape(p) for p in k.split()]
			escaped.append(r"\s+".join(parts))
		# Unicode letter/digit boundaries: apostrophe "'" is NOT a letter, so Turkish suffixes match.
		self._pattern = re.compile(
			r"(?<![^\W\d_])(?:" + "|".join(escaped) + r")(?![^\W\d_])",
			re.IGNORECASE | re.UNICODE,
		)

	def _replace_match(self, match: re.Match) -> str:
		raw = match.group(0)
		norm = " ".join(_ascii_lower(raw).split())
		return self._entries.get(norm, raw)

	def apply(self, text: str) -> str:
		if not text or self._pattern is None:
			return text
		out = self._pattern.sub(self._replace_match, text)
		out = _DOT_COM_RE.sub("kom", out)
		return out


def get_processor() -> PronunciationProcessor:
	global _cached_processor
	with _lock:
		if _cached_processor is None:
			entries = _load_tsv_entries(_get_builtin_lexicon_path())
			entries.update(_load_tsv_entries(_get_user_lexicon_path()))
			_cached_processor = PronunciationProcessor(entries)
		return _cached_processor


def apply_pronunciation(text: str) -> str:
	return get_processor().apply(text)
