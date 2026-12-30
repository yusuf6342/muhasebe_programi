"""Arızalı Ürün / Servis Takibi: liste, yeni kabul ve servis kartı."""
from __future__ import annotations

import io
import json
import os
import tempfile
import tkinter as tk
import uuid
import webbrowser
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from database import servis_takip_service as srv
from database.access import yetki_var
from database.islem_saati import saat_metni
from satis_tema import ACIK_BG, ACIK_SARI, BEYAZ, CIZGI, LACIVERT, SARI, font, stil_uygula, tk_buton, treeview_stil

BASLIK = "Arızalı Ürün / Servis Takibi"
KIRMIZI = "#B42318"
_acik_listeler: list = []
_bekleyen_ekler: dict = {}  # (kapsam, kabul_id) -> yüklenemeyen ekler


def _kapsam():
    from database.kar_zarar_tablo_service import oturum_kapsami
    return oturum_kapsami()


def _anahtar():
    return uuid.uuid4().hex


def tr(t, bos="—"):
    if not t:
        return bos
    if isinstance(t, str):
        t = date.fromisoformat(t[:10])
    return t.strftime("%d.%m.%Y")


def zm(t, s=None):
    return f"{tr(t)} {s[:5]}" if t and s else tr(t)


def tarih_oku(m):
    m = (m or "").strip()
    if not m:
        return ""
    for b in ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(m, b).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f"«{m}» geçerli bir tarih değil (GG.AA.YYYY).")


def sayi_oku(m, para=False):
    m = (m or "").strip().replace(" ", "")
    if not m:
        return ""
    if "," in m or (para and m.count(".") and len(m.rsplit(".", 1)[1]) == 3):
        m = m.replace(".", "").replace(",", ".")
    try:
        if not Decimal(m).is_finite():
            raise InvalidOperation
    except InvalidOperation:
        raise ValueError(f"«{m}» geçerli bir sayı değil.") from None
    return m


def para(v, pb="TRY"):
    if v in (None, ""):
        return "—"
    s = f"{Decimal(str(v)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} {'TL' if pb == 'TRY' else pb}"


def btn(p, m, f, rol="geri", side="left", **kw):
    b = tk_buton(p, m, f, rol=rol)
    b.configure(pady=3, padx=9, font=font(9, "bold", p.winfo_toplevel()), **kw)
    b.pack(side=side, padx=2, pady=2)
    return b


def tablo(p, kolonlar, yuk=8):
    f = ttk.Frame(p)
    t = ttk.Treeview(f, columns=[k[0] for k in kolonlar], show="headings", selectmode="browse", height=yuk)
    treeview_stil(t)
    for k, b, w in kolonlar:
        t.heading(k, text=b, anchor="w")
        t.column(k, width=w, minwidth=40, anchor="w", stretch=False)
    d = ttk.Scrollbar(f, orient="vertical", command=t.yview)
    y = ttk.Scrollbar(f, orient="horizontal", command=t.xview)
    t.configure(yscrollcommand=d.set, xscrollcommand=y.set)
    f.rowconfigure(0, weight=1)
    f.columnconfigure(0, weight=1)
    t.grid(row=0, column=0, sticky="nsew")
    d.grid(row=0, column=1, sticky="ns")
    y.grid(row=1, column=0, sticky="ew")
    f.pack(fill="both", expand=True)
    return t


def sigdir(w, en, boy):
    w.geometry(f"{min(en, w.winfo_screenwidth() - 40)}x{min(boy, w.winfo_screenheight() - 110)}+10+10")


def grab_devral(w, parent):
    """Modal bir karttan açılan pencere kullanılabilir kalır."""
    onceki = parent.grab_current()
    if onceki is None:
        return
    w.grab_set()

    def geri(e):
        if e.widget is w:
            try:
                onceki.grab_set()
            except tk.TclError:
                pass
    w.bind("<Destroy>", geri, add="+")


def pencere(parent, baslik, boyut=None, modal=False):
    w = tk.Toplevel(parent)
    w.title(baslik)
    if boyut:
        w.geometry(boyut)
    w.transient(parent.winfo_toplevel())
    if modal:
        onceki = parent.grab_current()
        w.grab_set()

        def geri(e):
            if e.widget is w and onceki is not None:
                try:
                    onceki.grab_set()
                except tk.TclError:
                    pass
        w.bind("<Destroy>", geri, add="+")
    return w


def listeleri_yenile():
    for l in list(_acik_listeler):
        if l.winfo_exists():
            l.yenile()
        else:
            _acik_listeler.remove(l)


class Gonderici:
    """Aynı içerik aynı anahtarla gider. Sonucu belirsiz istek çözülmeden yenisi üretilmez."""

    def __init__(self):
        self.anahtar, self.iz, self.belirsiz = _anahtar(), None, None

    def gonder(self, parent, fn, v):
        iz = json.dumps(v, sort_keys=True, default=str)
        if self.belirsiz is not None:
            try:
                r = srv.istek_sonucu(self.anahtar)
            except Exception:  # noqa: BLE001
                messagebox.showerror(BASLIK, "Önceki gönderimin sonucu hâlâ doğrulanamadı. Bağlantıyı kontrol edin.",
                                     parent=parent)
                return None
            if r is not None:
                self.__init__()
                messagebox.showinfo(BASLIK, f"Önceki gönderim kaydedilmiş: {r.get('takip_no') or ''}", parent=parent)
                return r
            if iz != self.iz and not messagebox.askyesno(
                    BASLIK, "Önceki gönderim sunucuda bulunamadı. Değiştirilmiş içerik gönderilsin mi?", parent=parent):
                return None
        if self.iz is not None and iz != self.iz:
            self.anahtar = _anahtar()
        self.iz = iz
        try:
            r = fn(v, self.anahtar)
        except ValueError as e:
            self.belirsiz = None
            raise e
        except Exception as e:  # noqa: BLE001
            self.belirsiz = v
            messagebox.showwarning(BASLIK, "İşlemin sonucu doğrulanamadı. Kayıt yapılmış olabilir.\n"
                                   f"Aynı düğmeye tekrar basarak sonucu güvenle sorgulayın.\n\n{type(e).__name__}",
                                   parent=parent)
            return None
        self.__init__()
        return r

    def kapatilabilir(self, parent):
        if self.belirsiz is None:
            return True
        return messagebox.askyesno(BASLIK, "Son gönderimin sonucu bilinmiyor. Kapatmak işlemi geri almaz. "
                                   "Yine de kapatılsın mı?", parent=parent)


# ------------------------------------------------------------------ seçici ve form
def secici(parent, baslik, ara, kolonlar, ilk=""):
    """ara(metin) -> [dict]; kolonlar [(anahtar, başlık, genişlik)]."""
    w = pencere(parent, baslik, "720x460", modal=True)
    ust = ttk.Frame(w, padding=8)
    ust.pack(fill="x")
    ttk.Label(ust, text="Ara:").pack(side="left")
    e = ttk.Entry(ust)
    e.pack(side="left", fill="x", expand=True, padx=6)
    e.insert(0, ilk)
    alt = ttk.Frame(w, padding=6)
    alt.pack(side="bottom", fill="x")
    g = ttk.Frame(w, padding=(8, 0))
    g.pack(fill="both", expand=True)
    t = tablo(g, kolonlar)
    veri, sonuc = {}, []

    def yukle(_e=None):
        try:
            rows = ara(e.get())
        except ValueError as h:
            messagebox.showwarning(baslik, str(h), parent=w)
            return
        t.delete(*t.get_children())
        veri.clear()
        for i, r in enumerate(rows):
            veri[str(i)] = r
            t.insert("", "end", iid=str(i), values=[r.get(k) if r.get(k) is not None else "" for k, *_ in kolonlar])
        if rows:
            t.selection_set("0")

    def sec(_e=None):
        if t.selection():
            sonuc.append(veri[t.selection()[0]])
            w.destroy()

    ttk.Button(ust, text="Ara", command=yukle).pack(side="left")
    ttk.Button(alt, text="Seç", command=sec).pack(side="right")
    ttk.Button(alt, text="Vazgeç", command=w.destroy).pack(side="right", padx=6)
    e.bind("<Return>", yukle)
    e.bind("<Down>", lambda _e: (t.focus_set(), t.focus("0")))
    t.bind("<Double-1>", sec)
    t.bind("<Return>", sec)
    w.bind("<Escape>", lambda _e: w.destroy())
    yukle()
    e.focus_set()
    w.wait_window()
    return sonuc[0] if sonuc else None


def cari_sec(parent, ilk=""):
    return secici(parent, "Cari Seç", srv.cari_ara, [("kod", "Kod", 100), ("unvan", "Unvan", 380),
                                                     ("telefon", "Telefon", 140)], ilk)


def stok_sec(parent, ilk=""):
    return secici(parent, "Stok Kartı Seç", srv.stok_ara, [("stok_kodu", "Kod", 120), ("stok_adi", "Ürün", 340),
                                                           ("marka", "Marka", 110), ("birim", "Birim", 70)], ilk)


def belge_sec(parent, tur, cari_id=None):
    def ara(q):
        rows = srv.belge_ara(tur, q, cari_id if not q else None)
        return [{**r, "t": tr(r["tarih"]), "p": para(r["tutar"])} for r in rows if not r["iptal"]]
    return secici(parent, srv.BELGELER[tur][0] + " Seç", ara, [
        ("no", "Belge No", 160), ("t", "Tarih", 100), ("etiket", "Tür", 150), ("p", "Tutar", 130),
        ("durum", "Durum", 100)])


class Alanlar:
    """(anahtar, etiket, tür, seçenek) listesinden form ızgarası kurar."""

    def __init__(self, p, tanim, deger=None, sutun=1, gen=34):
        self.f = ttk.Frame(p)
        self.t, self.v, self.w, self.sec = {}, {}, {}, {}
        deger = deger or {}
        for i, (a, et, tur, *s) in enumerate(tanim):
            r, c = divmod(i, sutun)
            self.t[a] = tur
            d = deger.get(a)
            ttk.Label(self.f, text=et).grid(row=r, column=c * 2, sticky="w", padx=(4, 6), pady=2)
            if tur == "onay":
                var = tk.BooleanVar(self.f, value=bool(d))
                w = ttk.Checkbutton(self.f, variable=var)
            elif tur == "sec":
                self.sec[a] = {str(m): k for k, m in s[0]}
                var = tk.StringVar(self.f, value=next((m for m, k in self.sec[a].items() if k == d), ""))
                w = ttk.Combobox(self.f, textvariable=var, values=list(self.sec[a]), state="readonly", width=gen - 2)
            else:
                if tur == "tarih":
                    d = tr(d, "")
                elif tur == "saat":
                    d = (d or "")[:5]
                elif tur in ("sayi", "para"):
                    d = srv.sayi(d) if d not in (None, "") else ""
                var = tk.StringVar(self.f, value="" if d is None else str(d))
                w = ttk.Combobox(self.f, textvariable=var, values=s[0], width=gen - 2) if tur == "oner" \
                    else ttk.Entry(self.f, textvariable=var, width=gen)
            w.grid(row=r, column=c * 2 + 1, sticky="ew", pady=2, padx=(0, 10))
            self.f.columnconfigure(c * 2 + 1, weight=1)
            self.v[a], self.w[a] = var, w

    def al(self, a):
        tur, d = self.t[a], self.v[a].get()
        if tur == "sec":
            return self.sec[a].get(d)
        if tur == "onay":
            return bool(d)
        if tur == "tarih":
            return tarih_oku(d)
        if tur in ("sayi", "para"):
            return sayi_oku(d, tur == "para")
        return d.strip()

    def yaz(self, a, d):
        if self.t[a] == "sec":
            d = next((m for m, k in self.sec[a].items() if k == d), "")
        self.v[a].set(d)

    def hepsi(self):
        return {a: self.al(a) for a in self.t}


def per_sec(sec, bos="Seçin…"):
    return [(None, bos)] + [(p["id"], f"{p['ad']} ({p['kod']})") for p in sec["personeller"]]


def zaman_alan(sec, et="Tarih"):
    return [("tarih", et + " *", "tarih"), ("saat", "Saat (bilinmiyorsa boş)", "saat")]


def zaman_tamamla(v, sec):
    if "saat" in v and v.get("tarih"):
        if v["saat"] == sec["saat"]:
            if v["tarih"] == sec["bugun"].isoformat():
                v["saat_otomatik"] = True
            else:
                v["saat"] = ""  # geçmiş tarihe güncel saat yazılmaz
    return v


