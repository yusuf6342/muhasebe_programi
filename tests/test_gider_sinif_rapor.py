"""Gider raporu karttaki gider sınıfını kullanır. Canlı veriye yazmaz."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from database.gider_rapor_service import GiderRaporService


def _kart(kod, sinif, ad, kid, *, rapor="POS", yer=""):
    return SimpleNamespace(
        id=kid,
        hizmet_kodu=kod,
        hizmet_adi=ad,
        gider_sinifi=sinif,
        rapor_ana_grup=rapor,
        rapor_alt_grup="ESKI",
        sonuc_yeri=yer,
        maliyet_davranisi="",
        duzenlilik="",
        aktif=False,
    )


def _satir(kart, net, kaynak="hizmet_fatura", kaynak_id=1):
    sinif = GiderRaporService.kart_siniflandirma(kart)
    return {"kaynak": kaynak, "kaynak_id": kaynak_id, "net": Decimal(str(net)), **sinif}


def test_kod_oneki_sinifi_ezmez():
    personel = _kart("FMZ-00004", "PERSONEL", "SGK", 4, rapor="ISLETME")
    finans = _kart("IGZ-00012", "FINANS_MALI", "POS bakım", 12, rapor="POS")
    arac = _kart("IGZ-00016", "ARAC", "MTV", 16, rapor="ISLETME")
    assert GiderRaporService.kart_siniflandirma(personel)["ana_grup_kod"] == "PERSONEL"
    assert GiderRaporService.kart_siniflandirma(finans)["ana_grup_kod"] == "FINANS_MALI"
    assert GiderRaporService.kart_siniflandirma(finans)["sonuc_yeri"] == "F"
    assert GiderRaporService.kart_siniflandirma(arac)["ana_grup_kod"] == "ARAC"
    assert GiderRaporService.kart_siniflandirma(arac)["alt_grup_kod"] == "16"


def test_sinif_toplami_ve_tasima_sonucu_degistirmez():
    isletme = _kart("IGZ-1", "ISLETME", "Kira", 1)
    personel = _kart("FMZ-1", "PERSONEL", "Maaş", 2)
    finans = _kart("IGZ-2", "FINANS_MALI", "Faiz", 3)
    arac = _kart("IGZ-3", "ARAC", "Yakıt", 4)
    satirlar = [
        _satir(isletme, "1000"),
        _satir(personel, "500"),
        _satir(finans, "200"),
        _satir(arac, "300"),
    ]
    ozet = GiderRaporService._grupla(satirlar)
    assert ozet["E"] == Decimal("2000.00")
    assert ozet["O"] == Decimal("1800.00")
    assert ozet["F"] == Decimal("200.00")
    isletme = next(g for g in ozet["gruplar"].values() if g["kod"] == "ISLETME")
    assert isletme["net"] == Decimal("1000.00")
    tasinan = [
        _satir(isletme, "900"),
        _satir(personel, "500"),
        _satir(finans, "200"),
        _satir(arac, "400"),
    ]
    sonra = GiderRaporService._grupla(tasinan)
    assert sonra["E"] == ozet["E"]
    assert sonra["O"] + sonra["F"] == ozet["O"] + ozet["F"]


def test_belge_satirlari_ayri_sinifa_gider_odeme_ikinci_kez_yok():
    isletme = _kart("IGZ-1", "ISLETME", "Sarf", 1)
    arac = _kart("IGZ-3", "ARAC", "Yakıt", 4)
    satirlar = [
        _satir(isletme, "600", kaynak_id=9),
        _satir(arac, "400", kaynak_id=9),
    ]
    ozet = GiderRaporService._grupla(satirlar)
    assert next(g["net"] for g in ozet["gruplar"].values() if g["kod"] == "ISLETME") == Decimal("600.00")
    assert next(g["net"] for g in ozet["gruplar"].values() if g["kod"] == "ARAC") == Decimal("400.00")
    assert ozet["E"] == Decimal("1000.00")
    isletme = next(g for g in ozet["gruplar"].values() if g["kod"] == "ISLETME")
    assert isletme["alt"]["1"]["net"] == Decimal("600.00")


def test_sinifsiz_ve_pasif_kart_kaybolmaz():
    eksik = _kart("IGZ-9", "", "Bağsız", 9)
    pasif = _kart("PGZ-1", "PERSONEL", "Eski maaş", 8)
    ozet = GiderRaporService._grupla([_satir(eksik, "50"), _satir(pasif, "70")])
    assert ozet["siniflandirilmamis"] == Decimal("50.00")
    assert next(g["net"] for g in ozet["gruplar"].values() if g["kod"] == "SINIFSIZ") == Decimal("50.00")
    assert next(g["net"] for g in ozet["gruplar"].values() if g["kod"] == "PERSONEL") == Decimal("70.00")
    assert ozet["E"] == Decimal("120.00")
    assert next(g["net"] for g in ozet["gruplar"].values() if g["kod"] == "ARAC") == Decimal("0.00")


def test_kartsiz_kredi_dogrulanmis_finans_pos_tahmin_etmez():
    kredi = GiderRaporService.fis_sinifi(None, "KREDI_FAIZ")
    assert kredi["ana_grup_kod"] == "FINANS_MALI"
    assert kredi["sonuc_yeri"] == "F"
    pos = GiderRaporService.fis_sinifi(None, "POS_KOMISYON")
    assert pos["siniflandirilmamis"] is True
    kart = _kart("IGZ-00012", "FINANS_MALI", "POS", 12, rapor="")
    ezilmez = GiderRaporService.fis_sinifi(kart, "POS_KOMISYON")
    assert ezilmez["ana_grup_kod"] == "FINANS_MALI"
