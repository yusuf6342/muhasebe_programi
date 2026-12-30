"""Sarf tüketim fişi A4 çıktısı ve önizlemesi."""

from __future__ import annotations

import base64
import shutil
import tkinter as tk
import uuid
from decimal import Decimal
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from xml.sax.saxutils import escape


def para(v) -> str:
    if v is None:
        return "—"
    s = f"{Decimal(str(v)):,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def sayi(v, en_az: int = 0) -> str:
    if v is None:
        return "—"
    s = f"{Decimal(str(v)):,.4f}"
    tam, kesir = s.split(".")
    kesir = kesir.rstrip("0").ljust(en_az, "0")
    tam = tam.replace(",", ".")
    return f"{tam},{kesir}" if kesir else tam


def pdf_olustur(fis: dict, hedef: Path) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from database.models.sarf_tuketim import DURUM_IPTAL, DURUM_TASLAK

    duz, kalin = "Helvetica", "Helvetica-Bold"
    try:
        pdfmetrics.registerFont(TTFont("CinSegoe", r"C:\Windows\Fonts\segoeui.ttf"))
        pdfmetrics.registerFont(TTFont("CinSegoeBold", r"C:\Windows\Fonts\segoeuib.ttf"))
        duz, kalin = "CinSegoe", "CinSegoeBold"
    except Exception:  # noqa: BLE001
        pass

    lacivert = colors.HexColor("#1F3A5F")
    gri = colors.HexColor("#B8C0CC")
    kenar = 32
    gen = A4[0] - 2 * kenar
    doc = SimpleDocTemplate(str(hedef), pagesize=A4, leftMargin=kenar, rightMargin=kenar, topMargin=30,
                            bottomMargin=36, title=f"Sarf Tüketim Fişi {fis['fis_no']}")
    firma = ParagraphStyle("sf", fontName=kalin, fontSize=11, leading=14)
    baslik = ParagraphStyle("sb", fontName=kalin, fontSize=16, leading=20, textColor=lacivert)
    govde = ParagraphStyle("sg", fontName=duz, fontSize=9, leading=11.5)
    etiket = ParagraphStyle("se", parent=govde, fontName=kalin)
    hucre = ParagraphStyle("sh", fontName=duz, fontSize=8, leading=10)
    hucre_s = ParagraphStyle("shs", parent=hucre, alignment=2)
    ust = ParagraphStyle("su", fontName=kalin, fontSize=8, leading=10, textColor=colors.white, alignment=1)
    durum_s = ParagraphStyle("sd", fontName=kalin, fontSize=14, leading=18, alignment=2,
                             textColor=colors.HexColor("#B42318"))

    def p(m, st=govde):
        return Paragraph(escape(str(m or "")).replace("\n", "<br/>"), st)

    durum = fis["durum"]
    damga = {DURUM_TASLAK: "TASLAK", DURUM_IPTAL: "İPTAL"}.get(durum, "")
    firma_ad = fis.get("firma") or ""
    if fis.get("sube"):
        firma_ad = f"{firma_ad} — {fis['sube']}"
    ust_t = Table([[p(firma_ad, firma), p(damga, durum_s)], [p("SARF TÜKETİM FİŞİ", baslik), ""]],
                  colWidths=[gen * 0.75, gen * 0.25])
    ust_t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    bilgi = Table([
        [p("Fiş No", etiket), p(fis["fis_no"]), p("Tarih", etiket), p(fis["fis_tarihi"].strftime("%d.%m.%Y"))],
        [p("Depo", etiket), p(fis["depo"]), p("Kullanım Yeri", etiket), p(fis["kullanim_yeri"])],
        [p("Açıklama", etiket), p(fis.get("aciklama") or "—"), "", ""],
    ], colWidths=[70, gen / 2 - 70, 80, gen / 2 - 80])
    bilgi.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, gri), ("SPAN", (1, 2), (3, 2)),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))

    basliklar = ("Sıra", "Stok Kodu", "Malzeme Adı", "Birim", "Miktar", "Birim Maliyeti", "Tutar", "Açıklama")
    oran = (0.05, 0.13, 0.27, 0.07, 0.09, 0.11, 0.11, 0.17)
    veri = [[p(b, ust) for b in basliklar]]
    for i, s in enumerate(fis["satirlar"], 1):
        veri.append([p(i, hucre_s), p(s["stok_kodu"], hucre), p(s["stok_adi"], hucre), p(s["birim"], hucre),
                     p(sayi(s["miktar"]), hucre_s), p(sayi(s["birim_maliyet"], 2), hucre_s),
                     p(para(s["tutar"]), hucre_s), p(s.get("aciklama"), hucre)])
    tablo = Table(veri, colWidths=[gen * o for o in oran], repeatRows=1)
    tablo.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), lacivert), ("GRID", (0, 0), (-1, -1), 0.5, gri),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]))
    toplam_ad = "Toplam Tüketim Maliyeti" + (" (tahmini)" if fis.get("tahmini") else "")
    toplam = Table([[p(toplam_ad, etiket), p(para(fis.get("toplam_maliyet")),
                                             ParagraphStyle("st", parent=etiket, alignment=2))]],
                   colWidths=[190, 100], hAlign="RIGHT")
    toplam.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, lacivert),
                                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F1F4F8"))]))
    imza_s = ParagraphStyle("si", parent=etiket, alignment=1)
    imza = Table([[p("Düzenleyen", imza_s), "", p("Teslim Alan", imza_s)],
                  [p(fis.get("onaylayan") or fis.get("olusturan") or "", ParagraphStyle("sia", parent=govde,
                                                                                        alignment=1)), "", ""]],
                 colWidths=[gen * 0.4, gen * 0.2, gen * 0.4], rowHeights=[18, 50])
    imza.setStyle(TableStyle([("BOX", (0, 0), (0, 1), 0.5, gri), ("BOX", (2, 0), (2, 1), 0.5, gri),
                              ("VALIGN", (0, 1), (-1, 1), "TOP")]))
    akis = [ust_t, Spacer(1, 8), bilgi, Spacer(1, 10), tablo, Spacer(1, 8), toplam]
    if durum == DURUM_IPTAL and fis.get("iptal_nedeni"):
        akis += [Spacer(1, 6), p(f"İptal nedeni: {fis['iptal_nedeni']}")]
    akis += [Spacer(1, 24), KeepTogether(imza)]

    def alt(c, d):
        c.saveState()
        c.setFont(duz, 8)
        c.setFillColor(colors.grey)
        c.drawString(kenar, 20, f"{fis['fis_no']}" + (f" — {damga}" if damga else ""))
        c.drawRightString(A4[0] - kenar, 20, f"Sayfa {d.page}")
        c.restoreState()

    doc.build(akis, onFirstPage=alt, onLaterPages=alt)
    return Path(hedef)


