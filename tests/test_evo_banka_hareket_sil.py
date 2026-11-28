"""EVB-BN banka hareketi önizleme / kalıcı silme / engel."""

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
from database.evo_banka_hareket_service import (
    evo_banka_hareket_hesap_duzelt,
    evo_banka_hareket_onizleme,
    evo_banka_hareket_sil,
)
from database.evo_belge_engel_service import evo_aktarim_engelli_mi, schema_hazirla
from database.models.donem import Donem
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi
from database.models.firma import Firma
from database.models.sube import Sube
from database.session_manager import oturum


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class EvoBankaHareketSilTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "evb_sil.db"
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
        schema_hazirla(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="ES", unvan="ES Test", aktif=True)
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
            h1 = FinansHesabi(
                hesap_adi="Test Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            h2 = FinansHesabi(
                hesap_adi="Test POS",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            s.add_all([h1, h2])
            s.flush()
            self.h1_id = h1.id
            self.h2_id = h2.id
            s.add(
                FinansHareketi(
                    hesap_id=self.h1_id,
                    tarih=date(2026, 10, 14),
                    hareket_turu="BANKA GİRİŞ",
                    belge_no="EVB-BN-20970",
                    tutar=Decimal("5000.00"),
                    aciklama="EVB banka 20970 test",
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=self.h2_id,
                    tarih=date(2026, 10, 19),
                    hareket_turu="BANKA GİRİŞ",
                    belge_no="EVB-BN-21176",
                    tutar=Decimal("2400.00"),
                    aciklama="EVB banka 21176 test",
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
            permissions={"finans_duzenleme", "finans_goruntuleme", "iptal", "goruntuleme", "kaydet"},
            sifre_degistirmeli=False,
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="ES",
            firma_unvan="ES Test",
            firma_uid="es",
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

    def test_onizleme_ve_sil_engel(self):
        oniz = evo_banka_hareket_onizleme(belge_no="EVB-BN-20970")
        self.assertTrue(oniz["bulundu"])
        self.assertEqual(oniz["hareket"]["belge_no"], "EVB-BN-20970")
        sil = evo_banka_hareket_sil(belge_no="EVB-BN-20970", neden="test mükerrer")
        self.assertIn("EVB-BN-20970", sil["silinen_belgeler"])
        with get_session() as s:
            kalan = s.scalar(
                select(FinansHareketi.id).where(FinansHareketi.belge_no == "EVB-BN-20970")
            )
            self.assertIsNone(kalan)
        self.assertTrue(evo_aktarim_engelli_mi("EVB-BN-20970"))

    def test_hesap_duzelt_cogaltmaz(self):
        once = evo_banka_hareket_hesap_duzelt(
            hareket_id=evo_banka_hareket_onizleme(belge_no="EVB-BN-21176")["hareket"]["id"],
            yeni_hesap_id=self.h1_id,
            gerekce="test",
        )
        self.assertTrue(once["degisti"])
        with get_session() as s:
            satirlar = list(
                s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == "EVB-BN-21176")).all()
            )
            self.assertEqual(len(satirlar), 1)
            self.assertEqual(int(satirlar[0].hesap_id), int(self.h1_id))


if __name__ == "__main__":
    unittest.main()
