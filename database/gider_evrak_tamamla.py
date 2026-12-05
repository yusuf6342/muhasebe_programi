"""Eksik gider faturası ayağını mevcut cari harekete bağlar. İkinci para hareketi yazmaz."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from database.database import get_session
from database.models.hizmet import HizmetKarti
from database.models.hizmet_faturasi import HizmetFaturasi


def eksik_gider_faturasi_tamamla(
    *,
    belge_no: str,
    fatura_tarihi: date,
    cari_id: int,
    tutar: Decimal,
    hizmet_id: int,
    aciklama: str = "",
) -> str:
    """Fatura yoksa bir kez yazar. Cari ve kasa/banka hareketi üretmez.

    Dönüş: ``var`` (zaten vardı) veya ``yazildi``.
    Sınıfı boş kart kabul edilmez.
    """
    no = (belge_no or "").strip()
    if not no:
        raise ValueError("Belge numarası gerekli.")
    with get_session() as session:
        var = session.scalar(select(HizmetFaturasi.id).where(HizmetFaturasi.fatura_no == no))
        if var:
            return "var"
        kart = session.get(HizmetKarti, int(hizmet_id))
        if kart is None or (kart.hizmet_turu or "").upper() != "GIDER":
            raise ValueError("Gider kartı bulunamadı.")
        if not (kart.gider_sinifi or "").strip():
            raise ValueError("Gider sınıfı belli değil; tahminle fatura açılmaz.")
        kod, ad = kart.hizmet_kodu, kart.hizmet_adi
    from database.hizmet_faturasi_service import HizmetFaturasiService

    HizmetFaturasiService.kaydet(
        {
            "fatura_no": no,
            "fatura_turu": "GIDER",
            "fatura_tarihi": fatura_tarihi,
            "vade_tarihi": fatura_tarihi,
            "cari_id": int(cari_id),
            "odeme_tutari": Decimal("0"),
            "aciklama": (aciklama or "")[:500],
        },
        [
            {
                "hizmet_kodu": kod,
                "hizmet_adi": ad,
                "aciklama": (aciklama or "")[:500] or None,
                "miktar": Decimal("1"),
                "birim": "Adet",
                "birim_fiyat": Decimal(str(tutar)).quantize(Decimal("0.01")),
                "iskonto_orani": Decimal("0"),
                "kdv_orani": Decimal("0"),
            }
        ],
        cari_etkisi=False,
        finans_yaz=False,
    )
    return "yazildi"
