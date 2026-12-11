"""Ödenecekler listesinde ODENDI satır payı sahte «kapanan» üretmesin."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from database import giris_ozet_service as go

D = Decimal


class KartKapananOdendiTest(unittest.TestCase):
    def test_odendi_payi_kapanan_sayilmaz(self):
        """QNB örneği: brüt 58912.61, ODENDI 12892.80, odenen 12892.80, kalan 46019.81 → kapanan 0."""
        kart = MagicMock()
        kart.kart_adi = "02 QNB TROY"
        kart.id = 9
        kart.para_birimi = "TRY"
        kart.bagli_hesap_id = 99
        kart.kesimden_sonra_odeme_gun = None
        kart.son_odeme_gunu = 18
        kart.aciklama = None

        g = {
            "kalan": D("46019.81"),
            "toplam": D("58912.61"),
            "odenen": D("12892.80"),
            "kapali_odendi_toplam": D("12892.80"),
            "son_odeme_tarihi": date(2026, 12, 18),
            "ekstre_id": 435,
            "satirlar": [{"belge_no": "EVB-BN-19362"}],
        }
        donem = {date(2026, 12, 8): g}
        veri = {
            9: {
                "kart": kart,
                "donemler": donem,
                "belirsiz": D("0"),
                "belirsiz_satirlar": [],
                "kullanilmayan_odeme": [],
            }
        }
        b = MagicMock()
        b.s = MagicMock()
        b.d = date(2026, 12, 10)

        with patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.donem_borclari",
            return_value=veri,
        ), patch(
            "database.kk_kesim_ayari_service.son_odeme_katmani",
            side_effect=lambda *_a, **_k: date(2026, 12, 18),
        ):
            kalemler, borc, _ = go._kart_kalemleri(b)

        self.assertEqual(len(kalemler), 1)
        self.assertEqual(kalemler[0]["tutar"], D("46019.81"))
        self.assertEqual(kalemler[0]["kapanan_tutar"], D("0.00"))
        self.assertEqual(kalemler[0]["acik_kalan_tutar"], D("46019.81"))
        self.assertEqual(borc, D("46019.81"))

    def test_kismi_acik_odeme_kapanan_gorunur(self):
        kart = MagicMock()
        kart.kart_adi = "02 TEST"
        kart.id = 1
        kart.para_birimi = "TRY"
        kart.bagli_hesap_id = 1
        kart.kesimden_sonra_odeme_gun = None
        kart.son_odeme_gunu = 10
        kart.aciklama = None
        g = {
            "kalan": D("80.00"),
            "toplam": D("150.00"),
            "odenen": D("70.00"),
            "kapali_odendi_toplam": D("50.00"),
            "son_odeme_tarihi": date(2026, 12, 10),
            "ekstre_id": 1,
            "satirlar": [{"belge_no": "X"}],
        }
        veri = {
            1: {
                "kart": kart,
                "donemler": {date(2026, 11, 30): g},
                "belirsiz": D("0"),
                "belirsiz_satirlar": [],
                "kullanilmayan_odeme": [],
            }
        }
        b = MagicMock()
        b.s = MagicMock()
        b.d = date(2026, 12, 10)
        with patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.donem_borclari",
            return_value=veri,
        ), patch(
            "database.kk_kesim_ayari_service.son_odeme_katmani",
            side_effect=lambda *_a, **_k: date(2026, 12, 10),
        ):
            kalemler, _, _ = go._kart_kalemleri(b)
        self.assertEqual(kalemler[0]["kapanan_tutar"], D("20.00"))
        self.assertEqual(kalemler[0]["acik_kalan_tutar"], D("80.00"))


if __name__ == "__main__":
    unittest.main()
