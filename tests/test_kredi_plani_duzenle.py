"""Kredi planı düzenleme — ekle/düzelt/vazgeç/mükerrer/ödenmiş koruma (izole DB)."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database.database import Base
from database.models.finans import (
    BankaKarti,
    BankaKrediIslemGunlugu,
    BankaKrediOdeme,
    BankaKrediPlanVersiyon,
    BankaKredisi,
    BankaKrediTaksit,
    FinansHareketi,
    FinansHesabi,
)
import database.banka_kredi_service as bks
from database.banka_kredi_service import BankaKrediService

_TABLOLAR = (
    BankaKarti.__table__,
    FinansHesabi.__table__,
    FinansHareketi.__table__,
    BankaKredisi.__table__,
    BankaKrediTaksit.__table__,
    BankaKrediOdeme.__table__,
    BankaKrediPlanVersiyon.__table__,
    BankaKrediIslemGunlugu.__table__,
)


class KrediPlaniDuzenleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "plan.db"
        self.engine = create_engine(f"sqlite:///{self.db_path}", future=True)
        Base.metadata.create_all(self.engine, tables=list(_TABLOLAR))
        self.Session = sessionmaker(bind=self.engine, future=True, expire_on_commit=False)

        class _Ctx:
            def __init__(self, sess):
                self.sess = sess

            def __enter__(self):
                return self.sess

            def __exit__(self, exc_type, exc, tb):
                if exc_type:
                    self.sess.rollback()
                else:
                    self.sess.commit()
                self.sess.close()
                return False

        self._orig_gs = bks.get_session
        bks.get_session = lambda: _Ctx(self.Session())
        BankaKrediService._izin = staticmethod(lambda *a, **k: None)
        BankaKrediService.schema_hazirla = staticmethod(lambda: None)

        with self.Session() as s:
            kart = BankaKarti(banka_adi="Akbank", sube="M", aktif=True)
            s.add(kart)
            s.flush()
            kred = FinansHesabi(
                hesap_adi="Krediler",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDILER",
                banka_karti_id=kart.id,
                acilis_bakiyesi=Decimal("0"),
                aktif=True,
            )
            s.add(kred)
            s.flush()
            kredi = BankaKredisi(
                belge_no="EVB-KR-TEST",
                banka_karti_id=kart.id,
                bagli_hesap_id=kred.id,
                kredi_adi="Test 2 Nolu",
                kredi_turu="ISLETME",
                ana_para=Decimal("20000.00"),
                toplam_faiz=Decimal("2000.00"),
                toplam_masraf=Decimal("0"),
                taksit_sayisi=2,
                kullandirim_tarihi=date(2026, 10, 1),
                ilk_taksit_tarihi=date(2026, 12, 11),
                odeme_hesap_turu="MEVDUAT",
                durum="KULLANDIRILDI",
                aktif=True,
            )
            s.add(kredi)
            s.flush()
            # Banka nolu plan: 13–14 (Kasım/12 eksik) — ana=20000
            t13 = BankaKrediTaksit(
                kredi_id=kredi.id,
                taksit_no=13,
                vade_tarihi=date(2026, 12, 11),
                anapara=Decimal("10000.00"),
                faiz=Decimal("1000.00"),
                masraf=Decimal("0"),
                durum="BEKLIYOR",
            )
            t14 = BankaKrediTaksit(
                kredi_id=kredi.id,
                taksit_no=14,
                vade_tarihi=date(2027, 1, 11),
                anapara=Decimal("10000.00"),
                faiz=Decimal("1000.00"),
                masraf=Decimal("0"),
                durum="BEKLIYOR",
            )
            s.add_all([t13, t14])
            s.commit()
            self.kredi_id = int(kredi.id)
            self.t13_id = int(t13.id)

    def tearDown(self):
        bks.get_session = self._orig_gs
        self.engine.dispose()
        self.tmp.cleanup()

    def _plan(self, ekstra=None, ana13="10000", ana14="10000"):
        plan = [
            {
                "taksit_no": 13,
                "vade_tarihi": date(2026, 12, 11),
                "anapara": Decimal(ana13),
                "faiz": Decimal("1000"),
                "masraf": 0,
            },
            {
                "taksit_no": 14,
                "vade_tarihi": date(2027, 1, 11),
                "anapara": Decimal(ana14),
                "faiz": Decimal("1000"),
                "masraf": 0,
            },
        ]
        if ekstra:
            plan.append(ekstra)
        return plan

    def test_onizle_eksik_taksit_ekleme(self):
        plan = self._plan(
            ekstra={
                "taksit_no": 12,
                "vade_tarihi": date(2026, 11, 11),
                "anapara": Decimal("0"),  # ödenmiş tarihsel; anapara 0 → ana tutarlı
                "faiz": Decimal("0"),
                "masraf": 0,
            }
        )
        oz = BankaKrediService.plan_duzenleme_onizle(self.kredi_id, plan)
        self.assertEqual(len(oz["eklenen"]), 1)
        self.assertEqual(oz["eklenen"][0]["taksit_no"], 12)
        self.assertTrue(oz["kaydedilebilir"])
        # 24→25 kör şişirme yok: max(no)=14
        self.assertEqual(oz["taksit_sayisi_hedef"], 14)

    def test_tarih_duzeltme_onizle(self):
        plan = self._plan()
        plan[0]["vade_tarihi"] = date(2026, 12, 12)
        oz = BankaKrediService.plan_duzenleme_onizle(self.kredi_id, plan)
        self.assertEqual(len(oz["degisen"]), 1)
        self.assertIn("vade_tarihi", oz["degisen"][0]["farklar"])

    def test_mukerrer_no_engel(self):
        plan = self._plan(
            ekstra={
                "taksit_no": 13,
                "vade_tarihi": date(2026, 11, 11),
                "anapara": 0,
                "faiz": 0,
            }
        )
        with self.assertRaises(ValueError):
            BankaKrediService.plan_duzenleme_onizle(self.kredi_id, plan)

    def test_odenmis_silinemez_ve_korunur(self):
        with self.Session() as s:
            t = s.get(BankaKrediTaksit, self.t13_id)
            t.durum = "ODENDI"
            t.odenen_tutar = Decimal("11000")
            t.odeme_belge_no = "KRK-TEST-OD"
            s.commit()
        # Ödenmişi plandan çıkar
        plan = [
            {
                "taksit_no": 14,
                "vade_tarihi": date(2027, 1, 11),
                "anapara": Decimal("20000"),
                "faiz": Decimal("1000"),
            }
        ]
        oz = BankaKrediService.plan_duzenleme_onizle(self.kredi_id, plan)
        self.assertFalse(oz["kaydedilebilir"])
        self.assertTrue(any("çıkarılamaz" in u for u in oz["uyarilar"]))
        with self.assertRaises(ValueError):
            BankaKrediService.odeme_plani_kaydet(self.kredi_id, plan)

    def test_kaydet_ekle_ve_taksit_sayisi_max_no(self):
        # Anapara hizalı kalsın: 12. satır anapara 0
        plan = self._plan(
            ekstra={
                "taksit_no": 12,
                "vade_tarihi": date(2026, 11, 11),
                "anapara": Decimal("0"),
                "faiz": Decimal("0"),
            }
        )
        sonuc = BankaKrediService.odeme_plani_kaydet(
            self.kredi_id, plan, aciklama="test ekle 12"
        )
        self.assertEqual(sonuc["taksit_sayisi"], 14)  # max(no), 3 satır değil
        with self.Session() as s:
            nolar = sorted(
                s.scalars(
                    select(BankaKrediTaksit.taksit_no).where(
                        BankaKrediTaksit.kredi_id == self.kredi_id
                    )
                ).all()
            )
            self.assertEqual(nolar, [12, 13, 14])
            k = s.get(BankaKredisi, self.kredi_id)
            self.assertEqual(int(k.taksit_sayisi), 14)

    def test_vazgec_kayit_yok(self):
        """Önizleme yazmaz; vazgeç = odeme_plani_kaydet çağrılmaz."""
        plan = self._plan()
        plan[0]["faiz"] = Decimal("1500")
        oz = BankaKrediService.plan_duzenleme_onizle(self.kredi_id, plan)
        self.assertEqual(len(oz["degisen"]), 1)
        with self.Session() as s:
            t = s.get(BankaKrediTaksit, self.t13_id)
            self.assertEqual(Decimal(str(t.faiz)), Decimal("1000.00"))


if __name__ == "__main__":
    unittest.main()
