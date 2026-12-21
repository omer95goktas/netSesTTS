# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Direct ctypes COM bridge to NetOkurTts.dll (x64 & x86, registry-free).

from __future__ import annotations

import array
import ctypes
import ctypes.wintypes as wt
import math
import os
import threading
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, Tuple

SAMPLE_RATE = 16000
BITS_PER_SAMPLE = 16
CHANNELS = 1

# Optional soft-limited PCM volume boost (+6.85 dB linear gain with smooth tanh knee).
# Linear up to _BOOST_KNEE so normal speech has zero harmonic distortion; peaks gently
# compress below _BOOST_CEIL so louder voices never hard-clip or crackle.
VOLUME_BOOST_GAIN = 2.2
_BOOST_KNEE = 0.72
_BOOST_CEIL = 0.988
_BOOST_LUT_LOCK = threading.Lock()
_BOOST_LUT: Optional[Tuple[int, ...]] = None


def _get_volume_boost_lut() -> Tuple[int, ...]:
	global _BOOST_LUT
	lut = _BOOST_LUT
	if lut is not None:
		return lut
	with _BOOST_LUT_LOCK:
		if _BOOST_LUT is not None:
			return _BOOST_LUT
		table = [0] * 65536
		scale = 32767.0
		head = _BOOST_CEIL - _BOOST_KNEE
		for s in range(-32768, 32768):
			y = (s / scale) * VOLUME_BOOST_GAIN
			ay = abs(y)
			if ay > _BOOST_KNEE:
				ay = _BOOST_KNEE + head * math.tanh((ay - _BOOST_KNEE) / head)
				y = ay if y >= 0.0 else -ay
			out = int(round(y * scale))
			if out > 32767:
				out = 32767
			elif out < -32768:
				out = -32768
			table[s & 0xFFFF] = out
		_BOOST_LUT = tuple(table)
		return _BOOST_LUT


def apply_volume_boost(pcm_bytes: bytes) -> bytes:
	"""Apply optional soft-limited volume boost to little-endian 16-bit mono PCM bytes."""
	n = len(pcm_bytes)
	if n < 2:
		return pcm_bytes
	even = n & ~1
	samples = array.array("h")
	samples.frombytes(pcm_bytes[:even] if even != n else pcm_bytes)
	lut = _get_volume_boost_lut()
	return array.array("h", map(lut.__getitem__, samples)).tobytes()

# SAPI5 fragment action constants
SPVA_Speak = 0
SPVA_Silence = 1
SPVA_Pronounce = 2
SPVA_Bookmark = 3
SPVA_SpellOut = 4

# Wait: check exact SAPI5 SPVACTIONS enum order from Windows SDK sapi.h!
# enum SPVACTIONS { SPVA_Speak=0, SPVA_Silence=1, SPVA_Pronounce=2, SPVA_Bookmark=3, SPVA_SpellOut=4, SPVA_Section=5, SPVA_ParseUnknownTag=6 }
# SAPI5 engine site action flags
SPVES_CONTINUE = 0
SPVES_ABORT = 1 << 0
SPVES_SKIP = 1 << 1

# SAPI5 event IDs
SPEI_TTS_BOOKMARK = 4

# COM constants
COINIT_MULTITHREADED = 0x0
E_NOINTERFACE = -2147467262
E_NOTIMPL = -2147467263
SPERR_NOT_FOUND = -2147200966
RPC_E_CHANGED_MODE = -2147417850

# Windows power broadcast event constants (winuser.h / powersetting.h)
PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
DEVICE_NOTIFY_CALLBACK = 2


class GUID(ctypes.Structure):
	_fields_ = [
		("Data1", wt.DWORD),
		("Data2", wt.WORD),
		("Data3", wt.WORD),
		("Data4", ctypes.c_ubyte * 8),
	]


def _make_guid(d1: int, d2: int, d3: int, d4: Sequence[int]) -> GUID:
	return GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))


