# Çalışma Durumu

Güncelleme: 24.12.2026 14:48 — 1.1.149 kontrol onayı; Ana makine/T2 paketi

## Aktif iş: alış irsaliyesi silme/iptal, evrak açma, sayım geri alma

- Kullanıcı kontrolü tamam. Kurulum onayı verildi.
- Alış irsaliyesi stok girişi ve faturada maliyet kesinleştirme korunur.
- İptal Et belgeyi silmez; faturalanmamış ve tüketilmemiş stok girişi bir kez geri alınır.
- Stok hareketinden İRSALİYE GİRİŞ satırı alış irsaliyesini açar.
- DNM D2: AIR-00002 İPTAL. SYM000170 kalıcı silindi; neden kaydı düzeltme. RAY-01713 AÇIK, miktar 30, fiyat 23,8510, FIFO maliyet 16,50. Satışın 5 adedi BİRR-20261224 lotuna bağlı. ANA DEPO 2406718253062 kalan 285, FIFO değer 4.702,50.
- Onaylanan derleme `C:\CinMuhasebeDerleme\20261224_143240\dist\CinMuhasebe`. Kurulu EXE ve paket içi uygulama 1.1.149. Aynı derlemeden Ana makine/T2 EXE ve ZIP hazırlandı.
- İndirilenler: `Cin_Muhasebe_AnaMakine_T2_Guncelleme_1.1.149.exe`, `Cin_Muhasebe_AnaMakine_T2_Guncelleme_1.1.149.zip`.
- T1 eski masaüstü kısayolundan açık; DNM D2, sürüm 1.1.149.
- Önce ana makine, sonra T2. Açık işleri kaydet, programı kapat, güncelle, eski kısayoldan sürüm ve firmayı kontrol et.
