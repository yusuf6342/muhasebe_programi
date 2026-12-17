"""Ürün grubu satış/FIFO ayrıntı penceresi — gerçek servis sonucuyla açılma ve CSV."""

from __future__ import annotations

import csv
import tempfile
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from database import giris_ozet_service as go
from database.database import get_session
from database.models.stok import StokGrubu, StokKarti
from database.stok_grup_service import SEVIYE_ANA
from tests.stok_test_ortami import StokOrtami

GUN = date(2026, 10, 10)


class UrunGrupDetayPencereTest(unittest.TestCase):
    def setUp(self):
        try:
            self.kok = tk.Tk()
            self.kok.withdraw()
        except tk.TclError as e:  # pragma: no cover
            self.skipTest(f"Tk yok: {e}")
        self.o = StokOrtami("ug_pencere")
        go.onbellegi_temizle()
        with get_session() as s:
            g = StokGrubu(kod="P1", ad="Pasif Ana", seviye=SEVIYE_ANA, sira_no=1, aktif=False)
            s.add(g)
            s.flush()
            self.gid = int(g.id)
            s.add(StokKarti(stok_kodu="U002", stok_adi="Pasif gruplu", birim="Adet", aktif=True,
                            is_deleted=False, minimum_stok=Decimal("0"), ana_grup_id=g.id))
        self.o.alis(5, 10, date(2026, 9, 1), kod="U002")

    def tearDown(self):
        try:
            self.kok.destroy()
        except Exception:  # noqa: BLE001
            pass
        self.o.kapat()
        go.onbellegi_temizle()

    def test_fifo_sekmesi_acilir_ve_csv_yazar(self):
        import giris_paneli_ui as ui

        with get_session() as s:
            b = go._Baglam(s, GUN, GUN, None)
            kok = go.urun_grubu_satis_bolumu(b)
            pasif = next(x for x in kok["satirlar"] if x["id"] == self.gid)
            sonuc = go.urun_grubu_urun_detayi(
                b, tur="grup", hedef_id=self.gid, donem="aylik", fifo_dahil=True,
                beklenen_fifo=pasif["fifo_stok"],
            )
        self.assertEqual(sonuc["fifo_toplam"], Decimal("50.00"))
        pen = ui.UrunGrupSatisDetayPenceresi(self.kok, sonuc, rapor_tarihi=GUN, grup_ad="Pasif Ana", sekme="fifo")
        pen.update_idletasks()
        sekmeler = [pen._sekmeler.tab(t, "text") for t in pen._sekmeler.tabs()]
        self.assertTrue(any(t.startswith("FIFO stok") for t in sekmeler))
        self.assertTrue(pen._sekmeler.tab(pen._sekmeler.select(), "text").startswith("FIFO stok"))
        with tempfile.TemporaryDirectory() as d:
            hedef = str(Path(d) / "fifo.csv")
            with patch.object(ui.filedialog, "asksaveasfilename", return_value=hedef), \
                    patch.object(ui.messagebox, "showinfo"):
                pen._csv_kaydet()
            with open(hedef, encoding="utf-8-sig", newline="") as f:
                satirlar = list(csv.reader(f, delimiter=";"))
        self.assertEqual(satirlar[0][0], "Ürün kodu")
        self.assertEqual(satirlar[1][0], "U002")
        self.assertEqual(len(satirlar), 2)
        pen.destroy()


if __name__ == "__main__":
    unittest.main()
