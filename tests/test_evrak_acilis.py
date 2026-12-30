"""Evrak açılış koruması, arka plan cari özeti ve tek okumalı ödeme özeti."""

from __future__ import annotations

import sys
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import evrak_acilis as ea
from database import kapatma_izleme_service as kis
from tests import test_odeme_kapatma_izleme as _odeme


class _Form(tk.Toplevel):
    hata = None
    ic_istek = None

    @ea.acilis_korumasi("Deneme evrakı", "kayit")
    def __init__(self, parent, kayit=None):
        super().__init__(parent)
        self.grab_set()
        if _Form.ic_istek:
            _Form.ic_istek()
        if _Form.hata:
            raise _Form.hata


class EvrakAcilisTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        _Form.hata = _Form.ic_istek = None
        ea._ACIK.clear()
        ea._SURUYOR.clear()
        self.mesaj = patch.object(ea.messagebox, "showerror").start()
        patch("uygulama_log.hata_yaz", return_value=None).start()

    def tearDown(self):
        patch.stopall()
        self.root.destroy()

    def _ac(self, kimlik, getir=lambda i: i):
        return ea.evrak_yukle_ac(self.root, "Deneme evrakı", kimlik, getir, lambda k: _Form(self.root, k))

    def test_ayni_evrak_tek_pencere(self):
        p = self._ac(1)
        self.assertIsNotNone(p)
        self.assertIsNone(self._ac(1))
        p.destroy()
        self.assertIsNotNone(self._ac(1))

    def test_bulunamayan_ve_baglanti_hatasi(self):
        self.assertIsNone(self._ac(5, lambda i: None))
        self.assertIn("bulunamadı", self.mesaj.call_args[0][1])

        def kopuk(_i):
            raise ConnectionError("bağlantı koptu")

        self.assertIsNone(self._ac(5, kopuk))
        self.assertIn("bağlantı koptu", self.mesaj.call_args[0][1])
        self.assertIsNotNone(self._ac(5))

    def test_yarim_pencere_kapanir_ve_hata_bildirilir(self):
        _Form.hata = ValueError("bozuk veri")
        with self.assertRaises(ValueError) as c:
            _Form(self.root, kayit=3)
        self.assertEqual(ea.acik_pencereler(self.root), set())
        self.assertTrue(ea.yakalanmayan_hata(self.root, c.exception))
        self.assertFalse(ea.yakalanmayan_hata(self.root, ValueError("başka")))
        _Form.hata = None
        self.assertIsNotNone(self._ac(3))

    def test_kurulum_surerken_ikinci_istek(self):
        sonuc = []

        def ikinci():
            try:
                _Form(self.root, 7)
            except ea.EvrakAciliyor as h:
                sonuc.append(h)

        _Form.ic_istek = ikinci
        _Form(self.root, 7)
        self.assertEqual(len(sonuc), 1)

    def test_eski_cari_ozeti_yeni_cariyi_ezmez(self):
        from cari_borc_alacak_ozet import EvrakCariOzetPaneli

        panel = EvrakCariOzetPaneli(tk.Frame(self.root), bg="#FFFFFF", font_fn=lambda b, k: ("Segoe UI", b))
        isler = []
        with patch("ui_bg.arka_planda", lambda w, f, ok, err, **k: isler.append((ok, err))), \
                patch.object(panel, "uygula") as uygula:
            panel.yenile(1, arka_plan=True)
            etiket = next(iter(panel.degerler.values()))
            self.assertEqual(etiket.cget("text"), "Yükleniyor…")
            panel.yenile(2, arka_plan=True)
            isler[0][0]({"eski": 1})
            uygula.assert_not_called()
            isler[1][0]({"yeni": 2})
            uygula.assert_called_once_with({"yeni": 2})
            panel.yenile(3, arka_plan=True)
            isler[2][1](ConnectionError("x"))
            self.assertEqual(etiket.cget("text"), "Alınamadı")


class OdemeOzetiTekOkumaTest(unittest.TestCase):
    setUp = _odeme.OdemeKapatmaIzlemeTest.setUp
    tearDown = _odeme.OdemeKapatmaIzlemeTest.tearDown
    _makbuz = _odeme.OdemeKapatmaIzlemeTest._makbuz

    def test_toplu_okuma_tekil_okumayla_ayni(self):
        bos = kis.fatura_odeme_ozeti(self.f1000)
        self.assertEqual(bos["mesaj"], kis.evrak_kapatma_detayi("SF-K-1000")["mesaj"])
        self._makbuz("300", self.f1000)
        self._makbuz("200", self.f1000)
        toplu = kis.evrak_kapatma_detayi("SF-K-1000")
        with patch.object(kis, "_evraklari_on_yukle", lambda *a: None):
            tekil = kis.evrak_kapatma_detayi("SF-K-1000")
        self.assertEqual(toplu, tekil)
        self.assertEqual(kis.fatura_odeme_ozeti(self.f1000)["kapatanlar"], tekil["kapatanlar"])

    def test_kapsam_icinde_bir_kez(self):
        with patch.object(kis, "_fatura_odeme_ozeti", wraps=kis._fatura_odeme_ozeti) as oku:
            with kis.tek_okuma_kapsami():
                kis.fatura_odeme_ozeti(self.f1000)
                with kis.tek_okuma_kapsami():
                    kis.fatura_odeme_ozeti(self.f1000)
            self.assertEqual(oku.call_count, 1)
            kis.fatura_odeme_ozeti(self.f1000)
            self.assertEqual(oku.call_count, 2)
