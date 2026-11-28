"""Alış/hizmet: KDV %0, KK yansıma tarihleri, taksit ay sonu (izole DB)."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.finans_service import FinansService
from tests.stok_test_ortami import StokOrtami


D = Decimal


class KkYansimaTarihTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kk_yansima")

    def tearDown(self):
        self.ort.kapat()

    def test_tek_cekim_yansima_islem_tarihi(self):
        plan = FinansService.kk_taksit_plani(date(2026, 10, 26), 1, D("100"))
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["vade_tarihi"], date(2026, 10, 26))
        self.assertEqual(plan[0]["yansima_tarihi"], date(2026, 10, 26))

    def test_uc_taksit_ay_gunu(self):
        plan = FinansService.kk_taksit_plani(
            date(2026, 10, 26), 3, D("100"), ilk_taksit_tarihi=date(2026, 10, 26)
        )
        self.assertEqual(
            [p["vade_tarihi"] for p in plan],
            [date(2026, 10, 26), date(2026, 11, 26), date(2026, 12, 26)],
        )

    def test_ocak_31_subat_sonu(self):
        plan = FinansService.kk_taksit_plani(
            date(2027, 1, 31), 3, D("90"), ilk_taksit_tarihi=date(2027, 1, 31)
        )
        self.assertEqual(plan[0]["vade_tarihi"], date(2027, 1, 31))
        self.assertEqual(plan[1]["vade_tarihi"], date(2027, 2, 28))
        self.assertEqual(plan[2]["vade_tarihi"], date(2027, 3, 31))
        self.assertEqual(sum(p["tutar"] for p in plan), D("90.00"))

    def test_ay_ekle_gun_kaymaz(self):
        # 31 → 28 → 31 (kalıcı 28'e kayma yok)
        a0 = date(2027, 1, 31)
        a1 = FinansService._ay_ekle(a0, 1)
        a2 = FinansService._ay_ekle(a0, 2)
        self.assertEqual(a1, date(2027, 2, 28))
        self.assertEqual(a2, date(2027, 3, 31))


class HizmetKdvVarsayilanTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("hzm_kdv0")

    def tearDown(self):
        self.ort.kapat()

    def test_hizmet_form_kdv_oncesi_sifir(self):
        import tkinter as tk

        from database.hizmet_service import HizmetService
        from sqlalchemy import select
        from database.database import get_session
        from database.models.cari import Cari
        import hizmet_fatura_ui as hui

        HizmetService._schema_hazir = False
        HizmetService.ensure_schema()
        HizmetService.kaydet(
            {
                "hizmet_kodu": "HZ-KDV0",
                "hizmet_adi": "Test Gider",
                "hizmet_turu": "GIDER",
                "gider_sinifi": "ISLETME",
                "birim": "Adet",
                "alis_fiyati": D("50"),
                "kdv_orani": 20,
                "aktif": True,
            }
        )
        with get_session() as s:
            s.add(Cari(cari_kodu="T-KDV0", unvan="Ted KDV", cari_turu="Tedarikçi", aktif=True))
            s.commit()

        root = tk.Tk()
        root.withdraw()
        try:
            dlg = hui.HizmetFaturaDialog(root, hizmet_turu="GIDER")
            self.assertEqual(dlg.satir_girdileri["kdv_orani"].get(), "0")
            h = HizmetService.listele(hizmet_turu="GIDER", arama="HZ-KDV0")[0]
            dlg._hizmeti_forma_yaz(h)
            # Kart %20 olsa da form KDV ezilmez
            self.assertEqual(dlg.satir_girdileri["kdv_orani"].get(), "0")
            dlg.destroy()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
