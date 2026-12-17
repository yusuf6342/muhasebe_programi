# -*- coding: utf-8 -*-
"""Evo vtarih kesim+1..+5 gün → vade kesime çekilir (Enpara dönem kayması)."""
from __future__ import annotations

import unittest
from datetime import date
from types import SimpleNamespace

from database.kk_vade_aktarim_service import KkVadeAktarimService


class VadeKesimClampTest(unittest.TestCase):
    def test_vtarih_kesim_plus_one_clamped(self):
        kart = SimpleNamespace(hesap_kesim_gunu=10, kesimden_sonra_odeme_gun=5, son_odeme_gunu=None)
        # 11.08 çekim, 4. taksit → kural kesimi 10.12; Evo vtarih 11.12
        kesim, vade, src = KkVadeAktarimService._kesim_ve_vade(
            kart, date(2026, 8, 11), date(2026, 12, 11), 4
        )
        self.assertEqual(kesim, date(2026, 12, 10))
        self.assertEqual(vade, date(2026, 12, 10))
        self.assertIn("kart_kesim", src)

    def test_vtarih_ayni_donemde_degismez(self):
        kart = SimpleNamespace(hesap_kesim_gunu=10, kesimden_sonra_odeme_gun=5, son_odeme_gunu=None)
        kesim, vade, _ = KkVadeAktarimService._kesim_ve_vade(
            kart, date(2026, 8, 11), date(2026, 12, 5), 4
        )
        self.assertEqual(kesim, date(2026, 12, 10))
        self.assertEqual(vade, date(2026, 12, 5))

    def test_vtarih_alti_gunden_fazla_clamp_yok(self):
        kart = SimpleNamespace(hesap_kesim_gunu=10, kesimden_sonra_odeme_gun=5, son_odeme_gunu=None)
        kesim, vade, _ = KkVadeAktarimService._kesim_ve_vade(
            kart, date(2026, 8, 11), date(2026, 12, 20), 4
        )
        self.assertEqual(kesim, date(2026, 12, 10))
        self.assertEqual(vade, date(2026, 12, 20))


if __name__ == "__main__":
    unittest.main()
