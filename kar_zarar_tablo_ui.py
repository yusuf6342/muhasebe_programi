"""Eski giriş görünümünün yerine dönemsel kâr/zarar tablosu."""

from __future__ import annotations

import json
import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ana_panel_tema import (
    ACIK_BG,
    BEYAZ,
    LACIVERT,
    METIN,
    PASIF,
    UYARI,
    para_tr,
)
from database.access import kar_izinli, maliyet_izinli
from database.giris_ozet_service import degisim_sayaci, subeler
from database.islem_saati import bugun_istanbul
from database.kar_zarar_tablo_service import (
    SATIRLAR,
    gider_gosterim_tutari,
    hucre_ayrinti,
    kar_zarar_tablosu,
)
from database.rapor_donem import tarih_tr
from database.session_manager import oturum
from ui_bg import arka_planda

_YESIL = "#0B6A3C"
_KIRMIZI = "#9B1C1C"
_CIZGI = "#1F2933"
_KOYU = "#0B1F33"
_ALT = "#F4F7FB"
_VURGU = {"brut_kar", "gider_oncesi", "toplam_gider", "sonuc"}
_YOKLAMA_MS = 2000


def _tercih_yolu() -> Path:
    return Path.home() / "AppData" / "Local" / "CinMuhasebe" / "kar_zarar_olcek.json"


def _olcek_oku() -> int:
    try:
        veri = json.loads(_tercih_yolu().read_text(encoding="utf-8"))
        return max(0, min(4, int(veri.get("ek", 0))))
    except Exception:  # noqa: BLE001
        return 0


