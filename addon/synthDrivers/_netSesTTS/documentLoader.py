# -*- coding: utf-8 -*-
# Net Ses TTS NVDA Add-on
# Multi-format document loader (TXT, MD, HTML, RTF, DOCX, ODT, EPUB, PDF)
# and atomic reading-position bookmark persistence.

from __future__ import annotations

import json
import logging
import os
import posixpath
import re
import sys
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Dict, List, Optional, Sequence, Tuple

from . import voiceCatalog

SUPPORTED_EXTENSIONS: Tuple[str, ...] = (
	".txt",
	".md",
	".markdown",
	".log",
	".html",
	".htm",
	".xhtml",
	".rtf",
	".docx",
	".odt",
	".epub",
	".pdf",
)

MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_ZIP_ENTRY_BYTES = 32 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 64 * 1024 * 1024
MAX_BOOKMARKS = 200
DEFAULT_MAX_PARAGRAPH_CHARS = 900

_bookmark_lock = threading.Lock()
_vendor_lock = threading.Lock()
_vendor_added = False

_HSPACE_RE = re.compile(r"[ \t\f\v\u00a0]+")
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
_MD_HR_RE = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]+\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_BOLD_ITALIC_RE = re.compile(r"(\*{1,3}|_{1,3})(.+?)\1")
_MD_STRIKE_RE = re.compile(r"~~(.+?)~~")
_MD_QUOTE_RE = re.compile(r"^(?:>\s*)+")

_HTML_SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "svg", "math"})
_HTML_HEADING_TAGS = frozenset({"h1", "h2", "h3"})
_HTML_BLOCK_TAGS = frozenset({
	"p", "div", "li", "tr", "br", "hr", "blockquote", "pre",
	"section", "article", "header", "footer", "main", "aside",
	"dt", "dd", "figcaption", "caption", "address", "nav",
	"h1", "h2", "h3", "h4", "h5", "h6", "title", "td", "th",
})

_RTF_SKIP_DESTS = frozenset({
	"fonttbl", "colortbl", "stylesheet", "info", "pict", "object",
	"header", "headerl", "headerr", "headerf",
	"footer", "footerl", "footerr", "footerf",
	"listtable", "listoverridetable", "revtbl", "rsidtbl",
	"generator", "mmathpr", "datastore", "themedata",
	"colorschememapping", "latentstyles", "fldinst", "xmlnstbl",
	"bkmkstart", "bkmkend", "xe", "tc", "pnseclvl", "aftncn",
	"aftnsep", "aftnsepc", "ftncn", "ftnsep", "ftnsepc",
	"filetbl", "pgdsctbl", "mmath", "datafield",
})

_RTF_CODEPAGES = {
	1250: "cp1250",
	1251: "cp1251",
	1252: "cp1252",
	1253: "cp1253",
	1254: "cp1254",
	1255: "cp1255",
	1256: "cp1256",
	1257: "cp1257",
	1258: "cp1258",
	65001: "utf-8",
	857: "cp857",
	850: "cp850",
}

_DOCX_HEADING_RE = re.compile(r"^(?:heading|baslik|başlık|title|subtitle)\s*[123]?$", re.IGNORECASE)


class DocumentLoadError(Exception):
	"""Raised when a document cannot be opened or contains no readable text."""

	def __init__(self, message: str, code: str = "read_failed") -> None:
		super().__init__(message)
		self.code = code


@dataclass
class DocumentData:
	title: str
	source_path: str = ""
	paragraphs: List[str] = field(default_factory=list)
	chapters: List[Tuple[str, int]] = field(default_factory=list)
	warning: str = ""


def _clean_line(text: str) -> str:
	if not text:
		return ""
	cleaned = text.replace("\x00", "").replace("\u00ad", "")
	cleaned = _HSPACE_RE.sub(" ", cleaned)
	return cleaned.strip()


