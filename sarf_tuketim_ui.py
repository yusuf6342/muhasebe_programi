"""Sarf Tüketim Fişleri listesi ve fiş formu."""

from __future__ import annotations

import tkinter as tk
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, simpledialog, ttk

from database import sarf_tuketim_service as srv
from database.access import maliyet_izinli, yetki_var
from database.models.sarf_tuketim import DURUM_ETIKET, DURUM_IPTAL, DURUM_ONAYLI, DURUM_TASLAK, KULLANIM_YERLERI
from sarf_tuketim_cikti import para, sayi
from satis_tema import ACIK_BG, ACIK_SARI, BEYAZ, CIZGI, IKINCIL, LACIVERT, SARI, font, stil_uygula, treeview_stil
from stok_arama_alani import AZAMI_STOK, MIN_HARF, StokAramaAlani
from stok_sayim_liste_ui import kompakt_ust, kucuk_buton

BASLIK = "SARF TÜKETİM FİŞİ"
IZGARA = "#C9CED6"


def _tarih_oku(metin: str, *, zorunlu: bool = True) -> date | None:
    m = (metin or "").strip()
    if not m and not zorunlu:
        return None
    try:
        return datetime.strptime(m, "%d.%m.%Y").date()
    except ValueError:
        raise ValueError(f"«{m}» geçerli bir tarih değil (GG.AA.YYYY).") from None


def _miktar_oku(metin: str) -> Decimal:
    m = (metin or "").strip().replace(" ", "")
    if "," in m:
        m = m.replace(".", "").replace(",", ".")
    try:
        v = Decimal(m)
    except InvalidOperation:
        raise ValueError(f"«{metin}» geçerli bir miktar değil.") from None
    if not v.is_finite() or v <= 0:
        raise ValueError("Tüketim miktarı sıfırdan büyük olmalı.")
    return v.quantize(Decimal("0.0001"))


def _yaz(e: ttk.Entry, deger) -> None:
    durum = str(e.cget("state"))
    e.configure(state="normal")
    e.delete(0, "end")
    e.insert(0, "" if deger is None else str(deger))
    e.configure(state=durum)


def _tablo(parent, kolonlar) -> ttk.Treeview:
    from treeview_excel_cizgi import tabloya_izgara_bagla

    t = ttk.Treeview(parent, columns=[k for k, *_ in kolonlar], show="headings", selectmode="browse")
    treeview_stil(t)
    for k, b, w, hiza, esnek in kolonlar:
        t.heading(k, text=b, anchor=hiza)
        t.column(k, width=w, minwidth=min(w, 60) if esnek else w, anchor=hiza, stretch=esnek)
    dikey = ttk.Scrollbar(parent, orient="vertical", command=t.yview)
    yatay = ttk.Scrollbar(parent, orient="horizontal", command=t.xview)
    t.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
    parent.rowconfigure(0, weight=1)
    parent.columnconfigure(0, weight=1)
    t.grid(row=0, column=0, sticky="nsew")
    dikey.grid(row=0, column=1, sticky="ns")
    yatay.grid(row=1, column=0, sticky="ew")
    tabloya_izgara_bagla(parent, t, renk=IZGARA)
    return t


def _depolar() -> dict[str, object]:
    from database.stok_service import StokService

    return {d.ad: d for d in StokService.depolar()}


# ====================================================================== liste
LISTE_KOLONLARI = (
    ("no", "Fiş No", 140, "w", False),
    ("tarih", "Tarih", 95, "w", False),
    ("saat", "İşlem Saati", 110, "w", False),
    ("depo", "Depo", 140, "w", False),
    ("yer", "Kullanım Yeri", 150, "w", False),
    ("toplam", "Toplam Maliyet", 130, "e", False),
    ("durum", "Durum", 80, "w", False),
    ("muhasebe", "Muhasebe Durumu", 170, "w", False),
    ("aciklama", "Açıklama", 240, "w", True),
)


