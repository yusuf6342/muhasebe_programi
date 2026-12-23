# Çalışma Durumu

Güncelleme: 23.12.2026 18:30 — 1.1.144 T1'de kurulu ve açık; paketler hazır, ana makine ve T2 kullanıcıda

## Tamamlandı: 1.1.144 teslimi (T1, Ana Makine + T2 paketi, commit/push)

- Ürün grupları paneli: 09.12.2026'da silinen "VİDA VE UÇ GRUBU" ve "MUTFAK VE BANYO AKSESUARLAR", 21.12.2026 açılışında `migration_rapor_grubundan` tarafından seçenek listesinde kalan adlarından boş kabuk olarak yeniden oluşturulmuştu. Dönüştürme artık yalnız gruba bağlanmamış kartların adlarını kullanır; panel de bu kabukları (elle açılmamış, kartı, alt grubu ve değeri olmayan) göstermez. Kayıtlar silinmedi, pasife alınmadı; toplamlar aynı.
- Kalan beş test: uygulama hatası bulunmadı. İkisi 1.1.15 öncesi taksit kuralını bekliyordu (artık bütün taksitler kendi vadesiyle karta yazılır; toplam ve hareket sayısı doğrulanıyor), biri tedarikçi bakiyesinin işaretini ters bekliyordu, biri açık kalemleri ham topluyordu (programın mutabakatıyla fark değişmiyor), biri bilgisayardaki bağlı veritabanını okuyordu (artık sabit listeyle çalışır). Beşi de geçti.
- Paket: `installer/build_guncelleme_paketleri.ps1` tek derlemeden iki paketi üretir. Güncellemede doğrulanmış yedek denetimi eklendi; `/IZOLE=1` ile denenirken kısayol ve kayıt defterine dokunulmaz.
## Tamamlandı, kullanıcı incelemesi açık: Makbuz tarihi eşitleme ve Kayıt Bilgisi düğmesi

- Satır tarihi salt okunur; geçerli makbuz tarihi değişince satır alanı ve bütün taslak satırlar eşitlenir. Eksik/geçersiz metin uygulanmaz, bugüne dönülmez. Kayıtlı makbuzu açmak satır tarihini değiştirmez (`kasa_makbuz_ui.py`).
- Şirket kartı taksidinde formda girilen ilk ödeme tarihi önceden kayda geçmiyordu, ilk vade satır tarihi oluyordu; artık saklanır ve tarih eşitlemesinden etkilenmez. POS valörü eski kuralla tahsilat tarihinden hesaplanır.
- Yeni alanlar `kasa_makbuzlari` ve `cari_virman_makbuzlari` tablolarında (açılışta boş eklenir, eski satır doldurulmaz): ilk kayıt / son değişiklik zamanı ve kullanıcısı. Zaman veritabanı sunucusundan; gösterim İstanbul. Günlük mevcut `muhasebe_islem_gecmisi` (`database/makbuz_kayit_bilgisi.py`, `makbuz_kayit_bilgisi_ui.py`).
- Güncelleme, saat tamamlama ve iptal değişiklik sayılır. Damga kayıtla aynı işlemdedir; başarısız kayıtta oluşmaz.
- Test (izole SQLite): yeni `test_makbuz_kayit_bilgisi` 12 testin hepsi geçti (birkaç koşuda; bir koşuda süreç `tcl9tk90.dll` içinde düştü, tekrarlarda görülmedi, neden kesinleşmedi). `test_tahsilat_makbuzu_ui` 19/19, `test_fatura_tahsilat_makbuzu` 23/23, `test_tahsilat_saati` 7/7.
- Bu özellik `BUILD_STAMP=20261223_172321` (1.1.143) derlemesindedir; `ChatGPT_Genel_Kurulum_1.1.143` paketinde yoktur. Canlı veritabanında (salt okunur sorgu) sütunlar oluşmuş, 1388 eski makbuzun kayıt alanları boş. Canlıda deneme makbuzu kaydedilmedi; PostgreSQL üzerinde ilk kayıt yazımı ve pencerenin kurulu programdaki görünümü doğrulanmadı.
## Tamamlandı, kullanıcı incelemesi açık: Satıştan iade — Ödeme Şekli ve Müşteriye İade Ödemesi

