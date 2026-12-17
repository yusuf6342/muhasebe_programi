"""Stok sayım fişi detayı — EvoBulut tipi sekmeli ekran + muhasebe (197/397) / düzelt / kalıcı sil diyalogları.

Sekmeler: Satırlar · Oluşan Stok Fişleri / Hareketleri · Parasal Özet · Muhasebe Durumu.
Muhasebe kaydı yalnız kullanıcı «Muhasebe Fişi Hazırla» / «Farkı Sonuçlandır» dediğinde oluşur; cari gerekmez.
Modal sorular/uyarılar modül düzeyinde sarmalayıcılardan geçer (testte yamalanabilir).
"""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from tkinter import messagebox, simpledialog, ttk

from satis_tema import ACIK_BG, IKINCIL, LACIVERT, font, tk_buton, treeview_stil

_SIFIR = Decimal("0")


def _bicim():
    import stoklar_ui as su

    return su._para, su._tarih, su._miktar_tr


def _isaretli(t) -> str:
    para, _t, _m = _bicim()
    t = Decimal(str(t or 0))
    return ("+" if t > 0 else "") + para(t)


def _hata_metni(hata: Exception) -> str:
    return str(hata) or hata.__class__.__name__


# ------------------------------------------------------------------------------------------ modal sarmalayıcılar
def sor_metin(baslik: str, soru: str, parent, ilk: str = "") -> str | None:
    return simpledialog.askstring(baslik, soru, parent=parent, initialvalue=ilk)


def sor_evet_hayir(baslik: str, soru: str, parent) -> bool:
    return bool(messagebox.askyesno(baslik, soru, parent=parent))


# ------------------------------------------------------------------------------------------ ana pencere
def stok_fisi_penceresi(parent, fis: dict, o: dict, yon: str) -> tk.Toplevel:
    """Sayımdan oluşan tek bir stok fişini (Sayım Giriş / Çıkış Fişi) satırlarıyla açar; ana sayım belgesine bağlıdır."""
    para, tarih_f, miktar = _bicim()
    satirlar = o[yon]
    etiket = o[f"{yon}_etiket"]
    pen = tk.Toplevel(parent)
    pen.title(etiket)
    pen.geometry("900x420")
    pen.configure(bg=ACIK_BG)
    pen.transient(parent)
    tk.Label(pen, text=etiket, bg=ACIK_BG, font=font(12, "bold", root=pen)).pack(anchor="w", padx=14, pady=(10, 0))
    tk.Label(pen, text=(f"Kaynak sayım belgesi: {fis['fis_no']} · Tarih {tarih_f(fis['tarih'])} · Depo {fis['depo']} · "
                        f"{len(satirlar)} satır · Toplam {para(o[f'{yon}_tutari'])} TL"),
             bg=ACIK_BG, fg=IKINCIL).pack(anchor="w", padx=14, pady=(0, 6))
    cer = ttk.Frame(pen)
    cer.pack(fill="both", expand=True, padx=14, pady=4)
    kol = (("kod", "Kod", 100), ("ad", "Ürün", 330), ("birim", "Birim", 60), ("miktar", "Miktar", 80),
           ("maliyet", "Birim Maliyet", 100), ("tutar", "Tutar (TL)", 110))
    tablo = ttk.Treeview(cer, columns=[k for k, _b, _w in kol], show="headings", selectmode="browse")
    treeview_stil(tablo)
    for k, b, w in kol:
        tablo.heading(k, text=b)
        tablo.column(k, width=w, minwidth=40, anchor="w" if k in ("kod", "ad", "birim") else "e")
    tablo.pack(side="left", fill="both", expand=True)
    ttk.Scrollbar(cer, orient="vertical", command=tablo.yview).pack(side="right", fill="y")
    for r in satirlar:
        tablo.insert("", "end", values=(r["urun_kodu"], r["urun_adi"], r["birim"], miktar(r["miktar"]),
                                        para(r["birim_maliyet"]), para(r["tutar"])))
    pen.tablo = tablo
    alt = tk.Frame(pen, bg=ACIK_BG)
    alt.pack(fill="x", padx=14, pady=10)
    tk_buton(alt, "Kapat", pen.destroy, rol="ara").pack(side="right")
    return pen


