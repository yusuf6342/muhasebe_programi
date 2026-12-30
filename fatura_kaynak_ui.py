"""Satış faturasının kayıt kaynağı ve bağlı tahsilat makbuzları — salt okunur masaüstü görünümleri."""
from __future__ import annotations

import json
import tkinter as tk
from tkinter import messagebox, ttk

from database import kayit_kaynagi


def _para(v) -> str:
    if v is None:
        return "—"
    s = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} TL"


def _tarih(t) -> str:
    return t.strftime("%d.%m.%Y") if t else ""


def _zaman(t) -> str:
    return t.strftime("%d.%m.%Y %H:%M:%S") if t else kayit_kaynagi.ESKI


def _fatura_id(dialog):
    f = getattr(dialog, "fatura", None)
    return getattr(f, "id", None) if f is not None else None


def kaynak_satirlari(fatura_id) -> list[tuple[str, str]]:
    from database.database import get_session
    from database.models.satis_faturasi import SatisFaturasi

    if not fatura_id:
        return [("Durum", "Henüz kaydedilmedi")]
    with get_session() as s:
        f = s.get(SatisFaturasi, int(fatura_id))
        if f is None:
            return [("Durum", "Fatura bulunamadı")]
        k = kayit_kaynagi.oku(s, kayit_kaynagi.SATIS, f)
    satirlar = [
        ("Satışı Giren", k["kullanici"]),
        ("Kayıt Kaynağı", k["kaynak"]),
        ("Cihaz", k["cihaz"]),
        ("Kayıt Zamanı", _zaman(k["kayit_zamani"])),
        ("Son Düzenleyen", k["son_duzenleyen"] or "—"),
        ("Son Düzenleme", k["son_duzenleme"].strftime("%d.%m.%Y %H:%M:%S") if k["son_duzenleme"] else "—"),
    ]
    if k["tahsilat_tercihi"]:
        satirlar.append(("Oluşturma Tercihi", kayit_kaynagi.TERCIHLER.get(k["tahsilat_tercihi"], k["tahsilat_tercihi"])))
    return satirlar


