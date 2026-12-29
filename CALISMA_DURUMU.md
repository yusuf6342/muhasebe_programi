# Çalışma Durumu

Güncelleme: 29.12.2026 — sürüm 1.1.150

## Aktif iş: kredi ödeme ve masraf erişimi, manuel şifre, sürüm 1.1.150

- Talimat: `Cin_Muhasebe_Kredi_Odeme_Masraf_Tum_Ekranlar_Ek_Talimat_2026-12-29.txt` ve manuel şifre belirleme.
- Ortak erişim `database/kredi_erisim_service.py` ve `kredi_erisim_ui.py`. Ödeme Yap, Ödemeleri Aç / Düzenle, Masrafları Düzenle ve Kredi / Taksit Ayrıntısı firma, kredi, taksit, ödeme, gider ve hareket kimlikleriyle çalışır.
- Giriş paneli “Kredi taksitleri — bugün” ve diğer borç ayrıntıları, ödeme takvimi, Aylara Göre Ödeme Durumu, Kredi Taksit ve Ödeme Raporu, kredi listesi/ayrıntısı/planı/raporları, banka ve kasa hareketleri ile krediye bağlı gider listeleri aynı işlemlere bağlandı.
- Kayıt sırasında firma, sürüm ve kalan tutar yeniden doğrulanır. Kayıt sonrası yalnız açık ilgili ekranlar yenilenir.
- Manuel şifre: Kullanıcı ve Firma Yönetimi → Kullanıcılar → Şifre Sıfırla ve yeni kullanıcı oluşturma. Mevcut pbkdf2_sha256 biçimi ve 6 karakter kuralı korunur; şema değişmez.
- Birlikte çalışan testlerdeki SQLAlchemy eşleme hatası, flush dinleyicisinin fatura modellerini içe aktarmasından kaynaklanıyordu. Dinleyici artık yalnız yüklenmiş modelleri izler.
- Testler: `tests/test_kredi_erisim.py`, `tests/test_giris_paneli_ui.py`, `tests/test_fatura_cari_tasima.py` birlikte 46/46 başarılı. Kredi ödeme, geri alma, masraf, rapor, mevduat, belge yönlendirme ve manuel şifre birlikte 67/68 başarılı. Kalan hata `tests/test_kredi_taksit_odeme_kapisi.py` içindeki eski kalan anapara beklentisidir; hesaplama bu sürümde değiştirilmedi.
- DNM D2 salt okunur: H142 taksit 19 (id 97) açık, anapara 10.466,66 + faiz 2.533,34. Tutar düzeltmesi kapalı eski kayıtlar: aktarılmış KTO-BAG kayıtları, mutabakat kayıtları, taksitsiz KTO-BAG-20511 ve banka hareketi bulunamayan KTO-2026-0007. Canlı deneme ödemesi yazılmadı.
- Sürüm 1.1.150 yalnız T1'e kuruldu: `%LOCALAPPDATA%\CinMuhasebe\DNM_D2\CinMuhasebe\CinMuhasebe.exe`. Bağlantı ayarı korundu, önceki sürüm yedeklendi. Masaüstü kısayolları yeni sürüme bağlı. Program kısayoldan açıldı (PID 24376). Ana makine ve T2 paketi hazırlanmadı.
- Canlı pencerede giriş yapılmadan kredi ve şifre ekranları denenmedi.

## Önceki tamamlanan iş: kredi taksit masraflarını düzenleme ve bağlı gider fişi

