"""Cari adı kutusunda yazarken otomatik arama ve açılır sonuç listesi.

Arama ``SearchService.search_customers`` (çoklu blok, Türkçe harf / büyük-küçük duyarsız)
ile yapılır; seçim görünen metne değil cari kartının kendisine bağlanır.
"""

from __future__ import annotations

import logging
import tkinter as tk
from decimal import Decimal
from tkinter import ttk
from typing import Any, Callable

_LOG = logging.getLogger("cari_arama_alani")

MIN_HARF = 2
GECIKME_MS = 220
AZAMI_SONUC = 50
YOKSAYILAN_TUSLAR = frozenset({
    "Up", "Down", "Return", "KP_Enter", "Escape", "Tab", "ISO_Left_Tab", "Left", "Right",
    "Prior", "Next", "Home", "End", "Shift_L", "Shift_R", "Control_L", "Control_R",
    "Alt_L", "Alt_R", "Caps_Lock", "F10",
})


def cari_ara(
    metin: str,
    cari_turu: str | None = "EVRAK",
    limit: int = AZAMI_SONUC,
    *,
    min_harf: int = MIN_HARF,
    sadece_aktif: bool = True,
    aktif_durum: str | None = None,
) -> list[Any]:
    from database.search_service import SearchService, tokenize_query

    min_harf = max(1, int(min_harf or MIN_HARF))
    ham = (metin or "").strip()
    if len(ham) < min_harf or not tokenize_query(ham, min_len=min_harf):
        return []
    # Belge seçici: boş/None → EVRAK (tüm gerçek cari türleri)
    tur = (cari_turu or "EVRAK").strip() or "EVRAK"
    sonuc = SearchService.search_customers(
        ham,
        limit=limit,
        cari_turu=tur,
        sadece_aktif=bool(sadece_aktif),
        min_blok_len=min_harf,
        aktif_durum=aktif_durum,
    )
    return [x["cari"] for x in sonuc if x.get("cari") is not None]


def _ek_bilgi(cari, *, durum_yaz: bool = False) -> str:
    parcalar = []
    tur = (getattr(cari, "cari_turu", None) or "").strip()
    if tur:
        parcalar.append(tur)
    elif durum_yaz:
        parcalar.append("Tür boş")
    if durum_yaz or not getattr(cari, "aktif", True):
        parcalar.append("Aktif" if getattr(cari, "aktif", True) else "Pasif")
    yer = " / ".join(p for p in ((getattr(cari, "il", None) or "").strip(), (getattr(cari, "ilce", None) or "").strip()) if p)
    if yer:
        parcalar.append(yer)
    vergi = (getattr(cari, "vergi_numarasi", None) or "").strip()
    if vergi:
        parcalar.append(f"VN {vergi}")
    tel = (getattr(cari, "telefon", None) or "").strip()
    if tel:
        parcalar.append(tel)
    return " · ".join(parcalar)


def _kolonlar(*, kod_goster: bool, bakiye_goster: bool) -> tuple[tuple[str, str, int, bool], ...]:
    """Sıra: Cari kodu | Cari hesap adı + bakiye (yön) | Ek bilgi."""
    kolonlar: list[tuple[str, str, int, bool]] = []
    if kod_goster:
        kolonlar.append(("kod", "Cari kodu", 90, False))
    if bakiye_goster:
        kolonlar.append(("unvan", "Cari hesap adı / Bakiye", 360, True))
    else:
        kolonlar.append(("unvan", "Cari hesap adı", 320, True))
    kolonlar.append(("ek", "Ek bilgi", 200 if bakiye_goster else 240, True))
    return tuple(kolonlar)


