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
	"addon_version": "1.0.3",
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
	# Changelog for version 1.0.3
	"addon_changelog": _(
		"""Changes in 1.0.3:
- Automatically download a newly installed voice's live pronunciation dictionary (and common dictionary if missing) in the background as soon as Voice Manager finishes installing it—without waiting for the 24-hour auto-update timer (respects dictionary/auto-update toggles and secure screens). Startup auto-update also fetches any missing installed-voice dictionaries immediately, and the built-in offline fallback dictionary now includes standalone "com" -> "kom" and "Gmail" -> "cimeyıl" so email/web addresses like "gmail nokta com" are read properly right away even before a live sync.
- Expanded apostrophe and hyphen separation strictly in "Read strictly literally" mode (normal mode and dictionary-off without raw literal remain untouched):
  * Separated an isolated single consonant after an apostrophe following consonants as well as vowels (e.g. "book's" -> "book s", "don't" -> "don t", "it's" -> "it s", alongside "Hoca'm" -> "Hoca m" and "lugati't-türk" -> "lugati t türk").
  * Separated a single leading letter before an apostrophe: leading single consonants use a short, unstressed separation (e.g. "N'olur", "n'için", "n'ola", "m'ola") so they stay clearly distinct from both merged ("Nolur") and spaced ("Ne olur") forms, while leading single vowels and single trailing consonants use a space ("ı'm" -> "ı m", "I'm" -> "I m", "o'clock" -> "o clock").
  * Separated mid-word apostrophes with a brief space across all lowercase expressions (e.g. "ab'da" -> "ab da", "ev'e" -> "ev e") and capitalized non-suffix/Ottoman-Arabic forms ("Kur'an" -> "Kur an", "Kur'an'da" -> "Kur an'da", "San'at" -> "San at", "Kıt'a" -> "Kıt a", "Neş'e" -> "Neş e"), while preserving capitalized Turkish proper nouns, numbers, and standard inflectional suffixes (such as "Ahmet'i", "Ömer'i", "Ali'ye", "Ankara'da", "Türkiye'nin", "İstanbul'a", "TBMM'nin", "2026'da").
  * Separated hyphens and dashes (-, –, —) placed strictly between two letters with a space so the engine no longer glues them together (e.g. "e-posta" -> "e posta", "b-planı" -> "b planı", "a-b-c" -> "a b c", "Ankara-İstanbul" -> "Ankara İstanbul", "ser-tâ-be-kadem" -> "ser tâ be kadem", "Kur'an-ı" -> "Kur an ı"); digit ranges ("10-20"), negative numbers ("-5"), mixed tokens ("16-bit", "UTF-8"), and standalone dashes remain untouched."""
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
		"Sürüm 1.0.3 ile yaptığım yenilik ve düzeltmeler:\n"
		"- Ses Yöneticisi'nden yeni bir ses indirildiğinde 24 saatlik otomatik güncelleme süresini beklemeden o sesin canlı telaffuz sözlüğünün (ve eksikse ortak sözlüğün) arka planda hemen indirilmesini sağladım (sözlük/otomatik güncelleme ayarlarına ve güvenli ekran korumasına uyar). NVDA açılışında da yüklü seslerden sözlüğü eksik olanlar 24 saat dolmadan çekilir. Ayrıca yerleşik çevrimdışı yedek sözlüğe \"com\" -> \"kom\" ve \"Gmail\" -> \"cimeyıl\" kayıtlarını ekledim; böylece canlı sözlük henüz inmemişken bile e-posta ve web adreslerindeki \"com\" doğru okunur.\n"
		"- Yalnızca \"Tam ham okuma\" modunda geçerli olan kesme işareti ve tire ayrım kurallarını genişlettim (normal mod etkilenmez):\n"
		"  * Ünsüzden sonra gelen kesme işaretinin ardından tek ünsüz geldiğinde de ayrı okunmasını sağladım (ör. \"book's\" -> \"book s\", \"don't\" -> \"don t\", \"it's\" -> \"it s\"; \"Hoca'm\" -> \"Hoca m\" ve \"lugati't-türk\" -> \"lugati t türk\" korunur).\n"
		"  * Kelime başında tek harften sonra kesme işareti geldiğinde: baştaki tek ünsüzleri kısa ve vurgusuz bir geçişle ayırdım (ör. \"N'olur\", \"n'için\", \"n'ola\", \"m'ola\"); böylece hem bitişik (\"Nolur\") hem boşluklu (\"Ne olur\") yazılıştan kolayca ayırt edilir. Baştaki tek ünlüler ve sonda tek ünsüzler ise boşlukla ayrılır (\"ı'm\" -> \"ı m\", \"I'm\" -> \"I m\", \"o'clock\" -> \"o clock\").\n"
		"  * Kelime ortasındaki kesme işaretlerinin küçük harfli tüm ifadelerde tutarlı biçimde (ör. \"ab'da\" -> \"ab da\", \"ev'e\" -> \"ev e\") ve büyük harfli yaygın köksel kullanımlarda (ör. \"Kur'an\" -> \"Kur an\", \"Kur'an'da\" -> \"Kur an'da\", \"San'at\" -> \"San at\", \"Kıt'a\" -> \"Kıt a\", \"Neş'e\" -> \"Neş e\") hafif bir boşlukla ayrılmasını sağladım; büyük harfle başlayan kişi, şehir, ülke, kurum adları, sayılar ve standart Türkçe çekim ekleri (\"Ahmet'i\", \"Ömer'i\", \"Ali'ye\", \"Ankara'da\", \"Türkiye'nin\", \"İstanbul'a\", \"TBMM'nin\", \"2026'da\") etkilenmez.\n"
		"  * Yalnızca iki harf arasında yer alan tire ve kısa/uzun çizgilerin (-, –, —) motor tarafından bitiştirilmemesi için boşluğa çevrilmesini sağladım (ör. \"e-posta\" -> \"e posta\", \"b-planı\" -> \"b planı\", \"a-b-c\" -> \"a b c\", \"Ankara-İstanbul\" -> \"Ankara İstanbul\", \"ser-tâ-be-kadem\" -> \"ser tâ be kadem\", \"Kur'an-ı\" -> \"Kur an ı\"); sayı aralıkları (\"10-20\"), eksi sayılar (\"-5\"), karma ifadeler (\"16-bit\", \"UTF-8\") ve tek başındaki tireler etkilenmez."
	),
}