def _split_long_paragraph(para: str, max_chars: int) -> List[str]:
	if max_chars <= 0 or len(para) <= max_chars:
		return [para] if para else []
	chunks: List[str] = []
	remaining = para
	min_sentence_cut = max(40, int(max_chars * 0.4))
	min_space_cut = max(20, int(max_chars * 0.3))

	while len(remaining) > max_chars:
		window = remaining[: max_chars + 1]
		cut = -1

		# 1. Prefer sentence boundary (. ! ? : ; …) followed by whitespace.
		for i in range(len(window) - 1, min_sentence_cut - 1, -1):
			ch = window[i - 1]
			if ch in ".!?:;…" and window[i].isspace():
				cut = i
				break

		# 2. Fallback to comma/semicolon followed by whitespace.
		if cut < 0:
			for i in range(len(window) - 1, min_sentence_cut - 1, -1):
				if window[i - 1] in ",;–—" and window[i].isspace():
					cut = i
					break

		# 3. Fallback to any whitespace.
		if cut < 0:
			for i in range(len(window) - 1, min_space_cut - 1, -1):
				if window[i].isspace():
					cut = i
					break

		# 4. Hard cut for unbroken tokens (e.g. very long URLs).
		if cut < 0:
			cut = max_chars

		part = remaining[:cut].strip()
		if part:
			chunks.append(part)
		remaining = remaining[cut:].strip()

	if remaining:
		chunks.append(remaining)
	return chunks


def split_paragraphs(raw_text: str, max_chars: int = DEFAULT_MAX_PARAGRAPH_CHARS) -> List[str]:
	"""Split raw text into cleaned, speech-sized non-empty paragraphs."""
	if not raw_text:
		return []
	normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").replace("\u00ad", "")
	result: List[str] = []
	for line in normalized.split("\n"):
		cleaned = _clean_line(line)
		if not cleaned:
			continue
		result.extend(_split_long_paragraph(cleaned, max_chars))
	return result


def load_text(
	raw_text: str,
	title: str = "",
	source_path: str = "",
	max_chars: int = DEFAULT_MAX_PARAGRAPH_CHARS,
) -> DocumentData:
	"""Build a DocumentData instance from plain text (e.g. clipboard or editor)."""
	paragraphs = split_paragraphs(raw_text, max_chars=max_chars)
	if not paragraphs:
		raise DocumentLoadError("No readable text found.", code="empty")
	return DocumentData(title=title.strip(), source_path=source_path, paragraphs=paragraphs, chapters=[])


def _decode_bytes(data: bytes) -> str:
	if not data:
		return ""
	if data.startswith(b"\xef\xbb\xbf"):
		return data[3:].decode("utf-8", errors="replace")
	if data.startswith((b"\xff\xfe", b"\xfe\xff")):
		return data.decode("utf-16", errors="replace")
	for enc in ("utf-8", "cp1254", "iso-8859-9"):
		try:
			return data.decode(enc)
		except UnicodeDecodeError:
			continue
	return data.decode("utf-8", errors="replace")


def _strip_markdown_inline(line: str) -> str:
	text = _MD_IMAGE_RE.sub(lambda m: m.group(1) or "", line)
	text = _MD_LINK_RE.sub(r"\1", text)
	text = _MD_INLINE_CODE_RE.sub(r"\1", text)
	text = _MD_STRIKE_RE.sub(r"\1", text)
	for _ in range(3):
		updated = _MD_BOLD_ITALIC_RE.sub(r"\2", text)
		if updated == text:
			break
		text = updated
	return text


def _load_txt(path: str, is_markdown: bool, max_chars: int) -> DocumentData:
	with open(path, "rb") as f:
		raw = f.read(MAX_FILE_BYTES + 1)
	if len(raw) > MAX_FILE_BYTES:
		raise DocumentLoadError("File exceeds maximum supported size.", code="too_large")
	text = _decode_bytes(raw)
	title = os.path.splitext(os.path.basename(path))[0]
	if not is_markdown:
		return load_text(text, title=title, source_path=path, max_chars=max_chars)

	paragraphs: List[str] = []
	chapters: List[Tuple[str, int]] = []
	in_code = False
	first_h1 = ""
	for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
		stripped = raw_line.strip()
		if stripped.startswith(("```", "~~~")):
			in_code = not in_code
			continue
		if in_code:
			cleaned = _clean_line(raw_line)
			if cleaned:
				paragraphs.extend(_split_long_paragraph(cleaned, max_chars))
			continue
		if not stripped or _MD_HR_RE.match(stripped):
			continue
		m = _MD_HEADING_RE.match(stripped)
		if m:
			level = len(m.group(1))
			heading = _clean_line(_strip_markdown_inline(m.group(2)))
			if heading:
				if level <= 3:
					chapters.append((heading[:120], len(paragraphs)))
				if level == 1 and not first_h1:
					first_h1 = heading[:120]
				paragraphs.extend(_split_long_paragraph(heading, max_chars))
			continue
		line = _MD_QUOTE_RE.sub("", stripped)
		line = _clean_line(_strip_markdown_inline(line))
		if line:
			paragraphs.extend(_split_long_paragraph(line, max_chars))

	if not paragraphs:
		raise DocumentLoadError("No readable text found.", code="empty")
	return DocumentData(title=first_h1 or title, source_path=path, paragraphs=paragraphs, chapters=chapters)


