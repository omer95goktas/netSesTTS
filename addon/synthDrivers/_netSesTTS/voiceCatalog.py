# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Voice catalog, local storage, verified download, and archive extraction.

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

DEFAULT_CATALOG_URL = (
	"https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/voices.json"
)
MIN_SPD_SIZE = 4592
CHUNK_SIZE = 256 * 1024
USER_AGENT = "NetSesTTS-NVDA/1.0.1"

# Built-in fallback catalog (synchronized with voices.json; updated during build/packaging)
DEFAULT_VOICES: List[Dict[str, object]] = [
    {
        "id": "gul16k",
        "name": "Gül (16 kHz)",
        "displayName": "Gül",
        "language": "tr_TR",
        "gender": "female",
        "version": "1.0.0.5",
        "description": "Klasik Sestek Gül 16 kHz Türkçe kadın sesi.",
        "spdFile": "gul16k.spd",
        "spdSize": 1046619354,
        "spdSha256": "840a690770162b676b1e4d0234d2f1b56c662de3b2ccfc44bb9c819166d5505a",
        "archiveFile": "gul16k.zip",
        "archiveSize": 724118344,
        "archiveSha256": "90d917e38fba48b12d29e45a2bcf9220fa9474564620f220cedd6fab675e6285",
        "downloadUrl": "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/gul16k.zip"
    },
    {
        "id": "klasik_gul",
        "name": "Klasik Gül (16 kHz)",
        "displayName": "Klasik Gül",
        "language": "tr_TR",
        "gender": "female",
        "version": "1.0",
        "description": "Eski klasik Sestek Gül 16 kHz Türkçe kadın sesi (doğal dalga formu, kompakt sürüm).",
        "spdFile": "klasik_gul.spd",
        "archiveFile": "klasik_gul.zip",
        "downloadUrl": "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/klasik_gul.zip",
        "spdSize": 666954823,
        "spdSha256": "9eefb2d72d2715e246fb5dcbdb358d3f3932ea611d288dc4071dd92490354be2",
        "archiveSize": 491491883,
        "archiveSha256": "e65e9409ecda50a60db3ee174ead4806da1f4da031d94d058f006729927cc57a"
    },
    {
        "id": "gul_plus",
        "name": "Gül Plus (16 kHz)",
        "displayName": "Gül Plus",
        "language": "tr_TR",
        "gender": "female",
        "version": "Plus",
        "description": "Sestek Gül Plus 16 kHz Türkçe kadın sesi (genişletilmiş doğal dalga formu).",
        "spdFile": "gul_plus.spd",
        "archiveFile": "gul_plus.zip",
        "downloadUrl": "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/gul_plus.zip",
        "spdSize": 1210732388,
        "spdSha256": "e85e22c35225c9f5c420dbaf99eb28971ad90cdc59082c0e5f9213a72b284983",
        "archiveSize": 872254178,
        "archiveSha256": "6944394b0a89463cb8af372e8448238fdd06797a0e9de0549ce6bc0a58fc33dc"
    },
    {
        "id": "gul_premium",
        "name": "Gül HD Premium (3.0)",
        "displayName": "Gül HD Premium",
        "language": "tr_TR",
        "gender": "female",
        "version": "3.0",
        "description": "Sestek Gül 3.0 yüksek kaliteli (HD Premium) Türkçe kadın sesi.",
        "spdFile": "gul_premium.spd",
        "spdSize": 2141091619,
        "spdSha256": "465a476c050e75e1926367725f80c7376f818a5f96fc5c7718f5505e3352aaeb",
        "archiveFile": "gul_premium.zip",
        "archiveSize": 1426221015,
        "archiveSha256": "0f55b6eb12072d3ad1550219718ec67764aa8ce0c2caa4c5622f506af6e768ad",
        "downloadUrl": "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/gul_premium.zip"
    },
    {
        "id": "levent16k",
        "name": "Levent (16 kHz)",
        "displayName": "Levent",
        "language": "tr_TR",
        "gender": "male",
        "version": "1.0",
        "description": "Klasik Sestek Levent 16 kHz Türkçe erkek sesi (hafif parametrik ses).",
        "spdFile": "levent16k.spd",
        "spdSize": 185832531,
        "spdSha256": "9e5c738885aefab71f3539194fb6ee60648a8ad8bd4ef79278902f90bf912e37",
        "archiveFile": "levent16k.zip",
        "archiveSize": 125486990,
        "archiveSha256": "116d82a1bcce26ad855d21754021b39034aedc649815b0a382ba7d3a48f4acc1",
        "downloadUrl": "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/levent16k.zip"
    },
    {
        "id": "levent_plus",
        "name": "Levent Plus (16 kHz)",
        "displayName": "Levent Plus",
        "language": "tr_TR",
        "gender": "male",
        "version": "Plus",
        "description": "Eski Sestek Levent Plus 16 kHz Türkçe erkek sesi (nostaljik parametrik ses).",
        "spdFile": "levent_plus.spd",
        "archiveFile": "levent_plus.zip",
        "downloadUrl": "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/levent_plus.zip",
        "spdSize": 185394042,
        "spdSha256": "8db2cc062eb9de6062232997e8d404577c8bfa375a4902eec036cc129aafc9a0",
        "archiveSize": 166754631,
        "archiveSha256": "c73dba058fdb99e49e5469c12e09465af97a9d6454ea1629d547b3198e2aee17"
    },
    {
        "id": "levent_klasik",
        "name": "Levent Klasik (16 kHz)",
        "displayName": "Levent Klasik",
        "language": "tr_TR",
        "gender": "male",
        "version": "Klasik",
        "description": "En eski klasik Sestek Levent 16 kHz Türkçe erkek sesi (kompakt parametrik ses).",
        "spdFile": "levent_klasik.spd",
        "archiveFile": "levent_klasik.zip",
        "downloadUrl": "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/levent_klasik.zip",
        "spdSize": 118618996,
        "spdSha256": "0639f7620d281b9a6022229591c6b48a84fbc12e2aa19ad514c3630c2d8f4430",
        "archiveSize": 106070609,
        "archiveSha256": "cc3b558d64f252d03b7f4769b0e2c6a1eaab0898b616428071752cb3b3e5d489"
    },
    {
        "id": "sinan25",
        "name": "Sinan",
        "displayName": "Sinan",
        "language": "tr_TR",
        "gender": "male",
        "version": "2.5",
        "description": "Sestek Sinan 2.5 yüksek kaliteli Türkçe erkek sesi.",
        "spdFile": "sinan25.spd",
        "spdSize": 1632339455,
        "spdSha256": "0207725055cdbff0a620eae3d07f1f469c0adc3c950f9baafb99caf845ead47c",
        "archiveFile": "sinan25.zip",
        "archiveSize": 1086864571,
        "archiveSha256": "ecec252ed3478c0b70eb51aef77288192a12cf0ed3910a9131dffeaecf7f9e49",
        "downloadUrl": "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/sinan25.zip"
    },
    {
        "id": "ersin16k",
        "name": "Ersin (16 kHz)",
        "displayName": "Ersin",
        "language": "tr_TR",
        "gender": "male",
        "version": "1.0",
        "description": "Klasik Sestek Ersin 16 kHz Türkçe erkek sesi.",
        "spdFile": "ersin16k.spd",
        "spdSize": 655574075,
        "spdSha256": "4fab5f42854395a90f4ca84a047a110332a3f6bcb6cc05847087cc9b02de1692",
        "archiveFile": "ersin16k.zip",
        "archiveSize": 394009397,
        "archiveSha256": "71ed9329c84e8d300db6413ad55b78574f598b590f5f62fe14557622e7cb04ef",
        "downloadUrl": "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1/ersin16k.zip"
    }
]


