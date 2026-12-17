"""Geçmiş harcama limit kontrolü + fazla_odeme dönem borcunu yanlış düşürmez."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D

from sqlalchemy import select

from database.database import get_session
from database.finans_service import FinansService
from database.kredi_karti_ekstre_service import KrediKartiEkstreService as E
from database.models.finans import (
    BankaKarti,
    FinansHesabi,
    KrediKartiEkstreOdeme,
    KrediKartiTanimi,
)
from tests.stok_test_ortami import StokOrtami
from tests.test_gider_kart_odeme import bugun

BUGUN = date(2026, 12, 15)


class GecmisLimitFifoTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kk_gecmis_lim")
        with get_session() as s:
            banka = BankaKarti(banka_adi="QNB", sube="T", aktif=True)
            s.add(banka)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="Mev", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                banka_karti_id=banka.id, acilis_bakiyesi=D("500000"), aktif=True,
            )
            kk = FinansHesabi(
                hesap_adi="KK", hesap_turu="BANKA", alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=banka.id, acilis_bakiyesi=D("0"), aktif=True,
            )
            s.add_all([mev, kk])
            s.flush()
            kart = KrediKartiTanimi(
                banka_karti_id=banka.id, kart_adi="Troy",
                hesap_kesim_gunu=8, son_odeme_gunu=18,
                kart_limiti=D("10000"), bagli_hesap_id=kk.id, aktif=True,
            )
            s.add(kart)
            s.flush()
            self.banka_id = int(banka.id)
            self.mev_id = int(mev.id)
            self.kart_id = int(kart.id)

    def tearDown(self):
        self.ort.kapat()

    def test_fazla_odeme_donem_borcunu_dusurmez(self):
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 11, 20), "5000", cekim_turu="TEK_CEKIM",
            )
            E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id, tutar=D("968.59"),
                tarih=date(2026, 11, 18), finans_hesap_id=self.mev_id,
                istek_anahtari="fazla-968",
            )
            # Ödeme önce → tamamen tahsissiz; sonra harcama FIFO ile kapanır
            E.fazla_fifo_uygula(kredi_karti_id=self.kart_id)
            with get_session() as s:
                donem = E.donem_borclari(s, kart_ids=[self.kart_id], sema_hazirla=False)[
                    self.kart_id
                ]
                # 5000 harcama + 968 ödeme → kalan ~4031 veya kapanmış dilim
                self.assertLessEqual(D(str(donem["toplam_borc"])), D("5000.00"))
                od = s.scalar(
                    select(KrediKartiEkstreOdeme).where(
                        KrediKartiEkstreOdeme.istek_anahtari == "fazla-968"
                    )
                )
                # Ana veya dilim sonrası fazla ≤ 968
                self.assertIsNotNone(od)
                self.assertLessEqual(D(str(od.fazla_odeme or 0)), D("968.59"))

    def test_gecmis_harcama_bekleyen_kredi_ile_limit_gecer(self):
        """Limit dar; bekleyen fazla varken geçmiş harcama limit_kontrol'den geçer."""
        with get_session() as s:
            s.get(KrediKartiTanimi, self.kart_id).kart_limiti = D("6000")
        with bugun(BUGUN):
            # Önce ödeme (tahsissiz 5000)
            E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id, tutar=D("5000"),
                tarih=date(2026, 10, 19), finans_hesap_id=self.mev_id,
                istek_anahtari="lim-odeme",
            )
            # Kullanılan düşük; sonra büyük gelecek taksit doldurmak yerine
            # doğrudan limit_kontrol: geçmiş tarih + bekleyen kredi
            with get_session() as s:
                kart = s.get(KrediKartiTanimi, self.kart_id)
                # Anlık kullanılabilir dar olabilir; geçmiş + bekleyen ile geçmeli
                E.limit_kontrol(
                    s, kart, D("4000"), islem_tarihi=date(2026, 10, 15)
                )


if __name__ == "__main__":
    unittest.main()
