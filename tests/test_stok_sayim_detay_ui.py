"""Sayım fişi detay ekranı (sekmeler), muhasebe fişi hazırlama, düzelt, kalıcı sil, sayılmayanları bul, liste."""

from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from tkinter import ttk
from unittest.mock import patch

from sqlalchemy import func, select

import stok_sayim_detay_ui as dui
import stoklar_ui as ui
from database import stok_sayim_muhasebe_service as ms
from database.database import get_session
from database.models.genel_muhasebe import HesapPlani, MuhasebeHesapEsleme
from database.models.stok import Depo, StokKarti
from database.models.stok_sayim import StokSayimFisi
from database.muhasebe_service import MuhasebeService
from database.stok_sayim_service import StokSayimService
from tests.stok_test_ortami import StokOrtami
from tests.test_stok_sayim_muhasebe import HESAPLAR

D = Decimal


def _agac_bul(kok, sinif):
    bulunan = []

    def gez(w):
        for c in w.winfo_children():
            if isinstance(c, sinif):
                bulunan.append(c)
            gez(c)

    gez(kok)
    return bulunan


def _dugme(kok, metin):
    for b in _agac_bul(kok, tk.Button):
        if b.cget("text") == metin:
            return b
    raise AssertionError(f"Düğme yok: {metin}")


