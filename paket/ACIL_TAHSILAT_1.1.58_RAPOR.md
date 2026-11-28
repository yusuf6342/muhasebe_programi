# Acil tahsilat banka seçimi — 1.1.58 teslim raporu
Tarih: 2026-11-28

## 1) Kök neden
`FinansService.tahsilat_hesaplari` / `odeme_hesaplari` havale için yalnız `MEVDUAT` ve `KMH` süzüyordu. Mevduat/KMH birleşmesinden sonra hesaplar `MEVDUAT_KMH` olduğu için GELEN HAVALE banka listesi boş dönüyordu.

## 2) Düzeltme
- Ortak filtre: `mevduat_kmh_turu_mu` (MEVDUAT_KMH + eski türler)
- Makbuz uyum kontrolü, gider fişi ödeme listesi, haftalık ödeme, nakit avans hedef türleri aynı kurala alındı
- Canlı DNM_D2: GELEN HAVALE → 9 mevduat/KMH hesabı
- Unit test: `tests/test_tahsilat_havale_mevduat_kmh.py` OK

## 3) Sürüm / paket
| Alan | Değer |
|------|--------|
| Sürüm | 1.1.58 |
| EXE | `dist\CinMuhasebe\CinMuhasebe.exe` |
| EXE SHA256 | B3A0F7CF966FF623AC09122F8E837820DFFCF326D49B2487E76602C138063E54 |
| ZIP | `paket\CinMuhasebe_DNM_D2_GUNCELLE_20261128_1442.zip` |
| ZIP SHA256 | AF85EDFDF2907C143E5ABE1DB19D978643ED5809F84287B2772A554C11E18610 |
| Şema geçişi | Yok |

## 4) T1
- Güncellendi: `%LOCALAPPDATA%\CinMuhasebe\DNM_D2\CinMuhasebe\`
- Yedek: `%LOCALAPPDATA%\CinMuhasebe\DNM_D2_GERI_20261128_145117`
- Masaüstü kısayol `Cin Muhasebe.lnk` → aynı yerel EXE; kısayoldan açıldı
- Bağlantı korundu: host 192.168.1.114 / DNM_D2

## 5) USB / Ana / T2
- USB klasör: `D:\CinMuhasebe`
- Çalıştır: `D:\CinMuhasebe\GUNCELLE.cmd`
- Aktif paket: `D:\CinMuhasebe\SonGuncelleme\paket` (1.1.58)
- Kılavuz: `D:\CinMuhasebe\ANA_MAKINE_VE_T2.md`
- Ana makine ve T2: kullanıcı USB’den güncellemeyi bekliyor (bu PC’de kurulmadı)

## 6) T1 kullanıcı kontrolü
1. Masaüstü **Cin Muhasebe** kısayolundan giriş
2. Cari **M0310 — İNEGÖL MOBİLYA** → Yeni Tahsilat Makbuzu
3. Ödeme: **GELEN HAVALE** → Banka Hesabı listesinde birden fazla mevduat/KMH görünmeli
4. Gerçek tahsilat kaydı yalnız sizin işleminizle
