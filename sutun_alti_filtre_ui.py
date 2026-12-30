"""Treeview sütun altı filtre — Evo düzeni: başlık → filtre kutusu+huni → veri.

Treeview ``show=()`` ile kendi başlıklarını gizlemeli; bu bileşen başlık+filtre
satırını sağlar. Filtre değeri ``liste_filtre_ui`` operatör sözlüğüdür.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable, Mapping, Sequence

from liste_filtre_ui import (
    OP_ARASINDA,
    OP_ESIT,
    OP_ICERIR,
    TIP_METIN,
    TIP_SAAT,
    TIP_SAYI,
    TIP_TARIH,
    _DEGERSIZ_OPLAR,
    filtre_ozet_aciklama,
    operator_etiketi,
    operator_filtre_gecerli_mu,
    operator_filtre_olustur,
    operator_listesi,
    saat_oku_tr,
    sayi_oku_tr,
    tarih_oku_tr,
)


def arasinda_etiketleri(tip: str, kolon: str = "") -> tuple[str, str, str]:
    """(alt_etiket, ust_etiket, ipucu) — alan adına göre tutar/miktar ayrımı."""
    k = (kolon or "").lower()
    if tip == TIP_TARIH:
        return (
            "Başlangıç tarihi:",
            "Bitiş tarihi:",
            "gg.aa.yyyy — sınır günleri dahil (bitiş günün tamamı)",
        )
    if tip == TIP_SAAT:
        return (
            "Başlangıç saati:",
            "Bitiş saati:",
            "SS:DD veya SS:DD:SS — sınırlar dahil",
        )
    if any(x in k for x in ("tutar", "toplam", "bakiye", "tahsilat", "kalan", "odeme", "borc", "alacak")):
        return (
            "En az tutar:",
            "En çok tutar:",
            "Örn: 1.000,00 — sınırlar dahil; 0 boş değildir",
        )
    if any(x in k for x in ("miktar", "adet", "gun", "gün", "valor", "valör", "yuzde", "yüzde", "%")):
        return (
            "En az miktar:" if "miktar" in k or "adet" in k else "Alt sınır:",
            "En çok miktar:" if "miktar" in k or "adet" in k else "Üst sınır:",
            "Sınırlar dahil; 0 boş değildir",
        )
    return ("Alt sınır:", "Üst sınır:", "Sınırlar dahil; 0 boş değildir")


def kolon_tipi_varsayilan(kolon: str) -> str:
    """Kolon adından tip tahmini (kimlik alanları metin)."""
    k = (kolon or "").lower()
    if any(
        x in k
        for x in (
            "kod",
            "no",
            "telefon",
            "gsm",
            "tel",
            "vergi",
            "vkn",
            "tckn",
            "mail",
            "eposta",
            "e_posta",
            "unvan",
            "ad",
            "musteri",
            "cari",
            "personel",
            "depo",
            "siparis",
            "irsaliye",
        )
    ):
        return TIP_METIN
    if k in ("saat",) or k.endswith("_saat") or k.startswith("saat"):
        return TIP_SAAT
    if any(x in k for x in ("tarih", "vade", "gun", "gün")) and "valor" not in k and "valör" not in k:
        if "gun" in k or "gün" in k:
            return TIP_SAYI
        return TIP_TARIH
    if any(
        x in k
        for x in (
            "tutar",
            "toplam",
            "bakiye",
            "miktar",
            "adet",
            "fiyat",
            "oran",
            "yuzde",
            "yüzde",
            "borc",
            "alacak",
            "tahsilat",
            "kalan",
            "valor",
            "valör",
            "agirlik",
            "ağırlık",
        )
    ):
        return TIP_SAYI
    if k in ("durum", "tur", "tür", "pb", "para", "odeme", "ödeme", "onay", "muhasebe", "kaynak"):
        return TIP_METIN  # kategorik combobox ile
    return TIP_METIN

# Evo'daki huni yerine Windows'ta güvenilir görünen işaret
_HUNI = "▼"
_HUNI_AKTIF = "▼"


class TreeviewSutunAltiFiltre:
    """Başlık + sütun hizalı filtre satırı (Evo: header → filter → rows).

    Her filtre hücresi: değer girişi + huni menüsü.
    ``Arasında`` → iki değerli açılır panel (Uygula / Temizle / Vazgeç).
    """

    def __init__(
        self,
        parent,
        tablo: ttk.Treeview,
        kolonlar: Sequence[str],
        *,
        kolon_tipleri: Mapping[str, str] | None = None,
        basliklar: Mapping[str, str] | None = None,
        get_filtre: Callable[[], dict] | None = None,
        set_filtre: Callable[[dict], None] | None = None,
        yenile_cb: Callable[[], None] | None = None,
        secenekler: Mapping[str, Sequence[str]] | None = None,
        siralama_cb: Callable[[str], None] | None = None,
        baslik_goster: bool = True,
        zaman_kolonlari: Sequence[str] = (),
    ):
        self.zaman_kolonlari = tuple(zaman_kolonlari)
        self.tablo = tablo
        self.kolonlar = list(kolonlar)
        self.kolon_tipleri = dict(kolon_tipleri or {})
        self.basliklar = dict(basliklar or {})
        self._get_filtre = get_filtre or (lambda: {})
        self._set_filtre = set_filtre
        self._yenile = yenile_cb or (lambda: None)
        self._siralama_cb = siralama_cb
        self._secenekler = {k: list(v) for k, v in (secenekler or {}).items()}
        self._hucre: dict[str, dict[str, Any]] = {}
        self._baslik_lbl: dict[str, ttk.Label] = {}
        self._ops: dict[str, str] = {}
        self._arasinda: dict[str, tuple[str, str]] = {}
        self._sync_after = None
        self._siralama: tuple[str, bool] | None = None
        self._xscroll_dis = None

        self.cerceve = ttk.Frame(parent)
        satir_h = 28 if baslik_goster else 0
        self._canvas = tk.Canvas(
            self.cerceve,
            height=satir_h + 30,
            highlightthickness=0,
            bd=0,
            background="#eef2f6",
        )
        self._ic = ttk.Frame(self._canvas)
        self._win = self._canvas.create_window((0, 0), window=self._ic, anchor="nw")
        self._canvas.pack(fill="x", expand=True)
        self._ic.bind(
            "<Configure>",
            lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox("all")),
        )

        for i, kolon in enumerate(self.kolonlar):
            tip = self.kolon_tipleri.get(kolon, TIP_METIN)
            self._ops[kolon] = OP_ICERIR if tip == TIP_METIN else OP_ESIT
            self._ic.columnconfigure(i, weight=0, minsize=52)

            if baslik_goster:
                bas = ttk.Label(
                    self._ic,
                    text=self.basliklar.get(kolon, kolon),
                    anchor="w",
                    background="#d0d5dd",
                    foreground="#101828",
                    padding=(4, 4),
                    font=("Segoe UI", 9, "bold"),
                )
                bas.grid(row=0, column=i, sticky="nsew", padx=1, pady=(0, 1))
                bas.bind("<Button-1>", lambda _e, c=kolon: self._baslik_tik(c))
                self._baslik_lbl[kolon] = bas

            hucre = ttk.Frame(self._ic, width=80, style="TFrame")
            hucre.grid(row=1 if baslik_goster else 0, column=i, sticky="nsew", padx=1)
            hucre.grid_propagate(False)
            if kolon in self._secenekler:
                giris = ttk.Combobox(
                    hucre, values=list(self._secenekler[kolon]), width=8
                )
            else:
                giris = ttk.Entry(hucre, width=8)
            giris.pack(side="left", fill="x", expand=True, padx=(1, 0), pady=1)
            hun = tk.Button(
                hucre,
                text=_HUNI,
                width=2,
                relief="flat",
                bd=0,
                padx=2,
                pady=0,
                bg="#e4e7ec",
                activebackground="#c7d2fe",
                fg="#344054",
                font=("Segoe UI", 8),
                cursor="hand2",
                command=lambda c=kolon: self._menu_ac(c),
            )
            hun.pack(side="left", padx=(0, 1), pady=1)
            giris.bind("<Return>", lambda _e, c=kolon: self._giristen_uygula(c))
            giris.bind("<FocusOut>", lambda _e, c=kolon: self._focus_uygula(c))
            self._hucre[kolon] = {
                "frame": hucre,
                "giris": giris,
                "hun": hun,
                "tip": tip,
            }

        try:
            tablo.bind("<ButtonRelease-1>", lambda _e: self._gecikmeli_senkron(), add="+")
            tablo.bind("<Configure>", lambda _e: self._gecikmeli_senkron(), add="+")
        except tk.TclError:
            pass
        self._canvas.bind("<Shift-MouseWheel>", self._yatay_teker)
        self.cerceve.after(120, self.genislikleri_senkronla)

    def _baslik_tik(self, kolon: str):
        if self.zaman_kolonlari:
            from database.islem_siralama import sonraki_siralama

            if kolon == "sec":
                if self._siralama_cb:
                    self._siralama_cb(kolon)
                return
            self._siralama = sonraki_siralama(self._siralama, kolon, self.zaman_kolonlari)
        elif self._siralama and self._siralama[0] == kolon:
            self._siralama = (kolon, not self._siralama[1])
        else:
            self._siralama = (kolon, False)
        self.basliklari_guncelle(self._siralama)
        if self._siralama_cb:
            self._siralama_cb(kolon)

    def basliklari_guncelle(self, siralama: tuple[str, bool] | None = None):
        if siralama is not None:
            self._siralama = siralama
        filtre = self.filtre_dict()
        for kolon, lbl in self._baslik_lbl.items():
            ad = self.basliklar.get(kolon, kolon)
            aktif = kolon in filtre
            ok = ""
            if self.zaman_kolonlari and (not self._siralama or self._siralama[0] in self.zaman_kolonlari):
                if kolon in self.zaman_kolonlari:
                    ok = " ↓" if not self._siralama or self._siralama[1] else " ↑"
            elif self._siralama and self._siralama[0] == kolon:
                ok = " ↑" if not self._siralama[1] else " ↓"
            metin = f"{ad}{ok}"
            if aktif:
                metin = f"▼ {metin}"
            try:
                lbl.configure(
                    text=metin,
                    background="#c7d2fe" if aktif else "#d0d5dd",
                    foreground="#1e3a8a" if aktif else "#101828",
                )
            except tk.TclError:
                pass
            hun = self._hucre[kolon]["hun"]
            try:
                hun.configure(
                    bg="#a5b4fc" if aktif else "#e4e7ec",
                    fg="#1e3a8a" if aktif else "#344054",
                    text=_HUNI_AKTIF if aktif else _HUNI,
                )
            except tk.TclError:
                pass

    def bagla_xscroll(self, scrollbar: ttk.Scrollbar):
        """Yatay scrollbar'ı tablo + başlık/filtre ile paylaş."""
        self._xscroll_dis = scrollbar

        def _set(*args):
            try:
                scrollbar.set(*args)
            except tk.TclError:
                pass
            try:
                self._canvas.xview_moveto(float(args[0]))
            except Exception:
                pass

        try:
            self.tablo.configure(xscrollcommand=_set)
            scrollbar.configure(command=self._ortak_xview)
        except tk.TclError:
            pass

    def _ortak_xview(self, *args):
        try:
            self.tablo.xview(*args)
            self._canvas.xview(*args)
        except tk.TclError:
            pass

    def _yatay_teker(self, event):
        delta = -1 if getattr(event, "delta", 0) > 0 else 1
        try:
            self.tablo.xview_scroll(delta, "units")
            self._canvas.xview_moveto(self.tablo.xview()[0])
        except tk.TclError:
            pass
        return "break"

    def _gecikmeli_senkron(self):
        if self._sync_after:
            try:
                self.cerceve.after_cancel(self._sync_after)
            except Exception:
                pass
        self._sync_after = self.cerceve.after(60, self.genislikleri_senkronla)

    def gorunurluk_ayarla(self, gorunen: Sequence[str]):
        """Gizlenen sütunların başlık ve filtre hücrelerini kaldırır."""
        self._gizli = {k for k in self.kolonlar if k not in set(gorunen)}
        for i, kolon in enumerate(self.kolonlar):
            parcalar = [self._hucre[kolon]["frame"]]
            if kolon in self._baslik_lbl:
                parcalar.append(self._baslik_lbl[kolon])
            for p in parcalar:
                if kolon in self._gizli:
                    p.grid_remove()
                else:
                    p.grid()
            if kolon in self._gizli:
                self._ic.columnconfigure(i, minsize=0)
                self.temizle_kolon(kolon, yenile=False)
        self.genislikleri_senkronla()

    def genislikleri_senkronla(self):
        self._sync_after = None
        toplam = 0
        gizli = getattr(self, "_gizli", ())
        for i, kolon in enumerate(self.kolonlar):
            if kolon in gizli:
                continue
            try:
                w = int(self.tablo.column(kolon, "width") or 80)
            except tk.TclError:
                w = 80
            w = max(52, w)
            toplam += w
            try:
                self._ic.columnconfigure(i, minsize=w, weight=0)
                self._hucre[kolon]["frame"].configure(width=w)
            except tk.TclError:
                pass
        try:
            h = 58 if self._baslik_lbl else 30
            self._ic.configure(width=max(toplam, 100))
            self._canvas.itemconfigure(self._win, width=max(toplam, 100), height=h)
            self._canvas.configure(height=h)
            self._canvas.xview_moveto(self.tablo.xview()[0])
        except tk.TclError:
            pass

    def pack(self, **kw):
        self.cerceve.pack(**kw)
        self.genislikleri_senkronla()

    def grid(self, **kw):
        self.cerceve.grid(**kw)
        self.genislikleri_senkronla()

    def filtre_dict(self) -> dict:
        return dict(self._get_filtre() or {})

    def _yaz_filtre(self, f: dict):
        if self._set_filtre is not None:
            self._set_filtre(f)
        else:
            mevcut = self._get_filtre()
            if isinstance(mevcut, dict):
                mevcut.clear()
                mevcut.update(f)

    def _varsayilan_op(self, kolon: str) -> str:
        tip = self.kolon_tipleri.get(kolon, TIP_METIN)
        return OP_ICERIR if tip == TIP_METIN else OP_ESIT

    def _focus_uygula(self, kolon: str):
        # Yarım yazıda sessizce uygulama; Enter ile uygula
        return

    def _giristen_uygula(self, kolon: str):
        tip = self.kolon_tipleri.get(kolon, TIP_METIN)
        op = self._ops.get(kolon) or self._varsayilan_op(kolon)
        giris = self._hucre[kolon]["giris"]
        deger = (giris.get() or "").strip()
        if op in _DEGERSIZ_OPLAR:
            self._uygula_kosul(kolon, operator_filtre_olustur(op, tip=tip))
            return
        if op == OP_ARASINDA:
            d1, d2 = self._arasinda.get(kolon, ("", ""))
            if not (d1 and d2):
                self._arasinda_dialog(kolon, tip)
                return
            filtre = operator_filtre_olustur(op, d1, d2, tip)
        else:
            if not deger:
                self.temizle_kolon(kolon, yenile=True)
                return
            if "–" in deger or " - " in deger:
                self._arasinda_dialog(kolon, tip)
                return
            filtre = operator_filtre_olustur(op, deger, tip=tip)
        tamam, hata = operator_filtre_gecerli_mu(filtre)
        if not tamam:
            messagebox.showerror("Filtre", hata, parent=self.cerceve.winfo_toplevel())
            return
        self._uygula_kosul(kolon, filtre)

    def _uygula_kosul(self, kolon: str, filtre: dict):
        f = self.filtre_dict()
        f[kolon] = dict(filtre)
        self._yaz_filtre(f)
        self._ops[kolon] = str(filtre.get("op") or self._varsayilan_op(kolon))
        g = self._hucre[kolon]["giris"]
        if filtre.get("op") == OP_ARASINDA:
            self._arasinda[kolon] = (
                str(filtre.get("deger") or ""),
                str(filtre.get("deger2") or ""),
            )
            g.delete(0, "end")
            g.insert(0, f"{filtre.get('deger')} – {filtre.get('deger2')}")
        elif filtre.get("op") in _DEGERSIZ_OPLAR:
            g.delete(0, "end")
            g.insert(0, operator_etiketi(str(filtre.get("op")), filtre.get("tip") or TIP_METIN))
        else:
            cur = (g.get() or "").strip()
            if not cur or cur in _DEGERSIZ_OPLAR or "–" in cur:
                g.delete(0, "end")
                g.insert(0, str(filtre.get("deger") or ""))
        self.basliklari_guncelle()
        self._yenile()

    def temizle_kolon(self, kolon: str, *, yenile: bool = True):
        f = self.filtre_dict()
        f.pop(kolon, None)
        self._yaz_filtre(f)
        self._ops[kolon] = self._varsayilan_op(kolon)
        self._arasinda.pop(kolon, None)
        try:
            self._hucre[kolon]["giris"].delete(0, "end")
        except tk.TclError:  # Seç sütunu: giriş kutusu başlık onay kutusuna çevrilmiş olabilir
            pass
        self.basliklari_guncelle()
        if yenile:
            self._yenile()

    def temizle_hepsi(self):
        self._yaz_filtre({})
        self._arasinda.clear()
        for kolon in self.kolonlar:
            self._ops[kolon] = self._varsayilan_op(kolon)
            try:
                self._hucre[kolon]["giris"].delete(0, "end")
            except tk.TclError:  # Seç sütunu
                pass
        self.basliklari_guncelle()
        self._yenile()

    def _menu_ac(self, kolon: str):
        tip = self.kolon_tipleri.get(kolon, TIP_METIN)
        mevcut = self.filtre_dict().get(kolon) or {}
        secili_op = (
            mevcut.get("op") if isinstance(mevcut, dict) else None
        ) or self._ops.get(kolon)
        menu = tk.Menu(self.cerceve, tearoff=0)
        for kod, etiket in operator_listesi(tip):
            on = "✓ " if kod == secili_op else "   "
            menu.add_command(
                label=f"{on}{etiket}",
                command=lambda c=kolon, o=kod, t=tip: self._op_secildi(c, o, t),
            )
        menu.add_separator()
        menu.add_command(
            label="Bu Filtreyi Temizle",
            command=lambda c=kolon: self.temizle_kolon(c),
        )
        try:
            hun = self._hucre[kolon]["hun"]
            menu.tk_popup(hun.winfo_rootx(), hun.winfo_rooty() + hun.winfo_height())
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def _op_secildi(self, kolon: str, op: str, tip: str):
        # Önceki arasinda kalıntısını temizle (op değişince)
        if op != OP_ARASINDA:
            self._arasinda.pop(kolon, None)
        self._ops[kolon] = op
        if op in _DEGERSIZ_OPLAR:
            self._uygula_kosul(kolon, operator_filtre_olustur(op, tip=tip))
            return
        if op == OP_ARASINDA:
            self._arasinda_dialog(kolon, tip)
            return
        deger = (self._hucre[kolon]["giris"].get() or "").strip()
        if deger and "–" not in deger and deger not in _DEGERSIZ_OPLAR:
            # Boş/Boş Değil etiketleri vs.
            if deger in ("Boş", "Boş Değil"):
                self._hucre[kolon]["giris"].delete(0, "end")
                return
            filtre = operator_filtre_olustur(op, deger, tip=tip)
            tamam, hata = operator_filtre_gecerli_mu(filtre)
            if tamam:
                self._uygula_kosul(kolon, filtre)
            else:
                messagebox.showerror(
                    "Filtre", hata, parent=self.cerceve.winfo_toplevel()
                )

    def _arasinda_dialog(self, kolon: str, tip: str):
        ust = self.cerceve.winfo_toplevel()
        dlg = tk.Toplevel(ust)
        dlg.title(f"Arasında — {self.basliklar.get(kolon, kolon)}")
        dlg.transient(ust)
        dlg.resizable(False, False)
        dlg.attributes("-topmost", True)
        # Huni altına yasla
        try:
            hun = self._hucre[kolon]["hun"]
            dlg.geometry(f"+{hun.winfo_rootx()}+{hun.winfo_rooty() + hun.winfo_height() + 2}")
        except tk.TclError:
            pass

        alt_e, ust_e, ipucu = arasinda_etiketleri(tip, kolon)
        ttk.Label(dlg, text=alt_e).grid(row=0, column=0, sticky="w", padx=8, pady=6)
        e1 = ttk.Entry(dlg, width=14)
        e1.grid(row=0, column=1, padx=8, pady=6)
        ttk.Label(dlg, text=ust_e).grid(row=1, column=0, sticky="w", padx=8, pady=6)
        e2 = ttk.Entry(dlg, width=14)
        e2.grid(row=1, column=1, padx=8, pady=6)
        once = self._arasinda.get(kolon)
        if once:
            e1.insert(0, once[0])
            e2.insert(0, once[1])
        if tip == TIP_TARIH:
            try:
                from ui_takvim import takvim_butonu

                takvim_butonu(dlg, e1)
                takvim_butonu(dlg, e2)
            except Exception:
                pass
        ttk.Label(dlg, text=ipucu, foreground="#667085").grid(
            row=2, column=0, columnspan=2, sticky="w", padx=8
        )

        hata_lbl = ttk.Label(dlg, text="", foreground="#b03a2e")
        hata_lbl.grid(row=3, column=0, columnspan=2, sticky="w", padx=8)

        def _oku(metin: str):
            if tip == TIP_SAYI:
                return sayi_oku_tr(metin)
            if tip == TIP_SAAT:
                return saat_oku_tr(metin)
            return tarih_oku_tr(metin)

        def uygula():
            d1, d2 = e1.get().strip(), e2.get().strip()
            if not d1 or not d2:
                hata_lbl.configure(text="İki değer de zorunludur.")
                return
            v1, v2 = _oku(d1), _oku(d2)
            if v1 is None or v2 is None:
                hata_lbl.configure(text="Geçersiz giriş — biçimi kontrol edin.")
                return
            if v1 > v2:
                hata_lbl.configure(text="Alt sınır üst sınırdan büyük olamaz.")
                return
            filtre = operator_filtre_olustur(OP_ARASINDA, d1, d2, tip)
            tamam, hata = operator_filtre_gecerli_mu(filtre)
            if not tamam:
                hata_lbl.configure(text=hata)
                return
            self._uygula_kosul(kolon, filtre)
            dlg.destroy()

        def temizle():
            self.temizle_kolon(kolon)
            dlg.destroy()

        bt = ttk.Frame(dlg)
        bt.grid(row=4, column=0, columnspan=2, pady=8)
        ttk.Button(bt, text="Uygula", command=uygula).pack(side="left", padx=4)
        ttk.Button(bt, text="Bu Filtreyi Temizle", command=temizle).pack(side="left", padx=4)
        ttk.Button(bt, text="Vazgeç", command=dlg.destroy).pack(side="left", padx=4)
        e1.focus_set()
        dlg.bind("<Return>", lambda _e: uygula())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())

    def ozet_metni(self) -> str:
        return filtre_ozet_aciklama(self.filtre_dict(), self.basliklar)

    def secenekleri_guncelle(self, kolon: str, degerler: Sequence[str]):
        """Combobox seçeneklerini canlı güncelle (PB/Durum/Muhasebe)."""
        self._secenekler[kolon] = list(degerler)
        h = self._hucre.get(kolon)
        if not h:
            return
        giris = h["giris"]
        if isinstance(giris, ttk.Combobox):
            giris.configure(values=list(degerler))
