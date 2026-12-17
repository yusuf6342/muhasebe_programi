"""Karta serbest ödeme + FIFO mahsup — açık ekstre zorunlu değil; sıra bağımsız sonuç."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D
from unittest.mock import patch

from sqlalchemy import select

from database.database import get_session
from database.finans_service import FinansService
from database.kredi_karti_ekstre_service import KrediKartiEkstreService as E
from database.models.finans import (
    BankaKarti,
    FinansHareketi,
    FinansHesabi,
    KrediKartiEkstreOdeme,
    KrediKartiTanimi,
)
from tests.stok_test_ortami import StokOrtami
from tests.test_gider_kart_odeme import bugun

BUGUN = date(2026, 12, 15)
KESIM = 8  # her ayın 8'i


class KkSerbestOdemeFifoTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kk_serbest_fifo")
        with get_session() as s:
            banka = BankaKarti(banka_adi="QNB Test", sube="Merkez", aktif=True)
            s.add(banka)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="QNB Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT",
                banka_karti_id=banka.id,
                acilis_bakiyesi=D("500000"),
                aktif=True,
            )
            kk = FinansHesabi(
                hesap_adi="QNB Troy",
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
                kart_adi="QNB Troy Test",
                hesap_kesim_gunu=KESIM,
                son_odeme_gunu=18,
                kart_limiti=D("100000"),
                bagli_hesap_id=kk.id,
                aktif=True,
            )
            s.add(kart)
            s.flush()
            self.banka_id = int(banka.id)
            self.mev_id = int(mev.id)
            self.kk_hesap_id = int(kk.id)
            self.kart_id = int(kart.id)

    def tearDown(self):
        self.ort.kapat()

    def _harcama(self, tutar: D, tarih: date, *, anahtar: str):
        with bugun(max(tarih, BUGUN)):
            FinansService.kredi_karti_odeme(
                self.banka_id,
                self.kart_id,
                self.ort.ted_id,
                tarih,
                str(tutar),
                cekim_turu="TEK_CEKIM",
            )

    def test_acik_ekstre_yokken_odeme_tahsissiz(self):
        with bugun(BUGUN):
            sonuc = E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id,
                tutar=D("968.59"),
                tarih=date(2026, 11, 18),
                finans_hesap_id=self.mev_id,
                istek_anahtari="serbest-bos-1",
                aciklama="QNB 968,59 serbest",
            )
        self.assertFalse(sonuc.get("mevcut"))
        self.assertEqual(D(str(sonuc["tutar"])), D("968.59"))
        self.assertEqual(D(str(sonuc["fazla_odeme"])), D("968.59"))
        with get_session() as s:
            hareket = list(
                s.scalars(
                    select(FinansHareketi).where(
                        FinansHareketi.belge_no == sonuc["belge_no"]
                    )
                ).all()
            )
            self.assertEqual(len(hareket), 2)  # kaynak + kart
            self.assertEqual(sum(D(str(h.tutar)) for h in hareket), D("1937.18"))

    def test_fifo_600_900_odeme_1000(self):
        """Eski 600 + yeni 900 borca 1000 ödeme → 600+400 kapanır, 500 açık."""
        with bugun(BUGUN):
            self._harcama(D("600"), date(2026, 9, 20), anahtar="h1")
            self._harcama(D("900"), date(2026, 10, 20), anahtar="h2")
            sonuc = E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id,
                tutar=D("1000"),
                tarih=date(2026, 11, 10),
                finans_hesap_id=self.mev_id,
                istek_anahtari="fifo-1000",
            )
        self.assertEqual(D(str(sonuc["fazla_odeme"])), D("0"))
        dilimler = sonuc.get("dilimler") or []
        self.assertGreaterEqual(len(dilimler), 2)
        uyg = sorted(
            [(d["kesim_tarihi"], D(str(d["tutar"])) - D(str(d["fazla_odeme"]))) for d in dilimler]
        )
        # İlk dilim 600, ikinci 400
        baglanan = [u for _, u in uyg if u > 0]
        self.assertEqual(sum(baglanan), D("1000.00"))
        self.assertIn(D("600.00"), baglanan)
        self.assertIn(D("400.00"), baglanan)
        with get_session() as s:
            donem = E.donem_borclari(s, kart_ids=[self.kart_id], tarih=BUGUN)[self.kart_id]
            kalanlar = {
                k: D(str(g["kalan"]))
                for k, g in donem["donemler"].items()
                if D(str(g["toplam"])) > 0
            }
        # 900'lük dönemde 500 açık kalmalı
        self.assertIn(D("500.00"), set(kalanlar.values()))

    def test_odeme_once_harcama_sonra_ayni_sonuc(self):
        """Ödeme önce / harcama sonra = harcama önce / ödeme sonra."""
        with bugun(BUGUN):
            # Yol A: ödeme önce
            E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id,
                tutar=D("1000"),
                tarih=date(2026, 11, 18),
                finans_hesap_id=self.mev_id,
                istek_anahtari="sira-a-odeme",
            )
            self._harcama(D("600"), date(2026, 10, 15), anahtar="sira-a-h")
            E.fifo_yeniden_dagit(kredi_karti_id=self.kart_id)
            with get_session() as s:
                da = E.donem_borclari(s, kart_ids=[self.kart_id], tarih=BUGUN)[self.kart_id]
                kalan_a = sum(
                    (D(str(g["kalan"])) for g in da["donemler"].values()), D("0")
                )
                fazla_a = sum(
                    (
                        D(str(getattr(o, "fazla_odeme", 0) or 0))
                        for g in da["donemler"].values()
                        for o in (g.get("odemeler") or [])
                        if not o.iptal
                    ),
                    D("0"),
                )
        # Temiz ortam B
        self.ort.kapat()
        self.setUp()
        with bugun(BUGUN):
            self._harcama(D("600"), date(2026, 10, 15), anahtar="sira-b-h")
            E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id,
                tutar=D("1000"),
                tarih=date(2026, 11, 18),
                finans_hesap_id=self.mev_id,
                istek_anahtari="sira-b-odeme",
            )
            with get_session() as s:
                db = E.donem_borclari(s, kart_ids=[self.kart_id], tarih=BUGUN)[self.kart_id]
                kalan_b = sum(
                    (D(str(g["kalan"])) for g in db["donemler"].values()), D("0")
                )
                fazla_b = sum(
                    (
                        D(str(getattr(o, "fazla_odeme", 0) or 0))
                        for g in db["donemler"].values()
                        for o in (g.get("odemeler") or [])
                        if not o.iptal
                    ),
                    D("0"),
                )
        self.assertEqual(kalan_a, kalan_b)
        self.assertEqual(fazla_a, fazla_b)
        self.assertEqual(fazla_a, D("400.00"))
        self.assertEqual(kalan_a, D("0.00"))

    def test_yeniden_dagit_idempotent(self):
        with bugun(BUGUN):
            self._harcama(D("500"), date(2026, 10, 10), anahtar="idemp-h")
            E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id,
                tutar=D("500"),
                tarih=date(2026, 11, 1),
                finans_hesap_id=self.mev_id,
                istek_anahtari="idemp-o",
            )
            r1 = E.fifo_yeniden_dagit(kredi_karti_id=self.kart_id)
            r2 = E.fifo_yeniden_dagit(kredi_karti_id=self.kart_id)
        self.assertEqual(r2["degisen_grup"], 0)
        with get_session() as s:
            odemeler = list(
                s.scalars(
                    select(KrediKartiEkstreOdeme).where(
                        KrediKartiEkstreOdeme.iptal.is_(False)
                    )
                ).all()
            )
        self.assertGreaterEqual(len(odemeler), 1)
        # Tek finans belge — mükerrer hareket yok
        with get_session() as s:
            belgeler = {
                o.finans_belge_no or o.belge_no
                for o in odemeler
            }
            for fb in belgeler:
                hareketler = list(
                    s.scalars(
                        select(FinansHareketi).where(FinansHareketi.belge_no == fb)
                    ).all()
                )
                # Ana belgede 2 hareket (kaynak+kart); dilim belgelerinde 0
                if fb and "-S" not in str(fb):
                    self.assertEqual(len(hareketler), 2, fb)


if __name__ == "__main__":
    unittest.main()
