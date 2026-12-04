"""Hizmet geliri ürün net satışı ve ürün brüt kârının dışındadır."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from database.gelir_tablosu_detay import bilesen_detay, gider_kaynaga_uyar, toplam_brut_kar_hesapla
from database.kar_maliyet_kurallari import HESAPLAMA_SURUM
from database.satis_kar_analiz_service import (
    VERIFIED_ZERO,
    KarAnalizFiltre,
    SatisKarAnalizService,
)


def _satir(fiyat, maliyet, *, hizmet=False, sinif=None, belge_id=1, belge_duzeltme=0, iskonto=0):
    satir = SimpleNamespace(
        miktar=Decimal("1"),
        birim_fiyat=Decimal(str(fiyat)),
        iskonto_orani=iskonto,
        iskonto_orani_2=0,
        iskonto_orani_3=0,
        urun_kodu="HZ" if hizmet else "URN",
        urun_adi="Hizmet" if hizmet else "Ürün",
        birim="Adet",
        birim_carpani=Decimal("1"),
        fifo_birim_maliyeti=maliyet,
        hizmet_satiri=hizmet,
        hizmet_id=9 if hizmet else None,
    )
    ek = {"hizmet_satiri": True, "kanal": "Hizmet Fatura"} if hizmet else {}
    if sinif:
        ek["maliyet_sinif"] = sinif
    return SatisKarAnalizService._satir_analiz(
        belge_turu="SATIS",
        belge_id=belge_id,
        belge_no="T-1",
        tarih=date(2026, 11, 15),
        cari=None,
        satir=satir,
        stok=None,
        depo="",
        alan="fifo_birim_maliyeti",
        yontem="FIFO",
        dusuk_esik=Decimal("10"),
        personel="",
        isaret=1,
        belge_duzeltme=Decimal(str(belge_duzeltme)),
        maliyet=(None if maliyet is None else Decimal(str(maliyet)), "test"),
        ek=ek,
    )


def _derle(*satirlar):
    filtre = KarAnalizFiltre(baslangic=date(2026, 11, 1), bitis=date(2026, 11, 30))
    return SatisKarAnalizService._derle(filtre, list(satirlar))


def test_surum_hizmeti_urun_disinda_tutar():
    assert HESAPLAMA_SURUM == "1.5"


def test_urun_kar_hizmet_ve_diger_gelir_ayri():
    """Ürün 200/120 → kâr 80. Hizmet 30 gerçek sıfır. Diğer gelir 10. Gider 20 → sonuç 100."""
    o = _derle(
        _satir(200, 120),
        _satir(30, 0, hizmet=True, sinif=VERIFIED_ZERO),
    ).ozet
    assert o["net_satis"] == Decimal("200.00")
    assert o["maliyet"] == Decimal("120.00")
    assert o["brut_kar"] == Decimal("80.00")
    assert o["hizmet_net"] == Decimal("30.00")
    assert o["hizmet_katki"] == Decimal("30.00")
    assert o["kar_marji"] == Decimal("40.00")
    birlesik = toplam_brut_kar_hesapla(
        brut_kar=o["brut_kar"],
        hizmet_katki=o["hizmet_katki"],
        banka_faiz=Decimal("10"),
        faaliyet=Decimal("20"),
        finansman=0,
    )
    assert birlesik["toplam_brut_kar"] == Decimal("120.00")
    assert birlesik["yonetim_sonucu"] == Decimal("100.00")


def test_hizmet_bilinen_sifir_ve_bulunamayan_ayri():
    bilinen = _derle(_satir(40, 15, hizmet=True)).ozet
    assert bilinen["net_satis"] == Decimal("0.00")
    assert bilinen["maliyet"] == Decimal("0.00")
    assert bilinen["hizmet_maliyet"] == Decimal("15.00")
    assert bilinen["hizmet_katki"] == Decimal("25.00")

    sifir = _derle(_satir(30, 0, hizmet=True, sinif=VERIFIED_ZERO)).ozet
    assert sifir["hizmet_katki"] == Decimal("30.00")
    assert sifir["hizmet_bulunamayan"] == Decimal("0.00")

    yok = _derle(_satir(30, None, hizmet=True)).ozet
    assert yok["hizmet_net"] == Decimal("30.00")
    assert yok["hizmet_katki"] == Decimal("0.00")
    assert yok["hizmet_bulunamayan"] == Decimal("30.00")
    assert yok["brut_kar"] == Decimal("0.00")


def test_urun_maliyeti_bulunamayan_kar_sayilmaz():
    o = _derle(_satir(50, None)).ozet
    assert o["net_satis"] == Decimal("50.00")
    assert o["brut_kar"] == Decimal("0.00")
    assert o["kar_eksik"] is True
    assert o["bulunamayan_net"] == Decimal("50.00")


def test_ayni_faturada_urun_ve_hizmet_bir_kez():
    urun = _satir(100, 40, belge_duzeltme=-10)
    hizmet = _satir(50, 0, hizmet=True, sinif=VERIFIED_ZERO, belge_duzeltme=-5)
    o = _derle(urun, hizmet).ozet
    assert urun.belge_id == hizmet.belge_id
    assert o["net_satis"] == Decimal("90.00")
    assert o["hizmet_net"] == Decimal("45.00")
    assert o["net_satis"] + o["hizmet_net"] == urun.net_satis + hizmet.net_satis


def test_grup_ve_alt_katki_bir_kez():
    satirlar = [
        {"ana_grup_kod": "ISLETME", "alt_grup_kod": "1", "sonuc_yeri": "O", "net": Decimal("600")},
        {"ana_grup_kod": "ISLETME", "alt_grup_kod": "2", "sonuc_yeri": "O", "net": Decimal("400")},
        {"ana_grup_kod": "FINANS_MALI", "alt_grup_kod": "3", "sonuc_yeri": "F", "net": Decimal("999")},
    ]
    grup = [s for s in satirlar if gider_kaynaga_uyar(s, "grup:ISLETME")]
    alt = [s for s in satirlar if gider_kaynaga_uyar(s, "alt:ISLETME:1")]
    finans = [s for s in satirlar if gider_kaynaga_uyar(s, "alt:FINANS_MALI:3")]
    assert sum(s["net"] for s in grup) == Decimal("1000")
    assert sum(s["net"] for s in alt) == Decimal("600")
    assert sum(s["net"] for s in finans) == Decimal("999")
    assert len(grup) == 2


def test_bilesen_eklenmeyen_geliri_toplama_katmaz():
    d = bilesen_detay(
        [
            {"ad": "Ürün", "tutar": Decimal("80"), "eklenen": True},
            {"ad": "Hizmet", "tutar": Decimal("30"), "eklenen": True},
            {"ad": "Banka", "tutar": Decimal("10"), "eklenen": True},
            {"ad": "Eksik", "tutar": Decimal("9"), "eklenen": False, "neden": "kesin değil"},
        ]
    )
    assert d["katki_toplam"] == Decimal("120.00")
