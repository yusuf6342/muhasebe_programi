"""Alış siparişi → alış irsaliyesi / alış faturası aktarım ekranları."""

from __future__ import annotations

import tkinter as tk
import uuid
from decimal import Decimal
from tkinter import messagebox, ttk

from database import alis_siparis_aktarim_service as akt
from kismi_belge_secim_ui import _parse_miktar

ISLEM = {"irsaliye": "İrsaliyeye Aktar", "fatura": "Faturaya Aktar"}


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


def _cari_acici(parent):
    app = parent._root()
    try:
        from app import CariDialog
    except Exception:  # noqa: BLE001
        return None
    return lambda c: CariDialog(app, c, cari_turu="Tedarikçi")


def _tablo(parent, kolonlar, yukseklik=10):
    cerceve = ttk.Frame(parent)
    tablo = ttk.Treeview(cerceve, columns=[k for k, *_ in kolonlar], show="headings", height=yukseklik,
                         selectmode="browse")
    for k, baslik, gen, hiza in kolonlar:
        tablo.heading(k, text=baslik)
        tablo.column(k, width=gen, minwidth=40, anchor=hiza, stretch=k in ("ad", "no", "miktar"))
    dikey = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
    yatay = ttk.Scrollbar(cerceve, orient="horizontal", command=tablo.xview)
    tablo.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
    tablo.grid(row=0, column=0, sticky="nsew")
    dikey.grid(row=0, column=1, sticky="ns")
    yatay.grid(row=1, column=0, sticky="ew")
    cerceve.rowconfigure(0, weight=1)
    cerceve.columnconfigure(0, weight=1)
    return cerceve, tablo


