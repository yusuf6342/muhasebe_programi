"""Hızlı Satış: barkod miktar hücresine yazılmasın; okutma +1 birleştirsin."""

from __future__ import annotations

import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

from fatura_satir_birim_service import (
    miktar_metninden_barkod_adayi,
    miktar_metnini_coz,
)
from hizli_satis_sepet import HizliSatisSepet


class BarkodMiktarAyirmaTest(unittest.TestCase):
    def test_miktar_kisa_manuel_gecerli(self):
        self.assertIsNone(miktar_metninden_barkod_adayi("2"))
        self.assertIsNone(miktar_metninden_barkod_adayi("2,5"))
        self.assertIsNone(miktar_metninden_barkod_adayi("100"))
        self.assertEqual(miktar_metnini_coz("2"), Decimal("2"))
        self.assertEqual(miktar_metnini_coz("2,5"), Decimal("2.5"))

    def test_ekran_barkodu_miktar_adayi(self):
        """Görseldeki 2608111117518 miktar hücresine düşünce aday olmalı."""
        kod = "2608111117518"
        self.assertEqual(miktar_metninden_barkod_adayi(kod), kod)
        with self.assertRaises(ValueError) as ctx:
            miktar_metnini_coz(kod)
        self.assertIn("barkod", str(ctx.exception).lower())

    def test_sepet_uc_okutma_miktar_3_toplam(self):
        sepet = HizliSatisSepet()
        for _ in range(3):
            sepet.ekle(
                stok_id=1,
                stok_kodu="2608111117518",
                stok_adi="RAYMENT 35X35 TELESKOPİK RAY",
                birim="Adet",
                miktar=Decimal("1"),
                birim_fiyat=Decimal("120"),
                barkod="2608111117518",
            )
        self.assertEqual(len(sepet.satirlar), 1)
        self.assertEqual(sepet.satirlar[0].miktar, Decimal("3"))
        self.assertEqual(sepet.satirlar[0].satir_toplam, Decimal("360.00"))

    def test_barkod_okut_miktar_odak_kapali(self):
        """_barkod_okut miktar hücresini açmamalı (kaynak izi)."""
        import inspect

        import hizli_satis_ui as mod

        src = inspect.getsource(mod.HizliSatisPencere._barkod_okut)
        self.assertIn("miktar_odak=False", src)
        self.assertNotIn("miktar_odak=True", src)

    def test_miktar_uygula_barkodu_okutmaya_yonlendirir(self):
        """Miktar editor Enter: uzun rakam → _barkod_okut; miktar değişmez."""
        import inspect

        import hizli_satis_ui as mod

        src = inspect.getsource(mod.HizliSatisPencere._miktar_hucre_ac)
        self.assertIn("miktar_metninden_barkod_adayi", src)
        self.assertIn("_barkod_okut", src)
        self.assertIn("miktar_metnini_coz", src)


class BarkodOkutAkisMockTest(unittest.TestCase):
    def test_okutma_sonrasi_barkod_odak_ve_miktar_acmaz(self):
        """Simüle: ekle miktar_odak=False; _miktar_hucre_ac çağrılmaz."""
        from hizli_satis_ui import HizliSatisPencere

        pencere = MagicMock(spec=HizliSatisPencere)
        pencere.barkod_entry = MagicMock()
        pencere.barkod_entry.get.return_value = "2608111117518"
        pencere.durum_lbl = MagicMock()
        pencere.sepet_model = HizliSatisSepet()
        bulunan = {
            "stok_id": 7,
            "stok_kodu": "2608111117518",
            "stok_adi": "RAYMENT 35X35 TELESKOPİK RAY",
            "birim": "Adet",
            "miktar": Decimal("1"),
            "birim_fiyat": Decimal("120"),
            "carpan": Decimal("1"),
            "barkod": "2608111117518",
            "mevcut_stok": Decimal("56"),
        }

        def sepete_ekle(kayit, *, miktar_odak=False):
            pencere._son_miktar_odak = miktar_odak
            return pencere.sepet_model.ekle(
                stok_id=int(kayit["stok_id"]),
                stok_kodu=kayit["stok_kodu"],
                stok_adi=kayit["stok_adi"],
                birim=kayit.get("birim") or "Adet",
                miktar=kayit.get("miktar") or Decimal("1"),
                birim_fiyat=kayit.get("birim_fiyat") or 0,
                barkod=kayit.get("barkod"),
            )

        pencere._sepete_ekle_kayit = sepete_ekle
        pencere._barkod_odak = MagicMock()
        with patch("hizli_satis_ui.StokService.barkod_ile_bul", return_value=bulunan):
            HizliSatisPencere._barkod_okut(pencere)
        self.assertFalse(pencere._son_miktar_odak)
        self.assertEqual(pencere.sepet_model.satirlar[0].miktar, Decimal("1"))
        pencere._barkod_odak.assert_called()


if __name__ == "__main__":
    unittest.main()