class _HtmlTextExtractor(HTMLParser):
	def __init__(self, max_chars: int = DEFAULT_MAX_PARAGRAPH_CHARS) -> None:
		super().__init__(convert_charrefs=True)
		self._max_chars = max_chars
		self._skip_depth = 0
		self._in_title = False
		self._title_parts: List[str] = []
		self._heading_tag: Optional[str] = None
		self._buf: List[str] = []
		self.paragraphs: List[str] = []
		self.chapters: List[Tuple[str, int]] = []

	@property
	def title(self) -> str:
		return _clean_line("".join(self._title_parts))

	def _flush(self, as_heading: bool = False) -> None:
		if not self._buf:
			return
		raw = "".join(self._buf)
		self._buf.clear()
		cleaned = _clean_line(raw)
		if not cleaned:
			return
		start_idx = len(self.paragraphs)
		if as_heading:
			self.chapters.append((cleaned[:120], start_idx))
		self.paragraphs.extend(_split_long_paragraph(cleaned, self._max_chars))

	def handle_starttag(self, tag: str, attrs) -> None:
		t = tag.lower()
		if t in _HTML_SKIP_TAGS:
			self._skip_depth += 1
			return
		if self._skip_depth > 0:
			return
		if t == "title":
			self._in_title = True
			return
		if t in _HTML_BLOCK_TAGS:
			self._flush(as_heading=self._heading_tag is not None)
		if t in _HTML_HEADING_TAGS:
			self._heading_tag = t

	def handle_endtag(self, tag: str) -> None:
		t = tag.lower()
		if t in _HTML_SKIP_TAGS:
			if self._skip_depth > 0:
				self._skip_depth -= 1
			return
		if self._skip_depth > 0:
			return
		if t == "title":
			self._in_title = False
			return
		if t in _HTML_HEADING_TAGS and self._heading_tag == t:
			self._flush(as_heading=True)
			self._heading_tag = None
			return
		if t in _HTML_BLOCK_TAGS:
			self._flush(as_heading=False)

	def handle_data(self, data: str) -> None:
		if not data or self._skip_depth > 0:
			return
		if self._in_title:
			self._title_parts.append(data)
			return
		self._buf.append(data)

	def close(self) -> None:
		super().close()
		self._flush(as_heading=self._heading_tag is not None)


def _parse_html_bytes(data: bytes, max_chars: int) -> _HtmlTextExtractor:
	extractor = _HtmlTextExtractor(max_chars=max_chars)
	extractor.feed(_decode_bytes(data))
	extractor.close()
	return extractor


def _load_html(path: str, max_chars: int) -> DocumentData:
	with open(path, "rb") as f:
		raw = f.read(MAX_FILE_BYTES + 1)
	if len(raw) > MAX_FILE_BYTES:
		raise DocumentLoadError("File exceeds maximum supported size.", code="too_large")
	ext = _parse_html_bytes(raw, max_chars=max_chars)
	if not ext.paragraphs:
		raise DocumentLoadError("No readable text found.", code="empty")
	title = ext.title or os.path.splitext(os.path.basename(path))[0]
	return DocumentData(title=title, source_path=path, paragraphs=ext.paragraphs, chapters=ext.chapters)


