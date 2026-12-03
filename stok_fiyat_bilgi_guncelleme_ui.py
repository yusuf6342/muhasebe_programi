"""Stoklar → Fiyat ve Bilgi Güncelleme — ortak filtre + 5 sekme."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import tkinter as tk
from tkinter import messagebox, ttk

from database.stok_service import (
    SATIS_FIYAT_ADLARI,
    STOK_FIYAT_ADLARI,
    StokService,
    aktif_satis_fiyat_kodlari,
    satis_fiyat_gorunen_ad,
)
from database.satis_siparisi_service import decimal
from satis_tema import (
    ACIK_BG,
    BEYAZ,
    CIZGI,
    IKINCIL,
    LACIVERT,
    font,
    hub_ust_baslik,
    stil_uygula,
    tk_buton,
    treeview_stil,
)
from ui_takvim import takvim_entry_bagla

BAZ_SECENEKLERI = (
    "MEVCUT SATIŞ FİYATI",
    "SON NET ALIŞ",
) + tuple(STOK_FIYAT_ADLARI)

MUHASEBE_ETIKET = (
    ("muhasebe_alis_kodu", "Alımlar (Alış)"),
    ("muhasebe_satis_kodu", "Satışlar"),
    ("muhasebe_stok_kodu", "Stok"),
    ("muhasebe_maliyet_kodu", "Maliyet"),
    ("muhasebe_kdv_alis_kodu", "KDV Alış"),
    ("muhasebe_kdv_satis_kodu", "KDV Satış"),
)

_DEGISTI_BG = "#FFF3CD"


def _para(tutar, *, kurus: bool = True):
    """Liste/önizleme: kuruşları gizleme (≥1 → 2 hane; <1 → 4 hane)."""
    if tutar is None:
        return "—"
    try:
        t = Decimal(str(tutar))
    except Exception:
        return "—"
    if abs(t) >= 1 or t == 0:
        q = t.quantize(Decimal("0.01"))
        s = f"{q:.2f}"
    else:
        q = t.quantize(Decimal("0.0001"))
        s = f"{q:.4f}".rstrip("0").rstrip(".")
        if "." not in s:
            s = f"{Decimal(s):.2f}"
    return f"{s.replace('.', ',')} TL"


def _tarih_parse(metin: str):
    metin = (metin or "").strip()
    if not metin:
        return None
    return datetime.strptime(metin, "%d.%m.%Y").date()


def _fiyat_metin_coz(metin: str) -> Decimal:
    ham = (metin or "").strip()
    if not ham:
        raise ValueError("Fiyat boş olamaz.")
    # 1.234,56 veya 1234,56 veya 1234.56
    temiz = ham.replace("TL", "").replace("tl", "").strip().replace(" ", "")
    if "," in temiz and "." in temiz:
        temiz = temiz.replace(".", "").replace(",", ".")
    elif "," in temiz:
        temiz = temiz.replace(",", ".")
    try:
        deger = Decimal(temiz)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Geçersiz fiyat: {metin!r}") from exc
    if deger < 0:
        raise ValueError("Negatif fiyat kabul edilmez.")
    return deger


def stok_fiyat_bilgi_guncelleme_goster(app, *, sekme: str | None = None) -> None:
    app._icerigi_temizle()
    stil_uygula(root=app)
    try:
        app.icerik.configure(bg=ACIK_BG)
    except tk.TclError:
        pass
    for anahtar, dugme in getattr(app, "menu_dugmeleri", {}).items():
        dugme.configure(
            style="SeciliMenu.TButton" if anahtar == "stoklar" else "Menu.TButton"
        )

    durum = {
        "liste": [],
        "secimler": set(),
        "manuel_degisim": {},  # (stok_id, fiyat_adi) -> Decimal
        "filtre_meta": {},
        "kayitli_sf": {},  # stok_id -> Decimal|None (hedef sütun kayıtlı)
        "formul_onizleme": [],
        "formul_gecerli": False,
        "hedef_fiyat_adi": "SATIŞ FİYATI 1",
        "edit": None,  # {iid, entry, eski}
    }

    kok = tk.Frame(app.icerik, bg=ACIK_BG)
    kok.pack(fill="both", expand=True)
    kok.columnconfigure(0, weight=1)
    kok.rowconfigure(1, weight=1)

    baslik_alani = tk.Frame(kok, bg=ACIK_BG)
    baslik_alani.grid(row=0, column=0, sticky="ew")
    hub_ust_baslik(
        baslik_alani,
        baslik="FİYAT VE BİLGİ GÜNCELLEME",
        alt_baslik=(
            "Tarih filtresi seçilen esasa göre çalışır. Son net alış: alış faturası → "
            "yoksa devir kart ALIŞ (KDV hariç); faturalara tarih yazılmaz."
        ),
        app=app,
        geri_komut=lambda: app.sayfa_goster("stoklar"),
        geri_metin="← Stoklar",
    )

    govde = tk.Frame(kok, bg=ACIK_BG)
    govde.grid(row=1, column=0, sticky="nsew", padx=12, pady=4)
    govde.columnconfigure(1, weight=1)
    govde.rowconfigure(0, weight=1)

    # —— Sol: Kriterler ——
    sol = tk.Frame(govde, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI, width=300)
    sol.grid(row=0, column=0, sticky="ns", padx=(0, 8))
    sol.grid_propagate(False)
    sol.columnconfigure(0, weight=1)

    tk.Label(sol, text="Kriterler", bg=BEYAZ, fg=LACIVERT, font=font(11, "bold", app)).grid(
        row=0, column=0, sticky="w", padx=10, pady=(10, 4)
    )

    rapor_listesi = ["(Tümü)"] + StokService.secenekleri_listele("rapor_grubu")
    marka_listesi = ["(Tümü)"] + StokService.secenekleri_listele("marka")

    def _lbl(r, metin):
        tk.Label(sol, text=metin, bg=BEYAZ, fg=IKINCIL, font=font(8, root=app)).grid(
            row=r, column=0, sticky="w", padx=10, pady=(6, 0)
        )

    _lbl(1, "Rapor grubu")
    rapor_cb = ttk.Combobox(sol, values=rapor_listesi, state="readonly", width=30)
    rapor_cb.set("(Tümü)")
    rapor_cb.grid(row=2, column=0, sticky="ew", padx=10)

    _lbl(3, "Stok adı içerir")
    ad_icerir = ttk.Entry(sol, width=32)
    ad_icerir.grid(row=4, column=0, sticky="ew", padx=10)

    _lbl(5, "Kod / barkod")
    kod_ara = ttk.Entry(sol, width=32)
    kod_ara.grid(row=6, column=0, sticky="ew", padx=10)

    _lbl(7, "Tarih esası")
    tarih_esasi_cb = ttk.Combobox(
        sol,
        values=("Fatura Geliş Tarihi", "Fatura Tarihi"),
        state="readonly",
        width=30,
    )
    tarih_esasi_cb.set("Fatura Geliş Tarihi")
    tarih_esasi_cb.grid(row=8, column=0, sticky="ew", padx=10)

    lbl_bas = tk.Label(sol, text="Fatura geliş başlangıç", bg=BEYAZ, fg=IKINCIL, font=font(8, root=app))
    lbl_bas.grid(row=9, column=0, sticky="w", padx=10, pady=(6, 0))
    gelis_bas = ttk.Entry(sol, width=32)
    gelis_bas.grid(row=10, column=0, sticky="ew", padx=10)
    takvim_entry_bagla(gelis_bas, on_select=lambda: _filtre_degisti())

    lbl_bit = tk.Label(sol, text="Fatura geliş bitiş", bg=BEYAZ, fg=IKINCIL, font=font(8, root=app))
    lbl_bit.grid(row=11, column=0, sticky="w", padx=10, pady=(6, 0))
    gelis_bit = ttk.Entry(sol, width=32)
    gelis_bit.grid(row=12, column=0, sticky="ew", padx=10)
    takvim_entry_bagla(gelis_bit, on_select=lambda: _filtre_degisti())

    _lbl(13, "Aktiflik")
    aktiflik = ttk.Combobox(
        sol, values=("Aktifler", "Pasifler", "Tümü"), state="readonly", width=30
    )
    aktiflik.set("Aktifler")
    aktiflik.grid(row=14, column=0, sticky="ew", padx=10)

    _lbl(15, "Marka")
    marka_cb = ttk.Combobox(sol, values=marka_listesi, state="readonly", width=30)
    marka_cb.set("(Tümü)")
    marka_cb.grid(row=16, column=0, sticky="ew", padx=10)

    def _tarih_esasi_kod():
        return (
            "fatura_tarihi"
            if (tarih_esasi_cb.get() or "").startswith("Fatura Tarihi")
            else "gelis_tarihi"
        )

    def _tarih_esasi_etiket_guncelle(_e=None):
        if _tarih_esasi_kod() == "fatura_tarihi":
            lbl_bas.configure(text="Fatura tarihi başlangıç")
            lbl_bit.configure(text="Fatura tarihi bitiş")
        else:
            lbl_bas.configure(text="Fatura geliş başlangıç")
            lbl_bit.configure(text="Fatura geliş bitiş")
        _filtre_degisti()

    tarih_esasi_cb.bind("<<ComboboxSelected>>", _tarih_esasi_etiket_guncelle)

    def _aktiflik_kod():
        a = aktiflik.get()
        if a == "Pasifler":
            return "pasif"
        if a == "Tümü":
            return "tumu"
        return "aktif"

    def _hedef_adi_cozumle(gorunen: str) -> str:
        for a in SATIS_FIYAT_ADLARI:
            if a == gorunen or satis_fiyat_gorunen_ad(a) == gorunen:
                return a
        return (gorunen or "SATIŞ FİYATI 1").strip()

    def _filtre_kw():
        try:
            bas = _tarih_parse(gelis_bas.get())
            bit = _tarih_parse(gelis_bit.get())
        except ValueError as exc:
            raise ValueError(
                f"Tarih gg.aa.yyyy olmalı (ör. 01.11.2026). Ayrıntı: {exc}"
            ) from exc
        if bas and bit and bas > bit:
            raise ValueError(
                f"Başlangıç ({bas.strftime('%d.%m.%Y')}) bitişten "
                f"({bit.strftime('%d.%m.%Y')}) büyük olamaz."
            )
        return dict(
            rapor_grubu=rapor_cb.get(),
            stok_filtre=kod_ara.get().strip(),
            ad_icerir=ad_icerir.get().strip(),
            marka=marka_cb.get(),
            aktiflik=_aktiflik_kod(),
            fatura_gelis_bas=bas,
            fatura_gelis_bit=bit,
            tarih_esasi=_tarih_esasi_kod(),
        )

    def _formul_iptal(*, sessiz=False):
        durum["formul_onizleme"] = []
        durum["formul_gecerli"] = False
        app._fiyat_bilgi_onizleme = []
        for item in oniz_tab.get_children():
            oniz_tab.delete(item)
        try:
            uygula_btn.configure(state="disabled")
        except tk.TclError:
            pass
        if not sessiz:
            ozet_formul.configure(text="Önizleme yok · Uygula pasif")

    def _filtre_degisti():
        durum["filtre_meta"] = {}
        _formul_iptal(sessiz=True)
        ozet_formul.configure(text="Filtre/formül değişti — yeniden önizleyin")

    for w in (rapor_cb, ad_icerir, kod_ara, gelis_bas, gelis_bit, aktiflik, marka_cb):
        w.bind("<<ComboboxSelected>>", lambda _e: _filtre_degisti())
        w.bind("<KeyRelease>", lambda _e: _filtre_degisti())

    ozet = tk.Label(
        sol,
        text="Bulunan: 0 · Seçili: 0 · Bekleyen manuel: 0",
        bg=BEYAZ,
        fg=LACIVERT,
        font=font(9, root=app),
        wraplength=270,
        justify="left",
    )
    ozet.grid(row=17, column=0, sticky="ew", padx=10, pady=(10, 4))

    # Geliş tarihi eksik — satır içi bilgi (modal değil)
    bilgi_fr = tk.Frame(sol, bg="#FFF8E7", highlightthickness=1, highlightbackground="#E0C56E")
    bilgi_fr.grid(row=18, column=0, sticky="ew", padx=10, pady=(0, 6))
    bilgi_fr.grid_remove()
    bilgi_lbl = tk.Label(
        bilgi_fr,
        text="",
        bg="#FFF8E7",
        fg="#5C4A00",
        font=font(8, root=app),
        wraplength=260,
        justify="left",
        anchor="w",
    )
    bilgi_lbl.pack(fill="x", padx=6, pady=(4, 0))
    bilgi_ayrinti = {"metin": ""}

    def _bilgi_ayrinti_ac():
        metin = bilgi_ayrinti.get("metin") or ""
        if not metin:
            return
        messagebox.showinfo("Tarih filtresi ayrıntı", metin, parent=app)

    tk_buton(bilgi_fr, "Ayrıntı…", _bilgi_ayrinti_ac, rol="ikincil").pack(
        anchor="e", padx=6, pady=(2, 4)
    )

    def _bilgi_goster(kisa: str, ayrinti: str = ""):
        if not kisa:
            bilgi_fr.grid_remove()
            bilgi_ayrinti["metin"] = ""
            return
        bilgi_lbl.configure(text=kisa)
        bilgi_ayrinti["metin"] = ayrinti or kisa
        bilgi_fr.grid()

    def _bilgi_gizle():
        _bilgi_goster("")

    def _ozet_yenile():
        metin = (
            f"Bulunan: {len(durum['liste'])} · Seçili: {len(durum['secimler'])} · "
            f"Bekleyen manuel: {len(durum['manuel_degisim'])}"
        )
        oz = (
            StokService.son_net_alis_ozet(durum["filtre_meta"])
            if durum.get("filtre_meta")
            else {}
        )
        if oz:
            metin += (
                f"\nNet alış: fatura {oz.get('alis_faturasi', 0)} · "
                f"devir {oz.get('devir', 0)} · yok {oz.get('bulunamadi', 0)}"
            )
        ozet.configure(text=metin)

    def _sf_goster(stok_id: int, kayitli):
        key = (stok_id, durum["hedef_fiyat_adi"])
        if key in durum["manuel_degisim"]:
            return _para(durum["manuel_degisim"][key])
        return _para(kayitli)

    def listeyi_doldur(stoklar, meta=None):
        _edit_bitir(iptal=True)
        durum["liste"] = list(stoklar)
        durum["secimler"].clear()
        durum["filtre_meta"] = meta or {}
        durum["kayitli_sf"].clear()
        hedef = durum["hedef_fiyat_adi"]
        for item in tablo.get_children():
            tablo.delete(item)
        for stok in stoklar:
            kod = (stok.stok_kodu or "").strip()
            m = durum["filtre_meta"].get(kod) or {}
            fiyatlar = {(f.fiyat_adi or "").strip(): f.tutar for f in (stok.fiyatlar or [])}
            sf = fiyatlar.get(hedef)
            durum["kayitli_sf"][stok.id] = sf
            son_gel = m.get("son_gelis")
            net = m.get("son_net_alis")
            adet = m.get("fatura_adet")
            kaynak = m.get("net_alis_kaynak_etiket") or "—"
            tablo.insert(
                "",
                "end",
                iid=str(stok.id),
                values=(
                    "☐",
                    stok.stok_kodu,
                    (stok.stok_adi or "")[:42],
                    stok.rapor_grubu or "",
                    "Aktif" if stok.aktif else "Pasif",
                    _sf_goster(stok.id, sf),
                    adet if adet else "—",
                    son_gel.strftime("%d.%m.%Y") if son_gel else "—",
                    _para(net) if net is not None else "—",
                    kaynak,
                ),
                tags=("degisti",) if (stok.id, hedef) in durum["manuel_degisim"] else (),
            )
        _ozet_yenile()

    def bul():
        try:
            kw = _filtre_kw()
        except ValueError as hata:
            messagebox.showerror("Filtre", str(hata), parent=app)
            return
        stoklar, uyari = StokService.toplu_fiyat_stoklari_filtrele(**kw, return_uyari=True)
        kodlar = [(s.stok_kodu or "").strip() for s in stoklar]
        meta = StokService._alis_fatura_stok_meta(
            kw.get("fatura_gelis_bas"),
            kw.get("fatura_gelis_bit"),
            stok_kodlari=kodlar,
            tarih_esasi=kw.get("tarih_esasi", "gelis_tarihi"),
        )
        StokService.son_net_alis_meta_tamamla(meta, kodlar)
        listeyi_doldur(stoklar, meta)
        _formul_iptal(sessiz=True)
        tarih_var = (
            kw.get("fatura_gelis_bas") is not None or kw.get("fatura_gelis_bit") is not None
        )
        if not tarih_var:
            _bilgi_gizle()
            return
        esasi = kw.get("tarih_esasi") or "gelis_tarihi"
        if not stoklar:
            if esasi == "gelis_tarihi":
                kisa = (
                    f"Eşleşen stok yok (geliş tarihi dolu: "
                    f"{uyari.get('gelis_dolu_fatura', 0)} fatura)."
                )
            else:
                kisa = (
                    f"Eşleşen stok yok (fatura tarihi aralığında "
                    f"{uyari.get('eslesen_fatura', 0)} fatura)."
                )
            ayr = kisa
            if uyari.get("gelis_bos_fatura_adet"):
                ornek = ", ".join(uyari.get("gelis_bos_fatura_ornek") or [])
                ayr = (
                    f"{kisa}\n\n"
                    f"Aynı aralıkta geliş tarihi boş: {uyari['gelis_bos_fatura_adet']} fatura "
                    f"(≈{uyari.get('fatura_tarihi_ref_stok', 0)} stok).\n"
                    f"Örnek: {ornek}\n"
                    "Bu faturalar «Fatura Geliş Tarihi» esasına alınmaz; veritabanına tarih "
                    "yazılmaz. Esası «Fatura Tarihi» yapabilir veya alışta Geliş Tarihi girebilirsiniz."
                )
            _bilgi_goster(kisa, ayr)
            return
        if esasi == "gelis_tarihi" and uyari.get("gelis_bos_fatura_adet"):
            ornek = ", ".join(uyari.get("gelis_bos_fatura_ornek") or [])
            kisa = (
                f"Geliş dolu: {uyari.get('gelis_dolu_fatura', 0)} fatura → "
                f"{len(stoklar)} stok. Geliş boş (hariç): "
                f"{uyari['gelis_bos_fatura_adet']} fatura "
                f"(≈{uyari.get('fatura_tarihi_ref_stok', 0)} stok)."
            )
            ayr = (
                f"{kisa}\nÖrnek: {ornek}\n\n"
                "Eksik geliş tarihleri filtreye alınmaz; DB'ye tarih yazılmaz. "
                "Tüm aralığı fatura tarihiyle görmek için Tarih esası = Fatura Tarihi."
            )
            _bilgi_goster(kisa, ayr)
        else:
            _bilgi_gizle()

    def temizle():
        rapor_cb.set("(Tümü)")
        ad_icerir.delete(0, "end")
        kod_ara.delete(0, "end")
        gelis_bas.delete(0, "end")
        gelis_bit.delete(0, "end")
        tarih_esasi_cb.set("Fatura Geliş Tarihi")
        _tarih_esasi_etiket_guncelle()
        aktiflik.set("Aktifler")
        marka_cb.set("(Tümü)")
        _bilgi_gizle()
        _filtre_degisti()
        listeyi_doldur([])

    def tum_stoklar():
        rapor_cb.set("(Tümü)")
        ad_icerir.delete(0, "end")
        kod_ara.delete(0, "end")
        gelis_bas.delete(0, "end")
        gelis_bit.delete(0, "end")
        marka_cb.set("(Tümü)")
        aktiflik.set("Aktifler")
        _bilgi_gizle()
        bul()

    btn_fr = tk.Frame(sol, bg=BEYAZ)
    btn_fr.grid(row=19, column=0, sticky="ew", padx=10, pady=(0, 12))
    tk_buton(btn_fr, "Bul", bul, rol="birincil").pack(fill="x", pady=2)
    tk_buton(btn_fr, "Kriterleri Temizle", temizle, rol="ikincil").pack(fill="x", pady=2)
    tk_buton(btn_fr, "Tüm Stokları Listele", tum_stoklar, rol="ikincil").pack(fill="x", pady=2)

    # —— Sağ ——
    sag = tk.Frame(govde, bg=ACIK_BG)
    sag.grid(row=0, column=1, sticky="nsew")
    sag.columnconfigure(0, weight=1)
    sag.rowconfigure(0, weight=2)
    sag.rowconfigure(1, weight=3)

    tablo_fr = tk.Frame(sag, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
    tablo_fr.grid(row=0, column=0, sticky="nsew", pady=(0, 6))
    tablo_fr.columnconfigure(0, weight=1)
    tablo_fr.rowconfigure(0, weight=1)

    sutunlar = (
        "sec",
        "kod",
        "ad",
        "grup",
        "aktif",
        "sf",
        "fatura",
        "son_gelis",
        "net_alis",
        "kaynak",
    )
    tablo = ttk.Treeview(
        tablo_fr,
        columns=sutunlar,
        show="headings",
        selectmode="browse",
        style="Satis.Treeview",
    )
    treeview_stil(tablo)
    tablo.tag_configure("degisti", background=_DEGISTI_BG)
    basliklar = {
        "sec": "✓",
        "kod": "Stok Kodu",
        "ad": "Stok Adı",
        "grup": "Rapor Grubu",
        "aktif": "Aktiflik",
        "sf": "Satış Fiyatı 1",
        "fatura": "Fatura Adedi",
        "son_gelis": "Son Geliş",
        "net_alis": "Son Net Alış",
        "kaynak": "Fiyat Kaynağı",
    }
    gen = {
        "sec": 36,
        "kod": 95,
        "ad": 180,
        "grup": 90,
        "aktif": 55,
        "sf": 100,
        "fatura": 80,
        "son_gelis": 90,
        "net_alis": 110,
        "kaynak": 100,
    }
    for c in sutunlar:
        tablo.heading(c, text=basliklar[c])
        tablo.column(c, width=gen[c], minwidth=40, anchor="w" if c != "sec" else "center")
    sy = ttk.Scrollbar(tablo_fr, orient="vertical", command=tablo.yview)
    sx = ttk.Scrollbar(tablo_fr, orient="horizontal", command=tablo.xview)
    tablo.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
    tablo.grid(row=0, column=0, sticky="nsew")
    sy.grid(row=0, column=1, sticky="ns")
    sx.grid(row=1, column=0, sticky="ew")

    def _secim_guncelle(stok_id: int, secili: bool):
        iid = str(stok_id)
        if not tablo.exists(iid):
            return
        vals = list(tablo.item(iid, "values"))
        vals[0] = "☑" if secili else "☐"
        tablo.item(iid, values=vals)
        if secili:
            durum["secimler"].add(stok_id)
        else:
            durum["secimler"].discard(stok_id)
        _ozet_yenile()

    def _secim_tikla(event):
        if tablo.identify_region(event.x, event.y) != "cell":
            return
        if tablo.identify_column(event.x) != "#1":
            return
        iid = tablo.identify_row(event.y)
        if not iid:
            return
        sid = int(iid)
        _secim_guncelle(sid, sid not in durum["secimler"])
        return "break"

    tablo.bind("<Button-1>", _secim_tikla)

    # —— Inline fiyat edit ——
    def _edit_bitir(iptal=False, *, sonrakine=False):
        ed = durum.get("edit")
        if not ed:
            return None
        entry = ed["entry"]
        iid = ed["iid"]
        sid = int(iid)
        try:
            metin = entry.get()
        except tk.TclError:
            metin = ""
        try:
            entry.destroy()
        except tk.TclError:
            pass
        durum["edit"] = None
        if iptal:
            return None
        try:
            yeni = _fiyat_metin_coz(metin)
        except ValueError as hata:
            messagebox.showerror("Fiyat", str(hata), parent=app)
            _satir_fiyat_yenile(sid)
            return None
        hedef = durum["hedef_fiyat_adi"]
        kayitli = durum["kayitli_sf"].get(sid)
        key = (sid, hedef)
        if kayitli is not None and Decimal(str(kayitli)) == yeni:
            durum["manuel_degisim"].pop(key, None)
        else:
            durum["manuel_degisim"][key] = yeni
        _satir_fiyat_yenile(sid)
        _ozet_yenile()
        if sonrakine:
            kids = list(tablo.get_children())
            try:
                ix = kids.index(iid)
            except ValueError:
                return None
            if ix + 1 < len(kids):
                nxt = kids[ix + 1]
                tablo.selection_set(nxt)
                tablo.focus(nxt)
                tablo.see(nxt)
                app.after(30, lambda: _hucre_duzenle(nxt))
        return yeni

    def _satir_fiyat_yenile(sid: int):
        iid = str(sid)
        if not tablo.exists(iid):
            return
        vals = list(tablo.item(iid, "values"))
        vals[5] = _sf_goster(sid, durum["kayitli_sf"].get(sid))
        tags = ("degisti",) if (sid, durum["hedef_fiyat_adi"]) in durum["manuel_degisim"] else ()
        tablo.item(iid, values=vals, tags=tags)

    def _hucre_duzenle(iid: str | None = None):
        _edit_bitir(iptal=True)
        if iid is None:
            sec = tablo.selection()
            if not sec:
                messagebox.showinfo("Seçim", "Düzenlemek için bir stok satırı seçin.", parent=app)
                return
            iid = sec[0]
        if not tablo.exists(iid):
            return
        bbox = tablo.bbox(iid, column="sf")
        if not bbox:
            tablo.see(iid)
            app.update_idletasks()
            bbox = tablo.bbox(iid, column="sf")
        if not bbox:
            return
        sid = int(iid)
        key = (sid, durum["hedef_fiyat_adi"])
        if key in durum["manuel_degisim"]:
            baslangic = durum["manuel_degisim"][key]
        else:
            baslangic = durum["kayitli_sf"].get(sid)
        metin = "" if baslangic is None else str(baslangic).replace(".", ",")
        x, y, w, h = bbox
        entry = tk.Entry(tablo, font=font(10, root=app))
        entry.place(x=x, y=y, width=max(w, 80), height=h)
        entry.insert(0, metin)
        entry.select_range(0, "end")
        entry.focus_set()
        durum["edit"] = {"iid": iid, "entry": entry, "eski": baslangic}

        def _enter(_e=None):
            _edit_bitir(iptal=False, sonrakine=False)
            return "break"

        def _tab(_e=None):
            _edit_bitir(iptal=False, sonrakine=True)
            return "break"

        def _esc(_e=None):
            _edit_bitir(iptal=True)
            return "break"

        entry.bind("<Return>", _enter)
        entry.bind("<KP_Enter>", _enter)
        entry.bind("<Tab>", _tab)
        entry.bind("<Escape>", _esc)

        def _focus_out(_e=None):
            # Ayrı dialog yok; odak kaybında bekleyen değere al (Enter şart değil)
            app.after_idle(lambda: _edit_bitir(iptal=False) if durum.get("edit") else None)

        entry.bind("<FocusOut>", _focus_out)

    def _cift_tikla(event):
        if tablo.identify_region(event.x, event.y) != "cell":
            return
        col = tablo.identify_column(event.x)
        # sf = 6. sütun (#6)
        if col != "#6":
            return
        iid = tablo.identify_row(event.y)
        if iid:
            tablo.selection_set(iid)
            _hucre_duzenle(iid)
        return "break"

    tablo.bind("<Double-1>", _cift_tikla)

    def tumunu_sec():
        for s in durum["liste"]:
            _secim_guncelle(s.id, True)

    def secimi_temizle():
        for sid in list(durum["secimler"]):
            _secim_guncelle(sid, False)

    sec_fr = tk.Frame(tablo_fr, bg=BEYAZ)
    sec_fr.grid(row=2, column=0, columnspan=2, sticky="ew", padx=6, pady=4)
    tk_buton(sec_fr, "Tümünü Seç", tumunu_sec, rol="ikincil").pack(side="left")
    tk_buton(sec_fr, "Seçimi Temizle", secimi_temizle, rol="ikincil").pack(side="left", padx=6)

    def hedef_idler(*, bulunan_tumu: bool) -> list[int]:
        if bulunan_tumu:
            return [s.id for s in durum["liste"]]
        return sorted(durum["secimler"])

    nb = ttk.Notebook(sag)
    nb.grid(row=1, column=0, sticky="nsew")

    # ========== Manuel ==========
    sek_man = tk.Frame(nb, bg=ACIK_BG)
    nb.add(sek_man, text="Manuel Fiyat")
    tk.Label(
        sek_man,
        text=(
            "Fiyat hücresine çift tıklayın veya «Satır Fiyatını Değiştir». "
            "Enter=beklet · Tab=sonraki · Esc=iptal. Salt okunur: fatura adedi / son geliş / net alış."
        ),
        bg=ACIK_BG,
        fg=IKINCIL,
        wraplength=720,
        justify="left",
    ).pack(anchor="w", padx=8, pady=6)
    man_fr = tk.Frame(sek_man, bg=ACIK_BG)
    man_fr.pack(fill="x", padx=8)
    tk.Label(man_fr, text="Hedef fiyat:", bg=ACIK_BG).pack(side="left")
    man_degerler = [
        satis_fiyat_gorunen_ad(a) for a in (aktif_satis_fiyat_kodlari() or SATIS_FIYAT_ADLARI[:5])
    ]
    man_hedef = ttk.Combobox(man_fr, values=man_degerler or list(SATIS_FIYAT_ADLARI), state="readonly", width=22)
    man_hedef.set(man_degerler[0] if man_degerler else "SATIŞ FİYATI 1")
    man_hedef.pack(side="left", padx=6)

    def _hedef_degisti(_e=None):
        durum["hedef_fiyat_adi"] = _hedef_adi_cozumle(man_hedef.get())
        tablo.heading("sf", text=satis_fiyat_gorunen_ad(durum["hedef_fiyat_adi"]) or durum["hedef_fiyat_adi"])
        # Kayıtlı fiyatları hedefe göre yenile
        for s in durum["liste"]:
            fiyatlar = {(f.fiyat_adi or "").strip(): f.tutar for f in (s.fiyatlar or [])}
            durum["kayitli_sf"][s.id] = fiyatlar.get(durum["hedef_fiyat_adi"])
            _satir_fiyat_yenile(s.id)
        _filtre_degisti()

    man_hedef.bind("<<ComboboxSelected>>", _hedef_degisti)
    durum["hedef_fiyat_adi"] = _hedef_adi_cozumle(man_hedef.get())
    tablo.heading("sf", text=satis_fiyat_gorunen_ad(durum["hedef_fiyat_adi"]) or "Satış Fiyatı")

    def manuel_vazgec():
        _edit_bitir(iptal=True)
        durum["manuel_degisim"].clear()
        for s in durum["liste"]:
            _satir_fiyat_yenile(s.id)
        _ozet_yenile()

    def manuel_kaydet():
        _edit_bitir(iptal=False)  # aktif editördeki değer de dahil
        if not durum["manuel_degisim"]:
            messagebox.showinfo("Manuel", "Bekleyen değişiklik yok.", parent=app)
            return
        paket = [
            {"stok_id": sid, "fiyat_adi": fad, "yeni_tutar": tutar}
            for (sid, fad), tutar in durum["manuel_degisim"].items()
        ]
        if not messagebox.askyesno(
            "Onay", f"{len(paket)} fiyat alanı güncellensin mi?", parent=app
        ):
            return
        try:
            sonuc = StokService.toplu_manuel_fiyat_uygula(paket)
        except ValueError as hata:
            messagebox.showerror("Kayıt", str(hata), parent=app)
            return
        except Exception as hata:
            messagebox.showerror("Kayıt", f"Kayıt başarısız; bekleyenler korundu.\n{hata}", parent=app)
            return
        durum["manuel_degisim"].clear()
        messagebox.showinfo("Tamam", f"{sonuc['stok_adet']} stok güncellendi.", parent=app)
        bul()

    tk_buton(man_fr, "Satır Fiyatını Değiştir", lambda: _hucre_duzenle(None), rol="ikincil").pack(
        side="left", padx=8
    )
    tk_buton(man_fr, "Bekleyenleri Vazgeç", manuel_vazgec, rol="ikincil").pack(side="left")
    tk_buton(man_fr, "Değişenleri Kaydet", manuel_kaydet, rol="birincil").pack(side="left", padx=8)

    # ========== Formül ==========
    sek_fiy = tk.Frame(nb, bg=ACIK_BG)
    nb.add(sek_fiy, text="Fiyat Değişikliği")
    ayar = ttk.LabelFrame(sek_fiy, text="Formül", padding=8)
    ayar.pack(fill="x", padx=8, pady=6)
    islem_yonu = tk.StringVar(value="zam")
    ttk.Radiobutton(ayar, text="Zam", variable=islem_yonu, value="zam").grid(row=0, column=0, sticky="w")
    ttk.Radiobutton(ayar, text="İndirim", variable=islem_yonu, value="indirim").grid(
        row=0, column=1, sticky="w", padx=8
    )
    yontem = tk.StringVar(value="yuzde")
    ttk.Radiobutton(ayar, text="Yüzde %", variable=yontem, value="yuzde").grid(
        row=0, column=2, sticky="w", padx=(16, 0)
    )
    ttk.Radiobutton(ayar, text="Sabit tutar (TL)", variable=yontem, value="sabit").grid(
        row=0, column=3, sticky="w", padx=8
    )
    ttk.Label(ayar, text="Baz:").grid(row=1, column=0, sticky="w", pady=(8, 0))
    baz = ttk.Combobox(ayar, values=list(BAZ_SECENEKLERI), state="readonly", width=24)
    baz.set("MEVCUT SATIŞ FİYATI")
    baz.grid(row=1, column=1, columnspan=2, sticky="w", pady=(8, 0))
    ttk.Label(ayar, text="Değer:").grid(row=2, column=0, sticky="w", pady=4)
    deger_e = ttk.Entry(ayar, width=12)
    deger_e.insert(0, "10")
    deger_e.grid(row=2, column=1, sticky="w", pady=4)
    ttk.Label(ayar, text="Hedef:").grid(row=2, column=2, sticky="w", padx=(12, 0))
    hedef_cb = ttk.Combobox(ayar, values=list(SATIS_FIYAT_ADLARI[:5]), state="readonly", width=18)
    hedef_cb.set("SATIŞ FİYATI 1")
    hedef_cb.grid(row=2, column=3, sticky="w")

    def _formul_alan_degisti(_e=None):
        _oniz_basliklari_guncelle()
        _filtre_degisti()

    for w in (baz, deger_e, hedef_cb):
        w.bind("<<ComboboxSelected>>", _formul_alan_degisti)
        w.bind("<KeyRelease>", _formul_alan_degisti)
    islem_yonu.trace_add("write", lambda *_: _filtre_degisti())
    yontem.trace_add("write", lambda *_: _filtre_degisti())

    oniz_cols = ("kod", "ad", "son_net", "kaynak", "mevcut", "onerilen", "fark", "not")
    oniz_tab = ttk.Treeview(
        sek_fiy,
        columns=oniz_cols,
        show="headings",
        height=8,
        style="Satis.Treeview",
    )
    _oniz_gen = {
        "kod": 90,
        "ad": 140,
        "son_net": 110,
        "kaynak": 95,
        "mevcut": 120,
        "onerilen": 130,
        "fark": 70,
        "not": 140,
    }

    def _oniz_basliklari_guncelle():
        hedef_ad = hedef_cb.get() or "SATIŞ FİYATI 1"
        basliklar = {
            "kod": "Kod",
            "ad": "Ad",
            "son_net": "Son Net Alış Fiyatı",
            "kaynak": "Fiyat Kaynağı",
            "mevcut": f"Mevcut {hedef_ad}",
            "onerilen": f"Önerilen {hedef_ad}",
            "fark": "Fark",
            "not": "Not",
        }
        for c in oniz_cols:
            oniz_tab.heading(c, text=basliklar[c])
            oniz_tab.column(c, width=_oniz_gen[c], minwidth=50)

    _oniz_basliklari_guncelle()
    oniz_sx = ttk.Scrollbar(sek_fiy, orient="horizontal", command=oniz_tab.xview)
    oniz_tab.configure(xscrollcommand=oniz_sx.set)
    oniz_tab.pack(fill="both", expand=True, padx=8, pady=(4, 0))
    oniz_sx.pack(fill="x", padx=8)
    ozet_formul = tk.Label(sek_fiy, text="Önizleme yok · Uygula pasif", bg=ACIK_BG, fg=IKINCIL)
    ozet_formul.pack(anchor="w", padx=8)

    def _formul_kw():
        kw = _filtre_kw()
        d = deger_e.get().strip() or "0"
        hedef = hedef_cb.get()
        if yontem.get() == "sabit":
            return "sabit", {hedef: decimal(d.replace(",", "."), "Tutar", Decimal("0"))}, {}, kw
        return "yuzde", {}, {hedef: decimal(d.replace(",", "."), "%", Decimal("0"))}, kw

    def formul_onizle(*, bulunan_tumu: bool):
        try:
            yt, tutarlar, yuzdeler, fkw = _formul_kw()
            idler = hedef_idler(bulunan_tumu=bulunan_tumu)
            if not bulunan_tumu and not idler:
                messagebox.showwarning(
                    "Seçim", "Önce stok işaretleyin veya Bulunan Tümü kullanın.", parent=app
                )
                return
            kayitlar = StokService.toplu_fiyat_onizle(
                baz.get(),
                yuzdeler,
                stok_filtre=fkw.get("stok_filtre", ""),
                rapor_grubu=fkw.get("rapor_grubu", ""),
                stok_idler=None if bulunan_tumu else idler,
                yontem=yt,
                islem_yonu=islem_yonu.get(),
                tutarlar=tutarlar if yt == "sabit" else None,
                ad_icerir=fkw.get("ad_icerir", ""),
                marka=fkw.get("marka", ""),
                aktiflik=fkw.get("aktiflik", "aktif"),
                fatura_gelis_bas=fkw.get("fatura_gelis_bas"),
                fatura_gelis_bit=fkw.get("fatura_gelis_bit"),
                tarih_esasi=fkw.get("tarih_esasi", "gelis_tarihi"),
                net_alis_meta=durum.get("filtre_meta") or None,
            )
            if not bulunan_tumu:
                id_set = set(idler)
                kayitlar = [k for k in kayitlar if k["stok_id"] in id_set]
        except ValueError as hata:
            messagebox.showerror("Önizleme", str(hata), parent=app)
            return
        durum["formul_onizleme"] = kayitlar
        durum["formul_gecerli"] = True
        app._fiyat_bilgi_onizleme = kayitlar
        _oniz_basliklari_guncelle()
        for item in oniz_tab.get_children():
            oniz_tab.delete(item)
        uygulanabilir = 0
        for k in kayitlar:
            son_net = k.get("son_alis")
            kaynak = k.get("net_alis_kaynak_etiket") or "—"
            if k.get("atlandi"):
                oniz_tab.insert(
                    "",
                    "end",
                    values=(
                        k["stok_kodu"],
                        (k["stok_adi"] or "")[:36],
                        _para(son_net) if son_net is not None else "—",
                        kaynak,
                        "—",
                        "—",
                        "—",
                        k["atlandi"],
                    ),
                )
                continue
            d0 = (k.get("degisimler") or [{}])[0]
            not_m = "Mevcut satıştan düşük" if d0.get("dusuk") else ""
            oniz_tab.insert(
                "",
                "end",
                values=(
                    k["stok_kodu"],
                    (k["stok_adi"] or "")[:36],
                    _para(son_net) if son_net is not None else "—",
                    kaynak,
                    _para(d0.get("eski")),
                    _para(d0.get("yeni")),
                    _para(d0.get("fark")),
                    not_m or "—",
                ),
            )
            uygulanabilir += 1
        uygula_btn.configure(state="normal" if uygulanabilir else "disabled")
        yon = "Zam" if islem_yonu.get() == "zam" else "İndirim"
        yt_m = "Yüzde" if yontem.get() == "yuzde" else "Sabit TL"
        ozet_formul.configure(
            text=(
                f"Baz: {baz.get()} · {yon}/{yt_m} {deger_e.get().strip() or '0'} · "
                f"Hedef: {hedef_cb.get()} · "
                f"Önizleme: {len(kayitlar)} · uygulanabilir: {uygulanabilir} "
                f"(Son Net Alış = KDV hariç; Alış Faturası → Devir)"
            )
        )

    def formul_uygula():
        if not durum.get("formul_gecerli"):
            messagebox.showinfo("Önizleme", "Geçerli önizleme yok. Yeniden önizleyin.", parent=app)
            return
        kayitlar = [k for k in (durum.get("formul_onizleme") or []) if k.get("degisimler")]
        if not kayitlar:
            messagebox.showinfo("Önizleme", "Uygulanacak satır yok.", parent=app)
            return
        if not messagebox.askyesno(
            "Onay", f"{len(kayitlar)} stok kartında fiyatlar güncellensin mi?", parent=app
        ):
            return
        try:
            yt, tutarlar, yuzdeler, fkw = _formul_kw()
            sonuc = StokService.toplu_fiyat_uygula(
                baz.get(),
                yuzdeler,
                stok_filtre=fkw.get("stok_filtre", ""),
                rapor_grubu=fkw.get("rapor_grubu", ""),
                stok_idler=[k["stok_id"] for k in kayitlar],
                yontem=yt,
                islem_yonu=islem_yonu.get(),
                tutarlar=tutarlar if yt == "sabit" else None,
                ad_icerir=fkw.get("ad_icerir", ""),
                marka=fkw.get("marka", ""),
                aktiflik=fkw.get("aktiflik", "aktif"),
                fatura_gelis_bas=fkw.get("fatura_gelis_bas"),
                fatura_gelis_bit=fkw.get("fatura_gelis_bit"),
            )
        except ValueError as hata:
            messagebox.showerror("Uygulama", str(hata), parent=app)
            return
        messagebox.showinfo("Tamam", f"{sonuc['stok_adet']} stok güncellendi.", parent=app)
        _formul_iptal(sessiz=True)
        bul()

    fbtn = tk.Frame(sek_fiy, bg=ACIK_BG)
    fbtn.pack(fill="x", padx=8, pady=4)
    tk_buton(
        fbtn, "Seçilenleri Önizle", lambda: formul_onizle(bulunan_tumu=False), rol="ikincil"
    ).pack(side="left")
    tk_buton(
        fbtn, "Bulunan Tümü Önizle", lambda: formul_onizle(bulunan_tumu=True), rol="ikincil"
    ).pack(side="left", padx=6)
    uygula_btn = tk_buton(fbtn, "Önizlemeyi Uygula", formul_uygula, rol="birincil")
    uygula_btn.pack(side="left", padx=8)
    try:
        uygula_btn.configure(state="disabled")
    except tk.TclError:
        pass
    tk_buton(fbtn, "Uygulamadan Vazgeç", lambda: _formul_iptal(sessiz=False), rol="ikincil").pack(
        side="left", padx=4
    )

    # ========== Bilgi ==========
    sek_bil = tk.Frame(nb, bg=ACIK_BG)
    nb.add(sek_bil, text="Bilgi Değişikliği")
    bil = ttk.LabelFrame(sek_bil, text="Değiştirilecek alanlar", padding=8)
    bil.pack(fill="x", padx=8, pady=8)
    deg_aktif = tk.BooleanVar(value=False)
    aktif_mod = tk.StringVar(value="aktif")
    ttk.Checkbutton(bil, text="Aktiflik", variable=deg_aktif).grid(row=0, column=0, sticky="w")
    ttk.Radiobutton(bil, text="Aktif yap", variable=aktif_mod, value="aktif").grid(row=0, column=1)
    ttk.Radiobutton(bil, text="Pasif yap", variable=aktif_mod, value="pasif").grid(row=0, column=2)
    deg_kdv = tk.BooleanVar(value=False)
    ttk.Checkbutton(bil, text="KDV %", variable=deg_kdv).grid(row=1, column=0, sticky="w", pady=4)
    kdv_e = ttk.Entry(bil, width=8)
    kdv_e.insert(0, "20")
    kdv_e.grid(row=1, column=1, sticky="w")
    deg_ind = tk.BooleanVar(value=False)
    ttk.Checkbutton(bil, text="İndirim %", variable=deg_ind).grid(row=2, column=0, sticky="w")
    ind_e = ttk.Entry(bil, width=8)
    ind_e.insert(0, "0")
    ind_e.grid(row=2, column=1, sticky="w")
    deg_marka = tk.BooleanVar(value=False)
    ttk.Checkbutton(bil, text="Marka", variable=deg_marka).grid(row=3, column=0, sticky="w", pady=4)
    marka_e = ttk.Combobox(bil, values=StokService.secenekleri_listele("marka"), width=22)
    marka_e.grid(row=3, column=1, columnspan=2, sticky="w")
    deg_model = tk.BooleanVar(value=False)
    ttk.Checkbutton(bil, text="Model", variable=deg_model).grid(row=4, column=0, sticky="w")
    model_e = ttk.Combobox(bil, values=StokService.secenekleri_listele("model"), width=22)
    model_e.grid(row=4, column=1, columnspan=2, sticky="w")
    deg_rapor = tk.BooleanVar(value=False)
    ttk.Checkbutton(bil, text="Rapor grubu", variable=deg_rapor).grid(row=5, column=0, sticky="w", pady=4)
    rapor_e = ttk.Combobox(bil, values=StokService.secenekleri_listele("rapor_grubu"), width=22)
    rapor_e.grid(row=5, column=1, columnspan=2, sticky="w")

    def _bilgi_alanlar():
        alanlar = {}
        if deg_aktif.get():
            alanlar["aktif"] = aktif_mod.get() == "aktif"
        if deg_kdv.get():
            alanlar["kdv_orani"] = kdv_e.get()
        if deg_ind.get():
            alanlar["iskonto_1"] = ind_e.get()
        if deg_marka.get():
            alanlar["marka"] = marka_e.get().strip() or None
        if deg_model.get():
            alanlar["model"] = model_e.get().strip() or None
        if deg_rapor.get():
            alanlar["rapor_grubu"] = rapor_e.get().strip() or None
        return alanlar

    def bilgi_uygula(*, bulunan_tumu: bool):
        idler = hedef_idler(bulunan_tumu=bulunan_tumu)
        if not idler:
            messagebox.showwarning("Seçim", "Uygulanacak stok yok.", parent=app)
            return
        alanlar = _bilgi_alanlar()
        if not alanlar:
            messagebox.showwarning("Alan", "En az bir alanı işaretleyin.", parent=app)
            return
        if not messagebox.askyesno("Onay", f"{len(idler)} stok güncellensin mi?", parent=app):
            return
        try:
            sonuc = StokService.toplu_bilgi_uygula(idler, alanlar)
        except ValueError as hata:
            messagebox.showerror("Bilgi", str(hata), parent=app)
            return
        messagebox.showinfo("Tamam", f"{sonuc['stok_adet']} stok güncellendi.", parent=app)
        bul()

    bbtn = tk.Frame(sek_bil, bg=ACIK_BG)
    bbtn.pack(fill="x", padx=8, pady=4)
    tk_buton(bbtn, "Seçilenleri Güncelle", lambda: bilgi_uygula(bulunan_tumu=False), rol="birincil").pack(
        side="left"
    )
    tk_buton(
        bbtn, "Bulunan Tümünü Güncelle", lambda: bilgi_uygula(bulunan_tumu=True), rol="ikincil"
    ).pack(side="left", padx=8)

    # ========== Muhasebe ==========
    sek_muh = tk.Frame(nb, bg=ACIK_BG)
    nb.add(sek_muh, text="Muhasebe Kodları")
    muh = ttk.LabelFrame(sek_muh, text="Hesap eşleştirme", padding=8)
    muh.pack(fill="x", padx=8, pady=8)
    muh_vars = {}
    muh_entries = {}
    for i, (alan, etiket) in enumerate(MUHASEBE_ETIKET):
        var = tk.BooleanVar(value=False)
        muh_vars[alan] = var
        ttk.Checkbutton(muh, text=etiket, variable=var).grid(row=i, column=0, sticky="w", pady=2)
        e = ttk.Entry(muh, width=18)
        e.grid(row=i, column=1, sticky="w", padx=8)
        muh_entries[alan] = e

    def muhasebe_uygula(*, bulunan_tumu: bool):
        idler = hedef_idler(bulunan_tumu=bulunan_tumu)
        if not idler:
            messagebox.showwarning("Seçim", "Uygulanacak stok yok.", parent=app)
            return
        kodlar = {a: muh_entries[a].get().strip() for a, v in muh_vars.items() if v.get()}
        if not kodlar:
            messagebox.showwarning("Alan", "En az bir hesap işaretleyin.", parent=app)
            return
        if not messagebox.askyesno("Onay", f"{len(idler)} stok güncellensin mi?", parent=app):
            return
        try:
            sonuc = StokService.toplu_muhasebe_uygula(idler, kodlar)
        except ValueError as hata:
            messagebox.showerror("Muhasebe", str(hata), parent=app)
            return
        messagebox.showinfo("Tamam", f"{sonuc['stok_adet']} stok güncellendi.", parent=app)
        bul()

    mbtn = tk.Frame(sek_muh, bg=ACIK_BG)
    mbtn.pack(fill="x", padx=8, pady=4)
    tk_buton(
        mbtn, "Seçilenleri Güncelle", lambda: muhasebe_uygula(bulunan_tumu=False), rol="birincil"
    ).pack(side="left")
    tk_buton(
        mbtn, "Bulunan Tümünü Güncelle", lambda: muhasebe_uygula(bulunan_tumu=True), rol="ikincil"
    ).pack(side="left", padx=8)

    # ========== Excel ==========
    sek_xl = tk.Frame(nb, bg=ACIK_BG)
    nb.add(sek_xl, text="Excel ile Güncelle")
    tk.Label(
        sek_xl,
        text="Stok Excel aktarım hub’ı şablon, içe alma ve doğrulama için açılır.",
        bg=ACIK_BG,
        fg=IKINCIL,
        wraplength=720,
        justify="left",
    ).pack(anchor="w", padx=12, pady=16)

    def excel_ac():
        from excel_aktarim_ui import excel_aktarim_hub_goster

        excel_aktarim_hub_goster(
            app,
            modul="stok",
            baslik="STOK — EXCEL VERİ AKTARIM",
            geri_fn=lambda: stok_fiyat_bilgi_guncelleme_goster(app, sekme="excel"),
        )

    tk_buton(sek_xl, "Stok Excel Aktarımını Aç", excel_ac, rol="birincil").pack(
        anchor="w", padx=12, pady=8
    )

    sekme_map = {"manuel": 0, "fiyat": 1, "bilgi": 2, "muhasebe": 3, "excel": 4}
    if sekme and sekme in sekme_map:
        nb.select(sekme_map[sekme])
