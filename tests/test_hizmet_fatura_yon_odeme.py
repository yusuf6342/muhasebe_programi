"""Hizmet fatura cari yönü, kalan ödeme ve hesap filtresi."""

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

from database.cari_bakiye_service import _satis_hareketi_borc_alacak
from database.cari_service import CariService
from database.database import get_session
from database.finans_service import FinansService
from database.hizmet_faturasi_service import (
    HizmetFaturasiService,
    odeme_sekli_hesap_uygun_mu,
)
from database.hizmet_service import HizmetService
from database.models.cari import Cari, SatisHareketi
from tests.stok_test_ortami import StokOrtami

import hizmet_fatura_ui
from hizmet_fatura_ui import HizmetOdemeDialog


D = Decimal


class HizmetFaturaYonOdemeTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("hzm_yon")
        with get_session() as s:
            s.add(Cari(cari_kodu="T090", unvan="Hizmet Ted", cari_turu="Tedarikçi", aktif=True))
            s.add(Cari(cari_kodu="M090", unvan="Hizmet Mus", cari_turu="Müşteri", aktif=True))
            s.commit()
            self.ted_id = s.scalar(select(Cari.id).where(Cari.cari_kodu == "T090"))
            self.mus_id = s.scalar(select(Cari.id).where(Cari.cari_kodu == "M090"))
        HizmetService._schema_hazir = False
        HizmetService.ensure_schema()
        HizmetService.kaydet(
            {
                "hizmet_kodu": "HZM-G",
                "hizmet_adi": "Gider Hizmet",
                "hizmet_turu": "GIDER",
                "gider_sinifi": "ISLETME",
                "birim": "Adet",
                "alis_fiyati": D("100"),
                "kdv_orani": 0,
                "aktif": True,
            }
        )
        HizmetService.kaydet(
            {
                "hizmet_kodu": "HZM-S",
                "hizmet_adi": "Gelir Hizmet",
                "hizmet_turu": "GELIR",
                "birim": "Adet",
                "satis_fiyati": D("100"),
                "kdv_orani": 0,
                "aktif": True,
            }
        )
        from database.models.finans import BankaKarti, FinansHesabi

        try:
            FinansService.hesap_kaydet(
                {"hesap_adi": "TEST KASA HZM", "hesap_turu": "KASA", "aktif": True}
            )
        except Exception:
            pass
        # Ödeme filtresi: kasa + iki bankanın mevduat/KMH + KK hesapları
        with get_session() as s:
            b1 = BankaKarti(banka_adi="Test Bank A", aktif=True)
            b2 = BankaKarti(banka_adi="Test Bank B", aktif=True)
            s.add_all([b1, b2])
            s.flush()
            s.add_all(
                [
                    FinansHesabi(
                        hesap_adi="Test Bank A — MEVDUAT",
                        hesap_turu="BANKA",
                        alt_hesap_turu="MEVDUAT",
                        banka_karti_id=b1.id,
                        aktif=True,
                    ),
                    FinansHesabi(
                        hesap_adi="Test Bank A — KMH",
                        hesap_turu="BANKA",
                        alt_hesap_turu="KMH",
                        banka_karti_id=b1.id,
                        aktif=True,
                    ),
                    FinansHesabi(
                        hesap_adi="Test Bank A — POS",
                        hesap_turu="BANKA",
                        alt_hesap_turu="POS",
                        banka_karti_id=b1.id,
                        aktif=True,
                    ),
                    FinansHesabi(
                        hesap_adi="Test Bank A — Kredi Kartı",
                        hesap_turu="KREDİ KARTI",
                        alt_hesap_turu="KREDI_KARTI",
                        banka_karti_id=b1.id,
                        aktif=True,
                    ),
                    FinansHesabi(
                        hesap_adi="Test Bank B — MEVDUAT",
                        hesap_turu="BANKA",
                        alt_hesap_turu="MEVDUAT",
                        banka_karti_id=b2.id,
                        aktif=True,
                    ),
                    FinansHesabi(
                        hesap_adi="Test Bank B — Kredi Kartı",
                        hesap_turu="KREDİ KARTI",
                        alt_hesap_turu="KREDI_KARTI",
                        banka_karti_id=b2.id,
                        aktif=True,
                    ),
                ]
            )
            s.commit()

    def tearDown(self):
        self.ort.kapat()

    def _satir(self, kod, fiyat="390"):
        return [
            {
                "hizmet_kodu": kod,
                "hizmet_adi": "x",
                "miktar": D("1"),
                "birim": "Adet",
                "birim_fiyat": D(fiyat),
                "iskonto_orani": D("0"),
                "kdv_orani": D("0"),
            }
        ]

    def test_gider_fatura_tedarikci_alacak_ve_etiket(self):
        f = HizmetFaturasiService.kaydet(
            {
                "fatura_turu": "GIDER",
                "fatura_tarihi": date.today(),
                "vade_tarihi": date.today(),
                "cari_id": self.ted_id,
                "odeme_tutari": D("0"),
            },
            self._satir("HZM-G", "390"),
        )
        with get_session() as s:
            sh = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == f.fatura_no))
            self.assertEqual(D(str(sh.satis_tutari)), D("-390.00"))
            self.assertEqual(D(str(sh.kalan_acik_tutar)), D("-390.00"))
            borc, alacak = _satis_hareketi_borc_alacak(sh.satis_tutari, sh.kalan_acik_tutar)
            self.assertEqual(borc, D("0"))
            self.assertEqual(alacak, D("390.00"))
            tur_map = CariService._defter_belge_tur_haritasi(s, {f.fatura_no})
            self.assertEqual(tur_map.get(f.fatura_no), "Hizmet Alış")

    def test_gider_tam_odeme_kabul_ikinci_red(self):
        kasa = next(
            (h.hesap_adi for h in FinansService.odeme_hesaplari("KASA ÖDEME") if h.aktif),
            None,
        )
        self.assertTrue(kasa)
        f = HizmetFaturasiService.kaydet(
            {
                "fatura_turu": "GIDER",
                "fatura_tarihi": date.today(),
                "vade_tarihi": date.today(),
                "cari_id": self.ted_id,
                "odeme_tutari": D("390"),
                "odeme_sekli": "KASA ÖDEME",
                "odeme_hesabi": kasa,
            },
            self._satir("HZM-G", "390"),
        )
        self.assertEqual(f.durum, "KAPALI")
        with get_session() as s:
            sh = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == f.fatura_no))
            self.assertEqual(D(str(sh.satis_tutari)), D("-390.00"))
            self.assertEqual(D(str(sh.kalan_acik_tutar)), D("0.00"))
        with self.assertRaises(ValueError):
            HizmetFaturasiService.kaydet(
                {
                    "fatura_turu": "GIDER",
                    "fatura_tarihi": date.today(),
                    "vade_tarihi": date.today(),
                    "cari_id": self.ted_id,
                    "odeme_tutari": D("390.01"),
                    "odeme_sekli": "KASA ÖDEME",
                    "odeme_hesabi": kasa,
                },
                self._satir("HZM-G", "390"),
            )

    def test_kismi_odeme_240_kabul_240_01_red(self):
        kasa = next(
            (h.hesap_adi for h in FinansService.odeme_hesaplari("KASA ÖDEME") if h.aktif),
            None,
        )
        # Önce 150 ödenmiş gibi: kalan 240
        f = HizmetFaturasiService.kaydet(
            {
                "fatura_turu": "GIDER",
                "fatura_tarihi": date.today(),
                "vade_tarihi": date.today(),
                "cari_id": self.ted_id,
                "odeme_tutari": D("150"),
                "odeme_sekli": "KASA ÖDEME",
                "odeme_hesabi": kasa,
            },
            self._satir("HZM-G", "390"),
        )
        self.assertEqual(f.durum, "AÇIK")
        with get_session() as s:
            sh = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == f.fatura_no))
            self.assertEqual(D(str(sh.kalan_acik_tutar)), D("-240.00"))
        # Düzenlemede kalanı kapatan 390 (150+240) kabul
        f2 = HizmetFaturasiService.kaydet(
            {
                "fatura_turu": "GIDER",
                "fatura_tarihi": date.today(),
                "vade_tarihi": date.today(),
                "cari_id": self.ted_id,
                "odeme_tutari": D("390"),
                "odeme_sekli": "KASA ÖDEME",
                "odeme_hesabi": kasa,
            },
            self._satir("HZM-G", "390"),
            fatura_id=f.id,
        )
        self.assertEqual(f2.durum, "KAPALI")
        with self.assertRaises(ValueError):
            HizmetFaturasiService.kaydet(
                {
                    "fatura_turu": "GIDER",
                    "fatura_tarihi": date.today(),
                    "vade_tarihi": date.today(),
                    "cari_id": self.ted_id,
                    "odeme_tutari": D("390.01"),
                    "odeme_sekli": "KASA ÖDEME",
                    "odeme_hesabi": kasa,
                },
                self._satir("HZM-G", "390"),
            )

    def test_gelir_fatura_musteri_borc(self):
        f = HizmetFaturasiService.kaydet(
            {
                "fatura_turu": "GELIR",
                "fatura_tarihi": date.today(),
                "vade_tarihi": date.today(),
                "cari_id": self.mus_id,
                "odeme_tutari": D("0"),
            },
            self._satir("HZM-S", "390"),
        )
        with get_session() as s:
            sh = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == f.fatura_no))
            self.assertEqual(D(str(sh.satis_tutari)), D("390.00"))
            borc, alacak = _satis_hareketi_borc_alacak(sh.satis_tutari, sh.kalan_acik_tutar)
            self.assertEqual(borc, D("390.00"))
            self.assertEqual(alacak, D("0"))
            tur_map = CariService._defter_belge_tur_haritasi(s, {f.fatura_no})
            self.assertEqual(tur_map.get(f.fatura_no), "Hizmet Satış")

    def test_odeme_sekli_hesap_filtresi(self):
        kasa = next(
            (h.hesap_adi for h in FinansService.odeme_hesaplari("KASA ÖDEME") if h.aktif),
            None,
        )
        self.assertIsNone(odeme_sekli_hesap_uygun_mu("KASA ÖDEME", kasa, gelir_mi=False))
        self.assertIsNotNone(
            odeme_sekli_hesap_uygun_mu("KASA ÖDEME", "OLMAYAN HESAP", gelir_mi=False)
        )
        # Havale hesabını kasaya yazma
        for h in FinansService.odeme_hesaplari("GÖNDERİLEN HAVALE"):
            self.assertIsNotNone(
                odeme_sekli_hesap_uygun_mu("KASA ÖDEME", h.hesap_adi, gelir_mi=False)
            )
            break
        # Türkçe Ö: kredi kartı listesi boş kalmamalı; POS karışmamalı
        self.assertEqual(
            FinansService.odeme_sekil_turu("KREDİ KARTIYLA ÖDEME", gelir_mi=False), "KART"
        )
        kk = list(FinansService.odeme_hesaplari("KREDİ KARTIYLA ÖDEME"))
        self.assertTrue(kk, "Kredi kartı hesapları listelenmeli")
        for h in kk:
            self.assertEqual((h.alt_hesap_turu or "").upper(), "KREDI_KARTI")
            self.assertNotEqual((h.alt_hesap_turu or "").upper(), "POS")
        self.assertIsNone(
            odeme_sekli_hesap_uygun_mu("KREDİ KARTIYLA ÖDEME", kk[0].hesap_adi, gelir_mi=False)
        )
        # POS tahsilat hesabı ödeme KK listesinde olmamalı
        for h in FinansService.tahsilat_hesaplari("KREDİ KARTIYLA TAHSİLAT"):
            self.assertIsNotNone(
                odeme_sekli_hesap_uygun_mu("KREDİ KARTIYLA ÖDEME", h.hesap_adi, gelir_mi=False)
            )
            break

    def test_ui_sekil_degisince_hesap_listesi(self):
        try:
            root = tk.Tk()
        except tk.TclError as hata:
            self.skipTest(str(hata))
        root.withdraw()
        mesajlar = []
        yamalar = [
            patch.object(
                hizmet_fatura_ui.messagebox,
                ad,
                side_effect=lambda *a, **k: mesajlar.append(a),
            )
            for ad in ("showerror", "showinfo", "showwarning", "askyesno")
        ]
        for y in yamalar:
            y.start()
        try:
            d = HizmetOdemeDialog(root, gelir_mi=False, max_tutar=D("390.00"))
            d.update_idletasks()
            d.girdiler["odeme_sekli"].set("KASA ÖDEME")
            d._sekil_degisti()
            self.assertEqual(d._hesap_etiket.cget("text"), "Kasa")
            for ad in d._hesap_secenekleri:
                h = next(x for x in FinansService.hesaplar() if x.hesap_adi == ad)
                self.assertEqual((h.hesap_turu or "").upper(), "KASA")
            d.girdiler["odeme_sekli"].set("GÖNDERİLEN HAVALE")
            d._sekil_degisti()
            self.assertEqual(d._hesap_etiket.cget("text"), "Banka Hesabı")
            for ad in d._hesap_secenekleri:
                h = next(x for x in FinansService.hesaplar() if x.hesap_adi == ad)
                from database.models.finans import mevduat_kmh_turu_mu

                self.assertTrue(mevduat_kmh_turu_mu(h.alt_hesap_turu))
            d.girdiler["odeme_sekli"].set("KREDİ KARTIYLA ÖDEME")
            d._sekil_degisti()
            self.assertEqual(d._hesap_etiket.cget("text"), "Kredi Kartı")
            self.assertTrue(d._hesap_secenekleri)
            self.assertFalse(d._uyari_lbl.cget("text"))
            bankalar = set()
            for ad in d._hesap_secenekleri:
                h = next(x for x in FinansService.hesaplar() if x.hesap_adi == ad)
                self.assertEqual((h.alt_hesap_turu or "").upper(), "KREDI_KARTI")
                self.assertIn(ad, d._hesap_id_map)
                if h.banka_karti_id:
                    bankalar.add(int(h.banka_karti_id))
            self.assertGreaterEqual(len(bankalar), 2, "En az iki bankanın KK hesabı görünmeli")
            d.destroy()
        finally:
            for y in yamalar:
                y.stop()
            root.destroy()


if __name__ == "__main__":
    unittest.main()
