"""Hızlı Satış ve Tahsilat — Aşama 8: çıktı / gün sonu / log (+ 5–7).

Sepet bellekte; Ödeme/Tamamla → tahsilat → HizliSatisService (tek transaction).
Başarıda fiş/A4/PDF diyalogu (yazıcı hatası satışı bozmaz).
F8 beklet / F9 çağır; İPTAL; GÜN SONU.
"""

from __future__ import annotations

import tkinter as tk
from decimal import Decimal
from tkinter import messagebox, simpledialog, ttk
from birim_hatasi_ui import birim_hatasi_goster

from database.access import AccessError, yetki_var
from database.cari_service import CariService
from database.hizli_satis_service import HizliSatisService, VARSAYILAN_DEPO, satis_deposu_adi
from database.session_manager import oturum
from database.stok_service import StokService
from hizli_satis_bekleyen_ui import HizliSatisBekleyenDialog
from hizli_satis_cikti_ui import a4_yazdir, basari_dialog_goster, fis_yazdir, pdf_kaydet
from hizli_satis_gun_sonu_ui import HizliSatisGunSonuDialog
from hizli_satis_iptal_ui import HizliSatisIptalIadeDialog
from hizli_satis_log import islem_yaz
from cari_arama_alani import CariAramaAlani
from hizli_satis_musteri import (
    IZIN_ACIK_HESAP,
    IZIN_IPTAL,
    FiyatDegisiklikGunlugu,
    acik_hesap_risk_degerlendir,
    cari_ozet_coz,
    cari_ozet_dict,
    fiyat_degistirme_izinli,
    fiyat_listesi_coz,
    iptal_iade_izinli,
    iskonto_degistirme_sonucu,
)
from hizli_satis_sepet import HizliSatisSepet, KDV_ORANLARI, VARSAYILAN_KDV
from hizli_satis_tahsilat_ui import HizliSatisTahsilatDialog
from hizli_satis_urun_panel_ui import HizliSatisUrunPanel
from stok_arama_alani import StokAramaAlani
from urun_sec_ui import UrunSecDialog

# Talimat renkleri: sarı / koyu gri; tamamla yeşil; iptal kırmızı; beklet turuncu
SARİ = "#F5C518"
KOYU_GRI = "#2B2F33"
ACIK_GRI = "#F3F4F6"
YESIL = "#2E7D32"
KIRMIZI = "#C62828"
TURUNCU = "#EF6C00"
BEYAZ = "#FFFFFF"


def _para(tutar) -> str:
    return f"{float(tutar):,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")


def _para_alani_metni(tutar) -> str:
    """Entry için TL'siz tutar metni (1.234,56)."""
    return f"{float(tutar):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _para_parse(metin: str) -> Decimal:
    """Türkçe tutar metnini Decimal'e çevirir (1.050,00 / 1050,5 / 1050)."""
    ham = (metin or "").strip().replace("TL", "").replace("tl", "").strip()
    if not ham:
        return Decimal("0")
    if "," in ham and "." in ham:
        ham = ham.replace(".", "").replace(",", ".")
    elif "," in ham:
        ham = ham.replace(",", ".")
    return Decimal(ham)


# Varsayılan görünüm: Ürün Adı en geniş; kod/sıra gizli (tooltip / sütun seçimi ile erişilir)
SEPET_SUTUNLARI = ("sıra", "kod", "ad", "miktar", "birim", "fiyat", "toplam", "isk", "kdv")
# Görünür sıra: Ürün Adı | Miktar | Birim | Birim Fiyat | Tutar
SEPET_GORUNUR = ("ad", "miktar", "birim", "fiyat", "toplam")


def _hedef_metni_coz(metin: str) -> Decimal | None:
    """Yeni Toplam girişi: boş/eksik → None (hesap yok); negatif / sayısal olmayan → ValueError."""
    ham = (metin or "").replace("TL", "").replace("tl", "").strip()
    if not ham or ham in ("-", "+") or ham[-1] in ",.":
        return None
    if ham.startswith("-"):
        raise ValueError("Yeni toplam negatif olamaz.")
    try:
        deger = _para_parse(ham)
    except Exception as exc:
        raise ValueError("Yeni toplam sayısal bir tutar olmalıdır.") from exc
    if not deger.is_finite():
        raise ValueError("Yeni toplam sayısal bir tutar olmalıdır.")
    return deger.quantize(Decimal("0.01"))


def _fiyat_metni(tutar) -> str:
    """Birim fiyat (en çok 4 ondalık, en az 2) — 1.234,5678 / 12,50."""
    d = Decimal(str(tutar)).quantize(Decimal("0.0001"))
    metin = f"{d:,.4f}".replace(",", "X").replace(".", ",").replace("X", ".")
    tam, _, kesir = metin.partition(",")
    kesir = kesir.rstrip("0")
    return f"{tam},{kesir.ljust(2, '0')}"


def _miktar_goster(miktar: Decimal) -> str:
    d = Decimal(str(miktar))
    if d == d.to_integral_value():
        return str(int(d))
    metin = format(d, "f").rstrip("0").rstrip(".")
    return metin or "0"


def _dialog_hucre_altina(
    dialog: tk.Toplevel,
    tree: ttk.Treeview,
    *,
    item: str | None = None,
    column: str = "miktar",
    event=None,
    gap: int = 4,
    width: int | None = None,
    height: int | None = None,
    konum: str = "alt",
) -> None:
    """Diyaloğu treeview hücresinin yanında (`yan`) veya altında (`alt`) yerleştirir.

    Sağda/altta yer yoksa sola veya yukarıya kaydırır; tamamı ekranda kalır.
    """
    try:
        dialog.update_idletasks()
        w = width or dialog.winfo_reqwidth() or dialog.winfo_width()
        h = height or dialog.winfo_reqheight() or dialog.winfo_height()
        if w < 2:
            w = 280
        if h < 2:
            h = 120

        x = y = None
        hedef = item
        if event is not None and not hedef:
            try:
                hedef = tree.identify_row(event.y)
            except tk.TclError:
                hedef = None
        if not hedef:
            secim = tree.selection()
            hedef = secim[0] if secim else None

        box = None
        if hedef:
            try:
                box = tree.bbox(hedef, column)
            except tk.TclError:
                box = None
            if not box and event is not None:
                try:
                    col_id = tree.identify_column(event.x)
                    if col_id:
                        box = tree.bbox(hedef, col_id)
                except tk.TclError:
                    box = None

        sw = dialog.winfo_screenwidth()
        sh = dialog.winfo_screenheight()
        if box:
            bx, by, bw, bh = box
            tx, ty = tree.winfo_rootx(), tree.winfo_rooty()
            if (konum or "alt").lower().startswith("yan"):
                # Önce hücrenin sağı
                x = tx + bx + bw + gap
                y = ty + by
                if x + w > sw:
                    x = tx + bx - w - gap  # sola
                if y + h > sh:
                    y = ty + by + bh - h  # yukarı hizala
                if y < 0:
                    y = ty + by + bh + gap  # alta düş
            else:
                x = tx + bx
                y = ty + by + bh + gap
                if y + h > sh:
                    y = ty + by - h - gap  # üste
                if x + w > sw:
                    x = sw - w
        else:
            parent = dialog.master
            try:
                pw = max(parent.winfo_width(), 1)
                ph = max(parent.winfo_height(), 1)
                x = parent.winfo_rootx() + (pw - w) // 2
                y = parent.winfo_rooty() + (ph - h) // 2
            except tk.TclError:
                x = y = None

        if x is None or y is None:
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2)
        else:
            x = min(max(0, int(x)), max(0, sw - w))
            y = min(max(0, int(y)), max(0, sh - h))

        dialog.geometry(f"{w}x{h}+{x}+{y}")
    except tk.TclError:
        pass

def _uyari_sesi() -> None:
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        try:
            import winsound

            winsound.Beep(880, 180)
        except Exception:
            pass


def _yetki_hizli_satis(parent) -> bool:
    """Aşama 1/2: mevcut satış görüntüleme/düzenleme yetkisini yeniden kullan."""
    if oturum.role_kod == "YONETICI":
        return True
    if yetki_var("satis_duzenleme", "satis_goruntuleme", "goruntuleme"):
        return True
    messagebox.showwarning(
        "Yetki",
        "Hızlı Satış ekranına erişim için satış yetkisi gerekir.",
        parent=parent,
    )
    return False


def hizli_satis_goster(app) -> None:
    """Ana menü → HIZLI SATIŞ: içerik özeti + geniş POS penceresi."""
    if not _yetki_hizli_satis(app):
        app.sayfa_goster("giris")
        return

    for anahtar, dugme in app.menu_dugmeleri.items():
        dugme.configure(
            style="SeciliMenu.TButton" if anahtar == "hizli_satis" else "Menu.TButton"
        )

    app._icerigi_temizle()
    ttk.Label(app.icerik, text="HIZLI SATIŞ", style="Baslik.TLabel").pack(anchor="w")
    ttk.Label(
        app.icerik,
            text=(
            "Tahsilat, beklet, iptal/iade, fiş/PDF ve gün sonu (Aşama 8). "
            "Klasik «Hızlı Satış Faturası»ndan ayrıdır."
        ),
    ).pack(anchor="w", pady=(8, 12))
    ttk.Button(
        app.icerik,
        text="Hızlı Satış Ekranını Aç",
        style="AltMenu.TButton",
        command=lambda: _pencere_ac(app),
    ).pack(anchor="w")

    _pencere_ac(app)


def _pencere_ac(app) -> None:
    mevcut = getattr(app, "_hizli_satis_pencere", None)
    if mevcut is not None:
        try:
            if mevcut.winfo_exists():
                mevcut.lift()
                mevcut.focus_force()
                return
        except tk.TclError:
            pass
    app._hizli_satis_pencere = HizliSatisPencere(app)


class HizliSatisStokArama(StokAramaAlani):
    """Kasada Enter en iyi eşleşmeyi sepete atsın diye ilk sonuç seçili gelir."""

    ILK_SONUC_SECILI = True
    POPUP_GENISLIK = 820

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        from konsinye_kaynak_ui import DAGILIM_KOLONLARI

        self.KOLONLAR = (("kod", "Stok Kodu", 110, False), ("ad", "Stok Adı", 280, True),
                         ("birim", "Birim", 60, False),
                         *((c, b, g, False) for c, b, g in DAGILIM_KOLONLARI))
        self._depo = satis_deposu_adi()

    def _sorgu(self, metin):
        from konsinye_kaynak_ui import dagilim_hucreleri

        kayitlar = super()._sorgu(metin)
        d = dagilim_hucreleri([k.id for k in kayitlar], self._depo) if kayitlar else {}
        for k in kayitlar:
            k._kaynak_dagilimi = d.get(int(k.id)) or {}
        return kayitlar

    def _satir(self, kayit):
        d = getattr(kayit, "_kaynak_dagilimi", {}) or {}
        return super()._satir(kayit) + tuple(
            d.get(c, "—") for c in ("kendi_stok", "alinan_konsinye", "toplam_fiziksel"))


