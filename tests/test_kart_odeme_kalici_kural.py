"""Banka ↔ kredi kartı ödeme zinciri: kalıcı kurallar (14.12.2026).

* Evo/native yönlü kart hesabında işaret kuralı (finans ledger).
* Ekstre raporunda başka ekstreye mahsup edilen dönem içi ödeme görünür, «Ödenen»e girmez.
* Aynı tutarlı iki ayrı ödeme karışmaz; bölünmüş mahsupta ana tutar bir kez sayılır.
* Fatura kart ödemesi mevcut FATURA ÖDEMESİ satırını planına bir kez bağlar (idempotent),
  yeni borç / gider / ödeme üretmez; iptalde nötr satır kalkar.
"""
from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D
from unittest.mock import patch

from database.kk_ekstre_rapor_service import _odeme_detay_satiri, _odeme_grupla
from tests.stok_test_ortami import StokOrtami


class OdemeGruplamaTest(unittest.TestCase):
    def _satir(self, oid, belge, finans, tutar, mahsup, kesim):
        return _odeme_detay_satiri(
            {
                "id": oid,
                "tarih": date(2026, 11, 18),
                "belge_no": belge,
                "finans_belge_no": finans,
                "tutar": tutar,
            },
            ekstre_kesim=kesim,
            mahsup=mahsup,
        )

    def test_ayni_tutarli_iki_ayri_odeme_karismaz(self):
        satirlar = [
            self._satir(1, "KKE-A", "KKE-A", D("1000.00"), D("1000.00"), date(2026, 11, 8)),
            self._satir(2, "KKE-B", "KKE-B", D("1000.00"), D("1000.00"), date(2026, 11, 8)),
        ]
        gr = _odeme_grupla(satirlar, toplu_tutar_map={"KKE-A": D("1000.00"), "KKE-B": D("1000.00")})
        self.assertEqual(len(gr), 2)
        self.assertEqual(sum(g["toplu_odeme_tutari"] for g in gr), D("2000.00"))

    def test_bolunmus_mahsupta_ana_tutar_bir_kez(self):
        satirlar = [
            self._satir(1, "KKE-EVO-9", "EVB-BN-9", D("300.00"), D("300.00"), date(2026, 9, 8)),
            self._satir(2, "KKE-EVO-9-S2", "EVB-BN-9", D("700.00"), D("700.00"), date(2026, 10, 8)),
        ]
        gr = _odeme_grupla(satirlar, toplu_tutar_map={"EVB-BN-9": D("1000.00")})
        self.assertEqual(len(gr), 1)
        self.assertEqual(gr[0]["toplu_odeme_tutari"], D("1000.00"))
        self.assertEqual(gr[0]["mahsup_toplam"], D("1000.00"))
        self.assertEqual(gr[0]["dagitilmamis"], D("0.00"))

    def test_kismi_mahsup_kalan_ayri_gosterilir_gelir_sayilmaz(self):
        satirlar = [self._satir(1, "KKE-X", "KKE-X", D("80251.23"), D("5000.00"), date(2026, 11, 8))]
        gr = _odeme_grupla(satirlar, toplu_tutar_map={"KKE-X": D("80251.23")})
        self.assertEqual(gr[0]["toplu_odeme_tutari"], D("80251.23"))
        self.assertEqual(gr[0]["mahsup_toplam"], D("5000.00"))
        self.assertEqual(gr[0]["dagitilmamis"], D("75251.23"))


def _donem(kesim, bas, odemeler, mahsup, tl_tutar="0"):
    return {
        "ekstre_id": None,
        "kesim_tarihi": kesim,
        "donem_baslangic": bas,
        "donem_bitis": kesim,
        "son_odeme_tarihi": kesim,
        "tl_tutar": D(tl_tutar),
        "odenen": sum((D(m["tutar"]) for m in mahsup), D("0")),
        "kalan": D("0"),
        "asgari_tutar": None,
        "asgari_odenen": D("0"),
        "kesin": True,
        "detay_satirlari": [],
        "odemeler": odemeler,
        "mahsup_odemeleri": mahsup,
    }


def _odeme(oid, belge, fin, tutar, tarih):
    return {
        "id": oid, "tarih": tarih, "tutar": D(tutar), "iptal": False,
        "belge_no": belge, "finans_belge_no": fin, "aciklama": "", "kaynak": "EKSTRE",
        "dekont_no": "", "finans_hesap_id": 48, "iptal_tarihi": None, "fazla_odeme": D("0"),
    }


