"""Stoklar hub — kurumsal sarı/lacivert kartlar, özet ve alt ekranlar."""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from tkinter import messagebox, simpledialog, ttk
from typing import Callable

from satis_tema import (
    ACIK_BG,
    BEYAZ,
    CIZGI,
    HubKart,
    IKINCIL,
    LACIVERT,
    SARI,
    font,
    hub_ust_baslik,
    stil_uygula,
    tk_buton,
    treeview_stil,
)

STOKLAR_HUB_KARTLARI: tuple[tuple[str, str, str], ...] = (
    ("STOK KARTI", "Boş yeni stok kartı; ada göre arayıp mevcut kartı da açabilirsiniz", "kart"),
    ("STOK UYARILARI / SİPARİŞ İHTİYACI", "Tükenen ve kritik ürünler, öneri ve taslak sipariş", "uyari"),
    ("STOK TÜRÜ VE GRUP YÖNETİMİ", "Kart türleri ve Ana / Tali / Alt raporlama grupları (bağımsız)", "grup"),
    ("TOPLU GRUP EŞLEŞTİRME", "Çoklu stok seçimi, ön izleme ve güvenli atama", "toplu_grup"),
    ("STOK GİRİŞ", "Manuel stok giriş fişi", "giris"),
    ("DEPOLAR", "Depo kartları ve depo bakiyeleri", "depo"),
    ("DEPO TRANSFERLERİ", "Kaynak depodan hedef depoya aktarım", "transfer"),
    ("STOK SAYIM FİŞLERİ", "Sayım fişleri listesi, yeni sayım, fark önizleme ve onay", "sayim"),
    ("SARF TÜKETİM FİŞLERİ", "İşletmede kullanılan sarf malzemelerinin tüketim fişleri", "sarf_tuketim"),
    ("KONSİNYE TAKİBİ", "Verilen / alınan konsinye, satış bildirimi ve iade", "konsinye"),
    ("BARKOD / BİRİM", "Barkod basımı ve birim dönüştürücü", "barkod"),
    ("BİRİM DÖNÜŞTÜRÜCÜ", "Ürün seçip birim, fiyat ve barkod tanımları", "birim_donusturucu"),
    ("ETİKET BEKLEYENLER", "Lot etiket baskı kuyruğu ve yeniden basım", "etiket_bekleyen"),
    ("FİYAT VE BİLGİ GÜNCELLEME", "Manuel / formül fiyat, bilgi, muhasebe kodları, Excel", "fiyat"),
    ("STOK BİRLEŞTİR", "Kaynak stoğu hedefe güvenli aktarma", "birlestir"),
    ("STOK PAKET", "Paket tanımlama ve üretim", "paket"),
    ("ÜRETİM", "Reçete, emir, sarf ve mamul girişi", "uretim"),
    ("EXCEL AKTARIM", "İçe/dışa aktarma ve şablonlar", "excel"),
)

