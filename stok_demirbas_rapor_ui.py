"""Stok Raporları — Stok ve Demirbaş Raporu. Açılış, filtre ve Excel salt okumadır."""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from tkinter import filedialog, messagebox, ttk

from database.stok_kapsam import DURUM_BASLIGI, kapsam_etiketi
from satis_tema import ACIK_BG, IKINCIL, LACIVERT, font, tk_buton, treeview_stil
from stok_kapsam_ui import StokKapsamSecici
from stoklar_ui import _liste_ust

KOLONLAR = (
    ("kod", "Kart Kodu", 110),
    ("ad", "Adı", 220),
    ("kart_turu", "Kart Türü", 110),
    ("sinif", "Sınıf", 100),
    ("grup", "Grup", 140),
    ("depo", "Depo", 120),
    ("birim", "Birim", 70),
    ("devir", "Devir", 90),
    ("giris", "Giriş", 90),
    ("cikis", "Çıkış", 90),
    ("kalan", "Kalan", 90),
    ("durum", DURUM_BASLIGI, 95),
    ("deger", "Kayıtlı değer", 110),
    ("pb", "PB", 50),
    ("acilis", "Kart açılış", 100),
)


def stok_demirbas_raporu_goster(app) -> None:
    from database.stok_demirbas_rapor_service import rapor as rapor_oku
    from database.stok_service import StokService

    kok = _liste_ust(
        app,
        "STOK VE DEMİRBAŞ RAPORU",
        "Demirbaş varsayılan. Ticari stok raporlarının kapsamı değişmez. Bu ekran kayıt yazmaz.",
        lambda: __import__("stoklar_ui", fromlist=["stoklar_raporlar_hub_goster"]).stoklar_raporlar_hub_goster(app),
        "← Stok Raporları",
    )
    alt = tk.Frame(kok, bg=ACIK_BG)
    alt.pack(side="bottom", fill="x", padx=12, pady=8)
    govde = tk.Frame(kok, bg=ACIK_BG)
    govde.pack(fill="both", expand=True, padx=12, pady=(4, 0))

    ust = tk.Frame(govde, bg=ACIK_BG)
    ust.pack(fill="x")
    tk.Label(ust, text="Kart türü", bg=ACIK_BG).pack(side="left")
    kapsam = ttk.Combobox(
        ust, state="readonly", width=14, values=("Demirbaş", "Ticari Stok", "Tümü")
    )
    kapsam.set("Demirbaş")
    kapsam.pack(side="left", padx=(4, 10))
    tk.Label(ust, text="Depo", bg=ACIK_BG).pack(side="left")
    depo_adlari = ["Tümü"] + [d.ad for d in StokService.depolar()]
    depo = ttk.Combobox(ust, state="readonly", width=18, values=depo_adlari)
    depo.set("Tümü")
    depo.pack(side="left", padx=(4, 10))
    durum = StokKapsamSecici(ust, on_change=lambda _k: filtre_degisti())
    durum.pack(side="left", padx=(0, 10))
    app.stok_demirbas_kapsam_secici = durum
    sifir = tk.IntVar(value=1)
    tk.Checkbutton(
        ust, text="Sıfır miktarlı kartları göster", variable=sifir, bg=ACIK_BG
    ).pack(side="left")

    ust2 = tk.Frame(govde, bg=ACIK_BG)
    ust2.pack(fill="x", pady=4)
    tk.Label(ust2, text="Kod / ad / grup", bg=ACIK_BG).pack(side="left")
    arama = ttk.Entry(ust2, width=28)
    arama.pack(side="left", padx=4)
    tk.Label(ust2, text="Bakiye tarihi", bg=ACIK_BG).pack(side="left", padx=(8, 0))
    tarih_e = ttk.Entry(ust2, width=12)
    tarih_e.pack(side="left", padx=4)
    tk.Label(
        ust2,
        text="Boş = tüm tarihler (bugünün fişleriyle sınırlı değil)",
        bg=ACIK_BG,
        fg=IKINCIL,
    ).pack(side="left")

    not_lbl = tk.Label(govde, text="", bg=ACIK_BG, fg=IKINCIL, anchor="w", justify="left")
    not_lbl.pack(fill="x")
    ozet_lbl = tk.Label(govde, text="", bg=ACIK_BG, fg=LACIVERT, anchor="w", justify="left")
    ozet_lbl.pack(fill="x")

    cerceve = tk.Frame(govde, bg=ACIK_BG)
    cerceve.pack(fill="both", expand=True)
    cerceve.rowconfigure(1, weight=1)
    cerceve.columnconfigure(0, weight=1)
    kolonlar = [k for k, *_ in KOLONLAR]
    basliklar = {k: b for k, b, *_ in KOLONLAR}
    tablo = ttk.Treeview(cerceve, columns=kolonlar, show=(), selectmode="browse")
    treeview_stil(tablo)
    for k, _b, w in KOLONLAR:
        tablo.column(k, width=w, anchor="e" if k in ("devir", "giris", "cikis", "kalan", "deger") else "w",
                     minwidth=48, stretch=k == "ad")
    from liste_filtre_ui import TIP_METIN, TIP_SAYI, TIP_TARIH
    from sutun_alti_filtre_ui import TreeviewSutunAltiFiltre

    filtre_dict: dict = {}
    ham: list[dict] = []
    secili = {"anahtar": None}
    istek = {"n": 0}

    def set_filtre(f):
        filtre_dict.clear()
        filtre_dict.update(f or {})

    sutun = TreeviewSutunAltiFiltre(
        cerceve,
        tablo,
        kolonlar,
        kolon_tipleri={
            "devir": TIP_SAYI, "giris": TIP_SAYI, "cikis": TIP_SAYI, "kalan": TIP_SAYI,
            "deger": TIP_SAYI, "acilis": TIP_TARIH,
        },
        basliklar=basliklar,
        get_filtre=lambda: filtre_dict,
        set_filtre=set_filtre,
        yenile_cb=lambda: ciz(),
        baslik_goster=True,
    )
    sutun.grid(row=0, column=0, sticky="ew")
    ys = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
    xs = ttk.Scrollbar(cerceve, orient="horizontal", command=tablo.xview)
    tablo.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
    tablo.grid(row=1, column=0, sticky="nsew")
    ys.grid(row=1, column=1, sticky="ns")
    xs.grid(row=2, column=0, sticky="ew")

    def secili_satir():
        sec = tablo.selection()
        if not sec:
            return None
        for r in ham:
            if r["_anahtar"] == sec[0]:
                return r
        return None

    def ciz():
        from liste_filtre_ui import satir_kolon_filtre_uygun

        once = tablo.selection()
        secili["anahtar"] = once[0] if once else secili["anahtar"]
        y = tablo.yview()
        tablo.delete(*tablo.get_children())
        gorunen = []
        for r in ham:
            if filtre_dict and not satir_kolon_filtre_uygun(r["values"], kolonlar, filtre_dict):
                continue
            tablo.insert("", "end", iid=r["_anahtar"], values=r["values"])
            gorunen.append(r)
        if secili["anahtar"] and tablo.exists(secili["anahtar"]):
            tablo.selection_set(secili["anahtar"])
            tablo.see(secili["anahtar"])
        try:
            tablo.yview_moveto(y[0])
        except tk.TclError:
            pass
        ozet_lbl.configure(text=_ozet(gorunen, ham))

    def bosalt():
        secili["anahtar"] = None
        ham.clear()
        tablo.delete(*tablo.get_children())
        ozet_lbl.configure(text="")

    def filtre_degisti():
        bosalt()
        yenile()

    def yenile():
        istek["n"] += 1
        bu = istek["n"]
        try:
            veri = rapor_oku(
                kapsam={"Demirbaş": "demirbas", "Ticari Stok": "ticari", "Tümü": "tumu"}[kapsam.get()],
                depo=None if depo.get() in ("", "Tümü") else depo.get(),
                durum=durum.kapsam(),
                sifir_goster=bool(sifir.get()),
                arama=arama.get().strip(),
                bakiye_tarihi=_tarih(tarih_e.get()),
            )
        except Exception as exc:
            bosalt()
            not_lbl.configure(text=f"Rapor okunamadı: {exc}")
            return
        if bu != istek["n"] or not tablo.winfo_exists():
            return
        ham.clear()
        for r in veri["satirlar"]:
            ham.append({
                **r,
                "_anahtar": f"{r['stok_id']}|{r['depo']}",
                "values": _degerler(r),
            })
        not_lbl.configure(text=veri["kapsam_notu"] + "  " + _bos(veri))
        ciz()

    def temizle():
        kapsam.set("Demirbaş")
        depo.set("Tümü")
        durum.sifirla()
        sifir.set(1)
        arama.delete(0, "end")
        tarih_e.delete(0, "end")
        filtre_dict.clear()
        try:
            sutun.temizle_hepsi()
        except Exception:
            pass
        filtre_degisti()

    def kolon_ayarlari():
        from stok_rapor_ui import _kolon_ayarlari

        pencere = _kolon_ayarlari(app, tablo, basliklar)
        eski = pencere.uygula

        def uygula():
            eski()
            sutun.gorunurluk_ayarla(_gorunen_kolonlar(tablo, kolonlar))
            ciz()

        for w in pencere.winfo_children():
            if isinstance(w, ttk.Button):
                w.configure(command=uygula)
        pencere.uygula = uygula
        return pencere

    def kart_ac():
        r = secili_satir()
        if not r:
            messagebox.showinfo("Kart", "Önce bir satır seçin.", parent=app)
            return
        from database.stok_service import StokService as SS
        from stok_ui import StokKartiDialog

        stok = SS.stok_getir(int(r["stok_id"]))
        if stok is None:
            messagebox.showwarning("Kart", "Stok kartı bulunamadı.", parent=app)
            return
        StokKartiDialog(app, stok=stok)

    def hareket_ac():
        r = secili_satir()
        if not r:
            messagebox.showinfo("Hareket", "Önce bir satır seçin.", parent=app)
            return
        from database.stok_service import StokService as SS
        from stok_ui import StokHareketleriDialog

        stok = SS.stok_getir(int(r["stok_id"]))
        if stok is None:
            messagebox.showwarning("Hareket", "Stok kartı bulunamadı.", parent=app)
            return
        StokHareketleriDialog(app, stok)

    def excel():
        from liste_filtre_ui import satir_kolon_filtre_uygun

        gorunen = [
            r for r in ham
            if not filtre_dict or satir_kolon_filtre_uygun(r["values"], kolonlar, filtre_dict)
        ]
        if not gorunen:
            messagebox.showinfo("Excel", "Aktarılacak satır yok.", parent=app)
            return
        yol = filedialog.asksaveasfilename(
            parent=app, defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")],
            initialfile="stok_demirbas_raporu.xlsx",
        )
        if not yol:
            return
        _excel(yol, gorunen, kolonlar=_gorunen_kolonlar(tablo, kolonlar), kapsam=kapsam_etiketi(durum.kapsam()))
        messagebox.showinfo("Excel", yol, parent=app)

    for metin, komut in (
        ("Yenile", yenile),
        ("Filtreleri temizle", temizle),
        ("Kartı Aç", kart_ac),
        ("Hareketleri Aç", hareket_ac),
        ("Excel", excel),
        ("Kolon Ayarları", kolon_ayarlari),
    ):
        tk_buton(alt, metin, komut, rol="ara").pack(side="left", padx=(0, 6))

    def izle():
        if not tablo.winfo_exists():
            return
        try:
            from database.stok_demirbas_rapor_service import imza

            yeni = imza()
        except Exception:
            yeni = None
        if yeni is not None and izle.son is not None and yeni != izle.son:
            yenile()
        if yeni is not None:
            izle.son = yeni
        try:
            app.after(8000, izle)
        except tk.TclError:
            pass

    izle.son = None
    kapsam.bind("<<ComboboxSelected>>", lambda _e: filtre_degisti())
    depo.bind("<<ComboboxSelected>>", lambda _e: filtre_degisti())
    sifir.trace_add("write", lambda *_a: filtre_degisti())
    arama.bind("<Return>", lambda _e: filtre_degisti())
    tarih_e.bind("<Return>", lambda _e: filtre_degisti())
    tablo.bind("<Double-1>", lambda _e: kart_ac())
    yenile()
    izle()


