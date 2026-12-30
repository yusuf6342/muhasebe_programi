"""Makbuz «Kayıt Bilgisi» penceresi — salt okunur; açmak hiçbir kaydı değiştirmez."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from database.makbuz_kayit_bilgisi import KAYDEDILMEDI, kayit_bilgisi

ACIKLAMA = (
    "Sisteme kayıt zamanı makbuzun programa girildiği andır (İstanbul saati); "
    "paranın tahsil edildiği anı göstermez."
)


class KayitBilgisiDialog(tk.Toplevel):
    def __init__(self, parent, makbuz_id, *, virman: bool = False):
        super().__init__(parent)
        self.title("Kayıt Bilgisi")
        self.transient(parent)
        self.bilgi = kayit_bilgisi(makbuz_id, virman=virman)
        govde = ttk.Frame(self, padding=14)
        govde.pack(fill="both", expand=True)
        govde.columnconfigure(1, weight=1)
        self.degerler: dict[str, str] = {}
        if not self.bilgi["kayitli"]:
            self.degerler["Durum"] = KAYDEDILMEDI
        else:
            for etiket, anahtar in (
                ("Makbuz No", "makbuz_no"),
                ("Makbuz Tarihi", "makbuz_tarihi"),
                ("Sisteme İlk Kayıt", "ilk_kayit"),
                ("Kaydeden Kullanıcı", "kaydeden"),
                ("Son Değişiklik", "son_degisiklik"),
                ("Son Değiştiren", "degistiren"),
            ):
                self.degerler[etiket] = self.bilgi[anahtar]
            if not virman:
                from database import kayit_kaynagi
                from database.database import get_session
                from database.models.finans import KasaMakbuzu

                with get_session() as s:
                    m = s.get(KasaMakbuzu, int(makbuz_id))
                    if m is not None:
                        k = kayit_kaynagi.oku(s, kayit_kaynagi.MAKBUZ, m)
                        self.degerler["Kayıt Kaynağı"] = k["kaynak"]
                        self.degerler["Cihaz"] = k["cihaz"]
        for r, (etiket, deger) in enumerate(self.degerler.items()):
            ttk.Label(govde, text=etiket, font=("Segoe UI", 10, "bold")).grid(row=r, column=0, sticky="w", pady=3)
            ttk.Label(govde, text=deger, font=("Segoe UI", 10)).grid(row=r, column=1, sticky="w", padx=(16, 0))
        r = len(self.degerler)
        self.tablo = None
        if self.bilgi["kayitli"]:
            ttk.Label(govde, text=ACIKLAMA, foreground="#666666", wraplength=640).grid(
                row=r, column=0, columnspan=2, sticky="w", pady=(8, 8))
            ttk.Label(govde, text="Değişiklik günlüğü", font=("Segoe UI", 10, "bold")).grid(
                row=r + 1, column=0, columnspan=2, sticky="w")
            self._gunluk_kur(govde, r + 2)
        self.kapat_btn = ttk.Button(govde, text="Kapat", command=self.destroy)
        self.kapat_btn.grid(row=r + 4, column=0, columnspan=2, sticky="e", pady=(12, 0))
        self.bind("<Escape>", lambda _e: (self.destroy(), "break")[1])
        self.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_reqwidth()) // 2)
        self.geometry(f"+{x}+{parent.winfo_rooty() + 80}")
        self.kapat_btn.focus_set()

    def _gunluk_kur(self, govde, satir):
        gecmis = self.bilgi["gecmis"]
        if not gecmis:
            ttk.Label(govde, text="Bu makbuz için günlük kaydı yok.").grid(
                row=satir, column=0, columnspan=2, sticky="w")
            return
        kutu = ttk.Frame(govde)
        kutu.grid(row=satir, column=0, columnspan=2, sticky="nsew")
        govde.rowconfigure(satir, weight=1)
        self.tablo = ttk.Treeview(kutu, columns=("zaman", "islem", "kullanici"), show="headings",
                                  height=min(6, max(3, len(gecmis))), selectmode="browse")
        for k, b, w in (("zaman", "Zaman", 150), ("islem", "İşlem", 130), ("kullanici", "Kullanıcı", 160)):
            self.tablo.heading(k, text=b, anchor="w")
            self.tablo.column(k, width=w, anchor="w")
        kaydir = ttk.Scrollbar(kutu, orient="vertical", command=self.tablo.yview)
        self.tablo.configure(yscrollcommand=kaydir.set)
        kaydir.pack(side="right", fill="y")
        self.tablo.pack(side="left", fill="both", expand=True)
        for i, g in enumerate(gecmis):
            self.tablo.insert("", "end", iid=str(i), values=(g["zaman"], g["islem"], g["kullanici"]))
        self.detay = ttk.Label(govde, text="", wraplength=640, justify="left")
        self.detay.grid(row=satir + 1, column=0, columnspan=2, sticky="w", pady=(6, 0))

        def _goster(_e=None):
            secim = self.tablo.selection()
            if secim:
                self.detay.configure(text=gecmis[int(secim[0])]["detay"].replace("; ", "\n"))

        self.tablo.bind("<<TreeviewSelect>>", _goster)
        self.tablo.selection_set("0")
        _goster()
