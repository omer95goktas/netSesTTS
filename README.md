# Net Ses TTS (NVDA Speech Synthesizer Add-on)

**Net Ses TTS**, klasik Sestek Türkçe seslerini (**Gül 16 kHz**, **Gül HD Premium 3.0**, **Levent 16 kHz**, **Sinan**, **Ersin 16 kHz**) yerel 32-bit (`x86`) ve 64-bit (`x64`) NetOkur sentez motoruyla doğrudan NVDA ekran okuyucusunda çalıştıran ücretsiz konuşma sentezleyici eklentisidir.

- **Yazar:** Ömer Göktaş `<mail@omergoktas.net>`
- **NVDA Uyumluluğu:** `2024.1` – `2026.3+` (hem 32-bit hem 64-bit)
- **Kanal:** `stable`
- **Lisans ve Ses İzni:** Eklenti kaynak kodu [GPL v2](LICENSE) ile lisanslanmıştır. Klasik Sestek Türkçe sesleri, Sestek yönetiminin **4 Aralık 2026** tarihli yazılı onayıyla görme engelli kullanıcılara yönelik ücretsiz ve ticari olmayan erişilebilirlik kullanımı kapsamında sunulmaktadır; ayrıntılar için [SESTEK_LICENSE_NOTICE.md](SESTEK_LICENSE_NOTICE.md) sayfasına bakınız.

## Özellikler
- **Hafif Eklenti Paketi:** Ses dosyaları `.nvda-addon` içine gömülmez; eklenti yalnızca ~1,2 MB boyutundadır.
- **Erişilebilir Ses Yöneticisi:** `NVDA Menüsü > Araçlar > Net Ses TTS Ses Yöneticisi...` veya `NVDA Ayarları > Net Ses TTS` üzerinden sesleri indirebilir, SHA-256 ile doğrulayabilir, silebilir veya yerel `.zip`/`.spd` dosyalarından içe aktarabilirsiniz.
- **Kayıt Defteri Gerektirmez:** `NetOkurTts.dll` (x86/x64) doğrudan bellek içi COM köprüsüyle yüklenir.
- **Tam NVDA Sentezleyici Desteği:** Ses seçimi, Hız, Hız Artışı (Rate Boost — %400'e kadar), Perde, Ses Seviyesi, İndeks/Tümü Oku (Say All), Karakter modu ve Duraklama komutları.

## Kapalı Devre (Yerel) Test
1. `dist/netSesTTS-1.0.0.nvda-addon` dosyasını çift tıklayarak (veya NVDA Eklenti Mağazası > Dış kaynaklı eklenti yükle ile) kurun ve NVDA'yı yeniden başlatın.
2. **NVDA Menüsü > Araçlar > Net Ses TTS Ses Yöneticisi...** penceresini açın.
3. **Katalog Kaynağı...** düğmesine tıklayıp yerel ses klasörünüzdeki `dist/voices/voices.json` yolunu girin *(veya doğrudan **Yerel Dosyadan Ekle...** ile herhangi bir `.zip`/`.spd` dosyasını seçin)*.
4. İstediğiniz sesleri indirip/ekledikten sonra **Ctrl+NVDA+S** ile **Net Ses TTS** sentezleyicisini seçerek test edin.

## Derleme
```powershell
python build.py
```
Çıktılar:
- `dist/netSesTTS-1.0.0.nvda-addon`
- `dist/netSesTTS-1.0.0.nvda-addon.sha256`
- `store/netSesTTS-1.0.0.json`

## NVDA Eklenti Mağazasına Gönderim
Sestek'ten NVDA yazılı onayı geldikten sonra:
1. Yeni izin PDF'sini hem `SESTEK_PERMISSION.pdf` hem `addon/SESTEK_PERMISSION.pdf` olarak güncelleyin.
2. `python build.py` komutuyla `.nvda-addon` paketini ve SHA-256 değerini yenileyin.
3. `scripts/publish_github.py` ile GitHub deposunu, `voices-v1` ses paketlerini, `v1.0.0` eklenti sürümünü yayınlayın ve `nvaccess/addon-datastore` üzerinde resmi kayıt formunu (Issue) açın.
