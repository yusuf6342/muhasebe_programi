"""Axess ithal taksit, belgelenmiş ekstre üyeliği ve banka penceresi. Canlı karta yazmaz."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from database.finans_service import FinansService
from database.kk_kesim_ayari_service import rapor_kesim_katmani
from database.kredi_karti_ekstre_service import KrediKartiEkstreService


def _kart():
    return SimpleNamespace(
        hesap_kesim_gunu=12,
        kesimden_sonra_odeme_gun=10,
        kart_adi="AXESS",
    )


class IthalTaksitTest(unittest.TestCase):
    def test_aylik_taksit_islem_toplami_sayilmaz(self):
        odeme = SimpleNamespace(
            kaynak_turu="EVO_DEVIR",
            tutar=Decimal("3290.74"),
            taksit_sayisi=9,
            taksitler=[SimpleNamespace(aktif=True, tutar=Decimal("3290.74"), taksit_no=4)],
        )
        self.assertTrue(FinansService.kk_ithal_tek_taksit_mi(odeme))
        plan = FinansService.kk_taksit_plani(date(2026, 7, 13), 9, Decimal("3290.74"))
        self.assertEqual(plan[0]["tutar"], Decimal("365.64"))
        self.assertEqual(plan[-1]["tutar"], Decimal("365.62"))

    def test_tam_plan_ithal_tek_satir_degil(self):
        odeme = SimpleNamespace(
            kaynak_turu="CARI",
            tutar=Decimal("3290.74"),
            taksit_sayisi=9,
            taksitler=[
                SimpleNamespace(aktif=True, tutar=Decimal("365.64"), taksit_no=i)
                for i in range(1, 10)
            ],
        )
        self.assertFalse(FinansService.kk_ithal_tek_taksit_mi(odeme))


class UyelikTest(unittest.TestCase):
    def test_belgelenmis_aralik_uyeligi_sinir_gununu_ezer(self):
        kart = _kart()
        odeme = SimpleNamespace(tarih=date(2026, 7, 13))
        kasim = SimpleNamespace(
            vade_tarihi=date(2026, 10, 13),
            ekstre_kesim_tarihi=date(2026, 10, 13),
            banka_vade_tarihi=None,
            taksit_no=4,
        )
        aralik = SimpleNamespace(
            vade_tarihi=date(2026, 11, 13),
            ekstre_kesim_tarihi=date(2026, 12, 12),
            banka_vade_tarihi=date(2026, 12, 22),
            taksit_no=5,
        )
        alti = SimpleNamespace(
            vade_tarihi=date(2026, 12, 13),
            ekstre_kesim_tarihi=date(2026, 12, 13),
            banka_vade_tarihi=None,
            taksit_no=6,
        )
        self.assertEqual(
            KrediKartiEkstreService.taksit_kesimi(odeme, kasim, kart)["kesim_tarihi"],
            date(2026, 11, 12),
        )
        self.assertEqual(
            KrediKartiEkstreService.taksit_kesimi(odeme, aralik, kart)["kesim_tarihi"],
            date(2026, 12, 12),
        )
        self.assertEqual(
            KrediKartiEkstreService.taksit_kesimi(odeme, alti, kart)["kesim_tarihi"],
            date(2027, 1, 12),
        )

    def test_banka_kesimi_13_kasim_olsa_da_13_kasim_yansima_aralikta(self):
        kart = _kart()
        odeme = SimpleNamespace(tarih=date(2026, 7, 13))
        taksit = SimpleNamespace(
            vade_tarihi=date(2026, 11, 13),
            ekstre_kesim_tarihi=date(2026, 11, 12),
            banka_vade_tarihi=None,
            taksit_no=5,
        )
        self.assertEqual(
            KrediKartiEkstreService.taksit_kesimi(odeme, taksit, kart)["kesim_tarihi"],
            date(2026, 12, 12),
        )
        eski = SimpleNamespace(
            vade_tarihi=date(2026, 11, 12),
            ekstre_kesim_tarihi=date(2026, 11, 12),
            banka_vade_tarihi=None,
            taksit_no=5,
        )
        self.assertEqual(
            KrediKartiEkstreService.taksit_kesimi(odeme, eski, kart)["kesim_tarihi"],
            date(2026, 11, 12),
        )


class RaporUyelikTest(unittest.TestCase):
    def test_banka_penceresi_belgelenmis_uyeyi_kasima_cekmez(self):
        kasim_uye = {
            "taksit_id": 23,
            "tutar": Decimal("3290.74"),
            "taksit_vade_tarihi": date(2026, 10, 13),
            "ekstre_kesim_tarihi": date(2026, 11, 12),
        }
        aralik_uye = {
            "taksit_id": 24,
            "tutar": Decimal("3290.74"),
            "taksit_vade_tarihi": date(2026, 11, 13),
            "ekstre_kesim_tarihi": date(2026, 12, 12),
        }
        detay = {
            "kesim_tarihi": date(2026, 11, 12),
            "tl_tutar": Decimal("5970.46"),
            "son_odeme_tarihi": date(2026, 11, 22),
            "detay_satirlari": [kasim_uye],
        }
        tum = [
            detay,
            {"kesim_tarihi": date(2026, 12, 12), "detay_satirlari": [aralik_uye]},
        ]
        from unittest.mock import patch

        with patch("database.kk_kesim_ayari_service.ayarlari_oku", return_value={}), patch(
            "database.database.get_session"
        ) as oturum:
            oturum.return_value.__enter__.return_value = object()
            oturum.return_value.__exit__.return_value = False
            sonuc = rapor_kesim_katmani(
                1,
                detay,
                tum,
                onizleme_kesim=date(2026, 11, 13),
                onizleme_onceki=date(2026, 10, 12),
                onizleme_son_odeme=date(2026, 11, 23),
            )
        idler = [s["taksit_id"] for s in sonuc["detay_satirlari"]]
        self.assertEqual(idler, [23])
        self.assertNotIn(24, idler)
        self.assertEqual(sonuc["son_odeme_tarihi"], date(2026, 11, 23))
        self.assertEqual(sonuc["gosterilen_kesim"], date(2026, 11, 13))


if __name__ == "__main__":
    unittest.main()
