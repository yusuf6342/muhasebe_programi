"""Kâr gerçekleşme raporunun görünümü: filtre, sıra, çizgi tercihi ve Excel.

Mali hesap yapmaz. Satır sözlükleri kar_gerceklesme_service çıktısıdır.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from database.liste_filtre import FiltreHatasi, filtre_ozeti, satir_uyuyor, tr_katla

# id, başlık, filtre türü, hiza, genişlik, en az, en çok
KOLONLAR = (
    ("tarih", "Tarih", "tarih", "center", 96, 84, 140),
    ("belge", "Fatura", "metin", "w", 120, 96, 220),
    ("musteri", "İlk satış müşterisi", "metin", "w", 200, 140, 320),
    ("net", "Net satış", "sayi", "e", 110, 96, 170),
    ("kar", "Ürün brüt kârı", "sayi", "e", 124, 108, 180),
    ("alacak", "Alacak (F)", "sayi", "e", 112, 96, 170),
    ("karsilanan", "Karşılanan (S)", "sayi", "e", 124, 108, 180),
    ("oran", "Oran", "yuzde", "e", 78, 68, 110),
    ("gerceklesen", "Gerçekleşen", "sayi", "e", 116, 100, 170),
    ("bekleyen", "Bekleyen", "sayi", "e", 110, 96, 170),
    ("durum", "Durum", "secim", "w", 188, 140, 280),
)

# Hizmetin ürettiği durumlar. Yeni durum eklenmez.
DURUMLAR = (
    "Tam gerçekleşti",
    "Kısmen gerçekleşti",
    "Gerçekleşmedi",
    "Tam gerçekleşti · fazla bağlama avans",
    "Alacak yok",
    "Açık kalem yok · tahsilat isimden sayılmadı",
    "Kâr hesaplanamıyor",
)

CIZGI_MODLARI = (
    ("yatay_dikey", "Yatay ve Dikey"),
    ("yatay", "Yalnız Yatay"),
    ("dikey", "Yalnız Dikey"),
    ("yok", "Çizgisiz"),
)

VARSAYILAN_CIZGI = {"mod": "yatay_dikey", "renk": "#D1D5DB", "kalinlik": 1}

_SAYI = {"net", "kar", "alacak", "karsilanan", "gerceklesen", "bekleyen"}
_ALAN = {k: (b, t) for k, b, t, *_ in KOLONLAR}


def kolon_baslik(alan: str) -> str:
    return _ALAN.get(alan, (alan, "metin"))[0]


def kolon_tur(alan: str) -> str:
    return _ALAN.get(alan, (alan, "metin"))[1]


def varsayilan_gorunum() -> dict:
    return {
        "sira": [k for k, *_ in KOLONLAR],
        "kolonlar": {
            k: {"baslik": b, "genislik": g, "gorunur": True, "min": mn, "max": mx, "hiza": hiza, "tur": tur}
            for k, b, tur, hiza, g, mn, mx in KOLONLAR
        },
        "cizgi": dict(VARSAYILAN_CIZGI),
        "siralama": {"alan": "tarih", "yon": "azalan"},
    }


def gorunum_yukle(yol: Path) -> dict:
    taban = varsayilan_gorunum()
    if not yol.exists():
        return taban
    try:
        kayit = json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return taban
    bilinen = set(taban["sira"])
    sira = [k for k in (kayit.get("sira") or []) if k in bilinen]
    for k in taban["sira"]:
        if k not in sira:
            sira.append(k)
    taban["sira"] = sira
    for k, meta in (kayit.get("kolonlar") or {}).items():
        if k not in taban["kolonlar"] or not isinstance(meta, dict):
            continue
        if "gorunur" in meta:
            taban["kolonlar"][k]["gorunur"] = bool(meta["gorunur"])
        try:
            gen = int(meta.get("genislik") or 0)
        except (TypeError, ValueError):
            gen = 0
        if gen:
            mn = taban["kolonlar"][k]["min"]
            mx = taban["kolonlar"][k]["max"]
            taban["kolonlar"][k]["genislik"] = max(mn, min(mx, gen))
    cizgi = kayit.get("cizgi") or {}
    if cizgi.get("mod") in {m for m, _ in CIZGI_MODLARI}:
        taban["cizgi"]["mod"] = cizgi["mod"]
    renk = str(cizgi.get("renk") or "")
    if len(renk) == 7 and renk.startswith("#"):
        taban["cizgi"]["renk"] = renk
    try:
        kal = int(cizgi.get("kalinlik") or 1)
    except (TypeError, ValueError):
        kal = 1
    taban["cizgi"]["kalinlik"] = 2 if kal >= 2 else 1
    sir = kayit.get("siralama") or {}
    if sir.get("alan") in bilinen and sir.get("yon") in ("artan", "azalan"):
        taban["siralama"] = {"alan": sir["alan"], "yon": sir["yon"]}
    return taban


def gorunum_kaydet(yol: Path, gorunum: dict) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    yol.write_text(json.dumps(gorunum, ensure_ascii=False, indent=2), encoding="utf-8")


def ayar_yolu() -> Path:
    from database.session_manager import oturum

    firma = (getattr(oturum, "firma_kodu", None) or "varsayilan").strip() or "varsayilan"
    kul = (getattr(oturum, "kullanici_adi", None) or "ortak").strip() or "ortak"
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MuhasebeProgrami" / "ayarlar"
    return base / f"kar_gerceklesme_gorunum_{firma}_{kul}.json"


def ham_deger(satir: dict, alan: str):
    """Filtre ve sıralama değeri. Oran, ekrandaki yüzde puanıdır (50 = %50)."""
    if alan == "tarih":
        return satir.get("tarih")
    if alan == "belge":
        return satir.get("fatura_no") or ""
    if alan == "musteri":
        return satir.get("musteri") or ""
    if alan == "net":
        return satir.get("net_satis")
    if alan == "kar":
        return satir.get("brut_kar")
    if alan == "alacak":
        return satir.get("alacak_f")
    if alan == "karsilanan":
        return satir.get("karsilanan_s")
    if alan == "oran":
        oran = satir.get("oran")
        if oran is None:
            return None
        return Decimal(str(oran)) * Decimal("100")
    if alan == "gerceklesen":
        return satir.get("gerceklesen")
    if alan == "bekleyen":
        return satir.get("bekleyen")
    if alan == "durum":
        return satir.get("durum") or ""
    return None


def _filtre_turu(tur: str) -> str:
    return "sayi" if tur == "yuzde" else tur


def filtrele(satirlar: list[dict], filtreler: list[dict], arama: str = "") -> list[dict]:
    """Sütun filtreleri VE, durum seçimleri VEYA, genel arama VE."""
    aranan = tr_katla(arama).strip()
    sonuc = []
    for s in satirlar:
        degerler = {f["alan"]: ham_deger(s, f["alan"]) for f in filtreler}
        uyarlanmis = []
        for f in filtreler:
            kopya = dict(f)
            kopya["tur"] = _filtre_turu(f.get("tur") or kolon_tur(f.get("alan") or ""))
            uyarlanmis.append(kopya)
        if not satir_uyuyor(degerler, uyarlanmis):
            continue
        if aranan:
            havuz = " ".join(
                tr_katla(x)
                for x in (
                    s.get("fatura_no"),
                    s.get("musteri"),
                    s.get("durum"),
                    s.get("tarih").strftime("%d.%m.%Y") if s.get("tarih") else "",
                )
            )
            if aranan not in havuz:
                continue
        sonuc.append(s)
    return sonuc


class _Ters:
    """Azalan sırada boşlar sonda kalsın diye karşılaştırma terslenir."""

    def __init__(self, deger):
        self.deger = deger

    def __lt__(self, diger):
        return self.deger > diger.deger


def sirala(satirlar: list[dict], alan: str, yon: str) -> list[dict]:
    azalan = yon != "artan"
    tur = kolon_tur(alan)

    def anahtar(s):
        deger = ham_deger(s, alan)
        bos = deger is None or (isinstance(deger, str) and not str(deger).strip())
        if tur in ("metin", "secim"):
            ic = tr_katla(deger)
        elif tur == "tarih":
            ic = deger or date.min
        else:
            ic = deger if deger is not None else Decimal("0")
        return (bos, _Ters(ic) if azalan else ic)

    return sorted(satirlar, key=anahtar)


def filtre_ozet_metni(filtreler: list[dict], arama: str, gorunen: set[str]) -> str:
    baslik = {k: kolon_baslik(k) for k, *_ in KOLONLAR}
    parcalar = []
    if (arama or "").strip():
        parcalar.append(f"Ara: {arama.strip()}")
    for f in filtreler or []:
        alan = f.get("alan")
        ad = baslik.get(alan, alan)
        if alan not in gorunen:
            ad = f"{ad} (gizli)"
        kosul = f.get("kosul") or ""
        if kosul == "arasinda":
            parcalar.append(f"{ad}: {f.get('deger')}–{f.get('deger2')}")
        elif f.get("tur") == "secim":
            sec = f.get("deger") or []
            parcalar.append(f"{ad}: {', '.join(str(x) for x in sec)}")
        elif kosul in {"bos", "bos_degil"}:
            parcalar.append(f"{ad}: {'boş' if kosul == 'bos' else 'dolu'}")
        else:
            parcalar.append(f"{ad}: {f.get('deger')}")
    if not parcalar:
        try:
            return filtre_ozeti(filtreler, baslik)
        except FiltreHatasi:
            return ""
    return " · ".join(parcalar)


def toplamlar(satirlar: list[dict]) -> dict:
    """None, sıfır değildir ve toplama girmez."""
    alanlar = ("net", "kar", "alacak", "karsilanan", "gerceklesen", "bekleyen")
    out = {a: Decimal("0") for a in alanlar}
    sayildi = {a: 0 for a in alanlar}
    for s in satirlar:
        for a in alanlar:
            deger = ham_deger(s, a)
            if deger is None:
                continue
            out[a] += Decimal(str(deger))
            sayildi[a] += 1
    out["adet"] = len(satirlar)
    out["sayildi"] = sayildi
    return out


def para_hucre(deger) -> str:
    if deger is None:
        return "—"
    d = Decimal(str(deger))
    return f"{d:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def yuzde_hucre(oran) -> str:
    if oran is None:
        return "—"
    puan = Decimal(str(oran)) * Decimal("100")
    return "%" + f"{puan:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def hucre_metni(satir: dict, alan: str) -> str:
    if alan == "tarih":
        d = satir.get("tarih")
        return d.strftime("%d.%m.%Y") if d else "—"
    if alan == "oran":
        return yuzde_hucre(satir.get("oran"))
    if alan in _SAYI or alan == "kar":
        return para_hucre(ham_deger(satir, alan))
    metin = ham_deger(satir, alan)
    return "" if metin is None else str(metin)


def excel_yaz(
    yol: Path,
    *,
    firma: str,
    donem_bas: date,
    donem_bit: date,
    degerlendirme: date | None,
    filtre_ozeti: str,
    gorunen: list[str],
    satirlar: list[dict],
    donem_ozet: dict,
    aciklama: str,
) -> None:
    """Gerçek xlsx. Rapor sayfası filtreli kayıt, Özet sayfası dönem geneli."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    rapor = wb.active
    rapor.title = "Rapor"
    ince = Border(
        left=Side(style="thin", color="D1D5DB"),
        right=Side(style="thin", color="D1D5DB"),
        top=Side(style="thin", color="D1D5DB"),
        bottom=Side(style="thin", color="D1D5DB"),
    )
    baslik_font = Font(bold=True, color="FFFFFF")
    baslik_dolgu = PatternFill("solid", fgColor="1E3A5F")
    meta_font = Font(bold=True, color="111827")
    simdi = datetime.now().strftime("%d.%m.%Y %H:%M")
    meta = [
        ("Firma", firma or ""),
        ("Rapor", "Tahsilat ve Mahsup Esaslı Kâr Gerçekleşme Raporu"),
        ("Satış dönemi", f"{donem_bas.strftime('%d.%m.%Y')} – {donem_bit.strftime('%d.%m.%Y')}"),
        ("Tahsilat değerlendirme tarihi", donem_deger(degerlendirme)),
        ("Aktarım zamanı", simdi),
        ("Etkin filtre", filtre_ozeti or "Yok"),
        ("Kapsam", "Filtrelenen sonuç"),
    ]
    for i, (ad, deger) in enumerate(meta, start=1):
        rapor.cell(i, 1, ad).font = meta_font
        rapor.cell(i, 2, deger)
    baslik_satir = len(meta) + 2
    for col, alan in enumerate(gorunen, start=1):
        hucre = rapor.cell(baslik_satir, col, kolon_baslik(alan))
        hucre.font = baslik_font
        hucre.fill = baslik_dolgu
        hucre.alignment = Alignment(horizontal="right" if kolon_tur(alan) in ("sayi", "yuzde") else "left")
        hucre.border = ince
    for sira, s in enumerate(satirlar):
        excel_satir = baslik_satir + 1 + sira
        for col, alan in enumerate(gorunen, start=1):
            hucre = rapor.cell(excel_satir, col)
            hucre.border = ince
            _excel_deger(hucre, s, alan)
    son_veri = baslik_satir + max(len(satirlar), 1)
    if not satirlar:
        for col in range(1, len(gorunen) + 1):
            rapor.cell(baslik_satir + 1, col, None).border = ince
    toplam = toplamlar(satirlar)
    toplam_satir = son_veri + 1
    for col, alan in enumerate(gorunen, start=1):
        hucre = rapor.cell(toplam_satir, col)
        hucre.font = Font(bold=True)
        hucre.border = ince
        if alan == "tarih":
            hucre.value = f"Filtrelenen sonuç · {toplam['adet']} belge"
        elif alan in _SAYI:
            hucre.value = float(toplam[alan])
            hucre.number_format = "#,##0.00"
            hucre.alignment = Alignment(horizontal="right")
        else:
            hucre.value = None
    if gorunen:
        rapor.freeze_panes = f"A{baslik_satir + 1}"
        rapor.auto_filter.ref = (
            f"A{baslik_satir}:{get_column_letter(len(gorunen))}{baslik_satir + len(satirlar)}"
        )
    for col, alan in enumerate(gorunen, start=1):
        rapor.column_dimensions[get_column_letter(col)].width = min(42, max(12, int(KOLON_GENISLIK.get(alan, 14))))
    rapor.column_dimensions["A"].width = max(rapor.column_dimensions["A"].width or 12, 28)
    rapor.page_setup.orientation = "landscape"
    rapor.sheet_properties.tabColor = "1E3A5F"

    ozet = wb.create_sheet("Özet")
    ozet["A1"] = "Kapsam"
    ozet["B1"] = "Satış dönemi geneli"
    ozet["A1"].font = meta_font
    ozet["A2"] = "Firma"
    ozet["B2"] = firma or ""
    ozet["A3"] = "Satış dönemi"
    ozet["B3"] = f"{donem_bas.strftime('%d.%m.%Y')} – {donem_bit.strftime('%d.%m.%Y')}"
    ozet["A4"] = "Açıklama"
    ozet["B4"] = aciklama or ""
    kartlar = (
        ("Toplam ürün brüt satış kârı", donem_ozet.get("toplam_brut_kar")),
        ("Gerçekleşen ürün brüt kârı", donem_ozet.get("gerceklesen_brut_kar")),
        ("Bekleyen tahsilat", donem_ozet.get("bekleyen_tahsilat")),
        ("Bekleyen ürün brüt kârı", donem_ozet.get("bekleyen_brut_kar")),
        ("Hesap dışı belge", donem_ozet.get("hesap_disi")),
    )
    ozet["A6"] = "Satış dönemi geneli"
    ozet["A6"].font = meta_font
    for i, (ad, deger) in enumerate(kartlar, start=7):
        ozet.cell(i, 1, ad).font = meta_font
        hucre = ozet.cell(i, 2, deger if ad == "Hesap dışı belge" else (float(deger) if deger is not None else None))
        if ad != "Hesap dışı belge" and deger is not None:
            hucre.number_format = "#,##0.00"
        if ad == "Bekleyen tahsilat":
            ozet.cell(i, 3, "Dönem geneli Σ(Alacak F − Karşılanan S). Filtreli tablo toplamı değildir.")
    ozet.column_dimensions["A"].width = 42
    ozet.column_dimensions["B"].width = 28
    wb.save(yol)


KOLON_GENISLIK = {k: max(12, g // 8) for k, _b, _t, _h, g, _mn, _mx in KOLONLAR}


def donem_deger(d: date | None) -> str:
    return d.strftime("%d.%m.%Y") if d else ""


def _excel_deger(hucre, satir: dict, alan: str) -> None:
    from openpyxl.styles import Alignment

    tur = kolon_tur(alan)
    if alan == "tarih":
        deger = satir.get("tarih")
        hucre.value = deger if isinstance(deger, date) else None
        hucre.number_format = "DD.MM.YYYY"
        hucre.alignment = Alignment(horizontal="center")
        return
    if tur == "yuzde":
        oran = satir.get("oran")
        if oran is None:
            hucre.value = None
        else:
            hucre.value = float(oran)
            hucre.number_format = "0.00%"
        hucre.alignment = Alignment(horizontal="right")
        return
    if tur == "sayi":
        deger = ham_deger(satir, alan)
        hucre.value = None if deger is None else float(deger)
        hucre.number_format = "#,##0.00"
        hucre.alignment = Alignment(horizontal="right")
        return
    hucre.value = "" if ham_deger(satir, alan) is None else str(ham_deger(satir, alan))
    hucre.alignment = Alignment(horizontal="left")
