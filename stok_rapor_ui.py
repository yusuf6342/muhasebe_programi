"""Stoklar → Raporlar alt menüsü ve rapor ekranları."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import tkinter as tk
from tkinter import messagebox, ttk

from database.cari_service import CariService
from database.rapor_service import MALIYET_YONTEMLERI_RAPOR, RaporService
from database.stok_kapsam import DURUM_BASLIGI, DURUM_KOLONU, GUNCEL_DURUM_NOTU, kapsam_etiketi
from database.stok_service import CIKIS_HAREKETLERI, GIRIS_HAREKETLERI, StokService
from stok_kapsam_ui import StokKapsamSecici
from ui_takvim import takvim_butonu


def _para(tutar):
    return f"{float(tutar or 0):,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih(t):
    return t.strftime("%d.%m.%Y") if t else ""


def _tarih_oku(entry, zorunlu=False):
    metin = entry.get().strip()
    if not metin:
        if zorunlu:
            raise ValueError("Tarih zorunludur.")
        return None
    return datetime.strptime(metin, "%d.%m.%Y").date()


def _stok_menu_isaretle(app):
    for dugme_anahtari, dugme in app.menu_dugmeleri.items():
        dugme.configure(style="SeciliMenu.TButton" if dugme_anahtari == "stoklar" else "Menu.TButton")


def _tablo(parent, kolonlar, basliklar, genislikler=None, *, filtre_parent=None):
    """Treeview kurar; ``filtre_parent`` verilirse DOC5 sütun hunisi bağlanır.

    Dönüş: ``(tablo, filtre_durum)`` — ``filtre_durum`` dict: filtre, ham, bag, goster_cb kaydı.
    """
    from liste_filtre_ui import satir_kolon_filtre_uygun, treeview_filtre_bagla

    cerceve = ttk.Frame(parent)
    cerceve.pack(fill="both", expand=True, pady=(8, 0))
    tablo = ttk.Treeview(cerceve, columns=kolonlar, show="headings")
    baslik_map = dict(zip(kolonlar, basliklar))
    for i, (kolon, baslik) in enumerate(zip(kolonlar, basliklar)):
        tablo.heading(kolon, text=baslik)
        tablo.column(kolon, width=(genislikler[i] if genislikler else 120), anchor="w")
    dikey = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
    yatay = ttk.Scrollbar(cerceve, orient="horizontal", command=tablo.xview)
    tablo.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
    tablo.grid(row=0, column=0, sticky="nsew")
    dikey.grid(row=0, column=1, sticky="ns")
    yatay.grid(row=1, column=0, sticky="ew")
    cerceve.rowconfigure(0, weight=1)
    cerceve.columnconfigure(0, weight=1)
    durum = {"filtre": {}, "ham": [], "bag": None}

    def _yenile_filtre():
        yenile = durum.get("yenile")
        if callable(yenile):
            yenile()

    if filtre_parent is not None:
        durum["bag"] = treeview_filtre_bagla(
            tablo,
            baslik_map,
            get_filtre_dict=lambda: durum["filtre"],
            set_filtre_dict=None,
            yenile_cb=_yenile_filtre,
            deger_listesi_cb=lambda: durum["ham"],
            parent=filtre_parent,
            kolonlar=list(kolonlar),
        )
    tablo._liste_filtre_durum = durum  # type: ignore[attr-defined]
    return tablo


def _tablo_filtreli_doldur(tablo, satirlar, degerler, *, ozet_lbl=None, ozet_ekstra=None):
    """Ham satırları saklar, kolon filtresine göre doldurur (parçalı değil)."""
    from liste_filtre_ui import filtre_ozet_metni, satir_kolon_filtre_uygun

    durum = getattr(tablo, "_liste_filtre_durum", None) or {"filtre": {}, "ham": [], "bag": None}
    kolonlar = list(tablo["columns"])
    ham = []
    for s in satirlar:
        vals = degerler(s)
        ham.append({"values": vals, "kayit": s})
    durum["ham"] = ham
    tablo.delete(*tablo.get_children())
    gorunen = 0
    for item in ham:
        if not satir_kolon_filtre_uygun(item["values"], kolonlar, durum["filtre"]):
            continue
        tablo.insert("", "end", values=item["values"])
        gorunen += 1
    bag = durum.get("bag")
    if bag:
        bag["guncelle_basliklar"]()
    if ozet_lbl is not None:
        ozet_lbl.configure(
            text=filtre_ozet_metni(
                gorunen=gorunen,
                toplam=len(ham),
                aktif_filtre=len(durum["filtre"]),
                ekstra=ozet_ekstra,
            )
        )
    return gorunen


TABLO_PARCA = 400


def tabloyu_parcali_doldur(tablo, satirlar, degerler, parca=TABLO_PARCA, bitti=None):
    """Treeview'i ``after`` ile parça parça doldurur; binlerce satırda arayüz kilitlenmez.

    Aynı tabloya yeni doldurma başlarsa eskisi kendiliğinden durur.
    """
    jeton = object()
    tablo._doldurma_jetonu = jeton
    tablo.delete(*tablo.get_children())

    def adim(i=0):
        if getattr(tablo, "_doldurma_jetonu", None) is not jeton or not tablo.winfo_exists():
            return
        for s in satirlar[i:i + parca]:
            tablo.insert("", "end", values=degerler(s))
        if i + parca < len(satirlar):
            tablo.after(1, lambda: adim(i + parca))
        elif bitti is not None:
            bitti()

    adim()


def arka_plan_rapor(app, ozet, buton, yukle, goster, baslik, yoklama_ms=40):
    """Ağır rapor sorgusunu iş parçacığında çalıştırır; Tk güncellemesi ``after`` ile ana thread'de.

    İş parçacığı Tk'ye hiç dokunmaz: sonucu bir kutuya bırakır, ana thread ``after`` ile yoklar.
    Çalışırken "Yükleniyor…" gösterilir ve buton kilitlenir; sonradan başlatılan istek
    eski sonucun ekrana yazılmasını engeller.
    """
    import threading

    jeton = object()
    ozet._rapor_jetonu = jeton
    ozet.configure(text="Yükleniyor… (rapor arka planda hesaplanıyor)")
    try:
        buton.state(["disabled"])
    except (tk.TclError, AttributeError):
        pass

    def _serbest():
        try:
            buton.state(["!disabled"])
        except (tk.TclError, AttributeError):
            pass

    def _ok(rapor):
        if getattr(ozet, "_rapor_jetonu", None) is not jeton or not app.winfo_exists() \
                or not ozet.winfo_exists():
            return
        _serbest()
        goster(rapor)

    def _err(exc):
        if getattr(ozet, "_rapor_jetonu", None) is not jeton or not ozet.winfo_exists():
            return
        _serbest()
        ozet.configure(text="Rapor alınamadı.")
        messagebox.showerror(baslik, str(exc), parent=app)

    kutu: dict = {}

    def _calistir():
        try:
            kutu["sonuc"] = yukle()
        except BaseException as exc:  # noqa: BLE001
            kutu["hata"] = exc

    def _yokla():
        try:
            if not ozet.winfo_exists():
                return
        except tk.TclError:
            return
        if not kutu:
            ozet.after(yoklama_ms, _yokla)
        elif "hata" in kutu:
            _err(kutu["hata"])
        else:
            _ok(kutu["sonuc"])

    threading.Thread(target=_calistir, daemon=True).start()
    ozet.after(yoklama_ms, _yokla)


def stok_raporlari_menusu_goster(app):
    """Geriye dönük alias — kurumsal rapor hub'ına yönlendirir."""
    from stoklar_ui import stoklar_raporlar_hub_goster

    stoklar_raporlar_hub_goster(app)


