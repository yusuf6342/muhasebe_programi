"""Hizmet Alış (Gider) faturası — Tedarikçi alanı aranabilir seçici + kayıt/yeniden açılış."""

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

from sqlalchemy import select

from database.database import get_session
from database.hizmet_faturasi_service import HizmetFaturasiService
from database.hizmet_service import HizmetService
from database.models.cari import Cari, SatisHareketi
from tests.stok_test_ortami import StokOrtami

import hizmet_fatura_ui
from hizmet_fatura_ui import HizmetFaturaDialog


class HizmetAlisTedarikciTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("hizmet_ted")
        with get_session() as s:
            s.add(
                Cari(
                    cari_kodu="T002",
                    unvan="Çelik Yapı Malzemeleri Ltd",
                    cari_turu="Tedarikçi",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="T003",
                    unvan="Çelik Teknik Servis A.Ş.",
                    cari_turu="Tedarikçi",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="M002",
                    unvan="Çelik Müşteri",
                    cari_turu="Müşteri",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="P010",
                    unvan="Fırat Demir",
                    cari_turu="Personel",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="G010",
                    unvan="Fırat Ortak Unvan",
                    cari_turu="",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="M011",
                    unvan="Fırat Ortak Unvan",
                    cari_turu="Müşteri",
                    aktif=False,
                )
            )
            s.add(
                Cari(
                    cari_kodu="XDEL",
                    unvan="Fırat Silinmiş",
                    cari_turu="Müşteri",
                    aktif=True,
                    is_deleted=True,
                )
            )
            s.commit()
            self.ids = {
                c.cari_kodu: c.id
                for c in s.scalars(select(Cari).where(Cari.cari_kodu.in_(["T001", "T002", "T003", "M002"])))
            }
        HizmetService._schema_hazir = False
        HizmetService.ensure_schema()
        HizmetService.kaydet(
            {
                "hizmet_kodu": "HZM-NAK",
                "hizmet_adi": "Nakliye",
                "hizmet_turu": "GIDER",
                "gider_sinifi": "ISLETME",
                "birim": "Adet",
                "alis_fiyati": Decimal("100"),
                "kdv_orani": 20,
                "aktif": True,
            }
        )
        try:
            self.root = tk.Tk()
        except tk.TclError as hata:
            self.ort.kapat()
            self.skipTest(f"Tk yok: {hata}")
        self.root.withdraw()
        self.mesajlar = []
        self._yamalar = [
            patch.object(
                hizmet_fatura_ui.messagebox,
                ad,
                side_effect=lambda *a, _ad=ad, **k: self.mesajlar.append((_ad, a)),
            )
            for ad in ("showerror", "showinfo", "showwarning", "askyesno")
        ]
        for y in self._yamalar:
            y.start()

    def tearDown(self):
        for y in getattr(self, "_yamalar", []):
            y.stop()
        try:
            self.root.destroy()
        except Exception:
            pass
        self.ort.kapat()

    def _dialog(self, **ek):
        d = HizmetFaturaDialog(self.root, hizmet_turu="GIDER", **ek)
        d.update_idletasks()
        return d

    def _ara(self, d, metin: str):
        d.cari_var.set(metin)
        d._cari_arama.ara(metin, senkron=True)
        return list(d._cari_arama.sonuclar)

    def test_etiket_tedarikci_ve_yazilabilir(self):
        d = self._dialog()
        try:
            self.assertEqual(d.cari_etiket, "Cari Hesap (Tüm Cariler)")
            self.assertEqual(str(d.cari_entry.cget("state")), "normal")
            self.assertEqual(d._cari_arama.cari_turu, "EVRAK")
            self.assertEqual(d._cari_arama.aktif_durum, "tumu")
            self.assertIsNone(d._secili_cari_id)
        finally:
            d.destroy()

    def test_unvan_ve_kod_ile_turkce_arama_sonuclarda_kod_unvan(self):
        d = self._dialog()
        try:
            for sorgu in ("çelik", "CELIK", "ÇELİK", "yapi", "teknik"):
                sonuclar = self._ara(d, sorgu)
                kodlar = [c.cari_kodu for c in sonuclar]
                self.assertTrue(kodlar, msg=sorgu)
                if "yapi" not in sorgu.casefold() and "teknik" not in sorgu.casefold():
                    self.assertIn("M002", kodlar, msg=f"müşteri de aranmalı: {sorgu}")
                self.assertTrue(
                    {"T002", "T003"} & set(kodlar) or "T001" in kodlar,
                    msg=f"{sorgu} → {kodlar}",
                )
                self.assertEqual(d._cari_arama.secili, -1)
                for cari in sonuclar:
                    satir = d._cari_arama._satir(cari)
                    self.assertEqual(satir[0], cari.cari_kodu or "")
                    self.assertIn(cari.unvan or "", satir[1])
                    self.assertIn(cari.cari_turu or "Tür boş", satir[2])

            # Cari kodu ile
            sonuclar = self._ara(d, "T002")
            self.assertEqual([c.cari_kodu for c in sonuclar], ["T002"])

            # Benzer unvanlardan birini seç
            sonuclar = self._ara(d, "çelik")
            hedef = next(c for c in sonuclar if c.cari_kodu == "T003")
            indeks = next(i for i, c in enumerate(sonuclar) if c.cari_kodu == "T003")
            d._cari_arama.sec(indeks)
            self.assertEqual(d._secili_cari_id, self.ids["T003"])
            self.assertEqual(d.cari_var.get(), hedef.unvan)
            self.assertIn("T003", d._cari_kod_lbl.cget("text"))
        finally:
            d.destroy()

    def test_kaydet_ve_yeniden_acinca_tedarikci_secili(self):
        d = self._dialog()
        try:
            sonuclar = self._ara(d, "yapi")
            hedef = next(c for c in sonuclar if c.cari_kodu == "T002")
            d._cari_arama.sec(next(i for i, c in enumerate(sonuclar) if c.id == hedef.id))
            d.satirlar.append(
                {
                    "hizmet_kodu": "HZM-NAK",
                    "hizmet_adi": "Nakliye",
                    "miktar": Decimal("1"),
                    "birim": "Adet",
                    "birim_fiyat": Decimal("250"),
                    "iskonto_orani": Decimal("0"),
                    "kdv_orani": Decimal("20"),
                }
            )
            d.kaydet()
            self.assertIsNotNone(d.result)
            fatura_id = int(d.result.id)
            self.assertEqual(int(d.result.cari_id), self.ids["T002"])
        finally:
            try:
                d.destroy()
            except tk.TclError:
                pass

        d2 = self._dialog(fatura_id=fatura_id)
        try:
            self.assertEqual(d2.cari_etiket, "Cari Hesap (Tüm Cariler)")
            self.assertEqual(d2._secili_cari_id, self.ids["T002"])
            self.assertEqual(d2.cari_var.get(), "Çelik Yapı Malzemeleri Ltd")
            self.assertIn("T002", d2._cari_kod_lbl.cget("text"))
            kayit = HizmetFaturasiService.getir(fatura_id)
            self.assertEqual(kayit.cari.cari_kodu, "T002")
        finally:
            d2.destroy()

    def test_tum_turler_turkce_ve_kayit_musteriyi_tedarikci_yapmaz(self):
        d = self._dialog()
        try:
            for sorgu in ("fırat", "firat", "FIRAT", "Fırat"):
                kodlar = [c.cari_kodu for c in self._ara(d, sorgu)]
                self.assertIn("P010", kodlar, msg=sorgu)
                self.assertIn("G010", kodlar, msg=sorgu)
                self.assertIn("M011", kodlar, msg=sorgu)
                self.assertNotIn("XDEL", kodlar, msg=sorgu)
            d.deiconify()
            d.update()
            bos = self._ara(d, "yokboylekart")
            self.assertEqual(bos, [])
            self.assertIsNotNone(d._cari_arama.durum)
            self.assertIn("Bu aramayla eşleşen cari bulunamadı", d._cari_arama.durum.cget("text"))

            d._cari_tur_var.set("Müşteri")
            d._cari_kapsam_degisti()
            kodlar = [c.cari_kodu for c in self._ara(d, "çelik")]
            self.assertIn("M002", kodlar)
            self.assertNotIn("T002", kodlar)

            d._cari_tur_var.set("Tümü")
            d._cari_durum_var.set("Pasif")
            d._cari_kapsam_degisti()
            pasif = self._ara(d, "ortak")
            self.assertEqual([c.cari_kodu for c in pasif], ["M011"])
            indeks = 0
            d._cari_arama.sec(indeks)
            with get_session() as s:
                kart = s.get(Cari, pasif[0].id)
                self.assertFalse(kart.aktif)
                self.assertEqual(kart.cari_turu, "Müşteri")

            d._cari_temizle()
            d.cari_var.set("yazilan metin")
            self.assertIsNone(d._secili_cari_id)

            d._cari_tur_var.set("Tümü")
            d._cari_durum_var.set("Tümü")
            d._cari_kapsam_degisti()
            sonuclar = self._ara(d, "M002")
            self.assertEqual([c.cari_kodu for c in sonuclar], ["M002"])
            d._cari_arama.sec(0)
            d.satirlar.append(
                {
                    "hizmet_kodu": "HZM-NAK",
                    "hizmet_adi": "Nakliye",
                    "miktar": Decimal("1"),
                    "birim": "Adet",
                    "birim_fiyat": Decimal("100"),
                    "iskonto_orani": Decimal("0"),
                    "kdv_orani": Decimal("20"),
                }
            )
            d.kaydet()
            self.assertIsNotNone(d.result)
            self.assertEqual(d.result.fatura_turu, "GIDER")
            self.assertEqual(int(d.result.cari_id), self.ids["M002"])
            fatura_id = int(d.result.id)
        finally:
            try:
                d.destroy()
            except tk.TclError:
                pass

        with get_session() as s:
            kart = s.scalar(select(Cari).where(Cari.cari_kodu == "M002"))
            self.assertEqual(kart.cari_turu, "Müşteri")
            kopya = list(s.scalars(select(Cari).where(Cari.unvan == "Çelik Müşteri")).all())
            self.assertEqual(len(kopya), 1)
            hareket = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == d.result.fatura_no))
            self.assertEqual(int(hareket.cari_id), self.ids["M002"])
            self.assertLess(Decimal(str(hareket.satis_tutari)), 0)

        d2 = self._dialog(fatura_id=fatura_id)
        try:
            self.assertEqual(d2._secili_cari_id, self.ids["M002"])
            self.assertEqual(d2.cari_var.get(), "Çelik Müşteri")
            self.assertIn("M002", d2._cari_kod_lbl.cget("text"))
            self.assertIn("Müşteri", d2._cari_kod_lbl.cget("text"))
        finally:
            d2.destroy()


if __name__ == "__main__":
    unittest.main()