def _strip_rtf_bytes(data: bytes) -> str:
	"""Pure-Python RTF text extractor with CP1254 Turkish and \\uN Unicode support."""
	out: List[str] = []
	hex_buf = bytearray()
	encoding = "cp1254"
	# Each stack frame: [skip_group: bool, uc_skip_count: int]
	stack: List[List[object]] = [[False, 1]]
	ignorable = False
	skip_chars = 0
	n = len(data)
	i = 0

	def flush_hex() -> None:
		if hex_buf:
			if not stack[-1][0]:
				out.append(hex_buf.decode(encoding, errors="replace"))
			hex_buf.clear()

	while i < n:
		b = data[i]
		if b == 0x7B:  # '{'
			flush_hex()
			cur = stack[-1]
			stack.append([bool(cur[0]), int(cur[1])])
			ignorable = False
			i += 1
			continue
		if b == 0x7D:  # '}'
			flush_hex()
			if len(stack) > 1:
				stack.pop()
			ignorable = False
			skip_chars = 0
			i += 1
			continue
		if b in (0x0D, 0x0A):
			i += 1
			continue
		if b == 0x5C:  # '\'
			i += 1
			if i >= n:
				break
			ch = data[i]
			if ch == 0x2A:  # '\*' ignorable destination marker
				flush_hex()
				ignorable = True
				i += 1
				continue
			if ch == 0x27:  # "\'hh" hex-encoded ANSI byte
				if i + 2 < n:
					hex_str = data[i + 1 : i + 3]
					try:
						val = int(hex_str, 16)
					except ValueError:
						val = -1
					i += 3
					if skip_chars > 0:
						skip_chars -= 1
					elif val >= 0 and not stack[-1][0]:
						hex_buf.append(val)
					continue
				i += 1
				continue
			flush_hex()
			if ch in (0x5C, 0x7B, 0x7D):  # \\ \{ \}
				if skip_chars > 0:
					skip_chars -= 1
				elif not stack[-1][0]:
					out.append(chr(ch))
				i += 1
				continue
			if ch == 0x7E:  # \~ non-breaking space
				if not stack[-1][0]:
					out.append(" ")
				i += 1
				continue
			if ch == 0x5F:  # \_ non-breaking hyphen
				if not stack[-1][0]:
					out.append("-")
				i += 1
				continue
			if ch == 0x2D:  # \- optional hyphen
				i += 1
				continue
			if ch in (0x0D, 0x0A):  # \<newline> equals \par
				if not stack[-1][0]:
					out.append("\n")
				i += 1
				continue
			if not (65 <= ch <= 90 or 97 <= ch <= 122):
				# Other control symbol
				i += 1
				continue

			# Read ASCII control word
			w_start = i
			while i < n and (65 <= data[i] <= 90 or 97 <= data[i] <= 122):
				i += 1
			word = data[w_start:i].decode("ascii", errors="ignore").lower()

			# Optional signed integer parameter
			param: Optional[int] = None
			if i < n and (data[i] == 0x2D or 48 <= data[i] <= 57):
				p_start = i
				if data[i] == 0x2D:
					i += 1
				while i < n and 48 <= data[i] <= 57:
					i += 1
				try:
					param = int(data[p_start:i].decode("ascii"))
				except ValueError:
					param = None

			# A single trailing space delimits the control word and is consumed
			if i < n and data[i] == 0x20:
				i += 1

			if word == "ansicpg" and param is not None:
				encoding = _RTF_CODEPAGES.get(param, f"cp{param}")
				try:
					b" ".decode(encoding)
				except LookupError:
					encoding = "cp1254"
			elif word == "uc" and param is not None:
				stack[-1][1] = max(0, param)
			elif ignorable or word in _RTF_SKIP_DESTS:
				stack[-1][0] = True
				ignorable = False
			elif not stack[-1][0]:
				if word == "u" and param is not None:
					cp = param if param >= 0 else param + 65536
					if 0 <= cp <= 0x10FFFF:
						out.append(chr(cp))
					skip_chars = int(stack[-1][1])
				elif word in ("par", "line", "row", "page"):
					out.append("\n")
				elif word in ("tab", "cell"):
					out.append(" ")
				elif word == "emdash":
					out.append("—")
				elif word == "endash":
					out.append("–")
				elif word in ("lquote", "rquote"):
					out.append("'")
				elif word in ("ldblquote", "rdblquote"):
					out.append('"')
				elif word == "bullet":
					out.append("• ")
			ignorable = False
			continue

		if skip_chars > 0:
			flush_hex()
			skip_chars -= 1
		elif not stack[-1][0]:
			if b < 128:
				flush_hex()
				out.append(chr(b))
			else:
				hex_buf.append(b)
		else:
			flush_hex()
		i += 1

	flush_hex()
	return "".join(out)


def _load_rtf(path: str, max_chars: int) -> DocumentData:
	with open(path, "rb") as f:
		raw = f.read(MAX_FILE_BYTES + 1)
	if len(raw) > MAX_FILE_BYTES:
		raise DocumentLoadError("File exceeds maximum supported size.", code="too_large")
	text = _strip_rtf_bytes(raw)
	title = os.path.splitext(os.path.basename(path))[0]
	return load_text(text, title=title, source_path=path, max_chars=max_chars)


