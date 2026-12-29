#!/usr/bin/env python3
"""
End-to-end verification tests for Net Ses TTS NVDA Add-on:
1. Verifies manifest.ini & locale/tr/manifest.ini formatting & NVDA Add-on Store rules.
2. Verifies gettext .mo file loads cleanly and translates key Turkish strings.
3. Verifies engine.py (NetOkurVoiceSession) synthesizes real PCM + bookmarks + rate/pitch/volume + instant cancel!
4. Verifies voiceCatalog.py local catalog fetch, SHA-256 verification, ZIP extraction, and installed voice detection.
5. Verifies SynthDriver (netSesTTS.py) with mocked NVDA runtime: speak, Say All indexes, cancel, pause, rateBoost, voice switching!
6. Verifies .nvda-addon ZIP contains NO .spd/.zip voice payloads and includes both x64 & x86 DLLs + Sestek permission files.
"""
from __future__ import annotations

import ast
import gettext
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import time
import types
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
ADDON_DIR = ROOT / "addon"
DIST_DIR = ROOT / "dist"


def _load_addon_version() -> str:
    sys.path.insert(0, str(ROOT))
    import buildVars

    return str(buildVars.addon_info["addon_version"])


def _extract_gettext_calls(py_path: pathlib.Path) -> set[str]:
    tree = ast.parse(py_path.read_text(encoding="utf-8-sig"), filename=str(py_path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            found.add(node.args[0].value)
    return found


def _parse_po_with_dups(po_path: pathlib.Path) -> tuple[dict[str, str], list[str]]:
    messages: dict[str, str] = {}
    dups: list[str] = []
    state = None
    msgid_parts: list[str] = []
    msgstr_parts: list[str] = []

    def commit():
        if state is not None:
            k = "".join(msgid_parts)
            v = "".join(msgstr_parts)
            if k in messages and k != "":
                dups.append(k)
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
    return messages, dups


def _mnemonic_of(label: str) -> str | None:
    cleaned = label.replace("&&", "")
    m = re.search(r"&(.)", cleaned)
    if not m:
        return None
    ch = m.group(1)
    return "i" if ch in ("I", "İ", "i", "ı") else ch.lower()


def _assert_unique_mnemonics(group_name: str, labels: list[str], forbidden: set[str] | None = None) -> None:
    seen: dict[str, str] = {}
    for lbl in labels:
        mn = _mnemonic_of(lbl)
        if not mn:
            continue
        if forbidden and mn in forbidden:
            raise AssertionError(f"{group_name}: mnemonic '&{mn}' in {lbl!r} collides with dialog button {forbidden}")
        if mn in seen:
            raise AssertionError(f"{group_name}: duplicate mnemonic '&{mn}' in {seen[mn]!r} and {lbl!r}")
        seen[mn] = lbl


def test_gettext_mo():
    po_path = ADDON_DIR / "locale" / "tr" / "LC_MESSAGES" / "nvda.po"
    mo_path = ADDON_DIR / "locale" / "tr" / "LC_MESSAGES" / "nvda.mo"
    assert mo_path.is_file(), f"Missing {mo_path}"
    po_msgs, dups = _parse_po_with_dups(po_path)
    assert not dups, f"Duplicate msgid entries in nvda.po: {dups}"

    with open(mo_path, "rb") as f:
        trans = gettext.GNUTranslations(f)
    assert trans.gettext("Net Ses TTS Voice Manager") == "Net Ses TTS Ses Yöneticisi"
    assert trans.gettext("&Download Voice") == "Sesi &İndir"
    assert trans.gettext("Installed") == "Yüklü"
    assert trans.gettext("Net Ses TTS Pronunciation Dictionary") == "Net Ses TTS Telaffuz Sözlüğü"
    assert trans.gettext("&Net Ses TTS") == "&Net Ses TTS"
    assert trans.gettext("&Voice Manager...") == "&Ses Yöneticisi..."
    assert trans.gettext("Pronunciation &Dictionary...") == "&Telaffuz Sözlüğü..."
    assert trans.gettext("Document &Reader && Audio Converter...") == "&Belge Okuyucu ve Ses Dönüştürücü..."
    assert trans.gettext("Send &Feedback...") == "&Geri Bildirim Gönder..."
    assert trans.gettext("Volu&me boost") == "Ses kazan&cı"

    all_strings: set[str] = set()
    for py_file in sorted(ADDON_DIR.rglob("*.py")):
        if "_vendor" in py_file.parts:
            continue
        all_strings.update(_extract_gettext_calls(py_file))

    missing = sorted(s for s in all_strings if s not in po_msgs or not po_msgs[s])
    assert not missing, f"Missing Turkish translations in nvda.po: {missing}"

    ph_re = re.compile(r"\{[a-zA-Z0-9_]+\}")
    for s in sorted(all_strings):
        tr = trans.gettext(s)
        assert tr == po_msgs[s], f"Compiled .mo mismatch for {s!r}: {tr!r} != {po_msgs[s]!r}"
        assert set(ph_re.findall(s)) == set(ph_re.findall(tr)), f"Placeholder mismatch for {s!r} -> {tr!r}"

    settings_en = [
        "Use &built-in and live Turkish pronunciation dictionary",
        "Automatically &update online pronunciation dictionary",
        "Read strictly literally (disable &engine's built-in abbreviations and units)",
        "Automatically &save exported audio next to source file",
        "Update &Dictionary Now",
        "&Manage Pronunciation Dictionary...",
        "Open &Voice Manager...",
        "Open Document &Reader...",
        "Open Voices &Folder",
        "&License and Usage Terms...",
    ]
    _assert_unique_mnemonics("Settings EN", settings_en, forbidden={"a"})
    _assert_unique_mnemonics("Settings TR", [trans.gettext(s) for s in settings_en], forbidden={"u"})

    dict_en_base = [
        "&Voice:",
        "&Show:",
        "Sea&rch:",
        "Dictionary &list:",
        "&Add...",
        "&Edit...",
        "&Disable",
        "E&nable All",
        "&Per Voice...",
        "Re&move Personal",
        "&Update Live",
        "&Close",
    ]
    _assert_unique_mnemonics("DictManager EN", dict_en_base)
    _assert_unique_mnemonics("DictManager TR", [trans.gettext(s) for s in dict_en_base])

    edit_en = ["&Word or phrase:", "&Pronunciation:"]
    _assert_unique_mnemonics("EntryEdit EN", edit_en)
    _assert_unique_mnemonics("EntryEdit TR", [trans.gettext(s) for s in edit_en])

    submenu_en = [
        "&Voice Manager...",
        "Pronunciation &Dictionary...",
        "Document &Reader && Audio Converter...",
        "Send &Feedback...",
    ]
    _assert_unique_mnemonics("ToolsSubmenu EN", submenu_en)
    _assert_unique_mnemonics("ToolsSubmenu TR", [trans.gettext(s) for s in submenu_en])

    reader_en_common = [
        "&Open File...",
        "Paste from Clip&board",
        "C&lear",
        "&Jump to chapter:",
        "&Voice:",
        "&Rate:",
        "Rate boos&t",
        "&Pitch:",
        "Volu&me boost",
        "Te&xt:",
        "&Stop",
        "Prev&ious",
        "&Next",
        "&Export (WAV/MP3)...",
        "C&ancel Export",
        "&Close",
    ]
    for play_lbl in ("Rea&d", "Pa&use", "Res&ume"):
        grp = reader_en_common + [play_lbl]
        _assert_unique_mnemonics(f"DocReader EN ({play_lbl})", grp)
        _assert_unique_mnemonics(f"DocReader TR ({play_lbl})", [trans.gettext(s) for s in grp])

    export_opts_en = [
        "&Format:",
        "&Bitrate:",
        "Pause between &paragraphs (ms):",
        "Automatically &save exported audio next to source file",
    ]
    _assert_unique_mnemonics("ExportOpts EN", export_opts_en)
    _assert_unique_mnemonics("ExportOpts TR", [trans.gettext(s) for s in export_opts_en])

    scope_en = ["Disable in &all voices (speak literally)", "Disable in selected &voices:"]
    _assert_unique_mnemonics("VoiceScope EN", scope_en)
    _assert_unique_mnemonics("VoiceScope TR", [trans.gettext(s) for s in scope_en])

    print(f"[PASS] Turkish gettext .mo catalog verified ({len(all_strings)}/100% strings + mnemonics)")


def test_addon_package():
    ver = _load_addon_version()
    addon_zip = DIST_DIR / f"netSesTTS-{ver}.nvda-addon"
    assert addon_zip.is_file(), f"Missing {addon_zip}"
    size_mb = addon_zip.stat().st_size / (1024 * 1024)
    assert size_mb < 10.0, f"Add-on too large ({size_mb:.2f} MB) - voices may be bundled!"
    with zipfile.ZipFile(addon_zip, "r") as zf:
        names = set(zf.namelist())
        manifest_en = zf.read("manifest.ini").decode("utf-8")
        manifest_tr = zf.read("locale/tr/manifest.ini").decode("utf-8")
        readme_tr = zf.read("doc/tr/readme.html").decode("utf-8")
        readme_en = zf.read("doc/en/readme.html").decode("utf-8")
        feedback_tr = zf.read("doc/tr/feedback.html").decode("utf-8")
        feedback_en = zf.read("doc/en/feedback.html").decode("utf-8")
    assert f"version = {ver}" in manifest_en, "manifest.ini version mismatch"
    assert f"Sürüm:</strong> {ver}" in readme_tr, "Turkish readme version mismatch"
    assert f"Version:</strong> {ver}" in readme_en, "English readme version mismatch"
    for label, fb in (("feedback_tr", feedback_tr), ("feedback_en", feedback_en)):
        assert "https://github.com/nvaccess/addon-datastore/discussions/13495" in fb, f"Missing discussions link in {label}"
        assert "mailto:mail@omergoktas.net" in fb, f"Missing email link in {label}"
        assert "apps.omergoktas.net" not in fb.lower(), f"Unexpected apps.omergoktas.net link in {label}"
    for label, blob in (("manifest_en", manifest_en), ("manifest_tr", manifest_tr), ("readme_tr", readme_tr), ("readme_en", readme_en)):
        low = blob.lower()
        for banned in ("geveze",):
            assert banned not in low, f"Unexpected token {banned!r} in {label}"
    required = {
        "manifest.ini",
        "locale/tr/manifest.ini",
        "locale/tr/LC_MESSAGES/nvda.mo",
        "doc/en/readme.html",
        "doc/en/license.html",
        "doc/en/feedback.html",
        "doc/tr/readme.html",
        "doc/tr/license.html",
        "doc/tr/feedback.html",
        "SESTEK_LICENSE_NOTICE.md",
        "synthDrivers/netSesTTS.py",
        "synthDrivers/_netSesTTS/__init__.py",
        "synthDrivers/_netSesTTS/audioExport.py",
        "synthDrivers/_netSesTTS/documentLoader.py",
        "synthDrivers/_netSesTTS/engine.py",
        "synthDrivers/_netSesTTS/liveDictionary.py",
        "synthDrivers/_netSesTTS/pronunciation.py",
        "synthDrivers/_netSesTTS/voiceCatalog.py",
        "synthDrivers/_netSesTTS/_vendor/__init__.py",
        "synthDrivers/_netSesTTS/_vendor/pypdf/__init__.py",
        "synthDrivers/_netSesTTS/_vendor/pypdf/LICENSE",
        "synthDrivers/_netSesTTS/engine/x64/NetOkurTts.dll",
        "synthDrivers/_netSesTTS/engine/x86/NetOkurTts.dll",
        "synthDrivers/_netSesTTS/data/word_lexicon.tsv",
        "synthDrivers/_netSesTTS/data/pronunciation_tr.tsv",
        "globalPlugins/netSesTTSManager/__init__.py",
        "globalPlugins/netSesTTSManager/dictionaryManagerDialog.py",
        "globalPlugins/netSesTTSManager/documentReaderDialog.py",
        "globalPlugins/netSesTTSManager/voiceManagerDialog.py",
    }
    missing = required - names
    assert not missing, f"Missing files in .nvda-addon: {missing}"
    forbidden = [n for n in names if n.lower().endswith((".spd", ".zip", ".po", ".pyc"))]
    assert not forbidden, f"Forbidden files inside .nvda-addon: {forbidden}"
    print(f"[PASS] .nvda-addon {ver} verified ({size_mb:.2f} MB, {len(names)} files, zero embedded voices)")


def test_engine_and_synthdriver():
    sys.path.insert(0, str(ADDON_DIR))
    from synthDrivers._netSesTTS import engine, liveDictionary, voiceCatalog

    assert engine.is_engine_available(), "Engine DLL not found for current Python arch"

    # Test with local voices.json if available, else fallback to installed NetOkur gul16ksm.spd
    voices_json = DIST_DIR / "voices" / "voices.json"
    with tempfile.TemporaryDirectory(prefix="netses_test_") as td:
        # Install minimal fake NVDA modules for testing SynthDriver
        fake_config_dir = pathlib.Path(td) / "nvda_cfg"
        fake_config_dir.mkdir()

        globalVars = types.ModuleType("globalVars")
        globalVars.appArgs = types.SimpleNamespace(configPath=str(fake_config_dir), secure=False)
        sys.modules["globalVars"] = globalVars

        addonHandler = types.ModuleType("addonHandler")
        addonHandler.initTranslation = lambda: None
        sys.modules["addonHandler"] = addonHandler
        import builtins
        builtins._ = lambda s: s

        config_mod = types.ModuleType("config")
        config_mod.conf = {"audio": {"outputDevice": "default"}, "speech": {"outputDevice": "default"}}
        sys.modules["config"] = config_mod

        logHandler = types.ModuleType("logHandler")
        class _Log:
            def info(self, *a, **k): pass
            def warning(self, *a, **k): pass
            def debugWarning(self, *a, **k): pass
            def error(self, *a, **k): print("LOG ERROR:", a, k)
        logHandler.log = _Log()
        sys.modules["logHandler"] = logHandler

        fed_bytes = []
        class FakeWavePlayer:
            WAVE_MAPPER = -1
            def __init__(self, channels, samplesPerSec, bitsPerSample, outputDevice):
                assert channels == 1 and samplesPerSec == 16000 and bitsPerSample == 16
                self.stopped = False
                self.paused = False
                self.closed = False
            def feed(self, data, size=None, onDone=None):
                fed_bytes.append(len(data))
                if onDone:
                    onDone()
            def idle(self): pass
            def stop(self): self.stopped = True
            def pause(self, sw): self.paused = sw
            def close(self): self.closed = True

        nvwave = types.ModuleType("nvwave")
        nvwave.WavePlayer = FakeWavePlayer
        nvwave.WAVE_MAPPER = -1
        sys.modules["nvwave"] = nvwave

        # Speech commands
        speech_pkg = types.ModuleType("speech")
        speech_cmds = types.ModuleType("speech.commands")
        class IndexCommand:
            def __init__(self, index): self.index = index
        class CharacterModeCommand:
            def __init__(self, state): self.state = state
        class BreakCommand:
            def __init__(self, time): self.time = time
        class _Prosody:
            def __init__(self, multiplier=1, offset=0, isDefault=False):
                self.multiplier = multiplier; self.offset = offset; self.isDefault = isDefault
        class PitchCommand(_Prosody): pass
        class RateCommand(_Prosody): pass
        class VolumeCommand(_Prosody): pass
        speech_cmds.IndexCommand = IndexCommand
        speech_cmds.CharacterModeCommand = CharacterModeCommand
        speech_cmds.BreakCommand = BreakCommand
        speech_cmds.PitchCommand = PitchCommand
        speech_cmds.RateCommand = RateCommand
        speech_cmds.VolumeCommand = VolumeCommand
        sys.modules["speech"] = speech_pkg
        sys.modules["speech.commands"] = speech_cmds

        # synthDriverHandler
        reached_indices = []
        done_events = []
        class _Notifier:
            def __init__(self, target): self._t = target
            def notify(self, **kw): self._t.append(kw)
        class VoiceInfo:
            def __init__(self, id, displayName, language=None):
                self.id = id; self.displayName = displayName; self.language = language
        class BaseSynthDriver:
            @staticmethod
            def VoiceSetting(): return "voice"
            @staticmethod
            def RateSetting(): return "rate"
            @staticmethod
            def RateBoostSetting(): return "rateBoost"
            @staticmethod
            def PitchSetting(): return "pitch"
            @staticmethod
            def VolumeSetting(): return "volume"
        sdh = types.ModuleType("synthDriverHandler")
        sdh.SynthDriver = BaseSynthDriver
        sdh.VoiceInfo = VoiceInfo
        sdh.synthIndexReached = _Notifier(reached_indices)
        sdh.synthDoneSpeaking = _Notifier(done_events)
        sys.modules["synthDriverHandler"] = sdh

        asu = types.ModuleType("autoSettingsUtils")
        asu_ds = types.ModuleType("autoSettingsUtils.driverSetting")
        class BooleanDriverSetting:
            def __init__(self, id, displayNameWithAccelerator, availableInSettingsRing=False, displayName=None, defaultVal=False, useConfig=True):
                self.id = id
                self.displayNameWithAccelerator = displayNameWithAccelerator
                self.availableInSettingsRing = availableInSettingsRing
                self.displayName = displayName or displayNameWithAccelerator.replace("&", "")
                self.defaultVal = defaultVal
                self.useConfig = useConfig
        asu_ds.BooleanDriverSetting = BooleanDriverSetting
        asu.driverSetting = asu_ds
        sys.modules["autoSettingsUtils"] = asu
        sys.modules["autoSettingsUtils.driverSetting"] = asu_ds

        # Test voiceCatalog local download & SHA-256 verification using levent16k.zip (fast, 128 MB)
        if voices_json.is_file():
            entries = voiceCatalog.fetch_catalog(str(voices_json))
            assert len(entries) == 9, f"Expected 9 voices in catalog, got {len(entries)}"
            entry_ids = {e.id for e in entries}
            expected_ids = {
                "gul16k", "klasik_gul", "gul_plus", "gul_premium",
                "levent16k", "levent_plus", "levent_klasik",
                "sinan25", "ersin16k",
            }
            assert entry_ids == expected_ids, f"Voice catalog IDs mismatch: {entry_ids}"
            assert set(liveDictionary.KNOWN_VOICE_IDS) == expected_ids, "KNOWN_VOICE_IDS mismatch"
            assert len(voiceCatalog.get_default_entries()) == 9, "DEFAULT_VOICES count mismatch"
            levent = [e for e in entries if e.id == "levent16k"][0]
            stages = set()
            out_spd = voiceCatalog.download_and_install_voice(
                levent,
                progress_cb=lambda st, d, t: stages.add(st),
            )
            assert os.path.isfile(out_spd)
            assert {"download", "verify", "extract"} <= stages
            print(f"[PASS] voiceCatalog verified download + SHA-256 + extract for levent16k ({stages})")
        else:
            # Copy installed NetOkur gul16ksm.spd
            src_spd = pathlib.Path(r"C:\Program Files\NetOkur\data\Own\gul16ksm.spd")
            voiceCatalog.import_local_voice_file(str(src_spd))

        # Test pronunciation lexicon INCLUDING exact NVDA builtin.dic CamelCase splitting!
        from synthDrivers._netSesTTS import pronunciation

        def simulate_nvda(text: str) -> str:
            return pronunciation.apply_pronunciation(pronunciation._nvda_builtin_split(text))

        assert simulate_nvda("YouTube") == "yutup"
        assert simulate_nvda("WhatsApp") == "vatsap"
        assert simulate_nvda("YouTube'da WhatsApp mesajı") == "yutup'da vatsap mesajı"
        assert simulate_nvda("WhatsApp Web ve YouTube Music") == "vatsap veb ve yutup müzik"
        assert simulate_nvda("Google Play Store ve Microsoft Edge") == "gugıl pley stor ve maykrosoft ec"
        assert simulate_nvda("GitHub OneDrive ChatGPT iPhone iCloud MacBook WiFi PowerPoint PowerShell") == (
            "githap vandrayv çet ci pi ti ayfon ayklaud mekbuk vayfay pavırpoynt pavırşel"
        )
        assert pronunciation.apply_pronunciation("https://youtube.com") == "https://yutup.kom"
        assert simulate_nvda("Gül HD Premium (3.0)") == "Gül HD premyum (3.0)"
        # Ensure native Turkish words are untouched!
        assert simulate_nvda("file çanta ile top oynayıp eve git") == "file çanta ile top oynayıp eve git"
        print("[PASS] Turkish foreign-word pronunciation lexicon verified (including NVDA builtin.dic CamelCase split!)")

        # Test 1.0.1 live dictionary sync, precedence, local disable/edit, speed, and HTTPS endpoint

        mock_srv = pathlib.Path(td) / "mock_dicts"
        mock_srv.mkdir()
        (mock_srv / "common_rules.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "platform": "nvda",
                    "context_overrides": {"ignored": "yes"},
                    "klasik_gul_download_enabled": True,
                    "words": {"commonword": "ortak", "layerword": "ortakkatman", "0": "sıfır", "15": "on beş", "2026": "iki bin yirmi altı"},
                    "phrases": {"iphone pro": "ayfon pro", "chat gpt": "çet ci pi ti"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (mock_srv / "gul16k_rules.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "platform": "nvda",
                    "words": {"layerword": "seskatman", "ci": "CI_YEDEK", "git": "git", "you": "yu", "google": "gugıl"},
                    "phrases": {"google play store": "gugıl piley stor"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        res_v1 = liveDictionary.sync_dictionaries(voice_ids=["gul16k"], base_url=str(mock_srv), include_common=True)
        assert all(not r.error for r in res_v1), f"Local sync errors: {res_v1}"
        assert all(r.updated for r in res_v1), f"Expected initial update: {res_v1}"
        assert liveDictionary.get_cached_version("common") == 1
        assert liveDictionary.get_cached_version("gul16k") == 1
        cached_common = liveDictionary.load_cached_dict("common")
        assert cached_common is not None and "context_overrides" not in cached_common
        assert "0" not in cached_common["words"] and "15" not in cached_common["words"] and "2026" not in cached_common["words"]

        # Second sync with no changes must be a no-op
        res_noop = liveDictionary.sync_dictionaries(voice_ids=["gul16k"], base_url=str(mock_srv), include_common=True)
        assert all(not r.error and not r.updated for r in res_noop)

        # Pure digits, times, dates, and Turkish apostrophe suffixes untouched
        assert pronunciation.apply_pronunciation("Saat 14:30, tarih 17.12.2026, 2026'da 15'te 0 ve 100.", "gul16k") == (
            "Saat 14:30, tarih 17.12.2026, 2026'da 15'te 0 ve 100."
        )
        # Layer precedence: voice live > common > builtin
        assert pronunciation.apply_pronunciation("commonword layerword", "gul16k") == "ortak seskatman"
        assert pronunciation.apply_pronunciation("layerword", "levent16k") == "ortakkatman"
        assert pronunciation.apply_pronunciation("Google Play Store", "gul16k") == "gugıl piley stor"
        # Zero double-substitution ("chat gpt" -> "çet ci pi ti" must NOT turn "ci" into "CI_YEDEK")
        assert pronunciation.apply_pronunciation("Chat GPT", "gul16k") == "çet ci pi ti"
        # Turkish uppercase İ in multi-word phrase
        assert pronunciation.apply_pronunciation("İPHONE PRO", "gul16k") == "ayfon pro"

        # Disable "YouTube" -> disables both "YouTube" and NVDA-split "You Tube" (no "you" -> "yu" sub-word leak!), survives v2 sync!
        pronunciation.set_word_disabled("YouTube", True)
        assert pronunciation.apply_pronunciation("YouTube ve You Tube ve you", "gul16k") == "YouTube ve You Tube ve yu"
        pronunciation.set_word_disabled("Google Play Store", True)
        assert pronunciation.apply_pronunciation("Google Play Store ve Google", "gul16k") == "Google Play Store ve gugıl"
        pronunciation.set_word_disabled("Google Play Store", False)
        (mock_srv / "gul16k_rules.json").write_text(
            json.dumps(
                {
                    "version": 2,
                    "platform": "nvda",
                    "words": {"youtube": "yeni_yutup", "layerword": "seskatman_v2", "you": "yu"},
                    "phrases": {"google play store": "gugıl piley stor"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        res_v2 = liveDictionary.sync_dictionaries(voice_ids=["gul16k"], base_url=str(mock_srv), include_common=False)
        assert len(res_v2) == 1 and res_v2[0].updated and res_v2[0].new_version == 2
        assert pronunciation.apply_pronunciation("YouTube ve You Tube ve layerword", "gul16k") == (
            "YouTube ve You Tube ve seskatman_v2"
        )

        # Per-voice disable & enable + global expansion + mtime auto-reload
        pronunciation.clear_disabled_keys()
        pronunciation.set_word_disabled("YouTube", True, voice_id="levent16k")
        assert pronunciation.apply_pronunciation("YouTube ve You Tube", "levent16k") == "YouTube ve You Tube"
        assert pronunciation.apply_pronunciation("YouTube ve You Tube", "gul16k") == "yeni_yutup ve yeni_yutup"
        rows_g = {r.key: r for r in pronunciation.list_effective_entries("gul16k")}
        assert rows_g["youtube"].disabled is False
        assert rows_g["youtube"].disabled_all is False
        assert rows_g["youtube"].disabled_voices == ("levent16k",)
        rows_l = {r.key: r for r in pronunciation.list_effective_entries("levent16k")}
        assert rows_l["youtube"].disabled is True
        # Disabling all 5 collapses to SCOPE_ALL; then enabling only gul16k leaves the other 4 disabled
        pronunciation.set_word_disabled_voices(
            "YouTube",
            disabled_voices=liveDictionary.KNOWN_VOICE_IDS,
            known_voice_ids=liveDictionary.KNOWN_VOICE_IDS,
        )
        assert pronunciation.SCOPE_ALL in pronunciation.load_disabled_map()
        pronunciation.set_word_disabled("YouTube", False, voice_id="gul16k")
        assert pronunciation.apply_pronunciation("YouTube", "gul16k") == "yeni_yutup"
        assert pronunciation.apply_pronunciation("YouTube", "levent16k") == "YouTube"
        assert pronunciation.apply_pronunciation("YouTube", "sinan25") == "YouTube"
        # Direct on-disk edit picked up automatically without invalidate_cache()
        dis_path = pathlib.Path(pronunciation.get_disabled_words_path())
        dis_path.write_text("# cleared directly\n", encoding="utf-8")
        st = dis_path.stat()
        os.utime(dis_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        time.sleep(0.3)
        assert pronunciation.apply_pronunciation("YouTube", "levent16k") == "yutup"
        pronunciation.set_word_disabled("YouTube", True)

        # User override automatically re-enables and overrides; delete reverts; clear_disabled restores
        pronunciation.upsert_user_entry("YouTube", "benim yutup")
        assert pronunciation.apply_pronunciation("YouTube ve You Tube", "gul16k") == "benim yutup ve benim yutup"
        pronunciation.delete_user_entry("YouTube")
        assert pronunciation.apply_pronunciation("YouTube", "gul16k") == "yeni_yutup"
        pronunciation.set_word_disabled("YouTube", True)
        assert pronunciation.apply_pronunciation("YouTube", "gul16k") == "YouTube"
        pronunciation.clear_disabled_keys()
        assert pronunciation.apply_pronunciation("YouTube", "gul16k") == "yeni_yutup"

        # User-added CamelCase entry alias handling in list_effective_entries
        pronunciation.upsert_user_entry("MyApp", "may ep")
        pronunciation.set_word_disabled("My App", True)
        eff_rows = {r.key: r for r in pronunciation.list_effective_entries("gul16k")}
        assert "myapp" in eff_rows and eff_rows["myapp"].disabled is True
        pronunciation.clear_disabled_keys()
        pronunciation.upsert_user_entry("OzelKelime", "özel okunuş")

        # Global toggle OFF: built-in/live (and .com -> kom) disabled, personal entry preserved
        liveDictionary.set_dict_enabled(False)
        pronunciation.invalidate_cache()
        assert pronunciation.apply_pronunciation("YouTube https://example.com OzelKelime", "gul16k") == (
            "YouTube https://example.com özel okunuş"
        )
        liveDictionary.set_dict_enabled(True)
        pronunciation.delete_user_entry("OzelKelime")
        pronunciation.delete_user_entry("MyApp")
        pronunciation.invalidate_cache()

        # Secure desktop guard
        liveDictionary.set_last_check_timestamp(0)
        globalVars.appArgs.secure = True
        assert liveDictionary.should_auto_update() is False
        assert liveDictionary.sync_dictionaries(voice_ids=["gul16k"], base_url=str(mock_srv)) == []
        globalVars.appArgs.secure = False
        assert liveDictionary.should_auto_update() is True
        print("[PASS] 1.0.1 live dictionary local sync, precedence, disable persistence, toggle, and secure guard verified")

        # Live HTTPS sync test against isolated NVDA endpoint (https://omergoktas.net/static/netses_nvda/)
        # Remove mock cache first so real v1 is verified cleanly
        for cached_f in pathlib.Path(liveDictionary.get_dictionaries_dir()).glob("*.json"):
            cached_f.unlink()
        pronunciation.invalidate_cache()
        res_https = liveDictionary.sync_dictionaries(
            voice_ids=["gul16k", "klasik_gul", "gul_plus", "levent_plus", "levent_klasik"],
            include_common=True,
            timeout=20.0,
        )
        assert all(not r.error for r in res_https), f"Live HTTPS sync failed: {res_https}"
        gul_res = [r for r in res_https if r.dict_id == "gul16k"][0]
        assert gul_res.new_version >= 1 and gul_res.word_count >= 3000, f"Unexpected gul16k stats: {gul_res}"
        rows_gul = pronunciation.list_effective_entries("gul16k")
        assert len(rows_gul) >= 3500, f"Expected 3500+ effective rows, got {len(rows_gul)}"
        assert any(r.source == pronunciation.SOURCE_LIVE for r in rows_gul)
        assert pronunciation.apply_pronunciation("GitHub", "gul16k") != "GitHub"

        # Regex trie prefix/boundary & special-character edge cases
        edge_proc = pronunciation.PronunciationProcessor(
            {
                "google play": "GP",
                "google play store": "GPS",
                "add-on": "AO",
                "add-on+": "AOP",
                "c": "CE",
                "c+": "CP",
                "c++": "CPP",
                "c++ 20": "CPP20",
                "c#": "CSHARP",
                ".com": ".KOM",
                ".com.tr": ".KOM.TR",
                "node.js": "NODCEYES",
                "4.5g": "DORTBUCUKGE",
            },
            apply_dot_com=False,
        )
        assert edge_proc.apply("Google Play Store, Google Play, Google Player") == "GPS, GP, Google Player"
        assert edge_proc.apply("add-on+ ve add-on ve add-ons") == "AOP ve AO ve add-ons"
        assert edge_proc.apply("c++ 20, c++, c+, c#, c, abc++") == "CPP20, CPP, CP, CSHARP, CE, abc++"
        assert edge_proc.apply("site.com.tr site.com node.js 4.5g") == "site.KOM.TR site.KOM NODCEYES DORTBUCUKGE"
        # Boundary spacing when punctuation-bounded special replacement starts/ends with alnum (no "yutupnokta"!)
        url_proc = pronunciation.PronunciationProcessor(
            {
                "youtube": "yutup",
                "www.": "dabılyu dabılyu dabılyu nokta",
                ".com": "nokta kom",
                ".com.tr": "nokta kom nokta te re",
                "w": "dabılyu",
            },
            apply_dot_com=True,
        )
        assert url_proc.apply("www.youtube.com") == "dabılyu dabılyu dabılyu nokta yutup nokta kom"
        assert url_proc.apply("youtube.com.tr") == "yutup nokta kom nokta te re"
        assert url_proc.apply("ww wwww") == "dabılyu dabılyu dabılyu dabılyu dabılyu dabılyu"

        # Performance benchmark over 4,300+ live entries (100 sentences + 2000-char paragraph)
        sample_sentences = [
            f"Merhaba dünya {i}: YouTube, WhatsApp Web, Google Play Store ve GitHub saat 14:30 tarihinde 17.12.2026."
            for i in range(100)
        ]
        # Warm cache
        pronunciation.apply_pronunciation(sample_sentences[0], "gul16k")
        t0 = time.perf_counter()
        for s in sample_sentences:
            pronunciation.apply_pronunciation(s, "gul16k")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 100.0, f"Pronunciation too slow: {elapsed_ms:.1f} ms for 100 sentences"
        para = " ".join(sample_sentences[:20])
        t1 = time.perf_counter()
        pronunciation.apply_pronunciation(para, "gul16k")
        para_ms = (time.perf_counter() - t1) * 1000.0
        assert para_ms < 50.0, f"Paragraph pronunciation too slow: {para_ms:.1f} ms for {len(para)} chars"
        print(
            f"[PASS] Live HTTPS sync verified (gul16k v{gul_res.new_version}: {gul_res.word_count} words, "
            f"{gul_res.phrase_count} phrases, {len(rows_gul)} effective rows, "
            f"100 sentences in {elapsed_ms:.1f} ms, {len(para)}-char para in {para_ms:.2f} ms)"
        )

        # Test SynthDriver end-to-end
        from synthDrivers import netSesTTS

        assert netSesTTS.SynthDriver.check() is True
        drv = netSesTTS.SynthDriver()
        voices = drv._getAvailableVoices()
        assert len(voices) >= 1, "No voices discovered by SynthDriver"
        drv._set_rate(65)
        drv._set_rateBoost(True)
        drv._set_pitch(55)
        drv._set_volume(90)
        assert drv._get_volumeBoost() is False
        assert any(getattr(s, "id", None) == "volumeBoost" for s in drv.supportedSettings)
        drv._set_volumeBoost(True)
        assert drv._get_volumeBoost() is True
        drv._set_volumeBoost(False)

        # Verify soft-limited 16-bit PCM volume boost LUT & edge cases
        import struct
        sample_in = struct.pack("<hhhhh", 0, 1000, -1000, 32767, -32768)
        sample_out = struct.unpack("<hhhhh", engine.apply_volume_boost(sample_in))
        assert sample_out[0] == 0
        assert sample_out[1] == 2200 and sample_out[2] == -2200
        assert 32300 <= sample_out[3] <= 32375 and -32375 <= sample_out[4] <= -32300
        assert engine.apply_volume_boost(b"") == b""
        assert engine.apply_volume_boost(b"\x01") == b"\x01"
        assert engine.apply_volume_boost(b"\x00\x00\x7f") == b"\x00\x00"

        drv.speak([
            "Merhaba dünya.",
            IndexCommand(101),
            BreakCommand(50),
            PitchCommand(offset=10),
            "Net Ses testi tamamlandı.",
            IndexCommand(102),
        ])

        deadline = time.time() + 10.0
        while not done_events and time.time() < deadline:
            time.sleep(0.05)

        assert done_events, "synthDoneSpeaking was not fired!"
        got_ids = [ev["index"] for ev in reached_indices]
        assert got_ids == [101, 102], f"Expected indexes [101, 102], got {got_ids}"
        total_pcm = sum(fed_bytes)
        assert total_pcm > 20000, f"Too little PCM produced: {total_pcm}"

        # Test instant cancel on long text
        drv.speak(["Bu çok uzun bir iptal testi cümlesidir. " * 25, IndexCommand(999)])
        time.sleep(0.05)
        t_cancel = time.time()
        drv.cancel()
        assert (time.time() - t_cancel) < 0.2
        # Verify CharacterModeCommand keeps multi-char words spelled out while mapping single letters like 'w'
        captured_frags = []
        captured_boosts = []
        orig_enqueue = drv._worker.enqueue_speak
        drv._worker.enqueue_speak = lambda gen, vp, frags, rate, vol, volume_boost=False: (
            captured_frags.extend(frags),
            captured_boosts.append(volume_boost),
        )
        try:
            drv.speak([
                "YouTube",
                CharacterModeCommand(True),
                "YouTube",
                CharacterModeCommand(False),
                CharacterModeCommand(True),
                "w",
                CharacterModeCommand(False),
                CharacterModeCommand(True),
                "W",
                CharacterModeCommand(False),
                "WhatsApp",
            ])
            drv._set_volumeBoost(True)
            drv.speak(["test"])
            drv._set_volumeBoost(False)
        finally:
            drv._worker.enqueue_speak = orig_enqueue
        assert captured_boosts == [False, True], f"volumeBoost forwarding failed: {captured_boosts}"
        captured_frags = captured_frags[:-1]
        frag_summary = [(f.action, f.text) for f in captured_frags]
        assert frag_summary == [
            (engine.SPVA_Speak, "yutup"),
            (engine.SPVA_SpellOut, "YouTube"),
            (engine.SPVA_Speak, "dabılyu"),
            (engine.SPVA_Speak, "dabılyu"),
            (engine.SPVA_Speak, "vatsap"),
        ], f"CharacterMode behavior failed: {frag_summary}"
        # Disabling 'w' reverts single-letter reading back to SPVA_SpellOut
        pronunciation.set_word_disabled("w", True)
        assert pronunciation.split_char_mode("w", drv._voice) == [(True, "w")]
        pronunciation.set_word_disabled("w", False)
        assert pronunciation.split_char_mode("www", drv._voice) == [(False, "dabılyu dabılyu dabılyu")]
        # Verify MP3 / MP4 (including NVDA-split 'MP 3') and live v2/v3 fixes + digit-unit expansion
        assert pronunciation.apply_pronunciation(pronunciation._nvda_builtin_split("kamera.mp3"), "gul16k") == "kamera.em pi üç"
        assert pronunciation.apply_pronunciation(pronunciation._nvda_builtin_split("MP4"), "gul16k") == "em pi dört"
        assert pronunciation.apply_pronunciation("make", "gul16k") == "meyk"
        assert pronunciation.apply_pronunciation("1 gr, 500gr, 1 lt, 2 sa.", "gul16k") == "1 gram, 500 gram, 1 litre, 2 saat"
        assert pronunciation.apply_pronunciation("30 sn ve Sn. Ali", "gul16k") == "30 saniye ve sayın Ali"
        assert pronunciation.apply_pronunciation("100 w ve w", "gul16k") == "100 vat ve dabılyu"
        assert pronunciation.apply_pronunciation(pronunciation._nvda_builtin_split("100 m2, 50 m3, 5000 mAh, 5 kWh"), "gul16k") == (
            "100 metrekare, 50 metreküp, 5000 miliamper saat, 5 kilovat saat"
        )
        assert pronunciation.apply_pronunciation("120 km/sa, 220 v, 50 kr., 10 ad.", "gul16k") == (
            "120 kilometre bölü saat, 220 volt, 50 kuruş, 10 adet"
        )
        assert pronunciation.apply_pronunciation("5w30 v1.0.1 120 km/saat sa", "gul16k") == "5w30 v1.0.1 120 km/saat sa"
        assert pronunciation.apply_pronunciation("Prof. Dr. Ali, Atatürk Sk., örn. elma", "gul16k") == (
            "profesör doktor Ali, Atatürk sokak, örneğin elma"
        )
        assert pronunciation.apply_pronunciation("www.google.com youtube.com ww wwww", "gul16k") == (
            "dabılyu dabılyu dabılyu nokta gugıl nokta kom yutup nokta kom dabılyu dabılyu dabılyu dabılyu dabılyu dabılyu"
        )
        assert pronunciation.apply_pronunciation("ww.omergoktas.net", "gul16k") == (
            "dabılyu dabılyu nokta omergoktas nokta net"
        )
        assert pronunciation.apply_pronunciation("google nokta com nokta tr", "gul16k") == (
            "gugıl nokta kom nokta te re"
        )
        # Verify v5 https/http and day-rule shield ("pe" must NOT turn into "Perşembe" inside 144 acronyms!)
        assert pronunciation.apply_pronunciation("https http", "gul16k") == "hetetepese hetetepe"
        assert pronunciation.apply_for_engine("pdf apk jpg", "gul16k") == "p'e de fe a p'e ka je p'e ge"

        # Verify Gül 16 kHz family acoustic fixes (pardösü, izliyorum, unsuffixed gazete on gul16k/klasik_gul/gul_plus; kip* -> kkip* on gul16k only)
        for gfam in ("gul16k", "klasik_gul", "gul_plus"):
            assert pronunciation.apply_pronunciation("pardösü Pardösüye pardösüsünü pardösüler", gfam) == (
                "par dösü par dösüye par dösüsünü par dösüler"
            ), f"pardösü failed on {gfam}"
            assert pronunciation.apply_pronunciation("İzliyorum izliyorum Gazete gazete gazeteler gazeteyi", gfam) == (
                "iz liyorum iz liyorum gaze te gaze te gazeteler gazeteyi"
            ), f"izliyorum/gazete failed on {gfam}"
        assert pronunciation.apply_pronunciation(
            "kip Kip KİP kipe kipini Kipini KİPİNİ kipin kipine kipinde kipinden kipimiz kipiniz kipi kipidir kipler kipleri kipte kipten kiple kipli kipsiz kipmiş kkip",
            "gul16k",
        ) == "kkip kkip kkip kkipe kkipini kkipini kkipİNİ kkipin kkipine kkipinde kkipinden kkipimiz kkipiniz kkipi kkipidir kkipler kkipleri kkipte kkipten kkiple kkipli kkipsiz kkipmiş kkip"
        assert pronunciation.apply_pronunciation("ekip takip rakip kıpır KIPIR Kipa kipa kiprik Kipçak kipir", "gul16k") == (
            "ekip takip rakip kıpır KIPIR Kipa kipa kiprik Kipçak kipir"
        )
        # Must NOT alter other voices (levent16k, gul_premium) or leak kip to other Gül variants
        for untouched_v in ("levent16k", "gul_premium"):
            assert pronunciation.apply_pronunciation("pardösü izliyorum gazete kip kipini", untouched_v) == "pardösü izliyorum gazete kip kipini"
        for other_g in ("gul_plus", "gul_premium", "klasik_gul"):
            assert pronunciation.apply_pronunciation("kip kipini kipler", other_g) == "kip kipini kipler", f"kip leaked to {other_g}"
        # Disabling 'gazete' / 'kip' disables the acoustic fix
        pronunciation.set_word_disabled("gazete", True)
        assert pronunciation.apply_pronunciation("gazete", "gul16k") == "gazete"
        pronunciation.set_word_disabled("gazete", False)
        pronunciation.set_word_disabled("kip", True)
        assert pronunciation.apply_pronunciation("kip kipini kipler", "gul16k") == "kip kipini kipler"
        pronunciation.set_word_disabled("kip", False)

        # Verify strict raw literal mode (disables dicts, digit units, AND NetOkur's hardcoded rules)
        liveDictionary.set_raw_literal_mode(True)
        pronunciation.invalidate_cache()
        assert liveDictionary.should_auto_update() is False
        assert pronunciation.apply_pronunciation("YouTube mail ir uk 1 gr 2 ara", "gul16k") == "YouTube mail ir uk 1 gr 2 ara"
        assert pronunciation.apply_for_engine("3 g 3 l 3 m 10 kg 10 TL", "gul16k") == "3 \u200bg 3 \u200bl 3 \u200bm 10 \u200bkg 10 \u200bTL"
        assert pronunciation.apply_for_engine("3\u00a0g 3\u202fg 10\u00a0kg 10\u00a0TL 3\ng", "gul16k") == (
            "3 \u200bg 3 \u200bg 10 \u200bkg 10 \u200bTL 3 \u200bg"
        )
        assert pronunciation.apply_for_engine("3 g 1", "gul16k") == "3 \u200bg 1"
        assert pronunciation.apply_for_engine("TBMM YÖK T.C. A.Ş. TÜİK Prof. Dr. Ali Dr.Ali Sa Pt", "gul16k") == (
            "te be me me y'ök te ce a şe t'üik p'rof de re Ali de re Ali s'a p'e te"
        )
        # Core letter names (w/q/x) and NVDA/OCR remain active in raw literal mode unless disabled
        assert pronunciation.split_char_mode("w", "gul16k") == [(False, "dabılyu")]
        assert pronunciation.split_char_mode("q", "gul16k") == [(False, "kyu")]
        assert pronunciation.split_char_mode("x", "gul16k") == [(False, "iks")]
        assert pronunciation.split_char_mode("www", "gul16k") == [(False, "dabılyu dabılyu dabılyu")]
        assert pronunciation.apply_pronunciation("NVDA nvda OCR ocr NVDA'da OCR'de", "gul16k") == (
            "ne ve de a ne ve de a o ce re o ce re ne ve de a'da o ce re'de"
        )
        assert pronunciation.apply_pronunciation("w q x ww www wwww", "gul16k") == (
            "dabılyu kyu iks dabılyu dabılyu dabılyu dabılyu dabılyu dabılyu dabılyu dabılyu dabılyu"
        )
        pronunciation.set_word_disabled("w", True)
        pronunciation.set_word_disabled("nvda", True)
        pronunciation.set_word_disabled("ocr", True)
        assert pronunciation.split_char_mode("w", "gul16k") == [(True, "w")]
        assert pronunciation.apply_pronunciation("NVDA ocr w", "gul16k") == "NVDA ocr w"
        pronunciation.set_word_disabled("w", False)
        pronunciation.set_word_disabled("nvda", False)
        pronunciation.set_word_disabled("ocr", False)
        # Apostrophe separation strictly in raw literal mode (single consonant, leading single letter, mid-word excl. proper nouns)
        assert pronunciation.apply_for_engine("Hoca'm Hoca’m lugati't-türk lugati't–türk Atabetü'l-Hakayık", "gul16k") == (
            "Hoca m Hoca m lugati t türk lugati t türk Atabetü l Hakayık"
        )
        assert pronunciation.apply_for_engine("book's don't it's can't Jack's", "gul16k") == (
            "book s don t it s can t Jack s"
        )
        assert pronunciation.split_for_engine("book's", "gul16k") == ["bo", "ok s"]
        assert pronunciation.apply_for_engine("N'olur n'için n'ola m'ola ı'm I'm o'clock a'dan n't", "gul16k") == (
            "N\u200bolur n\u200biçin n\u200bola m\u200bola ı m I m o clock a dan n t"
        )
        assert pronunciation.apply_for_engine("Kur'an Kur'an'da Kur'an-ı Kerim San'at Kıt'a Neş'e Mes'ele", "gul16k") == (
            "Kur an Kur an'da Kur an ı Kerim San at Kıt a Neş e Mes ele"
        )
        assert pronunciation.apply_for_engine(
            "ab'da ev'e kel'im ka'sa kitap'ı ab'da-cd ab-cd'ef ab'cd-ef'gh -Kur'an Kur'an- kıt'a-i",
            "gul16k",
        ) == "ab da ev e kel im ka s'a kitap ı ab da cd ab cd ef ab cd ef gh -Kur an Kur an- kıt a i"
        assert pronunciation.apply_for_engine(
            "Ankara'da Türkiye'nin Ahmet'i Mehmet'i Ömer'i Ali'ye İstanbul'a Van'dan TBMM'nin 2026'da Ankara'dakilerin 'elma' Ahmet-Mehmet'i",
            "gul16k",
        ) == "Ankara'da Türkiye'nin Ahmet'i Mehmet'i Ömer'i Ali'ye İstanbul'a Van'dan te be me me'nin 2026'da Ankara'dakilerin 'elma' Ahmet Mehmet'i"
        # Hyphen/dash and version/date/range literal reading in raw literal mode (negative numbers, 1.000, mixed tokens untouched)
        assert pronunciation.apply_for_engine(
            "e-posta e-devlet b-planı a-b-c hoca-m book-s Ankara-İstanbul ser-tâ-be-kadem ev–de ev—de a--b pe-de-fe A'dan-Z'ye 10-20 -5 16-bit UTF-8 -elma elma-",
            "gul16k",
        ) == "e posta e devlet b planı a b c hoca m book s Ankara İstanbul ser tâ be kadem ev de ev de a b p'e de fe A dan Z\u200bye 10, 20 -5 16-bit UTF-8 -elma elma-"
        assert pronunciation.apply_for_engine(
            "2.3.10 v2.3.10 2.3.10'a 2.3.10. 02.03.10 29.12.2026 2/3/10 29/12/2026 2.10 2.10'a 3.14 saat 14.30 1.000 3,14 355-654 355 - 654 355–654 20-3 2026-12-29",
            "gul16k",
        ) == (
            "2 nokta 3 nokta 10 v2 nokta 3 nokta 10 2 nokta 3 nokta 10'a 2 nokta 3 nokta 10. "
            "02 nokta 03 nokta 10 29 nokta 12 nokta 2026 2, 3, 10 29, 12, 2026 "
            "2 nokta 10 2 nokta 10'a 3 nokta 14 saat 14 nokta 30 1.000 3,14 "
            "355, 654 355, 654 355, 654 20, 3 2026, 12, 29"
        )
        # Circumflex Turkish vowels announced in char mode & standalone (even in raw literal mode), words untouched
        assert pronunciation.split_char_mode("â", "gul16k") == [(False, "düzeltme işaretli a")]
        assert pronunciation.split_char_mode("Î", "gul16k") == [(False, "düzeltme işaretli i")]
        assert pronunciation.split_char_mode("û", "gul16k") == [(False, "düzeltme işaretli u")]
        assert pronunciation.split_char_mode("hâlâ", "gul16k") == [
            (True, "h"), (False, "düzeltme işaretli a"), (True, "l"), (False, "düzeltme işaretli a"),
        ]
        assert pronunciation.apply_pronunciation("â Î û hâlâ kâğıt resmî sükûnet âlem", "gul16k") == (
            "düzeltme işaretli a düzeltme işaretli i düzeltme işaretli u hâlâ kâğıt resmî sükûnet âlem"
        )
        # Disabling 'â' suppresses the built-in circumflex name
        pronunciation.set_word_disabled("â", True)
        assert pronunciation.split_char_mode("â", "gul16k") == [(True, "â")]
        assert pronunciation.apply_pronunciation("â", "gul16k") == "â"
        pronunciation.set_word_disabled("â", False)
        # Double-'o' fragment splitting is active in raw literal mode (and when dict is off),
        # so consecutive o/O are articulated clearly across all voices without extra silence.
        assert pronunciation.split_for_engine("book", "gul16k") == ["bo", "ok"]
        assert pronunciation.split_for_engine("BOOK", "gul16k") == ["BO", "OK"]
        assert pronunciation.split_for_engine("Book", "levent16k") == ["Bo", "ok"]
        assert pronunciation.split_for_engine("boook", "gul16k") == ["bo", "o", "ok"]
        assert pronunciation.split_for_engine("oo", "gul_plus") == ["o", "o"]
        assert pronunciation.split_for_engine("Bu book ve kooperatif.", "gul16k") == [
            "Bu bo", "ok ve ko", "operatif.",
        ]
        assert pronunciation.split_for_engine("bok 5000 o o", "gul16k") == ["bok 5000 o o"]
        assert pronunciation.split_for_engine("", "gul16k") == []
        # Gül 16 kHz family acoustic fixes still apply in raw literal mode unless explicitly disabled
        for gfam in ("gul16k", "klasik_gul", "gul_plus"):
            assert pronunciation.apply_pronunciation("pardösüye izliyorum gazete gazeteler", gfam) == (
                "par dösüye iz liyorum gaze te gazeteler"
            )
        assert pronunciation.apply_pronunciation("tarama kipini kip kipler kipte ekip Kipa", "gul16k") == (
            "tarama kkipini kkip kkipler kkipte ekip Kipa"
        )
        assert pronunciation.apply_for_engine("kip'i", "gul16k") == "kkip i"
        assert pronunciation.apply_pronunciation("pardösüye izliyorum gazete kip kipini", "gul_premium") == "pardösüye izliyorum gazete kip kipini"
        liveDictionary.set_raw_literal_mode(False)
        # Dict OFF (without raw literal mode) splits consecutive o/O, keeps always-on NVDA/OCR/w/q/x,
        # and does NOT separate vowel+apostrophe+single-consonant
        liveDictionary.set_dict_enabled(False)
        pronunciation.invalidate_cache()
        assert pronunciation.split_for_engine("facebook", "gul16k") == ["facebo", "ok"]
        assert pronunciation.apply_pronunciation("NVDA ocr w q x", "gul16k") == "ne ve de a o ce re dabılyu kyu iks"
        assert pronunciation.apply_for_engine("Hoca'm lugati't-türk book's N'olur Kur'an e-posta ev-de 2.3.10 355-654", "gul16k") == (
            "Hoca'm lugati't-türk book's N'olur Kur'an e-posta ev-de 2.3.10 355-654"
        )
        liveDictionary.set_dict_enabled(True)
        pronunciation.invalidate_cache()
        # Default mode (dict ON) keeps natural flow (no fragment split on 'oo', no apostrophe/hyphen/date override)
        assert pronunciation.split_for_engine("kooperatif", "gul16k") == ["kooperatif"]
        assert pronunciation.apply_for_engine("Hoca'm lugati't-türk Kur'an ev-de Ankara-İstanbul 29.12.2026 10-20", "gul16k") == (
            "Hoca'm lugati't-türk Kur'an ev-de Ankara-İstanbul 29.12.2026 10-20"
        )
        # Missing installed-voice dictionary triggers should_auto_update() even within 24 hours
        liveDictionary.set_last_check_timestamp(time.time())
        levent_dict = pathlib.Path(liveDictionary.get_cached_dict_path("levent16k"))
        if levent_dict.is_file():
            levent_dict.unlink()
        assert liveDictionary.is_auto_update_due() is False
        assert "levent16k" in liveDictionary.get_missing_installed_dict_ids()
        assert liveDictionary.should_auto_update() is True
        # Offline fallback includes standalone 'com' -> 'kom' and 'Gmail' -> 'cimeyıl'
        for cf in pathlib.Path(liveDictionary.get_dictionaries_dir()).glob("*.json"):
            cf.unlink()
        pronunciation.invalidate_cache()
        assert pronunciation.apply_pronunciation("gmail nokta com", "gul_plus") == "cimeyıl nokta kom"
        assert pronunciation.apply_pronunciation("https://youtube.com", "gul_plus") == "https://yutup.kom"
        assert liveDictionary.is_auto_save_export_by_filename() is False
        liveDictionary.set_auto_save_export_by_filename(True)
        assert liveDictionary.is_auto_save_export_by_filename() is True
        liveDictionary.set_auto_save_export_by_filename(False)

        drv.pause(True)
        drv.pause(False)

        # Test 1.0.5 Sleep / Wake & WavePlayer Auto-Recovery Protection
        awake_t = engine.get_unbiased_awake_seconds()
        assert awake_t is not None and awake_t > 0.0, f"QueryUnbiasedInterruptTime failed: {awake_t}"
        pw_test = engine.PowerStateWatcher(on_suspend=lambda: None, on_resume=lambda: None)
        assert pw_test.active is True
        pw_test.close()
        assert pw_test.active is False
        pw_test.close()  # idempotent
        assert drv._power_watcher is not None and drv._power_watcher.active is True

        # 1) Suspend proactively closes .spd session and WavePlayer synchronously
        pre_suspend_player = drv._player
        assert pre_suspend_player is not None and not pre_suspend_player.closed
        assert drv._worker._session is not None
        drv._on_system_suspend()
        assert drv._worker._session is None, "Voice session must be closed before entering sleep"
        assert drv._player is None, "WavePlayer reference must be cleared before entering sleep"
        assert pre_suspend_player.stopped is True and pre_suspend_player.closed is True

        # Utterance queued right while entering sleep (<0.6s after suspend, before resume) skips reopening 1 GB .spd
        # and still notifies synthDoneSpeaking so NVDA speech queue never stalls
        done_events.clear()
        pcm_count_before = len(fed_bytes)
        drv.speak(["Uykuya geçerken atlanan konuşma."])
        deadline = time.time() + 3.0
        while not done_events and time.time() < deadline:
            time.sleep(0.02)
        assert len(done_events) == 1, "Entering-sleep utterance must still fire synthDoneSpeaking"
        assert drv._worker._session is None and drv._player is None
        assert len(fed_bytes) == pcm_count_before

        # 2) Resume (including duplicate PBT_APMRESUMEAUTOMATIC + PBT_APMRESUMESUSPEND) cleanly reloads once
        drv._on_system_resume()
        time.sleep(0.01)
        drv._on_system_resume()
        done_events.clear()
        pcm_sum_before = sum(fed_bytes)
        drv.speak(["Uykudan uyandıktan sonra ses denemesi."])
        deadline = time.time() + 10.0
        while not done_events and time.time() < deadline:
            time.sleep(0.05)
        assert len(done_events) == 1, "Wake utterance did not fire synthDoneSpeaking"
        assert sum(fed_bytes) > pcm_sum_before + 5000
        resumed_session = drv._worker._session
        resumed_player = drv._player
        assert resumed_session is not None
        assert resumed_player is not None and resumed_player is not pre_suspend_player and not resumed_player.closed

        # Second utterance immediately after wake reuses the freshly opened session/player (no duplicate reload)
        done_events.clear()
        drv.speak(["İkinci uyanma sonrası cümle."])
        deadline = time.time() + 10.0
        while not done_events and time.time() < deadline:
            time.sleep(0.05)
        assert len(done_events) == 1
        assert drv._worker._session is resumed_session and drv._player is resumed_player

        # 3) Fallback wall-clock vs unbiased-interrupt-time sleep-jump detection (when OS power callbacks are missed)
        drv._worker._last_wall -= 60.0
        done_events.clear()
        pcm_sum_before = sum(fed_bytes)
        drv.speak(["Saat sıçraması sonrası otomatik yenileme."])
        deadline = time.time() + 10.0
        while not done_events and time.time() < deadline:
            time.sleep(0.05)
        assert len(done_events) == 1, "Sleep-jump utterance did not fire synthDoneSpeaking"
        assert sum(fed_bytes) > pcm_sum_before + 5000
        assert resumed_player.closed is True
        assert drv._player is not None and drv._player is not resumed_player and not drv._player.closed
        assert drv._worker._session is not None and drv._worker._session is not resumed_session

        # 4) Mid-utterance WavePlayer.feed failure does not crash, still fires synthDoneSpeaking, and recovers next speak
        bad_player = drv._player
        assert bad_player is not None

        def _broken_feed(data, size=None, onDone=None):
            raise OSError("WASAPI endpoint invalidated after sleep")

        bad_player.feed = _broken_feed
        done_events.clear()
        drv.speak(["Bozuk ses çıkışı kurtarma testi. " * 10])
        deadline = time.time() + 10.0
        while not done_events and time.time() < deadline:
            time.sleep(0.05)
        assert len(done_events) == 1, "synthDoneSpeaking must still fire on WavePlayer.feed error"
        assert bad_player.closed is True, "Broken WavePlayer must be closed"

        done_events.clear()
        pcm_sum_before = sum(fed_bytes)
        drv.speak(["Ses çıkışı otomatik olarak kurtarıldı."])
        deadline = time.time() + 10.0
        while not done_events and time.time() < deadline:
            time.sleep(0.05)
        assert len(done_events) == 1, "Post-error recovery utterance must fire synthDoneSpeaking"
        assert drv._player is not None and drv._player is not bad_player and not drv._player.closed
        assert sum(fed_bytes) > pcm_sum_before + 5000

        # 5) Output device switch recreates WavePlayer transparently
        prev_dev_player = drv._player
        config_mod.conf["audio"]["outputDevice"] = "usb_headset"
        done_events.clear()
        drv.speak(["Yeni ses aygıtı."])
        deadline = time.time() + 10.0
        while not done_events and time.time() < deadline:
            time.sleep(0.05)
        assert len(done_events) == 1
        assert prev_dev_player.closed is True
        assert drv._player is not None and drv._player is not prev_dev_player
        config_mod.conf["audio"]["outputDevice"] = "default"
        print("[PASS] 1.0.5 sleep/wake session release, sleep-jump detection, and WavePlayer auto-recovery verified")

        active_vid = drv._voice
        drv.terminate()
        assert drv._power_watcher is None and drv._player is None
        print(
            f"[PASS] SynthDriver end-to-end test passed! voices={list(voices.keys())} pcm={total_pcm:,} B indexes={got_ids}"
        )

        # Test multi-format documentLoader + bookmarks
        _run_document_loader_tests(pathlib.Path(td))

        # Test streaming WAV & Windows Media Foundation MP3 export + cancel + dictionary integration
        _run_audio_export_tests(pathlib.Path(td), active_vid)


def _build_minimal_pdf(pages_ascii: list[str]) -> bytes:
    """Build a valid minimal PDF 1.4 containing ASCII text lines (or empty pages)."""
    objects: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: Helvetica font
    page_ids = []
    next_id = 4
    page_objs = []
    for text in pages_ascii:
        pid = next_id
        cid = next_id + 1
        next_id += 2
        page_ids.append(pid)
        if text:
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET\n".encode("latin1")
        else:
            stream = b""
        page_dict = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {cid} 0 R >>"
        ).encode("latin1")
        content_dict = f"<< /Length {len(stream)} >>\nstream\n".encode("latin1") + stream + b"endstream"
        page_objs.append((pid, page_dict))
        page_objs.append((cid, content_dict))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("latin1"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for _oid, body in sorted(page_objs, key=lambda x: x[0]):
        objects.append(body)

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{idx} 0 obj\n".encode("latin1"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin1"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin1"))
    buf.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin1"))
    return bytes(buf)


def _run_document_loader_tests(td: pathlib.Path) -> None:
    from synthDrivers._netSesTTS import documentLoader

    docs = td / "docs"
    docs.mkdir()

    # TXT UTF-8 and CP1254
    txt_u8 = docs / "ornek_u8.txt"
    txt_u8.write_text("Merhaba dünya ğüşıöç ĞÜŞİÖÇ.\n\nİkinci paragraf!", encoding="utf-8-sig")
    d = documentLoader.load_document(str(txt_u8))
    assert d.paragraphs == ["Merhaba dünya ğüşıöç ĞÜŞİÖÇ.", "İkinci paragraf!"]

    txt_cp = docs / "ornek_cp1254.txt"
    txt_cp.write_bytes("Türkçe şğüöçıİ karakterler.\r\nSatır iki.".encode("cp1254"))
    d = documentLoader.load_document(str(txt_cp))
    assert d.paragraphs == ["Türkçe şğüöçıİ karakterler.", "Satır iki."]

    # Markdown with chapters & inline formatting
    md_p = docs / "kitap.md"
    md_p.write_text(
        "# Ana Başlık\n\nBu **kalın** ve [bağlantı](https://example.com) metni.\n\n## Bölüm İki\n\nSon paragraf.\n",
        encoding="utf-8",
    )
    d = documentLoader.load_document(str(md_p))
    assert d.title == "Ana Başlık"
    assert d.paragraphs == ["Ana Başlık", "Bu kalın ve bağlantı metni.", "Bölüm İki", "Son paragraf."]
    assert d.chapters == [("Ana Başlık", 0), ("Bölüm İki", 2)]

    # HTML (skips script/style, parses title and headings)
    html_p = docs / "sayfa.html"
    html_p.write_text(
        "<html><head><title>Örnek Sayfa</title><style>body{color:red}</style></head>"
        "<body><script>var x=1;</script><h1>Giriş</h1><p>Birinci &amp; ikinci.</p>"
        "<h2>Detay</h2><p>Üçüncü.</p></body></html>",
        encoding="utf-8",
    )
    d = documentLoader.load_document(str(html_p))
    assert d.title == "Örnek Sayfa"
    assert d.paragraphs == ["Giriş", "Birinci & ikinci.", "Detay", "Üçüncü."]
    assert d.chapters == [("Giriş", 0), ("Detay", 2)]

    # RTF (CP1254 escapes + \uN + skipped destinations)
    rtf_p = docs / "not.rtf"
    rtf_p.write_bytes(
        rb"{\rtf1\ansi\ansicpg1254{\fonttbl{\f0 Arial;}}{\*\generator Ignored}"
        rb"Merhaba T\'fcrk\'e7e \'fe\'f0\'fd\par \u304?kinci sat\'fdr.}"
    )
    d = documentLoader.load_document(str(rtf_p))
    assert d.paragraphs == ["Merhaba Türkçe şğı", "İkinci satır."], f"RTF mismatch: {d.paragraphs}"

    # DOCX (core title, heading, nested w:p no-dup)
    docx_p = docs / "belge.docx"
    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    with zipfile.ZipFile(docx_p, "w") as zf:
        zf.writestr(
            "docProps/core.xml",
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Word Başlığı</dc:title></cp:coreProperties>',
        )
        zf.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{w_ns}"><w:body>'
            f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Bölüm 1</w:t></w:r></w:p>'
            f'<w:p><w:r><w:t>İlk satır</w:t><w:br/><w:t>İkinci satır</w:t></w:r>'
            f'<w:txbxContent><w:p><w:r><w:t>Kutu metni</w:t></w:r></w:p></w:txbxContent></w:p>'
            f'</w:body></w:document>',
        )
    d = documentLoader.load_document(str(docx_p))
    assert d.title == "Word Başlığı"
    assert d.chapters == [("Bölüm 1", 0)]
    assert d.paragraphs == ["Bölüm 1", "İlk satır", "İkinci satır", "Kutu metni"], f"DOCX mismatch: {d.paragraphs}"

    # ODT
    odt_p = docs / "belge.odt"
    with zipfile.ZipFile(odt_p, "w") as zf:
        zf.writestr(
            "meta.xml",
            '<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><office:meta><dc:title>ODT Başlık</dc:title></office:meta></office:document-meta>',
        )
        zf.writestr(
            "content.xml",
            '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text>'
            '<text:h text:outline-level="1">Başlık</text:h>'
            '<text:p>Merhaba<text:s text:c="2"/>dünya</text:p>'
            '</office:text></office:body></office:document-content>',
        )
    d = documentLoader.load_document(str(odt_p))
    assert d.title == "ODT Başlık"
    assert d.chapters == [("Başlık", 0)]
    assert d.paragraphs == ["Başlık", "Merhaba dünya"]

    # EPUB (2 spine chapters)
    epub_p = docs / "roman.epub"
    with zipfile.ZipFile(epub_p, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Örnek Roman</dc:title></metadata>'
            '<manifest>'
            '<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="c2" href="ch2.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>',
        )
        zf.writestr("OEBPS/ch1.xhtml", "<html><body><h1>Bir</h1><p>İlk bölüm metni.</p></body></html>")
        zf.writestr("OEBPS/ch2.xhtml", "<html><body><h1>İki</h1><p>İkinci bölüm metni.</p></body></html>")
    d = documentLoader.load_document(str(epub_p), chapter_label="Bölüm")
    assert d.title == "Örnek Roman"
    assert d.paragraphs == ["Bir", "İlk bölüm metni.", "İki", "İkinci bölüm metni."]
    assert d.chapters == [("Bir", 0), ("İki", 2)]

    # PDF (2-page text PDF + empty scanned PDF detection)
    pdf_p = docs / "metin.pdf"
    pdf_p.write_bytes(_build_minimal_pdf(["Hello page one.", "Second page text."]))
    d = documentLoader.load_document(str(pdf_p), page_label="Sayfa")
    assert len(d.paragraphs) == 2 and "Hello" in d.paragraphs[0] and "Second" in d.paragraphs[1]
    assert d.chapters == [("Sayfa 1", 0), ("Sayfa 2", 1)]

    pdf_empty = docs / "tarama.pdf"
    pdf_empty.write_bytes(_build_minimal_pdf([""]))
    try:
        documentLoader.load_document(str(pdf_empty))
        raise AssertionError("Expected pdf_scanned DocumentLoadError")
    except documentLoader.DocumentLoadError as exc:
        assert exc.code == "pdf_scanned", f"Unexpected code: {exc.code}"

    # Legacy .doc rejection
    doc_old = docs / "eski.doc"
    doc_old.write_bytes(b"fake")
    try:
        documentLoader.load_document(str(doc_old))
        raise AssertionError("Expected legacy_doc DocumentLoadError")
    except documentLoader.DocumentLoadError as exc:
        assert exc.code == "legacy_doc"

    # Zip-slip guard
    assert documentLoader._is_safe_zip_path("word/document.xml") is True
    assert documentLoader._is_safe_zip_path("../evil.xml") is False
    assert documentLoader._is_safe_zip_path("/abs/evil.xml") is False

    # Long paragraph splitting
    long_text = " ".join(f"Bu uzun cümle numara {i} test için yazıldı." for i in range(40))
    chunks = documentLoader.split_paragraphs(long_text, max_chars=250)
    assert len(chunks) >= 6 and all(len(c) <= 250 for c in chunks)

    # Bookmarks
    assert documentLoader.get_bookmark(str(txt_u8)) is None
    documentLoader.save_bookmark(str(txt_u8), 7, "Örnek")
    assert documentLoader.get_bookmark(str(txt_u8)) == 7
    documentLoader.clear_bookmark(str(txt_u8))
    assert documentLoader.get_bookmark(str(txt_u8)) is None
    print("[PASS] documentLoader verified (TXT/UTF-8/CP1254, MD, HTML, RTF, DOCX, ODT, EPUB, PDF, scanned PDF, bookmarks)")


def _run_audio_export_tests(td: pathlib.Path, voice_id: str) -> None:
    import wave
    from synthDrivers._netSesTTS import audioExport, liveDictionary, pronunciation

    out_dir = td / "exports"
    out_dir.mkdir()
    paras = ["Merhaba dünya.", "YouTube ve pdf testi tamamlandı."]

    # WAV export
    wav_path = out_dir / "test.wav"
    progress_events: list[tuple[int, int]] = []
    res_wav = audioExport.export_paragraphs_to_audio(
        voice_id=voice_id,
        paragraphs=paras,
        output_path=str(wav_path),
        fmt="wav",
        rate=55,
        pitch=50,
        pause_ms=200,
        progress_cb=lambda d, t, e, eta: progress_events.append((d, t)),
    )
    assert wav_path.is_file() and not (out_dir / "test.wav.part").exists()
    assert res_wav.duration_seconds > 0.5 and res_wav.file_size > 16000
    assert progress_events[0] == (0, 2) and progress_events[-1] == (2, 2)
    with wave.open(str(wav_path), "rb") as wr:
        assert (wr.getnchannels(), wr.getsampwidth(), wr.getframerate()) == (1, 2, 16000)

    # Dictionary integration inside export (normal vs raw literal must differ for "TBMM")
    wav_norm = out_dir / "tbmm_norm.wav"
    wav_raw = out_dir / "tbmm_raw.wav"
    liveDictionary.set_raw_literal_mode(False)
    pronunciation.invalidate_cache()
    audioExport.export_paragraphs_to_audio(voice_id, ["YouTube"], str(wav_norm), fmt="wav", pause_ms=0)
    liveDictionary.set_raw_literal_mode(True)
    pronunciation.invalidate_cache()
    audioExport.export_paragraphs_to_audio(voice_id, ["YouTube"], str(wav_raw), fmt="wav", pause_ms=0)
    liveDictionary.set_raw_literal_mode(False)
    pronunciation.invalidate_cache()
    assert wav_norm.read_bytes() != wav_raw.read_bytes(), "Export should honor dictionary / raw literal mode!"

    # Volume boost inside export must produce louder, distinct WAV audio
    wav_boost = out_dir / "tbmm_boost.wav"
    audioExport.export_paragraphs_to_audio(voice_id, ["YouTube"], str(wav_boost), fmt="wav", volume_boost=True, pause_ms=0)
    assert wav_boost.read_bytes() != wav_norm.read_bytes(), "Export should honor volume_boost!"

    # MP3 export via Windows Media Foundation (64 & 128 kbps)
    assert audioExport.is_mp3_available(), "Windows Media Foundation MP3 encoder not available on test machine"
    mp3_64 = out_dir / "test_64.mp3"
    res_64 = audioExport.export_paragraphs_to_audio(
        voice_id=voice_id,
        paragraphs=paras,
        output_path=str(mp3_64),
        fmt="mp3",
        bitrate_kbps=64,
        rate=55,
        pitch=50,
        pause_ms=200,
    )
    assert mp3_64.is_file() and not (out_dir / "test_64.mp3.part").exists()
    assert 1000 < res_64.file_size < res_wav.file_size
    raw_mp3 = mp3_64.read_bytes()
    assert any(raw_mp3[i] == 0xFF and (raw_mp3[i + 1] & 0xE0) == 0xE0 for i in range(min(4096, len(raw_mp3) - 1)))

    mp3_128 = out_dir / "test_128.mp3"
    res_128 = audioExport.export_paragraphs_to_audio(
        voice_id=voice_id,
        paragraphs=paras,
        output_path=str(mp3_128),
        fmt="mp3",
        bitrate_kbps=128,
        rate=55,
        pitch=50,
        pause_ms=200,
    )
    assert res_128.file_size > res_64.file_size

    # Cancellation leaves neither final file nor .part file
    cancel_ev = threading.Event()
    cancel_path = out_dir / "cancelled.mp3"

    def _on_prog(done, total, elapsed, eta):
        if done >= 1:
            cancel_ev.set()

    try:
        audioExport.export_paragraphs_to_audio(
            voice_id=voice_id,
            paragraphs=["Birinci cümle.", "İkinci cümle.", "Üçüncü cümle.", "Dördüncü cümle."],
            output_path=str(cancel_path),
            fmt="mp3",
            progress_cb=_on_prog,
            cancel_event=cancel_ev,
        )
        raise AssertionError("Expected ExportCancelledError")
    except audioExport.ExportCancelledError:
        pass
    assert not cancel_path.exists() and not (out_dir / "cancelled.mp3.part").exists()
    print(
        f"[PASS] audioExport verified (WAV={res_wav.file_size:,} B, "
        f"MP3-64={res_64.file_size:,} B, MP3-128={res_128.file_size:,} B, "
        f"dur={res_wav.duration_seconds:.2f}s, cancel+dict ok)"
    )


def main() -> int:
    test_gettext_mo()
    test_addon_package()
    test_engine_and_synthdriver()
    print("\nALL TESTS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