RAPOR_GRUPLARI: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    ("Stok Listeleri", (
        ("STOK LİSTESİ", "Arama, filtre, bakiye; seçilen stok kendi kartında açılır", "liste"),
        ("STOK HAREKET DEFTERİ", "Tarih aralığında giriş / çıkış hareketleri", "hareket"),
        ("STOK ENVANTERİ", "Seçilen tarihteki miktar ve maliyet (değerleme)", "envanter"),
        ("STOK VE DEMİRBAŞ RAPORU", "Demirbaş varsayılan; ticari stok ve tümü ayrı. Kayıt yazmaz", "demirbas"),
    )),
    ("Durum ve Hareket", (
        ("STOK DURUMU / KULLANILABİLİR", "Mevcut, bekleyen alış / satış siparişi, depo ve firma toplamı", "durum"),
        ("ÜRÜN HAREKET EKSTRESİ", "Dönem başı, giriş, çıkış, kalan, fiyat ve kaynak evrak", "fiyatli_ekstre"),
        ("DEPO TRANSFER TAKİBİ", "Gönderilen, alınan, yoldaki miktar ve bekleme günü", "transfer"),
    )),
    ("Stok Planlama", (
        ("KRİTİK VE TÜKENEN STOK", "Minimum altı, sıfır ve negatif; satış hızı ve stoksuz kalma geçmişi", "kritik"),
        ("YENİDEN SİPARİŞ ÖNERİSİ", "Satış hızı, hedef gün ve tedarik süresi varsayımıyla öneri", "siparis"),
        ("YAVAŞ / SATILMAYAN STOK", "Son satıştan beri gün, dönem satışı, yeni alım ayrımı", "satilmayan"),
    )),
    ("Değer ve Verimlilik", (
        ("GRUP BAZLI STOK DEĞERİ", "Ana / Tali / Alt grup miktar ve maliyet", "grup"),
        ("STOK YAŞLANDIRMA", "Katman giriş tarihine göre 0–30 … 365+ gün", "yaslandirma"),
        ("DEVİR HIZI / YETERLİLİK", "Günlük hız, yeterlilik günü ve devir oranı", "devir"),
        ("STOK YATIRIM VERİMLİLİĞİ", "Ürün / grup bazında brüt kâr, GMROI, devir ve stokta kalma", "verimlilik"),
        ("STOK KÂR / ZARAR", "Ürün bazında satış, maliyet ve kâr", "kar"),
    )),
    ("Sayım ve Kontrol", (
        ("SAYIM FARKLARI", "Sistem / sayılan farkı, maliyet etkisi ve düzeltme hareketi", "sayim_fark"),
        ("BİRİKEN SAYIM FARKLARI ÖZETİ", "Uygulanmış sayımların giriş / çıkış / net parasal etkisi, manuel işlem takibi", "sayim_ozet"),
        ("STOK TUTARLILIK KONTROLÜ", "Salt okunur: negatif, maliyet, birim, barkod, evrak–hareket uyumu", "tutarlilik"),
    )),
)

RAPOR_KARTLARI: tuple[tuple[str, str, str], ...] = tuple(k for _g, kartlar in RAPOR_GRUPLARI for k in kartlar)

_SIMGELER = ("◎", "▤", "☰", "▸", "⇄", "▣", "◉", "▦", "◇", "◆", "○")


def _menu_isaretle(app):
    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk is not None:
        kabuk.menu_secili_guncelle("stoklar")
        return
    for anahtar, dugme in getattr(app, "menu_dugmeleri", {}).items():
        if anahtar == "stoklar":
            dugme.configure(style="SeciliMenu.TButton")
        elif anahtar == "hizli_satis":
            dugme.configure(style="HizliSatisMenu.TButton")
        else:
            dugme.configure(style="Menu.TButton")


def _nav(app, komut: Callable):
    nav = getattr(app, "nav_ac", None)
    if callable(nav):
        nav(komut)
    else:
        komut()


def _para(tutar) -> str:
    try:
        from ana_panel_tema import para_tr

        return para_tr(tutar)
    except Exception:
        return f"{float(tutar or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih(d) -> str:
    if not d:
        return ""
    if isinstance(d, datetime):
        d = d.date()
    if isinstance(d, date):
        return d.strftime("%d.%m.%Y")
    return str(d)


