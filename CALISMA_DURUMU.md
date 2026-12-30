# Çalışma Durumu

Güncelleme: 30.12.2026 — sürüm 1.1.152, mobil 1.2.1

## Aktif iş: Birleşik tamamlama ve genel kurulum (t647u) — T1 kuruldu; ana makine, T2 ve mobil için somut engel var

Talimat: `Cin_Muhasebe_Birlesik_Tamamlama_ve_Genel_Kurulum_Talimati_2026-12-30.txt`. Çalışan arka plan işi yok.

| Konu | Geçerli istek | Gerçek durum | Kanıtlanan kontrol | Kalan somut adım/engel | Son sürüme dahil mi? |
|---|---|---|---|---|---|
| Cari dekontta zorunlu hizmet kartı ve yön | t647u §3 | Doğrulandı | 24 dekont/bakiye testi; izole PostgreSQL; EXE'de kayıt ve güncelleme | — | Evet |
| Cari yürüyen bakiye | t647u §4 | Doğrulandı | İzole kopyada 26 caride defter = net; EXE ekstre; mobil tarayıcı | — | Evet |
| En yeni işlem üstte | t584u / §5 | Doğrulandı | Kesişim koşusunda `test_islem_siralama` | — | Evet |
| Fatura düzeltme, dövizli iade, iadede cari | t609u / §6 | Doğrulandı | 4 yeni iade testi, 16 cari taşıma testi, EXE kabulü | Para birimi, kur veya gömülü ödeme açıkça değişirse eski yol; kaynağa bağlı ya da mahsuplu iadede cari değişmez | Evet |
| Evrak açılış hızı | t597u / §7 | Somut engel var (kısmi hedef) | Canlı salt okunur ölçüm: satış 3,1–7,3 sn | 1–2 sn hedefi; kalan süre çoğunlukla arayüz kurulumu | Evet |
| Kâr/Zarar tablosu | t568u, t611u / §8 | Doğrulandı | İzole kopyada 532 sorgu, 10,1 sn; dekont kesişimi | — | Evet |
| Mobil satış, tahsilat, Açık Hesap, kullanıcı/cihaz | t585u / §9 | Uygulandı, kontrol bekliyor | Kesişim koşusunda `test_mobil_satis_tahsilat` | Ana makinede kurulum ve gerçek telefon | Evet |
| Satış faturası lot seçimi | t605u / §10 | Doğrulandı | EXE'de çoklu lot + makbuz | Mobilde manuel lot seçici yok | Evet |
| Stok arama, pasif filtre, hareketsiz kart | t571u, t578u / §11 | Doğrulandı | Önceki 51 + 15 + 7 test; servis bağı kesişimi | — | Evet |
| Arızalı ürün / servis takibi | t641u / §12 | Doğrulandı (izole) | 15 test, izole PostgreSQL, EXE'de kabul, form, QR | DNM D2'de personel kartı açılmalı; mobil için ana makine kurulumu | Evet |
| Kredi ödeme ve masraf erişimi | 29.12 / §13.1 | Doğrulandı | Önceki 46/46 | — | Evet |
| Aylara Göre Ödeme Durumu / KMH | t587u / §13.2 | Doğrulandı | Kesişim koşusunda `test_kmh_ortak_tuketiciler` | QNB KMH limiti kullanıcı tarafından girilmeli | Evet |
| Finans menüsü ve ortak makbuz | t542u / §13.2 | Doğrulandı (kısmi kapsam) | Önceki 8/8; EXE'de makbuz listeleri | Gömülü ödeme yolları uyum katmanında (madde 11) | Evet |
| Konsinye, sarf, satın alma aktarımı | t572u, t573u, t576u / §13.3 | Doğrulandı | Önceki testler; EXE'de sarf listesi | — | Evet |
| İşlem saati, Valör Gün, manuel şifre | t561u, 29.12 / §13.3 | Doğrulandı | Önceki 12/12 + 66/66; `2f22eba` | — | Evet |
| Mobil bağlantı | t563u / §13.3 | Uygulandı, kontrol bekliyor | Önceki 6/6 | Ana makinede kurulum | Evet |
| Dört eski test ve iki EXE ekstre kontrolü | §14 | Doğrulandı | Aşağıdaki tablo | — | Evet |
| T1 güncellemesi | §17.1 | Doğrulandı | Eski kısayoldan 1.1.152, 192.168.1.114 bağlantısı | Kullanıcı girişi | Evet |
| Ana makine, T2, mobil servis | §17.2–17.3 | Somut engel var | Paket hazırlandı, izole prova geçti | Uzak kurulum erişimi yok; aktarılmadı, kurulmadı, telefonda denenmedi | Evet |

### Dekont ve yürüyen bakiye

- Ters yön gerçek kayıt hatasıydı: `dekont_cari_tutarlari` açık kalem yönünü (`acilis_anlami`) defter sütununa yazıyordu; tedarikçide alacak dekontu borç oluyordu. Artık Borç Dekontu her zaman borç + gelir, Alacak Dekontu her zaman alacak + gider.
- Dosyalar: `database/cari_dekont_kart.py`, `cari_dekont_service.py`, `cari_dekont_ui.py`, `gelir_gider_kaynak.py`, `muhasebe_entegrasyon.py`, `tests/test_cari_dekont_kart_bakiye.py`.
- Yürüyen bakiye belge numarasına göre hesaplanıp saate göre gösteriliyordu. `database/cari_yuruyen_bakiye.py` tarih, saat, kaynak ve kimlik sırasıyla hesaplar; saati bilinmeyen günün başındadır. Cari kart, ekstre ve mobil aynı hesabı kullanır.
- CANEX (13:20 yedeği): OMK-2026-0179 11:24:07 (16.120,77), ARAY000184 12:30 (8.364,55). Görseldeki 444,55'ten 7.920,00 farklı; veriye dokunulmadı.

### Test sonuçları (1.1.152)

