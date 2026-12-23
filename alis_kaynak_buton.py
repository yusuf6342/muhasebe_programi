"""Alış faturası kaynak buton metni ve renk durumu."""

from __future__ import annotations

IRSALIYE_ETIKET = "İrsaliyeden Getir"
SIPARIS_ETIKET = "Siparişten Getir"
IRSALIYE_KISAYOL = "Alt+I"
SIPARIS_KISAYOL = "Alt+S"

IRSALIYE_BEKLEYEN_ZEMIN = "#F59E0B"
IRSALIYE_BEKLEYEN_YAZI = "#1F2937"
SIPARIS_BEKLEYEN_ZEMIN = "#2563EB"
SIPARIS_BEKLEYEN_YAZI = "#FFFFFF"

HATA_ACIKLAMA = "Kaynak belge sayısı alınamadı."


def kaynak_buton_metni(etiket: str, kisayol: str, *, durum: str, adet: int | None = None) -> str:
    """Adet ve kısayol birlikte okunur. Tedarikçi yokken eski sayı yazılmaz."""
    if durum == "yok":
        return f"{etiket} ({kisayol})"
    if durum == "sayiliyor":
        return f"{etiket} (…) ({kisayol})"
    if durum == "hata":
        return f"{etiket} (?) ({kisayol})"
    return f"{etiket} ({int(adet or 0)}) ({kisayol})"


def kaynak_buton_bekliyor(durum: str, adet: int | None) -> bool:
    return durum == "hazir" and int(adet or 0) > 0
