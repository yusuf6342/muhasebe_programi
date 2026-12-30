"""Stok listesi ve raporlarında ortak «Pasif stokları göster» seçimi.

Tercih yalnız bu bileşenin bulunduğu ekran örneğinde tutulur; diske yazılmaz.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from database.stok_kapsam import AKTIF, ETIKETLER, PASIF, TUMU, kapsam_coz, kapsam_etiketi

KUTU_METNI = "Pasif stokları göster"
SECENEKLER = (ETIKETLER[PASIF], ETIKETLER[TUMU])


class StokKapsamSecici(ttk.Frame):
    def __init__(self, parent, on_change: Callable[[str], None] | None = None, *, etiket_goster: bool = True):
        super().__init__(parent)
        self._on_change = on_change
        self._acik = tk.BooleanVar(self, value=False)
        self._secim = tk.StringVar(self, value=SECENEKLER[0])
        self.kutu = ttk.Checkbutton(self, text=KUTU_METNI, variable=self._acik, command=self._degisti)
        self.kutu.pack(side="left")
        self.secici = ttk.Combobox(
            self, textvariable=self._secim, values=SECENEKLER, state="disabled", width=20
        )
        self.secici.pack(side="left", padx=(6, 0))
        self.secici.bind("<<ComboboxSelected>>", lambda _e: self._degisti())
        self.etiket = None
        if etiket_goster:
            self.etiket = ttk.Label(self, text=kapsam_etiketi(AKTIF), foreground="#52606D")
            self.etiket.pack(side="left", padx=(8, 0))
        self._son = AKTIF

    def kapsam(self) -> str:
        if not self._acik.get():
            return AKTIF
        return TUMU if self._secim.get() == ETIKETLER[TUMU] else PASIF

    def ayarla(self, kapsam: str | None, *, bildir: bool = False) -> None:
        kapsam = kapsam_coz(kapsam)
        if kapsam == AKTIF:
            self._acik.set(False)
            self._secim.set(SECENEKLER[0])
        else:
            self._acik.set(True)
            self._secim.set(ETIKETLER[kapsam])
        self._gorunum()
        self._son = kapsam
        if bildir and self._on_change:
            self._on_change(kapsam)

    def sifirla(self, *, bildir: bool = False) -> None:
        self.ayarla(AKTIF, bildir=bildir)

    def _gorunum(self) -> None:
        self.secici.configure(state="readonly" if self._acik.get() else "disabled")
        if self.etiket is not None:
            self.etiket.configure(text=kapsam_etiketi(self.kapsam()))

    def _degisti(self) -> None:
        self._gorunum()
        yeni = self.kapsam()
        if yeni == self._son:
            return
        self._son = yeni
        if self._on_change:
            self._on_change(yeni)
