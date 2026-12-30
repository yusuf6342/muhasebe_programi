"""Finans → Banka Hareketleri — tüm banka hesap hareketleri (salt okuma liste).

Açmak / filtrelemek / dışa aktarmak mali kayıt üretmez. Evrak açma ve silme
mevcut finans hareket köprülerini kullanır.
"""

from __future__ import annotations

import json
import os
import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from liste_filtre_ui import (
    TIP_METIN,
    TIP_SAYI,
    TIP_TARIH,
    filtre_ozet_aciklama,
    satir_kolon_filtre_uygun,
)
from sutun_alti_filtre_ui import TreeviewSutunAltiFiltre

SAYFA_BOYUT = 200

KOLONLAR = (
    "sira",
    "grup",
    "ayri",
    "tarih",
    "saat",
    "banka",
    "hesap",
    "hesap_turu",
    "yon",
    "cari",
    "aciklama",
    "belge",
    "giris",
    "cikis",
    "pb",
    "kaynak_tur",
    "hesap_kodu",
    "iban",
    "cari_kodu",
    "karsi",
    "tl",
    "kur",
    "komisyon",
    "masraf",
    "kaynak",
    "transfer",
    "plan",
    "yansima",
    "vade",
    "kesim",
    "son_odeme",
    "sahiplik",
    "kart",
    "gg",
    "gelir_grup",
    "gelir_alt",
)
BASLIKLAR = {
    "sira": "Sıra",
    "grup": "İşlem grubu",
    "ayri": "Ayrıntılı tür",
    "tarih": "İşlem tarihi",
    "saat": "İşlem Saati",
    "banka": "Banka",
    "hesap": "Hesap",
    "hesap_turu": "Hesap türü",
    "yon": "Yön",
    "cari": "Cari / karşı taraf",
    "aciklama": "Açıklama",
    "belge": "Belge no",
    "giris": "Giriş",
    "cikis": "Çıkış",
    "pb": "PB",
    "kaynak_tur": "Kaynak tür",
    "hesap_kodu": "Hesap kodu",
    "iban": "IBAN",
    "cari_kodu": "Cari kodu",
    "karsi": "Karşı taraf",
    "tl": "TL karşılığı",
    "kur": "Kur",
    "komisyon": "Komisyon",
    "masraf": "Masraf",
    "kaynak": "Kayıt kaynağı",
    "transfer": "Transfer kimliği",
    "plan": "Plan ayrıntısı",
    "yansima": "Yansıma / valör",
    "vade": "Vade",
    "kesim": "Ekstre kesimi",
    "son_odeme": "Son ödeme",
    "sahiplik": "Şirket / şahıs",
    "kart": "Kart / POS",
    "gg": "Gelir / gider",
    "gelir_grup": "Gelir-gider grubu",
    "gelir_alt": "Alt grup",
}
GENISLIK = {
    "sira": 48, "grup": 110, "ayri": 150, "tarih": 95, "saat": 110,
    "banka": 110, "hesap": 150, "hesap_turu": 100, "yon": 60,
    "cari": 170, "aciklama": 180, "belge": 120, "giris": 95, "cikis": 95,
    "pb": 45, "kaynak_tur": 150, "hesap_kodu": 90, "iban": 140,
    "cari_kodu": 80, "karsi": 150, "tl": 95, "kur": 70, "komisyon": 80,
    "masraf": 80, "kaynak": 80, "transfer": 110, "plan": 70,
    "yansima": 95, "vade": 90, "kesim": 95, "son_odeme": 90,
    "sahiplik": 100, "kart": 140, "gg": 80, "gelir_grup": 130, "gelir_alt": 110,
}
VARSAYILAN_GORUNUR = (
    "sira", "grup", "ayri", "tarih", "banka", "hesap", "hesap_turu",
    "yon", "cari", "aciklama", "belge", "giris", "cikis", "pb",
)
TIPLER = {
    "sira": TIP_SAYI,
    "tarih": TIP_TARIH,
    "giris": TIP_SAYI,
    "cikis": TIP_SAYI,
    "tl": TIP_SAYI,
    "kur": TIP_SAYI,
    "komisyon": TIP_SAYI,
    "masraf": TIP_SAYI,
    "yansima": TIP_TARIH,
    "vade": TIP_TARIH,
    "kesim": TIP_TARIH,
    "son_odeme": TIP_TARIH,
}
SAG = frozenset({"sira", "giris", "cikis", "tl", "kur", "komisyon", "masraf"})


def _para(d) -> str:
    if d is None:
        return "—"
    try:
        n = Decimal(str(d))
    except Exception:
        return "—"
    s = f"{n:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih_metin(t) -> str:
    if t is None:
        return "—"
    if isinstance(t, datetime):
        t = t.date()
    if isinstance(t, date):
        return t.strftime("%d.%m.%Y")
    return str(t)


def _saat_metin(s) -> str:
    from database.islem_saati import BILINMIYOR, saat_sec
    from database.tahsilat_saati import tahsilat_belgesi_mi

    if isinstance(s, dict):
        saat = saat_sec(s.get("islem_saati"))
        if saat:
            return saat
        if tahsilat_belgesi_mi(s.get("belge_no"), s.get("ayrintili_tur") or s.get("islem_grubu")):
            return BILINMIYOR
        return ""
    saat = saat_sec(s)
    return saat or ""


def _gorunum_yolu() -> Path:
    try:
        from database.session_manager import oturum

        firma = (oturum.firma_kodu or "firma").replace("/", "_")
        kul = (oturum.kullanici_adi or "kullanici").replace("/", "_")
    except Exception:
        firma, kul = "firma", "kullanici"
    kok = Path(os.environ.get("LOCALAPPDATA") or ".") / "CinMuhasebe" / "gorunum"
    kok.mkdir(parents=True, exist_ok=True)
    return kok / f"banka_hareketleri_{firma}_{kul}.json"


