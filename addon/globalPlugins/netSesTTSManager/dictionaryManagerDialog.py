# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Accessible virtual-list Dictionary Manager dialog for viewing, adding, editing,
# and locally disabling built-in, live, and personal Turkish pronunciation rules.

from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Sequence, Set, Tuple

import addonHandler
import gui
import ui
import wx
from gui import guiHelper
from logHandler import log

from synthDrivers._netSesTTS import liveDictionary
from synthDrivers._netSesTTS import pronunciation
from synthDrivers._netSesTTS import voiceCatalog

addonHandler.initTranslation()

_active_dialog: Optional["DictionaryManagerDialog"] = None

FILTER_ALL = 0
FILTER_USER = 1
FILTER_DISABLED = 2

_SEARCH_FOLD_TRANS = str.maketrans({"ı": "i", "İ": "i", "I": "i"})


def _search_fold(text: str) -> str:
	"""Case- and dotless-i-insensitive key normalization for forgiving Turkish/English search."""
	return pronunciation.normalize_key(text).translate(_SEARCH_FOLD_TRANS)


def _format_voice_status(
	disabled_all: bool,
	disabled_voices: Sequence[str],
	all_voice_ids: Sequence[str],
	short_names: Dict[str, str],
	verbose: bool = False,
) -> str:
	dis_set = set(disabled_voices)
	if not disabled_all and not dis_set:
		if verbose:
			# Translators: Detailed status when a pronunciation rule is active in every voice.
			return _("Active in all voices.")
		# Translators: Compact dictionary entry status when active in all voices.
		return _("Active")
	if disabled_all or (all_voice_ids and all(v in dis_set for v in all_voice_ids)):
		if verbose:
			# Translators: Detailed status when a pronunciation rule is disabled in every voice.
			return _("Disabled in all voices (spoken literally).")
		# Translators: Compact dictionary entry status when disabled in all voices.
		return _("Disabled (all voices)")
	dis_names = ", ".join(short_names.get(v, v) for v in all_voice_ids if v in dis_set)
	act_names = ", ".join(short_names.get(v, v) for v in all_voice_ids if v not in dis_set)
	if not act_names:
		return _("Disabled in all voices (spoken literally).") if verbose else _("Disabled (all voices)")
	# Translators: Status listing which voices have a rule disabled and which keep it active.
	return _("Disabled: {disabled} | Active: {active}").format(disabled=dis_names, active=act_names)


def _get_active_voice_id() -> str:
	try:
		import synthDriverHandler

		synth = synthDriverHandler.getSynth()
		if synth is not None and getattr(synth, "name", None) == "netSesTTS":
			vid = str(getattr(synth, "voice", "") or "").strip().lower()
			if vid:
				return vid
	except Exception:
		pass
	installed = voiceCatalog.get_installed_voices()
	if installed:
		return next(iter(installed.keys()))
	return liveDictionary.KNOWN_VOICE_IDS[0]


def show_dictionary_manager(parent: Optional[wx.Window] = None) -> None:
	global _active_dialog
	if liveDictionary.is_secure_desktop():
		return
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
		dlg = DictionaryManagerDialog(parent)
		_active_dialog = dlg
		dlg.Show()
		dlg.Raise()
	finally:
		gui.mainFrame.postPopup()


class _EntryEditDialog(wx.Dialog):
	"""Simple accessible dialog to add or edit a personal pronunciation rule."""

	def __init__(
		self,
		parent: wx.Window,
		title: str,
		word: str = "",
		spoken: str = "",
		default_spoken: str = "",
		lock_word: bool = False,
	) -> None:
		super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)

		# Translators: Label for the word or phrase input field in the dictionary editor.
		self._word_ctrl = helper.addLabeledControl(_("&Word or phrase:"), wx.TextCtrl, value=word)
		if lock_word:
			self._word_ctrl.SetEditable(False)

		# Translators: Label for the spoken pronunciation input field in the dictionary editor.
		self._spoken_ctrl = helper.addLabeledControl(_("&Pronunciation:"), wx.TextCtrl, value=spoken)

		if default_spoken:
			# Translators: Hint showing the original default pronunciation of an entry being overridden.
			hint = wx.StaticText(self, label=_("Default pronunciation: {text}").format(text=default_spoken))
			helper.addItem(hint, flag=wx.TOP, border=4)

		btn_sizer = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
		if btn_sizer is not None:
			helper.addItem(btn_sizer, flag=wx.EXPAND | wx.TOP, border=10)

		main_sizer = wx.BoxSizer(wx.VERTICAL)
		main_sizer.Add(helper.sizer, proportion=1, flag=wx.ALL | wx.EXPAND, border=12)
		self.SetSizerAndFit(main_sizer)
		self.SetMinSize((440, 210))
		self.CentreOnParent()

		self.Bind(wx.EVT_BUTTON, self._on_ok, id=wx.ID_OK)
		if lock_word:
			self._spoken_ctrl.SetFocus()
			self._spoken_ctrl.SelectAll()
		else:
			self._word_ctrl.SetFocus()

	def _on_ok(self, evt: wx.CommandEvent) -> None:
		w = " ".join(self._word_ctrl.GetValue().strip().split())
		s = " ".join(self._spoken_ctrl.GetValue().strip().split())
		if not w or not s:
			gui.messageBox(
				# Translators: Validation error when word or pronunciation field is empty.
				_("Please enter both a word/phrase and its pronunciation."),
				_("Net Ses TTS"),
				wx.OK | wx.ICON_WARNING,
				parent=self,
			)
			if not w:
				self._word_ctrl.SetFocus()
			else:
				self._spoken_ctrl.SetFocus()
			return
		self.EndModal(wx.ID_OK)

	def get_values(self) -> Tuple[str, str]:
		w = " ".join(self._word_ctrl.GetValue().strip().split())
		s = " ".join(self._spoken_ctrl.GetValue().strip().split())
		return w, s


