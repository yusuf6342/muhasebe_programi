"""Borç/alacak dekontu açma, düzenleme ve kalıcı silme — izole SQLite."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from database.access import AccessError
from database.cari_bakiye_service import net_bakiye
from database.cari_dekont_service import (
    DEKONT_ALACAK,
    DEKONT_BORC,
    CariDekontService,
    dekont_mi,
)
from database.cari_service import CariService
from database.database import Base, _aktif_engine_bagla, company_db, get_session
from database.models.cari import Cari, CariIslem, SatisHareketi
from database.models.deleted_record import DeletedRecordLog
from database.models.donem import Donem
from database.models.finans import FinansBelgeNoRezerv
from database.models.firma import Firma
from database.session_manager import oturum

GUN = date(2026, 11, 6)


def _pragma(dbapi_connection, _connection_record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class DekontAcDuzenleSilTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "dekont.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        import database.models.alis_faturasi  # noqa: F401
        import database.models.alis_iade_faturasi  # noqa: F401
        import database.models.cari  # noqa: F401
        import database.models.deleted_record  # noqa: F401
        import database.models.donem  # noqa: F401
        import database.models.finans  # noqa: F401
        import database.models.firma  # noqa: F401
        import database.models.hizmet  # noqa: F401
        import database.models.hizmet_faturasi  # noqa: F401
        import database.models.kart_turu  # noqa: F401
        import database.models.satis_faturasi  # noqa: F401
        import database.models.stok  # noqa: F401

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
            from database.models.hizmet import HizmetKarti
            g1 = HizmetKarti(hizmet_kodu="G1", hizmet_adi="Gelir", hizmet_turu="GELIR")
            g2 = HizmetKarti(hizmet_kodu="D1", hizmet_adi="Gider", hizmet_turu="GIDER", gider_sinifi="ISLETME")
            s.add_all([g1, g2])
            s.commit()
            self.gelir, self.gider = int(g1.id), int(g2.id)
            self.musteri = int(musteri.id)
            self.diger = int(diger.id)
            self.tedarikci = int(tedarikci.id)
            d = s.scalar(select(Donem).limit(1))
            self.donem_id = int(d.id)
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
        oturum.set_period(self.donem_id, "2026")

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

    def _kaydet(self, cari_id, **kw):
        kw.setdefault("hizmet_id", self.gelir if kw["dekont_tur"] == DEKONT_BORC else self.gider)
        return CariDekontService.dekont_kaydet(cari_id, **kw)

    def _guncelle(self, islem_id, **kw):
        kw.setdefault("hizmet_id", CariDekontService.dekont_getir(islem_id)["hizmet_id"])
        return CariDekontService.dekont_guncelle(islem_id, **kw)

    def _net(self, cari_id: int) -> Decimal:
        sonuc = net_bakiye(int(cari_id))
        return Decimal(str(sonuc.get("bakiye") if isinstance(sonuc, dict) else sonuc or 0))

    def _islem_say(self, cari_id: int) -> int:
        with get_session() as s:
            return int(
                s.scalar(select(func.count(CariIslem.id)).where(CariIslem.cari_id == cari_id)) or 0
            )

    def test_onek_tek_basina_dekont_sayilmaz(self):
        self.assertFalse(dekont_mi("Satış", "CBD-2026-0001"))
        self.assertTrue(dekont_mi("Borç Dekontu", "CBD-2026-0001"))
        self.assertTrue(dekont_mi("Alacak Dekontu / Gelir", "CAD-2026-0001"))

    def test_borc_dekont_ac_duzenle_vazgec_ve_sil(self):
        kayit = self._kaydet(
            self.musteri,
            dekont_tur=DEKONT_BORC,
            tutar=Decimal("344.53"),
            tarih=GUN,
            aciklama="Borç Dekontu",
            istek_anahtari="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        )
        islem_id = int(kayit["id"])
        acilan = CariDekontService.dekont_getir(islem_id)
        self.assertEqual(acilan["belge_no"], kayit["belge_no"])
        self.assertEqual(acilan["tutar"], Decimal("344.53"))
        self.assertEqual(acilan["borc"], Decimal("344.53"))
        self.assertEqual(acilan["tarih"], GUN)
        self.assertEqual(acilan["cari_kodu"], "M100")
        self.assertEqual(self._net(self.musteri), Decimal("344.53"))
        once = self._islem_say(self.musteri)

        # Vazgeç: kaydet çağrılmaz, kayıt aynı kalır.
        tekrar = CariDekontService.dekont_getir(islem_id)
        self.assertEqual(tekrar["tutar"], Decimal("344.53"))
        self.assertEqual(self._islem_say(self.musteri), once)

        guncel = self._guncelle(
            islem_id,
            tarih=date(2026, 11, 7),
            tutar=Decimal("300.00"),
            aciklama="Düzeltildi",
            karsi_nitelik="GELIR",
        )
        self.assertTrue(guncel["degisti"])
        self.assertEqual(guncel["id"], islem_id)
        self.assertEqual(guncel["belge_no"], kayit["belge_no"])
        yeniden = CariDekontService.dekont_getir(islem_id)
        self.assertEqual(yeniden["tutar"], Decimal("300.00"))
        self.assertEqual(yeniden["tarih"], date(2026, 11, 7))
        self.assertIn("Düzeltildi", yeniden["aciklama"])
        self.assertEqual(yeniden["hizmet_id"], self.gelir)
        self.assertEqual(yeniden["karsi_nitelik"], "GELIR")
        self.assertEqual(self._islem_say(self.musteri), once)
        self.assertEqual(self._net(self.musteri), Decimal("300.00"))
        with get_session() as s:
            defter = CariService._defter(s, self.musteri)
        satir = [h for h in defter if h.get("belge_no") == kayit["belge_no"]]
        self.assertEqual(len(satir), 1)
        self.assertEqual(Decimal(str(satir[0]["borc"])), Decimal("300.00"))
        self.assertEqual(satir[0]["hareket_id"], islem_id)

        with self.assertRaises(ValueError):
            CariDekontService.dekont_kalici_sil(islem_id, neden=" ")
        self.assertEqual(CariDekontService.dekont_getir(islem_id)["tutar"], Decimal("300.00"))

        sil = CariDekontService.dekont_kalici_sil(islem_id, neden="Test kalıcı silme")
        self.assertTrue(sil["silindi"])
        self.assertEqual(self._net(self.musteri), Decimal("0.00"))
        self.assertEqual(self._islem_say(self.musteri), 0)
        with get_session() as s:
            self.assertIsNone(s.get(CariIslem, islem_id))
            self.assertEqual(
                int(
                    s.scalar(
                        select(func.count(SatisHareketi.id)).where(
                            SatisHareketi.belge_no == kayit["belge_no"]
                        )
                    )
                    or 0
                ),
                0,
            )
            self.assertIsNotNone(s.get(Cari, self.musteri))
            self.assertIsNotNone(s.get(FinansBelgeNoRezerv, kayit["belge_no"]))
            log = s.scalar(
                select(DeletedRecordLog).where(DeletedRecordLog.record_code == kayit["belge_no"])
            )
            self.assertIsNotNone(log)
            self.assertEqual(log.deletion_reason, "Test kalıcı silme")
        tekrar_sil = CariDekontService.dekont_kalici_sil(islem_id, neden="Tekrar")
        self.assertFalse(tekrar_sil["silindi"])
        self.assertEqual(self._net(self.musteri), Decimal("0.00"))
        yeni = self._kaydet(
            self.musteri, dekont_tur=DEKONT_BORC, tutar=Decimal("10"), tarih=GUN
        )
        self.assertNotEqual(yeni["belge_no"], kayit["belge_no"])

    def test_alacak_dekont_kapatmayi_geri_alir(self):
        borc = self._kaydet(
            self.musteri, dekont_tur=DEKONT_BORC, tutar=Decimal("100"), tarih=GUN
        )
        alacak = self._kaydet(
            self.musteri, dekont_tur=DEKONT_ALACAK, tutar=Decimal("40"), tarih=GUN
        )
        self.assertEqual(self._net(self.musteri), Decimal("60.00"))
        acilan = CariDekontService.dekont_getir(int(alacak["id"]))
        self.assertEqual(acilan["alacak"], Decimal("40.00"))
        self.assertEqual(acilan["borc"], Decimal("0.00"))
        self._guncelle(
            int(alacak["id"]), tarih=GUN, tutar=Decimal("25"), aciklama="Alacak düzeltme"
        )
        self.assertEqual(self._net(self.musteri), Decimal("75.00"))
        self.assertEqual(
            CariDekontService.dekont_getir(int(alacak["id"]))["belge_no"], alacak["belge_no"]
        )
        CariDekontService.dekont_kalici_sil(int(alacak["id"]), neden="Alacak dekont silindi")
        self.assertEqual(self._net(self.musteri), Decimal("100.00"))
        self.assertEqual(CariDekontService.dekont_getir(int(borc["id"]))["tutar"], Decimal("100"))
        with get_session() as s:
            kalan = s.scalar(
                select(SatisHareketi.kalan_acik_tutar).where(
                    SatisHareketi.belge_no == borc["belge_no"]
                )
            )
        self.assertEqual(Decimal(str(kalan)), Decimal("100.00"))

    def test_cari_degisince_eski_ve_yeni_bakiye(self):
        kayit = self._kaydet(
            self.musteri, dekont_tur=DEKONT_BORC, tutar=Decimal("80"), tarih=GUN
        )
        self._guncelle(
            int(kayit["id"]),
            tarih=GUN,
            tutar=Decimal("80"),
            aciklama="Cari değişti",
            cari_id=self.diger,
        )
        self.assertEqual(self._net(self.musteri), Decimal("0.00"))
        self.assertEqual(self._net(self.diger), Decimal("80.00"))
        self.assertEqual(CariDekontService.dekont_getir(int(kayit["id"]))["cari_id"], self.diger)

    def test_tedarikci_alacak_dekont_yonu(self):
        kayit = self._kaydet(
            self.tedarikci, dekont_tur=DEKONT_ALACAK, tutar=Decimal("50"), tarih=GUN
        )
        acilan = CariDekontService.dekont_getir(int(kayit["id"]))
        self.assertEqual(acilan["borc"], Decimal("0.00"))
        self.assertEqual(acilan["alacak"], Decimal("50.00"))
        self._guncelle(
            int(kayit["id"]), tarih=GUN, tutar=Decimal("70"), aciklama="Tedarikçi"
        )
        self.assertEqual(CariDekontService.dekont_getir(int(kayit["id"]))["tutar"], Decimal("70.00"))

    def test_baska_belge_dekont_diye_acilmaz(self):
        with get_session() as s:
            s.add(
                CariIslem(
                    cari_id=self.musteri,
                    tarih=GUN,
                    islem_turu="Tahsilat",
                    belge_no="TMK-TEST-1",
                    aciklama="Tahsilat",
                    borc=Decimal("0"),
                    alacak=Decimal("10"),
                )
            )
            s.flush()
            tahsilat_id = int(
                s.scalar(select(CariIslem.id).where(CariIslem.belge_no == "TMK-TEST-1"))
            )
        with self.assertRaises(ValueError):
            CariDekontService.dekont_getir(tahsilat_id)
        with self.assertRaises(ValueError):
            CariDekontService.dekont_id_bul(belge_no="TMK-TEST-1", cari_id=self.musteri)
        kayit = self._kaydet(
            self.musteri, dekont_tur=DEKONT_BORC, tutar=Decimal("12"), tarih=GUN
        )
        bulunan = CariDekontService.dekont_id_bul(
            belge_no=kayit["belge_no"], cari_id=self.musteri, islem_turu="Borç Dekontu"
        )
        self.assertEqual(bulunan, int(kayit["id"]))
        with self.assertRaises(ValueError):
            CariDekontService.dekont_id_bul(
                belge_no=kayit["belge_no"], cari_id=self.diger, islem_turu="Borç Dekontu"
            )

    def test_yetkisiz_duzenleme_ve_silme_yazmaz(self):
        kayit = self._kaydet(
            self.musteri, dekont_tur=DEKONT_BORC, tutar=Decimal("15"), tarih=GUN
        )
        oturum.set_user(
            user_id=2,
            kullanici_adi="misafir",
            ad_soyad="Misafir",
            role_kod="KULLANICI",
            role_ad="Kullanıcı",
            permissions=set(),
        )
        with self.assertRaises(AccessError):
            self._guncelle(
                int(kayit["id"]), tarih=GUN, tutar=Decimal("99"), aciklama="Yetkisiz"
            )
        with self.assertRaises(AccessError):
            CariDekontService.dekont_kalici_sil(int(kayit["id"]), neden="Yetkisiz")
        oturum.set_user(
            user_id=1,
            kullanici_adi="admin",
            ad_soyad="Admin",
            role_kod="YONETICI",
            role_ad="Yönetici",
            permissions=set(),
        )
        self.assertEqual(CariDekontService.dekont_getir(int(kayit["id"]))["tutar"], Decimal("15.00"))
        self.assertEqual(self._net(self.musteri), Decimal("15.00"))