class DigerEkstreyeMahsupGorunurTest(unittest.TestCase):
    def _rapor(self, donemler, kesim):
        import database.kk_ekstre_rapor_service as mod

        class _Sess:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def scalar(self, *_a, **_k):
                from types import SimpleNamespace

                return SimpleNamespace(
                    banka_karti=SimpleNamespace(banka_adi="QNB"), kart_bankasi="QNB",
                    kart_adi="Test Kart", banka_karti_id=1, para_birimi="TRY",
                    son_dort_hane="9177", kart_numarasi=None,
                )

        ozet = {
            "toplam_borc": D("0"), "kullanilan": D("0"), "kesilmemis": D("0"),
            "kesilmis_kalan": D("0"), "limit": None, "limit_tanimli": False,
            "kullanilabilir": None, "hesap_borc": D("0"), "para_birimi": "TRY",
        }
        with patch("database.database.get_session", return_value=_Sess()), patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.schema_hazirla"
        ), patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.kart_borc_ozeti",
            return_value=ozet,
        ), patch(
            "database.kredi_karti_ekstre_service.KrediKartiEkstreService.ekstreleri_hesapla",
            return_value=donemler,
        ), patch(
            "database.kk_kesim_ayari_service.rapor_kesim_katmani",
            side_effect=lambda _kid, detay, *_a, **_k: detay,
        ), patch("database.kk_ekstre_rapor_service._donem_dagilimi", return_value=[]):
            return mod.rapor_verisi(1, kesim_tarihi=kesim, rapor_tarihi=date(2026, 12, 14))

    def setUp(self):
        self.pay = _odeme(1, "KKE-2026-0010", "KKE-2026-0010", "80251.23", date(2026, 11, 18))
        self.eski = _donem(
            date(2026, 11, 8), date(2026, 10, 9), [self.pay],
            [_odeme(1, "KKE-2026-0010", "KKE-2026-0010", "5000.00", date(2026, 11, 18))],
            tl_tutar="33912.61",
        )
        self.aralik = _donem(date(2026, 12, 8), date(2026, 11, 9), [], [], tl_tutar="63912.61")

    def test_aralik_ekstresinde_eski_ekstreye_mahsup_odeme_gorunur(self):
        r = self._rapor([self.eski, self.aralik], date(2026, 12, 8))
        diger = r["diger_ekstreye_mahsup_odemeler"]
        self.assertEqual(len(diger), 1)
        self.assertEqual(diger[0]["asıl_odeme_belgesi"], "KKE-2026-0010")
        self.assertEqual(diger[0]["toplu_odeme_tutari"], D("80251.23"))
        self.assertEqual(diger[0]["mahsup_toplam"], D("5000.00"))
        self.assertEqual(diger[0]["durum"], "Diğer ekstreye mahsup edilen ödeme")
        self.assertEqual(diger[0]["mahsup_ekstreleri"], [date(2026, 11, 8)])

    def test_secili_ekstrenin_odenen_ve_bakiyesi_artmaz(self):
        r = self._rapor([self.eski, self.aralik], date(2026, 12, 8))
        self.assertEqual(r["donem_odenen"], D("0"))
        bilgi = [h for h in r["hareketler"] if h["satir_turu"] == "ODEME_DIGER"]
        self.assertEqual(len(bilgi), 1)
        self.assertEqual(bilgi[0]["odeme"], D("0"))
        self.assertEqual(bilgi[0]["belge"], "KKE-2026-0010")
        # Devir = eski ekstre 33.912,61 − yalnız mahsup payı 5.000 (80.251,23 ikinci kez düşülmez)
        self.assertEqual(r["kapanis_bakiye"], D("-28912.61"))

    def test_hic_payi_olmayan_donem_ici_odeme_de_gorunur(self):
        pay2 = _odeme(2, "KKE-2026-0011", "KKE-2026-0011", "2000.00", date(2026, 11, 20))
        eski = _donem(date(2026, 11, 8), date(2026, 10, 9), [self.pay, pay2], [], tl_tutar="0")
        r = self._rapor([eski, self.aralik], date(2026, 12, 8))
        belgeler = sorted(g["asıl_odeme_belgesi"] for g in r["diger_ekstreye_mahsup_odemeler"])
        self.assertEqual(belgeler, ["KKE-2026-0010", "KKE-2026-0011"])
        self.assertEqual(r["donem_odenen"], D("0"))


