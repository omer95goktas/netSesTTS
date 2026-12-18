# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Accessible wxPython Voice Manager dialog for downloading, verifying, importing, and deleting voices.

from __future__ import annotations

import os
import threading
from typing import List, Optional

import addonHandler
import gui
import ui
import wx
from gui import guiHelper
from logHandler import log

from synthDrivers._netSesTTS import liveDictionary, voiceCatalog

addonHandler.initTranslation()

_active_dialog: Optional["VoiceManagerDialog"] = None


def show_voice_manager(parent: Optional[wx.Window] = None) -> None:
	global _active_dialog
	if _active_dialog is not None:
		try:
			_active_dialog.Raise()
			_active_dialog.SetFocus()
			return
		except Exception:
			_active_dialog = None

	if parent is None:
		parent = gui.mainFrame

	gui.mainFrame.prePopup()
	try:
		dlg = VoiceManagerDialog(parent)
		_active_dialog = dlg
		dlg.Show()
		dlg.Raise()
	finally:
		gui.mainFrame.postPopup()


class VoiceManagerDialog(wx.Dialog):
	"""Accessible dialog to download, verify, import, and delete Net Ses TTS voices."""

	def __init__(self, parent: wx.Window) -> None:
		# Translators: Title of the Net Ses TTS Voice Manager dialog.
		super().__init__(
			parent,
			title=_("Net Ses TTS Voice Manager"),
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self._entries: List[voiceCatalog.VoiceEntry] = voiceCatalog.get_default_entries()
		self._worker: Optional[threading.Thread] = None
		self._cancel_event: Optional[threading.Event] = None
		self._busy = False
		self._active_voice_id: Optional[str] = None
		self._last_announced_pct = -1

		self._build_ui()
		self._populate_list()
		self._update_buttons()
		self.SetMinSize((680, 440))
		self.SetSize((740, 480))
		self.CentreOnScreen()

		self.Bind(wx.EVT_CLOSE, self._on_close)
		self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

		# Refresh catalog asynchronously on open so sizes/hashes stay current.
		self._start_catalog_refresh(silent=True)

	def _build_ui(self) -> None:
		main_sizer = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)

		# Translators: Introductory instructions in the Net Ses TTS Voice Manager dialog.
		intro = wx.StaticText(
			self,
			label=_(
				"Select a voice below to download or manage it. Voices are stored in your NVDA user configuration folder."
			),
		)
		helper.addItem(intro, flag=wx.EXPAND | wx.BOTTOM, border=6)

		# Translators: Label for the list of available Net Ses TTS voices.
		list_label = wx.StaticText(self, label=_("&Voices:"))
		helper.addItem(list_label)

		self._voice_list = wx.ListCtrl(
			self,
			style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN,
		)
		# Translators: Column header for voice name.
		self._voice_list.InsertColumn(0, _("Voice"), width=180)
		# Translators: Column header for installation status.
		self._voice_list.InsertColumn(1, _("Status"), width=130)
		# Translators: Column header for download size.
		self._voice_list.InsertColumn(2, _("Size"), width=90)
		# Translators: Column header for voice description.
		self._voice_list.InsertColumn(3, _("Description"), width=300)
		self._voice_list.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_selection_changed)
		self._voice_list.Bind(wx.EVT_LIST_ITEM_DESELECTED, self._on_selection_changed)
		self._voice_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_item_activated)
		helper.addItem(self._voice_list, proportion=1, flag=wx.EXPAND)

		# Progress and status area
		# Translators: Initial status label in the Voice Manager.
		self._status_text = wx.StaticText(self, label=_("Ready."))
		helper.addItem(self._status_text, flag=wx.EXPAND | wx.TOP, border=6)

		self._gauge = wx.Gauge(self, range=100, style=wx.GA_HORIZONTAL)
		self._gauge.SetValue(0)
		helper.addItem(self._gauge, flag=wx.EXPAND | wx.TOP, border=4)

		# Primary voice action buttons
		action_sizer = wx.WrapSizer(wx.HORIZONTAL)
		# Translators: Button to download and install the selected voice.
		self._download_btn = wx.Button(self, label=_("&Download Voice"))
		self._download_btn.Bind(wx.EVT_BUTTON, self._on_download)
		action_sizer.Add(self._download_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to cancel an active voice download.
		self._cancel_btn = wx.Button(self, label=_("C&ancel Download"))
		self._cancel_btn.Bind(wx.EVT_BUTTON, self._on_cancel_download)
		action_sizer.Add(self._cancel_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to remove the selected installed voice.
		self._delete_btn = wx.Button(self, label=_("D&elete Voice"))
		self._delete_btn.Bind(wx.EVT_BUTTON, self._on_delete)
		action_sizer.Add(self._delete_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to refresh the voice list from the server.
		self._refresh_btn = wx.Button(self, label=_("&Refresh List"))
		self._refresh_btn.Bind(wx.EVT_BUTTON, self._on_refresh)
		action_sizer.Add(self._refresh_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to close the Voice Manager dialog.
		self._close_btn = wx.Button(self, id=wx.ID_CLOSE, label=_("&Close"))
		self._close_btn.Bind(wx.EVT_BUTTON, lambda evt: self.Close())
		action_sizer.Add(self._close_btn, 0, wx.BOTTOM, 6)

		helper.addItem(action_sizer, flag=wx.EXPAND | wx.TOP, border=8)

		main_sizer.Add(helper.sizer, proportion=1, flag=wx.ALL | wx.EXPAND, border=12)
		self.SetSizer(main_sizer)
		self._voice_list.SetFocus()

	def _on_char_hook(self, evt: wx.KeyEvent) -> None:
		if evt.GetKeyCode() == wx.WXK_ESCAPE:
			self.Close()
			return
		evt.Skip()

	def _selected_index(self) -> int:
		return self._voice_list.GetFirstSelected()

	def _selected_entry(self) -> Optional[voiceCatalog.VoiceEntry]:
		idx = self._selected_index()
		if 0 <= idx < len(self._entries):
			return self._entries[idx]
		return None

	def _populate_list(self, preserve_selection: bool = True) -> None:
		prev_id = None
		if preserve_selection:
			sel = self._selected_entry()
			if sel:
				prev_id = sel.id

		self._voice_list.Freeze()
		try:
			self._voice_list.DeleteAllItems()
			select_idx = 0
			for i, entry in enumerate(self._entries):
				installed = voiceCatalog.is_voice_installed(entry)
				if self._busy and self._active_voice_id == entry.id:
					# Translators: Voice status while being downloaded/installed.
					status = _("Installing...")
				elif installed:
					# Translators: Voice status when installed on disk.
					status = _("Installed")
				else:
					# Translators: Voice status when not yet downloaded.
					status = _("Not installed")
				size_val = entry.archive_size or entry.spd_size
				row = self._voice_list.InsertItem(i, entry.name)
				self._voice_list.SetItem(row, 1, status)
				self._voice_list.SetItem(row, 2, voiceCatalog.format_size(size_val))
				self._voice_list.SetItem(row, 3, entry.description)
				if prev_id and entry.id == prev_id:
					select_idx = row
			if self._entries:
				self._voice_list.Select(select_idx)
				self._voice_list.Focus(select_idx)
		finally:
			self._voice_list.Thaw()
		self._update_buttons()

	def _update_buttons(self) -> None:
		entry = self._selected_entry()
		installed = voiceCatalog.is_voice_installed(entry) if entry else False
		# Move focus off any button before disabling it so screen readers never hear "unavailable".
		focused = self.FindFocus()
		can_download = not self._busy and entry is not None and not installed
		can_cancel = self._busy
		can_delete = not self._busy and entry is not None and installed

		self._cancel_btn.Enable(can_cancel)
		if self._busy and focused in (
			self._download_btn,
			self._delete_btn,
			self._refresh_btn,
		):
			self._cancel_btn.SetFocus()
		elif not self._busy and focused == self._cancel_btn:
			self._voice_list.SetFocus()
		elif not can_download and focused == self._download_btn:
			self._voice_list.SetFocus()
		elif not can_delete and focused == self._delete_btn:
			self._voice_list.SetFocus()

		self._download_btn.Enable(can_download)
		self._delete_btn.Enable(can_delete)
		self._refresh_btn.Enable(not self._busy)

	def _set_status(self, message: str, announce: bool = False) -> None:
		self._status_text.SetLabel(message)
		if announce:
			ui.message(message)

	def _on_selection_changed(self, evt: wx.ListEvent) -> None:
		self._update_buttons()
		evt.Skip()

	def _on_item_activated(self, evt: wx.ListEvent) -> None:
		if not self._busy:
			entry = self._selected_entry()
			if entry and not voiceCatalog.is_voice_installed(entry):
				self._on_download(evt)

	def _start_catalog_refresh(self, silent: bool = False) -> None:
		if self._busy:
			return
		self._busy = True
		self._update_buttons()
		if not silent:
			# Translators: Status message when refreshing voice catalog.
			self._set_status(_("Refreshing voice catalog..."), announce=True)

		def _worker():
			try:
				entries = voiceCatalog.fetch_catalog()
				wx.CallAfter(self._on_catalog_loaded, entries, None, silent)
			except Exception as exc:
				log.debugWarning("Net Ses TTS: Could not refresh remote catalog", exc_info=True)
				wx.CallAfter(self._on_catalog_loaded, None, exc, silent)

		self._worker = threading.Thread(target=_worker, name="NetSesCatalogRefresh", daemon=True)
		self._worker.start()

	def _on_catalog_loaded(
		self,
		entries: Optional[List[voiceCatalog.VoiceEntry]],
		error: Optional[Exception],
		silent: bool,
	) -> None:
		if not self:
			return
		self._busy = False
		if entries:
			self._entries = entries
			self._populate_list(preserve_selection=True)
			# Translators: Status message after refreshing catalog successfully.
			self._set_status(
				_("Voice list updated ({count} voices available).").format(count=len(entries)),
				announce=not silent,
			)
		else:
			self._populate_list(preserve_selection=True)
			if not silent:
				# Translators: Status message when catalog refresh fails and fallback list is used.
				self._set_status(
					_("Could not fetch catalog ({error}). Showing built-in list.").format(error=error),
					announce=True,
				)
			else:
				self._set_status(_("Ready."))
		self._update_buttons()

	def _on_refresh(self, evt: wx.CommandEvent) -> None:
		self._start_catalog_refresh(silent=False)

	def _on_download(self, evt: wx.CommandEvent) -> None:
		entry = self._selected_entry()
		if self._busy or entry is None:
			return
		self._busy = True
		self._active_voice_id = entry.id
		self._last_announced_pct = -1
		self._cancel_event = threading.Event()
		self._gauge.SetValue(0)
		self._populate_list(preserve_selection=True)
		# Translators: Status message when starting a voice download.
		self._set_status(_("Downloading {name}...").format(name=entry.name), announce=True)

		def _progress(stage: str, done: int, total: int) -> None:
			wx.CallAfter(self._on_progress_update, entry.name, stage, done, total)

		def _worker():
			try:
				voiceCatalog.download_and_install_voice(
					entry,
					progress_cb=_progress,
					cancel_event=self._cancel_event,
				)
				self._start_voice_dict_sync(entry.id)
				wx.CallAfter(self._on_task_finished, entry.name, None)
			except voiceCatalog.DownloadCancelledError:
				wx.CallAfter(self._on_task_cancelled, entry.name)
			except Exception as exc:
				log.error(f"Net Ses TTS: Failed to install voice {entry.id}", exc_info=True)
				wx.CallAfter(self._on_task_finished, entry.name, exc)

		self._worker = threading.Thread(target=_worker, name="NetSesVoiceDownload", daemon=True)
		self._worker.start()

	def _on_progress_update(self, voice_name: str, stage: str, done: int, total: int) -> None:
		if not self:
			return
		pct = int(min(100, (done * 100) // total)) if total > 0 else 0
		self._gauge.SetValue(pct)
		if stage == "download":
			# Translators: Progress text during download.
			msg = _("Downloading {name}: {pct}% ({done} / {total})").format(
				name=voice_name,
				pct=pct,
				done=voiceCatalog.format_size(done),
				total=voiceCatalog.format_size(total),
			)
		elif stage == "verify":
			# Translators: Progress text during SHA-256 verification.
			msg = _("Verifying integrity of {name}...").format(name=voice_name)
		else:
			# Translators: Progress text during voice archive extraction.
			msg = _("Extracting {name}: {pct}%").format(name=voice_name, pct=pct)
		self._status_text.SetLabel(msg)

		# Announce at 25% milestones for comfortable screen-reader feedback.
		bucket = (pct // 25) * 25
		if stage == "download" and bucket in (25, 50, 75) and bucket != self._last_announced_pct:
			self._last_announced_pct = bucket
			ui.message(f"{pct}%")

	def _on_task_cancelled(self, voice_name: str) -> None:
		if not self:
			return
		self._busy = False
		self._active_voice_id = None
		self._cancel_event = None
		self._gauge.SetValue(0)
		self._populate_list(preserve_selection=True)
		# Translators: Status message when user cancels an active download.
		self._set_status(_("Download cancelled for {name}.").format(name=voice_name), announce=True)

	def _on_task_finished(self, voice_name: str, error: Optional[Exception]) -> None:
		if not self:
			return
		self._busy = False
		self._active_voice_id = None
		self._cancel_event = None
		self._populate_list(preserve_selection=True)
		if error is None:
			self._gauge.SetValue(100)
			self._notify_active_synth()
			# Translators: Status message when a voice finishes installing.
			self._set_status(
				_("{name} installed successfully. You can now select it in NVDA Speech settings.").format(
					name=voice_name
				),
				announce=True,
			)
		else:
			self._gauge.SetValue(0)
			# Translators: Error message when installing a voice fails.
			err_msg = _("Failed to install {name}: {error}").format(name=voice_name, error=error)
			self._set_status(err_msg, announce=False)
			gui.messageBox(
				err_msg,
				# Translators: Title of error dialog in Voice Manager.
				_("Net Ses TTS Error"),
				wx.OK | wx.ICON_ERROR,
				parent=self,
			)

	def _on_cancel_download(self, evt: wx.CommandEvent) -> None:
		if self._cancel_event is not None:
			self._cancel_event.set()
			# Translators: Status message right after clicking Cancel Download.
			self._set_status(_("Cancelling..."), announce=True)

	def _on_delete(self, evt: wx.CommandEvent) -> None:
		entry = self._selected_entry()
		if self._busy or entry is None:
			return
		# Translators: Confirmation dialog message before deleting a voice file.
		confirm = gui.messageBox(
			_("Are you sure you want to delete the voice '{name}'?").format(name=entry.name),
			# Translators: Title of delete confirmation dialog.
			_("Confirm Delete"),
			wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
			parent=self,
		)
		if confirm != wx.YES:
			return
		try:
			voiceCatalog.delete_voice(entry.id)
			self._notify_active_synth()
			self._populate_list(preserve_selection=True)
			# Translators: Status message after deleting a voice.
			self._set_status(_("Deleted {name}.").format(name=entry.name), announce=True)
		except Exception as exc:
			log.error(f"Net Ses TTS: Failed to delete voice {entry.id}", exc_info=True)
			gui.messageBox(
				# Translators: Error when deleting a voice fails (e.g. file currently in use).
				_("Could not delete {name}: {error}. Switch to another voice first if it is currently active.").format(
					name=entry.name, error=exc
				),
				_("Net Ses TTS Error"),
				wx.OK | wx.ICON_ERROR,
				parent=self,
			)

	@staticmethod
	def _start_voice_dict_sync(voice_id: str) -> None:
		"""Fetch the newly installed voice's live dictionary in the background without waiting 24 hours."""
		if (
			liveDictionary.is_secure_desktop()
			or liveDictionary.is_raw_literal_mode()
			or not liveDictionary.is_dict_enabled()
			or not liveDictionary.is_auto_update_enabled()
		):
			return

		def _sync() -> None:
			try:
				need_common = liveDictionary.get_cached_version(liveDictionary.COMMON_DICT_ID) <= 0
				need_voice = liveDictionary.get_cached_version(voice_id) <= 0
				if need_common or need_voice:
					liveDictionary.sync_dictionaries(
						voice_ids=[voice_id] if need_voice else [],
						include_common=need_common,
						update_timestamp=False,
					)
			except Exception:
				log.debugWarning("Net Ses TTS: Could not sync dictionary for voice %s", voice_id, exc_info=True)

		threading.Thread(target=_sync, name="NetSesNewVoiceDictSync", daemon=True).start()

	@staticmethod
	def _notify_active_synth() -> None:
		try:
			import synthDriverHandler

			synth = synthDriverHandler.getSynth()
			if synth is not None and getattr(synth, "name", None) == "netSesTTS":
				if hasattr(synth, "refreshVoices"):
					synth.refreshVoices()
		except Exception:
			log.debugWarning("Net Ses TTS: Could not notify active synth of voice change", exc_info=True)

	def _on_close(self, evt: wx.CloseEvent) -> None:
		global _active_dialog
		if self._busy:
			confirm = gui.messageBox(
				# Translators: Warning when closing Voice Manager during an active download.
				_("A voice download is currently in progress. Cancel it and close?"),
				_("Net Ses TTS Voice Manager"),
				wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
				parent=self,
			)
			if confirm != wx.YES:
				evt.Veto()
				return
			if self._cancel_event is not None:
				self._cancel_event.set()
		_active_dialog = None
		self.Destroy()
