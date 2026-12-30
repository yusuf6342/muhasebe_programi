"""Stok kartı engel listesi, ana birim değişikliği ve kalıcı silme pencereleri."""
from __future__ import annotations

import tkinter as tk
import weakref
from datetime import date
from decimal import Decimal
from tkinter import messagebox, ttk

import stok_kart_tema as sktema
from database import stok_kart_kullanim_service as kul
from stok_kart_tema import BEYAZ, tk_buton

_KARTLAR: "weakref.WeakSet" = weakref.WeakSet()


def kart_kaydet(dlg) -> None:
    _KARTLAR.add(dlg)


def kartlara_bildir(stok_id: int, *, silindi: bool, kaynak=None) -> None:
    for dlg in list(_KARTLAR):
        if dlg is kaynak:
            continue
        try:
            if not dlg.winfo_exists() or dlg.stok is None or int(dlg.stok.id) != int(stok_id):
                continue
            if silindi:
                dlg._kart_silindi_goster()
            else:
                dlg._kart_disaridan_degisti()
        except tk.TclError:
            pass


def listeyi_yenile(widget) -> None:
    """Açık Stok Kartları listesini yeniler."""
    w = widget
    while w is not None:
        yenile = getattr(w, "_stok_listesi_aciksa_yenile", None)
        if callable(yenile):
            try:
                yenile()
            except Exception:  # noqa: BLE001
                pass
            return
        w = getattr(w, "master", None)


def _bekle(parent, dlg):
    try:
        parent.wait_window(dlg)
    finally:
        try:
            if isinstance(parent, tk.Toplevel) and parent.winfo_exists():
                parent.grab_set()
        except tk.TclError:
            pass
    return dlg


def engel_ac(parent, e: dict) -> bool:
    tur, kimlik = e.get("ac"), e.get("kimlik")
    if not tur or kimlik is None:
        messagebox.showinfo("Evrak", f"{kul.engel_metni(e)}\nBu kayıt için buradan açılış tanımlı değil.", parent=parent)
        return False
    try:
        if tur == "hareket":
            from stok_evrak_ac import ac_stok_hareket_evragi

            return ac_stok_hareket_evragi(parent, kimlik)
        if tur in ("alis_fatura", "alis_irsaliye", "alis_siparis"):
            from alis_siparis_aktarim_ui import belge_ac

            return belge_ac(parent, tur.split("_", 1)[1], int(kimlik))
        if tur == "sarf_tuketim":
            from sarf_tuketim_ui import sarf_fisi_ac

            return sarf_fisi_ac(parent, int(kimlik), belge_no=e.get("no"))
        if tur == "servis_takip":
            from servis_takip_ui import servis_karti_ac

            return bool(servis_karti_ac(parent, int(kimlik), takip_no=e.get("no")))
        if tur == "stok_sayim":
            from stok_sayim_detay_ui import sayim_fis_detay_penceresi

            sayim_fis_detay_penceresi(parent, int(kimlik), lambda: None, sekme="fisler")
            return True
        dlg = None
        if tur == "satis_fatura":
            from app import CariDialog, SatisFaturasiDialog
            from database.satis_faturasi_service import SatisFaturasiService

            k = SatisFaturasiService.getir(kimlik)
            dlg = k and SatisFaturasiDialog(parent, fatura=k, cari_ac=lambda c: CariDialog(parent, c))
        elif tur == "satis_iade":
            from app import SatisIadeFaturasiDialog
            from database.satis_iade_faturasi_service import SatisIadeFaturasiService

            k = SatisIadeFaturasiService.getir(kimlik)
            dlg = k and SatisIadeFaturasiDialog(parent, iade=k)
        elif tur == "alis_iade":
            from alis_ui import AlisIadeFaturasiDialog
            from database.alis_iade_faturasi_service import AlisIadeFaturasiService

            k = AlisIadeFaturasiService.getir(kimlik)
            dlg = k and AlisIadeFaturasiDialog(parent, iade=k)
        elif tur == "satis_siparis":
            from database.satis_siparisi_service import SatisSiparisiService
            from satis_siparisi_ui import SatisSiparisiKarti

            k = SatisSiparisiService.getir(int(kimlik))
            dlg = k and SatisSiparisiKarti(parent, siparis=k)
        elif tur == "satis_irsaliye":
            from database.satis_irsaliyesi_service import SatisIrsaliyesiService
            from satis_irsaliyesi_ui import SatisIrsaliyesiDialog

            k = SatisIrsaliyesiService.getir(int(kimlik))
            dlg = k and SatisIrsaliyesiDialog(parent, irsaliye=k)
        elif tur == "teklif":
            from teklif_ui import TeklifDialog

            dlg = TeklifDialog(parent, teklif_id=int(kimlik))
        elif tur == "talep":
            from satin_alma_talep_ui import SatinAlmaTalepDialog

            dlg = SatinAlmaTalepDialog(parent, talep_id=int(kimlik))
        if not dlg:
            raise ValueError("Kaynak evrak bulunamadı.")
        _bekle(parent, dlg)
        return True
    except Exception as hata:  # noqa: BLE001
        messagebox.showerror("Evrak açılamadı", str(hata), parent=parent)
        return False


