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
	"addon_version": "1.0.4",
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
	# Changelog for version 1.0.4
	"addon_changelog": _(
		"""Changes in 1.0.4:
- Replaced the Gül (16 kHz) "kipini" -> "ki pini" acoustic fix with a cleaner doubled-initial-"k" rule ("kip" -> "kkip") covering "kip" and its Turkish inflections (e.g. kip, kipe, kipi, kipin, kipine, kipini, kipinde, kipinden, kipimiz, kipiniz, kipidir, kipler, kipleri, kipte, kipten, kiple, kipli, kipsiz, kipmiş) across all modes including "Read strictly literally" (visible and disableable as "kip" in Pronunciation Dictionary Manager). This eliminates both the "g" sound and the stretched "i" without inserting a pause, while leaving other voices and unrelated words (ekip, takip, rakip, kıpır, Kipa, kiprik) untouched."""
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
		"Sürüm 1.0.4 ile yaptığım yenilik ve düzeltmeler:\n"
		"- Yalnızca Gül (16 kHz) sesindeki eski \"kipini\" -> \"ki pini\" akustik düzeltmesini kaldırıp yerine \"kip\" ve tüm Türkçe ekli biçimlerinde (kip, kipe, kipi, kipin, kipine, kipini, kipinde, kipinden, kipimiz, kipiniz, kipidir, kipler, kipleri, kipte, kipten, kiple, kipli, kipsiz, kipmiş) baştaki \"k\" harfini çiftleyen (\"kip\" -> \"kkip\") daha temiz kuralı ekledim. Bu düzeltme Tam ham okuma dahil tüm modlarda çalışır ve Telaffuz Sözlüğü'nde \"kip\" adıyla istenirse devre dışı bırakılabilir; duraklama veya \"i\" uzaması yapmadan baştaki \"k\" sesini netleştirir. Diğer sesler ile ekip, takip, rakip, kıpır, Kipa, kiprik gibi ilgisiz kelimeler etkilenmez."
	),
}