- Talimat: `Cin_Muhasebe_Kredi_Taksit_Masraflarini_Duzenleme_Ek_Talimat_2026-12-29.txt`. Kurulum, EXE, ZIP ve USB yapılmadı.
- Taksit ödemesi tek banka çıkışı olarak duruyor. Anapara kredi borcunu azaltır; faiz ve masraf ödeme sırasında gider fişine bağlanır. Gelecek gider yalnız plandır.
- `database/kredi_taksit_masraf_service.py`: seçili taksit planı, ödeme anındaki plan, ödenmiş fiş düzeltmesi, ek masraf tahsilatı. Plan kaydı banka çıkışı üretmez. Anapara bu yoldan değişmez.
- Ekranlar: kredi planı, banka kredi taksit listesi, günlük ödeme durumu ve kredi taksit raporundaki gerçek taksitten “Masrafları Düzenle”. Gider fişinde “Bağlı Kredi Ödemesini Aç / Düzenle” yalnız doğrulanmış ödeme bağlantısında açılır.
- İzole test: `tests/test_kredi_taksit_masraf.py` 12 test başarılı. `tests/test_banka_kredi_odeme.py` ve `tests/test_kredi_odeme_geri_al.py` ayrı süreçte 18 test başarılı.
- DNM D2 salt okunur: EVB-KR-H142 taksit 19 (id 97), vade 29.12.2026, anapara 10.466,66 + faiz 2.533,34 = 13.000,00. Masraf bileşenleri 0. Kayıt değiştirilmedi.
- Bağlantısı doğrulanamayan eski kayıtlar: H142 taksit 17 / KTO-2026-0003 gider fişi yok; KTO-BAG-20511 taksit kimliği yok, kredi düzeyi faiz. Otomatik eşleştirilmedi.
- Canlı D2'ye deneme ödemesi yazılmadı. T1'de son kaynak `.venv\Scripts\pythonw.exe main.py` ile açıldı (PID 11788, pencere “Cin Muhasebe”). Giriş yapılmadan masraf ekranı canlıda denenmedi. Commit yapılmadı.

## Önceki tamamlanan iş: kredi kartı ekstre ve kredi taksit ödeme raporları

- Talimat: `Cin_Muhasebe_Kredi_Karti_Ekstre_ve_Kredi_Raporlari_Cursor_Talimati_2026-12-26.txt`. Kurulum, EXE, ZIP ve USB yapılmadı.
- Finans → Raporlar menüsüne “Kredi Kartı Ekstre ve Ödeme Raporu” ve “Kredi Taksit ve Ödeme Raporu” eklendi. Aylara Göre Ödeme Durumu ve POS Komisyon Giderleri duruyor.
- Varsayılan durum Tümü: ödenmedi, kısmen ödendi ve ödendi birlikte gelir. Gecikmişlik ayrı göstergedir; vade günü gecikmiş sayılmaz.
- Salt okunur servis `database/finans_ekstre_kredi_rapor_service.py`. Ekstre hesabı `donem_borclari(..., sema_hazirla=False)` ile okunur; rapor açılışı ekstre yazmaz.
- İzole test: `tests/test_finans_ekstre_kredi_rapor.py` 16 test başarılı. `tests/test_banka_dekont.py` 10 test başarılı. Canlı D2'ye deneme ödemesi yazılmadı.
- T1'de son kaynak `.venv\Scripts\pythonw.exe main.py` ile açıldı (PID 23464, pencere “Cin Muhasebe”, sürüm 1.1.149). Önceki açık D2 penceresi (PID 248) kapatılmadı. Giriş yapılmadan yeni rapor ekranı canlıda denenmedi.
- Commit yapılmadı.

## Önceki tamamlanan iş: gelir/gider hesabına bağlı banka borç/alacak dekontu

- Talimat: `Cin_Muhasebe_Banka_Borc_Alacak_Dekontu_Gelir_Gider_Baglantili_Kapatma_Cursor_Talimati_2026-12-25.txt`. Kurulum, EXE, ZIP ve USB yapılmadı.
- Ortak servis `database/banka_dekont_service.py` ve form `banka_dekont_ui.py`. Gelir/gider hesabı ve muhasebe eşlemesi olmadan dekont tamamlanmaz.
- Mevduat/KMH, POS, vadeli, kredi kartı ve krediler hesapları kapsanır. Kasa bu yöntemin hedefi değildir. Banka hesabından ödeme ve bankamatik yatırma duruyor.
- Kart ekstresi yalnız borç dekontu ile ve yalnız seçilen ekstre üzerinden kapanır. Dekont nakit ödeme sayılmaz; asgari ödeme ve banka limiti iç dekontla değişmez.
- İzole test: `tests/test_banka_dekont.py` 10 test başarılı. Canlı D2'ye 36,66 TL veya başka deneme dekontu yazılmadı.
- Kalıcı kural: `.cursor/rules/banka-borc-alacak-dekontu.mdc`.
- T1'de son kaynak `.venv\Scripts\pythonw.exe main.py` ile açıldı (PID 248, pencere “Cin Muhasebe”, sürüm 1.1.149). Bağlantı profili DNM D2. Giriş yapılmadan dekont ekranı canlıda denenmedi.
- Commit yapılmadı.

## Önceki tamamlanan iş: giriş ekranı düğme adı

- Giriş ekranının sağ üstündeki düğme adı “Eski Eski Giriş Ekranı” oldu. Tıklama işlevi ve açtığı kâr/zarar tablosu aynı kaldı.
- Commit, kurulum, paket ve dağıtım yapılmadı.