def _ozet_serit(parent, ozet: dict, app=None):
    serit = tk.Frame(parent, bg=ACIK_BG)
    serit.pack(fill="x", padx=16, pady=(8, 0))
    kartlar = (
        ("Toplam maliyet", _para(ozet.get("toplam_maliyet", 0)), False),
        ("Kritik (sıfır)", ozet.get("kritik_stok", 0), True),
        ("Eksi stok", ozet.get("eksi_stok", 0), True),
        ("Hareketsiz (90g)", ozet.get("hareketsiz_stok", 0), True),
        ("Bugün giriş", _para(ozet.get("bugun_giris", 0)), False),
        ("Bugün çıkış", _para(ozet.get("bugun_cikis", 0)), False),
        ("Aktif kart", ozet.get("aktif_kart", 0), False),
        ("Depo", ozet.get("depo_adet", 0), False),
    )
    for i, (baslik, deger, uyari) in enumerate(kartlar):
        serit.columnconfigure(i, weight=1, uniform="stok_ozet")
        kutu = tk.Frame(serit, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        kutu.grid(row=0, column=i, sticky="nsew", padx=3, pady=4)
        tk.Label(
            kutu, text=baslik, bg=BEYAZ, fg=IKINCIL, font=font(8, root=app), anchor="w"
        ).pack(anchor="w", padx=8, pady=(6, 0))
        uyari_aktif = uyari and str(deger) not in ("0", "0,00")
        tk.Label(
            kutu,
            text=str(deger),
            bg=BEYAZ,
            fg=SARI if uyari_aktif else LACIVERT,
            font=font(13, "bold", app),
            anchor="w",
        ).pack(anchor="w", padx=8, pady=(0, 8))


def _kart_izgara(app, parent, kartlar, komut_haritasi, *, sutun: int = 2):
    ızgara = tk.Frame(parent, bg=ACIK_BG)
    ızgara.pack(fill="both", expand=True, padx=16, pady=16)
    for c in range(sutun):
        ızgara.columnconfigure(c, weight=1, uniform="stok_kart")
    for i, (baslik, aciklama, anahtar) in enumerate(kartlar):
        komut = komut_haritasi.get(anahtar)
        if komut is None:
            continue
        r, c = divmod(i, sutun)
        HubKart(
            ızgara,
            baslik=baslik,
            aciklama=aciklama,
            komut=lambda fn=komut: _nav(app, fn),
            simge=_SIMGELER[i % len(_SIMGELER)],
        ).grid(row=r, column=c, sticky="nsew", padx=8, pady=8)
        ızgara.rowconfigure(r, weight=1, minsize=100)


def _hub_komutlar(app) -> dict[str, Callable]:
    def excel():
        from excel_aktarim_ui import excel_aktarim_hub_goster

        excel_aktarim_hub_goster(
            app,
            modul="stok",
            baslik="STOK — EXCEL VERİ AKTARIM",
            geri_fn=lambda: stoklar_hub_goster(app),
        )

    def giris():
        # Listeye git; kullanıcı satır seçip Stok Girişi kullanır
        app.stok_kartlari_goster()
        messagebox.showinfo(
            "Stok Giriş",
            "Listeden stok seçip alt araç çubuğundaki «Stok Girişi» ile giriş yapın.",
            parent=app,
        )

    return {
        "kart": app.yeni_stok,
        "liste": app.stok_kartlari_goster,
        "uyari": lambda: __import__("stok_uyari_ui", fromlist=["stok_uyari_goster"]).stok_uyari_goster(app),
        "grup": lambda: __import__(
            "stok_tur_grup_yonetim_ui", fromlist=["stok_tur_grup_yonetimi_goster"]
        ).stok_tur_grup_yonetimi_goster(app, sekme="grup"),
        "toplu_grup": lambda: __import__(
            "stok_grup_toplu_ui", fromlist=["stok_grup_toplu_eslestirme_goster"]
        ).stok_grup_toplu_eslestirme_goster(app),
        "giris": giris,
        "depo": lambda: depolar_goster(app),
        "transfer": app.depo_transfer_fisi_goster,
        "sayim": lambda: stok_sayim_goster(app),
        "sarf_tuketim": lambda: __import__("sarf_tuketim_ui", fromlist=["sarf_listesi_goster"]).sarf_listesi_goster(app),
        "konsinye": lambda: __import__(
            "konsinye_ui", fromlist=["konsinye_takibi_goster"]
        ).konsinye_takibi_goster(app),
        "barkod": app.stok_barkod_basimi_goster,
        "birim_donusturucu": lambda: __import__(
            "stok_ui", fromlist=["birim_donusturucu_urun_sec"]
        ).birim_donusturucu_urun_sec(app),
        "etiket_bekleyen": lambda: __import__(
            "lot_etiket_ui", fromlist=["etiket_bekleyenler_goster"]
        ).etiket_bekleyenler_goster(app),
        "fiyat": lambda: __import__(
            "stok_fiyat_bilgi_guncelleme_ui", fromlist=["stok_fiyat_bilgi_guncelleme_goster"]
        ).stok_fiyat_bilgi_guncelleme_goster(app),
        "birlestir": app.stok_birlestir_goster,
        "paket": app.stok_paket_tanimlama_goster,
        "uretim": lambda: __import__("uretim_ui", fromlist=["uretim_hub_goster"]).uretim_hub_goster(app),
        "excel": excel,
        "rapor": lambda: stoklar_raporlar_hub_goster(app),
    }


def stoklar_hub_goster(app) -> None:
    app._icerigi_temizle()
    stil_uygula(root=app)
    _menu_isaretle(app)
    try:
        app.icerik.configure(bg=ACIK_BG)
    except tk.TclError:
        pass

    kok = tk.Frame(app.icerik, bg=ACIK_BG)
    kok.pack(fill="both", expand=True)
    hub_ust_baslik(
        kok,
        baslik="STOKLAR",
        alt_baslik="Kart, depo, transfer, sayım, fiyat, birleştirme ve raporlar",
        app=app,
        geri_komut=lambda: app.sayfa_goster("giris"),
        geri_metin="Ana Menüye Dön",
    )
    ozet = {}
    try:
        from database.stok_hub_service import StokHubService

        ozet = StokHubService.ozet_kartlar()
    except Exception:
        ozet = {}
    _ozet_serit(kok, ozet, app=app)
    from satin_alma_ui import AcilirMenuGrubu, _bolum_basligi, _tekerlegi_bagla
    from ui_pencere import kaydirilabilir_govde

    govde = kaydirilabilir_govde(kok, bg=ACIK_BG)
    app.stok_raporlari_grubu = AcilirMenuGrubu(
        app, govde, "STOK RAPORLARI", RAPOR_KARTLARI, _rapor_komutlar(app), alt_gruplar=RAPOR_GRUPLARI
    )
    _bolum_basligi(app, govde, "Stok İşlemleri")
    _kart_izgara(app, govde, _hub_kartlari_sayili(), _hub_komutlar(app), sutun=2)
    _tekerlegi_bagla(govde)
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: stoklar_hub_goster(app))


