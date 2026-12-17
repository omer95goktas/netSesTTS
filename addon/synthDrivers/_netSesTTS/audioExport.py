# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Streaming WAV and Windows Media Foundation MP3 audio exporter (x64 & x86,
# zero external ffmpeg/lame binaries).

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from . import engine
from . import pronunciation
from . import voiceCatalog

SUPPORTED_FORMATS: Tuple[str, ...] = ("mp3", "wav")
SUPPORTED_MP3_BITRATES: Tuple[int, ...] = (64, 96, 128)

_SAMPLE_RATE = engine.SAMPLE_RATE  # 16000 Hz
_BITS_PER_SAMPLE = engine.BITS_PER_SAMPLE  # 16-bit
_CHANNELS = engine.CHANNELS  # 1 (mono)
_FRAME_BYTES = _CHANNELS * (_BITS_PER_SAMPLE // 8)  # 2 bytes
_BYTES_PER_SECOND = _SAMPLE_RATE * _FRAME_BYTES  # 32000 B/s
_MP3_CHUNK_BYTES = _BYTES_PER_SECOND // 2  # 0.5 s chunks (16000 B)
_MP3_SAMPLE_RATES: Tuple[int, ...] = (44100, 22050)

_HUNDRED_NS_PER_SECOND = 10_000_000
_LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x00000800
_MF_VERSION = 0x00020070  # (MF_SDK_VERSION=0x0002 << 16) | MF_API_VERSION=0x0070
_MFSTARTUP_LITE = 1

# Media Foundation / COM HRESULT values (unsigned 32-bit comparison)
_NO_ENCODER_HRESULTS = frozenset({
	0xC00D5212,  # MF_E_TOPO_CODEC_NOT_FOUND
	0xC00D36B4,  # MF_E_INVALIDMEDIATYPE
	0xC00D36C4,  # MF_E_UNSUPPORTED_BYTESTREAM_TYPE
	0xC00D6D60,  # MF_E_TRANSFORM_TYPE_NOT_SET
	0xC00D6D61,  # MF_E_TRANSFORM_NOT_POSSIBLE_FOR_CURRENT_MEDIATYPE_COMBINATION
	0xC00D36D5,  # MF_E_NOT_FOUND
	0x80040154,  # REGDB_E_CLASSNOTREG
})

GUID = engine.GUID
_make_guid = engine._make_guid

# Media Foundation GUIDs (Windows SDK mfapi.h / mfidl.h / mfreadwrite.h)
_MFMediaType_Audio = _make_guid(
	0x73647561, 0x0000, 0x0010, [0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71]
)
_MFAudioFormat_MP3 = _make_guid(
	0x00000055, 0x0000, 0x0010, [0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71]
)
_MF_MT_MAJOR_TYPE = _make_guid(
	0x48EBA18E, 0xF8C9, 0x4687, [0xBF, 0x11, 0x0A, 0x74, 0xC9, 0xF9, 0x6A, 0x8F]
)
_MF_MT_SUBTYPE = _make_guid(
	0xF7E34C9A, 0x42E8, 0x4714, [0xB7, 0x4B, 0xCB, 0x29, 0xD7, 0x2C, 0x35, 0xE5]
)
_MF_MT_AUDIO_NUM_CHANNELS = _make_guid(
	0x37E48BF5, 0x645E, 0x4C5B, [0x89, 0xDE, 0xAD, 0xA9, 0xE2, 0x9B, 0x69, 0x6A]
)
_MF_MT_AUDIO_SAMPLES_PER_SECOND = _make_guid(
	0x5FAEEAE7, 0x0290, 0x4C31, [0x9E, 0x8A, 0xC5, 0x34, 0xF6, 0x8D, 0x9D, 0xBA]
)
_MF_MT_AUDIO_AVG_BYTES_PER_SECOND = _make_guid(
	0x1AAB75C8, 0xCFEF, 0x451C, [0xAB, 0x95, 0xAC, 0x03, 0x4B, 0x8E, 0x17, 0x31]
)
_MF_TRANSCODE_CONTAINERTYPE = _make_guid(
	0x150FF23F, 0x4ABC, 0x478B, [0xAC, 0x4F, 0xE1, 0x91, 0x6F, 0xBA, 0x1C, 0xCA]
)
_MFTranscodeContainerType_MP3 = _make_guid(
	0xE438B912, 0x83F1, 0x4DE6, [0x9E, 0x3A, 0x9F, 0xFB, 0xC6, 0xDD, 0x24, 0xD1]
)
_MF_SINK_WRITER_DISABLE_THROTTLING = _make_guid(
	0x08B845D8, 0x2B74, 0x4AFE, [0x9D, 0x53, 0xBE, 0x16, 0xD2, 0xD5, 0xAE, 0x4F]
)

# Cached COM vtable method prototypes for Media Foundation interfaces
_p_release = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)
_p_attr_set_uint32 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), wt.UINT)
_p_attr_set_guid = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(GUID))
_p_sw_add_stream = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wt.DWORD))
_p_sw_set_input = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p)
_p_sw_void = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)
_p_sw_write_sample = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p)
_p_buf_lock = ctypes.WINFUNCTYPE(
	ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)
)
_p_buf_set_len = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.DWORD)
_p_sample_set_i64 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int64)
_p_sample_add_buf = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)