def _rapor_ust(app, baslik):
    app._icerigi_temizle()
    _stok_menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text=baslik, style="Baslik.TLabel").pack(side="left")
    ttk.Button(ust, text="← Stok Raporları", command=lambda: stok_raporlari_menusu_goster(app)).pack(
        side="right"
    )
    return ust


def _kapsam_seridi(app, on_change, temizle, kolon_ayari):
    serit = ttk.Frame(app.icerik)
    serit.pack(fill="x", pady=4)
    secici = StokKapsamSecici(serit, on_change=on_change)
    secici.pack(side="left")
    ttk.Button(serit, text="Filtreleri Temizle", command=temizle).pack(side="left", padx=(12, 4))
    ttk.Button(serit, text="Kolon Ayarları", command=kolon_ayari).pack(side="left", padx=4)
    app.stok_rapor_kapsam_secici = secici
    return secici


def _kolon_ayarlari(app, tablo, basliklar: dict[str, str]):
    pencere = tk.Toplevel(app)
    pencere.title("Kolon Ayarları")
    pencere.transient(app)
    kolonlar = list(tablo["columns"])
    gorunen = tablo["displaycolumns"]
    gorunen = set(kolonlar) if gorunen in ("#all", ("#all",)) else set(gorunen)
    degiskenler = {}
    for k in kolonlar:
        var = tk.BooleanVar(pencere, value=k in gorunen)
        degiskenler[k] = var
        ttk.Checkbutton(pencere, text=basliklar.get(k, k), variable=var).pack(anchor="w", padx=10, pady=1)

    def uygula():
        secili = [k for k in kolonlar if degiskenler[k].get()] or kolonlar
        tablo.configure(displaycolumns=secili)
        pencere.destroy()

    ttk.Button(pencere, text="Uygula", command=uygula).pack(pady=8)
    pencere.degiskenler, pencere.uygula = degiskenler, uygula
    return pencere


