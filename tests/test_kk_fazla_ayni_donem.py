"""Eski fazla pay, aynı ödemenin açık dönemini kapatır; sonraki kesime geçmez."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D

from sqlalchemy import select

from database.database import get_session
from database.finans_service import FinansService
from database.kk_vade_aktarim_service import KkVadeAktarimService
from database.kredi_karti_ekstre_service import KrediKartiEkstreService as E
from database.models.finans import (
    BankaKarti,
    FinansHesabi,
    KrediKartiEkstre,
    KrediKartiEkstreOdeme,
    KrediKartiEkstreOdemeTaksit,
    KrediKartiOdeme,
    KrediKartiOdemeTaksit,
    KrediKartiTanimi,
)
from tests.stok_test_ortami import StokOrtami
from tests.test_gider_kart_odeme import bugun

BUGUN = date(2026, 12, 16)


class FazlaAyniDonemTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kk_fazla_ayni")
        with get_session() as s:
            banka = BankaKarti(banka_adi="QNB", sube="T", aktif=True)
            s.add(banka)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="Mev",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT",
                banka_karti_id=banka.id,
                acilis_bakiyesi=D("500000"),
                aktif=True,
            )
            kk = FinansHesabi(
                hesap_adi="KK",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=banka.id,
                acilis_bakiyesi=D("0"),
                aktif=True,
            )
            s.add_all([mev, kk])
            s.flush()
            kart = KrediKartiTanimi(
                banka_karti_id=banka.id,
                kart_adi="Troy",
                hesap_kesim_gunu=8,
                son_odeme_gunu=18,
                kart_limiti=D("100000"),
                bagli_hesap_id=kk.id,
                aktif=True,
            )
            s.add(kart)
            s.flush()
            self.banka_id = int(banka.id)
            self.mev_id = int(mev.id)
            self.kart_id = int(kart.id)

    def tearDown(self):
        self.ort.kapat()

    def test_fazla_ayni_acik_donemi_kapatir_sonraki_kesime_gecmez(self):
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 9, 20), "1000", cekim_turu="TEK_CEKIM",
            )
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 10, 20), "400", cekim_turu="TEK_CEKIM",
            )
            with get_session() as s:
                kart = s.get(KrediKartiTanimi, self.kart_id)
                ekstre = KkVadeAktarimService._ekstre_garanti(
                    s, kart, date(2026, 10, 8), date(2026, 10, 18)
                )
                s.add(
                    KrediKartiEkstreOdeme(
                        ekstre_id=ekstre.id,
                        belge_no="KKE-TEST-FAZLA",
                        tarih=date(2026, 10, 19),
                        tutar=D("1000.00"),
                        hesap_turu="BANKA",
                        finans_hesap_id=self.mev_id,
                        kart_hesap_id=kart.bagli_hesap_id,
                        aciklama="test fazla",
                        finans_belge_no="KKE-TEST-FAZLA",
                        kaynak="EKSTRE",
                        fazla_odeme=D("400.00"),
                    )
                )
                s.flush()
                veri = E.donem_borclari(s, kart_ids=[self.kart_id], tarih=BUGUN, sema_hazirla=False)[
                    self.kart_id
                ]
                ekim = veri["donemler"][date(2026, 10, 8)]
                kasim = veri["donemler"][date(2026, 11, 8)]
                self.assertEqual(D(str(ekim["toplam"])), D("1000.00"))
                self.assertEqual(D(str(ekim["kalan"])), D("0.00"))
                self.assertEqual(D(str(kasim["kalan"])), D("400.00"))
                kullanilmayan = sum(
                    (D(str(x["tutar"])) for x in veri.get("kullanilmayan_odeme") or []),
                    D("0"),
                )
                self.assertEqual(kullanilmayan, D("0.00"))

    def test_mahsuplu_taksit_silinemez(self):
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 9, 20), "500", cekim_turu="TEK_CEKIM",
            )
            with get_session() as s:
                odeme = s.scalar(select(KrediKartiOdeme).where(KrediKartiOdeme.kredi_karti_id == self.kart_id))
                taksit = s.scalar(
                    select(KrediKartiOdemeTaksit).where(KrediKartiOdemeTaksit.odeme_id == odeme.id)
                )
                kart = s.get(KrediKartiTanimi, self.kart_id)
                ekstre = s.scalar(
                    select(KrediKartiEkstre).where(KrediKartiEkstre.kredi_karti_id == self.kart_id)
                )
                if ekstre is None:
                    ekstre = KkVadeAktarimService._ekstre_garanti(
                    s, kart, date(2026, 10, 8), date(2026, 10, 18)
                )
                kayit = KrediKartiEkstreOdeme(
                    ekstre_id=ekstre.id,
                    belge_no="KKE-TEST-BAG",
                    tarih=date(2026, 10, 19),
                    tutar=D("100.00"),
                    hesap_turu="BANKA",
                    finans_hesap_id=self.mev_id,
                    kart_hesap_id=kart.bagli_hesap_id,
                    finans_belge_no="KKE-TEST-BAG",
                    kaynak="SERBEST",
                    fazla_odeme=D("0"),
                )
                s.add(kayit)
                s.flush()
                s.add(
                    KrediKartiEkstreOdemeTaksit(
                        ekstre_odeme_id=kayit.id, taksit_id=int(taksit.id), tutar=D("100.00")
                    )
                )
                s.flush()
                belge = odeme.belge_no
            with self.assertRaises(ValueError):
                FinansService.kredi_karti_odeme(
                    self.banka_id,
                    self.kart_id,
                    self.ort.ted_id,
                    date(2026, 9, 20),
                    "500",
                    cekim_turu="TEK_CEKIM",
                    belge_no=belge,
                )


if __name__ == "__main__":
    unittest.main()
