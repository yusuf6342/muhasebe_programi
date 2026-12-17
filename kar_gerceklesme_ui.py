"""Tahsilat ve Mahsup Esaslı Kâr Gerçekleşme Raporu.

Sütun filtresi, çizgi/kolon ayarı ve Excel aktarımı görünüm katmanıdır.
Kâr hesabı kar_gerceklesme_service içindedir ve burada değiştirilmez.
"""

from __future__ import annotations

from datetime import datetime
from tkinter import colorchooser, filedialog, font as tkfont, messagebox, ttk
import tkinter as tk

from kar_rapor_gorunum import (
    CIZGI_MODLARI,
    DURUMLAR,
    KOLONLAR,
    ayar_yolu,
    excel_yaz,
    filtre_ozet_metni,
    filtrele,
    gorunum_kaydet,
    gorunum_yukle,
    hucre_metni,
    kolon_baslik,
    kolon_tur,
    sirala,
    toplamlar,
    varsayilan_gorunum,
)
from database.liste_filtre import FiltreHatasi
from ui_takvim import takvim_butonu, takvim_entry_bagla

_MENULER = {
    "metin": (
        ("icerir", "İçerir"),
        ("icermez", "İçermez"),
        ("baslar", "Başlar"),
        ("biter", "Biter"),
        ("esit", "Eşit"),
        ("esit_degil", "Eşit Değil"),
        ("bos", "Boş"),
        ("bos_degil", "Boş Değil"),
        ("temizle", "Temizle"),
    ),
    "tarih": (
        ("esit", "Eşit"),
        ("esit_degil", "Eşit Değil"),
        ("oncesinde", "Öncesinde"),
        ("oncesinde_esit", "Öncesinde veya Eşit"),
        ("sonrasinda", "Sonrasında"),
        ("sonrasinda_esit", "Sonrasında veya Eşit"),
        ("arasinda", "Arasında"),
        ("bos", "Boş"),
        ("bos_degil", "Boş Değil"),
        ("temizle", "Temizle"),
    ),
    "sayi": (
        ("esit", "Eşit"),
        ("esit_degil", "Eşit Değil"),
        ("kucuk", "Küçüktür"),
        ("buyuk", "Büyüktür"),
        ("kucuk_esit", "Küçük Eşit"),
        ("buyuk_esit", "Büyük Eşit"),
        ("arasinda", "Arasında"),
        ("bos", "Boş"),
        ("bos_degil", "Boş Değil"),
        ("temizle", "Temizle"),
    ),
}
_MENULER["yuzde"] = _MENULER["sayi"]
_KISA = {"icerir": "iç", "esit": "=", "arasinda": "↔", "bos": "boş", "bos_degil": "dolu"}
_DEGERSIZ = {"bos", "bos_degil"}
_SATIR_H = 22
_SERIT_H = 26


def _para(v) -> str:
    from kar_rapor_gorunum import para_hucre

    return para_hucre(v)


def _tarih(d) -> str:
    return d.strftime("%d.%m.%Y") if d else "—"