CLSID_NetOkurTts = _make_guid(
	0x3B1D760B, 0x6931, 0x461F, [0xB8, 0xCF, 0xD3, 0x6A, 0x19, 0x96, 0x85, 0x24]
)
IID_IClassFactory = _make_guid(
	0x00000001, 0x0000, 0x0000, [0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46]
)
IID_ISpTTSEngine = _make_guid(
	0xA74D7C8E, 0x4CC5, 0x4F2F, [0xA6, 0xEB, 0x80, 0x4D, 0xEE, 0x18, 0x50, 0x0E]
)
IID_ISpObjectWithToken = _make_guid(
	0x5B559F40, 0xE952, 0x11D2, [0xBB, 0x91, 0x00, 0xC0, 0x4F, 0x8E, 0xE6, 0xC0]
)
SPDFID_WaveFormatEx = _make_guid(
	0xC31ADBAE, 0x527F, 0x4FF5, [0xA2, 0x30, 0xF6, 0x2B, 0xB6, 0x1F, 0xF7, 0x0C]
)


class WAVEFORMATEX(ctypes.Structure):
	_fields_ = [
		("wFormatTag", wt.WORD),
		("nChannels", wt.WORD),
		("nSamplesPerSec", wt.DWORD),
		("nAvgBytesPerSec", wt.DWORD),
		("nBlockAlign", wt.WORD),
		("wBitsPerSample", wt.WORD),
		("cbSize", wt.WORD),
	]


class SPEVENT(ctypes.Structure):
	_fields_ = [
		("eEventId", wt.WORD),
		("elParamType", wt.WORD),
		("ulStreamNum", wt.ULONG),
		("ullAudioStreamOffset", ctypes.c_uint64),
		("wParam", ctypes.c_size_t),
		("lParam", ctypes.c_ssize_t),
	]


class SPVPITCH(ctypes.Structure):
	_fields_ = [
		("MiddleAdj", wt.LONG),
		("RangeAdj", wt.LONG),
	]


class SPVCONTEXT(ctypes.Structure):
	_fields_ = [
		("pCategory", ctypes.c_wchar_p),
		("pBefore", ctypes.c_wchar_p),
		("pAfter", ctypes.c_wchar_p),
	]


class SPVSTATE(ctypes.Structure):
	_fields_ = [
		("eAction", ctypes.c_int),
		("LangID", wt.WORD),
		("wReserved", wt.WORD),
		("EmphAdj", wt.LONG),
		("RateAdj", wt.LONG),
		("Volume", wt.ULONG),
		("PitchAdj", SPVPITCH),
		("SilenceMSecs", wt.ULONG),
		("pPhoneIds", ctypes.c_void_p),
		("ePartOfSpeech", ctypes.c_int),
		("Context", SPVCONTEXT),
	]


class SPVTEXTFRAG(ctypes.Structure):
	pass


SPVTEXTFRAG._fields_ = [
	("pNext", ctypes.POINTER(SPVTEXTFRAG)),
	("State", SPVSTATE),
	("pTextStart", ctypes.c_wchar_p),
	("ulTextLen", wt.ULONG),
	("ulTextSrcOffset", wt.ULONG),
]


# COM callback prototype definitions
_QI_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
_ADDREF_T = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)
_GETSTR_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p))
_DUMMY_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)

_ADDEV_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(SPEVENT), wt.ULONG)
_GETINT_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64))
_GETACT_T = ctypes.WINFUNCTYPE(wt.DWORD, ctypes.c_void_p)
_WRITE_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG))
_GETRATE_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wt.LONG))
_GETVOL_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wt.USHORT))
_GETSKIP_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(wt.LONG))
_COMPSKIP_T = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.LONG)


_ole32 = ctypes.windll.ole32
_CoInitializeEx = _ole32.CoInitializeEx
_CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
_CoInitializeEx.restype = ctypes.c_long

_CoUninitialize = _ole32.CoUninitialize
_CoUninitialize.argtypes = []
_CoUninitialize.restype = None

