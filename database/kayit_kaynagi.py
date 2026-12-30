"""Satış faturası ve makbuzun ilk kayıt kaynağı: kullanıcı, kanal ve istemci.

Yalnız belgenin ilk kaydıyla aynı veritabanı işleminde yazılır. Düzenleme ve tekrar
gönderim bu bilgiyi değiştirmez; eski kayıtlara geriye dönük damga yazılmaz.
"""
from __future__ import annotations

import contextvars
import socket
import weakref
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import Column, Integer, MetaData, String, Table, UniqueConstraint, delete, insert, select

from database.islem_saati import ISTANBUL

ESKI = "Bilinmiyor / Eski kayıt"
CIHAZ_YOK = "Bilinmiyor"
SATIS = "satis_fatura"
MAKBUZ = "kasa_makbuz"
KANALLAR = {"mobil": "Mobil", "pc": "PC", "hizli_satis": "Hızlı Satış", "aktarim": "Aktarım"}
TERCIHLER = {"sonra_tahsilat": "Faturadan Sonra Tahsilat", "acik_hesap": "Açık Hesap"}

meta = MetaData()
tablo = Table(
    "belge_kayit_kaynaklari", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("belge_turu", String(30), nullable=False),
    Column("belge_id", Integer, nullable=False),
    Column("belge_izi", String(40), nullable=False),
    Column("firma_id", Integer),
    Column("kullanici_id", Integer),
    Column("kullanici_adi", String(80)),
    Column("kullanici_ad_soyad", String(120)),
    Column("kanal", String(20), nullable=False),
    Column("cihaz_id", String(80)),
    Column("cihaz_adi", String(120)),
    Column("kayit_zamani", String(40), nullable=False),
    Column("tahsilat_tercihi", String(20)),
    UniqueConstraint("belge_turu", "belge_id", name="uq_belge_kayit_kaynagi"),
)

_baglam = contextvars.ContextVar("kayit_kaynagi", default=None)
_hazir_motorlar: weakref.WeakSet = weakref.WeakSet()


def schema_hazirla(motor) -> None:
    """Eksik tabloyu ekler; mevcut kayıtlara dokunmaz."""
    if getattr(getattr(motor, "dialect", None), "name", "") == "postgresql":
        from sqlalchemy import inspect, text

        if not inspect(motor).has_table(tablo.name):
            with motor.begin() as conn:
                conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('cin_ek_sema'))"))
                tablo.create(conn, checkfirst=True)
    else:
        tablo.create(bind=motor, checkfirst=True)
    _hazir_motorlar.add(motor)


def _var(session) -> bool:
    bind = session.get_bind()
    motor = getattr(bind, "engine", bind)
    if motor in _hazir_motorlar:
        return True
    from sqlalchemy import inspect

    if inspect(session.connection()).has_table(tablo.name):
        _hazir_motorlar.add(motor)
        return True
    return False


@contextmanager
def baglam(kanal: str, *, cihaz_id=None, cihaz_adi=None, tahsilat_tercihi=None, firma_id=None):
    """Doğrulanmış oturumdan gelen kaynak bilgisi; istek gövdesinden doldurulmaz."""
    token = _baglam.set({"kanal": kanal, "cihaz_id": cihaz_id, "cihaz_adi": cihaz_adi,
                         "tahsilat_tercihi": tahsilat_tercihi, "firma_id": firma_id})
    try:
        yield
    finally:
        _baglam.reset(token)


def _iz(belge) -> str:
    z = getattr(belge, "olusturma_tarihi", None)
    if z is None:
        return ""
    if z.tzinfo is not None:
        z = z.astimezone(timezone.utc).replace(tzinfo=None)
    return z.replace(microsecond=0).isoformat()


def _pc_adi() -> str | None:
    try:
        return (socket.gethostname() or "").strip()[:120] or None
    except OSError:
        return None