def form(parent, baslik, tanim, gonder, deger=None, aciklama="", ek_kur=None, dugme="Kaydet"):
    """gonder(degerler, gonderici) sonuç dönerse pencere kapanır."""
    w = pencere(parent, baslik, modal=True)
    g = ttk.Frame(w, padding=12)
    g.pack(fill="both", expand=True)
    if aciklama:
        ttk.Label(g, text=aciklama, wraplength=560, justify="left", foreground=LACIVERT).pack(anchor="w", pady=(0, 8))
    ust = ttk.Frame(g)
    ust.pack(fill="x")
    al = Alanlar(g, tanim, deger, gen=44) if len(tanim) <= 10 else Alanlar(g, tanim, deger, sutun=2, gen=28)
    al.f.pack(fill="x")
    alt = ttk.Frame(g)
    alt.pack(side="bottom", fill="x", pady=(10, 0))
    gon, sonuc = Gonderici(), []
    w.al, w.ust = al, ust
    if ek_kur:
        ek_kur(w)

    def kaydet():
        b.configure(state="disabled")
        try:
            r = gonder(al.hepsi(), gon, w)
        except ValueError as e:
            messagebox.showwarning(baslik, str(e), parent=w)
            r = None
        finally:
            if w.winfo_exists():
                b.configure(state="normal")
        if r:
            sonuc.append(r)
            w.destroy()

    def kapat():
        if gon.kapatilabilir(w):
            w.destroy()

    b = ttk.Button(alt, text=dugme, command=kaydet)
    b.pack(side="right")
    ttk.Button(alt, text="Vazgeç", command=kapat).pack(side="right", padx=6)
    w.protocol("WM_DELETE_WINDOW", kapat)
    w.kaydet = kaydet
    w.wait_window()
    return sonuc[0] if sonuc else None


# ------------------------------------------------------------------ liste
KOLONLAR = [
    ("takip_no", "Takip No", 120), ("tarih", "Son İşlem", 90), ("islem_saati", "İşlem Saati", 105),
    ("sahip_ad", "Müşteri", 170), ("getiren", "Getiren", 120), ("urun_adi", "Ürün", 170),
    ("marka_model", "Marka / Model", 120), ("seri_no", "Seri No", 110), ("miktar", "Miktar", 75),
    ("durum", "Durum", 230), ("konum", "Şu Anda Kimde / Nerede", 230), ("kabul_tarihi", "Kabul", 90),
    ("gonderim", "Servise Gönderim", 110), ("donus", "Servisten Dönüş", 105), ("teslim", "Müşteriye Teslim", 110),
    ("teslim_alan", "Teslim Alan Personel", 140), ("sorumlu", "Sorumlu", 130), ("hedef", "Takip Hedefi", 170),
    ("bekleme", "Bekleme", 230),
]
VARSAYILAN_GIZLI = {"getiren", "marka_model"}
HIZLI = ("acik", "serviste", "onay", "hazir", "geciken", "hedefsiz", "tumu", "kapali", "taslak")
KONUM_F = [("", "Tümü"), ("MAGAZA", "Mağazada"), ("Y", "Yolda"), ("S", "Serviste"), ("C", "Müşteride"),
           ("X", "İstisna"), ("K", "Değişimde kalan")]


def hedef_metni(r):
    d = r["hedef_durum"]
    if d == "TAMAM":
        return "—"
    if d == "YOK":
        return "Belirlenmemiş"
    ek = {"GECIKTI": " (gecikti)", "BUGUN": " (bugün)"}.get(d, "")
    return f"{zm(r['hedef'], r['hedef_saat'])}{' dönüş' if r['hedef_tur'] == 'Dönüş' else ''}{ek}"


def bekleme_metni(r):
    return f"{r['bekleme']} gün — {r['bekleme_kaynak']}" if r["bekleme"] is not None else "—"


def hucre(r, k):
    if k == "miktar":
        return f"{srv.sayi(r[k])} {r['birim']}"
    if k == "islem_saati":
        return saat_metni(r[k])
    if k == "hedef":
        return hedef_metni(r)
    if k == "bekleme":
        return bekleme_metni(r)
    if k in ("tarih", "kabul_tarihi", "gonderim", "donus", "teslim"):
        return tr(r[k])
    if k == "takip_no":
        return f"{r[k]}/{r['sira']}"
    return r[k]


def _ayar():
    from fatura_satir_kolon_prefs import ayar_dosyasi
    return ayar_dosyasi("servis_takip_listesi")


def servis_takip_goster(app):
    srv._gerek("gor")
    app._icerigi_temizle()
    stil_uygula(root=app)
    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk is not None:
        kabuk.menu_secili_guncelle("aktivite")
    kok = tk.Frame(app.icerik, bg=ACIK_BG)
    kok.pack(fill="both", expand=True)
    ust = tk.Frame(kok, bg=LACIVERT)
    ust.pack(fill="x")
    tk.Label(ust, text="ARIZALI ÜRÜN / SERVİS TAKİBİ", bg=LACIVERT, fg=BEYAZ, font=font(14, "bold", app)).pack(
        side="left", padx=14, pady=5)
    tk.Label(ust, text="Müşteri emaneti — stok ve mali kayıt oluşturmaz", bg=LACIVERT, fg=ACIK_SARI,
             font=font(9, root=app)).pack(side="left")
    from aktivite_ui import aktivite_hub_goster
    btn(ust, "← Aktivite", lambda: aktivite_hub_goster(app), side="right")
    tk.Frame(kok, bg=SARI, height=2).pack(fill="x")
    l = ServisListesi(kok)
    l.pack(fill="both", expand=True)
    return l


def servis_listesi_penceresi(parent, cari_id=None, stok_id=None, baslik=""):
    try:
        srv._gerek("gor")
    except ValueError as e:
        messagebox.showwarning(BASLIK, str(e), parent=parent)
        return None
    w = pencere(parent, f"Servis Kayıtları — {baslik}")
    sigdir(w, 1250, 620)
    w.liste = ServisListesi(w, cari_id=cari_id, stok_id=stok_id)
    w.liste.pack(fill="both", expand=True)
    grab_devral(w, parent)
    return w


