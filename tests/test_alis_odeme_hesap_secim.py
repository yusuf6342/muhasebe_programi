"""Alış Ödeme Ekle — hesap Combobox FinansService.odeme_hesaplari ile doldurulur."""

from __future__ import annotations

import tkinter as tk
import unittest
from decimal import Decimal
from unittest.mock import patch

from database.database import get_session
from database.finans_service import FinansService
from database.models.finans import FinansHesabi
from tests.stok_test_ortami import StokOrtami


class AlisOdemeHesapSecimTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.o = StokOrtami("alis_odeme_hesap_secim")
        FinansService.hesap_kaydet(
            {"hesap_adi": "TEST KASA ALIS ODEME", "hesap_turu": "KASA", "aktif": True}
        )
        with get_session() as s:
            s.add_all(
                [
                    FinansHesabi(
                        hesap_adi="Test Bank ALIS — MEVDUAT",
                        hesap_turu="BANKA",
                        alt_hesap_turu="MEVDUAT",
                        para_birimi="TL",
                        aktif=True,
                    ),
                    FinansHesabi(
                        hesap_adi="Test Bank ALIS — KMH",
                        hesap_turu="BANKA",
                        alt_hesap_turu="KMH",
                        para_birimi="TL",
                        aktif=True,
                    ),
                    FinansHesabi(
                        hesap_adi="Test Bank ALIS — POS",
                        hesap_turu="BANKA",
                        alt_hesap_turu="POS",
                        para_birimi="TL",
                        aktif=True,
                    ),
                    FinansHesabi(
                        hesap_adi="Test Bank ALIS — Kredi Kartı",
                        hesap_turu="BANKA",
                        alt_hesap_turu="KREDI_KARTI",
                        para_birimi="TL",
                        aktif=True,
                    ),
                ]
            )

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def test_havale_combobox_mevduat_kmh_doldurur(self):
        from alis_ui import AlisSiparisOdemeDialog

        hesaplar = list(FinansService.odeme_hesaplari("GÖNDERİLEN HAVALE"))
        self.assertGreater(len(hesaplar), 0, "Test ortamında havale hesabı olmalı")
        dlg = AlisSiparisOdemeDialog(self.root, max_tutar=Decimal("100.00"))
        try:
            dlg.girdiler["odeme_sekli"].set("GÖNDERİLEN HAVALE")
            dlg._sekil_degisti()
            values = list(dlg.girdiler["hesap"].cget("values") or ())
            self.assertTrue(values, "Havale için hesap listesi boş olmamalı (kök neden: Entry idi)")
            beklenen = {(h.hesap_adi or "").strip() for h in hesaplar if getattr(h, "aktif", True)}
            self.assertTrue(set(values) & beklenen)
            self.assertEqual(dlg._hesap_etiket.cget("text"), "Banka Hesabı")
            # POS havale listesinde olmamalı
            self.assertNotIn("Test Bank ALIS — POS", values)
        finally:
            dlg.destroy()

    def test_nakit_kasa_kart_filtre(self):
        from alis_ui import AlisSiparisOdemeDialog

        dlg = AlisSiparisOdemeDialog(self.root)
        try:
            dlg.girdiler["odeme_sekli"].set("KASA ÖDEME")
            dlg._sekil_degisti()
            for h_ad in dlg.girdiler["hesap"].cget("values") or ():
                hid = dlg._hesap_id_map.get(h_ad)
                self.assertIsNotNone(hid)
                h = FinansService.hesap_getir(hid)
                self.assertEqual((h.hesap_turu or "").upper(), "KASA")
            dlg.girdiler["odeme_sekli"].set("KREDİ KARTIYLA ÖDEME")
            dlg._sekil_degisti()
            for h_ad in dlg.girdiler["hesap"].cget("values") or ():
                hid = dlg._hesap_id_map.get(h_ad)
                h = FinansService.hesap_getir(hid)
                self.assertEqual((getattr(h, "alt_hesap_turu", None) or "").upper(), "KREDI_KARTI")
        finally:
            dlg.destroy()

    def test_serbest_metin_reddedilir(self):
        from alis_ui import AlisSiparisOdemeDialog

        dlg = AlisSiparisOdemeDialog(self.root, max_tutar=Decimal("50"))
        try:
            dlg.girdiler["odeme_sekli"].set("GÖNDERİLEN HAVALE")
            dlg._sekil_degisti()
            dlg.girdiler["tutar"].delete(0, "end")
            dlg.girdiler["tutar"].insert(0, "10,00")
            dlg.girdiler["hesap"].set("OLMAYAN HESAP XYZ")
            with patch("alis_ui.messagebox.showerror") as err:
                dlg.tamam()
                self.assertTrue(err.called)
            self.assertIsNone(dlg.result)
        finally:
            if dlg.winfo_exists():
                dlg.destroy()


if __name__ == "__main__":
    unittest.main()
