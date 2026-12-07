"""GIDER kaynaklı kredi kartı ödemelerinde cari bağlantısı denetimi / onarımı.

Sadece kaynak belgeyle kesinleşen cari kimliğini yazar; açıklama/ad tahmin etmez.
Tekrar çalıştırma güvenli (idempotent). Varsayılan dry-run.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.access import yazma_zorunlu
from database.database import get_session
from database.gider_fisi_liste_service import gider_fisi_cari_coz
from database.gider_kart_odeme_service import YAZMA_YETKISI, _gider_cari_ayaklari_yaz, _q2
from database.models.cari import Cari, CariIslem
from database.models.finans import (
    GiderFisi,
    GiderKartOdeme,
    KrediKartiOdeme,
    KrediKartiTanimi,
)

SIFIR = Decimal("0.00")


def _cari_etiket(session, cari_id: int) -> str:
    c = session.get(Cari, int(cari_id))
    if c is None:
        return f"#{cari_id}"
    return f"{(c.cari_kodu or '').strip()} — {(c.unvan or '').strip()}".strip(" —")


def _mevcut_cari_ayaklari(session, *, cari_id: int, gider_no: str, odeme_no: str) -> dict[str, bool]:
    cid = int(cari_id)
    gider_var = session.scalar(
        select(CariIslem.id).where(
            CariIslem.belge_no == gider_no,
            CariIslem.cari_id == cid,
            CariIslem.islem_turu == "Gider",
        ).limit(1)
    ) is not None
    odeme_var = session.scalar(
        select(CariIslem.id).where(
            CariIslem.belge_no == odeme_no,
            CariIslem.cari_id == cid,
            CariIslem.islem_turu == "Ödeme",
        ).limit(1)
    ) is not None
    return {"gider": gider_var, "odeme": odeme_var}


def _belgeden_cari_islem(session, belge_no: str) -> list[int]:
    """Aynı belge no ile kayıtlı CariIslem carileri (tahmin değil; mevcut mali iz)."""
    bn = (belge_no or "").strip()
    if not bn:
        return []
    return list(
        session.scalars(
            select(CariIslem.cari_id)
            .where(CariIslem.belge_no == bn, CariIslem.cari_id > 0)
            .distinct()
        ).all()
    )


def _satir_sinifla(session, ko: KrediKartiOdeme) -> dict[str, Any]:
    kart = session.get(KrediKartiTanimi, int(ko.kredi_karti_id)) if ko.kredi_karti_id else None
    g = session.get(GiderKartOdeme, int(ko.gider_kart_odeme_id)) if ko.gider_kart_odeme_id else None
    fis = session.get(GiderFisi, int(g.gider_fisi_id)) if g else None
    cid = int(ko.cari_id or 0)
    satir: dict[str, Any] = {
        "kko_id": int(ko.id),
        "belge_no": ko.belge_no,
        "tarih": ko.tarih.isoformat() if ko.tarih else None,
        "tutar": str(_q2(ko.tutar)),
        "cari_id": cid,
        "cari_etiket": _cari_etiket(session, cid) if cid > 0 else "",
        "kart_id": int(ko.kredi_karti_id or 0),
        "kart_adi": (kart.kart_adi if kart else "") or "",
        "kart_aktif": bool(kart.aktif) if kart else None,
        "gider_fisi": fis.belge_no if fis else "",
        "gider_fisi_id": int(fis.id) if fis else None,
        "sinif": "",
        "oneri_cari_id": None,
        "oneri_kaynak": "",
        "islem": "yok",
        "neden": "",
    }
    if (ko.cekim_turu or "").upper() in ("IADE", "DUZELTME"):
        satir["sinif"] = "atlama_iade_duzeltme"
        satir["neden"] = "İade/düzeltme satırı; ana ödeme cariye bağlıdır."
        return satir
    if cid > 0:
        ayak = {"gider": False, "odeme": False}
        if fis:
            ayak = _mevcut_cari_ayaklari(
                session, cari_id=cid, gider_no=fis.belge_no, odeme_no=ko.belge_no
            )
        if ayak["gider"] and ayak["odeme"]:
            satir["sinif"] = "tamam"
            satir["neden"] = "cari_id ve cari ayakları mevcut."
        else:
            satir["sinif"] = "eksik_ayak"
            satir["oneri_cari_id"] = cid
            satir["oneri_kaynak"] = "mevcut_kko_cari"
            satir["islem"] = "ayak_yaz"
            satir["neden"] = (
                f"cari_id={cid}; gider_ayak={ayak['gider']} odeme_ayak={ayak['odeme']}"
            )
        return satir

    # cari_id=0 — kesin kaynak ara
    adaylar: list[int] = []
    kaynak = "yok"
    if fis is not None:
        coz = gider_fisi_cari_coz(session, fis)
        if coz.get("coklu"):
            satir["sinif"] = "istisna_coklu"
            satir["neden"] = f"Birden fazla bağlı cari: {coz.get('cari_etiket')}"
            return satir
        if coz.get("cari_idler"):
            adaylar = [int(x) for x in coz["cari_idler"]]
            kaynak = coz.get("kaynak") or "gider_fisi_coz"
        if not adaylar:
            for bn in (fis.belge_no, ko.belge_no):
                bulunan = _belgeden_cari_islem(session, bn)
                if len(bulunan) == 1:
                    adaylar = [int(bulunan[0])]
                    kaynak = f"cari_islem:{bn}"
                    break
                if len(bulunan) > 1:
                    satir["sinif"] = "istisna_coklu"
                    satir["neden"] = f"{bn} üzerinde birden fazla CariIslem carisi"
                    return satir

    if len(adaylar) == 1:
        satir["sinif"] = "baglanti_eksik"
        satir["oneri_cari_id"] = int(adaylar[0])
        satir["oneri_kaynak"] = kaynak
        satir["cari_etiket"] = _cari_etiket(session, int(adaylar[0]))
        satir["islem"] = "cari_bagla"
        satir["neden"] = f"Kaynak {kaynak} → cari #{adaylar[0]}"
        return satir

    satir["sinif"] = "secilmedi"
    satir["neden"] = (
        "Kaynak belgede tek cari kanıtı yok; cari tahmin edilmez "
        "(ekranda «Cari seçilmedi»)."
    )
    return satir


def gider_kk_cari_denetim(*, limit: int | None = None) -> dict[str, Any]:
    """Tüm kartlardaki GIDER KKO kayıtlarını sınıflar (yazma yok)."""
    with get_session() as s:
        q = (
            select(KrediKartiOdeme)
            .where(KrediKartiOdeme.kaynak_turu == "GIDER")
            .options(selectinload(KrediKartiOdeme.taksitler))
            .order_by(KrediKartiOdeme.id)
        )
        if limit:
            q = q.limit(int(limit))
        odemeler = list(s.scalars(q).all())
        satirlar = [_satir_sinifla(s, ko) for ko in odemeler]
        kartlar = {
            int(r["kart_id"]): {
                "kart_adi": r["kart_adi"],
                "aktif": r["kart_aktif"],
            }
            for r in satirlar
            if r["kart_id"]
        }
        sayac = Counter(r["sinif"] for r in satirlar)
        return {
            "toplam": len(satirlar),
            "kart_sayisi": len(kartlar),
            "kartlar": kartlar,
            "siniflar": dict(sayac),
            "satirlar": satirlar,
            "onarilacak": [r for r in satirlar if r["islem"] in ("cari_bagla", "ayak_yaz")],
            "istisna": [r for r in satirlar if r["sinif"].startswith("istisna")],
            "ornek_gdf": [
                r
                for r in satirlar
                if (r.get("gider_fisi") or "") in ("GDF-2026-0047", "GDF-2026-0048")
                or (r.get("gider_fisi") or "").endswith("-0047")
                or (r.get("gider_fisi") or "").endswith("-0048")
            ],
        }


def gider_kk_cari_onar(*, uygula: bool = False, limit: int | None = None) -> dict[str, Any]:
    """Denetim sonucuna göre kesin cari bağlarını yazar.

    ``uygula=False``: yalnızca rapor. ``uygula=True``: atomik güncelleme.
    """
    rapor = gider_kk_cari_denetim(limit=limit)
    if not uygula:
        rapor["uygulandi"] = False
        rapor["duzeltilen"] = []
        return rapor

    yazma_zorunlu(*YAZMA_YETKISI)
    duzeltilen: list[dict[str, Any]] = []
    with get_session() as s:
        for r in rapor["onarilacak"]:
            ko = s.get(KrediKartiOdeme, int(r["kko_id"]))
            if ko is None or (ko.kaynak_turu or "").upper() != "GIDER":
                continue
            g = s.get(GiderKartOdeme, int(ko.gider_kart_odeme_id)) if ko.gider_kart_odeme_id else None
            fis = s.get(GiderFisi, int(g.gider_fisi_id)) if g else None
            if fis is None:
                continue
            hedef = int(r.get("oneri_cari_id") or 0)
            if hedef <= 0:
                continue
            eski = int(ko.cari_id or 0)
            if r["islem"] == "cari_bagla" and eski <= 0:
                ko.cari_id = hedef
            elif r["islem"] == "ayak_yaz":
                hedef = eski if eski > 0 else hedef
            if int(ko.cari_id or 0) <= 0:
                continue
            _gider_cari_ayaklari_yaz(
                s,
                cari_id=int(ko.cari_id),
                tarih=ko.tarih or fis.tarih,
                tutar=_q2(g.gider_tutari if g else ko.tutar),
                gider_belge_no=fis.belge_no,
                odeme_belge_no=ko.belge_no,
                aciklama=ko.aciklama,
            )
            duzeltilen.append(
                {
                    "belge_no": ko.belge_no,
                    "gider_fisi": fis.belge_no,
                    "eski_cari_id": eski,
                    "yeni_cari_id": int(ko.cari_id),
                    "islem": r["islem"],
                    "kaynak": r.get("oneri_kaynak"),
                }
            )
        s.flush()
    rapor["uygulandi"] = True
    rapor["duzeltilen"] = duzeltilen
    # Son durum
    son = gider_kk_cari_denetim(limit=limit)
    rapor["siniflar_sonra"] = son["siniflar"]
    rapor["onarilacak_sonra"] = len(son["onarilacak"])
    return rapor
