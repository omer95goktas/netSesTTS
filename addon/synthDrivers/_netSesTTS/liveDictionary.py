# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Independent NVDA live pronunciation dictionary client and atomic local cache.
# Uses its own dedicated server directory (/static/netses_nvda/).

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from . import voiceCatalog

DEFAULT_DICT_BASE_URL = "https://omergoktas.net/static/netses_nvda"
COMMON_DICT_ID = "common"
KNOWN_VOICE_IDS = (
	"gul16k",
	"klasik_gul",
	"gul_plus",
	"gul_premium",
	"levent16k",
	"levent_plus",
	"levent_klasik",
	"sinan25",
	"ersin16k",
)
AUTO_UPDATE_INTERVAL_SECONDS = 24 * 60 * 60
USER_AGENT = "NetSesTTS-NVDA/1.0.1"
MAX_DICT_BYTES = 8 * 1024 * 1024

_settings_lock = threading.Lock()

_SAFE_ID_RE = re.compile(r"^[a-z0-9_]+$")
_SKIP_SINGLE_CHARS = set(".,;:!?-\u2013\u2014/\\()[]{}<>\"'`~@#$%^&*+=|_")


@dataclass(frozen=True)
class DictSyncResult:
	dict_id: str
	old_version: int
	new_version: int
	updated: bool
	word_count: int
	phrase_count: int
	error: str = ""


def _sanitize_id(dict_id: str) -> str:
	cleaned = (dict_id or "").strip().lower()
	if not cleaned or not _SAFE_ID_RE.match(cleaned):
		raise ValueError(f"Invalid dictionary identifier: {dict_id!r}")
	return cleaned


def is_secure_desktop() -> bool:
	try:
		import globalVars

		return bool(getattr(getattr(globalVars, "appArgs", None), "secure", False))
	except Exception:
		return False


def get_dictionaries_dir() -> str:
	path = os.path.join(voiceCatalog.get_data_dir(), "dictionaries")
	os.makedirs(path, exist_ok=True)
	return path


def get_cached_dict_path(dict_id: str) -> str:
	safe = _sanitize_id(dict_id)
	return os.path.join(get_dictionaries_dir(), f"{safe}_rules.json")


def get_base_url() -> str:
	settings = voiceCatalog.load_settings()
	url = str(settings.get("dictBaseUrl", DEFAULT_DICT_BASE_URL)).strip().rstrip("/\\")
	return url or DEFAULT_DICT_BASE_URL


def is_dict_enabled() -> bool:
	settings = voiceCatalog.load_settings()
	return bool(settings.get("usePronunciationDict", True))


def set_dict_enabled(enabled: bool) -> None:
	with _settings_lock:
		settings = voiceCatalog.load_settings()
		settings["usePronunciationDict"] = bool(enabled)
		voiceCatalog.save_settings(settings)


def is_auto_update_enabled() -> bool:
	settings = voiceCatalog.load_settings()
	return bool(settings.get("autoUpdateDict", True))


def set_auto_update_enabled(enabled: bool) -> None:
	with _settings_lock:
		settings = voiceCatalog.load_settings()
		settings["autoUpdateDict"] = bool(enabled)
		voiceCatalog.save_settings(settings)


def is_raw_literal_mode() -> bool:
	"""When True, bypass both add-on dictionaries and NetOkurTts.dll's hardcoded abbreviations/units."""
	settings = voiceCatalog.load_settings()
	return bool(settings.get("rawLiteralMode", False))


def set_raw_literal_mode(enabled: bool) -> None:
	with _settings_lock:
		settings = voiceCatalog.load_settings()
		settings["rawLiteralMode"] = bool(enabled)
		voiceCatalog.save_settings(settings)


def is_auto_save_export_by_filename() -> bool:
	"""When True, Document Reader exports directly beside the source file using its base name."""
	settings = voiceCatalog.load_settings()
	return bool(settings.get("autoSaveExportByFilename", False))


def set_auto_save_export_by_filename(enabled: bool) -> None:
	with _settings_lock:
		settings = voiceCatalog.load_settings()
		settings["autoSaveExportByFilename"] = bool(enabled)
		voiceCatalog.save_settings(settings)


def get_last_check_timestamp() -> float:
	try:
		return float(voiceCatalog.load_settings().get("lastDictCheck", 0) or 0)
	except (TypeError, ValueError):
		return 0.0


