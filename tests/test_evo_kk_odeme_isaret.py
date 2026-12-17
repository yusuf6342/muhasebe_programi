"""Kart hesabı ledger yönü: hesap numarası değil, hesap türü + yön kuralı.

Native yön: borç ledger'da +, KK EKSTRE ÖDEME −.
Evo/devir yön: borç ledger'da −, BANKA GİRİŞ = ödeme +; native KK türleri ters işaretlenir.
"""

from decimal import Decimal
from types import SimpleNamespace
import unittest

from database.finans_service import FinansService


def _h(tur, tutar):
    return SimpleNamespace(tutar=Decimal(str(tutar)), hareket_turu=tur)


def _kart(hid, acilis, hareketler, alt="KREDI_KARTI"):
    return SimpleNamespace(
        id=hid,
        acilis_bakiyesi=Decimal(str(acilis)),
        alt_hesap_turu=alt,
        hareketler=hareketler,
    )


class KartLedgerYonuTest(unittest.TestCase):
    def test_evo_yonlu_kartta_ekstre_odemesi_borcu_azaltir_iptal_geri_getirir(self):
        self.assertEqual(
            FinansService.defter_isareti("KK EKSTRE ÖDEME", 1, evo_yonlu=True), 1
        )
        self.assertEqual(
            FinansService.defter_isareti("KK EKSTRE ÖDEME İPTAL", 1, evo_yonlu=True), -1
        )
        # harcama borcu artırır (ledger − yönünde)
        self.assertEqual(FinansService.defter_isareti("KK ÖDEME", 1, evo_yonlu=True), -1)
        self.assertEqual(FinansService.defter_isareti("KK İADE", 1, evo_yonlu=True), 1)

    def test_native_kartta_isaret_degismez(self):
        self.assertEqual(
            FinansService.defter_isareti("KK EKSTRE ÖDEME", 1, evo_yonlu=False), -1
        )
        self.assertEqual(FinansService.defter_isareti("KK ÖDEME", 1, evo_yonlu=False), 1)

    def test_banka_ve_taksit_turleri_yonden_etkilenmez(self):
        for evo in (True, False):
            self.assertEqual(
                FinansService.defter_isareti("BANKA GİRİŞ", 1, evo_yonlu=evo), 1
            )
            self.assertEqual(
                FinansService.defter_isareti("BANKA ÇIKIŞ", 1, evo_yonlu=evo), -1
            )
            self.assertEqual(
                FinansService.defter_isareti("KK TAKSİT", 1, evo_yonlu=evo), 0
            )

    def test_rsc_tipi_evo_hesap_bakiyesi(self):
        # Açılış −17.665; iki banka girişi + üç ekstre ödeme kart ayağı → −165
        hesap = _kart(
            9001,
            "-17665.00",
            [
                _h("BANKA GİRİŞ", "3500.00"),
                _h("BANKA GİRİŞ", "3500.00"),
                _h("KK EKSTRE ÖDEME", "3500.00"),
                _h("KK EKSTRE ÖDEME", "3500.00"),
                _h("KK EKSTRE ÖDEME", "3500.00"),
            ],
        )
        self.assertTrue(FinansService.evo_yonlu_kart_hesap_mi(hesap))
        self.assertEqual(FinansService.bakiye(hesap), Decimal("-165.00"))

    def test_baska_numarali_ayni_orunti_ayni_sonuc_verir(self):
        """Hesap 101 (QNB) tipi: BANKA GİRİŞ + native KKE kart ayağı — numaradan bağımsız."""
        hareketler = [
            _h("BANKA GİRİŞ", "61775.84"),
            _h("BANKA GİRİŞ", "34266.79"),
            _h("KK EKSTRE ÖDEME", "80251.23"),
            _h("KK ÖDEME", "1000.00"),
        ]
        a = _kart(101, "-135942.42", [*hareketler])
        b = _kart(7777, "-135942.42", [*hareketler])
        beklenen = Decimal("-135942.42") + Decimal("61775.84") + Decimal("34266.79") \
            + Decimal("80251.23") - Decimal("1000.00")
        self.assertEqual(FinansService.bakiye(a), beklenen)
        self.assertEqual(FinansService.bakiye(a), FinansService.bakiye(b))
        # ödeme borcu azaltır; limit/ekran yönü: Alacak (−1)
        self.assertEqual(
            FinansService.kart_borc_yonu("KK EKSTRE ÖDEME", 101, evo_yonlu=True), -1
        )
        self.assertEqual(FinansService.kart_borc_yonu("KK ÖDEME", 101, evo_yonlu=True), 1)

    def test_native_kart_bakiyesi_degismez(self):
        native = _kart(61, "30000.00", [_h("KK EKSTRE ÖDEME", "10000.00")])
        self.assertFalse(FinansService.evo_yonlu_kart_hesap_mi(native))
        self.assertEqual(FinansService.bakiye(native), Decimal("20000.00"))
        self.assertEqual(
            FinansService.kart_borc_yonu("KK EKSTRE ÖDEME", 61, evo_yonlu=False), -1
        )

    def test_banka_hesabi_kart_sayilmaz(self):
        banka = _kart(28, "1000.00", [_h("KK EKSTRE ÖDEME", "300.00")], alt="MEVDUAT")
        self.assertFalse(FinansService.evo_yonlu_kart_hesap_mi(banka))
        # banka çıkışı yön kuralından etkilenmez
        self.assertEqual(FinansService.bakiye(banka), Decimal("700.00"))


if __name__ == "__main__":
    unittest.main()
