"""Kasadan Bankaya / virman / ekstre / kredi ödeme — MEVDUAT_KMH hesap seçimi."""

from __future__ import annotations

import importlib
import pkgutil
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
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


class BankaHesapSecimMevduatKmhTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "hesap_secim.db"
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
            firma = Firma(firma_kodu="HS", unvan="HS Test", aktif=True)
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
            enpara = BankaKarti(banka_adi="Enpara Mehmet Can", aktif=True)
            sirket = BankaKarti(banka_adi="Enpara Şirket", aktif=True)
            s.add_all([enpara, sirket])
            s.flush()
            self.enpara_id = enpara.id
            self.sirket_id = sirket.id

            mev = FinansHesabi(
                hesap_adi="Enpara Mevduat/KMH",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=enpara.id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("0"),
            )
            kk = FinansHesabi(
                hesap_adi="Enpara KK",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=enpara.id,
                aktif=True,
                para_birimi="TRY",
            )
            pos = FinansHesabi(
                hesap_adi="Enpara POS",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=enpara.id,
                aktif=True,
                para_birimi="TRY",
            )
            pasif = FinansHesabi(
                hesap_adi="Eski Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT",
                banka_karti_id=enpara.id,
                aktif=False,
                para_birimi="TRY",
            )
            doviz = FinansHesabi(
                hesap_adi="Enpara USD",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=enpara.id,
                aktif=True,
                para_birimi="USD",
            )
            sirket_mev = FinansHesabi(
                hesap_adi="Şirket Mevduat/KMH",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=sirket.id,
                aktif=True,
                para_birimi="TRY",
            )
            kasa = FinansHesabi(
                hesap_adi="Ana Kasa",
                hesap_turu="KASA",
                alt_hesap_turu=None,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("1000"),
            )
            s.add_all([mev, kk, pos, pasif, doviz, sirket_mev, kasa])
            s.commit()
            self.mev_id = mev.id
            self.kk_id = kk.id
            self.pos_id = pos.id
            self.pasif_id = pasif.id
            self.doviz_id = doviz.id
            self.sirket_mev_id = sirket_mev.id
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
            firma_kodu="HS",
            firma_unvan="HS Test",
            firma_uid="hs",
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

    def test_kby_enpara_mevduat_kmh_listelenir(self):
        liste = list(FinansService.banka_yatirim_hesaplari(banka_karti_id=self.enpara_id))
        idler = {int(h.id) for h in liste}
        self.assertIn(self.mev_id, idler, "MEVDUAT_KMH KBY listesinde olmalı")
        self.assertIn(self.kk_id, idler, "Kredi kartı KBY hedefi olabilir")
        self.assertIn(self.doviz_id, idler)
        self.assertNotIn(self.pos_id, idler, "POS KBY hedefi olmamalı")
        self.assertNotIn(self.pasif_id, idler, "Pasif hesap yeni seçimde yok")
        self.assertNotIn(self.sirket_mev_id, idler, "Diğer banka karışmamalı")
        self.assertTrue(any(mevduat_kmh_turu_mu(h.alt_hesap_turu) for h in liste))

    def test_kby_sifir_bakiye_gizlenmez(self):
        liste = list(FinansService.banka_yatirim_hesaplari(banka_karti_id=self.enpara_id))
        mev = next(h for h in liste if int(h.id) == self.mev_id)
        self.assertEqual(FinansService.bakiye(mev), Decimal("0"))

    def test_virman_yalniz_mevduat_kmh(self):
        liste = list(FinansService.banka_virman_hesaplari(banka_karti_id=self.enpara_id))
        idler = {int(h.id) for h in liste}
        self.assertIn(self.mev_id, idler)
        self.assertIn(self.doviz_id, idler)
        self.assertNotIn(self.kk_id, idler)
        self.assertNotIn(self.pos_id, idler)
        for h in liste:
            self.assertTrue(mevduat_kmh_turu_mu(h.alt_hesap_turu))

    def test_gider_fisi_ve_haftalik_havale(self):
        liste = list(FinansService.gider_fisi_odeme_hesaplari())
        idler = {int(h.id) for h in liste}
        self.assertIn(self.mev_id, idler)
        self.assertIn(self.kasa_id, idler)
        self.assertNotIn(self.kk_id, idler)
        self.assertNotIn(self.pos_id, idler)

    def test_pos_aktarim_hedefleri(self):
        hedefler = FinansService.pos_aktarim_hedefleri(self.enpara_id)
        idler = {int(h["id"]) for h in hedefler}
        self.assertIn(self.mev_id, idler)
        self.assertNotIn(self.kk_id, idler)
        self.assertNotIn(self.pos_id, idler)

    def test_bos_banka_aciklama(self):
        bos = BankaKarti(banka_adi="Boş Banka", aktif=True)
        from database.database import get_session

        with get_session() as s:
            s.add(bos)
            s.flush()
            bid = bos.id
            s.commit()
        liste = list(FinansService.banka_yatirim_hesaplari(banka_karti_id=bid))
        self.assertEqual(liste, [])


if __name__ == "__main__":
    unittest.main()
