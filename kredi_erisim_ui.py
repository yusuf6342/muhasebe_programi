"""Kredi taksidi, ödemesi ve masrafına bütün ekranlardan ortak erişim."""

from __future__ import annotations

import logging
import tkinter as tk
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, simpledialog, ttk

from database import kredi_erisim_service as KE
from database.banka_kredi_service import ALAN_ETIKET, BankaKrediService

LOG = logging.getLogger(__name__)

ODEME_YAP = "Ödeme Yap"
ODEMELER = "Ödemeleri Aç / Düzenle"
MASRAF = "Masrafları Düzenle"
AYRINTI = "Kredi / Taksit Ayrıntısı"
GECMIS = "Ödeme Geçmişi"

DURUM_AD = {
    "BEKLIYOR": "Bekliyor", "YAKLASIYOR": "Yaklaşıyor", "VADESI_GECTI": "Vadesi geçti",
    "KISMEN_ODENDI": "Kısmi", "ODENDI": "Ödenmiş", "IPTAL": "İptal",
    "YAPILANDIRILDI": "Yapılandırıldı", "ERKEN_KAPATILDI": "Erken kapatıldı",
}


def para(v) -> str:
    if v is None:
        return "—"
    return f"{Decimal(str(v)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def tarih(v) -> str:
    if isinstance(v, datetime):
        return v.strftime("%d.%m.%Y %H:%M")
    if isinstance(v, date):
        return v.strftime("%d.%m.%Y")
    return str(v or "—")


def tutar_oku(metin, alan="Tutar") -> Decimal:
    s = str(metin if metin is not None else "").strip().replace(" ", "")
    if not s:
        return Decimal("0.00")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        d = Decimal(s)
    except InvalidOperation as hata:
        raise ValueError(f"{alan} geçerli bir sayı olmalıdır.") from hata
    if not d.is_finite():
        raise ValueError(f"{alan} geçerli bir sayı olmalıdır.")
    return d.quantize(Decimal("0.01"))


def tarih_oku(metin) -> date:
    s = (metin or "").strip()
    for bicim in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, bicim).date()
        except ValueError:
            continue
    raise ValueError("Tarih gg.aa.yyyy biçiminde olmalıdır.")


def durum_adi(d) -> str:
    return DURUM_AD.get((d or "").upper(), d or "")


# ------------------------------------------------------------------ pencere

def ust_pencere(w):
    try:
        return w.winfo_toplevel()
    except Exception:
        return w


def pencere_hazirla(win, parent, genislik, yukseklik, *, min_g=560, min_y=380, modal=True):
    """Alt pencereyi çağıran pencerenin önünde ve iş alanında açar."""
    from ui_pencere import evrak_penceresi_boyutlandir

    ust = ust_pencere(parent)
    win.transient(ust)
    evrak_penceresi_boyutlandir(win, genislik=genislik, yukseklik=yukseklik, min_genislik=min_g, min_yukseklik=min_y)
    win.lift()
    if modal:
        onceki = None
        try:
            onceki = win.grab_current()
        except (KeyError, tk.TclError):
            pass
        try:
            win.grab_set()
        except tk.TclError:
            win.after(50, lambda: win.winfo_exists() and win.grab_set())

        def _geri(e):
            if e.widget is win and onceki is not None:
                try:
                    if onceki.winfo_exists():
                        onceki.after_idle(lambda: onceki.winfo_exists() and onceki.grab_set())
                except tk.TclError:
                    pass

        win.bind("<Destroy>", _geri, add="+")
    win.focus_set()


def tablo_yap(kap, kolonlar, *, yukseklik=8):
    cerceve = ttk.Frame(kap)
    cerceve.pack(fill="both", expand=True)
    t = ttk.Treeview(cerceve, columns=[k[0] for k in kolonlar], show="headings",
                     selectmode="browse", height=yukseklik)
    for kod, ad, gen, yon in kolonlar:
        t.heading(kod, text=ad)
        t.column(kod, width=gen, anchor=yon, stretch=yon == "w")
    dikey = ttk.Scrollbar(cerceve, orient="vertical", command=t.yview)
    yatay = ttk.Scrollbar(cerceve, orient="horizontal", command=t.xview)
    t.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
    dikey.pack(side="right", fill="y")
    yatay.pack(side="bottom", fill="x")
    t.pack(side="left", fill="both", expand=True)
    t.tag_configure("iptal", foreground="#8a8a8a")
    return t


def alt_cubuk(win):
    alt = ttk.Frame(win, padding=(10, 6))
    alt.pack(side="bottom", fill="x")
    return alt


def gorunum_koru(tablo, doldur):
    """Yenilemede kaydırma ve kimliğe bağlı seçimi korur."""
    secim = tablo.selection()
    y = tablo.yview()[0] if tablo.get_children() else 0
    x = tablo.xview()[0] if tablo.get_children() else 0
    doldur()
    if not tablo.winfo_exists():
        return
    kalan = [i for i in secim if tablo.exists(i)]
    if kalan:
        tablo.selection_set(kalan)
        tablo.focus(kalan[0])
    else:
        tablo.selection_set(())
    tablo.yview_moveto(y)
    tablo.xview_moveto(x)


# ------------------------------------------------------------------ yenileme

_DINLEYICILER: list[dict] = []


def dinle(widget, yenile, *, kredi_id=None, ad=""):
    """Açık bir görünümü kredi değişikliklerine bağlar. Kapalı görünüm açılmaz."""
    try:
        firma = KE.firma_kimligi()
    except Exception:
        firma = None
    kayit = {"w": widget, "fn": yenile, "kredi_id": kredi_id, "firma": firma, "ad": ad}
    _DINLEYICILER.append(kayit)
    return kayit


def _canli(w) -> bool:
    try:
        return bool(w.winfo_exists())
    except Exception:
        return False


