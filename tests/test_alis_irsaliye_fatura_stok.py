"""İrsaliye fiili teslimde stoğa girer; fatura ikinci giriş üretmez.

Kabul:
1) İrsaliye kaydı İRSALİYE GİRİŞ üretir
2) Bağlı fatura stoğu ikinci kez artırmaz
3) Aynı fatura yeniden kaydedilince miktar ikiye katlanmaz

Çalıştırma: python tests/test_alis_irsaliye_fatura_stok.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from database.database import Base, _aktif_engine_bagla, company_db, get_session
from database.models.cari import Cari
from database.models.donem import Donem
from database.models.firma import Firma
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu
from database.session_manager import oturum


def _sqlite_pragma(dbapi_connection, _connection_record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class AlisIrsaliyeFaturaStokTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_alis_stok.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _sqlite_pragma)

        import database.models.cari  # noqa: F401
        import database.models.kart_turu  # noqa: F401
        import database.models.stok  # noqa: F401
        import database.models.firma  # noqa: F401
        import database.models.donem  # noqa: F401
        import database.models.alis_faturasi  # noqa: F401
        import database.models.alis_iade_faturasi  # noqa: F401
        import database.models.alis_irsaliyesi  # noqa: F401
        import database.models.alis_siparisi  # noqa: F401
        import database.models.alis_masraf  # noqa: F401
        import database.models.finans  # noqa: F401
        import database.models.satis_faturasi  # noqa: F401
        import database.models.satis_iade_faturasi  # noqa: F401
        import database.models.satis_irsaliyesi  # noqa: F401
        import database.models.satis_siparisi  # noqa: F401
        import database.models.hizli_satis  # noqa: F401

        Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

        with Session() as s:
            firma = Firma(firma_kodu="ALS", unvan="Alis Stok Test", aktif=True)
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
            s.add(
                StokKarti(
                    stok_kodu="U001",
                    stok_adi="Test Ürün",
                    birim="Adet",
                    aktif=True,
                    is_deleted=False,
                    minimum_stok=Decimal("10"),
                )
            )
            s.add(
                Cari(
                    cari_kodu="T001",
                    unvan="Test Tedarikçi",
                    cari_turu="Tedarikçi",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="M001",
                    unvan="Test Müşteri",
                    cari_turu="Müşteri",
                    aktif=True,
                )
            )
            s.commit()

        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 99
        company_db._db_path = self.db_path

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
            firma_kodu="ALS",
            firma_unvan="Alis Stok Test",
            firma_uid="als-test",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            if d:
                oturum.set_period(d.id, d.donem_adi)
            self.cari_id = s.scalar(select(Cari.id).where(Cari.cari_kodu == "T001"))
            self.musteri_id = s.scalar(select(Cari.id).where(Cari.cari_kodu == "M001"))

        self._muhasebe_patch = patch(
            "database.muhasebe_entegrasyon.muhasebe_hook",
            lambda *_a, **_k: None,
        )
        self._muhasebe_patch.start()

    def tearDown(self):
        self._muhasebe_patch.stop()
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

    def _hareket_sayisi(self, tur: str | None = None) -> int:
        with get_session() as session:
            q = select(func.count()).select_from(StokHareketi)
            if tur:
                q = q.where(StokHareketi.hareket_turu == tur)
            return int(session.scalar(q) or 0)

    def _lot_miktar(self) -> Decimal:
        with get_session() as session:
            toplam = session.scalar(
                select(func.coalesce(func.sum(StokLotu.kalan_miktar), 0))
            )
            return Decimal(str(toplam or 0))

    def _irsaliye(self, miktar, fiyat=None, tarih=None):
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService

        satir = {
            "urun_kodu": "U001",
            "urun_adi": "Test Ürün",
            "miktar": Decimal(str(miktar)),
            "birim": "Adet",
            "iskonto_orani": Decimal("0"),
            "kdv_orani": Decimal("20"),
        }
        if fiyat is None:
            satir["birim_fiyat"] = None
            satir["fiyat_bekleniyor"] = True
        else:
            satir["birim_fiyat"] = Decimal(str(fiyat))
        return AlisIrsaliyesiService.kaydet(
            {"irsaliye_tarihi": tarih or date(2026, 3, 1), "cari_id": self.cari_id, "aciklama": None},
            [satir],
        )

    def _fatura(self, irs, miktar, fiyat, fatura_id=None, row_version=None, ted_no=None):
        from database.alis_faturasi_service import AlisFaturasiService
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService

        kaynak = AlisIrsaliyesiService.getir(int(irs.id)).satirlar[0]
        veri = {
            "fatura_tarihi": date(2026, 3, 2),
            "vade_tarihi": date(2026, 3, 2),
            "cari_id": self.cari_id,
            "irsaliye_id": int(irs.id),
            "depo": "ANA DEPO",
            "odeme_tutari": Decimal("0"),
            "tedarikci_fatura_no": ted_no,
        }
        if row_version is not None:
            veri["row_version"] = row_version
        return AlisFaturasiService.kaydet(
            veri,
            [{
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "miktar": Decimal(str(miktar)),
                "birim": "Adet",
                "birim_fiyat": Decimal(str(fiyat)),
                "iskonto_orani": Decimal("0"),
                "kdv_orani": Decimal("20"),
                "irsaliye_satiri_id": kaynak.id,
            }],
            fatura_id=fatura_id,
        )

    def test_fiyatsiz_irsaliye_stok_ve_tekrar_kayit(self):
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService
        from database.models.alis_irsaliyesi import AlisIrsaliyesiSatiri

        irs = self._irsaliye(10)
        self.assertEqual(self._hareket_sayisi("İRSALİYE GİRİŞ"), 1)
        self.assertEqual(self._lot_miktar(), Decimal("10"))
        with get_session() as session:
            satir = session.scalar(select(AlisIrsaliyesiSatiri))
            self.assertTrue(satir.fiyat_bekleniyor)
            lot = session.scalar(select(StokLotu))
            self.assertTrue(lot.maliyet_bekleniyor)
            self.assertEqual(Decimal(str(lot.birim_maliyet)), Decimal("0"))

        yeniden = AlisIrsaliyesiService.getir(int(irs.id))
        AlisIrsaliyesiService.kaydet(
            {
                "irsaliye_tarihi": date(2026, 3, 1),
                "cari_id": self.cari_id,
                "row_version": int(yeniden.row_version or 1),
            },
            [{
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "miktar": Decimal("10"),
                "birim": "Adet",
                "birim_fiyat": None,
                "fiyat_bekleniyor": True,
                "iskonto_orani": Decimal("0"),
                "kdv_orani": Decimal("20"),
            }],
            irsaliye_id=int(irs.id),
        )
        self.assertEqual(self._lot_miktar(), Decimal("10"))
        self.assertEqual(self._hareket_sayisi("İRSALİYE GİRİŞ"), 1)

    def test_bagli_fatura_ikinci_giris_yok_ve_maliyet(self):
        from database.alis_faturasi_service import AlisFaturasiService

        irs = self._irsaliye(10, fiyat=80)
        fatura = self._fatura(irs, 10, 120, ted_no="TF-M")
        self.assertEqual(self._hareket_sayisi("FATURA GİRİŞ"), 0)
        self.assertEqual(self._hareket_sayisi("İRSALİYE GİRİŞ"), 1)
        self.assertEqual(self._lot_miktar(), Decimal("10"))
        with get_session() as session:
            lot = session.scalar(select(StokLotu))
            self.assertEqual(Decimal(str(lot.birim_maliyet)), Decimal("120.0000"))
            self.assertFalse(lot.maliyet_bekleniyor)

        AlisFaturasiService.kaydet(
            {
                "fatura_tarihi": date(2026, 3, 2),
                "vade_tarihi": date(2026, 3, 2),
                "cari_id": self.cari_id,
                "irsaliye_id": int(irs.id),
                "depo": "ANA DEPO",
                "odeme_tutari": Decimal("0"),
                "tedarikci_fatura_no": "TF-M",
                "row_version": int(getattr(fatura, "row_version", 1) or 1),
            },
            [{
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "miktar": Decimal("10"),
                "birim": "Adet",
                "birim_fiyat": Decimal("120"),
                "iskonto_orani": Decimal("0"),
                "kdv_orani": Decimal("20"),
                "irsaliye_satiri_id": __import__("database.alis_irsaliyesi_service", fromlist=["AlisIrsaliyesiService"]).AlisIrsaliyesiService.getir(int(irs.id)).satirlar[0].id,
            }],
            fatura_id=fatura.id,
        )
        self.assertEqual(self._lot_miktar(), Decimal("10"))

    def test_kismi_fatura_dort_arti_alti(self):
        irs = self._irsaliye(10)
        self._fatura(irs, 4, 50, ted_no="K-1")
        self.assertEqual(self._lot_miktar(), Decimal("10"))
        with get_session() as session:
            lotlar = list(session.scalars(select(StokLotu).order_by(StokLotu.id)).all())
            kesin = [l for l in lotlar if not l.maliyet_bekleniyor]
            bekleyen = [l for l in lotlar if l.maliyet_bekleniyor]
            self.assertEqual(sum((Decimal(str(l.kalan_miktar)) for l in kesin), Decimal("0")), Decimal("4"))
            self.assertEqual(Decimal(str(kesin[0].birim_maliyet)), Decimal("50.0000"))
            self.assertEqual(sum((Decimal(str(l.kalan_miktar)) for l in bekleyen), Decimal("0")), Decimal("6"))
        self._fatura(irs, 6, 70, ted_no="K-2")
        self.assertEqual(self._lot_miktar(), Decimal("10"))
        self.assertEqual(self._hareket_sayisi("FATURA GİRİŞ"), 0)
        with get_session() as session:
            maliyetler = sorted(Decimal(str(l.birim_maliyet)) for l in session.scalars(select(StokLotu)).all())
            self.assertEqual(maliyetler, [Decimal("50.0000"), Decimal("70.0000")])
            self.assertFalse(any(l.maliyet_bekleniyor for l in session.scalars(select(StokLotu)).all()))

    def test_fatura_iptali_miktari_korur(self):
        from database.alis_faturasi_service import AlisFaturasiService

        irs = self._irsaliye(10, fiyat=40)
        fatura = self._fatura(irs, 10, 90, ted_no="IP-1")
        AlisFaturasiService.iptal_et(fatura.id)
        self.assertEqual(self._lot_miktar(), Decimal("10"))
        with get_session() as session:
            lot = session.scalar(select(StokLotu))
            self.assertEqual(Decimal(str(lot.birim_maliyet)), Decimal("40.0000"))

    def test_tuketilmis_stok_maliyeti_faturayla_duzelir(self):
        from database.stok_service import StokService

        irs = self._irsaliye(10)
        with get_session() as session:
            cikis = StokService.fatura_cikisi(
                session, "SF-TEST", date(2026, 3, 3), "U001", "ANA DEPO", Decimal("3")
            )
            self.assertTrue(cikis["maliyet_belirsiz"])
        self._fatura(irs, 10, 60, ted_no="TK-1")
        self.assertEqual(self._lot_miktar(), Decimal("7"))
        with get_session() as session:
            hareket = session.scalar(select(StokHareketi).where(StokHareketi.hareket_turu == "FATURA ÇIKIŞ"))
            self.assertEqual(Decimal(str(hareket.birim_maliyet)), Decimal("60.0000"))
            lot = session.scalar(select(StokLotu).where(StokLotu.kalan_miktar > 0))
            self.assertEqual(Decimal(str(lot.birim_maliyet)), Decimal("60.0000"))
            self.assertFalse(lot.maliyet_bekleniyor)

    def test_irsaliye_stok_artirmaz_fatura_tek_hareket(self):
        """Eski ad: bağlı faturada ikinci stok girişi olmaz."""
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService
        from database.alis_faturasi_service import AlisFaturasiService

        irs = AlisIrsaliyesiService.kaydet(
            {
                "irsaliye_tarihi": date(2026, 3, 1),
                "cari_id": self.cari_id,
                "aciklama": None,
            },
            [
                {
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": Decimal("5"),
                    "birim": "Adet",
                    "birim_fiyat": Decimal("100"),
                    "iskonto_orani": Decimal("0"),
                    "kdv_orani": Decimal("20"),
                }
            ],
        )
        self.assertEqual(self._hareket_sayisi("İRSALİYE GİRİŞ"), 1)
        self.assertEqual(self._lot_miktar(), Decimal("5"))

        irs_id = int(irs.id)
        irs_yeniden = AlisIrsaliyesiService.getir(irs_id)
        self.assertIsNotNone(irs_yeniden)
        satir = irs_yeniden.satirlar[0]

        fatura = AlisFaturasiService.kaydet(
            {
                "fatura_tarihi": date(2026, 3, 2),
                "vade_tarihi": date(2026, 3, 2),
                "cari_id": self.cari_id,
                "irsaliye_id": irs_id,
                "depo": "ANA DEPO",
                "odeme_tutari": Decimal("0"),
            },
            [
                {
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": Decimal("5"),
                    "birim": "Adet",
                    "birim_fiyat": Decimal("100"),
                    "iskonto_orani": Decimal("0"),
                    "kdv_orani": Decimal("20"),
                    "irsaliye_satiri_id": satir.id,
                    "lot_no": "LOT-TEST",
                }
            ],
        )
        self.assertEqual(self._hareket_sayisi("FATURA GİRİŞ"), 0)
        self.assertEqual(self._lot_miktar(), Decimal("5"))

        # Aynı faturayı yeniden kaydet → hâlâ tek lot miktarı 5
        AlisFaturasiService.kaydet(
            {
                "fatura_tarihi": date(2026, 3, 2),
                "vade_tarihi": date(2026, 3, 2),
                "cari_id": self.cari_id,
                "irsaliye_id": irs_id,
                "depo": "ANA DEPO",
                "odeme_tutari": Decimal("0"),
                "row_version": int(getattr(fatura, "row_version", 1) or 1),
            },
            [
                {
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": Decimal("5"),
                    "birim": "Adet",
                    "birim_fiyat": Decimal("100"),
                    "iskonto_orani": Decimal("0"),
                    "kdv_orani": Decimal("20"),
                    "irsaliye_satiri_id": satir.id,
                    "lot_no": "LOT-TEST",
                }
            ],
            fatura_id=fatura.id,
        )
        self.assertEqual(self._hareket_sayisi("FATURA GİRİŞ"), 0)
        self.assertEqual(self._lot_miktar(), Decimal("5"))

    def test_iptal_stogu_bir_kez_geri_alir(self):
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService
        from database.stok_service import StokService

        irs = self._irsaliye(10)
        self.assertEqual(self._lot_miktar(), Decimal("10"))
        acilan = AlisIrsaliyesiService.getir(int(irs.id))
        self.assertEqual(acilan.giris_depo, "ANA DEPO")
        hareket = None
        with get_session() as session:
            hareket = session.scalar(select(StokHareketi).where(StokHareketi.hareket_turu == "İRSALİYE GİRİŞ"))
        self.assertEqual(StokService.belge_bul(hareket.belge_no, "İRSALİYE GİRİŞ"), ("alis_irsaliye", int(irs.id)))
        AlisIrsaliyesiService.iptal_et(int(irs.id))
        self.assertEqual(self._lot_miktar(), Decimal("0"))
        self.assertEqual(self._hareket_sayisi("İRSALİYE GİRİŞ"), 0)
        iptal = AlisIrsaliyesiService.getir(int(irs.id))
        self.assertEqual(iptal.durum, "İPTAL")
        self.assertFalse(iptal.satirlar[0].stok_girildi)
        AlisIrsaliyesiService.iptal_et(int(irs.id))
        self.assertEqual(self._lot_miktar(), Decimal("0"))

    def test_tuketilmis_irsaliye_iptali_belgeyi_soyler(self):
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService
        from database.stok_service import StokService

        irs = self._irsaliye(10, fiyat=20)
        with get_session() as session:
            StokService.fatura_cikisi(session, "SF-ENGEL", date(2026, 3, 3), "U001", "ANA DEPO", Decimal("4"))
        with self.assertRaises(ValueError) as ctx:
            AlisIrsaliyesiService.iptal_et(int(irs.id))
        self.assertIn("SF-ENGEL", str(ctx.exception))
        self.assertEqual(self._lot_miktar(), Decimal("6"))
        self.assertEqual(AlisIrsaliyesiService.getir(int(irs.id)).durum, "AÇIK")

    def test_masraf_fifo_lot_maliyetine_yansir(self):
        from database.alis_faturasi_service import AlisFaturasiService
        from database.alis_masraf_service import AlisMasrafService

        fatura = AlisFaturasiService.kaydet(
            {
                "fatura_tarihi": date(2026, 4, 1),
                "vade_tarihi": date(2026, 4, 1),
                "cari_id": self.cari_id,
                "depo": "ANA DEPO",
                "odeme_tutari": Decimal("0"),
            },
            [
                {
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": Decimal("10"),
                    "birim": "Adet",
                    "birim_fiyat": Decimal("50"),
                    "iskonto_orani": Decimal("0"),
                    "kdv_orani": Decimal("20"),
                    "lot_no": "LOT-M",
                }
            ],
        )
        with get_session() as session:
            lot = session.scalar(select(StokLotu).where(StokLotu.lot_no.like("LOT-M%")))
            self.assertIsNotNone(lot)
            onceki = Decimal(str(lot.birim_maliyet))

        AlisMasrafService.kaydet_ve_dagit(
            fatura.id,
            "NAKLİYE",
            Decimal("100"),
            yontem="MIKTAR",
            maliyete_dahil=True,
        )
        with get_session() as session:
            lot = session.scalar(select(StokLotu).where(StokLotu.lot_no.like("LOT-M%")))
            # 100 / 10 = 10 ek birim maliyet
            self.assertEqual(Decimal(str(lot.birim_maliyet)), onceki + Decimal("10"))

    def test_optimistic_locking_siparis(self):
        from database.alis_siparisi_service import AlisSiparisiService

        siparis = AlisSiparisiService.kaydet(
            {
                "siparis_tarihi": date(2026, 5, 1),
                "termin_tarihi": date(2026, 5, 10),
                "cari_id": self.cari_id,
            },
            [
                {
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": Decimal("2"),
                    "birim": "Adet",
                    "birim_alis_fiyati": Decimal("10"),
                    "iskonto_orani": Decimal("0"),
                    "kdv_orani": Decimal("20"),
                }
            ],
            [],
        )
        # Eşzamanlı eski versiyonla kaydet → hata
        with self.assertRaises(ValueError) as ctx:
            AlisSiparisiService.kaydet(
                {
                    "siparis_tarihi": date(2026, 5, 1),
                    "termin_tarihi": date(2026, 5, 10),
                    "cari_id": self.cari_id,
                    "row_version": 0,  # eski
                },
                [
                    {
                        "urun_kodu": "U001",
                        "urun_adi": "Test Ürün",
                        "miktar": Decimal("3"),
                        "birim": "Adet",
                        "birim_alis_fiyati": Decimal("10"),
                        "iskonto_orani": Decimal("0"),
                        "kdv_orani": Decimal("20"),
                    }
                ],
                [],
                siparis_id=siparis.id,
            )
        self.assertIn("değiştirilmiş", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
