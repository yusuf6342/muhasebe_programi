"""ARNE hatası: tablo boşken kurulan ızgara katmanı, sonradan eklenen az sayıdaki satırı beyaz boyamamalı."""

from __future__ import annotations

import tkinter as tk
import unittest
from tkinter import ttk

from treeview_excel_cizgi import tabloya_izgara_bagla


class IzgaraBosSatirTest(unittest.TestCase):
    def setUp(self):
        try:
            self.kok = tk.Tk()
        except tk.TclError as e:  # pragma: no cover
            self.skipTest(f"Tk yok: {e}")
        self.kok.geometry("900x500+10+10")
        cerceve = ttk.Frame(self.kok)
        cerceve.pack(fill="both", expand=True)
        self.tablo = ttk.Treeview(cerceve, columns=("kod", "ad", "bakiye"), show=(), selectmode="extended")
        for k in ("kod", "ad", "bakiye"):
            self.tablo.column(k, width=150)
        self.tablo.pack(fill="both", expand=True)
        self.ov = tabloya_izgara_bagla(self.kok, self.tablo, style_name="Treeview", baslik_var=False)
        self.bekle()

    def tearDown(self):
        try:
            self.kok.destroy()
        except Exception:  # noqa: BLE001
            pass

    def bekle(self, ms=250):
        self.kok.update()
        self.kok.after(ms)
        self.kok.update()

    def _bos_katman_satiri_kapliyor(self) -> bool:
        cv = self.ov._bos_canvas
        if cv is None or not cv.winfo_ismapped():
            return False
        satir_alt = max(self.tablo.bbox(i)[1] + self.tablo.bbox(i)[3] for i in self.tablo.get_children())
        return cv.winfo_y() < satir_alt - 1

    def test_bos_tabloya_tek_satir_eklenince_satir_gorunur(self):
        self.assertIsNotNone(self.ov)
        self.assertEqual(self.tablo.get_children(), ())
        self.assertIsNotNone(self.ov._bos_canvas)                      # boşken katman tüm tabloyu kaplar
        self.tablo.insert("", "end", iid="119", values=("M000753", "ARNE ORMAN ÜRÜNLERİ", "6.911,18"))
        self.bekle()                                                     # pencere boyutu DEĞİŞMEDİ
        self.assertTrue(self.tablo.bbox("119", "ad"))
        self.assertFalse(self._bos_katman_satiri_kapliyor())

    def test_silip_yeniden_ekleme_ve_cok_satir(self):
        for i in range(3):
            self.tablo.insert("", "end", iid=str(i), values=(f"K{i}", "x", "1"))
        self.bekle()
        self.assertFalse(self._bos_katman_satiri_kapliyor())
        self.tablo.delete(*self.tablo.get_children())                   # liste temizlendi
        self.bekle()
        self.tablo.insert("", "end", iid="7", values=("A", "B", "C"))   # yalnız 1 sonuç
        self.bekle()
        self.assertFalse(self._bos_katman_satiri_kapliyor())
        self.assertEqual(self.tablo.item("7", "values"), ("A", "B", "C"))

    def test_ikinci_baglanti_sarmalayiciyi_katlamaz(self):
        tabloya_izgara_bagla(self.kok, self.tablo, style_name="Treeview", baslik_var=False)
        self.tablo.insert("", "end", iid="1", values=("a", "b", "c"))
        self.bekle()
        self.assertEqual(len(self.tablo.get_children()), 1)
        self.assertFalse(self._bos_katman_satiri_kapliyor())


if __name__ == "__main__":
    unittest.main()
