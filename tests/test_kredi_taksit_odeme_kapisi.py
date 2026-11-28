"""Krediler ekranı — taksit ödeme kapısı / kalan anapara / kısmi ödeme."""

from __future__ import annotations

import importlib
import pkgutil
import sys
import tempfile
import unittest
import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.banka_kredi_service import (
    ACIK_TAKSIT_DURUMLARI,
    KAPALI_TAKSIT_DURUMLARI,
    BankaKrediService,
)
from database.database import (
    Base,
    _aktif_engine_bagla,
    company_db,
    finans_hesap_schemasini_guncelle,
    get_session,
)
from database.finans_service import FinansService
from database.models.donem import Donem
from database.models.finans import (
    BankaKarti,
    BankaKredisi,
    BankaKrediOdeme,
    BankaKrediTaksit,
    FinansHareketi,
    FinansHesabi,
)
from database.models.firma import Firma
from database.models.sube import Sube
from database.session_manager import oturum

D = Decimal


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


def _ui_odeme_engeli(durum: str, kalan: Decimal) -> str | None:
    """finans_ui.BankaKrediTaksitOdemeDialog kapı mantığının aynası."""
    d = (durum or "").strip().upper()
    if d in KAPALI_TAKSIT_DURUMLARI:
        return "ODENDI" if d == "ODENDI" else "KAPALI"
    if d not in ACIK_TAKSIT_DURUMLARI:
        return "UYGUN_DEGIL"
    if kalan <= 0:
        return "KALAN_YOK"
    return None


class KrediTaksitOdemeKapisiTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "kredi_kapı.db"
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
            firma = Firma(firma_kodu="KRKP", unvan="Kredi Kapı", aktif=True)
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
            kart = BankaKarti(banka_adi="Halkbank Kapı", aktif=True)
            s.add(kart)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="Halk — Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT",
                banka_karti_id=kart.id,
                aktif=True,
                acilis_bakiyesi=D("500000.00"),
            )
            kred_h = FinansHesabi(
                hesap_adi="Halk — Krediler",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDILER",
                banka_karti_id=kart.id,
                aktif=True,
                acilis_bakiyesi=D("0"),
            )
            s.add_all([mev, kred_h])
            s.flush()
            kredi = BankaKredisi(
                belge_no="EVB-KR-H147",
                banka_karti_id=kart.id,
                kredi_adi="Halkbank 1 Nolu Esnaf Kredisi",
                kredi_turu="ESNAF",
                ana_para=D("210000.00"),
                toplam_faiz=D("0"),
                toplam_masraf=D("0"),
                taksit_sayisi=3,
                kullandirim_tarihi=date(2026, 8, 1),
                ilk_taksit_tarihi=date(2026, 9, 21),
                odeme_hesap_turu="MEVDUAT",
                durum="KULLANDIRILDI",
                bagli_hesap_id=kred_h.id,
                aktif=True,
            )
            s.add(kredi)
            s.flush()
            # 1/3 kısmi: anapara ödendi, faiz kaldı
            t1 = BankaKrediTaksit(
                kredi_id=kredi.id,
                taksit_no=1,
                vade_tarihi=date(2026, 9, 21),
                anapara=D("7500.00"),
                faiz=D("5042.50"),
                masraf=D("0"),
                odenen_anapara=D("7500.00"),
                odenen_faiz=D("0"),
                odenen_masraf=D("0"),
                odenen_tutar=D("7500.00"),
                durum="KISMEN_ODENDI",
                odeme_tarihi=date(2026, 9, 21),
            )
            t2 = BankaKrediTaksit(
                kredi_id=kredi.id,
                taksit_no=2,
                vade_tarihi=date(2026, 10, 20),
                anapara=D("7500.00"),
                faiz=D("4477.50"),
                masraf=D("0"),
                odenen_anapara=D("7500.00"),
                odenen_faiz=D("0"),
                odenen_masraf=D("0"),
                odenen_tutar=D("7500.00"),
                durum="KISMEN_ODENDI",
                odeme_tarihi=date(2026, 10, 20),
            )
            t3 = BankaKrediTaksit(
                kredi_id=kredi.id,
                taksit_no=3,
                vade_tarihi=date.today(),  # YAKLASIYOR
                anapara=D("7500.00"),
                faiz=D("4592.50"),
                masraf=D("0"),
                odenen_anapara=D("0"),
                odenen_faiz=D("0"),
                odenen_masraf=D("0"),
                odenen_tutar=D("0"),
                durum="YAKLASIYOR",
            )
            s.add_all([t1, t2, t3])
            s.flush()
            # İki kısmi ödeme kaydı (çift 7500 hareket eşlemesi)
            for tid, bel in ((t1.id, "KTO-BAG-19902"), (t2.id, "KTO-BAG-21215")):
                s.add(
                    BankaKrediOdeme(
                        transaction_id=uuid.uuid4().hex,
                        kredi_id=kredi.id,
                        taksit_id=tid,
                        odeme_turu="KISMI",
                        odeme_tarihi=date(2026, 9, 21),
                        odeme_belge_no=bel,
                        banka_hesap_id=mev.id,
                        anapara=D("7500.00"),
                        faiz=D("0"),
                        toplam=D("7500.00"),
                        para_birimi="TRY",
                        durum="AKTIF",
                    )
                )
            s.commit()
            self.kart_id = int(kart.id)
            self.kredi_id = int(kredi.id)
            self.t1_id = int(t1.id)
            self.t2_id = int(t2.id)
            self.t3_id = int(t3.id)
            self.mev_id = int(mev.id)

        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 1
        company_db._db_path = self.db_path
        self.engine = eng
        self.Session = Session
        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="t",
            ad_soyad="Test",
            role_kod="YONETICI",
            role_ad="Y",
            permissions={"finans_duzenleme", "banka_kredi_odeme"},
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="KRKP",
            firma_unvan="Kredi Kapı",
            firma_uid="krkp",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)

        # get_session for BankaKrediService
        self._orig_gs = BankaKrediService.__dict__.get("taksit_ode")  # noqa — keep ref unused
        import database.banka_kredi_service as bks

        self._bks = bks
        self._orig_get_session = bks.get_session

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

        def fake_get_session():
            return _Ctx(self.Session())

        bks.get_session = fake_get_session
        # FinansService get_session already via company_db
        self._izin = patch.object(BankaKrediService, "_izin", return_value=None)
        self._izin.start()
        self._audit = patch("database.user_audit.audit_document", return_value=None)
        self._audit.start()
        self._hook = patch("database.muhasebe_entegrasyon.muhasebe_hook", return_value=None)
        self._hook.start()

    def tearDown(self):
        self._hook.stop()
        self._audit.stop()
        self._izin.stop()
        self._bks.get_session = self._orig_get_session
        try:
            self.engine.dispose()
        finally:
            self._tmpdir.cleanup()

    def test_eski_kapı_yanlis_yeni_dogru(self):
        """Eski UI yalnız BEKLIYOR kabul ederdi; YAKLASIYOR/KISMEN engellenirdi."""
        for tid, durum in (
            (self.t1_id, "KISMEN_ODENDI"),
            (self.t2_id, "KISMEN_ODENDI"),
            (self.t3_id, "YAKLASIYOR"),
        ):
            det = FinansService.banka_kredi_taksit_detay(tid)
            self.assertEqual(det["durum"], durum)
            eski_engel = (det["durum"] or "") != "BEKLIYOR"
            self.assertTrue(eski_engel, f"{durum} eski kapıda engellenmeliydi")
            yeni = _ui_odeme_engeli(det["durum"], Decimal(str(det["kalan"])))
            self.assertIsNone(yeni, f"{durum} yeni kapıda açılmalı (kalan={det['kalan']})")

    def test_kismen_odendi_substring_tam_odendi_degil(self):
        self.assertIn("ODENDI", "KISMEN_ODENDI")
        self.assertNotEqual("KISMEN_ODENDI", "ODENDI")
        self.assertIn("KISMEN_ODENDI", ACIK_TAKSIT_DURUMLARI)
        self.assertNotIn("KISMEN_ODENDI", KAPALI_TAKSIT_DURUMLARI)
        self.assertIsNone(_ui_odeme_engeli("KISMEN_ODENDI", D("5042.50")))
        self.assertEqual(_ui_odeme_engeli("ODENDI", D("0")), "ODENDI")

    def test_kalan_anapara_kismi_odeme_dusulur(self):
        """KISMEN satırlarda ödenen anapara düşülür (eski: 3×7500=22500; yeni: 7500)."""
        det = FinansService.banka_kredi_getir(self.kredi_id)
        # t1+t2 anapara tamamen ödendi → yalnız t3 anaparası (7500) kalır
        self.assertEqual(det["kalan_anapara"], D("7500.00"))
        # Eski bug: açık satırların brüt anaparası (KISMEN dahil) → 22500
        eski_bug = D("7500") * 3
        self.assertNotEqual(det["kalan_anapara"], eski_bug)

    def test_t3_detay_ve_odeme(self):
        det = FinansService.banka_kredi_taksit_detay(self.t3_id)
        self.assertEqual(det["taksit_id"], self.t3_id)
        self.assertEqual(det["kredi_id"], self.kredi_id)
        self.assertEqual(det["durum"], "YAKLASIYOR")
        self.assertEqual(Decimal(str(det["kalan"])), D("12092.50"))
        self.assertEqual(Decimal(str(det["anapara"])), D("7500.00"))
        self.assertEqual(Decimal(str(det["faiz"])), D("4592.50"))
        self.assertEqual(Decimal(str(det["odenen_tutar"])), D("0"))

        sonuc = BankaKrediService.taksit_ode(
            taksit_id=self.t3_id,
            odeme_tarihi=date.today(),
            odeme_turu="TAKSIT",
            transaction_id="tx-t3-once",
        )
        self.assertEqual(Decimal(str(sonuc["toplam"])), D("12092.50"))
        self.assertEqual(Decimal(str(sonuc["anapara"])), D("7500.00"))
        self.assertEqual(Decimal(str(sonuc["faiz"])), D("4592.50"))

        # Idempotent: aynı tx ikinci kez yeni hareket yazmaz
        tekrar = BankaKrediService.taksit_ode(
            taksit_id=self.t3_id,
            odeme_tarihi=date.today(),
            odeme_turu="TAKSIT",
            transaction_id="tx-t3-once",
        )
        self.assertEqual(tekrar["odeme_belge_no"], sonuc["odeme_belge_no"])

        det2 = FinansService.banka_kredi_taksit_detay(self.t3_id)
        self.assertEqual(det2["durum"], "ODENDI")
        self.assertEqual(Decimal(str(det2["kalan"])), D("0"))
        self.assertEqual(_ui_odeme_engeli(det2["durum"], Decimal(str(det2["kalan"]))), "ODENDI")

        # ODENDI'ye tekrar ödeme reddedilir
        with self.assertRaises(ValueError) as ctx:
            BankaKrediService.taksit_ode(
                taksit_id=self.t3_id,
                odeme_tarihi=date.today(),
                odeme_turu="TAKSIT",
                transaction_id="tx-t3-iki",
            )
        self.assertIn("ödenmiş", str(ctx.exception).lower())

    def test_kismi_kalan_faiz_odenebilir(self):
        det = FinansService.banka_kredi_taksit_detay(self.t1_id)
        self.assertEqual(det["durum"], "KISMEN_ODENDI")
        self.assertEqual(Decimal(str(det["kalan"])), D("5042.50"))
        self.assertEqual(Decimal(str(det["anapara"])), D("0"))
        self.assertEqual(Decimal(str(det["faiz"])), D("5042.50"))
        self.assertIsNone(_ui_odeme_engeli(det["durum"], Decimal(str(det["kalan"]))))

        sonuc = BankaKrediService.taksit_ode(
            taksit_id=self.t1_id,
            odeme_tarihi=date.today(),
            odeme_turu="TAKSIT",
            transaction_id="tx-t1-faiz",
        )
        self.assertEqual(Decimal(str(sonuc["toplam"])), D("5042.50"))
        self.assertEqual(Decimal(str(sonuc["anapara"])), D("0"))
        self.assertEqual(Decimal(str(sonuc["faiz"])), D("5042.50"))
        det2 = FinansService.banka_kredi_taksit_detay(self.t1_id)
        self.assertEqual(det2["durum"], "ODENDI")


if __name__ == "__main__":
    unittest.main()
