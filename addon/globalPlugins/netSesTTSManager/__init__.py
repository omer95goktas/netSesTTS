# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Global plugin: Tools menu item, NVDA Settings panel, and unassigned script for Voice Manager.

from __future__ import annotations

import os
import subprocess

import addonHandler
import globalPluginHandler
import globalVars
import gui
import wx
from gui import guiHelper
from gui.settingsDialogs import NVDASettingsDialog, SettingsPanel
from logHandler import log
from scriptHandler import script

from synthDrivers._netSesTTS import voiceCatalog
from .voiceManagerDialog import show_voice_manager

addonHandler.initTranslation()


class NetSesTTSSettingsPanel(SettingsPanel):
	# Translators: Title of the Net Ses TTS category in NVDA Settings.
	title = _("Net Ses TTS")

	def makeSettings(self, settingsSizer: wx.BoxSizer) -> None:
		helper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
		installed = voiceCatalog.get_installed_voices()
		# Translators: Summary text showing how many Net Ses TTS voices are installed.
		summary = _("Installed voices: {count}").format(count=len(installed))
		helper.addItem(wx.StaticText(self, label=summary))

		btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
		# Translators: Button in settings panel to open the Voice Manager dialog.
		open_mgr_btn = wx.Button(self, label=_("Open &Voice Manager..."))
		open_mgr_btn.Bind(wx.EVT_BUTTON, lambda evt: show_voice_manager(self))
		btn_sizer.Add(open_mgr_btn, 0, wx.RIGHT, 8)

		# Translators: Button in settings panel to open the local voices folder in File Explorer.
		open_dir_btn = wx.Button(self, label=_("Open Voices &Folder"))
		open_dir_btn.Bind(wx.EVT_BUTTON, self._on_open_folder)
		btn_sizer.Add(open_dir_btn, 0)

		helper.addItem(btn_sizer)

	def _on_open_folder(self, evt: wx.CommandEvent) -> None:
		folder = voiceCatalog.get_voices_dir()
		os.makedirs(folder, exist_ok=True)
		try:
			os.startfile(folder)
		except Exception:
			subprocess.Popen(["explorer", folder])

	def onSave(self) -> None:
		pass


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	# Translators: Script category for Net Ses TTS commands in Input Gestures.
	scriptCategory = _("Net Ses TTS")

	def __init__(self) -> None:
		super().__init__()
		self._tools_item = None
		self._secure = bool(getattr(getattr(globalVars, "appArgs", None), "secure", False))
		if self._secure:
			return
		try:
			tools_menu = gui.mainFrame.sysTrayIcon.toolsMenu
			# Translators: Tools menu entry for opening the Net Ses TTS Voice Manager.
			self._tools_item = tools_menu.Append(
				wx.ID_ANY,
				_("Net Ses TTS &Voice Manager..."),
				_("Download and manage Net Ses TTS voices"),
			)
			gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._on_open_manager, self._tools_item)
		except Exception:
			log.error("Net Ses TTS: Failed to add Tools menu item", exc_info=True)
		try:
			if NetSesTTSSettingsPanel not in NVDASettingsDialog.categoryClasses:
				NVDASettingsDialog.categoryClasses.append(NetSesTTSSettingsPanel)
		except Exception:
			log.error("Net Ses TTS: Failed to register settings panel", exc_info=True)

	def _on_open_manager(self, evt: wx.CommandEvent) -> None:
		show_voice_manager()

	@script(
		# Translators: Description of the gesture to open the Net Ses TTS Voice Manager.
		description=_("Opens the Net Ses TTS Voice Manager dialog"),
	)
	def script_openVoiceManager(self, gesture) -> None:
		if self._secure:
			return
		wx.CallAfter(show_voice_manager)

	def terminate(self) -> None:
		if self._secure:
			super().terminate()
			return
		try:
			if NetSesTTSSettingsPanel in NVDASettingsDialog.categoryClasses:
				NVDASettingsDialog.categoryClasses.remove(NetSesTTSSettingsPanel)
		except Exception:
			pass
		try:
			if self._tools_item is not None:
				tools_menu = gui.mainFrame.sysTrayIcon.toolsMenu
				tools_menu.Remove(self._tools_item)
				self._tools_item = None
		except Exception:
			pass
		super().terminate()
