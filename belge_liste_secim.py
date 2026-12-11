"""Belge listeleri — Seç kutusu, açık mavi aktif satır, ince hücre çizgileri.

Fatura / irsaliye / teklif / sipariş listelerinde ortak görünüm.
İşaretleme geçici UI durumudur; belge onay/ödeme/muhasebe kaydını değiştirmez.
Aktif satır (browse selection) ile kutucuk işaretleri ayrıdır.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Iterable, Sequence

from treeview_excel_cizgi import excel_cizgi_bagla

SEC_KOLON = "sec"
SEC_BASLIK = "Seç"
ISARET = "☑"
BOS = "☐"
AKTIF_MAVI = "#BBDEFB"
AKTIF_FG = "#0D2B52"
CIZGI_RENK = "#B0BCC8"
SEC_GENISLIK = 42

_STYLE = "BelgeListe.Treeview"
_STIL_HAZIR = False


def belge_liste_stil(tablo: ttk.Treeview, root: tk.Misc | None = None) -> None:
    """Açık mavi aktif satır + eşit satır yüksekliği (Satis.Treeview’dan ayrı stil)."""
    global _STIL_HAZIR
    from satis_tema import ACIK_BG, BEYAZ, CIZGI, LACIVERT, LACIVERT_HOVER, METIN, font, stil_uygula

    if root is None:
        try:
            root = tablo.winfo_toplevel()
        except tk.TclError:
            root = None
    stil_uygula(root=root)
    stil = ttk.Style(root)
    try:
        if stil.theme_use() == "vista" and "clam" in stil.theme_names():
            stil.theme_use("clam")
    except tk.TclError:
        pass
    f_govde = font(9, root=root)
    f_baslik = font(9, "bold", root=root)
    stil.configure(
        _STYLE,
        font=f_govde,
        rowheight=28,
        fieldbackground=BEYAZ,
        background=BEYAZ,
        foreground=METIN,
        borderwidth=0,
        relief="flat",
    )
    stil.configure(
        f"{_STYLE}.Heading",
        font=f_baslik,
        background=LACIVERT,
        foreground="#FFFFFF",
        relief="flat",
        borderwidth=0,
        padding=(4, 6),
    )
    stil.map(
        _STYLE,
        background=[("selected", AKTIF_MAVI)],
        foreground=[("selected", AKTIF_FG)],
    )
    stil.map(
        f"{_STYLE}.Heading",
        background=[("active", LACIVERT_HOVER), ("pressed", LACIVERT_HOVER)],
        foreground=[("active", "#FFFFFF"), ("pressed", "#FFFFFF")],
    )
    tablo.configure(style=_STYLE)
    tablo.tag_configure("tek", background=BEYAZ)
    tablo.tag_configure("cift", background=ACIK_BG)
    _STIL_HAZIR = True


def kolonlara_sec_ekle(
    kolonlar: Sequence[str],
    basliklar: Sequence[str] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...] | None]:
    k = list(kolonlar)
    if SEC_KOLON not in k:
        k = [SEC_KOLON, *k]
    b = None
    if basliklar is not None:
        b = list(basliklar)
        if len(b) == len(kolonlar):
            b = [SEC_BASLIK, *b]
        elif SEC_KOLON not in (basliklar or ()):
            pass
    return tuple(k), (tuple(b) if b is not None else None)


def sec_deger(isaretli: bool) -> str:
    return ISARET if isaretli else BOS


class BelgeListeSecim:
    """Bir Treeview’a Seç sütunu + işaret seti + çizgi bağlar."""

    def __init__(
        self,
        tree: ttk.Treeview,
        *,
        belge_turu: str,
        host: tk.Misc | None = None,
        grup_iid_prefix: tuple[str, ...] = ("grup:",),
        sayac_cb: Callable[[int], None] | None = None,
        acma_engelle: Callable[[], bool] | None = None,
    ):
        self.tree = tree
        self.belge_turu = (belge_turu or "belge").strip()
        self.host = host or tree.winfo_toplevel()
        self.grup_iid_prefix = grup_iid_prefix
        self.sayac_cb = sayac_cb
        self.acma_engelle = acma_engelle
        self.isaretli: set[str] = set()
        self._baslik_var = tk.BooleanVar(value=False)
        self._baslik_cb: ttk.Checkbutton | None = None
        self._cizgi = None
        self._tik_isaret = False  # kutucuk tıklaması belge açmayı engeller

    # --- kurulum ---
    def stil_ve_cizgi(self) -> None:
        belge_liste_stil(self.tree, root=self.host)
        try:
            self._cizgi = excel_cizgi_bagla(
                self.host,
                self.tree,
                style_name=_STYLE,
                bag_adi=f"belge_{self.belge_turu}",
            )
            if self._cizgi is not None:
                self._cizgi.renk = CIZGI_RENK
                # Başlıksız (show=()) listede sahte başlık çizgisi çizilmesin
                try:
                    if "headings" not in str(self.tree.cget("show")):
                        self._cizgi.baslik_var = False
                except tk.TclError:
                    pass
        except Exception:
            self._cizgi = None

    def sec_kolon_ayarla(self) -> None:
        try:
            self.tree.column(
                SEC_KOLON,
                width=SEC_GENISLIK,
                minwidth=SEC_GENISLIK,
                stretch=False,
                anchor="center",
            )
        except tk.TclError:
            pass
        try:
            self.tree.heading(SEC_KOLON, text=SEC_BASLIK, anchor="center")
        except tk.TclError:
            pass

    def bagla(self) -> None:
        self.stil_ve_cizgi()
        self.sec_kolon_ayarla()
        self.tree.bind("<Button-1>", self._sol_tik, add="+")
        self.tree.bind("<space>", self._bosluk, add="+")
        self.tree.bind("<KeyPress-space>", self._bosluk, add="+")

    def sutun_alti_sec_hucresi(self, sutun_filtre) -> None:
        """TreeviewSutunAltiFiltre’de Seç sütununu başlık seçim kutusuna çevir."""
        if sutun_filtre is None:
            return
        h = getattr(sutun_filtre, "_hucre", {}).get(SEC_KOLON)
        if not h:
            return
        for ad in ("giris", "hun"):
            w = h.get(ad)
            if w is not None:
                try:
                    w.destroy()
                except tk.TclError:
                    pass
        fr = h.get("frame")
        if fr is None:
            return
        self._baslik_cb = ttk.Checkbutton(
            fr,
            variable=self._baslik_var,
            command=self._baslik_secim_toggle,
            text="",
        )
        self._baslik_cb.pack(anchor="center", pady=2)
        bas = getattr(sutun_filtre, "_baslik_lbl", {}).get(SEC_KOLON)
        if bas is not None:
            try:
                bas.unbind("<Button-1>")
                bas.bind("<Button-1>", lambda _e: self._baslik_secim_toggle())
            except tk.TclError:
                pass

    # --- değer / satır ---
    def values_ile(self, iid: str, values: Sequence) -> tuple:
        isaret = iid in self.isaretli and not self._grup_mu(iid)
        return (sec_deger(isaret), *tuple(values))

    def _grup_mu(self, iid: str) -> bool:
        s = str(iid or "")
        return any(s.startswith(p) for p in self.grup_iid_prefix)

    def belge_iidleri(self) -> list[str]:
        out = []
        for iid in self.tree.get_children(""):
            if self._grup_mu(iid):
                continue
            out.append(str(iid))
        return out

    def sayac_guncelle(self) -> None:
        n = len(self.isaretli)
        if self.sayac_cb:
            try:
                self.sayac_cb(n)
            except Exception:
                pass
        self._baslik_kutu_durum()

    def _baslik_kutu_durum(self) -> None:
        gorunen = self.belge_iidleri()
        if not gorunen:
            self._baslik_var.set(False)
            return
        isaret = [i for i in gorunen if i in self.isaretli]
        if len(isaret) == len(gorunen):
            self._baslik_var.set(True)
        elif not isaret:
            self._baslik_var.set(False)
        else:
            # kısmi: False bırak; tri-state ttk’te yok
            self._baslik_var.set(False)

    def yenile_sonrasi_koru(self, onceki: Iterable[str] | None = None) -> None:
        """Yenile sonrası yalnız hâlâ listede olan işaretleri tut."""
        kaynak = set(onceki) if onceki is not None else set(self.isaretli)
        mevcut = set(self.belge_iidleri())
        self.isaretli = {i for i in kaynak if i in mevcut}
        for iid in self.belge_iidleri():
            self._satir_isaret_yaz(iid)
        self.sayac_guncelle()
        self._cizgi_yenile()

    def filtre_degisti_temizle(self) -> None:
        self.isaretli.clear()
        for iid in self.belge_iidleri():
            self._satir_isaret_yaz(iid)
        self.sayac_guncelle()
        self._cizgi_yenile()

    def _satir_isaret_yaz(self, iid: str) -> None:
        if self._grup_mu(iid):
            return
        try:
            vals = list(self.tree.item(iid, "values") or ())
        except tk.TclError:
            return
        if not vals:
            return
        # sec her zaman ilk sütun
        yeni = sec_deger(iid in self.isaretli)
        if vals[0] in (ISARET, BOS, ""):
            vals[0] = yeni
        else:
            vals = [yeni, *vals]
        try:
            self.tree.item(iid, values=tuple(vals))
        except tk.TclError:
            pass

    def _toggle(self, iid: str) -> None:
        if self._grup_mu(iid):
            return
        if iid in self.isaretli:
            self.isaretli.discard(iid)
        else:
            self.isaretli.add(iid)
        self._satir_isaret_yaz(iid)
        self.sayac_guncelle()
        self._cizgi_yenile()

    def _baslik_secim_toggle(self, _e=None) -> None:
        gorunen = self.belge_iidleri()
        if not gorunen:
            return
        hepsi = all(i in self.isaretli for i in gorunen)
        if hepsi:
            for i in gorunen:
                self.isaretli.discard(i)
            self._baslik_var.set(False)
        else:
            for i in gorunen:
                self.isaretli.add(i)
            self._baslik_var.set(True)
        for i in gorunen:
            self._satir_isaret_yaz(i)
        self.sayac_guncelle()
        self._cizgi_yenile()
        return "break"

    def _sol_tik(self, event) -> str | None:
        bolge = self.tree.identify_region(event.x, event.y)
        if bolge == "heading":
            kolon = self.tree.identify_column(event.x)
            if kolon == "#1" and self._sec_ilk_mi():
                self._baslik_secim_toggle()
                return "break"
            return None
        if bolge != "cell":
            return None
        kolon = self.tree.identify_column(event.x)
        satir = self.tree.identify_row(event.y)
        if not satir:
            return None
        if kolon == "#1" and self._sec_ilk_mi():
            self._tik_isaret = True
            try:
                self.tree.selection_set(satir)
                self.tree.focus(satir)
            except tk.TclError:
                pass
            self._toggle(str(satir))
            # belge açmayı engelle (çift tık / anlık açma)
            if self.acma_engelle:
                try:
                    self.acma_engelle()
                except Exception:
                    pass
            self.tree.after(80, self._tik_bayrak_sil)
            return "break"
        return None

    def _tik_bayrak_sil(self) -> None:
        self._tik_isaret = False

    def kutucuk_tiklandi_mi(self) -> bool:
        return bool(self._tik_isaret)

    def sec_sutunu_mu(self, event) -> bool:
        """Olay Seç sütununda (hücre/başlık) mı? Belge açma işleyicileri bunu kontrol eder."""
        try:
            if not self._sec_ilk_mi():
                return False
            bolge = self.tree.identify_region(event.x, event.y)
            if bolge not in ("cell", "heading", "tree"):
                return False
            return self.tree.identify_column(event.x) == "#1"
        except tk.TclError:
            return False

    def acma_yok_mu(self, event=None) -> bool:
        """Kutucuk tıklaması veya Seç sütunu olayı belge açmamalı."""
        if self._tik_isaret:
            return True
        return event is not None and self.sec_sutunu_mu(event)

    def _sec_ilk_mi(self) -> bool:
        try:
            cols = self.tree.cget("columns")
            if isinstance(cols, str):
                cols = self.tree["columns"]
            return bool(cols) and str(cols[0]) == SEC_KOLON
        except tk.TclError:
            return False

    def _bosluk(self, _e=None) -> str | None:
        # Filtre Entry odağındayken tetikleme
        try:
            w = self.tree.focus_get()
            if isinstance(w, (ttk.Entry, tk.Entry, ttk.Combobox, tk.Text)):
                return None
        except tk.TclError:
            pass
        sec = self.tree.selection()
        if not sec:
            return None
        self._toggle(str(sec[0]))
        return "break"

    def _cizgi_yenile(self) -> None:
        if self._cizgi is None:
            return
        try:
            self._cizgi.yenile()
        except Exception:
            pass

    def secilen_idler(self) -> list[int]:
        out = []
        for i in sorted(self.isaretli, key=lambda x: (len(x), x)):
            if self._grup_mu(i):
                continue
            try:
                out.append(int(i))
            except ValueError:
                continue
        return out


def sayac_etiket_yaz(label: tk.Misc | None, n: int) -> None:
    if label is None:
        return
    try:
        label.configure(text=f"Seçilen: {n}")
    except tk.TclError:
        pass
