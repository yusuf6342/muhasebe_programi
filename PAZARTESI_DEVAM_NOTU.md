# Pazartesi devam notu — 28.11.2026 gün sonu

Başlangıç noktası: bu dosya. Yeni geliştirme bu not okunmadan başlamasın.

## Dal / depo

- Dal: `feature/yerel-ag-postgresql`
- Uzak: `origin` → `https://github.com/yusuf6342/muhasebe_programi.git`
- Çalışma makinesi: T1 (`DESKTOP-FL08BVD`)

## Tamamlanan düzeltmeler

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
| Kurulu EXE (masaüstü kısayol) | **1.1.59** — tahsilat + Fatura Listesi; banka seçim düzeltmeleri **yok** (bu işte EXE üretilmedi) |
| Kaynak kontrol | Repo `main.py` (`pythonw`) açıldı; baglanti = kurulu ile aynı (`192.168.1.114` / `cin_firma_dnm_d2_20260901`) |
| Banka seçim onayı | Kullanıcı UI kontrolü / açık onay **bekleniyor** |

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

1. Kullanıcı: kaynak programda Kasadan Bankaya (Enpara), virman, makbuz havale, KK ekstre hesabı kontrol → **onay**.
2. Onay sonrası (ayrı talimat): banka seçim düzeltmelerini içeren EXE üret → T1 güncelle → gerekirse USB Ana/T2.
3. Ana Makine / T2’nin 1.1.59 USB güncellemesini doğrula (henüz bu PC’den kurulmadı).
4. Onaysız yeni özellik / EXE / paketleme başlatma.

## Çalışma düzeni (sonraki oturumlar)

- EXE / kurulum / USB **ayrı talimata kadar erteli** (acil teslim hariç).
- Düzeltme sonrası: son kaynağı T1’de `pythonw main.py` (veya proje yöntemi) ile aç; mevcut firma/baglanti koru.
- Kurulu EXE ve masaüstü kısayoluna dokunma (talimat yoksa).
- Program gerçekten açılmadan “kontrole hazır” deme; açılış engeli varsa bildir.
- Kullanıcı kontrol onayı gelmeden sonraki talimata geçme.

## Commit’e girmeyen (diskte durur)

- `baglanti_ayari.json`, `.venv/`, `dist/`, `build/`, USB/EXE paket ağaçları
- `Banka_Guncelleme_Yedek/`, `kurulum/dnm_d2_20260901/` kanıt JSON/CSV, geçici `tools/dnm_d2/_tmp*`
- Veritabanı / yedekler / şifre dosyaları

Dosyalar silinmedi.
