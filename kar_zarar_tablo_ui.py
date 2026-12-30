"""Eski giriş görünümünün yerine dönemsel kâr/zarar tablosu."""

from __future__ import annotations

import json
import logging
import queue
import time
import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

from ana_panel_tema import ACIK_BG, BEYAZ, LACIVERT, METIN, PASIF, SARI, UYARI
from database.access import kar_izinli, maliyet_izinli
from database.giris_ozet_service import degisim_sayaci, subeler
from database.islem_saati import bugun_istanbul
from database.kar_zarar_tablo_service import (
    SATIRLAR,
    IptalEdildi,
    ayrinti_saatleri,
    gider_gosterim_tutari,
    hucre_ayrinti,
    kar_zarar_tablosu,
    onbellegi_temizle,
    oturum_kapsami,
)
from database.kar_zarar_izleme import kar_zarar_imzasi
from database.rapor_donem import alti_donem, aralik_tr, tarih_tr
from database.session_manager import oturum
from ui_bg import arka_planda

_LOG = logging.getLogger("cin_muhasebe.branding.kar_zarar")

_YESIL = "#0B6A3C"
_KIRMIZI = "#9B1C1C"
_NOTR = "#2F3B4A"
_CIZGI = "#8A9BB0"
_KOYU = "#0B1F33"
_ALT = "#F4F7FB"
_ARA = "#E6EEF8"
_SONUC = "#FFF4CC"
_SECIM = "#DCEBFF"
_SECIM_CIZGI = "#2F6FD0"
_KEHRIBAR_BG = "#FDE7B0"
_KEHRIBAR_FG = "#6B4300"
_ARA_TOPLAM = {"brut_kar", "gider_oncesi", "toplam_gider"}
_YOKLAMA_MS = 2000
_IMZA_SN = 8.0
_YENIDEN_DENEME_SN = 10
_AZAMI_OTOMATIK_DENEME = 3
_ZAMAN_ASIMI_SN = 300
_NOT = "Güncel dönemler rapor tarihine kadar gerçekleşenleri içerir."
_FONT = "Segoe UI"
_YARI = "Segoe UI Semibold"


def _baglanti_hatasi_mi(hata: BaseException) -> bool:
    metin = f"{type(hata).__name__}: {hata}".casefold()
    if "no such " in metin or "database is locked" in metin:
        return False
    return any(x in metin for x in (
        "operationalerror", "interfaceerror", "server closed the connection", "connection refused",
        "connection timeout", "terminating connection", "the database system is", "queuepool",
        "connection failed", "ssl connection has been closed", "could not connect",
    ))


def _baglanti_var_mi() -> bool:
    from sqlalchemy import text

    from database.database import get_session

    with get_session() as session:
        session.execute(text("SELECT 1"))
    return True


def _tercih_yolu() -> Path:
    return Path.home() / "AppData" / "Local" / "CinMuhasebe" / "kar_zarar_olcek.json"


def _kullanici_anahtari() -> str:
    return str(getattr(oturum, "kullanici_adi", None) or getattr(oturum, "user_id", None) or "varsayilan")


def _tercih_oku() -> dict:
    try:
        veri = json.loads(_tercih_yolu().read_text(encoding="utf-8"))
        return veri if isinstance(veri, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _olcek_oku() -> int:
    veri = _tercih_oku()
    try:
        return max(0, min(4, int((veri.get("kullanicilar") or {}).get(_kullanici_anahtari(), 0))))
    except (TypeError, ValueError):
        return 0


def _olcek_yaz(ek: int) -> None:
    yol = _tercih_yolu()
    veri = _tercih_oku()
    kullanicilar = dict(veri.get("kullanicilar") or {})
    kullanicilar[_kullanici_anahtari()] = ek
    try:
        yol.parent.mkdir(parents=True, exist_ok=True)
        yol.write_text(json.dumps({"kullanicilar": kullanicilar}), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _para(tutar) -> str:
    if tutar is None:
        return "—"
    v = Decimal(str(tutar))
    if v == 0:
        v = abs(v)
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def gosterim_degeri(hucre: dict) -> Decimal | None:
    tutar = hucre.get("tutar")
    if tutar is None:
        return None
    return gider_gosterim_tutari(tutar) if hucre.get("tur") == "gider" else Decimal(str(tutar))


def hucre_gorunumu(hucre: dict, *, eski: bool = False) -> tuple[str, str, str]:
    """(tutar metni, renk, durum etiketi)."""
    tur = hucre.get("tur")
    deger = gosterim_degeri(hucre)
    kismi = bool(hucre.get("kismi"))
    etiket = "Kısmi" if kismi else ("Eski" if eski else "")
    if hucre.get("hata"):
        return "—", _NOTR, "Hesaplanamadı"
    if deger is None:
        return "—", _NOTR, etiket if tur == "oran" else "Hesaplanamadı"
    if tur == "oran":
        return f"%{_para(deger)}", (_KIRMIZI if deger < 0 else METIN), etiket
    renk = METIN
    if tur == "gider":
        if deger < 0:
            renk = _KIRMIZI
        elif deger > 0:
            renk = _NOTR if etiket else _YESIL
        else:
            renk = _NOTR
    elif tur in ("kar", "sonuc"):
        if deger < 0:
            renk = _KIRMIZI
        elif deger > 0 and not etiket:
            renk = _YESIL
        else:
            renk = _NOTR
    elif deger < 0:
        renk = _KIRMIZI
    return _para(deger), renk, etiket


def _sar(metin: str, font, genislik: int) -> list[str]:
    satirlar: list[str] = []
    simdiki = ""
    for kelime in metin.split():
        aday = f"{simdiki} {kelime}".strip()
        if simdiki and font.measure(aday) > genislik:
            satirlar.append(simdiki)
            simdiki = kelime
        else:
            simdiki = aday
    if simdiki:
        satirlar.append(simdiki)
    return satirlar or [""]


def _kapsam_metni(tablo: dict, sube_adi: str = "") -> str:
    sube = sube_adi or ("Tüm şubeler" if tablo.get("sube_id") is None else f"Şube {tablo['sube_id']}")
    return (f"{oturum.firma_unvan or ''} · {sube} · {tarih_tr(tablo['rapor_tarihi'])} tarihi itibarıyla · "
            f"Maliyet: {tablo['maliyet_yontemi']} · TL · Vergi öncesi")


def _uyari_listesi(tablo: dict) -> list[str]:
    out = []
    for d in tablo["donemler"]:
        for u in list(d.get("uyarilar") or []) + list(d.get("notlar") or []):
            out.append(f"{d['baslik']}: {u}")
    return out


def excel_yaz(tablo: dict, yol: str, *, sube_adi: str = "") -> None:
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "Kar Zarar"
    ws["A1"] = "KÂR / ZARAR TABLOSU"
    ws["A1"].font = Font(bold=True, size=14, color="102A43")
    ws["A2"] = _kapsam_metni(tablo, sube_adi)
    ws["A3"] = _NOT
    ince = Side(style="thin", color="8A9BB0")
    kalin = Side(style="medium", color="0B1F33")
    ws.cell(4, 1, "Kalem")
    for c, donem in enumerate(tablo["donemler"], start=2):
        ws.cell(4, c, f"{donem['baslik']}\n{donem['takvim']}")
    for c in range(1, 8):
        h = ws.cell(4, c)
        h.font = Font(bold=True, color="FFFFFF", size=11)
        h.fill = PatternFill("solid", fgColor="102A43")
        h.alignment = Alignment(horizontal="left" if c == 1 else "center", vertical="center", wrap_text=True)
    ws.row_dimensions[4].height = 32
    durumlar = []
    for r, (anahtar, etiket, tur) in enumerate(SATIRLAR, start=5):
        zemin = "FFF4CC" if anahtar == "sonuc" else ("E6EEF8" if anahtar in _ARA_TOPLAM else
                                                      ("FFFFFF" if r % 2 else "F4F7FB"))
        ws.cell(r, 1, etiket).font = Font(bold=True, size=11, color="172B4D")
        for c, donem in enumerate(tablo["donemler"], start=2):
            hucre = donem["satir"]["hucreler"][anahtar]
            deger = gosterim_degeri(hucre)
            _m, renk, durum = hucre_gorunumu(hucre)
            h = ws.cell(r, c)
            if deger is not None:
                if tur == "oran":
                    h.value = float(deger / Decimal("100"))
                    h.number_format = "0.00%"
                else:
                    h.value = float(deger)
                    h.number_format = "#,##0.00"
            h.font = Font(bold=True, size=12 if anahtar == "sonuc" else 11, color=renk.lstrip("#"))
            if durum or (deger is None and hucre.get("neden")):
                neden = " ".join(hucre.get("nedenler") or [hucre.get("neden") or ""])
                durumlar.append((etiket, donem["baslik"], durum or "Hesaplanmadı", neden))
                h.comment = Comment(f"{durum or 'Hesaplanmadı'}: {neden}", "Cin Muhasebe")
        for c in range(1, 8):
            h = ws.cell(r, c)
            h.fill = PatternFill("solid", fgColor=zemin)
            h.border = Border(left=ince, right=ince, bottom=ince, top=kalin if anahtar == "sonuc" else ince)
            h.alignment = Alignment(horizontal="right" if c > 1 else "left", vertical="center", wrap_text=c == 1)
    ws.column_dimensions["A"].width = 46
    for harf in "BCDEFG":
        ws.column_dimensions[harf].width = 22
    ws.freeze_panes = "B5"
    ds = wb.create_sheet("Veri Durumu")
    ds.append(["Kalem", "Dönem", "Durum", "Açıklama"])
    for satir in durumlar:
        ds.append(list(satir))
    if not durumlar:
        ds.append(["", "", "Tam", "Bütün hücreler doğrulandı."])
    for harf, gen in zip("ABCD", (46, 14, 16, 110)):
        ds.column_dimensions[harf].width = gen
    ds.append([])
    ds.append(["Dönem", "Takvim aralığı", "Hesap aralığı"])
    for d in tablo["donemler"]:
        ds.append([d["baslik"], d["takvim"], aralik_tr(d["hesap_baslangic"], d["hesap_bitis"])])
    wb.save(yol)


def pdf_yaz(tablo: dict, yol: str, *, sube_adi: str = "") -> None:
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    yazi, duz = "Helvetica-Bold", "Helvetica"
    try:
        pdfmetrics.registerFont(TTFont("CinSegoe", r"C:\Windows\Fonts\segoeui.ttf"))
        pdfmetrics.registerFont(TTFont("CinSegoeBold", r"C:\Windows\Fonts\segoeuib.ttf"))
        yazi, duz = "CinSegoeBold", "CinSegoe"
    except Exception:  # noqa: BLE001
        pass
    sayfa = landscape(A4)
    doc = SimpleDocTemplate(yol, pagesize=sayfa, leftMargin=20, rightMargin=20, topMargin=20, bottomMargin=20,
                            title="KÂR / ZARAR TABLOSU")
    baslik = ParagraphStyle("KzBaslik", fontName=yazi, fontSize=16, leading=20, textColor=colors.HexColor(LACIVERT))
    govde = ParagraphStyle("KzGovde", fontName=duz, fontSize=9.5, leading=12)
    kalem = ParagraphStyle("KzKalem", fontName=yazi, fontSize=9.5, leading=11.5, textColor=colors.HexColor(METIN))
    ust = ParagraphStyle("KzUst", fontName=yazi, fontSize=10, leading=12, textColor=colors.white, alignment=1)
    gen = sayfa[0] - 40
    kalem_gen = 170
    donem_gen = (gen - kalem_gen) / 6
    veri = [[Paragraph("Kalem", ParagraphStyle("KzK", parent=ust, alignment=0))] + [
        Paragraph(f"{escape(d['baslik'])}<br/><font size=8>{escape(d['takvim'])}</font>", ust)
        for d in tablo["donemler"]]]
    komut = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(LACIVERT)),
        ("FONTNAME", (0, 0), (-1, -1), yazi),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor(_CIZGI)),
        ("BOX", (0, 0), (-1, -1), 1.2, colors.HexColor(_KOYU)),
        ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    for i, (anahtar, etiket, _tur) in enumerate(SATIRLAR, start=1):
        zemin = _SONUC if anahtar == "sonuc" else (_ARA if anahtar in _ARA_TOPLAM else (BEYAZ if i % 2 else _ALT))
        komut.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor(zemin)))
        satir = [Paragraph(escape(etiket), kalem)]
        for c, donem in enumerate(tablo["donemler"], start=1):
            metin, renk, durum = hucre_gorunumu(donem["satir"]["hucreler"][anahtar])
            boyut = 10.5 if anahtar == "sonuc" else 9.5
            while boyut > 8 and pdfmetrics.stringWidth(metin, yazi, boyut) > donem_gen - 8:
                boyut -= 0.5
            stil = ParagraphStyle(f"h{i}{c}", fontName=yazi, fontSize=boyut, leading=boyut + 2, alignment=2,
                                  textColor=colors.HexColor(renk))
            ek = f'<br/><font size=7.5 color="{_KEHRIBAR_FG}">{escape(durum)}</font>' if durum else ""
            satir.append(Paragraph(escape(metin) + ek, stil))
        if anahtar == "sonuc":
            komut.append(("LINEABOVE", (0, i), (-1, i), 1.6, colors.HexColor(_KOYU)))
        veri.append(satir)
    t = Table(veri, colWidths=[kalem_gen] + [donem_gen] * 6, repeatRows=1)
    t.setStyle(TableStyle(komut))
    akis = [Paragraph("KÂR / ZARAR TABLOSU", baslik), Paragraph(escape(_kapsam_metni(tablo, sube_adi)), govde),
            Paragraph(escape(_NOT), govde), Spacer(1, 6), t]
    uyarilar = _uyari_listesi(tablo)
    if uyarilar:
        akis.append(Spacer(1, 8))
        akis.append(Paragraph("<b>Veri durumu</b>", govde))
        akis.extend(Paragraph(escape(u), govde) for u in uyarilar)
    doc.build(akis)


