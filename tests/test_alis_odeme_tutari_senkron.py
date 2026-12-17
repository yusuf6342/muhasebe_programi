# -*- coding: utf-8 -*-
"""Alış odeme_tutari avans/makbuz kapatmasından şişmesin."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase, mock

from database.acik_kalem_service import AcikKalemService


class AlisOdemeTutariSenkronTest(TestCase):
    def test_belge_senkron_alis_odeme_tutariyi_artirmaz(self):
        alis = SimpleNamespace(
            durum="AÇIK",
            odeme_tutari=Decimal("0"),
            odeme_hesabi=None,
            satirlar=[],
        )
        hareket = SimpleNamespace(
            belge_no="ARAYTEST",
            cari_id=1,
            kalan_acik_tutar=Decimal("-100.00"),
        )
        session = mock.MagicMock()

        def _scalar(stmt):
            # ilk satış faturası yok, ikinci alış
            sql = str(getattr(stmt, "compile", lambda: stmt)())
            return None if "satis_faturalari" in sql.lower() or "SatisFaturasi" in repr(stmt) else alis

        # select zinciri: önce SatisFaturasi (None), sonra AlisFaturasi (alis)
        calls = {"n": 0}

        def scalar_side(stmt):
            calls["n"] += 1
            if calls["n"] == 1:
                return None
            return alis

        session.scalar.side_effect = scalar_side

        AcikKalemService.belge_senkron(session, hareket, Decimal("50"))
        self.assertEqual(alis.odeme_tutari, Decimal("0"))
        self.assertEqual(alis.durum, "AÇIK")

        hareket.kalan_acik_tutar = Decimal("0")
        calls["n"] = 0
        AcikKalemService.belge_senkron(session, hareket, Decimal("50"))
        self.assertEqual(alis.odeme_tutari, Decimal("0"))
        self.assertEqual(alis.durum, "KAPALI")
