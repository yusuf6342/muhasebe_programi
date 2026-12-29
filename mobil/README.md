# Cin Muhasebe Mobil 1.1.0

Ortak mobil arayüz Android, iOS ve telefon tarayıcısında aynı `/api/v1` sözleşmesini kullanır. Kesin kayıtlar ana makinedeki mevcut firma veritabanındadır.

## Yalıtılmış test

```powershell
.\.venv\Scripts\python.exe -m mobil test-hazirla --ayar "$env:LOCALAPPDATA\CinMuhasebe\MobilTest\ayar.json"
.\.venv\Scripts\python.exe -m mobil baslat --ayar "$env:LOCALAPPDATA\CinMuhasebe\MobilTest\ayar.json"
.\.venv\Scripts\python.exe -m mobil durdur --ayar "$env:LOCALAPPDATA\CinMuhasebe\MobilTest\ayar.json"
.\.venv\Scripts\python.exe -m unittest tests.test_mobil_api -v
```

Test kullanıcısı `test`; kısıtlı kullanıcılar `sinirli` ve `firma2`. Yalnız sentetik test ortamına ait parola, test klasöründeki `test_giris.json` dosyasındadır.

## Ana makinede servis

1. Ana makinede PostgreSQL'in gerçekten o bilgisayarda çalıştığını ve firma veritabanını doğrulayın. Servis paketi `mobil\paketle.py --cikti <zip>` ile hazırlanır; ayrı bir klasöre açılır.
2. Ana makinede Python 3.14 ve `mobil\requirements-mobil.txt` bağımlılıkları gerekir (`python -m pip install -r mobil\requirements-mobil.txt`). Taşınabilir Python arşivi servis klasörüne açılırsa `python\python.exe` otomatik kullanılır. Servis, mevcut muhasebe kullanıcısının Windows hesabıyla çalışır; veritabanı parolası o hesabın Windows Kimlik Bilgileri kasasından okunur.
3. Ana makineye ve telefonlara Tailscale kurun. Tailscale yönetim panelinde MagicDNS ve HTTPS sertifikalarını açın. Telefonlardan yalnız ana makinenin TCP 8443 portuna izin veren erişim politikası uygulayın; alt ağ yönlendirmesi veya çıkış düğümü açmayın.
   Tailscale Personal yalnız ticari olmayan kullanım içindir; şirket kullanımında ticari kullanıma uygun Tailscale planı gerekir.
4. Aynı Windows kullanıcısıyla açılmış yönetici PowerShell'de:

```powershell
powershell -ExecutionPolicy Bypass -File .\mobil\servis.ps1 -Islem Kur -Python "C:\...\python.exe"
```

İlk kurulum salt okunurdur. Mobil sipariş ve tahsilat için aynı komuta `-Yazma` ekleyin. Bu işlem sistem ve firma veritabanlarının yeni yedeğini alır, doğrular ve eklemeli mobil tabloları oluşturur.

Windows açılışında oturum açılmadan başlamak için kurulum Windows parolasını sorar. `-YalnizOturumAcilinca` seçilirse servis yalnız kullanıcı oturum açınca başlar.

```powershell
.\mobil\servis.ps1 -Islem Durum
.\mobil\servis.ps1 -Islem Durdur
.\mobil\servis.ps1 -Islem Baslat
.\mobil\servis.ps1 -Islem Eslestir
.\mobil\servis.ps1 -Islem Kaldir
```

Modemde port yönlendirme, DMZ veya UPnP açılmaz. Güvenlik duvarı yalnız Tailscale adreslerinden TCP 8443'e izin verir.

Canlı servis, başlangıçta ve sertifika yenilenirken sertifikanın güven zincirini ve sunucu adını doğrular; doğrulama başarısızsa yeni sertifikayı kullanmaz. Yerel ağ kipinde kullanılacak sertifikanın da ana makinede ve telefonlarda güvenilir olması gerekir.

Mevcut mobil servisin kodunu bağlantı, sertifika, güvenlik duvarı ve kayıt ayarlarını koruyarak güncellemek için ana makinede:

```powershell
powershell -ExecutionPolicy Bypass -File .\mobil\guncelle.ps1 -Paket C:\...\CinMuhasebe_MobilAPI_1.0.0.zip -SHA256 <paketin SHA256 değeri>
```

Güncelleme önceki kodu durum klasöründeki `kod_yedekleri` altına alır; başarısız olursa önceki kodu geri yükler.

Aynı güncelleme komutuna `-YazmayiAc` eklenirse sistem ve firma veritabanlarının doğrulanmış yedeği alınır, mobil işlem tabloları oluşturulur ve altı işlem yetkili kullanıcılara açılır. Belirli türleri açmak için `-Turler siparis,tahsilat` kullanılabilir. Mevcut adres, sertifika ve bağlantı ayarları korunur.

