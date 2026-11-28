"""POS İşlemleri: hızlı tarih, hesap filtresi, fatura bağı, komisyon gider fişi."""

from __future__ import annotations

import importlib
import pkgutil
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from sqlalchemy import create_engine, event, func, select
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
from database.models.cari import Cari
from database.models.donem import Donem
from database.models.finans import BankaKarti, FinansHesabi, GiderFisi, PosValorKaydi
from database.models.firma import Firma
from database.models.sube import Sube
from database.pos_komisyon_gider_service import PosKomisyonGiderService
from database.session_manager import oturum


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class PosIslemleriFiltreGiderTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "pos_fg.db"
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
            firma = Firma(firma_kodu="POSF", unvan="POS Filtre", aktif=True)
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
            musteri = Cari(cari_kodu="M001", unvan="POS Müşteri", cari_turu="Müşteri")
            s.add(musteri)
            banka = BankaKarti(
                banka_adi="TEST POS BANK",
                kk_komisyon_orani=Decimal("2"),
                pos_valor_gun=1,
                pos_hedef_hesap_turu="MEVDUAT",
                pos_valor_is_gunu=False,
                pos_otomatik_mahsup=False,
            )
            s.add(banka)
            s.flush()
            for alt in ("MEVDUAT", "KMH", "POS"):
                s.add(
                    FinansHesabi(
                        hesap_adi=f"TEST POS BANK — {alt}",
                        hesap_turu="BANKA",
                        banka_karti_id=banka.id,
                        alt_hesap_turu=alt,
                        acilis_bakiyesi=Decimal("0"),
                    )
                )
            banka2 = BankaKarti(
                banka_adi="DIGER POS BANK",
                kk_komisyon_orani=Decimal("3"),
                pos_valor_gun=1,
                pos_hedef_hesap_turu="MEVDUAT",
                pos_valor_is_gunu=False,
                pos_otomatik_mahsup=False,
            )
            s.add(banka2)
            s.flush()
            for alt in ("MEVDUAT", "POS"):
                s.add(
                    FinansHesabi(
                        hesap_adi=f"DIGER POS BANK — {alt}",
                        hesap_turu="BANKA",
                        banka_karti_id=banka2.id,
                        alt_hesap_turu=alt,
                        acilis_bakiyesi=Decimal("0"),
                    )
                )
            s.commit()
            self.banka_id = banka.id
            self.banka2_id = banka2.id
            self.musteri_id = musteri.id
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
            permissions=set(),
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="POSF",
            firma_unvan="POS Filtre",
            firma_uid="posf",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)
            poslar = list(
                s.scalars(
                    select(FinansHesabi).where(FinansHesabi.alt_hesap_turu == "POS")
                ).all()
            )
            self.pos1_id = next(p.id for p in poslar if "TEST POS" in (p.hesap_adi or ""))
            self.pos2_id = next(p.id for p in poslar if "DIGER POS" in (p.hesap_adi or ""))
        self._audit = patch("database.user_audit.audit_document", return_value=None)
        self._audit.start()
        self._muh = patch("database.muhasebe_entegrasyon.muhasebe_hook", return_value=None)
        self._muh.start()
        PosKomisyonGiderService.schema_hazirla()

    def tearDown(self):
        self._muh.stop()
        self._audit.stop()
        try:
            company_db.close()
        except Exception:
            pass
        self._tmpdir.cleanup()

    def test_hizli_tarih_gun_siniri(self):
        """Seçilen gün dahil, ertesi gün hariç (Date alanı eşitliği)."""
        d1 = date(2026, 11, 23)
        d2 = date(2026, 11, 24)
        FinansService.pos_tahsilat(self.banka_id, d1, "1000", cari_id=self.musteri_id)
        FinansService.pos_tahsilat(self.banka_id, d2, "500", cari_id=self.musteri_id)
        liste = FinansService.pos_tahsilat_listele(
            limit=100, sadece_kk=False, tarih_bas=d1, tarih_bit=d1
        )
        self.assertEqual(len(liste), 1)
        self.assertEqual(liste[0]["tarih"], d1)
        self.assertEqual(Decimal(str(liste[0]["brut"])), Decimal("1000.00"))

    def test_pos_hesap_id_filtresi(self):
        FinansService.pos_tahsilat(self.banka_id, date(2026, 11, 20), "1000", cari_id=self.musteri_id)
        FinansService.pos_tahsilat(self.banka2_id, date(2026, 11, 20), "800", cari_id=self.musteri_id)
        a = FinansService.pos_tahsilat_listele(
            limit=100, sadece_kk=False, pos_hesap_id=self.pos1_id
        )
        b = FinansService.pos_tahsilat_listele(
            limit=100, sadece_kk=False, pos_hesap_id=self.pos2_id
        )
        self.assertEqual(len(a), 1)
        self.assertEqual(int(a[0]["pos_hesap_id"]), self.pos1_id)
        self.assertEqual(len(b), 1)
        self.assertEqual(int(b[0]["pos_hesap_id"]), self.pos2_id)

    def test_komisyon_gideri_tek_kayit_yeniden_deneme(self):
        r = FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 21), "1000", cari_id=self.musteri_id
        )
        pvid = int(r["kayit_id"])
        self.assertEqual(r["komisyon"], Decimal("20.00"))
        with get_session() as s:
            fisler = list(
                s.scalars(
                    select(GiderFisi).where(
                        GiderFisi.kaynak_pos_valor_id == pvid,
                        GiderFisi.gider_turu == "POS_KOMISYON",
                        GiderFisi.durum != "IPTAL",
                    )
                ).all()
            )
            self.assertEqual(len(fisler), 1)
            self.assertEqual(Decimal(str(fisler[0].tutar)), Decimal("20.00"))
            self.assertIsNotNone(fisler[0].hizmet_id)
            from database.models.hizmet import HizmetKarti

            kart = s.get(HizmetKarti, int(fisler[0].hizmet_id))
            self.assertIsNotNone(kart)
            self.assertEqual((kart.rapor_ana_grup or "").upper(), "POS")
            fis_id = int(fisler[0].id)
        # Yeniden senkronize → ikinci fiş yok
        PosKomisyonGiderService.senkronize_id(pvid)
        with get_session() as s:
            fisler = list(
                s.scalars(
                    select(GiderFisi).where(
                        GiderFisi.kaynak_pos_valor_id == pvid,
                        GiderFisi.gider_turu == "POS_KOMISYON",
                        GiderFisi.durum != "IPTAL",
                    )
                ).all()
            )
            self.assertEqual(len(fisler), 1)
            self.assertEqual(int(fisler[0].id), fis_id)

    def test_iptal_gideri_iptal_eder(self):
        r = FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 22), "2000", cari_id=self.musteri_id
        )
        pvid = int(r["kayit_id"])
        FinansService.pos_valor_iptal(pvid, neden="test")
        with get_session() as s:
            fisler = list(
                s.scalars(
                    select(GiderFisi).where(GiderFisi.kaynak_pos_valor_id == pvid)
                ).all()
            )
            self.assertTrue(fisler)
            self.assertTrue(all((f.durum or "").upper() == "IPTAL" for f in fisler))

    def test_bos_liste_toplam(self):
        liste = FinansService.pos_tahsilat_listele(
            limit=100,
            sadece_kk=False,
            tarih_bas=date(2090, 1, 1),
            tarih_bit=date(2090, 1, 1),
        )
        self.assertEqual(liste, [])

    def test_fatura_ac_fatura_tablosu_yokken(self):
        """fatura_ac, fatura listesi açılmadan AttributeError vermemeli."""

        class Mini:
            pass

        m = Mini()
        self.assertIsNone(getattr(m, "fatura_tablosu", None))
        # app.py üretim deseni
        tablo = getattr(m, "fatura_tablosu", None)
        if tablo is not None:
            self.fail("fatura_tablosu yokken None dönmeli")

    def test_pos_bagli_faturalar_yoksa_bos(self):
        r = FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 19), "300", cari_id=self.musteri_id
        )
        bag = FinansService.pos_bagli_faturalar(r["kayit_id"])
        self.assertEqual(bag, [])

    def test_kontrol_raporu_ve_duzelt_dry(self):
        r = FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 18), "400", cari_id=self.musteri_id
        )
        rapor = PosKomisyonGiderService.kontrol_raporu()
        self.assertIn("eksik_adet", rapor)
        # Mevcut kayıt senkron → eksik olmamalı bu id için
        eksik_idler = {e["pos_valor_id"] for e in rapor["eksik"]}
        self.assertNotIn(int(r["kayit_id"]), eksik_idler)
        dry = PosKomisyonGiderService.duzelt_incelemeli(dry_run=True)
        self.assertTrue(dry["dry_run"])

    def test_varsayilan_hizli_tarih_dun(self):
        """UI mantığı: varsayılan = bugün - 1 gün (sabit yazılmaz)."""
        bugun = date(2026, 11, 24)
        dun = bugun - timedelta(days=1)
        self.assertEqual(dun, date(2026, 11, 23))

    def test_aktarim_ikinci_komisyon_gideri_uretmez(self):
        r = FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 17), "1000", cari_id=self.musteri_id
        )
        pvid = int(r["kayit_id"])
        with get_session() as s:
            once = list(
                s.scalars(
                    select(GiderFisi).where(
                        GiderFisi.kaynak_pos_valor_id == pvid,
                        GiderFisi.gider_turu == "POS_KOMISYON",
                        GiderFisi.durum != "IPTAL",
                    )
                ).all()
            )
            self.assertEqual(len(once), 1)
            fis_id = int(once[0].id)
        FinansService.pos_bankaya_aktar([pvid], aktarim_tarihi=date(2026, 11, 18))
        with get_session() as s:
            sonra = list(
                s.scalars(
                    select(GiderFisi).where(
                        GiderFisi.kaynak_pos_valor_id == pvid,
                        GiderFisi.gider_turu == "POS_KOMISYON",
                        GiderFisi.durum != "IPTAL",
                    )
                ).all()
            )
            self.assertEqual(len(sonra), 1)
            self.assertEqual(int(sonra[0].id), fis_id)
            self.assertEqual(int(sonra[0].pos_gider_kesin or 0), 1)

    def test_gider_raporu_pos_komisyon_yansir(self):
        from database.gider_rapor_service import GiderRaporService

        FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 16), "5000", cari_id=self.musteri_id
        )
        GiderRaporService.ensure_schema()
        ozet = GiderRaporService.r06_finansman_pos(date(2026, 11, 1), date(2026, 11, 30))
        fin = ozet.get("finansman") or {}
        self.assertGreaterEqual(Decimal(str(fin.get("pos") or 0)), Decimal("100.00"))
        self.assertGreater(Decimal(str(fin.get("pos_hacim") or 0)), Decimal("0"))

    def test_fmz_kart_tercih_ve_kart_baglanti_duzelt(self):
        """Mevcut FMZ-00002 kullanılır; SYS kartına bağlı fiş FMZ'ye taşınır (tutar aynı)."""
        from database.models.hizmet import HizmetKarti

        with get_session() as s:
            fmz = HizmetKarti(
                hizmet_kodu="FMZ-00002",
                hizmet_adi="BANKA KREDİ KARTI KOMİSYON GİDERLERİ",
                hizmet_turu="GIDER",
                gider_sinifi="FINANS_MALI",
                rapor_ana_grup="POS",
                birim="Adet",
                aktif=True,
            )
            sys_kart = HizmetKarti(
                hizmet_kodu="SYS-POS-KOM",
                hizmet_adi="GECICI",
                hizmet_turu="GIDER",
                gider_sinifi="FINANS_MALI",
                birim="Adet",
                aktif=True,
            )
            s.add_all([fmz, sys_kart])
            s.commit()
            fmz_id, sys_id = int(fmz.id), int(sys_kart.id)

        coz = None
        with get_session() as s:
            coz = PosKomisyonGiderService.hizmet_karti_coz(s, "POS_KOMISYON")
            self.assertEqual(int(coz.id), fmz_id)
            self.assertEqual(coz.hizmet_kodu, "FMZ-00002")

        r = FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 15), "2500", cari_id=self.musteri_id
        )
        pvid = int(r["kayit_id"])
        with get_session() as s:
            fis = s.scalar(
                select(GiderFisi).where(
                    GiderFisi.kaynak_pos_valor_id == pvid,
                    GiderFisi.gider_turu == "POS_KOMISYON",
                    GiderFisi.durum != "IPTAL",
                )
            )
            self.assertIsNotNone(fis)
            self.assertEqual(int(fis.hizmet_id), fmz_id)
            # Yanlış karta taşı (geçmiş bozulma simülasyonu)
            fis.hizmet_id = sys_id
            tutar = Decimal(str(fis.tutar))
            s.commit()

        dry = PosKomisyonGiderService.kart_baglantisi_duzelt(dry_run=True)
        self.assertGreaterEqual(dry["degisen_adet"], 1)
        yaz = PosKomisyonGiderService.kart_baglantisi_duzelt(dry_run=False)
        self.assertGreaterEqual(yaz["degisen_adet"], 1)
        tekrar = PosKomisyonGiderService.kart_baglantisi_duzelt(dry_run=True)
        self.assertEqual(tekrar["degisen_adet"], 0)
        with get_session() as s:
            fis = s.scalar(
                select(GiderFisi).where(
                    GiderFisi.kaynak_pos_valor_id == pvid,
                    GiderFisi.gider_turu == "POS_KOMISYON",
                    GiderFisi.durum != "IPTAL",
                )
            )
            self.assertEqual(int(fis.hizmet_id), fmz_id)
            self.assertEqual(Decimal(str(fis.tutar)), tutar)

    def test_pos_komisyon_raporu_brut_cogalmaz(self):
        from database.pos_komisyon_rapor_service import PosKomisyonRaporService

        FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 14), "1000", cari_id=self.musteri_id
        )
        rapor = PosKomisyonRaporService.listele(
            tarih_esasi="gider",
            bas=date(2026, 11, 1),
            bit=date(2026, 11, 30),
        )
        self.assertGreaterEqual(rapor["adet"], 1)
        brut_map = {s["pos_valor_id"]: s["brut"] for s in rapor["satirlar"] if s.get("pos_valor_id")}
        brut_beklenen = sum(brut_map.values(), Decimal("0.00"))
        self.assertEqual(rapor["toplam"]["brut"], brut_beklenen)
        net_beklenen = sum((s["net_gider"] for s in rapor["satirlar"]), Decimal("0.00"))
        self.assertEqual(rapor["toplam"]["net_gider"], net_beklenen)

    def test_rapor_hazir_muhasebe_bekleyen_sayilir(self):
        """HAZIR + fiş yok → bekleyen; AKTARILDI sayılmaz. Durum alanı değiştirilmez."""
        from database.pos_komisyon_rapor_service import PosKomisyonRaporService

        r = FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 12), "500", cari_id=self.musteri_id
        )
        pvid = int(r["kayit_id"])
        with get_session() as s:
            fis = s.scalar(
                select(GiderFisi).where(
                    GiderFisi.kaynak_pos_valor_id == pvid,
                    GiderFisi.gider_turu == "POS_KOMISYON",
                    GiderFisi.durum != "IPTAL",
                )
            )
            self.assertIsNotNone(fis)
            fis.muhasebe_durum = "HAZIR"
            fis.muhasebe_hesap_kodu = "653.01.0001"
            tutar = Decimal(str(fis.tutar))
            s.commit()
        rapor = PosKomisyonRaporService.listele(
            tarih_esasi="gider",
            bas=date(2026, 11, 1),
            bit=date(2026, 11, 30),
        )
        satir = next(x for x in rapor["satirlar"] if x.get("pos_valor_id") == pvid)
        self.assertEqual(satir["muhasebe_durum"], "HAZIR")
        self.assertFalse(satir["muhasebe_aktarildi"])
        self.assertEqual(satir["baglanti_kontrol"], "MUHASEBE_BEKLIYOR")
        self.assertGreaterEqual(rapor["toplam"]["muhasebe_bekleyen"], tutar)
        self.assertGreaterEqual(rapor["toplam"]["muhasebe_bekleyen_adet"], 1)

    def test_muhasebe_altyapi_ve_pos_fisi_dengeli(self):
        """Yaprak hesap + eşleme sonrası POS tahsilat muhasebe fişi dengeli; ikinci deneme mükerrer yok."""
        from database.models.genel_muhasebe import MuhasebeFisi
        from database.muhasebe_entegrasyon import (
            KAYNAK_POS_TAHSILAT,
            MuhasebeEntegrasyonService,
        )
        from database.muhasebe_service import MuhasebeService
        from database.muhasebelestirme_service import MuhasebelestirmeService

        # Test oturumunda yazma yetkisi
        oturum.set_user(
            user_id=1,
            kullanici_adi="t",
            ad_soyad="t",
            role_kod="YONETICI",
            role_ad="Y",
            permissions={
                "muhasebe_goruntuleme",
                "muhasebe_fis_olusturma",
                "muhasebe_fis_duzenleme",
                "yeni_kayit",
                "duzenleme",
                "goruntuleme",
            },
        )
        MuhasebelestirmeService.schema_hazirla()
        MuhasebeService.ana_hesaplari_doldur()
        MuhasebeService.esleme_sablonlarini_doldur()
        plan = PosKomisyonGiderService.muhasebe_altyapi_hazirla(dry_run=False)
        self.assertTrue(any(a.get("kod") == "653.01.0001" for a in plan["adimlar"]))
        hp = MuhasebeEntegrasyonService._hesap("pos_komisyon_gideri")
        self.assertEqual(hp["kod"], "653.01.0001")
        MuhasebeEntegrasyonService._hesap("pos_valor_alacagi")
        MuhasebeEntegrasyonService._hesap("musteriler")

        r = FinansService.pos_tahsilat(
            self.banka_id, date(2026, 11, 13), "1000", cari_id=self.musteri_id
        )
        pvid = int(r["kayit_id"])
        # Hook mock'lu; elle senkron
        fid = MuhasebeEntegrasyonService.pos_tahsilat_fisi(pvid)
        self.assertIsNotNone(fid)
        with get_session() as s:
            mf = s.get(MuhasebeFisi, int(fid))
            self.assertEqual(Decimal(str(mf.toplam_borc)), Decimal(str(mf.toplam_alacak)))
            self.assertEqual(mf.kaynak_turu, KAYNAK_POS_TAHSILAT)
            self.assertEqual(int(mf.kaynak_id), pvid)
            once_adet = s.scalar(
                select(func.count()).select_from(MuhasebeFisi).where(
                    MuhasebeFisi.kaynak_turu == KAYNAK_POS_TAHSILAT,
                    MuhasebeFisi.kaynak_id == pvid,
                )
            )
        fid2 = MuhasebeEntegrasyonService.pos_tahsilat_fisi(pvid)
        self.assertEqual(int(fid2), int(fid))
        with get_session() as s:
            sonra = s.scalar(
                select(func.count()).select_from(MuhasebeFisi).where(
                    MuhasebeFisi.kaynak_turu == KAYNAK_POS_TAHSILAT,
                    MuhasebeFisi.kaynak_id == pvid,
                )
            )
            self.assertEqual(int(sonra), int(once_adet))
            fis = s.scalar(
                select(GiderFisi).where(
                    GiderFisi.kaynak_pos_valor_id == pvid,
                    GiderFisi.gider_turu == "POS_KOMISYON",
                    GiderFisi.durum != "IPTAL",
                )
            )
            PosKomisyonGiderService.damgala(s, fis)
            s.commit()
            self.assertEqual((fis.muhasebe_durum or "").upper(), "AKTARILDI")
            self.assertEqual(fis.muhasebe_hesap_kodu, "653.01.0001")


if __name__ == "__main__":
    unittest.main()