## Önceki tamamlanan iş: eski giriş yerine kâr/zarar tablosu

- Talimat: `Cin_Muhasebe_Giris_Kar_Zarar_Mobil_Sonrasi_2026-12-28.txt`. Kurulum, EXE, ZIP ve USB yapılmadı.
- Varsayılan açılış mevcut yeni giriş ekranıdır. Yeni paneldeki bağlantı ve eski giriş yolu kâr/zarar tablosunu açar. Geri dönüş yeni giriş ekranına gider.
- Ürün net satış, maliyet ve brüt kâr Satış Kâr Analizi kaynağındandır. Diğer gelir ve dönem giderleri Gelir Tablosu kaynağındandır. Toplam brüt kâr ikinci gelir sayılmaz.
- DNM D2 salt okunur, 01.12.2026–25.12.2026: net satış 1.146.624,00, maliyet 810.031,58, brüt kâr 340.292,42; hizmet katkısı 888,89 + banka 2.016,73 = diğer gelir 2.905,62. Tablo, Satış Kâr Analizi ve Gelir Tablosu bu kapsamda aynıdır. Eksik maliyet nedeniyle yüzde gösterilmez. Canlı mali kayıt yazılmadı.
- Test: `tests/test_kar_zarar_tablosu.py` 6 test, giriş yönlendirme testi ve gelir tablosu 8 testi başarılı. El çizimi dosyası bulunamadı. Canlı pencerede tablo görünümü giriş yapılmadığı için kontrol edilmedi.
- T1'de son kaynak `.venv\Scripts\pythonw.exe main.py` ile açıldı (PID 8328, pencere “Cin Muhasebe”, sürüm 1.1.149). Önceki açık pencereler kapatılmadı.
- Commit, kurulum, paket ve dağıtım yapılmadı.

## Önceki tamamlanan iş: Aktivite hatırlatma notları

- Talimat: `Cin_Muhasebe_Aktivite_Hatirlatma_Notlari_ve_Kurulum_Talimati_2026-12-28.txt`. Öncelikli ek nedeniyle kurulum, EXE, ZIP ve USB yapılmadı.
- Aktivite altına Hatırlatma Notları eklendi. Not, mevcut aktivite kaydına bağlıdır; eski görevler kendiliğinden hatırlatmaya dönüşmez.
- Alıcılar uygulama kullanıcı kimliğiyle seçilir. Varsayılan tekrar 30 dakikadır. Aynı kullanıcıda notlar en az 60 saniye arayla açılır. Kapatmak tamamlamaz; Tamamlandı bütün alıcılarda tekrarı durdurur.
- Program kapalıyken bildirim yoktur. Açılışta geciken not bir kez kuyruğa alınır. Aynı kullanıcı hesabının ikinci oturumu aynı vadeyi çoğaltmaz.
- Test: `tests/test_hatirlatma_notlari.py` 10 test ve `tests/test_aktivite_service.py` 4 test başarılı. Canlı firmaya not yazılmadı. Canlı pencerede ses ve form kontrolü giriş yapılmadığı için çalıştırılmadı.
- T1'de son kaynak `.venv\Scripts\pythonw.exe main.py` ile açıldı (PID 9312, pencere “Cin Muhasebe”, sürüm 1.1.149). Önceki açık pencere kapatılmadı.
- Commit, kurulum, paket ve dağıtım yapılmadı.

## Önceki tamamlanan iş: kasa–banka aktarımında kalıcı istek anahtarı

- Kasadan bankaya (KBY) ve bankadan kasaya (BNC) yeni kayıtta `istek_anahtari`, firma ve işlem türü kapsamında `kasa_banka_istekleri` tablosuna yazılır. Anahtar ile iki hesap hareketi aynı veritabanı işleminde kaydolur.
- Aynı anahtar bağlantı kesintisi veya servis yeniden başladıktan sonra tekrar gelirse mevcut belge no döner; ikinci transfer ve ikinci bakiye etkisi oluşmaz. Aynı anahtar farklı tutar/hesap ile gelirse işlem reddedilir.
- Fiş silinince yalnız o belgenin anahtarı kalkar. Saat ve kasa–banka form düzeltmeleri korunur.
- Test: `tests/test_kasa_banka_istek_anahtari.py` 6 test, `tests/test_cari_saat_ve_kasa_banka_formu.py` 7 test ve `tests/test_kasa_evraklari.py` 11 test başarılı. Canlı firmaya deneme transferi yazılmadı.
- T1'de son kaynak `.venv\Scripts\pythonw.exe main.py` ile açıldı (PID 11300, pencere “Cin Muhasebe”). Giriş sonrası firma açılınca `kasa_banka_istekleri` tablosu şema güncellemesiyle eklenir.
- Commit, kurulum, paket ve dağıtım yapılmadı.

