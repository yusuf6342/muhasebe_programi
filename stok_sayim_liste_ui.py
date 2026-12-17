"""Stok Sayım Fişleri — ilk açılan ekran: kaydedilmiş sayım fişlerinin geniş listesi (EvoBulut tipi).

- Üstte belirgin «+ Yeni Sayım Fişi»; Aç/Düzenle, Yenile, Onayla/Uygula ve İşlemler menüsü.
- Tüm stokların sayım tablosu BU ekranda yoktur: belge formu ``stok_sayim_form_ui`` içindedir.
- Liste kalan pencere alanını doldurur; özet şeridi altta, tablo ortada kayar (yatay + dikey kaydırma).
- Görünümler: Sayım Fişleri · Sayım Giriş Fişleri · Sayım Çıkış Fişleri (ana sayıma bağlı stok fişleri).
"""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from tkinter import messagebox, ttk

from satis_tema import (
    ACIK_BG,
    ACIK_SARI,
    BEYAZ,
    IKINCIL,
    LACIVERT,
    SARI,
    font,
    stil_uygula,
    tk_buton,
    treeview_stil,
)

GORUNUMLER = ("Sayım Fişleri", "Sayım Giriş Fişleri", "Sayım Çıkış Fişleri")

# (anahtar, başlık, genişlik, tür) — tür: m=metin, t=tarih, s=sayı/tutar
SUTUNLAR: tuple[tuple[str, str, int, str], ...] = (
    ("no", "Belge No", 105, "m"),
    ("baslik", "Sayım Başlığı", 190, "m"),
    ("tarih", "Tarih", 88, "t"),
    ("depo", "Depo", 130, "m"),
    ("sube", "Şube", 100, "m"),
    ("aciklama", "Açıklama", 200, "m"),
    ("durum", "Durum", 135, "m"),
    ("satir", "Satır Sayısı", 80, "s"),
    ("giris", "Giriş Tutarı", 105, "s"),
    ("cikis", "Çıkış Tutarı", 105, "s"),
    ("net", "Net Fark", 105, "s"),
    ("muhasebe", "Muhasebe Durumu", 170, "m"),
)
_TUR = {k: t for k, _b, _w, t in SUTUNLAR}


def _bicim():
    import stoklar_ui as su

    return su._para, su._tarih


def _norm(x) -> str:
    return str(x).replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")


def kompakt_ust(app, baslik: str, alt: str, geri, geri_metin: str = "← Stoklar") -> tk.Frame:
    """İnce lacivert başlık şeridi: ekran alanı listeye / satırlara kalsın."""
    import stoklar_ui as su

    temizle = getattr(app, "_icerigi_temizle", None)
    if callable(temizle):
        temizle()
    stil_uygula(root=app)
    su._menu_isaretle(app)
    try:
        app.icerik.configure(bg=ACIK_BG)
    except tk.TclError:
        pass
    kok = tk.Frame(app.icerik, bg=ACIK_BG)
    kok.pack(fill="both", expand=True)
    ust = tk.Frame(kok, bg=LACIVERT)
    ust.pack(fill="x")
    tk.Label(ust, text=baslik, bg=LACIVERT, fg=BEYAZ, font=font(15, "bold", app)).pack(side="left", padx=(14, 10), pady=5)
    kok.baslik_alt = tk.Label(ust, text=alt, bg=LACIVERT, fg=ACIK_SARI, font=font(9, root=app))
    kok.baslik_alt.pack(side="left")
    if geri is not None:
        b = tk_buton(ust, geri_metin, geri, rol="geri")
        b.configure(pady=2, padx=10, font=font(9, "bold", app))
        b.pack(side="right", padx=10, pady=4)
        kok.geri_dugme = b
    tk.Frame(kok, bg=SARI, height=2).pack(fill="x")
    return kok


def kucuk_buton(parent, metin: str, komut, rol: str = "kaydet", **kw) -> tk.Button:
    b = tk_buton(parent, metin, komut, rol=rol)
    b.configure(pady=3, padx=10, font=font(10, "bold", parent.winfo_toplevel()), **kw)
    return b