def _is_safe_zip_path(name: str) -> bool:
	if not name or name.startswith(("/", "\\")):
		return False
	if ":" in name.split("/", 1)[0]:
		return False
	norm = name.replace("\\", "/")
	return ".." not in norm.split("/")


def _read_zip_member(zf: zipfile.ZipFile, member_name: str, budget: List[int]) -> bytes:
	if not _is_safe_zip_path(member_name):
		raise DocumentLoadError(f"Unsafe archive member path: {member_name}", code="invalid_archive")
	try:
		info = zf.getinfo(member_name)
	except KeyError as exc:
		raise DocumentLoadError(f"Missing archive entry: {member_name}", code="invalid_archive") from exc
	if info.file_size > MAX_ZIP_ENTRY_BYTES or info.file_size > budget[0]:
		raise DocumentLoadError("Archive entry exceeds safe size limit.", code="too_large")
	limit = min(MAX_ZIP_ENTRY_BYTES, budget[0])
	with zf.open(info, "r") as stream:
		data = stream.read(limit + 1)
	if len(data) > limit:
		raise DocumentLoadError("Archive entry exceeds safe size limit.", code="too_large")
	budget[0] -= len(data)
	return data


def _local_name(tag: str) -> str:
	if "}" in tag:
		return tag.rsplit("}", 1)[1]
	return tag


def _extract_dc_title(xml_bytes: bytes) -> str:
	try:
		root = ET.fromstring(xml_bytes)
	except ET.ParseError:
		return ""
	for elem in root.iter():
		if _local_name(elem.tag) == "title" and elem.text:
			cleaned = _clean_line(elem.text)
			if cleaned:
				return cleaned[:160]
	return ""


def _load_docx(path: str, max_chars: int) -> DocumentData:
	budget = [MAX_ZIP_TOTAL_BYTES]
	try:
		with zipfile.ZipFile(path, "r") as zf:
			names = set(zf.namelist())
			if "word/document.xml" not in names:
				raise DocumentLoadError("Invalid DOCX file.", code="invalid_archive")
			title = ""
			if "docProps/core.xml" in names:
				try:
					title = _extract_dc_title(_read_zip_member(zf, "docProps/core.xml", budget))
				except DocumentLoadError:
					title = ""
			doc_bytes = _read_zip_member(zf, "word/document.xml", budget)
	except (zipfile.BadZipFile, OSError) as exc:
		raise DocumentLoadError(f"Could not open DOCX archive: {exc}", code="invalid_archive") from exc

	try:
		root = ET.fromstring(doc_bytes)
	except ET.ParseError as exc:
		raise DocumentLoadError(f"Invalid DOCX XML: {exc}", code="invalid_archive") from exc

	paragraphs: List[str] = []
	chapters: List[Tuple[str, int]] = []

	for elem in root.iter():
		if _local_name(elem.tag) != "p":
			continue
		is_heading = False
		parts: List[str] = []

		def _walk(node: ET.Element) -> None:
			nonlocal is_heading
			lname = _local_name(node.tag)
			if node is not elem and lname == "p":
				return
			if lname in ("instrText", "delText", "deleted", "moveFrom"):
				return
			if lname == "pStyle":
				for k, v in node.attrib.items():
					if _local_name(k) == "val" and v and _DOCX_HEADING_RE.match(v.strip()):
						is_heading = True
			elif lname == "t" and node.text:
				parts.append(node.text)
			elif lname == "tab":
				parts.append(" ")
			elif lname in ("br", "cr"):
				parts.append("\n")
			for child in node:
				_walk(child)

		_walk(elem)
		raw_para = "".join(parts)
		if not raw_para.strip():
			continue
		sub_paras = split_paragraphs(raw_para, max_chars=max_chars)
		if not sub_paras:
			continue
		if is_heading:
			chapters.append((sub_paras[0][:120], len(paragraphs)))
		paragraphs.extend(sub_paras)

	if not paragraphs:
		raise DocumentLoadError("No readable text found.", code="empty")
	return DocumentData(
		title=title or os.path.splitext(os.path.basename(path))[0],
		source_path=path,
		paragraphs=paragraphs,
		chapters=chapters,
	)


