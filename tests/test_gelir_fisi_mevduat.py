"""Mevduat/KMH gelir fişi — izole sqlite, canlı hesaba yazmaz."""

from __future__ import annotations

import importlib
import pkgutil
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.database import Base, _aktif_engine_bagla, company_db
from database.finans_service import FinansService
from database.gelir_fisi_service import (
    FAIZ_GELIRI,
    KOMISYON_DUZELTME,
    GelirFisiService,
)
from database.gider_rapor_service import GiderRaporService
from database.models.cari import CariIslem
from database.models.donem import Donem
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi, GelirFisi, GelirFisiGecmisi, GiderFisi
from database.models.firma import Firma
from database.models.hizmet import HizmetHareketi, HizmetKarti
from database.models.sube import Sube
from database.session_manager import oturum


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class GelirFisiMevduatTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "gelir_fis.db"
        self.engine = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(self.engine, "connect", _pragma)
        import database.models as modeller

        for bilgi in pkgutil.iter_modules(modeller.__path__):
            importlib.import_module(f"database.models.{bilgi.name}")
        Base.metadata.create_all(self.engine)
        Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="GF", unvan="Gelir Fiş Test", aktif=True)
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
            kart = BankaKarti(banka_adi="Enpara", aktif=True, kmh_limiti=Decimal("1000"))
            s.add(kart)
            s.flush()
            kmh = FinansHesabi(
                hesap_adi="Enpara KMH",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("0"),
            )
            borc = FinansHesabi(
                hesap_adi="Enpara Eksi KMH",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("-500"),
            )
            usd = FinansHesabi(
                hesap_adi="Enpara USD",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=kart.id,
                aktif=True,
                para_birimi="USD",
                acilis_bakiyesi=Decimal("0"),
            )
            s.add_all([kmh, usd, borc])
            s.flush()
            self.kmh_id = int(kmh.id)
            self.usd_id = int(usd.id)
            self.borc_id = int(borc.id)
            self.kart_id = int(kart.id)
            gelir = HizmetKarti(hizmet_kodu="GLR-01", hizmet_adi="Banka Faiz Geliri", hizmet_turu="GELIR", aktif=True)
            gider = HizmetKarti(
                hizmet_kodu="FMZ-01",
                hizmet_adi="Banka Komisyon",
                hizmet_turu="GIDER",
                gider_sinifi="FINANS_MALI",
                aktif=True,
            )
            kesinti = HizmetKarti(
                hizmet_kodu="FMZ-02",
                hizmet_adi="Stopaj",
                hizmet_turu="GIDER",
                gider_sinifi="FINANS_MALI",
                aktif=True,
            )
            s.add_all([gelir, gider, kesinti])
            s.flush()
            self.gelir_id = int(gelir.id)
            self.gider_id = int(gider.id)
            self.kesinti_id = int(kesinti.id)
            s.add(
                GiderFisi(
                    belge_no="GDF-2026-0099",
                    tarih=date(2026, 11, 1),
                    gider_turu="HIZMET",
                    tutar=Decimal("100.00"),
                    finans_hesap_id=self.kmh_id,
                    hizmet_id=self.gider_id,
                    durum="AÇIK",
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=self.kmh_id,
                    tarih=date(2026, 11, 1),
                    hareket_turu="BANKA GİRİŞ",
                    belge_no="PVA-2026-0099",
                    tutar=Decimal("1000.00"),
                    aciklama="aktarım net",
                )
            )
            s.commit()
            donem = s.scalar(select(Donem).limit(1))
            self.donem_id = int(donem.id)
        _aktif_engine_bagla(self.engine)
        company_db._engine = self.engine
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
            permissions=set(),
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="GF",
            firma_unvan="Gelir Fiş Test",
            firma_uid="gf",
            db_path=str(self.db_path),
        )
        oturum.set_period(self.donem_id, "2026")

    def tearDown(self):
        try:
            company_db.close()
        except Exception:
            pass
        self.engine.dispose()
        self._tmpdir.cleanup()

    def _faiz(self, **ek):
        veri = {
            "tarih": date(2026, 12, 1),
            "islem_turu": FAIZ_GELIRI,
            "finans_hesap_id": self.borc_id,
            "hizmet_id": self.gelir_id,
            "tutar": Decimal("200.00"),
            "istek_anahtari": "faiz-1",
        }
        veri.update(ek)
        return GelirFisiService.kaydet(veri)

    def test_varsayilan_tutar_yok(self):
        self.assertIsNone(GelirFisiService.VARSAYILAN_TUTAR)
        kaynak = (ROOT / "database" / "gelir_fisi_service.py").read_text(encoding="utf-8")
        self.assertNotIn("Decimal(\"497", kaynak)
        self.assertNotIn("tutar=Decimal(\"497", kaynak)
        with self.assertRaises(ValueError):
            GelirFisiService.kaydet(
                {
                    "tarih": date(2026, 12, 1),
                    "islem_turu": FAIZ_GELIRI,
                    "finans_hesap_id": self.kmh_id,
                    "hizmet_id": self.gelir_id,
                    "tutar": None,
                    "istek_anahtari": "bos",
                }
            )

    def test_faiz_kmh_tek_giris_cari_yok(self):
        on = GelirFisiService.bakiye_onizleme(self.borc_id, Decimal("200"))
        self.assertEqual(on["mevcut"], Decimal("-500.00"))
        self.assertEqual(on["sonraki"], Decimal("-300.00"))
        self.assertEqual(on["limit"], Decimal("1000"))
        fis = self._faiz()
        self.assertTrue(fis.belge_no.startswith("GLF-"))
        hesap = FinansService.hesap_getir(self.borc_id)
        self.assertEqual(FinansService.isletme_bakiyesi(hesap), Decimal("-300.00"))
        self.assertEqual(FinansService.kmh_limiti(hesap), Decimal("1000"))
        hareketler = [h for h in FinansService.mevduat_hareketleri(self.borc_id, limit=0) if h["hareket_turu"] == "GELİR FİŞİ"]
        self.assertEqual(len(hareketler), 1)
        self.assertEqual(hareketler[0]["giris"], Decimal("200.00"))
        self.assertEqual(hareketler[0]["cikis"], Decimal("0"))
        self.assertEqual(hareketler[0]["belge_no"], fis.belge_no)
        with company_db.get_session() as s:
            cari_n = s.scalar(select(func.count()).select_from(CariIslem).where(CariIslem.belge_no == fis.belge_no))
            self.assertEqual(int(cari_n or 0), 0)
        tekrar = self._faiz()
        self.assertEqual(tekrar.id, fis.id)
        hareketler = [h for h in FinansService.mevduat_hareketleri(self.borc_id, limit=0) if h["hareket_turu"] == "GELİR FİŞİ"]
        self.assertEqual(len(hareketler), 1)

    def test_faiz_kesinti_yalniz_net_bankaya(self):
        fis = self._faiz(
            tutar=Decimal("90.00"),
            brut_tutar=Decimal("100.00"),
            kesinti_tutar=Decimal("10.00"),
            kesinti_hizmet_id=self.kesinti_id,
            istek_anahtari="faiz-kes",
        )
        self.assertEqual(GelirFisiService.faiz_geliri_tl(date(2026, 12, 1), date(2026, 12, 1)), Decimal("100.00"))
        hesap = FinansService.hesap_getir(self.borc_id)
        self.assertEqual(FinansService.isletme_bakiyesi(hesap), Decimal("-410.00"))
        with company_db.get_session() as s:
            banka = list(
                s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == fis.belge_no)).all()
            )
            self.assertEqual(len(banka), 1)
            self.assertEqual(banka[0].tutar, Decimal("90.00"))
            gelir = s.scalar(
                select(HizmetHareketi).where(
                    HizmetHareketi.belge_no == fis.belge_no,
                    HizmetHareketi.hizmet_id == self.gelir_id,
                )
            )
            kes = s.scalar(
                select(HizmetHareketi).where(
                    HizmetHareketi.belge_no == fis.belge_no,
                    HizmetHareketi.hizmet_id == self.kesinti_id,
                )
            )
            self.assertEqual(gelir.isaret, 1)
            self.assertEqual(gelir.tutar, Decimal("100.00"))
            self.assertEqual(kes.isaret, -1)
            self.assertEqual(kes.tutar, Decimal("10.00"))
        rapor = GiderRaporService.kaynak_satirlari(date(2026, 12, 1), date(2026, 12, 1))
        kesinti_satir = [r for r in rapor if r["belge_no"] == fis.belge_no and r["kaynak"] == "gelir_fis_kesinti"]
        faiz_gider = [r for r in rapor if r["belge_no"] == fis.belge_no and r["kaynak"] == "gelir_fis_komisyon"]
        self.assertEqual(len(kesinti_satir), 1)
        self.assertEqual(kesinti_satir[0]["net"], Decimal("10.00"))
        self.assertEqual(faiz_gider, [])

    def test_komisyon_duzeltmesi_eski_aktarimi_degistirmez(self):
        fis = GelirFisiService.kaydet(
            {
                "tarih": date(2026, 12, 1),
                "islem_turu": KOMISYON_DUZELTME,
                "finans_hesap_id": self.kmh_id,
                "hizmet_id": self.gider_id,
                "tutar": Decimal("40.00"),
                "bagli_belge_no": "GDF-2026-0099",
                "istek_anahtari": "kom-1",
            }
        )
        with company_db.get_session() as s:
            aktarim = s.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == "PVA-2026-0099"))
            gider = s.scalar(select(GiderFisi).where(GiderFisi.belge_no == "GDF-2026-0099"))
            giris = list(
                s.scalars(
                    select(FinansHareketi).where(
                        FinansHareketi.hareket_turu == "GELİR FİŞİ",
                        FinansHareketi.hesap_id == self.kmh_id,
                    )
                ).all()
            )
            self.assertEqual(aktarim.tutar, Decimal("1000.00"))
            self.assertEqual(gider.tutar, Decimal("100.00"))
            self.assertEqual(len(giris), 1)
            self.assertEqual(giris[0].tutar, Decimal("40.00"))
            self.assertEqual(giris[0].belge_no, fis.belge_no)
        with self.assertRaises(ValueError):
            GelirFisiService.kaydet(
                {
                    "tarih": date(2026, 12, 1),
                    "islem_turu": KOMISYON_DUZELTME,
                    "finans_hesap_id": self.kmh_id,
                    "hizmet_id": self.gider_id,
                    "tutar": Decimal("70.00"),
                    "bagli_belge_no": "GDF-2026-0099",
                    "istek_anahtari": "kom-2",
                }
            )
        rapor = GiderRaporService.kaynak_satirlari(date(2026, 12, 1), date(2026, 12, 1))
        kom = [r for r in rapor if r.get("kaynak") == "gelir_fis_komisyon"]
        self.assertEqual(len(kom), 1)
        self.assertEqual(kom[0]["net"], Decimal("-40.00"))
        self.assertEqual(kom[0]["tarih"], date(2026, 12, 1))

    def test_doviz_duzenle_sil_ve_kimlik(self):
        fis = GelirFisiService.kaydet(
            {
                "tarih": date(2026, 12, 1),
                "islem_turu": FAIZ_GELIRI,
                "finans_hesap_id": self.usd_id,
                "hizmet_id": self.gelir_id,
                "tutar": Decimal("10.00"),
                "kur": Decimal("40"),
                "istek_anahtari": "usd-1",
            }
        )
        self.assertEqual(fis.para_birimi, "USD")
        self.assertEqual(fis.tl_karsiligi, Decimal("400.00"))
        hesap = FinansService.hesap_getir(self.usd_id)
        self.assertEqual(FinansService.isletme_bakiyesi(hesap), Decimal("10.00"))
        guncel = GelirFisiService.guncelle(
            fis.id,
            {
                "tarih": date(2026, 12, 1),
                "islem_turu": FAIZ_GELIRI,
                "finans_hesap_id": self.usd_id,
                "hizmet_id": self.gelir_id,
                "tutar": Decimal("12.00"),
                "kur": Decimal("40"),
            },
        )
        hesap = FinansService.hesap_getir(self.usd_id)
        self.assertEqual(FinansService.isletme_bakiyesi(hesap), Decimal("12.00"))
        self.assertEqual(guncel.belge_no, fis.belge_no)
        with company_db.get_session() as s:
            n = s.scalar(
                select(func.count()).select_from(FinansHareketi).where(FinansHareketi.belge_no == fis.belge_no)
            )
            self.assertEqual(int(n), 1)
        yanlis = GelirFisi(
            belge_no=fis.belge_no + "-FZ",
            tarih=date(2026, 11, 11),
            islem_turu=FAIZ_GELIRI,
            tutar=Decimal("1.00"),
            finans_hesap_id=self.usd_id,
            hizmet_id=self.gelir_id,
            durum="AÇIK",
        )
        with company_db.get_session() as s:
            s.add(yanlis)
        self.assertEqual(GelirFisiService.birebir_id(fis.belge_no), int(fis.id))
        self.assertNotEqual(GelirFisiService.birebir_id(fis.belge_no + "-FZ"), int(fis.id))
        GelirFisiService.kalici_sil(int(fis.id), "test silme")
        hesap = FinansService.hesap_getir(self.usd_id)
        self.assertEqual(FinansService.isletme_bakiyesi(hesap), Decimal("0.00"))
        self.assertIsNone(GelirFisiService.getir(int(fis.id)))
        with company_db.get_session() as s:
            gecmis = s.scalar(
                select(func.count()).select_from(GelirFisiGecmisi).where(GelirFisiGecmisi.belge_no == fis.belge_no)
            )
            self.assertGreaterEqual(int(gecmis or 0), 2)
        yeni = FinansHesabi(
            hesap_adi="Sonradan EUR",
            hesap_turu="BANKA",
            alt_hesap_turu="MEVDUAT_KMH",
            banka_karti_id=self.kart_id,
            aktif=True,
            para_birimi="EUR",
        )
        with company_db.get_session() as s:
            s.add(yeni)
            s.flush()
            yeni_id = int(yeni.id)
        kimlikler = {int(h.id) for h in GelirFisiService.mevduat_hesaplari()}
        self.assertIn(self.kmh_id, kimlikler)
        self.assertIn(self.usd_id, kimlikler)
        self.assertIn(yeni_id, kimlikler)

    def test_oturum_sonrasi_ac_tutar_hesap_ve_kalici_sil(self):
        from gelir_fisi_ui import _hesap_etiket

        fis = GelirFisiService.kaydet(
            {
                "tarih": date(2026, 12, 4),
                "islem_turu": FAIZ_GELIRI,
                "finans_hesap_id": self.kmh_id,
                "hizmet_id": self.gelir_id,
                "tutar": Decimal("100.00"),
                "aciklama": "ilk",
                "istek_anahtari": "ac-sil-1",
            }
        )
        acik = GelirFisiService.getir(int(fis.id))
        self.assertIsNotNone(acik)
        etiket = _hesap_etiket(acik.finans_hesap)
        self.assertIn("Enpara", etiket)
        self.assertIn("Enpara KMH", etiket)
        once = FinansService.isletme_bakiyesi(FinansService.hesap_getir(self.kmh_id))
        ayni = GelirFisiService.guncelle(
            fis.id,
            {
                "tarih": date(2026, 12, 4),
                "islem_turu": FAIZ_GELIRI,
                "finans_hesap_id": self.kmh_id,
                "hizmet_id": self.gelir_id,
                "tutar": Decimal("100.00"),
                "aciklama": "yalnız açıklama",
            },
        )
        self.assertEqual(ayni.belge_no, fis.belge_no)
        self.assertEqual(ayni.aciklama, "yalnız açıklama")
        self.assertEqual(
            FinansService.isletme_bakiyesi(FinansService.hesap_getir(self.kmh_id)),
            once,
        )
        GelirFisiService.guncelle(
            fis.id,
            {
                "tarih": date(2026, 12, 4),
                "islem_turu": FAIZ_GELIRI,
                "finans_hesap_id": self.kmh_id,
                "hizmet_id": self.gelir_id,
                "tutar": Decimal("150.00"),
                "aciklama": "tutar",
            },
        )
        self.assertEqual(
            FinansService.isletme_bakiyesi(FinansService.hesap_getir(self.kmh_id)),
            once + Decimal("50.00"),
        )
        with company_db.get_session() as s:
            self.assertEqual(
                int(
                    s.scalar(
                        select(func.count())
                        .select_from(FinansHareketi)
                        .where(FinansHareketi.belge_no == fis.belge_no)
                    )
                ),
                1,
            )
        borc_once = FinansService.isletme_bakiyesi(FinansService.hesap_getir(self.borc_id))
        GelirFisiService.guncelle(
            fis.id,
            {
                "tarih": date(2026, 12, 4),
                "islem_turu": FAIZ_GELIRI,
                "finans_hesap_id": self.borc_id,
                "hizmet_id": self.gelir_id,
                "tutar": Decimal("150.00"),
                "aciklama": "hesap değişti",
            },
        )
        self.assertEqual(
            FinansService.isletme_bakiyesi(FinansService.hesap_getir(self.kmh_id)),
            once - Decimal("100.00"),
        )
        self.assertEqual(
            FinansService.isletme_bakiyesi(FinansService.hesap_getir(self.borc_id)),
            borc_once + Decimal("150.00"),
        )
        for h in GelirFisiService.mevduat_hesaplari():
            _hesap_etiket(h)
        GelirFisiService.kalici_sil(int(fis.id), "test kalıcı sil")
        self.assertIsNone(GelirFisiService.getir(int(fis.id)))
        self.assertEqual(
            FinansService.isletme_bakiyesi(FinansService.hesap_getir(self.borc_id)),
            borc_once,
        )
        with company_db.get_session() as s:
            self.assertEqual(
                int(
                    s.scalar(
                        select(func.count())
                        .select_from(HizmetHareketi)
                        .where(HizmetHareketi.belge_no == fis.belge_no)
                    )
                ),
                0,
            )
        with self.assertRaises(ValueError):
            GelirFisiService.kalici_sil(int(fis.id), "ikinci silme")


if __name__ == "__main__":
    unittest.main()
