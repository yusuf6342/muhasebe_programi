"""Rapor dönem sınırları — Europe/Istanbul iş tarihi.

Hafta pazartesi–pazardır. Takvim aralığı tam gösterilir; gerçekleşen tutar
rapor tarihi itibarıyla, henüz gelmemiş günler hariç hesaplanır.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta

DONEM_ANAHTARLARI = (
    "bugun",
    "bu_hafta",
    "gecen_hafta",
    "bu_ay",
    "gecen_ay",
    "bu_yil",
)

DONEM_BASLIKLARI = {
    "bugun": "Bugün",
    "bu_hafta": "Bu Hafta",
    "gecen_hafta": "Geçen Hafta",
    "bu_ay": "Bu Ay",
    "gecen_ay": "Geçen Ay",
    "bu_yil": "Bu Yıl",
}


def _ay_sonu(yil: int, ay: int) -> date:
    return date(yil, ay, monthrange(yil, ay)[1])


def hafta_pazartesi(gun: date) -> date:
    return gun - timedelta(days=gun.weekday())


def donem_takvim(anahtar: str, rapor_tarihi: date) -> tuple[date, date]:
    """Dönemin tam takvim başlangıç ve bitişi (iki uç dahil)."""
    if anahtar == "bugun":
        return rapor_tarihi, rapor_tarihi
    if anahtar == "bu_hafta":
        bas = hafta_pazartesi(rapor_tarihi)
        return bas, bas + timedelta(days=6)
    if anahtar == "gecen_hafta":
        bas = hafta_pazartesi(rapor_tarihi) - timedelta(days=7)
        return bas, bas + timedelta(days=6)
    if anahtar == "bu_ay":
        return date(rapor_tarihi.year, rapor_tarihi.month, 1), _ay_sonu(
            rapor_tarihi.year, rapor_tarihi.month
        )
    if anahtar == "gecen_ay":
        onceki = date(rapor_tarihi.year, rapor_tarihi.month, 1) - timedelta(days=1)
        return date(onceki.year, onceki.month, 1), onceki
    if anahtar == "bu_yil":
        return date(rapor_tarihi.year, 1, 1), date(rapor_tarihi.year, 12, 31)
    raise ValueError(f"Bilinmeyen dönem: {anahtar}")


def donem_hesap_araligi(anahtar: str, rapor_tarihi: date) -> tuple[date, date]:
    """Gerçekleşen kapsam: takvim başlangıcı ile rapor tarihi / takvim bitişinin küçüğü."""
    bas, bit = donem_takvim(anahtar, rapor_tarihi)
    if bit > rapor_tarihi:
        bit = rapor_tarihi
    if bas > bit:
        bas = bit
    return bas, bit


def alti_donem(rapor_tarihi: date) -> list[dict]:
    satirlar = []
    for anahtar in DONEM_ANAHTARLARI:
        takvim_bas, takvim_bit = donem_takvim(anahtar, rapor_tarihi)
        hesap_bas, hesap_bit = donem_hesap_araligi(anahtar, rapor_tarihi)
        satirlar.append(
            {
                "anahtar": anahtar,
                "baslik": DONEM_BASLIKLARI[anahtar],
                "takvim_baslangic": takvim_bas,
                "takvim_bitis": takvim_bit,
                "hesap_baslangic": hesap_bas,
                "hesap_bitis": hesap_bit,
                "tamamlanmamis": takvim_bit > rapor_tarihi,
            }
        )
    return satirlar


def tarih_tr(gun: date) -> str:
    return gun.strftime("%d.%m.%Y")


def aralik_tr(bas: date, bit: date) -> str:
    if bas == bit:
        return tarih_tr(bas)
    return f"{tarih_tr(bas)}–{tarih_tr(bit)}"
