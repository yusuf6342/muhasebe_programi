"""Evrak tabloları ve arama alanları için ortak kopyala / yapıştır yardımcıları.

Excel TSV (sekme + satır sonu) biçimini okur/yazar. Formül çalıştırmaz.
"""

from __future__ import annotations

import csv
import io
import tkinter as tk
from tkinter import ttk
from typing import Sequence


def pano_metin_al(widget: tk.Misc) -> str:
    try:
        return widget.clipboard_get()
    except tk.TclError:
        return ""


def pano_yaz(widget: tk.Misc, metin: str) -> None:
    try:
        widget.clipboard_clear()
        widget.clipboard_append(metin)
        widget.update_idletasks()
    except tk.TclError:
        pass


def tsv_ayristir(metin: str) -> list[list[str]]:
    """Pano metnini satır/sütun matrisine çevirir; son boş satırları atar.

    Excel sekmeli biçim birincil. CSV için ayırıcıyı kontrollü dener; Türkçe
    ondalık virgülü sütun ayırıcı sayılmaz (tek sütun hücresi korunur).
    """
    ham = (metin or "").replace("\r\n", "\n").replace("\r", "\n")
    if not ham.strip():
        return []
    # Excel TSV
    if "\t" in ham:
        satirlar = []
        for satir in ham.split("\n"):
            if satir == "" and not satirlar:
                continue
            satirlar.append(satir.split("\t"))
        while satirlar and all(not (c or "").strip() for c in satirlar[-1]):
            satirlar.pop()
        return satirlar
    # Tek sütun / çok satır
    if "\n" in ham and ";" not in ham and "," not in ham:
        satirlar = [[s] for s in ham.split("\n")]
        while satirlar and not (satirlar[-1][0] or "").strip():
            satirlar.pop()
        return satirlar
    # CSV: noktalı virgül öncelikli (TR Excel), sonra virgül — yalnız çok sütun görünüyorsa
    for ayir in (";", ","):
        try:
            okunan = list(csv.reader(io.StringIO(ham), delimiter=ayir))
        except csv.Error:
            continue
        if okunan and max(len(r) for r in okunan) >= 2:
            while okunan and all(not (c or "").strip() for c in okunan[-1]):
                okunan.pop()
            return okunan
    # Düz metin: tek hücre
    return [[ham.strip()]]


def tsv_birlestir(satirlar: Sequence[Sequence[object]], *, baslik: Sequence[str] | None = None) -> str:
    satirlar_metin: list[list[str]] = []
    if baslik:
        satirlar_metin.append([str(x if x is not None else "") for x in baslik])
    for satir in satirlar:
        satirlar_metin.append([str(x if x is not None else "") for x in satir])
    return "\n".join("\t".join(s) for s in satirlar_metin)


def arama_metni_yapistir(ham: str) -> str:
    """Arama kutusuna yapıştırılacak tek satırlık metin; çok satırda ilk hücre."""
    matris = tsv_ayristir(ham)
    if not matris:
        return ""
    if len(matris) > 1 or (matris and len(matris[0]) > 1):
        # Çoklu → yalnız ilk hücre; sessizce tüm metni birleştirme
        return (matris[0][0] if matris[0] else "").strip()
    return (matris[0][0] if matris[0] else "").strip()


def coklu_yapistirma_mi(ham: str) -> bool:
    matris = tsv_ayristir(ham)
    return len(matris) > 1 or (len(matris) == 1 and len(matris[0]) > 1)


def treeview_kopyala(
    tablo: ttk.Treeview,
    *,
    baslikli: bool = True,
    tum_satirlar: bool = False,
) -> str:
    """Seçili (veya tüm) satırları görünen sütun sırasıyla TSV olarak döndürür."""
    kolonlar = list(tablo["columns"] or ())
    if not kolonlar:
        return ""
    basliklar = []
    for k in kolonlar:
        try:
            basliklar.append(str(tablo.heading(k, "text") or k))
        except tk.TclError:
            basliklar.append(str(k))
    if tum_satirlar:
        iidler = list(tablo.get_children(""))
    else:
        iidler = list(tablo.selection())
        if not iidler:
            iidler = list(tablo.get_children(""))
    satirlar = []
    for iid in iidler:
        if str(iid).startswith("__"):
            continue
        degerler = tablo.item(iid, "values") or ()
        satirlar.append(tuple(degerler[i] if i < len(degerler) else "" for i in range(len(kolonlar))))
    return tsv_birlestir(satirlar, baslik=basliklar if baslikli else None)


def treeview_kopya_bagla(tablo: ttk.Treeview, kok: tk.Misc | None = None) -> None:
    """Ctrl+C / sağ tık → kopyala bağlar."""

    def _kopyala(_e=None, *, tum: bool = False, baslikli: bool = True):
        metin = treeview_kopyala(tablo, baslikli=baslikli, tum_satirlar=tum)
        if metin:
            pano_yaz(kok or tablo, metin)
        return "break"

    def _menu(event):
        menu = tk.Menu(tablo, tearoff=0)
        menu.add_command(label="Kopyala", command=lambda: _kopyala())
        menu.add_command(label="Tüm satırları kopyala", command=lambda: _kopyala(tum=True))
        menu.add_command(
            label="Tüm satırları kopyala (başlıksız)",
            command=lambda: _kopyala(tum=True, baslikli=False),
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    tablo.bind("<Control-c>", _kopyala, add="+")
    tablo.bind("<Control-C>", _kopyala, add="+")
    tablo.bind("<Button-3>", _menu, add="+")