def cari_bakiye_label_yaz(lbl, cari, bakiyeler: dict | None = None) -> None:
    """Evrak üzerindeki salt okunur bakiye satırını günceller (unvan kayda yazılmaz)."""
    if lbl is None:
        return
    try:
        if cari is None or getattr(cari, "id", None) is None:
            lbl.configure(text="")
            return
    except tk.TclError:
        return
    from database.cari_bakiye_service import cari_ad_bakiye_gosterimi

    cid = int(cari.id)
    unvan = (getattr(cari, "unvan", None) or "").strip()
    alinamadi = False
    net = None
    try:
        if bakiyeler is None:
            from database.cari_bakiye_service import liste_bakiyeleri

            bakiyeler = liste_bakiyeleri([cid])
        if cid not in bakiyeler:
            alinamadi = True
        else:
            net = bakiyeler[cid]
        metin = cari_ad_bakiye_gosterimi(
            unvan,
            net,
            alinamadi=alinamadi,
            tedarikci_modu=(getattr(cari, "cari_turu", "") or "").strip() == "Tedarikçi",
        )
        lbl.configure(text=metin)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("cari bakiye etiketi: %s", exc)
        try:
            lbl.configure(text=cari_ad_bakiye_gosterimi(unvan, alinamadi=True))
        except tk.TclError:
            pass


