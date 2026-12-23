"""Satır fiyat esası, B/H/D komutları ve Net Tutar ters hesabı.

Fiyat esası satırdadır: KDV hariç (+KDV) veya KDV dahil. Eski satırlar
bayrak yoksa hariç kabul edilir; toplu dönüşüm yapılmaz.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from database.iskonto_hesap_service import iskonto_carpani
from database.satis_siparisi_service import decimal

FIYAT_KOMUT_IPUCU = "B: Miktara böl | H: Çıplak fiyatı bul, +KDV | D: Girilen fiyat KDV dahil"
NET_TUTAR_IPUCU = "Net Tutar KDV dahil satır toplamıdır. Yazıp Enter ile birim fiyat hesaplanır."
_BIR = Decimal("1")
_YUZ = Decimal("100")

SATIR_TABLOLARI = (
    "alis_faturasi_satirlari",
    "satis_faturasi_satirlari",
    "alis_irsaliyesi_satirlari",
    "satis_irsaliyesi_satirlari",
    "alis_siparisi_satirlari",
    "satis_siparisi_satirlari",
    "alis_iade_faturasi_satirlari",
    "satis_iade_faturasi_satirlari",
)


def fiyat_kdv_dahil_mi(satir: Any) -> bool:
    if satir is None:
        return False
    if isinstance(satir, dict):
        deger = satir.get("fiyat_kdv_dahil", False)
    else:
        deger = getattr(satir, "fiyat_kdv_dahil", False)
    if isinstance(deger, str):
        return deger.strip().casefold() in ("1", "true", "evet", "dahil", "kdv dahil")
    return bool(deger)


def kdv_oranini_dogrula(kdv_orani) -> Decimal:
    oran = decimal(kdv_orani if kdv_orani not in (None, "") else 0, "KDV", Decimal("0"))
    if oran < 0 or oran > _YUZ:
        raise ValueError("KDV oranı geçersiz.")
    return oran


def kdv_katsayisi(kdv_orani) -> Decimal:
    return _BIR + kdv_oranini_dogrula(kdv_orani) / _YUZ


def haric_birim_fiyat(fiyat, kdv_orani, dahil: bool) -> Decimal:
    """Dahil fiyattan matrah birimini ayırır. Hariç fiyata dokunmaz."""
    fiyat_d = decimal(fiyat if fiyat not in (None, "") else 0, "Birim fiyat", Decimal("0"))
    if not dahil:
        return fiyat_d
    katsayi = kdv_katsayisi(kdv_orani)
    if katsayi == _BIR:
        return fiyat_d
    return fiyat_d / katsayi


def hesap_birim_fiyati(satir: Any, fiyat=None, kdv_orani=None) -> Decimal:
    """Mevcut hariç hesap motoruna verilecek birim fiyat."""
    if fiyat is None:
        if isinstance(satir, dict):
            fiyat = satir.get("birim_fiyat", satir.get("birim_satis_fiyati", satir.get("birim_alis_fiyati", 0)))
        else:
            fiyat = getattr(
                satir,
                "birim_fiyat",
                getattr(satir, "birim_satis_fiyati", getattr(satir, "birim_alis_fiyati", 0)),
            )
    if kdv_orani is None:
        if isinstance(satir, dict):
            kdv_orani = satir.get("kdv_orani", 0)
        else:
            kdv_orani = getattr(satir, "kdv_orani", 0)
    return haric_birim_fiyat(fiyat, kdv_orani, fiyat_kdv_dahil_mi(satir))


def sayi_coz(metin, alan: str = "Sayı") -> Decimal:
    ham = str(metin if metin is not None else "").strip()
    ham = ham.replace("✦", "").replace("🔒", "").replace("TL", "").strip()
    for ek in ("+KDV", "+kdv", "KDV dahil", "kdv dahil", "dahil", "+ KDV"):
        if ham.casefold().endswith(ek.casefold()):
            ham = ham[: -len(ek)].strip()
    if not ham:
        raise ValueError(f"{alan} girin.")
    try:
        return decimal(ham, alan)
    except (ValueError, InvalidOperation) as hata:
        raise ValueError(f"{alan} geçersiz.") from hata


def b_miktara_bol(yazilan, miktar) -> Decimal:
    tutar = sayi_coz(yazilan, "Tutar")
    miktar_d = decimal(miktar if miktar not in (None, "") else 0, "Miktar", Decimal("0"))
    if miktar_d == 0:
        raise ValueError("Miktar sıfır veya boş; bölme yapılmadı.")
    return tutar / miktar_d


def h_ciplak_fiyat(yazilan, kdv_orani) -> Decimal:
    dahil = sayi_coz(yazilan, "Fiyat")
    return haric_birim_fiyat(dahil, kdv_orani, True)


def net_tutardan_birim_fiyat(
    *,
    hedef,
    miktar,
    iskonto1=0,
    iskonto2=0,
    iskonto3=0,
    kdv_orani=0,
    fiyat_kdv_dahil: bool = False,
    hedef_kdv_dahil: bool = True,
) -> Decimal:
    """Hedef satır tutarını sağlayan birim fiyat. İskonto sıfırlanmaz."""
    tutar = sayi_coz(hedef, "Net Tutar")
    miktar_d = decimal(miktar if miktar not in (None, "") else 0, "Miktar", Decimal("0"))
    if miktar_d == 0:
        raise ValueError("Miktar sıfır veya boş; Net Tutar fiyatı hesaplanamadı.")
    carp = iskonto_carpani(iskonto1, iskonto2, iskonto3)
    if carp == 0:
        raise ValueError("İskonto fiyatı sıfırladığı için Net Tutar çözülemedi.")
    katsayi = kdv_katsayisi(kdv_orani)
    payda = miktar_d * carp
    if hedef_kdv_dahil:
        if fiyat_kdv_dahil:
            return tutar / payda
        if katsayi == 0:
            raise ValueError("KDV oranı geçersiz.")
        return tutar / (payda * katsayi)
    if fiyat_kdv_dahil:
        return tutar * katsayi / payda
    return tutar / payda


def fiyat_esas_etiketi(dahil: bool) -> str:
    return "KDV dahil" if dahil else "+KDV"


def fiyat_goster_esasli(fiyat_metni: str, satir: Any) -> str:
    metin = str(fiyat_metni or "").strip()
    if not metin:
        return metin
    return f"{metin} {fiyat_esas_etiketi(fiyat_kdv_dahil_mi(satir))}"


def semayi_hazirla(hedef_engine=None) -> None:
    """Eksik satır kolonunu ekler. Eski satırlar False (KDV hariç) kalır."""
    from sqlalchemy import inspect, text

    from database.database import engine as varsayilan

    eng = hedef_engine or varsayilan
    if eng is None:
        return
    insp = inspect(eng)
    for tablo in SATIR_TABLOLARI:
        if not insp.has_table(tablo):
            continue
        sutunlar = {s["name"] for s in insp.get_columns(tablo)}
        if "fiyat_kdv_dahil" in sutunlar:
            continue
        with eng.begin() as baglanti:
            baglanti.execute(
                text(
                    f'ALTER TABLE "{tablo}" ADD COLUMN "fiyat_kdv_dahil" '
                    "BOOLEAN DEFAULT FALSE NOT NULL"
                )
            )
        insp = inspect(eng)