class EngelDialog(tk.Toplevel):
    def __init__(self, parent, baslik: str, aciklama: str, engeller: list[dict], *, pasif_secenegi=False):
        super().__init__(parent)
        self.title(baslik)
        self.transient(parent)
        self.configure(bg=BEYAZ)
        self.result = None
        self.engeller = list(engeller)
        govde = tk.Frame(self, bg=BEYAZ)
        govde.pack(fill="both", expand=True, padx=14, pady=12)
        tk.Label(govde, text=aciklama, bg=BEYAZ, justify="left", anchor="w", wraplength=720,
                 font=sktema.font(10, "bold", self)).pack(fill="x", pady=(0, 8))
        cer = tk.Frame(govde, bg=BEYAZ)
        cer.pack(fill="both", expand=True)
        kol = (("tur", "Belge / Kayıt Türü", 230), ("no", "Numara", 200), ("tarih", "Tarih", 95),
               ("durum", "Durum", 120), ("sinif", "Engel", 110))
        self.tablo = ttk.Treeview(cer, columns=[k[0] for k in kol], show="headings", height=10, selectmode="browse")
        for k, b, w in kol:
            self.tablo.heading(k, text=b)
            self.tablo.column(k, width=w, anchor="w")
        sb = ttk.Scrollbar(cer, orient="vertical", command=self.tablo.yview)
        self.tablo.configure(yscrollcommand=sb.set)
        self.tablo.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for i, e in enumerate(self.engeller):
            tr = e.get("tarih")
            self.tablo.insert("", "end", iid=str(i), values=(
                e["etiket"], e.get("no") or "", tr.strftime("%d.%m.%Y") if isinstance(tr, date) else (tr or ""),
                e.get("durum") or "", "Hareket" if e["tur"] == kul.HAREKET else "Belge bağı"))
        if self.engeller:
            self.tablo.selection_set("0")
        self.tablo.bind("<Double-1>", lambda _e: self.ac())
        toplam = {}
        for e in self.engeller:
            toplam[e["tablo"]] = e.get("adet", 1)
        tk.Label(govde, text=f"Toplam {sum(toplam.values())} bağlı kayıt bulundu (her türden en yeni 5 kayıt gösterilir).",
                 bg=BEYAZ, fg=sktema.IKINCIL, anchor="w").pack(fill="x", pady=(6, 0))
        alt = tk.Frame(govde, bg=BEYAZ)
        alt.pack(fill="x", pady=(10, 0))
        tk_buton(alt, "Evrakı Aç", self.ac, rol="ara").pack(side="left")
        if pasif_secenegi:
            tk_buton(alt, "Pasife Al", self._pasif, rol="ikincil").pack(side="left", padx=(8, 0))
        tk_buton(alt, "Kapat", self.destroy, rol="ikincil").pack(side="right")
        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()

    def ac(self):
        sec = self.tablo.selection()
        if sec:
            engel_ac(self, self.engeller[int(sec[0])])
            try:
                self.grab_set()
            except tk.TclError:
                pass

    def _pasif(self):
        self.result = "pasif"
        self.destroy()


def engelleri_goster(parent, baslik, aciklama, engeller, *, pasif_secenegi=False):
    return _bekle(parent, EngelDialog(parent, baslik, aciklama, engeller, pasif_secenegi=pasif_secenegi)).result


