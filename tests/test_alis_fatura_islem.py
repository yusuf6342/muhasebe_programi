"""Alış faturası Çoğalt / Toplu Fiyat — hesaplama ve taslak kuralları."""

from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database import alis_fatura_islem_service as svc


class KarHesapTest(unittest.TestCase):
    def test_k5_38_70_kar_84_21(self):
        r = svc.kar_yuzdesi_goster(Decimal("38"), Decimal("70"))
        self.assertEqual(r, Decimal("84.21"))

    def test_k6_alti_ondalik_korunur(self):
        baz = Decimal("0.367392")
        r = svc.kar_yuzdesi_goster(baz, Decimal("0.50"))
        self.assertEqual(r, Decimal("36.09"))
        # Erken yuvarlama (0.37) yanlış sonuç verir
        yanlis = svc.kar_yuzdesi_goster(Decimal("0.37"), Decimal("0.50"))
        self.assertNotEqual(yanlis, Decimal("36.09"))

    def test_k7_yuzde_25_satis_47_50(self):
        s = svc.satis_onizleme(Decimal("38"), Decimal("25"))
        self.assertEqual(s, Decimal("47.50"))

    def test_sifir_baz_bolme_yok(self):
        self.assertIsNone(svc.kar_yuzdesi(Decimal("0"), Decimal("10")))
        self.assertIsNone(svc.satis_onizleme(Decimal("0"), Decimal("25")))


class CogaltHedefTest(unittest.TestCase):
    def test_alis_fatura_destekli(self):
        hedefler = {h["kod"]: h for h in svc.cogalt_hedefleri()}
        self.assertTrue(hedefler["ALIS_FATURA"]["destek"])
        self.assertTrue(hedefler["ALIS_IADE"]["destek"])
        self.assertFalse(hedefler["SATIS_FIS"]["destek"])

    def test_kriter_etiketleri(self):
        self.assertIn(svc.KRITER_FATURA_ALIS, svc.KRITERLER)
        self.assertEqual(svc.KRITERLER[svc.KRITER_FATURA_ALIS], "Fatura Alış Fiyatı")


class TopluFiyatHedefTest(unittest.TestCase):
    def test_hedef_gorunen_varsayilan(self):
        self.assertTrue(svc.hedef_fiyat_gorunen(svc.HEDEF_SATIS_FIYAT))

    def test_kdv_etiket(self):
        self.assertEqual(svc._kdv_etiket("DAHIL"), "KDV dahil")
        self.assertEqual(svc._kdv_etiket("HARIC"), "KDV hariç")
        self.assertEqual(svc._kdv_etiket(None), "KDV tanımsız")

    def test_onerilen_celiski_tespit(self):
        satirlar = [
            {"stok_id": 1, "stok_kodu": "A", "yeni_satis": Decimal("10.00")},
            {"stok_id": 1, "stok_kodu": "A", "yeni_satis": Decimal("12.00")},
        ]
        uyari = svc.ayni_stok_onerilen_celiskileri(satirlar)
        self.assertEqual(len(uyari), 1)
        self.assertIn("A", uyari[0])

    def test_onerilen_celiski_yok_ayni_fiyat(self):
        satirlar = [
            {"stok_id": 1, "stok_kodu": "A", "yeni_satis": Decimal("10.00")},
            {"stok_id": 1, "stok_kodu": "A", "yeni_satis": Decimal("10")},
        ]
        self.assertEqual(svc.ayni_stok_onerilen_celiskileri(satirlar), [])


class FiyatMetinCozTest(unittest.TestCase):
    def test_bos_sifira_donmez(self):
        from alis_toplu_fiyat_ui import _fiyat_metin_coz

        with self.assertRaises(ValueError):
            _fiyat_metin_coz("")
        with self.assertRaises(ValueError):
            _fiyat_metin_coz("  ")

    def test_gecersiz_sifira_donmez(self):
        from alis_toplu_fiyat_ui import _fiyat_metin_coz

        with self.assertRaises(ValueError):
            _fiyat_metin_coz("abc")

    def test_kurus_korunur(self):
        from alis_toplu_fiyat_ui import _fiyat_metin_coz

        self.assertEqual(_fiyat_metin_coz("47,50"), Decimal("47.50"))
        self.assertEqual(_fiyat_metin_coz("1.234,56"), Decimal("1234.56"))


class KaydetGruplamaIzoleTest(unittest.TestCase):
    """Gerçek DB yazmadan çelişki / hedef alanı doğrula."""

    def test_celisen_degisim_red(self):
        from unittest import mock

        with mock.patch("database.alis_fatura_islem_service.fiyat_degistirme_yetkisi", create=True):
            pass
        # yetki / session'a girmeden önce gruplama ValueError
        with mock.patch("fatura_manuel_fiyat_ui.fiyat_degistirme_yetkisi", return_value=True), mock.patch(
            "database.alis_fatura_islem_service.yazma_zorunlu"
        ), mock.patch("database.alis_fatura_islem_service.get_session") as gs:
            gs.side_effect = AssertionError("DB'ye yazılmamalı — çelişki önce reddedilir")
            with self.assertRaises(ValueError) as ctx:
                svc.toplu_satis_fiyat_kaydet(
                    1,
                    kriter=svc.KRITER_FATURA_ALIS,
                    fatura_no="TEST",
                    fiyat_adi="SATIŞ FİYATI 2",
                    degisimler=[
                        {"stok_id": 9, "yeni_tutar": Decimal("10.00")},
                        {"stok_id": 9, "yeni_tutar": Decimal("11.00")},
                    ],
                )
            self.assertIn("çelişen", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
