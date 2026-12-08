"""Stok ve demirbaş raporu: sınıflama ve miktar kimliği. Geçici veritabanı."""

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from database.database import get_session
from database.models.stok import Depo, StokHareketi, StokKarti
from database.stok_demirbas_rapor_service import rapor
from entegrasyon.evobulut_client import _stokjq_satir_map
from entegrasyon.stok_import import _kart_turu
from tests.stok_test_ortami import StokOrtami


def _hareket(stok_id, depo_id, tur, miktar, tarih):
    with get_session() as s:
        s.add(StokHareketi(
            tarih=tarih, hareket_turu=tur, belge_no="D-1", stok_id=stok_id, depo_id=depo_id,
            miktar=Decimal(str(miktar)), birim_maliyet=Decimal("10"),
        ))


def test_demirbas_ticariden_ayrilir_ve_miktar_uydurulmaz():
    ort = StokOrtami("demirbas")
    try:
        dmr = ort.urun_ekle("DMR1", "Demirbaş masa", kart_turu="Demirbaş")
        kod2 = ort.urun_ekle("DMR2", "Vida", kart_turu="Ticari Mal", muhasebe_stok_kodu="255")
        adi = ort.urun_ekle("VIDA", "demirbaş görünümlü vida", kart_turu="Ticari Mal")
        with get_session() as s:
            depo = s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO"))
        _hareket(dmr, depo, "GİRİŞ", 2, date(2026, 1, 5))
        _hareket(dmr, depo, "ÇIKIŞ", 1, date(2026, 2, 1))
        with get_session() as s:
            once = s.scalar(select(func.count(StokHareketi.id)))
        sonuc = rapor(kapsam="demirbas")
        kodlar = {r["kod"] for r in sonuc["satirlar"]}
        assert kodlar == {"DMR1", "DMR2"}
        assert adi
        satir = next(r for r in sonuc["satirlar"] if r["kod"] == "DMR1")
        assert satir["devir"] + satir["giris"] - satir["cikis"] == satir["kalan"]
        assert satir["kalan"] == Decimal("1.0000")
        bos = next(r for r in sonuc["satirlar"] if r["kod"] == "DMR2")
        assert bos["kalan"] == 0
        ticari = rapor(kapsam="ticari")
        assert "DMR1" not in {r["kod"] for r in ticari["satirlar"]}
        assert "VIDA" in {r["kod"] for r in ticari["satirlar"]}
        tumu = rapor(kapsam="tumu")
        assert tumu["toplam"]["kart"]["Demirbaş"] == 2
        assert tumu["toplam"]["kart"]["Ticari stok"] >= 1
        with get_session() as s:
            assert s.scalar(select(func.count(StokHareketi.id))) == once
            assert s.scalar(select(func.count(StokKarti.id))) == 4
    finally:
        ort.kapat()


def test_bakiye_tarihi_devir_ayirir():
    ort = StokOrtami("demirbas_tarih")
    try:
        dmr = ort.urun_ekle("DMR1", "Demirbaş", kart_turu="Demirbaş")
        with get_session() as s:
            depo = s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO"))
        _hareket(dmr, depo, "GİRİŞ", 5, date(2026, 1, 1))
        _hareket(dmr, depo, "ÇIKIŞ", 1, date(2026, 3, 1))
        satir = rapor(kapsam="demirbas", bakiye_tarihi=date(2026, 3, 1))["satirlar"][0]
        assert (satir["devir"], satir["giris"], satir["cikis"], satir["kalan"]) == (
            Decimal("5.0000"), Decimal("0.0000"), Decimal("1.0000"), Decimal("4.0000"),
        )
    finally:
        ort.kapat()


def test_stokjq_tur_adi_demirbas_olur_malzeme_ticari_kalir():
    dem = _stokjq_satir_map(
        {"G.a_id": "1", "G.a_kod": "D1", "G.a_adi": "Tabela", "G.a_tur": "1",
         "stktur.a_adi": "DEMİRBAŞ", "SG.a_adi": "Demirbaş", "G.a_pasif": "15"},
        kos="pasif^x^15|",
    )
    assert _kart_turu(dem["a_kart_tur"]) == "Demirbaş"
    assert dem["a_rapor_grup_adi"] == "Demirbaş"
    mal = _stokjq_satir_map(
        {"G.a_kod": "V1", "G.a_tur": "1", "stktur.a_adi": "MALZEME", "SG.a_adi": "VİDA GRUBU"},
        kos="pasif^x^14|",
    )
    assert _kart_turu(mal["a_kart_tur"]) == "Ticari Mal"
