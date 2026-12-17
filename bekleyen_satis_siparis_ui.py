"""Bekleyen Satış Siparişleri — ana panel tutarının ayrıntı listesi."""

from __future__ import annotations

import tkinter as tk
from decimal import Decimal
from tkinter import messagebox, ttk

from ana_panel_tema import (
    ACIK_BG,
    BEYAZ,
    CIZGI,
    FONT_BASLIK,
    FONT_KUCUK,
    FONT_UI,
    FONT_UI_BOLD,
    LACIVERT,
    METIN,
    PASIF,
    UYARI,
    para_tr,
    sayi_tr,
)
from giris_paneli_ui import _buton, _tarih_tr, tablo_stili

KOLONLAR = (
    ("tarih", "Tarih", 88, "w"),
    ("siparis_no", "Sipariş No", 110, "w"),
    ("musteri_kodu", "Müşteri Kodu", 100, "w"),
    ("musteri_adi", "Müşteri Adı", 180, "w"),
    ("termin", "Termin", 88, "w"),
    ("para_birimi", "Para Birimi", 78, "w"),
    ("siparis_toplam", "Sipariş Toplamı", 110, "e"),
    ("tamamlanan", "Tamamlanan Miktar", 120, "e"),
    ("kalan", "Kalan Miktar", 110, "e"),
    ("bekleyen", "Bekleyen Tutar", 110, "e"),
    ("durum", "Durum / Sevk-Fatura Durumu", 210, "w"),
)


def _miktar(deger, birim: str) -> str:
    if deger is None:
        return "Satır ayrıntısı"
    metin = sayi_tr(deger, 4).rstrip("0").rstrip(",")
    return f"{metin} {birim}".strip()