def _tarih(metin: str):
    t = (metin or "").strip()
    if not t:
        return None
    return datetime.strptime(t, "%d.%m.%Y").date()


def _sayi(v):
    if v is None:
        return ""
    return f"{v:,.4f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _para(v):
    if v is None:
        return ""
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _degerler(r: dict) -> tuple:
    acilis = r["acilis"].strftime("%d.%m.%Y") if r.get("acilis") else ""
    return (
        r["kod"], r["ad"], r["kart_turu"], r["sinif"], r["grup"], r["depo"], r["birim"],
        _sayi(r["devir"]), _sayi(r["giris"]), _sayi(r["cikis"]), _sayi(r["kalan"]),
        r["durum"], _para(r["deger"]), r["pb"], acilis,
    )


def _bos(veri: dict) -> str:
    s = veri["sayim"]
    if veri["satirlar"]:
        return f"Taranan kart {s['taranan']}. Demirbaş {s['demirbas']}, ticari {s['ticari']}."
    if s["demirbas"] == 0:
        return (
            "Demirbaş kartı yok. Taranan: kart türü Demirbaş, muhasebe stok/maliyet kodu 2…, "
            f"işaretli demirbaş grubu. {s['taranan']} stok kartında eşleşme yok. "
            "Ticari mallar ada bakılarak demirbaş yapılmadı."
        )
    return "Filtreye uyan satır yok. Filtreleri temizleyerek tüm demirbaş kartlarına bakın."


