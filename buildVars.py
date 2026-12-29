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
		"""Turkish speech synthesizer add-on for NVDA powered by the native x86/x64 NetOkur synthesis engine for 9 classic Sestek Turkish voices (Gül, Klasik Gül, Gül Plus, Gül HD Premium, Levent, Levent Plus, Levent Klasik, Sinan, and Ersin).
Voices are not bundled inside the add-on package; download and manage them on demand via NVDA Menu -> Tools -> Net Ses TTS -> Voice Manager.
Includes a built-in Document Reader & WAV/MP3 Audio Converter and an independent live/personal Turkish pronunciation dictionary.
Distributed free of charge for non-commercial accessibility use with Sestek voice permission (see SESTEK_LICENSE_NOTICE.md)."""
	),
	# version
	"addon_version": "1.0.6",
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
	# Changelog for version 1.0.6
	"addon_changelog": _(
		"""Changes in 1.0.6:
- Prevented the synthesis engine's hardcoded Turkish date, dot-time, and number-range generalizations from rewriting numbers when "Read strictly literally" is enabled (normal mode untouched): dotted and slashed version/date numbers such as "2.3.10", "v2.3.10", "29.12.2026", "2/3/10", "2.10", and "3.14" are now spoken strictly as digits instead of month names ("2 Mart 10") or clock times dropping "nokta", and hyphens/dashes between numbers ("355-654", "10-20", "20-3", "2026-12-29") no longer insert "ile" ("355 ile 654") or month names while keeping adjacent numbers clearly separated and leaving negative numbers ("-5"), thousand separators ("1.000"), and mixed tokens ("16-bit", "UTF-8") intact."""
	),
	# Turkish summary/description/changelog for locale/tr/manifest.ini
	"addon_summary_tr": "Net Ses TTS",
	"addon_description_tr": (
		"9 klasik Sestek Türkçe sesini (Gül, Klasik Gül, Gül Plus, Gül HD Premium, Levent, Levent Plus, Levent Klasik, Sinan ve Ersin) "
		"yerel 32-bit ve 64-bit NetOkur sentez motoruyla doğrudan NVDA'da çalıştıran Türkçe konuşma sentezleyici eklentisi. "
		"Ses dosyaları eklenti paketine gömülü değildir; NVDA Menüsü > Araçlar > Net Ses TTS > Ses Yöneticisi üzerinden indirilebilir ve yönetilebilir. "
		"Yerleşik Belge Okuyucu ve WAV/MP3 ses dönüştürücü ile bağımsız canlı/kişisel Türkçe telaffuz sözlüğü içerir. "
		"Görme engelli kullanıcılar için ücretsiz ve ticari olmayan erişilebilirlik kullanımı amacıyla sunulmaktadır (bkz. SESTEK_LICENSE_NOTICE.md)."
	),
	"addon_changelog_tr": (
		"Sürüm 1.0.6 ile yaptığım yenilik ve düzeltmeler:\n"
		"- Yalnızca Tam ham okuma modunda (normal mod etkilenmez), motorun yerleşik tarih, noktalı saat ve sayı aralığı genellemelerinin sayıları değiştirmesini engelledim: 2.3.10, v2.3.10, 29.12.2026 ve 2/3/10 gibi ifadelerin ay adıyla (\"2 Mart 10\") okunmasını ve 2.10, 3.14 gibi noktalı sayıların saat sanılarak aradaki \"nokta\" ifadesinin yutulmasını önleyip doğrudan rakam olarak okunmasını sağladım; ayrıca 355-654, 10-20, 20-3 ve 2026-12-29 gibi sayılar arasındaki tire işaretinin \"ile\" (\"355 ile 654\") veya ay adı şeklinde okunmasını kaldırıp sayıların birbirine karışmadan ayrı okunmasını sağladım (-5 gibi eksi sayılar, 1.000 gibi binlik ayırıcılar ve 16-bit, UTF-8 gibi karma ifadeler korunur)."
	),
}
