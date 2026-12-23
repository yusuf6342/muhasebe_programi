"""Firma kredi kartı listesi toplamları ve TL'siz ekran tutarı."""

from decimal import Decimal
import unittest

from finans_ui import firma_kk_grup_toplamlari
from database.finans_service import FinansService


def _kart(**kw):
    taban = {
        "banka": "Akbank",
        "pb": "TRY",
        "bagli_hesap_id": None,
        "limit": Decimal("100"),
        "kullanilan": Decimal("10"),
        "ekstre": Decimal("4"),
        "gelecek": Decimal("6"),
        "gecikmis": Decimal("1"),
        "uygulanmamis": Decimal("2"),
        "genel": Decimal("10"),
        "kalan": Decimal("90"),
    }
    taban.update(kw)
    return taban


class FirmaKkToplamTest(unittest.TestCase):
    def test_banka_ve_genel_ayri_pb(self):
        satirlar = [
            _kart(banka="Akbank", pb="TRY", genel=Decimal("10")),
            _kart(banka="Akbank", pb="USD", limit=Decimal("50"), kullanilan=Decimal("5"),
                  ekstre=Decimal("1"), gelecek=Decimal("2"), gecikmis=Decimal("0"),
                  uygulanmamis=Decimal("0"), genel=Decimal("3"), kalan=Decimal("45")),
            _kart(banka="QNB", pb="TRY", limit=Decimal("20"), kullanilan=Decimal("3"),
                  ekstre=Decimal("3"), gelecek=Decimal("0"), gecikmis=Decimal("3"),
                  uygulanmamis=Decimal("0"), genel=Decimal("3"), kalan=Decimal("17")),
        ]
        gruplar = firma_kk_grup_toplamlari(satirlar)
        alt = [g for g in gruplar if g["tur"] == "alt"]
        genel = [g for g in gruplar if g["tur"] == "genel"]
        self.assertEqual(len(alt), 3)
        self.assertEqual({g["pb"] for g in genel}, {"TRY", "USD"})
        try_genel = next(g for g in genel if g["pb"] == "TRY")
        self.assertEqual(try_genel["toplam"]["limit"], Decimal("120"))
        self.assertEqual(try_genel["toplam"]["genel"], Decimal("13"))
        self.assertEqual(try_genel["toplam"]["gecikmis"], Decimal("4"))
        # Genel borç ekstre+gelecek; gecikmiş yeniden eklenmez.
        self.assertEqual(
            try_genel["toplam"]["ekstre"] + try_genel["toplam"]["gelecek"],
            try_genel["toplam"]["genel"],
        )

    def test_ortak_hesap_limiti_bir_kez(self):
        satirlar = [
            _kart(bagli_hesap_id=7, limit=Decimal("100"), kullanilan=Decimal("40"), kalan=Decimal("60")),
            _kart(bagli_hesap_id=7, limit=Decimal("100"), kullanilan=Decimal("40"), kalan=Decimal("60"),
                  ekstre=Decimal("1"), gelecek=Decimal("1"), genel=Decimal("2")),
        ]
        genel = next(g for g in firma_kk_grup_toplamlari(satirlar) if g["tur"] == "genel")
        self.assertEqual(genel["toplam"]["limit"], Decimal("100"))
        self.assertEqual(genel["toplam"]["kullanilan"], Decimal("40"))
        self.assertTrue(genel["toplam"]["ortak"])
        self.assertEqual(genel["toplam"]["genel"], Decimal("12"))

    def test_ekran_tutari_tl_yazmaz(self):
        self.assertEqual(FinansService.para_metni(Decimal("59515.56"), birim=False), "59.515,56")
        self.assertEqual(FinansService.para_metni(Decimal("-12.5"), birim=False), "-12,50")
        self.assertEqual(FinansService.para_metni(Decimal("1234.5"), isaretli=True), "1.234,50 TL")


if __name__ == "__main__":
    unittest.main()
