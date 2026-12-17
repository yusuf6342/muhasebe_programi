"""Kart son ödeme tarihi: kesim ≠ son ödeme (ödeme takvimi / Aylara Göre Ödeme Durumu)."""
from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D

from sqlalchemy import select

from database import odeme_takvimi_service as ots
from database.database import get_session
from database.kredi_karti_ekstre_service import KrediKartiEkstreService as E
from database.models.finans import (
    BankaKarti,
    FinansHesabi,
    KrediKartiEkstre,
    KrediKartiOdeme,
    KrediKartiOdemeTaksit,
    KrediKartiTanimi,
)
from database.odeme_durumu_service import OdemeDurumuService as ODS
from tests.stok_test_ortami import StokOrtami

BUGUN = date(2026, 12, 14)


class SonOdemeKuralTest(unittest.TestCase):
    """Saf tarih kuralı: gerçek takvim, sabit gün ile kesimden sonra gün karışmaz."""

    def _kart(self, kesim, sonra=None, gun=None):
        return {"hesap_kesim_gunu": kesim, "kesimden_sonra_odeme_gun": sonra, "son_odeme_gunu": gun}

    def test_kesim_arti_gun_ay_yil_subat_ve_artik_yil(self):
        k = self._kart(26, sonra=5)
        self.assertEqual(E.son_odeme_hesapla(date(2026, 12, 26), k), date(2026, 12, 31))
        self.assertEqual(E.son_odeme_hesapla(date(2026, 12, 29), self._kart(29, sonra=5)), date(2027, 1, 3))
        self.assertEqual(E.son_odeme_hesapla(date(2027, 2, 26), k), date(2027, 3, 3))      # Şubat 28 gün
        self.assertEqual(E.son_odeme_hesapla(date(2028, 2, 26), k), date(2028, 3, 2))      # artık yıl
        self.assertEqual(E.son_odeme_hesapla(date(2026, 4, 26), k), date(2026, 5, 1))

    def test_sabit_gun_tanimi_kesimden_sonra_gunle_karismaz(self):
        # kesim 10, sabit son ödeme günü 15 → aynı ay 15
        self.assertEqual(E.son_odeme_hesapla(date(2026, 12, 10), self._kart(10, gun=15)), date(2026, 12, 15))
        # kesim 30, sabit gün 10 → ertesi ayın 10'u
        self.assertEqual(E.son_odeme_hesapla(date(2026, 12, 30), self._kart(30, gun=10)), date(2027, 1, 10))

    def test_kural_yoksa_tahmin_edilmez(self):
        self.assertIsNone(E.son_odeme_hesapla(date(2026, 12, 10), self._kart(10)))

    def test_dogrulanmis_son_odeme_kesimden_sonra_olmali(self):
        kesim = date(2026, 12, 26)
        self.assertFalse(E.son_odeme_dogrulanmis_mi(kesim, kesim))
        self.assertFalse(E.son_odeme_dogrulanmis_mi(kesim, date(2026, 12, 20)))
        self.assertFalse(E.son_odeme_dogrulanmis_mi(kesim, None))
        self.assertTrue(E.son_odeme_dogrulanmis_mi(kesim, date(2026, 12, 27)))


class SonOdemeTakvimTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kart_son_odeme")
        with get_session() as s:
            banka = BankaKarti(banka_adi="Yapı Kredi", sube="Merkez", aktif=True)
            s.add(banka)
            s.flush()
            for ad in ("YK KK", "Enpara KK"):
                s.add(FinansHesabi(hesap_adi=ad, hesap_turu="BANKA", alt_hesap_turu="KREDI_KARTI",
                                   banka_karti_id=banka.id, acilis_bakiyesi=D("0"), aktif=True))
            self.banka_id = int(banka.id)
        self._no = 0

    def tearDown(self):
        self.ort.kapat()

    def kart(self, ad, kesim, **ek) -> int:
        with get_session() as s:
            k = KrediKartiTanimi(banka_karti_id=self.banka_id, kart_adi=ad, hesap_kesim_gunu=kesim,
                                 aktif=True, **ek)
            s.add(k)
            s.flush()
            return int(k.id)

    def harcama(self, kart_id, tarih, tutar):
        self._no += 1
        with get_session() as s:
            o = KrediKartiOdeme(belge_no=f"KKO-SO-{self._no}", tarih=tarih, vade_tarihi=tarih,
                                banka_karti_id=self.banka_id, kredi_karti_id=kart_id,
                                cari_id=self.ort.ted_id, cekim_turu="TEK_CEKIM", taksit_sayisi=1,
                                tutar=D(tutar), durum="AÇIK")
            s.add(o)
            s.flush()
            s.add(KrediKartiOdemeTaksit(odeme_id=o.id, taksit_no=1, vade_tarihi=tarih, tutar=D(tutar)))

    def ekstre_satiri(self, kart_id, kesim, son, manuel, tutar):
        with get_session() as s:
            s.add(KrediKartiEkstre(
                kredi_karti_id=kart_id, kesim_tarihi=kesim, donem_baslangic=date(2026, 11, 27),
                donem_bitis=kesim, son_odeme_tarihi=son, son_odeme_manuel=manuel,
                durum="KESILMEMIS", toplam_borc=D(tutar), odenen=D("0"), kalan=D(tutar)))

    def kart_kalemi(self, bugun, hesap):
        v = ots.hesapla(bugun)
        for a in v["aylar"]:
            for k in a["kalemler"]:
                if k["hesap"] == hesap:
                    return k, v
        return None, v

    def test_yapi_kredi_kesim_26_arti_5_gun_31_aralik(self):
        kid = self.kart("YK Ticari", 26, kesimden_sonra_odeme_gun=5)
        self.harcama(kid, date(2026, 12, 3), "153996.67")
        # Sızıntı: kesim günü son ödeme alanına manuel kilitlenmiş
        self.ekstre_satiri(kid, date(2026, 12, 26), date(2026, 12, 26), True, "153996.67")
        kalem, v = self.kart_kalemi(BUGUN, "YK Ticari")
        self.assertEqual(kalem["kesim"], date(2026, 12, 26))
        self.assertEqual(kalem["tarih"], date(2026, 12, 31))
        self.assertEqual(kalem["son_odeme"], date(2026, 12, 31))
        self.assertEqual(kalem["kalan"], D("153996.67"))
        aralik = next(a for a in v["aylar"] if a["ay"] == 12) if "ay" in v["aylar"][0] else v["aylar"][0]
        self.assertEqual(aralik["toplam"], D("153996.67"))

    def test_aylara_gore_odeme_durumu_ayni_tarih_ve_kalan_gun(self):
        kid = self.kart("YK Ticari", 26, kesimden_sonra_odeme_gun=5)
        self.harcama(kid, date(2026, 12, 3), "1000")
        self.ekstre_satiri(kid, date(2026, 12, 26), date(2026, 12, 26), True, "1000")
        satirlar = [s for s in ODS._kk_satirlari(bugun=BUGUN) if s["kart_adi"] == "YK Ticari"]
        self.assertEqual(len(satirlar), 1)
        self.assertEqual(satirlar[0]["due_date"], date(2026, 12, 31))
        self.assertEqual(satirlar[0]["kesim_tarihi"], date(2026, 12, 26))
        self.assertEqual((satirlar[0]["due_date"] - BUGUN).days, 17)
        self.assertEqual(satirlar[0]["payment_month"], (2026, 12))

    def test_kayitli_dogrulanmis_son_odeme_korunur(self):
        kid = self.kart("YK Ticari", 26, kesimden_sonra_odeme_gun=5)
        self.harcama(kid, date(2026, 12, 3), "1000")
        self.ekstre_satiri(kid, date(2026, 12, 26), date(2026, 12, 30), True, "1000")
        kalem, _ = self.kart_kalemi(BUGUN, "YK Ticari")
        self.assertEqual(kalem["tarih"], date(2026, 12, 30))

    def test_diger_kart_kendi_kuraliyla_kalir(self):
        yk = self.kart("YK Ticari", 26, kesimden_sonra_odeme_gun=5)
        en = self.kart("Enpara Sirket", 16, son_odeme_gunu=26)
        self.harcama(yk, date(2026, 12, 3), "1000")
        self.harcama(en, date(2026, 12, 3), "2000")
        self.ekstre_satiri(yk, date(2026, 12, 26), date(2026, 12, 26), True, "1000")
        k_en, _ = self.kart_kalemi(BUGUN, "Enpara Sirket")
        k_yk, _ = self.kart_kalemi(BUGUN, "YK Ticari")
        self.assertEqual(k_en["tarih"], date(2026, 12, 26))   # kendi sabit günü: 26 Aralık
        self.assertEqual(k_yk["tarih"], date(2026, 12, 31))

    def test_bugun_gecikmis_sayilmaz_ertesi_gun_gecikmis(self):
        kid = self.kart("YK Ticari", 26, kesimden_sonra_odeme_gun=5)
        self.harcama(kid, date(2026, 11, 3), "1000")      # kesim 26.11 → son ödeme 01.12
        k_bugun, _ = self.kart_kalemi(date(2026, 12, 1), "YK Ticari")
        self.assertEqual(k_bugun["tarih"], date(2026, 12, 1))
        self.assertFalse(k_bugun["gecikmis"])
        k_ertesi, v = self.kart_kalemi(date(2026, 12, 2), "YK Ticari")
        kalemler = [k_ertesi] if k_ertesi else []
        kalemler += [g for g in v["gecmis"] if g["hesap"] == "YK Ticari"]
        self.assertEqual(len(kalemler), 1)
        self.assertTrue(kalemler[0]["gecikmis"])

    def test_tekrar_hesaplama_tarihi_kaydirmaz_ve_mukerrer_uretmez(self):
        kid = self.kart("YK Ticari", 26, kesimden_sonra_odeme_gun=5)
        self.harcama(kid, date(2026, 12, 3), "1000")
        self.ekstre_satiri(kid, date(2026, 12, 26), date(2026, 12, 26), True, "1000")
        for _ in range(3):
            E.ekstreleri_hesapla(bugun=BUGUN, yaz=True)
            kalem, v = self.kart_kalemi(BUGUN, "YK Ticari")
            self.assertEqual(kalem["tarih"], date(2026, 12, 31))
        with get_session() as s:
            ekstreler = s.scalars(select(KrediKartiEkstre).where(
                KrediKartiEkstre.kredi_karti_id == kid,
                KrediKartiEkstre.kesim_tarihi == date(2026, 12, 26))).all()
            self.assertEqual(len(ekstreler), 1)
            self.assertEqual(ekstreler[0].son_odeme_tarihi, date(2026, 12, 31))
        satirlar = [s for s in ODS._kk_satirlari(bugun=BUGUN) if s["kart_adi"] == "YK Ticari"]
        self.assertEqual(len(satirlar), 1)

    def test_eksik_tarih_kesim_vade_yerine_kullanilmaz(self):
        kid = self.kart("Kuralsiz", 10)
        self.harcama(kid, date(2026, 12, 5), "500")
        _k, v = self.kart_kalemi(BUGUN, "Kuralsiz")
        self.assertTrue(any(e["ad"].startswith("Kuralsiz") for e in v["eksikler"]))
        self.assertFalse(any(k["hesap"] == "Kuralsiz" and k["gecikmis"] for a in v["aylar"] for k in a["kalemler"]))

    def test_ekstre_son_odeme_duzelt_kesim_gunune_izin_vermez(self):
        kid = self.kart("YK Ticari", 26, kesimden_sonra_odeme_gun=5)
        self.harcama(kid, date(2026, 12, 3), "1000")
        self.ekstre_satiri(kid, date(2026, 12, 26), None, False, "1000")
        with get_session() as s:
            ek = s.scalar(select(KrediKartiEkstre).where(KrediKartiEkstre.kredi_karti_id == kid))
            eid = int(ek.id)
        from unittest.mock import patch

        with patch("database.kredi_karti_ekstre_service.yazma_zorunlu"):
            with self.assertRaises(ValueError):
                E.ekstre_son_odeme_duzelt(eid, date(2026, 12, 26))
            r = E.ekstre_son_odeme_duzelt(eid, date(2026, 12, 30))
        self.assertEqual(r["yeni_son_odeme"], date(2026, 12, 30))


if __name__ == "__main__":
    unittest.main()