def _hub_kartlari_sayili() -> tuple[tuple[str, str, str], ...]:
    try:
        from database.stok_uyari_service import StokUyariService

        sayi = StokUyariService.aktif_sayisi()
    except Exception:
        return STOKLAR_HUB_KARTLARI
    if not sayi.get("toplam"):
        return STOKLAR_HUB_KARTLARI
    ek = (f"Etkin ihtiyaç: {sayi['toplam']} (tükenen {sayi['tukenen']}, kritik {sayi['kritik']}, "
          f"stok girişi yok {sayi.get('giris_yok', 0)})")
    return tuple(
        (f"{b} ({sayi['toplam']})", ek, a) if a == "uyari" else (b, ac, a)
        for b, ac, a in STOKLAR_HUB_KARTLARI
    )


def _rapor_komutlar(app) -> dict[str, Callable]:
    import stok_raporlari_ui as sr
    from fiyatli_stok_ekstresi_ui import fiyatli_stok_ekstresi_goster
    from satin_alma_rapor_ui import yeniden_siparis_onerisi_goster
    from stok_rapor_ui import rapor_hareket, rapor_kar_zarar

    return {
        "liste": app.stok_kartlari_goster,
        "hareket": lambda: rapor_hareket(app),
        "envanter": lambda: sr.degerleme_goster(app),
        "demirbas": lambda: __import__(
            "stok_demirbas_rapor_ui", fromlist=["stok_demirbas_raporu_goster"]
        ).stok_demirbas_raporu_goster(app),
        "durum": lambda: sr.stok_durumu_goster(app),
        "fiyatli_ekstre": lambda: fiyatli_stok_ekstresi_goster(app),
        "transfer": lambda: sr.transfer_takibi_goster(app),
        "kritik": lambda: sr.kritik_tukenen_goster(app),
        "siparis": lambda: yeniden_siparis_onerisi_goster(app, ust=sr._ust),
        "satilmayan": lambda: sr.yavas_satilmayan_goster(app),
        "grup": lambda: sr.degerleme_goster(app, sekme="gruplar"),
        "yaslandirma": lambda: sr.yaslandirma_goster(app),
        "devir": lambda: sr.devir_yeterlilik_goster(app),
        "verimlilik": lambda: sr.yatirim_verimliligi_goster(app),
        "kar": lambda: rapor_kar_zarar(app),
        "sayim_fark": lambda: sr.sayim_farklari_goster(app),
        "sayim_ozet": lambda: sr.sayim_ozeti_goster(app),
        "tutarlilik": lambda: sr.tutarlilik_kontrolu_goster(app),
    }


