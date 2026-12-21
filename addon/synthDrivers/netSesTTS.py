# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Speech synthesizer driver for NVDA (2024.1 - 2026.3+, x86 and x64).

from __future__ import annotations

import queue
import threading
import time
import weakref
from collections import OrderedDict
from typing import Any, Callable, List, Optional, Tuple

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
		self._last_wall: Optional[float] = None
		self._last_awake: Optional[float] = None
		self._reset_clock_baseline()

	def _reset_clock_baseline(self) -> None:
		self._last_wall = time.time()
		self._last_awake = netokur_engine.get_unbiased_awake_seconds()

	def _detect_sleep_jump(self) -> bool:
		now_wall = time.time()
		now_awake = netokur_engine.get_unbiased_awake_seconds()
		prev_wall = self._last_wall
		prev_awake = self._last_awake
		self._last_wall = now_wall
		self._last_awake = now_awake
		if prev_wall is None or prev_awake is None or now_awake is None:
			return False
		wall_dt = now_wall - prev_wall
		awake_dt = now_awake - prev_awake
		if awake_dt < 0.0:
			return False
		return (wall_dt - awake_dt) > 2.5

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

	def enqueue_suspend(self, done_ev: threading.Event) -> None:
		self._queue.put(("suspend", done_ev))

	def clear_queue(self) -> None:
		kept: List[Optional[Tuple[str, Any]]] = []
		while True:
			try:
				item = self._queue.get_nowait()
				if item is None or item[0] == "suspend":
					kept.append(item)
			except queue.Empty:
				break
		for item in kept:
			self._queue.put(item)

	def shutdown(self) -> None:
		self._stop_flag.set()
		while True:
			try:
				item = self._queue.get_nowait()
				if item is not None and item[0] == "suspend" and item[1] is not None:
					item[1].set()
			except queue.Empty:
				break
		self._queue.put(None)
		self.join(timeout=5.0)

	def _close_voice(self) -> None:
		if self._session is not None:
			try:
				self._session.close()
			except Exception:
				pass
			self._session = None
			self._loaded_voice_path = None

	def _ensure_voice(
		self,
		voice_path: str,
		force_reload: bool = False,
		retries: int = 1,
		retry_delay: float = 0.20,
		cancel_check: Optional[Callable[[], bool]] = None,
	) -> bool:
		if not force_reload and self._session is not None and self._loaded_voice_path == voice_path:
			return True
		# Release old voice first (important for 32-bit address space & freeing mapped .spd).
		self._close_voice()
		attempts = max(1, int(retries))
		for attempt in range(attempts):
			if self._stop_flag.is_set() or (cancel_check is not None and cancel_check()):
				return False
			try:
				self._session = netokur_engine.NetOkurVoiceSession(voice_path)
				self._loaded_voice_path = voice_path
				return True
			except Exception:
				self._close_voice()
				if attempt + 1 >= attempts:
					log.error(f"Net Ses TTS: Failed to load voice file: {voice_path}", exc_info=True)
					return False
				if self._stop_flag.is_set() or (cancel_check is not None and cancel_check()):
					return False
				time.sleep(retry_delay)
		return False

	def _notify_done_if_active(self, gen: int) -> None:
		driver = self._driver
		if not driver._is_cancelled(gen) and not self._stop_flag.is_set():
			try:
				synthDoneSpeaking.notify(synth=driver)
			except Exception:
				log.debugWarning("Net Ses TTS: synthDoneSpeaking notify failed", exc_info=True)

	def run(self) -> None:
		com_inited = netokur_engine.init_com_for_thread()
		try:
			while not self._stop_flag.is_set():
				item = self._queue.get()
				if item is None:
					break
				cmd, payload = item
				if cmd == "suspend":
					self._close_voice()
					self._driver._close_player()
					self._reset_clock_baseline()
					if payload is not None:
						payload.set()
				elif cmd == "load":
					if not self._driver._is_entering_suspend():
						self._ensure_voice(payload)
				elif cmd == "speak":
					self._handle_speak(*payload)
		except Exception:
			log.error("Net Ses TTS worker crashed unexpectedly", exc_info=True)
		finally:
			self._close_voice()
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
		sleep_jump = self._detect_sleep_jump()
		skip_for_suspend, woke_from_sleep = driver._consume_power_state_for_speak(sleep_jump)
		if skip_for_suspend:
			self._notify_done_if_active(gen)
			return
		if woke_from_sleep:
			self._close_voice()
			driver._close_player()

		cancel_check = lambda: driver._is_cancelled(gen) or self._stop_flag.is_set()
		voice_retries = 5 if woke_from_sleep else 1
		if not self._ensure_voice(
			voice_path,
			force_reload=woke_from_sleep,
			retries=voice_retries,
			retry_delay=0.20,
			cancel_check=cancel_check,
		):
			self._notify_done_if_active(gen)
			return
		if driver._is_cancelled(gen):
			return

		player_retries = 4 if woke_from_sleep else 1
		player = driver._ensure_player(
			retries=player_retries,
			retry_delay=0.15,
			cancel_check=cancel_check,
		)
		if player is None:
			self._notify_done_if_active(gen)
			return

		pending = bytearray()
		# ~64 ms chunking balances responsiveness and low WavePlayer overhead.
		flush_threshold = 2048
		audio_failed = False

		def flush_pending(on_done=None) -> None:
			nonlocal audio_failed
			if audio_failed or driver._is_cancelled(gen):
				pending.clear()
				return
			try:
				if pending:
					data = bytes(pending)
					pending.clear()
					player.feed(data, onDone=on_done)
				elif on_done is not None:
					# Feed 1 silent sample (0.0625 ms) so both WinmmWavePlayer (2024.1) and
					# WasapiWavePlayer (2024.1-2026.x) invoke onDone reliably at exact timeline.
					player.feed(b"\x00\x00", onDone=on_done)
			except Exception:
				audio_failed = True
				pending.clear()
				driver._mark_player_dirty(player)
				log.debugWarning("Net Ses TTS: WavePlayer feed failed; marking player for recovery", exc_info=True)

		def on_audio(pcm_bytes: bytes) -> None:
			if audio_failed or driver._is_cancelled(gen):
				return
			if volume_boost:
				pcm_bytes = netokur_engine.apply_volume_boost(pcm_bytes)
			pending.extend(pcm_bytes)
			if len(pending) >= flush_threshold:
				flush_pending()

		def on_bookmark(index: int) -> None:
			if audio_failed or driver._is_cancelled(gen):
				return

			def _cb(idx=index, g=gen):
				if not driver._is_cancelled(g):
					synthIndexReached.notify(synth=driver, index=idx)

			flush_pending(on_done=_cb)

		try:
			hr = self._session.speak(
				fragments=fragments,
				rate_step=rate_step,
				volume=volume,
				on_audio=on_audio,
				on_bookmark=on_bookmark,
				is_cancelled=lambda: audio_failed or driver._is_cancelled(gen) or self._stop_flag.is_set(),
			)
			if hr < 0 and not driver._is_cancelled(gen) and not audio_failed:
				log.debugWarning(
					f"Net Ses TTS: Engine Speak returned HRESULT={hr & 0xFFFFFFFF:#010x}; scheduling session reload"
				)
				self._close_voice()
		except Exception:
			log.error("Net Ses TTS: Speak failed", exc_info=True)
			self._close_voice()
			self._notify_done_if_active(gen)
			return

		if driver._is_cancelled(gen):
			pending.clear()
			return

		if audio_failed:
			pending.clear()
			driver._close_player()
			self._notify_done_if_active(gen)
			return

		# Flush tail samples. If another utterance is already queued (e.g. Say All),
		# keep audio streaming gaplessly and fire synthDoneSpeaking via onDone.
		try:
			if not self._queue.empty():
				done_notified = [False]

				def _done_cb(g=gen):
					done_notified[0] = True
					if not driver._is_cancelled(g):
						synthDoneSpeaking.notify(synth=driver)

				flush_pending(on_done=_done_cb)
				if audio_failed:
					driver._close_player()
					if not done_notified[0]:
						self._notify_done_if_active(gen)
				return
			flush_pending()
			if audio_failed:
				driver._close_player()
				self._notify_done_if_active(gen)
				return
			player.idle()
		except Exception:
			driver._mark_player_dirty(player)
			driver._close_player()
			log.debugWarning("Net Ses TTS: WavePlayer idle error", exc_info=True)

		self._notify_done_if_active(gen)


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

		self._terminated: bool = False
		self._genLock = threading.Lock()
		self._utteranceGen: int = 0

		self._playerLock = threading.Lock()
		self._player: Any = None
		self._playerDevice: Any = None
		self._playerDirty: bool = False

		self._powerLock = threading.Lock()
		self._suspend_seq: int = 0
		self._reloaded_seq: int = 0
		self._in_suspend: bool = False
		self._suspend_mono: float = 0.0
		self._last_resume_mono: float = 0.0

		self._ensure_player()
		self._worker: Optional[_SynthWorker] = _SynthWorker(self)
		self._worker.start()

		self_ref = weakref.ref(self)

		def _suspend_cb() -> None:
			drv = self_ref()
			if drv is not None:
				drv._on_system_suspend()

		def _resume_cb() -> None:
			drv = self_ref()
			if drv is not None:
				drv._on_system_resume()

		self._power_watcher: Optional[netokur_engine.PowerStateWatcher] = netokur_engine.PowerStateWatcher(
			on_suspend=_suspend_cb,
			on_resume=_resume_cb,
		)

		# Pre-warm the default voice asynchronously so the first utterance has low latency.
		self._worker.enqueue_load(installed[self._voice]["path"])

	def _mark_player_dirty(self, failed_player: Any = None) -> None:
		with self._playerLock:
			if failed_player is None or self._player is failed_player:
				self._playerDirty = True

	def _close_player(self) -> None:
		with self._playerLock:
			player = self._player
			self._player = None
			self._playerDevice = None
			self._playerDirty = False
		if player is not None:
			try:
				player.stop()
			except Exception:
				pass
			try:
				player.close()
			except Exception:
				pass

	def _ensure_player(
		self,
		retries: int = 1,
		retry_delay: float = 0.15,
		cancel_check: Optional[Callable[[], bool]] = None,
	) -> Any:
		if self._terminated:
			return None
		target_dev = _getOutputDevice()
		old_player = None
		with self._playerLock:
			if (
				self._player is not None
				and not self._playerDirty
				and self._playerDevice == target_dev
			):
				return self._player
			old_player = self._player
			self._player = None
			self._playerDevice = None
			self._playerDirty = False
		if old_player is not None:
			try:
				old_player.stop()
			except Exception:
				pass
			try:
				old_player.close()
			except Exception:
				pass

		attempts = max(1, int(retries))
		for attempt in range(attempts):
			if self._terminated or (cancel_check is not None and cancel_check()):
				return None
			target_dev = _getOutputDevice()
			try:
				new_player = nvwave.WavePlayer(
					channels=netokur_engine.CHANNELS,
					samplesPerSec=netokur_engine.SAMPLE_RATE,
					bitsPerSample=netokur_engine.BITS_PER_SAMPLE,
					outputDevice=target_dev,
				)
				with self._playerLock:
					if self._terminated:
						stale = new_player
					else:
						stale = self._player
						self._player = new_player
						self._playerDevice = target_dev
						self._playerDirty = False
				if stale is not None:
					try:
						stale.close()
					except Exception:
						pass
				return None if self._terminated else new_player
			except Exception:
				if attempt + 1 >= attempts:
					log.warning("Net Ses TTS: Failed to initialize WavePlayer", exc_info=True)
					return None
				if self._terminated or (cancel_check is not None and cancel_check()):
					return None
				time.sleep(retry_delay)
		return None

	def _is_entering_suspend(self) -> bool:
		with self._powerLock:
			return self._in_suspend and (time.monotonic() - self._suspend_mono) < 0.6

	def _on_system_suspend(self) -> None:
		if self._terminated:
			return
		with self._powerLock:
			self._suspend_seq += 1
			self._in_suspend = True
			self._suspend_mono = time.monotonic()
		self.cancel()
		worker = self._worker
		if worker is not None:
			done_ev = threading.Event()
			worker.enqueue_suspend(done_ev)
			done_ev.wait(timeout=1.2)

	def _on_system_resume(self) -> None:
		if self._terminated:
			return
		now_mono = time.monotonic()
		with self._powerLock:
			was_in_suspend = self._in_suspend
			self._in_suspend = False
			self._suspend_mono = 0.0
			if self._reloaded_seq >= self._suspend_seq:
				if was_in_suspend or self._last_resume_mono == 0.0 or (now_mono - self._last_resume_mono) > 2.0:
					self._suspend_seq += 1
			self._last_resume_mono = now_mono

	def _consume_power_state_for_speak(self, sleep_jump: bool) -> Tuple[bool, bool]:
		now_mono = time.monotonic()
		with self._powerLock:
			if self._in_suspend:
				if not sleep_jump and (now_mono - self._suspend_mono) < 0.6:
					return True, False
				self._in_suspend = False
				self._suspend_mono = 0.0
			if sleep_jump and self._reloaded_seq >= self._suspend_seq:
				self._suspend_seq += 1
			if self._reloaded_seq < self._suspend_seq:
				self._reloaded_seq = self._suspend_seq
				self._last_resume_mono = now_mono
				return False, True
			return False, False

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
		if self._worker is not None:
			self._worker.clear_queue()
		with self._playerLock:
			player = self._player
		if player is not None:
			try:
				player.stop()
			except Exception:
				self._mark_player_dirty(player)
				log.debugWarning("Net Ses TTS: WavePlayer stop failed", exc_info=True)

	def pause(self, switch: bool) -> None:
		with self._playerLock:
			player = self._player
		if player is not None:
			try:
				player.pause(switch)
			except Exception:
				log.debugWarning("Net Ses TTS: WavePlayer pause failed", exc_info=True)

	def terminate(self) -> None:
		self._terminated = True
		watcher = getattr(self, "_power_watcher", None)
		self._power_watcher = None
		if watcher is not None:
			watcher.close()
		self.cancel()
		if self._worker is not None:
			self._worker.shutdown()
			self._worker = None
		self._close_player()
