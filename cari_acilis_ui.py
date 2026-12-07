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

        ttk.Label(form, text="Hedef bakiye (açılış kapsamı)").grid(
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
        ttk.Label(
            form,
            text="0,00 geçerli hedeftir; sıfırda yön gerekmez. Kapsam: açılış, devir ve açılış düzeltmesi.",
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(2, 0))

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
        hedef = f"{tr_tutar(plan['hedef_tutar'], birim='TL')} {plan['hedef_yon']}"
        if plan["fark_yon"]:
            fark = f"{tr_tutar(plan['fark_tutar'], birim='TL')} {plan['fark_yon']}"
        else:
            fark = "0,00 — yeni evrak yok"
        sonra = hedef
        self.ozet_lbl.configure(
            text=(
                f"Mevcut kapsam bakiyesi: {mevcut}\n"
                f"Hedef bakiye: {hedef}\n"
                f"Oluşacak fark: {fark}\n"
                f"İşlem sonrası beklenen bakiye: {sonra}\n"
                f"Etki: {plan['fark_anlam']}\n"
                f"(Açılış kasa, banka veya gelir/gider üretmez. Dönem içi fatura ve tahsilat bu kapsama girmez.)"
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


def acilis_evragi_ac(parent, islem_id: int, *, duzenle: bool = False):
    """Aynı açılış evrakı için tek pencere."""
    acik = getattr(parent, "_acilis_evrak_pencere", None)
    if acik is not None:
        try:
            if acik.winfo_exists() and int(getattr(acik, "islem_id", 0)) == int(islem_id):
                if duzenle:
                    acik._duzenlemeye_gec()
                acik.deiconify()
                acik.lift()
                acik.focus_force()
                return True
            acik.destroy()
        except tk.TclError:
            pass
    pencere = CariAcilisEvrakDialog(parent, int(islem_id), duzenle=duzenle)
    parent._acilis_evrak_pencere = pencere
    pencere.lift()
    pencere.focus_force()
    if hasattr(parent, "wait_window"):
        parent.wait_window(pencere)
    return True


class CariAcilisEvrakDialog(tk.Toplevel):
    """Kayıtlı açılış / devir / açılış düzeltmesi. Açmak hareket üretmez."""

    def __init__(self, parent, islem_id: int, *, duzenle: bool = False):
        super().__init__(parent)
        self.islem_id = int(islem_id)
        self._duzenle = bool(duzenle)
        self._kayit = CariDekontService.acilis_evragi_getir(self.islem_id)
        kod = self._kayit.get("cari_kodu") or ""
        self.title(f"Açılış Evrakı — {self._kayit.get('belge_no') or kod}")
        self.transient(parent)
        self.grab_set()
        try:
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except Exception:
            pass
        govde = ttk.Frame(self, padding=12)
        govde.pack(fill="both", expand=True)
        self.ozet = ttk.Label(govde, justify="left")
        self.ozet.pack(anchor="w")
        form = ttk.Frame(govde)
        form.pack(fill="x", pady=8)
        self.tarih = ttk.Entry(form, width=14)
        self.tutar = ttk.Entry(form, width=16)
        tutar_alani(self.tutar)
        self.yon = ttk.Combobox(
            form, values=("B — Borç", "A — Alacak"), state="readonly", width=18
        )
        self.aciklama = ttk.Entry(form, width=48)
        for i, (etiket, widget) in enumerate(
            (
                ("Tarih", self.tarih),
                ("Tutar", self.tutar),
                ("Yön", self.yon),
                ("Açıklama", self.aciklama),
            )
        ):
            ttk.Label(form, text=etiket).grid(row=i, column=0, sticky="w", pady=3)
            widget.grid(row=i, column=1, sticky="w", padx=8)
        alt = ttk.Frame(govde)
        alt.pack(fill="x", pady=(8, 0))
        self._duzenle_btn = ttk.Button(alt, text="Düzenle", command=self._duzenlemeye_gec)
        self._duzenle_btn.pack(side="left")
        self._iptal_btn = ttk.Button(alt, text="Sil / İptal Et", command=self._iptal)
        self._iptal_btn.pack(side="left", padx=6)
        self._kalici_btn = ttk.Button(alt, text="Kalıcı Sil", command=self._kalici_sil)
        self._kalici_btn.pack(side="left")
        self._vazgec_btn = ttk.Button(alt, text="Vazgeç", command=self.destroy)
        self._vazgec_btn.pack(side="right")
        self._kaydet_btn = ttk.Button(alt, text="Kaydet", command=self._kaydet)
        self._kaydet_btn.pack(side="right", padx=6)
        self._doldur()
        if duzenle:
            self._duzenlemeye_gec()
        else:
            self._salt()
        self.geometry("640x280")

    def _doldur(self):
        k = self._kayit
        t = k["tarih"]
        self.tarih.delete(0, "end")
        self.tarih.insert(0, t.strftime("%d.%m.%Y") if hasattr(t, "strftime") else str(t))
        borc, alacak = Decimal(str(k["borc"] or 0)), Decimal(str(k["alacak"] or 0))
        if borc > 0:
            tutar, yon = borc, "B — Borç"
        else:
            tutar, yon = alacak, "A — Alacak"
        self.tutar.delete(0, "end")
        self.tutar.insert(0, tr_tutar(tutar))
        self.yon.set(yon)
        self.aciklama.delete(0, "end")
        self.aciklama.insert(0, k.get("aciklama") or "")
        self.ozet.configure(
            text=(
                f"Belge: {k.get('belge_no')}   Tür: {k.get('islem_turu')}\n"
                f"Cari: {k.get('cari_kodu')} — {k.get('cari_unvan')}   Para birimi: TRY\n"
                f"Kaynak kimlik: {k.get('id')}"
                + ("   [iptal edilmiş]" if "[IPTAL:" in (k.get("aciklama") or "") else "")
            )
        )

    def _salt(self):
        for w in (self.tarih, self.tutar, self.aciklama):
            w.configure(state="readonly")
        self.yon.configure(state="disabled")
        self._kaydet_btn.configure(state="disabled")

    def _duzenlemeye_gec(self):
        self._duzenle = True
        for w in (self.tarih, self.tutar, self.aciklama):
            w.configure(state="normal")
        self.yon.configure(state="readonly")
        self._kaydet_btn.configure(state="normal")

    def _kaydet(self):
        if not self._duzenle:
            return
        try:
            tarih = __import__("datetime").datetime.strptime(self.tarih.get().strip(), "%d.%m.%Y").date()
            tutar = Decimal(str(tutar_coz(self.tutar.get()) or 0))
        except Exception as exc:
            messagebox.showerror("Açılış evrakı", str(exc), parent=self)
            return
        if str(self.yon.get()).startswith("A"):
            borc, alacak = Decimal("0"), tutar
        else:
            borc, alacak = tutar, Decimal("0")
        try:
            sonuc = CariDekontService.acilis_evragi_guncelle(
                self.islem_id,
                tarih=tarih,
                borc=borc,
                alacak=alacak,
                aciklama=self.aciklama.get().strip(),
            )
        except Exception as exc:
            messagebox.showerror("Kaydedilemedi", str(exc), parent=self)
            return
        if not sonuc.get("degisti"):
            messagebox.showinfo("Açılış evrakı", "Değişiklik yok. Yeni hareket üretilmedi.", parent=self)
        self.destroy()

    def _iptal(self):
        k = self._kayit
        if not messagebox.askyesno(
            "Sil / İptal Et",
            (
                f"{k.get('belge_no')}  {k.get('cari_kodu')}\n"
                f"Borç {tr_tutar(k.get('borc'))}  Alacak {tr_tutar(k.get('alacak'))}\n\n"
                "Bağımsız fiş silinir. Kaynaklı devir ters kayıtla kapatılır; "
                "kasa/banka hareketi üretilmez."
            ),
            parent=self,
        ):
            return
        neden = "Kullanıcı iptali"
        try:
            CariDekontService.acilis_evragi_iptal(self.islem_id, neden=neden)
        except Exception as exc:
            messagebox.showerror("İptal edilemedi", str(exc), parent=self)
            return
        self.destroy()

    def _kalici_sil(self):
        k = self._kayit
        if not messagebox.askyesno(
            "Kalıcı Sil",
            (
                f"{k.get('belge_no')}  hareket {self.islem_id}\n"
                f"Borç {tr_tutar(k.get('borc'))}  Alacak {tr_tutar(k.get('alacak'))}\n\n"
                "Bu fiş ve yalnız ona ait kalemler kalıcı silinir. Ters kayıt üretilmez.\n"
                "Bu fişe yazılmış kapatma payı kaynak belgenin dağıtılmamış tutarına döner. "
                "Kaynak tahsilat, devir ve diğer faturalar silinmez."
            ),
            parent=self,
        ):
            return
        from database.cari_service import CariService

        try:
            CariService.acilis_fisi_kalici_sil(self.islem_id, neden="Kullanıcı kalıcı silme")
        except Exception as exc:
            messagebox.showerror("Silinemedi", str(exc), parent=self)
            return
        self.destroy()