| Test/akış | Gerçek neden | Yapılan işlem | Sonuç | Dağıtıma etkisi |
|---|---|---|---|---|
| `test_stok_hata_duzeltme::test_sayim_referans_zamanindan_sonraki_satis_korunur` | Güncel kural referans sonrası harekette eski sayımı reddediyor | `SayimReferansDegistiHatasi` beklenir; stok 6 ve sıfır sayım hareketi korunur | Geçti | Yok |
| `test_alis_iade_faturasi::test_mahsup_secimi_ve_sonradan_tahsilat` | Tedarikçi açık kalemi negatif saklanıyor | Yardımcı işareti çevirir; tutarlar aynı | Geçti | Yok |
| `test_alis_onay_tedarikci::test_otomatik_arama_turkce_klavye_fare_ve_ayni_isim` | Evrak seçicisi tüm cari türlerini kapsıyor; kod alanı metin kutusu | Beklenen liste ve alan erişimi güncellendi | Geçti | Yok |
| `test_alis_onay_tedarikci::test_yeni_tedarikci_kart_formu_ile_secilir_iptal_guvenli` | Aynı iki neden | Kart kodla seçilir, alan erişimi düzeltildi | Geçti | Yok |
| EXE müşteri ve tedarikçi ekstresi | Yardımcı metin kutusundan açılır liste değeri okuyordu | Yardımcı düzeltildi; belge, borç, alacak, bakiye karşılaştırılır | İkisi de geçti | Yok |
| Dekont ve bakiye / kesişim / cari taşıma / iade | — | İzole SQLite | 24, 50/50, 16/16, 4/4 geçti | Yok |
| İlk kaynak ekran testi | SQLite kipi verilmedi, canlı D2'ye bağlandı | Girişte durdu; ağ bağlantısını reddeden koruma eklendi | 8 boş yeni tablo erken oluştu, mali kayıt yok | Yok |
| Kaynakta tam ekran testi | Tk erişim ihlaliyle kapandı | Odaklı kontroller ve EXE koşusu | Kaynak koşusu tamamlanmadı; EXE 42/42 | Yok |
| İlk derleme `20261230_143235` | QR etiket için reportlab barkod modülü eksikti | `c304b23`, yeniden derleme | Geçti | Hatalı aday dağıtılmadı |

### Ölçümler

Canlı salt okunur ilk/tekrar sn: satış 4330 7,27/3,14; 4299 5,39/4,85; 4280 3,76/3,25; alış 476 5,39/2,07; satış iade 257 3,04/2,47; satış sipariş 2,10/2,12; alış sipariş 2,36/2,04; alış irsaliye 2,60/2,24. Satışta yaklaşık 100 sorgu, 0,7–2,8 sn veritabanı. Bu turda yeni hız iyileştirmesi yapılmadı. Kâr/Zarar izole kopyada 532 sorgu, 10,1 sn.

### Teslim kaydı 1.1.152

- Commit `dd68b01`, `c304b23` (`origin/feature/yerel-ag-postgresql`). Mobil API/web 1.2.1, en düşük istemci 1.1.0.
- Derleme `C:\CinMuhasebeDerleme\20261230_144108\dist\CinMuhasebe`; EXE 29.097.071 bayt `4A062F2381BAAAC5F5DC3F9D4971EF07DFB0812CCC58166B8C0AF79737559D65`; 1019 dosya takımı `15C28806F01FAF2EAECE14B6F7209CBC03725B79899A6B9FFB284E733F68F642`.
- EXE kabulü 42/42: `%LOCALAPPDATA%\CinMuhasebe\kontrol\exe_kabul_1.1.152.txt`.
- Paket `kurulum\Teslim_1.1.152` ve `C:\Users\cigde\Downloads`. EXE 109.178.955 bayt `118B7616FC4CB5B9DD93836A053801D5768255C36AC6D3D2070770536A3416A7`; ZIP 108.611.955 bayt `CD2BB63DC4BF79B10F84C72608D97C0080C999BE315CEB4CE31641DD80B3C495`; mobil `F69186708871234E4B08E02C788273BCCC559DBBE024D980B7CE5C35F4DB9D4D`. İmzasız.
- İzole prova: hatada geri alma, 1.1.151 → 1.1.152 T2, aynı sürümü ana makine rolüyle uygulama, mobil adım yalnız ana makinede, sürüm düşürme engeli, ayar koruma.
- Yedek `kurulum\dnm_d2_20260901\yedek\kurulum_oncesi_20261230_144526` (sistem 277.335, firma 4.456.670 bayt).
- Canlı şema `cari_dekont_kart` 1 ve `cin_cari_dekont_koru` tetikleyicisi. Finans, cari, stok ve fatura toplamları aynı. Eski sürümler diğer işlerde çalışır; yeni cari dekont yazamaz ve kartlı dekontu değiştiremez.
- T1: hedefte kuruldu, eski kısayoldan açıldı, giriş ekranında. Geri dönüş `CinMuhasebe_1.1.151_yedek_20261230_144108`.
- Ana makine, T2, mobil: yalnız hazırlandı.

## Arızalı ürün / servis takibi (t641u) — 1.1.152 sürümünde

- Talimat: `Cin_Muhasebe_Arizali_Urun_Servis_Takibi_Cursor_Talimati_2026-12-29.txt`.
- Erişim: Aktivite › Arızalı Ürün / Servis Takibi; cari kartı Hızlı İşlemler › Servis Kayıtları; stok kartı › Servis Geçmişi; mobil Özet ekranı.
- Akış: kabul → servise gönderim (kargo/yolda) → servis teslim aldı → dönüş → kontrol → müşteriye teslim. Kısmi miktar, aksesuar, yönlendirme, doğrudan teslim, değişim, istisna, tekrar arıza, gerekçeli düzeltme, teklif/onay, mali belge bağı, ekler, üç form, QR etiket, WhatsApp metni, filtre, hatırlatma ve özetler.
- Emanet ayrı izlenir; stok, FIFO, cari, kasa ve muhasebe hareketi üretilmez.
- Ortak kaynaklar: personel, cari ve stok kartları, `fatura_no_sayaclari` (SRV-YYYY-NNNN), `ortak_islem`, yetki ve denetim, hatırlatma notları, stok kartı kullanım kontrolü, yazdırma altyapısı, mobil işlem anahtarı ve şifreli taslak deposu.
- Yeni dosyalar: `database/servis_takip_sema.py`, `database/servis_takip_service.py`, `servis_takip_ui.py`, `servis_takip_cikti.py`, `mobil/servis_takip.py`, `mobil/web/servis.js`, `tests/test_servis_takip.py`, `tests/test_servis_takip_ui.py`, `tests/test_servis_mobil_web.py`.
- Değişen: `database/modul_sema.py`, `database/stok_kart_kullanim_service.py`, `stok_kart_islem_ui.py`, `ana_panel_ui.py`, `aktivite_ui.py`, `cari_kart_ui.py`, `stok_ui.py`, `mobil/sunucu.py`, `mobil/okuma.py`, `mobil/web/*`.
- Şema: altı yeni `servis_*` tablosu; mevcut tablolar değişmez.
- Kontrol (izole SQLite): 12 senaryo, mobil API, masaüstü ekran akışı ve başsız tarayıcıda mobil web akışı geçti. Canlıya deneme kaydı yazılmadı.
- Sınırlar: DNM D2 yedeğinde (13:20) personel kartı yok. Mobilde değişim, istisna, düzeltme, yeni teklif ve çıktı yok (masaüstünde). Şube/depo kısıtlı mobil kullanıcıya kapalı. Android kabuğunda fotoğraf yalnız kamerayla. İzole PostgreSQL kopyasında akış denendi.
- T1: 1.1.152 ile kurulu. Ana makinedeki mobil servis güncellenmedi.

