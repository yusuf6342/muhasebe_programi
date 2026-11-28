"""Tkinter UI'yi dondurmadan arka planda iş çalıştırma."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

_LOG = logging.getLogger("ui_bg")


def arka_planda(
    widget,
    is_fn: Callable[[], Any],
    on_ok: Callable[[Any], None] | None = None,
    on_err: Callable[[BaseException], None] | None = None,
    *,
    timeout_s: float | None = None,
    on_timeout: Callable[[], None] | None = None,
) -> None:
    """is_fn'i daemon thread'de çalıştır; sonucu ana thread'de uygula.

    Tk ``after`` başka thread'den güvenilir değil. Sonuçlar kuyruğa yazılır;
    ``after`` yalnız ana thread poll ile planlanır (worker ``after`` çağırmaz).
    """

    if widget is None:
        return

    q: queue.SimpleQueue = getattr(widget, "_ui_bg_q", None)
    if q is None:
        q = queue.SimpleQueue()
        widget._ui_bg_q = q
        widget._ui_bg_pending = 0

    teslim_kilidi = threading.Lock()
    teslim_edildi = False

    def _drain() -> None:
        try:
            if not widget.winfo_exists():
                return
        except Exception:
            return
        while True:
            try:
                kind, cb, payload = q.get_nowait()
            except queue.Empty:
                break
            try:
                widget._ui_bg_pending = max(0, int(getattr(widget, "_ui_bg_pending", 0)) - 1)
            except Exception:
                pass
            if cb is None:
                continue
            try:
                if kind == "timeout":
                    cb()
                elif kind == "ok":
                    cb(payload)
                else:
                    cb(payload)
            except Exception:
                _LOG.exception("ui_bg callback hatası kind=%s", kind)
        try:
            if int(getattr(widget, "_ui_bg_pending", 0)) > 0 and widget.winfo_exists():
                widget.after(15, _drain)
        except Exception:
            return

    def _poll_baslat() -> None:
        try:
            if not widget.winfo_exists():
                return
            widget.after(15, _drain)
        except Exception:
            return

    try:
        widget._ui_bg_pending = int(getattr(widget, "_ui_bg_pending", 0)) + 1
    except Exception:
        pass
    _poll_baslat()

    def _teslim(kind: str, cb, payload) -> bool:
        nonlocal teslim_edildi
        with teslim_kilidi:
            if teslim_edildi:
                return False
            teslim_edildi = True
        q.put((kind, cb, payload))
        return True

    def _calistir() -> None:
        try:
            sonuc = is_fn()
        except BaseException as exc:  # noqa: BLE001
            _teslim("err", on_err, exc)
        else:
            _teslim("ok", on_ok, sonuc)

    threading.Thread(target=_calistir, daemon=True, name="ui_bg").start()

    if timeout_s is not None and timeout_s > 0:
        baslangic = time.monotonic()
        sinir = float(timeout_s)

        def _timeout_tick() -> None:
            try:
                if not widget.winfo_exists():
                    return
            except Exception:
                return
            with teslim_kilidi:
                bitti = teslim_edildi
            if bitti:
                return
            if time.monotonic() - baslangic < sinir:
                try:
                    widget.after(200, _timeout_tick)
                except Exception:
                    return
                return

            def _timeout_cb() -> None:
                if on_timeout is not None:
                    on_timeout()
                elif on_err is not None:
                    on_err(TimeoutError(f"İşlem {sinir:.0f} sn içinde tamamlanmadı."))

            _teslim(
                "timeout",
                _timeout_cb if (on_timeout or on_err) else None,
                None,
            )

        try:
            widget.after(200, _timeout_tick)
        except Exception:
            pass


def ui_guncelle(widget, fn: Callable[[], None]) -> None:
    """Worker thread içinden güvenli UI güncellemesi."""

    def _guvenli() -> None:
        try:
            if widget is not None and widget.winfo_exists():
                fn()
        except Exception:
            return

    try:
        if widget is not None and widget.winfo_exists():
            widget.after(0, _guvenli)
            return
    except Exception:
        pass
    arka_planda(widget, lambda: True, on_ok=lambda _r: _guvenli())
