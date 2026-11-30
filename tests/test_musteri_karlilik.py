"""Müşteri kârlılık servisi — izole hesap kuralları (DB yazmaz)."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.musteri_karlilik_service import (
    _aylik_ozet,
    _marj,
    _satirlardan_ozet,
    varsayilan_tarih_araligi,
)
from database.satis_kar_analiz_service import MISSING_COST, VERIFIED_ZERO, SatirAnaliz


def _s(**kw) -> SatirAnaliz:
    base = dict(
        belge_turu="SATIS",
        belge_id=1,
        belge_no="SF-1",
        tarih=date(2026, 3, 15),
        cari_id=1,
        cari_kodu="7150",
        cari_unvan="TEST",
        musteri_grubu="",
        urun_kodu="U1",
        urun_adi="Ürün",
        marka="",
        rapor_grubu="",
        birim="Adet",
        depo="",
        miktar=Decimal("10"),
        brut_satis=Decimal("1000"),
        iskonto=Decimal("100"),
        net_satis=Decimal("900"),
        birim_maliyet=Decimal("60"),
        toplam_maliyet=Decimal("600"),
        brut_kar=Decimal("300"),
        kar_marji=Decimal("33.33"),
        maliyet_uzeri_kar=None,
        maliyet_yontemi="FIFO",
        maliyet_kaynagi="test",
        maliyet_kodu=None,
        durum="karli",
        personel="",
    )
    base.update(kw)
    return SatirAnaliz(**base)


class MusteriKarlilikHesapTest(unittest.TestCase):
    def test_temel_kar_iskonto(self):
        o = _satirlardan_ozet([_s()], maliyet_yontemi="FIFO")
        self.assertEqual(o["net_satis"], Decimal("900.00"))
        self.assertEqual(o["maliyet"], Decimal("600.00"))
        self.assertEqual(o["brut_kar"], Decimal("300.00"))
        self.assertEqual(o["kar_marji"], Decimal("33.33"))

    def test_eksik_maliyet_sifira_donmez(self):
        s = _s(
            net_satis=Decimal("500"),
            birim_maliyet=None,
            toplam_maliyet=None,
            brut_kar=None,
            kar_marji=None,
            maliyet_kodu=MISSING_COST,
            durum="maliyeti_belirsiz",
        )
        o = _satirlardan_ozet([s], maliyet_yontemi="FIFO")
        self.assertEqual(o["net_satis"], Decimal("500.00"))
        self.assertEqual(o["maliyet"], Decimal("0.00"))
        self.assertEqual(o["brut_kar"], Decimal("0.00"))
        self.assertTrue(o["kar_eksik"])
        self.assertEqual(o["bulunamayan_satir"], 1)

    def test_belgeli_sifir_maliyet_kar_hesaplanir(self):
        s = _s(
            net_satis=Decimal("500"),
            birim_maliyet=Decimal("0"),
            toplam_maliyet=Decimal("0"),
            brut_kar=Decimal("500"),
            kar_marji=Decimal("100"),
            maliyet_kodu=VERIFIED_ZERO,
            durum="karli",
        )
        o = _satirlardan_ozet([s], maliyet_yontemi="FIFO")
        self.assertEqual(o["brut_kar"], Decimal("500.00"))
        self.assertFalse(o["kar_eksik"])

    def test_zarar(self):
        s = _s(
            net_satis=Decimal("100"),
            brut_satis=Decimal("100"),
            iskonto=Decimal("0"),
            birim_maliyet=Decimal("120"),
            toplam_maliyet=Decimal("120"),
            brut_kar=Decimal("-20"),
            kar_marji=Decimal("-20"),
            durum="zararina",
        )
        o = _satirlardan_ozet([s], maliyet_yontemi="FIFO")
        self.assertEqual(o["brut_kar"], Decimal("-20.00"))

    def test_aylik_mutabakat(self):
        a = _s(tarih=date(2026, 1, 10), belge_id=1)
        b = _s(tarih=date(2026, 2, 10), belge_id=2, belge_no="SF-2")
        aylik = _aylik_ozet([a, b])
        self.assertEqual(len(aylik), 2)
        toplam_kar = sum((r["brut_kar"] for r in aylik), Decimal("0"))
        o = _satirlardan_ozet([a, b], maliyet_yontemi="FIFO")
        self.assertEqual(toplam_kar, o["brut_kar"])

    def test_marj_sifir_net(self):
        self.assertIsNone(_marj(Decimal("10"), Decimal("0")))

    def test_varsayilan_aralik(self):
        bas, bit = varsayilan_tarih_araligi(bugun=date(2026, 11, 30))
        self.assertEqual(bas, date(2026, 1, 1))
        self.assertEqual(bit, date(2026, 11, 30))


if __name__ == "__main__":
    unittest.main()