## Önceki tamamlanan iş: cari virman / KKC saati ve Kasadan Bankaya formu

- Talimat: `Cin_Muhasebe_Cari_Islem_Saatleri_ve_Kasa_Banka_Formu_Ek_Talimati_2026-12-28.txt`.
- Yeni aynı gün cari virman, cari virman makbuzu ve müşteriden tedarikçiye çekiminde ortak servis iki bacağa aynı `cari_islemleri.islem_saati` değerini yazar. Geçmiş tarih ve aktarım boş kalır. Düzenleme ilk saati korur. Kaynakta olmayan saat üretilmez.
- KKC-2026-0018 salt okunur: kaynak id 20, bacaklar 4679 ve 4680, tutar 12.600,00, iki `islem_saati` boş. 32 KK çekimi bacağının hiçbirinde saat yok. Denetim kaydı yok. Saat “Saati bilinmiyor” kalır. Canlı mali kayıt değiştirilmedi.
- Kasadan Bankaya Yatırılan formunun yalnız Tarih ile kalması, Tarih alanından sonra tanımsız `tur` değişkeninin `NameError` vermesindendir. Form artık Kasa, Banka, hesap, tutar ve Kaydet/İptal ile açılır. Kurulum hatasında yarım pencere kapanır ve kilit bırakılır.
- FUAT GÜNER / SATIS rolünde `finans_goruntuleme`, `cari_duzenleme` ve `yeni_kayit` var; `finans_duzenleme` yok. Kasa–banka kaydı ortak serviste yetki ister. Rol değiştirilmedi.
- Test: `tests/test_cari_saat_ve_kasa_banka_formu.py` 7 test başarılı. İlgili 17 virman/KK düzenleme testi, hizmet kartı modeli yüklüyken başarılı.
- T1 ölçeği %100. %125 yalnız Tk ölçeğinde denendi; Windows ölçeği değiştirilmedi.
- Commit, kurulum, paket ve dağıtım yapılmadı.

## Önceki tamamlanan iş: kartla ödeme raporunda çift sayım

- Ortak ödeme raporu, makbuz satırının `kk_odeme_id` bağlantısıyla aynı ödemeyi bir kez sayıyor. DNM D2'de OMK-2026-0171 (makbuz 1398, satır 1421) ve OMK-2026-0171-K1 (kart 681) aynı 50.000,00 TL ödeme; tek cari hareket 4629.
- Değişen dosyalar: `database/giris_ozet_service.py`, `giris_paneli_ui.py`, `tests/test_kart_odemesi_rapor_tekil.py`, `.cursor/rules/odeme-raporu-tekil-sayim.mdc`.
- 25.12.2026, tüm şubeler: kartla ödeme 130.000,00 TL'den 80.000,00 TL'ye, genel ödeme 186.600,00 TL'den 136.600,00 TL'ye indi. Canlı mali kayıt değiştirilmedi.
- Test: yeni 8 test ve 35 ilgili regresyon testi başarılı.
- T1'de son kaynak `.venv\Scripts\pythonw.exe main.py` ile açıldı (PID 4248).
- Kalan: kullanıcı giriş yapıp 25.12.2026 firma kredi kartıyla ödeme ayrıntısını kontrol edecek. OMK-2026-0137 makbuzunun bağlı olduğu 551 numaralı kart kaydı eksik; rapor uyarı gösteriyor. Kurulum, paket ve dağıtım yapılmadı.

## Önceki tamamlanan iş: mobil altı işlem

