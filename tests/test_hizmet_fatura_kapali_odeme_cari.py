"""Hizmet alış peşin ödeme: birim fiyat None güvenli + FZO cari yansıma."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from database.cari_service import CariService
from database.database import get_session
from database.finans_service import FinansService
from database.hizmet_faturasi_service import HizmetFaturasiService
from database.models.cari import CariIslem, SatisHareketi
from database.satis_siparisi_service import decimal
from tests.stok_test_ortami import StokOrtami

D = Decimal


class HizmetKapaliOdemeCariTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("hf_kapali_odeme")
        from database.hizmet_service import HizmetService
        from database.models.cari import Cari
        from database.models.finans import FinansHesabi

        HizmetService._schema_hazir = False
        HizmetService.ensure_schema()
        HizmetService.kaydet(
            {
                "hizmet_kodu": "HZ-KAP",
                "hizmet_adi": "Kapalı test",
                "hizmet_turu": "GIDER",
                "gider_sinifi": "ISLETME",
                "birim": "Adet",
                "alis_fiyati": D("1485"),
                "kdv_orani": 0,
                "aktif": True,
            }
        )
        with get_session() as s:
            s.add(Cari(cari_kodu="T-KAP", unvan="Ted Kapalı", cari_turu="Tedarikçi", aktif=True))
            if not s.scalar(select(FinansHesabi).where(FinansHesabi.hesap_adi == "Test Kasa KAP")):
                s.add(
                    FinansHesabi(
                        hesap_adi="Test Kasa KAP",
                        hesap_turu="KASA",
                        acilis_bakiyesi=D("100000"),
                        aktif=True,
                        para_birimi="TRY",
                    )
                )
            s.commit()
            self.ted_id = s.scalar(select(Cari.id).where(Cari.cari_kodu == "T-KAP"))

    def tearDown(self):
        self.ort.kapat()

    def test_decimal_tl_eki_ve_none(self):
        self.assertEqual(decimal("1.485,00 TL", "Birim fiyat"), D("1485.00"))
        self.assertEqual(decimal("0,50", "Birim fiyat"), D("0.50"))
        with self.assertRaises(ValueError):
            decimal(None, "Birim fiyat")
        with self.assertRaises(ValueError):
            decimal("", "Birim fiyat")

    def test_none_doviz_alanli_kayit_ve_odeme(self):
        satir = {
            "hizmet_kodu": "HZ-KAP",
            "hizmet_adi": "Kapalı test",
            "miktar": D("1"),
            "birim": "Adet",
            "birim_fiyat": D("1485"),
            "birim_fiyat_doviz": None,  # _faturayi_doldur ile aynı
            "iskonto_orani": D("0"),
            "kdv_orani": D("0"),
        }
        f = HizmetFaturasiService.kaydet(
            {
                "fatura_turu": "GIDER",
                "fatura_tarihi": date.today(),
                "vade_tarihi": date.today(),
                "cari_id": self.ted_id,
                "odeme_tutari": D("0"),
            },
            [satir],
        )
        # Yeniden kaydet (ödemesiz) — None doviz patlamamalı
        f2 = HizmetFaturasiService.kaydet(
            {
                "fatura_turu": "GIDER",
                "fatura_tarihi": date.today(),
                "vade_tarihi": date.today(),
                "cari_id": self.ted_id,
                "odeme_tutari": D("0"),
            },
            [satir],
            fatura_id=f.id,
        )
        self.assertEqual(f2.fatura_no, f.fatura_no)

        f3 = HizmetFaturasiService.kaydet(
            {
                "fatura_turu": "GIDER",
                "fatura_tarihi": date.today(),
                "vade_tarihi": date.today(),
                "cari_id": self.ted_id,
                "odeme_tutari": D("1485"),
                "odeme_sekli": "KASA ÖDEME",
                "odeme_hesabi": "Test Kasa KAP",
            },
            [satir],
            fatura_id=f.id,
        )
        self.assertEqual(f3.durum, "KAPALI")
        fzo = FinansService.fatura_odeme_cari_belge_no(f3.fatura_no)
        with get_session() as s:
            ci = s.scalar(select(CariIslem).where(CariIslem.belge_no == fzo))
            self.assertIsNotNone(ci)
            self.assertEqual(D(str(ci.borc)), D("1485.00"))
            sh = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == f3.fatura_no))
            self.assertEqual(D(str(sh.kalan_acik_tutar)), D("0.00"))
        metrik = CariService.kart_ozet_metrikleri(self.ted_id)
        self.assertEqual(D(str(metrik["bakiye"])), D("0.00"))

        bil = HizmetFaturasiService.kapatan_odemeleri(f3.id)
        self.assertEqual(D(str(bil["kalan"])), D("0"))
        self.assertEqual(D(str(bil["kapanan"])), D("1485.00"))
        # FZO + FATURA_ICI çift sayılmamalı
        self.assertEqual(D(str(bil["kapanan"])), sum((D(str(x["pay"])) for x in bil["satirlar"]), D("0")))


if __name__ == "__main__":
    unittest.main()
