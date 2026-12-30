"""Kâr/zarar tablosu: altı dönem mutabakatı, dinamik gelir/gider, çıktı ve ekran durumları."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from database import kar_zarar_tablo_service as K
from database.database import get_session
from database.models.finans import FinansHareketi, FinansHesabi, GelirFisi, GiderFisi
from database.models.hizmet import HizmetHareketi, HizmetKarti
from database.rapor_donem import donem_takvim
from tests.stok_test_ortami import StokOrtami

D = Decimal
GUN = date(2026, 6, 17)  # çarşamba


def _donem(tablo, anahtar):
    return next(d for d in tablo["donemler"] if d["anahtar"] == anahtar)


def _t(tablo, anahtar, satir):
    return _donem(tablo, anahtar)["satir"]["hucreler"][satir]["tutar"]


class SinirTest(unittest.TestCase):
    def test_pazar_artik_yil_ay_sonu(self):
        self.assertEqual(donem_takvim("bu_hafta", date(2026, 12, 27)), (date(2026, 12, 21), date(2026, 12, 27)))
        self.assertEqual(donem_takvim("bu_ay", date(2028, 2, 10)), (date(2028, 2, 1), date(2028, 2, 29)))
        self.assertEqual(donem_takvim("gecen_ay", date(2027, 3, 31)), (date(2027, 2, 1), date(2027, 2, 28)))
        self.assertEqual(donem_takvim("gecen_ay", date(2027, 1, 1)), (date(2026, 12, 1), date(2026, 12, 31)))

    def test_negatif_satis_ve_gider_iadesi(self):
        k = K.tablo_satirlarini_kur({"net_satis": D("-100"), "satis_maliyeti": D("-60"), "brut_kar": D("-40")})
        self.assertIsNone(k["hucreler"]["sonuc_oran"]["tutar"])
        self.assertFalse(k["kismi"])
        k = K.tablo_satirlarini_kur({"net_satis": D("1000"), "satis_maliyeti": D("600"), "brut_kar": D("400"),
                                     "faaliyet": D("-20")})
        self.assertEqual(k["sonuc"], D("420.00"))

    def test_kismi_aktarim_yalniz_bagli_payi_duser(self):
        from database.gelir_gider_kaynak import gelir_gider_ozeti

        g = {"kaynak": "gider_fis", "kaynak_id": 5, "satir_id": 5, "belge_no": "G5", "tarih": GUN,
             "net": D("1000"), "ana_grup_kod": "ISLETME", "ana_grup_ad": "İşletme", "alt_grup_kod": "1",
             "alt_grup_ad": "a", "sonuc_yeri": "O", "siniflandirilmamis": False, "hizmet_id": 1}
        a = {"id": 1, "tarih": GUN, "belge_no": "MD1", "kaynak": "gider_fis", "kaynak_id": 5, "kaynak_no": "G5",
             "tutar": D("400"), "satirlar": [(5, D("400"))]}
        kayit = {"banka": [], "diger_gelir": [], "gider": [g], "belirsiz": [], "aktarim": [a]}
        o = gelir_gider_ozeti(GUN, GUN, kayitlar=kayit)
        self.assertEqual(o["O"], D("600.00"))
        self.assertTrue(o["aktarim_paylari"][0]["bagli"])
        o = gelir_gider_ozeti(GUN, GUN, kayitlar={**kayit, "aktarim": [{**a, "kaynak_id": 99}]})
        self.assertFalse(o["aktarim_paylari"][0]["bagli"])


class OrtamTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kz_ekran")
        K.onbellegi_temizle()

    def tearDown(self):
        K.onbellegi_temizle()
        self.ort.kapat()

    def _kart(self, kod, tur, sinif=None):
        with get_session() as s:
            k = HizmetKarti(hizmet_kodu=kod, hizmet_adi=f"Kart {kod}", hizmet_turu=tur, gider_sinifi=sinif,
                            aktif=True)
            s.add(k)
            s.flush()
            return int(k.id)

    def _gider(self, no, tutar, kart, gun=GUN, tur="HIZMET"):
        with get_session() as s:
            s.add(GiderFisi(belge_no=no, tarih=gun, gider_turu=tur, tutar=D(str(tutar)), hizmet_id=kart,
                            durum="AÇIK"))

    def _hareket(self, kart, no, tutar, isaret=1, tur="MANUEL", gun=GUN):
        with get_session() as s:
            s.add(HizmetHareketi(hizmet_id=kart, tarih=gun, hareket_turu=tur, belge_no=no, miktar=D("1"),
                                 birim_fiyat=D(str(tutar)), kdv_orani=D("0"), tutar=D(str(tutar)), isaret=isaret))


class KaynakTest(OrtamTest):
    def test_alti_donem_satis_kar_analizi_ile_esit(self):
        from database.satis_kar_analiz_service import KarAnalizFiltre, SatisKarAnalizService

        self.ort.alis(100, 10, date(2026, 1, 2))
        for gun in (date(2026, 2, 3), date(2026, 5, 31), date(2026, 6, 1), date(2026, 6, 8), date(2026, 6, 14),
                    date(2026, 6, 15), GUN, date(2026, 6, 18)):
            self.ort.satis(1, 25, gun)
        self.ort.satis(1, 999, GUN, onayla=False)
        for yontem in ("FIFO", "SON ALIŞ FİYATI"):
            tablo = K.kar_zarar_tablosu(GUN, maliyet_yontemi=yontem)
            for d in tablo["donemler"]:
                f = KarAnalizFiltre(baslangic=d["hesap_baslangic"], bitis=d["hesap_bitis"], maliyet_yontemi=yontem,
                                    iadeleri_dahil=True)
                o = SatisKarAnalizService.analiz(f).ozet
                h = d["satir"]["hucreler"]
                self.assertEqual((h["net_satis"]["tutar"], h["satis_maliyeti"]["tutar"], h["brut_kar"]["tutar"]),
                                 (o["net_satis"], o["maliyet"], o["brut_kar"]), (yontem, d["anahtar"]))
            self.assertEqual(_t(tablo, "bugun", "net_satis"), D("25.00"))
            self.assertEqual(_t(tablo, "bu_hafta", "net_satis"), D("50.00"))
            self.assertEqual(_t(tablo, "gecen_hafta", "net_satis"), D("50.00"))
            self.assertEqual(_t(tablo, "bu_yil", "net_satis"), D("175.00"))

    def test_gelir_gider_siniflari_ve_gelir_tablosu_mutabakati(self):
        from database.rapor_service import RaporService

        self.ort.alis(10, 100, date(2026, 6, 1))
        self.ort.satis(5, 400, GUN)
        for i, sinif in enumerate(("ISLETME", "PERSONEL", "ARAC", "FINANS_MALI", None)):
            self._gider(f"G{i}", 100, self._kart(f"K{i}", "GIDER", sinif))
        gelir = self._kart("YG", "GELIR")
        self._hareket(gelir, "Y1", 50)
        self._hareket(gelir, "Y2", 50)
        self._hareket(gelir, "Y3", 20, isaret=-1)
        self._hareket(gelir, "Y4", 700, tur="GELİR FİŞİ")
        self._hareket(gelir, "Y5", 900, tur="AÇILIŞ")
        yeni_gider = self._kart("NG", "GIDER", "ISLETME")
        self._hareket(yeni_gider, "N1", 30, isaret=-1)
        with get_session() as s:
            h = FinansHesabi(hesap_adi="Banka", hesap_turu="BANKA", acilis_bakiyesi=D("100000"), aktif=True)
            s.add(h)
            s.flush()
            s.add(FinansHareketi(hesap_id=h.id, tarih=GUN, hareket_turu="CARİ TAHSİLAT", belge_no="T1",
                                 tutar=D("1000")))
            s.add(FinansHareketi(hesap_id=h.id, tarih=GUN, hareket_turu="CARİ ÖDEME", belge_no="O1",
                                 tutar=D("100")))
            s.add(GelirFisi(belge_no="GF1", tarih=GUN, islem_turu="YENI_GELIR_TURU", tutar=D("40"),
                            finans_hesap_id=h.id, hizmet_id=gelir, tl_karsiligi=D("40")))
        tablo = K.kar_zarar_tablosu(GUN)
        self.assertEqual(_t(tablo, "bugun", "brut_kar"), D("1500.00"))
        self.assertEqual(_t(tablo, "bugun", "diger_gelir"), D("120.00"))
        self.assertEqual(_t(tablo, "bugun", "faaliyet"), D("330.00"))
        self.assertEqual(_t(tablo, "bugun", "finansman"), D("100.00"))
        self.assertEqual(_t(tablo, "bugun", "diger_gider"), D("100.00"))
        self.assertEqual(_t(tablo, "bugun", "sonuc"), D("1090.00"))
        self.assertEqual(_donem(tablo, "bugun")["durum"], "hazir")
        gt = RaporService.gelir_tablosu(GUN, GUN, maliyet_yontemi="FIFO")["ozet"]
        self.assertEqual(D(str(gt["toplam_brut_kar"])), _t(tablo, "bugun", "gider_oncesi"))
        self.assertEqual(D(str(gt["toplam_giderler"])), _t(tablo, "bugun", "toplam_gider"))
        self.assertEqual(D(str(gt["yonetim_sonucu"])), _t(tablo, "bugun", "sonuc"))
        for a, _e, _tur in K.SATIRLAR:
            p = K.hucre_ayrinti(tablo, a, "bugun")
            if p["toplam"] is not None:
                self.assertEqual(p["toplam"], p["hucre"]["tutar"], a)

        self.assertTrue(K.kar_zarar_tablosu(GUN)["onbellekten"])
        self._gider("G9", 20, self._kart("POS", "GIDER", "FINANS_MALI"), tur="POS_KOMISYON")
        yeni = K.kar_zarar_tablosu(GUN)
        self.assertFalse(yeni["onbellekten"])
        self.assertTrue(yeni["sure"]["satis_onbellek"])
        self.assertEqual(_t(yeni, "bugun", "brut_kar"), D("1500.00"))
        self.assertEqual(_t(yeni, "bugun", "finansman"), D("120.00"))
        with get_session() as s:
            s.scalar(select(GelirFisi).where(GelirFisi.belge_no == "GF1")).durum = "IPTAL"
        self.assertEqual(_t(K.kar_zarar_tablosu(GUN), "bugun", "diger_gelir"), D("80.00"))

    def test_belirsiz_hareket_ve_gecmis_tarih(self):
        belirsiz = self._kart("BX", "DIGER")
        self._hareket(belirsiz, "B1", 75)
        self._gider("ESKI", 60, self._kart("E1", "GIDER", "ISLETME"), gun=date(2026, 5, 20))
        tablo = K.kar_zarar_tablosu(GUN)
        b = _donem(tablo, "bugun")
        self.assertEqual(b["durum"], "kismi")
        self.assertEqual(_t(tablo, "bugun", "diger_gelir"), D("0.00"))
        self.assertEqual(_t(tablo, "bu_ay", "toplam_gider"), D("0.00"))
        self.assertEqual(_t(tablo, "gecen_ay", "toplam_gider"), D("60.00"))
        self.assertFalse(b["satir"]["hucreler"]["net_satis"]["kismi"])
        self.assertTrue(b["satir"]["hucreler"]["sonuc"]["kismi"])

    def test_eksik_maliyet_tekil_ve_kapsam(self):
        from database.models.donem import Donem

        self.ort.alis(5, 10, date(2026, 6, 1))
        f = self.ort.satis(2, 30, GUN)
        from database.models.stok import StokHareketi
        from database.models.satis_faturasi import SatisFaturasiSatiri

        with get_session() as s:
            for h in s.scalars(select(StokHareketi).where(StokHareketi.belge_no == f.fatura_no)):
                s.delete(h)
            for l in s.scalars(select(SatisFaturasiSatiri).where(SatisFaturasiSatiri.fatura_id == f.id)):
                l.fifo_birim_maliyeti = D("0")
            s.scalar(select(Donem)).baslangic_tarihi = date(2026, 3, 1)
        tablo = K.kar_zarar_tablosu(GUN)
        self.assertEqual(len(tablo["eksik_maliyet"]), 1)
        e = tablo["eksik_maliyet"][0]
        self.assertEqual(e["belge_id"], f.id)
        self.assertEqual(e["tutar"], D("60.00"))
        self.assertEqual(set(e["donemler"]), {"bugun", "bu_hafta", "bu_ay", "bu_yil"})
        h = _donem(tablo, "bugun")["satir"]["hucreler"]
        self.assertFalse(h["net_satis"]["kismi"])
        self.assertTrue(h["brut_kar"]["kismi"] and h["sonuc"]["kismi"])
        self.assertIsNone(h["sonuc_oran"]["tutar"])
        self.assertTrue(any("Veri kapsamı" in u for u in _donem(tablo, "bu_yil")["uyarilar"]))
        self.assertEqual(_donem(tablo, "gecen_ay")["durum"], "hazir")

    def test_tek_donem_hatasi_ve_yetki(self):
        gercek = K.donem_kaynagi

        def hata(bas, bit, **k):
            if bas == date(2026, 1, 1):
                raise RuntimeError("deneme")
            return gercek(bas, bit, **k)

        with patch.object(K, "donem_kaynagi", side_effect=hata), self.assertLogs("cin_muhasebe.branding.kar_zarar", "ERROR"):
            tablo = K.kar_zarar_tablosu(GUN)
        self.assertEqual(tablo["hatali_donemler"], ["bu_yil"])
        self.assertIsNone(_t(tablo, "bu_yil", "sonuc"))
        self.assertEqual(_t(tablo, "bugun", "sonuc"), D("0.00"))
        from database.session_manager import oturum

        oturum.set_user(user_id=2, kullanici_adi="x", ad_soyad="X", role_kod="KULLANICI", role_ad="K",
                        permissions=set())
        with self.assertRaises(Exception):
            K.hucre_ayrinti(tablo, "sonuc", "bugun")
        with self.assertRaises(Exception):
            K.kar_zarar_tablosu(GUN)


class EkranTest(OrtamTest):
    def setUp(self):
        super().setUp()
        import tkinter as tk

        import kar_zarar_tablo_ui as ui

        self.ui = ui
        self.kok = tk.Tk()
        self.kok.geometry("1640x900")
        self.tercih = tempfile.TemporaryDirectory()
        self.yama = patch.object(ui, "_tercih_yolu", return_value=Path(self.tercih.name) / "o.json")
        self.yama.start()

    def tearDown(self):
        self.kok.destroy()
        self.yama.stop()
        self.tercih.cleanup()
        super().tearDown()

    def bekle(self, kosul, sn=30):
        son = time.monotonic() + sn
        while time.monotonic() < son:
            self.kok.update()
            if kosul():
                return True
            time.sleep(0.02)
        return False

    def panel(self, gun=GUN):
        p = self.ui.KarZararTablosu(self.kok, self.kok)
        p.pack(fill="both", expand=True)
        p.tarih_e.delete(0, "end")
        p.tarih_e.insert(0, gun.strftime("%d.%m.%Y"))
        return p

    def test_yerlesim_secim_olcek_ve_cikti(self):
        self.ort.alis(100, 600, date(2026, 6, 1))
        self.ort.satis(10, 1000, GUN)
        self._gider("G1", 1000, self._kart("A", "GIDER", "ISLETME"))
        p = self.panel()
        self.assertEqual(p._hucre(p._tanimlar[0], "net_satis")[2], "Hesaplanıyor")
        self.assertTrue(self.bekle(lambda: p._tablo is not None and not p._calisiyor))
        self.assertTrue(p.bilgi.cget("text").startswith("Güncel"))
        p._ciz()
        y = p._yerlesim
        self.assertLessEqual(y["gen"], y["alan_g"])
        self.assertLessEqual(y["yuk"], y["alan_y"])
        self.assertFalse(p._yatay.winfo_manager() or p._dikey.winfo_manager())
        self.assertEqual(len(y["satirlar"]), 11)
        with patch.object(self.ui.messagebox, "showinfo") as bilgi:
            self.assertIsNone(p._ayrinti())
            bilgi.assert_called_once()
        istek = p._istek
        p._sec("faaliyet", "bugun")
        govde = y["govde"]
        p._buyut()
        self.assertEqual(self.ui._olcek_oku(), 1)
        self.assertEqual(p._yerlesim["govde"], govde + 2)
        for _ in range(3):
            p._buyut()
        self.assertTrue(p._yatay.winfo_manager() or p._dikey.winfo_manager())
        p._sigdir()
        self.assertEqual(self.ui._olcek_oku(), 0)
        self.assertEqual(p._secili, ("faaliyet", "bugun"))
        self.kok.geometry("1100x700")
        self.bekle(lambda: False, 0.3)
        self.assertEqual(p._istek, istek)
        win = p._ayrinti()
        self.kok.update()
        win.destroy()

        from openpyxl import load_workbook

        yol = str(Path(self.tercih.name) / "k.xlsx")
        self.ui.excel_yaz(p._tablo, yol)
        ws = load_workbook(yol)["Kar Zarar"]
        self.assertEqual(ws["B10"].value, -1000)
        self.assertAlmostEqual(ws["B15"].value, 0.30)
        self.assertEqual(ws["B15"].number_format, "0.00%")
        pdf = Path(self.tercih.name) / "k.pdf"
        self.ui.pdf_yaz(p._tablo, str(pdf))
        self.assertGreater(pdf.stat().st_size, 1000)

    def test_kismi_gorunum(self):
        ui = self.ui
        m, r, e = ui.hucre_gorunumu({"tutar": D("367373.83"), "tur": "kar", "kismi": True})
        self.assertEqual((m, r, e), ("367.373,83", ui._NOTR, "Kısmi"))
        self.assertEqual(ui.hucre_gorunumu({"tutar": D("1"), "tur": "kar"})[1], ui._YESIL)
        self.assertEqual(ui.hucre_gorunumu({"tutar": D("-1"), "tur": "sonuc", "kismi": True})[1:],
                         (ui._KIRMIZI, "Kısmi"))
        self.assertEqual(ui.hucre_gorunumu({"tutar": D("0"), "tur": "sonuc"})[:2], ("0,00", ui._NOTR))
        self.assertEqual(ui.hucre_gorunumu({"tutar": D("100"), "tur": "gider"})[:2], ("-100,00", ui._KIRMIZI))
        self.assertEqual(ui.hucre_gorunumu({"tutar": D("-20"), "tur": "gider"})[0], "20,00")

    def test_kapsam_degisimi_eski_sonucu_yazmaz_ve_cikti_engellenir(self):
        gercek = self.ui.kar_zarar_tablosu
        kapi = threading.Event()
        cagri = []

        def yavas(gun, **k):
            cagri.append(gun)
            if len(cagri) == 1:
                kapi.wait(10)
                k["iptal"] = None
            return gercek(gun, **k)

        with patch.object(self.ui, "kar_zarar_tablosu", side_effect=yavas):
            p = self.panel()
            self.assertTrue(self.bekle(lambda: cagri))
            with patch.object(self.ui.messagebox, "showinfo") as bilgi:
                p._excel()
                bilgi.assert_called_once()
            yeni = date(2026, 7, 1)
            p.tarih_e.delete(0, "end")
            p.tarih_e.insert(0, "01.07.2026")
            p.yenile()
            p.yenile()
            kapi.set()
            self.assertTrue(self.bekle(lambda: p._tablo is not None and not p._calisiyor))
            self.assertEqual(p._tablo["rapor_tarihi"], yeni)
            self.assertEqual(cagri, [GUN, yeni])

    def test_zaman_asimi_ve_otomatik_yenileme(self):
        with patch.object(self.ui, "_YOKLAMA_MS", 100), patch.object(self.ui, "_IMZA_SN", 0.2):
            p = self.panel()
            self.assertTrue(self.bekle(lambda: p._tablo is not None and not p._calisiyor))
            self._gider("G2", 50, self._kart("B", "GIDER", "ISLETME"))
            self.assertTrue(self.bekle(lambda: p._tablo is not None
                                       and _t(p._tablo, "bugun", "faaliyet") == D("50.00")))
            with patch.object(self.ui, "kar_zarar_tablosu", side_effect=TimeoutError("x")), \
                    self.assertLogs("cin_muhasebe.branding.kar_zarar", "ERROR"):
                p.yenile(zorla=True)
                self.assertTrue(self.bekle(lambda: not p._calisiyor))
            self.assertIn("zaman aşımı", p.uyari.cget("text"))
            self.assertEqual(p._hucre(p._tanimlar[0], "sonuc")[2], "Hesaplanamadı")


if __name__ == "__main__":
    unittest.main()
