"""Açık kâr raporlarını kaynak veri değişince yeniler."""

from __future__ import annotations

import tkinter as tk

from database.kar_zarar_izleme import kar_zarar_imzasi
from ui_bg import arka_planda

_ARALIK_MS = 10000


def rapor_izle(widget, yenile, *, yalniz_satis: bool = False, aralik_ms: int = _ARALIK_MS) -> dict:
    durum = {"imza": None, "suruyor": False, "kapali": False, "id": None}

    def _canli() -> bool:
        try:
            return not durum["kapali"] and bool(widget.winfo_exists())
        except tk.TclError:
            return False

    def _kapan(e):
        if e.widget is widget:
            durum["kapali"] = True
            if durum["id"]:
                try:
                    widget.after_cancel(durum["id"])
                except tk.TclError:
                    pass

    def _geldi(imza):
        durum["suruyor"] = False
        if not _canli():
            return
        imza = imza[0] if yalniz_satis else imza
        onceki, durum["imza"] = durum["imza"], imza
        if onceki is not None and onceki != imza:
            yenile()

    def _yok(_h):
        durum["suruyor"] = False

    def _tik():
        durum["id"] = None
        if not _canli():
            return
        if not durum["suruyor"]:
            durum["suruyor"] = True
            arka_planda(widget, kar_zarar_imzasi, on_ok=_geldi, on_err=_yok)
        durum["id"] = widget.after(aralik_ms, _tik)

    widget.bind("<Destroy>", _kapan, add="+")
    durum["id"] = widget.after(500, _tik)
    return durum
