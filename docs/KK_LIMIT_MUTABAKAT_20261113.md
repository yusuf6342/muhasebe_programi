# Firma KK kullanılan / kullanılabilir limit — mutabakat (13.11.2026)

## Kök neden

| Alan | Eski kaynak | Sorun |
|------|-------------|--------|
| Üst bakiye (örn. −391.794,07) | `kredi_karti_isletme_bakiyesi` → bağlı KK hesabı ledger | Doğru borç |
| Tablo «Kullanılan / Kalan» | Yalnız `KrediKartiOdeme` + taksit (`donem_borclari`) | Plan yoksa **0 / tam limit** |

Enpara örneği: limit 524.100, ledger borç 391.794,07, plan borcu 0 → ekran Kullanılan=0 gösteriyordu.

## Yeni kural (`database/kk_limit_service.py`)

```
Kullanılan = bağlı_hesap_borcu + plan_only_borç
Kullanılabilir (hesaplanan) = Kart_Limiti − Kullanılan
```

- **Bağlı hesap borcu:** işletme bakiyesi negatifse `−bakiye` (abs körlemesi yok).
- **Plan-only:** ledger’da aynı `belge_no` olmayan açık plan kalanı (EVB plan-only); çift sayım yok.
- **Tek kart + tek KK hesabı** ve kalıcı eşleme yoksa: limit için geçici görüntüleme eşlemesi (yazılmaz).
- **Çoklu kart:** eşleşmemiş hesap borcu karta dağıtılmaz; uyarıda adet/tutar.
- Hareket listesi tarih filtresi güncel limiti değiştirmez.

## Beklenen örnek

`524.100,00 − 391.794,07 = 132.305,93` hesaplanan kullanılabilir limit.

## Dağıtım

Bu ara teslimde **EXE / kurulum yok**. Son ortak sürümde doğrulanacak.
