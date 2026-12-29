"""Birden fazla ortak servis çağrısını tek veritabanı işleminde birleştirir.

Yalnız etkin bağlamda çalışır; masaüstünün normal oturum davranışını değiştirmez.
Ara bağlantıların commit/rollback işlemleri kayıt noktalarına dönüştürülür.
"""
from __future__ import annotations

import contextvars
import logging
import threading
from contextlib import contextmanager

from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

aktif = contextvars.ContextVar("ortak_veritabani_islemi", default=None)
LOG = logging.getLogger(__name__)
_kilit = threading.Lock()
_kurulu = False


def _sql(d, sql):
    cur = d["raw"].cursor()
    try:
        cur.execute(sql)
    finally:
        cur.close()


class _Proxy:
    def __init__(self, d):
        object.__setattr__(self, "_d", d)

    def commit(self):
        # Kesin commit yalnız dış işlem tamamlandığında yapılır.
        return None

    def rollback(self):
        return None

    def close(self):
        return None

    def __getattr__(self, ad):
        return getattr(self._d["raw"], ad)

    def __setattr__(self, ad, deger):
        if ad in ("autocommit", "isolation_level", "readonly"):
            if getattr(self._d["raw"], ad, None) == deger:
                return
            raise RuntimeError("Birleşik işlem sırasında bağlantı kipi değiştirilemez.")
        setattr(self._d["raw"], ad, deger)


def _baglam(conn):
    d = aktif.get()
    if d is None:
        return None
    dbapi = conn.connection.dbapi_connection if conn._dbapi_connection is not None else None
    if isinstance(dbapi, _Proxy) and dbapi._d is d:
        return d
    return None


def _basla(conn):
    d = _baglam(conn)
    if d is None:
        return
    d["sayac"] += 1
    ad = f"cin_birlesik_{d['sayac']}"
    _sql(d, f"SAVEPOINT {ad}")
    d["yigin"].append({"ad": ad, "conn": conn, "yazdi": False, "alt_yazdi": False})


def _bul(d, conn):
    for i in range(len(d["yigin"]) - 1, -1, -1):
        if d["yigin"][i]["conn"] is conn:
            return i
    return None


def _bitir(conn, geri):
    d = _baglam(conn)
    if d is None:
        return
    i = _bul(d, conn)
    if i is None:
        return
    e = d["yigin"][i]
    ust = d["yigin"][i + 1:]
    if ust:
        # İç içe olmayan bağlantı kapanışı: kesinleşmiş başka bir kaydı geri alma.
        if geri and (e["yazdi"] or e["alt_yazdi"]):
            d["bozuk"] = True
        if not geri:
            for alt in d["yigin"][:i]:
                alt["alt_yazdi"] = alt["alt_yazdi"] or e["yazdi"] or e["alt_yazdi"]
        # Bu kaydı kaldır; üstteki açık kayıt noktaları korunur.
        del d["yigin"][i]
        return
    try:
        if geri:
            if e["yazdi"] or e["alt_yazdi"]:
                if e["alt_yazdi"]:
                    # İç bağlantıda kesinleşmiş yazım varsa dış işlemi bütünüyle durdur.
                    d["bozuk"] = True
                _sql(d, f"ROLLBACK TO SAVEPOINT {e['ad']}")
            elif d["engine"].dialect.name == "postgresql":
                # PostgreSQL'de hata veren okuma da işlemi bozar; kayıt noktasına dön.
                _sql(d, f"ROLLBACK TO SAVEPOINT {e['ad']}")
        _sql(d, f"RELEASE SAVEPOINT {e['ad']}")
    except Exception:
        d["bozuk"] = True
        raise
    finally:
        d["yigin"].pop(i)
    if not geri and (e["yazdi"] or e["alt_yazdi"]):
        for alt in d["yigin"]:
            alt["alt_yazdi"] = True


def _commit(conn):
    _bitir(conn, False)


def _rollback(conn):
    _bitir(conn, True)


def _cursor(conn, cursor, statement, parameters, context, executemany):
    d = aktif.get()
    if d is None:
        return
    try:
        if _baglam(conn) is None:
            return
    except Exception:
        return
    s = statement.lstrip().upper()
    if s.startswith(("SELECT", "SHOW", "PRAGMA", "SAVEPOINT", "RELEASE", "ROLLBACK TO", "EXPLAIN")):
        # SELECT ... FOR UPDATE kilit alır; veri değiştirmez.
        if "FOR UPDATE" not in s:
            return
    i = _bul(d, conn)
    if i is not None:
        d["yigin"][i]["yazdi"] = True


def _kur():
    global _kurulu
    with _kilit:
        if _kurulu:
            return
        asil = Engine.raw_connection

        def raw_connection(self):
            d = aktif.get()
            if d is not None:
                eng = self
                if eng is d["engine"] or getattr(eng, "_proxied", None) is d["engine"]:
                    return d["pool"].connect()
            return asil(self)

        Engine.raw_connection = raw_connection
        event.listen(Engine, "begin", _basla)
        event.listen(Engine, "commit", _commit)
        event.listen(Engine, "rollback", _rollback)
        event.listen(Engine, "before_cursor_execute", _cursor)
        _kurulu = True


@contextmanager
def birlesik_islem(engine):
    mevcut = aktif.get()
    if mevcut is not None:
        if mevcut["engine"] is not engine:
            raise RuntimeError("Birleşik işlem sırasında firma veritabanı değiştirilemez.")
        yield mevcut
        return
    _kur()
    root = engine.raw_connection()
    raw = root.dbapi_connection
    d = {"engine": engine, "raw": raw, "sonra": [], "bozuk": False, "yigin": [], "sayac": 0}
    d["pool"] = NullPool(lambda: _Proxy(d), dialect=engine.dialect, reset_on_return=False)
    token = None
    basarili = False
    try:
        if engine.dialect.name == "sqlite":
            _sql(d, "BEGIN IMMEDIATE")
        elif engine.dialect.name == "postgresql":
            _sql(d, "SELECT pg_advisory_xact_lock(28122026, 6)")
        else:
            raise RuntimeError("Bu veritabanında birleşik işlem desteklenmiyor.")
        token = aktif.set(d)
        yield d
        if d["bozuk"]:
            raise ValueError("Birleşik işlemin bir aşaması başarısız oldu; kayıtların tamamı geri alındı.")
        aktif.reset(token)
        token = None
        raw.commit()
        basarili = True
    except BaseException:
        if token is not None:
            aktif.reset(token)
            token = None
        raw.rollback()
        raise
    finally:
        if token is not None:
            aktif.reset(token)
        root.close()
    if basarili:
        for fn in d["sonra"]:
            try:
                fn()
            except Exception:
                LOG.exception("Kesin kayıt sonrası yardımcı işlem tamamlanamadı.")


def sonra(fn) -> bool:
    d = aktif.get()
    if d is None:
        return False
    d["sonra"].append(fn)
    return True


def kaynak_kilitle(session, model, kimlik):
    """Kaynak sipariş/irsaliye satırını masaüstü ve mobil için aynı satır kilidiyle okur."""
    from sqlalchemy import select

    if kimlik is None:
        return None
    if session.get_bind().dialect.name != "postgresql":
        return session.get(model, int(kimlik))
    session.flush()
    return session.scalar(
        select(model).where(model.id == int(kimlik))
        .with_for_update().execution_options(populate_existing=True)
    )
