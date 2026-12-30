"""Ana panel kabuğu (sol menü / üst bar / durum) ve giriş dashboard UI."""

from __future__ import annotations

import time
import tkinter as tk
from datetime import date, datetime, timedelta
from decimal import Decimal
from tkinter import messagebox, ttk
from typing import Any, Callable

from ana_panel_tema import (
    ACIK_BG,
    BASARI,
    BEYAZ,
    CIZGI,
    FIRMA_ADI,
    FIRMA_KISA,
    FONT_ALT,
    FONT_KUCUK,
    FONT_MENU,
    FONT_MENU_BOLD,
    FONT_SIDEBAR,
    FONT_UI,
    FONT_UI_BOLD,
    KOYU_LACIVERT,
    LACIVERT,
    LACIVERT_HOVER,
    METIN,
    METIN_ACIK,
    PASIF,
    SARI,
    SARI_HOVER,
    SOL_MENU_GENISLIK,
    UYARI,
    para_tr,
    sayi_tr,
)

# (etiket, anahtar, simge, vurgulu)
MENU_OGELERI: tuple[tuple[str, str, str, bool], ...] = (
    ("Giriş Ekranı", "giris", ">", False),
    ("Hızlı Satış", "hizli_satis", "*", True),
    ("Satışlar", "satislar", "+", False),
    ("Satın Alma", "satin_alma", "v", False),
    ("Stoklar", "stoklar", "#", False),
    ("Aktivite", "aktivite", "A", False),
    ("Finans", "finans", "$", False),
    ("Gelir ve Giderler", "gelir_gider", "+/-", False),
    ("Personel", "personel", "P", False),
    ("Genel Muhasebe", "genel_muhasebe", "=", False),
    ("Çek ve Senet", "cek_senet", "~", False),
    ("Özet Tablolar", "ozet_tablolar", "[]", False),
    ("Bütçe", "butce", "B", False),
    ("Proje Takip", "proje_takip", "Pj", False),
    ("Raporlar", "raporlar", "R", False),
    ("Kullanıcı ve Firma Yönetimi", "sistem", "@", False),
    ("Servis ve Sistem Kontrolü", "servis", "!", False),
    ("Ayarlar", "ayarlar", "...", False),
)

MODUL_KARTLARI: tuple[tuple[str, str, str, str], ...] = (
    ("Hızlı Satış", "hizli_satis", "*", "Barkodlu anlık satış ve tahsilat ekranı."),
    ("Satışlar", "satislar", "+", "Faturalar, irsaliyeler, siparişler ve müşteri işlemleri."),
    ("Satın Alma", "satin_alma", "v", "Tedarikçi faturaları, sipariş ve irsaliye yönetimi."),
    ("Stoklar", "stoklar", "#", "Stok kartları, depo, barkod ve fiyat işlemleri."),
    ("Aktivite", "aktivite", "A", "Görevler, sevkiyat ve dış işler."),
    ("Finans", "finans", "$", "Kasa, banka ve nakit akışı işlemleri."),
    ("Gelir ve Giderler", "gelir_gider", "+/-", "Gelir / gider kayıtları ve takibi."),
    ("Genel Muhasebe", "genel_muhasebe", "=", "Hesap planı, fişler ve muhasebe entegrasyonu."),
    ("Raporlar", "raporlar", "R", "Satış, stok, finans ve özet raporlara hızlı erişim."),
)

# Sol menüde aşağı açılan gruplar: ana anahtar -> (etiket, alt anahtar, yetki kodları)
MENU_ALT_OGELERI: dict[str, tuple[tuple[str, str, tuple[str, ...]], ...]] = {
    # Satışlar: anahtar, uygulamadaki mevcut ekranın metot adıdır. Listeler Satışlar ekranında açılır;
    # SATIS_PENCERELERI ayrı pencere (Toplevel) açar, ekran değiştirmez.
    "finans": (
        ("Kasalar", "kasalar_sayfasi_ac", ("finans_goruntuleme", "goruntuleme")),
        ("Tahsilat Makbuzları", "tahsilat_makbuzlari_ac", ("finans_goruntuleme", "goruntuleme")),
        ("Ödeme Makbuzları", "odeme_makbuzlari_ac", ("finans_goruntuleme", "goruntuleme")),
        ("Bankalar", "bankalar_sayfasi_ac", ("finans_goruntuleme", "goruntuleme")),
        ("Banka Hareketleri", "banka_hareketleri_ac", ("finans_goruntuleme", "goruntuleme")),
    ),
    "satislar": (
        ("Satış Faturaları", "hizli_fatura_ac", ("satis_goruntuleme", "goruntuleme", "satis_duzenleme", "yeni_kayit")),
        ("Satış İade Faturaları", "satis_iade_faturalari_goster",
         ("satis_goruntuleme", "goruntuleme", "satis_duzenleme", "yeni_kayit")),
        ("Belgeden Satış Faturası Oluştur", "belgeden_satis_faturasi_olustur",
         ("satis_goruntuleme", "goruntuleme", "satis_duzenleme", "yeni_kayit")),
        ("Alınan Siparişler", "satis_siparisi_yeni_ac", ("satis_goruntuleme", "goruntuleme", "satis_duzenleme", "yeni_kayit")),
        ("Teklifler", "teklifler_hub_ac", ("satis_goruntuleme", "goruntuleme", "satis_duzenleme", "yeni_kayit")),
        ("Sorulan Ürünler", "sorulan_urunler", ("satis_goruntuleme", "goruntuleme")),
        ("Müşteri Kartları", "cariler_goster", ("cari_duzenleme", "cari_goruntuleme", "satis_goruntuleme",
                                                  "goruntuleme")),
        ("Yeni Müşteri Kartı", "musteri_karti_ac", ("cari_duzenleme", "cari_goruntuleme", "satis_goruntuleme",
                                                  "goruntuleme")),
        ("Genel Cari Kartlar", "genel_cariler_goster", ("cari_duzenleme", "cari_goruntuleme", "goruntuleme")),
        ("Diğer Cari Listesi", "diger_cariler_goster", ("cari_duzenleme", "cari_goruntuleme", "goruntuleme")),
    ),
    "satin_alma": (
        ("Alış Faturası", "alis_faturasi_yeni", ("alis_fatura_duzenleme", "alis_duzenleme", "yeni_kayit")),
        ("Alış Siparişi", "alis_siparisi_yeni", ("alis_siparis_duzenleme", "alis_duzenleme", "yeni_kayit")),
        ("Satın Alma Talepleri", "satin_alma_talebi_yeni",
         ("alis_talep_duzenleme", "alis_talep_goruntuleme", "alis_talep_onay", "alis_duzenleme")),
        ("Tedarikçi Kartları", "tedarikci_kartlari_goster", ("cari_duzenleme", "cari_goruntuleme", "alis_goruntuleme",
                                                       "goruntuleme")),
        ("Sorulan Ürünler", "sorulan_urunler", ("satis_goruntuleme", "alis_goruntuleme", "goruntuleme")),
        ("Raporlar — Alışlar", "giris_alis_raporu_ac",
         ("alis_goruntuleme", "alis_duzenleme", "goruntuleme")),
        ("Raporlar — Ödemeler ve cari işlemler", "giris_odeme_raporu_ac",
         ("finans_goruntuleme", "alis_goruntuleme", "goruntuleme")),
    ),
    "aktivite": (
        ("Aktivite Listesi", "aktivite_listesi_ac", ("satis_goruntuleme", "goruntuleme")),
        ("Hatırlatma Notları", "aktivite_hatirlatma_ac", ("satis_goruntuleme", "goruntuleme")),
        ("Dış İşler", "aktivite_dis_isler_ac", ("satis_goruntuleme", "goruntuleme")),
        ("Günlük Sefer / Rota", "aktivite_sefer_ac", ("satis_goruntuleme", "goruntuleme")),
        ("Arızalı Ürün / Servis Takibi", "aktivite_servis_ac",
         ("satis_goruntuleme", "goruntuleme", "satis_duzenleme")),
    ),
    "personel": (
        ("Personel Kartları", "personel_kartlari_ac", ("personel_goruntuleme", "personel_duzenleme", "goruntuleme")),
        ("Personel Listesi", "personel_listesi_ac", ("personel_goruntuleme", "personel_duzenleme", "goruntuleme")),
        ("Özlük Dosyaları", "ozluk_dosyalari_ac", ("personel_goruntuleme", "personel_duzenleme", "goruntuleme")),
        ("Puantaj ve İzinler", "puantaj_izinler_ac", ("personel_goruntuleme", "personel_duzenleme", "goruntuleme")),
        ("Maaş ve Bordro Takibi", "maas_bordro_ac", ("personel_finans_goruntuleme", "personel_finans_duzenleme", "finans_goruntuleme")),
        ("Avans ve Personel Ödemeleri", "avans_odeme_ac", ("personel_finans_goruntuleme", "personel_finans_duzenleme", "finans_goruntuleme")),
        ("Personel Masrafları", "personel_masraf_ac", ("personel_finans_goruntuleme", "personel_finans_duzenleme", "finans_goruntuleme")),
        ("SGK ve Beyan Takibi", "sgk_beyan_ac", ("personel_sgk_goruntuleme", "personel_sgk_duzenleme", "personel_goruntuleme")),
        ("Ölçme / Prim", "olcme_prim_ac", ("personel_goruntuleme", "personel_duzenleme", "personel_performans", "personel_prim_goruntuleme", "goruntuleme")),
        ("Performans ve Kariyer", "performans_kariyer_ac", ("personel_goruntuleme", "personel_duzenleme", "personel_performans", "goruntuleme")),
        ("Ücret ve Kazanç Dağıtımı", "ucret_kazanc_ac", ("personel_finans_goruntuleme", "personel_prim_goruntuleme", "personel_finans_duzenleme")),
        ("Personel Raporları", "personel_rapor_ac", ("personel_goruntuleme", "goruntuleme")),
        ("Personel Formları", "personel_form_ac", ("personel_goruntuleme", "personel_duzenleme", "goruntuleme")),
        ("Personel Ayarları", "personel_ayar_ac", ("personel_ayar", "sistem_ayarlari", "personel_duzenleme")),
    ),
    "butce": (
        ("Yeni Bütçe", "butce_yeni_ac", ("finans_goruntuleme", "satis_goruntuleme", "goruntuleme")),
        ("Bütçe Listesi", "butce_liste_ac", ("finans_goruntuleme", "satis_goruntuleme", "goruntuleme")),
        ("Bütçe Gerçekleşen", "butce_gerceklesen_ac", ("finans_goruntuleme", "satis_goruntuleme", "goruntuleme")),
        ("Nakit Bütçesi", "butce_nakit_ac", ("finans_goruntuleme", "goruntuleme")),
        ("Raporlar", "butce_raporlar_ac", ("finans_goruntuleme", "satis_goruntuleme", "goruntuleme")),
        ("Ayarlar", "butce_ayarlar_ac", ("finans_goruntuleme", "sistem_ayarlari", "goruntuleme")),
    ),
    "proje_takip": (
        ("Yeni Proje", "proje_yeni_ac", ("finans_goruntuleme", "satis_goruntuleme", "goruntuleme")),
        ("Proje Listesi", "proje_liste_ac", ("finans_goruntuleme", "satis_goruntuleme", "goruntuleme")),
        ("Proje Hareketleri", "proje_hareket_ac", ("finans_goruntuleme", "satis_goruntuleme", "goruntuleme")),
        ("Raporlar", "proje_rapor_ac", ("finans_goruntuleme", "satis_goruntuleme", "goruntuleme")),
        ("Ayarlar", "proje_ayar_ac", ("finans_goruntuleme", "sistem_ayarlari", "goruntuleme")),
    ),
}
SATIS_PENCERELERI = frozenset({"musteri_karti_ac"})

