"""EVO / EVO_DEVIR KK ödemelerinde cari_id çözümleme (salt ilişki; isim eşleştirme yok).

Öncelik:
1. ``EVB-BNC-{a_id}`` / ``EVB-OD-{a_id}`` → ``cari_islemleri.cari_id``
2. (opsiyonel) Evo ``a_ref_id`` → ``cari_kartlar.ozel_notlar`` içindeki ``Evo cari id {n}``
   + gerekirse ``MKB_KOD`` ile tekilleştirme

Mükerrer / belirsiz eşleşmeler atlanır (rastgele seçim yok).
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select

_EVO_ID_RE = re.compile(r"Evo\s+cari\s+id\s+(\d+)", re.IGNORECASE)


def evo_a_id_belgeden(belge_no: str | None, referans_no: str | None = None) -> str:
    ref = (referans_no or "").strip()
    if ref.isdigit():
        return ref
    bn = (belge_no or "").strip().upper()
    for onek in ("EVB-BN-", "EVB-KKD-", "EVB-BNC-", "EVB-OD-"):
        if bn.startswith(onek):
            return bn[len(onek) :].split("-")[0].strip()
    return ""


def cari_id_bn_od_ile(session, a_id: str) -> tuple[int | None, str]:
    """EVB-BNC / EVB-OD cari işlemi → tek cari_id. Belirsizse (None, sebep)."""
    from database.models.cari import CariIslem

    aid = (a_id or "").strip()
    if not aid:
        return None, "a_id_yok"
    belgeler = [f"EVB-BNC-{aid}", f"EVB-OD-{aid}"]
    ids: set[int] = set()
    for bn in belgeler:
        for cid in session.scalars(
            select(CariIslem.cari_id).where(CariIslem.belge_no == bn)
        ).all():
            if cid and int(cid) > 0:
                ids.add(int(cid))
    if len(ids) == 1:
        return next(iter(ids)), "cari_islem_bn_od"
    if len(ids) > 1:
        return None, f"coklu_cari_islem:{sorted(ids)}"
    return None, "cari_islem_yok"


def evo_ref_cari_haritasi(session) -> dict[int, list[tuple[int, str, bool]]]:
    """Evo cari id → [(cari_id, cari_kodu, aktif)]."""
    from database.models.cari import Cari

    harita: dict[int, list[tuple[int, str, bool]]] = {}
    for c in session.scalars(select(Cari)).all():
        notlar = c.ozel_notlar or ""
        m = _EVO_ID_RE.search(notlar)
        if not m:
            continue
        evo_id = int(m.group(1))
        aktif = bool(getattr(c, "aktif", True))
        kod = (c.cari_kodu or "").strip()
        harita.setdefault(evo_id, []).append((int(c.id), kod, aktif))
    return harita


def cari_id_evo_ref_ile(
    evo_ref: int,
    *,
    mkb_kod: str | None,
    harita: dict[int, list[tuple[int, str, bool]]],
) -> tuple[int | None, str]:
    adaylar = harita.get(int(evo_ref)) or []
    if not adaylar:
        return None, "evo_ref_cari_yok"
    # MERGED olmayan / aktif tercih
    aktif = [a for a in adaylar if a[2] and not (a[1] or "").upper().startswith("MERGED")]
    havuz = aktif or [a for a in adaylar if a[2]] or adaylar
    kod = (mkb_kod or "").strip()
    if kod:
        kod_es = [a for a in havuz if (a[1] or "").strip() == kod]
        if len(kod_es) == 1:
            return kod_es[0][0], "evo_ref_mkb"
        if len(kod_es) > 1:
            return None, f"coklu_mkb:{kod}"
    if len(havuz) == 1:
        return havuz[0][0], "evo_ref_tek"
    return None, f"coklu_evo_ref:{[a[0] for a in havuz]}"


def odeme_cari_coz(
    session,
    odeme,
    *,
    evo_ref: int | None = None,
    mkb_kod: str | None = None,
    evo_harita: dict[int, list[tuple[int, str, bool]]] | None = None,
) -> dict[str, Any]:
    """Tek KrediKartiOdeme için çözüm özeti."""
    mevcut = int(getattr(odeme, "cari_id", 0) or 0)
    kaynak = (getattr(odeme, "kaynak_turu", None) or "").strip().upper()
    belge = getattr(odeme, "belge_no", None)
    ref = getattr(odeme, "referans_no", None)
    out: dict[str, Any] = {
        "odeme_id": int(odeme.id),
        "belge_no": belge,
        "kaynak_turu": kaynak,
        "eski_cari_id": mevcut,
        "yeni_cari_id": None,
        "yontem": None,
        "durum": "atlandi",
    }
    if mevcut > 0:
        out["durum"] = "zaten_dolu"
        out["yeni_cari_id"] = mevcut
        return out
    if kaynak in {"GIDER", "NAKIT_AVANS"}:
        out["durum"] = "uygulanmaz"
        return out

    a_id = evo_a_id_belgeden(belge, ref)
    cid, yontem = cari_id_bn_od_ile(session, a_id)
    if cid:
        out.update(yeni_cari_id=cid, yontem=yontem, durum="cozuldu")
        return out

    if evo_ref and int(evo_ref) > 0:
        harita = evo_harita if evo_harita is not None else evo_ref_cari_haritasi(session)
        cid2, y2 = cari_id_evo_ref_ile(int(evo_ref), mkb_kod=mkb_kod, harita=harita)
        if cid2:
            out.update(yeni_cari_id=cid2, yontem=y2, durum="cozuldu")
            return out
        out["durum"] = "belirsiz_veya_yok"
        out["yontem"] = y2
        return out

    out["durum"] = "belirsiz_veya_yok"
    out["yontem"] = yontem
    return out
