"""KMH ay sonu planı — canlı firmaya yazmaz."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D

from sqlalchemy import func, select

from database.database import get_session
from database.kmh_ay_sonu_plan_service import (
    acik_kmh_borcu,
    ay_sonu,
    kmh_borc_ode,
    kmh_nitelikli,
    plan_durumu,
    planlari_hesapla,
)
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi
from tests.stok_test_ortami import StokOrtami


class AySonuTarihTest(unittest.TestCase):
    def test_ay_sonu_subat_artik_yil_degisimi(self):
        self.assertEqual(ay_sonu(date(2026, 12, 16)), date(2026, 12, 31))
        self.assertEqual(ay_sonu(date(2027, 1, 3)), date(2027, 1, 31))
        self.assertEqual(ay_sonu(date(2026, 2, 1)), date(2026, 2, 28))
        self.assertEqual(ay_sonu(date(2024, 2, 10)), date(2024, 2, 29))

    def test_acik_borc_isaret(self):
        self.assertEqual(acik_kmh_borcu(D("-15719.54")), D("15719.54"))
        self.assertEqual(acik_kmh_borcu(D("100")), D("0.00"))
        self.assertEqual(acik_kmh_borcu(D("0")), D("0.00"))

    def test_plan_durumu_vade_gecmis_degil(self):
        self.assertEqual(plan_durumu(date(2026, 12, 31), date(2026, 12, 16), D("10")), "Planlandı")
        self.assertEqual(plan_durumu(date(2026, 12, 31), date(2026, 12, 31), D("10")), "Bugün")
        self.assertEqual(plan_durumu(date(2026, 11, 30), date(2026, 12, 1), D("10")), "Plan tarihi geçti")


class PlanHesapTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kmh_plan")
        with get_session() as s:
            kart = BankaKarti(banka_adi="Akbank", kmh_limiti=D("50000"), aktif=True)
            s.add(kart)
            s.flush()
            kmh = FinansHesabi(
                hesap_adi="Akbank Mevduat/KMH", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=kart.id, acilis_bakiyesi=D("0"), aktif=True, para_birimi="TRY",
            )
            mev = FinansHesabi(
                hesap_adi="Akbank Artı", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                banka_karti_id=kart.id, acilis_bakiyesi=D("0"), aktif=True, para_birimi="TRY",
            )
            kasa = FinansHesabi(
                hesap_adi="Kasa", hesap_turu="KASA", acilis_bakiyesi=D("100000"), aktif=True,
            )
            s.add_all([kmh, mev, kasa])
            s.flush()
            self.kmh_id = int(kmh.id)
            self.mev_id = int(mev.id)
            self.kasa_id = int(kasa.id)
            self.kart_id = int(kart.id)
            s.add(FinansHareketi(
                hesap_id=kmh.id, tarih=date(2026, 12, 10), hareket_turu="BANKA ÇIKIŞ",
                belge_no="BC-KMH-1", tutar=D("15719.54"), para_birimi="TRY",
            ))
            s.add(FinansHareketi(
                hesap_id=mev.id, tarih=date(2026, 12, 10), hareket_turu="BANKA GİRİŞ",
                belge_no="BG-ARTI", tutar=D("20000"), para_birimi="TRY",
            ))
            s.flush()

    def tearDown(self):
        self.ort.kapat()

    def test_mevduat_kmh_limit_ile_nitelikli(self):
        with get_session() as s:
            h = s.get(FinansHesabi, self.kmh_id)
            kart = s.get(BankaKarti, self.kart_id)
            self.assertTrue(kmh_nitelikli(h, kart))
            m = s.get(FinansHesabi, self.mev_id)
            self.assertFalse(kmh_nitelikli(m, kart))
            self.assertEqual((m.alt_hesap_turu or "").upper(), "MEVDUAT")

    def test_plan_tutar_ve_arti_mahsup_yok(self):
        p = planlari_hesapla(date(2026, 12, 16))
        self.assertEqual(p["plan_tarihi"], date(2026, 12, 31))
        self.assertEqual(len(p["satirlar"]), 1)
        self.assertEqual(p["satirlar"][0]["acik_borc"], D("15719.54"))
        self.assertEqual(p["toplam_try"], D("15719.54"))

    def test_tarihsel_sonraki_odeme_kapatmaz(self):
        with get_session() as s:
            s.add(FinansHareketi(
                hesap_id=self.kmh_id, tarih=date(2026, 12, 20), hareket_turu="BANKA GİRİŞ",
                belge_no="BG-KISMI", tutar=D("5000"), para_birimi="TRY",
            ))
            s.flush()
        p16 = planlari_hesapla(date(2026, 12, 16))
        p20 = planlari_hesapla(date(2026, 12, 20))
        self.assertEqual(p16["satirlar"][0]["acik_borc"], D("15719.54"))
        self.assertEqual(p20["satirlar"][0]["acik_borc"], D("10719.54"))

    def test_odeme_cift_hareket_yok_ve_plan_yenilenir(self):
        with get_session() as s:
            once = int(s.scalar(select(func.count()).select_from(FinansHareketi)) or 0)
        sonuc = kmh_borc_ode(
            kaynak_hesap_id=self.kasa_id,
            hedef_kmh_hesap_id=self.kmh_id,
            tarih=date(2026, 12, 16),
            tutar=D("5000"),
            istek_anahtari="kmh-test-1",
        )
        self.assertEqual(sonuc["sonra_borc"], D("10719.54"))
        p = planlari_hesapla(date(2026, 12, 16))
        self.assertEqual(p["satirlar"][0]["acik_borc"], D("10719.54"))
        with get_session() as s:
            sonra = int(s.scalar(select(func.count()).select_from(FinansHareketi)) or 0)
        self.assertEqual(sonra, once + 2)
        # Aynı istek anahtarı ikinci hareket üretmez
        tekrar = kmh_borc_ode(
            kaynak_hesap_id=self.kasa_id,
            hedef_kmh_hesap_id=self.kmh_id,
            tarih=date(2026, 12, 16),
            tutar=D("5000"),
            istek_anahtari="kmh-test-1",
        )
        self.assertTrue(tekrar.get("yinelenen"))
        self.assertEqual(tekrar["belge_no"], sonuc["belge_no"])
        with get_session() as s:
            sonra2 = int(s.scalar(select(func.count()).select_from(FinansHareketi)) or 0)
        self.assertEqual(sonra2, sonra)

    def test_fazla_odeme_borc_negatif_olmaz(self):
        sonuc = kmh_borc_ode(
            kaynak_hesap_id=self.kasa_id,
            hedef_kmh_hesap_id=self.kmh_id,
            tarih=date(2026, 12, 16),
            tutar=D("20000"),
            istek_anahtari="kmh-fazla-1",
        )
        self.assertEqual(sonuc["sonra_borc"], D("0.00"))
        self.assertEqual(sonuc["fazla_mevduat"], D("4280.46"))
        p = planlari_hesapla(date(2026, 12, 16))
        self.assertEqual(p["satirlar"], [])

    def test_odeme_silinince_plan_geri_gelir(self):
        from database.finans_service import FinansService

        sonuc = kmh_borc_ode(
            kaynak_hesap_id=self.kasa_id,
            hedef_kmh_hesap_id=self.kmh_id,
            tarih=date(2026, 12, 16),
            tutar=D("15719.54"),
            istek_anahtari="kmh-tam-1",
        )
        self.assertEqual(planlari_hesapla(date(2026, 12, 16))["satirlar"], [])
        with get_session() as s:
            FinansService._finans_hareketlerini_sil(s, sonuc["belge_no"])
            s.flush()
        p = planlari_hesapla(date(2026, 12, 16))
        self.assertEqual(p["satirlar"][0]["acik_borc"], D("15719.54"))

    def test_ay_degisiminde_tek_yuk(self):
        p_ara = planlari_hesapla(date(2026, 12, 16))
        p_ocak = planlari_hesapla(date(2027, 1, 5))
        self.assertEqual(p_ara["plan_tarihi"], date(2026, 12, 31))
        self.assertEqual(p_ocak["plan_tarihi"], date(2027, 1, 31))
        self.assertEqual(p_ara["toplam_try"], p_ocak["toplam_try"])
        self.assertEqual(len(p_ocak["satirlar"]), 1)

    def test_yenileme_plan_cogalmaz(self):
        a = planlari_hesapla(date(2026, 12, 16))
        b = planlari_hesapla(date(2026, 12, 16))
        self.assertEqual(len(a["satirlar"]), len(b["satirlar"]))
        self.assertEqual(a["satirlar"][0]["anahtar"], b["satirlar"][0]["anahtar"])


class OzetTakvimTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kmh_ozet")
        with get_session() as s:
            kart = BankaKarti(banka_adi="Akbank", kmh_limiti=D("80000"), aktif=True)
            s.add(kart)
            s.flush()
            kmh = FinansHesabi(
                hesap_adi="KMH Hesap", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=kart.id, acilis_bakiyesi=D("-12000"), aktif=True,
            )
            mev = FinansHesabi(
                hesap_adi="Ayrı mevduat", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                banka_karti_id=kart.id, acilis_bakiyesi=D("3000"), aktif=True,
            )
            s.add_all([kmh, mev])
            s.flush()

    def tearDown(self):
        self.ort.kapat()

    def test_giris_ay1_ile_takvim_kmh_esit(self):
        from database import giris_ozet_service as go
        from database import odeme_takvimi_service as ots

        go.onbellegi_temizle()
        gun = date(2026, 12, 16)
        oz = go.hesapla(gun, bugun=gun)
        borc = oz["borc"]
        kmh_ozet = D(str(borc.get("kmh") or 0))
        kmh_ay1 = D(str({r["kod"]: r for r in borc["satirlar"]}[go.KMH]["ay1"]))
        self.assertEqual(borc["toplam"]["vadesiz"], D("0.00"))
        takvim = ots.hesapla(gun)
        kmh_takvim = sum(
            (k["kalan"] for k in takvim["aylar"][0]["kalemler"] if k["kaynak"] == ots.KAYNAK_KMH),
            D("0"),
        )
        self.assertEqual(kmh_ozet, D("12000.00"))
        self.assertEqual(kmh_ay1, kmh_ozet)
        self.assertEqual(kmh_takvim, kmh_ozet)
        self.assertEqual(D(str(oz["likit"]["likit"])), D("3000.00"))
        k = oz["karsilama"]
        self.assertEqual(D(str(k["odeme"])), D(str(borc["toplam"]["ay1"])))
        self.assertEqual(D(str(k["likit"])), D("3000.00"))
        self.assertFalse(any(k.get("gecikmis") for k in takvim["aylar"][0]["kalemler"] if k["kaynak"] == ots.KAYNAK_KMH))
        # gelecek aylara kopya yok
        for ay in takvim["aylar"][1:]:
            self.assertFalse(any(k["kaynak"] == ots.KAYNAK_KMH for k in ay["kalemler"]))


if __name__ == "__main__":
    unittest.main()