class AlisAktarimSecimDialog(tk.Toplevel):
    """Satır seçimi ve miktar. Salt okunur; vazgeçilirse hiçbir kayıt oluşmaz."""

    def __init__(self, parent, *, baslik: str, aciklama: str, adaylar: list[dict], hedef: str):
        super().__init__(parent)
        self.result: list[dict] | None = None
        self._adaylar = {a["anahtar"]: dict(a, secili=True) for a in adaylar}
        self.title(baslik)
        self.transient(parent)
        self.grab_set()
        gen = min(1120, max(760, self.winfo_screenwidth() - 80))
        yuk = min(520, max(360, self.winfo_screenheight() - 120))
        self.geometry(f"{gen}x{yuk}")
        self.minsize(700, 340)

        ust = ttk.Frame(self, padding=(10, 10, 10, 6))
        ust.pack(fill="x")
        ttk.Label(ust, text=baslik, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        bilgi = ttk.Label(ust, text=aciklama, wraplength=gen - 40, justify="left")
        bilgi.pack(anchor="w", fill="x", pady=(4, 0))
        ust.bind("<Configure>", lambda e: bilgi.configure(wraplength=max(300, e.width - 24)))

        alt = ttk.Frame(self, padding=10)
        alt.pack(side="bottom", fill="x")
        ttk.Button(alt, text="Tüm kalanı seç", command=self.tumunu_sec).pack(side="left")
        ttk.Button(alt, text="Seçimi kaldır", command=self.secimi_kaldir).pack(side="left", padx=6)
        self.ozet = ttk.Label(alt, text="")
        self.ozet.pack(side="left", padx=10)
        ttk.Button(alt, text="Vazgeç", command=self.vazgec).pack(side="right")
        ttk.Button(alt, text="Devam", command=self.onayla).pack(side="right", padx=6)

        duzen = ttk.Frame(self, padding=(10, 6, 10, 0))
        duzen.pack(side="bottom", fill="x")
        self.secili_lbl = ttk.Label(duzen, text="Satır seçin", width=40)
        self.secili_lbl.pack(side="left")
        ttk.Label(duzen, text="Aktarılacak miktar").pack(side="left", padx=(8, 4))
        self.miktar_giris = ttk.Entry(duzen, width=12, justify="right")
        self.miktar_giris.pack(side="left")
        self.miktar_giris.bind("<Return>", lambda _e: self.miktari_uygula())
        self.miktar_giris.bind("<FocusOut>", lambda _e: self.miktari_uygula(sessiz=True))
        ttk.Button(duzen, text="Uygula", command=self.miktari_uygula).pack(side="left", padx=4)
        ttk.Label(duzen, text="☐ kutusu veya Boşluk: satırı seç / bırak", foreground="#627D98").pack(side="left", padx=8)

        kolonlar = [
            ("sec", "Seç", 44, "center"),
            ("yol", "Aktarım yolu", 150, "w"),
            ("kod", "Ürün Kodu", 100, "w"),
            ("ad", "Ürün Adı", 220, "w"),
            ("birim", "Birim", 60, "center"),
            ("kaynak", "Kaynak Miktar", 95, "e"),
            ("onceki", "İşlenen", 75, "e"),
            ("ayrilan", "Onaysızda Ayrılan", 115, "e"),
            ("kalan", "Aktarılabilir", 90, "e"),
            ("bu", "Bu Belge", 85, "e"),
        ]
        if hedef == "irsaliye":
            kolonlar = [k for k in kolonlar if k[0] != "yol"]
        self._kolonlar = [k[0] for k in kolonlar]
        cerceve, self.tablo = _tablo(self, kolonlar)
        cerceve.pack(fill="both", expand=True, padx=10)
        self.tablo.bind("<Button-1>", self._tikla, add="+")
        self.tablo.bind("<space>", lambda _e: self.degistir(self.tablo.focus()))
        self.tablo.bind("<<TreeviewSelect>>", self._secim_degisti)
        self.tablo.bind("<Double-1>", lambda _e: (self.miktar_giris.focus_set(), self.miktar_giris.select_range(0, "end")))
        self._aktif: str | None = None
        self._yenile()
        ilk = next(iter(self._adaylar), None)
        if ilk:
            self.tablo.selection_set(ilk)
            self.tablo.focus(ilk)
            self._secim_degisti()
        self.protocol("WM_DELETE_WINDOW", self.vazgec)
        self.bind("<Escape>", lambda _e: self.vazgec())

    def _degerler(self, a: dict):
        m = akt.miktar_metni
        d = {
            "sec": "☑" if a["secili"] else "☐", "yol": a["yol_metni"], "kod": a["urun_kodu"], "ad": a["urun_adi"],
            "birim": a["birim"], "kaynak": m(a["kaynak_miktar"]), "onceki": m(a["onceki_miktar"]),
            "ayrilan": m(a["ayrilan_miktar"]), "kalan": m(a["kalan_miktar"]),
            "bu": m(a["bu_belge_miktar"]) if a["secili"] else "—",
        }
        return tuple(d[k] for k in self._kolonlar)

    def _yenile(self):
        for k, a in self._adaylar.items():
            if self.tablo.exists(k):
                self.tablo.item(k, values=self._degerler(a))
            else:
                self.tablo.insert("", "end", iid=k, values=self._degerler(a))
        secili = [a for a in self._adaylar.values() if a["secili"]]
        yollar = {a["yol"] for a in secili}
        ek = " · irsaliyeli ve doğrudan satırlar ayrı satır olarak aktarılır" if len(yollar) > 1 else ""
        self.ozet.configure(text=f"{len(secili)} / {len(self._adaylar)} satır seçili{ek}")

    def _tikla(self, e):
        if self.tablo.identify_region(e.x, e.y) == "cell" and self.tablo.identify_column(e.x) == "#1":
            self.degistir(self.tablo.identify_row(e.y))

    def degistir(self, k):
        if k in self._adaylar:
            a = self._adaylar[k]
            a["secili"] = not a["secili"]
            if a["secili"] and a["bu_belge_miktar"] <= 0:
                a["bu_belge_miktar"] = a["kalan_miktar"]
            self._yenile()
        return "break"

    def _secim_degisti(self, _e=None):
        secim = self.tablo.selection()
        if not secim:
            return
        if self._aktif and self._aktif != secim[0]:
            self.miktari_uygula(sessiz=True)
        self._aktif = secim[0]
        a = self._adaylar[self._aktif]
        self.secili_lbl.configure(text=f"{a['urun_kodu']} · {a['urun_adi']}"[:48])
        self.miktar_giris.delete(0, "end")
        self.miktar_giris.insert(0, akt.miktar_metni(a["bu_belge_miktar"]))

    def miktar_ata(self, k, metin):
        a = self._adaylar[k]
        m = _parse_miktar(str(metin))
        if not m.is_finite() or m <= 0:
            raise ValueError("Miktar sıfırdan büyük olmalıdır. Satırı almamak için seçimini kaldırın.")
        if m > a["kalan_miktar"]:
            raise ValueError(f"Miktar aktarılabilir miktarı ({akt.miktar_metni(a['kalan_miktar'])}) aşamaz.")
        if m != m.quantize(akt.HASSASIYET):
            raise ValueError("Miktar en fazla 4 ondalık olabilir.")
        a["bu_belge_miktar"] = m
        self._yenile()

    def miktari_uygula(self, sessiz: bool = False) -> bool:
        if not self._aktif:
            return True
        try:
            self.miktar_ata(self._aktif, self.miktar_giris.get())
            return True
        except ValueError as hata:
            if not sessiz:
                messagebox.showerror("Miktar", str(hata), parent=self)
            return False

    def tumunu_sec(self):
        for a in self._adaylar.values():
            a["secili"], a["bu_belge_miktar"] = True, a["kalan_miktar"]
        self._yenile()
        self._aktif = None
        self._secim_degisti()

    def secimi_kaldir(self):
        for a in self._adaylar.values():
            a["secili"] = False
        self._yenile()

    def vazgec(self):
        self.result = None
        self.destroy()

    def onayla(self):
        if self._aktif and self._adaylar[self._aktif]["secili"] and not self.miktari_uygula():
            return
        try:
            secilen = [{k: v for k, v in a.items() if k != "secili"} for a in self._adaylar.values() if a["secili"]]
            if not secilen:
                raise ValueError("Aktarılacak en az bir satır seçin.")
            self.result = akt.secimi_dogrula(secilen)
        except ValueError as hata:
            messagebox.showerror("Seçim", str(hata), parent=self)
            return
        self.destroy()


def secim_yap(parent, sonuc: dict, hedef: str, kaynak_no: str) -> list[dict] | None:
    adaylar = sonuc["adaylar"]
    belge = "irsaliye" if hedef == "irsaliye" else "fatura"
    metin = [f"{kaynak_no}: aktarılacak satırları ve miktarları seçin. "
             f"Hedef {belge} kaydedilmeden açılır; kaydedilene kadar sipariş miktarları değişmez."]
    if hedef == "fatura":
        irs = [a for a in adaylar if a["yol"] == akt.YOL_IRSALIYE]
        dog = [a for a in adaylar if a["yol"] == akt.YOL_DOGRUDAN]
        if irs:
            metin.append("İrsaliye yolu: teslim alınmış miktar irsaliye bağlantısıyla faturalanır; stok yeniden girmez.")
        if dog:
            metin.append("Doğrudan fatura: teslim alınmamış miktar faturayla teslim alınır.")
    if sonuc.get("ayrilan"):
        metin.append("Kayıtlı onaysız faturalarda ayrılan: " + ", ".join(
            f"{k} {akt.miktar_metni(m)} {b}" for k, m, b in sonuc["ayrilan"]))
    metin.extend(sonuc.get("engeller") or [])
    dlg = AlisAktarimSecimDialog(parent, baslik=f"{ISLEM[hedef]} — satır seçimi", aciklama="\n".join(metin),
                                 adaylar=adaylar, hedef=hedef)
    return _bekle(parent, dlg).result


def _kalan_yok(parent, baslik, neden, siparis_id) -> bool:
    if messagebox.askyesno(baslik, f"{neden}\n\nBağlı belgeler açılsın mı?", parent=parent):
        return bagli_belgeleri_goster(parent, siparis_id)
    return False


def siparisten_aktar(parent, siparis_id: int, hedef: str, *, cari_ac=None) -> bool:
    """Liste ve sipariş ekranının ortak aktarım akışı. Değişiklik olduysa True."""
    from database.alis_siparisi_service import AlisSiparisiService

    baslik = ISLEM[hedef]
    if getattr(parent, "_alis_aktarim_suruyor", False):
        return False
    parent._alis_aktarim_suruyor = True
    degisti = False
    try:
        sip = AlisSiparisiService.getir(int(siparis_id))
        if sip is None:
            messagebox.showerror(baslik, "Sipariş bulunamadı.", parent=parent)
            return False
        durum = (sip.durum or "").upper()
        if durum in akt.IPTAL:
            messagebox.showwarning(baslik, "İptal edilmiş sipariş aktarılamaz.", parent=parent)
            return False
        if durum == "TASLAK":
            if not messagebox.askyesno(baslik, f"{sip.siparis_no} taslak durumunda. Aktarım için kesinleştirilsin mi?",
                                       parent=parent):
                return False
            try:
                AlisSiparisiService.kesinlestir(sip.id)
            except ValueError as hata:
                messagebox.showerror(baslik, str(hata), parent=parent)
                return False
            degisti = True
            sip = AlisSiparisiService.getir(sip.id)
        try:
            sonuc = akt.aktarim_adaylari(sip.id, hedef)
        except ValueError as hata:
            messagebox.showerror(baslik, str(hata), parent=parent)
            return degisti
        if not sonuc["adaylar"]:
            return _kalan_yok(parent, baslik, sonuc["neden"], sip.id) or degisti
        secim = secim_yap(parent, sonuc, hedef, sip.siparis_no)
        if not secim:
            return degisti
        aktarim = {"satirlar": akt.hedef_satirlari(secim, hedef), "secim": secim, "istek": uuid.uuid4().hex}
        from alis_ui import AlisFaturasiDialog, AlisIrsaliyesiDialog

        if hedef == "irsaliye":
            dlg = AlisIrsaliyesiDialog(parent, siparis=sip, aktarim=aktarim)
        else:
            dlg = AlisFaturasiDialog(parent, siparis=sip, cari_ac=cari_ac or _cari_acici(parent), aktarim=aktarim)
        _bekle(parent, dlg)
        return bool(getattr(dlg, "result", None)) or degisti
    finally:
        parent._alis_aktarim_suruyor = False


def belge_ac(parent, tur: str, belge_id: int, *, cari_ac=None) -> bool:
    from alis_ui import AlisFaturasiDialog, AlisIrsaliyesiDialog, AlisSiparisiDialog
    from database.alis_faturasi_service import AlisFaturasiService
    from database.alis_irsaliyesi_service import AlisIrsaliyesiService
    from database.alis_siparisi_service import AlisSiparisiService

    if tur == "irsaliye":
        kayit = AlisIrsaliyesiService.getir(int(belge_id))
        dlg = AlisIrsaliyesiDialog(parent, irsaliye=kayit) if kayit else None
    elif tur == "fatura":
        kayit = AlisFaturasiService.getir(int(belge_id))
        dlg = AlisFaturasiDialog(parent, fatura=kayit, cari_ac=cari_ac or _cari_acici(parent)) if kayit else None
    elif tur == "siparis":
        kayit = AlisSiparisiService.getir(int(belge_id))
        dlg = AlisSiparisiDialog(parent, siparis=kayit) if kayit else None
    else:
        dlg = None
    if dlg is None:
        messagebox.showerror("Belge", "Belge bulunamadı.", parent=parent)
        return False
    _bekle(parent, dlg)
    return bool(getattr(dlg, "result", None))


class AlisBagliBelgelerDialog(tk.Toplevel):
    def __init__(self, parent, siparis_id: int, siparis_no: str, *, cari_ac=None):
        super().__init__(parent)
        self.siparis_id = int(siparis_id)
        self.cari_ac = cari_ac
        self.degisti = False
        self.title(f"Bağlı Belgeler — {siparis_no}")
        self.transient(parent)
        self.grab_set()
        self.geometry("820x380")
        self.minsize(600, 260)
        ttk.Label(self, text=f"{siparis_no} siparişine bağlı alış irsaliyeleri ve faturaları",
                  padding=10).pack(anchor="w")
        alt = ttk.Frame(self, padding=10)
        alt.pack(side="bottom", fill="x")
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        ttk.Button(alt, text="Belgeyi Aç", command=self.ac).pack(side="right", padx=6)
        cerceve, self.tablo = _tablo(self, [
            ("tur", "Belge Türü", 120, "w"), ("no", "Belge No", 170, "w"), ("tarih", "Tarih", 90, "center"),
            ("durum", "Durum", 130, "w"), ("miktar", "Siparişten Alınan Miktar", 220, "w"),
        ])
        cerceve.pack(fill="both", expand=True, padx=10)
        self.tablo.tag_configure("iptal", foreground="#8A8A8A")
        self.tablo.bind("<Double-1>", lambda _e: self.ac())
        self.tablo.bind("<Return>", lambda _e: self.ac())
        self.yenile()

    def yenile(self):
        self.tablo.delete(*self.tablo.get_children())
        self._kayitlar = {}
        for b in akt.bagli_belgeler(self.siparis_id):
            k = f"{b['tur']}:{b['id']}"
            self._kayitlar[k] = b
            tarih = b["tarih"].strftime("%d.%m.%Y") if b["tarih"] else ""
            self.tablo.insert("", "end", iid=k, tags=("iptal",) if b["iptal"] else (),
                              values=(b["etiket"], b["no"], tarih, b["durum"], b["miktar"]))

    def ac(self):
        secim = self.tablo.selection()
        if not secim:
            return
        b = self._kayitlar[secim[0]]
        if belge_ac(self, b["tur"], b["id"], cari_ac=self.cari_ac):
            self.degisti = True
        self.yenile()


def bagli_belgeleri_goster(parent, siparis_id: int, *, cari_ac=None) -> bool:
    from database.alis_siparisi_service import AlisSiparisiService

    sip = AlisSiparisiService.getir(int(siparis_id))
    if sip is None:
        return False
    if not akt.bagli_belgeler(sip.id):
        messagebox.showinfo("Bağlı Belgeler", "Bu siparişe bağlı irsaliye veya fatura yok.", parent=parent)
        return False
    return _bekle(parent, AlisBagliBelgelerDialog(parent, sip.id, sip.siparis_no, cari_ac=cari_ac)).degisti


def kaynak_siparisi_ac(parent, satirlar, baslik_id=None) -> bool:
    from database.alis_siparisi_service import AlisSiparisiService

    idler = akt.kaynak_siparisleri(satirlar, baslik_id)
    if not idler:
        messagebox.showinfo("Kaynak Sipariş", "Bu belge bir alış siparişine bağlı değil.", parent=parent)
        return False
    sid = idler[0]
    if len(idler) > 1:
        from alis_ui import _ListeSecDialog

        kayitlar = [s for s in (AlisSiparisiService.getir(i) for i in idler) if s is not None]
        dlg = _bekle(parent, _ListeSecDialog(parent, "Kaynak Sipariş", [s.siparis_no for s in kayitlar]))
        if dlg.result is None:
            return False
        sid = kayitlar[dlg.result].id
    return belge_ac(parent, "siparis", sid)


TAKIP_KOLONLARI = (
    ("kod", "Ürün Kodu", 95, "w"), ("ad", "Ürün Adı", 180, "w"), ("birim", "Birim", 55, "center"),
    ("siparis", "Sipariş", 70, "e"), ("irsaliye", "İrsaliyeyle", 80, "e"), ("dogrudan", "Doğrudan Faturayla", 120, "e"),
    ("teslim", "Toplam Teslim", 95, "e"), ("faturalanan", "Faturalanan", 85, "e"),
    ("ayrilan", "Onaysızda Ayrılan", 115, "e"), ("kalan_teslim", "Kalan Teslim", 90, "e"),
    ("kalan_fatura", "Kalan Fatura", 90, "e"),
)


class AlisTakipPaneli(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, padding=8)
        self.durum = ttk.Label(self, text="", font=("Segoe UI", 10, "bold"))
        self.durum.pack(anchor="w", pady=(0, 6))
        ttk.Label(self, foreground="#627D98",
                  text="Teslim ve fatura onaylı belgelerden hesaplanır. Kayıtlı onaysız faturalar miktarı ayırır; "
                       "kaydedilmemiş taslak miktar ayırmaz.").pack(side="bottom", anchor="w", pady=(6, 0))
        cerceve, self.tablo = _tablo(self, TAKIP_KOLONLARI, 8)
        cerceve.pack(fill="both", expand=True)

    def doldur(self, siparis, takip: dict):
        self.tablo.delete(*self.tablo.get_children())
        self.durum.configure(text=f"Teslim: {takip['teslim_durumu']}    ·    Fatura: {takip['fatura_durumu']}")
        for s in sorted(siparis.satirlar, key=lambda x: x.id):
            t = takip["satirlar"].get(int(s.id))
            if t is None:
                continue
            self.tablo.insert("", "end", iid=str(s.id), values=(
                s.urun_kodu, s.urun_adi, s.birim, *(akt.miktar_metni(t[k]) for k, *_ in TAKIP_KOLONLARI[3:])))


def acik_siparis_orani(satir: dict) -> Decimal:
    """Faturaya bağlanmamış sipariş oranı (tahmini bakiye için)."""
    miktar = Decimal(str(satir.get("miktar") or 0).replace(",", "."))
    if miktar <= 0:
        return Decimal("0")
    faturali = Decimal(str(satir.get("faturalanan_miktar") or 0).replace(",", "."))
    return max(Decimal("0"), miktar - faturali) / miktar
