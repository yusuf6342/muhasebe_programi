# -*- coding: utf-8 -*-
"""Cari kart — Borç / Alacak Dekontu penceresi."""

from __future__ import annotations

import tkinter as tk
from datetime import date
from decimal import Decimal
from tkinter import messagebox, ttk
import traceback
import uuid

from database.cari_bakiye_service import net_bakiye
from database.cari_dekont_service import (
    DEKONT_ALACAK,
    DEKONT_BORC,
    NITELIK_BILANCO,
    NITELIK_GELIR,
    NITELIK_GIDER,
    NITELIK_YOK,
    CariDekontService,
)
from tutar_bicim import tr_tutar, tutar_alani, tutar_coz


def _net_tutar(cari_id: int) -> Decimal:
    """net_bakiye dict döner; UI için Decimal net tutar çıkar."""
    try:
        nb = net_bakiye(int(cari_id))
        if isinstance(nb, dict):
            return Decimal(str(nb.get("bakiye") if nb.get("bakiye") is not None else 0))
        return Decimal(str(nb or 0))
    except Exception:
        return Decimal("0")


class CariDekontDialog(tk.Toplevel):
    def __init__(self, parent, cari, *, dekont_tur: str = DEKONT_BORC):
        super().__init__(parent)
        self.cari = cari
        self.dekont_tur = (
            DEKONT_ALACAK if (dekont_tur or "").upper() == DEKONT_ALACAK else DEKONT_BORC
        )
        self.result = None
        self._kayit_isleniyor = False
        baslik = "Borç Dekontu" if self.dekont_tur == DEKONT_BORC else "Alacak Dekontu"
        self.title(f"{baslik} — {cari.cari_kodu}")
        self.transient(parent)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        try:
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except Exception:
            pass

        try:
            self._form_kur(baslik)
        except Exception as exc:
            # Başlık set edildikten sonra patlarsa boş pencere kalmasın
            err = f"{exc}\n\n{traceback.format_exc()}"
            try:
                messagebox.showerror("Dekont açılamadı", str(exc), parent=parent)
            except Exception:
                pass
            try:
                self.destroy()
            except Exception:
                pass
            raise RuntimeError(f"Dekont formu kurulamadı: {exc}") from exc

    def _form_kur(self, baslik: str) -> None:
        bakiye = _net_tutar(int(self.cari.id))
        yon = "B" if bakiye > 0 else ("A" if bakiye < 0 else "Kapalı")

        govde = ttk.Frame(self, padding=12)
        govde.pack(fill="both", expand=True)
        ttk.Label(
            govde,
            text=(
                f"{self.cari.cari_kodu} — {self.cari.unvan}\n"
                f"Tür: {self.cari.cari_turu or '—'}  ·  Mevcut net: {tr_tutar(abs(bakiye), birim='TL')} {yon}\n"
                f"İşlem: {baslik} (cari muhasebe hesabını "
                f"{'borçlandırır' if self.dekont_tur == DEKONT_BORC else 'alacaklandırır'})"
            ),
            justify="left",
        ).pack(anchor="w")

        form = ttk.Frame(govde)
        form.pack(fill="x", pady=10)
        ttk.Label(form, text="Tarih").grid(row=0, column=0, sticky="w", pady=4)
        self.tarih = ttk.Entry(form, width=14)
        self.tarih.grid(row=0, column=1, sticky="w", padx=8)
        self.tarih.insert(0, date.today().strftime("%d.%m.%Y"))

        ttk.Label(form, text="Tutar").grid(row=1, column=0, sticky="w", pady=4)
        self.tutar = ttk.Entry(form, width=18)
        self.tutar.grid(row=1, column=1, sticky="w", padx=8)
        tutar_alani(self.tutar)

        ttk.Label(form, text="Karşı nitelik").grid(row=2, column=0, sticky="w", pady=4)
        self.nitelik = ttk.Combobox(
            form,
            values=(
                "YOK — yalnız cari / bilanço mahsup",
                "GELIR — gelir etkisi",
                "GIDER — gider etkisi",
                "BILANCO — gelir/gider yok",
            ),
            state="readonly",
            width=36,
        )
        self.nitelik.grid(row=2, column=1, sticky="w", padx=8)
        self.nitelik.set("YOK — yalnız cari / bilanço mahsup")

        ttk.Label(form, text="Karşı hesap (opsiyonel)").grid(row=3, column=0, sticky="w", pady=4)
        self.karsi = ttk.Entry(form, width=36)
        self.karsi.grid(row=3, column=1, sticky="ew", padx=8)

        ttk.Label(form, text="Açıklama").grid(row=4, column=0, sticky="w", pady=4)
        self.aciklama = ttk.Entry(form, width=42)
        self.aciklama.grid(row=4, column=1, sticky="ew", padx=8)
        self.aciklama.insert(0, baslik)
        form.columnconfigure(1, weight=1)

        # ttk.Label bazı temalarda foreground kabul etmez → tk.Label
        self.onizle_lbl = tk.Label(
            govde, text="", justify="left", fg="#1565c0", anchor="w"
        )
        self.onizle_lbl.pack(anchor="w", pady=4)
        self.nitelik.bind("<<ComboboxSelected>>", lambda _e: self._onizle())
        self.tutar.bind("<FocusOut>", lambda _e: self._onizle())

        alt = ttk.Frame(govde)
        alt.pack(fill="x", pady=(8, 0))
        ttk.Button(alt, text="İptal", command=self.destroy).pack(side="right")
        self._kaydet_btn = ttk.Button(alt, text="Kaydet", command=self.kaydet)
        self._kaydet_btn.pack(side="right", padx=8)
        self.after(50, self._onizle)
        try:
            self.geometry("560x360")
            self.minsize(480, 300)
        except tk.TclError:
            pass

    def _nitelik_kod(self) -> str:
        s = str(self.nitelik.get() or "")
        if s.startswith("GELIR"):
            return NITELIK_GELIR
        if s.startswith("GIDER"):
            return NITELIK_GIDER
        if s.startswith("BILANCO"):
            return NITELIK_BILANCO
        return NITELIK_YOK

    def _onizle(self):
        try:
            t = Decimal(str(tutar_coz(self.tutar.get()) or 0))
            borc, alacak = CariDekontService.dekont_cari_tutarlari(
                self.cari.cari_turu, self.dekont_tur, t if t > 0 else Decimal("0.01")
            )
            if t <= 0:
                self.onizle_lbl.configure(text="Pozitif tutar girin.")
                return
            nitelik = self._nitelik_kod()
            gg = "Gelir/gider etkisi yok (bilanço/cari)."
            if nitelik == NITELIK_GELIR:
                gg = (
                    "Gelir artar"
                    if self.dekont_tur == DEKONT_BORC
                    else "Gelir azalır (düzeltme)"
                )
            elif nitelik == NITELIK_GIDER:
                gg = (
                    "Gider azalır (düzeltme)"
                    if self.dekont_tur == DEKONT_BORC
                    else "Gider artar"
                )
            self.onizle_lbl.configure(
                text=(
                    f"Cari satır: Borç {tr_tutar(borc, birim='TL')} / Alacak {tr_tutar(alacak, birim='TL')}\n"
                    f"Rapor: {gg}\n"
                    f"Nakit/stok hareketi üretilmez."
                )
            )
        except Exception as exc:
            self.onizle_lbl.configure(text=str(exc))

    def kaydet(self):
        if self._kayit_isleniyor:
            return
        try:
            tarih = __import__("datetime").datetime.strptime(
                self.tarih.get().strip(), "%d.%m.%Y"
            ).date()
            tutar = Decimal(str(tutar_coz(self.tutar.get()) or 0))
        except Exception as exc:
            messagebox.showerror("Dekont", str(exc), parent=self)
            return
        self._kayit_isleniyor = True
        try:
            self._kaydet_btn.configure(state="disabled")
        except tk.TclError:
            pass
        self.update_idletasks()
        try:
            sonuc = CariDekontService.dekont_kaydet(
                int(self.cari.id),
                dekont_tur=self.dekont_tur,
                tutar=tutar,
                tarih=tarih,
                aciklama=self.aciklama.get().strip() or None,
                karsi_nitelik=self._nitelik_kod(),
                karsi_hesap=self.karsi.get().strip() or None,
                istek_anahtari=str(uuid.uuid4()),
            )
        except Exception as exc:
            messagebox.showerror("Dekont kaydedilemedi", str(exc), parent=self)
            self._kayit_isleniyor = False
            try:
                self._kaydet_btn.configure(state="normal")
            except tk.TclError:
                pass
            return
        self.result = sonuc
        messagebox.showinfo(
            "Dekont kaydedildi",
            f"{sonuc['islem_turu']}\nBelge: {sonuc['belge_no']}",
            parent=self,
        )
        self.destroy()
