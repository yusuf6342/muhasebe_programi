"""Cari seçim / evrak: AD BAKİYE (B|A) gösterim birimi."""

from __future__ import annotations

import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch


class CariAdBakiyeGosterimTest(unittest.TestCase):
    def test_borclu_alacakli_sifir_ve_alinamadi(self):
        from database.cari_bakiye_service import cari_ad_bakiye_gosterimi

        self.assertEqual(
            cari_ad_bakiye_gosterimi("MEHMET CAN ÇİDEM", Decimal("50000")),
            "MEHMET CAN ÇİDEM 50.000,00 (B)",
        )
        self.assertEqual(
            cari_ad_bakiye_gosterimi("ÖRNEK FİRMA", Decimal("-12500")),
            "ÖRNEK FİRMA 12.500,00 (A)",
        )
        self.assertEqual(
            cari_ad_bakiye_gosterimi("ÖRNEK CARİ", Decimal("0")),
            "ÖRNEK CARİ 0,00",
        )
        self.assertEqual(
            cari_ad_bakiye_gosterimi("X", alinamadi=True),
            "X Bakiye alınamadı",
        )

    def test_arama_satirinda_birlesik_unvan(self):
        import tkinter as tk

        from cari_arama_alani import CariAramaAlani

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        entry = tk.Entry(root)
        alan = CariAramaAlani(
            root,
            entry,
            on_secim=lambda _c: None,
            on_temizle=lambda: None,
            secili_ad=lambda: "",
            kod_goster=True,
            bakiye_goster=True,
            min_harf=1,
        )
        self.assertEqual([c[0] for c in alan.KOLONLAR], ["kod", "unvan", "ek"])
        cari = SimpleNamespace(
            id=1, cari_kodu="M001", unvan="MEHMET CAN", cari_turu="Müşteri",
            aktif=True, il="", ilce="", vergi_numarasi="", telefon="",
        )
        alan._bakiyeler = {1: Decimal("1000.5")}
        alan._bakiye_alinamadi = False
        satir = alan._satir(cari)
        self.assertEqual(satir[0], "M001")
        self.assertEqual(satir[1], "MEHMET CAN 1.000,50 (B)")
        alan._bakiye_alinamadi = True
        alan._bakiyeler = {}
        self.assertTrue(alan._satir(cari)[1].endswith("Bakiye alınamadı"))


if __name__ == "__main__":
    unittest.main()
