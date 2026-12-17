"""KMH borç kapatma — gerçek kasa/banka hareketi. Planı ödendi işaretlemez."""

from __future__ import annotations

import uuid
import tkinter as tk
from datetime import date
from decimal import Decimal
from tkinter import messagebox, ttk

from database.kmh_ay_sonu_plan_service import (
    acik_kmh_borcu,
    hesap_bakiyesi_tarihte,
    kmh_borc_ode,
    kmh_nitelikli,
)
from database.database import get_session
from database.models.finans import FinansHesabi
from sqlalchemy import select
from sqlalchemy.orm import selectinload


def _para(v) -> str:
    return f"{Decimal(str(v or 0)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


class KmhBorcOdemeDialog(tk.Toplevel):
    def __init__(self, parent, hedef_hesap_id: int, yenile_cb=None, *, oneri_tutar=None):
        super().__init__(parent)
        self.title("KMH — Ödeme Yap / Borç Kapat")
        self.transient(parent)
        self.hedef_id = int(hedef_hesap_id)
        self.yenile_cb = yenile_cb
        self._istek = str(uuid.uuid4())
        self._kaydediyor = False
        self._kaynaklar: list[tuple[int, str, str]] = []

        with get_session() as s:
            hedef = s.scalar(
                select(FinansHesabi)
                .where(FinansHesabi.id == self.hedef_id)
                .options(selectinload(FinansHesabi.banka_karti))
            )
            if hedef is None:
                raise ValueError("KMH hesabı bulunamadı.")
            if not kmh_nitelikli(hedef, getattr(hedef, "banka_karti", None)):
                raise ValueError("Seçilen hesap KMH niteliğinde değil.")
            bak = hesap_bakiyesi_tarihte(s, hedef, date.today())
            borc = acik_kmh_borcu(bak)
            self._hedef_ad = hedef.hesap_adi
            hesaplar = list(
                s.scalars(
                    select(FinansHesabi)
                    .options(selectinload(FinansHesabi.banka_karti))
                    .where(FinansHesabi.aktif.is_(True))
                ).all()
            )
            for h in hesaplar:
                if int(h.id) == self.hedef_id:
                    continue
                tur = (h.hesap_turu or "").upper()
                if tur not in ("KASA", "BANKA"):
                    continue
                alt = (h.alt_hesap_turu or "").upper()
                if alt in ("KREDI_KARTI", "KREDILER", "POS"):
                    continue
                self._kaynaklar.append((int(h.id), tur, h.hesap_adi))

        ttk.Label(self, text=f"Hedef KMH: {self._hedef_ad}").pack(anchor="w", padx=10, pady=(10, 2))
        ttk.Label(
            self,
            text=f"Bugünkü bakiye {_para(bak)} · açık borç {_para(borc)}  "
                 "(plan satırı mali kayıt değildir)",
        ).pack(anchor="w", padx=10)

        govde = ttk.Frame(self)
        govde.pack(fill="x", padx=10, pady=8)
        ttk.Label(govde, text="Ödeme tarihi (gg.aa.yyyy)").grid(row=0, column=0, sticky="w")
        self.tarih = ttk.Entry(govde, width=14)
        self.tarih.insert(0, date.today().strftime("%d.%m.%Y"))
        self.tarih.grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(govde, text="Kaynak hesap").grid(row=1, column=0, sticky="w")
        self.kaynak = ttk.Combobox(
            govde,
            values=[f"{t} · {ad}" for _i, t, ad in self._kaynaklar],
            width=42,
            state="readonly",
        )
        if self._kaynaklar:
            self.kaynak.current(0)
        self.kaynak.grid(row=1, column=1, sticky="w", padx=6)
        ttk.Label(govde, text="Tutar").grid(row=2, column=0, sticky="w")
        self.tutar = ttk.Entry(govde, width=16)
        oneri = oneri_tutar if oneri_tutar is not None else borc
        if oneri and Decimal(str(oneri)) > 0:
            self.tutar.insert(0, _para(oneri))
        self.tutar.grid(row=2, column=1, sticky="w", padx=6)
        ttk.Label(govde, text="Dekont / açıklama").grid(row=3, column=0, sticky="w")
        self.acik = ttk.Entry(govde, width=42)
        self.acik.grid(row=3, column=1, sticky="w", padx=6)

        self.ozet = ttk.Label(self, text="", wraplength=480)
        self.ozet.pack(anchor="w", padx=10)
        self.tutar.bind("<KeyRelease>", lambda _e: self._onizle())
        self._onizle()

        btn = ttk.Frame(self)
        btn.pack(fill="x", padx=10, pady=10)
        self.btn_kaydet = ttk.Button(btn, text="Kaydet", command=self._kaydet)
        self.btn_kaydet.pack(side="right")
        ttk.Button(btn, text="Vazgeç", command=self.destroy).pack(side="right", padx=6)

    def _tutar(self):
        from liste_filtre_ui import sayi_oku_tr

        return sayi_oku_tr(self.tutar.get())

    def _onizle(self):
        t = self._tutar()
        if t is None:
            self.ozet.configure(text="Tutar okunamadı.")
            return
        self.ozet.configure(
            text=f"Kaydedilecek: {self.tarih.get()} · {self.kaynak.get()} → {self._hedef_ad} · {_para(t)} TL"
        )

    def _kaydet(self):
        from liste_filtre_ui import sayi_oku_tr, tarih_oku_tr

        t = tarih_oku_tr(self.tarih.get())
        tutar = sayi_oku_tr(self.tutar.get())
        if t is None:
            messagebox.showwarning("KMH", "Tarih gg.aa.yyyy olmalı.", parent=self)
            return
        if tutar is None or tutar <= 0:
            messagebox.showwarning("KMH", "Geçerli tutar girin.", parent=self)
            return
        idx = self.kaynak.current()
        if idx < 0:
            messagebox.showwarning("KMH", "Kaynak hesap seçin.", parent=self)
            return
        kid = self._kaynaklar[idx][0]
        if self._kaydediyor:
            return
        if not messagebox.askyesno(
            "KMH ödeme",
            f"{t.strftime('%d.%m.%Y')} tarihinde {_para(tutar)} TL "
            f"{self._hedef_ad} hesabına aktarılsın mı?",
            parent=self,
        ):
            return
        self._kaydediyor = True
        try:
            self.btn_kaydet.configure(state="disabled")
        except tk.TclError:
            pass
        try:
            sonuc = kmh_borc_ode(
                kaynak_hesap_id=kid,
                hedef_kmh_hesap_id=self.hedef_id,
                tarih=t,
                tutar=tutar,
                aciklama=self.acik.get().strip() or None,
                dekont_no=self.acik.get().strip() or None,
                istek_anahtari=self._istek,
            )
        except (ValueError, PermissionError) as hata:
            self._kaydediyor = False
            try:
                self.btn_kaydet.configure(state="normal")
            except tk.TclError:
                pass
            messagebox.showerror("KMH", str(hata), parent=self)
            return
        messagebox.showinfo(
            "KMH",
            f"Belge {sonuc['belge_no']}\n"
            f"Kapanan KMH: {_para(sonuc['kapanan_kmh'])}\n"
            f"Kalan borç: {_para(sonuc['sonra_borc'])}\n"
            f"Fazla mevduat: {_para(sonuc['fazla_mevduat'])}",
            parent=self,
        )
        if callable(self.yenile_cb):
            self.yenile_cb()
        self.destroy()


def kmh_odeme_ac(parent, hesap_id: int, yenile_cb=None, oneri_tutar=None):
    return KmhBorcOdemeDialog(parent, hesap_id, yenile_cb, oneri_tutar=oneri_tutar)
