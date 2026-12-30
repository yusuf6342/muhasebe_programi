"""POS İşlemleri — müşteri POS tahsilatları listesi, filtre, bankaya aktarım, fiş.

Mevcut PosValorKaydi / FinansService.pos_* altyapısını kullanır; ikinci tahsilat sistemi yok.
"""

from __future__ import annotations

import json
import logging
import os
import tkinter as tk
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from database.finans_service import FinansService
from database.session_manager import oturum
from pos_renk_prefs import legend_satirlari, pos_rengi
from ui_takvim import takvim_butonu

_log = logging.getLogger(__name__)


def _ipucu_bagla(widget, metin):
    """Kısa işaretin üzerine gelince tam metni gösterir. metin sabit ya da çağrılabilir olabilir."""
    tip = {"win": None}

    def _metin():
        return metin() if callable(metin) else metin

    def _goster(_e=None):
        yazi = (_metin() or "").strip()
        if not yazi or tip["win"] is not None:
            return
        try:
            x = widget.winfo_rootx() + 8
            y = widget.winfo_rooty() + widget.winfo_height() + 4
        except tk.TclError:
            return
        win = tk.Toplevel(widget)
        win.wm_overrideredirect(True)
        win.wm_geometry(f"+{x}+{y}")
        tk.Label(
            win, text=yazi, bg="#fff8dc", fg="#1a1a1a", relief="solid", bd=1,
            padx=6, pady=3, font=("Segoe UI", 9),
        ).pack()
        tip["win"] = win

    def _gizle(_e=None):
        win = tip["win"]
        tip["win"] = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    widget.bind("<Enter>", _goster, add="+")
    widget.bind("<Leave>", _gizle, add="+")


def _yatay_teker_bagla(canvas, kok):
    def _kaydir(e):
        canvas.xview_scroll(int(-e.delta / 120), "units")
        return "break"

    def _bagla(w):
        w.bind("<MouseWheel>", _kaydir, add="+")
        for cocuk in w.winfo_children():
            _bagla(cocuk)

    _bagla(kok)

D = Decimal
YAZI_FONT = ("Segoe UI Semibold", 12)
YAZI_FONT_K = ("Segoe UI Semibold", 11)
FG_KOYU = "#111827"
SATIR_H = 30

KOLONLAR = (
    ("tarih", "İşlem Tarihi", 95, True),
    ("islem_saati", "İşlem Saati", 88, True),
    ("belge", "Fiş No", 110, True),
    ("fatura", "Fatura", 100, True),
    ("cari_kod", "Müşteri Kod", 90, True),
    ("cari", "Müşteri", 160, True),
    ("pos", "POS Hesabı", 120, True),
    ("banka", "Banka", 110, True),
    ("hedef", "Hedef Hesap", 120, True),
    ("brut", "Brüt", 95, True),
    ("oran", "Kom. %", 70, True),
    ("komisyon", "Komisyon", 90, True),
    ("kesinti", "Kesinti", 80, False),
    ("net", "Beklenen Net", 100, True),
    ("valor_gun", "Valör Günü", 70, False),
    ("valor", "Beklenen Geçiş", 100, True),
    ("yatis", "Gerçek Geçiş", 100, True),
    ("aktarilan", "Aktarılan Net", 100, True),
    ("kalan", "Kalan Net", 95, True),
    ("durum", "Durum", 130, True),
    ("aktarim", "Banka Fişi", 100, False),
    ("yontem", "Aktarım Yöntemi", 100, False),
    ("teyit", "Banka Teyidi", 100, False),
    ("cekim", "Taksit", 80, False),
    ("aciklama", "Açıklama", 140, False),
)


def _para(deger) -> str:
    try:
        d = D(str(deger or 0))
    except Exception:
        return ""
    return f"{d:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _saat_goster(deger) -> str:
    from database.islem_saati import saat_goster

    return saat_goster(deger)


def _tarih(deger) -> str:
    if not deger:
        return ""
    try:
        return deger.strftime("%d.%m.%Y")
    except Exception:
        return str(deger)


def _ayar_dosya() -> Path:
    firma = (getattr(oturum, "firma_kodu", None) or "varsayilan").strip() or "varsayilan"
    kul = (getattr(oturum, "kullanici_adi", None) or "ortak").strip() or "ortak"
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MuhasebeProgrami" / "ayarlar"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"pos_liste_kolon_{firma}_{kul}.json"


def _kolon_ayarlari_yukle() -> dict:
    varsayilan = {
        "sira": [k for k, *_ in KOLONLAR],
        "kolonlar": {
            k: {"baslik": b, "genislik": w, "gorunur": g} for k, b, w, g in KOLONLAR
        },
    }
    p = _ayar_dosya()
    if not p.exists():
        return varsayilan
    try:
        kayit = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return varsayilan
    bilinen = {k for k, *_ in KOLONLAR}
    sira = [k for k in (kayit.get("sira") or []) if k in bilinen]
    if "islem_saati" not in (kayit.get("sira") or []) and "tarih" in sira:
        sira.insert(sira.index("tarih") + 1, "islem_saati")
    for k, *_ in KOLONLAR:
        if k not in sira:
            sira.append(k)
    kolonlar = {}
    gelen = kayit.get("kolonlar") or {}
    for k, b, w, g in KOLONLAR:
        cfg = gelen.get(k) or {}
        try:
            gen = int(cfg.get("genislik", w))
        except (TypeError, ValueError):
            gen = w
        kolonlar[k] = {
            "baslik": b,
            "genislik": max(40, min(gen, 600)),
            "gorunur": bool(cfg.get("gorunur", g)),
        }
    return {"sira": sira, "kolonlar": kolonlar}


def _kolon_ayarlari_kaydet(ayarlar: dict) -> None:
    _ayar_dosya().write_text(json.dumps(ayarlar, ensure_ascii=False, indent=2), encoding="utf-8")