## İş takibi (t579u: `Cin_Muhasebe_Yarim_Isleri_Tamamlama_ve_Talimat_Takibi_2026-12-29.txt`)

Dal `feature/yerel-ag-postgresql`. Çalışan arka plan kontrolü yok. Arayüz kuyruğuna erişimim yok; yalnız bu konuşmaya ulaşan talimatlar uygulanır.
Ortak ekler: t575u (sıra ve onaysız devam), t577u (yalnız ilgili CİN Muhasebe penceresi görüntüsü).

### 1. Stok arama, pasif stok filtresi, Stok Durumu kolonu (t571u) — Doğrulandı

- Kaynak: `Cin_Muhasebe_Stok_Arama_Pasif_Rapor_Durum_Kolonu_SON_2026-12-25.txt` (Downloads kopyası). Son ek: t575u.
- Tamamlanan: tam barkod eşleşmesinin aynı değeri stok kodu taşıyan kartı gizlemesi ve 100 sonuç sınırı giderildi; pasif filtresi ve Stok Durumu kolonu eklendi.
- Dosyalar: `database/stok_kapsam.py`, `stok_kapsam_ui.py`, `database/search_service.py`, `database/stok_service.py`, `urun_sec_ui.py`, `satir_ici_urun_giris.py`, `stok_liste_ui.py`, `app.py`, stok rapor servis ve ekranları.
- Doğrulama: 51 arama testi ve `tests/test_stok_kapsam.py` 15/15 geçti.
- Sonraki adım: kullanıcı girişinden sonra Stok Kartları ekranında pasif filtresi ve Stok Durumu kolonunun incelenmesi.

### 2. Konsinye satış–alış bağlantısı (t572u) — Doğrulandı

- Kaynak: `Cin_Muhasebe_Konsinye_Satis_Alis_Baglantisi_Cursor_Talimati_2026-12-17.txt`. Son ek: t574u (tek çalışma).
- Tamamlanan: cari arama, satışta konsinye kaynak seçimi, onayda kesin alım, bekleyen alış faturası hazırlığı.
- Dosyalar: `database/konsinye_satis_service.py`, `database/konsinye_service.py`, `database/models/konsinye.py`, `konsinye_kaynak_ui.py`, `konsinye_ui.py`, satış/alış/hızlı satış servis ve ekranları.
- Doğrulama: `tests/test_konsinye_satis_alis.py` ve `tests/test_konsinye.py` geçti (16:11 regresyonu).
- Sonraki adım: kullanıcı girişinden sonra Konsinye ekranının incelenmesi. D2'de canlı konsinye teslimi yok.

### 3. Sarf tüketim fişi (t573u) — Doğrulandı

- Kaynak: `Cin_Muhasebe_Sarf_Tuketim_Fisi_Cursor_Talimati_2026-12-19.txt` (Downloads kopyası). Son ek: t574u (tek çalışma).
- Tamamlanan: liste, form, taslak/onay/iptal, FIFO çıkışı, muhasebe ve kâr/zarar bağlantısı, A4 çıktı.
- Dosyalar: `database/models/sarf_tuketim.py`, `database/sarf_tuketim_service.py`, `sarf_tuketim_ui.py`, `sarf_tuketim_cikti.py`, `stoklar_ui.py`, `menu_arama_ui.py`, muhasebe ve rapor bağlantıları.
- Doğrulama: `tests/test_sarf_tuketim.py` 5/5; liste, form ve A4 izole ortamda görsel kontrol edildi. `test_muhasebelestirme_envanter`, `test_fatura_satir_kolon_prefs`, `test_evrak_kolonlari` geçti.
- Sonraki adım: kullanıcı girişinden sonra Stoklar → Sarf Tüketim Fişleri ekranının incelenmesi.

### 4. Satın alma siparişinden irsaliye ve faturaya aktarım (t576u) — Doğrulandı

- Kaynak: `Cin_Muhasebe_Satinalma_Siparisinden_Alis_Faturasi_Cursor_Talimati_2026-12-17.txt`. Son ek: yok.
- Tamamlanan: aktarım servisi, miktar sınırları, satır kimliği koruma, sipariş formu/liste düğmeleri, seçim ve bağlı belge pencereleri kodlandı.
- Dosyalar: `database/alis_siparis_aktarim_service.py`, `alis_siparis_aktarim_ui.py`, `alis_ui.py`, `app.py`, `alis_liste_ui.py`, `fatura_satir_kolon_prefs.py`, `database/alis_siparisi_service.py`, `alis_irsaliyesi_service.py`, `alis_faturasi_service.py`, `fatura_kalici_sil_service.py`, `alis_irsaliye_stok_service.py`, `satin_alma_hub_service.py`, `satin_alma_talep_service.py`, `database.py`, `models/alis_siparisi.py`, `models/alis_irsaliyesi.py`.
- Şema: `alis_irsaliyesi_satirlari.iskonto_orani_2/_3`, yeni `alis_aktarim_istekleri`.
- Doğrulama: `tests/test_alis_siparis_aktarim.py` 8/8; ilgili regresyon 37 geçti, 3 önceden var olan hata. Sipariş formu, takip sekmesi, seçim penceresi ve faturadaki Kaynak Sipariş düğmesi izole ortamda görsel kontrol edildi.
- Sonraki adım: kullanıcı girişinden sonra kayıtlı bir alış siparişinde İrsaliyeye Aktar ve Faturaya Aktar düğmelerinin incelenmesi.

### 5. Hareketsiz stok kartında birim değişikliği, güncelleme ve kalıcı silme (t578u) — Doğrulandı

- Kaynak: `Cin_Muhasebe_Hareketsiz_Stok_Birim_Guncelleme_Kalici_Silme_Talimati_2026-12-29.txt`. Son ek: yok.
- Tamamlanan: ortak kullanım kontrolü, hareketsiz kartta ana birim değişikliği, kart ve listede Kalıcı Sil, belge yazıcılarıyla ortak kilit.
- Dosyalar: yeni `database/stok_kart_kullanim_service.py`, `database/stok_kart_kilit.py`, `stok_kart_islem_ui.py`; `database/stok_service.py`, `database/models/stok.py`, `stok_ui.py`, `app.py`, `entegrasyon/stok_import.py`, `excel_aktarim/importers/stok_karti.py`.
- Şema: yeni `stok_kart_islemleri` tablosu ilk birim değişikliği veya kalıcı silmede oluşur.
- Doğrulama: `tests/test_stok_kart_kullanim.py` 7/7; ilgili stok kartı, konsinye, sarf ve aktarım kontrolleri geçti. Form ve pencereler izole ortamda görsel kontrol edildi. D2 salt okunur: AMBALAJ PAT PAT NAYLON (id 3387) engelsiz; değiştirilmedi.
- Sonraki adım: kullanıcı girişinden sonra Stok Kartları listesinde ve kart formunda Kalıcı Sil ile Ana Birim alanının incelenmesi.