- Satış siparişi, satış faturası, alış faturası, alış siparişi, tahsilat makbuzu ve ödeme makbuzu mobil 1.1.0 kaynak kodunda tamamlandı. Kaynak: 51bd6bf + commit edilmemiş yerel değişiklikler.
- Test: yalıtılmış PostgreSQL 17 ve SQLite üzerinde `tests/test_mobil_alti.py` 10 senaryo başarılı; `tests/test_mobil_api.py` başarılı. Başsız tarayıcıda altı form, taslak koruma, cari kartından sipariş dönüşümü ve bağlı tahsilat kontrol edildi. Canlı D2'ye test verisi yazılmadı.
- Paket: ana makinede `C:\Users\Public\CinMuhasebe_MobilAPI_1.0.0\Guncelleme_20261228_alti_islem_1.1.0\CinMuhasebe_MobilAPI_1.1.0.zip`; SHA256 `396ace63447ac71ff5bd015dde64e505478498a5c3d3bdc6ae20381244611612`. Yerel kopya `%LOCALAPPDATA%\CinMuhasebe\MobilSurum\Guncelleme_20261228_alti_islem_1.1.0`.
- Kalan: T1'den ana makinede komut çalıştırılamıyor. Ana makinede aynı klasördeki `guncelle.ps1`, `-YazmayiAc` ile çalıştırılmalı. Canlı mobil servis salt okunur. Gerçek telefonda yeni işlevler denenmedi.
- T1'de son kaynak ayrı pencerede açıldı (PID 1584); önceki masaüstü penceresi korunuyor.
- Kalıcı kural: `.cursor/rules/mobil-istemci.mdc`.

## Önceki tamamlanan iş: mobil günlük tahsilat, sipariş ve tahsilat

- Kullanıcı bildirimi: Android telefondan YUSUF hesabıyla ana makinedeki mobil servise Wi-Fi ve mobil internet üzerinden giriş başarılı. Mevcut ana makine kurulumu korundu.
- Günlük tahsilat farkı: eski mobil hesap yalnız tahsilat makbuzlarını topluyordu. Masaüstü ayrıca fatura içi tahsilatları, brüt POS tahsilatlarını ve müşteriden tedarikçiye ödemeleri içeriyor. Mobil özet, ayrıntı listesi ve masaüstü ana paneli `database/giris_ozet_service.py` içindeki ortak hesaba bağlandı.
- 28.12.2026 14:45, DNM_D2 (`cin_firma_dnm_d2_20260901`), YUSUF yetkileri, salt okunur kontrol: masaüstü, mobil özet ve mobil ayrıntı 54.185,00 TL (24 belge). Canlı mali kayıt değiştirilmedi.
- Mobil sipariş ve tahsilat: şube seçimi, seçili evraklara dağıtım ve anlık avans özeti, POS komisyonu değişince yeniden onay, salt okunur dönemde oluşturulan gönderilmemiş taslakların onayla gönderilmesi ve PDF yeniden hazırlama tamamlandı.
- Test: ayrı SQLite ortamında `tests/test_mobil_api.py` genişletilmiş entegrasyon testi başarılı. Masaüstü `tests/test_giris_ozet.py` ve `tests/test_ana_panel_durum_onbellek.py` 30 test başarılı. JavaScript ve Python sözdizimi kontrolleri başarılı.
- Yerel test mobil servisi güncel kodla `https://localhost:8444` adresinde açık.
- T1 masaüstü 1.1.149 güncel kaynak koddan `.venv\Scripts\pythonw.exe main.py` ile ayrı pencerede açıldı (PID 20952). Önceki açık masaüstü (PID 6572) kapatılmadı.
- Kalan: ana makinedeki mobil servis henüz eski kodda ve salt okunur (canlı veritabanında mobil işlem tabloları yok). Güncelleme paketi T1'de `%LOCALAPPDATA%\CinMuhasebe\MobilSurum\Guncelleme_20261228_tahsilat`; SHA256 `e43baddfd3e1c51c2e2375453bacde0631ef4652910c65632e8fc65e112cec3d`. Aktarılmadı ve kurulmadı. Mobil sipariş/tahsilat kaydı için ana makinede yedekli yazma etkinleştirmesi gerekiyor. Gerçek telefonda yeni sipariş/tahsilat ve iOS denenmedi.
- İmzalı Android APK: `%LOCALAPPDATA%\CinMuhasebe\MobilSurum\CinMuhasebe-1.0.0.apk`; arayüzü ana makineden yükler.

## Önceki tamamlanan iş: çok kullanıcılı fatura numarası