HIZLI_ISLEMLER: tuple[tuple[str, str], ...] = (
    ("Yeni Satış", "yeni_satis"),
    ("Yeni Tahsilat", "yeni_tahsilat"),
    ("Yeni Ödeme", "yeni_odeme"),
    ("Yeni Alış Siparişi", "yeni_alis_siparis"),
    ("Müşteri Kartı Aç", "musteri_karti"),
    ("Stok Sorgula", "stok_sorgula"),
    ("Fiyat Gör", "fiyat_gor"),
    ("Barkodlu Satış", "barkodlu_satis"),
    ("Gün Sonu Özeti", "gun_sonu"),
)


class SolMenuDugme(tk.Frame):
    """Lacivert sol menü satırı — ttk style= uyumluluğu için configure(style=...)."""

    def __init__(
        self,
        parent,
        *,
        etiket: str,
        anahtar: str,
        simge: str,
        vurgulu: bool,
        komut: Callable[[], None],
        girinti: int = 0,
        **kwargs,
    ):
        super().__init__(parent, bg=LACIVERT, highlightthickness=0, **kwargs)
        self.anahtar = anahtar
        self._etiket = etiket
        self._varsayilan_vurgulu = vurgulu
        self.vurgulu = vurgulu
        self._komut = komut
        self._aktif = False
        self._hover = False
        self._pasif_gizli = False

        self.accent = tk.Frame(self, width=4, bg=LACIVERT, highlightthickness=0)
        self.accent.pack(side="left", fill="y")
        self.inner = tk.Frame(self, bg=LACIVERT, highlightthickness=0)
        self.inner.pack(side="left", fill="both", expand=True)

        self.lbl_simge = tk.Label(
            self.inner,
            text=simge,
            font=FONT_MENU,
            fg=SARI if vurgulu else METIN_ACIK,
            bg=LACIVERT,
            width=2,
            anchor="center",
        )
        dikey = 5 if girinti else 8
        self.lbl_simge.pack(side="left", padx=(8 + girinti, 4), pady=dikey)
        self.lbl_text = tk.Label(
            self.inner,
            text=etiket,
            font=FONT_MENU_BOLD if vurgulu else (FONT_ALT if girinti else FONT_MENU),
            fg=KOYU_LACIVERT if vurgulu else METIN_ACIK,
            bg=SARI if vurgulu else LACIVERT,
            anchor="w",
        )
        self.lbl_text.pack(side="left", fill="x", expand=True, padx=(0, 10), pady=dikey)

        for w in (self, self.inner, self.lbl_simge, self.lbl_text, self.accent):
            w.bind("<Enter>", self._on_enter)
            w.bind("<Leave>", self._on_leave)
            w.bind("<Button-1>", self._on_click)
            w.bind("<Return>", self._on_click)
            w.bind("<space>", self._on_click)

        self.configure(takefocus=1)
        self.bind("<FocusIn>", lambda _e: self._set_hover(True))
        self.bind("<FocusOut>", lambda _e: self._set_hover(False))
        self._yenile_renk()

    def configure(self, cnf=None, **kw):  # noqa: A003 — tk API
        if cnf is None:
            cnf = {}
        elif isinstance(cnf, dict):
            kw = {**cnf, **kw}
            cnf = {}
        stil = kw.pop("style", None)
        if stil is not None:
            self._stil_uygula(stil)
        if kw or cnf:
            return super().configure(cnf, **kw)
        return None

    config = configure

    def _stil_uygula(self, stil: str) -> None:
        if stil == "SeciliMenu.TButton":
            self._aktif = True
        else:
            self._aktif = False
            self.vurgulu = bool(
                self._varsayilan_vurgulu or stil == "HizliSatisMenu.TButton"
            )
        self._yenile_renk()

    def set_aktif(self, aktif: bool) -> None:
        self._aktif = aktif
        self._yenile_renk()

    def rozet_ayarla(self, sayi: int) -> None:
        metin = f"{self._etiket} ({sayi})" if sayi else self._etiket
        try:
            if self.lbl_text.cget("text") != metin:
                self.lbl_text.configure(text=metin)
        except tk.TclError:
            pass

    def _on_enter(self, _e=None):
        self._set_hover(True)

    def _on_leave(self, _e=None):
        # Alt widget'a geçişte Leave tetiklenir — pointer hâlâ bizde mi?
        try:
            x, y = self.winfo_pointerxy()
            widget = self.winfo_containing(x, y)
            if widget is not None and (
                widget == self or str(widget).startswith(str(self))
            ):
                return
        except tk.TclError:
            pass
        self._set_hover(False)

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._yenile_renk()

    def _on_click(self, _e=None):
        if self._komut:
            self._komut()
        return "break"

    def _yenile_renk(self) -> None:
        if self._aktif:
            bg, fg, acc = SARI, KOYU_LACIVERT, SARI
            simge_fg = KOYU_LACIVERT
        elif self.vurgulu and not self._aktif:
            # Pasif ama önemli: sarı şerit + açık metin, tam sarı zemin değil
            if self._hover:
                bg, fg, acc = LACIVERT_HOVER, SARI, SARI
                simge_fg = SARI
            else:
                bg, fg, acc = LACIVERT, SARI, SARI
                simge_fg = SARI
        elif self._hover:
            bg, fg, acc = LACIVERT_HOVER, SARI, LACIVERT_HOVER
            simge_fg = SARI
        else:
            bg, fg, acc = LACIVERT, METIN_ACIK, LACIVERT
            simge_fg = METIN_ACIK

        for w in (self, self.inner):
            w.configure(bg=bg)
        self.accent.configure(bg=acc if (self._aktif or self.vurgulu) else bg)
        self.lbl_simge.configure(bg=bg, fg=simge_fg)
        self.lbl_text.configure(bg=bg, fg=fg)
        ok = getattr(self, "lbl_ok", None)
        if ok is not None:
            ok.configure(bg=bg, fg=simge_fg if not self._aktif else KOYU_LACIVERT)


class SolMenuGrup(SolMenuDugme):
    """Alt öğeleri olan menü satırı: başlık bölüm menüsünü açar; ok alt seçenekleri açıp kapatır."""

    def __init__(self, parent, *, alt_ogeler: list[tuple[str, str, Callable[[], None]]], acik: bool = False,
                 **kwargs):
        super().__init__(parent, **kwargs)
        self.acik = acik
        self.alt_cerceve = tk.Frame(parent, bg=LACIVERT, highlightthickness=0)
        self.alt_dugmeler: dict[str, SolMenuDugme] = {}
        for etiket, anahtar, komut in alt_ogeler:
            d = SolMenuDugme(self.alt_cerceve, etiket=etiket, anahtar=anahtar, simge="›", vurgulu=False,
                             komut=komut, girinti=18)
            d.pack(fill="x", pady=0)
            self.alt_dugmeler[anahtar] = d
        self.lbl_ok = tk.Label(self.inner, text="", font=FONT_MENU, fg=METIN_ACIK, bg=LACIVERT, width=2,
                               cursor="hand2", anchor="center")
        self.lbl_ok.pack(side="right", padx=(0, 6), before=self.lbl_text)
        self.lbl_ok.bind("<Button-1>", self._ok_tik)
        self.lbl_ok.bind("<Enter>", self._on_enter)
        self.lbl_ok.bind("<Leave>", self._on_leave)
        self.bind("<Right>", lambda _e: self.ac_kapat(True) or "break")
        self.bind("<Left>", lambda _e: self.ac_kapat(False) or "break")
        self._ok_guncelle()
        self._yenile_renk()

    def _ok_tik(self, _e=None):
        self.ac_kapat(not self.acik)
        return "break"

    def _on_click(self, _e=None):
        # Başlık tıklaması grubu kapatmaz: alt seçenekler görünür kalır ve bölüm menüsü açılır.
        if not self.acik:
            try:
                for sibling in self.master.winfo_children():
                    if (
                        isinstance(sibling, SolMenuGrup)
                        and sibling is not self
                        and sibling.acik
                    ):
                        sibling.ac_kapat(False)
            except tk.TclError:
                pass
            self.ac_kapat(True)
        if self._komut:
            komut = self._komut
            try:
                self.update_idletasks()
                self.after(1, komut)
            except tk.TclError:
                komut()
        return "break"

    def _ok_guncelle(self) -> None:
        self.lbl_ok.configure(text="▾" if self.acik else "▸")

    def ac_kapat(self, acik: bool) -> None:
        self.acik = bool(acik)
        self._ok_guncelle()
        if self.acik and self.winfo_manager():
            self.alt_cerceve.pack(fill="x", after=self)
        else:
            self.alt_cerceve.pack_forget()

    def pack(self, *args, **kwargs):  # noqa: D401 — yetki yeniden paketlemesinde alt öğeler başlığı izler
        sonuc = super().pack(*args, **kwargs)
        if self.acik:
            self.alt_cerceve.pack(fill="x", after=self)
        return sonuc

    pack_configure = pack

    def pack_forget(self):
        self.alt_cerceve.pack_forget()
        return super().pack_forget()

    def alt_gorunurluk(self, gorunur: dict[str, bool]) -> None:
        for d in self.alt_dugmeler.values():
            d.pack_forget()
        for anahtar, d in self.alt_dugmeler.items():
            if gorunur.get(anahtar, True):
                d.pack(fill="x", pady=0)

    def alt_secili(self, anahtar: str | None) -> None:
        for k, d in self.alt_dugmeler.items():
            d.set_aktif(k == anahtar)


class _MenuYazi:
    """Tuval menü satırının etiket yüzü. Test tıklaması ve metin okuması buradan gelir."""

    def __init__(self, sahip, alan: str):
        self._sahip = sahip
        self._alan = alan

    def cget(self, ad: str):
        if ad != "text":
            raise tk.TclError(ad)
        if self._alan == "ok":
            return "▾" if getattr(self._sahip, "acik", False) else "▸"
        if self._alan == "simge":
            return self._sahip._simge
        return self._sahip._metin

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
        if "text" in kw and self._alan == "text":
            self._sahip._metin = str(kw["text"])
            self._sahip._ciz_iste()
        return None

    config = configure

    def event_generate(self, sequence, **_kw):
        if sequence != "<Button-1>":
            return None
        if self._alan == "ok":
            self._sahip._ok_tik()
        else:
            self._sahip._on_click()
        return None

    def bind(self, *_a, **_k):
        return None

    def winfo_ismapped(self) -> bool:
        return self._sahip.winfo_ismapped()

    def winfo_y(self) -> int:
        return self._sahip.winfo_y()

    def winfo_height(self) -> int:
        return self._sahip.winfo_height()


