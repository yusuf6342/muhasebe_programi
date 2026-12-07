"""Ekstre devir + vade günü/sonrası ödeme + yürüyen bakiye + tarih aralığı."""
from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

from database.kk_ekstre_rapor_service import (
    _onceki_devir,
    _yuruyen_bakiye,
    rapor_verisi,
)


class OncekiDevirTest(unittest.TestCase):
    def test_vade_gunu_ve_sonrasi_odeme_dusulur(self):
        # Önceki ekstre 10.000; son ödeme günü 4.000 + sonrası 3.000 → kalan 3.000
        donemler = [
            {
                "kesim_tarihi": date(2026, 10, 16),
                "son_odeme_tarihi": date(2026, 10, 26),
                "tl_tutar": D("10000.00"),
                "odemeler": [
                    {
                        "tarih": date(2026, 10, 26),
                        "tutar": D("4000.00"),
                        "iptal": False,
                        "belge_no": "P1",
                    },
                    {
                        "tarih": date(2026, 10, 28),
                        "tutar": D("3000.00"),
                        "iptal": False,
                        "belge_no": "P2",
                    },
                ],
            }
        ]
        # Yeni kesim 16.11 — her iki ödeme de kesimden önce/eşit değil; 28.10 < 16.11
        top, det = _onceki_devir(donemler, kesim=date(2026, 11, 16), as_of=date(2026, 11, 16))
        self.assertEqual(top, D("3000.00"))
        self.assertEqual(det[0]["kalan"], D("3000.00"))

    def test_kesimden_sonra_odeme_kesim_anini_degistirmez(self):
        donemler = [
            {
                "kesim_tarihi": date(2026, 10, 16),
                "tl_tutar": D("10000.00"),
                "odemeler": [
                    {"tarih": date(2026, 10, 20), "tutar": D("2000.00"), "iptal": False},
                    {"tarih": date(2026, 11, 20), "tutar": D("3000.00"), "iptal": False},
                ],
            }
        ]
        kesimde, _ = _onceki_devir(
            donemler, kesim=date(2026, 11, 16), as_of=date(2026, 11, 16)
        )
        raporda, _ = _onceki_devir(
            donemler, kesim=date(2026, 11, 16), as_of=date(2026, 11, 30)
        )
        self.assertEqual(kesimde, D("8000.00"))
        self.assertEqual(raporda, D("5000.00"))

    def test_iptal_odeme_dusulmez(self):
        donemler = [
            {
                "kesim_tarihi": date(2026, 10, 16),
                "tl_tutar": D("1000.00"),
                "odemeler": [
                    {"tarih": date(2026, 10, 20), "tutar": D("1000.00"), "iptal": True},
                ],
            }
        ]
        top, _ = _onceki_devir(donemler, kesim=date(2026, 11, 16), as_of=date(2026, 11, 16))
        self.assertEqual(top, D("1000.00"))

    def test_kapanmis_banka_ekstresi_pc_farkini_tasimaz(self):
        """Banka 1.000 / PC 800 / ödeme 1.000: fark sonraki kesime borç olmaz."""
        donemler = [
            {
                "kesim_tarihi": date(2026, 10, 17),
                "tl_tutar": D("800.00"),
                "banka_referans_borc": D("1000.00"),
                "banka_odeme_belgesi": "PAY-1",
                "odemeler": [
                    {
                        "id": 1,
                        "tarih": date(2026, 10, 27),
                        "tutar": D("1000.00"),
                        "iptal": False,
                        "finans_belge_no": "PAY-1",
                        "belge_no": "PAY-1",
                    }
                ],
            }
        ]
        once, det = _onceki_devir(
            donemler, kesim=date(2026, 11, 17), as_of=date(2026, 10, 26)
        )
        sonra, _ = _onceki_devir(
            donemler, kesim=date(2026, 11, 17), as_of=date(2026, 10, 27)
        )
        self.assertEqual(once, D("1000.00"))
        self.assertEqual(det[0]["kalan"], D("1000.00"))
        self.assertEqual(sonra, D("0.00"))

    def test_ekim_pc_farki_kasima_devir_olmaz(self):
        donemler = [
            {
                "kesim_tarihi": date(2026, 10, 17),
                "tl_tutar": D("27704.68"),
                "banka_referans_borc": D("46531.93"),
                "banka_odeme_belgesi": "EVB-BN-21481",
                "odemeler": [
                    {
                        "id": 11,
                        "tarih": date(2026, 10, 27),
                        "tutar": D("4937.20"),
                        "iptal": False,
                        "finans_belge_no": "EVB-BN-21481",
                        "belge_no": "KKE-EVO-21481-S11",
                    }
                ],
            },
            {
                "kesim_tarihi": date(2026, 9, 17),
                "tl_tutar": D("18898.52"),
                "odemeler": [
                    {
                        "id": 9,
                        "tarih": date(2026, 10, 27),
                        "tutar": D("41594.73"),
                        "iptal": False,
                        "finans_belge_no": "EVB-BN-21481",
                        "belge_no": "KKE-EVO-21481-S9",
                    }
                ],
            },
        ]
        sonra, _ = _onceki_devir(
            donemler, kesim=date(2026, 11, 17), as_of=date(2026, 11, 17)
        )
        once, _ = _onceki_devir(
            donemler, kesim=date(2026, 11, 17), as_of=date(2026, 10, 20)
        )
        self.assertEqual(sonra, D("0.00"))
        self.assertEqual(once, D("46531.93") + D("18898.52"))


