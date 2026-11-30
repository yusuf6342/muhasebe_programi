"""Müşteri Cari Kartı — Analiz (kârlılık) diyaloğu.

Salt okunur. Mevcut Satış Kâr Analizi motorunu kullanır.
"""
from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from tkinter import filedialog, messagebox, ttk
from typing import Any

from cari_kart_tema import LACIVERT, SARI, ToolTip, font, tk_buton
from database import musteri_karlilik_service as svc
from database.access import AccessError
from satis_tema import ACIK_BG, BEYAZ, CIZGI, IKINCIL, METIN, stil_uygula
from ui_takvim import takvim_entry_bagla


def _para(v) -> str:
    if v is None:
        return "—"
    try:
        n = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{n:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _yuzde(v) -> str:
    if v is None:
        return "N/A"
    return f"%{_para(v)}"


def _tarih_parse(metin: str) -> date | None:
    metin = (metin or "").strip()
    if not metin:
        return None
    return datetime.strptime(metin, "%d.%m.%Y").date()


def _tarih_goster(d: date | None) -> str:
    if not d:
        return "—"
    return d.strftime("%d.%m.%Y")


class MusteriAnalizDialog(tk.Toplevel):
    def __init__(self, parent, cari):
        super().__init__(parent)
        self.withdraw()
        self.parent = parent
        self.cari = cari
        self.cari_id = int(getattr(cari, "id", 0) or 0)
        if not self.cari_id:
            self.destroy()
            raise ValueError("Kayıtlı müşteri kartı gerekli.")
        if not svc.yetki_var_mi():
            self.destroy()
            raise AccessError("Müşteri analizi için maliyet ve kâr görme yetkisi gerekir.")

        self.cari_kodu = (getattr(cari, "cari_kodu", None) or "").strip()
        self.unvan = (getattr(cari, "unvan", None) or "").strip()
        self._sonuc: dict[str, Any] | None = None
        self._ayrinti_mod = tk.StringVar(value="FATURA")

        stil_uygula(root=self)
        self.configure(bg=ACIK_BG)
        self.title(f"Müşteri Analizi — {self.cari_kodu} {self.unvan}".strip())
        self.geometry("1280x780")
        self.minsize(1000, 600)
        self.resizable(True, True)
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        self._ust_kur()
        self._filtre_kur()
        self._kpi_kur()
        self._sekmeler_kur()
        self._alt_kur()

        self.deiconify()
        try:
            self.state("zoomed")
        except tk.TclError:
            pass
        self.after(80, self._uygula)

    def _ust_kur(self):
        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(side="top", fill="x")
        tk.Label(
            ust,
            text="MÜŞTERİ ANALİZİ / KÂRLILIK",
            bg=LACIVERT,
            fg=BEYAZ,
            font=font(14, "bold", self),
            anchor="w",
        ).pack(side="top", anchor="w", padx=14, pady=(10, 0))
        self.baslik_lbl = tk.Label(
            ust,
            text=f"{self.cari_kodu} — {self.unvan}  ·  Salt okunur (cari bakiye ≠ kâr)",
            bg=LACIVERT,
            fg=SARI,
            font=font(9, root=self),
            anchor="w",
        )
        self.baslik_lbl.pack(side="top", anchor="w", padx=14, pady=(2, 10))
        tk.Frame(self, bg=SARI, height=3).pack(side="top", fill="x")

    def _filtre_kur(self):
        fr = tk.Frame(self, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        fr.pack(side="top", fill="x", padx=10, pady=8)

        bas, bit = svc.varsayilan_tarih_araligi()
        self.bas_var = tk.StringVar(value=bas.strftime("%d.%m.%Y"))
        self.bit_var = tk.StringVar(value=bit.strftime("%d.%m.%Y"))

        tk.Label(fr, text="Başlangıç", bg=BEYAZ, font=font(9, root=self)).pack(side="left", padx=(8, 2))
        e1 = tk.Entry(fr, textvariable=self.bas_var, width=11, font=font(10, root=self))
        e1.pack(side="left")
        takvim_entry_bagla(e1, self.bas_var)

        tk.Label(fr, text="Bitiş", bg=BEYAZ, font=font(9, root=self)).pack(side="left", padx=(10, 2))
        e2 = tk.Entry(fr, textvariable=self.bit_var, width=11, font=font(10, root=self))
        e2.pack(side="left")
        takvim_entry_bagla(e2, self.bit_var)

        for etiket, kod in (("Bu Yıl", "bu_yil"), ("Son 12 Ay", "son_12"), ("Tüm Geçmiş", "tum")):
            tk_buton(fr, etiket, lambda k=kod: self._hazir_donem(k), rol="geri").pack(side="left", padx=3)

        tk.Label(fr, text="Maliyet Türü", bg=BEYAZ, font=font(9, root=self)).pack(side="left", padx=(12, 2))
        turler = svc.desteklenen_maliyet_turleri()
        self._maliyet_map = {t["etiket"]: t["kod"] for t in turler}
        self._maliyet_senaryo = {t["kod"]: t.get("senaryo") for t in turler}
        self.maliyet_combo = ttk.Combobox(
            fr, state="readonly", width=28, values=[t["etiket"] for t in turler], font=font(9, root=self)
        )
        self.maliyet_combo.set(turler[0]["etiket"] if turler else "FIFO")
        self.maliyet_combo.pack(side="left", padx=2)

        tk.Label(fr, text="Para Birimi", bg=BEYAZ, font=font(9, root=self)).pack(side="left", padx=(10, 2))
        self.pb_combo = ttk.Combobox(
            fr, state="readonly", width=8, values=["TUM", "TRY", "USD", "EUR"], font=font(9, root=self)
        )
        self.pb_combo.set("TUM")
        self.pb_combo.pack(side="left", padx=2)

        tk_buton(fr, "Uygula", self._uygula, rol="kaydet").pack(side="left", padx=(12, 4))
        tk_buton(fr, "Temizle", self._temizle, rol="geri").pack(side="left", padx=2)
        tk_buton(fr, "Excel", self._excel, rol="duzenle").pack(side="right", padx=8)

    def _hazir_donem(self, kod: str):
        b = date.today()
        if kod == "bu_yil":
            bas, bit = date(b.year, 1, 1), b
        elif kod == "son_12":
            y, m = b.year, b.month - 11
            while m <= 0:
                m += 12
                y -= 1
            bas = date(y, m, 1)
            bit = b
        else:  # tum — geniş aralık; motor tüm geçmişi getirir
            bas, bit = date(2000, 1, 1), b
        self.bas_var.set(bas.strftime("%d.%m.%Y"))
        self.bit_var.set(bit.strftime("%d.%m.%Y"))
        self._uygula()

    def _temizle(self):
        bas, bit = svc.varsayilan_tarih_araligi()
        self.bas_var.set(bas.strftime("%d.%m.%Y"))
        self.bit_var.set(bit.strftime("%d.%m.%Y"))
        turler = svc.desteklenen_maliyet_turleri()
        if turler:
            self.maliyet_combo.set(turler[0]["etiket"])
        self.pb_combo.set("TUM")
        self._uygula()

    def _kpi_kur(self):
        self.kpi = tk.Frame(self, bg=ACIK_BG)
        self.kpi.pack(side="top", fill="x", padx=10)
        self.kpi_lbls: dict[str, tk.Label] = {}
        for key, baslik in (
            ("net", "KDV Hariç Net Satış"),
            ("maliyet", "Satış Maliyeti"),
            ("kar", "Brüt Kâr"),
            ("marj", "Brüt Marj"),
            ("kapsama", "Maliyet Kapsama"),
        ):
            kutu = tk.Frame(self.kpi, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
            kutu.pack(side="left", fill="x", expand=True, padx=3, pady=4)
            tk.Label(kutu, text=baslik, bg=BEYAZ, fg=IKINCIL, font=font(8, root=self)).pack(
                anchor="w", padx=8, pady=(6, 0)
            )
            lbl = tk.Label(kutu, text="—", bg=BEYAZ, fg=LACIVERT, font=font(12, "bold", self))
            lbl.pack(anchor="w", padx=8, pady=(0, 6))
            self.kpi_lbls[key] = lbl
        self.uyari_lbl = tk.Label(
            self, text="", bg=ACIK_BG, fg="#B45309", font=font(9, root=self), anchor="w", justify="left"
        )
        self.uyari_lbl.pack(side="top", fill="x", padx=14)

    def _sekmeler_kur(self):
        self.nb = ttk.Notebook(self)
        self.nb.pack(side="top", fill="both", expand=True, padx=10, pady=6)

        self.sek_aylik = tk.Frame(self.nb, bg=ACIK_BG)
        self.sek_donem = tk.Frame(self.nb, bg=ACIK_BG)
        self.sek_ayrinti = tk.Frame(self.nb, bg=ACIK_BG)
        self.sek_istisna = tk.Frame(self.nb, bg=ACIK_BG)
        self.nb.add(self.sek_aylik, text="Aylık Özet")
        self.nb.add(self.sek_donem, text="Dönem Özeti")
        self.nb.add(self.sek_ayrinti, text="Ayrıntı")
        self.nb.add(self.sek_istisna, text="İstisnalar")

        # Aylık: grafik + tablo
        self.grafik = tk.Canvas(self.sek_aylik, bg=BEYAZ, height=140, highlightthickness=1, highlightbackground=CIZGI)
        self.grafik.pack(side="top", fill="x", padx=4, pady=4)
        self.aylik_tablo = self._tree(
            self.sek_aylik,
            ("etiket", "net", "maliyet", "kar", "marj", "eksik"),
            {
                "etiket": ("Yıl / Ay", 140),
                "net": ("Net Satış", 110),
                "maliyet": ("Maliyet", 110),
                "kar": ("Brüt Kâr", 110),
                "marj": ("Marj", 80),
                "eksik": ("Eksik satır", 90),
            },
        )
        self.aylik_tablo.bind("<Double-1>", self._aylik_cift_tik)

        self.donem_tablo = self._tree(
            self.sek_donem,
            ("etiket", "tur", "net", "maliyet", "kar", "marj", "eksik"),
            {
                "etiket": ("Dönem", 120),
                "tur": ("Tür", 70),
                "net": ("Net Satış", 110),
                "maliyet": ("Maliyet", 110),
                "kar": ("Brüt Kâr", 110),
                "marj": ("Marj", 80),
                "eksik": ("Eksik satır", 90),
            },
        )
        self.donem_tablo.bind("<Double-1>", self._donem_cift_tik)

        # Ayrıntı
        arac = tk.Frame(self.sek_ayrinti, bg=BEYAZ)
        arac.pack(side="top", fill="x")
        tk.Radiobutton(
            arac, text="Fatura Bazında", variable=self._ayrinti_mod, value="FATURA", bg=BEYAZ, command=self._ayrinti_doldur
        ).pack(side="left", padx=8, pady=4)
        tk.Radiobutton(
            arac, text="Ürün Bazında", variable=self._ayrinti_mod, value="URUN", bg=BEYAZ, command=self._ayrinti_doldur
        ).pack(side="left", padx=8, pady=4)
        tk_buton(arac, "Faturayı Aç", self._fatura_ac, rol="duzenle").pack(side="right", padx=8)
        self.ayrinti_tablo = self._tree(
            self.sek_ayrinti,
            ("tarih", "belge", "tur", "urun", "miktar", "net", "maliyet", "kar", "marj", "pb", "durum"),
            {
                "tarih": ("Tarih", 90),
                "belge": ("Belge", 120),
                "tur": ("Tür", 60),
                "urun": ("Ürün", 200),
                "miktar": ("Miktar", 90),
                "net": ("Net Satış", 100),
                "maliyet": ("Maliyet", 100),
                "kar": ("Kâr", 90),
                "marj": ("Marj", 70),
                "pb": ("PB", 50),
                "durum": ("Maliyet durumu", 130),
            },
        )
        self.ayrinti_tablo.bind("<Double-1>", lambda _e: self._fatura_ac())

        # İstisnalar — 3 alt liste
        ust_ist = tk.Frame(self.sek_istisna, bg=BEYAZ)
        ust_ist.pack(side="top", fill="x")
        self.istisna_mod = tk.StringVar(value="ZARAR")
        for etiket, kod in (
            ("Zararına Satışlar", "ZARAR"),
            ("Sıfır Maliyetli", "SIFIR"),
            ("Maliyeti Eksik", "EKSIK"),
        ):
            tk.Radiobutton(
                ust_ist,
                text=etiket,
                variable=self.istisna_mod,
                value=kod,
                bg=BEYAZ,
                command=self._istisna_doldur,
            ).pack(side="left", padx=8, pady=4)
        self.istisna_ozet = tk.Label(ust_ist, bg=BEYAZ, fg=LACIVERT, font=font(9, "bold", self))
        self.istisna_ozet.pack(side="right", padx=10)
        self.istisna_tablo = self._tree(
            self.sek_istisna,
            ("tarih", "belge", "urun", "miktar", "net", "maliyet", "kar", "marj", "pb", "durum"),
            {
                "tarih": ("Tarih", 90),
                "belge": ("Belge", 120),
                "urun": ("Ürün", 200),
                "miktar": ("Miktar", 90),
                "net": ("Net Satış", 100),
                "maliyet": ("Maliyet", 100),
                "kar": ("Kâr/Zarar", 90),
                "marj": ("Marj", 70),
                "pb": ("PB", 50),
                "durum": ("Durum", 140),
            },
        )
        self.istisna_tablo.bind("<Double-1>", lambda _e: self._istisna_fatura_ac())

    def _tree(self, parent, cols, basliklar: dict):
        fr = tk.Frame(parent, bg=ACIK_BG)
        fr.pack(side="top", fill="both", expand=True, padx=4, pady=4)
        fr.rowconfigure(0, weight=1)
        fr.columnconfigure(0, weight=1)
        tv = ttk.Treeview(fr, columns=cols, show="headings", selectmode="browse")
        for c in cols:
            ad, gen = basliklar[c]
            tv.heading(c, text=ad)
            tv.column(c, width=gen, minwidth=40, anchor="e" if c in ("net", "maliyet", "kar", "marj", "miktar") else "w")
        sy = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
        sx = ttk.Scrollbar(fr, orient="horizontal", command=tv.xview)
        tv.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        tv.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        return tv

    def _alt_kur(self):
        alt = tk.Frame(self, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        alt.pack(side="bottom", fill="x")
        self.alt_lbl = tk.Label(alt, bg=BEYAZ, fg=IKINCIL, font=font(9, root=self), anchor="w")
        self.alt_lbl.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        tk_buton(alt, "Kapat", self.destroy, rol="geri").pack(side="right", padx=8, pady=6)

    def _kapsam_al(self) -> svc.MusteriAnalizKapsam:
        bas = _tarih_parse(self.bas_var.get())
        bit = _tarih_parse(self.bit_var.get())
        if not bas or not bit:
            raise ValueError("Başlangıç ve bitiş tarihlerini gg.aa.yyyy olarak girin.")
        etiket = self.maliyet_combo.get()
        yontem = self._maliyet_map.get(etiket) or "FIFO"
        return svc.MusteriAnalizKapsam(
            cari_id=self.cari_id,
            cari_kodu=self.cari_kodu,
            unvan=self.unvan,
            baslangic=bas,
            bitis=bit,
            maliyet_yontemi=yontem,
            para_birimi=self.pb_combo.get() or "TUM",
        )

    def _uygula(self):
        try:
            kapsam = self._kapsam_al()
        except ValueError as hata:
            messagebox.showerror("Filtre", str(hata), parent=self)
            return
        try:
            self._sonuc = svc.analiz_calistir(kapsam)
        except AccessError as hata:
            messagebox.showerror("Yetki", str(hata), parent=self)
            return
        except Exception as hata:
            messagebox.showerror("Analiz", str(hata), parent=self)
            return
        self._kpi_doldur()
        self._aylik_doldur()
        self._donem_doldur()
        self._ayrinti_doldur()
        self._istisna_doldur()
        k = self._sonuc["kapsam"]
        o = self._sonuc["ozet"]
        sen = " · Maliyet senaryosu" if k.get("senaryo") else ""
        self.alt_lbl.configure(
            text=(
                f"Aralık: {_tarih_goster(k['baslangic'])} – {_tarih_goster(k['bitis'])}  ·  "
                f"Belge: {o.get('belge_sayisi')}  Satır: {o.get('satir_sayisi')}  ·  "
                f"{k['maliyet_yontemi']}{sen}  ·  "
                f"Yenileme: {_tarih_goster(k['yenileme'].date()) if k.get('yenileme') else '—'} "
                f"{k['yenileme'].strftime('%H:%M:%S') if k.get('yenileme') else ''}"
            )
        )
        # PB seçeneklerini veriden güncelle
        pbs = ["TUM"] + [p for p in (self._sonuc.get("para_birimleri") or []) if p != "TUM"]
        cur = self.pb_combo.get()
        self.pb_combo.configure(values=pbs)
        if cur in pbs:
            self.pb_combo.set(cur)

    def _kpi_doldur(self):
        o = self._sonuc["ozet"]
        kap = self._sonuc["kapsama"]
        self.kpi_lbls["net"].configure(text=_para(o.get("net_satis")))
        self.kpi_lbls["maliyet"].configure(text=_para(o.get("maliyet")))
        if kap.get("kar_eksik"):
            self.kpi_lbls["kar"].configure(text=f"{_para(o.get('brut_kar'))} (eksik)")
            self.kpi_lbls["marj"].configure(text=f"{_yuzde(o.get('kar_marji'))} (eksik)")
            self.uyari_lbl.configure(
                text=(
                    f"Uyarı: {kap.get('maliyet_eksik_satir')} satırda maliyet eksik — "
                    f"brüt kâr yalnızca maliyeti bilinen {_para(o.get('maliyetli_net'))} net satış üzerinden. "
                    "Eksik maliyet 0 sayılmadı."
                )
            )
        else:
            self.kpi_lbls["kar"].configure(text=_para(o.get("brut_kar")))
            self.kpi_lbls["marj"].configure(text=_yuzde(o.get("kar_marji")))
            self.uyari_lbl.configure(text="")
        oran = kap.get("kapsama_orani")
        self.kpi_lbls["kapsama"].configure(
            text=f"{_yuzde(oran)} ({kap.get('maliyet_bilinen_satir')}/{kap.get('satir_sayisi')})"
            if oran is not None
            else "—"
        )

    def _aylik_doldur(self):
        tv = self.aylik_tablo
        tv.delete(*tv.get_children())
        rows = self._sonuc.get("aylik") or []
        for r in rows:
            tv.insert(
                "",
                "end",
                iid=f"{r['yil']}-{r['ay']}",
                values=(
                    r.get("etiket"),
                    _para(r.get("net_satis")),
                    _para(r.get("maliyet")),
                    _para(r.get("brut_kar")),
                    _yuzde(r.get("kar_marji")),
                    r.get("bulunamayan_satir") or 0,
                ),
            )
        self._grafik_ciz(rows)

    def _grafik_ciz(self, rows: list[dict]):
        c = self.grafik
        c.delete("all")
        w = max(int(c.winfo_width() or 800), 400)
        h = 140
        if not rows:
            c.create_text(w // 2, h // 2, text="Veri yok", fill=IKINCIL)
            return
        karlar = [float(r.get("brut_kar") or 0) for r in rows]
        mx = max(abs(v) for v in karlar) or 1.0
        n = len(karlar)
        bar_w = max(8, (w - 40) // max(n, 1) - 4)
        sifir_y = h // 2
        c.create_line(20, sifir_y, w - 10, sifir_y, fill=CIZGI)
        for i, v in enumerate(karlar):
            x0 = 24 + i * (bar_w + 4)
            yuk = int((abs(v) / mx) * (h // 2 - 12))
            if v >= 0:
                y0, y1 = sifir_y - yuk, sifir_y
                fill = "#15803D"
            else:
                y0, y1 = sifir_y, sifir_y + yuk
                fill = "#B91C1C"
            # Desen: negatif için çapraz çizgi hissi — farklı outline
            c.create_rectangle(x0, y0, x0 + bar_w, y1, fill=fill, outline=LACIVERT if v < 0 else fill)
        c.create_text(8, 12, text="Kâr", anchor="w", fill=METIN, font=font(8, root=self))
        c.create_text(8, h - 12, text="Zarar", anchor="w", fill=METIN, font=font(8, root=self))

    def _donem_doldur(self):
        tv = self.donem_tablo
        tv.delete(*tv.get_children())
        for i, r in enumerate(self._sonuc.get("donem") or []):
            tv.insert(
                "",
                "end",
                iid=f"d{i}",
                values=(
                    r.get("etiket"),
                    r.get("tur"),
                    _para(r.get("net_satis")),
                    _para(r.get("maliyet")),
                    _para(r.get("brut_kar")),
                    _yuzde(r.get("kar_marji")),
                    r.get("bulunamayan_satir") or 0,
                ),
            )

    def _ayrinti_doldur(self):
        tv = self.ayrinti_tablo
        tv.delete(*tv.get_children())
        self._ayrinti_ref = {}
        if not self._sonuc:
            return
        if self._ayrinti_mod.get() == "URUN":
            for i, r in enumerate(self._sonuc.get("urunler") or []):
                miktar_txt = ", ".join(
                    f"{_para(v)} {k}" for k, v in (r.get("birim_miktarlar") or {}).items()
                )
                iid = f"u{i}"
                self._ayrinti_ref[iid] = None
                tv.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        "",
                        "",
                        "ÜRÜN",
                        f"{r.get('urun_kodu')} {r.get('urun_adi')}",
                        miktar_txt,
                        _para(r.get("net_satis")),
                        _para(r.get("maliyet")),
                        _para(r.get("brut_kar")),
                        _yuzde(r.get("kar_marji")),
                        "",
                        f"Eksik: {r.get('bulunamayan_satir') or 0}",
                    ),
                )
        else:
            for i, r in enumerate(self._sonuc.get("belgeler") or []):
                iid = f"b{i}"
                self._ayrinti_ref[iid] = {"belge_turu": r.get("belge_turu"), "belge_id": r.get("belge_id")}
                tv.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        _tarih_goster(r.get("tarih")),
                        r.get("belge_no"),
                        r.get("belge_turu"),
                        f"{r.get('belge_sayisi', '')} satır" if False else "",
                        "",
                        _para(r.get("net_satis")),
                        _para(r.get("maliyet")),
                        _para(r.get("brut_kar")),
                        _yuzde(r.get("kar_marji")),
                        r.get("para_birimi"),
                        f"Eksik: {r.get('bulunamayan_satir') or 0}",
                    ),
                )

    def _istisna_doldur(self):
        tv = self.istisna_tablo
        tv.delete(*tv.get_children())
        self._istisna_ref = {}
        if not self._sonuc:
            return
        ist = self._sonuc.get("istisnalar") or {}
        mod = self.istisna_mod.get()
        if mod == "SIFIR":
            liste = ist.get("sifir_maliyet") or []
        elif mod == "EKSIK":
            liste = ist.get("eksik_maliyet") or []
        else:
            liste = ist.get("zararina") or []
        net_t = sum((s.net_satis for s in liste), Decimal("0"))
        kar_t = sum((s.brut_kar for s in liste if s.brut_kar is not None), Decimal("0"))
        self.istisna_ozet.configure(
            text=f"Adet: {len(liste)}  ·  Net: {_para(net_t)}  ·  Kâr/Zarar: {_para(kar_t)}"
        )
        for i, s in enumerate(liste):
            iid = f"i{i}"
            self._istisna_ref[iid] = {"belge_turu": s.belge_turu, "belge_id": s.belge_id}
            tv.insert(
                "",
                "end",
                iid=iid,
                values=(
                    _tarih_goster(s.tarih),
                    s.belge_no,
                    f"{s.urun_kodu} {s.urun_adi}",
                    f"{_para(s.miktar)} {s.birim}",
                    _para(s.net_satis),
                    _para(s.toplam_maliyet),
                    _para(s.brut_kar),
                    _yuzde(s.kar_marji),
                    s.para_birimi or "TRY",
                    s.maliyet_durumu or s.durum,
                ),
            )

    def _aylik_cift_tik(self, _e=None):
        sec = self.aylik_tablo.selection()
        if not sec or not self._sonuc:
            return
        for r in self._sonuc.get("aylik") or []:
            if f"{r['yil']}-{r['ay']}" == sec[0]:
                self.bas_var.set(r["baslangic"].strftime("%d.%m.%Y"))
                self.bit_var.set(r["bitis"].strftime("%d.%m.%Y"))
                self._uygula()
                self.nb.select(self.sek_ayrinti)
                return

    def _donem_cift_tik(self, _e=None):
        sec = self.donem_tablo.selection()
        if not sec or not self._sonuc:
            return
        try:
            ix = int(sec[0][1:])
        except ValueError:
            return
        rows = self._sonuc.get("donem") or []
        if 0 <= ix < len(rows):
            r = rows[ix]
            self.bas_var.set(r["baslangic"].strftime("%d.%m.%Y"))
            self.bit_var.set(r["bitis"].strftime("%d.%m.%Y"))
            self._uygula()
            self.nb.select(self.sek_ayrinti)

    def _fatura_ac(self):
        sec = self.ayrinti_tablo.selection()
        if not sec:
            return
        ref = (getattr(self, "_ayrinti_ref", {}) or {}).get(sec[0])
        if not ref:
            messagebox.showinfo("Belge", "Ürün özetinden fatura açılmaz; fatura satırını seçin.", parent=self)
            return
        self._belge_ac(ref.get("belge_turu"), ref.get("belge_id"))

    def _istisna_fatura_ac(self):
        sec = self.istisna_tablo.selection()
        if not sec:
            return
        ref = (getattr(self, "_istisna_ref", {}) or {}).get(sec[0])
        if ref:
            self._belge_ac(ref.get("belge_turu"), ref.get("belge_id"))

    def _belge_ac(self, tur, belge_id):
        from satis_yonetici_rapor_ui import _belge_ac

        _belge_ac(self, tur, belge_id)

    def _excel(self):
        if not self._sonuc:
            messagebox.showinfo("Excel", "Önce Uygula ile raporu yükleyin.", parent=self)
            return
        from database.access import yetki_var

        if not yetki_var("excel_pdf"):
            messagebox.showerror("Yetki", "Excel aktarım yetkiniz yok.", parent=self)
            return
        yol = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".xlsx",
            filetypes=[("Excel", "*.xlsx")],
            initialfile=f"Musteri_Analiz_{self.cari_kodu}.xlsx",
        )
        if not yol:
            return
        try:
            self._excel_yaz(yol)
        except Exception as hata:
            messagebox.showerror("Excel", str(hata), parent=self)
            return
        messagebox.showinfo("Excel", f"Kaydedildi:\n{yol}", parent=self)

    def _excel_yaz(self, yol: str):
        from openpyxl import Workbook

        wb = Workbook()
        # Özet
        ws = wb.active
        ws.title = "Ozet"
        o = self._sonuc["ozet"]
        kap = self._sonuc["kapsama"]
        k = self._sonuc["kapsam"]
        ws.append(["Müşteri", f"{k['cari_kodu']} {k['unvan']}"])
        ws.append(["Başlangıç", k["baslangic"]])
        ws.append(["Bitiş", k["bitis"]])
        ws.append(["Maliyet türü", k["maliyet_yontemi"]])
        ws.append(["Senaryo", "Evet" if k.get("senaryo") else "Hayır"])
        ws.append([])
        ws.append(["Net satış", float(o.get("net_satis") or 0)])
        ws.append(["Maliyet", float(o.get("maliyet") or 0)])
        ws.append(["Brüt kâr", float(o.get("brut_kar") or 0)])
        ws.append(["Marj %", float(o["kar_marji"]) if o.get("kar_marji") is not None else None])
        ws.append(["Kapsama %", float(kap["kapsama_orani"]) if kap.get("kapsama_orani") is not None else None])
        ws.append(["Kar eksik", "Evet" if kap.get("kar_eksik") else "Hayır"])

        def _sayfa(ad, basliklar, satirlar_fn):
            w = wb.create_sheet(ad)
            w.append(basliklar)
            for row in satirlar_fn():
                w.append(row)

        _sayfa(
            "Aylik",
            ["YilAy", "Net", "Maliyet", "Kar", "Marj", "Eksik"],
            lambda: [
                [
                    r["etiket"],
                    float(r.get("net_satis") or 0),
                    float(r.get("maliyet") or 0),
                    float(r.get("brut_kar") or 0),
                    float(r["kar_marji"]) if r.get("kar_marji") is not None else None,
                    r.get("bulunamayan_satir") or 0,
                ]
                for r in self._sonuc.get("aylik") or []
            ],
        )
        _sayfa(
            "Belgeler",
            ["Tarih", "Belge", "Tur", "Net", "Maliyet", "Kar", "PB"],
            lambda: [
                [
                    r.get("tarih"),
                    r.get("belge_no"),
                    r.get("belge_turu"),
                    float(r.get("net_satis") or 0),
                    float(r.get("maliyet") or 0),
                    float(r.get("brut_kar") or 0),
                    r.get("para_birimi"),
                ]
                for r in self._sonuc.get("belgeler") or []
            ],
        )
        ist = self._sonuc.get("istisnalar") or {}
        for ad, key in (("Zararina", "zararina"), ("SifirMaliyet", "sifir_maliyet"), ("EksikMaliyet", "eksik_maliyet")):
            _sayfa(
                ad,
                ["Tarih", "Belge", "Urun", "Net", "Maliyet", "Kar", "Durum"],
                lambda key=key: [
                    [
                        s.tarih,
                        s.belge_no,
                        f"{s.urun_kodu} {s.urun_adi}",
                        float(s.net_satis or 0),
                        float(s.toplam_maliyet) if s.toplam_maliyet is not None else None,
                        float(s.brut_kar) if s.brut_kar is not None else None,
                        s.maliyet_durumu or s.durum,
                    ]
                    for s in ist.get(key) or []
                ],
            )
        wb.save(yol)


def musteri_analiz_ac(parent, cari) -> None:
    if not cari or not getattr(cari, "id", None):
        messagebox.showwarning(
            "Analiz",
            "Analiz için önce müşteri kartını kaydedin.\n"
            "Kayıtlı olmayan yeni kartta Analiz açılamaz.",
            parent=parent,
        )
        return
    if not svc.yetki_var_mi():
        messagebox.showwarning(
            "Yetki",
            "Müşteri analizi için maliyet ve kâr görme yetkisi gerekir.",
            parent=parent,
        )
        return
    try:
        dlg = MusteriAnalizDialog(parent, cari)
    except (AccessError, ValueError) as hata:
        messagebox.showerror("Analiz", str(hata), parent=parent)
        return
    parent.wait_window(dlg)