class _MenuYuzey:
    """Sol menü satırlarını tek tuvalde çizer; satır başına ayrı HWND açılmaz."""

    def __init__(self, canvas: tk.Canvas, sira: list[str], dugmeler: dict, gruplar: dict):
        self.canvas = canvas
        self.sira = sira
        self.dugmeler = dugmeler
        self.gruplar = gruplar
        self._ciz_after = None
        canvas.bind("<Button-1>", self._tik, add="+")
        canvas.bind("<Motion>", self._hareket, add="+")
        canvas.bind("<Leave>", self._ayril, add="+")
        canvas.bind("<Configure>", lambda _e: self.ciz_iste(), add="+")

    def ciz_iste(self) -> None:
        if self._ciz_after is not None:
            return
        try:
            self._ciz_after = self.canvas.after_idle(self.ciz)
        except tk.TclError:
            self._ciz_after = None

    def _satirlar(self):
        satirlar = []
        for anahtar in self.sira:
            dugme = self.dugmeler.get(anahtar)
            if dugme is None or not dugme._haritali:
                continue
            satirlar.append(dugme)
            grup = self.gruplar.get(anahtar)
            if grup is None or not grup.acik:
                continue
            for alt in grup._alt_sira:
                if alt._haritali:
                    satirlar.append(alt)
        return satirlar

    def ciz(self) -> None:
        self._ciz_after = None
        try:
            if not self.canvas.winfo_exists():
                return
        except tk.TclError:
            return
        self.canvas.delete("menu")
        gen = max(int(self.canvas.winfo_width() or 0), SOL_MENU_GENISLIK - 16)
        y = 2
        for dugme in self._satirlar():
            dugme._y = y
            yuk = dugme._yukseklik()
            dugme._h = yuk
            dugme._ciz(self.canvas, gen, y, yuk)
            y += yuk
        self.canvas.configure(scrollregion=(0, 0, gen, max(y + 4, int(self.canvas.winfo_height() or 0))))

    def _satir_bul(self, event):
        try:
            y = int(self.canvas.canvasy(event.y))
            x = int(self.canvas.canvasx(event.x))
        except tk.TclError:
            return None, 0
        for dugme in self._satirlar():
            if dugme._y <= y < dugme._y + dugme._h:
                return dugme, x
        return None, x

    def _tik(self, event):
        dugme, x = self._satir_bul(event)
        if dugme is None:
            return None
        if getattr(dugme, "lbl_ok", None) is not None and x >= max(0, int(self.canvas.winfo_width()) - 28):
            dugme._ok_tik()
        else:
            dugme._on_click()
        return "break"

    def _hareket(self, event):
        dugme, _x = self._satir_bul(event)
        for aday in list(self.dugmeler.values()) + [
            alt for grup in self.gruplar.values() for alt in grup.alt_dugmeler.values()
        ]:
            aday._set_hover(aday is dugme)

    def _ayril(self, _event=None):
        for aday in list(self.dugmeler.values()) + [
            alt for grup in self.gruplar.values() for alt in grup.alt_dugmeler.values()
        ]:
            aday._set_hover(False)


class SolMenuCizimDugme:
    """Sol menü satırı. Görünüm tuvalde; çağıranlar eski düğme arayüzünü kullanır."""

    def __init__(
        self,
        parent,
        *,
        etiket: str,
        anahtar: str,
        simge: str,
        vurgulu: bool,
        komut: Callable[[], None],
        girinti: int = 0,
        **_kwargs,
    ):
        self.master = parent
        self._yuzey = getattr(parent, "_menu_yuzey", None)
        self.anahtar = anahtar
        self._etiket = etiket
        self._metin = etiket
        self._simge = simge
        self._varsayilan_vurgulu = vurgulu
        self.vurgulu = vurgulu
        self._komut = komut
        self._girinti = girinti
        self._aktif = False
        self._hover = False
        self._pasif_gizli = False
        self._haritali = False
        self._y = 0
        self._h = 36
        self.lbl_text = _MenuYazi(self, "text")
        self.lbl_simge = _MenuYazi(self, "simge")
        self.inner = self
        self.accent = self
        self.lbl_ok = None

    def _yukseklik(self) -> int:
        return 32 if self._girinti else 38

    def _ciz_iste(self) -> None:
        if self._yuzey is not None:
            self._yuzey.ciz_iste()

    def _renkler(self):
        if self._aktif:
            return SARI, KOYU_LACIVERT, SARI, KOYU_LACIVERT
        if self.vurgulu:
            if self._hover:
                return LACIVERT_HOVER, SARI, SARI, SARI
            return LACIVERT, SARI, SARI, SARI
        if self._hover:
            return LACIVERT_HOVER, SARI, LACIVERT_HOVER, SARI
        return LACIVERT, METIN_ACIK, LACIVERT, METIN_ACIK

    def _ciz(self, canvas, gen, y, yuk) -> None:
        bg, fg, acc, simge_fg = self._renkler()
        canvas.create_rectangle(0, y, gen, y + yuk, fill=bg, outline=bg, tags="menu")
        if self._aktif or self.vurgulu:
            canvas.create_rectangle(0, y, 4, y + yuk, fill=acc, outline=acc, tags="menu")
        canvas.create_text(
            16 + self._girinti,
            y + yuk // 2,
            text=self._simge,
            fill=simge_fg,
            font=FONT_MENU,
            anchor="w",
            tags="menu",
        )
        canvas.create_text(
            40 + self._girinti,
            y + yuk // 2,
            text=self._metin,
            fill=fg,
            font=FONT_MENU_BOLD if self.vurgulu or self._aktif else FONT_MENU,
            anchor="w",
            tags="menu",
        )
        if self.lbl_ok is not None:
            canvas.create_text(
                gen - 14,
                y + yuk // 2,
                text=self.lbl_ok.cget("text"),
                fill=simge_fg if not self._aktif else KOYU_LACIVERT,
                font=FONT_MENU,
                anchor="e",
                tags="menu",
            )

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw = {**cnf, **kw}
        stil = kw.get("style")
        if stil is not None:
            self._stil_uygula(stil)
        return None

    config = configure

    def _stil_uygula(self, stil: str) -> None:
        if stil == "SeciliMenu.TButton":
            self._aktif = True
        else:
            self._aktif = False
            self.vurgulu = bool(self._varsayilan_vurgulu or stil == "HizliSatisMenu.TButton")
        self._yenile_renk()

    def set_aktif(self, aktif: bool) -> None:
        self._aktif = aktif
        self._yenile_renk()

    def rozet_ayarla(self, sayi: int) -> None:
        metin = f"{self._etiket} ({sayi})" if sayi else self._etiket
        if self._metin != metin:
            self._metin = metin
            self._ciz_iste()

    def _set_hover(self, hover: bool) -> None:
        if self._hover == hover:
            return
        self._hover = hover
        self._yenile_renk()

    def _yenile_renk(self) -> None:
        self._ciz_iste()

    def _on_click(self, _e=None):
        if self._komut:
            self._komut()
        return "break"

    def pack(self, *_a, **_k):
        self._haritali = True
        self._ciz_iste()
        return None

    def pack_forget(self):
        self._haritali = False
        self._ciz_iste()
        return None

    pack_configure = pack

    def winfo_ismapped(self) -> bool:
        return bool(self._haritali)

    def winfo_y(self) -> int:
        return int(self._y)

    def winfo_height(self) -> int:
        return int(self._h)

    def winfo_exists(self) -> bool:
        return True

    def bind(self, *_a, **_k):
        return None


class _AltCerceve:
    def __init__(self, grup):
        self._grup = grup

    def winfo_manager(self) -> str:
        return "pack" if self._grup.acik else ""

    def winfo_y(self) -> int:
        return int(self._grup._y + self._grup._h)

    def pack(self, *_a, **_k):
        return None

    def pack_forget(self):
        return None


class SolMenuCizimGrup(SolMenuCizimDugme):
    def __init__(self, parent, *, alt_ogeler, acik: bool = False, **kwargs):
        super().__init__(parent, **kwargs)
        self.acik = bool(acik)
        self.alt_cerceve = _AltCerceve(self)
        self.alt_dugmeler = {}
        self._alt_sira = []
        self.lbl_ok = _MenuYazi(self, "ok")
        for etiket, anahtar, komut in alt_ogeler:
            dugme = SolMenuCizimDugme(
                parent,
                etiket=etiket,
                anahtar=anahtar,
                simge="›",
                vurgulu=False,
                komut=komut,
                girinti=18,
            )
            self.alt_dugmeler[anahtar] = dugme
            self._alt_sira.append(dugme)

    def _ok_tik(self, _e=None):
        self.ac_kapat(not self.acik)
        return "break"

    def _on_click(self, _e=None):
        if not self.acik:
            yuzey = self._yuzey
            if yuzey is not None:
                for grup in yuzey.gruplar.values():
                    if grup is not self and grup.acik:
                        grup.ac_kapat(False)
            self.ac_kapat(True)
        if self._komut:
            komut = self._komut
            try:
                self.master.after(1, komut)
            except tk.TclError:
                komut()
        return "break"

    def _ok_guncelle(self) -> None:
        self._ciz_iste()

    def ac_kapat(self, acik: bool) -> None:
        self.acik = bool(acik)
        if self.acik:
            for dugme in self._alt_sira:
                if not dugme._pasif_gizli:
                    dugme._haritali = True
        else:
            for dugme in self._alt_sira:
                dugme._haritali = False
        self._ok_guncelle()

    def pack(self, *_a, **_k):
        self._haritali = True
        if self.acik:
            self.ac_kapat(True)
        self._ciz_iste()
        return None

    def pack_forget(self):
        self._haritali = False
        for dugme in self._alt_sira:
            dugme._haritali = False
        self._ciz_iste()
        return None

    def alt_gorunurluk(self, gorunur: dict) -> None:
        for anahtar, dugme in self.alt_dugmeler.items():
            izin = bool(gorunur.get(anahtar, True))
            dugme._pasif_gizli = not izin
            dugme._haritali = bool(self.acik and izin)
        self._ciz_iste()

    def alt_secili(self, anahtar: str | None) -> None:
        for k, dugme in self.alt_dugmeler.items():
            dugme.set_aktif(k == anahtar)


def _alt_baslik() -> str:
    from branding import _aktif_firma_unvani, ray_firmasi_mi

    if ray_firmasi_mi():
        return "Ray Mobilya Aksesuarları yönetim ekranı"
    unvan = _aktif_firma_unvani()
    return f"{unvan} yönetim ekranı" if unvan else "Yönetim ekranı"


def logo_yukle(parent, *, max_w: int = 120, max_h: int = 40):
    """Mevcut branding logosunu yükler; yoksa sarı RAY yer tutucu döner."""
    try:
        from branding import APP_ICON_PNG, get_brand_image

        img = get_brand_image(APP_ICON_PNG, max_width=max_w, max_height=max_h)
        if img is not None:
            lbl = tk.Label(parent, image=img, bg=KOYU_LACIVERT, borderwidth=0)
            lbl.image = img  # type: ignore[attr-defined]
            return lbl
    except Exception:
        pass
    ph = tk.Frame(parent, bg=SARI, width=56, height=28, highlightthickness=0)
    ph.pack_propagate(False)
    tk.Label(
        ph, text=FIRMA_KISA, bg=SARI, fg=KOYU_LACIVERT, font=FONT_UI_BOLD
    ).pack(expand=True)
    return ph


