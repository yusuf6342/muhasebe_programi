"""Stok Sayım Fişi belge formu — EvoBulut tipi: fiş başlığı + boş satır tablosu + sekmeler.

Yeni fişin satır tablosu BOŞ başlar: stok kartları kendiliğinden eklenmez. Kullanıcı ürünleri isimle / kodla /
barkodla seçer (Ürün Ekle), sayılan miktarı hücreye yazar. Tüm depo sayımı için ayrı, açık bir
«Depo Ürünlerini Getir» işlemi vardır; sayılmayan ürün sıfır kabul edilmez.

Akış: Kaydet (Taslak) belge numarasını üretir ve stoku DEĞİŞTİRMEZ → Onayla / Uygula önizleme sonrası farkları bir kez
uygular (giriş / çıkış stok fişleri ana sayıma bağlı oluşur).
"""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from tkinter import messagebox, simpledialog, ttk

from satis_tema import ACIK_BG, IKINCIL, LACIVERT, font, treeview_stil
from stok_sayim_liste_ui import kompakt_ust, kucuk_buton

_SIFIR = Decimal("0")

KOLONLAR: tuple[tuple[str, str, int], ...] = (
    ("kod", "Kod / Barkod", 175),
    ("ad", "Ürün Adı", 250),
    ("birim", "Birim", 55),
    ("pc", "PC Miktarı", 85),
    ("sayilan", "Sayılan Miktar", 105),
    ("fark", "Fark", 70),
    ("yon", "Yön", 70),
    ("maliyet", "Birim Maliyet", 95),
    ("tutar", "Fark Tutarı (TL)", 110),
    ("durum", "Durum", 80),
    ("kaldir", "Satırı Kaldır", 90),
)
_SAGA = ("pc", "sayilan", "fark", "maliyet", "tutar")


def _bicim():
    import stoklar_ui as su

    return su._para, su._miktar_tr


# ------------------------------------------------------------------------------------------ modal sarmalayıcılar
def sor_metin(baslik: str, soru: str, parent, ilk: str = "") -> str | None:
    return simpledialog.askstring(baslik, soru, parent=parent, initialvalue=ilk)


def sor_kaydedilmemis(parent) -> str:
    """Kaydedilmemiş değişiklik: 'kaydet' | 'vazgec' (kaydetmeden çık) | 'kal'."""
    c = messagebox.askyesnocancel(
        "Kaydedilmemiş değişiklik",
        "Sayım fişinde kaydedilmemiş değişiklikler var.\n\n"
        "Evet = Kaydet (Taslak) ve listeye dön\nHayır = Vazgeç (değişiklikler atılır)\nİptal = Formda kal",
        parent=parent)
    if c is None:
        return "kal"
    return "kaydet" if c else "vazgec"


def _sayi(metin: str) -> Decimal:
    m = (metin or "").strip().replace(" ", "")
    if "," in m:
        m = m.replace(".", "").replace(",", ".")
    return Decimal(m)


# ------------------------------------------------------------------------------------------ ürün seçim penceresi
def urun_secim_penceresi(app, depo_id_fn, zaman_fn, fiste_mi, ekle_fn, ilk_metin: str = "") -> tk.Toplevel:
    """Ürün adı (kısmi / Türkçe) veya barkod / kod ile arama; tek tek veya çoklu seçip fişe ekler."""
    from database.stok_sayim_service import StokSayimService

    para, miktar = _bicim()
    pen = tk.Toplevel(app)
    pen.title("Ürün Ekle — sayım fişine")
    pen.geometry("900x520")
    pen.configure(bg=ACIK_BG)
    pen.transient(app)
    ust = tk.Frame(pen, bg=ACIK_BG)
    ust.pack(fill="x", padx=12, pady=(10, 4))
    tk.Label(ust, text="Ürün adı / stok kodu / barkod:", bg=ACIK_BG).pack(side="left")
    ara_e = ttk.Entry(ust, width=40)
    ara_e.pack(side="left", padx=6)
    ara_e.insert(0, ilk_metin)
    durum_lbl = tk.Label(pen, text="En az 2 karakter yazın; sıfır / eksi stoklu ve pasif kartlar da bulunur.",
                         bg=ACIK_BG, fg=IKINCIL, anchor="w")
    durum_lbl.pack(fill="x", padx=12)
    cer = ttk.Frame(pen)
    alt = tk.Frame(pen, bg=ACIK_BG)
    alt.pack(side="bottom", fill="x", padx=12, pady=8)
    cer.pack(fill="both", expand=True, padx=12, pady=6)
    kol = (("kod", "Kod", 100), ("barkod", "Barkod", 120), ("ad", "Ürün Adı", 330), ("birim", "Birim", 55),
           ("pc", "PC Miktarı", 85), ("not", "Kart / Fiş", 80))
    tablo = ttk.Treeview(cer, columns=[k for k, _b, _w in kol], show="headings", selectmode="extended")
    treeview_stil(tablo)
    for k, b, w in kol:
        tablo.heading(k, text=b)
        tablo.column(k, width=w, minwidth=40, anchor="e" if k == "pc" else "w")
    tablo.pack(side="left", fill="both", expand=True)
    ttk.Scrollbar(cer, orient="vertical", command=tablo.yview).pack(side="right", fill="y")
    kayit: dict[str, dict] = {}
    zamanlayici = {"id": None}

    def ara(_e=None) -> None:
        metin = ara_e.get().strip()
        for i in tablo.get_children():
            tablo.delete(i)
        kayit.clear()
        if len(metin.replace(" ", "")) < 2:
            durum_lbl.configure(text="En az 2 karakter yazın.")
            return
        depo, zaman = depo_id_fn(), zaman_fn()
        try:
            sonuc = []
            tam = StokSayimService.urun_bul(metin, depo, zaman)      # tam barkod / kod önce
            if tam is not None:
                sonuc.append(tam)
            for r in StokSayimService.urun_ara(metin, depo, 100, zaman):
                if all(r["stok_id"] != x["stok_id"] for x in sonuc):
                    sonuc.append(r)
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Ürün Ara", str(hata), parent=pen)
            return
        for r in sonuc:
            iid = str(r["stok_id"])
            if iid in kayit:
                continue
            etiket = "Fişte" if fiste_mi(r["stok_id"]) else ("" if r.get("aktif", True) else "Pasif")
            tablo.insert("", "end", iid=iid, values=(r["urun_kodu"], r.get("barkod") or "", r["urun_adi"],
                                                     r["birim"], miktar(r["sistem_miktar"]), etiket))
            kayit[iid] = r
        durum_lbl.configure(text=(f"{len(sonuc)} ürün bulundu — seçip «Seçilenleri Fişe Ekle» (çoklu seçim: Ctrl/Shift)."
                                  if sonuc else f"«{metin}» ile eşleşen stok kartı bulunamadı."))
        if sonuc:
            ilk = tablo.get_children()[0]
            tablo.selection_set(ilk)
            tablo.focus(ilk)

    def gecikmeli_ara(_e=None) -> None:
        if zamanlayici["id"]:
            pen.after_cancel(zamanlayici["id"])
        zamanlayici["id"] = pen.after(350, ara)

    def ekle(kapat: bool = False) -> int:
        secilen = list(tablo.selection())
        if not secilen:
            messagebox.showinfo("Ürün Ekle", "Önce listeden ürün seçin.", parent=pen)
            return 0
        eklenen = 0
        fistekiler = []
        for iid in secilen:
            r = kayit[iid]
            if fiste_mi(r["stok_id"]):
                fistekiler.append(r["urun_kodu"])
                continue
            ekle_fn(r)
            eklenen += 1
            vals = list(tablo.item(iid, "values"))
            vals[5] = "Fişte"
            tablo.item(iid, values=vals)
        ek = f" · {len(fistekiler)} ürün zaten fişte (tekrar eklenmedi)" if fistekiler else ""
        durum_lbl.configure(text=f"{eklenen} ürün fişe eklendi{ek}.")
        if kapat and (eklenen or fistekiler):
            pen.destroy()
        return eklenen

    ara_btn = kucuk_buton(ust, "Ara", ara, "ara")
    ara_btn.pack(side="left")
    ara_e.bind("<Return>", ara)
    ara_e.bind("<KeyRelease>", lambda e: gecikmeli_ara() if e.keysym not in ("Return", "Tab") else None)
    tablo.bind("<Double-1>", lambda _e: ekle(False))
    tablo.bind("<Return>", lambda _e: ekle(False))
    kucuk_buton(alt, "Seçilenleri Fişe Ekle", lambda: ekle(False), "kaydet").pack(side="left")
    kucuk_buton(alt, "Ekle ve Kapat", lambda: ekle(True), "duzenle").pack(side="left", padx=8)
    kucuk_buton(alt, "Kapat", pen.destroy, "geri").pack(side="right")
    pen.ara_e, pen.tablo, pen.ara, pen.ekle, pen.kayit = ara_e, tablo, ara, ekle, kayit
    if ilk_metin:
        pen.after(30, ara)
    pen.after(50, ara_e.focus_set)
    return pen


