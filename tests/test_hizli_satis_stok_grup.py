"""Hızlı Satış stok grubu ağacı ve tekil grup taşıma — izole sqlite."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from database.database import Base, _aktif_engine_bagla, company_db, get_session
from database.models.donem import Donem
from database.models.firma import Firma
from database.models.stok import StokKarti
from database.session_manager import oturum
from database.stok_grup_service import SEVIYE_ALT, SEVIYE_ANA, SEVIYE_TALI, StokGrupService
from database.stok_service import StokService


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class HizliSatisStokGrupTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "hs_grup.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        import database.models.donem  # noqa: F401
        import database.models.firma  # noqa: F401
        import database.models.kart_turu  # noqa: F401
        import database.models.stok  # noqa: F401

        Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="HSG", unvan="Hızlı Grup", aktif=True)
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
            s.commit()
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = sessionmaker(
            bind=eng, autoflush=False, autocommit=False, expire_on_commit=False
        )
        company_db._company_id = 77
        company_db._db_path = self.db_path
        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="admin",
            ad_soyad="Test",
            role_kod="YONETICI",
            role_ad="Yönetici",
            permissions=set(),
        )
        oturum.set_company(
            company_id=77,
            firma_kodu="HSG",
            firma_unvan="Hızlı Grup",
            firma_uid="hsg",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)
        self._audit = patch("database.stok_grup_service.audit_document", return_value=None)
        self._audit.start()
        self.kulp = StokGrupService.ekle(seviye=SEVIYE_ANA, kod="01", ad="KULP")
        self.dolap = StokGrupService.ekle(
            seviye=SEVIYE_TALI, kod="01", ad="DOLAP", parent_id=self.kulp["id"]
        )
        self.bos = StokGrupService.ekle(seviye=SEVIYE_ANA, kod="02", ad="BOS GRUP")
        self.ray = StokGrupService.ekle(seviye=SEVIYE_ANA, kod="03", ad="RAY")
        self.genel = StokGrupService.ekle(seviye=SEVIYE_ANA, kod="00", ad="GENEL", aktif=False)

    def tearDown(self):
        self._audit.stop()
        try:
            company_db.close()
        except Exception:
            pass
        try:
            if company_db._engine is not None:
                company_db._engine.dispose()
        except Exception:
            pass
        oturum.clear()
        try:
            self._tmpdir.cleanup()
        except Exception:
            pass

    def _stok(self, kod, *, ana=None, tali=None, alt=None, ad=None):
        with get_session() as s:
            st = StokKarti(
                stok_kodu=kod,
                stok_adi=ad or kod,
                birim="Adet",
                aktif=True,
                ana_grup_id=ana,
                tali_grup_id=tali,
                alt_grup_id=alt,
            )
            s.add(st)
            s.commit()
            return int(st.id)

    def test_secim_listesi_pasif_ve_bos_aktif(self):
        secim = {d["id"]: d for d in StokGrupService.secim_listesi()}
        self.assertIn(self.bos["id"], secim)
        self.assertIn(self.kulp["id"], secim)
        self.assertNotIn(self.genel["id"], secim)
        self.assertIn("KULP > DOLAP", {d["yol"] for d in secim.values()})

    def test_ad_degisince_arama_surumu_artar(self):
        once = StokService.liste_surumu()
        StokService._teklif_arama_onbellek["x"] = (0, {})
        StokService.liste_surumunu_artir()
        self.assertGreater(StokService.liste_surumu(), once)
        self.assertEqual(StokService._teklif_arama_onbellek, {})

    def test_bos_aktif_grup_agacta(self):
        dugum = {d["id"]: d for d in StokGrupService.hizli_agac_dugumleri()}
        self.assertIn(self.bos["id"], dugum)
        self.assertEqual(dugum[self.bos["id"]]["adet"], 0)
        self.assertTrue(dugum[self.bos["id"]]["secilebilir"])
        self.assertNotIn(self.genel["id"], dugum)

    def test_ust_grup_cocugu_bir_kez_sayar(self):
        self._stok("A1", ana=self.kulp["id"], tali=self.dolap["id"])
        self._stok("A2", ana=self.kulp["id"])
        dugum = {d["id"]: d for d in StokGrupService.hizli_agac_dugumleri()}
        self.assertEqual(dugum[self.dolap["id"]]["adet"], 1)
        self.assertEqual(dugum[self.kulp["id"]]["adet"], 2)

    def test_ayni_kod_ayri_grup(self):
        ikinci = StokGrupService.ekle(
            seviye=SEVIYE_TALI, kod="01", ad="DIGER 01", parent_id=self.ray["id"]
        )
        dugum = {d["id"]: d for d in StokGrupService.hizli_agac_dugumleri()}
        self.assertEqual(dugum[self.dolap["id"]]["kod"], dugum[ikinci["id"]]["kod"])
        self.assertNotEqual(dugum[self.dolap["id"]]["parent_id"], dugum[ikinci["id"]]["parent_id"])

    def test_tasima_eski_uyeligi_siler_tekrar_cogaltmaz(self):
        sid = self._stok("T1", ana=self.ray["id"])
        sonuc = StokGrupService.hedefe_tasi([sid], self.dolap["id"])
        self.assertEqual(sonuc["tasinan"], 1)
        tekrar = StokGrupService.hedefe_tasi([sid], self.dolap["id"])
        self.assertEqual(tekrar["zaten"], 1)
        self.assertEqual(tekrar["atanan"], 0)
        with get_session() as s:
            st = s.get(StokKarti, sid)
            self.assertEqual(st.tali_grup_id, self.dolap["id"])
            self.assertIsNone(st.alt_grup_id)
            self.assertEqual(st.ana_grup_id, self.kulp["id"])
            self.assertEqual(st.stok_adi, "T1")

    def test_pasif_hedef_yazmaz(self):
        sid = self._stok("P1")
        with self.assertRaises(ValueError):
            StokGrupService.hedefe_tasi([sid], self.genel["id"])
        with get_session() as s:
            self.assertIsNone(s.get(StokKarti, sid).ana_grup_id)

    def test_es_zamanli_degisiklik_hicbirini_yazmaz(self):
        a = self._stok("E1")
        b = self._stok("E2")
        with self.assertRaises(ValueError):
            StokGrupService.hedefe_tasi(
                [a, b],
                self.bos["id"],
                beklenen={a: (self.ray["id"], None, None), b: (None, None, None)},
            )
        with get_session() as s:
            self.assertIsNone(s.get(StokKarti, b).ana_grup_id)

    def test_gruplanacak_ve_tum_listesi(self):
        pasif = self._stok("G1", ana=self.genel["id"])
        bos = self._stok("G2")
        bagli = self._stok("G3", ana=self.kulp["id"], tali=self.dolap["id"])
        tum = StokService.hizli_satis_urunleri(StokService.TUM_URUNLER_KOD, limit=50)
        ids = {u["stok_id"] for u in tum["urunler"]}
        self.assertEqual(ids, {pasif, bos, bagli})
        grupsuz = StokService.hizli_satis_urunleri(StokService.GRUPLANACAKLAR_KOD, limit=50)
        gids = {u["stok_id"] for u in grupsuz["urunler"]}
        self.assertEqual(gids, {pasif, bos})
        dal = StokService.hizli_satis_urunleri(f"SG:{self.kulp['id']}", limit=50)
        self.assertEqual({u["stok_id"] for u in dal["urunler"]}, {bagli})

    def test_kart_turu_degismez(self):
        sid = self._stok("K1")
        with get_session() as s:
            st = s.get(StokKarti, sid)
            once = getattr(st, "kart_turu", None)
        StokGrupService.hedefe_tasi([sid], self.bos["id"])
        with get_session() as s:
            st = s.get(StokKarti, sid)
            self.assertEqual(getattr(st, "kart_turu", None), once)
            self.assertEqual(st.ana_grup_id, self.bos["id"])


if __name__ == "__main__":
    unittest.main()
