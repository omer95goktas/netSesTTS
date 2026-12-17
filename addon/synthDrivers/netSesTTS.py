# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Speech synthesizer driver for NVDA (2024.1 - 2026.3+, x86 and x64).

from __future__ import annotations

import queue
import threading
from collections import OrderedDict
from typing import Any, List, Optional, Tuple

import addonHandler
import config
import nvwave
from autoSettingsUtils.driverSetting import BooleanDriverSetting
from logHandler import log
from speech.commands import (
	BreakCommand,
	CharacterModeCommand,
	IndexCommand,
	PitchCommand,
	RateCommand,
	VolumeCommand,
)
from synthDriverHandler import (
	SynthDriver as BaseSynthDriver,
	VoiceInfo,
	synthDoneSpeaking,
	synthIndexReached,
)

from ._netSesTTS import engine as netokur_engine
from ._netSesTTS import pronunciation
from ._netSesTTS import voiceCatalog

addonHandler.initTranslation()


def _getOutputDevice():
	"""Return NVDA audio output device across NVDA 2024.1 and 2025.1+/2026.x."""
	try:
		if "audio" in config.conf and "outputDevice" in config.conf["audio"]:
			return config.conf["audio"]["outputDevice"]
	except Exception:
		pass
	try:
		return config.conf["speech"]["outputDevice"]
	except Exception:
		return nvwave.WAVE_MAPPER


def _ratePercentToStep(rate: int, rate_boost: bool) -> int:
	"""
	Map NVDA rate (0..100) to NetOkurTts SAPI step (-10..+10).
	50 -> 0 (100% natural speed)
	0..50 -> -10..0 (50%..100%)
	50..100 -> 0..+6 (100%..230%) normally, or 0..+10 (100%..400%) with rateBoost.
	"""
	r = max(0, min(100, int(rate)))
	if r <= 50:
		return int(round((r - 50) * 10.0 / 50.0))
	max_step = 10.0 if rate_boost else 6.0
	return int(round((r - 50) * max_step / 50.0))


def _pitchPercentToStep(pitch: int) -> int:
	"""Map NVDA pitch (0..100) to NetOkurTts SAPI step (-10..+10); 50 -> 0."""
	p = max(0, min(100, int(pitch)))
	return int(round((p - 50) * 10.0 / 50.0))


