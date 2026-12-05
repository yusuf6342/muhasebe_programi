"""Barkod etiket şablonu. Baskı stok ve muhasebe kaydı yazmaz."""

from __future__ import annotations

import json
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

HAZIR_ID = "barkod-urun-adi-58x30"
HAZIR_AD = "Otomatik — Ürün Adı + Barkod — 58 × 30 mm"
MEVCUT_AD = "Mevcut Etiket — Barkod, Ürün Adı, Birim/Fiyat"
ALAN_ADLARI = {
    "urun_adi": "Ürün Adı",
    "barkod": "Barkod",
    "stok_kodu": "Stok Kodu",
    "birim": "Birim",
    "fiyat": "Satış Fiyatı",
    "para_birimi": "Para Birimi",
    "metin": "Sabit metin",
}
MM_PT = Decimal("72") / Decimal("25.4")


def mm_pt(mm: float) -> float:
    return float(Decimal(str(mm)) * MM_PT)


@dataclass
class Alan:
    kimlik: str
    tur: str
    x: float
    y: float
    w: float
    h: float
    metin: str = ""
    punto: float = 8
    kalin: bool = False
    italik: bool = False
    hiza: str = "center"
    satir: int = 2
    barkod_tur: str = "CODE128"
    kilit: bool = False
    alt_cizili: bool = False
    font: str = "Arial"
    kaynak: str = ""

    def sozluk(self) -> dict:
        return self.__dict__.copy()


@dataclass
class Sablon:
    kimlik: str
    ad: str
    en_mm: float
    boy_mm: float
    kenar_mm: float = 2
    kaydir_x: float = 0
    kaydir_y: float = 0
    alanlar: list[Alan] = field(default_factory=list)
    surum: int = 1

    def sozluk(self) -> dict:
        return {
            "kimlik": self.kimlik,
            "ad": self.ad,
            "en_mm": self.en_mm,
            "boy_mm": self.boy_mm,
            "kenar_mm": self.kenar_mm,
            "kaydir_x": self.kaydir_x,
            "kaydir_y": self.kaydir_y,
            "surum": self.surum,
            "alanlar": [a.sozluk() for a in self.alanlar],
        }


def hazir_sablon() -> Sablon:
    return Sablon(
        HAZIR_ID,
        HAZIR_AD,
        58,
        30,
        2,
        alanlar=[
            Alan("ad", "urun_adi", 2, 1.5, 54, 8, punto=8, kalin=True, satir=2),
            Alan("barkod", "barkod", 4, 10, 50, 17, barkod_tur="CODE128"),
        ],
    )


def _yol() -> Path:
    from database.database import BASE_DIR

    klasor = BASE_DIR / "data"
    klasor.mkdir(parents=True, exist_ok=True)
    return klasor / "etiket_sablonlari.json"


def _oku(ham: dict) -> Sablon:
    alanlar = [Alan(**{k: v for k, v in a.items() if k in Alan.__dataclass_fields__}) for a in ham.get("alanlar") or []]
    return Sablon(
        str(ham.get("kimlik") or uuid.uuid4()),
        str(ham.get("ad") or "Şablon"),
        float(ham.get("en_mm") or 58),
        float(ham.get("boy_mm") or 30),
        float(ham.get("kenar_mm") or 2),
        float(ham.get("kaydir_x") or 0),
        float(ham.get("kaydir_y") or 0),
        alanlar,
        int(ham.get("surum") or 1),
    )


def sablonlari_yukle() -> list[Sablon]:
    hazir = hazir_sablon()
    yol = _yol()
    if not yol.exists():
        return [hazir]
    try:
        ham = json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [hazir]
    bulunan = [_oku(x) for x in ham if isinstance(x, dict)]
    if not any(s.kimlik == HAZIR_ID for s in bulunan):
        bulunan.insert(0, hazir)
    else:
        bulunan = [hazir if s.kimlik == HAZIR_ID else s for s in bulunan]
    return bulunan