- "Geçmiş Satış Bilgisi" ve "Satışları Gör" tablolarında Ödeme Şekli kolonu (Fatura No yanında), ayrı Kolon Ayarları, seçili satışın ödeme özeti ve "Ödeme Detayı" penceresi.
- Kaynak: satış fatura kimliği → cari kapatma → makbuz / fatura içi tahsilat → kasa, banka, POS hareketi (`database/satis_odeme_kaynak_service.py`, yalnız okur). Bağ yoksa "Bilinmiyor / ödeme bağlantısı bulunamadı". Eşleşme fatura düzeyindedir.
- "Müşteriye İade Ödemesi": tek inceleme/onay penceresi (`iade_odeme_ui.py`). Tek kaynak ödemede yöntem, hesap ve tutar hazır gelir; karma ödemede tutarı kullanıcı dağıtır. Açık borç önce mahsup edilir. Fatura Virman için kasa/banka çıkışı yok; "Fatura ile Kapat".
- Kayıt: yeni tablo `satis_iade_odemeleri` (açılışta kendiliğinden eklenir), belge `{iade no}-O{n}`, ayrı muhasebe fişi. Kalan kayıt anında yeniden doğrulanır; aynı işlem ikinci kez yazılmaz.
- Banka/POS cihazıyla bağlantı yok; gerçek iade ayrıca yapılır.
- Test (izole): servis 21/21 (D gerçek cari virman makbuzuyla), ekran 5/5, gerçek fiş kancası 1/1; `test_satis_iade_onay_odeme_ui` ve `test_satis_iade_borc_kapatma` geçti; `test_satis_iade_gecmis` 24/27 (önceden bilinen aynı üç hata).
- Kalan: yeni tablo canlı PostgreSQL'de oluşmuş (salt okunur sorgu); ekranın kurulu programda göründüğü doğrulanmadı.

## Tamamlandı, kullanıcı incelemesi açık: Evrak kolonları ve Kolon Ayarları

- Alış/satış faturası, irsaliyeler, siparişler, alış iade: Fiyat Esası, İskonto Tutarı, Satır Matrahı, KDV Tutarı, Net Birim Fiyat ve dövizli ekranlarda döviz kolonları. Tercihler kullanıcı ve ekran bazında; PDF/yazıcı değişmedi. İrsaliyede döviz alanı yok.

## T1 teslimi

- Kurulu: `%LOCALAPPDATA%\CinMuhasebe\DNM_D2\CinMuhasebe\CinMuhasebe.exe`, 1.1.144, `BUILD_STAMP=20261223_180019`, kaynak commit `a3e1b0c`, SHA256 `1E81FD871380E6C6879CFE069F0A165764CAC9D1F7A69455B192BFC6DA10348B`.
- 23.12.2026 18:27'de `Cin Muhasebe.lnk` ile açıldı; firma DNM D2, yanıt veriyor, hata günlüğüne yeni kayıt düşmedi, `baglanti_ayari.json` aynı. Panel canlıda KULP GRUBU ile başlıyor; iki boş grup görünmüyor.
- Önceki program: aynı yerde `CinMuhasebe_1.1.143_yedek_20261223_182702`.
- Güncelleme öncesi firma + sistem yedeği: 23.12.2026 18:25, `%LOCALAPPDATA%\CinMuhasebe\yedekler\YEDEK_20261223_182519` (`pg_restore` listesi geçti). 18:00 yedeğinden sonra başka bilgisayardan kayıt girildiği için yenilendi.

## Paketler (aynı derleme)

- `kurulum\Teslim_1.1.144\Cin_Muhasebe_AnaMakine_T2_Guncelleme_1.1.144.exe` ve `.zip`; `Cin_Muhasebe_T1_Guncelleme_1.1.144.exe` ve `.zip`. Git'te değildir.
- İzole klasörde: yedeksiz veritabanında durdu, yedekli olanda kurdu, bağlantı dosyası aynı kaldı. Sonra yalnız yedek zamanı metni değişti.
- Ana makine ve T2'ye kurulmadı.

## 1.1.144 test sınırlamaları