def bildir(b: KE.KrediBaglami, *, odeme_id=None, parent=None, mesaj="İşlem kaydedildi.") -> list[str]:
    """Kayıt tamamlandıktan sonra açık ilgili görünümleri bir kez yeniler."""
    olay = {"firma": b.firma, "kredi_id": b.kredi_id, "taksit_id": b.taksit_id,
            "odeme_id": odeme_id or b.odeme_id, "mesaj": mesaj}
    _DINLEYICILER[:] = [d for d in _DINLEYICILER if _canli(d["w"])]
    hatalar = []
    for d in list(_DINLEYICILER):
        if not _canli(d["w"]):
            continue
        if d["firma"] and d["firma"] != b.firma:
            continue
        if d["kredi_id"] is not None and int(d["kredi_id"]) != b.kredi_id:
            continue
        try:
            d["fn"](olay)
        except Exception:
            LOG.exception("Kredi görünümü yenilenemedi: %s", d["ad"])
            hatalar.append(d)
    if hatalar and parent is not None and _canli(parent):
        if messagebox.askretrycancel(
            "Kayıt tamamlandı",
            f"{mesaj}\nBazı görünümler yenilenemedi. Yalnız görünümler yeniden okunsun mu?",
            parent=parent,
        ):
            for d in hatalar:
                try:
                    if _canli(d["w"]):
                        d["fn"](olay)
                except Exception:
                    LOG.exception("Kredi görünümü yeniden okunamadı: %s", d["ad"])
    return [d["ad"] for d in hatalar]


def kayit_sonrasi(win, b, *, odeme_id=None, mesaj="İşlem kaydedildi.", yenile_cb=None, kapat=True):
    parent = ust_pencere(win.master)
    if kapat:
        win.destroy()
    bildir(b, odeme_id=odeme_id, parent=parent, mesaj=mesaj)
    if yenile_cb is not None and not getattr(yenile_cb, "_kredi_dinleyici", False):
        try:
            yenile_cb()
        except Exception:
            LOG.exception("Kredi görünümü yenilenemedi")


def bagla_yenileme(widget, fn, *, kredi_id=None, ad=""):
    """Yenileme işlevini dinleyiciye bağlar; aynı işlev ikinci kez çağrılmaz."""
    def _cb(_olay=None):
        fn()
    _cb._kredi_dinleyici = True
    dinle(widget, _cb, kredi_id=kredi_id, ad=ad)
    return _cb


class ArkaPlanSorgu:
    """Eski sorgunun yeni sonucu ezmesini engelleyen arka plan okuması."""

    def __init__(self, widget):
        self.w = widget
        self.jeton = 0

    def calistir(self, is_fn, tamam, hata=None):
        from ui_bg import arka_planda

        self.jeton += 1
        j = self.jeton

        def _ok(sonuc):
            if j == self.jeton and _canli(self.w):
                tamam(sonuc)

        def _err(e):
            if j == self.jeton and _canli(self.w):
                if hata:
                    hata(e)
                else:
                    LOG.warning("Kredi sorgusu başarısız: %s", e)

        arka_planda(self.w, is_fn, _ok, _err)


# ------------------------------------------------------------------ kaynak

def kaynak_taksit(taksit_id, kredi_id=None, **ek):
    return {"taksit_id": int(taksit_id), "kredi_id": int(kredi_id) if kredi_id else None, **ek}


def kaynak_kapsam(*, kredi_idler=None, taksit_idler=None, bas=None, bit=None, baslik="Kapsamdaki kredi taksitleri"):
    return {"kapsam": {"kredi_idler": None if kredi_idler is None else [int(i) for i in kredi_idler],
                       "taksit_idler": None if taksit_idler is None else [int(i) for i in taksit_idler],
                       "bas": bas, "bit": bit}, "baslik": baslik}


def _hata_goster(parent, k):
    satirlar = [k.get("hata") or "Bağlantı doğrulanamadı."]
    if k.get("belge_no"):
        satirlar.append(f"Belge: {k['belge_no']}")
    if k.get("tur"):
        satirlar.append(f"Tür: {k['tur']}")
    if k.get("tutar") is not None:
        satirlar.append(f"Tutar: {para(k['tutar'])}")
    if k.get("hareket_id"):
        satirlar.append(f"Hareket no: {k['hareket_id']}")
    if k.get("gider_id"):
        satirlar.append(f"Gider fişi no: {k['gider_id']}")
    satirlar.append("Başka bir kayıt açılmadı ve yeni kayıt oluşturulmadı.")
    messagebox.showwarning("Kredi bağlantısı", "\n".join(satirlar), parent=parent)


def _baglam(k, firma):
    return KE.baglam_al(
        taksit_id=k.get("taksit_id"), kredi_id=k.get("kredi_id"), odeme_id=k.get("odeme_id"),
        gider_id=k.get("gider_id"), hareket_id=k.get("hareket_id"), firma=firma,
    )


def _guvenli(parent, fn):
    try:
        return fn()
    except Exception as hata:
        if not isinstance(hata, (ValueError, PermissionError)):
            LOG.exception("Kredi erişim hatası")
        messagebox.showerror("Kredi", str(hata), parent=parent)
        return None


def odeme_yap(parent, b: KE.KrediBaglami, *, banka_hesap_id=None):
    parent = ust_pencere(parent)
    if not KE.yetkiler()["odeme"]:
        messagebox.showwarning("Yetki", "Kredi ödeme yetkiniz yok.", parent=parent)
        return None
    if not b.taksit_id:
        messagebox.showinfo("Ödeme Yap", "Bu kayıt belirli bir takside bağlı değil.", parent=parent)
        return None
    tb = KE.taksit_baglami(b)
    d = KE.taksit_detay(tb.taksit_id, tb.kredi_id)
    if not d["odenebilir"]:
        neden = "Bu taksit ödenmiş." if (d["durum"] or "").upper() == "ODENDI" else (
            f"Bu taksit için açık ödeme tutarı yok ({durum_adi(d['durum'])}).")
        messagebox.showinfo("Ödeme Yap", f"{neden}\nMevcut ödemelere “{ODEMELER}” ile ulaşabilirsiniz.", parent=parent)
        return None
    from banka_kredi_ui import KrediTaksitOdemePenceresi

    return KrediTaksitOdemePenceresi(parent, tb.taksit_id, banka_hesap_id=banka_hesap_id, baglam=tb)


