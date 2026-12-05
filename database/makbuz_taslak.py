"""Makbuz taslağının salt okunur bakiye etkisi. Kayıt yazmaz."""

from __future__ import annotations

from decimal import Decimal


def _d(deger) -> Decimal:
    return Decimal(str(deger or 0)).quantize(Decimal("0.01"))


def _hesap_etki(satirlar: list[dict], *, tahsilat: bool) -> dict[int, Decimal]:
    etki: dict[int, Decimal] = {}
    isaret = Decimal("1") if tahsilat else Decimal("-1")
    for satir in satirlar or []:
        hid = satir.get("finans_hesap_id")
        if not hid:
            continue
        etki[int(hid)] = etki.get(int(hid), Decimal("0")) + isaret * _d(satir.get("tutar"))
    return etki


def taslak_beklenen(
    *,
    cari_net,
    tahsilat: bool,
    satirlar: list[dict],
    hesap_bakiyeleri: dict[int, Decimal] | None = None,
    eski_satirlar: list[dict] | None = None,
) -> dict:
    """Kayıtlı bakiyeye taslağı bir kez uygular.

    Tahsilat cari borcunu düşürür ve hesabı artırır.
    Ödeme cari netini borç yönünde yükseltir (tedarikçi borcu azalır) ve hesabı düşürür.
    Düzenlemede eski satır etkisi bir kez geri alınır; aynı satır ikinci kez yazılmaz.
    """
    yeni = _hesap_etki(satirlar, tahsilat=tahsilat)
    eski = _hesap_etki(eski_satirlar or [], tahsilat=tahsilat)
    cari_isaret = Decimal("-1") if tahsilat else Decimal("1")
    yeni_cari = cari_isaret * sum((_d(s.get("tutar")) for s in satirlar or []), Decimal("0"))
    eski_cari = cari_isaret * sum((_d(s.get("tutar")) for s in eski_satirlar or []), Decimal("0"))
    hesaplar = {}
    for hid in set(yeni) | set(eski) | set(hesap_bakiyeleri or {}):
        if hid not in yeni and hid not in eski:
            continue
        mevcut = _d((hesap_bakiyeleri or {}).get(hid))
        hesaplar[hid] = mevcut - eski.get(hid, Decimal("0")) + yeni.get(hid, Decimal("0"))
    return {
        "cari": _d(cari_net) - eski_cari + yeni_cari,
        "hesaplar": hesaplar,
    }
