"""Tek çekim ana + -T1 liste birleştirme; mali çift sayım yok."""
from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D

from sqlalchemy import select

from tests.stok_test_ortami import StokOrtami
from database.database import get_session
from database.finans_service import FinansService
from database import gider_kart_odeme_service as gk
from database.models.finans import (
    BankaKarti,
    FinansHareketi,
    FinansHesabi,
    KrediKartiOdeme,
    KrediKartiTanimi,
)
from database.models.hizmet import HizmetKarti

ISLEM = date(2026, 10, 26)
K1 = date(2026, 11, 16)


class TekCekimListeBirlestirTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kk_tek_birlestir")
        with get_session() as s:
            banka = BankaKarti(banka_adi="TestBanka", sube="Merkez", aktif=True)
            s.add(banka)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT",
                banka_karti_id=banka.id,
                acilis_bakiyesi=D("100000"),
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
                kart_adi="Test Kart",
                bagli_hesap_id=kk.id,
                hesap_kesim_gunu=16,
                son_odeme_gunu=26,
                aktif=True,
            )
            h = HizmetKarti(
                hizmet_kodu="G1", hizmet_adi="Test Gider", hizmet_turu="GIDER", aktif=True
            )
            s.add_all([kart, h])
            s.flush()
            self.banka_id = int(banka.id)
            self.kart_id = int(kart.id)
            self.kk_hesap_id = int(kk.id)
            self.hizmet_id = int(h.id)

    def tearDown(self):
        self.ort.kapat()

    def test_tek_cekim_listede_tek_satir_borc_bir_kez(self):
        sonuc = gk.kart_ile_ode(
            istek_anahtari="tek-birlestir-1",
            kredi_karti_id=self.kart_id,
            islem_tarihi=ISLEM,
            gider_tutari=D("15"),
            plan=gk.esit_taslak(self.kart_id, K1, 1, "15"),
            faiz_durumu=gk.FAIZSIZ,
            hizmet_id=self.hizmet_id,
            kaynak={"tur": gk.KAYNAK_GIDER_FISI},
            aciklama="bsmv",
        )
        ana = sonuc["kart_odeme"]
        with get_session() as s:
            hs = list(
                s.scalars(
                    select(FinansHareketi).where(FinansHareketi.belge_no.like(ana + "%"))
                ).all()
            )
            # Mali: ana borç + nötr -T1 (silinmez)
            self.assertGreaterEqual(len(hs), 2)
            etki = sum(
                (D(str(h.tutar)) * FinansService.hareket_isareti(h.hareket_turu) for h in hs),
                D("0"),
            )
            self.assertEqual(etki, D("15.00"))
            gider_adet = sum(1 for h in hs if (h.hareket_turu or "") == "KK ÖDEME")
            self.assertEqual(gider_adet, 1)

        satirlar = FinansService.kredi_karti_birlesik_hareketler(
            self.banka_id, kredi_karti_id=self.kart_id
        )
        ilgili = [r for r in satirlar if (r.get("belge_no") or "").startswith(ana)]
        self.assertEqual(len(ilgili), 1, ilgili)
        r = ilgili[0]
        self.assertEqual(r["belge_no"], ana)
        self.assertEqual(int(r.get("taksit_no") or 0), 1)
        self.assertEqual(int(r.get("taksit_sayisi") or 0), 1)
        self.assertEqual(r.get("isaret"), 1)
        self.assertEqual(FinansService.kk_odeme_belge_coz(f"{ana}-T1"), ana)

    def test_cok_taksit_ana_ve_ayrinti_cift_borc_yok(self):
        sonuc = gk.kart_ile_ode(
            istek_anahtari="cok-taksit-1",
            kredi_karti_id=self.kart_id,
            islem_tarihi=ISLEM,
            gider_tutari=D("90"),
            plan=gk.esit_taslak(self.kart_id, K1, 3, "90"),
            faiz_durumu=gk.FAIZSIZ,
            hizmet_id=self.hizmet_id,
            kaynak={"tur": gk.KAYNAK_GIDER_FISI},
            aciklama="uc taksit",
        )
        ana = sonuc["kart_odeme"]
        with get_session() as s:
            hs = list(
                s.scalars(
                    select(FinansHareketi).where(FinansHareketi.belge_no.like(ana + "%"))
                ).all()
            )
            etki = sum(
                (D(str(h.tutar)) * FinansService.hareket_isareti(h.hareket_turu) for h in hs),
                D("0"),
            )
            self.assertEqual(etki, D("90.00"))
            odeme_n = sum(1 for h in hs if (h.hareket_turu or "") == "KK ÖDEME")
            taksit_n = sum(1 for h in hs if (h.hareket_turu or "") == "KK TAKSİT")
            self.assertEqual(odeme_n, 1)
            self.assertEqual(taksit_n, 3)

        satirlar = FinansService.kredi_karti_birlesik_hareketler(
            self.banka_id, kredi_karti_id=self.kart_id
        )
        ilgili = [r for r in satirlar if (r.get("belge_no") or "").startswith(ana)]
        # Ana + 3 ayrıntı (birleştirilmez)
        self.assertEqual(len(ilgili), 4, ilgili)
        ana_satir = [r for r in ilgili if r["belge_no"] == ana]
        self.assertEqual(len(ana_satir), 1)
        self.assertEqual(ana_satir[0].get("isaret"), 1)
        tn = [r for r in ilgili if "-T" in (r.get("belge_no") or "")]
        self.assertEqual(len(tn), 3)
        self.assertTrue(all(r.get("isaret") == 0 for r in tn))


if __name__ == "__main__":
    unittest.main()
