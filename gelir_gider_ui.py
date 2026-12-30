"""GELİR VE GİDERLER menüsü — hizmet kartları + fatura/iade/rapor iskeleti."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import tkinter as tk
from tkinter import messagebox, ttk

from database.hizmet_service import HizmetService
from database.models.hizmet import (
    GIDER_SINIFLARI,
    HIZMET_BIRIMLERI,
    KDV_ORANLARI,
    gider_sinifi_etiket,
)
from hizmet_fatura_ui import HizmetFaturaDialog
from database.hizmet_faturasi_service import HizmetFaturasiService


def _para(tutar):
    return f"{float(tutar or 0):,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")


def _tutar_sayi(tutar) -> str:
    """Yalnız sayısal TR biçim — para birimi ayrı sütunda."""
    try:
        d = Decimal(str(tutar if tutar is not None else 0))
    except Exception:
        d = Decimal("0")
    return f"{float(d):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih(t):
    return t.strftime("%d.%m.%Y") if t else ""


def _hizmet_kart_sil(parent, hizmet_id: int, *, yenile=None, kapat=None) -> bool:
    """Boş gelir/gider hizmet kartını siler. Kullanılmışsa engeli gösterir; Pasif seçeneği sunar."""
    try:
        ozet_k = HizmetService.kullanim_ozeti(int(hizmet_id))
    except ValueError as hata:
        messagebox.showerror("Sil", str(hata), parent=parent)
        return False
    if not ozet_k["silinebilir"]:
        mesaj = ozet_k.get("engel_mesaji") or (
            f"«{ozet_k['hizmet_kodu']} — {ozet_k['hizmet_adi']}» kullanılmış; silinemez."
        )
        secim = messagebox.askyesnocancel(
            "Silinemez",
            mesaj + "\n\nEvet = Hareketler · Hayır = Pasif Yap · İptal = vazgeç",
            parent=parent,
        )
        if secim is True:
            HizmetHareketlerDialog(parent, hizmet_id=int(hizmet_id))
        elif secim is False:
            try:
                HizmetService.pasif_yap(int(hizmet_id))
                if callable(yenile):
                    yenile()
            except Exception as exc:
                messagebox.showerror("Pasif", str(exc), parent=parent)
        return False
    if not messagebox.askyesno(
        "Sil",
        f"«{ozet_k['hizmet_kodu']} — {ozet_k['hizmet_adi']}» silinsin mi?\n"
        "Bu kart hiçbir belgede / harekette kullanılmamış.\n"
        "Yalnız seçilen kart silinir.",
        parent=parent,
    ):
        return False
    try:
        HizmetService.sil(int(hizmet_id), onaylandi=True)
    except ValueError as hata:
        messagebox.showerror("Sil", str(hata), parent=parent)
        return False
    if callable(yenile):
        yenile()
    if callable(kapat):
        kapat()
    return True


def _menu_isaretle(app, anahtar="gelir_gider"):
    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk is not None:
        kabuk.menu_secili_guncelle(anahtar)
        return
    for dugme_anahtari, dugme in app.menu_dugmeleri.items():
        if dugme_anahtari == anahtar:
            dugme.configure(style="SeciliMenu.TButton")
        elif dugme_anahtari == "hizli_satis":
            dugme.configure(style="HizliSatisMenu.TButton")
        else:
            dugme.configure(style="Menu.TButton")


def _evobulut_gelir_gider(app):
    from evobulut_gelir_gider_ui import EvobulutGelirGiderAktarDialog

    EvobulutGelirGiderAktarDialog(app)


def _gelir_gider_excel_aktarim(app):
    from excel_aktarim_ui import excel_aktarim_hub_goster

    excel_aktarim_hub_goster(
        app,
        modul="gelir_gider",
        baslik="GELİR/GİDER — EXCEL VERİ AKTARIM",
        geri_fn=lambda: gelir_gider_menusu_goster(app),
    )


def gelir_gider_menusu_goster(app):
    app._icerigi_temizle()
    _menu_isaretle(app)
    ttk.Label(app.icerik, text="GELİR VE GİDERLER", style="Baslik.TLabel").pack(anchor="w")
    ttk.Label(
        app.icerik,
        text="Gider ve gelir hizmetleri, faturalar ve raporlar. Kısayollar işlem başlatmaz.",
    ).pack(anchor="w", pady=(8, 0))
    kisayol = ttk.Frame(app.icerik)
    kisayol.pack(fill="x", pady=(12, 0))
    nav = getattr(app, "nav_ac", lambda c: c())
    for metin, komut in (
        ("Yeni gider faturası", lambda: _yeni_hizmet_fatura(app, "GIDER")),
        ("Yeni gelir faturası", lambda: _yeni_hizmet_fatura(app, "GELIR")),
        ("Bekleyen / açık giderler", lambda: hizmet_faturalari_sayfasi(app, "GIDER")),
        ("Gider raporları", lambda: _gider_raporlari_ac(app)),
        ("Gelir tablosu", lambda: _gelir_tablosu_ac(app)),
    ):
        ttk.Button(kisayol, text=metin, command=lambda c=komut: nav(c)).pack(side="left", padx=(0, 6))
    alt = ttk.Frame(app.icerik)
    alt.pack(fill="x", pady=(24, 0))
    alt.columnconfigure(0, weight=1, minsize=520)
    for i, (baslik, komut) in enumerate((
        ("GİDERLER", lambda: giderler_menusu_goster(app)),
        ("GELİRLER", lambda: gelirler_menusu_goster(app)),
        ("EVOBULUT GELİR/GİDER AKTAR", lambda: _evobulut_gelir_gider(app)),
        ("EXCEL VERİ AKTARIM", lambda: _gelir_gider_excel_aktarim(app)),
    )):
        ttk.Button(alt, text=baslik, style="AltMenu.TButton", command=lambda c=komut: nav(c)).grid(
            row=i, column=0, sticky="ew", pady=4
        )
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: gelir_gider_menusu_goster(app))


def _yeni_hizmet_fatura(app, tur: str):
    dlg = HizmetFaturaDialog(app, hizmet_turu=tur)
    app.wait_window(dlg)


def _gider_raporlari_ac(app):
    from gider_rapor_ui import gider_raporlari_merkezi_goster

    gider_raporlari_merkezi_goster(app)


def _gelir_fisi_ac(app):
    from gelir_fisi_ui import GelirFisiDialog

    GelirFisiDialog(app)


def _gelir_tablosu_ac(app):
    from gelir_tablosu_ui import gelir_tablosu_sayfasi_goster

    gelir_tablosu_sayfasi_goster(app)


def giderler_menusu_goster(app):
    app._icerigi_temizle()
    _menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="GİDERLER", style="Baslik.TLabel").pack(side="left")
    ttk.Button(ust, text="← Gelir ve Giderler", command=lambda: gelir_gider_menusu_goster(app)).pack(
        side="right"
    )
    ttk.Label(
        app.icerik,
        text="Gider hizmet kartları, gider faturaları ve raporlar.",
    ).pack(anchor="w", pady=(10, 0))
    alt = ttk.Frame(app.icerik)
    alt.pack(fill="x", pady=(20, 0))
    alt.columnconfigure(0, weight=1, minsize=520)
    nav = getattr(app, "nav_ac", lambda c: c())
    for i, (baslik, komut) in enumerate((
        ("GİDER HİZMET KARTLARI", lambda: hizmet_kartlari_sayfasi(app, "GIDER")),
        (
            "HİZMET ALIŞ / GİDER EVRAKLARI",
            lambda: hizmet_faturalari_sayfasi(app, "GIDER"),
        ),
        ("GİDER FİŞİ", lambda: _gider_fisi_ac(app)),
        ("SABİT GİDER PLANLARI", lambda: _sabit_gider_planlari_ac(app)),
        (
            "HİZMET ALIŞ (GİDER) İADE FATURASI",
            lambda: hizmet_faturalari_sayfasi(app, "GIDER_IADE"),
        ),
        ("GİDER RAPORLARI", lambda: _gider_raporlari_ac(app)),
        ("GİDER RAPOR AYARLARI", lambda: _gider_rapor_ayarlari_ac(app)),
    )):
        # Sabit gider planları ayrı pencere (Toplevel); sayfa geçmişine yazılmaz
        dogrudan = baslik == "SABİT GİDER PLANLARI"
        ttk.Button(alt, text=baslik, style="AltMenu.TButton",
                   command=komut if dogrudan else (lambda c=komut: nav(c))).grid(
            row=i, column=0, sticky="ew", pady=4
        )
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: giderler_menusu_goster(app))


def _sabit_gider_planlari_ac(app):
    from sabit_gider_ui import sabit_gider_planlari_ac

    sabit_gider_planlari_ac(app)


def _gider_rapor_ayarlari_ac(app):
    from gider_rapor_ui import gider_rapor_ayarlari_goster

    gider_rapor_ayarlari_goster(app)


def gelirler_menusu_goster(app):
    app._icerigi_temizle()
    _menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="GELİRLER", style="Baslik.TLabel").pack(side="left")
    ttk.Button(ust, text="← Gelir ve Giderler", command=lambda: gelir_gider_menusu_goster(app)).pack(
        side="right"
    )
    ttk.Label(
        app.icerik,
        text="Gelir hizmet kartları, gelir faturaları ve raporlar.",
    ).pack(anchor="w", pady=(10, 0))
    alt = ttk.Frame(app.icerik)
    alt.pack(fill="x", pady=(20, 0))
    alt.columnconfigure(0, weight=1, minsize=520)
    nav = getattr(app, "nav_ac", lambda c: c())
    for i, (baslik, komut) in enumerate((
        ("GELİR HİZMET KARTLARI", lambda: hizmet_kartlari_sayfasi(app, "GELIR")),
        ("BANKA GELİR FİŞİ", lambda: _gelir_fisi_ac(app)),
        (
            "HİZMET SATIŞ (GELİR) FATURASI",
            lambda: hizmet_faturalari_sayfasi(app, "GELIR"),
        ),
        (
            "HİZMET SATIŞ (GELİR) İADE FATURASI",
            lambda: hizmet_faturalari_sayfasi(app, "GELIR_IADE"),
        ),
        ("GELİR TABLOSU", lambda: _gelir_tablosu_ac(app)),
    )):
        dogrudan = baslik == "BANKA GELİR FİŞİ"
        ttk.Button(
            alt,
            text=baslik,
            style="AltMenu.TButton",
            command=komut if dogrudan else (lambda c=komut: nav(c)),
        ).grid(row=i, column=0, sticky="ew", pady=4)
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: gelirler_menusu_goster(app))


def _yer_tutucu(app, baslik, geri_fn):
    app._icerigi_temizle()
    _menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text=baslik, style="Baslik.TLabel").pack(side="left")
    ttk.Button(ust, text="← Geri", command=lambda: geri_fn(app)).pack(side="right")
    ttk.Label(
        app.icerik,
        text="Bu bölüm sonraki aşamada detaylandırılacak (kuruluş iskeleti hazır).",
        wraplength=700,
    ).pack(anchor="w", pady=(24, 0))


def _gider_fisi_ac(app):
    from gider_fisi_ui import gider_fisleri_sayfasi

    gider_fisleri_sayfasi(app, geri_fn=giderler_menusu_goster)


def hizmet_faturalari_sayfasi(app, fatura_turu: str, geri_fn=None):
    app._icerigi_temizle()
    _menu_isaretle(app)
    tur = (fatura_turu or "").upper()
    gider_mi = tur in ("GIDER", "GIDER_IADE")
    iade_mi = tur in ("GIDER_IADE", "GELIR_IADE")
    birlesik_gider = tur == "GIDER"
    baslik_map = {
        "GIDER": "HİZMET ALIŞ / GİDER EVRAKLARI",
        "GIDER_IADE": "HİZMET ALIŞ (GİDER) İADE FATURALARI",
        "GELIR": "HİZMET SATIŞ (GELİR) FATURALARI",
        "GELIR_IADE": "HİZMET SATIŞ (GELİR) İADE FATURALARI",
    }
    baslik = baslik_map.get(tur, "HİZMET FATURALARI")
    if geri_fn is not None:
        geri = geri_fn
    else:
        geri = giderler_menusu_goster if gider_mi else gelirler_menusu_goster

    try:
        from satis_tema import ekran_ust_cubugu, stil_uygula, treeview_stil, tk_buton

        stil_uygula(root=app)
        alt_baslik = (
            "Hizmet alış faturaları ve karttan/kasa-bankadan oluşan gider fişleri"
            if birlesik_gider
            else "Hizmet satış / alış faturaları" + (" — iade" if iade_mi else "")
        )
        govde = ekran_ust_cubugu(
            app,
            baslik,
            alt_baslik=alt_baslik,
            geri_komut=lambda: geri(app),
            geri_metin="← Geri",
        )
    except Exception:
        treeview_stil = None  # type: ignore
        tk_buton = None  # type: ignore
        govde = app.icerik
        ust = ttk.Frame(govde)
        ust.pack(fill="x")
        ttk.Label(ust, text=baslik, style="Baslik.TLabel").pack(side="left")
        ttk.Button(ust, text="← Geri", command=lambda: geri(app)).pack(side="right")

    from liste_filtre_ui import (
        TIP_METIN,
        TIP_SAYI,
        TIP_TARIH,
        basliklari_filtre_isaretle,
        filtre_ozet_aciklama,
        filtre_ozet_metni,
        heading_kolon_bul,
        kolon_filtre_popup_ac,
        satir_kolon_filtre_uygun,
        tarih_oku,
        tutar_aralik_ekle,
        tutar_aralik_uygun,
        tutar_oku,
    )

    kriter = ttk.LabelFrame(govde, text="Kriterler", padding=6)
    kriter.pack(fill="x", pady=(8, 0))
    ttk.Label(kriter, text="Başlangıç:").pack(side="left")
    bas_var = tk.StringVar()
    bas_e = ttk.Entry(kriter, textvariable=bas_var, width=12)
    bas_e.pack(side="left", padx=4)
    ttk.Label(kriter, text="Bitiş:").pack(side="left")
    bit_var = tk.StringVar()
    bit_e = ttk.Entry(kriter, textvariable=bit_var, width=12)
    bit_e.pack(side="left", padx=4)
    try:
        from ui_takvim import takvim_butonu

        takvim_butonu(kriter, bas_e, bas_var)
        takvim_butonu(kriter, bit_e, bit_var)
    except Exception:
        pass
    tutar_min_e, tutar_max_e = tutar_aralik_ekle(kriter, etiket="Genel toplam")
    ozet_lbl = ttk.Label(kriter, text="")
    ozet_lbl.pack(side="left", padx=8)

    from belge_liste_secim import (
        SEC_KOLON,
        BelgeListeSecim,
        belge_liste_stil,
        kolonlara_sec_ekle,
        sayac_etiket_yaz,
    )

    cerceve = ttk.Frame(govde)
    cerceve.pack(fill="both", expand=True, pady=10)
    odeme_baslik = "Ödeme/İade" if iade_mi else ("Ödeme" if gider_mi else "Tahsilat")
    filtre_satir = None  # birleşik ekranda Evo sütun-altı
    secilen_lbl = ttk.Label(govde, text="Seçilen: 0", foreground="#555555")
    _secim_ref: list = [None]  # BelgeListeSecim (tablo kurulunca atanır)

    def _isaretleri_temizle():
        if _secim_ref[0] is not None:
            _secim_ref[0].filtre_degisti_temizle()

    if birlesik_gider:
        kolonlar = (
            "no",
            "tur",
            "kaynak",
            "tarih",
            "cari",
            "toplam",
            "odeme",
            "kalan",
            "pb",
            "durum",
            "odeme_no",
            "muhasebe",
        )
        basliklar = {
            "no": "Belge No",
            "tur": "Belge türü",
            "kaynak": "Kaynak",
            "tarih": "Tarih",
            "cari": "Cari / Hizmet",
            "toplam": "Tutar",
            "odeme": "Ödenen",
            "kalan": "Kalan",
            "pb": "Para Birimi",
            "durum": "Durum",
            "odeme_no": "İlgili ödeme",
            "muhasebe": "Muhasebe",
        }
        kolon_genislik = (
            ("no", 110),
            ("tur", 100),
            ("kaynak", 70),
            ("tarih", 90),
            ("cari", 200),
            ("toplam", 95),
            ("odeme", 90),
            ("kalan", 90),
            ("pb", 70),
            ("durum", 70),
            ("odeme_no", 110),
            ("muhasebe", 110),
        )
        kolon_tipleri = {
            "no": TIP_METIN,
            "tur": TIP_METIN,
            "kaynak": TIP_METIN,
            "tarih": TIP_TARIH,
            "cari": TIP_METIN,
            "toplam": TIP_SAYI,
            "odeme": TIP_SAYI,
            "kalan": TIP_SAYI,
            "pb": TIP_METIN,
            "durum": TIP_METIN,
            "odeme_no": TIP_METIN,
            "muhasebe": TIP_METIN,
        }
        cerceve.rowconfigure(1, weight=1)
        cerceve.columnconfigure(0, weight=1)
        tree_kolonlar, tree_baslik_t = kolonlara_sec_ekle(kolonlar, [basliklar[k] for k in kolonlar])
        tree_basliklar = dict(zip(tree_kolonlar, tree_baslik_t or ()))
        tablo = ttk.Treeview(
            cerceve, columns=tree_kolonlar, show=(), selectmode="browse"
        )
        belge_liste_stil(tablo, root=app)
        for k, w in kolon_genislik:
            anchor = "e" if k in ("toplam", "odeme", "kalan") else "w"
            tablo.column(k, width=w, minwidth=48, anchor=anchor, stretch=False)

        from sutun_alti_filtre_ui import TreeviewSutunAltiFiltre

        _liste_filtre: dict = {}
        _liste_filtre.pop("cari_hesap", None)  # eski sütun filtresi kalmasın
        _ham_satirlar: list[dict] = []
        _siralama: list = [None]  # [(kolon, reverse)] mutable

        def _siralama_tik(kolon: str):
            if kolon == SEC_KOLON:
                return
            sk = _siralama[0]
            if sk and sk[0] == kolon:
                _siralama[0] = (kolon, not sk[1])
            else:
                _siralama[0] = (kolon, False)
            # Bileşen kendi yönünü çevirdiyse onu kullan
            if filtre_satir is not None:
                _siralama[0] = getattr(filtre_satir, "_siralama", None) or _siralama[0]
            listeyi_yenile()

        filtre_satir = TreeviewSutunAltiFiltre(
            cerceve,
            tablo,
            tree_kolonlar,
            kolon_tipleri=kolon_tipleri,
            basliklar=tree_basliklar,
            get_filtre=lambda: _liste_filtre,
            set_filtre=lambda f: (_liste_filtre.clear(), _liste_filtre.update(f)),
            yenile_cb=lambda: listeyi_yenile(),
            siralama_cb=_siralama_tik,
            zaman_kolonlari=("tarih",),
            baslik_goster=True,
            secenekler={
                "tur": ["Hizmet Alış", "Gider Fişi", "POS Komisyon", "POS Kesinti"],
                "kaynak": ["Manuel", "Kart", "POS"],
                "pb": ["TL", "USD", "EUR"],
                "durum": ["AÇIK", "KAPALI"],
            },
        )
        # set_filtre clear+update yanlış — düzelt
        def _set_filtre(f: dict):
            once = dict(_liste_filtre)
            _liste_filtre.clear()
            _liste_filtre.update(f or {})
            _liste_filtre.pop("cari_hesap", None)  # kaldırılan sütun
            _liste_filtre.pop(SEC_KOLON, None)
            if once != _liste_filtre:
                _isaretleri_temizle()

        filtre_satir._set_filtre = _set_filtre
        filtre_satir.grid(row=0, column=0, sticky="ew")
        y_kaydir = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
        x_kaydir = ttk.Scrollbar(cerceve, orient="horizontal")
        tablo.configure(yscrollcommand=y_kaydir.set)
        tablo.grid(row=1, column=0, sticky="nsew")
        y_kaydir.grid(row=1, column=1, sticky="ns")
        x_kaydir.grid(row=2, column=0, sticky="ew")
        filtre_satir.bagla_xscroll(x_kaydir)
    else:
        kolonlar = ("no", "tarih", "cari", "toplam", "odeme", "durum", "muhasebe")
        basliklar = {
            "no": "Fatura No",
            "tarih": "Tarih",
            "cari": "Cari",
            "toplam": "Genel Toplam",
            "odeme": odeme_baslik,
            "durum": "Durum",
            "muhasebe": "Muhasebe",
        }
        kolon_genislik = (
            ("no", 110),
            ("tarih", 90),
            ("cari", 220),
            ("toplam", 110),
            ("odeme", 110),
            ("durum", 80),
            ("muhasebe", 130),
        )
        tree_kolonlar, _tree_baslik_t = kolonlara_sec_ekle(kolonlar, [basliklar[k] for k in kolonlar])
        tablo = ttk.Treeview(
            cerceve, columns=tree_kolonlar, show="headings", selectmode="browse"
        )
        belge_liste_stil(tablo, root=app)
        for k, w in kolon_genislik:
            tablo.heading(k, text=basliklar[k])
            tablo.column(k, width=w, anchor="w")
        kaydir = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
        tablo.configure(yscrollcommand=kaydir.set)
        tablo.pack(side="left", fill="both", expand=True)
        kaydir.pack(side="right", fill="y")
        _liste_filtre = {}
        _ham_satirlar = []
        _siralama = [None]

    liste_secim = BelgeListeSecim(
        tablo,
        belge_turu="hizmet_fatura_" + tur.lower(),
        host=app,
        sayac_cb=lambda n: sayac_etiket_yaz(secilen_lbl, n),
    )
    _secim_ref[0] = liste_secim
    liste_secim.bagla()
    if birlesik_gider:
        liste_secim.sutun_alti_sec_hucresi(filtre_satir)

    def listeyi_yenile():
        from collections import defaultdict
        from muhasebe_durum_ui import toplu_durum
        from database.finans_service import FinansService

        from islem_liste_sira_ui import gorunum_al, gorunum_ver

        gorunum = gorunum_al(tablo)
        onceki_isaret = set(liste_secim.isaretli)
        for item in tablo.get_children():
            tablo.delete(item)
        _ham_satirlar.clear()
        _liste_filtre.pop("cari_hesap", None)
        bas = tarih_oku(bas_var)
        bit = tarih_oku(bit_var)
        tmin = tutar_oku(tutar_min_e)
        tmax = tutar_oku(tutar_max_e)
        gorunen = 0
        pb_toplam: dict = defaultdict(lambda: Decimal("0.00"))

        if birlesik_gider:
            satirlar = FinansService.gider_evraklari_listele(limit=8000, zaman_sirali=True)
            hf_ids = [s["kayit_id"] for s in satirlar if s["kayit_turu"] == "HIZMET_FATURA"]
            gf_ids = [s["kayit_id"] for s in satirlar if s["kayit_turu"] == "GIDER_FISI"]
            muh_hf = toplu_durum("hizmet_faturasi", hf_ids)
            muh_gf = toplu_durum("gider_fisi", gf_ids)
            uygun = []
            for s in satirlar:
                if bas and s.get("tarih") and s["tarih"] < bas:
                    continue
                if bit and s.get("tarih") and s["tarih"] > bit:
                    continue
                genel = s["toplam"]
                if not tutar_aralik_uygun(genel, tmin, tmax):
                    continue
                if (s.get("durum") or "") == "IPTAL":
                    continue
                muh = (
                    muh_hf.get(s["kayit_id"], "")
                    if s["kayit_turu"] == "HIZMET_FATURA"
                    else muh_gf.get(s["kayit_id"], "")
                )
                values = (
                    s["belge_no"],
                    s["belge_turu"],
                    s.get("olusturma_kaynagi") or "",
                    _tarih(s.get("tarih")),
                    s.get("cari") or "—",
                    _tutar_sayi(genel),
                    _tutar_sayi(s.get("odenen")),
                    _tutar_sayi(s.get("kalan")),
                    s.get("para_birimi") or "TL",
                    s.get("durum") or "",
                    s.get("odeme_belge_no") or "",
                    muh,
                )
                iid = f"{s['kayit_turu']}:{s['kayit_id']}"
                ham = {"id": iid, "values": values, "satir": s, "_muhasebe": muh}
                _ham_satirlar.append(ham)
                if _liste_filtre and not satir_kolon_filtre_uygun(
                    values, kolonlar, _liste_filtre
                ):
                    continue
                uygun.append(ham)

            from database.islem_siralama import zaman_sirala, zaman_yonu

            sk = _siralama[0]
            yon = zaman_yonu(sk)
            if yon is False:
                uygun = zaman_sirala(uygun, lambda h: h["satir"].get("tarih"),
                                     lambda h: h["satir"].get("islem_saati"),
                                     lambda h: h["satir"]["kayit_id"],
                                     kaynak=lambda h: h["satir"]["kayit_turu"], azalan=False)
            if yon is None:
                kolon, reverse = sk

                def _key(h):
                    s = h["satir"]
                    if kolon == "tarih":
                        return s.get("tarih") or datetime.min.date()
                    if kolon in ("toplam", "odeme", "kalan"):
                        alan = {"toplam": "toplam", "odeme": "odenen", "kalan": "kalan"}[kolon]
                        return Decimal(str(s.get(alan) or 0))
                    idx = kolonlar.index(kolon)
                    return str(h["values"][idx] or "").casefold()

                try:
                    uygun.sort(key=_key, reverse=bool(reverse))
                except Exception:
                    pass

            for sira, h in enumerate(uygun):
                tablo.insert(
                    "", "end", iid=h["id"],
                    values=liste_secim.values_ile(h["id"], h["values"]),
                    tags=("cift" if sira % 2 else "tek",),
                )
                pb = h["satir"].get("para_birimi") or "TL"
                pb_toplam[pb] += Decimal(str(h["satir"].get("toplam") or 0))
                gorunen += 1
            liste_secim.yenile_sonrasi_koru(onceki_isaret)
            gorunum_ver(tablo, gorunum)

            if filtre_satir is not None:
                pb_set = sorted(
                    {(x["satir"].get("para_birimi") or "TL") for x in _ham_satirlar}
                )
                tur_set = sorted({(x["satir"].get("belge_turu") or "") for x in _ham_satirlar})
                kay_set = sorted(
                    {
                        (x["satir"].get("olusturma_kaynagi") or "")
                        for x in _ham_satirlar
                        if x["satir"].get("olusturma_kaynagi")
                    }
                )
                dur_set = sorted(
                    {(x["satir"].get("durum") or "") for x in _ham_satirlar if x["satir"].get("durum")}
                )
                muh_set = sorted(
                    {str(x.get("_muhasebe") or "").strip() for x in _ham_satirlar if x.get("_muhasebe")}
                )
                filtre_satir.secenekleri_guncelle("pb", pb_set or ["TL"])
                filtre_satir.secenekleri_guncelle("tur", tur_set)
                filtre_satir.secenekleri_guncelle("kaynak", kay_set)
                filtre_satir.secenekleri_guncelle("durum", dur_set or ["AÇIK", "KAPALI"])
                filtre_satir.secenekleri_guncelle("muhasebe", muh_set)
                filtre_satir.basliklari_guncelle(_siralama[0])
                filtre_satir.genislikleri_senkronla()

            pb_parca = ", ".join(
                f"{_tutar_sayi(t)} {pb}" for pb, t in sorted(pb_toplam.items())
            ) or "0,00"
            ozet = filtre_ozet_metni(
                gorunen=gorunen,
                toplam=len(_ham_satirlar),
                aktif_filtre=len(_liste_filtre),
            )
            ozet = f"{ozet} · PB toplam: {pb_parca}"
            if _liste_filtre:
                ozet += " · " + (filtre_ozet_aciklama(_liste_filtre, basliklar) or "")
            if gorunen == 0 and _ham_satirlar:
                ozet = "Sonuç yok — filtrelere uyan evrak bulunamadı. · " + ozet
            ozet_lbl.configure(text=ozet)
        else:
            from database.islem_siralama import belgeleri_sirala

            kayitlar = belgeleri_sirala(HizmetFaturasiService.listele(fatura_turu), "hizmet_faturalari",
                                        lambda k: k["fatura"])
            muhasebe = toplu_durum("hizmet_faturasi", [k["fatura"].id for k in kayitlar])
            for kayit in kayitlar:
                f = kayit["fatura"]
                if bas and f.fatura_tarihi and f.fatura_tarihi < bas:
                    continue
                if bit and f.fatura_tarihi and f.fatura_tarihi > bit:
                    continue
                genel = kayit["genel_toplam"]
                if not tutar_aralik_uygun(genel, tmin, tmax):
                    continue
                cari_ad = f"{f.cari.cari_kodu} - {f.cari.unvan}" if f.cari else "—"
                values = (
                    f.fatura_no,
                    _tarih(f.fatura_tarihi),
                    cari_ad,
                    _para(genel),
                    _para(f.odeme_tutari),
                    f.durum,
                    muhasebe.get(f.id, ""),
                )
                _ham_satirlar.append({"id": f.id, "values": values})
                atla = False
                for ki, kolon in enumerate(kolonlar):
                    secim = _liste_filtre.get(kolon)
                    if secim is None:
                        continue
                    if isinstance(secim, set) and values[ki] not in secim:
                        atla = True
                        break
                if atla:
                    continue
                iid_f = str(f.id)
                tablo.insert(
                    "", "end", iid=iid_f,
                    values=liste_secim.values_ile(iid_f, values),
                    tags=("cift" if gorunen % 2 else "tek",),
                )
                gorunen += 1
            liste_secim.yenile_sonrasi_koru(onceki_isaret)
            gorunum_ver(tablo, gorunum)

            basliklari_filtre_isaretle(tablo, basliklar, _liste_filtre)
            ozet_lbl.configure(
                text=filtre_ozet_metni(
                    gorunen=gorunen,
                    toplam=len(_ham_satirlar),
                    aktif_filtre=len(_liste_filtre),
                )
            )

    def _filtre_uygula(kolon, secilen):
        if not secilen:
            _liste_filtre.pop(kolon, None)
        else:
            _liste_filtre[kolon] = set(secilen)
        _isaretleri_temizle()
        listeyi_yenile()

    def _filtre_temizle(kolon):
        _liste_filtre.pop(kolon, None)
        _isaretleri_temizle()
        listeyi_yenile()

    def _kriter_uygula():
        """Tarih / tutar kriteri değişti: işaretleri temizle, listeyi yenile."""
        _isaretleri_temizle()
        listeyi_yenile()

    if not birlesik_gider:
        def _baslik_tik(event):
            kolon = heading_kolon_bul(tablo, event, tree_kolonlar)
            if not kolon or kolon == SEC_KOLON:
                return
            kolon_filtre_popup_ac(
                app,
                tablo,
                kolon,
                kolonlar,
                basliklar,
                _liste_filtre,
                _ham_satirlar,
                uygula_cb=_filtre_uygula,
                temizle_cb=_filtre_temizle,
            )

        tablo.bind("<Button-1>", _baslik_tik, add="+")

    ttk.Button(kriter, text="Uygula", command=_kriter_uygula).pack(side="left", padx=4)

    def _kriter_temizle():
        bas_var.set("")
        bit_var.set("")
        tutar_min_e.delete(0, "end")
        tutar_max_e.delete(0, "end")
        _isaretleri_temizle()
        if birlesik_gider and filtre_satir is not None:
            filtre_satir.temizle_hepsi()
        else:
            _liste_filtre.clear()
            listeyi_yenile()

    ttk.Button(kriter, text="Temizle", command=_kriter_temizle).pack(side="left", padx=4)
    if birlesik_gider:
        ttk.Button(
            kriter,
            text="Tablo Filtrelerini Temizle",
            command=lambda: filtre_satir.temizle_hepsi() if filtre_satir else None,
        ).pack(side="left", padx=8)

    def yeni():
        dlg = HizmetFaturaDialog(app, hizmet_turu=tur)
        app.wait_window(dlg)
        if dlg.result:
            listeyi_yenile()

    def ac():
        secim = tablo.selection()
        if not secim:
            messagebox.showinfo("Seçim", "Bir evrak seçin.", parent=app)
            return
        iid = secim[0]
        if birlesik_gider and ":" in str(iid):
            tur_kod, kid = str(iid).split(":", 1)
            if tur_kod == "GIDER_FISI":
                from belge_onizleme_ui import gider_fisi_onizle
                from database.finans_service import FinansService

                fis = FinansService.gider_fisi_getir(int(kid))
                if not fis:
                    messagebox.showerror("Aç", "Gider fişi bulunamadı.", parent=app)
                    return
                gider_fisi_onizle(app, fis.belge_no, fis_id=int(fis.id))
                listeyi_yenile()
                return
            if tur_kod == "HIZMET_FATURA":
                dlg = HizmetFaturaDialog(app, hizmet_turu=tur, fatura_id=int(kid))
                app.wait_window(dlg)
                if dlg.result:
                    listeyi_yenile()
                return
        dlg = HizmetFaturaDialog(app, hizmet_turu=tur, fatura_id=int(iid))
        app.wait_window(dlg)
        if dlg.result:
            listeyi_yenile()

    def sil():
        secim = tablo.selection()
        if not secim:
            messagebox.showinfo("Seçim", "Bir evrak seçin.", parent=app)
            return
        iid = str(secim[0])
        if iid.startswith("GIDER_FISI:"):
            from belge_onizleme_ui import gider_fisi_sil

            kid = int(iid.split(":", 1)[1])
            if gider_fisi_sil(app, gider_fisi_id=kid):
                listeyi_yenile()
            return
        from fatura_kalici_sil_ui import fatura_kalici_sil_ac

        if iid.startswith("HIZMET_FATURA:"):
            kid = int(iid.split(":", 1)[1])
            fatura_kalici_sil_ac(app, tur="HIZMET", fatura_id=kid, yenile_callback=listeyi_yenile)
            return
        # Gelir / iade listelerinde iid doğrudan hizmet fatura id
        try:
            kid = int(iid)
        except (TypeError, ValueError):
            messagebox.showinfo(
                "Faturayı Kalıcı Sil",
                "Bu satır için kalıcı silme desteklenmiyor.",
                parent=app,
            )
            return
        fatura_kalici_sil_ac(app, tur="HIZMET", fatura_id=kid, yenile_callback=listeyi_yenile)

    butonlar = ttk.Frame(govde)
    butonlar.pack(fill="x", pady=6)
    yeni_etiket = "Yeni İade" if iade_mi else "Yeni Fatura"
    try:
        tk_buton(butonlar, yeni_etiket, yeni, rol="yeni").pack(side="left", padx=(0, 6))
        tk_buton(butonlar, "Aç / Düzenle", ac, rol="duzenle").pack(side="left", padx=6)
        tk_buton(butonlar, "Faturayı Kalıcı Sil", sil, rol="iptal").pack(side="left", padx=6)
        tk_buton(butonlar, "Yenile", listeyi_yenile, rol="ara").pack(side="left", padx=6)
    except Exception:
        ttk.Button(butonlar, text=yeni_etiket, command=yeni).pack(side="left", padx=(0, 6))
        ttk.Button(butonlar, text="Aç / Düzenle", command=ac).pack(side="left", padx=6)
        ttk.Button(butonlar, text="Faturayı Kalıcı Sil", command=sil).pack(side="left", padx=6)
        ttk.Button(butonlar, text="Yenile", command=listeyi_yenile).pack(side="left", padx=6)
    secilen_lbl.pack(in_=butonlar, side="left", padx=(14, 4))

    def _cift_tik(e):
        """Çift tık: satırın iid'si ile açar; Seç kutusu belge açmaz."""
        if liste_secim.acma_yok_mu(e):
            return "break"
        satir = tablo.identify_row(e.y)
        if not satir:
            return "break"
        tablo.selection_set(satir)
        tablo.focus(satir)
        ac()
        return "break"

    tablo.bind("<Double-1>", _cift_tik)
    if birlesik_gider:
        from kredi_erisim_ui import GiderKaynaklari, cubuk_bagla

        cubuk_bagla(tablo, GiderKaynaklari(
            lambda iid: int(str(iid).split(":", 1)[1]) if str(iid).startswith("GIDER_FISI:") else None),
            listeyi_yenile, kap=govde, karma=True, cift_tik=False, secimde=True, ad="gider_listesi")
    listeyi_yenile()


