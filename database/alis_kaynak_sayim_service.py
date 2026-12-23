"""Alış faturası kaynak butonları — getirilebilir belge adedi.

Seçim pencereleriyle aynı uygunluk:
- irsaliye: AlisFaturasiService.acik_irsaliyeler + kalan fatura miktarı
- sipariş: cari_bekleyen_siparisleri(yon=alis) içindeki açık kayıtlar
Adet belge sayısıdır; satır veya ürün miktarı değildir. Yazma yapmaz.
"""

from __future__ import annotations

from sqlalchemy import func, select

from database.database import get_session
from database.kalan_belge_service import IPTAL_DURUMLARI
from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
from database.models.alis_siparisi import AlisSiparisi, AlisSiparisiSatiri

_IRSALIYE_ACIK = ("AÇIK", "KISMİ FATURALANDI")
_SIPARIS_HARIC = frozenset({"TASLAK", "FATURALI"}) | IPTAL_DURUMLARI


def alis_getirilebilir_irsaliye_adedi(cari_id: int) -> int:
    """Seçili tedarikçinin faturalanabilir alış irsaliyesi sayısı."""
    cid = int(cari_id)
    kalan = AlisIrsaliyesiSatiri.miktar - AlisIrsaliyesiSatiri.faturalanan_miktar
    with get_session() as session:
        adet = session.scalar(
            select(func.count(func.distinct(AlisIrsaliyesi.id)))
            .select_from(AlisIrsaliyesi)
            .join(
                AlisIrsaliyesiSatiri,
                AlisIrsaliyesiSatiri.irsaliye_id == AlisIrsaliyesi.id,
            )
            .where(
                AlisIrsaliyesi.cari_id == cid,
                AlisIrsaliyesi.durum.in_(_IRSALIYE_ACIK),
                kalan > 0,
            )
        )
        return int(adet or 0)


def alis_getirilebilir_siparis_adedi(cari_id: int) -> int:
    """Seçili tedarikçinin doğrudan getirilebilir açık alış siparişi sayısı."""
    cid = int(cari_id)
    kalan = AlisSiparisiSatiri.miktar - AlisSiparisiSatiri.faturalanan_miktar
    with get_session() as session:
        adaylar = session.execute(
            select(AlisSiparisi.id, AlisSiparisi.durum)
            .where(AlisSiparisi.cari_id == cid)
        ).all()
        uygun_idler = []
        for siparis_id, durum in adaylar:
            durum_u = (durum or "").strip().upper()
            if durum_u in _SIPARIS_HARIC:
                continue
            uygun_idler.append(int(siparis_id))
        if not uygun_idler:
            return 0
        adet = session.scalar(
            select(func.count(func.distinct(AlisSiparisiSatiri.siparis_id))).where(
                AlisSiparisiSatiri.siparis_id.in_(uygun_idler),
                kalan > 0,
            )
        )
        return int(adet or 0)


def alis_kaynak_belge_sayilari(cari_id: int) -> dict[str, int]:
    """İki kaynak türünü ayrı sayar; biri diğerinin sonucunu etkilemez."""
    return {
        "irsaliye": alis_getirilebilir_irsaliye_adedi(cari_id),
        "siparis": alis_getirilebilir_siparis_adedi(cari_id),
    }