def set_last_check_timestamp(ts: float) -> None:
	with _settings_lock:
		settings = voiceCatalog.load_settings()
		settings["lastDictCheck"] = float(ts)
		voiceCatalog.save_settings(settings)


def get_missing_installed_dict_ids() -> List[str]:
	"""Return cached-dictionary IDs (common + installed voices) missing from local cache."""
	if is_secure_desktop():
		return []
	installed = list(voiceCatalog.get_installed_voices().keys())
	if not installed:
		return []
	missing: List[str] = []
	if get_cached_version(COMMON_DICT_ID) <= 0:
		missing.append(COMMON_DICT_ID)
	for vid in installed:
		cleaned = (vid or "").strip().lower()
		if cleaned and _SAFE_ID_RE.match(cleaned) and get_cached_version(cleaned) <= 0:
			if cleaned not in missing:
				missing.append(cleaned)
	return missing


def is_auto_update_due() -> bool:
	elapsed = time.time() - get_last_check_timestamp()
	return elapsed < 0 or elapsed >= AUTO_UPDATE_INTERVAL_SECONDS


def should_auto_update() -> bool:
	if is_secure_desktop():
		return False
	if is_raw_literal_mode() or not is_dict_enabled() or not is_auto_update_enabled():
		return False
	if is_auto_update_due():
		return True
	return bool(get_missing_installed_dict_ids())


def _clean_string_map(raw_map: object) -> Dict[str, str]:
	cleaned: Dict[str, str] = {}
	if not isinstance(raw_map, dict):
		return cleaned
	for k, v in raw_map.items():
		if not isinstance(k, str) or not isinstance(v, str):
			continue
		nk = " ".join(k.replace("\u0307", "").strip().split())
		nv = " ".join(v.replace("\u0307", "").strip().split())
		if not nk or not nv:
			continue
		# Preserve native NetOkurTts number, time, and date synthesis.
		if nk.isdigit():
			continue
		if len(nk) == 1 and nk in _SKIP_SINGLE_CHARS:
			continue
		cleaned[nk] = nv
	return cleaned


def validate_dict_payload(data: object, expected_id: str) -> Dict[str, object]:
	"""Validate and normalize a remote dictionary JSON object (ignoring Android-only fields)."""
	if not isinstance(data, dict):
		raise ValueError("Dictionary payload must be a JSON object")
	raw_words = data.get("words")
	raw_phrases = data.get("phrases")
	if raw_words is None and raw_phrases is None:
		raise ValueError("Dictionary payload missing 'words' and 'phrases'")
	try:
		version = int(data.get("version", 1) or 1)
	except (TypeError, ValueError):
		version = 1
	return {
		"version": max(1, version),
		"platform": "nvda",
		"voice_id": _sanitize_id(expected_id),
		"updated_at": str(data.get("updated_at", "") or ""),
		"description": str(data.get("description", "") or ""),
		"phrases": _clean_string_map(raw_phrases),
		"words": _clean_string_map(raw_words),
	}


def load_cached_dict(dict_id: str) -> Optional[Dict[str, object]]:
	try:
		path = get_cached_dict_path(dict_id)
	except ValueError:
		return None
	if not os.path.isfile(path):
		return None
	try:
		if os.path.getsize(path) > MAX_DICT_BYTES:
			return None
		with open(path, "r", encoding="utf-8-sig") as f:
			raw = json.load(f)
		return validate_dict_payload(raw, dict_id)
	except Exception:
		return None


def get_cached_version(dict_id: str) -> int:
	cached = load_cached_dict(dict_id)
	if not cached:
		return 0
	return int(cached.get("version", 0) or 0)


def _read_remote_bytes(source_url: str, timeout: float = 15.0) -> bytes:
	parsed = urllib.parse.urlparse(source_url)
	if parsed.scheme in ("http", "https"):
		if not voiceCatalog._is_allowed_remote_url(source_url):
			raise ValueError(f"Unsupported dictionary URL scheme: {source_url}")
		sep = "&" if parsed.query else "?"
		busted_url = f"{source_url}{sep}t={int(time.time())}"
		req = urllib.request.Request(
			busted_url,
			headers={
				"User-Agent": USER_AGENT,
				"Cache-Control": "no-cache",
				"Pragma": "no-cache",
				"Accept": "application/json",
			},
		)
		with urllib.request.urlopen(req, timeout=timeout) as resp:
			chunks: List[bytes] = []
			total = 0
			while True:
				chunk = resp.read(64 * 1024)
				if not chunk:
					break
				total += len(chunk)
				if total > MAX_DICT_BYTES:
					raise ValueError("Remote dictionary exceeds size limit")
				chunks.append(chunk)
			return b"".join(chunks)

	if parsed.scheme == "file":
		local_path = urllib.request.url2pathname(parsed.path)
	else:
		local_path = source_url
	if not os.path.isfile(local_path):
		raise FileNotFoundError(f"Dictionary file not found: {local_path}")
	if os.path.getsize(local_path) > MAX_DICT_BYTES:
		raise ValueError("Local dictionary exceeds size limit")
	with open(local_path, "rb") as f:
		return f.read()