def pos_islemleri_sayfasi_goster(app, *, geri_fn=None):
    """Ana Finans menüsü / Banka İşlemleri ortak giriş."""
    from finans_ui import _finans_menu_isaretle, banka_islemleri_menusu_goster, finans_menusu_goster

    app._icerigi_temizle()
    _finans_menu_isaretle(app)

    ayar = _kolon_ayarlari_yukle()
    dun = date.today() - timedelta(days=1)
    state: dict = {
        "satirlar": {},
        "filtre": {},
        "isaretler": set(),
        # hizli | aralik — son kullanılan işlem tarihi filtresi
        "islem_tarih_modu": "hizli",
        "pos_hesap_id": None,
        "legend_etiketler": {},
    }

    def _geri():
        if geri_fn:
            geri_fn()
        else:
            finans_menusu_goster(app)

    app._ust_geri = ("← Geri — Önceki menüye dön", _geri)
    yon = getattr(app, "_ekran_yoneticisi", None)
    if yon is not None:
        yon.serit_guncelle()
    if hasattr(app, "geri_cubugu_guncelle"):
        app.geri_cubugu_guncelle()

    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x", pady=(0, 2))
    ttk.Label(ust, text="POS İŞLEMLERİ", style="Baslik.TLabel").pack(side="left")
    ttk.Label(
        ust,
        text="Müşterilerden POS ile alınan tahsilatlar · komisyon ve valör karttan izlenir.",
        foreground="#4B5563",
    ).pack(side="left", padx=(8, 0))

    legend = tk.Frame(app.icerik, bg="#F9FAFB", height=36)
    legend.pack(fill="x", pady=(0, 2))
    legend.pack_propagate(False)
    legend_canvas = tk.Canvas(legend, bg="#F9FAFB", height=36, highlightthickness=0)
    legend_canvas.pack(side="left", fill="both", expand=True)
    legend_ic = tk.Frame(legend_canvas, bg="#F9FAFB")
    legend_pencere = legend_canvas.create_window((0, 0), window=legend_ic, anchor="nw")

    def _legend_kaydir(_e=None):
        kutu = legend_canvas.bbox("all") or (0, 0, 0, 0)
        legend_canvas.configure(scrollregion=kutu)
        legend_canvas.itemconfigure(legend_pencere, height=36)

    legend_ic.bind("<Configure>", _legend_kaydir)

    filtre = ttk.Frame(app.icerik)
    filtre.pack(fill="x", pady=(0, 2))
    filtre_canvas = tk.Canvas(filtre, height=34, highlightthickness=0, bg="#FFFFFF")
    filtre_canvas.pack(fill="x")
    filtre_ic = ttk.Frame(filtre_canvas)
    filtre_pencere = filtre_canvas.create_window((0, 0), window=filtre_ic, anchor="nw")

    def _filtre_kaydir(_e=None):
        kutu = filtre_canvas.bbox("all") or (0, 0, 0, 0)
        filtre_canvas.configure(scrollregion=kutu)
        filtre_canvas.itemconfigure(filtre_pencere, height=34)

    filtre_ic.bind("<Configure>", _filtre_kaydir)

    ttk.Label(filtre_ic, text="Filtre").pack(side="left", padx=(0, 6))
    ttk.Label(filtre_ic, text="İşlem Tarihi").pack(side="left")
    islem_bas = ttk.Entry(filtre_ic, width=11)
    islem_bas.pack(side="left", padx=2)
    takvim_butonu(filtre_ic, islem_bas, on_select=lambda _d: state.get("_cb_aralik", lambda: None)())
    ttk.Label(filtre_ic, text="–").pack(side="left")
    islem_bit = ttk.Entry(filtre_ic, width=11)
    islem_bit.pack(side="left", padx=2)
    takvim_butonu(filtre_ic, islem_bit, on_select=lambda _d: state.get("_cb_aralik", lambda: None)())
    ttk.Label(filtre_ic, text="Hızlı Tarih").pack(side="left", padx=(8, 0))
    hizli_tarih = ttk.Entry(filtre_ic, width=11)
    hizli_tarih.pack(side="left", padx=2)
    hizli_tarih.insert(0, dun.strftime("%d.%m.%Y"))
    takvim_butonu(filtre_ic, hizli_tarih, on_select=lambda _d: state.get("_cb_hizli", lambda: None)())
    ttk.Button(filtre_ic, text="Temizle", width=8, command=lambda: _hizli_tarih_kapat()).pack(
        side="left", padx=(2, 4)
    )
    tarih_mod_lbl = ttk.Label(filtre_ic, text="● Hızlı", foreground="#1D4ED8")
    tarih_mod_lbl.pack(side="left", padx=(2, 6))
    tarih_mod_lbl.tooltip = "Hızlı Tarih etkin. İşlem tarihi aralığı sorguya uygulanmaz."
    _ipucu_bagla(tarih_mod_lbl, lambda: getattr(tarih_mod_lbl, "tooltip", ""))

    ttk.Label(filtre_ic, text="Durum").pack(side="left")
    durum = ttk.Combobox(
        filtre_ic,
        values=(
            "Tümü",
            "Bekliyor",
            "Kısmen Aktarıldı",
            "Bankaya Aktarıldı",
            "Aktarılmamış",
            "Valörü geldi",
            "Gecikenler",
            "İptal",
            "Manuel aktarım",
            "Otomatik aktarım",
            "Banka teyidi yok",
            "Banka teyidi var",
        ),
        state="readonly",
        width=16,
    )
    durum.set("Tümü")
    durum.pack(side="left", padx=4)
    ttk.Label(filtre_ic, text="Ara").pack(side="left", padx=(6, 0))
    ara = ttk.Entry(filtre_ic, width=16)
    ara.pack(side="left", padx=4)
    ttk.Button(filtre_ic, text="Uygula", command=lambda: yenile(uygula=True)).pack(side="left", padx=(6, 2))
    ttk.Button(filtre_ic, text="Tüm Filtreleri Temizle", command=lambda: _filtre_temizle()).pack(side="left")
    _yatay_teker_bagla(filtre_canvas, filtre_ic)

    pos_map: dict[str, int | None] = {"(Tümü)": None}
    pos_id_ad: dict[int, str] = {}
    # Pasif / birleşmiş eski POS (01 Enpara Mehmet Can → 002) menüde görünmez
    _POS_HESAP_ID_YONLENDIR = {30: 10}  # DNM_D2: 01 → 002 Şirket POS Bağlı
    for h in FinansService.tahsilat_hesaplari("KREDİ KARTIYLA TAHSİLAT"):
        ad = (h.hesap_adi or "").strip()
        if not ad or not getattr(h, "aktif", True):
            continue
        # Eski ad metni yanlışlıkla listede kalırsa atla (yönlendirme: database.pos_hesap_adi)
        if ad.startswith("01 ENPARA MEHMET CAN"):
            continue
        pos_map[ad] = int(h.id)
        pos_id_ad[int(h.id)] = ad

    buton_serit = ttk.Frame(app.icerik)
    buton_serit.pack(fill="x", pady=(0, 2))
    buton_canvas = tk.Canvas(buton_serit, height=32, highlightthickness=0, bg="#FFFFFF")
    buton_canvas.pack(fill="x")
    butonlar = ttk.Frame(buton_canvas)
    buton_pencere = buton_canvas.create_window((0, 0), window=butonlar, anchor="nw")

    def _buton_kaydir(_e=None):
        kutu = buton_canvas.bbox("all") or (0, 0, 0, 0)
        buton_canvas.configure(scrollregion=kutu)
        buton_canvas.itemconfigure(buton_pencere, height=32)

    butonlar.bind("<Configure>", _buton_kaydir)
    ttk.Button(butonlar, text="Yeni Fiş", command=lambda: _yeni()).pack(side="left", padx=(0, 4))
    ttk.Button(butonlar, text="Fişi Aç / Düzenle", command=lambda: _duzenle()).pack(
        side="left", padx=4
    )
    ttk.Button(butonlar, text="Faturayı Aç", command=lambda: _faturayi_ac()).pack(
        side="left", padx=4
    )
    ttk.Button(butonlar, text="Tamamen Sil", command=lambda: _sil()).pack(side="left", padx=4)
    ttk.Button(butonlar, text="Bankaya Aktar", command=lambda: _aktar()).pack(side="left", padx=4)
    ttk.Button(butonlar, text="Aktarım Hesabını Düzelt", command=lambda: _hedef_duzelt()).pack(
        side="left", padx=4
    )
    ttk.Button(butonlar, text="Aktarımı Geri Al", command=lambda: _aktarim_geri_al()).pack(
        side="left", padx=4
    )
    ttk.Button(butonlar, text="Banka Fişi", command=lambda: _banka_fisi()).pack(side="left", padx=4)
    ttk.Button(butonlar, text="Banka Teyidi", command=lambda: _banka_teyidi()).pack(side="left", padx=4)
    ttk.Button(butonlar, text="Excel", command=lambda: _excel()).pack(side="left", padx=4)
    ttk.Button(butonlar, text="Yazdır / PDF", command=lambda: _yazdir()).pack(side="left", padx=4)
    ttk.Button(
        butonlar, text="Komisyon Giderleri Raporu", command=lambda: _komisyon_raporu()
    ).pack(side="left", padx=4)
    ttk.Button(butonlar, text="Yenile", command=lambda: yenile(uygula=True)).pack(side="left", padx=4)
    _yatay_teker_bagla(buton_canvas, butonlar)

    cerceve = ttk.Frame(app.icerik)
    cerceve.pack(fill="both", expand=True)
    gorunur = [k for k in ayar["sira"] if ayar["kolonlar"].get(k, {}).get("gorunur", True)]
    if not gorunur:
        gorunur = [k for k, *_ in KOLONLAR if KOLONLAR[[x[0] for x in KOLONLAR].index(k)][3]]

    stil = ttk.Style(app)
    stil.configure(
        "PosListe.Treeview",
        font=YAZI_FONT,
        rowheight=SATIR_H,
        foreground=FG_KOYU,
        fieldbackground="#FFFFFF",
    )
    stil.configure("PosListe.Treeview.Heading", font=YAZI_FONT_K, foreground=FG_KOYU)

    liste_govde = ttk.Frame(cerceve)
    liste_govde.pack(fill="both", expand=True)
    sol = ttk.Frame(liste_govde)
    sol.pack(side="left", fill="both", expand=True)

    tablo_kolonlar = ("sec", *gorunur)
    tablo = ttk.Treeview(
        sol,
        columns=tablo_kolonlar,
        show="tree headings",
        selectmode="extended",
        style="PosListe.Treeview",
    )
    tablo.heading("#0", text="")
    tablo.column("#0", width=14, minwidth=12, stretch=False, anchor="w")
    state["serit_img"] = {}
    tablo.heading("sec", text="☐", anchor="center")
    tablo.column("sec", width=36, minwidth=32, stretch=False, anchor="center")
    for k in gorunur:
        cfg = ayar["kolonlar"].get(k) or {}
        tablo.heading(k, text=cfg.get("baslik") or k)
        hiza = "e" if k in ("brut", "oran", "komisyon", "kesinti", "net", "aktarilan", "kalan", "valor_gun") else "w"
        asgari = {
            "tarih": 96, "islem_saati": 78, "belge": 100, "cari_kod": 84, "cari": 150,
            "pos": 140, "banka": 90, "hedef": 120, "brut": 84, "komisyon": 88,
            "net": 108, "aktarilan": 96, "kalan": 88, "durum": 110,
        }.get(k, 72)
        gen = max(int(cfg.get("genislik") or 90), asgari)
        tablo.column(k, width=gen, minwidth=asgari, anchor=hiza, stretch=False)
    from ui_sutun_filtre import SutunFiltreSatiri, pos_satirlari_suz
    from database.liste_filtre import FiltreHatasi

    _FILTRE_TUR = {
        "tarih": "tarih", "islem_saati": "saat", "belge": "metin", "fatura": "metin",
        "cari_kod": "metin", "cari": "metin", "pos": "metin", "banka": "metin",
        "hedef": "metin", "brut": "sayi", "oran": "sayi", "komisyon": "sayi",
        "kesinti": "sayi", "net": "sayi", "valor_gun": "sayi", "valor": "tarih",
        "yatis": "tarih", "aktarilan": "sayi", "kalan": "sayi", "durum": "metin",
        "aktarim": "metin", "yontem": "metin", "teyit": "metin", "cekim": "metin",
        "aciklama": "metin",
    }
    sutun_filtre = SutunFiltreSatiri(
        sol,
        tablo,
        [(k, ayar["kolonlar"][k]["baslik"], _FILTRE_TUR.get(k, "metin")) for k in gorunur],
        on_uygula=lambda: yenile(uygula=True),
    )
    sutun_filtre.pack(fill="x", pady=(0, 1))
    state["sutun_filtre"] = sutun_filtre
    kaydir = ttk.Scrollbar(liste_govde, orient="vertical", command=tablo.yview)
    xkaydir = ttk.Scrollbar(cerceve, orient="horizontal")

    def _xset(ilk, son):
        xkaydir.set(ilk, son)
        sutun_filtre.kaydir(float(ilk))

    tablo.configure(yscrollcommand=kaydir.set, xscrollcommand=_xset)
    xkaydir.configure(command=tablo.xview)
    tablo.pack(fill="both", expand=True)
    kaydir.pack(side="right", fill="y")
    xkaydir.pack(fill="x")
    tablo.bind("<Double-1>", lambda _e: _duzenle())
    try:
        from treeview_excel_cizgi import tabloya_izgara_bagla

        tablo.after_idle(
            lambda: tabloya_izgara_bagla(
                app, tablo, style_name="PosListe.Treeview", bag_adi="pos_liste"
            )
        )
    except Exception:
        pass

    def _serit_img(serit_hex: str):
        if serit_hex in state["serit_img"]:
            return state["serit_img"][serit_hex]
        img = tk.PhotoImage(width=8, height=max(18, SATIR_H - 8))
        img.put(serit_hex, to=(0, 0, 8, max(18, SATIR_H - 8)))
        state["serit_img"][serit_hex] = img
        return img

    ozet = ttk.Label(app.icerik, text="", font=YAZI_FONT_K)
    ozet.pack(anchor="w", pady=(2, 0))

    def _tarih_oku(w):
        raw = (w.get() or "").strip()
        if not raw:
            return None
        return datetime.strptime(raw, "%d.%m.%Y").date()

    def _dun() -> date:
        return date.today() - timedelta(days=1)

    def _hizli_tarih_kapat():
        """Hızlı Tarihi devre dışı bırak; mevcut aralık filtreleriyle çalış."""
        hizli_tarih.delete(0, "end")
        state["islem_tarih_modu"] = "aralik" if (islem_bas.get() or islem_bit.get()) else None
        _tarih_mod_goster()
        yenile()

    def _tarih_mod_goster():
        mod = state.get("islem_tarih_modu")
        if mod == "hizli":
            tarih_mod_lbl.configure(text="● Hızlı", foreground="#1D4ED8")
        elif mod == "aralik":
            tarih_mod_lbl.configure(text="● Aralık", foreground="#B45309")
        else:
            tarih_mod_lbl.configure(text="● Kapalı", foreground="#6B7280")
        ipucu = {
            "hizli": "Hızlı Tarih etkin. İşlem tarihi aralığı sorguya uygulanmaz.",
            "aralik": "İşlem tarihi aralığı etkin. Hızlı Tarih sorguya uygulanmaz.",
        }.get(mod, "İşlem tarihi filtresi kapalı.")
        tarih_mod_lbl.tooltip = ipucu

    def _pos_hesap_sec(hid: int | None, *, yenile_mi: bool = True):
        """POS hesabını kimlikle seç; tarih seçimini değiştirmez."""
        if hid is not None:
            hid = int(_POS_HESAP_ID_YONLENDIR.get(int(hid), int(hid)))
            if int(hid) not in pos_id_ad:
                hid = None  # pasif/silinmiş — Tümü
        state["pos_hesap_id"] = int(hid) if hid is not None else None
        _legend_yenile()
        if yenile_mi:
            yenile()

    def _filtre_temizle():
        for w in (islem_bas, islem_bit, ara):
            w.delete(0, "end")
        durum.set("Tümü")
        # Hızlı Tarihi düne getir ve etkinleştir
        hizli_tarih.delete(0, "end")
        hizli_tarih.insert(0, _dun().strftime("%d.%m.%Y"))
        state["islem_tarih_modu"] = "hizli"
        _pos_hesap_sec(None, yenile_mi=False)
        cubuk = state.get("sutun_filtre")
        if cubuk is not None:
            cubuk.temizle()
        yenile()

    def _secili_pos_id():
        hid = state.get("pos_hesap_id")
        return int(hid) if hid is not None else None

    def _secili_cari_id():
        return None

    def _durum_filtre_kod():
        d = durum.get()
        return {
            "Bekliyor": "BEKLIYOR",
            "Kısmen Aktarıldı": "KISMEN",
            "Bankaya Aktarıldı": "AKTARILDI",
            "Aktarılmamış": "AKTARILMAMIS",
            "Valörü geldi": "VALOR_BUGUN",
            "Gecikenler": "GECIKEN",
            "İptal": "IPTAL",
        }.get(d)

    def _yontem_filtre():
        d = durum.get()
        if d == "Manuel aktarım":
            return "MANUEL"
        if d == "Otomatik aktarım":
            return "OTOMATIK"
        return None

    def _teyit_filtre():
        d = durum.get()
        if d == "Banka teyidi yok":
            return False
        if d == "Banka teyidi var":
            return True
        return None

    def _degerler(s: dict) -> tuple:
        durum_metin = s["durum"]
        if s.get("ek_isaret"):
            durum_metin = f"{durum_metin} · {s['ek_isaret']}"
        harita = {
            "tarih": _tarih(s["tarih"]),
            "islem_saati": _saat_goster(s.get("islem_saati")),
            "belge": s["belge_no"],
            "fatura": s.get("fatura_no") or "",
            "cari_kod": s.get("cari_kodu") or "",
            "cari": s.get("cari") or "",
            "pos": s.get("pos_hesap") or "",
            "banka": s.get("banka") or "",
            "hedef": s.get("hedef_hesap") or "",
            "brut": _para(s["brut"]),
            "oran": f"{D(str(s['komisyon_orani'])):g}",
            "komisyon": _para(s["komisyon"]),
            "kesinti": _para(s.get("diger_kesinti")),
            "net": _para(s["net"]),
            "valor_gun": "" if s.get("valor_gun") is None else str(s["valor_gun"]),
            "valor": _tarih(s.get("valor_tarihi")),
            "yatis": _tarih(s.get("gercek_yatis_tarihi")),
            "aktarilan": _para(s.get("aktarilan_net")),
            "kalan": _para(s.get("kalan_net")),
            "durum": durum_metin,
            "aktarim": s.get("aktarim_belge_no") or "",
            "yontem": s.get("aktarim_yontemi") or "",
            "teyit": (
                (
                    f"Evet {_tarih(s.get('banka_teyidi_tarihi'))}".strip()
                    if s.get("banka_teyidi")
                    else ("Bekliyor" if s.get("aktarim_belge_no") else "")
                )
            ),
            "cekim": s.get("cekim") or "",
            "aciklama": s.get("aciklama") or "",
        }
        return tuple(harita.get(k, "") for k in gorunur)

    def _isaret_metin(iid: str) -> str:
        return "☑" if iid in state["isaretler"] else "☐"

    def _baslik_isaret_guncelle():
        cocuklar = tablo.get_children()
        hepsi = bool(cocuklar) and all(i in state["isaretler"] for i in cocuklar)
        tablo.heading("sec", text="☑" if hepsi else "☐", anchor="center")

    def _satir_degerleri(s: dict, iid: str) -> tuple:
        return (_isaret_metin(iid),) + _degerler(s)

    def _isaret_guncelle(iid: str):
        if iid not in state["satirlar"]:
            return
        degerler = list(tablo.item(iid, "values") or ())
        if not degerler:
            return
        degerler[0] = _isaret_metin(iid)
        tablo.item(iid, values=tuple(degerler))
        _baslik_isaret_guncelle()

    def _tumunu_isaretle(secili: bool):
        state["isaretler"].clear()
        if secili:
            state["isaretler"].update(tablo.get_children())
        for iid in tablo.get_children():
            _isaret_guncelle(iid)
        _baslik_isaret_guncelle()

    def _sec_kutusu_tikla(event):
        bolge = tablo.identify_region(event.x, event.y)
        if bolge == "heading":
            if tablo.identify_column(event.x) != "#1":
                return
            cocuklar = tablo.get_children()
            hepsi = bool(cocuklar) and all(i in state["isaretler"] for i in cocuklar)
            _tumunu_isaretle(not hepsi)
            return "break"
        if bolge != "cell":
            return
        if tablo.identify_column(event.x) != "#1":
            return
        iid = tablo.identify_row(event.y)
        if not iid or iid not in state["satirlar"]:
            return
        if iid in state["isaretler"]:
            state["isaretler"].discard(iid)
        else:
            state["isaretler"].add(iid)
        _isaret_guncelle(iid)
        try:
            tablo.selection_set(iid)
            tablo.focus(iid)
        except tk.TclError:
            pass
        return "break"

    tablo.bind("<Button-1>", _sec_kutusu_tikla, add="+")

    def _legend_yenile(_kayitlar=None):
        """Tüm POS hesap etiketleri her zaman erişilebilir; seçili olan belirgin."""
        for w in legend_ic.winfo_children():
            w.destroy()
        state["legend_etiketler"] = {}
        tk.Label(
            legend_ic,
            text="POS hesabı (tıkla → filtre):",
            bg="#F9FAFB",
            fg=FG_KOYU,
            font=YAZI_FONT_K,
        ).pack(side="left", padx=(0, 8))

        def _chip(parent, metin, zemin, serit, hid, secili):
            kenar = 3 if secili else 1
            kenar_renk = "#111827" if secili else "#E5E7EB"
            kutu = tk.Frame(
                parent,
                bg=zemin,
                highlightthickness=kenar,
                highlightbackground=kenar_renk,
                cursor="hand2",
            )
            kutu.pack(side="left", padx=4, pady=1)
            tk.Frame(kutu, bg=serit, width=8).pack(side="left", fill="y")
            lbl = tk.Label(
                kutu,
                text=f" {metin} ",
                bg=zemin,
                fg=FG_KOYU,
                font=("Segoe UI Semibold", 11, "bold") if secili else YAZI_FONT_K,
                cursor="hand2",
            )
            lbl.pack(side="left", padx=2, pady=2)

            def _tikla(_e=None, _hid=hid):
                _pos_hesap_sec(_hid)

            for w in (kutu, lbl):
                w.bind("<Button-1>", _tikla)
            return kutu

        secili = state.get("pos_hesap_id")
        _chip(
            legend_ic,
            "Tümü",
            "#FFFFFF",
            "#6B7280",
            None,
            secili is None,
        )
        pairs = list(pos_id_ad.items())
        for item in legend_satirlari(pairs):
            hid = int(item["pos_hesap_id"])
            tam = item["pos_hesap"] or ""
            kisa = tam.split("—")[0].replace(" POS HESABI", "").replace(" POS Hesabı", "").strip()
            if len(kisa) > 26:
                kisa = kisa[:24] + "…"
            kutu = _chip(
                legend_ic,
                f"{kisa} ({item['ad']})",
                item["zemin"],
                item["serit"],
                hid,
                secili == hid,
            )
            for w in (kutu, *kutu.winfo_children()):
                _ipucu_bagla(w, tam)
        _yatay_teker_bagla(legend_canvas, legend_ic)

    def yenile(*, uygula: bool = False):
        try:
            tb = _tarih_oku(islem_bas)
            te = _tarih_oku(islem_bit)
            ht = _tarih_oku(hizli_tarih)
        except ValueError:
            messagebox.showerror("Filtre", "Tarihler GG.AA.YYYY olmalıdır.", parent=app)
            return

        # Uygula: son kullanılan moda saygı; boş olanı yok say
        if uygula:
            mod0 = state.get("islem_tarih_modu")
            if mod0 == "aralik" and (tb is not None or te is not None):
                state["islem_tarih_modu"] = "aralik"
            elif mod0 == "hizli" and ht is not None:
                state["islem_tarih_modu"] = "hizli"
            elif tb is not None or te is not None:
                state["islem_tarih_modu"] = "aralik"
            elif ht is not None:
                state["islem_tarih_modu"] = "hizli"
            else:
                state["islem_tarih_modu"] = None

        mod = state.get("islem_tarih_modu")
        if mod == "hizli" and ht is not None:
            # Seçilen gün dahil; ertesi gün hariç → Date alanında == gün
            tarih_bas, tarih_bit = ht, ht
        elif mod == "aralik":
            tarih_bas, tarih_bit = tb, te
        else:
            tarih_bas, tarih_bit = None, None

        _tarih_mod_goster()
        state["pos_hesap_id"] = _secili_pos_id()
        filtreler = []
        try:
            if state.get("sutun_filtre") is not None:
                filtreler = state["sutun_filtre"].oku()
        except FiltreHatasi as hata:
            messagebox.showwarning("Filtre", str(hata), parent=app)
            return

        try:
            kayitlar = FinansService.pos_tahsilat_listele(
                limit=None if filtreler else 2000,
                sadece_kk=False,
                tarih_bas=tarih_bas,
                tarih_bit=tarih_bit,
                valor_bas=None,
                valor_bit=None,
                yatis_bas=None,
                yatis_bit=None,
                durum_filtre=_durum_filtre_kod(),
                aktarim_yontemi=_yontem_filtre(),
                banka_teyidi=_teyit_filtre(),
                ara=ara.get(),
                pos_hesap_id=state.get("pos_hesap_id"),
                cari_id=_secili_cari_id(),
                zaman_sirali=True,
            )
            if filtreler:
                kayitlar = pos_satirlari_suz(kayitlar, filtreler)
        except FiltreHatasi as hata:
            messagebox.showwarning("Filtre", str(hata), parent=app)
            return
        except Exception as hata:
            _log.exception("POS listeleme hatası")
            messagebox.showerror("Filtre", f"Liste yenilenemedi:\n{hata}", parent=app)
            return

        from islem_liste_sira_ui import gorunum_al, gorunum_ver

        gorunum = gorunum_al(tablo)
        onceki = set() if uygula else set(state["isaretler"])
        state["satirlar"].clear()
        for item in tablo.get_children():
            tablo.delete(item)
        for s in kayitlar:
            r = pos_rengi(int(s["pos_hesap_id"]))
            tag = f"pos_{s['pos_hesap_id']}"
            tablo.tag_configure(tag, background=r["zemin"], foreground=FG_KOYU)
        adet = etkin = iptal_adet = 0
        brut = kom = kes = net = akt = kal = D("0")
        yeni_isaretler: set[str] = set()
        for s in kayitlar:
            iid = str(s["id"])
            state["satirlar"][iid] = s
            if iid in onceki:
                yeni_isaretler.add(iid)
            r = pos_rengi(int(s["pos_hesap_id"]))
            tag = f"pos_{s['pos_hesap_id']}"
            tablo.insert(
                "",
                "end",
                iid=iid,
                text="",
                image=_serit_img(r["serit"]),
                values=_satir_degerleri(s, iid),
                tags=(tag,),
            )
            adet += 1
            iptal_satir = (s.get("durum_kod") or "").upper() in ("IPTAL", "İPTAL") or s.get("durum") == "İptal"
            if iptal_satir:
                iptal_adet += 1
            else:
                etkin += 1
                brut += D(str(s["brut"]))
                kom += D(str(s["komisyon"]))
                kes += D(str(s.get("diger_kesinti") or 0))
                net += D(str(s["net"]))
                akt += D(str(s.get("aktarilan_net") or 0))
            kal += D(str(s.get("kalan_net") or 0))
        state["isaretler"] = yeni_isaretler
        gorunum_ver(tablo, gorunum)
        _baslik_isaret_guncelle()
        bos_not = "" if adet else "  ·  Bu filtrelerde hareket yok"
        if iptal_adet:
            adet_yazi = f"{adet} satır · {etkin} etkin işlem · {iptal_adet} iptal toplama dahil değil"
        else:
            adet_yazi = f"{adet} işlem"
        ozet.configure(
            text=(
                f"{adet_yazi}  ·  Brüt {_para(brut)}  ·  Komisyon {_para(kom)}  ·  "
                f"Kesinti {_para(kes)}  ·  Beklenen net {_para(net)}  ·  "
                f"Aktarılan {_para(akt)}  ·  Kalan {_para(kal)}  (TRY){bos_not}"
            )
        )
        _legend_yenile(kayitlar)
        tablo.after_idle(sutun_filtre.hizala)
        try:
            for k in gorunur:
                ayar["kolonlar"][k]["genislik"] = int(tablo.column(k, "width"))
            _kolon_ayarlari_kaydet(ayar)
        except Exception:
            pass

    app._pos_islemleri_yenile = yenile

    def _hizli_degisti(_e=None):
        raw = (hizli_tarih.get() or "").strip()
        if not raw:
            # Hızlı temizlendi → aralık doluysa ona geç; değilse işlem tarihi filtresi kapalı
            if (islem_bas.get() or "").strip() or (islem_bit.get() or "").strip():
                state["islem_tarih_modu"] = "aralik"
            else:
                state["islem_tarih_modu"] = None
            _tarih_mod_goster()
            yenile()
            return
        try:
            _tarih_oku(hizli_tarih)
        except ValueError:
            return
        state["islem_tarih_modu"] = "hizli"
        yenile()

    def _aralik_degisti(_e=None):
        raw_b = (islem_bas.get() or "").strip()
        raw_e = (islem_bit.get() or "").strip()
        if not raw_b and not raw_e:
            # Aralık temizlendi → hızlı doluysa ona dön
            if (hizli_tarih.get() or "").strip():
                state["islem_tarih_modu"] = "hizli"
            else:
                state["islem_tarih_modu"] = None
            _tarih_mod_goster()
            yenile()
            return
        try:
            if raw_b:
                _tarih_oku(islem_bas)
            if raw_e:
                _tarih_oku(islem_bit)
        except ValueError:
            return
        state["islem_tarih_modu"] = "aralik"
        yenile()

    hizli_tarih.bind("<FocusOut>", _hizli_degisti)
    hizli_tarih.bind("<Return>", _hizli_degisti)
    islem_bas.bind("<FocusOut>", _aralik_degisti)
    islem_bit.bind("<FocusOut>", _aralik_degisti)
    islem_bas.bind("<Return>", _aralik_degisti)
    islem_bit.bind("<Return>", _aralik_degisti)
    state["_cb_hizli"] = _hizli_degisti
    state["_cb_aralik"] = _aralik_degisti

    def _secili_satirlar():
        isaretli = [state["satirlar"][i] for i in tablo.get_children() if i in state["isaretler"]]
        if isaretli:
            return isaretli
        return [state["satirlar"][i] for i in tablo.selection() if i in state["satirlar"]]

    def _yeni():
        from finans_ui import BankaIslemPosTahsilatDialog

        dlg = BankaIslemPosTahsilatDialog(app)
        if dlg.winfo_exists():
            app.wait_window(dlg)
        if getattr(dlg, "result", None):
            yenile()

    def _duzenle():
        sec = _secili_satirlar()
        if not sec:
            messagebox.showinfo("Fiş", "Düzenlenecek satırı seçin.", parent=app)
            return
        s = sec[0]
        from belge_onizleme_ui import pos_fisi_ac

        if pos_fisi_ac(app, belge_no=s.get("belge_no"), pos_valor_id=s.get("id")):
            yenile()

    def _komisyon_raporu():
        from pos_komisyon_rapor_ui import pos_komisyon_giderleri_raporu_goster

        ht = None
        try:
            ht = _tarih_oku(hizli_tarih)
        except ValueError:
            ht = None
        tb = te = None
        try:
            tb = _tarih_oku(islem_bas)
            te = _tarih_oku(islem_bit)
        except ValueError:
            pass
        mod = state.get("islem_tarih_modu")
        filtre = {
            "tarih_esasi": "pos_islem",
            "pos_hesap_id": state.get("pos_hesap_id"),
        }
        if mod == "hizli" and ht is not None:
            filtre["hizli"] = ht
            filtre["bas"] = ht
            filtre["bit"] = ht
        elif mod == "aralik":
            if tb is not None:
                filtre["bas"] = tb
            if te is not None:
                filtre["bit"] = te
        else:
            # Varsayılan: dün (POS işlem tarihi esası)
            filtre["hizli"] = _dun()
            filtre["bas"] = filtre["bit"] = _dun()
        pos_komisyon_giderleri_raporu_goster(
            app,
            geri_fn=lambda: pos_islemleri_sayfasi_goster(app, geri_fn=geri_fn),
            baslangic_filtre=filtre,
        )

    def _faturayi_ac():
        sec = _secili_satirlar()
        if not sec:
            messagebox.showinfo(
                "Fatura",
                "Açılacak satırı seçin veya işaretleyin.",
                parent=app,
            )
            return
        s = sec[0]
        try:
            baglilar = FinansService.pos_bagli_faturalar(s.get("id"))
            if not baglilar and s.get("fatura_idler"):
                baglilar = [
                    {"fatura_id": int(fid), "fatura_no": s.get("fatura_no") or "", "tarih": None, "tutar": D("0")}
                    for fid in s["fatura_idler"]
                ]
            if not baglilar and s.get("fatura_id"):
                baglilar = [
                    {
                        "fatura_id": int(s["fatura_id"]),
                        "fatura_no": s.get("fatura_no") or "",
                        "tarih": None,
                        "tutar": D("0"),
                    }
                ]
            if not baglilar:
                messagebox.showinfo(
                    "Fatura",
                    "Bu POS hareketine bağlı satış faturası yok.\n"
                    "Tahmin ile fatura açılmaz; makbuz/fatura bağı veya aynı belge no gerekir.",
                    parent=app,
                )
                return
            if len(baglilar) > 1:
                secim = _fatura_secim_dialogu(app, baglilar)
                if secim is None:
                    return
                fid = int(secim["fatura_id"])
            else:
                fid = int(baglilar[0]["fatura_id"])
            from database.satis_faturasi_service import SatisFaturasiService

            fatura = SatisFaturasiService.getir(fid)
            if not fatura:
                messagebox.showinfo(
                    "Fatura",
                    f"Bağlı fatura bulunamadı veya erişim yok (id={fid}).",
                    parent=app,
                )
                return
            if hasattr(app, "fatura_ac"):
                app.fatura_ac(fatura_id=fid)
            else:
                messagebox.showinfo(
                    "Fatura",
                    f"Fatura bulundu (id={fid}) ancak fatura ekranı açılamadı.",
                    parent=app,
                )
        except Exception as hata:
            _log.exception("POS Faturayı Aç hatası (pos_valor_id=%s)", s.get("id"))
            messagebox.showerror(
                "Fatura",
                "Fatura açılamadı. Ayrıntılar günlüğe yazıldı.\n" + str(hata),
                parent=app,
            )

    def _sil():
        sec = _secili_satirlar()
        if not sec:
            messagebox.showinfo("Sil", "Silinecek satırı seçin.", parent=app)
            return
        if len(sec) > 1:
            messagebox.showinfo("Sil", "Silmek için tek satır seçin.", parent=app)
            return
        s = sec[0]
        from belge_onizleme_ui import pos_fisi_sil

        if pos_fisi_sil(app, belge_no=s.get("belge_no"), pos_valor_id=s.get("id")):
            yenile()

    def _aktar():
        sec = _secili_satirlar()
        if not sec:
            messagebox.showinfo("Aktarım", "Aktarılacak işlem(leri) seçin.", parent=app)
            return
        PosBankayaAktarDialog(app, sec, on_ok=yenile)

    def _hedef_duzelt():
        sec = _secili_satirlar()
        if len(sec) != 1:
            messagebox.showinfo(
                "Aktarım hesabı",
                "Hedef düzeltmek için tek aktarılmış satır seçin.",
                parent=app,
            )
            return
        s = sec[0]
        if D(str(s.get("aktarilan_net") or 0)) <= 0 or not (s.get("aktarim_belge_no") or "").strip():
            messagebox.showinfo(
                "Aktarım hesabı",
                "Bu işlem henüz bankaya aktarılmamış.",
                parent=app,
            )
            return
        PosAktarimHedefDuzeltDialog(app, s, on_ok=yenile)

    def _aktarim_geri_al():
        sec = _secili_satirlar()
        if len(sec) != 1:
            messagebox.showinfo(
                "Aktarımı geri al",
                "Geri almak için tek aktarılmış satır seçin.",
                parent=app,
            )
            return
        s = sec[0]
        if D(str(s.get("aktarilan_net") or 0)) <= 0 or not (s.get("aktarim_belge_no") or "").strip():
            messagebox.showinfo(
                "Aktarımı geri al",
                "Geri alınacak banka aktarımı yok.",
                parent=app,
            )
            return
        PosAktarimGeriAlDialog(app, s, on_ok=yenile)

    def _banka_fisi():
        sec = _secili_satirlar()
        if not sec:
            messagebox.showinfo("Banka fişi", "Satır seçin.", parent=app)
            return
        s = sec[0]
        belge = (s.get("aktarim_belge_no") or "").strip().split(",")[-1].strip()
        if not belge:
            messagebox.showinfo("Banka fişi", "Bu işlem henüz bankaya bağlanmamış.", parent=app)
            return
        from belge_onizleme_ui import finans_belge_ac

        if not finans_belge_ac(app, "POS VALÖR AKTARIM", belge):
            from finans_ui import PosAktarimBelgeDialog

            PosAktarimBelgeDialog(app, belge, on_ok=yenile)

    def _banka_teyidi():
        """Gerçek banka ekstre teyidi — otomatik/manuel aktarım kaydından ayrı."""
        sec = _secili_satirlar()
        if not sec:
            messagebox.showinfo("Banka teyidi", "Satır seçin.", parent=app)
            return
        aktarilmis = [s for s in sec if (s.get("aktarim_belge_no") or "").strip()]
        if not aktarilmis:
            messagebox.showinfo(
                "Banka teyidi",
                "Önce banka aktarım fişi (PVA) olmalı.\n"
                "Aktarım kaydı teyit değildir; ekstreden ayrıca teyit verin.",
                parent=app,
            )
            return
        bekleyen = [s for s in aktarilmis if not s.get("banka_teyidi")]
        if not bekleyen:
            if messagebox.askyesno(
                "Banka teyidi",
                "Seçili işlemler zaten teyitli.\nTeyidi kaldırmak ister misiniz?",
                parent=app,
            ):
                try:
                    FinansService.pos_banka_teyidi_ayarla(
                        [int(s["id"]) for s in aktarilmis], teyit=False
                    )
                except Exception as hata:
                    messagebox.showerror("Banka teyidi", str(hata), parent=app)
                    return
                yenile()
            return
        from tkinter import simpledialog

        ornek = bekleyen[0]
        notu = simpledialog.askstring(
            "Banka teyidi",
            f"{len(bekleyen)} işlem için ekstre teyidi.\n"
            f"Örnek: {ornek.get('belge_no')} · PVA {ornek.get('aktarim_belge_no')}\n"
            f"Yöntem: {ornek.get('aktarim_yontemi') or '—'} (aktarım ≠ teyit)\n\n"
            "Teyit notu (isteğe bağlı):",
            parent=app,
        )
        if notu is None:
            return
        try:
            FinansService.pos_banka_teyidi_ayarla(
                [int(s["id"]) for s in bekleyen], teyit=True, notu=notu
            )
        except Exception as hata:
            messagebox.showerror("Banka teyidi", str(hata), parent=app)
            return
        yenile()

    def _excel():
        kayitlar = [state["satirlar"][i] for i in tablo.get_children() if i in state["satirlar"]]
        if not kayitlar:
            messagebox.showinfo("Excel", "Aktarılacak kayıt yok.", parent=app)
            return
        yol = filedialog.asksaveasfilename(
            parent=app,
            defaultextension=".xlsx",
            filetypes=[("Excel", "*.xlsx")],
            initialfile=f"POS_Islemleri_{date.today().strftime('%Y%m%d')}.xlsx",
        )
        if not yol:
            return
        try:
            from openpyxl import Workbook

            wb = Workbook()
            ws = wb.active
            ws.title = "POS"
            basliklar = [ayar["kolonlar"][k]["baslik"] for k in gorunur]
            ws.append(basliklar)
            for s in kayitlar:
                ws.append(list(_degerler(s)))
            if "islem_saati" in gorunur:
                saat_kolon = list(gorunur).index("islem_saati") + 1
                for satir_no in range(2, ws.max_row + 1):
                    ws.cell(row=satir_no, column=saat_kolon).number_format = "@"
            wb.save(yol)
            messagebox.showinfo("Excel", f"Kaydedildi:\n{yol}", parent=app)
        except Exception as hata:
            messagebox.showerror("Excel", str(hata), parent=app)

    def _yazdir():
        kayitlar = [state["satirlar"][i] for i in tablo.get_children() if i in state["satirlar"]]
        if not kayitlar:
            messagebox.showinfo("PDF", "Aktarılacak kayıt yok.", parent=app)
            return
        yol = filedialog.asksaveasfilename(
            parent=app,
            defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")],
            initialfile=f"POS_Islemleri_{date.today().strftime('%Y%m%d')}.pdf",
        )
        if not yol:
            return
        try:
            _pos_pdf_yaz(yol, kayitlar, ozet.cget("text"), gorunur, ayar)
            messagebox.showinfo("PDF", f"Kaydedildi:\n{yol}", parent=app)
        except Exception as hata:
            messagebox.showerror("PDF", str(hata), parent=app)

    yenile()
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: pos_islemleri_sayfasi_goster(app, geri_fn=geri_fn))