### 6. İşlem listelerinde en yeni tarih/saat üstte (t584u) — Doğrulandı

- Kaynak: `Cin_Muhasebe_Islem_Listeleri_En_Yeni_Saat_Ustte_Ek_Talimat_2026-12-29.txt`. Son ek: yok.
- Tamamlanan: ortak tarih/saat sıralaması. Tarih ↓, doğrulanmış işlem saati ↓, eşitlikte kaynak türü ve kimlik ↓. Saati bilinmeyenler günün sonunda. Sınırlı listelerde sınır gününün tamamı sıralanıp sonra kesilir. Tarih/Saat başlıkları birlikte sıralar; elle seçilen sıralama ve seçim yenilemede korunur.
- Dosyalar: yeni `database/islem_siralama.py`, `islem_liste_sira_ui.py`, `tests/test_islem_siralama.py`; `giris_paneli_ui.py`, `database/giris_ozet_service.py`, `sutun_alti_filtre_ui.py`, `ui_tablo_siralama.py`, `app.py`, `fatura_liste_pencere.py`, `alis_iade_ui.py`, `kasa_makbuz_ui.py`, `tahsilat_evraklari_ui.py`, `banka_hareketleri_ui.py`, `banka_hareket_araclar_ui.py`, `finans_ui.py`, `database/finans_service.py`, `pos_islemleri_ui.py`, `gelir_gider_ui.py`, `gider_fisi_ui.py`, `gider_kart_odeme_ui.py`, `kar_zarar_tablo_ui.py`, `gelir_tablosu_ui.py`, `gider_rapor_ui.py`, `satis_kar_analiz_ui.py`, `cari_kart_ui.py`, `cari_urun_arama_ui.py`, `tedarikci_evrak_ui.py`, `sarf_tuketim_ui.py`, `konsinye_ui.py`, `satis_siparisi_ui.py`, `satin_alma_ui.py`, `hizli_satis_gun_sonu_ui.py`, `hizli_satis_iptal_ui.py`, `fon_ui.py`, `personel_ui.py`, `personel_kart_ui.py`, `ana_panel_ui.py`, `mobil/okuma.py` ve ilgili servisler.
- İstisna: Satış Faturaları listesinde «Açık ve onaysız faturalar — tüm tarihler» grubu üstte kalır; her grup kendi içinde en yeni üstte.
- Kapsam dışı: kart listeleri, özet ve analiz raporları, plan/vade/taksit listeleri, cari ve stok ekstreleri, çek/senet portföyü, kullanıcı işlem ve iptal raporları, muhasebe fiş listeleri, fatura içi ödeme satırları.
- Doğrulama: `tests/test_islem_siralama.py` 16/16. D2 salt okunur: Net satış — bugün en yeni saatle açıldı; RAY-01876 15:22, RAY-01874 15:04, RAY-01873 15:01, RAY-01872 15:00, RAY-01871 14:01 bu sırada. Toplam ve kayıt sayısı değişmedi.
- T1: son kaynak 17:58'de `.venv\Scripts\pythonw.exe` ile açıldı. Girişten sonra «Net satış — bugün» penceresi kendiliğinden açılır.
- Sonraki adım: kullanıcı girişinden sonra açılan «Net satış — bugün» penceresinin incelenmesi.

### 7. KMH'nin tüm ilgili ekran ve raporlara ortak bağlanması (t587u) — Doğrulandı

- Kaynak: `Cin_Muhasebe_Aylara_Gore_Odeme_Durumu_KMH_Eksigi_Kalici_Duzeltme_2026-12-16 (1).txt` (`Downloads` kopyası). Son ek: t607u (devam).
- Kök neden: Aylara Göre Ödeme Durumu raporu KMH ay sonu planını hiç okumuyordu.
- Tamamlanan: `kmh_ay_sonu_plan_service` ortak kaynak oldu. Aylık raporda KMH filtresi, «Tümü» kapsamı, «İçinde KMH», Aç/Öde ve 15 sn yenileme. Giriş özeti ve ödeme takvimi aynı TL kuralını ve değişim imzasını kullanır. Banka kartı, bilanço, dönen sermaye ve gelir fişi önizlemesi aynı KMH tanımına bağlandı; döviz KMH ayrı gösterilir.
- Dosyalar: `database/kmh_ay_sonu_plan_service.py`, `odeme_durumu_service.py`, `giris_ozet_service.py`, `odeme_takvimi_service.py`, `donen_sermaye_service.py`, `finans_service.py`, `rapor_service.py`, `gelir_fisi_service.py`, `odeme_durumu_ui.py`, `odeme_takvimi_ui.py`, `finans_ui.py`, yeni `tests/test_kmh_ortak_tuketiciler.py`.
- Doğrulama: `tests/test_kmh_ortak_tuketiciler.py` 10/10 (898,42 → 300 ödeme sonrası 598,42, üç ekranda eşit). D2 salt okunur 30.12.2026: açık KMH 0,00; üç ekran 154.343,81. 16.12 kesiti: giriş 420.694,47, takvim ve aylık 397.019,88; fark 23.674,59 kredi kalemi. BVR-2026-0063/0064 yerinde. Regresyon 64 geçti, 5 hata (değişmeyen yollar, aşağıda).
- Açık: QNB — KMH/MEVDUAT −888,73, limit tanımsız olduğu için plana girmez. Mobilde KMH planı yok; aylık raporun dışa aktarımı yok. Akbank sınıflandırmasına dokunulmadı.
- Sonraki adım: kullanıcı kontrolü.

### 8. Mobil satış, tahsilat makbuzu, Açık Hesap, kullanıcı ve cihaz (t585u) — Doğrulandı