_CoTaskMemAlloc = _ole32.CoTaskMemAlloc
_CoTaskMemAlloc.argtypes = [ctypes.c_size_t]
_CoTaskMemAlloc.restype = ctypes.c_void_p

_POWER_CB_T = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p, wt.ULONG, ctypes.c_void_p)


class _DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS(ctypes.Structure):
	_fields_ = [
		("Callback", _POWER_CB_T),
		("Context", ctypes.c_void_p),
	]


_QueryUnbiasedInterruptTime = None
try:
	_k32 = ctypes.windll.kernel32
	_quit_fn = getattr(_k32, "QueryUnbiasedInterruptTime", None)
	if _quit_fn is not None:
		_quit_fn.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
		_quit_fn.restype = wt.BOOL
		_QueryUnbiasedInterruptTime = _quit_fn
except Exception:
	_QueryUnbiasedInterruptTime = None

_PowerRegisterSuspendResumeNotification = None
_PowerUnregisterSuspendResumeNotification = None
try:
	_powrprof = ctypes.windll.powrprof
	_pwr_reg = getattr(_powrprof, "PowerRegisterSuspendResumeNotification", None)
	_pwr_unreg = getattr(_powrprof, "PowerUnregisterSuspendResumeNotification", None)
	if _pwr_reg is not None and _pwr_unreg is not None:
		_pwr_reg.argtypes = [wt.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
		_pwr_reg.restype = wt.DWORD
		_pwr_unreg.argtypes = [ctypes.c_void_p]
		_pwr_unreg.restype = wt.DWORD
		_PowerRegisterSuspendResumeNotification = _pwr_reg
		_PowerUnregisterSuspendResumeNotification = _pwr_unreg
except Exception:
	_PowerRegisterSuspendResumeNotification = None
	_PowerUnregisterSuspendResumeNotification = None


def get_unbiased_awake_seconds() -> Optional[float]:
	"""Return Windows unbiased awake interrupt time in seconds (excludes sleep and hibernate)."""
	fn = _QueryUnbiasedInterruptTime
	if fn is None:
		return None
	ticks = ctypes.c_uint64(0)
	try:
		if fn(ctypes.byref(ticks)):
			return ticks.value / 10_000_000.0
	except Exception:
		pass
	return None


class PowerStateWatcher:
	"""Subscribes to Windows suspend/resume notifications (S3 sleep, Modern Standby, hibernate)."""

	def __init__(
		self,
		on_suspend: Optional[Callable[[], None]] = None,
		on_resume: Optional[Callable[[], None]] = None,
	) -> None:
		self._on_suspend = on_suspend
		self._on_resume = on_resume
		self._lock = threading.Lock()
		self._closed = False
		self._handle = ctypes.c_void_p()
		self._cb_ref = None
		self._params = None
		self._register()

	@property
	def active(self) -> bool:
		return bool(self._handle and self._handle.value) and not self._closed

	def _register(self) -> None:
		reg_fn = _PowerRegisterSuspendResumeNotification
		if reg_fn is None:
			return

		def _callback(_context, event_type, _setting):
			try:
				if self._closed:
					return 0
				if event_type == PBT_APMSUSPEND:
					fn = self._on_suspend
					if fn is not None:
						fn()
				elif event_type in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
					fn = self._on_resume
					if fn is not None:
						fn()
			except Exception:
				pass
			return 0

		try:
			cb = _POWER_CB_T(_callback)
			params = _DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS(cb, None)
			handle = ctypes.c_void_p()
			rc = reg_fn(
				DEVICE_NOTIFY_CALLBACK,
				ctypes.cast(ctypes.byref(params), ctypes.c_void_p),
				ctypes.byref(handle),
			)
			if rc == 0 and handle.value:
				self._cb_ref = cb
				self._params = params
				self._handle = handle
		except Exception:
			self._handle = ctypes.c_void_p()
			self._params = None
			self._cb_ref = None

	def close(self) -> None:
		with self._lock:
			if self._closed:
				return
			self._closed = True
			handle = self._handle
			self._handle = ctypes.c_void_p()
		unreg_fn = _PowerUnregisterSuspendResumeNotification
		if unreg_fn is not None and handle and handle.value:
			try:
				unreg_fn(handle)
			except Exception:
				pass
		self._params = None
		self._cb_ref = None
		self._on_suspend = None
		self._on_resume = None

	def __del__(self) -> None:
		try:
			self.close()
		except Exception:
			pass


def _vcall(obj: ctypes.c_void_p, idx: int, restype, argtypes, *args):
	vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
	fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])
	return fn(obj, *args)


