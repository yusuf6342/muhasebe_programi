"""Ortak alt pencere kapanışı ve üst ekrana dönüş.

Talimat: kapanan alt ekran ana uygulamayı küçültmesin / gizlemesin / yok etmesin;
geçerli çağıran (veya ana panel) bir kez görünür ve etkileşimli kalsın.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable


def ust_pencereyi_geri_yukle(
    ust: tk.Misc | None,
    *,
    sayfa: str | None = None,
    odak: tk.Misc | None = None,
    kullanici_iconic_koru: bool = False,
) -> None:
    """Çağıran / ana pencereyi bir kez görünür ve etkin yap.

    ``kullanici_iconic_koru=True`` ise kullanıcı bilerek küçülttüyse zorla açılmaz
    (yalnız lift denenmez); varsayılan False: alt ekran yüzünden iconic kaldıysa açılır.
    """
    if ust is None:
        return
    try:
        if not ust.winfo_exists():
            return
    except tk.TclError:
        return

    durum = ""
    try:
        durum = str(ust.state() or "")
    except tk.TclError:
        pass

    if durum == "iconic" and not kullanici_iconic_koru:
        try:
            ust.deiconify()
        except tk.TclError:
            pass
    elif durum == "withdrawn":
        # Uygulama kendi withdraw'ı — oturum/giriş dışı beklenmez; yine de aç
        try:
            ust.deiconify()
        except tk.TclError:
            pass

    try:
        ust.lift()
    except tk.TclError:
        pass
    try:
        ust.focus_force()
    except tk.TclError:
        pass

    if sayfa and hasattr(ust, "sayfa_goster"):
        try:
            ust.sayfa_goster(sayfa, ust_duzey=True)
        except TypeError:
            try:
                ust.sayfa_goster(sayfa)
            except Exception:
                pass
        except Exception:
            pass

    if odak is not None:
        try:
            if odak.winfo_exists():
                odak.focus_set()
        except tk.TclError:
            pass
    else:
        try:
            ust.lift()
        except tk.TclError:
            pass


def grab_guvenli_birak(win: tk.Misc) -> None:
    """Pencerenin veya içindeki açık listenin grab'ini bırakır; başka pencereninkine dokunmaz.

    Combobox listesi (``...popdown``) Tkinter'da kayıtlı olmadığından ``grab_current()``
    KeyError verir ve kapanış yarıda kalırdı; bu yüzden Tk yolu ile karşılaştırılır.
    """
    try:
        yol = str(win)
        for tutan in win.tk.splitlist(win.tk.call("grab", "current")):
            tutan = str(tutan)
            if tutan == yol or tutan.startswith(yol + "."):
                win.tk.call("grab", "release", tutan)
    except tk.TclError:
        pass


def alt_pencereyi_kapat(
    win: tk.Misc,
    *,
    onay_fn: Callable[[], bool] | None = None,
    donus: bool = True,
    sayfa: str | None = None,
    odak: tk.Misc | None = None,
) -> str:
    """
    Dönüş: ``kapandi`` | ``vazgecildi`` | ``tekrar`` | ``basarisiz``.
    Yalnız ``win`` yok edilir; ``ust`` (master) korunur.
    """
    if getattr(win, "_kapanis_isleniyor", False):
        return "tekrar"
    if onay_fn is not None:
        try:
            if onay_fn() is False:
                return "vazgecildi"
        except Exception:
            return "basarisiz"

    try:
        setattr(win, "_kapanis_isleniyor", True)
    except Exception:
        pass

    ust = None
    try:
        ust = win.master
    except Exception:
        ust = None

    grab_guvenli_birak(win)
    try:
        win.destroy()
    except tk.TclError:
        return "basarisiz"

    if donus:
        ust_pencereyi_geri_yukle(ust, sayfa=sayfa, odak=odak)
    return "kapandi"


def kapanis_protokol_bagla(
    win: tk.Misc,
    kapat_fn: Callable[[], object],
    *,
    escape: bool = True,
) -> None:
    """X / WM_DELETE (ve isteğe bağlı Esc) tek kapanış fonksiyonuna bağlanır."""

    def _handler(_event=None):
        if getattr(win, "_kapanis_isleniyor", False):
            return "break"
        kapat_fn()
        return "break"

    try:
        win.protocol("WM_DELETE_WINDOW", lambda: kapat_fn())
    except tk.TclError:
        pass
    if escape:
        try:
            win.bind("<Escape>", _handler)
        except tk.TclError:
            pass


def destroy_ust_geri_yukle(
    win: tk.Misc,
    *,
    super_destroy: Callable[[], object] | None = None,
    sayfa: str | None = None,
    odak: tk.Misc | None = None,
) -> None:
    """Toplevel ``destroy`` gövdesi: grab bırak → yok et → master'ı geri yükle.

    ``super_destroy`` verilmezse ``win.destroy`` çağrılmaz (zaten destroy içindeyken
    ``super().destroy`` geçirin). Verilirse önce o çalışır.
    """
    if getattr(win, "_kapanis_ust_yuklendi", False):
        if super_destroy is not None:
            super_destroy()
        return
    ust = None
    try:
        ust = win.master
    except Exception:
        ust = None
    grab_guvenli_birak(win)
    try:
        setattr(win, "_kapanis_ust_yuklendi", True)
    except Exception:
        pass
    if super_destroy is not None:
        super_destroy()
    ust_pencereyi_geri_yukle(ust, sayfa=sayfa, odak=odak)
