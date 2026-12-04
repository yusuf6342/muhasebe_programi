# 1.1.72 — 04.12.2026

Uygulama sürümü `branding.APP_VERSION`. Gelir tablosu hesaplama sürümü ayrıdır: `HESAPLAMA_SURUM = 1.5`.

Bu pakette kaynakta duran son davranışlar:

- Banka gelir fişi açma, güncelleme ve kalıcı silme (ilişki yükleme).
- Kredi kartı ödemesi, havale ve gider fişinde tüm cari türleri; kayıt cari kimliğiyle.
- Hizmet geliri ürün net satış ve ürün brüt kârının dışında; birleşik sonuca bir kez.
- Gider raporları kartın güncel gider sınıfını kullanır.
- Hızlı Satış gerçek stok grup ağacı ve tek grup atama; kart türü değişmez.
- Yeni ürün grubu listesi stok grup kimliğinden gelir; kart türü adları karışmaz.
- Evo stok güncellemesi yerel düzeltilmiş kart adını geri yazmaz.
- Alış faturasında görünür Yeni Fatura; mevcut evrak kopyalanmaz.

DenizBank ekstre incelemesi kayıt yazmadı; bu sürüme mali kayıt olarak girmedi.
