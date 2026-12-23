"""Alış faturası kaynak buton sayımı — izole SQLite, yazma yalnız test verisi."""

from __future__ import annotations

import sys
import tempfile
import time
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

import importlib
import pkgutil

import database.models

for _m in pkgutil.iter_modules(database.models.__path__):
    importlib.import_module(f"database.models.{_m.name}")

from database.alis_kaynak_sayim_service import (
    alis_getirilebilir_irsaliye_adedi,
    alis_getirilebilir_siparis_adedi,
    alis_kaynak_belge_sayilari,
)
from database.cari_bekleyen_siparis_service import cari_bekleyen_siparisleri
from database.database import Base, _aktif_engine_bagla, company_db
from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
from database.models.alis_siparisi import AlisSiparisi, AlisSiparisiSatiri
from database.models.cari import Cari
from database.models.donem import Donem
from database.models.firma import Firma
from database.models.satis_siparisi import SatisSiparisi, SatisSiparisiSatiri
from database.models.stok import Depo
from database.session_manager import oturum
from alis_kaynak_buton import kaynak_buton_metni

GUN = date(2026, 12, 22)


def _pragma(dbapi_connection, _connection_record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class AlisKaynakButonSayimTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        path = Path(self._tmpdir.name) / "alis_kaynak.db"
        self.db_path = path
        eng = create_engine(
            f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False}
        )
        event.listen(eng, "connect", _pragma)
        Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="AKS", unvan="Kaynak Sayım", aktif=True)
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
            s.add(Depo(ad="ANA DEPO", aktif=True))
            t1 = Cari(cari_kodu="T001", unvan="Tedarikçi Belgeli", cari_turu="Tedarikçi", aktif=True)
            t2 = Cari(cari_kodu="T002", unvan="Tedarikçi Boş", cari_turu="Tedarikçi", aktif=True)
            t3 = Cari(cari_kodu="T003", unvan="Tedarikçi Yalnız İrsaliye", cari_turu="Tedarikçi", aktif=True)
            s.add_all([t1, t2, t3])
            s.commit()
            self.t1 = int(t1.id)
            self.t2 = int(t2.id)
            self.t3 = int(t3.id)
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 77
        company_db._db_path = path
        oturum.set_user(
            user_id=1,
            kullanici_adi="test",
            ad_soyad="Test",
            role_kod="YONETICI",
            role_ad="YONETICI",
            permissions=set(),
        )
        oturum.set_company(
            company_id=77,
            firma_kodu="AKS",
            firma_unvan="Kaynak Sayım",
            firma_uid="aks",
            db_path=str(path),
        )
        with Session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)
        self._eng = eng
        self._Session = Session

    def tearDown(self):
        try:
            company_db.close()
        except Exception:
            pass
        company_db._engine = None
        company_db._session_factory = None
        try:
            oturum.clear()
        except Exception:
            pass
        try:
            self._eng.dispose()
        except Exception:
            pass
        try:
            self._tmpdir.cleanup()
        except Exception:
            pass

    def _siparis(self, cari_id, no, satirlar, *, durum="AÇIK", faturalanan=None):
        with self._Session() as s:
            sip = AlisSiparisi(
                siparis_no=no,
                siparis_tarihi=GUN,
                termin_tarihi=GUN,
                cari_id=cari_id,
                durum=durum,
            )
            s.add(sip)
            s.flush()
            for i, miktar in enumerate(satirlar, start=1):
                fat = Decimal("0")
                if faturalanan is not None:
                    fat = Decimal(str(faturalanan[i - 1]))
                s.add(
                    AlisSiparisiSatiri(
                        siparis_id=sip.id,
                        urun_kodu=f"U{i}",
                        urun_adi=f"Ürün {i}",
                        miktar=Decimal(str(miktar)),
                        birim="Adet",
                        birim_alis_fiyati=Decimal("10"),
                        faturalanan_miktar=fat,
                    )
                )
            s.commit()
            return int(sip.id)

    def _irsaliye(self, cari_id, no, satirlar, *, durum="AÇIK", faturalanan=None):
        with self._Session() as s:
            irs = AlisIrsaliyesi(
                irsaliye_no=no,
                irsaliye_tarihi=GUN,
                cari_id=cari_id,
                durum=durum,
            )
            s.add(irs)
            s.flush()
            for i, miktar in enumerate(satirlar, start=1):
                fat = Decimal("0")
                if faturalanan is not None:
                    fat = Decimal(str(faturalanan[i - 1]))
                s.add(
                    AlisIrsaliyesiSatiri(
                        irsaliye_id=irs.id,
                        urun_kodu=f"U{i}",
                        urun_adi=f"Ürün {i}",
                        miktar=Decimal(str(miktar)),
                        birim="Adet",
                        birim_fiyat=Decimal("10"),
                        faturalanan_miktar=fat,
                    )
                )
            s.commit()
            return int(irs.id)

    def _liste_irsaliye_adedi(self, cari_id: int) -> int:
        from database.alis_faturasi_service import AlisFaturasiService

        adet = 0
        for ir in AlisFaturasiService.acik_irsaliyeler(cari_id=cari_id):
            kalan = False
            for satir in ir.satirlar or []:
                if Decimal(str(satir.miktar or 0)) - Decimal(str(satir.faturalanan_miktar or 0)) > 0:
                    kalan = True
                    break
            if kalan:
                adet += 1
        return adet

    def _liste_siparis_adedi(self, cari_id: int) -> int:
        data = cari_bekleyen_siparisleri(cari_id, yon="alis")
        return len([k for k in data.get("kayitlar") or [] if k.get("acik")])

    def test_bos_ve_belgeli_tedarikci(self):
        self._siparis(self.t1, "AS-1", [5, 3])
        self._irsaliye(self.t1, "AI-1", [2, 2])
        self.assertEqual(alis_kaynak_belge_sayilari(self.t1), {"irsaliye": 1, "siparis": 1})
        self.assertEqual(alis_kaynak_belge_sayilari(self.t2), {"irsaliye": 0, "siparis": 0})

    def test_yalniz_bir_tur_ve_cok_satir_bir_kez(self):
        self._irsaliye(self.t3, "AI-3", [4, 6, 1])
        self.assertEqual(alis_getirilebilir_irsaliye_adedi(self.t3), 1)
        self.assertEqual(alis_getirilebilir_siparis_adedi(self.t3), 0)
        self._siparis(self.t1, "AS-COK", [1, 1, 1])
        self.assertEqual(alis_getirilebilir_siparis_adedi(self.t1), 1)
        self.assertEqual(alis_getirilebilir_irsaliye_adedi(self.t1), 0)

    def test_kismen_faturalanan_bir_kez_tamami_sayilmaz(self):
        self._siparis(self.t1, "AS-KISMI", [10, 4], faturalanan=[10, 1])
        self._irsaliye(self.t1, "AI-KISMI", [8], durum="KISMİ FATURALANDI", faturalanan=[3])
        self._siparis(self.t1, "AS-BITTI", [2], durum="FATURALI", faturalanan=[2])
        self._irsaliye(self.t1, "AI-BITTI", [2], durum="FATURALANDI", faturalanan=[2])
        self._siparis(self.t1, "AS-IPTAL", [5], durum="İPTAL")
        self._irsaliye(self.t1, "AI-IPTAL", [5], durum="İPTAL")
        self._siparis(self.t1, "AS-TASLAK", [5], durum="TASLAK")
        self.assertEqual(alis_getirilebilir_siparis_adedi(self.t1), 1)
        self.assertEqual(alis_getirilebilir_irsaliye_adedi(self.t1), 1)

    def test_satis_siparisi_sayilmaz_ve_listeyle_ayni(self):
        self._siparis(self.t1, "AS-OK", [3])
        self._irsaliye(self.t1, "AI-OK", [3])
        with self._Session() as s:
            satis = SatisSiparisi(
                siparis_no="SS-1",
                siparis_tarihi=GUN,
                termin_tarihi=GUN,
                cari_id=self.t1,
                maliyet_yontemi="FIFO",
                durum="AÇIK",
            )
            s.add(satis)
            s.flush()
            s.add(
                SatisSiparisiSatiri(
                    siparis_id=satis.id,
                    urun_kodu="U1",
                    urun_adi="Ürün 1",
                    miktar=Decimal("9"),
                    birim="Adet",
                    birim_satis_fiyati=Decimal("12"),
                )
            )
            s.commit()
        self.assertEqual(alis_getirilebilir_siparis_adedi(self.t1), 1)
        self.assertEqual(alis_getirilebilir_siparis_adedi(self.t1), self._liste_siparis_adedi(self.t1))
        self.assertEqual(alis_getirilebilir_irsaliye_adedi(self.t1), self._liste_irsaliye_adedi(self.t1))

    def test_buton_metni_eski_sayi_ve_hata(self):
        self.assertEqual(
            kaynak_buton_metni("İrsaliyeden Getir", "Alt+I", durum="yok"),
            "İrsaliyeden Getir (Alt+I)",
        )
        self.assertEqual(
            kaynak_buton_metni("Siparişten Getir", "Alt+S", durum="sayiliyor"),
            "Siparişten Getir (…) (Alt+S)",
        )
        self.assertEqual(
            kaynak_buton_metni("İrsaliyeden Getir", "Alt+I", durum="hata"),
            "İrsaliyeden Getir (?) (Alt+I)",
        )
        self.assertNotIn("(0)", kaynak_buton_metni("İrsaliyeden Getir", "Alt+I", durum="hata"))
        self.assertEqual(
            kaynak_buton_metni("Siparişten Getir", "Alt+S", durum="hazir", adet=4),
            "Siparişten Getir (4) (Alt+S)",
        )

    def _bekle(self, dlg, kosul, sure=4.0):
        bitis = time.time() + sure
        while time.time() < bitis:
            dlg.update()
            if kosul():
                return True
            time.sleep(0.05)
        return False

    def test_ekran_tedarikci_degisimi_ve_sorgu_hatasi(self):
        self._siparis(self.t1, "AS-UI", [2, 2])
        self._irsaliye(self.t1, "AI-UI", [1])
        from alis_ui import AlisFaturasiDialog
        from database.alis_faturasi_service import AlisFaturasiService

        t1 = next(c for c in AlisFaturasiService.aktif_tedarikcileri() if int(c.id) == self.t1)
        t2 = next(c for c in AlisFaturasiService.aktif_tedarikcileri() if int(c.id) == self.t2)
        root = tk.Tk()
        root.withdraw()
        dlg = None
        try:
            dlg = AlisFaturasiDialog(root, cari=t1)
            self.assertTrue(
                self._bekle(
                    dlg,
                    lambda: "(1)" in dlg._alis_siparis_getir_btn.cget("text")
                    and "(1)" in dlg._alis_irsaliye_getir_btn.cget("text"),
                ),
                dlg._alis_siparis_getir_btn.cget("text"),
            )
            self.assertEqual(str(dlg._alis_irsaliye_getir_btn.cget("style")), "AlisIrsaliyeBekleyen.TButton")
            self.assertEqual(str(dlg._alis_siparis_getir_btn.cget("style")), "AlisSiparisBekleyen.TButton")
            dlg._tedarikci_sec(t2)
            self.assertTrue(
                self._bekle(
                    dlg,
                    lambda: "(0)" in dlg._alis_siparis_getir_btn.cget("text")
                    and "(0)" in dlg._alis_irsaliye_getir_btn.cget("text"),
                ),
                dlg._alis_siparis_getir_btn.cget("text"),
            )
            self.assertNotIn("(1)", dlg._alis_siparis_getir_btn.cget("text"))
            self.assertEqual(str(dlg._alis_siparis_getir_btn.cget("style")), "AlisKaynakNotr.TButton")

            def _patlat(_cari_id):
                raise RuntimeError("sayim yok")

            with patch(
                "database.alis_kaynak_sayim_service.alis_getirilebilir_irsaliye_adedi",
                side_effect=_patlat,
            ), patch(
                "database.alis_kaynak_sayim_service.alis_getirilebilir_siparis_adedi",
                side_effect=_patlat,
            ):
                dlg._tedarikci_sec(t1)
                self.assertTrue(
                    self._bekle(
                        dlg,
                        lambda: "(?)" in dlg._alis_siparis_getir_btn.cget("text")
                        and "(?)" in dlg._alis_irsaliye_getir_btn.cget("text"),
                    ),
                    dlg._alis_siparis_getir_btn.cget("text"),
                )
                self.assertNotIn("(0)", dlg._alis_siparis_getir_btn.cget("text"))
                self.assertIn("alınamadı", dlg._alis_kaynak_aciklama.cget("text"))
        finally:
            if dlg is not None:
                try:
                    dlg.destroy()
                except tk.TclError:
                    pass
            root.destroy()