def hizmet_kartlari_sayfasi(app, hizmet_turu: str):
    app._icerigi_temizle()
    _menu_isaretle(app)
    gider_mi = (hizmet_turu or "").upper() == "GIDER"
    baslik = "GİDER HİZMET KARTLARI" if gider_mi else "GELİR HİZMET KARTLARI"
    geri = giderler_menusu_goster if gider_mi else gelirler_menusu_goster

    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text=baslik, style="Baslik.TLabel").pack(side="left")
    ttk.Button(ust, text="← Geri", command=lambda: geri(app)).pack(side="right")

    ttk.Label(
        app.icerik,
        text=(
            "Gider kartları 4 sınıfa ayrılır (işletme / personel / finans-mali / araç). "
            "Düzenle ve Hareketler ayrıdır; çift tık düzenlemeyi açar."
            if gider_mi
            else "Hizmet kartı: kod, ad, fiyat, muhasebe. Düzenle ve Hareketler ayrıdır; çift tık düzenleme."
        ),
    ).pack(anchor="w", pady=(10, 4))

    arac = ttk.Frame(app.icerik)
    arac.pack(fill="x", pady=4)
    ttk.Label(arac, text="Ara:").pack(side="left")
    arama = ttk.Entry(arac, width=28)
    arama.pack(side="left", padx=6)

    ttk.Label(arac, text="Durum:").pack(side="left", padx=(12, 0))
    durum_filtre = ttk.Combobox(
        arac, values=("Aktif", "Pasif", "Tümü"), width=10, state="readonly"
    )
    durum_filtre.set("Aktif")
    durum_filtre.pack(side="left", padx=6)

    sinif_filtre = None
    sinif_kodlar = {etiket: kod for kod, etiket in GIDER_SINIFLARI}
    if gider_mi:
        ttk.Label(arac, text="Sınıf:").pack(side="left", padx=(12, 0))
        sinif_filtre = ttk.Combobox(
            arac,
            values=["Tümü"] + [e for _, e in GIDER_SINIFLARI],
            width=26,
            state="readonly",
        )
        sinif_filtre.set("Tümü")
        sinif_filtre.pack(side="left", padx=6)

    cerceve = ttk.Frame(app.icerik)
    cerceve.pack(fill="both", expand=True, pady=6)
    if gider_mi:
        kolonlar = ("kod", "ad", "sinif", "birim", "alis", "satis", "kdv", "muh", "aktif")
        basliklar = (
            ("kod", "Hizmet kodu", 100),
            ("ad", "Hizmet adı", 200),
            ("sinif", "Gider sınıfı", 160),
            ("birim", "Birim", 70),
            ("alis", "Alış fiyatı", 100),
            ("satis", "Satış fiyatı", 100),
            ("kdv", "KDV %", 60),
            ("muh", "Muhasebe", 120),
            ("aktif", "Durum", 70),
        )
    else:
        kolonlar = ("kod", "ad", "birim", "alis", "satis", "kdv", "muh", "aktif")
        basliklar = (
            ("kod", "Hizmet kodu", 110),
            ("ad", "Hizmet adı", 220),
            ("birim", "Birim", 70),
            ("alis", "Alış fiyatı", 100),
            ("satis", "Satış fiyatı", 100),
            ("kdv", "KDV %", 60),
            ("muh", "Muhasebe", 140),
            ("aktif", "Durum", 70),
        )
    tablo = ttk.Treeview(cerceve, columns=kolonlar, show="headings", selectmode="browse")
    for k, b, w in basliklar:
        tablo.heading(k, text=b)
        tablo.column(k, width=w, anchor="w")
    kaydir = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
    tablo.configure(yscrollcommand=kaydir.set)
    tablo.pack(side="left", fill="both", expand=True)
    kaydir.pack(side="right", fill="y")
    try:
        from treeview_excel_cizgi import tabloya_izgara_bagla

        tablo.after_idle(
            lambda: tabloya_izgara_bagla(app, tablo, bag_adi="gelir_gider_liste")
        )
    except Exception:
        pass

    ozet = ttk.Label(app.icerik, text="")
    ozet.pack(anchor="w", pady=4)

    def secili_sinif():
        if not sinif_filtre:
            return None
        secim = sinif_filtre.get()
        if not secim or secim == "Tümü":
            return None
        return sinif_kodlar.get(secim)

    def listeyi_yenile():
        for item in tablo.get_children():
            tablo.delete(item)
        dmap = {"Aktif": "aktif", "Pasif": "pasif", "Tümü": "tumu"}
        kayitlar = HizmetService.listele(
            hizmet_turu=hizmet_turu,
            aktif_only=False,
            durum_filtre=dmap.get(durum_filtre.get(), "tumu"),
            arama=arama.get().strip() or None,
            gider_sinifi=secili_sinif(),
        )
        for h in kayitlar:
            muh = h.muhasebe_gider_kodu if gider_mi else h.muhasebe_gelir_kodu
            if gider_mi:
                degerler = (
                    h.hizmet_kodu,
                    h.hizmet_adi,
                    gider_sinifi_etiket(h.gider_sinifi),
                    h.birim or "",
                    _para(h.alis_fiyati),
                    _para(h.satis_fiyati),
                    f"{float(h.kdv_orani or 0):g}",
                    muh or "—",
                    "Aktif" if h.aktif else "Pasif",
                )
            else:
                degerler = (
                    h.hizmet_kodu,
                    h.hizmet_adi,
                    h.birim or "",
                    _para(h.alis_fiyati),
                    _para(h.satis_fiyati),
                    f"{float(h.kdv_orani or 0):g}",
                    muh or "—",
                    "Aktif" if h.aktif else "Pasif",
                )
            tablo.insert("", "end", iid=str(h.id), values=degerler)
        ozet.configure(text=f"{len(kayitlar)} hizmet kartı")

    def secili():
        secim = tablo.selection()
        if not secim:
            messagebox.showinfo("Seçim", "Bir hizmet kartı seçin.", parent=app)
            return None
        return int(secim[0])

    def yeni():
        dialog = HizmetKartiDialog(app, hizmet_turu=hizmet_turu)
        app.wait_window(dialog)
        if dialog.result:
            listeyi_yenile()

    def duzenle():
        hid = secili()
        if hid is None:
            return
        dialog = HizmetKartiDialog(app, hizmet_turu=hizmet_turu, hizmet_id=hid)
        app.wait_window(dialog)
        if dialog.result:
            listeyi_yenile()

    def hareketler():
        hid = secili()
        if hid is None:
            return
        HizmetHareketlerDialog(app, hizmet_id=hid)

    def sil():
        hid = secili()
        if hid is None:
            return
        _hizmet_kart_sil(app, hid, yenile=listeyi_yenile)

    def aktif_pasif():
        hid = secili()
        if hid is None:
            return
        kart = HizmetService.getir(hid)
        if kart is None:
            return
        try:
            if kart.aktif:
                if not messagebox.askyesno(
                    "Pasif Yap",
                    f"«{kart.hizmet_kodu} — {kart.hizmet_adi}» pasif yapılsın mı?\n"
                    "Pasif kart yeni işlem seçim listesinde görünmez; geçmiş bağlantılar kalır.",
                    parent=app,
                ):
                    return
                HizmetService.pasif_yap(hid)
            else:
                if not messagebox.askyesno(
                    "Aktif Yap",
                    f"«{kart.hizmet_kodu} — {kart.hizmet_adi}» yeniden aktifleştirilsin mi?",
                    parent=app,
                ):
                    return
                HizmetService.aktif_yap(hid)
        except Exception as exc:
            messagebox.showerror("Durum", str(exc), parent=app)
            return
        listeyi_yenile()

    def fatura():
        hid = secili()
        if hid is None:
            return
        dlg = HizmetFaturaDialog(app, hizmet_turu=hizmet_turu, hizmet_id=hid)
        app.wait_window(dlg)

    fatura_etiket = (
        "HİZMET ALIŞ (GİDER) FATURASI" if gider_mi else "HİZMET SATIŞ (GELİR) FATURASI"
    )
    butonlar = ttk.Frame(app.icerik)
    butonlar.pack(fill="x", pady=6)
    ttk.Button(butonlar, text="Yeni Kart", command=yeni).pack(side="left", padx=(0, 6))
    ttk.Button(butonlar, text="Düzenle", command=duzenle).pack(side="left", padx=6)
    ttk.Button(butonlar, text="Hareketler", command=hareketler).pack(side="left", padx=6)
    ttk.Button(butonlar, text="Sil", command=sil).pack(side="left", padx=6)
    ttk.Button(butonlar, text="Pasif Yap / Aktif Yap", command=aktif_pasif).pack(
        side="left", padx=6
    )
    ttk.Button(butonlar, text=fatura_etiket, command=fatura).pack(side="left", padx=6)
    ttk.Button(butonlar, text="Yenile", command=listeyi_yenile).pack(side="left", padx=6)

    arama.bind("<KeyRelease>", lambda _e: listeyi_yenile())
    durum_filtre.bind("<<ComboboxSelected>>", lambda _e: listeyi_yenile())
    if sinif_filtre:
        sinif_filtre.bind("<<ComboboxSelected>>", lambda _e: listeyi_yenile())
    tablo.bind("<Double-1>", lambda _e: duzenle())
    listeyi_yenile()


