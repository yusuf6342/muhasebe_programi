"""Finans raporları: kredi kartı ekstre ve kredi taksit ödeme görünümü."""

from __future__ import annotations

import threading
from datetime import date, datetime
from decimal import Decimal
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

from database.access import yetki_var
from database.finans_ekstre_kredi_rapor_service import (
    DURUM_BORC_YOK,
    DURUM_KISMEN,
    DURUM_KONTROL,
    DURUM_ODENDI,
    DURUM_ODENMEDI,
    DURUM_SECENEKLERI,
    TARIH_KESIM,
    TARIH_ODEME,
    TARIH_VADE,
    VERI_YOK,
    FinansEkstreKrediRaporService,
    ay_araligi,
    para_yazi,
    tarih_oku,
    tarih_yazi,
)
from database.islem_saati import bugun_istanbul
from database.session_manager import oturum
from liste_filtre_ui import (
    filtre_ozet_aciklama,
    satir_kolon_filtre_uygun,
    treeview_filtre_bagla,
)
from ui_takvim import rapor_takvim_bagla

_NAVY = "#0b1f3a"
_YELLOW = "#e8b923"
_BG = "#eef1f5"
_PANEL = "#ffffff"
_TEAL = "#0f766e"

KK_KOLONLAR = (
    ("banka", "Banka", 110, "metin"),
    ("kart", "Kart", 150, "metin"),
    ("donem", "Ekstre Dönemi", 150, "metin"),
    ("son_odeme_tarihi", "Son Ödeme", 95, "tarih"),
    ("ekstre_borcu", "Ekstre Borcu", 100, "sayi"),
    ("toplam_odenen", "Toplam Ödenen", 110, "sayi"),
    ("kalan", "Kalan Borç", 100, "sayi"),
    ("odeme_durumu", "Durum", 150, "metin"),
    ("sirket_sahis", "Şirket/Şahıs", 90, "metin"),
    ("kesim_tarihi", "Kesim Tarihi", 95, "tarih"),
    ("para_birimi", "PB", 50, "metin"),
    ("aralikta_odenen", "Aralıkta Ödenen", 110, "sayi"),
    ("mahsup", "Mahsup/İade", 95, "sayi"),
    ("gecikme", "Gecikmişlik", 90, "metin"),
    ("son_fiili_odeme", "Son Fiili Ödeme", 110, "tarih"),
    ("odeme_hesabi", "Ödeme Hesabı", 120, "metin"),
    ("odeme_yontemi", "Yöntem", 90, "metin"),
    ("belge", "Kaynak Belge", 120, "metin"),
)

KREDI_KOLONLAR = (
    ("banka", "Banka", 110, "metin"),
    ("kredi", "Kredi", 160, "metin"),
    ("taksit_no", "Taksit No", 70, "sayi"),
    ("vade_tarihi", "Vade", 95, "tarih"),
    ("plan_tutar", "Taksit Tutarı", 100, "sayi"),
    ("toplam_odenen", "Toplam Ödenen", 110, "sayi"),
    ("kalan", "Kalan Borç", 100, "sayi"),
    ("odeme_durumu", "Durum", 150, "metin"),
    ("hesap", "Hesap", 120, "metin"),
    ("para_birimi", "PB", 50, "metin"),
    ("anapara", "Anapara", 90, "sayi"),
    ("faiz", "Faiz", 80, "sayi"),
    ("vergi", "Vergi", 80, "sayi"),
    ("masraf", "Masraf", 80, "sayi"),
    ("aralikta_odenen", "Aralıkta Ödenen", 110, "sayi"),
    ("mahsup", "Diğer Kapama", 95, "sayi"),
    ("gecikme", "Gecikmişlik", 90, "metin"),
    ("son_fiili_odeme", "Son Fiili Ödeme", 110, "tarih"),
    ("odeme_hesabi", "Ödeme Hesabı", 120, "metin"),
    ("odeme_yontemi", "Yöntem", 90, "metin"),
    ("belge", "Kaynak Belge", 120, "metin"),
)

_TARIH_ETIKET = {
    TARIH_VADE: "Vade / Son Ödeme Tarihi",
    TARIH_ODEME: "Fiili Ödeme Tarihi",
    TARIH_KESIM: "Ekstre Kesim Tarihi",
}

_OP_ETIKET = {
    "baslar": "İle Başlar",
    "esit": "Eşittir",
    "esit_degil": "Eşit Değildir",
    "buyuk": "Büyüktür",
    "buyuk_esit": "Büyük veya Eşittir",
    "kucuk": "Küçüktür",
    "kucuk_esit": "Küçük veya Eşittir",
    "bos": "Boş",
    "bos_degil": "Dolu",
}

_OP_TARIH = {
    **_OP_ETIKET,
    "esit": "Belirli Gün",
    "kucuk": "Önce",
    "buyuk": "Sonra",
    "arasinda": "Arasında",
}


def _yetki() -> bool:
    return (
        yetki_var("odeme_durumu_goruntuleme")
        or yetki_var("finans_goruntuleme")
        or yetki_var("banka_kredi_rapor")
    )


def _hucre(satir: dict, anahtar: str, tip: str) -> str:
    deger = satir.get(anahtar)
    if anahtar in ("anapara", "faiz", "vergi", "masraf") and deger is None:
        return VERI_YOK
    if deger is None and tip in ("sayi", "tarih"):
        return "—"
    if tip == "tarih":
        return tarih_yazi(deger)
    if tip == "sayi":
        if isinstance(deger, int) and anahtar == "taksit_no":
            return str(deger)
        return para_yazi(deger)
    if isinstance(deger, bool):
        return "Evet" if deger else "Hayır"
    return "" if deger is None else str(deger)


