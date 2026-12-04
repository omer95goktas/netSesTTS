# -*- coding: utf-8 -*-
# Build customizations for Net Ses TTS NVDA Add-on (NVDA Add-on Template compatible).

def _(arg):
	return arg


addon_info = {
	# add-on Name/identifier, internal for NVDA
	"addon_name": "netSesTTS",
	# Add-on summary/title, usually the user visible name of the add-on
	# Translators: Summary/title for this add-on to be shown on installation and add-on information found in Add-on Store.
	"addon_summary": _("Net Ses TTS"),
	# Add-on description
	# Translators: Long description to be shown for this add-on on add-on information from add-on store.
	"addon_description": _(
		"""Turkish speech synthesizer add-on for NVDA powered by the native x86/x64 NetOkur synthesis engine for classic Sestek Turkish voices (Gül, Gül HD Premium, Levent, Sinan, and Ersin).
Voices are not bundled inside the add-on package; download and manage them on demand via NVDA Menu -> Tools -> Net Ses TTS Voice Manager.
Distributed free of charge for non-commercial accessibility use with Sestek voice permission (see SESTEK_LICENSE_NOTICE.md)."""
	),
	# version
	"addon_version": "1.0.0",
	# Author(s)
	"addon_author": "Ömer Göktaş <mail@omergoktas.net>",
	# URL for the add-on documentation support
	"addon_url": "https://github.com/omer95goktas/netSesTTS",
	# URL for the add-on repository where the source code can be found
	"addon_sourceURL": "https://github.com/omer95goktas/netSesTTS",
	# Documentation file name
	"addon_docFileName": "readme.html",
	# Minimum NVDA version supported (e.g. "2024.1.0")
	"addon_minimumNVDAVersion": "2024.1",
	# Last NVDA version supported/tested
	"addon_lastTestedNVDAVersion": "2026.3",
	# Add-on update channel (default is None, denoting stable releases)
	"addon_updateChannel": None,
	# Add-on license such as GPL 2
	"addon_license": "GPL v2",
	# URL for the license document the ad-on is licensed under
	"addon_licenseURL": "https://github.com/omer95goktas/netSesTTS/blob/main/SESTEK_LICENSE_NOTICE.md",
	# Changelog for version 1.0.0
	"addon_changelog": _(
		"""Initial stable release (1.0.0):
- Native 32-bit (x86) and 64-bit (x64) NetOkur synthesis engine support for NVDA 2024.1 - 2026.3+.
- Supports classic Sestek Turkish voices: Gül (16 kHz), Gül HD Premium (3.0), Levent (16 kHz), Sinan, and Ersin (16 kHz).
- Built-in accessible Voice Manager with on-demand download, SHA-256 verification, cancellation, and deletion.
- Built-in Turkish pronunciation lexicon for common foreign, app, and technology words (YouTube, WhatsApp, Google, Windows, etc.).
- Full NVDA speech settings (Voice, Rate, Rate Boost up to 400%, Pitch, Volume) and Say All index callbacks."""
	),
	# Turkish summary/description/changelog for locale/tr/manifest.ini
	"addon_summary_tr": "Net Ses TTS",
	"addon_description_tr": (
		"Klasik Sestek Türkçe seslerini (Gül, Gül HD Premium, Levent, Sinan ve Ersin) "
		"yerel 32-bit ve 64-bit NetOkur sentez motoruyla doğrudan NVDA'da çalıştıran Türkçe konuşma sentezleyici eklentisi. "
		"Ses dosyaları eklenti paketine gömülü değildir; NVDA Menüsü > Araçlar > Net Ses TTS Ses Yöneticisi üzerinden indirilebilir ve yönetilebilir. "
		"Görme engelli kullanıcılar için ücretsiz ve ticari olmayan erişilebilirlik kullanımı amacıyla sunulmaktadır (bkz. SESTEK_LICENSE_NOTICE.md)."
	),
	"addon_changelog_tr": (
		"İlk kararlı sürüm (1.0.0):\n"
		"- NVDA 2024.1 - 2026.3+ için yerel 32-bit (x86) ve 64-bit (x64) NetOkur sentez motoru desteği.\n"
		"- Klasik Sestek Türkçe ses desteği: Gül (16 kHz), Gül HD Premium (3.0), Levent (16 kHz), Sinan ve Ersin (16 kHz).\n"
		"- Erişilebilir Ses Yöneticisi: çevrimiçi indirme, SHA-256 bütünlük doğrulaması, iptal ve silme.\n"
		"- Yaygın yabancı/teknoloji kelimeleri (YouTube, WhatsApp, Google, Windows vb.) için yerleşik Türkçe telaffuz sözlüğü.\n"
		"- Tam NVDA konuşma ayarları (Ses, Hız, %400'e kadar Hız Artışı, Perde, Ses Seviyesi) ve Tümü Oku (Say All) indeks desteği."
	),
}
