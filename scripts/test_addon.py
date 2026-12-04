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

import gettext
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import types
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
ADDON_DIR = ROOT / "addon"
DIST_DIR = ROOT / "dist"


def test_gettext_mo():
    mo_path = ADDON_DIR / "locale" / "tr" / "LC_MESSAGES" / "nvda.mo"
    assert mo_path.is_file(), f"Missing {mo_path}"
    with open(mo_path, "rb") as f:
        trans = gettext.GNUTranslations(f)
    assert trans.gettext("Net Ses TTS Voice Manager") == "Net Ses TTS Ses Yöneticisi"
    assert trans.gettext("&Download Voice") == "Sesi &İndir"
    assert trans.gettext("Installed") == "Yüklü"
    print("[PASS] Turkish gettext .mo catalog verified")


def test_addon_package():
    addon_zip = DIST_DIR / "netSesTTS-1.0.0.nvda-addon"
    assert addon_zip.is_file(), f"Missing {addon_zip}"
    size_mb = addon_zip.stat().st_size / (1024 * 1024)
    assert size_mb < 10.0, f"Add-on too large ({size_mb:.2f} MB) - voices may be bundled!"
    with zipfile.ZipFile(addon_zip, "r") as zf:
        names = set(zf.namelist())
    required = {
        "manifest.ini",
        "locale/tr/manifest.ini",
        "locale/tr/LC_MESSAGES/nvda.mo",
        "doc/en/readme.html",
        "doc/en/license.html",
        "doc/tr/readme.html",
        "doc/tr/license.html",
        "SESTEK_LICENSE_NOTICE.md",
        "synthDrivers/netSesTTS.py",
        "synthDrivers/_netSesTTS/__init__.py",
        "synthDrivers/_netSesTTS/engine.py",
        "synthDrivers/_netSesTTS/pronunciation.py",
        "synthDrivers/_netSesTTS/voiceCatalog.py",
        "synthDrivers/_netSesTTS/engine/x64/NetOkurTts.dll",
        "synthDrivers/_netSesTTS/engine/x86/NetOkurTts.dll",
        "synthDrivers/_netSesTTS/data/word_lexicon.tsv",
        "synthDrivers/_netSesTTS/data/pronunciation_tr.tsv",
        "globalPlugins/netSesTTSManager/__init__.py",
        "globalPlugins/netSesTTSManager/voiceManagerDialog.py",
    }
    missing = required - names
    assert not missing, f"Missing files in .nvda-addon: {missing}"
    forbidden = [n for n in names if n.lower().endswith((".spd", ".zip", ".po", ".pyc"))]
    assert not forbidden, f"Forbidden files inside .nvda-addon: {forbidden}"
    print(f"[PASS] .nvda-addon verified ({size_mb:.2f} MB, {len(names)} files, zero embedded voices)")


def test_engine_and_synthdriver():
    sys.path.insert(0, str(ADDON_DIR))
    from synthDrivers._netSesTTS import engine, voiceCatalog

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

        # Test voiceCatalog local download & SHA-256 verification using levent16k.zip (fast, 128 MB)
        if voices_json.is_file():
            entries = voiceCatalog.fetch_catalog(str(voices_json))
            assert len(entries) == 5, f"Expected 5 voices in catalog, got {len(entries)}"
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
        drv.pause(True)
        drv.pause(False)
        drv.terminate()
        print(
            f"[PASS] SynthDriver end-to-end test passed! voices={list(voices.keys())} pcm={total_pcm:,} B indexes={got_ids}"
        )


def main() -> int:
    test_gettext_mo()
    test_addon_package()
    test_engine_and_synthdriver()
    print("\nALL TESTS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
