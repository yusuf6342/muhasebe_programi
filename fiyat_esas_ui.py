"""Evrak satırında B/H/D ve Net Tutar hücre işlemleri."""

from __future__ import annotations

import tkinter as tk
from decimal import Decimal
from tkinter import messagebox
from typing import Any

from database.fiyat_esas_service import (
    FIYAT_KOMUT_IPUCU,
    b_miktara_bol,
    fiyat_goster_esasli,
    fiyat_kdv_dahil_mi,
    h_ciplak_fiyat,
    net_tutardan_birim_fiyat,
    sayi_coz,
)

_YENILE = (
    "_satir_listesini_yenile",
    "satir_listesini_yenile",
    "_yenile",
    "_alis_fatura_yenile",
    "_alis_yenile",
)


def komut_harfi(event) -> str | None:
    durum = int(getattr(event, "state", 0) or 0)
    # Control (0x4) / Alt (0x20000) kısayolları hariç. 0x8 Windows'ta NumLock'tur:
    # süzülürse NumLock açıkken harf komut yerine hücreye yazılır.
    if durum & 0x4 or durum & 0x20000:
        return None
    adaylar = []
    ch = getattr(event, "char", "") or ""
    if ch:
        adaylar.append(ch)
    key = getattr(event, "keysym", "") or ""
    if key:
        adaylar.append(key)
    for aday in adaylar:
        harf = str(aday).casefold()
        if harf in ("b", "h", "d"):
            return harf
    return None


def esas_etiketi_koy(editor, satir: dict) -> None:
    """Fiyat editörünün solunda satırın esasını gösterir (editör hücre metnini örter)."""
    etiket = tk.Label(
        editor, text="dahil" if fiyat_kdv_dahil_mi(satir) else "+KDV",
        font=("Segoe UI", 8), fg="#64748B", bg="#FFFFFF", bd=0, padx=0, pady=0,
    )
    etiket.place(x=3, rely=0.5, anchor="w")
    etiket.bind("<Button-1>", lambda _e: (editor.focus_set(), "break")[1])


def _kilitli(dialog) -> bool:
    for ad in ("_alis_kilitli", "_fatura_kilitli", "_alis_siparis_kilitli"):
        fn = getattr(dialog, ad, None)
        if callable(fn):
            try:
                if fn():
                    return True
            except Exception:
                pass
    fn = getattr(dialog, "_duzenlenebilir", None)
    if callable(fn):
        try:
            if not fn():
                return True
        except Exception:
            pass
    return bool(getattr(dialog, "_fatura_kilitli", False))


def _yenile(dialog) -> None:
    for ad in _YENILE:
        fn = getattr(dialog, ad, None)
        if callable(fn):
            fn()
            return


def _fiyat_oku(satir: dict) -> Decimal:
    for alan in ("birim_satis_fiyati", "birim_fiyat", "birim_alis_fiyati"):
        if satir.get(alan) not in (None, ""):
            return Decimal(str(satir.get(alan)))
    return Decimal("0")


def _fiyat_yaz(satir: dict, fiyat: Decimal) -> None:
    metin = format(fiyat, "f")
    yazildi = False
    for alan in ("birim_satis_fiyati", "birim_fiyat", "birim_alis_fiyati"):
        if alan in satir or alan == "birim_fiyat":
            satir[alan] = metin
            yazildi = True
    if not yazildi:
        satir["birim_fiyat"] = metin
    if "birim_fiyat_doviz" in satir and satir.get("birim_fiyat_doviz") not in (None, ""):
        kur = Decimal(str(satir.get("kur") or 1))
        pb = str(satir.get("satir_para_birimi") or satir.get("para_birimi") or "TRY").upper()
        if pb not in ("TRY", "TL") and kur > 0:
            satir["birim_fiyat_doviz"] = format((fiyat / kur), "f")


