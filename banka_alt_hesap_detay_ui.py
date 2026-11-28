"""Banka altındaki fiziksel hesaplar — her satır ayrı hesap; IBAN/şube alt hesaptadır."""

from __future__ import annotations

import tkinter as tk
from decimal import Decimal
from tkinter import messagebox, ttk

from database.finans_service import FinansService

LABELS = {
    "MEVDUAT": "Mevduat",
    "KMH": "KMH",
    "POS": "POS",
    "KREDI_KARTI": "Kredi kartı",
    "KREDILER": "Kredi",
    "VADELI": "Yatırım",
}


def money(v):
    return FinansService.para_metni(v, isaretli=True)


class BankaAltHesapDetayDialog(tk.Toplevel):
    def __init__(self, parent, kart_id):
        super().__init__(parent)
        self.parent_dlg = parent
        self.title("Banka Hesapları")
        self.geometry("1250x740")
        self.minsize(1000, 600)
        self.transient(parent)
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        self.kart = FinansService.banka_karti_getir(kart_id)
        if not self.kart:
            self.destroy()
            return
        self.title(f"Banka Hesapları — {self.kart.banka_adi}")
        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text=f"{self.kart.banka_adi} · Banka Hesapları",
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            frame,
            text="Her satır ayrı bir hesaptır. IBAN / şube / hesap no hesap satırındadır.",
        ).pack(anchor="w", pady=8)
        box = ttk.Frame(frame)
        box.pack(fill="both", expand=True)
        cols = ("kind", "name", "pb", "branch", "account_no", "iban", "balance", "tl_defter")
        self.table = ttk.Treeview(box, columns=cols, show="headings", height=10)
        for key, label, width in (
            ("kind", "Tür", 90),
            ("name", "Hesap adı", 240),
            ("pb", "PB", 50),
            ("branch", "Şube", 100),
            ("account_no", "Hesap no", 120),
            ("iban", "IBAN", 200),
            ("balance", "Bakiye", 120),
            ("tl_defter", "TL defter", 120),
        ):
            self.table.heading(key, text=label)
            self.table.column(
                key, width=width, anchor="e" if key in ("balance", "tl_defter") else "w"
            )
        self.table.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.info = tk.StringVar()
        ttk.Label(frame, textvariable=self.info, wraplength=1180).pack(anchor="w", pady=8)
        ttk.Label(frame, text="Seçilen hesabın hareketleri", font=("Segoe UI", 11, "bold")).pack(
            anchor="w"
        )
        low = ttk.Frame(frame)
        low.pack(fill="both", expand=True, pady=8)
        self.moves = ttk.Treeview(
            low, columns=("date", "kind", "number", "amount", "note"), show="headings", height=10
        )
        for key, label, width in (
            ("date", "Tarih", 100),
            ("kind", "İşlem", 180),
            ("number", "Belge no", 190),
            ("amount", "Tutar", 130),
            ("note", "Açıklama", 500),
        ):
            self.moves.heading(key, text=label)
            self.moves.column(key, width=width, anchor="e" if key == "amount" else "w")
        self.moves.pack(side="left", fill="both", expand=True)
        scroll2 = ttk.Scrollbar(low, orient="vertical", command=self.moves.yview)
        scroll2.pack(side="right", fill="y")
        self.moves.configure(yscrollcommand=scroll2.set)
        self.table.bind("<<TreeviewSelect>>", self.show_movements)
        self.table.bind("<Double-1>", lambda _e: self._duzenle())
        from finans_ui import _hareket_listesi_belge_bagla

        def _hareket_sonrasi_yenile():
            self._yenile()
            if hasattr(self.parent_dlg, "bakiyeleri_yenile"):
                self.parent_dlg.bakiyeleri_yenile()

        _hareket_listesi_belge_bagla(
            self.moves,
            self,
            _hareket_sonrasi_yenile,
            belge_alan="number",
            tur_alan="kind",
        )
        alt = ttk.Frame(frame)
        alt.pack(fill="x")
        ttk.Button(alt, text="Döviz Hesabı Aç (USD/EUR)", command=self._ekle).pack(side="left")
        ttk.Button(alt, text="Yeni Alt Hesap", command=self._ekle).pack(side="left", padx=8)
        ttk.Button(alt, text="Düzenle", command=self._duzenle).pack(side="left", padx=8)
        ttk.Button(alt, text="Yenile", command=self._yenile).pack(side="left", padx=8)
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        self._yenile()

    def _yenile(self):
        from database.hesap_siralama import hesap_sinif_gorunen_adi, hesaplari_sirala

        onceki = None
        try:
            sec = self.table.selection()
            if sec:
                onceki = sec[0]
        except tk.TclError:
            onceki = None
        self.kart = FinansService.banka_karti_getir(self.kart.id)
        self.accounts = {h.id: h for h in (self.kart.alt_hesaplar or [])}
        for item in self.table.get_children():
            self.table.delete(item)
        for h in hesaplari_sirala(self.accounts.values()):
            pb = FinansService.hesap_pb(h)
            value = FinansService.isletme_bakiyesi(h)
            tl = FinansService.isletme_tl_kayit_bakiyesi(h)
            sinif = hesap_sinif_gorunen_adi(h) or LABELS.get(h.alt_hesap_turu, h.alt_hesap_turu or "")
            self.table.insert(
                "",
                "end",
                iid=str(h.id),
                values=(
                    sinif,
                    h.hesap_adi,
                    pb,
                    h.sube or "—",
                    getattr(h, "hesap_no", None) or "—",
                    h.iban or "—",
                    FinansService.para_metni(value, pb, isaretli=True),
                    FinansService.para_metni(tl, "TRY", isaretli=True),
                ),
            )
        self.info.set(f"{len(self.accounts)} ayrı hesap · bakiyeler kendi PB + TL defter")
        if self.accounts:
            hedef = onceki if onceki and onceki in self.table.get_children() else self.table.get_children()[0]
            self.table.selection_set(hedef)
            self.table.focus(hedef)
            self.show_movements()

    def show_movements(self, event=None):
        selected = self.table.selection()
        if not selected:
            return
        h = self.accounts[int(selected[0])]
        pb = FinansService.hesap_pb(h)
        for item in self.moves.get_children():
            self.moves.delete(item)
        for m in sorted(h.hareketler or [], key=lambda x: (str(x.tarih), x.id), reverse=True):
            self.moves.insert(
                "",
                "end",
                values=(
                    m.tarih.strftime("%d.%m.%Y") if m.tarih else "",
                    m.hareket_turu,
                    m.belge_no,
                    FinansService.para_metni(m.tutar, getattr(m, "para_birimi", None) or pb),
                    m.aciklama or "",
                ),
            )
        self.info.set(
            f"{h.hesap_adi} · PB: {pb} · Açılış: "
            f"{FinansService.para_metni(h.acilis_bakiyesi, pb)} · "
            f"TL defter: {FinansService.para_metni(FinansService.tl_kayit_bakiyesi(h), 'TRY')} · "
            f"Hareket: {len(h.hareketler or [])}"
        )

    def _ekle(self):
        from finans_ui import AltHesapEkleDialog

        dialog = AltHesapEkleDialog(self, self.kart.id)
        self.wait_window(dialog)
        if dialog.result:
            self._yenile()
            if hasattr(self.parent_dlg, "bakiyeleri_yenile"):
                self.parent_dlg.bakiyeleri_yenile()
            if hasattr(self.parent_dlg, "_hesaplari_yenile"):
                self.parent_dlg._hesaplari_yenile()

    def _duzenle(self):
        selected = self.table.selection()
        if not selected:
            messagebox.showinfo("Hesap", "Düzenlemek için bir hesap seçin.", parent=self)
            return
        from finans_ui import AltHesapDuzenleDialog

        dialog = AltHesapDuzenleDialog(self, int(selected[0]))
        self.wait_window(dialog)
        if dialog.result:
            self._yenile()
            if hasattr(self.parent_dlg, "bakiyeleri_yenile"):
                self.parent_dlg.bakiyeleri_yenile()
            if hasattr(self.parent_dlg, "_hesaplari_yenile"):
                self.parent_dlg._hesaplari_yenile()