def sarf_listesi_goster(app) -> tk.Frame:
    import stoklar_ui as su
    from database.islem_saati import saat_metni

    kok = kompakt_ust(app, "SARF TÜKETİM FİŞLERİ", "İşletmede tüketilen sarf malzemeleri",
                      lambda: su.stoklar_hub_goster(app))
    arac = tk.Frame(kok, bg=ACIK_BG)
    arac.pack(fill="x", padx=12, pady=(8, 4))
    filtre = tk.Frame(kok, bg=ACIK_BG)
    filtre.pack(fill="x", padx=12, pady=(0, 4))
    ozet = tk.Label(kok, text="", bg="#F3F6FA", fg=LACIVERT, font=font(10, "bold", app), anchor="w",
                    highlightbackground=CIZGI, highlightthickness=1, padx=10, pady=4)
    ozet.pack(side="bottom", fill="x", padx=12, pady=(2, 6))
    govde = tk.Frame(kok, bg=ACIK_BG)
    govde.pack(fill="both", expand=True, padx=12, pady=(0, 2))
    tablo = _tablo(govde, LISTE_KOLONLARI)
    tablo.tag_configure(DURUM_TASLAK, foreground="#6B4F00")
    tablo.tag_configure(DURUM_IPTAL, foreground="#98A2B3")

    depolar = _depolar()
    durumlar = {"Tümü": None, **{v: k for k, v in DURUM_ETIKET.items()}}

    def etiket(m):
        tk.Label(filtre, text=m, bg=ACIK_BG).pack(side="left", padx=(0, 4))

    etiket("Tarih:")
    bas_e = ttk.Entry(filtre, width=11)
    bas_e.pack(side="left")
    tk.Label(filtre, text="–", bg=ACIK_BG).pack(side="left", padx=2)
    bit_e = ttk.Entry(filtre, width=11)
    bit_e.pack(side="left", padx=(0, 10))
    etiket("Depo:")
    depo_cb = ttk.Combobox(filtre, values=["Tümü", *depolar], state="readonly", width=16)
    depo_cb.set("Tümü")
    depo_cb.pack(side="left", padx=(0, 10))
    etiket("Durum:")
    durum_cb = ttk.Combobox(filtre, values=list(durumlar), state="readonly", width=10)
    durum_cb.set("Tümü")
    durum_cb.pack(side="left", padx=(0, 10))
    etiket("Ara:")
    ara_e = ttk.Entry(filtre, width=22)
    ara_e.pack(side="left", padx=(0, 6))

    def yenile(_e=None):
        if not kok.winfo_exists():
            return
        try:
            depo = depolar.get(depo_cb.get())
            depo_id = depo.id if depo else None
            kayitlar = srv.listele(bas=_tarih_oku(bas_e.get(), zorunlu=False),
                                   bit=_tarih_oku(bit_e.get(), zorunlu=False), depo_id=depo_id,
                                   durum=durumlar.get(durum_cb.get()), metin=ara_e.get())
            stok = srv.sarf_stok_degeri(depo_id)
        except ValueError as hata:
            messagebox.showwarning(BASLIK, str(hata), parent=app)
            return
        from database.islem_siralama import kayitlari_sirala
        from islem_liste_sira_ui import gorunum_al, gorunum_ver

        gorunum = gorunum_al(tablo)
        tablo.delete(*tablo.get_children())
        onayli = Decimal("0")
        for r in kayitlari_sirala(kayitlar):
            toplam = para(r["toplam_maliyet"])
            if r["tahmini"] and r["toplam_maliyet"] is not None:
                toplam = f"~{toplam}"
            if r["durum"] == DURUM_ONAYLI and r["toplam_maliyet"] is not None:
                onayli += r["toplam_maliyet"]
            tablo.insert("", "end", iid=str(r["id"]), tags=(r["durum"],), values=(
                r["fis_no"], r["tarih"].strftime("%d.%m.%Y"), saat_metni(r["islem_saati"]), r["depo"],
                r["kullanim_yeri"], toplam, r["durum_etiket"], r["muhasebe"], r["aciklama"].replace("\n", " ")))
        gorunum_ver(tablo, gorunum)
        metin = f"{len(kayitlar)} fiş"
        if maliyet_izinli():
            metin += f"   ·   Onaylı tüketim: {para(onayli)}   ·   Kullanılmamış sarf stok değeri: {para(stok['deger'])}"
            if stok["eksik"]:
                metin += f" ({stok['eksik']} katmanın maliyeti bilinmiyor)"
        ozet.configure(text=metin)

    def yeni():
        SarfFisiPenceresi(app, yenile=yenile)

    def ac(_e=None):
        sec = tablo.selection()
        if sec:
            sarf_fisi_ac(app, int(sec[0]), yenile=yenile)

    yeni_b = kucuk_buton(arac, "Yeni Fiş", yeni, rol="yeni")
    yeni_b.pack(side="left")
    if not yetki_var("stok_duzenleme", "yeni_kayit"):
        yeni_b.configure(state="disabled")
    kucuk_buton(arac, "Yenile", yenile, rol="duzenle").pack(side="left", padx=6)
    if yetki_var("muhasebelestirme_ayar", "muhasebe_fis_duzenleme"):
        kucuk_buton(arac, "Hesap Ayarları", lambda: hesap_ayarlari_ac(app), rol="geri").pack(side="right")
    ttk.Button(filtre, text="Filtrele", command=yenile).pack(side="left")
    for w in (bas_e, bit_e, ara_e):
        w.bind("<Return>", yenile)
    for w in (depo_cb, durum_cb):
        w.bind("<<ComboboxSelected>>", yenile)
    tablo.bind("<Double-1>", ac)
    tablo.bind("<Return>", ac)
    kok.tablo = tablo
    kok.yenile = yenile
    yenile()
    return kok


