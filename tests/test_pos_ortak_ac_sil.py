"""POS ortak açma/silme, komisyon brüt koruması, pva_duzelt kapalı davranış."""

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
from database.models.cari import Cari, CariIslem, SatisHareketi
from database.models.donem import Donem
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi, PosValorKaydi
from database.models.satis_faturasi import SatisFaturasi
from database.models.firma import Firma
from database.models.sube import Sube
from database.session_manager import oturum


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class PosOrtakAcSilTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "pos_ortak.db"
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
            firma = Firma(firma_kodu="POSO", unvan="POS Ortak", aktif=True)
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
            musteri = Cari(cari_kodu="M00118", unvan="Test Müşteri", cari_turu="Müşteri")
            s.add(musteri)
            banka = BankaKarti(
                banka_adi="YAPI KREDI",
                kk_komisyon_orani=Decimal("1.99"),
                pos_valor_gun=0,
                pos_hedef_hesap_turu="MEVDUAT",
                pos_valor_is_gunu=False,
                pos_otomatik_mahsup=False,
                pos_aktarim_yontemi="MANUEL",
            )
            s.add(banka)
            s.flush()
            for alt, ad in (
                ("MEVDUAT", "YK Mevduat"),
                ("KMH", "YK KMH"),
                ("POS", "PayTR"),
            ):
                s.add(
                    FinansHesabi(
                        hesap_adi=ad,
                        hesap_turu="BANKA",
                        banka_karti_id=banka.id,
                        alt_hesap_turu=alt,
                        acilis_bakiyesi=Decimal("0"),
                    )
                )
            s.commit()
            self.banka_id = banka.id
            self.musteri_id = musteri.id
            self.pos_id = s.scalar(
                select(FinansHesabi.id).where(
                    FinansHesabi.banka_karti_id == banka.id,
                    FinansHesabi.alt_hesap_turu == "POS",
                )
            )
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 1
        company_db._db_path = self.db_path
        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="t",
            ad_soyad="Test User",
            role_kod="YONETICI",
            role_ad="Y",
            permissions=set(),
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="POSO",
            firma_unvan="POS Ortak",
            firma_uid="poso",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)
        self._audit = patch("database.user_audit.audit_document", return_value=None)
        self._audit.start()
        self._muh = patch("database.muhasebe_entegrasyon.muhasebe_hook", return_value=None)
        self._muh.start()

    def tearDown(self):
        self._muh.stop()
        self._audit.stop()
        try:
            company_db.close()
        except Exception:
            pass
        self._tmpdir.cleanup()

    def test_komisyon_degisince_brut_korunur_net_guncellenir(self):
        r = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 18),
            "8200",
            cari_id=self.musteri_id,
            komisyon_orani="1.99",
            pos_hesap_id=self.pos_id,
        )
        self.assertEqual(r["brut"], Decimal("8200.00"))
        self.assertEqual(r["komisyon"], Decimal("163.18"))
        self.assertEqual(r["net"], Decimal("8036.82"))
        r2 = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 18),
            "8200",
            cari_id=self.musteri_id,
            komisyon_orani="2",
            belge_no=r["belge_no"],
            pos_valor_id=r["kayit_id"],
            pos_hesap_id=self.pos_id,
        )
        self.assertEqual(r2["brut"], Decimal("8200.00"))
        self.assertEqual(r2["komisyon"], Decimal("164.00"))
        self.assertEqual(r2["net"], Decimal("8036.00"))
        with get_session() as s:
            pv = s.get(PosValorKaydi, r["kayit_id"])
            self.assertEqual(int(pv.pos_hesap_id), int(self.pos_id))
            self.assertEqual(Decimal(str(pv.brut_tutar)), Decimal("8200.00"))

    def test_aktarilmis_komisyon_pva_duzelt_olmadan_gercek_yatis_kalir(self):
        r = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 5),
            "1000",
            cari_id=self.musteri_id,
            komisyon_orani="2",
            pos_hesap_id=self.pos_id,
        )
        FinansService.pos_bankaya_aktar([r["kayit_id"]], aktarim_tarihi=date(2026, 11, 6))
        r2 = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 5),
            "1000",
            cari_id=self.musteri_id,
            komisyon_orani="0",
            belge_no=r["belge_no"],
            pos_valor_id=r["kayit_id"],
            pos_hesap_id=self.pos_id,
            pva_duzelt=False,
        )
        self.assertEqual(r2["net"], Decimal("1000.00"))
        with get_session() as s:
            pv = s.get(PosValorKaydi, r["kayit_id"])
            self.assertEqual(Decimal(str(pv.gercek_yatis_tutari)), Decimal("980.00"))
            self.assertEqual(pv.durum, "KISMEN")

    def test_pos_silme_ozeti_ve_iptal_idempotent(self):
        r = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 18),
            "500",
            cari_id=self.musteri_id,
            komisyon_orani="0",
            pos_hesap_id=self.pos_id,
        )
        ozet = FinansService.pos_silme_ozeti(r["kayit_id"])
        self.assertEqual(ozet["belge_no"], r["belge_no"])
        self.assertIn("PayTR", ozet["pos_hesap"])
        FinansService.pos_valor_iptal(r["kayit_id"], neden="test sil")
        with get_session() as s:
            self.assertEqual(s.get(PosValorKaydi, r["kayit_id"]).durum, "IPTAL")
        with self.assertRaises(ValueError):
            FinansService.pos_valor_iptal(r["kayit_id"], neden="tekrar")

    def test_finans_belge_ac_pos_prefix_ortak_ac(self):
        import belge_onizleme_ui as bou

        r = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 18),
            "100",
            cari_id=self.musteri_id,
            komisyon_orani="0",
            pos_hesap_id=self.pos_id,
        )
        cagrilar = []

        def _ac(parent, *, belge_no=None, pos_valor_id=None, cari_id=None):
            cagrilar.append((belge_no, pos_valor_id))
            return True

        with patch.object(bou, "pos_fisi_ac", side_effect=_ac):
            self.assertTrue(bou.finans_belge_ac(None, "POS TAHSİLAT", r["belge_no"]))
        self.assertEqual(cagrilar[0][0], r["belge_no"])

    def test_eslesimis_imza_engeller(self):
        r = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 18),
            "200",
            cari_id=self.musteri_id,
            komisyon_orani="0",
            pos_hesap_id=self.pos_id,
        )
        det = FinansService.pos_tahsilat_getir(pos_valor_id=r["kayit_id"])
        bozuk = dict(det["imza"])
        bozuk["brut"] = "999.00"
        with self.assertRaises(ValueError):
            FinansService.pos_tahsilat(
                self.banka_id,
                date(2026, 11, 18),
                "200",
                cari_id=self.musteri_id,
                komisyon_orani="1",
                belge_no=r["belge_no"],
                pos_valor_id=r["kayit_id"],
                pos_hesap_id=self.pos_id,
                beklenen_imza=bozuk,
            )


    def test_bekleyen_pos_tamamen_silinir(self):
        r = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 19),
            "40",
            cari_id=self.musteri_id,
            komisyon_orani="2",
            pos_hesap_id=self.pos_id,
        )
        diger = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 19),
            "80",
            cari_id=self.musteri_id,
            komisyon_orani="0",
            pos_hesap_id=self.pos_id,
        )
        FinansService.pos_tamamen_sil(r["kayit_id"], neden="test sil")
        with get_session() as s:
            self.assertIsNone(s.get(PosValorKaydi, r["kayit_id"]))
            kalan = s.get(PosValorKaydi, diger["kayit_id"])
            self.assertEqual(Decimal(str(kalan.brut_tutar)), Decimal("80.00"))
            self.assertEqual(
                s.scalar(
                    select(FinansHareketi.id).where(FinansHareketi.belge_no == r["belge_no"])
                ),
                None,
            )
        with self.assertRaises(ValueError):
            FinansService.pos_tamamen_sil(r["kayit_id"], neden="tekrar")

    def test_iptal_pos_silinince_fatura_ve_etki_korunur(self):
        r = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 12, 5),
            "40",
            cari_id=self.musteri_id,
            komisyon_orani="2",
            pos_hesap_id=self.pos_id,
        )
        belge = r["belge_no"]
        with get_session() as s:
            s.add(
                SatisFaturasi(
                    fatura_no=belge,
                    fatura_tarihi=date(2026, 12, 5),
                    vade_gunu=0,
                    vade_tarihi=date(2026, 12, 5),
                    cari_id=self.musteri_id,
                    durum="AÇIK",
                    depo="Merkez",
                    tahsilat_tutari=Decimal("40.00"),
                    tahsilat_sekli="KREDİ KARTIYLA TAHSİLAT",
                    onaylandi=True,
                    tl_genel_toplam=Decimal("40.00"),
                )
            )
            s.add(
                SatisHareketi(
                    cari_id=self.musteri_id,
                    satis_tarihi=date(2026, 12, 5),
                    belge_no=belge,
                    satis_tutari=Decimal("40.00"),
                    kalan_acik_tutar=Decimal("0.00"),
                )
            )
            s.add(
                CariIslem(
                    cari_id=self.musteri_id,
                    tarih=date(2026, 12, 5),
                    islem_turu="Tahsilat",
                    belge_no=belge,
                    aciklama="POS",
                    borc=Decimal("0"),
                    alacak=Decimal("40.00"),
                )
            )
        FinansService.pos_valor_iptal(r["kayit_id"], neden="once iptal")
        with get_session() as s:
            finans_once = list(
                s.scalars(select(FinansHareketi.id).where(FinansHareketi.belge_no == belge)).all()
            )
            ci = s.scalar(select(CariIslem).where(CariIslem.belge_no == belge))
            alacak = Decimal(str(ci.alacak))
        sonuc = FinansService.pos_tamamen_sil(r["kayit_id"], neden="kalici")
        self.assertTrue(sonuc["zaten_iptal"])
        with get_session() as s:
            self.assertIsNone(s.get(PosValorKaydi, r["kayit_id"]))
            self.assertIsNotNone(s.scalar(select(SatisFaturasi).where(SatisFaturasi.fatura_no == belge)))
            self.assertIsNotNone(s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == belge)))
            ci = s.scalar(select(CariIslem).where(CariIslem.belge_no == belge))
            self.assertIsNotNone(ci)
            self.assertEqual(Decimal(str(ci.alacak)), alacak)
            finans_sonra = list(
                s.scalars(select(FinansHareketi.id).where(FinansHareketi.belge_no == belge)).all()
            )
            self.assertEqual(finans_sonra, finans_once)
        with self.assertRaises(ValueError):
            FinansService.pos_tahsilat(
                self.banka_id,
                date(2026, 12, 5),
                "40",
                cari_id=self.musteri_id,
                komisyon_orani="2",
                belge_no=belge,
                pos_hesap_id=self.pos_id,
            )
        with get_session() as s:
            with self.assertRaises(ValueError):
                FinansService._pos_silinen_ayni_kaydi_engelle(
                    s,
                    belge_no=belge,
                    pos_hesap_id=self.pos_id,
                    tarih=date(2026, 12, 5),
                    brut=Decimal("40.00"),
                )
            FinansService._pos_silinen_ayni_kaydi_engelle(
                s,
                belge_no=belge,
                pos_hesap_id=self.pos_id,
                tarih=date(2026, 12, 5),
                brut=Decimal("41.00"),
            )

    def test_silme_hatasinda_kayit_geri_alinir(self):
        from sqlalchemy.orm import Session

        r = FinansService.pos_tahsilat(
            self.banka_id,
            date(2026, 11, 20),
            "15",
            cari_id=self.musteri_id,
            komisyon_orani="0",
            pos_hesap_id=self.pos_id,
        )
        FinansService.pos_valor_iptal(r["kayit_id"], neden="iptal")
        gercek = Session.delete

        def _patlat(self, obj):
            if isinstance(obj, PosValorKaydi):
                raise RuntimeError("silme yarida kesildi")
            return gercek(self, obj)

        with patch.object(Session, "delete", _patlat):
            with self.assertRaises(RuntimeError):
                FinansService.pos_tamamen_sil(r["kayit_id"], neden="yarim")
        with get_session() as s:
            pv = s.get(PosValorKaydi, r["kayit_id"])
            self.assertIsNotNone(pv)
            self.assertEqual(pv.durum, "IPTAL")


if __name__ == "__main__":
    unittest.main()
