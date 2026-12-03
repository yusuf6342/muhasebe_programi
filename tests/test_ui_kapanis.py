"""Ortak alt pencere kapanışı / üst ekran geri yükleme."""
from __future__ import annotations

import tkinter as tk
import unittest
from unittest.mock import MagicMock, patch

from ui_kapanis import (
    alt_pencereyi_kapat,
    grab_guvenli_birak,
    ust_pencereyi_geri_yukle,
)


class UstPencereGeriYukleTest(unittest.TestCase):
    def test_iconic_deiconify_lift_focus(self):
        ust = MagicMock()
        ust.winfo_exists.return_value = True
        ust.state.return_value = "iconic"
        ust_pencereyi_geri_yukle(ust)
        ust.deiconify.assert_called()
        ust.lift.assert_called()
        ust.focus_force.assert_called()

    def test_sayfa_goster_istege_bagli(self):
        ust = MagicMock()
        ust.winfo_exists.return_value = True
        ust.state.return_value = "normal"
        ust_pencereyi_geri_yukle(ust, sayfa="satislar")
        ust.sayfa_goster.assert_called_with("satislar", ust_duzey=True)

    def test_yok_edilmis_ust_sessiz(self):
        ust = MagicMock()
        ust.winfo_exists.return_value = False
        ust_pencereyi_geri_yukle(ust)
        ust.deiconify.assert_not_called()
        ust.lift.assert_not_called()

    def test_none_ust(self):
        ust_pencereyi_geri_yukle(None)  # exception yok


class AltPencereKapatTest(unittest.TestCase):
    def test_onay_vazgecildi_destroy_yok(self):
        root = tk.Tk()
        root.withdraw()
        try:
            win = tk.Toplevel(root)
            sonuc = alt_pencereyi_kapat(win, onay_fn=lambda: False)
            self.assertEqual(sonuc, "vazgecildi")
            self.assertTrue(win.winfo_exists())
            win.destroy()
        finally:
            root.destroy()

    def test_kapandi_ust_geri_yuklenir(self):
        root = tk.Tk()
        root.withdraw()
        try:
            win = tk.Toplevel(root)
            with patch("ui_kapanis.ust_pencereyi_geri_yukle") as geri:
                sonuc = alt_pencereyi_kapat(win, donus=True)
            self.assertEqual(sonuc, "kapandi")
            self.assertFalse(win.winfo_exists())
            geri.assert_called()
            self.assertIs(geri.call_args.args[0], root)
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass

    def test_tekrar_kapanis_engeli(self):
        root = tk.Tk()
        root.withdraw()
        try:
            win = tk.Toplevel(root)
            win._kapanis_isleniyor = True
            self.assertEqual(alt_pencereyi_kapat(win), "tekrar")
            self.assertTrue(win.winfo_exists())
            win.destroy()
        finally:
            root.destroy()

    def test_grab_guvenli_birak(self):
        root = tk.Tk()
        root.withdraw()
        try:
            win = tk.Toplevel(root)
            try:
                win.grab_set()
            except tk.TclError:
                pass
            grab_guvenli_birak(win)
            win.destroy()
        finally:
            root.destroy()


class HizliSatisKapatKaynakTest(unittest.TestCase):
    def test_kapat_ui_kapanis_kullanir(self):
        import inspect

        from hizli_satis_ui import HizliSatisPencere

        src = inspect.getsource(HizliSatisPencere._kapat)
        self.assertIn("alt_pencereyi_kapat", src)
        self.assertIn("_kapatmadan_once_onay", src)


class MenuAramaStokFiyatTest(unittest.TestCase):
    def test_stok_fiyat_bilgi_menu_kaydi(self):
        from menu_arama_ui import EK_MENU_KAYITLARI

        ids = {k[0] for k in EK_MENU_KAYITLARI}
        self.assertIn("stok.fiyat_bilgi_guncelleme", ids)


if __name__ == "__main__":
    unittest.main()