def _pb_yazi(toplam) -> str:
    return FinansEkstreKrediRaporService.pb_ozet_yazi(toplam)


def kk_ekstre_odeme_raporu_goster(app, geri_fn=None):
    _rapor_goster(app, tur="kk", geri_fn=geri_fn)


def kredi_taksit_odeme_raporu_goster(app, geri_fn=None):
    _rapor_goster(app, tur="kredi", geri_fn=geri_fn)


def _rapor_goster(app, *, tur: str, geri_fn=None):
    if not _yetki():
        messagebox.showerror("Yetki", "Bu finans raporunu görüntüleme yetkiniz yok.")
        return
    app._icerigi_temizle()
    try:
        from finans_ui import _finans_menu_isaretle

        _finans_menu_isaretle(app)
    except Exception:
        pass

    kolonlar = KK_KOLONLAR if tur == "kk" else KREDI_KOLONLAR
    ekran = "kk_ekstre_odeme_raporu" if tur == "kk" else "kredi_taksit_odeme_raporu"
    baslik = (
        "Kredi Kartı Ekstre ve Ödeme Raporu"
        if tur == "kk"
        else "Kredi Taksit ve Ödeme Raporu"
    )
    aciklama = (
        "Ödenmiş, kısmen ödenmiş ve ödenecek ekstreler birlikte listelenir. "
        "Fiili ödeme tarihi yalnız o aralıkta gerçek ödemesi olan ekstreleri getirir."
        if tur == "kk"
        else "Devam eden kredilerin ödenmiş, kısmi ve gelecek taksitleri birlikte listelenir. "
        "Fiili ödeme tarihi yalnız o aralıkta gerçek ödemesi olan taksitleri getirir."
    )

    bugun = bugun_istanbul()
    bas0, bit0 = ay_araligi(bugun)
    state = {
        "istek": 0,
        "yukleniyor": False,
        "sonuc": None,
        "uygulanan": None,
        "satirlar": [],
        "filtre": {},
        "sira": None,
        "ters": False,
        "secili_kaynak": None,
        "eski": False,
        "firma": getattr(oturum, "company_id", None),
        "grup": False,
    }

    kok = tk.Frame(app.icerik, bg=_BG)
    kok.pack(fill="both", expand=True)

    ust = tk.Frame(kok, bg=_NAVY)
    ust.pack(fill="x")
    tk.Label(
        ust, text=baslik, bg=_NAVY, fg="white", font=("Segoe UI", 13, "bold")
    ).pack(side="left", padx=10, pady=8)
    if geri_fn:
        ttk.Button(ust, text="← Finans Raporları", command=geri_fn).pack(side="right", padx=8, pady=6)

    tk.Label(
        kok, text=aciklama, bg=_BG, fg=_NAVY, font=("Segoe UI", 9), wraplength=1100, justify="left"
    ).pack(anchor="w", padx=10, pady=(6, 2))

    filtre = tk.Frame(kok, bg=_PANEL, highlightbackground="#d0d7de", highlightthickness=1)
    filtre.pack(fill="x", padx=8, pady=4)

    r1 = tk.Frame(filtre, bg=_PANEL)
    r1.pack(fill="x", padx=6, pady=(6, 2))
    tk.Label(r1, text="Tarih Türü", bg=_PANEL).pack(side="left")
    tarih_turu = ttk.Combobox(r1, state="readonly", width=26)
    tarih_secenek = [_TARIH_ETIKET[TARIH_VADE], _TARIH_ETIKET[TARIH_ODEME]]
    if tur == "kk":
        tarih_secenek.append(_TARIH_ETIKET[TARIH_KESIM])
    tarih_turu["values"] = tarih_secenek
    tarih_turu.set(_TARIH_ETIKET[TARIH_VADE])
    tarih_turu.pack(side="left", padx=(4, 10))

    def _tarih_alan(parent, etiket, deger):
        tk.Label(parent, text=etiket, bg=_PANEL).pack(side="left")
        fr = tk.Frame(parent, bg=_PANEL)
        fr.pack(side="left", padx=(4, 8))
        ent = ttk.Entry(fr, width=12)
        ent.pack(side="left")
        ent.insert(0, deger)
        rapor_takvim_bagla(fr, ent, on_select=lambda *a: _kirli(*a))
        return ent

    bas_ent = _tarih_alan(r1, "Başlangıç", tarih_yazi(bas0))
    bit_ent = _tarih_alan(r1, "Bitiş", tarih_yazi(bit0))
    getir_btn = tk.Button(
        r1, text="Raporu Getir", bg=_YELLOW, fg=_NAVY, relief="flat",
        font=("Segoe UI", 9, "bold"), command=lambda: _sorgula(False),
    )
    getir_btn.pack(side="left", padx=4)

    r2 = tk.Frame(filtre, bg=_PANEL)
    r2.pack(fill="x", padx=6, pady=(2, 6))
    tk.Label(r2, text="Banka", bg=_PANEL).pack(side="left")
    banka_cb = ttk.Combobox(r2, state="readonly", width=18, values=["Tümü"])
    banka_cb.set("Tümü")
    banka_cb.pack(side="left", padx=(4, 8))
    ikinci_etiket = "Kart" if tur == "kk" else "Kredi"
    tk.Label(r2, text=ikinci_etiket, bg=_PANEL).pack(side="left")
    ikinci_cb = ttk.Combobox(r2, state="readonly", width=24, values=["Tümü"])
    ikinci_cb.set("Tümü")
    ikinci_cb.pack(side="left", padx=(4, 8))
    tk.Label(r2, text="Ödeme Durumu", bg=_PANEL).pack(side="left")
    durum_cb = ttk.Combobox(r2, state="readonly", width=26, values=list(DURUM_SECENEKLERI))
    durum_cb.set("Tümü")
    durum_cb.pack(side="left", padx=(4, 8))
    tk.Label(r2, text="Gecikmişlik", bg=_PANEL).pack(side="left")
    gec_cb = ttk.Combobox(r2, state="readonly", width=14, values=["Tümü", "Gecikmiş", "Gecikmemiş"])
    gec_cb.set("Tümü")
    gec_cb.pack(side="left", padx=(4, 8))
    ttk.Button(r2, text="Yenile", command=lambda: _sorgula(True)).pack(side="left", padx=3)
    ttk.Button(r2, text="Tüm Filtreleri Temizle", command=lambda: _temizle()).pack(side="left", padx=3)
    ttk.Button(r2, text="Kolon Ayarları", command=lambda: _kolon_ayar()).pack(side="left", padx=3)
    ttk.Button(r2, text="Excel", command=lambda: _excel()).pack(side="left", padx=3)
    ttk.Button(r2, text="Yazdır", command=lambda: _yazdir()).pack(side="left", padx=3)
    ttk.Button(r2, text="Kaynak Belgeyi Aç", command=lambda: _kaynak_ac()).pack(side="left", padx=3)
    if tur == "kredi":
        grup_var = tk.BooleanVar(value=False)

        def _grup_degisti():
            state["grup"] = bool(grup_var.get())
            _ciz()

        ttk.Checkbutton(r2, text="Krediye göre grupla", variable=grup_var, command=_grup_degisti).pack(
            side="left", padx=6
        )

    durum_lbl = tk.Label(kok, text="", bg=_BG, fg="#8a5a00", font=("Segoe UI", 9))
    durum_lbl.pack(anchor="w", padx=10)

    ozet_fr = tk.Frame(kok, bg=_BG)
    ozet_fr.pack(fill="x", padx=8, pady=2)
    ozet_lbl = tk.Label(
        ozet_fr, text="", bg="#fff8e1", fg=_NAVY, font=("Segoe UI", 9, "bold"),
        justify="left", anchor="w", padx=8, pady=6,
    )
    ozet_lbl.pack(fill="x")

    bilgi_lbl = tk.Label(kok, text="", bg=_BG, fg="#334155", font=("Segoe UI", 8), justify="left", anchor="w")
    bilgi_lbl.pack(fill="x", padx=10)

    tablo_fr = tk.Frame(kok, bg=_PANEL)
    tablo_fr.pack(fill="both", expand=True, padx=8, pady=4)
    kolon_idler = [k for k, *_ in kolonlar]
    basliklar = {k: b for k, b, *_ in kolonlar}
    tipler = {k: t for k, _b, _w, t in kolonlar}
    tree = ttk.Treeview(tablo_fr, columns=kolon_idler, show="headings", selectmode="browse")
    ys = ttk.Scrollbar(tablo_fr, orient="vertical", command=tree.yview)
    xs = ttk.Scrollbar(tablo_fr, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
    tree.grid(row=0, column=0, sticky="nsew")
    ys.grid(row=0, column=1, sticky="ns")
    xs.grid(row=1, column=0, sticky="ew")
    tablo_fr.rowconfigure(0, weight=1)
    tablo_fr.columnconfigure(0, weight=1)
    for k, b, w, t in kolonlar:
        tree.heading(k, text=b)
        anchor = "e" if t == "sayi" else ("center" if t == "tarih" else "w")
        tree.column(k, width=w, minwidth=50, anchor=anchor, stretch=True)
    tree.tag_configure("odendi", foreground="#1e8449")
    tree.tag_configure("kismen", foreground="#b45309")
    tree.tag_configure("gecikmis", foreground="#b91c1c")
    tree.tag_configure("bekleyen", foreground=_TEAL)
    tree.tag_configure("kontrol", foreground="#7c3aed")
    tree.tag_configure("ara", background="#fff8e1", font=("Segoe UI", 9, "bold"))
    tree.tag_configure("cift", background="#f8fafc")

    try:
        from treeview_excel_cizgi import tabloya_izgara_bagla

        tabloya_izgara_bagla(tablo_fr, tree, style_name=f"Rapor.{ekran}")
    except Exception:
        pass
    try:
        from fatura_satir_kolon_prefs import ayarlari_yukle, tabloya_uygula

        tabloya_uygula(tree, ekran, ayarlari_yukle(ekran))
    except Exception:
        pass

    alt = tk.Frame(kok, bg=_NAVY)
    alt.pack(fill="x")
    alt_lbl = tk.Label(alt, text="", bg=_NAVY, fg="white", font=("Segoe UI", 9), anchor="w", padx=8, pady=5)
    alt_lbl.pack(fill="x")

    detay = tk.Frame(kok, bg=_PANEL)
    detay.pack(fill="x", padx=8, pady=(0, 6))
    tk.Label(detay, text="Ödeme ayrıntısı", bg=_PANEL, fg=_NAVY, font=("Segoe UI", 9, "bold")).pack(anchor="w")
    detay_tree = ttk.Treeview(
        detay,
        columns=("tarih", "tutar", "pb", "hesap", "yontem", "belge", "tur"),
        show="headings",
        height=4,
    )
    for k, b, w in (
        ("tarih", "Tarih", 90),
        ("tutar", "Tutar", 90),
        ("pb", "PB", 50),
        ("hesap", "Hesap", 140),
        ("yontem", "Yöntem", 90),
        ("belge", "Makbuz/Dekont", 120),
        ("tur", "Tür", 90),
    ):
        detay_tree.heading(k, text=b)
        detay_tree.column(k, width=w, anchor="w")
    detay_tree.pack(fill="x")
    try:
        from treeview_excel_cizgi import tabloya_izgara_bagla

        tabloya_izgara_bagla(detay, detay_tree, style_name=f"RaporDetay.{ekran}")
    except Exception:
        pass

    def _tarih_turu_kod() -> str:
        etiket = tarih_turu.get()
        for kod, yazi in _TARIH_ETIKET.items():
            if yazi == etiket:
                return kod
        return TARIH_VADE

    def _kirli(_e=None):
        if state["uygulanan"] is None:
            return
        durum_lbl.configure(text="Filtre değişti; Raporu Getir ile uygula")

    for w in (tarih_turu, banka_cb, ikinci_cb, durum_cb, gec_cb):
        w.bind("<<ComboboxSelected>>", _kirli)
    bas_ent.bind("<KeyRelease>", _kirli)
    bit_ent.bind("<KeyRelease>", _kirli)
    bas_ent.bind("<Return>", lambda _e: _sorgula(False))
    bit_ent.bind("<Return>", lambda _e: _sorgula(False))

    def _ikinci_id():
        sec = ikinci_cb.get()
        if not sec or sec == "Tümü":
            return None
        kaynak = (state["sonuc"] or {}).get("kartlar" if tur == "kk" else "krediler") or []
        for kid, ad in kaynak:
            if str(ad) == sec:
                return kid
        return None

    def _sorgula(yenile: bool, *, kayitli=None):
        if state["yukleniyor"] and kayitli is None:
            return
        try:
            bas = kayitli["baslangic"] if kayitli else tarih_oku(bas_ent.get())
            bit = kayitli["bitis"] if kayitli else tarih_oku(bit_ent.get())
            if bas > bit:
                messagebox.showwarning(
                    "Tarih",
                    "Başlangıç tarihi bitiş tarihinden büyük olamaz.",
                    parent=app,
                )
                return
        except ValueError as hata:
            messagebox.showwarning("Tarih", str(hata), parent=app)
            return
        state["istek"] += 1
        istek = state["istek"]
        firma = getattr(oturum, "company_id", None)
        state["yukleniyor"] = True
        durum_lbl.configure(text="Yükleniyor…")
        params = {
            "baslangic": bas,
            "bitis": bit,
            "tarih_turu": _tarih_turu_kod(),
            "banka": banka_cb.get(),
            "odeme_durumu": durum_cb.get() or "Tümü",
            "gecikme": gec_cb.get() or "Tümü",
            "bugun": bugun_istanbul(),
        }
        if tur == "kk":
            params["kart_id"] = _ikinci_id()
        else:
            params["kredi_id"] = _ikinci_id()
        if kayitli:
            params = dict(kayitli)
        state["params"] = dict(params)

        def _is():
            if tur == "kk":
                return FinansEkstreKrediRaporService.kk_ekstre_raporu(**params)
            return FinansEkstreKrediRaporService.kredi_taksit_raporu(**params)

        def _bitti(sonuc=None, hata=None):
            if istek != state["istek"]:
                return
            if getattr(oturum, "company_id", None) != firma:
                return
            try:
                if not kok.winfo_exists():
                    return
            except tk.TclError:
                return
            state["yukleniyor"] = False
            if hata is not None:
                state["eski"] = state["sonuc"] is not None
                durum_lbl.configure(
                    text=(
                        f"Hata: {hata}. Önceki sonuç; yenilenemedi."
                        if state["eski"]
                        else f"Hata: {hata}"
                    )
                )
                if not state["eski"]:
                    ozet_lbl.configure(text="Sorgu tamamlanamadı; borç veya ödeme 0 olarak gösterilmez.")
                    tree.delete(*tree.get_children())
                    alt_lbl.configure(text="Hata")
                return
            state["sonuc"] = sonuc
            state["uygulanan"] = {
                "baslangic": params["baslangic"],
                "bitis": params["bitis"],
                "tarih_turu": params["tarih_turu"],
            }
            state["eski"] = False
            banka_cb["values"] = ["Tümü"] + list(sonuc.get("bankalar") or [])
            if tur == "kk":
                ikinci_cb["values"] = ["Tümü"] + [str(ad) for _i, ad in (sonuc.get("kartlar") or [])]
            else:
                ikinci_cb["values"] = ["Tümü"] + [str(ad) for _i, ad in (sonuc.get("krediler") or [])]
            durum_lbl.configure(text="")
            _ciz()

        def _calis():
            try:
                sonuc = _is()
            except Exception as hata:  # noqa: BLE001
                app.after(0, lambda h=hata: _bitti(hata=h))
                return
            app.after(0, lambda: _bitti(sonuc=sonuc))

        threading.Thread(target=_calis, daemon=True).start()

    def _filtreli() -> list[dict]:
        sonuc = state["sonuc"] or {}
        satirlar = list(sonuc.get("satirlar") or [])
        filtre_map = state["filtre"]
        gorunen = []
        for s in satirlar:
            values = [_hucre(s, k, tipler[k]) for k in kolon_idler]
            if filtre_map and not satir_kolon_filtre_uygun(values, kolon_idler, filtre_map):
                continue
            gorunen.append(s)
        sira = state["sira"]
        if sira:
            tip = tipler.get(sira, "metin")

            def _anahtar(s):
                v = s.get(sira)
                if v is None:
                    return (1, "")
                if tip == "sayi":
                    try:
                        return (0, Decimal(str(v)))
                    except Exception:
                        return (1, str(v))
                if tip == "tarih":
                    return (0, v)
                return (0, str(v).casefold())

            gorunen.sort(key=_anahtar, reverse=bool(state["ters"]))
        return gorunen

    def _ciz():
        sonuc = state["sonuc"]
        if not sonuc:
            return
        onceki = state.get("secili_kaynak")
        yview = tree.yview()
        tree.delete(*tree.get_children())
        satirlar = _filtreli()
        state["satirlar"] = satirlar
        if not satirlar:
            durum_lbl.configure(text="Bu filtrelere uygun kayıt yok")
        iid_sec = None
        son_kredi = None
        grup_kalan = Decimal("0")
        grup_idler = []
        state["ara"] = {}
        state["satir_map"] = {f"{s.get('kaynak_turu')}:{s.get('kaynak_id')}": s for s in satirlar}
        for i, s in enumerate(satirlar):
            if state["grup"] and tur == "kredi":
                kid = s.get("kredi_id")
                if son_kredi is not None and kid != son_kredi:
                    ara_iid = f"ara:{son_kredi}:{i}"
                    state["ara"][ara_iid] = grup_idler
                    grup_idler = []
                    tree.insert(
                        "",
                        "end",
                        iid=ara_iid,
                        values=[
                            "Ara toplam" if k == "banka" else (
                                para_yazi(grup_kalan) if k == "kalan" else ""
                            )
                            for k in kolon_idler
                        ],
                        tags=("ara",),
                    )
                    grup_kalan = Decimal("0")
                son_kredi = kid
                grup_kalan += Decimal(str(s.get("kalan") or 0))
                if s.get("taksit_id"):
                    grup_idler.append(s["taksit_id"])
            tags = []
            if s.get("gecikmis"):
                tags.append("gecikmis")
            elif s.get("odeme_durumu") == DURUM_ODENDI:
                tags.append("odendi")
            elif s.get("odeme_durumu") == DURUM_KISMEN:
                tags.append("kismen")
            elif s.get("odeme_durumu") in (DURUM_KONTROL, DURUM_BORC_YOK):
                tags.append("kontrol")
            elif s.get("odeme_durumu") == DURUM_ODENMEDI:
                tags.append("bekleyen")
            if i % 2:
                tags.append("cift")
            iid = f"{s.get('kaynak_turu')}:{s.get('kaynak_id')}"
            tree.insert(
                "",
                "end",
                iid=iid,
                values=[_hucre(s, k, tipler[k]) for k in kolon_idler],
                tags=tuple(tags),
            )
            if onceki and iid == onceki:
                iid_sec = iid
        if state["grup"] and tur == "kredi" and son_kredi is not None:
            ara_iid = f"ara:{son_kredi}:son"
            state["ara"][ara_iid] = grup_idler
            tree.insert(
                "",
                "end",
                iid=ara_iid,
                values=[
                    "Ara toplam" if k == "banka" else (
                        para_yazi(grup_kalan) if k == "kalan" else ""
                    )
                    for k in kolon_idler
                ],
                tags=("ara",),
            )
        if iid_sec:
            try:
                tree.selection_set(iid_sec)
                tree.see(iid_sec)
            except tk.TclError:
                pass
        try:
            tree.yview_moveto(yview[0])
        except Exception:
            pass

        # Özet, sütun filtresi sonrası satırlardan; KK benzersiz kalan servis kuralıyla
        if tur == "kk":
            ozet = FinansEkstreKrediRaporService._kk_ozet(satirlar)
        else:
            ozet = FinansEkstreKrediRaporService._kredi_ozet(satirlar)
        uyg = state["uygulanan"] or {}
        baslik_kapsam = (
            f"Bakiye ve durum tarihi: {tarih_yazi(sonuc.get('bakiye_tarihi'))} · "
            f"Son yenileme: {sonuc.get('yenileme').strftime('%d.%m.%Y %H:%M') if sonuc.get('yenileme') else ''} · "
            f"Tarih türü: {_TARIH_ETIKET.get(uyg.get('tarih_turu'), '')} · "
            f"Aralık: {tarih_yazi(uyg.get('baslangic'))} – {tarih_yazi(uyg.get('bitis'))}"
        )
        if state["eski"]:
            baslik_kapsam += " · Önceki sonuç; yenilenemedi"
        ozet_lbl.configure(
            text=(
                f"{baslik_kapsam}\n"
                f"Listelenen kayıt: {ozet.get('kayit', 0)} · "
                f"Seçili aralıkta ödenen: {_pb_yazi(ozet.get('aralikta_odenen'))} · "
                f"Toplam kalan borç: {_pb_yazi(ozet.get('kalan'))} · "
                f"Gecikmiş kalan borç: {_pb_yazi(ozet.get('gecikmis_kalan'))}"
                + (
                    f" · Kontrol gerekli: {ozet.get('kontrol_sayisi')}"
                    if ozet.get("kontrol_sayisi")
                    else ""
                )
            )
        )
        belge = ""
        if tur == "kk":
            etiket = (
                "Ekstre Tutarları Toplamı (Devir İçerir)"
                if ozet.get("devir_icerir")
                else "Ekstre Tutarları Toplamı"
            )
            belge = f" · {etiket}: {_pb_yazi(ozet.get('belge_toplam'))}"
        alt_lbl.configure(
            text=(
                f"Filtrelenmiş satır: {len(satirlar)} · "
                f"Toplam ödenen: {_pb_yazi(ozet.get('toplam_odenen'))} · "
                f"Mahsup: {_pb_yazi(ozet.get('mahsup'))} · "
                f"Kalan: {_pb_yazi(ozet.get('kalan'))}{belge} · "
                f"{ozet.get('aciklama') or ''}"
            )
        )
        bilgi = sonuc.get("bilgi") or []
        eslesmeyen = sonuc.get("eslesmeyen") or []
        parca = []
        if bilgi:
            parca.append(f"Aralığa yerleştirilemeyen / bilgi: {len(bilgi)}")
            for b in bilgi[:4]:
                parca.append(b.get("neden") or "")
        if eslesmeyen:
            parca.append(f"Eşleşmeyen ödemeler: {len(eslesmeyen)}")
            for e in eslesmeyen[:4]:
                parca.append(
                    f"{e.get('belge_no') or e.get('kaynak_id')} {para_yazi(e.get('tutar'))} — {e.get('neden')}"
                )
        filtre_ozet = filtre_ozet_aciklama(state["filtre"], basliklar) if state["filtre"] else ""
        if filtre_ozet:
            parca.append("Aktif sütun filtreleri: " + filtre_ozet)
        bilgi_lbl.configure(text=" | ".join(p for p in parca if p))
        _detay_doldur()

    def _secili_satir():
        sec = tree.selection()
        if not sec:
            return None
        iid = sec[0]
        for s in state["satirlar"]:
            if f"{s.get('kaynak_turu')}:{s.get('kaynak_id')}" == iid:
                return s
        return None

    def _detay_doldur(_e=None):
        detay_tree.delete(*detay_tree.get_children())
        s = _secili_satir()
        if not s:
            if tur == "kredi":
                state["secili_kaynak"] = None
            return
        state["secili_kaynak"] = f"{s.get('kaynak_turu')}:{s.get('kaynak_id')}"
        uyg = state["uygulanan"] or {}
        bas, bit = uyg.get("baslangic"), uyg.get("bitis")
        for o in list(s.get("odemeler") or []) + list(s.get("mahsuplar") or []):
            tarih = o.get("tarih")
            aralikta = bool(bas and bit and tarih and bas <= tarih <= bit)
            kimlik = {"iid": f"o:{o['id']}"} if tur == "kredi" and o.get("id") else {}
            detay_tree.insert(
                "",
                "end",
                **kimlik,
                values=(
                    tarih_yazi(tarih) or "—",
                    para_yazi(o.get("pay") if o.get("pay") is not None else o.get("tutar")),
                    o.get("para_birimi") or s.get("para_birimi") or "",
                    o.get("hesap_adi") or "",
                    o.get("odeme_yontemi") or "",
                    o.get("dekont_no") or o.get("finans_belge_no") or o.get("belge_no") or "",
                    ("Aralık içi ödeme" if aralikta and o.get("tur") != "mahsup" else (
                        "Mahsup/iade" if o.get("tur") == "mahsup" else "Ödeme"
                    )),
                ),
            )
        if s.get("asgari_tutar") is not None:
            detay_tree.insert(
                "",
                "end",
                values=("", para_yazi(s.get("asgari_tutar")), s.get("para_birimi") or "", "", "", "", "Asgari tutar"),
            )

    def _siralama(kolon):
        if state["sira"] == kolon:
            state["ters"] = not state["ters"]
        else:
            state["sira"] = kolon
            state["ters"] = False
        _ciz()

    def _filtre_yenile():
        _ciz()

    treeview_filtre_bagla(
        tree,
        basliklar,
        lambda: state["filtre"],
        lambda f: state.update(filtre=f),
        _filtre_yenile,
        lambda: [
            tuple(_hucre(s, k, tipler[k]) for k in kolon_idler)
            for s in ((state["sonuc"] or {}).get("satirlar") or [])
        ],
        parent=kok,
        kolonlar=kolon_idler,
        siralama_cb=_siralama,
        sag_tik_filtre=True,
        operatorlu=True,
        kolon_tipleri=tipler,
        takvim_tarih=True,
        operator_etiketleri=_OP_TARIH,
    )

    tree.bind("<<TreeviewSelect>>", _detay_doldur)
    tree.bind("<Double-1>", lambda _e: _kaynak_ac())
    tree.bind("<Return>", lambda _e: _kaynak_ac())

    if tur == "kredi":
        from kredi_erisim_ui import (KrediIslemCubugu, OdemeListesiPenceresi, dinle, islem_calistir,
                                     kaynak_kapsam, kaynak_taksit)

        def _kredi_kaynak(iid):
            ara = (state.get("ara") or {}).get(iid)
            if ara is not None:
                return kaynak_kapsam(taksit_idler=ara, baslik="Ara toplamdaki taksitler") if ara else None
            s = (state.get("satir_map") or {}).get(iid)
            if not s:
                return None
            if not s.get("taksit_id"):
                return {"hata": "Taksit kimliği yok.", "belge_no": s.get("belge")}
            acik = Decimal(str(s.get("kalan") or 0)) > 0
            return kaynak_taksit(s["taksit_id"], s.get("kredi_id"), odenebilir=acik)

        def _gecmis_kapsam():
            p = state.get("params") or {}
            kapsam = {"kredi_idler": [p["kredi_id"]]} if p.get("kredi_id") else {}
            if p.get("tarih_turu") == TARIH_VADE:
                kapsam.update(bas=p.get("baslangic"), bit=p.get("bitis"))
            return kapsam

        cubuk = KrediIslemCubugu(kok, tree, _kredi_kaynak, gecmis_fn=_gecmis_kapsam, cift_tik=False, enter=False)
        cubuk.pack(side="bottom", fill="x", padx=8, pady=(0, 4), before=tablo_fr)
        kok._kredi_cubuk = cubuk

        def _eslesmeyen_ac():
            idler = [int(e["kaynak_id"]) for e in (state["sonuc"] or {}).get("eslesmeyen") or [] if e.get("kaynak_id")]
            if not idler:
                messagebox.showinfo("Eşleşmeyen ödemeler", "Eşleşmeyen ödeme yok.", parent=app)
                return
            OdemeListesiPenceresi(kok.winfo_toplevel(), firma=cubuk.firma, odeme_idler=idler,
                                  baslik="Takside bağlı olmayan ödemeler")

        ttk.Button(cubuk, text="Eşleşmeyen Ödemeler", command=_eslesmeyen_ac).pack(side="right")

        def _detay_kaynak(iid):
            s = _secili_satir()
            if not s or not str(iid).startswith("o:"):
                return None
            return kaynak_taksit(s["taksit_id"], s.get("kredi_id"), odeme_id=int(str(iid)[2:]))

        def _detay_ac(islem="odemeler"):
            sec = detay_tree.selection()
            if len(sec) != 1:
                messagebox.showinfo("Ödeme ayrıntısı", "Tek bir ödeme seçin.", parent=app)
                return
            k = _detay_kaynak(sec[0])
            if k:
                islem_calistir(kok, islem, k, firma=cubuk.firma)

        def _detay_menu(e):
            iid = detay_tree.identify_row(e.y)
            if not iid or not _detay_kaynak(iid):
                return
            detay_tree.selection_set(iid)
            from kredi_erisim_ui import ISLEM_AD

            menu = tk.Menu(detay_tree, tearoff=0)
            for islem in ("odemeler", "masraf", "ayrinti"):
                menu.add_command(label=ISLEM_AD[islem], command=lambda x=islem: _detay_ac(x))
            try:
                menu.tk_popup(e.x_root, e.y_root)
            finally:
                menu.grab_release()

        detay_tree.bind("<Double-1>", lambda _e: _detay_ac())
        detay_tree.bind("<Return>", lambda _e: _detay_ac())
        detay_tree.bind("<Button-3>", _detay_menu)

        def _kredi_olayi(olay):
            if state.get("params"):
                _sorgula(True, kayitli=state["params"])
            cubuk.mesaj(olay.get("mesaj") or "")

        dinle(kok, _kredi_olayi, ad="kredi_taksit_raporu")

    def _temizle():
        state["filtre"] = {}
        banka_cb.set("Tümü")
        ikinci_cb.set("Tümü")
        durum_cb.set("Tümü")
        gec_cb.set("Tümü")
        _sorgula(True)

    def _kolon_ayar():
        try:
            from fatura_satir_kolon_prefs import (
                FaturaSatirKolonAyarDialog,
                ayarlari_yukle,
                tabloya_uygula,
            )

            mevcut = ayarlari_yukle(ekran)

            def _uygula(ayar):
                tabloya_uygula(tree, ekran, ayar)

            FaturaSatirKolonAyarDialog(app, ekran, mevcut, on_uygula=_uygula, baslik=f"{baslik} — Kolon Ayarları")
        except Exception as hata:
            messagebox.showerror("Kolon Ayarları", str(hata), parent=app)

    def _kaynak_ac():
        if tur == "kredi":
            kok._kredi_cubuk.calistir("ayrinti")
            return
        s = _secili_satir()
        if not s:
            messagebox.showinfo("Kaynak", "Önce bir satır seçin.", parent=app)
            return
        if tur == "kk":
            if not s.get("kaynak_id"):
                messagebox.showinfo("Kaynak", "Ekstre kimliği yok; başka evrak açılmadı.", parent=app)
                return
            _kk_kaynak_pencere(app, s)
            return
        if not s.get("taksit_id"):
            messagebox.showinfo("Kaynak", "Taksit kimliği yok; başka evrak açılmadı.", parent=app)
            return

    def _excel():
        if not state["sonuc"] or state["eski"]:
            messagebox.showinfo("Excel", "Önce raporu getirin.", parent=app)
            return
        yol = filedialog.asksaveasfilename(
            parent=app,
            defaultextension=".xlsx",
            filetypes=[("Excel", "*.xlsx")],
            initialfile=("kk_ekstre_odeme.xlsx" if tur == "kk" else "kredi_taksit_odeme.xlsx"),
        )
        if not yol:
            return
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Border, Font, Side

            wb = Workbook()
            ws = wb.active
            ws.title = "Ozet"
            uyg = state["uygulanan"] or {}
            ws["A1"] = baslik
            ws["A2"] = getattr(oturum, "firma_unvan", "") or ""
            ws["A3"] = (
                f"{_TARIH_ETIKET.get(uyg.get('tarih_turu'))} "
                f"{tarih_yazi(uyg.get('baslangic'))} – {tarih_yazi(uyg.get('bitis'))}"
            )
            ws["A4"] = f"Bakiye ve durum tarihi: {tarih_yazi((state['sonuc'] or {}).get('bakiye_tarihi'))}"
            ws["A5"] = bilgi_lbl.cget("text")
            satirlar = _filtreli()
            ince = Side(style="thin", color="1F2933")
            kenar = Border(left=ince, right=ince, top=ince, bottom=ince)
            ws2 = wb.create_sheet("Satirlar")
            for c, (k, b, _w, _t) in enumerate(kolonlar, start=1):
                h = ws2.cell(1, c, b)
                h.font = Font(bold=True)
                h.border = kenar
            for r, s in enumerate(satirlar, start=2):
                for c, (k, _b, _w, tip) in enumerate(kolonlar, start=1):
                    hucre = ws2.cell(r, c)
                    hucre.border = kenar
                    deger = s.get(k)
                    if k in ("anapara", "faiz", "vergi", "masraf") and deger is None:
                        hucre.value = VERI_YOK
                    elif tip == "tarih" and isinstance(deger, date):
                        hucre.value = deger
                        hucre.number_format = "DD.MM.YYYY"
                    elif tip == "sayi" and deger is not None and k != "taksit_no":
                        hucre.value = float(Decimal(str(deger)))
                        hucre.number_format = "#,##0.00"
                    elif tip == "sayi" and k == "taksit_no":
                        hucre.value = int(deger or 0)
                    else:
                        hucre.value = "" if deger is None else str(deger)
            ws3 = wb.create_sheet("OdemeAyrinti")
            ws3.append(["Kaynak", "Tarih", "Tutar", "PB", "Hesap", "Yontem", "Belge", "Tur"])
            for s in satirlar:
                for o in list(s.get("odemeler") or []) + list(s.get("mahsuplar") or []):
                    ws3.append([
                        str(s.get("kaynak_id")),
                        o.get("tarih"),
                        float(Decimal(str(o.get("pay") if o.get("pay") is not None else o.get("tutar") or 0))),
                        o.get("para_birimi") or s.get("para_birimi"),
                        o.get("hesap_adi") or "",
                        o.get("odeme_yontemi") or "",
                        o.get("dekont_no") or o.get("belge_no") or "",
                        o.get("tur") or "odeme",
                    ])
                    if isinstance(o.get("tarih"), date):
                        ws3.cell(ws3.max_row, 2).number_format = "DD.MM.YYYY"
                    ws3.cell(ws3.max_row, 3).number_format = "#,##0.00"
            ozet = (
                FinansEkstreKrediRaporService._kk_ozet(satirlar)
                if tur == "kk"
                else FinansEkstreKrediRaporService._kredi_ozet(satirlar)
            )
            ws["A7"] = "Toplam kalan"
            ws["B7"] = _pb_yazi(ozet.get("kalan"))
            wb.save(yol)
            messagebox.showinfo("Excel", f"Kaydedildi:\n{yol}", parent=app)
        except Exception as hata:
            messagebox.showerror("Excel", str(hata), parent=app)

    def _yazdir():
        if not state["sonuc"] or state["eski"]:
            messagebox.showinfo("Yazdır", "Önce raporu getirin.", parent=app)
            return
        yol = filedialog.asksaveasfilename(
            parent=app,
            defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")],
            initialfile=("kk_ekstre_odeme.pdf" if tur == "kk" else "kredi_taksit_odeme.pdf"),
        )
        if not yol:
            return
        try:
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.pdfgen import canvas
            from reportlab.lib.units import mm

            satirlar = _filtreli()
            c = canvas.Canvas(yol, pagesize=landscape(A4))
            w, h = landscape(A4)
            uyg = state["uygulanan"] or {}

            def _baslik_yaz(y):
                c.setFont("Helvetica-Bold", 11)
                c.drawString(12 * mm, y, baslik)
                y -= 5 * mm
                c.setFont("Helvetica", 8)
                c.drawString(
                    12 * mm,
                    y,
                    f"{getattr(oturum, 'firma_unvan', '')} · "
                    f"{_TARIH_ETIKET.get(uyg.get('tarih_turu'))} "
                    f"{tarih_yazi(uyg.get('baslangic'))}-{tarih_yazi(uyg.get('bitis'))} · "
                    f"Bakiye tarihi {tarih_yazi((state['sonuc'] or {}).get('bakiye_tarihi'))}",
                )
                y -= 6 * mm
                c.setFont("Helvetica-Bold", 7)
                x = 12 * mm
                for _k, b, gen, _t in kolonlar[:8]:
                    c.drawString(x, y, b[:18])
                    x += max(22, gen) * 0.45
                y -= 2 * mm
                c.line(12 * mm, y, w - 12 * mm, y)
                return y - 4 * mm

            y = _baslik_yaz(h - 12 * mm)
            c.setFont("Helvetica", 7)
            for s in satirlar:
                if y < 14 * mm:
                    c.showPage()
                    y = _baslik_yaz(h - 12 * mm)
                    c.setFont("Helvetica", 7)
                x = 12 * mm
                for k, _b, gen, tip in kolonlar[:8]:
                    c.rect(x - 1, y - 2, max(22, gen) * 0.45, 11, stroke=1, fill=0)
                    c.drawString(x, y, str(_hucre(s, k, tip))[:16])
                    x += max(22, gen) * 0.45
                y -= 12
            c.save()
            messagebox.showinfo("Yazdır", f"Kaydedildi:\n{yol}", parent=app)
        except Exception as hata:
            messagebox.showerror("Yazdır", str(hata), parent=app)

    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: _rapor_goster(app, tur=tur, geri_fn=geri_fn))
    _sorgula(False)