class CariAramaAlani:
    """Entry'ye bağlanan otomatik cari arama listesi.

    ``on_secim(cari)`` kart seçildiğinde, ``on_temizle()`` seçili kartın adı elle
    değiştirildiğinde (eski kimlik bağlı kalmasın diye) çağrılır.
    Bakiye sütunları ``liste_bakiyeleri`` ile toplu yüklenir; seçim kaydı bozulmaz.
    """

    KOLONLAR = _kolonlar(kod_goster=True, bakiye_goster=True)
    ILK_SONUC_SECILI = True

    def _sorgu(self, metin: str) -> list[Any]:
        kayitlar = cari_ara(
            metin,
            self.cari_turu,
            min_harf=self.min_harf,
            sadece_aktif=self.sadece_aktif,
            aktif_durum=self.aktif_durum,
        )
        if self.yalniz_unvan:
            from database.search_service import normalize_text

            hedef = normalize_text(metin)
            if hedef:
                kayitlar = [
                    c for c in kayitlar
                    if hedef in normalize_text(getattr(c, "unvan", None) or "")
                ]
        self._bakiyeler = {}
        self._bakiye_alinamadi = False
        if self.bakiye_goster and kayitlar:
            try:
                from database.cari_bakiye_service import liste_bakiyeleri

                ids = [int(c.id) for c in kayitlar if getattr(c, "id", None) is not None]
                self._bakiyeler = liste_bakiyeleri(ids) if ids else {}
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("cari bakiye yüklenemedi: %s", exc)
                self._bakiyeler = {}
                self._bakiye_alinamadi = True
        return kayitlar

    def _satir(self, kayit) -> tuple:
        from database.cari_bakiye_service import cari_ad_bakiye_gosterimi

        unvan = kayit.unvan or ""
        ek = _ek_bilgi(kayit, durum_yaz=self.durum_yaz)
        degerler: list[str] = []
        if self.kod_goster:
            degerler.append(kayit.cari_kodu or "")
        if self.bakiye_goster:
            cid = getattr(kayit, "id", None)
            alinamadi = bool(self._bakiye_alinamadi) or (
                cid is not None and int(cid) not in self._bakiyeler
            )
            net = None if alinamadi else self._bakiyeler.get(int(cid)) if cid is not None else None
            if cid is not None and not alinamadi and int(cid) in self._bakiyeler:
                net = self._bakiyeler[int(cid)]
            degerler.append(
                cari_ad_bakiye_gosterimi(
                    unvan,
                    net,
                    alinamadi=alinamadi,
                    tedarikci_modu=(getattr(kayit, "cari_turu", "") or "").strip() == "Tedarikçi",
                )
            )
        else:
            degerler.append(unvan)
        degerler.append(ek)
        return tuple(degerler)

    def __init__(
        self,
        dialog: tk.Misc,
        entry: ttk.Entry,
        *,
        cari_turu: str | None = "EVRAK",
        on_secim: Callable[[Any], None],
        on_temizle: Callable[[], None],
        secili_ad: Callable[[], str],
        on_yeni: Callable[[], None] | None = None,
        kayit_adi: str = "Cari",
        arka_plan: bool = True,
        min_harf: int = MIN_HARF,
        yalniz_unvan: bool = False,
        sadece_aktif: bool = True,
        kod_goster: bool = True,
        bakiye_goster: bool = True,
        bakiye_label: tk.Misc | None = None,
        aktif_durum: str | None = None,
        yok_mesaji: str | None = None,
        ilk_sonuc_secili: bool | None = None,
        durum_yaz: bool = False,
    ):
        self.dialog = dialog
        self.entry = entry
        self.cari_turu = (cari_turu or "EVRAK").strip() or "EVRAK"
        self.on_secim = on_secim
        self.on_temizle = on_temizle
        self.secili_ad = secili_ad
        self.on_yeni = on_yeni
        self.kayit_adi = kayit_adi
        self.arka_plan = arka_plan
        self.min_harf = max(1, int(min_harf or MIN_HARF))
        self.yalniz_unvan = bool(yalniz_unvan)
        self.sadece_aktif = bool(sadece_aktif)
        self.kod_goster = bool(kod_goster)
        self.bakiye_goster = bool(bakiye_goster)
        self.aktif_durum = (aktif_durum or "").strip() or None
        self.yok_mesaji = (yok_mesaji or "").strip() or None
        self.ilk_sonuc_secili = (
            self.ILK_SONUC_SECILI if ilk_sonuc_secili is None else bool(ilk_sonuc_secili)
        )
        self.durum_yaz = bool(durum_yaz)
        self.bakiye_label = bakiye_label
        self.KOLONLAR = _kolonlar(kod_goster=self.kod_goster, bakiye_goster=self.bakiye_goster)
        self.sonuclar: list[Any] = []
        self.secili = -1
        self.popup: tk.Toplevel | None = None
        self.tree: ttk.Treeview | None = None
        self.durum: tk.Label | None = None
        self.yeni_btn: tk.Button | None = None
        self._after = None
        self._seq = 0
        self._sonuc_metin = ""
        self._yedek_kayit: Any | None = None
        self._yedek_metin = ""
        self._bakiyeler: dict[int, Decimal] = {}
        self._bakiye_alinamadi = False
        entry.bind("<KeyRelease>", self._tus, add="+")
        entry.bind("<Down>", self._asagi)
        entry.bind("<Up>", self._yukari)
        entry.bind("<Return>", self._enter)
        entry.bind("<KP_Enter>", self._enter)
        entry.bind("<Escape>", self._esc)
        entry.bind("<FocusOut>", lambda _e: self.dialog.after(200, self._odak_kontrol), add="+")
        entry.bind("<<Paste>>", self._yapistir, add="+")
        entry.bind("<Control-v>", self._yapistir_ctrl, add="+")
        entry.bind("<Control-V>", self._yapistir_ctrl, add="+")
        try:
            dialog.bind("<Configure>", lambda e: self._konumla() if e.widget is dialog else None, add="+")
            dialog.bind("<Unmap>", lambda e: self.kapat() if e.widget is dialog else None, add="+")
        except tk.TclError:
            pass

    # ─── yazma / arama
    def metin(self) -> str:
        try:
            return (self.entry.get() or "").strip()
        except tk.TclError:
            return ""

    def _tus(self, event=None):
        if event is not None and getattr(event, "keysym", "") in YOKSAYILAN_TUSLAR:
            return None
        if str(self.entry.cget("state")) in ("disabled", "readonly"):
            return None
        metin = self.metin()
        secili = (self.secili_ad() or "").strip()
        if secili and metin != secili:
            self.on_temizle()
            self._bakiye_label_temizle()
        self._iptal()
        if len(metin) < self.min_harf:
            self._seq += 1
            self.kapat()
            return None
        if secili and metin == secili:
            return None
        self._after = self.dialog.after(GECIKME_MS, lambda m=metin: self.ara(m))
        return None

    def _yapistir(self, _event=None):
        """Yapıştırma sonrası panoyu tek satır arama metnine indirger ve arar."""
        self.dialog.after_idle(self._yapistir_sonrasi)
        return None

    def _yapistir_ctrl(self, event=None):
        from evrak_pano import arama_metni_yapistir, coklu_yapistirma_mi, pano_metin_al

        if str(self.entry.cget("state")) in ("disabled", "readonly"):
            return None
        ham = pano_metin_al(self.entry)
        if not ham:
            return None
        if coklu_yapistirma_mi(ham):
            metin = arama_metni_yapistir(ham)
            try:
                self.entry.delete(0, "end")
                self.entry.insert(0, metin)
                self.entry.icursor("end")
            except tk.TclError:
                return "break"
            self.dialog.after_idle(self._yapistir_sonrasi)
            return "break"
        # Tek satır: varsayılan yapıştırmaya izin ver, sonra ara
        self.dialog.after_idle(self._yapistir_sonrasi)
        return None

    def _yapistir_sonrasi(self) -> None:
        from evrak_pano import arama_metni_yapistir

        try:
            if not self.entry.winfo_exists():
                return
            if str(self.entry.cget("state")) in ("disabled", "readonly"):
                return
        except tk.TclError:
            return
        ham = self.entry.get() or ""
        temiz = arama_metni_yapistir(ham) if ("\t" in ham or "\n" in ham or "\r" in ham) else ham.strip()
        if temiz != ham:
            try:
                self.entry.delete(0, "end")
                self.entry.insert(0, temiz)
                self.entry.icursor("end")
            except tk.TclError:
                return
        secili = (self.secili_ad() or "").strip()
        if secili and temiz != secili:
            self.on_temizle()
        self._iptal()
        if len(temiz) < self.min_harf:
            self._seq += 1
            self.kapat()
            return
        self.ara(temiz)

    def _iptal(self):
        if self._after is not None:
            try:
                self.dialog.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None

    def ara(self, metin: str | None = None, *, senkron: bool | None = None) -> None:
        """Sorguyu başlatır; geç gelen eski sonuç yeni sorgunun listesini değiştirmez."""
        self._after = None
        metin = self.metin() if metin is None else metin
        if metin != self.metin():
            return
        self._seq += 1
        seq = self._seq

        def _is():
            return self._sorgu(metin)

        def _tamam(sonuc):
            self.sonuc_uygula(seq, metin, sonuc)

        def _hata(exc):
            _LOG.warning("cari arama hatası: %s", exc)
            if seq == self._seq:
                self._goster([], mesaj=f"Arama yapılamadı: {exc}")

        if senkron is None:
            senkron = not self.arka_plan
        if not senkron:
            from ui_bg import arka_planda

            try:
                arka_planda(self.dialog, _is, on_ok=_tamam, on_err=_hata)
                return
            except RuntimeError:
                pass
        try:
            _tamam(_is())
        except Exception as exc:  # noqa: BLE001
            _hata(exc)

    def sonuc_uygula(self, seq: int, metin: str, sonuc: list[Any]) -> None:
        if seq != self._seq or metin != self.metin():
            return
        try:
            if not self.entry.winfo_exists():
                return
        except tk.TclError:
            return
        self._sonuc_metin = metin
        self.sonuclar = list(sonuc or [])
        self.secili = 0 if self.sonuclar and self.ilk_sonuc_secili else -1
        bos = self.yok_mesaji or f"{self.kayit_adi} bulunamadı."
        self._goster(self.sonuclar, mesaj=None if self.sonuclar else bos)

    # ─── liste
    def acik_mi(self) -> bool:
        try:
            return self.popup is not None and bool(self.popup.winfo_exists())
        except tk.TclError:
            return False

    def _olustur(self) -> None:
        pop = tk.Toplevel(self.dialog)
        pop.withdraw()
        pop.overrideredirect(True)
        try:
            pop.attributes("-topmost", True)
        except tk.TclError:
            pass
        frm = tk.Frame(pop, bg="#0B2A4A", bd=1)
        frm.pack(fill="both", expand=True)
        tree = ttk.Treeview(
            frm, columns=tuple(k[0] for k in self.KOLONLAR), show="headings", height=8, selectmode="browse"
        )
        for cid, baslik, gen, uzat in self.KOLONLAR:
            tree.heading(cid, text=baslik)
            tree.column(cid, width=gen, stretch=uzat, anchor="w")
        sy = ttk.Scrollbar(frm, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sy.set)
        tree.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        frm.rowconfigure(0, weight=1)
        frm.columnconfigure(0, weight=1)
        alt = tk.Frame(frm, bg="#F1F5F9")
        alt.grid(row=1, column=0, columnspan=2, sticky="ew")
        durum = tk.Label(alt, text="", bg="#F1F5F9", fg="#334155", font=("Segoe UI", 8), anchor="w")
        durum.pack(side="left", fill="x", expand=True, padx=4)
        if self.on_yeni is not None:
            self.yeni_btn = tk.Button(
                alt, text=f"Yeni {self.kayit_adi}", relief="flat", bg="#DCFCE7",
                font=("Segoe UI", 8), command=self._yeni,
            )
            self.yeni_btn.pack(side="right", padx=2, pady=1)
        tree.bind("<ButtonRelease-1>", self._tik)
        tree.bind("<Double-1>", self._tik)
        tree.tag_configure("cift", background="#F8FAFC")
        self.popup, self.tree, self.durum = pop, tree, durum

    def _goster(self, sonuclar: list[Any], *, mesaj: str | None = None) -> None:
        try:
            if not self.entry.winfo_exists() or not self.entry.winfo_ismapped():
                return
        except tk.TclError:
            return
        if not self.acik_mi():
            self._olustur()
        tree = self.tree
        assert tree is not None and self.durum is not None
        tree.delete(*tree.get_children())
        for i, kayit in enumerate(sonuclar):
            tree.insert(
                "", "end", iid=str(i),
                values=self._satir(kayit),
                tags=("cift",) if i % 2 else (),
            )
        bilgi = "↑↓ gezin · Enter seç · Esc kapat · F10 tam liste"
        if len(sonuclar) >= AZAMI_SONUC:
            bilgi = f"İlk {AZAMI_SONUC} sonuç — aramayı daraltın · " + bilgi
        self.durum.configure(text=mesaj or bilgi, fg="#B91C1C" if mesaj else "#334155")
        tree.configure(height=max(1, min(8, len(sonuclar))))
        self._secim_gorsel()
        self._konumla()
        try:
            self.popup.deiconify()
            self.popup.lift()
        except tk.TclError:
            pass

    def _konumla(self) -> None:
        if not self.acik_mi():
            return
        try:
            self.entry.update_idletasks()
            x = self.entry.winfo_rootx()
            y = self.entry.winfo_rooty() + self.entry.winfo_height()
            genislik = max(self.entry.winfo_width(), getattr(self, "POPUP_GENISLIK", 0) or (720 if self.bakiye_goster else 560))
            self.popup.update_idletasks()
            yukseklik = self.popup.winfo_reqheight()
            ekran_h = self.entry.winfo_screenheight()
            x = max(0, min(x, self.entry.winfo_screenwidth() - genislik))
            if y + yukseklik > ekran_h:
                y = max(0, self.entry.winfo_rooty() - yukseklik)
            self.popup.geometry(f"{genislik}x{yukseklik}+{x}+{y}")
        except tk.TclError:
            pass

    def _secim_gorsel(self) -> None:
        if self.tree is None:
            return
        try:
            if 0 <= self.secili < len(self.sonuclar):
                iid = str(self.secili)
                self.tree.selection_set(iid)
                self.tree.see(iid)
            else:
                self.tree.selection_remove(*self.tree.selection())
        except tk.TclError:
            pass

    def kapat(self) -> None:
        pop, self.popup = self.popup, None
        self.tree = self.durum = self.yeni_btn = None
        if pop is not None:
            try:
                pop.destroy()
            except tk.TclError:
                pass

    # ─── klavye / fare
    def _cozulmemis_metin(self) -> bool:
        metin = self.metin()
        return len(metin) >= self.min_harf and metin != (self.secili_ad() or "").strip()

    def _asagi(self, _e=None):
        if not self.acik_mi():
            if not self._cozulmemis_metin():
                return None
            self._iptal()
            self.ara(self.metin())
            return "break"
        if self.sonuclar:
            self.secili = min(self.secili + 1, len(self.sonuclar) - 1)
            self._secim_gorsel()
        return "break"

    def _yukari(self, _e=None):
        if self.acik_mi() and self.sonuclar:
            self.secili = max(self.secili - 1, 0)
            self._secim_gorsel()
            return "break"
        return None

    def _enter(self, _e=None):
        if self.acik_mi() and self.sonuclar and 0 <= self.secili < len(self.sonuclar):
            if self._sonuc_metin == self.metin():
                self.sec(self.secili)
                return "break"
        # Açık liste zaten bu metnin sonucuysa (seçim yok) Enter alana bırakılır; aynı aramayı tekrarlamaz.
        guncel_liste = self.acik_mi() and self._sonuc_metin == self.metin()
        if self._cozulmemis_metin() and not guncel_liste:
            self._iptal()
            self.ara(self.metin())
            return "break"
        return None

    def _esc(self, _e=None):
        if self.acik_mi():
            self.kapat()
            # Önceki onaylı seçimi geri getir (yazarken temizlenen kimlik dahil)
            if self._yedek_kayit is not None:
                self.on_secim(self._yedek_kayit)
            elif self._yedek_metin:
                try:
                    self.entry.delete(0, "end")
                    self.entry.insert(0, self._yedek_metin)
                    self.entry.icursor("end")
                except tk.TclError:
                    pass
            return "break"
        return None

    def _tik(self, event=None):
        if self.tree is None:
            return "break"
        iid = self.tree.identify_row(event.y) if event is not None else ""
        if not iid:
            secim = self.tree.selection()
            iid = secim[0] if secim else ""
        if iid:
            self.sec(int(iid))
        return "break"

    def _yeni(self):
        self.kapat()
        if self.on_yeni is not None:
            self.on_yeni()

    def _bakiye_label_temizle(self) -> None:
        lbl = self.bakiye_label
        if lbl is None:
            return
        try:
            lbl.configure(text="")
        except tk.TclError:
            pass

    def bakiye_gosterimi_guncelle(self, cari) -> None:
        """Seçim sonrası evrak etiketi (liste önbelleği varsa kullanır)."""
        if self.bakiye_label is None:
            return
        cari_bakiye_label_yaz(self.bakiye_label, cari, bakiyeler=self._bakiyeler or None)

    def sec(self, indeks: int) -> None:
        if not (0 <= indeks < len(self.sonuclar)):
            return
        cari = self.sonuclar[indeks]
        self._iptal()
        self._seq += 1
        self.kapat()
        self._yedek_kayit = cari
        self.on_secim(cari)
        self.bakiye_gosterimi_guncelle(cari)
        self._yedek_metin = (self.secili_ad() or "").strip() or (getattr(cari, "unvan", None) or "")
        try:
            self.entry.focus_set()
            self.entry.icursor("end")
        except tk.TclError:
            pass

    def _odak_kontrol(self) -> None:
        try:
            odak = self.dialog.focus_get()
        except (tk.TclError, KeyError):
            odak = None
        if odak is self.entry:
            return
        if odak is not None and self.popup is not None and str(odak).startswith(str(self.popup)):
            return
        self.kapat()
