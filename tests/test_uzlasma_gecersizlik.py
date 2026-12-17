"""Uzlaşılan tutar: satır değişince eski hedef kalkar; salt görüntü/odak değişimi dokunmaz."""

from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.uzlasilan_tutar_service import uzlasilan_indirim_masraf  # noqa: E402
from uzlasma_gecersizlik import kontrol, satir_imzasi, sifirla  # noqa: E402

D = Decimal


class _Belge:
    """Tk'siz belge: ekrandaki teklif/sipariş/fatura satır + uzlaşma alanlarının asgarisi."""

    def __init__(self, satirlar):
        self.satirlar = satirlar
        self._uzlasilan_tutar = None
        self._uzlasilan_fiyat_snapshot = None
        self._uzlasilan_snapshot_brut = None
        self.kutu: list = []
        self.yenilendi = 0

    def _uzlasilan_tutar_yaz(self, tutar):
        self.kutu.append(tutar)

    def satir_listesini_yenile(self):
        self.yenilendi += 1

    def uzlasma_ver(self, hedef):
        """Kullanıcı hedef yazdı / kayıtlı belge yüklendi (+ hesap)."""
        self._uzlasilan_tutar = D(hedef)
        kontrol(self)

    def brut(self):
        toplam = D("0")
        for s in self.satirlar:
            net = D(str(s["miktar"])) * D(str(s["birim_fiyat"]))
            net *= (D("1") - D(str(s.get("iskonto_orani") or 0)) / 100)
            toplam += net * (D("1") + D(str(s.get("kdv_orani") or 0)) / 100)
        return toplam.quantize(D("0.01"))

    def net(self):
        kontrol(self)
        return uzlasilan_indirim_masraf(self.brut(), self._uzlasilan_tutar)["net"]


def _sip23():
    return _Belge([{"urun_kodu": "A", "miktar": D("10"), "birim_fiyat": D("730"), "kdv_orani": 0}])


