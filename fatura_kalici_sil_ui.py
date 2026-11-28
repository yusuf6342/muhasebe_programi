"""Fatura kalıcı silme — ortak Onayla / Vazgeç penceresi (tüm fatura türleri)."""

from __future__ import annotations

import tkinter as tk
import uuid
from decimal import Decimal
from tkinter import messagebox, ttk

from tutar_bicim import tr_tutar


def _para(deger, pb: str = "TRY") -> str:
    try:
        return f"{tr_tutar(Decimal(str(deger or 0)))} {pb or 'TRY'}"
    except Exception:
        return f"{deger} {pb or 'TRY'}"


def _tarih(d) -> str:
    try:
        return d.strftime("%d.%m.%Y")
    except Exception:
        return str(d or "—")


class FaturaKaliciSilOnayDialog(tk.Toplevel):
    """«Bu faturayı kalıcı olarak silmek istiyor musunuz?» — varsayılan odak Vazgeç."""

    def __init__(self, parent, ozet: dict):
        super().__init__(parent)
        self.ozet = dict(ozet or {})
        self.result: dict | None = None  # {"neden", "istek_kimligi"} veya None
        self._kilitli = False
        self.title("Faturayı Kalıcı Sil")
        self.transient(parent)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        self.geometry("640x480")
        self.minsize(520, 400)
        self.protocol("WM_DELETE_WINDOW", self._vazgec)
        self.bind("<Escape>", lambda _e: self._vazgec())

        pb = self.ozet.get("para_birimi") or "TRY"
        ust = ttk.Frame(self, padding=(14, 12))
        ust.pack(fill="both", expand=True)

        ttk.Label(
            ust,
            text="Bu faturayı kalıcı olarak silmek istiyor musunuz?",
            font=("Segoe UI", 11, "bold"),
            wraplength=580,
        ).pack(anchor="w")

        bilgi = (
            f"Tür: {self.ozet.get('tur_etiket') or self.ozet.get('tur') or '—'}\n"
            f"Fatura no: {self.ozet.get('belge_no') or '—'}\n"
            f"Tarih: {_tarih(self.ozet.get('tarih'))}\n"
            f"Cari: {self.ozet.get('cari_adi') or '—'}\n"
            f"Toplam: {_para(self.ozet.get('toplam'), pb)}\n"
            f"Durum: {self.ozet.get('durum') or '—'}"
        )
        ttk.Label(ust, text=bilgi, justify="left", wraplength=580).pack(anchor="w", pady=(10, 8))

        etk = list(self.ozet.get("etkilenecek") or [])
        kor = list(self.ozet.get("korunacak") or [])
        if self.ozet.get("uyari") and self.ozet["uyari"] not in kor:
            kor.append(self.ozet["uyari"])

        if etk:
            ttk.Label(ust, text="Silmeden etkilenecekler:", font=("Segoe UI", 9, "bold")).pack(
                anchor="w"
            )
            ttk.Label(
                ust, text="• " + "\n• ".join(etk), justify="left", wraplength=580, foreground="#B71C1C"
            ).pack(anchor="w", pady=(2, 8))
        if kor:
            ttk.Label(ust, text="Korunacaklar / uyarılar:", font=("Segoe UI", 9, "bold")).pack(
                anchor="w"
            )
            ttk.Label(
                ust, text="• " + "\n• ".join(kor), justify="left", wraplength=580, foreground="#1565C0"
            ).pack(anchor="w", pady=(2, 8))

        ttk.Label(
            ust,
            text="Bu işlem IPTAL/arşiv değildir; kayıt veritabanından kalıcı silinir.",
            foreground="#666666",
            wraplength=580,
        ).pack(anchor="w", pady=(4, 6))

        ttk.Label(ust, text="Silme nedeni (zorunlu):").pack(anchor="w")
        self.neden_var = tk.StringVar(value="Kullanıcı kalıcı silme onayı")
        self.neden_ent = ttk.Entry(ust, textvariable=self.neden_var, width=64)
        self.neden_ent.pack(fill="x", pady=(2, 4))

        alt = tk.Frame(self, bg="#ECEFF1", padx=12, pady=10)
        alt.pack(fill="x", side="bottom")
        self.vazgec_btn = tk.Button(
            alt,
            text="Vazgeç",
            command=self._vazgec,
            padx=16,
            pady=6,
            font=("Segoe UI", 10),
            bg="#E0E0E0",
            fg="#111",
            default="active",
        )
        self.vazgec_btn.pack(side="right")
        self.onay_btn = tk.Button(
            alt,
            text="Onayla",
            command=self._onay,
            padx=16,
            pady=6,
            font=("Segoe UI", 10),
            bg="#C62828",
            fg="#fff",
            activebackground="#B71C1C",
            activeforeground="#fff",
        )
        self.onay_btn.pack(side="right", padx=(0, 8))
        self.vazgec_btn.focus_set()
        self.bind("<Return>", lambda _e: self._vazgec())

    def _vazgec(self):
        if self._kilitli:
            return
        self.result = None
        self.destroy()

    def _onay(self):
        if self._kilitli:
            return
        n = (self.neden_var.get() or "").strip()
        if not n:
            messagebox.showerror("Faturayı Kalıcı Sil", "Silme nedeni yazın.", parent=self)
            return
        self._kilitli = True
        try:
            self.onay_btn.configure(state="disabled")
            self.vazgec_btn.configure(state="disabled")
        except tk.TclError:
            pass
        self.result = {"neden": n, "istek_kimligi": str(uuid.uuid4())}
        self.destroy()


def fatura_kalici_sil_ac(
    parent,
    *,
    tur: str,
    fatura_id: int,
    yenile_callback=None,
    kapat_callback=None,
) -> bool:
    """Özet → Onayla/Vazgeç → ortak servis. Başarılıysa True."""
    from database.fatura_kalici_sil_service import (
        FaturaKaliciSilHatasi,
        kalici_sil,
        silme_ozeti,
    )

    try:
        ozet = silme_ozeti(tur, int(fatura_id))
    except FaturaKaliciSilHatasi as hata:
        messagebox.showerror("Faturayı Kalıcı Sil", str(hata), parent=parent)
        return False
    except Exception as hata:
        messagebox.showerror("Faturayı Kalıcı Sil", f"Özet alınamadı: {hata}", parent=parent)
        return False

    dlg = FaturaKaliciSilOnayDialog(parent, ozet)
    parent.wait_window(dlg)
    if not dlg.result:
        return False

    try:
        sonuc = kalici_sil(
            tur,
            int(fatura_id),
            neden=dlg.result["neden"],
            istek_kimligi=dlg.result.get("istek_kimligi"),
        )
    except FaturaKaliciSilHatasi as hata:
        messagebox.showerror("Faturayı Kalıcı Sil", str(hata), parent=parent)
        return False
    except Exception as hata:
        messagebox.showerror(
            "Faturayı Kalıcı Sil",
            f"Silinemedi; işlem geri alındı.\n{hata}",
            parent=parent,
        )
        return False

    messagebox.showinfo(
        "Faturayı Kalıcı Sil",
        f"{sonuc.get('belge_no') or fatura_id} kalıcı silindi.",
        parent=parent,
    )
    if callable(yenile_callback):
        try:
            yenile_callback()
        except Exception:
            pass
    if callable(kapat_callback):
        try:
            kapat_callback()
        except Exception:
            pass
    return True