class HizmetHareketlerDialog(tk.Toplevel):
    """Yalnız hareket inceleme — kart düzenlemez, belge silmez."""

    def __init__(self, parent, hizmet_id: int):
        super().__init__(parent)
        self.hizmet_id = int(hizmet_id)
        kart = HizmetService.getir(self.hizmet_id)
        ad = f"{kart.hizmet_kodu} — {kart.hizmet_adi}" if kart else str(hizmet_id)
        self.title(f"Hizmet hareketleri — {ad}")
        self.geometry("860x480")
        self.minsize(720, 400)
        self.transient(parent)
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        ttk.Label(
            self,
            text="Bu pencere yalnızca hareketleri gösterir; tutar/vergi yeniden hesaplanmaz.",
            foreground="#555",
        ).pack(anchor="w", padx=12, pady=(10, 4))
        cerceve = ttk.Frame(self, padding=12)
        cerceve.pack(fill="both", expand=True)
        self.tablo = ttk.Treeview(
            cerceve,
            columns=("tarih", "tur", "belge", "miktar", "fiyat", "tutar", "aciklama"),
            show="headings",
            height=16,
        )
        for k, b, w in (
            ("tarih", "Tarih", 90),
            ("tur", "Hareket", 130),
            ("belge", "Belge", 120),
            ("miktar", "Miktar", 80),
            ("fiyat", "Birim fiyat", 100),
            ("tutar", "Tutar", 100),
            ("aciklama", "Açıklama", 220),
        ):
            self.tablo.heading(k, text=b)
            self.tablo.column(k, width=w, anchor="w")
        kaydir = ttk.Scrollbar(cerceve, orient="vertical", command=self.tablo.yview)
        self.tablo.configure(yscrollcommand=kaydir.set)
        self.tablo.pack(side="left", fill="both", expand=True)
        kaydir.pack(side="right", fill="y")
        alt = ttk.Frame(self, padding=(12, 0, 12, 12))
        alt.pack(fill="x")
        ttk.Button(alt, text="Yenile", command=self._yenile).pack(side="left")
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        self._yenile()

    def _yenile(self):
        from database.islem_siralama import hizmet_hareketleri
        from islem_liste_sira_ui import gorunum_al, gorunum_ver

        gorunum = gorunum_al(self.tablo)
        for item in self.tablo.get_children():
            self.tablo.delete(item)
        for h in hizmet_hareketleri(self.hizmet_id):
            self.tablo.insert(
                "",
                "end",
                iid=str(h.id),
                values=(
                    _tarih(h.tarih),
                    h.hareket_turu,
                    h.belge_no,
                    f"{float(h.miktar or 0):g}",
                    _para(h.birim_fiyat),
                    _para(h.tutar),
                    h.aciklama or "",
                ),
            )
        gorunum_ver(self.tablo, gorunum)