def _build_remote_url(base_url: str, filename: str) -> str:
	parsed = urllib.parse.urlparse(base_url)
	if parsed.scheme in ("http", "https", "file"):
		return f"{base_url.rstrip('/')}/{filename}"
	return os.path.join(base_url, filename)


def fetch_and_save_dict(
	dict_id: str,
	base_url: Optional[str] = None,
	timeout: float = 15.0,
) -> DictSyncResult:
	safe_id = _sanitize_id(dict_id)
	old_cached = load_cached_dict(safe_id)
	old_ver = int(old_cached.get("version", 0) or 0) if old_cached else 0
	old_words = old_cached.get("words", {}) if old_cached else {}
	old_phrases = old_cached.get("phrases", {}) if old_cached else {}

	base = (base_url or get_base_url()).strip().rstrip("/\\")
	url = _build_remote_url(base, f"{safe_id}_rules.json")

	try:
		raw_bytes = _read_remote_bytes(url, timeout=timeout)
		parsed = json.loads(raw_bytes.decode("utf-8-sig"))
		validated = validate_dict_payload(parsed, safe_id)
	except Exception as exc:
		return DictSyncResult(
			dict_id=safe_id,
			old_version=old_ver,
			new_version=old_ver,
			updated=False,
			word_count=len(old_words) if isinstance(old_words, dict) else 0,
			phrase_count=len(old_phrases) if isinstance(old_phrases, dict) else 0,
			error=str(exc),
		)

	new_ver = int(validated["version"])
	new_words = validated["words"]
	new_phrases = validated["phrases"]
	changed = (
		old_cached is None
		or new_ver != old_ver
		or new_words != old_words
		or new_phrases != old_phrases
	)

	if changed:
		dst = get_cached_dict_path(safe_id)
		part = dst + ".part"
		try:
			with open(part, "w", encoding="utf-8") as f:
				json.dump(validated, f, ensure_ascii=False, separators=(",", ":"))
			os.replace(part, dst)
		except Exception:
			try:
				if os.path.exists(part):
					os.remove(part)
			except OSError:
				pass
			raise

	return DictSyncResult(
		dict_id=safe_id,
		old_version=old_ver,
		new_version=new_ver,
		updated=changed,
		word_count=len(new_words),
		phrase_count=len(new_phrases),
		error="",
	)


def sync_dictionaries(
	voice_ids: Optional[Sequence[str]] = None,
	base_url: Optional[str] = None,
	include_common: bool = True,
	timeout: float = 15.0,
	update_timestamp: bool = True,
) -> List[DictSyncResult]:
	"""Sync common and voice-specific NVDA live dictionaries into the local cache."""
	if is_secure_desktop():
		return []

	targets: List[str] = []
	if include_common:
		targets.append(COMMON_DICT_ID)

	if voice_ids is None:
		installed = list(voiceCatalog.get_installed_voices().keys())
		voice_list = installed if installed else list(KNOWN_VOICE_IDS)
	else:
		voice_list = list(voice_ids)

	for vid in voice_list:
		cleaned = (vid or "").strip().lower()
		if cleaned and _SAFE_ID_RE.match(cleaned) and cleaned not in targets:
			targets.append(cleaned)

	results: List[DictSyncResult] = []
	any_success = False
	any_updated = False
	for tid in targets:
		res = fetch_and_save_dict(tid, base_url=base_url, timeout=timeout)
		results.append(res)
		if not res.error:
			any_success = True
			if res.updated:
				any_updated = True

	if any_success and update_timestamp:
		try:
			set_last_check_timestamp(time.time())
		except Exception:
			pass

	if any_updated:
		from . import pronunciation

		pronunciation.invalidate_cache()

	return results