def kaynak_evrak_ac(parent, ac: dict | None) -> bool:
    ac = ac or {}
    modul, kimlik, belge = ac.get("modul"), ac.get("id"), ac.get("belge_no") or ""
    if not kimlik:
        messagebox.showinfo("Evrak", "Bu satır açılacak bir kaynak evrak değil.", parent=parent)
        return False
    try:
        if modul == "gelir_fis":
            from gelir_fisi_ui import gelir_fisi_onizle

            gelir_fisi_onizle(parent, belge, fis_id=int(kimlik))
        elif modul == "gider_fis":
            from belge_onizleme_ui import gider_fisi_onizle

            gider_fisi_onizle(parent, belge, fis_id=int(kimlik))
        elif modul == "hizmet_fatura":
            from hizmet_fatura_ui import HizmetFaturaDialog

            parent.wait_window(HizmetFaturaDialog(parent, fatura_id=int(kimlik)))
        elif modul == "satis_fatura":
            from app import SatisFaturasiDialog
            from database.satis_faturasi_service import SatisFaturasiService

            fatura = SatisFaturasiService.getir(int(kimlik))
            if fatura is None or (belge and (fatura.fatura_no or "") != belge):
                messagebox.showerror("Evrak", "Seçilen satış faturası bulunamadı.", parent=parent)
                return False
            parent.wait_window(SatisFaturasiDialog(parent, fatura=fatura))
        elif modul == "satis_iade":
            from app import SatisIadeFaturasiDialog
            from database.satis_iade_faturasi_service import SatisIadeFaturasiService

            iade = SatisIadeFaturasiService.getir(int(kimlik))
            if iade is None or (belge and (iade.iade_no or "") != belge):
                messagebox.showerror("Evrak", "Seçilen satış iadesi bulunamadı.", parent=parent)
                return False
            parent.wait_window(SatisIadeFaturasiDialog(parent, iade=iade))
        elif modul == "sarf_tuketim":
            from sarf_tuketim_ui import sarf_fisi_ac

            return sarf_fisi_ac(parent, int(kimlik), belge_no=belge)
        elif modul == "cari_dekont":
            from cari_dekont_ui import dekont_evragi_ac

            return dekont_evragi_ac(parent, int(kimlik), belge_no=belge)
        elif modul == "banka_dekont":
            from banka_dekont_ui import banka_dekont_belge_ac

            return bool(banka_dekont_belge_ac(parent, belge))
        else:
            messagebox.showinfo("Evrak", "Bu evrak türü bu listeden açılmıyor.", parent=parent)
            return False
    except Exception as exc:  # noqa: BLE001
        messagebox.showerror("Evrak", str(exc), parent=parent)
        return False
    return True