def get_arch_subdir() -> str:
	return "x64" if ctypes.sizeof(ctypes.c_void_p) == 8 else "x86"


def get_engine_dll_path() -> str:
	base = os.path.dirname(os.path.abspath(__file__))
	return os.path.join(base, "engine", get_arch_subdir(), "NetOkurTts.dll")


def get_default_lexicon_path() -> str:
	base = os.path.dirname(os.path.abspath(__file__))
	return os.path.join(base, "data", "word_lexicon.tsv")


def is_engine_available() -> bool:
	return os.path.isfile(get_engine_dll_path())


_dll_lock = threading.Lock()
_cached_dll: Optional[ctypes.WinDLL] = None


def _load_dll() -> ctypes.WinDLL:
	global _cached_dll
	with _dll_lock:
		if _cached_dll is not None:
			return _cached_dll
		dll_path = get_engine_dll_path()
		if not os.path.isfile(dll_path):
			raise FileNotFoundError(f"NetOkurTts.dll not found for {get_arch_subdir()}: {dll_path}")
		dll = ctypes.WinDLL(dll_path)
		dll.DllGetClassObject.argtypes = [
			ctypes.POINTER(GUID),
			ctypes.POINTER(GUID),
			ctypes.POINTER(ctypes.c_void_p),
		]
		dll.DllGetClassObject.restype = ctypes.c_long
		_cached_dll = dll
		return dll


def init_com_for_thread() -> bool:
	hr = _CoInitializeEx(None, COINIT_MULTITHREADED)
	# S_OK (0) or S_FALSE (1) require matching CoUninitialize; RPC_E_CHANGED_MODE does not.
	return hr in (0, 1)


def uninit_com_for_thread(should_uninit: bool) -> None:
	if should_uninit:
		_CoUninitialize()


@dataclass(frozen=True)
class FragmentSpec:
	action: int
	text: str = ""
	rate_adj: int = 0
	pitch_adj: int = 0
	volume: int = 100
	silence_ms: int = 0


