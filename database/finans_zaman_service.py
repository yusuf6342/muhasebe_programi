"""Finans hareketlerinin işlem saati ve teknik kayıt zamanı.

Ayrı tablo eski finans satırlarını değiştirmez. Eski hareketler için kayıt üretilmez.
"""
from __future__ import annotations

import weakref
from datetime import date, datetime, timezone

from sqlalchemy import DateTime, Integer, String, delete, event, func, inspect, select
from sqlalchemy.orm import Mapped, Session, mapped_column
from sqlalchemy.sql.dml import Delete

from database.database import Base
from database.islem_saati import ISTANBUL, saat_sec
from database.models.finans import FinansHareketi


class FinansHareketZamani(Base):
    __tablename__ = "finans_hareket_zamanlari"

    finans_hareket_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    belge_no: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    hareket_turu: Mapped[str] = mapped_column(String(50), nullable=False)
    islem_saati: Mapped[str | None] = mapped_column(String(8), nullable=True)
    kayit_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    guncelleme_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    kaynak: Mapped[str] = mapped_column(String(20), nullable=False, default="islem")


_hazir = weakref.WeakKeyDictionary()
_T = FinansHareketZamani.__table__
_F = FinansHareketi.__table__


def _motor(conn):
    return getattr(conn, "engine", conn)


def tablo_var(conn, olustur=False) -> bool:
    motor = _motor(conn)
    try:
        if _hazir.get(motor):
            return True
    except TypeError:
        pass
    var = inspect(conn).has_table(_T.name)
    if not var and olustur:
        _T.create(bind=conn, checkfirst=True)
        var = True
    if var:
        try:
            _hazir[motor] = True
        except TypeError:
            pass
    return var


def simdi(conn) -> datetime:
    if conn.dialect.name == "postgresql":
        z = conn.execute(select(func.clock_timestamp())).scalar()
        if z.tzinfo is None:
            z = z.replace(tzinfo=timezone.utc)
        return z.astimezone(ISTANBUL).replace(tzinfo=None)
    return datetime.now(ISTANBUL).replace(tzinfo=None)


def _durum(session) -> dict:
    return session.info.setdefault("_finans_zaman", {"onceki": {}, "yeni": {}, "simdi": None})


def _hatirla(session, conn, rows):
    d = _durum(session)
    for r in rows:
        z = None
        if tablo_var(conn):
            z = conn.execute(
                select(_T).where(_T.c.finans_hareket_id == int(r["id"]))
            ).mappings().first()
            if z is not None:
                conn.execute(delete(_T).where(_T.c.finans_hareket_id == int(r["id"])))
        if z is not None and (z["belge_no"] != r["belge_no"] or z["hareket_turu"] != r["hareket_turu"]):
            z = None
        saat = z["islem_saati"] if z is not None else None
        if z is None:
            from database.tahsilat_saati import belge_saatleri

            with session.no_autoflush:
                saat = belge_saatleri(session, [r["belge_no"]]).get(r["belge_no"])
        d["onceki"].setdefault((r["belge_no"], r["hareket_turu"]), []).append({
            "islem_saati": saat,
            "kayit_zamani": z["kayit_zamani"] if z is not None else None,
            "kaynak": z["kaynak"] if z is not None else "eski",
        })


@event.listens_for(Session, "before_flush")
def _flush_oncesi(session, _ctx, _instances):
    ilgili = any(isinstance(o, FinansHareketi) for o in session.new) or any(
        isinstance(o, FinansHareketi) for o in session.deleted
    ) or any(isinstance(o, FinansHareketi) for o in session.dirty)
    if not ilgili:
        return
    conn = session.connection()
    conn.info["_finans_zaman_oturum"] = weakref.ref(session)
    if any(isinstance(o, FinansHareketi) for o in session.new):
        tablo_var(conn, olustur=True)


def _aktif_oturum(conn, target=None):
    if target is not None:
        from sqlalchemy.orm import object_session

        s = object_session(target)
        if s is not None:
            return s
    ref = conn.info.get("_finans_zaman_oturum")
    return ref() if ref is not None else None


@event.listens_for(FinansHareketi, "after_insert")
def _eklendi(mapper, conn, target):
    session = _aktif_oturum(conn, target)
    if session is None:
        return
    if not tablo_var(conn, olustur=True):
        return
    d = _durum(session)
    if d["simdi"] is None:
        d["simdi"] = simdi(conn)
    z = d["simdi"]
    no = target.belge_no or ""
    tur = target.hareket_turu or ""
    onceki = d["onceki"].get((no, tur))
    if onceki:
        p = onceki.pop(0)
        veri = {
            "islem_saati": p["islem_saati"],
            "kayit_zamani": p["kayit_zamani"],
            "guncelleme_zamani": z,
            "kaynak": p["kaynak"],
        }
    else:
        aktarim = no.upper().startswith("EVB-") or bool(session.info.get("finans_aktarim"))
        tarih = target.tarih
        if isinstance(tarih, datetime):
            tarih = tarih.date()
        saat = None
        if not aktarim and isinstance(tarih, date) and tarih == z.date():
            saat = z.strftime("%H:%M:%S")
        veri = {
            "islem_saati": saat,
            "kayit_zamani": z,
            "guncelleme_zamani": None,
            "kaynak": "aktarim" if aktarim else ("islem" if saat else "geri_tarih"),
        }
    conn.execute(delete(_T).where(_T.c.finans_hareket_id == int(target.id)))
    conn.execute(_T.insert().values(
        finans_hareket_id=int(target.id), belge_no=no, hareket_turu=tur, **veri
    ))


