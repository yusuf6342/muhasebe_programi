"""Servis takibi formları ve ürün etiketi. Mevcut evrak şablonlarına dokunmaz."""
from __future__ import annotations

import io
from xml.sax.saxutils import escape

from database import servis_takip_service as srv

FORMLAR = {
    "kabul": ("ÜRÜN KABUL FORMU", ("KABUL",)),
    "gonderim": ("SERVİSE GÖNDERİM FORMU", ("GONDER", "YONLENDIR")),
    "teslim": ("MÜŞTERİYE TESLİM FORMU", ("TESLIM", "DOGRUDAN", "DEGISIM")),
}


def _zaman(o):
    return f"{o['tarih']:%d.%m.%Y} " + (o["saat"][:5] if o["saat"] else "(saati bilinmiyor)")


def form_gruplari(k, form):
    turler = FORMLAR[form][1]
    gruplar = {}
    for o in k["olaylar"]:
        if o["gecerli"] and o["tur"] in turler and (o["tur"] != "DEGISIM" or o["veri"].get("yeni_hedef") == "C"):
            gruplar.setdefault(o["grup"], []).append(o)
    return gruplar


def form_verisi(kid, form, grup=None) -> dict:
    """Formu yalnız seçilen hareket grubunun gerçek miktarları ve kayıt anı bilgileriyle kurar."""
    srv._gerek("cikti")
    if form not in FORMLAR:
        raise srv.ServisHatasi("Form türü geçersiz.")
    k = srv.getir(kid)
    if k["durum"] == "TASLAK":
        raise srv.ServisHatasi("Taslak için kabul formu basılamaz.")
    gruplar = form_gruplari(k, form)
    if not gruplar:
        raise srv.ServisHatasi("Bu form için kayıtlı hareket yok.")
    grup = grup or list(gruplar)[-1]
    if grup not in gruplar:
        raise srv.ServisHatasi("Seçilen hareket bu forma ait değil.")
    olaylar = gruplar[grup]
    o0, d0 = olaylar[0], olaylar[0]["veri"]
    g0 = d0["goruntu"]
    satirlar = {x["id"]: x for x in k["satirlar"]}
    per = o0["personel_ad"] or "Bilinmiyor"
    karsi = o0["karsi_kisi"] or "Bilinmiyor"
    bilgi = [("Takip No", k["takip_no"]), ("Tarih / Saat", _zaman(o0)),
             ("Ürün Sahibi", g0["sahip_ad"]), ("Telefon", g0.get("telefon") or "—")]
    if form == "kabul":
        bilgi += [("Ürünü Getiren", karsi), ("Teslim Alan Personel", per)]
        if g0.get("irtibat_ad"):
            bilgi.append(("Teslim İrtibatı", f"{g0['irtibat_ad']} {g0.get('irtibat_telefon') or ''}".strip()))
        imza = [("Teslim Eden", o0["karsi_kisi"] or ""), ("Teslim Alan (Firma)", o0["personel_ad"] or "")]
    elif form == "gonderim":
        bilgi += [("Gönderen", d0["kaynak_ad"] if o0["tur"] == "YONLENDIR" else (k["firma"] or "Mağaza")),
                  ("Servis / Tedarikçi", f"{d0.get('servis_ad', '')} {d0.get('servis_tel') or ''}".strip())]
        if o0["tur"] == "GONDER":
            bilgi.append(("Teslim Eden Personel", per))
        bilgi += [("Karşı Tarafta Teslim Alan", karsi), ("Dış Servis Fiş No", d0.get("dis_fis_no") or "—")]
        if d0.get("kargo_firma"):
            bilgi.append(("Kargo / Takip No", f"{d0['kargo_firma']} / {d0.get('kargo_no') or '—'}"))
        imza = [("Teslim Eden", o0["personel_ad"] or ""), ("Teslim Alan", o0["karsi_kisi"] or "")]
    else:
        kaynak = d0["kaynak_ad"] if o0["tur"] == "DOGRUDAN" or not o0["personel_ad"] and o0["tur"] == "DEGISIM" \
            else (k["firma"] or "Mağaza")
        bilgi += [("Teslim Eden Taraf", kaynak), ("Teslim Alan Kişi", karsi)]
        if d0.get("rol"):
            bilgi.append(("Teslim Eden Personel", per))
        if d0.get("yetki_teyit"):
            bilgi.append(("Teslim Yetkisi", f"{d0.get('adina')} adına: {d0['yetki_teyit']}"))
        if d0.get("teyit"):
            bilgi.append(("Teslim Teyidi", d0["teyit"]))
        fisler = sorted({f for o in olaylar for f in satirlar[o["satir_id"]]["ozet"]["fisler"]})
        if fisler:
            bilgi.append(("Dış Servis Fiş No", ", ".join(fisler)))
        imza = [("Teslim Eden", o0["personel_ad"] or ""), ("Teslim Alan", o0["karsi_kisi"] or "")]
    if d0.get("referans"):
        bilgi.append(("Belge Referansı", d0["referans"]))
    kalemler = []
    for o in olaylar:
        x, d = satirlar[o["satir_id"]], o["veri"]
        g = d["goruntu"]
        adlar = {a["id"]: a["ad"] for a in x["veri"].get("aksesuarlar", [])}
        urun, seri, ek = g["urun_adi"], g.get("seri_no") or "", []
        mm = " ".join(a for a in (g.get("marka"), g.get("model")) if a)
        if mm and not g.get("yeni_urun"):
            ek.append(mm)
        if form == "kabul":
            for a, e in (("ariza", "Bildirilen arıza"), ("gozlem", "İlk gözlem"), ("hasar", "Görünür hasar")):
                if x["veri"].get(a):
                    ek.append(f"{e}: {x['veri'][a]}")
            ek.append(f"Garanti: {srv.GARANTI.get(x['veri'].get('kabul_garanti') or x['veri'].get('garanti'), '')}")
        else:
            if x["veri"].get("ariza") and form == "gonderim":
                ek.append(f"Arıza: {x['veri']['ariza']}")
            if d.get("sonuc"):
                ek.append(f"Sonuç: {srv.SONUCLAR[d['sonuc']]}")
        if o["tur"] == "DEGISIM":
            ek.append(f"Değişim. Eski ürün: {urun} {seri} → {d['hedef_ad']}")
            urun, seri = d["yeni_urun"], d.get("yeni_seri") or ""
        if d.get("eksik_gerekce"):
            ek.append(f"EKSİK AKSESUAR: {d['eksik_gerekce']} (Teyit: {d['eksik_teyit']})")
        kalemler.append({"sira": g["sira"], "urun": urun, "seri": seri, "detay": "\n".join(ek),
                         "miktar": f"{srv.sayi(o['miktar'])} {g['birim']}",
                         "aksesuar": ", ".join(f"{adlar.get(a, a)} × {srv.sayi(q)}"
                                               for a, q in (d.get("aksesuarlar") or {}).items()) or "—"})
    return {"baslik": FORMLAR[form][0], "takip_no": k["takip_no"], "firma": k["firma"], "bilgi": bilgi,
            "kalemler": kalemler, "aciklama": d0.get("aciklama") or (k["veri"].get("not") if form == "kabul" else ""),
            "imza": imza, "duzeltilmis": any(o["veri"].get("ilk_deger") for o in olaylar)}