class _SynthWorker(threading.Thread):
	"""Dedicated background worker owning the COM NetOkurVoiceSession and WavePlayer feeding."""

	def __init__(self, driver: "SynthDriver") -> None:
		super().__init__(name="NetSesTTSWorker", daemon=True)
		self._driver = driver
		self._queue: "queue.Queue[Optional[Tuple[str, Any]]]" = queue.Queue()
		self._session: Optional[netokur_engine.NetOkurVoiceSession] = None
		self._loaded_voice_path: Optional[str] = None
		self._stop_flag = threading.Event()
		self._load_error: Optional[Exception] = None
		self._ready_event = threading.Event()

	def enqueue_speak(
		self,
		gen: int,
		voice_path: str,
		fragments: List[netokur_engine.FragmentSpec],
		rate_step: int,
		volume: int,
		volume_boost: bool = False,
	) -> None:
		self._queue.put(("speak", (gen, voice_path, fragments, rate_step, volume, bool(volume_boost))))

	def enqueue_load(self, voice_path: str) -> None:
		self._queue.put(("load", voice_path))

	def clear_queue(self) -> None:
		while True:
			try:
				item = self._queue.get_nowait()
				if item is None:
					self._queue.put(None)
					break
			except queue.Empty:
				break

	def shutdown(self) -> None:
		self._stop_flag.set()
		self.clear_queue()
		self._queue.put(None)
		self.join(timeout=5.0)

	def _ensure_voice(self, voice_path: str) -> bool:
		if self._session is not None and self._loaded_voice_path == voice_path:
			return True
		# Release old voice first (important for 32-bit address space & freeing mapped .spd).
		if self._session is not None:
			self._session.close()
			self._session = None
			self._loaded_voice_path = None
		try:
			self._session = netokur_engine.NetOkurVoiceSession(voice_path)
			self._loaded_voice_path = voice_path
			return True
		except Exception:
			log.error(f"Net Ses TTS: Failed to load voice file: {voice_path}", exc_info=True)
			return False

	def run(self) -> None:
		com_inited = netokur_engine.init_com_for_thread()
		try:
			while not self._stop_flag.is_set():
				item = self._queue.get()
				if item is None:
					break
				cmd, payload = item
				if cmd == "load":
					self._ensure_voice(payload)
				elif cmd == "speak":
					self._handle_speak(*payload)
		except Exception:
			log.error("Net Ses TTS worker crashed unexpectedly", exc_info=True)
		finally:
			if self._session is not None:
				try:
					self._session.close()
				except Exception:
					pass
				self._session = None
			netokur_engine.uninit_com_for_thread(com_inited)

	def _handle_speak(
		self,
		gen: int,
		voice_path: str,
		fragments: List[netokur_engine.FragmentSpec],
		rate_step: int,
		volume: int,
		volume_boost: bool = False,
	) -> None:
		driver = self._driver
		if driver._is_cancelled(gen):
			return
		if not self._ensure_voice(voice_path):
			return
		if driver._is_cancelled(gen):
			return

		player = driver._player
		if player is None:
			return

		pending = bytearray()
		# ~64 ms chunking balances responsiveness and low WavePlayer overhead.
		flush_threshold = 2048

		def flush_pending(on_done=None) -> None:
			if driver._is_cancelled(gen):
				pending.clear()
				return
			if pending:
				data = bytes(pending)
				pending.clear()
				player.feed(data, onDone=on_done)
			elif on_done is not None:
				# Feed 1 silent sample (0.0625 ms) so both WinmmWavePlayer (2024.1) and
				# WasapiWavePlayer (2024.1-2026.x) invoke onDone reliably at exact timeline.
				player.feed(b"\x00\x00", onDone=on_done)

		def on_audio(pcm_bytes: bytes) -> None:
			if driver._is_cancelled(gen):
				return
			if volume_boost:
				pcm_bytes = netokur_engine.apply_volume_boost(pcm_bytes)
			pending.extend(pcm_bytes)
			if len(pending) >= flush_threshold:
				flush_pending()

		def on_bookmark(index: int) -> None:
			if driver._is_cancelled(gen):
				return

			def _cb(idx=index, g=gen):
				if not driver._is_cancelled(g):
					synthIndexReached.notify(synth=driver, index=idx)

			flush_pending(on_done=_cb)

		try:
			self._session.speak(
				fragments=fragments,
				rate_step=rate_step,
				volume=volume,
				on_audio=on_audio,
				on_bookmark=on_bookmark,
				is_cancelled=lambda: driver._is_cancelled(gen),
			)
		except Exception:
			log.error("Net Ses TTS: Speak failed", exc_info=True)
			return

		if driver._is_cancelled(gen):
			pending.clear()
			return

		# Flush tail samples. If another utterance is already queued (e.g. Say All),
		# keep audio streaming gaplessly and fire synthDoneSpeaking via onDone.
		try:
			if not self._queue.empty():
				def _done_cb(g=gen):
					if not driver._is_cancelled(g):
						synthDoneSpeaking.notify(synth=driver)

				flush_pending(on_done=_done_cb)
				return
			flush_pending()
			player.idle()
		except Exception:
			log.debugWarning("Net Ses TTS: WavePlayer idle error", exc_info=True)

		if not driver._is_cancelled(gen):
			synthDoneSpeaking.notify(synth=driver)


