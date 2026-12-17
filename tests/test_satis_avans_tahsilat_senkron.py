# -*- coding: utf-8 -*-
"""Satış: avans kapatması tahsilat_tutari şişirmesin; ortak peşin otomatik avans yok."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase, mock

from database.acik_kalem_service import AcikKalemService


class SatisAvansTahsilatSenkronTest(TestCase):
    def test_belge_senkron_avans_tahsilat_tutariyi_artirmaz(self):
        fatura = SimpleNamespace(
            durum="AÇIK",
            onaylandi=True,
            tahsilat_tutari=Decimal("0"),
        )
        hareket = SimpleNamespace(belge_no="RAY-T", cari_id=1)
        session = mock.MagicMock()
        session.scalar.return_value = fatura

        AcikKalemService.belge_senkron(
            session, hareket, Decimal("625"), kaynak_tur="AVANS"
        )
        self.assertEqual(fatura.tahsilat_tutari, Decimal("0"))

        AcikKalemService.belge_senkron(
            session, hareket, Decimal("100"), kaynak_tur="TAHSILAT"
        )
        self.assertEqual(fatura.tahsilat_tutari, Decimal("100"))

    def test_ortak_pesin_unvan(self):
        session = mock.MagicMock()
        session.get.return_value = SimpleNamespace(unvan="PEŞİN PERAKENDE SATIŞLAR")
        self.assertTrue(AcikKalemService.ortak_pesin_perakende_cari_mi(session, 1))
        session.get.return_value = SimpleNamespace(unvan="ABC Mobilya Ltd.")
        self.assertFalse(AcikKalemService.ortak_pesin_perakende_cari_mi(session, 2))

    def test_avanslari_uygula_ortak_pesin_atlar(self):
        session = mock.MagicMock()
        with mock.patch.object(
            AcikKalemService, "ortak_pesin_perakende_cari_mi", return_value=True
        ):
            top = AcikKalemService.avanslari_uygula(session, 587)
        self.assertEqual(top, Decimal("0"))
        session.scalars.assert_not_called()
