# Çalışma Durumu

Güncelleme: 24.12.2026 12:30 — 1.1.146 commit `49187d4` push edildi; T1 açık; Ana makine/T2 paketi indirilebilir; bazı kurulu ekran kontrolleri yapılmadı

## Aktif teslim: 1.1.146

- Banka Mevduat/KMH hareket listesinde saat kolonu tanımı eksikti. Kolon ayarı uygulanınca başlıklar kayıyor, evrak açma «GÖNDERİLEN HAVALE» değerini belge numarası sanıyordu. Saat kolonu tanıma eklendi. Evrak açma ve silme kolon kimliğiyle okur. Uyuşmazlıkta başka evrak açılmaz.
- Hedefli test: `tests/test_banka_evrak_sutun.py` 3/3 geçti.
- Salt okunur: finans hareketi 7103 = GHV-2026-0030, 7102 = GHV-2026-0029, hesap Kuveyt Türk — KMH/MEVDUAT. İki kaydın cari işlem saati boş.
- T1 kurulu sürüm 1.1.146. Eski masaüstü kısayolu kurulu EXE’yi açıyor. Süreç yolu kurulu klasör. Ana pencerede firma DNM D2 ve durum çubuğunda v1.1.146 görüldü.
- Kurulu 1.1.146’da Nakit listesinde NAKİT KASA, Alınan havale listesinde Kuveyt Türk — KMH/MEVDUAT görüldü. Kredi kartı listesi bu turda açılmadı.
- İade faturası liste yükleme ve evrak açma süresi kurulu EXE’de ölçülmedi.
- GHV-2026-0030 ve GHV-2026-0029 kurulu ekranda açılmadı.
- «Seçili Satışa Bağla» kurulu 1.1.146’da denenmedi.
- Commit `49187d4` ve önceki `3aea5b5` `origin/feature/yerel-ag-postgresql` dalına push edildi.
- USB kullanılmadı. Ana makine/T2 paketi `C:\Users\cigde\Downloads` ve yerel teslim klasöründe. T1 açık bırakıldı: kurulu EXE 1.1.146, firma DNM D2.

## Paket

- `kurulum\Teslim_1.1.146\Cin_Muhasebe_AnaMakine_T2_Guncelleme_1.1.146.exe`
- `C:\Users\cigde\Downloads\Cin_Muhasebe_AnaMakine_T2_Guncelleme_1.1.146.exe`
- EXE SHA256 `A4E6DB51BF7B98E5FE3B507AB71E399F81C291687DE09718E944622D67DF437B`
- `C:\Users\cigde\Downloads\Cin_Muhasebe_AnaMakine_T2_Guncelleme_1.1.146.zip`
- ZIP SHA256 `A24E97A6153E274EFA004C44651DD7E799F120508DF1FBFA397953C0D2EEC0C3`
- Derleme: `C:\CinMuhasebeDerleme\20261224_114602\dist\CinMuhasebe`, EXE SHA256 `5BA30506B68E42966AAD4D6F2B167C190CB66CEA6D4C88AAC2CF3EF19E1DA51D`
- Yedek: `YEDEK_20261224_114604`. Geri dönüş: `KURULUM_GERI_20261224_122059`. Bağlantı dosyası özeti korundu.

## Önceki kaynak işleri

- Tahsilat hesabı sütunu ve geçmiş satış çift tıkla evrak açma 1.1.145 kaynağında duruyor.
- `tests.test_satis_iade_gecmis` içindeki önceden bilinen üç `DurumAkisiTest` bu teslimde yeniden koşulmadı.
