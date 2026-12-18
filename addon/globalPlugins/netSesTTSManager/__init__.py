# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Global plugin: Tools menu items, NVDA Settings panel, dictionary auto-update,
# and unassigned scripts for Voice Manager and Pronunciation Dictionary.

from __future__ import annotations

import os
import subprocess
import threading
from typing import List, Optional

import addonHandler
import globalPluginHandler
import globalVars
import gui
import ui
import wx
from gui import guiHelper
from gui.settingsDialogs import NVDASettingsDialog, SettingsPanel
from logHandler import log
from scriptHandler import script

from synthDrivers._netSesTTS import liveDictionary
from synthDrivers._netSesTTS import pronunciation
from synthDrivers._netSesTTS import voiceCatalog
from .dictionaryManagerDialog import _get_active_voice_id, show_dictionary_manager
from .documentReaderDialog import show_document_reader
from .voiceManagerDialog import show_voice_manager

addonHandler.initTranslation()

def _open_doc_page(filename: str) -> None:
	addon_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
	lang = "en"
	try:
		import languageHandler

		if (languageHandler.getLanguage() or "").lower().startswith("tr"):
			lang = "tr"
	except Exception:
		pass
	doc_path = os.path.join(addon_root, "doc", lang, filename)
	if not os.path.isfile(doc_path):
		doc_path = os.path.join(addon_root, "doc", "en", filename)
	if os.path.isfile(doc_path):
		try:
			os.startfile(doc_path)
		except Exception:
			import webbrowser

			webbrowser.open(f"file:///{doc_path.replace(os.sep, '/')}")


_AUTO_UPDATE_DELAY_MS = 12000


