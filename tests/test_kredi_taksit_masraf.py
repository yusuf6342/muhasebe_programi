"""Kredi taksit masraf düzenleme — izole kabul kontrolleri. Örnek tutarlar gerçek Halkbank dökümü değildir."""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from database.banka_kredi_service import HAREKET_TAKSIT_ODEME, BankaKrediService
from database.database import get_session
from database.kredi_taksit_masraf_service import BIRLESIK_ETIKET, KrediTaksitMasrafService
from database.models.donem import Donem
from database.models.finans import (
    BankaKarti,
    BankaKrediOdeme,
    BankaKredisi,
    BankaKrediTaksit,
    FinansHareketi,
    FinansHesabi,
    GiderFisi,
)
from tests.stok_test_ortami import StokOrtami

BUGUN = date(2026, 12, 29)


class KrediTaksitMasrafTest(unittest.TestCase):
    def setUp(self):
        self.ortam = StokOrtami("kredi_masraf")
        with get_session() as s:
            kart = BankaKarti(banka_adi="Test Bank", sube="Merkez", aktif=True)
            s.add(kart)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="Test Mevduat",
                hesap_turu="BANKA",
                acilis_bakiyesi=Decimal("200000.00"),
                banka_karti_id=kart.id,
                alt_hesap_turu="MEVDUAT",
                para_birimi="TRY",
                aktif=True,
            )
            kred = FinansHesabi(
                hesap_adi="Test Krediler",
                hesap_turu="BANKA",
                acilis_bakiyesi=Decimal("0"),
                banka_karti_id=kart.id,
                alt_hesap_turu="KREDILER",
                para_birimi="TRY",
                aktif=True,
            )
            s.add_all([mev, kred])
            s.flush()
            self.kart_id = kart.id
            self.mev_id = mev.id
            self.kred_id = kred.id
        self._sira = 0

    def tearDown(self):
        self.ortam.kapat()

    def _kredi(self, *, taksitler, para="TRY", kur=None):
        self._sira += 1
        with get_session() as s:
            kredi = BankaKredisi(
                belge_no=f"KRK-{self._sira}",
                banka_karti_id=self.kart_id,
                kredi_adi="Test Kredi",
                kredi_turu="ISLETME",
                ana_para=sum((t["anapara"] for t in taksitler), Decimal("0")),
                toplam_faiz=sum((t.get("faiz") or Decimal("0") for t in taksitler), Decimal("0")),
                toplam_masraf=sum((t.get("masraf") or Decimal("0") for t in taksitler), Decimal("0")),
                taksit_sayisi=len(taksitler),
                kullandirim_tarihi=BUGUN,
                ilk_taksit_tarihi=BUGUN,
                odeme_hesap_turu="MEVDUAT",
                durum="KULLANDIRILDI",
                para_birimi=para,
                kur=kur,
                kur_tarihi=BUGUN if kur else None,
                bagli_hesap_id=self.kred_id,
                aktif=True,
            )
            s.add(kredi)
            s.flush()
            s.add(
                FinansHareketi(
                    hesap_id=self.kred_id,
                    tarih=BUGUN,
                    hareket_turu="KREDİ KULLANDIRIM",
                    belge_no=kredi.belge_no,
                    tutar=kredi.ana_para,
                )
            )
            ids = []
            for i, t in enumerate(taksitler, start=1):
                row = BankaKrediTaksit(
                    kredi_id=kredi.id,
                    taksit_no=i,
                    vade_tarihi=t.get("vade") or (BUGUN + timedelta(days=30 * i)),
                    anapara=t["anapara"],
                    faiz=t.get("faiz") or Decimal("0"),
                    masraf=t.get("masraf") or Decimal("0"),
                    bsmv=t.get("bsmv") or Decimal("0"),
                    kkdf=Decimal("0"),
                    komisyon=t.get("komisyon") or Decimal("0"),
                    diger_masraflar=t.get("diger") or Decimal("0"),
                    durum="BEKLIYOR",
                    kayit_surum=1,
                )
                s.add(row)
                s.flush()
                ids.append(row.id)
            return kredi.id, ids

    def _say(self, model, **filtre):
        with get_session() as s:
            q = select(func.count()).select_from(model)
            for alan, deger in filtre.items():
                q = q.where(getattr(model, alan) == deger)
            return int(s.scalar(q) or 0)

    def _banka_cikis(self):
        with get_session() as s:
            return s.scalar(
                select(func.coalesce(func.sum(FinansHareketi.tutar), 0)).where(
                    FinansHareketi.hesap_id == self.mev_id,
                    FinansHareketi.hareket_turu == HAREKET_TAKSIT_ODEME,
                )
            ) or Decimal("0")

    def test_01_plan_yalniz_secili_ay(self):
        kid, ids = self._kredi(
            taksitler=[
                {"anapara": Decimal("10000"), "faiz": Decimal("0"), "masraf": Decimal("2500")},
                {"anapara": Decimal("10000"), "faiz": Decimal("0"), "masraf": Decimal("2500")},
            ]
        )
        once_banka = self._banka_cikis()
        once_gider = self._say(GiderFisi)
        sonuc = KrediTaksitMasrafService.plan_kaydet(
            ids[0],
            [{"tur": "BIRLESIK", "aciklama": BIRLESIK_ETIKET, "tutar": "2800", "durum": "KESIN", "para_birimi": "TRY"}],
            beklenen_surum=1,
        )
        self.assertEqual(sonuc["planlanan_toplam"], Decimal("12800.00"))
        self.assertEqual(sonuc["anapara"], Decimal("10000.00"))
        with get_session() as s:
            ikinci = s.get(BankaKrediTaksit, ids[1])
            kredi = s.get(BankaKredisi, kid)
            self.assertEqual(ikinci.masraf, Decimal("2500.00"))
            self.assertEqual(kredi.ana_para, Decimal("20000.00"))
        self.assertEqual(self._banka_cikis(), once_banka)
        self.assertEqual(self._say(GiderFisi), once_gider)
        self.assertEqual(self._say(BankaKrediOdeme), 0)

    def test_02_tam_odeme_tek_cikis(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000"), "masraf": Decimal("2800")}]
        )
        sonuc = BankaKrediService.taksit_ode(
            taksit_id=ids[0],
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev_id,
            odeme_turu="TAKSIT",
            transaction_id="tx-tam-1",
            gercek_cikan=Decimal("12800"),
        )
        self.assertEqual(sonuc["toplam"], Decimal("12800.00"))
        self.assertEqual(sonuc["anapara"], Decimal("10000.00"))
        self.assertEqual(self._banka_cikis(), Decimal("12800.00"))
        self.assertEqual(self._say(BankaKrediOdeme, durum="AKTIF"), 1)
        with get_session() as s:
            gider = s.scalar(select(func.coalesce(func.sum(GiderFisi.tutar), 0)).where(GiderFisi.durum != "IPTAL"))
            self.assertEqual(Decimal(str(gider)), Decimal("2800.00"))
            ana = s.scalar(
                select(func.coalesce(func.sum(FinansHareketi.tutar), 0)).where(
                    FinansHareketi.hareket_turu == "KREDİ ANAPARA ÖDEME"
                )
            )
            self.assertEqual(Decimal(str(ana)), Decimal("10000.00"))

    def test_03_odeme_aninda_masraf(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000"), "masraf": Decimal("2500")}]
        )
        sonuc = BankaKrediService.taksit_ode(
            taksit_id=ids[0],
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev_id,
            plan_satirlari=[
                {"tur": "BIRLESIK", "tutar": "2800", "durum": "KESIN", "para_birimi": "TRY", "aciklama": BIRLESIK_ETIKET}
            ],
            beklenen_surum=1,
            gercek_cikan=Decimal("12800"),
            transaction_id="tx-anlik",
        )
        self.assertEqual(sonuc["toplam"], Decimal("12800.00"))
        ozet = KrediTaksitMasrafService.ozet(ids[0])
        self.assertEqual(ozet["planlanan_gider_bilinen"], Decimal("2800.00"))
        self.assertEqual(ozet["guncel_kalan_bilinen"], Decimal("0.00"))
        self.assertEqual(self._say(GiderFisi), 1)

    def test_04_ayni_toplam_kirilim(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000"), "masraf": Decimal("2800")}]
        )
        odeme = BankaKrediService.taksit_ode(
            taksit_id=ids[0], odeme_tarihi=BUGUN, banka_hesap_id=self.mev_id, transaction_id="tx-kir"
        )
        once_cikis = self._banka_cikis()
        duz = KrediTaksitMasrafService.odeme_duzelt(
            odeme["id"] if "id" in odeme else odeme.get("odeme_id"),
            [
                {"tur": "FAIZ", "tutar": "2300", "durum": "KESIN"},
                {"tur": "KOMISYON", "tutar": "500", "durum": "KESIN"},
            ],
            gerekce="Alt dağılım netleşti",
            gercek_cikan=Decimal("12800"),
        )
        self.assertEqual(duz["yeni_toplam"], Decimal("12800.00"))
        self.assertEqual(duz["anapara"], Decimal("10000.00"))
        self.assertEqual(self._banka_cikis(), once_cikis)
        self.assertEqual(self._say(BankaKrediOdeme, durum="AKTIF"), 1)
        with get_session() as s:
            gider = s.scalar(
                select(func.coalesce(func.sum(GiderFisi.tutar), 0)).where(GiderFisi.durum != "IPTAL")
            )
            self.assertEqual(Decimal(str(gider)), Decimal("2800.00"))

    def test_05_yanlis_kayit_duzeltme(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000"), "masraf": Decimal("2500")}]
        )
        odeme = BankaKrediService.taksit_ode(
            taksit_id=ids[0], odeme_tarihi=BUGUN, banka_hesap_id=self.mev_id, transaction_id="tx-yanlis"
        )
        oid = odeme.get("id") or odeme.get("odeme_id")
        duz = KrediTaksitMasrafService.odeme_duzelt(
            oid,
            [{"tur": "BIRLESIK", "tutar": "2800", "durum": "KESIN"}],
            gerekce="Dekont 12800, fark masraf",
            gercek_cikan=Decimal("12800"),
        )
        self.assertEqual(duz["yeni_toplam"], Decimal("12800.00"))
        self.assertEqual(duz["anapara"], Decimal("10000.00"))
        self.assertFalse(duz["ikinci_banka_hareketi"])
        self.assertEqual(self._say(BankaKrediOdeme, durum="AKTIF"), 1)
        self.assertEqual(self._banka_cikis(), Decimal("12800.00"))
        giris = self._say(FinansHareketi, hareket_turu="KREDİ ÖDEME İPTAL GİRİŞ")
        self.assertEqual(giris, 0)
        geri = KrediTaksitMasrafService.odeme_duzelt(
            oid,
            [{"tur": "BIRLESIK", "tutar": "2500", "durum": "KESIN"}],
            gerekce="Fazla masraf kaydı",
            gercek_cikan=Decimal("12500"),
        )
        self.assertEqual(geri["yeni_toplam"], Decimal("12500.00"))
        self.assertEqual(self._banka_cikis(), Decimal("12500.00"))
        self.assertEqual(self._say(FinansHareketi, hareket_turu="KREDİ ÖDEME İPTAL GİRİŞ"), 0)
        with self.assertRaises(ValueError):
            KrediTaksitMasrafService.odeme_duzelt(
                oid,
                [{"tur": "BIRLESIK", "tutar": "2800", "durum": "KESIN"}],
                gerekce="Çıkış sabitken gider artışı",
                gercek_cikan=Decimal("12500"),
            )

    def test_06_sonraki_ek_kesinti(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000"), "masraf": Decimal("2800")}]
        )
        ilk_tarih = BUGUN - timedelta(days=2)
        ilk = BankaKrediService.taksit_ode(
            taksit_id=ids[0], odeme_tarihi=ilk_tarih, banka_hesap_id=self.mev_id, transaction_id="tx-ilk"
        )
        sonra = BUGUN
        ek = KrediTaksitMasrafService.ek_masraf_tahsil(
            ids[0],
            [{"tur": "KOMISYON", "tutar": "200", "durum": "KESIN", "para_birimi": "TRY"}],
            odeme_tarihi=sonra,
            banka_hesap_id=self.mev_id,
            transaction_id="tx-ek",
            gercek_cikan=Decimal("200"),
        )
        self.assertEqual(ek["toplam"], Decimal("200.00"))
        self.assertEqual(ek["anapara"], Decimal("0.00"))
        self.assertEqual(self._say(BankaKrediOdeme, durum="AKTIF"), 2)
        self.assertEqual(self._banka_cikis(), Decimal("13000.00"))
        with get_session() as s:
            ilk_kayit = s.get(BankaKrediOdeme, ilk.get("id") or ilk.get("odeme_id"))
            self.assertEqual(ilk_kayit.toplam, Decimal("12800.00"))
            self.assertEqual(ilk_kayit.odeme_tarihi, ilk_tarih)
            ek_kayit = s.scalar(select(BankaKrediOdeme).where(BankaKrediOdeme.transaction_id == "tx-ek"))
            self.assertEqual(ek_kayit.odeme_tarihi, sonra)
        tekrar = KrediTaksitMasrafService.ek_masraf_tahsil(
            ids[0],
            [{"tur": "KOMISYON", "tutar": "200", "durum": "KESIN", "para_birimi": "TRY"}],
            odeme_tarihi=sonra,
            banka_hesap_id=self.mev_id,
            transaction_id="tx-ek",
            gercek_cikan=Decimal("200"),
        )
        self.assertEqual(tekrar.get("odeme_belge_no"), ek.get("odeme_belge_no"))
        self.assertEqual(self._say(BankaKrediOdeme, durum="AKTIF"), 2)

    def test_07_kismi_ve_sonraki_plan(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000"), "masraf": Decimal("2800")}]
        )
        BankaKrediService.kisimi_ode(
            ids[0],
            Decimal("5000"),
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev_id,
            dagitim="MANUEL",
            bilesenler={
                "anapara": Decimal("4000"),
                "faiz": 0,
                "bsmv": 0,
                "kkdf": 0,
                "komisyon": 0,
                "sigorta": 0,
                "dosya_masrafi": 0,
                "diger_masraflar": Decimal("1000"),
                "gecikme_faizi": 0,
            },
            transaction_id="tx-kismi",
        )
        # masraf alanı birleşik; kısmi ödeme diger_masraflar kalanını aşmamalı.
        ozet = KrediTaksitMasrafService.ozet(ids[0])
        self.assertEqual(ozet["anapara_kalan"], Decimal("6000.00"))
        self.assertEqual(ozet["odenen_gider"], Decimal("1000.00"))
        self.assertEqual(ozet["gider_kalan_bilinen"], Decimal("1800.00"))
        self.assertEqual(ozet["guncel_kalan_bilinen"], Decimal("7800.00"))
        KrediTaksitMasrafService.plan_kaydet(
            ids[0],
            [{"tur": "BIRLESIK", "tutar": "3000", "durum": "TAHMINI", "para_birimi": "TRY"}],
        )
        ozet2 = KrediTaksitMasrafService.ozet(ids[0])
        self.assertEqual(ozet2["planlanan_gider_bilinen"], Decimal("3000.00"))
        self.assertEqual(ozet2["gider_kalan_bilinen"], Decimal("2000.00"))
        self.assertEqual(ozet2["guncel_kalan_bilinen"], Decimal("8000.00"))
        self.assertEqual(ozet2["kalan_etiket"], "Planlanan kalan")
        self.assertEqual(ozet2["odenen_gider"], Decimal("1000.00"))
        self.assertEqual(self._banka_cikis(), Decimal("5000.00"))
        BankaKrediService.taksit_ode(
            taksit_id=ids[0],
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev_id,
            odeme_turu="KISMI",
            toplam_odeme=Decimal("1000"),
            dagitim="ONCE_MASRAF",
            transaction_id="tx-kismi-2",
        )
        tekrar = BankaKrediService.taksit_ode(
            taksit_id=ids[0],
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev_id,
            odeme_turu="KISMI",
            toplam_odeme=Decimal("1000"),
            dagitim="ONCE_MASRAF",
            transaction_id="tx-kismi-2",
        )
        self.assertEqual(self._say(BankaKrediOdeme, durum="AKTIF"), 2)
        self.assertTrue(tekrar.get("odeme_belge_no"))

    def test_08_tahakkuk_ve_kilitli_donem(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000"), "faiz": Decimal("2500")}]
        )
        with get_session() as s:
            fis = GiderFisi(
                belge_no="GDF-TAH-1",
                tarih=BUGUN,
                gider_turu="KREDI_FAIZ",
                tutar=Decimal("2500.00"),
                finans_hesap_id=self.mev_id,
                durum="AÇIK",
                kaynak_kredi_id=_kid,
            )
            s.add(fis)
            s.flush()
            fis_id = fis.id
        KrediTaksitMasrafService.plan_kaydet(
            ids[0],
            [{"tur": "FAIZ", "tutar": "2500", "durum": "KESIN", "tahakkuk_fis_id": fis_id, "para_birimi": "TRY"}],
        )
        once = self._say(GiderFisi)
        BankaKrediService.taksit_ode(
            taksit_id=ids[0], odeme_tarihi=BUGUN, banka_hesap_id=self.mev_id, transaction_id="tx-tah"
        )
        self.assertEqual(self._say(GiderFisi), once)
        kopuk = KrediTaksitMasrafService.bagli_odeme(gider_belge_no="YOK-BELGE")
        self.assertFalse(kopuk["baglanti"])
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            d.kapali = True
        with get_session() as s:
            odeme = s.scalar(select(BankaKrediOdeme).where(BankaKrediOdeme.transaction_id == "tx-tah"))
            oid = odeme.id
        with self.assertRaises(ValueError):
            KrediTaksitMasrafService.odeme_duzelt(
                oid,
                [{"tur": "FAIZ", "tutar": "2400", "durum": "KESIN"}],
                gerekce="Kilitli dönem",
                gercek_cikan=Decimal("12400"),
            )

    def test_09_iptal_ve_surum(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000"), "masraf": Decimal("2500")}]
        )
        once = KrediTaksitMasrafService.ozet(ids[0])
        # Vazgeç: görüntüleme kayıt üretmez
        self.assertEqual(self._say(BankaKrediOdeme), 0)
        self.assertEqual(once["planlanan_toplam"], Decimal("12500.00"))
        KrediTaksitMasrafService.plan_kaydet(
            ids[0],
            [{"tur": "BIRLESIK", "tutar": "2500", "durum": "TAHMINI", "para_birimi": "TRY"}],
            beklenen_surum=1,
        )
        with self.assertRaises(ValueError):
            KrediTaksitMasrafService.plan_kaydet(
                ids[0],
                [{"tur": "BIRLESIK", "tutar": "2800", "durum": "KESIN", "para_birimi": "TRY"}],
                beklenen_surum=1,
            )
        odeme = BankaKrediService.taksit_ode(
            taksit_id=ids[0],
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev_id,
            transaction_id="tx-iptal",
        )
        tekrar = BankaKrediService.taksit_ode(
            taksit_id=ids[0],
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev_id,
            transaction_id="tx-iptal",
        )
        self.assertEqual(tekrar.get("odeme_belge_no"), odeme.get("odeme_belge_no"))
        BankaKrediService.odeme_iptal(odeme_id=odeme.get("id") or odeme.get("odeme_id"), neden="test iptal")
        with get_session() as s:
            t = s.get(BankaKrediTaksit, ids[0])
            self.assertNotEqual(t.durum, "ODENDI")
            aktif_gider = s.scalar(
                select(func.count()).select_from(GiderFisi).where(GiderFisi.durum != "IPTAL")
            )
            self.assertEqual(int(aktif_gider or 0), 0)

    def test_10_kurus_kalan(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000.00"), "masraf": Decimal("2500.00")}]
        )
        BankaKrediService.kisimi_ode(
            ids[0],
            Decimal("12499.99"),
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev_id,
            dagitim="MANUEL",
            bilesenler={
                "anapara": Decimal("10000.00"),
                "diger_masraflar": Decimal("2499.99"),
                "faiz": 0, "bsmv": 0, "kkdf": 0, "komisyon": 0, "sigorta": 0,
                "dosya_masrafi": 0, "gecikme_faizi": 0,
            },
            transaction_id="tx-kurus",
        )
        ozet = KrediTaksitMasrafService.ozet(ids[0])
        self.assertEqual(ozet["guncel_kalan_bilinen"], Decimal("0.01"))

    def test_11_sifir_ve_bilinmeyen_ve_birlesik(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("10000"), "masraf": Decimal("2500")}]
        )
        gorunum = KrediTaksitMasrafService.ozet(ids[0])
        self.assertEqual(gorunum["satirlar"][0]["tur"], "BIRLESIK")
        self.assertIn("alt dağılım", gorunum["satirlar"][0]["aciklama"])
        KrediTaksitMasrafService.plan_kaydet(
            ids[0],
            [
                {"tur": "FAIZ", "tutar": "2300", "durum": "KESIN", "para_birimi": "TRY"},
                {"tur": "KOMISYON", "tutar": "200", "durum": "KESIN", "para_birimi": "TRY"},
            ],
        )
        ozet = KrediTaksitMasrafService.ozet(ids[0])
        self.assertEqual(ozet["planlanan_gider_bilinen"], Decimal("2500.00"))
        self.assertEqual(ozet["planlanan_toplam"], Decimal("12500.00"))

        _k2, ids2 = self._kredi(
            taksitler=[{"anapara": Decimal("1000"), "masraf": Decimal("0"), "faiz": Decimal("0")}]
        )
        # belge_no çakışmasın diye ikinci kredi farklı faiz ile üretildi; masraf 0
        KrediTaksitMasrafService.plan_kaydet(
            ids2[0],
            [{"tur": "DIGER", "tutar": "0", "durum": "KESIN", "para_birimi": "TRY", "aciklama": "Banka masraf almadı"}],
        )
        sifir = KrediTaksitMasrafService.ozet(ids2[0])
        self.assertEqual(sifir["planlanan_gider_bilinen"], Decimal("0.00"))
        BankaKrediService.taksit_ode(
            taksit_id=ids2[0], odeme_tarihi=BUGUN, banka_hesap_id=self.mev_id, transaction_id="tx-sifir"
        )
        with get_session() as s:
            self.assertEqual(s.get(BankaKrediTaksit, ids2[0]).durum, "ODENDI")

        _k3, ids3 = self._kredi(
            taksitler=[{"anapara": Decimal("1000"), "faiz": Decimal("10"), "masraf": Decimal("0")}]
        )
        KrediTaksitMasrafService.plan_kaydet(
            ids3[0],
            [
                {"tur": "FAIZ", "tutar": "10", "durum": "KESIN", "para_birimi": "TRY"},
                {"tur": "KOMISYON", "tutar": None, "durum": "TUTAR_BEKLENIYOR", "para_birimi": "TRY"},
            ],
        )
        bek = KrediTaksitMasrafService.ozet(ids3[0])
        self.assertIsNone(bek["guncel_kalan"])
        self.assertEqual(bek["durum_etiket"], "Tutar teyidi bekleniyor")
        BankaKrediService.taksit_ode(
            taksit_id=ids3[0],
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev_id,
            transaction_id="tx-bek",
            gercek_cikan=Decimal("1010"),
        )
        with get_session() as s:
            self.assertNotEqual(s.get(BankaKrediTaksit, ids3[0]).durum, "ODENDI")
            self.assertEqual(s.get(BankaKrediTaksit, ids3[0]).masraf_teyit, "TUTAR_BEKLENIYOR")

    def test_12_kur_ve_ayni_hareket(self):
        _kid, ids = self._kredi(
            taksitler=[{"anapara": Decimal("100"), "masraf": Decimal("10")}],
            para="USD",
            kur=Decimal("34.500000"),
        )
        from database.models.doviz import DovizKuru

        with get_session() as s:
            hesap = s.get(FinansHesabi, self.mev_id)
            hesap.para_birimi = "USD"
            kred_h = s.get(FinansHesabi, self.kred_id)
            kred_h.para_birimi = "USD"
            s.add(
                DovizKuru(
                    rate_date=BUGUN,
                    currency_code="USD",
                    forex_selling=Decimal("34.500000"),
                    effective_selling=Decimal("34.500000"),
                )
            )
        KrediTaksitMasrafService.plan_kaydet(
            ids[0],
            [{"tur": "BIRLESIK", "tutar": "10", "durum": "KESIN", "para_birimi": "USD", "aciklama": "Kategori notu"}],
        )
        with get_session() as s:
            kredi = s.get(BankaKredisi, _kid)
            self.assertEqual(kredi.kur, Decimal("34.500000"))
            self.assertEqual(kredi.kur_tarihi, BUGUN)
        odeme = BankaKrediService.taksit_ode(
            taksit_id=ids[0], odeme_tarihi=BUGUN, banka_hesap_id=self.mev_id, transaction_id="tx-usd"
        )
        with get_session() as s:
            har_id = s.get(BankaKrediOdeme, odeme.get("id") or odeme.get("odeme_id")).banka_hareket_id
        once = self._say(BankaKrediOdeme, durum="AKTIF")
        bag = BankaKrediService.mevcut_hareketten_odeme_bagla(
            ids[0],
            banka_hareket_id=har_id,
            bilesenler={"anapara": Decimal("100"), "diger_masraflar": Decimal("10")},
            banka_hesap_id=self.mev_id,
        )
        self.assertEqual(self._say(BankaKrediOdeme, durum="AKTIF"), once)
        self.assertEqual(bag.get("odeme_belge_no"), odeme.get("odeme_belge_no"))


if __name__ == "__main__":
    unittest.main()
