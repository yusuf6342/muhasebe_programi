"""Servis takibi masaüstü ekranları: kabulden teslime akış (izole veritabanı)."""
from __future__ import annotations

import sys
import tempfile
import tkinter as tk
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_servis_takip as T  # noqa: E402

srv = T.srv


class ServisUiTest(unittest.TestCase):
    setUp_ = T.ServisTakipTest.setUp

    def setUp(self):
        self.setUp_()
        import servis_takip_ui as ui
        self.ui = ui
        self.root = tk.Tk()
        self.root.geometry("1300x700")
        self.addCleanup(self.root.destroy)
        self.uyari = []
        for ad in ("showwarning", "showerror", "showinfo"):
            p = patch.object(ui.messagebox, ad, side_effect=lambda *a, **k: self.uyari.append(a[1]))
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(ui.messagebox, "askyesno", return_value=False)
        p.start()
        self.addCleanup(p.stop)
        self.deger = {}
        p = patch.object(tk.Misc, "wait_window", lambda w, *a: self.doldur(w))
        p.start()
        self.addCleanup(p.stop)

    def doldur(self, w):
        w.update_idletasks()
        self.assertLess(w.winfo_reqheight(), 700, w.title())
        for a, d in self.deger.items():
            w.al.yaz(a, d)
        w.kaydet()
        if w.winfo_exists():
            w.destroy()

    def yap(self, fn, *a, **d):
        self.deger = d
        fn(*a)
        self.root.update()
        self.assertEqual(self.uyari, [])

    def test_akis(self):
        ui = self.ui
        from database.hatirlatma_notu_service import HatirlatmaNotuService as H
        self.root._icerigi_temizle = lambda: None
        self.root.icerik = tk.Frame(self.root)
        self.root.icerik.pack(fill="both", expand=True)
        liste = ui.servis_takip_goster(self.root)
        with patch.object(srv, "_personeller", return_value=[]):
            bos = ui.KabulPenceresi(liste)
        bos.personel_ac()
        [w for w in self.root.winfo_children() if type(w).__name__ == "PersonelKartDialog"][0].destroy()
        bos.personel_yenile()
        bos.al.yaz("teslim_alan_id", self.p1)
        self.assertEqual(bos.al.al("teslim_alan_id"), self.p1)
        bos.destroy()
        k = ui.KabulPenceresi(liste, cari_id=self.o.mus_id)
        k.kabul()
        self.assertIn("teslim alan", self.uyari.pop())
        k.al.yaz("teslim_alan_id", self.p1)
        k.al.yaz("telefon", "05321112233")
        k.satirlar[0].stok(srv.stok_ara()[0])
        k.satirlar[0].al.yaz("aks", "Kutu, Kablo*2")
        k.satir_ekle()
        k.satirlar[1].al.yaz("urun_adi", "Testere")
        k.satirlar[1].al.yaz("miktar", "3")
        k.taslak_kaydet()
        k.destroy()
        liste.gorunum_sec("taslak")
        liste.t.selection_set(liste.t.get_children()[0])
        liste.ac()
        k = [w for w in liste.winfo_children() if isinstance(w, ui.KabulPenceresi)][0]
        with tempfile.TemporaryDirectory() as d:
            yol = Path(d) / "a.png"
            yol.write_bytes(b"bozuk")
            k.satirlar[0].dosyalar.append(str(yol))
            k.kabul()
            self.assertIn("yüklenemedi", self.uyari.pop())
            kart = [w for w in liste.winfo_children() if isinstance(w, ui.ServisKarti)][0]
            yol.write_bytes(T.resim())
            self.assertTrue(ui.ekleri_yukle(kart, kart.k["id"], ui._bekleyen_ekler[(kart.kapsam, kart.k["id"])]))
        kart.yenile()
        kart.et.selection_set(kart.et.get_children()[0])
        kart.ek_ac()
        liste.gorunum_sec("acik")
        liste.sirala("sahip_ad")
        liste.detay_ac()
        liste.temizle()
        self.assertEqual(len(liste.t.get_children()), 2)

        self.yap(kart.plan, plan_tarih="01.01.2030")
        self.yap(kart.takip, sorumlu_id=self.p2, takip_tarihi="02.01.2030")
        with patch.object(H, "firma_kullanicilari", return_value=[{"id": 1, "etiket": "Admin"}]):
            self.yap(ui.esleme_penceresi, liste, k=1, p=self.p2)
            self.yap(kart.hatirlatma, alici_id=1)
        self.yap(kart.islem, "GONDER", personel_id=self.p1, servis_ad="Teknik", kargo=True, kargo_firma="K")
        self.yap(kart.islem, "SERVIS_ALDI", dis_fis_no="F1")
        self.yap(kart.islem, "YONLENDIR", servis_ad="Diğer")
        self.yap(kart.durum_guncelle, islem_durumu="PARCA")
        self.yap(kart.sonuc_gir, sonuc="ONARILDI")
        self.yap(kart.not_ekle, aciklama="not")
        self.yap(kart.iletisim, kisi="X", personel_id=self.p1, sonuc_metin="ok")
        self.yap(kart.ucret, ucret="UCRETLI", tahmini="1.250,50")
        self.yap(kart.teklif, tutar="1500")
        self.yap(kart.karar, False, kisi="X")
        self.yap(kart.karar, True, kisi="X", karar="ONAY", personel_id=self.p1)
        self.yap(kart.dogrudan_odeme, tutar="10")
        kart.whatsapp()
        self.yap(kart.islem, "DONUS", personel_id=self.p1)
        self.yap(kart.islem, "KONTROL", personel_id=self.p1, aciklama="Çalışıyor")
        kart.ot.selection_set(kart.ot.get_children()[0])
        self.yap(kart.duzelt, personel_id=self.p3, gerekce="Düzeltme")
        self.yap(kart.sahip, telefon="05320000000", gerekce="Yeni numara")
        self.yap(kart.islem, "TESLIM", personel_id=self.p3, karsi_kisi=kart.k["sahip_ad"])
        self.yap(kart.yazdir, "teslim")
        self.yap(kart.yazdir, "etiket")
        kart.tekrar()
        kart.st.selection_set(str(kart.k["satirlar"][1]["id"]))
        self.root.update()
        self.yap(kart.islem, "ISTISNA", personel_id=self.p1, aciklama="kayıp")
        self.yap(kart.islem, "BULUNDU", personel_id=self.p1)
        self.yap(kart.islem, "DEGISIM", personel_id=self.p1, referans="D1", yeni_konum="MUSTERI",
                 karsi_kisi=kart.k["sahip_ad"])
        self.assertEqual(kart.k["durum"], "KAPALI")
        self.o.alis(2, 10, date(2026, 2, 1))
        f = self.o.satis(1, 100, date(2026, 2, 2))
        with patch.object(ui, "belge_sec", return_value={"id": f.id}):
            self.yap(kart.belge_bagla, ["satis_fatura"])
        kart.bt.selection_set("0")
        self.yap(kart.belge_kaldir, aciklama="yanlış")
        ui.ozet_penceresi(liste)
        liste.kolon_ayar()
        ui.servis_listesi_penceresi(self.root, cari_id=self.o.mus_id).destroy()
        for tur in srv.BELGELER:
            srv.belge_ara(tur, "a")
        self.assertEqual(self.uyari, [])
