"""Hızlı Satış Aşama 3 — ürün grupları + tıklanabilir kartlar + ÜRÜN EKLE pin."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from typing import Callable

from database.hizli_satis_service import HizliSatisService
from database.stok_service import RESIM_KLASORU, StokService

SARİ = "#F5C518"
KOYU_GRI = "#2B2F33"
LACIVERT = "#0B1F3A"
ACIK_GRI = "#F3F4F6"
KART_BG = "#FFFFFF"
KART_BORDER = "#D1D5DB"
KART_HOVER = "#FFF8DC"
STOK_YOK_FG = "#C62828"

# Panel içi: sabit kart min boyutu; sütun sayısı panel genişliğine göre (oran değiştirilmez)
SAYFA_BOYUTU_VARSAYILAN = 24
KART_GENISLIK = 124
KART_YUKSEKLIK = 162
KART_GAP = 6
RESIM_BOYUT = 44


def _para(tutar) -> str:
    return f"{float(tutar):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _miktar_goster(miktar) -> str:
    """Türkçe ondalık (virgül); gereksiz ondalık sıfırları at (120 → 120, değil 12)."""
    try:
        from decimal import Decimal

        d = Decimal(str(miktar or 0))
        if d == d.to_integral_value():
            metin = str(int(d))
        else:
            metin = format(d, "f").rstrip("0").rstrip(".")
    except Exception:
        metin = str(miktar or 0)
    return (metin or "0").replace(".", ",")


def _kisa_ad(ad: str, limit: int = 28) -> str:
    metin = (ad or "").strip()
    if len(metin) <= limit:
        return metin
    return metin[: limit - 1] + "…"


def _kisa_barkod(barkod: str | None, limit: int = 18) -> str:
    metin = (barkod or "").strip()
    if not metin:
        return "—"
    if len(metin) <= limit:
        return metin
    return metin[: limit - 1] + "…"


def _kart_metinleri(urun: dict) -> dict[str, str]:
    """Kart üzerinde gösterilecek barkod / ad / depo / fiyat (smoke & UI)."""
    ad_kaynak = (
        urun.get("kisa_ad")
        or urun.get("stok_adi")
        or urun.get("ad")
        or urun.get("urun_adi")
        or urun.get("stok_kodu")
        or ""
    )
    birim = (urun.get("birim") or "Adet").strip() or "Adet"
    fiyat = urun.get("birim_fiyat")
    try:
        from decimal import Decimal

        mevcut = Decimal(str(urun.get("mevcut_stok") or 0))
    except Exception:
        mevcut = 0
    if mevcut <= 0:
        depo = "STOK YOK"
    else:
        depo = f"Depo: {_miktar_goster(urun.get('mevcut_stok'))} {birim}"
    return {
        "barkod": _kisa_barkod(urun.get("barkod")),
        "ad": _kisa_ad(str(ad_kaynak)),
        "depo": depo,
        "fiyat": f"{_para(fiyat)} TL" if fiyat is not None else "—",
        "stok_yok": mevcut <= 0,
        "kod": (urun.get("stok_kodu") or "").strip(),
    }


class HizliSatisUrunPanel:
    """Sol grup listesi + orta ürün kart ızgarası; tıklanınca on_urun_sec(dict)."""

    def __init__(
        self,
        sol: tk.Misc,
        merkez: tk.Misc,
        *,
        on_urun_sec: Callable[[dict], None],
        bg: str = ACIK_GRI,
        parent_for_dialog: tk.Misc | None = None,
    ):
        self.on_urun_sec = on_urun_sec
        self.bg = bg
        self.parent_for_dialog = parent_for_dialog or merkez
        self.secili_grup: str | None = None
        self._offset = 0
        self._toplam = 0
        self.gruplama_modu = False
        self._secimler: dict[int, dict] = {}
        self._acik_dallar: set[str] = set()
        self._yol_harita: dict[str, str] = {}
        self._foto_refs: list = []
        self._grup_dugmeleri: dict[str, tk.Button] = {}
        self._son_urunler: list[dict] = []
        self.fiyat_adi: str | None = None

        self._sol_kur(sol)
        self._merkez_kur(merkez)
        self.gruplari_yenile()

    def _sol_kur(self, sol: tk.Misc) -> None:
        for w in sol.winfo_children():
            w.destroy()

        kabuk = tk.Frame(sol, bg=self.bg)
        kabuk.pack(fill="both", expand=True)
        kabuk.rowconfigure(1, weight=1)
        kabuk.columnconfigure(0, weight=1)

        self.grup_ara_var = tk.StringVar()
        ara = ttk.Entry(kabuk, textvariable=self.grup_ara_var)
        ara.grid(row=0, column=0, columnspan=2, sticky="ew", padx=4, pady=(0, 4))
        ara.bind("<KeyRelease>", lambda _e: self._grup_filtre_zamanla())
        self._grup_filtre_is = None

        self.grup_agac = ttk.Treeview(kabuk, show="tree", selectmode="browse")
        self.grup_agac.grid(row=1, column=0, sticky="nsew")
        sb = ttk.Scrollbar(kabuk, orient="vertical", command=self.grup_agac.yview)
        sb.grid(row=1, column=1, sticky="ns")
        self.grup_agac.configure(yscrollcommand=sb.set)
        self.grup_agac.tag_configure("pasif", foreground="#9CA3AF")
        self.grup_agac.bind("<<TreeviewSelect>>", self._agac_secildi)
        self.grup_agac.bind("<Motion>", self._agac_ipucu)

        alt = tk.Frame(kabuk, bg=self.bg)
        alt.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        tk.Button(
            alt,
            text="Yenile",
            command=self.gruplari_yenile,
            bg=KOYU_GRI,
            fg=SARİ,
            font=("Segoe UI", 8, "bold"),
            relief="flat",
            cursor="hand2",
        ).pack(side="left", fill="x", expand=True)
        tk.Button(
            alt,
            text="Yönet",
            command=self._grup_yonet,
            bg=LACIVERT,
            fg="white",
            font=("Segoe UI", 8, "bold"),
            relief="flat",
            cursor="hand2",
        ).pack(side="left", fill="x", expand=True, padx=(4, 0))

    def gruplari_yenile(self, *, urunleri_koru: bool = False) -> None:
        from database.stok_grup_service import StokGrupService

        acik: set[str] = set()
        try:
            for iid in self.grup_agac.get_children(""):
                acik |= self._acik_topla(iid)
        except tk.TclError:
            acik = set()
        self.grup_agac.delete(*self.grup_agac.get_children())
        self._yol_harita = {}
        for kod, ad in (
            (StokService.SIK_SATILANLAR_KOD, "Sık Satılanlar"),
            (StokService.TUM_URUNLER_KOD, "Tüm Ürünler"),
            (StokService.GRUPLANACAKLAR_KOD, "Gruplanacaklar"),
        ):
            self.grup_agac.insert("", "end", iid=kod, text=ad)
            self._yol_harita[kod] = ad
        try:
            dugumler = StokGrupService.hizli_agac_dugumleri()
        except Exception as exc:
            self.grup_agac.insert("", "end", iid="hata", text=f"Yüklenemedi: {exc}")
            return
        filtre = (self.grup_ara_var.get() or "").strip().casefold()
        by_id = {int(d["id"]): d for d in dugumler}
        if filtre:
            tut: set[int] = set()
            for d in dugumler:
                if (
                    filtre in (d["ad"] or "").casefold()
                    or filtre in (d["yol"] or "").casefold()
                    or filtre in (d["kod"] or "").casefold()
                ):
                    tut.add(int(d["id"]))
                    pid = d.get("parent_id")
                    while pid and int(pid) in by_id:
                        tut.add(int(pid))
                        pid = by_id[int(pid)].get("parent_id")
            dugumler = [d for d in dugumler if int(d["id"]) in tut]
        yerlestirilen: set[int] = set()

        def ekle(d: dict) -> None:
            gid = int(d["id"])
            if gid in yerlestirilen:
                return
            pid = d.get("parent_id")
            parent_iid = ""
            if pid and int(pid) in by_id and any(int(x["id"]) == int(pid) for x in dugumler):
                if int(pid) not in yerlestirilen:
                    ekle(by_id[int(pid)])
                parent_iid = f"SG:{int(pid)}"
            iid = f"SG:{gid}"
            etiket = d["ad"]
            if not d.get("secilebilir"):
                etiket = f"{etiket} (pasif yol)"
            self.grup_agac.insert(
                parent_iid,
                "end",
                iid=iid,
                text=f"{etiket}  ({d.get('adet') or 0})",
                tags=(() if d.get("secilebilir") else ("pasif",)),
            )
            self._yol_harita[iid] = d.get("yol") or d["ad"]
            yerlestirilen.add(gid)
            if iid in acik or filtre:
                self.grup_agac.item(iid, open=True)

        for d in dugumler:
            ekle(d)
        onceki = self.secili_grup
        if onceki and self.grup_agac.exists(onceki):
            self.grup_agac.selection_set(onceki)
            self.grup_agac.see(onceki)
            if not urunleri_koru:
                self.grup_sec(onceki)
        elif not urunleri_koru:
            self.grup_sec(StokService.TUM_URUNLER_KOD)

    def _acik_topla(self, iid: str) -> set[str]:
        acik: set[str] = set()
        try:
            if self.grup_agac.item(iid, "open"):
                acik.add(iid)
            for c in self.grup_agac.get_children(iid):
                acik |= self._acik_topla(c)
        except tk.TclError:
            return acik
        return acik

    def _grup_filtre_zamanla(self) -> None:
        if self._grup_filtre_is:
            try:
                self.grup_agac.after_cancel(self._grup_filtre_is)
            except tk.TclError:
                pass
        self._grup_filtre_is = self.grup_agac.after(180, lambda: self.gruplari_yenile(urunleri_koru=True))

    def _agac_secildi(self, _event=None) -> None:
        sec = self.grup_agac.selection()
        if not sec:
            return
        iid = sec[0]
        if iid == "hata":
            return
        if str(iid).startswith("SG:") and "pasif" in self.grup_agac.item(iid, "tags"):
            return
        if iid != self.secili_grup:
            self.grup_sec(iid)

    def _agac_ipucu(self, event) -> None:
        iid = self.grup_agac.identify_row(event.y)
        self._ipucu_yol = self._yol_harita.get(iid or "", "")

    def _grup_yonet(self) -> None:
        try:
            from stok_grup_ui import stok_grup_yonetimi_goster

            app = getattr(self.parent_for_dialog, "app", None) or self.parent_for_dialog
            stok_grup_yonetimi_goster(app)
        except Exception as exc:
            messagebox.showerror("Gruplar", str(exc), parent=self.parent_for_dialog)

    def grup_sec(self, grup_kod: str) -> None:
        self.secili_grup = grup_kod
        self._offset = 0
        yol = self._yol_harita.get(grup_kod, grup_kod)
        if getattr(self, "yol_lbl", None) is not None:
            self.yol_lbl.configure(text=yol)
        self.kartlari_yenile()

    def _merkez_kur(self, merkez: tk.Misc) -> None:
        for w in merkez.winfo_children():
            w.destroy()

        kabuk = tk.Frame(merkez, bg=self.bg)
        kabuk.pack(fill="both", expand=True)
        kabuk.rowconfigure(1, weight=1)
        kabuk.columnconfigure(0, weight=1)

        ust = tk.Frame(kabuk, bg=self.bg)
        ust.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        self.urun_ekle_btn = tk.Button(
            ust,
            text="＋  ÜRÜN EKLE",
            command=self._urun_ekle_ac,
            bg=SARİ,
            fg=KOYU_GRI,
            activebackground="#E6B800",
            activeforeground=KOYU_GRI,
            font=("Segoe UI", 11, "bold"),
            relief="flat",
            bd=0,
            padx=16,
            pady=10,
            cursor="hand2",
        )
        self.urun_ekle_btn.pack(side="left")
        self.yol_lbl = tk.Label(
            ust, text="", bg=self.bg, fg=LACIVERT, font=("Segoe UI", 9, "bold"), anchor="w"
        )
        self.yol_lbl.pack(side="left", padx=8, fill="x", expand=True)
        tk.Button(
            ust,
            text="Gruba Ürün Ekle",
            command=self._gruba_urun_ekle,
            bg=LACIVERT,
            fg="white",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=8,
            pady=8,
            cursor="hand2",
        ).pack(side="left", padx=2)
        self.gruplama_btn = tk.Button(
            ust,
            text="Ürünleri Grupla",
            command=self._gruplama_ac,
            bg=KOYU_GRI,
            fg=SARİ,
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=8,
            pady=8,
            cursor="hand2",
        )
        self.gruplama_btn.pack(side="left", padx=2)
        self.sayfa_sec_btn = tk.Button(
            ust,
            text="Bu Sayfadakileri Seç",
            command=self._sayfa_sec,
            bg=SARİ,
            fg=KOYU_GRI,
            font=("Segoe UI", 8, "bold"),
            relief="flat",
            padx=6,
            pady=8,
            cursor="hand2",
        )
        self.ata_btn = tk.Button(
            ust,
            text="Seçilenleri Gruba Ata",
            command=self._secilenleri_ata,
            bg=LACIVERT,
            fg="white",
            font=("Segoe UI", 8, "bold"),
            relief="flat",
            padx=6,
            pady=8,
            cursor="hand2",
        )
        self.secim_lbl = tk.Label(ust, text="", bg=self.bg, fg=KOYU_GRI, font=("Segoe UI", 8))
        try:
            from tip_balloon import ToolTip  # type: ignore

            ToolTip(
                self.urun_ekle_btn,
                "Mevcut stok kartını Hızlı Satış'a ekler (stok kartı oluşturmaz)",
            )
        except Exception:
            self.urun_ekle_btn.configure(
                text="＋  ÜRÜN EKLE",
            )
            # Yerel basit tooltip
            self._urun_ekle_tip = None

            def _tip_ac(_e=None):
                if self._urun_ekle_tip is not None:
                    return
                tip = tk.Toplevel(self.urun_ekle_btn)
                tip.wm_overrideredirect(True)
                tip.attributes("-topmost", True)
                tk.Label(
                    tip,
                    text="Mevcut stok kartını Hızlı Satış'a ekler (stok kartı oluşturmaz)",
                    bg="#FFFDE7",
                    fg=KOYU_GRI,
                    font=("Segoe UI", 9),
                    relief="solid",
                    bd=1,
                    padx=6,
                    pady=3,
                    wraplength=280,
                ).pack()
                tip.update_idletasks()
                x = self.urun_ekle_btn.winfo_rootx()
                y = self.urun_ekle_btn.winfo_rooty() + self.urun_ekle_btn.winfo_height() + 4
                tip.geometry(f"+{x}+{y}")
                self._urun_ekle_tip = tip

            def _tip_kapat(_e=None):
                if self._urun_ekle_tip is not None:
                    try:
                        self._urun_ekle_tip.destroy()
                    except tk.TclError:
                        pass
                    self._urun_ekle_tip = None

            self.urun_ekle_btn.bind("<Enter>", _tip_ac)
            self.urun_ekle_btn.bind("<Leave>", _tip_kapat)

        self.kart_canvas = tk.Canvas(kabuk, bg=self.bg, highlightthickness=0)
        self.kart_canvas.grid(row=1, column=0, sticky="nsew")
        sb = ttk.Scrollbar(kabuk, orient="vertical", command=self.kart_canvas.yview)
        sb.grid(row=1, column=1, sticky="ns")
        self.kart_canvas.configure(yscrollcommand=sb.set)

        self.kart_icerik = tk.Frame(self.kart_canvas, bg=self.bg)
        self._kart_pencere = self.kart_canvas.create_window(
            (0, 0), window=self.kart_icerik, anchor="nw"
        )
        self.kart_icerik.bind(
            "<Configure>",
            lambda _e: self.kart_canvas.configure(scrollregion=self.kart_canvas.bbox("all")),
        )
        self.kart_canvas.bind("<Configure>", self._kart_genislik_ayarla)
        self.kart_canvas.bind("<MouseWheel>", self._fare_tekerlek)
        self.kart_icerik.bind("<MouseWheel>", self._fare_tekerlek)

        alt = tk.Frame(kabuk, bg=self.bg)
        alt.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.onceki_btn = tk.Button(
            alt,
            text="◀ Önceki",
            command=self._onceki_sayfa,
            bg=KOYU_GRI,
            fg=SARİ,
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=10,
            pady=6,
            cursor="hand2",
        )
        self.onceki_btn.pack(side="left")
        self.sayfa_lbl = tk.Label(
            alt,
            text="",
            bg=self.bg,
            fg=KOYU_GRI,
            font=("Segoe UI", 9),
        )
        self.sayfa_lbl.pack(side="left", expand=True)
        self.sonraki_btn = tk.Button(
            alt,
            text="Sonraki ▶",
            command=self._sonraki_sayfa,
            bg=KOYU_GRI,
            fg=SARİ,
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=10,
            pady=6,
            cursor="hand2",
        )
        self.sonraki_btn.pack(side="right")

    def _urun_ekle_ac(self) -> None:
        from hizli_satis_urun_ekle_ui import HizliSatisUrunEkleDialog

        dlg = HizliSatisUrunEkleDialog(
            self.parent_for_dialog,
            varsayilan_hizli_grup_kod=self.secili_grup,
            fiyat_adi=self.fiyat_adi,
            on_degisti=self._pin_sonrasi_yenile,
        )
        self.parent_for_dialog.wait_window(dlg)

    def _pin_sonrasi_yenile(self) -> None:
        self.gruplari_yenile()

    def _gruba_urun_ekle(self) -> None:
        from hizli_satis_grup_ata_ui import HizliSatisGrupAtaDialog

        dlg = HizliSatisGrupAtaDialog(
            self.parent_for_dialog,
            hedef_kod=self.secili_grup if str(self.secili_grup or "").startswith("SG:") else None,
        )
        self.parent_for_dialog.wait_window(dlg)
        if dlg.sonuc:
            self.gruplari_yenile()

    def _gruplama_ac(self) -> None:
        self.gruplama_modu = not self.gruplama_modu
        if not self.gruplama_modu:
            self._secimler.clear()
        self.gruplama_btn.configure(text="Satışa Dön" if self.gruplama_modu else "Ürünleri Grupla")
        if self.gruplama_modu:
            self.sayfa_sec_btn.pack(side="left", padx=2)
            self.ata_btn.pack(side="left", padx=2)
            self.secim_lbl.pack(side="left", padx=4)
            self._secim_yazi()
            try:
                self._eski_baslik = self.parent_for_dialog.title()
                self.parent_for_dialog.title("Ürün gruplandırma")
            except tk.TclError:
                pass
        else:
            self.sayfa_sec_btn.pack_forget()
            self.ata_btn.pack_forget()
            self.secim_lbl.pack_forget()
            try:
                self.parent_for_dialog.title(getattr(self, "_eski_baslik", None) or "Hızlı Satış")
            except tk.TclError:
                pass
            try:
                self.parent_for_dialog.barkod_entry.focus_set()
            except Exception:
                pass
        self.kartlari_yenile()

    def _secim_yazi(self) -> None:
        self.secim_lbl.configure(
            text=f"{len(self._secimler)} seçili · seçim sayfa değişince durur, Satışa Dön siler"
        )

    def _secim_toggle(self, urun: dict) -> None:
        sid = int(urun.get("stok_id") or 0)
        if not sid:
            return
        if sid in self._secimler:
            self._secimler.pop(sid, None)
        else:
            self._secimler[sid] = urun
        self._secim_yazi()
        self._izgara_yeniden_diz()

    def _sayfa_sec(self) -> None:
        for u in self._son_urunler:
            sid = int(u.get("stok_id") or 0)
            if sid:
                self._secimler[sid] = u
        self._secim_yazi()
        self._izgara_yeniden_diz()

    def _secilenleri_ata(self) -> None:
        if not self._secimler:
            messagebox.showinfo("Seçim", "Önce kart seçin.", parent=self.parent_for_dialog)
            return
        from hizli_satis_grup_ata_ui import HizliSatisGrupAtaDialog

        dlg = HizliSatisGrupAtaDialog(
            self.parent_for_dialog,
            stoklar=list(self._secimler.values()),
            hedef_kod=self.secili_grup if str(self.secili_grup or "").startswith("SG:") else None,
        )
        self.parent_for_dialog.wait_window(dlg)
        if dlg.sonuc:
            self._secimler.clear()
            self._secim_yazi()
            self.gruplari_yenile()

    def gruplama_barkod(self, barkod: str) -> None:
        """Gruplama modunda okutma satış satırı açmaz; kartı seçer."""
        bulunan = StokService.barkod_ile_bul(barkod)
        if not bulunan or not bulunan.get("stok_id"):
            messagebox.showinfo("Barkod", f"Bulunamadı: {barkod}", parent=self.parent_for_dialog)
            return
        try:
            from database.database import get_session
            from database.models.stok import StokKarti

            with get_session() as session:
                kart = session.get(StokKarti, int(bulunan["stok_id"]))
                if kart is not None:
                    bulunan["ana_grup_id"] = int(kart.ana_grup_id) if kart.ana_grup_id else None
                    bulunan["tali_grup_id"] = int(kart.tali_grup_id) if kart.tali_grup_id else None
                    bulunan["alt_grup_id"] = int(kart.alt_grup_id) if kart.alt_grup_id else None
                    bulunan["rapor_grubu"] = kart.rapor_grubu
                    bulunan["stok_adi"] = kart.stok_adi
        except Exception:
            pass
        self._secimler[int(bulunan["stok_id"])] = bulunan
        self._secim_yazi()
        self._izgara_yeniden_diz()

    def _kart_menu(self, event, urun: dict) -> None:
        menu = tk.Menu(self.kart_icerik, tearoff=0)
        menu.add_command(label="Grubunu Değiştir", command=lambda: self._tek_ata(urun))
        if urun.get("pin_id"):
            menu.add_separator()
            menu.add_command(label="Düzenle…", command=lambda: self._pin_duzenle(urun))
            menu.add_command(label="Hızlı listede gruba taşı…", command=lambda: self._pin_tasi(urun))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _tek_ata(self, urun: dict) -> None:
        from hizli_satis_grup_ata_ui import HizliSatisGrupAtaDialog

        dlg = HizliSatisGrupAtaDialog(self.parent_for_dialog, stoklar=[urun])
        self.parent_for_dialog.wait_window(dlg)
        if dlg.sonuc:
            self.gruplari_yenile()

    def _kart_genislik_ayarla(self, event) -> None:
        self.kart_canvas.itemconfigure(self._kart_pencere, width=event.width)
        sutun = self._sutun_sayisi(event.width)
        onceki_w = int(getattr(self, "_son_kart_panel_w", 0) or 0)
        onceki_h = int(getattr(self, "_son_kart_panel_h", 0) or 0)
        h = int(getattr(event, "height", 0) or self.kart_canvas.winfo_height() or 0)
        sutun_degisti = sutun != getattr(self, "_son_sutun_sayisi", None)
        boyut_degisti = abs(event.width - onceki_w) >= 24 or abs(h - onceki_h) >= 40
        yeni_sayfa = self._sayfa_boyutu()
        sayfa_degisti = yeni_sayfa != getattr(self, "_sayfa_boyutu_son", None)
        if not (sutun_degisti or boyut_degisti or sayfa_degisti):
            return
        self._son_sutun_sayisi = sutun
        self._son_kart_panel_w = int(event.width)
        self._son_kart_panel_h = h
        if getattr(self, "_kart_yeniden_is", None):
            try:
                self.kart_canvas.after_cancel(self._kart_yeniden_is)
            except tk.TclError:
                pass
        # Yükseklik/sütun değişince sayfa kapasitesi de değişir — yeniden yükle
        if sayfa_degisti and self.secili_grup:
            self._kart_yeniden_is = self.kart_canvas.after(80, self.kartlari_yenile)
        elif self._son_urunler:
            self._kart_yeniden_is = self.kart_canvas.after(60, self._izgara_yeniden_diz)

    def _sutun_sayisi(self, genislik: int | None = None) -> int:
        w = int(genislik or 0)
        if w < 50:
            try:
                w = int(self.kart_canvas.winfo_width())
            except tk.TclError:
                w = 600
        return max(1, w // (KART_GENISLIK + KART_GAP))

    def _sayfa_boyutu(self) -> int:
        try:
            w = int(self.kart_canvas.winfo_width())
            h = int(self.kart_canvas.winfo_height())
        except tk.TclError:
            return SAYFA_BOYUTU_VARSAYILAN
        if w < 80 or h < 80:
            return SAYFA_BOYUTU_VARSAYILAN
        sutun = self._sutun_sayisi(w)
        satir = max(1, h // (KART_YUKSEKLIK + KART_GAP))
        return max(sutun * satir, sutun * 2)

    def _izgara_yeniden_diz(self) -> None:
        self._kart_yeniden_is = None
        urunler = getattr(self, "_son_urunler", None) or []
        if not urunler:
            return
        for w in self.kart_icerik.winfo_children():
            w.destroy()
        self._foto_refs.clear()
        self._kartlari_diz(urunler)

    @staticmethod
    def _barkod_tekrarlarini_ayikla(urunler: list) -> list:
        """Aynı barkod (veya stok kodu) ikinci kez gelirse kartı at."""
        gorulen: set[str] = set()
        sonuc: list = []
        for u in urunler:
            barkod = (u.get("barkod") or "").strip()
            kod = (u.get("stok_kodu") or "").strip()
            anahtar = (barkod or kod).casefold()
            if not anahtar:
                sonuc.append(u)
                continue
            if anahtar in gorulen:
                continue
            gorulen.add(anahtar)
            if kod and kod.casefold() != anahtar:
                gorulen.add(kod.casefold())
            sonuc.append(u)
        return sonuc

    def _kartlari_diz(self, urunler: list) -> None:
        self.kart_canvas.update_idletasks()
        genislik = int(self.kart_canvas.winfo_width() or 0)
        if genislik < 50:
            genislik = 600
        # İçerik penceresini canvas genişliğine kilitle — sağda boş şerit kalmasın
        try:
            self.kart_canvas.itemconfigure(self._kart_pencere, width=genislik)
        except tk.TclError:
            pass
        sutun = self._sutun_sayisi(genislik)
        self._son_sutun_sayisi = sutun
        for c in range(max(sutun + 2, 16)):
            self.kart_icerik.columnconfigure(c, weight=0, minsize=0, uniform="")
        pad = KART_GAP // 2
        # Yatay boşluğu kartlara yedir (gap + pad hesabı)
        ic_bosluk = sutun * KART_GAP
        kart_w = max(KART_GENISLIK, (genislik - ic_bosluk) // max(1, sutun))
        for c in range(sutun):
            self.kart_icerik.columnconfigure(c, weight=1, minsize=kart_w, uniform="hs_kart")
        for i, urun in enumerate(urunler):
            r, c = divmod(i, sutun)
            kart = self._kart_olustur(self.kart_icerik, urun, kart_w=kart_w)
            kart.grid(row=r, column=c, padx=pad, pady=pad, sticky="nsew")
        self.kart_canvas.yview_moveto(0)

    def _fare_tekerlek(self, event) -> str:
        self.kart_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        return "break"

    def kartlari_yenile(self) -> None:
        for w in self.kart_icerik.winfo_children():
            w.destroy()
        self._foto_refs.clear()
        self._son_urunler = []

        if not self.secili_grup:
            return

        sayfa = self._sayfa_boyutu()
        try:
            sonuc = StokService.hizli_satis_urunleri(
                self.secili_grup,
                limit=sayfa,
                offset=self._offset,
                fiyat_adi=self.fiyat_adi,
            )
        except Exception as exc:
            tk.Label(
                self.kart_icerik,
                text=f"Ürünler yüklenemedi:\n{exc}",
                bg=self.bg,
                fg="#C62828",
                font=("Segoe UI", 10),
            ).pack(pady=24)
            self._sayfa_bilgi(0, sayfa)
            return

        urunler = list(sonuc.get("urunler") or [])
        # Aynı barkod iki kartta tekrarlanmasın (ilk kayıt kalsın)
        urunler = self._barkod_tekrarlarini_ayikla(urunler)
        self._son_urunler = list(urunler)
        self._toplam = int(sonuc.get("toplam") or 0)
        self._sayfa_boyutu_son = sayfa
        self._sayfa_bilgi(len(urunler), sayfa)

        if not urunler:
            mesaj = "Bu grupta ürün yok."
            if self.secili_grup == StokService.GRUPLANACAKLAR_KOD:
                mesaj = "Gruplanacak ürün yok."
            elif self.secili_grup == StokService.TUM_URUNLER_KOD:
                mesaj = "Aktif ürün yok."
            elif str(self.secili_grup).startswith("SG:"):
                mesaj = "Bu grupta ürün yok. Gruba Ürün Ekle ile atayın."
            if self.secili_grup == StokService.SIK_SATILANLAR_KOD:
                mesaj = (
                    "Sık satılan ürün henüz yok.\n"
                    "(Onaylı satış geçmişinden doldurulur — başka bir grup seçin.)"
                )
            elif str(self.secili_grup).startswith("HSG:"):
                mesaj = "Bu hızlı satış grubunda pinli ürün yok.\nÜRÜN EKLE ile ekleyin."
            tk.Label(
                self.kart_icerik,
                text=mesaj,
                bg=self.bg,
                fg="#6B7280",
                font=("Segoe UI", 10),
                justify="center",
            ).pack(expand=True, pady=40)
            return

        self._kartlari_diz(urunler)

    def _sayfa_bilgi(self, gosterilen: int, sayfa_boyutu: int | None = None) -> None:
        sayfa_boyutu = sayfa_boyutu or getattr(self, "_sayfa_boyutu_son", None) or SAYFA_BOYUTU_VARSAYILAN
        if self._toplam <= 0:
            self.sayfa_lbl.configure(text="0 ürün")
            self.onceki_btn.configure(state="disabled")
            self.sonraki_btn.configure(state="disabled")
            return
        bas = self._offset + 1
        bit = self._offset + gosterilen
        sayfa = (self._offset // sayfa_boyutu) + 1
        toplam_sayfa = max(1, (self._toplam + sayfa_boyutu - 1) // sayfa_boyutu)
        self.sayfa_lbl.configure(
            text=f"{bas}–{bit} / {self._toplam}  ·  Sayfa {sayfa}/{toplam_sayfa}"
        )
        self.onceki_btn.configure(state="normal" if self._offset > 0 else "disabled")
        self.sonraki_btn.configure(
            state="normal" if self._offset + sayfa_boyutu < self._toplam else "disabled"
        )

    def _onceki_sayfa(self) -> None:
        sayfa = getattr(self, "_sayfa_boyutu_son", None) or self._sayfa_boyutu()
        self._offset = max(0, self._offset - sayfa)
        self.kartlari_yenile()

    def _sonraki_sayfa(self) -> None:
        sayfa = getattr(self, "_sayfa_boyutu_son", None) or self._sayfa_boyutu()
        if self._offset + sayfa < self._toplam:
            self._offset += sayfa
            self.kartlari_yenile()

    def _kart_olustur(self, parent: tk.Misc, urun: dict, *, kart_w: int | None = None) -> tk.Frame:
        """Küçük görsel + barkod / ad / depo / fiyat; pin menüsü sağ tık."""
        metin = _kart_metinleri(urun)
        bg = (urun.get("kart_rengi") or "").strip() or KART_BG
        if not bg.startswith("#"):
            bg = KART_BG
        gen = max(KART_GENISLIK, int(kart_w or KART_GENISLIK))

        kart = tk.Frame(
            parent,
            bg=bg,
            highlightbackground=KART_BORDER,
            highlightthickness=1,
            height=KART_YUKSEKLIK,
            cursor="hand2",
        )
        # Genişlik grid hücresinden gelsin (sticky=nsew) — sağda boş şerit kalmasın
        kart.grid_propagate(False)
        kart.pack_propagate(False)
        try:
            kart.configure(width=gen)
        except tk.TclError:
            pass

        # Görsel yoksa boş alan adı sıkıştırmasın — çerçeveyi küçült
        gorsel_var = bool((urun.get("resim_yolu") or "").strip())
        resim_h = RESIM_BOYUT + 4 if gorsel_var else 6
        resim_cerceve = tk.Frame(
            kart,
            bg=bg,
            width=RESIM_BOYUT + 4,
            height=resim_h,
        )
        resim_cerceve.pack(pady=(4, 1) if gorsel_var else (2, 0))
        resim_cerceve.pack_propagate(False)
        resim_lbl = tk.Label(
            resim_cerceve,
            bg=bg,
            fg="#9CA3AF",
            font=("Segoe UI", 12),
            anchor="center",
        )
        resim_lbl.pack(fill="both", expand=True)
        if gorsel_var:
            self._resim_yukle(resim_lbl, urun.get("resim_yolu"))
        else:
            resim_lbl.configure(text="", image="")

        metin_kutu = tk.Frame(kart, bg=bg)
        metin_kutu.pack(fill="both", expand=True, padx=4, pady=(0, 3))

        # Aynı barkod/kod iki kez yazılmasın — tek satırda göster
        kod = (metin.get("kod") or "").strip()
        barkod = (metin.get("barkod") or "").strip()
        if barkod in ("", "—"):
            barkod = ""
        ayni = bool(kod and barkod and kod.casefold() == barkod.casefold())
        kod_lbl = None
        barkod_lbl = None
        if ayni or (barkod and not kod):
            goster = barkod or kod
            barkod_lbl = tk.Label(
                metin_kutu,
                text=goster,
                bg=bg,
                fg=LACIVERT,
                font=("Consolas", 8),
                wraplength=gen - 12,
                justify="center",
            )
            barkod_lbl.pack(padx=2)
        elif kod and barkod:
            # Kod ile barkod farklıysa yalnızca barkodu vurgula; kodu küçük göster
            kod_lbl = tk.Label(
                metin_kutu,
                text=kod,
                bg=bg,
                fg="#6B7280",
                font=("Consolas", 8),
            )
            kod_lbl.pack(padx=2)
            barkod_lbl = tk.Label(
                metin_kutu,
                text=barkod,
                bg=bg,
                fg=LACIVERT,
                font=("Consolas", 8),
                wraplength=gen - 12,
                justify="center",
            )
            barkod_lbl.pack(padx=2)
        elif kod:
            kod_lbl = tk.Label(
                metin_kutu,
                text=kod,
                bg=bg,
                fg="#6B7280",
                font=("Consolas", 8),
            )
            kod_lbl.pack(padx=2)

        ad_lbl = tk.Label(
            metin_kutu,
            text=metin["ad"],
            bg=bg,
            fg=KOYU_GRI,
            font=("Segoe UI", 11, "bold"),
            wraplength=gen - 14,
            justify="center",
        )
        ad_lbl.pack(padx=3, pady=(2, 0))

        miktar_lbl = tk.Label(
            metin_kutu,
            text=metin["depo"],
            bg=bg,
            fg=STOK_YOK_FG if metin.get("stok_yok") else LACIVERT,
            font=("Segoe UI", 9, "bold"),
            wraplength=gen - 12,
            justify="center",
        )
        miktar_lbl.pack(padx=2, pady=(2, 0))

        fiyat_lbl = tk.Label(
            metin_kutu,
            text=metin["fiyat"],
            bg=bg,
            fg="#1B5E20",
            font=("Segoe UI", 15, "bold"),
        )
        fiyat_lbl.pack(pady=(3, 2))

        def tikla(_event=None, u=urun):
            if self.gruplama_modu:
                self._secim_toggle(u)
                return
            self.on_urun_sec(u)

        hover_hedefler = [
            w
            for w in (
                kart,
                resim_cerceve,
                resim_lbl,
                metin_kutu,
                barkod_lbl,
                kod_lbl,
                ad_lbl,
                miktar_lbl,
                fiyat_lbl,
            )
            if w is not None
        ]

        def hover_in(_e=None):
            for w in hover_hedefler:
                try:
                    w.configure(bg=KART_HOVER)
                except tk.TclError:
                    pass

        def hover_out(_e=None):
            for w in hover_hedefler:
                try:
                    w.configure(bg=bg)
                except tk.TclError:
                    pass

        secili = int(urun.get("stok_id") or 0) in self._secimler
        if secili:
            kart.configure(highlightbackground=LACIVERT, highlightthickness=3)
        for w in hover_hedefler:
            w.bind("<Button-1>", tikla)
            w.bind("<Enter>", hover_in)
            w.bind("<Leave>", hover_out)
            w.bind("<Button-3>", lambda e, u=urun: self._kart_menu(e, u))

        return kart

    def _pin_menu(self, event, urun: dict) -> None:
        pin_id = urun.get("pin_id")
        if not pin_id:
            return
        menu = tk.Menu(self.kart_icerik, tearoff=0)
        menu.add_command(label="Düzenle…", command=lambda: self._pin_duzenle(urun))
        menu.add_command(label="Gruba taşı…", command=lambda: self._pin_tasi(urun))
        menu.add_separator()
        menu.add_command(label="Sıra ← sol", command=lambda: self._pin_sira(pin_id, "left"))
        menu.add_command(label="Sıra → sağ", command=lambda: self._pin_sira(pin_id, "right"))
        menu.add_command(label="İlk sıraya", command=lambda: self._pin_sira(pin_id, "first"))
        menu.add_command(label="Son sıraya", command=lambda: self._pin_sira(pin_id, "last"))
        menu.add_separator()
        menu.add_command(label="Pasifleştir", command=lambda: self._pin_pasif(pin_id))
        menu.add_command(
            label="Hızlı Satış'tan kaldır…",
            command=lambda: self._pin_kaldir(urun),
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _pin_sira(self, pin_id: int, yon: str) -> None:
        try:
            HizliSatisService.pin_sira_tasi(int(pin_id), yon)
            self.kartlari_yenile()
        except ValueError as exc:
            messagebox.showwarning("Sıra", str(exc), parent=self.parent_for_dialog)

    def _pin_pasif(self, pin_id: int) -> None:
        try:
            HizliSatisService.pin_guncelle(int(pin_id), aktif=False)
            self.kartlari_yenile()
        except ValueError as exc:
            messagebox.showwarning("Pin", str(exc), parent=self.parent_for_dialog)

    def _pin_kaldir(self, urun: dict) -> None:
        pin_id = urun.get("pin_id")
        if not pin_id:
            return
        kod = urun.get("stok_kodu") or ""
        if not messagebox.askyesno(
            "Hızlı Satış'tan kaldır",
            (
                f"«{kod}» Hızlı Satış ekranından kaldırılacak.\n"
                "Stok kartı silinmez. Devam edilsin mi?"
            ),
            parent=self.parent_for_dialog,
        ):
            return
        try:
            HizliSatisService.pin_kaldir(int(pin_id))
            self.kartlari_yenile()
        except ValueError as exc:
            messagebox.showerror("Kaldır", str(exc), parent=self.parent_for_dialog)

    def _pin_duzenle(self, urun: dict) -> None:
        pin_id = urun.get("pin_id")
        if not pin_id:
            return
        kisa = simpledialog.askstring(
            "Kısa ad",
            "Kart üzerinde görünecek kısa ad:",
            initialvalue=urun.get("kisa_ad") or urun.get("stok_adi") or "",
            parent=self.parent_for_dialog,
        )
        if kisa is None:
            return
        try:
            HizliSatisService.pin_guncelle(int(pin_id), kisa_ad=kisa.strip() or None)
            self.kartlari_yenile()
        except ValueError as exc:
            messagebox.showwarning("Düzenle", str(exc), parent=self.parent_for_dialog)

    def _pin_tasi(self, urun: dict) -> None:
        pin_id = urun.get("pin_id")
        if not pin_id:
            return
        gruplar = HizliSatisService.hizli_gruplari_listele()
        if not gruplar:
            messagebox.showinfo("Grup", "Taşınacak grup yok.", parent=self.parent_for_dialog)
            return
        adlar = [g["ad"] for g in gruplar]
        top = tk.Toplevel(self.parent_for_dialog)
        top.title("Gruba taşı")
        top.geometry("320x280")
        top.transient(self.parent_for_dialog)
        top.grab_set()
        lst = tk.Listbox(top)
        lst.pack(fill="both", expand=True, padx=8, pady=8)
        for a in adlar:
            lst.insert("end", a)

        def onay():
            sec = lst.curselection()
            if not sec:
                return
            hedef = gruplar[sec[0]]
            try:
                HizliSatisService.pin_guncelle(
                    int(pin_id), hizli_satis_grubu_id=int(hedef["id"])
                )
                top.destroy()
                self.gruplari_yenile()
            except ValueError as exc:
                messagebox.showwarning("Taşı", str(exc), parent=top)

        ttk.Button(top, text="Taşı", command=onay).pack(pady=6)

    def _resim_yukle(self, label: tk.Label, yol: str | None) -> None:
        placeholder = {"text": "[ ]", "font": ("Segoe UI", 12), "fg": "#9CA3AF", "image": ""}
        if not yol:
            label.configure(**placeholder)
            return
        path = Path(yol)
        if not path.is_file():
            aday = RESIM_KLASORU / path.name
            if aday.is_file():
                path = aday
        if not path.is_file():
            label.configure(**placeholder)
            return

        foto = self._foto_olustur(path, RESIM_BOYUT, RESIM_BOYUT)
        if foto is None:
            label.configure(**placeholder)
            return
        self._foto_refs.append(foto)
        label.configure(image=foto, text="")

    @staticmethod
    def _foto_olustur(path: Path, max_w: int, max_h: int) -> tk.PhotoImage | None:
        try:
            from PIL import Image, ImageTk  # type: ignore

            with Image.open(path) as im:
                im = im.convert("RGBA")
                im.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
                return ImageTk.PhotoImage(im)
        except Exception:
            pass
        try:
            img = tk.PhotoImage(file=str(path))
            w, h = img.width(), img.height()
            if w > max_w or h > max_h:
                factor = max(1, int(max(w / max_w, h / max_h)))
                img = img.subsample(factor, factor)
            return img
        except Exception:
            return None
