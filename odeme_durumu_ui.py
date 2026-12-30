"""FİNANS → RAPORLAR → Aylara Göre Ödeme Durumu — 5 aylık dinamik görünüm."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import tkinter as tk
from tkinter import messagebox, ttk

from database.access import yetki_var
from database.odeme_durumu_service import (
    DURUM_BUGUN,
    DURUM_GECIKMIS,
    DURUM_KISMI,
    DURUM_ODENDI,
    DURUM_PLAN_GECTI,
    DURUM_PLANLANDI,
    DURUM_YAKLASIYOR,
    KAYNAK_CEK,
    KAYNAK_KK,
    KAYNAK_KMH,
    KAYNAK_KREDI,
    OdemeDurumuService,
    ROL_BU_AY,
    ROL_GECEN,
    ROL_GELECEK,
)
from database.session_manager import oturum

_NAVY = "#0b1f3a"
_YELLOW = "#e8b923"
_BG = "#eef1f5"
_PANEL = "#ffffff"
_BU_AY_BG = "#fff8e1"
_BU_AY_BORDER = "#e8b923"
_GECEN_BORDER = "#90a4ae"
_GELECEK_BORDER = "#5c6bc0"
_CIZGI = "#d0d7de"

# Tarih / meblağ: normal gövde 9pt → 10pt bold
_FONT_TARIH = ("Segoe UI", 10, "bold")
_FONT_TUTAR = ("Segoe UI", 10, "bold")
_FONT_ACIKLAMA = ("Segoe UI", 9)
_FONT_META = ("Segoe UI", 8)

_DURUM_RENK = {
    DURUM_PLANLANDI: "#2e86c1",
    DURUM_YAKLASIYOR: "#c9a227",
    DURUM_BUGUN: "#e67e22",
    DURUM_GECIKMIS: "#c0392b",
    DURUM_KISMI: "#d35400",
    DURUM_ODENDI: "#1e8449",
    DURUM_PLAN_GECTI: "#8a5a00",
    "IPTAL": "#566573",
    "EKSIK_BILGI": "#8a5a00",
}

_DURUM_ETIKET = {
    DURUM_PLANLANDI: "Planlandı",
    DURUM_YAKLASIYOR: "Yaklaşıyor",
    DURUM_BUGUN: "Bugün",
    DURUM_GECIKMIS: "Gecikmiş",
    DURUM_KISMI: "Kısmen ödendi",
    DURUM_ODENDI: "Ödendi",
    DURUM_PLAN_GECTI: "Plan tarihi geçti",
    "EKSIK_BILGI": "Eksik bilgi (son ödeme günü tanımsız)",
}


def _para(tutar) -> str:
    return (
        f"{Decimal(str(tutar or 0)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        + " TL"
    )


def _tarih(d) -> str:
    if not d:
        return ""
    if isinstance(d, date):
        return d.strftime("%d.%m.%Y")
    return str(d)


def _finans_isaretle(app):
    try:
        from finans_ui import _finans_menu_isaretle

        _finans_menu_isaretle(app)
    except Exception:
        pass


def finans_raporlar_menusu_goster(app):
    app._icerigi_temizle()
    _finans_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="FİNANS RAPORLARI", style="Baslik.TLabel").pack(side="left")
    try:
        from finans_ui import finans_menusu_goster

        ttk.Button(ust, text="← Finans Menüsü", command=lambda: finans_menusu_goster(app)).pack(
            side="right"
        )
    except Exception:
        pass
    ttk.Label(
        app.icerik,
        text="Nakit çıkışı takvimi, ödeme durumu ve finans özet raporları.",
    ).pack(anchor="w", pady=(8, 0))
    alt = ttk.Frame(app.icerik)
    alt.pack(fill="x", pady=(24, 0))
    alt.columnconfigure(0, weight=1, minsize=520)
    nav = getattr(app, "nav_ac", lambda c: c())
    ttk.Button(
        alt,
        text="AYLARA GÖRE ÖDEME DURUMU",
        style="AltMenu.TButton",
        command=lambda: nav(lambda: odeme_durumu_sayfasi_goster(app)),
    ).grid(row=0, column=0, sticky="ew", pady=4)
    ttk.Button(
        alt,
        text="POS KOMİSYON GİDERLERİ",
        style="AltMenu.TButton",
        command=lambda: nav(lambda: _pos_komisyon_raporu_ac(app)),
    ).grid(row=1, column=0, sticky="ew", pady=4)
    ttk.Button(
        alt,
        text="KREDİ KARTI EKSTRE VE ÖDEME RAPORU",
        style="AltMenu.TButton",
        command=lambda: nav(lambda: _kk_ekstre_odeme_raporu_ac(app)),
    ).grid(row=2, column=0, sticky="ew", pady=4)
    ttk.Button(
        alt,
        text="KREDİ TAKSİT VE ÖDEME RAPORU",
        style="AltMenu.TButton",
        command=lambda: nav(lambda: _kredi_taksit_odeme_raporu_ac(app)),
    ).grid(row=3, column=0, sticky="ew", pady=4)
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: finans_raporlar_menusu_goster(app))


def _pos_komisyon_raporu_ac(app):
    from pos_komisyon_rapor_ui import pos_komisyon_giderleri_raporu_goster

    pos_komisyon_giderleri_raporu_goster(
        app, geri_fn=lambda: finans_raporlar_menusu_goster(app)
    )


def _kk_ekstre_odeme_raporu_ac(app):
    from finans_ekstre_kredi_rapor_ui import kk_ekstre_odeme_raporu_goster

    kk_ekstre_odeme_raporu_goster(
        app, geri_fn=lambda: finans_raporlar_menusu_goster(app)
    )


def _kredi_taksit_odeme_raporu_ac(app):
    from finans_ekstre_kredi_rapor_ui import kredi_taksit_odeme_raporu_goster

    kredi_taksit_odeme_raporu_goster(
        app, geri_fn=lambda: finans_raporlar_menusu_goster(app)
    )


def _kpi_serit(parent, rapor: dict):
    wrap = tk.Frame(parent, bg=_BG)
    wrap.pack(fill="x", pady=(4, 8))
    donem = rapor.get("donem") or {}
    bu_ay = next((a for a in rapor.get("aylar") or [] if a.get("rol") == ROL_BU_AY), {})
    kartlar = (
        ("Bu ay kalan", bu_ay.get("kalan")),
        ("Gecikmiş", donem.get("vadesi_gecmis")),
        ("5 ay yükümlülük", donem.get("toplam_yukumluluk")),
        ("5 ay kalan", donem.get("toplam_kalan")),
        ("5 ay ödenen", donem.get("toplam_odenen")),
        ("Gelecek 3 ay", donem.get("gelecek_uc_ay")),
    )
    for i, (baslik, deger) in enumerate(kartlar):
        kutu = tk.Frame(wrap, bg=_PANEL, highlightbackground="#cfd6e0", highlightthickness=1)
        kutu.grid(row=0, column=i, padx=3, sticky="nsew")
        wrap.columnconfigure(i, weight=1)
        tk.Label(kutu, text=baslik, bg=_PANEL, fg="#445", font=("Segoe UI", 8)).pack(
            anchor="w", padx=8, pady=(6, 0)
        )
        renk = "#c0392b" if "Gecik" in baslik else _NAVY
        tk.Label(
            kutu, text=_para(deger), bg=_PANEL, fg=renk, font=("Segoe UI", 10, "bold")
        ).pack(anchor="w", padx=8, pady=(2, 0 if i == 0 else 8))
        if i == 0:
            tk.Label(
                kutu, text=f"İçinde KMH: {_para(bu_ay.get('kmh_toplam'))}",
                bg=_PANEL, fg="#445", font=("Segoe UI", 8),
            ).pack(anchor="w", padx=8, pady=(0, 6))


def _kredi_kaynagi(satir: dict):
    from kredi_erisim_ui import kaynak_taksit

    if satir.get("source_type") != KAYNAK_KREDI:
        return None
    if not satir.get("source_id"):
        return {"hata": "Taksit kimliği yok.", "belge_no": satir.get("belge_no")}
    acik = satir.get("durum") not in (DURUM_ODENDI, "IPTAL") and Decimal(str(satir.get("kalan") or 0)) > 0
    return kaynak_taksit(satir["source_id"], satir.get("kredi_id"), odenebilir=acik)


def _ay_kapsami(ay: dict) -> dict:
    import calendar

    y, a = int(ay["yil"]), int(ay["ay"])
    return {"bas": date(y, a, 1), "bit": date(y, a, calendar.monthrange(y, a)[1])}


class _KrediSecimi:
    """Kart satırları için ortak çubuğun kullandığı seçim bağdaştırıcısı."""

    def __init__(self):
        self.anahtar = None
        self.kaynaklar = {}
        self.cerceveler = {}
        self.cubuk = None

    def bind(self, *_a, **_k):
        return None

    def selection(self):
        return (self.anahtar,) if self.anahtar in self.kaynaklar else ()

    def kaynak(self, anahtar):
        return self.kaynaklar.get(anahtar)

    def temizle(self):
        self.kaynaklar.clear()
        self.cerceveler.clear()

    def ekle(self, anahtar, kaynak, cerceve):
        self.kaynaklar[anahtar] = kaynak
        self.cerceveler[anahtar] = cerceve
        cerceve.configure(takefocus=1)
        self._bagla(cerceve, anahtar)

    def _bagla(self, w, anahtar):
        if not isinstance(w, ttk.Button):
            w.bind("<Button-1>", lambda _e: self.sec(anahtar, odak=True), add="+")
            w.bind("<Button-3>", lambda e: self._menu(anahtar, e), add="+")
            w.bind("<Double-Button-1>", lambda _e: self.calistir(anahtar, "ayrinti"), add="+")
            w.bind("<Return>", lambda _e: self.calistir(anahtar, "ayrinti"), add="+")
        for c in w.winfo_children():
            self._bagla(c, anahtar)

    def sec(self, anahtar, odak=False):
        eski = self.cerceveler.get(self.anahtar)
        if eski is not None and eski.winfo_exists():
            eski.configure(highlightthickness=0)
        self.anahtar = anahtar
        yeni = self.cerceveler.get(anahtar)
        if yeni is not None:
            yeni.configure(highlightthickness=2, highlightbackground=_NAVY, highlightcolor=_NAVY)
            if odak:
                yeni.focus_set()
        if self.cubuk is not None:
            self.cubuk.guncelle()

    def calistir(self, anahtar, islem):
        self.sec(anahtar)
        self.cubuk.calistir(islem)
        return "break"

    def _menu(self, anahtar, e):
        self.sec(anahtar, odak=True)
        menu = tk.Menu(self.cubuk, tearoff=0)
        if self.cubuk.menu_ekle(menu):
            try:
                menu.tk_popup(e.x_root, e.y_root)
            finally:
                menu.grab_release()
        return "break"


def _odeme_satiri(parent, satir: dict, *, bg: str, wrap_px: int, odeme_ac_cb, secim=None):
    """Tek ödeme satırı — açıklama alt satır, tarih/tutar büyük koyu, Öde butonu."""
    durum = satir.get("durum") or DURUM_PLANLANDI
    durum_renk = _DURUM_RENK.get(durum, _NAVY)
    tutar = satir.get("kalan") if satir.get("kalan") is not None else satir.get("tl_tutar")
    odenebilir = durum not in (DURUM_ODENDI, "IPTAL") and Decimal(str(tutar or 0)) > 0

    satir_frm = tk.Frame(parent, bg=bg, cursor="hand2")
    satir_frm.pack(fill="x", padx=4, pady=0)

    ust = tk.Frame(satir_frm, bg=bg)
    ust.pack(fill="x", padx=4, pady=(6, 0))
    tk.Label(
        ust,
        text=_tarih(satir.get("due_date")),
        bg=bg,
        fg=_NAVY,
        font=_FONT_TARIH,
    ).pack(side="left")
    gun = satir.get("kalan_gun")
    etiket = _DURUM_ETIKET.get(durum, durum)
    if durum == DURUM_GECIKMIS and Decimal(str(satir.get("odenen") or 0)) > 0:
        etiket = "Kısmen ödendi"
    if isinstance(gun, int) and gun < 0 and durum == DURUM_GECIKMIS:
        gun_metin = f"  ·  {abs(gun)} gün gecikmiş"
    elif isinstance(gun, int) and gun > 0:
        gun_metin = f"  ·  {gun} gün"
    elif isinstance(gun, int) and gun == 0:
        gun_metin = "  ·  bugün"
    else:
        gun_metin = ""
    tk.Label(
        ust,
        text=f"{etiket}{gun_metin}",
        bg=bg,
        fg=durum_renk,
        font=_FONT_META,
    ).pack(side="left", padx=(8, 0))
    tk.Label(
        ust,
        text=_para(tutar),
        bg=bg,
        fg=_NAVY,
        font=_FONT_TUTAR,
    ).pack(side="right")

    tk.Label(
        satir_frm,
        text=satir.get("aciklama") or "—",
        bg=bg,
        fg="#333",
        font=_FONT_ACIKLAMA,
        wraplength=max(120, wrap_px - 24),
        justify="left",
        anchor="w",
    ).pack(fill="x", padx=4, pady=(2, 0))

    meta = tk.Frame(satir_frm, bg=bg)
    meta.pack(fill="x", padx=4, pady=(0, 4))
    kmh = satir.get("source_type") == KAYNAK_KMH
    if kmh and odenebilir:
        # Dar ay kartında düğmeler kesilmesin diye önce sağa yerleşir
        ttk.Button(
            meta, text="Öde", width=5,
            command=lambda s=satir: odeme_ac_cb({**s, "_eylem": "ode"}),
        ).pack(side="right", padx=(4, 0))
        ttk.Button(
            meta, text="Aç", width=4, command=lambda s=satir: odeme_ac_cb(s),
        ).pack(side="right", padx=(4, 0))
    tk.Label(
        meta,
        text=satir.get("kaynak_etiket") or "",
        bg=bg,
        fg="#666",
        font=_FONT_META,
    ).pack(side="left")
    banka = satir.get("banka_adi") or ""
    if banka:
        tk.Label(meta, text=f" · {banka}", bg=bg, fg="#666", font=_FONT_META).pack(side="left")
    kredi = _kredi_kaynagi(satir) if secim is not None else None
    if kredi is not None:
        anahtar = f"kredi:{satir.get('kredi_id')}:{satir.get('source_id')}"
        if odenebilir:
            ttk.Button(
                meta,
                text="Öde",
                width=8,
                command=lambda: secim.calistir(anahtar, "odeme"),
            ).pack(side="right", padx=(4, 0))
        tk.Frame(parent, bg=_CIZGI, height=1).pack(fill="x", padx=6, pady=0)
        secim.ekle(anahtar, kredi, satir_frm)
        return
    if odenebilir and not kmh:
        buton = "Öde" if satir.get("source_type") == KAYNAK_KREDI else "Aç"
        ttk.Button(
            meta,
            text=buton,
            width=8,
            command=lambda s=satir: odeme_ac_cb(s),
        ).pack(side="right", padx=(4, 0))

    # Ayırıcı çizgi
    tk.Frame(parent, bg=_CIZGI, height=1).pack(fill="x", padx=6, pady=0)

    def _tik(_e=None, s=satir):
        if odenebilir:
            odeme_ac_cb(s)

    for w in (satir_frm, ust):
        w.bind("<Double-Button-1>", _tik)
    for child in ust.winfo_children():
        child.bind("<Double-Button-1>", _tik)
    for child in satir_frm.winfo_children():
        if isinstance(child, tk.Label):
            child.bind("<Double-Button-1>", _tik)


def _liste_tekerlek_bagla(canvas: tk.Canvas, kok: tk.Widget) -> None:
    """Ay içi ödeme listesinde fare tekerleği ile dikey kaydırma.

    Canvas içindeki satır etiketlerinde de çalışır (Enter/Leave kök çerçevede).
    """

    def _kaydir(event):
        delta = getattr(event, "delta", 0)
        if delta:
            adim = int(-1 * (delta / 120))
            if adim == 0:
                adim = -1 if delta > 0 else 1
            canvas.yview_scroll(adim, "units")
        elif getattr(event, "num", None) == 4:
            canvas.yview_scroll(-1, "units")
        elif getattr(event, "num", None) == 5:
            canvas.yview_scroll(1, "units")
        return "break"

    def _bagla(_event=None):
        canvas.bind_all("<MouseWheel>", _kaydir)
        canvas.bind_all("<Button-4>", _kaydir)
        canvas.bind_all("<Button-5>", _kaydir)

    def _coz(_event=None):
        canvas.unbind_all("<MouseWheel>")
        canvas.unbind_all("<Button-4>")
        canvas.unbind_all("<Button-5>")

    kok.bind("<Enter>", _bagla)
    kok.bind("<Leave>", _coz)

    def _altlara_bagla(w):
        w.bind("<Enter>", _bagla)
        for ch in w.winfo_children():
            _altlara_bagla(ch)

    _altlara_bagla(kok)


def _ay_karti(parent, ay_ozet: dict, *, odeme_ac_cb, sutun: int, secim=None):
    """Orantılı genişleyen ay kartı (grid weight=1)."""
    rol = ay_ozet.get("rol")
    if rol == ROL_BU_AY:
        bg, border, border_w = _BU_AY_BG, _BU_AY_BORDER, 3
    elif rol == ROL_GECEN:
        bg, border, border_w = _PANEL, _GECEN_BORDER, 1
    else:
        bg, border, border_w = _PANEL, _GELECEK_BORDER, 1

    kart = tk.Frame(parent, bg=bg, highlightbackground=border, highlightthickness=border_w)
    parent.columnconfigure(sutun, weight=1, uniform="aylar")
    parent.rowconfigure(0, weight=1)
    kart.grid(row=0, column=sutun, sticky="nsew", padx=3, pady=2)

    baslik_frm = tk.Frame(kart, bg=_NAVY if rol == ROL_BU_AY else bg)
    baslik_frm.pack(fill="x")
    tk.Label(
        baslik_frm,
        text=ay_ozet.get("baslik") or "",
        bg=_NAVY if rol == ROL_BU_AY else bg,
        fg="white" if rol == ROL_BU_AY else _NAVY,
        font=("Segoe UI", 11, "bold"),
    ).pack(side="left", padx=8, pady=6)
    tk.Label(
        baslik_frm,
        text=ay_ozet.get("etiket") or "",
        bg=_YELLOW if rol == ROL_BU_AY else ("#eceff1" if rol == ROL_GECEN else "#e8eaf6"),
        fg=_NAVY,
        font=("Segoe UI", 8, "bold"),
        padx=6,
        pady=2,
    ).pack(side="right", padx=8, pady=6)

    ozet = tk.Frame(kart, bg=bg)
    ozet.pack(fill="x", padx=8, pady=4)
    for etiket, deger in (
        ("Planlanan", ay_ozet.get("toplam")),
        ("Ödenen", ay_ozet.get("odenen")),
        ("Kalan", ay_ozet.get("filtre_kalan", ay_ozet.get("kalan"))),
        ("Gecikmiş", ay_ozet.get("gecikmis")),
    ):
        satir = tk.Frame(ozet, bg=bg)
        satir.pack(fill="x")
        tk.Label(satir, text=etiket, bg=bg, fg="#555", font=("Segoe UI", 8)).pack(side="left")
        tk.Label(
            satir,
            text=_para(deger),
            bg=bg,
            fg="#c0392b" if etiket == "Gecikmiş" and (deger or 0) else _NAVY,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="right")
    fazla = Decimal(str(ay_ozet.get("fazla_odeme") or 0))
    kapama = Decimal(str(ay_ozet.get("kapama_farki") or 0))
    if fazla > 0 or kapama > 0:
        notlar = []
        if fazla > 0:
            notlar.append(f"Borcu aşan ödeme {_para(fazla)} bu ayın planına eklenmez")
        if kapama > 0:
            notlar.append(
                f"Banka kapaması {_para(kapama)} PC ekstresinden fazla; ödeme sayılmaz"
            )
        tk.Label(
            kart,
            text=" · ".join(notlar),
            bg=bg,
            fg="#8a5a00",
            font=("Segoe UI", 8),
            wraplength=220,
            justify="left",
        ).pack(fill="x", padx=8, pady=(0, 4))

    tk.Label(
        kart,
        text=(
            f"KK {_para(ay_ozet.get('kredi_karti_toplam'))}  ·  "
            f"Kredi {_para(ay_ozet.get('kredi_taksit_toplam'))}  ·  "
            f"KMH {_para(ay_ozet.get('kmh_toplam'))}\n"
            f"Tekrar {_para(ay_ozet.get('tekrar_eden_toplam'))}  ·  "
            f"Diğer {_para(ay_ozet.get('diger_toplam'))}"
        ),
        bg=bg,
        fg="#666",
        font=("Segoe UI", 7),
        justify="left",
        anchor="w",
    ).pack(fill="x", padx=8, pady=(0, 4))

    # Kaydırmalı ödeme listesi — viewport sabit, içerik taşınca dikey scroll
    liste_dis = tk.Frame(kart, bg=bg)
    liste_dis.pack(fill="both", expand=True, padx=2, pady=(0, 4))
    canvas = tk.Canvas(liste_dis, bg=bg, highlightthickness=0, height=280)
    vsb = ttk.Scrollbar(liste_dis, orient="vertical", command=canvas.yview)
    ic = tk.Frame(canvas, bg=bg)

    def _scrollregion(_event=None):
        canvas.update_idletasks()
        bbox = canvas.bbox("all")
        if bbox:
            canvas.configure(scrollregion=bbox)

    ic.bind("<Configure>", _scrollregion)
    win = canvas.create_window((0, 0), window=ic, anchor="nw")
    canvas.configure(yscrollcommand=vsb.set)

    def _genislik_ayarla(event):
        canvas.itemconfigure(win, width=max(1, event.width))
        wrap = max(120, event.width - 16)
        for child in ic.winfo_children():
            for lbl in child.winfo_children():
                if isinstance(lbl, tk.Label):
                    try:
                        if lbl.cget("justify") == "left" and lbl.cget("anchor") == "w":
                            lbl.configure(wraplength=wrap)
                    except tk.TclError:
                        pass
        _scrollregion()

    canvas.bind("<Configure>", _genislik_ayarla)
    canvas.pack(side="left", fill="both", expand=True)
    vsb.pack(side="right", fill="y")

    satirlar = ay_ozet.get("gorunen_satirlar") or []
    if not satirlar:
        tk.Label(
            ic,
            text="Bu ay için planlanmış ödeme bulunmuyor.\nToplam: 0,00 TL  ·  Ödenen: 0,00 TL  ·  Kalan: 0,00 TL",
            bg=bg,
            fg="#777",
            font=("Segoe UI", 8, "italic"),
            justify="left",
            wraplength=200,
        ).pack(anchor="w", padx=8, pady=10)
    else:
        for s in satirlar:
            _odeme_satiri(ic, s, bg=bg, wrap_px=220, odeme_ac_cb=odeme_ac_cb, secim=secim)

    if secim is not None and ay_ozet.get("yil") and ay_ozet.get("ay"):
        from kredi_erisim_ui import kaynak_kapsam

        secim.ekle(f"ay:{ay_ozet['yil']}:{ay_ozet['ay']}",
                   kaynak_kapsam(**_ay_kapsami(ay_ozet), baslik=f"{ay_ozet.get('baslik') or ''} kredi taksitleri"),
                   ozet)
    kart._canvas = canvas
    _liste_tekerlek_bagla(canvas, liste_dis)
    canvas.after_idle(_scrollregion)
    canvas.after(50, _scrollregion)
    canvas.after(50, lambda: _liste_tekerlek_bagla(canvas, ic))

    return kart


_YOKLAMA_MS = 15000


def _degisim_imzasi() -> tuple:
    """KMH, kredi ve kart ödemelerinin süreçler arası imzası; okunamazsa boş."""
    try:
        from database.giris_ozet_service import (
            kk_ekstre_odeme_imzasi, kmh_degisim_imzasi, kredi_degisim_imzasi,
        )

        kmh = kmh_degisim_imzasi()
        if not kmh:
            return ()
        try:
            kk = tuple(kk_ekstre_odeme_imzasi())
        except Exception:  # noqa: BLE001
            kk = ()
        return (kmh, kredi_degisim_imzasi(), kk)
    except Exception:  # noqa: BLE001
        return ()


def odeme_durumu_sayfasi_goster(app):
    if not (
        yetki_var("odeme_durumu_goruntuleme")
        or yetki_var("finans_goruntuleme")
        or yetki_var("banka_kredi_rapor")
    ):
        messagebox.showwarning("Yetki", "Ödeme durumu raporunu görüntüleme yetkiniz yok.")
        return
    if not oturum.firma_secili:
        messagebox.showwarning("Firma", "Önce aktif firma seçin.")
        return

    app._icerigi_temizle()
    _finans_isaretle(app)
    parent = app.icerik.winfo_toplevel()

    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="Aylara Göre Ödeme Durumu", style="Baslik.TLabel").pack(side="left")
    ttk.Button(
        ust, text="← Finans Raporları", command=lambda: finans_raporlar_menusu_goster(app)
    ).pack(side="right")

    ref = OdemeDurumuService.referans_tarih()
    firma = (
        getattr(oturum, "firma_unvan", None)
        or getattr(oturum, "firma_kodu", None)
        or "—"
    )
    donem = getattr(oturum, "donem_adi", None) or "muhasebe dönemi bu takvimde kullanılmıyor"
    ttk.Label(
        app.icerik,
        text=(
            f"Geçen ay + bu ay + gelecek 3 ay  |  Firma: {firma}  |  "
            f"Dönem: {donem}  |  Referans: {ref.strftime('%d.%m.%Y')}  |  "
            "Kredi taksitinde Öde, KMH planında Aç / Öde, diğer kayıtlarda Aç"
        ),
        wraplength=1100,
        justify="left",
    ).pack(anchor="w", pady=(6, 4))

    filtre = ttk.Frame(app.icerik)
    filtre.pack(fill="x", pady=(0, 4))

    kaynak_var = tk.StringVar(value="Tümü")
    durum_var = tk.StringVar(value="Tümü")
    banka_var = tk.StringVar(value="")
    odenen_var = tk.BooleanVar(value=False)
    sadece_acik_var = tk.BooleanVar(value=True)
    sadece_gecik_var = tk.BooleanVar(value=False)
    min_tutar_var = tk.StringVar(value="")
    max_tutar_var = tk.StringVar(value="")

    ttk.Label(filtre, text="Tür:").pack(side="left")
    ttk.Combobox(
        filtre,
        textvariable=kaynak_var,
        values=("Tümü", "Banka kredisi", "Kredi kartı", "Çek / Senet", "KMH ay sonu planı"),
        state="readonly",
        width=18,
    ).pack(side="left", padx=3)
    ttk.Label(filtre, text="Durum:").pack(side="left", padx=(8, 0))
    ttk.Combobox(
        filtre,
        textvariable=durum_var,
        values=("Tümü", "Planlandı", "Yaklaşıyor", "Bugün", "Gecikmiş", "Kısmen ödendi", "Ödendi"),
        state="readonly",
        width=14,
    ).pack(side="left", padx=3)
    ttk.Label(filtre, text="Banka/Hesap:").pack(side="left", padx=(8, 0))
    ttk.Entry(filtre, textvariable=banka_var, width=12).pack(side="left", padx=3)
    ttk.Label(filtre, text="Tutar:").pack(side="left", padx=(8, 0))
    ttk.Entry(filtre, textvariable=min_tutar_var, width=8).pack(side="left", padx=2)
    ttk.Label(filtre, text="–").pack(side="left")
    ttk.Entry(filtre, textvariable=max_tutar_var, width=8).pack(side="left", padx=2)
    ttk.Checkbutton(filtre, text="Sadece açık", variable=sadece_acik_var).pack(side="left", padx=4)
    ttk.Checkbutton(filtre, text="Sadece gecikenler", variable=sadece_gecik_var).pack(
        side="left", padx=4
    )
    ttk.Checkbutton(filtre, text="Ödenenleri göster", variable=odenen_var).pack(side="left", padx=4)
    ttk.Button(filtre, text="Yenile", command=lambda: _yenile()).pack(side="left", padx=6)

    kpi_cerceve = ttk.Frame(app.icerik)
    kpi_cerceve.pack(fill="x")

    # 5 ay — masaüstünde yan yana; dar ekranda yatay kaydırma
    ay_dis = tk.Frame(app.icerik, bg=_BG)
    ay_dis.pack(fill="both", expand=True, pady=(4, 0))
    ay_canvas = tk.Canvas(ay_dis, bg=_BG, highlightthickness=0)
    ay_hsb = ttk.Scrollbar(ay_dis, orient="horizontal", command=ay_canvas.xview)
    ay_kap = tk.Frame(ay_canvas, bg=_BG)
    ay_win = ay_canvas.create_window((0, 0), window=ay_kap, anchor="nw")
    ay_canvas.configure(xscrollcommand=ay_hsb.set)

    def _ay_scrollregion(_e=None):
        ay_canvas.configure(scrollregion=ay_canvas.bbox("all"))

    def _ay_canvas_boyut(event):
        # Kartlar en az ~180px; dikey alanı doldur (iç liste kendi scroll'unu kullanır)
        min_w = max(event.width, 5 * 180)
        ay_canvas.itemconfigure(ay_win, width=min_w, height=max(1, event.height))
        _ay_scrollregion()

    ay_kap.bind("<Configure>", _ay_scrollregion)
    ay_canvas.bind("<Configure>", _ay_canvas_boyut)
    ay_canvas.pack(side="top", fill="both", expand=True)
    ay_hsb.pack(side="bottom", fill="x")

    gecmis_frm = ttk.LabelFrame(app.icerik, text="Ödeme Geçmişi (seçili dönemde ödenenler)")
    gecmis_frm.pack(fill="x", pady=(6, 0))

    from kredi_erisim_ui import KrediIslemCubugu, dinle, islem_calistir

    secim = _KrediSecimi()
    kapsam = {}
    cubuk = KrediIslemCubugu(app.icerik, secim, secim.kaynak, gecmis_fn=lambda: dict(kapsam),
                             sag_tik=False, cift_tik=False, enter=False,
                             bos_mesaj="Bir kredi taksidi satırına veya ay toplamına tıklayın.")
    cubuk.pack(side="bottom", fill="x", pady=(4, 0), before=ay_dis)
    secim.cubuk = cubuk
    app.icerik._kredi_secimi = secim

    def _kaynak_set():
        sec = kaynak_var.get()
        if sec == "Banka kredisi":
            return {KAYNAK_KREDI}
        if sec == "Kredi kartı":
            return {KAYNAK_KK}
        if sec == "Çek / Senet":
            return {KAYNAK_CEK}
        if sec == "KMH ay sonu planı":
            return {KAYNAK_KMH}
        return {KAYNAK_KREDI, KAYNAK_KK, KAYNAK_CEK, KAYNAK_KMH}

    def _durum_set():
        m = {
            "Planlandı": DURUM_PLANLANDI,
            "Yaklaşıyor": DURUM_YAKLASIYOR,
            "Bugün": DURUM_BUGUN,
            "Gecikmiş": DURUM_GECIKMIS,
            "Kısmen ödendi": DURUM_KISMI,
            "Ödendi": DURUM_ODENDI,
        }
        sec = durum_var.get()
        if sec == "Tümü":
            return None
        return {m[sec]} if sec in m else None

    def _odeme_ac(satir: dict):
        """Kaynak türüne göre ödeme / belge penceresi aç."""
        tip = satir.get("source_type") or ""
        sid = satir.get("source_id")

        if tip == KAYNAK_KREDI:
            islem_calistir(parent, "odeme", _kredi_kaynagi(satir), firma=cubuk.firma)
            return

        if tip == KAYNAK_KMH:
            try:
                hesap_id = int(satir["hesap_id"])
                if satir.get("_eylem") == "ode":
                    from kmh_odeme_ui import kmh_odeme_ac

                    kmh_odeme_ac(parent, hesap_id, _yenile, oneri_tutar=satir.get("kalan"))
                else:
                    from banka_hareket_araclar_ui import hesap_ekstresi_dialog

                    hesap_ekstresi_dialog(parent, hesap_id=hesap_id, hesap_turu="MEVDUAT_KMH",
                                          bitis=satir.get("rapor_tarihi"))
            except Exception as hata:
                messagebox.showerror("KMH", str(hata), parent=parent)
            return

        if tip == KAYNAK_KK:
            try:
                from kk_ekstre_ui import KkEkstreDetayDialog

                KkEkstreDetayDialog(parent, satir, yenile_cb=_yenile)
            except Exception as hata:
                messagebox.showerror("Kredi kartı ekstresi", str(hata))
            return

        if tip == KAYNAK_CEK:
            try:
                from database.cek_senet_service import CekSenetService
                from cek_senet_ui import EvrakDialog

                CekSenetService.schema_hazirla()
                detay = CekSenetService.getir(int(sid))
                if not detay:
                    messagebox.showinfo("Çek / Senet", "Evrak bulunamadı.")
                    return
                EvrakDialog(parent, mod="goruntule", evrak=detay)
            except Exception as hata:
                messagebox.showerror("Çek / Senet", str(hata))
            return

        messagebox.showinfo("Ödeme", "Bu kaynak için ödeme ekranı tanımlı değil.")

    izleme = {"imza": None, "gun": ref, "sorgu": False, "surum": 0,
              "firma": getattr(oturum, "company_id", None)}

    def _yenile(sessiz=False):
        if not ay_dis.winfo_exists():
            return
        izleme["surum"] += 1
        izleme["imza"] = _degisim_imzasi()
        izleme["gun"] = OdemeDurumuService.referans_tarih()
        kaydirmalar = [w._canvas.yview()[0] for w in ay_kap.winfo_children() if hasattr(w, "_canvas")]
        yatay = ay_canvas.xview()[0]
        secim.temizle()
        for w in kpi_cerceve.winfo_children():
            w.destroy()
        for w in ay_kap.winfo_children():
            w.destroy()
        for w in gecmis_frm.winfo_children():
            w.destroy()
        try:
            from decimal import Decimal, InvalidOperation

            def _parse_tutar(raw: str):
                t = (raw or "").strip().replace(".", "").replace(",", ".")
                if not t:
                    return None
                try:
                    return Decimal(t)
                except (InvalidOperation, ValueError):
                    return None

            rapor = OdemeDurumuService.bes_aylik_rapor(
                kaynaklar=_kaynak_set(),
                odenenleri_dahil=odenen_var.get(),
                sadece_acik=sadece_acik_var.get() and not odenen_var.get(),
                sadece_geciken=sadece_gecik_var.get(),
                durumlar=_durum_set(),
                banka=banka_var.get().strip() or None,
                min_tutar=_parse_tutar(min_tutar_var.get()),
                max_tutar=_parse_tutar(max_tutar_var.get()),
            )
        except Exception as hata:
            if sessiz:
                izleme["imza"] = None
                tk.Label(kpi_cerceve, text=f"Rapor yenilenemedi: {hata}. Yenile ile tekrar deneyin.",
                         bg=_BG, fg="#c0392b").pack(fill="x")
            else:
                messagebox.showerror("Hata", str(hata))
            return

        _kpi_serit(kpi_cerceve, rapor)
        for x in rapor.get("kmh_doviz") or []:
            tk.Label(
                kpi_cerceve,
                text=(f"Döviz KMH borcu: {x.get('hesap_adi') or ''} {_para(x.get('acik_borc'))[:-3]} "
                      f"{x.get('para_birimi')} (plan {_tarih(x.get('plan_tarihi'))}). TL toplamlarına eklenmez."),
                bg=_BG, fg="#8a5a00", font=("Segoe UI", 8), wraplength=1100, justify="left",
            ).pack(fill="x", pady=(0, 4))
        vadesiz = rapor.get("vadesiz_banka") or []
        if vadesiz:
            toplam_v = sum((Decimal(str(x.get("tutar") or 0)) for x in vadesiz), Decimal("0"))
            adlar = ", ".join(
                f"{x.get('hesap_adi') or x.get('hesap_id')} {_para(x.get('tutar'))}"
                for x in vadesiz
            )
            tk.Label(
                kpi_cerceve,
                text=(
                    f"Vadesiz banka borcu { _para(toplam_v) }: {adlar}. "
                    "Ay sütunlarına ve 5 ay yükümlülüğe eklenmez."
                ),
                bg=_BG,
                fg="#8a5a00",
                font=("Segoe UI", 8),
                wraplength=1100,
                justify="left",
            ).pack(fill="x", pady=(0, 4))
        planlar = rapor.get("gerceklesmemis_avans") or []
        if planlar:
            toplam_p = sum((Decimal(str(x.get("tutar") or 0)) for x in planlar), Decimal("0"))
            tk.Label(
                kpi_cerceve,
                text=(
                    f"Henüz gerçekleşmemiş nakit avans planı {_para(toplam_p)} "
                    f"({len(planlar)} taksit). Ay sütunlarına eklenmez."
                ),
                bg=_BG,
                fg="#8a5a00",
                font=("Segoe UI", 8),
                wraplength=1100,
                justify="left",
            ).pack(fill="x", pady=(0, 4))

        aylar = rapor.get("aylar") or []
        kapsam.clear()
        if aylar and aylar[0].get("yil"):
            kapsam.update(bas=_ay_kapsami(aylar[0])["bas"], bit=_ay_kapsami(aylar[-1])["bit"])
        for i, ay in enumerate(aylar):
            kart = _ay_karti(ay_kap, ay, odeme_ac_cb=_odeme_ac, sutun=i, secim=secim)
            if i < len(kaydirmalar):
                kart._canvas.after(80, lambda c=kart._canvas, y=kaydirmalar[i]: c.winfo_exists() and c.yview_moveto(y))
        ay_canvas.xview_moveto(yatay)
        onceki_secim = secim.anahtar
        secim.sec(secim.anahtar if secim.anahtar in secim.kaynaklar else None)

        # Ödeme Geçmişi yalnızca «Ödenenleri göster» açıkken
        if odenen_var.get():
            if not gecmis_frm.winfo_ismapped():
                gecmis_frm.pack(fill="x", pady=(6, 0))
            odenenler = []
            for ay in aylar:
                odenenler.extend(ay.get("odenen_satirlar") or [])
            odenenler.sort(key=lambda s: s.get("due_date") or date.min)
            tv = ttk.Treeview(
                gecmis_frm,
                columns=("tarih", "aciklama", "tur", "banka", "tutar", "belge"),
                show="headings",
                height=4,
            )
            for k, b, w in (
                ("tarih", "Tarih", 90),
                ("aciklama", "Açıklama", 260),
                ("tur", "Tür", 110),
                ("banka", "Banka", 120),
                ("tutar", "Tutar", 100),
                ("belge", "Belge", 110),
            ):
                tv.heading(k, text=b)
                tv.column(k, width=w)
            tv.pack(fill="x", padx=4, pady=4)
            if not odenenler:
                tv.insert("", "end", values=("—", "Bu dönemde ödenen kayıt yok", "", "", "", ""))
            else:
                for s in odenenler[:200]:
                    k = _kredi_kaynagi(s)
                    sabit = f"k{s.get('kredi_id')}_{s.get('source_id')}" if k is not None else None
                    iid = tv.insert(
                        "",
                        "end",
                        iid=sabit if sabit and not tv.exists(sabit) else None,
                        values=(
                            _tarih(s.get("due_date")),
                            s.get("aciklama") or "",
                            s.get("kaynak_etiket") or "",
                            s.get("banka_adi") or "",
                            _para(s.get("tl_tutar")),
                            s.get("belge_no") or "",
                        ),
                    )
                    if k is not None:
                        secim.kaynaklar[f"gecmis:{iid}"] = k
                if onceki_secim and onceki_secim.startswith("gecmis:") and onceki_secim in secim.kaynaklar:
                    tv.selection_set(onceki_secim.split(":", 1)[1])
                    secim.sec(onceki_secim)

                def _gecmis_sec(_e=None):
                    s_ = tv.selection()
                    if s_:
                        secim.sec(f"gecmis:{s_[0]}" if f"gecmis:{s_[0]}" in secim.kaynaklar else None)

                def _gecmis_ac(e=None):
                    if e is not None and getattr(e, "num", None) == 1:
                        iid_ = tv.identify_row(e.y)
                        if not iid_:
                            return
                        tv.selection_set(iid_)
                    _gecmis_sec()
                    if secim.selection():
                        cubuk.calistir("ayrinti")

                def _gecmis_menu(e):
                    iid_ = tv.identify_row(e.y)
                    if iid_ and f"gecmis:{iid_}" in secim.kaynaklar:
                        tv.selection_set(iid_)
                        return secim._menu(f"gecmis:{iid_}", e)

                tv.bind("<<TreeviewSelect>>", _gecmis_sec)
                tv.bind("<Double-1>", _gecmis_ac)
                tv.bind("<Return>", _gecmis_ac)
                tv.bind("<Button-3>", _gecmis_menu)
        else:
            gecmis_frm.pack_forget()

    _yenile()

    def _imza_geldi(sonuc):
        izleme["sorgu"] = False
        surum, imza = sonuc
        if surum == izleme["surum"] and imza and imza != izleme["imza"] and ay_dis.winfo_exists():
            _yenile(sessiz=True)

    def _yokla():
        """Başka ekran veya terminaldeki ödeme/KMH değişikliğinde raporu yeniler."""
        try:
            if not ay_dis.winfo_exists() or getattr(oturum, "company_id", None) != izleme["firma"]:
                return
            if ay_dis.winfo_ismapped() and not izleme["sorgu"]:
                if OdemeDurumuService.referans_tarih() != izleme["gun"]:
                    _yenile(sessiz=True)
                else:
                    from ui_bg import arka_planda

                    izleme["sorgu"] = True
                    surum = izleme["surum"]
                    arka_planda(ay_dis, lambda: (surum, _degisim_imzasi()), _imza_geldi,
                                lambda _e: izleme.update(sorgu=False))
            ay_dis.after(_YOKLAMA_MS, _yokla)
        except tk.TclError:
            pass

    ay_dis.after(_YOKLAMA_MS, _yokla)

    def _kredi_olayi(olay):
        _yenile()
        cubuk.mesaj(olay.get("mesaj") or "")

    dinle(ay_dis, _kredi_olayi, ad="odeme_durumu")
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: odeme_durumu_sayfasi_goster(app))
