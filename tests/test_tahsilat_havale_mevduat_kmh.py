"""GELEN HAVALE banka listesi — MEVDUAT_KMH birleşmesi sonrası boş kalmamalı."""

from __future__ import annotations

import importlib
import pkgutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.database import (
    Base,
    _aktif_engine_bagla,
    company_db,
    finans_hesap_schemasini_guncelle,
)
from database.finans_service import FinansService
from database.models.donem import Donem
from database.models.finans import BankaKarti, FinansHesabi, mevduat_kmh_turu_mu
from database.models.firma import Firma
from database.models.sube import Sube
from database.session_manager import oturum


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class TahsilatHavaleMevduatKmhTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "tahsilat.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        import database.models as modeller

        for bilgi in pkgutil.iter_modules(modeller.__path__):
            importlib.import_module(f"database.models.{bilgi.name}")
        Base.metadata.create_all(eng)
        finans_hesap_schemasini_guncelle(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="TH", unvan="TH Test", aktif=True)
            s.add(firma)
            s.flush()
            s.add(
                Sube(
                    firma_id=firma.id,
                    sube_kodu="MERKEZ",
                    sube_adi="Merkez",
                    merkez=True,
                    aktif=True,
                )
            )
            s.add(
                Donem(
                    firma_id=firma.id,
                    donem_adi="2026",
                    baslangic_tarihi=date(2000, 1, 1),
                    bitis_tarihi=date(2099, 12, 31),
                    aktif=True,
                    kapali=False,
                    varsayilan=True,
                )
            )
            kart = BankaKarti(banka_adi="Test Banka", aktif=True)
            s.add(kart)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="Test Mevduat/KMH",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            pos = FinansHesabi(
                hesap_adi="Test POS",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            kasa = FinansHesabi(
                hesap_adi="Ana Kasa",
                hesap_turu="KASA",
                alt_hesap_turu=None,
                aktif=True,
                para_birimi="TRY",
            )
            s.add_all([mev, pos, kasa])
            s.commit()
            self.mev_id = mev.id
            self.pos_id = pos.id
            self.kasa_id = kasa.id

        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 1
        company_db._db_path = self.db_path
        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="t",
            ad_soyad="t",
            role_kod="YONETICI",
            role_ad="Y",
            permissions={"finans_duzenleme", "finans_goruntuleme", "goruntuleme", "kaydet"},
            sifre_degistirmeli=False,
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="TH",
            firma_unvan="TH Test",
            firma_uid="th",
            db_path=str(self.db_path),
        )
        from database.database import get_session

        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)

    def tearDown(self):
        try:
            company_db.close()
        except Exception:
            pass
        oturum.clear()
        try:
            self._tmpdir.cleanup()
        except Exception:
            pass

    def test_gelen_havale_mevduat_kmh_listelenir(self):
        liste = list(FinansService.tahsilat_hesaplari("GELEN HAVALE"))
        self.assertTrue(liste, "GELEN HAVALE banka listesi boş olmamalı")
        idler = {int(h.id) for h in liste}
        self.assertIn(self.mev_id, idler)
        self.assertNotIn(self.pos_id, idler)
        self.assertNotIn(self.kasa_id, idler)
        for h in liste:
            self.assertTrue(mevduat_kmh_turu_mu(h.alt_hesap_turu))

    def test_alinan_havale_ve_gonderilen(self):
        self.assertTrue(FinansService.tahsilat_hesaplari("ALINAN HAVALE"))
        giden = list(FinansService.odeme_hesaplari("GÖNDERİLEN HAVALE"))
        self.assertTrue(giden)
        self.assertIn(self.mev_id, {int(h.id) for h in giden})

    def test_nakit_ve_pos_karismaz(self):
        nakit = list(FinansService.tahsilat_hesaplari("NAKİT / KASA"))
        self.assertEqual({int(h.id) for h in nakit}, {self.kasa_id})
        pos = list(FinansService.tahsilat_hesaplari("KREDİ KARTIYLA TAHSİLAT"))
        self.assertEqual({int(h.id) for h in pos}, {self.pos_id})


if __name__ == "__main__":
    unittest.main()
