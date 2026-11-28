"""Fiyat Görünümü — gösterim / kayıt ayrımı."""
from __future__ import annotations

from decimal import Decimal
from unittest import TestCase

from database import fiyat_gorunum_service as fg


class FiyatGorunumTest(TestCase):
    def setUp(self):
        self.ayar4 = {
            "ondalik_basamak": 4,
            "tam_sayida_ondalik": False,
            "sifirla_tamamla": True,
            "binlik_ayirici": True,
        }

    def test_varsayilan_ornekler(self):
        a = self.ayar4
        self.assertEqual(fg.fiyat_goster(100, ayar=a), "100")
        self.assertEqual(fg.fiyat_goster(Decimal("100.00"), ayar=a), "100")
        self.assertEqual(fg.fiyat_goster(Decimal("12.5"), ayar=a), "12,5000")
        self.assertEqual(fg.fiyat_goster(Decimal("0.3"), ayar=a), "0,3000")
        self.assertEqual(fg.fiyat_goster(Decimal("0.301644"), ayar=a), "0,3016")
        self.assertEqual(fg.fiyat_goster(Decimal("1.0734696"), ayar=a), "1,0735")
        self.assertEqual(fg.fiyat_goster(Decimal("-12.5"), ayar=a), "-12,5000")

    def test_iki_ve_alti_hane(self):
        a2 = {**self.ayar4, "ondalik_basamak": 2}
        a6 = {**self.ayar4, "ondalik_basamak": 6}
        self.assertEqual(fg.fiyat_goster(Decimal("0.301644"), ayar=a2), "0,30")
        self.assertEqual(fg.fiyat_goster(Decimal("0.301644"), ayar=a6), "0,301644")
        self.assertEqual(fg.fiyat_goster(100, ayar=a6), "100")

    def test_kayit_hassasiyeti_korunur(self):
        onceki = Decimal("0.301644")
        goster = fg.fiyat_goster(onceki, ayar=self.ayar4)
        self.assertEqual(goster, "0,3016")
        # Kullanıcı değiştirmeden geçti → eski değer
        self.assertEqual(fg.fiyat_kayit_degeri(goster, onceki), onceki)
        # Gerçekten değiştirdi
        self.assertEqual(fg.fiyat_kayit_degeri("0,5", onceki), Decimal("0.5"))

    def test_bos_ve_sifir(self):
        self.assertEqual(fg.fiyat_goster(None, ayar=self.ayar4), "")
        self.assertEqual(fg.fiyat_goster(0, ayar=self.ayar4), "0")
        self.assertIsNone(fg.fiyat_ayristir(""))
        self.assertEqual(fg.fiyat_ayristir("0"), Decimal("0"))

    def test_tam_sayida_ondalik_acik(self):
        a = {**self.ayar4, "tam_sayida_ondalik": True}
        self.assertEqual(fg.fiyat_goster(100, ayar=a), "100,0000")