_mf_lock = threading.Lock()
_mf_loaded = False
_mf_funcs: Optional[dict] = None
_mp3_probe_cache: Optional[bool] = None


class ExportCancelledError(Exception):
	"""Raised when the user cancels an active audio export."""


class Mp3EncoderUnavailableError(RuntimeError):
	"""Raised when Windows Media Foundation MP3 encoding is unavailable (e.g. Windows N)."""


@dataclass(frozen=True)
class ExportResult:
	output_path: str
	fmt: str
	duration_seconds: float
	file_size: int
	paragraphs_done: int
	bitrate_kbps: int = 0


def rate_percent_to_step(rate: int, rate_boost: bool) -> int:
	"""Map NVDA rate (0..100) to NetOkurTts SAPI step (-10..+10), matching netSesTTS.py."""
	r = max(0, min(100, int(rate)))
	if r <= 50:
		return int(round((r - 50) * 10.0 / 50.0))
	max_step = 10.0 if rate_boost else 6.0
	return int(round((r - 50) * max_step / 50.0))


def pitch_percent_to_step(pitch: int) -> int:
	"""Map NVDA pitch (0..100) to NetOkurTts SAPI step (-10..+10), matching netSesTTS.py."""
	p = max(0, min(100, int(pitch)))
	return int(round((p - 50) * 10.0 / 50.0))


def _hr_hex(hr: int) -> str:
	return f"{hr & 0xFFFFFFFF:#010x}"


def _vfn(obj: ctypes.c_void_p, idx: int, proto):
	vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
	return proto(vtbl[idx])


def _com_release(ptr: Optional[ctypes.c_void_p]) -> None:
	if ptr is not None and ptr.value:
		try:
			_vfn(ptr, 2, _p_release)(ptr)
		except Exception:
			pass
		ptr.value = None


