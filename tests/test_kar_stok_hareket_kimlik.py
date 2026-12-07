"""Kâr satırı stok kimliğini taşır; doğrulanmış sıfır açılışı engellemez."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from database.satis_kar_analiz_service import VERIFIED_ZERO, SatisKarAnalizService


def test_dogrulanmis_sifir_stok_kimligini_tutar():
    stok = SimpleNamespace(id=42, marka="", rapor_grubu="", birim="Adet", kart_turu="stok")
    satir = SimpleNamespace(
        miktar=1,
        birim_fiyat=10,
        iskonto_orani=0,
        iskonto_orani_2=0,
        iskonto_orani_3=0,
        urun_kodu="ESC",
        urun_adi="Çerçeve",
        birim="Adet",
        birim_carpani=Decimal("1"),
    )
    sonuc = SatisKarAnalizService._satir_analiz(
        belge_turu="SATIS",
        belge_id=1,
        belge_no="RAY-00857",
        tarih=date(2026, 12, 2),
        cari=None,
        satir=satir,
        stok=stok,
        depo="",
        alan="fifo_birim_maliyeti",
        yontem="FIFO",
        dusuk_esik=Decimal("5"),
        personel="",
        isaret=1,
        maliyet=(0, "doğrulandı"),
        ek={"maliyet_sinif": VERIFIED_ZERO},
    )
    assert sonuc.stok_id == 42
    assert sonuc.maliyet_kodu == VERIFIED_ZERO
    assert sonuc.belge_no == "RAY-00857"