@dataclass
class VoiceEntry:
	id: str
	name: str
	display_name: str
	language: str = "tr_TR"
	gender: str = ""
	version: str = ""
	description: str = ""
	spd_file: str = ""
	spd_size: int = 0
	spd_sha256: str = ""
	archive_file: str = ""
	archive_size: int = 0
	archive_sha256: str = ""
	download_url: str = ""
	extra: Dict[str, object] = field(default_factory=dict)

	@classmethod
	def from_dict(cls, data: Dict[str, object]) -> "VoiceEntry":
		vid = str(data.get("id", "")).strip()
		name = str(data.get("name", vid)).strip() or vid
		display_name = str(data.get("displayName", name)).strip() or name
		spd_file = str(data.get("spdFile", f"{vid}.spd")).strip() or f"{vid}.spd"
		archive_file = str(data.get("archiveFile", f"{vid}.zip")).strip() or f"{vid}.zip"
		return cls(
			id=vid,
			name=name,
			display_name=display_name,
			language=str(data.get("language", "tr_TR")),
			gender=str(data.get("gender", "")),
			version=str(data.get("version", "")),
			description=str(data.get("description", "")),
			spd_file=os.path.basename(spd_file),
			spd_size=int(data.get("spdSize", 0) or 0),
			spd_sha256=str(data.get("spdSha256", "")).strip().lower(),
			archive_file=os.path.basename(archive_file),
			archive_size=int(data.get("archiveSize", 0) or 0),
			archive_sha256=str(data.get("archiveSha256", "")).strip().lower(),
			download_url=str(data.get("downloadUrl", "")).strip(),
		)


