# Ekran kapanış / geri dönüş envanteri

Talimat: `Ekran_Kapanislari_ve_Geri_Donus_Cursor_Talimati.docx` (Rev. 2, 21.11.2026)

## Altyapı

| Bileşen | Dosya | Rol |
|---|---|---|
| Ortak kapanış | `ui_kapanis.py` | `alt_pencereyi_kapat`, `ust_pencereyi_geri_yukle`, `grab_guvenli_birak`, `destroy_ust_geri_yukle` |
| Ana menü sekmeleri | `ekran_yigini.py` | Açık ekranlar şeridi; sekme kapat → önceki |
| Menü arama | `menu_arama_ui.py` | Ctrl+K; `MENU_*` + `EK_MENU_KAYITLARI` |
| Ana çıkış | `app.MuhasebeApp.pencere_kapat_istegi` | Açık Toplevel varken çıkışı engeller |

## Kök neden (Hızlı Satış / Satış Faturası)

1. `HizliSatisPencere` `transient(parent)` ile açılıyordu; `_kapat` yalnız `destroy()` yapıyordu → üst iconic/arkada kalabiliyordu. **Düzeltme:** `alt_pencereyi_kapat`.
2. `SatisFaturasiDialog.destroy` üst geri yüklemeyi `satis_siparisi_ui.SatisSiparisiKarti`'ya atfediyordu; gerçek üst sınıf `app.SatisSiparisiDialog` idi ve `ui_kapanis` kullanmıyordu. **Düzeltme:** `app.SatisSiparisiDialog.destroy` → grab + `ust_pencereyi_geri_yukle`.

## `ui_kapanis` kullanan ekranlar

| Ekran | Sınıf | Dosya |
|---|---|---|
| Hızlı Satış | `HizliSatisPencere` | `hizli_satis_ui.py` |
| Satış siparişi (app) / fatura / iade | `SatisSiparisiDialog` (+ alt) | `app.py` |
| Satış sipariş kartı | `SatisSiparisiKarti` | `satis_siparisi_ui.py` |
| Satış irsaliyesi | ilgili Toplevel | `satis_irsaliyesi_ui.py` |
| Alış faturası | `AlisFaturasiDialog` | `alis_ui.py` |
| Alış sipariş / irsaliye | `_AlisSatirGirisi.destroy` | `alis_ui.py` |
| Cari kart | `CariDialog` | `cari_kart_ui.py` |
| Stok kart / birimler | `StokKartiDialog`, `StokBirimlerDialog` | `stok_ui.py` |
| Teklif | `TeklifDialog` | `teklif_ui.py` |
| Kasa makbuz | `KasaMakbuzDialog` | `kasa_makbuz_ui.py` |
| Hizmet faturası | `HizmetFaturaDialog` | `hizmet_fatura_ui.py` |
| Cari tahsilat/ödeme diyalog | `CariTahsilatOdemeDialog` | `app.py` |

## Özel davranış

| Ekran | Not |
|---|---|
| Ana uygulama X | Alt Toplevel açıkken lift; aksi halde `geri_git` / çıkış onayı |
| Gün Sonu → fatura | `hizli_satis_gun_sonu_ui` withdraw/deiconify zinciri korunur |
| Sekme içi sayfalar | `EkranYoneticisi.aktif_ekrani_kapat` → yığın |

## Kalan (sonraki tur / P1)

Finans virman/havale/KK-POS ödeme diyalogları, hızlı satış uydu pencereleri, cari dekont/açılış, banka ekstre — ham `destroy`; aynı yardımcıya bağlanacak.

## Menü arama

- `stok.fiyat_bilgi_guncelleme` → Stoklar › Fiyat ve Bilgi Güncelleme

## Test

- `tests/test_ui_kapanis.py`
- `tests/test_cari_kart_kapanis_odak.py`
- `tests/test_ana_panel_ekran_yigini.py`

## T1 canlı kontrol (kaynak — EXE yok)

1. `.venv\Scripts\pythonw.exe main.py` veya `tools/_tmp_ac_hizli_satis_kapanis.py`
2. Hızlı Satış → Esc/X → ana görünür/tıklanabilir
3. Satış faturası aç → kapat → üst kullanılabilir
4. Makbuz / teklif kapat → üst kullanılabilir
5. Ctrl+K → «fiyat bilgi»
