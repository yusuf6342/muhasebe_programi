"""GDF-2026-0048 ile GDF-2026-0048-FZ aynı evrak sayılmaz."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from database.evrak_kimlik import EvrakKimlikHatasi, kimlik_uyusmazligi
from database.kredi_gider_fisi_service import KrediGiderFisiService
from database.models.finans import GiderFisi


class GiderEvrakKimlikTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_engine(f"sqlite:///{Path(self.tmp.name) / 'kimlik.db'}", future=True)
        GiderFisi.__table__.create(self.engine)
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

        import database.kredi_gider_fisi_service as kgfs

        self._orig = kgfs.get_session
        kgfs.get_session = lambda: _Ctx(self.Session())
        with self.Session() as s:
            s.add(GiderFisi(
                belge_no="GDF-2026-0048", tarih=date(2026, 11, 28), gider_turu="HIZMET",
                tutar=Decimal("7560.45"), bagli_belge_no="KKO-2026-0026", durum="AÇIK",
            ))
            s.add(GiderFisi(
                belge_no="GDF-2026-0048-FZ", tarih=date(2026, 11, 11), gider_turu="KREDI_FAIZ",
                tutar=Decimal("11371.68"), durum="AÇIK",
            ))
            s.commit()

    def tearDown(self):
        import database.kredi_gider_fisi_service as kgfs

        kgfs.get_session = self._orig
        self.engine.dispose()
        self.tmp.cleanup()

    def _adet(self) -> int:
        with self.Session() as s:
            return int(s.scalar(select(func.count(GiderFisi.id))))

    def test_birebir_kart_gideri_faiz_fisini_acmaz(self):
        once = self._adet()
        self.assertIsNone(KrediGiderFisiService.ozet(gider_belge_no="GDF-2026-0048"))
        faiz = KrediGiderFisiService.ozet(gider_belge_no="GDF-2026-0048-FZ")
        self.assertIsNotNone(faiz)
        nolar = {s["belge_no"] for s in faiz["satirlar"]}
        self.assertEqual(nolar, {"GDF-2026-0048-FZ"})
        self.assertEqual(faiz["satirlar"][0]["tutar"], Decimal("11371.68"))
        self.assertEqual(self._adet(), once)

    def test_govde_yoksa_yalniz_finansman_eki(self):
        with self.Session() as s:
            fis = s.scalar(select(GiderFisi).where(GiderFisi.belge_no == "GDF-2026-0048"))
            s.delete(fis)
            s.commit()
        ozet = KrediGiderFisiService.ozet(gider_belge_no="GDF-2026-0048")
        self.assertEqual({s["belge_no"] for s in ozet["satirlar"]}, {"GDF-2026-0048-FZ"})

    def test_kimlik_uyusmazligi_baska_evrak_acmaz(self):
        with self.assertRaises(EvrakKimlikHatasi):
            kimlik_uyusmazligi(
                "GDF-2026-0048", "GDF-2026-0048-FZ", kaynak="gider fişi", kayit_id=9
            )

    def test_siralama_ve_filtre_kayit_kimligini_korur(self):
        satirlar = [
            {"hareket_id": 11, "belge_no": "GDF-2026-0048-FZ", "tarih": date(2026, 11, 11), "tur": "Gider"},
            {"hareket_id": 42, "belge_no": "GDF-2026-0048", "tarih": date(2026, 11, 28), "tur": "Gider"},
            {"hareket_id": 7, "belge_no": "KKO-2026-0026", "tarih": date(2026, 11, 28), "tur": "Ödeme"},
        ]
        sirali = sorted(satirlar, key=lambda h: (h["tarih"], h["belge_no"]))
        filtre = [h for h in sirali if "GDF" in h["belge_no"]]
        self.assertEqual(filtre[0]["belge_no"], "GDF-2026-0048-FZ")
        secili = next(h for h in filtre if h["hareket_id"] == 42)
        self.assertEqual(secili["belge_no"], "GDF-2026-0048")
