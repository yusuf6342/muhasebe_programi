"""Kredi ödeme ve masraf erişimi — izole test veritabanında gerçek servis ve ekranlarla."""

from __future__ import annotations

import os
import tempfile
import time
import tkinter as tk
import unittest
from datetime import date, timedelta
from decimal import Decimal
from tkinter import messagebox, ttk
from unittest.mock import patch

from sqlalchemy import func, select

from database import giris_ozet_service as go
from database import kredi_erisim_service as KE
from database.banka_kredi_service import HAREKET_TAKSIT_ODEME, BankaKrediService
from database.database import get_session
from database.kredi_taksit_masraf_service import KrediTaksitMasrafService as M
from database.models.finans import (
    BankaKarti, BankaKrediOdeme, BankaKredisi, BankaKrediTaksit, FinansHareketi, FinansHesabi, GiderFisi,
)
from database.session_manager import oturum
from tests.stok_test_ortami import StokOrtami

D = Decimal


def _senkron(widget, is_fn, on_ok=None, on_err=None, *a, **k):
    try:
        sonuc = is_fn()
    except Exception as hata:  # noqa: BLE001
        if on_err:
            on_err(hata)
        return
    if on_ok:
        on_ok(sonuc)


def _bul(w, tip):
    out = []
    for c in w.winfo_children():
        if isinstance(c, tip):
            out.append(c)
        out.extend(_bul(c, tip))
    return out