def _load_odt(path: str, max_chars: int) -> DocumentData:
	budget = [MAX_ZIP_TOTAL_BYTES]
	try:
		with zipfile.ZipFile(path, "r") as zf:
			names = set(zf.namelist())
			if "content.xml" not in names:
				raise DocumentLoadError("Invalid ODT file.", code="invalid_archive")
			title = ""
			if "meta.xml" in names:
				try:
					title = _extract_dc_title(_read_zip_member(zf, "meta.xml", budget))
				except DocumentLoadError:
					title = ""
			content_bytes = _read_zip_member(zf, "content.xml", budget)
	except (zipfile.BadZipFile, OSError) as exc:
		raise DocumentLoadError(f"Could not open ODT archive: {exc}", code="invalid_archive") from exc

	try:
		root = ET.fromstring(content_bytes)
	except ET.ParseError as exc:
		raise DocumentLoadError(f"Invalid ODT XML: {exc}", code="invalid_archive") from exc

	paragraphs: List[str] = []
	chapters: List[Tuple[str, int]] = []

	def _collect_odt_text(node: ET.Element, out: List[str], root_elem: ET.Element) -> None:
		lname = _local_name(node.tag)
		if node is not root_elem and lname in ("p", "h"):
			return
		if lname == "s":
			count = 1
			for k, v in node.attrib.items():
				if _local_name(k) == "c":
					try:
						count = max(1, min(64, int(v)))
					except ValueError:
						count = 1
			out.append(" " * count)
			return
		if lname == "tab":
			out.append(" ")
			return
		if lname == "line-break":
			out.append("\n")
			return
		if node.text:
			out.append(node.text)
		for child in node:
			_collect_odt_text(child, out, root_elem)
			if child.tail:
				out.append(child.tail)

	for elem in root.iter():
		lname = _local_name(elem.tag)
		if lname not in ("p", "h"):
			continue
		parts: List[str] = []
		_collect_odt_text(elem, parts, elem)
		sub_paras = split_paragraphs("".join(parts), max_chars=max_chars)
		if not sub_paras:
			continue
		if lname == "h":
			level = 1
			for k, v in elem.attrib.items():
				if _local_name(k) == "outline-level":
					try:
						level = int(v)
					except ValueError:
						level = 1
			if level <= 3:
				chapters.append((sub_paras[0][:120], len(paragraphs)))
		paragraphs.extend(sub_paras)

	if not paragraphs:
		raise DocumentLoadError("No readable text found.", code="empty")
	return DocumentData(
		title=title or os.path.splitext(os.path.basename(path))[0],
		source_path=path,
		paragraphs=paragraphs,
		chapters=chapters,
	)


def _load_epub(path: str, chapter_label: str, max_chars: int) -> DocumentData:
	budget = [MAX_ZIP_TOTAL_BYTES]
	paragraphs: List[str] = []
	chapters: List[Tuple[str, int]] = []
	title = ""

	try:
		with zipfile.ZipFile(path, "r") as zf:
			names = set(zf.namelist())
			if "META-INF/container.xml" not in names:
				raise DocumentLoadError("Invalid EPUB file.", code="invalid_archive")
			container_root = ET.fromstring(_read_zip_member(zf, "META-INF/container.xml", budget))
			opf_path = ""
			for elem in container_root.iter():
				if _local_name(elem.tag) == "rootfile":
					opf_path = elem.attrib.get("full-path", "").strip()
					if opf_path:
						break
			if not opf_path or opf_path not in names:
				raise DocumentLoadError("Invalid EPUB package path.", code="invalid_archive")

			opf_bytes = _read_zip_member(zf, opf_path, budget)
			title = _extract_dc_title(opf_bytes)
			opf_root = ET.fromstring(opf_bytes)
			opf_dir = posixpath.dirname(opf_path)

			manifest: Dict[str, Tuple[str, str]] = {}
			spine_ids: List[str] = []
			for elem in opf_root.iter():
				lname = _local_name(elem.tag)
				if lname == "item":
					iid = elem.attrib.get("id", "")
					href = elem.attrib.get("href", "")
					mtype = elem.attrib.get("media-type", "")
					if iid and href:
						manifest[iid] = (href, mtype)
				elif lname == "itemref":
					idref = elem.attrib.get("idref", "")
					if idref:
						spine_ids.append(idref)

			if not spine_ids:
				raise DocumentLoadError("EPUB spine is empty.", code="empty")

			chapter_num = 0
			for idref in spine_ids:
				entry = manifest.get(idref)
				if not entry:
					continue
				href, mtype = entry
				clean_href = urllib.parse.unquote(href.split("#", 1)[0])
				if mtype and "html" not in mtype.lower() and not clean_href.lower().endswith((".xhtml", ".html", ".htm")):
					continue
				joined = posixpath.normpath(posixpath.join(opf_dir, clean_href)) if opf_dir else posixpath.normpath(clean_href)
				if joined not in names:
					continue
				item_bytes = _read_zip_member(zf, joined, budget)
				ext = _parse_html_bytes(item_bytes, max_chars=max_chars)
				if not ext.paragraphs:
					continue
				chapter_num += 1
				base_idx = len(paragraphs)
				paragraphs.extend(ext.paragraphs)
				if ext.chapters:
					for ch_title, ch_off in ext.chapters:
						chapters.append((ch_title, base_idx + ch_off))
				elif len(spine_ids) > 1:
					label = ext.title or f"{chapter_label} {chapter_num}"
					chapters.append((label[:120], base_idx))
	except DocumentLoadError:
		raise
	except (zipfile.BadZipFile, ET.ParseError, OSError) as exc:
		raise DocumentLoadError(f"Could not open EPUB file: {exc}", code="invalid_archive") from exc

	if not paragraphs:
		raise DocumentLoadError("No readable text found.", code="empty")
	return DocumentData(
		title=title or os.path.splitext(os.path.basename(path))[0],
		source_path=path,
		paragraphs=paragraphs,
		chapters=chapters,
	)