class YuruyenBakiyeTest(unittest.TestCase):
    def test_borc_eksi_odeme_arti(self):
        satirlar = [
            {"borc": D("1000"), "odeme": D("0")},
            {"borc": D("500"), "odeme": D("0")},
            {"borc": D("0"), "odeme": D("400")},
        ]
        out = _yuruyen_bakiye(satirlar, acilis=D("0"))
        self.assertEqual(out[0]["bakiye"], D("-1000.00"))
        self.assertEqual(out[1]["bakiye"], D("-1500.00"))
        self.assertEqual(out[2]["bakiye"], D("-1100.00"))


class RaporTarihAraligiTest(unittest.TestCase):
    def test_gecersiz_aralik(self):
        with self.assertRaises(ValueError):
            rapor_verisi(
                1,
                mod="tarih_araligi",
                baslangic=date(2026, 11, 16),
                bitis=date(2026, 10, 17),
            )


class RaporDevirEntegrasyonMock(unittest.TestCase):
    def test_devir_satiri_ve_odeme_listede(self):
        from database import kk_ekstre_rapor_service as mod

        kart = SimpleNamespace(
            id=5,
            kart_adi="T",
            kart_bankasi="B",
            banka_karti_id=1,
            para_birimi="TRY",
            son_dort_hane="0000",
            kart_numarasi=None,
            banka_karti=SimpleNamespace(banka_adi="B"),
        )
        ozet = {
            "toplam_borc": D("3000"),
            "kullanilan": D("3000"),
            "kesilmemis": D("0"),
            "kesilmis_kalan": D("3000"),
            "para_birimi": "TRY",
            "limit": None,
            "limit_tanimli": False,
            "kullanilabilir": None,
            "hesap_borc": D("3000"),
        }
        onceki = {
            "ekstre_id": 1,
            "kesim_tarihi": date(2026, 10, 16),
            "donem_baslangic": date(2026, 9, 17),
            "donem_bitis": date(2026, 10, 16),
            "son_odeme_tarihi": date(2026, 10, 26),
            "tl_tutar": D("10000"),
            "odenen": D("7000"),
            "kalan": D("3000"),
            "asgari_tutar": None,
            "asgari_odenen": D("0"),
            "kesin": True,
            "detay_satirlari": [],
            "odemeler": [
                {"id": 1, "tarih": date(2026, 10, 26), "tutar": D("4000"), "iptal": False,
                 "belge_no": "P1", "aciklama": "", "kaynak": "EKSTRE", "dekont_no": "",
                 "finans_hesap_id": None, "iptal_tarihi": None},
                {"id": 2, "tarih": date(2026, 10, 28), "tutar": D("3000"), "iptal": False,
                 "belge_no": "P2", "aciklama": "", "kaynak": "EKSTRE", "dekont_no": "",
                 "finans_hesap_id": None, "iptal_tarihi": None},
            ],
        }
        yeni = {
            "ekstre_id": 2,
            "kesim_tarihi": date(2026, 11, 16),
            "donem_baslangic": date(2026, 10, 17),
            "donem_bitis": date(2026, 11, 16),
            "son_odeme_tarihi": date(2026, 11, 26),
            "tl_tutar": D("0"),
            "odenen": D("0"),
            "kalan": D("0"),
            "asgari_tutar": None,
            "asgari_odenen": D("0"),
            "kesin": True,
            "detay_satirlari": [],
            "odemeler": [],
        }

        class _Sess:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def scalar(self, *_a, **_k):
                return kart

        with patch("database.database.get_session", return_value=_Sess()), patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.schema_hazirla"
        ), patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.kart_borc_ozeti",
            return_value=ozet,
        ), patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.ekstreleri_hesapla",
            return_value=[onceki, yeni],
        ):
            r = mod.rapor_verisi(5, kesim_tarihi=date(2026, 11, 16), rapor_tarihi=date(2026, 11, 18))

        self.assertEqual(r["onceki_devir"], D("3000.00"))
        self.assertEqual(r["hareketler"][0]["satir_turu"], "DEVIR")
        self.assertEqual(r["hareketler"][0]["borc"], D("3000.00"))
        self.assertEqual(r["hareketler"][0]["bakiye"], D("-3000.00"))
        self.assertNotIn("etki", r["hareketler"][0])


