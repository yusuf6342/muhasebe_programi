# Gün sonu denetim — 30.11.2026 (sürüm 1.1.60)

Son kullanıcı düzeltmeleri öncekilerin önüne geçer. Kaynak: `C:\RayCalisma\muhasebe_programi`.

| Madde | Durum | Kanıt / not |
|-------|--------|-------------|
| A Yerel çalışma | Tamam | Repo `C:\RayCalisma\muhasebe_programi`; T1 kaynak/`d2_pg_oturum`; EXE dağıtım bu turda |
| B Hizmet işlemleri | Tamam | Giriş satış özeti+ayrıntı `hizmet_gelir` hariç; gelir tablosu/hizmet raporları korunur |
| C Valör | Doğrulanamadı | Bu turda canlı valör ekranı yeniden açılmadı; önceki kod/testler duruyor |
| D Stok tür/grup | Doğrulanamadı | Bu turda UI yeniden doğrulanmadı |
| E Fiyat/Bilgi güncelle | Doğrulanamadı | Toplu fiyat istem dışı geri alma bu turda yeniden uygulanmadı |
| F Makbuz | Doğrulanamadı | Bu turda makbuz çıktısı yeniden açılmadı |
| G Pencere kapanış | Doğrulanamadı | Bu turda HS/SF kapanış yeniden test edilmedi |
| H Alış Faturası | Tamam | İşlemler/Çoğalt/Toplu Fiyat (hedef SF, hücre, resize) — önceki tur + kullanıcı KONTROLLER |
| I KK/banka belge | Tamam | EVB/KKD routing + Axess tarih aralığı özet/gruplama — kullanıcı KONTROLLER |
| J Net satış | Tamam | Ayrıntı+özet hizmet hariç; 27 belge / 19.520,00 canlı eşleşme |

## Bu turda kodla tamamlananlar
- Fatura kapanma şekli / Gün Sonu ödeme durumu ortak kaynak
- Net satış ayrıntı + giriş satış özeti hizmet hariç
- KK tarih aralığı özet etiketleri + ödeme tek mali etki; sahte ekstre üretimi sertleştirildi
- Müşteri analiz, banka EVB, alış toplu fiyat (önceki turlar, doğrulanmış)

## Dağıtım
- Sürüm: **1.1.60**
- Kritik açık yok sayılan zorunlu maddeler: A, B, H, I, J tamam; C–G bu turda yeniden canlı doğrulanmadı (önceki kabul + kod mevcut).
