"""Gider fişi liste satırları — tutar/PB ayrımı + gerçek cari ilişkisi (salt okuma).

POS komisyonunda tahsilat müşterisi gider carisi sayılmaz.
Masraf dağıtımı / bağlı alış-hizmet faturası üzerinden cari bulunur.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.models.finans import GiderFisi
from database.teklif_customer_view import para_birimi_etiket


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _cari_etiket(cari) -> str:
    if cari is None:
        return "—"
    kod = (getattr(cari, "cari_kodu", None) or "").strip()
    unvan = (getattr(cari, "unvan", None) or "").strip()
    if kod and unvan:
        return f"{kod} — {unvan}"
    return unvan or kod or "—"


def gider_fisi_cari_coz(session, fis: GiderFisi) -> dict[str, Any]:
    """Gider fişine bağlı gerçek cari kart(lar).

    POS tahsilat müşterisi gider carisi sayılmaz; buna rağmen masraf dağıtımı /
    bağlı belge gibi gerçek bağlar varsa gösterilir (koşulsuz carisiz değil).

    Dönüş: cari_etiket, cari_idler (list[int]), coklu (bool), kaynak (str)
    """
    from database.models.cari import Cari
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.masraf_dagitim import MasrafDagitim, MasrafDagitimSatiri
    from database.masraf_dagitim_service import KAYNAK_GIDER_FISI

    idler: list[int] = []
    etiketler: dict[int, str] = {}
    kaynak = "yok"
    # Not: PosValorKaydi / tahsilat cari_id burada KULLANILMAZ.

    # 1) Masraf dağıtımı → alış faturalarının carileri
    dagitim_idler = list(
        session.scalars(
            select(MasrafDagitim.id).where(
                MasrafDagitim.kaynak_turu == KAYNAK_GIDER_FISI,
                MasrafDagitim.kaynak_id == int(fis.id),
            )
        ).all()
    )
    if dagitim_idler:
        # Kaynak cari damgası (varsa)
        for mid in dagitim_idler:
            md = session.get(MasrafDagitim, int(mid))
            if md is not None and md.kaynak_cari_id:
                cid = int(md.kaynak_cari_id)
                if cid not in etiketler:
                    cari = session.get(Cari, cid)
                    idler.append(cid)
                    etiketler[cid] = _cari_etiket(cari)
                    kaynak = "masraf_kaynak_cari"
        af_idler = list(
            session.scalars(
                select(MasrafDagitimSatiri.alis_fatura_id)
                .where(MasrafDagitimSatiri.dagitim_id.in_(dagitim_idler))
                .distinct()
            ).all()
        )
        if af_idler:
            for f in session.scalars(
                select(AlisFaturasi)
                .options(selectinload(AlisFaturasi.cari))
                .where(AlisFaturasi.id.in_(af_idler))
            ).all():
                if f.cari_id:
                    cid = int(f.cari_id)
                    if cid not in etiketler:
                        idler.append(cid)
                        etiketler[cid] = _cari_etiket(f.cari)
            if idler and kaynak == "yok":
                kaynak = "masraf_dagitim"
            elif idler and kaynak == "masraf_kaynak_cari":
                kaynak = "masraf_dagitim"

    # 2) Bağlı belge no → alış / hizmet alış faturası
    belge = (fis.bagli_belge_no or "").strip()
    if not idler and belge:
        from database.alis_fatura_kimlik import alis_tekil

        af = alis_tekil(session, belge)
        if af is not None:
            af = session.scalar(
                select(AlisFaturasi)
                .options(selectinload(AlisFaturasi.cari))
                .where(AlisFaturasi.id == int(af.id))
            )
        if af is not None and af.cari_id:
            cid = int(af.cari_id)
            idler = [cid]
            etiketler[cid] = _cari_etiket(af.cari)
            kaynak = "bagli_alis"
        else:
            hf = session.scalar(
                select(HizmetFaturasi)
                .options(selectinload(HizmetFaturasi.cari))
                .where(
                    HizmetFaturasi.fatura_no == belge,
                    HizmetFaturasi.fatura_turu == "GIDER",
                )
            )
            if hf is not None and hf.cari_id:
                cid = int(hf.cari_id)
                idler = [cid]
                etiketler[cid] = _cari_etiket(hf.cari)
                kaynak = "bagli_hizmet"

    # 3) Aynı gider belgesinin cari hareketi. POS tahsilat carisi ve ödeme satırı alınmaz.
    tur = (getattr(fis, "gider_turu", None) or "").upper()
    if not idler and tur not in ("POS_KOMISYON", "POS_KESINTI") and (fis.belge_no or "").strip():
        from database.models.cari import CariIslem

        cari_idler = []
        for cid in session.scalars(
            select(CariIslem.cari_id).where(
                CariIslem.belge_no == fis.belge_no,
                CariIslem.islem_turu == "Gider",
            )
        ).all():
            if cid and int(cid) not in cari_idler:
                cari_idler.append(int(cid))
        for cid in cari_idler:
            cari = session.get(Cari, cid)
            idler.append(cid)
            etiketler[cid] = _cari_etiket(cari)
        if idler:
            kaynak = "cari_gider"

    if not idler:
        return {
            "cari_etiket": "—",
            "cari_idler": [],
            "coklu": False,
            "kaynak": kaynak,
            "cari_detay": [],
        }

    if len(idler) == 1:
        return {
            "cari_etiket": etiketler[idler[0]],
            "cari_idler": idler,
            "coklu": False,
            "kaynak": kaynak,
            "cari_detay": [{"id": idler[0], "etiket": etiketler[idler[0]]}],
        }

    detay = [{"id": i, "etiket": etiketler[i]} for i in idler]
    return {
        "cari_etiket": "Birden fazla cari",
        "cari_idler": idler,
        "coklu": True,
        "kaynak": kaynak,
        "cari_detay": detay,
    }


def gider_fisi_liste_satirlari(*, limit: int = 5000, sinir_gunu: bool = False) -> list[dict[str, Any]]:
    """Liste ekranı için zengin satırlar (mali yazım yok)."""
    from database.models.hizmet import HizmetKarti

    limit = max(1, min(int(limit or 5000), 20000))
    with get_session() as session:
        fisler = list(
            session.scalars(
                select(GiderFisi)
                .options(selectinload(GiderFisi.finans_hesap))
                .order_by(GiderFisi.tarih.desc(), GiderFisi.id.desc())
                .limit(limit)
            ).all()
        )
        if sinir_gunu and len(fisler) >= limit and fisler[-1].tarih is not None:
            var_olan = {f.id for f in fisler}
            fisler.extend(f for f in session.scalars(
                select(GiderFisi).options(selectinload(GiderFisi.finans_hesap))
                .where(GiderFisi.tarih == fisler[-1].tarih)) if f.id not in var_olan)
        hizmet_ids = {int(f.hizmet_id) for f in fisler if f.hizmet_id}
        hizmetler = {
            int(h.id): h
            for h in session.scalars(
                select(HizmetKarti).where(HizmetKarti.id.in_(hizmet_ids or [-1]))
            ).all()
        }
        satirlar: list[dict[str, Any]] = []
        for fis in fisler:
            hiz = hizmetler.get(int(fis.hizmet_id)) if fis.hizmet_id else None
            hesap = fis.finans_hesap
            pb_kod = "TRY"
            if hesap is not None:
                pb_kod = (getattr(hesap, "para_birimi", None) or "TRY").strip().upper() or "TRY"
                if pb_kod in ("TL", "YTL"):
                    pb_kod = "TRY"
            cari = gider_fisi_cari_coz(session, fis)
            tutar = _q2(fis.tutar)
            satirlar.append(
                {
                    "id": int(fis.id),
                    "belge_no": fis.belge_no,
                    "tarih": fis.tarih,
                    "hesap": (hesap.hesap_adi if hesap else "") or "—",
                    "hesap_id": int(hesap.id) if hesap else None,
                    "hizmet": (
                        f"{hiz.hizmet_kodu} — {hiz.hizmet_adi}" if hiz else "—"
                    ),
                    "hizmet_id": int(fis.hizmet_id) if fis.hizmet_id else None,
                    "tutar": tutar,
                    "para_birimi_kod": pb_kod,
                    "para_birimi": para_birimi_etiket(pb_kod),
                    "durum": fis.durum or "",
                    "aciklama": (fis.aciklama or "").strip(),
                    "gider_turu": fis.gider_turu or "",
                    "cari_etiket": cari["cari_etiket"],
                    "cari_idler": list(cari["cari_idler"]),
                    "cari_coklu": bool(cari["coklu"]),
                    "cari_detay": list(cari.get("cari_detay") or []),
                    "cari_kaynak": cari.get("kaynak"),
                }
            )
        return satirlar