def sayim_fis_detay_penceresi(app, fis_id: int, yenile, eylem: str | None = None,
                              sekme: str | None = None) -> tk.Toplevel | None:
    from database import stok_sayim_muhasebe_service as ms
    from database.models.stok_sayim import DURUM_IPTAL, UYGULANMIS_DURUMLAR
    from database.stok_sayim_service import StokSayimService

    para, tarih_f, miktar = _bicim()
    try:
        fis = StokSayimService.getir(fis_id)
    except ValueError as hata:
        messagebox.showerror("Sayım Fişi", str(hata), parent=app)
        return None
    uygulandi = fis["durum"] in UYGULANMIS_DURUMLAR
    pen = tk.Toplevel(app)
    pen.title(f"Sayım Fişi {fis['fis_no']}")
    pen.geometry("1040x640")
    pen.configure(bg=ACIK_BG)
    pen.transient(app)

    # ------------------------------------------------ başlık bölümü
    try:
        from database.session_manager import oturum

        firma = getattr(oturum, "firma_unvan", "") or ""
    except Exception:  # noqa: BLE001
        firma = ""
    zaman = fis.get("sayim_zamani")
    bilgi = [
        ("Belge No", fis["fis_no"]),
        ("Sayım Başlığı", (fis.get("baslik") or fis.get("aciklama") or "Stok sayımı")[:80]),
        ("Referans Tarih-Saat", f"{zaman:%d.%m.%Y %H:%M}" if zaman else tarih_f(fis["tarih"])),
        ("Tarih", tarih_f(fis["tarih"])),
        ("Firma", firma or "—"),
        ("Şube", fis.get("sube") or "—"),
        ("Depo", fis["depo"]),
        ("Durum", fis["durum_etiket"]),
    ]
    if fis.get("uygulama_zamani"):
        bilgi.append(("Uygulama", f"{fis['uygulama_zamani']:%d.%m.%Y %H:%M} {fis['uygulayan']}".strip()))
    if fis.get("iptal_zamani"):
        bilgi.append(("İptal", f"{fis['iptal_zamani']:%d.%m.%Y %H:%M} — {fis['iptal_nedeni']}"))
    ust = tk.Frame(pen, bg=ACIK_BG)
    ust.pack(fill="x", padx=14, pady=(10, 4))
    for i, (b, d) in enumerate(bilgi):
        tk.Label(ust, text=f"{b}:", bg=ACIK_BG, fg=IKINCIL, font=font(9, root=pen)).grid(
            row=i // 3, column=(i % 3) * 2, sticky="e", padx=(0, 4))
        tk.Label(ust, text=d, bg=ACIK_BG, font=font(10, "bold", root=pen)).grid(
            row=i // 3, column=(i % 3) * 2 + 1, sticky="w", padx=(0, 22))
    if fis.get("donusturuldu"):
        tur = "alış" if fis["eski_belge_tur"] == "ALIS" else "satış"
        tk.Label(
            pen,
            text=f"Geçmiş sayım kaydından dönüştürüldü — eski {tur} belgesi: {fis['eski_belge_no']}. "
                 "Sistem/sayılan miktarı o günlerde tutulmadı; yalnız fark aktarıldı.",
            bg="#fff3cd", fg="#7a5b00", wraplength=1000, justify="left", padx=8, pady=4,
        ).pack(fill="x", padx=14, pady=4)
    if fis.get("aciklama"):
        tk.Label(pen, text=fis["aciklama"], bg=ACIK_BG, fg=IKINCIL, wraplength=1000, justify="left").pack(
            fill="x", padx=14)

    # ------------------------------------------------ alt düğme çubuğu önce (küçük ekranda görünür kalsın)
    alt = tk.Frame(pen, bg=ACIK_BG)
    alt.pack(side="bottom", fill="x", padx=14, pady=(2, 10))

    # ------------------------------------------------ toplam şeridi
    giris_t = Decimal(str(fis.get("giris_tutari") or 0))
    cikis_t = Decimal(str(fis.get("cikis_tutari") or 0))
    net_t = Decimal(str(fis.get("net_fark") if fis.get("net_fark") is not None else giris_t - cikis_t))
    ozet = tk.Frame(pen, bg="#F3F6FA", highlightbackground="#C9D3E0", highlightthickness=1)
    ozet.pack(side="bottom", fill="x", padx=14, pady=(2, 4))
    tk.Label(ozet, text=f"Toplam Giriş Tutarı: {para(giris_t)} TL", bg="#F3F6FA", fg="#1B6B3A",
             font=font(10, "bold", root=pen)).pack(side="left", padx=10, pady=5)
    tk.Label(ozet, text=f"Toplam Çıkış Tutarı: {para(cikis_t)} TL", bg="#F3F6FA", fg="#B42318",
             font=font(10, "bold", root=pen)).pack(side="left", padx=10)
    tk.Label(ozet, text=f"NET SAYIM FARKI: {'+' if net_t > 0 else ''}{para(net_t)} TL", bg="#F3F6FA",
             fg=LACIVERT, font=font(13, "bold", root=pen)).pack(side="left", padx=10)
    if fis.get("maliyet_eksik_satir"):
        tk.Label(pen, text=f"{fis['maliyet_eksik_satir']} satırda maliyet eksik: tutar tamamlanmış sayılmaz.",
                 bg="#fff3cd", fg="#7a5b00", padx=8, pady=3).pack(side="bottom", fill="x", padx=14, pady=(4, 0))

    # ------------------------------------------------ sekmeler
    defter = ttk.Notebook(pen)
    defter.pack(fill="both", expand=True, padx=14, pady=6)
    sekme_satir = tk.Frame(defter, bg=ACIK_BG)
    sekme_fis = tk.Frame(defter, bg=ACIK_BG)
    sekme_para = tk.Frame(defter, bg=ACIK_BG)
    sekme_muh = tk.Frame(defter, bg=ACIK_BG)
    defter.add(sekme_satir, text="Satırlar")
    defter.add(sekme_fis, text="Oluşan Giriş/Çıkış Fişleri")
    defter.add(sekme_para, text="Parasal Özet")
    defter.add(sekme_muh, text="Muhasebe Durumu")
    pen.defter = defter

    # --- Satırlar
    kolonlar = (
        ("kod", "Kod", 100), ("ad", "Ürün", 240), ("sistem", "PC Miktarı", 80), ("sayilan", "Sayılan", 80),
        ("fark", "Fark", 70), ("yon", "İşlem Yönü", 100), ("maliyet", "Birim Maliyet", 90),
        ("deger", "Fark Tutarı (TL)", 110), ("not", "Not", 200),
    )
    cer = ttk.Frame(sekme_satir)
    cer.pack(fill="both", expand=True, padx=4, pady=4)
    tablo = ttk.Treeview(cer, columns=[k for k, _b, _w in kolonlar], show="headings", selectmode="browse")
    treeview_stil(tablo)
    for k, b, w in kolonlar:
        tablo.heading(k, text=b)
        tablo.column(k, width=w, minwidth=50, anchor="w" if k in ("kod", "ad", "not") else "e")
    tablo.pack(side="left", fill="both", expand=True)
    ttk.Scrollbar(cer, orient="vertical", command=tablo.yview).pack(side="right", fill="y")
    pen.tablo = tablo
    satir_stok: dict[str, int] = {}
    satir_ayrinti: dict[str, dict] = {}

    def satirlari_doldur(f: dict) -> None:
        for i in tablo.get_children():
            tablo.delete(i)
        satir_stok.clear()
        satir_ayrinti.clear()
        for s in f["satirlar"]:
            notlar = [n for n in (s["fark_nedeni"], s["cakisma_notu"]) if n]
            tutar = s.get("fark_tutari")
            if tutar is None:
                tutar = s["deger_etkisi"]
            if s.get("maliyet_eksik"):
                tutar_metin = "Maliyet yok"
            elif tutar is None:
                tutar_metin = ""
            else:
                tutar_metin = _isaretli(tutar)
            iid = tablo.insert("", "end", values=(
                s["urun_kodu"], s["urun_adi"], miktar(s["sistem_miktar"]), miktar(s["sayilan_miktar"]),
                miktar(s["fark"]), s.get("yon") or "",
                para(s["birim_maliyet"]) if s["birim_maliyet"] is not None else "", tutar_metin, " | ".join(notlar)))
            satir_stok[iid] = int(s["stok_id"])
            satir_ayrinti[iid] = s

    satirlari_doldur(fis)

    def kart_ac(_e=None):
        sec = tablo.selection()
        if sec:
            from stok_raporlari_ui import stok_karti_ac

            stok_karti_ac(app, {"stok_id": satir_stok[sec[0]]})

    tablo.bind("<Double-1>", kart_ac)

    # --- Oluşan stok fişleri / hareketleri
    fis_etiket = tk.Label(sekme_fis, text="", bg=ACIK_BG, fg=IKINCIL, justify="left", anchor="w", wraplength=980)
    fis_etiket.pack(fill="x", padx=6, pady=(6, 2))
    # Üstte: ana sayıma bağlı ayrı numaralı stok fişleri (Belge No · Tarih · Tür · Tutar · Durum · Aç)
    cer_f = ttk.Frame(sekme_fis)
    cer_f.pack(fill="x", padx=4, pady=(2, 2))
    kf = (("belge", "Belge No", 170), ("tarih", "Tarih", 90), ("tur", "Tür", 150), ("tutar", "Tutar (TL)", 110),
          ("durum", "Durum", 150), ("hareket", "Satır", 60))
    olusan_tablo = ttk.Treeview(cer_f, columns=[k for k, _b, _w in kf], show="headings", selectmode="browse",
                                height=3)
    treeview_stil(olusan_tablo)
    for k, b, w in kf:
        olusan_tablo.heading(k, text=b)
        olusan_tablo.column(k, width=w, minwidth=40, anchor="e" if k in ("tutar", "hareket") else "w")
    olusan_tablo.pack(side="left", fill="x", expand=True)
    pen.olusan_tablo = olusan_tablo
    olusan_bilgi: dict[str, str] = {}
    olusan_veri: dict = {}

    def stok_fisi_ac(_e=None):
        sec = olusan_tablo.selection()
        if not sec or not olusan_veri:
            messagebox.showinfo("Stok Fişi", "Önce Oluşan Fişler listesinden bir fiş seçin.", parent=pen)
            return None
        yon = olusan_bilgi[sec[0]]
        return stok_fisi_penceresi(pen, fis, olusan_veri, yon)

    olusan_tablo.bind("<Double-1>", stok_fisi_ac)
    tk_buton(sekme_fis, "Fişi Aç", stok_fisi_ac, rol="duzenle").pack(anchor="w", padx=6, pady=(0, 2))
    pen.stok_fisi_ac = stok_fisi_ac
    cer2 = ttk.Frame(sekme_fis)
    cer2.pack(fill="both", expand=True, padx=4, pady=4)
    k2 = (("fis", "Stok Fişi", 170), ("hareket", "Hareket No", 80), ("satir", "Sayım Satır No", 90),
          ("kod", "Kod", 90), ("ad", "Ürün", 220), ("miktar", "Miktar", 75), ("maliyet", "Birim Maliyet", 90),
          ("tutar", "Tutar (TL)", 100))
    fis_tablo = ttk.Treeview(cer2, columns=[k for k, _b, _w in k2], show="headings", selectmode="browse")
    treeview_stil(fis_tablo)
    for k, b, w in k2:
        fis_tablo.heading(k, text=b)
        fis_tablo.column(k, width=w, minwidth=40, anchor="w" if k in ("fis", "kod", "ad") else "e")
    fis_tablo.pack(side="left", fill="both", expand=True)
    ttk.Scrollbar(cer2, orient="vertical", command=fis_tablo.yview).pack(side="right", fill="y")
    pen.stok_fis_tablo = fis_tablo

    def olusan_doldur() -> None:
        for i in fis_tablo.get_children():
            fis_tablo.delete(i)
        for i in olusan_tablo.get_children():
            olusan_tablo.delete(i)
        olusan_bilgi.clear()
        olusan_veri.clear()
        if not uygulandi:
            fis_etiket.configure(text="Fiş uygulanmadığı için stok fişi / hareketi oluşmadı." if fis["durum"] != DURUM_IPTAL
                                 else "Fiş iptal edildi; oluşan stok hareketleri geri alındı.")
            return
        try:
            o = StokSayimService.olusan_fisler(fis_id)
        except ValueError as hata:
            fis_etiket.configure(text=str(hata))
            return
        olusan_veri.update(o)
        for f in o["fisler"]:
            iid = olusan_tablo.insert("", "end", values=(
                f["belge_no"], tarih_f(f["tarih"]), f["tur"], para(f["tutar"]), f["durum"], f["hareket_sayisi"]))
            olusan_bilgi[iid] = f["yon"]
        if olusan_tablo.get_children():
            olusan_tablo.selection_set(olusan_tablo.get_children()[0])
        fis_etiket.configure(
            text=(f"Ana sayım belgesi: {fis['fis_no']} — oluşan stok fişleri bu belgeye ve satır kimliklerine bağlıdır. "
                  + ("Sayım fark üretmedi; stok fişi oluşmadı." if not o["fisler"] else
                     "Fişi açmak için listeden seçip «Fişi Aç» (veya çift tıklama) kullanın.")))
        for yon, etiket in (("giris", "SAYIM GİRİŞ"), ("cikis", "SAYIM ÇIKIŞ")):
            for r in o[yon]:
                fis_tablo.insert("", "end", values=(
                    f"{etiket} — {fis['fis_no']}", r["hareket_id"], r["satir_id"] or "", r["urun_kodu"], r["urun_adi"],
                    miktar(r["miktar"]), para(r["birim_maliyet"]), para(r["tutar"])))

    olusan_doldur()

    # --- Parasal özet
    para_lbl = tk.Label(sekme_para, text="", bg=ACIK_BG, justify="left", anchor="nw", font=font(11, root=pen),
                        wraplength=980)
    para_lbl.pack(fill="both", expand=True, padx=14, pady=12)

    def para_doldur() -> None:
        satir = [
            f"Sayım Giriş Tutarı (fazla, giriş maliyetiyle): {para(giris_t)} TL",
            f"Sayım Çıkış Tutarı (eksik, tüketilen FIFO maliyetiyle): {para(cikis_t)} TL",
            f"NET SAYIM FARKI: {'+' if net_t > 0 else ''}{para(net_t)} TL",
            "",
            "Tutarlar uygulanan stok hareketlerinden (değişmez) okunur; sonradan güncel fiyatla yeniden hesaplanmaz.",
            "Giriş / çıkış ürün bazında net alınır: aynı ürün için hem giriş hem çıkış olmaz.",
        ]
        if not uygulandi:
            satir.append("Taslak / iptal edilmiş fiş toplamlara DAHİL DEĞİLDİR.")
        para_lbl.configure(text="\n".join(satir))

    para_doldur()

    # --- Muhasebe durumu
    muh_ust = tk.Label(sekme_muh, text="", bg=ACIK_BG, justify="left", anchor="w", wraplength=980,
                       font=font(10, root=pen))
    muh_ust.pack(fill="x", padx=8, pady=(8, 2))
    cer3 = ttk.Frame(sekme_muh)
    cer3.pack(fill="both", expand=True, padx=4, pady=4)
    k3 = (("tur", "Kayıt", 140), ("no", "Fiş No", 110), ("taraf", "Taraf", 70), ("tutar", "Tutar (TL)", 100),
          ("durum", "Durum", 100), ("hesap", "Karşı Hesap", 110), ("neden", "Neden / Belge", 300))
    muh_tablo = ttk.Treeview(cer3, columns=[k for k, _b, _w in k3], show="headings", selectmode="browse", height=6)
    treeview_stil(muh_tablo)
    for k, b, w in k3:
        muh_tablo.heading(k, text=b)
        muh_tablo.column(k, width=w, minwidth=40, anchor="e" if k == "tutar" else "w")
    muh_tablo.pack(side="left", fill="both", expand=True)
    pen.muhasebe_tablo = muh_tablo
    muh_not = tk.Label(sekme_muh, text="", bg=ACIK_BG, fg=IKINCIL, justify="left", anchor="w", wraplength=980,
                       font=font(9, root=pen))
    muh_not.pack(fill="x", padx=8, pady=(0, 4))
    muh_dugme = tk.Frame(sekme_muh, bg=ACIK_BG)
    muh_dugme.pack(fill="x", padx=8, pady=(0, 6))
    sonuc_idleri: dict[str, int] = {}

    def muhasebe_doldur() -> None:
        for i in muh_tablo.get_children():
            muh_tablo.delete(i)
        sonuc_idleri.clear()
        if not uygulandi:
            muh_ust.configure(text="Fiş uygulanmadığından muhasebe işlemi yoktur.")
            muh_not.configure(text="")
            return
        d = ms.durum(fis_id)
        satirlar = [
            f"Muhasebe durumu: {d['etiket']}",
            f"İlk mahsup fişi: {d['mahsup_no'] or '—'} {('(' + d['mahsup_durum'] + ')') if d['mahsup_durum'] else ''}",
        ]
        if d["mahsup_durum"] == "Kesinleşmiş":
            satirlar.append(
                f"397 (fazla) {para(d['fazla'])} TL · 197 (noksan) {para(d['noksan'])} TL — kalan: "
                f"{para(d['kalan_fazla'])} / {para(d['kalan_noksan'])} TL · sonuçlandırılan: "
                f"{para(d['sonuc_fazla'])} / {para(d['sonuc_noksan'])} TL")
        muh_ust.configure(text="\n".join(satirlar))
        if d["mahsup_fis_id"]:
            muh_tablo.insert("", "end", values=(
                "İlk mahsup (197/397)", d["mahsup_no"], "", para(d["fazla"] + d["noksan"]), d["mahsup_durum"], "", ""))
        for r in ms.sonuclar(fis_id):
            iid = muh_tablo.insert("", "end", values=(
                "Sonuçlandırma", r["mahsup_no"], "Fazla" if r["taraf"] == "FAZLA" else "Noksan", para(r["tutar"]),
                r["durum"], r["karsi_hesap"], f"{r['neden']}" + (f" · {r['belge_ref']}" if r["belge_ref"] else "")))
            sonuc_idleri[iid] = r["id"]
        muh_not.configure(text=(
            "Sayımı onaylamak muhasebe kaydı oluşturmaz. Önce mahsup taslağı hazırlanır, onayınızla kesinleşir (fazla: "
            "153 B / 397 A; noksan: 197 B / 153 A, brüt). Net fark gelir/gider değildir; neden belli olunca «Farkı "
            "Sonuçlandır» ile belge, dönem ve hesap seçilerek sonuçlanır. Kasa/banka/cari etkilenmez."
            + ("  ·  Fiş «dışarıda işlendi» işaretli." if d["manuel"] else "")))

    muhasebe_doldur()

    # ------------------------------------------------ muhasebe eylemleri
    def yenile_hepsi() -> None:
        nonlocal fis, uygulandi, giris_t, cikis_t, net_t
        try:
            fis = StokSayimService.getir(fis_id)
        except ValueError:
            return
        uygulandi = fis["durum"] in UYGULANMIS_DURUMLAR
        giris_t = Decimal(str(fis.get("giris_tutari") or 0))
        cikis_t = Decimal(str(fis.get("cikis_tutari") or 0))
        net_t = Decimal(str(fis.get("net_fark") if fis.get("net_fark") is not None else giris_t - cikis_t))
        satirlari_doldur(fis)
        olusan_doldur()
        para_doldur()
        muhasebe_doldur()
        manuel_lbl.configure(text=_manuel_metin())
        yenile()

    def hesap_eslestir() -> bool:
        return hesap_esleme_penceresi(pen)

    def muhasebe_hazirla() -> None:
        try:
            on = ms.onizleme(fis_id)
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Muhasebe Fişi", _hata_metni(hata), parent=pen)
            return
        if on["mevcut_fis_id"]:
            messagebox.showinfo("Muhasebe Fişi", f"Bu sayım için zaten {on['mevcut_fis_no']} ({on['mevcut_durum']}) var; "
                                "ikinci fiş oluşturulmaz.", parent=pen)
            return
        if on["hesap_sorunlari"]:
            if sor_evet_hayir("Hesap Eşleştirme Eksik", "Sayım muhasebe hesapları tamamlanmadan fiş hazırlanamaz:\n\n• "
                              + "\n• ".join(on["hesap_sorunlari"]) + "\n\nHesap eşleştirmesi şimdi tamamlansın mı?", pen):
                if hesap_eslestir():
                    muhasebe_hazirla()
            return
        if on["engeller"]:
            messagebox.showwarning("Muhasebe Fişi", "\n".join(on["engeller"]), parent=pen)
            return
        if not muhasebe_onizleme_onayla(pen, on):
            return
        try:
            r = ms.fisi_hazirla(fis_id)
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Muhasebe Fişi", _hata_metni(hata), parent=pen)
            return
        messagebox.showinfo("Muhasebe Fişi", f"Mahsup TASLAĞI hazırlandı: {r['mahsup_no']}.\nDefter bakiyesi "
                            "henüz değişmedi; kesinleştirme ayrı onayınızla yapılır.", parent=pen)
        yenile_hepsi()

    def muhasebe_kesinlestir() -> None:
        d = ms.durum(fis_id)
        if d["mahsup_durum"] != "Taslak":
            messagebox.showinfo("Muhasebe Fişi", "Kesinleştirilecek mahsup taslağı yok.", parent=pen)
            return
        if not sor_evet_hayir("Mahsup Fişini Kesinleştir",
                              f"{d['mahsup_no']} kesinleştirilsin mi?\n\nBrüt tutarlar 397/197 geçici hesaplarına işlenir; "
                              "gelir/gider oluşmaz.", pen):
            return
        try:
            ms.fisi_kesinlestir(fis_id)
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Muhasebe Fişi", _hata_metni(hata), parent=pen)
            return
        yenile_hepsi()

    def taslagi_kaldir() -> None:
        d = ms.durum(fis_id)
        if d["mahsup_durum"] != "Taslak":
            messagebox.showinfo("Muhasebe Fişi", "Kaldırılacak mahsup taslağı yok.", parent=pen)
            return
        if not sor_evet_hayir("Taslağı Kaldır", f"{d['mahsup_no']} taslağı kaldırılsın mı?", pen):
            return
        try:
            ms.taslagi_kaldir(fis_id)
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Muhasebe Fişi", _hata_metni(hata), parent=pen)
            return
        yenile_hepsi()

    def sonuclandir() -> None:
        d = ms.durum(fis_id)
        if d["mahsup_durum"] != "Kesinleşmiş":
            messagebox.showinfo("Farkı Sonuçlandır", "Önce ilk mahsup fişi (197/397) kesinleşmiş olmalı.", parent=pen)
            return
        if d["kalan_fazla"] + d["kalan_noksan"] <= 0:
            messagebox.showinfo("Farkı Sonuçlandır", "Sonuçlandırılacak bakiye kalmadı.", parent=pen)
            return
        sonuc = sonuclandir_penceresi(pen, fis_id, d)
        if sonuc:
            yenile_hepsi()

    def sonuc_geri_al() -> None:
        sec = muh_tablo.selection()
        if not sec or sec[0] not in sonuc_idleri:
            messagebox.showinfo("Sonuçlandırma", "Önce tablodan bir sonuçlandırma satırı seçin.", parent=pen)
            return
        neden = sor_metin("Sonuçlandırmayı Geri Al", "Geri alma nedeni (ters kayıt oluşur):", pen)
        if not neden or not neden.strip():
            return
        try:
            ms.sonuc_iptal(sonuc_idleri[sec[0]], neden.strip())
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Sonuçlandırma", _hata_metni(hata), parent=pen)
            return
        yenile_hepsi()

    def sonuc_kesinlestir() -> None:
        sec = muh_tablo.selection()
        if not sec or sec[0] not in sonuc_idleri:
            messagebox.showinfo("Sonuçlandırma", "Önce tablodan bir sonuçlandırma satırı seçin.", parent=pen)
            return
        try:
            ms.sonuc_kesinlestir(sonuc_idleri[sec[0]])
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Sonuçlandırma", _hata_metni(hata), parent=pen)
            return
        yenile_hepsi()

    if uygulandi:
        tk_buton(muh_dugme, "Muhasebe Fişi Hazırla", muhasebe_hazirla, rol="kaydet").pack(side="left")
        tk_buton(muh_dugme, "Mahsubu Kesinleştir", muhasebe_kesinlestir, rol="duzenle").pack(side="left", padx=6)
        tk_buton(muh_dugme, "Taslağı Kaldır", taslagi_kaldir, rol="geri").pack(side="left")
        tk_buton(muh_dugme, "Farkı Sonuçlandır", sonuclandir, rol="yeni").pack(side="left", padx=6)
        tk_buton(muh_dugme, "Sonucu Kesinleştir", sonuc_kesinlestir, rol="duzenle").pack(side="left")
        tk_buton(muh_dugme, "Sonucu Geri Al", sonuc_geri_al, rol="iptal").pack(side="left", padx=6)
        tk_buton(muh_dugme, "Hesap Eşleştirme", hesap_eslestir, rol="geri").pack(side="left")

    # ------------------------------------------------ manuel işlendi (dışarıda işlendi takibi)
    manuel_lbl = tk.Label(pen, text="", bg=ACIK_BG, fg=IKINCIL, anchor="w", justify="left")
    manuel_lbl.pack(side="bottom", fill="x", padx=14, pady=(2, 0))

    def _manuel_metin() -> str:
        guncel = StokSayimService.getir(fis_id)
        if guncel.get("manuel_islendi"):
            z = guncel.get("manuel_islem_tarihi")
            return (f"Dışarıda / Manuel İşlendi: {z:%d.%m.%Y} · Belge ref: {guncel.get('manuel_belge_ref') or '—'} · "
                    f"Kullanıcı: {guncel.get('manuel_kullanici') or '—'} · "
                    f"İşlenen net: {para(guncel.get('manuel_islenen_giris') or 0)} − "
                    f"{para(guncel.get('manuel_islenen_cikis') or 0)} TL")
        return "Manuel İşlenmedi (takip bayrağıdır; sistem muhasebe kaydı üretmez)." if uygulandi else ""

    manuel_lbl.configure(text=_manuel_metin())

    def manuel_isle():
        ref = sor_metin("Manuel İşlendi", "Muhasebe belge referansı / not (isteğe bağlı):", pen)
        if ref is None:
            return
        try:
            s = StokSayimService.manuel_isle([fis_id], belge_ref=ref.strip())
        except ValueError as hata:
            messagebox.showerror("Sayım Fişi", str(hata), parent=pen)
            return
        yenile_hepsi()
        if s.get("zaten_islenmis"):
            messagebox.showinfo("Sayım Fişi", "Fiş zaten manuel işlendi olarak işaretliydi.", parent=pen)

    def manuel_kaldir():
        try:
            StokSayimService.manuel_isaret_kaldir([fis_id])
        except ValueError as hata:
            messagebox.showerror("Sayım Fişi", str(hata), parent=pen)
            return
        yenile_hepsi()

    def hareketler_ac():
        sec = tablo.selection()
        if not sec:
            messagebox.showinfo("Sayım Fişi", "Önce bir ürün satırı seçin.", parent=pen)
            return
        from stok_raporlari_ui import urun_ekstresi_ac

        urun_ekstresi_ac(app, {"stok_id": satir_stok[sec[0]]})

    def csv_kaydet():
        from tkinter import filedialog
        import csv

        yol = filedialog.asksaveasfilename(
            parent=pen, defaultextension=".csv", initialfile=f"{fis['fis_no']}.csv",
            filetypes=[("CSV (Excel)", "*.csv")])
        if not yol:
            return
        with open(yol, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Fiş No", fis["fis_no"], "Tarih", tarih_f(fis["tarih"]), "Depo", fis["depo"],
                        "Durum", fis["durum_etiket"]])
            w.writerow([b for _k, b, _w in kolonlar])
            for iid in tablo.get_children():
                w.writerow(tablo.item(iid, "values"))
            w.writerow([])
            w.writerow(["Toplam Giriş Tutarı", para(giris_t)])
            w.writerow(["Toplam Çıkış Tutarı", para(cikis_t)])
            w.writerow(["NET SAYIM FARKI", para(net_t)])
            w.writerow(["Manuel İşlem", _manuel_metin()])
            if uygulandi:
                d = ms.durum(fis_id)
                w.writerow(["Muhasebe Durumu", d["etiket"], "Mahsup", d["mahsup_no"]])
        messagebox.showinfo("Sayım Fişi", f"Kaydedildi:\n{yol}", parent=pen)

    # ------------------------------------------------ düzelt / iptal / kalıcı sil
    def _muhasebe_bagli_onay(hata, islem: str) -> bool:
        satir = "\n".join(f"• {b['tur']} {b['no']} ({b['durum']}) {para(b['tutar'])} TL" for b in hata.baglar)
        return sor_evet_hayir(
            "Bağlı Muhasebe Kaydı",
            f"{fis['fis_no']} sayımına bağlı muhasebe kayıtları var:\n\n{satir}\n\n{islem} için bu kayıtlar TERS KAYITLA "
            "geri alınır (ham silme yapılmaz); sayım sonra yeniden muhasebeleştirilebilir.\n\nDevam edilsin mi?", pen)

    def duzelt():
        sec = tablo.selection()
        if not uygulandi:
            messagebox.showinfo("Düzelt", "Taslak fiş «Fişi Aç» ile doğrudan düzenlenir.", parent=pen)
            return
        if not sec:
            messagebox.showinfo("Düzelt", "Düzeltilecek ürün satırını seçin.", parent=pen)
            return
        s = satir_ayrinti[sec[0]]
        yeni = sor_metin(
            "Sayım Düzelt",
            f"{s['urun_kodu']} — {s['urun_adi']}\nPC: {miktar(s['sistem_miktar'])}   Sayılan: {miktar(s['sayilan_miktar'])}   "
            f"Fark: {miktar(s['fark'])}\n\nYeni sayılan miktar (yalnız farkın değişimi stoğa yazılır):", pen,
            "" if s["sayilan_miktar"] is None else miktar(s["sayilan_miktar"]))
        if yeni is None or not yeni.strip():
            return
        try:
            yeni_d = Decimal(yeni.strip().replace(",", "."))
        except Exception:  # noqa: BLE001
            messagebox.showerror("Düzelt", "Geçersiz sayı.", parent=pen)
            return
        neden = sor_metin("Düzeltme Nedeni", "Düzeltme nedeni (zorunlu):", pen)
        if not neden or not neden.strip():
            return
        satirlar = [{"stok_id": satir_stok[sec[0]], "sayilan_miktar": yeni_d}]
        coz = False
        while True:
            try:
                r = StokSayimService.duzelt(fis_id, satirlar, neden.strip(), muhasebe_coz=coz)
                break
            except Exception as hata:  # noqa: BLE001
                from database.stok_sayim_muhasebe_service import SayimMuhasebeBagliHatasi

                if isinstance(hata, SayimMuhasebeBagliHatasi) and not coz:
                    if not _muhasebe_bagli_onay(hata, "Düzeltme"):
                        return
                    coz = True
                    continue
                messagebox.showerror("Düzelt", _hata_metni(hata), parent=pen)
                return
        if not r["degisen_satir"]:
            messagebox.showinfo("Düzelt", "Miktar değişmedi; stok hareketi yazılmadı.", parent=pen)
        else:
            d0 = r["satirlar"][0]["delta"]
            messagebox.showinfo("Düzelt", f"Düzeltildi. Stoğa yazılan değişim: {('+' if d0 > 0 else '')}{miktar(d0)} "
                                "(eski fark yeniden eklenmedi)." + (f"\nÇözülen muhasebe kaydı: {', '.join(r['muhasebe_cozulen'])}"
                                                                    if r["muhasebe_cozulen"] else ""), parent=pen)
        yenile_hepsi()

    def iptal_et():
        if fis["durum"] == DURUM_IPTAL:
            return
        uyari = "Fişin stok etkisi geri alınacak.\n"
        if fis.get("donusturuldu"):
            uyari += ("\nBu fiş eski bir sayım faturasından dönüştürüldü; geri alma geçmiş düzeltmeyi bozar. "
                      "Yalnız gerçekten gerekliyse devam edin.\n")
        neden = sor_metin("Sayım İptal / Geri Al", uyari + "\nİptal nedeni:", pen)
        if not neden or not neden.strip():
            return
        coz = False
        while True:
            try:
                iptal_sonuc = StokSayimService.iptal(fis_id, neden.strip(), muhasebe_coz=coz)
                break
            except Exception as hata:  # noqa: BLE001
                from database.stok_sayim_muhasebe_service import SayimMuhasebeBagliHatasi

                if isinstance(hata, SayimMuhasebeBagliHatasi) and not coz:
                    if not _muhasebe_bagli_onay(hata, "İptal"):
                        return
                    coz = True
                    continue
                messagebox.showerror("Sayım", _hata_metni(hata), parent=pen)
                return
        ek = f"\n\nUYARI: {iptal_sonuc['uyari']}" if isinstance(iptal_sonuc, dict) and iptal_sonuc.get("uyari") else ""
        messagebox.showinfo("Sayım", "Fiş iptal edildi." + ek, parent=pen)
        pen.destroy()
        yenile()

    def kalici_sil():
        try:
            o = StokSayimService.silme_ozeti(fis_id)
        except ValueError as hata:
            messagebox.showerror("Kalıcı Sil", str(hata), parent=pen)
            return
        if not o["silinebilir"]:
            messagebox.showwarning("Kalıcı Silinemez", "\n\n".join(o["engeller"]), parent=pen)
            return
        etki = [f"Fiş: {o['fis_no']} ({o['durum_etiket']}) · {o['satir']} satır"]
        if o["stok_etkisi_kalkacak"]:
            etki.append(f"Geri alınacak stok hareketi: {o['hareket']} (giriş {para(o['giris_tutari'])} TL / "
                        f"çıkış {para(o['cikis_tutari'])} TL)")
        if o["muhasebe_baglari"]:
            etki.append("Ters kayıtla geri alınacak muhasebe: " + ", ".join(f"{b['tur']} {b['no']}" for b in o["muhasebe_baglari"]))
        etki.append("Başka (gerçek) alış/satış hareketleri korunur. Silmeden önce yedek dosyası alınır.")
        if not sor_evet_hayir("Sayımı KALICI Sil", "\n".join(etki) + "\n\nBu işlem geri alınamaz. Devam edilsin mi?", pen):
            return
        neden = sor_metin("Silme Nedeni", "Silme nedeni (zorunlu):", pen)
        if not neden or not neden.strip():
            return
        onay = sor_metin("Yetkili Onay", f"Onaylamak için fiş numarasını yazın ({fis['fis_no']}):", pen)
        if (onay or "").strip().upper() != fis["fis_no"].upper():
            messagebox.showinfo("Kalıcı Sil", "Fiş numarası eşleşmedi; silme iptal edildi.", parent=pen)
            return
        coz = False
        while True:
            try:
                r = StokSayimService.kalici_sil(fis_id, neden.strip(), muhasebe_coz=coz)
                break
            except Exception as hata:  # noqa: BLE001
                from database.stok_sayim_muhasebe_service import SayimMuhasebeBagliHatasi

                if isinstance(hata, SayimMuhasebeBagliHatasi) and not coz:
                    if not _muhasebe_bagli_onay(hata, "Kalıcı silme"):
                        return
                    coz = True
                    continue
                messagebox.showerror("Kalıcı Sil", _hata_metni(hata), parent=pen)
                return
        messagebox.showinfo("Kalıcı Sil", f"{r['fis_no']} silindi.\nYedek: {r['yedek']}", parent=pen)
        pen.destroy()
        yenile()

    tk_buton(alt, "Excel'e Aktar (CSV)", csv_kaydet, rol="ara").pack(side="left")
    tk_buton(alt, "Ürün Hareketleri", hareketler_ac, rol="ara").pack(side="left", padx=6)
    if uygulandi:
        tk_buton(alt, "Düzelt", duzelt, rol="duzenle").pack(side="left")
        tk_buton(alt, "Manuel İşlendi", manuel_isle, rol="duzenle").pack(side="left", padx=6)
        tk_buton(alt, "İşareti Kaldır", manuel_kaldir, rol="ara").pack(side="left")
    if fis["durum"] != DURUM_IPTAL:
        tk_buton(alt, "İptal Et / Geri Al", iptal_et, rol="iptal").pack(side="left", padx=6)
    tk_buton(alt, "Kalıcı Sil", kalici_sil, rol="iptal").pack(side="left")
    tk_buton(alt, "Kapat", pen.destroy, rol="ara").pack(side="right")
    pen.eylemler = {"duzelt": duzelt, "iptal": iptal_et, "sil": kalici_sil}
    if eylem in pen.eylemler:
        pen.after(150, pen.eylemler[eylem])
    sekmeler = {"satirlar": sekme_satir, "fisler": sekme_fis, "para": sekme_para, "muhasebe": sekme_muh}
    if sekme in sekmeler:
        defter.select(sekmeler[sekme])
    return pen


# ------------------------------------------------------------------------------------------ muhasebe önizleme
def muhasebe_onizleme_penceresi(parent, on: dict):
    """«Muhasebe Fişi Hazırla» önizlemesi: kaynak, hesaplar, borç/alacak. Dönüş: (pencere, sonuç)."""
    para, tarih_f, miktar = _bicim()
    sonuc = {"onay": False}
    pen = tk.Toplevel(parent)
    pen.title(f"Muhasebe Fişi Önizleme — {on['fis_no']}")
    pen.geometry("900x520")
    pen.configure(bg=ACIK_BG)
    pen.transient(parent)
    tk.Label(pen, text=f"{on['fis_no']} · {on['depo']} — mahsup TASLAĞI (defter bakiyesi değişmez)", bg=ACIK_BG,
             font=font(11, "bold", root=pen)).pack(anchor="w", padx=14, pady=(10, 2))
    tk.Label(pen, text=(f"Sayım fazlası {para(on['fazla'])} TL · noksanı {para(on['noksan'])} TL · NET "
                        f"{'+' if on['net'] > 0 else ''}{para(on['net'])} TL (net sıfır olsa da brüt ayrı kaydedilir)"),
             bg=ACIK_BG, fg=IKINCIL).pack(anchor="w", padx=14)
    cer = ttk.Frame(pen)
    cer.pack(fill="both", expand=True, padx=14, pady=8)
    kol = (("hesap", "Hesap", 130), ("ad", "Hesap Adı", 260), ("borc", "Borç", 100), ("alacak", "Alacak", 100),
           ("aciklama", "Açıklama", 260))
    tablo = ttk.Treeview(cer, columns=[k for k, _b, _w in kol], show="headings", height=7)
    treeview_stil(tablo)
    for k, b, w in kol:
        tablo.heading(k, text=b)
        tablo.column(k, width=w, minwidth=40, anchor="e" if k in ("borc", "alacak") else "w")
    tablo.pack(fill="both", expand=True)
    for s in on["satirlar"]:
        tablo.insert("", "end", values=(s["hesap_kodu"], s["hesap_adi"], para(s["borc"]) if s["borc"] else "",
                                         para(s["alacak"]) if s["alacak"] else "", s["aciklama"]))
    tk.Label(pen, text=f"Toplam Borç: {para(on['toplam_borc'])}   Toplam Alacak: {para(on['toplam_alacak'])}",
             bg=ACIK_BG, fg=LACIVERT, font=font(10, "bold", root=pen)).pack(anchor="w", padx=14)
    tk.Label(pen, text=on["degerleme_notu"], bg=ACIK_BG, fg=IKINCIL, wraplength=860, justify="left").pack(
        anchor="w", padx=14, pady=(4, 0))
    tk.Label(pen, text="Stok miktarı/FIFO'ya ikinci hareket yazılmaz; kasa, banka ve cari etkilenmez; gelir/gider "
                       "oluşmaz.", bg=ACIK_BG, fg=IKINCIL, wraplength=860, justify="left").pack(anchor="w", padx=14)
    alt = tk.Frame(pen, bg=ACIK_BG)
    alt.pack(fill="x", padx=14, pady=10)

    def onayla():
        sonuc["onay"] = True
        pen.destroy()

    tk_buton(alt, "Mahsup Taslağı Oluştur", onayla, rol="kaydet").pack(side="left")
    tk_buton(alt, "Vazgeç", pen.destroy, rol="ara").pack(side="right")
    pen.tablo = tablo
    return pen, sonuc


def muhasebe_onizleme_onayla(parent, on: dict) -> bool:
    pen, sonuc = muhasebe_onizleme_penceresi(parent, on)
    try:
        pen.grab_set()
    except tk.TclError:
        pass
    parent.wait_window(pen)
    return bool(sonuc["onay"])


# ------------------------------------------------------------------------------------------ hesap eşleştirme
def hesap_esleme_penceresi(parent) -> bool:
    """Ticari mallar / 397 / 197 hesap eşleştirmesini mevcut ALT hesaplardan seçerek tamamlar. Değişti → True."""
    from database import stok_sayim_muhasebe_service as ms

    degisti = {"v": False}
    pen = tk.Toplevel(parent)
    pen.title("Sayım Muhasebe Hesap Eşleştirme")
    pen.geometry("720x330")
    pen.configure(bg=ACIK_BG)
    pen.transient(parent)
    tk.Label(pen, text="Hesaplar firmanın hesap planındaki ALT hesaplardan seçilir; yeni hesap uydurulmaz. Uygun alt "
                       "hesap yoksa önce Genel Muhasebe > Hesap Planı'ndan açın.", bg=ACIK_BG, fg=IKINCIL,
             wraplength=680, justify="left").pack(anchor="w", padx=14, pady=(10, 6))
    durum = ms.hesap_esleme_durumu()
    satirlar = (("ticari_mallar", "Ticari Mallar (153)", "153"), ("sayim_fazlasi_397", "Sayım Fazlaları (397)", "397"),
                ("sayim_noksani_197", "Sayım Noksanları (197)", "197"))
    kutu: dict[str, ttk.Combobox] = {}
    for anahtar, ad, onek in satirlar:
        cerceve = tk.Frame(pen, bg=ACIK_BG)
        cerceve.pack(fill="x", padx=14, pady=4)
        tk.Label(cerceve, text=ad, bg=ACIK_BG, width=24, anchor="w").pack(side="left")
        adaylar = [f"{a['kod']} {a['ad']}" for a in ms.alt_hesap_adaylari(onek)]
        cb = ttk.Combobox(cerceve, values=adaylar, state="readonly", width=44)
        mevcut = durum[anahtar]["hesap"]
        if mevcut:
            cb.set(mevcut)
        cb.pack(side="left", padx=6)
        kutu[anahtar] = cb
        etiket = "✔ uygun" if mevcut else (durum[anahtar]["sorun"] or "")
        tk.Label(cerceve, text=etiket, bg=ACIK_BG, fg="#1B6B3A" if mevcut else "#B42318", wraplength=200,
                 justify="left").pack(side="left")
    alt = tk.Frame(pen, bg=ACIK_BG)
    alt.pack(fill="x", padx=14, pady=12)

    def kaydet():
        for anahtar, cb in kutu.items():
            metin = cb.get().strip()
            if not metin:
                continue
            try:
                ms.hesap_esleme_kaydet(anahtar, metin.split()[0])
                degisti["v"] = True
            except Exception as hata:  # noqa: BLE001
                messagebox.showerror("Hesap Eşleştirme", _hata_metni(hata), parent=pen)
                return
        pen.destroy()

    tk_buton(alt, "Kaydet", kaydet, rol="kaydet").pack(side="left")
    tk_buton(alt, "Vazgeç", pen.destroy, rol="ara").pack(side="right")
    pen.grab_set()
    parent.wait_window(pen)
    return degisti["v"]


# ------------------------------------------------------------------------------------------ sonuçlandırma
def sonuclandir_penceresi(parent, fis_id: int, d: dict) -> bool:
    """«Farkı Sonuçlandır»: taraf, neden, belge, dönem, karşı hesap; taslak/kesinleştir. Oluştu → True."""
    from database import stok_sayim_muhasebe_service as ms

    para, _t, _m = _bicim()
    olustu = {"v": False}
    pen = tk.Toplevel(parent)
    pen.title("Sayım Farkını Sonuçlandır")
    pen.geometry("760x470")
    pen.configure(bg=ACIK_BG)
    pen.transient(parent)
    tk.Label(pen, text=(f"Kalan: fazla (397) {para(d['kalan_fazla'])} TL · noksan (197) {para(d['kalan_noksan'])} TL.\n"
                        "Otomatik gelir/gider yazılmaz; neden, belge ve hesabı siz seçersiniz. Kasa/banka/cari/153/197/397 "
                        "karşı hesap olamaz."), bg=ACIK_BG, fg=IKINCIL, wraplength=720, justify="left").pack(
        anchor="w", padx=14, pady=(10, 6))
    form = tk.Frame(pen, bg=ACIK_BG)
    form.pack(fill="x", padx=14)

    def satir(i, ad, w):
        tk.Label(form, text=ad, bg=ACIK_BG, anchor="w", width=20).grid(row=i, column=0, sticky="w", pady=3)
        w.grid(row=i, column=1, sticky="w", pady=3)
        return w

    tarafla = {}
    if d["kalan_fazla"] > 0:
        tarafla["Fazla (397 → gelir)"] = "FAZLA"
    if d["kalan_noksan"] > 0:
        tarafla["Noksan (197 → gider / aktarım)"] = "NOKSAN"
    taraf_cb = satir(0, "Taraf", ttk.Combobox(form, values=list(tarafla), state="readonly", width=36))
    taraf_cb.set(next(iter(tarafla)))
    tur_map = {t: k for k, t in ms.NEDEN_TURLERI}
    tur_cb = satir(1, "Sonuç Türü", ttk.Combobox(form, values=list(tur_map), state="readonly", width=36))
    tur_cb.set(ms.NEDEN_TURLERI[0][1])
    hesap_cb = satir(2, "Karşı Hesap", ttk.Combobox(form, values=[], width=46))
    neden_e = satir(3, "Neden (zorunlu)", ttk.Entry(form, width=50))
    belge_e = satir(4, "Belge / Referans", ttk.Entry(form, width=30))
    tarih_e = satir(5, "Dönem Tarihi", ttk.Entry(form, width=14))
    tarih_e.insert(0, date.today().strftime("%d.%m.%Y"))
    tutar_e = satir(6, "Tutar (boş = kalan tümü)", ttk.Entry(form, width=14))

    def hesaplari_doldur(_e=None):
        taraf = tarafla[taraf_cb.get()]
        tur = tur_map[tur_cb.get()]
        if tur == "PERSONEL":
            onekler = ("135",)
        elif taraf == "FAZLA":
            onekler = ("6",)
        else:
            onekler = ("6", "7")
        adaylar = []
        for o in onekler:
            adaylar += [f"{a['kod']} {a['ad']}" for a in ms.alt_hesap_adaylari(o)]
        hesap_cb.configure(values=adaylar)
        hesap_cb.set("")

    taraf_cb.bind("<<ComboboxSelected>>", hesaplari_doldur)
    tur_cb.bind("<<ComboboxSelected>>", hesaplari_doldur)
    hesaplari_doldur()
    alt = tk.Frame(pen, bg=ACIK_BG)
    alt.pack(fill="x", padx=14, pady=14)

    def olustur(kesin: bool):
        try:
            tarih = datetime.strptime(tarih_e.get().strip(), "%d.%m.%Y").date()
        except ValueError:
            messagebox.showerror("Tarih", "Tarih GG.AA.YYYY olmalı.", parent=pen)
            return
        kod = hesap_cb.get().strip().split()[0] if hesap_cb.get().strip() else ""
        tutar = tutar_e.get().strip().replace(",", ".") or None
        try:
            r = ms.sonuclandir(
                fis_id, tarafla[taraf_cb.get()], karsi_hesap_kodu=kod, neden=neden_e.get(),
                neden_turu=tur_map[tur_cb.get()], belge_ref=belge_e.get(), tutar=tutar, donem_tarihi=tarih,
                kesinlestir=kesin)
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Farkı Sonuçlandır", _hata_metni(hata), parent=pen)
            return
        olustu["v"] = True
        messagebox.showinfo("Farkı Sonuçlandır", f"{para(r['tutar'])} TL {r['durum']} olarak kaydedildi. Kalan: "
                            f"{para(r['kalan'])} TL.", parent=pen)
        pen.destroy()

    tk_buton(alt, "Taslak Oluştur", lambda: olustur(False), rol="kaydet").pack(side="left")
    tk_buton(alt, "Oluştur ve Kesinleştir", lambda: olustur(True), rol="duzenle").pack(side="left", padx=8)
    tk_buton(alt, "Vazgeç", pen.destroy, rol="ara").pack(side="right")
    pen.grab_set()
    parent.wait_window(pen)
    return olustu["v"]