Kurulumdan sonra geri dönmek için güncellemenin yazdırdığı yedek klasöründeki `geri_al.ps1` çalıştırılır. Bu betik önceki kodu ve ayarı geri getirir; veritabanını geri yüklemez.

Geri dönüş: mobil servisi durdurun, önceki servis kaynak klasörünü ve durum klasöründeki önceki ayar dosyasını geri koyun. Eklemeli mobil tablolar masaüstünü etkilemez. Yeni kayıtları kaybettirecek şekilde eski veritabanı yedeği otomatik yüklenmez.

## Bakım ve geri yükleme

```powershell
python -m mobil bakim --ayar <ayar.json>
python -m mobil devam --ayar <ayar.json>
python -m mobil nesil-yenile --ayar <ayar.json> --onay GERI-YUKLEME
```

Geri yüklemeden önce servisi durdurun. Geri yüklemeden sonra veri neslini yenileyin; eski telefon kuyruklarını yönetici mutabakatı olmadan göndermeyin.

İki aşamalı doğrulama: `python -m mobil mfa --ayar <ayar.json> --kullanici <id>`. Oluşan kurulum dosyasını doğrulama uygulamasına ekledikten sonra silin.

## API sözleşmesi

- Kimlik: `POST /api/v1/giris`, `POST /api/v1/yenile`, `POST /api/v1/cikis`. Erişim belirteci 10 dakika, yenileme belirteci 7 gün geçerlidir.
- Firma istekleri `Authorization: Bearer ...`, `X-Firma-Id`, isteğe bağlı `X-Donem-Id`, `X-Ortam` ve `X-Istemci-Surum` başlıklarını taşır.
- Okuma: `ben`, `ozet`, `gunluk-tahsilat`, `stok`, `barkod`, `cari`, `fatura/satis`, `fatura/alis`, `siparis`, `finans`, `tahsilat`, `odemeler`, `pdf/<tür>/<id>`, `revizyon`.
- Yazma: `POST siparis/onizleme`, `POST tahsilat/onizleme`, `POST islem/<siparis|siparis_duzenle|tahsilat>`.
- Altı işlem: `POST alti/<siparis|satis_fatura|alis_fatura|alis_siparis|tahsilat|odeme>/onizleme`, ardından `POST islem/<tür>`. Yeni ticari belgeler `kayit` alanını (`kesin` veya `onaya_gonder`), yeni makbuzlar `odemeler` listesini gönderir.
- Kaynak belgeler: `GET kaynak/<siparis|satis_irsaliye|alis_siparis|alis_irsaliye>[/<id>]`. Alış siparişleri: `GET alis-siparis`. Makbuzlar: `GET makbuz/<tahsilat|odeme>`.
- Sonuç: `GET islem/<tür>/<anahtar>`. Durumlar: `isleniyor`, `kaydedildi`, `reddedildi`, `bilinmiyor`.
- Ondalıklar nokta ayraçlı metindir: `"1234.5600"`. Listeler `sayfa` ve `adet` ile sayfalanır; en fazla 100 kayıt.
- Hatalar `{"hata":{"kod":"...","mesaj":"...","detay":...}}` biçimindedir. 401 oturum, 403 yetki, 409 çakışma, 422 doğrulama, 426 istemci güncellemesi, 429 deneme sınırı, 503 bakım veya bağlantı hatasıdır.
- Asgari istemci sürümü: 1.1.0.

## Telefon sürümleri

```powershell
.\.venv\Scripts\python.exe mobil\android\derle.py --adres https://<ana-makine-adresi>:8443
```

Android 8.0 (API 26) ve üzeri. İmza anahtarı `%LOCALAPPDATA%\CinMuhasebe\MobilImza` içinde, depo dışında saklanır; sonraki güncellemeler aynı anahtarla imzalanmalıdır.

iOS 16 ve üzeri: `mobil\ios\CinMuhasebe.xcodeproj` macOS üzerinde Xcode ile açılır. Apple Developer takımı seçilir, `CIN_SUNUCU_ADRESI` ayarlanır, Archive alınır ve App Store Connect üzerinden TestFlight'a gönderilir. Tarayıcıdan kurulum için Safari'de HTTPS adresini açıp Paylaş → Ana Ekrana Ekle kullanılabilir.

## Buluta geçiş

Aynı API ve iş kuralları ayrı bir bulut test ortamında doğrulanır. Gerçek geçişte bütün yazma kaynakları durdurulur; veriler, işlem anahtarları ve denetim kayıtları birlikte taşınır. Çift yönlü eşitleme yapılmaz.
