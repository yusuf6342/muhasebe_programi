"""Fatura_no ile peşin/POS CariIslem — defter SH borç+sessiz alacak, CI maskelenir."""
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

from database.database import Base, _aktif_engine_bagla, company_db, get_session
from database.cari_bakiye_service import net_bakiye
from database.cari_service import CariService
from database.models.cari import Cari, CariIslem, SatisHareketi
from database.models.donem import Donem
from database.models.firma import Firma
from database.models.satis_faturasi import SatisFaturasi
from database.models.sube import Sube
from database.session_manager import oturum


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class FaturaIciPosCiMaskTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "fatura_ci_mask.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        import database.models as modeller

        for bilgi in pkgutil.iter_modules(modeller.__path__):
            importlib.import_module(f"database.models.{bilgi.name}")
        Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="FCI", unvan="Fatura CI Mask", aktif=True)
            s.add(firma)
            s.flush()
            s.add(Sube(firma_id=firma.id, sube_kodu="MERKEZ", sube_adi="Merkez", merkez=True, aktif=True))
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
            musteri = Cari(cari_kodu="M999", unvan="Test", cari_turu="Müşteri")
            s.add(musteri)
            s.flush()
            self.cari_id = int(musteri.id)
            s.add(
                SatisFaturasi(
                    fatura_no="RAY-TEST-99",
                    fatura_tarihi=date(2026, 11, 18),
                    vade_gunu=0,
                    vade_tarihi=date(2026, 11, 18),
                    cari_id=self.cari_id,
                    durum="AÇIK",
                    depo="Merkez",
                    tahsilat_tutari=Decimal("1000.00"),
                    tahsilat_sekli="KREDİ KARTIYLA TAHSİLAT",
                    onaylandi=True,
                    tl_genel_toplam=Decimal("1000.00"),
                )
            )
            s.add(
                SatisHareketi(
                    cari_id=self.cari_id,
                    satis_tarihi=date(2026, 11, 18),
                    belge_no="RAY-TEST-99",
                    satis_tutari=Decimal("1000.00"),
                    kalan_acik_tutar=Decimal("0.00"),
                )
            )
            # Hatalı: fatura_no ile CI (POS güncelleme yan etkisi)
            s.add(
                CariIslem(
                    cari_id=self.cari_id,
                    tarih=date(2026, 11, 18),
                    islem_turu="Tahsilat",
                    belge_no="RAY-TEST-99",
                    aciklama="KREDİ KARTIYLA TAHSİLAT",
                    borc=Decimal("0"),
                    alacak=Decimal("1000.00"),
                )
            )
            s.commit()

        self._eng = eng
        _aktif_engine_bagla(eng)
        company_db.SessionLocal = Session
        oturum.set_company(company_id=1, firma_kodu="FCI", firma_unvan="Fatura CI Mask", firma_uid="x", db_path=str(self.db_path))

    def tearDown(self):
        try:
            self._eng.dispose()
        except Exception:
            pass
        self._tmpdir.cleanup()

    def test_net_bakiye_pesin_sifir(self):
        nb = net_bakiye(self.cari_id)
        self.assertEqual(nb["bakiye"], Decimal("0.00"))
        self.assertEqual(nb["toplam_borc"], Decimal("1000.00"))
        self.assertEqual(nb["toplam_alacak"], Decimal("1000.00"))

    def test_defter_satis_borc_alacak(self):
        det = CariService.detay(self.cari_id)
        ray = [h for h in det["hareketler"] if h.get("belge_no") == "RAY-TEST-99"]
        self.assertEqual(len(ray), 1)
        self.assertEqual(ray[0]["borc"], Decimal("1000.00"))
        self.assertEqual(ray[0]["alacak"], Decimal("1000.00"))
        self.assertEqual(ray[0].get("tur"), "Satış")


if __name__ == "__main__":
    unittest.main()