- Kaynak: `Cin_Muhasebe_Mobil_Satis_Tahsilat_Makbuzu_Acik_Hesap_Kullanici_Cihaz_Talimati_2026-12-29.txt`. Son ek: t586u (mesai sonu durdurma).
- Tamamlanan: mobil satışta «Faturadan Sonra Tahsilat» / «Açık Hesap» seçimi; fatura kaydından sonra kaynak faturaya bağlı makbuz formu; fatura kaydı kendiliğinden tahsilat oluşturmaz. Kullanıcı oturumdan, cihaz sunucudaki istemci kaydından alınır. Mobil ve PC'de Tahsilat Makbuzları ile Satışı Giren, Kayıt Kaynağı, Cihaz görünür.
- Dosyalar: yeni `database/kayit_kaynagi.py`, `database/fatura_makbuz_listesi.py`, `fatura_kaynak_ui.py`, `tests/test_mobil_satis_tahsilat.py`; `mobil/sunucu.py`, `mobil/islem.py`, `mobil/ticari.py`, `mobil/makbuz.py`, `mobil/alti.py`, `mobil/__init__.py`, `mobil/web/app.js`, `formlar.js`, `alti.js`, `style.css`, `sw.js`; `app.py`, `fatura_yerlesim.py`, `fatura_liste_pencere.py`, `giris_paneli_ui.py`, `makbuz_kayit_bilgisi_ui.py`, `database/database.py`, `database/satis_faturasi_service.py`, `database/hizli_satis_service.py`, `database/makbuz_kayit_bilgisi.py`, aktarım yolları.
- Şema: yeni `belge_kayit_kaynaklari`; mobil sunucu kaydında `istemciler`.
- Doğrulama: `tests/test_mobil_satis_tahsilat.py` 7/7, `tests/test_mobil_alti.py`, `tests/test_mobil_api.py` geçti. İzole ortamda 390×844 mobil akış ve aynı kayıtların PC görünümü kontrol edildi (1.200,00 fatura, 1.000,50 tahsilat, 199,50 kalan). `test_satis_fatura_baslik_gorunur`, `test_tahsilat_hesabi_sutunu` geçti.
- 30.12 regresyonu (`test_makbuz_kayit_bilgisi`, `test_giris_paneli_ui`, `test_sutun_alti_evo_filtre`, `test_fatura_yerlesim`): 64 geçti.
- Açık: `test_fatura_yerlesim` 1093×560'ta «Diğer İşlemler» görünmüyor; tek başına çalışınca test numara çakışması veriyor. Mobil 1.2.0 ana makine paketinde; gerçek telefonda denenmedi.
- Sonraki adım: kullanıcı kontrolü.

### 9. Fatura, sipariş ve irsaliye açılış hızı ve hata düzeltme (t597u) — Doğrulandı

- Kaynak: `C:\Users\cigde\Downloads\Cin_Muhasebe_Fatura_Siparis_Irsaliye_Acilis_Hizi_ve_Hata_Duzeltme_Talimati_2026-12-29.txt`. Son ek: t607u (devam).
- Tamamlanan: tablo ızgarası ve yerleşim hesapları azaltıldı; cari özet, kapatma ve ödeme sorguları toplu okunuyor; şema kontrolü tekrarlanmıyor; cari özet arka planda. `evrak_acilis.py` çift açılışı engeller, yarım pencereyi kapatır ve hatayı gösterir.
- Dosyalar: yeni `evrak_acilis.py`, `tests/test_evrak_acilis.py`; `app.py`, `alis_ui.py`, `alis_iade_ui.py`, `hizmet_fatura_ui.py`, `satis_siparisi_ui.py`, `satis_irsaliyesi_ui.py`, `fatura_yerlesim.py`, `treeview_excel_cizgi.py`, `cari_borc_alacak_ozet.py`; `database/` altında `cari_bakiye_service`, `cari_ortalama_valor_service`, `cari_service`, `kapatma_izleme_service`, `fatura_kart_odeme_service`, `alis_faturasi_service`, `invoice_scan_message_service`, `proje_service`.
- Ölçüm (ilk/tekrar sn): satış 4330 12,22/9,08 → 7,52/5,37; 4299 30,95/29,45 → 6,70/5,82; 4280 8,82/9,25 → 4,16/4,01; alış 476 8,58/6,02 → 5,73/2,86; alış 302 4,97/5,19 → 2,83/3,33; satış iade 257 7,37/6,72 → 4,39/3,54; satış sipariş 78 3,43/3,34 → 2,61/2,36.
- Doğrulama: 51 test geçti; 65 caride önce/sonra fark 0.
- Açık: faturalarda 1–2 sn hedefine ulaşılmadı. T2 ölçülmedi. Alış sipariş/irsaliye ve hizmet faturası için önce ölçümü yok.
- Sonraki adım: kullanıcı kontrolü.

### 10. Satış faturası lot seçimi kontrolü ve düzeltmesi (t605u) — Doğrulandı

- Kaynak: `C:\Users\cigde\Downloads\Cin_Muhasebe_Satis_Faturasi_Lot_Secimi_Kontrol_ve_Duzeltme_Talimati_2026-12-29.txt`. Son ek: t607u (devam).
- Kök neden: satış satırında lot seçme ekranı ve çoklu lot kaydı yoktu. `lot_no` otomatik dolan bir tercihti, yetmezse sessizce FIFO'ya düşüyordu; hızlı satış `lot_id` alanını kullanmıyordu.
- Tamamlanan: «Lot Seç» düğmesi, «Lot No» sütunu (çift tık) ve satır menüsü; tek/çoklu lot; katı doğrulama; irsaliye payı; iade aynı lota; sürüm çakışması ve tekrar istek koruması; denetim izi.
- Dosyalar: yeni `database/satis_lot_service.py`, `satis_lot_ui.py`, `tests/test_satis_lot_secimi.py`; `app.py`, `fatura_satir_kolon_prefs.py`, `fatura_satir_hucre_edit.py`, `fatura_satir_araclar.py`, `satir_ici_urun_giris.py`, `fatura_barkod_ui.py`, `mobil/ticari.py`; `database/` altında `satis_faturasi_service`, `stok_service`, `satis_iade_faturasi_service`, `fatura_no_service`, `hizli_satis_service`, `konsinye_satis_service`, `fatura_kalici_sil_service`, `alis_irsaliye_stok_service`, `stok_kart_kullanim_service`, `stok_kart_kilit`, `database`.
- Şema: yalnız yeni `satis_lot_tahsisleri`, `satis_lot_iadeleri`, `satis_fatura_guncelleme_istekleri`.
- Doğrulama: `tests/test_satis_lot_secimi.py` 16/16 (izole SQLite; biri gerçek fatura ekranı akışı). İlgili regresyon 80 geçti, 3 bilinen `test_satis_iade_gecmis` hatası. D2 salt okunur: 5 üründe lot listesi 0,04–0,25 sn; 8 eski fatura satırının lotları bulundu.
- Sınırlar: satış rezervasyonu ve fatura kopyalama özelliği yok (satır çoğaltma test edildi). Eşzamanlılık SQLite'ta denendi. Mobil lot seçimi sunmaz; manuel lotlu faturayı düzenleyemez. Hızlı satışta yetersiz lot barkodu satışı durdurur.
- Sonraki adım: kullanıcı kontrolü.