def odeme_ac(parent, b: KE.KrediBaglami):
    from kredi_taksit_masraf_ui import KrediOdemeMasrafDuzeltDialog

    return KrediOdemeMasrafDuzeltDialog(ust_pencere(parent), b)


def odemeleri_ac(parent, b: KE.KrediBaglami):
    parent = ust_pencere(parent)
    if b.odeme_id:
        return odeme_ac(parent, b)
    KE.firma_kontrol(b)
    if not b.taksit_id:
        return gecmis_ac(parent, {"kredi_idler": [b.kredi_id]}, firma=b.firma)
    d = KE.taksit_detay(b.taksit_id, b.kredi_id)
    odemeler = d["odemeler"]
    if not odemeler:
        messagebox.showinfo(ODEMELER, "\n".join(["Bu takside bağlı ödeme kaydı yok."] + d["uyarilar"]), parent=parent)
        return None
    if len(odemeler) == 1:
        o = odemeler[0]
        return odeme_ac(parent, KE.baglam_al(odeme_id=o["odeme_id"], kredi_id=b.kredi_id,
                                             taksit_id=o["taksit_id"], firma=b.firma))
    return OdemeListesiPenceresi(parent, firma=b.firma, taksit=b)


def masraf_ac(parent, b: KE.KrediBaglami):
    from kredi_taksit_masraf_ui import KrediTaksitMasrafDialog

    parent = ust_pencere(parent)
    if not b.taksit_id:
        messagebox.showinfo(MASRAF, "Bu kayıt belirli bir takside bağlı değil; masraf düzenlenemez.", parent=parent)
        return None
    tb = KE.taksit_baglami(b)
    return KrediTaksitMasrafDialog(parent, tb.taksit_id, baglam=tb, secili_odeme=b.odeme_id, secili_gider=b.gider_id)


def ayrinti_ac(parent, b: KE.KrediBaglami):
    parent = ust_pencere(parent)
    if not b.taksit_id:
        if b.odeme_id:
            return odeme_ac(parent, b)
        return TaksitSecimPenceresi(parent, {"kredi_idler": [b.kredi_id]}, firma=b.firma)
    KE.firma_kontrol(b)
    return TaksitAyrintiPenceresi(parent, b)


def gecmis_ac(parent, kapsam: dict, *, firma=None, baslik=GECMIS):
    return OdemeListesiPenceresi(ust_pencere(parent), firma=firma or KE.firma_kimligi(), kapsam=kapsam, baslik=baslik)


ISLEMLER = {"odeme": odeme_yap, "odemeler": odemeleri_ac, "masraf": masraf_ac, "ayrinti": ayrinti_ac}
ISLEM_AD = {"odeme": ODEME_YAP, "odemeler": ODEMELER, "masraf": MASRAF, "ayrinti": AYRINTI}


def islem_calistir(parent, islem: str, k: dict | None, *, firma=None, banka_hesap_id=None):
    """Kaynak kimliğiyle ortak işlemi başlatır."""
    parent = ust_pencere(parent)
    if not k:
        messagebox.showinfo("Kredi", "İşlem için bir kredi taksidi, ödemesi veya kredi gideri seçin.", parent=parent)
        return None
    if k.get("hata"):
        _hata_goster(parent, k)
        return None
    firma = firma or KE.firma_kimligi()

    def _calis():
        if KE.firma_kimligi() != firma:
            raise KE.KrediBaglantiHatasi("Aktif firma değişti. Listeyi yeniden açın.")
        if k.get("kapsam") is not None:
            return TaksitSecimPenceresi(parent, k["kapsam"], firma=firma, islem=islem, baslik=k.get("baslik"))
        idler = k.get("odeme_idler") or []
        if len(idler) > 1:
            return OdemeListesiPenceresi(parent, firma=firma, odeme_idler=idler, hareket_id=k.get("hareket_id"),
                                         islem=islem, baslik="Bu çıkışa bağlı ödeme payları")
        b = _baglam(k, firma)
        if islem == "odeme":
            return odeme_yap(parent, b, banka_hesap_id=banka_hesap_id)
        return ISLEMLER[islem](parent, b)

    return _guvenli(parent, _calis)


class HareketKaynaklari:
    """Banka/kasa hareket listesinde yalnız kredi bağlantılı satırları çözer."""

    def __init__(self, hesap_id=None, kimlik=None):
        self.hesap_id = hesap_id
        self.kimlik = kimlik or (lambda iid: int(iid) if str(iid).isdigit() else None)
        self.yenile()

    def yenile(self):
        try:
            self.idler = KE.kredi_hareket_idleri(self.hesap_id)
        except Exception:
            LOG.exception("Kredi hareketleri okunamadı")
            self.idler = set()

    def __call__(self, iid):
        hid = self.kimlik(iid)
        if not hid or hid not in self.idler:
            return None
        return KE.hareketten_coz(hid)


class GiderKaynaklari:
    """Gider listesinde yalnız gerçek kredi bağlantılı fişleri çözer."""

    def __init__(self, kimlik=None):
        self.kimlik = kimlik or (lambda iid: int(iid) if str(iid).isdigit() else None)
        self.yenile()

    def yenile(self):
        try:
            self.idler = KE.kredi_gider_idleri()
        except Exception:
            LOG.exception("Kredi giderleri okunamadı")
            self.idler = set()

    def __call__(self, iid):
        gid = self.kimlik(iid)
        if not gid or gid not in self.idler:
            return None
        return KE.giderden_coz(gid)


def hareket_kaynagi(hareket_id):
    return KE.hareketten_coz(int(hareket_id)) if hareket_id else None


def gider_kaynagi(gider_id):
    return KE.giderden_coz(int(gider_id)) if gider_id else None


# ------------------------------------------------------------------ ortak çubuk