class _VoiceScopeDialog(wx.Dialog):
	"""Accessible dialog to choose which voices disable a pronunciation entry."""

	def __init__(
		self,
		parent: wx.Window,
		word: str,
		voice_choices: Sequence[Tuple[str, str]],
		short_names: Dict[str, str],
		disabled_all: bool,
		disabled_voices: Sequence[str],
	) -> None:
		super().__init__(
			parent,
			# Translators: Title of dialog to pick per-voice disable status for a word.
			title=_("Voice Status: {word}").format(word=word),
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self._voice_ids = [vid for vid, _lbl in voice_choices]
		self._short_names = short_names

		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		intro = wx.StaticText(
			self,
			label=_(
				# Translators: Instruction explaining checkboxes in the per-voice disable dialog.
				"Checked voices disable '{word}' and speak it literally. Unchecked voices keep the pronunciation rule active."
			).format(word=word),
		)
		intro.Wrap(460)
		helper.addItem(intro, flag=wx.EXPAND | wx.BOTTOM, border=8)

		# Translators: Checkbox to disable a pronunciation entry across every voice.
		self._all_cb = helper.addItem(wx.CheckBox(self, label=_("Disable in &all voices (speak literally)")))
		self._all_cb.Bind(wx.EVT_CHECKBOX, self._on_all_toggled)

		# Use native wx.CheckBox controls instead of owner-drawn wx.CheckListBox so NVDA
		# reliably reports checked/unchecked state across every Windows and NVDA version.
		# Translators: Group box label containing checkboxes for individual voices.
		box_sizer = wx.StaticBoxSizer(wx.VERTICAL, self, label=_("Disable in selected &voices:"))
		box = box_sizer.GetStaticBox()
		self._voice_cbs: List[wx.CheckBox] = []
		dis_set = set(disabled_voices)
		for i, (vid, lbl) in enumerate(voice_choices):
			safe_lbl = lbl.replace("&", "&&")
			cb = wx.CheckBox(box, label=safe_lbl)
			cb.SetValue(bool(disabled_all or vid in dis_set))
			cb.Bind(wx.EVT_CHECKBOX, self._on_item_toggled)
			cb.Bind(wx.EVT_KEY_DOWN, lambda evt, idx=i: self._on_voice_cb_key_down(evt, idx))
			box_sizer.Add(cb, 0, wx.ALL, 4)
			self._voice_cbs.append(cb)
		self._all_cb.SetValue(bool(disabled_all or (self._voice_ids and all(v in dis_set for v in self._voice_ids))))
		helper.addItem(box_sizer, proportion=1, flag=wx.EXPAND | wx.TOP, border=6)

		self._summary_text = wx.StaticText(self, label="")
		helper.addItem(self._summary_text, flag=wx.EXPAND | wx.TOP, border=6)

		btn_sizer = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
		if btn_sizer is not None:
			helper.addItem(btn_sizer, flag=wx.EXPAND | wx.TOP, border=10)
		ok_btn = self.FindWindowById(wx.ID_OK)
		if ok_btn is not None:
			ok_btn.SetDefault()

		main_sizer = wx.BoxSizer(wx.VERTICAL)
		main_sizer.Add(helper.sizer, proportion=1, flag=wx.ALL | wx.EXPAND, border=12)
		self.SetSizerAndFit(main_sizer)
		self.SetMinSize((480, 320))
		self.CentreOnParent()
		self._update_summary()
		if self._voice_cbs:
			self._voice_cbs[0].SetFocus()
		else:
			self._all_cb.SetFocus()

	def _on_voice_cb_key_down(self, evt: wx.KeyEvent, idx: int) -> None:
		code = evt.GetKeyCode()
		count = len(self._voice_cbs)
		if not evt.HasAnyModifiers() and count > 1:
			if code == wx.WXK_DOWN:
				if idx + 1 < count:
					self._voice_cbs[idx + 1].SetFocus()
				return
			if code == wx.WXK_UP:
				if idx > 0:
					self._voice_cbs[idx - 1].SetFocus()
				return
			if code == wx.WXK_HOME:
				self._voice_cbs[0].SetFocus()
				return
			if code == wx.WXK_END:
				self._voice_cbs[-1].SetFocus()
				return
		evt.Skip()

	def _on_all_toggled(self, evt: wx.CommandEvent) -> None:
		checked = bool(self._all_cb.GetValue())
		for cb in self._voice_cbs:
			cb.SetValue(checked)
		self._update_summary()

	def _on_item_toggled(self, evt: wx.CommandEvent) -> None:
		all_checked = bool(self._voice_cbs) and all(cb.GetValue() for cb in self._voice_cbs)
		self._all_cb.SetValue(all_checked)
		self._update_summary()

	def _update_summary(self) -> None:
		all_flag, vids = self.get_result()
		txt = _format_voice_status(all_flag, vids, self._voice_ids, self._short_names, verbose=True)
		self._summary_text.SetLabel(txt)

	def get_result(self) -> Tuple[bool, Set[str]]:
		vids = {self._voice_ids[i] for i, cb in enumerate(self._voice_cbs) if cb.GetValue()}
		all_flag = bool(self._all_cb.GetValue()) or (bool(self._voice_ids) and len(vids) == len(self._voice_ids))
		return all_flag, vids


class _VirtualDictListCtrl(wx.ListCtrl):
	"""Virtual report ListCtrl for instant rendering and accessible NVDA navigation over 4,500+ rows."""

	def __init__(
		self,
		parent: wx.Window,
		all_voice_ids: Sequence[str],
		short_names: Dict[str, str],
	) -> None:
		super().__init__(
			parent,
			style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_VIRTUAL | wx.BORDER_SUNKEN,
		)
		self._rows: List[pronunciation.DictEntryRow] = []
		self._all_voice_ids = list(all_voice_ids)
		self._short_names = dict(short_names)
		# Translators: Column header for word or phrase in Dictionary Manager.
		self.InsertColumn(0, _("Word / Phrase"), width=190)
		# Translators: Column header for spoken pronunciation in Dictionary Manager.
		self.InsertColumn(1, _("Pronunciation"), width=200)
		# Translators: Column header for entry source (Personal, Live, Common, Built-in).
		self.InsertColumn(2, _("Source"), width=100)
		# Translators: Column header for entry status (Active, Disabled).
		self.InsertColumn(3, _("Status"), width=300)

	@staticmethod
	def _source_label(source: str) -> str:
		if source == pronunciation.SOURCE_USER:
			# Translators: Dictionary entry source label for user-added/edited rules.
			return _("Personal")
		if source == pronunciation.SOURCE_LIVE:
			# Translators: Dictionary entry source label for per-voice online live rules.
			return _("Live")
		if source == pronunciation.SOURCE_COMMON:
			# Translators: Dictionary entry source label for shared cross-voice online live rules.
			return _("Common")
		# Translators: Dictionary entry source label for built-in fallback rules.
		return _("Built-in")

	def set_rows(self, rows: List[pronunciation.DictEntryRow]) -> None:
		self._rows = rows
		# Clear any stale selection/focus before resizing the virtual list.
		if self.GetItemCount() > 0:
			self.SetItemState(-1, 0, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED)
		self.SetItemCount(len(rows))
		if rows:
			self.RefreshItems(0, len(rows) - 1)
		else:
			self.Refresh()

	def get_row(self, index: int) -> Optional[pronunciation.DictEntryRow]:
		if 0 <= index < len(self._rows):
			return self._rows[index]
		return None

	def OnGetItemText(self, item: int, column: int) -> str:
		row = self.get_row(item)
		if row is None:
			return ""
		if column == 0:
			return row.display_key
		if column == 1:
			return row.spoken
		if column == 2:
			return self._source_label(row.source)
		if column == 3:
			return _format_voice_status(
				row.disabled_all,
				row.disabled_voices,
				self._all_voice_ids,
				self._short_names,
				verbose=False,
			)
		return ""


class DictionaryManagerDialog(wx.Dialog):
	"""Accessible dialog to manage local pronunciation rules and disable master entries."""

	def __init__(self, parent: wx.Window) -> None:
		super().__init__(
			parent,
			# Translators: Title of the Net Ses TTS Pronunciation Dictionary Manager dialog.
			title=_("Net Ses TTS Pronunciation Dictionary"),
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self._voice_choices: List[Tuple[str, str]] = self._build_voice_choices()
		self._all_voice_ids: List[str] = [vid for vid, _lbl in self._voice_choices]
		self._voice_short_names: Dict[str, str] = self._build_voice_short_names(self._voice_choices)
		self._current_voice_id: str = _get_active_voice_id()
		if not any(vid == self._current_voice_id for vid, _lbl in self._voice_choices) and self._voice_choices:
			self._current_voice_id = self._voice_choices[0][0]

		self._all_rows: List[pronunciation.DictEntryRow] = []
		self._search_index: List[Tuple[pronunciation.DictEntryRow, str, str, str, str]] = []
		self._filtered_rows: List[pronunciation.DictEntryRow] = []
		self._announce_timer: Optional[wx.CallLater] = None
		self._typeahead_buf: str = ""
		self._typeahead_ts: float = 0.0
		self._syncing = False

		self._build_ui()
		self._reload_rows(preserve_key=None)
		self.SetMinSize((760, 500))
		self.SetSize((860, 560))
		self.CentreOnScreen()

		self.Bind(wx.EVT_CLOSE, self._on_close)
		self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
		self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
		self._search_ctrl.SetFocus()

	@staticmethod
	def _build_voice_choices() -> List[Tuple[str, str]]:
		choices: List[Tuple[str, str]] = []
		seen = set()
		for vid, info in voiceCatalog.get_installed_voices().items():
			choices.append((vid, info.get("name", vid)))
			seen.add(vid)
		for entry in voiceCatalog.get_default_entries():
			vid = entry.id.lower()
			if vid not in seen:
				choices.append((vid, entry.name))
				seen.add(vid)
		return choices

	@staticmethod
	def _build_voice_short_names(choices: Sequence[Tuple[str, str]]) -> Dict[str, str]:
		names = {vid: lbl for vid, lbl in choices}
		for entry in voiceCatalog.get_default_entries():
			vid = entry.id.lower()
			if vid in names and entry.display_name:
				names[vid] = entry.display_name
		return names

	def _build_ui(self) -> None:
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)

		# Translators: Introductory notice explaining changes stay strictly local on the user's computer.
		intro = wx.StaticText(
			self,
			label=_(
				"Your changes are saved only on this computer. Master built-in and live dictionaries are never modified, and your disabled or edited entries remain preserved after updates."
			),
		)
		intro.Wrap(720)
		helper.addItem(intro, flag=wx.EXPAND | wx.BOTTOM, border=8)

		# Top filter row: Voice, Show filter, Search
		top_sizer = wx.BoxSizer(wx.HORIZONTAL)

		# Translators: Label for voice selector in Dictionary Manager.
		voice_lbl = wx.StaticText(self, label=_("&Voice:"))
		self._voice_choice = wx.Choice(self, choices=[lbl for _vid, lbl in self._voice_choices])
		sel_idx = next(
			(i for i, (vid, _lbl) in enumerate(self._voice_choices) if vid == self._current_voice_id),
			0,
		)
		if self._voice_choices:
			self._voice_choice.SetSelection(sel_idx)
		self._voice_choice.Bind(wx.EVT_CHOICE, self._on_voice_changed)

		# Translators: Label for view filter selector in Dictionary Manager.
		filter_lbl = wx.StaticText(self, label=_("&Show:"))
		self._filter_choice = wx.Choice(
			self,
			choices=[
				# Translators: Filter option showing all dictionary entries.
				_("All"),
				# Translators: Filter option showing only personal user-added/edited entries.
				_("Personal only"),
				# Translators: Filter option showing only disabled entries.
				_("Disabled only"),
			],
		)
		self._filter_choice.SetSelection(FILTER_ALL)
		self._filter_choice.Bind(wx.EVT_CHOICE, self._on_filter_changed)

		# Translators: Label for search input box in Dictionary Manager.
		search_lbl = wx.StaticText(self, label=_("Sea&rch:"))
		self._search_ctrl = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
		self._search_ctrl.Bind(wx.EVT_TEXT, self._on_search_text)
		self._search_ctrl.Bind(wx.EVT_TEXT_ENTER, self._on_search_enter)
		self._search_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_search_key_down)
		self._search_ctrl.Bind(wx.EVT_KILL_FOCUS, self._on_search_kill_focus)

		top_sizer.Add(voice_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
		top_sizer.Add(self._voice_choice, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
		top_sizer.Add(filter_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
		top_sizer.Add(self._filter_choice, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
		top_sizer.Add(search_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
		top_sizer.Add(self._search_ctrl, 1, wx.ALIGN_CENTER_VERTICAL)
		helper.addItem(top_sizer, flag=wx.EXPAND | wx.BOTTOM, border=6)

		# Translators: Label above the virtual list of pronunciation dictionary entries.
		list_lbl = wx.StaticText(self, label=_("Dictionary &list:"))
		helper.addItem(list_lbl)

		self._list = _VirtualDictListCtrl(self, self._all_voice_ids, self._voice_short_names)
		self._list.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda evt: self._update_buttons())
		self._list.Bind(wx.EVT_LIST_ITEM_DESELECTED, lambda evt: self._update_buttons())
		self._list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda evt: self._on_edit(evt))
		self._list.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
		self._list.Bind(wx.EVT_CHAR, self._on_list_char)
		helper.addItem(self._list, proportion=1, flag=wx.EXPAND)

		# Selected entry per-voice status line
		self._detail_text = wx.StaticText(self, label="")
		helper.addItem(self._detail_text, flag=wx.EXPAND | wx.TOP, border=6)

		# Status summary line
		self._status_text = wx.StaticText(self, label="")
		helper.addItem(self._status_text, flag=wx.EXPAND | wx.TOP | wx.BOTTOM, border=4)

		# Action buttons
		btn_sizer = wx.WrapSizer(wx.HORIZONTAL)
		# Translators: Button to add a new personal pronunciation rule.
		self._add_btn = wx.Button(self, label=_("&Add..."))
		self._add_btn.Bind(wx.EVT_BUTTON, self._on_add)
		btn_sizer.Add(self._add_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to edit the selected pronunciation rule locally.
		self._edit_btn = wx.Button(self, label=_("&Edit..."))
		self._edit_btn.Bind(wx.EVT_BUTTON, self._on_edit)
		btn_sizer.Add(self._edit_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to disable the selected entry across all voices so it is spoken literally.
		self._toggle_btn = wx.Button(self, label=_("&Disable"))
		self._toggle_btn.Bind(wx.EVT_BUTTON, self._on_toggle_disable)
		btn_sizer.Add(self._toggle_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to choose which specific voices disable the selected entry.
		self._per_voice_btn = wx.Button(self, label=_("&Per Voice..."))
		self._per_voice_btn.Bind(wx.EVT_BUTTON, self._on_per_voice)
		btn_sizer.Add(self._per_voice_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to remove a user's personal entry or override.
		self._remove_btn = wx.Button(self, label=_("Re&move Personal"))
		self._remove_btn.Bind(wx.EVT_BUTTON, self._on_remove_personal)
		btn_sizer.Add(self._remove_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to download the latest live dictionary from the server.
		self._update_btn = wx.Button(self, label=_("&Update Live"))
		self._update_btn.Bind(wx.EVT_BUTTON, self._on_update_live)
		btn_sizer.Add(self._update_btn, 0, wx.RIGHT | wx.BOTTOM, 6)

		# Translators: Button to close the Dictionary Manager dialog.
		self._close_btn = wx.Button(self, id=wx.ID_CLOSE, label=_("&Close"))
		self._close_btn.Bind(wx.EVT_BUTTON, lambda evt: self.Close())
		btn_sizer.Add(self._close_btn, 0, wx.BOTTOM, 6)

		helper.addItem(btn_sizer, flag=wx.EXPAND)

		main_sizer = wx.BoxSizer(wx.VERTICAL)
		main_sizer.Add(helper.sizer, proportion=1, flag=wx.ALL | wx.EXPAND, border=12)
		self.SetSizer(main_sizer)

	def _safe_enable(self, ctrl: wx.Window, enable: bool) -> None:
		if not enable and wx.Window.FindFocus() is ctrl:
			self._list.SetFocus()
		ctrl.Enable(enable)

	def _selected_index(self) -> int:
		return self._list.GetFirstSelected()

	def _selected_row(self) -> Optional[pronunciation.DictEntryRow]:
		return self._list.get_row(self._selected_index())

	def _select_index(self, idx: int) -> None:
		count = len(self._filtered_rows)
		if count <= 0:
			return
		clamped = max(0, min(count - 1, idx))
		if self._list.GetItemCount() > 0:
			self._list.SetItemState(-1, 0, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED)
		self._list.SetItemState(
			clamped,
			wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
			wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
		)
		self._list.EnsureVisible(clamped)

	def _cancel_announce_timer(self) -> None:
		if self._announce_timer is not None and self._announce_timer.IsRunning():
			self._announce_timer.Stop()
		self._announce_timer = None

	def _reload_rows(self, preserve_key: Optional[str] = None, preserve_index: int = -1) -> None:
		self._all_rows = pronunciation.list_effective_entries(
			self._current_voice_id,
			known_voice_ids=self._all_voice_ids,
		)
		self._search_index = []
		for row in self._all_rows:
			kf = _search_fold(row.key)
			sf = _search_fold(row.spoken)
			self._search_index.append((row, kf, sf, kf.replace(" ", ""), sf.replace(" ", "")))
		self._apply_filter(preserve_key=preserve_key, preserve_index=preserve_index)

	def _apply_filter(self, preserve_key: Optional[str] = None, preserve_index: int = -1) -> None:
		mode = self._filter_choice.GetSelection()
		query = _search_fold(self._search_ctrl.GetValue())
		query_ns = query.replace(" ", "")

		if query:
			scored: List[Tuple[int, int, str, pronunciation.DictEntryRow]] = []
			for row, kf, sf, kns, sns in self._search_index:
				if mode == FILTER_USER and row.source != pronunciation.SOURCE_USER:
					continue
				if mode == FILTER_DISABLED and not (row.disabled_all or row.disabled_voices):
					continue
				if kf == query or kns == query_ns:
					rank = 0
				elif kf.startswith(query) or kns.startswith(query_ns):
					rank = 1
				elif sf == query or sns == query_ns:
					rank = 2
				elif sf.startswith(query) or sns.startswith(query_ns):
					rank = 3
				elif query in kf or query in sf or (query_ns and (query_ns in kns or query_ns in sns)):
					rank = 4
				else:
					continue
				scored.append((rank, len(kf), kf, row))
			scored.sort(key=lambda item: (item[0], item[1], item[2]))
			filtered = [item[3] for item in scored]
		else:
			if mode == FILTER_ALL:
				filtered = list(self._all_rows)
			elif mode == FILTER_USER:
				filtered = [r for r in self._all_rows if r.source == pronunciation.SOURCE_USER]
			else:
				filtered = [r for r in self._all_rows if r.disabled_all or r.disabled_voices]

		self._filtered_rows = filtered
		self._list.set_rows(filtered)

		if filtered:
			if preserve_key:
				match_idx = next((i for i, r in enumerate(filtered) if r.key == preserve_key), -1)
				if match_idx != -1:
					self._select_index(match_idx)
				elif preserve_index >= 0:
					self._select_index(preserve_index)
				else:
					self._select_index(0)
			elif preserve_index >= 0:
				self._select_index(preserve_index)
			else:
				# Always select & focus the first row so Tab/Enter immediately lands on it for screen readers.
				self._select_index(0)

		self._update_status_line()
		self._update_buttons()

	def _update_status_line(self) -> None:
		user_cnt = sum(1 for r in self._all_rows if r.source == pronunciation.SOURCE_USER)
		dis_cnt = sum(1 for r in self._all_rows if r.disabled_all or r.disabled_voices)
		v_ver = liveDictionary.get_cached_version(self._current_voice_id)
		c_ver = liveDictionary.get_cached_version(liveDictionary.COMMON_DICT_ID)
		if v_ver > 0:
			# Translators: Suffix indicating active live dictionary version.
			ver_str = _("Live: v{v} (Common: v{c})").format(v=v_ver, c=c_ver)
		else:
			# Translators: Suffix indicating no live dictionary has been downloaded yet.
			ver_str = _("Built-in dictionary only")
		# Translators: Summary bar showing entry counts in Dictionary Manager.
		txt = _("Showing {shown} of {total} entries (Personal: {user}, Disabled: {disabled}) - {ver}").format(
			shown=len(self._filtered_rows),
			total=len(self._all_rows),
			user=user_cnt,
			disabled=dis_cnt,
			ver=ver_str,
		)
		if liveDictionary.is_raw_literal_mode():
			# Translators: Warning suffix when strict raw literal mode is enabled in Settings.
			txt += " " + _("[Raw literal mode is ON in Settings]")
		elif not liveDictionary.is_dict_enabled():
			# Translators: Warning suffix when built-in and live dictionaries are globally disabled.
			txt += " " + _("[Default dictionary is OFF in Settings]")
		self._status_text.SetLabel(txt)

	def _update_detail_line(self, row: Optional[pronunciation.DictEntryRow]) -> None:
		if row is None:
			self._detail_text.SetLabel("")
			return
		status = _format_voice_status(
			row.disabled_all,
			row.disabled_voices,
			self._all_voice_ids,
			self._voice_short_names,
			verbose=True,
		)
		# Translators: Detail line below the dictionary list showing the selected word's per-voice status.
		self._detail_text.SetLabel(_("Selected: {word} - {status}").format(word=row.display_key, status=status))

	def _update_buttons(self) -> None:
		row = self._selected_row()
		has_row = row is not None
		self._update_detail_line(row)
		self._safe_enable(self._edit_btn, has_row and not self._syncing)
		self._safe_enable(self._toggle_btn, has_row and not self._syncing)
		self._safe_enable(self._per_voice_btn, has_row and not self._syncing)
		any_dis = row is not None and (row.disabled_all or bool(row.disabled_voices))
		if any_dis:
			# Translators: Button label to re-enable a disabled dictionary entry across all voices.
			new_lbl = _("E&nable All")
		else:
			new_lbl = _("&Disable")
		if self._toggle_btn.GetLabel() != new_lbl:
			self._toggle_btn.SetLabel(new_lbl)
			self.Layout()
		can_remove = has_row and row.source == pronunciation.SOURCE_USER and not self._syncing
		self._safe_enable(self._remove_btn, can_remove)
		self._safe_enable(self._add_btn, not self._syncing)
		self._safe_enable(self._update_btn, not self._syncing)

	def _on_voice_changed(self, evt: wx.CommandEvent) -> None:
		idx = self._voice_choice.GetSelection()
		if 0 <= idx < len(self._voice_choices):
			self._current_voice_id = self._voice_choices[idx][0]
			self._reload_rows(preserve_key=None)

	def _on_filter_changed(self, evt: wx.CommandEvent) -> None:
		self._apply_filter(preserve_key=None)

	def _on_search_text(self, evt: wx.CommandEvent) -> None:
		# Filter synchronously (~1 ms with precomputed index) so Tab/Enter never races a timer.
		self._apply_filter(preserve_key=None)
		self._cancel_announce_timer()
		self._announce_timer = wx.CallLater(400, self._announce_search_result)

	def _announce_search_result(self) -> None:
		if not self or self.IsBeingDeleted():
			return
		if wx.Window.FindFocus() is not self._search_ctrl:
			return
		query = _search_fold(self._search_ctrl.GetValue())
		count = len(self._filtered_rows)
		if not query:
			# Translators: Spoken announcement when search box is cleared.
			ui.message(_("Showing {count} entries.").format(count=count))
		elif count == 0:
			# Translators: Spoken announcement when no dictionary entries match the search query.
			ui.message(_("No matching entries found."))
		else:
			first = self._filtered_rows[0]
			# Translators: Spoken announcement summarizing search results and the top match.
			ui.message(
				_("{count} results: {word}, {spoken}").format(
					count=count,
					word=first.display_key,
					spoken=first.spoken,
				)
			)

	def _jump_to_first_result(self) -> None:
		self._cancel_announce_timer()
		if self._filtered_rows:
			self._select_index(0)
			self._list.SetFocus()
		else:
			ui.message(_("No matching entries found."))

	def _on_search_enter(self, evt: wx.CommandEvent) -> None:
		self._apply_filter(preserve_key=None)
		self._jump_to_first_result()

	def _on_search_key_down(self, evt: wx.KeyEvent) -> None:
		if evt.GetKeyCode() == wx.WXK_DOWN and not evt.HasAnyModifiers():
			self._jump_to_first_result()
			return
		evt.Skip()

	def _on_search_kill_focus(self, evt: wx.FocusEvent) -> None:
		self._cancel_announce_timer()
		evt.Skip()

	def _on_list_char(self, evt: wx.KeyEvent) -> None:
		if evt.ControlDown() or evt.AltDown():
			evt.Skip()
			return
		uc = evt.GetUnicodeKey()
		if uc == wx.WXK_NONE or uc < 32:
			evt.Skip()
			return
		ch = _search_fold(chr(uc))
		if not ch or not self._filtered_rows:
			evt.Skip()
			return
		now = time.monotonic()
		if now - self._typeahead_ts > 0.7:
			self._typeahead_buf = ""
		self._typeahead_ts = now
		self._typeahead_buf += ch
		needle = self._typeahead_buf
		for idx, row in enumerate(self._filtered_rows):
			if _search_fold(row.key).startswith(needle):
				self._select_index(idx)
				return
		# Single-letter cycle fallback if multi-letter buffer has no match.
		if len(needle) > 1:
			self._typeahead_buf = ch
			for idx, row in enumerate(self._filtered_rows):
				if _search_fold(row.key).startswith(ch):
					self._select_index(idx)
					return

	def _on_list_key_down(self, evt: wx.KeyEvent) -> None:
		code = evt.GetKeyCode()
		if code == wx.WXK_DELETE:
			row = self._selected_row()
			if row is not None and not self._syncing:
				if row.source == pronunciation.SOURCE_USER and not row.default_spoken:
					self._on_remove_personal(evt)
				else:
					self._on_toggle_disable(evt)
			return
		evt.Skip()

	def _on_add(self, evt: wx.CommandEvent) -> None:
		# Translators: Title of dialog to add a new personal pronunciation rule.
		with _EntryEditDialog(self, title=_("Add Pronunciation Entry")) as dlg:
			if dlg.ShowModal() != wx.ID_OK:
				return
			word, spoken = dlg.get_values()
		try:
			norm = pronunciation.upsert_user_entry(word, spoken)
		except Exception as exc:
			gui.messageBox(str(exc), _("Net Ses TTS Error"), wx.OK | wx.ICON_ERROR, parent=self)
			return
		self._reload_rows(preserve_key=norm)
		# Translators: Spoken confirmation after adding a personal pronunciation entry.
		ui.message(_("Saved: {word}.").format(word=word))

	def _on_edit(self, evt: wx.CommandEvent) -> None:
		idx = self._selected_index()
		row = self._selected_row()
		if row is None or self._syncing:
			return
		lock_word = row.source != pronunciation.SOURCE_USER or bool(row.default_spoken)
		# Translators: Title of dialog to edit an existing pronunciation rule locally.
		with _EntryEditDialog(
			self,
			title=_("Edit Pronunciation Entry"),
			word=row.display_key,
			spoken=row.spoken,
			default_spoken=row.default_spoken,
			lock_word=lock_word,
		) as dlg:
			if dlg.ShowModal() != wx.ID_OK:
				return
			word, spoken = dlg.get_values()
		try:
			norm = pronunciation.upsert_user_entry(word, spoken)
			if not lock_word and norm != row.key:
				pronunciation.delete_user_entry(row.key)
		except Exception as exc:
			gui.messageBox(str(exc), _("Net Ses TTS Error"), wx.OK | wx.ICON_ERROR, parent=self)
			return
		self._reload_rows(preserve_key=norm, preserve_index=idx)
		ui.message(_("Saved: {word}.").format(word=word))

	def _on_toggle_disable(self, evt: wx.CommandEvent) -> None:
		idx = self._selected_index()
		row = self._selected_row()
		if row is None or self._syncing:
			return
		any_dis = row.disabled_all or bool(row.disabled_voices)
		new_disabled = not any_dis
		try:
			pronunciation.set_word_disabled(row.display_key, new_disabled, alias_keys=(row.key,))
		except Exception as exc:
			gui.messageBox(str(exc), _("Net Ses TTS Error"), wx.OK | wx.ICON_ERROR, parent=self)
			return
		self._reload_rows(preserve_key=row.key, preserve_index=idx)
		if new_disabled:
			# Translators: Spoken confirmation when a dictionary entry is disabled across all voices.
			ui.message(_("Disabled in all voices: {word} (will be spoken literally).").format(word=row.display_key))
		else:
			# Translators: Spoken confirmation when a dictionary entry is re-enabled across all voices.
			ui.message(_("Enabled in all voices: {word}.").format(word=row.display_key))

	def _on_per_voice(self, evt: wx.CommandEvent) -> None:
		idx = self._selected_index()
		row = self._selected_row()
		if row is None or self._syncing:
			return
		with _VoiceScopeDialog(
			self,
			word=row.display_key,
			voice_choices=self._voice_choices,
			short_names=self._voice_short_names,
			disabled_all=row.disabled_all,
			disabled_voices=row.disabled_voices,
		) as dlg:
			if dlg.ShowModal() != wx.ID_OK:
				return
			all_flag, vids = dlg.get_result()
		try:
			pronunciation.set_word_disabled_voices(
				row.display_key,
				disabled_voices=vids,
				all_voices=all_flag,
				alias_keys=(row.key,),
				known_voice_ids=self._all_voice_ids,
			)
		except Exception as exc:
			gui.messageBox(str(exc), _("Net Ses TTS Error"), wx.OK | wx.ICON_ERROR, parent=self)
			return
		self._reload_rows(preserve_key=row.key, preserve_index=idx)
		status = _format_voice_status(all_flag, vids, self._all_voice_ids, self._voice_short_names, verbose=True)
		# Translators: Spoken confirmation after updating per-voice disable status for an entry.
		ui.message(_("Saved: {word}. {status}").format(word=row.display_key, status=status))

	def _on_remove_personal(self, evt: wx.CommandEvent) -> None:
		idx = self._selected_index()
		row = self._selected_row()
		if row is None or row.source != pronunciation.SOURCE_USER or self._syncing:
			return
		if row.default_spoken:
			# Translators: Confirmation before removing a personal override and reverting to default.
			prompt = _("Remove your personal override for '{word}' and restore the default pronunciation?").format(
				word=row.display_key
			)
		else:
			# Translators: Confirmation before deleting a user-created dictionary entry.
			prompt = _("Delete your personal entry '{word}'?").format(word=row.display_key)
		if gui.messageBox(prompt, _("Confirm Delete"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, parent=self) != wx.YES:
			return
		pronunciation.delete_user_entry(row.key)
		self._reload_rows(preserve_key=row.key if row.default_spoken else None, preserve_index=idx)
		# Translators: Spoken confirmation after removing a personal entry.
		ui.message(_("Removed personal entry: {word}.").format(word=row.display_key))

	def _on_update_live(self, evt: wx.CommandEvent) -> None:
		if self._syncing:
			return
		self._syncing = True
		self._safe_enable(self._update_btn, False)
		self._update_buttons()
		# Translators: Status message while downloading online pronunciation dictionaries.
		busy_msg = _("Updating live pronunciation dictionaries...")
		self._status_text.SetLabel(busy_msg)
		# Delay announcement slightly so NVDA's focus change off the disabled button does not cancel it.
		wx.CallLater(120, lambda m=busy_msg: ui.message(m) if (self and not self.IsBeingDeleted() and self._syncing) else None)

		def _worker() -> None:
			try:
				# Update common + all installed voices so switching voices never leaves stale dicts behind.
				results = liveDictionary.sync_dictionaries(voice_ids=None, include_common=True)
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
			wx.CallAfter(self._finish_update_live, results)

		threading.Thread(target=_worker, name="NetSesTTSDictSync", daemon=True).start()

	def _finish_update_live(self, results: List[liveDictionary.DictSyncResult]) -> None:
		if not self or self.IsBeingDeleted():
			return
		self._syncing = False
		key = self._selected_row().key if self._selected_row() else None
		idx = self._selected_index()
		self._reload_rows(preserve_key=key, preserve_index=idx)

		errors = [r for r in results if r.error]
		updated = [r for r in results if r.updated and not r.error]
		icon = wx.ICON_INFORMATION
		if errors and not any(not r.error for r in results):
			icon = wx.ICON_ERROR
			# Translators: Spoken error when live dictionary download fails completely.
			msg = _("Could not update live dictionary: {error}").format(error=errors[0].error)
		elif updated:
			v_ver = liveDictionary.get_cached_version(self._current_voice_id)
			c_ver = liveDictionary.get_cached_version(liveDictionary.COMMON_DICT_ID)
			# Translators: Spoken confirmation after live dictionary is updated.
			msg = _("Live dictionary updated (v{ver}).").format(ver=v_ver or c_ver)
			if errors:
				icon = wx.ICON_WARNING
				msg += " " + _("Could not update live dictionary: {error}").format(error=errors[0].error)
		else:
			# Translators: Spoken confirmation when live dictionary is already up to date.
			msg = _("Live dictionary is already up to date.")
		gui.messageBox(msg, _("Net Ses TTS"), wx.OK | icon, parent=self)

	def _on_char_hook(self, evt: wx.KeyEvent) -> None:
		code = evt.GetKeyCode()
		if code == wx.WXK_ESCAPE and not self._syncing:
			self.Close()
			return
		if evt.ControlDown() and not evt.AltDown() and code in (ord("F"), ord("f")):
			self._search_ctrl.SetFocus()
			self._search_ctrl.SelectAll()
			return
		evt.Skip()

	def _on_close(self, evt: wx.CloseEvent) -> None:
		self.Destroy()

	def _on_destroy(self, evt: wx.WindowDestroyEvent) -> None:
		global _active_dialog
		if evt.GetEventObject() is self:
			self._cancel_announce_timer()
			if _active_dialog is self:
				_active_dialog = None
		evt.Skip()