def sablon_kaydet(sablon: Sablon, *, hazirin_ustune: bool = False) -> Sablon:
    if sablon.kimlik == HAZIR_ID and not hazirin_ustune:
        kopya = deepcopy(sablon)
        kopya.kimlik = str(uuid.uuid4())
        if kopya.ad == HAZIR_AD:
            kopya.ad = f"{HAZIR_AD} kopya"
        sablon = kopya
    if sablon.en_mm <= 0 or sablon.boy_mm <= 0:
        raise ValueError("Etiket ölçüsü sıfır veya negatif olamaz.")
    hepsi = [s for s in sablonlari_yukle() if s.kimlik != sablon.kimlik]
    hepsi.append(sablon)
    _yol().write_text(
        json.dumps([s.sozluk() for s in hepsi], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return sablon


def secenekler() -> list[tuple[str, str]]:
    return [("", MEVCUT_AD)] + [(s.kimlik, s.ad) for s in sablonlari_yukle()]


def sablon_bul(kimlik: str) -> Sablon | None:
    for s in sablonlari_yukle():
        if s.kimlik == kimlik:
            return s
    return None


def alan_degeri(alan: Alan, kayit: dict) -> str:
    if alan.tur == "metin" or alan.kaynak == "sabit":
        return alan.metin
    if alan.tur == "urun_adi":
        return str(kayit.get("stok_adi") or "")
    if alan.tur == "barkod":
        return str(kayit.get("barkod") or "")
    if alan.tur == "stok_kodu":
        return str(kayit.get("stok_kodu") or "")
    if alan.tur == "birim":
        return str(kayit.get("birim") or "")
    if alan.tur == "fiyat":
        return str(kayit.get("fiyat_metin") or "")
    if alan.tur == "para_birimi":
        return str(kayit.get("para_birimi") or "")
    return ""


def bos_konum(sablon: Sablon, w: float, h: float) -> tuple[float, float]:
    """Yeni alanın mevcut alanların üstüne binmeyen başlangıç yeri."""
    y = sablon.kenar_mm
    for alan in sablon.alanlar:
        y = max(y, alan.y + alan.h + 1)
    if y + h > sablon.boy_mm:
        y = sablon.kenar_mm
    return sablon.kenar_mm, round(y, 2)


def uyari_listesi(sablon: Sablon) -> list[str]:
    uyarilar = []
    for alan in sablon.alanlar:
        if alan.x < 0 or alan.y < 0 or alan.x + alan.w > sablon.en_mm + 0.05 or alan.y + alan.h > sablon.boy_mm + 0.05:
            uyarilar.append(f"{alan.tur} etiket dışına taşıyor.")
        if alan.tur == "barkod" and (alan.w < 20 or alan.h < 8):
            uyarilar.append("Barkod alanı okunacak kadar büyük değil.")
    for i, a in enumerate(sablon.alanlar):
        for b in sablon.alanlar[i + 1 :]:
            if a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h:
                uyarilar.append(
                    f"{ALAN_ADLARI.get(a.tur, a.tur)} ile {ALAN_ADLARI.get(b.tur, b.tur)} üst üste."
                )
    return uyarilar


def pdf_sayfalari(sablon: Sablon, kayitlar: list[dict], adetler: list[int] | None = None) -> tuple[list[dict], list[str]]:
    """Geçerli etiketler ve atlanan nedenler. Adet katmanı tektir."""
    from stok_barkod_ui import etiket_barkod_durumu

    sayfalar = []
    atlanan = []
    for i, kayit in enumerate(kayitlar):
        try:
            adet = int(adetler[i] if adetler else kayit.get("adet") or 1)
        except (TypeError, ValueError, IndexError):
            adet = 0
        if adet < 1:
            atlanan.append(f"{kayit.get('stok_adi') or 'Satır'}: adet pozitif tam sayı değil.")
            continue
        kod = str(kayit.get("barkod") or "")
        if any(a.tur == "barkod" for a in sablon.alanlar):
            neden = etiket_barkod_durumu(kod)
            if neden:
                atlanan.append(f"{kayit.get('stok_adi') or kod}: {neden}")
                continue
        if not str(kayit.get("stok_adi") or "").strip() and any(a.tur == "urun_adi" for a in sablon.alanlar):
            atlanan.append(f"{kod}: ürün adı boş.")
            continue
        for _ in range(adet):
            sayfalar.append(kayit)
    return sayfalar, atlanan


def pdf_yaz(yol: Path, sablon: Sablon, sayfalar: list[dict]) -> None:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas as pdf_canvas

    from stok_barkod_ui import code128_bitleri

    font_yol = Path(r"C:\Windows\Fonts\arial.ttf")
    font_kalin = Path(r"C:\Windows\Fonts\arialbd.ttf")
    if font_yol.exists() and "CinEtiket" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("CinEtiket", str(font_yol)))
        if font_kalin.exists():
            pdfmetrics.registerFont(TTFont("CinEtiket-Bold", str(font_kalin)))
    font_ad = "CinEtiket" if font_yol.exists() else "Helvetica"
    font_bold = "CinEtiket-Bold" if font_kalin.exists() else "Helvetica-Bold"
    italik_yol = Path(r"C:\Windows\Fonts\ariali.ttf")
    if italik_yol.exists() and "CinEtiket-Italic" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("CinEtiket-Italic", str(italik_yol)))
    font_italic = "CinEtiket-Italic" if italik_yol.exists() else font_ad
    en = mm_pt(sablon.en_mm)
    boy = mm_pt(sablon.boy_mm)
    c = pdf_canvas.Canvas(str(yol), pagesize=(en, boy))
    for i, kayit in enumerate(sayfalar):
        if i:
            c.showPage()
        for alan in sablon.alanlar:
            _alan_ciz(c, sablon, alan, kayit, boy, font_ad, font_bold, font_italic, code128_bitleri)
    c.save()


