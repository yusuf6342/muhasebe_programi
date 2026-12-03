"""Fatura içi tahsilat → makbuz çıktısı (yeni mali kayıt üretmez)."""
from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch


class FaturaIciMakbuzCiktiTest(unittest.TestCase):
    def test_cikti_verisi_kimlik_ve_tutar(self):
        from makbuz_cikti import fatura_ici_tahsilat_cikti_verisi

        v = fatura_ici_tahsilat_cikti_verisi(
            fatura_no="RAY-00771",
            fatura_id=3219,
            cari_kodu="C1",
            cari_unvan="DENEME",
            tahsilat={
                "id": 590,
                "tahsilat_tarihi": date(2026, 11, 30),
                "tutar": Decimal("4750.00"),
                "odeme_sekli": "KREDİ KARTIYLA TAHSİLAT",
                "hesap": "POS",
                "aciklama": "Taksit: 1",
            },
            firma={"unvan": "Test", "satirlar": [], "logo_yolu": None, "alt_bilgi": ""},
        )
        self.assertEqual(v["id"], "FT590")
        self.assertEqual(v["belge_no"], "RAY-00771")
        self.assertIn("4.750,00", v["tutar"])
        self.assertEqual(v["kaynak"], "fatura_ici_tahsilat")
        self.assertEqual(v["odemeler"][0]["yontem"], "KREDİ KARTIYLA TAHSİLAT")

    def test_makbuz_ciktisi_ac_hazir_veri(self):
        import tkinter as tk

        from makbuz_cikti import fatura_ici_tahsilat_cikti_verisi
        from makbuz_cikti_ui import MakbuzCiktiDialog

        root = tk.Tk()
        root.withdraw()
        try:
            veri = fatura_ici_tahsilat_cikti_verisi(
                fatura_no="RAY-00771",
                fatura_id=1,
                cari_kodu="C",
                cari_unvan="U",
                tahsilat={
                    "id": 1,
                    "tahsilat_tarihi": date.today(),
                    "tutar": Decimal("10"),
                    "odeme_sekli": "NAKİT / KASA",
                    "hesap": "Kasa",
                    "aciklama": "",
                },
                firma={"unvan": "T", "satirlar": [], "logo_yolu": None, "alt_bilgi": ""},
            )
            with patch.object(MakbuzCiktiDialog, "_yerlesimi_uygula"), patch.object(
                MakbuzCiktiDialog, "_arayuz"
            ), patch.object(MakbuzCiktiDialog, "_boyutlandir"):
                d = MakbuzCiktiDialog(root, [], veriler=[veri])
            self.assertEqual(d.veriler[0]["id"], "FT1")
            self.assertEqual(d.makbuz_ids, [])
            d.destroy()
        finally:
            root.destroy()

    def test_kalan_yokken_yeni_makbuz_yerine_cikti(self):
        """Kalan 0 iken Yeni Makbuz, kayıtlı fatura içi çıktıya yönlendirir."""
        from app import SatisFaturasiDialog

        dlg = MagicMock()
        dlg.fatura = MagicMock(id=3219, durum="AÇIK", onaylandi=True, fatura_no="RAY-00771")
        dlg._fatura_kirli_mi.return_value = False
        dlg.tahsilatlar = [
            {
                "id": 590,
                "tutar": Decimal("4750"),
                "tahsilat_tarihi": date.today(),
                "odeme_sekli": "X",
                "hesap": "",
                "aciklama": "",
            }
        ]
        dlg.tahsilat_tablosu = MagicMock()
        dlg._fatura_ici_tahsilat_makbuz_yazdir = MagicMock()
        oz = {"kalan": Decimal("0"), "makbuzlar": [], "fatura_id": 3219}
        with patch("database.finans_service.FinansService.fatura_tahsilat_ozeti", return_value=oz), patch(
            "app.messagebox.askyesno", return_value=True
        ) as soru:
            SatisFaturasiDialog._fatura_tahsilat_makbuzu_ac(dlg)
        soru.assert_called()
        dlg._fatura_ici_tahsilat_makbuz_yazdir.assert_called_once()
        self.assertIn("Yeni makbuz açılmaz", soru.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