def damgala(session, belge_turu: str, belge, *, kanal: str | None = None, cihaz_adi: str | None = None) -> None:
    """İlk kaydın işlemi içinde çağrılır. Hata işlemin tamamını geri alır."""
    from database.makbuz_kayit_bilgisi import sunucu_zamani
    from database.session_manager import oturum

    b = _baglam.get()
    if not _var(session):
        if b and b["kanal"] == "mobil":
            raise RuntimeError("Kayıt kaynağı tablosu hazır değil.")
        return
    if b:
        kanal, cihaz_id, cihaz_adi = b["kanal"], b["cihaz_id"], b["cihaz_adi"]
        tercih = b["tahsilat_tercihi"] if belge_turu == SATIS else None
        firma = b["firma_id"] or oturum.company_id
    else:
        kanal = kanal or "pc"
        cihaz_id, tercih, firma = None, None, oturum.company_id
        cihaz_adi = cihaz_adi or _pc_adi()
    hesap = (oturum.kullanici_adi or "").strip() or None
    ad = (oturum.ad_soyad or "").strip() or hesap
    conn = session.connection()
    # Silinmiş belgenin kimliği yeniden kullanılırsa eski iz yeni belgeye geçmez.
    conn.execute(delete(tablo).where(tablo.c.belge_turu == belge_turu, tablo.c.belge_id == int(belge.id)))
    conn.execute(insert(tablo).values(
        belge_turu=belge_turu, belge_id=int(belge.id), belge_izi=_iz(belge), firma_id=firma,
        kullanici_id=oturum.user_id, kullanici_adi=hesap, kullanici_ad_soyad=ad,
        kanal=kanal, cihaz_id=cihaz_id, cihaz_adi=(cihaz_adi or None) and str(cihaz_adi)[:120],
        kayit_zamani=sunucu_zamani(session).isoformat(), tahsilat_tercihi=tercih,
    ))


def _kayitlar(session, belge_turu, idler) -> dict[int, dict]:
    idler = [int(i) for i in idler if i]
    if not idler or not _var(session):
        return {}
    sonuc = {}
    for i in range(0, len(idler), 500):
        for r in session.execute(select(tablo).where(
                tablo.c.belge_turu == belge_turu, tablo.c.belge_id.in_(idler[i:i + 500]))).mappings():
            sonuc[int(r["belge_id"])] = dict(r)
    return sonuc


def _zaman(metin):
    try:
        z = datetime.fromisoformat(metin)
    except (TypeError, ValueError):
        return None
    if z.tzinfo is None:
        z = z.replace(tzinfo=timezone.utc)
    return z.astimezone(ISTANBUL)


def _gorunum(belge, r) -> dict:
    eski_ad = (getattr(belge, "created_by_full_name", None) or getattr(belge, "created_by_username", None) or "").strip()
    if r is None or r["belge_izi"] != _iz(belge):
        return {"kullanici": eski_ad or ESKI, "kullanici_id": getattr(belge, "created_by_user_id", None),
                "kanal": None, "kaynak": ESKI, "cihaz": ESKI, "kayit_zamani": None,
                "tahsilat_tercihi": None, "eski": True}
    return {
        "kullanici": r["kullanici_ad_soyad"] or r["kullanici_adi"] or ESKI,
        "kullanici_id": r["kullanici_id"],
        "kanal": r["kanal"],
        "kaynak": KANALLAR.get(r["kanal"], r["kanal"]),
        "cihaz": r["cihaz_adi"] or CIHAZ_YOK,
        "kayit_zamani": _zaman(r["kayit_zamani"]),
        "tahsilat_tercihi": r["tahsilat_tercihi"],
        "eski": False,
    }


def toplu(session, belge_turu: str, belgeler) -> dict[int, dict]:
    belgeler = list(belgeler)
    kayitlar = _kayitlar(session, belge_turu, [b.id for b in belgeler])
    return {int(b.id): _gorunum(b, kayitlar.get(int(b.id))) for b in belgeler}


def oku(session, belge_turu: str, belge) -> dict:
    v = _gorunum(belge, _kayitlar(session, belge_turu, [belge.id]).get(int(belge.id)))
    son = getattr(belge, "updated_at", None)
    v["son_duzenleyen"] = (getattr(belge, "updated_by_full_name", None)
                           or getattr(belge, "updated_by_username", None) or None) if son else None
    if son is not None and belge_turu == MAKBUZ:
        from database.makbuz_kayit_bilgisi import _istanbul

        son = _istanbul(son)
    v["son_duzenleme"] = son
    return v


def satis_kaynaklari(idler) -> dict[int, dict]:
    from database.database import get_session
    from database.models.satis_faturasi import SatisFaturasi

    idler = sorted({int(i) for i in idler if i})
    if not idler:
        return {}
    sonuc = {}
    with get_session() as s:
        for i in range(0, len(idler), 500):
            satirlar = s.execute(select(
                SatisFaturasi.id, SatisFaturasi.olusturma_tarihi, SatisFaturasi.created_by_user_id,
                SatisFaturasi.created_by_username, SatisFaturasi.created_by_full_name,
            ).where(SatisFaturasi.id.in_(idler[i:i + 500]))).all()
            sonuc.update(toplu(s, SATIS, satirlar))
    return sonuc


def ozet_metni(v: dict, giren: str = "Satışı Giren") -> str:
    return f'{giren}: {v["kullanici"]} — Kaynak: {v["kaynak"]} — Cihaz: {v["cihaz"]}'
