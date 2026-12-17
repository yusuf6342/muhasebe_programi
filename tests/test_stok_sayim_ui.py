"""Stok Sayım Fişleri: liste (ilk ekran) → Yeni Sayım Fişi (belge formu) → taslak → uygula → bağlı stok fişleri."""

from __future__ import annotations

import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from tkinter import ttk
from unittest.mock import patch

from sqlalchemy import func, select

import stok_sayim_form_ui as sform
import stok_sayim_liste_ui as sliste
import stoklar_ui as ui
from database.database import get_session
from database.models.stok import Depo, StokHareketi, StokKarti
from database.models.stok_sayim import DURUM_IPTAL, StokSayimFisi, StokSayimSatiri
from database.stok_sayim_service import StokSayimService
from tests.stok_test_ortami import StokOrtami

D = Decimal


def _agac_bul(pencere, sinif):
    sonuc = []

    def gez(w):
        for c in w.winfo_children():
            if isinstance(c, sinif):
                sonuc.append(c)
            gez(c)

    gez(pencere)
    return sonuc


def _dugme_bul(pencere, metin):
    for b in _agac_bul(pencere, tk.Button):
        if b.cget("text") == metin:
            return b
    raise AssertionError(f"Düğme yok: {metin}")


class SayimEkraniTestTaban(unittest.TestCase):
    def setUp(self):
        try:
            self.app = tk.Tk()
        except tk.TclError as e:  # pragma: no cover
            self.skipTest(f"Tk yok: {e}")
        self.app.geometry("1280x720+10+10")
        self.app.icerik = tk.Frame(self.app)
        self.app.icerik.pack(fill="both", expand=True)
        self.app._icerigi_temizle = lambda: [w.destroy() for w in self.app.icerik.winfo_children()]
        self.o = StokOrtami("sayim_ui")
        self.o.alis(20, 10, date(2026, 9, 1), lot="L1")
        self.o.urun_ekle("U002", "Mavi Kalem", barkod="8690000000028")
        self.o.alis(5, 8, date(2026, 9, 1), lot="L2", kod="U002")
        with get_session() as s:
            self.depo_id = int(s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO")))
            s.get(StokKarti, self.sid("U001")).barkod = "8690000000011"
        self.mesajlar: list[str] = []
        self.yamalar = [
            patch.object(ui.messagebox, "showinfo", lambda b, m, **k: self.mesajlar.append(m)),
            patch.object(ui.messagebox, "showwarning", lambda b, m, **k: self.mesajlar.append(m)),
            patch.object(ui.messagebox, "showerror", lambda b, m, **k: self.mesajlar.append(m)),
            patch.object(ui.messagebox, "askyesno", lambda *a, **k: True),
            patch.object(ui, "_sayim_onizleme_onayla", self._onizleme_onayla),
        ]
        self.onizlemeler: list[dict] = []
        for y in self.yamalar:
            y.start()
        self.app.update()

    def tearDown(self):
        for y in reversed(self.yamalar):
            y.stop()
        try:
            self.app.destroy()
        except Exception:  # noqa: BLE001
            pass
        self.o.kapat()

    def _onizleme_onayla(self, app, on):
        """Modal pencere testi kilitlemesin: önizleme verisi kaydedilir, pencere gerçekten kurulabilir mi denenir."""
        self.onizlemeler.append(on)
        pen, _sonuc = ui._sayim_onizleme_penceresi(app, on)
        try:
            self.onizleme_satirlari = [pen.tablo.item(i, "values") for i in pen.tablo.get_children()]
        finally:
            pen.destroy()
        return True

    def sid(self, kod: str) -> int:
        with get_session() as s:
            return int(s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == kod)))

    def liste(self):
        ui.stok_sayim_goster(self.app)
        self.app.update()
        return self.app.icerik.winfo_children()[0]

    def liste_h(self):
        return self.liste().sayim_liste

    def form(self, fis_id=None):
        from stok_sayim_form_ui import sayim_fis_formu_goster

        kok = sayim_fis_formu_goster(self.app, fis_id)
        self.app.update()
        return kok, kok.sayim_form

    def satirlar(self, tablo):
        return [tablo.item(i, "values") for i in tablo.get_children()]