### 11. Finans sol menüsü, makbuz listeleri ve ortak altyapı (t542u) — Uygulandı, kontrol bekliyor

- Kaynak: `Cin_Muhasebe_Finans_Kasalar_Makbuzlar_Ortak_Altyapi_Talimati_2026-12-26.txt` (Downloads kopyası). 28.12.2026'da inceleme aşamasında kesilmişti; 30.12'de tamamlandı.
- Menü: Finans → Kasalar, Tahsilat Makbuzları, Ödeme Makbuzları, Bankalar, Banka Hareketleri. Sol menü ve Finans ana ekranı aynı yönlendirmeyi kullanır.
- Dosyalar: yeni `database/ortak_makbuz_service.py`, `ortak_makbuz_ui.py`, `makbuz_liste_ui.py`, `tests/test_ortak_makbuz.py`; `ana_panel_ui.py`, `finans_ui.py`, `kasa_makbuz_ui.py`, `app.py`, `alis_ui.py`, `database/finans_service.py`, `database/satis_faturasi_service.py`.
- Ortak kayıt: onaylı satış faturasına sonradan girilen tahsilat ve onaylı alış faturasına girilen nakit/havale ödemesi tek makbuz olarak yazılır.
- Liste: makbuzlar, eski ODM/THS, fatura içi ödemeler, havale, POS, firma kartı, virman ve KK çekimi kaynak kimliğiyle bir kez görünür. Filtreler tüm kayıtlarda çalışır.
- Kalıcı Sil: yetki, sürüm ve kilit kontrolü; tek veritabanı işlemi; denetim izi ve numara rezervi; eski açık form silinen ödemeyi geri getirmez.
- Doğrulama: `tests/test_ortak_makbuz.py` 8/8. D2 salt okunur 3.496 tahsilat, 633 ödeme; ODM-2026-0002 bulundu.
- Uygulanmayan: fatura oluşturulurken girilen gömülü ödemeler, hizmet, iade ve hızlı satış ödemeleri mevcut kayıt yolunda kalır ve listede uyum katmanıyla görünür. Döviz, desteklenmeyen hesap, tedarikçi dışı cari ve finans yetkisi olmayan kullanıcı eski yolu kullanır. Faturaya bağlı POS ve eşleşmeyen eski aktarım kayıtları listeden silinmez. Canlı onarım yapılmadı.

### 12. Son teslim: T1 kısayol/EXE ve Ana Makine–T2 paketi (t608u → t610u → t635u) — Doğrulandı

- Kaynak: `Cin_Muhasebe_Isler_Tamamlaninca_T1_Kisayol_AnaMakine_T2_Kolay_Kurulum_USBsiz_2026-12-29.txt` (30.12.2026 güncel metin).
- Sürüm 1.1.151 (önceki en yüksek 1.1.150). Mobil API/web 1.2.0, en düşük istemci 1.1.0.
- Yedek: `kurulum\dnm_d2_20260901\yedek\kurulum_oncesi_20261230_114326` (sistem 276.573, firma 4.406.686 bayt); izole PostgreSQL'e geri yüklendi.
- Şema: `database/modul_sema.ek_tablolari_hazirla` yalnız `belge_kayit_kaynaklari` ve üç lot tablosunu ekler; yabancı anahtar yok, PostgreSQL kilidiyle tek sefer. İzole kopyada finans, cari, stok ve fatura toplamları değişmedi. Eski EXE bu tabloları kullanmaz.
- Kesişim: 6 lot testi, mobil satış-tahsilat senaryosu, evrak açılış + cari taşıma 22/22.
- Kurulum: rol seçimi, sürüm düşürme engeli, SHA-256 doğrulama ve geri alma, yalnız ana makinede `CinMuhasebe_MobilAPI` güncellemesi.
- Güncel yedek (aradaki yeni kayıtlar için): `kurulum\dnm_d2_20260901\yedek\kurulum_oncesi_20261230_132023` (sistem 276.895, firma 4.409.474 bayt), içerik listesi doğrulandı.
- Commit `d092c41`, `origin/feature/yerel-ag-postgresql` dalına push edildi.
- Derleme `C:\CinMuhasebeDerleme\20261230_131243\dist\CinMuhasebe`; EXE 28.700.337 bayt, SHA-256 `98C1E603389C2D49E3170F1326302D605C7F8B89D178DC9693122AE9E0E571DF`.
- EXE kabulü (izole SQLite, `%LOCALAPPDATA%\CinMuhasebe\kontrol\exe_kabul_1.1.151.txt`): 37 kontrol geçti. Çoklu lot + makbuz, 1,34 sn açılış, 72.000 → 79.920, değişikliksiz kayıt, satışta 600 fark, kaynak sütunları. 2 ekstre kontrolü eski test yardımcısı hatası (giriş kutusunda `-values` okuyor).
- Canlı şema: dört ek tablo ilk açılışta eklendi; finans, cari, stok ve fatura sayıları/toplamları aynı.
- T1: `%LOCALAPPDATA%\CinMuhasebe\DNM_D2\CinMuhasebe\CinMuhasebe.exe` 1.1.151, eski `Cin Muhasebe.lnk` ile açıldı, DNM D2. Bağlantı dosyası aynı. Geri dönüş `CinMuhasebe_1.1.150_yedek_20261230_131243`.
- Paket `kurulum\Teslim_1.1.151` ve `C:\Users\cigde\Downloads`. EXE 108.677.553 bayt `CA8132B9A5B24199F38AD2D2B66595C3CD1F6FD4919892A8E331DFE7544462D7`; ZIP 108.109.529 bayt `C6D25F32DC5293F2D1B78B5B19BBA1E44A52BB39E227246CE2024DDC5AD5A42C`. İmzasız.
- İzole kurulum: 1.1.150 → 1.1.151, otomatik rol, tekrar kurulum, mobil adım yalnız ana makinede, hatada geri alma, sürüm düşürme engeli, ayar koruma.
- Mobil 1.2.0 aynı commit'ten (`71607097F7677BE6C413C68F3B71D5BC912CDD45B8046D3C6F6F601EBE5ADE61`). Ana makine ve T2'de kurulmadı; gerçek mobil servis güncellemesi ve telefon denemesi bekliyor.

### 13. Tüm faturalarda satır ekleme ve düzeltme (t609u) — Doğrulandı