def _import_pypdf_reader():
	global _vendor_added
	with _vendor_lock:
		if not _vendor_added:
			vendor_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_vendor")
			if os.path.isdir(vendor_dir) and vendor_dir not in sys.path:
				sys.path.insert(0, vendor_dir)
			_vendor_added = True
	logging.getLogger("pypdf").setLevel(logging.ERROR)
	from pypdf import PdfReader
	from pypdf import errors as pypdf_errors

	return PdfReader, pypdf_errors


def _load_pdf(path: str, page_label: str, max_chars: int) -> DocumentData:
	try:
		PdfReader, pypdf_errors = _import_pypdf_reader()
	except Exception as exc:
		raise DocumentLoadError(f"PDF reader module is unavailable: {exc}", code="read_failed") from exc

	try:
		reader = PdfReader(path, strict=False)
	except Exception as exc:
		raise DocumentLoadError(f"Could not open PDF file: {exc}", code="read_failed") from exc

	if reader.is_encrypted:
		try:
			decrypted = reader.decrypt("")
		except (pypdf_errors.DependencyError, pypdf_errors.FileNotDecryptedError, Exception) as exc:
			raise DocumentLoadError("PDF file is password-protected or encrypted.", code="pdf_encrypted") from exc
		if not decrypted:
			raise DocumentLoadError("PDF file is password-protected.", code="pdf_encrypted")

	title = ""
	try:
		meta = reader.metadata
		if meta and getattr(meta, "title", None):
			title = _clean_line(str(meta.title))[:160]
	except Exception:
		title = ""

	try:
		pages = list(reader.pages)
	except Exception as exc:
		raise DocumentLoadError(f"Could not read PDF pages: {exc}", code="read_failed") from exc

	paragraphs: List[str] = []
	chapters: List[Tuple[str, int]] = []
	total_pages = len(pages)

	for page_num, page in enumerate(pages, start=1):
		try:
			page_text = page.extract_text() or ""
		except (pypdf_errors.DependencyError, pypdf_errors.FileNotDecryptedError) as exc:
			raise DocumentLoadError("PDF file is password-protected or encrypted.", code="pdf_encrypted") from exc
		except Exception:
			continue
		page_paras = split_paragraphs(page_text, max_chars=max_chars)
		if not page_paras:
			continue
		if total_pages > 1:
			chapters.append((f"{page_label} {page_num}", len(paragraphs)))
		paragraphs.extend(page_paras)

	if not paragraphs:
		if total_pages > 0:
			raise DocumentLoadError("PDF contains no selectable text (likely scanned images).", code="pdf_scanned")
		raise DocumentLoadError("No readable text found.", code="empty")

	return DocumentData(
		title=title or os.path.splitext(os.path.basename(path))[0],
		source_path=path,
		paragraphs=paragraphs,
		chapters=chapters,
	)