def _fontlar():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    try:
        pdfmetrics.registerFont(TTFont("CinSegoe", r"C:\Windows\Fonts\segoeui.ttf"))
        pdfmetrics.registerFont(TTFont("CinSegoeBold", r"C:\Windows\Fonts\segoeuib.ttf"))
        return "CinSegoe", "CinSegoeBold"
    except Exception:  # noqa: BLE001
        return "Helvetica", "Helvetica-Bold"


def pdf_uret(kid, form, grup=None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    f = form_verisi(kid, form, grup)
    duz, kalin = _fontlar()
    lac, gri = colors.HexColor("#1F3A5F"), colors.HexColor("#B8C0CC")
    out = io.BytesIO()
    gen = A4[0] - 64
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=32, rightMargin=32, topMargin=30, bottomMargin=36,
                            title=f"{f['baslik']} {f['takip_no']}")
    g = ParagraphStyle("g", fontName=duz, fontSize=9, leading=12)
    b = ParagraphStyle("b", parent=g, fontName=kalin)
    u = ParagraphStyle("u", parent=b, textColor=colors.white)
    orta = ParagraphStyle("o", parent=g, alignment=1)

    def p(m, st=g):
        return Paragraph(escape(str(m or "")).replace("\n", "<br/>"), st)

    hucre = [[p(a, b), p(v)] for a, v in f["bilgi"]]
    if len(hucre) % 2:
        hucre.append(["", ""])
    bilgi = Table([hucre[i] + hucre[i + 1] for i in range(0, len(hucre), 2)],
                  colWidths=[105, gen / 2 - 105] * 2)
    bilgi.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, gri), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    veri = [[p(a, u) for a in ("No", "Ürün / Açıklama", "Seri No", "Miktar", "Aksesuarlar")]]
    for x in f["kalemler"]:
        veri.append([p(x["sira"]), [p(x["urun"], b)] + ([p(x["detay"])] if x["detay"] else []),
                     p(x["seri"] or "—"), p(x["miktar"]), p(x["aksesuar"])])
    tablo = Table(veri, colWidths=[gen * o for o in (0.06, 0.44, 0.17, 0.12, 0.21)], repeatRows=1)
    tablo.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), lac), ("GRID", (0, 0), (-1, -1), 0.5, gri),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    (a1, n1), (a2, n2) = f["imza"]
    imza = Table([[p(a1, orta), "", p(a2, orta)], [p(n1, orta), "", p(n2, orta)], [p("İmza", orta), "", p("İmza", orta)]],
                 colWidths=[gen * 0.4, gen * 0.2, gen * 0.4], rowHeights=[18, 18, 50])
    imza.setStyle(TableStyle([("BOX", (0, 0), (0, 2), 0.5, gri), ("BOX", (2, 0), (2, 2), 0.5, gri),
                              ("VALIGN", (0, 2), (-1, 2), "BOTTOM")]))
    akis = [p(f["firma"], ParagraphStyle("f", parent=b, fontSize=11, leading=14)),
            p(f["baslik"], ParagraphStyle("h", fontName=kalin, fontSize=16, leading=22, textColor=lac)),
            Spacer(1, 6), bilgi, Spacer(1, 10), tablo]
    if f["aciklama"]:
        akis += [Spacer(1, 8), p(f"Açıklama: {f['aciklama']}")]
    if f["duzeltilmis"]:
        akis += [Spacer(1, 6), p("Bu hareket kayıt sonrası gerekçeli olarak düzeltilmiştir.")]
    akis += [Spacer(1, 24), KeepTogether(imza)]
    doc.build(akis)
    return out.getvalue()


