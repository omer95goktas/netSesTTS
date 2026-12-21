# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Accessible Document Reader & WAV/MP3 Audio Converter dialog.

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple

import addonHandler
import config
import gui
import nvwave
import ui
import wx
from gui import guiHelper
from logHandler import log

from synthDrivers._netSesTTS import audioExport
from synthDrivers._netSesTTS import documentLoader
from synthDrivers._netSesTTS import engine
from synthDrivers._netSesTTS import liveDictionary
from synthDrivers._netSesTTS import pronunciation
from synthDrivers._netSesTTS import voiceCatalog

addonHandler.initTranslation()

_active_dialog: Optional["DocumentReaderDialog"] = None

# Above this total character count, keep the full document in memory and display
# only the active paragraph inside wx.TextCtrl so NVDA remains snappy on large books.
_MAX_INLINE_CHARS = 500_000
_PLAY_PAUSE_BETWEEN_PARAS_MS = 250
_BOOKMARK_SAVE_INTERVAL = 10
_PROGRESS_UI_INTERVAL_S = 0.2
_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _get_output_device():
	"""Return NVDA's configured audio output device across NVDA 2024.1 and 2025.1+/2026.x."""
	try:
		if "audio" in config.conf and "outputDevice" in config.conf["audio"]:
			return config.conf["audio"]["outputDevice"]
	except Exception:
		pass
	try:
		return config.conf["speech"]["outputDevice"]
	except Exception:
		return nvwave.WAVE_MAPPER


def _get_initial_speech_settings(installed_ids: Sequence[str]) -> Tuple[str, int, bool, int, int, bool]:
	"""Read voice/rate/rateBoost/pitch/volume/volumeBoost from active Net Ses TTS synth if available."""
	default_vid = installed_ids[0] if installed_ids else ""
	try:
		import synthDriverHandler

		synth = synthDriverHandler.getSynth()
		if synth is not None and getattr(synth, "name", None) == "netSesTTS":
			vid = str(getattr(synth, "voice", "") or "").strip().lower()
			if vid not in installed_ids:
				vid = default_vid
			rate = max(0, min(100, int(getattr(synth, "rate", 50))))
			rate_boost = bool(getattr(synth, "rateBoost", False))
			pitch = max(0, min(100, int(getattr(synth, "pitch", 50))))
			volume = max(0, min(100, int(getattr(synth, "volume", 100))))
			volume_boost = bool(getattr(synth, "volumeBoost", False))
			return vid, rate, rate_boost, pitch, volume, volume_boost
	except Exception:
		pass
	return default_vid, 50, False, 50, 100, False


def _cancel_nvda_speech() -> None:
	try:
		import speech

		speech.cancelSpeech()
	except Exception:
		pass


def _sanitize_filename(name: str) -> str:
	cleaned = _UNSAFE_FILENAME_RE.sub("_", (name or "").strip()).strip(". ")
	return cleaned[:80] if cleaned else "net_ses_audio"


def _build_auto_export_path(source_path: str, fmt: str) -> Optional[str]:
	"""Return '<source_dir>/<source_stem>.<fmt>' when source_path lives in an existing folder."""
	if not source_path:
		return None
	abs_path = os.path.abspath(source_path)
	src_dir = os.path.dirname(abs_path)
	stem = os.path.splitext(os.path.basename(abs_path))[0].strip()
	if not src_dir or not stem or not os.path.isdir(src_dir):
		return None
	return os.path.join(src_dir, f"{stem}.{fmt}")


def _format_duration(seconds: float) -> str:
	total = max(0, int(round(seconds)))
	hours, rem = divmod(total, 3600)
	minutes, secs = divmod(rem, 60)
	if hours > 0:
		# Translators: Compact duration formatted with hours and minutes.
		return _("{h} h {m} min").format(h=hours, m=minutes)
	if minutes > 0:
		# Translators: Compact duration formatted with minutes and seconds.
		return _("{m} min {s} s").format(m=minutes, s=secs)
	# Translators: Compact duration formatted in seconds.
	return _("{s} s").format(s=secs)


def _format_file_size(num_bytes: int) -> str:
	size = max(0, int(num_bytes))
	if size >= 1024 * 1024:
		return f"{size / (1024.0 * 1024.0):.2f} MB"
	if size >= 1024:
		return f"{size / 1024.0:.1f} KB"
	return f"{size} B"


def _format_load_error(exc: documentLoader.DocumentLoadError) -> str:
	code = getattr(exc, "code", "read_failed")
	if code == "not_found":
		# Translators: Error shown when a chosen document file no longer exists.
		return _("The selected file could not be found.")
	if code == "too_large":
		# Translators: Error shown when a document exceeds the 100 MB safety limit.
		return _("The selected file is too large to open safely (maximum 100 MB).")
	if code == "legacy_doc":
		# Translators: Error shown when the user selects an unsupported legacy .doc file.
		return _("Legacy Word (.doc) files are not supported. Please save the document as .docx and try again.")
	if code == "unsupported":
		# Translators: Error shown when the user selects an unsupported document extension.
		return _("This file format is not supported.")
	if code == "empty":
		# Translators: Error shown when a document contains no readable text.
		return _("No readable text was found in this document.")
	if code == "invalid_archive":
		# Translators: Error shown when a DOCX, ODT, or EPUB archive is damaged.
		return _("This file appears to be damaged or is not a valid document archive.")
	if code == "pdf_encrypted":
		# Translators: Error shown when opening a password-protected or encrypted PDF file.
		return _("This PDF file is password-protected or encrypted and cannot be read.")
	if code == "pdf_scanned":
		# Translators: Error shown when a PDF has only scanned images and no selectable text.
		return _("This PDF appears to contain only scanned images with no selectable text.")
	# Translators: Generic error shown when a document could not be opened.
	return _("Could not open the document: {error}").format(error=str(exc))


def _build_open_wildcard() -> str:
	all_exts = ";".join(f"*{ext}" for ext in documentLoader.SUPPORTED_EXTENSIONS)
	parts = [
		# Translators: File dialog filter matching every supported document type.
		f"{_('All supported documents')} ({all_exts})|{all_exts}",
		# Translators: File dialog filter for PDF documents.
		f"{_('PDF documents')} (*.pdf)|*.pdf",
		# Translators: File dialog filter for Word DOCX documents.
		f"{_('Word documents')} (*.docx)|*.docx",
		# Translators: File dialog filter for EPUB e-books.
		f"{_('EPUB e-books')} (*.epub)|*.epub",
		# Translators: File dialog filter for plain text and Markdown files.
		f"{_('Text and Markdown files')} (*.txt;*.md;*.markdown;*.log)|*.txt;*.md;*.markdown;*.log",
		# Translators: File dialog filter for OpenDocument ODT and RTF files.
		f"{_('ODT and RTF documents')} (*.odt;*.rtf)|*.odt;*.rtf",
		# Translators: File dialog filter for HTML web pages.
		f"{_('HTML files')} (*.html;*.htm;*.xhtml)|*.html;*.htm;*.xhtml",
	]
	return "|".join(parts)


def show_document_reader(parent: Optional[wx.Window] = None, initial_path: Optional[str] = None) -> None:
	"""Open (or focus) the singleton Net Ses TTS Document Reader & Audio Converter dialog."""
	global _active_dialog
	if liveDictionary.is_secure_desktop():
		return
	if _active_dialog is not None:
		try:
			_active_dialog.Raise()
			_active_dialog.SetFocus()
			if initial_path and not _active_dialog.is_exporting:
				_active_dialog.open_file(initial_path)
			return
		except Exception:
			_active_dialog = None

	if parent is None:
		parent = gui.mainFrame

	gui.mainFrame.prePopup()
	try:
		dlg = DocumentReaderDialog(parent, initial_path=initial_path)
		_active_dialog = dlg
		dlg.Show()
		dlg.Raise()
	finally:
		gui.mainFrame.postPopup()