class KrediIslemCubugu(ttk.Frame):
    """Seçili satır için kredi işlemleri. secim_fn(iid) kaynak sözlüğü veya None döner."""

    def __init__(self, kap, tablo, secim_fn, *, gecmis_fn=None, islemler=("odeme", "odemeler", "masraf", "ayrinti"),
                 sag_tik=True, cift_tik=True, enter=True, karma=False, hesap_fn=None, mevcut_menu=None,
                 metinler=None, bos_mesaj="Önce listeden bir kayıt seçin."):
        super().__init__(kap)
        self.tablo = tablo
        self.secim_fn = secim_fn
        self.gecmis_fn = gecmis_fn
        self.karma = karma
        self.hesap_fn = hesap_fn
        self.bos_mesaj = bos_mesaj
        self.mevcut_menu = mevcut_menu
        try:
            self.firma = KE.firma_kimligi()
        except Exception:
            self.firma = None
        self.yetki = KE.yetkiler()
        self.butonlar = {}
        metinler = metinler or {}
        for i in islemler:
            b = ttk.Button(self, text=metinler.get(i, ISLEM_AD[i]), command=lambda x=i: self.calistir(x))
            b.pack(side="left", padx=(0, 4), pady=2)
            self.butonlar[i] = b
        if gecmis_fn is not None:
            self.gecmis_btn = ttk.Button(self, text=GECMIS, command=self.gecmis)
            self.gecmis_btn.pack(side="left", padx=(0, 4), pady=2)
        self.durum_lbl = ttk.Label(self, text="", foreground="#1e6b3a")
        self.durum_lbl.pack(side="left", padx=6)
        tablo.bind("<<TreeviewSelect>>", lambda _e: self.guncelle(), add="+")
        if sag_tik:
            tablo.bind("<Button-3>", self._sag_tik, add="+")
        if cift_tik:
            tablo.bind("<Double-1>", self._cift_tik, add="+")
        if enter:
            tablo.bind("<Return>", self._enter, add="+")
        self.guncelle()

    def _izin(self, islem) -> bool:
        if not self.yetki["okuma"]:
            return False
        if islem == "odeme":
            return self.yetki["odeme"]
        return True

    def secili(self):
        sec = self.tablo.selection()
        if len(sec) != 1:
            return None
        try:
            return self.secim_fn(sec[0])
        except Exception:
            LOG.exception("Kredi kaynağı çözülemedi")
            return {"hata": "Seçili satırın kredi bağlantısı okunamadı."}

    def guncelle(self):
        if not _canli(self):
            return
        k = self.secili()
        for i, b in self.butonlar.items():
            acik = self._izin(i)
            if self.karma and not k:
                acik = False
            if k and i == "odeme" and k.get("odenebilir") is False:
                acik = False
            b.state(["!disabled"] if acik else ["disabled"])

    def calistir(self, islem):
        ust = ust_pencere(self)
        sec = self.tablo.selection()
        if not sec:
            messagebox.showinfo("Kredi", self.bos_mesaj, parent=ust)
            return None
        if len(sec) > 1:
            messagebox.showinfo("Kredi", "Birden fazla satır seçili. İşlem için tek satır seçin.", parent=ust)
            return None
        k = self.secili()
        if k is None:
            messagebox.showinfo("Kredi", "Seçili satır bir kredi taksidi, ödemesi veya kredi gideri değil.", parent=ust)
            return None
        if not self._izin(islem):
            messagebox.showwarning("Yetki", "Bu işlem için yetkiniz yok.", parent=ust)
            return None
        hesap = self.hesap_fn() if (self.hesap_fn and islem == "odeme") else None
        return islem_calistir(ust, islem, dict(k), firma=self.firma, banka_hesap_id=hesap)

    def gecmis(self):
        ust = ust_pencere(self)
        sec = self.tablo.selection()
        if len(sec) > 1:
            messagebox.showinfo("Kredi", "Birden fazla satır seçili. Tek satır seçin veya seçimi kaldırın.", parent=ust)
            return None
        k = self.secili() if sec else None
        if k and k.get("hata"):
            _hata_goster(ust, k)
            return None
        if k and k.get("taksit_id"):
            kapsam = {"taksit_idler": [k["taksit_id"]]}
        elif k and k.get("kapsam") is not None:
            kapsam = k["kapsam"]
        elif k and k.get("kredi_id"):
            kapsam = {"kredi_idler": [k["kredi_id"]]}
        else:
            kapsam = self.gecmis_fn() if self.gecmis_fn else None
        if kapsam is None:
            messagebox.showinfo(GECMIS, "Ödeme geçmişi için bir kredi seçin.", parent=ust)
            return None

        def _ac():
            if self.firma and KE.firma_kimligi() != self.firma:
                raise KE.KrediBaglantiHatasi("Aktif firma değişti. Listeyi yeniden açın.")
            return gecmis_ac(ust, kapsam, firma=self.firma)

        return _guvenli(ust, _ac)

    def menu_ekle(self, menu: tk.Menu) -> bool:
        k = self.secili()
        if not k:
            return False
        if menu.index("end") is not None:
            menu.add_separator()
        for i in self.butonlar:
            acik = self._izin(i) and not (i == "odeme" and k.get("odenebilir") is False)
            menu.add_command(label=ISLEM_AD[i], command=lambda x=i: self.calistir(x),
                             state="normal" if acik else "disabled")
        if self.gecmis_fn is not None:
            menu.add_command(label=GECMIS, command=self.gecmis)
        return True

    def _sag_tik(self, e):
        iid = self.tablo.identify_row(e.y)
        if not iid:
            return None
        if iid not in self.tablo.selection() or len(self.tablo.selection()) > 1:
            self.tablo.selection_set(iid)
        self.tablo.focus(iid)
        menu = tk.Menu(self, tearoff=0)
        if self.mevcut_menu:
            self.mevcut_menu(menu)
        if not self.menu_ekle(menu) and menu.index("end") is None:
            return None
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _cift_tik(self, e):
        iid = self.tablo.identify_row(e.y)
        if not iid:
            return None
        self.tablo.selection_set(iid)
        if self.secili():
            self.calistir("ayrinti")
            return "break"
        return None

    def _enter(self, _e):
        if self.secili():
            self.calistir("ayrinti")
            return "break"
        return None

    def mesaj(self, metin):
        if _canli(self.durum_lbl):
            self.durum_lbl.configure(text=metin)


