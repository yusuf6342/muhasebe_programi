"""Banka kredileri — tek ödeme / çoklu dağılım smoke testleri."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from database.database import Base
from database.models.firma import Firma
from database.models.finans import (
    BankaKarti,
    BankaKredisi,
    BankaKrediIslemGunlugu,
    BankaKrediOdeme,
    BankaKrediTaksit,
    FinansHareketi,
    FinansHesabi,
    GiderFisi,
)
import database.models.finans  # noqa: F401
import database.banka_kredi_service as bks

_TABLOLAR = (
    Firma.__table__,
    BankaKarti.__table__,
    FinansHesabi.__table__,
    FinansHareketi.__table__,
    BankaKredisi.__table__,
    BankaKrediTaksit.__table__,
    BankaKrediOdeme.__table__,
    BankaKrediIslemGunlugu.__table__,
    GiderFisi.__table__,
)


class BankaKrediOdemeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_kredi.db"
        self.engine = create_engine(f"sqlite:///{self.db_path}", future=True)
        # create_all(tüm metadata) uretim_receteler→stok FK yüzünden kırılıyor
        Base.metadata.create_all(self.engine, tables=list(_TABLOLAR))
        self.Session = sessionmaker(bind=self.engine, future=True, expire_on_commit=False)

        # get_session monkeypatch
        self._orig_get_session = bks.get_session

        class _Ctx:
            def __init__(self, sess):
                self.sess = sess

            def __enter__(self):
                return self.sess

            def __exit__(self, exc_type, exc, tb):
                if exc_type:
                    self.sess.rollback()
                else:
                    self.sess.commit()
                self.sess.close()
                return False

        def fake_get_session():
            return _Ctx(self.Session())

        bks.get_session = fake_get_session

        # Minimal bank + accounts
        with self.Session() as s:
            kart = BankaKarti(banka_adi="Test Bank", sube="Merkez", aktif=True)
            s.add(kart)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="Test Bank — Mevduat",
                hesap_turu="BANKA",
                acilis_bakiyesi=Decimal("100000.00"),
                banka_karti_id=kart.id,
                alt_hesap_turu="MEVDUAT",
                aktif=True,
            )
            kred = FinansHesabi(
                hesap_adi="Test Bank — Krediler",
                hesap_turu="BANKA",
                acilis_bakiyesi=Decimal("0"),
                banka_karti_id=kart.id,
                alt_hesap_turu="KREDILER",
                aktif=True,
            )
            s.add_all([mev, kred])
            s.commit()
            self.kart_id = kart.id
            self.mev_id = mev.id
            self.kred_id = kred.id

        self._orig_bks = {
            ad: bks.BankaKrediService.__dict__[ad]
            for ad in ("_izin", "_iptal_izni", "schema_hazirla")
        }
        bks.BankaKrediService._izin = staticmethod(lambda *a, **k: None)
        bks.BankaKrediService._iptal_izni = staticmethod(lambda: None)
        bks.BankaKrediService.schema_hazirla = staticmethod(lambda: None)

        from database.finans_service import FinansService
        import database.finans_service as fs

        self._orig_cikis = FinansService.cikis_kontrol
        FinansService.cikis_kontrol = staticmethod(lambda *a, **k: None)
        self._orig_fs_session = fs.get_session
        fs.get_session = bks.get_session

        # Direct create credit + installment for isolation
        with self.Session() as s:
            from database.models.finans import BankaKredisi

            kredi = BankaKredisi(
                belge_no="KRK-2026-0001",
                banka_karti_id=self.kart_id,
                kredi_adi="Test TL Kredi",
                kredi_turu="ISLETME",
                ana_para=Decimal("10000.00"),
                toplam_faiz=Decimal("2000.00"),
                toplam_masraf=Decimal("150.00"),
                taksit_sayisi=1,
                kullandirim_tarihi=date.today(),
                ilk_taksit_tarihi=date.today(),
                odeme_hesap_turu="MEVDUAT",
                durum="KULLANDIRILDI",
                para_birimi="TRY",
                aktif=True,
            )
            s.add(kredi)
            s.flush()
            # Simulate drawdown liability
            s.add(
                FinansHareketi(
                    hesap_id=self.kred_id,
                    tarih=date.today(),
                    hareket_turu="KREDİ KULLANDIRIM",
                    belge_no=kredi.belge_no,
                    tutar=Decimal("10000.00"),
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=self.mev_id,
                    tarih=date.today(),
                    hareket_turu="KREDİ KULLANDIRIM (MEVDUAT)",
                    belge_no=kredi.belge_no,
                    tutar=Decimal("10000.00"),
                )
            )
            taksit = BankaKrediTaksit(
                kredi_id=kredi.id,
                taksit_no=1,
                vade_tarihi=date.today() + timedelta(days=5),
                anapara=Decimal("10000.00"),
                faiz=Decimal("2000.00"),
                masraf=Decimal("150.00"),
                bsmv=Decimal("100.00"),
                kkdf=Decimal("0"),
                komisyon=Decimal("50.00"),
                sigorta=Decimal("0"),
                dosya_masrafi=Decimal("0"),
                diger_masraflar=Decimal("0"),
                gecikme_faizi=Decimal("0"),
                durum="BEKLIYOR",
            )
            s.add(taksit)
            s.commit()
            self.kredi_id = kredi.id
            self.taksit_id = taksit.id

    def tearDown(self):
        bks.get_session = self._orig_get_session
        from database.finans_service import FinansService
        import database.finans_service as fs

        for ad, deger in self._orig_bks.items():
            setattr(bks.BankaKrediService, ad, deger)
        FinansService.cikis_kontrol = self._orig_cikis
        fs.get_session = self._orig_fs_session
        self.engine.dispose()
        self.tmp.cleanup()

    def test_tek_banka_cikis_ve_anapara_gider_degil(self):
        # Adjust remaining masraf: total should be ana+faiz+bsmv+komisyon = 12150
        # Current masraf=150 but bsmv+komisyon=150 — taksit_bilesenleri may double-count
        # Set masraf=0 so components are clean
        with self.Session() as s:
            t = s.get(BankaKrediTaksit, self.taksit_id)
            t.masraf = Decimal("0")
            s.commit()

        sonuc = bks.BankaKrediService.taksit_ode(
            taksit_id=self.taksit_id,
            odeme_tarihi=date.today(),
            banka_dekont_no="DK-001",
            bilesenler={
                "anapara": Decimal("10000.00"),
                "faiz": Decimal("2000.00"),
                "bsmv": Decimal("100.00"),
                "kkdf": Decimal("0"),
                "komisyon": Decimal("50.00"),
                "sigorta": Decimal("0"),
                "dosya_masrafi": Decimal("0"),
                "diger_masraflar": Decimal("0"),
                "gecikme_faizi": Decimal("0"),
            },
        )
        self.assertEqual(sonuc["toplam"], Decimal("12150.00"))

        with self.Session() as s:
            cikislar = list(
                s.scalars(
                    select(FinansHareketi).where(
                        FinansHareketi.hesap_id == self.mev_id,
                        FinansHareketi.hareket_turu == "KREDİ TAKSİT ÖDEME",
                    )
                ).all()
            )
            self.assertEqual(len(cikislar), 1)
            self.assertEqual(Decimal(str(cikislar[0].tutar)), Decimal("12150.00"))

            anapara_hareket = list(
                s.scalars(
                    select(FinansHareketi).where(
                        FinansHareketi.hesap_id == self.kred_id,
                        FinansHareketi.hareket_turu == "KREDİ ANAPARA ÖDEME",
                    )
                ).all()
            )
            self.assertEqual(len(anapara_hareket), 1)
            self.assertEqual(Decimal(str(anapara_hareket[0].tutar)), Decimal("10000.00"))

            giderler = list(
                s.scalars(
                    select(GiderFisi).where(GiderFisi.bagli_belge_no == sonuc["odeme_belge_no"])
                ).all()
            )
            self.assertTrue(giderler)
            gider_toplam = sum((Decimal(str(g.tutar)) for g in giderler), Decimal("0"))
            self.assertEqual(gider_toplam, Decimal("2150.00"))
            # Anapara asla gider fişinde olmamalı
            self.assertFalse(any(g.gider_turu == "KREDI_ANAPARA" for g in giderler))

            # Mükerrer ödeme engeli
            with self.assertRaises(ValueError):
                bks.BankaKrediService.taksit_ode(taksit_id=self.taksit_id)

            # Aynı dekont
            with self.Session() as s2:
                t2 = BankaKrediTaksit(
                    kredi_id=self.kredi_id,
                    taksit_no=2,
                    vade_tarihi=date.today() + timedelta(days=30),
                    anapara=Decimal("100.00"),
                    faiz=Decimal("10.00"),
                    masraf=Decimal("0"),
                    durum="BEKLIYOR",
                )
                # reopen credit if closed
                from database.models.finans import BankaKredisi

                k = s2.get(BankaKredisi, self.kredi_id)
                k.durum = "KULLANDIRILDI"
                s2.add(t2)
                s2.commit()
                tid2 = t2.id
            with self.assertRaises(ValueError):
                bks.BankaKrediService.taksit_ode(
                    taksit_id=tid2,
                    banka_dekont_no="DK-001",
                    bilesenler={"anapara": Decimal("100"), "faiz": Decimal("10")},
                )

    def test_bilesen_toplam_hesabi(self):
        veri = {
            "anapara": Decimal("10000"),
            "faiz": Decimal("2000"),
            "bsmv": Decimal("100"),
            "kkdf": Decimal("0"),
            "komisyon": Decimal("50"),
            "sigorta": Decimal("0"),
            "dosya_masrafi": Decimal("0"),
            "diger_masraflar": Decimal("0"),
            "gecikme_faizi": Decimal("0"),
        }
        self.assertEqual(bks.BankaKrediService.taksit_toplam(veri), Decimal("12150.00"))

    def test_mevcut_hareketten_odeme_bagla_ikinci_cikis_yok(self):
        """Aktarılmış mevduat çıkışı + kredi anapara girişi takside bağlanır; yeni hareket yok."""
        with self.Session() as s:
            t = s.get(BankaKrediTaksit, self.taksit_id)
            t.masraf = Decimal("0")
            t.faiz = Decimal("2000.00")
            t.anapara = Decimal("10000.00")
            s.add(
                FinansHareketi(
                    hesap_id=self.mev_id,
                    tarih=date.today(),
                    hareket_turu="BANKA ÇIKIŞ",
                    belge_no="EVB-BN-90001",
                    tutar=Decimal("10000.00"),
                    aciklama="anapara virman kaynak",
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=self.kred_id,
                    tarih=date.today(),
                    hareket_turu="BANKA GİRİŞ",
                    belge_no="EVB-BN-90002",
                    tutar=Decimal("10000.00"),
                    aciklama="anapara virman hedef",
                )
            )
            s.commit()
            kaynak_id = s.scalars(
                select(FinansHareketi).where(FinansHareketi.belge_no == "EVB-BN-90001")
            ).one().id
            ana_id = s.scalars(
                select(FinansHareketi).where(FinansHareketi.belge_no == "EVB-BN-90002")
            ).one().id
            once_mev = s.scalars(
                select(FinansHareketi).where(FinansHareketi.hesap_id == self.mev_id)
            ).all()
            once_kred = s.scalars(
                select(FinansHareketi).where(FinansHareketi.hesap_id == self.kred_id)
            ).all()
            n_mev, n_kred = len(once_mev), len(once_kred)

        sonuc = bks.BankaKrediService.mevcut_hareketten_odeme_bagla(
            self.taksit_id,
            banka_hareket_id=kaynak_id,
            anapara_hareket_id=ana_id,
            bilesenler={"anapara": Decimal("10000.00")},
            banka_hesap_id=self.mev_id,
            transaction_id="EVO-KR-ANA-90002-T1",
            odeme_belge_no="KTO-BAG-90002",
        )
        self.assertEqual(Decimal(str(sonuc["toplam"])), Decimal("10000.00"))
        self.assertEqual(sonuc["taksit_durum"], "KISMEN_ODENDI")

        with self.Session() as s:
            self.assertEqual(
                len(list(s.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == self.mev_id)))),
                n_mev,
            )
            self.assertEqual(
                len(list(s.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == self.kred_id)))),
                n_kred,
            )
            t = s.get(BankaKrediTaksit, self.taksit_id)
            self.assertEqual(Decimal(str(t.odenen_anapara)), Decimal("10000.00"))
            self.assertEqual(Decimal(str(t.odenen_tutar)), Decimal("10000.00"))
            self.assertEqual(t.durum, "KISMEN_ODENDI")
            # idempotent
            tekrar = bks.BankaKrediService.mevcut_hareketten_odeme_bagla(
                self.taksit_id,
                banka_hareket_id=kaynak_id,
                anapara_hareket_id=ana_id,
                bilesenler={"anapara": Decimal("10000.00")},
                banka_hesap_id=self.mev_id,
                transaction_id="EVO-KR-ANA-90002-T1",
                odeme_belge_no="KTO-BAG-90002",
            )
            self.assertEqual(tekrar["id"], sonuc["id"])
            self.assertEqual(
                len(list(s.scalars(select(BankaKrediOdeme).where(BankaKrediOdeme.taksit_id == self.taksit_id)))),
                1,
            )

    def test_baska_bankanin_mevduatindan_odeme_secenegi(self):
        """Kredi kendi kartında mevduatı olmayan (devir) bankada: seçilen başka mevduattan ödenir."""
        with self.Session() as s:
            kart2 = BankaKarti(banka_adi="Kredi Bank", aktif=True)
            s.add(kart2)
            s.flush()
            bos_mev = FinansHesabi(hesap_adi="Kredi Bank — Mevduat", hesap_turu="BANKA", acilis_bakiyesi=0,
                                   banka_karti_id=kart2.id, alt_hesap_turu="MEVDUAT", aktif=True)
            kred2 = FinansHesabi(hesap_adi="Kredi Bank — Krediler", hesap_turu="BANKA", acilis_bakiyesi=0,
                                 banka_karti_id=kart2.id, alt_hesap_turu="KREDILER", aktif=True)
            s.add_all([bos_mev, kred2])
            s.flush()
            s.add(FinansHareketi(hesap_id=kred2.id, tarih=date.today(), hareket_turu="AÇILIŞ",
                                 belge_no="EVB-FA-B1-KREDILER", tutar=Decimal("1000.00")))
            from database.models.finans import BankaKredisi

            kredi = BankaKredisi(belge_no="EVB-KR-1-x", banka_karti_id=kart2.id, kredi_adi="Devir kredisi",
                                 ana_para=Decimal("1000.00"), taksit_sayisi=1, kullandirim_tarihi=date.today(),
                                 ilk_taksit_tarihi=date.today(), durum="KULLANDIRILDI", aktif=True)
            s.add(kredi)
            s.flush()
            taksit = BankaKrediTaksit(kredi_id=kredi.id, taksit_no=1, vade_tarihi=date.today(),
                                      anapara=Decimal("1000.00"), faiz=Decimal("20.00"), masraf=Decimal("0"),
                                      durum="BEKLIYOR")
            s.add(taksit)
            s.commit()
            bos_mev_id, kred2_id, taksit_id = bos_mev.id, kred2.id, taksit.id

        secenekler = bks.BankaKrediService.odeme_hesap_secenekleri(taksit_id=taksit_id)
        self.assertEqual(secenekler[0]["id"], bos_mev_id)
        self.assertTrue(secenekler[0]["varsayilan"])
        idler = [x["id"] for x in secenekler]
        self.assertIn(self.mev_id, idler)
        self.assertNotIn(kred2_id, idler)

        bks.BankaKrediService.taksit_ode(taksit_id=taksit_id, odeme_tarihi=date.today(), banka_hesap_id=self.mev_id)
        with self.Session() as s:
            cikis = s.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == self.mev_id,
                                                           FinansHareketi.hareket_turu == "KREDİ TAKSİT ÖDEME")).all()
            anapara = s.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == kred2_id,
                                                             FinansHareketi.hareket_turu == "KREDİ ANAPARA ÖDEME")).all()
            self.assertEqual([Decimal(str(h.tutar)) for h in cikis], [Decimal("1020.00")])
            self.assertEqual([Decimal(str(h.tutar)) for h in anapara], [Decimal("1000.00")])
            bos = s.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == bos_mev_id)).all()
            self.assertEqual(bos, [])

    def test_kullandirim_iptal_ve_kaynak_cozumle(self):
        """KRK kaynak id çözülür; iptal iki bacak FH'yi siler; aktif ödeme varken reddeder."""
        kaynak = bks.BankaKrediService.odeme_kaynak_cozumle("KRK-2026-0001")
        self.assertIsNotNone(kaynak)
        self.assertEqual(kaynak["kaynak_turu"], "BANKA_KREDI")
        self.assertEqual(int(kaynak["kaynak_id"]), int(self.kredi_id))

        # Önce ödeme varsa kullandırım iptali reddedilmeli
        bks.BankaKrediService.taksit_ode(
            taksit_id=self.taksit_id,
            odeme_tarihi=date.today(),
            bilesenler={
                "anapara": Decimal("10000.00"),
                "faiz": Decimal("0"),
                "bsmv": Decimal("0"),
                "kkdf": Decimal("0"),
                "komisyon": Decimal("0"),
                "sigorta": Decimal("0"),
                "dosya_masrafi": Decimal("0"),
                "diger_masraflar": Decimal("0"),
                "gecikme_faizi": Decimal("0"),
            },
        )
        with self.assertRaises(ValueError):
            bks.BankaKrediService.kredi_kullandirim_iptal(
                kredi_id=self.kredi_id, neden="test"
            )

        # Ödemeyi iptal et, sonra kullandırımı kaldır
        with self.Session() as s:
            odeme_belge = s.scalar(
                select(BankaKrediOdeme.odeme_belge_no).where(
                    BankaKrediOdeme.kredi_id == self.kredi_id,
                    BankaKrediOdeme.durum != "IPTAL",
                    BankaKrediOdeme.odeme_turu != "IPTAL",
                )
            )
        self.assertTrue(odeme_belge)
        odeme = bks.BankaKrediService.odeme_kaynak_cozumle(odeme_belge)
        self.assertEqual(odeme["kaynak_turu"], "BANKA_KREDI_ODEME")
        bks.BankaKrediService.odeme_iptal(
            odeme_id=int(odeme["kaynak_id"]), neden="test odeme iptal"
        )
        iptal = bks.BankaKrediService.kredi_kullandirim_iptal(
            kredi_id=self.kredi_id, neden="test kullandirim iptal"
        )
        self.assertEqual(iptal["durum"], "IPTAL")
        self.assertEqual(iptal["silinen_hareket"], 2)
        with self.Session() as s:
            kalan = list(
                s.scalars(
                    select(FinansHareketi).where(
                        FinansHareketi.belge_no == "KRK-2026-0001"
                    )
                ).all()
            )
            self.assertEqual(kalan, [])
            kredi = s.get(BankaKredisi, self.kredi_id)
            self.assertEqual(kredi.durum, "IPTAL")
            self.assertFalse(kredi.aktif)


if __name__ == "__main__":
    unittest.main()
