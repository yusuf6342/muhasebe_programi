"""Mevduat/KMH hareket listesi: saat kolonu, hizalı belge ve evrak kimliği."""

from __future__ import annotations

import json
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from tkinter import ttk


class MevduatSutunEvrakTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def test_eski_ayar_saat_kolonunu_tarihten_sonra_ekler(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        import fatura_satir_kolon_prefs as kp

        eski_sira = ["tarih", "tur", "belge", "cari", "giris", "cikis", "bakiye", "aciklama"]
        with tempfile.TemporaryDirectory() as klasor:
            yol = Path(klasor) / "mevduat.json"
            yol.write_text(
                json.dumps(
                    {
                        "sira": eski_sira,
                        "kolonlar": {
                            k: {"genislik": 130, "gorunur": True} for k in eski_sira
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with patch.object(kp, "ayar_dosyasi", return_value=yol):
                ayar = kp.ayarlari_yukle(kp.EKRAN_MEVDUAT_HAREKET)
        self.assertEqual(ayar["sira"][:3], ["tarih", "saat", "tur"])
        self.assertEqual(ayar["kolonlar"]["tur"]["genislik"], 130)
        self.assertTrue(ayar["kolonlar"]["saat"]["gorunur"])
        self.assertEqual(
            [kp.kolon_tanim_map(kp.EKRAN_MEVDUAT_HAREKET)[k]["baslik"] for k in ayar["sira"]],
            [
                "İşlem tarihi",
                "İşlem saati",
                "Hareket / Evrak",
                "Belge No",
                "Cari / Banka",
                "Giriş",
                "Çıkış",
                "Bakiye",
                "Açıklama",
            ],
        )

    def test_kolon_ayari_belgeyi_tur_ile_kaydirmaz(self):
        import finans_ui
        from fatura_satir_kolon_prefs import EKRAN_MEVDUAT_HAREKET, tabloya_uygula, varsayilan_ayarlar

        tablo = ttk.Treeview(
            self.root,
            columns=("tarih", "saat", "tur", "belge", "cari", "giris", "cikis", "bakiye", "aciklama"),
            show="headings",
        )
        tablo.pack()
        tabloya_uygula(tablo, EKRAN_MEVDUAT_HAREKET, varsayilan_ayarlar(EKRAN_MEVDUAT_HAREKET))
        self.assertEqual(
            tuple(tablo["columns"]),
            ("tarih", "saat", "tur", "belge", "cari", "giris", "cikis", "bakiye", "aciklama"),
        )
        self.assertEqual(tablo.heading("saat", "text"), "İşlem saati")
        self.assertEqual(tablo.heading("tur", "text"), "Hareket / Evrak")
        self.assertEqual(tablo.heading("belge", "text"), "Belge No")

        ham = finans_ui._mevduat_ham_satir(
            {
                "id": 7103,
                "tarih": date(2026, 12, 19),
                "islem_saati": None,
                "hareket_turu": "GÖNDERİLEN HAVALE",
                "belge_no": "GHV-2026-0030",
                "cari": "ORNEK",
                "giris": Decimal("0"),
                "cikis": Decimal("10"),
                "bakiye": Decimal("90"),
                "aciklama": "kontrol",
            }
        )
        tablo.insert("", "end", iid="h7103", values=ham["values"])
        alan = finans_ui._tablo_satir_alanlari(tablo, "h7103")
        self.assertEqual(alan["saat"], "Saati bilinmiyor")
        self.assertEqual(alan["tur"], "GÖNDERİLEN HAVALE")
        self.assertEqual(alan["belge"], "GHV-2026-0030")
        self.assertEqual(alan["cari"], "ORNEK")
        self.assertEqual(ham["raw"][3], "GHV-2026-0030")
        self.assertEqual(finans_ui._MEV_EXCEL_SUTUN[3][0], "Belge No")

        tablo["displaycolumns"] = ("belge", "tarih", "saat", "tur", "cari", "giris", "cikis", "bakiye", "aciklama")
        self.assertEqual(finans_ui._tablo_gorunen_kolon(tablo, "#1"), "belge")
        self.assertEqual(finans_ui._tablo_satir_alanlari(tablo, "h7103")["belge"], "GHV-2026-0030")

    def test_yanlis_belge_baska_evrak_acmaz(self):
        from database.evrak_kimlik import EvrakKimlikHatasi, kimlik_uyusmazligi

        with self.assertRaises(EvrakKimlikHatasi) as yakalanan:
            kimlik_uyusmazligi(
                "GÖNDERİLEN HAVALE",
                "GHV-2026-0030",
                kaynak="finans hareketi",
                kayit_id=7103,
            )
        self.assertIn("aynı belge değil", str(yakalanan.exception))
        self.assertIn("Başka evrak açılmadı", str(yakalanan.exception))
        kimlik_uyusmazligi(
            "GHV-2026-0030",
            "GHV-2026-0030",
            kaynak="finans hareketi",
            kayit_id=7103,
        )


if __name__ == "__main__":
    unittest.main()