class RaporTarihAraligiOzetTest(unittest.TestCase):
    """Tarih aralığı: borç özeti 0 olmaz; ödemeler tek mali etki + gruplanır."""

    def test_aralik_borc_ve_odeme_grup(self):
        from database import kk_ekstre_rapor_service as mod

        kart = SimpleNamespace(
            id=1,
            kart_adi="AXESS",
            kart_bankasi="AKBANK",
            banka_karti_id=1,
            para_birimi="TRY",
            son_dort_hane="1234",
            kart_numarasi=None,
            banka_karti=SimpleNamespace(banka_adi="AKBANK"),
        )
        ozet = {
            "toplam_borc": D("5000"),
            "kullanilan": D("5000"),
            "kesilmemis": D("1000"),
            "kesilmis_kalan": D("4000"),
            "para_birimi": "TRY",
            "limit": None,
            "limit_tanimli": False,
            "kullanilabilir": None,
            "hesap_borc": D("5000"),
        }
        donem = {
            "ekstre_id": 10,
            "kesim_tarihi": date(2026, 11, 12),
            "donem_baslangic": date(2026, 10, 13),
            "donem_bitis": date(2026, 11, 12),
            "son_odeme_tarihi": date(2026, 12, 4),
            "tl_tutar": D("7359.36"),
            "odenen": D("15537.83"),
            "kalan": D("0"),
            "asgari_tutar": None,
            "asgari_odenen": D("0"),
            "kesin": True,
            "detay_satirlari": [
                {
                    "islem_tarihi": date(2026, 10, 20),
                    "taksit_vade_tarihi": date(2026, 10, 13),
                    "borc": D("777.88"),
                    "alacak": D("0"),
                    "taksit_no": 1,
                    "taksit_sayisi": 1,
                    "kaynak_evrak": "EVB-A",
                    "aciklama": "tek",
                },
                {
                    "islem_tarihi": date(2026, 6, 1),
                    "taksit_vade_tarihi": date(2026, 10, 13),
                    "borc": D("3290.74"),
                    "alacak": D("0"),
                    "taksit_no": 4,
                    "taksit_sayisi": 9,
                    "kaynak_evrak": "EVB-KKD-15121",
                    "aciklama": "taksit",
                },
                {
                    "islem_tarihi": date(2026, 6, 1),
                    "taksit_vade_tarihi": date(2026, 11, 12),
                    "borc": D("3290.74"),
                    "alacak": D("0"),
                    "taksit_no": 5,
                    "taksit_sayisi": 9,
                    "kaynak_evrak": "EVB-KKD-15122",
                    "aciklama": "taksit",
                },
            ],
            "odemeler": [
                {
                    "id": 1,
                    "tarih": date(2026, 10, 22),
                    "tutar": D("1710.95"),
                    "iptal": False,
                    "belge_no": "KKE-EVO-21267",
                    "finans_belge_no": "EVB-BN-21267",
                    "aciklama": "KK_ODEME_KOPRU_FIFO_V1",
                    "kaynak": "EKSTRE",
                    "dekont_no": "",
                    "finans_hesap_id": None,
                    "iptal_tarihi": None,
                },
                {
                    "id": 2,
                    "tarih": date(2026, 10, 22),
                    "tutar": D("13826.88"),
                    "iptal": False,
                    "belge_no": "KKE-EVO-21267-S2",
                    "finans_belge_no": "EVB-BN-21267",
                    "aciklama": "KK_ODEME_KOPRU_FIFO_V1 dilim",
                    "kaynak": "EKSTRE",
                    "dekont_no": "",
                    "finans_hesap_id": None,
                    "iptal_tarihi": None,
                },
            ],
        }

        class _Sess:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def scalar(self, *_a, **_k):
                return kart

        with patch("database.database.get_session", return_value=_Sess()), patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.schema_hazirla"
        ), patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.kart_borc_ozeti",
            return_value=ozet,
        ), patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.ekstreleri_hesapla",
            return_value=[donem],
        ), patch(
            "database.kk_ekstre_rapor_service._donem_dagilimi",
            return_value=[],
        ):
            r = mod.rapor_verisi(
                1,
                mod="tarih_araligi",
                baslangic=date(2026, 10, 13),
                bitis=date(2026, 11, 13),
                rapor_tarihi=date(2026, 11, 21),
            )

        self.assertEqual(r["mod"], "tarih_araligi")
        self.assertEqual(r["kesim_tutari"], D("7359.36"))
        self.assertGreater(r["aralik_taksit"], D("0"))
        self.assertEqual(r["donem_odenen"], D("15537.83"))
        self.assertEqual(r["ozet_etiketleri"]["odenen"], "Aralıktaki kart ödemeleri")
        self.assertEqual(len(r["odeme_gruplari"]), 1)
        self.assertEqual(r["odeme_gruplari"][0]["toplu_odeme_tutari"], D("15537.83"))
        odeme_satir = [h for h in r["hareketler"] if h.get("satir_turu") == "ODEME"]
        self.assertEqual(len(odeme_satir), 1)
        self.assertEqual(odeme_satir[0]["odeme"], D("15537.83"))
        self.assertEqual(odeme_satir[0]["belge"], "EVB-BN-21267")


if __name__ == "__main__":
    unittest.main()