def load_document(
	path: str,
	page_label: str = "Page",
	chapter_label: str = "Chapter",
	max_chars: int = DEFAULT_MAX_PARAGRAPH_CHARS,
) -> DocumentData:
	"""Load a supported document file into cleaned paragraphs and optional chapter markers."""
	if not path or not os.path.isfile(path):
		raise DocumentLoadError("File not found.", code="not_found")
	ext = os.path.splitext(path)[1].lower()
	if ext == ".doc":
		raise DocumentLoadError("Legacy .doc format is not supported; save as .docx.", code="legacy_doc")
	if ext not in SUPPORTED_EXTENSIONS:
		raise DocumentLoadError(f"Unsupported file format: {ext}", code="unsupported")
	try:
		size = os.path.getsize(path)
	except OSError as exc:
		raise DocumentLoadError(f"Cannot inspect file: {exc}", code="read_failed") from exc
	if size > MAX_FILE_BYTES:
		raise DocumentLoadError("File exceeds maximum supported size.", code="too_large")
	if size == 0:
		raise DocumentLoadError("File is empty.", code="empty")

	try:
		if ext in (".txt", ".log"):
			return _load_txt(path, is_markdown=False, max_chars=max_chars)
		if ext in (".md", ".markdown"):
			return _load_txt(path, is_markdown=True, max_chars=max_chars)
		if ext in (".html", ".htm", ".xhtml"):
			return _load_html(path, max_chars=max_chars)
		if ext == ".rtf":
			return _load_rtf(path, max_chars=max_chars)
		if ext == ".docx":
			return _load_docx(path, max_chars=max_chars)
		if ext == ".odt":
			return _load_odt(path, max_chars=max_chars)
		if ext == ".epub":
			return _load_epub(path, chapter_label=chapter_label, max_chars=max_chars)
		if ext == ".pdf":
			return _load_pdf(path, page_label=page_label, max_chars=max_chars)
	except DocumentLoadError:
		raise
	except OSError as exc:
		raise DocumentLoadError(f"Failed to read file: {exc}", code="read_failed") from exc

	raise DocumentLoadError(f"Unsupported file format: {ext}", code="unsupported")


def _get_bookmarks_path() -> str:
	return os.path.join(voiceCatalog.get_data_dir(), "reader_bookmarks.json")


def _bookmark_key(path: str) -> str:
	return os.path.normcase(os.path.abspath(path))


def _load_bookmarks_unlocked() -> Dict[str, Dict[str, object]]:
	bm_path = _get_bookmarks_path()
	if not os.path.isfile(bm_path):
		return {}
	try:
		with open(bm_path, "r", encoding="utf-8-sig") as f:
			data = json.load(f)
		if isinstance(data, dict):
			return {str(k): v for k, v in data.items() if isinstance(v, dict)}
	except Exception:
		pass
	return {}


def _save_bookmarks_unlocked(data: Dict[str, Dict[str, object]]) -> None:
	bm_path = _get_bookmarks_path()
	os.makedirs(os.path.dirname(bm_path), exist_ok=True)
	if len(data) > MAX_BOOKMARKS:
		ordered = sorted(
			data.items(),
			key=lambda kv: float(kv[1].get("updatedAt", 0) or 0),
			reverse=True,
		)[:MAX_BOOKMARKS]
		data = dict(ordered)
	tmp_path = bm_path + ".tmp"
	with open(tmp_path, "w", encoding="utf-8") as f:
		json.dump(data, f, indent=2, ensure_ascii=False)
	os.replace(tmp_path, bm_path)


def get_bookmark(path: str) -> Optional[int]:
	"""Return saved 0-based paragraph index for a file path, or None."""
	if not path:
		return None
	key = _bookmark_key(path)
	with _bookmark_lock:
		entry = _load_bookmarks_unlocked().get(key)
	if not entry:
		return None
	try:
		idx = int(entry.get("paragraph", -1))
	except (TypeError, ValueError):
		return None
	return idx if idx >= 0 else None


def save_bookmark(path: str, paragraph_index: int, title: str = "") -> None:
	"""Persist the current 0-based paragraph index for a document."""
	if not path:
		return
	idx = max(0, int(paragraph_index))
	key = _bookmark_key(path)
	with _bookmark_lock:
		data = _load_bookmarks_unlocked()
		data[key] = {
			"paragraph": idx,
			"title": (title or os.path.basename(path))[:160],
			"updatedAt": time.time(),
		}
		_save_bookmarks_unlocked(data)


def clear_bookmark(path: str) -> None:
	"""Remove any saved reading bookmark for a document."""
	if not path:
		return
	key = _bookmark_key(path)
	with _bookmark_lock:
		data = _load_bookmarks_unlocked()
		if key in data:
			del data[key]
			_save_bookmarks_unlocked(data)
