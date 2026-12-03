"""EvoBulut Banka Virman: kanıtlı POS→MEVDUAT; POS↔POS ve KK korunur."""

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
from database.models.donem import Donem
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi
from database.models.firma import Firma
from database.models.sube import Sube
from database.session_manager import oturum
from entegrasyon.banka_eslestirme import BankAccountMatchingService
from entegrasyon.evo_banka_virman_onar import evo_banka_virman_pos_mevduat_onar
from entegrasyon.kasa_banka_import import _banka_virman_mi


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class EvoBankaVirmanEslemeTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "evb_v.db"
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
            firma = Firma(firma_kodu="EV", unvan="EV Test", aktif=True)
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
            kart = BankaKarti(banka_adi="Sirket Banka", aktif=True)
            s.add(kart)
            s.flush()
            pos = FinansHesabi(
                hesap_adi="Sirket POS",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            mev = FinansHesabi(
                hesap_adi="Sirket Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            kk = FinansHesabi(
                hesap_adi="Sirket KK",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            paytr_kart = BankaKarti(banka_adi="Diger Banka", aktif=True)
            s.add(paytr_kart)
            s.flush()
            paytr = FinansHesabi(
                hesap_adi="POS Kanal B",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=paytr_kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            yk_mev = FinansHesabi(
                hesap_adi="Diger Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=paytr_kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            mc_kart = BankaKarti(banka_adi="Gonderen Banka", aktif=True)
            s.add(mc_kart)
            s.flush()
            mc = FinansHesabi(
                hesap_adi="Gonderen Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=mc_kart.id,
                aktif=True,
                para_birimi="TRY",
            )
            s.add_all([pos, mev, kk, paytr, yk_mev, mc])
            s.flush()
            self.pos_id = pos.id
            self.mev_id = mev.id
            self.kk_id = kk.id
            self.paytr_id = paytr.id
            self.yk_mev_id = yk_mev.id
            self.mc_id = mc.id
            # Kanıtlı virman: POS ←→ diğer banka mevduat
            s.add(
                FinansHareketi(
                    hesap_id=self.pos_id,
                    tarih=date(2026, 9, 15),
                    hareket_turu="BANKA GİRİŞ",
                    belge_no="EVB-BN-19661",
                    tutar=Decimal("32500.00"),
                    aciklama="EVB banka 19661 Banka Virman",
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=self.mc_id,
                    tarih=date(2026, 9, 15),
                    hareket_turu="BANKA ÇIKIŞ",
                    belge_no="EVB-BN-19662",
                    tutar=Decimal("32500.00"),
                    aciklama="EVB banka 19662 Banka Virman",
                )
            )
            # KK ödemesi (Banka Virman etiketli) — banka ayağı POS'ta; mevduata taşınır
            s.add(
                FinansHareketi(
                    hesap_id=self.pos_id,
                    tarih=date(2026, 9, 15),
                    hareket_turu="BANKA ÇIKIŞ",
                    belge_no="EVB-BN-19665",
                    tutar=Decimal("32530.15"),
                    aciklama="EVB banka 19665 Banka Virman",
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=self.kk_id,
                    tarih=date(2026, 9, 15),
                    hareket_turu="BANKA GİRİŞ",
                    belge_no="EVB-BN-19664",
                    tutar=Decimal("32530.15"),
                    aciklama="EVB banka 19664 Banka Virman",
                )
            )
            # POS↔POS — korunmalı
            s.add(
                FinansHareketi(
                    hesap_id=self.pos_id,
                    tarih=date(2026, 9, 24),
                    hareket_turu="BANKA GİRİŞ",
                    belge_no="EVB-BN-20163",
                    tutar=Decimal("1000.00"),
                    aciklama="EVB banka 20163 Banka Virman",
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=self.paytr_id,
                    tarih=date(2026, 9, 24),
                    hareket_turu="BANKA ÇIKIŞ",
                    belge_no="EVB-BN-20164",
                    tutar=Decimal("1000.00"),
                    aciklama="EVB banka 20164 Banka Virman",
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
            firma_kodu="EV",
            firma_unvan="EV Test",
            firma_uid="ev",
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

    def test_banka_virman_mi(self):
        self.assertTrue(_banka_virman_mi("Banka Virman"))
        self.assertFalse(_banka_virman_mi("Gönderilen Havale"))

    def test_yonlendirme_yalniz_karsi_mevduat(self):
        # Karşı yok → POS kalır
        self.assertEqual(
            BankAccountMatchingService.banka_virman_icin_hesap_id(self.pos_id),
            self.pos_id,
        )
        # Karşı POS → POS kalır
        self.assertEqual(
            BankAccountMatchingService.banka_virman_icin_hesap_id(
                self.pos_id, karsi_finans_hesap_id=self.paytr_id
            ),
            self.pos_id,
        )
        # Karşı aynı bankanın kredi kartı → banka ayağı mevduata
        self.assertEqual(
            BankAccountMatchingService.banka_virman_icin_hesap_id(
                self.pos_id, karsi_finans_hesap_id=self.kk_id
            ),
            self.mev_id,
        )
        # Karşı mevduat → mevduat
        self.assertEqual(
            BankAccountMatchingService.banka_virman_icin_hesap_id(
                self.pos_id, karsi_finans_hesap_id=self.mc_id
            ),
            self.mev_id,
        )

    def test_onarim_kanitli_tasi_kk_odemesi_mevduata_pos_pos_koru(self):
        r1 = evo_banka_virman_pos_mevduat_onar(dry_run=False)
        belgeler = {x.belge_no for x in r1.tasinan}
        self.assertEqual(belgeler, {"EVB-BN-19661", "EVB-BN-19665"})
        by_belge = {x.belge_no: x for x in r1.tasinan}
        self.assertEqual(by_belge["EVB-BN-19661"].yeni_hesap_id, self.mev_id)
        self.assertEqual(by_belge["EVB-BN-19665"].yeni_hesap_id, self.mev_id)
        with get_session() as s:
            h61 = s.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == "EVB-BN-19661"))
            h65 = s.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == "EVB-BN-19665"))
            h64 = s.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == "EVB-BN-19664"))
            h63 = s.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == "EVB-BN-20163"))
            self.assertEqual(h61.hesap_id, self.mev_id)
            self.assertEqual(h65.hesap_id, self.mev_id)
            self.assertIn("KART_ODEME", h65.aciklama or "")
            self.assertEqual(h64.hesap_id, self.kk_id)
            self.assertEqual(h63.hesap_id, self.pos_id)
        r2 = evo_banka_virman_pos_mevduat_onar(dry_run=False)
        self.assertEqual(len(r2.tasinan), 0)
        self.assertEqual(len(r2.geri_alinan), 0)


if __name__ == "__main__":
    unittest.main()
