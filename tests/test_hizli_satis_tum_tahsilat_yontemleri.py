"""Hızlı Satış — nakit / havale / POS / karma ortak tahsilat zinciri.

Ortak yol: HizliSatisService.satisi_tamamla → FinansService.fatura_tahsilati
→ database.pos_hesap_adi (banka_pos_birlestir değil).
"""
from __future__ import annotations

import importlib
import pkgutil
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.database import (  # noqa: E402
    Base,
    _aktif_engine_bagla,
    company_db,
    finans_hesap_schemasini_guncelle,
    get_session,
)
from database.hizli_satis_service import HizliSatisService  # noqa: E402
from database.models.cari import Cari, SatisHareketi  # noqa: E402
from database.models.donem import Donem  # noqa: E402
from database.models.finans import (  # noqa: E402
    BankaKarti,
    FinansHareketi,
    FinansHesabi,
    PosValorKaydi,
)
from database.models.firma import Firma  # noqa: E402
from database.models.satis_faturasi import SatisFaturasi  # noqa: E402
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu  # noqa: E402
from database.models.sube import Sube  # noqa: E402
from database.session_manager import oturum  # noqa: E402
from hizli_satis_sepet import HizliSatisSepet  # noqa: E402

D = Decimal


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class HizliSatisTumTahsilatYontemleriTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "hs_tum.db"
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
        Session = sessionmaker(
            bind=eng, autoflush=False, autocommit=False, expire_on_commit=False
        )
        with Session() as s:
            firma = Firma(firma_kodu="HST", unvan="HS Tum", aktif=True)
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
            s.add(Depo(ad="ANA DEPO", aktif=True))
            s.add(FinansHesabi(hesap_adi="ANA KASA", hesap_turu="KASA", aktif=True))
            banka = BankaKarti(
                banka_adi="TEST BANK",
                kk_komisyon_orani=D("0"),
                pos_valor_gun=1,
                pos_hedef_hesap_turu="MEVDUAT_KMH",
                pos_valor_is_gunu=True,
                pos_otomatik_mahsup=False,
            )
            s.add(banka)
            s.flush()
            s.add(
                FinansHesabi(
                    hesap_adi="TEST BANK — MEVDUAT_KMH",
                    hesap_turu="BANKA",
                    banka_karti_id=banka.id,
                    alt_hesap_turu="MEVDUAT_KMH",
                    aktif=True,
                )
            )
            s.add(
                FinansHesabi(
                    hesap_adi="TEST BANK — POS",
                    hesap_turu="BANKA",
                    banka_karti_id=banka.id,
                    alt_hesap_turu="POS",
                    aktif=True,
                )
            )
            cari = Cari(
                cari_kodu="PRK001",
                unvan="PERAKENDE",
                cari_turu="MÜŞTERİ",
                aktif=True,
                acik_hesap_risk_limiti=D("100000"),
                acik_hesap_limit_uygula=True,
            )
            s.add(cari)
            stok = StokKarti(
                stok_kodu="HS001", stok_adi="Test Ürün", birim="Adet", aktif=True
            )
            s.add(stok)
            s.flush()
            depo = s.scalar(select(Depo).where(Depo.ad == "ANA DEPO"))
            s.add(
                StokLotu(
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_no="L1",
                    giris_tarihi=date.today(),
                    kalan_miktar=D("500"),
                    birim_maliyet=D("5"),
                )
            )
            s.commit()
            self.cari_id = int(cari.id)
            self.stok_id = int(stok.id)
            self.pos_adi = "TEST BANK — POS"
            self.havale_adi = "TEST BANK — MEVDUAT_KMH"

        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 99
        company_db._db_path = self.db_path
        self.addCleanup(eng.dispose)

        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="admin",
            ad_soyad="Test Admin",
            role_kod="YONETICI",
            role_ad="Yönetici",
            permissions=set(),
        )
        oturum.set_company(
            company_id=99,
            firma_kodu="HST",
            firma_unvan="HS Tum",
            firma_uid="hs-tum",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)

        from database import hizli_satis_service as mod

        with mod._token_kilidi:
            mod._kullanilan_tokenler.clear()

        self._audit = patch("database.user_audit.audit_document", return_value=None)
        self._audit.start()
        self.addCleanup(self._audit.stop)
        self._muh = patch(
            "database.muhasebe_entegrasyon.muhasebe_hook", return_value=None
        )
        self._muh.start()
        self.addCleanup(self._muh.stop)

    def tearDown(self):
        try:
            company_db.close()
        except Exception:
            pass
        oturum.clear()
        self._tmpdir.cleanup()

    def _sepet(self, miktar="1", fiyat="100") -> HizliSatisSepet:
        sepet = HizliSatisSepet()
        sepet.ekle(
            stok_id=self.stok_id,
            stok_kodu="HS001",
            stok_adi="Test Ürün",
            miktar=miktar,
            birim_fiyat=fiyat,
            kdv_orani=20,
        )
        return sepet

    def _kanit(self, fatura_id: int, *, beklenen_th: D, finans_tur_icerir=None):
        with get_session() as s:
            f = s.get(SatisFaturasi, fatura_id)
            self.assertIsNotNone(f)
            self.assertTrue(f.onaylandi)
            self.assertEqual(D(str(f.tahsilat_tutari or 0)), beklenen_th)
            bel = f.fatura_no
            fh = list(
                s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == bel)).all()
            )
            self.assertGreaterEqual(len(fh), 1)
            if finans_tur_icerir:
                turler = {h.hareket_turu for h in fh}
                for t in finans_tur_icerir:
                    self.assertIn(t, turler)
            sh = list(
                s.scalars(
                    select(SatisHareketi).where(SatisHareketi.belge_no == bel)
                ).all()
            )
            self.assertGreaterEqual(len(sh), 1)
            st = list(
                s.scalars(
                    select(StokHareketi).where(StokHareketi.belge_no == bel)
                ).all()
            )
            self.assertGreaterEqual(len(st), 1)
            return f, fh, sh, st

    def test_01_ortak_zincir_pos_hesap_adi(self):
        import inspect
        from database.finans_service import FinansService

        src = inspect.getsource(FinansService.fatura_tahsilati)
        self.assertIn("from database.pos_hesap_adi import pos_hesap_adi_coz", src)
        self.assertNotIn("from database.banka_pos_birlestir import", src)
        kaydet = inspect.getsource(HizliSatisService._kaydet_ve_onayla_tek_session)
        self.assertIn("fatura_tahsilati", kaydet)

    def test_02_nakit(self):
        sepet = self._sepet("1", "100")  # 120
        token = HizliSatisService.yeni_idempotency_token()
        sonuc = HizliSatisService.satisi_tamamla(
            sepet=sepet,
            cari_id=self.cari_id,
            tahsilatlar=[
                {
                    "odeme_sekli": "NAKİT / KASA",
                    "hesap": "ANA KASA",
                    "tutar": D("120.00"),
                }
            ],
            idempotency_token=token,
            musteri_bakiye=0,
            risk_limiti=None,
        )
        self.assertTrue(sonuc["onaylandi"])
        _f, fh, _ci, _st = self._kanit(
            sonuc["fatura_id"],
            beklenen_th=D("120.00"),
            finans_tur_icerir={"FATURA TAHSİLATI"},
        )
        self.assertEqual(len(fh), 1)
        # İkinci deneme (aynı token) mükerrer üretmez
        with self.assertRaises(ValueError):
            HizliSatisService.satisi_tamamla(
                sepet=self._sepet("1", "100"),
                cari_id=self.cari_id,
                tahsilatlar=[
                    {
                        "odeme_sekli": "NAKİT / KASA",
                        "hesap": "ANA KASA",
                        "tutar": D("120.00"),
                    }
                ],
                idempotency_token=token,
                musteri_bakiye=0,
                risk_limiti=None,
            )

    def test_03_havale_mevduat_kmh(self):
        sepet = self._sepet("1", "100")
        sonuc = HizliSatisService.satisi_tamamla(
            sepet=sepet,
            cari_id=self.cari_id,
            tahsilatlar=[
                {
                    "odeme_sekli": "GELEN HAVALE",
                    "hesap": self.havale_adi,
                    "tutar": D("120.00"),
                }
            ],
            idempotency_token=HizliSatisService.yeni_idempotency_token(),
            musteri_bakiye=0,
            risk_limiti=None,
        )
        self.assertTrue(sonuc["onaylandi"])
        _f, fh, _ci, _st = self._kanit(
            sonuc["fatura_id"],
            beklenen_th=D("120.00"),
            finans_tur_icerir={"FATURA TAHSİLATI"},
        )
        with get_session() as s:
            hesap = s.scalar(
                select(FinansHesabi).where(FinansHesabi.hesap_adi == self.havale_adi)
            )
            self.assertEqual(fh[0].hesap_id, hesap.id)

    def test_04_pos_kredi_karti(self):
        sepet = self._sepet("1", "100")
        sonuc = HizliSatisService.satisi_tamamla(
            sepet=sepet,
            cari_id=self.cari_id,
            tahsilatlar=[
                {
                    "odeme_sekli": "KREDİ KARTIYLA TAHSİLAT",
                    "hesap": self.pos_adi,
                    "tutar": D("120.00"),
                }
            ],
            idempotency_token=HizliSatisService.yeni_idempotency_token(),
            musteri_bakiye=0,
            risk_limiti=None,
        )
        self.assertTrue(sonuc["onaylandi"])
        f, fh, _ci, _st = self._kanit(
            sonuc["fatura_id"],
            beklenen_th=D("120.00"),
            finans_tur_icerir={"POS TAHSİLAT"},
        )
        self.assertNotIn("FATURA TAHSİLATI", {h.hareket_turu for h in fh})
        with get_session() as s:
            pv = list(
                s.scalars(
                    select(PosValorKaydi).where(PosValorKaydi.belge_no == f.fatura_no)
                ).all()
            )
            self.assertEqual(len(pv), 1)
            self.assertEqual(pv[0].durum, "BEKLIYOR")

    def test_05_karma_nakit_ve_havale(self):
        sepet = self._sepet("1", "100")  # 120
        sonuc = HizliSatisService.satisi_tamamla(
            sepet=sepet,
            cari_id=self.cari_id,
            tahsilatlar=[
                {
                    "odeme_sekli": "NAKİT / KASA",
                    "hesap": "ANA KASA",
                    "tutar": D("40.00"),
                },
                {
                    "odeme_sekli": "GELEN HAVALE",
                    "hesap": self.havale_adi,
                    "tutar": D("80.00"),
                },
            ],
            idempotency_token=HizliSatisService.yeni_idempotency_token(),
            musteri_bakiye=0,
            risk_limiti=None,
        )
        self.assertTrue(sonuc["onaylandi"])
        self.assertEqual(sonuc["tahsilat_tutari"], D("120.00"))
        f, fh, _ci, _st = self._kanit(sonuc["fatura_id"], beklenen_th=D("120.00"))
        self.assertEqual(len(fh), 2)
        with get_session() as s:
            toplam = s.scalar(
                select(func.coalesce(func.sum(FinansHareketi.tutar), 0)).where(
                    FinansHareketi.belge_no == f.fatura_no
                )
            )
            self.assertEqual(D(str(toplam)), D("120.00"))

    def test_06_kismi_nakit_acik_hesap(self):
        sepet = self._sepet("1", "100")  # 120
        sonuc = HizliSatisService.satisi_tamamla(
            sepet=sepet,
            cari_id=self.cari_id,
            tahsilatlar=[
                {
                    "odeme_sekli": "NAKİT / KASA",
                    "hesap": "ANA KASA",
                    "tutar": D("50.00"),
                }
            ],
            idempotency_token=HizliSatisService.yeni_idempotency_token(),
            musteri_bakiye=0,
            risk_limiti=None,
        )
        self.assertTrue(sonuc["onaylandi"])
        self.assertEqual(sonuc["tahsilat_tutari"], D("50.00"))
        self.assertEqual(sonuc["kalan"], D("70.00"))
        f, fh, _ci, _st = self._kanit(sonuc["fatura_id"], beklenen_th=D("50.00"))
        self.assertEqual(len(fh), 1)

    def test_07_basarisiz_hesap_kismi_kayit_yok(self):
        once_fatura = None
        with get_session() as s:
            once_fatura = s.scalar(select(func.count()).select_from(SatisFaturasi)) or 0
            once_fh = s.scalar(select(func.count()).select_from(FinansHareketi)) or 0
            once_st = s.scalar(select(func.count()).select_from(StokHareketi)) or 0
        with self.assertRaises(ValueError):
            HizliSatisService.satisi_tamamla(
                sepet=self._sepet("1", "100"),
                cari_id=self.cari_id,
                tahsilatlar=[
                    {
                        "odeme_sekli": "NAKİT / KASA",
                        "hesap": "OLMAYAN KASA",
                        "tutar": D("120.00"),
                    }
                ],
                idempotency_token=HizliSatisService.yeni_idempotency_token(),
                musteri_bakiye=0,
                risk_limiti=None,
            )
        with get_session() as s:
            self.assertEqual(
                s.scalar(select(func.count()).select_from(SatisFaturasi)) or 0,
                once_fatura,
            )
            self.assertEqual(
                s.scalar(select(func.count()).select_from(FinansHareketi)) or 0,
                once_fh,
            )
            self.assertEqual(
                s.scalar(select(func.count()).select_from(StokHareketi)) or 0,
                once_st,
            )


if __name__ == "__main__":
    unittest.main()