def _kk_kaynak_pencere(parent, satir: dict):
    win = tk.Toplevel(parent)
    win.title("Ekstre kaynağı")
    win.geometry("720x420")
    metin = (
        f"Kart: {satir.get('kart')}\n"
        f"Kesim: {tarih_yazi(satir.get('kesim_tarihi'))}\n"
        f"Son ödeme: {tarih_yazi(satir.get('son_odeme_tarihi')) or '—'}\n"
        f"Ekstre kimliği: {satir.get('ekstre_id') or satir.get('kaynak_id')}\n"
        f"Borç: {para_yazi(satir.get('ekstre_borcu'))} {satir.get('para_birimi')}\n"
        f"Toplam ödenen: {para_yazi(satir.get('toplam_odenen'))}\n"
        f"Mahsup: {para_yazi(satir.get('mahsup'))}\n"
        f"Kalan: {para_yazi(satir.get('kalan'))}\n"
        f"Durum: {satir.get('odeme_durumu')}\n"
        "Bu görünüm mali kayıt oluşturmaz."
    )
    tk.Label(win, text=metin, justify="left", anchor="w").pack(fill="x", padx=10, pady=8)
    ttk.Button(win, text="Kapat", command=win.destroy).pack(pady=6)


def _kredi_kaynak_pencere(parent, satir: dict):
    from kredi_erisim_ui import islem_calistir, kaynak_taksit

    if not satir.get("taksit_id"):
        messagebox.showinfo("Kaynak", "Taksit kimliği yok; başka evrak açılmadı.", parent=parent)
        return None
    return islem_calistir(parent, "ayrinti", kaynak_taksit(satir["taksit_id"], satir.get("kredi_id")))