class BirimDegisimDialog(tk.Toplevel):
    """Ana birim değişikliğinin alternatif birim ve fiyatlara etkisi."""

    def __init__(self, parent, plan: dict, barkodlar):
        super().__init__(parent)
        self.title("Ana Birim Değişikliği")
        self.transient(parent)
        self.configure(bg=BEYAZ)
        self.plan, self.barkodlar, self.result = plan, list(barkodlar or []), None
        eski, yeni, oran = plan["eski"], plan["yeni"], plan["oran"]
        g = tk.Frame(self, bg=BEYAZ)
        g.pack(fill="both", expand=True, padx=14, pady=12)
        tk.Label(g, text=f"Ana birim: {eski} → {yeni}", bg=BEYAZ, font=sktema.font(12, "bold", self),
                 anchor="w").pack(fill="x")
        bilgi = (f"Karttaki doğrulanmış dönüşüm kullanılacak: 1 {yeni} = {kul._m(oran)} {eski}."
                 if oran else f"{eski} ile {yeni} arasında tanımlı dönüşüm yok. Aşağıdaki tanımları siz belirleyin.")
        tk.Label(g, text=bilgi, bg=BEYAZ, anchor="w", justify="left", wraplength=620).pack(fill="x", pady=(2, 8))

        self.satirlar = []
        adaylar = []
        if oran:
            adaylar.append((eski, Decimal(1) / oran, "eski ana birim"))
        for b in plan["altlar"]:
            ad = kul._ad(b)
            k = kul._anahtar(ad)
            if k == kul._anahtar(yeni):
                continue
            oneri = plan["harita"][k] / oran if (oran and k in plan["harita"]) else None
            onceki = plan["harita"].get(k) or kul._d(b.get("carpan"), Decimal(0))
            adaylar.append((ad, oneri, f"önce: 1 {ad} = {kul._m(onceki)} {eski}"))
        if adaylar:
            cer = ttk.LabelFrame(g, text="Alternatif birimler", padding=8)
            cer.pack(fill="x", pady=(0, 8))
            for i, (ad, oneri, not_) in enumerate(adaylar):
                tut = tk.BooleanVar(value=True)
                deger = tk.StringVar(value=kul._m(oneri.quantize(Decimal("0.000001"))) if oneri else "")
                ttk.Checkbutton(cer, text=f"1 {ad} =", variable=tut).grid(row=i, column=0, sticky="w", pady=2)
                ttk.Entry(cer, textvariable=deger, width=12).grid(row=i, column=1, padx=4)
                ttk.Label(cer, text=yeni).grid(row=i, column=2, sticky="w")
                ttk.Label(cer, text=not_, foreground=sktema.IKINCIL).grid(row=i, column=3, sticky="w", padx=(12, 0))
                self.satirlar.append((ad, tut, deger))
            ttk.Label(cer, text="Kaldırmak istediğiniz birimin işaretini kaldırın.",
                      foreground=sktema.IKINCIL).grid(row=len(adaylar), column=0, columnspan=4, sticky="w", pady=(4, 0))

        self.fiyat_modu = tk.StringVar(value="donustur" if oran else "")
        fiyatli = bool(plan["fiyatlar"] or plan["barkod_fiyatlari"] or plan["ekler"] or plan.get("hedef_fiyatlari"))
        self.fiyatli = fiyatli
        if fiyatli:
            cer = ttk.LabelFrame(g, text="Fiyat ve diğer tanımlar", padding=8)
            cer.pack(fill="x", pady=(0, 8))
            ozet = [f"{k}: {kul._m(v)}" for k, v in list(plan["fiyatlar"].items())[:6]]
            if len(plan["fiyatlar"]) > 6:
                ozet.append(f"+{len(plan['fiyatlar']) - 6} fiyat")
            ozet += [f"Barkod {b.get('barkod')}: {b.get('fiyat')}" for b in plan["barkod_fiyatlari"][:3]]
            ozet += [e["etiket"] for e in plan["ekler"][:5]]
            ozet += [f"{yeni} birim fiyatı ({k}): {kul._m(v)}" for k, v in list((plan.get("hedef_fiyatlari") or {}).items())[:3]]
            ttk.Label(cer, text="\n".join(ozet), justify="left").pack(anchor="w", pady=(0, 6))
            if oran:
                ek = f"; {yeni} için tanımlı fiyatlar kullanılır" if plan.get("hedef_fiyatlari") else ""
                ttk.Radiobutton(cer, text=f"Dönüşüm oranıyla {yeni} fiyatına çevir (× {kul._m(oran)}){ek}",
                                variable=self.fiyat_modu, value="donustur").pack(anchor="w")
            ttk.Radiobutton(cer, text=f"Tutarlar aynen kalsın; 1 {yeni} fiyatı olarak kullanılsın",
                            variable=self.fiyat_modu, value="koru").pack(anchor="w")
            ttk.Radiobutton(cer, text=f"Fiyatları Fiyat & Maliyet sekmesinde kendim düzelteceğim",
                            variable=self.fiyat_modu, value="duzelt").pack(anchor="w")
        alt = tk.Frame(g, bg=BEYAZ)
        alt.pack(fill="x", pady=(6, 0))
        tk_buton(alt, "Vazgeç", self.destroy, rol="ikincil").pack(side="right")
        tk_buton(alt, "Uygula", self.uygula, rol="kaydet").pack(side="right", padx=(0, 8))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()

    def uygula(self):
        mod = self.fiyat_modu.get() if self.fiyatli else "koru"
        if not mod:
            messagebox.showwarning("Ana Birim", "Fiyatların yeni birimde nasıl kullanılacağını seçin.", parent=self)
            return
        katsayi = {ad: (deger.get().strip() if tut.get() else None) for ad, tut, deger in self.satirlar}
        try:
            self.result = kul.plani_uygula(self.plan, self.barkodlar, katsayilar=katsayi, fiyat_modu=mod)
        except ValueError as hata:
            messagebox.showwarning("Ana Birim", str(hata), parent=self)
            return
        self.destroy()