class DownloadCancelledError(Exception):
	pass


class ChecksumMismatchError(Exception):
	pass


def get_data_dir() -> str:
	try:
		import globalVars

		config_path = getattr(getattr(globalVars, "appArgs", None), "configPath", None)
		if config_path:
			path = os.path.join(config_path, "netSesTTS")
			os.makedirs(path, exist_ok=True)
			return path
	except Exception:
		pass
	appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
	path = os.path.join(appdata, "nvda", "netSesTTS")
	os.makedirs(path, exist_ok=True)
	return path


def get_voices_dir() -> str:
	path = os.path.join(get_data_dir(), "voices")
	os.makedirs(path, exist_ok=True)
	return path


def get_cache_dir() -> str:
	path = os.path.join(get_data_dir(), "downloads")
	os.makedirs(path, exist_ok=True)
	return path


def get_settings_path() -> str:
	return os.path.join(get_data_dir(), "settings.json")


def load_settings() -> Dict[str, object]:
	path = get_settings_path()
	defaults: Dict[str, object] = {
		"catalogUrl": DEFAULT_CATALOG_URL,
	}
	if not os.path.isfile(path):
		return defaults
	try:
		with open(path, "r", encoding="utf-8-sig") as f:
			data = json.load(f)
		if isinstance(data, dict):
			defaults.update(data)
	except Exception:
		pass
	return defaults


def save_settings(settings: Dict[str, object]) -> None:
	path = get_settings_path()
	tmp = path + ".tmp"
	with open(tmp, "w", encoding="utf-8") as f:
		json.dump(settings, f, indent=2, ensure_ascii=False)
	os.replace(tmp, path)


def get_catalog_url() -> str:
	url = str(load_settings().get("catalogUrl", DEFAULT_CATALOG_URL)).strip()
	return url or DEFAULT_CATALOG_URL


def set_catalog_url(url: str) -> None:
	settings = load_settings()
	cleaned = (url or "").strip()
	settings["catalogUrl"] = cleaned or DEFAULT_CATALOG_URL
	save_settings(settings)


def get_default_entries() -> List[VoiceEntry]:
	return [VoiceEntry.from_dict(v) for v in DEFAULT_VOICES]


def _known_entries_by_id() -> Dict[str, VoiceEntry]:
	return {e.id.lower(): e for e in get_default_entries()}


def is_valid_spd_file(path: str) -> bool:
	try:
		return os.path.isfile(path) and os.path.getsize(path) >= MIN_SPD_SIZE
	except OSError:
		return False