def ozet_verileri_topla() -> dict[str, Any]:
    """Güvenli özet kart verileri — ham SQL yok, servis + try/except."""
    bugun = date.today()
    sonuc: dict[str, Any] = {
        "bugunku_satis": None,
        "bugunku_tahsilat": None,
        "cari_alacak": None,
        "kritik_stok": None,
        "kritik_aciklama": None,
        "baglanti_ok": True,
        "hata": None,
    }
    try:
        from database.satis_faturasi_service import SatisFaturasiService

        faturalar = SatisFaturasiService.listele_ozet(tarih_bas=bugun, tarih_bit=bugun)
        toplam = Decimal("0")
        for f in faturalar or []:
            toplam += Decimal(str(f.get("genel_toplam") or f.get("tl_genel_toplam") or 0))
        sonuc["bugunku_satis"] = toplam
    except Exception as exc:  # noqa: BLE001
        sonuc["baglanti_ok"] = False
        sonuc["hata"] = str(exc)

    try:
        from database.database import get_session
        from database.giris_ozet_service import gunluk_tahsilat

        with get_session() as s:
            sonuc["bugunku_tahsilat"] = gunluk_tahsilat(s, bugun)["tutar"]
    except Exception:
        if sonuc["bugunku_tahsilat"] is None:
            sonuc["bugunku_tahsilat"] = None

    try:
        from database.cari_service import CariService

        alacak = Decimal("0")
        for ozet in CariService.listele(cari_turu="Müşteri", hizli=True) or []:
            b = Decimal(str(ozet.get("bakiye") or 0))
            if b > 0:
                alacak += b
        sonuc["cari_alacak"] = alacak
    except Exception:
        sonuc["cari_alacak"] = None

        # Kritik stok alanı yok — hızlı örneklem (ilk 200 kart)
        try:
            from database.stok_service import StokService

            sifir = 0
            for stok in StokService.stoklari_ara("")[:200]:
                mevcut = sum(
                    (lot.kalan_miktar for lot in (getattr(stok, "lotlar", None) or [])),
                    Decimal("0"),
                )
                if mevcut <= 0:
                    sifir += 1
            sonuc["kritik_stok"] = sifir
            sonuc["kritik_aciklama"] = "Örneklemde miktarı 0 olan kart (kritik seviye tanımı yok)"
        except Exception:
            sonuc["kritik_stok"] = None
            sonuc["kritik_aciklama"] = "Veri bağlantısı bekleniyor"

    return sonuc


def son_islemleri_topla(limit: int = 25) -> list[dict[str, str]]:
    """Son işlemler — audit + güncel fatura özeti birleşik (servis üzerinden)."""
    satirlar: list[dict[str, str]] = []
    try:
        from database.database import get_system_session
        from database.system.models import AuditLog
        from sqlalchemy import select

        with get_system_session() as session:
            kayitlar = session.scalars(
                select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
            ).all()
            for a in kayitlar:
                t = a.tarih or datetime.now()
                satirlar.append(
                    {
                        "tarih": t.strftime("%d.%m.%Y"),
                        "saat": t.strftime("%H:%M"),
                        "islem": a.islem_turu or "",
                        "belge": a.kayit_id or "",
                        "cari": a.yeni_deger or "",
                        "tutar": "",
                        "kullanici": str(a.user_id or ""),
                        "modul": a.modul or "",
                    }
                )
    except Exception:
        pass

    if not satirlar:
        try:
            from database.islem_siralama import kayitlari_sirala
            from database.satis_faturasi_service import SatisFaturasiService

            bugun = date.today()
            for f in kayitlari_sirala(
                SatisFaturasiService.listele_ozet(
                    tarih_bas=bugun - timedelta(days=14),
                    tarih_bit=bugun,
                )
                or [],
                tarih="fatura_tarihi",
            )[:limit]:
                ft = f.get("fatura_tarihi")
                tarih = ft.strftime("%d.%m.%Y") if hasattr(ft, "strftime") else str(ft or "")
                satirlar.append(
                    {
                        "tarih": tarih,
                        "saat": str(f.get("islem_saati") or ""),
                        "islem": "Satış Faturası",
                        "belge": str(f.get("fatura_no") or ""),
                        "cari": str(f.get("musteri") or ""),
                        "tutar": para_tr(f.get("genel_toplam") or 0),
                        "kullanici": "",
                        "modul": "satis",
                    }
                )
        except Exception:
            pass
    return satirlar


# Durum çubuğu: ağ/disk taraması menü tıklamasını kilitlemesin
_YEDEK_ONBELLEK: tuple[float, str] | None = None
_YEDEK_TTL_SN = 300.0
_DB_BAGLI_ONBELLEK: tuple[float, bool] | None = None
_DB_BAGLI_TTL_SN = 45.0


def son_yedek_metni(*, zorla: bool = False) -> str:
    """Son yedek zamanı — sığ klasör taraması + TTL önbellek (eski rglob donmasını önler)."""
    global _YEDEK_ONBELLEK
    simdi = time.monotonic()
    if (
        not zorla
        and _YEDEK_ONBELLEK is not None
        and simdi - _YEDEK_ONBELLEK[0] < _YEDEK_TTL_SN
    ):
        return _YEDEK_ONBELLEK[1]
    metin = "—"
    try:
        from pathlib import Path
        import os

        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
        kokler = (
            local / "MuhasebeProgrami",
            local / "CinMuhasebe",
            local / "CinMuhasebeTest",
        )
        adaylar: list[Path] = []
        for base in kokler:
            if not base.is_dir():
                continue
            # Tam ağaç taraması yok — kök + bir alt seviye yeterli
            for desen in ("*.db.bak", "*yedek*.db", "*Yedek*.db"):
                adaylar.extend(base.glob(desen))
            try:
                alts = [p for p in base.iterdir() if p.is_dir()]
            except OSError:
                alts = []
            for alt in alts[:40]:
                for desen in ("*.db.bak", "*yedek*.db", "*Yedek*.db"):
                    try:
                        adaylar.extend(alt.glob(desen))
                    except OSError:
                        pass
        if adaylar:
            son = max(adaylar, key=lambda p: p.stat().st_mtime)
            metin = datetime.fromtimestamp(son.stat().st_mtime).strftime("%d.%m.%Y %H:%M")
    except Exception:
        metin = "—"
    _YEDEK_ONBELLEK = (simdi, metin)
    return metin


def db_bagli_mi(*, zorla: bool = False) -> bool:
    """SELECT 1 — TTL önbellek; menü/sayfa açılışında her seferinde ağ beklenmesin."""
    global _DB_BAGLI_ONBELLEK
    simdi = time.monotonic()
    if (
        not zorla
        and _DB_BAGLI_ONBELLEK is not None
        and simdi - _DB_BAGLI_ONBELLEK[0] < _DB_BAGLI_TTL_SN
    ):
        return _DB_BAGLI_ONBELLEK[1]
    bagli = False
    try:
        from database.database import get_session
        from sqlalchemy import text

        with get_session() as session:
            session.execute(text("SELECT 1"))
        bagli = True
    except Exception:
        bagli = False
    _DB_BAGLI_ONBELLEK = (simdi, bagli)
    return bagli