def _get_mf_funcs() -> dict:
	global _mf_loaded, _mf_funcs
	with _mf_lock:
		if _mf_loaded:
			if _mf_funcs is None:
				raise Mp3EncoderUnavailableError("Windows Media Foundation libraries are unavailable.")
			return _mf_funcs
		_mf_loaded = True
		try:
			mfplat = ctypes.WinDLL("mfplat.dll", winmode=_LOAD_LIBRARY_SEARCH_SYSTEM32)
			mfrw = ctypes.WinDLL("mfreadwrite.dll", winmode=_LOAD_LIBRARY_SEARCH_SYSTEM32)

			startup = mfplat.MFStartup
			startup.argtypes = [wt.ULONG, wt.DWORD]
			startup.restype = ctypes.c_long

			shutdown = mfplat.MFShutdown
			shutdown.argtypes = []
			shutdown.restype = ctypes.c_long

			create_attrs = mfplat.MFCreateAttributes
			create_attrs.argtypes = [ctypes.POINTER(ctypes.c_void_p), wt.UINT]
			create_attrs.restype = ctypes.c_long

			create_mt = mfplat.MFCreateMediaType
			create_mt.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
			create_mt.restype = ctypes.c_long

			init_wfx = mfplat.MFInitMediaTypeFromWaveFormatEx
			init_wfx.argtypes = [ctypes.c_void_p, ctypes.POINTER(engine.WAVEFORMATEX), wt.UINT]
			init_wfx.restype = ctypes.c_long

			create_buf = mfplat.MFCreateMemoryBuffer
			create_buf.argtypes = [wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
			create_buf.restype = ctypes.c_long

			create_sample = mfplat.MFCreateSample
			create_sample.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
			create_sample.restype = ctypes.c_long

			create_sw = mfrw.MFCreateSinkWriterFromURL
			create_sw.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
			create_sw.restype = ctypes.c_long

			_mf_funcs = {
				"MFStartup": startup,
				"MFShutdown": shutdown,
				"MFCreateAttributes": create_attrs,
				"MFCreateMediaType": create_mt,
				"MFInitMediaTypeFromWaveFormatEx": init_wfx,
				"MFCreateMemoryBuffer": create_buf,
				"MFCreateSample": create_sample,
				"MFCreateSinkWriterFromURL": create_sw,
			}
			return _mf_funcs
		except (OSError, AttributeError) as exc:
			_mf_funcs = None
			raise Mp3EncoderUnavailableError(f"Windows Media Foundation libraries could not be loaded: {exc}") from exc


def _remove_quiet(path: str) -> None:
	try:
		if path and os.path.exists(path):
			os.remove(path)
	except OSError:
		pass


class _WavFileWriter:
	"""Atomic streaming 16 kHz, 16-bit, mono PCM WAV writer."""

	def __init__(self, output_path: str) -> None:
		self.output_path = output_path
		self.part_path = output_path + ".part"
		self.total_pcm_bytes = 0
		self._carry = b""
		self._wf: Optional[wave.Wave_write] = None
		self._closed = False
		try:
			wf = wave.open(self.part_path, "wb")
			wf.setnchannels(_CHANNELS)
			wf.setsampwidth(_BITS_PER_SAMPLE // 8)
			wf.setframerate(_SAMPLE_RATE)
			self._wf = wf
		except Exception:
			self.abort()
			raise

	def write_pcm(self, data: bytes) -> None:
		if not data or self._closed or self._wf is None:
			return
		buf = self._carry + data if self._carry else data
		usable = len(buf) & ~1
		if usable:
			self._wf.writeframesraw(buf[:usable])
			self.total_pcm_bytes += usable
		self._carry = buf[usable:]

	def finalize(self) -> None:
		if self._closed:
			return
		self._closed = True
		wf = self._wf
		self._wf = None
		try:
			if wf is not None:
				if self.total_pcm_bytes == 0:
					silence = b"\x00" * (_BYTES_PER_SECOND // 10)
					wf.writeframesraw(silence)
					self.total_pcm_bytes += len(silence)
				wf.close()
			os.replace(self.part_path, self.output_path)
		except Exception:
			_remove_quiet(self.part_path)
			raise

	def abort(self) -> None:
		if self._closed:
			return
		self._closed = True
		wf = self._wf
		self._wf = None
		if wf is not None:
			try:
				wf.close()
			except Exception:
				pass
		_remove_quiet(self.part_path)


class _MfMp3FileWriter:
	"""Atomic streaming MP3 writer backed by Windows Media Foundation IMFSinkWriter."""

	def __init__(self, output_path: str, bitrate_kbps: int = 64) -> None:
		self.output_path = output_path
		self.part_path = output_path + ".part"
		self.bitrate_kbps = bitrate_kbps if bitrate_kbps in SUPPORTED_MP3_BITRATES else 64
		self.sample_rate = 44100
		self.total_pcm_bytes = 0
		self._pending = bytearray()
		self._mf = _get_mf_funcs()
		self._mf_started = False
		self._writer = ctypes.c_void_p()
		self._stream_index = wt.DWORD(0)
		self._closed = False
		try:
			self._open()
		except Exception:
			self.abort()
			raise

	def _check_hr(self, hr: int, label: str, map_codec: bool = False) -> None:
		if hr >= 0:
			return
		code = hr & 0xFFFFFFFF
		if map_codec and code in _NO_ENCODER_HRESULTS:
			raise Mp3EncoderUnavailableError(f"Windows MP3 encoder unavailable ({label}: {_hr_hex(hr)})")
		raise OSError(f"Media Foundation {label} failed (HRESULT={_hr_hex(hr)})")

	def _open(self) -> None:
		hr = self._mf["MFStartup"](_MF_VERSION, _MFSTARTUP_LITE)
		if hr < 0:
			raise Mp3EncoderUnavailableError(f"MFStartup failed (HRESULT={_hr_hex(hr)})")
		self._mf_started = True

		wfx = engine.WAVEFORMATEX(
			1,  # WAVE_FORMAT_PCM
			_CHANNELS,
			_SAMPLE_RATE,
			_BYTES_PER_SECOND,
			_FRAME_BYTES,
			_BITS_PER_SAMPLE,
			0,
		)
		bytes_per_sec = (self.bitrate_kbps * 1000) // 8
		last_err: Optional[Exception] = None

		for out_rate in _MP3_SAMPLE_RATES:
			attrs = ctypes.c_void_p()
			out_mt = ctypes.c_void_p()
			in_mt = ctypes.c_void_p()
			writer = ctypes.c_void_p()
			try:
				self._check_hr(self._mf["MFCreateAttributes"](ctypes.byref(attrs), 2), "MFCreateAttributes")
				# Explicit MP3 container type because part_path ends with ".part", not ".mp3".
				self._check_hr(
					_vfn(attrs, 24, _p_attr_set_guid)(
						attrs, ctypes.byref(_MF_TRANSCODE_CONTAINERTYPE), ctypes.byref(_MFTranscodeContainerType_MP3)
					),
					"SetGUID(MF_TRANSCODE_CONTAINERTYPE)",
				)
				self._check_hr(
					_vfn(attrs, 21, _p_attr_set_uint32)(
						attrs, ctypes.byref(_MF_SINK_WRITER_DISABLE_THROTTLING), 1
					),
					"SetUINT32(MF_SINK_WRITER_DISABLE_THROTTLING)",
				)
				self._check_hr(
					self._mf["MFCreateSinkWriterFromURL"](self.part_path, None, attrs, ctypes.byref(writer)),
					"MFCreateSinkWriterFromURL",
					map_codec=True,
				)

				self._check_hr(self._mf["MFCreateMediaType"](ctypes.byref(out_mt)), "MFCreateMediaType(out)")
				self._check_hr(
					_vfn(out_mt, 24, _p_attr_set_guid)(
						out_mt, ctypes.byref(_MF_MT_MAJOR_TYPE), ctypes.byref(_MFMediaType_Audio)
					),
					"SetGUID(MF_MT_MAJOR_TYPE)",
				)
				self._check_hr(
					_vfn(out_mt, 24, _p_attr_set_guid)(
						out_mt, ctypes.byref(_MF_MT_SUBTYPE), ctypes.byref(_MFAudioFormat_MP3)
					),
					"SetGUID(MF_MT_SUBTYPE)",
				)
				self._check_hr(
					_vfn(out_mt, 21, _p_attr_set_uint32)(out_mt, ctypes.byref(_MF_MT_AUDIO_NUM_CHANNELS), 1),
					"SetUINT32(NUM_CHANNELS)",
				)
				self._check_hr(
					_vfn(out_mt, 21, _p_attr_set_uint32)(
						out_mt, ctypes.byref(_MF_MT_AUDIO_SAMPLES_PER_SECOND), out_rate
					),
					"SetUINT32(SAMPLES_PER_SECOND)",
				)
				self._check_hr(
					_vfn(out_mt, 21, _p_attr_set_uint32)(
						out_mt, ctypes.byref(_MF_MT_AUDIO_AVG_BYTES_PER_SECOND), bytes_per_sec
					),
					"SetUINT32(AVG_BYTES_PER_SECOND)",
				)

				stream_idx = wt.DWORD(0)
				self._check_hr(
					_vfn(writer, 3, _p_sw_add_stream)(writer, out_mt, ctypes.byref(stream_idx)),
					f"AddStream({out_rate}Hz)",
					map_codec=True,
				)

				self._check_hr(self._mf["MFCreateMediaType"](ctypes.byref(in_mt)), "MFCreateMediaType(in)")
				self._check_hr(
					self._mf["MFInitMediaTypeFromWaveFormatEx"](in_mt, ctypes.byref(wfx), ctypes.sizeof(wfx)),
					"MFInitMediaTypeFromWaveFormatEx",
				)
				self._check_hr(
					_vfn(writer, 4, _p_sw_set_input)(writer, stream_idx.value, in_mt, None),
					f"SetInputMediaType({out_rate}Hz)",
					map_codec=True,
				)
				self._check_hr(_vfn(writer, 5, _p_sw_void)(writer), "BeginWriting", map_codec=True)

				self._writer = writer
				writer = ctypes.c_void_p()
				self._stream_index = stream_idx
				self.sample_rate = out_rate
				return
			except Mp3EncoderUnavailableError as exc:
				last_err = exc
				_com_release(writer)
				_remove_quiet(self.part_path)
			except Exception:
				_com_release(writer)
				_remove_quiet(self.part_path)
				raise
			finally:
				_com_release(in_mt)
				_com_release(out_mt)
				_com_release(attrs)

		if last_err is not None:
			raise last_err
		raise Mp3EncoderUnavailableError("Windows MP3 encoder unavailable.")

	def _write_sample_chunk(self, chunk: bytes) -> None:
		cb = len(chunk)
		if cb <= 0:
			return
		buf = ctypes.c_void_p()
		sample = ctypes.c_void_p()
		locked = False
		try:
			self._check_hr(self._mf["MFCreateMemoryBuffer"](cb, ctypes.byref(buf)), "MFCreateMemoryBuffer")
			data_ptr = ctypes.c_void_p()
			self._check_hr(
				_vfn(buf, 3, _p_buf_lock)(buf, ctypes.byref(data_ptr), None, None),
				"IMFMediaBuffer::Lock",
			)
			locked = True
			ctypes.memmove(data_ptr.value, chunk, cb)
			self._check_hr(_vfn(buf, 4, _p_sw_void)(buf), "IMFMediaBuffer::Unlock")
			locked = False
			self._check_hr(_vfn(buf, 6, _p_buf_set_len)(buf, cb), "IMFMediaBuffer::SetCurrentLength")

			self._check_hr(self._mf["MFCreateSample"](ctypes.byref(sample)), "MFCreateSample")
			self._check_hr(_vfn(sample, 42, _p_sample_add_buf)(sample, buf), "IMFSample::AddBuffer")

			start_100ns = (self.total_pcm_bytes * _HUNDRED_NS_PER_SECOND) // _BYTES_PER_SECOND
			end_bytes = self.total_pcm_bytes + cb
			end_100ns = (end_bytes * _HUNDRED_NS_PER_SECOND) // _BYTES_PER_SECOND
			dur_100ns = max(1, end_100ns - start_100ns)

			self._check_hr(_vfn(sample, 36, _p_sample_set_i64)(sample, start_100ns), "IMFSample::SetSampleTime")
			self._check_hr(_vfn(sample, 38, _p_sample_set_i64)(sample, dur_100ns), "IMFSample::SetSampleDuration")
			self._check_hr(
				_vfn(self._writer, 6, _p_sw_write_sample)(self._writer, self._stream_index.value, sample),
				"IMFSinkWriter::WriteSample",
			)
			self.total_pcm_bytes = end_bytes
		finally:
			if locked and buf.value:
				try:
					_vfn(buf, 4, _p_sw_void)(buf)
				except Exception:
					pass
			_com_release(sample)
			_com_release(buf)

	def write_pcm(self, data: bytes) -> None:
		if not data or self._closed or not self._writer.value:
			return
		self._pending.extend(data)
		while len(self._pending) >= _MP3_CHUNK_BYTES:
			chunk = bytes(self._pending[:_MP3_CHUNK_BYTES])
			del self._pending[:_MP3_CHUNK_BYTES]
			self._write_sample_chunk(chunk)

	def _shutdown_mf(self) -> None:
		_com_release(self._writer)
		if self._mf_started:
			self._mf_started = False
			try:
				self._mf["MFShutdown"]()
			except Exception:
				pass

	def finalize(self) -> None:
		if self._closed:
			return
		self._closed = True
		try:
			usable = len(self._pending) & ~1
			if usable:
				chunk = bytes(self._pending[:usable])
				self._pending.clear()
				self._write_sample_chunk(chunk)
			if self.total_pcm_bytes == 0:
				self._write_sample_chunk(b"\x00" * (_BYTES_PER_SECOND // 10))
			if self._writer.value:
				self._check_hr(_vfn(self._writer, 11, _p_sw_void)(self._writer), "IMFSinkWriter::Finalize")
			self._shutdown_mf()
			os.replace(self.part_path, self.output_path)
		except Exception:
			self._shutdown_mf()
			_remove_quiet(self.part_path)
			raise

	def abort(self) -> None:
		if self._closed:
			return
		self._closed = True
		self._pending.clear()
		self._shutdown_mf()
		_remove_quiet(self.part_path)


def is_mp3_available() -> bool:
	"""Return True if Windows Media Foundation can encode MP3 on this machine (cached)."""
	global _mp3_probe_cache
	if _mp3_probe_cache is not None:
		return _mp3_probe_cache
	com_inited = False
	tmp_dir = ""
	available = False
	try:
		com_inited = engine.init_com_for_thread()
		tmp_dir = tempfile.mkdtemp(prefix="netses_mfprobe_")
		probe_path = os.path.join(tmp_dir, "probe.mp3")
		writer = _MfMp3FileWriter(probe_path, bitrate_kbps=64)
		writer.abort()
		available = True
	except Exception:
		available = False
	finally:
		if tmp_dir:
			_remove_quiet(os.path.join(tmp_dir, "probe.mp3"))
			_remove_quiet(os.path.join(tmp_dir, "probe.mp3.part"))
			try:
				os.rmdir(tmp_dir)
			except OSError:
				pass
		engine.uninit_com_for_thread(com_inited)
	_mp3_probe_cache = available
	return available


def export_paragraphs_to_audio(
	voice_id: str,
	paragraphs: Sequence[str],
	output_path: str,
	fmt: str = "mp3",
	bitrate_kbps: int = 64,
	rate: int = 50,
	rate_boost: bool = False,
	pitch: int = 50,
	volume: int = 100,
	volume_boost: bool = False,
	pause_ms: int = 350,
	progress_cb: Optional[Callable[[int, int, float, float], None]] = None,
	cancel_event: Optional[threading.Event] = None,
) -> ExportResult:
	"""
	Synthesize paragraphs with a dedicated NetOkurVoiceSession and stream directly
	to an MP3 (Windows Media Foundation) or WAV (16 kHz mono 16-bit) file.

	progress_cb receives (done_paragraphs, total_paragraphs, elapsed_seconds, eta_seconds).
	"""
	norm_fmt = (fmt or "mp3").strip().lower().lstrip(".")
	if norm_fmt not in SUPPORTED_FORMATS:
		raise ValueError(f"Unsupported output format: {fmt!r}")
	if not paragraphs:
		raise ValueError("No paragraphs to export.")
	if not output_path:
		raise ValueError("Output path is required.")

	installed = voiceCatalog.get_installed_voices()
	vid = (voice_id or "").strip().lower()
	voice_info = installed.get(vid)
	if not voice_info:
		raise FileNotFoundError(f"Voice is not installed: {voice_id}")
	voice_path = voice_info["path"]

	out_dir = os.path.dirname(os.path.abspath(output_path))
	if out_dir:
		os.makedirs(out_dir, exist_ok=True)

	rate_step = rate_percent_to_step(rate, rate_boost)
	pitch_step = pitch_percent_to_step(pitch)
	clamped_vol = max(0, min(100, int(volume)))
	use_volume_boost = bool(volume_boost)
	clamped_pause = max(0, min(5000, int(pause_ms)))
	silence_bytes = b"\x00" * (int(_SAMPLE_RATE * clamped_pause / 1000.0) * _FRAME_BYTES) if clamped_pause > 0 else b""
	eff_bitrate = bitrate_kbps if bitrate_kbps in SUPPORTED_MP3_BITRATES else 64

	total = len(paragraphs)
	total_chars = sum(max(1, len(p)) for p in paragraphs)
	done_chars = 0
	start_ts = time.monotonic()

	def _is_cancelled() -> bool:
		return cancel_event is not None and cancel_event.is_set()

	com_inited = engine.init_com_for_thread()
	session: Optional[engine.NetOkurVoiceSession] = None
	writer = None
	try:
		if _is_cancelled():
			raise ExportCancelledError()

		session = engine.NetOkurVoiceSession(voice_path)
		if norm_fmt == "wav":
			writer = _WavFileWriter(output_path)
			eff_bitrate = 0
		else:
			writer = _MfMp3FileWriter(output_path, bitrate_kbps=eff_bitrate)

		if progress_cb is not None:
			progress_cb(0, total, 0.0, 0.0)

		write_errors: List[BaseException] = []
		para_pcm_bytes = [0]

		def _on_audio(pcm: bytes) -> None:
			if write_errors or _is_cancelled():
				return
			try:
				if use_volume_boost:
					pcm = engine.apply_volume_boost(pcm)
				writer.write_pcm(pcm)
				para_pcm_bytes[0] += len(pcm)
			except BaseException as exc:
				write_errors.append(exc)

		def _on_bookmark(_bm: int) -> None:
			pass

		def _check_abort() -> bool:
			return bool(write_errors) or _is_cancelled()

		for idx, para in enumerate(paragraphs):
			if _is_cancelled():
				raise ExportCancelledError()

			chunks = pronunciation.split_for_engine(para, voice_id=vid)
			para_pcm_bytes[0] = 0
			if chunks and any(c.strip() for c in chunks):
				frags = [
					engine.FragmentSpec(
						action=engine.SPVA_Speak,
						text=chunk,
						pitch_adj=pitch_step,
						volume=clamped_vol,
					)
					for chunk in chunks
				]
				session.speak(frags, rate_step, clamped_vol, _on_audio, _on_bookmark, _check_abort)
				if write_errors:
					raise write_errors[0]
				if _is_cancelled():
					raise ExportCancelledError()
				if silence_bytes and para_pcm_bytes[0] > 0 and idx + 1 < total:
					writer.write_pcm(silence_bytes)

			done_chars += max(1, len(para))
			elapsed = time.monotonic() - start_ts
			if done_chars > 0 and elapsed > 0.05 and idx + 1 < total:
				eta = elapsed * (total_chars - done_chars) / done_chars
			else:
				eta = 0.0
			if progress_cb is not None:
				progress_cb(idx + 1, total, elapsed, eta)

		if _is_cancelled():
			raise ExportCancelledError()

		total_pcm = writer.total_pcm_bytes
		writer.finalize()
		file_size = os.path.getsize(output_path) if os.path.isfile(output_path) else 0
		duration_s = total_pcm / float(_BYTES_PER_SECOND)
		return ExportResult(
			output_path=output_path,
			fmt=norm_fmt,
			duration_seconds=duration_s,
			file_size=file_size,
			paragraphs_done=total,
			bitrate_kbps=eff_bitrate,
		)
	except BaseException:
		if writer is not None:
			writer.abort()
		raise
	finally:
		if session is not None:
			try:
				session.close()
			except Exception:
				pass
		engine.uninit_com_for_thread(com_inited)
