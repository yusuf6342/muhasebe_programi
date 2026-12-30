"""Cari defterin tek kronolojik sırası ve yürüyen bakiyesi.

Bakiye artan sırada hesaplanır ve harekete bağlanır. Azalan görünüm aynı sıranın tam tersidir.
Filtre ve sayfalama bakiyeyi yeniden hesaplamaz.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from database.islem_siralama import gun_coz, saniye_coz

# Eşit veya bilinmeyen saatte belge (fatura) hareketi, aynı günkü cari işlemden önce gelir.
_KAYNAK_SIRA = {"satis_hareketi": 0, "cari_islem": 1}


def _d(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v or 0))


def kronolojik_anahtar(k: dict) -> tuple:
    """Tarih → işlem saati → kaynak → kimlik. Saati bilinmeyenler o günün başında yer alır."""
    gun = gun_coz(k.get("tarih")) or date.min
    sn = saniye_coz(k.get("islem_saati"))
    kaynak = str(k.get("hareket_kaynak") or "")
    kimlik = k.get("hareket_id")
    try:
        kimlik = int(kimlik)
    except (TypeError, ValueError):
        kimlik = None
    return (
        gun.toordinal(),
        (0, 0.0) if sn is None else (1, float(sn)),
        _KAYNAK_SIRA.get(kaynak, 2),
        kaynak,
        (0, kimlik, "") if kimlik is not None else (1, 0, str(k.get("belge_no") or "")),
    )


def sirala(kayitlar, *, azalan: bool = True) -> list:
    return sorted(kayitlar, key=kronolojik_anahtar, reverse=azalan)


def hesapla(kayitlar, alan: str = "kalan") -> list:
    """Her hareketin sonrasındaki bakiyeyi ``alan``a yazar; artan sıralı liste döner."""
    sirali = sirala(kayitlar, azalan=False)
    calisan = Decimal("0")
    for sira, k in enumerate(sirali):
        calisan += _d(k.get("borc")) - _d(k.get("alacak"))
        k[alan] = calisan
        k["kronolojik_sira"] = sira
    return sirali


def donem_bakiyeleri(kayitlar, baslangic: date | None = None, bitis: date | None = None) -> tuple[Decimal, Decimal]:
    """(devir, dönem sonu) — tür/arama filtresinden bağımsız, bütün hareketlerle."""
    devir = son = Decimal("0")
    for k in kayitlar:
        gun = gun_coz(k.get("tarih")) or date.min
        etki = _d(k.get("borc")) - _d(k.get("alacak"))
        if baslangic and gun < baslangic:
            devir += etki
        if not bitis or gun <= bitis:
            son += etki
    return devir, son
