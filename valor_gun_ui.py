"""Valör Gün ayrıntısı: açık belgeler, kalan tutar, esas tarih ve gün etkisi."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk


def _tl(v) -> str:
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


class ValorGunAyrintiDialog(tk.Toplevel):
    def __init__(self, parent, cari: str, v: dict | None):
        super().__init__(parent)
        from database.valor_gun_service import ACIKLAMA, ayrinti_metni

        self.title(f"Valör Gün — {cari}")
        self.geometry("720x460")
        self.transient(parent)
        ttk.Label(self, text=cari, font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        ttk.Label(self, text=ayrinti_metni(v), justify="left", wraplength=680).pack(anchor="w", padx=12)
        ttk.Label(self, text=ACIKLAMA, justify="left", wraplength=680, foreground="#555").pack(
            anchor="w", padx=12, pady=(4, 6))
        ttk.Button(self, text="Kapat", command=self.destroy).pack(side="bottom", anchor="e", padx=12, pady=8)
        govde = ttk.Frame(self)
        govde.pack(fill="both", expand=True, padx=12)
        kolonlar = (("belge", "Açık belge", 200, "w"), ("tur", "Tür", 110, "w"),
                    ("kalan", "Kalan tutar", 120, "e"), ("tarih", "Esas tarih", 100, "w"),
                    ("gun", "Gün etkisi", 90, "e"))
        self.tablo = ttk.Treeview(govde, columns=[k[0] for k in kolonlar], show="headings")
        for kod, ad, gen, hiza in kolonlar:
            self.tablo.heading(kod, text=ad, anchor=hiza)
            self.tablo.column(kod, width=gen, anchor=hiza)
        sb = ttk.Scrollbar(govde, orient="vertical", command=self.tablo.yview)
        self.tablo.configure(yscrollcommand=sb.set)
        self.tablo.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for k in (v or {}).get("kalemler") or []:
            self.tablo.insert("", "end", values=(
                k["belge_no"], k["tur"], _tl(k["kalan"]),
                k["esas_tarih"].strftime("%d.%m.%Y") if k["esas_tarih"] else "—",
                "—" if k["gun"] is None else str(k["gun"]),
            ))
        self.bind("<Escape>", lambda _e: self.destroy())


def valor_metni(kayit: dict) -> str:
    v = kayit.get("valor_gun")
    return v["metin"] if v else "…"


class ValorGunIzleyici:
    """Bakiye raporlarında Valör Gün değerini arka planda yükler ve güncel tutar."""

    YOKLAMA_MS = 5000

    def __init__(self, tablo: ttk.Treeview, *, yeniden_oku, ciz, kayitlari_degistir, kolon: str = "valor_gun"):
        from datetime import date

        self.tablo = tablo
        self.kolon = kolon
        self._yeniden_oku = yeniden_oku
        self._ciz = ciz
        self._kayitlari_degistir = kayitlari_degistir
        self._jeton = 0
        self._kayitlar: list[dict] = []
        self._firma = self._firma_kimligi()
        self._gun = date.today()
        self._sayac = self._degisim()
        self._imza = None
        self._sorgu = False
        self._okunuyor = False
        self._koptu = False
        self._ipucu = None
        self._ipucu_metin = ""
        self.satir_kaydi = lambda iid: None
        tablo.bind("<Motion>", self._hareket, add="+")
        tablo.bind("<Leave>", lambda _e: self._ipucu_kapat(), add="+")
        tablo.bind("<Destroy>", lambda _e: self._ipucu_kapat(), add="+")
        tablo.after(self.YOKLAMA_MS, self._yokla)

    @staticmethod
    def _firma_kimligi():
        from database.session_manager import oturum

        return (oturum.company_id, oturum.db_path)

    @staticmethod
    def _degisim():
        from database.giris_ozet_service import degisim_sayaci

        return degisim_sayaci()

    def _canli(self) -> bool:
        try:
            return bool(self.tablo.winfo_exists()) and self._firma == self._firma_kimligi()
        except tk.TclError:
            return False

    def yukle(self, kayitlar: list[dict]) -> None:
        from datetime import date

        from database.valor_gun_service import HESAPLANAMADI, onbellegi_temizle, sunum, toplu_valor_gun
        from ui_bg import arka_planda

        self._kayitlar = kayitlar
        self._sayac = self._degisim()
        self._jeton += 1
        jeton = self._jeton
        referans = date.today()
        bakiyeler = {int(k["cari_id"]): k.get("bakiye") or 0 for k in kayitlar if k.get("cari_id")}

        def _is():
            onbellegi_temizle()
            return toplu_valor_gun(bakiyeler, rapor_tarihi=referans)

        def _uygula(sonuc):
            if jeton != self._jeton or not self._canli():
                return
            for k in kayitlar:
                k["valor_gun"] = sonuc.get(int(k["cari_id"])) or sunum(None, k.get("bakiye"), referans)
            self._ciz()

        def _hata(hata):
            import logging

            logging.getLogger("valor_gun").error("Valör Gün hesaplanamadı: %s", hata)
            sonuc = {}
            for cid, bak in bakiyeler.items():
                v = sunum(None, bak, referans)
                if v["bakiye"] != 0:
                    v.update(metin=HESAPLANAMADI, sebep=f"Valör hesabı yapılamadı: {hata}")
                sonuc[cid] = v
            _uygula(sonuc)

        arka_planda(self.tablo, _is, on_ok=_uygula, on_err=_hata)

    def _tazele(self) -> None:
        from ui_bg import arka_planda

        if self._okunuyor:
            return
        self._okunuyor = True
        self._sayac = self._degisim()

        def _ok(kayitlar):
            self._okunuyor = False
            if self._canli():
                self._kayitlari_degistir(list(kayitlar))

        def _err(e):
            import logging

            self._okunuyor = False
            logging.getLogger("valor_gun").error("Bakiye raporu yenilenemedi: %s", e)

        arka_planda(self.tablo, self._yeniden_oku, on_ok=_ok, on_err=_err)

    def _yokla(self) -> None:
        from datetime import date

        from database.giris_ozet_service import giris_degisim_imzasi
        from ui_bg import arka_planda

        try:
            if not self.tablo.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            if self._canli() and not self._okunuyor and self.tablo.winfo_ismapped():
                if date.today() != self._gun or self._degisim() != self._sayac:
                    self._gun = date.today()
                    self._tazele()
                elif not self._sorgu:
                    self._sorgu = True
                    arka_planda(self.tablo, giris_degisim_imzasi, on_ok=self._imza_geldi, on_err=self._imza_hatasi)
        finally:
            try:
                self.tablo.after(self.YOKLAMA_MS, self._yokla)
            except tk.TclError:
                pass

    def _imza_hatasi(self, _e) -> None:
        self._sorgu = False
        self._koptu = True

    def _imza_geldi(self, imza) -> None:
        self._sorgu = False
        if not self._canli():
            return
        once, self._imza = self._imza, imza
        if self._koptu or (once is not None and imza != once):
            self._koptu = False
            self._tazele()

    def ayrinti(self) -> None:
        from tkinter import messagebox

        sec = self.tablo.selection()
        k = self.satir_kaydi(sec[0]) if sec else None
        if not k:
            messagebox.showinfo("Valör Gün", "Ayrıntı için bir cari satırı seçin.", parent=self.tablo)
            return
        ValorGunAyrintiDialog(self.tablo.winfo_toplevel(),
                              f"{k.get('cari_kodu') or ''} {k.get('unvan') or ''}".strip(), k.get("valor_gun"))

    def _ipucu_kapat(self) -> None:
        if self._ipucu is not None:
            try:
                self._ipucu.destroy()
            except tk.TclError:
                pass
            self._ipucu = None
        self._ipucu_metin = ""

    def _hareket(self, event) -> None:
        from database.valor_gun_service import ACIKLAMA, ayrinti_metni

        sutun = self.tablo.identify_column(event.x)
        kolonlar = list(self.tablo["columns"])
        try:
            kod = kolonlar[int(sutun[1:]) - 1]
        except (ValueError, IndexError):
            kod = None
        if kod != self.kolon:
            self._ipucu_kapat()
            return
        satir = self.tablo.identify_row(event.y)
        k = self.satir_kaydi(satir) if satir else None
        if k is None and self.tablo.identify_region(event.x, event.y) != "heading":
            self._ipucu_kapat()
            return
        metin = ayrinti_metni(k.get("valor_gun")) if k else ACIKLAMA
        if metin == self._ipucu_metin and self._ipucu is not None:
            return
        self._ipucu_kapat()
        self._ipucu_metin = metin
        self._ipucu = tk.Toplevel(self.tablo)
        self._ipucu.wm_overrideredirect(True)
        self._ipucu.wm_geometry(f"+{event.x_root + 12}+{event.y_root + 16}")
        tk.Label(self._ipucu, text=metin, bg="#FFFFE0", relief="solid", bd=1, justify="left",
                 wraplength=460).pack()