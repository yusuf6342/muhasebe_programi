"""Fatura kapanma şekli + ödeme durumu: Satış listesi / Gün Sonu ortak kaynak."""
from __future__ import annotations

import unittest
from decimal import Decimal as D

from database.satis_faturasi_service import kapanma_sekli_metni, odeme_durumu


class KapanmaSekliMetniTest(unittest.TestCase):
    def test_karma_tam_kapandi(self):
        metin = kapanma_sekli_metni(
            genel=D("1000"),
            kapanan=D("1000"),
            acik=D("0"),
            tahsilatlar=[
                {"odeme_sekli": "Nakit", "tutar": D("300")},
                {"odeme_sekli": "Havale/EFT", "tutar": D("700")},
            ],
        )
        self.assertEqual(metin, "Karma")
        self.assertEqual(odeme_durumu(D("1000"), D("1000")), "Kapandı")

    def test_kismi_nakit_acik_hesap(self):
        metin = kapanma_sekli_metni(
            genel=D("1000"),
            kapanan=D("300"),
            acik=D("700"),
            tahsilatlar=[{"odeme_sekli": "Nakit", "tutar": D("300")}],
        )
        self.assertEqual(metin, "Nakit / Kasa + Açık Hesap")
        self.assertEqual(odeme_durumu(D("1000"), D("300")), "Kısmen Ödendi")

    def test_odenmedi_acik_hesap(self):
        metin = kapanma_sekli_metni(
            genel=D("500"),
            kapanan=D("0"),
            acik=D("500"),
            tahsilatlar=[],
        )
        self.assertEqual(metin, "Açık Hesap / Tahsilat Yok")
        self.assertEqual(odeme_durumu(D("500"), D("0")), "Ödenmedi")

    def test_ayni_kanal_tek_ad(self):
        metin = kapanma_sekli_metni(
            genel=D("200"),
            kapanan=D("200"),
            acik=D("0"),
            tahsilatlar=[
                {"odeme_sekli": "Nakit", "tutar": D("50")},
                {"odeme_sekli": "Kasa", "tutar": D("150")},
            ],
        )
        self.assertEqual(metin, "Nakit / Kasa")

    def test_ayrintili_karma(self):
        metin = kapanma_sekli_metni(
            genel=D("1000"),
            kapanan=D("1000"),
            acik=D("0"),
            tahsilatlar=[
                {"odeme_sekli": "Nakit", "tutar": D("300")},
                {"odeme_sekli": "Havale", "tutar": D("700")},
            ],
            ayrintili=True,
        )
        self.assertIn("Karma", metin)
        self.assertIn("Nakit / Kasa 300.00", metin)
        self.assertIn("Havale / EFT / FAST 700.00", metin)

    def test_iptal(self):
        self.assertEqual(
            kapanma_sekli_metni(
                genel=D("100"),
                kapanan=D("0"),
                acik=D("0"),
                iptal=True,
            ),
            "—",
        )

    def test_sahte_tahsilat_yok_yalniz_sekil(self):
        """Seçilmiş ödeme düğmesi tek başına kanal sayılmaz (kapanan=0)."""
        metin = kapanma_sekli_metni(
            genel=D("100"),
            kapanan=D("0"),
            acik=D("100"),
            tahsilatlar=[],
            tahsilat_sekli="Nakit",
        )
        self.assertEqual(metin, "Açık Hesap / Tahsilat Yok")


class ListeKolonBaslikTest(unittest.TestCase):
    def test_satis_listesinde_kapanma_kolonu(self):
        from app import SATIS_FATURA_LISTE_BASLIKLARI, SATIS_FATURA_LISTE_KOLONLARI

        self.assertIn("kapanma", SATIS_FATURA_LISTE_KOLONLARI)
        self.assertIn("Tahsilat / Kapanma Şekli", SATIS_FATURA_LISTE_BASLIKLARI)
        self.assertEqual(len(SATIS_FATURA_LISTE_KOLONLARI), len(SATIS_FATURA_LISTE_BASLIKLARI))


if __name__ == "__main__":
    unittest.main()