class NetSesTTSSettingsPanel(SettingsPanel):
	# Translators: Title of the Net Ses TTS category in NVDA Settings.
	title = _("Net Ses TTS")

	def makeSettings(self, settingsSizer: wx.BoxSizer) -> None:
		self._syncing_dict = False
		helper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
		installed = voiceCatalog.get_installed_voices()
		# Translators: Summary text showing how many Net Ses TTS voices are installed.
		summary = _("Installed voices: {count}").format(count=len(installed))
		helper.addItem(wx.StaticText(self, label=summary))

		# Translators: Checkbox to enable or disable built-in and live Turkish pronunciation dictionaries.
		self._use_dict_cb = helper.addItem(
			wx.CheckBox(self, label=_("Use &built-in and live Turkish pronunciation dictionary"))
		)
		self._use_dict_cb.SetValue(liveDictionary.is_dict_enabled())
		self._use_dict_cb.Bind(wx.EVT_CHECKBOX, self._on_use_dict_toggled)

		# Translators: Checkbox to automatically check for online pronunciation dictionary updates.
		self._auto_update_cb = helper.addItem(
			wx.CheckBox(self, label=_("Automatically &update online pronunciation dictionary"))
		)
		self._auto_update_cb.SetValue(liveDictionary.is_auto_update_enabled())

		# Translators: Checkbox enabling strict raw literal mode (disables both dictionaries and NetOkur's built-in units/abbreviations).
		self._raw_literal_cb = helper.addItem(
			wx.CheckBox(self, label=_("Read strictly literally (disable &engine's built-in abbreviations and units)"))
		)
		self._raw_literal_cb.SetValue(liveDictionary.is_raw_literal_mode())
		self._raw_literal_cb.Bind(wx.EVT_CHECKBOX, self._on_use_dict_toggled)

		# Translators: Checkbox to automatically save exported audio next to the source document with the same filename.
		self._auto_save_export_cb = helper.addItem(
			wx.CheckBox(self, label=_("Automatically &save exported audio next to source file"))
		)
		self._auto_save_export_cb.SetValue(liveDictionary.is_auto_save_export_by_filename())

		self._dict_status_text = wx.StaticText(self, label="")
		helper.addItem(self._dict_status_text)

		dict_btn_sizer = wx.WrapSizer(wx.HORIZONTAL)
		# Translators: Button in settings panel to download the latest live pronunciation dictionaries immediately.
		self._update_dict_btn = wx.Button(self, label=_("Update &Dictionary Now"))
		self._update_dict_btn.Bind(wx.EVT_BUTTON, self._on_update_dict)
		dict_btn_sizer.Add(self._update_dict_btn, 0, wx.RIGHT | wx.BOTTOM, 8)

		# Translators: Button in settings panel to open the Pronunciation Dictionary Manager dialog.
		manage_dict_btn = wx.Button(self, label=_("&Manage Pronunciation Dictionary..."))
		manage_dict_btn.Bind(wx.EVT_BUTTON, lambda evt: show_dictionary_manager())
		dict_btn_sizer.Add(manage_dict_btn, 0, wx.BOTTOM, 8)
		helper.addItem(dict_btn_sizer, flag=wx.EXPAND)

		btn_sizer = wx.WrapSizer(wx.HORIZONTAL)
		# Translators: Button in settings panel to open the Voice Manager dialog.
		open_mgr_btn = wx.Button(self, label=_("Open &Voice Manager..."))
		open_mgr_btn.Bind(wx.EVT_BUTTON, lambda evt: show_voice_manager(self))
		btn_sizer.Add(open_mgr_btn, 0, wx.RIGHT | wx.BOTTOM, 8)

		# Translators: Button in settings panel to open the Document Reader and Audio Converter dialog.
		open_reader_btn = wx.Button(self, label=_("Open Document &Reader..."))
		open_reader_btn.Bind(wx.EVT_BUTTON, lambda evt: show_document_reader())
		btn_sizer.Add(open_reader_btn, 0, wx.RIGHT | wx.BOTTOM, 8)

		# Translators: Button in settings panel to open the local voices folder in File Explorer.
		open_dir_btn = wx.Button(self, label=_("Open Voices &Folder"))
		open_dir_btn.Bind(wx.EVT_BUTTON, self._on_open_folder)
		btn_sizer.Add(open_dir_btn, 0, wx.RIGHT | wx.BOTTOM, 8)

		# Translators: Button in settings panel to open the License and Usage Terms page.
		open_lic_btn = wx.Button(self, label=_("&License and Usage Terms..."))
		open_lic_btn.Bind(wx.EVT_BUTTON, self._on_open_license)
		btn_sizer.Add(open_lic_btn, 0, wx.BOTTOM, 8)

		helper.addItem(btn_sizer, flag=wx.EXPAND)

		self._refresh_dict_status()
		self._update_dict_controls()

	def _safe_enable(self, ctrl: wx.Window, enable: bool, fallback: Optional[wx.Window] = None) -> None:
		if not enable and wx.Window.FindFocus() is ctrl:
			target = fallback if fallback is not None else self._raw_literal_cb
			target.SetFocus()
		ctrl.Enable(enable)

	def _update_dict_controls(self) -> None:
		raw_literal = bool(self._raw_literal_cb.GetValue())
		use_dict = bool(self._use_dict_cb.GetValue()) and not raw_literal
		self._safe_enable(self._use_dict_cb, not raw_literal, fallback=self._raw_literal_cb)
		self._safe_enable(self._auto_update_cb, use_dict, fallback=self._use_dict_cb if not raw_literal else self._raw_literal_cb)
		self._safe_enable(self._update_dict_btn, use_dict and not self._syncing_dict, fallback=self._use_dict_cb if not raw_literal else self._raw_literal_cb)

	def _refresh_dict_status(self) -> None:
		voice_id = _get_active_voice_id()
		v_ver = liveDictionary.get_cached_version(voice_id)
		c_ver = liveDictionary.get_cached_version(liveDictionary.COMMON_DICT_ID)
		if v_ver > 0:
			# Translators: Status label in settings panel showing active live dictionary versions.
			label = _("Live dictionary: v{v} (Common: v{c})").format(v=v_ver, c=c_ver)
		else:
			# Translators: Status label in settings panel when no live dictionary is downloaded yet.
			label = _("Live dictionary: Not downloaded yet (using built-in)")
		self._dict_status_text.SetLabel(label)

	def _on_use_dict_toggled(self, evt: wx.CommandEvent) -> None:
		self._update_dict_controls()

	def _on_update_dict(self, evt: wx.CommandEvent) -> None:
		if self._syncing_dict:
			return
		self._syncing_dict = True
		self._update_dict_controls()
		# Translators: Status message while downloading online pronunciation dictionaries.
		busy_msg = _("Updating live pronunciation dictionaries...")
		self._dict_status_text.SetLabel(busy_msg)
		wx.CallLater(120, lambda m=busy_msg: ui.message(m) if (self and not self.IsBeingDeleted() and self._syncing_dict) else None)

		def _worker() -> None:
			try:
				results = liveDictionary.sync_dictionaries()
			except Exception as exc:
				results = [
					liveDictionary.DictSyncResult(
						dict_id="all",
						old_version=0,
						new_version=0,
						updated=False,
						word_count=0,
						phrase_count=0,
						error=str(exc),
					)
				]
			wx.CallAfter(self._finish_update_dict, results)

		threading.Thread(target=_worker, name="NetSesTTSDictSync", daemon=True).start()

	def _finish_update_dict(self, results: List[liveDictionary.DictSyncResult]) -> None:
		if not self or self.IsBeingDeleted():
			return
		self._syncing_dict = False
		self._refresh_dict_status()
		self._update_dict_controls()

		errors = [r for r in results if r.error]
		updated = [r for r in results if r.updated and not r.error]
		icon = wx.ICON_INFORMATION
		if errors and not any(not r.error for r in results):
			icon = wx.ICON_ERROR
			msg = _("Could not update live dictionary: {error}").format(error=errors[0].error)
		elif updated:
			voice_id = _get_active_voice_id()
			v_ver = liveDictionary.get_cached_version(voice_id)
			c_ver = liveDictionary.get_cached_version(liveDictionary.COMMON_DICT_ID)
			msg = _("Live dictionary updated (v{ver}).").format(ver=v_ver or c_ver)
			if errors:
				icon = wx.ICON_WARNING
				msg += " " + _("Could not update live dictionary: {error}").format(error=errors[0].error)
		else:
			msg = _("Live dictionary is already up to date.")
		gui.messageBox(msg, _("Net Ses TTS"), wx.OK | icon, parent=self)

	def _on_open_folder(self, evt: wx.CommandEvent) -> None:
		folder = voiceCatalog.get_voices_dir()
		os.makedirs(folder, exist_ok=True)
		try:
			os.startfile(folder)
		except Exception:
			subprocess.Popen(["explorer", folder])

	def _on_open_license(self, evt: wx.CommandEvent) -> None:
		_open_doc_page("license.html")

	def onSave(self) -> None:
		liveDictionary.set_raw_literal_mode(bool(self._raw_literal_cb.GetValue()))
		liveDictionary.set_dict_enabled(bool(self._use_dict_cb.GetValue()))
		liveDictionary.set_auto_update_enabled(bool(self._auto_update_cb.GetValue()))
		liveDictionary.set_auto_save_export_by_filename(bool(self._auto_save_export_cb.GetValue()))
		pronunciation.invalidate_cache()


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	# Translators: Script category for Net Ses TTS commands in Input Gestures.
	scriptCategory = _("Net Ses TTS")

	def __init__(self) -> None:
		super().__init__()
		self._submenu = None
		self._submenu_item = None
		self._tools_item = None
		self._dict_tools_item = None
		self._reader_tools_item = None
		self._feedback_tools_item = None
		self._auto_update_timer: Optional[wx.CallLater] = None
		self._terminated = False
		self._secure = bool(getattr(getattr(globalVars, "appArgs", None), "secure", False))
		if self._secure:
			return
		try:
			tools_menu = gui.mainFrame.sysTrayIcon.toolsMenu
			self._submenu = wx.Menu()
			# Translators: Submenu entry under Tools -> Net Ses TTS for opening the Voice Manager.
			self._tools_item = self._submenu.Append(
				wx.ID_ANY,
				_("&Voice Manager..."),
				_("Download and manage Net Ses TTS voices"),
			)
			gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._on_open_manager, self._tools_item)

			# Translators: Submenu entry under Tools -> Net Ses TTS for opening the Pronunciation Dictionary.
			self._dict_tools_item = self._submenu.Append(
				wx.ID_ANY,
				_("Pronunciation &Dictionary..."),
				_("Manage and customize Net Ses TTS pronunciation rules"),
			)
			gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._on_open_dict_manager, self._dict_tools_item)

			# Translators: Submenu entry under Tools -> Net Ses TTS for opening the Document Reader and Audio Converter.
			self._reader_tools_item = self._submenu.Append(
				wx.ID_ANY,
				_("Document &Reader && Audio Converter..."),
				_("Read documents aloud and export text to WAV or MP3"),
			)
			gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._on_open_document_reader, self._reader_tools_item)

			self._submenu.AppendSeparator()
			# Translators: Submenu entry under Tools -> Net Ses TTS for opening the feedback page.
			self._feedback_tools_item = self._submenu.Append(
				wx.ID_ANY,
				_("Send &Feedback..."),
				_("Report bugs, feature requests, or pronunciation issues"),
			)
			gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._on_open_feedback, self._feedback_tools_item)

			# Translators: Submenu title added to NVDA's Tools menu.
			self._submenu_item = tools_menu.AppendSubMenu(self._submenu, _("&Net Ses TTS"))
		except Exception:
			log.error("Net Ses TTS: Failed to add Tools submenu", exc_info=True)
		try:
			if NetSesTTSSettingsPanel not in NVDASettingsDialog.categoryClasses:
				NVDASettingsDialog.categoryClasses.append(NetSesTTSSettingsPanel)
		except Exception:
			log.error("Net Ses TTS: Failed to register settings panel", exc_info=True)
		try:
			self._auto_update_timer = wx.CallLater(_AUTO_UPDATE_DELAY_MS, self._maybe_auto_update_dictionaries)
		except Exception:
			log.debugWarning("Net Ses TTS: Could not schedule dictionary auto-update", exc_info=True)

	def _maybe_auto_update_dictionaries(self) -> None:
		if self._secure or self._terminated:
			return
		if not liveDictionary.should_auto_update():
			return
		full_sync = liveDictionary.is_auto_update_due()
		missing = [] if full_sync else liveDictionary.get_missing_installed_dict_ids()
		if not full_sync and not missing:
			return

		def _worker() -> None:
			try:
				if full_sync:
					liveDictionary.sync_dictionaries()
				else:
					need_common = liveDictionary.COMMON_DICT_ID in missing
					missing_voices = [m for m in missing if m != liveDictionary.COMMON_DICT_ID]
					liveDictionary.sync_dictionaries(
						voice_ids=missing_voices,
						include_common=need_common,
						update_timestamp=False,
					)
			except Exception:
				log.debugWarning("Net Ses TTS: Silent dictionary auto-update failed", exc_info=True)

		threading.Thread(target=_worker, name="NetSesTTSDictAutoUpdate", daemon=True).start()

	def _on_open_manager(self, evt: wx.CommandEvent) -> None:
		show_voice_manager()

	def _on_open_dict_manager(self, evt: wx.CommandEvent) -> None:
		show_dictionary_manager()

	def _on_open_document_reader(self, evt: wx.CommandEvent) -> None:
		show_document_reader()

	def _on_open_feedback(self, evt: wx.CommandEvent) -> None:
		if not self._secure:
			_open_doc_page("feedback.html")

	@script(
		# Translators: Description of the gesture to open the Net Ses TTS Voice Manager.
		description=_("Opens the Net Ses TTS Voice Manager dialog"),
	)
	def script_openVoiceManager(self, gesture) -> None:
		if self._secure:
			return
		wx.CallAfter(show_voice_manager)

	@script(
		# Translators: Description of the gesture to open the Net Ses TTS Pronunciation Dictionary dialog.
		description=_("Opens the Net Ses TTS Pronunciation Dictionary dialog"),
	)
	def script_openDictionaryManager(self, gesture) -> None:
		if self._secure:
			return
		wx.CallAfter(show_dictionary_manager)

	@script(
		# Translators: Description of the gesture to open the Net Ses TTS Document Reader and Audio Converter dialog.
		description=_("Opens the Net Ses TTS Document Reader and Audio Converter dialog"),
	)
	def script_openDocumentReader(self, gesture) -> None:
		if self._secure:
			return
		wx.CallAfter(show_document_reader)

	def terminate(self) -> None:
		self._terminated = True
		if self._secure:
			super().terminate()
			return
		try:
			if self._auto_update_timer is not None and self._auto_update_timer.IsRunning():
				self._auto_update_timer.Stop()
			self._auto_update_timer = None
		except Exception:
			pass
		try:
			if NetSesTTSSettingsPanel in NVDASettingsDialog.categoryClasses:
				NVDASettingsDialog.categoryClasses.remove(NetSesTTSSettingsPanel)
		except Exception:
			pass
		try:
			tools_menu = gui.mainFrame.sysTrayIcon.toolsMenu
			if self._submenu_item is not None:
				tools_menu.Remove(self._submenu_item)
				self._submenu_item = None
			self._submenu = None
			self._feedback_tools_item = None
			self._reader_tools_item = None
			self._dict_tools_item = None
			self._tools_item = None
		except Exception:
			pass
		super().terminate()