class _ExportOptionsDialog(wx.Dialog):
	"""Accessible modal dialog for choosing WAV/MP3 format, bitrate, and paragraph pause."""

	def __init__(
		self,
		parent: wx.Window,
		mp3_available: bool,
		default_fmt: str = "mp3",
		default_bitrate: int = 64,
		default_pause_ms: int = 350,
		auto_save: bool = False,
	) -> None:
		# Translators: Title of the audio export options dialog.
		super().__init__(parent, title=_("Export Audio Options"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
		self._mp3_available = bool(mp3_available)
		self.selected_format = "mp3" if (mp3_available and default_fmt == "mp3") else "wav"
		self.selected_bitrate = default_bitrate if default_bitrate in audioExport.SUPPORTED_MP3_BITRATES else 64
		self.selected_pause_ms = max(0, min(2000, int(default_pause_ms)))
		self.auto_save_by_filename = bool(auto_save)

		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)

		fmt_choices = [
			# Translators: Output audio format choice for MP3.
			_("MP3 (compressed audio)"),
			# Translators: Output audio format choice for uncompressed WAV.
			_("WAV (uncompressed 16 kHz)"),
		]
		# Translators: Label for the output audio format dropdown.
		self._fmt_choice = helper.addLabeledControl(_("&Format:"), wx.Choice, choices=fmt_choices)
		self._fmt_choice.SetSelection(0 if self.selected_format == "mp3" else 1)
		self._fmt_choice.Bind(wx.EVT_CHOICE, self._on_format_changed)

		br_choices = [
			# Translators: MP3 bitrate option at 64 kbps.
			_("64 kbps (speech, smaller file)"),
			# Translators: MP3 bitrate option at 96 kbps.
			_("96 kbps (balanced)"),
			# Translators: MP3 bitrate option at 128 kbps.
			_("128 kbps (higher quality)"),
		]
		# Translators: Label for the MP3 bitrate dropdown.
		self._bitrate_choice = helper.addLabeledControl(_("&Bitrate:"), wx.Choice, choices=br_choices)
		try:
			br_idx = audioExport.SUPPORTED_MP3_BITRATES.index(self.selected_bitrate)
		except ValueError:
			br_idx = 0
		self._bitrate_choice.SetSelection(br_idx)

		# Translators: Label for the pause duration (in milliseconds) inserted between paragraphs when exporting.
		self._pause_spin = helper.addLabeledControl(
			_("Pause between &paragraphs (ms):"),
			wx.SpinCtrl,
			min=0,
			max=2000,
			initial=self.selected_pause_ms,
		)

		self._auto_save_cb = helper.addItem(
			wx.CheckBox(self, label=_("Automatically &save exported audio next to source file")),
			flag=wx.TOP,
			border=6,
		)
		self._auto_save_cb.SetValue(self.auto_save_by_filename)

		if not self._mp3_available:
			note = wx.StaticText(
				self,
				label=_(
					# Translators: Notice shown on Windows editions without the built-in MP3 encoder.
					"Windows MP3 encoder is not available on this system (for example, Windows N "
					"without Media Feature Pack). You can still export as WAV."
				),
			)
			note.Wrap(420)
			helper.addItem(note, flag=wx.TOP, border=6)

		btn_sizer = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
		if btn_sizer is not None:
			helper.addItem(btn_sizer, flag=wx.EXPAND | wx.TOP, border=10)

		main_sizer = wx.BoxSizer(wx.VERTICAL)
		main_sizer.Add(helper.sizer, proportion=1, flag=wx.ALL | wx.EXPAND, border=12)
		self.SetSizerAndFit(main_sizer)
		self.SetMinSize((440, 230))
		self.CentreOnParent()

		self._update_bitrate_enabled()
		self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
		self._fmt_choice.SetFocus()

	def _update_bitrate_enabled(self) -> None:
		is_mp3 = self._fmt_choice.GetSelection() == 0
		enable = is_mp3 and self._mp3_available
		if not enable and wx.Window.FindFocus() is self._bitrate_choice:
			self._fmt_choice.SetFocus()
		self._bitrate_choice.Enable(enable)

	def _on_format_changed(self, evt: wx.CommandEvent) -> None:
		self._update_bitrate_enabled()

	def _on_ok(self, evt: wx.CommandEvent) -> None:
		is_mp3 = self._fmt_choice.GetSelection() == 0
		if is_mp3 and not self._mp3_available:
			gui.messageBox(
				# Translators: Error shown when user picks MP3 on a system lacking Windows MP3 encoder.
				_("Windows MP3 encoder is not available on this system. Please choose WAV instead."),
				_("Net Ses TTS"),
				wx.OK | wx.ICON_WARNING,
				parent=self,
			)
			self._fmt_choice.SetSelection(1)
			self._update_bitrate_enabled()
			self._fmt_choice.SetFocus()
			return
		self.selected_format = "mp3" if is_mp3 else "wav"
		br_idx = self._bitrate_choice.GetSelection()
		if 0 <= br_idx < len(audioExport.SUPPORTED_MP3_BITRATES):
			self.selected_bitrate = audioExport.SUPPORTED_MP3_BITRATES[br_idx]
		else:
			self.selected_bitrate = 64
		self.selected_pause_ms = int(self._pause_spin.GetValue())
		self.auto_save_by_filename = bool(self._auto_save_cb.GetValue())
		evt.Skip()


class DocumentReaderDialog(wx.Dialog):
	"""Accessible window for reading multi-format documents and exporting them to WAV or MP3."""

	def __init__(self, parent: Optional[wx.Window], initial_path: Optional[str] = None) -> None:
		# Translators: Title of the Net Ses TTS Document Reader & Audio Converter dialog.
		self._base_title = _("Net Ses TTS Document Reader")
		super().__init__(
			parent,
			title=self._base_title,
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER | wx.MAXIMIZE_BOX,
			size=(820, 620),
		)

		self._installed_voices: Dict[str, Dict[str, str]] = voiceCatalog.get_installed_voices()
		self._voice_ids: List[str] = list(self._installed_voices.keys())
		init_vid, init_rate, init_boost, init_pitch, init_vol, init_vol_boost = _get_initial_speech_settings(self._voice_ids)

		self._speech_rate = init_rate
		self._speech_rate_boost = init_boost
		self._speech_pitch = init_pitch
		self._speech_volume = init_vol
		self._speech_volume_boost = init_vol_boost

		self._last_export_fmt = "mp3"
		self._last_export_bitrate = 64
		self._last_export_pause_ms = 350

		self._source_path = ""
		self._doc_title = ""
		self._paragraphs: List[str] = []
		self._para_starts: List[int] = []
		self._chapters: List[Tuple[str, int]] = []
		self._current_index = 0
		self._large_doc_mode = False
		self._text_dirty = False
		self._ignore_text_events = False
		self._loading_file = False

		# Playback state
		self._playing = False
		self._paused = False
		self._play_gen = 0
		self._play_cancel = threading.Event()
		self._play_pause = threading.Event()
		self._player_lock = threading.Lock()
		self._active_player = None

		# Export state
		self._exporting = False
		self._export_cancel = threading.Event()
		self._last_progress_ui_ts = 0.0

		self._build_ui(init_vid, init_rate, init_boost, init_pitch, init_vol_boost)
		self._bind_events()
		self._update_controls()

		if not self._voice_ids:
			self._set_status(
				# Translators: Status hint shown in Document Reader when no Net Ses TTS voices are installed yet.
				_("No voices are installed yet. Open Voice Manager from Tools -> Net Ses TTS to download a voice.")
			)
		else:
			# Translators: Idle status text in the Document Reader dialog.
			self._set_status(_("Ready. Open a document or paste text to read or export."))

		self.SetMinSize((720, 520))
		self.CentreOnParent()
		self._open_btn.SetFocus()

		if initial_path:
			wx.CallAfter(self.open_file, initial_path)

	@property
	def is_exporting(self) -> bool:
		return self._exporting

	def _is_alive(self) -> bool:
		try:
			return bool(self) and not self.IsBeingDeleted()
		except RuntimeError:
			return False

	def _build_ui(
		self,
		init_vid: str,
		init_rate: int,
		init_boost: bool,
		init_pitch: int,
		init_vol_boost: bool = False,
	) -> None:
		root = wx.BoxSizer(wx.VERTICAL)

		# Row 1: File & chapter controls
		file_row = wx.WrapSizer(wx.HORIZONTAL)
		# Translators: Button to open a document file in the Document Reader.
		self._open_btn = wx.Button(self, label=_("&Open File..."))
		file_row.Add(self._open_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to paste text from the clipboard into the Document Reader.
		self._paste_btn = wx.Button(self, label=_("Paste from Clip&board"))
		file_row.Add(self._paste_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to clear the current text from the Document Reader.
		self._clear_btn = wx.Button(self, label=_("C&lear"))
		file_row.Add(self._clear_btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 12)

		# Translators: Label for the chapter/page jump dropdown in the Document Reader.
		chapter_lbl = wx.StaticText(self, label=_("&Jump to chapter:"))
		file_row.Add(chapter_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 6)
		self._chapter_choice = wx.Choice(self, choices=[], size=(220, -1))
		file_row.Add(self._chapter_choice, 0, wx.ALIGN_CENTER_VERTICAL | wx.BOTTOM, 6)
		root.Add(file_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)

		# Row 2: Voice and speech parameters
		speech_row = wx.WrapSizer(wx.HORIZONTAL)
		# Translators: Label for selecting which voice reads or exports the document.
		voice_lbl = wx.StaticText(self, label=_("&Voice:"))
		speech_row.Add(voice_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 6)
		voice_names = [self._installed_voices[v]["name"] for v in self._voice_ids]
		self._voice_choice = wx.Choice(self, choices=voice_names, size=(190, -1))
		if init_vid in self._voice_ids:
			self._voice_choice.SetSelection(self._voice_ids.index(init_vid))
		elif self._voice_ids:
			self._voice_choice.SetSelection(0)
		speech_row.Add(self._voice_choice, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 12)

		# Translators: Label for the speech rate spin control (0-100).
		rate_lbl = wx.StaticText(self, label=_("&Rate:"))
		speech_row.Add(rate_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 4)
		self._rate_spin = wx.SpinCtrl(self, min=0, max=100, initial=init_rate, size=(68, -1))
		speech_row.Add(self._rate_spin, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 10)

		# Translators: Checkbox enabling extended maximum speech rate (Rate boost).
		self._rate_boost_cb = wx.CheckBox(self, label=_("Rate boos&t"))
		self._rate_boost_cb.SetValue(init_boost)
		speech_row.Add(self._rate_boost_cb, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 12)

		# Translators: Label for the speech pitch spin control (0-100).
		pitch_lbl = wx.StaticText(self, label=_("&Pitch:"))
		speech_row.Add(pitch_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 4)
		self._pitch_spin = wx.SpinCtrl(self, min=0, max=100, initial=init_pitch, size=(68, -1))
		speech_row.Add(self._pitch_spin, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT | wx.BOTTOM, 12)

		# Translators: Checkbox enabling optional soft-limited volume boost in the Document Reader.
		self._volume_boost_cb = wx.CheckBox(self, label=_("Volu&me boost"))
		self._volume_boost_cb.SetValue(init_vol_boost)
		speech_row.Add(self._volume_boost_cb, 0, wx.ALIGN_CENTER_VERTICAL | wx.BOTTOM, 6)
		root.Add(speech_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)

		# Row 3: Multiline document text area
		# Translators: Label for the main multiline document text area.
		text_lbl = wx.StaticText(self, label=_("Te&xt:"))
		root.Add(text_lbl, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
		self._text_ctrl = wx.TextCtrl(
			self,
			style=wx.TE_MULTILINE | wx.TE_RICH2 | wx.TE_WORDWRAP,
		)
		root.Add(self._text_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 6)

		# Row 4: Playback, export, and close buttons
		action_row = wx.WrapSizer(wx.HORIZONTAL)
		# Translators: Button to start reading the document aloud.
		self._play_btn = wx.Button(self, label=_("Rea&d"))
		action_row.Add(self._play_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to stop reading the document aloud.
		self._stop_btn = wx.Button(self, label=_("&Stop"))
		action_row.Add(self._stop_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to jump to the previous paragraph.
		self._prev_btn = wx.Button(self, label=_("Prev&ious"))
		action_row.Add(self._prev_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to jump to the next paragraph.
		self._next_btn = wx.Button(self, label=_("&Next"))
		action_row.Add(self._next_btn, 0, wx.RIGHT | wx.BOTTOM, 12)

		# Translators: Button to export the loaded text or document as a WAV or MP3 audio file.
		self._export_btn = wx.Button(self, label=_("&Export (WAV/MP3)..."))
		action_row.Add(self._export_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to cancel an ongoing audio export.
		self._cancel_export_btn = wx.Button(self, label=_("C&ancel Export"))
		action_row.Add(self._cancel_export_btn, 0, wx.RIGHT | wx.BOTTOM, 12)

		# Translators: Button to close the Document Reader dialog.
		self._close_btn = wx.Button(self, id=wx.ID_CLOSE, label=_("&Close"))
		action_row.Add(self._close_btn, 0, wx.BOTTOM, 6)
		root.Add(action_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)

		# Row 5: Progress gauge and status line
		self._gauge = wx.Gauge(self, range=1000, style=wx.GA_HORIZONTAL)
		self._gauge.SetValue(0)
		root.Add(self._gauge, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 6)

		self._status_text = wx.StaticText(self, label="")
		root.Add(self._status_text, 0, wx.EXPAND | wx.ALL, 10)

		self.SetSizer(root)

	def _bind_events(self) -> None:
		self._open_btn.Bind(wx.EVT_BUTTON, self._on_open_clicked)
		self._paste_btn.Bind(wx.EVT_BUTTON, self._on_paste_clicked)
		self._clear_btn.Bind(wx.EVT_BUTTON, self._on_clear_clicked)
		self._chapter_choice.Bind(wx.EVT_CHOICE, self._on_chapter_selected)

		self._rate_spin.Bind(wx.EVT_SPINCTRL, self._on_speech_param_changed)
		self._rate_spin.Bind(wx.EVT_TEXT, self._on_speech_param_changed)
		self._rate_boost_cb.Bind(wx.EVT_CHECKBOX, self._on_speech_param_changed)
		self._pitch_spin.Bind(wx.EVT_SPINCTRL, self._on_speech_param_changed)
		self._pitch_spin.Bind(wx.EVT_TEXT, self._on_speech_param_changed)
		self._volume_boost_cb.Bind(wx.EVT_CHECKBOX, self._on_speech_param_changed)

		self._text_ctrl.Bind(wx.EVT_TEXT, self._on_text_changed)

		self._play_btn.Bind(wx.EVT_BUTTON, self._on_play_pause)
		self._stop_btn.Bind(wx.EVT_BUTTON, self._on_stop_clicked)
		self._prev_btn.Bind(wx.EVT_BUTTON, self._on_prev_paragraph)
		self._next_btn.Bind(wx.EVT_BUTTON, self._on_next_paragraph)
		self._export_btn.Bind(wx.EVT_BUTTON, self._on_export_clicked)
		self._cancel_export_btn.Bind(wx.EVT_BUTTON, self._on_cancel_export)
		self._close_btn.Bind(wx.EVT_BUTTON, self._on_close_button)

		self.Bind(wx.EVT_CLOSE, self._on_close)
		self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)

		accel_open = wx.NewIdRef()
		accel_export = wx.NewIdRef()
		accel_play = wx.NewIdRef()
		accel_esc = wx.NewIdRef()
		# Keep WindowIDRef objects alive for the dialog lifetime so wx does not recycle their IDs.
		self._accel_ids = (accel_open, accel_export, accel_play, accel_esc)
		self.Bind(wx.EVT_MENU, self._on_open_clicked, id=int(accel_open))
		self.Bind(wx.EVT_MENU, self._on_export_clicked, id=int(accel_export))
		self.Bind(wx.EVT_MENU, self._on_play_pause, id=int(accel_play))
		self.Bind(wx.EVT_MENU, self._on_close_button, id=int(accel_esc))
		self.SetAcceleratorTable(
			wx.AcceleratorTable(
				[
					(wx.ACCEL_CTRL, ord("O"), int(accel_open)),
					(wx.ACCEL_CTRL, ord("E"), int(accel_export)),
					(wx.ACCEL_CTRL, wx.WXK_SPACE, int(accel_play)),
					(wx.ACCEL_NORMAL, wx.WXK_ESCAPE, int(accel_esc)),
				]
			)
		)

	def _safe_enable(self, ctrl: wx.Window, enable: bool, fallback: Optional[wx.Window] = None) -> None:
		if not enable and wx.Window.FindFocus() is ctrl:
			target = fallback if (fallback is not None and fallback.IsEnabled()) else self._close_btn
			if target is not None and target is not ctrl:
				try:
					target.SetFocus()
				except Exception:
					pass
		ctrl.Enable(enable)

	def _set_status(self, text: str) -> None:
		if self._is_alive():
			self._status_text.SetLabel(text)

	def _announce_later(self, msg: str, delay_ms: int = 120) -> None:
		def _say() -> None:
			if self._is_alive():
				ui.message(msg)

		wx.CallLater(delay_ms, _say)

	def _selected_voice_id(self) -> str:
		sel = self._voice_choice.GetSelection()
		if 0 <= sel < len(self._voice_ids):
			return self._voice_ids[sel]
		return ""

	def _has_text(self) -> bool:
		if self._paragraphs:
			return True
		if not self._large_doc_mode:
			return bool(self._text_ctrl.GetValue().strip())
		return False

	def _update_controls(self) -> None:
		if not self._is_alive():
			return
		busy = self._exporting or self._loading_file
		has_text = self._has_text()
		has_voices = bool(self._voice_ids)
		has_chapters = len(self._chapters) > 1

		fallback = self._cancel_export_btn if self._exporting else self._close_btn
		self._safe_enable(self._cancel_export_btn, self._exporting, fallback=self._close_btn)
		self._safe_enable(self._open_btn, not busy, fallback=fallback)
		self._safe_enable(self._paste_btn, not busy, fallback=fallback)
		self._safe_enable(self._clear_btn, not busy and has_text, fallback=self._open_btn if not busy else fallback)
		self._safe_enable(self._chapter_choice, not busy and has_chapters, fallback=self._open_btn if not busy else fallback)
		self._safe_enable(self._voice_choice, not busy and has_voices and not self._playing, fallback=fallback)
		self._safe_enable(self._rate_spin, not busy, fallback=fallback)
		self._safe_enable(self._rate_boost_cb, not busy, fallback=fallback)
		self._safe_enable(self._pitch_spin, not busy, fallback=fallback)
		self._safe_enable(self._volume_boost_cb, not busy, fallback=fallback)

		if self._playing and not self._paused:
			# Translators: Button label to pause active document playback.
			self._play_btn.SetLabel(_("Pa&use"))
		elif self._playing and self._paused:
			# Translators: Button label to resume paused document playback.
			self._play_btn.SetLabel(_("Res&ume"))
		else:
			self._play_btn.SetLabel(_("Rea&d"))

		self._safe_enable(self._play_btn, not busy and has_text, fallback=fallback)
		self._safe_enable(self._stop_btn, not busy and self._playing, fallback=self._play_btn if not busy else fallback)
		can_nav = not busy and len(self._paragraphs) > 1
		self._safe_enable(self._prev_btn, can_nav, fallback=self._play_btn if not busy else fallback)
		self._safe_enable(self._next_btn, can_nav, fallback=self._play_btn if not busy else fallback)
		self._safe_enable(self._export_btn, not busy and has_text, fallback=fallback)
		self._text_ctrl.SetEditable(not busy and not self._large_doc_mode)

	def _on_speech_param_changed(self, evt: wx.CommandEvent) -> None:
		try:
			self._speech_rate = max(0, min(100, int(self._rate_spin.GetValue())))
		except Exception:
			pass
		try:
			self._speech_pitch = max(0, min(100, int(self._pitch_spin.GetValue())))
		except Exception:
			pass
		self._speech_rate_boost = bool(self._rate_boost_cb.GetValue())
		self._speech_volume_boost = bool(self._volume_boost_cb.GetValue())

	def _on_text_changed(self, evt: wx.CommandEvent) -> None:
		if self._ignore_text_events or self._large_doc_mode:
			return
		self._text_dirty = True
		self._update_controls()

	def _refresh_chapters_choice(self) -> None:
		self._chapter_choice.Clear()
		if len(self._chapters) > 1:
			for label, _idx in self._chapters:
				self._chapter_choice.Append(label)
			self._chapter_choice.SetSelection(0)

	def _set_editor_value(self, text: str) -> None:
		self._ignore_text_events = True
		try:
			self._text_ctrl.SetValue(text)
		finally:
			self._ignore_text_events = False

	def _show_large_doc_preview(self, idx: int) -> None:
		if not self._paragraphs:
			self._set_editor_value("")
			return
		safe_idx = max(0, min(len(self._paragraphs) - 1, idx))
		# Translators: Header shown in the read-only text box when a very large document (>500,000 chars) is loaded.
		header = _("Large document preview — Paragraph {cur} of {total} (full text is read and exported):").format(
			cur=safe_idx + 1, total=len(self._paragraphs)
		)
		self._set_editor_value(f"{header}\n\n{self._paragraphs[safe_idx]}")
		self._text_ctrl.SetInsertionPoint(0)

	def _move_cursor_to_paragraph(self, idx: int) -> None:
		if not self._paragraphs:
			return
		safe_idx = max(0, min(len(self._paragraphs) - 1, idx))
		if self._large_doc_mode:
			self._show_large_doc_preview(safe_idx)
			return
		if 0 <= safe_idx < len(self._para_starts):
			try:
				self._text_ctrl.SetInsertionPoint(self._para_starts[safe_idx])
				self._text_ctrl.ShowPosition(self._para_starts[safe_idx])
			except Exception:
				pass

	def _cursor_paragraph_index(self, force_split: bool = False) -> int:
		if not self._paragraphs:
			return 0
		if self._large_doc_mode:
			return max(0, min(len(self._paragraphs) - 1, self._current_index))
		try:
			pos = self._text_ctrl.GetInsertionPoint()
			if pos <= 0:
				return 0
			before = self._text_ctrl.GetRange(0, pos).replace("\r\n", "\n")
			if not self._text_dirty and not force_split:
				return max(0, min(len(self._paragraphs) - 1, before.count("\n\n")))
			parts = documentLoader.split_paragraphs(before)
			return max(0, min(len(self._paragraphs) - 1, max(0, len(parts) - 1)))
		except Exception:
			return max(0, min(len(self._paragraphs) - 1, self._current_index))

	def _sync_paragraphs_from_editor(self) -> bool:
		if self._large_doc_mode:
			return bool(self._paragraphs)
		if not self._text_dirty and self._paragraphs:
			return True
		raw = self._text_ctrl.GetValue()
		paras = documentLoader.split_paragraphs(raw)
		self._paragraphs = paras
		self._para_starts = []
		self._chapters = []
		self._refresh_chapters_choice()
		self._text_dirty = False
		if not paras:
			self._current_index = 0
			return False
		# Rebuild exact offsets matching "\n\n".join without disturbing caret if user typed
		offset = 0
		for p in paras:
			self._para_starts.append(offset)
			offset += len(p) + 2
		self._current_index = max(0, min(len(paras) - 1, self._current_index))
		return True

	def _apply_document(self, doc: documentLoader.DocumentData, start_index: int = 0) -> None:
		self._source_path = doc.source_path
		self._doc_title = doc.title or os.path.splitext(os.path.basename(doc.source_path))[0]
		self._paragraphs = list(doc.paragraphs)
		self._chapters = list(doc.chapters)
		self._current_index = max(0, min(max(0, len(self._paragraphs) - 1), start_index))
		self._text_dirty = False

		total_chars = sum(len(p) for p in self._paragraphs) + max(0, len(self._paragraphs) - 1) * 2
		if total_chars > _MAX_INLINE_CHARS:
			self._large_doc_mode = True
			self._para_starts = []
			self._show_large_doc_preview(self._current_index)
		else:
			self._large_doc_mode = False
			starts: List[int] = []
			offset = 0
			for p in self._paragraphs:
				starts.append(offset)
				offset += len(p) + 2
			self._para_starts = starts
			self._set_editor_value("\n\n".join(self._paragraphs))
			self._move_cursor_to_paragraph(self._current_index)

		self._refresh_chapters_choice()
		self._sync_chapter_selection(self._current_index)
		if self._doc_title:
			self.SetTitle(f"{self._doc_title} - {self._base_title}")
		else:
			self.SetTitle(self._base_title)
		self._gauge.SetValue(0)
		# Translators: Status message shown after loading a document.
		status = _("Loaded: {title} ({count} paragraphs). Paragraph {cur} of {count}.").format(
			title=self._doc_title or _("Untitled"),
			count=len(self._paragraphs),
			cur=self._current_index + 1,
		)
		self._set_status(status)
		self._update_controls()
		self._announce_later(status)

	def _sync_chapter_selection(self, para_idx: int) -> None:
		if len(self._chapters) <= 1:
			return
		chosen = 0
		for i, (_lbl, ch_idx) in enumerate(self._chapters):
			if ch_idx <= para_idx:
				chosen = i
			else:
				break
		if self._chapter_choice.GetSelection() != chosen:
			self._chapter_choice.SetSelection(chosen)

	def _save_current_bookmark(self) -> None:
		if not self._source_path or not self._paragraphs:
			return
		try:
			if 0 < self._current_index < len(self._paragraphs) - 1:
				documentLoader.save_bookmark(self._source_path, self._current_index, self._doc_title)
			elif self._current_index == 0:
				documentLoader.clear_bookmark(self._source_path)
		except Exception:
			log.debugWarning("Net Ses TTS: Could not save reader bookmark", exc_info=True)

	def _on_open_clicked(self, evt: wx.CommandEvent) -> None:
		if self._exporting or self._loading_file:
			return
		default_dir = os.path.dirname(self._source_path) if self._source_path else ""
		with wx.FileDialog(
			self,
			# Translators: File dialog title for opening a document.
			message=_("Open Document"),
			defaultDir=default_dir,
			wildcard=_build_open_wildcard(),
			style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
		) as fdlg:
			if fdlg.ShowModal() != wx.ID_OK:
				return
			path = fdlg.GetPath()
		self.open_file(path)

	def open_file(self, path: str) -> None:
		if not path or self._exporting or self._loading_file:
			return
		self._stop_playback(save_bookmark=True)
		self._loading_file = True
		self._update_controls()
		# Translators: Status message shown while parsing a document file.
		busy_msg = _("Opening document: {name}...").format(name=os.path.basename(path))
		self._set_status(busy_msg)
		# Translators: Label prefix used for PDF page entries in the chapter dropdown.
		page_label = _("Page")
		# Translators: Label prefix used for unnamed EPUB chapters in the chapter dropdown.
		chapter_label = _("Chapter")
		self._announce_later(busy_msg)

		def _worker() -> None:
			try:
				doc = documentLoader.load_document(path, page_label=page_label, chapter_label=chapter_label)
				saved_bm = documentLoader.get_bookmark(path)
				err: Optional[Exception] = None
			except Exception as exc:
				doc = None
				saved_bm = None
				err = exc
			wx.CallAfter(self._finish_open_file, doc, saved_bm, err)

		threading.Thread(target=_worker, name="NetSesTTSDocLoad", daemon=True).start()

	def _finish_open_file(
		self,
		doc: Optional[documentLoader.DocumentData],
		saved_bm: Optional[int],
		err: Optional[Exception],
	) -> None:
		if not self._is_alive():
			return
		self._loading_file = False
		if err is not None or doc is None:
			self._update_controls()
			if isinstance(err, documentLoader.DocumentLoadError):
				msg = _format_load_error(err)
			else:
				msg = _("Could not open the document: {error}").format(error=str(err or ""))
			self._set_status(msg)
			gui.messageBox(msg, _("Net Ses TTS"), wx.OK | wx.ICON_ERROR, parent=self)
			self._open_btn.SetFocus()
			return

		start_idx = 0
		if saved_bm is not None and 0 < saved_bm < len(doc.paragraphs):
			res = gui.messageBox(
				# Translators: Prompt asking whether to resume a previously opened document from its saved paragraph.
				_("Resume reading from paragraph {cur} of {total}?").format(
					cur=saved_bm + 1, total=len(doc.paragraphs)
				),
				_("Net Ses TTS"),
				wx.YES_NO | wx.ICON_QUESTION,
				parent=self,
			)
			if res == wx.YES:
				start_idx = saved_bm
			else:
				try:
					documentLoader.clear_bookmark(doc.source_path)
				except Exception:
					pass

		self._apply_document(doc, start_index=start_idx)
		self._play_btn.SetFocus()

	def _on_paste_clicked(self, evt: wx.CommandEvent) -> None:
		if self._exporting or self._loading_file:
			return
		text = ""
		if wx.TheClipboard.Open():
			try:
				data = wx.TextDataObject()
				if wx.TheClipboard.GetData(data):
					text = data.GetText() or ""
			finally:
				wx.TheClipboard.Close()
		if not text.strip():
			# Translators: Warning when pasting from an empty or non-text clipboard.
			msg = _("The clipboard does not contain any text.")
			self._set_status(msg)
			gui.messageBox(msg, _("Net Ses TTS"), wx.OK | wx.ICON_INFORMATION, parent=self)
			return
		self._stop_playback(save_bookmark=True)
		try:
			# Translators: Default title for text pasted from the clipboard.
			doc = documentLoader.load_text(text, title=_("Clipboard"))
		except documentLoader.DocumentLoadError as exc:
			gui.messageBox(_format_load_error(exc), _("Net Ses TTS"), wx.OK | wx.ICON_INFORMATION, parent=self)
			return
		self._apply_document(doc, start_index=0)
		self._play_btn.SetFocus()

	def _on_clear_clicked(self, evt: wx.CommandEvent) -> None:
		if self._exporting or self._loading_file:
			return
		self._stop_playback(save_bookmark=True)
		self._source_path = ""
		self._doc_title = ""
		self._paragraphs = []
		self._para_starts = []
		self._chapters = []
		self._current_index = 0
		self._large_doc_mode = False
		self._text_dirty = False
		self._set_editor_value("")
		self._refresh_chapters_choice()
		self.SetTitle(self._base_title)
		self._gauge.SetValue(0)
		# Translators: Status message after clearing the Document Reader text area.
		msg = _("Text cleared.")
		self._set_status(msg)
		self._update_controls()
		self._text_ctrl.SetFocus()
		self._announce_later(msg)

	def _on_chapter_selected(self, evt: wx.CommandEvent) -> None:
		sel = self._chapter_choice.GetSelection()
		if not (0 <= sel < len(self._chapters)) or self._exporting or self._loading_file:
			return
		label, target_idx = self._chapters[sel]
		was_playing = self._playing and not self._paused
		self._stop_playback(save_bookmark=False)
		self._current_index = max(0, min(len(self._paragraphs) - 1, target_idx))
		self._move_cursor_to_paragraph(self._current_index)
		# Translators: Status message after jumping to a chapter or page.
		status = _("{chapter} — Paragraph {cur} of {total}.").format(
			chapter=label, cur=self._current_index + 1, total=len(self._paragraphs)
		)
		self._set_status(status)
		if was_playing:
			self._start_playback(self._current_index)
		else:
			self._announce_later(status)

	def _ensure_voice_ready(self) -> Optional[str]:
		vid = self._selected_voice_id()
		if vid and vid in self._installed_voices:
			return vid
		# Refresh in case user just installed a voice while dialog was open
		self._installed_voices = voiceCatalog.get_installed_voices()
		self._voice_ids = list(self._installed_voices.keys())
		self._voice_choice.Clear()
		for v in self._voice_ids:
			self._voice_choice.Append(self._installed_voices[v]["name"])
		if self._voice_ids:
			self._voice_choice.SetSelection(0)
			self._update_controls()
			return self._voice_ids[0]
		res = gui.messageBox(
			# Translators: Prompt when trying to read or export with no Net Ses TTS voices installed.
			_("No Net Ses TTS voices are installed yet. Would you like to open the Voice Manager now?"),
			_("Net Ses TTS"),
			wx.YES_NO | wx.ICON_INFORMATION,
			parent=self,
		)
		if res == wx.YES:
			from .voiceManagerDialog import show_voice_manager

			show_voice_manager(self)
		return None

	def _on_play_pause(self, evt: wx.CommandEvent) -> None:
		if self._exporting or self._loading_file:
			return
		if self._playing:
			if self._paused:
				self._paused = False
				self._play_pause.clear()
				with self._player_lock:
					if self._active_player is not None:
						try:
							self._active_player.pause(False)
						except Exception:
							pass
				self._update_controls()
				_cancel_nvda_speech()
			else:
				self._paused = True
				self._play_pause.set()
				with self._player_lock:
					if self._active_player is not None:
						try:
							self._active_player.pause(True)
						except Exception:
							pass
				self._save_current_bookmark()
				self._move_cursor_to_paragraph(self._current_index)
				self._update_controls()
				# Translators: Status message when document playback is paused.
				msg = _("Paused at paragraph {cur} of {total}.").format(
					cur=self._current_index + 1, total=max(1, len(self._paragraphs))
				)
				self._set_status(msg)
				self._announce_later(msg)
			return

		was_dirty = self._text_dirty
		at_end = False
		if not self._large_doc_mode:
			try:
				at_end = self._text_ctrl.GetInsertionPoint() >= self._text_ctrl.GetLastPosition()
			except Exception:
				at_end = False

		if not self._sync_paragraphs_from_editor():
			gui.messageBox(
				# Translators: Warning when clicking Read with no text entered.
				_("Please open a document or enter some text first."),
				_("Net Ses TTS"),
				wx.OK | wx.ICON_INFORMATION,
				parent=self,
			)
			self._text_ctrl.SetFocus()
			return

		if was_dirty and at_end:
			start_idx = 0
		elif not self._large_doc_mode:
			start_idx = self._cursor_paragraph_index(force_split=was_dirty)
		else:
			start_idx = self._current_index
		self._start_playback(start_idx)

	def _start_playback(self, start_index: int) -> None:
		vid = self._ensure_voice_ready()
		if not vid:
			return
		voice_path = self._installed_voices[vid]["path"]
		paragraphs = list(self._paragraphs)
		if not paragraphs:
			return
		safe_start = max(0, min(len(paragraphs) - 1, start_index))

		self._stop_playback(save_bookmark=False)
		self._play_gen += 1
		gen = self._play_gen
		self._play_cancel = threading.Event()
		self._play_pause = threading.Event()
		self._playing = True
		self._paused = False
		self._current_index = safe_start
		self._update_controls()
		_cancel_nvda_speech()

		cancel_ev = self._play_cancel
		pause_ev = self._play_pause
		source_path = self._source_path
		doc_title = self._doc_title

		threading.Thread(
			target=self._playback_worker,
			args=(gen, vid, voice_path, paragraphs, safe_start, cancel_ev, pause_ev, source_path, doc_title),
			name="NetSesTTSDocPlayer",
			daemon=True,
		).start()

	def _playback_worker(
		self,
		gen: int,
		voice_id: str,
		voice_path: str,
		paragraphs: List[str],
		start_idx: int,
		cancel_ev: threading.Event,
		pause_ev: threading.Event,
		source_path: str,
		doc_title: str,
	) -> None:
		com_inited = engine.init_com_for_thread()
		session: Optional[engine.NetOkurVoiceSession] = None
		player = None
		silence = b"\x00" * (int(engine.SAMPLE_RATE * _PLAY_PAUSE_BETWEEN_PARAS_MS / 1000.0) * 2)
		total = len(paragraphs)
		error_msg = ""
		suspended_by_os = [False]
		worker_released_ev = threading.Event()

		def _on_os_suspend() -> None:
			suspended_by_os[0] = True
			cancel_ev.set()
			with self._player_lock:
				active_p = self._active_player
			if active_p is not None:
				try:
					active_p.pause(False)
				except Exception:
					pass
				try:
					active_p.stop()
				except Exception:
					pass
			worker_released_ev.wait(timeout=1.2)

		power_watcher = engine.PowerStateWatcher(on_suspend=_on_os_suspend)

		def _is_cancelled() -> bool:
			return cancel_ev.is_set()

		try:
			session = engine.NetOkurVoiceSession(voice_path)
			player = nvwave.WavePlayer(
				channels=engine.CHANNELS,
				samplesPerSec=engine.SAMPLE_RATE,
				bitsPerSample=engine.BITS_PER_SAMPLE,
				outputDevice=_get_output_device(),
			)
			with self._player_lock:
				if cancel_ev.is_set():
					return
				self._active_player = player
				if pause_ev.is_set():
					player.pause(True)

			para_boost = [False]

			def _on_audio(pcm: bytes) -> None:
				while pause_ev.is_set() and not cancel_ev.is_set():
					time.sleep(0.04)
				if cancel_ev.is_set() or not pcm:
					return
				try:
					if para_boost[0]:
						pcm = engine.apply_volume_boost(pcm)
					player.feed(pcm)
				except Exception:
					cancel_ev.set()

			def _on_bookmark(_bm: int) -> None:
				pass

			for idx in range(start_idx, total):
				while pause_ev.is_set() and not cancel_ev.is_set():
					time.sleep(0.04)
				if cancel_ev.is_set():
					return

				wx.CallAfter(self._on_playback_paragraph, gen, idx, total)
				if source_path and idx > 0 and idx % _BOOKMARK_SAVE_INTERVAL == 0:
					try:
						documentLoader.save_bookmark(source_path, idx, doc_title)
					except Exception:
						pass

				chunks = pronunciation.split_for_engine(paragraphs[idx], voice_id=voice_id)
				if chunks and any(c.strip() for c in chunks):
					rate_step = audioExport.rate_percent_to_step(self._speech_rate, self._speech_rate_boost)
					pitch_step = audioExport.pitch_percent_to_step(self._speech_pitch)
					vol = self._speech_volume
					para_boost[0] = bool(self._speech_volume_boost)
					frags = [
						engine.FragmentSpec(
							action=engine.SPVA_Speak,
							text=chunk,
							pitch_adj=pitch_step,
							volume=vol,
						)
						for chunk in chunks
					]
					session.speak(frags, rate_step, vol, _on_audio, _on_bookmark, _is_cancelled)
					if cancel_ev.is_set():
						return
					if silence and idx + 1 < total:
						_on_audio(silence)

			if not cancel_ev.is_set():
				try:
					player.idle()
				except Exception:
					pass
		except Exception as exc:
			log.error("Net Ses TTS: Document playback failed", exc_info=True)
			error_msg = str(exc)
		finally:
			with self._player_lock:
				if self._active_player is player:
					self._active_player = None
			if player is not None:
				try:
					player.stop()
				except Exception:
					pass
				try:
					player.close()
				except Exception:
					pass
			if session is not None:
				try:
					session.close()
				except Exception:
					pass
			worker_released_ev.set()
			power_watcher.close()
			engine.uninit_com_for_thread(com_inited)

		if suspended_by_os[0]:
			wx.CallAfter(self._on_playback_suspended, gen)
		elif not cancel_ev.is_set():
			wx.CallAfter(self._on_playback_finished, gen, error_msg)

	def _on_playback_suspended(self, gen: int) -> None:
		if not self._is_alive() or gen != self._play_gen or not self._playing:
			return
		self._stop_playback(save_bookmark=True)
		msg = _("Stopped at paragraph {cur} of {total}.").format(
			cur=self._current_index + 1, total=max(1, len(self._paragraphs))
		)
		self._set_status(msg)

	def _on_playback_paragraph(self, gen: int, idx: int, total: int) -> None:
		if not self._is_alive() or gen != self._play_gen or not self._playing:
			return
		self._current_index = idx
		if total > 0:
			self._gauge.SetValue(int(((idx + 1) * 1000) / total))
		# Translators: Status line while reading a document aloud.
		self._set_status(_("Reading paragraph {cur} of {total}...").format(cur=idx + 1, total=total))
		self._sync_chapter_selection(idx)

	def _on_playback_finished(self, gen: int, error_msg: str) -> None:
		if not self._is_alive() or gen != self._play_gen:
			return
		self._playing = False
		self._paused = False
		if error_msg:
			self._save_current_bookmark()
			self._update_controls()
			# Translators: Error shown when document playback stops due to an unexpected error.
			msg = _("Playback failed: {error}").format(error=error_msg)
			self._set_status(msg)
			gui.messageBox(msg, _("Net Ses TTS"), wx.OK | wx.ICON_ERROR, parent=self)
			return
		self._current_index = 0
		if self._source_path:
			try:
				documentLoader.clear_bookmark(self._source_path)
			except Exception:
				pass
		self._move_cursor_to_paragraph(0)
		self._sync_chapter_selection(0)
		self._gauge.SetValue(1000)
		self._update_controls()
		# Translators: Status message when the entire document has been read.
		msg = _("Finished reading.")
		self._set_status(msg)
		self._announce_later(msg)

	def _stop_playback(self, save_bookmark: bool = True) -> None:
		was_playing = self._playing
		self._play_gen += 1
		self._play_cancel.set()
		self._play_pause.clear()
		with self._player_lock:
			player = self._active_player
			if player is not None:
				try:
					player.pause(False)
				except Exception:
					pass
				try:
					player.stop()
				except Exception:
					pass
		self._playing = False
		self._paused = False
		if save_bookmark and was_playing:
			self._save_current_bookmark()
		if self._is_alive() and was_playing:
			self._move_cursor_to_paragraph(self._current_index)
			self._update_controls()

	def _on_stop_clicked(self, evt: wx.CommandEvent) -> None:
		if not self._playing:
			return
		self._stop_playback(save_bookmark=True)
		# Translators: Status message after stopping document playback.
		msg = _("Stopped at paragraph {cur} of {total}.").format(
			cur=self._current_index + 1, total=max(1, len(self._paragraphs))
		)
		self._set_status(msg)
		self._announce_later(msg)

	def _jump_paragraph(self, delta: int) -> None:
		if self._exporting or self._loading_file or len(self._paragraphs) <= 1:
			return
		target = max(0, min(len(self._paragraphs) - 1, self._current_index + delta))
		if target == self._current_index:
			# Translators: Short announcement when trying to move past the first or last paragraph.
			msg = _("End of document.") if delta > 0 else _("Start of document.")
			self._announce_later(msg, delay_ms=60)
			return
		was_playing = self._playing and not self._paused
		self._stop_playback(save_bookmark=False)
		self._current_index = target
		self._move_cursor_to_paragraph(target)
		self._sync_chapter_selection(target)
		# Translators: Status text showing the current paragraph index after navigating.
		status = _("Paragraph {cur} of {total}.").format(cur=target + 1, total=len(self._paragraphs))
		self._set_status(status)
		if was_playing:
			self._start_playback(target)
		else:
			self._announce_later(status, delay_ms=80)

	def _on_prev_paragraph(self, evt: wx.CommandEvent) -> None:
		self._jump_paragraph(-1)

	def _on_next_paragraph(self, evt: wx.CommandEvent) -> None:
		self._jump_paragraph(1)

	def _on_export_clicked(self, evt: wx.CommandEvent) -> None:
		if self._exporting or self._loading_file:
			return
		self._stop_playback(save_bookmark=True)
		if not self._sync_paragraphs_from_editor():
			gui.messageBox(
				# Translators: Warning when clicking Export with no text entered.
				_("Please open a document or enter some text first."),
				_("Net Ses TTS"),
				wx.OK | wx.ICON_INFORMATION,
				parent=self,
			)
			self._text_ctrl.SetFocus()
			return
		vid = self._ensure_voice_ready()
		if not vid:
			return

		mp3_ok = audioExport.is_mp3_available()
		auto_save_initial = liveDictionary.is_auto_save_export_by_filename()
		with _ExportOptionsDialog(
			self,
			mp3_available=mp3_ok,
			default_fmt=self._last_export_fmt,
			default_bitrate=self._last_export_bitrate,
			default_pause_ms=self._last_export_pause_ms,
			auto_save=auto_save_initial,
		) as opts:
			if opts.ShowModal() != wx.ID_OK:
				return
			fmt = opts.selected_format
			bitrate = opts.selected_bitrate
			pause_ms = opts.selected_pause_ms
			auto_save = opts.auto_save_by_filename

		self._last_export_fmt = fmt
		self._last_export_bitrate = bitrate
		self._last_export_pause_ms = pause_ms
		if auto_save != auto_save_initial:
			try:
				liveDictionary.set_auto_save_export_by_filename(auto_save)
			except Exception:
				log.debugWarning("Net Ses TTS: Could not persist auto-save export preference", exc_info=True)

		out_path = ""
		if auto_save:
			candidate = _build_auto_export_path(self._source_path, fmt)
			if candidate:
				if os.path.exists(candidate):
					res = gui.messageBox(
						# Translators: Overwrite confirmation when auto-saving audio beside the source file.
						_("'{name}' already exists in this folder. Overwrite it?").format(
							name=os.path.basename(candidate)
						),
						_("Net Ses TTS"),
						wx.YES_NO | wx.ICON_QUESTION,
						parent=self,
					)
					if res != wx.YES:
						return
				out_path = candidate

		if not out_path:
			default_dir = os.path.dirname(self._source_path) if self._source_path else ""
			default_file = f"{_sanitize_filename(self._doc_title)}.{fmt}"
			if fmt == "mp3":
				# Translators: Save dialog file filter for MP3 audio.
				wildcard = f"{_('MP3 audio')} (*.mp3)|*.mp3"
			else:
				# Translators: Save dialog file filter for WAV audio.
				wildcard = f"{_('WAV audio')} (*.wav)|*.wav"

			with wx.FileDialog(
				self,
				# Translators: Save dialog title when exporting audio.
				message=_("Save Audio File"),
				defaultDir=default_dir,
				defaultFile=default_file,
				wildcard=wildcard,
				style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
			) as fdlg:
				if fdlg.ShowModal() != wx.ID_OK:
					return
				out_path = fdlg.GetPath()

			if not out_path.lower().endswith(f".{fmt}"):
				out_path = f"{out_path}.{fmt}"

		self._exporting = True
		self._export_cancel = threading.Event()
		self._last_progress_ui_ts = 0.0
		self._gauge.SetValue(0)
		self._update_controls()
		self._cancel_export_btn.SetFocus()

		# Translators: Status message when audio export begins.
		start_msg = _("Exporting to {fmt}...").format(fmt=fmt.upper())
		self._set_status(start_msg)
		wx.CallLater(
			120,
			lambda m=start_msg: ui.message(m) if (self._is_alive() and self._exporting) else None,
		)

		paragraphs = list(self._paragraphs)
		rate = self._speech_rate
		rate_boost = self._speech_rate_boost
		pitch = self._speech_pitch
		volume = self._speech_volume
		volume_boost = self._speech_volume_boost
		cancel_ev = self._export_cancel

		def _progress_cb(done: int, total: int, elapsed: float, eta: float) -> None:
			now = time.monotonic()
			if 0 < done < total and (now - self._last_progress_ui_ts) < _PROGRESS_UI_INTERVAL_S:
				return
			self._last_progress_ui_ts = now
			wx.CallAfter(self._on_export_progress, done, total, eta)

		def _worker() -> None:
			try:
				res = audioExport.export_paragraphs_to_audio(
					voice_id=vid,
					paragraphs=paragraphs,
					output_path=out_path,
					fmt=fmt,
					bitrate_kbps=bitrate,
					rate=rate,
					rate_boost=rate_boost,
					pitch=pitch,
					volume=volume,
					volume_boost=volume_boost,
					pause_ms=pause_ms,
					progress_cb=_progress_cb,
					cancel_event=cancel_ev,
				)
				wx.CallAfter(self._on_export_finished, res, None)
			except Exception as exc:
				wx.CallAfter(self._on_export_finished, None, exc)

		threading.Thread(target=_worker, name="NetSesTTSAudioExport", daemon=True).start()

	def _on_export_progress(self, done: int, total: int, eta: float) -> None:
		if not self._is_alive() or not self._exporting:
			return
		pct = int((done * 100) / total) if total > 0 else 0
		self._gauge.SetValue(int((done * 1000) / total) if total > 0 else 0)
		if done > 0 and done < total and eta >= 1.0:
			# Translators: Progress text during audio export including estimated time remaining.
			text = _("Exporting: {pct}% ({done} / {total}) — estimated remaining: {eta}").format(
				pct=pct, done=done, total=total, eta=_format_duration(eta)
			)
		else:
			# Translators: Progress text during audio export.
			text = _("Exporting: {pct}% ({done} / {total})...").format(pct=pct, done=done, total=total)
		self._set_status(text)

	def _on_cancel_export(self, evt: wx.CommandEvent) -> None:
		if not self._exporting:
			return
		self._export_cancel.set()
		self._safe_enable(self._cancel_export_btn, False, fallback=self._close_btn)
		# Translators: Status message while waiting for audio export to cancel.
		msg = _("Cancelling export...")
		self._set_status(msg)
		self._announce_later(msg, delay_ms=80)

	def _on_export_finished(
		self,
		result: Optional[audioExport.ExportResult],
		err: Optional[Exception],
	) -> None:
		if not self._is_alive():
			return
		self._exporting = False
		if err is not None:
			self._gauge.SetValue(0)
			self._update_controls()
			if isinstance(err, audioExport.ExportCancelledError):
				# Translators: Message shown when the user cancels audio export.
				msg = _("Audio export was cancelled.")
				self._set_status(msg)
				gui.messageBox(msg, _("Net Ses TTS"), wx.OK | wx.ICON_INFORMATION, parent=self)
			elif isinstance(err, audioExport.Mp3EncoderUnavailableError):
				# Translators: Error shown when MP3 encoding fails because Windows lacks the MP3 codec.
				msg = _("Windows MP3 encoder is not available on this system. Please export as WAV instead.")
				self._set_status(msg)
				gui.messageBox(msg, _("Net Ses TTS"), wx.OK | wx.ICON_WARNING, parent=self)
			else:
				log.error("Net Ses TTS: Audio export failed", exc_info=err)
				# Translators: Error shown when audio export fails unexpectedly.
				msg = _("Audio export failed: {error}").format(error=str(err))
				self._set_status(msg)
				gui.messageBox(msg, _("Net Ses TTS"), wx.OK | wx.ICON_ERROR, parent=self)
			self._export_btn.SetFocus()
			return

		assert result is not None
		self._gauge.SetValue(1000)
		self._update_controls()
		fname = os.path.basename(result.output_path)
		dur_str = _format_duration(result.duration_seconds)
		size_str = _format_file_size(result.file_size)
		# Translators: Status line after audio export completes successfully.
		done_status = _("Export completed: {name} ({duration}, {size}).").format(
			name=fname, duration=dur_str, size=size_str
		)
		self._set_status(done_status)
		# Translators: Dialog message asking whether to open the folder containing the exported audio file.
		prompt = _(
			"Audio export completed!\n\nFile: {name}\nDuration: {duration}\nSize: {size}\n\n"
			"Would you like to open the output folder?"
		).format(name=fname, duration=dur_str, size=size_str)
		if gui.messageBox(prompt, _("Net Ses TTS"), wx.YES_NO | wx.ICON_INFORMATION, parent=self) == wx.YES:
			try:
				subprocess.Popen(["explorer", f"/select,{result.output_path}"])
			except Exception:
				try:
					os.startfile(os.path.dirname(result.output_path))
				except Exception:
					pass
		self._export_btn.SetFocus()

	def _on_close_button(self, evt: wx.CommandEvent) -> None:
		self.Close()

	def _on_close(self, evt: wx.CloseEvent) -> None:
		if self._exporting and evt.CanVeto():
			res = gui.messageBox(
				# Translators: Confirmation dialog when closing the Document Reader while exporting audio.
				_("An audio export is currently in progress. Cancel it and close?"),
				_("Net Ses TTS"),
				wx.YES_NO | wx.ICON_QUESTION,
				parent=self,
			)
			if res != wx.YES:
				evt.Veto()
				return
			self._export_cancel.set()
		self._stop_playback(save_bookmark=True)
		self._save_current_bookmark()
		self.Destroy()

	def _on_destroy(self, evt: wx.WindowDestroyEvent) -> None:
		global _active_dialog
		if evt.GetEventObject() is self:
			self._export_cancel.set()
			self._play_cancel.set()
			if _active_dialog is self:
				_active_dialog = None
		evt.Skip()