def stoklar_raporlar_hub_goster(app) -> None:
    from satin_alma_ui import _bolum_basligi, _tekerlegi_bagla
    from satin_alma_ui import _kart_izgara as _grup_izgara
    from ui_pencere import kaydirilabilir_govde

    app._icerigi_temizle()
    stil_uygula(root=app)
    _menu_isaretle(app)
    try:
        app.icerik.configure(bg=ACIK_BG)
    except tk.TclError:
        pass
    kok = tk.Frame(app.icerik, bg=ACIK_BG)
    kok.pack(fill="both", expand=True)
    hub_ust_baslik(
        kok,
        baslik="STOK RAPORLARI",
        alt_baslik="Stok listeleri, durum ve hareket, planlama, değer ve verimlilik, sayım ve kontrol",
        app=app,
        geri_komut=lambda: stoklar_hub_goster(app),
        geri_metin="← Stoklar",
    )
    govde = kaydirilabilir_govde(kok, bg=ACIK_BG)
    komutlar = _rapor_komutlar(app)
    for grup, kartlar in RAPOR_GRUPLARI:
        _bolum_basligi(app, govde, grup)
        _grup_izgara(app, govde, kartlar, komutlar, sutun=3, min_yukseklik=86, pady=6)
    _tekerlegi_bagla(govde)
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: stoklar_raporlar_hub_goster(app))


def _liste_ust(app, baslik, alt, geri, geri_metin: str = "← Stoklar"):
    temizle = getattr(app, "_icerigi_temizle", None)
    if callable(temizle):
        temizle()
    stil_uygula(root=app)
    _menu_isaretle(app)
    try:
        app.icerik.configure(bg=ACIK_BG)
    except tk.TclError:
        pass
    kok = tk.Frame(app.icerik, bg=ACIK_BG)
    kok.pack(fill="both", expand=True)
    hub_ust_baslik(
        kok, baslik=baslik, alt_baslik=alt, app=app, geri_komut=geri, geri_metin=geri_metin
    )
    return kok


def depolar_goster(app) -> None:
    from database.stok_service import StokService
    from sqlalchemy import func, select
    from database.database import get_session
    from database.models.stok import StokLotu

    kok = _liste_ust(
        app,
        "DEPOLAR",
        "Aktif depolar ve lot bazlı toplam miktar / maliyet",
        lambda: stoklar_hub_goster(app),
    )
    cerceve = ttk.Frame(kok)
    cerceve.pack(fill="both", expand=True, padx=16, pady=8)
    tablo = ttk.Treeview(
        cerceve, columns=("ad", "miktar", "maliyet", "kalem"), show="headings"
    )
    treeview_stil(tablo)
    for k, b, w in (
        ("ad", "Depo", 200),
        ("miktar", "Toplam Miktar", 120),
        ("maliyet", "FIFO Değer", 120),
        ("kalem", "Stok Kalemi", 100),
    ):
        tablo.heading(k, text=b)
        tablo.column(k, width=w)
    tablo.pack(side="left", fill="both", expand=True)

    def yenile():
        for i in tablo.get_children():
            tablo.delete(i)
        depolar = list(StokService.depolar())
        with get_session() as session:
            for depo in depolar:
                miktar, maliyet, kalem = session.execute(
                    select(
                        func.coalesce(func.sum(StokLotu.kalan_miktar), 0),
                        func.coalesce(
                            func.sum(StokLotu.kalan_miktar * StokLotu.birim_maliyet), 0
                        ),
                        func.count(func.distinct(StokLotu.stok_id)),
                    ).where(StokLotu.depo_id == depo.id)
                ).one()
                tablo.insert(
                    "",
                    "end",
                    iid=str(depo.id),
                    values=(
                        depo.ad,
                        _para(miktar),
                        _para(maliyet),
                        int(kalem or 0),
                    ),
                )

    def yeni():
        ad = simpledialog.askstring("Yeni Depo", "Depo adı:", parent=app)
        if not ad:
            return
        try:
            StokService.depo_ekle(ad)
        except ValueError as e:
            messagebox.showerror("Depo", str(e), parent=app)
            return
        yenile()

    alt = tk.Frame(kok, bg=ACIK_BG)
    alt.pack(fill="x", padx=16, pady=10)
    tk_buton(alt, "Yeni Depo", yeni, rol="yeni").pack(side="left")
    tk_buton(alt, "Yenile", yenile, rol="ara").pack(side="right")
    yenile()
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: depolar_goster(app))