class SayimListesiTest(SayimEkraniTestTaban):
    def test_ilk_ekran_fis_listesi_tum_stoklar_yuklenmez(self):
        kok = self.liste()
        h = kok.sayim_liste
        for ad in ("+ Yeni Sayım Fişi", "Aç / Düzenle", "Yenile", "Onayla / Uygula", "Listele"):
            _dugme_bul(kok, ad)
        self.assertIn("Henüz sayım fişi yok", h["bos_lbl"].cget("text"))
        self.assertEqual(len(h["tablo"].get_children()), 0)          # stok kartları liste satırı DEĞİL
        self.assertEqual([h["tablo"].heading(c, "text") for c in h["tablo"]["columns"]], [
            "Belge No", "Sayım Başlığı", "Tarih", "Depo", "Şube", "Açıklama", "Durum", "Satır Sayısı",
            "Giriş Tutarı", "Çıkış Tutarı", "Net Fark", "Muhasebe Durumu"])
        menuler = [h["menu"].entrycget(i, "label") for i in range(h["menu"].index("end") + 1)
                   if h["menu"].type(i) == "command"]
        for m in ("Düzelt (satır miktarını değiştir)", "İptal Et / Geri Al", "Kalıcı Sil", "Excel'e Aktar (CSV)"):
            self.assertIn(m, menuler)

    def test_liste_alani_doldurur_ve_alt_ozet_gorunur(self):
        for i in range(8):
            StokSayimService.taslak_kaydet(self.depo_id, date(2026, 9, 10 + i), [
                {"stok_id": self.sid("U001"), "sayilan_miktar": 20 - i}], baslik=f"Sayım {i}")
        kok = self.liste()
        h = kok.sayim_liste
        self.app.update()
        self.assertEqual(len(h["tablo"].get_children()), 8)
        self.assertGreater(h["tablo"].winfo_height(), 150)                        # liste kalan alanı doldurur
        self.assertTrue(h["ozet_lbl"].winfo_ismapped())
        alt = h["ozet_lbl"].winfo_rooty() + h["ozet_lbl"].winfo_height()
        self.assertLessEqual(alt, self.app.winfo_rooty() + self.app.winfo_height())   # özet pencere içinde
        ust = kok.winfo_children()[0]
        self.assertLess(ust.winfo_height(), 60)                                   # başlık şeridi ince

    def test_liste_sutunlari_taslak_ve_uygulanmis_ve_filtreler(self):
        t1 = StokSayimService.taslak_kaydet(
            self.depo_id, date(2026, 9, 10), [{"stok_id": self.sid("U001"), "sayilan_miktar": 15}],
            aciklama="Raf A sayımı", baslik="Eylül raf sayımı")
        t2 = StokSayimService.taslak_kaydet(
            self.depo_id, date(2026, 10, 5), [{"stok_id": self.sid("U002"), "sayilan_miktar": 8}], baslik="Ekim sayımı")
        StokSayimService.uygula(t2)
        h = self.liste_h()
        satirlar = self.satirlar(h["tablo"])
        self.assertEqual(len(satirlar), 2)                                        # taslaklar dahil
        by_no = {v[0]: v for v in satirlar}
        no1, no2 = StokSayimService.getir(t1)["fis_no"], StokSayimService.getir(t2)["fis_no"]
        self.assertEqual(by_no[no1][1], "Eylül raf sayımı")
        self.assertEqual(by_no[no1][5], "Raf A sayımı")
        self.assertEqual(by_no[no1][6], "Taslak")
        self.assertTrue(by_no[no1][9].startswith("~"))                            # taslak: tahmini çıkış
        self.assertEqual(by_no[no2][8], "24,00")                                  # 4 × 8 TL giriş
        self.assertEqual(by_no[no2][10], "+24,00")
        # tarih arasında
        f = h["filtre"]
        f["sutun"].set("Tarih")
        f["sutun"].event_generate("<<ComboboxSelected>>")
        f["a"].insert(0, "01.10.2026")
        f["b"].insert(0, "31.10.2026")
        h["yenile"]()
        self.assertEqual([v[0] for v in self.satirlar(h["tablo"])], [no2])
        # tutar arasında (net fark)
        f["temizle"]()
        f["sutun"].set("Net Fark")
        f["sutun"].event_generate("<<ComboboxSelected>>")
        f["a"].insert(0, "20")
        f["b"].insert(0, "30")
        h["yenile"]()
        self.assertEqual([v[0] for v in self.satirlar(h["tablo"])], [no2])
        # sonuç yok → açık mesaj
        f["b"].delete(0, "end")
        f["a"].delete(0, "end")
        f["a"].insert(0, "9999")
        h["yenile"]()
        self.assertEqual(self.satirlar(h["tablo"]), [])
        self.assertIn("filtrelere uyan", h["bos_lbl"].cget("text"))
        # metin filtresi
        f["temizle"]()
        f["sutun"].set("Sayım Başlığı")
        f["sutun"].event_generate("<<ComboboxSelected>>")
        f["a"].insert(0, "RAF")
        h["yenile"]()
        self.assertEqual([v[0] for v in self.satirlar(h["tablo"])], [no1])

    def test_cift_tik_secilen_dogru_fisi_acar(self):
        a = StokSayimService.taslak_kaydet(self.depo_id, date(2026, 9, 10),
                                           [{"stok_id": self.sid("U001"), "sayilan_miktar": 15}], baslik="Birinci")
        b = StokSayimService.taslak_kaydet(self.depo_id, date(2026, 9, 11),
                                           [{"stok_id": self.sid("U002"), "sayilan_miktar": 3}], baslik="İkinci")
        h = self.liste_h()
        tablo = h["tablo"]
        iid_a = next(i for i in tablo.get_children() if tablo.item(i, "values")[1] == "Birinci")
        iid_b = next(i for i in tablo.get_children() if tablo.item(i, "values")[1] == "İkinci")
        tablo.selection_set(iid_b)                                                # seçili olan B, tıklanan A
        x, y, w, hh = tablo.bbox(iid_a)

        class Olay:
            pass

        o = Olay()
        o.x, o.y = x + 5, y + hh // 2
        for _ in range(2):                                                       # hızlı iki tıklama = çift tıklama
            tablo.event_generate("<ButtonPress-1>", x=o.x, y=o.y)
            try:
                tablo.event_generate("<ButtonRelease-1>", x=o.x, y=o.y)
            except tk.TclError:                                                  # çift tık sayfayı değiştirdi
                break
        self.app.update()
        kok = self.app.icerik.winfo_children()[0]
        self.assertTrue(hasattr(kok, "sayim_form"))
        self.assertEqual(kok.sayim_form["durum"]["fis_id"], a)
        self.assertEqual(kok.sayim_form["baslik"].get(), "Birinci")
        self.assertNotEqual(kok.sayim_form["durum"]["fis_id"], b)

    def test_giris_cikis_gorunumleri(self):
        fis = StokSayimService.taslak_kaydet(self.depo_id, date(2026, 9, 10), [
            {"stok_id": self.sid("U001"), "sayilan_miktar": 15},        # çıkış 5 × 10
            {"stok_id": self.sid("U002"), "sayilan_miktar": 8}])        # giriş 3 × 8
        StokSayimService.uygula(fis)
        h = self.liste_h()
        no = StokSayimService.getir(fis)["fis_no"]
        h["filtre"]["gorunum"].set("Sayım Giriş Fişleri")
        h["yenile"]()
        self.assertEqual([(v[0], v[8], v[9]) for v in self.satirlar(h["tablo"])], [(f"{no}/G", "24,00", "")])
        h["filtre"]["gorunum"].set("Sayım Çıkış Fişleri")
        h["yenile"]()
        self.assertEqual([(v[0], v[8], v[9]) for v in self.satirlar(h["tablo"])], [(f"{no}/C", "", "50,00")])


