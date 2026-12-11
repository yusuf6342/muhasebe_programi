# Banka ekstre kapama kuralı

Kullanıcı kararı (04.12.2026): Bir kredi kartı ödemesi, ait olduğu dönemin kesin banka ekstre borcunu kapatır. PC’de o dönemin harcama ayrıntısı eksik olsa da bu ödeme fazla ödeme veya sonraki ekstrenin açılış borcu sayılmaz.

İki tutar ayrı durur:

- Banka kapaması: ekstre borcu ile gerçek ödeme. Ödeme ekstre borcunu karşılıyorsa banka borcu kapalıdır.
- PC tamamlama farkı: bankada olup programda olmayan harcama. Yeni ödenmemiş banka borcu değildir. Sonradan doğru döneme girildiğinde aynı ödeme bağı korunur; ikinci ödeme, ikinci banka çıkışı veya başka döneme kayan ödeme fazlası oluşmaz.

Ödeme tarihinden önceki bakiyeyi, sonradan ödendi diye geriye dönük sıfırlama. Eksik PC satırını gizlemek veya bütün kalanları koşulsuz sıfırlamak bu kuralın uygulanması değildir.

## Regresyon

İzole veri: banka ekstre borcu 1.000, gerçek ödeme 1.000, PC harcaması 800.

- Ödeme gününden sonra banka kalanı 0.
- 200 PC tamamlama farkı olarak görünür, sonraki kesimin devrine yazılmaz.
- 200 doğru dönemine eklenince aynı 1.000 ödemenin bağı durur. Ekstre kapalı kalır.
- İkinci ödeme, 200’lük yeni açık borç, başka döneme mahsup veya ikinci açılış oluşmaz.
- Ödeme tarihinden önceki günün bakiyesi 1.000 borç olarak durur.

`_onceki_devir` banka referansı olan dönemde PC harcamasını değil, referans eksi aynı kapama belgesinin `as_of` tarihine kadar olan tutarını taşır. Belge dilimleri farklı kesimlere dağılmış olsa da kimlikle bir kez toplanır. Referansı olmayan kartta eski kural durur: dönem harcaması eksi o dönemin mahsubu.

DenizBank şahsi kart, kesim 17.10.2026: PC harcaması 27.704,68, bu kesime FIFO ile düşen pay 4.937,20, banka referansı 46.531,93 ve belge EVB-BN-21481. 27.10.2026 ödemesinden sonra bu kesimin sonraki aya devri 0’dır. 22.767,48 PC tamamlama farkıdır, Kasım banka borcu değildir. 27.10’dan önceki günde devir, henüz ödenmemiş 46.531,93 banka borcudur.

Sonradan girilen eski harcama kendi alış ve kesim dönemine bağlanır ve mevcut kapama belgesini kullanır. Aynı tutarda ikinci banka çıkışı açılmaz. Kapalı ekstre yeniden açılmaz. Açılış bakiyesi borcu zaten tutuyorsa ayrıntı satırı aynı borcu ikinci kez üretmez.