- `database/fatura_duzeltme_service.py`, `fatura_duzeltme_ui.py`; alış, satış ve iade servis/ekranları ile mobil bağlandı. Listeden açılan satış faturasında eski numaranın kalması giderildi.
- İzole ekran denemesi geçti (72.000 → 79.920; tahsil edilmiş satışta yalnız 600 fark). İzole PostgreSQL kopyasında 3 alış + 3 satış faturası doğru.
- 1.1.152'de dövizli iade ve iadede cari değişikliği fark yoluna alındı; sınırlar en üstteki tabloda. Mobil JS yalnız gözle incelendi.
- Mobil ve ekran regresyonu (mobil satış/tahsilat, mobil altı, uzlaşma, iade ekranları, satır düzenleme): 56/56 geçti.
- Servis regresyonu: `test_fatura_duzeltme` 10/10, `test_satis_lot_secimi` 16/16. Yarıda kesilen koşunun kalanı tamamlandı (cari taşıma, ortak makbuz, iade borç kapatma 28/28). 116 testin 112'si geçiyor; kalan 4 hata 1.1.152'de giderildi.

### Başarısız testlerin sonucu

İlk koşu (30.12 11:41, izole SQLite, `pytest -q` ile 10 finans test dosyası): 112 geçti, 6 başarısız. Altı hata 1.1.150 (`2f22eba`) ayrı kopyasında aynı. 7.500 / 195.000 karşılaştırması bu sonuçlarda yoktu.

| Test | Gerçek neden | Kanıtlanan kapsam | Yapılan düzeltme | Son sonuç | Dağıtıma etkisi |
|---|---|---|---|---|---|
| `test_1_tahsilatsiz_kaydet_cari_var_stok_yok` | 01.11 kuralı (`08f9c14`) 17.11'de (`7f9f947`) değişti: onaysız kayıt cari yazmaz | Eski beklenti, 1.1.150'de aynı | Aynı cari tutarı onaydan sonra doğrulanır | Geçti | Yok |
| `test_2_400_tahsilat_kaydet` | Aynı kural değişikliği | Eski beklenti, 1.1.150'de aynı | 400 tahsilat taslakta korunur, mali etki onayda doğrulanır | Geçti | Yok |
| `test_3_5_tekrar_kaydet_onay_tekrar` | Aynı kural değişikliği | Eski beklenti, 1.1.150'de aynı | Onay kaldırma etkiyi geri alır, tekrar onay bir kez yazar | Geçti | Yok |
| `test_satis_alis_hizmet_gider_iade_listeleri` | Liste arka planda yükleniyor; birleşik gider kimliği; eksik test bağlaması | Test ortamı, 1.1.150'de aynı | Bekleme, tür+kimlik ve eksik bağlamalar eklendi | Geçti | Yok |
| `test_virman_havale_kart_odeme_pos_listeleri_inceleme_ve_fis` | POS listesi POS İşlemleri ekranına taşındı | Eski ekran beklentisi, 1.1.150'de aynı | Belge ve tutar yeni ekranda, durum servisten doğrulanır | Geçti | Yok |
| `test_kasa_karti_muhasebe_hesabi_alani` | Alan adı `hesap_adi` olmuş | Test ortamı, 1.1.150'de aynı | Alan erişimi güncellendi | Geçti | Yok |
| `test_s06_kismen_satilmis_alis_fiyat_mali_duzeltilebilir` | t609u genel miktar engelini kaldırdı | Bilinçli kural değişikliği | Satılanın altı reddedilir, üstü farkla uygulanır | Geçti | Yok |
| `test_onay_hareket_uretmez_tekrar_kaydetme_cogaltmaz` | t609u onaylı faturada yerinde düzeltmeye izin verdi | Bilinçli kural değişikliği | Onay korunur, tek hareket, eski sürüm reddedilir | Geçti | Yok |
| `test_onayli_belge_dogrudan_duzenlenemez` | t609u aynı kuralı iadeye uyguladı | Bilinçli kural değişikliği | Kaynağı aşan iade reddedilir, geçerli fark uygulanır | Geçti | Yok |
| `test_onay_akisi_kilit_ve_yeniden_acma` | 1.1.150'de kayıt FK hatası veriyordu; yeni yolda kayıt geçti, test eski işaret ve KDV bekliyordu | Eski hata giderildi | Beklenti aynı dosyadaki %0 KDV ve negatif işaret kuralına uyarlandı | Geçti | Yok |

### 1.1.150 Kâr/Zarar «Hesaplanıyor» incelemesi (t611u) — Doğrulandı

- Neden eski raporun kendisi: ilk başarılı hesaptan sonra aynı programda tek yazma olunca `_yokla` her 2 sn'de yeni tam hesap başlatıp öncekilerin sonucunu atıyor. Tek hesap ~30.800 sorgu (çoğu `fifo_cikis_sinifla`).
- Canlı PostgreSQL salt okunur: bekleyen kilit yok, `select 1` ~5 ms. Testler canlı veritabanına bağlı değildi. 1.1.151 kaynağında tek hesap ve ~530 sorgu.

### Önceden var olan kontrol hataları

- `tests/test_muhasebelestirme_ayarlari.py` 6 hata: kurulum `schema_hazirla(yeni_firma=True)` ile genel muhasebeyi kapalı bırakıyor.
- `tests/test_stoklar_menu_raporlar.py`: rapor kartı sayısı 18, test 16 bekliyor; `RAPOR_KARTLARI` bu oturumda değişmedi.
- `tests/test_gelir_tablosu_smm_mutabakat.py` ve `tests/test_gider_raporlari.py` (2 test): hazır firma veritabanı bekliyor.
- `tests/test_alis_zinciri.py` 3 hata: iki testte tedarikçi bakiyesi işareti eksi; kayıtlı alış faturasını yeniden kaydederken lot barkodu bağlı lotun silinmesi FK hatası veriyor (`fatura_girislerini_geri_al` ve lot barkodu yolu bu işlerde değişmedi).
- `tests/test_stok_karti_birim_arama.py::test_kaydet_yeni_olusturur_tekrar_tik_mukerrer_acmaz`: test ortamında stok kart türü tanımlı değil. Tür tanımlanıp seçilince iki kayıt da başarılı.
- `tests/test_satis_fatura_liste_ekran.py::test_01_liste_takvim_filtre_baslik_ac_kapat`: test nesnesinde `belgeden_satis_faturasi_olustur` yok.
- `tests/test_banka_hesap_ekstre_service.py::test_finans_ui_mevduat_hareket_yardimcilari_tk`: Excel başlığı «İşlem tarihi», test «Tarih» bekliyor.
- `tests/test_sol_menu_satislar.py` 3 hata: menü anahtarları değişmiş.
- `tests/test_satis_iade_gecmis.py` 3 hata: onaysız faturada cari hareketi ve numara çakışması mesajı beklentisi.
- `tests/test_odeme_durumu_bes_ay.py` 3 hata yalnız birleşik koşuda; tek başına 15/15 (30.12).
- `test_bakiye_isaret_gosterim.py::test_banka_ozet_yonleri` ve `test_odeme_takvimi.py::test_eski_kesimli_odeme_yalniz_bagli_taksit_ve_karta_mahsup_edilir`: 1.1.150 (`2f22eba`) kaynağında da aynı hata (30.12).

