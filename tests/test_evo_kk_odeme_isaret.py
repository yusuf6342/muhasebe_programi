"""RSÇ World kart ayağında ekstre ödemesi borcu azaltır; diğer hesaplar aynı kalır."""

from decimal import Decimal
from types import SimpleNamespace
import unittest

from database.finans_service import FinansService


class EvoKkOdemeIsaretTest(unittest.TestCase):
    def test_hesap_106_odeme_borcu_azaltir_iptal_geri_getirir(self):
        self.assertEqual(FinansService.defter_isareti("KK EKSTRE ÖDEME", 106), 1)
        self.assertEqual(FinansService.defter_isareti("KK EKSTRE ÖDEME İPTAL", 106), -1)
        # Vakıf World (111) — aynı Evo eksi-açılış kanıtı
        self.assertEqual(FinansService.defter_isareti("KK EKSTRE ÖDEME", 111), 1)
        self.assertEqual(FinansService.defter_isareti("KK EKSTRE ÖDEME İPTAL", 111), -1)
        hesap = SimpleNamespace(
            id=106,
            acilis_bakiyesi=Decimal("-17665.00"),
            hareketler=[
                SimpleNamespace(tutar=Decimal("3500.00"), hareket_turu="BANKA GİRİŞ"),
                SimpleNamespace(tutar=Decimal("3500.00"), hareket_turu="BANKA GİRİŞ"),
                SimpleNamespace(tutar=Decimal("3500.00"), hareket_turu="KK EKSTRE ÖDEME"),
                SimpleNamespace(tutar=Decimal("3500.00"), hareket_turu="KK EKSTRE ÖDEME"),
                SimpleNamespace(tutar=Decimal("3500.00"), hareket_turu="KK EKSTRE ÖDEME"),
            ],
        )
        self.assertEqual(FinansService.bakiye(hesap), Decimal("-165.00"))

    def test_banka_ve_diger_kart_cikisi_degismez(self):
        self.assertEqual(FinansService.defter_isareti("KK EKSTRE ÖDEME", 28), -1)
        self.assertEqual(FinansService.defter_isareti("KK EKSTRE ÖDEME", 66), -1)
        self.assertEqual(FinansService.hareket_isareti("KK EKSTRE ÖDEME"), -1)
        native = SimpleNamespace(
            id=61,
            acilis_bakiyesi=Decimal("30000.00"),
            hareketler=[
                SimpleNamespace(tutar=Decimal("10000.00"), hareket_turu="KK EKSTRE ÖDEME"),
            ],
        )
        self.assertEqual(FinansService.bakiye(native), Decimal("20000.00"))


if __name__ == "__main__":
    unittest.main()
