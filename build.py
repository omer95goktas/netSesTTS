#!/usr/bin/env python3
"""
Build script for Net Ses TTS NVDA Add-on.

Performs:
1. Optional sync of dist/voices/voices.json checksums & sizes into voiceCatalog.py.
2. Pure-Python compilation of addon/locale/*/LC_MESSAGES/nvda.po -> nvda.mo.
3. Generation of addon/manifest.ini and addon/locale/tr/manifest.ini from buildVars.py.
4. Packaging of dist/netSesTTS-<version>.nvda-addon (without any embedded .spd/.zip voices).
5. SHA-256 generation and NVDA Add-on Store metadata JSON output in store/.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import pathlib
import re
import struct
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
ADDON_DIR = ROOT / "addon"
DIST_DIR = ROOT / "dist"
STORE_DIR = ROOT / "store"
VOICES_JSON = DIST_DIR / "voices" / "voices.json"
VOICE_CATALOG_PY = ADDON_DIR / "synthDrivers" / "_netSesTTS" / "voiceCatalog.py"


def load_build_vars() -> dict:
    sys.path.insert(0, str(ROOT))
    import buildVars

    return buildVars.addon_info


def sync_voices_catalog_defaults() -> None:
    """If dist/voices/voices.json exists, embed its exact sizes & SHA-256 hashes into DEFAULT_VOICES."""
    if not VOICES_JSON.is_file():
        return
    data = json.loads(VOICES_JSON.read_text(encoding="utf-8"))
    voices = data.get("voices")
    if not voices:
        return
    # Canonical display order: Gül family, Levent family, Sinan, Ersin (9 voices)
    order = [
        "gul16k", "klasik_gul", "gul_plus", "gul_premium",
        "levent16k", "levent_plus", "levent_klasik",
        "sinan25", "ersin16k",
    ]
    by_id = {v["id"]: v for v in voices}
    ordered = [by_id[vid] for vid in order if vid in by_id] + [
        v for v in voices if v["id"] not in order
    ]
    src = VOICE_CATALOG_PY.read_text(encoding="utf-8")
    formatted = json.dumps(ordered, indent=4, ensure_ascii=False)
    # Replace DEFAULT_VOICES block cleanly
    pattern = re.compile(
        r"DEFAULT_VOICES:\s*List\[Dict\[str,\s*object\]\]\s*=\s*\[.*?\]\n\n\n@dataclass",
        re.DOTALL,
    )
    replacement = f"DEFAULT_VOICES: List[Dict[str, object]] = {formatted}\n\n\n@dataclass"
    new_src, count = pattern.subn(replacement, src, count=1)
    if count != 1:
        raise RuntimeError("Could not locate DEFAULT_VOICES block in voiceCatalog.py")
    VOICE_CATALOG_PY.write_text(new_src, encoding="utf-8")
    print(f"Synced {len(ordered)} voices from {VOICES_JSON.name} into voiceCatalog.py")


def parse_po(po_path: pathlib.Path) -> dict[str, str]:
    """Minimal GNU gettext .po parser supporting multiline quoted strings."""
    messages: dict[str, str] = {}
    state = None
    msgid_parts: list[str] = []
    msgstr_parts: list[str] = []

    def commit():
        if state is not None:
            k = "".join(msgid_parts)
            v = "".join(msgstr_parts)
            messages[k] = v

    for raw_line in po_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("msgid "):
            commit()
            state = "id"
            msgid_parts = [ast.literal_eval(line[6:].strip())]
            msgstr_parts = []
        elif line.startswith("msgstr "):
            state = "str"
            msgstr_parts = [ast.literal_eval(line[7:].strip())]
        elif line.startswith('"') and state == "id":
            msgid_parts.append(ast.literal_eval(line))
        elif line.startswith('"') and state == "str":
            msgstr_parts.append(ast.literal_eval(line))
    commit()
    return messages


def write_mo(messages: dict[str, str], mo_path: pathlib.Path) -> None:
    """Write standard little-endian GNU gettext binary .mo file."""
    # Sort by UTF-8 encoded msgid bytes as required by gettext binary search.
    items = sorted(
        ((k.encode("utf-8"), v.encode("utf-8")) for k, v in messages.items() if v or k == ""),
        key=lambda kv: kv[0],
    )
    n = len(items)
    header_size = 28
    orig_table_off = header_size
    trans_table_off = orig_table_off + n * 8
    ids_off = trans_table_off + n * 8

    orig_entries = []
    trans_entries = []
    id_blob = bytearray()
    str_blob = bytearray()

    for k, v in items:
        orig_entries.append((len(k), ids_off + len(id_blob)))
        id_blob.extend(k)
        id_blob.append(0)

    strs_off = ids_off + len(id_blob)
    for k, v in items:
        trans_entries.append((len(v), strs_off + len(str_blob)))
        str_blob.extend(v)
        str_blob.append(0)

    out = bytearray()
    out.extend(struct.pack("<Iiiiiii", 0x950412DE, 0, n, orig_table_off, trans_table_off, 0, 0))
    for length, offset in orig_entries:
        out.extend(struct.pack("<ii", length, offset))
    for length, offset in trans_entries:
        out.extend(struct.pack("<ii", length, offset))
    out.extend(id_blob)
    out.extend(str_blob)
    mo_path.write_bytes(bytes(out))


def compile_locales() -> None:
    locale_dir = ADDON_DIR / "locale"
    if not locale_dir.is_dir():
        return
    for po_path in locale_dir.rglob("*.po"):
        mo_path = po_path.with_suffix(".mo")
        msgs = parse_po(po_path)
        write_mo(msgs, mo_path)
        print(f"Compiled {po_path.relative_to(ROOT)} -> {mo_path.relative_to(ROOT)} ({len(msgs)} entries)")


def write_manifests(info: dict) -> None:
    desc_quoted = '"""' + info["addon_description"].strip() + '"""'
    changelog_quoted = '"""' + info["addon_changelog"].strip() + '"""'
    manifest = "\n".join(
        [
            f'name = {info["addon_name"]}',
            f'summary = "{info["addon_summary"]}"',
            f"description = {desc_quoted}",
            f'author = "{info["addon_author"]}"',
            f'url = {info["addon_url"]}',
            f'version = {info["addon_version"]}',
            f"changelog = {changelog_quoted}",
            f'docFileName = {info["addon_docFileName"]}',
            f'minimumNVDAVersion = {info["addon_minimumNVDAVersion"]}',
            f'lastTestedNVDAVersion = {info["addon_lastTestedNVDAVersion"]}',
            f'updateChannel = {info["addon_updateChannel"] or "None"}',
        ]
    ) + "\n"
    (ADDON_DIR / "manifest.ini").write_text(manifest, encoding="utf-8")

    # Localized Turkish manifest
    tr_dir = ADDON_DIR / "locale" / "tr"
    tr_dir.mkdir(parents=True, exist_ok=True)
    desc_tr = '"""' + info["addon_description_tr"].strip() + '"""'
    changelog_tr = '"""' + info["addon_changelog_tr"].strip() + '"""'
    tr_manifest = "\n".join(
        [
            f'summary = "{info["addon_summary_tr"]}"',
            f"description = {desc_tr}",
            f"changelog = {changelog_tr}",
        ]
    ) + "\n"
    (tr_dir / "manifest.ini").write_text(tr_manifest, encoding="utf-8")
    print("Generated manifest.ini and locale/tr/manifest.ini")


def parse_version_tuple(ver_str: str) -> dict[str, int]:
    parts = [int(p) for p in ver_str.strip().split(".")]
    while len(parts) < 3:
        parts.append(0)
    return {"major": parts[0], "minor": parts[1], "patch": parts[2]}


def package_addon(info: dict) -> tuple[pathlib.Path, str]:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    addon_filename = f'{info["addon_name"]}-{info["addon_version"]}.nvda-addon'
    addon_path = DIST_DIR / addon_filename

    excluded_exts = {".pyc", ".pyo", ".po", ".spd", ".zip", ".part", ".tmp"}
    excluded_dirs = {"__pycache__"}

    with zipfile.ZipFile(addon_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path in sorted(ADDON_DIR.rglob("*")):
            if not file_path.is_file():
                continue
            if any(part in excluded_dirs for part in file_path.parts):
                continue
            if file_path.suffix.lower() in excluded_exts:
                continue
            rel = file_path.relative_to(ADDON_DIR).as_posix()
            zf.write(file_path, arcname=rel)

    sha = hashlib.sha256(addon_path.read_bytes()).hexdigest()
    (DIST_DIR / f"{addon_filename}.sha256").write_text(f"{sha}  {addon_filename}\n", encoding="utf-8")
    print(f"Packaged {addon_path} ({addon_path.stat().st_size:,} B)")
    print(f"SHA-256: {sha}")
    return addon_path, sha


def write_store_metadata(info: dict, addon_path: pathlib.Path, sha256: str) -> pathlib.Path:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    ver = info["addon_version"]
    name = info["addon_name"]
    download_url = f'{info["addon_sourceURL"]}/releases/download/v{ver}/{addon_path.name}'
    meta = {
        "addonId": name,
        "displayName": info["addon_summary"],
        "URL": download_url,
        "description": info["addon_description"].strip(),
        "changelog": info["addon_changelog"].strip(),
        "sha256": sha256,
        "homepage": info["addon_url"],
        "addonVersionName": ver,
        "addonVersionNumber": parse_version_tuple(ver),
        "minNVDAVersion": parse_version_tuple(info["addon_minimumNVDAVersion"]),
        "lastTestedVersion": parse_version_tuple(info["addon_lastTestedNVDAVersion"]),
        "channel": "stable",
        "publisher": "Ömer Göktaş",
        "sourceURL": info["addon_sourceURL"],
        "license": info["addon_license"],
        "licenseURL": info["addon_licenseURL"],
        "translations": [
            {
                "language": "tr",
                "displayName": info["addon_summary_tr"],
                "description": info["addon_description_tr"].strip(),
                "changelog": info["addon_changelog_tr"].strip(),
            }
        ],
    }
    out_path = STORE_DIR / f"{name}-{ver}.json"
    out_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote store metadata: {out_path}")
    return out_path


def main() -> int:
    info = load_build_vars()
    sync_voices_catalog_defaults()
    compile_locales()
    write_manifests(info)
    addon_path, sha = package_addon(info)
    write_store_metadata(info, addon_path, sha)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