class UzlasmaGecersizlikTest(unittest.TestCase):
    def test_degismemis_kayit_uzlasmasini_korur(self):
        b = _sip23()
        b.uzlasma_ver("7300")
        for _ in range(3):  # kaydet–kapat–aç / yeniden hesap
            self.assertFalse(kontrol(b))
        self.assertEqual(b._uzlasilan_tutar, D("7300"))

    def test_sip00023_yeni_satir_eski_uzlasmayi_kaldirir(self):
        b = _sip23()
        b.uzlasma_ver("7300")
        b.satirlar.append({"urun_kodu": "B", "miktar": D("3"), "birim_fiyat": D("8.50"), "kdv_orani": 0})
        self.assertEqual(b.net(), D("7325.50"))
        self.assertIsNone(b._uzlasilan_tutar)  # 0 değil, "uzlaşma yok"
        self.assertEqual(b.kutu[-1], None)
        r = uzlasilan_indirim_masraf(b.brut(), b._uzlasilan_tutar)
        self.assertEqual(r["indirim_tutari"], D("0.00"))
        self.assertEqual(r["masraf_tutari"], D("0.00"))
        # tekrar hesap eski değeri geri getirmez
        self.assertEqual(b.net(), D("7325.50"))

    def test_toplami_etkilemeyenler_dokunmaz(self):
        b = _sip23()
        b.uzlasma_ver("7300")
        b.satirlar[0]["aciklama"] = "not"
        b.satirlar[0]["termin"] = "2026-12-20"
        b.satirlar[0]["miktar"] = "10.00"          # aynı değer, farklı yazım
        b.satirlar[0]["birim_fiyat"] = "730,00"
        self.assertFalse(kontrol(b))
        self.assertEqual(b._uzlasilan_tutar, D("7300"))
        satirlar = list(b.satirlar)
        b.satirlar.reverse()                          # tek satır: sıralama
        b.satirlar[:] = satirlar
        self.assertFalse(kontrol(b))

    def test_miktar_fiyat_kdv_silme_cogaltma_degisimi(self):
        olaylar = {
            "miktar": lambda b: b.satirlar[0].__setitem__("miktar", D("11")),
            "fiyat": lambda b: b.satirlar[0].__setitem__("birim_fiyat", D("731")),
            "kdv": lambda b: b.satirlar[0].__setitem__("kdv_orani", 20),
            "iskonto": lambda b: b.satirlar[0].__setitem__("iskonto_orani", D("5")),
            "cogalt": lambda b: b.satirlar.append(dict(b.satirlar[0])),
            "sil": lambda b: b.satirlar.pop(),
        }
        for ad, islem in olaylar.items():
            with self.subTest(ad):
                b = _sip23()
                if ad == "sil":
                    b.satirlar.append({"urun_kodu": "B", "miktar": D("1"), "birim_fiyat": D("5")})
                b.uzlasma_ver("7300")
                islem(b)
                self.assertTrue(kontrol(b))
                self.assertIsNone(b._uzlasilan_tutar)

    def test_manuel_satir_iskontosu_korunur(self):
        b = _sip23()
        b.satirlar[0]["iskonto_orani"] = D("10")
        b.uzlasma_ver("6570")
        b.satirlar.append({"urun_kodu": "B", "miktar": D("1"), "birim_fiyat": D("100"), "kdv_orani": 0})
        self.assertTrue(kontrol(b))
        self.assertEqual(b.satirlar[0]["iskonto_orani"], D("10"))
        self.assertEqual(b.net(), D("6670.00"))

    def test_hedef_yokken_hicbir_sey_yapmaz(self):
        b = _sip23()
        self.assertFalse(kontrol(b))
        b.satirlar.append({"urun_kodu": "B", "miktar": D("1"), "birim_fiyat": D("1")})
        self.assertFalse(kontrol(b))
        self.assertEqual(b.kutu, [])

    def test_yeni_uzlasma_uygulanir_ve_dagitim_kendini_silmez(self):
        b = _sip23()
        b.uzlasma_ver("7300")
        b.satirlar.append({"urun_kodu": "B", "miktar": D("3"), "birim_fiyat": D("8.50"), "kdv_orani": 0})
        self.assertTrue(kontrol(b))
        # kullanıcı yeni hedef yazar
        b.uzlasma_ver("7000")
        self.assertEqual(b._uzlasilan_tutar, D("7000"))
        # program fiyat dağıtımı yapar (iç satır güncellemesi)
        b.satirlar[0]["birim_fiyat"] = D("697.8333")
        b.satirlar[1]["birim_fiyat"] = D("8.1")
        sifirla(b)
        self.assertFalse(kontrol(b))
        self.assertEqual(b._uzlasilan_tutar, D("7000"))
        # gerçek yeni satır: yeni uzlaşma da temizlenir
        b.satirlar.append({"urun_kodu": "C", "miktar": D("1"), "birim_fiyat": D("10")})
        self.assertTrue(kontrol(b))
        self.assertIsNone(b._uzlasilan_tutar)

    def test_yuklenen_baska_belge_eski_imzayi_tasimaz(self):
        b = _sip23()
        b.uzlasma_ver("7300")
        # aynı pencerede başka kayıt yüklenir
        b.satirlar[:] = [{"urun_kodu": "Z", "miktar": D("1"), "birim_fiyat": D("7300"), "kdv_orani": 0}]
        sifirla(b)
        b._uzlasilan_tutar = D("7300")
        self.assertFalse(kontrol(b))
        self.assertEqual(b._uzlasilan_tutar, D("7300"))

    def test_dagitim_yedegi_dokunulmamis_satirlara_geri_verilir(self):
        b = _Belge([
            {"urun_kodu": "A", "miktar": D("10"), "birim_fiyat": D("700"), "birim_satis_fiyati": D("700"), "kdv_orani": 0},
        ])
        b._uzlasilan_fiyat_snapshot = [
            {"birim_fiyat": D("730"), "birim_satis_fiyati": D("730"), "iskonto_orani": D("0")}
        ]
        b.uzlasma_ver("7000")  # dağıtım sonrası durum kabul edildi
        b.satirlar.append({"urun_kodu": "B", "miktar": D("3"), "birim_fiyat": D("8.5"), "kdv_orani": 0})
        self.assertTrue(kontrol(b))
        self.assertEqual(b.satirlar[0]["birim_fiyat"], D("730"))
        self.assertEqual(b.satirlar[0]["birim_satis_fiyati"], D("730"))
        self.assertGreaterEqual(b.yenilendi, 1)
        self.assertIsNone(b._uzlasilan_fiyat_snapshot)

    def test_kullanicinin_dagitim_sonrasi_fiyati_geri_alinmaz(self):
        b = _Belge([
            {"urun_kodu": "A", "miktar": D("1"), "birim_fiyat": D("700"), "birim_satis_fiyati": D("700")},
        ])
        b._uzlasilan_fiyat_snapshot = [{"birim_fiyat": D("730"), "birim_satis_fiyati": D("730")}]
        b.uzlasma_ver("700")
        b.satirlar[0]["birim_fiyat"] = D("650")        # kullanıcı bilerek değiştirdi
        b.satirlar[0]["birim_satis_fiyati"] = D("650")
        self.assertTrue(kontrol(b))
        self.assertEqual(b.satirlar[0]["birim_fiyat"], D("650"))

    def test_imza_belge_para_birimi_icerir(self):
        b = _sip23()
        b.para_birimi = type("V", (), {"get": lambda s: "TRY"})()
        i1 = satir_imzasi(b)
        b.para_birimi = type("V", (), {"get": lambda s: "USD"})()
        self.assertNotEqual(i1, satir_imzasi(b))


if __name__ == "__main__":
    unittest.main()