def birim_degisimi_sor(parent, plan, barkodlar):
    return _bekle(parent, BirimDegisimDialog(parent, plan, barkodlar)).result


def kalici_sil_akisi(parent, stok_id: int, *, kapsam=None) -> str | None:
    """Dönüş: 'silindi', 'pasif' veya None."""
    from database.access import yazma_zorunlu

    kapsam = kapsam if kapsam is not None else kul.firma_kapsami()
    try:
        yazma_zorunlu("silme", mesaj="Stok kartını kalıcı silme yetkiniz yok.")
        kul.kapsam_dogrula(kapsam)
        durum = kul.kart_durumu(int(stok_id))
    except Exception as hata:  # noqa: BLE001
        messagebox.showerror("Kalıcı Sil", str(hata), parent=parent)
        return None
    tanim = f"{durum['stok_kodu']} — {durum['stok_adi']}"

    def engel(engeller):
        secim = engelleri_goster(parent, "Kalıcı Silinemez",
                                 f"{tanim} kalıcı silinemez. Kart aşağıdaki kayıtlarda kullanılıyor:",
                                 engeller, pasif_secenegi=durum["aktif"])
        if secim == "pasif" and messagebox.askyesno("Pasife Al", f"{tanim} pasife alınsın mı?", parent=parent):
            try:
                kul.pasife_al(int(stok_id), kapsam=kapsam)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Pasife Al", str(hata), parent=parent)
                return None
            kartlara_bildir(int(stok_id), silindi=False)
            return "pasif"
        return None

    if not durum["silinebilir"]:
        return engel(durum["silme_engelleri"])
    alt = ", ".join(f"{k} ({v})" for k, v in durum["alt_kayitlar"].items())
    mesaj = (f"{tanim}\n\nYalnız bu stok kartı kalıcı olarak silinecek. Bu işlem geri alınamaz."
             + (f"\n\nKarta ait tanımlar da kaldırılacak: {alt}." if alt else "")
             + "\n\nKalıcı olarak silinsin mi?")
    if not messagebox.askyesno("Kalıcı Sil", mesaj, icon="warning", default="no", parent=parent):
        return None
    try:
        kul.kalici_sil(int(stok_id), surum=durum["surum"], kapsam=kapsam)
    except kul.StokEngelHatasi as hata:
        return engel(hata.engeller)
    except Exception as hata:  # noqa: BLE001
        messagebox.showerror("Kalıcı Sil", str(hata), parent=parent)
        return None
    kartlara_bildir(int(stok_id), silindi=True, kaynak=parent)
    messagebox.showinfo("Kalıcı Sil", f"{tanim} kalıcı olarak silindi.", parent=parent)
    return "silindi"
