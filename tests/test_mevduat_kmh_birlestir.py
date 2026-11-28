"""Mevduat/KMH birleştirme: işaretli bakiye, idempotency, varlık çift sayım yok."""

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
    get_session,
)
from database.finans_service import FinansService
from database.mevduat_kmh_birlestir_service import mevduat_kmh_birlestir_uygula
from database.models.donem import Donem
from database.models.finans import FinansHesabi
from database.models.firma import Firma
from database.models.sube import Sube
from database.session_manager import oturum


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class MevduatKmhBirlestirTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "mk.db"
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
        self.eng = eng
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="MK", unvan="MK Test", aktif=True)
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
            s.commit()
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
            firma_kodu="MK",
            firma_unvan="MK Test",
            firma_uid="mk",
            db_path=str(self.db_path),
        )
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

    def test_isaretli_bakiye_ve_limit_ozeti(self):
        kart = FinansService.banka_karti_kaydet(
            {"banka_adi": "TestBanka", "kmh_limiti": Decimal("100000")}
        )
        kid = int(kart.id)
        with get_session() as s:
            hedef = next(h for h in kart.alt_hesaplar if (h.alt_hesap_turu or "") == "MEVDUAT_KMH")
            hedef = s.get(FinansHesabi, int(hedef.id))
            hedef.alt_hesap_turu = "MEVDUAT"
            hedef.acilis_bakiyesi = Decimal("10000.00")
            s.add(
                FinansHesabi(
                    hesap_adi="TestBanka — KMH Eski",
                    hesap_turu="BANKA",
                    acilis_bakiyesi=Decimal("-25000.00"),
                    para_birimi="TRY",
                    banka_adi="TestBanka",
                    banka_karti_id=kid,
                    alt_hesap_turu="KMH",
                    aktif=True,
                )
            )
            s.flush()
        rapor = mevduat_kmh_birlestir_uygula(dry_run=False)
        self.assertTrue(rapor["birlesen"])
        kart2 = FinansService.banka_karti_getir(kid)
        aktif = [
            h
            for h in kart2.alt_hesaplar
            if h.aktif and (h.alt_hesap_turu or "") == "MEVDUAT_KMH"
        ]
        self.assertEqual(len(aktif), 1)
        bak = FinansService.isletme_bakiyesi(aktif[0])
        self.assertEqual(bak, Decimal("-15000.00"))
        ozet = FinansService.banka_varlik_borc_ozeti(kart2)
        self.assertEqual(ozet["bakiyeler"]["MEVDUAT_KMH"], Decimal("-15000.00"))
        self.assertEqual(ozet["borc_buyukluk"], Decimal("15000.00"))
        # Alias (MEVDUAT=MEVDUAT_KMH) varlıkta iki kez sayılmamalı
        self.assertEqual(ozet["varlik"], Decimal("0.00"))
        rapor2 = mevduat_kmh_birlestir_uygula(dry_run=False)
        self.assertEqual(rapor2["birlesen"], [])
        bak2 = FinansService.isletme_bakiyesi(FinansService.hesap_getir(aktif[0].id))
        self.assertEqual(bak2, Decimal("-15000.00"))

    def test_enpara_ayri_kartlar_ayri_kalir(self):
        k1 = FinansService.banka_karti_kaydet({"banka_adi": "Enpara Mehmet Can"})
        k2 = FinansService.banka_karti_kaydet({"banka_adi": "Enpara Şirketim"})
        mevduat_kmh_birlestir_uygula(dry_run=False)
        a1 = FinansService.banka_alt_hesap(FinansService.banka_karti_getir(k1.id), "MEVDUAT_KMH")
        a2 = FinansService.banka_alt_hesap(FinansService.banka_karti_getir(k2.id), "MEVDUAT_KMH")
        self.assertIsNotNone(a1)
        self.assertIsNotNone(a2)
        self.assertNotEqual(int(a1.id), int(a2.id))


if __name__ == "__main__":
    unittest.main()