class BekleyenSatisSiparisleriPenceresi(tk.Toplevel):
    def __init__(self, parent, bolum: dict, *, on_degisti=None):
        super().__init__(parent)
        self._bolum = bolum or {}
        self._on_degisti = on_degisti
        self._kayitlar = list(self._bolum.get("kayitlar") or [])
        self.title("Bekleyen Satış Siparişleri")
        self.configure(bg=ACIK_BG)
        self.geometry("1180x560")
        self.minsize(860, 420)
        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(fill="x")
        tk.Label(ust, text="Bekleyen Satış Siparişleri", bg=LACIVERT, fg=BEYAZ, font=FONT_BASLIK).pack(
            side="left", padx=14, pady=8
        )
        tk.Frame(self, bg="#F2C200", height=3).pack(fill="x")
        durum = self._bolum.get("durum")
        if durum in ("hata", "yetkisiz"):
            mesaj = self._bolum.get("mesaj") or "Bekleyen siparişler okunamadı."
            tk.Label(self, text=mesaj, bg=ACIK_BG, fg=UYARI, font=FONT_UI, anchor="w").pack(
                fill="x", padx=14, pady=16
            )
            _buton(self, "Kapat", self.destroy).pack(anchor="e", padx=14, pady=8)
            return

        bilgi = tk.Frame(self, bg=ACIK_BG)
        bilgi.pack(fill="x", padx=12, pady=(8, 0))
        _buton(bilgi, "Aç / Düzenle", self._ac, vurgu=True).pack(side="right")
        orta = tk.Frame(self, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        orta.pack(fill="both", expand=True, padx=12, pady=8)
        self.tablo = ttk.Treeview(
            orta, columns=[k[0] for k in KOLONLAR], show="headings", style=tablo_stili(self), selectmode="browse"
        )
        for kod, baslik, gen, hiza in KOLONLAR:
            self.tablo.heading(kod, text=baslik)
            self.tablo.column(kod, width=gen, anchor=hiza, stretch=kod in ("musteri_adi", "durum"))
        dsb = ttk.Scrollbar(orta, orient="vertical", command=self.tablo.yview)
        ysb = ttk.Scrollbar(orta, orient="horizontal", command=self.tablo.xview)
        self.tablo.configure(yscrollcommand=dsb.set, xscrollcommand=ysb.set)
        self.tablo.grid(row=0, column=0, sticky="nsew")
        dsb.grid(row=0, column=1, sticky="ns")
        ysb.grid(row=1, column=0, sticky="ew")
        orta.rowconfigure(0, weight=1)
        orta.columnconfigure(0, weight=1)
        self.tablo.tag_configure("cift", background="#F7F9FB")
        self.tablo.tag_configure("kismen", foreground="#8A5A00")
        try:
            from treeview_excel_cizgi import tabloya_izgara_bagla

            self.tablo.after_idle(lambda: tabloya_izgara_bagla(self, self.tablo, bag_adi="bekleyen_siparis"))
        except Exception:
            pass
        self.tablo.bind("<Double-1>", lambda _e: self._ac())
        self.tablo.bind("<<TreeviewSelect>>", lambda _e: self._satir_ayrinti())

        self.ayrinti = tk.Label(self, text="", bg=ACIK_BG, fg=METIN, font=FONT_KUCUK, anchor="w", justify="left")
        self.ayrinti.pack(fill="x", padx=14)
        self.alt = tk.Label(self, text="", bg=ACIK_BG, fg=LACIVERT, font=FONT_UI_BOLD, anchor="w")
        self.alt.pack(fill="x", padx=14, pady=(4, 8))
        self._doldur()

    def _doldur(self):
        for iid in self.tablo.get_children():
            self.tablo.delete(iid)
        if not self._kayitlar:
            self.ayrinti.configure(text="Bekleyen satış siparişi yok.")
            self.alt.configure(text="0 sipariş · Bekleyen tutar 0,00 TL")
            return
        for i, kayit in enumerate(self._kayitlar):
            etiket = []
            if i % 2:
                etiket.append("cift")
            if kayit.get("kismen"):
                etiket.append("kismen")
            self.tablo.insert(
                "",
                "end",
                iid=str(kayit["siparis_id"]),
                values=(
                    _tarih_tr(kayit.get("siparis_tarihi")),
                    kayit.get("siparis_no") or "",
                    kayit.get("musteri_kodu") or "",
                    kayit.get("musteri_adi") or "",
                    _tarih_tr(kayit.get("termin_tarihi")),
                    kayit.get("para_birimi") or "TRY",
                    para_tr(kayit.get("siparis_toplam")),
                    _miktar(kayit.get("tamamlanan_miktar"), kayit.get("birim") or ""),
                    _miktar(kayit.get("kalan_miktar"), kayit.get("birim") or ""),
                    para_tr(kayit.get("bekleyen_tutar")),
                    f"{kayit.get('durum') or ''} · {kayit.get('sevk_fatura') or ''}".strip(" ·"),
                ),
                tags=tuple(etiket),
            )
        toplam = self._bolum.get("bekleyen_tutar")
        if toplam is None:
            toplam = sum((Decimal(str(k.get("bekleyen_tl") or 0)) for k in self._kayitlar), Decimal("0"))
        self.alt.configure(
            text=f"{len(self._kayitlar)} sipariş · Bekleyen tutar {para_tr(toplam)} TL"
        )
        self.ayrinti.configure(text="")

    def _secili(self):
        sec = self.tablo.selection()
        if not sec:
            return None
        sid = int(sec[0])
        return next((k for k in self._kayitlar if int(k["siparis_id"]) == sid), None)

    def _satir_ayrinti(self):
        kayit = self._secili()
        if kayit is None:
            self.ayrinti.configure(text="")
            return
        parcalar = []
        for satir in kayit.get("satirlar") or []:
            if Decimal(str(satir.get("kalan_miktar") or 0)) <= 0:
                continue
            parcalar.append(
                f"{satir.get('urun_kodu')} {satir.get('urun_adi')}: "
                f"kalan {sayi_tr(satir.get('kalan_miktar'), 4)} {satir.get('birim') or ''} · "
                f"{para_tr(satir.get('bekleyen_tutar'))} {kayit.get('para_birimi') or 'TRY'}"
            )
        self.ayrinti.configure(text="  |  ".join(parcalar))

    def _ac(self):
        kayit = self._secili()
        if kayit is None:
            messagebox.showinfo("Sipariş seçimi", "Lütfen bir sipariş seçin.", parent=self)
            return
        sid = int(kayit["siparis_id"])
        from database.satis_siparisi_service import SatisSiparisiService
        from satis_siparisi_ui import SatisSiparisiKarti

        siparis = SatisSiparisiService.getir(sid)
        if siparis is None or int(siparis.id) != sid:
            messagebox.showwarning("Sipariş", "Sipariş bulunamadı.", parent=self)
            return
        dialog = SatisSiparisiKarti(self, siparis)
        if dialog.winfo_exists():
            self.wait_window(dialog)
        if self._on_degisti:
            self._on_degisti()
        self._yeniden_yukle()

    def _yeniden_yukle(self):
        if not self.winfo_exists():
            return
        from database.bekleyen_satis_siparis_service import bekleyen_satis_siparis_ozeti

        try:
            self._bolum = bekleyen_satis_siparis_ozeti(self._bolum.get("tarih"), self._bolum.get("sube_id"))
            self._kayitlar = list(self._bolum.get("kayitlar") or [])
            self._doldur()
        except Exception as hata:  # noqa: BLE001
            self.ayrinti.configure(text=f"Liste yenilenemedi: {hata}", fg=UYARI)