def _tutar_oku(metin: str) -> Decimal | None:
    m = (metin or "").strip().replace(" ", "")
    if not m:
        return None
    if "," in m:
        m = m.replace(".", "").replace(",", ".")
    try:
        return Decimal(m)
    except Exception:  # noqa: BLE001
        raise ValueError(f"«{metin}» geçerli bir sayı değil.") from None


def _tarih_oku(metin: str) -> date | None:
    m = (metin or "").strip()
    if not m:
        return None
    try:
        return datetime.strptime(m, "%d.%m.%Y").date()
    except ValueError:
        raise ValueError(f"«{metin}» geçerli bir tarih değil (GG.AA.YYYY).") from None


def sayim_fis_listesi_goster(app) -> tk.Frame:
    from database.models.stok_sayim import DURUM_IPTAL, DURUM_TASLAK, UYGULANMIS_DURUMLAR
    from database.stok_service import StokService
    from database.stok_sayim_service import StokSayimService
    import stoklar_ui as su

    para, tarih_f = _bicim()
    StokSayimService.schema_hazirla()
    kok = kompakt_ust(
        app, "STOK SAYIM FİŞLERİ",
        "Kaydedilmiş sayım belgeleri · yeni sayım için «+ Yeni Sayım Fişi»",
        lambda: su.stoklar_hub_goster(app),
    )
    veri: dict = {"satirlar": [], "iid": {}}

    # ---------------------------------------------------------------- 1. araç çubuğu
    arac = tk.Frame(kok, bg=ACIK_BG)
    arac.pack(fill="x", padx=12, pady=(8, 3))
    # ---------------------------------------------------------------- 2. filtre çubuğu
    filtre = tk.Frame(kok, bg=ACIK_BG)
    filtre.pack(fill="x", padx=12, pady=(0, 2))
    filtre2 = tk.Frame(kok, bg=ACIK_BG)
    filtre2.pack(fill="x", padx=12, pady=(0, 3))
    # ---------------------------------------------------------------- 3. alt özet (tablodan önce paketlenir: hep görünür)
    ozet_lbl = tk.Label(kok, text="", bg="#F3F6FA", fg=LACIVERT, font=font(10, "bold", app), anchor="w",
                        highlightbackground="#C9D3E0", highlightthickness=1, padx=10, pady=4)
    ozet_lbl.pack(side="bottom", fill="x", padx=12, pady=(2, 6))
    # ---------------------------------------------------------------- 4. tablo alanı (kalan tüm alan)
    govde = tk.Frame(kok, bg=ACIK_BG)
    govde.pack(fill="both", expand=True, padx=12, pady=(0, 2))
    bos_lbl = tk.Label(govde, text="", bg="#fff3cd", fg="#7a5b00", font=font(10, "bold", app), anchor="w", padx=10,
                       pady=5)
    tablo = ttk.Treeview(govde, columns=[k for k, *_ in SUTUNLAR], show="headings", selectmode="browse")
    treeview_stil(tablo)
    for k, b, w, tur in SUTUNLAR:
        tablo.heading(k, text=b)
        tablo.column(k, width=w, minwidth=50, anchor="e" if tur == "s" else "w")
    dikey = ttk.Scrollbar(govde, orient="vertical", command=tablo.yview)
    yatay = ttk.Scrollbar(govde, orient="horizontal", command=tablo.xview)
    tablo.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
    govde.grid_rowconfigure(1, weight=1)
    govde.grid_columnconfigure(0, weight=1)
    bos_lbl.grid(row=0, column=0, columnspan=2, sticky="ew")
    bos_lbl.grid_remove()
    tablo.grid(row=1, column=0, sticky="nsew")
    dikey.grid(row=1, column=1, sticky="ns")
    yatay.grid(row=2, column=0, sticky="ew")
    tablo.tag_configure("taslak", foreground="#6B4F00")
    tablo.tag_configure("iptal", foreground="#98A2B3")
    tablo.tag_configure("fark", foreground="#102A43")

    # ---------------------------------------------------------------- filtre denetimleri
    tk.Label(filtre, text="Görünüm:", bg=ACIK_BG).pack(side="left")
    gorunum_cb = ttk.Combobox(filtre, values=list(GORUNUMLER), state="readonly", width=19)
    gorunum_cb.set(GORUNUMLER[0])
    gorunum_cb.pack(side="left", padx=(4, 10))
    tk.Label(filtre, text="Durum:", bg=ACIK_BG).pack(side="left")
    durum_secenek = {"Tümü": None, "Taslak": DURUM_TASLAK, "Uygulandı": "FARK VAR", "Fark yok": "TAMAM",
                     "İptal": DURUM_IPTAL}
    durum_cb = ttk.Combobox(filtre, values=list(durum_secenek), state="readonly", width=11)
    durum_cb.set("Tümü")
    durum_cb.pack(side="left", padx=(4, 10))
    depolar = StokService.depolar()
    depo_map = {d.ad: d for d in depolar}
    tk.Label(filtre, text="Depo:", bg=ACIK_BG).pack(side="left")
    depo_cb = ttk.Combobox(filtre, values=["Tümü", *depo_map], state="readonly", width=16)
    depo_cb.set("Tümü")
    depo_cb.pack(side="left", padx=(4, 10))
    tk.Label(filtre, text="Tarih arasında:", bg=ACIK_BG).pack(side="left")
    bas_e = ttk.Entry(filtre, width=11)
    bas_e.pack(side="left", padx=(4, 2))
    tk.Label(filtre, text="–", bg=ACIK_BG).pack(side="left")
    bit_e = ttk.Entry(filtre, width=11)
    bit_e.pack(side="left", padx=(2, 4))
    tk.Label(filtre, text="(GG.AA.YYYY)", bg=ACIK_BG, fg=IKINCIL, font=font(8, root=app)).pack(side="left")

    tk.Label(filtre2, text="Sütun filtresi:", bg=ACIK_BG).pack(side="left")
    sutun_adlari = {"Tüm sütunlar": None, **{b: k for k, b, _w, _t in SUTUNLAR}}
    sutun_cb = ttk.Combobox(filtre2, values=list(sutun_adlari), state="readonly", width=17)
    sutun_cb.set("Tüm sütunlar")
    sutun_cb.pack(side="left", padx=(4, 6))
    ara_a = ttk.Entry(filtre2, width=16)
    ara_a.pack(side="left", padx=2)
    ara_vurgu = tk.Label(filtre2, text="", bg=ACIK_BG, fg=IKINCIL, width=10)
    ara_vurgu.pack(side="left")
    ara_b = ttk.Entry(filtre2, width=16)
    ara_b.pack(side="left", padx=2)

    def _sutun_degisti(_e=None):
        tur = _TUR.get(sutun_adlari.get(sutun_cb.get()) or "", "m")
        if tur == "m":
            ara_vurgu.configure(text="içerir")
            ara_b.configure(state="disabled")
            ara_b.delete(0, "end")
        else:
            ara_vurgu.configure(text="arasında")
            ara_b.configure(state="normal")

    sutun_cb.bind("<<ComboboxSelected>>", lambda _e: (_sutun_degisti(), yenile()))
    _sutun_degisti()

    # ---------------------------------------------------------------- veri
    def _satir_degeri(r: dict, muh: dict, uygulandi: bool) -> dict:
        tahmini = bool(r.get("tutar_tahmini"))
        giris, cikis, net = r.get("giris_tutari"), r.get("cikis_tutari"), r.get("net_fark")
        goster = (uygulandi or tahmini) and net is not None
        etiket = "" if not uygulandi else (muh.get(r["id"]) or {}).get("etiket", "")
        if r["durum"] == DURUM_TASLAK:
            etiket = "Uygulanınca oluşur"
        elif r["durum"] == DURUM_IPTAL:
            etiket = "—"
        return {
            "id": int(r["id"]), "durum_kod": r["durum"],
            "no": r["fis_no"], "baslik": r.get("baslik") or "", "tarih": r["tarih"], "depo": r["depo"],
            "sube": r.get("sube") or "", "aciklama": (r.get("aciklama") or "").replace("\n", " "),
            "durum": r["durum_etiket"], "satir": int(r["satir"]),
            "giris": Decimal(str(giris)) if goster and giris is not None else None,
            "cikis": Decimal(str(cikis)) if goster and cikis is not None else None,
            "net": Decimal(str(net)) if goster and net is not None else None,
            "tahmini": tahmini and not uygulandi,
            "muhasebe": etiket,
            "maliyet_eksik": bool(r.get("maliyet_eksik")),
        }

    def _gorunum_satirlari(satirlar: list[dict]) -> list[dict]:
        mod = gorunum_cb.get()
        if mod == GORUNUMLER[0]:
            return satirlar
        yon = "giris" if mod == GORUNUMLER[1] else "cikis"
        ek = "/G" if yon == "giris" else "/C"
        cikti = []
        for s in satirlar:
            if s["durum_kod"] not in UYGULANMIS_DURUMLAR:
                continue
            t = s[yon]
            if not t or t <= 0:
                continue
            d = dict(s)
            d["no"] = s["no"] + ek
            d["satir"] = 0
            d["giris"], d["cikis"] = (t, None) if yon == "giris" else (None, t)
            d["net"] = t if yon == "giris" else -t
            d["durum"] = "Sayım " + ("Giriş" if yon == "giris" else "Çıkış") + " Fişi · " + s["durum"]
            d["kaynak"] = s["no"]
            cikti.append(d)
        return cikti

    def _filtre_hazirla():
        """Sütun filtresini okur (geçersiz tarih/sayı → ValueError); satır uyarlığı denetleyen fonksiyon döndürür."""
        anahtar = sutun_adlari.get(sutun_cb.get())
        a, b = ara_a.get().strip(), ara_b.get().strip()
        if not a and not b:
            return lambda _s: True
        tur = _TUR.get(anahtar or "", "m")
        if anahtar is None or tur == "m":
            def metin_uyar(s: dict) -> bool:
                hedef = (" ".join(str(s.get(k) or "") for k, *_ in SUTUNLAR) if anahtar is None
                         else str(s.get(anahtar) or ""))
                return _norm(a) in _norm(hedef)

            return metin_uyar
        alt, ust = (_tarih_oku(a), _tarih_oku(b)) if tur == "t" else (_tutar_oku(a), _tutar_oku(b))

        def aralik_uyar(s: dict) -> bool:
            deger = s.get(anahtar)
            if deger is None:
                return False
            return not ((alt is not None and deger < alt) or (ust is not None and deger > ust))

        return aralik_uyar

    def _hucre(s: dict, k: str) -> str:
        v = s.get(k)
        if k == "tarih":
            return tarih_f(v)
        if k == "satir":
            return str(v) if v else ""
        on = "~" if s.get("tahmini") else ""            # taslak: stok henüz değişmedi, tutar tahmindir
        if k in ("giris", "cikis"):
            return "" if v is None else on + para(v)
        if k == "net":
            if v is None:
                return ""
            return on + ("+" if v > 0 else "") + para(v)
        return str(v or "")

    def yenile(_e=None) -> None:
        try:
            bas, bit = _tarih_oku(bas_e.get()), _tarih_oku(bit_e.get())
            uyar = _filtre_hazirla()
        except ValueError as hata:
            messagebox.showerror("Filtre", str(hata), parent=app)
            return
        depo = depo_map.get(depo_cb.get())
        kayitlar = StokSayimService.listele(
            bas=bas, bit=bit, depo_id=depo.id if depo else None, durum=durum_secenek.get(durum_cb.get()),
            limit=500)
        try:
            from database import stok_sayim_muhasebe_service as ms

            muh = ms.durumlar([r["id"] for r in kayitlar if r["durum"] in UYGULANMIS_DURUMLAR])
        except Exception:  # noqa: BLE001 — genel muhasebe yoksa sütun boş
            muh = {}
        tum = [_satir_degeri(r, muh, r["durum"] in UYGULANMIS_DURUMLAR) for r in kayitlar]
        gorunen = _gorunum_satirlari(tum)
        gorunen = [s for s in gorunen if uyar(s)]
        for i in tablo.get_children():
            tablo.delete(i)
        veri["iid"].clear()
        veri["satirlar"] = gorunen
        giris = cikis = Decimal("0")
        for s in gorunen:
            etiketler = ("taslak",) if s["durum_kod"] == DURUM_TASLAK else (
                ("iptal",) if s["durum_kod"] == DURUM_IPTAL else ())
            iid = tablo.insert("", "end", values=[_hucre(s, k) for k, *_ in SUTUNLAR], tags=etiketler)
            veri["iid"][iid] = s
            if s["durum_kod"] in UYGULANMIS_DURUMLAR:
                giris += s["giris"] or Decimal("0")
                cikis += s["cikis"] or Decimal("0")
        net = giris - cikis
        if gorunen:
            bos_lbl.grid_remove()
        else:
            if kayitlar or ara_a.get().strip() or ara_b.get().strip():
                bos_lbl.configure(text="Seçili filtrelere uyan sayım fişi bulunamadı. Filtreleri değiştirin veya "
                                       "«Temizle» düğmesine basın.")
            else:
                bos_lbl.configure(text="Henüz sayım fişi yok. «+ Yeni Sayım Fişi» ile ilk sayımı başlatın.")
            bos_lbl.grid()
        ozet_lbl.configure(
            text=(f"{len(gorunen)} kayıt   ·   Uygulanmış fişler — Toplam Giriş: {para(giris)} TL   ·   Toplam Çıkış: "
                  f"{para(cikis)} TL   ·   NET SAYIM FARKI: {'+' if net > 0 else ''}{para(net)} TL      "
                  "(taslak / iptal toplama dahil değil; bilgi amaçlı)"))
        if gorunen:
            ilk = tablo.get_children()[0]
            tablo.selection_set(ilk)
            tablo.focus(ilk)

    def temizle() -> None:
        for e in (bas_e, bit_e, ara_a):
            e.delete(0, "end")
        ara_b.configure(state="normal")
        ara_b.delete(0, "end")
        durum_cb.set("Tümü")
        depo_cb.set("Tümü")
        sutun_cb.set("Tüm sütunlar")
        gorunum_cb.set(GORUNUMLER[0])
        _sutun_degisti()
        yenile()

    # ---------------------------------------------------------------- eylemler
    def secili(mesaj: str = "Önce listeden bir sayım fişi seçin.") -> dict | None:
        sec = tablo.selection()
        if not sec or sec[0] not in veri["iid"]:
            messagebox.showinfo("Sayım Fişi", mesaj, parent=app)
            return None
        return veri["iid"][sec[0]]

    def fis_ac(_e=None, sekme: str | None = None) -> None:
        s = secili()
        if s is None:
            return
        if s["durum_kod"] == DURUM_TASLAK:
            sayim_formu_ac(app, s["id"])
        else:
            su._sayim_fis_detay_penceresi(app, s["id"], yenile, None, "fisler" if "kaynak" in s else sekme)

    def cift_tik(olay) -> None:
        iid = tablo.identify_row(olay.y)
        if not iid:
            return
        tablo.selection_set(iid)          # tıklanan satırın fişi açılır (önceki seçim değil)
        tablo.focus(iid)
        fis_ac()

    def yeni_fis() -> None:
        sayim_formu_ac(app, None)

    def fis_onayla() -> None:
        s = secili()
        if s is None:
            return
        if s["durum_kod"] != DURUM_TASLAK:
            messagebox.showinfo("Sayım Fişi", "Yalnız taslak fiş uygulanır; bu fiş zaten uygulanmış veya iptal.",
                                parent=app)
            return
        sayim_formu_ac(app, s["id"], onayla_hemen=True)

    def fis_eylem(eylem: str) -> None:
        s = secili()
        if s is None:
            return
        if s["durum_kod"] == DURUM_TASLAK and eylem == "duzelt":
            sayim_formu_ac(app, s["id"])                 # taslak doğrudan formda düzenlenir
            return
        su._sayim_fis_detay_penceresi(app, s["id"], yenile, eylem)

    def liste_csv() -> None:
        from tkinter import filedialog
        import csv

        yol = filedialog.asksaveasfilename(
            parent=app, defaultextension=".csv", initialfile="stok_sayim_fisleri.csv",
            filetypes=[("CSV (Excel)", "*.csv")])
        if not yol:
            return
        with open(yol, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow([b for _k, b, _w, _t in SUTUNLAR])
            for iid in tablo.get_children():
                w.writerow(tablo.item(iid, "values"))
        messagebox.showinfo("Sayım Fişleri", f"Kaydedildi:\n{yol}", parent=app)

    def biriken_ozet() -> None:
        from stok_raporlari_ui import sayim_ozeti_goster

        depo = depo_cb.get() if depo_cb.get() in depo_map else None
        try:
            bas, bit = _tarih_oku(bas_e.get()), _tarih_oku(bit_e.get())
        except ValueError:
            bas = bit = None
        sayim_ozeti_goster(app, bas=bas, bit=bit, depo_adi=depo)

    yeni_b = tk_buton(arac, "+ Yeni Sayım Fişi", yeni_fis, rol="yeni")
    yeni_b.configure(pady=5, padx=18, font=font(12, "bold", app))
    yeni_b.pack(side="left")
    kucuk_buton(arac, "Aç / Düzenle", fis_ac, "duzenle").pack(side="left", padx=(10, 4))
    kucuk_buton(arac, "Yenile", yenile, "ara").pack(side="left", padx=4)
    kucuk_buton(arac, "Onayla / Uygula", fis_onayla, "kaydet").pack(side="left", padx=4)
    islem_b = tk.Menubutton(arac, text="İşlemler  ▾", bg=BEYAZ, fg=LACIVERT, relief="solid", bd=1,
                            font=font(10, "bold", app), padx=10, pady=3, cursor="hand2",
                            activebackground=ACIK_BG)
    menu = tk.Menu(islem_b, tearoff=0)
    menu.add_command(label="Düzelt (satır miktarını değiştir)", command=lambda: fis_eylem("duzelt"))
    menu.add_command(label="İptal Et / Geri Al", command=lambda: fis_eylem("iptal"))
    menu.add_command(label="Kalıcı Sil", command=lambda: fis_eylem("sil"))
    menu.add_separator()
    menu.add_command(label="Excel'e Aktar (CSV)", command=liste_csv)
    menu.add_command(label="Biriken Sayım Farkları Özeti", command=biriken_ozet)
    islem_b.configure(menu=menu)
    islem_b.pack(side="left", padx=4)
    kucuk_buton(filtre, "Listele", yenile, "ara").pack(side="left", padx=(12, 4))
    kucuk_buton(filtre2, "Filtrele", yenile, "ara").pack(side="left", padx=(12, 4))
    kucuk_buton(filtre2, "Temizle", temizle, "geri").pack(side="left", padx=4)

    for e in (bas_e, bit_e, ara_a, ara_b):
        e.bind("<Return>", yenile)
    gorunum_cb.bind("<<ComboboxSelected>>", yenile)
    durum_cb.bind("<<ComboboxSelected>>", yenile)
    depo_cb.bind("<<ComboboxSelected>>", yenile)
    tablo.bind("<Double-1>", cift_tik)
    tablo.bind("<Return>", lambda _e: fis_ac())

    kok.sayim_liste = {
        "tablo": tablo, "yenile": yenile, "yeni": yeni_fis, "ac": fis_ac, "onayla": fis_onayla,
        "eylem": fis_eylem, "menu": menu, "bos_lbl": bos_lbl, "ozet_lbl": ozet_lbl, "veri": veri,
        "filtre": {"gorunum": gorunum_cb, "durum": durum_cb, "depo": depo_cb, "bas": bas_e, "bit": bit_e,
                   "sutun": sutun_cb, "a": ara_a, "b": ara_b, "temizle": temizle},
        "yeni_dugme": yeni_b,
    }
    yenile()
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: sayim_fis_listesi_goster(app))
    return kok


def sayim_formu_ac(app, fis_id: int | None = None, *, onayla_hemen: bool = False):
    from stok_sayim_form_ui import sayim_fis_formu_goster

    return sayim_fis_formu_goster(app, fis_id, onayla_hemen=onayla_hemen)
