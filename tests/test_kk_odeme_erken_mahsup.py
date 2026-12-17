"""Ödeme tarihinden sonraki kesime erken mahsup yok; iptal paylar ödemeyi yutmaz.

Gerçek olaylar (QNB 19.10→08.11, iptal-pay 0010) + tutar/tarih/sıra varyasyonları.
"""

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
    KrediKartiEkstreOdemeTaksit,
    KrediKartiOdeme,
    KrediKartiOdemeTaksit,
    KrediKartiTanimi,
)
from tests.stok_test_ortami import StokOrtami
from tests.test_gider_kart_odeme import bugun

BUGUN = date(2026, 12, 15)


class ErkenMahsupTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kk_erken_mah")
        with get_session() as s:
            banka = BankaKarti(banka_adi="B", aktif=True)
            s.add(banka)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="M", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                banka_karti_id=banka.id, acilis_bakiyesi=D("100000"), aktif=True,
            )
            kk = FinansHesabi(
                hesap_adi="K", hesap_turu="BANKA", alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=banka.id, acilis_bakiyesi=D("0"), aktif=True,
            )
            s.add_all([mev, kk])
            s.flush()
            kart = KrediKartiTanimi(
                banka_karti_id=banka.id, kart_adi="T",
                hesap_kesim_gunu=8, son_odeme_gunu=18,
                kart_limiti=D("50000"), bagli_hesap_id=kk.id, aktif=True,
            )
            s.add(kart)
            s.flush()
            self.banka_id = int(banka.id)
            self.mev_id = int(mev.id)
            self.kart_id = int(kart.id)
            self.kk_hesap_id = int(kk.id)

    def tearDown(self):
        self.ort.kapat()

    def _nov_taksit(self, s):
        for t in s.scalars(select(KrediKartiOdemeTaksit)).all():
            o = s.get(KrediKartiOdeme, t.odeme_id)
            if o and int(o.kredi_karti_id) == self.kart_id:
                don = E.taksit_kesimi(o, t, s.get(KrediKartiTanimi, self.kart_id))
                if don and don["kesim_tarihi"] == date(2026, 11, 8):
                    return t
        return None

    def _oct_taksit(self, s):
        for t in s.scalars(select(KrediKartiOdemeTaksit)).all():
            o = s.get(KrediKartiOdeme, t.odeme_id)
            if o and int(o.kredi_karti_id) == self.kart_id:
                don = E.taksit_kesimi(o, t, s.get(KrediKartiTanimi, self.kart_id))
                if don and don["kesim_tarihi"] == date(2026, 10, 8):
                    return t
        return None

    def _bagla_yanlis_nov_pay(self, s, od, tutar: D):
        """Geçerli ekstreyi koruyup Nov taksitine hatalı pay bağla (Evo tarzı)."""
        nov_t = self._nov_taksit(s)
        if nov_t is not None and od is not None:
            s.add(KrediKartiEkstreOdemeTaksit(
                ekstre_odeme_id=od.id, taksit_id=nov_t.id, tutar=tutar,
            ))
            s.flush()

    def test_odeme_tarihinden_sonraki_kesime_erken_mahsup_yok(self):
        """19.10 ödemesi 08.11 dönem taksitine pay bağlı olsa bile Nov'u kapatmaz."""
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 10, 5), "3000", cekim_turu="TEK_CEKIM",
            )
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 10, 25), "2000", cekim_turu="TEK_CEKIM",
            )
            sonuc = E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id, tutar=D("3000"),
                tarih=date(2026, 10, 19), finans_hesap_id=self.mev_id,
                istek_anahtari="erken-1",
            )
            with get_session() as s:
                od = s.scalar(
                    select(KrediKartiEkstreOdeme).where(
                        KrediKartiEkstreOdeme.belge_no == sonuc["belge_no"]
                    )
                )
                self._bagla_yanlis_nov_pay(s, od, D("2000"))
                donem = E.donem_borclari(s, kart_ids=[self.kart_id], sema_hazirla=False)[
                    self.kart_id
                ]
                nov = donem["donemler"].get(date(2026, 11, 8))
                oct_ = donem["donemler"].get(date(2026, 10, 8))
                if nov is not None and D(str(nov["toplam"])) > 0:
                    self.assertGreater(
                        D(str(nov["kalan"])), D("0"),
                        "19.10 ödemesi 08.11 kalanını sıfırlamamalı",
                    )
                if oct_ is not None:
                    self.assertEqual(D(str(oct_["kalan"])), D("0"))

    def test_iptal_pay_kalan_hedefe_yazar(self):
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 11, 1), "1000", cekim_turu="TEK_CEKIM",
            )
            E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id, tutar=D("1000"),
                tarih=date(2026, 11, 18), finans_hesap_id=self.mev_id,
                istek_anahtari="iptal-pay-1",
            )
            with get_session() as s:
                od = s.scalar(
                    select(KrediKartiEkstreOdeme).where(
                        KrediKartiEkstreOdeme.istek_anahtari == "iptal-pay-1"
                    )
                )
                t = s.scalars(select(KrediKartiOdemeTaksit)).first()
                s.add(KrediKartiEkstreOdemeTaksit(
                    ekstre_odeme_id=od.id, taksit_id=t.id, tutar=D("1000"), iptal=True,
                ))
                s.flush()
                donem = E.donem_borclari(s, kart_ids=[self.kart_id], sema_hazirla=False)[
                    self.kart_id
                ]
                nov = donem["donemler"][date(2026, 11, 8)]
                self.assertEqual(D(str(nov["kalan"])), D("0.00"))

    def test_farkli_tutar_tarih_erken_mahsup(self):
        """4837,29 / 19.10 tarzı — kısmi Ekim ödemesi Nov harcamasını kapatmaz."""
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 10, 2), "4837.29", cekim_turu="TEK_CEKIM",
            )
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 10, 20), "968.59", cekim_turu="TEK_CEKIM",
            )
            sonuc = E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id, tutar=D("4837.29"),
                tarih=date(2026, 10, 19), finans_hesap_id=self.mev_id,
                istek_anahtari="erken-4837",
            )
            with get_session() as s:
                od = s.scalar(
                    select(KrediKartiEkstreOdeme).where(
                        KrediKartiEkstreOdeme.belge_no == sonuc["belge_no"]
                    )
                )
                self._bagla_yanlis_nov_pay(s, od, D("968.59"))
                donem = E.donem_borclari(s, kart_ids=[self.kart_id], sema_hazirla=False)[
                    self.kart_id
                ]
                nov = donem["donemler"][date(2026, 11, 8)]
                self.assertEqual(D(str(nov["kalan"])), D("968.59"))
                oct_ = donem["donemler"].get(date(2026, 10, 8))
                if oct_ is not None:
                    self.assertEqual(D(str(oct_["kalan"])), D("0"))

    def test_giris_sirasi_bagimsiz(self):
        """Önce Nov harcama sonra Ekim harcama + erken ödeme — aynı sonuç."""
        with bugun(BUGUN):
            # Ters giriş sırası
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 10, 28), "1500", cekim_turu="TEK_CEKIM",
            )
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 10, 3), "2500", cekim_turu="TEK_CEKIM",
            )
            sonuc = E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id, tutar=D("2500"),
                tarih=date(2026, 10, 19), finans_hesap_id=self.mev_id,
                istek_anahtari="sira-1",
            )
            with get_session() as s:
                od = s.scalar(
                    select(KrediKartiEkstreOdeme).where(
                        KrediKartiEkstreOdeme.belge_no == sonuc["belge_no"]
                    )
                )
                self._bagla_yanlis_nov_pay(s, od, D("1500"))
                donem = E.donem_borclari(s, kart_ids=[self.kart_id], sema_hazirla=False)[
                    self.kart_id
                ]
                self.assertEqual(
                    D(str(donem["donemler"][date(2026, 11, 8)]["kalan"])), D("1500")
                )
                oct_ = donem["donemler"].get(date(2026, 10, 8))
                if oct_ is not None:
                    self.assertEqual(D(str(oct_["kalan"])), D("0"))

    def test_yalniz_iptal_pay_gecerli_ekstrede(self):
        """Geçerli kesimde tüm paylar iptal → tutar-fazla döneme yazılır (QNB 0010)."""
        with bugun(BUGUN):
            # Yalnız Nov döneminde (kesim 08.11) tek harcama
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 11, 1), "800", cekim_turu="TEK_CEKIM",
            )
            E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id, tutar=D("800"),
                tarih=date(2026, 11, 18), finans_hesap_id=self.mev_id,
                istek_anahtari="sadece-iptal",
            )
            with get_session() as s:
                od = s.scalar(
                    select(KrediKartiEkstreOdeme).where(
                        KrediKartiEkstreOdeme.istek_anahtari == "sadece-iptal"
                    )
                )
                # Mevcut payları iptal et + yeni iptal pay ekle
                for p in s.scalars(
                    select(KrediKartiEkstreOdemeTaksit).where(
                        KrediKartiEkstreOdemeTaksit.ekstre_odeme_id == od.id
                    )
                ).all():
                    p.iptal = True
                t = self._nov_taksit(s) or s.scalars(select(KrediKartiOdemeTaksit)).first()
                s.add(KrediKartiEkstreOdemeTaksit(
                    ekstre_odeme_id=od.id, taksit_id=t.id, tutar=D("800"), iptal=True,
                ))
                s.flush()
                donem = E.donem_borclari(s, kart_ids=[self.kart_id], sema_hazirla=False)[
                    self.kart_id
                ]
                self.assertEqual(
                    D(str(donem["donemler"][date(2026, 11, 8)]["kalan"])), D("0")
                )

    def test_kesimden_onceki_odeme_onceki_donem_kapaliysa_kendi_ekstresini_azaltir(self):
        """Önceki dönem kapalıysa kesimden önceki ödeme kaydedildiği ekstreyi azaltır."""
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 10, 20), "309.75", cekim_turu="TEK_CEKIM",
            )
            with get_session() as s:
                from database.models.finans import KrediKartiEkstre

                ek = KrediKartiEkstre(
                    kredi_karti_id=self.kart_id,
                    kesim_tarihi=date(2026, 11, 8),
                    donem_baslangic=date(2026, 10, 9),
                    donem_bitis=date(2026, 11, 8),
                    son_odeme_tarihi=date(2026, 11, 18),
                )
                s.add(ek)
                s.flush()
                s.add(KrediKartiEkstreOdeme(
                    ekstre_id=ek.id, belge_no="KKE-ONCE", tarih=date(2026, 11, 5),
                    tutar=D("309.75"), fazla_odeme=D("0"),
                ))
                s.flush()
                donem = E.donem_borclari(s, kart_ids=[self.kart_id], sema_hazirla=False)[self.kart_id]
                nov = donem["donemler"][date(2026, 11, 8)]
                self.assertEqual(D(str(nov["odenen"])), D("309.75"))
                self.assertEqual(D(str(nov["kalan"])), D("0.00"))
                oct_ = donem["donemler"].get(date(2026, 10, 8))
                if oct_ is not None:
                    self.assertEqual(D(str(oct_["odenen"])), D("0.00"))

    def test_fazla_odeme_donem_dusmez(self):
        """fazla_odeme payı dönem borcundan düşülmez."""
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka_id, self.kart_id, self.ort.ted_id,
                date(2026, 11, 1), "1000", cekim_turu="TEK_CEKIM",
            )
            E.serbest_odeme_yap(
                kredi_karti_id=self.kart_id, tutar=D("1500"),
                tarih=date(2026, 11, 18), finans_hesap_id=self.mev_id,
                istek_anahtari="fazla-1",
            )
            with get_session() as s:
                od = s.scalar(
                    select(KrediKartiEkstreOdeme).where(
                        KrediKartiEkstreOdeme.istek_anahtari == "fazla-1"
                    )
                )
                self.assertGreaterEqual(D(str(od.fazla_odeme or 0)), D("500"))
                # Tüm aktif payları sil → no-paylar + fazla yolu
                for p in list(s.scalars(
                    select(KrediKartiEkstreOdemeTaksit).where(
                        KrediKartiEkstreOdemeTaksit.ekstre_odeme_id == od.id
                    )
                ).all()):
                    s.delete(p)
                s.flush()
                donem = E.donem_borclari(s, kart_ids=[self.kart_id], sema_hazirla=False)[
                    self.kart_id
                ]
                nov = donem["donemler"][date(2026, 11, 8)]
                # 1000 borç, 1500 ödeme ama 500 fazla → kalan 0, odenen dönem 1000
                self.assertEqual(D(str(nov["kalan"])), D("0"))
                self.assertEqual(D(str(nov["odenen"])), D("1000"))


if __name__ == "__main__":
    unittest.main()