def _alis_doviz_fiyat_esitle(dialog, satir: dict, *, editor_doviz: bool) -> dict:
    """Alış faturasında fiyat hücresi belge dövizindedir; Net Tutar TL'dir."""
    aktif = getattr(dialog, "_alis_doviz_aktif", None)
    if not callable(aktif):
        return satir
    try:
        if not aktif():
            return satir
    except Exception:
        return satir
    from database.doviz_service import DovizService

    try:
        kur = Decimal(str(dialog._doviz_kur.get() or "0").replace(",", "."))
    except Exception:
        kur = Decimal("0")
    if kur <= 0:
        raise ValueError("Döviz kuru geçersiz.")
    fiyat = _fiyat_oku(satir)
    if editor_doviz:
        satir["birim_fiyat_doviz"] = format(fiyat, "f")
        tl = DovizService.dovizden_tle(fiyat, kur, Decimal("0.0001"))
        _fiyat_yaz(satir, tl)
        satir["birim_fiyat_doviz"] = format(fiyat, "f")
    else:
        satir["birim_fiyat_doviz"] = format((fiyat / kur), "f")
    return satir


def satir_fiyat_komutu(dialog, idx: int, harf: str, ham_metin: str) -> str:
    """Fiyat hücresindeki güncel sayıyla B/H/D uygular. Harf metne eklenmez."""
    if _kilitli(dialog):
        raise ValueError("Kilitli evrakta fiyat değiştirilemez.")
    satirlar = getattr(dialog, "satirlar", None) or []
    if not (0 <= idx < len(satirlar)):
        raise ValueError("Satır bulunamadı.")
    satir = dict(satirlar[idx])
    harf = (harf or "").casefold()
    if harf == "b":
        yeni = b_miktara_bol(ham_metin, satir.get("miktar"))
        satir["fiyat_kdv_dahil"] = fiyat_kdv_dahil_mi(satir)
    elif harf == "h":
        yeni = h_ciplak_fiyat(ham_metin, satir.get("kdv_orani") or 0)
        satir["fiyat_kdv_dahil"] = False
    elif harf == "d":
        yeni = sayi_coz(ham_metin, "Fiyat")
        satir["fiyat_kdv_dahil"] = True
    else:
        raise ValueError("Bilinmeyen fiyat komutu.")
    _fiyat_yaz(satir, yeni)
    satir["manuel_fiyat"] = True
    satirlar[idx] = _alis_doviz_fiyat_esitle(dialog, satir, editor_doviz=True)
    _yenile(dialog)
    return format(yeni, "f")


def satir_net_tutar_uygula(dialog, idx: int, ham_metin: str, *, hedef_kdv_dahil: bool = True) -> None:
    if _kilitli(dialog):
        raise ValueError("Kilitli evrakta tutar değiştirilemez.")
    satirlar = getattr(dialog, "satirlar", None) or []
    if not (0 <= idx < len(satirlar)):
        raise ValueError("Satır bulunamadı.")
    satir = dict(satirlar[idx])
    hedef = sayi_coz(ham_metin, "Net Tutar")
    fiyat_tl = net_tutardan_birim_fiyat(
        hedef=hedef,
        miktar=satir.get("miktar"),
        iskonto1=satir.get("iskonto_orani") or 0,
        iskonto2=satir.get("iskonto_orani_2") or 0,
        iskonto3=satir.get("iskonto_orani_3") or 0,
        kdv_orani=satir.get("kdv_orani") or 0,
        fiyat_kdv_dahil=fiyat_kdv_dahil_mi(satir),
        hedef_kdv_dahil=hedef_kdv_dahil,
    )
    _fiyat_yaz(satir, fiyat_tl)
    satir["manuel_fiyat"] = True
    satirlar[idx] = _alis_doviz_fiyat_esitle(dialog, satir, editor_doviz=False)
    _yenile(dialog)


def fiyat_hucre_metni(satir: dict, fiyat_metni: str) -> str:
    return fiyat_goster_esasli(fiyat_metni, satir)


def komut_uyar(dialog, hata: Exception) -> None:
    messagebox.showwarning("Fiyat", str(hata), parent=dialog)


def fiyat_ipucu() -> str:
    return FIYAT_KOMUT_IPUCU
