"""Alınan/gönderilen havale cari adı + banka virman hesap türü filtreleri."""

from __future__ import annotations

import sys
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.finans_service import FinansService


class VirmanHesapUygunlukTest(unittest.TestCase):
    def _h(self, tur="BANKA", alt="MEVDUAT"):
        return SimpleNamespace(hesap_turu=tur, alt_hesap_turu=alt, hesap_adi=f"X {alt}")

    def test_izinli_turler(self):
        for alt in ("MEVDUAT", "KMH", "KMH-MEVDUAT", "KMH/MEVDUAT", "KMH_MEVDUAT"):
            self.assertTrue(
                FinansService._virman_hesap_uygun_mu(self._h(alt=alt)),
                msg=alt,
            )

    def test_yasak_turler(self):
        for alt in ("POS", "KREDI_KARTI", "KREDILER", "VADELI", "VADELI_3AY"):
            self.assertFalse(
                FinansService._virman_hesap_uygun_mu(self._h(alt=alt)),
                msg=alt,
            )
        self.assertFalse(FinansService._virman_hesap_uygun_mu(self._h(tur="KASA", alt="")))
        self.assertFalse(FinansService._virman_hesap_uygun_mu(self._h(tur="KREDİ KARTI", alt="KREDI_KARTI")))
        # Adında KMH geçen POS hesabı uygun sayılmaz
        pos = self._h(alt="POS")
        pos.hesap_adi = "001 AKBANK KMH POS BAĞLI — POS Hesabı"
        self.assertFalse(FinansService._virman_hesap_uygun_mu(pos))


class HavaleCariAdGosterimTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def test_mevduat_evrak_cari_yalniz_unvan(self):
        import finans_ui
        from cari_arama_alani import CariAramaAlani

        cari = SimpleNamespace(id=7, cari_kodu="T153", unvan="UĞUR ÖZEN", aktif=True, cari_turu="Müşteri")

        with patch.object(finans_ui, "pencere_os_krom_ac", create=True), patch(
            "ui_pencere.pencere_os_krom_ac"
        ), patch.object(finans_ui.FinansService, "hesap_getir", return_value=None):
            # Formu tam açmadan seçim yardımcılarını doğrula
            dlg = object.__new__(finans_ui.MevduatEvrakDialog)
            dlg.cari = ttk_entry = tk.Entry(self.root)
            dlg._cari_id = None
            dlg._secili_cari_ad = ""
            dlg._cari_arama = None
            dlg._cari_bakiye_lbl = None
            finans_ui.MevduatEvrakDialog._havale_cari_secildi(dlg, cari)
            self.assertEqual(dlg._cari_id, 7)
            self.assertEqual(dlg._secili_cari_ad, "UĞUR ÖZEN")
            self.assertEqual(ttk_entry.get(), "UĞUR ÖZEN")
            self.assertNotIn("T153", ttk_entry.get())
            self.assertNotIn(" - ", ttk_entry.get())

        # Arama alanı kod kolonu kapalı; unvan sütununda AD BAKİYE (B|A)
        from decimal import Decimal

        entry = tk.Entry(self.root)
        alan = CariAramaAlani(
            self.root,
            entry,
            on_secim=lambda _c: None,
            on_temizle=lambda: None,
            secili_ad=lambda: "",
            kod_goster=False,
            yalniz_unvan=True,
            sadece_aktif=False,
            min_harf=1,
            bakiye_goster=True,
        )
        self.assertEqual([c[0] for c in alan.KOLONLAR], ["unvan", "ek"])
        alan._bakiyeler = {7: Decimal("12500")}
        alan._bakiye_alinamadi = False
        self.assertEqual(alan._satir(cari), ("UĞUR ÖZEN 12.500,00 (B)", "Müşteri"))


if __name__ == "__main__":
    unittest.main()
