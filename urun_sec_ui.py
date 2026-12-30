"""Fatura/sipariş satırları için ürün seçim diyaloğu — kurumsal liste görünümü."""

from __future__ import annotations

import tkinter as tk
from decimal import Decimal
from tkinter import ttk

from database.stok_service import StokService

# Cin Muhasebe fatura renkleri (yalnız bu diyaloğun Treeview stili)
_LACIVERT = "#0B2A4A"
_ZEBRA = "#EEF3F8"
_HOVER = "#FFF8E1"
_BEYAZ = "#FFFFFF"
_STIL_ADI = "UrunSecKurumsal.Treeview"
_STIL_HEAD = "UrunSecKurumsal.Treeview.Heading"

# Callback sözleşmesi: (kod, ad, birim, stok, fiyat, kaynak[, kdv[, product_id]])
# Görünen kolonlar farklı olabilir; sec() bu sırayı korur.


def _satis_fiyati_nesneden(stok, varsayilan=Decimal("0")) -> Decimal:
    """Yüklü stok.fiyatlar ilişkisinden SATIŞ FİYATI 1 (ekstra DB yok)."""
    fiyatlar = getattr(stok, "fiyatlar", None) or []
    for fiyat in fiyatlar:
        if (fiyat.fiyat_adi or "").strip().upper() == "SATIŞ FİYATI 1":
            return Decimal(str(fiyat.tutar))
    for fiyat in fiyatlar:
        ad = (fiyat.fiyat_adi or "").strip().upper()
        if ad.startswith("SATIŞ FİYATI"):
            return Decimal(str(fiyat.tutar))
    return Decimal(str(varsayilan))


def _para_tr(tutar) -> str:
    try:
        d = Decimal(str(tutar if tutar is not None else 0))
    except Exception:
        d = Decimal("0")
    metin = f"{d:,.2f}"
    return metin.replace(",", "X").replace(".", ",").replace("X", ".") + " TL"


def _mik_goster(miktar) -> str:
    try:
        d = Decimal(str(miktar if miktar is not None else 0))
    except Exception:
        return "0"
    return f"{d:f}".rstrip("0").rstrip(".") or "0"


def _barkod_goster(stok) -> str:
    ana = (getattr(stok, "barkod", None) or "").strip()
    if ana:
        return ana
    for b in getattr(stok, "barkodlar", None) or []:
        kod = (getattr(b, "barkod", None) or "").strip()
        if kod:
            return kod
    return ""


def _kurumsal_stil_kur(root) -> None:
    """Yalnız UrunSecKurumsal.* stili — diğer Treeview'lara dokunma."""
    stil = ttk.Style(root)
    try:
        stil.theme_use(stil.theme_use())
    except tk.TclError:
        pass
    stil.configure(
        _STIL_ADI,
        font=("Segoe UI Semibold", 11),
        rowheight=32,
        background=_BEYAZ,
        fieldbackground=_BEYAZ,
        foreground="#172B4D",
        borderwidth=0,
    )
    stil.configure(
        _STIL_HEAD,
        font=("Segoe UI", 12, "bold"),
        background="#E8EEF5",
        foreground=_LACIVERT,
        relief="flat",
    )
    stil.map(
        _STIL_ADI,
        background=[("selected", _LACIVERT)],
        foreground=[("selected", _BEYAZ)],
    )


