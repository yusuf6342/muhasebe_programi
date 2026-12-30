"""KMH borcunun bütün tüketicilerde aynı izole veriyle doğrulanması."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D
from unittest.mock import patch

from sqlalchemy import func, select

from database import kmh_ay_sonu_plan_service as kmh
from database import odeme_durumu_service as ods
from database import odeme_takvimi_service as ots
from database.database import get_session
from database.finans_service import FinansService
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi
from tests.stok_test_ortami import StokOrtami

GUN = date(2026, 12, 16)
BORC = D("898.42")
UI_KAYNAKLARI = {ods.KAYNAK_KREDI, ods.KAYNAK_KK, ods.KAYNAK_CEK, ods.KAYNAK_KMH}


def _senkron(widget, is_fn, on_ok=None, on_err=None, *a, **k):
    try:
        sonuc = is_fn()
    except Exception as hata:  # noqa: BLE001
        if on_err:
            on_err(hata)
        return
    if on_ok:
        on_ok(sonuc)


def _hepsi(w):
    for c in w.winfo_children():
        yield c
        yield from _hepsi(c)


class KmhOrtam(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kmh_ortak")
        with get_session() as s:
            kart = BankaKarti(banka_adi="Akbank", kmh_limiti=D("50000"), aktif=True)
            kart2 = BankaKarti(banka_adi="Ziraat", kmh_limiti=D("10000"), aktif=True)
            s.add_all([kart, kart2])
            s.flush()
            a = FinansHesabi(hesap_adi="Akbank Ticari", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT_KMH",
                             banka_karti_id=kart.id, acilis_bakiyesi=D("0"), aktif=True, para_birimi="TRY")
            m = FinansHesabi(hesap_adi="Akbank Birikim", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                             banka_karti_id=kart.id, acilis_bakiyesi=D("5000"), aktif=True, para_birimi="TRY")
            z = FinansHesabi(hesap_adi="Ziraat Esnaf", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT_KMH",
                             banka_karti_id=kart2.id, acilis_bakiyesi=D("0"), aktif=True, para_birimi="TRY")
            k = FinansHesabi(hesap_adi="Kasa", hesap_turu="KASA", acilis_bakiyesi=D("100000"), aktif=True)
            s.add_all([a, m, z, k])
            s.flush()
            self.kart, self.a, self.m, self.z, self.kasa = kart.id, a.id, m.id, z.id, k.id
        self._hareket(self.a, date(2026, 12, 10), "BANKA ÇIKIŞ", BORC, "C1")

    def tearDown(self):
        self.ort.kapat()

    def _hareket(self, hid, gun, tur, tutar, no, pb="TRY"):
        with get_session() as s:
            s.add(FinansHareketi(hesap_id=hid, tarih=gun, hareket_turu=tur, belge_no=no,
                                 tutar=D(str(tutar)), para_birimi=pb))

    def _ode(self, tutar, gun=GUN):
        return kmh.kmh_borc_ode(kaynak_hesap_id=self.kasa, hedef_kmh_hesap_id=self.a, tarih=gun, tutar=D(tutar))

    def _rapor(self, gun=GUN, **kw):
        kw.setdefault("kaynaklar", set(UI_KAYNAKLARI))
        return ods.OdemeDurumuService.bes_aylik_rapor(referans=gun, **kw)

    def _mali(self):
        with get_session() as s:
            return tuple(s.execute(select(func.count(FinansHareketi.id), func.sum(FinansHareketi.tutar))).one())

    def _uc_ekran(self, gun=GUN):
        from database import giris_ozet_service as go

        go.onbellegi_temizle()
        oz = go.hesapla(gun, bugun=gun)
        t = ots.hesapla(gun)["aylar"][0]
        a = self._rapor(gun)["aylar"][1]
        g_sat = {r["kod"]: r for r in oz["borc"]["satirlar"]}[go.KMH]
        t_kmh = [k for k in t["kalemler"] if k["kaynak"] == ots.KAYNAK_KMH]
        a_kmh = [k for k in a["acik_satirlar"] if k["source_type"] == ods.KAYNAK_KMH]
        kmhlar = {D(str(g_sat["ay1"])), sum((k["kalan"] for k in t_kmh), D("0")), D(str(a["kmh_toplam"]))}
        toplamlar = {D(str(oz["borc"]["toplam"]["ay1"])), D(str(t["toplam"])), D(str(a["kalan"]))}
        self.assertEqual(len(kmhlar), 1, kmhlar)
        self.assertEqual(len(toplamlar), 1, toplamlar)
        g_anahtar = {k["kmh_anahtar"] for k in oz["borc"]["kalemler"] if k.get("kmh_anahtar")}
        self.assertEqual(g_anahtar, {k["anahtar"] for k in t_kmh})
        self.assertEqual(g_anahtar, {k["obligation_key"] for k in a_kmh})
        return kmhlar.pop(), oz


class TuketiciTest(KmhOrtam):
    def test_aylik_rapor_bir_kez_sayar(self):
        once = self._mali()
        r = self._rapor()
        self._rapor()
        self.assertEqual(self._mali(), once)
        a = r["aylar"][1]
        self.assertEqual((a["toplam"], a["kalan"], a["filtre_kalan"], a["kmh_toplam"]), (BORC,) * 4)
        self.assertEqual((a["odenen"], a["gecikmis"], a["diger_toplam"]), (0, 0, 0))
        s = a["gorunen_satirlar"][0]
        self.assertEqual((s["due_date"], s["hesap_id"], s["para_birimi"], s["banka_adi"]),
                         (date(2026, 12, 31), self.a, "TRY", "Akbank"))
        self.assertIn("KMH — ay sonu planlanan ödeme", s["aciklama"])
        self.assertIsNone(s["gercek_vade"])
        for i in (0, 2, 3, 4):
            self.assertEqual(r["aylar"][i]["kalan"], 0)
        d = r["donem"]
        self.assertEqual((d["toplam_yukumluluk"], d["toplam_kalan"], d["kmh"]), (BORC,) * 3)
        self.assertEqual((d["toplam_odenen"], d["gelecek_uc_ay"], d["vadesi_gecmis"]), (0, 0, 0))
        self.assertEqual(r["vadesiz_banka"], [])

    def test_uc_ekran_odeme_iptal_yeni_kullanim(self):
        tutar, oz = self._uc_ekran()
        self.assertEqual(tutar, BORC)
        self.assertEqual(D(str(oz["karsilama"]["likit"])), D("105000"))
        self.assertEqual(D(str(oz["karsilama"]["odeme"])), BORC)
        o = self._ode("300")
        self.assertEqual(self._uc_ekran()[0], D("598.42"))
        self.assertEqual(self._rapor()["donem"]["toplam_odenen"], 0)
        self.assertEqual([k["tutar"] for k in kmh.gercek_kapamalar(date(2026, 12, 1), GUN)], [D("300")])
        self.assertEqual(self._uc_ekran(date(2026, 12, 15))[0], BORC)
        with get_session() as s:
            FinansService._finans_hareketlerini_sil(s, o["belge_no"])
        self.assertEqual(self._uc_ekran()[0], BORC)
        self._ode(str(BORC))
        self.assertEqual(self._uc_ekran()[0], 0)
        self._hareket(self.a, GUN, "BANKA ÇIKIŞ", "100", "C2")
        self.assertEqual(self._uc_ekran()[0], D("100"))
        self._ode("150")
        self.assertEqual(self._uc_ekran()[0], 0)

    def test_filtreler_toplamla_mutabik(self):
        self._hareket(self.z, date(2026, 12, 11), "BANKA ÇIKIŞ", "2000", "Z1")
        for kw, beklenen in (
            ({"kaynaklar": {ods.KAYNAK_KMH}}, BORC + 2000),
            ({"kaynaklar": {ods.KAYNAK_KK}}, 0),
            ({"banka": "ziraat"}, 2000),
            ({"banka": "ticari"}, BORC),
            ({"min_tutar": D("1000")}, 2000),
            ({"max_tutar": D("1000")}, BORC),
            ({"durumlar": {ods.DURUM_PLANLANDI}}, BORC + 2000),
            ({"durumlar": {ods.DURUM_BUGUN}}, 0),
            ({"sadece_geciken": True}, 0),
            ({"odenenleri_dahil": True, "sadece_acik": False}, BORC + 2000),
        ):
            with self.subTest(kw=kw):
                r = self._rapor(**kw)
                a = r["aylar"][1]
                gorunen = sum((s["kalan"] for s in a["gorunen_satirlar"]), D("0"))
                self.assertEqual({gorunen, a["kalan"], a["toplam"], r["donem"]["toplam_kalan"]}, {D(beklenen)})
        self.assertEqual(self._rapor(date(2026, 12, 31))["aylar"][1]["gorunen_satirlar"][0]["durum"], ods.DURUM_BUGUN)
        self.assertEqual(ods.OdemeDurumuService._kmh_durumu(date(2026, 11, 30), BORC, GUN), ods.DURUM_PLAN_GECTI)

    def test_yil_ve_subat_gecisi(self):
        for gun, son in ((date(2027, 1, 5), date(2027, 1, 31)), (date(2027, 2, 3), date(2027, 2, 28))):
            r = self._rapor(gun)
            satirlar = [s for a in r["aylar"] for s in a["acik_satirlar"]]
            self.assertEqual([(s["due_date"], s["kalan"]) for s in satirlar], [(son, BORC)])
            self.assertEqual(r["donem"]["toplam_kalan"], BORC)

    def test_doviz_ayri(self):
        with get_session() as s:
            h = FinansHesabi(hesap_adi="Akbank USD", hesap_turu="BANKA", alt_hesap_turu="KMH",
                             banka_karti_id=self.kart, acilis_bakiyesi=D("-50"), aktif=True, para_birimi="USD")
            s.add(h)
        r = self._rapor()
        self.assertEqual(r["aylar"][1]["kalan"], BORC)
        self.assertEqual([(x["para_birimi"], x["acik_borc"]) for x in r["kmh_doviz"]], [("USD", D("50"))])
        self.assertEqual(self._rapor(kaynaklar={ods.KAYNAK_KK})["kmh_doviz"], [])
        self.assertEqual(self._uc_ekran()[0], BORC)

    def test_banka_kart_limit_bilanco(self):
        from database.gelir_fisi_service import GelirFisiService
        from database.rapor_service import RaporService

        kart = next(k for k in FinansService.banka_kartlari() if k.id == self.kart)
        oz = FinansService.banka_varlik_borc_ozeti(kart)
        self.assertEqual((oz["varlik"], oz["borc_buyukluk"], oz["kmh_borc"], oz["net"]),
                         (D("5000"), BORC, BORC, D("5000") - BORC))
        lo = kmh.limit_ozeti(-BORC, 50000)
        self.assertEqual((lo["kullanilan"], lo["kalan_limit"], lo["kullanilabilir"]),
                         (BORC, 50000 - BORC, 50000 - BORC))
        b = RaporService.bilanco_ozeti()["ozet"]
        self.assertEqual((b["kmh_borc"], b["mevduat"], b["denge"]), (BORC, D("5000"), 0))
        on = GelirFisiService.bakiye_onizleme(self.a, 100)
        self.assertEqual((on["kullanilan_once"], on["kullanilan_sonra"]), (BORC, BORC - 100))

    def test_donen_sermaye_ekstre_hareket_butce(self):
        from database import banka_hesap_ekstre_service as ek
        from database import donen_sermaye_service as ds
        from database.banka_hareketleri_service import BankaHareketleriService
        from database.butce_service import ButceService

        self._rapor()
        with get_session() as s:
            self.assertEqual(ds.hesap_turu(s.get(FinansHesabi, self.a)), "KMH")
        sonuc = ds.hesapla(GUN, bugun=GUN)
        self.assertEqual(sonuc["donen_sermaye"], D("105000") - BORC)
        cikti = [r for r in ds.disa_aktarim_satirlari(sonuc) if r[2] == "Akbank Ticari"]
        self.assertEqual([r[3] for r in cikti], ["-898,42"])
        e = ek.rapor_verisi(self.a, date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual((e["kapanis"], e["hareket_sayisi"]), (-BORC, 1))
        self.assertEqual(BankaHareketleriService.hesap_yuruyen_bakiye(self.a, bitis=GUN)["kapanis"], -BORC)
        self.assertEqual(ButceService._nakit_baslangic_bakiye(date(2027, 1, 1))[0], D("105000") - BORC)

    def test_degisim_imzasi(self):
        from database import giris_ozet_service as go

        i1 = kmh.degisim_imzasi()
        self.assertTrue(i1)
        self.assertIn(i1, go.giris_degisim_imzasi())
        self._ode("10")
        self.assertNotEqual(kmh.degisim_imzasi(), i1)


class EkranTest(KmhOrtam):
    def setUp(self):
        import tkinter as tk
        from tkinter import messagebox

        super().setUp()
        self.kok = tk.Tk()
        self.kok.geometry("1400x800+0+0")
        self.kok.icerik = tk.Frame(self.kok)
        self.kok.icerik.pack(fill="both", expand=True)
        self.kok._menu_islemi = lambda k: None
        self.kok.menu_dugmeleri = {}
        self.kok._icerigi_temizle = lambda: [w.destroy() for w in self.kok.icerik.winfo_children()]
        self.hatalar = []
        for y in (patch("ui_bg.arka_planda", _senkron),
                  patch.object(messagebox, "showerror", lambda b="", m="", **k: self.hatalar.append(m)),
                  patch.object(ods.OdemeDurumuService, "referans_tarih", staticmethod(lambda: GUN))):
            y.start()
            self.addCleanup(y.stop)

    def tearDown(self):
        self.kok.destroy()
        super().tearDown()

    def _metinler(self):
        out = []
        for w in _hepsi(self.kok.icerik):
            try:
                out.append(str(w.cget("text")))
            except Exception:  # noqa: BLE001
                pass
        return out

    def _dugme(self, ad):
        from tkinter import ttk

        return next(w for w in _hepsi(self.kok.icerik) if isinstance(w, ttk.Button) and w.cget("text") == ad)

    def test_aylik_ekran(self):
        import time
        from tkinter import ttk

        import odeme_durumu_ui as ui

        with patch.object(ui, "_YOKLAMA_MS", 20):
            ui.odeme_durumu_sayfasi_goster(self.kok)
            self.kok.update()
            self.assertEqual(self.hatalar, [])
            m = self._metinler()
            self.assertIn("İçinde KMH: 898,42 TL", m)
            self.assertIn(f"{kmh.PLAN_ETIKETI} · Akbank Ticari", m)
            with patch("kmh_odeme_ui.kmh_odeme_ac") as ode, \
                    patch("banka_hareket_araclar_ui.hesap_ekstresi_dialog") as ac:
                self._dugme("Öde").invoke()
                self.assertEqual(ode.call_args.args[1], self.a)
                self.assertEqual(ode.call_args.kwargs["oneri_tutar"], BORC)
                self._dugme("Aç").invoke()
                self.assertEqual(ac.call_args.kwargs["hesap_id"], self.a)
            combo = next(w for w in _hepsi(self.kok.icerik) if isinstance(w, ttk.Combobox))
            combo.set("Kredi kartı")
            self._dugme("Yenile").invoke()
            self.assertIn("İçinde KMH: 0,00 TL", self._metinler())
            combo.set("KMH ay sonu planı")
            self._dugme("Yenile").invoke()
            self.assertIn("İçinde KMH: 898,42 TL", self._metinler())
            self._hareket(self.a, GUN, "BANKA GİRİŞ", "98.42", "G1")
            for _ in range(50):
                self.kok.update()
                if "İçinde KMH: 800,00 TL" in self._metinler():
                    break
                time.sleep(0.02)
            self.assertIn("İçinde KMH: 800,00 TL", self._metinler())

    def test_takvim_ekrani_baska_terminal(self):
        from odeme_takvimi_ui import OdemeTakvimiSayfasi

        sayfa = OdemeTakvimiSayfasi(self.kok.icerik, None, bugun_fn=lambda: GUN)
        sayfa.pack()
        onceki = sayfa._kmh_imza
        self._hareket(self.a, GUN, "BANKA GİRİŞ", "98.42", "G1")
        sayfa._kmh_imza_geldi(onceki, kmh.degisim_imzasi())
        self.assertEqual(sayfa._veri["aylar"][0]["toplam"], D("800"))