class ServisListesi(tk.Frame):
    ADET = 100

    def __init__(self, parent, cari_id=None, stok_id=None):
        super().__init__(parent, bg=ACIK_BG, padx=10, pady=6)
        self.kapsam = _kapsam()
        self.sabit = {k: v for k, v in (("cari_id", cari_id), ("stok_id", stok_id)) if v}
        self.gorunum = "tumu" if self.sabit else "acik"
        self.sayfa, self.sira, self.satirlar = 1, None, {}
        self.sec = srv.secenekler()
        arac = tk.Frame(self, bg=ACIK_BG)
        arac.pack(fill="x")
        if srv.izin("kabul"):
            btn(arac, "+ Yeni Kabul", self.yeni, "yeni")
        btn(arac, "Kartı Aç", self.ac, "duzenle")
        btn(arac, "Yenile", self.yenile)
        btn(arac, "Özetler", lambda: ozet_penceresi(self))
        if srv.izin("esle"):
            btn(arac, "Kullanıcı–Personel Eşleme", lambda: esleme_penceresi(self))
        btn(arac, "Kolon Ayarları", self.kolon_ayar, side="right")
        self.hizli = {}
        for i, g in enumerate(HIZLI):
            if i % 5 == 0:
                hizli = tk.Frame(self, bg=ACIK_BG)
                hizli.pack(fill="x")
            if self.sabit and g == "taslak":
                continue
            self.hizli[g] = btn(hizli, srv.GORUNUMLER[g], lambda g=g: self.gorunum_sec(g))
        f1 = tk.Frame(self, bg=ACIK_BG)
        f1.pack(fill="x", pady=3)
        tk.Label(f1, text="Ara / etiket okut:", bg=ACIK_BG).pack(side="left")
        self.ara = ttk.Entry(f1, width=40)
        self.ara.pack(side="left", padx=6)
        self.ara.bind("<Return>", lambda _e: self.filtrele())
        ttk.Button(f1, text="Filtrele", command=self.filtrele).pack(side="left")
        ttk.Button(f1, text="Temizle", command=self.temizle).pack(side="left", padx=4)
        ttk.Button(f1, text="Ayrıntılı Filtre ▾", command=self.detay_ac).pack(side="left")
        per = per_sec(self.sec, "Tümü")
        self.detay = Alanlar(self, [
            ("musteri", "Müşteri / telefon", "m"), ("urun", "Ürün / seri", "m"), ("servis", "Servis firması", "m"),
            ("durum", "Durum", "m"), ("konum", "Konum", "sec", KONUM_F), ("sorumlu_id", "Sorumlu", "sec", per),
            ("teslim_alan_id", "Teslim alan", "sec", per),
            ("tarih_alani", "Tarih türü", "sec", [("kabul_tarihi", "Kabul"), ("gonderim", "Gönderim"),
                                                  ("donus", "Dönüş"), ("teslim", "Teslim"), ("tarih", "Son işlem")]),
            ("bas", "Başlangıç", "tarih"), ("son", "Bitiş", "tarih")],
            {"konum": "", "tarih_alani": "kabul_tarihi"}, sutun=4, gen=18)
        self.f1 = f1
        alt = tk.Frame(self, bg=ACIK_BG)
        alt.pack(side="bottom", fill="x")
        self.bilgi = tk.Label(alt, bg=ACIK_BG, fg=LACIVERT, anchor="w")
        self.bilgi.pack(side="left")
        self.ileri = ttk.Button(alt, text="Sonraki ›", command=lambda: self.git(1))
        self.ileri.pack(side="right")
        self.geri = ttk.Button(alt, text="‹ Önceki", command=lambda: self.git(-1))
        self.geri.pack(side="right", padx=4)
        self.on = tk.Label(self, bg="#F3F6FA", fg=LACIVERT, anchor="w", justify="left", padx=8, pady=4,
                           highlightbackground=CIZGI, highlightthickness=1)
        self.on.pack(side="bottom", fill="x", pady=3)
        g = tk.Frame(self, bg=ACIK_BG)
        g.pack(fill="both", expand=True)
        self.t = tablo(g, KOLONLAR)
        for k, *_ in KOLONLAR:
            self.t.heading(k, command=lambda k=k: self.sirala(k))
        self.t.tag_configure("GECIKTI", foreground=KIRMIZI)
        self.t.tag_configure("BUGUN", foreground="#9A5B00")
        self.t.tag_configure("TAMAM", foreground="#667085")
        self.t.bind("<Double-1>", lambda _e: self.ac())
        self.t.bind("<Return>", lambda _e: self.ac())
        self.t.bind("<<TreeviewSelect>>", lambda _e: self.onizle())
        try:
            self.gizli = set(json.loads(_ayar().read_text(encoding="utf-8"))["gizli"])
        except (OSError, ValueError, KeyError, TypeError):
            self.gizli = set(VARSAYILAN_GIZLI)
        self.kolon_uygula()
        _acik_listeler.append(self)
        self.yenile()
        self._zaman = self.after(60000, self._oto)

    def destroy(self):
        try:
            self.after_cancel(self._zaman)
        except tk.TclError:
            pass
        if self in _acik_listeler:
            _acik_listeler.remove(self)
        super().destroy()

    def _oto(self):
        if self.winfo_exists():
            self.yenile(sessiz=True)
            self._zaman = self.after(60000, self._oto)

    def kolon_uygula(self):
        self.t.configure(displaycolumns=[k for k, *_ in KOLONLAR if k == "takip_no" or k not in self.gizli])

    def kolon_ayar(self):
        w = pencere(self, "Kolon Ayarları", modal=True)
        vs = {}
        for i, (k, b, _) in enumerate(KOLONLAR[1:]):
            vs[k] = tk.BooleanVar(w, value=k not in self.gizli)
            ttk.Checkbutton(w, text=b, variable=vs[k]).grid(row=i // 2, column=i % 2, sticky="w", padx=10, pady=2)

        def uygula():
            self.gizli = {k for k, v in vs.items() if not v.get()}
            _ayar().write_text(json.dumps({"gizli": sorted(self.gizli)}), encoding="utf-8")
            self.kolon_uygula()
            w.destroy()
        ttk.Button(w, text="Uygula", command=uygula).grid(row=99, column=0, columnspan=2, pady=8)

    def detay_ac(self):
        if self.detay.f.winfo_ismapped():
            self.detay.f.pack_forget()
        else:
            self.detay.f.pack(fill="x", after=self.f1, pady=3)

    def gorunum_sec(self, g):
        self.gorunum, self.sayfa = g, 1
        self.yenile()

    def temizle(self):
        self.ara.delete(0, "end")
        for a in self.detay.t:
            self.detay.yaz(a, {"tarih_alani": "kabul_tarihi", "sorumlu_id": None, "teslim_alan_id": None}.get(a, ""))
        self.sira = None
        self.filtrele()

    def filtrele(self):
        q = self.ara.get().strip()
        if q.upper().startswith("CINSRV:"):
            try:
                kid, sid = srv.etiket_coz(q)
            except ValueError as e:
                messagebox.showwarning(BASLIK, str(e), parent=self)
                return
            self.ara.delete(0, "end")
            servis_karti_ac(self, kid, satir_id=sid)
            return
        self.sayfa = 1
        self.yenile()

    def sirala(self, k):
        self.sira = (k, not self.sira[1]) if self.sira and self.sira[0] == k else (k, False)
        self.sayfa = 1
        self.yenile()

    def git(self, n):
        self.sayfa = max(1, self.sayfa + n)
        self.yenile()

    def yenile(self, sessiz=False):
        from islem_liste_sira_ui import gorunum_al, gorunum_ver
        if _kapsam() != self.kapsam:
            self.t.delete(*self.t.get_children())
            self.satirlar = {}
            self.bilgi.configure(text="Oturum veya firma değişti. Ekranı yeniden açın.")
            return
        for g, b in self.hizli.items():
            b.configure(bg=LACIVERT if g == self.gorunum else BEYAZ, fg=BEYAZ if g == self.gorunum else LACIVERT)
        try:
            f = {**self.detay.hepsi(), **self.sabit, "gorunum": self.gorunum, "q": self.ara.get()}
            r = srv.listele(f, self.sayfa, self.ADET, self.sira)
        except Exception as e:  # noqa: BLE001
            if sessiz:
                self.bilgi.configure(text="Liste yenilenemedi; gösterilen bilgi güncel olmayabilir.")
            else:
                messagebox.showwarning(BASLIK, str(e), parent=self)
            return
        durum = gorunum_al(self.t)
        self.t.delete(*self.t.get_children())
        self.satirlar = {}
        for x in r["kayitlar"]:
            if self.gorunum == "taslak":
                iid = f"t{x['id']}"
                d = {"takip_no": "TASLAK", "sahip_ad": x["sahip_ad"], "durum": "Taslak — kabul edilmedi",
                     "urun_adi": ", ".join(s.get("urun_adi") or "" for s in x["veri"]["taslak"].get("satirlar", []))}
                self.t.insert("", "end", iid=iid, values=[d.get(k, "") for k, *_ in KOLONLAR])
            else:
                iid = str(x["satir_id"])
                self.t.insert("", "end", iid=iid, tags=(x["hedef_durum"],), values=[hucre(x, k) for k, *_ in KOLONLAR])
            self.satirlar[iid] = x
        gorunum_ver(self.t, durum)
        self.bilgi.configure(text=f"{r['toplam']} satır · Sayfa {self.sayfa} · Güncelleme {r['zaman']:%H:%M}"
                             " · Takip hedefi işletme içidir, yasal süre değildir.")
        self.ileri.state(["!disabled"] if r["devam"] else ["disabled"])
        self.geri.state(["!disabled"] if self.sayfa > 1 else ["disabled"])
        self.onizle()

    def secili(self):
        s = self.t.selection()
        return self.satirlar.get(s[0]) if s else None

    def onizle(self):
        r = self.secili()
        if not r or "satir_id" not in r:
            self.on.configure(text="Ayrıntı için bir satır seçin; kartı açmak için çift tıklayın.")
            return
        self.on.configure(text=(
            f"{r['takip_no']}  ·  {r['sahip_ad']} {r['telefon']}  ·  Getiren: {r['getiren'] or '—'}  ·  "
            f"{r['urun_adi']} {r['marka_model']} {r['seri_no']}\n"
            f"Kabul {tr(r['kabul_tarihi'])} ({r['teslim_alan']})  →  Gönderim {tr(r['gonderim'])}  →  "
            f"Dönüş {tr(r['donus'])}  →  Teslim {tr(r['teslim'])}   ·   Sorumlu: {r['sorumlu'] or '—'}   ·   "
            f"Bekleme: {bekleme_metni(r)}"))

    def ac(self):
        r = self.secili()
        if r and _kapsam() == self.kapsam:
            servis_karti_ac(self, r["id"], satir_id=r.get("satir_id"), takip_no=r.get("takip_no"))

    def yeni(self):
        if _kapsam() == self.kapsam:
            KabulPenceresi(self, **self.sabit)


def ozet_penceresi(parent):
    o = srv.ozetler()
    w = pencere(parent, "Servis Özetleri", "760x600")
    m = lambda d: ", ".join(f"{srv.sayi(q)} {b}" for b, q in d.items()) or "0"  # noqa: E731
    s = [f"Kabul kartı: {o['kabul_sayisi']}    Ürün satırı: {o['satir_sayisi']}    "
         f"Ürün miktarı: {m(o['miktar'])}    Servise gönderim (tur): {o['tur_sayisi']}", "",
         f"FİRMAMIZDAKİ EMANET ÜRÜNLER: {m(o['magaza'])}", "", "SERVİS FİRMASI BAZINDA BEKLEYENLER"]
    s += [f"  {x['servis']}: {srv.sayi(x['miktar'])} {x['birim']}" for x in o["servis"]] or ["  Yok"]
    s += ["", "TESLİME HAZIR OLUP ALINMAYANLAR"]
    s += [f"  {x['takip_no']}  {x['sahip_ad']} — {x['urun_adi']} ({srv.sayi(x['miktar'])} {x['birim']}), "
          f"{x['bekleme']} gün" for x in o["hazir"]] or ["  Yok"]
    s += ["", "MARKA / ÜRÜN BAZINDA TEKRAR ARIZA"]
    s += [f"  {x['grup']}: {x['kayit']} kayıt, {x['tekrar']} tekrar arıza, {x['tur']} servis turu"
          for x in o["tekrar"]] or ["  Yok"]
    s += ["", "TAMAMLANAN İŞLEM SÜRELERİ" + (f" (ortalama {o['ortalama_gun']} gün)" if o["sureler"] else "")]
    s += [f"  {x['takip_no']}  {x['urun_adi']}: {x['gun']} gün" for x in o["sureler"]] or ["  Yok"]
    metin_kutusu(w, "\n".join(s))
    return w


def metin_kutusu(p, icerik, yuk=10):
    f = ttk.Frame(p)
    f.pack(fill="both", expand=True)
    t = tk.Text(f, wrap="word", height=yuk, font=("Segoe UI", 10), padx=8, pady=6, relief="flat")
    d = ttk.Scrollbar(f, command=t.yview)
    t.configure(yscrollcommand=d.set)
    d.pack(side="right", fill="y")
    t.pack(fill="both", expand=True)
    t.insert("1.0", icerik)
    t.configure(state="disabled")
    return t


def esleme_penceresi(parent):
    from database.hatirlatma_notu_service import HatirlatmaNotuService
    sec, es = srv.secenekler(), srv.eslesmeler()
    kul = HatirlatmaNotuService.firma_kullanicilari()
    adlar = {p["id"]: p["ad"] for p in sec["personeller"]}

    def kur(w):
        w.al.w["k"].bind("<<ComboboxSelected>>", lambda _e: w.al.yaz("p", es.get(w.al.al("k"))))

    def gonder(v, _g, _w):
        srv.personel_esle(v["k"], v["p"])
        return True
    form(parent, "Kullanıcı–Personel Eşleme", [
        ("k", "Kullanıcı", "sec", [(k["id"], k["etiket"] + (f" → {adlar[es[k['id']]]}" if es.get(k["id"]) in adlar else ""))
                                   for k in kul]),
        ("p", "Personel", "sec", per_sec(sec, "Eşleme yok"))], gonder,
        aciklama="Eşlenen personel yeni kabulde önseçili gelir ve hatırlatmalar bu kullanıcıya gider.")


# ------------------------------------------------------------------ ekler
def dosya_sec(parent, coklu=False):
    tipler = [("Resim ve PDF", "*.jpg *.jpeg *.png *.webp *.bmp *.pdf")]
    r = filedialog.askopenfilenames(parent=parent, filetypes=tipler) if coklu else \
        [filedialog.askopenfilename(parent=parent, filetypes=tipler)]
    return [x for x in r if x]


def ekleri_yukle(parent, kid, ekler):
    """ekler: [{v, yol, anahtar}]. Başarısızlar kayıt bazında bekletilir."""
    kalan, hatalar = [], []
    for e in ekler:
        try:
            srv.ek_ekle({**e["v"], "id": kid}, Path(e["yol"]).read_bytes(), e["anahtar"])
        except Exception as h:  # noqa: BLE001
            kalan.append(e)
            hatalar.append(f"{Path(e['yol']).name}: {h}")
    _bekleyen_ekler[(_kapsam(), kid)] = kalan
    if hatalar:
        messagebox.showwarning(BASLIK, "Servis kaydı kaydedildi ancak şu ekler yüklenemedi:\n\n" + "\n".join(hatalar)
                               + "\n\nKaydı yeniden girmeyin. «Fotoğraf ve Belgeler» sekmesinden yalnız eki yeniden deneyin.",
                               parent=parent)
    return not kalan


def yeni_ek(yol, tur, satir_id=None, aciklama=""):
    return {"v": {"tur": tur, "satir_id": satir_id, "dosya_adi": Path(yol).name, "aciklama": aciklama},
            "yol": yol, "anahtar": _anahtar()}


# ------------------------------------------------------------------ kabul
def aks_oku(m):
    sonuc = []
    for p in (m or "").split(","):
        p = p.strip()
        if not p:
            continue
        ad, _, q = p.partition("*")
        sonuc.append({"ad": ad.strip(), "miktar": sayi_oku(q) or "1"})
    return sonuc


def aks_yaz(l):
    return ", ".join(a["ad"] + (f"*{srv.sayi(a['miktar'])}" if str(a.get("miktar", "1")) != "1" else "") for a in l or [])


class UrunSatiri(ttk.LabelFrame):
    def __init__(self, pen, p, d=None):
        super().__init__(p, padding=6)
        self.pen, d = pen, d or {}
        self.stok_id, self.onceki = d.get("stok_id"), d.get("onceki_satir_id")
        self.dosyalar = []
        ust = ttk.Frame(self)
        ust.pack(fill="x")
        if srv.izin("stok"):
            ttk.Button(ust, text="Stok Kartından Seç…", command=self.stok).pack(side="left")
            ttk.Button(ust, text="Bağı Kaldır", command=self.bag_kaldir).pack(side="left", padx=4)
        self.bag = ttk.Label(ust, foreground="#475467")
        self.bag.pack(side="left", padx=6)
        ttk.Button(ust, text="Satırı Sil", command=lambda: pen.satir_sil(self)).pack(side="right")
        ttk.Button(ust, text="Fotoğraf Ekle…", command=self.foto).pack(side="right", padx=4)
        self.al = Alanlar(self, [
            ("urun_adi", "Ürün adı *", "m"), ("miktar", "Miktar *", "sayi"), ("birim", "Birim *", "oner", ["Adet", "Takım", "Set", "Çift", "Metre"]),
            ("marka", "Marka", "m"), ("model", "Model", "m"), ("seri_no", "Seri no", "m"),
            ("ariza", "Bildirilen arıza", "m"), ("gozlem", "İlk gözlem", "m"), ("hasar", "Görünür hasar", "m"),
            ("aks", "Aksesuar (Kutu, Kablo*2)", "m"), ("garanti", "Garanti", "sec", list(srv.GARANTI.items())),
            ("urun_kodu", "Ürün kodu", "m"), ("barkod", "Barkod", "m"), ("servis_ad", "Servis firması (biliniyorsa)", "m"),
        ], {"miktar": "1", "birim": "Adet", "garanti": "DOGRULANMADI", **d, "aks": aks_yaz(d.get("aksesuarlar"))},
            sutun=3, gen=18)
        self.al.f.pack(fill="x", pady=4)
        self.guncelle()

    def guncelle(self):
        m = [f"Stok kartı: {self.al.v['urun_kodu'].get()}" if self.stok_id else "Serbest ürün (stok kartı açılmaz)"]
        if self.onceki:
            m.append("Tekrar arıza")
        if self.dosyalar:
            m.append(f"{len(self.dosyalar)} fotoğraf seçildi")
        self.bag.configure(text=" · ".join(m))

    def stok(self, s=None):
        s = s or stok_sec(self, self.al.v["urun_adi"].get())
        if s:
            self.stok_id = s["id"]
            for a, b in (("urun_adi", "stok_adi"), ("urun_kodu", "stok_kodu"), ("marka", "marka"),
                         ("model", "model"), ("barkod", "barkod"), ("birim", "birim")):
                self.al.yaz(a, s[b])
            self.guncelle()

    def bag_kaldir(self):
        self.stok_id = None
        self.guncelle()

    def foto(self):
        self.dosyalar += dosya_sec(self, True)
        self.guncelle()

    def veri(self):
        v = self.al.hepsi()
        v["aksesuarlar"] = aks_oku(v.pop("aks"))
        v.update(stok_id=self.stok_id, onceki_satir_id=self.onceki)
        return v


class KabulPenceresi(tk.Toplevel):
    def __init__(self, parent, cari_id=None, stok_id=None, taslak=None, on=None):
        super().__init__(parent)
        self.title("Yeni Servis Kabulü")
        sigdir(self, 1280, 760)
        self.transient(parent.winfo_toplevel())
        grab_devral(self, parent)
        self.kapsam = _kapsam()
        self.sec = sec = srv.secenekler()
        self.gon, self.tgon = Gonderici(), Gonderici()
        self.taslak = (taslak["id"], taslak["surum"]) if taslak else None
        d = dict(taslak["veri"]["taslak"]) if taslak else dict(on or {})
        self.cari_id = d.get("cari_id")
        self.durum = tk.Label(self, text="TASLAK — ürün henüz kabul edilmedi", bg="#FFF4D6", fg="#7A4B00",
                              font=font(11, "bold", self), pady=5)
        self.durum.pack(fill="x")
        alt = tk.Frame(self, bg=ACIK_BG, padx=10, pady=6)
        alt.pack(side="bottom", fill="x")
        tk.Label(alt, text=f"Kaydı giren kullanıcı: {sec['kullanici']}", bg=ACIK_BG).pack(side="left")
        self.kb = btn(alt, "Kabulü Tamamla", self.kabul, "kaydet", side="right")
        btn(alt, "Taslak Kaydet", self.taslak_kaydet, side="right")
        if taslak:
            btn(alt, "Taslağı Sil", self.taslak_sil, "iptal", side="right")
        btn(alt, "Vazgeç", self.kapat, side="right")
        self.protocol("WM_DELETE_WINDOW", self.kapat)

        m = ttk.LabelFrame(self, text="Müşteri ve Kabul", padding=8)
        m.pack(fill="x", padx=10, pady=6)
        ust = ttk.Frame(m)
        ust.pack(fill="x")
        if srv.izin("cari"):
            ttk.Button(ust, text="Cari Seç…", command=self.cari).pack(side="left")
            ttk.Button(ust, text="Cari Bağını Kaldır", command=lambda: self.cari_ata(None)).pack(side="left", padx=4)
        self.cari_l = ttk.Label(ust, text="Cari kartı yok — müşteri bu kayıtta tutulur")
        self.cari_l.pack(side="left", padx=6)
        self.per_uyari = None
        if not sec["personeller"]:
            self.per_uyari = ttk.Frame(m)
            self.per_uyari.pack(anchor="w", pady=3)
            ttk.Label(self.per_uyari, foreground=KIRMIZI,
                      text="Aktif personel kartı yok. Kabul için Personel › Personel Kartları'ndan kart açın.").pack(side="left")
            if yetki_var("personel_duzenleme"):
                ttk.Button(self.per_uyari, text="Personel Kartı Aç…", command=self.personel_ac).pack(side="left", padx=6)
            ttk.Button(self.per_uyari, text="Personel Listesini Yenile", command=self.personel_yenile).pack(side="left", padx=6)
        ilk = {"tarih": sec["bugun"], "saat": sec["saat"], "teslim_alan_id": sec["benim_personel_id"], **d}
        per = per_sec(sec)
        self.al = Alanlar(m, [
            ("sahip_ad", "Ürün sahibi *", "m"), ("telefon", "Telefon", "m"), ("getiren", "Ürünü getiren", "m"),
            ("teslim_alan_id", "Teslim alan firma personeli *", "sec", per),
            ("tarih", "Kabul tarihi *", "tarih"), ("saat", "Kabul saati", "saat"),
            ("sorumlu_id", "Sorumlu personel", "sec", per), ("takip_tarihi", "Takip hedefi", "tarih"),
            ("takip_saati", "Takip saati", "saat"),
            ("irtibat_ad", "Farklı teslim irtibatı", "m"), ("irtibat_telefon", "İrtibat telefonu", "m"),
            ("ortak_cari", "Ortak cari (çok müşterili)", "onay"), ("not", "Not", "m"),
        ], ilk, sutun=3, gen=20)
        self.al.f.pack(fill="x", pady=4)
        ara = ttk.Frame(self)
        ara.pack(fill="x", padx=10)
        ttk.Button(ara, text="+ Aynı müşteriden ürün ekle", command=self.satir_ekle).pack(side="left")
        c = tk.Canvas(self, highlightthickness=0)
        sb = ttk.Scrollbar(c.master, command=c.yview)
        c.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        c.pack(fill="both", expand=True, padx=10, pady=6)
        self.ic = ttk.Frame(c)
        i = c.create_window(0, 0, window=self.ic, anchor="nw")
        self.ic.bind("<Configure>", lambda _e: c.configure(scrollregion=c.bbox("all")))
        c.bind("<Configure>", lambda e: c.itemconfigure(i, width=e.width))
        self.satirlar = []
        for s in d.get("satirlar") or [{}]:
            self.satir_ekle(s)
        try:
            if cari_id or self.cari_id:
                self.cari_ata(srv.cari_ara(cari_id=cari_id or self.cari_id)[0], doldur=bool(cari_id))
            if stok_id:
                r = srv.stok_ara(stok_id=stok_id)
                if r:
                    self.satirlar[0].stok(r[0])
        except ValueError as e:
            messagebox.showwarning(BASLIK, str(e), parent=self)

    def personel_ac(self):
        from personel_kart_ui import PersonelKartDialog
        w = PersonelKartDialog(self._root())
        w.transient(self)
        w.lift()
        w.bind("<Destroy>", lambda e: e.widget is w and self.after(50, self.personel_yenile), add="+")

    def personel_yenile(self):
        if not self.winfo_exists() or _kapsam() != self.kapsam:
            return
        self.sec["personeller"] = srv.secenekler()["personeller"]
        if not self.sec["personeller"]:
            return
        for a in ("teslim_alan_id", "sorumlu_id"):
            self.al.sec[a] = {str(m): k for k, m in per_sec(self.sec)}
            self.al.w[a].configure(values=list(self.al.sec[a]))
        if self.per_uyari is not None:
            self.per_uyari.destroy()
            self.per_uyari = None

    def cari(self):
        c = cari_sec(self, self.al.v["sahip_ad"].get())
        if c:
            self.cari_ata(c)

    def cari_ata(self, c, doldur=True):
        self.cari_id = c["id"] if c else None
        if not c:
            self.cari_l.configure(text="Cari kartı yok — müşteri bu kayıtta tutulur")
            self.al.yaz("ortak_cari", False)
            return
        self.cari_l.configure(text=f"Cari: {c['kod']} — {c['unvan']}" + (
            "   (ortak cari: gerçek ürün sahibini ve telefonunu yazın)" if c["ortak"] else ""))
        if doldur:
            self.al.yaz("ortak_cari", c["ortak"])
            self.al.yaz("sahip_ad", "" if c["ortak"] else c["unvan"])
            self.al.yaz("telefon", c["telefon"])

    def satir_ekle(self, d=None):
        s = UrunSatiri(self, self.ic, d)
        s.pack(fill="x", pady=3)
        self.satirlar.append(s)
        self._numara()

    def satir_sil(self, s):
        if len(self.satirlar) > 1:
            self.satirlar.remove(s)
            s.destroy()
            self._numara()

    def _numara(self):
        for i, s in enumerate(self.satirlar, 1):
            s.configure(text=f"Ürün {i}")

    def veri(self):
        if _kapsam() != self.kapsam:
            raise ValueError("Oturum veya firma değişti.")
        v = zaman_tamamla(self.al.hepsi(), self.sec)
        v.update(cari_id=self.cari_id, satirlar=[s.veri() for s in self.satirlar])
        if self.taslak:
            v.update(taslak_id=self.taslak[0], surum=self.taslak[1])
        return v

    def kapat(self):
        if self.gon.kapatilabilir(self):
            self.destroy()

    def taslak_kaydet(self):
        try:
            r = self.tgon.gonder(self, srv.taslak_kaydet, self.veri())
        except ValueError as e:
            messagebox.showwarning(BASLIK, str(e), parent=self)
            return
        if r:
            self.taslak = (r["id"], r["surum"])
            self.durum.configure(text="TASLAK KAYDEDİLDİ — ürün henüz kabul edilmedi. Fotoğraflar taslakta saklanmaz.")
            listeleri_yenile()

    def taslak_sil(self):
        if messagebox.askyesno(BASLIK, "Taslak silinsin mi?", parent=self):
            try:
                srv.taslak_sil(*self.taslak, _anahtar())
            except ValueError as e:
                messagebox.showwarning(BASLIK, str(e), parent=self)
                return
            listeleri_yenile()
            self.destroy()

    def kabul(self):
        self.kb.configure(state="disabled")
        self.durum.configure(text="Gönderiliyor…")
        self.update_idletasks()
        r = None
        try:
            v = self.veri()
            try:
                r = self.gon.gonder(self, srv.kabul_et, v)
            except srv.ServisHatasi as e:
                if e.kod != "benzer_kayit":
                    raise
                m = "\n".join(f"• {b['takip_no']} — {b['urun_adi']} {b['marka'] or ''} {b['model'] or ''} / {b['sahip_ad']}"
                              f" ({'aynı ürün' if b['ayni_urun'] else 'farklı ürün'}, "
                              f"{'aynı sahip' if b['ayni_sahip'] else 'farklı sahip'})" for b in e.detay["adaylar"])
                if messagebox.askyesno(BASLIK, f"Aynı seri numarasıyla açık kayıt var:\n\n{m}\n\nYine de yeni kabul açılsın mı?",
                                       parent=self, default="no"):
                    r = self.gon.gonder(self, srv.kabul_et, {**v, "benzer_onay": True})
        except ValueError as e:
            messagebox.showwarning(BASLIK, str(e), parent=self)
        if not r:
            self.kb.configure(state="normal")
            self.durum.configure(text="SONUÇ BİLİNMİYOR — tekrar «Kabulü Tamamla» ile sorgulayın"
                                 if self.gon.belirsiz else "KABUL EDİLMEDİ")
            return
        ekler = [yeni_ek(y, "KABUL_FOTO", sid) for s, sid in zip(self.satirlar, r["satir_idler"]) for y in s.dosyalar]
        self.durum.configure(text=f"KAYDEDİLDİ — {r['takip_no']}", bg="#DCF5E3", fg="#146C2E")
        parent = self.master
        self.destroy()
        if ekler:
            ekleri_yukle(parent, r["id"], ekler)
        listeleri_yenile()
        kart = servis_karti_ac(parent, r["id"])
        if kart and srv.izin("cikti") and messagebox.askyesno(
                BASLIK, f"Kabul kaydedildi: {r['takip_no']}\nÜrün Kabul Formu açılsın mı?", parent=kart):
            kart.yazdir("kabul")


# ------------------------------------------------------------------ kart
ISLEMLER = [("GONDER", "Servise Gönder"), ("SERVIS_ALDI", "Servisin Teslim Aldığını Kaydet"),
            ("DONUS", "Servisten Teslim Al"), ("KONTROL", "Kontrol Sonucu Gir"), ("TESLIM", "Müşteriye Teslim Et"),
            ("YONLENDIR", "Başka Servise Yönlendir"), ("DOGRUDAN", "Servisten Doğrudan Teslim"),
            ("DEGISIM", "Ürün Değişimi"), ("ISTISNA", "Kayıp / Hasar"), ("BULUNDU", "İstisna Çözüldü")]
TEKLIF_D = {"HAZIR": "Hazırlandı (bildirilmedi)", "BILDIRILDI": "Bildirildi, onay bekliyor",
            "ONAY": "Onaylandı", "RET": "Reddedildi"}
KANALLAR = ["Telefon", "WhatsApp", "Yüz yüze", "E-posta", "SMS"]


def servis_karti_ac(parent, kid, satir_id=None, takip_no=None):
    try:
        k = srv.getir(kid)
    except ValueError as e:
        messagebox.showerror(BASLIK, str(e), parent=parent)
        return None
    if takip_no and k["takip_no"] != takip_no:
        messagebox.showerror(BASLIK, "Seçilen servis kaydı bulunamadı.", parent=parent)
        return None
    if k["durum"] == "TASLAK":
        return KabulPenceresi(parent, taslak=k)
    return ServisKarti(parent, k, satir_id)


class ServisKarti(tk.Toplevel):
    def __init__(self, parent, k, satir_id=None):
        super().__init__(parent)
        self.k, self.sid, self.kapsam = k, satir_id or k["satirlar"][0]["id"], _kapsam()
        self.title(f"Servis Kartı — {k['takip_no']}")
        sigdir(self, 1300, 820)
        self.transient(parent.winfo_toplevel())
        grab_devral(self, parent)
        self.configure(bg=ACIK_BG)
        self.bas = tk.Frame(self, bg=BEYAZ, padx=12, pady=8, highlightbackground=CIZGI, highlightthickness=1)
        self.bas.pack(fill="x", padx=8, pady=6)
        self.arac = tk.Frame(self, bg=ACIK_BG)
        self.arac.pack(fill="x", padx=8)
        self.arac2 = tk.Frame(self, bg=ACIK_BG)
        self.arac2.pack(fill="x", padx=8)
        g = tk.Frame(self, bg=ACIK_BG)
        g.pack(fill="x", padx=8, pady=4)
        self.st = tablo(g, [("n", "No", 40), ("u", "Ürün", 220), ("s", "Seri No", 130), ("m", "Miktar", 80),
                            ("d", "Durum", 300), ("k", "Şu Anda Kimde / Nerede", 460)], yuk=min(4, max(2, len(k["satirlar"]))))
        self.st.bind("<<TreeviewSelect>>", self._secildi)
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.sekmeler = []
        for ad in ("Kabul Bilgileri", "Teslim Hareketleri ve Geçmiş", "Fotoğraf ve Belgeler", "Ücret ve Mali Evrak"):
            f = ttk.Frame(self.nb, padding=6)
            self.nb.add(f, text=f"  {ad}  ")
            self.sekmeler.append(f)
        self.ciz()
        self._zaman = self.after(30000, self._oto)

    def destroy(self):
        try:
            self.after_cancel(self._zaman)
        except tk.TclError:
            pass
        super().destroy()

    def _oto(self):
        if self.winfo_exists():
            if _kapsam() != self.kapsam:
                self.destroy()
                return
            if self.grab_current() is None:
                try:
                    k = srv.getir(self.k["id"])
                    if (k["surum"], len(k["ekler"])) != (self.k["surum"], len(self.k["ekler"])):
                        self.k = k
                        self.ciz()
                except Exception:  # noqa: BLE001
                    self.title(f"Servis Kartı — {self.k['takip_no']} (güncellenemedi)")
            self._zaman = self.after(30000, self._oto)

    @property
    def x(self):
        return next(s for s in self.k["satirlar"] if s["id"] == self.sid)

    def _secildi(self, _e=None):
        s = self.st.selection()
        if s and int(s[0]) != self.sid:
            self.sid = int(s[0])
            self.ciz()

    def yenile(self):
        if _kapsam() != self.kapsam:
            self.destroy()
            return
        self.k = srv.getir(self.k["id"])
        self.title(f"Servis Kartı — {self.k['takip_no']}")
        self.ciz()
        listeleri_yenile()

    # ---- çizim
    def ciz(self):
        k, x, g = self.k, self.x, self.x["g"]
        for f in (self.bas, self.arac, self.arac2, *self.sekmeler):
            for c in f.winfo_children():
                c.destroy()
        alanlar = [("Takip No", k["takip_no"]), ("Müşteri", f"{k['sahip_ad']}  {k['telefon'] or ''}"),
                   ("Ürün", f"{x['urun_adi']} ({srv.sayi(x['miktar'])} {x['birim']})"),
                   ("Durum", k["durum_metni"]), ("Şu Anda Kimde / Nerede?", g["konum"]),
                   ("Sorumlu Personel", k["sorumlu_ad"] or "Atanmadı"), ("Sonraki Takip", hedef_metni(g)),
                   ("Bekleme", bekleme_metni(g))]
        for i, (a, v) in enumerate(alanlar):
            r, c = divmod(i, 4)
            h = tk.Frame(self.bas, bg=BEYAZ)
            h.grid(row=r, column=c, sticky="nw", padx=6, pady=3)
            self.bas.columnconfigure(c, weight=1, uniform="b")
            tk.Label(h, text=a, bg=BEYAZ, fg="#667085", font=font(9, root=self)).pack(anchor="w")
            renk = KIRMIZI if a == "Sonraki Takip" and g["hedef_durum"] == "GECIKTI" else LACIVERT
            tk.Label(h, text=v, bg=BEYAZ, fg=renk, font=font(11, "bold", self), wraplength=290,
                     justify="left").pack(anchor="w")
        self.st.delete(*self.st.get_children())
        for s in k["satirlar"]:
            self.st.insert("", "end", iid=str(s["id"]), values=(
                s["sira"], s["urun_adi"], s["seri_no"] or "", f"{srv.sayi(s['miktar'])} {s['birim']}",
                s["g"]["durum"], s["g"]["konum"]))
        self.st.selection_set(str(self.sid))

        yaz, acik = srv.izin("teslim"), k["durum"] == "ACIK"
        if yaz and acik:
            turler = {a["tur"] for s in k["satirlar"] for a in s["ozet"]["konumlar"]}
            diger = []
            for i, (t, ad) in enumerate(ISLEMLER):
                if turler & set(srv._IZINLI[t]):
                    if i < 5:
                        btn(self.arac, ad, lambda t=t: self.islem(t), "kaydet")
                    else:
                        diger.append((t, ad))
            if diger:
                db = tk.Menubutton(self.arac, text="Diğer İşlemler ▾", relief="raised", padx=8, pady=3)
                dm = tk.Menu(db, tearoff=0)
                for t, ad in diger:
                    dm.add_command(label=ad, command=lambda t=t: self.islem(t))
                db["menu"] = dm
                db.pack(side="left", padx=4)
        if yaz:
            if not g["tamam"]:
                btn(self.arac2, "İşlem Durumu", self.durum_guncelle)
                btn(self.arac2, "Servis Sonucu", self.sonuc_gir)
                btn(self.arac2, "Plan Ekle", self.plan)
                btn(self.arac2, "Hatırlatma", self.hatirlatma)
            if acik:
                btn(self.arac2, "Takip / Sorumlu", self.takip)
            btn(self.arac2, "İç Not", self.not_ekle)
            btn(self.arac2, "İletişim Kaydı", self.iletisim)
        btn(self.arac2, "WhatsApp Metni", self.whatsapp)
        if g["tamam"] and srv.izin("kabul"):
            btn(self.arac2, "Tekrar Arıza Kaydı", self.tekrar, "yeni")
        if srv.izin("cikti"):
            mb = tk.Menubutton(self.arac2, text="Yazdır ▾", relief="raised", padx=8, pady=3)
            mn = tk.Menu(mb, tearoff=0)
            for f, ad in (("kabul", "Ürün Kabul Formu"), ("gonderim", "Servise Gönderim Formu"),
                          ("teslim", "Müşteriye Teslim Formu")):
                mn.add_command(label=ad, command=lambda f=f: self.yazdir(f))
            mn.add_command(label="Seçili Ürün Etiketi (QR)", command=lambda: self.yazdir("etiket"))
            mn.add_command(label="Tüm Ürün Etiketleri (QR)", command=lambda: self.yazdir("etiketler"))
            mb["menu"] = mn
            mb.pack(side="right", padx=2)
        btn(self.arac, "Yenile", self.yenile, side="right")
        self._kabul_ciz(self.sekmeler[0])
        self._gecmis_ciz(self.sekmeler[1])
        self._ek_ciz(self.sekmeler[2])
        self._mali_ciz(self.sekmeler[3])

    def _kabul_ciz(self, f):
        k, x = self.k, self.x
        d, z = x["veri"], x["ozet"]
        ust = ttk.Frame(f)
        ust.pack(fill="x")
        if srv.izin("duzelt"):
            ttk.Button(ust, text="Ürün Sahibini Düzelt…", command=self.sahip).pack(side="left")
        if x["onceki"]:
            ttk.Button(ust, text=f"Önceki kayıt: {x['onceki']['takip_no']}",
                       command=lambda: servis_karti_ac(self, x["onceki"]["id"])).pack(side="left", padx=4)
        for s in x["sonrakiler"]:
            ttk.Button(ust, text=f"Sonraki kayıt: {s['takip_no']}",
                       command=lambda s=s: servis_karti_ac(self, s["id"])).pack(side="left", padx=4)
        planlar = [p for p in k["veri"].get("planlar", []) if p["durum"] == "ACIK"]
        if planlar and srv.izin("teslim"):
            ttk.Button(ust, text="Plan İptal Et…", command=lambda: self.plan_iptal(planlar)).pack(side="left", padx=4)
        ad = lambda a, v: f"{a}:  {v or '—'}"  # noqa: E731
        s = [ad("Ürün sahibi", k["sahip_ad"]),
             ad("Cari kartı", (k["cari_unvan"] or "Yok") + (" (ortak cari)" if k["ortak_cari"] else "")),
             ad("Kabuldeki telefon", k["telefon"] or "Bilinmiyor")]
        if k["guncel_telefon"] and k["guncel_telefon"] != k["telefon"]:
            s.append(ad("Cari kartındaki güncel telefon", k["guncel_telefon"]))
        s += [ad("Ürünü getiren", k["getiren"] or "Bilinmiyor"),
              ad("Teslim irtibatı", f"{k['irtibat_ad'] or ''} {k['irtibat_telefon'] or ''}".strip()),
              ad("Kabul zamanı", f"{tr(k['kabul_tarihi'])} {saat_metni(k['kabul_saati'])}"),
              ad("Müşteriden teslim alan firma personeli", k["teslim_alan_ad"] or "BİLİNMİYOR — eksik bilgi"),
              ad("Kaydı giren kullanıcı", f"{k['kullanici']} · {(k['kanal'] or '').upper()} {k['cihaz'] or ''} · "
                                          f"{k['kayit_zamani']:%d.%m.%Y %H:%M}"),
              ad("Not", k["veri"].get("not")), "",
              ad("Ürün", f"{x['urun_adi']}  {x['marka'] or ''} {x['model'] or ''}"),
              ad("Ürün kodu", (x["urun_kodu"] or "") + (" (stok kartına bağlı)" if x["stok_id"] else "")),
              ad("Seri no", x["seri_no"]), ad("Barkod", x["barkod"]),
              ad("Garanti", srv.GARANTI.get(d.get("garanti"))), ad("Müşterinin bildirdiği arıza", d.get("ariza")),
              ad("Kabuldeki ilk gözlem", d.get("gozlem")), ad("Görünür hasar", d.get("hasar")),
              ad("Servis teşhisi", d.get("teshis")), ad("Kontrol sonucu", d.get("kontrol")),
              ad("Servis sonucu", srv.SONUCLAR.get(d.get("sonuc"))),
              ad("Dış servis fiş no", ", ".join(z["fisler"])), "", "AKSESUARLAR"]
        s += [f"  {a['ad']}: alınan {srv.sayi(a['miktar'])}, müşteriye verilen {srv.sayi(a['verilen'])}, "
              f"kalan {srv.sayi(a['kalan'])}" for a in z["aksesuarlar"]] or ["  Yok"]
        s += [f"  EKSİK TESLİM: {i['gerekce']} (Teyit: {i['teyit']})" for i in z["istisnalar"]]
        if planlar:
            s += ["", "PLANLAR (gerçekleşmiş hareket değildir)"]
            s += [f"  {tr(p['tarih'])} — {dict(ISLEMLER)[p['tur']]} {p['aciklama']}" for p in planlar]
        hs = [h for h in k["veri"].get("hatirlatmalar", []) if not h.get("bitti")]
        if hs:
            s += ["", f"Bağlı hatırlatma: {len(hs)} (Aktivite › Hatırlatma Notları)"]
        metin_kutusu(f, "\n".join(s))

    def _olay_detay(self, o):
        d = o["veri"]
        p = [d.get("metin"), d.get("kanal") and f"Kanal: {d['kanal']}",
             d.get("kargo_no") and f"Kargo no: {d['kargo_no']}", d.get("dis_fis_no") and f"Fiş: {d['dis_fis_no']}",
             d.get("referans") and f"Ref: {d['referans']}", d.get("sonuc") and srv.SONUCLAR.get(d["sonuc"]),
             d.get("yeni_urun") and f"Yeni: {d['yeni_urun']} {d.get('yeni_seri') or ''}",
             d.get("yetki_teyit") and f"{d.get('adina')} adına: {d['yetki_teyit']}",
             d.get("teyit") and f"Teyit: {d['teyit']}", d.get("teshis"),
             d.get("eksik_gerekce") and f"Eksik aksesuar: {d['eksik_gerekce']}", d.get("aciklama")]
        if o["tur"] in ("DUZELTME", "SAHIP"):
            p += [f"{a}: {d['eski'].get(a) or '—'} → {v or '—'}" for a, v in d["yeni"].items() if d["eski"].get(a) != v]
        if o["fiziksel"] and d.get("aksesuarlar"):
            x = next(s for s in self.k["satirlar"] if s["id"] == o["satir_id"])
            adlar = {a["id"]: a["ad"] for a in x["veri"].get("aksesuarlar", [])}
            p.append("Aksesuar: " + ", ".join(f"{adlar.get(a)}×{srv.sayi(q)}" for a, q in d["aksesuarlar"].items()))
        return " · ".join(str(a) for a in p if a)

    def _gecmis_ciz(self, f):
        ust = ttk.Frame(f)
        ust.pack(fill="x")
        if srv.izin("duzelt"):
            ttk.Button(ust, text="Hareketi Düzelt…", command=self.duzelt).pack(side="left")
            ttk.Button(ust, text="Hareketi Geçersiz Kıl…", command=lambda: self.duzelt(True)).pack(side="left", padx=4)
        ttk.Button(ust, text="Ayrıntı", command=self.olay_goster).pack(side="left", padx=4)
        self.ot = tablo(f, [("t", "Tarih", 90), ("s", "İşlem Saati", 110), ("o", "İşlem", 200), ("u", "Ürün", 150),
                            ("m", "Miktar", 60), ("a", "Kimden", 160), ("b", "Kime", 170), ("p", "Firma Personeli", 130),
                            ("k", "Karşı Kişi", 130), ("d", "Ayrıntı", 320), ("y", "Kaydeden", 200)])
        self.ot.tag_configure("iptal", foreground="#98A2B3")
        self.ot.tag_configure("bilgi", foreground="#475467")
        self.ot.bind("<Double-1>", lambda _e: self.olay_goster())
        for o in reversed(self.k["olaylar"]):
            d = o["veri"]
            self.ot.insert("", "end", iid=str(o["id"]),
                           tags=("iptal",) if not o["gecerli"] else () if o["fiziksel"] else ("bilgi",), values=(
                tr(o["tarih"]), saat_metni(o["saat"]) if o["tarih"] else "—",
                o["etiket"] + ("" if o["gecerli"] else " (geçersiz)") + (" *" if d.get("ilk_deger") else ""),
                (d.get("goruntu") or {}).get("urun_adi") or next(
                    (s["urun_adi"] for s in self.k["satirlar"] if s["id"] == o["satir_id"]), ""),
                srv.sayi(o["miktar"]) if o["miktar"] is not None else "", d.get("kaynak_ad", ""), d.get("hedef_ad", ""),
                o["personel_ad"] or ("Bilinmiyor" if o["tur"] in srv._PERSONEL_ROL else "—"),
                o["karsi_kisi"] or ("Bilinmiyor" if o["fiziksel"] and o["tur"] != "KONTROL" else ""),
                self._olay_detay(o), f"{o['kullanici']} · {o['kayit_zamani']:%d.%m.%Y %H:%M}"))

    def _olay(self):
        s = self.ot.selection()
        if not s:
            messagebox.showinfo(BASLIK, "Bir hareket seçin.", parent=self)
            return None
        return next(o for o in self.k["olaylar"] if o["id"] == int(s[0]))

    def olay_goster(self):
        o = self._olay()
        if o:
            rol = o["veri"].get("rol") or srv._PERSONEL_ROL.get(o["tur"], "Personel")
            messagebox.showinfo(o["etiket"], f"{self._olay_detay(o)}\n\n{rol}: {o['personel_ad'] or '—'}\n"
                                f"Kaydeden: {o['kullanici']} ({o['kanal']} {o['cihaz'] or ''}) "
                                f"{o['kayit_zamani']:%d.%m.%Y %H:%M}", parent=self)

    def _ek_ciz(self, f):
        ust = ttk.Frame(f)
        ust.pack(fill="x")
        bek = _bekleyen_ekler.get((self.kapsam, self.k["id"])) or []
        if srv.izin("teslim"):
            ttk.Button(ust, text="Dosya Ekle…", command=self.ek_ekle).pack(side="left")
            if bek:
                ttk.Button(ust, text=f"Yüklenemeyen {len(bek)} eki yeniden dene",
                           command=lambda: (ekleri_yukle(self, self.k["id"], bek), self.yenile())).pack(side="left", padx=4)
                ttk.Button(ust, text="Bekleyenlerden vazgeç", command=lambda: (
                    _bekleyen_ekler.pop((self.kapsam, self.k["id"]), None), self.ciz())).pack(side="left")
        ttk.Button(ust, text="Aç", command=self.ek_ac).pack(side="left", padx=4)
        ttk.Label(ust, text="  Taranmış imzalı belge bir kopyadır; elektronik imza yerine geçmez.").pack(side="left")
        self.et = tablo(f, [("t", "Tür", 200), ("u", "Ürün", 220), ("a", "Dosya", 260), ("c", "Açıklama", 220),
                            ("k", "Ekleyen", 150), ("z", "Eklenme", 130)])
        self.et.bind("<Double-1>", lambda _e: self.ek_ac())
        adlar = {s["id"]: f"{s['sira']}. {s['urun_adi']}" for s in self.k["satirlar"]}
        for e in self.k["ekler"]:
            self.et.insert("", "end", iid=str(e["id"]), values=(
                srv.EK_TURLERI[e["tur"]], adlar.get(e["satir_id"], "Genel"), e["dosya_adi"], e["aciklama"] or "",
                e["kullanici"], f"{e['kayit_zamani']:%d.%m.%Y %H:%M}"))

    def _mali_ciz(self, f):
        m = self.k["mali"]
        t = m["aktif"]
        ust = ttk.Frame(f)
        ust.pack(fill="x")
        turler = [b for b, v in srv.BELGELER.items() if yetki_var(*v[5])]
        if srv.izin("teslim"):
            for ad, fn in (("Ücret Bilgisi", self.ucret), ("Yeni Teklif", self.teklif)):
                ttk.Button(ust, text=ad, command=fn).pack(side="left", padx=2)
            if t and t["durum"] in ("HAZIR", "BILDIRILDI"):
                ttk.Button(ust, text="Bildirildi Olarak İşaretle", command=lambda: self.karar(False)).pack(side="left", padx=2)
                ttk.Button(ust, text="Müşteri Kararı", command=lambda: self.karar(True)).pack(side="left", padx=2)
            ttk.Button(ust, text="Servise Doğrudan Ödeme", command=self.dogrudan_odeme).pack(side="left", padx=2)
            if turler:
                ttk.Button(ust, text="Belge Bağla…", command=lambda: self.belge_bagla(turler)).pack(side="left", padx=2)
                ttk.Button(ust, text="Bağı Kaldır", command=self.belge_kaldir).pack(side="left", padx=2)
        ttk.Button(ust, text="Belgeyi Aç", command=self.belge_ac).pack(side="left", padx=2)
        s = [f"Ücret durumu: {srv.UCRET[m['ucret']]}     Tahmini ücret: {para(m['tahmini'], m['tahmini_pb'])}     "
             f"Onaylı tutar: {para(m['onayli'], t['pb']) if t else '—'}     "
             f"Bağlı makbuzlarla tahsil edilen: {para(m['tahsil'])}"]
        if m["fatura_kalan"] is not None:
            s.append(f"Bağlı faturalar: {para(m['faturalanan'])}     Faturalarda kalan açık tutar: {para(m['fatura_kalan'])}")
        for q in reversed(m["teklifler"]):
            kr = q.get("karar")
            s.append(f"Teklif v{q['surum']}{'' if q['gecerli'] else ' (eski)'}: {para(q['tutar'], q['pb'])} — "
                     f"{TEKLIF_D[q['durum']]}" + (f" ({kr['kisi']}, {tr(kr['tarih'])}, kaydeden {kr['personel']})" if kr else "")
                     + (f"  {q['aciklama']}" if q["aciklama"] else ""))
        s += [f"Müşteri servise doğrudan ödedi (bilgi, kasaya girmedi): {para(o['tutar'], o['pb'])} {tr(o['tarih'])} {o['aciklama']}"
              for o in m["dogrudan_odemeler"]]
        if m["gizli_belge"]:
            s.append(f"{m['gizli_belge']} bağlı belgeyi görme yetkiniz yok.")
        s.append("Teklif ve onay mali kayıt oluşturmaz. Fatura ve makbuzu ilgili ekranda düzenleyip buraya bağlayın.")
        ttk.Label(f, text="\n".join(s), justify="left", font=("Segoe UI", 10)).pack(anchor="w", pady=6)
        self.bt = tablo(f, [("t", "Tür", 180), ("n", "Belge No", 150), ("d", "Tarih", 100), ("a", "Amaç", 200),
                            ("p", "Tutar", 130), ("k", "Kalan", 130), ("s", "Durum", 120)])
        self.bt.bind("<Double-1>", lambda _e: self.belge_ac())
        for i, b in enumerate(m["belgeler"]):
            self.bt.insert("", "end", iid=str(i), values=(b["etiket"], b["no"], tr(b["tarih"]), srv.BELGE_AMAC[b["amac"]],
                                                          para(b["tutar"]), para(b.get("kalan")), b["durum"] or ""))

    # ---- işlemler
    def _gonder(self, fn, v, gon, w):
        if _kapsam() != self.kapsam:
            raise ValueError("Oturum veya firma değişti.")
        try:
            r = gon.gonder(w, fn, {"id": self.k["id"], "surum": self._surum, **v})
        except srv.ServisHatasi as e:
            if e.kod == "surum_cakismasi":
                self.yenile()
            raise
        return r

    def _form(self, baslik, tanim, fn, sabit=None, deger=None, donustur=None, **kw):
        self._surum = self.k["surum"]
        sec = self._sec

        def gonder(v, gon, w):
            v = zaman_tamamla(v, sec) if fn in (srv.hareket, srv.guncelle) else v
            v = {**(sabit or {}), **v}
            if donustur:
                v = donustur(v, w)
            return self._gonder(fn, v, gon, w)
        r = form(self, baslik, tanim, gonder, {"tarih": sec["bugun"], "saat": sec["saat"],
                                               "personel_id": sec["benim_personel_id"], **(deger or {})}, **kw)
        if r:
            self.yenile()
        return r

    def _g(self, tur, baslik, tanim, sabit=None, **kw):
        self._sec = srv.secenekler() if not hasattr(self, "_hazir_sec") else self._hazir_sec
        self.__dict__.pop("_hazir_sec", None)
        return self._form(baslik, tanim, srv.guncelle, {"tur": tur, **(sabit or {})}, **kw)

    def _s(self):
        self._hazir_sec = srv.secenekler()
        return self._hazir_sec

    def islem(self, tur):
        k, sec = self.k, srv.secenekler()
        self._sec = sec
        adaylar = [(s, a) for s in k["satirlar"] for a in s["ozet"]["konumlar"]
                   if a["tur"] in srv._IZINLI[tur] and (tur != "DEGISIM" or (a["varlik"] == "A" and s["id"] == self.sid))]
        if not adaylar:
            messagebox.showinfo(BASLIK, "Seçili ürün bu işlem için uygun değil.", parent=self)
            return
        per = per_sec(sec)
        sonuc = [("", "—")] + [(a, b) for a, b in srv.SONUCLAR.items() if a != "DEGISTI"]
        T = zaman_alan(sec)
        if tur in srv._PERSONEL_ROL:
            T.append(("personel_id", srv._PERSONEL_ROL[tur] + " *", "sec", per))
        D, ac = {}, ""
        secilen = {}
        if tur in ("GONDER", "YONLENDIR"):
            T += [("servis_ad", "Servis / tedarikçi *", "m"), ("servis_tel", "Servis telefonu", "m"),
                  ("kargo", "Kargo ile gönderiliyor (yolda)", "onay"), ("kargo_firma", "Kargo firması", "m"),
                  ("kargo_no", "Kargo takip no", "m"), ("hedef_donus", "Hedef dönüş tarihi", "tarih")]
            D["servis_ad"] = self.x["veri"].get("onerilen_servis") if tur == "GONDER" else ""
        karsi = {"GONDER": "Karşıda teslim alan / kurye", "SERVIS_ALDI": "Serviste teslim alan",
                 "YONLENDIR": "Karşıda teslim alan", "DONUS": "Serviste teslim eden", "TESLIM": "Teslim alan kişi *",
                 "DOGRUDAN": "Teslim alan kişi *", "DEGISIM": "Karşı kişi / teslim alan"}.get(tur)
        if karsi:
            T.append(("karsi_kisi", karsi, "m"))
        if tur in ("GONDER", "SERVIS_ALDI", "YONLENDIR", "DONUS"):
            T.append(("dis_fis_no", "Dış servis fiş no", "m"))
        if tur in ("DONUS", "DOGRUDAN", "KONTROL", "TESLIM"):
            T.append(("sonuc", "Servis sonucu", "sec", sonuc))
            D["sonuc"] = ""
        if tur in ("DONUS", "DOGRUDAN"):
            T.append(("teshis", "Servis teşhisi / raporu", "m"))
        if tur == "KONTROL":
            T.append(("hazir", "Teslime hazır", "onay"))
            D["hazir"] = True
        if tur == "DEGISIM":
            T += [("yeni_urun", "Yeni ürün *", "m"), ("yeni_seri", "Yeni seri no", "m"),
                  ("saglayan", "Yeni ürünü sağlayan *", "sec", list(srv.SAGLAYAN.items())),
                  ("yeni_konum", "Yeni ürün nerede? *", "sec", [("MAGAZA", "Mağazaya geldi"), ("SERVIS", "Serviste"),
                                                               ("MUSTERI", "Müşteriye teslim edildi")]),
                  ("kalan_yer", "Eski ürünün kaldığı yer", "m"),
                  ("personel_id", "Firma personeli (mağaza işleminde)", "sec", per)]
            D.update(yeni_urun=self.x["urun_adi"], saglayan="SERVIS", yeni_konum="MAGAZA")
            ac = "Kendi stoğumuzdan veriliyorsa önce ilgili evrakı düzenleyin, sonra aşağıdan bağlayın."
        if tur in ("TESLIM", "DOGRUDAN", "DEGISIM"):
            T += [("yetki_teyit", "Teslim yetkisi (farklı kişiyse)", "m"),
                  ("teyit", "Teslim teyidi" + (" *" if tur == "DOGRUDAN" else ""), "m"),
                  ("eksik_gerekce", "Eksik aksesuar gerekçesi", "m"), ("eksik_teyit", "Eksik teslim teyidi", "m")]
            ac = (ac + "\n" if ac else "") + f"Ürün sahibi: {k['sahip_ad']}" + (
                f"   ·   Teslim irtibatı: {k['irtibat_ad']}" if k["irtibat_ad"] else "") + (
                f"   ·   Getiren: {k['getiren']}" if k["getiren"] else "")
        if tur not in ("KONTROL", "ISTISNA"):
            T.append(("referans", "Belge referansı" + (" *" if tur == "DEGISIM" else ""), "m"))
        T.append(("aciklama", {"KONTROL": "Kontrol sonucu *", "ISTISNA": "Açıklama *"}.get(tur, "Açıklama"), "m"))
        planlar = [p for p in k["veri"].get("planlar", []) if p["durum"] == "ACIK" and p["tur"] == tur]
        if planlar:
            T.append(("plan_id", "Gerçekleşen plan", "sec", [("", "—")] + [(p["id"], f"{tr(p['tarih'])} {p['aciklama'][:30]}") for p in planlar]))
            D["plan_id"] = ""
        satirlar = []

        def kur(w):
            u = ttk.LabelFrame(w.ust, text="Ürünler", padding=6)
            u.pack(fill="x", pady=(0, 6))
            ilk = next((i for i, (s, _) in enumerate(adaylar) if s["id"] == self.sid), 0)
            for i, (s, a) in enumerate(adaylar):
                r = ttk.Frame(u)
                r.pack(fill="x")
                sv, qv = tk.BooleanVar(w, value=i == ilk), tk.StringVar(w, value=srv.sayi(a["miktar"]))
                ttk.Checkbutton(r, variable=sv, text=f"{s['sira']}. {a['urun']} {a['seri_no']} — {a['ad']} "
                                f"(en çok {srv.sayi(a['miktar'])})").pack(side="left")
                ttk.Entry(r, textvariable=qv, width=7).pack(side="right")
                aks = {}
                for ak in s["ozet"]["aksesuarlar"]:
                    var = ak["dagilim"].get(a["konum"])
                    if var:
                        r2 = ttk.Frame(u)
                        r2.pack(fill="x", padx=24)
                        aks[ak["id"]] = tk.StringVar(w, value=srv.sayi(var))
                        ttk.Label(r2, text=f"Aksesuar: {ak['ad']} (en çok {srv.sayi(var)})").pack(side="left")
                        ttk.Entry(r2, textvariable=aks[ak["id"]], width=7).pack(side="right")
                satirlar.append((s, a, sv, qv, aks))
            if tur in ("GONDER", "YONLENDIR") and srv.izin("cari"):
                def csec():
                    c = cari_sec(w)
                    if c:
                        secilen.update(cari=c["id"], ad=c["unvan"])
                        w.al.yaz("servis_ad", c["unvan"])
                        w.al.yaz("servis_tel", c["telefon"])
                ttk.Button(w.ust, text="Servisi cari kartından seç…", command=csec).pack(anchor="w", pady=(0, 6))
            if tur == "DEGISIM":
                bl = ttk.Label(w.ust, text="Bağlı belge yok")
                mn = tk.Menubutton(w.ust, text="Değişim belgesi bağla ▾", relief="raised")
                menu = tk.Menu(mn, tearoff=0)
                mn["menu"] = menu

                def bsec(b):
                    r = belge_sec(w, b, k["cari_id"] if srv.BELGELER[b][6] else None)
                    if r:
                        secilen.update(belge_tur=b, belge_id=r["id"])
                        bl.configure(text=f"{r['etiket']} {r['no']}")
                for b, v in srv.BELGELER.items():
                    if b != "makbuz" and yetki_var(*v[5]):
                        menu.add_command(label=v[0], command=lambda b=b: bsec(b))
                mn.pack(side="left", pady=(0, 6))
                bl.pack(side="left", padx=6)

        def donustur(v, _w):
            v["kalemler"] = [{"satir_id": s["id"], "varlik": a["varlik"], "kaynak": a["konum"],
                              "miktar": sayi_oku(qv.get()),
                              "aksesuarlar": {i: sayi_oku(q.get()) or "0" for i, q in aks.items()}}
                             for s, a, sv, qv, aks in satirlar if sv.get()]
            if secilen.get("cari") and v.get("servis_ad") == secilen["ad"]:
                v["servis_cari_id"] = secilen["cari"]
            if tur in ("TESLIM", "DOGRUDAN", "DEGISIM"):
                v["sahip_surum"] = k["sahip_surum"]
            if tur == "DEGISIM":
                if secilen.get("belge_id"):
                    v.update(belge_tur=secilen["belge_tur"], belge_id=secilen["belge_id"])
                dis = v["yeni_konum"] == "SERVIS" or (v["yeni_konum"] == "MUSTERI" and v["saglayan"] == "SERVIS"
                                                      and v["kalemler"] and v["kalemler"][0]["kaynak"].startswith("S"))
                if dis:
                    v["personel_id"] = None
            return v

        r = self._form(dict(ISLEMLER)[tur], T, srv.hareket, {"tur": tur}, D, donustur, aciklama=ac, ek_kur=kur)
        f = {"GONDER": "gonderim", "YONLENDIR": "gonderim", "TESLIM": "teslim", "DOGRUDAN": "teslim"}.get(tur)
        if r and f and srv.izin("cikti") and messagebox.askyesno(BASLIK, "Kaydedildi. Form açılsın mı?", parent=self):
            self.yazdir(f, r["grup"])

    def durum_guncelle(self):
        self._g("DURUM", "İşlem Durumu", [("islem_durumu", "Durum", "sec", list(srv.ISLEM_DURUMLARI.items())),
                                          ("aciklama", "Açıklama", "m")], {"satir_id": self.sid},
                deger={"islem_durumu": self.x["veri"].get("islem_durumu", "")},
                aciklama="Bu güncelleme ürünün fiziksel konumunu değiştirmez.")

    def sonuc_gir(self):
        d = self.x["veri"]
        s = [("", "—")] + [(a, b) for a, b in srv.SONUCLAR.items() if a != "DEGISTI" or d.get("sonuc") == a]
        self._g("SONUC", "Servis Sonucu", [("sonuc", "Sonuç", "sec", s), ("teshis", "Servis teşhisi", "m"),
                                           ("garanti", "Garanti", "sec", list(srv.GARANTI.items())),
                                           ("aciklama", "Açıklama", "m")], {"satir_id": self.sid},
                deger={"sonuc": d.get("sonuc", ""), "teshis": d.get("teshis"), "garanti": d.get("garanti")},
                aciklama="Sonuç girmek ürünü teslim edilmiş saymaz. Kayıt, ürün teslim edilene kadar açık kalır.")

    def plan(self):
        self._g("PLAN", "Plan Ekle", [("plan_tur", "Planlanan işlem", "sec", ISLEMLER[:7]),
                                      ("plan_tarih", "Plan tarihi *", "tarih"), ("aciklama", "Açıklama", "m")],
                {"satir_id": self.sid}, deger={"plan_tur": "GONDER"}, aciklama="Plan ürünün konumunu değiştirmez.")

    def plan_iptal(self, planlar):
        self._g("PLAN_KAPAT", "Plan İptal", [("plan_id", "Plan", "sec", [
            (p["id"], f"{tr(p['tarih'])} {dict(ISLEMLER)[p['tur']]} {p['aciklama'][:20]}") for p in planlar])],
            deger={"plan_id": planlar[0]["id"]})

    def takip(self):
        sec, k = self._s(), self.k
        per = per_sec(sec, "Atanmadı")
        if k["sorumlu_id"] and k["sorumlu_id"] not in dict(per):
            per.append((k["sorumlu_id"], f"{k['sorumlu_ad']} (pasif)"))
        self._g("TAKIP", "Takip ve Sorumlu", [("sorumlu_id", "Sorumlu personel", "sec", per),
                                              ("takip_tarihi", "Takip hedefi", "tarih"),
                                              ("takip_saati", "Saat (isteğe bağlı)", "saat")], deger=k,
                aciklama="Takip hedefi işletme içi bir hedeftir; yasal garanti veya servis süresi değildir.")

    def hatirlatma(self):
        from database.hatirlatma_notu_service import HatirlatmaNotuService
        k = self.k
        kul = HatirlatmaNotuService.firma_kullanicilari()
        es = {p: u for u, p in srv.eslesmeler().items()}
        self._g("HATIRLATMA", "Hatırlatma", [
            ("alici_id", "Alıcı kullanıcı *", "sec", [(u["id"], u["etiket"]) for u in kul]),
            ("plan_tarih", "Tarih *", "tarih"), ("plan_saat", "Saat", "saat"),
            ("bitiren", "Ne zaman bitsin?", "sec", [("", "Kayıt tamamen kapanınca"), ("TEKLIF_KARAR", "Müşteri teklife karar verince")]
             + [(a, f"{b} yapılınca") for a, b in ISLEMLER[:5]]), ("aciklama", "Not", "m")],
            {"satir_id": self.sid}, deger={"alici_id": es.get(k["sorumlu_id"]), "plan_tarih": k["takip_tarihi"],
                                           "plan_saat": k["takip_saati"], "bitiren": "", "aciklama": self.x["urun_adi"]})

    def not_ekle(self):
        self._g("NOT", "İç Not", [("aciklama", "Not *", "m")], {"satir_id": self.sid})

    def iletisim(self, kanal="Telefon", kisi=""):
        sec = self._s()
        self._g("ILETISIM", "İletişim Kaydı", [("kanal", "Kanal *", "oner", KANALLAR), ("kisi", "Görüşülen kişi *", "m"),
                                               *zaman_alan(sec), ("personel_id", "Görüşen personel *", "sec", per_sec(sec)),
                                               ("sonuc_metin", "Sonuç *", "m")], deger={"kanal": kanal, "kisi": kisi})

    def whatsapp(self):
        k = self.k
        w = pencere(self, "WhatsApp Mesaj Metni", "560x400", modal=True)
        f = ttk.Frame(w, padding=10)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=f"Alıcı: {k['sahip_ad']}").pack(anchor="w")
        cb = ttk.Combobox(f, values=list(srv.MESAJLAR.values()), state="readonly")
        cb.pack(fill="x", pady=4)
        tel = ttk.Entry(f)
        tel.pack(fill="x")
        tel.insert(0, k["telefon"] or k["guncel_telefon"] or "")
        t = tk.Text(f, height=8, wrap="word", font=("Segoe UI", 10))
        t.pack(fill="both", expand=True, pady=6)
        ttk.Label(f, text="WhatsApp'ı açmak mesajın gönderildiği veya onay alındığı anlamına gelmez.",
                  wraplength=520).pack(anchor="w")

        def hazirla(_e=None):
            t.delete("1.0", "end")
            try:
                t.insert("1.0", srv.mesaj_hazirla(k["id"], list(srv.MESAJLAR)[cb.current()])["metin"])
            except ValueError as e:
                messagebox.showinfo(BASLIK, str(e), parent=w)

        def ac():
            m = t.get("1.0", "end").strip()
            if not m:
                return
            try:
                webbrowser.open(srv.whatsapp_adresi(tel.get(), m))
            except ValueError as e:
                messagebox.showwarning(BASLIK, str(e), parent=w)
                return
            if srv.izin("teslim") and messagebox.askyesno(BASLIK, "Mesajı gönderdiyseniz iletişim kaydı eklemek ister misiniz?",
                                                          parent=w, default="no"):
                w.destroy()
                self.iletisim("WhatsApp", k["sahip_ad"])
        cb.bind("<<ComboboxSelected>>", hazirla)
        ttk.Button(f, text="WhatsApp'ta Aç", command=ac).pack(side="right", pady=6)
        cb.current(0)
        hazirla()

    def tekrar(self):
        k, x = self.k, self.x
        yeni = [a for v, a in x["ozet"]["varliklar"].items() if v != "A"]
        s = {a: x[a] for a in ("stok_id", "urun_kodu", "urun_adi", "marka", "model", "seri_no", "barkod", "birim")}
        if yeni:
            s.update(stok_id=None, urun_kodu="", barkod="", urun_adi=yeni[0]["urun_adi"], seri_no=yeni[0]["seri_no"])
        s.update(miktar="1", onceki_satir_id=x["id"])
        KabulPenceresi(self.master, on={**{a: k[a] for a in ("cari_id", "ortak_cari", "sahip_ad", "telefon",
                                                             "irtibat_ad", "irtibat_telefon")}, "satirlar": [s]})

    def sahip(self):
        self._sec = srv.secenekler()
        k = self.k
        self._form("Ürün Sahibini Düzelt", [
            ("sahip_ad", "Ürün sahibi *", "m"), ("telefon", "Telefon", "m"), ("irtibat_ad", "Teslim irtibatı", "m"),
            ("irtibat_telefon", "İrtibat telefonu", "m"), ("gerekce", "Gerekçe *", "m")], srv.sahip_duzelt,
            {"cari_id": k["cari_id"], "ortak_cari": bool(k["ortak_cari"])}, deger=k,
            aciklama="Geçmiş hareket ve formlar kayıt anındaki bilgileri korur.")

    def duzelt(self, iptal=False):
        o = self._olay()
        if not o:
            return
        if not o["fiziksel"] or not o["gecerli"]:
            messagebox.showinfo(BASLIK, "Geçerli bir teslim hareketi seçin.", parent=self)
            return
        self._sec = sec = srv.secenekler()
        sabit = {"olay_id": o["id"]}
        if iptal:
            self._form("Hareketi Geçersiz Kıl", [("gerekce", "Gerekçe *", "m")], srv.duzelt, {**sabit, "iptal": True},
                       aciklama="Hareket geçmişte kalır. Sonraki hareketler buna bağlıysa işlem reddedilir.")
            return
        T = [("tarih", "Tarih", "tarih"), ("saat", "Saat", "saat")]
        if o["tur"] in srv._PERSONEL_ROL or o["veri"].get("rol"):
            per = per_sec(sec, o["personel_ad"] or "Bilinmiyor")
            T.append(("personel_id", "Firma personeli", "sec", per))
        T.append(("karsi_kisi", "Karşı kişi", "m"))
        if o["tur"] not in ("KABUL", "DEGISIM"):
            T.append(("miktar", "Miktar", "sayi"))
        T += [("referans", "Referans", "m"), ("dis_fis_no", "Dış servis fiş no", "m"), ("gerekce", "Gerekçe *", "m")]

        def don(v, _w):
            if (v.get("saat") or "") == (o["saat"] or "")[:5]:
                v.pop("saat", None)
            return v
        self._form("Hareketi Düzelt", T, srv.duzelt, sabit, {**o["veri"], **o, "personel_id": None}, don)

    def ek_ekle(self):
        yollar = dosya_sec(self, True)
        if not yollar:
            return
        ss = [(None, "Genel (tüm kayıt)")] + [(s["id"], f"{s['sira']}. {s['urun_adi']}") for s in self.k["satirlar"]]
        r = form(self, "Dosya Ekle", [("tur", "Tür", "sec", list(srv.EK_TURLERI.items())), ("satir_id", "Ürün", "sec", ss),
                                      ("aciklama", "Açıklama", "m")], lambda v, _g, _w: v,
                 {"tur": "FOTO", "satir_id": self.sid})
        if r:
            bek = _bekleyen_ekler.get((self.kapsam, self.k["id"])) or []
            ekleri_yukle(self, self.k["id"], bek + [yeni_ek(y, r["tur"], r["satir_id"], r["aciklama"]) for y in yollar])
            self.yenile()

    def ek_ac(self):
        s = self.et.selection()
        if not s:
            return
        try:
            e = srv.ek_getir(self.k["id"], int(s[0]))
        except ValueError as h:
            messagebox.showwarning(BASLIK, str(h), parent=self)
            return
        if e["mime"] == "application/pdf":
            p = Path(tempfile.gettempdir()) / f"cin_servis_{_anahtar()}.pdf"
            p.write_bytes(e["icerik"])
            os.startfile(p)
            return
        from PIL import Image, ImageTk
        im = Image.open(io.BytesIO(e["icerik"]))
        im.thumbnail((1100, 800))
        w = pencere(self, e["dosya_adi"])
        w.img = ImageTk.PhotoImage(im, master=w)
        tk.Label(w, image=w.img).pack()

    def ucret(self):
        m = self.k["mali"]
        self._g("UCRET", "Ücret Bilgisi", [("ucret", "Durum", "sec", list(srv.UCRET.items())),
                                           ("tahmini", "Tahmini ücret", "para"), ("para_birimi", "Para birimi", "oner", ["TRY", "USD", "EUR"])],
                deger={"ucret": m["ucret"], "tahmini": m["tahmini"], "para_birimi": m["tahmini_pb"]})

    def teklif(self):
        self._g("TEKLIF", "Yeni Fiyat Teklifi", [("tutar", "Tutar *", "para"), ("para_birimi", "Para birimi", "oner", ["TRY", "USD", "EUR"]),
                                                 ("aciklama", "Kapsam", "m")], deger={"para_birimi": "TRY"},
                aciklama="Yeni teklif önceki sürümün ve onayının yerine geçer; yeniden müşteri onayı gerekir.")

    def karar(self, karar):
        sec, t = self._s(), self.k["mali"]["aktif"]
        T = [("kisi", "Müşteri / irtibat *", "m"), ("kanal", "Kanal", "oner", KANALLAR), *zaman_alan(sec)]
        if karar:
            T = [("karar", "Karar *", "sec", [("ONAY", "Onayladı"), ("RET", "Reddetti")])] + T + [
                ("personel_id", "Kaydeden personel *", "sec", per_sec(sec)), ("aciklama", "Açıklama", "m")]
        self._g("TEKLIF_KARAR" if karar else "TEKLIF_BILDIR", "Teklif", T, {"teklif_surum": t["surum"]},
                deger={"kanal": "Telefon"}, aciklama=f"Teklif v{t['surum']}: {para(t['tutar'], t['pb'])}")

    def dogrudan_odeme(self):
        self._g("DOGRUDAN_ODEME", "Servise Doğrudan Ödeme", [("tutar", "Tutar *", "para"),
                ("para_birimi", "Para birimi", "oner", ["TRY", "USD", "EUR"]), ("tarih", "Tarih *", "tarih"),
                ("aciklama", "Açıklama", "m")], deger={"para_birimi": "TRY"},
                aciklama="Yalnız bilgi amaçlıdır; kasa veya cari hareketi oluşturmaz.")

    def belge_bagla(self, turler):
        def don(v, w):
            b = v["belge_tur"]
            r = belge_sec(w, b, self.k["cari_id"] if srv.BELGELER[b][6] is not False else None)
            if not r:
                raise ValueError("Belge seçilmedi.")
            return {**v, "belge_id": r["id"]}
        self._g("MALI_BAG", "Belge Bağla", [("belge_tur", "Belge türü", "sec", [(b, srv.BELGELER[b][0]) for b in turler]),
                                            ("amac", "Amaç", "sec", list(srv.BELGE_AMAC.items()))],
                deger={"belge_tur": turler[0], "amac": "UCRET"}, donustur=don, dugme="Belge Seç…")

    def _belge(self):
        s = self.bt.selection()
        return self.k["mali"]["belgeler"][int(s[0])] if s else None

    def belge_kaldir(self):
        b = self._belge()
        if b:
            self._g("MALI_KALDIR", "Bağı Kaldır", [("aciklama", "Gerekçe *", "m")],
                    {"belge_tur": b["tur"], "belge_id": b["id"]}, aciklama=f"{b['no']} belgesi silinmez, yalnız bağ kaldırılır.")

    def belge_ac(self):
        b = self._belge()
        if not b:
            return
        try:
            if b["tur"] == "makbuz":
                from kasa_makbuz_ui import KasaMakbuzDialog
                KasaMakbuzDialog(self, b.get("makbuz_turu") or "TAHSILAT", makbuz_id=b["id"], on_kayit=self.yenile)
                return
            if b["tur"] == "hizmet_fatura":
                from kar_zarar_tablo_ui import kaynak_evrak_ac
                kaynak_evrak_ac(self, {"modul": "hizmet_fatura", "id": b["id"], "belge_no": b["no"]})
            else:
                from stok_kart_islem_ui import engel_ac
                engel_ac(self, {"ac": b["tur"], "kimlik": b["id"], "no": b["no"]})
            self.yenile()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(BASLIK, str(e), parent=self)

    def yazdir(self, f, grup=None):
        import servis_takip_cikti as ck
        try:
            if f.startswith("etiket"):
                ck.onizle(self, ck.etiket_uret(self.k["id"], self.sid if f == "etiket" else None),
                          f"{self.k['takip_no']} etiket")
                return
            gr = ck.form_gruplari(self.k, f)
            if grup is None and len(gr) > 1:
                r = secici(self, "Hareket Seç", lambda _q: [
                    {"g": g, "t": zm(o[0]["tarih"], o[0]["saat"]), "h": o[0]["veri"].get("hedef_ad"),
                     "m": ", ".join(f"{x['veri']['goruntu']['urun_adi']} ×{srv.sayi(x['miktar'])}" for x in o)}
                    for g, o in reversed(list(gr.items()))], [("t", "Tarih", 130), ("h", "Hedef", 200), ("m", "Ürünler", 340)])
                if not r:
                    return
                grup = r["g"]
            ck.onizle(self, ck.pdf_uret(self.k["id"], f, grup), f"{self.k['takip_no']} {f}")
        except Exception as e:  # noqa: BLE001
            messagebox.showwarning(BASLIK, str(e), parent=self)