def cubuk_bagla(tablo, secim_fn, yenile=None, *, kap=None, kredi_id=None, ad="kredi", secimde=False, **kw):
    """Ortak çubuğu tablonun altına sabitler ve yenilemeyi dinleyiciye bağlar."""
    if kap is None:
        kap = tablo.master
        if (tablo.winfo_manager() != "pack" or str(tablo.pack_info().get("side")) in ("left", "right")) \
                and kap.winfo_manager() == "pack":
            kap = kap.master
    cubuk = KrediIslemCubugu(kap, tablo, secim_fn, **kw)
    hedef = tablo
    while hedef.master is not kap and hedef.master is not None:
        hedef = hedef.master
    yer = {"side": "bottom", "fill": "x", "padx": 8, "pady": 4}
    if hedef.winfo_manager() == "pack":
        yer["before"] = hedef

    def _gorunurluk(_e=None):
        if not _canli(cubuk):
            return
        if cubuk.secili():
            if not cubuk.winfo_manager():
                cubuk.pack(**yer)
        elif cubuk.winfo_manager():
            cubuk.pack_forget()

    if secimde:
        tablo.bind("<<TreeviewSelect>>", _gorunurluk, add="+")
    else:
        cubuk.pack(**yer)
    tablo._kredi_cubuk = cubuk
    if yenile is not None:
        def _olay(olay):
            if hasattr(secim_fn, "yenile"):
                secim_fn.yenile()
            gorunum_koru(tablo, yenile)
            cubuk.guncelle()
            cubuk.mesaj(olay.get("mesaj") or "")
            if secimde:
                _gorunurluk()

        dinle(tablo, _olay, kredi_id=kredi_id, ad=ad)
    return cubuk


# ------------------------------------------------------------------ ödeme listesi

ODEME_KOLON = (
    ("tarih", "Tarih", 85, "center"), ("belge", "Ödeme belgesi", 130, "w"), ("kredi", "Kredi", 150, "w"),
    ("taksit", "Taksit", 50, "center"), ("tutar", "Tutar", 95, "e"), ("anapara", "Anapara", 90, "e"),
    ("gider", "Gider dağılımı", 220, "w"), ("hesap", "Hesap", 150, "w"), ("durum", "Durum", 120, "w"),
)


def odeme_satiri(o) -> tuple:
    tutar = para(o["pay"])
    if o["paylasimli"]:
        tutar = f"{tutar} / {para(o['genel_toplam'])}"
    return (tarih(o["tarih"]), o["belge_no"], o["kredi_adi"], o["taksit_no"] or "—", tutar, para(o["anapara"]),
            KE.dagilim_metni(o["dagilim"]), o["hesap"], o["durum"])


class OdemeListesiPenceresi(tk.Toplevel):
    def __init__(self, parent, *, firma, taksit=None, kapsam=None, odeme_idler=None, hareket_id=None,
                 islem=None, baslik=None):
        super().__init__(parent)
        self.firma, self.taksit, self.kapsam = firma, taksit, kapsam
        self.odeme_idler, self.hareket_id, self.islem = odeme_idler, hareket_id, islem
        self.kayitlar = {}
        self.title(baslik or "Taksit Ödemeleri")
        pencere_hazirla(self, parent, 1080, 460, min_g=700, min_y=320)
        alt = alt_cubuk(self)
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        ttk.Button(alt, text="Seçili Ödemeyi Aç", command=self._ac).pack(side="left", padx=(0, 4))
        if islem is None:
            ttk.Button(alt, text=AYRINTI, command=lambda: self._ac("ayrinti")).pack(side="left", padx=(0, 4))
            ttk.Button(alt, text=MASRAF, command=lambda: self._ac("masraf")).pack(side="left", padx=(0, 4))
        self.ozet = ttk.Label(self, text="Yükleniyor…", padding=(10, 4))
        self.ozet.pack(side="bottom", fill="x")
        self.baslik_lbl = ttk.Label(self, text="", font=("Segoe UI", 10, "bold"), padding=(10, 8))
        self.baslik_lbl.pack(side="top", fill="x")
        govde = ttk.Frame(self, padding=(10, 0))
        govde.pack(fill="both", expand=True)
        self.tablo = tablo_yap(govde, ODEME_KOLON)
        self.tablo.bind("<Double-1>", lambda _e: self._ac())
        self.tablo.bind("<Return>", lambda _e: self._ac())
        self.sorgu = ArkaPlanSorgu(self)
        dinle(self, lambda _o: self.yenile(), kredi_id=taksit.kredi_id if taksit else None, ad="odeme_listesi")
        self.yenile()

    def _oku(self):
        if KE.firma_kimligi() != self.firma:
            raise KE.KrediBaglantiHatasi("Aktif firma değişti.")
        if self.taksit is not None:
            d = KE.taksit_detay(self.taksit.taksit_id, self.taksit.kredi_id)
            return f"{d['kredi_adi']} — {d['taksit_no']}. taksit · Vade {tarih(d['vade_tarihi'])}", d["odemeler"]
        if self.odeme_idler:
            baslik = ("Bir ödemenin birden fazla payı var. İşlem yapılacak payı seçin." if self.hareket_id
                      else "İşlem yapılacak ödemeyi seçin.")
            return baslik, [
                KE.odeme_detay(i, hareket_id=self.hareket_id) for i in self.odeme_idler]
        k = self.kapsam or {}
        return "Ödeme geçmişi (iptal ve ters kayıtlar toplama katılmaz)", KE.odeme_gecmisi(
            kredi_idler=k.get("kredi_idler"), taksit_idler=k.get("taksit_idler"), bas=k.get("bas"), bit=k.get("bit"))

    def yenile(self):
        self.sorgu.calistir(self._oku, self._doldur, lambda e: self.ozet.configure(text=str(e)))

    def _doldur(self, sonuc):
        baslik, liste = sonuc
        self.baslik_lbl.configure(text=baslik)

        def _f():
            self.tablo.delete(*self.tablo.get_children())
            self.kayitlar = {str(o["odeme_id"]): o for o in liste}
            for iid, o in self.kayitlar.items():
                self.tablo.insert("", "end", iid=iid, values=odeme_satiri(o), tags=() if o["gecerli"] else ("iptal",))

        gorunum_koru(self.tablo, _f)
        toplam = {}
        for o in liste:
            if o["gecerli"]:
                toplam[o["para_birimi"]] = toplam.get(o["para_birimi"], Decimal("0")) + o["pay"]
        metin = " · ".join(f"{para(v)} {pb}" for pb, v in toplam.items()) or "0,00"
        self.ozet.configure(text=f"{len(liste)} kayıt · Geçerli ödenen: {metin}")

    def _ac(self, islem=None):
        sec = self.tablo.selection()
        if not sec:
            messagebox.showinfo("Ödeme", "Listeden bir ödeme seçin.", parent=self)
            return None
        o = self.kayitlar[sec[0]]
        k = {"kredi_id": o["kredi_id"], "taksit_id": o["taksit_id"], "odeme_id": o["odeme_id"],
             "hareket_id": self.hareket_id}
        return islem_calistir(self, islem or self.islem or "odemeler", k, firma=self.firma)


