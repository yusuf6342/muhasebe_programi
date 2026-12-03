"""Stok Türü ve Grup Yönetimi — iki bağımsız sekme (talimat 26.11.2026)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from satis_tema import ACIK_BG, hub_ust_baslik, stil_uygula


def stok_tur_grup_yonetimi_goster(app, *, sekme: str = "grup") -> None:
    """sekme: 'tur' | 'grup' — açılışta seçilecek notebook sekmesi."""
    app._icerigi_temizle()
    stil_uygula(root=app)
    try:
        app.icerik.configure(bg=ACIK_BG)
    except tk.TclError:
        pass
    for anahtar, dugme in getattr(app, "menu_dugmeleri", {}).items():
        dugme.configure(
            style="SeciliMenu.TButton" if anahtar == "stoklar" else "Menu.TButton"
        )

    kok = tk.Frame(app.icerik, bg=ACIK_BG)
    kok.pack(fill="both", expand=True)
    hub_ust_baslik(
        kok,
        baslik="STOK TÜRÜ VE GRUP YÖNETİMİ",
        alt_baslik="Stok kart türü ile raporlama grupları bağımsızdır; birbirini otomatik değiştirmez.",
        app=app,
        geri_komut=lambda: app.sayfa_goster("stoklar"),
        geri_metin="← Stoklar",
    )

    nb = ttk.Notebook(kok)
    nb.pack(fill="both", expand=True, padx=12, pady=(4, 12))

    tur_fr = ttk.Frame(nb)
    grup_fr = ttk.Frame(nb)
    nb.add(tur_fr, text="Stok Kart Türleri")
    nb.add(grup_fr, text="Stok Grupları")

    # Tür paneli: mevcut yönetim gövdesini bu frame içine kur
    from database.kart_turu_service import KAPSAM_STOK
    from kart_turleri_gruplari_ui import _tur_yonetim_icerik

    _tur_yonetim_icerik(app, KAPSAM_STOK, tur_fr)

    # Grup paneli: mevcut grup yönetimi gövdesi
    from stok_grup_ui import stok_grup_yonetimi_icerik

    stok_grup_yonetimi_icerik(app, grup_fr)

    hedef = 0 if (sekme or "").casefold().startswith("tur") else 1
    try:
        nb.select(hedef)
    except tk.TclError:
        pass
