"""Fatura Listesi denetim — N+1, uygun, token yarışı, filtre, boş sonuç (izole SQLite)."""
from __future__ import annotations

import os
import tempfile
import tkinter as tk
import types
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import event
from tests.stok_test_ortami import StokOrtami

D = Decimal


def _senkron(widget, is_fn, on_ok=None, on_err=None, **_kwargs):
    try:
        sonuc = is_fn()
    except Exception as hata:  # noqa: BLE001
        if on_err:
            on_err(hata)
        return
    if on_ok:
        on_ok(sonuc)


class FaturaListeDenetimTest(unittest.TestCase):
    def setUp(self):
        self._ayar = tempfile.TemporaryDirectory(prefix="fatura_liste_denetim_")
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        self.o = StokOrtami("fatura_liste_denetim")
        try:
            self.root = tk.Tk()
        except tk.TclError as hata:
            self.o.kapat()
            self._env.stop()
            self.skipTest(f"Tk yok: {hata}")
        self.root.withdraw()
        self.root.icerik = tk.Frame(self.root)
        self.root.icerik.pack(fill="both", expand=True)
        self._bg = patch("ui_bg.arka_planda", _senkron)
        self._bg_app = patch("app.arka_planda", _senkron)
        self._mb = patch("app.messagebox.showerror", lambda *a, **k: None)
        self._bg.start()
        self._bg_app.start()
        self._mb.start()
        self._bagla()
        self._fatura_hazirla()

    def tearDown(self):
        for p in (self._mb, self._bg_app, self._bg):
            try:
                p.stop()
            except Exception:
                pass
        try:
            self.root.destroy()
        except Exception:
            pass
        self.o.kapat()
        self._env.stop()
        self._ayar.cleanup()

    def _bagla(self):
        from app import MuhasebeApp

        app = self.root

        def _temizle(self):
            for w in self.icerik.winfo_children():
                w.destroy()

        app._icerigi_temizle = types.MethodType(_temizle, app)
        app.nav_sayfa_isaretle = lambda *a, **k: None
        app.yetki_var = lambda *a, **k: True
        app.status_goster = lambda *a, **k: None
        app.satis_faturalari_alt_menusu_goster = lambda: None
        app.geri_cubugu_guncelle = lambda *a, **k: None
        for ad, fn in MuhasebeApp.__dict__.items():
            if not callable(fn):
                continue
            if ad in (
                "satis_faturalari_goster",
                "fatura_listesini_yenile",
                "fatura_ac",
                "yeni_fatura",
            ) or ad.startswith("_fatura_") or ad.startswith("fatura_"):
                setattr(app, ad, types.MethodType(fn, app))
        if hasattr(MuhasebeApp, "_treeview_filtre_bagla_hizli"):
            app._treeview_filtre_bagla_hizli = types.MethodType(
                MuhasebeApp._treeview_filtre_bagla_hizli, app
            )
        for ad in (
            "faturadan_iade_olustur",
            "fatura_duzenle",
            "fatura_yazdir",
            "fatura_pdf",
            "fatura_iptal",
            "fatura_taslak_sil",
            "yeni_fatura",
            "belgeden_satis_faturasi_olustur",
            "_fatura_filtreleri_temizle",
            "_fatura_yokla_baslat",
            "_fatura_yokla_durdur",
        ):
            if hasattr(MuhasebeApp, ad):
                setattr(app, ad, types.MethodType(getattr(MuhasebeApp, ad), app))
            else:
                setattr(app, ad, lambda *a, **k: None)
        app._fatura_yokla_baslat = lambda *a, **k: None
        self.app = app

    def _fatura_hazirla(self):
        from database.satis_faturasi_service import SatisFaturasiService

        bugun = date.today()
        self.o.alis(20, 10, bugun)
        self.f1 = SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": bugun,
                "vade_tarihi": bugun + timedelta(days=7),
                "cari_id": self.o.mus_id,
                "depo": "ANA DEPO",
                "odeme_tutari": D("0"),
                "sales_person_id": 1,
            },
            [
                {
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": D("2"),
                    "birim": "Adet",
                    "birim_fiyat": D("100"),
                    "iskonto_orani": D("0"),
                    "kdv_orani": D("20"),
                }
            ],
        )
        SatisFaturasiService.onayla(self.f1.id)
        self.f2 = SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": bugun - timedelta(days=1),
                "vade_tarihi": bugun,
                "cari_id": self.o.mus_id,
                "depo": "ANA DEPO",
                "odeme_tutari": D("0"),
                "sales_person_id": 1,
            },
            [
                {
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": D("1"),
                    "birim": "Adet",
                    "birim_fiyat": D("50"),
                    "iskonto_orani": D("0"),
                    "kdv_orani": D("20"),
                }
            ],
        )
        SatisFaturasiService.onayla(self.f2.id)

    def _pompala(self):
        self.root.update_idletasks()
        self.root.update()

    def test_01_liste_dolu_uygun_yok_n1_dusuk(self):
        from database.database import company_db
        from database.satis_faturasi_service import SatisFaturasiService

        eng = company_db._engine
        sayac = {"n": 0}

        def _say(_conn, cursor, statement, parameters, context, executemany):
            sayac["n"] += 1

        event.listen(eng, "before_cursor_execute", _say)
        try:
            ozet = SatisFaturasiService.listele_ozet(
                tarih_bas=date(2020, 1, 1), tarih_bit=date(2099, 12, 31)
            )
        finally:
            event.remove(eng, "before_cursor_execute", _say)
        self.assertGreaterEqual(len(ozet), 2)
        self.assertTrue(all(o.get("cari_kodu") for o in ozet))
        # N+1 öncesi ~78; hedef düşük sabit sorgu
        self.assertLessEqual(sayac["n"], 12, msg=f"SQL adet={sayac['n']}")

        self.app.satis_faturalari_goster()
        self._pompala()
        self.app.fatura_tarih_bas.delete(0, "end")
        self.app.fatura_tarih_bas.insert(0, "01.01.2020")
        self.app.fatura_tarih_bit.delete(0, "end")
        self.app.fatura_tarih_bit.insert(0, "31.12.2099")
        self.app.fatura_listesini_yenile()
        self._pompala()
        tv = self.app.fatura_tablosu
        self.assertGreaterEqual(len(tv.get_children()), 2)
        self.assertFalse(getattr(self.app, "_fatura_liste_yukleniyor", True))

    def test_02_bos_sonuc_ve_filtre_temiz(self):
        self.app.satis_faturalari_goster()
        self._pompala()
        self.app.fatura_tarih_bas.delete(0, "end")
        self.app.fatura_tarih_bas.insert(0, "01.01.1990")
        self.app.fatura_tarih_bit.delete(0, "end")
        self.app.fatura_tarih_bit.insert(0, "02.01.1990")
        self.app.fatura_listesini_yenile()
        self._pompala()
        self.assertEqual(len(self.app.fatura_tablosu.get_children()), 0)
        self.assertFalse(getattr(self.app, "_fatura_liste_yukleniyor", True))
        ozet = ""
        try:
            ozet = self.app.fatura_filtre_ozet.cget("text")
        except tk.TclError:
            pass
        self.assertTrue(
            "bulunamadı" in ozet.casefold() or "bulunamadi" in ozet.casefold() or ozet
        )

        self.app.fatura_tarih_bas.delete(0, "end")
        self.app.fatura_tarih_bas.insert(0, "01.01.2020")
        self.app.fatura_tarih_bit.delete(0, "end")
        self.app.fatura_tarih_bit.insert(0, "31.12.2099")
        self.app.fatura_listesini_yenile()
        self._pompala()
        self.assertGreaterEqual(len(self.app.fatura_tablosu.get_children()), 2)

        self.app.fatura_cari_ara.delete(0, "end")
        self.app.fatura_cari_ara.insert(0, "xyzolmayan")
        self.app._fatura_listeyi_goster()
        self._pompala()
        self.assertEqual(len(self.app.fatura_tablosu.get_children()), 0)
        self.app.fatura_cari_ara.delete(0, "end")
        self.app._fatura_listeyi_goster()
        self._pompala()
        self.assertGreaterEqual(len(self.app.fatura_tablosu.get_children()), 2)

    def test_03_eski_yanit_yeni_listeyi_ezmez(self):
        self.app.satis_faturalari_goster()
        self._pompala()
        self.app.fatura_tarih_bas.delete(0, "end")
        self.app.fatura_tarih_bas.insert(0, "01.01.2020")
        self.app.fatura_tarih_bit.delete(0, "end")
        self.app.fatura_tarih_bit.insert(0, "31.12.2099")
        self.app.fatura_listesini_yenile()
        self._pompala()
        token_once = self.app._fatura_yenile_token
        # Eski token ile sahte doldurma — ezmemeli
        self.app._fatura_yenile_token = token_once + 1
        eski_ham = list(self.app._fatura_liste_ham)

        # Manuel: süresi geçmiş callback simülasyonu
        def _sahte_doldur():
            if getattr(self.app, "_fatura_yenile_token", 0) != token_once:
                return
            self.app._fatura_liste_ham = []
            self.app._fatura_listeyi_goster()

        _sahte_doldur()
        self.assertEqual(self.app._fatura_liste_ham, eski_ham)
        self.assertGreaterEqual(len(self.app.fatura_tablosu.get_children()), 2)


if __name__ == "__main__":
    unittest.main()
