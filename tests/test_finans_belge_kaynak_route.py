"""finans_belge_ac: kredi / ekstre / gider / EVB-KKD prefix yönlendirme (UI açmadan)."""

from __future__ import annotations

import unittest
from unittest.mock import patch


class FinansBelgeKaynakRouteTest(unittest.TestCase):
    def test_krk_kto_kke_gdf_prefix_isle(self):
        import belge_onizleme_ui as bou

        calls = []

        def _kredi(parent, belge_no, *, tur=""):
            calls.append(("kredi", belge_no, tur))
            return True

        def _kke(parent, belge_no):
            calls.append(("kke", belge_no))
            return True

        def _gider_ac(*a, **k):
            calls.append(("gider_ui", k))
            return True

        with (
            patch.object(bou, "_kredi_belge_ac", side_effect=_kredi),
            patch.object(bou, "_kk_ekstre_odeme_ac", side_effect=_kke),
            patch(
                "kredi_gider_fisi_ui.kredi_gider_fisini_ac",
                side_effect=_gider_ac,
            ),
        ):
            self.assertTrue(bou.finans_belge_ac(None, "KREDİ KULLANDIRIM", "KRK-2026-0001"))
            self.assertTrue(bou.finans_belge_ac(None, "KREDİ TAKSİT ÖDEME", "KTO-2026-0001"))
            self.assertTrue(bou.finans_belge_ac(None, "KK EKSTRE ÖDEME", "KKE-2026-0001"))
            self.assertTrue(bou.finans_belge_ac(None, "GİDER FİŞİ", "GDF-2026-0001"))

        self.assertEqual(calls[0][0], "kredi")
        self.assertEqual(calls[1][0], "kredi")
        self.assertEqual(calls[2][0], "kke")
        self.assertEqual(calls[3][0], "gider_ui")

    def test_evb_kkd_ve_taksit_ortak_kk_formu(self):
        import belge_onizleme_ui as bou

        calls = []

        def _kk(parent, belge_no):
            calls.append(belge_no)
            return True

        with patch.object(bou, "_kk_odeme_formu_ac", side_effect=_kk):
            self.assertTrue(bou.finans_belge_ac(None, "FİNANS", "EVB-KKD-15122"))
            self.assertTrue(bou.finans_belge_ac(None, "KK TAKSİT", "EVB-KKD-15122-T5"))
            self.assertTrue(bou.finans_belge_ac(None, "FİNANS", "KKO-2026-0021"))
            self.assertTrue(bou.finans_belge_ac(None, "ÖDEME MAKBUZU", "OMK-2026-0107-K1"))
            # Tür kaybolmadan: KK ÖDEME / PLANLI TAKSİT (prefix bağımsız belge)
            self.assertTrue(bou.finans_belge_ac(None, "KK ÖDEME", "XYZ-TEST-NO"))
            self.assertTrue(bou.finans_belge_ac(None, "PLANLI TAKSİT", "PLAN-ROW-1"))

        self.assertEqual(
            calls,
            [
                "EVB-KKD-15122",
                "EVB-KKD-15122-T5",
                "KKO-2026-0021",
                "OMK-2026-0107-K1",
                "XYZ-TEST-NO",
                "PLAN-ROW-1",
            ],
        )

    def test_kk_hareket_turu_mu(self):
        import belge_onizleme_ui as bou

        self.assertTrue(bou._kk_hareket_turu_mu("KK ÖDEME"))
        self.assertTrue(bou._kk_hareket_turu_mu("KK TAKSİT"))
        self.assertTrue(bou._kk_hareket_turu_mu("PLANLI TAKSİT"))
        self.assertFalse(bou._kk_hareket_turu_mu("BANKA GİRİŞ"))
        self.assertFalse(bou._kk_hareket_turu_mu("FİNANS"))

    def test_makbuz_kart_satiri_mi(self):
        import belge_onizleme_ui as bou

        self.assertTrue(bou._makbuz_kart_satiri_mi("OMK-2026-0107-K1"))
        self.assertTrue(bou._makbuz_kart_satiri_mi("TMK-2026-1114-K2"))
        self.assertFalse(bou._makbuz_kart_satiri_mi("OMK-2026-0107"))
        self.assertFalse(bou._makbuz_kart_satiri_mi("EVB-KKD-15122"))


if __name__ == "__main__":
    unittest.main()