class DetayUiTest(unittest.TestCase):
    def setUp(self):
        try:
            self.app = tk.Tk()
            self.app.withdraw()
        except tk.TclError as e:  # pragma: no cover
            self.skipTest(f"Tk yok: {e}")
        self.app.icerik = tk.Frame(self.app)
        self.app.icerik.pack(fill="both", expand=True)
        self.o = StokOrtami("sayim_detay_ui")
        with get_session() as s:
            self.depo_id = int(s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO")))
            firma_id = MuhasebeService.yerel_firma_id(s)
            for kod, ad, tur, anahtar in HESAPLAR:
                h = HesapPlani(firma_id=firma_id, hesap_kodu=kod, hesap_adi=ad, hesap_seviyesi=3, hesap_turu=tur,
                               borc_toplam=0, alacak_toplam=0, aktif=True)
                s.add(h)
                s.flush()
                if anahtar:
                    s.add(MuhasebeHesapEsleme(firma_id=firma_id, anahtar=anahtar, aciklama=anahtar, hesap_id=h.id,
                                              aktif=True))
        self._yedek = tempfile.TemporaryDirectory(prefix="sayim_ui_yedek_")
        self.mesajlar: list[str] = []
        self.yamalar = [
            patch.object(dui.messagebox, "showinfo", lambda b, m, **k: self.mesajlar.append(m)),
            patch.object(dui.messagebox, "showwarning", lambda b, m, **k: self.mesajlar.append(m)),
            patch.object(dui.messagebox, "showerror", lambda b, m, **k: self.mesajlar.append(m)),
            patch.object(dui.messagebox, "askyesno", lambda *a, **k: True),
        ]
        for y in self.yamalar:
            y.start()
        self.o.urun_ekle("A", "Ürün A")
        self.o.alis(10, 10, date(2026, 9, 1), lot="LA", kod="A")
        self.o.urun_ekle("B", "Ürün B")
        self.o.alis(30, 10, date(2026, 9, 1), lot="LB", kod="B")

    def tearDown(self):
        for y in reversed(self.yamalar):
            y.stop()
        try:
            self.app.destroy()
        except Exception:  # noqa: BLE001
            pass
        self._yedek.cleanup()
        self.o.kapat()

    def sid(self, kod):
        with get_session() as s:
            return int(s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == kod)))

    def sayim(self):
        fis = StokSayimService.taslak_kaydet(self.depo_id, date(2026, 9, 10), [
            {"stok_id": self.sid("A"), "sayilan_miktar": 60}, {"stok_id": self.sid("B"), "sayilan_miktar": 10}])
        StokSayimService.uygula(fis)
        return fis

    def ac(self, fis):
        dui.sayim_fis_detay_penceresi(self.app, fis, lambda: None)
        self.app.update_idletasks()
        return [w for w in self.app.winfo_children() if isinstance(w, tk.Toplevel)][-1]

    def test_sekmeler_satirlar_stok_fisleri_parasal_ozet(self):
        fis = self.sayim()
        pen = self.ac(fis)
        sekmeler = [pen.defter.tab(i, "text") for i in range(pen.defter.index("end"))]
        self.assertEqual(sekmeler, ["Satırlar", "Oluşan Giriş/Çıkış Fişleri", "Parasal Özet", "Muhasebe Durumu"])
        satirlar = [pen.tablo.item(i, "values") for i in pen.tablo.get_children()]
        self.assertEqual({v[0]: (v[2], v[3], v[4]) for v in satirlar}, {"A": ("10", "60", "50"), "B": ("30", "10", "-20")})
        fisler = [pen.stok_fis_tablo.item(i, "values") for i in pen.stok_fis_tablo.get_children()]
        self.assertEqual(len(fisler), 2)
        self.assertTrue(any("SAYIM GİRİŞ" in v[0] for v in fisler) and any("SAYIM ÇIKIŞ" in v[0] for v in fisler))
        etiketler = " ".join(str(l.cget("text")) for l in _agac_bul(pen, tk.Label))
        for parca in ("NET SAYIM FARKI: +300,00", "Belge No", "Referans Tarih-Saat", "Şube", "Depo",
                      "Sayım Giriş Tutarı", "Bekliyor"):
            self.assertIn(parca, etiketler)
        for ad in ("Muhasebe Fişi Hazırla", "Farkı Sonuçlandır", "Düzelt", "Kalıcı Sil", "İptal Et / Geri Al",
                   "Excel'e Aktar (CSV)"):
            _dugme(pen, ad)

    def test_muhasebe_fisi_hazirla_kesinlestir_ve_sonuclandir(self):
        fis = self.sayim()
        pen = self.ac(fis)
        gosterilen = []
        with patch.object(dui, "muhasebe_onizleme_onayla", lambda p, on: gosterilen.append(on) or True):
            _dugme(pen, "Muhasebe Fişi Hazırla").invoke()
        self.assertEqual(gosterilen[0]["fazla"], D("500.00"))
        self.assertEqual(ms.durum(fis)["kod"], ms.DURUM_TASLAK)
        _dugme(pen, "Muhasebe Fişi Hazırla").invoke()                   # ikinci fiş açılmaz
        self.assertEqual(ms.durum(fis)["kod"], ms.DURUM_TASLAK)
        _dugme(pen, "Mahsubu Kesinleştir").invoke()
        self.assertEqual(ms.durum(fis)["kod"], ms.DURUM_GECICI)
        satirlar = [pen.muhasebe_tablo.item(i, "values") for i in pen.muhasebe_tablo.get_children()]
        self.assertEqual(satirlar[0][0], "İlk mahsup (197/397)")
        etiketler = " ".join(str(l.cget("text")) for l in _agac_bul(pen, tk.Label))
        self.assertIn("Geçici hesaplarda", etiketler)
        r = ms.sonuclandir(fis, "FAZLA", karsi_hesap_kodu="679.01.0001", neden="Sayım fazlası geliri", kesinlestir=True)
        self.assertEqual(r["tutar"], D("500.00"))

    def test_hesap_esleme_eksikse_fis_hazirlanmaz(self):
        fis = self.sayim()
        with get_session() as s:
            e = s.scalar(select(MuhasebeHesapEsleme).where(MuhasebeHesapEsleme.anahtar == "sayim_fazlasi_397"))
            e.aktif = False
        pen = self.ac(fis)
        cagri = []
        with patch.object(dui, "hesap_esleme_penceresi", lambda p: cagri.append(1) or False):
            _dugme(pen, "Muhasebe Fişi Hazırla").invoke()
        self.assertEqual(cagri, [1])
        self.assertEqual(ms.durum(fis)["kod"], ms.DURUM_BEKLIYOR)

    def test_duzelt_ve_kalici_sil_ekrandan(self):
        fis = self.sayim()
        pen = self.ac(fis)
        iid = next(i for i in pen.tablo.get_children() if pen.tablo.item(i, "values")[0] == "A")
        pen.tablo.selection_set(iid)
        yanitlar = iter(["40", "Yanlış sayım"])
        with patch.object(dui, "sor_metin", lambda *a, **k: next(yanitlar)):
            _dugme(pen, "Düzelt").invoke()
        self.assertEqual(self.o.lot_toplam(kod="A"), D("40"))
        self.assertEqual(StokSayimService.getir(fis)["satirlar"][0]["fark"], D("30"))
        pen2 = self.ac(fis)
        no = StokSayimService.getir(fis)["fis_no"]
        yanitlar = iter(["Deneme sayımı", no])
        with patch.object(dui, "sor_metin", lambda *a, **k: next(yanitlar)), \
                patch.object(StokSayimService, "_yedek_yaz", staticmethod(lambda s, n, k: f"{self._yedek.name}/y.json")):
            _dugme(pen2, "Kalıcı Sil").invoke()
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count(StokSayimFisi.id))), 0)
        self.assertEqual((self.o.lot_toplam(kod="A"), self.o.lot_toplam(kod="B")), (D("10"), D("30")))

    def test_kalici_sil_yanlis_onay_numarasi_silmez(self):
        fis = self.sayim()
        pen = self.ac(fis)
        yanitlar = iter(["Neden", "YANLIS"])
        with patch.object(dui, "sor_metin", lambda *a, **k: next(yanitlar)):
            _dugme(pen, "Kalıcı Sil").invoke()
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count(StokSayimFisi.id))), 1)

    def _icerik_hazirla(self):
        self.app.geometry("1280x720+10+10")
        self.app._icerigi_temizle = lambda: [w.destroy() for w in self.app.icerik.winfo_children()]

    def test_sayilmayanlari_bul_otomatik_sifirlamaz_secileni_sifirlar(self):
        import stok_sayim_form_ui as sform

        self.o.urun_ekle("C", "Ürün C")
        self.o.alis(5, 10, date(2026, 9, 1), lot="LC", kod="C")
        self._icerik_hazirla()
        kok = sform.sayim_fis_formu_goster(self.app)
        self.app.update_idletasks()
        f = kok.sayim_form
        self.assertEqual(len(f["tablo"].get_children()), 0)
        f["depo_getir"]()
        self.assertEqual(len(f["tablo"].get_children()), 3)
        pen = f["sayilmayan"]()
        t = pen.tablo
        self.assertEqual(len(t.get_children()), 3)                          # hiçbiri sıfırlanmadı
        self.assertTrue(all(s["sayilan_miktar"] is None for s in f["satir_veri"].values()))
        sec = next(i for i in t.get_children() if t.item(i, "values")[0] == "C")
        t.selection_set(sec)
        _dugme(pen, "Seçilenleri Sıfır Say").invoke()
        durum = {s["kod"]: s["sayilan_miktar"] for s in f["satir_veri"].values()}
        self.assertEqual(durum["C"], D("0"))                                # 5 → 0 açıkça
        self.assertIsNone(durum["A"])
        self.assertIsNone(durum["B"])

    def test_liste_sutunlari_filtre_ve_dugmeler(self):
        import stok_sayim_liste_ui as sliste

        fis = self.sayim()
        ms.fisi_hazirla(fis, kesinlestir=True)
        self._icerik_hazirla()
        sliste.sayim_fis_listesi_goster(self.app)
        self.app.update_idletasks()
        kok = self.app.icerik.winfo_children()[0]
        h = kok.sayim_liste
        for ad in ("+ Yeni Sayım Fişi", "Aç / Düzenle", "Onayla / Uygula", "Listele"):
            _dugme(kok, ad)
        liste = h["tablo"]
        basliklar = [liste.heading(c, "text") for c in liste["columns"]]
        self.assertIn("Muhasebe Durumu", basliklar)
        self.assertIn("Şube", basliklar)
        satir = liste.item(liste.get_children()[0], "values")
        self.assertEqual(satir[basliklar.index("Muhasebe Durumu")], "Geçici hesaplarda (197/397)")
        f = h["filtre"]
        f["sutun"].set("Muhasebe Durumu")
        f["sutun"].event_generate("<<ComboboxSelected>>")
        f["a"].insert(0, "zzz-yok")
        h["yenile"]()
        self.assertEqual(len(liste.get_children()), 0)
        f["a"].delete(0, "end")
        f["a"].insert(0, "geçici")                                          # kısmi, büyük/küçük duyarsız
        h["yenile"]()
        self.assertEqual(len(liste.get_children()), 1)


if __name__ == "__main__":
    unittest.main()
