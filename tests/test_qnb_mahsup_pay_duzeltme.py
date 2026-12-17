"""QNB Troy mahsup düzeltmesi: önceki dönemi kapatan ödemenin payı yeni dönem taksitini kapatmamalı.

Geçici test veritabanı (StokOrtami); canlı veriye dokunmaz. Kart: kesim günü 8, son ödeme 18.
Senaryo (QNB 08.12.2026 kesimi ile aynı mantık): 18.11 ödemesi eski (kesim 10.11 damgalı) ekstreye bağlı;
payların biri 09.11 yansımalı taksite (08.12 ekstresi) düşmüş.
"""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D

from sqlalchemy import func, select

from database.database import get_session
from database.kredi_karti_ekstre_service import KrediKartiEkstreService as E
from database.models.finans import (
    BankaKarti,
    FinansHesabi,
    KartBakiyeOnarimGunlugu,
    KrediKartiEkstre,
    KrediKartiEkstreOdeme,
    KrediKartiEkstreOdemeTaksit,
    KrediKartiOdeme,
    KrediKartiOdemeTaksit,
    KrediKartiTanimi,
)
from tests.stok_test_ortami import StokOrtami
from tools.dnm_d2 import d2_qnb_mahsup_duzelt as duzelt

ASOF = date(2026, 12, 12)
KESIM_ESKI = date(2026, 11, 8)
KESIM_YENI = date(2026, 12, 8)


class QnbMahsupPayDuzeltmeTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("qnb_mahsup")
        with get_session() as s:
            banka = BankaKarti(banka_adi="QNB", sube="Merkez", aktif=True)
            s.add(banka)
            s.flush()
            mev = FinansHesabi(hesap_adi="QNB Mevduat", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                               banka_karti_id=banka.id, acilis_bakiyesi=D("500000"), aktif=True)
            kk = FinansHesabi(hesap_adi="QNB Kredi Kartı", hesap_turu="BANKA", alt_hesap_turu="KREDI_KARTI",
                              banka_karti_id=banka.id, acilis_bakiyesi=D("0"), aktif=True)
            s.add_all([mev, kk])
            s.flush()
            kart = KrediKartiTanimi(banka_karti_id=banka.id, kart_adi="QNB TROY", hesap_kesim_gunu=8,
                                    son_odeme_gunu=18, kart_limiti=D("100000"), bagli_hesap_id=kk.id,
                                    aktif=True)
            s.add(kart)
            s.flush()
            self.kart_id, self.banka_id = int(kart.id), int(banka.id)

            def taksit(belge, vade, no, durum):
                o = KrediKartiOdeme(
                    belge_no=belge, tarih=date(2026, 9, 9), vade_tarihi=vade, banka_karti_id=banka.id,
                    kredi_karti_id=kart.id, cari_id=0, cekim_turu="TAKSITLI", taksit_sayisi=6,
                    tutar=D("100"), durum="AÇIK", kaynak_turu="CARI")
                s.add(o)
                s.flush()
                t = KrediKartiOdemeTaksit(odeme_id=o.id, taksit_no=no, vade_tarihi=vade, tutar=D("100"),
                                          durum=durum, plan_versiyon=1, aktif=True)
                s.add(t)
                s.flush()
                return t

            self.t_eski = taksit("EVB-T-2", date(2026, 10, 9), 2, "ODENDI")   # 08.11 ekstresi
            self.t_yeni = taksit("EVB-T-3", date(2026, 11, 9), 3, "ODENDI")   # 08.12 ekstresi (yanlışlıkla ödendi)
            # Eski (kesim 10.11 damgalı, geçersiz) ekstre + 18.11 ödemesi
            e_eski = KrediKartiEkstre(kredi_karti_id=kart.id, kesim_tarihi=date(2026, 11, 10),
                                      donem_baslangic=date(2026, 10, 11), donem_bitis=date(2026, 11, 10),
                                      son_odeme_tarihi=date(2026, 11, 20), durum="FAZLA", kesin=True)
            e_yeni = KrediKartiEkstre(kredi_karti_id=kart.id, kesim_tarihi=KESIM_YENI,
                                      donem_baslangic=date(2026, 11, 9), donem_bitis=KESIM_YENI,
                                      son_odeme_tarihi=date(2026, 12, 18), durum="KISMI", kesin=True)
            s.add_all([e_eski, e_yeni])
            s.flush()
            od = KrediKartiEkstreOdeme(ekstre_id=e_eski.id, belge_no="KKE-T-0010", tarih=date(2026, 11, 18),
                                       tutar=D("1000"), hesap_turu="MEVDUAT", finans_hesap_id=mev.id,
                                       fazla_odeme=D("800"), kaynak="EKSTRE")
            s.add(od)
            s.flush()
            self.pay_eski = KrediKartiEkstreOdemeTaksit(ekstre_odeme_id=od.id, taksit_id=self.t_eski.id,
                                                        tutar=D("100"), iptal=False)
            self.pay_yeni = KrediKartiEkstreOdemeTaksit(ekstre_odeme_id=od.id, taksit_id=self.t_yeni.id,
                                                        tutar=D("100"), iptal=False)
            s.add_all([self.pay_eski, self.pay_yeni])
            s.flush()
            self.pay_yeni_id, self.pay_eski_id = int(self.pay_yeni.id), int(self.pay_eski.id)
            self.t_yeni_id, self.t_eski_id = int(self.t_yeni.id), int(self.t_eski.id)
            self.od_id = int(od.id)
            self.e_yeni_id = int(e_yeni.id)

    def tearDown(self):
        self.ort.kapat()

    def donem(self, kesim):
        with get_session() as s:
            g = E.donem_borclari(s, kart_ids=[self.kart_id], tarih=ASOF)[self.kart_id]["donemler"][kesim]
            return D(str(g["toplam"])), D(str(g["odenen"])), D(str(g["kalan"]))

    def duzelt(self):
        E.schema_hazirla()  # SQLite'ta yazan oturum açıkken şema yazımı kilitlenmesin
        with get_session() as s:
            h = duzelt.hedef_bul(s, odeme_belge="KKE-T-0010", taksit_belge="EVB-T-3", taksit_no=3)
            self.assertNotIsInstance(h, dict)
            od, kart, taksit, bag = h
            return duzelt.pay_iptal_et(s, od=od, kart=kart, taksit=taksit, bag=bag, kesim=KESIM_YENI,
                                       beklenen_pay=D("100"), asof=ASOF, onarim_kodu="TEST_QNB_MAHSUP")

    def gunluk_sayisi(self):
        with get_session() as s:
            return s.scalar(select(func.count()).select_from(KartBakiyeOnarimGunlugu).where(
                KartBakiyeOnarimGunlugu.onarim_kodu == "TEST_QNB_MAHSUP"))

    def test_once_yanlis_mahsup_sonra_yeni_donem_odenmemis(self):
        self.assertEqual(self.donem(KESIM_ESKI), (D("100.00"), D("100.00"), D("0.00")))
        self.assertEqual(self.donem(KESIM_YENI), (D("100.00"), D("100.00"), D("0.00")))  # hatalı hal
        r = self.duzelt()
        self.assertTrue(r["ok"], r)
        # 08.12 dönemi ödenmemiş; 08.11 dönemi ödemesi korunur
        self.assertEqual(self.donem(KESIM_YENI), (D("100.00"), D("0.00"), D("100.00")))
        self.assertEqual(self.donem(KESIM_ESKI), (D("100.00"), D("100.00"), D("0.00")))

    def test_odeme_silinmez_pay_iptal_taksit_durum_fazla_ve_ekstre_ozeti(self):
        self.duzelt()
        with get_session() as s:
            od = s.get(KrediKartiEkstreOdeme, self.od_id)
            self.assertEqual(D(str(od.tutar)), D("1000.00"))
            self.assertFalse(od.iptal)
            self.assertEqual(D(str(od.fazla_odeme)), D("900.00"))  # 1000 − geçerli pay 100
            self.assertTrue(s.get(KrediKartiEkstreOdemeTaksit, self.pay_yeni_id).iptal)
            self.assertFalse(s.get(KrediKartiEkstreOdemeTaksit, self.pay_eski_id).iptal)
            self.assertEqual(s.get(KrediKartiOdemeTaksit, self.t_yeni_id).durum, "KARTA_ISLENDI")
            self.assertEqual(s.get(KrediKartiOdemeTaksit, self.t_eski_id).durum, "ODENDI")
            e = s.get(KrediKartiEkstre, self.e_yeni_id)
            self.assertEqual((D(str(e.toplam_borc)), D(str(e.odenen)), D(str(e.kalan))),
                             (D("100.00"), D("0.00"), D("100.00")))

    def test_yeni_finansal_kayit_yok_ve_gunluk_eski_yeni_degerle(self):
        E.schema_hazirla()
        with get_session() as s:
            once = (s.scalar(select(func.count()).select_from(KrediKartiOdeme)),
                    s.scalar(select(func.count()).select_from(KrediKartiEkstreOdeme)),
                    s.scalar(select(func.count()).select_from(KrediKartiEkstreOdemeTaksit)))
        self.duzelt()
        with get_session() as s:
            sonra = (s.scalar(select(func.count()).select_from(KrediKartiOdeme)),
                     s.scalar(select(func.count()).select_from(KrediKartiEkstreOdeme)),
                     s.scalar(select(func.count()).select_from(KrediKartiEkstreOdemeTaksit)))
            g = {x.anahtar.split(":")[0]: (x.eski_deger, x.yeni_deger) for x in s.scalars(
                select(KartBakiyeOnarimGunlugu).where(KartBakiyeOnarimGunlugu.onarim_kodu == "TEST_QNB_MAHSUP"))}
        self.assertEqual(once, sonra)
        self.assertEqual(g["PAY"], ("iptal=False", "iptal=True"))
        self.assertEqual(g["TAKSIT"], ("durum=ODENDI", "durum=KARTA_ISLENDI"))
        self.assertEqual(g["ODEME"], ("fazla_odeme=800.00", "fazla_odeme=900.00"))
        self.assertIn("EKSTRE", g)

    def test_ikinci_calistirma_degisiklik_uretmez(self):
        self.duzelt()
        n = self.gunluk_sayisi()
        r2 = self.duzelt()
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["yapilan"], ["zaten_duzeltilmis_idempotent"])
        self.assertEqual(self.gunluk_sayisi(), n)
        self.assertEqual(self.donem(KESIM_YENI), (D("100.00"), D("0.00"), D("100.00")))

    def test_taksitte_baska_gecerli_pay_varsa_dokunmaz(self):
        with get_session() as s:
            od2 = KrediKartiEkstreOdeme(ekstre_id=s.get(KrediKartiEkstreOdeme, self.od_id).ekstre_id,
                                        belge_no="KKE-T-0011", tarih=date(2026, 12, 1), tutar=D("100"),
                                        hesap_turu="MEVDUAT", kaynak="EKSTRE")
            s.add(od2)
            s.flush()
            s.add(KrediKartiEkstreOdemeTaksit(ekstre_odeme_id=od2.id, taksit_id=self.t_yeni_id,
                                              tutar=D("100"), iptal=False))
        r = self.duzelt()
        self.assertFalse(r["ok"])
        with get_session() as s:
            self.assertFalse(s.get(KrediKartiEkstreOdemeTaksit, self.pay_yeni_id).iptal)

    def test_tutar_uyusmazsa_dokunmaz(self):
        with get_session() as s:
            h = duzelt.hedef_bul(s, odeme_belge="KKE-T-0010", taksit_belge="EVB-T-3", taksit_no=3)
            od, kart, taksit, bag = h
            r = duzelt.pay_iptal_et(s, od=od, kart=kart, taksit=taksit, bag=bag, kesim=KESIM_YENI,
                                    beklenen_pay=D("12892.80"), asof=ASOF, onarim_kodu="TEST_QNB_MAHSUP")
        self.assertFalse(r["ok"])
        self.assertEqual(self.donem(KESIM_YENI), (D("100.00"), D("100.00"), D("0.00")))


if __name__ == "__main__":
    unittest.main()