class KrediErisimTest(unittest.TestCase):
    def setUp(self):
        self._ayar = tempfile.TemporaryDirectory(prefix="kredi_erisim_", ignore_cleanup_errors=True)
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        self.ortam = StokOrtami("kredi_erisim")
        go.onbellegi_temizle()
        self.kok = tk.Tk()
        self.kok.withdraw()
        self.kok.icerik = tk.Frame(self.kok)
        self.kok.icerik.pack(fill="both", expand=True)
        self.kok._menu_islemi = lambda k: None
        self.kok.menu_dugmeleri = {}
        self.kok._icerigi_temizle = lambda: [w.destroy() for w in self.kok.icerik.winfo_children()]
        self.mesajlar = []
        self._yamalar = [patch("ui_bg.arka_planda", _senkron)]
        for ad in ("showinfo", "showerror", "showwarning"):
            self._yamalar.append(patch.object(messagebox, ad, lambda b="", m="", **k: self.mesajlar.append(str(m))))
        self._yamalar.append(patch.object(messagebox, "askyesno", lambda *a, **k: True))
        for y in self._yamalar:
            y.start()
        import kredi_erisim_ui as KU

        self.KU = KU
        KU._DINLEYICILER.clear()
        self.bugun = date.today()
        with get_session() as s:
            kart = BankaKarti(banka_adi="Test Bank", sube="Merkez", aktif=True)
            s.add(kart)
            s.flush()
            mev = FinansHesabi(hesap_adi="Test Mevduat", hesap_turu="BANKA", acilis_bakiyesi=D("200000"),
                               banka_karti_id=kart.id, alt_hesap_turu="MEVDUAT", para_birimi="TRY", aktif=True)
            kred = FinansHesabi(hesap_adi="Test Krediler", hesap_turu="BANKA", acilis_bakiyesi=D("0"),
                                banka_karti_id=kart.id, alt_hesap_turu="KREDILER", para_birimi="TRY", aktif=True)
            kasa = FinansHesabi(hesap_adi="Test Kasa", hesap_turu="KASA", acilis_bakiyesi=D("50000"),
                                para_birimi="TRY", aktif=True)
            s.add_all([mev, kred, kasa])
            s.flush()
            self.kart_id, self.mev_id, self.kred_id, self.kasa_id = kart.id, mev.id, kred.id, kasa.id
        self._sira = 0

    def tearDown(self):
        for y in reversed(self._yamalar):
            y.stop()
        self.KU._DINLEYICILER.clear()
        self.kok.destroy()
        self.ortam.kapat()
        self._env.stop()
        self._ayar.cleanup()
        go.onbellegi_temizle()

    # --- yardımcılar
    def _kredi(self, taksitler):
        self._sira += 1
        with get_session() as s:
            k = BankaKredisi(
                belge_no=f"KRK-{self._sira}", banka_karti_id=self.kart_id, kredi_adi=f"Test Kredi {self._sira}",
                kredi_turu="ISLETME", ana_para=sum((t[0] for t in taksitler), D("0")),
                toplam_faiz=sum((t[1] for t in taksitler), D("0")), toplam_masraf=D("0"),
                taksit_sayisi=len(taksitler), kullandirim_tarihi=self.bugun - timedelta(days=60),
                ilk_taksit_tarihi=self.bugun, odeme_hesap_turu="MEVDUAT", durum="KULLANDIRILDI",
                para_birimi="TRY", bagli_hesap_id=self.kred_id, aktif=True)
            s.add(k)
            s.flush()
            s.add(FinansHareketi(hesap_id=self.kred_id, tarih=k.kullandirim_tarihi, hareket_turu="KREDİ KULLANDIRIM",
                                 belge_no=k.belge_no, tutar=k.ana_para))
            ids = []
            for i, (ana, faiz, vade) in enumerate(taksitler, start=1):
                t = BankaKrediTaksit(kredi_id=k.id, taksit_no=i, vade_tarihi=vade, anapara=ana, faiz=faiz,
                                     masraf=D("0"), durum="BEKLIYOR", kayit_surum=1)
                s.add(t)
                s.flush()
                ids.append(t.id)
            return k.id, ids

    def _ode(self, tid, *, tarih=None, bilesen=None, tur="TAKSIT"):
        return BankaKrediService.taksit_ode(taksit_id=tid, odeme_tarihi=tarih or self.bugun,
                                            banka_hesap_id=self.mev_id, bilesenler=bilesen, odeme_turu=tur)

    def _say(self, model):
        with get_session() as s:
            return int(s.scalar(select(func.count()).select_from(model)) or 0)

    def _mali(self):
        return (self._say(BankaKrediOdeme), self._say(FinansHareketi), self._say(GiderFisi))

    def _panel(self):
        import giris_paneli_ui as gp

        gp.giris_paneli_goster(self.kok)
        p = self.kok._giris_paneli
        p.yenile(zorla=True)
        return p

    def _hucre(self, p, satir_adi, sutun_idx=1):
        yakalanan = []
        asil = p._panel_tablo
        p._panel_tablo = lambda parent, bas, satirlar, **kw: (yakalanan.extend(satirlar), asil(parent, bas, satirlar, **kw))[1]
        p._takvim_gorunum.set("takvim")
        p._borc_ciz()
        p._panel_tablo = asil
        for s in yakalanan:
            if str(s[0]).startswith(satir_adi):
                return s[sutun_idx]["cmd"]()
        self.fail(f"{satir_adi} satırı yok: {[s[0] for s in yakalanan]}")

    def _sec(self, pencere, tid):
        iid = next(i for i, k in pencere._iid_kalem.items() if k.get("taksit_id") == tid)
        pencere.tablo.selection_set(iid)
        pencere._kredi_cubuk.guncelle()
        return iid

    def _cubuklar(self, kok=None):
        return _bul(kok or self.kok, self.KU.KrediIslemCubugu)

    def _kaynak_bul(self, cubuk, tid):
        for iid in cubuk.tablo.get_children():
            k = cubuk.secim_fn(iid)
            if k and k.get("taksit_id") == tid:
                cubuk.tablo.selection_set(iid)
                return k
        self.fail(f"Taksit {tid} bulunamadı: {cubuk.tablo.get_children()[:10]}")

    # --- 1
    def test_01_giris_paneli_bugun_uc_islem(self):
        from banka_kredi_ui import KrediTaksitOdemePenceresi
        from kredi_taksit_masraf_ui import KrediOdemeMasrafDuzeltDialog, KrediTaksitMasrafDialog

        kid, (t1, t2) = self._kredi([(D("10000"), D("3000"), self.bugun), (D("5000"), D("500"), self.bugun)])
        o = self._ode(t1, bilesen={"anapara": D("1000"), "faiz": D("300")}, tur="KISMI")
        p = self._panel()
        w = self._hucre(p, go.TAKVIM_ADI[go.KREDI])
        self.assertIn("bugün", w.title())
        once = self._mali()
        self._sec(w, t1)
        c = w._kredi_cubuk
        self.assertEqual([c.butonlar[i].cget("text") for i in ("odeme", "odemeler", "masraf")],
                         ["Ödeme Yap", "Ödemeleri Aç / Düzenle", "Masrafları Düzenle"])
        f = c.calistir("odeme")
        self.assertIsInstance(f, KrediTaksitOdemePenceresi)
        self.assertEqual((f.baglam.kredi_id, f.taksit_id), (kid, t1))
        self.assertEqual(f._d("anapara"), D("9000"))
        self.assertEqual(f._d("faiz"), D("2700"))
        self.assertEqual(str(f.transient()), str(w))
        f.destroy()
        d = c.calistir("odemeler")
        self.assertIsInstance(d, KrediOdemeMasrafDuzeltDialog)
        self.assertEqual(d.baglam.odeme_id, o["odeme_id"])
        d.destroy()
        m = c.calistir("masraf")
        self.assertIsInstance(m, KrediTaksitMasrafDialog)
        self.assertEqual(m.taksit_id, t1)
        m.destroy()
        w._secili_belgeyi_ac()
        a = _bul(w, self.KU.TaksitAyrintiPenceresi)
        self.assertEqual(a[-1].b.taksit_id, t1)
        a[-1].destroy()
        self.assertEqual(self._mali(), once)

    # --- 2
    def test_02_ekranlar_ayni_kaynak(self):
        import banka_kredi_ui as bk
        import finans_ekstre_kredi_rapor_ui as fr
        import finans_ui as fu
        import gider_fisi_ui
        import gider_rapor_ui
        import gelir_gider_ui
        import giris_paneli_ui as gp
        import odeme_durumu_ui
        import odeme_takvimi_ui
        from database.finans_service import FinansService
        from database.kredi_gider_fisi_service import KrediGiderFisiService
        from kredi_gider_fisi_ui import KrediGiderFisiDialog

        vade = self.bugun - timedelta(days=3)
        kid, (t1, t2) = self._kredi([(D("6000"), D("1000"), vade), (D("6000"), D("1000"), self.bugun)])
        odeme_gunu = self.bugun - timedelta(days=1)
        o = self._ode(t1, tarih=odeme_gunu, bilesen={"anapara": D("1000"), "faiz": D("100")}, tur="KISMI")
        od = KE.odeme_detay(o["odeme_id"])
        gid = od["giderler"][0]["id"]

        def dogrula(c):
            k = self._kaynak_bul(c, t1)
            self.assertEqual(k["kredi_id"], kid)
            f = c.calistir("odeme")
            self.assertEqual(f.taksit_id, t1)
            self.assertEqual(f.vars["odeme_tarihi"].get(), self.bugun.strftime("%d.%m.%Y"))
            self.assertEqual(f._d("anapara"), D("5000"))
            f.destroy()
            d = c.calistir("odemeler")
            self.assertEqual(d.baglam.odeme_id, o["odeme_id"])
            self.assertEqual((d.o["tarih"], d.o["hesap_id"]), (odeme_gunu, self.mev_id))
            d.destroy()

        p = self._panel()
        w = self._hucre(p, "Vadesi geçmiş açık ödemeler")
        dogrula(w._kredi_cubuk)
        w.destroy()
        p.kartlar[4]["cmd"]()
        w = p._ayrinti_pencereleri[-1]
        dogrula(w._kredi_cubuk)
        w.destroy()
        self.kok._icerigi_temizle()

        det = bk.KrediDetayPenceresi(self.kok, kid)
        dogrula(det._cubuk)
        det.destroy()
        plan = bk.KrediPlaniDuzenleDialog(self.kok, kid)
        dogrula(plan._cubuk)
        plan.destroy()
        bk.bekleyen_taksitler_sayfasi_goster(self.kok)
        dogrula(self._cubuklar()[0])
        bk.kredi_hareketleri_sayfasi_goster(self.kok)
        c = self._cubuklar()[0]
        c.tablo.selection_set(str(kid))
        s = c.calistir("odeme")
        self.assertIsInstance(s, self.KU.TaksitSecimPenceresi)
        self.assertIn(str(t1), s.kayitlar)
        s.destroy()
        bk.kredi_raporlari_sayfasi_goster(self.kok)
        cs = self._cubuklar()
        self.assertGreaterEqual(len(cs), 4)
        dogrula(next(c for c in cs if any((c.secim_fn(i) or {}).get("taksit_id") == t1 for i in c.tablo.get_children())))

        self.kok._icerigi_temizle()
        tk_ = odeme_takvimi_ui.OdemeTakvimiSayfasi(self.kok.icerik, self.kok)
        tk_.pack()
        dogrula(tk_._kredi_cubuk)
        tk_._kredi_cubuk.tablo.selection_set("_genel")
        s = tk_._kredi_cubuk.calistir("odeme")
        self.assertIsInstance(s, self.KU.TaksitSecimPenceresi)
        s.destroy()

        odeme_durumu_ui.odeme_durumu_sayfasi_goster(self.kok)
        sec = self.kok.icerik._kredi_secimi
        anahtar = f"kredi:{kid}:{t1}"
        if anahtar not in sec.kaynaklar:
            anahtar = f"kredi:{kid}:{t2}"
        sec.sec(anahtar)
        f = sec.cubuk.calistir("odeme")
        self.assertEqual(f.taksit_id, int(anahtar.split(":")[-1]))
        f.destroy()
        ay = next(a for a in sec.kaynaklar if a.startswith("ay:"))
        sec.sec(ay)
        s = sec.cubuk.calistir("masraf")
        self.assertIsInstance(s, self.KU.TaksitSecimPenceresi)
        s.destroy()

        class _Is:
            def __init__(self, target, daemon=None):
                self.start = target

        from types import SimpleNamespace

        with patch.object(fr, "threading", SimpleNamespace(Thread=_Is)):
            fr.kredi_taksit_odeme_raporu_goster(self.kok)
        c = self._cubuklar()[0]
        son = time.time() + 20
        while not c.tablo.get_children() and time.time() < son:
            self.kok.update()
            time.sleep(0.05)
        hedef = t1 if vade.month == self.bugun.month else t2
        self.assertEqual(self._kaynak_bul(c, hedef)["kredi_id"], kid)

        kart = FinansService.banka_karti_getir(self.kart_id)
        mev = fu.MevduatIslemleriDialog(self.kok, kart, hesap_id=self.mev_id)
        dogrula(mev._kredi_cubuk)
        mev.destroy()
        kr = fu.KredilerIslemleriDialog(self.kok, kart)
        kr.kredi_tablo.selection_set(str(kid))
        kr._kredi_secildi()
        son = time.time() + 10
        while not kr.taksit_tablo.get_children() and time.time() < son:
            self.kok.update()
            time.sleep(0.05)
        dogrula(kr._kredi_cubuk)
        dogrula(kr._hareket_cubuk)
        kr.destroy()
        lik = gp.LikitHesapHareketDialog(self.kok, self.mev_id)
        dogrula(lik._kredi_cubuk)
        lik.destroy()

        gf = KrediGiderFisiDialog(self.kok, KrediGiderFisiService.ozet(fis_id=gid), fis_id=gid)
        dogrula(gf._kredi_cubuk)
        gf.destroy()
        for ac in (gider_fisi_ui.gider_fisleri_sayfasi, gider_rapor_ui.r06_goster, gider_rapor_ui.r08_goster,
                   lambda a: gelir_gider_ui.hizmet_faturalari_sayfasi(a, "GIDER")):
            ac(self.kok)
            dogrula(self._cubuklar()[0])

    # --- 3
    def test_03_plan_iptal_ve_odeme_yenileme(self):
        kid, (t1,) = self._kredi([(D("10000"), D("2500"), self.bugun)])
        p = self._panel()
        w = self._hucre(p, go.TAKVIM_ADI[go.KREDI])
        self._sec(w, t1)
        c = w._kredi_cubuk
        once = self._mali()
        f = c.calistir("odeme")
        f.vars["faiz"].set("1")
        f.destroy()
        m = c.calistir("masraf")
        m._satirlar[0]["tutar"] = D("2800")
        m._satirlar[0]["durum"] = "KESIN"
        m._kaydet()
        self.assertEqual(self._mali(), once)
        self.assertEqual(w._kalemler[0]["tutar"], D("12800.00"))
        self._sec(w, t1)
        f = c.calistir("odeme")
        self.assertEqual(f._d("faiz"), D("2800"))
        f._kaydet()
        self.assertIsNotNone(f.result, self.mesajlar)
        o = KE.odeme_detay(f.result["odeme_id"])
        self.assertEqual((o["anapara"], o["gider"], o["pay"]), (D("10000"), D("2800"), D("12800")))
        self.assertEqual([b["tutar"] for b in o["bacaklar"]], [D("12800")])
        self.assertEqual(sum(g["tutar"] for g in o["giderler"]), D("2800"))
        self.assertTrue(w.winfo_exists())
        self.assertEqual(w._kalemler, [])
        self.assertIn("Ödeme kaydedildi", c.durum_lbl.cget("text"))
        self.assertFalse([x for x in p._sonuc["borc"]["kalemler"] if x.get("taksit_id") == t1])
        g = c.gecmis()
        self.assertIn(str(o["odeme_id"]), g.kayitlar)

    # --- 4
    def test_04_kismi_coklu_odeme_ve_iptal(self):
        from kredi_taksit_masraf_ui import KrediOdemeMasrafDuzeltDialog

        kid, (t1, t2) = self._kredi([(D("10000"), D("2000"), self.bugun), (D("100"), D("0"), self.bugun)])
        o1 = self._ode(t1, bilesen={"anapara": D("4000"), "faiz": D("500")}, tur="KISMI")
        o2 = self._ode(t1, bilesen={"anapara": D("2000"), "faiz": D("300")}, tur="KISMI")
        o3 = self._ode(t1, bilesen={"anapara": D("1000")}, tur="KISMI")
        BankaKrediService.odeme_iptal(odeme_id=o3["odeme_id"], neden="test")
        d = KE.taksit_detay(t1)
        self.assertEqual(d["gecerli_odenen"], D("6800"))
        b = KE.baglam_al(taksit_id=t1)
        liste = self.KU.odemeleri_ac(self.kok, b)
        self.assertIsInstance(liste, self.KU.OdemeListesiPenceresi)
        self.assertIn("6.800,00", liste.ozet.cget("text"))
        liste.tablo.selection_set(str(o3["odeme_id"]))
        iptal = liste._ac()
        self.assertFalse(iptal.tutar_acik or iptal.aciklama_acik)
        iptal.destroy()
        liste.tablo.selection_set(str(o2["odeme_id"]))
        f = liste._ac()
        self.assertIsInstance(f, KrediOdemeMasrafDuzeltDialog)
        n = self._say(BankaKrediOdeme)
        f.alanlar["faiz"].set("350")
        f.gerekce.insert(0, "düzeltme")
        f._kaydet()
        self.assertIsNotNone(f.result, self.mesajlar)
        self.assertEqual(self._say(BankaKrediOdeme), n)
        self.assertEqual(KE.odeme_detay(o2["odeme_id"])["pay"], D("2350"))
        self.assertEqual(KE.odeme_detay(o1["odeme_id"])["pay"], D("4500"))

        import banka_kredi_ui as bk

        bk.bekleyen_taksitler_sayfasi_goster(self.kok)
        c = self._cubuklar(self.kok.icerik)[0]
        self._kaynak_bul(c, t2)
        f = c.calistir("odeme")
        f._kaydet()
        self.assertFalse(c.tablo.exists(str(t2)))
        self.assertEqual(c.tablo.selection(), ())
        self.assertIsNone(c.calistir("odeme"))
        self.assertIsNone(self.KU.odeme_yap(self.kok, KE.baglam_al(taksit_id=t2)))

    # --- 5
    def test_05_paylasimli_ve_karma_odeme(self):
        from kredi_taksit_masraf_ui import KrediOdemeMasrafDuzeltDialog

        kid, (t1, t2) = self._kredi([(D("5000"), D("1000"), self.bugun), (D("6000"), D("1000"), self.bugun)])
        a = self._ode(t1)["odeme_id"]
        b = self._ode(t2)["odeme_id"]
        with get_session() as s:
            oa, ob = s.get(BankaKrediOdeme, a), s.get(BankaKrediOdeme, b)
            ha, hb = s.get(FinansHareketi, oa.banka_hareket_id), s.get(FinansHareketi, ob.banka_hareket_id)
            ha.tutar = D("13000")
            ob.banka_hareket_id = ha.id
            s.delete(hb)
            hid = ha.id
        k = KE.hareketten_coz(hid)
        self.assertEqual(sorted(k["odeme_idler"]), sorted([a, b]))
        sec = self.KU.islem_calistir(self.kok, "odemeler", k)
        self.assertIsInstance(sec, self.KU.OdemeListesiPenceresi)
        sec.tablo.selection_set(str(a))
        f = sec._ac()
        metin = f.bilgi.cget("text")
        self.assertIn("Ödemenin Genel Toplamı: 13.000,00", metin)
        self.assertIn("Bu Takside Uygulanan Pay: 6.000,00", metin)
        f.aciklama.delete(0, "end")
        f.aciklama.insert(0, "yeni açıklama")
        f._kaydet()
        self.assertIsNotNone(f.result, self.mesajlar)
        f = KrediOdemeMasrafDuzeltDialog(self.kok, KE.baglam_al(odeme_id=a))
        f.alanlar["faiz"].set("900")
        f.alanlar["bsmv"].set("100")
        f.gerekce.insert(0, "dağılım")
        f._kaydet()
        self.assertIsNotNone(f.result, self.mesajlar)
        self.assertEqual(KE.odeme_detay(b)["pay"], D("7000"))
        with get_session() as s:
            self.assertEqual(s.get(FinansHareketi, hid).tutar, D("13000"))
            self.assertEqual(s.get(BankaKrediOdeme, a).aciklama, "yeni açıklama")
        with self.assertRaises(ValueError):
            BankaKrediService.odeme_iptal(odeme_id=a, neden="x")

        _, (t3,) = self._kredi([(D("8000"), D("2000"), self.bugun)])
        c = self._ode(t3)["odeme_id"]
        with get_session() as s:
            oc = s.get(BankaKrediOdeme, c)
            h = s.get(FinansHareketi, oc.banka_hareket_id)
            h.tutar = D("7000")
            kasa = FinansHareketi(hesap_id=self.kasa_id, tarih=h.tarih, hareket_turu=HAREKET_TAKSIT_ODEME,
                                  belge_no=h.belge_no, tutar=D("3000"))
            s.add(kasa)
            s.flush()
            kasa_h = kasa.id
        k = KE.hareketten_coz(kasa_h)
        self.assertEqual((k["odeme_id"], k["hareket_id"]), (c, kasa_h))
        f = self.KU.islem_calistir(self.kok, "odemeler", k)
        self.assertIn("3.000,00   Belge toplamı: 10.000,00", f.bilgi.cget("text"))
        f.alanlar["faiz"].set("1500")
        f.gerekce.insert(0, "x")
        f._kaydet()
        self.assertIsNone(f.result)
        with get_session() as s:
            self.assertEqual(s.get(FinansHareketi, kasa_h).tutar, D("3000"))

    # --- 6
    def test_06_kimlik_yetki_firma_surum(self):
        kid, (t1, t2) = self._kredi([(D("1000"), D("100"), self.bugun), (D("1000"), D("100"), self.bugun)])
        k2, _ = self._kredi([(D("10"), D("0"), self.bugun)])
        with self.assertRaises(KE.KrediBaglantiHatasi):
            KE.baglam_al(taksit_id=999999)
        with self.assertRaises(KE.KrediBaglantiHatasi):
            KE.baglam_al(taksit_id=t1, kredi_id=k2)
        b = KE.baglam_al(taksit_id=t1)
        with KE.kayit_baglami(b), self.assertRaises(KE.KrediBaglantiHatasi):
            self._ode(t2)
        # iki terminal
        self._ode(t1, bilesen={"anapara": D("100")}, tur="KISMI")
        with KE.kayit_baglami(b), self.assertRaises(KE.KrediBaglantiHatasi):
            self._ode(t1, bilesen={"anapara": D("100")}, tur="KISMI")
        oid = KE.taksit_detay(t1)["odemeler"][0]["odeme_id"]
        ob = KE.baglam_al(odeme_id=oid)
        M.odeme_duzelt(oid, {}, gerekce="a", yalniz_aciklama=True, yeni_aciklama="birinci")
        with KE.kayit_baglami(ob), self.assertRaises(KE.KrediBaglantiHatasi):
            M.odeme_duzelt(oid, {}, gerekce="b", yalniz_aciklama=True, yeni_aciklama="ikinci")
        self.assertEqual(KE.odeme_detay(oid)["aciklama"], "birinci")
        # firma değişimi
        b2 = KE.baglam_al(taksit_id=t2)
        with patch.object(oturum, "company_id", 999):
            with KE.kayit_baglami(b2), self.assertRaises(KE.KrediBaglantiHatasi):
                self._ode(t2)
            self.assertIsNone(self.KU.islem_calistir(self.kok, "odeme", self.KU.kaynak_taksit(t2, kid), firma=b2.firma))
        # yetki
        with patch.object(oturum, "role_kod", "IZLEYICI"), \
                patch.object(oturum, "has_permission", lambda k: k == "banka_kredi_goruntuleme"):
            self.assertFalse(KE.yetkiler()["odeme"])
            with self.assertRaises(PermissionError):
                self._ode(t2)
            self.assertIsNone(self.KU.odeme_yap(self.kok, b2))
        # bağlantısız hareket
        with get_session() as s:
            h = FinansHareketi(hesap_id=self.mev_id, tarih=self.bugun, hareket_turu=HAREKET_TAKSIT_ODEME,
                               belge_no="KTO-YOK", tutar=D("5"))
            s.add(h)
            s.flush()
            hid = h.id
        self.assertIn("hata", KE.hareketten_coz(hid))
        # çoklu seçim ve sıralama
        t = ttk.Treeview(self.kok.icerik, selectmode="extended")
        t.pack()
        for i in (t2, t1):
            t.insert("", "end", iid=str(i))
        c = self.KU.cubuk_bagla(t, lambda iid: self.KU.kaynak_taksit(int(iid), kid))
        t.selection_set((str(t1), str(t2)))
        self.assertIsNone(c.calistir("odeme"))
        t.move(str(t1), "", 0)
        t.selection_set(str(t1))
        f = c.calistir("odeme")
        self.assertEqual(f.taksit_id, t1)
        f.destroy()
        # eski sorgu
        bekleyen = []
        with patch("ui_bg.arka_planda", lambda w, i, ok, err: bekleyen.append((i, ok))):
            q = self.KU.ArkaPlanSorgu(t)
            gelen = []
            q.calistir(lambda: 1, gelen.append)
            q.calistir(lambda: 2, gelen.append)
            bekleyen[1][1](2)
            bekleyen[0][1](1)
        self.assertEqual(gelen, [2])

    # --- 7
    def test_07_pencere_yenileme_ve_ayrim(self):
        from kredi_taksit_masraf_ui import KrediTaksitMasrafDialog

        kid, (t1,) = self._kredi([(D("10000"), D("2000"), self.bugun)])
        k2, _ = self._kredi([(D("10"), D("0"), self.bugun)])
        o = self._ode(t1, bilesen={"anapara": D("5000"), "faiz": D("1000")}, tur="KISMI")
        p = self._panel()
        w = self._hucre(p, go.TAKVIM_ADI[go.KREDI])
        w.geometry("1000x560")
        w.update()
        self.assertIsNot(w._ozet_lbl.master, w._kredi_bar)
        self.assertIs(w._kredi_bar.master, w)
        self.assertLessEqual(w._kredi_cubuk.winfo_reqwidth(), 1000)
        self._sec(w, t1)
        m = w._kredi_cubuk.calistir("masraf")
        self.assertEqual([m.nb.tab(i, "text") for i in range(2)], ["Planlanan / Kalan Masraf", "Gerçekleşen Giderler"])
        self.assertEqual(len(m.gercek), 1)
        self.assertEqual(str(m.transient()), str(w))
        olaylar = []
        self.KU.dinle(self.kok.icerik, olaylar.append, kredi_id=k2, ad="baska")
        kapali = tk.Frame(self.kok.icerik)
        self.KU.dinle(kapali, olaylar.append, ad="kapali")
        kapali.destroy()
        m._satirlar[0]["tutar"] = D("2500")
        m._satirlar[0]["durum"] = "KESIN"
        m._kaydet()
        self.assertIsNotNone(m.result, self.mesajlar)
        self.assertEqual(olaylar, [])
        self.assertEqual(KE.odeme_detay(o["odeme_id"])["gider"], D("1000"))
        m = KrediTaksitMasrafDialog(w, t1)
        self.assertIsNone(m._gercek_duzelt())
        m.gercek_tablo.selection_set(next(iter(m.gercek)))
        f = m._gercek_duzelt()
        self.assertEqual(f.baglam.odeme_id, o["odeme_id"])
        self.assertEqual(str(f.transient()), str(w))
        f.destroy()
        # yenileme hatası kaydı bozmaz
        self.KU.dinle(self.kok.icerik, lambda _o: 1 / 0, ad="bozuk")
        with patch.object(messagebox, "askretrycancel", lambda *a, **k: False):
            self.assertEqual(self.KU.bildir(KE.baglam_al(taksit_id=t1), parent=self.kok), ["bozuk"])

    def test_07b_diger_ekranlar(self):
        import banka_hareket_araclar_ui as bh
        import banka_kredi_ui as bk
        import belge_onizleme_ui as bo
        import finans_ui as fu
        from database.finans_service import FinansService
        from kredi_taksit_masraf_ui import EkMasrafDialog, KrediTaksitMasrafDialog

        kid, (t1, t2) = self._kredi([(D("1000"), D("100"), self.bugun), (D("1000"), D("100"), self.bugun)])
        o = KE.odeme_detay(self._ode(t1)["odeme_id"])
        kart = FinansService.banka_karti_getir(self.kart_id)
        ana = fu.BankaAnaKartDialog(self.kok, kart)
        ana._kredi_listesini_yenile()
        ana.kredi_tablo.selection_set(str(kid))
        s = ana.kredi_tablo._kredi_cubuk.calistir("odeme")
        self.assertIn(str(t2), s.kayitlar)
        s.destroy()
        ana._gecmisi_yenile()
        self._kaynak_bul(ana.gecmis_tablo._kredi_cubuk, t1)
        ana.destroy()
        ek = bh.HesapEkstresiDialog(self.kok, hesap_id=self.mev_id)
        ek.onizle()
        self._kaynak_bul(ek.tv._kredi_cubuk, t1)
        ek.destroy()
        fu.YatirimHesaplariDialog(self.kok, kart).destroy()
        alt = fu.AltHesapIslemDialog(self.kok, kart, "KREDILER", "Krediler")
        self._kaynak_bul(alt._kredi_cubuk, t1)
        alt.destroy()
        for tur in ("KASA", "BANKA"):
            fu._hesap_sayfasi(self.kok, tur, tur)
            self.assertTrue(self._cubuklar(self.kok.icerik))
        bk.odenen_taksitler_sayfasi_goster(self.kok)
        c = self._cubuklar(self.kok.icerik)[0]
        self.assertFalse(self._kaynak_bul(c, t1)["odenebilir"])
        det = bk.KrediDetayPenceresi(self.kok, kid)
        det._bagli()
        bag = self._cubuklar(det)[-1]
        self._kaynak_bul(bag, t1)
        det.tablo.selection_set(str(t2))
        f = det._kismi()
        self.assertEqual(f._odeme_sekli.get(), "KISMI")
        f.destroy()
        det.destroy()
        bk.KrediOdemeGeriAlDialog(self.kok, t1).destroy()
        gorulen = []
        with patch.object(tk.Misc, "wait_window", lambda _s, w=None: (gorulen.append(w), w.destroy())):
            self.assertTrue(bo._kredi_belge_ac(self.kok, o["belge_no"]))
            self.assertTrue(hasattr(gorulen[-1], "_kredi_cubuk"))
            g = o["giderler"][0]
            self.assertTrue(bo.gider_fisi_onizle(self.kok, g["belge_no"]))
            self.assertTrue(hasattr(gorulen[-1], "_kredi_cubuk"))
            h = o["bacaklar"][0]
            self.assertTrue(bo.hareket_belgeyi_ac(self.kok, h["tur"], h["belge_no"], kaynak="finans_hareketi",
                                                  kayit_id=h["hareket_id"]))
            self.assertIsInstance(gorulen[-1], self.KU.TaksitAyrintiPenceresi)
        m = KrediTaksitMasrafDialog(self.kok, t1)
        e = m._ek_masraf()
        self.assertIsInstance(e, EkMasrafDialog)
        e.tutar.insert(0, "25,00")
        e._kaydet()
        self.assertIsNotNone(e.result, self.mesajlar)
        self.assertEqual(KE.taksit_detay(t1)["gecerli_odenen"], D("1125"))

    # --- 8
    def test_08_servisler_ayni_surecte(self):
        kid, (t1,) = self._kredi([(D("1000"), D("100"), self.bugun)])
        b = KE.baglam_al(taksit_id=t1, kredi_id=kid)
        with KE.kayit_baglami(b):
            M.plan_kaydet(t1, [{"tur": "FAIZ", "aciklama": "Faiz", "tutar": "120", "durum": "KESIN",
                                "para_birimi": "TRY"}], beklenen_surum=b.taksit_surum)
        b = KE.baglam_yenile(b)
        with KE.kayit_baglami(b):
            o = self._ode(t1)
        b = KE.baglam_al(taksit_id=t1)
        with KE.kayit_baglami(b):
            ek = M.ek_masraf_tahsil(t1, [{"tur": "DIGER", "tutar": "50"}], odeme_tarihi=self.bugun,
                                    banka_hesap_id=self.mev_id, transaction_id="ek-1", gercek_cikan=D("50"),
                                    beklenen_surum=b.taksit_surum)
        e = KE.odeme_detay(ek["odeme_id"])
        self.assertEqual((e["anapara"], e["gider"]), (D("0"), D("50")))
        self.assertEqual(KE.odeme_detay(o["odeme_id"])["pay"], D("1120"))
        from database import gider_kart_odeme_service as gk

        gid = KE.odeme_detay(o["odeme_id"])["giderler"][0]["id"]
        with self.assertRaises(ValueError):
            gk.gider_fisi_kalici_sil(gid, "test")


if __name__ == "__main__":
    unittest.main()