class SynthDriver(BaseSynthDriver):
	name = "netSesTTS"
	# Translators: Name of the speech synthesizer in NVDA's synthesizer list.
	description = _("Net Ses TTS")

	supportedSettings = (
		BaseSynthDriver.VoiceSetting(),
		BaseSynthDriver.RateSetting(),
		BaseSynthDriver.RateBoostSetting(),
		BaseSynthDriver.PitchSetting(),
		BaseSynthDriver.VolumeSetting(),
		BooleanDriverSetting(
			"volumeBoost",
			# Translators: Checkbox enabling optional soft-limited volume boost in Speech settings and the synth settings ring.
			_("Volu&me boost"),
			availableInSettingsRing=True,
			defaultVal=False,
		),
	)
	supportedCommands = {
		IndexCommand,
		CharacterModeCommand,
		BreakCommand,
		PitchCommand,
		RateCommand,
		VolumeCommand,
	}
	supportedNotifications = {synthIndexReached, synthDoneSpeaking}

	@classmethod
	def check(cls) -> bool:
		return netokur_engine.is_engine_available()

	def __init__(self) -> None:
		installed = voiceCatalog.get_installed_voices()
		if not installed:
			# Never switch a screen-reader user to a silent synth; open Voice Manager
			# (outside Windows secure desktop) and let NVDA fall back to the previous synth.
			try:
				import globalVars
				import ui
				import wx

				if not getattr(getattr(globalVars, "appArgs", None), "secure", False):
					# Translators: Spoken notification when Net Ses TTS has no voices downloaded yet.
					msg = _(
						"Net Ses TTS has no installed voices yet. Please download at least one voice from the Net Ses TTS Voice Manager."
					)
					wx.CallAfter(ui.message, msg)
					wx.CallAfter(self._openVoiceManagerPrompt)
			except Exception:
				pass
			raise RuntimeError("No Net Ses TTS voices installed")

		self._voice: str = next(iter(installed.keys()))
		self._rate: int = 50
		self._rateBoost: bool = False
		self._pitch: int = 50
		self._volume: int = 100
		self._volumeBoost: bool = False

		self._genLock = threading.Lock()
		self._utteranceGen: int = 0

		self._player = nvwave.WavePlayer(
			channels=netokur_engine.CHANNELS,
			samplesPerSec=netokur_engine.SAMPLE_RATE,
			bitsPerSample=netokur_engine.BITS_PER_SAMPLE,
			outputDevice=_getOutputDevice(),
		)
		self._worker = _SynthWorker(self)
		self._worker.start()
		# Pre-warm the default voice asynchronously so the first utterance has low latency.
		self._worker.enqueue_load(installed[self._voice]["path"])

	@staticmethod
	def _openVoiceManagerPrompt() -> None:
		try:
			from globalPlugins.netSesTTSManager.voiceManagerDialog import show_voice_manager

			show_voice_manager()
		except Exception:
			log.debugWarning("Net Ses TTS: Could not auto-open voice manager", exc_info=True)

	def _is_cancelled(self, gen: int) -> bool:
		return gen != self._utteranceGen

	def _getAvailableVoices(self) -> OrderedDict:
		voices = OrderedDict()
		for vid, info in voiceCatalog.get_installed_voices().items():
			voices[vid] = VoiceInfo(vid, info["name"], info.get("language", "tr_TR"))
		return voices

	def _get_availableVoices(self) -> OrderedDict:
		# Always return a fresh voice map (NVDA's base SynthDriver caches _availableVoices
		# once on first access, which would hide voices downloaded after synth startup).
		voices = self._getAvailableVoices()
		self._availableVoices = voices
		return voices

	def refreshVoices(self) -> None:
		"""Refresh cached voice list and NVDA's Synth Settings Ring after install/delete."""
		voices = self._getAvailableVoices()
		self._availableVoices = voices
		if voices and self._voice not in voices:
			self._set_voice(next(iter(voices.keys())))
		try:
			import globalVars

			ring = getattr(globalVars, "settingsRing", None)
			if ring is not None:
				ring.updateSupportedSettings(self)
		except Exception:
			log.debugWarning("Net Ses TTS: Could not refresh settingsRing", exc_info=True)

	def _get_voice(self) -> str:
		return self._voice

	def _set_voice(self, identifier: str) -> None:
		installed = voiceCatalog.get_installed_voices()
		if not installed:
			return
		key = (identifier or "").lower()
		if key not in installed:
			key = next(iter(installed.keys()))
		if key != self._voice:
			self._voice = key
			self.cancel()
			self._worker.enqueue_load(installed[key]["path"])

	def _get_rate(self) -> int:
		return self._rate

	def _set_rate(self, value: int) -> None:
		self._rate = max(0, min(100, int(value)))

	def _get_rateBoost(self) -> bool:
		return self._rateBoost

	def _set_rateBoost(self, enable: bool) -> None:
		self._rateBoost = bool(enable)

	def _get_pitch(self) -> int:
		return self._pitch

	def _set_pitch(self, value: int) -> None:
		self._pitch = max(0, min(100, int(value)))

	def _get_volume(self) -> int:
		return self._volume

	def _set_volume(self, value: int) -> None:
		self._volume = max(0, min(100, int(value)))

	def _get_volumeBoost(self) -> bool:
		return self._volumeBoost

	def _set_volumeBoost(self, enable: bool) -> None:
		self._volumeBoost = bool(enable)

	def speak(self, speechSequence) -> None:
		installed = voiceCatalog.get_installed_voices()
		if not installed:
			return
		if self._voice not in installed:
			self._voice = next(iter(installed.keys()))
		voice_path = installed[self._voice]["path"]

		base_rate_step = _ratePercentToStep(self._rate, self._rateBoost)
		base_pitch_step = _pitchPercentToStep(self._pitch)
		base_volume = self._volume
		base_volume_boost = self._volumeBoost

		cur_rate_adj = 0
		cur_pitch_step = base_pitch_step
		cur_frag_volume = 100
		is_char_mode = False

		fragments: List[netokur_engine.FragmentSpec] = []
		text_buf: List[str] = []

		def flush_text() -> None:
			if not text_buf:
				return
			joined = "".join(text_buf)
			text_buf.clear()
			if not joined:
				return
			if is_char_mode:
				for spell_out, chunk in pronunciation.split_char_mode(joined, voice_id=self._voice):
					fragments.append(
						netokur_engine.FragmentSpec(
							action=netokur_engine.SPVA_SpellOut if spell_out else netokur_engine.SPVA_Speak,
							text=chunk,
							rate_adj=cur_rate_adj,
							pitch_adj=cur_pitch_step,
							volume=cur_frag_volume,
						)
					)
			else:
				for chunk in pronunciation.split_for_engine(joined, voice_id=self._voice):
					fragments.append(
						netokur_engine.FragmentSpec(
							action=netokur_engine.SPVA_Speak,
							text=chunk,
							rate_adj=cur_rate_adj,
							pitch_adj=cur_pitch_step,
							volume=cur_frag_volume,
						)
					)

		for item in speechSequence:
			if isinstance(item, str):
				if item:
					text_buf.append(item)
			elif isinstance(item, IndexCommand):
				flush_text()
				fragments.append(
					netokur_engine.FragmentSpec(
						action=netokur_engine.SPVA_Bookmark,
						text=str(item.index),
					)
				)
			elif isinstance(item, CharacterModeCommand):
				flush_text()
				is_char_mode = bool(item.state)
			elif isinstance(item, BreakCommand):
				flush_text()
				ms = int(item.time) if item.time else 0
				if ms > 0:
					fragments.append(
						netokur_engine.FragmentSpec(
							action=netokur_engine.SPVA_Silence,
							silence_ms=min(ms, 10000),
						)
					)
			elif isinstance(item, PitchCommand):
				flush_text()
				if item.isDefault:
					cur_pitch_step = base_pitch_step
				else:
					target_pitch = max(0, min(100, int(self._pitch * item.multiplier + item.offset)))
					cur_pitch_step = _pitchPercentToStep(target_pitch)
			elif isinstance(item, RateCommand):
				flush_text()
				if item.isDefault:
					cur_rate_adj = 0
				else:
					target_rate = max(0, min(100, int(self._rate * item.multiplier + item.offset)))
					cur_rate_adj = _ratePercentToStep(target_rate, self._rateBoost) - base_rate_step
			elif isinstance(item, VolumeCommand):
				flush_text()
				if item.isDefault:
					cur_frag_volume = 100
				else:
					target_vol = max(0, min(100, int(100 * item.multiplier + item.offset)))
					cur_frag_volume = target_vol

		flush_text()

		if not fragments:
			return

		with self._genLock:
			gen = self._utteranceGen

		self._worker.enqueue_speak(gen, voice_path, fragments, base_rate_step, base_volume, base_volume_boost)

	def cancel(self) -> None:
		with self._genLock:
			self._utteranceGen += 1
		self._worker.clear_queue()
		if self._player is not None:
			try:
				self._player.stop()
			except Exception:
				log.debugWarning("Net Ses TTS: WavePlayer stop failed", exc_info=True)

	def pause(self, switch: bool) -> None:
		if self._player is not None:
			try:
				self._player.pause(switch)
			except Exception:
				log.debugWarning("Net Ses TTS: WavePlayer pause failed", exc_info=True)

	def terminate(self) -> None:
		self.cancel()
		if self._worker is not None:
			self._worker.shutdown()
			self._worker = None
		if self._player is not None:
			try:
				self._player.close()
			except Exception:
				pass
			self._player = None