def gecici_pdf(fis: dict) -> Path:
    from invoice_print.pdf_service import eski_onizleme_pdflerini_temizle, onizleme_klasoru

    eski_onizleme_pdflerini_temizle()
    return pdf_olustur(fis, onizleme_klasoru() / f"onizleme_sarf_{uuid.uuid4().hex}.pdf")


def onizle(parent, fis: dict) -> tk.Toplevel:
    from makbuz_cikti import onizleme_goruntuleri

    pdf = gecici_pdf(fis)
    pen = tk.Toplevel(parent)
    pen.title(f"Baskı Önizleme — {fis['fis_no']}")
    pen.geometry("820x860")
    pen.transient(parent)
    arac = ttk.Frame(pen, padding=6)
    arac.pack(fill="x")

    def yazdir():
        from invoice_print.yazici import pdf_yazdir
        from irsaliye_cikti_ui import yazici_sec

        try:
            yazici = yazici_sec(pen, f"Sarf Tüketim Fişi {fis['fis_no']}")
            if not yazici:
                return
            n = pdf_yazdir(pdf, yazici, belge_adi=f"Sarf Tüketim Fişi {fis['fis_no']}")
            messagebox.showinfo("Yazdır", f"{n} sayfa «{yazici}» yazıcısına gönderildi.", parent=pen)
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Yazdır", str(hata), parent=pen)

    def kaydet():
        yol = filedialog.asksaveasfilename(parent=pen, defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                           initialfile=f"{fis['fis_no']}.pdf")
        if yol:
            shutil.copyfile(pdf, yol)

    ttk.Button(arac, text="Yazdır", command=yazdir).pack(side="left")
    ttk.Button(arac, text="PDF Kaydet", command=kaydet).pack(side="left", padx=6)
    ttk.Button(arac, text="Kapat", command=pen.destroy).pack(side="right")
    tuval = tk.Canvas(pen, bg="#D5DAE1", highlightthickness=0)
    kay = ttk.Scrollbar(pen, orient="vertical", command=tuval.yview)
    tuval.configure(yscrollcommand=kay.set)
    kay.pack(side="right", fill="y")
    tuval.pack(fill="both", expand=True)
    pen._resimler = []
    y = 10
    for png in onizleme_goruntuleri(pdf.read_bytes(), 760):
        img = tk.PhotoImage(master=pen, data=base64.b64encode(png))
        pen._resimler.append(img)
        tuval.create_image(15, y, image=img, anchor="nw")
        y += img.height() + 10
    tuval.configure(scrollregion=(0, 0, 790, y))
    tuval.bind("<MouseWheel>", lambda e: tuval.yview_scroll(int(-e.delta / 120), "units"))
    return pen
