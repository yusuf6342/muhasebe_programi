"""Açılış planı: taksit satırı bakiyeye sığmazsa kısmi tutarla yazılmaz."""
from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from database.kk_vade_aktarim_service import KkVadeAktarimService, SIFIR


class AcilisTaksitKismiYazilmazTest(unittest.TestCase):
    def test_taksit_satiri_sigmazsa_atlanir_kismi_yazilmaz(self):
        kaynak = [
            {
                "evo_a_id": "1",
                "tarih": date(2026, 8, 1),
                "vtarih": date(2026, 11, 2),
                "cikan": Decimal("5000.00"),
                "giren": SIFIR,
                "taksit": 5,
                "taksit_no": 4,
                "aciklama": "AFEKS",
                "kalan": SIFIR,
                "kapatilan": Decimal("5000.00"),
                "tur": "Kredi Kartı ile Ödeme",
            },
            {
                "evo_a_id": "2",
                "tarih": date(2026, 8, 2),
                "vtarih": date(2026, 11, 10),
                "cikan": Decimal("400.00"),
                "giren": SIFIR,
                "taksit": 0,
                "taksit_no": 1,
                "aciklama": "tek",
                "kalan": Decimal("400.00"),
                "kapatilan": SIFIR,
                "tur": "Kredi Kartı ile Ödeme",
            },
        ]
        # Açılış bakiyesi 1112 — 5000'lik taksit sığmaz; kısmi 1112 yazılmamalı
        secilen = KkVadeAktarimService._acilis_plan_adaylari(
            kaynak,
            cin_bn_idler=set(),
            acilis_borc=Decimal("1112.45"),
            donem_baslangic=date(2026, 9, 1),
        )
        aidler = [s["evo_a_id"] for s in secilen if not s.get("vade_eksik")]
        self.assertNotIn("1", aidler)
        self.assertTrue(any(s["evo_a_id"] == "2" for s in secilen))
        for s in secilen:
            if s["evo_a_id"] == "1":
                self.fail("taksit kısmi yazılmamalı")
            if s.get("taksit", 0) > 1:
                self.assertEqual(s["plan_tutar"], s["cikan"])

    def test_taksit_siginca_tam_yazilir(self):
        kaynak = [
            {
                "evo_a_id": "9",
                "tarih": date(2026, 8, 3),
                "vtarih": date(2026, 11, 2),
                "cikan": Decimal("5000.00"),
                "giren": SIFIR,
                "taksit": 5,
                "taksit_no": 4,
                "aciklama": "AFEKS",
                "kalan": SIFIR,
                "kapatilan": Decimal("5000.00"),
                "tur": "x",
            }
        ]
        secilen = KkVadeAktarimService._acilis_plan_adaylari(
            kaynak,
            cin_bn_idler=set(),
            acilis_borc=Decimal("12000.00"),
            donem_baslangic=date(2026, 9, 1),
        )
        self.assertEqual(len([s for s in secilen if s["evo_a_id"] == "9"]), 1)
        self.assertEqual(secilen[0]["plan_tutar"], Decimal("5000.00"))


if __name__ == "__main__":
    unittest.main()
