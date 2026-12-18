"""Bankalar ↔ giriş paneli: kredi kartı dönem borcu ve kredi kalan anapara ortak kaynak."""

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
from database.giris_ozet_service import onbellegi_temizle
from database.models.donem import Donem
from database.models.finans import (
    BankaKarti,
    BankaKredisi,
    BankaKrediTaksit,
    FinansHesabi,
    KrediKartiTanimi,
)
from database.models.firma import Firma
from database.models.sube import Sube
from database.session_manager import oturum

D = Decimal
T = date(2026, 12, 17)


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class BorcBakiyeOrtakTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "borc_ortak.db"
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
            firma = Firma(firma_kodu="BORC", unvan="Borç Ortak", aktif=True)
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
            banka = BankaKarti(banka_adi="Test Bank", aktif=True)
            s.add(banka)
            s.flush()
            h_kk = FinansHesabi(
                hesap_adi="Test — KK",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=banka.id,
                aktif=True,
                # Ledger «fazla» (-1000) ile dönem borcundan farklı; netleme yok.
                acilis_bakiyesi=D("-1000.00"),
            )
            h_kr = FinansHesabi(
                hesap_adi="Test — Krediler",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDILER",
                banka_karti_id=banka.id,
                aktif=True,
                acilis_bakiyesi=D("-50000.00"),
            )
            s.add_all([h_kk, h_kr])
            s.flush()
            # Plan anapara (25×16638.88) > ana_para (24×16638.88) — H132 tipi sapma
            ana = D("399333.12")
            plan_ekstra = D("16638.88")
            k = BankaKredisi(
                belge_no="EVB-KR-H132-T",
                banka_karti_id=banka.id,
                kredi_adi="H132 Tipi",
                kredi_turu="ESNAF",
                ana_para=ana,
                toplam_faiz=D("0"),
                toplam_masraf=D("0"),
                taksit_sayisi=24,
                kullandirim_tarihi=date(2025, 1, 11),
                ilk_taksit_tarihi=date(2025, 2, 11),
                odeme_hesap_turu="MEVDUAT",
                durum="KULLANDIRILDI",
                bagli_hesap_id=h_kr.id,
                aktif=True,
            )
            s.add(k)
            s.flush()
            taksitler = []
            for i in range(1, 26):
                y = 2025 + (i - 1) // 12
                m = ((i - 1) % 12) + 1
                odendi = i <= 2
                taksitler.append(
                    BankaKrediTaksit(
                        kredi_id=k.id,
                        taksit_no=i,
                        vade_tarihi=date(y, m, 11),
                        anapara=plan_ekstra,
                        faiz=D("0"),
                        masraf=D("0"),
                        durum="ODENDI" if odendi else "BEKLIYOR",
                        odenen_anapara=plan_ekstra if odendi else D("0"),
                        odeme_tarihi=date(y, m, 11) if odendi else None,
                    )
                )
            s.add_all(taksitler)
            # Dönem borcu üretmek için kart tanımı (ekstre yok → belirsiz/0)
            kk = KrediKartiTanimi(
                banka_karti_id=banka.id,
                bagli_hesap_id=h_kk.id,
                kart_adi="Test Kart",
                para_birimi="TRY",
                aktif=True,
                hesap_kesim_gunu=10,
                son_odeme_gunu=20,
                kart_limiti=D("10000.00"),
            )
            s.add(kk)
            s.commit()
            self.banka_id = int(banka.id)
            self.kredi_id = int(k.id)
            self.ana = ana
            self.odenen_2 = plan_ekstra * 2
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 1
        company_db._db_path = self.db_path
        self.engine = eng
        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="t",
            ad_soyad="Test",
            role_kod="YONETICI",
            role_ad="Y",
            permissions={"finans_duzenleme", "rapor_goruntuleme"},
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="BORC",
            firma_unvan="Borç Ortak",
            firma_uid="borc",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)
        self._audit = patch("database.user_audit.audit_document", return_value=None)
        self._audit.start()
        onbellegi_temizle()

    def tearDown(self):
        self._audit.stop()
        try:
            company_db._engine = None
            company_db._session_factory = None
            self.engine.dispose()
        except Exception:
            pass
        try:
            self._tmpdir.cleanup()
        except PermissionError:
            pass

    def test_plan_buyuk_ana_para_bks_kullanilir(self):
        """Plan satır toplamı > ana_para iken kalan = ana − ödemeler (plan açık toplamı değil)."""
        from database.borc_bakiye_service import kredi_kalan_anapara, plan_ana_para_sapmasi

        with get_session() as s:
            k = s.get(BankaKredisi, self.kredi_id)
            sapma = plan_ana_para_sapmasi(s, k)
            self.assertGreater(sapma["fark"], D("0"))
            beklenen = self.ana - self.odenen_2
            self.assertEqual(kredi_kalan_anapara(s, k, T), beklenen)
            self.assertEqual(FinansService._kredi_kalan_anapara(k, s, T), beklenen)

        beklenen = self.ana - self.odenen_2
        kalan_h, _ = FinansService.banka_kredi_kalan_anapara_haritasi(T)
        self.assertEqual(kalan_h[self.banka_id], beklenen)

        # Liste bugünü kullanır; ödeme tarihleri geçmişte → aynı kalan
        paket = FinansService.bankalar_liste_satirlari(aktif_only=False)
        satir = next(x for x in paket["satirlar"] if x["id"] == self.banka_id)
        self.assertEqual(satir["KREDILER"], -beklenen)

    def test_bankalar_kk_ledger_degil_donem(self):
        """KK kolonu ledger −1000 değil; dönem borcu 0 → 0 (fazla ödeme netlenmez)."""
        paket = FinansService.bankalar_liste_satirlari(aktif_only=False)
        satir = next(x for x in paket["satirlar"] if x["id"] == self.banka_id)
        self.assertEqual(satir["KREDI_KARTI"], D("0.00"))

    def test_giris_ve_bankalar_anapara_ayni(self):
        """Giriş kredi anaparası ile Bankalar Krediler |tutar| aynı (tahakkuk ayrı)."""
        from database.borc_bakiye_service import (
            kredi_kalan_anapara_banka_haritasi,
            kredi_vadesi_gelmis_tahakkuk,
        )

        onbellegi_temizle()
        harita, _ = kredi_kalan_anapara_banka_haritasi(T)
        banka_anapara = harita.get(self.banka_id, D("0"))
        paket = FinansService.bankalar_liste_satirlari(aktif_only=False)
        satir = next(x for x in paket["satirlar"] if x["id"] == self.banka_id)
        self.assertEqual(abs(satir["KREDILER"]), banka_anapara)

        with get_session() as s:
            k = s.get(BankaKredisi, self.kredi_id)
            tah = kredi_vadesi_gelmis_tahakkuk(s, k, T)
        # Bu fixture'da faiz yok → tahakkuk 0; giriş borcu = anapara
        self.assertEqual(tah, D("0.00"))
        self.assertEqual(banka_anapara, self.ana - self.odenen_2)


if __name__ == "__main__":
    unittest.main()
