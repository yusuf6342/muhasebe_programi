"""Kesin kayıtlardan PDF üretir; mevcut masaüstü baskı şablonlarını değiştirmez."""
from __future__ import annotations

import tempfile
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from database.database import get_session
from database.session_manager import oturum
from mobil import okuma
from mobil.ortak import D, Hata, gerekli

KOK = Path(__file__).resolve().parents[1]


def para(v) -> str:
    if v is None:
        return "—"
    s = f"{D(v):,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def miktar(v) -> str:
    if v is None:
        return "—"
    return format(D(v).normalize(), "f").replace(".", ",")


def _font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "MobilArial" in pdfmetrics.getRegisteredFontNames():
        return "MobilArial", "MobilArial-Bold"
    adaylar = [
        (Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/arialbd.ttf")),
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
         Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
    ]
    for a, b in adaylar:
        if a.is_file() and b.is_file():
            pdfmetrics.registerFont(TTFont("MobilArial", str(a)))
            pdfmetrics.registerFont(TTFont("MobilArial-Bold", str(b)))
            return "MobilArial", "MobilArial-Bold"
    raise RuntimeError("Türkçe PDF yazı tipi bulunamadı.")


def _olustur(baslik, bilgiler, basliklar, satirlar, sonlar=(), genislikler=None, test=False) -> bytes:
    import io
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    normal, kalin = _font()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm, title=baslik)
    st = ParagraphStyle("n", fontName=normal, fontSize=9, leading=12)
    sb = ParagraphStyle("b", parent=st, fontName=kalin, textColor=colors.white)
    sh = ParagraphStyle("h", fontName=kalin, fontSize=17, leading=21, textColor=colors.HexColor("#102A43"))

    def p(x, style=st):
        return Paragraph(escape("" if x is None else str(x)), style)

    icerik = [p("Cin Muhasebe — " + (oturum.firma_unvan or "")), Spacer(1, 4 * mm), p(baslik, sh)]
    if test:
        icerik.append(p("TEST ORTAMI — GERÇEK BELGE DEĞİLDİR"))
    icerik.append(Spacer(1, 4 * mm))
    for a, b in bilgiler:
        icerik.append(p(f"{a}: {'' if b is None else b}"))
    icerik.append(Spacer(1, 4 * mm))
    if basliklar:
        data = [[p(x, sb) for x in basliklar]] + [[p(x) for x in r] for r in satirlar]
        toplam = A4[0] - 28 * mm
        oran = genislikler or [1] * len(basliklar)
        t = Table(data, colWidths=[toplam * x / sum(oran) for x in oran], repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#102A43")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#D9DEE5")),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        icerik.append(t)
    icerik.append(Spacer(1, 4 * mm))
    for a, b in sonlar:
        icerik.append(p(f"{a}: {b}", ParagraphStyle("s", parent=st, fontName=kalin, alignment=2)))
    doc.build(icerik)
    return buf.getvalue()


def uret(tur: str, bid: int, q: dict, *, test=False) -> tuple[bytes, str]:
    gerekli("pdf")
    if tur in ("satis", "alis"):
        v = okuma.fatura_detay(tur, bid)
        if "tutar" not in v:
            raise Hata(403, "yetkisiz", "Bu belgenin fiyatlarını görme yetkiniz yok.")
        with tempfile.TemporaryDirectory(prefix="cin_mobil_pdf_") as tmp:
            hedef = Path(tmp) / "belge.pdf"
            from invoice_print.pdf_service import render_invoice_to_pdf

            if tur == "satis":
                from invoice_print.builder import build_invoice_print_model
                vm = build_invoice_print_model(bid)
            else:
                vm = _alis_modeli(bid)
            render_invoice_to_pdf(vm, hedef)
            return hedef.read_bytes(), f'{v["belge_no"]}.pdf'
    if tur == "siparis":
        v = okuma.siparis_detay(bid)
        gerekli("fiyat")
        from invoice_print import siparis_cikti

        with tempfile.TemporaryDirectory(prefix="cin_mobil_pdf_") as tmp:
            hedef = Path(tmp) / "siparis.pdf"
            siparis_cikti.pdf_olustur(siparis_cikti.cikti_modeli(bid), hedef)
            return hedef.read_bytes(), f'{v["belge_no"]}.pdf'
    if tur == "alis_siparis":
        from mobil import ticari

        v = ticari.alis_siparis_detay(bid)
        if "tutar" not in v:
            raise Hata(403, "yetkisiz", "Bu belgenin fiyatlarını görme yetkiniz yok.")
        satirlar = [[x["urun_adi"], f'{miktar(x["miktar"])} {x["birim"]}',
                     para(x["birim_fiyat"]), f'%{miktar(x["kdv_orani"])}', para(x["toplam"])]
                    for x in v["satirlar"]]
        t = v["toplamlar"]
        return _olustur(
            "Alış Siparişi",
            [("Sipariş no", v["belge_no"]), ("Tarih", v["tarih"]), ("Tedarikçi", v["cari"]),
             ("Depo", v["depo"]), ("Beklenen teslim", v["termin_tarihi"]),
             ("Durum", v["durum"]), ("Açıklama", v["aciklama"])],
            ["Ürün", "Miktar", "Birim fiyat", "KDV", "Toplam"], satirlar,
            [("İskonto", para(t["iskonto"]) + " TRY"), ("KDV", para(t["kdv"]) + " TRY"),
             ("Genel toplam", para(t["genel_toplam"]) + " TRY")],
            [3, 1.3, 1.3, 0.8, 1.3], test,
        ), f'{v["belge_no"]}.pdf'
    if tur == "odeme":
        v = okuma.tahsilat_detay(bid, tur="odeme")
        if (v["durum"] or "") in ("IPTAL", "İPTAL"):
            raise Hata(409, "iptal", "İptal edilmiş ödemenin makbuzu paylaşılamaz.")
        satirlar = [[x["odeme_sekli"], x["hesap"], para(x["tutar"])] for x in v["satirlar"]]
        son = [("Toplam ödeme", para(v["tutar"]) + " TRY"), ("Kalan avans", para(v["avans"]) + " TRY")]
        for x in v["dagitim"]:
            son.append((f'Kapatılan {x["evrak_no"]}', para(x["tutar"]) + " TRY"))
        for x in v.get("masraflar", []):
            son.append(("Ayrı banka masrafı", para(x["tutar"]) + " TRY"))
        return _olustur(
            "Ödeme Makbuzu",
            [("Makbuz no", v["makbuz_no"]), ("Belge no", v["belge_no"]), ("Tarih", v["tarih"]),
             ("Cari", v["cari"]), ("Açıklama", v["aciklama"])],
            ["Ödeme yöntemi", "Hesap", "Tutar"], satirlar, son, [2, 2, 1], test,
        ), f'{v["makbuz_no"]}.pdf'
    if tur == "tahsilat":
        v = okuma.tahsilat_detay(bid)
        if (v["durum"] or "") in ("IPTAL", "İPTAL"):
            raise Hata(409, "iptal", "İptal edilmiş tahsilatın makbuzu paylaşılamaz.")
        satirlar = [[x["odeme_sekli"], x["hesap"], para(x["tutar"])] for x in v["satirlar"]]
        son = [("Toplam tahsilat", para(v["tutar"]) + " TRY"), ("Kalan avans", para(v["avans"]) + " TRY")]
        for x in v["dagitim"]:
            son.append((f'Kapatılan {x["evrak_no"]}', para(x["tutar"]) + " TRY"))
        return _olustur(
            "Tahsilat Makbuzu",
            [("Makbuz no", v["makbuz_no"]), ("Belge no", v["belge_no"]), ("Tarih", v["tarih"]),
             ("Cari", v["cari"]), ("Açıklama", v["aciklama"])],
            ["Ödeme yöntemi", "Hesap", "Tutar"], satirlar, son, [2, 2, 1], test,
        ), f'{v["makbuz_no"]}.pdf'
    if tur == "ekstre":
        from database.cari_bakiye_service import net_bakiye

        gerekli("cari")
        with get_session() as s:
            c = okuma.cari_getir(s, bid)
            ad, kod = c.unvan, c.cari_kodu
        hareketler = list(reversed(okuma.cari_hareketleri(bid, q, tum=True)))
        b = net_bakiye(bid)
        bilgiler = [("Cari", f"{kod} — {ad}")]
        if q.get("bas") or q.get("son"):
            bilgiler.append(("Tarih aralığı", f'{q.get("bas") or "…"} — {q.get("son") or "…"}'))
        return _olustur(
            "Cari Ekstre", bilgiler, ["Tarih", "Belge", "Açıklama", "Borç", "Alacak"],
            [[h["tarih"], h["belge_no"], h["aciklama"], para(h["borc"]), para(h["alacak"])] for h in hareketler],
            [("Güncel bakiye", f'{para(abs(D(b["bakiye"])))} TRY {okuma._yon(D(b["bakiye"]))}'),
             ("Seçili hareketler borç", para(sum((h["borc"] for h in hareketler), Decimal("0")))),
             ("Seçili hareketler alacak", para(sum((h["alacak"] for h in hareketler), Decimal("0"))))],
            [1.2, 1.5, 3, 1.3, 1.3], test,
        ), f"ekstre-{bid}.pdf"
    raise Hata(404, "bulunamadi", "PDF türü bulunamadı.")


def _alis_modeli(bid):
    from database.models.alis_faturasi import AlisFaturasi
    from invoice_print.builder import build_from_satirlar

    with get_session() as s:
        f = s.get(AlisFaturasi, bid)
        okuma.belge_kontrol(s, f)
        c = f.cari
        return build_from_satirlar(
            fatura_id=int(f.id), fatura_no=f.fatura_no, fatura_tarihi=f.fatura_tarihi,
            islem_saati=f.islem_saati or "", vade_tarihi=f.vade_tarihi, vade_gunu=f.vade_gunu,
            depo=f.depo or "", para_birimi=f.para_birimi or "TRY", kur=f.kur,
            kur_tarihi=f.kur_tarihi, durum=f.durum or "", onaylandi=bool(f.onaylandi),
            aciklama=f.aciklama or "",
            satirlar_dict=[
                {a: getattr(x, a) for a in (
                    "urun_kodu", "urun_adi", "aciklama", "miktar", "birim", "birim_fiyat",
                    "iskonto_orani", "iskonto_orani_2", "iskonto_orani_3", "kdv_orani", "fiyat_kdv_dahil")}
                for x in f.satirlar
            ],
            musteri={
                "cari_kodu": c.cari_kodu or "", "unvan": c.unvan or "",
                "vergi_dairesi": c.vergi_dairesi or "", "vergi_no": c.vergi_numarasi or "",
                "adres": c.adres or "", "ilce": c.ilce or "", "il": c.il or "",
                "telefon": c.telefon or "", "email": c.email or "",
            },
            odeme_sekli=f.odeme_sekli or "", tahsilat_tutari=f.odeme_tutari or 0,
            tl_genel_db=D(f.tl_genel_toplam) if f.tl_genel_toplam is not None else None,
            tl_brut_db=D(f.tl_brut_toplam) if f.tl_brut_toplam is not None else None,
            genel_islem_turu=f.genel_islem_turu, genel_islem_orani=f.genel_islem_orani,
            genel_islem_tutari=f.genel_islem_tutari, belge_turu="ALIŞ FATURASI",
        )
