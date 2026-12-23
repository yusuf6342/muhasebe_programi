"""Tahsilat / ödeme makbuzu ekranı: boş açılış, cari arama, bakiye, numara, kapatma uyarısı, kart satırları.

Yalnız geçici test veritabanı kullanır (TahsilatMakbuzuTest kurulumu).
"""

from __future__ import annotations

import sys
import tkinter as tk
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from database.database import get_session
from database.finans_service import FinansService
from database.models.cari import CariIslem
from database.models.finans import FinansHareketi, KasaMakbuzu, KrediKartiOdeme, PosValorKaydi
from tests import test_tahsilat_makbuzu as _servis_testi

import kasa_makbuz_ui
from kasa_makbuz_ui import SIRKET_KARTI_SEKLI, KasaMakbuzDialog


class TahsilatMakbuzuEkranTest(unittest.TestCase):
    def setUp(self):
        _servis_testi.TahsilatMakbuzuTest.setUp(self)
        try:
            self.root = tk.Tk()
        except tk.TclError as hata:
            _servis_testi.TahsilatMakbuzuTest.tearDown(self)
            self.skipTest(f"Tk yok: {hata}")
        self.root.withdraw()
        self.mesajlar = []
        self._yamalar = [
            patch.object(kasa_makbuz_ui.messagebox, ad, side_effect=lambda *a, _ad=ad, **k: self.mesajlar.append((_ad, a)))
            for ad in ("showerror", "showinfo", "showwarning")
        ] + [
            # Kirli form kapatılırsa gerçek modal pencere testi kilitlemesin: varsayılan "kaydetmeden kapat"
            patch.object(kasa_makbuz_ui.messagebox, "askyesnocancel", return_value=False),
        ]
        for y in self._yamalar:
            y.start()

    def tearDown(self):
        for y in self._yamalar:
            y.stop()
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        _servis_testi.TahsilatMakbuzuTest.tearDown(self)

    # —— yardımcılar ——
    def _dialog(self, tur="TAHSILAT", **ek):
        d = KasaMakbuzDialog(self.root, tur, **ek)
        try:
            d.deiconify()
            d.lift()
        except tk.TclError:
            pass
        self.root.update_idletasks()
        d.update_idletasks()
        return d

    def _cari_sec(self, d, aranan):
        d.cari_var.set(aranan)
        self.assertTrue(d._cari_arama.eslesen, f"'{aranan}' için sonuç yok")
        d._cari_arama.sec(0)

    def _satir(self, d, tutar, sekil=None, hesap=None):
        if sekil:
            d.sekil_var.set(sekil)
            d._sekil_degisti()
        if hesap:
            d.hesap_var.set(hesap)
        d.tutar_var.set(tutar)
        self.assertTrue(d.satir_ekle(), self.mesajlar)

    def _makbuz_sayisi(self):
        with get_session() as s:
            return s.scalar(select(func.count(KasaMakbuzu.id)))

    # —— testler ——
    def test_yeni_makbuz_govde_ve_alt_kontroller_tam_olusur(self):
        """Açılış yarıda kesilmesin: cari, satır, toplam ve Kaydet görünür olsun."""
        d = self._dialog()
        self.assertTrue(d.winfo_exists())
        self.assertTrue(hasattr(d, "cari_entry"))
        self.assertTrue(d.cari_entry.winfo_ismapped())
        self.assertTrue(hasattr(d, "sekil_cb"))
        self.assertTrue(d.sekil_cb.winfo_ismapped())
        self.assertTrue(hasattr(d, "hesap_cb"))
        self.assertTrue(d.tablo.winfo_exists())
        self.assertTrue(d.btn_kaydet.winfo_ismapped())
        self.assertTrue(d.kaydet_dugmesi_gorunur_mu())
        self.assertRegex(d.saat_var.get(), r"^\d{2}:\d{2}:\d{2}$")
        self.assertEqual(self._makbuz_sayisi(), 0)
        self.assertTrue(d.kapat())
        self.assertEqual(self._makbuz_sayisi(), 0)

    def _hareket_sayilari(self):
        with get_session() as s:
            return tuple(
                s.scalar(select(func.count(m.id))) for m in (KasaMakbuzu, CariIslem, FinansHareketi, PosValorKaydi)
            )

    def test_nakit_havale_pos_kaydet_yeniden_ac_saat_korunur(self):
        """Kasalar ekranı gibi kasa hesabıyla açılış; üç satır, toplam, kayıt ve eski saatin korunması."""
        d = self._dialog(finans_hesap_id=self.kasa_id)
        self._cari_sec(d, "çelik")
        self._satir(d, "100", "NAKİT / KASA", "TEST KASA")
        self._satir(d, "200,50", "GELEN HAVALE", self.mevduat_adi)
        self._satir(d, "300", "KREDİ KARTIYLA TAHSİLAT")
        self.assertEqual(sum(Decimal(str(s["tutar"])) for s in d.satirlar), Decimal("600.50"))
        d.saat_var.set("03:04:05")
        self.assertTrue(d.kaydet(), self.mesajlar)
        makbuz_id = d.result.id
        d.kapat()
        once = self._hareket_sayilari()

        g = self._dialog(makbuz_id=makbuz_id)
        self.assertEqual(g.mod, "goruntule")
        self.assertEqual(g.secili_cari_id(), self.musteri_id)
        self.assertEqual(g.saat_var.get(), "03:04:05")
        self.assertEqual(
            sorted(Decimal(str(s["tutar"])) for s in g.satirlar),
            [Decimal("100"), Decimal("200.50"), Decimal("300")],
        )
        self.assertEqual(Decimal(str(g.makbuz.tutar)), Decimal("600.50"))
        self.assertTrue(g.cari_entry.winfo_ismapped())
        self.assertTrue(g.tablo.winfo_ismapped())
        g.kapat()
        self.assertEqual(self._hareket_sayilari(), once)

    def test_saati_bilinmeyen_eski_makbuza_bugunun_saati_yazilmaz(self):
        d = self._dialog()
        self._cari_sec(d, "çelik")
        self._satir(d, "100")
        self.assertTrue(d.kaydet(), self.mesajlar)
        makbuz_id = d.result.id
        d.kapat()
        with get_session() as s:
            s.get(KasaMakbuzu, makbuz_id).islem_saati = None
            s.commit()
        with patch("database.tahsilat_saati.belge_saatleri", return_value={}):
            g = self._dialog(makbuz_id=makbuz_id)
            self.assertEqual(g.saat_var.get(), "")
            g.kapat()
        with get_session() as s:
            self.assertIsNone(s.get(KasaMakbuzu, makbuz_id).islem_saati)

    def test_dolu_form_kaydetmeden_kapaninca_hareket_olusmaz(self):
        once = self._hareket_sayilari()
        d = self._dialog()
        self._cari_sec(d, "çelik")
        self._satir(d, "100")
        self._satir(d, "300", "KREDİ KARTIYLA TAHSİLAT")
        self.assertTrue(d.kapat())
        self.assertEqual(self._hareket_sayilari(), once)

    def test_yeni_makbuz_bos_acilir_ve_kaydetmeden_kapatinca_numara_tuketmez(self):
        d = self._dialog()
        self.assertEqual(d.mod, "yeni")
        self.assertEqual(d.makbuz_no_var.get(), "MKB-00001")
        self.assertEqual(d.cari_var.get(), "")
        self.assertEqual(d.bakiye_metni(), "Henüz seçilmedi")
        self.assertEqual(d.satirlar, [])
        self.assertIn("YENİ", d.durum_rozet.cget("text"))
        self.assertTrue(d.kapat())
        self.assertEqual(self._makbuz_sayisi(), 0)
        self.assertEqual(FinansService.makbuz_no_oner(), "MKB-00001")

    def test_cari_adin_ortasindan_aranir_ve_klavyeyle_secilir(self):
        d = self._dialog()
        for aranan in ("çelik", "CELIK", "mobil", "LTD", "m001", "ali çel"):
            etiketler = [k[0] for k in d._cari_arama.ara(aranan)]
            self.assertEqual(etiketler, ["M001 - ALİ ÇELİK MOBİLYA LTD"], aranan)
        d.cari_var.set("mobil")
        self.assertTrue(d._cari_arama.acik_mi(), "yazarken liste açılmalı")
        d._cari_arama._enter()
        self.assertFalse(d._cari_arama.acik_mi())
        self.assertEqual(d.secili_cari_id(), self.musteri_id)
        self.assertEqual(d.bakiye_metni(), "ALİ ÇELİK MOBİLYA LTD 1.000,00 (B)")
        d.kapat()

    def test_cari_degisince_bakiye_hemen_guncellenir(self):
        d = self._dialog()
        self._cari_sec(d, "çelik")
        self.assertEqual(d.bakiye_metni(), "ALİ ÇELİK MOBİLYA LTD 1.000,00 (B)")
        self._cari_sec(d, "yıldız")
        self.assertEqual(d.secili_cari_id(), self.tedarikci_id)
        self.assertEqual(d.bakiye_metni(), "YILDIZ AKSESUAR 5.000,00 (A)")
        d.cari_var.set("YILDIZ AKS")  # seçili metin elle bozuldu
        self.assertIsNone(d.secili_cari_id())
        self.assertEqual(d.bakiye_metni(), "Henüz seçilmedi")
        with patch.object(kasa_makbuz_ui.messagebox, "askyesnocancel", return_value=False):
            d.kapat()

    def test_kayit_sonrasi_bakiye_yeniden_hesaplanir_ve_yeni_makbuz_bos_gelir(self):
        kayitlar = []
        d = self._dialog(on_kayit=kayitlar.append)
        self._cari_sec(d, "mobilya")
        self._satir(d, "250,00")  # tek kasa hesabı otomatik seçili
        self.assertTrue(d.kaydet(), self.mesajlar)
        self.assertEqual(d.mod, "goruntule")
        self.assertEqual(d.makbuz_no_var.get(), "MKB-00001")
        self.assertEqual(d.no_buyuk_lbl.cget("text"), "MKB-00001")
        self.assertEqual(d.bakiye_metni(), "ALİ ÇELİK MOBİLYA LTD 750,00 (B)")
        self.assertEqual(str(d.tarih_entry.cget("state")), "disabled")
        self.assertEqual(len(kayitlar), 1)
        self.assertEqual(kayitlar[0].makbuz_no, "MKB-00001")
        self.assertIn("KAYITLI", d.durum_rozet.cget("text"))

        d2 = self._dialog()
        self.assertEqual(d2.cari_var.get(), "")
        self.assertEqual(d2.bakiye_metni(), "Henüz seçilmedi")
        self.assertEqual(d2.satirlar, [])
        self.assertEqual(d2.makbuz_no_var.get(), "MKB-00002")
        d2.kapat()
        d.kapat()

    def test_kapatirken_kaydedilmemis_degisiklik_uyarisi(self):
        d = self._dialog()
        self._cari_sec(d, "çelik")
        self._satir(d, "100")
        with patch.object(kasa_makbuz_ui.messagebox, "askyesnocancel", return_value=None) as sor:
            self.assertFalse(d.kapat())
            sor.assert_called_once()
        self.assertTrue(d.winfo_exists())
        with patch.object(kasa_makbuz_ui.messagebox, "askyesnocancel", return_value=False):
            self.assertTrue(d.kapat())
        self.assertEqual(self._makbuz_sayisi(), 0)
        self.assertEqual(FinansService.makbuz_no_oner(), "MKB-00001")

    def test_yeni_no_elle_girilir_mukerrer_reddedilir(self):
        d = self._dialog()
        self._cari_sec(d, "çelik")
        self._satir(d, "100")
        self.assertTrue(d.kaydet())
        d.kapat()

        d2 = self._dialog()
        self.assertFalse(d2.yeni_no_gir(" mkb-00001 "))
        self.assertTrue(any(m[0] == "showerror" and "zaten var" in m[1][1] for m in self.mesajlar))
        self.assertTrue(d2.yeni_no_gir("ÖZEL-7"))
        self.assertEqual(d2.makbuz_no_var.get(), "ÖZEL-7")
        self._cari_sec(d2, "çelik")
        self._satir(d2, "50")
        self.assertTrue(d2.kaydet(), self.mesajlar)
        self.assertEqual(d2.result.makbuz_no, "ÖZEL-7")
        self.assertEqual(FinansService.makbuz_no_oner(), "MKB-00002")
        self.assertFalse(d2.yeni_no_gir(""), "kayıtlı makbuzda düzenleme dışında numara değişmez")
        d2.kapat()

    def test_bos_no_otomatik_numaraya_doner(self):
        d = self._dialog()
        self.assertTrue(d.yeni_no_gir("ELLE-1"))
        self.assertTrue(d.yeni_no_gir(""))
        self.assertEqual(d.makbuz_no_var.get(), "MKB-00001")
        self.assertFalse(d._makbuz_no_manuel)
        with patch.object(kasa_makbuz_ui.messagebox, "askyesnocancel", return_value=False):
            d.kapat()

    def test_kayitli_makbuz_duzenlenir_mukerrer_hareket_olmaz(self):
        d = self._dialog()
        self._cari_sec(d, "çelik")
        self._satir(d, "200")
        d.kaydet()
        makbuz_id, belge = d.result.id, d.result.belge_no
        d.kapat()

        g = self._dialog(makbuz_id=makbuz_id)
        self.assertEqual(g.mod, "goruntule")
        self.assertEqual(g.makbuz_no_var.get(), "MKB-00001")
        self.assertEqual(g.bakiye_metni(), "ALİ ÇELİK MOBİLYA LTD 800,00 (B)")
        g.duzenlemeye_gec()
        self.assertEqual(g.mod, "duzenle")
        g.tablo.selection_set("0")
        g.satir_duzenle()
        g.tutar_var.set("300")
        self.assertTrue(g.satir_ekle())
        self.assertTrue(g.kaydet(), self.mesajlar)
        self.assertEqual(g.result.belge_no, belge)
        self.assertEqual(g.result.makbuz_no, "MKB-00001")
        self.assertEqual(Decimal(str(g.result.tutar)), Decimal("300"))
        self.assertEqual(g.bakiye_metni(), "ALİ ÇELİK MOBİLYA LTD 700,00 (B)")
        with get_session() as s:
            adet = s.scalar(select(func.count(FinansHareketi.id)).where(FinansHareketi.belge_no == belge))
        self.assertEqual(adet, 1)
        g.kapat()

    def test_kredi_karti_tahsilat_satiri_pos_hesabina(self):
        d = self._dialog()
        self._cari_sec(d, "çelik")
        d.sekil_var.set("KREDİ KARTIYLA TAHSİLAT")
        d._sekil_degisti()
        self.assertEqual(d.hesap_var.get(), "TEST BANK — POS")
        self.assertEqual(d.kart_kutu.winfo_manager(), "grid")
        d.kart_tipi_var.set("Kredi Kartı")
        d.taksit_var.set("3")
        d.tutar_var.set("1000")
        self.assertTrue(d.satir_ekle(), self.mesajlar)
        self.assertEqual(d.satirlar[0]["kart_tipi"], "KREDI_KARTI")
        self.assertEqual(d.satirlar[0]["taksit_sayisi"], 3)
        self.assertTrue(d.kaydet(), self.mesajlar)
        with get_session() as s:
            pv = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == d.result.belge_no))
        self.assertIsNotNone(pv)
        self.assertEqual(pv.taksit_sayisi, 3)
        d.kapat()

    def test_tedarikci_odemesi_sirket_kredi_karti(self):
        d = self._dialog("ODEME")
        self.assertEqual(d.makbuz_no_var.get(), "")
        self._cari_sec(d, "yıldız")
        d.sekil_var.set(SIRKET_KARTI_SEKLI)
        d._sekil_degisti()
        self.assertEqual(d.hesap_etiket_lbl.cget("text"), "Firma Kredi Kartı")
        degerler = list(d.hesap_cb.cget("values"))
        self.assertEqual(len(degerler), 1)
        self.assertIn("ŞİRKET KARTI", degerler[0])
        self.assertIn("TEST BANK", degerler[0])
        # Mevduat/KMH/POS listede yok
        for yasak in ("Mevduat", "KMH", "POS Hesabı", "Krediler"):
            self.assertFalse(any(yasak in e for e in degerler))
        self.assertEqual(d.hesap_var.get(), degerler[0])
        d.cekim_turu_var.set("Taksitli")
        d._cekim_turu_degisti()
        d.taksit_var.set("2")
        d.tutar_var.set("2000")
        self.assertTrue(d.satir_ekle(), self.mesajlar)
        self.assertEqual(d.satirlar[0]["taksit_sayisi"], 2)
        self.assertTrue(d.kaydet(), self.mesajlar)
        self.assertEqual(d.bakiye_metni(), "YILDIZ AKSESUAR 3.000,00 (A)")
        with get_session() as s:
            ko = s.scalar(select(KrediKartiOdeme).where(KrediKartiOdeme.belge_no.like(f"{d.result.belge_no}-%")))
            self.assertIsNotNone(ko)
            self.assertEqual(ko.taksit_sayisi, 2)
            self.assertEqual(ko.cekim_turu, "TAKSITLI")
            ci = s.execute(
                select(CariIslem).where(CariIslem.belge_no == d.result.belge_no)
            ).scalar_one()
            self.assertEqual(ci.borc, Decimal("2000.00"))
            self.assertEqual(ci.alacak, Decimal("0.00"))
        d.kapat()

    def test_iptal_edilen_makbuz_salt_okunur(self):
        d = self._dialog()
        self._cari_sec(d, "çelik")
        self._satir(d, "100")
        d.kaydet()
        with patch.object(kasa_makbuz_ui.messagebox, "askyesno", return_value=True):
            d.iptal_et()
        self.assertEqual(d.makbuz.durum, "IPTAL")
        self.assertIn("İPTAL", d.durum_rozet.cget("text"))
        self.assertFalse(d.btn_duzenle.winfo_manager())
        self.assertEqual(d.bakiye_metni(), "ALİ ÇELİK MOBİLYA LTD 1.000,00 (B)")
        d.kapat()

    def test_kaydet_dugmesi_yeni_modda_gorunur_ve_solda(self):
        """Kaydet alt çubukta pack edilmiş / viewable; dar pencerede de solda kalır."""
        d = self._dialog(cari_id=self.musteri_id)
        self.root.update_idletasks()
        self.assertEqual(d.mod, "yeni")
        self.assertIn("YENİ", d.durum_rozet.cget("text"))
        self.assertTrue(d.btn_kaydet.winfo_ismapped(), "Kaydet pack edilmeli")
        self.assertTrue(d.kaydet_dugmesi_gorunur_mu(), "Kaydet görünür olmalı")
        self.assertEqual(d.btn_kaydet.master, d._dugme_sol, "Kaydet sol sabit alanda")
        # Daralt — sağ şerit kesilse bile Kaydet sol alanda kalsın
        d.geometry("780x560+40+40")
        self.root.update_idletasks()
        d.update_idletasks()
        self.assertTrue(d.btn_kaydet.winfo_ismapped())
        self.assertTrue(d.kaydet_dugmesi_gorunur_mu())
        with patch.object(kasa_makbuz_ui.messagebox, "askyesnocancel", return_value=False):
            d.kapat()

    def test_cari_kartindan_pos_satir_kaydet_yeniden_ac(self):
        """Cari kartından açılış gibi: POS satırı → görünür Kaydet → tek mali hareket → yeniden aç."""
        d = self._dialog(cari_id=self.musteri_id)
        self.assertEqual(d.secili_cari_id(), self.musteri_id)
        self.assertTrue(d.kaydet_dugmesi_gorunur_mu())
        d.sekil_var.set("KREDİ KARTIYLA TAHSİLAT")
        d._sekil_degisti()
        d.kart_tipi_var.set("Kredi Kartı")
        d.taksit_var.set("1")
        d.tutar_var.set("3500")
        self.assertTrue(d.satir_ekle(), self.mesajlar)
        self.assertEqual(len(d.satirlar), 1)
        once = self._makbuz_sayisi()
        # Kullanıcı Kaydet düğmesine basar (programatik invoke)
        d.btn_kaydet.invoke()
        self.root.update_idletasks()
        self.assertEqual(self._makbuz_sayisi(), once + 1)
        self.assertIsNotNone(d.result)
        belge = d.result.belge_no
        makbuz_id = d.result.id
        self.assertEqual(d.mod, "goruntule")
        self.assertIn("KAYITLI", d.durum_rozet.cget("text"))
        self.assertEqual(d.makbuz_no_var.get(), "MKB-00001")
        with get_session() as s:
            hareket = list(
                s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == belge)).all()
            )
        # POS tahsilat (+ komisyon olabilir); belge tek
        self.assertGreaterEqual(len(hareket), 1)
        d.kapat()

        # Listeden / id ile yeniden aç
        g = self._dialog(makbuz_id=makbuz_id)
        self.assertEqual(g.mod, "goruntule")
        self.assertEqual(g.makbuz_no_var.get(), "MKB-00001")
        self.assertEqual(Decimal(str(g.makbuz.tutar)), Decimal("3500"))
        self.assertEqual(self._makbuz_sayisi(), once + 1, "yeniden açma çoğaltmamalı")
        g.kapat()

    def test_kaydet_ekrani_goruntusu(self):
        """Kaydet görünürken PNG kanıt (izole; canlı D2 yok)."""
        from pathlib import Path

        d = self._dialog(cari_id=self.musteri_id)
        d.geometry("1000x700+20+20")
        d.deiconify()
        d.lift()
        self.root.update()
        self.root.update_idletasks()
        self.assertTrue(d.kaydet_dugmesi_gorunur_mu())
        hedef = Path(__file__).resolve().parents[1] / "tests" / "_artifacts"
        hedef.mkdir(parents=True, exist_ok=True)
        png = hedef / "tahsilat_makbuz_kaydet_gorunur.png"
        try:
            from PIL import ImageGrab

            d.update_idletasks()
            x = d.winfo_rootx()
            y = d.winfo_rooty()
            w = d.winfo_width()
            h = d.winfo_height()
            img = ImageGrab.grab(bbox=(x, y, x + w, y + h))
            img.save(png)
            self.assertTrue(png.exists() and png.stat().st_size > 1000, str(png))
        except Exception as hata:
            # Ortam ekran yakalayamazsa düğme geometrisini yaz
            (hedef / "tahsilat_makbuz_kaydet_geometri.txt").write_text(
                f"Kaydet mapped={d.btn_kaydet.winfo_ismapped()} "
                f"viewable={d.kaydet_dugmesi_gorunur_mu()} "
                f"xy=({d.btn_kaydet.winfo_rootx()},{d.btn_kaydet.winfo_rooty()}) "
                f"wh=({d.btn_kaydet.winfo_width()},{d.btn_kaydet.winfo_height()}) "
                f"err={hata}\n",
                encoding="utf-8",
            )
        with patch.object(kasa_makbuz_ui.messagebox, "askyesnocancel", return_value=False):
            d.kapat()


    def test_kayitli_odeme_satirli_acilista_cari_ve_bakiye_yuklenir_tutar_dususu_tek_etki(self):
        """Satırlı kayıt açılınca bakiye özeti hazır olur; 3.000 → 2.500 yalnız 500 etkiler."""
        d = self._dialog("ODEME")
        self._cari_sec(d, "yıldız")
        self._satir(d, "3000")
        self.assertTrue(d.kaydet(), self.mesajlar)
        makbuz_id = int(d.result.id)
        belge = d.result.belge_no
        makbuz_no = d.result.makbuz_no
        cari_id = int(d.secili_cari_id())
        sayi = self._makbuz_sayisi()
        d.kapat()

        g = self._dialog("ODEME", makbuz_id=makbuz_id)
        self.assertEqual(g.mod, "goruntule")
        self.assertEqual(g.makbuz_id, makbuz_id)
        self.assertEqual(g.makbuz.belge_no, belge)
        self.assertEqual(g.makbuz_no_var.get(), makbuz_no or "")
        self.assertEqual(g.secili_cari_id(), cari_id)
        self.assertIsNotNone(g.bakiye_ozeti)
        self.assertNotIn("Henüz seçilmedi", g.bakiye_metni())
        self.assertNotIn("bulunamadı", g.bakiye_metni())
        self.assertIn("YILDIZ AKSESUAR", g.bakiye_metni())
        self.assertTrue(g.btn_duzenle.winfo_ismapped())
        self.assertEqual(len(g.satirlar), 1)
        self.assertEqual(g.satirlar[0]["tutar"], Decimal("3000"))
        self.assertEqual(self._makbuz_sayisi(), sayi)
        once = FinansService.cari_bakiye_ozeti(cari_id)["bakiye"]
        kasa_id = int(g.satirlar[0]["finans_hesap_id"])
        kasa = FinansService.hesap_getir(kasa_id)
        kasa_once = FinansService.hesap_bakiyeleri_toplu([kasa])[0][kasa_id]

        g.kapat()
        self.assertEqual(FinansService.cari_bakiye_ozeti(cari_id)["bakiye"], once)

        g = self._dialog("ODEME", makbuz_id=makbuz_id)
        g.duzenlemeye_gec()
        self.assertEqual(g.mod, "duzenle")
        self.assertEqual(g.makbuz_no_var.get(), makbuz_no or "")
        g.tablo.selection_set("0")
        g.satir_duzenle()
        g.tutar_var.set("2500")
        self.assertTrue(g.satir_ekle(), self.mesajlar)
        self.assertTrue(g.kaydet(), self.mesajlar)
        self.assertEqual(g.result.id, makbuz_id)
        self.assertEqual(g.result.belge_no, belge)
        self.assertEqual(Decimal(str(g.result.tutar)), Decimal("2500"))
        self.assertEqual(self._makbuz_sayisi(), sayi)
        sonra = FinansService.cari_bakiye_ozeti(cari_id)["bakiye"]
        self.assertEqual(once - sonra, Decimal("500.00"))
        kasa = FinansService.hesap_getir(kasa_id)
        kasa_sonra = FinansService.hesap_bakiyeleri_toplu([kasa])[0][kasa_id]
        self.assertEqual(kasa_sonra - kasa_once, Decimal("500.00"))
        with get_session() as s:
            adet = s.scalar(select(func.count(FinansHareketi.id)).where(FinansHareketi.belge_no == belge))
        self.assertEqual(adet, 1)
        g.kapat()


if __name__ == "__main__":
    unittest.main()