def _alan_ciz(c, sablon, alan, kayit, sayfa_boy, font_ad, font_bold, font_italic, code128_bitleri) -> None:
    deger = alan_degeri(alan, kayit)
    x = mm_pt(alan.x + sablon.kaydir_x)
    y_ust = mm_pt(alan.y + sablon.kaydir_y)
    w = mm_pt(alan.w)
    h = mm_pt(alan.h)
    y = sayfa_boy - y_ust - h
    if alan.tur == "barkod":
        bits = code128_bitleri(deger)
        if not bits:
            return
        quiet = 10
        modul_adet = len(bits) + 2 * quiet
        modul = w / modul_adet
        cubuk_h = h * 0.78
        xx = x + quiet * modul
        for bit in bits:
            if bit == "1":
                c.setFillColorRGB(0, 0, 0)
                c.rect(xx, y + h - cubuk_h, modul, cubuk_h, stroke=0, fill=1)
            xx += modul
        c.setFillColorRGB(0, 0, 0)
        c.setFont("Courier", max(5, min(8, h * 0.16)))
        c.drawCentredString(x + w / 2, y + 1, deger)
        return
    if alan.italik and not alan.kalin:
        font = font_italic
    else:
        font = font_bold if alan.kalin else font_ad
    punto = max(5, float(alan.punto))
    c.setFont(font, punto)
    c.setFillColorRGB(0, 0, 0)
    satirlar = _satirla(deger, alan, c, w, punto)
    metin_y = y + h - punto
    for satir in satirlar[: max(1, alan.satir)]:
        if alan.hiza == "left":
            c.drawString(x, metin_y, satir)
        elif alan.hiza == "right":
            c.drawRightString(x + w, metin_y, satir)
        else:
            c.drawCentredString(x + w / 2, metin_y, satir)
        if alan.alt_cizili:
            gen = c.stringWidth(satir, font, punto)
            if alan.hiza == "left":
                x0 = x
            elif alan.hiza == "right":
                x0 = x + w - gen
            else:
                x0 = x + (w - gen) / 2
            c.line(x0, metin_y - 1, x0 + gen, metin_y - 1)
        metin_y -= punto + 1


def _satirla(metin: str, alan: Alan, c, genislik, punto) -> list[str]:
    kelimeler = (metin or "").split()
    if not kelimeler:
        return [""]
    satirlar = []
    satir = ""
    for kelime in kelimeler:
        aday = kelime if not satir else f"{satir} {kelime}"
        if c.stringWidth(aday, c._fontname, punto) <= genislik:
            satir = aday
        else:
            if satir:
                satirlar.append(satir)
            satir = kelime
    if satir:
        satirlar.append(satir)
    limit = max(1, int(alan.satir))
    if len(satirlar) <= limit:
        return satirlar
    return satirlar[:limit]