def kar_gerceklesme_raporu_goster(app):
    app._icerigi_temizle()
    try:
        from ozet_tablolar_ui import _ozet_tablolar_menu_isaretle

        _ozet_tablolar_menu_isaretle(app)
    except Exception:
        pass

    gorunum = gorunum_yukle(ayar_yolu())
    bugun = datetime.now().date()
    bas_def = bugun.replace(day=1)
    state = {
        "ham": [],
        "sonuc": None,
        "gorunum": gorunum,
        "filtre": {
            k: {"kosul": "icerir" if kolon_tur(k) in ("metin",) else ("secim" if kolon_tur(k) == "secim" else "esit"),
                "deger": "", "deger2": "", "secilen": []}
            for k, *_ in KOLONLAR
        },
        "kayma": 0.0,
        "ipucu": None,
    }

    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x", pady=(0, 2))
    ttk.Label(ust, text="TAHSİLAT VE MAHSUP ESASLI KÂR GERÇEKLEŞME RAPORU", style="Baslik.TLabel").pack(side="left")
    ttk.Button(
        ust, text="← Özet Tablolar",
        command=lambda: __import__("ozet_tablolar_ui").ozet_tablolar_menusu_goster(app),
    ).pack(side="right")

    kapsam = ttk.Label(app.icerik, text="")
    kapsam.pack(anchor="w", pady=(2, 2))

    cubuk = ttk.Frame(app.icerik)
    cubuk.pack(fill="x", pady=(0, 2))
    ttk.Label(cubuk, text="Satış dönemi").pack(side="left")
    bas_e = ttk.Entry(cubuk, width=12)
    bas_e.pack(side="left", padx=(6, 2))
    bas_e.insert(0, bas_def.strftime("%d.%m.%Y"))
    takvim_butonu(cubuk, bas_e)
    ttk.Label(cubuk, text="—").pack(side="left", padx=2)
    bit_e = ttk.Entry(cubuk, width=12)
    bit_e.pack(side="left", padx=2)
    bit_e.insert(0, bugun.strftime("%d.%m.%Y"))
    takvim_butonu(cubuk, bit_e)
    ttk.Button(cubuk, text="Raporu getir", command=lambda: _getir()).pack(side="left", padx=(8, 2))
    ttk.Button(cubuk, text="Yenile", command=lambda: _getir()).pack(side="left", padx=2)
    ttk.Button(cubuk, text="Filtreyi temizle", command=lambda: _filtre_temizle()).pack(side="left", padx=2)
    ttk.Label(cubuk, text="Ara").pack(side="left", padx=(10, 2))
    ara = ttk.Entry(cubuk, width=18)
    ara.pack(side="left", padx=2)
    ttk.Button(cubuk, text="Excel'e Aktar", command=lambda: _excel()).pack(side="right", padx=(4, 0))
    ayar_btn = ttk.Button(cubuk, text="Tablo Ayarları", command=lambda: _ayar_menusu())
    ayar_btn.pack(side="right", padx=4)

    ttk.Label(app.icerik, text="Satış dönemi geneli", font=("Segoe UI Semibold", 9)).pack(anchor="w")
    ozet_frm = ttk.Frame(app.icerik)
    ozet_frm.pack(fill="x", pady=(0, 2))
    ozet_lbls = {}
    for i, (k, baslik) in enumerate(
        (
            ("toplam_brut_kar", "Toplam ürün brüt satış kârı"),
            ("gerceklesen_brut_kar", "Gerçekleşen ürün brüt kârı"),
            ("bekleyen_tahsilat", "Bekleyen tahsilat"),
            ("bekleyen_brut_kar", "Bekleyen ürün brüt kârı"),
            ("hesap_disi", "Hesap dışı belge"),
        )
    ):
        kutu = ttk.LabelFrame(ozet_frm, text=baslik, padding=4)
        kutu.grid(row=0, column=i, padx=3, sticky="ew")
        ozet_frm.columnconfigure(i, weight=1)
        lbl = ttk.Label(kutu, text="—", font=("Segoe UI", 11, "bold"))
        lbl.pack()
        ozet_lbls[k] = lbl

    ozet_filtre = ttk.Label(app.icerik, text="Filtrelenen sonuç", font=("Segoe UI Semibold", 9))
    ozet_filtre.pack(anchor="w", pady=(2, 1))

    cerceve = ttk.Frame(app.icerik)
    cerceve.pack(fill="both", expand=True)
    govde = ttk.Frame(cerceve)
    govde.pack(fill="both", expand=True)
    sol = ttk.Frame(govde)
    sol.pack(side="left", fill="both", expand=True)
    baslik_serit = tk.Frame(sol, height=_SERIT_H, bg="#F3F4F6")
    baslik_serit.pack(fill="x")
    baslik_serit.pack_propagate(False)
    filtre_serit = tk.Frame(sol, height=_SERIT_H, bg="#FFFFFF")
    filtre_serit.pack(fill="x")
    filtre_serit.pack_propagate(False)
    stil = ttk.Style(app)
    stil.configure(
        "KarRapor.Treeview",
        font=("Segoe UI", 9),
        rowheight=_SATIR_H,
        background="#FFFFFF",
        fieldbackground="#FFFFFF",
        borderwidth=0,
    )
    stil.map("KarRapor.Treeview", background=[("selected", "#DBEAFE")], foreground=[("selected", "#111827")])
    kolon_idler = tuple(k for k, *_ in KOLONLAR)
    tablo = ttk.Treeview(sol, columns=kolon_idler, show="", selectmode="browse", style="KarRapor.Treeview")
    for k, _b, _t, hiza, g, mn, _mx in KOLONLAR:
        tablo.column(k, width=g, minwidth=mn, stretch=False, anchor=hiza)
    ykaydir = ttk.Scrollbar(govde, orient="vertical", command=tablo.yview)
    xkaydir = ttk.Scrollbar(cerceve, orient="horizontal")

    def _xset(ilk, son):
        xkaydir.set(ilk, son)
        state["kayma"] = float(ilk or 0)
        _hizala()

    tablo.configure(yscrollcommand=ykaydir.set, xscrollcommand=_xset)
    xkaydir.configure(command=tablo.xview)
    tablo.pack(fill="both", expand=True)
    ykaydir.pack(side="right", fill="y")

    alt = tk.Frame(sol, height=_SERIT_H, bg="#F8FAFC")
    alt.pack_propagate(False)
    xkaydir.pack(fill="x")
    tablo.pack_forget()
    alt.pack(side="bottom", fill="x")
    tablo.pack(fill="both", expand=True)

    baslik_hucre: dict[str, tk.Frame] = {}
    filtre_hucre: dict[str, tk.Frame] = {}
    alt_hucre: dict[str, tk.Label] = {}

    def _kaydet():
        try:
            gorunum_kaydet(ayar_yolu(), state["gorunum"])
        except OSError:
            pass

    def _gorunen():
        g = state["gorunum"]
        return [k for k in g["sira"] if g["kolonlar"].get(k, {}).get("gorunur", True)]

    def _genislikleri_uygula():
        g = state["gorunum"]["kolonlar"]
        for k, meta in g.items():
            try:
                tablo.column(
                    k,
                    width=int(meta["genislik"]),
                    minwidth=int(meta["min"]),
                    stretch=False,
                    anchor=meta["hiza"],
                )
            except tk.TclError:
                pass
        try:
            tablo["displaycolumns"] = _gorunen() or ("tarih",)
        except tk.TclError:
            pass

    def _cizgi_uygula():
        ciz = state["gorunum"]["cizgi"]
        mod = ciz.get("mod") or "yatay_dikey"
        yatay = mod in ("yatay_dikey", "yatay")
        dikey = mod in ("yatay_dikey", "dikey")
        renk = ciz.get("renk") or "#D1D5DB"
        kal = 2 if int(ciz.get("kalinlik") or 1) >= 2 else 1
        ov = getattr(app, "_kar_rapor_excel_overlay", None)
        if ov is not None:
            ov.renk = renk
            ov.kalinlik = kal
            ov.yatay_acik = yatay
            ov.dikey_acik = dikey
            ov.baslik_var = False
            ov.yenile()
        kenar = kal if (yatay or dikey) else 0
        for hucre in list(baslik_hucre.values()) + list(filtre_hucre.values()):
            try:
                hucre.configure(highlightthickness=kenar, highlightbackground=renk)
            except tk.TclError:
                pass

    def _hizala(_e=None):
        gorunen = _gorunen()
        genislikler = []
        for k in gorunen:
            try:
                genislikler.append(max(int(tablo.column(k, "width")), 36))
            except tk.TclError:
                genislikler.append(80)
        toplam_px = sum(genislikler) or 1
        gorunen_px = max(baslik_serit.winfo_width(), 1)
        kayma = int(state["kayma"] * toplam_px) if toplam_px > gorunen_px else 0
        x = -kayma
        for k in kolon_idler:
            for grup in (baslik_hucre, filtre_hucre, alt_hucre):
                w = grup.get(k)
                if w is not None:
                    w.place_forget()
        for k, gen in zip(gorunen, genislikler):
            if baslik_hucre.get(k):
                baslik_hucre[k].place(x=x, y=0, width=gen, height=_SERIT_H)
            if filtre_hucre.get(k):
                filtre_hucre[k].place(x=x, y=0, width=gen, height=_SERIT_H)
            if alt_hucre.get(k):
                alt_hucre[k].place(x=x, y=0, width=gen, height=_SERIT_H)
            x += gen

    def _filtre_listesi():
        liste = []
        for k, *_ in KOLONLAR:
            kutu = state["filtre"][k]
            tur = kolon_tur(k)
            if tur == "secim":
                if kutu["secilen"]:
                    liste.append({"alan": k, "tur": "secim", "kosul": "secim", "deger": list(kutu["secilen"]), "deger2": None})
                continue
            kosul = kutu["kosul"]
            if kosul in _DEGERSIZ:
                liste.append({"alan": k, "tur": tur, "kosul": kosul, "deger": "", "deger2": None})
            elif kosul == "arasinda" and (kutu["deger"] or kutu["deger2"]):
                liste.append({"alan": k, "tur": tur, "kosul": kosul, "deger": kutu["deger"], "deger2": kutu["deger2"]})
            elif (kutu["deger"] or "").strip():
                liste.append({"alan": k, "tur": tur, "kosul": kosul, "deger": kutu["deger"].strip(), "deger2": None})
        return liste

    def _ciz():
        try:
            süzülmüş = filtrele(state["ham"], _filtre_listesi(), ara.get())
        except FiltreHatasi as hata:
            messagebox.showwarning("Filtre", str(hata), parent=app)
            return
        sir = state["gorunum"]["siralama"]
        süzülmüş = sirala(süzülmüş, sir.get("alan") or "tarih", sir.get("yon") or "azalan")
        state["gorunen_satirlar"] = süzülmüş
        for iid in tablo.get_children():
            tablo.delete(iid)
        for i, s in enumerate(süzülmüş):
            iid = f"{s.get('belge_turu') or 'SATIS'}:{s['fatura_id']}"
            deger = tuple(hucre_metni(s, k) for k, *_ in KOLONLAR)
            tablo.insert("", "end", iid=iid, values=deger, tags=("cift" if i % 2 else "tek",))
        tablo.tag_configure("tek", background="#FFFFFF")
        tablo.tag_configure("cift", background="#F8FAFC")
        top = toplamlar(süzülmüş)
        for k, *_ in KOLONLAR:
            lbl = alt_hucre.get(k)
            if lbl is None:
                continue
            if k == "tarih":
                metin = f"{top['adet']} belge"
            elif k in ("net", "kar", "alacak", "karsilanan", "gerceklesen", "bekleyen"):
                metin = _para(top[k]) if top["sayildi"][k] else "—"
            else:
                metin = ""
            lbl.configure(text=metin)
        gizli = [k for k, *_ in KOLONLAR if k not in set(_gorunen())]
        ozet = filtre_ozet_metni(_filtre_listesi(), ara.get(), set(_gorunen()))
        ek = f" · {ozet}" if ozet else ""
        if gizli and any(f["alan"] in gizli for f in _filtre_listesi()):
            ek += ""
        ozet_filtre.configure(
            text=f"Filtrelenen sonuç: {top['adet']} belge · brüt kâr {_para(top['kar'])} · "
                 f"gerçekleşen {_para(top['gerceklesen'])} · bekleyen {_para(top['bekleyen'])}{ek}"
        )
        _baslik_yaz()
        _hizala()
        ov = getattr(app, "_kar_rapor_excel_overlay", None)
        if ov is not None:
            ov.yenile()

    def _baslik_yaz():
        sir = state["gorunum"]["siralama"]
        for k, cer in baslik_hucre.items():
            isaret = ""
            if sir.get("alan") == k:
                isaret = " ▲" if sir.get("yon") == "artan" else " ▼"
            cer.etiket.configure(text=kolon_baslik(k) + isaret)

    def _sirala(alan):
        sir = state["gorunum"]["siralama"]
        if sir.get("alan") == alan:
            sir["yon"] = "artan" if sir.get("yon") == "azalan" else "azalan"
        else:
            sir["alan"] = alan
            sir["yon"] = "artan" if kolon_tur(alan) in ("metin", "secim") else "azalan"
        _kaydet()
        _ciz()

    def _genislik(alan, px):
        meta = state["gorunum"]["kolonlar"][alan]
        px = max(int(meta["min"]), min(int(meta["max"]), int(px)))
        meta["genislik"] = px
        tablo.column(alan, width=px)
        _hizala()
        _cizgi_uygula()

    def _sigdir(alan):
        yazi = tkfont.Font(font=("Segoe UI", 9))
        gen = yazi.measure(kolon_baslik(alan)) + 28
        for s in state.get("gorunen_satirlar") or []:
            gen = max(gen, yazi.measure(hucre_metni(s, alan)) + 18)
        _genislik(alan, gen)
        _kaydet()

    def _tasinan(alan, hedef):
        sira = state["gorunum"]["sira"]
        if alan == hedef or alan not in sira or hedef not in sira:
            return
        sira.remove(alan)
        sira.insert(sira.index(hedef), alan)
        _genislikleri_uygula()
        _kaydet()
        _ciz()

    def _hucre_kur():
        for k, _b, tur, hiza, _g, _mn, _mx in KOLONLAR:
            cer = tk.Frame(baslik_serit, bg="#F3F4F6", highlightthickness=1, highlightbackground="#D1D5DB")
            etiket = tk.Label(cer, text=kolon_baslik(k), bg="#F3F4F6", fg="#111827", anchor="e" if hiza == "e" else "w", font=("Segoe UI Semibold", 9))
            etiket.pack(side="left", fill="both", expand=True, padx=(4, 0))
            tutamak = tk.Frame(cer, width=5, bg="#E5E7EB", cursor="sb_h_double_arrow")
            tutamak.pack(side="right", fill="y")
            cer.etiket = etiket
            baslik_hucre[k] = cer
            etiket.bind("<Button-1>", lambda e, a=k: _baslik_bas(e, a))
            etiket.bind("<B1-Motion>", _baslik_surukle)
            etiket.bind("<ButtonRelease-1>", lambda e, a=k: _baslik_birak(e, a))
            etiket.bind("<Button-3>", lambda e: _ayar_menusu(e))
            tutamak.bind("<B1-Motion>", lambda e, a=k: _tutamak_surukle(e, a))
            tutamak.bind("<ButtonRelease-1>", lambda _e: _kaydet())
            tutamak.bind("<Double-1>", lambda _e, a=k: _sigdir(a))

            fh = tk.Frame(filtre_serit, bg="#FFFFFF", highlightthickness=1, highlightbackground="#D1D5DB")
            filtre_hucre[k] = fh
            if tur == "secim":
                dugme = tk.Button(fh, text="Tümü", relief="flat", bd=0, bg="#FFFFFF", anchor="w", font=("Segoe UI", 8), command=lambda a=k: _durum_menu(a))
                dugme.pack(fill="both", expand=True)
                state["filtre"][k]["dugme"] = dugme
            else:
                giris = ttk.Entry(fh, width=4)
                giris.pack(side="left", fill="both", expand=True)
                huni = tk.Button(fh, text="▾", width=1, relief="flat", bd=0, bg="#FFFFFF", font=("Segoe UI", 7), command=lambda a=k: _kosul_menu(a))
                huni.pack(side="right", fill="y")
                giris.bind("<Return>", lambda _e: _ciz())
                giris.bind("<FocusOut>", lambda _e, a=k, g=giris: _giris_yaz(a, g))
                state["filtre"][k]["giris"] = giris
                state["filtre"][k]["huni"] = huni
            alt_lbl = tk.Label(alt, text="", bg="#F8FAFC", anchor="e" if hiza == "e" else "w", font=("Segoe UI Semibold", 8))
            alt_hucre[k] = alt_lbl
        _cizgi_uygula()

    def _giris_yaz(alan, giris):
        kutu = state["filtre"][alan]
        if kutu["kosul"] == "arasinda":
            return
        kutu["deger"] = giris.get()
        _ciz()

    def _kosul_menu(alan):
        tur = kolon_tur(alan)
        menu = tk.Menu(app, tearoff=0)
        for kod, ad in _MENULER[tur]:
            menu.add_command(label=ad, command=lambda c=kod, a=alan: _kosul_sec(a, c))
        menu.post(app.winfo_pointerx(), app.winfo_pointery())

    def _kosul_sec(alan, kosul):
        kutu = state["filtre"][alan]
        if kosul == "temizle":
            _sutun_temizle(alan)
            _ciz()
            return
        if kosul == "arasinda":
            if not _aralik(alan):
                return
        kutu["kosul"] = kosul
        if kosul in _DEGERSIZ:
            kutu["deger"] = ""
            kutu["giris"].delete(0, "end")
        _huni_yaz(alan)
        _ciz()

    def _huni_yaz(alan):
        kutu = state["filtre"][alan]
        if "huni" not in kutu:
            return
        kosul = kutu["kosul"]
        etkin = kosul in _DEGERSIZ or (kosul == "arasinda" and kutu["deger"] and kutu["deger2"]) or bool((kutu["deger"] or "").strip())
        kisa = _KISA.get(kosul, (kosul or "")[:3])
        kutu["huni"].configure(text=kisa if etkin else "▾")

    def _sutun_temizle(alan):
        kutu = state["filtre"][alan]
        tur = kolon_tur(alan)
        kutu["kosul"] = "secim" if tur == "secim" else ("icerir" if tur == "metin" else "esit")
        kutu["deger"] = ""
        kutu["deger2"] = ""
        kutu["secilen"] = []
        if "giris" in kutu:
            kutu["giris"].delete(0, "end")
        if "dugme" in kutu:
            kutu["dugme"].configure(text="Tümü")
        _huni_yaz(alan)

    def _aralik(alan) -> bool:
        kutu = state["filtre"][alan]
        pencere = tk.Toplevel(app)
        pencere.title("Arasında — " + kolon_baslik(alan))
        pencere.transient(app)
        pencere.grab_set()
        ttk.Label(pencere, text="Başlangıç").grid(row=0, column=0, padx=8, pady=6)
        bas = ttk.Entry(pencere, width=16)
        bas.grid(row=0, column=1, padx=8, pady=6)
        bas.insert(0, kutu["deger"])
        ttk.Label(pencere, text="Bitiş").grid(row=1, column=0, padx=8, pady=6)
        bit = ttk.Entry(pencere, width=16)
        bit.grid(row=1, column=1, padx=8, pady=6)
        bit.insert(0, kutu["deger2"])
        if kolon_tur(alan) == "tarih":
            takvim_entry_bagla(bas)
            takvim_entry_bagla(bit)
        sonuc = {"tamam": False}

        def _ok(_e=None):
            sonuc["tamam"] = True
            pencere.destroy()

        ttk.Button(pencere, text="Uygula", command=_ok).grid(row=2, column=1, sticky="e", padx=8, pady=8)
        bas.bind("<Return>", _ok)
        bit.bind("<Return>", _ok)
        pencere.wait_window()
        if not sonuc["tamam"]:
            return False
        kutu["deger"] = bas.get().strip()
        kutu["deger2"] = bit.get().strip()
        giris = kutu.get("giris")
        if giris is not None:
            giris.delete(0, "end")
            giris.insert(0, f"{kutu['deger']} – {kutu['deger2']}")
        return True

    def _durum_menu(alan):
        kutu = state["filtre"][alan]
        menu = tk.Menu(app, tearoff=0)
        secili = set(kutu["secilen"])

        def _cevir(ad):
            if ad in secili:
                secili.remove(ad)
            else:
                secili.add(ad)
            kutu["secilen"] = [d for d in DURUMLAR if d in secili]
            kutu["dugme"].configure(text="Tümü" if not kutu["secilen"] else f"{len(kutu['secilen'])} durum")
            _ciz()

        tutulan = []
        for ad in DURUMLAR:
            degisken = tk.IntVar(value=1 if ad in secili else 0)
            tutulan.append(degisken)
            menu.add_checkbutton(label=ad, onvalue=1, offvalue=0, variable=degisken, command=lambda a=ad: _cevir(a))
        menu._tutan = tutulan
        menu.add_separator()
        menu.add_command(label="Temizle", command=lambda: (_sutun_temizle(alan), _ciz()))
        menu.post(app.winfo_pointerx(), app.winfo_pointery())

    def _baslik_bas(event, alan):
        state["suruklenen"] = None
        state["bas_x"] = event.x_root
        state["bas_alan"] = alan

    def _baslik_surukle(event):
        if abs(event.x_root - state.get("bas_x", event.x_root)) > 6:
            state["suruklenen"] = state.get("bas_alan")

    def _baslik_birak(event, alan):
        if state.get("suruklenen"):
            hedef = _kolon_altinda(event.x_root)
            if hedef:
                _tasinan(state["suruklenen"], hedef)
            state["suruklenen"] = None
            return
        _sirala(alan)

    def _kolon_altinda(x_root):
        for k, cer in baslik_hucre.items():
            if k not in _gorunen():
                continue
            try:
                if cer.winfo_rootx() <= x_root <= cer.winfo_rootx() + cer.winfo_width():
                    return k
            except tk.TclError:
                continue
        return None

    def _tutamak_surukle(event, alan):
        cer = baslik_hucre[alan]
        try:
            gen = event.x_root - cer.winfo_rootx()
        except tk.TclError:
            return
        _genislik(alan, gen)

    def _filtre_temizle():
        ara.delete(0, "end")
        for k, *_ in KOLONLAR:
            _sutun_temizle(k)
        _ciz()

    def _donem_oku():
        bas = datetime.strptime(bas_e.get().strip(), "%d.%m.%Y").date()
        bit = datetime.strptime(bit_e.get().strip(), "%d.%m.%Y").date()
        if bas > bit:
            raise ValueError("Başlangıç bitişten sonra olamaz.")
        return bas, bit

    def _getir():
        from database.kar_gerceklesme_service import fatura_kar_gerceklesme

        try:
            bas, bit = _donem_oku()
        except ValueError as hata:
            messagebox.showerror("Tarih", str(hata) if "sonra" in str(hata) else "Tarihleri gg.aa.yyyy biçiminde girin.", parent=app)
            return
        try:
            sonuc = fatura_kar_gerceklesme(bas, bit)
        except Exception as hata:
            messagebox.showerror("Rapor", str(hata), parent=app)
            return
        state["sonuc"] = sonuc
        state["ham"] = list(sonuc["satirlar"])
        oz = sonuc["ozet"]
        ozet_lbls["toplam_brut_kar"].configure(text=_para(oz["toplam_brut_kar"]))
        ozet_lbls["gerceklesen_brut_kar"].configure(text=_para(oz["gerceklesen_brut_kar"]))
        ozet_lbls["bekleyen_tahsilat"].configure(text=_para(oz.get("bekleyen_tahsilat") or 0))
        ozet_lbls["bekleyen_brut_kar"].configure(text=_para(oz["bekleyen_brut_kar"]))
        ozet_lbls["hesap_disi"].configure(text=str(oz["hesap_disi"]))
        kapsam.configure(
            text=(
                f"Maliyet yöntemi: {sonuc.get('maliyet_yontemi') or 'FIFO'}. "
                f"Tahsilat değerlendirme tarihi: {_tarih(sonuc.get('rapor_tarihi'))}. "
                f"Maliyeti bulunamayan satış: {_para(oz.get('bulunamayan_net'))} TL "
                f"({oz.get('bulunamayan_satir') or 0} satır / {oz.get('bulunamayan_urun') or 0} ürün). "
                f"Hizmet katkısı (ürün kârı dışı): {_para(oz.get('hizmet_katki'))} TL. "
                "Üst kartlar satış dönemi genelidir."
            )
        )
        _ciz()

    def _excel():
        sonuc = state.get("sonuc")
        if sonuc is None:
            messagebox.showinfo("Excel", "Önce raporu getirin.", parent=app)
            return
        gorunen = _gorunen()
        if not gorunen:
            messagebox.showwarning("Excel", "Aktarılacak görünür kolon yok.", parent=app)
            return
        try:
            bas, bit = _donem_oku()
        except ValueError:
            messagebox.showerror("Tarih", "Satış dönemi okunamadı.", parent=app)
            return
        yol = filedialog.asksaveasfilename(
            parent=app,
            title="Kâr raporunu Excel'e aktar",
            defaultextension=".xlsx",
            filetypes=[("Excel çalışma kitabı", "*.xlsx")],
            initialfile=f"kar_gerceklesme_{bas.strftime('%Y%m%d')}_{bit.strftime('%Y%m%d')}.xlsx",
        )
        if not yol:
            return
        if not yol.lower().endswith(".xlsx"):
            yol += ".xlsx"
        try:
            satirlar = filtrele(state["ham"], _filtre_listesi(), ara.get())
            sir = state["gorunum"]["siralama"]
            satirlar = sirala(satirlar, sir.get("alan") or "tarih", sir.get("yon") or "azalan")
        except FiltreHatasi as hata:
            messagebox.showwarning("Filtre", str(hata), parent=app)
            return
        from database.session_manager import oturum

        try:
            excel_yaz(
                __import__("pathlib").Path(yol),
                firma=getattr(oturum, "firma_unvan", None) or "",
                donem_bas=bas,
                donem_bit=bit,
                degerlendirme=sonuc.get("rapor_tarihi"),
                filtre_ozeti=filtre_ozet_metni(_filtre_listesi(), ara.get(), set(gorunen)) or "Yok",
                gorunen=gorunen,
                satirlar=satirlar,
                donem_ozet=sonuc["ozet"],
                aciklama=kapsam.cget("text"),
            )
        except Exception as hata:
            messagebox.showerror("Excel", f"Dosya yazılamadı:\n{hata}", parent=app)
            return
        messagebox.showinfo("Excel", f"{len(satirlar)} kayıt yazıldı.\n{yol}", parent=app)

    def _gorunurluk(alan):
        meta = state["gorunum"]["kolonlar"][alan]
        if meta["gorunur"] and len(_gorunen()) <= 1:
            messagebox.showinfo("Kolon", "Son görünür kolon gizlenemez.", parent=app)
            return
        meta["gorunur"] = not meta["gorunur"]
        _genislikleri_uygula()
        _kaydet()
        _ciz()

    def _cizgi_sec(mod=None, kalinlik=None, renk=None):
        ciz = state["gorunum"]["cizgi"]
        if mod:
            ciz["mod"] = mod
        if kalinlik:
            ciz["kalinlik"] = kalinlik
        if renk:
            ciz["renk"] = renk
        _cizgi_uygula()
        _kaydet()

    def _renk_sec():
        secilen = colorchooser.askcolor(color=state["gorunum"]["cizgi"].get("renk") or "#D1D5DB", parent=app)
        if secilen and secilen[1]:
            _cizgi_sec(renk=secilen[1])

    def _varsayilan():
        state["gorunum"] = varsayilan_gorunum()
        _genislikleri_uygula()
        _cizgi_uygula()
        _kaydet()
        _ciz()

    def _ayar_menusu(event=None):
        menu = tk.Menu(app, tearoff=0)
        cizgi = tk.Menu(menu, tearoff=0)
        for kod, ad in CIZGI_MODLARI:
            cizgi.add_command(label=ad, command=lambda c=kod: _cizgi_sec(mod=c))
        cizgi.add_separator()
        cizgi.add_command(label="İnce", command=lambda: _cizgi_sec(kalinlik=1))
        cizgi.add_command(label="Normal", command=lambda: _cizgi_sec(kalinlik=2))
        cizgi.add_command(label="Çizgi rengi…", command=_renk_sec)
        menu.add_cascade(label="Çizgiler", menu=cizgi)
        kolon = tk.Menu(menu, tearoff=0)
        tutulan = []
        for k, *_ in KOLONLAR:
            degisken = tk.IntVar(value=1 if state["gorunum"]["kolonlar"][k]["gorunur"] else 0)
            tutulan.append(degisken)
            kolon.add_checkbutton(
                label=kolon_baslik(k),
                onvalue=1,
                offvalue=0,
                variable=degisken,
                command=lambda a=k: _gorunurluk(a),
            )
        menu._tutan = tutulan
        menu.add_cascade(label="Kolonlar", menu=kolon)
        menu.add_command(label="İçeriğe Göre Sığdır", command=lambda: [_sigdir(k) for k in _gorunen()])
        menu.add_separator()
        menu.add_command(label="Varsayılan Görünümü Yükle", command=_varsayilan)
        if event is not None:
            menu.tk_popup(event.x_root, event.y_root)
        else:
            menu.tk_popup(ayar_btn.winfo_rootx(), ayar_btn.winfo_rooty() + ayar_btn.winfo_height())

    def _ac(_olay=None):
        secim = tablo.selection()
        if not secim:
            return
        tur, _, kimlik = secim[0].partition(":")
        try:
            from belge_onizleme_ui import belge_id_ile_ac

            belge_id_ile_ac(app, belge_id=int(kimlik), belge_turu="iade" if tur == "IADE" else "satis")
        except Exception as hata:
            messagebox.showerror("Belge", str(hata), parent=app)

    def _ipucu(event):
        satir = tablo.identify_row(event.y)
        kolon = tablo.identify_column(event.x)
        once = state.get("ipucu")
        if once is not None:
            try:
                once.destroy()
            except tk.TclError:
                pass
            state["ipucu"] = None
        if not satir or not kolon or not kolon.startswith("#"):
            return
        try:
            sira = int(kolon[1:]) - 1
        except ValueError:
            return
        gorunen = _gorunen()
        if sira < 0 or sira >= len(gorunen):
            return
        alan = gorunen[sira]
        kayit = next((s for s in state.get("gorunen_satirlar") or [] if f"{s.get('belge_turu') or 'SATIS'}:{s['fatura_id']}" == satir), None)
        if kayit is None:
            return
        metin = hucre_metni(kayit, alan)
        if tkfont.Font(font=("Segoe UI", 9)).measure(metin) + 12 < int(tablo.column(alan, "width")):
            return
        ip = tk.Toplevel(app)
        ip.wm_overrideredirect(True)
        ip.wm_geometry(f"+{event.x_root + 8}+{event.y_root + 12}")
        tk.Label(ip, text=metin, bg="#fff8dc", relief="solid", bd=1, padx=4, pady=2, font=("Segoe UI", 9)).pack()
        state["ipucu"] = ip

    def _ipucu_kapat(_e=None):
        ip = state.get("ipucu")
        if ip is not None:
            try:
                ip.destroy()
            except tk.TclError:
                pass
            state["ipucu"] = None

    tablo.bind("<Double-1>", _ac)
    tablo.bind("<Button-3>", lambda e: _ayar_menusu(e))
    tablo.bind("<Motion>", _ipucu)
    tablo.bind("<Leave>", _ipucu_kapat)
    def _ara_planla(_e=None):
        onceki = state.get("ara_after")
        if onceki:
            try:
                app.after_cancel(onceki)
            except tk.TclError:
                pass
        state["ara_after"] = app.after(180, _ciz)

    ara.bind("<KeyRelease>", _ara_planla)
    baslik_serit.bind("<Configure>", _hizala)

    from treeview_excel_cizgi import tabloya_izgara_bagla

    _hucre_kur()
    _genislikleri_uygula()
    ov = tabloya_izgara_bagla(app, tablo, style_name="KarRapor.Treeview", bag_adi="kar_rapor")
    if ov is not None:
        ov.baslik_var = False
    _cizgi_uygula()
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: kar_gerceklesme_raporu_goster(app))
    _getir()