def get_installed_voices() -> Dict[str, Dict[str, str]]:
	"""Return ordered dict mapping lowercase voice_id -> {'id', 'name', 'language', 'path'}."""
	voices_dir = get_voices_dir()
	known = _known_entries_by_id()
	installed: Dict[str, Dict[str, str]] = {}

	# First add known voices in canonical display order
	for entry in get_default_entries():
		spd_path = os.path.join(voices_dir, entry.spd_file)
		if is_valid_spd_file(spd_path):
			installed[entry.id.lower()] = {
				"id": entry.id.lower(),
				"name": entry.name,
				"language": entry.language,
				"path": spd_path,
			}

	# Then discover any additional .spd files placed in voices_dir
	try:
		for fname in sorted(os.listdir(voices_dir)):
			if not fname.lower().endswith(".spd"):
				continue
			full_path = os.path.join(voices_dir, fname)
			if not is_valid_spd_file(full_path):
				continue
			stem = os.path.splitext(fname)[0].lower()
			if stem in installed:
				continue
			if stem in known:
				e = known[stem]
				installed[stem] = {
					"id": stem,
					"name": e.name,
					"language": e.language,
					"path": full_path,
				}
			else:
				installed[stem] = {
					"id": stem,
					"name": os.path.splitext(fname)[0],
					"language": "tr_TR",
					"path": full_path,
				}
	except OSError:
		pass

	return installed


def is_voice_installed(voice: VoiceEntry) -> bool:
	spd_path = os.path.join(get_voices_dir(), voice.spd_file)
	return is_valid_spd_file(spd_path)


def delete_voice(voice_id: str) -> bool:
	installed = get_installed_voices()
	info = installed.get(voice_id.lower())
	if not info:
		return False
	path = info["path"]
	if os.path.isfile(path):
		os.remove(path)
		return True
	return False


def _resolve_local_catalog_path(source: str) -> Optional[str]:
	if not source:
		return None
	if source.lower().startswith("file://"):
		parsed = urllib.parse.urlparse(source)
		path = urllib.request.url2pathname(parsed.path)
		if os.path.isdir(path):
			return os.path.join(path, "voices.json")
		return path
	if os.path.isdir(source):
		return os.path.join(source, "voices.json")
	if os.path.isfile(source):
		return source
	if len(source) >= 2 and source[1] == ":" or source.startswith("\\\\"):
		return source
	return None


def _is_allowed_remote_url(url: str) -> bool:
	parsed = urllib.parse.urlparse(url)
	scheme = parsed.scheme.lower()
	if scheme == "https":
		return True
	if scheme == "http" and (parsed.hostname or "").lower() in ("127.0.0.1", "localhost"):
		return True
	return False


