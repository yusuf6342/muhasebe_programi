# Cari Valör Hesaplama Yönergesi

Sürüm: 1.1 (2026-11-27 talimatı)  
Yetkili kaynak: `database/cari_ortalama_valor_service.py`

## Tanımlar

| Sembol | Anlam |
|--------|--------|
| T | Hesap tarihi (varsayılan: bugün, Europe/Istanbul iş günü) |
| I | Belgenin ekonomik başlangıç tarihi (belge/işlem tarihi) |
| V | Vade (yoksa esas vade = I; vade farkı ayrı ölçüdür) |
| P | Ödeme/tahsilatın mali işlem tarihi (kapatma kayıt zamanı değil) |

Net bakiye = Toplam Borç − Toplam Alacak.  
Pozitif → BORÇ yönü; negatif → ALACAK yönü. Cari türünden yön varsayılmaz.

## Açık kalan valör

Her açık parça i için: `h_i = T − I`, ağırlık = kalan tutar `r_i`.

```
AcikValorGun = Σ(r_i × h_i) / Σ(r_i)
```

- Kapanmış parçalar girmez.
- Kısmi ödemede kalan parça orijinal I tarihini korur (yaş sıfırlanmaz).
- Eşleşmemiş avans/fazla ödeme kendi yönünde, kendi işlem tarihinden yaşlanır; fatura diliminden ayrı tutulur.
- Açık kalem yoksa sonuç yokluk bilgisidir; geçerli 0,00 gün “kayıt yok” değildir.

## Kapanan valör

Her geçerli kapanma parçası k için: `g_k = P − I`, ağırlık = kapanan tutar `a_k`.

```
KapananValorGun = Σ(a_k × g_k) / Σ(a_k)
```

- Aynı gün kapanma → 0,00; paydada kalır.
- Gerçek ön ödeme (P < I, geçerli eşleştirme) → negatif gün; abs veya 0’a çevrilmez (`ON_ODEME`).
- Teknik açılış/DEVIREN aktarımı (`ACILIS_AKTARIM` / `kapanan_valor_haric`) pay ve paydada yok.
- Kısmen kapanan belgenin kapanan parçası burada, kalanı açık valörde.

## Kapatma önceliği

1. Kayıtlı geçerli `CariKapatma` (MANUEL / BELGE / IADE / MAHSUP / BAGLI / VIRMAN)
2. Aynı belge içi borç+alacak
3. Kalan tutar için FIFO (tarih → belge_no → id)

Uygulama zorla tüm hesapları FIFO’ya çevirmez; Excel örneği yalnız yöntem referansıdır.

## Para birimi ve yuvarlama

- Her para birimi ayrı havuz; çapraz döviz kur farkı ödeme sayılmaz.
- Tutarlar Decimal / kuruş; tutar×gün erken yuvarlanmaz.
- Gösterim: 2 ondalık gün; tek merkezde `ROUND_HALF_UP`.

## Ekran sözleşmesi

Açık Valör Gün ve Kapanan Valör Gün ayrı alanlardır. Ayrıntı: belge, ödeme, I/P, parça tutarı, gün, tutar×gün, kapatma kuralı/türü, teknik dışlama gerekçesi.

## Tedarikçi açılış / DEVIREN

Açılış BORÇ satırı ödeme gibi işlenir; kendi pozitif SH belgesine self-close olmaz.
Hedef: DEVIREN/alış alacağı (`ACILIS_AKTARIM`, kapanan valör dışı).
Gerçek ödemeler faturalara FIFO (veya kayıtlı MANUEL bağ) ile gider.

T00074 kök neden (eski 55,50/55,57): açılış self-close + ödemelerin DEVIREN’e
yazılması → net 0 iken şişkin açık/yanlış ağırlık. Düzeltme sonrası T=27.11.2026’da
açık yok; kapanan ≈ 1,54 gün (teknik 92.120 TL hariç).

## Regresyon

Asgari senaryolar: `tests/test_cari_ortalama_valor.py`
(T01 Excel FIFO 33,08/285,00; T07 manuel 28/60; T11 ön ödeme −10; T17 T00074).