# ------------------------------------------------------------------------------------------ form
def sayim_fis_formu_goster(app, fis_id: int | None = None, *, onayla_hemen: bool = False) -> tk.Frame:
    from database.models.stok_sayim import DURUM_TASLAK
    from database.stok_service import StokService
    from database.stok_sayim_service import (
        MALIYET_KULLANICI,
        SayimReferansDegistiHatasi,
        SayimUygulanmisHatasi,
        StokSayimService,
    )
    from sube_ui import sube_secim_hazirla
    import stoklar_ui as su

    para, miktar = _bicim()
    StokSayimService.schema_hazirla()
    if fis_id:
        try:
            fis0 = StokSayimService.getir(int(fis_id))
        except ValueError as hata:
            messagebox.showerror("Sayım Fişi", str(hata), parent=app)
            return su.stok_sayim_goster(app)
        if fis0["durum"] != DURUM_TASLAK:                    # uygulanmış / iptal fiş: sekmeli detay penceresi
            kok = su.stok_sayim_goster(app)
            su._sayim_fis_detay_penceresi(app, int(fis_id), lambda: None)
            return kok
    else:
        fis0 = None

    durum = {"fis_id": int(fis_id) if fis_id else None, "fis_no": "", "zaman": datetime.now(), "kirli": False,
             "yukleniyor": True}
    satir_veri: dict[str, dict] = {}

    def liste_ac():
        return su.stok_sayim_goster(app)

    kok = kompakt_ust(app, "SAYIM FİŞİ", "Yeni sayım fişi · kaydedilmedi", None)
    # ------------------------------------------------ düğme çubuğu (üstte: küçük pencerede de görünür)
    arac = tk.Frame(kok, bg=ACIK_BG)
    arac.pack(fill="x", padx=12, pady=(6, 2))
    # ------------------------------------------------ fiş başlığı
    baslik_f = tk.Frame(kok, bg=ACIK_BG, highlightbackground="#C9D3E0", highlightthickness=1)
    baslik_f.pack(fill="x", padx=12, pady=(2, 4))

    def alan(r, c, ad, w, span=1):
        tk.Label(baslik_f, text=ad, bg=ACIK_BG, fg=IKINCIL, font=font(9, root=app)).grid(
            row=r, column=c * 2, sticky="e", padx=(8, 3), pady=3)
        w.grid(row=r, column=c * 2 + 1, sticky="w", padx=(0, 8), pady=3, columnspan=span)
        return w

    no_lbl = tk.Label(baslik_f, text="Kaydedilince oluşacak", bg=ACIK_BG, fg=LACIVERT, font=font(10, "bold", app))
    alan(0, 0, "Belge No:", no_lbl)
    baslik_var, aciklama_var, tarih_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
    baslik_e = alan(0, 1, "Sayım Başlığı:", ttk.Entry(baslik_f, width=34, textvariable=baslik_var))
    tarih_e = alan(0, 2, "Tarih:", ttk.Entry(baslik_f, width=12, textvariable=tarih_var))
    tarih_var.set(date.today().strftime("%d.%m.%Y"))
    saat_lbl = tk.Label(baslik_f, text="", bg=ACIK_BG, fg=LACIVERT, font=font(10, "bold", app))
    alan(0, 3, "Saat (PC referansı):", saat_lbl)
    sube_cb, sube_map = sube_secim_hazirla(baslik_f, fis0["sube_id"] if fis0 else None)
    alan(1, 0, "Şube:", sube_cb)
    depolar = StokService.depolar()
    depo_map = {d.ad: d for d in depolar}
    depo_cb = ttk.Combobox(baslik_f, values=list(depo_map), state="readonly", width=24)
    if depolar:
        depo_cb.set(depolar[0].ad)
    alan(1, 1, "Depo:", depo_cb)
    aciklama_e = alan(1, 2, "Açıklama:", ttk.Entry(baslik_f, width=52, textvariable=aciklama_var), span=3)

    # ------------------------------------------------ alt şerit önce paketlenir (tablo ne kadar büyürse büyüsün görünür)
    para_f = tk.Frame(kok, bg="#F3F6FA", highlightbackground="#C9D3E0", highlightthickness=1)
    para_f.pack(side="bottom", fill="x", padx=12, pady=(2, 6))
    giris_lbl = tk.Label(para_f, bg="#F3F6FA", fg="#1B6B3A", font=font(10, "bold", app))
    giris_lbl.pack(side="left", padx=(10, 16), pady=4)
    cikis_lbl = tk.Label(para_f, bg="#F3F6FA", fg="#B42318", font=font(10, "bold", app))
    cikis_lbl.pack(side="left", padx=(0, 16))
    net_lbl = tk.Label(para_f, bg="#F3F6FA", fg=LACIVERT, font=font(12, "bold", app))
    net_lbl.pack(side="left", padx=(0, 16))
    eksik_lbl = tk.Label(para_f, bg="#F3F6FA", fg="#B54708", font=font(9, "bold", app))
    eksik_lbl.pack(side="left")
    sayac_lbl = tk.Label(para_f, bg="#F3F6FA", fg=IKINCIL, font=font(9, root=app))
    sayac_lbl.pack(side="right", padx=10)

    defter = ttk.Notebook(kok)
    defter.pack(fill="both", expand=True, padx=12, pady=(0, 2))
    sekme_satir = tk.Frame(defter, bg=ACIK_BG)
    sekme_fis = tk.Frame(defter, bg=ACIK_BG)
    sekme_para = tk.Frame(defter, bg=ACIK_BG)
    defter.add(sekme_satir, text="Satırlar")
    defter.add(sekme_fis, text="Oluşan Giriş/Çıkış Fişleri")
    defter.add(sekme_para, text="Parasal Özet / Muhasebe Durumu")

    # ---- Satırlar sekmesi
    hizli = tk.Frame(sekme_satir, bg=ACIK_BG)
    hizli.pack(fill="x", padx=2, pady=(4, 2))
    tk.Label(hizli, text="Barkod / Stok Kodu:", bg=ACIK_BG).pack(side="left")
    barkod_e = ttk.Entry(hizli, width=26)
    barkod_e.pack(side="left", padx=6)
    ipucu = tk.Label(hizli, text="Sayılan Miktar hücresine tıklayıp yazın; Enter sonraki satıra geçer. "
                                 "Boş = sayılmadı · 0 = gerçek sıfır.", bg=ACIK_BG, fg=IKINCIL, font=font(9, root=app))
    ipucu.pack(side="left", padx=10)
    cer = ttk.Frame(sekme_satir)
    cer.pack(fill="both", expand=True, padx=2, pady=2)
    tablo = ttk.Treeview(cer, columns=[k for k, _b, _w in KOLONLAR], show="headings", selectmode="browse")
    treeview_stil(tablo)
    for k, b, w in KOLONLAR:
        tablo.heading(k, text=b)
        tablo.column(k, width=w, minwidth=45, anchor="e" if k in _SAGA else ("center" if k == "kaldir" else "w"))
    dikey = ttk.Scrollbar(cer, orient="vertical", command=tablo.yview)
    yatay = ttk.Scrollbar(cer, orient="horizontal", command=tablo.xview)
    tablo.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
    cer.grid_rowconfigure(0, weight=1)
    cer.grid_columnconfigure(0, weight=1)
    tablo.grid(row=0, column=0, sticky="nsew")
    dikey.grid(row=0, column=1, sticky="ns")
    yatay.grid(row=1, column=0, sticky="ew")
    tablo.tag_configure("fazla", foreground="#1B6B3A")
    tablo.tag_configure("eksik", foreground="#B42318")
    tablo.tag_configure("sayilmadi", foreground="#7B8794")
    bos_ipucu = tk.Label(cer, text="Satır tablosu boş.\n«Ürün Ekle / Ürün Listesi» ile sayılan ürünleri ekleyin.",
                         bg="white", fg=IKINCIL, font=font(11, root=app), justify="center")

    # ---- Oluşan fişler sekmesi
    fis_not = tk.Label(sekme_fis, text="", bg=ACIK_BG, fg=IKINCIL, justify="left", anchor="w", wraplength=1000)
    fis_not.pack(fill="x", padx=8, pady=(8, 4))
    kf = (("belge", "Belge No", 190), ("tarih", "Tarih", 90), ("tur", "Tür", 150), ("tutar", "Tutar (TL)", 120),
          ("durum", "Durum", 260), ("satir", "Satır", 60))
    fis_tablo = ttk.Treeview(sekme_fis, columns=[k for k, _b, _w in kf], show="headings", height=4)
    treeview_stil(fis_tablo)
    for k, b, w in kf:
        fis_tablo.heading(k, text=b)
        fis_tablo.column(k, width=w, minwidth=40, anchor="e" if k in ("tutar", "satir") else "w")
    fis_tablo.pack(fill="x", padx=8)

    def _fis_ac_dene():
        messagebox.showinfo("Stok Fişi", "Stok fişleri Onayla / Uygula sonrası oluşur ve o zaman açılabilir.",
                            parent=app)

    kucuk_buton(sekme_fis, "Fişi Aç", _fis_ac_dene, "duzenle").pack(anchor="w", padx=8, pady=6)

    # ---- Parasal özet sekmesi
    para_txt = tk.Label(sekme_para, text="", bg=ACIK_BG, justify="left", anchor="nw", font=font(11, root=app),
                        wraplength=1000)
    para_txt.pack(fill="both", expand=True, padx=14, pady=12)

    # ------------------------------------------------------------------ yardımcılar
    def kirli() -> None:
        if not durum["yukleniyor"]:
            durum["kirli"] = True

    def _depo():
        return depo_map.get(depo_cb.get())

    def _fark(v: dict) -> Decimal:
        return v["sayilan_miktar"] * v.get("carpan", Decimal("1")) - v["sistem_miktar"]

    def _hucre_degerleri(v: dict) -> tuple:
        kod = v["kod"] + (f" / {v['barkod']}" if v.get("barkod") else "")
        if v["sayilan_miktar"] is None:
            return (kod, v["ad"], v["birim"], miktar(v["sistem_miktar"]), "", "", "", "", "", "Sayılmadı", "✕ Kaldır")
        fark = _fark(v)
        tutar = v.get("tutar")
        if fark == 0:
            tutar_m = para(0)
        elif tutar is None:
            tutar_m = "Maliyet yok"
        else:
            tutar_m = ("+" if tutar > 0 else "") + para(tutar)
        maliyet = v.get("birim_maliyet_goster")
        return (
            kod, v["ad"], v["birim"], miktar(v["sistem_miktar"]),
            miktar(v["sayilan_miktar"]) + (f" {v['birim_girilen']}" if v.get("birim_girilen") else ""),
            miktar(fark), {"SAYIM GİRİŞ": "Giriş", "SAYIM ÇIKIŞ": "Çıkış"}.get(v.get("yon") or "", "—"),
            para(maliyet) if maliyet is not None else "", tutar_m,
            "Fazla" if fark > 0 else ("Eksik" if fark < 0 else "Eşit"), "✕ Kaldır")

    def _etiket(v: dict) -> tuple:
        if v["sayilan_miktar"] is None:
            return ("sayilmadi",)
        f = _fark(v)
        return ("fazla",) if f > 0 else (("eksik",) if f < 0 else ())

    def _tutar_hesapla(v: dict) -> None:
        v["tutar"], v["maliyet_eksik"], v["yon"], v["birim_maliyet_goster"] = None, False, "", None
        depo = _depo()
        if v["sayilan_miktar"] is None or depo is None:
            return
        fark = _fark(v)
        try:
            t = StokSayimService.tutar_tahmini(v["stok_id"], depo.id, fark, v.get("birim_maliyet"),
                                               v.get("maliyet_kaynagi"))
        except ValueError:
            t = {"tutar": None, "maliyet_eksik": fark != 0, "yon": ""}
        v["tutar"], v["maliyet_eksik"], v["yon"] = t["tutar"], bool(t["maliyet_eksik"]), t["yon"]
        if fark > 0:
            v["birim_maliyet_goster"] = v.get("birim_maliyet")
        elif fark < 0 and t["tutar"] is not None:
            v["birim_maliyet_goster"] = abs(Decimal(str(t["tutar"])) / fark)

    def satir_goster(iid: str) -> None:
        v = satir_veri[iid]
        _tutar_hesapla(v)
        tablo.item(iid, values=_hucre_degerleri(v), tags=_etiket(v))

    def ozet_yenile() -> None:
        satirlar = list(satir_veri.values())
        sayilan = [s for s in satirlar if s["sayilan_miktar"] is not None]
        fark_n = sum(1 for s in sayilan if _fark(s) != 0)
        giris = sum((s["tutar"] for s in sayilan if s.get("tutar") and s["tutar"] > 0), _SIFIR)
        cikis = sum((-s["tutar"] for s in sayilan if s.get("tutar") and s["tutar"] < 0), _SIFIR)
        eksik = sum(1 for s in sayilan if s.get("maliyet_eksik"))
        net = giris - cikis
        giris_lbl.configure(text=f"Toplam Sayım Giriş Tutarı: {para(giris)} TL")
        cikis_lbl.configure(text=f"Toplam Sayım Çıkış Tutarı: {para(cikis)} TL")
        net_lbl.configure(text=f"NET SAYIM FARKI: {'+' if net > 0 else ''}{para(net)} TL",
                          fg="#1B6B3A" if net > 0 else ("#B42318" if net < 0 else LACIVERT))
        eksik_lbl.configure(text=f"⚠ {eksik} satırda maliyet eksik — toplam tamamlanmadı" if eksik else "")
        sayac_lbl.configure(text=f"Toplam {len(satirlar)} satır · Sayılan {len(sayilan)} · "
                                 f"Sayılmayan {len(satirlar) - len(sayilan)} · Fark {fark_n}")
        # boş tablo ipucu
        if satirlar:
            bos_ipucu.place_forget()
        else:
            bos_ipucu.place(relx=0.5, rely=0.45, anchor="center")
        # oluşan fişler (planlanan) sekmesi
        for i in fis_tablo.get_children():
            fis_tablo.delete(i)
        no = durum["fis_no"] or "Kaydedilince"
        gir_n = sum(1 for s in sayilan if _fark(s) > 0)
        cik_n = sum(1 for s in sayilan if _fark(s) < 0)
        tarih_m = tarih_var.get()
        if gir_n:
            fis_tablo.insert("", "end", values=(f"{no}/G", tarih_m, "Sayım Giriş Fişi", para(giris),
                                                "Planlandı — uygulanınca oluşur", gir_n))
        if cik_n:
            fis_tablo.insert("", "end", values=(f"{no}/C", tarih_m, "Sayım Çıkış Fişi", para(cikis),
                                                "Planlandı — uygulanınca oluşur", cik_n))
        fis_not.configure(text=(
            "Giriş / çıkış stok fişleri ana sayım belgesine bağlı ve ayrı numaralarla Onayla / Uygula sonrası oluşur. "
            "Fark çıkmayan sayımda boş fiş oluşturulmaz. Taslak stoku değiştirmez."
            + ("" if gir_n or cik_n else "  (Şu an giriş / çıkış üretecek fark yok.)")))
        para_txt.configure(text="\n".join([
            f"Sayım Giriş Tutarı (fazla, giriş maliyetiyle): {para(giris)} TL",
            f"Sayım Çıkış Tutarı (eksik, FIFO maliyetiyle): {para(cikis)} TL",
            f"NET SAYIM FARKI: {'+' if net > 0 else ''}{para(net)} TL",
            "",
            "Bu tutarlar önizlemedir; uygulandığında stok hareketinden kesinleşir. Sayılmayan ürün işlenmez.",
            "Muhasebe: Onayla / Uygula muhasebe kaydı OLUŞTURMAZ. Uygulamadan sonra fiş ayrıntısındaki «Muhasebe Durumu» "
            "sekmesinden «Muhasebe Fişi Hazırla» ile mahsup taslağı (fazla: 153 B / 397 A; noksan: 197 B / 153 A) "
            "hazırlanır; sonuçlandırma kullanıcı onayıyla yapılır. Cari seçimi gerekmez.",
            "Bilanço bilgi kutusu ve stok değeri sayım farkını ikinci kez toplamaz.",
        ]))

    def fiste_mi(stok_id) -> bool:
        return str(int(stok_id)) in satir_veri

    def satir_ekle(r: dict, *, sayilan=None, maliyet=None, kaynak=None, odak: bool = False) -> str:
        iid = str(int(r["stok_id"]))
        if iid in satir_veri:                                   # aynı ürün aynı fişte çoğalmaz
            return iid
        birim = r.get("birim") or "Adet"
        satir_veri[iid] = {
            "stok_id": int(r["stok_id"]), "kod": r["urun_kodu"], "barkod": r.get("barkod") or "",
            "ad": r["urun_adi"], "birim": birim,
            "sistem_miktar": Decimal(str(r.get("sistem_miktar") or 0)),
            "sayilan_miktar": None, "carpan": Decimal("1"),
        }
        tablo.insert("", "end", iid=iid, values=())
        if sayilan is not None:
            satir_veri[iid]["sayilan_miktar"] = Decimal(str(sayilan))
            if maliyet is not None:
                satir_veri[iid]["birim_maliyet"] = Decimal(str(maliyet))
                satir_veri[iid]["maliyet_kaynagi"] = kaynak
        satir_goster(iid)
        kirli()
        ozet_yenile()
        if odak:
            tablo.selection_set(iid)
            tablo.see(iid)
        return iid

    # ------------------------------------------------------------------ sayılan miktar (hücre içi giriş)
    editor = {"e": None, "iid": None}

    def editor_kapat(kaydet: bool = True, sonraki: bool = False) -> None:
        e, iid = editor["e"], editor["iid"]
        if e is None:
            return
        editor["e"] = editor["iid"] = None
        metin = e.get()
        e.destroy()
        if kaydet and iid in satir_veri:
            sayilan_ayarla(iid, metin)
        if sonraki and iid in satir_veri:
            cocuklar = tablo.get_children()
            i = cocuklar.index(iid) + 1
            if i < len(cocuklar):
                tablo.selection_set(cocuklar[i])
                tablo.see(cocuklar[i])
                tablo.after_idle(lambda: sayilan_duzenle(cocuklar[i]))

    def sayilan_duzenle(iid: str, ilk: str | None = None) -> None:
        if iid not in satir_veri:
            return
        editor_kapat(True)
        tablo.selection_set(iid)
        tablo.see(iid)
        kutu = tablo.bbox(iid, "sayilan")
        if not kutu:
            tablo.update_idletasks()
            kutu = tablo.bbox(iid, "sayilan")
        v = satir_veri[iid]
        mevcut = "" if v["sayilan_miktar"] is None else miktar(v["sayilan_miktar"])
        if not kutu:                                            # görünmeyen satır / pencere: iletişim kutusuyla gir
            yeni = sor_metin("Sayılan Miktar", f"{v['kod']} — {v['ad']}\nPC: {miktar(v['sistem_miktar'])} {v['birim']}\n"
                             "Sayılan miktar (boş = sayılmadı, 0 = sayıldı ve yok):", app, mevcut)
            if yeni is not None:
                sayilan_ayarla(iid, yeni)
            return
        x, y, w, h = kutu
        e = ttk.Entry(tablo, justify="right")
        e.insert(0, mevcut if ilk is None else ilk)
        e.place(x=x, y=y, width=max(w, 90), height=h)
        e.focus_set()
        e.select_range(0, "end") if ilk is None else e.icursor("end")
        editor["e"], editor["iid"] = e, iid
        e.bind("<Return>", lambda _e: editor_kapat(True, True))
        e.bind("<KP_Enter>", lambda _e: editor_kapat(True, True))
        e.bind("<Escape>", lambda _e: editor_kapat(False))
        e.bind("<FocusOut>", lambda _e: editor_kapat(True))
        e.bind("<Tab>", lambda _e: (editor_kapat(True, True), "break")[1])

    def sayilan_ayarla(iid: str, metin: str, *, sor: bool = True) -> bool:
        """Sayılan miktarı yazar. Boş → sayılmadı; 0 → gerçek sıfır; negatif/geçersiz reddedilir."""
        v = satir_veri[iid]
        metin = (metin or "").strip()
        if not metin:
            v["sayilan_miktar"] = None
            v.pop("birim_maliyet", None)
            v.pop("maliyet_kaynagi", None)
        else:
            try:
                d = _sayi(metin)
            except Exception:  # noqa: BLE001
                messagebox.showerror("Miktar", "Geçersiz sayı.", parent=app)
                return False
            if d < 0:
                messagebox.showerror("Miktar", "Sayılan miktar negatif olamaz.", parent=app)
                return False
            v["sayilan_miktar"] = d
            if _fark(v) <= 0:
                v.pop("birim_maliyet", None)
                v.pop("maliyet_kaynagi", None)
        kirli()
        satir_goster(iid)
        ozet_yenile()
        if sor and v["sayilan_miktar"] is not None and _fark(v) > 0 and not v.get("birim_maliyet"):
            fazla_maliyeti_belirle(iid)
        return True

    def fazla_maliyeti_belirle(iid: str, *, sor_her_zaman: bool = False) -> bool:
        """Sayım fazlasında maliyet: önerilen son lot / son alış maliyeti otomatik gelir, yoksa kullanıcıdan istenir."""
        from database.satis_siparisi_service import decimal as sayi_coz

        v = satir_veri[iid]
        depo = _depo()
        oneri = StokSayimService.maliyet_onerisi(v["stok_id"], depo.id if depo else None)
        if oneri and not sor_her_zaman:
            v["birim_maliyet"], v["maliyet_kaynagi"] = oneri["birim_maliyet"], oneri["kaynak"]
            satir_goster(iid)
            ozet_yenile()
            return True
        if oneri:
            bilgi = (f"Önerilen birim maliyet: {para(oneri['birim_maliyet'])}\nKaynak: {oneri['kaynak']} — "
                     f"{oneri['aciklama']}\n\nÖneriyi kabul edin veya başka bir maliyet girin:")
            ilk = f"{oneri['birim_maliyet']:f}"
        else:
            bilgi = ("Bu ürün için geçerli maliyet bulunamadı (lot / alış yok).\n"
                     "Sayım fazlası için birim maliyet girmeniz zorunludur:")
            ilk = ""
        while True:
            metin = sor_metin("Sayım Fazlası Maliyeti", bilgi, app, ilk)
            if metin is None:
                return False
            try:
                maliyet = sayi_coz(metin, "Birim maliyet")
            except ValueError as hata:
                messagebox.showerror("Maliyet", str(hata), parent=app)
                continue
            if maliyet <= 0:
                messagebox.showerror("Maliyet", "Sayım fazlası 0 maliyetle stoğa alınamaz.", parent=app)
                continue
            break
        kaynak = oneri["kaynak"] if oneri and maliyet == oneri["birim_maliyet"] else MALIYET_KULLANICI
        v["birim_maliyet"], v["maliyet_kaynagi"] = maliyet, kaynak
        kirli()
        satir_goster(iid)
        ozet_yenile()
        return True

    def satir_kaldir(iid: str | None = None, *, sor: bool = True) -> None:
        if iid is None:
            sec = tablo.selection()
            if not sec:
                messagebox.showinfo("Satırı Kaldır", "Önce kaldırılacak satırı seçin.", parent=app)
                return
            iid = sec[0]
        v = satir_veri.get(iid)
        if v is None:
            return
        if sor and v["sayilan_miktar"] is not None and not messagebox.askyesno(
                "Satırı Kaldır", f"{v['kod']} — {v['ad']} satırı (sayılan {miktar(v['sayilan_miktar'])}) fişten "
                "kaldırılsın mı?", parent=app):
            return
        editor_kapat(False)
        satir_veri.pop(iid, None)
        tablo.delete(iid)
        kirli()
        ozet_yenile()

    # ------------------------------------------------------------------ tablo olayları
    def tikla(olay) -> None:
        if tablo.identify_region(olay.x, olay.y) != "cell":
            return
        iid = tablo.identify_row(olay.y)
        kolon = tablo.identify_column(olay.x)
        if not iid:
            return
        ad = KOLONLAR[int(kolon.replace("#", "")) - 1][0]
        if ad == "sayilan":
            tablo.after_idle(lambda: sayilan_duzenle(iid))
        elif ad == "kaldir":
            tablo.after_idle(lambda: satir_kaldir(iid))

    def cift_tikla(olay) -> None:
        iid = tablo.identify_row(olay.y)
        if not iid or iid not in satir_veri:
            return
        kolon = KOLONLAR[int(tablo.identify_column(olay.x).replace("#", "")) - 1][0]
        v = satir_veri[iid]
        if kolon == "maliyet" and v["sayilan_miktar"] is not None and _fark(v) > 0:
            fazla_maliyeti_belirle(iid, sor_her_zaman=True)
        elif kolon not in ("sayilan", "kaldir"):
            from stok_raporlari_ui import stok_karti_ac

            stok_karti_ac(app, {"stok_id": v["stok_id"]})

    def tus(olay) -> None:
        sec = tablo.selection()
        if not sec or editor["e"] is not None:
            return
        if olay.char and (olay.char.isdigit() or olay.char in ",."):
            sayilan_duzenle(sec[0], olay.char)
        elif olay.keysym == "Delete":
            satir_kaldir(sec[0])

    tablo.bind("<ButtonRelease-1>", tikla)
    tablo.bind("<Double-1>", cift_tikla)
    tablo.bind("<Return>", lambda _e: tablo.selection() and sayilan_duzenle(tablo.selection()[0]))
    tablo.bind("<Key>", tus)
    tablo.bind("<MouseWheel>", lambda _e: editor_kapat(True))

    # ------------------------------------------------------------------ ürün ekleme
    def _zaman():
        return durum["zaman"]

    def _depo_id():
        d = _depo()
        return d.id if d else None

    def urun_ekle_penceresi(ilk: str = ""):
        if _depo() is None:
            messagebox.showwarning("Depo", "Önce depo seçin.", parent=app)
            return None
        pen = urun_secim_penceresi(app, _depo_id, _zaman, fiste_mi, lambda r: satir_ekle(r, odak=True), ilk)
        kok.urun_penceresi = pen
        return pen

    def barkod_ekle(_e=None) -> None:
        metin = barkod_e.get().strip()
        if not metin:
            return
        depo = _depo()
        if depo is None:
            messagebox.showwarning("Depo", "Önce depo seçin.", parent=app)
            return
        r = StokSayimService.urun_bul(metin, depo.id, _zaman())
        if r is None:
            sonuc = StokSayimService.urun_ara(metin, depo.id, 100, _zaman())
            if len(sonuc) == 1:
                r = sonuc[0]
            elif len(sonuc) > 1:
                barkod_e.delete(0, "end")
                urun_ekle_penceresi(metin)
                return
            else:
                barkod_e.delete(0, "end")
                if messagebox.askyesno(
                        "Ürün bulunamadı", f"«{metin}» ile eşleşen stok kartı yok.\n\nNormal stok kartı oluşturma "
                        "akışına gidilsin mi? (Kaydedilmemiş fişinizi önce «Kaydet (Taslak)» yapın.)", parent=app):
                    app.yeni_stok()
                return
        barkod_e.delete(0, "end")
        yeni = not fiste_mi(r["stok_id"])
        iid = satir_ekle(r, odak=True)
        if yeni and r.get("okutulan_birim"):
            satir_veri[iid]["birim_girilen"] = r["okutulan_birim"]
            satir_veri[iid]["carpan"] = Decimal(str(r["okutulan_carpan"]))
            satir_goster(iid)
        tablo.after_idle(lambda: sayilan_duzenle(iid))

    barkod_e.bind("<Return>", barkod_ekle)

    def depo_urunlerini_getir() -> None:
        depo = _depo()
        if depo is None:
            messagebox.showwarning("Depo", "Önce depo seçin.", parent=app)
            return
        liste = StokSayimService.depo_stok_listesi(depo.id, _zaman())
        yeni = [r for r in liste if not fiste_mi(r["stok_id"])]
        if not yeni:
            messagebox.showinfo("Depo Ürünleri", "Depodaki ürünlerin tümü zaten fişte.", parent=app)
            return
        if not messagebox.askyesno(
                "Depo Ürünlerini Getir",
                f"{depo.ad} deposundaki {len(yeni)} ürün satır olarak eklensin mi?\n\nSayılan miktarlar BOŞ gelir; "
                "sayılmayan ürün sıfır kabul edilmez ve stok hareketi oluşturmaz.", parent=app):
            return
        for r in yeni:
            satir_ekle(r)
        ozet_yenile()

    # ------------------------------------------------------------------ sayılmayanları bul
    def sayilmayanlari_bul():
        bos = [(iid, s) for iid, s in satir_veri.items() if s["sayilan_miktar"] is None]
        if not bos:
            messagebox.showinfo("Sayılmayanlar", "Sayılmayan ürün yok.", parent=app)
            return None
        pen = tk.Toplevel(app)
        pen.title("Sayılmayanları Bul")
        pen.geometry("760x460")
        pen.configure(bg=ACIK_BG)
        pen.transient(app)
        tk.Label(pen, text=(f"{len(bos)} ürün sayılmadı. Sayılmamış ≠ sıfır: bu ürünler harekete girmez. Gerçekten "
                            "yok olanları seçip «Seçilenleri Sıfır Say» ile açıkça sıfırlayın."), bg=ACIK_BG,
                 fg=IKINCIL, wraplength=720, justify="left").pack(anchor="w", padx=12, pady=(10, 4))
        alt_ = tk.Frame(pen, bg=ACIK_BG)
        alt_.pack(side="bottom", fill="x", padx=12, pady=8)
        cer_ = ttk.Frame(pen)
        cer_.pack(fill="both", expand=True, padx=12, pady=6)
        t = ttk.Treeview(cer_, columns=("kod", "ad", "pc"), show="headings", selectmode="extended")
        treeview_stil(t)
        for k, b, w in (("kod", "Kod", 110), ("ad", "Ürün", 420), ("pc", "PC Miktarı", 90)):
            t.heading(k, text=b)
            t.column(k, width=w, anchor="e" if k == "pc" else "w")
        t.pack(side="left", fill="both", expand=True)
        ttk.Scrollbar(cer_, orient="vertical", command=t.yview).pack(side="right", fill="y")
        for iid, s in bos:
            t.insert("", "end", iid=iid, values=(s["kod"], s["ad"], miktar(s["sistem_miktar"])))
        pen.sayilmayan_tablo = pen.tablo = t

        def goster():
            sec = t.selection()
            if sec and sec[0] in satir_veri:
                tablo.selection_set(sec[0])
                tablo.see(sec[0])

        def sifir_say():
            sec = t.selection()
            if not sec:
                messagebox.showinfo("Sayılmayanlar", "Önce sıfır sayılacak ürünleri seçin.", parent=pen)
                return
            if not messagebox.askyesno(
                    "Seçilenleri Sıfır Say", f"{len(sec)} ürün «sayıldı ve yok (0)» olarak işaretlenecek; uyguladığınızda "
                    "stok çıkışı oluşur. Devam edilsin mi?", parent=pen):
                return
            for iid in sec:
                sayilan_ayarla(iid, "0", sor=False)
                t.delete(iid)

        kucuk_buton(alt_, "Ekranda Göster", goster, "ara").pack(side="left")
        kucuk_buton(alt_, "Seçilenleri Sıfır Say", sifir_say, "iptal").pack(side="left", padx=8)
        kucuk_buton(alt_, "Kapat", pen.destroy, "geri").pack(side="right")
        return pen

    # ------------------------------------------------------------------ depo değişimi
    depo_son = {"ad": depo_cb.get()}

    def depo_degisti(_e=None) -> None:
        yeni = depo_cb.get()
        if yeni == depo_son["ad"]:
            return
        if satir_veri and not messagebox.askyesno(
                "Depo değişti", "Depo değişince tüm satırların PC miktarı yeni depoya göre yenilenir; sayılan "
                "miktarlar korunur. Devam edilsin mi?", parent=app):
            depo_cb.set(depo_son["ad"])
            return
        depo_son["ad"] = yeni
        kirli()
        depo = _depo()
        if satir_veri and depo is not None:
            yeni_pc = StokSayimService.pc_miktarlari(depo.id, [v["stok_id"] for v in satir_veri.values()], _zaman())
            for iid, v in satir_veri.items():
                v["sistem_miktar"] = yeni_pc.get(v["stok_id"], _SIFIR)
                satir_goster(iid)
        ozet_yenile()

    depo_cb.bind("<<ComboboxSelected>>", depo_degisti)

    # ------------------------------------------------------------------ kaydet / uygula
    def _tarih_oku():
        try:
            return datetime.strptime(tarih_var.get().strip(), "%d.%m.%Y").date()
        except ValueError:
            messagebox.showerror("Tarih", "Tarih GG.AA.YYYY olmalı.", parent=app)
            return None

    def _servis_satirlari() -> list[dict]:
        satirlar = []
        for v in satir_veri.values():
            d: dict = {"stok_id": v["stok_id"],
                       "sayilan_miktar": v["sayilan_miktar"]}      # None = sayılmadı (fişte kalır, işlenmez)
            if v["sayilan_miktar"] is not None and v.get("birim_girilen"):
                d["birim"] = v["birim_girilen"]
            if v.get("birim_maliyet"):
                d["birim_maliyet"] = v["birim_maliyet"]
                d["maliyet_kaynagi"] = v.get("maliyet_kaynagi")
            satirlar.append(d)
        return satirlar

    def _no_goster() -> None:
        no_lbl.configure(text=durum["fis_no"] or "Kaydedilince oluşacak")
        saat_lbl.configure(text=f"{durum['zaman']:%H:%M}  ({durum['zaman']:%d.%m.%Y})")
        kok_alt = f"Taslak {durum['fis_no']}" if durum["fis_no"] else "Yeni sayım fişi · kaydedilmedi"
        kok.baslik_alt.configure(text=kok_alt)

    def taslak_yaz() -> int | None:
        editor_kapat(True)
        depo = _depo()
        if depo is None:
            messagebox.showerror("Depo", "Depo seçin.", parent=app)
            return None
        tarih = _tarih_oku()
        if tarih is None:
            return None
        if not satir_veri:
            messagebox.showwarning("Sayım", "Fişte ürün yok. Önce «Ürün Ekle / Ürün Listesi» ile ürün ekleyin.",
                                   parent=app)
            return None
        try:
            fid = StokSayimService.taslak_kaydet(
                depo.id, tarih, _servis_satirlari(), aciklama=aciklama_var.get().strip() or None,
                sube_id=sube_map.get(sube_cb.get()), fis_id=durum["fis_id"], sayim_zamani=durum["zaman"],
                baslik=baslik_var.get().strip() or None)
        except (ValueError, SayimUygulanmisHatasi) as hata:
            messagebox.showerror("Sayım", str(hata), parent=app)
            return None
        durum["fis_id"] = fid
        durum["fis_no"] = StokSayimService.getir(fid)["fis_no"]
        durum["kirli"] = False
        _no_goster()
        ozet_yenile()
        return fid

    def taslak_kaydet() -> None:
        fid = taslak_yaz()
        if fid:
            messagebox.showinfo("Sayım", f"Taslak kaydedildi ({durum['fis_no']}). Stok değişmedi.", parent=app)

    def referans_degisti_sor(fid: int, satirlar: list[dict]) -> None:
        ornek = "\n".join(
            f"• {r['urun_kodu']} — {r['urun_adi']}: sayım referansı {miktar(r['referans_miktar'])} → "
            f"güncel {miktar(r['guncel_miktar'])} ({r['sonraki_hareket']} hareket)" for r in satirlar[:12])
        ek = f"\n… ve {len(satirlar) - 12} ürün daha" if len(satirlar) > 12 else ""
        if not messagebox.askyesno(
                "Sayım referansı değişti",
                f"{len(satirlar)} üründe sayımdan sonra stok hareketi oldu; eski fark güncel stoğa UYGULANMADI.\n\n"
                f"{ornek}{ek}\n\nPC miktarları güncel stokla yenilensin mi? Sayılan miktarlarınız korunur; farkları "
                "kontrol edip «Onayla / Uygula» ile yeniden doğrulayın.", parent=app):
            return
        try:
            StokSayimService.referansi_yenile(fid)
        except ValueError as hata:
            messagebox.showerror("Sayım", str(hata), parent=app)
            return
        fis_yukle(fid)

    def onayla() -> None:
        editor_kapat(True)
        sayilanlar = [s for s in satir_veri.values() if s["sayilan_miktar"] is not None]
        if not sayilanlar:
            messagebox.showwarning("Sayım", "Hiç satır sayılmadı. Önce Sayılan Miktar hücresine değer girin.",
                                   parent=app)
            return
        for iid, s in satir_veri.items():
            if s["sayilan_miktar"] is not None and _fark(s) > 0 and not s.get("birim_maliyet"):
                tablo.selection_set(iid)
                tablo.see(iid)
                if not fazla_maliyeti_belirle(iid, sor_her_zaman=True):
                    messagebox.showwarning(
                        "Sayım", "Sayım fazlası satırlarında birim maliyet belirlenmeden uygulanamaz.", parent=app)
                    return
        sayilmayan = sum(1 for s in satir_veri.values() if s["sayilan_miktar"] is None)
        fid = taslak_yaz()
        if not fid:
            return
        try:
            on = StokSayimService.onizleme(fid)
        except SayimUygulanmisHatasi as hata:
            messagebox.showinfo("Sayım", str(hata), parent=app)
            liste_ac()
            return
        except ValueError as hata:
            messagebox.showerror("Sayım", str(hata), parent=app)
            return
        on["sayilmayan_satir"] = sayilmayan              # fişteki sayılmamış ürünler sıfır kabul edilmez
        if on["referans_degisenler"]:
            referans_degisti_sor(fid, on["referans_degisenler"])
            return
        if not su._sayim_onizleme_onayla(app, on):
            return
        try:
            sonuc = StokSayimService.uygula(fid)
        except SayimReferansDegistiHatasi as hata:
            referans_degisti_sor(fid, hata.satirlar)
            return
        except SayimUygulanmisHatasi as hata:
            messagebox.showinfo("Sayım", str(hata), parent=app)
            liste_ac()
            return
        except ValueError as hata:
            messagebox.showerror(
                "Sayım", f"{hata}\n\nFiş taslak olarak kaldı ({durum['fis_no']}); stok değişmedi.", parent=app)
            return
        durum["kirli"] = False
        messagebox.showinfo(
            "Sayım",
            f"Sayım uygulandı ({sonuc['fis_no']}). Farklı satır: {sonuc['farkli_satir']}.\n"
            f"Giriş {para(on['giris_tutari'])} TL · Çıkış {para(on['cikis_tutari'])} TL · "
            f"NET {para(on['net_fark'])} TL\n(Muhasebe kaydı oluşturulmadı; fiş ayrıntısından kullanıcı onayıyla hazırlanır.)",
            parent=app)
        liste = liste_ac()
        pen = su._sayim_fis_detay_penceresi(app, fid, lambda: None, None, "fisler")
        kok.sonuc_liste, kok.sonuc_detay = liste, pen

    # ------------------------------------------------------------------ geri dön
    def geri_don(_e=None) -> None:
        editor_kapat(True)
        if durum["kirli"]:
            secim = sor_kaydedilmemis(app)
            if secim == "kal":
                return
            if secim == "kaydet" and not taslak_yaz():
                return
        liste_ac()

    # ------------------------------------------------------------------ fişi yükle (taslak açma)
    def fis_yukle(fid: int) -> None:
        durum["yukleniyor"] = True
        editor_kapat(False)
        for i in tablo.get_children():
            tablo.delete(i)
        satir_veri.clear()
        f = StokSayimService.getir(fid)
        durum["fis_id"], durum["fis_no"] = fid, f["fis_no"]
        durum["zaman"] = f.get("sayim_zamani") or datetime.now()
        baslik_var.set(f.get("baslik") or "")
        aciklama_var.set(f.get("aciklama") or "")
        tarih_var.set(f["tarih"].strftime("%d.%m.%Y"))
        if f["depo"] in depo_map:
            depo_cb.set(f["depo"])
            depo_son["ad"] = f["depo"]
        if f.get("sube_id"):
            for ad, sid in sube_map.items():
                if sid == f["sube_id"]:
                    sube_cb.set(ad)
        for s in f["satirlar"]:
            satir_ekle({"stok_id": s["stok_id"], "urun_kodu": s["urun_kodu"], "urun_adi": s["urun_adi"],
                        "barkod": s.get("barkod"), "birim": s["birim"],
                        "sistem_miktar": s["sistem_miktar"] if s["sistem_miktar"] is not None else 0},
                       sayilan=s["sayilan_miktar"], maliyet=s["birim_maliyet"], kaynak=s["maliyet_kaynagi"] or None)
        _no_goster()
        ozet_yenile()
        durum["yukleniyor"] = False
        durum["kirli"] = False

    # ------------------------------------------------------------------ düğmeler
    def u_ekle():
        return urun_ekle_penceresi(barkod_e.get().strip())

    kucuk_buton(arac, "Ürün Ekle / Ürün Listesi", u_ekle, "yeni").pack(side="left")
    kucuk_buton(arac, "Depo Ürünlerini Getir", depo_urunlerini_getir, "duzenle").pack(side="left", padx=5)
    kucuk_buton(arac, "Sayılmayanları Bul", sayilmayanlari_bul, "ara").pack(side="left", padx=5)
    kucuk_buton(arac, "Satırı Kaldır", lambda: satir_kaldir(), "geri").pack(side="left", padx=5)
    kucuk_buton(arac, "Fiş Listesine Dön", geri_don, "geri").pack(side="right")
    kucuk_buton(arac, "Onayla / Uygula", onayla, "kaydet").pack(side="right", padx=5)
    kucuk_buton(arac, "Kaydet (Taslak)", taslak_kaydet, "yeni").pack(side="right", padx=5)

    # ------------------------------------------------------------------ ilk durum
    durum["yukleniyor"] = True
    for v in (baslik_var, aciklama_var, tarih_var):
        v.trace_add("write", lambda *_a: kirli())
    sube_cb.bind("<<ComboboxSelected>>", lambda _e: kirli())
    if fis_id:
        fis_yukle(int(fis_id))
    else:
        _no_goster()
        ozet_yenile()
        durum["yukleniyor"] = False
        durum["kirli"] = False
    durum["yukleniyor"] = False

    kok.sayim_form = {
        "tablo": tablo, "baslik": baslik_var, "aciklama": aciklama_var, "tarih": tarih_var, "depo": depo_cb,
        "sube": sube_cb, "no_lbl": no_lbl, "saat_lbl": saat_lbl, "barkod": barkod_e, "defter": defter,
        "fis_tablo": fis_tablo, "para_txt": para_txt, "durum": durum, "satir_veri": satir_veri,
        "urun_ekle": urun_ekle_penceresi, "barkod_ekle": barkod_ekle, "sayilan_ayarla": sayilan_ayarla,
        "sayilan_duzenle": sayilan_duzenle, "editor": editor, "kaydet": taslak_kaydet, "taslak_yaz": taslak_yaz,
        "onayla": onayla, "geri": geri_don, "satir_kaldir": satir_kaldir, "depo_getir": depo_urunlerini_getir,
        "sayilmayan": sayilmayanlari_bul, "ozet": {"giris": giris_lbl, "cikis": cikis_lbl, "net": net_lbl,
                                                    "sayac": sayac_lbl},
        "bos_ipucu": bos_ipucu, "yukle": fis_yukle,
    }
    if onayla_hemen:
        kok.after(120, onayla)
    return kok