class NetOkurVoiceSession:
	"""Owns a single registry-free ISpTTSEngine instance bound to one .spd voice."""

	def __init__(self, voice_path: str, lexicon_path: Optional[str] = None) -> None:
		self.voice_path = voice_path
		self.lexicon_path = lexicon_path if lexicon_path and os.path.isfile(lexicon_path) else get_default_lexicon_path()
		if not os.path.isfile(self.lexicon_path):
			self.lexicon_path = ""
		self._engine = ctypes.c_void_p()
		self._tok_cbs = None
		self._tok_vtbl = None
		self._tok_obj = None
		self._open()

	def _open(self) -> None:
		dll = _load_dll()
		factory = ctypes.c_void_p()
		hr = dll.DllGetClassObject(
			ctypes.byref(CLSID_NetOkurTts),
			ctypes.byref(IID_IClassFactory),
			ctypes.byref(factory),
		)
		if hr != 0 or not factory.value:
			raise OSError(f"DllGetClassObject failed (HRESULT={hr & 0xFFFFFFFF:#010x})")

		engine = ctypes.c_void_p()
		hr = _vcall(
			factory,
			3,
			ctypes.c_long,
			[ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
			None,
			ctypes.byref(IID_ISpTTSEngine),
			ctypes.byref(engine),
		)
		if hr != 0 or not engine.value:
			raise OSError(f"IClassFactory::CreateInstance failed (HRESULT={hr & 0xFFFFFFFF:#010x})")

		with_tok = ctypes.c_void_p()
		hr = _vcall(
			engine,
			0,
			ctypes.c_long,
			[ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
			ctypes.byref(IID_ISpObjectWithToken),
			ctypes.byref(with_tok),
		)
		if hr != 0 or not with_tok.value:
			_vcall(engine, 2, wt.ULONG, [])
			raise OSError(f"QueryInterface(ISpObjectWithToken) failed (HRESULT={hr & 0xFFFFFFFF:#010x})")

		token_vals = {
			"NetOkurBackend": "own",
			"NetOkurVoicePath": self.voice_path,
		}
		if self.lexicon_path:
			token_vals["NetOkurLexiconPath"] = self.lexicon_path

		def tok_qi(this, riid, ppv):
			if ppv:
				ppv[0] = None
			return E_NOINTERFACE

		def tok_addref_release(this):
			return 1

		def tok_get_string(this, name, out_ptr):
			val = token_vals.get(name)
			if val is None:
				out_ptr[0] = None
				return SPERR_NOT_FOUND
			encoded = (val + "\0").encode("utf-16le")
			mem = _CoTaskMemAlloc(len(encoded))
			if not mem:
				out_ptr[0] = None
				return -2147024882  # E_OUTOFMEMORY
			ctypes.memmove(mem, encoded, len(encoded))
			out_ptr[0] = mem
			return 0

		def tok_dummy(this):
			return E_NOTIMPL

		tok_cbs = [_QI_T(tok_qi), _ADDREF_T(tok_addref_release), _ADDREF_T(tok_addref_release)] + [
			_DUMMY_T(tok_dummy)
		] * 25
		tok_cbs[6] = _GETSTR_T(tok_get_string)
		tok_vtbl = (ctypes.c_void_p * len(tok_cbs))(*[ctypes.cast(cb, ctypes.c_void_p) for cb in tok_cbs])
		tok_obj = ctypes.c_void_p(ctypes.addressof(tok_vtbl))

		hr = _vcall(with_tok, 3, ctypes.c_long, [ctypes.c_void_p], ctypes.byref(tok_obj))
		_vcall(with_tok, 2, wt.ULONG, [])
		if hr != 0:
			_vcall(engine, 2, wt.ULONG, [])
			raise OSError(f"SetObjectToken failed for {self.voice_path} (HRESULT={hr & 0xFFFFFFFF:#010x})")

		self._tok_cbs = tok_cbs
		self._tok_vtbl = tok_vtbl
		self._tok_obj = tok_obj
		self._engine = engine

	def close(self) -> None:
		engine = self._engine
		self._engine = ctypes.c_void_p()
		if engine and engine.value:
			try:
				_vcall(engine, 2, wt.ULONG, [])
			except Exception:
				pass
		self._tok_obj = None
		self._tok_vtbl = None
		self._tok_cbs = None

	def __del__(self) -> None:
		try:
			self.close()
		except Exception:
			pass

	def speak(
		self,
		fragments: Sequence[FragmentSpec],
		rate_step: int,
		volume: int,
		on_audio: Callable[[bytes], None],
		on_bookmark: Callable[[int], None],
		is_cancelled: Callable[[], bool],
	) -> int:
		"""Synthesize fragment sequence, streaming 16 kHz mono int16 PCM via on_audio."""
		if not self._engine or not self._engine.value:
			raise RuntimeError("NetOkurVoiceSession is closed")
		if not fragments:
			return 0

		clamped_rate = max(-10, min(10, int(rate_step)))
		clamped_vol = max(0, min(100, int(volume)))

		# Keep buffers alive across the native Speak call.
		c_frags = (SPVTEXTFRAG * len(fragments))()
		kept_buffers = []
		src_offset = 0
		for i, spec in enumerate(fragments):
			frag = c_frags[i]
			frag.State.eAction = spec.action
			frag.State.RateAdj = max(-10, min(10, int(spec.rate_adj)))
			frag.State.PitchAdj.MiddleAdj = max(-10, min(10, int(spec.pitch_adj)))
			frag.State.PitchAdj.RangeAdj = 0
			frag.State.Volume = max(0, min(100, int(spec.volume)))
			frag.State.SilenceMSecs = max(0, int(spec.silence_ms))
			if spec.text:
				buf = ctypes.create_unicode_buffer(spec.text)
				kept_buffers.append(buf)
				frag.pTextStart = ctypes.cast(buf, ctypes.c_wchar_p)
				frag.ulTextLen = len(spec.text)
			else:
				frag.pTextStart = None
				frag.ulTextLen = 0
			frag.ulTextSrcOffset = src_offset
			src_offset += frag.ulTextLen
			if i + 1 < len(fragments):
				frag.pNext = ctypes.pointer(c_frags[i + 1])
			else:
				frag.pNext = None

		cb_aborted = False

		def _should_abort() -> bool:
			nonlocal cb_aborted
			if cb_aborted:
				return True
			try:
				if is_cancelled():
					return True
			except Exception:
				cb_aborted = True
				return True
			return False

		def site_qi(this, riid, ppv):
			if ppv:
				ppv[0] = None
			return E_NOINTERFACE

		def site_addref_release(this):
			return 1

		def site_add_events(this, evs, cnt):
			nonlocal cb_aborted
			if _should_abort():
				return 0
			try:
				for idx in range(cnt):
					ev = evs[idx]
					if ev.eEventId == SPEI_TTS_BOOKMARK:
						on_bookmark(int(ev.wParam))
			except Exception:
				cb_aborted = True
			return 0

		def site_get_interest(this, out):
			out[0] = 1 << SPEI_TTS_BOOKMARK
			return 0

		def site_get_actions(this):
			return SPVES_ABORT if _should_abort() else SPVES_CONTINUE

		def site_write(this, buf, cb, written):
			nonlocal cb_aborted
			if _should_abort():
				if written:
					written[0] = 0
				return 0
			if cb > 0 and buf:
				try:
					on_audio(ctypes.string_at(buf, cb))
				except Exception:
					cb_aborted = True
					if written:
						written[0] = 0
					return 0
			if written:
				written[0] = cb
			return 0

		def site_get_rate(this, out):
			out[0] = clamped_rate
			return 0

		def site_get_volume(this, out):
			out[0] = clamped_vol
			return 0

		def site_get_skip(this, t, n):
			return E_NOTIMPL

		def site_complete_skip(this, n):
			return 0

		site_cbs = [
			_QI_T(site_qi),
			_ADDREF_T(site_addref_release),
			_ADDREF_T(site_addref_release),
			_ADDEV_T(site_add_events),
			_GETINT_T(site_get_interest),
			_GETACT_T(site_get_actions),
			_WRITE_T(site_write),
			_GETRATE_T(site_get_rate),
			_GETVOL_T(site_get_volume),
			_GETSKIP_T(site_get_skip),
			_COMPSKIP_T(site_complete_skip),
		]
		site_vtbl = (ctypes.c_void_p * len(site_cbs))(*[ctypes.cast(cb, ctypes.c_void_p) for cb in site_cbs])
		site_obj = ctypes.c_void_p(ctypes.addressof(site_vtbl))

		wfx = WAVEFORMATEX(
			1,  # WAVE_FORMAT_PCM
			CHANNELS,
			SAMPLE_RATE,
			SAMPLE_RATE * CHANNELS * (BITS_PER_SAMPLE // 8),
			CHANNELS * (BITS_PER_SAMPLE // 8),
			BITS_PER_SAMPLE,
			0,
		)

		hr = _vcall(
			self._engine,
			3,
			ctypes.c_long,
			[
				wt.DWORD,
				ctypes.POINTER(GUID),
				ctypes.POINTER(WAVEFORMATEX),
				ctypes.POINTER(SPVTEXTFRAG),
				ctypes.c_void_p,
			],
			0,
			ctypes.byref(SPDFID_WaveFormatEx),
			ctypes.byref(wfx),
			ctypes.byref(c_frags[0]),
			ctypes.byref(site_obj),
		)
		return hr