class FaturaKartOdemesiPlanaBaglaTest(unittest.TestCase):
    def setUp(self):
        from database.database import get_session
        from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi, KrediKartiTanimi

        self.ort = StokOrtami("kk_fatura_plan")
        with get_session() as s:
            banka = BankaKarti(banka_adi="Test Banka", aktif=True)
            s.add(banka)
            s.flush()
            self.kartlar = []
            for ad in ("Kart A", "Kart B"):
                h = FinansHesabi(
                    hesap_adi=f"{ad} KK", hesap_turu="KREDİ KARTI", alt_hesap_turu="KREDI_KARTI",
                    banka_karti_id=banka.id, acilis_bakiyesi=D("-1000.00"), aktif=True,
                )
                s.add(h)
                s.flush()
                k = KrediKartiTanimi(
                    banka_karti_id=banka.id, kart_adi=ad, hesap_kesim_gunu=8, son_odeme_gunu=18,
                    bagli_hesap_id=h.id, aktif=True,
                )
                s.add(k)
                s.flush()
                self.kartlar.append((int(k.id), int(h.id)))
            self.mevduat = FinansHesabi(
                hesap_adi="Vadesiz", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                banka_karti_id=banka.id, acilis_bakiyesi=D("0"), aktif=True,
            )
            s.add(self.mevduat)
            s.flush()
            self.mevduat_id = int(self.mevduat.id)
            for hid, belge, tutar in (
                (self.kartlar[1][1], "HAG-T1", D("1485.00")),
                (self.mevduat_id, "HAG-T2", D("500.00")),
            ):
                s.add(FinansHareketi(
                    hesap_id=hid, tarih=date(2026, 11, 12), hareket_turu="FATURA ÖDEMESİ",
                    belge_no=belge, tutar=tutar, aciklama="KREDİ KARTIYLA ÖDEME",
                ))

    def tearDown(self):
        self.ort.kapat()

    def _say(self, belge):
        from sqlalchemy import func, select

        from database.database import get_session
        from database.models.finans import FinansHareketi, KrediKartiOdeme

        with get_session() as s:
            fatura = s.scalar(select(func.count()).select_from(FinansHareketi).where(
                FinansHareketi.belge_no == belge, FinansHareketi.hareket_turu == "FATURA ÖDEMESİ"))
            plan = s.scalar(select(func.count()).select_from(KrediKartiOdeme).where(
                KrediKartiOdeme.belge_no == f"KKO-{belge}"))
            kk_odeme = s.scalar(select(func.count()).select_from(FinansHareketi).where(
                FinansHareketi.hareket_turu == "KK ÖDEME"))
            return int(fatura), int(plan), int(kk_odeme)

    def test_plana_bir_kez_baglanir_yeni_borc_uretmez(self):
        from database.database import get_session
        from database.finans_service import FinansService
        from database.kk_fatura_odeme_plan_service import fatura_odemesi_plana_bagla
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService
        from database.models.finans import FinansHesabi

        kart_b, hesap_b = self.kartlar[1]
        with get_session() as s:
            ledger_once = FinansService.bakiye(s.get(FinansHesabi, hesap_b))
            r1 = fatura_odemesi_plana_bagla(s, belge_no="HAG-T1", cari_id=None)
        self.assertEqual(r1["durum"], "yazildi")
        with get_session() as s:
            r2 = fatura_odemesi_plana_bagla(s, belge_no="HAG-T1", cari_id=None)
        self.assertEqual(r2["durum"], "zaten_var")
        self.assertEqual(self._say("HAG-T1"), (1, 1, 0))
        with get_session() as s:
            self.assertEqual(FinansService.bakiye(s.get(FinansHesabi, hesap_b)), ledger_once)
            veri = KrediKartiEkstreService.donem_borclari(s, kart_ids=[kart_b])[kart_b]
            toplam = sum((g["toplam"] for g in veri["donemler"].values()), Decimal_sifir())
        self.assertEqual(toplam, D("1485.00"))

    def test_dogru_karta_gider_diger_kart_bos(self):
        from database.database import get_session
        from database.kk_fatura_odeme_plan_service import fatura_odemesi_plana_bagla
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService

        kart_a, _ = self.kartlar[0]
        kart_b, _ = self.kartlar[1]
        with get_session() as s:
            fatura_odemesi_plana_bagla(s, belge_no="HAG-T1")
        with get_session() as s:
            veri = KrediKartiEkstreService.donem_borclari(s, kart_ids=[kart_a, kart_b])
            ta = sum((g["toplam"] for g in veri[kart_a]["donemler"].values()), Decimal_sifir())
            tb = sum((g["toplam"] for g in veri[kart_b]["donemler"].values()), Decimal_sifir())
        self.assertEqual(ta, D("0"))
        self.assertEqual(tb, D("1485.00"))

    def test_kart_olmayan_hesap_plana_baglanmaz(self):
        from database.database import get_session
        from database.kk_fatura_odeme_plan_service import fatura_odemesi_plana_bagla

        with get_session() as s:
            r = fatura_odemesi_plana_bagla(s, belge_no="HAG-T2")
        self.assertEqual(r["durum"], "hareket_yok")
        self.assertEqual(self._say("HAG-T2"), (1, 0, 0))

    def test_iptal_notr_satiri_ve_plani_kaldirir(self):
        from sqlalchemy import select

        from database.database import get_session
        from database.kk_fatura_odeme_plan_service import (
            fatura_odeme_plani_iptal,
            fatura_odemesi_plana_bagla,
        )
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService
        from database.models.finans import FinansHareketi

        kart_b, _ = self.kartlar[1]
        with get_session() as s:
            fatura_odemesi_plana_bagla(s, belge_no="HAG-T1")
        with get_session() as s:
            self.assertEqual(fatura_odeme_plani_iptal(s, "HAG-T1"), 1)
        with get_session() as s:
            notr = s.scalars(select(FinansHareketi).where(FinansHareketi.hareket_turu == "KK TAKSİT")).all()
            self.assertEqual(len(notr), 0)
            veri = KrediKartiEkstreService.donem_borclari(s, kart_ids=[kart_b])[kart_b]
            toplam = sum((g["toplam"] for g in veri["donemler"].values()), Decimal_sifir())
        self.assertEqual(toplam, D("0"))
        self.assertEqual(self._say("HAG-T1")[0], 1)  # defter satırına dokunulmaz


