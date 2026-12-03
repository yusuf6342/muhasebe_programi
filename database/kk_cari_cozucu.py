"""Kredi kartı hareket/ekstre satırlarında karşı cari çözümleme (salt okunur).

Kaynak: ``KrediKartiOdeme.cari_id`` + ``kaynak_turu`` (açıklama metninden tahmin yok).
Görüntü alanları satıra yazılır; hareket çoğaltılmaz.
"""

from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import select

CARI_DURUM_OK = "ok"
CARI_DURUM_UYGULANMAZ = "uygulanmaz"
CARI_DURUM_SECILMEDI = "secilmedi"
CARI_DURUM_BULUNAMADI = "bulunamadi"
CARI_DURUM_COKLU = "coklu"

_METIN_UYGULANMAZ = "Cari uygulanmaz"
_METIN_SECILMEDI = "Cari seçilmedi"
_METIN_BULUNAMADI = "Cari bağlantısı eksik"
_METIN_COKLU = "Birden fazla cari"

# Cari hesabı doğası gereği olmayan kaynaklar (nakit avans, ekstre, banka).
# GIDER: cari seçilebilir; cari_id=0 → «Cari seçilmedi», cari_id>0 → kod/ad.
# EVO/devir aktarımında cari_id=0 → eksik bağlantı (bulunamadı), uygulanmaz değil.
_KAYNAK_UYGULANMAZ = frozenset(
    {
        "NAKIT_AVANS",
        "EKSTRE_ODEME",
        "BANKA",
    }
)
_KAYNAK_SECILMEDI = frozenset({"GIDER"})


def _kaynak_norm(kaynak: str | None) -> str:
    return (kaynak or "").strip().upper()


def cari_gosterim(
    *,
    cari_id: int | None,
    kaynak_turu: str | None = None,
    kod: str | None = None,
    unvan: str | None = None,
    coklu: bool = False,
) -> dict[str, Any]:
    """Tek satır için cari gösterim alanları."""
    if coklu:
        return {
            "cari_id": None,
            "cari_kodu": "",
            "cari_adi": _METIN_COKLU,
            "cari_durum": CARI_DURUM_COKLU,
            "cari_etiket": _METIN_COKLU,
        }
    kaynak = _kaynak_norm(kaynak_turu)
    cid = int(cari_id or 0)
    # Gerçek cari_id varsa kaynak ne olursa olsun kod/ad göster (tarihsel bağ korunur).
    # Nakit avans / ekstre / banka → «Cari uygulanmaz».
    # Gider + cari seçilmemiş → «Cari seçilmedi».
    # EVO/devir veya CARI kaynak + cari_id=0 → «Cari bağlantısı eksik».
    if cid <= 0 and kaynak in _KAYNAK_UYGULANMAZ:
        return {
            "cari_id": 0,
            "cari_kodu": "",
            "cari_adi": _METIN_UYGULANMAZ,
            "cari_durum": CARI_DURUM_UYGULANMAZ,
            "cari_etiket": _METIN_UYGULANMAZ,
        }
    if cid <= 0 and kaynak in _KAYNAK_SECILMEDI:
        return {
            "cari_id": 0,
            "cari_kodu": "",
            "cari_adi": _METIN_SECILMEDI,
            "cari_durum": CARI_DURUM_SECILMEDI,
            "cari_etiket": _METIN_SECILMEDI,
        }
    if cid <= 0:
        return {
            "cari_id": 0,
            "cari_kodu": "",
            "cari_adi": _METIN_BULUNAMADI,
            "cari_durum": CARI_DURUM_BULUNAMADI,
            "cari_etiket": _METIN_BULUNAMADI,
        }
    kod_s = (kod or "").strip()
    unvan_s = (unvan or "").strip()
    if not kod_s and not unvan_s:
        return {
            "cari_id": cid,
            "cari_kodu": "",
            "cari_adi": _METIN_BULUNAMADI,
            "cari_durum": CARI_DURUM_BULUNAMADI,
            "cari_etiket": _METIN_BULUNAMADI,
        }
    return {
        "cari_id": cid,
        "cari_kodu": kod_s,
        "cari_adi": unvan_s,
        "cari_durum": CARI_DURUM_OK,
        "cari_etiket": f"{kod_s} — {unvan_s}".strip(" —") if kod_s or unvan_s else "",
    }