@event.listens_for(FinansHareketi, "before_delete")
def _silindi(mapper, conn, target):
    session = _aktif_oturum(conn, target)
    if session is None:
        return
    _hatirla(session, conn, [{
        "id": int(target.id), "belge_no": target.belge_no or "",
        "hareket_turu": target.hareket_turu or "",
    }])


@event.listens_for(FinansHareketi, "after_update")
def _guncellendi(mapper, conn, target):
    if not tablo_var(conn):
        return
    z = conn.execute(select(_T.c.finans_hareket_id).where(
        _T.c.finans_hareket_id == int(target.id))).first()
    if z is not None:
        conn.execute(_T.update().where(_T.c.finans_hareket_id == int(target.id)).values(
            belge_no=target.belge_no or "", hareket_turu=target.hareket_turu or "",
            guncelleme_zamani=simdi(conn),
        ))


@event.listens_for(Session, "do_orm_execute")
def _toplu_silme(state):
    stmt = state.statement
    if not isinstance(stmt, Delete):
        return
    if getattr(stmt.table, "name", None) != "finans_hareketleri":
        return
    session = state.session
    conn = session.connection()
    q = select(_F.c.id, _F.c.belge_no, _F.c.hareket_turu)
    for kosul in stmt._where_criteria:
        q = q.where(kosul)
    rows = [dict(r) for r in conn.execute(q.order_by(_F.c.id)).mappings().all()]
    if rows:
        _hatirla(session, conn, rows)


@event.listens_for(Session, "after_soft_rollback")
def _geri_alindi(session, _transaction):
    try:
        _hazir.pop(_motor(session.get_bind()), None)
    except Exception:
        pass


@event.listens_for(Session, "after_transaction_end")
def _islem_bitti(session, transaction):
    if transaction.parent is None:
        session.info.pop("_finans_zaman", None)


def hareket_zamanlari(session, hareketler) -> dict[int, dict]:
    """Finans hareketi kimliği → saat ayrıntısı. Salt okunur."""
    from database.tahsilat_saati import belge_saatleri

    hareketler = list(hareketler or [])
    if not hareketler:
        return {}
    conn = session.connection()
    kayitli = {}
    ids = [int(h.id) for h in hareketler]
    if tablo_var(conn):
        for i in range(0, len(ids), 500):
            for r in conn.execute(select(_T).where(_T.c.finans_hareket_id.in_(ids[i:i + 500]))).mappings():
                kayitli[int(r["finans_hareket_id"])] = dict(r)

    eski = []
    sonuc = {}
    nolar = sorted({h.belge_no for h in hareketler if h.belge_no})
    saatler = {}
    makbuzlar = {}
    from database.models.finans import KasaMakbuzu

    for i in range(0, len(nolar), 500):
        parca = nolar[i:i + 500]
        saatler.update(belge_saatleri(session, parca))
        for no, saat in session.execute(
            select(KasaMakbuzu.belge_no, KasaMakbuzu.islem_saati).where(KasaMakbuzu.belge_no.in_(parca))
        ):
            makbuzlar[(no or "").strip()] = saat_sec(saat)
    for h in hareketler:
        z = kayitli.get(int(h.id))
        if z is not None and (z["belge_no"] != (h.belge_no or "") or z["hareket_turu"] != (h.hareket_turu or "")):
            z = None
        no = (h.belge_no or "").strip()
        if z is not None:
            saat = saat_sec(z["islem_saati"])
            if no in makbuzlar and (h.hareket_turu or "") in ("TAHSİLAT MAKBUZU", "ÖDEME MAKBUZU"):
                # Kullanıcının makbuzda belirttiği saat (veya bilinmiyor) esastır.
                saat = saatler.get(no)
            elif (h.hareket_turu or "") in ("FATURA TAHSİLATI", "CARİ TAHSİLAT", "CARİ ÖDEME"):
                saat = saat or saatler.get(no)
            sonuc[int(h.id)] = {
                "islem_saati": saat,
                "kayit_zamani": z["kayit_zamani"],
                "guncelleme_zamani": z["guncelleme_zamani"],
                "kaynak": z["kaynak"],
            }
        else:
            eski.append(h)

    if eski:
        for h in eski:
            sonuc[int(h.id)] = {
                "islem_saati": saatler.get((h.belge_no or "").strip()),
                "kayit_zamani": None,
                "guncelleme_zamani": None,
                "kaynak": "eski",
            }
    return sonuc


def teknik_kayit_zamani(session, h) -> datetime | None:
    """Eski evrakın yalnız teknik ilk kayıt zamanı; işlem saati olarak kullanılmaz."""
    from database.models.finans import FinansEvrakKimligi

    k = session.scalar(select(FinansEvrakKimligi).where(
        FinansEvrakKimligi.belge_no == h.belge_no,
        FinansEvrakKimligi.kaynak == "evrak",
    ).order_by(FinansEvrakKimligi.id).limit(1))
    if k is not None and k.olusturma_tarihi:
        return k.olusturma_tarihi
    from database.models.genel_muhasebe import MuhasebeBelgeDurumu

    m = session.scalar(select(MuhasebeBelgeDurumu).where(
        MuhasebeBelgeDurumu.belge_no == h.belge_no
    ).order_by(MuhasebeBelgeDurumu.id).limit(1))
    return getattr(m, "olusturma_tarihi", None) if m is not None else None
