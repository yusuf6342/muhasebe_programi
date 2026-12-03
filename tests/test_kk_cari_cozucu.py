"""KK karşı cari çözümleme — ilişki temelli, satır çoğaltmaz."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from database.kk_cari_cozucu import (
    CARI_DURUM_BULUNAMADI,
    CARI_DURUM_COKLU,
    CARI_DURUM_OK,
    CARI_DURUM_SECILMEDI,
    CARI_DURUM_UYGULANMAZ,
    cari_gosterim,
    satirlar_cari_coz,
)


class TestKkCariGosterim(unittest.TestCase):
    def test_cari_bagli(self):
        a = cari_gosterim(cari_id=5, kaynak_turu="CARI", kod="M00001", unvan="Test A.Ş.")
        self.assertEqual(a["cari_durum"], CARI_DURUM_OK)
        self.assertEqual(a["cari_kodu"], "M00001")
        self.assertEqual(a["cari_adi"], "Test A.Ş.")

    def test_gider_secilmedi(self):
        a = cari_gosterim(cari_id=0, kaynak_turu="GIDER")
        self.assertEqual(a["cari_durum"], CARI_DURUM_SECILMEDI)
        self.assertIn("seçilmedi", a["cari_adi"].casefold())

    def test_gider_cari_bagli(self):
        a = cari_gosterim(cari_id=9, kaynak_turu="GIDER", kod="M00231", unvan="Vergi Dairesi")
        self.assertEqual(a["cari_durum"], CARI_DURUM_OK)
        self.assertEqual(a["cari_kodu"], "M00231")

    def test_nakit_avans_uygulanmaz(self):
        a = cari_gosterim(cari_id=0, kaynak_turu="NAKIT_AVANS")
        self.assertEqual(a["cari_durum"], CARI_DURUM_UYGULANMAZ)

    def test_ekstre_odeme_uygulanmaz(self):
        a = cari_gosterim(cari_id=0, kaynak_turu="EKSTRE_ODEME")
        self.assertEqual(a["cari_durum"], CARI_DURUM_UYGULANMAZ)

    def test_bulunamadi(self):
        a = cari_gosterim(cari_id=0, kaynak_turu="CARI")
        self.assertEqual(a["cari_durum"], CARI_DURUM_BULUNAMADI)
        self.assertIn("eksik", a["cari_adi"].casefold())

    def test_coklu(self):
        a = cari_gosterim(cari_id=1, kaynak_turu="CARI", kod="A", unvan="B", coklu=True)
        self.assertEqual(a["cari_durum"], CARI_DURUM_COKLU)
        self.assertIn("birden fazla", a["cari_adi"].casefold())

    def test_pasif_cari_id_korunur(self):
        """Kod/unvan haritada yoksa id korunur, bulunamadı gösterilir."""
        a = cari_gosterim(cari_id=99, kaynak_turu="CARI", kod="", unvan="")
        self.assertEqual(a["cari_id"], 99)
        self.assertEqual(a["cari_durum"], CARI_DURUM_BULUNAMADI)


class _SahteSession:
    def __init__(self, cariler: dict[int, tuple[str, str]]):
        self._cariler = cariler

    def scalars(self, _stmt):
        class _R:
            def __init__(self, rows):
                self._rows = rows

            def all(self):
                return self._rows

        rows = [
            SimpleNamespace(id=i, cari_kodu=k, unvan=u)
            for i, (k, u) in self._cariler.items()
        ]
        return _R(rows)


class TestSatirlarCariCoz(unittest.TestCase):
    def test_toplu_doldur_ve_satir_sayisi(self):
        satirlar = [
            {"cari_id": 1, "kaynak_turu": "CARI", "tutar": 100},
            {"cari_id": 0, "kaynak_turu": "GIDER", "tutar": 50},
            {"cari_id": 0, "kaynak_turu": "CARI", "tutar": 10},
        ]
        n0 = len(satirlar)
        tutarlar = [s["tutar"] for s in satirlar]
        satirlar_cari_coz(
            _SahteSession({1: ("M00001", "Alpha")}),
            satirlar,
        )
        self.assertEqual(len(satirlar), n0)
        self.assertEqual([s["tutar"] for s in satirlar], tutarlar)
        self.assertEqual(satirlar[0]["cari_kodu"], "M00001")
        self.assertEqual(satirlar[0]["cari_adi"], "Alpha")
        self.assertEqual(satirlar[1]["cari_durum"], CARI_DURUM_SECILMEDI)
        self.assertEqual(satirlar[2]["cari_durum"], CARI_DURUM_BULUNAMADI)

    def test_taksit_satiri_odeme_cari_devralir(self):
        """Taksit satırında cari_id odeme'den gelmiş kabul edilir."""
        satirlar = [
            {"cari_id": 7, "kaynak_turu": "CARI", "belge_no": "KKO-1-T2", "tutar": 33}
        ]
        satirlar_cari_coz(_SahteSession({7: ("T00008", "Tedarikçi")}), satirlar)
        self.assertEqual(satirlar[0]["cari_kodu"], "T00008")
        self.assertEqual(satirlar[0]["cari_durum"], CARI_DURUM_OK)


class TestListeFiltreArasinda(unittest.TestCase):
    def test_tarih_ve_tutar_arasinda_dahil(self):
        from datetime import date
        from decimal import Decimal

        from liste_filtre_ui import (
            OP_ARASINDA,
            OP_ICERIR,
            TIP_METIN,
            TIP_SAYI,
            TIP_TARIH,
            operator_filtre_olustur,
            satir_kolon_filtre_uygun,
        )

        kolonlar = ("cari_adi", "yansima", "tutar")
        f_adi = operator_filtre_olustur(OP_ICERIR, "elektrik", tip=TIP_METIN)
        f_tar = operator_filtre_olustur(
            OP_ARASINDA, "01.11.2026", deger2="30.11.2026", tip=TIP_TARIH
        )
        f_tut = operator_filtre_olustur(
            OP_ARASINDA, "1.000,00", deger2="5.000,00", tip=TIP_SAYI
        )
        filtre = {"cari_adi": f_adi, "yansima": f_tar, "tutar": f_tut}
        uygun = (
            "ABC Elektrik Ltd",
            date(2026, 11, 1),
            Decimal("1000.00"),
        )
        sinir_ust = (
            "elektrik fatura",
            date(2026, 11, 30),
            Decimal("5000.00"),
        )
        disarida = (
            "elektrik",
            date(2026, 12, 1),
            Decimal("2000.00"),
        )
        self.assertTrue(satir_kolon_filtre_uygun(uygun, kolonlar, filtre))
        self.assertTrue(satir_kolon_filtre_uygun(sinir_ust, kolonlar, filtre))
        self.assertFalse(satir_kolon_filtre_uygun(disarida, kolonlar, filtre))


if __name__ == "__main__":
    unittest.main()