def etiket_uret(kid, satir_id=None) -> bytes:
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    srv._gerek("cikti")
    k = srv.getir(kid)
    ss = [x for x in k.get("satirlar", []) if not satir_id or x["id"] == satir_id]
    if not ss:
        raise srv.ServisHatasi("Etiket basılacak ürün yok.")
    duz, kalin = _fontlar()
    out = io.BytesIO()
    w, h = 80 * mm, 40 * mm
    c = canvas.Canvas(out, pagesize=(w, h))
    for x in ss:
        qr = QrCodeWidget(srv.etiket_kodu(k["id"], x["id"]))
        x1, y1, x2, y2 = qr.getBounds()
        boy = 28 * mm
        d = Drawing(boy, boy, transform=[boy / (x2 - x1), 0, 0, boy / (y2 - y1), 0, 0])
        d.add(qr)
        renderPDF.draw(d, c, 1 * mm, 6 * mm)
        tx = 30 * mm
        c.setFont(kalin, 10)
        c.drawString(tx, 33 * mm, f"{k['takip_no']} / {x['sira']}")
        c.setFont(duz, 8)
        satir = [k["sahip_ad"], x["urun_adi"], " ".join(a for a in (x["marka"], x["model"]) if a),
                 f"Seri: {x['seri_no']}" if x["seri_no"] else "",
                 f"{srv.sayi(x['miktar'])} {x['birim']}  ·  {k['kabul_tarihi']:%d.%m.%Y}"]
        y = 28 * mm
        for m in satir:
            if m:
                while c.stringWidth(m, duz, 8) > w - tx - 2 * mm:
                    m = m[:-1]
                c.drawString(tx, y, m)
                y -= 4.5 * mm
        c.showPage()
    c.save()
    return out.getvalue()


def onizle(parent, veri: bytes, ad: str):
    import base64
    import tkinter as tk
    import uuid
    from tkinter import filedialog, messagebox, ttk

    from invoice_print.pdf_service import eski_onizleme_pdflerini_temizle, onizleme_klasoru
    from makbuz_cikti import onizleme_goruntuleri

    eski_onizleme_pdflerini_temizle()
    pdf = onizleme_klasoru() / f"onizleme_servis_{uuid.uuid4().hex}.pdf"
    pdf.write_bytes(veri)
    pen = tk.Toplevel(parent)
    pen.title(f"Baskı Önizleme — {ad}")
    pen.geometry("820x860")
    pen.transient(parent)
    arac = ttk.Frame(pen, padding=6)
    arac.pack(fill="x")

    def yazdir():
        from invoice_print.yazici import pdf_yazdir
        from irsaliye_cikti_ui import yazici_sec
        try:
            yazici = yazici_sec(pen, ad)
            if yazici:
                n = pdf_yazdir(pdf, yazici, belge_adi=ad)
                messagebox.showinfo("Yazdır", f"{n} sayfa «{yazici}» yazıcısına gönderildi.", parent=pen)
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Yazdır", str(hata), parent=pen)

    def kaydet():
        yol = filedialog.asksaveasfilename(parent=pen, defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                           initialfile=f"{ad}.pdf")
        if yol:
            with open(yol, "wb") as fh:
                fh.write(veri)

    ttk.Button(arac, text="Yazdır", command=yazdir).pack(side="left")
    ttk.Button(arac, text="PDF Kaydet", command=kaydet).pack(side="left", padx=6)
    ttk.Button(arac, text="Kapat", command=pen.destroy).pack(side="right")
    tuval = tk.Canvas(pen, bg="#D5DAE1", highlightthickness=0)
    kay = ttk.Scrollbar(pen, orient="vertical", command=tuval.yview)
    tuval.configure(yscrollcommand=kay.set)
    kay.pack(side="right", fill="y")
    tuval.pack(fill="both", expand=True)
    pen._resimler, y = [], 10
    for png in onizleme_goruntuleri(veri, 760):
        img = tk.PhotoImage(master=pen, data=base64.b64encode(png))
        pen._resimler.append(img)
        tuval.create_image(15, y, image=img, anchor="nw")
        y += img.height() + 10
    tuval.configure(scrollregion=(0, 0, 790, y))
    tuval.bind("<MouseWheel>", lambda e: tuval.yview_scroll(int(-e.delta / 120), "units"))
    return pen