def banka_hareketleri_sayfasi_goster(app):
    """Tek ekran — Finans menüsü ve sol menü aynı fonksiyonu çağırır."""
    from database.access import yetki_var
    from database.banka_hareketleri_service import (
        BankaHareketleriService as S,
        sirala_satirlar,
    )
    from finans_ui import (
        _finans_menu_isaretle,
        _hareket_listesi_belge_ac,
        _hareket_listesi_belge_bagla,
        _hareket_listesi_evrak_sil,
        banka_islemleri_menusu_goster,
        finans_menusu_goster,
    )
    from treeview_excel_cizgi import tabloya_izgara_bagla

    if not yetki_var("finans_goruntuleme", "goruntuleme"):
        messagebox.showerror("Yetki", "Banka hareketlerini görüntüleme yetkiniz yok.", parent=app)
        return

    app._icerigi_temizle()
    _finans_menu_isaretle(app)
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: banka_hareketleri_sayfasi_goster(app))

    onceki = getattr(app, "_bh_durum", None) or {}

    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="BANKA HAREKETLERİ", style="Baslik.TLabel").pack(side="left")
    ttk.Button(ust, text="← Finans Menüsü", command=lambda: finans_menusu_goster(app)).pack(
        side="right"
    )

    arac = ttk.Frame(app.icerik)
    arac.pack(fill="x", pady=(6, 2))
    arac2 = ttk.Frame(app.icerik)
    arac2.pack(fill="x", pady=(0, 2))

    durum = {
        "ham": [],
        "filtreli": [],
        "sutun": dict(onceki.get("sutun") or {}),
        "siralama": onceki.get("siralama"),
        "sayfa": 0,
        "token": 0,
        "panel": dict(onceki.get("panel") or {}),
        "gorunur": list(onceki.get("gorunur") or VARSAYILAN_GORUNUR),
        "genel": onceki.get("genel") or "",
    }

    def _arac_btn(metin, komut, parent=None):
        b = ttk.Button(parent or arac, text=metin, command=komut)
        b.pack(side="left", padx=2, pady=2)
        return b

    # Düğmeler _kurulum sonrası bağlanır; önce yer tut
    btn_detay = ttk.Button(arac, text="Detaylı Arama")
    btn_detay.pack(side="left", padx=2)
    ttk.Button(arac, text="Ekle", command=lambda: banka_islemleri_menusu_goster(app)).pack(
        side="left", padx=2
    )

    ozet_lbl = ttk.Label(app.icerik, text="Yükleniyor…", foreground="#344054", wraplength=1100)
    ozet_lbl.pack(anchor="w", pady=(2, 0))
    tarih_lbl = ttk.Label(app.icerik, text="Tarih kapsamı: tüm tarihler", foreground="#1e3a8a")
    tarih_lbl.pack(anchor="w")

    ara_satir = ttk.Frame(app.icerik)
    ara_satir.pack(fill="x", pady=2)
    ttk.Label(ara_satir, text="Genel arama:").pack(side="left")
    genel_var = tk.StringVar(value=durum["genel"])
    genel_giris = ttk.Entry(ara_satir, textvariable=genel_var, width=36)
    genel_giris.pack(side="left", padx=6)

    panel = ttk.LabelFrame(app.icerik, text="Detaylı arama")
    panel_acik = {"v": bool(onceki.get("panel_acik"))}

    p_grid = ttk.Frame(panel)
    p_grid.pack(fill="x", padx=6, pady=4)

    ttk.Label(p_grid, text="Başlangıç").grid(row=0, column=0, sticky="w")
    tarih_bas = ttk.Entry(p_grid, width=12)
    tarih_bas.grid(row=0, column=1, padx=4)
    if durum["panel"].get("tarih_bas"):
        tarih_bas.insert(0, durum["panel"]["tarih_bas"])
    ttk.Label(p_grid, text="Bitiş").grid(row=0, column=2, sticky="w")
    tarih_bit = ttk.Entry(p_grid, width=12)
    tarih_bit.grid(row=0, column=3, padx=4)
    if durum["panel"].get("tarih_bit"):
        tarih_bit.insert(0, durum["panel"]["tarih_bit"])
    ttk.Label(p_grid, text="Yön").grid(row=0, column=4, sticky="w")
    yon_cb = ttk.Combobox(p_grid, values=("Tümü", "Giriş", "Çıkış"), width=8, state="readonly")
    yon_cb.set(durum["panel"].get("yon") or "Tümü")
    yon_cb.grid(row=0, column=5, padx=4)
    ttk.Label(p_grid, text="PB").grid(row=0, column=6, sticky="w")
    pb_cb = ttk.Combobox(p_grid, values=("Tümü", "TRY", "USD", "EUR"), width=7, state="readonly")
    pb_cb.set(durum["panel"].get("pb") or "Tümü")
    pb_cb.grid(row=0, column=7, padx=4)
    ttk.Label(p_grid, text="Hesap").grid(row=1, column=0, sticky="w")
    hesap_durum = ttk.Combobox(
        p_grid, values=("Aktif", "Pasif", "Tümü"), width=8, state="readonly"
    )
    hesap_durum.set(durum["panel"].get("hesap_durum") or "Aktif")
    hesap_durum.grid(row=1, column=1, padx=4)
    plan_var = tk.BooleanVar(value=durum["panel"].get("plan", True))
    ttk.Checkbutton(p_grid, text="Plan ayrıntılarını göster (KK taksit)", variable=plan_var).grid(
        row=1, column=2, columnspan=3, sticky="w"
    )
    ttk.Label(p_grid, text="Tutar ≥").grid(row=1, column=5, sticky="e")
    tutar_min = ttk.Entry(p_grid, width=12)
    tutar_min.grid(row=1, column=6, padx=2)
    if durum["panel"].get("tutar_min"):
        tutar_min.insert(0, durum["panel"]["tutar_min"])
    ttk.Label(p_grid, text="Tutar ≤").grid(row=1, column=7, sticky="e")
    tutar_max = ttk.Entry(p_grid, width=12)
    tutar_max.grid(row=1, column=8, padx=2)
    if durum["panel"].get("tutar_max"):
        tutar_max.insert(0, durum["panel"]["tutar_max"])

    ttk.Label(p_grid, text="İşlem grubu").grid(row=2, column=0, sticky="nw", pady=4)
    grup_lb = tk.Listbox(p_grid, selectmode="extended", height=5, exportselection=False)
    grup_lb.grid(row=2, column=1, columnspan=2, sticky="ew", padx=4)
    ttk.Label(p_grid, text="Ayrıntılı tür").grid(row=2, column=3, sticky="nw")
    tur_lb = tk.Listbox(p_grid, selectmode="extended", height=5, exportselection=False)
    tur_lb.grid(row=2, column=4, columnspan=3, sticky="ew", padx=4)
    ttk.Label(p_grid, text="Banka").grid(row=2, column=7, sticky="nw")
    banka_lb = tk.Listbox(p_grid, selectmode="extended", height=5, exportselection=False)
    banka_lb.grid(row=2, column=8, sticky="ew", padx=4)
    ttk.Label(p_grid, text="Hesap").grid(row=3, column=0, sticky="nw", pady=4)
    hesap_lb = tk.Listbox(p_grid, selectmode="extended", height=4, exportselection=False)
    hesap_lb.grid(row=3, column=1, columnspan=3, sticky="ew", padx=4)
    ttk.Label(p_grid, text="Hesap türü").grid(row=3, column=4, sticky="nw")
    tur_hesap_lb = tk.Listbox(p_grid, selectmode="extended", height=4, exportselection=False)
    tur_hesap_lb.grid(row=3, column=5, columnspan=2, sticky="ew", padx=4)
    ttk.Label(p_grid, text="Tarih alanı").grid(row=4, column=0, sticky="w", pady=4)
    tarih_alan_cb = ttk.Combobox(
        p_grid,
        values=("İşlem tarihi", "Yansıma / valör", "Vade", "Ekstre kesimi", "Son ödeme"),
        width=16,
        state="readonly",
    )
    tarih_alan_cb.set(durum["panel"].get("tarih_alan") or "İşlem tarihi")
    tarih_alan_cb.grid(row=4, column=1, padx=4, sticky="w")
    ttk.Label(p_grid, text="Cari").grid(row=4, column=2, sticky="nw")
    cari_lb = tk.Listbox(p_grid, selectmode="extended", height=4, exportselection=False)
    cari_lb.grid(row=4, column=3, columnspan=2, sticky="ew", padx=4)
    ttk.Label(p_grid, text="Şirket / şahıs").grid(row=4, column=5, sticky="nw")
    sahiplik_lb = tk.Listbox(p_grid, selectmode="extended", height=3, exportselection=False)
    for et in ("Şirket", "Şahıs", "Belirtilmemiş"):
        sahiplik_lb.insert("end", et)
    sahiplik_lb.grid(row=4, column=6, sticky="ew", padx=4)
    ttk.Label(p_grid, text="Gelir/gider grubu").grid(row=4, column=7, sticky="nw")
    grup_gg_lb = tk.Listbox(p_grid, selectmode="extended", height=4, exportselection=False)
    grup_gg_lb.grid(row=4, column=8, sticky="ew", padx=4)
    grupsuz_var = tk.BooleanVar(value=durum["panel"].get("grupsuz", True))
    ttk.Checkbutton(p_grid, text="Grubu olmayanları dahil et", variable=grupsuz_var).grid(
        row=5, column=0, columnspan=3, sticky="w", pady=2
    )

    p_btn = ttk.Frame(panel)
    p_btn.pack(fill="x", padx=6, pady=(0, 6))

    cerceve = ttk.Frame(app.icerik)
    cerceve.pack(fill="both", expand=True, pady=4)
    cerceve.rowconfigure(1, weight=1)
    cerceve.columnconfigure(0, weight=1)

    tablo = ttk.Treeview(cerceve, columns=KOLONLAR, show=(), selectmode="extended")
    try:
        stil = ttk.Style(app)
        stil.configure("BankaHareket.Treeview", rowheight=22, font=("Segoe UI", 9))
        tablo.configure(style="BankaHareket.Treeview")
    except tk.TclError:
        pass
    for k in KOLONLAR:
        tablo.column(
            k, width=GENISLIK[k], minwidth=40,
            anchor="e" if k in SAG else "w", stretch=False,
        )
    tablo.tag_configure("secili", background="#c7d2fe")
    tablo.tag_configure("tek", background="#ffffff")
    tablo.tag_configure("cift", background="#f4f6f8")

    def _set_filtre(f):
        durum["sutun"] = dict(f or {})
        durum["sayfa"] = 0

    def _siralama_tik(kolon):
        if kolon == "sira":
            filtre_ui._siralama = durum.get("siralama")
            filtre_ui.basliklari_guncelle()
            return
        durum["siralama"] = getattr(filtre_ui, "_siralama", None) or (kolon, False)
        _ciz()

    filtre_ui = TreeviewSutunAltiFiltre(
        cerceve,
        tablo,
        KOLONLAR,
        kolon_tipleri={k: TIPLER.get(k, TIP_METIN) for k in KOLONLAR},
        basliklar=BASLIKLAR,
        get_filtre=lambda: durum["sutun"],
        set_filtre=_set_filtre,
        yenile_cb=lambda: _ciz(),
        siralama_cb=_siralama_tik,
        zaman_kolonlari=("tarih", "saat"),
        baslik_goster=True,
        secenekler={
            "yon": ["Giriş", "Çıkış", "Nötr"],
            "pb": ["TRY", "USD", "EUR"],
            "kaynak": ["CİN", "Evo", "Açılış/Devir"],
            "plan": ["Evet", "Hayır"],
            "hesap_turu": ["Mevduat/KMH", "POS", "Kredi Kartı", "Banka Kredisi", "Vadeli"],
        },
    )
    filtre_ui.grid(row=0, column=0, sticky="ew")
    y_kay = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
    x_kay = ttk.Scrollbar(cerceve, orient="horizontal")
    tablo.configure(yscrollcommand=y_kay.set)
    tablo.grid(row=1, column=0, sticky="nsew")
    y_kay.grid(row=1, column=1, sticky="ns")
    x_kay.grid(row=2, column=0, sticky="ew")
    filtre_ui.bagla_xscroll(x_kay)
    tabloya_izgara_bagla(app, tablo, bag_adi="banka_hareketleri")

    sayfa_bar = ttk.Frame(app.icerik)
    sayfa_bar.pack(fill="x")
    sayfa_lbl = ttk.Label(sayfa_bar, text="")
    sayfa_lbl.pack(side="left")

    def _displaycolumns():
        gor = [k for k in KOLONLAR if k in set(durum["gorunur"])]
        if "sira" not in gor:
            gor.insert(0, "sira")
        if "belge" not in gor:
            gor.append("belge")
        try:
            tablo["displaycolumns"] = gor
        except tk.TclError:
            pass

    _displaycolumns()

    def _satir_values(s: dict, sira: int) -> tuple:
        return (
            sira,
            s.get("islem_grubu") or "—",
            s.get("ayrintili_tur") or "—",
            _tarih_metin(s.get("tarih")),
            _saat_metin(s),
            s.get("banka_adi") or "—",
            s.get("hesap_adi") or "—",
            s.get("hesap_turu") or "—",
            s.get("yon") or "—",
            s.get("cari") or "—",
            (s.get("aciklama") or "—")[:80],
            s.get("belge_no") or "—",
            _para(s.get("giris")) if Decimal(str(s.get("giris") or 0)) else (
                "0,00" if Decimal(str(s.get("giris") or 0)) == 0 and s.get("yon_isaret", 0) > 0 else "—"
            ),
            _para(s.get("cikis")) if Decimal(str(s.get("cikis") or 0)) else (
                "0,00" if Decimal(str(s.get("cikis") or 0)) == 0 and s.get("yon_isaret", 0) < 0 else "—"
            ),
            s.get("para_birimi") or "TRY",
            s.get("kaynak_hareket_turu") or "—",
            s.get("hesap_kodu") or "—",
            s.get("iban") or "—",
            s.get("cari_kodu") or "—",
            s.get("karsi_taraf") or "—",
            _para(s.get("tl_karsiligi")) if s.get("tl_karsiligi") is not None else "—",
            _para(s.get("kur")) if s.get("kur") is not None else "—",
            _para(s.get("komisyon")) if Decimal(str(s.get("komisyon") or 0)) else "—",
            _para(s.get("masraf")) if Decimal(str(s.get("masraf") or 0)) else "—",
            s.get("kayit_kaynak") or "—",
            s.get("transfer_id") or "—",
            "Evet" if s.get("plan_ayrintisi") else "Hayır",
            _tarih_metin(s.get("yansima_tarihi")),
            _tarih_metin(s.get("vade_tarihi")),
            _tarih_metin(s.get("kesim_tarihi")),
            _tarih_metin(s.get("son_odeme_tarihi")),
            s.get("sahiplik") or "Belirtilmemiş",
            s.get("kart_adi") or "—",
            s.get("gelir_gider") or "—",
            s.get("gelir_grup") or "—",
            s.get("gelir_alt_grup") or "—",
        )

    def _tarih_oku(metin: str):
        from liste_filtre_ui import tarih_oku_tr

        t = (metin or "").strip()
        if not t:
            return None
        return tarih_oku_tr(t)

    def _tutar_oku(metin: str):
        from liste_filtre_ui import sayi_oku_tr

        t = (metin or "").strip()
        if not t:
            return None
        return sayi_oku_tr(t)

    def _lb_sec(lb: tk.Listbox) -> list[str]:
        return [lb.get(i) for i in lb.curselection()]

    def _panel_doldur():
        try:
            grup_lb.delete(0, "end")
            for g in S.islem_gruplari():
                grup_lb.insert("end", g)
            tur_lb.delete(0, "end")
            for t in S.ayristirilmis_turler():
                tur_lb.insert("end", t)
            banka_lb.delete(0, "end")
            for b in S.banka_secenekleri():
                banka_lb.insert("end", b)
            hesap_lb.delete(0, "end")
            turler = []
            for h in S.hesap_secenekleri(aktif_only=None):
                hesap_lb.insert("end", f"{h['hesap_id']}|{h['hesap_adi']}")
                if h.get("hesap_turu_etiket") and h["hesap_turu_etiket"] not in turler:
                    turler.append(h["hesap_turu_etiket"])
            tur_hesap_lb.delete(0, "end")
            for t in turler:
                tur_hesap_lb.insert("end", t)
            for i, g in enumerate(grup_lb.get(0, "end")):
                if g in (durum["panel"].get("gruplar") or []):
                    grup_lb.selection_set(i)
            for i, t in enumerate(tur_lb.get(0, "end")):
                if t in (durum["panel"].get("turler") or []):
                    tur_lb.selection_set(i)
            for i, b in enumerate(banka_lb.get(0, "end")):
                if b in (durum["panel"].get("bankalar") or []):
                    banka_lb.selection_set(i)
            for i, h in enumerate(hesap_lb.get(0, "end")):
                if h in (durum["panel"].get("hesaplar") or []):
                    hesap_lb.selection_set(i)
            for i, t in enumerate(tur_hesap_lb.get(0, "end")):
                if t in (durum["panel"].get("hesap_turleri") or []):
                    tur_hesap_lb.selection_set(i)
            cari_lb.delete(0, "end")
            grup_gg_lb.delete(0, "end")
            cariler = []
            gruplar_gg = []
            for s in durum.get("ham") or []:
                c = s.get("cari") or ""
                if c and c != "—" and c not in cariler:
                    cariler.append(c)
                g = s.get("gelir_grup") or ""
                if g and g not in gruplar_gg:
                    gruplar_gg.append(g)
            for c in sorted(cariler):
                cari_lb.insert("end", c)
            for g in sorted(gruplar_gg):
                grup_gg_lb.insert("end", g)
            for i, c in enumerate(cari_lb.get(0, "end")):
                if c in (durum["panel"].get("cariler") or []):
                    cari_lb.selection_set(i)
            for i, g in enumerate(grup_gg_lb.get(0, "end")):
                if g in (durum["panel"].get("gelir_gruplari") or []):
                    grup_gg_lb.selection_set(i)
            for i, s in enumerate(sahiplik_lb.get(0, "end")):
                if s in (durum["panel"].get("sahiplikler") or []):
                    sahiplik_lb.selection_set(i)
        except Exception as hata:
            ozet_lbl.configure(text=f"Seçenekler yüklenemedi: {hata}")

    def _kaydet_durum():
        app._bh_durum = {
            "sutun": durum["sutun"],
            "siralama": durum["siralama"],
            "panel": {
                "tarih_bas": tarih_bas.get().strip(),
                "tarih_bit": tarih_bit.get().strip(),
                "yon": yon_cb.get(),
                "pb": pb_cb.get(),
                "hesap_durum": hesap_durum.get(),
                "plan": bool(plan_var.get()),
                "tutar_min": tutar_min.get().strip(),
                "tutar_max": tutar_max.get().strip(),
                "gruplar": _lb_sec(grup_lb),
                "turler": _lb_sec(tur_lb),
                "bankalar": _lb_sec(banka_lb),
                "hesaplar": _lb_sec(hesap_lb),
                "hesap_turleri": _lb_sec(tur_hesap_lb),
                "tarih_alan": tarih_alan_cb.get(),
                "cariler": _lb_sec(cari_lb),
                "sahiplikler": _lb_sec(sahiplik_lb),
                "gelir_gruplari": _lb_sec(grup_gg_lb),
                "grupsuz": bool(grupsuz_var.get()),
            },
            "gorunur": list(durum["gorunur"]),
            "genel": genel_var.get(),
            "panel_acik": panel_acik["v"],
        }

    def _yukle():
        from ui_bg import arka_planda

        durum["token"] = int(durum["token"]) + 1
        tok = durum["token"]
        ozet_lbl.configure(text="Yükleniyor…")

        tb = _tarih_oku(tarih_bas.get())
        te = _tarih_oku(tarih_bit.get())
        if tarih_bas.get().strip() and tb is None:
            messagebox.showwarning("Tarih", "Başlangıç tarihi gg.aa.yyyy olmalı.", parent=app)
            return
        if tarih_bit.get().strip() and te is None:
            messagebox.showwarning("Tarih", "Bitiş tarihi gg.aa.yyyy olmalı.", parent=app)
            return
        if tb and te and tb > te:
            messagebox.showwarning(
                "Tarih",
                "Başlangıç tarihi bitişten sonra olamaz. Filtre değiştirilmedi.",
                parent=app,
            )
            return
        tmin = _tutar_oku(tutar_min.get())
        tmax = _tutar_oku(tutar_max.get())
        if tutar_min.get().strip() and tmin is None:
            messagebox.showwarning("Tutar", "Tutar alt sınırı okunamadı.", parent=app)
            return
        if tutar_max.get().strip() and tmax is None:
            messagebox.showwarning("Tutar", "Tutar üst sınırı okunamadı.", parent=app)
            return
        if tmin is not None and tmax is not None and tmin > tmax:
            messagebox.showwarning(
                "Tutar",
                "Alt sınır üst sınırdan büyük olamaz. Filtre değiştirilmedi.",
                parent=app,
            )
            return

        yon = {"Giriş": "GIRIS", "Çıkış": "CIKIS"}.get(yon_cb.get())
        pb = None if pb_cb.get() in ("", "Tümü") else pb_cb.get()
        hs = hesap_durum.get()
        aktif = True if hs == "Aktif" else False if hs == "Pasif" else None

        def is_fn():
            hesap_idler = []
            for metin in _lb_sec(hesap_lb):
                try:
                    hesap_idler.append(int(str(metin).split("|", 1)[0]))
                except ValueError:
                    continue
            etiket_alt = {
                "Mevduat/KMH": ["MEVDUAT_KMH", "MEVDUAT", "KMH", "KMH-MEVDUAT", "KMH/MEVDUAT", "KMH_MEVDUAT"],
                "POS": ["POS"],
                "Kredi Kartı": ["KREDI_KARTI"],
                "Banka Kredisi": ["KREDILER"],
                "Vadeli": ["VADELI"],
            }
            altlar = []
            for etiket in _lb_sec(tur_hesap_lb):
                altlar.extend(etiket_alt.get(etiket) or [etiket])
            alan = {
                "İşlem tarihi": "tarih",
                "Yansıma / valör": "yansima",
                "Vade": "vade",
                "Ekstre kesimi": "kesim",
                "Son ödeme": "son_odeme",
            }.get(tarih_alan_cb.get(), "tarih")
            return S.listele(
                tarih_bas=tb,
                tarih_bit=te,
                tarih_alani=alan,
                hesap_idler=hesap_idler or None,
                banka_adlari=_lb_sec(banka_lb) or None,
                alt_hesap_turleri=altlar or None,
                islem_gruplari=_lb_sec(grup_lb) or None,
                ayri_turler=_lb_sec(tur_lb) or None,
                cariler=_lb_sec(cari_lb) or None,
                sahiplikler=_lb_sec(sahiplik_lb) or None,
                gelir_gruplari=_lb_sec(grup_gg_lb) or None,
                grupsuz_dahil=bool(grupsuz_var.get()),
                yon=yon,
                para_birimi=pb,
                aktif_hesap=aktif,
                genel_arama=genel_var.get().strip() or None,
                tutar_min=tmin,
                tutar_max=tmax,
                plan_ayrintisi_dahil=bool(plan_var.get()),
                limit=None,
                offset=0,
            )

        def on_ok(sonuc):
            if tok != durum["token"]:
                return
            durum["ham"] = list(sonuc.get("satirlar") or [])
            durum["ozet_ham"] = sonuc.get("ozet") or {}
            if panel_acik["v"]:
                _panel_doldur()
            _ciz()

        def on_err(hata):
            if tok != durum["token"]:
                return
            ozet_lbl.configure(text=f"Yüklenemedi: {hata}")

        arka_planda(app.icerik, is_fn, on_ok, on_err)

    def _ciz():
        from database.banka_hareketleri_service import kolon_filtre_uygun, SIFIR, _d

        _kaydet_durum()
        satirlar = list(durum["ham"])
        f = durum.get("sutun") or {}
        # sira görünen sayaç; filtre kimlik değildir
        f_uygula = {k: v for k, v in f.items() if k != "sira"}
        if f_uygula:
            satirlar = [s for s in satirlar if kolon_filtre_uygun(s, f_uygula)]
        sk = durum.get("siralama")
        if sk and sk[0] != "sira":
            kolon, azalan = sk
            satirlar = sirala_satirlar(satirlar, kolon, azalan=bool(azalan))
        else:
            satirlar = sirala_satirlar(satirlar, "tarih", azalan=True)
        durum["filtreli"] = satirlar

        # Özet: tüm filtreli sonuç (yalnız sayfa değil)
        ozet = S._ozet_hesapla(satirlar)
        sec_ids = []
        for iid in tablo.selection():
            if str(iid).startswith("h") and str(iid)[1:].isdigit():
                sec_ids.append(int(str(iid)[1:]))
        sec_satir = [s for s in satirlar if int(s["id"]) in set(sec_ids)]
        sec_ozet = S._ozet_hesapla(sec_satir) if sec_satir else None

        pb_parca = []
        for pb in sorted(set(ozet.get("giris_pb", {})) | set(ozet.get("cikis_pb", {}))):
            pb_parca.append(
                f"{pb} giriş {_para(ozet['giris_pb'].get(pb, '0'))} "
                f"çıkış {_para(ozet['cikis_pb'].get(pb, '0'))} "
                f"net {_para(ozet['net_pb'].get(pb, '0'))}"
            )
        ekonom = []
        for pb, n in (ozet.get("ekonomik_net_pb") or {}).items():
            ekonom.append(f"{pb} {_para(n)}")
        metin = (
            f"Filtreli {ozet.get('adet', 0)} hareket"
            + ((" · " + " · ".join(pb_parca)) if pb_parca else " · sonuç yok")
            + " · çoklu hesap neti bakiye değildir"
            + ((" · virman nötr ekonomik net: " + ", ".join(ekonom)) if ekonom else "")
        )
        if sec_ozet:
            metin += f" · seçili {sec_ozet.get('adet', 0)} satır"
        if ozet.get("plan_adet"):
            metin += f" · plan ayrıntısı {ozet['plan_adet']} (mali toplama katılmaz)"
        hesaplar = {int(s["hesap_id"]) for s in satirlar if s.get("hesap_id")}
        if len(hesaplar) == 1:
            try:
                bitis = _tarih_oku(tarih_bit.get()) or date.today()
                bak = S.hesap_yuruyen_bakiye(next(iter(hesaplar)), bitis=bitis)
                filtre_net = SIFIR
                pb = bak["para_birimi"]
                for s in satirlar:
                    if (s.get("para_birimi") or "TRY") == pb and not s.get("plan_ayrintisi"):
                        filtre_net += _d(s.get("giris")) - _d(s.get("cikis"))
                metin += (
                    f" · hesap bakiyesi {_para(bak['kapanis'])} {pb}"
                    f" · filtreli net {_para(filtre_net)} (bakiye değildir)"
                )
            except Exception as hata:
                metin += f" · hesap bakiyesi okunamadı: {hata}"
        if not satirlar:
            metin = "Bu filtrede kayıt yok. Tüm tarihler ve Tüm Filtreleri Temizle kullanılabilir."
        ozet_lbl.configure(text=metin)

        tb = tarih_bas.get().strip() or "—"
        te = tarih_bit.get().strip() or "—"
        alan_yazi = tarih_alan_cb.get() or "İşlem tarihi"
        if not tarih_bas.get().strip() and not tarih_bit.get().strip():
            tarih_lbl.configure(text=f"Tarih kapsamı: tüm tarihler ({alan_yazi})")
        else:
            tarih_lbl.configure(text=f"Etkin {alan_yazi.lower()}: {tb} – {te} (sınırlar dahil)")

        toplam = len(satirlar)
        sayfa = int(durum.get("sayfa") or 0)
        max_sayfa = max(0, (toplam - 1) // SAYFA_BOYUT) if toplam else 0
        if sayfa > max_sayfa:
            sayfa = max_sayfa
            durum["sayfa"] = sayfa
        dilim = satirlar[sayfa * SAYFA_BOYUT : (sayfa + 1) * SAYFA_BOYUT]
        sayfa_lbl.configure(
            text=f"Sayfa {sayfa + 1}/{max_sayfa + 1} · bu sayfa {len(dilim)} · toplam {toplam}"
        )

        onceki_sec = set(tablo.selection())
        kaydir = tablo.yview()[0]
        for item in tablo.get_children():
            tablo.delete(item)
        bas_sira = sayfa * SAYFA_BOYUT
        for i, s in enumerate(dilim):
            iid = f"h{int(s['id'])}"
            tags = ("cift" if i % 2 else "tek",)
            tablo.insert("", "end", iid=iid, values=_satir_values(s, bas_sira + i + 1), tags=tags)
        for iid in onceki_sec:
            if iid in tablo.get_children():
                tablo.selection_add(iid)
        tablo.yview_moveto(kaydir)
        try:
            filtre_ui._siralama = tuple(durum["siralama"]) if durum.get("siralama") else None
            filtre_ui.basliklari_guncelle()
            filtre_ui.genislikleri_senkronla()
        except Exception:
            pass

    def _onceki_sayfa():
        durum["sayfa"] = max(0, int(durum.get("sayfa") or 0) - 1)
        _ciz()
        tablo.yview_moveto(0)

    def _sonraki_sayfa():
        durum["sayfa"] = int(durum.get("sayfa") or 0) + 1
        _ciz()
        tablo.yview_moveto(0)

    ttk.Button(sayfa_bar, text="‹ Önceki", command=_onceki_sayfa).pack(side="right", padx=4)
    ttk.Button(sayfa_bar, text="Sonraki ›", command=_sonraki_sayfa).pack(side="right")

    def _panel_ac_kapa():
        if panel_acik["v"]:
            panel.pack_forget()
            panel_acik["v"] = False
            btn_detay.configure(text="Detaylı Arama")
        else:
            panel.pack(fill="x", pady=4, after=ara_satir)
            panel_acik["v"] = True
            btn_detay.configure(text="Paneli Kapat")
            _panel_doldur()

    btn_detay.configure(command=_panel_ac_kapa)

    def _uygula():
        durum["sayfa"] = 0
        _yukle()

    def _temizle_panel():
        tarih_bas.delete(0, "end")
        tarih_bit.delete(0, "end")
        yon_cb.set("Tümü")
        pb_cb.set("Tümü")
        hesap_durum.set("Aktif")
        plan_var.set(True)
        tutar_min.delete(0, "end")
        tutar_max.delete(0, "end")
        grup_lb.selection_clear(0, "end")
        tur_lb.selection_clear(0, "end")
        banka_lb.selection_clear(0, "end")
        hesap_lb.selection_clear(0, "end")
        tur_hesap_lb.selection_clear(0, "end")
        tarih_alan_cb.set("İşlem tarihi")
        cari_lb.selection_clear(0, "end")
        sahiplik_lb.selection_clear(0, "end")
        grup_gg_lb.selection_clear(0, "end")
        grupsuz_var.set(True)

    def _tum_tarih():
        tarih_bas.delete(0, "end")
        tarih_bit.delete(0, "end")
        _uygula()

    def _tum_filtre():
        genel_var.set("")
        _temizle_panel()
        try:
            filtre_ui.temizle_hepsi()
        except Exception:
            durum["sutun"] = {}
        durum["siralama"] = None
        _uygula()

    ttk.Button(p_btn, text="Ara / Uygula", command=_uygula).pack(side="left", padx=2)
    ttk.Button(p_btn, text="Temizle", command=_temizle_panel).pack(side="left", padx=2)
    ttk.Button(p_btn, text="Tüm Tarihler", command=_tum_tarih).pack(side="left", padx=2)
    ttk.Button(p_btn, text="Paneli Kapat", command=_panel_ac_kapa).pack(side="left", padx=2)
    ttk.Button(p_btn, text="Aramayı Kaydet", command=lambda: _gorunum_kaydet()).pack(
        side="left", padx=2
    )

    def _gorunum_kaydet():
        _kaydet_durum()
        yol = _gorunum_yolu()
        yol.write_text(json.dumps(app._bh_durum, ensure_ascii=False, indent=2), encoding="utf-8")
        messagebox.showinfo("Görünüm", f"Kaydedildi:\n{yol}", parent=app)

    def _gorunum_yukle_dosya():
        yol = _gorunum_yolu()
        if not yol.exists():
            return
        try:
            data = json.loads(yol.read_text(encoding="utf-8"))
        except Exception:
            return
        app._bh_durum = data
        durum["panel"] = dict(data.get("panel") or {})
        durum["gorunur"] = list(data.get("gorunur") or VARSAYILAN_GORUNUR)
        durum["sutun"] = dict(data.get("sutun") or {})
        durum["siralama"] = data.get("siralama")
        genel_var.set(data.get("genel") or "")

    def _evrak_ac():
        _hareket_listesi_belge_ac(app, tablo, yenile=_yukle, belge_alan="belge", tur_alan="kaynak_tur")

    def _sil():
        from database.banka_hareketleri_service import tamamen_sil_yolu

        sec = tablo.selection()
        if not sec:
            messagebox.showinfo("Tamamen Sil", "Silinecek satırı seçin.", parent=app)
            return
        if len(sec) > 1:
            messagebox.showinfo(
                "Tamamen Sil",
                "Toplu sessiz silme yok. Tek satır seçin; etki özeti onaydan sonra uygulanır.",
                parent=app,
            )
            return
        iid = sec[0]
        degerler = tablo.item(iid, "values") or ()
        kolonlar = list(tablo["columns"])
        veri = {k: (degerler[i] if i < len(degerler) else "") for i, k in enumerate(kolonlar)}
        belge = str(veri.get("belge") or "").strip()
        yol = tamamen_sil_yolu(belge)
        if yol in ("evb", "glf", "gdf"):
            _hareket_listesi_evrak_sil(app, tablo, yenile=_yukle, belge_alan="belge", tur_alan="kaynak_tur")
            return
        if yol == "yok" or belge in ("", "—"):
            messagebox.showinfo(
                "Tamamen Sil",
                "Bu satırın kaynağı tek banka hareketi olarak silinmez. "
                "Evrakı açın; silme o belgenin kendi işlemiyle yapılır. "
                "Yalnız görünümü gizlemek silme sayılmaz.",
                parent=app,
            )
            return
        from belge_onizleme_ui import _kalici_sil_uyari_penceresi

        hareket_adet = 0
        try:
            from database.database import get_session
            from database.models.finans import FinansHareketi
            from sqlalchemy import func, select

            with get_session() as s:
                hareket_adet = int(
                    s.scalar(
                        select(func.count()).select_from(FinansHareketi).where(
                            FinansHareketi.belge_no == belge
                        )
                    )
                    or 0
                )
        except Exception:
            hareket_adet = 0
        neden = _kalici_sil_uyari_penceresi(
            app,
            baslik="Tamamen Sil",
            metin=(
                f"Belge: {belge}\n"
                f"Kaynak yol: {yol}\n"
                f"Aynı belge numaralı hesap hareketi: {hareket_adet}\n\n"
                "İptal değildir. Kaynak belge ve ona ait türetilmiş hareketler birlikte kalkar.\n"
                "Bağlı fatura veya cari kart silinmez."
            ),
            onay_etiket="Kalıcı Sil",
        )
        if not neden:
            return
        try:
            if yol == "banka_fis":
                from database.finans_service import FinansService

                FinansService.banka_islem_fis_sil(belge)
            elif yol == "kke":
                from database.kredi_karti_ekstre_service import KrediKartiEkstreService

                KrediKartiEkstreService.odeme_kalici_sil(belge, neden)
            elif yol == "kko":
                from database.finans_service import FinansService
                from database import gider_kart_odeme_service as gk

                kok = FinansService.kk_odeme_belge_coz(belge)
                gk.kk_odeme_kalici_sil(kk_odeme_belge_no=kok, neden=neden)
            elif yol == "pos":
                from database.database import get_session
                from database.finans_service import FinansService
                from database.models.finans import PosValorKaydi
                from sqlalchemy import select

                with get_session() as s:
                    pv = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == belge))
                    pv_id = int(pv.id) if pv is not None else None
                if pv_id is None:
                    raise ValueError("POS valör kaydı bulunamadı; satır tek başına silinmedi.")
                FinansService.pos_tamamen_sil(pv_id, neden=neden)
            elif yol == "cari_virman":
                from database.cari_service import CariService

                CariService.virman_getir(belge)
                CariService.virman_kalici_sil(belge, neden=neden)
            else:
                raise ValueError("Bu belge için kalıcı silme yolu yok.")
        except Exception as hata:
            messagebox.showerror("Silinemedi", str(hata), parent=app)
            return
        messagebox.showinfo("Silindi", f"Belge silindi: {belge}", parent=app)
        _yukle()

    def _iptal_bilgi():
        messagebox.showinfo(
            "İptal / Geri Al",
            "İptal, Tamamen Sil’den farklıdır. Kaynak evrak açılacak; iptal o belgenin kendi işlemiyle yapılır.\n"
            "Liste satırı işaretlenerek mali durum değiştirilmez.",
            parent=app,
        )
        _evrak_ac()

    def _yenile():
        _yukle()

    def _excel(*, yalniz_secili=False):
        from banka_hareket_araclar_ui import excel_e_gonder
        from database.session_manager import oturum

        kaynak = durum["filtreli"]
        if yalniz_secili:
            ids = {
                int(str(i)[1:])
                for i in tablo.selection()
                if str(i).startswith("h") and str(i)[1:].isdigit()
            }
            kaynak = [s for s in kaynak if int(s["id"]) in ids]
        alan = {
            "grup": "islem_grubu", "ayri": "ayrintili_tur", "tarih": "tarih", "saat": "islem_saati",
            "banka": "banka_adi", "hesap": "hesap_adi", "hesap_turu": "hesap_turu", "yon": "yon",
            "cari": "cari", "aciklama": "aciklama", "belge": "belge_no", "giris": "giris",
            "cikis": "cikis", "pb": "para_birimi", "kaynak_tur": "kaynak_hareket_turu",
            "hesap_kodu": "hesap_kodu", "iban": "iban", "cari_kodu": "cari_kodu", "karsi": "karsi_taraf",
            "tl": "tl_karsiligi", "kur": "kur", "komisyon": "komisyon", "masraf": "masraf",
            "kaynak": "kayit_kaynak", "transfer": "transfer_id", "plan": "plan_ayrintisi",
            "yansima": "yansima_tarihi", "vade": "vade_tarihi", "kesim": "kesim_tarihi",
            "son_odeme": "son_odeme_tarihi", "sahiplik": "sahiplik", "kart": "kart_adi",
            "gg": "gelir_gider", "gelir_grup": "gelir_grup", "gelir_alt": "gelir_alt_grup",
        }
        sutunlar = [(BASLIKLAR[k], TIPLER.get(k, TIP_METIN)) for k in KOLONLAR if k != "sira"]
        satirlar = []
        for s in kaynak:
            satir = []
            for k in KOLONLAR:
                if k == "sira":
                    continue
                deger = s.get(alan[k])
                if k == "plan":
                    deger = "Evet" if deger else "Hayır"
                elif k == "saat":
                    deger = _saat_metin(s)
                satir.append(deger)
            satirlar.append(satir)
        ozet = S._ozet_hesapla(kaynak)
        meta = [
            ("Firma", getattr(oturum, "firma_kodu", None) or "—"),
            ("Oluşturma", datetime.now().strftime("%d.%m.%Y %H:%M")),
            ("Tarih alanı", tarih_alan_cb.get() or "İşlem tarihi"),
            ("Tarih kapsamı", f"{tarih_bas.get() or 'tümü'} – {tarih_bit.get() or 'tümü'}"),
            ("Filtre", filtre_ozet_aciklama(durum.get("sutun") or {}, BASLIKLAR) or "yok"),
            ("Kayıt", ozet.get("adet")),
        ]
        excel_e_gonder(app, "Banka Hareketleri", meta, sutunlar, satirlar)

    def _pdf():
        """Liste PDF — mevcut evrak şablonlarına dokunmaz."""
        try:
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            from reportlab.pdfgen import canvas as pdf_canvas
        except Exception as hata:
            messagebox.showerror("PDF", f"PDF kütüphanesi yok: {hata}", parent=app)
            return
        yol = filedialog.asksaveasfilename(
            parent=app, title="PDF Kaydet", defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")],
            initialfile=f"banka_hareketleri_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf",
        )
        if not yol:
            return
        try:
            pdfmetrics.registerFont(TTFont("ArialTR", "C:/Windows/Fonts/arial.ttf"))
            font = "ArialTR"
        except Exception:
            font = "Helvetica"
        c = pdf_canvas.Canvas(yol, pagesize=landscape(A4))
        w, h = landscape(A4)
        y = h - 36
        c.setFont(font, 12)
        c.drawString(28, y, "Banka Hareketleri")
        y -= 16
        c.setFont(font, 8)
        ozet = S._ozet_hesapla(durum["filtreli"])
        c.drawString(28, y, f"Kayıt: {ozet.get('adet')}  Tarih alanı: {tarih_alan_cb.get() or 'İşlem tarihi'}")
        y -= 12
        for pb, net in (ozet.get("net_pb") or {}).items():
            c.drawString(
                28, y,
                f"{pb} giriş {_para(ozet.get('giris_pb', {}).get(pb, '0'))}  "
                f"çıkış {_para(ozet.get('cikis_pb', {}).get(pb, '0'))}  "
                f"net {_para(net)}  "
                f"komisyon {_para((ozet.get('komisyon_pb') or {}).get(pb, '0'))}",
            )
            y -= 12
        goster = [k for k in ("tarih", "saat", "ayri", "banka", "hesap", "belge", "giris", "cikis", "pb", "cari")]
        xs = [28, 82, 140, 230, 340, 470, 555, 620, 685, 730]
        c.setFont(font, 8)
        for x, k in zip(xs, goster):
            c.drawString(x, y, BASLIKLAR[k])
        y -= 12
        for i, s in enumerate(durum["filtreli"], start=1):
            vals = dict(zip(KOLONLAR, _satir_values(s, i)))
            if y < 36:
                c.showPage()
                y = h - 36
                c.setFont(font, 8)
            for x, k in zip(xs, goster):
                c.drawString(x, y, str(vals.get(k) or "")[:28])
            y -= 11
        c.save()
        messagebox.showinfo("PDF", f"Kaydedildi:\n{yol}", parent=app)

    def _kopyala():
        satirlar = []
        for iid in tablo.selection():
            vals = tablo.item(iid, "values")
            satirlar.append("\t".join(str(v) for v in vals))
        if not satirlar:
            messagebox.showinfo("Kopyala", "Seçili satır yok.", parent=app)
            return
        app.clipboard_clear()
        app.clipboard_append("\n".join(satirlar))

    def _sutunlar():
        dlg = tk.Toplevel(app)
        dlg.title("Sütunlar")
        dlg.transient(app)
        vars_ = {}
        for k in KOLONLAR:
            v = tk.BooleanVar(value=k in durum["gorunur"] or k in ("sira", "belge"))
            vars_[k] = v
            ttk.Checkbutton(dlg, text=BASLIKLAR[k], variable=v).pack(anchor="w", padx=10)

        def uygula():
            durum["gorunur"] = [k for k in KOLONLAR if vars_[k].get()]
            _displaycolumns()
            dlg.destroy()

        ttk.Button(dlg, text="Uygula", command=uygula).pack(pady=8)

    def _tur_ozet():
        from database.banka_hareketleri_service import BankaHareketleriService as Svc

        win = tk.Toplevel(app)
        win.title("İşlem Türüne Göre Özet")
        win.geometry("720x420")
        ttk.Label(
            win,
            text="Esas tarih: işlem tarihi. Özet satırına çift tıklayınca filtreli hareketler.",
        ).pack(anchor="w", padx=8, pady=4)
        cols = ("tur", "adet", "giris", "cikis", "komisyon")
        tv = ttk.Treeview(win, columns=cols, show="headings")
        for k, b, w_ in (
            ("tur", "Ayrıntılı tür", 260),
            ("adet", "Adet", 70),
            ("giris", "Giriş", 110),
            ("cikis", "Çıkış", 110),
            ("komisyon", "Komisyon", 110),
        ):
            tv.heading(k, text=b)
            tv.column(k, width=w_, anchor="e" if k != "tur" else "w")
        tv.pack(fill="both", expand=True, padx=8, pady=4)
        ozetler = Svc._tur_ozet(durum["filtreli"])
        for o in ozetler:
            tv.insert(
                "", "end",
                iid=o["ayrintili_tur"],
                values=(
                    f"{o['islem_grubu']} · {o['ayrintili_tur']}",
                    o["adet"],
                    _para(o["giris"]),
                    _para(o["cikis"]),
                    _para(o["komisyon"]),
                ),
            )

        def cift(_e=None):
            sec = tv.selection()
            if not sec:
                return
            tur = sec[0]
            durum["sutun"]["ayri"] = {"op": "esit", "deger": tur, "deger2": "", "tip": TIP_METIN}
            try:
                filtre_ui._yaz_filtre(durum["sutun"])
            except Exception:
                pass
            _ciz()

        tv.bind("<Double-1>", cift)

    def _ay_ozet():
        from database.banka_hareketleri_service import BankaHareketleriService as Svc

        win = tk.Toplevel(app)
        win.title("Ay bazında özet")
        ust_ay = ttk.Frame(win)
        ust_ay.pack(fill="x", padx=8, pady=4)
        ttk.Label(ust_ay, text="Esas tarih:").pack(side="left")
        alan_cb = ttk.Combobox(
            ust_ay,
            values=("İşlem tarihi", "Yansıma / valör", "Vade"),
            width=18,
            state="readonly",
        )
        alan_cb.set("İşlem tarihi")
        alan_cb.pack(side="left", padx=6)
        baslik_ay = ttk.Label(win, text="Ay özeti işlem tarihine göredir.")
        baslik_ay.pack(anchor="w", padx=8)
        tv = ttk.Treeview(win, columns=("ay", "adet", "giris", "cikis", "net"), show="headings")
        for k, b in (("ay", "Ay"), ("adet", "Adet"), ("giris", "Giriş"), ("cikis", "Çıkış"), ("net", "Net")):
            tv.heading(k, text=b)
            tv.column(k, width=100, anchor="e" if k != "ay" else "w")
        tv.pack(fill="both", expand=True, padx=8, pady=8)

        def doldur(_e=None):
            alan = {"İşlem tarihi": "tarih", "Yansıma / valör": "yansima_tarihi", "Vade": "vade_tarihi"}[alan_cb.get()]
            baslik_ay.configure(text=f"Ay özeti {alan_cb.get().lower()} alanına göredir. Harcama ayı ile vade ayı ayrıdır.")
            for item in tv.get_children():
                tv.delete(item)
            mali = [s for s in durum["filtreli"] if not s.get("plan_ayrintisi")]
            for o in Svc.ay_ozet(mali, alan):
                tv.insert("", "end", values=(o["ay"], o["adet"], _para(o["giris"]), _para(o["cikis"]), _para(o["net"])))

        alan_cb.bind("<<ComboboxSelected>>", doldur)
        doldur()

    def _grup_ozet(alan, baslik):
        win = tk.Toplevel(app)
        win.title(baslik)
        ttk.Label(win, text="Özet, ekrandaki tüm filtreli sonuçlardan üretilir.").pack(anchor="w", padx=8, pady=4)
        tv = ttk.Treeview(win, columns=("ad", "adet", "giris", "cikis", "net"), show="headings")
        for k, b in (("ad", baslik), ("adet", "Adet"), ("giris", "Giriş"), ("cikis", "Çıkış"), ("net", "Net")):
            tv.heading(k, text=b)
            tv.column(k, width=140 if k == "ad" else 90, anchor="e" if k != "ad" else "w")
        tv.pack(fill="both", expand=True, padx=8, pady=8)
        mali = [s for s in durum["filtreli"] if not s.get("plan_ayrintisi")]
        for o in S.grup_ozet(mali, alan):
            tv.insert("", "end", values=(o["anahtar"], o["adet"], _para(o["giris"]), _para(o["cikis"]), _para(o["net"])))

    # Kalan araçlar
    ttk.Button(arac, text="Evrak Aç", command=_evrak_ac).pack(side="left", padx=2)
    ttk.Button(arac, text="Düzelt / Güncelle", command=_evrak_ac).pack(side="left", padx=2)
    ttk.Button(arac, text="Yenile", command=_yenile).pack(side="left", padx=2)
    islem_mb = ttk.Menubutton(arac2, text="İşlemler")
    islem_m = tk.Menu(islem_mb, tearoff=0)
    islem_m.add_command(label="İşlem türüne göre özet", command=_tur_ozet)
    islem_m.add_command(label="Ay bazında özet", command=_ay_ozet)
    islem_m.add_command(label="Banka özeti", command=lambda: _grup_ozet("banka_adi", "Banka"))
    islem_m.add_command(label="Hesap özeti", command=lambda: _grup_ozet("hesap_adi", "Hesap"))
    islem_m.add_command(label="Cari özeti", command=lambda: _grup_ozet("cari", "Cari"))
    islem_m.add_command(label="Gelir/gider grubu özeti", command=lambda: _grup_ozet("gelir_grup", "Gelir/gider grubu"))
    islem_m.add_command(label="Seçili satırları kopyala", command=_kopyala)
    islem_m.add_command(label="Seçili satırları Excel", command=lambda: _excel(yalniz_secili=True))
    islem_mb.configure(menu=islem_m)
    islem_mb.pack(side="left", padx=2)
    ttk.Button(arac2, text="İptal / Geri Al", command=_iptal_bilgi).pack(side="left", padx=2)
    ttk.Button(arac2, text="Tamamen Sil", command=_sil).pack(side="left", padx=2)
    ttk.Button(arac2, text="Excel", command=lambda: _excel(yalniz_secili=False)).pack(side="left", padx=2)
    ttk.Button(arac2, text="PDF / Yazdır", command=_pdf).pack(side="left", padx=2)
    ttk.Button(arac2, text="Sütunlar", command=_sutunlar).pack(side="left", padx=2)
    ttk.Button(arac2, text="Filtreleri Temizle", command=_tum_filtre).pack(side="left", padx=2)
    ttk.Button(ara_satir, text="Bul", command=_uygula).pack(side="left")
    genel_giris.bind("<Return>", lambda _e: _uygula())

    _hareket_listesi_belge_bagla(
        tablo, app, yenile=_yukle, belge_alan="belge", tur_alan="kaynak_tur"
    )
    tablo.bind("<<TreeviewSelect>>", lambda _e: _ciz_ozet_secim())

    def _ciz_ozet_secim():
        # seçim değişince yalnız etiket; liste yeniden çizilmez
        try:
            n = len(tablo.selection())
            if n:
                mevcut = ozet_lbl.cget("text")
                if " · seçili " in mevcut:
                    mevcut = mevcut.split(" · seçili ")[0]
                ozet_lbl.configure(text=f"{mevcut} · seçili {n} satır")
        except tk.TclError:
            pass

    if onceki.get("sutun"):
        try:
            filtre_ui._yaz_filtre(onceki["sutun"])
        except Exception:
            pass
    _gorunum_yukle_dosya()
    if panel_acik["v"]:
        panel.pack(fill="x", pady=4, after=ara_satir)
        btn_detay.configure(text="Paneli Kapat")
    _panel_doldur()
    _yukle()