class HizmetKartiDialog(tk.Toplevel):
    """Hizmet kartı düzenleme — Kaydet / Vazgeç. Hareketler ayrı pencerede."""

    def __init__(self, parent, hizmet_turu="GIDER", hizmet_id=None):
        super().__init__(parent)
        self.hizmet_turu = (hizmet_turu or "GIDER").upper()
        self.hizmet_id = hizmet_id
        self.result = None
        etiket = "Gider" if self.hizmet_turu == "GIDER" else "Gelir"
        self.title(
            f"{etiket} Hizmet Kartı" + (" — Düzenle" if hizmet_id else " — Yeni")
        )
        self.geometry("920x680")
        self.minsize(860, 600)
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)

        mevcut = HizmetService.getir(hizmet_id) if hizmet_id else None

        kayit = ttk.Frame(self, padding=(12, 8))
        kayit.pack(side="bottom", fill="x")
        fatura_etiket = (
            "HİZMET ALIŞ (GİDER) FATURASI"
            if self.hizmet_turu == "GIDER"
            else "HİZMET SATIŞ (GELİR) FATURASI"
        )
        ttk.Button(kayit, text=fatura_etiket, command=self.fatura_ac).pack(side="left")
        if self.hizmet_id:
            ttk.Button(kayit, text="Sil", command=self.sil).pack(side="left", padx=(10, 0))
        ttk.Button(kayit, text="Vazgeç", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(kayit, text="Kaydet", width=14, command=self.kaydet).pack(side="right")

        ust = ttk.Frame(self, padding=12)
        ust.pack(fill="both", expand=True)

        form = ttk.LabelFrame(ust, text="Hizmet bilgileri", padding=10)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)

        self.alanlar = {}
        self._sinif_etiket_kod = {etiket: kod for kod, etiket in GIDER_SINIFLARI}
        self._sinif_kod_etiket = {kod: etiket for kod, etiket in GIDER_SINIFLARI}
        self._kod_otomatik = not bool(hizmet_id)

        ttk.Label(form, text="Hizmet kodu *").grid(row=0, column=0, sticky="w", pady=3, padx=4)
        self.alanlar["hizmet_kodu"] = ttk.Entry(form, width=18)
        self.alanlar["hizmet_kodu"].grid(row=0, column=1, sticky="w", padx=4, pady=3)

        ttk.Label(form, text="Hizmet adı *").grid(row=0, column=2, sticky="w", pady=3, padx=4)
        self.alanlar["hizmet_adi"] = ttk.Entry(form, width=36)
        self.alanlar["hizmet_adi"].grid(row=0, column=3, sticky="ew", padx=4, pady=3)

        satir = 1
        if self.hizmet_turu == "GIDER":
            ttk.Label(form, text="Gider sınıfı *").grid(
                row=satir, column=0, sticky="w", pady=3, padx=4
            )
            self.alanlar["gider_sinifi"] = ttk.Combobox(
                form,
                values=[e for _, e in GIDER_SINIFLARI],
                width=26,
                state="readonly",
            )
            self.alanlar["gider_sinifi"].grid(row=satir, column=1, columnspan=3, sticky="w", padx=4, pady=3)
            self.alanlar["gider_sinifi"].set(self._sinif_kod_etiket["ISLETME"])
            self.alanlar["gider_sinifi"].bind("<<ComboboxSelected>>", self._sinif_degisti)
            satir += 1

        ttk.Label(form, text="Birim").grid(row=satir, column=0, sticky="w", pady=3, padx=4)
        self.alanlar["birim"] = ttk.Combobox(form, values=list(HIZMET_BIRIMLERI), width=16)
        self.alanlar["birim"].grid(row=satir, column=1, sticky="w", padx=4, pady=3)
        self.alanlar["birim"].set("Adet")

        ttk.Label(form, text="KDV %").grid(row=satir, column=2, sticky="w", pady=3, padx=4)
        self.alanlar["kdv_orani"] = ttk.Combobox(form, values=list(KDV_ORANLARI), width=10)
        self.alanlar["kdv_orani"].grid(row=satir, column=3, sticky="w", padx=4, pady=3)
        self.alanlar["kdv_orani"].set("20")
        satir += 1

        ttk.Label(form, text="Alış fiyatı").grid(row=satir, column=0, sticky="w", pady=3, padx=4)
        self.alanlar["alis_fiyati"] = ttk.Entry(form, width=16)
        self.alanlar["alis_fiyati"].grid(row=satir, column=1, sticky="w", padx=4, pady=3)

        ttk.Label(form, text="Satış fiyatı").grid(row=satir, column=2, sticky="w", pady=3, padx=4)
        self.alanlar["satis_fiyati"] = ttk.Entry(form, width=16)
        self.alanlar["satis_fiyati"].grid(row=satir, column=3, sticky="w", padx=4, pady=3)
        satir += 1

        muh = ttk.LabelFrame(ust, text="Muhasebe hesap kodları", padding=10)
        muh.pack(fill="x", pady=(8, 0))
        muh.columnconfigure(1, weight=1)
        muh.columnconfigure(3, weight=1)

        ttk.Label(muh, text="Gider muhasebe kodu").grid(row=0, column=0, sticky="w", pady=3, padx=4)
        self.alanlar["muhasebe_gider_kodu"] = ttk.Entry(muh, width=18)
        self.alanlar["muhasebe_gider_kodu"].grid(row=0, column=1, sticky="w", padx=4, pady=3)

        ttk.Label(muh, text="Gelir muhasebe kodu").grid(row=0, column=2, sticky="w", pady=3, padx=4)
        self.alanlar["muhasebe_gelir_kodu"] = ttk.Entry(muh, width=18)
        self.alanlar["muhasebe_gelir_kodu"].grid(row=0, column=3, sticky="w", padx=4, pady=3)

        ttk.Label(muh, text="KDV alış kodu").grid(row=1, column=0, sticky="w", pady=3, padx=4)
        self.alanlar["muhasebe_kdv_alis_kodu"] = ttk.Entry(muh, width=18)
        self.alanlar["muhasebe_kdv_alis_kodu"].grid(row=1, column=1, sticky="w", padx=4, pady=3)

        ttk.Label(muh, text="KDV satış kodu").grid(row=1, column=2, sticky="w", pady=3, padx=4)
        self.alanlar["muhasebe_kdv_satis_kodu"] = ttk.Entry(muh, width=18)
        self.alanlar["muhasebe_kdv_satis_kodu"].grid(row=1, column=3, sticky="w", padx=4, pady=3)

        if self.hizmet_turu == "GIDER":
            from database.models.gider_rapor import (
                GIDER_ANA_GRUPLAR,
                MALIYET_DAVRANISLARI,
                DUZENLILIKLER,
            )

            rapor = ttk.LabelFrame(ust, text="Raporlama", padding=10)
            rapor.pack(fill="x", pady=(8, 0))
            rapor.columnconfigure(1, weight=1)
            rapor.columnconfigure(3, weight=1)
            ana_etiket = [f"{k} — {a}" for k, a, _ in GIDER_ANA_GRUPLAR]
            self._ana_etiket_kod = {f"{k} — {a}": k for k, a, _ in GIDER_ANA_GRUPLAR}
            self._ana_kod_etiket = {k: f"{k} — {a}" for k, a, _ in GIDER_ANA_GRUPLAR}
            ttk.Label(rapor, text="Ana grup").grid(row=0, column=0, sticky="w", padx=4, pady=3)
            self.alanlar["rapor_ana_grup"] = ttk.Combobox(
                rapor, values=[""] + ana_etiket, width=36, state="readonly"
            )
            self.alanlar["rapor_ana_grup"].grid(row=0, column=1, sticky="w", padx=4, pady=3)
            ttk.Label(rapor, text="Sonuç yeri").grid(row=0, column=2, sticky="w", padx=4, pady=3)
            self.alanlar["sonuc_yeri"] = ttk.Combobox(
                rapor, values=["", "O — Faaliyet", "F — Finansman"], width=18, state="readonly"
            )
            self.alanlar["sonuc_yeri"].grid(row=0, column=3, sticky="w", padx=4, pady=3)
            ttk.Label(rapor, text="Davranış").grid(row=1, column=0, sticky="w", padx=4, pady=3)
            self.alanlar["maliyet_davranisi"] = ttk.Combobox(
                rapor, values=[""] + [e for _, e in MALIYET_DAVRANISLARI], width=16, state="readonly"
            )
            self.alanlar["maliyet_davranisi"].grid(row=1, column=1, sticky="w", padx=4, pady=3)
            self._dav_etiket_kod = {e: k for k, e in MALIYET_DAVRANISLARI}
            self._dav_kod_etiket = {k: e for k, e in MALIYET_DAVRANISLARI}
            ttk.Label(rapor, text="Düzenlilik").grid(row=1, column=2, sticky="w", padx=4, pady=3)
            self.alanlar["duzenlilik"] = ttk.Combobox(
                rapor, values=[""] + [e for _, e in DUZENLILIKLER], width=16, state="readonly"
            )
            self.alanlar["duzenlilik"].grid(row=1, column=3, sticky="w", padx=4, pady=3)
            self._duz_etiket_kod = {e: k for k, e in DUZENLILIKLER}
            self._duz_kod_etiket = {k: e for k, e in DUZENLILIKLER}
            ttk.Label(
                rapor,
                text="Boş rapor alanları «Sınıflandırılmamış» olarak kalır; onaylı eski evrak yeniden yazılmaz.",
                foreground="#555",
            ).grid(row=2, column=0, columnspan=4, sticky="w", padx=4, pady=(4, 0))

        ttk.Label(form, text="Açıklama").grid(row=satir, column=0, sticky="w", pady=3, padx=4)
        self.alanlar["aciklama"] = ttk.Entry(form)
        self.alanlar["aciklama"].grid(row=satir, column=1, columnspan=3, sticky="ew", padx=4, pady=3)
        satir += 1
        self.aktif_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(form, text="Aktif", variable=self.aktif_var).grid(
            row=satir, column=0, columnspan=2, sticky="w", padx=4, pady=3
        )

        if mevcut:
            self.alanlar["hizmet_kodu"].insert(0, mevcut.hizmet_kodu or "")
            self.alanlar["hizmet_adi"].insert(0, mevcut.hizmet_adi or "")
            if "gider_sinifi" in self.alanlar:
                self.alanlar["gider_sinifi"].set(
                    self._sinif_kod_etiket.get(
                        (mevcut.gider_sinifi or "ISLETME").upper(),
                        self._sinif_kod_etiket["ISLETME"],
                    )
                )
            self.alanlar["birim"].set(mevcut.birim or "Adet")
            self.alanlar["kdv_orani"].set(f"{float(mevcut.kdv_orani or 0):g}")
            self.alanlar["alis_fiyati"].insert(0, f"{Decimal(str(mevcut.alis_fiyati or 0)):g}")
            self.alanlar["satis_fiyati"].insert(0, f"{Decimal(str(mevcut.satis_fiyati or 0)):g}")
            self.alanlar["muhasebe_gider_kodu"].insert(0, mevcut.muhasebe_gider_kodu or "")
            self.alanlar["muhasebe_gelir_kodu"].insert(0, mevcut.muhasebe_gelir_kodu or "")
            self.alanlar["muhasebe_kdv_alis_kodu"].insert(0, mevcut.muhasebe_kdv_alis_kodu or "")
            self.alanlar["muhasebe_kdv_satis_kodu"].insert(0, mevcut.muhasebe_kdv_satis_kodu or "")
            self.alanlar["aciklama"].insert(0, mevcut.aciklama or "")
            self.aktif_var.set(bool(mevcut.aktif))
            if "rapor_ana_grup" in self.alanlar:
                self.alanlar["rapor_ana_grup"].set(
                    self._ana_kod_etiket.get((mevcut.rapor_ana_grup or "").upper(), "")
                )
                sy = (mevcut.sonuc_yeri or "").upper()
                self.alanlar["sonuc_yeri"].set(
                    "O — Faaliyet" if sy == "O" else ("F — Finansman" if sy == "F" else "")
                )
                self.alanlar["maliyet_davranisi"].set(
                    self._dav_kod_etiket.get((mevcut.maliyet_davranisi or "").upper(), "")
                )
                self.alanlar["duzenlilik"].set(
                    self._duz_kod_etiket.get((mevcut.duzenlilik or "").upper(), "")
                )
        else:
            self._kodu_yenile()
            self.alanlar["alis_fiyati"].insert(0, "0")
            self.alanlar["satis_fiyati"].insert(0, "0")

        self.alanlar["hizmet_kodu"].bind("<Key>", lambda _e: setattr(self, "_kod_otomatik", False))

        har_f = ttk.LabelFrame(ust, text="Hizmet hareketleri", padding=8)
        har_f.pack(fill="both", expand=True, pady=(10, 0))
        arac = ttk.Frame(har_f)
        arac.pack(fill="x", pady=(0, 4))
        ttk.Button(arac, text="Yenile", command=self.hareketleri_yenile).pack(side="right")
        ttk.Label(
            arac,
            text="Fatura / iade belgelerinden gelen hareketler burada listelenir.",
            foreground="#555",
        ).pack(side="left")

        cerceve = ttk.Frame(har_f)
        cerceve.pack(fill="both", expand=True)
        self.hareket_tablo = ttk.Treeview(
            cerceve,
            columns=("tarih", "tur", "belge", "miktar", "fiyat", "tutar", "aciklama"),
            show="headings",
            height=10,
        )
        for k, b, w in (
            ("tarih", "Tarih", 90),
            ("tur", "Hareket", 130),
            ("belge", "Belge", 120),
            ("miktar", "Miktar", 80),
            ("fiyat", "Birim fiyat", 100),
            ("tutar", "Tutar", 100),
            ("aciklama", "Açıklama", 220),
        ):
            self.hareket_tablo.heading(k, text=b)
            self.hareket_tablo.column(k, width=w, anchor="w")
        kaydir = ttk.Scrollbar(cerceve, orient="vertical", command=self.hareket_tablo.yview)
        self.hareket_tablo.configure(yscrollcommand=kaydir.set)
        self.hareket_tablo.pack(side="left", fill="both", expand=True)
        kaydir.pack(side="right", fill="y")
        try:
            from treeview_excel_cizgi import tabloya_izgara_bagla

            self.hareket_tablo.after_idle(
                lambda: tabloya_izgara_bagla(
                    self, self.hareket_tablo, bag_adi="hizmet_hareket"
                )
            )
        except Exception:
            pass
        self.hareket_tablo.bind("<Double-1>", self._hareket_dekont_ac)
        self.hareketleri_yenile()

    def _hareket_dekont_ac(self, _e=None):
        sec = self.hareket_tablo.selection()
        if not sec:
            return
        vals = self.hareket_tablo.item(sec[0], "values") or ()
        tur = str(vals[1] if len(vals) > 1 else "")
        belge = str(vals[2] if len(vals) > 2 else "")
        if tur == "CARİ DEKONT":
            from cari_dekont_ui import dekont_evragi_ac
            from database.cari_dekont_service import CariDekontService

            try:
                dekont_evragi_ac(self, CariDekontService.dekont_id_bul(belge_no=belge))
            except ValueError as hata:
                messagebox.showerror("Dekont", str(hata), parent=self)
            return
        if "BANKA DEKONT" not in tur.upper():
            return
        from database.banka_dekont_service import BankaDekontService
        from banka_dekont_ui import banka_dekont_formu_ac

        hedef = BankaDekontService.belge_ile_id(belge)
        if hedef:
            banka_dekont_formu_ac(self, dekont_id=hedef, yenile_cb=self.hareketleri_yenile)

    def _secili_gider_sinifi_kodu(self):
        if "gider_sinifi" not in self.alanlar:
            return None
        return self._sinif_etiket_kod.get(self.alanlar["gider_sinifi"].get())

    def _kodu_yenile(self):
        if not self._kod_otomatik:
            return
        kod = HizmetService.otomatik_kod(
            self.hizmet_turu, self._secili_gider_sinifi_kodu()
        )
        self.alanlar["hizmet_kodu"].delete(0, "end")
        self.alanlar["hizmet_kodu"].insert(0, kod)

    def _sinif_degisti(self, _event=None):
        if not self.hizmet_id:
            self._kod_otomatik = True
            self._kodu_yenile()

    def hareketleri_yenile(self):
        from database.islem_siralama import hizmet_hareketleri
        from islem_liste_sira_ui import gorunum_al, gorunum_ver

        gorunum = gorunum_al(self.hareket_tablo)
        for item in self.hareket_tablo.get_children():
            self.hareket_tablo.delete(item)
        if not self.hizmet_id:
            return
        for h in hizmet_hareketleri(self.hizmet_id):
            self.hareket_tablo.insert(
                "",
                "end",
                iid=str(h.id),
                values=(
                    _tarih(h.tarih),
                    h.hareket_turu,
                    h.belge_no,
                    f"{float(h.miktar or 0):g}",
                    _para(h.birim_fiyat),
                    _para(h.tutar),
                    h.aciklama or "",
                ),
            )
        gorunum_ver(self.hareket_tablo, gorunum)

    def kaydet(self, sessiz=False):
        veri = {}
        for k, w in self.alanlar.items():
            if k == "gider_sinifi":
                veri[k] = self._secili_gider_sinifi_kodu() or ""
            elif k == "rapor_ana_grup":
                veri[k] = getattr(self, "_ana_etiket_kod", {}).get(w.get(), "") or ""
            elif k == "sonuc_yeri":
                t = (w.get() or "").strip()
                veri[k] = "O" if t.startswith("O") else ("F" if t.startswith("F") else "")
            elif k == "maliyet_davranisi":
                veri[k] = getattr(self, "_dav_etiket_kod", {}).get(w.get(), "") or ""
            elif k == "duzenlilik":
                veri[k] = getattr(self, "_duz_etiket_kod", {}).get(w.get(), "") or ""
            else:
                veri[k] = w.get().strip() if hasattr(w, "get") else ""
        veri["hizmet_turu"] = self.hizmet_turu
        veri["aktif"] = bool(self.aktif_var.get())
        if self.hizmet_id:
            veri["hizmet_id"] = self.hizmet_id
        try:
            self.result = HizmetService.kaydet(veri)
        except ValueError as hata:
            messagebox.showerror("Hizmet", str(hata), parent=self)
            return False
        self.hizmet_id = self.result.id
        if not sessiz:
            messagebox.showinfo(
                "Kaydedildi",
                f"{self.result.hizmet_kodu} — {self.result.hizmet_adi}",
                parent=self,
            )
            self.destroy()
        return True

    def sil(self):
        if not self.hizmet_id:
            messagebox.showinfo("Sil", "Önce kartı kaydedin.", parent=self)
            return

        def _kapat():
            self.result = {"silindi": True}
            self.destroy()

        _hizmet_kart_sil(self, int(self.hizmet_id), kapat=_kapat)

    def fatura_ac(self):
        if not self.hizmet_id:
            if not messagebox.askyesno(
                "Kaydet",
                "Fatura için önce kart kaydedilsin mi?",
                parent=self,
            ):
                return
            if not self.kaydet(sessiz=True):
                return
        dlg = HizmetFaturaDialog(
            self,
            hizmet_turu=self.hizmet_turu,
            hizmet_id=self.hizmet_id,
        )
        self.wait_window(dlg)
        self.hareketleri_yenile()
        self.title(f"{'Gider' if self.hizmet_turu == 'GIDER' else 'Gelir'} Hizmet Kartı — Düzenle")