class AnaPanelKabuk:
    """Sol menü + üst başlık + durum çubuğu; app._arayuzu_olustur tarafından kurulur."""

    def __init__(self, app: tk.Tk):
        self.app = app
        self._saat_after = None
        self._menu_sirasi: list[str] = []

    def olustur(self) -> None:
        app = self.app
        app.configure(bg=ACIK_BG)

        # —— Üst başlık ——
        app.oturum_cubugu = tk.Frame(app, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        app.oturum_cubugu.pack(side="top", fill="x")

        sol_h = tk.Frame(app.oturum_cubugu, bg=BEYAZ)
        sol_h.pack(side="left", fill="y", padx=16, pady=10)
        tk.Label(
            sol_h, text="ANA PANEL", bg=BEYAZ, fg=LACIVERT, font=("Segoe UI", 14, "bold")
        ).pack(anchor="w")
        tk.Label(
            sol_h,
            text=_alt_baslik(),
            bg=BEYAZ,
            fg=PASIF,
            font=FONT_ALT,
        ).pack(anchor="w")

        # Mesajlar: side=right İLK pack → en sağda sabit; dar pencerede kaybolmaz
        try:
            from mesajlasma_ui import ana_ust_seride_mesajlar_sabitle

            ana_ust_seride_mesajlar_sabitle(app)
        except Exception:
            import logging

            logging.getLogger("mesajlasma").exception("Ana panel Mesajlar düğmesi")
            app._mesajlar_dugmesi = None

        sag_h = tk.Frame(app.oturum_cubugu, bg=BEYAZ)
        sag_h.pack(side="right", padx=12, pady=8)

        app.oturum_firma_label = tk.Label(sag_h, text="", bg=BEYAZ, fg=METIN, font=FONT_ALT, anchor="e")
        app.oturum_firma_label.pack(anchor="e")
        app.oturum_kullanici_label = tk.Label(sag_h, text="", bg=BEYAZ, fg=PASIF, font=FONT_KUCUK, anchor="e")
        app.oturum_kullanici_label.pack(anchor="e")
        app.oturum_donem_label = tk.Label(sag_h, text="", bg=BEYAZ, fg=PASIF, font=FONT_KUCUK, anchor="e")
        app.oturum_donem_label.pack(anchor="e")
        app.header_saat_label = tk.Label(sag_h, text="", bg=BEYAZ, fg=LACIVERT, font=FONT_UI_BOLD, anchor="e")
        app.header_saat_label.pack(anchor="e", pady=(2, 0))

        try:
            from menu_arama_ui import MenuAramaCubugu

            app._menu_arama = MenuAramaCubugu(app.oturum_cubugu, app)
            app._menu_arama.pack(side="right", padx=(8, 12), pady=6)
        except Exception:
            app._menu_arama = None

        dugmeler = tk.Frame(app.oturum_cubugu, bg=BEYAZ)
        dugmeler.pack(side="right", padx=(0, 4), pady=8)
        for metin, cmd in (
            ("Bildirim", app.bildirimleri_ac),
            ("Firma", app.firma_degistir_ac),
            ("Dönem", app.donem_degistir_ac),
            ("Kullanıcı", app.aktif_kullanici_degistir_ac),
            ("Şifre", app.sifre_degistir_ac),
            ("Çıkış", app.oturumu_kapat),
        ):
            b = tk.Button(
                dugmeler,
                text=metin,
                command=cmd,
                bg=BEYAZ,
                fg=LACIVERT,
                activebackground=ACIK_BG,
                activeforeground=LACIVERT,
                relief="flat",
                bd=0,
                padx=8,
                pady=4,
                font=FONT_ALT,
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=CIZGI,
            )
            b.pack(side="left", padx=3)

        # —— Alt durum çubuğu ——
        app.durum_cubugu = tk.Frame(app, bg=KOYU_LACIVERT, height=28)
        app.durum_cubugu.pack(side="bottom", fill="x")
        app.durum_cubugu.pack_propagate(False)

        app._aktarim_yanip_soner = False
        app.aktarim_gosterge = tk.Canvas(
            app.durum_cubugu, width=14, height=14, highlightthickness=0, bg=KOYU_LACIVERT
        )
        app.aktarim_gosterge.pack(side="left", padx=(10, 6), pady=6)
        app._aktarim_nokta = app.aktarim_gosterge.create_oval(2, 2, 12, 12, fill="#9aa0a6", outline="")

        app.aktarim_durum_label = tk.Label(
            app.durum_cubugu,
            text="EvoBulut aktarımı yok",
            bg=KOYU_LACIVERT,
            fg=METIN_ACIK,
            font=FONT_KUCUK,
            anchor="w",
        )
        app.aktarim_durum_label.pack(side="left", padx=(0, 12))

        app.status_db_label = tk.Label(
            app.durum_cubugu, text="DB: —", bg=KOYU_LACIVERT, fg=METIN_ACIK, font=FONT_KUCUK
        )
        app.status_db_label.pack(side="left", padx=8)
        app.status_firma_label = tk.Label(
            app.durum_cubugu, text="Firma: —", bg=KOYU_LACIVERT, fg=METIN_ACIK, font=FONT_KUCUK
        )
        app.status_firma_label.pack(side="left", padx=8)
        app.status_donem_label = tk.Label(
            app.durum_cubugu, text="Dönem: —", bg=KOYU_LACIVERT, fg=METIN_ACIK, font=FONT_KUCUK
        )
        app.status_donem_label.pack(side="left", padx=8)
        try:
            from database.database import veri_konumu_ozeti

            veri_metni = f"Veri: {veri_konumu_ozeti()}"
        except Exception:
            veri_metni = "Veri: —"
        app.status_veri_label = tk.Label(
            app.durum_cubugu, text=veri_metni, bg=KOYU_LACIVERT, fg=METIN_ACIK, font=FONT_KUCUK
        )
        app.status_surum_label = tk.Label(
            app.durum_cubugu, text="v—", bg=KOYU_LACIVERT, fg=METIN_ACIK, font=FONT_KUCUK
        )
        app.status_surum_label.pack(side="right", padx=10)
        app.status_yedek_label = tk.Label(
            app.durum_cubugu, text="Yedek: —", bg=KOYU_LACIVERT, fg=METIN_ACIK, font=FONT_KUCUK
        )
        app.status_yedek_label.pack(side="right", padx=8)
        # Sağdaki sürüm/yedek etiketlerinden sonra: uzun yol onları sıkıştırmasın
        app.status_veri_label.pack(side="left", padx=8)

        # —— Gövde: sol menü + içerik ——
        # pack, kök büyüyünce gövdeyi bir sonraki yerleşim turuna bırakıyordu.
        # Göreli place, gövde ve sağ taşıyıcıyı üst pencere ölçüsüne bağlar.
        govde = tk.Frame(app, bg=ACIK_BG)
        app.govde = govde

        app.menu = tk.Frame(govde, bg=LACIVERT, width=SOL_MENU_GENISLIK, highlightthickness=0)
        app.menu.place(x=0, y=0, width=SOL_MENU_GENISLIK, relheight=1.0)
        app.menu.pack_propagate(False)

        ust_logo = tk.Frame(app.menu, bg=KOYU_LACIVERT, height=72)
        ust_logo.pack(fill="x")
        ust_logo.pack_propagate(False)
        logo_kutu = tk.Frame(ust_logo, bg=KOYU_LACIVERT)
        logo_kutu.pack(expand=True)
        logo_yukle(logo_kutu).pack(side="left", padx=(12, 8), pady=12)
        from branding import firma_basligi

        tk.Label(
            logo_kutu,
            text=firma_basligi(FIRMA_ADI),
            bg=KOYU_LACIVERT,
            fg=BEYAZ,
            font=FONT_SIDEBAR,
            wraplength=150,
            justify="left",
        ).pack(side="left", pady=12)

        # Kaydırılabilir menü: satırlar tuvalde, ayrı HWND yok.
        menu_canvas = tk.Canvas(app.menu, bg=LACIVERT, highlightthickness=0, bd=0)
        menu_scroll = ttk.Scrollbar(app.menu, orient="vertical", command=menu_canvas.yview)
        menu_canvas.configure(yscrollcommand=menu_scroll.set)
        menu_canvas.pack(side="left", fill="both", expand=True)
        menu_scroll.pack(side="right", fill="y")
        app.menu_canvas = menu_canvas

        app.menu_dugmeleri = {}
        app.menu_gruplari = {}
        self._menu_sirasi = []
        self._alt_secili: str | None = None
        menu_canvas._menu_yuzey = _MenuYuzey(
            menu_canvas, self._menu_sirasi, app.menu_dugmeleri, app.menu_gruplari
        )
        for etiket, anahtar, simge, vurgulu in MENU_OGELERI:
            ortak = dict(
                etiket=etiket,
                anahtar=anahtar,
                simge=simge,
                vurgulu=vurgulu,
                komut=lambda a=anahtar: app.sayfa_goster(
                    a,
                    ust_duzey=True,
                    bolum_menusu=a not in ("giris", "hizli_satis"),
                ),
            )
            alt = MENU_ALT_OGELERI.get(anahtar)
            if alt:
                dugme = SolMenuCizimGrup(
                    menu_canvas,
                    alt_ogeler=[(e, k, lambda k=k: self.alt_menu_ac(k)) for e, k, _y in alt],
                    acik=False,
                    **ortak,
                )
                app.menu_gruplari[anahtar] = dugme
            else:
                dugme = SolMenuCizimDugme(menu_canvas, **ortak)
            dugme.pack(fill="x", pady=1, padx=0)
            app.menu_dugmeleri[anahtar] = dugme
            self._menu_sirasi.append(anahtar)

        def tekerlek(e):
            bolge = menu_canvas.bbox("all") or (0, 0, 0, 0)
            if bolge[3] > menu_canvas.winfo_height():
                menu_canvas.yview_scroll(int(-e.delta / 120) or (-1 if e.delta > 0 else 1), "units")
            return "break"

        menu_canvas.bind("<MouseWheel>", tekerlek, add="+")
        menu_canvas._menu_yuzey.ciz()
        self.alt_menu_yetki_guncelle()
        if not getattr(app, "_stok_uyari_rozet_dongusu", False):
            app._stok_uyari_rozet_dongusu = True
            app.after(4000, lambda: stok_uyari_rozet_dongusu(app))

        # Sağ alan kökün çocuğu: iç içe HWND, üst katman boyutlanmadan beklemesin.
        sag = tk.Frame(app, bg=ACIK_BG)
        app.sag_alan = sag

        app.ekran_seridi = tk.Frame(sag, bg=ACIK_BG)
        app.ekran_seridi.pack(side="top", fill="x")

        app.geri_cubugu = tk.Frame(sag, bg=ACIK_BG)
        # pack/unpack geri_cubugu_guncelle ile yönetilir
        app.geri_dugme = tk.Button(
            app.geri_cubugu,
            text="←  Geri",
            command=lambda: getattr(app, "geri_git", lambda: None)(),
            bg=LACIVERT,
            fg=BEYAZ,
            activebackground=LACIVERT_HOVER,
            activeforeground=BEYAZ,
            relief="flat",
            bd=0,
            padx=14,
            pady=6,
            font=FONT_UI_BOLD,
            cursor="hand2",
            highlightthickness=0,
        )
        app.geri_dugme.pack(side="left", padx=(4, 0), pady=(0, 6))
        app.geri_ipucu = tk.Label(
            app.geri_cubugu,
            text="Önceki menüye dön",
            bg=ACIK_BG,
            fg=PASIF,
            font=FONT_ALT,
        )
        app.geri_ipucu.pack(side="left", padx=10, pady=(0, 6))

        # Ekran kabı da kök çocuğu; şerit ve geri çubuğu sağ alanda kalır.
        app.ekran_kabi = tk.Frame(app, bg=ACIK_BG)
        app.icerik = app.ekran_kabi
        from ekran_yigini import EkranYoneticisi

        app._ekran_yoneticisi = EkranYoneticisi(app, app.ekran_kabi, app.ekran_seridi)
        if hasattr(app, "_govde_yerlestir"):
            app._govde_yerlestir()
            app.after_idle(app._govde_yerlestir)
            app.after_idle(app._kab_yerlestir)

        app._aktif_sayfa = None
        app._nav_gecmis = []
        app._nav_yeniden_ac = None
        app._nav_geri_gidiyor = False
        app._nav_son_push = False
        app._nav_ileri = False
        app._ana_panel_kabuk = self
        self._saat_baslat()
        self._klavye_kisayollari()

        app.bind("<Destroy>", self._on_destroy, add="+")
        if hasattr(app, "geri_cubugu_guncelle"):
            app.geri_cubugu_guncelle()

    def _klavye_kisayollari(self) -> None:
        app = self.app

        def hizli_satis(_e=None):
            app.sayfa_goster("hizli_satis", ust_duzey=True)
            return "break"

        def esc_yut(_e=None):
            # Esc uygulama kapatmasın
            return "break"

        def ekran_kapat(_e=None):
            yon = getattr(app, "_ekran_yoneticisi", None)
            if yon is not None:
                yon.aktif_ekrani_kapat()
            return "break"

        app.bind_all("<Control-Shift-H>", hizli_satis)
        app.bind("<Escape>", esc_yut)
        # Yalnız ana pencerede; belge pencerelerinin (Toplevel) kendi bağları etkilenmez
        app.bind("<Control-w>", ekran_kapat)
        app.bind("<Control-W>", ekran_kapat)

        def menu_ok(delta):
            sirali = [k for k in self._menu_sirasi if app.menu_dugmeleri.get(k) and app.menu_dugmeleri[k].winfo_ismapped()]
            if not sirali:
                return
            aktif = getattr(app, "_aktif_sayfa", None)
            try:
                idx = sirali.index(aktif) if aktif in sirali else 0
            except ValueError:
                idx = 0
            idx = (idx + delta) % len(sirali)
            app.sayfa_goster(sirali[idx], ust_duzey=True)

        app.bind("<Alt-Down>", lambda e: menu_ok(1) or "break")
        app.bind("<Alt-Up>", lambda e: menu_ok(-1) or "break")

    def _saat_baslat(self) -> None:
        self._saat_tick()

    def _saat_tick(self) -> None:
        app = self.app
        try:
            if not app.winfo_exists():
                return
            app.header_saat_label.configure(
                text=datetime.now().strftime("%d.%m.%Y  %H:%M:%S")
            )
        except tk.TclError:
            return
        self._saat_after = app.after(1000, self._saat_tick)

    def _on_destroy(self, event) -> None:
        if event.widget is not self.app:
            return
        if self._saat_after is not None:
            try:
                self.app.after_cancel(self._saat_after)
            except (tk.TclError, ValueError):
                pass
            self._saat_after = None

    def durum_guncelle(self) -> None:
        """Durum çubuğu — senkron ağ/disk yok; ölçüm arka planda."""
        app = self.app
        try:
            from database.session_manager import oturum
            from branding import APP_VERSION

            # Soğuk önbellekte iyimser göster; gerçek değer arka planda gelir
            if _DB_BAGLI_ONBELLEK is not None:
                bagli = _DB_BAGLI_ONBELLEK[1]
            else:
                bagli = bool(oturum.firma_secili)
            yedek = _YEDEK_ONBELLEK[1] if _YEDEK_ONBELLEK is not None else "…"
            app.status_db_label.configure(
                text=("DB: Bağlı" if bagli else "DB: Yok"),
                fg=BASARI if bagli else UYARI,
            )
            firma = oturum.firma_unvan or "—"
            app.status_firma_label.configure(text=f"Firma: {firma}")
            donem = oturum.donem_adi or "—"
            app.status_donem_label.configure(text=f"Dönem: {donem}")
            app.status_surum_label.configure(text=f"v{APP_VERSION}")
            app.status_yedek_label.configure(text=f"Yedek: {yedek}")
        except Exception:
            pass
        try:
            simdi = time.monotonic()
            db_bayat = (
                _DB_BAGLI_ONBELLEK is None
                or simdi - _DB_BAGLI_ONBELLEK[0] >= _DB_BAGLI_TTL_SN * 0.8
            )
            yedek_bayat = (
                _YEDEK_ONBELLEK is None
                or simdi - _YEDEK_ONBELLEK[0] >= _YEDEK_TTL_SN * 0.8
            )
            if not (db_bayat or yedek_bayat):
                return
            if getattr(app, "_durum_yenile_bekliyor", False):
                return
            app._durum_yenile_bekliyor = True
            from ui_bg import arka_planda

            def _olc():
                return (
                    db_bagli_mi(zorla=True) if db_bayat else db_bagli_mi(),
                    son_yedek_metni(zorla=True) if yedek_bayat else son_yedek_metni(),
                )

            def _yaz(sonuc):
                app._durum_yenile_bekliyor = False
                try:
                    if not app.winfo_exists():
                        return
                    bagli, yedek = sonuc
                    app.status_db_label.configure(
                        text=("DB: Bağlı" if bagli else "DB: Yok"),
                        fg=BASARI if bagli else UYARI,
                    )
                    app.status_yedek_label.configure(text=f"Yedek: {yedek}")
                except Exception:
                    pass

            def _hata(_e):
                app._durum_yenile_bekliyor = False

            arka_planda(app, _olc, on_ok=_yaz, on_err=_hata)
        except Exception:
            try:
                app._durum_yenile_bekliyor = False
            except Exception:
                pass

    def tema_yenile(self) -> None:
        """ui_tema.uygula sonrası menü renklerini yenile (yeniden oluşturmaz)."""
        import ana_panel_tema as apt

        try:
            menu = getattr(self.app, "menu", None)
            if menu is not None:
                menu.configure(bg=apt.LACIVERT)
        except Exception:
            pass
        for dugme in getattr(self.app, "menu_dugmeleri", {}).values():
            try:
                dugme._yenile_renk()
            except Exception:
                pass
        for grup in getattr(self.app, "menu_gruplari", {}).values():
            try:
                grup._yenile_renk()
                for ad in grup.alt_dugmeler.values():
                    ad._yenile_renk()
            except Exception:
                pass

    def menu_secili_guncelle(self, anahtar: str) -> None:
        for k, dugme in self.app.menu_dugmeleri.items():
            if k == anahtar:
                dugme.set_aktif(True)
            elif k == "hizli_satis":
                dugme.vurgulu = True
                dugme.set_aktif(False)
            else:
                dugme.set_aktif(False)
        self._alt_secili = None
        for grup in getattr(self.app, "menu_gruplari", {}).values():
            grup.alt_secili(None)

    def _alt_oge_isaretle(self, alt_anahtar: str) -> None:
        for grup in getattr(self.app, "menu_gruplari", {}).values():
            if alt_anahtar in grup.alt_dugmeler:
                for k, dugme in self.app.menu_dugmeleri.items():
                    if k != "hizli_satis":
                        dugme.set_aktif(False)
                grup.alt_secili(alt_anahtar)
        self._alt_secili = alt_anahtar

    def alt_menu_ac(self, alt_anahtar: str) -> None:
        """Sol menü alt öğesi: Satın Alma hub kartlarıyla / Satışlar liste ekranlarıyla aynı komutu çalıştırır."""
        import satin_alma_ui

        if alt_anahtar in ("kasalar_sayfasi_ac", "tahsilat_makbuzlari_ac", "odeme_makbuzlari_ac"):
            from ortak_makbuz_ui import finans_alt_sayfa_ac

            try:
                finans_alt_sayfa_ac(self.app, alt_anahtar)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Finans", str(hata), parent=self.app)
            return
        if alt_anahtar == "bankalar_sayfasi_ac":
            from finans_ui import bankalar_sayfasi_goster

            self._alt_oge_isaretle(alt_anahtar)
            try:
                bankalar_sayfasi_goster(self.app)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Bankalar", str(hata), parent=self.app)
            return
        if alt_anahtar == "banka_hareketleri_ac":
            from banka_hareketleri_ui import banka_hareketleri_sayfasi_goster

            self._alt_oge_isaretle(alt_anahtar)
            try:
                banka_hareketleri_sayfasi_goster(self.app)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Banka Hareketleri", str(hata), parent=self.app)
            return
        if alt_anahtar == "sorulan_urunler":
            from sorulan_urun_ui import sorulan_urunler_goster

            self._alt_oge_isaretle(alt_anahtar)
            try:
                sorulan_urunler_goster(self.app)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Sorulan Ürünler", str(hata), parent=self.app)
            return
        if alt_anahtar == "teklifler_hub_ac":
            from teklif_ui import teklifler_hub_goster

            self._alt_oge_isaretle(alt_anahtar)
            try:
                teklifler_hub_goster(self.app)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Teklifler", str(hata), parent=self.app)
            return
        if any(k == alt_anahtar for _e, k, _y in MENU_ALT_OGELERI["satislar"]):
            self._satis_listesi_ac(alt_anahtar)
            return
        if any(k == alt_anahtar for _e, k, _y in MENU_ALT_OGELERI.get("aktivite", ())):
            from aktivite_ui import aktivite_hub_goster, sefer_ekrani_goster

            self._alt_oge_isaretle(alt_anahtar)
            try:
                if alt_anahtar == "aktivite_sefer_ac":
                    sefer_ekrani_goster(self.app)
                elif alt_anahtar == "aktivite_servis_ac":
                    from servis_takip_ui import servis_takip_goster

                    servis_takip_goster(self.app)
                elif alt_anahtar == "aktivite_hatirlatma_ac":
                    from hatirlatma_notu_ui import hatirlatma_notlari_goster

                    hatirlatma_notlari_goster(self.app)
                else:
                    aktivite_hub_goster(self.app)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Aktivite", str(hata), parent=self.app)
            return
        if any(k == alt_anahtar for _e, k, _y in MENU_ALT_OGELERI.get("personel", ())):
            import personel_ui
            import personel_performans_ui

            komut = getattr(personel_ui, alt_anahtar, None) or getattr(
                personel_performans_ui, alt_anahtar, None
            )
            if not callable(komut):
                return
            self._alt_oge_isaretle(alt_anahtar)
            try:
                komut(self.app)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Personel", str(hata), parent=self.app)
            return
        if any(k == alt_anahtar for _e, k, _y in MENU_ALT_OGELERI.get("butce", ())):
            import butce_ui

            komut = getattr(butce_ui, alt_anahtar, None)
            if not callable(komut):
                return
            self._alt_oge_isaretle(alt_anahtar)
            try:
                komut(self.app)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Bütçe", str(hata), parent=self.app)
            return
        if any(k == alt_anahtar for _e, k, _y in MENU_ALT_OGELERI.get("proje_takip", ())):
            import proje_ui

            komut = getattr(proje_ui, alt_anahtar, None)
            if not callable(komut):
                return
            self._alt_oge_isaretle(alt_anahtar)
            try:
                komut(self.app)
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Proje Takip", str(hata), parent=self.app)
            return
        komut = getattr(satin_alma_ui, alt_anahtar, None)
        if not callable(komut):
            return
        self._alt_oge_isaretle(alt_anahtar)
        try:
            komut(self.app)
        except Exception as hata:  # noqa: BLE001
            satin_alma_ui.acilis_hatasi_goster(self.app, "Satın Alma", hata)

    def _satis_listesi_ac(self, metot: str) -> None:
        """Mevcut satış liste ekranını Satışlar ekranında açar (ekran kapalıysa önce onu açar)."""
        import satin_alma_ui

        app = self.app
        liste = getattr(app, metot, None)
        if not callable(liste):
            return
        etiket = next(e for e, k, _y in MENU_ALT_OGELERI["satislar"] if k == metot)

        def ciz():
            try:
                liste()
            except Exception as hata:  # noqa: BLE001
                satin_alma_ui.acilis_hatasi_goster(app, etiket, hata)
                return
            self._alt_oge_isaretle(metot)

        if metot in SATIS_PENCERELERI:
            self._alt_oge_isaretle(metot)
            try:
                liste()
            except Exception as hata:  # noqa: BLE001
                satin_alma_ui.acilis_hatasi_goster(app, etiket, hata)
            return
        yon = getattr(app, "_ekran_yoneticisi", None)
        if yon is None or yon.aktif_anahtar() == "satislar":
            app.nav_ac(ciz)
            return
        nesil = int(getattr(app, "_bolum_nav_nesil", 0))
        app.sayfa_goster("satislar", ust_duzey=True)
        bitis = time.monotonic() + 10

        def bekle():
            if int(getattr(app, "_bolum_nav_nesil", 0)) != nesil:
                return
            if yon.aktif_anahtar() == "satislar" and not getattr(app, "_busy_pending", False):
                app.nav_ac(ciz)
            elif time.monotonic() < bitis:
                app.after(50, bekle)

        app.after(20, bekle)

    def alt_menu_yetki_guncelle(self) -> None:
        """Yetkisi olmayan kullanıcıya ilgili alt menü gösterilmez."""
        try:
            from database.access import yetki_var
        except Exception:
            return
        for anahtar, grup in getattr(self.app, "menu_gruplari", {}).items():
            gorunur = {}
            for _e, k, yetkiler in MENU_ALT_OGELERI.get(anahtar, ()):
                try:
                    gorunur[k] = bool(yetki_var(*yetkiler))
                except Exception:
                    gorunur[k] = False
            grup.alt_gorunurluk(gorunur)


def stok_uyari_rozeti_guncelle(app, sayi: dict | None = None) -> None:
    dugme = (getattr(app, "menu_dugmeleri", None) or {}).get("stoklar")
    if dugme is None or not hasattr(dugme, "rozet_ayarla"):
        return
    if sayi is None:
        from database.stok_uyari_service import StokUyariService

        sayi = StokUyariService.aktif_sayisi()
    dugme.rozet_ayarla(int(sayi.get("rozet", sayi.get("toplam")) or 0))


def stok_uyari_rozet_dongusu(app) -> None:
    """Sol menüde Stoklar yanında etkin stok ihtiyacı sayısı (dakikada bir, hafif sayım sorgusu)."""
    try:
        if not app.winfo_exists():
            return
        from database.session_manager import oturum

        if oturum.firma_secili:
            stok_uyari_rozeti_guncelle(app)
    except Exception:  # noqa: BLE001 — menü rozeti işlevselliği etkilemez
        pass
    try:
        app.after(60000, lambda: stok_uyari_rozet_dongusu(app))
    except tk.TclError:
        pass


def eski_giris_istendi() -> bool:
    """Eski ortam anahtarı artık varsayılan girişi değiştirmez."""
    import os

    return os.environ.get("CIN_ESKI_GIRIS", "").strip() in ("1", "evet", "true")


def giris_dashboard_goster(app) -> None:
    """Ana sayfa (giriş): mevcut yeni özet paneli. Kâr/zarar tablosu varsayılan açılış değildir."""
    from giris_paneli_ui import giris_paneli_goster

    giris_paneli_goster(app)


def eski_giris_dashboard_goster(app) -> None:
    """Eski Günün Özeti yerine kâr/zarar tablosu. Yeni giriş ekranı ayrı kalır."""
    from kar_zarar_tablo_ui import kar_zarar_tablosu_goster

    kar_zarar_tablosu_goster(app)
    return
    """Önceki giriş ekranı (modül kartları, hızlı işlemler, son işlemler)."""
    for w in app.icerik.winfo_children():
        w.destroy()

    # Kaydırılabilir ana içerik
    dis = tk.Frame(app.icerik, bg=ACIK_BG)
    dis.pack(fill="both", expand=True)
    canvas = tk.Canvas(dis, bg=ACIK_BG, highlightthickness=0)
    vsb = ttk.Scrollbar(dis, orient="vertical", command=canvas.yview)
    ic = tk.Frame(canvas, bg=ACIK_BG)
    ic.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
    win = canvas.create_window((0, 0), window=ic, anchor="nw")
    canvas.configure(yscrollcommand=vsb.set)

    def _genislik(event):
        canvas.itemconfigure(win, width=event.width)

    canvas.bind("<Configure>", _genislik)
    canvas.pack(side="left", fill="both", expand=True)
    vsb.pack(side="right", fill="y")

    def _tekerlek(event):
        # Giriş ekranı arka plandayken başka ekranın tekerleğini çalmasın
        if not canvas.winfo_ismapped():
            return
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _tekerlek_bagla(_e=None):
        canvas.bind_all("<MouseWheel>", _tekerlek)

    def _tekerlek_coz(_e=None):
        canvas.unbind_all("<MouseWheel>")

    canvas.bind("<Enter>", _tekerlek_bagla)
    canvas.bind("<Leave>", _tekerlek_coz)
    ic.bind("<Enter>", _tekerlek_bagla)
    ic.bind("<Destroy>", lambda _e: _tekerlek_coz())

    pad = tk.Frame(ic, bg=ACIK_BG)
    pad.pack(fill="both", expand=True, padx=20, pady=16)

    # —— Özet kartlar ——
    ozet_baslik = tk.Frame(pad, bg=ACIK_BG)
    ozet_baslik.pack(fill="x")
    tk.Label(
        ozet_baslik, text="Günün Özeti", bg=ACIK_BG, fg=LACIVERT, font=("Segoe UI", 12, "bold")
    ).pack(side="left")
    tk.Frame(ozet_baslik, bg=SARI, height=2, width=48).pack(side="left", padx=10, pady=8)
    if not eski_giris_istendi():
        tk.Button(
            ozet_baslik, text="Yeni giriş ekranı", command=lambda: giris_dashboard_goster(app), bg=SARI,
            fg=KOYU_LACIVERT, activebackground=SARI_HOVER, relief="flat", bd=0, padx=12, pady=4, font=FONT_ALT,
            cursor="hand2",
        ).pack(side="right")

    kartlar_f = tk.Frame(pad, bg=ACIK_BG)
    kartlar_f.pack(fill="x", pady=(10, 18))
    for c in range(4):
        kartlar_f.columnconfigure(c, weight=1, uniform="ozet")

    def _kart(parent, col, baslik, deger, alt, renk_cizgi=SARI):
        k = tk.Frame(parent, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        k.grid(row=0, column=col, sticky="nsew", padx=6, pady=2)
        tk.Frame(k, bg=renk_cizgi, height=3).pack(fill="x")
        gov = tk.Frame(k, bg=BEYAZ)
        gov.pack(fill="both", expand=True, padx=14, pady=12)
        tk.Label(gov, text=baslik, bg=BEYAZ, fg=PASIF, font=FONT_ALT).pack(anchor="w")
        deger_lbl = tk.Label(
            gov, text=deger, bg=BEYAZ, fg=LACIVERT, font=("Segoe UI", 16, "bold")
        )
        deger_lbl.pack(anchor="w", pady=(6, 2))
        alt_lbl = tk.Label(
            gov, text=alt, bg=BEYAZ, fg=PASIF, font=FONT_KUCUK, wraplength=180, justify="left"
        )
        alt_lbl.pack(anchor="w")
        return deger_lbl, alt_lbl

    def _deger_para(v):
        if v is None:
            return "—"
        return para_tr(v) + " ₺"

    def _deger_sayi(v):
        if v is None:
            return "—"
        return sayi_tr(v)

    # Önce yer tutucu; ağır sorgu arka planda
    d0, a0 = _kart(kartlar_f, 0, "Bugünkü Satış", "…", "Yükleniyor…")
    d1, a1 = _kart(kartlar_f, 1, "Bugünkü Tahsilat", "…", "Yükleniyor…", BASARI)
    d2, a2 = _kart(kartlar_f, 2, "Toplam Cari Alacak", "…", "Yükleniyor…", UYARI)
    d3, a3 = _kart(kartlar_f, 3, "Kritik Stok", "…", "Yükleniyor…", UYARI)

    def _ozet_doldur(ozet):
        if not app.winfo_exists() or not kartlar_f.winfo_exists():
            return
        bekleyen = "Veri bağlantısı bekleniyor" if not ozet.get("baglanti_ok") else "Bugün"
        d0.configure(text=_deger_para(ozet.get("bugunku_satis")))
        a0.configure(
            text=bekleyen if ozet.get("bugunku_satis") is None else "Onaylı satış faturaları"
        )
        d1.configure(text=_deger_para(ozet.get("bugunku_tahsilat")))
        a1.configure(
            text=(
                "Tahsilat makbuzları"
                if ozet.get("bugunku_tahsilat") is not None
                else "Veri bağlantısı bekleniyor"
            )
        )
        d2.configure(text=_deger_para(ozet.get("cari_alacak")))
        a2.configure(
            text=(
                "Müşteri bakiyeleri (+)"
                if ozet.get("cari_alacak") is not None
                else "Veri bağlantısı bekleniyor"
            )
        )
        d3.configure(text=_deger_sayi(ozet.get("kritik_stok")))
        a3.configure(text=ozet.get("kritik_aciklama") or "Veri bağlantısı bekleniyor")

    from ui_bg import arka_planda

    arka_planda(app, ozet_verileri_topla, on_ok=_ozet_doldur, on_err=lambda _e: _ozet_doldur({}))

    soz_f = tk.Frame(pad, bg=ACIK_BG)
    soz_f.pack(fill="x", pady=(0, 12))

    def _soz_hatirlatma(metin):
        if not metin or not soz_f.winfo_exists():
            return
        kutu = tk.Frame(soz_f, bg=BEYAZ, highlightthickness=1, highlightbackground=UYARI)
        kutu.pack(fill="x", padx=6)
        tk.Label(
            kutu, text="Ödeme sözü hatırlatması", bg=BEYAZ, fg=UYARI, font=("Segoe UI", 10, "bold")
        ).pack(side="left", padx=(12, 8), pady=8)
        tk.Label(kutu, text=metin, bg=BEYAZ, fg=LACIVERT, font=FONT_KUCUK, justify="left").pack(
            side="left", padx=4, pady=8
        )

        def _ac():
            from odeme_sozu_ui import OdemeSozleriMerkezDialog

            OdemeSozleriMerkezDialog(app)

        ttk.Button(kutu, text="Ödeme Sözleri Takvimi", command=_ac).pack(side="right", padx=10, pady=6)

    def _soz_metni():
        from database.odeme_sozu_service import OdemeSozuService

        return OdemeSozuService.hatirlatma_metni()

    arka_planda(app, _soz_metni, on_ok=_soz_hatirlatma, on_err=lambda _e: None)

    # —— Modül kartları ——
    tk.Label(
        pad, text="Modüller", bg=ACIK_BG, fg=LACIVERT, font=("Segoe UI", 12, "bold")
    ).pack(anchor="w", pady=(4, 8))

    mod_f = tk.Frame(pad, bg=ACIK_BG)
    mod_f.pack(fill="x")
    for c in range(4):
        mod_f.columnconfigure(c, weight=1, uniform="mod")

    def _modul_tikla(anahtar):
        app.sayfa_goster(anahtar, ust_duzey=True)

    for i, (baslik, anahtar, simge, aciklama) in enumerate(MODUL_KARTLARI):
        r, c = divmod(i, 4)
        k = tk.Frame(mod_f, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI, cursor="hand2")
        k.grid(row=r, column=c, sticky="nsew", padx=6, pady=6)
        ust = tk.Frame(k, bg=BEYAZ)
        ust.pack(fill="x", padx=12, pady=(12, 4))
        tk.Label(ust, text=simge, bg=BEYAZ, fg=SARI, font=("Segoe UI", 14)).pack(side="left")
        tk.Label(ust, text=baslik, bg=BEYAZ, fg=LACIVERT, font=FONT_UI_BOLD).pack(side="left", padx=8)
        if anahtar == "hizli_satis":
            tk.Frame(k, bg=SARI, height=2).pack(fill="x", padx=12)
        tk.Label(
            k, text=aciklama, bg=BEYAZ, fg=PASIF, font=FONT_KUCUK, wraplength=200, justify="left"
        ).pack(anchor="w", padx=12, pady=(6, 14))

        def _bind_all(widget, a=anahtar):
            widget.bind("<Button-1>", lambda _e, x=a: _modul_tikla(x))
            for ch in widget.winfo_children():
                _bind_all(ch, a)

        _bind_all(k)

    # —— Hızlı işlemler ——
    tk.Label(
        pad, text="Hızlı İşlemler", bg=ACIK_BG, fg=LACIVERT, font=("Segoe UI", 12, "bold")
    ).pack(anchor="w", pady=(16, 8))
    hiz_f = tk.Frame(pad, bg=ACIK_BG)
    hiz_f.pack(fill="x")

    def _hizli(kod: str):
        _hizli_islem_calistir(app, kod)

    for i, (etiket, kod) in enumerate(HIZLI_ISLEMLER):
        onemli = kod in ("yeni_satis", "barkodlu_satis", "gun_sonu", "yeni_alis_siparis")
        b = tk.Button(
            hiz_f,
            text=etiket,
            command=lambda k=kod: _hizli(k),
            bg=SARI if onemli else BEYAZ,
            fg=KOYU_LACIVERT if onemli else LACIVERT,
            activebackground=SARI_HOVER if onemli else ACIK_BG,
            relief="flat",
            bd=0,
            padx=12,
            pady=8,
            font=FONT_ALT,
            cursor="hand2",
            highlightthickness=1,
            highlightbackground=SARI if onemli else CIZGI,
        )
        b.grid(row=i // 4, column=i % 4, sticky="ew", padx=4, pady=4)
    for c in range(4):
        hiz_f.columnconfigure(c, weight=1)

    # —— Son işlemler ——
    tk.Label(
        pad, text="Son İşlemler", bg=ACIK_BG, fg=LACIVERT, font=("Segoe UI", 12, "bold")
    ).pack(anchor="w", pady=(16, 8))

    tablo_f = tk.Frame(pad, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
    tablo_f.pack(fill="both", expand=True)
    kolonlar = ("tarih", "saat", "islem", "belge", "cari", "tutar", "modul")
    tablo = ttk.Treeview(
        tablo_f, columns=kolonlar, show="headings", height=8, style="AnaPanel.Treeview"
    )
    basliklar = {
        "tarih": "Tarih",
        "saat": "Saat",
        "islem": "İşlem",
        "belge": "Belge No",
        "cari": "Cari / Açıklama",
        "tutar": "Tutar",
        "modul": "Modül",
    }
    gen = {"tarih": 90, "saat": 60, "islem": 120, "belge": 110, "cari": 180, "tutar": 90, "modul": 80}
    for k in kolonlar:
        tablo.heading(k, text=basliklar[k])
        tablo.column(k, width=gen[k], anchor="w")
    vsb2 = ttk.Scrollbar(tablo_f, orient="vertical", command=tablo.yview)
    tablo.configure(yscrollcommand=vsb2.set)
    tablo.pack(side="left", fill="both", expand=True)
    vsb2.pack(side="right", fill="y")
    tablo.tag_configure("tek", background=BEYAZ)
    tablo.tag_configure("cift", background="#EEF2F6")

    kayitlar = son_islemleri_topla()
    if not kayitlar:
        tablo.insert(
            "",
            "end",
            values=("", "", "Henüz işlem kaydı yok", "", "", "", ""),
            tags=("tek",),
        )
    else:
        for i, s in enumerate(kayitlar):
            tablo.insert(
                "",
                "end",
                values=(
                    s.get("tarih", ""),
                    s.get("saat", ""),
                    s.get("islem", ""),
                    s.get("belge", ""),
                    s.get("cari", ""),
                    s.get("tutar", ""),
                    s.get("modul", ""),
                ),
                tags=("cift" if i % 2 else "tek",),
            )

    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk:
        kabuk.durum_guncelle()


def _hazirlaniyor(app, ad: str) -> None:
    messagebox.showinfo("Bilgi", f"{ad}\n\nBu özellik hazırlanıyor.", parent=app)


def _hizli_islem_calistir(app, kod: str) -> None:
    if kod == "yeni_satis":
        if hasattr(app, "hizli_fatura_ac"):
            app._menu_islemi(app.hizli_fatura_ac)
        else:
            _hazirlaniyor(app, "Yeni Satış")
    elif kod == "yeni_tahsilat":
        if hasattr(app, "tahsilat_makbuzu_ac"):
            app._menu_islemi(app.tahsilat_makbuzu_ac)
        else:
            _hazirlaniyor(app, "Yeni Tahsilat")
    elif kod == "yeni_odeme":
        if hasattr(app, "odeme_makbuzu_ac"):
            app._menu_islemi(app.odeme_makbuzu_ac)
        else:
            _hazirlaniyor(app, "Yeni Ödeme")
    elif kod == "yeni_alis_siparis":
        if hasattr(app, "hizli_alis_siparis_ac"):
            app._menu_islemi(app.hizli_alis_siparis_ac)
        else:
            _hazirlaniyor(app, "Yeni Alış Siparişi")
    elif kod == "musteri_karti":
        if hasattr(app, "musteri_karti_ac"):
            app._menu_islemi(app.musteri_karti_ac)
        elif hasattr(app, "cariler_goster"):
            # Eski yedek: liste yerine mümkünse boş kart
            try:
                from cari_kart_ui import CariDialog

                app._menu_islemi(lambda: CariDialog(app, cari=None, cari_turu="Müşteri"))
            except Exception:
                app._menu_islemi(lambda: (app._icerigi_temizle(), app.cariler_goster()))
        else:
            _hazirlaniyor(app, "Müşteri Kartı")
    elif kod == "stok_sorgula":
        if hasattr(app, "stok_kartlari_goster"):
            nesil = int(getattr(app, "_bolum_nav_nesil", 0))
            app.sayfa_goster("stoklar", ust_duzey=True)

            def _kartlar(deneme=0):
                # Stoklar ekranı öne gelip yüklemesi bitince onun içinde aç
                if int(getattr(app, "_bolum_nav_nesil", 0)) != nesil:
                    return
                if getattr(app, "_busy_pending", False) or getattr(app, "_aktif_sayfa", None) != "stoklar":
                    if deneme < 100:
                        app.after(50, lambda: _kartlar(deneme + 1))
                    return
                app._menu_islemi(app.stok_kartlari_goster)

            app.after(50, _kartlar)
        else:
            _hazirlaniyor(app, "Stok Sorgula")
    elif kod == "fiyat_gor":
        _hazirlaniyor(app, "Fiyat Gör")
    elif kod == "barkodlu_satis":
        app.sayfa_goster("hizli_satis")
    elif kod == "gun_sonu":
        try:
            from hizli_satis_gun_sonu_ui import HizliSatisGunSonuDialog

            HizliSatisGunSonuDialog(app)
        except Exception as hata:
            import logging

            logging.getLogger(__name__).exception("Ana panel Gün Sonu açılamadı")
            messagebox.showerror(
                "Gün Sonu",
                "Gün Sonu ekranı açılamadı.\n\n" + str(hata),
                parent=app,
            )
    else:
        _hazirlaniyor(app, "İşlem")


def raporlar_menusu_goster(app) -> None:
    """Raporlar hub — mevcut rapor giriş noktalarına yönlendirir."""
    from doviz_kur_ui import doviz_kur_yonetimi_goster
    from doviz_rapor_ui import doviz_raporlari_goster

    app._icerigi_temizle()
    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk:
        kabuk.menu_secili_guncelle("raporlar")
    ttk.Label(app.icerik, text="RAPORLAR", style="Baslik.TLabel").pack(anchor="w", padx=20, pady=(16, 0))
    ttk.Label(
        app.icerik,
        text="Mevcut rapor ekranlarına buradan ulaşın.",
        style="AnaPanelMuted.TLabel",
    ).pack(anchor="w", padx=20, pady=(8, 0))
    alt = ttk.Frame(app.icerik, style="AnaPanel.TFrame")
    alt.pack(fill="x", padx=20, pady=(24, 0))
    alt.columnconfigure(0, weight=1, minsize=420)
    ogeler = (
        ("SATIŞ RAPORLARI", getattr(app, "satis_raporlari_goster", None)),
        ("SATIN ALMA RAPORLARI", getattr(app, "alis_raporlari_goster", None)),
        ("STOK RAPORLARI", getattr(app, "stok_raporlari_goster", None)),
        ("KDV RAPORU", lambda: __import__("kdv_raporu_ui").kdv_raporu_goster(app, "raporlar")),
        ("DÖVİZ KURLARI", lambda: doviz_kur_yonetimi_goster(app)),
        ("DÖVİZ BAZINDA RAPORLAR", lambda: doviz_raporlari_goster(app)),
        ("ÖZET TABLOLAR", lambda: app.sayfa_goster("ozet_tablolar")),
    )
    for i, (baslik, komut) in enumerate(ogeler):
        if komut is None:
            continue
        app._alt_menu_dugme(alt, baslik, komut, row=i, column=0, sticky="ew", pady=4)
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: raporlar_menusu_goster(app))


def ayarlar_goster(app) -> None:
    app._icerigi_temizle()
    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk:
        kabuk.menu_secili_guncelle("ayarlar")
    ttk.Label(app.icerik, text="AYARLAR", style="Baslik.TLabel").pack(anchor="w", padx=20, pady=(16, 0))
    ttk.Label(
        app.icerik,
        text="Oturum ve sistem tercihleri.",
        style="AnaPanelMuted.TLabel",
    ).pack(anchor="w", padx=20, pady=(8, 0))
    alt = ttk.Frame(app.icerik)
    alt.pack(fill="x", padx=20, pady=(24, 0))
    alt.columnconfigure(0, weight=1, minsize=420)
    from sistem_ui import hakkinda_goster
    from satis_ayarlari_ui import satis_ayarlari_goster

    def _muhasebelestirme():
        from muhasebelestirme_ui import muhasebelestirme_ayarlari_goster

        muhasebelestirme_ayarlari_goster(app)

    def _hizli_satis_ayarlari():
        from hizli_satis_ayarlari_ui import hizli_satis_ayarlari_goster

        hizli_satis_ayarlari_goster(app)

    def _kart_turleri():
        from kart_turleri_gruplari_ui import kart_turleri_gruplari_goster

        kart_turleri_gruplari_goster(app, geri_fn=lambda: ayarlar_goster(app))

    def _tema():
        from tema_ayar_ui import tema_ayarlari_ac

        tema_ayarlari_ac(app)

    def _fiyat_gorunum():
        from fiyat_gorunum_ui import fiyat_gorunum_goster

        fiyat_gorunum_goster(app)

    def _firma_donem():
        from devir_ui import firma_donem_islemleri_goster

        firma_donem_islemleri_goster(app)

    for i, (baslik, komut) in enumerate(
        (
            ("GÖRÜNÜM / TEMA", _tema),
            ("FİYAT GÖRÜNÜMÜ", _fiyat_gorunum),
            ("KART TÜRLERİ VE GRUPLARI", _kart_turleri),
            ("SATIŞ AYARLARI", lambda: satis_ayarlari_goster(app)),
            ("HIZLI SATIŞ AYARLARI", _hizli_satis_ayarlari),
            ("MUHASEBELEŞTİRME AYARLARI", _muhasebelestirme),
            ("FİRMA VE DÖNEM İŞLEMLERİ", _firma_donem),
            ("FİRMA DEĞİŞTİR", app.firma_degistir_ac),
            ("DÖNEM DEĞİŞTİR", app.donem_degistir_ac),
            ("KULLANICI DEĞİŞTİR", app.aktif_kullanici_degistir_ac),
            ("ŞİFRE DEĞİŞTİR", app.sifre_degistir_ac),
            ("OTOMATİK EKRAN KİLİDİ", app.ekran_kilidi_ayari_ac),
            ("HAKKINDA", lambda: hakkinda_goster(app)),
            ("KULLANICI VE FİRMA YÖNETİMİ", lambda: app.sayfa_goster("sistem")),
        )
    ):
        app._alt_menu_dugme(alt, baslik, komut, row=i, column=0, sticky="ew", pady=4)
