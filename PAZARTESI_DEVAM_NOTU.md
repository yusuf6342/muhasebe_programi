# Devam notu — 01.12.2026

Başlangıç: bu dosya. Yeni iş bu not okunmadan başlamasın.

## Çalışma kökü / dal

- **Aktif kök:** `C:\RayCalisma\muhasebe_programi`
- Dal: `feature/yerel-ag-postgresql` · uzak: `origin` (GitHub)
- T1 baglanti: DNM_D2 / `192.168.1.114` — koru
- Başlat: `T1_KAYNAK_AC.bat` veya `.venv\Scripts\pythonw.exe main.py`
- EXE / kurulum / USB: **yalnız kullanıcı açıkça isterse** (`.cursor/rules/t1-kaynak-canli-kontrol.mdc`)

## Bugün (01.12) kapanan işler — kontroller tamam

1. **Mevduat/KMH → Kredi Ödemesi / Kredi Kartı Ödemesi**  
   - `MevduatIslemleriDialog` Evraklar düğmeleri; mevcut `BankaKrediTaksitOdemeDialog` / `KkEkstreOdemeDialog` + hesap önseçimi  
   - İzole testler + T1 canlı kontrol OK

2. **Akbank EVB-KR-H132 Kasım taksidi + Kredi Planını Aç/Düzenle**  
   - Kasım satırı Excel’de ödenmemiş 13–36 diliminde planlanmamıştı (tasarım); 28010,54 ≠ plan 28010,56  
   - Krediler → plan düzenle UI + `odeme_plani_kaydet` / önizleme  
   - T1 canlı kontrol OK

3. **Tüm banka hesapları hareket listeleri** (`Cin_Muhasebe_Tum_Banka_Hesaplari_Cursor_Talimati_2026-12-01.docx`)  
   - KK: kaynak **İşlem tarihi** (+ Yansıma ayrı); planlı satırda işlem tarihi boş  
   - Ortak: sol tık sıralama, sağ tık operatör filtre (**Arasında**), şerit/11pt yazı  
   - Araç satırı birleşik (Excel / Ekstre / Filtreleri Temizle / Sütunlar)  
   - Mevduat/KMH, kredi, POS listelerinde aynı altyapı + İşlem tarihi etiketi  
   - Prefs: `EKRAN_KK_HAREKET` (+ mevduat/kredi/POS tanımları)  
   - Test: `tests/test_banka_hareket_listeleri_talimat.py`  
   - T1: Akbank Axess KK listesi kontrol OK · **EXE/USB yok**

## T1 EXE (01.12 — kullanıcı isteği)

- Kısayol: `Cin Muhasebe.lnk` → `%LOCALAPPDATA%\CinMuhasebe\DNM_D2\CinMuhasebe\CinMuhasebe.exe`
- Sürüm **v1.1.61** · SHA256 `62CBCD89…78FBDCE4`
- Yedek: `%LOCALAPPDATA%\CinMuhasebe\DNM_D2_GERI_20261201_100654`
- Firma: DNM — RAY MOBİLYA AKSESUARLAR ETÜD (D2) · baglanti korundu
- ANA/T2 / USB paket: **yapılmadı**

## Sırada — 02.12.2026

Devam notu: `YARIN_DEVAM_20261202.md`

02.12 Yapı Kredi açılışı ve 51 banka masrafı yazıldı. 08.11 Mevduat 73.285,45 TL. Kalan açık fark 9.412,82 TL. PAYTR 42.727,37 adayı ve adlı havaleler duruyor. POS onarımı duruyor. ANA/T2 dağıtım yok.

## Önceki (30.11) kapanan — özet

- Sürüm **1.1.60** commit `c36d745` · T1 EXE + USB/Dagitim paket  
- Stok Uyarıları — Tükendiği Tarih kolonu (kaynak)

## Kalıcı çalışma düzeni

- Kaynak canlı kontrol; EXE varsayılan kapalı  
- “KONTROLLER TAMAM” kapısı (`.cursor/rules/kontroller-tamam-bekle.mdc`)  
- PDF/yazıcı düzenine dokunma (talimat yoksa)

## Commit’e girmeyen

`baglanti_ayari.json`, `.venv/`, `dist/`, `build/`, USB ağaçları, `kurulum/...` büyük kanıt dosyaları, `tools/_tmp*`