def _kapsam_ozeti(secici) -> list[str]:
    return [kapsam_etiketi(secici.kapsam()), GUNCEL_DURUM_NOTU]


def _tabloyu_bosalt(tablo, ozet, son: dict, anahtar: str = "rapor"):
    ozet._rapor_jetonu = object()
    son[anahtar] = None
    tablo._liste_filtre_durum["ham"] = []
    tablo._liste_filtre_durum["filtre"].clear()
    tablo.delete(*tablo.get_children())
    ozet.configure(text="")


def _tarih_yaz(entry, gun):
    entry.delete(0, "end")
    entry.insert(0, _tarih(gun))


def rapor_envanter(app):
    from stok_raporlari_ui import degerleme_goster

    return degerleme_goster(app)


def rapor_kar_zarar(app):
    _rapor_ust(app, "STOKLAR KAR / ZARAR RAPORU")
    filtre = ttk.Frame(app.icerik)
    filtre.pack(fill="x", pady=(10, 4))

    ttk.Label(filtre, text="Başlangıç:").pack(side="left")
    b_c = ttk.Frame(filtre)
    b_c.pack(side="left")
    baslangic = ttk.Entry(b_c, width=11)
    baslangic.pack(side="left")
    baslangic.insert(0, _tarih(date.today().replace(day=1)))
    takvim_butonu(b_c, baslangic)

    ttk.Label(filtre, text="Bitiş:").pack(side="left", padx=(8, 0))
    e_c = ttk.Frame(filtre)
    e_c.pack(side="left")
    bitis = ttk.Entry(e_c, width=11)
    bitis.pack(side="left")
    bitis.insert(0, _tarih(date.today()))
    takvim_butonu(e_c, bitis)

    filtre2 = ttk.Frame(app.icerik)
    filtre2.pack(fill="x", pady=4)

    ttk.Label(filtre2, text="Cari:").pack(side="left")
    cari = ttk.Combobox(filtre2, values=["(Tümü)"], width=28, state="readonly")
    cari.set("(Tümü)")
    cari.pack(side="left", padx=4)
    cari_map = {"(Tümü)": None}

    ttk.Label(filtre2, text="Stok:").pack(side="left", padx=(8, 2))
    stok = ttk.Combobox(filtre2, values=["(Tümü)"], width=22)
    stok.set("(Tümü)")
    stok.pack(side="left", padx=2)
    stok_kod_map = {"(Tümü)": None}

    ttk.Label(filtre2, text="Lot:").pack(side="left", padx=(8, 2))
    lot = ttk.Combobox(filtre2, width=14)
    lot.pack(side="left", padx=2)
    ttk.Label(filtre2, text="Tedarikçi:").pack(side="left", padx=(8, 2))
    tedarikci = ttk.Combobox(filtre2, width=18)
    tedarikci.pack(side="left", padx=2)

    def _filtre_listelerini_yenile(_e=None):
        kod = stok_kod_map.get(stok.get())
        if kod is None and stok.get() and stok.get() != "(Tümü)":
            # Elle yazılmış kod / kısmi metin
            metin = stok.get().strip()
            kod = metin.split(" - ", 1)[0].strip() if " - " in metin else metin
        secenek = RaporService.stok_rapor_filtre_secenekleri(kod)
        onceki_lot = lot.get()
        onceki_ted = tedarikci.get()
        lot["values"] = ["(Tümü)"] + secenek["lotlar"]
        tedarikci["values"] = ["(Tümü)"] + secenek["tedarikciler"]
        if onceki_lot in lot["values"]:
            lot.set(onceki_lot)
        else:
            lot.set("(Tümü)")
        if onceki_ted in tedarikci["values"]:
            tedarikci.set(onceki_ted)
        else:
            tedarikci.set("(Tümü)")

    def _filtre_seceneklerini_yukle():
        kapsam = kapsam_secici.kapsam()

        def _yukle():
            musteriler = CariService.listele(cari_turu="Müşteri", hizli=True)
            stoklar = StokService.stok_secim_listesi(kapsam=kapsam)
            return musteriler, stoklar

        def _ok(paket):
            if not app.winfo_exists() or not stok.winfo_exists() or kapsam != kapsam_secici.kapsam():
                return
            musteriler, stoklar = paket
            cari_map.clear()
            cari_map["(Tümü)"] = None
            cari_map.update(
                {f"{o['cari'].cari_kodu} - {o['cari'].unvan}": o["cari"].id for o in musteriler}
            )
            cari["values"] = list(cari_map)
            stok_kod_map.clear()
            stok_kod_map["(Tümü)"] = None
            stok_kod_map.update({f"{kod} - {ad}": kod for _i, kod, ad in stoklar})
            stok["values"] = list(stok_kod_map)
            _filtre_listelerini_yenile()

        from ui_bg import arka_planda

        arka_planda(app, _yukle, on_ok=_ok)

    stok.bind("<<ComboboxSelected>>", _filtre_listelerini_yenile)
    stok.bind("<FocusOut>", _filtre_listelerini_yenile)

    ttk.Label(filtre2, text="Maliyet:").pack(side="left", padx=(8, 2))
    maliyet = ttk.Combobox(filtre2, values=MALIYET_YONTEMLERI_RAPOR, state="readonly", width=22)
    maliyet.set("FIFO")
    maliyet.pack(side="left")

    kolonlar = ("fatura", "tarih", "cari", "urun", "adi", DURUM_KOLONU, "lot", "miktar", "net", "maliyet", "kar",
                "marj")
    basliklar = ("Fatura", "Tarih", "Cari", "Kod", "Ad", DURUM_BASLIGI, "Lot", "Miktar", "Net Satış", "Maliyet",
                 "Kâr", "Marj %")

    def _kapsam_degisti(_k=None):
        _tabloyu_bosalt(tablo, ozet, _son_rapor)
        if stok.get() in stok_kod_map:
            stok.set("(Tümü)")
        stok_kod_map.clear()
        stok_kod_map["(Tümü)"] = None
        stok["values"] = ["(Tümü)"]
        _filtre_seceneklerini_yukle()
        getir()

    def _temizle():
        _tarih_yaz(baslangic, date.today().replace(day=1))
        _tarih_yaz(bitis, date.today())
        for kutu in (cari, stok, lot, tedarikci):
            kutu.set("(Tümü)")
        maliyet.set("FIFO")
        kapsam_secici.sifirla()
        _kapsam_degisti()

    kapsam_secici = _kapsam_seridi(
        app, _kapsam_degisti, _temizle, lambda: _kolon_ayarlari(app, tablo, dict(zip(kolonlar, basliklar))))
    _filtre_seceneklerini_yukle()

    ozet = ttk.Label(app.icerik, text="Filtreleyip raporu getirin.")
    ozet.pack(anchor="w", pady=4)
    tablo = _tablo(
        app.icerik,
        kolonlar,
        basliklar,
        (100, 85, 140, 80, 140, 85, 90, 70, 95, 95, 90, 70),
        filtre_parent=app,
    )
    _son_rapor = {"rapor": None}

    def _kar_goster_filtre():
        rapor = _son_rapor["rapor"]
        if not rapor:
            return
        _tablo_filtreli_doldur(
            tablo,
            rapor["satirlar"],
            lambda s: (
                s["fatura_no"], _tarih(s["tarih"]),
                f"{s['cari_kodu']} - {s['cari_unvan']}"[:28],
                s["urun_kodu"], s["urun_adi"][:24], s.get("stok_durumu", "—"), s["lot"][:18],
                s["miktar"], _para(s["net_satis"]), _para(s["toplam_maliyet"]),
                "—" if s["kar"] is None else _para(s["kar"]),
                "—" if s["marj"] is None else f"{s['marj']:.1f}",
            ),
            ozet_lbl=ozet,
            ozet_ekstra=[
                rapor["maliyet_yontemi"],
                f"Satış: {_para(rapor['toplam_satis'])}",
                f"Kâr: {_para(rapor['toplam_kar'])}",
                *_kapsam_ozeti(kapsam_secici),
            ],
        )

    tablo._liste_filtre_durum["yenile"] = _kar_goster_filtre  # type: ignore[attr-defined]

    def _secim_veya_bos(kutu):
        deger = (kutu.get() or "").strip()
        if not deger or deger == "(Tümü)":
            return None
        return deger

    def getir():
        try:
            b = _tarih_oku(baslangic)
            e = _tarih_oku(bitis)
        except ValueError:
            messagebox.showerror("Tarih", "Tarihleri gg.aa.yyyy girin.", parent=app)
            return
        stok_sec = stok_kod_map.get(stok.get())
        if stok_sec is None and stok.get() and stok.get() != "(Tümü)":
            metin = stok.get().strip()
            stok_sec = metin.split(" - ", 1)[0].strip() if " - " in metin else metin
        cari_id = cari_map.get(cari.get())
        lot_v = _secim_veya_bos(lot)
        ted_v = _secim_veya_bos(tedarikci)
        maliyet_adi = maliyet.get()
        kapsam = kapsam_secici.kapsam()

        def _yukle():
            return RaporService.stok_kar_zarar(
                baslangic=b,
                bitis=e,
                stok=stok_sec,
                cari_id=cari_id,
                lot=lot_v,
                tedarikci=ted_v,
                maliyet_yontemi=maliyet_adi,
                kapsam=kapsam,
            )

        def _ok(rapor):
            tablo._liste_filtre_durum["filtre"].clear()  # type: ignore[attr-defined]
            _son_rapor["rapor"] = rapor
            _kar_goster_filtre()

        arka_plan_rapor(app, ozet, buton, _yukle, _ok, "Stok kâr/zarar")

    buton = ttk.Button(filtre2, text="Raporu Getir", command=getir)
    buton.pack(side="left", padx=10)
    getir()


