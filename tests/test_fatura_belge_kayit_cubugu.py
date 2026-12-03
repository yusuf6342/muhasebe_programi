"""Kayıt düğmeleri kayan formun dışında, pencerenin altında kalır. Fatura kaydetmez."""

from __future__ import annotations

import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import tkinter as tk
from tkinter import ttk


def _dugme(kok, metin):
    bulunan = []

    def gez(w):
        for c in w.winfo_children():
            try:
                if str(c.cget("text")) == metin:
                    bulunan.append(c)
            except tk.TclError:
                pass
            gez(c)

    gez(kok)
    return bulunan


def _ekranda(btn, kok) -> bool:
    kok.update_idletasks()
    if not int(btn.winfo_viewable()):
        return False
    x, y = btn.winfo_rootx(), btn.winfo_rooty()
    return (
        x >= kok.winfo_rootx() - 2
        and y >= kok.winfo_rooty() - 2
        and x + btn.winfo_width() <= kok.winfo_rootx() + kok.winfo_width() + 2
        and y + btn.winfo_height() <= kok.winfo_rooty() + kok.winfo_height() + 2
    )


class _Uygulama(tk.Tk):
    def __init__(self):
        super().__init__()
        self.icerik = ttk.Frame(self)
        self.icerik.pack(fill="both", expand=True)

    def _icerigi_temizle(self):
        for w in self.icerik.winfo_children():
            w.destroy()


class KayitCubuguTest(unittest.TestCase):
    def _ac(self, yon: str, *, ok: bool, genislik: int, yukseklik: int, olcek: float):
        from fatura_belge_aktarim.document_service import InvoiceDocumentService
        from fatura_belge_aktarim.draft_service import InvoiceDraftService, InvoicePostingService
        from fatura_belge_aktarim_ui import fatura_belge_kontrol_goster

        satir = SimpleNamespace(
            id=1,
            sira=1,
            aciklama="Silikon",
            miktar=Decimal("1"),
            teslim_miktar=None,
            birim="ADET",
            birim_fiyat=Decimal("10"),
            kdv_orani=Decimal("20"),
            satir_toplam=Decimal("12"),
            stok_kodu="S1",
            match_status="eslesti",
            birim_carpan=Decimal("1"),
            irsaliye_satiri_id=None,
        )
        draft = SimpleNamespace(
            yon=yon,
            linked_invoice_id=None,
            durum="taslak",
            belge_no="T-1",
            belge_tarihi="01.12.2026",
            uyari_json="[]",
            cari_id=None,
            cari_eslesme_modu=None,
            satici_unvan="Satıcı",
            satici_vkn="111",
            alici_unvan="Alıcı",
            alici_vkn="222",
            mal_kabul_durumu="mal_bekleniyor",
            linked_irsaliye_id=None,
        )
        dog = {
            "ok": ok,
            "hatalar": [] if ok else ["Cari seçilmedi"],
            "uyarilar": [],
            "sorunlar": [
                {"metin": f"Satır {i} eksik", "yapilacak": "Düzeltin", "alan": "fiyat", "line_id": 1}
                for i in range(1, 9)
            ]
            if not ok
            else [],
            "fark": Decimal("0"),
            "belge_toplam": Decimal("12"),
            "hesaplanan_toplam": Decimal("12"),
        }
        app = _Uygulama()
        app.tk.call("tk", "scaling", olcek)
        app.geometry(f"{genislik}x{yukseklik}+40+40")
        with (
            patch.object(InvoiceDraftService, "getir", return_value={"draft": draft, "satirlar": [satir]}),
            patch.object(InvoiceDraftService, "dogrula", return_value=dog),
            patch.object(InvoiceDocumentService, "dosya_yolu", return_value=None),
            patch.object(InvoicePostingService, "kesinlestir", side_effect=AssertionError("canlı kayıt yok")),
        ):
            fatura_belge_kontrol_goster(app, 1)
        app.update()
        return app

    def test_alis_ve_satis_olceklerinde_dugmeler_gorunur(self):
        olculer = (
            (1024, 620, 1.0),
            (1024, 620, 1.25),
            (1024, 620, 1.5),
            (1360, 760, 1.0),
            (1360, 760, 1.25),
            (1600, 900, 1.5),
        )
        for yon in ("ALIS", "SATIS"):
            for gen, yuk, olcek in olculer:
                with self.subTest(yon=yon, gen=gen, yuk=yuk, olcek=olcek):
                    app = self._ac(yon, ok=True, genislik=gen, yukseklik=yuk, olcek=olcek)
                    try:
                        kayit_adi = (
                            "Kontrol Et ve Satış Faturasını Kaydet"
                            if yon == "SATIS"
                            else "Kontrol Et ve Faturayı Kaydet"
                        )
                        taslak = _dugme(app, "Taslağı Kaydet")
                        kesin = _dugme(app, kayit_adi)
                        self.assertEqual(len(taslak), 1)
                        self.assertEqual(len(kesin), 1)
                        self.assertTrue(_ekranda(taslak[0], app))
                        self.assertTrue(_ekranda(kesin[0], app))
                        self.assertFalse(kesin[0].instate(["disabled"]))
                        self.assertGreater(taslak[0].winfo_rooty(), app.winfo_rooty() + 80)
                    finally:
                        app.destroy()

    def test_engel_varken_dugme_gorunur_ve_kayit_kapali(self):
        app = self._ac("ALIS", ok=False, genislik=1100, yukseklik=640, olcek=1.25)
        try:
            kesin = _dugme(app, "Kontrol Et ve Faturayı Kaydet")[0]
            self.assertTrue(_ekranda(kesin, app))
            self.assertTrue(kesin.instate(["disabled"]))
        finally:
            app.destroy()


if __name__ == "__main__":
    unittest.main()