class KartEkranOdemeEtiketiTest(unittest.TestCase):
    def setUp(self):
        from database.database import get_session
        from database.models.finans import (
            BankaKarti, FinansHareketi, FinansHesabi, KrediKartiEkstre, KrediKartiEkstreOdeme,
            KrediKartiTanimi,
        )

        self.ort = StokOrtami("kk_odeme_etiket")
        with get_session() as s:
            banka = BankaKarti(banka_adi="QNB", aktif=True)
            s.add(banka)
            s.flush()
            kasa = FinansHesabi(hesap_adi="QNB KMH", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                                banka_karti_id=banka.id, acilis_bakiyesi=D("0"), aktif=True)
            kart = FinansHesabi(hesap_adi="QNB Troy", hesap_turu="KREDİ KARTI",
                                alt_hesap_turu="KREDI_KARTI", banka_karti_id=banka.id,
                                acilis_bakiyesi=D("0"), aktif=True)
            s.add_all([kasa, kart])
            s.flush()
            kk = KrediKartiTanimi(banka_karti_id=banka.id, kart_adi="Troy", hesap_kesim_gunu=8,
                                  son_odeme_gunu=18, bagli_hesap_id=kart.id, aktif=True)
            s.add(kk)
            s.flush()
            e = KrediKartiEkstre(kredi_karti_id=kk.id, kesim_tarihi=date(2026, 11, 8),
                                 donem_baslangic=date(2026, 10, 9), donem_bitis=date(2026, 11, 8),
                                 toplam_borc=D("1000"), odenen=D("0"), kalan=D("1000"))
            s.add(e)
            s.flush()
            s.add(KrediKartiEkstreOdeme(ekstre_id=e.id, belge_no="KKE-T-1", tarih=date(2026, 11, 18),
                                        tutar=D("2500.00"), finans_hesap_id=kasa.id,
                                        finans_belge_no="KKE-T-1", kart_hesap_id=kart.id,
                                        fazla_odeme=D("1500.00"), istek_anahtari="t-1"))
            for hid in (kasa.id, kart.id):
                s.add(FinansHareketi(hesap_id=hid, tarih=date(2026, 11, 18), hareket_turu="KK EKSTRE ÖDEME",
                                     belge_no="KKE-T-1", tutar=D("2500.00"), aciklama="ekstre"))
            self.kart_id = int(kk.id)
            self.banka_id = int(banka.id)

    def tearDown(self):
        self.ort.kapat()

    def test_karttaki_odeme_satiri_banka_ve_ekstreyi_gosterir(self):
        from database.finans_service import FinansService

        hs = FinansService.kredi_karti_birlesik_hareketler(
            self.banka_id, kredi_karti_id=self.kart_id)
        satir = [h for h in hs if h["belge_no"] == "KKE-T-1"]
        self.assertEqual(len(satir), 1)  # ana tutar tek satır
        s = satir[0]
        self.assertEqual(s["tutar"], D("2500.00"))
        self.assertEqual(s["borc_yonu"], -1)  # borcu azaltır
        self.assertEqual(s["ekstre_odeme"]["kaynak_hesap_adi"], "QNB KMH")
        self.assertEqual(s["ekstre_odeme"]["kapatilan_ekstreler"], [date(2026, 11, 8)])
        self.assertEqual(s["ekstre_odeme"]["fazla_odeme"], D("1500.00"))
        self.assertIn("QNB KMH", s["durum_etiket"])
        self.assertIn("08.11.2026", s["durum_etiket"])


def Decimal_sifir():
    return D("0")


if __name__ == "__main__":
    unittest.main()