class UrunSecDialog(tk.Toplevel):
    """Ürün kodu / adı filtreli seçim; bulunamazsa yeni stok kartı açar.

    ayrintili=True ise stok listesindeki gibi 5 kelimelik ayrıntılı ürün araması açılır.
    """

    def __init__(
        self,
        parent,
        query="",
        on_select=None,
        kod="",
        ad="",
        sadece_stokta=False,
        depo_ad=None,
        ayrintili=False,
        coklu=False,
        kapsam="aktif",
        kaynak_dagilimi=False,
        ek_kosullar=(),
    ):
        super().__init__(parent)
        self.ek_kosullar = tuple(ek_kosullar or ())
        from database.stok_kapsam import kapsam_coz

        self.kapsam = kapsam_coz(kapsam)
        self.coklu = bool(coklu)
        self._secim_sirasi: list[str] = []
        self.title("Ürün Seçimi" + (" — Stokta Olanlar" if sadece_stokta else ""))
        self.geometry("1040x520" if ayrintili else "980x420")
        self.minsize(720, 280)
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        try:
            from ui_pencere import popup_ortala

            popup_ortala(
                self,
                parent,
                genislik=1040 if ayrintili else 980,
                yukseklik=520 if ayrintili else 420,
            )
        except Exception:
            pass
        self.on_select = on_select
        self._urunler = []
        self._arama_after = None
        self._hover_iid = None
        self.sadece_stokta = bool(sadece_stokta)
        self.depo_ad = (depo_ad or "").strip() or None
        self.ayrintili = bool(ayrintili)
        self.kaynak_dagilimi = bool(kaynak_dagilimi and self.depo_ad)
        self._dagilim = {}

        kod = (kod or "").strip()
        ad = (ad or "").strip()
        query = (query or "").strip()
        if query and not kod and not ad:
            if " " in query or len(query) >= 3:
                ad = query
            else:
                kod = query

        _kurumsal_stil_kur(self)

        ust = ttk.Frame(self, padding=(12, 10, 12, 4))
        ust.pack(fill="x")
        if self.ayrintili:
            ttk.Label(ust, text="Hızlı Ara (kod / barkod):").pack(side="left")
            self.kod_filtre = ttk.Entry(ust, width=28)
            self.kod_filtre.pack(side="left", padx=(6, 10))
            self.kod_filtre.insert(0, kod or ad)
            self.ad_filtre = ttk.Entry(ust)
            ttk.Button(ust, text="Ara", command=self.listeyi_yenile).pack(side="left")
            self.kayit_sayisi = ttk.Label(ust, text="Bulunan: 0")
            self.kayit_sayisi.pack(side="right")

            ayrinti = ttk.LabelFrame(self, text="Ayrıntılı Ürün Arama", padding=10)
            ayrinti.pack(fill="x", padx=12, pady=(0, 4))
            kutular = ttk.Frame(ayrinti)
            kutular.pack(fill="x")
            self._ayrinti_ph = (
                "1. kelimeyi yazın",
                "2. kelimeyi yazın",
                "3. kelimeyi yazın",
                "4. kelimeyi yazın",
                "5. kelimeyi yazın",
            )
            self.ayrinti_kutular = []
            ilk_kelimeler = [p for p in (ad or "").split() if p][:5]
            for i, ph in enumerate(self._ayrinti_ph):
                col = ttk.Frame(kutular)
                col.pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 6, 0))
                ttk.Label(col, text=f"Ürün Kelimesi {i + 1}").pack(anchor="w")
                e = ttk.Entry(col)
                e.pack(fill="x", pady=(2, 0))
                if i < len(ilk_kelimeler):
                    e.insert(0, ilk_kelimeler[i])
                else:
                    self._placeholder_kur(e, ph)
                e.bind("<Return>", lambda _ev: self.listeyi_yenile())
                e.bind("<KeyRelease>", self._arama_gecikmeli)
                self.ayrinti_kutular.append(e)
            kontrol = ttk.Frame(ayrinti)
            kontrol.pack(fill="x", pady=(8, 0))
            ttk.Label(kontrol, text="Arama Yöntemi:").pack(side="left")
            self.ayrinti_yontem = ttk.Combobox(
                kontrol,
                values=("Tüm kelimeler bulunsun", "Kelimelerden herhangi biri bulunsun"),
                state="readonly",
                width=34,
            )
            self.ayrinti_yontem.set("Tüm kelimeler bulunsun")
            self.ayrinti_yontem.pack(side="left", padx=8)
            self.ayrinti_yontem.bind("<<ComboboxSelected>>", lambda _e: self.listeyi_yenile())
            ttk.Button(kontrol, text="Temizle", command=self._ayrinti_temizle).pack(side="left", padx=4)
            ttk.Label(
                ayrinti,
                text="Kelime sırası önemli değildir; her kutu ürün adının herhangi bir yerinde bağımsız aranır.",
                foreground="#627D98",
            ).pack(anchor="w", pady=(6, 0))
            self.kod_filtre.bind("<KeyRelease>", self._arama_gecikmeli)
            self.kod_filtre.bind("<Return>", lambda _e: self.listeyi_yenile())
        else:
            ttk.Label(ust, text="Ürün Kodu").grid(row=0, column=0, sticky="w", padx=(0, 6))
            self.kod_filtre = ttk.Entry(ust, width=22)
            self.kod_filtre.grid(row=0, column=1, sticky="w", padx=(0, 16))
            self.kod_filtre.insert(0, kod)
            ttk.Label(ust, text="Ürün Adı").grid(row=0, column=2, sticky="w", padx=(0, 6))
            self.ad_filtre = ttk.Entry(ust, width=40)
            self.ad_filtre.grid(row=0, column=3, sticky="ew")
            self.ad_filtre.insert(0, ad)
            ust.columnconfigure(3, weight=1)
            ttk.Button(ust, text="Ara", command=self.listeyi_yenile).grid(row=0, column=4, padx=(10, 0))
            self.kod_filtre.bind("<KeyRelease>", self._arama_gecikmeli)
            self.ad_filtre.bind("<KeyRelease>", self._arama_gecikmeli)
            self.kod_filtre.bind("<Return>", lambda _e: self.listeyi_yenile())
            self.ad_filtre.bind("<Return>", lambda _e: self.listeyi_yenile())
            self.kayit_sayisi = ttk.Label(ust, text="")
            self.kayit_sayisi.grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))
            self.ayrinti_kutular = []
            self.ayrinti_yontem = None

        bos_metin = (
            "Aradığınız ürün bulunamadı. Yeni stok kartı oluşturabilirsiniz."
            if not self.sadece_stokta
            else "Stokta ürün bulunamadı. Yeni stok kartı oluşturabilir veya STOK LİSTESİ'ni kullanabilirsiniz."
        )
        self.bos_lbl = ttk.Label(self, text=bos_metin, foreground="#a33")
        self._bilgi_cerceve = ttk.Frame(self)
        self._bilgi_cerceve.pack(fill="x", padx=12)
        self._bos_yeni_btn = ttk.Button(
            self._bilgi_cerceve,
            text="+ Yeni Ürün Ekle",
            command=self.yeni_urun,
        )
        if self.sadece_stokta:
            ttk.Label(
                self._bilgi_cerceve,
                text="Yalnızca stoğu olan ürünler listelenir. (En az 3 karakter · kelime sırası serbest)",
                foreground="#555555",
            ).pack(anchor="w", pady=(0, 2))

        kolonlar = ("kod", "ad", "barkod", "birim", "stok", "fiyat")
        ek_kolonlar = ()
        if self.kaynak_dagilimi:
            from konsinye_kaynak_ui import DAGILIM_KOLONLARI

            ek_kolonlar = DAGILIM_KOLONLARI
            kolonlar = kolonlar + tuple(k for k, *_ in ek_kolonlar)
        cerceve = ttk.Frame(self)
        cerceve.pack(fill="both", expand=True, padx=12, pady=4)
        self.tablo = ttk.Treeview(
            cerceve,
            columns=kolonlar,
            show="headings",
            selectmode="extended" if self.coklu else "browse",
            style=_STIL_ADI,
            height=8,
        )
        if self.coklu:
            self.tablo.bind("<<TreeviewSelect>>", self._secim_sirasi_guncelle, add="+")
        for kolon, baslik, genislik, ank in (
            ("kod", "Stok Kodu", 110, "center"),
            ("ad", "Ürün Adı", 360, "w"),
            ("barkod", "Barkod", 130, "center"),
            ("birim", "Birim", 70, "center"),
            ("stok", "Mevcut Stok", 100, "e"),
            ("fiyat", "Satış Fiyatı", 120, "e"),
        ):
            self.tablo.heading(kolon, text=baslik, anchor=ank)
            self.tablo.column(
                kolon,
                width=genislik,
                minwidth=60 if kolon != "ad" else 180,
                stretch=(kolon == "ad"),
                anchor=ank,
            )
        if ek_kolonlar:
            for kolon, baslik, genislik in ek_kolonlar:
                self.tablo.heading(kolon, text=baslik, anchor="e")
                self.tablo.column(kolon, width=genislik + 10, minwidth=80, stretch=False, anchor="e")
            self.tablo.column("ad", width=260)
            self.geometry("1120x520" if ayrintili else "1120x420")
            self.tablo.configure(displaycolumns=("kod", "ad", "barkod", "birim",
                                                 *(k for k, *_ in ek_kolonlar), "fiyat"))
        dikey = ttk.Scrollbar(cerceve, orient="vertical", command=self.tablo.yview)
        yatay = ttk.Scrollbar(cerceve, orient="horizontal", command=self.tablo.xview)
        self.tablo.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
        self.tablo.grid(row=0, column=0, sticky="nsew")
        dikey.grid(row=0, column=1, sticky="ns")
        yatay.grid(row=1, column=0, sticky="ew")
        cerceve.rowconfigure(0, weight=1)
        cerceve.columnconfigure(0, weight=1)

        self.tablo.tag_configure("tek", background=_BEYAZ, foreground="#172B4D")
        self.tablo.tag_configure("cift", background=_ZEBRA, foreground="#172B4D")
        self.tablo.tag_configure("hover", background=_HOVER, foreground="#172B4D")

        self.tablo.bind("<Double-1>", self._cift_tik)
        self.tablo.bind("<Button-1>", self._tek_tik, add="+")
        self.tablo.bind("<Return>", lambda _e: self.sec())
        self.tablo.bind("<Escape>", lambda _e: self.destroy())
        self.tablo.bind("<Motion>", self._hover)
        self.tablo.bind("<Leave>", self._hover_temizle)
        self.tablo.bind("<Up>", self._klavye_yukari)
        self.tablo.bind("<Down>", self._klavye_asagi)
        self.bind("<Escape>", lambda _e: self.destroy())
        # Entry'de yazarken ↑↓ imleç hareketi bozulmasın; tablo odaktayken gezin
        for w in (getattr(self, "kod_filtre", None), getattr(self, "ad_filtre", None)):
            if w is None:
                continue
            w.bind("<Down>", self._odak_tabloya)
            w.bind("<Return>", self._entry_enter)

        alt = ttk.Frame(self, padding=12)
        alt.pack(fill="x")
        self.yeni_btn = ttk.Button(alt, text="+ Yeni Ürün Ekle", command=self.yeni_urun)
        self.yeni_btn.pack(side="left")
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        ttk.Button(alt, text="Seç", command=self.sec).pack(side="right", padx=8)
        if self.coklu:
            ttk.Label(
                alt,
                text="Ctrl+tık ile birden fazla ürün seçebilirsiniz (seçim sırasıyla eklenir).",
                foreground="#627D98",
            ).pack(side="left", padx=12)

        self.listeyi_yenile()
        if self.ayrintili:
            self.kod_filtre.focus_set()
            self.kod_filtre.icursor("end")
        elif ad and not kod:
            self.ad_filtre.focus_set()
            self.ad_filtre.icursor("end")
        else:
            self.kod_filtre.focus_set()
            self.kod_filtre.icursor("end")

    def _placeholder_kur(self, entry, placeholder: str):
        entry._ph = placeholder  # type: ignore[attr-defined]
        entry.insert(0, placeholder)
        try:
            entry.configure(foreground="#98A2B3")
        except tk.TclError:
            pass

        def _in(_e=None, w=entry, ph=placeholder):
            if w.get() == ph:
                w.delete(0, "end")
                try:
                    w.configure(foreground="#172B4D")
                except tk.TclError:
                    pass

        def _out(_e=None, w=entry, ph=placeholder):
            if not w.get().strip():
                w.delete(0, "end")
                w.insert(0, ph)
                try:
                    w.configure(foreground="#98A2B3")
                except tk.TclError:
                    pass

        entry.bind("<FocusIn>", _in, add="+")
        entry.bind("<FocusOut>", _out, add="+")

    def _ayrinti_deger(self, entry) -> str:
        metin = (entry.get() or "").strip()
        ph = getattr(entry, "_ph", "")
        if ph and metin == ph:
            return ""
        return metin

    def _ayrinti_kelimeler(self) -> list[str]:
        return [self._ayrinti_deger(e) for e in getattr(self, "ayrinti_kutular", []) or []]

    def _ayrinti_yontem_kod(self) -> str:
        metin = ""
        if getattr(self, "ayrinti_yontem", None):
            metin = (self.ayrinti_yontem.get() or "").strip()
        if "herhangi" in metin.casefold():
            return "or"
        return "and"

    def _ayrinti_temizle(self):
        for e in getattr(self, "ayrinti_kutular", []) or []:
            ph = getattr(e, "_ph", "")
            e.delete(0, "end")
            if ph:
                e.insert(0, ph)
                try:
                    e.configure(foreground="#98A2B3")
                except tk.TclError:
                    pass
        if getattr(self, "ayrinti_yontem", None):
            self.ayrinti_yontem.set("Tüm kelimeler bulunsun")
        if getattr(self, "kod_filtre", None):
            self.kod_filtre.delete(0, "end")
        self.listeyi_yenile()

    def _arama_gecikmeli(self, _event=None):
        if self._arama_after is not None:
            try:
                self.after_cancel(self._arama_after)
            except tk.TclError:
                pass
        self._arama_after = self.after(280, self.listeyi_yenile)

    def _yukseklik_ayarla(self, kayit_sayisi: int) -> None:
        """Az sonuçta boş alan bırakma; çok sonuçta kaydırma."""
        h = max(4, min(14, kayit_sayisi if kayit_sayisi > 0 else 4))
        try:
            self.tablo.configure(height=h)
        except tk.TclError:
            pass
        # Pencere yüksekliği: üst + satırlar + alt
        try:
            baz = 220 if self.ayrintili else 160
            self.geometry(f"{max(self.winfo_width(), 900)}x{baz + h * 34}")
        except tk.TclError:
            pass

    def listeyi_yenile(self):
        self._arama_after = None
        self._hover_iid = None
        for item in self.tablo.get_children():
            self.tablo.delete(item)
        if getattr(self, "kayit_sayisi", None):
            self.kayit_sayisi.configure(text="Aranıyor…")

        ayrintili = self.ayrintili
        sadece_stokta = self.sadece_stokta
        depo_ad = self.depo_ad
        token = getattr(self, "_liste_token", 0) + 1
        self._liste_token = token

        if ayrintili:
            hizli = self.kod_filtre.get().strip()
            kelimeler = self._ayrinti_kelimeler()
            yontem = self._ayrinti_yontem_kod()

            kapsam = self.kapsam

            def _yukle():
                return StokService.stoklari_ayrintili_ara(
                    kelimeler,
                    yontem=yontem,
                    hizli_arama=hizli,
                    min_harf=2,
                    kapsam=kapsam,
                    sadece_stokta=bool(sadece_stokta),
                    depo_ad=depo_ad if sadece_stokta else None,
                )

        else:
            kod = self.kod_filtre.get().strip()
            ad = self.ad_filtre.get().strip()
            from database.search_service import tokenize_query

            birlesik = " ".join(p for p in (kod, ad) if p).strip()
            kapsam = self.kapsam
            ek = self.ek_kosullar

            def _yukle():
                if not tokenize_query(birlesik):
                    return []
                return StokService.stoklari_filtrele(
                    kod=kod,
                    ad=ad,
                    limit=80,
                    sadece_stokta=sadece_stokta,
                    depo_ad=depo_ad if sadece_stokta else None,
                    kelime_sirasiz=True,
                    min_ad_harf=2,
                    kapsam=kapsam,
                    ek_kosullar=ek,
                )

        def _doldur(urunler):
            if getattr(self, "_liste_token", 0) != token:
                return
            if not self.winfo_exists():
                return
            self._urunler = urunler or []
            self._listeyi_tabloya_yaz()

        def _hata(exc):
            if getattr(self, "_liste_token", 0) != token:
                return
            if getattr(self, "kayit_sayisi", None):
                self.kayit_sayisi.configure(text="Arama hatası")
            try:
                from tkinter import messagebox

                messagebox.showerror("Ürün seçimi", str(exc), parent=self)
            except Exception:
                pass

        from ui_bg import arka_planda

        if self.kaynak_dagilimi:
            temel_yukle, temel_doldur = _yukle, _doldur

            def _yukle():
                from konsinye_kaynak_ui import dagilim_hucreleri

                urunler = temel_yukle() or []
                return urunler, dagilim_hucreleri([u.id for u in urunler], depo_ad)

            def _doldur(sonuc):
                if getattr(self, "_liste_token", 0) != token:
                    return
                self._dagilim = sonuc[1]
                temel_doldur(sonuc[0])

        arka_planda(self, _yukle, on_ok=_doldur, on_err=_hata)

    def _listeyi_tabloya_yaz(self):
        """Arama sonucu hazır; Treeview'ı doldur (ana thread)."""
        self._secim_sirasi = []
        for item in self.tablo.get_children():
            self.tablo.delete(item)

        for sira, stok in enumerate(self._urunler):
            fiyat = _satis_fiyati_nesneden(stok)
            mevcut = sum((lot.kalan_miktar for lot in (stok.lotlar or [])), Decimal("0"))
            tag = "cift" if sira % 2 else "tek"
            ek = ()
            if self.kaynak_dagilimi:
                d = self._dagilim.get(int(stok.id)) or {}
                ek = tuple(d.get(k, "—") for k in ("kendi_stok", "alinan_konsinye", "toplam_fiziksel"))
            self.tablo.insert(
                "",
                "end",
                iid=str(sira),
                tags=(tag,),
                values=(
                    stok.stok_kodu,
                    stok.stok_adi,
                    _barkod_goster(stok),
                    stok.birim or "Adet",
                    _mik_goster(mevcut),
                    _para_tr(fiyat),
                    *ek,
                ),
            )

        self._yukseklik_ayarla(len(self._urunler))
        if getattr(self, "kayit_sayisi", None):
            self.kayit_sayisi.configure(text=f"Bulunan: {len(self._urunler)}")
        try:
            self.bos_lbl.pack_forget()
        except tk.TclError:
            pass
        if self._urunler:
            ilk = "0"
            self.tablo.selection_set(ilk)
            self.tablo.focus(ilk)
            self.tablo.see(ilk)
            if hasattr(self, "yeni_btn"):
                self.yeni_btn.configure(text="+ Yeni Ürün Ekle")
            try:
                self._bos_yeni_btn.pack_forget()
            except tk.TclError:
                pass
        else:
            self.bos_lbl.pack(in_=self._bilgi_cerceve, anchor="w", pady=(0, 4))
            # Boş sonuçta da «+ Yeni Ürün Ekle» görünür kalsın
            if hasattr(self, "_bos_yeni_btn"):
                self._bos_yeni_btn.pack(anchor="w", pady=(0, 4))
            if hasattr(self, "yeni_btn"):
                self.yeni_btn.configure(text="+ Yeni Ürün Ekle")

    def _callback_degerleri(self, stok) -> tuple:
        """Sözleşme: kod, ad, birim, stok, fiyat, kaynak, kdv[, product_id]."""
        fiyat = _satis_fiyati_nesneden(stok)
        mevcut = sum((lot.kalan_miktar for lot in (stok.lotlar or [])), Decimal("0"))
        kdv = getattr(stok, "kdv_orani", None)
        from database.fatura_kdv_service import kdv_deger, satir_kdv_metin_sayisal

        kdv_metin = satir_kdv_metin_sayisal(kdv_deger(kdv))
        try:
            product_id = int(getattr(stok, "id", 0) or 0) or None
        except (TypeError, ValueError):
            product_id = None
        return (
            stok.stok_kodu,
            stok.stok_adi,
            stok.birim or "Adet",
            _mik_goster(mevcut),
            f"{fiyat:f}".rstrip("0").rstrip(".") or "0",
            "Stok Kartı",
            kdv_metin,
            product_id,
        )

    def _tek_tik(self, event):
        """Satırın herhangi bir yerine tıklanınca tüm satır seçilsin."""
        row = self.tablo.identify_row(event.y)
        if self.coklu and int(getattr(event, "state", 0) or 0) & 0x5:
            return
        if row:
            self.tablo.selection_set(row)
            self.tablo.focus(row)

    def _secim_sirasi_guncelle(self, _event=None):
        secili = set(self.tablo.selection())
        self._secim_sirasi = [i for i in self._secim_sirasi if i in secili]
        for iid in self.tablo.selection():
            if iid not in self._secim_sirasi:
                self._secim_sirasi.append(iid)

    def _cift_tik(self, _event=None):
        self.sec()
        return "break"

    def _hover(self, event):
        row = self.tablo.identify_row(event.y)
        if row == self._hover_iid:
            return
        self._hover_temizle()
        if not row:
            return
        # Seçili satırda hover uygulama
        if row in self.tablo.selection():
            return
        try:
            tags = list(self.tablo.item(row, "tags") or ())
            if "hover" not in tags:
                self.tablo.item(row, tags=tuple(tags) + ("hover",))
            self._hover_iid = row
        except tk.TclError:
            pass

    def _hover_temizle(self, _event=None):
        if not self._hover_iid:
            return
        try:
            iid = self._hover_iid
            tags = [t for t in (self.tablo.item(iid, "tags") or ()) if t != "hover"]
            if not tags:
                try:
                    sira = int(iid)
                    tags = ["cift" if sira % 2 else "tek"]
                except ValueError:
                    tags = ["tek"]
            self.tablo.item(iid, tags=tuple(tags))
        except tk.TclError:
            pass
        self._hover_iid = None

    def _odak_tabloya(self, _event=None):
        if self.tablo.get_children():
            self.tablo.focus_set()
            secim = self.tablo.selection()
            if not secim:
                ilk = self.tablo.get_children()[0]
                self.tablo.selection_set(ilk)
                self.tablo.focus(ilk)
            return "break"
        return None

    def _entry_enter(self, _event=None):
        """Enter: sonuç varsa seç, yoksa yenile."""
        if self.tablo.selection() and self._urunler:
            self.sec()
            return "break"
        self.listeyi_yenile()
        if self.tablo.selection():
            self.sec()
        return "break"

    def _klavye_asagi(self, _event=None):
        children = self.tablo.get_children()
        if not children:
            return "break"
        secim = self.tablo.selection()
        if not secim:
            self.tablo.selection_set(children[0])
            self.tablo.focus(children[0])
            self.tablo.see(children[0])
            return "break"
        try:
            idx = children.index(secim[0])
        except ValueError:
            idx = 0
        if idx + 1 < len(children):
            nxt = children[idx + 1]
            self.tablo.selection_set(nxt)
            self.tablo.focus(nxt)
            self.tablo.see(nxt)
        return "break"

    def _klavye_yukari(self, _event=None):
        children = self.tablo.get_children()
        if not children:
            return "break"
        secim = self.tablo.selection()
        if not secim:
            self.tablo.selection_set(children[0])
            self.tablo.focus(children[0])
            return "break"
        try:
            idx = children.index(secim[0])
        except ValueError:
            idx = 0
        if idx > 0:
            prv = children[idx - 1]
            self.tablo.selection_set(prv)
            self.tablo.focus(prv)
            self.tablo.see(prv)
        return "break"

    def sec(self):
        secim = self.tablo.selection()
        if not secim or not self.on_select:
            return
        if self.coklu and len(secim) > 1:
            self._secim_sirasi_guncelle()
            sira = [i for i in self._secim_sirasi if i in secim] or list(secim)
            degerler_listesi = []
            for iid in sira:
                try:
                    i = int(iid)
                except (TypeError, ValueError):
                    continue
                if 0 <= i < len(self._urunler):
                    degerler_listesi.append(self._callback_degerleri(self._urunler[i]))
            callback = self.on_select
            self.on_select = None
            self.destroy()
            for degerler in degerler_listesi:
                callback(degerler)
            return
        try:
            idx = int(secim[0])
        except (TypeError, ValueError):
            return
        if not (0 <= idx < len(self._urunler)):
            return
        degerler = self._callback_degerleri(self._urunler[idx])
        callback = self.on_select
        self.on_select = None
        self.destroy()
        callback(degerler)

    def yeni_urun(self):
        from hizli_stok_karti_ui import HizliStokKartiDialog

        def _barkod_mu(metin: str) -> bool:
            s = (metin or "").strip()
            return s.isdigit() and len(s) >= 8

        if self.ayrintili:
            kelimeler = [k for k in self._ayrinti_kelimeler() if k]
            ham = " ".join(kelimeler).strip()
            baslangic_kod = self.kod_filtre.get().strip() if hasattr(self, "kod_filtre") else ""
            # Ayrıntılı tek kutuda barkod arandıysa ad alanına değil barkoda yaz
            if _barkod_mu(ham):
                baslangic_barkod, baslangic_ad = ham, ""
            else:
                baslangic_barkod, baslangic_ad = "", ham
            if _barkod_mu(baslangic_kod) and not baslangic_barkod:
                baslangic_barkod, baslangic_kod = baslangic_kod, ""
        else:
            baslangic_kod = self.kod_filtre.get().strip()
            baslangic_ad = self.ad_filtre.get().strip()
            baslangic_barkod = ""
            if _barkod_mu(baslangic_kod):
                baslangic_barkod, baslangic_kod = baslangic_kod, ""
            elif _barkod_mu(baslangic_ad):
                baslangic_barkod, baslangic_ad = baslangic_ad, ""
        fatura = self.master
        baslangic = {"stok_kodu": "", "stok_adi": baslangic_ad}
        if baslangic_barkod:
            baslangic["barkod"] = baslangic_barkod
        dialog = HizliStokKartiDialog(
            self,
            fatura_dialog=fatura,
            baslangic=baslangic,
            barkod_kod_kopyala=False,
        )
        if baslangic_kod and len(baslangic_kod) >= 3 and not _barkod_mu(baslangic_kod):
            try:
                dialog.kod.delete(0, "end")
                dialog.kod.insert(0, baslangic_kod[:50])
            except Exception:
                pass
        self.wait_window(dialog)
        if not dialog.result:
            return
        stok = dialog.result
        stok = StokService.stok_getir(stok.id) or stok
        degerler = self._callback_degerleri(stok)
        if degerler[4] in ("0", "0.0", ""):
            fiyat = StokService.satis_fiyati_1(stok.stok_kodu)
            degerler = (
                degerler[0],
                degerler[1],
                degerler[2],
                degerler[3],
                f"{fiyat:f}".rstrip("0").rstrip(".") or "0",
                degerler[5],
                degerler[6] if len(degerler) > 6 else "20",
                degerler[7] if len(degerler) > 7 else None,
            )
        callback = self.on_select
        self.on_select = None
        self.destroy()
        if callback:
            callback(degerler)
