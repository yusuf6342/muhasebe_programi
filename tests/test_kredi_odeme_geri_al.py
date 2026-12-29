"""Kredi taksit — Ödemeyi Geri Al: tahsis kaldır / ödeme iptal / hatalı ÖDENDİ."""
from __future__ import annotations

import unittest
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

import database.banka_kredi_service as bks
from database.models.finans import BankaKrediOdeme, BankaKrediTaksit, FinansHareketi
from database.session_manager import oturum
from tests.test_banka_kredi_odeme import BankaKrediOdemeTest


class KrediOdemeGeriAlTests(BankaKrediOdemeTest):
    def setUp(self):
        super().setUp()
        self._orig_yetki = getattr(oturum, "permissions", None)
        oturum.permissions = {
            "finans_goruntuleme",
            "finans_duzenleme",
            "banka_kredi_odeme_iptal",
            "iptal",
            "*",
        }
        with self.Session() as s:
            t = s.get(BankaKrediTaksit, self.taksit_id)
            t.masraf = Decimal("0")
            s.commit()

    def tearDown(self):
        oturum.permissions = self._orig_yetki
        super().tearDown()

    def _kismi_ode(self, anapara: str, **kw):
        return bks.BankaKrediService.taksit_ode(
            taksit_id=self.taksit_id,
            odeme_tarihi=date.today(),
            bilesenler={
                "anapara": Decimal(anapara),
                "faiz": Decimal("0"),
                "bsmv": Decimal("0"),
                "kkdf": Decimal("0"),
                "komisyon": Decimal("0"),
                "sigorta": Decimal("0"),
                "dosya_masrafi": Decimal("0"),
                "diger_masraflar": Decimal("0"),
                "gecikme_faizi": Decimal("0"),
            },
            **kw,
        )

    def test_tahsis_kaldir_bankayi_degistirmez(self):
        odeme = self._kismi_ode("1000.00")
        belge = odeme["odeme_belge_no"]
        with self.Session() as s:
            once_fh = len(
                list(
                    s.scalars(
                        select(FinansHareketi).where(FinansHareketi.belge_no == belge)
                    ).all()
                )
            )
        sonuc = bks.BankaKrediService.odeme_taksit_bagini_kaldir(
            odeme_id=int(odeme["odeme_id"]),
            neden="yanlis taksit tahsisi",
        )
        self.assertEqual(sonuc["mod"], "TAHSIS_KALDIR")
        self.assertFalse(sonuc["banka_etkisi"])
        with self.Session() as s:
            o = s.get(BankaKrediOdeme, int(odeme["odeme_id"]))
            self.assertEqual(o.durum, "AKTIF")
            self.assertIsNone(o.taksit_id)
            sonra_fh = len(
                list(
                    s.scalars(
                        select(FinansHareketi).where(FinansHareketi.belge_no == belge)
                    ).all()
                )
            )
            self.assertEqual(once_fh, sonra_fh)
            taksit = s.get(BankaKrediTaksit, self.taksit_id)
            self.assertEqual(
                bks.BankaKrediService._d(taksit.odenen_tutar or 0, "Ödenen"),
                Decimal("0.00"),
            )
            self.assertNotEqual((taksit.durum or "").upper(), "ODENDI")

    def test_odeme_iptal_tekrar_etmez(self):
        odeme = self._kismi_ode("500.00", transaction_id=uuid4().hex)
        oid = int(odeme["odeme_id"])
        bks.BankaKrediService.odeme_iptal(odeme_id=oid, neden="hatali odeme")
        with self.assertRaises(ValueError):
            bks.BankaKrediService.odeme_iptal(odeme_id=oid, neden="ikinci kez")

    def test_hatali_odendi_bayragi_odeme_olmadan(self):
        with self.Session() as s:
            t = s.get(BankaKrediTaksit, self.taksit_id)
            t.durum = "ODENDI"
            t.odenen_tutar = Decimal("999.00")
            t.odenen_anapara = Decimal("999.00")
            t.odeme_belge_no = "YANLIS-DAMGA"
            t.odeme_tarihi = date.today() - timedelta(days=1)
            s.commit()
        oniz = bks.BankaKrediService.odeme_geri_al_onizleme(self.taksit_id)
        self.assertTrue(oniz["hatali_odendi_bayragi"])
        self.assertEqual(oniz["odemeler"], [])
        sonuc = bks.BankaKrediService.taksit_hatali_odendi_duzelt(
            taksit_id=self.taksit_id, neden="yanlis odendi damgasi"
        )
        self.assertEqual(sonuc["mod"], "HATALI_BAYRAK")
        self.assertFalse(sonuc["banka_etkisi"])
        with self.Session() as s:
            t = s.get(BankaKrediTaksit, self.taksit_id)
            self.assertEqual(
                bks.BankaKrediService._d(t.odenen_tutar or 0, "Ödenen"),
                Decimal("0.00"),
            )
            self.assertNotEqual((t.durum or "").upper(), "ODENDI")
            self.assertIsNone(t.odeme_belge_no)


if __name__ == "__main__":
    unittest.main()
