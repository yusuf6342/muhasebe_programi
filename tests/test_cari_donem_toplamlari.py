"""Cari hareket dönem borç/alacak toplamı — bağımsız örnek (talimat 07–23.11.2026)."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from decimal import Decimal

from cari_kart_ui import CariDialog


class CariDonemToplamlariTest(unittest.TestCase):
    def test_ornek_donem_borc_alacak_net(self):
        hareketler = [
            {"tarih": date(2026, 11, 7), "borc": Decimal("100.00"), "alacak": Decimal("0")},
            {
                "tarih": date(2026, 11, 18),
                "borc": Decimal("50.00"),
                "alacak": Decimal("50.00"),
            },
            {
                "tarih": datetime(2026, 11, 23, 23, 45, 0),
                "borc": Decimal("0"),
                "alacak": Decimal("20.00"),
            },
            # Aralık dışı — toplamı değiştirmemeli
            {"tarih": date(2026, 11, 6), "borc": Decimal("999"), "alacak": Decimal("0")},
            {"tarih": date(2026, 11, 24), "borc": Decimal("0"), "alacak": Decimal("999")},
        ]
        bas, bit = date(2026, 11, 7), date(2026, 11, 23)
        donem = []
        for h in hareketler:
            gun = CariDialog._hareket_tarih_gun(h["tarih"])
            if gun and bas <= gun <= bit:
                donem.append(h)
        # Ürün alt satırı benzeri (borç/alacak 0) — mali olayı iki kez saymamalı
        donem.append({"tarih": date(2026, 11, 18), "borc": 0, "alacak": 0})

        borc, alacak, net = CariDialog._hareket_tutar_toplamlari(donem)
        self.assertEqual(borc, Decimal("150.00"))
        self.assertEqual(alacak, Decimal("70.00"))
        self.assertEqual(net, Decimal("80.00"))
        self.assertEqual(len(donem), 4)  # 3 mali + 1 sıfır satır


if __name__ == "__main__":
    unittest.main()