def _ozet(gorunen: list[dict], ham: list[dict]) -> str:
    kartlar: dict[str, set] = {}
    birim: dict[tuple, object] = {}
    deger: dict[str, object] = {}
    for r in gorunen:
        kartlar.setdefault(r["sinif"], set()).add(r["stok_id"])
        anahtar = (r["sinif"], r["birim"] or "")
        birim[anahtar] = birim.get(anahtar, 0) + r["kalan"]
        if r["deger"] is not None:
            deger[r["sinif"]] = deger.get(r["sinif"], 0) + r["deger"]
    parca = [f"Görünen satır {len(gorunen)} / {len(ham)}"]
    for sinif, ids in kartlar.items():
        parca.append(f"{sinif} kart {len(ids)}")
    for (sinif, b), t in sorted(birim.items(), key=lambda x: x[0]):
        parca.append(f"{sinif} {b or 'birimsiz'} {_sayi(t)}")
    for sinif, t in deger.items():
        parca.append(f"{sinif} değer {_para(t)} TRY")
    return " · ".join(parca)


def _gorunen_kolonlar(tablo, kolonlar) -> list[str]:
    gorunen = tablo["displaycolumns"]
    if gorunen in ("#all", ("#all",)):
        return list(kolonlar)
    return [k for k in kolonlar if k in set(gorunen)]


def _excel(yol: str, satirlar: list[dict], kolonlar=None, kapsam: str | None = None) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Stok ve Demirbaş"
    secili = [(k, b) for k, b, *_ in KOLONLAR if kolonlar is None or k in kolonlar]
    bas = 1
    if kapsam:
        ws.append([f"Stok kapsamı: {kapsam}"])
        bas = 2
    ws.append(["Kaynak kart id", *[b for _k, b in secili]])
    for r in satirlar:
        ws.append([r["stok_id"], *[(r[k] or None) if k == "pb" else r[k] for k, _b in secili]])
    bicimler = {"devir": "#,##0.0000", "giris": "#,##0.0000", "cikis": "#,##0.0000", "kalan": "#,##0.0000",
                "deger": "#,##0.00", "acilis": "DD.MM.YYYY"}
    for i, (k, _b) in enumerate(secili, start=2):
        if k not in bicimler:
            continue
        for (h,) in ws.iter_rows(min_row=bas + 1, min_col=i, max_col=i):
            if k != "acilis" or isinstance(h.value, date):
                h.number_format = bicimler[k]
    wb.save(yol)