# ====================================================================== hesap ayarları
def hesap_ayarlari_ac(parent) -> tk.Toplevel:
    mevcut = srv.hesap_ayarlari()
    pen = tk.Toplevel(parent)
    pen.title("Sarf Tüketim Hesap Ayarları")
    pen.configure(bg=BEYAZ)
    pen.transient(parent)
    ic = tk.Frame(pen, bg=BEYAZ, padx=16, pady=12)
    ic.pack(fill="both", expand=True)
    tk.Label(ic, text="Firma hesap planındaki alt hesap kodlarını girin. Alış faturaları malzemeyi hangi stok "
                      "hesabına yazıyorsa aynı hesabı seçin.", bg=BEYAZ, fg=IKINCIL, wraplength=460,
             justify="left").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
    alanlar = [(srv.AYAR_STOK, "Malzeme stok hesabı (alacak)"), (srv.AYAR_GIDER, "Sarf gider hesabı (borç)")]
    alanlar += [(srv.gider_anahtari(y), f"{y} gider hesabı (isteğe bağlı)") for y in KULLANIM_YERLERI]
    girisler = {}
    for i, (k, ad) in enumerate(alanlar, 1):
        tk.Label(ic, text=ad, bg=BEYAZ, anchor="w").grid(row=i, column=0, sticky="w", pady=3, padx=(0, 12))
        e = ttk.Entry(ic, width=22)
        e.insert(0, mevcut.get(k, ""))
        e.grid(row=i, column=1, sticky="ew", pady=3)
        girisler[k] = e

    def kaydet():
        try:
            srv.hesap_ayarlari_kaydet({k: e.get() for k, e in girisler.items()})
        except ValueError as hata:
            messagebox.showerror("Hesap Ayarları", str(hata), parent=pen)
            return
        pen.destroy()

    alt = tk.Frame(ic, bg=BEYAZ)
    alt.grid(row=len(alanlar) + 1, column=0, columnspan=2, sticky="e", pady=(12, 0))
    kucuk_buton(alt, "Kaydet", kaydet).pack(side="left", padx=4)
    kucuk_buton(alt, "Vazgeç", pen.destroy, rol="geri").pack(side="left")
    return pen


# ====================================================================== form
class MalzemeArama(StokAramaAlani):
    ILK_SONUC_SECILI = True

    def _sorgu(self, metin: str):
        if len((metin or "").strip()) < MIN_HARF:
            return []
        return srv.malzeme_ara(metin, AZAMI_STOK)


SATIR_KOLONLARI = (
    ("sira", "Sıra", 50, "e", False),
    ("kod", "Stok Kodu", 130, "w", False),
    ("ad", "Malzeme Adı", 300, "w", True),
    ("birim", "Birim", 70, "w", False),
    ("mevcut", "Mevcut", 100, "e", False),
    ("miktar", "Tüketim Miktarı", 125, "e", False),
    ("maliyet", "Birim Maliyeti", 120, "e", False),
    ("tutar", "Tutar", 120, "e", False),
    ("aciklama", "Satır Açıklaması", 220, "w", True),
)


def sarf_fisi_ac(parent, fis_id: int, *, belge_no: str = "", yenile=None) -> bool:
    try:
        fis = srv.getir(int(fis_id))
    except ValueError as hata:
        messagebox.showerror(BASLIK, str(hata), parent=parent)
        return False
    if belge_no and fis["fis_no"] != belge_no:
        messagebox.showerror(BASLIK, "Seçilen sarf tüketim fişi bulunamadı.", parent=parent)
        return False
    SarfFisiPenceresi(parent, fis=fis, yenile=yenile)
    return True


