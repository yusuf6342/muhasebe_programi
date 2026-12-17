# -*- coding: utf-8 -*-
"""Cari kart — Hedef bakiye penceresi (açılış / tarihli / güncel)."""

from __future__ import annotations

import tkinter as tk
from datetime import date
from decimal import Decimal
from tkinter import messagebox, ttk
import uuid

from database.cari_acilis_anlam import CARI_ALACAKLI, CARI_BORCLU
from database.cari_dekont_service import (
    KAPSAM_ACILIS,
    KAPSAM_GUNCEL,
    KAPSAM_TARIHLI,
    CariDekontService,
)
from tutar_bicim import tr_tutar, tutar_alani, tutar_coz


class CariAcilisBakiyesiDialog(tk.Toplevel):
    """Hedef bakiye: açılış, tarihli gün sonu veya güncel kapsam."""

    KAPSAM_SECENEK = (
        ("Açılış kapsamı", KAPSAM_ACILIS),
        ("Tarihli gün sonu bakiyesi", KAPSAM_TARIHLI),
        ("Güncel toplam bakiye", KAPSAM_GUNCEL),
    )

    def __init__(self, parent, cari):
        super().__init__(parent)
        self.cari = cari
        self.result = None
        self._kayit_isleniyor = False
        self._hedef_bos = True
        self.title(f"Hedef Bakiye — {cari.cari_kodu}")
        self.transient(parent)
        self.grab_set()
        try:
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except Exception:
            pass

        # Sabit alt düğmeler — küçük ekranda her zaman görünür
        alt = ttk.Frame(self, padding=(12, 8))
        alt.pack(side="bottom", fill="x")
        ttk.Button(alt, text="Önizle fark", command=self._onizle).pack(side="left")
        ttk.Button(alt, text="İptal", command=self.destroy).pack(side="right")
        self._kaydet_btn = ttk.Button(alt, text="Farkı Kaydet", command=self.kaydet)
        self._kaydet_btn.pack(side="right", padx=8)

        # Kaydırılabilir orta içerik
        dis = ttk.Frame(self)
        dis.pack(side="top", fill="both", expand=True)
        tuval = tk.Canvas(dis, highlightthickness=0)
        sy = ttk.Scrollbar(dis, orient="vertical", command=tuval.yview)
        tuval.configure(yscrollcommand=sy.set)
        sy.pack(side="right", fill="y")
        tuval.pack(side="left", fill="both", expand=True)
        govde = ttk.Frame(tuval, padding=12)
        self._govde_id = tuval.create_window((0, 0), window=govde, anchor="nw")

        def _boyut(_e=None):
            tuval.configure(scrollregion=tuval.bbox("all"))
            try:
                tuval.itemconfigure(self._govde_id, width=tuval.winfo_width())
            except tk.TclError:
                pass

        govde.bind("<Configure>", _boyut)
        tuval.bind("<Configure>", _boyut)

        ttk.Label(
            govde,
            text=f"{cari.cari_kodu} — {cari.unvan}\nTür: {cari.cari_turu or '—'}",
            justify="left",
        ).pack(anchor="w")

        form = ttk.Frame(govde)
        form.pack(fill="x", pady=(10, 4))
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Kapsam").grid(row=0, column=0, sticky="w", pady=4)
        self.kapsam = ttk.Combobox(
            form,
            values=[x[0] for x in self.KAPSAM_SECENEK],
            state="readonly",
            width=36,
        )
        self.kapsam.grid(row=0, column=1, sticky="w", padx=8)
        self.kapsam.set(self.KAPSAM_SECENEK[0][0])

        ttk.Label(form, text="Hedef / mali etki tarihi").grid(row=1, column=0, sticky="w", pady=4)
        self.tarih = ttk.Entry(form, width=14)
        self.tarih.grid(row=1, column=1, sticky="w", padx=8)
        self.tarih.insert(0, date.today().strftime("%d.%m.%Y"))
        try:
            from ui_takvim import takvim_entry_bagla

            takvim_entry_bagla(self.tarih)
        except Exception:
            pass

        ttk.Label(form, text="Hedef bakiye").grid(row=2, column=0, sticky="w", pady=4)
        self.hedef = ttk.Entry(form, width=18)
        self.hedef.grid(row=2, column=1, sticky="w", padx=8)
        tutar_alani(self.hedef)

        ttk.Label(form, text="Yön").grid(row=3, column=0, sticky="w", pady=4)
        self.yon = ttk.Combobox(
            form, values=("B — Cari borçlu", "A — Cari alacaklı"), state="readonly", width=28
        )
        self.yon.grid(row=3, column=1, sticky="w", padx=8)
        self.yon.set("B — Cari borçlu")

        ttk.Label(form, text="Açıklama").grid(row=4, column=0, sticky="nw", pady=4)
        self.aciklama = tk.Text(form, width=48, height=3, wrap="word")
        self.aciklama.grid(row=4, column=1, sticky="ew", padx=8, pady=4)
        self.aciklama.insert("1.0", "Açılış / dönem devir")

        ttk.Label(
            form,
            text=(
                "Tarihli hedef, seçilen gün dahil toplam bakiyeyi; "
                "açılış hedefi yalnız açılış/devir toplamını düzeltir. "
                "0,00 geçerli hedeftir (alanı boş bırakmayın)."
            ),
            wraplength=420,
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self.ozet_lbl = ttk.Label(govde, text="", justify="left")
        self.ozet_lbl.pack(anchor="w", pady=(8, 4))

        ttk.Label(govde, text="Mevcut açılış / devir kayıtları", font=("Segoe UI", 9, "bold")).pack(
            anchor="w"
        )
        kolonlar = ("tarih", "belge", "tur", "borc", "alacak", "aciklama")
        self.tablo = ttk.Treeview(govde, columns=kolonlar, show="headings", height=5)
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

        self.kapsam.bind("<<ComboboxSelected>>", lambda _e: self._kapsam_degisti())
        self.yon.bind("<<ComboboxSelected>>", lambda _e: self._onizle())
        self.hedef.bind("<KeyRelease>", lambda _e: self._hedef_yazildi())
        self.hedef.bind("<FocusOut>", lambda _e: self._onizle())
        self.tarih.bind("<FocusOut>", lambda _e: self._onizle())
        self.tarih.bind("<KeyRelease>", lambda _e: self.after(300, self._onizle))
        self.after(50, self._yenile_liste)
        self.after(80, self._onizle)
        self._pencere_sigdir()

    def _pencere_sigdir(self) -> None:
        try:
            from ui_pencere import calisma_alani

            _x, _y, aw, ah = calisma_alani(self)
            gw = min(720, max(560, aw - 40))
            gh = min(560, max(420, ah - 60))
            self.minsize(520, 380)
            self.resizable(True, True)
            self.geometry(f"{gw}x{gh}")
        except Exception:
            try:
                self.geometry("680x520")
                self.minsize(520, 380)
                self.resizable(True, True)
            except tk.TclError:
                pass

    def _kapsam_kod(self) -> str:
        etiket = (self.kapsam.get() or "").strip()
        for ad, kod in self.KAPSAM_SECENEK:
            if ad == etiket:
                return kod
        return KAPSAM_ACILIS

    def _kapsam_degisti(self) -> None:
        k = self._kapsam_kod()
        if k == KAPSAM_ACILIS:
            self.aciklama.delete("1.0", "end")
            self.aciklama.insert("1.0", "Açılış / dönem devir")
        elif k == KAPSAM_TARIHLI:
            self.aciklama.delete("1.0", "end")
            self.aciklama.insert("1.0", "Tarihli gün sonu bakiye hedefi")
        else:
            self.aciklama.delete("1.0", "end")
            self.aciklama.insert("1.0", "Güncel bakiye hedefi")
        self._onizle()

    def _yon_kod(self) -> str:
        return CARI_ALACAKLI if str(self.yon.get()).startswith("A") else CARI_BORCLU

    def _tarih_oku(self) -> date:
        return __import__("datetime").datetime.strptime(
            self.tarih.get().strip(), "%d.%m.%Y"
        ).date()

    def _hedef_yazildi(self) -> None:
        self._hedef_bos = not (self.hedef.get() or "").strip()
        self.after(180, self._onizle)

    def _aciklama_metin(self) -> str:
        try:
            return (self.aciklama.get("1.0", "end") or "").strip()
        except tk.TclError:
            return ""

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

    def _hedef_coz(self) -> Decimal | None:
        """Boş → None (sıfır sayılmaz). Geçerli sıfır kullanıcı yazdıysa Decimal(0)."""
        ham = (self.hedef.get() or "").strip()
        if not ham:
            return None
        return Decimal(str(tutar_coz(ham)))

    def _onizle(self):
        try:
            hedef = self._hedef_coz()
            if hedef is None:
                self.ozet_lbl.configure(
                    text="Hedef tutarı girin (ör. 34.856,19). Boş alan sıfır kabul edilmez."
                )
                return
            tarih = self._tarih_oku()
            k = self._kapsam_kod()
            plan = CariDekontService.acilis_fark_hesapla(
                int(self.cari.id),
                hedef_tutar=hedef,
                yon=self._yon_kod(),
                kapsam=k,
                as_of=tarih if k == KAPSAM_TARIHLI else None,
            )
        except Exception as exc:
            self.ozet_lbl.configure(text=str(exc))
            return
        mevcut = f"{tr_tutar(plan['net_mutlak'], birim='TL')} {plan['net_etiket']}"
        hedef_metin = f"{tr_tutar(plan['hedef_tutar'], birim='TL')} {plan['hedef_yon']}"
        if plan["fark_yon"]:
            sutun = plan.get("fark_sutun") or (
                "Borç" if plan["fark_yon"] == CARI_BORCLU else "Alacak"
            )
            fark = f"{tr_tutar(plan['fark_tutar'], birim='TL')} → {sutun} sütunu"
        else:
            fark = "0,00 — yeni evrak yok"
        kod = plan.get("cari_kodu") or getattr(self.cari, "cari_kodu", "")
        as_of = plan.get("as_of")
        as_of_metin = (
            as_of.strftime("%d.%m.%Y") + " gün sonu dahil"
            if hasattr(as_of, "strftime")
            else (str(as_of) if as_of else "—")
        )
        guncel_m = plan.get("guncel_net")
        sonra_g = plan.get("sonrasi_guncel_net")
        self.ozet_lbl.configure(
            text=(
                f"Kart: {kod} (id {plan.get('cari_id') or self.cari.id})\n"
                f"Kapsam: {plan.get('kapsam_etiket')}\n"
                f"Hedef tarih / sınır: {as_of_metin if plan.get('kapsam') == KAPSAM_TARIHLI else tarih.strftime('%d.%m.%Y')}\n"
                f"Mevcut kapsam bakiyesi: {mevcut}\n"
                f"Hedef bakiye: {hedef_metin}\n"
                f"Oluşacak fark: {fark}\n"
                f"İşlem sonrası kapsam bakiyesi: {hedef_metin}\n"
                f"Beklenen güncel bakiye: {tr_tutar(abs(sonra_g or 0), birim='TL')} "
                f"{'B' if (sonra_g or 0) > 0 else ('A' if (sonra_g or 0) < 0 else 'Kapalı')}"
                f"  (şimdi {tr_tutar(abs(guncel_m or 0), birim='TL')})\n"
                f"Etki: {plan['fark_anlam']}\n"
                f"Açıklama (kayıtta): {(self._aciklama_metin() or '—')[:120]}"
            )
        )

    def kaydet(self):
        if self._kayit_isleniyor:
            return
        try:
            tarih = self._tarih_oku()
            hedef = self._hedef_coz()
            if hedef is None:
                raise ValueError("Hedef tutarı girin. Boş alan sıfır kabul edilmez.")
            k = self._kapsam_kod()
        except Exception as exc:
            messagebox.showerror("Hedef bakiye", str(exc), parent=self)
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
                aciklama=self._aciklama_metin() or None,
                istek_anahtari=str(uuid.uuid4()),
                kapsam=k,
                as_of=tarih if k == KAPSAM_TARIHLI else None,
            )
        except Exception as exc:
            messagebox.showerror("Kaydedilemedi", str(exc), parent=self)
            self._kayit_isleniyor = False
            try:
                self._kaydet_btn.configure(state="normal")
            except tk.TclError:
                pass
            return
        self._kayit_isleniyor = False
        self.result = sonuc
        if not sonuc.get("yazildi"):
            messagebox.showinfo(
                "Hedef bakiye", sonuc.get("mesaj") or "İşlenecek fark yok.", parent=self
            )
            self._yenile_liste()
            self._onizle()
            try:
                self._kaydet_btn.configure(state="normal")
            except tk.TclError:
                pass
            return
        mali = sonuc.get("mali_tarih") or tarih
        messagebox.showinfo(
            "Kaydedildi",
            (
                f"Belge: {sonuc['belge_no']}\n"
                f"Mali etki tarihi: {mali.strftime('%d.%m.%Y') if hasattr(mali, 'strftime') else mali}\n"
                f"{sonuc.get('anlam') or ''}"
            ),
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
    """Kayıtlı açılış / devir / düzeltme. Açmak hareket üretmez."""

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