# ------------------------------------------------------------------ taksit seçimi

class TaksitSecimPenceresi(tk.Toplevel):
    FILTRE = (("Tümü", "TUMU"), ("Açık", "ACIK"), ("Kısmi", "KISMI"), ("Ödenmiş", "ODENMIS"))

    def __init__(self, parent, kapsam, *, firma, islem=None, baslik=None):
        super().__init__(parent)
        self.kapsam, self.firma, self.islem = dict(kapsam), firma, islem
        self.kayitlar = {}
        self.title(baslik or "Kredi taksitleri")
        pencere_hazirla(self, parent, 900, 480, min_g=640, min_y=340)
        alt = alt_cubuk(self)
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        ust = ttk.Frame(self, padding=(10, 8))
        ust.pack(fill="x")
        ttk.Label(ust, text="İşlem yapılacak taksidi seçin.", font=("Segoe UI", 10, "bold")).pack(side="left")
        self.filtre = ttk.Combobox(ust, values=[a for a, _ in self.FILTRE], state="readonly", width=10)
        self.filtre.set("Açık" if islem == "odeme" else "Tümü")
        self.filtre.pack(side="right")
        ttk.Label(ust, text="Durum:").pack(side="right", padx=4)
        self.filtre.bind("<<ComboboxSelected>>", lambda _e: self.yenile())
        self.ozet = ttk.Label(self, text="Yükleniyor…", padding=(10, 4))
        self.ozet.pack(side="bottom", fill="x")
        govde = ttk.Frame(self, padding=(10, 0))
        govde.pack(fill="both", expand=True)
        self.tablo = tablo_yap(govde, (
            ("kredi", "Kredi", 200, "w"), ("no", "Taksit", 55, "center"), ("vade", "Vade", 90, "center"),
            ("plan", "Plan", 100, "e"), ("odenen", "Ödenen", 100, "e"), ("kalan", "Kalan", 100, "e"),
            ("durum", "Durum", 110, "w"),
        ))
        if islem:
            ttk.Button(alt, text=f"{ISLEM_AD[islem]} — Seçili Taksit", command=self._sec).pack(side="left")
            self.tablo.bind("<Double-1>", lambda _e: self._sec())
            self.tablo.bind("<Return>", lambda _e: self._sec())
        else:
            self.cubuk = KrediIslemCubugu(alt, self.tablo, self._kaynak, gecmis_fn=lambda: self.kapsam)
            self.cubuk.firma = firma
            self.cubuk.pack(side="left")
        self.sorgu = ArkaPlanSorgu(self)
        dinle(self, lambda _o: self.yenile(), ad="taksit_secimi")
        self.yenile()

    def _kaynak(self, iid):
        t = self.kayitlar.get(iid)
        if not t:
            return None
        return kaynak_taksit(t["taksit_id"], t["kredi_id"], odenebilir=t["kalan"] > 0)

    def yenile(self):
        durum = dict(self.FILTRE)[self.filtre.get()]
        k = self.kapsam

        def _oku():
            if KE.firma_kimligi() != self.firma:
                raise KE.KrediBaglantiHatasi("Aktif firma değişti.")
            return KE.taksit_listesi(kredi_idler=k.get("kredi_idler"), taksit_idler=k.get("taksit_idler"),
                                     bas=k.get("bas"), bit=k.get("bit"), durum=durum)

        self.sorgu.calistir(_oku, self._doldur, lambda e: self.ozet.configure(text=str(e)))

    def _doldur(self, liste):
        def _f():
            self.tablo.delete(*self.tablo.get_children())
            self.kayitlar = {str(t["taksit_id"]): t for t in liste}
            for iid, t in self.kayitlar.items():
                self.tablo.insert("", "end", iid=iid, values=(
                    f"{t['kredi_adi']} ({t['kredi_belge_no']})", t["taksit_no"], tarih(t["vade"]),
                    para(t["plan"]), para(t["odenen"]), para(t["kalan"]), durum_adi(t["durum"])))

        gorunum_koru(self.tablo, _f)
        self.ozet.configure(text=f"{len(liste)} taksit")

    def _sec(self):
        sec = self.tablo.selection()
        if not sec:
            messagebox.showinfo("Taksit", "Listeden bir taksit seçin.", parent=self)
            return None
        return islem_calistir(self, self.islem, self._kaynak(sec[0]), firma=self.firma)