class HizliSatisPencere(tk.Toplevel):
    """5 bölgeli Hızlı Satış; Aşama 5: tahsilat + fatura kaydı."""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("HIZLI SATIŞ")
        self.configure(bg=KOYU_GRI)
        self.geometry("1280x760")
        try:
            self.state("zoomed")
        except tk.TclError:
            try:
                self.attributes("-zoomed", True)
            except tk.TclError:
                pass
        self.minsize(1100, 650)
        self.transient(parent)
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)

        self.sepet_model = HizliSatisSepet()
        self.secili_cari: dict | None = None
        self.odeme_niyeti: str | None = None  # NAKİT / AÇIK HESAP / KK…
        self.fiyat_gunlugu = FiyatDegisiklikGunlugu()
        self._kayit_devam = False
        self._son_fatura_id: int | None = None
        self._arama_kaynak = "barkod"  # barkod | urun_ara — son kullanılan arama alanı
        self._stil_ayarla()
        self._iskelet_kur()
        self._kisayollar_bagla()
        self._varsayilan_musteri_yukle()
        self.protocol("WM_DELETE_WINDOW", self._kapat)
        self.bind("<Escape>", lambda _e: self._kapat())

    def _stil_ayarla(self) -> None:
        stil = ttk.Style(self)
        stil.configure(
            "HsBaslik.TLabel",
            font=("Segoe UI", 14, "bold"),
            foreground=SARİ,
            background=KOYU_GRI,
        )
        stil.configure("HsBolum.TLabelframe", background=ACIK_GRI)
        stil.configure(
            "HsBolum.TLabelframe.Label",
            font=("Segoe UI", 10, "bold"),
            foreground=KOYU_GRI,
        )
        stil.configure("HsPlaceholder.TLabel", foreground="#6B7280", background=ACIK_GRI)
        stil.configure(
            "HsDurum.TLabel",
            foreground=KOYU_GRI,
            background=ACIK_GRI,
            font=("Segoe UI", 9),
        )
        stil.configure(
            "HsTamamla.TButton",
            font=("Segoe UI", 11, "bold"),
            foreground=BEYAZ,
            background=YESIL,
            padding=(16, 12),
        )
        stil.map("HsTamamla.TButton", background=[("active", "#1B5E20"), ("!disabled", YESIL)])
        stil.configure(
            "HsIptal.TButton",
            font=("Segoe UI", 10, "bold"),
            foreground=BEYAZ,
            background=KIRMIZI,
            padding=(12, 10),
        )
        stil.map("HsIptal.TButton", background=[("active", "#8E0000"), ("!disabled", KIRMIZI)])
        stil.configure(
            "HsBeklet.TButton",
            font=("Segoe UI", 10, "bold"),
            foreground=BEYAZ,
            background=TURUNCU,
            padding=(12, 10),
        )
        stil.map("HsBeklet.TButton", background=[("active", "#E65100"), ("!disabled", TURUNCU)])

    def _iskelet_kur(self) -> None:
        kok = tk.Frame(self, bg=KOYU_GRI, padx=8, pady=8)
        kok.pack(fill="both", expand=True)
        kok.rowconfigure(1, weight=1)
        kok.columnconfigure(0, weight=1)

        # —— Üst: barkod + arama + müşteri ——
        ust = tk.LabelFrame(
            kok,
            text=" Barkod / Arama / Müşteri ",
            bg=ACIK_GRI,
            fg=KOYU_GRI,
            font=("Segoe UI", 10, "bold"),
            padx=8,
            pady=8,
        )
        ust.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ust.columnconfigure(1, weight=1)
        ust.columnconfigure(3, weight=1)

        tk.Label(ust, text="Barkod", bg=ACIK_GRI, fg=KOYU_GRI).grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        self.barkod_entry = ttk.Entry(ust, width=28)
        self.barkod_entry.grid(row=0, column=1, sticky="ew", padx=(0, 12))
        self.barkod_entry.bind("<Return>", self._barkod_okut)
        self.barkod_entry.bind("<FocusIn>", lambda _e: self._arama_kaynak_ayarla("barkod"))

        from belge_kullanici_ui import aktif_kullanici_adi

        tk.Label(ust, text="Kasiyer / İşlemi Yapan", bg=ACIK_GRI, fg=KOYU_GRI).grid(
            row=1, column=0, sticky="w", padx=(0, 6), pady=(6, 0)
        )
        self.kasiyer_label = tk.Label(
            ust,
            text=aktif_kullanici_adi(),
            bg=ACIK_GRI,
            fg=KOYU_GRI,
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        )
        self.kasiyer_label.grid(row=1, column=1, sticky="w", pady=(6, 0))

        def _hs_dirty():
            if self.sepet_model.satirlar:
                return "unsaved"
            return "empty"

        def _hs_meta():
            return ("hizli_satis", getattr(self, "_son_fatura_id", None))

        def _hs_yenile(_yeni=None):
            try:
                from belge_kullanici_ui import aktif_kullanici_adi as _ad

                self.kasiyer_label.configure(text=_ad())
            except Exception:
                pass
            # Yetkileri yeniden uygula
            try:
                from database.access import maliyet_izinli

                _ = maliyet_izinli()
            except Exception:
                pass
            parent = self.master
            while parent and not hasattr(parent, "_oturum_cubugunu_guncelle"):
                parent = getattr(parent, "master", None)
            if parent and hasattr(parent, "_oturum_cubugunu_guncelle"):
                try:
                    parent._oturum_cubugunu_guncelle()
                except Exception:
                    pass

        try:
            from kullanici_degistir_ui import aktif_kullanici_cubugu
            from database.session_manager import oturum as _oturum

            cubuk = aktif_kullanici_cubugu(
                ust,
                active_screen="HIZLI_SATIS",
                get_document_meta=_hs_meta,
                dirty_check=_hs_dirty,
                on_changed=_hs_yenile,
                bg=ACIK_GRI,
            )
            cubuk["cerceve"].grid(row=1, column=2, columnspan=2, sticky="w", padx=(12, 0), pady=(6, 0))
            self._aktif_kullanici_cubugu = cubuk
            _oturum.on_user_changed(lambda o, n: _hs_yenile(n))
        except Exception:
            pass

        tk.Label(ust, text="Ürün Ara", bg=ACIK_GRI, fg=KOYU_GRI).grid(
            row=0, column=2, sticky="w", padx=(0, 6)
        )
        self.arama_entry = ttk.Entry(ust, width=28)
        self.arama_entry.grid(row=0, column=3, sticky="ew", padx=(0, 8))
        self._urun_arama = HizliSatisStokArama(
            self,
            self.arama_entry,
            on_secim=self._stok_karti_secildi,
            secili_ad=lambda: "",
        )
        self.arama_entry.bind("<Return>", self._urun_arama_enter)
        self.arama_entry.bind("<KP_Enter>", self._urun_arama_enter)
        self.arama_entry.bind("<FocusIn>", lambda _e: self._arama_kaynak_ayarla("urun_ara"))
        ttk.Button(ust, text="Ara (F1)", command=self._manuel_arama_ac).grid(
            row=0, column=4, padx=(0, 12)
        )

        tk.Label(ust, text="Müşteri", bg=ACIK_GRI, fg=KOYU_GRI).grid(
            row=0, column=5, sticky="w", padx=(0, 6)
        )
        self.musteri_entry = ttk.Entry(ust, width=28)
        self.musteri_entry.grid(row=0, column=6, sticky="ew")
        # Başlangıç metni ayardan gelir (_varsayilan_musteri_yukle); boş olabilir.
        self._musteri_arama = CariAramaAlani(
            self,
            self.musteri_entry,
            cari_turu="EVRAK",
            on_secim=self._musteri_aramadan_secildi,
            on_temizle=lambda: None,
            secili_ad=self._musteri_gorunen_metin,
            kayit_adi="Cari",
        )
        self.musteri_entry.bind(
            "<FocusIn>", lambda _e: self.musteri_entry.selection_range(0, "end"), add="+"
        )
        self.musteri_entry.bind(
            "<FocusOut>", lambda _e: self.after(250, self._musteri_metin_geri_yukle), add="+"
        )
        ttk.Button(ust, text="Seç (F2)", command=self._musteri_sec_ac).grid(
            row=0, column=7, padx=(6, 0)
        )
        ust.columnconfigure(6, weight=1)

        # Satır 1 sağ: AD BAKİYE (B/A) · valör | fiyat listesi
        musteri_alt = tk.Frame(ust, bg=ACIK_GRI)
        musteri_alt.grid(row=1, column=5, columnspan=3, sticky="ew", pady=(6, 0))
        musteri_alt.columnconfigure(0, weight=1)
        self.bakiye_lbl = tk.Label(
            musteri_alt, text="", bg=ACIK_GRI, fg=KOYU_GRI, font=("Segoe UI", 9, "bold"), anchor="w"
        )
        self.bakiye_lbl.pack(side="left")
        self._musteri_arama.bakiye_label = self.bakiye_lbl
        self.valor_lbl = tk.Label(
            musteri_alt, text="", bg=ACIK_GRI, fg=KOYU_GRI, font=("Segoe UI", 9), anchor="w"
        )
        self.valor_lbl.pack(side="left", padx=(10, 0))
        self._bakiye_seq = 0

        self.fiyat_grup_lbl = ttk.Label(
            musteri_alt,
            text="Fiyat: SATIŞ FİYATI 1",
            style="HsDurum.TLabel",
        )
        self.fiyat_grup_lbl.pack(side="right", padx=(8, 0))

        # Durum satırı ayrı — kasiyer / bakiye ile üst üste binmesin
        self.durum_lbl = ttk.Label(
            ust,
            text=(
                "Barkod okutun, grup seçin veya ürün / müşteri adından 2 harf yazın. "
                "F1: ara · F2: müşteri."
            ),
            style="HsDurum.TLabel",
        )
        self.durum_lbl.grid(row=2, column=0, columnspan=8, sticky="ew", pady=(4, 0))

        # —— Orta: kesin %60 ürün (grup+kart) | %40 sepet — sürüklenebilir bölücü YOK
        # Dış oran Configure ile zorlanır; eski %45/%55 veya minsize kaymaları uygulanmaz.
        orta = tk.Frame(kok, bg=KOYU_GRI)
        orta.grid(row=1, column=0, sticky="nsew")
        orta.rowconfigure(0, weight=1)
        self._orta_frame = orta
        self._ORTA_SOL_ORAN = 0.60
        self._ORTA_SEPET_ORAN = 0.40
        self._orta_pad_x = 6
        self._grup_genislik = 260  # soldaki %60 içindeki grup şeridi (kart kalanı alır)

        sol_blok = tk.Frame(orta, bg=KOYU_GRI)
        sol_blok.rowconfigure(0, weight=1)
        sol_blok.columnconfigure(0, weight=0, minsize=self._grup_genislik)
        sol_blok.columnconfigure(1, weight=1)
        self._sol_blok = sol_blok

        sol = tk.LabelFrame(
            sol_blok,
            text=" Ürün Grupları ",
            bg=ACIK_GRI,
            fg=KOYU_GRI,
            font=("Segoe UI", 10, "bold"),
            padx=6,
            pady=6,
        )
        sol.grid(row=0, column=0, sticky="nsew")
        sash = tk.Frame(sol_blok, width=6, bg=KOYU_GRI, cursor="sb_h_double_arrow")
        sash.grid(row=0, column=1, sticky="ns")
        sol_blok.columnconfigure(1, weight=0)
        sol_blok.columnconfigure(2, weight=1)

        def _sash_basla(event, blok=sol_blok):
            self._sash_x = event.x_root
            self._sash_w = int(self._grup_genislik)

        def _sash_surukle(event, blok=sol_blok):
            w = max(180, min(520, int(self._sash_w) + int(event.x_root) - int(self._sash_x)))
            self._grup_genislik = w
            blok.columnconfigure(0, minsize=w)

        sash.bind("<ButtonPress-1>", _sash_basla)
        sash.bind("<B1-Motion>", _sash_surukle)

        merkez = tk.LabelFrame(
            sol_blok,
            text=" Ürün Kartları ",
            bg=ACIK_GRI,
            fg=KOYU_GRI,
            font=("Segoe UI", 10, "bold"),
            padx=6,
            pady=6,
        )
        merkez.grid(row=0, column=2, sticky="nsew", padx=(self._orta_pad_x, 0))

        sag = tk.LabelFrame(
            orta,
            text=" Sepet ",
            bg=ACIK_GRI,
            fg=KOYU_GRI,
            font=("Segoe UI", 10, "bold"),
            padx=6,
            pady=6,
        )
        sag.rowconfigure(0, weight=1)
        sag.columnconfigure(0, weight=1)
        self._sag_pane = sag

        # place ile kesin piksel oranı — widget reqwidth sepeti şişiremez
        orta.bind("<Configure>", self._orta_oran_configure, add="+")
        self.after(80, self._orta_oran_uygula)
        self.after(250, self._orta_oran_uygula)

        self.urun_panel = HizliSatisUrunPanel(
            sol,
            merkez,
            on_urun_sec=self._karttan_sepete,
            bg=ACIK_GRI,
            parent_for_dialog=self,
        )

        sutunlar = SEPET_SUTUNLARI
        stil = ttk.Style(self)
        # vista/xpnative Treeview etiket arka planını boyamaz; clam gerekir (fatura teması gibi)
        try:
            if "clam" in stil.theme_names() and stil.theme_use() != "clam":
                stil.theme_use("clam")
        except tk.TclError:
            pass
        stil.configure(
            "HsSepet.Treeview",
            font=("Segoe UI", 12, "bold"),
            rowheight=38,
            fieldbackground=ACIK_GRI,
            background=ACIK_GRI,
            foreground=KOYU_GRI,
        )
        stil.configure(
            "HsSepet.Treeview.Heading",
            font=("Segoe UI", 10, "bold"),
            foreground=KOYU_GRI,
            background="#E5E7EB",
        )
        stil.map(
            "HsSepet.Treeview",
            background=[("selected", SARİ)],
            foreground=[("selected", KOYU_GRI)],
        )
        self.sepet = ttk.Treeview(
            sag,
            columns=sutunlar,
            displaycolumns=SEPET_GORUNUR,
            show="headings",
            height=12,
            selectmode="browse",
            style="HsSepet.Treeview",
        )
        basliklar = {
            "sıra": "Sıra",
            "kod": "Kod",
            "ad": "Ürün Adı",
            "miktar": "Miktar",
            "birim": "Birim",
            "fiyat": "Birim Fiyat",
            "isk": "İsk %",
            "kdv": "KDV %",
            "toplam": "Tutar",
        }
        # Kompakt sabitler; Birim Fiyat + Tutar başlık/rakam sığsın; kalan → Ürün Adı
        self._sepet_sabit_w = {"miktar": 58, "birim": 48, "fiyat": 96, "toplam": 90}
        self._sepet_min_w = {
            "ad": 72,
            "miktar": 48,
            "birim": 40,
            "fiyat": 88,
            "toplam": 82,
            "isk": 40,
            "kdv": 40,
            "sıra": 28,
            "kod": 48,
        }
        hiza = {
            "ad": "w",
            "miktar": "e",
            "birim": "center",
            "fiyat": "e",
            "isk": "e",
            "kdv": "e",
            "toplam": "e",
            "sıra": "center",
            "kod": "w",
        }
        for c in sutunlar:
            self.sepet.heading(c, text=basliklar[c])
            # Gizli sütunlar 0 — Treeview yatay taşmasını (Tutar kesilmesini) önler
            if c in SEPET_GORUNUR:
                w0 = self._sepet_sabit_w.get(c, 100)
                mw0 = self._sepet_min_w.get(c, 40)
            else:
                w0, mw0 = 0, 0
            self.sepet.column(
                c,
                width=w0,
                minwidth=mw0,
                anchor=hiza.get(c, "center"),
                stretch=False,
            )
        dikey = ttk.Scrollbar(sag, orient="vertical", command=self.sepet.yview)
        self._sepet_sb = dikey
        self.sepet.configure(yscrollcommand=dikey.set)
        self.sepet.grid(row=0, column=0, sticky="nsew")
        dikey.grid(row=0, column=1, sticky="ns")
        self.sepet.bind("<Delete>", self._satir_sil)
        self.sepet.bind("<Double-1>", self._sepet_cift_tik)
        self.sepet.bind("<Button-1>", self._sepet_tik, add="+")
        self.sepet.bind("<Button-3>", self._sepet_sag_tik)
        self.sepet.bind("<Left>", lambda _e: self._sepet_sutun_kaydir(-1))
        self.sepet.bind("<Right>", lambda _e: self._sepet_sutun_kaydir(1))
        self.sepet.bind("<Return>", self._sepet_enter)
        self.sepet.bind("<Configure>", self._sepet_sutun_yeniden, add="+")
        self.sepet.bind("<Motion>", self._sepet_tooltip_hareket, add="+")
        self.sepet.bind("<Leave>", self._sepet_tooltip_kapat, add="+")
        self.sepet.bind("<<TreeviewSelect>>", self._sepet_stok_secim_renk, add="+")
        try:
            from database.satis_stok_renk import RENK_UYARI_BG, RENK_UYARI_FG, TAG_YETERSIZ

            self.sepet.tag_configure(
                TAG_YETERSIZ, background=RENK_UYARI_BG, foreground=RENK_UYARI_FG
            )
        except Exception:
            pass
        self._sepet_basliklar = dict(basliklar)
        self._sepet_odak_sutun: str | None = None
        self._sepet_ad_tam: dict[str, str] = {}
        self._sepet_tip = None
        self.after(120, self._sepet_sutun_yeniden)
        self.after(200, self._satis_stok_renk_poll_baslat)

        dugmeler = tk.Frame(sag, bg=ACIK_GRI)
        dugmeler.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        for metin, cmd, padx in (
            ("−", lambda: self._miktar_delta(-1), 1),
            ("+", lambda: self._miktar_delta(1), 1),
            ("Sil (Del)", self._satir_sil, 4),
            ("Fiyat", self._fiyat_dialog, 2),
            ("Birim", self._birim_sec, 2),
            ("İsk %", self._iskonto_dialog, 2),
            ("KDV %", self._kdv_dialog, 2),
        ):
            ttk.Button(dugmeler, text=metin, width=3 if metin in ("−", "+") else None, command=cmd).pack(
                side="left", padx=padx
            )
        ttk.Button(dugmeler, text="Kaynak Seç", command=self._kaynak_sec).pack(side="left", padx=2)
        self._kaynak_lbl = tk.Label(dugmeler, text="", bg=ACIK_GRI, fg=KOYU_GRI, font=("Segoe UI", 8), anchor="w")
        self._kaynak_lbl.pack(side="left", padx=4, fill="x", expand=True)
        self.sepet.bind("<<TreeviewSelect>>", lambda _e: self._kaynak_bilgisi(), add="+")

        self.ozet_lbl = tk.Label(
            sag,
            text="Ara: 0,00  |  İsk: 0,00  |  KDV: 0,00",
            bg=ACIK_GRI,
            fg="#555555",
            font=("Segoe UI", 10, "bold"),
            anchor="e",
        )
        self.ozet_lbl.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(2, 0))

        # GENEL TOPLAM + Yeni toplam — sığmazsa alt satıra (sepet paneli içi)
        toplam_blok = tk.Frame(sag, bg=ACIK_GRI)
        toplam_blok.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(1, 0))
        toplam_blok.columnconfigure(0, weight=1)
        self._toplam_blok = toplam_blok

        self.toplam_lbl = tk.Label(
            toplam_blok,
            text="GENEL TOPLAM  0,00 TL",
            bg=ACIK_GRI,
            fg=KOYU_GRI,
            font=("Segoe UI", 18, "bold"),
            anchor="e",
        )
        self.toplam_lbl.grid(row=0, column=0, sticky="e")

        self._hedef_satir = tk.Frame(toplam_blok, bg=ACIK_GRI)
        self._hedef_satir.grid(row=0, column=1, sticky="e", padx=(8, 0))
        self._hedef_toplam_duzenleniyor = False
        tk.Label(
            self._hedef_satir,
            text="Yeni toplam:",
            bg=ACIK_GRI,
            fg="#555555",
            font=("Segoe UI", 10, "bold"),
        ).pack(side="left", padx=(0, 4))
        self.hedef_toplam_var = tk.StringVar(value="0,00")
        self.hedef_toplam_entry = ttk.Entry(
            self._hedef_satir,
            textvariable=self.hedef_toplam_var,
            width=10,
            justify="right",
            font=("Segoe UI", 12, "bold"),
        )
        self.hedef_toplam_entry.pack(side="left")
        self.hedef_toplam_entry.bind("<Return>", self._hedef_toplam_uygula)
        self.hedef_toplam_entry.bind("<FocusIn>", self._hedef_toplam_odak)
        self.hedef_toplam_entry.bind("<FocusOut>", self._hedef_toplam_odak_cikti)
        self._hedef_canli_is = None
        self.hedef_toplam_var.trace_add("write", self._hedef_toplam_yazildi)
        ttk.Button(
            self._hedef_satir,
            text="Uygula",
            width=7,
            command=self._hedef_toplam_uygula,
        ).pack(side="left", padx=(4, 0))
        toplam_blok.bind("<Configure>", self._toplam_alan_yerles, add="+")

        self.duzeltme_lbl = tk.Label(
            sag, text="", bg=ACIK_GRI, fg="#6B7280", font=("Segoe UI", 9), anchor="e"
        )
        self.duzeltme_lbl.grid(row=4, column=0, columnspan=2, sticky="ew")
        self.odenecek_lbl = tk.Label(
            sag, text="", bg=ACIK_GRI, fg="#1F4E79", font=("Segoe UI", 10, "bold"), anchor="e"
        )
        self.odenecek_lbl.grid(row=5, column=0, columnspan=2, sticky="ew")
        self._ek_fon_bedeli = {"tutar": Decimal("0"), "kdv": Decimal("0"), "fonlar": [], "eksik_ayar": ""}

        # —— Alt: beklet / çağır / iptal / gün sonu / tahsilat / tamamla ——
        alt = tk.Frame(kok, bg=KOYU_GRI, pady=6)
        alt.grid(row=2, column=0, sticky="ew")
        for i in range(7):
            alt.columnconfigure(i, weight=1)

        self.btn_beklet = tk.Button(
            alt,
            text="BEKLET (F8)",
            bg=TURUNCU,
            fg=BEYAZ,
            activebackground="#E65100",
            activeforeground=BEYAZ,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=8,
            pady=12,
            command=self._beklet,
        )
        self.btn_beklet.grid(row=0, column=0, sticky="ew", padx=2)

        self.btn_cagir = tk.Button(
            alt,
            text="ÇAĞIR (F9)",
            bg="#FB8C00",
            fg=BEYAZ,
            activebackground="#EF6C00",
            activeforeground=BEYAZ,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=8,
            pady=12,
            command=self._geri_cagir_ac,
        )
        self.btn_cagir.grid(row=0, column=1, sticky="ew", padx=2)

        self.btn_iptal = tk.Button(
            alt,
            text="İPTAL",
            bg=KIRMIZI,
            fg=BEYAZ,
            activebackground="#8E0000",
            activeforeground=BEYAZ,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=8,
            pady=12,
            command=self._iptal_aksiyon,
        )
        self.btn_iptal.grid(row=0, column=2, sticky="ew", padx=2)

        self.btn_gun_sonu = tk.Button(
            alt,
            text="GÜN SONU",
            bg="#455A64",
            fg=BEYAZ,
            activebackground="#37474F",
            activeforeground=BEYAZ,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=8,
            pady=12,
            command=self._gun_sonu_ac,
        )
        self.btn_gun_sonu.grid(row=0, column=3, sticky="ew", padx=2)

        self.btn_odeme = tk.Button(
            alt,
            text="ÖDEME AL (F10)",
            bg=KOYU_GRI,
            fg=SARİ,
            activebackground="#1a1d20",
            activeforeground=SARİ,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            highlightbackground=SARİ,
            highlightthickness=2,
            padx=8,
            pady=12,
            command=self._odeme_al,
        )
        self.btn_odeme.grid(row=0, column=4, sticky="ew", padx=2)

        self.btn_tamamla = tk.Button(
            alt,
            text="SATIŞI TAMAMLA (F12)",
            bg=YESIL,
            fg=BEYAZ,
            activebackground="#1B5E20",
            activeforeground=BEYAZ,
            font=("Segoe UI", 11, "bold"),
            relief="flat",
            padx=8,
            pady=12,
            command=self._odeme_al,
        )
        self.btn_tamamla.grid(row=0, column=5, columnspan=2, sticky="ew", padx=2)

        alt2 = tk.Frame(kok, bg=KOYU_GRI)
        alt2.grid(row=3, column=0, sticky="ew", pady=(0, 2))
        tk.Button(
            alt2,
            text="Son fişi yazdır",
            bg="#546E7A",
            fg=BEYAZ,
            activebackground="#455A64",
            activeforeground=BEYAZ,
            font=("Segoe UI", 9),
            relief="flat",
            padx=8,
            pady=4,
            command=self._son_fisi_yazdir,
        ).pack(side="left", padx=2)
        tk.Button(
            alt2,
            text="Son A4",
            bg="#546E7A",
            fg=BEYAZ,
            relief="flat",
            padx=8,
            pady=4,
            command=self._son_a4_yazdir,
        ).pack(side="left", padx=2)
        tk.Button(
            alt2,
            text="Son PDF",
            bg="#546E7A",
            fg=BEYAZ,
            relief="flat",
            padx=8,
            pady=4,
            command=self._son_pdf_kaydet,
        ).pack(side="left", padx=2)

        self._kisayol_lbl = tk.Label(
            kok,
            text=(
                "Esc: kapat · F1: ara · F2: müşteri · F8: beklet · F9: çağır · F10/F12: ödeme · "
                "Sepette ←/→ hücre · Fiyat hücresi F10/sağ tık: fiyat listesi · "
                "Ürün hücresi F10/sağ tık: stok hareketleri · Birim hücresi çift tık: birim"
            ),
            bg=KOYU_GRI,
            fg=SARİ,
            font=("Segoe UI", 9),
            wraplength=1200,
            justify="left",
            anchor="w",
        )
        self._kisayol_lbl.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        kok.bind(
            "<Configure>",
            lambda e: self._kisayol_lbl.configure(wraplength=max(400, int(e.width) - 24))
            if e.widget is kok
            else None,
            add="+",
        )

        self.after(100, lambda: self.barkod_entry.focus_set())
        # Kart ızgarası gerçek panel genişliğiyle yeniden dizilsin
        self.after(200, lambda: getattr(self, "urun_panel", None) and self.urun_panel.kartlari_yenile())
        self.after(500, lambda: getattr(self, "urun_panel", None) and self.urun_panel.kartlari_yenile())
        self.after(150, self._sepet_sutun_yeniden)
        sag.bind("<Configure>", lambda _e: self.after_idle(self._sepet_sutun_yeniden), add="+")

    def _kisayollar_bagla(self) -> None:
        self.bind("<F1>", lambda _e: self._manuel_arama_ac())
        self.bind("<F2>", lambda _e: self._musteri_sec_ac())
        self.bind("<F7>", lambda _e: self._satir_sil())
        self.bind("<F8>", lambda _e: self._beklet())
        self.bind("<F9>", lambda _e: self._geri_cagir_ac())
        self.bind("<F10>", self._f10_tusu)
        self.bind("<F12>", lambda _e: self._odeme_al())
        # Ürün / müşteri kutusuna yazarken Delete, + ve − metni düzenler; sepete dokunmaz
        self.bind("<Delete>", lambda e: None if self._arama_alaninda() else self._satir_sil(e))
        for tus, delta in (
            ("<plus>", 1),
            ("<KP_Add>", 1),
            ("<minus>", -1),
            ("<KP_Subtract>", -1),
            # Numpad / ana klavye +/− bazı sistemlerde farklı
            ("<KeyPress-plus>", 1),
            ("<KeyPress-minus>", -1),
        ):
            self.bind(
                tus, lambda _e, d=delta: None if self._arama_alaninda() else self._miktar_delta(d)
            )

    def _arama_alaninda(self) -> bool:
        try:
            odak = self.focus_get()
        except (tk.TclError, KeyError):
            return False
        return odak is not None and odak in (self.arama_entry, self.musteri_entry)

    # —— Müşteri / fiyat grubu ——

    def _aktif_fiyat_listesi(self) -> str:
        cari = self.secili_cari or {}
        return fiyat_listesi_coz(
            satis_fiyat_listesi=cari.get("satis_fiyat_listesi"),
            musteri_grubu=cari.get("musteri_grubu"),
            odeme_niyeti=self.odeme_niyeti,
        )

    def _fiyat_grup_etiket_guncelle(self) -> None:
        liste = self._aktif_fiyat_listesi()
        self.fiyat_grup_lbl.configure(text=f"Fiyat: {liste}")
        if getattr(self, "urun_panel", None) is not None:
            self.urun_panel.fiyat_adi = liste

    def _musteri_gorunen_metin(self) -> str:
        cari = self.secili_cari or {}
        if int(cari.get("id") or 0) <= 0 and not (cari.get("unvan") or "").strip():
            return ""
        metin = (cari.get("unvan") or "").strip()
        kod = (cari.get("cari_kodu") or "").strip()
        if not metin and not kod:
            return ""
        return f"{kod} — {metin}" if kod else metin

    def _musteri_alani_goster(self) -> None:
        self.musteri_entry.delete(0, "end")
        metin = self._musteri_gorunen_metin()
        if metin:
            self.musteri_entry.insert(0, metin)

    def _musteri_metin_geri_yukle(self) -> None:
        """Listeden seçim yapılmadan çıkılırsa kutu seçili müşteriyi göstermeye döner."""
        try:
            if not self.musteri_entry.winfo_exists() or self._musteri_arama.acik_mi():
                return
            if self.focus_get() is self.musteri_entry:
                return
        except (tk.TclError, KeyError):
            return
        if self.musteri_entry.get().strip() != self._musteri_gorunen_metin():
            self._musteri_alani_goster()

    def _musteri_aramadan_secildi(self, cari) -> None:
        try:
            ozet = cari_ozet_coz(int(cari.id))
        except Exception as exc:
            messagebox.showerror("Müşteri", f"Müşteri bilgisi alınamadı:\n{exc}", parent=self)
            ozet = None
        if not ozet or not self._musteri_uygula(ozet, risk_kontrol=True, uyari_goster=True):
            self._musteri_alani_goster()
        else:
            try:
                from cari_kart_ui import cari_uyari_goster

                cari_uyari_goster(self, cari)
            except Exception:
                pass
        self.after_idle(self._barkod_odak)

    def _varsayilan_musteri_yukle(self) -> None:
        """Ayarlar → Hızlı Satış başlangıç müşterisini uygular (açık sepeti ezmez — yalnızca yeni satış)."""
        from database.hizli_satis_ayarlari_service import baslangic_musteri_coz

        try:
            sonuc = baslangic_musteri_coz()
        except Exception:
            sonuc = {
                "ozet": {
                    "id": 0,
                    "cari_kodu": "",
                    "unvan": "",
                    "musteri_grubu": None,
                    "satis_fiyat_listesi": None,
                    "acik_hesap_risk_limiti": None,
                    "bakiye": None,
                },
                "uyari": None,
                "mod": "BOS",
            }
        ozet = sonuc.get("ozet") or {}
        self._musteri_uygula(ozet, risk_kontrol=False, uyari_goster=False)
        uyari = sonuc.get("uyari")
        if uyari:
            self.durum_lbl.configure(text=uyari)
            try:
                messagebox.showwarning("Başlangıç müşterisi", uyari, parent=self)
            except Exception:
                pass
        elif int(ozet.get("id") or 0) <= 0:
            self.durum_lbl.configure(
                text="Müşteri seçilmedi — F2 ile seçin. Barkod ve sepet kullanılabilir."
            )

    def _musteri_sec_ac(self, _event=None):
        try:
            from app import MusteriSecimDialog, cari_uyari_goster
        except Exception as exc:
            messagebox.showerror("Müşteri", f"Müşteri seçim ekranı açılamadı:\n{exc}", parent=self)
            return "break"

        try:
            musteriler = CariService.aktif_evrak_carileri()
        except Exception as exc:
            messagebox.showerror("Müşteri", f"Cari listesi alınamadı:\n{exc}", parent=self)
            return "break"

        bakiyeler: dict = {}
        try:
            ozetler = CariService.listele(arama="", hizli=True, cari_turu=None)
            for sat in ozetler or []:
                cari_obj = sat.get("cari")
                if cari_obj is not None:
                    bakiyeler[int(cari_obj.id)] = sat.get("bakiye") or Decimal("0")
        except Exception:
            bakiyeler = {}

        def _secildi(cari):
            if cari is None:
                return
            bakiye = bakiyeler.get(int(cari.id), Decimal("0"))
            from hizli_satis_musteri import cari_ozet_dict

            ozet = cari_ozet_dict(cari, bakiye=bakiye)
            if not self._musteri_uygula(ozet, risk_kontrol=True, uyari_goster=True):
                return
            try:
                cari_uyari_goster(self, cari)
            except Exception:
                pass

        MusteriSecimDialog(
            self,
            musteriler=musteriler,
            bakiyeler=bakiyeler,
            on_select=_secildi,
            baslik="Hızlı Satış — Müşteri Seçimi",
            kayit_adi="müşteri",
        )
        return "break"

    def _musteri_uygula(
        self, ozet: dict, *, risk_kontrol: bool = True, uyari_goster: bool = True
    ) -> bool:
        if not ozet:
            return False
        if risk_kontrol:
            sepet_toplam = self.sepet_model.toplamlar()["genel_toplam"]
            sonuc = acik_hesap_risk_degerlendir(
                bakiye=ozet.get("bakiye") or 0,
                risk_limiti=ozet.get("acik_hesap_risk_limiti"),
                ek_tutar=sepet_toplam,
                acik_hesap_yetkisi=yetki_var(IZIN_ACIK_HESAP),
            )
            if sonuc["durum"] == "engel":
                messagebox.showerror("Risk limiti", sonuc["mesaj"], parent=self)
                return False
            if sonuc["durum"] == "uyari" and uyari_goster:
                if not messagebox.askyesno(
                    "Risk uyarısı",
                    sonuc["mesaj"] + "\n\nBu müşteriyi yine de seçmek istiyor musunuz?",
                    parent=self,
                ):
                    return False

        self.secili_cari = ozet
        self._musteri_alani_goster()
        self._bakiye_valor_yenile()
        self._fiyat_grup_etiket_guncelle()
        self._sepet_fiyatlari_yenile()
        if getattr(self, "urun_panel", None) is not None:
            self.urun_panel.kartlari_yenile()
        liste = self._aktif_fiyat_listesi()
        self.durum_lbl.configure(
            text=(
                f"Müşteri: {ozet.get('unvan') or ''}  |  "
                f"Fiyat listesi: {liste}"
            )
        )
        return True

    def _sepet_fiyatlari_yenile(self) -> None:
        """Seçili fiyat listesine göre sepet satır birim fiyatlarını günceller."""
        liste = self._aktif_fiyat_listesi()
        for i, satir in enumerate(self.sepet_model.satirlar):
            try:
                yeni = self._satir_liste_fiyati(satir, liste)
            except Exception:
                continue
            if yeni is None:
                continue
            eski = satir.referans_fiyat
            if Decimal(str(eski)) != Decimal(str(yeni)):
                self.fiyat_gunlugu.ekle(
                    stok_kodu=satir.stok_kodu,
                    alan="birim_fiyat",
                    eski=eski,
                    yeni=yeni,
                    kullanici=getattr(oturum, "kullanici_adi", None),
                    not_=f"müşteri/fiyat listesi → {liste}",
                )
                self.sepet_model.fiyat_ayarla(i, Decimal(str(yeni)))
        self._sepet_yenile()

    @staticmethod
    def _satir_liste_fiyati(satir, liste: str) -> Decimal | None:
        """Satır biriminde liste fiyatı; ana birimde mevcut kural (kart fiyatı)."""
        from types import SimpleNamespace

        from database.stok_service import birim_anahtari
        from fatura_satir_birim_service import _stok_yukle, birim_satis_fiyati_tl

        stok = _stok_yukle(satir.stok_kodu)
        ana = (getattr(stok, "birim", None) or satir.birim or "Adet") if stok else satir.birim
        if stok is None or birim_anahtari(satir.birim) == birim_anahtari(ana):
            return StokService.satis_fiyati_adi_ile(satir.stok_kodu, liste)
        from database.hizli_satis_satir_service import fiyat_adi_normalle

        musteri = SimpleNamespace(satis_fiyat_listesi=fiyat_adi_normalle(liste), musteri_grubu=None)
        return birim_satis_fiyati_tl(satir.stok_kodu, satir.birim, musteri=musteri)

    # —— Barkod / arama ——

    def _arama_kaynak_ayarla(self, kaynak: str) -> None:
        if kaynak in ("barkod", "urun_ara"):
            self._arama_kaynak = kaynak

    def _arama_odak_geri(self, *, metni_sec: bool = False) -> None:
        """Ürün ekleme sonrası odağı son kullanılan arama alanına döndür."""
        try:
            if getattr(self, "_arama_kaynak", "barkod") == "urun_ara":
                self.arama_entry.focus_set()
                if metni_sec:
                    self.arama_entry.selection_range(0, "end")
            else:
                self.barkod_entry.focus_set()
                self.barkod_entry.selection_range(0, "end")
        except tk.TclError:
            pass

    def _barkod_odak(self) -> None:
        """Barkod alanına zorla odak — yalnız barkod akışında kullan."""
        self._arama_kaynak_ayarla("barkod")
        try:
            self.barkod_entry.focus_set()
            self.barkod_entry.selection_range(0, "end")
        except tk.TclError:
            pass

    def _sorulan_urun_veya_arama(self, metin: str) -> None:
        """Stokta bulunamayan metin — sorulan ürün veya manuel arama (sepet korunur)."""
        secim = messagebox.askyesnocancel(
            "Ürün bulunamadı",
            f"«{metin}» stokta yok.\n\n"
            "Evet: Sorulan Ürün Ekle\n"
            "Hayır: Manuel ürün araması\n"
            "İptal: Vazgeç",
            parent=self,
        )
        if secim is True:
            from sorulan_urun_ui import sorulan_urun_hizli_kayit

            musteri_adi = ""
            cari_id = None
            try:
                cari_id = getattr(self, "cari_id", None) or getattr(
                    getattr(self, "sepet", None), "cari_id", None
                )
                musteri_adi = (getattr(self, "musteri_adi_var", None) and self.musteri_adi_var.get()) or ""
            except Exception:
                pass
            sorulan_urun_hizli_kayit(
                self,
                urun_adi=metin,
                cari_id=cari_id,
                musteri_adi=musteri_adi or "",
                kaynak="HIZLI_SATIS",
            )
            self._barkod_odak()
            return
        if secim is False:
            self.arama_entry.delete(0, "end")
            self.arama_entry.insert(0, metin)
            self._manuel_arama_ac()
            return
        self._barkod_odak()

    def _barkod_okut(self, _event=None):
        barkod = self.barkod_entry.get().strip()
        self.barkod_entry.delete(0, "end")
        panel = getattr(self, "urun_panel", None)
        if panel is not None and getattr(panel, "gruplama_modu", False):
            if barkod:
                panel.gruplama_barkod(barkod)
            self._barkod_odak()
            return "break"
        if not barkod:
            self._barkod_odak()
            return "break"
        bulunan = StokService.barkod_ile_bul(barkod)
        if not bulunan:
            _uyari_sesi()
            self.durum_lbl.configure(text=f"Barkod bulunamadı: {barkod}")
            self._sorulan_urun_veya_arama(barkod)
            return "break"
        if bulunan.get("birim_hatasi"):
            _uyari_sesi()
            self.durum_lbl.configure(text=f"Birim tanımsız: {barkod}")
            messagebox.showwarning("Birim", bulunan["birim_hatasi"], parent=self)
            self._barkod_odak()
            return "break"

        # Okutma → +1 (veya kayıt miktarı) sepete; miktar hücresini AÇMA —
        # aksi halde sonraki okutma rakamları Miktar'a yazılır (260811… × fiyat).
        self._sepete_ekle_kayit(bulunan, miktar_odak=False)
        lot_bilgi = ""
        if bulunan.get("lot_barkod") and bulunan.get("lot_no"):
            lot_bilgi = f"  |  Lot: {bulunan['lot_no']}"
        self.durum_lbl.configure(
            text=(
                f"{bulunan['stok_kodu']} — {bulunan['stok_adi']}  |  "
                f"+{_miktar_goster(bulunan['miktar'])} {bulunan['birim']}  |  "
                f"Stok: {_miktar_goster(bulunan['mevcut_stok'])}  |  "
                f"{_para(bulunan['birim_fiyat'])}{lot_bilgi}"
            )
        )
        self._barkod_odak()
        return "break"

    def _manuel_arama_ac(self, _event=None):
        self._urun_arama.kapat()
        sorgu = self.arama_entry.get().strip()
        UrunSecDialog(self, query=sorgu, on_select=self._urun_secildi,
                      depo_ad=satis_deposu_adi(), kaynak_dagilimi=True)
        return "break"

    def _urun_arama_enter(self, event=None):
        if self._urun_arama._enter(event) == "break":
            return "break"
        return self._manuel_arama_ac()

    def _stok_karti_secildi(self, stok) -> None:
        """Yazarken açılan listeden seçilen stok kartını sepete ekler."""
        kod = (stok.stok_kodu or "").strip()
        ad = stok.stok_adi or kod
        try:
            from database.satis_stok_renk import lotlardan_satis_stok

            mevcut = lotlardan_satis_stok(stok.lotlar)
        except Exception:
            mevcut = Decimal("0")
        self._sepete_ekle_kayit(
            {
                "stok_id": int(stok.id),
                "stok_kodu": kod,
                "stok_adi": ad,
                "birim": (stok.birim or "Adet").strip() or "Adet",
                "miktar": Decimal("1"),
                "birim_fiyat": StokService.satis_fiyati_1(kod),
                "carpan": Decimal("1"),
                "barkod": None,
                "mevcut_stok": mevcut,
            },
            miktar_odak=True,
        )
        self.durum_lbl.configure(
            text=f"{kod} — {ad} sepete eklendi  |  Stok: {_miktar_goster(mevcut)}"
        )
        self._arama_kaynak_ayarla("urun_ara")

    def _urun_secildi(self, degerler) -> None:
        # UrunSecDialog: (kod, ad, birim, stok, fiyat, kaynak)
        if not degerler:
            self.after_idle(lambda: self._arama_odak_geri(metni_sec=False))
            return
        kod = str(degerler[0]).strip()
        ad = str(degerler[1]).strip() if len(degerler) > 1 else kod
        birim = str(degerler[2]).strip() if len(degerler) > 2 else "Adet"
        fiyat = Decimal(str(degerler[4])) if len(degerler) > 4 and str(degerler[4]).strip() else Decimal("0")
        stok_id = 0
        mevcut = Decimal("0")
        # Tam kart bilgisi (id / güncel fiyat)
        kart = StokService.stok_kodla_getir(kod, kapsam="aktif")
        for s in ([kart] if kart is not None else []):
            if (s.stok_kodu or "").strip() == kod:
                stok_id = int(s.id)
                ad = s.stok_adi or ad
                birim = (s.birim or birim or "Adet").strip() or "Adet"
                try:
                    from database.satis_stok_renk import lotlardan_satis_stok

                    mevcut = lotlardan_satis_stok(s.lotlar)
                except Exception:
                    mevcut = sum((lot.kalan_miktar for lot in (s.lotlar or [])), Decimal("0"))
                    if mevcut < 0:
                        mevcut = Decimal("0")
                if fiyat <= 0:
                    fiyat = StokService.satis_fiyati_1(kod)
                break
        if not stok_id:
            messagebox.showwarning("Ürün", "Seçilen stok kartı bulunamadı.", parent=self)
            self.after_idle(lambda: self._arama_odak_geri(metni_sec=False))
            return
        self._sepete_ekle_kayit(
            {
                "stok_id": stok_id,
                "stok_kodu": kod,
                "stok_adi": ad,
                "birim": birim,
                "miktar": Decimal("1"),
                "birim_fiyat": fiyat,
                "carpan": Decimal("1"),
                "barkod": None,
                "mevcut_stok": mevcut,
            },
            miktar_odak=True,
        )
        self.durum_lbl.configure(
            text=f"{kod} — {ad} sepete eklendi  |  Stok: {_miktar_goster(mevcut)}"
        )
        self._arama_kaynak_ayarla("urun_ara")

    def _karttan_sepete(self, urun: dict) -> None:
        """Ürün kartı tıklanınca bellek sepetine 1 birim ekle."""
        if not urun or not urun.get("stok_id"):
            return
        self._sepete_ekle_kayit(urun, miktar_odak=True)
        self.durum_lbl.configure(
            text=(
                f"{urun.get('stok_kodu')} — {urun.get('stok_adi')} sepete eklendi  |  "
                f"{_para(urun.get('birim_fiyat') or 0)}"
            )
        )

    def _sepete_ekle_kayit(self, kayit: dict, *, miktar_odak: bool = False) -> int | None:
        fiyat = kayit.get("birim_fiyat")
        liste = self._aktif_fiyat_listesi()
        # Barkod özel fiyatı varsa koru; aksi halde müşteri fiyat listesi
        if kayit.get("barkod") and fiyat is not None and Decimal(str(fiyat)) > 0:
            birim_fiyat = Decimal(str(fiyat))
        else:
            try:
                birim_fiyat = StokService.satis_fiyati_adi_ile(
                    kayit.get("stok_kodu"), liste, varsayilan=fiyat or 0
                )
            except Exception:
                birim_fiyat = Decimal(str(fiyat or 0))
        satir = self.sepet_model.ekle(
            stok_id=int(kayit["stok_id"]),
            stok_kodu=kayit["stok_kodu"],
            stok_adi=kayit["stok_adi"],
            birim=kayit.get("birim") or "Adet",
            miktar=kayit.get("miktar") or Decimal("1"),
            birim_fiyat=birim_fiyat,
            kdv_orani=(
                kayit["kdv_orani"]
                if kayit.get("kdv_orani") is not None
                else VARSAYILAN_KDV
            ),
            carpan=kayit.get("carpan") or Decimal("1"),
            barkod=kayit.get("barkod"),
            lot_id=kayit.get("lot_id"),
            lot_no=kayit.get("lot_no"),
        )
        try:
            idx = self.sepet_model.satirlar.index(satir)
        except ValueError:
            idx = len(self.sepet_model.satirlar) - 1
        self._sepet_yenile(secili=idx)
        if miktar_odak and idx is not None and idx >= 0:
            # Barkod okuyucu Enter'ı miktar hücresini hemen onaylamasın
            self.after(90, lambda i=idx: self._miktar_hucre_ac(i, barkod_koruma=True))
        return idx

    @staticmethod
    def _kaynak_metni(s) -> str:
        from database.konsinye_satis_service import kaynak_etiketi

        temel = (Decimal(str(s.miktar)) * Decimal(str(s.carpan or 1))).quantize(Decimal("0.0001"))
        return kaynak_etiketi(getattr(s, "konsinye_tahsisleri", None), temel)

    def _kaynak_bilgisi(self) -> None:
        lbl = getattr(self, "_kaynak_lbl", None)
        if lbl is None:
            return
        idx = self._secili_index()
        if idx is None or idx >= len(self.sepet_model.satirlar):
            lbl.configure(text="")
            return
        lbl.configure(text=self._kaynak_metni(self.sepet_model.satirlar[idx]))

    def _kaynak_sec(self) -> None:
        idx = self._secili_index()
        if idx is None or idx >= len(self.sepet_model.satirlar):
            messagebox.showinfo("Kaynak Seç", "Önce sepetten bir satır seçin.", parent=self)
            return
        from konsinye_kaynak_ui import kaynak_sec

        s = self.sepet_model.satirlar[idx]
        sonuc = kaynak_sec(
            self, kod=s.stok_kodu, ad=s.stok_adi, birim=s.birim, miktar=s.miktar, depo=satis_deposu_adi(),
            mevcut=s.konsinye_tahsisleri,
            digerleri=[x.konsinye_tahsisleri for i, x in enumerate(self.sepet_model.satirlar) if i != idx],
        )
        if sonuc is None:
            return
        s.konsinye_tahsisleri = sonuc[0]
        self._sepet_yenile(secili=idx)

    # —— Sepet UI ——

    def _secili_index(self) -> int | None:
        secim = self.sepet.selection()
        if not secim:
            return None
        try:
            return int(secim[0])
        except (TypeError, ValueError):
            return None

    def _orta_oran_configure(self, event=None) -> None:
        if event is not None and event.widget is not getattr(self, "_orta_frame", None):
            return
        if getattr(self, "_orta_oran_is", None):
            try:
                self.after_cancel(self._orta_oran_is)
            except tk.TclError:
                pass
        self._orta_oran_is = self.after(40, self._orta_oran_uygula)

    def _orta_oran_uygula(self, _event=None) -> None:
        """Ana çalışma alanını kesin %60 ürün / %40 sepet olacak şekilde zorla."""
        self._orta_oran_is = None
        orta = getattr(self, "_orta_frame", None)
        sol = getattr(self, "_sol_blok", None)
        sag = getattr(self, "_sag_pane", None)
        if orta is None or sol is None or sag is None:
            return
        try:
            orta.update_idletasks()
            w = int(orta.winfo_width() or 0)
            h = int(orta.winfo_height() or 0)
        except tk.TclError:
            return
        if w < 400 or h < 120:
            return
        pad = int(getattr(self, "_orta_pad_x", 6) or 6)
        kullanilabilir = max(300, w - pad)
        sol_oran = float(getattr(self, "_ORTA_SOL_ORAN", 0.60) or 0.60)
        sol_w = max(220, int(round(kullanilabilir * sol_oran)))
        sepet_w = max(180, kullanilabilir - sol_w)
        # Aynı ölçüye tekrar place etme (titreme / döngü olmasın)
        onceki = getattr(self, "_orta_place_son", None)
        if onceki == (sol_w, sepet_w, h):
            return
        try:
            sol.place(x=0, y=0, width=sol_w, height=h)
            sag.place(x=sol_w + pad, y=0, width=sepet_w, height=h)
            self._orta_place_son = (sol_w, sepet_w, h)
            self._orta_olculen = {
                "toplam": w,
                "sol": sol_w,
                "sepet": sepet_w,
                "sol_oran": sol_w / max(1, sol_w + sepet_w),
            }
        except tk.TclError:
            return
        self.after_idle(self._sepet_sutun_yeniden)

    def _sepet_sutun_yeniden(self, _event=None) -> None:
        """Mevcut sepet panel genişliğine sütunları sığdır — panel oranına dokunmaz."""
        tree = getattr(self, "sepet", None)
        if tree is None:
            return
        try:
            pane = getattr(self, "_sag_pane", None)
            sb = getattr(self, "_sepet_sb", None)
            sb_w = 18
            if sb is not None:
                try:
                    sb_w = max(16, int(sb.winfo_width()) or 18)
                except tk.TclError:
                    sb_w = 18
            tree_w = int(tree.winfo_width() or 0)
            pane_w = int(pane.winfo_width()) if pane is not None else 0
            # Tree gerçek çizim genişliği varsa onu kullan; yoksa panel − çerçeve/scrollbar
            if tree_w > 120:
                kullanilabilir = tree_w - 6
            elif pane_w > 150:
                kullanilabilir = pane_w - (18 + sb_w)
            else:
                return
        except tk.TclError:
            return
        if kullanilabilir < 120:
            return
        kullanilabilir = max(120, kullanilabilir)
        sabit = getattr(self, "_sepet_sabit_w", {}) or {}
        min_w = getattr(self, "_sepet_min_w", {}) or {}
        gen = {
            "miktar": int(sabit.get("miktar", 58)),
            "birim": int(sabit.get("birim", 48)),
            "fiyat": int(sabit.get("fiyat", 96)),
            "toplam": int(sabit.get("toplam", 90)),
        }
        gen["ad"] = max(
            int(min_w.get("ad", 72)),
            kullanilabilir - gen["miktar"] - gen["birim"] - gen["fiyat"] - gen["toplam"],
        )
        # Taşarsa: ad → miktar/birim → (son çare) fiyat/tutar; toplam her zaman ≤ kullanılabilir
        hard_min = {"ad": 48, "miktar": 40, "birim": 36, "fiyat": 78, "toplam": 72}
        while sum(gen[c] for c in SEPET_GORUNUR) > kullanilabilir:
            if gen["ad"] > hard_min["ad"]:
                gen["ad"] -= 1
            elif gen["miktar"] > hard_min["miktar"]:
                gen["miktar"] -= 1
            elif gen["birim"] > hard_min["birim"]:
                gen["birim"] -= 1
            elif gen["fiyat"] > hard_min["fiyat"]:
                gen["fiyat"] -= 1
            elif gen["toplam"] > hard_min["toplam"]:
                gen["toplam"] -= 1
            else:
                # Mutlak: ad kalan alanı alsın (negatif olmasın)
                gen["ad"] = max(
                    40,
                    kullanilabilir
                    - gen["miktar"]
                    - gen["birim"]
                    - gen["fiyat"]
                    - gen["toplam"],
                )
                break
        # Yuvarlama sonrası taşmayı kes
        fazla = sum(gen[c] for c in SEPET_GORUNUR) - kullanilabilir
        if fazla > 0:
            gen["ad"] = max(40, gen["ad"] - fazla)
        for c in SEPET_SUTUNLARI:
            try:
                if c in SEPET_GORUNUR:
                    tree.column(
                        c,
                        width=gen[c],
                        minwidth=int(min_w.get(c, 40)),
                        stretch=False,
                    )
                else:
                    tree.column(c, width=0, minwidth=0, stretch=False)
            except tk.TclError:
                pass
        self._sepet_ad_genislik = gen["ad"]
        if getattr(self, "_sepet_ad_tam", None):
            for iid, tam in list(self._sepet_ad_tam.items()):
                try:
                    vals = list(tree.item(iid, "values"))
                    if len(vals) >= 3:
                        vals[2] = self._sepet_ad_kisalt(tam)
                        tree.item(iid, values=vals)
                except tk.TclError:
                    pass

    def _sepet_ad_kisalt(self, ad: str) -> str:
        metin = (ad or "").strip()
        # ~10 px/karakter (12pt bold)
        gen = int(getattr(self, "_sepet_ad_genislik", 160) or 160)
        limit = max(8, gen // 10)
        if len(metin) <= limit:
            return metin
        return metin[: max(1, limit - 1)] + "…"

    def _sepet_tooltip_hareket(self, event) -> None:
        try:
            if self.sepet.identify_region(event.x, event.y) != "cell":
                self._sepet_tooltip_kapat()
                return
            col = self.sepet.identify_column(event.x)
            row = self.sepet.identify_row(event.y)
            if not row or not col:
                self._sepet_tooltip_kapat()
                return
            # displaycolumns: #1=ad
            gorunen = list(self.sepet.cget("displaycolumns") or SEPET_GORUNUR)
            if gorunen == ["#all"] or gorunen == "#all":
                gorunen = list(SEPET_GORUNUR)
            idx = int(str(col).lstrip("#")) - 1
            if idx < 0 or idx >= len(gorunen) or gorunen[idx] != "ad":
                self._sepet_tooltip_kapat()
                return
            tam = (getattr(self, "_sepet_ad_tam", {}) or {}).get(row) or ""
            goster = ""
            try:
                vals = self.sepet.item(row, "values")
                goster = vals[2] if vals and len(vals) > 2 else ""
            except tk.TclError:
                pass
            if not tam or tam == goster or "…" not in str(goster):
                self._sepet_tooltip_kapat()
                return
            tip = getattr(self, "_sepet_tip", None)
            if tip is None or not tip.winfo_exists():
                tip = tk.Toplevel(self)
                tip.wm_overrideredirect(True)
                tip.attributes("-topmost", True)
                lbl = tk.Label(
                    tip,
                    text=tam,
                    bg="#FFFDE7",
                    fg=KOYU_GRI,
                    font=("Segoe UI", 10),
                    relief="solid",
                    bd=1,
                    padx=6,
                    pady=3,
                    justify="left",
                    wraplength=360,
                )
                lbl.pack()
                tip._lbl = lbl  # noqa: SLF001
                self._sepet_tip = tip
            else:
                tip._lbl.configure(text=tam)  # noqa: SLF001
            tip.geometry(f"+{event.x_root + 12}+{event.y_root + 14}")
        except tk.TclError:
            self._sepet_tooltip_kapat()

    def _sepet_tooltip_kapat(self, _event=None) -> None:
        tip = getattr(self, "_sepet_tip", None)
        if tip is not None:
            try:
                tip.destroy()
            except tk.TclError:
                pass
            self._sepet_tip = None

    def _toplam_alan_yerles(self, _event=None) -> None:
        """Yeni toplam GENEL TOPLAM ile çakışırsa / daralsa sepet içinde alt satıra al."""
        blok = getattr(self, "_toplam_blok", None)
        hedef = getattr(self, "_hedef_satir", None)
        if blok is None or hedef is None:
            return
        try:
            blok.update_idletasks()
            w = int(blok.winfo_width())
            ihtiyac = int(self.toplam_lbl.winfo_reqwidth()) + int(hedef.winfo_reqwidth()) + 28
            if w < 80:
                return
            # Dar sepet veya sıkışık satır → alt satır (panel oranı değişmez)
            if ihtiyac > w or w < 520:
                hedef.grid_configure(row=1, column=0, columnspan=2, sticky="e", padx=0, pady=(2, 0))
            else:
                hedef.grid_configure(row=0, column=1, sticky="e", padx=(8, 0), pady=0)
        except tk.TclError:
            pass

    def _sepet_yenile(self, secili: int | None = None) -> None:
        onceki = self._secili_index() if secili is None else secili
        for item in self.sepet.get_children():
            self.sepet.delete(item)
        self._sepet_ad_tam = {}
        yetersiz = self._satis_stok_yetersiz_indeksler()
        try:
            from database.satis_stok_renk import etiketlere_yetersiz_ekle
        except Exception:
            etiketlere_yetersiz_ekle = None  # type: ignore
        for i, s in enumerate(self.sepet_model.satirlar):
            tam_ad = (s.stok_adi or "").strip()
            if getattr(s, "konsinye_tahsisleri", None):
                tam_ad = f"[{self._kaynak_metni(s)}] {tam_ad}"
            self._sepet_ad_tam[str(i)] = tam_ad
            if etiketlere_yetersiz_ekle is not None and yetersiz is not None:
                etiketler = etiketlere_yetersiz_ekle((), i in yetersiz)
            else:
                etiketler = ()
            self.sepet.insert(
                "",
                "end",
                iid=str(i),
                tags=etiketler,
                values=(
                    i + 1,
                    s.stok_kodu,
                    self._sepet_ad_kisalt(tam_ad),
                    _miktar_goster(s.miktar),
                    s.birim,
                    f"{float(s.birim_fiyat):,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
                    f"{float(s.satir_toplam):,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
                    _miktar_goster(s.iskonto_orani),
                    _miktar_goster(s.kdv_orani),
                ),
            )
        self.after_idle(self._sepet_sutun_yeniden)
        self.after_idle(self._toplam_alan_yerles)
        if onceki is not None and 0 <= onceki < len(self.sepet_model):
            iid = str(onceki)
            self.sepet.selection_set(iid)
            self.sepet.focus(iid)
            self.sepet.see(iid)
        self._sepet_stok_secim_renk()
        self._kaynak_bilgisi()
        toplam = self.sepet_model.toplamlar()
        self.ozet_lbl.configure(
            text=(
                f"Ara: {_para(toplam['ara_toplam'])}  |  "
                f"İsk: {_para(toplam['iskonto'])}  |  "
                f"KDV: {_para(toplam['kdv'])}"
                + self._fon_onizleme_metni(toplam["genel_toplam"])
            )
        )
        # GENEL TOPLAM = kayda/tahsilata giden nihai tutar (Yeni Toplam ile aynı)
        self.toplam_lbl.configure(text=f"GENEL TOPLAM  {_para(toplam['genel_toplam'])}")
        self._hedef_toplam_alani_yaz(toplam["genel_toplam"])
        fark = toplam["genel_toplam"] - toplam["referans_toplam"]
        try:
            self.duzeltme_lbl.configure(
                text=(
                    f"Liste/referans: {_para(toplam['referans_toplam'])}  ·  "
                    f"Düzeltme: {_para(fark)}"
                    if self.sepet_model.duzeltme_aktif
                    else ""
                )
            )
        except (tk.TclError, AttributeError):
            pass
        self._ek_fon_bedeli_yenile(toplam["genel_toplam"])
        if self.sepet_model.son_degisiklik_duzeltme_kaldirdi:
            self.sepet_model.son_degisiklik_duzeltme_kaldirdi = False
            self.durum_lbl.configure(
                text=(
                    "Sepet değişti — önceki Yeni Toplam düzeltmesi kaldırıldı; "
                    "Genel Toplam yeniden hesaplandı."
                )
            )

    def _sepet_fon_satirlari(self) -> list[dict]:
        return [
            {"urun_kodu": s.stok_kodu, "miktar": s.miktar, "birim_fiyat": s.birim_fiyat,
             "iskonto_orani": s.iskonto_orani, "kdv_orani": s.kdv_orani, "birim_carpani": s.carpan}
            for s in self.sepet_model.satirlar
        ]

    def _ek_fon_bedeli_yenile(self, yeni_toplam) -> None:
        """Faturaya ek fon bedeli: Yeni Toplam ürün toplamıdır; Ödenecek = ürün + bedel + bedel KDV'si."""
        bos = {"tutar": Decimal("0"), "kdv": Decimal("0"), "fonlar": [], "eksik_ayar": ""}
        ozet = HizliSatisService.ek_fon_bedeli_onizleme(self._sepet_fon_satirlari(), yeni_toplam) \
            if len(self.sepet_model) else bos
        self._ek_fon_bedeli = ozet
        lbl = getattr(self, "odenecek_lbl", None)
        if lbl is None:
            return
        try:
            if ozet["tutar"] > 0:
                odenecek = Decimal(str(yeni_toplam)) + ozet["tutar"] + ozet["kdv"]
                lbl.configure(text=(f"Ek fon bedeli: {_para(ozet['tutar'])}  ·  KDV: {_para(ozet['kdv'])}  ·  "
                                    f"ÖDENECEK TOPLAM  {_para(odenecek)} TL"), fg="#1F4E79")
            elif ozet["eksik_ayar"]:
                lbl.configure(text=f"Ek fon bedeli ayarı eksik: {ozet['eksik_ayar']}", fg="#B00020")
            else:
                lbl.configure(text="")
            if ozet["eksik_ayar"] and ozet["tutar"] > 0:
                lbl.configure(text=lbl.cget("text") + f"  ·  Ayar eksik: {ozet['eksik_ayar']}", fg="#B00020")
        except tk.TclError:
            pass

    def _odenecek_toplam(self) -> Decimal:
        urun = self.sepet_model.toplamlar()["genel_toplam"]
        ek = getattr(self, "_ek_fon_bedeli", None) or {}
        return urun + (ek.get("tutar") or Decimal("0")) + (ek.get("kdv") or Decimal("0"))

    def _fon_onizleme_metni(self, yeni_toplam) -> str:
        """Taslak sepet için fon payı önizlemesi; kalıcı kayıt oluşturmaz, fişe yazdırılmaz."""
        if not len(self.sepet_model):
            return ""
        try:
            from database.fon_service import FonService

            paylar = FonService.belge_onizleme([
                {"urun_kodu": s.stok_kodu, "miktar": s.miktar, "birim_fiyat": s.birim_fiyat,
                 "iskonto_orani": s.iskonto_orani, "kdv_orani": s.kdv_orani, "birim_carpani": s.carpan}
                for s in self.sepet_model.satirlar
            ], yeni_toplam)
        except Exception:  # noqa: BLE001
            return ""
        toplam = sum((p["tutar"] for p in paylar), Decimal("0"))
        return f"  |  Fon payı (iç takip): {_para(toplam)}" if toplam > 0 else ""

    def _hedef_toplam_alani_yaz(self, tutar) -> None:
        entry = getattr(self, "hedef_toplam_entry", None)
        if entry is None:
            return
        if getattr(self, "_hedef_toplam_duzenleniyor", False):
            return
        metin = _para_alani_metni(tutar)
        try:
            if self.hedef_toplam_var.get().strip() == metin:
                return
            self.hedef_toplam_var.set(metin)
        except tk.TclError:
            pass

    def _hedef_toplam_odak(self, _event=None):
        self._hedef_toplam_duzenleniyor = True

    def _hedef_canli_iptal(self) -> None:
        if self._hedef_canli_is is not None:
            try:
                self.after_cancel(self._hedef_canli_is)
            except tk.TclError:
                pass
            self._hedef_canli_is = None

    def _hedef_toplam_yazildi(self, *_args) -> None:
        """Yazarken geçerli tutarı kısa bekleme sonrası otomatik uygular."""
        if not getattr(self, "_hedef_toplam_duzenleniyor", False):
            return
        self._hedef_canli_iptal()
        try:
            self._hedef_canli_is = self.after(700, self._hedef_canli_uygula)
        except tk.TclError:
            self._hedef_canli_is = None

    def _hedef_canli_uygula(self) -> None:
        self._hedef_canli_is = None
        if not getattr(self, "_hedef_toplam_duzenleniyor", False) or not self.sepet_model.satirlar:
            return
        try:
            hedef = _hedef_metni_coz(self.hedef_toplam_var.get())
        except ValueError as hata:
            self.durum_lbl.configure(text=f"Yeni Toplam: {hata}")
            return
        if hedef is None or hedef == self.sepet_model.toplamlar()["genel_toplam"]:
            return
        try:
            self.sepet_model.hedef_toplam_uygula(hedef)
        except ValueError as hata:
            self.durum_lbl.configure(text=f"Yeni Toplam uygulanamadı: {hata}")
            return
        self._sepet_yenile()

    def _hedef_toplam_odak_cikti(self, _event=None):
        self._hedef_canli_iptal()
        self._hedef_toplam_duzenleniyor = False
        mevcut = self.sepet_model.toplamlar()["genel_toplam"]
        try:
            yazilan = _hedef_metni_coz(self.hedef_toplam_var.get())
        except ValueError as hata:
            self.durum_lbl.configure(text=f"Yeni Toplam reddedildi: {hata}")
            self._hedef_toplam_alani_yaz(mevcut)
            return
        if yazilan is None or yazilan == mevcut:
            self._hedef_toplam_alani_yaz(mevcut)
            return
        self._hedef_toplam_uygula(odak_barkoda=False)

    def _hedef_toplam_uygula(self, _event=None, *, odak_barkoda: bool = True):
        """Yeni Toplamı referans satır tutarlarına orantılı dağıtır (Genel Toplam sabit)."""
        self._hedef_canli_iptal()
        if not self.sepet_model.satirlar:
            messagebox.showwarning("Yeni toplam", "Önce sepete ürün ekleyin.", parent=self)
            self._hedef_toplam_duzenleniyor = False
            self._hedef_toplam_alani_yaz(Decimal("0"))
            return "break"
        mevcut = self.sepet_model.toplamlar()["genel_toplam"]
        try:
            hedef = _hedef_metni_coz(self.hedef_toplam_var.get())
        except ValueError as hata:
            messagebox.showwarning("Yeni toplam", str(hata), parent=self)
            self._hedef_toplam_duzenleniyor = False
            self._hedef_toplam_alani_yaz(mevcut)
            return "break"
        if hedef is None:
            messagebox.showwarning("Yeni toplam", "Geçerli bir tutar girin.", parent=self)
            self._hedef_toplam_duzenleniyor = False
            self._hedef_toplam_alani_yaz(mevcut)
            return "break"
        if hedef != mevcut:
            try:
                self.sepet_model.hedef_toplam_uygula(hedef)
            except ValueError as hata:
                messagebox.showerror("Yeni toplam", str(hata), parent=self)
                self._hedef_toplam_duzenleniyor = False
                self._hedef_toplam_alani_yaz(mevcut)
                return "break"
        self._hedef_toplam_duzenleniyor = False
        self._sepet_yenile()
        if odak_barkoda:
            self._barkod_odak()
        return "break"

    # —— Müşteri bakiye / valör (Cari kart ile aynı kaynak) ——

    def _bakiye_etiketleri(self, bakiye: str, valor: str, renk: str) -> None:
        try:
            self.bakiye_lbl.configure(text=bakiye, fg=renk)
            self.valor_lbl.configure(text=valor, fg=KIRMIZI if renk == KIRMIZI else KOYU_GRI)
        except (tk.TclError, AttributeError):
            pass

    def _bakiye_valor_yenile(self) -> None:
        """Seçili müşterinin bakiye + valörünü arka planda yükler; geç gelen eski sonuç yazılmaz."""
        import queue
        import threading

        self._bakiye_seq = getattr(self, "_bakiye_seq", 0) + 1
        seq = self._bakiye_seq
        cari_id = int((self.secili_cari or {}).get("id") or 0)
        if cari_id <= 0:
            self._bakiye_etiketleri("", "", KOYU_GRI)
            return
        self._bakiye_etiketleri("Bakiye yükleniyor…", "", "#6B7280")
        kutu: queue.Queue = queue.Queue(maxsize=1)

        def isci() -> None:
            try:
                kutu.put(("ok", CariService.kart_ozet_metrikleri(cari_id)))
            except Exception as exc:  # noqa: BLE001
                kutu.put(("hata", str(exc)))

        threading.Thread(target=isci, daemon=True).start()
        try:
            self.after(60, lambda: self._bakiye_valor_bekle(seq, cari_id, kutu))
        except tk.TclError:
            pass

    def _bakiye_valor_bekle(self, seq: int, cari_id: int, kutu) -> None:
        import queue

        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if seq != self._bakiye_seq:
            return
        try:
            durum, veri = kutu.get_nowait()
        except queue.Empty:
            try:
                self.after(80, lambda: self._bakiye_valor_bekle(seq, cari_id, kutu))
            except tk.TclError:
                pass
            return
        if int((self.secili_cari or {}).get("id") or 0) != cari_id:
            return
        if durum != "ok" or veri is None:
            from database.cari_bakiye_service import cari_ad_bakiye_gosterimi

            unvan = (self.secili_cari or {}).get("unvan") or ""
            self._bakiye_etiketleri(
                cari_ad_bakiye_gosterimi(unvan, alinamadi=True),
                f"({str(veri)[:80]})" if durum != "ok" else "",
                KIRMIZI,
            )
            return
        from cari_borc_alacak_ozet import kisa_bakiye_valor_metni
        from database.cari_bakiye_service import cari_ad_bakiye_gosterimi

        _eski_bak, valor_metni, renk = kisa_bakiye_valor_metni(veri)
        unvan = (self.secili_cari or {}).get("unvan") or ""
        bakiye_metni = cari_ad_bakiye_gosterimi(unvan, veri.get("bakiye"))
        self._bakiye_etiketleri(bakiye_metni, valor_metni, renk)
        if self.secili_cari is not None and veri.get("bakiye") is not None:
            self.secili_cari["bakiye"] = veri.get("bakiye")

    # —— Sepet hücre hedefleme (sağ tık / F10 / ←→) ——

    def _sepet_hucre(self, event) -> tuple[int | None, str | None]:
        try:
            satir = self.sepet.identify_row(event.y)
            kolon = self.sepet.identify_column(event.x)
        except tk.TclError:
            return None, None
        idx = int(satir) if str(satir).strip().isdigit() else None
        try:
            # identify_column görünür (displaycolumns) sırasını verir
            gorunen = self.sepet.cget("displaycolumns")
            if not gorunen or gorunen == ("#all",) or gorunen == "#all":
                sirali = list(SEPET_SUTUNLARI)
            else:
                sirali = list(gorunen)
            sutun = sirali[int(str(kolon).lstrip("#")) - 1]
        except (ValueError, IndexError, tk.TclError):
            sutun = None
        return idx, sutun

    def _sepet_odak_ayarla(self, sutun: str | None) -> None:
        self._sepet_odak_sutun = sutun
        for c, baslik in self._sepet_basliklar.items():
            try:
                self.sepet.heading(c, text=f"▸{baslik}" if c == sutun else baslik)
            except tk.TclError:
                pass

    def _sepet_tik(self, event):
        try:
            if self.sepet.identify_region(event.x, event.y) != "cell":
                return None
        except tk.TclError:
            return None
        idx, sutun = self._sepet_hucre(event)
        if sutun:
            self._sepet_odak_ayarla(sutun)
        if sutun == "fiyat" and idx is not None:
            self._sepet_satiri_sec(idx)
            # Tek tık: birim fiyat düzenleme (Fiyat butonu ile aynı işlev)
            self.after(1, lambda i=idx, e=event: self._fiyat_dialog(e, idx=i))
            return "break"
        return None

    def _sepet_sutun_kaydir(self, yon: int):
        sirali = list(SEPET_GORUNUR)
        mevcut = self._sepet_odak_sutun if self._sepet_odak_sutun in sirali else "ad"
        i = sirali.index(mevcut)
        if self._sepet_odak_sutun is not None:
            i = max(0, min(len(sirali) - 1, i + yon))
        self._sepet_odak_ayarla(sirali[i])
        return "break"

    def _sepet_satiri_sec(self, idx: int) -> None:
        iid = str(idx)
        try:
            self.sepet.selection_set(iid)
            self.sepet.focus(iid)
            self.sepet.see(iid)
        except tk.TclError:
            pass

    def _sepet_odaga_don(self, idx: int | None) -> None:
        """Satır diyaloğu kapanınca odak hedef satıra döner."""
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if idx is None or not (0 <= idx < len(self.sepet_model.satirlar)):
            self._barkod_odak()
            return
        self._sepet_satiri_sec(idx)
        try:
            self.sepet.focus_set()
        except tk.TclError:
            pass

    def _gecerli_satir(self, idx: int | None, baslik: str) -> int | None:
        if idx is None:
            idx = self._secili_index()
        if idx is None or not (0 <= idx < len(self.sepet_model.satirlar)):
            messagebox.showinfo(baslik, "Önce bir sepet satırı seçin.", parent=self)
            return None
        return idx

    def _sepet_sag_tik(self, event):
        idx, sutun = self._sepet_hucre(event)
        if idx is None or sutun is None:
            return "break"
        self._sepet_satiri_sec(idx)
        self._sepet_odak_ayarla(sutun)
        if sutun == "fiyat":
            self._fiyat_listesi_ac(idx, event)
        elif sutun == "ad":
            self._stok_hareketleri_ac(idx)
        elif sutun == "birim":
            self._birim_sec(idx, event)
        return "break"

    def _sepet_cift_tik(self, event):
        idx, sutun = self._sepet_hucre(event)
        if sutun == "birim" and idx is not None:
            self._sepet_satiri_sec(idx)
            self._birim_sec(idx, event)
            return "break"
        return self._miktar_dialog(event)

    def _sepet_enter(self, _event=None):
        idx = self._secili_index()
        if idx is None:
            return "break"
        if self._sepet_odak_sutun == "birim":
            self._birim_sec(idx)
        else:
            self._miktar_dialog()
        return "break"

    def _f10_tusu(self, _event=None):
        """Fiyat hücresinde fiyat listesi, ürün hücresinde hareketler; aksi halde ödeme."""
        try:
            odak = self.focus_get()
        except (tk.TclError, KeyError):
            odak = None
        if odak is self.sepet:
            idx = self._secili_index()
            if idx is not None and 0 <= idx < len(self.sepet_model.satirlar):
                if self._sepet_odak_sutun == "fiyat":
                    self._fiyat_listesi_ac(idx)
                    return "break"
                if self._sepet_odak_sutun == "ad":
                    self._stok_hareketleri_ac(idx)
                    return "break"
        return self._odeme_al()

    # —— Satır birimi ——

    def _birim_sec(self, idx: int | None = None, event=None):
        idx = self._gecerli_satir(idx, "Birim")
        if idx is None:
            return "break"
        satir = self.sepet_model.satirlar[idx]
        from database.hizli_satis_satir_service import birim_degisimi_hesapla, satis_birim_secenekleri
        from database.stok_service import birim_anahtari

        try:
            secenekler = satis_birim_secenekleri(satir.stok_kodu)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Birim", f"Birimler alınamadı:\n{exc}", parent=self)
            return "break"
        if not secenekler:
            messagebox.showwarning("Birim", "Stok kartı bulunamadı; birim listelenemedi.", parent=self)
            return "break"
        ana = next((s["birim"] for s in secenekler if s["ana"]), satir.birim)

        dialog = tk.Toplevel(self)
        dialog.title(f"Birim — {satir.stok_kodu}")
        dialog.transient(self)
        dialog.grab_set()
        ttk.Label(dialog, text=f"{satir.stok_kodu} — {satir.stok_adi}").pack(
            padx=10, pady=(10, 4), anchor="w"
        )
        liste = tk.Listbox(
            dialog,
            height=min(8, max(3, len(secenekler))),
            exportselection=False,
            font=("Segoe UI", 10),
        )
        liste.pack(fill="both", expand=True, padx=10)
        for i, s in enumerate(secenekler):
            if not s["kullanilabilir"]:
                metin = f"{s['birim']}  — {s['sebep']}"
            elif s["ana"]:
                metin = f"{s['birim']}  (temel birim)"
            else:
                metin = f"{s['birim']}  (1 {s['birim']} = {_miktar_goster(s['carpan'])} {ana})"
            liste.insert("end", metin)
            if not s["kullanilabilir"]:
                liste.itemconfigure(i, foreground="#9CA3AF")
            if birim_anahtari(s["birim"]) == birim_anahtari(satir.birim):
                liste.selection_set(i)
                liste.activate(i)
                liste.see(i)
        ttk.Label(
            dialog,
            text="Yalnız stok kartındaki satış birimleri · Enter: seç · Esc: vazgeç",
        ).pack(padx=10, pady=(4, 0), anchor="w")

        def kapat(_e=None):
            dialog.destroy()
            self._sepet_odaga_don(idx)
            return "break"

        def uygula(_e=None):
            secim = liste.curselection()
            if not secim:
                return "break"
            s = secenekler[secim[0]]
            if not s["kullanilabilir"]:
                messagebox.showwarning("Birim", f"«{s['birim']}» seçilemez: {s['sebep']}", parent=dialog)
                return "break"
            if birim_anahtari(s["birim"]) == birim_anahtari(satir.birim):
                return kapat()
            try:
                sonuc = birim_degisimi_hesapla(
                    stok_kodu=satir.stok_kodu,
                    eski_birim=satir.birim,
                    yeni_birim=s["birim"],
                    miktar=satir.miktar,
                    referans_fiyat=satir.referans_fiyat,
                    fiyat_adi=satir.fiyat_adi or self._aktif_fiyat_listesi(),
                )
                eski = f"{_miktar_goster(satir.miktar)} {satir.birim} × {satir.referans_fiyat}"
                self.sepet_model.birim_uygula(
                    idx,
                    birim=sonuc["birim"],
                    miktar=sonuc["miktar"],
                    birim_fiyat=sonuc["birim_fiyat"],
                    carpan=sonuc["carpan"],
                )
            except ValueError as hata:
                messagebox.showwarning("Birim", str(hata), parent=dialog)
                return "break"
            self.fiyat_gunlugu.ekle(
                stok_kodu=satir.stok_kodu,
                alan="birim",
                eski=eski,
                yeni=f"{_miktar_goster(sonuc['miktar'])} {sonuc['birim']} × {sonuc['birim_fiyat']}",
                kullanici=getattr(oturum, "kullanici_adi", None),
                not_="satır birimi",
            )
            dialog.destroy()
            kaldirildi = self.sepet_model.son_degisiklik_duzeltme_kaldirdi
            self._sepet_yenile(secili=idx)
            self.durum_lbl.configure(
                text=(
                    f"{satir.stok_kodu}: birim {sonuc['birim']} · {_miktar_goster(sonuc['miktar'])} "
                    f"{sonuc['birim']} = {_miktar_goster(sonuc['temel_miktar'])} {ana} stoktan düşer"
                    + (" · önceki Yeni Toplam düzeltmesi kaldırıldı" if kaldirildi else "")
                )
            )
            self._sepet_odaga_don(idx)
            return "break"

        liste.bind("<Return>", uygula)
        liste.bind("<KP_Enter>", uygula)
        liste.bind("<Double-1>", uygula)
        dialog.bind("<Escape>", kapat)
        dialog.protocol("WM_DELETE_WINDOW", kapat)
        dugmeler = ttk.Frame(dialog)
        dugmeler.pack(pady=8)
        ttk.Button(dugmeler, text="Seç", command=uygula).pack(side="left", padx=4)
        ttk.Button(dugmeler, text="Vazgeç", command=kapat).pack(side="left", padx=4)
        _dialog_hucre_altina(
            dialog, self.sepet, item=str(idx), column="birim", event=event, width=380,
            height=150 + 20 * min(8, max(3, len(secenekler))),
        )
        liste.focus_set()
        return "break"

    # —— Fiyat listesi (fiyat hücresi) ——

    def _fiyat_kdv_cozumle(self, secenek: dict, satir, parent) -> tuple[Decimal | None, str]:
        """Satıra yazılacak KDV hariç fiyat; KDV durumu kayıtsızsa kullanıcıya sorulur (varsayım yok)."""
        from database.hizli_satis_satir_service import kdv_dahilden_net

        if not secenek.get("kdv_onay_gerekli"):
            return secenek["uygulanacak"], secenek["kdv"]
        ham = secenek.get("uygulanacak_ham", secenek["uygulanacak"])
        oran = satir.kdv_orani.normalize()
        net = kdv_dahilden_net(ham, satir.kdv_orani)
        cevap = messagebox.askyesnocancel(
            "KDV durumu belirtilmemiş",
            f"«{secenek['fiyat_adi']}» fiyatının KDV dahil mi hariç mi olduğu stok kartında kayıtlı değil.\n\n"
            f"Evet: KDV hariç — satıra {_fiyat_metni(ham)} TL yazılır, %{oran:f} KDV üstüne eklenir.\n"
            f"Hayır: KDV dahil — KDV ayrıştırılır, satıra {_fiyat_metni(net)} TL yazılır.\n"
            "İptal: Fiyat uygulanmaz.",
            parent=parent,
        )
        if cevap is None:
            return None, ""
        if cevap:
            return ham, "KDV hariç (kullanıcı onayı)"
        return net, f"KDV dahil → net %{oran:f} (kullanıcı onayı)"

    def _fiyat_listesi_ac(self, idx: int | None = None, event=None):
        idx = self._gecerli_satir(idx, "Fiyat listesi")
        if idx is None:
            return "break"
        satir = self.sepet_model.satirlar[idx]
        from database.fiyatli_stok_ekstresi_service import FiyatliStokEkstreService
        from database.hizli_satis_satir_service import fiyat_secenekleri

        izin = fiyat_degistirme_izinli()
        try:
            secenekler = fiyat_secenekleri(
                satir.stok_kodu,
                satir.birim,
                fiyat_degistirme_izni=izin,
                maliyet_izni=FiyatliStokEkstreService.maliyet_gorunsun_mu(),
                aktif_liste=self._aktif_fiyat_listesi(),
                satir_kdv_orani=satir.kdv_orani,
            )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Fiyat listesi", f"Fiyatlar alınamadı:\n{exc}", parent=self)
            return "break"

        dialog = tk.Toplevel(self)
        dialog.title(f"Fiyat Listesi — {satir.stok_kodu}")
        dialog.transient(self)
        dialog.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(dialog)
        ttk.Label(
            dialog,
            text=(
                f"{satir.stok_kodu} — {satir.stok_adi}  ·  Satır birimi: {satir.birim}  ·  "
                f"Satırdaki fiyat: {_fiyat_metni(satir.birim_fiyat)} TL"
            ),
        ).pack(padx=10, pady=(10, 2), anchor="w")
        if not izin:
            tk.Label(
                dialog,
                text="Satır fiyatı değiştirme yetkiniz yok — liste yalnızca görüntülenir.",
                fg=KIRMIZI,
            ).pack(padx=10, anchor="w")

        kolonlar = ("ad", "tutar", "birim", "pb", "kdv", "satira", "not")
        tree = ttk.Treeview(dialog, columns=kolonlar, show="headings", height=8, selectmode="browse")
        for c, baslik, gen, hiza in (
            ("ad", "Fiyat Türü", 150, "w"),
            ("tutar", "Tutar", 90, "e"),
            ("birim", "Birim", 60, "center"),
            ("pb", "Para Birimi", 70, "center"),
            ("kdv", "KDV", 70, "center"),
            ("satira", f"Satıra (TL/{satir.birim})", 120, "e"),
            ("not", "Not", 260, "w"),
        ):
            tree.heading(c, text=baslik)
            tree.column(c, width=gen, anchor=hiza)
        tree.tag_configure("pasif", foreground="#9CA3AF")
        tree.tag_configure("musteri", font=("Segoe UI", 9, "bold"))
        tree.pack(fill="both", expand=True, padx=10, pady=(6, 0))
        ilk_secilecek = None
        for i, s in enumerate(secenekler):
            if s["kullanilabilir"]:
                notu = s["kaynak"] + (" · müşteri fiyat listesi" if s["aktif_liste"] else "")
                if s.get("kdv_onay_gerekli"):
                    notu += " · KDV dahil/hariç seçimde sorulur"
            else:
                notu = s["sebep"]
            etiketler = []
            if not s["kullanilabilir"]:
                etiketler.append("pasif")
            if s["aktif_liste"]:
                etiketler.append("musteri")
            tree.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    s["fiyat_adi"],
                    _fiyat_metni(s["tutar"]) if s["tutar"] is not None else "—",
                    s["birim"],
                    s["para_birimi"],
                    s["kdv"],
                    _fiyat_metni(s["uygulanacak"]) if s["uygulanacak"] is not None else "—",
                    notu,
                ),
                tags=tuple(etiketler),
            )
            if s["kullanilabilir"] and (ilk_secilecek is None or s["aktif_liste"]):
                ilk_secilecek = i
        alt_bilgi = ttk.Label(
            dialog,
            text=(
                "Bu stok kartında kayıtlı fiyat yok."
                if not secenekler
                else f"Satır fiyatı KDV hariç yazılır, satır KDV'si (%{satir.kdv_orani.normalize():f}) "
                "üstüne eklenir. KDV dahil fiyat ayrıştırılır; KDV durumu belirtilmemiş fiyatta "
                "seçim sırasında sorulur. Seçim yalnız bu satırı değiştirir, stok kartı fiyatı değişmez."
            ),
        )
        alt_bilgi.pack(padx=10, pady=(4, 0), anchor="w")
        if ilk_secilecek is not None:
            tree.selection_set(str(ilk_secilecek))
            tree.focus(str(ilk_secilecek))
            tree.see(str(ilk_secilecek))

        def kapat(_e=None):
            dialog.destroy()
            self._sepet_odaga_don(idx)
            return "break"

        def uygula(_e=None):
            secim = tree.selection()
            if not secim:
                return "break"
            s = secenekler[int(secim[0])]
            if not s["kullanilabilir"]:
                messagebox.showwarning("Fiyat listesi", f"Seçilemez: {s['sebep']}", parent=dialog)
                return "break"
            yeni, kdv_notu = self._fiyat_kdv_cozumle(s, satir, dialog)
            if yeni is None:
                return "break"
            eski = satir.birim_fiyat
            self.sepet_model.fiyat_ayarla(idx, yeni)
            satir.fiyat_adi = s["fiyat_adi"]
            self.fiyat_gunlugu.ekle(
                stok_kodu=satir.stok_kodu,
                alan="birim_fiyat",
                eski=eski,
                yeni=yeni,
                kullanici=getattr(oturum, "kullanici_adi", None),
                not_=f"fiyat listesi → {s['fiyat_adi']} ({s['para_birimi']}, {kdv_notu})",
            )
            dialog.destroy()
            kaldirildi = self.sepet_model.son_degisiklik_duzeltme_kaldirdi
            self._sepet_yenile(secili=idx)
            self.durum_lbl.configure(
                text=(
                    f"{satir.stok_kodu}: {s['fiyat_adi']} uygulandı ({_fiyat_metni(yeni)} TL/"
                    f"{satir.birim}, {kdv_notu})"
                    + (" · önceki Yeni Toplam düzeltmesi kaldırıldı" if kaldirildi else "")
                )
            )
            self._sepet_odaga_don(idx)
            return "break"

        tree.bind("<Return>", uygula)
        tree.bind("<KP_Enter>", uygula)
        tree.bind("<Double-1>", uygula)
        dialog.bind("<Escape>", kapat)
        dialog.protocol("WM_DELETE_WINDOW", kapat)
        dugmeler = ttk.Frame(dialog)
        dugmeler.pack(pady=8)
        ttk.Button(dugmeler, text="Uygula", command=uygula).pack(side="left", padx=4)
        ttk.Button(dugmeler, text="Vazgeç", command=kapat).pack(side="left", padx=4)
        _dialog_hucre_altina(
            dialog, self.sepet, item=str(idx), column="fiyat", event=event, width=860, height=330
        )
        tree.focus_set()
        return "break"

    # —— Stok hareketleri (ürün hücresi) ——

    def _stok_hareketleri_ac(self, idx: int | None = None):
        idx = self._gecerli_satir(idx, "Stok hareketleri")
        if idx is None:
            return "break"
        satir = self.sepet_model.satirlar[idx]
        cari = dict(self.secili_cari or {})
        cari_id = int(cari.get("id") or 0) or None
        cari_adi = cari.get("unvan") or ""
        from database.hizli_satis_satir_service import hareket_donem_secenekleri, stok_hareketleri

        win = tk.Toplevel(self)
        win.title(f"Stok Hareketleri — {satir.stok_kodu}")
        win.transient(self)
        win.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(win)
        win.geometry("1060x470")
        filtre_lbl = ttk.Label(win, text="", font=("Segoe UI", 10, "bold"))
        filtre_lbl.pack(padx=10, pady=(10, 4), anchor="w")

        try:
            donemler = hareket_donem_secenekleri()
        except Exception:  # noqa: BLE001
            donemler = []
        ozel_etiket = "Özel tarih aralığı"
        donem_satiri = ttk.Frame(win)
        donem_satiri.pack(fill="x", padx=10, pady=(0, 4))
        ttk.Label(donem_satiri, text="Dönem:").pack(side="left")
        donem_var = tk.StringVar(value=donemler[0]["etiket"] if donemler else ozel_etiket)
        donem_cb = ttk.Combobox(
            donem_satiri,
            textvariable=donem_var,
            values=[d["etiket"] for d in donemler] + [ozel_etiket],
            state="readonly",
            width=42,
        )
        donem_cb.pack(side="left", padx=(4, 10))
        ttk.Label(donem_satiri, text="Başlangıç:").pack(side="left")
        bas_var = tk.StringVar()
        bas_ent = ttk.Entry(donem_satiri, textvariable=bas_var, width=11)
        bas_ent.pack(side="left", padx=(4, 8))
        ttk.Label(donem_satiri, text="Bitiş:").pack(side="left")
        bit_var = tk.StringVar()
        bit_ent = ttk.Entry(donem_satiri, textvariable=bit_var, width=11)
        bit_ent.pack(side="left", padx=(4, 8))

        def _donem_tarihleri_yaz(_e=None):
            secili = next((d for d in donemler if d["etiket"] == donem_var.get()), None)
            if secili is not None:
                bas_var.set(secili["baslangic"].strftime("%d.%m.%Y"))
                bit_var.set(secili["bitis"].strftime("%d.%m.%Y"))
                yukle()

        def _tarih_oku(metin: str, alan: str):
            from datetime import datetime as _dt

            if not (metin or "").strip():
                return None  # servis aktif döneme düşer
            try:
                return _dt.strptime((metin or "").strip(), "%d.%m.%Y").date()
            except ValueError as exc:
                raise ValueError(f"{alan} tarihi GG.AA.YYYY biçiminde olmalı.") from exc

        def _aralik_uygula(_e=None):
            donem_var.set(ozel_etiket)
            yukle()
            return "break"

        donem_cb.bind("<<ComboboxSelected>>", _donem_tarihleri_yaz)
        bas_ent.bind("<Return>", _aralik_uygula)
        bit_ent.bind("<Return>", _aralik_uygula)
        ttk.Button(donem_satiri, text="Aralığı Uygula", command=_aralik_uygula).pack(side="left")
        if donemler:
            bas_var.set(donemler[0]["baslangic"].strftime("%d.%m.%Y"))
            bit_var.set(donemler[0]["bitis"].strftime("%d.%m.%Y"))
        kolonlar = (
            "tarih", "saat", "belge", "tur", "cari", "yon", "miktar", "birim", "fiyat", "tutar", "pb",
        )
        cerceve = ttk.Frame(win)
        cerceve.pack(fill="both", expand=True, padx=10)
        tree = ttk.Treeview(cerceve, columns=kolonlar, show="headings", selectmode="browse")
        for c, baslik, gen, hiza in (
            ("tarih", "Tarih", 80, "center"),
            ("saat", "Saat", 50, "center"),
            ("belge", "Belge No", 110, "w"),
            ("tur", "Belge Türü", 120, "w"),
            ("cari", "Müşteri / Cari", 220, "w"),
            ("yon", "Giriş/Çıkış", 75, "center"),
            ("miktar", "Miktar", 70, "e"),
            ("birim", "Birim", 60, "center"),
            ("fiyat", "Birim Fiyat", 90, "e"),
            ("tutar", "Tutar", 95, "e"),
            ("pb", "PB", 40, "center"),
        ):
            tree.heading(c, text=baslik)
            tree.column(c, width=gen, anchor=hiza)
        kaydirma = ttk.Scrollbar(cerceve, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=kaydirma.set)
        tree.pack(side="left", fill="both", expand=True)
        kaydirma.pack(side="right", fill="y")
        alt_lbl = tk.Label(win, text="", anchor="w", justify="left", fg="#374151")
        alt_lbl.pack(fill="x", padx=10, pady=(4, 0))
        durum = {"tum": False}

        dugmeler = ttk.Frame(win)
        dugmeler.pack(fill="x", padx=10, pady=8)

        def yukle() -> None:
            tree.delete(*tree.get_children())
            tum = durum["tum"]
            btn_tum.configure(state="disabled" if tum else "normal")
            btn_musteri.configure(state="normal" if (tum and cari_id) else "disabled")
            if tum:
                filtre_lbl.configure(text=f"Filtre: Stok = {satir.stok_kodu} — {satir.stok_adi} (tüm cariler)")
            else:
                filtre_lbl.configure(
                    text=f"Filtre: Müşteri = {cari_adi or '—'}  ·  Stok = {satir.stok_kodu} — {satir.stok_adi}"
                )
            if not tum and not cari_id:
                alt_lbl.configure(
                    text=(
                        "Müşteri seçilmedi — müşteriye ait hareketler için önce müşteri seçin (F2). "
                        "Tüm carilerin hareketleri için «Bu stokun tüm hareketleri»ni kullanın."
                    ),
                    fg=KIRMIZI,
                )
                return
            try:
                baslangic = _tarih_oku(bas_var.get(), "Başlangıç")
                bitis = _tarih_oku(bit_var.get(), "Bitiş")
            except ValueError as exc:
                alt_lbl.configure(text=str(exc), fg=KIRMIZI)
                return
            try:
                win.configure(cursor="watch")
                win.update_idletasks()
                sonuc = stok_hareketleri(
                    int(satir.stok_id),
                    cari_id=None if tum else cari_id,
                    baslangic=baslangic,
                    bitis=bitis,
                )
            except Exception as exc:  # noqa: BLE001
                alt_lbl.configure(text=f"Hareketler alınamadı: {exc}", fg=KIRMIZI)
                return
            finally:
                try:
                    win.configure(cursor="")
                except tk.TclError:
                    pass
            yon_metni = {"giris": "Giriş", "cikis": "Çıkış"}
            for r in sonuc["satirlar"]:
                tree.insert(
                    "",
                    "end",
                    values=(
                        r["tarih"].strftime("%d.%m.%Y") if r.get("tarih") else "",
                        r.get("saat") or "",
                        r.get("belge_no") or "",
                        r.get("belge_turu") or "",
                        r.get("cari") or "",
                        yon_metni.get(r.get("yon"), "—"),
                        _miktar_goster(r["miktar"]) if r.get("miktar") is not None else "",
                        r.get("birim") or "",
                        _fiyat_metni(r["birim_fiyat"]) if r.get("birim_fiyat") is not None else (r.get("fiyat_notu") or "—"),
                        _para_alani_metni(r["tutar"]) if r.get("tutar") is not None else "—",
                        r.get("para_birimi") or "",
                    ),
                )
            donem = f"{sonuc['baslangic'].strftime('%d.%m.%Y')}–{sonuc['bitis'].strftime('%d.%m.%Y')}"
            if not sonuc["satirlar"]:
                metin = f"Bu filtrede hareket yok (dönem {donem})."
            else:
                metin = (
                    f"{sonuc['toplam_kayit']} hareket · dönem {donem} · yeniden eskiye · "
                    "fiyat/tutar belge satırından, iskonto sonrası KDV hariç TL · salt okunur"
                )
                if sonuc["kesildi"]:
                    metin += f" · en yeni {len(sonuc['satirlar'])} kayıt gösteriliyor"
            alt_lbl.configure(text=metin, fg="#374151")

        def tumunu_goster():
            durum["tum"] = True
            yukle()

        def musteriye_don():
            durum["tum"] = False
            yukle()

        def kapat(_e=None):
            win.destroy()
            self._sepet_odaga_don(idx)
            return "break"

        btn_tum = ttk.Button(dugmeler, text="Bu stokun tüm hareketleri", command=tumunu_goster)
        btn_tum.pack(side="left")
        btn_musteri = ttk.Button(dugmeler, text="Yalnız seçili müşteri", command=musteriye_don)
        btn_musteri.pack(side="left", padx=6)
        ttk.Button(dugmeler, text="Kapat", command=kapat).pack(side="right")
        win.bind("<Escape>", kapat)
        win.protocol("WM_DELETE_WINDOW", kapat)
        yukle()
        tree.focus_set()
        return "break"

    def _miktar_delta(self, delta: int | float | Decimal, _event=None):
        idx = self._secili_index()
        if idx is None:
            if self.sepet_model:
                idx = len(self.sepet_model) - 1
                self.sepet.selection_set(str(idx))
            else:
                return "break"
        self.sepet_model.miktar_degistir(idx, delta)
        # Silindiyse bir üst satırı seç
        yeni = min(idx, len(self.sepet_model) - 1) if self.sepet_model else None
        self._sepet_yenile(secili=yeni)
        self._barkod_odak()
        return "break"

    def _satir_sil(self, _event=None):
        idx = self._secili_index()
        if idx is None:
            return "break"
        self.sepet_model.sil(idx)
        yeni = min(idx, len(self.sepet_model) - 1) if self.sepet_model else None
        self._sepet_yenile(secili=yeni)
        self._barkod_odak()
        return "break"

    def _miktar_editor_kapat(self) -> None:
        ed = getattr(self, "_miktar_editor", None)
        if ed is None:
            return
        try:
            ed.destroy()
        except tk.TclError:
            pass
        self._miktar_editor = None
        self._miktar_editor_idx = None

    def _miktar_hucre_ac(self, idx: int, *, barkod_koruma: bool = False, event=None) -> None:
        """Sepet Miktar hücresinde satır içi düzenleme; mevcut miktarın tamamı seçili."""
        if idx is None or not (0 <= idx < len(self.sepet_model.satirlar)):
            return
        self._miktar_editor_kapat()
        self._sepet_satiri_sec(idx)
        self._sepet_odak_ayarla("miktar")
        try:
            self.update_idletasks()
            box = self.sepet.bbox(str(idx), "miktar")
        except tk.TclError:
            box = None
        if not box:
            # Hücre henüz görünmüyorsa kısa gecikmeyle tekrar dene
            self.after(40, lambda: self._miktar_hucre_ac(idx, barkod_koruma=barkod_koruma))
            return
        bx, by, bw, bh = box
        onceki = self.sepet_model.satirlar[idx].miktar
        editor = ttk.Entry(self.sepet, justify="right", font=("Segoe UI", 12, "bold"))
        editor.insert(0, _miktar_goster(onceki))
        editor.place(x=bx, y=by, width=max(bw, 52), height=max(bh, 28))
        editor.focus_set()
        editor.selection_range(0, "end")
        self._miktar_editor = editor
        self._miktar_editor_idx = idx
        self._miktar_enter_koruma = bool(barkod_koruma)
        if barkod_koruma:
            self.after(150, lambda: setattr(self, "_miktar_enter_koruma", False))

        def iptal(_e=None):
            self._miktar_editor_kapat()
            self._barkod_odak()
            return "break"

        def uygula(_e=None):
            if getattr(self, "_miktar_enter_koruma", False):
                return "break"
            from fatura_satir_birim_service import (
                miktar_metninden_barkod_adayi,
                miktar_metnini_coz,
            )

            ham0 = editor.get().strip()
            if not ham0:
                iptal()
                return "break"
            # Okuyucu miktar odaktayken yazdıysa → miktarı bozma; barkod yoluna al
            barkod_aday = miktar_metninden_barkod_adayi(ham0)
            if barkod_aday:
                self._miktar_editor_kapat()
                self.barkod_entry.delete(0, "end")
                self.barkod_entry.insert(0, barkod_aday)
                self.after_idle(self._barkod_okut)
                return "break"
            # Satır silmek için 0
            if ham0.replace(" ", "") in ("0", "0,0", "0.0", "0,00", "0.00"):
                hedef = getattr(self, "_miktar_editor_idx", idx)
                self._miktar_editor_kapat()
                self.sepet_model.sil(hedef)
                self._sepet_yenile()
                self._barkod_odak()
                return "break"
            try:
                yeni = miktar_metnini_coz(ham0)
            except ValueError as exc:
                messagebox.showerror("Miktar", str(exc), parent=self)
                editor.focus_set()
                editor.selection_range(0, "end")
                return "break"
            hedef = getattr(self, "_miktar_editor_idx", idx)
            self._miktar_editor_kapat()
            self.sepet_model.miktar_ayarla(hedef, yeni)
            self._sepet_yenile(secili=hedef)
            self._barkod_odak()
            return "break"

        editor.bind("<Return>", uygula)
        editor.bind("<KP_Enter>", uygula)
        editor.bind("<Tab>", uygula)
        editor.bind("<Escape>", iptal)
        editor.bind("<FocusOut>", lambda _e: self.after(10, self._miktar_editor_focusout))

    def _miktar_editor_focusout(self) -> None:
        """Odak başka yere giderse düzenlemeyi iptal et (Esc ile aynı: eski miktar)."""
        ed = getattr(self, "_miktar_editor", None)
        if ed is None:
            return
        try:
            if ed.focus_get() is ed:
                return
        except (tk.TclError, KeyError):
            pass
        self._miktar_editor_kapat()

    def _miktar_dialog(self, event=None):
        """Çift tık / Enter — satır içi miktar (ayrı pencere yok)."""
        idx = self._secili_index()
        if event is not None:
            try:
                item = self.sepet.identify_row(event.y)
                if item is not None and str(item).strip() != "":
                    idx = int(item)
            except (tk.TclError, TypeError, ValueError):
                pass
        if idx is None or not (0 <= idx < len(self.sepet_model.satirlar)):
            return
        self._miktar_hucre_ac(idx, barkod_koruma=False, event=event)

    def _fiyat_dialog(self, event=None, idx: int | None = None):
        if idx is None:
            idx = self._secili_index()
        if idx is None:
            messagebox.showinfo("Fiyat", "Önce bir sepet satırı seçin.", parent=self)
            return
        if not (0 <= idx < len(self.sepet_model.satirlar)):
            return
        if not fiyat_degistirme_izinli():
            messagebox.showwarning(
                "Yetki",
                "Satır fiyatı değiştirme yetkiniz yok.",
                parent=self,
            )
            return
        self._sepet_satiri_sec(idx)
        satir = self.sepet_model.satirlar[idx]
        dialog = tk.Toplevel(self)
        dialog.title("Birim Fiyat")
        dialog.transient(self)
        dialog.grab_set()
        dialog.resizable(False, False)
        ttk.Label(dialog, text=f"{satir.stok_kodu} — {satir.stok_adi}").pack(
            padx=12, pady=(12, 4)
        )
        satir_frame = ttk.Frame(dialog)
        satir_frame.pack(padx=12, pady=4)
        ttk.Label(satir_frame, text="Fiyat").pack(side="left", padx=(0, 8))
        fiyat_var = tk.StringVar(
            value=f"{float(satir.birim_fiyat):,.4f}".replace(",", "X")
            .replace(".", ",")
            .replace("X", ".")
            .rstrip("0")
            .rstrip(",")
        )
        entry = ttk.Entry(satir_frame, textvariable=fiyat_var, width=14)
        entry.pack(side="left")

        def uygula(_e=None):
            ham0 = fiyat_var.get().strip()
            if "," in ham0 and "." in ham0:
                ham = ham0.replace(".", "").replace(",", ".")
            else:
                ham = ham0.replace(",", ".")
            try:
                yeni = Decimal(ham)
            except Exception:
                messagebox.showerror("Fiyat", "Geçersiz fiyat. Örnek: 1,25", parent=dialog)
                return
            if yeni < 0:
                messagebox.showerror("Fiyat", "Fiyat negatif olamaz.", parent=dialog)
                return
            eski = satir.birim_fiyat
            self.sepet_model.fiyat_ayarla(idx, yeni)
            self.fiyat_gunlugu.ekle(
                stok_kodu=satir.stok_kodu,
                alan="birim_fiyat",
                eski=eski,
                yeni=yeni,
                kullanici=getattr(oturum, "kullanici_adi", None),
                not_="manuel",
            )
            self._sepet_yenile(secili=idx)
            dialog.destroy()
            self._barkod_odak()

        def iptal(_e=None):
            dialog.destroy()
            self._sepet_odaga_don(idx)

        entry.bind("<Return>", uygula)
        ttk.Button(dialog, text="Tamam", command=uygula).pack(pady=8)
        dialog.bind("<Escape>", iptal)
        _dialog_hucre_altina(
            dialog,
            self.sepet,
            item=str(idx),
            column="fiyat",
            event=event,
            width=320,
            height=140,
            konum="yan",
        )
        entry.focus_set()
        entry.selection_range(0, "end")
        dialog.after(30, lambda: (entry.focus_set(), entry.selection_range(0, "end")))

    def _iskonto_dialog(self, _event=None):
        idx = self._secili_index()
        if idx is None:
            messagebox.showinfo("İskonto", "Önce bir sepet satırı seçin.", parent=self)
            return
        satir = self.sepet_model.satirlar[idx]
        dialog = tk.Toplevel(self)
        dialog.title("İskonto %")
        dialog.transient(self)
        dialog.grab_set()
        dialog.geometry("280x130")
        ttk.Label(dialog, text=f"{satir.stok_kodu} — {satir.stok_adi}").pack(
            padx=12, pady=(12, 4)
        )
        satir_frame = ttk.Frame(dialog)
        satir_frame.pack(padx=12, pady=4)
        ttk.Label(satir_frame, text="İsk %").pack(side="left", padx=(0, 8))
        isk_var = tk.StringVar(value=_miktar_goster(satir.iskonto_orani))
        entry = ttk.Entry(satir_frame, textvariable=isk_var, width=14)
        entry.pack(side="left")
        entry.focus_set()
        entry.selection_range(0, "end")

        def uygula(_e=None):
            ham = isk_var.get().strip().replace(",", ".")
            try:
                yeni = Decimal(ham)
            except Exception:
                messagebox.showerror("İskonto", "Geçersiz oran.", parent=dialog)
                return
            kapı = iskonto_degistirme_sonucu(yeni)
            if not kapı["izinli"]:
                messagebox.showwarning("Yetki", kapı["mesaj"], parent=dialog)
                return
            eski = satir.iskonto_orani
            try:
                self.sepet_model.iskonto_ayarla(idx, yeni)
            except ValueError as exc:
                messagebox.showerror("İskonto", str(exc), parent=dialog)
                return
            self.fiyat_gunlugu.ekle(
                stok_kodu=satir.stok_kodu,
                alan="iskonto_orani",
                eski=eski,
                yeni=yeni,
                kullanici=getattr(oturum, "kullanici_adi", None),
                not_="manuel" + (" · yüksek" if kapı["yuksek"] else ""),
            )
            self._sepet_yenile(secili=idx)
            dialog.destroy()
            self._barkod_odak()

        entry.bind("<Return>", uygula)
        ttk.Button(dialog, text="Tamam", command=uygula).pack(pady=8)
        dialog.bind("<Escape>", lambda _e: dialog.destroy())

    def _kdv_dialog(self, _event=None):
        idx = self._secili_index()
        if idx is None:
            messagebox.showinfo("KDV", "Önce bir sepet satırı seçin.", parent=self)
            return
        satir = self.sepet_model.satirlar[idx]
        dialog = tk.Toplevel(self)
        dialog.title("KDV %")
        dialog.transient(self)
        dialog.grab_set()
        dialog.geometry("300x140")
        ttk.Label(dialog, text=f"{satir.stok_kodu} — {satir.stok_adi}").pack(
            padx=12, pady=(12, 4)
        )
        satir_frame = ttk.Frame(dialog)
        satir_frame.pack(padx=12, pady=4)
        ttk.Label(satir_frame, text="KDV %").pack(side="left", padx=(0, 8))
        mevcut = f"{float(satir.kdv_orani):g}"
        kdv_var = tk.StringVar(value=mevcut if mevcut in KDV_ORANLARI else mevcut)
        combo = ttk.Combobox(
            satir_frame,
            textvariable=kdv_var,
            values=list(KDV_ORANLARI),
            width=10,
            state="readonly",
        )
        combo.pack(side="left")
        combo.focus_set()

        def uygula(_e=None):
            ham = kdv_var.get().strip().replace(",", ".")
            try:
                yeni = Decimal(ham)
            except Exception:
                messagebox.showerror("KDV", "Geçersiz oran.", parent=dialog)
                return
            try:
                self.sepet_model.kdv_ayarla(idx, yeni)
            except ValueError as exc:
                messagebox.showerror("KDV", str(exc), parent=dialog)
                return
            self._sepet_yenile(secili=idx)
            dialog.destroy()
            self._barkod_odak()

        combo.bind("<Return>", uygula)
        ttk.Button(dialog, text="Tamam", command=uygula).pack(pady=8)
        dialog.bind("<Escape>", lambda _e: dialog.destroy())

    # —— Beklet / geri çağır (Aşama 6) ——

    def _beklet(self, _event=None):
        if self._kayit_devam:
            return "break"
        if not self.sepet_model.satirlar:
            messagebox.showwarning("Sepet boş", "Bekletmek için sepete ürün ekleyin.", parent=self)
            return "break"

        etiket = simpledialog.askstring(
            "Beklet",
            "Etiket / not (isteğe bağlı):",
            parent=self,
        )
        if etiket is None:
            # İptal
            return "break"
        etiket = (etiket or "").strip() or None

        cari = self.secili_cari or {}
        try:
            sonuc = HizliSatisService.save_hold(
                self.sepet_model,
                cari_id=int(cari.get("id") or 0) or None,
                cari_kodu=cari.get("cari_kodu"),
                cari_unvan=cari.get("unvan"),
                etiket=etiket,
                odeme_niyeti=self.odeme_niyeti,
            )
        except AccessError as hata:
            messagebox.showerror("Yetki / dönem", str(hata), parent=self)
            return "break"
        except Exception as hata:
            messagebox.showerror("Beklet", str(hata), parent=self)
            return "break"

        self.sepet_model.temizle()
        self.fiyat_gunlugu.temizle()
        self._sepet_yenile()
        # Yeni satış: firma başlangıç müşterisine dön (işlemdeki seçim ayarı değiştirmez)
        self._varsayilan_musteri_yukle()
        self.durum_lbl.configure(
            text=(
                f"Sepet bekletildi #{sonuc.get('id')} — "
                f"{sonuc.get('satir_sayisi')} satır / {_para(sonuc.get('genel_toplam'))}"
            )
        )
        self._barkod_odak()
        return "break"

    def _geri_cagir_ac(self, _event=None):
        if self._kayit_devam:
            return "break"

        def _onay() -> bool:
            if not self.sepet_model.satirlar:
                return True
            return bool(
                messagebox.askyesno(
                    "Sepet dolu",
                    "Mevcut sepet silinip bekleyen sepet yüklenecek. Devam?",
                    parent=self,
                )
            )

        dlg = HizliSatisBekleyenDialog(
            self,
            on_cagir=self._bekleyeni_uygula,
            on_onay_oncesi=_onay,
        )
        self.wait_window(dlg)
        return "break"

    def _bekleyeni_uygula(self, veri: dict) -> None:
        """Geri çağırılan bekleyeni sepete yükler (fiyatlar korunur)."""
        satirlar = list(veri.get("satirlar") or [])
        if not satirlar:
            raise ValueError("Bekleyen sepet satırı boş.")

        yeni = HizliSatisSepet()
        for s in satirlar:
            geri = yeni.ekle(
                stok_id=int(s["stok_id"]),
                stok_kodu=s.get("stok_kodu") or "",
                stok_adi=s.get("stok_adi") or "",
                birim=s.get("birim") or "Adet",
                miktar=s.get("miktar") or 1,
                birim_fiyat=s.get("birim_fiyat") or 0,
                iskonto_orani=s.get("iskonto_orani") or 0,
                kdv_orani=s.get("kdv_orani") if s.get("kdv_orani") is not None else VARSAYILAN_KDV,
                carpan=s.get("carpan") or 1,
                barkod=s.get("barkod"),
                lot_id=s.get("lot_id"),
                lot_no=s.get("lot_no"),
                birlestir=False,
                referans_birim_fiyat=s.get("referans_birim_fiyat"),
                geri_yukleme=True,
            )
            geri.konsinye_tahsisleri = list(s.get("konsinye_tahsisleri") or [])
        if yeni.duzeltme_aktif:
            yeni.hedef_toplam = yeni.toplamlar()["genel_toplam"]

        self.sepet_model = yeni
        self.fiyat_gunlugu.temizle()
        self.odeme_niyeti = veri.get("odeme_niyeti") or None

        cari_id = veri.get("cari_id")
        if cari_id and int(cari_id) > 0:
            try:
                cari = CariService.getir(int(cari_id))
                if cari is not None:
                    ozet = cari_ozet_dict(cari)
                    # Bekleyen belgenin müşterisi korunur; firma varsayılanı ezilmez
                    self.secili_cari = ozet
                    self._musteri_alani_goster()
                    self._bakiye_valor_yenile()
                    self._fiyat_grup_etiket_guncelle()
                else:
                    self._varsayilan_musteri_yukle()
            except Exception:
                self._varsayilan_musteri_yukle()
        else:
            # Bekleyende müşteri yoksa boş bırak (ayar varsayılanını belgeye dayatma)
            from database.hizli_satis_ayarlari_service import bos_musteri_ozeti

            self._musteri_uygula(bos_musteri_ozeti(), risk_kontrol=False, uyari_goster=False)

        self._sepet_yenile()
        if getattr(self, "urun_panel", None) is not None:
            try:
                self.urun_panel.kartlari_yenile()
            except Exception:
                pass
        self.durum_lbl.configure(
            text=(
                f"Bekleyen #{veri.get('id')} geri çağrıldı — "
                f"{len(yeni)} satır / {_para(yeni.toplamlar()['genel_toplam'])}"
            )
        )
        self._barkod_odak()

    # —— Tahsilat / satış tamamlama (Aşama 5) ——

    def _odeme_al(self, _event=None):
        if self._kayit_devam:
            return "break"
        if not self.sepet_model.satirlar:
            messagebox.showwarning("Sepet boş", "Önce sepete ürün ekleyin.", parent=self)
            return "break"
        cari = self.secili_cari or {}
        cari_id = int(cari.get("id") or 0)
        if cari_id <= 0:
            messagebox.showwarning(
                "Müşteri",
                "Satış için müşteri seçin (F2).",
                parent=self,
            )
            return "break"

        toplam = self.sepet_model.toplamlar()["genel_toplam"]
        if toplam <= 0:
            messagebox.showwarning("Tutar", "Satış tutarı sıfır olamaz.", parent=self)
            return "break"

        # UI stok kontrolü — kartla aynı depo çözümleme (boş ada düşülmez)
        depo_adi = satis_deposu_adi()
        hatalar = HizliSatisService.stok_yeterlilik_kontrol(
            self.sepet_model.satirlar, depo=depo_adi
        )
        if hatalar:
            messagebox.showerror(
                "Stok yetersiz",
                "Eksi stoka izin yok.\n\n" + "\n".join(hatalar),
                parent=self,
            )
            return "break"

        self._ek_fon_bedeli_yenile(toplam)
        eksik = (self._ek_fon_bedeli or {}).get("eksik_ayar")
        if eksik:
            messagebox.showerror(
                "Ek fon bedeli",
                "Faturaya ek fon bedeli hesaplanamıyor; Finans → Fon Yönetimi → Fon Tanımları'nda "
                f"ayarı tamamlayın: {eksik}.",
                parent=self,
            )
            return "break"
        token = HizliSatisService.yeni_idempotency_token()
        dlg = HizliSatisTahsilatDialog(
            self,
            genel_toplam=self._odenecek_toplam(),
            musteri_unvan=cari.get("unvan") or "",
            musteri_bakiye=cari.get("bakiye"),
            risk_limiti=cari.get("acik_hesap_risk_limiti"),
            cari_id=cari_id,
        )
        self.wait_window(dlg)
        if dlg.result is None:
            return "break"

        self._satis_kaydet(dlg.result, token)
        return "break"

    def _satis_kaydet(self, tahsilatlar: list, token: str) -> None:
        if self._kayit_devam:
            return
        self._kayit_devam = True
        try:
            for btn in (getattr(self, "btn_odeme", None), getattr(self, "btn_tamamla", None)):
                if btn is not None:
                    btn.configure(state="disabled")
        except tk.TclError:
            pass

        cari = self.secili_cari or {}
        try:
            sonuc = HizliSatisService.satisi_tamamla(
                sepet=self.sepet_model,
                cari_id=int(cari["id"]),
                tahsilatlar=tahsilatlar,
                idempotency_token=token,
                depo=satis_deposu_adi(),
                aciklama="Hızlı Satış",
                musteri_bakiye=cari.get("bakiye"),
                risk_limiti=cari.get("acik_hesap_risk_limiti"),
            )
        except AccessError as hata:
            messagebox.showerror("Yetki / dönem", str(hata), parent=self)
            self._kayit_devam = False
            self._odeme_butonlari_ac()
            return
        except ValueError as hata:
            birim_hatasi_goster(self, hata) or messagebox.showerror("Satış kaydı", str(hata), parent=self)
            self._kayit_devam = False
            self._odeme_butonlari_ac()
            return
        except Exception as hata:
            messagebox.showerror("Satış kaydı", str(hata), parent=self)
            self._kayit_devam = False
            self._odeme_butonlari_ac()
            return

        # Başarı: sepet temizle + log + çıktı diyaloğu (yazıcı satışı bozmaz)
        self._son_fatura_id = int(sonuc.get("fatura_id") or 0) or None
        try:
            islem_yaz(
                "SATIS",
                f"Satış tamamlandı: {sonuc.get('fatura_no')}",
                detay={
                    "fatura_id": sonuc.get("fatura_id"),
                    "fatura_no": sonuc.get("fatura_no"),
                    "genel_toplam": str(sonuc.get("genel_toplam")),
                    "tahsilat_tutari": str(sonuc.get("tahsilat_tutari")),
                    "kalan": str(sonuc.get("kalan")),
                    "fiyat_degisiklik_sayisi": len(self.fiyat_gunlugu),
                },
            )
        except Exception:
            pass
        self.sepet_model.temizle()
        self.fiyat_gunlugu.temizle()
        self.odeme_niyeti = None
        self._sepet_yenile()
        # Sonraki yeni satış firma başlangıç ayarına döner (işlemdeki müşteri varsayılan olmaz)
        self._varsayilan_musteri_yukle()
        if getattr(self, "urun_panel", None) is not None:
            try:
                self.urun_panel.kartlari_yenile()
            except Exception:
                pass

        basari_dialog_goster(self, sonuc)
        self._kayit_devam = False
        self._odeme_butonlari_ac()
        self._barkod_odak()

    def _odeme_butonlari_ac(self) -> None:
        for btn in (getattr(self, "btn_odeme", None), getattr(self, "btn_tamamla", None)):
            if btn is None:
                continue
            try:
                btn.configure(state="normal")
            except tk.TclError:
                pass

    def _iptal_aksiyon(self, _event=None):
        """Sepet doluysa bellek temizle (DB yok); boşsa tamamlanmış satış iptal/iade."""
        if self._kayit_devam:
            return "break"

        if self.sepet_model.satirlar:
            if not messagebox.askyesno(
                "Sepeti temizle",
                "Sepetteki ürünler silinsin mi?\n(Veritabanına kayıt yazılmaz.)",
                parent=self,
            ):
                return "break"
            self.sepet_model.temizle()
            self.fiyat_gunlugu.temizle()
            self._sepet_yenile()
            self._varsayilan_musteri_yukle()
            self.durum_lbl.configure(text="Sepet temizlendi")
            self._barkod_odak()
            return "break"

        if not iptal_iade_izinli():
            messagebox.showerror(
                "Yetki",
                f"Satış iptal / iade için «{IZIN_IPTAL}» yetkisi gerekir.",
                parent=self,
            )
            return "break"

        def _yenile_stok(_sonuc: dict) -> None:
            if getattr(self, "urun_panel", None) is not None:
                try:
                    self.urun_panel.kartlari_yenile()
                except Exception:
                    pass
            self._bakiye_valor_yenile()
            self.durum_lbl.configure(
                text=(
                    f"İptal/iade: {_sonuc.get('fatura_no') or _sonuc.get('iade_no') or ''}"
                )
            )
            try:
                tur = "IPTAL" if (_sonuc.get("mod") or "") == "tam_iptal" else "IADE"
                islem_yaz(
                    tur,
                    f"{tur}: {_sonuc.get('fatura_no') or ''} {_sonuc.get('iade_no') or ''}",
                    detay={
                        "fatura_id": _sonuc.get("fatura_id"),
                        "fatura_no": _sonuc.get("fatura_no"),
                        "iade_no": _sonuc.get("iade_no"),
                        "neden": _sonuc.get("neden"),
                        "mod": _sonuc.get("mod"),
                    },
                )
            except Exception:
                pass

        dlg = HizliSatisIptalIadeDialog(
            self,
            on_basari=_yenile_stok,
            on_secili_fatura_id=self._son_fatura_id,
        )
        self.wait_window(dlg)
        self._barkod_odak()
        return "break"

    def _gun_sonu_ac(self) -> None:
        dlg = HizliSatisGunSonuDialog(self)
        self.wait_window(dlg)
        self._barkod_odak()

    def _son_fatura_gerekli(self) -> int | None:
        fid = self._son_fatura_id
        if not fid:
            messagebox.showinfo(
                "Yeniden yazdır",
                "Bu oturumda henüz tamamlanmış satış yok.\n"
                "(İptal listesinden seçim Aşama 9’da genişletilebilir.)",
                parent=self,
            )
            return None
        return int(fid)

    def _son_fisi_yazdir(self) -> None:
        fid = self._son_fatura_gerekli()
        if fid:
            fis_yazdir(self, fid)

    def _son_a4_yazdir(self) -> None:
        fid = self._son_fatura_gerekli()
        if fid:
            a4_yazdir(self, fid)

    def _son_pdf_kaydet(self) -> None:
        fid = self._son_fatura_gerekli()
        if fid:
            pdf_kaydet(self, fid)

    def _satis_stok_yetersiz_indeksler(self) -> set[int] | None:
        """None = sorgu hatası (renkleri bozma)."""
        try:
            from database.satis_stok_renk import yetersiz_satir_indeksleri

            return yetersiz_satir_indeksleri(
                list(self.sepet_model.satirlar),
                satis_deposu_adi(),
            )
        except Exception:
            return None

    def _sepet_stok_secim_renk(self, _event=None) -> None:
        """Seçili satır yetersizse seçim rengini kırmızı tona çek."""
        try:
            from database.satis_stok_renk import RENK_SECIM_BG, RENK_SECIM_FG, TAG_YETERSIZ
        except Exception:
            return
        stil = ttk.Style(self)
        yetersiz = False
        try:
            for iid in self.sepet.selection():
                if TAG_YETERSIZ in (self.sepet.item(iid, "tags") or ()):
                    yetersiz = True
                    break
        except tk.TclError:
            return
        if yetersiz:
            stil.map(
                "HsSepet.Treeview",
                background=[("selected", RENK_SECIM_BG)],
                foreground=[("selected", RENK_SECIM_FG)],
            )
        else:
            stil.map(
                "HsSepet.Treeview",
                background=[("selected", SARİ)],
                foreground=[("selected", KOYU_GRI)],
            )

    def _satis_stok_renk_poll_baslat(self) -> None:
        self._satis_stok_renk_poll_durdur()
        self._satis_stok_renk_poll_aktif = True
        self._satis_stok_renk_imza = None
        self._satis_stok_renk_nesil = int(getattr(self, "_satis_stok_renk_nesil", 0)) + 1
        self._satis_stok_renk_poll_tick()

    def _satis_stok_renk_poll_durdur(self) -> None:
        self._satis_stok_renk_poll_aktif = False
        aid = getattr(self, "_satis_stok_renk_after", None)
        if aid is not None:
            try:
                self.after_cancel(aid)
            except Exception:
                pass
        self._satis_stok_renk_after = None

    def _satis_stok_renk_izlenen_kodlar(self) -> list[str]:
        return sorted(
            {
                (s.stok_kodu or "").strip()
                for s in self.sepet_model.satirlar
                if (s.stok_kodu or "").strip()
            }
        )

    def _satis_stok_renk_etiket_uygula(self, *, nesil: int | None = None) -> None:
        """Yalnız satır etiketlerini güncelle; miktar/seçim/kaydırma korunur."""
        if nesil is not None and nesil != getattr(self, "_satis_stok_renk_nesil", 0):
            return
        try:
            from database.satis_stok_renk import etiketlere_yetersiz_ekle
        except Exception:
            return
        yetersiz = self._satis_stok_yetersiz_indeksler()
        if yetersiz is None:
            return
        try:
            secim = self.sepet.selection()
            odak = self.sepet.focus()
            kaydir = self.sepet.yview()
        except tk.TclError:
            return
        for iid in self.sepet.get_children():
            try:
                i = int(iid)
            except (TypeError, ValueError):
                continue
            try:
                self.sepet.item(
                    iid,
                    tags=etiketlere_yetersiz_ekle(
                        self.sepet.item(iid, "tags") or (), i in yetersiz
                    ),
                )
            except tk.TclError:
                continue
        try:
            if secim:
                self.sepet.selection_set(secim)
            if odak:
                self.sepet.focus(odak)
            self.sepet.yview_moveto(kaydir[0])
        except tk.TclError:
            pass
        self._sepet_stok_secim_renk()

    def _satis_stok_renk_imza_yenile(self, *, zorla: bool = False) -> None:
        kodlar = self._satis_stok_renk_izlenen_kodlar()
        try:
            from database.satis_stok_renk import hareket_imza_depo

            imza = hareket_imza_depo(kodlar, satis_deposu_adi())
        except Exception:
            return
        onceki = getattr(self, "_satis_stok_renk_imza", None)
        self._satis_stok_renk_imza = imza
        if zorla or onceki != imza:
            self._satis_stok_renk_etiket_uygula(
                nesil=getattr(self, "_satis_stok_renk_nesil", 0)
            )

    def _satis_stok_renk_poll_tick(self) -> None:
        if not getattr(self, "_satis_stok_renk_poll_aktif", False):
            return
        try:
            if not self.winfo_exists():
                self._satis_stok_renk_poll_aktif = False
                return
        except tk.TclError:
            self._satis_stok_renk_poll_aktif = False
            return
        self._satis_stok_renk_imza_yenile(zorla=False)
        try:
            self._satis_stok_renk_after = self.after(800, self._satis_stok_renk_poll_tick)
        except tk.TclError:
            self._satis_stok_renk_poll_aktif = False

    def _kapatmadan_once_onay(self) -> bool:
        """Dolu sepet: kapatmadan önce onay; kayıt sürüyorsa engelle."""
        if getattr(self, "_kayit_devam", False):
            messagebox.showwarning(
                "Kayıt sürüyor",
                "Ödeme / kayıt bitmeden Hızlı Satış kapatılamaz.",
                parent=self,
            )
            return False
        if not self.sepet_model.satirlar:
            return True
        return bool(
            messagebox.askyesno(
                "Sepet açık",
                "Sepette ürün var. Kapatırsanız sepet bellekte kaybolur.\n"
                "(Önce F8 ile bekletebilirsiniz.)\n\nYine de kapatılsın mı?",
                parent=self,
            )
        )

    def _kapat(self) -> None:
        from ui_kapanis import alt_pencereyi_kapat

        def _temizlik_ve_yok_et() -> None:
            self._satis_stok_renk_poll_durdur()
            try:
                parent = self.master
                if getattr(parent, "_hizli_satis_pencere", None) is self:
                    parent._hizli_satis_pencere = None
            except Exception:
                pass
            # alt_pencereyi_kapat destroy + üst geri yükleme yapacak;
            # burada yalnız yan etkileri temizledik — destroy aşağıda.

        if getattr(self, "_kapanis_isleniyor", False):
            return
        if not self._kapatmadan_once_onay():
            return
        _temizlik_ve_yok_et()
        alt_pencereyi_kapat(self, donus=True)
