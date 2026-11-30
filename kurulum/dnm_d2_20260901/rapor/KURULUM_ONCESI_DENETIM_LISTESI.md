# Kurulum öncesi denetim listesi

## Satış özetleri — hizmet faturaları hariç (2026-11-30)

- [x] GİRİŞ paneli **bugün / bu ay net satış** kartları hizmet faturalarını (`belge_turu=hizmet_gelir`, HSG/…) içermez.
- [x] Satışlar tablosu (adet, tutar, iade, net, KDV hariç, net KDV, fark, değişim %) aynı kapsamı kullanır.
- [x] Net satış ayrıntı listesi ve CSV özet ile aynı kalem kümesini kullanır.
- [x] Önceki dönem karşılaştırmaları hizmet hariç hesaplanır.
- [x] Tahsilat tutarları değişmez; oran yeni (hizmet hariç) net satışa göre üretilir.
- [x] Ana panel satış bölümünde «Hizmet faturaları hariç» notu görünür.
- [x] Hizmet faturaları / iadeleri / tahsilatları silinmez; gelir tablosu ve diğer hizmet gelir raporları bu maddeyle değiştirilmez.
- [ ] Kullanıcı T1 kontrolü: bugün belge adedi ve net, ayrıntı ile birebir; HSG örneği özet/ayrıntıda yok.

Kaynak: `database/giris_ozet_service.py` → `satis_bolumu`; UI `giris_paneli_ui.py`.