# ------------------------------------------------------------------ ayrıntı

class TaksitAyrintiPenceresi(tk.Toplevel):
    def __init__(self, parent, b: KE.KrediBaglami):
        super().__init__(parent)
        self.b = b
        self.title(AYRINTI)
        pencere_hazirla(self, parent, 1000, 600, min_g=700, min_y=420)
        alt = alt_cubuk(self)
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        y = KE.yetkiler()
        self.ode_btn = ttk.Button(alt, text=ODEME_YAP, command=lambda: self._islem("odeme"))
        self.ode_btn.pack(side="left", padx=(0, 4))
        ttk.Button(alt, text=ODEMELER, command=self._odeme).pack(side="left", padx=(0, 4))
        ttk.Button(alt, text=MASRAF, command=lambda: self._islem("masraf")).pack(side="left", padx=(0, 4))
        ttk.Button(alt, text="Kredi Kartını Aç", command=self._kredi).pack(side="left", padx=(0, 4))
        self.mesaj = ttk.Label(alt, text="", foreground="#1e6b3a")
        self.mesaj.pack(side="left", padx=6)
        self._odeme_yetki = y["odeme"]
        self.ust = ttk.Label(self, text="", font=("Segoe UI", 11, "bold"), padding=(10, 8), wraplength=960)
        self.ust.pack(fill="x")
        self.bilgi = ttk.Label(self, text="", padding=(10, 0), justify="left", wraplength=960)
        self.bilgi.pack(fill="x")
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=8)
        f1, f2, f3 = ttk.Frame(nb), ttk.Frame(nb), ttk.Frame(nb)
        nb.add(f1, text="Bileşenler")
        nb.add(f2, text="Bağlı ödemeler")
        nb.add(f3, text="Bağlı gider fişleri")
        self.bil = tablo_yap(f1, (("ad", "Bileşen", 200, "w"), ("plan", "Plan", 120, "e"),
                                  ("odenen", "Ödenen", 120, "e"), ("kalan", "Kalan", 120, "e")))
        self.od = tablo_yap(f2, ODEME_KOLON)
        self.gd = tablo_yap(f3, (("belge", "Gider fişi", 150, "w"), ("tarih", "Tarih", 90, "center"),
                                 ("tur", "Tür", 150, "w"), ("tutar", "Tutar", 100, "e"),
                                 ("odeme", "Ödeme", 130, "w"), ("durum", "Durum", 80, "w"),
                                 ("aciklama", "Açıklama", 260, "w")))
        for t in (self.od, self.gd):
            t.bind("<Double-1>", lambda _e, t=t: self._tablodan(t))
            t.bind("<Return>", lambda _e, t=t: self._tablodan(t))
        self.nb = nb
        if b.odeme_id:
            nb.select(f3 if b.gider_id else f2)
        self.sorgu = ArkaPlanSorgu(self)
        self.d = KE.taksit_detay(b.taksit_id, b.kredi_id)
        self._ciz(self.d)
        dinle(self, self._olay, kredi_id=b.kredi_id, ad="taksit_ayrinti")

    def _olay(self, olay):
        self.mesaj.configure(text=olay["mesaj"])
        self.sorgu.calistir(lambda: KE.taksit_detay(self.b.taksit_id, self.b.kredi_id), self._ciz)

    def _ciz(self, d):
        self.d = d
        self.ust.configure(text=f"{d['banka']} · {d['kredi_adi']} ({d['kredi_belge_no']}) — "
                                f"{d['taksit_no']}/{d['taksit_sayisi']}. taksit")
        kalan = para(d["guncel_kalan"]) if d["guncel_kalan"] is not None else (
            f"{para(d['guncel_kalan_bilinen'])} + teyit bekleyen masraf")
        satir = [
            f"Vade: {tarih(d['vade_tarihi'])}   Durum: {durum_adi(d['durum'])}   Para birimi: {d['para_birimi']}",
            f"Plan: {para(d['planlanan_toplam'])}   Geçerli ödenen: {para(d['gecerli_odenen'])}   "
            f"{d['kalan_etiket']}: {kalan}",
        ]
        if self.b.hareket_id and self.b.odeme_id:
            o = KE.odeme_detay(self.b.odeme_id, hareket_id=self.b.hareket_id)
            bc = o["secili_bacak"]
            if bc:
                satir.append(f"Seçili hareket #{bc['hareket_id']} ({bc['hesap']}): {para(bc['tutar'])}   "
                             f"Ödemenin Genel Toplamı: {para(o['genel_toplam'])}")
        satir += d["uyarilar"]
        self.bilgi.configure(text="\n".join(satir))
        self.ode_btn.state(["!disabled"] if d["odenebilir"] and self._odeme_yetki else ["disabled"])
        self.bil.delete(*self.bil.get_children())
        for a, plan in d["plan_bilesen"].items():
            od = d["odenen_bilesen"][a]
            if plan or od:
                self.bil.insert("", "end", iid=a, values=(ALAN_ETIKET[a], para(plan), para(od), para(d["kalan_bilesen"][a])))

        def _od():
            self.od.delete(*self.od.get_children())
            for o in d["odemeler"]:
                self.od.insert("", "end", iid=str(o["odeme_id"]), values=odeme_satiri(o),
                               tags=() if o["gecerli"] else ("iptal",))

        def _gd():
            self.gd.delete(*self.gd.get_children())
            self.giderler = {}
            for o in d["odemeler"]:
                for g in o["giderler"]:
                    iid = str(g["id"])
                    if iid in self.giderler:
                        continue
                    self.giderler[iid] = (o["odeme_id"], g["id"])
                    self.gd.insert("", "end", iid=iid, values=(
                        g["belge_no"], tarih(g["tarih"]), g["tur"], para(g["tutar"]), o["belge_no"],
                        g["durum"], g["aciklama"]), tags=() if o["gecerli"] else ("iptal",))

        gorunum_koru(self.od, _od)
        gorunum_koru(self.gd, _gd)
        if self.b.odeme_id and not self.od.selection() and self.od.exists(str(self.b.odeme_id)):
            self.od.selection_set(str(self.b.odeme_id))
        if self.b.gider_id and not self.gd.selection() and self.gd.exists(str(self.b.gider_id)):
            self.gd.selection_set(str(self.b.gider_id))

    def _k(self, **ek):
        return kaynak_taksit(self.b.taksit_id, self.b.kredi_id, **ek)

    def _islem(self, islem):
        return islem_calistir(self, islem, self._k(), firma=self.b.firma)

    def _odeme(self):
        if self.nb.index("current") == 2 and self.gd.selection():
            return self._tablodan(self.gd)
        if self.od.selection():
            return self._tablodan(self.od)
        return self._islem("odemeler")

    def _tablodan(self, t):
        sec = t.selection()
        if not sec:
            return None
        if t is self.gd:
            oid, gid = self.giderler[sec[0]]
        else:
            oid, gid = int(sec[0]), None
        o = next(x for x in self.d["odemeler"] if x["odeme_id"] == oid)
        return islem_calistir(self, "odemeler", {"kredi_id": o["kredi_id"], "taksit_id": o["taksit_id"],
                                                 "odeme_id": oid, "gider_id": gid}, firma=self.b.firma)

    def _kredi(self):
        from banka_kredi_ui import KrediDetayPenceresi

        def _ac():
            KE.firma_kontrol(self.b)
            self.grab_release()
            w = KrediDetayPenceresi(self, self.b.kredi_id)
            w.lift()
            return w

        return _guvenli(self, _ac)


