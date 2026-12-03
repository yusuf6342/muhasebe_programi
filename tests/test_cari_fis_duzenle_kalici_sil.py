"""K01–K20: Cari virman (VRM) + KK çekim (KKC) düzenleme / kalıcı silme."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from database.cari_service import CariService
from database.database import Base, _aktif_engine_bagla, company_db, get_session
from database.kk_cekimi_service import KkCekimiService
from database.models.cari import Cari, CariIslem, SatisHareketi
from database.models.donem import Donem
from database.models.firma import Firma
from database.models.kk_cekimi import KkCekimi
from database.session_manager import oturum

TARIH = date(2026, 6, 5)


def _sqlite_pragma(dbapi_connection, _connection_record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class CariFisDuzenleKaliciSilTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_cari_fis.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _sqlite_pragma)

        import database.models.alis_faturasi  # noqa: F401
        import database.models.alis_iade_faturasi  # noqa: F401
        import database.models.alis_irsaliyesi  # noqa: F401
        import database.models.alis_masraf  # noqa: F401
        import database.models.alis_siparisi  # noqa: F401
        import database.models.cari  # noqa: F401
        import database.models.donem  # noqa: F401
        import database.models.finans  # noqa: F401
        import database.models.firma  # noqa: F401
        import database.models.kart_turu  # noqa: F401
        import database.models.kk_cekimi  # noqa: F401
        import database.models.satis_faturasi  # noqa: F401
        import database.models.satis_iade_faturasi  # noqa: F401
        import database.models.satis_irsaliyesi  # noqa: F401
        import database.models.satis_siparisi  # noqa: F401
        import database.models.stok  # noqa: F401

        Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="FIS", unvan="Fis Test", aktif=True)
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
            m1 = Cari(cari_kodu="M001", unvan="Musteri A", cari_turu="Müşteri", aktif=True)
            m2 = Cari(cari_kodu="M002", unvan="Musteri B", cari_turu="Müşteri", aktif=True)
            t1 = Cari(cari_kodu="T001", unvan="Tedarikci A", cari_turu="Tedarikçi", aktif=True)
            t2 = Cari(cari_kodu="T002", unvan="Tedarikci B", cari_turu="Tedarikçi", aktif=True)
            s.add_all([m1, m2, t1, t2])
            s.commit()
            self.m1, self.m2, self.t1, self.t2 = (
                int(m1.id),
                int(m2.id),
                int(t1.id),
                int(t2.id),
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
            firma_kodu="FIS",
            firma_unvan="Fis",
            firma_uid="fis",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)

        self._patches = [
            patch("database.muhasebe_entegrasyon.muhasebe_hook", lambda *_a, **_k: None),
            patch("database.donem_service.DonemService.kayit_izinli_mi", return_value=True),
            patch("database.muhasebe_service.kapali_donem_zorunlu_degil", lambda *_a, **_k: None),
            patch("database.deleted_record_service.safe_log_cancel_snapshot", lambda *_a, **_k: None),
            patch("database.deleted_record_service.safe_log_cancel", lambda *_a, **_k: None),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        try:
            company_db.close()
        except Exception:
            pass
        if company_db._engine is not None:
            try:
                company_db._engine.dispose()
            except Exception:
                pass
        company_db._engine = None
        company_db._session_factory = None
        oturum.clear()
        self._tmpdir.cleanup()

    def _bakiye(self, cari_id: int) -> Decimal:
        with get_session() as session:
            islemler = session.scalars(
                select(CariIslem).where(CariIslem.cari_id == cari_id)
            ).all()
            return sum(
                (Decimal(str(i.borc or 0)) - Decimal(str(i.alacak or 0)) for i in islemler),
                Decimal("0"),
            )

    def _islem_sayisi(self, belge_no: str) -> int:
        with get_session() as session:
            return int(
                session.scalar(
                    select(func.count(CariIslem.id)).where(CariIslem.belge_no == belge_no)
                )
                or 0
            )

    def _kk_var_mi(self, belge_no: str) -> bool:
        with get_session() as session:
            return session.scalar(select(KkCekimi.id).where(KkCekimi.belge_no == belge_no)) is not None

    # ─── VRM ───────────────────────────────────────────────────
    def test_k01_vrm_yeni_kayit(self):
        once_m, once_t = self._bakiye(self.m1), self._bakiye(self.t1)
        k, h = CariService.virman_yap(self.m1, self.t1, TARIH, Decimal("5000"), "k01")
        self.assertTrue(k.belge_no.startswith("VRM-"))
        self.assertEqual(k.belge_no, h.belge_no)
        self.assertEqual(Decimal(str(k.alacak)), Decimal("5000"))
        self.assertEqual(Decimal(str(h.borc)), Decimal("5000"))
        self.assertEqual(self._bakiye(self.m1), once_m - Decimal("5000"))
        self.assertEqual(self._bakiye(self.t1), once_t + Decimal("5000"))
        self.assertEqual(self._islem_sayisi(k.belge_no), 2)

    def test_k02_vrm_iki_taraftan_ayni_fis(self):
        k, _h = CariService.virman_yap(self.m1, self.t1, TARIH, Decimal("100"), "k02")
        g = CariService.virman_getir(k.belge_no)
        self.assertEqual(g["kaynak_id"], self.m1)
        self.assertEqual(g["hedef_id"], self.t1)
        self.assertEqual(g["belge_no"], k.belge_no)
        with get_session() as session:
            taraflar = {
                int(i.cari_id)
                for i in session.scalars(
                    select(CariIslem).where(CariIslem.belge_no == k.belge_no)
                )
            }
        self.assertEqual(taraflar, {self.m1, self.t1})

    def test_k03_k04_vrm_tutar_artir_azalt(self):
        k, _ = CariService.virman_yap(self.m1, self.t1, TARIH, Decimal("5000"), "k03")
        bn = k.belge_no
        once_m, once_t = self._bakiye(self.m1), self._bakiye(self.t1)
        CariService.virman_guncelle(bn, self.m1, self.t1, TARIH, Decimal("7500"), "k03+")
        self.assertEqual(self._bakiye(self.m1), once_m - Decimal("2500"))
        self.assertEqual(self._bakiye(self.t1), once_t + Decimal("2500"))
        self.assertEqual(Decimal(str(CariService.virman_getir(bn)["tutar"])), Decimal("7500"))
        self.assertEqual(self._islem_sayisi(bn), 2)

        CariService.virman_guncelle(bn, self.m1, self.t1, TARIH, Decimal("3000"), "k04")
        self.assertEqual(Decimal(str(CariService.virman_getir(bn)["tutar"])), Decimal("3000"))
        self.assertEqual(self._bakiye(self.m1), once_m + Decimal("2000"))
        self.assertEqual(self._bakiye(self.t1), once_t - Decimal("2000"))

    def test_k05_vrm_tarih_degistir(self):
        k, _ = CariService.virman_yap(self.m1, self.t1, TARIH, Decimal("200"), "k05")
        yeni = TARIH + timedelta(days=3)
        CariService.virman_guncelle(k.belge_no, self.m1, self.t1, yeni, Decimal("200"), "k05")
        g = CariService.virman_getir(k.belge_no)
        self.assertEqual(g["tarih"], yeni)
        with get_session() as session:
            tarihler = {
                i.tarih
                for i in session.scalars(
                    select(CariIslem).where(CariIslem.belge_no == k.belge_no)
                )
            }
        self.assertEqual(tarihler, {yeni})

    def test_k06_k07_vrm_cari_degistir(self):
        k, _ = CariService.virman_yap(self.m1, self.t1, TARIH, Decimal("400"), "k06")
        bn = k.belge_no
        once = {c: self._bakiye(c) for c in (self.m1, self.m2, self.t1, self.t2)}
        CariService.virman_guncelle(bn, self.m2, self.t2, TARIH, Decimal("400"), "k07")
        self.assertEqual(self._bakiye(self.m1), once[self.m1] + Decimal("400"))
        self.assertEqual(self._bakiye(self.t1), once[self.t1] - Decimal("400"))
        self.assertEqual(self._bakiye(self.m2), once[self.m2] - Decimal("400"))
        self.assertEqual(self._bakiye(self.t2), once[self.t2] + Decimal("400"))
        g = CariService.virman_getir(bn)
        self.assertEqual(g["kaynak_id"], self.m2)
        self.assertEqual(g["hedef_id"], self.t2)

    def test_k10_vrm_tekrar_kaydet_cogaltmaz(self):
        k, h = CariService.virman_yap(self.m1, self.t1, TARIH, Decimal("111"), "k10")
        bn, kid, hid = k.belge_no, int(k.id), int(h.id)
        k2, h2 = CariService.virman_guncelle(bn, self.m1, self.t1, TARIH, Decimal("111"), "k10")
        self.assertEqual(int(k2.id), kid)
        self.assertEqual(int(h2.id), hid)
        self.assertEqual(self._islem_sayisi(bn), 2)

    def test_k11_k12_vrm_kalici_sil(self):
        k, _ = CariService.virman_yap(self.m1, self.t1, TARIH, Decimal("5000"), "k12")
        bn = k.belge_no
        once_m, once_t = self._bakiye(self.m1), self._bakiye(self.t1)
        # Vazgeç yolu: servis çağrılmaz → bakiye aynı (K11 UI; burada servis yok)
        self.assertEqual(self._islem_sayisi(bn), 2)
        CariService.virman_kalici_sil(bn, neden="test kalıcı sil")
        self.assertEqual(self._islem_sayisi(bn), 0)
        self.assertEqual(self._bakiye(self.m1), once_m + Decimal("5000"))
        self.assertEqual(self._bakiye(self.t1), once_t - Decimal("5000"))
        with self.assertRaises(ValueError):
            CariService.virman_getir(bn)

    def test_k13_vrm_duzenlenmis_fisi_sil(self):
        k, _ = CariService.virman_yap(self.m1, self.t1, TARIH, Decimal("5000"), "k13")
        bn = k.belge_no
        CariService.virman_guncelle(bn, self.m1, self.t1, TARIH, Decimal("7500"), "k13+")
        once_m, once_t = self._bakiye(self.m1), self._bakiye(self.t1)
        CariService.virman_kalici_sil(bn, neden="sil 7500")
        self.assertEqual(self._bakiye(self.m1), once_m + Decimal("7500"))
        self.assertEqual(self._bakiye(self.t1), once_t - Decimal("7500"))

    # ─── KKC ───────────────────────────────────────────────────
    def test_k01_kkc_yeni_kayit(self):
        once_m, once_t = self._bakiye(self.m1), self._bakiye(self.t1)
        r = KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("5000"), "Garanti", 1, "k01kk"
        )
        self.assertTrue(r["belge_no"].startswith("KKC-"))
        self.assertEqual(self._islem_sayisi(r["belge_no"]), 2)
        self.assertEqual(self._bakiye(self.m1), once_m - Decimal("5000"))
        self.assertEqual(self._bakiye(self.t1), once_t + Decimal("5000"))

    def test_k03_kkc_tutar_artir(self):
        r = KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("5000"), "Akbank", 1, "kkc"
        )
        bn = r["belge_no"]
        once_m, once_t = self._bakiye(self.m1), self._bakiye(self.t1)
        KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("7500"), "Akbank", 1, "kkc+", belge_no=bn
        )
        self.assertEqual(self._bakiye(self.m1), once_m - Decimal("2500"))
        self.assertEqual(self._bakiye(self.t1), once_t + Decimal("2500"))
        self.assertEqual(KkCekimiService.getir(bn)["tutar"], Decimal("7500"))
        self.assertEqual(self._islem_sayisi(bn), 2)

    def test_k08_kkc_banka_taksit_meta(self):
        r = KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("1000"), "Garanti", 1, "meta"
        )
        bn = r["belge_no"]
        once_m, once_t = self._bakiye(self.m1), self._bakiye(self.t1)
        once_islem = self._islem_sayisi(bn)
        KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("1000"), "Yapı Kredi", 3, "meta2", belge_no=bn
        )
        self.assertEqual(self._bakiye(self.m1), once_m)
        self.assertEqual(self._bakiye(self.t1), once_t)
        self.assertEqual(self._islem_sayisi(bn), once_islem)
        g = KkCekimiService.getir(bn)
        self.assertEqual(g["banka"], "Yapı Kredi")
        self.assertEqual(g["taksit_sayisi"], 3)
        with get_session() as session:
            fh = session.scalar(
                select(func.count()).select_from(
                    __import__("database.models.finans", fromlist=["FinansHareketi"]).FinansHareketi
                ).where(
                    __import__("database.models.finans", fromlist=["FinansHareketi"]).FinansHareketi.belge_no
                    == bn
                )
            )
        self.assertEqual(int(fh or 0), 0)

    def test_k06_kkc_cari_degistir(self):
        r = KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("250"), "Ziraat", 1, "c"
        )
        bn = r["belge_no"]
        once = {c: self._bakiye(c) for c in (self.m1, self.m2, self.t1, self.t2)}
        KkCekimiService.kaydet(
            self.m2, self.t2, TARIH, Decimal("250"), "Ziraat", 1, "c2", belge_no=bn
        )
        self.assertEqual(self._bakiye(self.m1), once[self.m1] + Decimal("250"))
        self.assertEqual(self._bakiye(self.t1), once[self.t1] - Decimal("250"))
        self.assertEqual(self._bakiye(self.m2), once[self.m2] - Decimal("250"))
        self.assertEqual(self._bakiye(self.t2), once[self.t2] + Decimal("250"))

    def test_k12_k13_kkc_kalici_sil(self):
        r = KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("5000"), "Garanti", 1, "sil"
        )
        bn = r["belge_no"]
        KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("7500"), "Garanti", 1, "sil+", belge_no=bn
        )
        once_m, once_t = self._bakiye(self.m1), self._bakiye(self.t1)
        KkCekimiService.kalici_sil(bn, neden="test hard delete")
        self.assertFalse(self._kk_var_mi(bn))
        self.assertEqual(self._islem_sayisi(bn), 0)
        self.assertEqual(self._bakiye(self.m1), once_m + Decimal("7500"))
        self.assertEqual(self._bakiye(self.t1), once_t - Decimal("7500"))
        # Soft iptal satırı da yok
        with get_session() as session:
            iptal = session.scalar(
                select(KkCekimi).where(KkCekimi.belge_no == bn, KkCekimi.durum == "İPTAL")
            )
        self.assertIsNone(iptal)

    def test_k20_kkc_finans_hareket_uretmez(self):
        from database.models.finans import FinansHareketi

        r = KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("100"), "Denizbank", 2, "k20"
        )
        bn = r["belge_no"]
        KkCekimiService.kaydet(
            self.m1, self.t1, TARIH, Decimal("150"), "Denizbank", 2, "k20b", belge_no=bn
        )
        KkCekimiService.kalici_sil(bn, neden="k20 sil")
        with get_session() as session:
            n = session.scalar(
                select(func.count(FinansHareketi.id)).where(FinansHareketi.belge_no == bn)
            )
        self.assertEqual(int(n or 0), 0)

    def test_ui_dugme_etiketleri(self):
        import tkinter as tk
        import app as app_mod

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch.object(app_mod.CariVirmanDialog, "grab_set"), patch.object(
            app_mod.messagebox, "showerror"
        ):
            d = app_mod.CariVirmanDialog(root)
            if d.winfo_exists():
                metinler = []
                for w in d.winfo_children():
                    self._topla_btn(w, metinler)
                self.assertIn("Fişi Kaydet", metinler)
                self.assertIn("İptal", metinler)
                self.assertNotIn("Fişi Kalıcı Sil", metinler)
                d.destroy()

        k, _ = CariService.virman_yap(self.m1, self.t1, TARIH, Decimal("10"), "ui")
        with patch.object(app_mod.CariVirmanDialog, "grab_set"):
            d = app_mod.CariVirmanDialog(root, belge_no=k.belge_no)
            if d.winfo_exists():
                metinler = []
                for w in d.winfo_children():
                    self._topla_btn(w, metinler)
                self.assertIn("Değişiklikleri Kaydet", metinler)
                self.assertIn("Vazgeç", metinler)
                self.assertIn("Fişi Kalıcı Sil", metinler)
                d.destroy()

        r = KkCekimiService.kaydet(self.m1, self.t1, TARIH, Decimal("10"), "X", 1)
        with patch.object(app_mod.KkCekimiDialog, "grab_set"):
            d = app_mod.KkCekimiDialog(root, belge_no=r["belge_no"])
            if d.winfo_exists():
                metinler = []
                for w in d.winfo_children():
                    self._topla_btn(w, metinler)
                self.assertIn("Değişiklikleri Kaydet", metinler)
                self.assertIn("Fişi Kalıcı Sil", metinler)
                d.destroy()

    @staticmethod
    def _topla_btn(w, hedef: list):
        try:
            if w.winfo_class() in ("TButton", "Button"):
                hedef.append(w.cget("text"))
        except Exception:
            pass
        for c in w.winfo_children():
            CariFisDuzenleKaliciSilTest._topla_btn(c, hedef)


if __name__ == "__main__":
    unittest.main()