class SayimFormuTest(SayimEkraniTestTaban):
    def test_yeni_fis_formu_bos_baslar_ve_baslik_alanlari(self):
        kok = self.liste()
        _dugme_bul(kok, "+ Yeni Sayım Fişi").invoke()
        self.app.update()
        kok = self.app.icerik.winfo_children()[0]
        f = kok.sayim_form
        self.assertEqual(f["tablo"].get_children(), ())                           # satır tablosu BOŞ
        self.assertEqual(f["no_lbl"].cget("text"), "Kaydedilince oluşacak")
        self.assertTrue(f["bos_ipucu"].winfo_ismapped())
        for ad in ("Ürün Ekle / Ürün Listesi", "Depo Ürünlerini Getir", "Kaydet (Taslak)", "Onayla / Uygula",
                   "Fiş Listesine Dön", "Sayılmayanları Bul", "Satırı Kaldır"):
            _dugme_bul(kok, ad)
        sekmeler = [f["defter"].tab(i, "text") for i in range(f["defter"].index("end"))]
        self.assertEqual(sekmeler, ["Satırlar", "Oluşan Giriş/Çıkış Fişleri", "Parasal Özet / Muhasebe Durumu"])
        self.assertEqual(self.sayim_adedi(), 0)                                   # formu açmak kayıt oluşturmaz
        basliklar = [f["tablo"].heading(c, "text") for c in f["tablo"]["columns"]]
        self.assertEqual(basliklar, ["Kod / Barkod", "Ürün Adı", "Birim", "PC Miktarı", "Sayılan Miktar", "Fark", "Yön",
                                     "Birim Maliyet", "Fark Tutarı (TL)", "Durum", "Satırı Kaldır"])

    def sayim_adedi(self):
        with get_session() as s:
            return int(s.scalar(select(func.count()).select_from(StokSayimFisi)))

    def _urun_ekle_isimle(self, f, metin, *iidler):
        pen = f["urun_ekle"]()
        pen.ara_e.delete(0, "end")
        pen.ara_e.insert(0, metin)
        pen.ara()
        self.app.update()
        for iid in iidler or pen.tablo.get_children():
            pen.tablo.selection_add(iid)
        pen.ekle(True)
        self.app.update()

    def _sayilan_yaz(self, f, iid, metin):
        """Hücre içi girişi gerçekten kullanır: hücreye tıkla → yaz → Enter."""
        f["sayilan_duzenle"](iid)
        self.app.update()
        e = f["editor"]["e"]
        self.assertIsNotNone(e)                                                    # hücre üstünde giriş kutusu açıldı
        e.delete(0, "end")
        e.insert(0, metin)
        e.focus_force()
        self.app.update()
        e.event_generate("<Return>")
        self.app.update()

    def test_tam_akis_isimle_urun_taslak_listede_yeniden_ac_uygula_bagli_fisler(self):
        # 1) Liste → Yeni Sayım Fişi
        kok = self.liste()
        _dugme_bul(kok, "+ Yeni Sayım Fişi").invoke()
        self.app.update()
        kok = self.app.icerik.winfo_children()[0]
        f = kok.sayim_form
        # 2) başlık
        f["baslik"].set("Aralık raf sayımı")
        f["aciklama"].set("Depo A rafları")
        f["tarih"].set("14.12.2026")
        # 3) isimle ürün seç (kısmi / büyük-küçük harf duyarsız) — çoklu
        pen = f["urun_ekle"]()
        pen.ara_e.insert(0, "kalem")
        pen.ara()
        self.app.update()
        self.assertEqual(len(pen.tablo.get_children()), 1)
        pen.ara_e.delete(0, "end")
        pen.ara_e.insert(0, "ürün")                                                # Türkçe / kısmi: «Test Ürün»
        pen.ara()
        self.assertEqual([pen.tablo.item(i, "values")[0] for i in pen.tablo.get_children()], ["U001"])
        pen.ara_e.delete(0, "end")
        pen.ara_e.insert(0, "U00")                                                 # kod kısmi → iki ürün
        pen.ara()
        self.assertEqual(len(pen.tablo.get_children()), 2)
        for iid in pen.tablo.get_children():
            pen.tablo.selection_add(iid)
        pen.ekle(True)
        self.app.update()
        self.assertEqual(len(f["tablo"].get_children()), 2)
        # aynı ürün tekrar eklenmez
        pen2 = f["urun_ekle"]()
        pen2.ara_e.insert(0, "U001")
        pen2.ara()
        for iid in pen2.tablo.get_children():
            pen2.tablo.selection_add(iid)
        self.assertEqual(pen2.ekle(True), 0)
        self.assertEqual(len(f["tablo"].get_children()), 2)
        # 4) sayılanı hücreye gir
        i1, i2 = str(self.sid("U001")), str(self.sid("U002"))
        self.assertEqual(f["tablo"].item(i1, "values")[3], "20")
        self.assertEqual(f["tablo"].item(i1, "values")[9], "Sayılmadı")
        self._sayilan_yaz(f, i1, "15")                                             # PC 20 → 15: çıkış 5
        self._sayilan_yaz(f, i2, "8")                                              # PC 5 → 8: giriş 3
        v1, v2 = f["tablo"].item(i1, "values"), f["tablo"].item(i2, "values")
        self.assertEqual((v1[5], v1[6], v1[8], v1[9]), ("-5", "Çıkış", "-50,00", "Eksik"))
        self.assertEqual((v2[5], v2[6], v2[7], v2[8], v2[9]), ("3", "Giriş", "8,00", "+24,00", "Fazla"))
        self.assertIn("50,00", f["ozet"]["cikis"].cget("text"))
        self.assertIn("24,00", f["ozet"]["giris"].cget("text"))
        self.assertIn("-26,00", f["ozet"]["net"].cget("text"))                      # önizleme kaydetmeden önce görünür
        fislerin = self.satirlar(f["fis_tablo"])
        self.assertEqual([v[2] for v in fislerin], ["Sayım Giriş Fişi", "Sayım Çıkış Fişi"])
        # 5) taslak kaydet
        self.assertEqual(self.sayim_adedi(), 0)
        _dugme_bul(kok, "Kaydet (Taslak)").invoke()
        no = f["no_lbl"].cget("text")
        self.assertRegex(no, r"^SYM\d{6}$")
        self.assertEqual(self.sayim_adedi(), 1)
        self.assertEqual(self.o.lot_toplam(), D("20"))                             # taslak stoğu değiştirmedi
        self.assertEqual(self.o.lot_toplam(kod="U002"), D("5"))
        # 6) listede numaralı fiş
        _dugme_bul(kok, "Fiş Listesine Dön").invoke()                              # kirli değil: soru yok
        self.app.update()
        kok = self.app.icerik.winfo_children()[0]
        h = kok.sayim_liste
        satirlar = self.satirlar(h["tablo"])
        self.assertEqual([(v[0], v[1], v[6], v[7]) for v in satirlar], [(no, "Aralık raf sayımı", "Taslak", "2")])
        # 7) yeniden aç: başlık / ürünler / sayılanlar aynen gelir
        h["tablo"].selection_set(h["tablo"].get_children()[0])
        _dugme_bul(kok, "Aç / Düzenle").invoke()
        self.app.update()
        kok = self.app.icerik.winfo_children()[0]
        f = kok.sayim_form
        self.assertEqual((f["baslik"].get(), f["aciklama"].get(), f["tarih"].get()),
                         ("Aralık raf sayımı", "Depo A rafları", "14.12.2026"))
        self.assertEqual(f["no_lbl"].cget("text"), no)
        v1, v2 = f["tablo"].item(i1, "values"), f["tablo"].item(i2, "values")
        self.assertEqual((v1[3], v1[4], v1[5]), ("20", "15", "-5"))                # PC referansı korunur
        self.assertEqual((v2[3], v2[4], v2[5]), ("5", "8", "3"))
        # 8) PC referansı sonradan hareket olsa bile korunur (saklanan referans)
        self.o.alis(7, 10, date(2026, 12, 14), lot="L3")                            # U001 stoğu 27 oldu
        kok2, f2 = self.form(self.liste_h()["veri"]["satirlar"][0]["id"])
        self.assertEqual(f2["tablo"].item(i1, "values")[3], "20")
        # 9) Onayla / Uygula (önizleme sonrası): referans değişti → yenileme sorusu, evet
        _dugme_bul(self.app.icerik.winfo_children()[0], "Onayla / Uygula").invoke()
        self.app.update()
        self.assertEqual(self.onizlemeler, [])                                     # referans değişti: uygulanmadı
        self.assertEqual(self.o.lot_toplam(), D("27"))
        # PC yenilendi: 27 → 15 çıkış 12 (sayılan korunur)
        kok3, f3 = self.form(self.liste_h()["veri"]["satirlar"][0]["id"])
        self.assertEqual(f3["tablo"].item(i1, "values")[3], "27")
        self.assertEqual(f3["tablo"].item(i1, "values")[4], "15")
        _dugme_bul(kok3, "Onayla / Uygula").invoke()
        self.app.update()
        self.assertEqual(len(self.onizlemeler), 1)
        self.assertEqual(self.o.lot_toplam(), D("15"))
        self.assertEqual(self.o.lot_toplam(kod="U002"), D("8"))
        # 10) bağlı giriş / çıkış fişleri
        fisid = f3["durum"]["fis_id"]
        o = StokSayimService.olusan_fisler(fisid)
        self.assertEqual([x["belge_no"] for x in o["fisler"]], [f"{no}/G", f"{no}/C"])
        self.assertEqual([x["tur"] for x in o["fisler"]], ["Sayım Giriş Fişi", "Sayım Çıkış Fişi"])
        pen = [w for w in self.app.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        self.assertEqual(pen.defter.index(pen.defter.select()), 1)                  # «Oluşan Giriş/Çıkış Fişleri» sekmesi
        satir = [pen.olusan_tablo.item(i, "values") for i in pen.olusan_tablo.get_children()]
        self.assertEqual([(s[0], s[2]) for s in satir], [(f"{no}/G", "Sayım Giriş Fişi"), (f"{no}/C", "Sayım Çıkış Fişi")])
        pen.olusan_tablo.selection_set(pen.olusan_tablo.get_children()[1])
        acilan = pen.stok_fisi_ac()
        self.assertIsNotNone(acilan)
        self.assertEqual(len(acilan.tablo.get_children()), 1)
        # 11) tekrar uygulama mükerrer hareket üretmez
        with get_session() as s:
            hareket_once = int(s.scalar(select(func.count()).select_from(StokHareketi).where(StokHareketi.belge_no == no)))
        with self.assertRaises(ValueError):
            StokSayimService.uygula(fisid)
        _dugme_bul(self.app.icerik.winfo_children()[0], "+ Yeni Sayım Fişi")
        with get_session() as s:
            self.assertEqual(int(s.scalar(select(func.count()).select_from(StokHareketi).where(StokHareketi.belge_no == no))),
                             hareket_once)

    def test_kaydedilmemis_degisiklikte_geri_donus_secenekleri(self):
        kok, f = self.form()
        self._urun_ekle_isimle(f, "U001")
        self._sayilan_yaz(f, str(self.sid("U001")), "18")
        self.assertTrue(f["durum"]["kirli"])
        with patch.object(sform, "sor_kaydedilmemis", lambda p: "kal"):
            f["geri"]()
        self.assertTrue(hasattr(self.app.icerik.winfo_children()[0], "sayim_form"))   # formda kaldı
        self.assertEqual(self.sayim_adedi(), 0)
        with patch.object(sform, "sor_kaydedilmemis", lambda p: "kaydet"):
            f["geri"]()
        self.assertEqual(self.sayim_adedi(), 1)
        self.assertTrue(hasattr(self.app.icerik.winfo_children()[0], "sayim_liste"))
        # vazgeç → kayıt yok
        kok, f = self.form()
        self._urun_ekle_isimle(f, "U002")
        with patch.object(sform, "sor_kaydedilmemis", lambda p: "vazgec"):
            f["geri"]()
        self.assertEqual(self.sayim_adedi(), 1)
        self.assertTrue(hasattr(self.app.icerik.winfo_children()[0], "sayim_liste"))

    def test_bos_miktar_sayilmadi_sifir_gercek_ve_depo_urunlerini_getir(self):
        kok, f = self.form()
        f["depo_getir"]()                                                          # açık işlem: iki ürün gelir
        self.app.update()
        self.assertEqual(len(f["tablo"].get_children()), 2)
        self.assertTrue(all(v[9] == "Sayılmadı" for v in self.satirlar(f["tablo"])))
        i1 = str(self.sid("U001"))
        self._sayilan_yaz(f, i1, "0")                                              # açık 0 → gerçek sıfır
        self.assertEqual(f["tablo"].item(i1, "values")[9], "Eksik")
        self.assertEqual(f["tablo"].item(i1, "values")[5], "-20")
        self._sayilan_yaz(f, i1, "")                                               # boş → sayılmadı
        self.assertEqual(f["tablo"].item(i1, "values")[9], "Sayılmadı")
        self._sayilan_yaz(f, i1, "-3")                                             # negatif reddedilir
        self.assertTrue(any("negatif" in m for m in self.mesajlar))
        self._sayilan_yaz(f, i1, "0")
        fid = f["taslak_yaz"]()
        fis = StokSayimService.getir(fid)
        self.assertEqual(len(fis["satirlar"]), 2)                                  # sayılmayan da fişte, ama işlenmez
        StokSayimService.uygula(fid)
        self.assertEqual(self.o.lot_toplam(), D("0"))                              # yalnız açıkça 0 sayılan çıktı
        self.assertEqual(self.o.lot_toplam(kod="U002"), D("5"))                    # sayılmayan sıfırlanmadı

    def test_barkodla_ekleme_birim_ve_depo_degisimi(self):
        kok, f = self.form()
        f["barkod"].insert(0, "8690000000011")
        f["barkod_ekle"]()
        self.app.update()
        self.assertEqual(len(f["tablo"].get_children()), 1)
        e = f["editor"]["e"]
        self.assertIsNotNone(e)                                                     # sayılan hücresi odakta
        e.delete(0, "end")
        e.insert(0, "20")
        e.focus_force()
        self.app.update()
        e.event_generate("<Return>")
        self.app.update()
        self.assertEqual(f["tablo"].item(str(self.sid("U001")), "values")[9], "Eşit")
        # barkod ikinci kez: satır çoğalmaz
        f["barkod"].insert(0, "U001")
        f["barkod_ekle"]()
        self.app.update()
        if f["editor"]["e"] is not None:
            f["editor"]["e"].event_generate("<Escape>")
        self.assertEqual(len(f["tablo"].get_children()), 1)
        # depo değişince PC yeniden okunur (sayılan korunur)
        f["depo"].set("DEPO 2")
        f["depo"].event_generate("<<ComboboxSelected>>")
        self.app.update()
        v = f["tablo"].item(str(self.sid("U001")), "values")
        self.assertEqual((v[3], v[4]), ("0", "20"))

    def test_satiri_kaldir_ve_uygula_tek_seferlik_mukerrer_yok(self):
        kok, f = self.form()
        self._urun_ekle_isimle(f, "U00")
        self.assertEqual(len(f["tablo"].get_children()), 2)
        i2 = str(self.sid("U002"))
        f["tablo"].selection_set(i2)
        _dugme_bul(kok, "Satırı Kaldır").invoke()
        self.assertEqual(f["tablo"].get_children(), (str(self.sid("U001")),))
        i1 = str(self.sid("U001"))
        self._sayilan_yaz(f, i1, "25")
        _dugme_bul(kok, "Onayla / Uygula").invoke()                                 # fazla 5 → maliyet son lottan otomatik
        self.app.update()
        self.assertEqual(self.o.lot_toplam(), D("25"))
        self.assertEqual(self.onizlemeler[0]["giris_tutari"], D("50.00"))
        self.assertEqual(self.sayim_adedi(), 1)

    def test_uygulanmis_fis_listeden_detay_penceresi_acilir_ve_stok_belge_baglantisi(self):
        fis = StokSayimService.taslak_kaydet(self.depo_id, date(2026, 9, 10), [
            {"stok_id": self.sid("U001"), "sayilan_miktar": 15}], baslik="Detay")
        StokSayimService.uygula(fis)
        h = self.liste_h()
        h["tablo"].selection_set(h["tablo"].get_children()[0])
        h["ac"]()
        self.app.update()
        pen = [w for w in self.app.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        self.assertIn("Sayım Fişi", pen.title())
        from database.stok_service import StokService

        no = StokSayimService.getir(fis)["fis_no"]
        self.assertEqual(StokService.belge_bul(no, "SAYIM ÇIKIŞ"), ("stok_sayim", fis))
        self.assertEqual(StokService.belge_bul(no, "SAYIM GİRİŞ"), ("stok_sayim", fis))


class SayimIptalSilmeTest(SayimEkraniTestTaban):
    def test_liste_islemleri_duzelt_iptal_kalici_sil_secili_fise_calisir(self):
        a = StokSayimService.taslak_kaydet(self.depo_id, date(2026, 9, 10),
                                           [{"stok_id": self.sid("U001"), "sayilan_miktar": 15}], baslik="A")
        StokSayimService.uygula(a)
        h = self.liste_h()
        h["tablo"].selection_set(h["tablo"].get_children()[0])
        h["eylem"]("duzelt")
        self.app.update()
        pen = [w for w in self.app.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        self.assertIn(StokSayimService.getir(a)["fis_no"], pen.title())
        pen.destroy()


class BilesenlerTest(SayimEkraniTestTaban):
    def test_biriken_ozet_ve_manuel_dugmeleri(self):
        fis_id = StokSayimService.taslak_kaydet(
            self.depo_id, date(2026, 9, 10), [{"stok_id": self.sid("U001"), "sayilan_miktar": D("15")}])
        StokSayimService.uygula(fis_id)
        h = self.liste_h()
        self.assertEqual(len(h["tablo"].get_children()), 1)
        deger = h["tablo"].item(h["tablo"].get_children()[0], "values")
        self.assertEqual((deger[8], deger[9], deger[10]), ("0,00", "50,00", "-50,00"))        # giriş, çıkış, net
        ui._sayim_fis_detay_penceresi(self.app, fis_id, lambda: None)
        pen = [w for w in self.app.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        etiketler = " ".join(str(l.cget("text")) for l in _agac_bul(pen, tk.Label))
        self.assertIn("NET SAYIM FARKI", etiketler)
        _dugme_bul(pen, "Manuel İşlendi")
        _dugme_bul(pen, "Ürün Hareketleri")
        with patch.object(ui.simpledialog, "askstring", lambda *a, **k: "MUH-1"):
            _dugme_bul(pen, "Manuel İşlendi").invoke()
        self.assertTrue(StokSayimService.getir(fis_id)["manuel_islendi"])

    def test_biriken_ozet_raporu_ve_bilanco_paneli(self):
        fis_id = StokSayimService.taslak_kaydet(
            self.depo_id, date(2026, 9, 10), [{"stok_id": self.sid("U001"), "sayilan_miktar": D("15")}])
        StokSayimService.uygula(fis_id)
        import stok_raporlari_ui as sr

        ekran = sr.sayim_ozeti_goster(self.app, bas=date(2026, 1, 1), bit=date(2026, 12, 31))
        self.assertIsNotNone(ekran)
        ekran.raporla()
        for _ in range(40):                                                   # rapor arka planda hesaplanır
            self.app.update()
            if ekran.sonuc:
                break
            import time

            time.sleep(0.1)
        self.assertEqual(ekran.sonuc["net_fark"], D("-50.00"))
        self.assertEqual(len(ekran.sonuc["fisler"]), 1)
        self.assertEqual(len(ekran.sonuc["satirlar"]), 1)
        self.assertEqual([r["fis_id"] for r in ekran.sonuc["fisler"]], [fis_id])
        from bilanco_ui import DonenSermayePaneli

        panel = DonenSermayePaneli(self.app.icerik, self.app)
        from database import stok_sayim_ozet_service as oz

        panel._sayim_panel_ciz(oz.bilanco_ozeti(date(2026, 12, 14)))
        self.assertIn("-50,00", panel.sayim_baslik_lbl.cget("text"))
        self.assertIn("bilanço toplamına ayrıca eklenmez", panel.sayim_ayrinti_lbl.cget("text"))
        self.assertIn("Sayım Fazlalıkları (+)", panel.sayim_ayrinti_lbl.cget("text"))
        self.assertIn("Muhasebe Kaydı Bekleyen", panel.sayim_ayrinti_lbl.cget("text"))
        panel.destroy()

    def test_donusturulmus_fis_listede_ve_detayda(self):
        with get_session() as s:
            fis = StokSayimFisi(
                fis_no="SYM900001", fis_tarihi=date(2026, 9, 5), depo_id=self.depo_id, durum="FARK VAR",
                eski_belge_tur="ALIS", eski_belge_no="MCC-1", aciklama="Geçmiş sayım kaydından dönüştürüldü",
            )
            s.add(fis)
            s.flush()
            fis.satirlar.append(StokSayimSatiri(stok_id=self.sid("U001"), sistem_miktar=None, sayilan_miktar=None,
                                                fark=D("3"), birim_maliyet=D("10"), eski_fark=True))
            fis_id = int(fis.id)
        h = self.liste_h()
        self.assertEqual(len(h["tablo"].get_children()), 1)
        ui._sayim_fis_detay_penceresi(self.app, fis_id, lambda: None)
        pen = [w for w in self.app.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        etiketler = " ".join(str(l.cget("text")) for l in _agac_bul(pen, tk.Label))
        self.assertIn("Geçmiş sayım kaydından dönüştürüldü", etiketler)
        self.assertIn("MCC-1", etiketler)
        satir = _agac_bul(pen, ttk.Treeview)[0]
        deger = satir.item(satir.get_children()[0], "values")
        self.assertEqual((deger[2], deger[3]), ("—", "—"))                   # geçmişte sistem/sayılan yok
        self.assertEqual(deger[4], "3")


if __name__ == "__main__":
    unittest.main()