def _fatura_secim_dialogu(parent, baglilar: list[dict]) -> dict | None:
    """Birden fazla bağlı faturadan seçim."""
    dlg = tk.Toplevel(parent)
    dlg.title("Bağlı fatura seçin")
    dlg.transient(parent)
    dlg.grab_set()
    sonuc: dict = {"sec": None}
    ttk.Label(
        dlg,
        text="Bu tahsilat birden fazla faturaya bağlı. Açılacak faturayı seçin:",
    ).pack(anchor="w", padx=12, pady=(10, 4))
    lb = tk.Listbox(dlg, width=70, height=min(10, max(3, len(baglilar))), font=YAZI_FONT_K)
    lb.pack(fill="both", expand=True, padx=12, pady=4)
    for b in baglilar:
        tar = ""
        if b.get("tarih"):
            try:
                tar = b["tarih"].strftime("%d.%m.%Y")
            except Exception:
                tar = str(b["tarih"])
        lb.insert(
            "end",
            f"{b.get('fatura_no') or '?'}  ·  {tar}  ·  {_para(b.get('tutar'))} TL  ·  id={b['fatura_id']}",
        )
    lb.selection_set(0)

    def _ok():
        i = lb.curselection()
        if not i:
            messagebox.showinfo("Fatura", "Listeden bir fatura seçin.", parent=dlg)
            return
        sonuc["sec"] = baglilar[int(i[0])]
        dlg.destroy()

    def _iptal():
        dlg.destroy()

    bt = ttk.Frame(dlg)
    bt.pack(fill="x", padx=12, pady=8)
    ttk.Button(bt, text="Aç", command=_ok).pack(side="right")
    ttk.Button(bt, text="İptal", command=_iptal).pack(side="right", padx=6)
    lb.bind("<Double-1>", lambda _e: _ok())
    parent.wait_window(dlg)
    return sonuc["sec"]