def _olcek_yaz(ek: int) -> None:
    yol = _tercih_yolu()
    try:
        yol.parent.mkdir(parents=True, exist_ok=True)
        yol.write_text(json.dumps({"ek": ek}), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _para(tutar) -> str:
    if tutar is None:
        return "—"
    return para_tr(tutar)


class KarZararTablosu(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BEYAZ)
        self.app = app
        self._istek = 0
        self._tablo = None
        self._son_basarili = None
        self._sayac = None
        self._olcek = _olcek_oku()
        self._tam = False
        self._secili = None
        self._kapali = False
        self._subeler = {"Tümü": None}
        self._kur()
        self.bind("<Destroy>", self._kapan, add="+")
        self.after(40, lambda: self.yenile(zorla=True))
        self._yokla_id = self.after(_YOKLAMA_MS, self._yokla)

    def _punto(self, taban: int) -> int:
        return taban + self._olcek

    def _kur(self):
        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(fill="x")
        tk.Label(
            ust,
            text="KÂR / ZARAR TABLOSU",
            bg=LACIVERT,
            fg=BEYAZ,
            font=("Segoe UI", self._punto(20), "bold"),
        ).pack(anchor="w", padx=16, pady=(10, 0))
        tk.Label(
            ust,
            text="Kayıtlı satış, maliyet, gelir ve giderlere göre dönem sonucu",
            bg=LACIVERT,
            fg="#E8EEF4",
            font=("Segoe UI", self._punto(12), "bold"),
        ).pack(anchor="w", padx=16, pady=(0, 10))

        serit = tk.Frame(self, bg=ACIK_BG)
        serit.pack(fill="x", padx=8, pady=6)
        tk.Label(serit, text="Rapor tarihi", bg=ACIK_BG, fg=METIN, font=("Segoe UI", 11, "bold")).pack(
            side="left"
        )
        self.tarih_e = ttk.Entry(serit, width=12)
        self.tarih_e.insert(0, tarih_tr(bugun_istanbul()))
        self.tarih_e.pack(side="left", padx=4)
        self.tarih_e.bind("<Return>", lambda _e: self.yenile(zorla=True))
        tk.Label(serit, text="Şube", bg=ACIK_BG, fg=METIN, font=("Segoe UI", 11, "bold")).pack(
            side="left", padx=(10, 0)
        )
        self.sube_cb = ttk.Combobox(serit, values=["Tümü"], state="readonly", width=16)
        self.sube_cb.set("Tümü")
        self.sube_cb.pack(side="left", padx=4)
        try:
            for sid, ad in subeler():
                self._subeler[ad] = sid
            self.sube_cb.configure(values=list(self._subeler))
        except Exception:  # noqa: BLE001
            pass
        self.sube_cb.bind("<<ComboboxSelected>>", lambda _e: self.yenile(zorla=True))
        tk.Label(serit, text="Yöntem", bg=ACIK_BG, fg=METIN, font=("Segoe UI", 11, "bold")).pack(
            side="left", padx=(10, 0)
        )
        self.yontem_cb = ttk.Combobox(
            serit,
            values=["FIFO", "SON ALIŞ FİYATI", "ORTALAMA ALIŞ FİYATI", "AĞIRLIKLI ORTALAMA ALIŞ FİYATI"],
            state="readonly",
            width=28,
        )
        self.yontem_cb.set("FIFO")
        self.yontem_cb.pack(side="left", padx=4)
        self.yontem_cb.bind("<<ComboboxSelected>>", lambda _e: self.yenile(zorla=True))

        dugmeler = tk.Frame(self, bg=ACIK_BG)
        dugmeler.pack(fill="x", padx=8)
        for metin, komut in (
            ("Yenile", lambda: self.yenile(zorla=True)),
            ("Ayrıntı", self._ayrinti),
            ("Excel", self._excel),
            ("PDF / Yazdır", self._pdf),
            ("Tam Ekran", self._tam_ekran),
            ("Yazıyı büyüt", self._buyut),
            ("Giriş Ekranına Dön", self._girise_don),
        ):
            tk.Button(
                dugmeler,
                text=metin,
                command=komut,
                bg=LACIVERT,
                fg=BEYAZ,
                relief="flat",
                padx=10,
                pady=4,
                font=("Segoe UI", 10, "bold"),
                cursor="hand2",
            ).pack(side="left", padx=3, pady=3)

        self.bilgi = tk.Label(
            self,
            text="",
            bg=BEYAZ,
            fg=METIN,
            font=("Segoe UI", 11, "bold"),
            anchor="w",
            justify="left",
        )
        self.bilgi.pack(fill="x", padx=12, pady=(4, 2))
        self.uyari = tk.Label(
            self, text="", bg=BEYAZ, fg=UYARI, font=("Segoe UI", 11, "bold"), anchor="w", justify="left"
        )
        self.uyari.pack(fill="x", padx=12)
        kaynak = tk.Frame(self, bg=BEYAZ)
        kaynak.pack(fill="x", padx=12)
        tk.Label(
            kaynak,
            text="Brüt kâr kaynağı: Satış Kâr Analizi",
            bg=BEYAZ,
            fg=LACIVERT,
            font=("Segoe UI", 11, "bold"),
            cursor="hand2",
        ).pack(side="left")
        gelir_lbl = tk.Label(
            kaynak,
            text="Diğer gelir kaynağı: Gelir Tablosu",
            bg=BEYAZ,
            fg=LACIVERT,
            font=("Segoe UI", 11, "bold", "underline"),
            cursor="hand2",
        )
        gelir_lbl.pack(side="left", padx=16)
        gelir_lbl.bind("<Button-1>", lambda _e: self._gelir_tablosu_ac())
        tk.Label(kaynak, text="Tutarlar: TL", bg=BEYAZ, fg=METIN, font=("Segoe UI", 11, "bold")).pack(
            side="right"
        )

        self.izgara = tk.Frame(self, bg=_CIZGI)
        self.izgara.pack(fill="both", expand=True, padx=8, pady=8)
        self._iskelet()

    def _iskelet(self):
        for w in self.izgara.winfo_children():
            w.destroy()
        tk.Label(
            self.izgara,
            text="Hesaplanıyor…",
            bg=BEYAZ,
            fg=LACIVERT,
            font=("Segoe UI", self._punto(16), "bold"),
        ).pack(expand=True)

    def _kapan(self, _e=None):
        self._kapali = True
        if getattr(self, "_yokla_id", None):
            try:
                self.after_cancel(self._yokla_id)
            except tk.TclError:
                pass

    def _tarih(self) -> date:
        ham = self.tarih_e.get().strip()
        for bicim in ("%d.%m.%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(ham, bicim).date()
            except ValueError:
                continue
        raise ValueError("Rapor tarihi GG.AA.YYYY olmalı.")

    def yenile(self, zorla: bool = False):
        if self._kapali or not self.winfo_exists():
            return
        if not (maliyet_izinli() and kar_izinli()):
            self.uyari.configure(text="Kâr ve maliyet görme yetkisi yok. Tutarlar gösterilmez.")
            return
        try:
            rapor = self._tarih()
        except ValueError as hata:
            messagebox.showwarning("Rapor tarihi", str(hata), parent=self)
            return
        if rapor > bugun_istanbul():
            messagebox.showwarning("Rapor tarihi", "Rapor tarihi bugünden sonra olamaz.", parent=self)
            return
        sube = self._subeler.get(self.sube_cb.get())
        yontem = self.yontem_cb.get() or "FIFO"
        self._istek += 1
        istek = self._istek
        self.bilgi.configure(text="Hesaplanıyor… Izgara yerinde.")
        if self._tablo is None:
            self._iskelet()

        def _yukle():
            return kar_zarar_tablosu(rapor, maliyet_yontemi=yontem, sube_id=sube)

        def _ok(veri):
            if self._kapali or istek != self._istek or not self.winfo_exists():
                return
            self._tablo = veri
            self._son_basarili = datetime.now()
            self._sayac = degisim_sayaci()
            self._ciz()

        def _err(hata):
            if self._kapali or istek != self._istek or not self.winfo_exists():
                return
            self.uyari.configure(
                text=f"Hesaplanamadı: {hata}. Önceki rakam güncel sonuç olarak gösterilmez."
            )
            if self._son_basarili is None:
                self._iskelet()

        arka_planda(self, _yukle, on_ok=_ok, on_err=_err)

    def _yokla(self):
        if self._kapali or not self.winfo_exists():
            return
        try:
            if self._sayac is not None and degisim_sayaci() != self._sayac:
                self.yenile(zorla=True)
            bugun = bugun_istanbul()
            if self.tarih_e.get().strip() == tarih_tr(getattr(self, "_izlenen_gun", bugun)):
                if getattr(self, "_izlenen_gun", bugun) != bugun and self._tarih() == self._izlenen_gun:
                    self.tarih_e.delete(0, "end")
                    self.tarih_e.insert(0, tarih_tr(bugun))
                    self.yenile(zorla=True)
            self._izlenen_gun = bugun
        except Exception:  # noqa: BLE001
            pass
        self._yokla_id = self.after(_YOKLAMA_MS, self._yokla)

    def _hucre_metin(self, hucre: dict) -> tuple[str, str]:
        tur = hucre.get("tur")
        tutar = hucre.get("tutar")
        if tur == "oran":
            if tutar is None:
                return "—", METIN
            return f"%{para_tr(tutar)}", METIN
        if tutar is None:
            return "— / Hesaplanamadı", UYARI
        if tur == "gider":
            goster = gider_gosterim_tutari(tutar)
            renk = _KIRMIZI if goster < 0 else (_YESIL if goster > 0 else METIN)
            metin = _para(goster)
            if hucre.get("kismi"):
                metin += "  Kısmi"
            return metin, renk
        renk = METIN
        if tur in ("kar", "sonuc"):
            if tutar > 0:
                renk = _YESIL
            elif tutar < 0:
                renk = _KIRMIZI
        metin = _para(tutar)
        if hucre.get("kismi"):
            metin += "  Kısmi"
        return metin, renk

    def _ciz(self):
        veri = self._tablo
        if not veri:
            return
        for w in self.izgara.winfo_children():
            w.destroy()
        firma = oturum.firma_unvan or ""
        zaman = self._son_basarili.strftime("%d.%m.%Y %H:%M") if self._son_basarili else "—"
        self.bilgi.configure(
            text=(
                f"{firma}  ·  {tarih_tr(veri['rapor_tarihi'])} tarihi itibarıyla  ·  "
                f"Maliyet yöntemi: {veri['maliyet_yontemi']}  ·  Son güncelleme: {zaman}"
            )
        )
        uyarilar = []
        for d in veri["donemler"]:
            uyarilar.extend(d.get("uyarilar") or [])
            if d.get("tamamlanmamis"):
                uyarilar.append(
                    f"{d['baslik']} takvim aralığı {d['takvim']}; tutarlar rapor tarihi itibarıyla gerçekleşenlerdir."
                )
        self.uyari.configure(text="  ".join(dict.fromkeys(uyarilar)))

        tuval = tk.Canvas(self.izgara, bg=BEYAZ, highlightthickness=0)
        dikey = ttk.Scrollbar(self.izgara, orient="vertical", command=tuval.yview)
        yatay = ttk.Scrollbar(self.izgara, orient="horizontal", command=tuval.xview)
        tuval.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
        tuval.grid(row=0, column=0, sticky="nsew")
        dikey.grid(row=0, column=1, sticky="ns")
        yatay.grid(row=1, column=0, sticky="ew")
        self.izgara.rowconfigure(0, weight=1)
        self.izgara.columnconfigure(0, weight=1)

        govde = tk.Frame(tuval, bg=_CIZGI)
        pencere = tuval.create_window((0, 0), window=govde, anchor="nw")

        def _boyut(_e=None):
            tuval.configure(scrollregion=tuval.bbox("all"))

        govde.bind("<Configure>", _boyut)

        baslik_font = ("Segoe UI", self._punto(16), "bold")
        hucre_font = ("Segoe UI", self._punto(16), "bold")
        sonuc_font = ("Segoe UI", self._punto(20), "bold")
        satir_gen = 280
        donem_gen = 168
        yuk = 46

        def _kutu(parent, r, c, metin, *, bg, fg, font, anchor, gen, kalin):
            cerceve = tk.Frame(
                parent,
                bg=bg,
                highlightthickness=kalin,
                highlightbackground=_KOYU if kalin >= 2 else _CIZGI,
                width=gen,
                height=yuk if r else yuk + 18,
            )
            cerceve.grid(row=r, column=c, sticky="nsew")
            cerceve.grid_propagate(False)
            lbl = tk.Label(
                cerceve,
                text=metin,
                bg=bg,
                fg=fg,
                font=font,
                anchor=anchor,
                justify="left" if anchor == "w" else "center",
                padx=8,
            )
            lbl.pack(fill="both", expand=True)
            return lbl

        _kutu(
            govde, 0, 0, "Satır", bg=LACIVERT, fg=BEYAZ, font=baslik_font, anchor="w", gen=satir_gen, kalin=2
        )
        for c, donem in enumerate(veri["donemler"], start=1):
            ek = "\n" + donem["takvim"]
            if donem.get("tamamlanmamis"):
                ek += "\nrapor tarihine kadar"
            _kutu(
                govde,
                0,
                c,
                donem["baslik"] + ek,
                bg=LACIVERT,
                fg=BEYAZ,
                font=baslik_font,
                anchor="center",
                gen=donem_gen,
                kalin=2,
            )

        for r, (anahtar, etiket, _tur) in enumerate(SATIRLAR, start=1):
            zemin = BEYAZ if r % 2 else _ALT
            kalin = 3 if anahtar in _VURGU else 1
            font = sonuc_font if anahtar == "sonuc" else hucre_font
            _kutu(
                govde, r, 0, etiket, bg=zemin, fg=METIN, font=font, anchor="w", gen=satir_gen, kalin=kalin
            )
            for c, donem in enumerate(veri["donemler"], start=1):
                hucre = donem["satir"]["hucreler"][anahtar]
                metin, renk = self._hucre_metin(hucre)
                lbl = _kutu(
                    govde,
                    r,
                    c,
                    metin,
                    bg=zemin,
                    fg=renk,
                    font=font,
                    anchor="e",
                    gen=donem_gen,
                    kalin=kalin,
                )
                lbl.bind(
                    "<Double-Button-1>",
                    lambda _e, s=anahtar, d=donem["anahtar"]: self._ayrinti(s, d),
                )
                lbl.bind("<Button-1>", lambda _e, s=anahtar, d=donem["anahtar"]: self._sec(s, d))

        def _teker(event):
            if event.state & 0x0001:
                tuval.xview_scroll(int(-1 * (event.delta / 120)), "units")
            else:
                tuval.yview_scroll(int(-1 * (event.delta / 120)), "units")

        tuval.bind("<Enter>", lambda _e: tuval.bind_all("<MouseWheel>", _teker))
        tuval.bind("<Leave>", lambda _e: tuval.unbind_all("<MouseWheel>"))
        self._tuval = tuval
        self._pencere = pencere

    def _sec(self, satir, donem):
        self._secili = (satir, donem)

    def _ayrinti(self, satir=None, donem=None):
        if not self._tablo:
            return
        if satir is None or donem is None:
            if not self._secili:
                messagebox.showinfo("Ayrıntı", "Önce bir hücre seçin veya çift tıklayın.", parent=self)
                return
            satir, donem = self._secili
        paket = hucre_ayrinti(self._tablo, satir, donem)
        win = tk.Toplevel(self)
        win.title("Kâr / Zarar ayrıntısı")
        win.geometry("920x520")
        tk.Label(
            win,
            text=paket.get("formul") or "",
            bg=BEYAZ,
            fg=METIN,
            font=("Segoe UI", 12, "bold"),
            wraplength=880,
            justify="left",
        ).pack(fill="x", padx=10, pady=8)
        if paket.get("uyarilar"):
            tk.Label(
                win,
                text="\n".join(paket["uyarilar"]),
                bg=BEYAZ,
                fg=UYARI,
                font=("Segoe UI", 11, "bold"),
                wraplength=880,
                justify="left",
            ).pack(fill="x", padx=10)
        kolon = ("tur", "belge", "tarih", "ad", "tutar")
        tablo = ttk.Treeview(win, columns=kolon, show="headings", height=16)
        for k, b in zip(kolon, ("Tür", "Belge", "Tarih", "Cari / hesap", "Tutar")):
            tablo.heading(k, text=b)
            tablo.column(k, width=140 if k != "ad" else 260)
        tablo.pack(fill="both", expand=True, padx=10, pady=8)
        for s in paket.get("satirlar") or []:
            tutar = s.get("tutar")
            if tutar is None:
                tutar = s.get("net") if satir == "net_satis" else (
                    s.get("maliyet") if satir == "satis_maliyeti" else s.get("kar")
                )
            tarih = s.get("tarih")
            tablo.insert(
                "",
                "end",
                values=(
                    s.get("belge_turu") or "",
                    s.get("belge_no") or "",
                    tarih.strftime("%d.%m.%Y") if hasattr(tarih, "strftime") else (tarih or ""),
                    s.get("cari") or s.get("urun") or s.get("aciklama") or "",
                    "" if tutar is None else para_tr(tutar),
                ),
            )
        alt = tk.Frame(win, bg=BEYAZ)
        alt.pack(fill="x", padx=10, pady=8)
        if satir in ("net_satis", "satis_maliyeti", "brut_kar"):
            tk.Button(
                alt,
                text="Satış Kâr Analizi",
                command=lambda: self._kar_analizi_ac(paket["baslangic"], paket["bitis"]),
            ).pack(side="left")
        if satir in ("diger_gelir", "faaliyet", "finansman", "diger_gider", "toplam_gider", "gider_oncesi", "sonuc"):
            tk.Button(
                alt,
                text="Gelir Tablosu",
                command=lambda: self._gelir_tablosu_ac(paket["baslangic"], paket["bitis"]),
            ).pack(side="left", padx=8)

    def _kar_analizi_ac(self, bas, bit):
        from satis_kar_analiz_ui import satis_kar_analizi_goster

        satis_kar_analizi_goster(
            self.app,
            baslangic=bas,
            bitis=bit,
            maliyet_yontemi=self.yontem_cb.get() or "FIFO",
        )

    def _gelir_tablosu_ac(self, bas=None, bit=None):
        from gelir_tablosu_ui import gelir_tablosu_sayfasi_goster

        if bas is None and self._tablo:
            bas = self._tablo["rapor_tarihi"]
            bit = self._tablo["rapor_tarihi"]
        gelir_tablosu_sayfasi_goster(self.app, baslangic=bas, bitis=bit)

    def _girise_don(self):
        from giris_paneli_ui import giris_paneli_goster

        giris_paneli_goster(self.app)

    def _buyut(self):
        self._olcek = 0 if self._olcek >= 4 else self._olcek + 1
        _olcek_yaz(self._olcek)
        if self._tablo:
            self._ciz()

    def _tam_ekran(self):
        self._tam = not self._tam
        try:
            self.app.attributes("-fullscreen", self._tam)
        except tk.TclError:
            pass
        if self._tablo:
            self._ciz()

    def _excel(self):
        if not self._tablo:
            return
        yol = filedialog.asksaveasfilename(
            parent=self, defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")]
        )
        if not yol:
            return
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

        wb = Workbook()
        ws = wb.active
        ws.title = "Kar Zarar"
        ws["A1"] = "KÂR / ZARAR TABLOSU"
        ws["A2"] = (
            f"{oturum.firma_unvan or ''} · {tarih_tr(self._tablo['rapor_tarihi'])} · "
            f"{self._tablo['maliyet_yontemi']} · Tutarlar: TL · Vergi öncesi"
        )
        ince = Side(style="thin", color="1F2933")
        kalin = Side(style="medium", color="0B1F33")
        ws.cell(4, 1, "Satır")
        for c, donem in enumerate(self._tablo["donemler"], start=2):
            ws.cell(4, c, f"{donem['baslik']} {donem['takvim']}")
        for r, (anahtar, etiket, tur) in enumerate(SATIRLAR, start=5):
            ws.cell(r, 1, etiket)
            for c, donem in enumerate(self._tablo["donemler"], start=2):
                hucre = donem["satir"]["hucreler"][anahtar]
                tutar = hucre.get("tutar")
                hucre_ws = ws.cell(r, c)
                if tutar is None:
                    hucre_ws.value = None
                elif tur == "gider":
                    hucre_ws.value = float(gider_gosterim_tutari(tutar))
                    hucre_ws.number_format = '#,##0.00'
                elif tur == "oran":
                    hucre_ws.value = float(Decimal(str(tutar)) / Decimal("100"))
                    hucre_ws.number_format = "0.00%"
                else:
                    hucre_ws.value = float(tutar)
                    hucre_ws.number_format = '#,##0.00'
                hucre_ws.font = Font(bold=True, size=12, color="9B1C1C" if tur == "gider" else "172B4D")
            for c in range(1, 8):
                ws.cell(r, c).border = Border(
                    left=kalin if anahtar in _VURGU else ince,
                    right=kalin if anahtar in _VURGU else ince,
                    top=kalin if anahtar in _VURGU else ince,
                    bottom=kalin if anahtar in _VURGU else ince,
                )
                ws.cell(r, c).alignment = Alignment(horizontal="right" if c > 1 else "left")
        for c in range(1, 8):
            ws.cell(4, c).font = Font(bold=True, color="FFFFFF", size=12)
            ws.cell(4, c).fill = PatternFill("solid", fgColor="102A43")
        ws.column_dimensions["A"].width = 52
        wb.save(yol)

    def _pdf(self):
        if not self._tablo:
            return
        yol = filedialog.asksaveasfilename(
            parent=self, defaultextension=".pdf", filetypes=[("PDF", "*.pdf")]
        )
        if not yol:
            return
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        yazi = "Times-Bold"
        try:
            pdfmetrics.registerFont(TTFont("CinSegoe", r"C:\Windows\Fonts\segoeui.ttf"))
            pdfmetrics.registerFont(TTFont("CinSegoeBold", r"C:\Windows\Fonts\segoeuib.ttf"))
            yazi = "CinSegoeBold"
        except Exception:  # noqa: BLE001
            yazi = "Times-Bold"

        doc = SimpleDocTemplate(yol, pagesize=landscape(A4), leftMargin=18, rightMargin=18, topMargin=18, bottomMargin=18)
        stil = getSampleStyleSheet()
        stil.add(ParagraphStyle(name="KzBaslik", fontName=yazi, fontSize=16, leading=20))
        stil.add(ParagraphStyle(name="KzGovde", fontName=yazi, fontSize=9, leading=12))
        veri = [["Satır"] + [f"{d['baslik']}\n{d['takvim']}" for d in self._tablo["donemler"]]]
        for anahtar, etiket, _tur in SATIRLAR:
            satir = [etiket]
            for donem in self._tablo["donemler"]:
                metin, _renk = self._hucre_metin(donem["satir"]["hucreler"][anahtar])
                satir.append(metin.replace("  Kısmi", "\nKısmi"))
            veri.append(satir)
        tablo = Table(veri, repeatRows=1)
        komut = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#102A43")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, -1), yazi),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.8, colors.HexColor("#1F2933")),
            ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("BACKGROUND", (0, 1), (-1, -1), colors.white),
        ]
        for i, (anahtar, _e, tur) in enumerate(SATIRLAR, start=1):
            if tur == "gider":
                komut.append(("TEXTCOLOR", (1, i), (-1, i), colors.HexColor("#9B1C1C")))
            if anahtar in _VURGU:
                komut.append(("BOX", (0, i), (-1, i), 1.6, colors.HexColor("#0B1F33")))
        tablo.setStyle(TableStyle(komut))
        doc.build(
            [
                Paragraph("KÂR / ZARAR TABLOSU", stil["KzBaslik"]),
                Paragraph(
                    f"{oturum.firma_unvan or ''} · {tarih_tr(self._tablo['rapor_tarihi'])} tarihi itibarıyla · "
                    f"Tutarlar: TL · Vergi öncesi · {self._tablo['maliyet_yontemi']}",
                    stil["KzGovde"],
                ),
                tablo,
            ]
        )
        try:
            import os

            os.startfile(yol)  # noqa: S606 — kullanıcı seçtiği çıktıyı açar
        except Exception:  # noqa: BLE001
            messagebox.showinfo("PDF", f"Kaydedildi: {yol}", parent=self)


def kar_zarar_tablosu_goster(app) -> None:
    if not (maliyet_izinli() and kar_izinli()):
        messagebox.showwarning(
            "Yetki",
            "Kâr/zarar tablosu için maliyet ve kâr görme yetkisi gerekir.",
            parent=app,
        )
        return
    mevcut = getattr(app, "_kar_zarar_tablosu", None)
    if mevcut is not None:
        try:
            if mevcut.winfo_exists() and mevcut.master == app.icerik:
                mevcut.yenile(zorla=True)
                return
        except tk.TclError:
            pass
    for w in app.icerik.winfo_children():
        w.destroy()
    panel = KarZararTablosu(app.icerik, app)
    panel.pack(fill="both", expand=True)
    app._kar_zarar_tablosu = panel
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: kar_zarar_tablosu_goster(app))
    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk:
        kabuk.durum_guncelle()
