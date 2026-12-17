"""Hızlı Satış tahsilat penceresi — «İade mahsubu / Ürün değişimi» seçeneği (UI mantığı)."""
from __future__ import annotations

import sys
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import hizli_satis_tahsilat_ui as ui  # noqa: E402

D = Decimal


def _iade(no, toplam, kalan, urun="Test Ürün x1"):
    return {
        "iade_no": no,
        "tarih": date(2026, 12, 11),
        "saat": "11:43",
        "urunler": urun,
        "kaynak_fatura": "",
        "toplam": D(str(toplam)),
        "kullanilan": D(str(toplam)) - D(str(kalan)),
        "kalan": D(str(kalan)),
        "musteri": "X",
        "hareket_id": 1,
    }


class TahsilatIadeUiTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as hata:  # pragma: no cover
            self.skipTest(f"Tk yok: {hata}")
        self.root.withdraw()
        self.addCleanup(self._temizle)
        self._mb = patch.multiple(
            ui.messagebox,
            showinfo=lambda *a, **k: None,
            showwarning=lambda *a, **k: None,
            showerror=lambda *a, **k: None,
            askyesno=lambda *a, **k: True,
        )
        self._mb.start()
        self.addCleanup(self._mb.stop)
        self._yetki = patch.object(ui, "yetki_var", return_value=True)
        self._yetki.start()
        self.addCleanup(self._yetki.stop)

    def _temizle(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _dlg(self, toplam, iadeler):
        with patch.object(ui.HizliSatisService, "iade_alacaklari", return_value=iadeler):
            dlg = ui.HizliSatisTahsilatDialog(
                self.root, genel_toplam=D(str(toplam)), musteri_unvan="X", cari_id=5
            )
            self.addCleanup(lambda: dlg.winfo_exists() and dlg.destroy())
            dlg._sekil_sec(ui.IADE)
        return dlg

    def test_secenek_var_ve_liste_yuklenir(self):
        dlg = self._dlg(120, [_iade("IAD-1", 120, 120)])
        self.assertIn(ui.IADE, dlg._sekil_butonlari)
        self.assertEqual(len(dlg.iade_agac.get_children()), 1)

    def test_tam_iade_nakit_hesap_gerekmez(self):
        dlg = self._dlg(120, [_iade("IAD-1", 120, 120)])
        dlg.iade_agac.selection_set("0")
        dlg._iade_secildi()
        self.assertEqual(dlg._mevcut_tutar(), D("120.00"))
        dlg._odeme_ekle()
        self.assertEqual(dlg._kalan(), D("0.00"))
        dlg._tamamla()
        self.assertEqual(
            dlg.result,
            [
                {
                    "odeme_sekli": ui.IADE,
                    "iade_no": "IAD-1",
                    "hesap": None,
                    "tutar": D("120.00"),
                    "aciklama": "İade mahsubu IAD-1",
                }
            ],
        )

    def test_fazla_iade_satis_kadar_kapsar(self):
        dlg = self._dlg(120, [_iade("IAD-1", 300, 300)])
        dlg.iade_agac.selection_set("0")
        dlg._iade_secildi()
        self.assertEqual(dlg._mevcut_tutar(), D("120.00"))
        dlg.tutar_var.set("300,00")
        dlg._odeme_ekle()
        self.assertEqual(dlg.odeme_satirlari[0]["tutar"], D("120.00"))
        self.assertEqual(dlg._kalan(), D("0.00"))

    def test_eksik_iade_kalan_icin_nakit_eklenebilir(self):
        dlg = self._dlg(240, [_iade("IAD-1", 120, 120)])
        dlg.iade_agac.selection_set("0")
        dlg._iade_secildi()
        dlg._odeme_ekle()
        self.assertEqual(dlg._kalan(), D("120.00"))
        dlg._sekil_sec(ui.NAKİT)
        dlg.hesap_var.set("ANA KASA")
        dlg.tutar_var.set("120,00")
        dlg._odeme_ekle()
        self.assertEqual(dlg._kalan(), D("0.00"))
        dlg._tamamla()
        sekiller = [s["odeme_sekli"] for s in dlg.result]
        self.assertEqual(sekiller, [ui.IADE, ui.NAKİT])

    def test_ayni_iade_ikinci_kez_listelenmez(self):
        dlg = self._dlg(240, [_iade("IAD-1", 120, 120)])
        dlg.iade_agac.selection_set("0")
        dlg._iade_secildi()
        dlg._odeme_ekle()
        dlg._sekil_sec(ui.IADE)
        self.assertEqual(len(dlg.iade_agac.get_children()), 0)

    def test_secim_olmadan_onay_iade_kaydi_olusturmaz(self):
        dlg = self._dlg(120, [_iade("IAD-1", 120, 120)])
        dlg._tamamla()
        self.assertIsNone(dlg.result)

    def test_iade_alani_olmayan_musteride_bos_liste(self):
        dlg = self._dlg(120, [])
        self.assertEqual(len(dlg.iade_agac.get_children()), 0)
        self.assertIn("yok", dlg.iade_bilgi_lbl.cget("text"))


if __name__ == "__main__":
    unittest.main()