class KaynakSekmesi(tk.Frame):
    def __init__(self, parent, dialog, zemin="white"):
        super().__init__(parent, bg=zemin)
        self.dialog, self.zemin = dialog, zemin
        self.degerler: dict[str, str] = {}

    def yenile(self):
        for c in self.winfo_children():
            c.destroy()
        try:
            satirlar = kaynak_satirlari(_fatura_id(self.dialog))
        except Exception:
            satirlar = [("Durum", "Kayıt bilgisi okunamadı")]
        self.degerler = dict(satirlar)
        for i, (ad, deger) in enumerate(satirlar):
            r, c = i % 3, (i // 3) * 2
            tk.Label(self, text=ad + ":", bg=self.zemin, font=("Segoe UI", 9, "bold")).grid(
                row=r, column=c, sticky="w", padx=(8 if c == 0 else 20, 4))
            tk.Label(self, text=deger, bg=self.zemin, font=("Segoe UI", 9)).grid(row=r, column=c + 1, sticky="w")


class TahsilatMakbuzlariPenceresi(tk.Toplevel):
    KOLONLAR = (
        ("no", "Makbuz No", 130, "w"), ("tarih", "Tarih", 85, "center"), ("saat", "İşlem Saati", 105, "center"),
        ("yontem", "Yöntem", 100, "w"), ("hesap", "Hesap", 150, "w"), ("toplam", "Makbuz Toplamı", 115, "e"),
        ("pay", "Bu Faturaya", 115, "e"), ("avans", "Avans Mahsubu", 105, "e"),
        ("kullanici", "Tahsilatı Giren", 130, "w"), ("durum", "Durum", 70, "center"),
    )

    def __init__(self, dialog, fatura_id):
        super().__init__(dialog)
        self.dialog, self.fatura_id = dialog, int(fatura_id)
        self.title("Tahsilat Makbuzları")
        self.transient(dialog)
        self.geometry("1180x360")
        govde = ttk.Frame(self, padding=10)
        govde.pack(fill="both", expand=True)
        self.ozet = ttk.Label(govde, font=("Segoe UI", 10, "bold"))
        self.ozet.pack(anchor="w", pady=(0, 6))
        alt = ttk.Frame(govde)
        alt.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(alt, text="Makbuzu Aç", command=self.ac).pack(side="left")
        ttk.Button(alt, text="Yenile", command=self.yenile).pack(side="left", padx=6)
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        self.diger = ttk.Label(govde, foreground="#555555", wraplength=1100, justify="left")
        self.diger.pack(side="bottom", anchor="w", pady=(6, 0))
        self.tablo = ttk.Treeview(govde, columns=[k[0] for k in self.KOLONLAR], show="headings", selectmode="browse")
        for k, b, w, h in self.KOLONLAR:
            self.tablo.heading(k, text=b, anchor=h)
            self.tablo.column(k, width=w, anchor=h)
        self.tablo.tag_configure("iptal", foreground="#9e9e9e")
        self.tablo.pack(fill="both", expand=True)
        self.tablo.bind("<Double-1>", lambda _e: self.ac())
        self.tablo.bind("<Return>", lambda _e: self.ac())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.yenile()

    def yenile(self):
        from database.fatura_makbuz_listesi import fatura_makbuzlari

        try:
            v = fatura_makbuzlari(self.fatura_id)
        except Exception as hata:
            self.ozet.configure(text=f"Tahsilat makbuzları okunamadı: {hata}")
            return
        self.veri = v
        self.title(f"Tahsilat Makbuzları — {v['fatura_no']}")
        self.ozet.configure(text=f"Fatura: {_para(v['toplam'])}    Kapanan: {_para(v['kapanan'])}    "
                                 f"Kalan: {_para(v['kalan'])}")
        self.tablo.delete(*self.tablo.get_children())
        for m in v["makbuzlar"]:
            iptal = m["durum"] in ("IPTAL", "İPTAL")
            self.tablo.insert("", "end", iid=str(m["makbuz_id"]), tags=("iptal",) if iptal else (), values=(
                m["makbuz_no"], _tarih(m["tarih"]), m["islem_saati"] or "Saati bilinmiyor", m["yontem"], m["hesap"],
                _para(m["tutar"]), _para(m["fatura_kapanan"]),
                _para(m["avans_mahsubu"]) if m["avans_mahsubu"] else "—", m["kullanici"],
                "İPTAL" if iptal else "AÇIK"))
        notlar = []
        if not v["makbuzlar"]:
            notlar.append("Bu faturaya bağlı tahsilat makbuzu yok.")
        if v["avans_mahsubu"]:
            notlar.append(f"Mevcut avans mahsubu: {_para(v['avans_mahsubu'])}")
        if v["diger_kapamalar"]:
            notlar.append("Diğer kapamalar: " + ", ".join(
                f"{x['belge_no']} {_para(x['tutar'])}" for x in v["diger_kapamalar"]))
        self.diger.configure(text="   ".join(notlar))

    def ac(self):
        secim = self.tablo.selection()
        if not secim:
            messagebox.showinfo("Tahsilat Makbuzları", "Açmak için bir makbuz seçin.", parent=self)
            return
        self.dialog._bagli_makbuzu_ac(int(secim[0]))


def makbuzlari_ac(dialog):
    from database.access import yetki_var

    if not yetki_var("finans_goruntuleme", "finans_duzenleme"):
        messagebox.showwarning("Tahsilat Makbuzları", "Tahsilat makbuzlarını görme yetkiniz yok.", parent=dialog)
        return None
    fid = _fatura_id(dialog)
    if not fid:
        messagebox.showinfo("Tahsilat Makbuzları", "Önce faturayı kaydedin.", parent=dialog)
        return None
    return TahsilatMakbuzlariPenceresi(dialog, fid)


def kaynak_bilgisi_ac(dialog):
    p = tk.Toplevel(dialog)
    p.title("Kayıt Bilgisi")
    p.transient(dialog)
    govde = ttk.Frame(p, padding=14)
    govde.pack(fill="both", expand=True)
    satirlar = kaynak_satirlari(_fatura_id(dialog))
    for r, (ad, deger) in enumerate(satirlar):
        ttk.Label(govde, text=ad, font=("Segoe UI", 10, "bold")).grid(row=r, column=0, sticky="w", pady=3)
        ttk.Label(govde, text=deger, font=("Segoe UI", 10)).grid(row=r, column=1, sticky="w", padx=(16, 0))
    ttk.Button(govde, text="Kapat", command=p.destroy).grid(row=len(satirlar), column=1, sticky="e", pady=(10, 0))
    p.bind("<Escape>", lambda _e: p.destroy())
    p.degerler = dict(satirlar)
    return p


# ─── Satış fatura listesi kolon görünürlüğü ─────────────────────────
SABIT_KOLONLAR = ("sec", "no")


def _ayar_yolu():
    from fatura_satir_kolon_prefs import ayar_dosyasi

    return ayar_dosyasi("satis_fatura_listesi")


def gizli_kolonlar() -> set[str]:
    try:
        return set(json.loads(_ayar_yolu().read_text(encoding="utf-8")).get("gizli") or []) - set(SABIT_KOLONLAR)
    except (OSError, ValueError, AttributeError):
        return set()


def gorunen_kolonlar(kolonlar, gizli=None) -> list[str]:
    gizli = gizli_kolonlar() if gizli is None else gizli
    return [k for k in kolonlar if k not in gizli]


def kolon_gorunurlugu_uygula(tablolar, sutun, kolonlar, gizli=None) -> None:
    gorunen = gorunen_kolonlar(kolonlar, gizli)
    for tablo in tablolar:
        tablo.configure(displaycolumns=gorunen if len(gorunen) != len(kolonlar) else "#all")
    if sutun is not None:
        sutun.gorunurluk_ayarla(gorunen)


def liste_kolon_ayarlari(parent, tablolar, sutun, kolonlar, basliklar, sonra=None):
    p = tk.Toplevel(parent)
    p.title("Kolon Ayarları")
    p.transient(parent)
    gizli = gizli_kolonlar()
    degiskenler = {}
    for i, k in enumerate(kolonlar):
        if k in SABIT_KOLONLAR:
            continue
        var = tk.BooleanVar(p, value=k not in gizli)
        degiskenler[k] = var
        ttk.Checkbutton(p, text=basliklar.get(k, k), variable=var).grid(
            row=i // 2, column=i % 2, sticky="w", padx=10, pady=2)

    def uygula():
        yeni = {k for k, v in degiskenler.items() if not v.get()}
        try:
            _ayar_yolu().write_text(json.dumps({"gizli": sorted(yeni)}), encoding="utf-8")
        except OSError as hata:
            messagebox.showerror("Kolon Ayarları", str(hata), parent=p)
            return
        kolon_gorunurlugu_uygula(tablolar, sutun, kolonlar, yeni)
        p.destroy()
        if sonra:
            sonra()

    ttk.Button(p, text="Uygula", command=uygula).grid(row=len(kolonlar), column=0, columnspan=2, pady=8)
    p.degiskenler, p.uygula = degiskenler, uygula
    return p
