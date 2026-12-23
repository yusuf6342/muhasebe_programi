"""H132 Aralık taksidi: açık listede yok; ödenmiş görünümde KTO belgesiyle görünür."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from database import giris_ozet_service as go

D = Decimal
GUN = date(2026, 12, 10)


class H132OdenmisGorunumTest(unittest.TestCase):
    def test_aylik_odenmis_acik_toplama_katilmaz(self):
        taksit = MagicMock()
        taksit.id = 33
        taksit.taksit_no = 13
        taksit.vade_tarihi = date(2026, 12, 11)
        taksit.odeme_belge_no = "KTO-2026-0007"
        taksit.odeme_tarihi = date(2026, 11, 11)
        taksit.anapara = D("16638.88")
        taksit.faiz = D("11371.68")
        taksit.masraf = D("0")

        kredi = MagicMock()
        kredi.belge_no = "EVB-KR-H132"
        kredi.kredi_adi = "Akbank 2 Nolu Kredi"
        kredi.para_birimi = "TRY"
        kredi.taksit_sayisi = 24
        kredi.taksitler = [taksit]
        kredi.kur = None

        b = MagicMock()
        b.s = MagicMock()
        b.d = GUN
        b.s.scalars.return_value.all.return_value = [kredi]

        with patch("database.banka_kredi_service.BankaKrediService") as K:
            K.taksit_kalan_asof.return_value = D("0")
            K.taksit_bilesenleri.return_value = {
                "anapara": D("16638.88"),
                "faiz": D("11371.68"),
                "toplam": D("28010.56"),
            }
            K._taksit_odenen_asof.return_value = D("28010.56")
            K._taksit_anapara_odenen_asof.return_value = D("16638.88")
            K._kalan_anapara.return_value = D("382694.24")
            acik, borc, _, odenmis = go._kredi_kalemleri(b)

        self.assertEqual(acik, [])
        self.assertEqual(len(odenmis), 1)
        self.assertEqual(odenmis[0]["belge_no"], "EVB-KR-H132")
        self.assertEqual(odenmis[0]["tutar"], D("28010.56"))  # brüt görünüm
        self.assertEqual(odenmis[0]["acik_kalan_tutar"], D("0.00"))
        self.assertEqual(odenmis[0]["kapanan_tutar"], D("28010.56"))
        # Açık toplam ödenmiş tutarı saymamalı
        self.assertEqual(sum((k["tutar"] for k in acik), D("0")), D("0"))
        self.assertTrue(odenmis[0]["odenmis"])
        self.assertIn("KTO-2026-0007", odenmis[0]["aciklama"])
        ay1 = go.sutun_kalemleri(odenmis, GUN, "ay1", yalniz_acik=False)
        self.assertEqual(len(ay1), 1)


if __name__ == "__main__":
    unittest.main()
