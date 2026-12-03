"""Açık ve onaysız satış faturaları tarih filtresinden bağımsız üst grupta."""

from __future__ import annotations

import os
import tempfile
import tkinter as tk
import types
import unittest
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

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


class AcikOnaysizKuralTest(unittest.TestCase):
    def test_karar_tablosu(self):
        from database.satis_faturasi_service import acik_onaysiz_fatura_mi

        self.assertTrue(acik_onaysiz_fatura_mi("AÇIK", False))
        self.assertTrue(acik_onaysiz_fatura_mi("AÇIK", False))
        self.assertFalse(acik_onaysiz_fatura_mi("AÇIK", True))
        self.assertFalse(acik_onaysiz_fatura_mi("İPTAL", False))
        self.assertFalse(acik_onaysiz_fatura_mi("İPTAL", True))
        self.assertFalse(acik_onaysiz_fatura_mi("KAPALI", False))
        self.assertFalse(acik_onaysiz_fatura_mi("TASLAK", False))
        self.assertFalse(acik_onaysiz_fatura_mi("", False))


class AcikOnaysizListeTest(unittest.TestCase):
    def setUp(self):
        self._ayar = tempfile.TemporaryDirectory(prefix="acik_onaysiz_")
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        self.o = StokOrtami("acik_onaysiz")
        self._bg = patch("ui_bg.arka_planda", _senkron)
        self._bg_app = patch("app.arka_planda", _senkron)
        self._mb = patch("app.messagebox.showinfo", lambda *a, **k: None)
        self._mb2 = patch("app.messagebox.showerror", lambda *a, **k: None)
        self._bg.start()
        self._bg_app.start()
        self._mb.start()
        self._mb2.start()
        try:
            self.root = tk.Tk()
        except tk.TclError as hata:
            self.tearDown()
            self.skipTest(f"Tk yok: {hata}")
        self.root.withdraw()
        self.root.icerik = tk.Frame(self.root)
        self.root.icerik.pack(fill="both", expand=True)
        self._bagla()
        self._faturalar()

    def tearDown(self):
        for p in getattr(self, "_yamalar", ()):
            try:
                p.stop()
            except Exception:
                pass
        for p in (
            getattr(self, "_mb2", None),
            getattr(self, "_mb", None),
            getattr(self, "_bg_app", None),
            getattr(self, "_bg", None),
        ):
            if p is None:
                continue
            try:
                p.stop()
            except Exception:
                pass
        try:
            self.root.destroy()
        except Exception:
            pass
        try:
            self.o.kapat()
        except Exception:
            pass
        try:
            self._env.stop()
        except Exception:
            pass
        try:
            self._ayar.cleanup()
        except Exception:
            pass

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
            ) or ad.startswith("_fatura_") or ad.startswith("fatura_"):
                setattr(app, ad, types.MethodType(fn, app))
        app._fatura_yokla_baslat = lambda *a, **k: None
        for ad in (
            "faturadan_iade_olustur",
            "fatura_iptal",
            "fatura_taslak_sil",
            "fatura_kalici_sil_listeden",
            "yeni_fatura",
            "belgeden_satis_faturasi_olustur",
        ):
            if not hasattr(app, ad):
                setattr(app, ad, lambda *a, **k: None)
        self.app = app

    def _kaydet(self, tarih, vade, fiyat="100"):
        from database.satis_faturasi_service import SatisFaturasiService

        return SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": tarih,
                "vade_tarihi": vade,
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
                    "birim_fiyat": D(fiyat),
                    "iskonto_orani": D("0"),
                    "kdv_orani": D("20"),
                }
            ],
        )

    def _faturalar(self):
        from database.database import get_session
        from database.models.satis_faturasi import SatisFaturasi
        from database.satis_faturasi_service import SatisFaturasiService

        self.o.alis(20, 10, date(2026, 10, 1))
        self.eski = self._kaydet(date(2026, 10, 6), date(2026, 10, 20), "100")
        self.eski_iptal = self._kaydet(date(2026, 10, 6), date(2026, 10, 20), "80")
        self.aralik_acik = self._kaydet(date(2026, 12, 2), date(2026, 12, 20), "50")
        self.aralik_onayli = self._kaydet(date(2026, 12, 2), date(2027, 1, 15), "40")
        SatisFaturasiService.onayla(self.aralik_onayli.id)
        self.aralik_iptal = self._kaydet(date(2026, 12, 1), date(2026, 12, 1), "30")
        self.kapali = self._kaydet(date(2026, 10, 8), date(2026, 10, 8), "20")
        self.silinen = self._kaydet(date(2026, 9, 1), date(2026, 9, 1), "10")
        self.ileri = self._kaydet(date(2026, 12, 1), date(2026, 12, 1), "15")
        with get_session() as s:
            iptal = s.get(SatisFaturasi, self.eski_iptal.id)
            iptal.durum = "İPTAL"
            iptal.onaylandi = False
            aralik_iptal = s.get(SatisFaturasi, self.aralik_iptal.id)
            aralik_iptal.durum = "İPTAL"
            aralik_iptal.onaylandi = False
            kapali = s.get(SatisFaturasi, self.kapali.id)
            kapali.durum = "KAPALI"
            kapali.onaylandi = False
            silinen = s.get(SatisFaturasi, self.silinen.id)
            silinen.is_deleted = True
            silinen.durum = "AÇIK"
            silinen.onaylandi = False
            ileri = s.get(SatisFaturasi, self.ileri.id)
            ileri.fatura_tarihi = date(2027, 2, 1)
            ileri.vade_tarihi = date(2027, 3, 1)
            ileri.durum = "AÇIK"
            ileri.onaylandi = False
            eski = s.get(SatisFaturasi, self.eski.id)
            eski.tahsilat_tutari = eski.tl_genel_toplam or D("120")
            self.tutarlar = {
                int(self.eski.id): Decimal(str(eski.tl_genel_toplam or 0)),
                int(self.aralik_acik.id): Decimal(str(s.get(SatisFaturasi, self.aralik_acik.id).tl_genel_toplam or 0)),
                int(self.ileri.id): Decimal(str(s.get(SatisFaturasi, self.ileri.id).tl_genel_toplam or 0)),
            }

    def _ac(self):
        self.app.satis_faturalari_goster()
        self.root.update()
        self.app.fatura_tarih_bas.delete(0, "end")
        self.app.fatura_tarih_bas.insert(0, "01.12.2026")
        self.app.fatura_tarih_bit.delete(0, "end")
        self.app.fatura_tarih_bit.insert(0, "03.12.2026")
        self.app.fatura_listesini_yenile()
        self.root.update()

    def _fatura_iidleri(self):
        return [
            i
            for i in self.app.fatura_tablosu.get_children()
            if not str(i).startswith("grup:")
        ]

    def test_ust_grup_tarih_disi_ve_iptal_haric(self):
        from database.satis_faturasi_service import SatisFaturasiService

        ozet = SatisFaturasiService.listele_ozet(
            tarih_bas=date(2026, 12, 1),
            tarih_bit=date(2026, 12, 3),
            acik_onaysiz_ekle=True,
        )
        oncelik = {o["id"] for o in ozet if o["oncelikli"]}
        self.assertEqual(
            oncelik,
            {self.eski.id, self.aralik_acik.id, self.ileri.id},
        )
        self.assertNotIn(self.eski_iptal.id, {o["id"] for o in ozet})
        self.assertNotIn(self.silinen.id, {o["id"] for o in ozet})
        self.assertNotIn(self.kapali.id, {o["id"] for o in ozet})
        self.assertFalse(next(o["oncelikli"] for o in ozet if o["id"] == self.aralik_onayli.id))

        self._ac()
        cocuklar = list(self.app.fatura_tablosu.get_children())
        self.assertEqual(cocuklar[0], "grup:acik-onaysiz")
        faturalar = self._fatura_iidleri()
        self.assertEqual(faturalar[:3], [str(self.eski.id), str(self.aralik_acik.id), str(self.ileri.id)])
        self.assertEqual(len(faturalar), len(set(faturalar)))
        self.assertNotIn(str(self.eski_iptal.id), faturalar)
        self.assertNotIn(str(self.kapali.id), faturalar)
        self.assertIn(str(self.aralik_iptal.id), faturalar)
        self.assertIn(str(self.aralik_onayli.id), faturalar)
        alt_bas = cocuklar.index("grup:alt")
        self.assertLess(cocuklar.index(str(self.eski.id)), alt_bas)
        self.assertGreater(cocuklar.index(str(self.aralik_iptal.id)), alt_bas)
        self.assertGreater(cocuklar.index(str(self.aralik_onayli.id)), alt_bas)
        self.assertEqual(
            self.app.fatura_tablosu.item(str(self.eski.id), "tags"),
            ("onaysiz",),
        )
        self.assertEqual(
            self.app.fatura_tablosu.tag_configure("onaysiz")["background"],
            "#c62828",
        )
        sayac = self.app.fatura_onaysiz_sayac.cget("text")
        self.assertTrue(sayac.startswith("Açık/onaysız: 3"))
        self.assertIn("Onay Durumu:", self._etiketler())
        self.assertEqual(self.app.fatura_onay_filtre.cget("values"), ("Tümü", "Onaysız", "Onaylı"))

        self.app._fatura_liste_siralama = ("no", True)
        self.app._fatura_listeyi_goster()
        sira = self._fatura_iidleri()
        ust = sira[:3]
        alt = sira[3:]
        self.assertEqual(set(ust), {str(self.eski.id), str(self.aralik_acik.id), str(self.ileri.id)})
        self.assertNotIn(str(self.aralik_onayli.id), ust)
        self.assertIn(str(self.aralik_onayli.id), alt)

        self.app.fatura_vade_bas.insert(0, "01.12.2026")
        self.app.fatura_vade_bit.insert(0, "03.12.2026")
        self.app._fatura_listeyi_goster()
        self.assertIn(str(self.eski.id), self._fatura_iidleri())
        self.assertIn(str(self.ileri.id), self._fatura_iidleri())
        self.app.fatura_vade_bas.delete(0, "end")
        self.app.fatura_vade_bit.delete(0, "end")
        self.app._fatura_liste_siralama = None

        self.app.fatura_onay_filtre.set("Onaylı")
        self.app._fatura_onay_filtre_secildi()
        self.assertIn(str(self.eski.id), self._fatura_iidleri())
        self.assertIn(str(self.aralik_onayli.id), self._fatura_iidleri())
        self.assertNotIn(str(self.aralik_iptal.id), self._fatura_iidleri())
        self.assertEqual(self._fatura_iidleri().count(str(self.eski.id)), 1)

        self.app.fatura_onay_filtre.set("Onaysız")
        self.app._fatura_onay_filtre_secildi()
        self.assertEqual(self._fatura_iidleri().count(str(self.aralik_acik.id)), 1)
        self.assertIn(str(self.aralik_iptal.id), self._fatura_iidleri())
        self.assertNotIn(str(self.aralik_onayli.id), self._fatura_iidleri())

    def _etiketler(self):
        metinler = []

        def _gez(w):
            try:
                metinler.append(str(w.cget("text")))
            except tk.TclError:
                pass
            for c in w.winfo_children():
                _gez(c)

        _gez(self.root)
        return " ".join(metinler)

    def test_onay_ve_iptal_sonrasi_ust_gruptan_cikar(self):
        from database.database import get_session
        from database.models.satis_faturasi import SatisFaturasi

        self._ac()
        with get_session() as s:
            kayit = s.get(SatisFaturasi, self.aralik_acik.id)
            kayit.onaylandi = True
        self.app.fatura_listesini_yenile()
        self.root.update()
        ust = self._fatura_iidleri()
        baslik = list(self.app.fatura_tablosu.get_children()).index("grup:alt")
        sira = list(self.app.fatura_tablosu.get_children())
        self.assertLess(sira.index(str(self.eski.id)), baslik)
        self.assertGreater(sira.index(str(self.aralik_acik.id)), baslik)
        self.assertNotIn(str(self.aralik_acik.id), ust[:2])

        with get_session() as s:
            kayit = s.get(SatisFaturasi, self.eski.id)
            kayit.durum = "İPTAL"
        self.app.fatura_listesini_yenile()
        self.root.update()
        self.assertNotIn(str(self.eski.id), self._fatura_iidleri())
        self.assertTrue(self.app.fatura_onaysiz_sayac.cget("text").startswith("Açık/onaysız: 1"))


if __name__ == "__main__":
    unittest.main()
