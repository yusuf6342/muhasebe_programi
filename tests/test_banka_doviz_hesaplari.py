"""Banka döviz alt hesap: açılış, TL defter, virman, satış, değerleme (talimat §7)."""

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

from database.banka_doviz_service import BankaDovizService
from database.database import (
    Base,
    _aktif_engine_bagla,
    company_db,
    finans_hesap_schemasini_guncelle,
    get_session,
)
from database.finans_service import FinansService
from database.models.donem import Donem
from database.models.doviz import DovizKuru
from database.models.finans import BankaKarti, FinansHesabi
from database.models.firma import Firma
from database.models.sube import Sube
from database.session_manager import oturum


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class BankaDovizHesaplariTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "banka_fx.db"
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
        self.eng = eng
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="BFX", unvan="Banka FX", aktif=True)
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
            for pb, buy, sell in (
                ("USD", "39.5", "40"),
                ("EUR", "49.5", "50"),
            ):
                s.add(
                    DovizKuru(
                        rate_date=date(2026, 11, 27),
                        currency_code=pb,
                        forex_buying=Decimal(buy),
                        forex_selling=Decimal(sell),
                        effective_buying=Decimal(buy),
                        effective_selling=Decimal(sell),
                        source="MANUEL",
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
            permissions=set(),
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="BFX",
            firma_unvan="Banka FX",
            firma_uid="bfx",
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
        self._tmpdir.cleanup()

    def _kart(self, ad="Test Banka") -> BankaKarti:
        return FinansService.banka_karti_kaydet({"banka_adi": ad, "para_birimi": "TRY"})

    def test_coklu_usd_eur_acilis(self):
        k1 = self._kart("Banka A")
        k2 = self._kart("Banka B")
        usd_a = FinansService.alt_hesap_ekle(
            k1.id,
            alt_hesap_turu="MEVDUAT",
            para_birimi="USD",
            acilis_bakiyesi="1000",
            acilis_kuru="40",
            acilis_tarihi=date(2026, 11, 27),
        )
        eur_a = FinansService.alt_hesap_ekle(
            k1.id, alt_hesap_turu="MEVDUAT", para_birimi="EUR", acilis_bakiyesi="500", acilis_kuru="50"
        )
        usd2 = FinansService.alt_hesap_ekle(
            k1.id, alt_hesap_turu="MEVDUAT", para_birimi="USD", hesap_adi="Banka A USD Mevduat 2"
        )
        FinansService.alt_hesap_ekle(k2.id, alt_hesap_turu="MEVDUAT", para_birimi="EUR")
        self.assertEqual(FinansService.bakiye(usd_a), Decimal("1000.00"))
        self.assertEqual(FinansService.tl_kayit_bakiyesi(usd_a), Decimal("40000.00"))
        self.assertEqual(FinansService.bakiye(eur_a), Decimal("500.00"))
        self.assertEqual(FinansService.tl_kayit_bakiyesi(eur_a), Decimal("25000.00"))
        k1 = FinansService.banka_karti_getir(k1.id)
        mevduatlar = [
            h for h in k1.alt_hesaplar if (h.alt_hesap_turu or "").upper() == "MEVDUAT"
        ]
        # Yer tutucu TRY + USD + EUR + USD2
        self.assertGreaterEqual(len(mevduatlar), 4)
        self.assertIsNotNone(usd2.id)

    def test_karma_pb_tl_defter_toplami(self):
        kart = self._kart("Karma")
        # Varsayılan TRY mevduatı 10000 yap
        try_h = FinansService.banka_alt_hesap(kart, "MEVDUAT")
        FinansService.alt_hesap_kaydet(
            {"hesap_id": try_h.id, "para_birimi": "TRY"}
        )
        # Açılışı güncelle
        from database.database import get_session
        from database.models.finans import FinansHesabi
        from sqlalchemy import select

        with get_session() as s:
            h = s.scalar(select(FinansHesabi).where(FinansHesabi.id == try_h.id))
            h.acilis_bakiyesi = Decimal("10000")
            h.acilis_kuru = Decimal("1")
            h.acilis_tl_karsiligi = Decimal("10000")
            s.flush()
        FinansService.alt_hesap_ekle(
            kart.id,
            alt_hesap_turu="MEVDUAT",
            para_birimi="USD",
            acilis_bakiyesi="1000",
            acilis_kuru="40",
        )
        FinansService.alt_hesap_ekle(
            kart.id,
            alt_hesap_turu="MEVDUAT",
            para_birimi="EUR",
            acilis_bakiyesi="500",
            acilis_kuru="50",
        )
        kart = FinansService.banka_karti_getir(kart.id)
        ozet = FinansService.banka_varlik_borc_ozeti(kart)
        self.assertEqual(ozet["bakiyeler"]["MEVDUAT"], Decimal("75000.00"))
        kirilim = ozet["pb_kirilim"]["MEVDUAT"]
        self.assertEqual(kirilim.get("TRY"), Decimal("10000.00"))
        self.assertEqual(kirilim.get("USD"), Decimal("1000.00"))
        self.assertEqual(kirilim.get("EUR"), Decimal("500.00"))

    def test_degerleme_ve_tekrar(self):
        kart = self._kart("Deger")
        usd = FinansService.alt_hesap_ekle(
            kart.id,
            alt_hesap_turu="MEVDUAT",
            para_birimi="USD",
            acilis_bakiyesi="1000",
            acilis_kuru="40",
        )
        oniz = BankaDovizService.degerleme_onizleme(
            hesap_id=usd.id, rapor_tarihi=date(2026, 11, 27), kur="42"
        )
        self.assertEqual(oniz["hedef_tl"], Decimal("42000.00"))
        self.assertEqual(oniz["fark"], Decimal("2000.00"))
        son = BankaDovizService.degerleme_kesinlestir(
            hesap_id=usd.id, rapor_tarihi=date(2026, 11, 27), kur="42"
        )
        self.assertTrue(son["kesin"])
        usd = FinansService.hesap_getir(usd.id)
        self.assertEqual(FinansService.bakiye(usd), Decimal("1000.00"))
        self.assertEqual(FinansService.tl_kayit_bakiyesi(usd), Decimal("42000.00"))
        tekrar = BankaDovizService.degerleme_kesinlestir(
            hesap_id=usd.id, rapor_tarihi=date(2026, 11, 27), kur="42"
        )
        self.assertFalse(tekrar["kesin"])
        self.assertEqual(FinansService.tl_kayit_bakiyesi(FinansService.hesap_getir(usd.id)), Decimal("42000.00"))

    def test_ayni_doviz_virman_tl_korunur(self):
        kart = self._kart("Virman")
        a = FinansService.alt_hesap_ekle(
            kart.id,
            alt_hesap_turu="MEVDUAT",
            para_birimi="USD",
            hesap_adi="Virman USD A",
            acilis_bakiyesi="1000",
            acilis_kuru="40",
        )
        b = FinansService.alt_hesap_ekle(
            kart.id,
            alt_hesap_turu="MEVDUAT",
            para_birimi="USD",
            hesap_adi="Virman USD B",
        )
        FinansService.banka_hesaplari_arasi_virman(
            a.id, b.id, date(2026, 11, 27), "200", belge_turu="VIRMAN"
        )
        a = FinansService.hesap_getir(a.id)
        b = FinansService.hesap_getir(b.id)
        self.assertEqual(FinansService.bakiye(a), Decimal("800.00"))
        self.assertEqual(FinansService.bakiye(b), Decimal("200.00"))
        self.assertEqual(FinansService.tl_kayit_bakiyesi(a), Decimal("32000.00"))
        self.assertEqual(FinansService.tl_kayit_bakiyesi(b), Decimal("8000.00"))
        # Toplam USD ve TL değişmedi
        self.assertEqual(
            FinansService.bakiye(a) + FinansService.bakiye(b), Decimal("1000.00")
        )
        self.assertEqual(
            FinansService.tl_kayit_bakiyesi(a) + FinansService.tl_kayit_bakiyesi(b),
            Decimal("40000.00"),
        )

    def test_doviz_satisi_kur_farki(self):
        kart = self._kart("Satis")
        usd = FinansService.alt_hesap_ekle(
            kart.id,
            alt_hesap_turu="MEVDUAT",
            para_birimi="USD",
            hesap_adi="Satis USD",
            acilis_bakiyesi="100",
            acilis_kuru="40",
        )
        try_h = FinansService.banka_alt_hesap(FinansService.banka_karti_getir(kart.id), "MEVDUAT")
        # TRY yer tutucu
        sonuc = BankaDovizService.doviz_alim_satim(
            kaynak_hesap_id=usd.id,
            hedef_hesap_id=try_h.id,
            tarih=date(2026, 11, 27),
            kaynak_tutar="100",
            hedef_tutar="4500",
        )
        self.assertEqual(sonuc["kur_farki"], Decimal("500.00"))
        usd = FinansService.hesap_getir(usd.id)
        try_h = FinansService.hesap_getir(try_h.id)
        self.assertEqual(FinansService.bakiye(usd), Decimal("0.00"))
        self.assertEqual(FinansService.bakiye(try_h), Decimal("4500.00"))
        self.assertEqual(FinansService.tl_kayit_bakiyesi(usd), Decimal("0.00"))
        self.assertEqual(FinansService.tl_kayit_bakiyesi(try_h), Decimal("4500.00"))

    def test_farkli_pb_virman_reddedilir(self):
        kart = self._kart("Red")
        usd = FinansService.alt_hesap_ekle(
            kart.id, alt_hesap_turu="MEVDUAT", para_birimi="USD", acilis_bakiyesi="10", acilis_kuru="40"
        )
        try_h = FinansService.banka_alt_hesap(FinansService.banka_karti_getir(kart.id), "MEVDUAT")
        with self.assertRaises(ValueError):
            FinansService.banka_hesaplari_arasi_virman(
                usd.id, try_h.id, date(2026, 11, 27), "10", belge_turu="VIRMAN"
            )

    def test_bankalar_liste_detached_session_guvenli(self):
        """Bankalar listesi hareketlerle=False sonrası DetachedInstance vermez; bakiyeler gelir."""
        from database.database import get_session
        from sqlalchemy.orm import selectinload

        hareketli = self._kart("Liste Hareketli")
        usd = FinansService.alt_hesap_ekle(
            hareketli.id,
            alt_hesap_turu="MEVDUAT",
            para_birimi="USD",
            hesap_adi="Liste USD",
            acilis_bakiyesi="1000",
            acilis_kuru="40",
        )
        try_h = FinansService.banka_alt_hesap(
            FinansService.banka_karti_getir(hareketli.id), "MEVDUAT"
        )
        # TRY hesabına hareket (tl_karsiligi dolu)
        with get_session() as s:
            from database.models.finans import FinansHareketi

            s.add(
                FinansHareketi(
                    hesap_id=try_h.id,
                    tarih=date(2026, 11, 27),
                    hareket_turu="BANKA GİRİŞ",
                    belge_no="TST-LIST-1",
                    tutar=Decimal("1500.00"),
                    para_birimi="TRY",
                    kur=Decimal("1"),
                    kur_tarihi=date(2026, 11, 27),
                    tl_karsiligi=Decimal("1500.00"),
                )
            )
            s.flush()
        hareketsiz = self._kart("Liste Bos")
        # Session kapalı + hareketler yüklenmemiş gerçek liste yolu
        paket = FinansService.bankalar_liste_satirlari(aktif_only=False)
        self.assertGreaterEqual(paket["aktif"], 2)
        ids = {s["id"] for s in paket["satirlar"]}
        self.assertIn(int(hareketli.id), ids)
        self.assertIn(int(hareketsiz.id), ids)
        sat_h = next(s for s in paket["satirlar"] if s["id"] == int(hareketli.id))
        # TRY 1500 + USD 1000×40 = 40000 → mevduat TL defter 41500
        self.assertEqual(sat_h["MEVDUAT_KMH"], Decimal("41500.00"))
        self.assertEqual(sat_h["MEVDUAT"], Decimal("41500.00"))  # geriye uyum alias
        self.assertEqual(sat_h["bakiye_birimi"], "TRY_DEFTER")
        self.assertEqual(sat_h["pb_kirilim"]["MEVDUAT_KMH"].get("USD"), Decimal("1000.00"))
        sat_b = next(s for s in paket["satirlar"] if s["id"] == int(hareketsiz.id))
        self.assertEqual(sat_b["MEVDUAT_KMH"], Decimal("0.00"))
        # Detached hesapta tl_kayit_bakiyesi de güvenli
        with get_session() as s:
            from database.models.finans import FinansHesabi

            detached = s.scalar(
                select(FinansHesabi).where(FinansHesabi.id == int(usd.id))
            )
        # session kapandı → detached
        self.assertEqual(FinansService.tl_kayit_bakiyesi(detached), Decimal("40000.00"))

    def test_try_acilis_stale_tl_karsiligi_sifir_listede_dahil(self):
        """TRY açılış bakiyesi varken acilis_tl_karsiligi=0 ise liste native ile aynı olsun."""
        from database.models.finans import FinansHareketi

        kart = self._kart("Akbank Fark")
        hesap = FinansService.banka_alt_hesap(
            FinansService.banka_karti_getir(kart.id), "MEVDUAT"
        )
        with get_session() as s:
            h = s.get(type(hesap), int(hesap.id))
            h.acilis_bakiyesi = Decimal("4790.18")
            h.acilis_tl_karsiligi = Decimal("0.00")
            h.acilis_kuru = Decimal("1")
            s.add(
                FinansHareketi(
                    hesap_id=int(hesap.id),
                    tarih=date(2026, 11, 27),
                    hareket_turu="BANKA GİRİŞ",
                    belge_no="TST-ACILIS-1",
                    tutar=Decimal("100.00"),
                    para_birimi="TRY",
                    kur=Decimal("1"),
                    kur_tarihi=date(2026, 11, 27),
                    tl_karsiligi=Decimal("100.00"),
                )
            )
            s.flush()
        h2 = FinansService.hesap_getir(hesap.id)
        self.assertEqual(FinansService._acilis_tl_hesapla(h2), Decimal("4790.18"))
        self.assertEqual(FinansService.bakiye(h2), Decimal("4890.18"))
        self.assertEqual(FinansService.tl_kayit_bakiyesi(h2), Decimal("4890.18"))
        self.assertEqual(FinansService.isletme_bakiyesi(h2), FinansService.isletme_tl_kayit_bakiyesi(h2))
        paket = FinansService.bankalar_liste_satirlari(aktif_only=False)
        sat = next(s for s in paket["satirlar"] if s["id"] == int(kart.id))
        self.assertEqual(sat["MEVDUAT_KMH"], Decimal("4890.18"))

    def test_try_hareket_yanlis_tl_karsiligi_yok_sayilir(self):
        """TRY hareket tutar=100000 / tl_karsiligi=900 ise defter tutarı kullanır."""
        from database.models.finans import FinansHareketi

        kart = self._kart("Enpara TlFark")
        hesap = FinansService.banka_alt_hesap(
            FinansService.banka_karti_getir(kart.id), "MEVDUAT"
        )
        with get_session() as s:
            s.add(
                FinansHareketi(
                    hesap_id=int(hesap.id),
                    tarih=date(2026, 11, 17),
                    hareket_turu="NAKİT AVANS GİRİŞ",
                    belge_no="NAV-TST-1",
                    tutar=Decimal("100000.00"),
                    para_birimi="TRY",
                    kur=Decimal("1"),
                    kur_tarihi=date(2026, 11, 17),
                    tl_karsiligi=Decimal("900.00"),
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=int(hesap.id),
                    tarih=date(2026, 11, 18),
                    hareket_turu="BANKA ÇIKIŞ",
                    belge_no="TST-CIKIS-1",
                    tutar=Decimal("60855.96"),
                    para_birimi="TRY",
                    kur=Decimal("1"),
                    kur_tarihi=date(2026, 11, 18),
                    tl_karsiligi=Decimal("60855.96"),
                )
            )
            s.flush()
        h2 = FinansService.hesap_getir(hesap.id)
        self.assertEqual(FinansService.bakiye(h2), Decimal("39144.04"))
        self.assertEqual(FinansService.tl_kayit_bakiyesi(h2), Decimal("39144.04"))
        self.assertEqual(
            FinansService.hareket_tl_defter(h2.hareketler[0], hesap_pb="TRY"),
            Decimal("100000.00"),
        )
        paket = FinansService.bankalar_liste_satirlari(aktif_only=False)
        sat = next(s for s in paket["satirlar"] if s["id"] == int(kart.id))
        self.assertEqual(sat["MEVDUAT_KMH"], Decimal("39144.04"))


if __name__ == "__main__":
    unittest.main()
