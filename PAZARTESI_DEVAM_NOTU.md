# Devam notu — 30.11.2026

Başlangıç noktası: bu dosya. Yeni geliştirme bu not okunmadan başlamasın.

## Çalışma konumu (30.11.2026 — OneDrive dışı)

- **Aktif kök:** `C:\RayCalisma\muhasebe_programi` (Cursor workspace buraya taşındı)
- Eski OneDrive yolu arşiv/pointer: `...\OneDrive\Belgeler\GitHub\muhasebe_programi\TASINDI_OKU.txt`
- İlk kopyada `paket/` + `dist*` + `build*` hariç (yeniden üretilebilir); kaynak + `.git` + `.venv` + `kurulum` yerel
- `baglanti_ayari.json` aynı (DNM_D2 / `192.168.1.114`) — DB değiştirilmedi
- Başlat: `T1_KAYNAK_AC.bat` veya `C:\RayCalisma\CinMuhasebe_Kaynak_T1.lnk`
- OneDrive: HKCU Run kaldırıldı + StartupApproved kapalı; Masaüstü/Belgeler yedek + Unlink için kullanıcı adımları: `C:\RayCalisma\ONEDRIVE_KULLANICI_ADIMLARI.txt`
- Cursor ~14M satır: çoğunlukla `kurulum/` altı büyük JSON/CSV yedekleri (~12M satır tahmini), ardından `.venv` / `dist` metinleri — OneDrive eşitleme artefaktı değil

## Dal / depo

- Dal: `feature/yerel-ag-postgresql`
- Uzak: `origin` → `https://github.com/yusuf6342/muhasebe_programi.git`
- Çalışma makinesi: T1 (`DESKTOP-FL08BVD`)

## Tamamlanan düzeltmeler

### 5) Hizmet gelirleri + hizmet kartları normal belgelerde (kaynak; EXE yok)

Talimat: `Cin_Muhasebe_Hizmet_Gelirleri_ve_Hizmet_Kartlari_Cursor_Talimati_2026-11-26.docx`

- KA / brüt kâr / net satış: `HizmetFaturasi` GELIR/GELIR_IADE maliyet 0 ile dahil (`HESAPLAMA_SURUM=1.3`); GT’de çift sayım kaldırıldı
- Giriş özeti satış bölümüne hizmet gelir faturaları eklendi
- Normal satış/alış satırına `hizmet_id` / `hizmet_satiri`; onayda stok yok; **Hizmet Ekle** (tüm türler)
- Test: `tests/test_hizmet_gelir_rapor_dahil.py` + kalıcı kâr testleri geçti
- T1: `tools/_tmp_ac_hizmet_gelir_kontrol.py` — HSG000002 açık
- EXE/USB yok
- Kural: `.cursor/rules/kontroller-tamam-bekle.mdc` (KONTROLLER TAMAM kapısı)

### 4) Tüm cari kartlar — Açılış Bakiyesi + Borç/Alacak Dekontu (kaynak; EXE yok)

Talimat: `Cin_Muhasebe_Tum_Cari_Kartlar_Acilis_ve_Dekont_Cursor_Talimati_2026-11-27.docx`

- `database/cari_dekont_service.py` — hedef/fark açılış (CAB), borç/alacak dekont (CBD/CAD); istek anahtarı; muhasebe fişi yok (MVP)
- `cari_acilis_ui.py` / `cari_dekont_ui.py` — diyaloglar
- `cari_kart_ui.py` — Açılış Bakiyesi düğmesi; Hızlı İşlemler → Borç/Alacak Dekontu; hareket filtreleri
- **T1 hata (30.11):** Alacak/Borç Dekontu yalnız başlık, içerik boş — `net_bakiye()` dict dönüyor; `bakiye > 0` TypeError; form `__init__` yarıda kalıyordu. Düzeltme: `_net_tutar` + form kurulum try/except (boş pencere bırakmama).
- Birim test: `tests/test_cari_dekont_acilis_fark.py` (5 geçti); smoke Müşteri/Tedarikçi/Personel (kayıt yok)
- T1 canlı: `tools/_tmp_ac_cari_alacak_dekont.py` — **Alacak Dekontu — M00001** açık (kullanıcı görsel onayı bekleniyor)
- Bu işte EXE / kurulum / USB üretilmedi

### 3) Banka hareketleri Cari / Banka — virman karşı hesabı (kaynak; EXE yok) — TAMAMLANDI

Talimat: `Cin_Muhasebe_Virman_Cari_Banka_Cursor_Talimati_2026-11-27.docx`

- Sütun adı **Cari / Banka** (mevduat/KMH hareket listesi, Excel, hesap ekstresi)
- Virman satırlarında belge kaynak/hedef ilişkisinden karşı banka alt hesabı
  (`FinansService.mevduat_hareketleri` + `banka_hesap_cari_banka_metni`)
- Cari tahsilat/ödeme satırlarında cari kodu–unvan korundu; sahte cari yok
- İlişkisiz eski/EVB bacak: `Karşı hesap bilgisi eksik` (açıklamadan tahmin yok)
- Birim test: `tests/test_mevduat_virman_cari_banka.py`
- **T1 canlı kontrol (kullanıcı, 30.11.2026): sonuç doğru — iş kapatıldı**
- Bu işte EXE / kurulum / USB üretilmedi

### 1) Acil tahsilat + Fatura Listesi (kurulu 1.1.59)

- Hızlı Satış / fatura tahsilatında `No module named 'database.banka_pos_birlestir'` → `database/pos_hesap_adi.py` ayrıldı; PyInstaller `hiddenimports` güncellendi.
- Fatura Listesi donması: iki fazlı yükleme + `uygun` UnboundLocalError düzeltmesi.
- T1 kurulu EXE **1.1.59** güncellendi; baglanti korundu.
- USB: `D:\CinMuhasebe\GUNCELLE.cmd` paketi 1.1.59 ile eşlendi (SHA doğrulandı). Ana Makine [2] / T2 [3] bu PC’de kurulmadı; kullanıcı USB’den güncelleyecek.