def rapor_satilmayan(app):
    from stok_raporlari_ui import yavas_satilmayan_goster

    return yavas_satilmayan_goster(app)


def rapor_devir(app):
    from stok_raporlari_ui import devir_yeterlilik_goster

    return devir_yeterlilik_goster(app)


def rapor_hareket(app):
    _rapor_ust(app, "STOK HAREKET RAPORU")
    filtre = ttk.Frame(app.icerik)
    filtre.pack(fill="x", pady=(10, 4))

    ttk.Label(filtre, text="Başlangıç:").pack(side="left")
    b_c = ttk.Frame(filtre)
    b_c.pack(side="left")
    baslangic = ttk.Entry(b_c, width=11)
    baslangic.pack(side="left")
    baslangic.insert(0, _tarih(date.today().replace(day=1)))
    takvim_butonu(b_c, baslangic)

    ttk.Label(filtre, text="Bitiş:").pack(side="left", padx=(6, 0))
    e_c = ttk.Frame(filtre)
    e_c.pack(side="left")
    bitis = ttk.Entry(e_c, width=11)
    bitis.pack(side="left")
    bitis.insert(0, _tarih(date.today()))
    takvim_butonu(e_c, bitis)

    filtre2 = ttk.Frame(app.icerik)
    filtre2.pack(fill="x", pady=4)
    ttk.Label(filtre2, text="Stok:").pack(side="left")
    stok = ttk.Entry(filtre2, width=12)
    stok.pack(side="left", padx=4)

    depolar = ["(Tümü)"] + [d.ad for d in StokService.depolar()]
    ttk.Label(filtre2, text="Depo:").pack(side="left", padx=(8, 2))
    depo = ttk.Combobox(filtre2, values=depolar, state="readonly", width=14)
    depo.set("(Tümü)")
    depo.pack(side="left")

    turler = ["(Tümü)"] + sorted(set(GIRIS_HAREKETLERI + CIKIS_HAREKETLERI))
    ttk.Label(filtre2, text="Hareket:").pack(side="left", padx=(8, 2))
    tur = ttk.Combobox(filtre2, values=turler, state="readonly", width=16)
    tur.set("(Tümü)")
    tur.pack(side="left")

    ttk.Label(filtre2, text="Belge:").pack(side="left", padx=(8, 2))
    belge = ttk.Entry(filtre2, width=12)
    belge.pack(side="left")
    ttk.Label(filtre2, text="Lot:").pack(side="left", padx=(8, 2))
    lot = ttk.Entry(filtre2, width=10)
    lot.pack(side="left")

    kolonlar = ("tarih", "tur", "belge", "kod", "ad", DURUM_KOLONU, "depo", "lot", "yon", "miktar", "maliyet",
                "tutar")
    basliklar = ("Tarih", "Hareket", "Belge", "Kod", "Ad", DURUM_BASLIGI, "Depo", "Lot", "+/−", "Miktar",
                 "Br. Maliyet", "Tutar")

    def _kapsam_degisti(_k=None):
        _tabloyu_bosalt(tablo, ozet, _son_hareket)
        getir()

    def _temizle():
        _tarih_yaz(baslangic, date.today().replace(day=1))
        _tarih_yaz(bitis, date.today())
        for giris in (stok, belge, lot):
            giris.delete(0, "end")
        depo.set("(Tümü)")
        tur.set("(Tümü)")
        kapsam_secici.sifirla()
        _kapsam_degisti()

    kapsam_secici = _kapsam_seridi(
        app, _kapsam_degisti, _temizle, lambda: _kolon_ayarlari(app, tablo, dict(zip(kolonlar, basliklar))))

    ozet = ttk.Label(app.icerik, text="")
    ozet.pack(anchor="w", pady=4)
    tablo = _tablo(
        app.icerik,
        kolonlar,
        basliklar,
        (85, 110, 100, 80, 150, 85, 90, 90, 40, 70, 95, 95),
        filtre_parent=app,
    )
    _son_hareket = {"rapor": None}

    def _hareket_goster_filtre():
        rapor = _son_hareket["rapor"]
        if not rapor:
            return
        _tablo_filtreli_doldur(
            tablo,
            rapor["satirlar"],
            lambda s: (
                _tarih(s["tarih"]), s["hareket_turu"], s["belge_no"],
                s["stok_kodu"], s["stok_adi"][:22], s.get("stok_durumu", "—"), s["depo"], s["lot_no"],
                s["yon"], s["miktar"], _para(s["birim_maliyet"]), _para(s["tutar"]),
            ),
            ozet_lbl=ozet,
            ozet_ekstra=_kapsam_ozeti(kapsam_secici),
        )

    tablo._liste_filtre_durum["yenile"] = _hareket_goster_filtre  # type: ignore[attr-defined]

    def getir():
        try:
            b = _tarih_oku(baslangic)
            e = _tarih_oku(bitis)
        except ValueError:
            messagebox.showerror("Tarih", "Tarihleri gg.aa.yyyy girin.", parent=app)
            return
        parametreler = dict(
            baslangic=b,
            bitis=e,
            stok=stok.get().strip() or None,
            depo_adi=None if depo.get() == "(Tümü)" else depo.get(),
            hareket_turu=None if tur.get() == "(Tümü)" else tur.get(),
            belge_no=belge.get().strip() or None,
            lot=lot.get().strip() or None,
            kapsam=kapsam_secici.kapsam(),
        )

        def goster(rapor):
            tablo._liste_filtre_durum["filtre"].clear()  # type: ignore[attr-defined]
            _son_hareket["rapor"] = rapor
            _hareket_goster_filtre()

        arka_plan_rapor(app, ozet, buton, lambda: RaporService.stok_hareket_raporu(**parametreler),
                        goster, "Stok hareket raporu")

    buton = ttk.Button(filtre2, text="Raporu Getir", command=getir)
    buton.pack(side="left", padx=10)
    getir()