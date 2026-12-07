"""Alış fatura numarası: farklı tedarikçi serbest, aynı belge ikinci kez yazılmaz."""
from __future__ import annotations

import itertools
import sys
import threading
import unittest
from unittest.mock import patch
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from sqlalchemy import func, select  # noqa: E402

from database.alis_fatura_kimlik import alis_tekil, norm_tedarikci_no  # noqa: E402
from database.alis_faturasi_service import (  # noqa: E402
    AlisFaturasiService,
    MukerrerTedarikciFaturaHatasi,
)
from database.database import get_session  # noqa: E402
from database.models.alis_faturasi import AlisFaturasi  # noqa: E402
from database.models.cari import Cari  # noqa: E402
from stok_test_ortami import StokOrtami  # noqa: E402

GUN = date(2026, 12, 5)


def _satir(fiyat):
    return [{
        "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": Decimal("1"),
        "birim": "Adet", "birim_fiyat": Decimal(str(fiyat)), "iskonto_orani": Decimal("0"),
        "kdv_orani": Decimal("0"), "lot_no": "L1",
    }]


class AlisNumaraTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami(self._testMethodName[:18])

    def tearDown(self):
        self.o.kapat()

    def _cari(self, kod, unvan, vergi=None):
        with get_session() as s:
            s.add(Cari(
                cari_kodu=kod, unvan=unvan, cari_turu="Tedarikçi", aktif=True,
                vergi_numarasi=vergi,
            ))
        with get_session() as s:
            return int(s.scalar(select(Cari.id).where(Cari.cari_kodu == kod)))

    def _kaydet(self, cari_id, ted_no, fiyat, kaynak=None):
        veri = {
            "fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": cari_id,
            "depo": "ANA DEPO", "odeme_tutari": Decimal("0"),
            "tedarikci_fatura_no": ted_no,
        }
        if kaynak:
            veri["kaynak_kimlik"] = kaynak
        return AlisFaturasiService.kaydet(veri, _satir(fiyat))

    def test_norm_ayrac_ve_sifir_korunur(self):
        self.assertEqual(norm_tedarikci_no("  ab-1\u200b "), "ab-1")
        self.assertNotEqual(norm_tedarikci_no("AB-1"), norm_tedarikci_no("AB1"))
        self.assertNotEqual(norm_tedarikci_no("001"), norm_tedarikci_no("1"))

    def test_iki_tedarikci_ayni_numara_ayri_kayit(self):
        a = self._cari("T010", "Seval Deneme")
        b = self._cari("T011", "Birr Deneme")
        f1 = self._kaydet(a, "AF-100", "5722.08")
        f2 = self._kaydet(b, "AF-100", "99373.73")
        self.assertNotEqual(f1.id, f2.id)
        with get_session() as s:
            n = s.scalar(select(func.count()).select_from(AlisFaturasi).where(
                AlisFaturasi.tedarikci_fatura_no == "AF-100"
            ))
        self.assertEqual(int(n), 2)
        self.assertEqual(
            Decimal(str(f1.tl_genel_toplam)) + Decimal(str(f2.tl_genel_toplam)),
            Decimal("105095.81"),
        )

    def test_ayni_tedarikci_ikinci_kayit_yok(self):
        f1 = self._kaydet(self.o.ted_id, "AF-100", "100")
        with self.assertRaises(MukerrerTedarikciFaturaHatasi) as ctx:
            self._kaydet(self.o.ted_id, " af-100 ", "250")
        self.assertEqual(ctx.exception.fatura_id, int(f1.id))
        self.assertIn("Yeni kayıt oluşturulmadı", str(ctx.exception))
        with get_session() as s:
            n = s.scalar(select(func.count()).select_from(AlisFaturasi))
        self.assertEqual(int(n), 1)

    def test_kendi_numarasiyla_duzenlenir_baskasiyla_cakismaz(self):
        f1 = self._kaydet(self.o.ted_id, "AF-1", "100")
        f2 = self._kaydet(self.o.ted_id, "AF-2", "80")
        guncel = AlisFaturasiService.kaydet(
            {
                "fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": self.o.ted_id,
                "depo": "ANA DEPO", "odeme_tutari": Decimal("0"),
                "tedarikci_fatura_no": "AF-1", "row_version": f1.row_version,
            },
            _satir("110"),
            fatura_id=f1.id,
        )
        self.assertEqual(int(guncel.id), int(f1.id))
        with self.assertRaises(MukerrerTedarikciFaturaHatasi) as ctx:
            AlisFaturasiService.kaydet(
                {
                    "fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": self.o.ted_id,
                    "depo": "ANA DEPO", "odeme_tutari": Decimal("0"),
                    "tedarikci_fatura_no": "AF-2", "row_version": guncel.row_version,
                },
                _satir("110"),
                fatura_id=f1.id,
            )
        self.assertEqual(ctx.exception.fatura_id, int(f2.id))

    def test_ayni_vkn_ikinci_kart_gecemez_ayni_ad_gecer(self):
        a = self._cari("T020", "Aynı Ad", vergi="1234567890")
        b = self._cari("T021", "Aynı Ad", vergi="1234567890")
        c = self._cari("T022", "Aynı Ad", vergi="9999999999")
        self._kaydet(a, "ORTAK-1", "40")
        with self.assertRaises(MukerrerTedarikciFaturaHatasi):
            self._kaydet(b, "ORTAK-1", "40")
        self._kaydet(c, "ORTAK-1", "40")

    def test_kaynak_kimlik_yanlis_caride_de_ikinci_kez_yazilmaz(self):
        a = self._cari("T030", "Kart A")
        b = self._cari("T031", "Kart B")
        ilk = self._kaydet(a, "X-1", "15", kaynak="ETTN-1")
        with self.assertRaises(MukerrerTedarikciFaturaHatasi) as ctx:
            self._kaydet(b, "X-2", "15", kaynak="ETTN-1")
        self.assertEqual(ctx.exception.fatura_id, int(ilk.id))

    def test_ayni_anda_yalniz_bir_kayit(self):
        self._kaydet(self.o.ted_id, "ON-HAZIR", "1")
        hazir = threading.Barrier(2)
        sonuc = []

        def calis(lot):
            hazir.wait()
            try:
                veri = {
                    "fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": self.o.ted_id,
                    "depo": "ANA DEPO", "odeme_tutari": Decimal("0"),
                    "tedarikci_fatura_no": "YARIS-1",
                }
                satir = _satir("10")
                satir[0]["lot_no"] = lot
                f = AlisFaturasiService.kaydet(veri, satir)
                sonuc.append(("ok", int(f.id)))
            except MukerrerTedarikciFaturaHatasi as hata:
                sonuc.append(("mukerrer", hata.fatura_id))

        t1 = threading.Thread(target=calis, args=("LY1",))
        t2 = threading.Thread(target=calis, args=("LY2",))

        nolar = (f"ARAY-Y{i}" for i in itertools.count(1))

        def ayir(_session):
            return next(nolar)

        with patch.object(AlisFaturasiService, "fatura_no_ayir", staticmethod(ayir)):
            t1.start()
            t2.start()
            t1.join()
            t2.join()
        self.assertEqual(len(sonuc), 2)
        self.assertEqual(sum(1 for tur, _ in sonuc if tur == "ok"), 1)
        with get_session() as s:
            n = s.scalar(select(func.count()).select_from(AlisFaturasi).where(
                AlisFaturasi.tedarikci_fatura_no == "YARIS-1"
            ))
            self.assertEqual(int(n), 1)
            self.assertIsNone(alis_tekil(s, "olmayan"))

    def test_belirsiz_ic_numara_ilk_kaydi_secmez(self):
        with get_session() as s:
            self.assertIsNone(alis_tekil(s, ""))
