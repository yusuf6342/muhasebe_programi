"""Firma kredi kartıyla ödeme: liste filtresi, tek kimlik, taksit planı toplamı."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.finans_service import FinansService


class FirmaKkOdemeListeTest(unittest.TestCase):
    def test_taksit_plani_50000_4_toplam_esit(self):
        plan = FinansService.kk_taksit_plani(date(2026, 11, 11), 4, Decimal("50000.00"))
        self.assertEqual(len(plan), 4)
        self.assertEqual(sum((p["tutar"] for p in plan), Decimal("0")), Decimal("50000.00"))
        self.assertEqual(plan[0]["taksit_no"], 1)
        self.assertEqual(plan[3]["taksit_no"], 4)

    def test_sekil_normalize_eski_ad(self):
        from kasa_makbuz_ui import (
            ODEME_HAVALE_SEKLI,
            ODEME_MAKBUZ_SEKILLERI,
            ODEME_NAKIT_SEKLI,
            SIRKET_KARTI_SEKLI,
            TAHSILAT_MAKBUZ_SEKILLERI,
            _odeme_sekil_normalize,
            _sekil_turu,
        )

        self.assertEqual(_odeme_sekil_normalize("ŞİRKET KREDİ KARTI"), SIRKET_KARTI_SEKLI)
        self.assertEqual(_odeme_sekil_normalize("Firma Kredi Kartıyla Ödeme"), SIRKET_KARTI_SEKLI)
        self.assertEqual(_odeme_sekil_normalize("GÖNDERİLEN HAVALE"), ODEME_HAVALE_SEKLI)
        self.assertEqual(_odeme_sekil_normalize("NAKİT / KASA"), ODEME_NAKIT_SEKLI)
        self.assertEqual(_sekil_turu(SIRKET_KARTI_SEKLI), "KART")
        self.assertEqual(_sekil_turu(ODEME_HAVALE_SEKLI), "HAVALE")
        self.assertEqual(_sekil_turu(ODEME_NAKIT_SEKLI), "KASA")
        # Ödeme menüsünde tahsilat şekilleri yok
        for yasak in ("GELEN HAVALE", "KREDİ KARTIYLA TAHSİLAT"):
            self.assertNotIn(yasak, ODEME_MAKBUZ_SEKILLERI)
            self.assertIn(yasak, TAHSILAT_MAKBUZ_SEKILLERI)

    def test_odeme_hesaplari_pos_ve_kk_karismaz(self):
        from kasa_makbuz_ui import ODEME_HAVALE_SEKLI, ODEME_NAKIT_SEKLI, SIRKET_KARTI_SEKLI

        from database.models.finans import FinansHesabi

        # Liste sabittir: bilgisayarda bağlı olan firma veritabanı okunmaz
        hesaplar = [
            FinansHesabi(id=i, hesap_adi=ad, hesap_turu=tur, alt_hesap_turu=alt, aktif=aktif)
            for i, (ad, tur, alt, aktif) in enumerate(
                [
                    ("KASA", "KASA", None, True),
                    ("MEVDUAT", "BANKA", "MEVDUAT", True),
                    ("KMH", "BANKA", "KMH", True),
                    ("KART", "BANKA", "KREDI_KARTI", True),
                    ("KAPALI KART", "BANKA", "KREDI_KARTI", False),
                    ("POS", "BANKA", "POS", True),
                ],
                1,
            )
        ]
        with patch.object(FinansService, "hesaplar", return_value=hesaplar):
            for sekil, beklenen in (
                (SIRKET_KARTI_SEKLI, {"KART"}),
                (ODEME_NAKIT_SEKLI, {"KASA"}),
                (ODEME_HAVALE_SEKLI, {"MEVDUAT", "KMH"}),
            ):
                self.assertEqual({h.hesap_adi for h in FinansService.odeme_hesaplari(sekil)}, beklenen, sekil)


if __name__ == "__main__":
    unittest.main()
