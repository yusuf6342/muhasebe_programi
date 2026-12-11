# Devam notu — 10.12.2026

Firma DNM_D2 / `cin_firma_dnm_d2_20260901`. Canlıya deneme ödeme/satış yazma. Kaydet’e basma. EXE/USB yalnız kullanıcı isterse. T1: `.venv\Scripts\pythonw.exe main.py`.

## Bu sabah tamamlanan — Bosluk + ürün detayı + demirbaş/FIFO

Talimat: `Cin_Muhasebe_Panel_Bosluk_Kaldirma_Satis_Tutarindan_Urun_Detayi_Cursor_Talimati_2026-12-09.txt`

1. **Boşluk** — `kartlar_f` genişte 2. satır `minsize=0`; `orta_f` `pady=(2,0)`.
2. **Tek satır / ızgara** — `SATIR_YUKSEKLIK=24`, üç panel + detay penceresi `tek_satir_etiket` + ızgara.
3. **Tutara tıklayınca ürün listesi** — `urun_grubu_urun_detayi` + `UrunGrupSatisDetayPenceresi`.
4. **Demirbaş çıkarıldı** — işaretli grup + ad “Demirbaş/DEMİRBAŞLAR”; satış/FIFO/detay hariç.
5. **FIFO stok sütunu** — grup satırı + GENEL; satır toplamı = genel FIFO.
6. Test: `tests/test_urun_grubu_satis_ozet.py` (2 OK).
7. Masaüstü `Cin Muhasebe.lnk` → `.venv\Scripts\pythonw.exe main.py` (kaynak); açıldı.

## Kontrol (kullanıcı)

- Giriş: üst kartlar ↔ üç panel arası boş şerit yok mu?
- Ürün grupları panelinde bir **günlük/aylık tutara** tıkla → ürün listesi; toplam = hücre.
- Grup adına (▸) tıkla → tali/alt (ürün penceresi açılmasın).
- EXE kullanma; kaynak pencere açık kalsın.

## Koruma

OMK-2026-0142 3000 TL; FIFO uydurma; PDF/yazıcı; canlı deneme ödeme yazma; commit istenmedi.
