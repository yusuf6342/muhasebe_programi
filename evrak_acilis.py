"""Evrak açılışında ortak koruma: çift açılış, yarım kalan pencere ve hata bildirimi."""

from __future__ import annotations

import functools
import inspect
import logging
import time
import tkinter as tk
from tkinter import messagebox

_LOG = logging.getLogger("evrak_acilis")
_ACIK: dict[tuple, tk.Misc] = {}
_SURUYOR: set[tuple] = set()


def acik_pencereler(parent) -> set[str]:
    try:
        return {str(w) for w in parent.winfo_children() if isinstance(w, tk.Toplevel)}
    except (AttributeError, tk.TclError):
        return set()


def acilis_hatasi(parent, baslik: str, kimlik, hata: BaseException, onceki: set[str] | None = None) -> None:
    """Yarım kurulan (görünmez, odağı tutan) pencereyi kapatır ve hatayı gösterir."""
    _LOG.error("%s açılamadı (id=%s)", baslik, kimlik, exc_info=hata)
    try:
        from uygulama_log import hata_yaz

        hata_yaz(f"{baslik} açılamadı (id={kimlik})", hata)
    except Exception:  # noqa: BLE001
        pass
    if onceki is not None:
        try:
            for w in list(parent.winfo_children()):
                if isinstance(w, tk.Toplevel) and str(w) not in onceki:
                    try:
                        w.grab_release()
                        w.destroy()
                    except tk.TclError:
                        pass
        except (AttributeError, tk.TclError):
            pass
    ayrinti = str(hata).strip().splitlines()[0][:300] if str(hata).strip() else type(hata).__name__
    messagebox.showerror(
        baslik,
        f"{baslik} açılamadı (id={kimlik}).\n\n{ayrinti}\n\nListeyi yenileyip yeniden deneyebilirsiniz.",
        parent=parent,
    )


def one_getir(tur: str, kimlik) -> tk.Misc | None:
    w = _ACIK.get((tur, kimlik))
    if w is None:
        return None
    try:
        if w.winfo_exists():
            w.deiconify()
            w.lift()
            w.focus_force()
            return w
    except tk.TclError:
        pass
    _ACIK.pop((tur, kimlik), None)
    return None


def guvenli_ac(parent, baslik: str, tur: str, kimlik, kur, *, tekil: bool = True):
    """kur() ile pencereyi açar. Aynı evrak açılıyorsa veya açıksa ikincisi kurulmaz.

    Hata olursa kullanıcıya bildirilir ve None döner.
    """
    anahtar = (tur, kimlik)
    if anahtar in _SURUYOR:
        return None
    if tekil and one_getir(tur, kimlik) is not None:
        return None
    onceki = acik_pencereler(parent)
    _SURUYOR.add(anahtar)
    try:
        pencere = kur()
    except EvrakAciliyor:
        return None
    except Exception as hata:  # noqa: BLE001
        acilis_hatasi(parent, baslik, kimlik, hata, onceki)
        return None
    finally:
        _SURUYOR.discard(anahtar)
    if tekil and isinstance(pencere, tk.Misc):
        _ACIK[anahtar] = pencere

        def _kapandi(e, a=anahtar, p=pencere):
            if getattr(e, "widget", None) is p and _ACIK.get(a) is p:
                _ACIK.pop(a, None)

        try:
            pencere.bind("<Destroy>", _kapandi, add="+")
        except tk.TclError:
            pass
    return pencere


class EvrakAciliyor(RuntimeError):
    """Aynı evrakın formu hâlen kuruluyor."""


def _firma():
    try:
        from database.session_manager import oturum

        return getattr(oturum, "company_id", None)
    except Exception:  # noqa: BLE001
        return None


def _kimlik(deger):
    if deger is None or isinstance(deger, (int, str)):
        return deger
    try:
        return getattr(deger, "id", None)
    except Exception:  # noqa: BLE001
        return None


def acilis_korumasi(baslik: str, *alanlar: str):
    """Evrak formu kurucusunu bütün açılış yollarında korur.

    Aynı evrak kurulurken gelen ikinci istek reddedilir; yarım kalan pencere kapatılır.
    Hata çağırana aynen iletilir; yakalanmazsa ana pencere kullanıcıya bildirir.
    """

    def sar(kurucu):
        imza = inspect.signature(kurucu)

        @functools.wraps(kurucu)
        def korumali(self, *a, **k):
            try:
                bag = imza.bind(self, *a, **k).arguments
            except TypeError:
                return kurucu(self, *a, **k)
            kimlik = next((v for v in (_kimlik(bag.get(ad)) for ad in alanlar) if v is not None), None)
            anahtar = ("kurucu", _firma(), baslik, kimlik)
            if kimlik is not None and anahtar in _SURUYOR:
                raise EvrakAciliyor(f"{baslik} zaten açılıyor.")
            _SURUYOR.add(anahtar)
            t0 = time.perf_counter()
            try:
                kurucu(self, *a, **k)
            except Exception as hata:
                _yarim_pencereyi_kapat(self)
                if getattr(hata, "evrak_acilis", None) is None:
                    try:
                        hata.evrak_acilis = (baslik, kimlik)
                    except Exception:  # noqa: BLE001
                        pass
                raise
            finally:
                _SURUYOR.discard(anahtar)
            _LOG.info("%s açıldı (id=%s) %.2f sn", baslik, kimlik, time.perf_counter() - t0)

        return korumali

    return sar


def _yarim_pencereyi_kapat(w) -> None:
    try:
        if not w.winfo_exists():
            return
        w.grab_release()
    except Exception:  # noqa: BLE001
        return
    try:
        w.destroy()
    except Exception:  # noqa: BLE001
        pass
    try:
        if w.winfo_exists():
            tk.Toplevel.destroy(w)
    except Exception:  # noqa: BLE001
        pass


def yakalanmayan_hata(parent, hata) -> bool:
    """Açılış yolunun yakalamadığı form kurulum hatasını kullanıcıya gösterir."""
    if isinstance(hata, EvrakAciliyor):
        return True
    bilgi = getattr(hata, "evrak_acilis", None)
    if not bilgi:
        return False
    acilis_hatasi(parent, bilgi[0], bilgi[1] if bilgi[1] is not None else "yeni", hata)
    return True


def evrak_yukle_ac(parent, baslik: str, kimlik, getir, kur):
    """Kayıtlı evrakı kimliğiyle okuyup açar; bulunamazsa veya hata olursa bildirip None döner."""

    def _kur():
        kayit = getir(int(kimlik))
        if kayit is None:
            raise ValueError("Kayıt bulunamadı (silinmiş olabilir).")
        return kur(kayit)

    return guvenli_ac(parent, baslik, (_firma(), baslik), int(kimlik), _kur)
