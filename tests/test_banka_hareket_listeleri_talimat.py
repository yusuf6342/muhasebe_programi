"""Banka hareket listeleri talimatı — sıralama, Arasında, işlem tarihi, prefs."""

from __future__ import annotations

import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from tkinter import ttk
class HareketFiltreSiralaTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def test_sirala_tarih_boslar_sonda_ve_arasinda(self):
        from banka_hareket_araclar_ui import hareket_tablosuna_filtre_bagla
        from liste_filtre_ui import OP_ARASINDA

        tablo = ttk.Treeview(
            self.root, columns=("islem_tarihi", "tarih", "tutar", "belge"), show="headings"
        )
        ham = [
            {
                "iid": "h1",
                "values": ("—", "01.12.2026", "100,00", "A"),
                "raw": (None, date(2026, 12, 1), Decimal("100"), "A"),
            },
            {
                "iid": "h2",
                "values": ("15.11.2026", "01.12.2026", "2.500,00", "B"),
                "raw": (date(2026, 11, 15), date(2026, 12, 1), Decimal("2500"), "B"),
            },
            {
                "iid": "h3",
                "values": ("30.11.2026", "05.12.2026", "5.000,00", "C"),
                "raw": (date(2026, 11, 30), date(2026, 12, 5), Decimal("5000"), "C"),
            },
            {
                "iid": "h4",
                "values": ("01.12.2026", "06.12.2026", "750,00", "D"),
                "raw": (date(2026, 12, 1), date(2026, 12, 6), Decimal("750"), "D"),
            },
        ]
        yenile_cagrildi = []

        ctrl = hareket_tablosuna_filtre_bagla(
            self.root,
            tablo,
            {
                "islem_tarihi": "İşlem tarihi",
                "tarih": "Yansıma",
                "tutar": "Tutar",
                "belge": "Belge",
            },
            lambda: ham,
            lambda: yenile_cagrildi.append(1),
            kolon_tipleri={
                "islem_tarihi": "tarih",
                "tarih": "tarih",
                "tutar": "sayi",
            },
            varsayilan_siralama=("islem_tarihi", False),
        )
        sirali = ctrl["filtrele"](ham)
        self.assertEqual([s["iid"] for s in sirali], ["h2", "h3", "h4", "h1"])

        ctrl["filtre"]["islem_tarihi"] = {
            "op": OP_ARASINDA,
            "deger": "01.11.2026",
            "deger2": "30.11.2026",
            "tip": "tarih",
        }
        aralik = ctrl["filtrele"](ham)
        self.assertEqual([s["iid"] for s in aralik], ["h2", "h3"])

        ctrl["filtre"]["tutar"] = {
            "op": OP_ARASINDA,
            "deger": "1000",
            "deger2": "5000",
            "tip": "sayi",
        }
        tutar_aralik = ctrl["filtrele"](ham)
        self.assertEqual([s["iid"] for s in tutar_aralik], ["h2", "h3"])

        # Azalan: başlık tıkla simülasyonu
        ctrl["siralama"]["azalan"] = True
        azalan = ctrl["filtrele"](ham)
        self.assertEqual([s["iid"] for s in azalan], ["h3", "h2"])


class KolonPrefsBankaTest(unittest.TestCase):
    def test_kk_ekran_taniminda_islem_tarihi_var(self):
        from fatura_satir_kolon_prefs import (
            EKRAN_KK_HAREKET,
            EKRAN_MEVDUAT_HAREKET,
            kolon_tanim_map,
            varsayilan_ayarlar,
        )

        kk = kolon_tanim_map(EKRAN_KK_HAREKET)
        self.assertIn("islem_tarihi", kk)
        self.assertTrue(kk["islem_tarihi"]["gorunur"])
        self.assertEqual(kk["tarih"]["baslik"], "Yansıma")
        mev = varsayilan_ayarlar(EKRAN_MEVDUAT_HAREKET)
        self.assertEqual(mev["kolonlar"]["tarih"]["baslik"], "İşlem tarihi")


if __name__ == "__main__":
    unittest.main()