- Talimat: `Cin_Muhasebe_Fatura_No_Cakismasi_Cok_Kullanici_Otomatik_Elle_Duzeltme_Cursor_Talimati_2026-12-25.txt`.
- Ortak sayaç ve rezervasyon `database/fatura_no_service.py` içinde. Alış, satış, hızlı satış, hizmet ve alış iadesi ortak sayacı kullanıyor. Alış, satış ve hizmet formlarında çakışma kurtarma, tekil kayıt isteği, elle numara ve kayıtlı numara düzeltmesi var.
- Kontrol: `tests/test_fatura_no_cok_kullanici.py` 8 test, cari taşıma ve uzlaşma regresyonlarında 30 test başarılı. PostgreSQL kopyasında 12 eşzamanlı rezervasyon ve kayıtlı numara düzeltmesi doğrulandı.
- Yedek: `%LOCALAPPDATA%\CinMuhasebe\YEDEK_FATURA_NO_20261228_121617`. D2'ye yalnız numara tabloları ve hizmet faturası benzersizlik indeksi eklendi; mevcut faturalar değiştirilmedi.
- Kalıcı kural: `.cursor/rules/fatura-numarasi.mdc`.
- T1'de güncel kaynak 1.1.149 `.venv\Scripts\pythonw.exe main.py` ile açıldı (PID 720); D2 bağlantısı doğrulandı.
- Kalan: kullanıcının giriş yapıp yeni alış faturası ekranını kontrol etmesi. Ana makine ve T2 denenmedi.
- Kurulum, paket, dağıtım ve commit yapılmadı. Kullanıcının **KONTROLLER TAMAM** mesajı bekleniyor.
- Bekleyen sonraki talimat: `C:\Users\cigde\Downloads\Cin_Muhasebe_Mobil_Cursor_Talimati_Kontrol_2026-12-28.txt` (mobil uygulama). Okundu; başlanmadı.

## Önceki tamamlanan iş: kasa evrakları ve işlem saati

- Talimat: `Cin_Muhasebe_Kasa_Evraklari_ve_Saat_Duzeltme_Talimati_2026-12-26.txt`.
- Kullanılmamış talimat dosyalarının başına kurulum yapılmadan güncel programı açma eki eklendi.
- Yeni kasa hareketlerinin işlem saati `finans_hareket_zamanlari` tablosuna kaydediliyor. Kasalar listesine ortak evrak formu, düzenleme ve kalıcı silme eklendi.
- Kontrol: ayrı test veritabanında `tests/test_kasa_evraklari.py` 11 test ve 3 ilgili regresyon testi başarılı. D2'de örnek kasa hareketleri salt okunur çözümlendi.
- Yedek: `%LOCALAPPDATA%\CinMuhasebe\YEDEK_KASA_EVRAK_20261228_115232`. Canlı mali kayıt değiştirilmedi. Saat tablosu ilk yeni finans hareketinde oluşacak.
- T1'de güncel kaynak 1.1.149 `.venv\Scripts\pythonw.exe main.py` ile ayrı pencerede açıldı (PID 10928); mevcut açık programlar kapatılmadı.
- Kalan: kullanıcının giriş yapıp Finans > Kasalar ekranını kontrol etmesi. Hizmet faturası ve alış iadesi tahsilatı için ayrı otomatik test yapılmadı.
- Kurulum, paket ve dağıtım yapılmadı. Kullanıcının **KONTROLLER TAMAM** mesajı bekleniyor.

## Önceki tamamlanan iş: faturada cari değişince bağlı kayıtların taşınması

- Talimat: `Cin_Muhasebe_Fatura_Cari_Degisikligi_Bagli_Odemeler_Kalici_Duzeltme_2026-12-26.txt`.
- Kurulum, paket ve dağıtım yapılmayacak. Tamamlanınca bu bilgisayarda güncel uygulama açılacak.
- Durum: kaynak düzeltmesi tamamlandı. Alış, satış, hizmet ve iade faturalarında cari değişikliği ortak taşıma servisine bağlandı; kasa/banka belge açma hatası düzeltildi.
- Kontrol: `tests/test_fatura_cari_tasima.py` içindeki 15 test ayrı test veritabanında başarılı.
- D2 canlı onarımı uygulandı: eski caride kalan ARAY000161 artık cari hareketi kaldırıldı; yeni carideki fatura, ODM-2026-0002 ödemesi ve tek kasa çıkışı korundu. Yedek: `%LOCALAPPDATA%\CinMuhasebe\YEDEK_CARI_DEGISIKLIK_20261228_104508`.
- T1'de güncel kaynak 1.1.149 `.venv\Scripts\pythonw.exe main.py` ile açıldı; D2 bağlantısı doğrulandı, giriş ekranında bekliyor. Açık kurulu program kapatılmadı.
- Kurulum, paket ve dağıtım yapılmadı. Kullanıcının **KONTROLLER TAMAM** mesajı bekleniyor.
