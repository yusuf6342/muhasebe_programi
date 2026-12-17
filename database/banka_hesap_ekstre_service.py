"""Mevduat / KMH hesap ekstresi — salt okunur rapor + Excel.

Mali evrak / hareket / cari kaydı ÜRETMEZ. Yalnızca mevcut defter satırlarını okur
(``FinansService.mevduat_hareketleri(limit=0)``) ve dönem özetini hesaplar.

Kapanış = Açılış + Dönem Girişi − Dönem Çıkışı.
Açılış   = hesap açılış bakiyesi + (başlangıç tarihinden önceki tüm giriş − çıkış).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterable

SIFIR = Decimal("0.00")

ALT_TUR_ETIKET = {
    "MEVDUAT": "Vadesiz mevduat",
    "VADELI": "Vadeli mevduat",
    "KMH": "KMH",
}


def _d(val) -> Decimal:
    try:
        return Decimal(str(val if val is not None else 0)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    except Exception:
        return SIFIR


def _tarih(t) -> date | None:
    if t is None or t == "":
        return None
    if isinstance(t, datetime):
        return t.date()
    if isinstance(t, date):
        return t
    try:
        return datetime.strptime(str(t).strip(), "%d.%m.%Y").date()
    except ValueError:
        try:
            return datetime.strptime(str(t).strip()[:10], "%Y-%m-%d").date()
        except ValueError:
            return None


def _satir_normalize(h: dict) -> dict[str, Any]:
    giris = _d(h.get("giris"))
    cikis = _d(h.get("cikis"))
    return {
        "id": h.get("id"),
        "tarih": _tarih(h.get("tarih")),
        "hareket_turu": h.get("hareket_turu") or "",
        "belge_no": h.get("belge_no") or "",
        "cari": h.get("cari") or "",
        "aciklama": h.get("aciklama") or "",
        "giris": giris,
        "cikis": cikis,
    }


def rapor_hesapla(
    hesap: dict[str, Any],
    hareketler: Iterable[dict],
    baslangic: date,
    bitis: date,
    *,
    filtre_aciklamasi: str | None = None,
    rapor_tarihi: date | None = None,
) -> dict[str, Any]:
    """Saf hesap (DB yok): hesap bilgisi + tüm defter satırları → ekstre.

    ``hesap``: ``acilis_bakiyesi`` (+ isteğe bağlı ad/pb/iban/banka/tur/id).
    ``hareketler``: ``mevduat_hareketleri`` biçiminde satırlar (sıra önemsiz).
    """
    if baslangic is None or bitis is None:
        raise ValueError("Başlangıç ve bitiş tarihi zorunludur.")
    if baslangic > bitis:
        raise ValueError("Başlangıç tarihi bitişten sonra olamaz.")

    acilis_hesap = _d(hesap.get("acilis_bakiyesi"))
    satirlar = [_satir_normalize(h) for h in hareketler]
    # Tarihsiz satır atlanır (defterde zorunlu; savunma)
    satirlar = [s for s in satirlar if s["tarih"] is not None]
    satirlar.sort(key=lambda s: (s["tarih"], int(s["id"] or 0)))

    onceki_net = SIFIR
    donem: list[dict[str, Any]] = []
    for s in satirlar:
        if s["tarih"] < baslangic:
            onceki_net += s["giris"] - s["cikis"]
        elif s["tarih"] <= bitis:
            donem.append(s)
    acilis = _d(acilis_hesap + onceki_net)

    bakiye = acilis
    toplam_giris = SIFIR
    toplam_cikis = SIFIR
    cikti: list[dict[str, Any]] = []
    for s in donem:
        bakiye = _d(bakiye + s["giris"] - s["cikis"])
        toplam_giris += s["giris"]
        toplam_cikis += s["cikis"]
        satir = dict(s)
        satir["bakiye"] = bakiye
        cikti.append(satir)
    toplam_giris = _d(toplam_giris)
    toplam_cikis = _d(toplam_cikis)
    kapanis = _d(acilis + toplam_giris - toplam_cikis)

    alt_tur = (hesap.get("alt_hesap_turu") or "MEVDUAT").upper()
    pb = (hesap.get("para_birimi") or "TRY").upper()
    ad = hesap.get("hesap_adi") or ""
    return {
        "hesap_id": hesap.get("id"),
        "hesap_adi": ad,
        "banka_adi": hesap.get("banka_adi") or "",
        "alt_hesap_turu": alt_tur,
        "hesap_turu_etiket": ALT_TUR_ETIKET.get(alt_tur, alt_tur),
        "para_birimi": pb,
        "iban": hesap.get("iban") or "",
        "baslangic": baslangic,
        "bitis": bitis,
        "acilis": acilis,
        "toplam_giris": toplam_giris,
        "toplam_cikis": toplam_cikis,
        "kapanis": kapanis,
        "hareketler": cikti,
        "hareket_sayisi": len(cikti),
        "filtreli": bool(filtre_aciklamasi),
        "filtre_aciklamasi": filtre_aciklamasi or "",
        "rapor_tarihi": rapor_tarihi or date.today(),
        "dosya_kok": dosya_kok(ad, baslangic, bitis, filtreli=bool(filtre_aciklamasi)),
    }


def dosya_kok(hesap_adi: str, baslangic: date, bitis: date, *, filtreli: bool = False) -> str:
    guvenli = "".join(c if c.isalnum() or c in "-_" else "_" for c in (hesap_adi or "hesap"))
    guvenli = guvenli.strip("_") or "hesap"
    ek = "_FILTRELI" if filtreli else ""
    return (
        f"Hesap_Ekstresi_{guvenli}_{baslangic.strftime('%Y%m%d')}_{bitis.strftime('%Y%m%d')}{ek}"
    )


def _hesap_bilgi_oku(hesap_id: int) -> dict[str, Any]:
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from database.database import get_session
    from database.models.finans import FinansHesabi

    with get_session() as session:
        h = session.scalar(
            select(FinansHesabi)
            .where(FinansHesabi.id == int(hesap_id))
            .options(selectinload(FinansHesabi.banka_karti))
        )
        if h is None:
            raise ValueError("Hesap bulunamadı.")
        bk = h.banka_karti
        banka = (getattr(bk, "banka_adi", None) if bk else None) or h.banka_adi or ""
        iban = (h.iban or "").strip() or (getattr(bk, "iban", None) or "" if bk else "")
        return {
            "id": int(h.id),
            "hesap_adi": h.hesap_adi or "",
            "banka_adi": banka,
            "alt_hesap_turu": (h.alt_hesap_turu or "MEVDUAT").upper(),
            "hesap_turu": (h.hesap_turu or "").upper(),
            "para_birimi": (h.para_birimi or "TRY").upper(),
            "iban": iban,
            "acilis_bakiyesi": Decimal(str(h.acilis_bakiyesi or 0)),
        }


def rapor_verisi(
    hesap_id: int,
    baslangic: date,
    bitis: date,
    *,
    filtre_aciklamasi: str | None = None,
) -> dict[str, Any]:
    """MEVDUAT / VADELI / KMH hesabı için dönem ekstresi (yalnız okuma)."""
    from database.finans_service import FinansService

    hesap = _hesap_bilgi_oku(int(hesap_id))
    from database.models.finans import mevduat_kmh_turu_mu

    alt = (hesap["alt_hesap_turu"] or "").strip().upper()
    if not (mevduat_kmh_turu_mu(alt) or alt == "VADELI" or alt.startswith("VADELI")):
        raise ValueError("Hesap ekstresi yalnız mevduat/KMH / vadeli hesaplar için üretilir.")
    hareketler = FinansService.mevduat_hareketleri(int(hesap_id), limit=0)
    return rapor_hesapla(
        hesap, hareketler, baslangic, bitis, filtre_aciklamasi=filtre_aciklamasi
    )


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

TARIH_FORMAT = "DD.MM.YYYY"
TUTAR_FORMAT = "#,##0.00"

SUTUNLAR = (
    "Tarih",
    "Hareket / Evrak",
    "Belge No",
    "Cari / Banka",
    "Giriş",
    "Çıkış",
    "Bakiye",
    "Açıklama",
)


def excel_kaydet(rapor: dict, yol: str | Path) -> Path:
    """Gerçek xlsx: tarihler tarih hücresi, tutarlar sayısal."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    yol = Path(yol)
    kenar = Border(
        left=Side(style="thin", color="C6CCD3"),
        right=Side(style="thin", color="C6CCD3"),
        top=Side(style="thin", color="C6CCD3"),
        bottom=Side(style="thin", color="C6CCD3"),
    )
    wb = Workbook()
    ws = wb.active
    ws.title = "Hesap Ekstresi"

    baslik = f"Hesap Ekstresi — {rapor.get('hesap_turu_etiket') or ''}"
    if rapor.get("filtreli"):
        baslik += " (FİLTRELİ LİSTE)"
    ws.append([baslik])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])

    meta = [
        ("Hesap", rapor.get("hesap_adi")),
        ("Banka", rapor.get("banka_adi")),
        ("IBAN", rapor.get("iban")),
        ("Para birimi", rapor.get("para_birimi")),
        ("Dönem başlangıcı", rapor.get("baslangic")),
        ("Dönem bitişi", rapor.get("bitis")),
        ("Rapor tarihi", rapor.get("rapor_tarihi")),
    ]
    if rapor.get("filtreli"):
        meta.append(("Filtre", rapor.get("filtre_aciklamasi") or "Sütun filtreleri uygulandı"))
    for etiket, deger in meta:
        ws.append([etiket, deger])
        c = ws.cell(row=ws.max_row, column=2)
        if isinstance(deger, date):
            c.number_format = TARIH_FORMAT
            c.alignment = Alignment(horizontal="left")
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)

    ws.append([])
    ozet = [
        ("Açılış bakiyesi", rapor["acilis"]),
        ("Dönem girişi", rapor["toplam_giris"]),
        ("Dönem çıkışı", rapor["toplam_cikis"]),
        ("Kapanış bakiyesi", rapor["kapanis"]),
    ]
    for etiket, deger in ozet:
        ws.append([etiket, float(deger)])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        ws.cell(row=ws.max_row, column=2).number_format = TUTAR_FORMAT

    ws.append([])
    ws.append(list(SUTUNLAR))
    baslik_satiri = ws.max_row
    dolgu = PatternFill("solid", fgColor="DDE6F2")
    for col in range(1, len(SUTUNLAR) + 1):
        c = ws.cell(row=baslik_satiri, column=col)
        c.font = Font(bold=True)
        c.fill = dolgu

    def _yaz_satir(tarih, tur, belge, cari, giris, cikis, bakiye, aciklama):
        ws.append([
            tarih,
            tur,
            belge,
            cari,
            float(giris) if giris is not None else None,
            float(cikis) if cikis is not None else None,
            float(bakiye) if bakiye is not None else None,
            aciklama,
        ])
        r = ws.max_row
        if isinstance(tarih, date):
            ws.cell(row=r, column=1).number_format = TARIH_FORMAT
        for col in (5, 6, 7):
            ws.cell(row=r, column=col).number_format = TUTAR_FORMAT

    _yaz_satir(rapor["baslangic"], "Açılış / devir", "", "", None, None, rapor["acilis"], "")
    for h in rapor["hareketler"]:
        _yaz_satir(
            h["tarih"],
            h["hareket_turu"],
            h["belge_no"],
            h["cari"],
            h["giris"],
            h["cikis"],
            h["bakiye"],
            h["aciklama"],
        )
    _yaz_satir(
        rapor["bitis"],
        "Kapanış",
        "",
        "",
        rapor["toplam_giris"],
        rapor["toplam_cikis"],
        rapor["kapanis"],
        "",
    )
    for col in range(1, len(SUTUNLAR) + 1):
        ws.cell(row=ws.max_row, column=col).font = Font(bold=True)
    for r in range(baslik_satiri, ws.max_row + 1):
        for col in range(1, len(SUTUNLAR) + 1):
            ws.cell(row=r, column=col).border = kenar

    ws.freeze_panes = ws.cell(row=baslik_satiri + 1, column=1)
    for col, w in enumerate((14, 24, 18, 28, 16, 16, 16, 40), start=1):
        ws.column_dimensions[get_column_letter(col)].width = w

    yol.parent.mkdir(parents=True, exist_ok=True)
    wb.save(yol)
    return yol