### Ortak teslim durumu

- 1–11. işler ve aşağıdaki kâr/zarar, işlem saati, mobil bağlantı değişiklikleri 1.1.151 kaynağında (madde 12).

## Kâr/Zarar Tablosu altı dönem, görünüm ve hesap (t568u) — tamamlandı

- Talimat: `Cin_Muhasebe_Giris_Kar_Zarar_Mobil_Sonrasi_2026-12-28 (1).txt`.
- Korunan: yeni giriş paneli, «Eski Eski Giriş Ekranı» düğmesi, `database/rapor_donem.py`, mobil kod.
- Hesap: `database/kar_zarar_tablo_service.py`, yeni `database/gelir_gider_kaynak.py`, `database/kar_zarar_izleme.py`; `rapor_service.py`, `gelir_tablosu_detay.py`, `gider_rapor_service.py`, `gelir_fisi_service.py`, `banka_dekont_service.py`, `satis_kar_analiz_service.py`.
- Ekran: `kar_zarar_tablo_ui.py`, yeni `rapor_izleyici_ui.py`, `gelir_tablosu_ui.py`, `satis_kar_analiz_ui.py`.
- Kural: `.cursor/rules/giris-kar-zarar-tablosu.mdc` genişletildi.
- Testler: `tests/test_kar_zarar_tablosu.py` + `tests/test_kar_zarar_ekran.py` + `tests/test_satis_kar_analiz.py` 27/27.
- D2 salt okunur: ilk yükleme ~13–16 sn (önce ~68 sn), tekrar açılış ~0,1–1,5 sn. 1920×1080 %100 ölçekte 14 pt ile kaydırmasız sığdı.
- Kanıt: `%LOCALAPPDATA%\CinMuhasebe\kontrol\kar_zarar_20261229.png`.
- T1: son kod 14:29'da açıldı (giriş bekliyor). 13:24'teki eski pencere kapatılmadı.
- Veri eksikleri: 147 satırda maliyet çözülemedi; D2 veri kapsamı 01.09.2026'da başlıyor; RAY-01510'da 0,02 TL birim fiyat yuvarlama farkı.
- 1.1.151 sürümüne dahil.

## Tüm işlemlerde İşlem Saati + Valör Gün (t561u) — tamamlandı

- Talimat: `Cin_Muhasebe_Tum_Islemlerde_Islem_Saati_Cursor_Talimati_2026-12-25`.
- İşlem saati: `database/islem_saati.py`, `finans_zaman_service.py`, `olay_zaman_service.py` (yeni `islem_olay_zamanlari`), `tahsilat_saati.py`, finans/cari/fatura/iade servisleri, `mobil/ticari.py`, `mobil/makbuz.py`, aktarım kapsamı.
- Listeler: `giris_paneli_ui.py` liste türleri; özet ve plan listelerinde İşlem Saati yok. Kart ve kredi hareketlerine İşlem Saati eklendi (`finans_ui.py`, `fatura_satir_kolon_prefs.py`, `banka_hareket_araclar_ui.py`).
- Valör Gün: `database/valor_gun_service.py`, `valor_gun_ui.py`; giriş cari özetleri, `app.py` müşteri bakiye, `satin_alma_ui.py` tedarikçi bakiye.
- Kalıcı kural: `.cursor/rules/islem-saati-valor-gun.mdc`.
- Testler: `tests/test_olay_zamani_valor_gun.py` 12/12; ilgili regresyon 66/66; iade testi geçti. `test_banka_hesap_ekstre_service.py` içindeki «Tarih» başlığı beklentisi bu işten önce de hatalıydı.
- D2 salt okunur: OMK-2026-0172 14:26:05, OMK-2026-0173 15:25:54. M0527 14, M00118 33, M0073 67 kartla aynı. Hesaplanamayan valör: müşteri alacak 15, tedarikçi borç 11.
- T1: son kod 14:00'te ikinci pencerede açıldı (giriş bekliyor). 13:24'teki eski pencere kapatılmadı.
- 1.1.151 sürümüne dahil.

## Kâr/Zarar bağlantı kopması (t564u)

- Ana makine PostgreSQL 17.11 (192.168.1.114) 29.12.2026 12:52:46'da yeniden başladı. Küme istatistikleri 12:52:50'de sıfırlanmış; bu düzgün olmayan kapanışa işaret ediyor.
- Sunucu günlüğü T1'den okunamadı: `\\192.168.1.114\C` erişim engelli, `cin_app` günlük okuma yetkisiz.
- Bu oturumun komutlarında canlı PostgreSQL'i durdurma/yeniden başlatma yok; canlı sorgular salt okunurdu.
- `kar_zarar_tablo_ui.py`: hata sonrası «Hesaplanıyor» kalkar, eski rakam gösterilmez, bağlantı dönünce yeniden hesaplanır.
- `database/satis_kar_analiz_service.py`: FIFO çıkışları toplu okunur; haftalık karşılaştırma birebir aynı.
- Testler: 15/15. D2 salt okunur tam rapor ~68 sn'de hesaplandı.
- Açık kaynak uygulama (13:24) bu değişikliklerden önce açıldı; kapatılmadı.

## Mobil giriş bağlantısı (t563u)

- `melih` hesabı aktif ve DNM_D2 yetkili. Mobil API'ye ait veritabanı bağlantısı görülmedi.
- Kaynakta yeniden deneme, bağlantı süre sınırı ve ayrı hata mesajları eklendi; 6/6 test geçti.
- Düzeltme 1.1.151 ana makine paketindeki mobil güncellemede; ana makinede kurulum bekliyor.

## Önceki tamamlanan iş: kredi ödeme ve masraf erişimi, manuel şifre, sürüm 1.1.150

- Talimat: `Cin_Muhasebe_Kredi_Odeme_Masraf_Tum_Ekranlar_Ek_Talimat_2026-12-29.txt` ve manuel şifre belirleme.
- Ortak erişim `database/kredi_erisim_service.py` ve `kredi_erisim_ui.py`.
- Sürüm 1.1.150 T1 kurulumu ve `2f22eba` commit (önceki oturum).