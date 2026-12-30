"""Stok listesi ve raporları için ortak aktiflik kapsamı.

Kapsam yalnız ``StokKarti.aktif`` alanından okunur; silinmiş kartlar hiçbir kapsama girmez.
Boş veya tanımsız değer güvenli varsayılan olan aktif görünüme düşer.
"""

from __future__ import annotations

from sqlalchemy import or_, select

AKTIF = "aktif"
PASIF = "pasif"
TUMU = "tumu"

ETIKETLER = {
    AKTIF: "Yalnızca aktif stoklar",
    PASIF: "Sadece pasif stoklar",
    TUMU: "Tüm stoklar",
}

DURUM_KOLONU = "stok_durumu"
DURUM_BASLIGI = "Stok Durumu"
GUNCEL_DURUM_NOTU = "Stok Durumu kartın güncel aktiflik durumudur"

_ESLEME = {
    "aktif": AKTIF,
    "pasif": PASIF,
    "tumu": TUMU,
    "tümü": TUMU,
}


def kapsam_coz(deger=None) -> str:
    if deger is None:
        return AKTIF
    return _ESLEME.get(str(deger).strip().lower(), AKTIF)


def kapsam_etiketi(deger=None) -> str:
    return ETIKETLER[kapsam_coz(deger)]


def silinmemis_kosulu():
    from database.models.stok import StokKarti

    return or_(StokKarti.is_deleted.is_(False), StokKarti.is_deleted.is_(None))


def kapsam_kosullari(deger=None) -> tuple:
    from database.models.stok import StokKarti

    kapsam = kapsam_coz(deger)
    if kapsam == TUMU:
        return (silinmemis_kosulu(),)
    return (silinmemis_kosulu(), StokKarti.aktif.is_(kapsam == AKTIF))


def kapsam_idleri(deger=None):
    """Hareket sorgularında ``stok_id.in_(...)`` için alt sorgu."""
    from database.models.stok import StokKarti

    return select(StokKarti.id).where(*kapsam_kosullari(deger))


def kapsam_kodlari(deger=None):
    from database.models.stok import StokKarti

    return select(StokKarti.stok_kodu).where(*kapsam_kosullari(deger))


def kapsamda_mi(kart, deger=None) -> bool:
    if kart is None or bool(getattr(kart, "is_deleted", False)):
        return False
    kapsam = kapsam_coz(deger)
    if kapsam == TUMU:
        return True
    aktif = getattr(kart, "aktif", None)
    if aktif is None:
        return False
    return bool(aktif) is (kapsam == AKTIF)


def satir_kapsamda_mi(kart, deger=None) -> bool:
    """Hareket/belge satırı kapsamı. Kartı bulunamayan satır varsayılan ve tüm görünümde kalır."""
    if kart is None:
        return kapsam_coz(deger) != PASIF
    return kapsamda_mi(kart, deger)


def durum_metni(aktif) -> str:
    """Kartın güncel durumu. Bilinmeyen değer tahmin edilmez."""
    if aktif is None:
        return "—"
    return "Aktif" if bool(aktif) else "Pasif"


def kart_durumu(kart) -> str:
    if kart is None:
        return "—"
    return durum_metni(getattr(kart, "aktif", None))


def durum_haritasi(session, idler=None) -> dict[int, str]:
    from database.models.stok import StokKarti

    q = select(StokKarti.id, StokKarti.aktif)
    if idler is not None:
        idler = [int(i) for i in idler if i is not None]
        if not idler:
            return {}
        q = q.where(StokKarti.id.in_(idler))
    return {int(i): durum_metni(a) for i, a in session.execute(q).all()}


def kod_durum_haritasi(session, kapsam=None) -> dict[str, str]:
    from database.models.stok import StokKarti

    q = select(StokKarti.stok_kodu, StokKarti.aktif).where(*kapsam_kosullari(kapsam))
    return {(k or "").strip(): durum_metni(a) for k, a in session.execute(q).all()}


def onbellek_kapsami() -> tuple:
    """Arama önbelleklerini firma, kullanıcı ve yetki bazında ayıran anahtar."""
    try:
        from database import database as db

        motor = getattr(db, "engine", None)
        url = str(getattr(motor, "url", "") or "")
    except Exception:
        url = ""
    try:
        from database.session_manager import oturum

        return (
            url,
            oturum.company_id,
            oturum.firma_kodu,
            oturum.db_path,
            oturum.user_id,
            oturum.role_kod,
            frozenset(oturum.permissions or ()),
        )
    except Exception:
        return (url,)
