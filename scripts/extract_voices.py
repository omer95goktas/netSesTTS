#!/usr/bin/env python3
"""
Extract Sestek .spd voice files from local InstallShield .exe installers,
verify each voice loads and synthesizes via NetOkurTts.dll,
and package them as clean .zip archives + voices.json catalog with SHA-256 checksums.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib

SOURCE_DIR = pathlib.Path(r"C:\Users\gokta\bulut dışı\NVDA eklenti")
OUT_VOICES_DIR = pathlib.Path(r"C:\Users\gokta\.gemini\antigravity\scratch\netSesTTS\dist\voices")
SEVEN_ZIP = pathlib.Path(r"C:\Program Files\7-Zip\7z.exe")
NETOKUR_DLL_X64 = pathlib.Path(r"C:\Program Files\NetOkur\engine\x64\NetOkurTts.dll")
LEXICON_PATH = pathlib.Path(r"C:\Program Files\NetOkur\data\Own\word_lexicon.tsv")

GITHUB_RELEASE_BASE = "https://github.com/omer95goktas/netSesTTS/releases/download/voices-v1"

VOICE_DEFS = [
    {
        "id": "levent16k",
        "name": "Levent (16 kHz)",
        "displayName": "Levent",
        "language": "tr_TR",
        "gender": "male",
        "version": "1.0",
        "description": "Klasik Sestek Levent 16 kHz Türkçe erkek sesi (hafif parametrik ses).",
        "exe": "levent 1.0.exe",
        "zipName": "levent16k.zip",
    },
    {
        "id": "ersin16k",
        "name": "Ersin (16 kHz)",
        "displayName": "Ersin",
        "language": "tr_TR",
        "gender": "male",
        "version": "1.0",
        "description": "Klasik Sestek Ersin 16 kHz Türkçe erkek sesi.",
        "exe": "ersin 1.0.exe",
        "zipName": "ersin16k.zip",
    },
    {
        "id": "gul16k",
        "name": "Gül (16 kHz)",
        "displayName": "Gül",
        "language": "tr_TR",
        "gender": "female",
        "version": "1.0.0.5",
        "description": "Klasik Sestek Gül 16 kHz Türkçe kadın sesi.",
        "exe": "Sestek_Gul16k_1.0.0.5.exe",
        "zipName": "gul16k.zip",
    },
    {
        "id": "sinan25",
        "name": "Sinan",
        "displayName": "Sinan",
        "language": "tr_TR",
        "gender": "male",
        "version": "2.5",
        "description": "Sestek Sinan 2.5 yüksek kaliteli Türkçe erkek sesi.",
        "exe": "sinan 2.5.exe",
        "zipName": "sinan25.zip",
    },
    {
        "id": "gul_premium",
        "name": "Gül HD Premium (3.0)",
        "displayName": "Gül HD Premium",
        "language": "tr_TR",
        "gender": "female",
        "version": "3.0",
        "description": "Sestek Gül 3.0 yüksek kaliteli (HD Premium) Türkçe kadın sesi.",
        "exe": "gül premium 3.0.exe",
        "zipName": "gul_premium.zip",
    },
]

SWAP_INV_TABLE = bytes((~(((b >> 4) | (b << 4)) & 0xFF)) & 0xFF for b in range(256))
IS_MAGIC = b"\x13\x35\x86\x07"


def extract_msi_from_issetupstream(exe_path: pathlib.Path, work_dir: pathlib.Path) -> pathlib.Path:
    with open(exe_path, "rb") as f:
        head = f.read(4096)
        pe = struct.unpack_from("<I", head, 0x3C)[0]
        nsec = struct.unpack_from("<H", head, pe + 6)[0]
        opt_sz = struct.unpack_from("<H", head, pe + 20)[0]
        sec_off = pe + 24 + opt_sz
        max_end = max(
            struct.unpack_from("<II", head, sec_off + i * 40 + 16)[0]
            + struct.unpack_from("<II", head, sec_off + i * 40 + 16)[1]
            for i in range(nsec)
        )
        f.seek(max_end)
        hdr = f.read(46)
        if hdr[:14] != b"ISSetupStream\x00":
            raise RuntimeError(f"Not an ISSetupStream installer: {exe_path}")
        num_files, _hflags = struct.unpack_from("<HH", hdr, 14)

        for _ in range(num_files):
            eh = f.read(24)
            fn_len, eflags, _unk2, sz = struct.unpack_from("<IIHQ", eh, 0)
            name = f.read(fn_len).decode("utf-16le")
            data_pos = f.tell()
            if name.lower().endswith(".msi"):
                name_b = name.encode("ascii")
                seed = bytes(name_b[i] ^ IS_MAGIC[i % 4] for i in range(len(name_b)))
                key1024 = bytes(seed[i % len(seed)] for i in range(1024))
                key_int = int.from_bytes(key1024, "little")

                out_msi = work_dir / name
                decomp = zlib.decompressobj()
                rem = sz
                is_zlib = None
                with open(out_msi, "wb") as out:
                    while rem > 0:
                        chunk = f.read(min(rem, 4 * 1024 * 1024))
                        if not chunk:
                            break
                        rem -= len(chunk)
                        t = chunk.translate(SWAP_INV_TABLE)
                        buf = bytearray(len(t))
                        for off in range(0, len(t), 1024):
                            blk = t[off : off + 1024]
                            n = len(blk)
                            if n == 1024:
                                buf[off : off + 1024] = (
                                    int.from_bytes(blk, "little") ^ key_int
                                ).to_bytes(1024, "little")
                            else:
                                k = int.from_bytes(key1024[:n], "little")
                                buf[off : off + n] = (
                                    int.from_bytes(blk, "little") ^ k
                                ).to_bytes(n, "little")
                        if is_zlib is None:
                            is_zlib = bytes(buf[:2]) in (b"\x78\x9c", b"\x78\xda", b"\x78\x01", b"\x78\x5e")
                        if is_zlib:
                            out.write(decomp.decompress(buf))
                        else:
                            out.write(buf)
                    if is_zlib:
                        out.write(decomp.flush())
                return out_msi
            f.seek(data_pos + sz)
    raise RuntimeError(f"No .msi stream found in {exe_path}")


def extract_spd_from_msi(msi_path: pathlib.Path, work_dir: pathlib.Path) -> pathlib.Path:
    cab_dir = work_dir / "msi_out"
    cab_dir.mkdir(exist_ok=True)
    # Extract all .cab files from MSI
    res = subprocess.run(
        [str(SEVEN_ZIP), "e", "-y", f"-o{cab_dir}", str(msi_path), "*.cab"],
        capture_output=True,
        text=True,
    )
    cabs = sorted(cab_dir.glob("*.cab"))
    if not cabs:
        # Try extracting everything if cab has unusual name (e.g. Cabs.w1.cab or Data1.cab)
        res = subprocess.run(
            [str(SEVEN_ZIP), "l", str(msi_path)],
            capture_output=True,
            text=True,
        )
        raise RuntimeError(f"No .cab found in {msi_path}:\n{res.stdout[:2000]}")

    spd_dir = work_dir / "spd_out"
    spd_dir.mkdir(exist_ok=True)
    for cab in cabs:
        subprocess.run(
            [str(SEVEN_ZIP), "e", "-y", f"-o{spd_dir}", str(cab), "*.spd"],
            capture_output=True,
            text=True,
            check=False,
        )
    spds = sorted(spd_dir.glob("*.spd"))
    if not spds:
        # Sometimes cab contains files with MSI short/key names; extract all from largest cab and inspect
        largest_cab = max(cabs, key=lambda p: p.stat().st_size)
        subprocess.run(
            [str(SEVEN_ZIP), "e", "-y", f"-o{spd_dir}", str(largest_cab)],
            capture_output=True,
            text=True,
            check=True,
        )
        # Find largest file or *.spd
        all_files = [p for p in spd_dir.iterdir() if p.is_file()]
        spds = [p for p in all_files if p.suffix.lower() == ".spd"]
        if not spds and all_files:
            spds = [max(all_files, key=lambda p: p.stat().st_size)]
    if not spds:
        raise RuntimeError(f"No .spd found inside cabs of {msi_path}")
    return max(spds, key=lambda p: p.stat().st_size)


def verify_voice_with_engine(spd_path: pathlib.Path) -> tuple[int, float]:
    """Load the .spd via NetOkurTts.dll x64 and synthesize a test phrase."""
    ole32 = ctypes.oledll.ole32
    ole32.CoInitializeEx(None, 0)
    CoTaskMemAlloc = ctypes.windll.ole32.CoTaskMemAlloc
    CoTaskMemAlloc.argtypes = [ctypes.c_size_t]
    CoTaskMemAlloc.restype = ctypes.c_void_p

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def make_guid(d1, d2, d3, d4):
        return GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))

    CLSID_NetOkurTts = make_guid(0x3B1D760B, 0x6931, 0x461F, [0xB8, 0xCF, 0xD3, 0x6A, 0x19, 0x96, 0x85, 0x24])
    IID_IClassFactory = make_guid(0x00000001, 0x0000, 0x0000, [0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46])
    IID_ISpTTSEngine = make_guid(0xA74D7C8E, 0x4CC5, 0x4F2F, [0xA6, 0xEB, 0x80, 0x4D, 0xEE, 0x18, 0x50, 0x0E])
    IID_ISpObjectWithToken = make_guid(0x5B559F40, 0xE952, 0x11D2, [0xBB, 0x91, 0x00, 0xC0, 0x4F, 0x8E, 0xE6, 0xC0])
    SPDFID_WaveFormatEx = make_guid(0xC31ADBAE, 0x527F, 0x4FF5, [0xA2, 0x30, 0xF6, 0x2B, 0xB6, 0x1F, 0xF7, 0x0C])

    dll = ctypes.WinDLL(str(NETOKUR_DLL_X64))
    DllGetClassObject = dll.DllGetClassObject
    DllGetClassObject.argtypes = [ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    DllGetClassObject.restype = ctypes.c_long

    def vcall(obj, idx, restype, argtypes, *args):
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])
        return fn(obj, *args)

    factory = ctypes.c_void_p()
    hr = DllGetClassObject(ctypes.byref(CLSID_NetOkurTts), ctypes.byref(IID_IClassFactory), ctypes.byref(factory))
    if hr != 0:
        raise RuntimeError(f"DllGetClassObject failed: {hr:#x}")

    engine = ctypes.c_void_p()
    hr = vcall(factory, 3, ctypes.c_long, [ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)], None, ctypes.byref(IID_ISpTTSEngine), ctypes.byref(engine))
    if hr != 0:
        raise RuntimeError(f"CreateInstance failed: {hr:#x}")

    with_tok = ctypes.c_void_p()
    hr = vcall(engine, 0, ctypes.c_long, [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(IID_ISpObjectWithToken), ctypes.byref(with_tok))
    if hr != 0:
        raise RuntimeError(f"QI ISpObjectWithToken failed: {hr:#x}")

    token_vals = {
        "NetOkurBackend": "own",
        "NetOkurVoicePath": str(spd_path),
        "NetOkurLexiconPath": str(LEXICON_PATH),
    }

    QI_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
    ADDREF_T = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)
    GETSTR_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p))
    DUMMY_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)

    def tok_qi(this, riid, ppv): return -2147467262
    def tok_ar(this): return 1
    def tok_getstr(this, name, out_ptr):
        val = token_vals.get(name)
        if val is None:
            out_ptr[0] = None
            return -2147200966
        enc = (val + "\0").encode("utf-16le")
        mem = CoTaskMemAlloc(len(enc))
        ctypes.memmove(mem, enc, len(enc))
        out_ptr[0] = mem
        return 0
    def tok_dummy(this): return -2147467263

    tok_cbs = [QI_T(tok_qi), ADDREF_T(tok_ar), ADDREF_T(tok_ar)] + [DUMMY_T(tok_dummy)] * 25
    tok_cbs[6] = GETSTR_T(tok_getstr)
    tok_vtbl = (ctypes.c_void_p * len(tok_cbs))(*[ctypes.cast(cb, ctypes.c_void_p) for cb in tok_cbs])
    tok_obj = ctypes.c_void_p(ctypes.addressof(tok_vtbl))

    hr = vcall(with_tok, 3, ctypes.c_long, [ctypes.c_void_p], ctypes.byref(tok_obj))
    vcall(with_tok, 2, wt.ULONG, [])
    if hr != 0:
        vcall(engine, 2, wt.ULONG, [])
        raise RuntimeError(f"SetObjectToken failed for {spd_path}: {hr:#x}")

    total_bytes = [0]

    class SPEVENT(ctypes.Structure):
        _fields_ = [("eEventId", wt.WORD), ("elParamType", wt.WORD), ("ulStreamNum", wt.ULONG), ("ullAudioStreamOffset", ctypes.c_uint64), ("wParam", ctypes.c_size_t), ("lParam", ctypes.c_ssize_t)]

    ADDEV_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(SPEVENT), wt.ULONG)
    GETINT_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64))
    GETACT_T = ctypes.WINFUNCTYPE(wt.DWORD, ctypes.c_void_p)
    WRITE_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG))
    GETRATE_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wt.LONG))
    GETVOL_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wt.USHORT))
    GETSKIP_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(wt.LONG))
    COMPSKIP_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.LONG)

    def site_addev(this, evs, cnt): return 0
    def site_getint(this, out): out[0] = 0; return 0
    def site_getact(this): return 0
    def site_write(this, buf, cb, written):
        total_bytes[0] += cb
        if written: written[0] = cb
        return 0
    def site_getrate(this, out): out[0] = 0; return 0
    def site_getvol(this, out): out[0] = 100; return 0
    def site_getskip(this, t, n): return -2147467263
    def site_compskip(this, n): return 0

    site_cbs = [
        QI_T(tok_qi), ADDREF_T(tok_ar), ADDREF_T(tok_ar),
        ADDEV_T(site_addev), GETINT_T(site_getint),
        GETACT_T(site_getact), WRITE_T(site_write),
        GETRATE_T(site_getrate), GETVOL_T(site_getvol),
        GETSKIP_T(site_getskip), COMPSKIP_T(site_compskip),
    ]
    site_vtbl = (ctypes.c_void_p * len(site_cbs))(*[ctypes.cast(cb, ctypes.c_void_p) for cb in site_cbs])
    site_obj = ctypes.c_void_p(ctypes.addressof(site_vtbl))

    class WAVEFORMATEX(ctypes.Structure):
        _fields_ = [("wFormatTag", wt.WORD), ("nChannels", wt.WORD), ("nSamplesPerSec", wt.DWORD), ("nAvgBytesPerSec", wt.DWORD), ("nBlockAlign", wt.WORD), ("wBitsPerSample", wt.WORD), ("cbSize", wt.WORD)]
    class SPVPITCH(ctypes.Structure):
        _fields_ = [("MiddleAdj", wt.LONG), ("RangeAdj", wt.LONG)]
    class SPVCONTEXT(ctypes.Structure):
        _fields_ = [("pCategory", ctypes.c_wchar_p), ("pBefore", ctypes.c_wchar_p), ("pAfter", ctypes.c_wchar_p)]
    class SPVSTATE(ctypes.Structure):
        _fields_ = [("eAction", ctypes.c_int), ("LangID", wt.WORD), ("wReserved", wt.WORD), ("EmphAdj", wt.LONG), ("RateAdj", wt.LONG), ("Volume", wt.ULONG), ("PitchAdj", SPVPITCH), ("SilenceMSecs", wt.ULONG), ("pPhoneIds", ctypes.c_void_p), ("ePartOfSpeech", ctypes.c_int), ("Context", SPVCONTEXT)]
    class SPVTEXTFRAG(ctypes.Structure):
        pass
    SPVTEXTFRAG._fields_ = [("pNext", ctypes.POINTER(SPVTEXTFRAG)), ("State", SPVSTATE), ("pTextStart", ctypes.c_wchar_p), ("ulTextLen", wt.ULONG), ("ulTextSrcOffset", wt.ULONG)]

    wfx = WAVEFORMATEX(1, 1, 16000, 32000, 2, 16, 0)
    txt = ctypes.create_unicode_buffer("Merhaba, Net Ses testi.")
    frag = SPVTEXTFRAG()
    frag.State.eAction = 0
    frag.State.Volume = 100
    frag.pTextStart = ctypes.cast(txt, ctypes.c_wchar_p)
    frag.ulTextLen = len(txt.value)

    hr = vcall(engine, 3, ctypes.c_long, [wt.DWORD, ctypes.POINTER(GUID), ctypes.POINTER(WAVEFORMATEX), ctypes.POINTER(SPVTEXTFRAG), ctypes.c_void_p], 0, ctypes.byref(SPDFID_WaveFormatEx), ctypes.byref(wfx), ctypes.byref(frag), ctypes.byref(site_obj))
    vcall(engine, 2, wt.ULONG, [])
    if hr != 0 or total_bytes[0] < 16000:
        raise RuntimeError(f"Synthesis failed for {spd_path}: hr={hr:#x}, bytes={total_bytes[0]}")
    return total_bytes[0], total_bytes[0] / 32000.0


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    OUT_VOICES_DIR.mkdir(parents=True, exist_ok=True)
    catalog_voices = []

    for v in VOICE_DEFS:
        t0 = time.time()
        exe_path = SOURCE_DIR / v["exe"]
        if not exe_path.is_file():
            raise FileNotFoundError(f"Missing installer: {exe_path}")
        zip_path = OUT_VOICES_DIR / v["zipName"]
        print(f"\n=== Processing {v['id']} ({exe_path.name}) ===", flush=True)

        with tempfile.TemporaryDirectory(prefix=f"netses_{v['id']}_") as td:
            work_dir = pathlib.Path(td)
            print("  [1/4] Extracting MSI from ISSetupStream...", flush=True)
            msi_path = extract_msi_from_issetupstream(exe_path, work_dir)
            print(f"        MSI: {msi_path.name} ({msi_path.stat().st_size:,} B)", flush=True)

            print("  [2/4] Extracting .spd from MSI CAB...", flush=True)
            spd_path = extract_spd_from_msi(msi_path, work_dir)
            spd_name = f"{v['id']}.spd"
            spd_size = spd_path.stat().st_size
            print(f"        SPD: {spd_path.name} -> {spd_name} ({spd_size:,} B)", flush=True)

            # Remove MSI + CABs immediately to minimize peak disk usage
            msi_path.unlink(missing_ok=True)
            shutil.rmtree(work_dir / "msi_out", ignore_errors=True)

            print("  [3/4] Verifying synthesis with NetOkurTts.dll...", flush=True)
            pcm_bytes, dur = verify_voice_with_engine(spd_path)
            print(f"        Verified! Synthesized {pcm_bytes:,} bytes ({dur:.2f}s PCM)", flush=True)

            spd_sha256 = sha256_file(spd_path)

            print(f"  [4/4] Packaging {zip_path.name} (ZIP deflate via 7z)...", flush=True)
            # Rename spd_path to canonical name inside temp dir so zip holds canonical <id>.spd
            canonical_spd = spd_path.with_name(spd_name)
            if canonical_spd != spd_path:
                spd_path.rename(canonical_spd)
            if zip_path.exists():
                zip_path.unlink()
            # Use 7z -tzip -mx=5 for fast multithreaded standard ZIP (fully compatible with Python zipfile)
            subprocess.run(
                [str(SEVEN_ZIP), "a", "-tzip", "-mx=5", "-mmt=on", str(zip_path), str(canonical_spd)],
                capture_output=True,
                text=True,
                check=True,
            )

        zip_size = zip_path.stat().st_size
        zip_sha256 = sha256_file(zip_path)
        elapsed = time.time() - t0
        print(
            f"  DONE {v['id']} in {elapsed:.1f}s: zip={zip_size:,} B ({zip_size / (1024**2):.1f} MB) sha256={zip_sha256[:16]}...",
            flush=True,
        )

        if zip_size >= 2 * 1024 * 1024 * 1024:
            print(f"  WARNING: {zip_path.name} exceeds 2 GiB GitHub Release limit!", flush=True)

        catalog_voices.append(
            {
                "id": v["id"],
                "name": v["name"],
                "displayName": v["displayName"],
                "language": v["language"],
                "gender": v["gender"],
                "version": v["version"],
                "description": v["description"],
                "spdFile": spd_name,
                "spdSize": spd_size,
                "spdSha256": spd_sha256,
                "archiveFile": v["zipName"],
                "archiveSize": zip_size,
                "archiveSha256": zip_sha256,
                "downloadUrl": f"{GITHUB_RELEASE_BASE}/{v['zipName']}",
            }
        )

    catalog = {
        "schemaVersion": 1,
        "catalogName": "Net Ses TTS Voices",
        "releaseTag": "voices-v1",
        "voices": catalog_voices,
    }
    catalog_path = OUT_VOICES_DIR / "voices.json"
    catalog_path.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nCatalog written to: {catalog_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
