"""Cari evrak kaynağı: hizmet faturası ve aktarılmış cari hareket kimliği."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from database.database import Base, _aktif_engine_bagla, company_db
from database.evrak_kimlik import (
    EvrakKimlikHatasi,
    cari_islem_kaynak_id,
    hizmet_fatura_kaynak_id,
)
from database.models.cari import Cari, CariIslem
from database.models.donem import Donem
from database.models.firma import Firma
from database.models.hizmet_faturasi import HizmetFaturasi
from database.session_manager import oturum

GUN = date(2026, 11, 6)


def _pragma(dbapi_connection, _connection_record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class CariEvrakKaynakAcTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "evrak.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        import database.models.cari  # noqa: F401
        import database.models.donem  # noqa: F401
        import database.models.firma  # noqa: F401
        import database.models.hizmet  # noqa: F401
        import database.models.hizmet_faturasi  # noqa: F401

        Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="TST", unvan="Test", aktif=True)
            s.add(firma)
            s.flush()
            s.add(
                Donem(
                    firma_id=firma.id,
                    donem_adi="2026",
                    baslangic_tarihi=date(2026, 1, 1),
                    bitis_tarihi=date(2026, 12, 31),
                    aktif=True,
                    kapali=False,
                    varsayilan=True,
                )
            )
            musteri = Cari(cari_kodu="M100", unvan="Musteri", cari_turu="Müşteri", aktif=True)
            diger = Cari(cari_kodu="M200", unvan="Diger", cari_turu="Müşteri", aktif=True)
            tedarikci = Cari(cari_kodu="T100", unvan="Tedarik", cari_turu="Tedarikçi", aktif=True)
            s.add_all([musteri, diger, tedarikci])
            s.flush()
            s.add(
                HizmetFaturasi(
                    fatura_no="EVB-GG-2634",
                    fatura_turu="GIDER",
                    fatura_tarihi=GUN,
                    vade_tarihi=GUN,
                    cari_id=tedarikci.id,
                    tl_genel_toplam=Decimal("950.00"),
                )
            )
            ex = CariIslem(
                cari_id=musteri.id,
                tarih=GUN,
                islem_turu="33",
                belge_no="EVB-EX-12068",
                aciklama="Evo Detay",
                borc=Decimal("0"),
                alacak=Decimal("200.00"),
            )
            gider = CariIslem(
                cari_id=tedarikci.id,
                tarih=GUN,
                islem_turu="Gider",
                belge_no="EVB-GG-2634",
                aciklama="Gider",
                borc=Decimal("0"),
                alacak=Decimal("950.00"),
            )
            s.add_all([ex, gider])
            s.commit()
            self.musteri = int(musteri.id)
            self.diger = int(diger.id)
            self.tedarikci = int(tedarikci.id)
            self.ex_id = int(ex.id)
            self.gider_id = int(gider.id)
            self.hizmet_id = int(
                s.query(HizmetFaturasi).filter_by(fatura_no="EVB-GG-2634").one().id
            )
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 1
        company_db._db_path = self.db_path
        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="admin",
            ad_soyad="Admin",
            role_kod="YONETICI",
            role_ad="Yönetici",
            permissions=set(),
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="TST",
            firma_unvan="Test",
            firma_uid="tst",
            db_path=str(self.db_path),
        )

    def tearDown(self):
        eng = company_db._engine
        company_db._engine = None
        company_db._session_factory = None
        if eng is not None:
            eng.dispose()
        from database import database as db

        if db.engine is not None:
            db.engine.dispose()
        self._tmpdir.cleanup()

    def test_gider_satiri_hizmet_faturasini_bulur(self):
        bulunan = hizmet_fatura_kaynak_id("EVB-GG-2634", cari_id=self.tedarikci)
        self.assertEqual(bulunan, self.hizmet_id)
        with self.assertRaises(EvrakKimlikHatasi):
            hizmet_fatura_kaynak_id("EVB-GG-2634", cari_id=self.musteri)

    def test_aktarilmis_hareket_kimlikle_bulunur(self):
        bulunan = cari_islem_kaynak_id(
            "EVB-EX-12068",
            cari_id=self.musteri,
            kayit_id=self.ex_id,
            kaynak="cari_islem",
        )
        self.assertEqual(bulunan, self.ex_id)
        self.assertIsNone(
            cari_islem_kaynak_id(
                "EVB-EX-12068",
                cari_id=self.musteri,
                kayit_id=self.ex_id,
                kaynak="satis_hareketi",
            )
        )
        with self.assertRaises(EvrakKimlikHatasi):
            cari_islem_kaynak_id(
                "EVB-EX-99999",
                cari_id=self.musteri,
                kayit_id=self.ex_id,
                kaynak="cari_islem",
            )
        self.assertIsNone(
            cari_islem_kaynak_id("EVB-EX-12068", cari_id=self.diger)
        )
