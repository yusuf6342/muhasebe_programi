"""Firma DB bağlantı havuzu koruması — iç içe / eşzamanlı checkout teşhisi.

Havuz boyutunu şişirmeden: checkout sayacı, durum özeti ve anlaşılır TimeoutError.
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from typing import Any, Generator

_LOG = logging.getLogger("havuz_koruma")
_lock = threading.Lock()
_aktif = 0
_zirve = 0
_son_timeout: dict[str, Any] | None = None


def checkout_sayaci() -> dict[str, Any]:
    with _lock:
        return {
            "aktif": _aktif,
            "zirve": _zirve,
            "son_timeout": dict(_son_timeout) if _son_timeout else None,
        }


def motor_havuz_durumu(engine) -> dict[str, Any]:
    ozet = checkout_sayaci()
    try:
        pool = getattr(engine, "pool", None)
        if pool is not None:
            ozet["pool_status"] = str(pool.status())
            ozet["pool_size"] = getattr(pool, "size", lambda: None)()
            ozet["checked_out"] = getattr(pool, "checkedout", lambda: None)()
            ozet["overflow"] = getattr(pool, "overflow", lambda: None)()
    except Exception:
        pass
    return ozet


def timeout_mesaji(exc: BaseException | None = None) -> str:
    durum = checkout_sayaci()
    return (
        "Veritabanı bağlantı havuzu dolu (eşzamanlı işlem sınırı).\n"
        "Başka bir ekran/arka plan işlemi bitene kadar bekleyin, "
        "sonra tekrar deneyin.\n\n"
        f"Aktif checkout: {durum.get('aktif')} · zirve: {durum.get('zirve')}\n"
        "Kayıt yarım bırakılmaz; program açık kalır."
        + (f"\n\n({exc})" if exc else "")
    )


def timeout_mu(exc: BaseException | None) -> bool:
    if exc is None:
        return False
    metin = f"{type(exc).__name__}: {exc}".casefold()
    return "queuepool" in metin or "connection timed out" in metin or "timeout 30" in metin


@contextmanager
def checkout_izle(etiket: str = "") -> Generator[None, None, None]:
    global _aktif, _zirve, _son_timeout
    t0 = time.monotonic()
    with _lock:
        _aktif += 1
        if _aktif > _zirve:
            _zirve = _aktif
        anlik = _aktif
    if anlik >= 4:
        _LOG.warning("havuz checkout yüksek: aktif=%s etiket=%s", anlik, etiket or "-")
    try:
        yield
    except Exception as exc:
        if timeout_mu(exc):
            with _lock:
                _son_timeout = {
                    "etiket": etiket,
                    "aktif": anlik,
                    "sure_sn": round(time.monotonic() - t0, 3),
                    "hata": str(exc)[:300],
                }
            _LOG.error(
                "QueuePool timeout etiket=%s aktif=%s: %s",
                etiket,
                anlik,
                exc,
            )
        raise
    finally:
        with _lock:
            _aktif = max(0, _aktif - 1)
