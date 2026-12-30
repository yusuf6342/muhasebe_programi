"""Kâr/zarar tablosu: dönem sınırları, formül ve kaynak mutabakatı."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.kar_zarar_tablo_service import gider_gosterim_tutari, tablo_satirlarini_kur
from database.rapor_donem import alti_donem, donem_hesap_araligi, donem_takvim
from tests.stok_test_ortami import StokOrtami

D = Decimal


class DonemSinirlariTest(unittest.TestCase):
    def test_ornek_25_aralik(self):
        g = date(2026, 12, 25)
        self.assertEqual(donem_takvim("bugun", g), (g, g))
        self.assertEqual(donem_takvim("bu_hafta", g), (date(2026, 12, 21), date(2026, 12, 27)))
        self.assertEqual(donem_takvim("gecen_hafta", g), (date(2026, 12, 14), date(2026, 12, 20)))
        self.assertEqual(donem_takvim("bu_ay", g), (date(2026, 12, 1), date(2026, 12, 31)))
        self.assertEqual(donem_takvim("gecen_ay", g), (date(2026, 11, 1), date(2026, 11, 30)))
        self.assertEqual(donem_takvim("bu_yil", g), (date(2026, 1, 1), date(2026, 12, 31)))
        self.assertEqual(donem_hesap_araligi("bu_ay", g), (date(2026, 12, 1), g))
        self.assertEqual(donem_hesap_araligi("bu_yil", g), (date(2026, 1, 1), g))

    def test_hafta_yil_siniri(self):
        self.assertEqual(
            donem_takvim("bu_hafta", date(2026, 12, 28)),
            (date(2026, 12, 28), date(2027, 1, 3)),
        )
        self.assertEqual(
            donem_takvim("gecen_hafta", date(2026, 12, 28)),
            (date(2026, 12, 21), date(2026, 12, 27)),
        )
        self.assertEqual(
            donem_takvim("bu_hafta", date(2027, 1, 1)),
            (date(2026, 12, 28), date(2027, 1, 3)),
        )
        self.assertEqual(
            donem_hesap_araligi("bu_hafta", date(2027, 1, 1)),
            (date(2026, 12, 28), date(2027, 1, 1)),
        )
        self.assertEqual(len(alti_donem(date(2026, 12, 25))), 6)


class FormulTest(unittest.TestCase):
    def test_ornek_hesap_ve_gider_isareti(self):
        kur = tablo_satirlarini_kur(
            {
                "net_satis": D("10000"),
                "satis_maliyeti": D("6000"),
                "brut_kar": D("4000"),
                "brut_marj": D("40"),
                "hizmet_katki": D("500"),
                "hizmet_gelir": D("500"),
                "hizmet_eksik": D("0"),
                "banka_gelir": D("0"),
                "faaliyet": D("1000"),
                "finansman": D("300"),
                "diger_gider": D("200"),
                "kar_eksik": False,
            }
        )
        h = kur["hucreler"]
        self.assertEqual(h["gider_oncesi"]["tutar"], D("4500.00"))
        self.assertEqual(h["toplam_gider"]["tutar"], D("1500.00"))
        self.assertEqual(h["sonuc"]["tutar"], D("3000.00"))
        self.assertEqual(h["sonuc_oran"]["tutar"], D("30.00"))
        self.assertEqual(h["brut_kar"]["brut_marj"], D("40.00"))
        self.assertEqual(gider_gosterim_tutari(D("100")), D("-100.00"))
        self.assertEqual(gider_gosterim_tutari(D("-20")), D("20.00"))

    def test_toplam_brut_ikinci_gelir_degil_ve_eksik_yuzde_yok(self):
        kur = tablo_satirlarini_kur(
            {
                "net_satis": D("10000"),
                "satis_maliyeti": D("6000"),
                "brut_kar": D("4000"),
                "hizmet_katki": D("600"),
                "hizmet_gelir": D("1000"),
                "hizmet_eksik": D("0"),
                "banka_gelir": D("0"),
                "faaliyet": D("600"),
                "finansman": D("0"),
                "diger_gider": D("0"),
                "kar_eksik": False,
                "toplam_brut_kar": D("4600"),
            }
        )
        self.assertEqual(kur["diger_gelir"], D("600.00"))
        self.assertEqual(kur["gider_oncesi"], D("4600.00"))
        self.assertEqual(kur["sonuc"], D("4000.00"))
        eksik = tablo_satirlarini_kur(
            {
                "net_satis": D("0"),
                "satis_maliyeti": D("0"),
                "brut_kar": D("0"),
                "hizmet_katki": D("0"),
                "hizmet_eksik": D("1000"),
                "banka_gelir": D("0"),
                "faaliyet": D("0"),
                "finansman": D("0"),
                "diger_gider": D("0"),
                "kar_eksik": True,
            }
        )
        self.assertIsNone(eksik["hucreler"]["sonuc_oran"]["tutar"])
        self.assertTrue(eksik["kismi"])
        self.assertEqual(eksik["diger_gelir"], D("0.00"))


class KaynakMutabakatTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kar_zarar")

    def tearDown(self):
        self.ort.kapat()

    def test_satis_kar_analizi_ile_ayni_brut(self):
        from database.kar_zarar_tablo_service import kar_zarar_tablosu
        from database.satis_kar_analiz_service import KarAnalizFiltre, SatisKarAnalizService

        gun = date(2026, 6, 15)
        self.ort.alis(10, 100, date(2026, 6, 1))
        self.ort.satis(2, 250, gun)
        tablo = kar_zarar_tablosu(gun, maliyet_yontemi="FIFO")
        bugun = next(d for d in tablo["donemler"] if d["anahtar"] == "bugun")
        ka = SatisKarAnalizService.analiz(
            KarAnalizFiltre(baslangic=gun, bitis=gun, maliyet_yontemi="FIFO", iadeleri_dahil=True)
        )
        h = bugun["satir"]["hucreler"]
        self.assertEqual(h["net_satis"]["tutar"], D(str(ka.ozet["net_satis"])).quantize(D("0.01")))
        self.assertEqual(h["satis_maliyeti"]["tutar"], D(str(ka.ozet["maliyet"])).quantize(D("0.01")))
        self.assertEqual(h["brut_kar"]["tutar"], D(str(ka.ozet["brut_kar"])).quantize(D("0.01")))
        self.assertEqual(h["brut_kar"]["tutar"], h["net_satis"]["tutar"] - h["satis_maliyeti"]["tutar"])
        self.assertFalse(bugun["uyarilar"])

    def test_baglanti_kopunca_hesaplaniyor_takilmaz_ve_yeniden_hesaplanir(self):
        import time
        import tkinter as tk

        from sqlalchemy.exc import OperationalError

        import kar_zarar_tablo_ui as ui

        kok = tk.Tk()
        kok.withdraw()
        gercek = ui.kar_zarar_tablosu
        kopuk = {"v": True}

        def hesap(*a, **k):
            if kopuk["v"]:
                raise OperationalError("SELECT 1", {}, Exception("server closed the connection unexpectedly"))
            return gercek(*a, **k)

        def baglanti():
            if kopuk["v"]:
                raise ConnectionError("connection refused")
            return True

        def bekle(kosul, sn=20):
            son = time.monotonic() + sn
            while time.monotonic() < son:
                kok.update()
                if kosul():
                    return True
                time.sleep(0.02)
            return False

        def izgara_metni(p):
            return " ".join(p._hucre(d, a)[2] for d in p._tanimlar for a, _e, _t in ui.SATIRLAR)

        try:
            with patch.object(ui, "kar_zarar_tablosu", side_effect=hesap), \
                    patch.object(ui, "_baglanti_var_mi", side_effect=baglanti), \
                    patch.object(ui, "maliyet_izinli", return_value=True), \
                    patch.object(ui, "kar_izinli", return_value=True), \
                    patch.object(ui, "_YENIDEN_DENEME_SN", 0), patch.object(ui, "_YOKLAMA_MS", 100):
                p = ui.KarZararTablosu(kok, kok)
                p.pack()
                self.assertTrue(bekle(lambda: p._baglanti_koptu))
                self.assertNotIn("Hesaplanıyor", p.bilgi.cget("text"))
                self.assertNotIn("Hesaplanıyor", izgara_metni(p))
                self.assertIn("Veritabanı bağlantısı kesildi", p.uyari.cget("text"))
                kopuk["v"] = False
                self.assertTrue(bekle(lambda: p._tablo is not None and not p._calisiyor))
                self.assertIn("Son güncelleme", p.bilgi.cget("text"))
                kopuk["v"] = True
                p.yenile(zorla=True)
                self.assertTrue(bekle(lambda: p._baglanti_koptu))
                self.assertIsNone(p._tablo)
                self.assertNotIn("Hesaplanıyor", p.bilgi.cget("text"))
                kopuk["v"] = False
                p.yenile(zorla=True)
                self.assertTrue(bekle(lambda: p._tablo is not None and not p._calisiyor))
                self.assertIn("Son güncelleme", p.bilgi.cget("text"))
        finally:
            kok.destroy()

    def test_varsayilan_giris_yeni_panel(self):
        import ana_panel_ui

        with patch.object(ana_panel_ui, "eski_giris_dashboard_goster") as eski:
            with patch("giris_paneli_ui.giris_paneli_goster") as yeni:
                with patch.dict(os.environ, {"CIN_ESKI_GIRIS": "1"}):
                    ana_panel_ui.giris_dashboard_goster(object())
        yeni.assert_called_once()
        eski.assert_not_called()


if __name__ == "__main__":
    unittest.main()
