# Çalışma Durumu

Güncelleme: 24.12.2026 13:08 — 1.1.147 onaylandı; paket hazır; commit/push bu teslimde

## Aktif iş: yeni evraklarda sıfır iskonto

- Neden: yeni satış faturası satırı ve barkod satırı stok kartındaki `iskonto_1` değerini satır iskontosuna yazıyordu. Örnek kartta iskonto %40, satış fiyatı 45,00. RAY-01711 kayıtlı değil.
- Düzeltme: yeni satır sıfır iskonto ile başlar, birim fiyat korunur. Alışta önceki evrak iskontosu yeni birim fiyata gömülmez. Kayıtlı evrak iskontosu korunur. Kart iskontosu silinmedi.
- Kullanıcı kontrolü: uygun.
- Sürüm 1.1.147. Onaylanan derleme `C:\CinMuhasebeDerleme\20261224_125142\dist\CinMuhasebe`. Kurulu EXE SHA256 `F5BA7118ED81742C12F6B2056776849D540232CF05F29F36D9001EC503EEC9FC`.
- Paket yeniden derlenmedi; aynı onaylı derlemeden kurulum hazırlandı. Kurulum EXE FileVersion 1.1.147.
- Ana makine/T2: `C:\Users\cigde\Downloads\Cin_Muhasebe_AnaMakine_T2_Guncelleme_1.1.147.exe` SHA256 `EF2508BF1564DBFD45980BC1DDF4EE7A08569301EEA51A8CEF5FB618CD20B4CA`
- ZIP: `C:\Users\cigde\Downloads\Cin_Muhasebe_AnaMakine_T2_Guncelleme_1.1.147.zip` SHA256 `DA95DE628AF82D8FD9EF36C7EF47881AB6F054EED3D8B019DD287E1895A105CD`
- USB kullanılmadı. Ana makine ve T2 kurulumu kullanıcı tarafından henüz çalıştırılmadı.
- T1 eski masaüstü kısayolundan açık bırakılır.

## Önceki 1.1.146

- Banka sütun düzeltmesi 1.1.146 kaynağında duruyor. İskonto düzeltmesi 1.1.147 paketindedir.