- `--ekran-testi` kipi sonuçlanmadı (rapor yok, geçti sayılmaz): ana panel boştayken de sürekli çizim yaptığı için testin `app.update()` çağrısı dönmüyor. Aynı işlemci kullanımı (bir çekirdeğin yaklaşık %40'ı) 1.1.140 kaynağında da ölçüldü; nedeni araştırılmadı.
- Paketlenmiş EXE izole veride normal kipte giriş ekranına kadar açıldı. Fatura ve makbuz pencereleri (Kayıt Bilgisi düğmesi dahil) aynı commit'in kaynağıyla açıldı; kurulu EXE'de tıklanıp denenmedi.
## Gerçek kalanlar

1. Kolon Ayarları kurulu programda açılıp denenmedi (otomatik tıklama kısıtlı); örnek görüntüler izole veriyle alındı.
2. `tests.test_satis_iade_gecmis`: 24/27. Üç `DurumAkisiTest` hatası servis düzeyinde (onaysız faturada cari hareket sayısı 0; mükerrer numara ileti metni). Bu servislere bu işte dokunulmadı; neden araştırılmadı.
3. Döviz test süreci satış faturası penceresi açılırken iki kez takıldı (`fatura_yerlesim.govdeyi_sabitle`); sonraki tam koşuda tekrarlanmadı. Neden bilinmiyor.
4. Tahsilat Makbuzu'nun kurulu programda tam göründüğü doğrulanmadı.
5. Canlı PostgreSQL'de `fiyat_kdv_dahil` sütunları doğrudan sorgulanmadı; açılışta hata kaydı yok.


## 23.12.2026 test sonuçları (izole veri)

- Kolon işi, son düzenlemelerden sonra: `test_evrak_kolonlari`, `test_fatura_satir_kolon_prefs`, `test_fatura_sade_ui`, `test_fatura_kdv` toplam 27/27; `test_fiyat_komut_klavye` 5/5.
- Kolon işi, son yerleşim/genişlik düzenlemelerinden önce geçenler: `test_alinan_siparis` 27, `test_alis_kaynak_buton_sayim` 6, `test_fatura_satir_hucre_edit` 19, `test_fiyat_esas_bhd` 31, `test_satis_irsaliyesi_akis` 36, `test_alis_iade_faturasi_ui` 12, `test_satir_ici_urun_giris` 25, `test_satis_fatura_doviz_tutarlilik` 9.
- `tests.test_tahsilat_makbuzu_ui`: 19/19. `tests.test_fatura_tahsilat_makbuzu`: 23/23. Kapanış düzeltmesinden önce koştu; tekrarlanmadı.
- `tests.test_fiyat_esas_bhd`: 31/31. Altı ana evrak ekranında ekranın kendi `kaydet()` işlemi → yeniden açma dahil. Kapanış düzeltmesinden önce koştu.
- `tests.test_fatura_satir_hucre_edit` + `tests.test_satir_ici_urun_giris`: normal pencere kilidiyle 44/44.

## 23.12.2026 kod değişiklikleri

- `ui_kapanis.py`: açılır liste açıkken pencere kapatılınca `KeyError: 'popdown'` ile kapanış yarıda kalıyor, pencere ve kilidi asılı kalıyordu. Testlerdeki `grab failed` hatasının nedeni buydu.
- `fatura_satir_hucre_edit.py`: satış faturasında B/H/D tuş kilidi editör yerine pencereye bağlandı.
- `fatura_satir_hucre_edit.py`, `satir_ici_urun_giris.py`: uyarı kutusundan sonra ilk B/H/D basışının yutulması giderildi.
- İki klavye testi programın bilinçli davranışına göre düzeltildi: ilk ok yalnız seçimi kaldırır; aynı satırda 0,8 sn içinde ikinci stok kartı açılmaz.

## Korunacak önceki iş

- Makbuz: `kasa_makbuz_ui.py` `makbuz_id` hatası düzeltildi (`self._yeni_makbuz_acilisi`); kurulum hata verirse yarım pencere kapanır.
- B / H / D ve Net Tutar: ortak hesap, satır `fiyat_kdv_dahil`, altı ana evrak ve iade bağlantısı. Alış siparişinde dahil fiyata ikinci kez KDV eklenmesi düzeltildi.

## Tamamlanan önceki işler

- B/H/D harfinin hücreye yazılması (NumLock biti Alt sanılıyordu, `fiyat_esas_ui.py`); kullanıcı çalıştığını bildirdi
- Çalışma kapsamı kuralı: `.cursor/rules/aktif-is-kapsami.mdc`
- Ödeme geri yüklemesi, tahsilat saati ve 1.1.142 paket üretimi (yeniden incelenmeyecek)
- Borç/alacak dekont ve benzeri cari evrak açma/düzenleme/kalıcı silme; izole 9 test geçti
- 1.1.143 tek nihai kurulum: `kurulum\ChatGPT_Genel_Kurulum_1.1.143`
- T1 DNM_D2 kurulumu 1.1.142'den 1.1.143'e güncellendi; bağlantı dosyası korundu
- Alış faturası "İrsaliyeden Getir" / "Siparişten Getir": seçili tedarikçinin getirilebilir belge adedi ve renk; izole 6 test geçti; kullanıcı KONTROLLER TAMAM
