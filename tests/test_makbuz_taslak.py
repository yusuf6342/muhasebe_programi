"""Çok hesaplı makbuz taslağı bakiyeyi bir kez etkiler; kayıt yazmaz."""

from decimal import Decimal
import unittest

from database.makbuz_taslak import taslak_beklenen


class TaslakBakiyeTest(unittest.TestCase):
    def test_tedarikci_iki_hesap_bir_kez(self):
        sonuc = taslak_beklenen(
            cari_net=Decimal("-5000"),
            tahsilat=False,
            satirlar=[
                {"finans_hesap_id": 1, "tutar": Decimal("1000")},
                {"finans_hesap_id": 2, "tutar": Decimal("2000")},
            ],
            hesap_bakiyeleri={1: Decimal("10000"), 2: Decimal("5000")},
        )
        self.assertEqual(sonuc["cari"], Decimal("-2000.00"))
        self.assertEqual(sonuc["hesaplar"][1], Decimal("9000.00"))
        self.assertEqual(sonuc["hesaplar"][2], Decimal("3000.00"))

    def test_ayni_duzenleme_yeni_etki_yazmaz(self):
        satirlar = [{"finans_hesap_id": 1, "tutar": Decimal("1000")}]
        sonuc = taslak_beklenen(
            cari_net=Decimal("-4000"),
            tahsilat=False,
            satirlar=satirlar,
            hesap_bakiyeleri={1: Decimal("9000")},
            eski_satirlar=satirlar,
        )
        self.assertEqual(sonuc["cari"], Decimal("-4000.00"))
        self.assertEqual(sonuc["hesaplar"][1], Decimal("9000.00"))

    def test_tahsilat_kasayi_artirir(self):
        sonuc = taslak_beklenen(
            cari_net=Decimal("5000"),
            tahsilat=True,
            satirlar=[{"finans_hesap_id": 1, "tutar": Decimal("3000")}],
            hesap_bakiyeleri={1: Decimal("1000")},
        )
        self.assertEqual(sonuc["cari"], Decimal("2000.00"))
        self.assertEqual(sonuc["hesaplar"][1], Decimal("4000.00"))


if __name__ == "__main__":
    unittest.main()