def belge_cubugu(win, k: dict | None, *, once=None, yenile=None, islemler=("odeme", "odemeler", "masraf", "ayrinti")):
    """Tek belge penceresine ortak kredi işlemlerini ekler."""
    if not k:
        return None
    try:
        firma = KE.firma_kimligi()
    except Exception:
        return None
    y = KE.yetkiler()
    if not y["okuma"]:
        return None
    cubuk = ttk.Frame(win, padding=(10, 4))
    cubuk.pack(side="bottom", fill="x", **({"after": once} if once is not None else {}))
    kaynak = dict(k)
    for i in islemler:
        b = ttk.Button(cubuk, text=ISLEM_AD[i],
                       command=lambda x=i: islem_calistir(win, x, dict(kaynak), firma=firma))
        b.pack(side="left", padx=(0, 4))
        if i == "odeme" and (not y["odeme"] or not (k.get("taksit_id") or k.get("kapsam") or k.get("hata"))):
            b.state(["disabled"])
    lbl = ttk.Label(cubuk, text="", foreground="#1e6b3a")
    lbl.pack(side="left", padx=6)

    def _olay(olay):
        if yenile is not None:
            yenile()
        if _canli(lbl):
            lbl.configure(text=olay.get("mesaj") or "")

    win.update_idletasks()
    gereken = cubuk.winfo_reqwidth() + 20
    try:
        g, y = (int(v) for v in win.geometry().split("+")[0].split("x"))
        if g < gereken:
            win.geometry(f"{min(gereken, win.winfo_screenwidth() - 40)}x{y}")
        mg, my = win.minsize()
        win.minsize(max(mg, min(gereken, win.winfo_screenwidth() - 40)), my)
    except (ValueError, tk.TclError):
        pass
    dinle(win, _olay, kredi_id=k.get("kredi_id"), ad="kredi_belge")
    win._kredi_cubuk = cubuk
    return cubuk


def kredi_silme_yonlendir(parent, k: dict | None) -> bool:
    """Kredi bağlantılı hareket/gider tek başına silinmez; bağlı ödemenin iptaline yönlenir.

    Kayıt kredi bağlantılıysa True döner ve çağıran kendi silme yolunu çalıştırmaz.
    """
    if not k:
        return False
    parent = ust_pencere(parent)
    if k.get("hata"):
        _hata_goster(parent, k)
        return True
    if len(k.get("odeme_idler") or []) > 1 or not k.get("odeme_id"):
        messagebox.showinfo("Kredi", "Bu kayıt kredi bağlantılıdır ve tek başına silinemez. "
                            "Bağlı kayıt açılacak.", parent=parent)
        islem_calistir(parent, "odemeler" if k.get("odeme_id") else "masraf", k)
        return True
    b = _guvenli(parent, lambda: _baglam(k, KE.firma_kimligi()))
    if b is None:
        return True
    if not KE.yetkiler()["iptal"]:
        messagebox.showwarning("Yetki", "Kredi ödemesini iptal etme yetkiniz yok.", parent=parent)
        return True
    o = KE.odeme_detay(b.odeme_id)
    if not o["gecerli"]:
        messagebox.showinfo("Kredi", f"{o['belge_no']} zaten iptal edilmiş.", parent=parent)
        return True
    if not messagebox.askyesno(
        "Kredi ödemesi",
        f"Bu kayıt {o['belge_no']} kredi ödemesine bağlıdır ve tek başına silinemez.\n"
        "Ödemenin tamamını iptal etmek ister misiniz?",
        parent=parent,
    ):
        return True
    if odeme_iptal_sor(parent, b, o["belge_no"]):
        bildir(b, parent=parent, mesaj=f"{o['belge_no']} iptal edildi.")
    return True


def odeme_iptal_sor(parent, b: KE.KrediBaglami, belge_no: str) -> bool:
    if not messagebox.askyesno(
        "Ödemeyi İptal Et",
        f"{belge_no} ödemesi, bağlı banka/kasa çıkışı ve gider fişleriyle birlikte iptal edilsin mi?",
        parent=parent,
    ):
        return False
    neden = simpledialog.askstring("İptal nedeni", "İptal nedeni:", parent=parent)
    if not (neden or "").strip():
        return False
    try:
        with KE.kayit_baglami(b):
            BankaKrediService.odeme_iptal(odeme_id=b.odeme_id, neden=neden)
    except Exception as hata:
        messagebox.showerror("İptal", str(hata), parent=parent)
        return False
    return True