def _pos_pdf_yaz(yol: str, kayitlar: list, ozet_metin: str, gorunur: list, ayar: dict) -> None:
    satirlar_txt = [ozet_metin, ""]
    for s in kayitlar:
        durum = s["durum"]
        if s.get("ek_isaret"):
            durum = f"{durum} · {s['ek_isaret']}"
        satirlar_txt.append(
            f"{_tarih(s['tarih'])} {_saat_goster(s.get('islem_saati'))} | {s['belge_no']} | {s.get('cari')} | "
            f"brüt {_para(s['brut'])} | net {_para(s['net'])} | kalan {_para(s.get('kalan_net'))} | {durum}"
        )
    try:
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.pdfgen import canvas as pdf_canvas

        c = pdf_canvas.Canvas(yol, pagesize=landscape(A4))
        w, h = landscape(A4)
        y = h - 36
        c.setFont("Helvetica-Bold", 12)
        c.drawString(36, y, "POS Islemleri")
        y -= 18
        c.setFont("Helvetica", 9)
        for line in satirlar_txt:
            if y < 40:
                c.showPage()
                y = h - 36
                c.setFont("Helvetica", 9)
            c.drawString(36, y, line[:140])
            y -= 12
        c.save()
    except ImportError:
        Path(yol).write_text("\n".join(["POS İŞLEMLERİ"] + satirlar_txt), encoding="utf-8")