class SarfFisiPenceresi(tk.Toplevel):
    def __init__(self, parent, *, fis: dict | None = None, yenile=None):
        super().__init__(parent)
        self.title(BASLIK)
        self.configure(bg=ACIK_BG)
        stil_uygula(root=self)
        self._yenile_cb = yenile
        self.fis: dict | None = None
        self.satirlar: list[dict] = []
        self._secilen: dict | None = None
        self._mesgul = False
        self._kirli = False
        self._editor = None
        self._istek = uuid.uuid4().hex
        self.depolar = _depolar()
        self._kur()
        from ui_pencere import belge_penceresini_hazirla

        belge_penceresini_hazirla(self, min_genislik=960, min_yukseklik=560, varsayilan_genislik=1320,
                                  varsayilan_yukseklik=760, maximize=False)
        self.protocol("WM_DELETE_WINDOW", self.kapat)
        if fis:
            self._yukle(fis)
        else:
            self._bos()

    # ------------------------------------------------------------------ yerleşim
    def _kur(self):
        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(fill="x")
        tk.Label(ust, text=BASLIK, bg=LACIVERT, fg=BEYAZ, font=font(15, "bold", self)).pack(
            side="left", padx=(14, 12), pady=6)
        self.firma_lbl = tk.Label(ust, text="", bg=LACIVERT, fg=ACIK_SARI, font=font(10, root=self))
        self.firma_lbl.pack(side="left")
        self.durum_lbl = tk.Label(ust, text="", bg=SARI, fg=LACIVERT, font=font(10, "bold", self), padx=10, pady=2)
        self.durum_lbl.pack(side="right", padx=12)
        tk.Frame(self, bg=SARI, height=2).pack(fill="x")

        bas = tk.Frame(self, bg=BEYAZ, highlightbackground=CIZGI, highlightthickness=1, padx=12, pady=8)
        bas.pack(fill="x", padx=12, pady=(10, 6))
        for c in (1, 3, 5):
            bas.columnconfigure(c, weight=1, uniform="alan")

        def et(r, c, m):
            tk.Label(bas, text=m, bg=BEYAZ, fg=LACIVERT, font=font(10, "bold", self), anchor="w").grid(
                row=r, column=c, sticky="w", padx=(0 if c == 0 else 16, 8), pady=4)

        et(0, 0, "Fiş No")
        self.no_e = ttk.Entry(bas, state="readonly", width=18)
        self.no_e.grid(row=0, column=1, sticky="ew")
        et(0, 2, "Tarih")
        self.tarih_e = ttk.Entry(bas, width=14)
        self.tarih_e.grid(row=0, column=3, sticky="ew")
        et(0, 4, "Depo")
        self.depo_cb = ttk.Combobox(bas, values=list(self.depolar), state="readonly", width=18)
        self.depo_cb.grid(row=0, column=5, sticky="ew")
        et(1, 0, "Kullanım Yeri")
        self.yer_cb = ttk.Combobox(bas, values=list(KULLANIM_YERLERI), state="readonly", width=18)
        self.yer_cb.grid(row=1, column=1, sticky="ew")
        et(1, 2, "Genel Açıklama")
        self.aciklama_e = ttk.Entry(bas)
        self.aciklama_e.grid(row=1, column=3, columnspan=3, sticky="ew")
        self.depo_cb.bind("<<ComboboxSelected>>", self._depo_degisti)
        self.yer_cb.bind("<<ComboboxSelected>>", lambda _e: self._degisti())
        for e in (self.tarih_e, self.aciklama_e):
            e.bind("<KeyRelease>", lambda ev: self._degisti() if ev.char or ev.keysym in ("BackSpace", "Delete")
                   else None)
        for e in (self.tarih_e, self.depo_cb, self.yer_cb, self.aciklama_e):
            e.bind("<Return>", self._sonraki)
            e.bind("<KP_Enter>", self._sonraki)

        giris = tk.Frame(self, bg=ACIK_BG)
        giris.pack(fill="x", padx=12, pady=(2, 4))
        giris.columnconfigure(1, weight=3)
        giris.columnconfigure(7, weight=2)

        def g(c, m):
            tk.Label(giris, text=m, bg=ACIK_BG, fg=LACIVERT).grid(row=0, column=c, sticky="w", padx=(0 if not c else 8, 4))

        g(0, "Malzeme")
        self.malzeme_e = ttk.Entry(giris, width=28)
        self.malzeme_e.grid(row=0, column=1, sticky="ew")
        g(2, "Birim")
        self.birim_cb = ttk.Combobox(giris, state="disabled", width=8)
        self.birim_cb.grid(row=0, column=3)
        g(4, "Miktar")
        self.miktar_e = ttk.Entry(giris, width=10, justify="right")
        self.miktar_e.grid(row=0, column=5)
        g(6, "Açıklama")
        self.satir_ac_e = ttk.Entry(giris, width=16)
        self.satir_ac_e.grid(row=0, column=7, sticky="ew")
        self.ekle_b = kucuk_buton(giris, "Satır Ekle", self.satir_ekle, rol="yeni")
        self.ekle_b.grid(row=0, column=8, padx=(8, 4))
        self.sil_b = kucuk_buton(giris, "Satır Sil", self.satir_sil, rol="geri")
        self.sil_b.grid(row=0, column=9)
        self.arama = MalzemeArama(self, self.malzeme_e, on_secim=self._malzeme_secildi,
                                  secili_ad=lambda: self._secilen["metin"] if self._secilen else "")
        self.arama.on_temizle = self._malzeme_temizle
        self.arama.yok_mesaji = "Sarf malzeme bulunamadı"
        self.malzeme_e.bind("<F10>", lambda _e: self.malzeme_listesi())
        self.malzeme_e.bind("<Return>", self._malzeme_enter, add="+")
        for w in (self.miktar_e, self.satir_ac_e):
            w.bind("<Return>", self._giris_enter)
            w.bind("<KP_Enter>", self._giris_enter)
        self.birim_cb.bind("<Return>", lambda _e: (self.miktar_e.focus_set(), "break")[1])

        # Alt şeritler tablodan önce yerleşir; dar pencerede de görünür kalır.
        serit = tk.Frame(self, bg=BEYAZ, highlightbackground=CIZGI, highlightthickness=1, padx=10, pady=6)
        serit.pack(side="bottom", fill="x")
        self.dugmeler = {}
        for k, m, f, rol in (("yeni", "Yeni", self.yeni, "yeni"), ("kaydet", "Taslak Kaydet", self.kaydet, "kaydet"),
                             ("onayla", "Onayla", self.onayla, "duzenle"), ("yazdir", "Yazdır", self.yazdir, "yazdir"),
                             ("iptal", "İptal Et", self.iptal, "iptal"), ("kapat", "Kapat", self.kapat, "geri")):
            b = kucuk_buton(serit, m, f, rol=rol)
            b.pack(side="right" if k == "kapat" else "left", padx=3)
            self.dugmeler[k] = b

        alt = tk.Frame(self, bg=ACIK_BG)
        alt.pack(side="bottom", fill="x", padx=12, pady=6)
        toplam_k = tk.Frame(alt, bg=BEYAZ, highlightbackground=LACIVERT, highlightthickness=1, padx=12, pady=5)
        toplam_k.pack(side="right")
        self.toplam_ad = tk.Label(toplam_k, text="Toplam Tüketim Maliyeti", bg=BEYAZ, fg=LACIVERT,
                                  font=font(10, "bold", self))
        self.toplam_ad.pack(side="left", padx=(0, 16))
        self.toplam_lbl = tk.Label(toplam_k, text="0,00", bg=BEYAZ, fg=LACIVERT, font=font(14, "bold", self),
                                   anchor="e", width=14)
        self.toplam_lbl.pack(side="left")
        self.bilgi_lbl = tk.Label(alt, text="", bg=ACIK_BG, fg=IKINCIL, font=font(9, root=self), anchor="w",
                                  justify="left")
        self.bilgi_lbl.pack(side="left", fill="x", expand=True)

        govde = tk.Frame(self, bg=ACIK_BG)
        govde.pack(fill="both", expand=True, padx=12)
        self.tablo = _tablo(govde, SATIR_KOLONLARI)
        self.tablo.tag_configure("uyari", foreground="#B42318")
        self.tablo.bind("<Double-1>", self._cift_tik)
        self.tablo.bind("<Return>", self._tablo_enter)
        self.tablo.bind("<Delete>", lambda _e: self.satir_sil())
        self.tablo.bind("<F2>", self._tablo_enter)

    # ------------------------------------------------------------------ durum
    @property
    def duzenlenebilir(self) -> bool:
        durum = self.fis["durum"] if self.fis else DURUM_TASLAK
        return durum == DURUM_TASLAK and yetki_var("stok_duzenleme", "yeni_kayit", "onay")

    def _degisti(self):
        self._kirli = True

    def _depo_id(self) -> int:
        d = self.depolar.get(self.depo_cb.get())
        if d is None:
            raise ValueError("Depo seçin.")
        return int(d.id)

    def _durum_uygula(self):
        f = self.fis
        durum = f["durum"] if f else DURUM_TASLAK
        duz = self.duzenlenebilir
        from database.session_manager import oturum

        firma = (f or {}).get("firma") or oturum.firma_unvan or oturum.firma_kodu or ""
        if f and f.get("sube"):
            firma = f"{firma} · {f['sube']}"
        self.firma_lbl.configure(text=firma)
        renk = {DURUM_TASLAK: (SARI, LACIVERT), DURUM_ONAYLI: ("#D1FADF", "#05603A"),
                DURUM_IPTAL: ("#FEE4E2", "#B42318")}[durum]
        self.durum_lbl.configure(text=DURUM_ETIKET[durum] if f else "Yeni", bg=renk[0], fg=renk[1])
        for e in (self.tarih_e, self.aciklama_e, self.malzeme_e, self.miktar_e, self.satir_ac_e):
            e.configure(state="normal" if duz else "disabled")
        for c in (self.depo_cb, self.yer_cb):
            c.configure(state="readonly" if duz else "disabled")
        self.birim_cb.configure(state="readonly" if duz and self._secilen and len(self._secilen["birimler"]) > 1
                                else "disabled")
        self.ekle_b.configure(state="normal" if duz else "disabled")
        self.sil_b.configure(state="normal" if duz else "disabled")
        aktif = {
            "yeni": yetki_var("stok_duzenleme", "yeni_kayit"),
            "kaydet": duz and yetki_var("stok_duzenleme", "yeni_kayit"),
            "onayla": duz and yetki_var("stok_duzenleme", "onay"),
            "yazdir": f is not None,
            "iptal": f is not None and durum != DURUM_IPTAL and yetki_var("stok_duzenleme", "iptal"),
            "kapat": True,
        }
        for k, b in self.dugmeler.items():
            b.configure(state="normal" if aktif[k] else "disabled")

    def _bos(self):
        from database.islem_saati import bugun_istanbul

        self._editor_kapat()
        self.fis = None
        self.satirlar = []
        self._istek = uuid.uuid4().hex
        bugun = bugun_istanbul()
        _yaz(self.no_e, srv.numara_onizleme(bugun))
        _yaz(self.tarih_e, bugun.strftime("%d.%m.%Y"))
        varsayilan = next((a for a, d in self.depolar.items() if getattr(d, "varsayilan", False)),
                          next(iter(self.depolar), ""))
        self.depo_cb.configure(values=list(self.depolar))
        self.depo_cb.set(varsayilan)
        self.yer_cb.set(KULLANIM_YERLERI[0])
        _yaz(self.aciklama_e, "")
        self._girisi_temizle()
        self._durum_uygula()
        self._tabloyu_yaz()
        self._kirli = False
        self.malzeme_e.focus_set()

    def _yukle(self, fis: dict):
        self._editor_kapat()
        self.fis = fis
        self.satirlar = [dict(s) for s in fis["satirlar"]]
        _yaz(self.no_e, fis["fis_no"])
        _yaz(self.tarih_e, fis["fis_tarihi"].strftime("%d.%m.%Y"))
        if fis["depo"] not in self.depolar:
            self.depo_cb.configure(values=[*self.depolar, fis["depo"]])
        self.depo_cb.set(fis["depo"])
        self.yer_cb.set(fis["kullanim_yeri"])
        _yaz(self.aciklama_e, fis["aciklama"])
        self._girisi_temizle()
        self._durum_uygula()
        if fis["durum"] == DURUM_TASLAK:
            self._hesapla()
        else:
            self._tabloyu_yaz()
        self._kirli = False

    # ------------------------------------------------------------------ satır girişi
    def _sonraki(self, e):
        e.widget.tk_focusNext().focus_set()
        return "break"

    def _girisi_temizle(self):
        self._malzeme_temizle()
        _yaz(self.malzeme_e, "")
        _yaz(self.miktar_e, "")
        _yaz(self.satir_ac_e, "")
        self.arama._yedek_kayit = None
        self.arama.kapat()

    def _malzeme_temizle(self):
        self._secilen = None
        self.birim_cb.set("")
        self.birim_cb.configure(values=(), state="disabled")

    def _malzeme_secildi(self, kayit):
        self._malzeme_bagla(int(kayit.id))

    def _malzeme_bagla(self, stok_id: int):
        try:
            b = srv.malzeme_bilgisi(stok_id, self._depo_id())
        except ValueError as hata:
            messagebox.showwarning(BASLIK, str(hata), parent=self)
            return
        b["metin"] = f"{b['stok_kodu']} — {b['stok_adi']}"
        self._secilen = b
        _yaz(self.malzeme_e, b["metin"])
        self.birim_cb.configure(values=b["birimler"], state="readonly" if len(b["birimler"]) > 1 else "disabled")
        self.birim_cb.set(b["birim"])
        self.bilgi_lbl.configure(text=f"{b['stok_adi']}: depoda {sayi(b['mevcut'])} {b['birim']} mevcut.", fg=IKINCIL)
        self.miktar_e.focus_set()
        self.miktar_e.select_range(0, "end")

    def malzeme_listesi(self):
        if not self.duzenlenebilir:
            return "break"
        from urun_sec_ui import UrunSecDialog

        self.arama.kapat()
        UrunSecDialog(self, query="" if self._secilen else self.malzeme_e.get(), depo_ad=self.depo_cb.get(),
                      ek_kosullar=srv.secim_kosullari(), on_select=lambda d: self._malzeme_bagla(int(d[7])))
        return "break"

    def _malzeme_enter(self, _e=None):
        if self._secilen and self.malzeme_e.get() == self._secilen["metin"]:
            self.miktar_e.focus_set()
        elif not self.malzeme_e.get().strip():
            self.malzeme_listesi()
        return "break"

    def _giris_enter(self, _e=None):
        self.satir_ekle()
        return "break"

    def satir_ekle(self):
        if not self.duzenlenebilir:
            return
        if not self._secilen:
            if self.malzeme_e.get().strip():
                self.arama.ara(self.malzeme_e.get().strip())
                self.malzeme_e.focus_set()
            else:
                self.malzeme_listesi()
            return
        try:
            miktar = _miktar_oku(self.miktar_e.get())
        except ValueError as hata:
            messagebox.showwarning(BASLIK, str(hata), parent=self)
            self.miktar_e.focus_set()
            return
        s = self._secilen
        self.satirlar.append({"stok_id": s["stok_id"], "stok_kodu": s["stok_kodu"], "stok_adi": s["stok_adi"],
                              "birim": self.birim_cb.get() or s["birim"], "birimler": s["birimler"],
                              "miktar": miktar, "aciklama": self.satir_ac_e.get().strip()})
        self._degisti()
        self._girisi_temizle()
        self._hesapla(sec=len(self.satirlar) - 1)
        self.malzeme_e.focus_set()

    def satir_sil(self):
        if not self.duzenlenebilir:
            return
        sec = self.tablo.selection()
        if not sec:
            return
        self._editor_kapat()
        i = int(sec[0])
        del self.satirlar[i]
        self._degisti()
        self._hesapla(sec=min(i, len(self.satirlar) - 1))

    def _depo_degisti(self, _e=None):
        self._degisti()
        if self._secilen:
            self._malzeme_bagla(self._secilen["stok_id"])
        self._hesapla()

    # ------------------------------------------------------------------ hesap ve tablo
    def _veri_satirlari(self):
        return [{"stok_id": s["stok_id"], "birim": s["birim"], "miktar": s["miktar"], "aciklama": s["aciklama"]}
                for s in self.satirlar]

    def _hesapla(self, sec: int | None = None):
        self._onizleme = None
        if self.satirlar:
            try:
                o = srv.onizle(self._depo_id(), self._veri_satirlari())
            except ValueError as hata:
                self._tabloyu_yaz(sec)
                self.bilgi_lbl.configure(text=str(hata), fg="#B42318")
                return
            self._onizleme = o
            for s, r in zip(self.satirlar, o["satirlar"]):
                s.update(r)
        self._tabloyu_yaz(sec)

    def _tabloyu_yaz(self, sec: int | None = None):
        if sec is None and self.tablo.selection():
            sec = int(self.tablo.selection()[0])
        self.tablo.delete(*self.tablo.get_children())
        taslak = self.fis is None or self.fis["durum"] == DURUM_TASLAK
        uyari = ""
        for i, s in enumerate(self.satirlar):
            sorun = taslak and (s.get("eksik") or s.get("maliyet_yok"))
            if sorun and not uyari:
                uyari = (f"{i + 1}. satır: {s['stok_adi']} için stok yetersiz." if s.get("eksik")
                         else f"{i + 1}. satır: {s['stok_adi']} maliyeti bilinmiyor.")
            self.tablo.insert("", "end", iid=str(i), tags=("uyari",) if sorun else (), values=(
                i + 1, s["stok_kodu"], s["stok_adi"], s["birim"], sayi(s.get("mevcut")), sayi(s["miktar"]),
                sayi(s.get("birim_maliyet"), 2), para(s.get("tutar")), s.get("aciklama") or ""))
        if sec is not None and 0 <= sec < len(self.satirlar):
            self.tablo.selection_set(str(sec))
            self.tablo.see(str(sec))
        if taslak:
            o = getattr(self, "_onizleme", None) if self.satirlar else {"toplam": Decimal("0")}
            toplam = o["toplam"] if o else None
            self.toplam_ad.configure(text="Toplam Tüketim Maliyeti (tahmini)")
            bilgi = uyari or (f"{len(self.satirlar)} satır · Taslak stok ve muhasebe kaydı oluşturmaz."
                              if self.satirlar else "Malzemeyi ad, kod veya barkodla arayın (F10: liste).")
        else:
            toplam = self.fis["toplam_maliyet"]
            self.toplam_ad.configure(text="Toplam Tüketim Maliyeti" + (" (tahmini)" if self.fis["tahmini"] else ""))
            if self.fis["durum"] == DURUM_IPTAL:
                bilgi = f"İptal edildi: {self.fis['iptal_nedeni']}"
            else:
                bilgi = f"{len(self.satirlar)} satır · Onaylayan: {self.fis['onaylayan'] or '—'} · " \
                        f"Muhasebe: {self.fis['muhasebe']}"
        self.toplam_lbl.configure(text=para(toplam))
        self.bilgi_lbl.configure(text=bilgi, fg="#B42318" if uyari else IKINCIL)

    # ------------------------------------------------------------------ hücre düzenleme
    def _cift_tik(self, e):
        iid = self.tablo.identify_row(e.y)
        kol = self.tablo.identify_column(e.x)
        if not iid or not kol:
            return
        ad = SATIR_KOLONLARI[int(kol[1:]) - 1][0]
        self._hucre_ac(int(iid), ad if ad in ("miktar", "aciklama", "birim") else "miktar")

    def _tablo_enter(self, _e=None):
        sec = self.tablo.selection()
        if sec:
            self._hucre_ac(int(sec[0]), "miktar")
        return "break"

    def _hucre_ac(self, i: int, alan: str):
        if not self.duzenlenebilir:
            return
        self._editor_kapat()
        s = self.satirlar[i]
        if alan == "birim" and len(s.get("birimler") or []) < 2:
            alan = "miktar"
        self.tablo.see(str(i))
        self.update_idletasks()
        kutu = self.tablo.bbox(str(i), alan)
        if not kutu:
            return
        x, y, w, h = kutu
        if alan == "birim":
            ed = ttk.Combobox(self.tablo, values=s["birimler"], state="readonly")
            ed.set(s["birim"])
            ed.bind("<<ComboboxSelected>>", lambda _e: self._hucre_bitir())
        else:
            ed = ttk.Entry(self.tablo, justify="right" if alan == "miktar" else "left")
            ed.insert(0, sayi(s["miktar"]) if alan == "miktar" else s.get("aciklama") or "")
            ed.select_range(0, "end")
        ed.place(x=x, y=y, width=w, height=h)
        ed.focus_set()
        self._editor = (ed, i, alan)
        ed.bind("<Return>", lambda _e: self._hucre_bitir())
        ed.bind("<KP_Enter>", lambda _e: self._hucre_bitir())
        ed.bind("<Tab>", lambda _e: self._hucre_bitir(ileri=True))
        ed.bind("<Escape>", lambda _e: (self._editor_kapat(), self.tablo.focus_set(), "break")[2])
        if alan != "birim":
            ed.bind("<FocusOut>", lambda _e, ed=ed: self._hucre_bitir(odak=False)
                    if self._editor and self._editor[0] is ed else None)

    def _editor_kapat(self):
        if self._editor:
            ed = self._editor[0]
            self._editor = None
            ed.destroy()

    def _hucre_bitir(self, ileri: bool = False, odak: bool = True):
        if not self._editor:
            return "break"
        ed, i, alan = self._editor
        deger = ed.get()
        s = self.satirlar[i]
        try:
            yeni = _miktar_oku(deger) if alan == "miktar" else deger.strip()
        except ValueError as hata:
            self._editor_kapat()
            messagebox.showwarning(BASLIK, str(hata), parent=self)
            return "break"
        self._editor_kapat()
        if s.get(alan) != yeni:
            s[alan] = yeni
            self._degisti()
            self._hesapla(sec=i)
        if ileri and alan == "miktar":
            self._hucre_ac(i, "aciklama")
        elif ileri and i + 1 < len(self.satirlar):
            self.tablo.selection_set(str(i + 1))
            self._hucre_ac(i + 1, "miktar")
        elif odak:
            self.tablo.focus_set()
        return "break"

    # ------------------------------------------------------------------ işlemler
    def _veriler(self) -> dict:
        return {"fis_tarihi": _tarih_oku(self.tarih_e.get()), "depo_id": self._depo_id(),
                "kullanim_yeri": self.yer_cb.get(), "aciklama": self.aciklama_e.get(), "istek_anahtari": self._istek}

    def _bekleyen_giris(self) -> bool:
        self._hucre_bitir(odak=False)
        if self._secilen and self.miktar_e.get().strip():
            n = len(self.satirlar)
            self.satir_ekle()
            return len(self.satirlar) > n
        return True

    def _calistir(self, fn):
        if self._mesgul:
            return
        self._mesgul = True
        try:
            fn()
        except srv.SarfDurumHatasi as hata:
            messagebox.showwarning(BASLIK, str(hata), parent=self)
            if self.fis:
                self._yukle(srv.getir(self.fis["id"]))
            self._listeyi_yenile()
        except ValueError as hata:
            messagebox.showerror(BASLIK, str(hata), parent=self)
        finally:
            self._mesgul = False

    def _listeyi_yenile(self):
        if self._yenile_cb:
            try:
                self._yenile_cb()
            except tk.TclError:
                pass

    def _kaydet(self):
        if not self._bekleyen_giris():
            return
        fid = srv.taslak_kaydet(self._veriler(), self._veri_satirlari(), self.fis["id"] if self.fis else None,
                                surum=self.fis["surum"] if self.fis else None)
        self._yukle(srv.getir(fid))
        self._listeyi_yenile()
        self.bilgi_lbl.configure(text=f"{self.fis['fis_no']} taslak olarak kaydedildi.")

    def kaydet(self):
        self._calistir(self._kaydet)

    def _onayla(self):
        if not self._bekleyen_giris():
            return
        veriler = self._veriler()
        if not self.satirlar:
            raise ValueError("En az bir malzeme satırı ekleyin.")
        self._hesapla()
        o = self._onizleme
        if o is None:
            raise ValueError(self.bilgi_lbl.cget("text"))
        for i, (s, r) in enumerate(zip(self.satirlar, o["satirlar"]), 1):
            if r["eksik"]:
                raise ValueError(f"{i}. satır: {s['stok_adi']} için stok yetersiz. "
                                 f"Eksik: {sayi(r['eksik'])} {s['birim']}")
            if r["maliyet_yok"]:
                raise ValueError(f"{i}. satır: {s['stok_adi']} maliyeti bilinmiyor.")
        no = self.fis["fis_no"] if self.fis else srv.numara_onizleme(veriler["fis_tarihi"])
        if not messagebox.askyesno(BASLIK, f"Fiş No: {no}\nSatır sayısı: {len(self.satirlar)}\n"
                                           f"Toplam maliyet: {para(o['toplam'])}\n\nFiş onaylansın mı?", parent=self):
            return
        fid = srv.onayla(self.fis["id"] if self.fis else None, veriler=veriler, satirlar=self._veri_satirlari(),
                         surum=self.fis["surum"] if self.fis else None)
        self._yukle(srv.getir(fid))
        self._listeyi_yenile()

    def onayla(self):
        self._calistir(self._onayla)

    def _iptal(self):
        if not self.fis:
            return
        neden = simpledialog.askstring(BASLIK, f"{self.fis['fis_no']} iptal nedeni:", parent=self)
        if neden is None:
            return
        srv.iptal(self.fis["id"], neden, surum=self.fis["surum"])
        self._yukle(srv.getir(self.fis["id"]))
        self._listeyi_yenile()

    def iptal(self):
        self._calistir(self._iptal)

    def yazdir(self):
        if not self.fis:
            return
        self._hucre_bitir(odak=False)
        if self._kirli:
            if not messagebox.askyesno(BASLIK, "Yazdırmadan önce değişiklikler taslak olarak kaydedilsin mi?",
                                       parent=self):
                return
            self.kaydet()
            if self._kirli:
                return
        from sarf_tuketim_cikti import onizle

        try:
            onizle(self, srv.getir(self.fis["id"]))
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Yazdır", str(hata), parent=self)

    def _birakabilir(self) -> bool:
        self._hucre_bitir(odak=False)
        if not (self._kirli and self.duzenlenebilir):
            return True
        return messagebox.askyesno(BASLIK, "Kaydedilmemiş değişiklikler var. Vazgeçilsin mi?", parent=self)

    def yeni(self):
        if self._birakabilir():
            self._bos()

    def kapat(self):
        if self._birakabilir():
            self.arama.kapat()
            self.destroy()