def fetch_catalog(source: Optional[str] = None, timeout: int = 20) -> List[VoiceEntry]:
	"""Load voice catalog from HTTPS URL or local file/directory."""
	src = (source or get_catalog_url()).strip()
	local_path = _resolve_local_catalog_path(src)
	if local_path is not None:
		with open(local_path, "r", encoding="utf-8-sig") as f:
			raw = json.load(f)
		base_dir = os.path.dirname(os.path.abspath(local_path))
		entries = _parse_catalog_payload(raw, local_base_dir=base_dir)
		return entries

	if not _is_allowed_remote_url(src):
		raise ValueError(f"Unsupported catalog URL scheme: {src}")

	req = urllib.request.Request(src, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
	with urllib.request.urlopen(req, timeout=timeout) as resp:
		raw = json.loads(resp.read().decode("utf-8"))
	return _parse_catalog_payload(raw, local_base_dir=None)


def _parse_catalog_payload(raw: object, local_base_dir: Optional[str]) -> List[VoiceEntry]:
	if isinstance(raw, dict):
		items = raw.get("voices", [])
	elif isinstance(raw, list):
		items = raw
	else:
		raise ValueError("Invalid voices catalog format")

	entries: List[VoiceEntry] = []
	for item in items:
		if not isinstance(item, dict):
			continue
		entry = VoiceEntry.from_dict(item)
		if not entry.id:
			continue
		# When loaded from a local catalog directory and the archive sits right beside voices.json,
		# automatically use that local archive for closed-loop testing!
		if local_base_dir:
			local_zip = os.path.join(local_base_dir, entry.archive_file)
			if os.path.isfile(local_zip):
				entry.download_url = local_zip
		entries.append(entry)
	if not entries:
		raise ValueError("Catalog contains no valid voice entries")
	return entries


def _sha256_file(path: str, cancel_event: Optional[threading.Event] = None) -> str:
	h = hashlib.sha256()
	with open(path, "rb") as f:
		while True:
			if cancel_event and cancel_event.is_set():
				raise DownloadCancelledError()
			chunk = f.read(CHUNK_SIZE)
			if not chunk:
				break
			h.update(chunk)
	return h.hexdigest().lower()


def _extract_spd_from_zip(
	zip_path: str,
	target_spd_name: Optional[str],
	expected_spd_sha256: str,
	progress_cb: Optional[Callable[[str, int, int], None]],
	cancel_event: Optional[threading.Event],
) -> str:
	voices_dir = get_voices_dir()
	with zipfile.ZipFile(zip_path, "r") as zf:
		spd_members = [
			info
			for info in zf.infolist()
			if not info.is_dir() and info.filename.lower().endswith(".spd")
		]
		if not spd_members:
			raise ValueError("Archive does not contain any .spd voice file")
		member = max(spd_members, key=lambda m: m.file_size)
		out_name = os.path.basename(target_spd_name or os.path.basename(member.filename))
		if not out_name.lower().endswith(".spd"):
			out_name += ".spd"
		final_path = os.path.join(voices_dir, out_name)
		part_path = final_path + ".part"

		total = member.file_size
		extracted = 0
		h = hashlib.sha256()
		try:
			with zf.open(member, "r") as src, open(part_path, "wb") as dst:
				while True:
					if cancel_event and cancel_event.is_set():
						raise DownloadCancelledError()
					chunk = src.read(CHUNK_SIZE)
					if not chunk:
						break
					dst.write(chunk)
					h.update(chunk)
					extracted += len(chunk)
					if progress_cb:
						progress_cb("extract", extracted, total)

			if not is_valid_spd_file(part_path):
				raise ValueError("Extracted .spd file is too small or invalid")
			if expected_spd_sha256 and h.hexdigest().lower() != expected_spd_sha256.lower():
				raise ChecksumMismatchError(
					f"Extracted voice checksum mismatch (expected {expected_spd_sha256[:12]}, got {h.hexdigest()[:12]})"
				)
			os.replace(part_path, final_path)
			return final_path
		except Exception:
			try:
				if os.path.exists(part_path):
					os.remove(part_path)
			except OSError:
				pass
			raise


def download_and_install_voice(
	entry: VoiceEntry,
	progress_cb: Optional[Callable[[str, int, int], None]] = None,
	cancel_event: Optional[threading.Event] = None,
) -> str:
	"""
	Download (from HTTPS or local path), verify SHA-256, and extract voice .spd atomically.
	progress_cb(stage, done_bytes, total_bytes) where stage in ('download', 'verify', 'extract').
	"""
	url = entry.download_url.strip()
	if not url:
		raise ValueError(f"No download URL configured for voice {entry.id}")

	cache_dir = get_cache_dir()
	archive_tmp = os.path.join(cache_dir, f"{entry.id}.zip.part")

	try:
		local_src = _resolve_local_catalog_path(url)
		h = hashlib.sha256()

		if local_src is not None and os.path.isfile(local_src):
			total = os.path.getsize(local_src)
			done = 0
			with open(local_src, "rb") as src, open(archive_tmp, "wb") as dst:
				while True:
					if cancel_event and cancel_event.is_set():
						raise DownloadCancelledError()
					chunk = src.read(CHUNK_SIZE)
					if not chunk:
						break
					dst.write(chunk)
					h.update(chunk)
					done += len(chunk)
					if progress_cb:
						progress_cb("download", done, total)
		else:
			if not _is_allowed_remote_url(url):
				raise ValueError(f"Unsupported download URL scheme: {url}")
			req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
			with urllib.request.urlopen(req, timeout=60) as resp:
				cl = resp.headers.get("Content-Length")
				total = int(cl) if cl and cl.isdigit() else entry.archive_size
				done = 0
				with open(archive_tmp, "wb") as dst:
					while True:
						if cancel_event and cancel_event.is_set():
							raise DownloadCancelledError()
						chunk = resp.read(CHUNK_SIZE)
						if not chunk:
							break
						dst.write(chunk)
						h.update(chunk)
						done += len(chunk)
						if progress_cb:
							progress_cb("download", done, total)

		if progress_cb:
			progress_cb("verify", 1, 1)
		if entry.archive_sha256 and h.hexdigest().lower() != entry.archive_sha256.lower():
			raise ChecksumMismatchError(
				f"Archive SHA-256 mismatch (expected {entry.archive_sha256[:12]}, got {h.hexdigest()[:12]})"
			)

		if url.lower().endswith(".spd"):
			# Raw .spd direct download
			final_path = os.path.join(get_voices_dir(), entry.spd_file)
			os.replace(archive_tmp, final_path)
			return final_path

		return _extract_spd_from_zip(
			zip_path=archive_tmp,
			target_spd_name=entry.spd_file,
			expected_spd_sha256=entry.spd_sha256,
			progress_cb=progress_cb,
			cancel_event=cancel_event,
		)
	finally:
		try:
			if os.path.exists(archive_tmp):
				os.remove(archive_tmp)
		except OSError:
			pass


def import_local_voice_file(
	file_path: str,
	progress_cb: Optional[Callable[[str, int, int], None]] = None,
	cancel_event: Optional[threading.Event] = None,
) -> str:
	"""Import a local .zip voice archive or raw .spd file into NVDA's voice folder."""
	if not os.path.isfile(file_path):
		raise FileNotFoundError(file_path)

	lower = file_path.lower()
	if lower.endswith(".zip"):
		base_stem = os.path.splitext(os.path.basename(file_path))[0].lower()
		known = _known_entries_by_id().get(base_stem)
		target_name = known.spd_file if known else None
		expected_spd = known.spd_sha256 if known else ""
		return _extract_spd_from_zip(
			zip_path=file_path,
			target_spd_name=target_name,
			expected_spd_sha256=expected_spd,
			progress_cb=progress_cb,
			cancel_event=cancel_event,
		)

	if lower.endswith(".spd"):
		if not is_valid_spd_file(file_path):
			raise ValueError("Selected .spd file is too small or invalid")
		voices_dir = get_voices_dir()
		final_path = os.path.join(voices_dir, os.path.basename(file_path))
		if os.path.abspath(final_path).lower() == os.path.abspath(file_path).lower():
			return final_path
		part_path = final_path + ".part"
		total = os.path.getsize(file_path)
		copied = 0
		try:
			with open(file_path, "rb") as src, open(part_path, "wb") as dst:
				while True:
					if cancel_event and cancel_event.is_set():
						raise DownloadCancelledError()
					chunk = src.read(CHUNK_SIZE)
					if not chunk:
						break
					dst.write(chunk)
					copied += len(chunk)
					if progress_cb:
						progress_cb("extract", copied, total)
			os.replace(part_path, final_path)
			return final_path
		except Exception:
			try:
				if os.path.exists(part_path):
					os.remove(part_path)
			except OSError:
				pass
			raise

	raise ValueError("Unsupported file type; select a .zip or .spd file")


def format_size(num_bytes: int) -> str:
	if num_bytes <= 0:
		return "-"
	mb = num_bytes / (1024 * 1024)
	if mb >= 1024:
		return f"{mb / 1024:.2f} GB"
	return f"{mb:.1f} MB"