def satir_cari_alanlari_uygula(satir: dict[str, Any], alanlar: dict[str, Any]) -> None:
    """Satır dict'ine cari_* alanlarını yazar (yerinde)."""
    satir["cari_id"] = alanlar.get("cari_id")
    satir["cari_kodu"] = alanlar.get("cari_kodu") or ""
    satir["cari_adi"] = alanlar.get("cari_adi") or ""
    satir["cari_durum"] = alanlar.get("cari_durum") or ""
    satir["cari_etiket"] = alanlar.get("cari_etiket") or ""


def odeme_den_cari_ham(odeme) -> tuple[int, str | None]:
    """KrediKartiOdeme → (cari_id, kaynak_turu)."""
    if odeme is None:
        return 0, None
    return int(getattr(odeme, "cari_id", 0) or 0), getattr(odeme, "kaynak_turu", None)


def cari_haritasi_yukle(session, cari_idler: Iterable[int]) -> dict[int, tuple[str, str]]:
    """cari_id → (cari_kodu, unvan). Pasif cariler dahil (tarihsel hareket kaybolmasın)."""
    ids = sorted({int(i) for i in cari_idler if i and int(i) > 0})
    if not ids or session is None:
        return {}
    from database.models.cari import Cari

    harita: dict[int, tuple[str, str]] = {}
    for bas in range(0, len(ids), 500):
        parca = ids[bas : bas + 500]
        for c in session.scalars(select(Cari).where(Cari.id.in_(parca))).all():
            harita[int(c.id)] = ((c.cari_kodu or "").strip(), (c.unvan or "").strip())
    return harita


def satirlar_cari_coz(
    session,
    satirlar: list[dict[str, Any]],
    *,
    varsayilan_kaynak: str | None = None,
) -> None:
    """Satır listesine cari alanlarını toplu doldurur.

    Satırda beklenen: ``cari_id`` ve isteğe bağlı ``kaynak_turu``.
    Yoksa ``cari_durum=bulunamadi`` (veya varsayılan kaynak uygulanmaz ise).
    """
    if not satirlar:
        return
    # Önce id'leri topla
    for s in satirlar:
        if "cari_id" not in s:
            s["cari_id"] = 0
        if "kaynak_turu" not in s and varsayilan_kaynak is not None:
            s["kaynak_turu"] = varsayilan_kaynak
    # cari_id>0 olan her satır için kod/ad yükle (GIDER dahil; uygulanmaz kaynaklar zaten id=0)
    ihtiyac = [
        int(s.get("cari_id") or 0)
        for s in satirlar
        if int(s.get("cari_id") or 0) > 0
    ]
    harita = cari_haritasi_yukle(session, ihtiyac)
    for s in satirlar:
        cid = int(s.get("cari_id") or 0)
        kaynak = s.get("kaynak_turu")
        kod = unvan = None
        if cid > 0 and cid in harita:
            kod, unvan = harita[cid]
        alanlar = cari_gosterim(
            cari_id=cid,
            kaynak_turu=kaynak,
            kod=kod,
            unvan=unvan,
            coklu=bool(s.get("cari_coklu")),
        )
        satir_cari_alanlari_uygula(s, alanlar)


def bos_cari_alanlari(*, uygulanmaz: bool = False) -> dict[str, Any]:
    """Elle kurulan DEVIR/ODEME/ACILIS satırları için."""
    if uygulanmaz:
        return cari_gosterim(cari_id=0, kaynak_turu="EKSTRE_ODEME")
    return cari_gosterim(cari_id=0, kaynak_turu=None)
