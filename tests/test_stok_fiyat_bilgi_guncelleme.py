"""Fiyat ve Bilgi Güncelleme — K10 / K12 hesap ve gelis_tarihi filtresi."""

from datetime import date
from decimal import Decimal
import unittest

from database.stok_service import StokService


class TestFiyatHesap(unittest.TestCase):
    def test_k10_yuzde_artir_azalt(self):
        self.assertEqual(
            StokService.fiyat_hesap_ham(Decimal("160"), "yuzde_artir", Decimal("10")),
            Decimal("176.0"),
        )
        self.assertEqual(
            StokService.fiyat_hesap_ham(Decimal("350"), "yuzde_azalt", Decimal("10")),
            Decimal("315.0"),
        )

    def test_k10_sabit_ve_katsayi(self):
        self.assertEqual(
            StokService.fiyat_hesap_ham(Decimal("160"), "sabit_ekle", Decimal("20")),
            Decimal("180"),
        )
        self.assertEqual(
            StokService.fiyat_hesap_ham(Decimal("160"), "sabit_cikar", Decimal("20")),
            Decimal("140"),
        )
        self.assertEqual(
            StokService.fiyat_hesap_ham(Decimal("160"), "carp", Decimal("0.5")),
            Decimal("80.0"),
        )
        self.assertEqual(
            StokService.fiyat_hesap_ham(Decimal("160"), "bol", Decimal("2")),
            Decimal("80"),
        )
        self.assertEqual(
            StokService.fiyat_hesap_ham(Decimal("160"), "kopyala", Decimal("0")),
            Decimal("160"),
        )
        self.assertEqual(
            StokService.fiyat_hesap_ham(Decimal("160"), "sabit_ata", Decimal("125.50")),
            Decimal("125.50"),
        )

    def test_k12_ondalik_hassasiyet(self):
        ham = StokService.fiyat_hesap_ham(
            Decimal("0.367392"), "yuzde_artir", Decimal("10")
        )
        self.assertEqual(ham, Decimal("0.4041312"))
        alti = ham.quantize(Decimal("0.000001"))
        self.assertEqual(alti, Decimal("0.404131"))

    def test_sifira_bolme(self):
        with self.assertRaises(ValueError):
            StokService.fiyat_hesap_ham(Decimal("10"), "bol", Decimal("0"))


class TestGelisTarihiAlan(unittest.TestCase):
    def test_modelde_gelis_tarihi_var(self):
        from database.models.alis_faturasi import AlisFaturasi

        self.assertTrue(hasattr(AlisFaturasi, "gelis_tarihi"))

    def test_para_kurus_gizlenmez(self):
        from stok_fiyat_bilgi_guncelleme_ui import _para

        self.assertEqual(_para(Decimal("3")), "3,00 TL")
        self.assertEqual(_para(Decimal("2.5")), "2,50 TL")
        self.assertEqual(_para(Decimal("2.50")), "2,50 TL")

    def test_fiyat_metin_tr(self):
        from stok_fiyat_bilgi_guncelleme_ui import _fiyat_metin_coz

        self.assertEqual(_fiyat_metin_coz("12,5"), Decimal("12.5"))
        self.assertEqual(_fiyat_metin_coz("1.234,56"), Decimal("1234.56"))
        with self.assertRaises(ValueError):
            _fiyat_metin_coz("")
        with self.assertRaises(ValueError):
            _fiyat_metin_coz("abc")

    def test_tarih_esasi_normalize(self):
        self.assertEqual(StokService._tarih_esasi_normalize("Fatura Tarihi"), "fatura_tarihi")
        self.assertEqual(StokService._tarih_esasi_normalize("gelis_tarihi"), "gelis_tarihi")
        self.assertEqual(StokService._tarih_esasi_normalize(None), "gelis_tarihi")


class TestSonNetAlisKaynak(unittest.TestCase):
    def test_fatura_korunur_devir_tamamlar_ve_ozet(self):
        meta = {
            "A": {
                "son_net_alis": Decimal("10.5"),
                "fatura_adet": 2,
                "son_gelis": date(2026, 1, 5),
                "net_alis_kaynak": "alis_faturasi",
                "net_alis_kaynak_etiket": "Alış Faturası",
            },
            "B": {"son_net_alis": None, "fatura_adet": 0, "son_gelis": None},
            "C": {"son_net_alis": None, "fatura_adet": 0, "son_gelis": None},
        }

        def _fake_devir(kodlar):
            return {"B": Decimal("7.25")}

        old = StokService._devir_alis_net_map
        try:
            StokService._devir_alis_net_map = staticmethod(_fake_devir)
            StokService.son_net_alis_meta_tamamla(meta, ["A", "B", "C"])
        finally:
            StokService._devir_alis_net_map = old

        self.assertEqual(meta["A"]["son_net_alis"], Decimal("10.5"))
        self.assertEqual(meta["A"]["net_alis_kaynak"], "alis_faturasi")
        self.assertEqual(meta["A"]["fatura_adet"], 2)
        self.assertEqual(meta["A"]["son_gelis"], date(2026, 1, 5))
        self.assertEqual(meta["B"]["son_net_alis"], Decimal("7.25"))
        self.assertEqual(meta["B"]["net_alis_kaynak"], "devir")
        self.assertEqual(meta["B"]["fatura_adet"], 0)
        self.assertIsNone(meta["B"]["son_gelis"])
        self.assertEqual(meta["C"]["net_alis_kaynak"], "yok")
        self.assertIsNone(meta["C"]["son_net_alis"])
        oz = StokService.son_net_alis_ozet(meta)
        self.assertEqual(oz, {"alis_faturasi": 1, "devir": 1, "bulunamadi": 1})


if __name__ == "__main__":
    unittest.main()
