"""Hizmet satışının net satış / brüt kâra maliyetsiz dahil edilmesi."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from database.kar_maliyet_kurallari import HESAPLAMA_SURUM
from database.satis_kar_analiz_service import (
    VERIFIED_ZERO,
    KarAnalizFiltre,
    SatisKarAnalizService,
)


def test_hesaplama_surum_hizmet_dahil():
    assert HESAPLAMA_SURUM >= "1.3"


def test_hizmet_satir_analiz_maliyet_sifir_kar_esit_net():
    satir = SimpleNamespace(
        miktar=Decimal("1"),
        birim_fiyat=Decimal("1000"),
        iskonto_orani=0,
        iskonto_orani_2=0,
        iskonto_orani_3=0,
        urun_kodu="HZ001",
        urun_adi="Montaj",
        birim="Saat",
        birim_carpani=Decimal("1"),
        fifo_birim_maliyeti=0,
        hizmet_satiri=True,
    )
    a = SatisKarAnalizService._satir_analiz(
        belge_turu="SATIS",
        belge_id=1,
        belge_no="HSG-T",
        tarih=date(2026, 11, 26),
        cari=None,
        satir=satir,
        stok=None,
        depo="",
        alan="fifo_birim_maliyeti",
        yontem="FIFO",
        dusuk_esik=Decimal("10"),
        personel="",
        isaret=1,
        maliyet=(Decimal("0"), "hizmet"),
        ek={"hizmet_satiri": True, "maliyet_sinif": VERIFIED_ZERO, "kanal": "Hizmet Fatura"},
    )
    assert a.net_satis == Decimal("1000.00")
    assert a.toplam_maliyet == Decimal("0.00")
    assert a.brut_kar == Decimal("1000.00")
    assert a.maliyet_kodu is None or a.maliyet_kodu == VERIFIED_ZERO


def test_hizmet_iskonto_sonrasi_net():
    satir = SimpleNamespace(
        miktar=Decimal("1"),
        birim_fiyat=Decimal("1000"),
        iskonto_orani=10,
        iskonto_orani_2=0,
        iskonto_orani_3=0,
        urun_kodu="HZ001",
        urun_adi="Montaj",
        birim="Adet",
        birim_carpani=Decimal("1"),
        fifo_birim_maliyeti=None,
        hizmet_satiri=True,
    )
    a = SatisKarAnalizService._satir_analiz(
        belge_turu="SATIS",
        belge_id=1,
        belge_no="HSG-T2",
        tarih=date(2026, 11, 26),
        cari=None,
        satir=satir,
        stok=None,
        depo="",
        alan="fifo_birim_maliyeti",
        yontem="FIFO",
        dusuk_esik=Decimal("10"),
        personel="",
        isaret=1,
        maliyet=(None, "hizmet"),
        ek={"hizmet_satiri": True},
    )
    assert a.net_satis == Decimal("900.00")
    assert a.maliyet_kodu == "MISSING_COST"
    assert a.brut_kar is None
    assert a.kapsam == "hizmet"