### 2) Banka hesabı seçimleri — MEVDUAT_KMH denetimi (kaynak; EXE yok)

Kapsamlı tarama ve ortak filtre düzeltmesi yapıldı (banka/ad/ID yaması yok):

- `FinansService._kby_hedef_uygun_mu` / `banka_yatirim_hesaplari` → birleşik `MEVDUAT_KMH` + eski türler
- Virman, tahsilat/ödeme havale listeleri, gider fişi / haftalık havale
- KK ekstre ödeme hesabı UI + servis doğrulama
- Kredi taksit ödeme hesabı (`ODEME_HESAP_ALT_TURLERI` + sıfır bakiyeyi gizlememe)
- POS aktarım hedefi çözümleme / kayıt
- Bütçe nakit sınıflaması, banka hesap ekstresi tür kontrolü
- UI etiket / varsayılan seçim (`finans_ui`, `kasa_makbuz_ui`, `kk_ekstre_ui`)

Canlı DNM_D2 salt okuma: **Enpara Mehmet Can** KBY listesinde `MEVDUAT_KMH` (hesap 28) + KK görünüyor; POS/Krediler KBY’de yok.

İzole birim test: `tests/test_banka_hesap_secim_mevduat_kmh.py` + `tests/test_tahsilat_havale_mevduat_kmh.py` geçti.

## T1’de çalışan sürüm

| Katman | Durum |
|--------|--------|
| Kurulu EXE (masaüstü kısayol) | **1.1.59** — tahsilat + Fatura Listesi; banka seçim + Cari/Banka virman **yok** (EXE üretilmedi) |
| Kaynak kontrol | Repo `main.py` (`pythonw`); baglanti = kurulu ile aynı (`192.168.1.114` / `cin_firma_dnm_d2_20260901`) |
| Cari / Banka virman | Kullanıcı T1 onayı **tamam** (30.11.2026) |
| Banka seçim (MEVDUAT_KMH) onayı | Kullanıcı UI kontrolü / açık onay **bekleniyor** (önceki iş) |

## Ana Makine / T2 USB teslimi — gerçek durum

- USB paket (1.1.59 tahsilat): hazır / T1’de GUNCELLE doğrulandı.
- Ana Makine ve T2: bu oturumda kurulum **çalıştırılmadı**; güncelleme USB `GUNCELLE.cmd` → `[2]` / `[3]` ile kullanıcıya kaldı.
- Banka hesabı seçim düzeltmeleri için **yeni EXE / USB yok** (talimat gereği ertelendi).

## Banka hesabı genişletilmiş denetim

| Madde | Uygulandı mı? |
|-------|----------------|
| Proje geneli tarama (eski MEVDUAT/KMH karşılaştırmaları) | Evet — uygulama kodunda düzeltildi; tools/geçici scriptler bilinçli bırakıldı |
| KBY / BNC / virman / havale / makbuz / gider / KK ekstre / kredi ödeme / POS hedef | Evet (servis + ortak filtre) |
| Hızlı Satış / fatura tahsilat ortak listeler | Ortak `tahsilat_hesaplari` / `odeme_hesaplari` zaten `mevduat_kmh_turu_mu`; bu turda UI yeniden tıklanmadı |
| Canlı sahte işlem / kayıt bütünlüğü yazım testleri | Yapılmadı (talimat: sahte işlem yok) |
| Kullanıcı T1 UI onayı | Bekliyor |

## Eksik işler / sıradaki talimat

1. Kullanıcı: kaynak programda Kasadan Bankaya (Enpara), makbuz havale, KK ekstre hesabı kontrol → **onay** (MEVDUAT_KMH seçim işi).
2. Ayrı talimat gelince: banka seçim + Cari/Banka düzeltmelerini içeren EXE üret → T1 güncelle → gerekirse USB Ana/T2.
3. Ana Makine / T2’nin 1.1.59 USB güncellemesini doğrula (henüz bu PC’den kurulmadı).
4. ~~Tahsilatı Kaydet penceresi~~ — uygulandı (30.11.2026); T1 kullanıcı onayı bekleniyor.
5. ~~Cari açılış + borç/alacak dekont~~ — uygulandı (30.11.2026); T1 kullanıcı onayı bekleniyor.
6. Onaysız yeni özellik / EXE paketleme başlatma.

## Çalışma düzeni (kalıcı — 30.11.2026 onay)

Kural dosyaları: `.cursor/rules/t1-kaynak-canli-kontrol.mdc`,
`.cursor/rules/rebuild-exe-after-changes.mdc` (EXE varsayılan kapalı).

- EXE / kurulum / USB: **yalnız kullanıcı ayrıca istediğinde**.
- Her iş sonunda: son kaynağı T1’de `pythonw main.py` ile aç; mevcut firma/baglanti koru; ilgili ekranı açık bırak.
- Kurulu EXE / masaüstü kısayoluna dokunma (talimat yoksa).
- Eski EXE’yi doğrulama sayma; açılış engeli varsa bildir.

## Commit’e girmeyen (diskte durur)

- `baglanti_ayari.json`, `.venv/`, `dist/`, `build/`, USB/EXE paket ağaçları
- `Banka_Guncelleme_Yedek/`, `kurulum/dnm_d2_20260901/` kanıt JSON/CSV, geçici `tools/dnm_d2/_tmp*`
- Veritabanı / yedekler / şifre dosyaları

Dosyalar silinmedi.
