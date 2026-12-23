"""Cari adı kayıt denetimi — izole firma DB. Canlı D2'ye yazılmaz."""

from __future__ import annotations

import threading
import unittest

from database.cari_service import AyniCariAdiHatasi, CariService
from database.database import get_session
from database.models.cari import Cari
from tests.stok_test_ortami import StokOrtami


class CariAyniAdTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("cari_ayni_ad")
        from database.cari_kart_sema import _HAZIR_MOTORLAR, schema_hazirla
        import database.database as db

        _HAZIR_MOTORLAR.discard(db.engine)
        schema_hazirla(db.engine)

    def tearDown(self):
        self.ort.kapat()

    def _ekle(self, unvan, tur="Müşteri", **kw):
        return CariService.ekle({"unvan": unvan, "cari_turu": tur, "aktif": True, **kw})

    def test_anahtar_bosluk_ve_turkce_harf(self):
        a = CariService.cari_ad_anahtari("MURAT PELTE BABACAN ELEKTRİK")
        b = CariService.cari_ad_anahtari(" murat  pelte babacan elektrik ")
        self.assertEqual(a, b)
        self.assertTrue(a)

    def test_farkli_ad_kaydolur_ayni_ad_yazilmaz(self):
        ilk = self._ekle("MURAT PELTE BABACAN ELEKTRİK", "Tedarikçi")
        farkli = self._ekle("Murat Pelte Elektrik Ltd", "Tedarikçi")
        self.assertNotEqual(ilk.id, farkli.id)
        with self.assertRaises(AyniCariAdiHatasi) as ctx:
            self._ekle(" murat  pelte babacan elektrik ", "Müşteri")
        self.assertEqual(str(ctx.exception), "Bu isimde cari hesap zaten var.")
        self.assertLessEqual(len(ctx.exception.adaylar), 5)
        self.assertEqual(ctx.exception.adaylar[0]["id"], ilk.id)
        self.assertEqual(ctx.exception.adaylar[0]["unvan"], "MURAT PELTE BABACAN ELEKTRİK")
        with get_session() as s:
            adet = s.query(Cari).filter(Cari.unvan.ilike("%pelte babacan%")).count()
        self.assertEqual(adet, 1)

    def test_pasif_ve_karsi_tur_engeller(self):
        pasif = self._ekle("Pasif Cari Adı", "Müşteri", aktif=False)
        self.assertFalse(pasif.aktif)
        with self.assertRaises(AyniCariAdiHatasi):
            self._ekle("pasif cari adı", "Tedarikçi")

    def test_kendi_adiyla_kayit_ve_baska_ada_donus(self):
        a = self._ekle("Kendi Kart Adı")
        b = self._ekle("Baska Kart Adı")
        ayni = CariService.guncelle(a.id, {"unvan": " kendi  kart adı ", "telefon": "532"})
        self.assertEqual(ayni.id, a.id)
        self.assertEqual(ayni.unvan, " kendi  kart adı ")
        with self.assertRaises(AyniCariAdiHatasi):
            CariService.guncelle(b.id, {"unvan": "KENDİ KART ADI"})
        taze = CariService.getir(b.id)
        self.assertEqual(taze.unvan, "Baska Kart Adı")

    def test_aday_en_fazla_bes(self):
        self._ekle("Ortak Aday Firma")
        for i in range(6):
            self._ekle(f"Ortak Aday Firma {i}")
        with self.assertRaises(AyniCariAdiHatasi) as ctx:
            self._ekle("Ortak Aday Firma")
        self.assertLessEqual(len(ctx.exception.adaylar), 5)
        self.assertGreaterEqual(len(ctx.exception.adaylar), 1)
        self.assertEqual(
            CariService.cari_ad_anahtari(ctx.exception.adaylar[0]["unvan"]),
            CariService.cari_ad_anahtari("Ortak Aday Firma"),
        )

    def test_kismi_ad_benzerleri_getirir(self):
        self._ekle("MEHMET CAN DİKİCİ")
        self._ekle("MEHMET CANER")
        kesin, adaylar = CariService.benzer_ad_adaylari("mehmet ca")
        self.assertFalse(kesin)
        self.assertGreaterEqual(len(adaylar), 2)
        self.assertLessEqual(len(adaylar), 5)
        adlar = {CariService.cari_ad_anahtari(a["unvan"]) for a in adaylar}
        self.assertIn(CariService.cari_ad_anahtari("MEHMET CAN DİKİCİ"), adlar)

    def test_benzer_farkli_ad_kaydolur_kesin_ayni_engellenir(self):
        self._ekle("MEHMET CAN DİKİCİ")
        yeni = self._ekle("mehmet ca deneme")
        self.assertTrue(yeni.id)
        with self.assertRaises(AyniCariAdiHatasi):
            self._ekle("MEHMET CAN DİKİCİ")

    def test_eszamanli_ayni_ad_tek_kayit(self):
        hatalar = []
        basarili = []

        def _yaz():
            try:
                basarili.append(self._ekle("Eszamanli Ayni Ad", "Tedarikçi"))
            except AyniCariAdiHatasi as hata:
                hatalar.append(hata)
            except Exception as hata:  # noqa: BLE001
                hatalar.append(hata)

        isler = [threading.Thread(target=_yaz) for _ in range(2)]
        for is_ in isler:
            is_.start()
        for is_ in isler:
            is_.join()
        self.assertEqual(len(basarili), 1)
        self.assertEqual(len(hatalar), 1)
        self.assertIsInstance(hatalar[0], AyniCariAdiHatasi)
        with get_session() as s:
            adet = sum(
                1
                for c in s.query(Cari).all()
                if CariService.cari_ad_anahtari(c.unvan) == CariService.cari_ad_anahtari("Eszamanli Ayni Ad")
            )
        self.assertEqual(adet, 1)


class CariYeniKartListeTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("cari_yeni_liste")
        from database.cari_kart_sema import _HAZIR_MOTORLAR, schema_hazirla
        import database.database as db

        _HAZIR_MOTORLAR.discard(db.engine)
        schema_hazirla(db.engine)

    def tearDown(self):
        self.ort.kapat()

    def _mevcut_ekle(self):
        return CariService.ekle(
            {
                "unvan": "MURAT PELTE BABACAN ELEKTRİK",
                "cari_turu": "Tedarikçi",
                "aktif": True,
            }
        )

    def test_yeni_kartta_yazinca_liste_acilmaz(self):
        import tkinter as tk

        from cari_kart_ui import CariDialog

        root = tk.Tk()
        root.withdraw()
        dlg = None
        try:
            bos = CariDialog(root, cari=None, cari_turu="Tedarikçi")
            self.assertIsNone(bos.cari)
            self.assertFalse(bos._yeni_kayit_formu)
            bos.degerler["unvan"].insert(0, "Test Tedarikçi")
            bulunan = bos._unvan_arama.ara("Test Tedarikçi")
            bos.update_idletasks()
            self.assertTrue(bulunan)
            self.assertTrue(bos._unvan_arama.acik_mi())
            self.assertIsNone(bos.cari)
            bos._unvan_arama.sec(0)
            bos.update_idletasks()
            self.assertIsNotNone(bos.cari)
            self.assertEqual(bos.cari.unvan, "Test Tedarikçi")
            bos.destroy()

            dlg = CariDialog(root, cari=None, cari_turu="Tedarikçi", yeni_kayit=True)
            self.assertEqual(dlg.title(), "Yeni Tedarikçi Kaydı")
            self.assertIsNone(dlg.cari)
            unvan = dlg.degerler["unvan"]
            unvan.insert(0, "Test")
            dlg._unvan_arama.ara("Test")
            dlg.update_idletasks()
            self.assertFalse(dlg._unvan_arama.acik_mi())
            self.assertIsNone(dlg.cari)
            arti = [
                w
                for w in unvan.master.winfo_children()
                if isinstance(w, tk.Button) and str(w.cget("text")) == "+"
            ]
            self.assertTrue(arti)
            mevcut = self._mevcut_ekle()
            unvan.delete(0, "end")
            unvan.insert(0, " murat  pelte babacan elektrik ")
            telefon = dlg.degerler.get("telefon")
            if telefon is not None:
                try:
                    telefon.delete(0, "end")
                    telefon.insert(0, "5320000000")
                except tk.TclError:
                    pass
            from unittest.mock import patch

            uyarilar = []

            def _uyari(hata):
                uyarilar.append(hata)

            def _uyari(hata, kesin=True):
                uyarilar.append(hata)
                return "don"

            with patch("cari_kart_ui.messagebox"), patch.object(dlg, "_ayni_ad_uyarisi", side_effect=_uyari):
                self.assertFalse(dlg.kaydet())
                dlg.kaydet_ve_kapat()
                dlg.focus_force()
                unvan.focus_set()
                dlg._f1_kaydet()
            self.assertEqual(len(uyarilar), 3)
            self.assertTrue(all(len(h.adaylar) <= 5 for h in uyarilar))
            self.assertTrue(all(str(h) == "Bu isimde cari hesap zaten var." for h in uyarilar))
            self.assertIsNone(dlg.cari)
            self.assertEqual(unvan.get(), " murat  pelte babacan elektrik ")
            if telefon is not None:
                self.assertEqual(telefon.get(), "5320000000")
            with get_session() as s:
                adet = sum(
                    1
                    for c in s.query(Cari).all()
                    if CariService.cari_ad_anahtari(c.unvan)
                    == CariService.cari_ad_anahtari("MURAT PELTE BABACAN ELEKTRİK")
                )
            self.assertEqual(adet, 1)
            self.assertEqual(mevcut.unvan, "MURAT PELTE BABACAN ELEKTRİK")
            unvan.delete(0, "end")
            unvan.insert(0, "MURAT PELTE")
            with patch("cari_kart_ui.messagebox"), patch.object(
                dlg, "_ayni_ad_uyarisi", return_value="don"
            ) as uyari:
                self.assertFalse(dlg.kaydet())
                self.assertTrue(uyari.called)
                self.assertFalse(uyari.call_args.kwargs.get("kesin", True))
            self.assertIsNone(dlg.cari)
        finally:
            if dlg is not None:
                try:
                    dlg.destroy()
                except tk.TclError:
                    pass
            root.destroy()


class CariKartiSilTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("cari_karti_sil")
        from database.cari_kart_sema import _HAZIR_MOTORLAR, schema_hazirla
        import database.database as db
        from database.deleted_record_service import AuditDeleteService

        _HAZIR_MOTORLAR.discard(db.engine)
        schema_hazirla(db.engine)
        AuditDeleteService.schema_hazirla()

    def tearDown(self):
        self.ort.kapat()

    def test_bos_kart_silinir_hareketli_silinmez(self):
        from datetime import date
        from decimal import Decimal
        from unittest.mock import patch

        import tkinter as tk

        from cari_kart_ui import CariDialog
        from database.cari_silme_service import silme_durumu
        from database.models.cari import SatisHareketi

        bos = CariService.ekle({"unvan": "Silinecek Deneme Kart", "cari_turu": "Müşteri", "aktif": True})
        hareketli = CariService.ekle({"unvan": "Hareketli Sifir Bakiye", "cari_turu": "Müşteri", "aktif": True})
        with get_session() as s:
            s.add(
                SatisHareketi(
                    cari_id=hareketli.id,
                    satis_tarihi=date(2026, 1, 2),
                    belge_no="TEST-1",
                    satis_tutari=Decimal("10.00"),
                    kalan_acik_tutar=Decimal("0.00"),
                )
            )
        self.assertTrue(silme_durumu(bos.id).silinebilir)
        self.assertFalse(silme_durumu(hareketli.id).silinebilir)

        root = tk.Tk()
        root.withdraw()
        try:
            dlg = CariDialog(root, cari=CariService.getir(hareketli.id))
            with patch("cari_kart_ui.messagebox") as mb:
                mb.showerror = lambda *a, **k: None
                dlg.karti_sil()
            self.assertIsNotNone(CariService.getir(hareketli.id))
            dlg.destroy()

            dlg = CariDialog(root, cari=CariService.getir(bos.id))
            with patch("cari_kart_ui.messagebox") as mb:
                mb.askyesno.return_value = False
                dlg.karti_sil()
            self.assertFalse(bool(getattr(CariService.getir(bos.id), "is_deleted", False)))
            with patch("cari_kart_ui.messagebox") as mb:
                mb.askyesno.return_value = True
                dlg.karti_sil()
            taze = CariService.getir(bos.id)
            self.assertTrue(taze is None or bool(getattr(taze, "is_deleted", False)))
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


if __name__ == "__main__":
    unittest.main()