def _miktar_tr(m) -> str:
    """Miktarı gereksiz sıfırsız, Türkçe ondalıklı yazar (boş = —)."""
    if m is None or m == "":
        return "—"
    try:
        d = Decimal(str(m))
    except Exception:  # noqa: BLE001
        return str(m)
    metin = format(d.quantize(Decimal("0.0001")).normalize(), "f")
    if "." in metin:
        metin = metin.rstrip("0").rstrip(".")
    return metin.replace(".", ",")


def _sayim_fis_detay_penceresi(app, fis_id: int, yenile: Callable[[], None], eylem: str | None = None,
                               sekme: str | None = None):
    """Sayım fişi detayı (sekmeli): satırlar, oluşan stok fişleri, parasal özet, muhasebe durumu, düzelt / sil."""
    from stok_sayim_detay_ui import sayim_fis_detay_penceresi

    return sayim_fis_detay_penceresi(app, fis_id, yenile, eylem, sekme)


def _sayim_onizleme_penceresi(app, on: dict):
    """«Sayımı Uygula» öncesi giriş/çıkış önizlemesi (yalnız SAYILMIŞ satırlar). Dönüş: (pencere, sonuç)."""
    sonuc = {"onay": False}
    pen = tk.Toplevel(app)
    pen.title(f"Sayım Önizleme — {on['fis_no']}")
    pen.geometry("980x560")
    pen.configure(bg=ACIK_BG)
    pen.transient(app)
    tk.Label(
        pen, text=f"{on['fis_no']} · {on['depo']} — oluşacak stok hareketleri (stok henüz DEĞİŞMEDİ)",
        bg=ACIK_BG, font=font(11, "bold", root=pen),
    ).pack(anchor="w", padx=14, pady=(10, 2))
    tk.Label(
        pen,
        text=(f"{on['sayilan_satir']} sayılmış satır fiş kapsamındadır (ekrandaki arama / görünüm ne olursa olsun) · "
              f"{on['hareketli_satir']} satırda giriş/çıkış oluşacak · {on['sayilmayan_satir']} sayılmamış ürün "
              "işlenmez (sıfır kabul edilmez)."),
        bg=ACIK_BG, fg=IKINCIL, wraplength=940, justify="left",
    ).pack(anchor="w", padx=14)
    kolonlar = (
        ("kod", "Kod", 90), ("ad", "Ürün", 230), ("birim", "Birim", 50), ("pc", "PC Miktarı", 75),
        ("sayilan", "Sayılan", 75), ("fark", "Fark", 70), ("yon", "İşlem", 95), ("maliyet", "Birim Maliyet", 90),
        ("tutar", "Fark Tutarı (TL)", 110),
    )
    cer = ttk.Frame(pen)
    cer.pack(fill="both", expand=True, padx=14, pady=8)
    tablo = ttk.Treeview(cer, columns=[k for k, _b, _w in kolonlar], show="headings", selectmode="browse")
    treeview_stil(tablo)
    for k, b, w in kolonlar:
        tablo.heading(k, text=b)
        tablo.column(k, width=w, minwidth=45, anchor="w" if k in ("kod", "ad", "yon") else "e")
    tablo.pack(side="left", fill="both", expand=True)
    ttk.Scrollbar(cer, orient="vertical", command=tablo.yview).pack(side="right", fill="y")
    tablo.tag_configure("eksik", foreground="#B42318")
    for r in on["satirlar"]:
        tutar = "Maliyet yok" if r["fark_tutari"] is None and r["fark"] != 0 else (
            "" if r["fark_tutari"] is None else ("+" if r["fark_tutari"] > 0 else "") + _para(r["fark_tutari"]))
        tablo.insert("", "end", tags=("eksik",) if r["maliyet_eksik"] else (), values=(
            r["urun_kodu"], r["urun_adi"], r["birim"], _miktar_tr(r["sistem_miktar"]), _miktar_tr(r["sayilan_miktar"]),
            _miktar_tr(r["fark"]), r["yon"], _para(r["birim_maliyet"]) if r["birim_maliyet"] is not None else "", tutar))
    net = on["net_fark"]
    ozet = tk.Frame(pen, bg="#F3F6FA", highlightbackground="#C9D3E0", highlightthickness=1)
    ozet.pack(fill="x", padx=14)
    tk.Label(ozet, text=f"Toplam Sayım Giriş Tutarı: {_para(on['giris_tutari'])} TL", bg="#F3F6FA", fg="#1B6B3A",
             font=font(10, "bold", root=pen)).pack(side="left", padx=10, pady=5)
    tk.Label(ozet, text=f"Toplam Sayım Çıkış Tutarı: {_para(on['cikis_tutari'])} TL", bg="#F3F6FA", fg="#B42318",
             font=font(10, "bold", root=pen)).pack(side="left", padx=10)
    tk.Label(ozet, text=f"NET SAYIM FARKI: {'+' if net > 0 else ''}{_para(net)} TL", bg="#F3F6FA", fg=LACIVERT,
             font=font(13, "bold", root=pen)).pack(side="left", padx=10)
    if on["engeller"]:
        tk.Label(pen, text="Uygulanamaz: " + " ".join(on["engeller"]), bg="#fdecea", fg="#B42318", wraplength=940,
                 justify="left", padx=8, pady=4).pack(fill="x", padx=14, pady=(6, 0))
    tk.Label(pen, text="Bilgi amaçlıdır: Sayımı Uygula yalnız stok/maliyet hareketi üretir; genel muhasebe, gelir-gider, "
                       "kasa veya banka kaydı oluşturmaz.", bg=ACIK_BG, fg=IKINCIL, wraplength=940,
             justify="left").pack(anchor="w", padx=14, pady=(6, 0))
    alt = tk.Frame(pen, bg=ACIK_BG)
    alt.pack(fill="x", padx=14, pady=10)

    def onayla():
        sonuc["onay"] = True
        pen.destroy()

    uygula_btn = tk_buton(alt, "Uygula ve Stoğa Yansıt", onayla, rol="kaydet")
    uygula_btn.pack(side="left")
    if on["engeller"]:
        uygula_btn.configure(state="disabled")
    tk_buton(alt, "Vazgeç", pen.destroy, rol="ara").pack(side="right")
    pen.tablo = tablo
    return pen, sonuc


def _sayim_onizleme_onayla(app, on: dict) -> bool:
    pen, sonuc = _sayim_onizleme_penceresi(app, on)
    try:
        pen.grab_set()
    except tk.TclError:
        pass
    app.wait_window(pen)
    return bool(sonuc["onay"])


def stok_sayim_goster(app):
    """Stok Sayım Fişleri: önce kaydedilmiş fişlerin geniş listesi; yeni / taslak fiş ayrı belge formunda."""
    from stok_sayim_liste_ui import sayim_fis_listesi_goster

    return sayim_fis_listesi_goster(app)


def kritik_eksi_stok_raporu(app) -> None:
    from stok_raporlari_ui import kritik_tukenen_goster

    kritik_tukenen_goster(app)


def grup_ozet_raporu(app) -> None:
    from stok_raporlari_ui import degerleme_goster

    degerleme_goster(app, sekme="gruplar")
