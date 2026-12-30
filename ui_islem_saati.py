"""Formlardaki işlem saati alanı: otomatik saat kayıt anında sunucudan alınır."""

from __future__ import annotations

from datetime import datetime

from database.islem_saati import (
    SaatHatasi,
    bugun_istanbul,
    form_saati,
    saat_ayikla,
    saat_sec,
    simdi_istanbul,
)


def _yaz(alan, metin: str) -> None:
    durum = str(alan.cget("state")) if hasattr(alan, "cget") else "normal"
    if durum in ("readonly", "disabled"):
        alan.configure(state="normal")
    alan.delete(0, "end")
    if metin:
        alan.insert(0, metin)
    if durum in ("readonly", "disabled"):
        alan.configure(state=durum)


def _tarih(alan):
    try:
        return datetime.strptime((alan.get() or "").strip(), "%d.%m.%Y").date()
    except (ValueError, AttributeError):
        return None


def saat_alani_bagla(saat_alan, tarih_alan=None, *, yeni: bool, mevcut=None, bicim: str = "%H:%M") -> None:
    """Yeni belgede bugünün saatini önerir; kayıtlı belgede yalnız kayıtlı saati gösterir."""
    saat_alan._saat_yeni = bool(yeni)
    saat_alan._saat_bicim = bicim
    saat_alan._saat_otomatik = None
    if yeni:
        gun = _tarih(tarih_alan) if tarih_alan is not None else bugun_istanbul()
        if gun is None or gun == bugun_istanbul():
            oneri = simdi_istanbul().strftime(bicim)
            _yaz(saat_alan, oneri)
            saat_alan._saat_otomatik = oneri
        else:
            _yaz(saat_alan, "")
    else:
        _yaz(saat_alan, saat_sec(mevcut) or "")
    if tarih_alan is not None and not getattr(saat_alan, "_saat_bagli", False):
        saat_alan._saat_bagli = True

        def _tarihe_gore(_e=None):
            if not getattr(saat_alan, "_saat_yeni", False):
                return
            gun = _tarih(tarih_alan)
            if gun is None:
                return
            simdi_metin = (saat_alan.get() or "").strip()
            otomatik = getattr(saat_alan, "_saat_otomatik", None)
            if gun == bugun_istanbul():
                if not simdi_metin and getattr(saat_alan, "_saat_tarihle_silindi", False):
                    oneri = simdi_istanbul().strftime(saat_alan._saat_bicim)
                    _yaz(saat_alan, oneri)
                    saat_alan._saat_otomatik = oneri
                    saat_alan._saat_tarihle_silindi = False
            elif otomatik and simdi_metin == otomatik:
                _yaz(saat_alan, "")
                saat_alan._saat_otomatik = None
                saat_alan._saat_tarihle_silindi = True

        saat_alan._saat_tarihe_gore = _tarihe_gore
        for olay in ("<FocusOut>", "<Return>", "<KeyRelease>"):
            tarih_alan.bind(olay, _tarihe_gore, add="+")
        saat_alan.bind("<FocusIn>", _tarihe_gore, add="+")


def saat_alani_degeri(saat_alan) -> str:
    """Servise gidecek değer. Değiştirilmemiş öneri otomatik işaret olarak gider."""
    kontrol = getattr(saat_alan, "_saat_tarihe_gore", None)
    if kontrol is not None:
        kontrol()
    metin = (saat_alan.get() or "").strip()
    deger = form_saati(metin, getattr(saat_alan, "_saat_otomatik", None),
                       yeni=getattr(saat_alan, "_saat_yeni", False))
    if deger == metin:
        try:
            return saat_ayikla(metin) or ""
        except SaatHatasi as hata:
            raise ValueError(str(hata)) from hata
    return deger