class KarZararTablosu(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BEYAZ)
        self.app = app
        self._istek = 0
        self._tablo = None
        self._gorunen = None
        self._kapsam = None
        self._kimlik = oturum_kapsami()
        self._son_basarili = None
        self._sayac = None
        self._olcek = _olcek_oku()
        self._tam = False
        self._secili = None
        self._kapali = False
        self._calisiyor = False
        self._is_suruyor = False
        self._bekleyen = None
        self._baglanti_koptu = False
        self._baglanti_sorgusu = False
        self._sonraki_deneme = 0.0
        self._otomatik_deneme = 0
        self._imza_sorgusu = False
        self._son_imza_zamani = 0.0
        self._subeler = {"Tümü": None}
        self._izlenen_gun = bugun_istanbul()
        self._ilerleme: queue.SimpleQueue = queue.SimpleQueue()
        self._donem_gorunum: dict[str, dict] = {}
        self._tanimlar = self._tanim(self._izlenen_gun)
        self._hata_metni = ""
        self._eski = False
        self._cizim_id = None
        self._ilerleme_id = None
        self._yokla_id = None
        self._ilk_id = None
        self._yerlesim = None
        self._kaydir_x = 0
        self._kaydir_y = 0
        self._fontlar: dict[tuple, tkfont.Font] = {}
        self._ipucu = None
        self._kur()
        self.bind("<Destroy>", self._kapan, add="+")
        self._ilk_id = self.after(20, lambda: self.yenile())
        self._yokla_id = self.after(_YOKLAMA_MS, self._yokla)

    @staticmethod
    def _tanim(gun: date) -> list[dict]:
        return [{**d, "takvim": aralik_tr(d["takvim_baslangic"], d["takvim_bitis"])} for d in alti_donem(gun)]

    # ------------------------------------------------------------------ kurulum
    def _dugme(self, parent, metin, komut, *, ana=False):
        return tk.Button(
            parent, text=metin, command=komut, cursor="hand2",
            bg=LACIVERT if ana else BEYAZ, fg=BEYAZ if ana else LACIVERT,
            activebackground="#1A3A56" if ana else _ARA, activeforeground=BEYAZ if ana else LACIVERT,
            relief="flat" if ana else "solid", bd=1, padx=9, pady=2, font=(_FONT, 10, "bold"),
        )

    def _baglanti(self, parent, metin, komut, *, bg=BEYAZ):
        lbl = tk.Label(parent, text=metin, bg=bg, fg="#1F5FBF", font=(_FONT, 10, "bold", "underline"),
                       cursor="hand2", takefocus=1)
        lbl.bind("<Button-1>", lambda _e: komut())
        lbl.bind("<Return>", lambda _e: komut())
        return lbl

    def _kur(self):
        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(fill="x")
        tk.Label(ust, text="KÂR / ZARAR TABLOSU", bg=LACIVERT, fg=BEYAZ, font=(_FONT, 15, "bold")).pack(
            side="left", padx=(12, 10), pady=3)
        tk.Label(ust, text="Kayıtlı satış, maliyet, gelir ve giderlere göre dönem sonucu", bg=LACIVERT,
                 fg="#E8EEF4", font=(_FONT, 10)).pack(side="left", pady=(4, 0))
        tk.Frame(self, bg=SARI, height=2).pack(fill="x")

        serit = tk.Frame(self, bg=ACIK_BG)
        serit.pack(fill="x")
        self._serit = serit
        serit.columnconfigure(2, weight=1)
        kontrol = tk.Frame(serit, bg=ACIK_BG)
        kontrol.grid(row=0, column=0, sticky="w", padx=(8, 4), pady=4)
        etiket = dict(bg=ACIK_BG, fg=METIN, font=(_FONT, 10, "bold"))
        tk.Label(kontrol, text="Rapor tarihi", **etiket).pack(side="left")
        self.tarih_e = ttk.Entry(kontrol, width=11)
        self.tarih_e.insert(0, tarih_tr(self._izlenen_gun))
        self.tarih_e.pack(side="left", padx=(4, 8))
        self.tarih_e.bind("<Return>", lambda _e: self.yenile())
        self.tarih_e.bind("<FocusOut>", lambda _e: self._tarih_degisti())
        tk.Label(kontrol, text="Şube", **etiket).pack(side="left")
        self.sube_cb = ttk.Combobox(kontrol, values=["Tümü"], state="readonly", width=12)
        self.sube_cb.set("Tümü")
        self.sube_cb.pack(side="left", padx=(4, 8))
        self.sube_cb.bind("<<ComboboxSelected>>", lambda _e: self.yenile())
        tk.Label(kontrol, text="Yöntem", **etiket).pack(side="left")
        self.yontem_cb = ttk.Combobox(
            kontrol, values=["FIFO", "SON ALIŞ FİYATI", "ORTALAMA ALIŞ FİYATI", "AĞIRLIKLI ORTALAMA ALIŞ FİYATI"],
            state="readonly", width=18)
        self.yontem_cb.set("FIFO")
        self.yontem_cb.pack(side="left", padx=4)
        self.yontem_cb.bind("<<ComboboxSelected>>", lambda _e: self.yenile())

        self._geri = self._dugme(serit, "Giriş Ekranına Dön", self._girise_don)
        self._geri.grid(row=0, column=3, sticky="e", padx=(6, 8), pady=4)
        dugmeler = tk.Frame(serit, bg=ACIK_BG)
        dugmeler.grid(row=0, column=1, sticky="w", padx=4, pady=4)
        self._dugmeler = dugmeler
        self._kontrol = kontrol
        for metin, komut, ana in (
            ("Yenile", self._elle_yenile, True),
            ("Ayrıntı", self._ayrinti, False),
            ("Excel", self._excel, False),
            ("PDF / Yazdır", self._pdf, False),
            ("Tam Ekran", self._tam_ekran, False),
            ("Yazıyı büyüt", self._buyut, False),
            ("Ekrana Sığdır", self._sigdir, False),
        ):
            self._dugme(dugmeler, metin, komut, ana=ana).pack(side="left", padx=2)
        serit.bind("<Configure>", self._serit_duzenle)

        kaynak = tk.Frame(self, bg=BEYAZ)
        kaynak.pack(fill="x", padx=10, pady=(3, 0))
        kucuk = dict(bg=BEYAZ, fg=METIN, font=(_FONT, 10))
        self.kapsam_lbl = tk.Label(kaynak, text="", **kucuk)
        self.kapsam_lbl.pack(side="left")
        tk.Label(kaynak, text="   Brüt kâr:", **kucuk).pack(side="left")
        self.kar_baglanti = self._baglanti(kaynak, "Satış Kâr Analizi", self._kar_kaynagi)
        self.kar_baglanti.pack(side="left", padx=(2, 8))
        tk.Label(kaynak, text="Gelir/gider:", **kucuk).pack(side="left")
        self.gelir_baglanti = self._baglanti(kaynak, "Gelir Tablosu", self._gelir_tablosu_ac)
        self.gelir_baglanti.pack(side="left", padx=2)

        durum = tk.Frame(self, bg=BEYAZ)
        durum.pack(fill="x", padx=10)
        self.bilgi = tk.Label(durum, text="", bg=BEYAZ, fg=METIN, font=(_FONT, 10, "bold"), anchor="w")
        self.bilgi.pack(side="left")
        self.eksik_baglanti = self._baglanti(durum, "Eksik Maliyet Ayrıntısı", self._eksik_maliyet)
        self.not_lbl = tk.Label(durum, text=_NOT, bg=BEYAZ, fg=PASIF, font=(_FONT, 10))
        self.not_lbl.pack(side="right")
        self.uyari = tk.Label(self, text="", bg=BEYAZ, fg=_KEHRIBAR_FG, font=(_FONT, 10, "bold"), anchor="w",
                              justify="left", cursor="hand2")
        self.uyari.bind("<Button-1>", lambda _e: self._uyarilari_goster())

        self.izgara = tk.Frame(self, bg=BEYAZ)
        self.izgara.pack(fill="both", expand=True, padx=8, pady=(3, 6))
        self.izgara.rowconfigure(0, weight=1)
        self.izgara.columnconfigure(0, weight=1)
        self._tuval = tk.Canvas(self.izgara, bg=BEYAZ, highlightthickness=0, takefocus=1)
        self._tuval.grid(row=0, column=0, sticky="nsew")
        self._dikey = ttk.Scrollbar(self.izgara, orient="vertical", command=self._y_komut)
        self._yatay = ttk.Scrollbar(self.izgara, orient="horizontal", command=self._x_komut)
        self.izgara.bind("<Configure>", self._boyut_degisti)
        self.bind("<Configure>", self._uyari_genislik, add="+")
        self._tuval.bind("<Button-1>", self._tik)
        self._tuval.bind("<Double-Button-1>", self._cift_tik)
        self._tuval.bind("<Return>", lambda _e: self._ayrinti())
        self._tuval.bind("<Motion>", self._hareket)
        self._tuval.bind("<Leave>", lambda _e: self._ipucu_kapat())
        self._tuval.bind("<MouseWheel>", self._teker)
        for tus, (dx, dy) in (("<Left>", (-1, 0)), ("<Right>", (1, 0)), ("<Up>", (0, -1)), ("<Down>", (0, 1))):
            self._tuval.bind(tus, lambda _e, a=dx, b=dy: self._secim_tasi(a, b))
        self._kapsam_yaz()
        self.bilgi.configure(text="0/6 dönem hazır · Bugün hesaplanıyor")

    def _serit_duzenle(self, e):
        gerek = self._kontrol.winfo_reqwidth() + self._dugmeler.winfo_reqwidth() + self._geri.winfo_reqwidth() + 40
        alt = e.width < gerek
        if alt == getattr(self, "_serit_alt", False):
            return
        self._serit_alt = alt
        if alt:
            self._dugmeler.grid(row=1, column=0, columnspan=4, sticky="w", padx=8, pady=(0, 4))
        else:
            self._dugmeler.grid(row=0, column=1, columnspan=1, sticky="w", padx=4, pady=4)

    def _kapsam_yaz(self):
        try:
            gun = tarih_tr(self._tarih())
        except ValueError:
            gun = "—"
        sube = self.sube_cb.get()
        self.kapsam_lbl.configure(text=(
            f"{oturum.firma_unvan or ''} · {'Tüm şubeler' if sube == 'Tümü' else sube} · "
            f"{gun} tarihi itibarıyla · {self.yontem_cb.get() or 'FIFO'} · TL"))

    def _uyari_yaz(self, metin: str, *, hata: bool = False):
        gen = self.winfo_width()
        if gen < 100:
            gen = self.master.winfo_width()
        self.uyari.configure(text=metin, fg=UYARI if hata else _KEHRIBAR_FG, wraplength=max(400, gen - 30))
        if metin and not self.uyari.winfo_manager():
            self.uyari.pack(fill="x", padx=10, before=self.izgara)
        elif not metin and self.uyari.winfo_manager():
            self.uyari.pack_forget()

    def _uyari_genislik(self, e):
        if e.widget is self and e.width > 100:
            hedef = max(400, e.width - 30)
            if int(self.uyari.cget("wraplength") or 0) != hedef:
                self.uyari.configure(wraplength=hedef)

    def _kapan(self, e=None):
        if e is not None and e.widget is not self:
            return
        self._kapali = True
        self._istek += 1
        for ad in ("_yokla_id", "_cizim_id", "_ilerleme_id", "_ilk_id"):
            kimlik = getattr(self, ad, None)
            if kimlik:
                try:
                    self.after_cancel(kimlik)
                except tk.TclError:
                    pass
                setattr(self, ad, None)
        self._ipucu_kapat()
        if self._tam:
            try:
                self.app.attributes("-fullscreen", False)
            except tk.TclError:
                pass

    # ------------------------------------------------------------------ yükleme
    def _tarih(self) -> date:
        ham = self.tarih_e.get().strip()
        for bicim in ("%d.%m.%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(ham, bicim).date()
            except ValueError:
                continue
        raise ValueError("Rapor tarihi GG.AA.YYYY olmalı.")

    def _tarih_degisti(self):
        if self._kapali or self._kapsam is None:
            return
        try:
            gun = self._tarih()
        except ValueError:
            return
        if gun != self._kapsam[0]:
            self.yenile()

    def _elle_yenile(self):
        self._otomatik_deneme = 0
        self.yenile(zorla=True)

    def _temizle(self, gun: date | None = None):
        self._tablo = None
        self._gorunen = None
        self._donem_gorunum = {}
        self._eski = False
        if gun is not None:
            self._tanimlar = self._tanim(gun)

    def yenile(self, zorla: bool = False):
        if self._kapali or not self.winfo_exists():
            return
        kimlik = oturum_kapsami()
        if kimlik != self._kimlik:
            self._kimlik = kimlik
            self._temizle()
            self._secili = None
            self._son_basarili = None
            self._kapsam = None
            onbellegi_temizle()
        if not (maliyet_izinli() and kar_izinli()):
            self._istek += 1
            self._calisiyor = False
            self._temizle()
            self._hata_metni = "Yetki yok"
            self.bilgi.configure(text="Yetki yok")
            self._uyari_yaz("Kâr ve maliyet görme yetkisi yok. Tutarlar gösterilmez.", hata=True)
            self._ciz()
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
        kapsam = (rapor, sube, yontem, kimlik)
        if self._calisiyor and kapsam == self._kapsam:
            if zorla:
                self._bekleyen = True
            return
        self._istek += 1
        istek = self._istek
        ayni = kapsam == self._kapsam and self._tablo is not None
        if ayni:
            self._gorunen = self._tablo
            self._eski = True
            self._tablo = None
        else:
            self._temizle(rapor)
            if kapsam != self._kapsam:
                self._son_basarili = None
        self._kapsam = kapsam
        self._hata_metni = ""
        self._calisiyor = True
        self._baglanti_koptu = False
        self._kapsam_yaz()
        self._uyari_yaz("")
        self.eksik_baglanti.pack_forget()
        self._durum_yaz()
        self._ciz()
        if self._is_suruyor:
            self._bekleyen = ("yeni", istek, kapsam, zorla)
            return
        self._baslat(istek, kapsam, zorla)

    def _baslat(self, istek, kapsam, zorla):
        rapor, sube, yontem, kimlik = kapsam
        self._is_suruyor = True
        self._bekleyen = None
        baslangic = time.perf_counter()
        sayac = degisim_sayaci()
        sube_yukle = len(self._subeler) == 1

        def _yukle():
            sube_listesi = None
            if sube_yukle:
                try:
                    sube_listesi = subeler()
                except Exception:  # noqa: BLE001
                    sube_listesi = None
            veri = kar_zarar_tablosu(
                rapor, maliyet_yontemi=yontem, sube_id=sube,
                ilerleme=lambda d: self._ilerleme.put((istek, d)),
                iptal=lambda: self._kapali or istek != self._istek,
                onbellek=not zorla,
            )
            return veri, sube_listesi

        def _bitti() -> bool:
            self._is_suruyor = False
            if self._kapali or not self.winfo_exists():
                return False
            bekleyen = self._bekleyen
            self._bekleyen = None
            if isinstance(bekleyen, tuple):
                _, yeni, yeni_kapsam, yeni_zorla = bekleyen
                if yeni == self._istek:
                    self._baslat(yeni, yeni_kapsam, yeni_zorla)
                return False
            if istek != self._istek:
                return False
            self._tekrar = bool(bekleyen)
            return True

        def _ok(sonuc):
            if not _bitti():
                return
            veri, sube_listesi = sonuc
            if oturum_kapsami() != kimlik:
                self._calisiyor = False
                self.yenile()
                return
            if sube_listesi:
                for sid, ad in sube_listesi:
                    self._subeler[ad] = sid
                self.sube_cb.configure(values=list(self._subeler))
            self._calisiyor = False
            self._tablo = veri
            self._gorunen = veri
            self._eski = False
            self._donem_gorunum = {d["anahtar"]: d for d in veri["donemler"]}
            self._son_basarili = veri.get("hesap_zamani") or datetime.now()
            self._sayac = sayac
            self._son_imza_zamani = time.monotonic()
            self._otomatik_deneme = 0
            t = time.perf_counter()
            try:
                self._durum_yaz()
                self._ciz()
            except Exception as hata:  # noqa: BLE001
                _LOG.exception("Kâr/zarar çizilemedi")
                self._hata_goster(hata)
                return
            _LOG.info("Kâr/zarar ekran: toplam %.2f sn, çizim %.2f sn, önbellek=%s",
                      time.perf_counter() - baslangic, time.perf_counter() - t, veri.get("onbellekten"))
            if self._tekrar:
                self.yenile()
            elif not veri.get("tutarli", True):
                self.bilgi.configure(text=self.bilgi.cget("text") + " · Hesap sırasında veri değişti")

        def _err(hata):
            if not _bitti():
                return
            if isinstance(hata, IptalEdildi):
                self._calisiyor = False
                self.yenile()
                return
            self._hata_goster(hata)

        self._ilerleme_izle()
        arka_planda(self, _yukle, on_ok=_ok, on_err=_err, timeout_s=_ZAMAN_ASIMI_SN)

    def _ilerleme_izle(self):
        if self._ilerleme_id is None and not self._kapali:
            self._ilerleme_id = self.after(80, self._ilerleme_al)

    def _ilerleme_al(self):
        self._ilerleme_id = None
        if self._kapali or not self.winfo_exists():
            return
        degisti = False
        while True:
            try:
                istek, d = self._ilerleme.get_nowait()
            except queue.Empty:
                break
            if istek == self._istek and self._calisiyor and not self._eski:
                self._donem_gorunum[d["anahtar"]] = d
                degisti = True
        if degisti:
            self._durum_yaz()
            self._ciz()
        if self._calisiyor:
            self._ilerleme_izle()

    def _hata_goster(self, hata):
        _LOG.error("Kâr/zarar hesaplanamadı: %s", hata)
        self._istek += 1
        self._calisiyor = False
        self._sayac = degisim_sayaci()
        self._temizle()
        self._baglanti_koptu = _baglanti_hatasi_mi(hata)
        if self._baglanti_koptu:
            self._sonraki_deneme = time.monotonic() + _YENIDEN_DENEME_SN
            neden = "Veritabanı bağlantısı kesildi"
            if self._otomatik_deneme < _AZAMI_OTOMATIK_DENEME:
                devam = "Bağlantı gelince yeniden hesaplanacak."
            else:
                self._baglanti_koptu = False
                devam = "Yeniden hesaplamak için Yenile'ye basın."
        elif isinstance(hata, TimeoutError):
            neden = "Hesaplama zaman aşımına uğradı"
            devam = "Yeniden hesaplamak için Yenile'ye basın."
        else:
            from database.giris_ozet_service import _kullanici_hata_mesaji

            neden = _kullanici_hata_mesaji(hata)
            devam = "Yeniden hesaplamak için Yenile'ye basın."
        self._hata_metni = neden
        son = f" · Son başarılı: {self._son_basarili:%d.%m.%Y %H:%M}" if self._son_basarili else ""
        self.bilgi.configure(text=f"Hata · Rapor hesaplanamadı{son}")
        self._uyari_yaz(f"Hesaplanamadı: {neden}. {devam}", hata=True)
        self.eksik_baglanti.pack_forget()
        self._ciz()

    def _durum_yaz(self):
        if self._calisiyor:
            if self._eski:
                son = f"{self._son_basarili:%d.%m.%Y %H:%M}" if self._son_basarili else "—"
                self.bilgi.configure(text=f"Güncelleniyor · Gösterilen veri eski ({son})")
                return
            hazir = len(self._donem_gorunum)
            siradaki = next((d["baslik"] for d in self._tanimlar if d["anahtar"] not in self._donem_gorunum), "")
            self.bilgi.configure(text=f"{hazir}/6 dönem hazır" + (f" · {siradaki} hesaplanıyor" if siradaki else ""))
            return
        veri = self._tablo
        if not veri:
            return
        zaman = self._son_basarili.strftime("%d.%m.%Y %H:%M") if self._son_basarili else "—"
        kismi = [d["baslik"] for d in veri["donemler"] if d.get("durum") == "kismi"]
        hata = [d["baslik"] for d in veri["donemler"] if d.get("durum") == "hata"]
        if hata:
            durum = f"Hata · {', '.join(hata)} hesaplanamadı"
        elif kismi:
            durum = "Kısmi · maliyet/veri eksiği var"
        else:
            durum = "Güncel"
        self.bilgi.configure(text=f"{durum} · Son güncelleme: {zaman}")
        eksik = veri.get("eksik_maliyet") or []
        if eksik:
            self.eksik_baglanti.configure(text=f"Eksik Maliyet Ayrıntısı ({len(eksik)})")
            self.eksik_baglanti.pack(side="left", padx=10)
        else:
            self.eksik_baglanti.pack_forget()
        parcalar = []
        if eksik:
            toplam = sum((e["tutar"] for e in eksik), Decimal("0"))
            parcalar.append(f"{len(eksik)} kayıtta maliyet çözülemedi (net satış/iade {_para(toplam)} TL)")
        ilk, _neden = veri.get("kapsam") or (None, "")
        kapsamsiz = [d["baslik"] for d in veri["donemler"] if ilk and d["hesap_baslangic"] < ilk]
        if kapsamsiz:
            parcalar.append(f"{', '.join(kapsamsiz)}: veri kapsamı {ilk:%d.%m.%Y} tarihinde başlıyor")
        if veri.get("sube_id") is not None:
            parcalar.append("Tek şube: firma ortak gelir/gideri dağıtılmadı")
        belirsiz = {b["kimlik"] for d in veri["donemler"] for b in (d.get("gelir") or {}).get("belirsiz") or []}
        if belirsiz:
            parcalar.append(f"{len(belirsiz)} hareket inceleme bekliyor")
        if any(d.get("notlar") for d in veri["donemler"]):
            parcalar.append("Sınıflandırılmamış gider var")
        if hata:
            parcalar.insert(0, f"Hesaplanamayan dönem: {', '.join(hata)}")
        if not parcalar and kismi:
            parcalar.append(f"Kısmi dönemler: {', '.join(kismi)}")
        self._uyari_yaz(" · ".join(parcalar) + ("  (ayrıntı için tıklayın)" if parcalar else ""), hata=bool(hata))

    def _baglantiyi_yokla(self):
        if self._baglanti_sorgusu or time.monotonic() < self._sonraki_deneme:
            return
        self._baglanti_sorgusu = True
        istek = self._istek

        def _geldi(_r):
            self._baglanti_sorgusu = False
            if not self._kapali and self._baglanti_koptu and istek == self._istek and self.winfo_exists():
                self._otomatik_deneme += 1
                self.yenile(zorla=True)

        def _yok(_h):
            self._baglanti_sorgusu = False
            self._sonraki_deneme = time.monotonic() + _YENIDEN_DENEME_SN

        arka_planda(self, _baglanti_var_mi, on_ok=_geldi, on_err=_yok)

    def _imza_yokla(self):
        if self._imza_sorgusu or self._tablo is None:
            return
        self._imza_sorgusu = True
        self._son_imza_zamani = time.monotonic()
        istek = self._istek
        self._sayac = degisim_sayaci()

        def _geldi(imza):
            self._imza_sorgusu = False
            if self._kapali or istek != self._istek or self._tablo is None or not self.winfo_exists():
                return
            if imza != self._tablo.get("imza"):
                self.yenile()

        def _yok(hata):
            self._imza_sorgusu = False
            if not self._kapali and istek == self._istek and self.winfo_exists() and _baglanti_hatasi_mi(hata):
                self._hata_goster(hata)

        arka_planda(self, kar_zarar_imzasi, on_ok=_geldi, on_err=_yok)

    def _yokla(self):
        self._yokla_id = None
        if self._kapali or not self.winfo_exists():
            return
        try:
            if oturum_kapsami() != self._kimlik:
                self.yenile()
            elif self._calisiyor:
                pass
            elif self._baglanti_koptu:
                self._baglantiyi_yokla()
            elif self._tablo is not None and (
                    degisim_sayaci() != self._sayac or time.monotonic() - self._son_imza_zamani >= _IMZA_SN):
                self._imza_yokla()
            bugun = bugun_istanbul()
            if bugun != self._izlenen_gun:
                if self.tarih_e.get().strip() == tarih_tr(self._izlenen_gun):
                    self.tarih_e.delete(0, "end")
                    self.tarih_e.insert(0, tarih_tr(bugun))
                    self.yenile()
                self._izlenen_gun = bugun
        except Exception:  # noqa: BLE001
            _LOG.exception("Kâr/zarar yoklama")
        if not self._kapali:
            self._yokla_id = self.after(_YOKLAMA_MS, self._yokla)

    # ------------------------------------------------------------------ yerleşim
    def _font(self, boyut: int, agirlik: str = "bold") -> tkfont.Font:
        anahtar = (boyut, agirlik)
        f = self._fontlar.get(anahtar)
        if f is None:
            if agirlik == "yari":
                f = tkfont.Font(root=self, family=_YARI, size=boyut)
            else:
                f = tkfont.Font(root=self, family=_FONT, size=boyut, weight=agirlik)
            self._fontlar[anahtar] = f
        return f

    def _hucre(self, donem: dict, anahtar: str) -> tuple[str, str, str]:
        d = self._donem_gorunum.get(donem["anahtar"])
        if d is not None:
            return hucre_gorunumu(d["satir"]["hucreler"][anahtar], eski=self._eski)
        if self._hata_metni:
            return "—", _NOTR, "Hesaplanamadı"
        return "—", PASIF, "Hesaplanıyor"

    def _olc(self, gen: int, yuk: int, govde: int, hucreler: dict) -> dict:
        f_govde = self._font(govde, "yari")
        f_kalin = self._font(govde, "bold")
        f_sonuc = self._font(govde + 4, "bold")
        f_tarih = self._font(max(9, govde - 3), "normal")
        f_etiket = self._font(max(8, govde - 4), "bold")
        pad = max(5, govde // 2)
        en_genis = 0
        for (a, _d), (metin, _r, et) in hucreler.items():
            f = f_sonuc if a == "sonuc" else (f_kalin if a in _ARA_TOPLAM else f_govde)
            en_genis = max(en_genis, f.measure(metin), f_etiket.measure(et) + 8 if et else 0)
        en_genis = max(en_genis, max(f_kalin.measure(d["baslik"]) for d in self._tanimlar),
                       f_tarih.measure("00.00.0000–"))
        donem_min = en_genis + 2 * pad + 2
        kalem_hedef = int(gen * 0.21)
        kalem_min = f_kalin.measure("(-) Satışların") + 2 * pad
        kalem_gen = max(kalem_min, min(kalem_hedef, gen - 6 * donem_min))
        donem_gen = max(donem_min, (gen - kalem_gen) // 6)
        toplam_gen = kalem_gen + 6 * donem_gen
        if toplam_gen < gen:
            kalem_gen += gen - toplam_gen
            toplam_gen = gen
        tarihler = []
        for d in self._tanimlar:
            t = d["takvim"]
            if f_tarih.measure(t) > donem_gen - 2 * pad and "–" in t:
                a, b = t.split("–", 1)
                tarihler.append([a + "–", b])
            else:
                tarihler.append([t])
        lh = f_govde.metrics("linespace")
        baslik_yuk = f_kalin.metrics("linespace") + max(len(t) for t in tarihler) * f_tarih.metrics("linespace") + 10
        et_yuk = f_etiket.metrics("linespace") + 1
        satirlar = []
        for anahtar, etiket, _tur in SATIRLAR:
            f = f_sonuc if anahtar == "sonuc" else (f_kalin if anahtar in _ARA_TOPLAM else f_govde)
            fk = f_kalin if anahtar in _ARA_TOPLAM or anahtar == "sonuc" else f_govde
            if anahtar == "sonuc":
                fk = self._font(govde + 2, "bold")
            ad = _sar(etiket, fk, kalem_gen - 2 * pad)
            etiketli = any(hucreler[(anahtar, d["anahtar"])][2] for d in self._tanimlar)
            sayi_yuk = f.metrics("linespace") + (et_yuk + 1 if etiketli else 0)
            ic = max(sayi_yuk, len(ad) * fk.metrics("linespace"))
            bosluk = 10 if anahtar == "sonuc" else 5
            satirlar.append({"anahtar": anahtar, "ad": ad, "f": f, "fk": fk, "sayi_yuk": sayi_yuk,
                             "yuk": ic + bosluk, "etiketli": etiketli})
        toplam_yuk = baslik_yuk + sum(s["yuk"] for s in satirlar)
        return {"govde": govde, "f_kalin": f_kalin, "f_tarih": f_tarih, "f_etiket": f_etiket, "pad": pad,
                "kalem_gen": kalem_gen, "donem_gen": donem_gen, "gen": toplam_gen, "yuk": toplam_yuk,
                "baslik_yuk": baslik_yuk, "tarihler": tarihler, "satirlar": satirlar, "et_yuk": et_yuk, "lh": lh}

    def _yerlesim_hesapla(self, gen: int, yuk: int) -> dict:
        hucreler = {(a, d["anahtar"]): self._hucre(d, a) for a, _e, _t in SATIRLAR for d in self._tanimlar}
        y = None
        for govde in range(16, 9, -1):
            y = self._olc(gen, yuk, govde, hucreler)
            if y["gen"] <= gen and y["yuk"] <= yuk:
                break
        if self._olcek:
            y = self._olc(gen, yuk, y["govde"] + 2 * self._olcek, hucreler)
        if y["yuk"] < yuk:
            fazla = yuk - y["yuk"]
            ek = min(fazla // len(y["satirlar"]), y["lh"])
            for s in y["satirlar"]:
                s["yuk"] += ek
            y["yuk"] += ek * len(y["satirlar"])
        y["hucreler"] = hucreler
        return y

    def _boyut_degisti(self, e):
        boyut = (e.width, e.height)
        if boyut == getattr(self, "_son_boyut", None):
            return
        self._son_boyut = boyut
        if self._cizim_id:
            self.after_cancel(self._cizim_id)
        self._cizim_id = self.after(60, self._ciz)

    def _ciz(self):
        if self._cizim_id:
            try:
                self.after_cancel(self._cizim_id)
            except tk.TclError:
                pass
            self._cizim_id = None
        if self._kapali or not self.winfo_exists():
            return
        gen, yuk = self.izgara.winfo_width(), self.izgara.winfo_height()
        if gen < 50 or yuk < 50:
            return
        self._ipucu_kapat()
        y = self._yerlesim_hesapla(gen - 2, yuk - 2)
        cubuk = 17
        yatay_var = y["gen"] > gen - 2
        dikey_var = y["yuk"] > yuk - 2
        if yatay_var or dikey_var:
            y = self._yerlesim_hesapla(gen - 2 - (cubuk if dikey_var else 0), yuk - 2 - (cubuk if yatay_var else 0))
            yatay_var = y["gen"] > gen - 2 - (cubuk if dikey_var else 0)
            dikey_var = y["yuk"] > yuk - 2 - (cubuk if yatay_var else 0)
        for bar, var, yer in ((self._yatay, yatay_var, dict(row=1, column=0, sticky="ew")),
                              (self._dikey, dikey_var, dict(row=0, column=1, sticky="ns"))):
            if var and not bar.winfo_manager():
                bar.grid(**yer)
            elif not var and bar.winfo_manager():
                bar.grid_remove()
        alan_g = gen - (cubuk if dikey_var else 0) - 2
        alan_y = yuk - (cubuk if yatay_var else 0) - 2
        y["alan_g"], y["alan_y"] = alan_g, alan_y
        self._yerlesim = y
        self._kaydir_x = max(0, min(self._kaydir_x, y["gen"] - alan_g))
        self._kaydir_y = max(0, min(self._kaydir_y, y["yuk"] - alan_y))
        self._boya()

    def _boya(self):
        y = self._yerlesim
        c = self._tuval
        c.delete("all")
        kg, dg, by = y["kalem_gen"], y["donem_gen"], y["baslik_yuk"]
        pad = y["pad"]
        ox, oy = self._kaydir_x, self._kaydir_y
        sag = min(y["gen"], y["alan_g"]) + 1
        alt = min(y["yuk"], y["alan_y"]) + 1
        xs = [1 + kg + i * dg - ox for i in range(7)]
        ys = [1 + by - oy]
        for s in y["satirlar"]:
            ys.append(ys[-1] + s["yuk"])
        y["xs"], y["ys"] = xs, ys

        def zemin(i, a):
            return _SONUC if a == "sonuc" else (_ARA if a in _ARA_TOPLAM else (BEYAZ if i % 2 == 0 else _ALT))

        for i, s in enumerate(y["satirlar"]):
            ust, h = ys[i], s["yuk"]
            if ust > alt or ust + h < by:
                continue
            a = s["anahtar"]
            c.create_rectangle(1 + kg, ust, xs[-1], ust + h, fill=zemin(i, a), width=0)
            sayi_ust = ust + (h - s["sayi_yuk"]) // 2
            lh = s["f"].metrics("linespace")
            for j, d in enumerate(self._tanimlar):
                x0, x1 = xs[j], xs[j + 1]
                if x1 < kg or x0 > sag:
                    continue
                if self._secili == (a, d["anahtar"]):
                    c.create_rectangle(x0 + 1, ust + 1, x1 - 1, ust + h - 1, fill=_SECIM, outline=_SECIM_CIZGI,
                                       width=2)
                metin, renk, et = y["hucreler"][(a, d["anahtar"])]
                c.create_text(x1 - pad, sayi_ust, text=metin, anchor="ne", font=s["f"], fill=renk, tags="tutar")
                if et:
                    fe = y["f_etiket"]
                    w = fe.measure(et) + 8
                    ey = sayi_ust + lh + 1
                    bg, fg = (_KEHRIBAR_BG, _KEHRIBAR_FG) if et in ("Kısmi", "Eski") else (
                        ("#FBE3E3", _KIRMIZI) if et == "Hesaplanamadı" else ("#EDF1F5", PASIF))
                    c.create_rectangle(x1 - pad - w, ey, x1 - pad, ey + y["et_yuk"], fill=bg, width=0)
                    c.create_text(x1 - pad - w // 2, ey + y["et_yuk"] // 2, text=et, font=fe, fill=fg, tags="etiket")
        for x in xs[1:-1]:
            if x > kg:
                c.create_line(x, 1 + by, x, alt, fill=_CIZGI)
        for i, s in enumerate(y["satirlar"]):
            if i and ys[i] > by:
                kalin = s["anahtar"] == "sonuc"
                c.create_line(1 + kg, ys[i], xs[-1], ys[i], fill=_KOYU if kalin else _CIZGI, width=2 if kalin else 1)

        # Sabit Kalem sütunu
        for i, s in enumerate(y["satirlar"]):
            ust, h = ys[i], s["yuk"]
            if ust > alt or ust + h < by:
                continue
            c.create_rectangle(1, ust, 1 + kg, ust + h, fill=zemin(i, s["anahtar"]), width=0)
            c.create_text(1 + pad, ust + h // 2, text="\n".join(s["ad"]), anchor="w", font=s["fk"], fill=METIN,
                          justify="left", tags="kalem")
            if i:
                kalin = s["anahtar"] == "sonuc"
                c.create_line(1, ust, 1 + kg, ust, fill=_KOYU if kalin else _CIZGI, width=2 if kalin else 1)
        c.create_line(1 + kg, 1 + by, 1 + kg, alt, fill=_CIZGI)

        # Sabit başlık
        c.create_rectangle(1, 1, sag, 1 + by, fill=LACIVERT, width=0)
        blh = y["f_kalin"].metrics("linespace")
        for j, d in enumerate(self._tanimlar):
            orta = (xs[j] + xs[j + 1]) // 2
            c.create_text(orta, 6, text=d["baslik"], anchor="n", font=y["f_kalin"], fill=BEYAZ, tags="baslik")
            c.create_text(orta, 6 + blh, text="\n".join(y["tarihler"][j]), anchor="n", font=y["f_tarih"],
                          fill="#E8EEF4", justify="center", tags="tarih")
            if j:
                c.create_line(xs[j], 1, xs[j], 1 + by, fill="#4A6580")
        c.create_rectangle(1, 1, 1 + kg, 1 + by, fill=LACIVERT, width=0)
        c.create_text(1 + pad, 1 + by // 2, text="Kalem", anchor="w", font=y["f_kalin"], fill=BEYAZ, tags="baslik")
        c.create_line(1 + kg, 1, 1 + kg, 1 + by, fill="#4A6580")
        if ys[-1] < y["alan_y"]:
            c.create_rectangle(0, ys[-1] + 1, y["alan_g"] + 2, y["alan_y"] + 2, fill=BEYAZ, width=0)
        c.create_rectangle(1, 1, sag, alt, outline=_KOYU, width=2)

        def oran(kay, toplam, alan, sabit):
            gorunur = max(1, toplam - sabit)
            return (kay / gorunur, min(1.0, (kay + alan - sabit) / gorunur))

        self._yatay.set(*oran(ox, y["gen"], y["alan_g"], kg))
        self._dikey.set(*oran(oy, y["yuk"], y["alan_y"], by))

    def _kaydir(self, eksen, *args):
        y = self._yerlesim
        if not y:
            return
        if eksen == "x":
            toplam, alan, sabit, simdiki = y["gen"], y["alan_g"], y["kalem_gen"], self._kaydir_x
        else:
            toplam, alan, sabit, simdiki = y["yuk"], y["alan_y"], y["baslik_yuk"], self._kaydir_y
        if args[0] == "moveto":
            yeni = int(float(args[1]) * (toplam - sabit))
        else:
            adim = int(args[1]) * ((alan - sabit) if args[2] == "pages" else 40)
            yeni = simdiki + adim
        yeni = max(0, min(yeni, toplam - alan))
        if eksen == "x":
            self._kaydir_x = yeni
        else:
            self._kaydir_y = yeni
        self._boya()

    def _x_komut(self, *a):
        self._kaydir("x", *a)

    def _y_komut(self, *a):
        self._kaydir("y", *a)

    def _teker(self, e):
        self._kaydir("x" if e.state & 0x0001 else "y", "scroll", -1 if e.delta > 0 else 1, "units")

    # ------------------------------------------------------------------ seçim
    def _konum(self, x, yy):
        y = self._yerlesim
        if not y or x <= y["kalem_gen"] + 1 or yy <= y["baslik_yuk"] + 1:
            return None
        for i, s in enumerate(y["satirlar"]):
            if y["ys"][i] <= yy < y["ys"][i + 1]:
                for j, d in enumerate(self._tanimlar):
                    if y["xs"][j] <= x < y["xs"][j + 1]:
                        return s["anahtar"], d["anahtar"]
        return None

    def _tik(self, e):
        self._tuval.focus_set()
        k = self._konum(e.x, e.y)
        if k:
            self._sec(*k)

    def _cift_tik(self, e):
        k = self._konum(e.x, e.y)
        if k:
            self._sec(*k)
            self._ayrinti(*k)

    def _sec(self, satir, donem):
        self._secili = (satir, donem)
        if self._yerlesim:
            self._boya()

    def _secim_tasi(self, dx, dy):
        satirlar = [a for a, _e, _t in SATIRLAR]
        donemler = [d["anahtar"] for d in self._tanimlar]
        if not self._secili:
            self._sec(satirlar[0], donemler[0])
            return
        i = max(0, min(len(satirlar) - 1, satirlar.index(self._secili[0]) + dy))
        j = max(0, min(len(donemler) - 1, donemler.index(self._secili[1]) + dx))
        self._sec(satirlar[i], donemler[j])

    def _hareket(self, e):
        k = self._konum(e.x, e.y)
        if k == getattr(self, "_ipucu_k", None):
            return
        self._ipucu_kapat()
        self._ipucu_k = k
        if not k or not self._tablo:
            return
        h = self._donem_gorunum[k[1]]["satir"]["hucreler"][k[0]]
        nedenler = h.get("nedenler") or ([h["neden"]] if h.get("neden") else [])
        if not nedenler:
            return
        w = tk.Toplevel(self)
        w.wm_overrideredirect(True)
        w.wm_geometry(f"+{e.x_root + 14}+{e.y_root + 14}")
        tk.Label(w, text="\n".join(nedenler), bg=_KEHRIBAR_BG, fg=_KEHRIBAR_FG, font=(_FONT, 10), wraplength=380,
                 justify="left", padx=6, pady=4, relief="solid", bd=1).pack()
        self._ipucu = w

    def _ipucu_kapat(self):
        self._ipucu_k = None
        if self._ipucu is not None:
            try:
                self._ipucu.destroy()
            except tk.TclError:
                pass
            self._ipucu = None

    # ------------------------------------------------------------------ ayrıntı
    def _hazir_tablo(self, islem: str):
        if not (maliyet_izinli() and kar_izinli()):
            messagebox.showwarning(islem, "Kâr ve maliyet görme yetkisi yok.", parent=self)
            return None
        veri = self._tablo
        if veri is None or self._calisiyor:
            messagebox.showinfo(islem, "Rapor henüz hazır değil. Hesaplama tamamlanınca tekrar deneyin.", parent=self)
            return None
        if veri.get("kimlik") != oturum_kapsami():
            self.yenile()
            return None
        return veri

    def _sube_adi(self, veri) -> str:
        sid = veri.get("sube_id")
        if sid is None:
            return "Tüm şubeler"
        return next((ad for ad, i in self._subeler.items() if i == sid), f"Şube {sid}")

    def _liste(self, win, kolonlar):
        govde = tk.Frame(win, bg=BEYAZ)
        govde.pack(fill="both", expand=True, padx=10, pady=6)
        agac = ttk.Treeview(govde, columns=[k for k, _b, _w in kolonlar], show="headings", selectmode="browse")
        for k, b, w in kolonlar:
            agac.heading(k, text=b)
            agac.column(k, width=w, anchor="e" if k in ("tutar", "net") else "w")
        dik = ttk.Scrollbar(govde, orient="vertical", command=agac.yview)
        agac.configure(yscrollcommand=dik.set)
        agac.pack(side="left", fill="both", expand=True)
        dik.pack(side="right", fill="y")
        return agac

    def _pencere(self, baslik, boyut="1180x620"):
        win = tk.Toplevel(self)
        win.title(baslik)
        win.geometry(boyut)
        win.configure(bg=BEYAZ)
        return win

    def _metin(self, win, metin, *, renk=METIN, kalin=False, boyut=10):
        lbl = tk.Label(win, text=metin, bg=BEYAZ, fg=renk, font=(_FONT, boyut, "bold" if kalin else "normal"),
                       wraplength=1140, justify="left", anchor="w")
        lbl.pack(fill="x", padx=10, pady=2)
        return lbl

    def _ayrinti(self, satir=None, donem=None):
        if satir is None or donem is None:
            if not self._secili:
                messagebox.showinfo("Ayrıntı", "Önce bir hücre seçin veya hücreye çift tıklayın.", parent=self)
                return
            satir, donem = self._secili
        veri = self._hazir_tablo("Ayrıntı")
        if veri is None:
            return
        paket = hucre_ayrinti(veri, satir, donem)
        win = self._pencere("Kâr / Zarar ayrıntısı")
        metin, renk, durum = hucre_gorunumu(paket["hucre"])
        self._metin(win, f"{paket['baslik']}   {metin}{'  · ' + durum if durum else ''}", renk=renk, kalin=True,
                    boyut=13)
        self._metin(win, f"Hesap aralığı: {aralik_tr(paket['baslangic'], paket['bitis'])} · "
                         f"{self._sube_adi(veri)} · {veri['maliyet_yontemi']} · "
                         f"Veri anı: {veri['hesap_zamani']:%d.%m.%Y %H:%M:%S}")
        self._metin(win, paket["formul"], kalin=True)
        for b in paket["bilesenler"]:
            self._metin(win, f"{b['hesap']}: {_para(b['tutar'])} TL")
        for b in paket["bilgi"]:
            self._metin(win, b)
        for u in paket["uyarilar"]:
            if u != paket["formul"]:
                self._metin(win, u, renk=_KEHRIBAR_FG, kalin=True)
        surum = self._metin(win, "", renk=UYARI, kalin=True)
        alt = tk.Frame(win, bg=BEYAZ)
        alt.pack(side="bottom", fill="x", padx=10, pady=8)
        satirlar = paket["satirlar"]
        if satirlar:
            agac = self._liste(win, (("tarih", "Tarih", 85), ("saat", "İşlem Saati", 95), ("tur", "Belge türü", 140),
                                     ("belge", "Belge no", 130), ("cari", "Cari / banka", 180),
                                     ("hesap", "Ürün / hesap", 220), ("aciklama", "Kaynak / açıklama", 200),
                                     ("tutar", "Tutar", 110)))
            from database.islem_siralama import kaynakli_sirala
            from islem_liste_sira_ui import gorunum_al, gorunum_ver

            yer_no = {id(s): i for i, s in enumerate(satirlar)}

            def _sira(harita):
                return [yer_no[id(s)] for s in kaynakli_sirala(satirlar, lambda s: s.get("ac"), saatler=harita)]

            for i in _sira({}):
                s = satirlar[i]
                t = s.get("tarih")
                agac.insert("", "end", iid=str(i), values=(
                    tarih_tr(t) if t else "", "", s["belge_turu"], s["belge_no"], s["cari"], s["hesap"],
                    s["aciklama"], _para(s["tutar"])))

            def _ac(_e=None):
                sec = agac.selection()
                if sec:
                    kaynak_evrak_ac(win, satirlar[int(sec[0])].get("ac"))

            agac.bind("<Double-1>", _ac)
            self._dugme(alt, "Evrak Aç", _ac).pack(side="left", padx=2)
            tk.Label(alt, text=f"{len(satirlar)} kayıt · Ayrıntı toplamı {_para(paket['toplam'])} TL",
                     bg=BEYAZ, fg=METIN, font=(_FONT, 10, "bold")).pack(side="right")

            def _saatler(harita):
                if win.winfo_exists():
                    gorunum = gorunum_al(agac)
                    for yer, i in enumerate(_sira(harita)):
                        agac.set(str(i), "saat", harita.get(i) or "Saati bilinmiyor")
                        agac.move(str(i), "", yer)
                    gorunum_ver(agac, gorunum)

            arka_planda(win, lambda: ayrinti_saatleri(satirlar), on_ok=_saatler,
                        on_err=lambda h: _LOG.warning("Ayrıntı saati okunamadı: %s", h))

        def _surum(imza):
            if win.winfo_exists() and imza != veri.get("imza"):
                surum.configure(text="Kaynak veri bu rapor hesaplandıktan sonra değişti. Ayrıntı rapor anına aittir; "
                                     "rapor yenileniyor.")
                if not self._kapali:
                    self.yenile()

        arka_planda(win, kar_zarar_imzasi, on_ok=_surum, on_err=lambda _h: None)
        bas, bit = paket["baslangic"], paket["bitis"]

        def _git(fn):
            win.destroy()
            fn(bas, bit, veri)

        if satir in ("net_satis", "satis_maliyeti", "brut_kar", "gider_oncesi", "sonuc_oran"):
            self._dugme(alt, "Satış Kâr Analizi", lambda: _git(self._kar_analizi_ac)).pack(side="left", padx=2)
        if satir not in ("net_satis", "satis_maliyeti", "brut_kar"):
            self._dugme(alt, "Gelir Tablosu", lambda: _git(self._gelir_tablosu_ac)).pack(side="left", padx=2)
        if paket["hucre"].get("kismi") and any(donem in e["donemler"] for e in veri.get("eksik_maliyet") or []):
            self._dugme(alt, "Eksik Maliyet Ayrıntısı", lambda: self._eksik_maliyet(donem)).pack(side="left", padx=2)
        return win

    def _eksik_maliyet(self, donem=None):
        veri = self._hazir_tablo("Eksik Maliyet Ayrıntısı")
        if veri is None:
            return
        kayitlar = [e for e in veri.get("eksik_maliyet") or [] if donem is None or donem in e["donemler"]]
        adlar = {d["anahtar"]: d["baslik"] for d in veri["donemler"]}
        win = self._pencere("Eksik Maliyet Ayrıntısı")
        kapsam = adlar.get(donem, "Bütün dönemler (her kayıt bir kez)")
        toplam = sum((e["tutar"] for e in kayitlar), Decimal("0"))
        self._metin(win, f"Eksik Maliyet Ayrıntısı · {kapsam}", kalin=True, boyut=13)
        self._metin(win, f"{len(kayitlar)} kayıt · Maliyeti çözülemeyen net satış/iade tutarı: {_para(toplam)} TL. "
                         "Bu tutar eksik kâr değildir; maliyeti bilinmediği için brüt kâra katılmamıştır.")
        alt = tk.Frame(win, bg=BEYAZ)
        alt.pack(side="bottom", fill="x", padx=10, pady=8)
        agac = self._liste(win, (("tarih", "Tarih", 85), ("tur", "Belge türü", 110), ("belge", "Belge no", 120),
                                 ("kimlik", "Kaynak kimliği", 110), ("urun", "Ürün", 200),
                                 ("tutar", "Çözülemeyen net", 120), ("neden", "Neden", 230),
                                 ("bag", "Maliyet bağlantısı", 180)))
        for i, e in enumerate(kayitlar):
            agac.insert("", "end", iid=str(i), values=(
                tarih_tr(e["tarih"]), e["belge_turu"], e["belge_no"], f"{e['belge_id']}/{e['satir_id'] or '-'}",
                e["urun"], _para(e["tutar"]), e["neden"], e["baglanti"]))

        def _ac(_e=None):
            sec = agac.selection()
            if sec:
                kaynak_evrak_ac(win, kayitlar[int(sec[0])]["ac"])

        agac.bind("<Double-1>", _ac)
        self._dugme(alt, "Evrak Aç", _ac).pack(side="left")
        return win

    def _uyarilari_goster(self):
        veri = self._tablo
        if not veri:
            return
        win = self._pencere("Veri durumu", "900x480")
        kutu = tk.Text(win, wrap="word", font=(_FONT, 11), padx=10, pady=10, relief="flat")
        kutu.insert("1.0", "\n\n".join(_uyari_listesi(veri)) or "Uyarı yok.")
        kutu.configure(state="disabled")
        kutu.pack(fill="both", expand=True)

    def _kaynak_araligi(self, veri):
        anahtar = self._secili[1] if self._secili else "bu_ay"
        d = next(x for x in veri["donemler"] if x["anahtar"] == anahtar)
        return d["hesap_baslangic"], d["hesap_bitis"]

    def _kar_kaynagi(self):
        veri = self._hazir_tablo("Satış Kâr Analizi")
        if veri is not None:
            self._kar_analizi_ac(*self._kaynak_araligi(veri), veri)

    def _kar_analizi_ac(self, bas, bit, veri=None):
        from satis_kar_analiz_ui import satis_kar_analizi_goster

        veri = veri or self._tablo or {}
        satis_kar_analizi_goster(self.app, baslangic=bas, bitis=bit,
                                 maliyet_yontemi=veri.get("maliyet_yontemi") or "FIFO",
                                 sube_id=veri.get("sube_id"), otomatik=True)

    def _gelir_tablosu_ac(self, bas=None, bit=None, veri=None):
        from gelir_tablosu_ui import gelir_tablosu_sayfasi_goster

        veri = veri or self._hazir_tablo("Gelir Tablosu")
        if veri is None:
            return
        if bas is None:
            bas, bit = self._kaynak_araligi(veri)
        if veri.get("sube_id") is not None:
            messagebox.showinfo("Gelir Tablosu", "Gelir Tablosu firma geneli (tüm şubeler) kapsamıyla açılır.",
                                parent=self.app)
        gelir_tablosu_sayfasi_goster(self.app, baslangic=bas, bitis=bit,
                                     maliyet_yontemi=veri.get("maliyet_yontemi") or "FIFO")

    def _girise_don(self):
        from giris_paneli_ui import giris_paneli_goster

        giris_paneli_goster(self.app)

    # ------------------------------------------------------------------ görünüm
    def _buyut(self):
        self._olcek = min(4, self._olcek + 1)
        _olcek_yaz(self._olcek)
        self._ciz()

    def _sigdir(self):
        self._olcek = 0
        self._kaydir_x = self._kaydir_y = 0
        _olcek_yaz(0)
        self._ciz()

    def _tam_ekran(self):
        self._tam = not self._tam
        try:
            self.app.attributes("-fullscreen", self._tam)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ çıktı
    def _cikti_verisi(self, islem):
        veri = self._hazir_tablo(islem)
        if veri is not None and veri.get("hatali_donemler"):
            messagebox.showwarning(islem, "Hesaplanamayan dönem var. Çıktı almadan önce raporu yenileyin.",
                                   parent=self)
            return None
        return veri

    def _excel(self):
        veri = self._cikti_verisi("Excel")
        if veri is None:
            return
        sube = self._sube_adi(veri)
        yol = filedialog.asksaveasfilename(parent=self, defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")],
                                           initialfile=f"kar_zarar_{veri['rapor_tarihi']:%Y%m%d}.xlsx")
        if not yol:
            return
        try:
            excel_yaz(veri, yol, sube_adi=sube)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Excel", str(exc), parent=self)
            return
        messagebox.showinfo("Excel", f"Kaydedildi: {yol}", parent=self)

    def _pdf(self):
        veri = self._cikti_verisi("PDF / Yazdır")
        if veri is None:
            return
        sube = self._sube_adi(veri)
        yol = filedialog.asksaveasfilename(parent=self, defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                           initialfile=f"kar_zarar_{veri['rapor_tarihi']:%Y%m%d}.pdf")
        if not yol:
            return
        try:
            pdf_yaz(veri, yol, sube_adi=sube)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("PDF / Yazdır", str(exc), parent=self)
            return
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
                mevcut.yenile()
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
