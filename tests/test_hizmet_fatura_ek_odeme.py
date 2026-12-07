"""Hizmet alış ödemesi bu faturada kalır; eşit ikinci ödeme birincinin yerine geçmez."""

from __future__ import annotations

import sys
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from database.database import get_session
from database.finans_service import FinansService
from database.hizmet_faturasi_service import HizmetFaturasiService
from database.hizmet_service import HizmetService
from database.models.cari import Cari, CariIslem, CariKapatma, SatisHareketi
from tests.stok_test_ortami import StokOrtami

D = Decimal


class HizmetFaturaEkOdemeTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("hzm_ek_odeme")
        with get_session() as s:
            s.add(
                Cari(
                    cari_kodu="T046",
                    unvan="HACI UÇAR (DÜKKAN SAHİBİ)",
                    cari_turu="Tedarikçi",
                    aktif=True,
                )
            )
            s.commit()
            self.ted_id = s.scalar(select(Cari.id).where(Cari.cari_kodu == "T046"))
        HizmetService._schema_hazir = False
        HizmetService.ensure_schema()
        HizmetService.kaydet(
            {
                "hizmet_kodu": "KZ-T",
                "hizmet_adi": "Kira Giderleri",
                "hizmet_turu": "GIDER",
                "gider_sinifi": "ISLETME",
                "birim": "Adet",
                "alis_fiyati": D("40000"),
                "kdv_orani": 0,
                "aktif": True,
            }
        )
        FinansService.hesap_kaydet(
            {"hesap_adi": "TEST KASA EK", "hesap_turu": "KASA", "aktif": True}
        )
        self.kasa = "TEST KASA EK"

    def tearDown(self):
        self.ort.kapat()

    def _satir(self, fiyat):
        return [
            {
                "hizmet_kodu": "KZ-T",
                "hizmet_adi": "Kira",
                "miktar": D("1"),
                "birim": "Adet",
                "birim_fiyat": D(fiyat),
                "iskonto_orani": D("0"),
                "kdv_orani": D("0"),
            }
        ]

    def _kaydet(self, fiyat, odeme, *, gun_once=0, fatura_id=None):
        tarih = date.today() - timedelta(days=gun_once)
        veri = {
            "fatura_turu": "GIDER",
            "fatura_tarihi": tarih,
            "vade_tarihi": tarih,
            "cari_id": self.ted_id,
            "odeme_tutari": D(odeme),
        }
        if D(odeme) > 0:
            veri["odeme_sekli"] = "KASA ÖDEME"
            veri["odeme_hesabi"] = self.kasa
        return HizmetFaturasiService.kaydet(veri, self._satir(fiyat), fatura_id)

    def _sh(self, belge_no):
        with get_session() as s:
            return s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == belge_no))

    def test_odeme_eski_faturaya_gitmez_ve_ikinci_10000_ayri_kalir(self):
        eski = self._kaydet("40000", "0", gun_once=30)
        yeni = self._kaydet("40000", "10000")
        self.assertEqual(D(str(yeni.odeme_tutari)), D("10000.00"))
        self.assertEqual(yeni.durum, "AÇIK")
        self.assertEqual(D(str(self._sh(eski.fatura_no).kalan_acik_tutar)), D("-40000.00"))
        self.assertEqual(D(str(self._sh(yeni.fatura_no).kalan_acik_tutar)), D("-30000.00"))

        HizmetFaturasiService.ek_odeme(
            yeni.id,
            {
                "tarih": date.today(),
                "tutar": D("10000"),
                "odeme_sekli": "KASA ÖDEME",
                "hesap": self.kasa,
            },
        )
        guncel = HizmetFaturasiService.getir(yeni.id)
        self.assertEqual(D(str(guncel.odeme_tutari)), D("20000.00"))
        self.assertEqual(guncel.durum, "AÇIK")
        self.assertEqual(D(str(self._sh(yeni.fatura_no).kalan_acik_tutar)), D("-20000.00"))
        self.assertEqual(D(str(self._sh(eski.fatura_no).kalan_acik_tutar)), D("-40000.00"))

        with get_session() as s:
            odemeler = list(
                s.scalars(
                    select(CariIslem).where(
                        CariIslem.cari_id == self.ted_id,
                        CariIslem.islem_turu == "Ödeme",
                    )
                ).all()
            )
            tutarlar = sorted(D(str(o.borc)) for o in odemeler)
            self.assertEqual(tutarlar, [D("10000.00"), D("10000.00")])
            belgeler = {o.belge_no for o in odemeler}
            self.assertEqual(len(belgeler), 2)
            aktif = list(
                s.scalars(
                    select(CariKapatma).where(
                        CariKapatma.cari_id == self.ted_id,
                        CariKapatma.iptal.is_(False),
                    )
                ).all()
            )
            self.assertEqual(len(aktif), 2)
            self.assertTrue(all(k.hedef_belge_no == yeni.fatura_no for k in aktif))
            self.assertEqual(
                sum(D(str(k.tutar)) for k in aktif),
                D("20000.00"),
            )

        # Aynı başlıkla yeniden Kaydet ödemeyi silmez ve eski faturaya taşımaz.
        HizmetFaturasiService.kaydet(
            {
                "fatura_turu": "GIDER",
                "fatura_tarihi": date.today(),
                "vade_tarihi": date.today(),
                "cari_id": self.ted_id,
                "odeme_tutari": D("20000"),
                "odeme_sekli": "KASA ÖDEME",
                "odeme_hesabi": self.kasa,
            },
            self._satir("40000"),
            yeni.id,
        )
        with get_session() as s:
            adet = s.scalar(
                select(func.count())
                .select_from(CariIslem)
                .where(
                    CariIslem.cari_id == self.ted_id,
                    CariIslem.islem_turu == "Ödeme",
                )
            )
            self.assertEqual(adet, 2)
        self.assertEqual(D(str(self._sh(eski.fatura_no).kalan_acik_tutar)), D("-40000.00"))
        self.assertEqual(D(str(HizmetFaturasiService.getir(yeni.id).odeme_tutari)), D("20000.00"))

        # Yanlış faturaya düşmüş bağı düzelt; ikinci çağrı aynı kalsın.
        with get_session() as s:
            eski_sh = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == eski.fatura_no))
            yeni_sh = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == yeni.fatura_no))
            for kayit in s.scalars(
                select(CariKapatma).where(
                    CariKapatma.hedef_belge_no == yeni.fatura_no,
                    CariKapatma.iptal.is_(False),
                )
            ):
                kayit.hedef_hareket_id = eski_sh.id
                kayit.hedef_belge_no = eski.fatura_no
            eski_sh.kalan_acik_tutar = D("-20000.00")
            yeni_sh.kalan_acik_tutar = D("-40000.00")
            from database.models.hizmet_faturasi import HizmetFaturasi

            fat = s.get(HizmetFaturasi, yeni.id)
            fat.odeme_tutari = D("0")
            fat.durum = "AÇIK"
        HizmetFaturasiService.fzo_bagini_duzelt(yeni.id)
        self.assertEqual(D(str(self._sh(eski.fatura_no).kalan_acik_tutar)), D("-40000.00"))
        self.assertEqual(D(str(self._sh(yeni.fatura_no).kalan_acik_tutar)), D("-20000.00"))
        once = D(str(HizmetFaturasiService.getir(yeni.id).odeme_tutari))
        HizmetFaturasiService.fzo_bagini_duzelt(yeni.id)
        self.assertEqual(D(str(HizmetFaturasiService.getir(yeni.id).odeme_tutari)), once)
        self.assertEqual(once, D("20000.00"))

        from database.finans_service import FinansService as FS

        satirlar = FS.gider_evraklari_listele()
        satir = next(s for s in satirlar if s["belge_no"] == yeni.fatura_no)
        self.assertIn("HACI", satir["cari"].upper())
        self.assertTrue(satir["odeme_belge_no"])
        self.assertNotIn("hacı", satir["odeme_belge_no"].lower())
        self.assertEqual(D(str(satir["odenen"])), D("20000.00"))
        self.assertEqual(D(str(satir["kalan"])), D("20000.00"))
