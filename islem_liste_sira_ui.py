"""İşlem listelerinde başlık sıralaması ve görünüm koruma yardımcıları."""
from __future__ import annotations

import tkinter as tk

from database.islem_siralama import zaman_sirala


def satir_sirala(satirlar, kolonlar, siralama=None, *, tipler=None, zaman_kolonlari=("tarih", "saat"),
                 kimlik="id", kaynak=None, alt_kimlik=None) -> list:
    """{"tarih", "saat", "values"} taşıyan satırları sıralar. Kaynak liste değişmez."""
    from liste_filtre_ui import TIP_SAYI, TIP_TARIH, _deger_oku, kolon_tipi_tahmin

    zamanli = not siralama or siralama[0] in zaman_kolonlari
    sonuc = zaman_sirala(
        satirlar, lambda s: s.get("tarih"), lambda s: s.get("saat"), lambda s: s.get(kimlik),
        kaynak=(lambda s: s.get(kaynak)) if kaynak else None,
        alt_kimlik=(lambda s: s.get(alt_kimlik)) if alt_kimlik else None,
        azalan=bool(siralama[1]) if siralama and zamanli else True,
    )
    kolonlar = list(kolonlar)
    if zamanli or siralama[0] not in kolonlar:
        return sonuc
    i = kolonlar.index(siralama[0])
    tip = (tipler or {}).get(siralama[0]) or kolon_tipi_tahmin([s["values"][i] for s in sonuc[:50]])
    if tip in (TIP_SAYI, TIP_TARIH):
        dolu, bos = [], []
        for s in sonuc:
            d = _deger_oku(tip, s["values"][i])
            (bos if d is None else dolu).append((d, s))
        dolu.sort(key=lambda x: x[0], reverse=bool(siralama[1]))
        return [s for _d, s in dolu] + [s for _d, s in bos]
    from database.turkce_normalize import turkce_normalize

    sonuc.sort(key=lambda s: turkce_normalize(str(s["values"][i] or "")), reverse=bool(siralama[1]))
    return sonuc


def gorunum_al(tablo) -> tuple:
    try:
        sec = tablo.selection()
        return (sec[0] if sec else None, tablo.yview()[0])
    except (tk.TclError, IndexError):
        return (None, 0.0)


def gorunumu_koruyan(fn):
    """dlg.tablo yeniden çizilirken seçimi ve kaydırmayı korur."""
    from functools import wraps

    @wraps(fn)
    def sar(dlg, *a, **kw):
        durum = getattr(dlg, "_sakli_gorunum", None) or gorunum_al(dlg.tablo)
        dlg._sakli_gorunum = None
        sonuc = fn(dlg, *a, **kw)
        gorunum_ver(dlg.tablo, durum)
        return sonuc

    return sar


def gorunum_ver(tablo, durum) -> None:
    """Seçimi kimlikle korur. Üstteyken üstte kalır; eski kayıttayken onu görünür tutar."""
    iid, y = durum
    try:
        if iid is not None and tablo.exists(iid):
            tablo.selection_set(iid)
            tablo.focus(iid)
            if y <= 0.0:
                tablo.yview_moveto(0)
            else:
                tablo.yview_moveto(y)
                tablo.see(iid)
        else:
            tablo.yview_moveto(y)
    except tk.TclError:
        pass