class PosBankayaAktarDialog(tk.Toplevel):
    """Seçili POS işlemlerini bankaya aktar (müşteri tahsilatı tekrarlanmaz)."""

    def __init__(self, parent, satirlar: list[dict], *, on_ok=None):
        super().__init__(parent)
        self.on_ok = on_ok
        self._aktariliyor = False
        self.satirlar = [s for s in satirlar if D(str(s.get("kalan_net") or 0)) > 0]
        self.title("Bankaya Aktar — POS")
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        if not self.satirlar:
            messagebox.showinfo("Aktarım", "Seçimde aktarılacak kalan net yok.", parent=parent)
            self.destroy()
            return

        ttk.Label(self, text=f"{len(self.satirlar)} işlem seçildi", font=YAZI_FONT_K).grid(
            row=0, column=0, columnspan=2, padx=12, pady=(10, 4), sticky="w"
        )
        brut = sum((D(str(s["brut"])) for s in self.satirlar), D("0"))
        kom = sum((D(str(s["komisyon"])) for s in self.satirlar), D("0"))
        kalan = sum((D(str(s["kalan_net"])) for s in self.satirlar), D("0"))
        ttk.Label(
            self,
            text=f"Brüt {_para(brut)} · Komisyon {_para(kom)} · Aktarılacak net {_para(kalan)}",
        ).grid(row=1, column=0, columnspan=2, padx=12, sticky="w")

        ttk.Label(self, text="Aktarım tarihi").grid(row=2, column=0, padx=12, pady=6, sticky="w")
        tc = ttk.Frame(self)
        tc.grid(row=2, column=1, padx=12, pady=6, sticky="w")
        self.tarih = ttk.Entry(tc, width=12)
        self.tarih.pack(side="left")
        self.tarih.insert(0, date.today().strftime("%d.%m.%Y"))
        takvim_butonu(tc, self.tarih)

        # Hedef önerisi — kart varsayılan aktarım hesabı / satır hedefi
        self._hedef_map = {}
        ttk.Label(self, text="Aktarımın yatacağı hesap").grid(
            row=3, column=0, padx=12, pady=6, sticky="w"
        )
        self.hedef = ttk.Combobox(self, state="readonly", width=40)
        self.hedef.grid(row=3, column=1, padx=12, pady=6, sticky="w")
        self._hedefleri_doldur()

        liste = ttk.LabelFrame(self, text="Seçilenler", padding=6)
        liste.grid(row=4, column=0, columnspan=2, padx=12, pady=8, sticky="nsew")
        self.tablo = ttk.Treeview(
            liste, columns=("belge", "pos", "kalan", "pay"), show="headings", height=8
        )
        for k, b, w in (
            ("belge", "Fiş", 110),
            ("pos", "POS", 120),
            ("kalan", "Kalan net", 90),
            ("pay", "Bu aktarım", 90),
        ):
            self.tablo.heading(k, text=b)
            self.tablo.column(k, width=w, anchor="w")
        self.tablo.pack(fill="both", expand=True)
        self._paylar = {}
        for s in self.satirlar:
            iid = str(s["id"])
            kalan_s = D(str(s["kalan_net"]))
            self._paylar[iid] = kalan_s
            self.tablo.insert(
                "",
                "end",
                iid=iid,
                values=(s["belge_no"], s.get("pos_hesap"), _para(kalan_s), _para(kalan_s)),
            )

        ttk.Label(
            self,
            text="Kısmi aktarım için satırda «Bu aktarım» tutarını değiştirin (çift tık).",
            foreground="#555",
        ).grid(row=5, column=0, columnspan=2, padx=12, sticky="w")
        self.tablo.bind("<Double-1>", self._pay_duzenle)

        alt = ttk.Frame(self)
        alt.grid(row=6, column=0, columnspan=2, padx=12, pady=12, sticky="e")
        ttk.Button(alt, text="İptal", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(alt, text="Aktar", command=self._kaydet).pack(side="right")

    def _hedefleri_doldur(self):
        # Ortak banka kartı hedefleri — kart varsayılan aktarım hesabı öncelikli
        kart_id = self.satirlar[0]["banka_karti_id"]
        kart = FinansService.banka_karti_getir(kart_id)
        etiketler = []
        self._hedef_map.clear()
        for h in FinansService.pos_aktarim_hedefleri(kart_id):
            et = h["etiket"]
            self._hedef_map[et] = int(h["id"])
            etiketler.append(et)
        self.hedef.configure(values=etiketler)
        onerilen = self.satirlar[0].get("hedef_hesap_id")
        if not onerilen and kart is not None:
            varsayilan = FinansService._pos_hedef_hesap(kart)
            if varsayilan is not None:
                onerilen = int(varsayilan.id)
        secildi = False
        for et, hid in self._hedef_map.items():
            if onerilen and hid == int(onerilen):
                self.hedef.set(et)
                secildi = True
                break
        if not secildi and etiketler:
            self.hedef.set(etiketler[0])

    def _pay_duzenle(self, _e=None):
        sec = self.tablo.selection()
        if not sec:
            return
        iid = sec[0]
        s = next(x for x in self.satirlar if str(x["id"]) == iid)
        max_pay = D(str(s["kalan_net"]))
        dlg = tk.Toplevel(self)
        dlg.title("Aktarım tutarı")
        dlg.transient(self)
        dlg.grab_set()
        ttk.Label(dlg, text=f"En fazla {_para(max_pay)}").pack(padx=12, pady=8)
        e = ttk.Entry(dlg, width=14)
        e.pack(padx=12)
        e.insert(0, str(self._paylar[iid]))
        e.focus_set()

        def _ok():
            try:
                v = D(str(e.get()).replace(",", "."))
            except Exception:
                messagebox.showerror("Tutar", "Geçersiz tutar.", parent=dlg)
                return
            if v <= 0 or v > max_pay + D("0.005"):
                messagebox.showerror("Tutar", f"0 — {_para(max_pay)} aralığında girin.", parent=dlg)
                return
            self._paylar[iid] = v.quantize(D("0.01"))
            vals = list(self.tablo.item(iid, "values"))
            vals[3] = _para(self._paylar[iid])
            self.tablo.item(iid, values=vals)
            dlg.destroy()

        ttk.Button(dlg, text="Tamam", command=_ok).pack(pady=8)

    def _kaydet(self):
        if self._aktariliyor:
            return
        try:
            tarih = datetime.strptime(self.tarih.get().strip(), "%d.%m.%Y").date()
        except ValueError:
            messagebox.showerror("Tarih", "Aktarım tarihi GG.AA.YYYY olmalıdır.", parent=self)
            return
        hedef_id = self._hedef_map.get(self.hedef.get())
        idler = [int(s["id"]) for s in self.satirlar]
        tutarlar = {int(i): self._paylar[str(i)] for i in idler}
        self._aktariliyor = True
        try:
            sonuclar = FinansService.pos_bankaya_aktar(
                idler,
                tutarlar=tutarlar,
                aktarim_tarihi=tarih,
                hedef_hesap_id=hedef_id,
                valor_kontrol=False,
            )
        except ValueError as hata:
            self._aktariliyor = False
            messagebox.showerror("Aktarım", str(hata), parent=self)
            return
        except Exception:
            self._aktariliyor = False
            raise
        farklar = [s for s in sonuclar if s.get("fark_uyari")]
        mesaj = (
            f"{len(sonuclar)} işlem bankaya bağlandı.\n"
            f"Belge: {sonuclar[0].get('aktarim_belge_no') if sonuclar else '—'}"
        )
        if farklar:
            mesaj += "\n\nUyarı: beklenen net ile gerçekleşen tutar farkı var:\n" + "\n".join(
                f"- {f['belge_no']}: fark {_para(f.get('fark'))}" for f in farklar
            )
        messagebox.showinfo("Aktarım", mesaj, parent=self)
        if self.on_ok:
            self.on_ok()
        self.destroy()


class PosAktarimHedefDuzeltDialog(tk.Toplevel):
    """Aktarılmış POS işleminin hedef hesabını taşır (açık alacağa dönüştürmez)."""

    def __init__(self, parent, satir: dict, *, on_ok=None):
        super().__init__(parent)
        self.on_ok = on_ok
        self.satir = satir
        self._calisiyor = False
        self.title("Aktarım Hesabını Düzelt")
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)

        ttk.Label(
            self,
            text=(
                f"Fiş: {satir.get('belge_no')} · PVA: {satir.get('aktarim_belge_no')}\n"
                f"Aktarılan net: {_para(satir.get('aktarilan_net'))} · "
                f"Mevcut hedef: {satir.get('hedef_hesap') or '—'}"
            ),
            font=YAZI_FONT_K,
        ).grid(row=0, column=0, columnspan=2, padx=12, pady=(12, 6), sticky="w")

        ttk.Label(self, text="Yeni hedef hesap").grid(row=1, column=0, padx=12, pady=6, sticky="w")
        self.hedef = ttk.Combobox(self, state="readonly", width=42)
        self.hedef.grid(row=1, column=1, padx=12, pady=6, sticky="w")
        self._hedef_map = {}
        for h in FinansService.pos_aktarim_hedefleri(satir["banka_karti_id"]):
            self._hedef_map[h["etiket"]] = int(h["id"])
        self.hedef.configure(values=list(self._hedef_map.keys()))
        # Kart varsayılanını öner (yanlış mevcut hedef değil)
        kart = FinansService.banka_karti_getir(satir["banka_karti_id"])
        onerilen = FinansService._pos_hedef_hesap(kart) if kart else None
        if onerilen is not None:
            for et, hid in self._hedef_map.items():
                if hid == int(onerilen.id):
                    self.hedef.set(et)
                    break
        if not self.hedef.get() and self._hedef_map:
            self.hedef.set(next(iter(self._hedef_map)))

        ttk.Label(self, text="Gerekçe").grid(row=2, column=0, padx=12, pady=6, sticky="w")
        self.gerekce = ttk.Entry(self, width=44)
        self.gerekce.grid(row=2, column=1, padx=12, pady=6, sticky="w")
        self.gerekce.insert(0, "Yanlış hedef hesap düzeltmesi")

        ttk.Label(
            self,
            text="POS aktarılmış kalır; brüt/komisyon/net değişmez. Ortak PVA'da yalnız bu pay taşınır.",
            foreground="#555",
        ).grid(row=3, column=0, columnspan=2, padx=12, sticky="w")

        alt = ttk.Frame(self)
        alt.grid(row=4, column=0, columnspan=2, padx=12, pady=12, sticky="e")
        ttk.Button(alt, text="İptal", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(alt, text="Düzelt", command=self._kaydet).pack(side="right")

    def _kaydet(self):
        if self._calisiyor:
            return
        hedef_id = self._hedef_map.get(self.hedef.get())
        if not hedef_id:
            messagebox.showerror("Hedef", "Geçerli hedef hesap seçin.", parent=self)
            return
        self._calisiyor = True
        try:
            sonuc = FinansService.pos_aktarim_hedef_duzelt(
                int(self.satir["id"]),
                int(hedef_id),
                gerekce=(self.gerekce.get() or "").strip() or None,
            )
        except ValueError as hata:
            self._calisiyor = False
            messagebox.showerror("Düzeltme", str(hata), parent=self)
            return
        except Exception:
            self._calisiyor = False
            raise
        if sonuc.get("degisti"):
            messagebox.showinfo(
                "Düzeltme",
                f"Hedef taşındı.\nTutar {_para(sonuc.get('tutar'))}\n"
                f"Eski hesap #{sonuc.get('eski_hedef_hesap_id')} → "
                f"#{sonuc.get('yeni_hedef_hesap_id')}",
                parent=self,
            )
        else:
            messagebox.showinfo("Düzeltme", "Hedef zaten bu hesaptı; değişiklik yok.", parent=self)
        if self.on_ok:
            self.on_ok()
        self.destroy()


class PosAktarimGeriAlDialog(tk.Toplevel):
    """Banka aktarımını geri alır; müşteri tahsilatına dokunmaz."""

    def __init__(self, parent, satir: dict, *, on_ok=None):
        super().__init__(parent)
        self.on_ok = on_ok
        self.satir = satir
        self._calisiyor = False
        self.title("Aktarımı Geri Al")
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)

        ttk.Label(
            self,
            text=(
                f"Fiş: {satir.get('belge_no')}\n"
                f"Aktarım tarihi: {_tarih(satir.get('gercek_yatis_tarihi'))}\n"
                f"Net tutar: {_para(satir.get('aktarilan_net'))}\n"
                f"Hedef hesap: {satir.get('hedef_hesap') or '—'}\n"
                f"PVA: {satir.get('aktarim_belge_no') or '—'}"
            ),
            font=YAZI_FONT_K,
        ).grid(row=0, column=0, columnspan=2, padx=12, pady=(12, 6), sticky="w")

        ttk.Label(
            self,
            text=(
                "Yalnız banka hesabındaki aktarım etkisi geri alınır.\n"
                "Müşteri kredi kartı tahsilatı ve cari hareketi korunur.\n"
                "İşlem yeniden aktarılabilir olur; otomatik döngü hemen aktarmaz."
            ),
            foreground="#555",
        ).grid(row=1, column=0, columnspan=2, padx=12, sticky="w")

        ttk.Label(self, text="Gerekçe").grid(row=2, column=0, padx=12, pady=6, sticky="w")
        self.gerekce = ttk.Entry(self, width=44)
        self.gerekce.grid(row=2, column=1, padx=12, pady=6, sticky="w")
        self.gerekce.insert(0, "Aktarım geri alındı")

        alt = ttk.Frame(self)
        alt.grid(row=3, column=0, columnspan=2, padx=12, pady=12, sticky="e")
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(alt, text="Geri Al", command=self._kaydet).pack(side="right")

    def _kaydet(self):
        if self._calisiyor:
            return
        if not messagebox.askyesno(
            "Onay",
            "Bu aktarımın banka etkisi geri alınsın mı?",
            parent=self,
        ):
            return
        self._calisiyor = True
        try:
            sonuc = FinansService.pos_aktarim_geri_al(
                int(self.satir["id"]),
                gerekce=(self.gerekce.get() or "").strip() or None,
            )
        except ValueError as hata:
            self._calisiyor = False
            messagebox.showerror("Geri al", str(hata), parent=self)
            return
        except Exception:
            self._calisiyor = False
            raise
        messagebox.showinfo(
            "Geri al",
            f"Aktarım geri alındı.\nTutar {_para(sonuc.get('geri_alinan'))}\n"
            "Yeniden aktarım için Bankaya Aktar kullanın.",
            parent=self,
        )
        if self.on_ok:
            self.on_ok()
        self.destroy()
