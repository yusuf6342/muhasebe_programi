"""CİN'de bulunamayan evrak satırının grubu. Kayıt yazmaz."""

from __future__ import annotations

from decimal import Decimal


def sinif_belirle(kimlik_var: bool, adaylar: list[dict], kaynak_tutar: Decimal | None) -> str | None:
    """A/B çağıran belirler. Dönüş: C, D, E veya None (aynı numarada tutar tutuyor).

    A ve B, hiç aday yoksa çağıranın belge türüne göre konur.
    """
    if not kimlik_var:
        return "D"
    if not adaylar:
        return None
    canli = [a for a in adaylar if not a.get("iptal")]
    ayni = [a for a in canli if a.get("ayni_numara")]
    if any(a.get("tutar") == kaynak_tutar for a in ayni):
        return None
    if ayni:
        return "E"
    return "C"
