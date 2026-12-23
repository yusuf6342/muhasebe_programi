"""POS işlem saati: boş değer bilinmez, gece yarısı yalnız yazılırsa saklanır."""

from __future__ import annotations

import unittest
from datetime import date, datetime

from database.islem_saati import (
    OTOMATIK,
    SaatHatasi,
    kayit_saati_belirle,
    saat_ayikla,
    saat_goster,
    saat_sec,
)


class IslemSaatiTest(unittest.TestCase):
    def test_bos_ve_bilinen_saat(self):
        self.assertIsNone(saat_ayikla(""))
        self.assertIsNone(saat_ayikla("—"))
        self.assertIsNone(saat_ayikla("Saat bilgisi yok"))
        self.assertEqual(saat_ayikla("09:15"), "09:15")
        self.assertEqual(saat_ayikla("09:15:40"), "09:15:40")
        self.assertEqual(saat_ayikla("00:00"), "00:00")
        self.assertEqual(saat_goster(None), "Saati bilinmiyor")
        self.assertEqual(saat_goster(None, evrak=True), "Saati bilinmiyor")
        self.assertIsNone(saat_ayikla("Saati bilinmiyor"))
        with self.assertRaises(SaatHatasi):
            saat_ayikla("9")

    def test_kayit_ani_ve_guncelleme(self):
        simdi = datetime(2026, 12, 7, 12, 15, 4)
        yaz, deger = kayit_saati_belirle(
            tarih=date(2026, 12, 7), girilen=OTOMATIK, simdi=simdi, guncelleme=False
        )
        self.assertTrue(yaz)
        self.assertEqual(deger, "12:15:04")
        yaz, deger = kayit_saati_belirle(
            tarih=date(2026, 12, 5), girilen=OTOMATIK, simdi=simdi, guncelleme=False
        )
        self.assertTrue(yaz)
        self.assertIsNone(deger)
        yaz, deger = kayit_saati_belirle(
            tarih=date(2026, 12, 5), girilen=OTOMATIK, simdi=simdi, guncelleme=True
        )
        self.assertFalse(yaz)
        yaz, deger = kayit_saati_belirle(
            tarih=date(2026, 12, 5), girilen="09:15", simdi=simdi, guncelleme=True
        )
        self.assertEqual(deger, "09:15")
        yaz, deger = kayit_saati_belirle(
            tarih=date(2026, 12, 5), girilen="", simdi=simdi, guncelleme=True
        )
        self.assertFalse(yaz)
        self.assertIsNone(deger)
        yaz, deger = kayit_saati_belirle(
            tarih=date(2026, 12, 7), girilen="", simdi=simdi, guncelleme=False
        )
        self.assertTrue(yaz)
        self.assertIsNone(deger)
        self.assertEqual(saat_sec(None, None, "14:05"), "14:05")
        self.assertEqual(saat_sec("09:15", "11:00", "14:05"), "09:15")
        self.assertEqual(saat_sec("", "11:00:08", "14:05"), "11:00:08")
        self.assertIsNone(saat_sec(None, "valör değil", None))
        self.assertIsNone(saat_sec("—", "", "Saat bilgisi yok"))


if __name__ == "__main__":
    unittest.main()
