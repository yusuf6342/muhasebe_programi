"""Alternatif kesim penceresi ve likit karşılama oranı. Canlı karta yazmaz."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from decimal import Decimal

from database.giris_ozet_service import karsilama_orani
from database.kk_kesim_ayari_service import (
    KesimAyariHatasi,
    donem_baslangici,
    onceki_kesimi_bul,
    satirlari_pencereye_al,
    sira_dogrula,
    tarih_donemde,
)


class DonemPenceresiTest(unittest.TestCase):
    def test_ornek_tablosu(self):
        ornekler = (
            (date(2026, 11, 12), date(2026, 12, 12), date(2026, 11, 13), date(2026, 12, 12)),
            (date(2026, 11, 12), date(2026, 12, 11), date(2026, 11, 13), date(2026, 12, 11)),
            (date(2026, 11, 12), date(2026, 12, 14), date(2026, 11, 13), date(2026, 12, 14)),
            (date(2026, 12, 11), date(2027, 1, 12), date(2026, 12, 12), date(2027, 1, 12)),
            (date(2026, 12, 14), date(2027, 1, 12), date(2026, 12, 15), date(2027, 1, 12)),
            (date(2028, 2, 29), date(2028, 3, 31), date(2028, 3, 1), date(2028, 3, 31)),
        )
        for onceki, kesim, bas, bit in ornekler:
            self.assertEqual(donem_baslangici(onceki), bas)
            self.assertEqual(kesim, bit)
            sira_dogrula(onceki, kesim, None)

    def test_kesim_gunu_dahil_ertesi_haric(self):
        bas, bit = date(2026, 11, 13), date(2026, 12, 11)
        self.assertFalse(tarih_donemde(date(2026, 11, 12), bas, bit))
        self.assertTrue(tarih_donemde(date(2026, 11, 13), bas, bit))
        self.assertTrue(tarih_donemde(date(2026, 12, 11), bas, bit))
        self.assertFalse(tarih_donemde(date(2026, 12, 12), bas, bit))
        genis_bit = date(2026, 12, 14)
        self.assertTrue(tarih_donemde(date(2026, 12, 13), bas, genis_bit))
        self.assertTrue(tarih_donemde(date(2026, 12, 14), bas, genis_bit))
        self.assertFalse(tarih_donemde(date(2026, 12, 15), bas, genis_bit))

    def test_gun_sonu_saat_yerel_gune_iner(self):
        satir = {"taksit_vade_tarihi": datetime(2026, 12, 11, 23, 59, 59)}
        icinde, belirsiz = satirlari_pencereye_al([satir], date(2026, 11, 13), date(2026, 12, 11))
        self.assertEqual(len(icinde), 1)
        self.assertEqual(belirsiz, [])

    def test_ayni_tutarli_taksitler_ayri_kalir(self):
        satirlar = [
            {"taksit_id": 1, "tutar": Decimal("3290.71"), "taksit_vade_tarihi": date(2026, 11, 12)},
            {"taksit_id": 2, "tutar": Decimal("3290.71"), "taksit_vade_tarihi": date(2026, 12, 12)},
            {"taksit_id": 3, "tutar": Decimal("3290.71"), "taksit_vade_tarihi": date(2027, 1, 12)},
        ]
        icinde, _ = satirlari_pencereye_al(satirlar, date(2026, 11, 13), date(2026, 12, 12))
        self.assertEqual([s["taksit_id"] for s in icinde], [2])

    def test_ters_ve_cakisan_tarih(self):
        with self.assertRaises(KesimAyariHatasi) as geri:
            sira_dogrula(date(2026, 11, 12), date(2026, 11, 12), None)
        self.assertIn("önceki kesimden sonra", str(geri.exception))
        with self.assertRaises(KesimAyariHatasi) as cak:
            sira_dogrula(date(2026, 11, 12), date(2027, 1, 12), date(2027, 1, 12))
        self.assertIn("sonraki kayıtlı kesim", str(cak.exception))

    def test_eksik_ara_donem_eski_tarihi_onceki_saymaz(self):
        sonuc = onceki_kesimi_bul(
            date(2026, 12, 12),
            [date(2026, 9, 12)],
            {},
            None,
        )
        self.assertTrue(sonuc["eksik_donem"])
        self.assertIsNone(sonuc["tarih"])

    def test_onceki_yoksa_kullanici_referansi(self):
        sonuc = onceki_kesimi_bul(date(2026, 12, 12), [], {}, date(2026, 11, 12))
        self.assertEqual(sonuc["kaynak"], "kullanici")
        self.assertEqual(donem_baslangici(sonuc["tarih"]), date(2026, 11, 13))


class KarsilamaOraniTest(unittest.TestCase):
    def test_ornekler(self):
        self.assertEqual(karsilama_orani(Decimal("300000"), Decimal("750000"))["yuzde"], Decimal("40.00"))
        y = karsilama_orani(Decimal("285536.79"), Decimal("689976.41"))
        self.assertEqual(y["yuzde"], Decimal("41.38"))
        self.assertIn("%41,38", y["satir"])
        self.assertIn("285.536,79", y["formul"])
        self.assertEqual(karsilama_orani(Decimal("900000"), Decimal("750000"))["yuzde"], Decimal("120.00"))
        sifir = karsilama_orani(Decimal("0"), Decimal("750000"))
        self.assertEqual(sifir["yuzde"], Decimal("0.00"))
        self.assertIn("%0,00", sifir["satir"])

    def test_ozel_durumlar(self):
        yok = karsilama_orani(Decimal("10"), Decimal("0"))
        self.assertIsNone(yok["yuzde"])
        self.assertIn("Bu ay ödeme yok", yok["satir"])
        negatif_likit = karsilama_orani(Decimal("-100"), Decimal("50"))
        self.assertEqual(negatif_likit["yuzde"], Decimal("-200.00"))
        kontrol = karsilama_orani(Decimal("10"), Decimal("-1"))
        self.assertIn("kontrol edin", kontrol["satir"])
        eksik = karsilama_orani(None, Decimal("1"))
        self.assertIn("yükleniyor", eksik["satir"].lower())
        hata = karsilama_orani(Decimal("1"), Decimal("1"), likit_durum="hata")
        self.assertIn("Hesaplanamadı", hata["satir"])
        kismi = karsilama_orani(
            Decimal("458748.17"),
            Decimal("57432.30"),
            odeme_durum="eksik_kaynak",
        )
        self.assertIsNone(kismi["yuzde"])
        self.assertEqual(kismi["durum"], "eksik_kapsam")
        self.assertIn("eksik kapsam", kismi["satir"].lower())
        self.assertNotIn("%798", kismi["satir"])


if __name__ == "__main__":
    unittest.main()
