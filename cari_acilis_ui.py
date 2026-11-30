# -*- coding: utf-8 -*-
"""Cari kart — Açılış Bakiyesi penceresi (hedef / fark / kayıt)."""

from __future__ import annotations

import tkinter as tk
from datetime import date
from decimal import Decimal
from tkinter import messagebox, ttk
import uuid

from database.cari_acilis_anlam import CARI_ALACAKLI, CARI_BORCLU
from database.cari_dekont_service import CariDekontService
from tutar_bicim import tr_tutar, tutar_alani, tutar_coz


class CariAcilisBakiyesiDialog(tk.Toplevel):
    def __init__(self, parent, cari):
        super().__init__(parent)
        self.cari = cari
        self.result = None
        self._kayit_isleniyor = False
        self.title(f"Açılış Bakiyesi — {cari.cari_kodu}")
        self.transient(parent)
        self.grab_set()
        try:
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except Exception:
            pass

        govde = ttk.Frame(self, padding=12)
        govde.pack(fill="both", expand=True)
        ttk.Label(
            govde,
            text=f"{cari.cari_kodu} — {cari.unvan}\nTür: {cari.cari_turu or '—'}",
            justify="left",
        ).pack(anchor="w")

        form = ttk.Frame(govde)
        form.pack(fill="x", pady=(10, 4))
        ttk.Label(form, text="Geçerli açılış tarihi").grid(row=0, column=0, sticky="w", pady=4)
        self.tarih = ttk.Entry(form, width=14)
        self.tarih.grid(row=0, column=1, sticky="w", padx=8)
        self.tarih.insert(0, date.today().strftime("%d.%m.%Y"))

        ttk.Label(form, text="Bu kapsam için hedef açılış bakiyesi").grid(
            row=1, column=0, sticky="w", pady=4
        )
        self.hedef = ttk.Entry(form, width=18)
        self.hedef.grid(row=1, column=1, sticky="w", padx=8)
        tutar_alani(self.hedef)

        ttk.Label(form, text="Yön").grid(row=2, column=0, sticky="w", pady=4)
        self.yon = ttk.Combobox(
            form, values=("B — Cari borçlu", "A — Cari alacaklı"), state="readonly", width=28
        )
        self.yon.grid(row=2, column=1, sticky="w", padx=8)
        self.yon.set("B — Cari borçlu")

        ttk.Label(form, text="Açıklama").grid(row=3, column=0, sticky="w", pady=4)
        self.aciklama = ttk.Entry(form, width=42)
        self.aciklama.grid(row=3, column=1, sticky="ew", padx=8)
        self.aciklama.insert(0, "Açılış / dönem devir")
        form.columnconfigure(1, weight=1)

        self.ozet_lbl = ttk.Label(govde, text="", justify="left")
        self.ozet_lbl.pack(anchor="w", pady=(8, 4))

        ttk.Label(govde, text="Mevcut açılış / devir kayıtları", font=("Segoe UI", 9, "bold")).pack(
            anchor="w"
        )
        kolonlar = ("tarih", "belge", "tur", "borc", "alacak", "aciklama")
        self.tablo = ttk.Treeview(govde, columns=kolonlar, show="headings", height=6)
        for k, b, w in (
            ("tarih", "Tarih", 90),
            ("belge", "Belge No", 120),
            ("tur", "Tür", 110),
            ("borc", "Borç", 90),
            ("alacak", "Alacak", 90),
            ("aciklama", "Açıklama", 200),
        ):
            self.tablo.heading(k, text=b)
            self.tablo.column(k, width=w)
        self.tablo.pack(fill="both", expand=True, pady=4)

        alt = ttk.Frame(govde)
        alt.pack(fill="x", pady=(8, 0))
        ttk.Button(alt, text="Önizle fark", command=self._onizle).pack(side="left")
        ttk.Button(alt, text="İptal", command=self.destroy).pack(side="right")
        self._kaydet_btn = ttk.Button(alt, text="Farkı Kaydet", command=self.kaydet)
        self._kaydet_btn.pack(side="right", padx=8)

        self.yon.bind("<<ComboboxSelected>>", lambda _e: self._onizle())
        self.hedef.bind("<FocusOut>", lambda _e: self._onizle())
        self.after(50, self._yenile_liste)
        self.after(80, self._onizle)
        try:
            self.geometry("720x480")
        except tk.TclError:
            pass

    def _yon_kod(self) -> str:
        return CARI_ALACAKLI if str(self.yon.get()).startswith("A") else CARI_BORCLU

    def _yenile_liste(self):
        for i in self.tablo.get_children():
            self.tablo.delete(i)
        ozet = CariDekontService.acilis_net_ozet(int(self.cari.id))
        for k in ozet["kayitlar"]:
            t = k["tarih"]
            self.tablo.insert(
                "",
                "end",
                values=(
                    t.strftime("%d.%m.%Y") if hasattr(t, "strftime") else str(t),
                    k["belge_no"],
                    k["islem_turu"],
                    tr_tutar(k["borc"], birim="TL") if k["borc"] else "",
                    tr_tutar(k["alacak"], birim="TL") if k["alacak"] else "",
                    (k["aciklama"] or "")[:60],
                ),
            )

    def _onizle(self):
        try:
            ham = tutar_coz(self.hedef.get())
            hedef = Decimal(str(ham or 0))
            plan = CariDekontService.acilis_fark_hesapla(
                int(self.cari.id), hedef_tutar=hedef, yon=self._yon_kod()
            )
        except Exception as exc:
            self.ozet_lbl.configure(text=str(exc))
            return
        mevcut = f"{tr_tutar(plan['net_mutlak'], birim='TL')} {plan['net_etiket']}"
        if plan["fark_yon"]:
            fark = f"{tr_tutar(plan['fark_tutar'], birim='TL')} {plan['fark_yon']}"
        else:
            fark = "0 (yeni hareket yok)"
        self.ozet_lbl.configure(
            text=(
                f"Mevcut açılış neti: {mevcut}\n"
                f"Hedef: {tr_tutar(plan['hedef_tutar'], birim='TL')} {plan['hedef_yon']}\n"
                f"İşlenecek fark: {fark}\n"
                f"Etki: {plan['fark_anlam']}\n"
                f"Muhasebe: {plan['muhasebe']}\n"
                f"(Açılış kasa/banka veya dönem geliri/gideri üretmez.)"
            )
        )

    def kaydet(self):
        if self._kayit_isleniyor:
            return
        try:
            tarih = __import__("datetime").datetime.strptime(
                self.tarih.get().strip(), "%d.%m.%Y"
            ).date()
            hedef = Decimal(str(tutar_coz(self.hedef.get()) or 0))
        except Exception as exc:
            messagebox.showerror("Açılış", str(exc), parent=self)
            return
        self._kayit_isleniyor = True
        try:
            self._kaydet_btn.configure(state="disabled")
        except tk.TclError:
            pass
        self.update_idletasks()
        try:
            sonuc = CariDekontService.acilis_hedef_uygula(
                int(self.cari.id),
                hedef_tutar=hedef,
                yon=self._yon_kod(),
                tarih=tarih,
                aciklama=self.aciklama.get().strip() or None,
                istek_anahtari=str(uuid.uuid4()),
            )
        except Exception as exc:
            messagebox.showerror("Açılış kaydedilemedi", str(exc), parent=self)
            self._kayit_isleniyor = False
            try:
                self._kaydet_btn.configure(state="normal")
            except tk.TclError:
                pass
            return
        self._kayit_isleniyor = False
        self.result = sonuc
        if not sonuc.get("yazildi"):
            messagebox.showinfo("Açılış", sonuc.get("mesaj") or "İşlenecek fark yok.", parent=self)
            self._yenile_liste()
            self._onizle()
            try:
                self._kaydet_btn.configure(state="normal")
            except tk.TclError:
                pass
            return
        messagebox.showinfo(
            "Açılış kaydedildi",
            f"Belge: {sonuc['belge_no']}\nFark işlendi.\n{sonuc.get('anlam') or ''}",
            parent=self,
        )
        self.destroy()
