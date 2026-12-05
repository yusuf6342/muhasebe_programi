"""Etiket tasarımcısı. Stok ve muhasebe kaydı yazmaz."""

from __future__ import annotations

import tempfile
import uuid
import webbrowser
from copy import deepcopy
from pathlib import Path
from tkinter import messagebox, ttk
import tkinter as tk

from database.etiket_tasarim import (
    ALAN_ADLARI,
    HAZIR_AD,
    HAZIR_ID,
    Alan,
    Sablon,
    alan_degeri,
    bos_konum,
    hazir_sablon,
    pdf_sayfalari,
    pdf_yaz,
    sablon_bul,
    sablon_kaydet,
    sablonlari_yukle,
    uyari_listesi,
)

OLCEK = {"%50": 2.0, "%100": 4.0, "%200": 8.0}
TURLER = ("urun_adi", "barkod", "stok_kodu", "birim", "metin")


def etiket_tasarimci_ac(parent, kayit: dict | None = None) -> None:
    EtiketTasarimci(parent, kayit)


class EtiketTasarimci(tk.Toplevel):
    def __init__(self, parent, kayit: dict | None):
        super().__init__(parent)
        self.title("Etiket Tasarımcısı")
        self.geometry("980x640")
        self.kayit = dict(kayit or {"stok_adi": "", "barkod": "", "stok_kodu": "", "birim": ""})
        self.sablon = hazir_sablon()
        self.secili = "ad"
        self.gecmis: list[Sablon] = []
        self.gelecek: list[Sablon] = []
        self._suruklenen = None
        self._olcek = tk.StringVar(value="%100")
        self._uyar = tk.StringVar(value="Baskı ölçüsü mm'dir. Yakınlaştırma yalnız ekranı değiştirir.")
        govde = ttk.Frame(self, padding=8)
        govde.pack(fill="both", expand=True)
        ust = ttk.Frame(govde)
        ust.pack(fill="x")
        self.adlar = ttk.Combobox(ust, width=36, state="readonly")
        self.adlar.pack(side="left")
        self.ad_kutusu = ttk.Entry(ust, width=28)
        self.ad_kutusu.pack(side="left", padx=4)
        self.adlar.bind("<<ComboboxSelected>>", self._ac)
        ttk.Button(ust, text="Yeni", command=self._yeni).pack(side="left", padx=4)
        ttk.Button(ust, text="Kaydet", command=self._kaydet).pack(side="left")
        ttk.Button(ust, text="Geri Al", command=self._geri).pack(side="left", padx=4)
        ttk.Button(ust, text="Yinele", command=self._yinele).pack(side="left")
        ttk.Label(ust, text="Ekran").pack(side="left", padx=(10, 2))
        olcek = ttk.Combobox(ust, textvariable=self._olcek, values=list(OLCEK), width=6, state="readonly")
        olcek.pack(side="left")
        olcek.bind("<<ComboboxSelected>>", lambda _e: self._ciz())
        ttk.Label(ust, text="En").pack(side="left", padx=(8, 2))
        self.en = ttk.Entry(ust, width=6)
        self.en.pack(side="left")
        ttk.Label(ust, text="Boy").pack(side="left", padx=(4, 2))
        self.boy = ttk.Entry(ust, width=6)
        self.boy.pack(side="left")
        ttk.Button(ust, text="Ölçüyü Uygula", command=self._olcu).pack(side="left", padx=4)

        orta = ttk.Frame(govde)
        orta.pack(fill="both", expand=True, pady=8)
        sol = ttk.Frame(orta)
        sol.pack(side="left", fill="y")
        self.liste = tk.Listbox(sol, width=22, height=16)
        self.liste.pack(fill="y", expand=True)
        self.liste.bind("<<ListboxSelect>>", self._liste_sec)
        ttk.Button(sol, text="Alan Ekle", command=self._ekle).pack(fill="x", pady=2)
        ttk.Button(sol, text="Sil", command=self._sil).pack(fill="x")
        self.tuval = tk.Canvas(orta, bg="#d9d9d9", highlightthickness=0)
        self.tuval.pack(side="left", fill="both", expand=True, padx=8)
        self.tuval.bind("<Button-1>", self._basla)
        self.tuval.bind("<B1-Motion>", self._tasi)
        self.tuval.bind("<ButtonRelease-1>", lambda _e: self._uyari())
        sag = ttk.Frame(orta)
        sag.pack(side="right", fill="y")
        ttk.Label(sag, text="Örnek ürün adı (stoktan basılmaz)").pack(anchor="w")
        self.ad_e = ttk.Entry(sag, width=28)
        self.ad_e.insert(0, self.kayit.get("stok_adi") or "")
        self.ad_e.pack(anchor="w")
        ttk.Label(sag, text="Örnek barkod (stoktan basılmaz)").pack(anchor="w", pady=(6, 0))
        self.barkod_e = ttk.Entry(sag, width=28)
        self.barkod_e.insert(0, self.kayit.get("barkod") or "")
        self.barkod_e.pack(anchor="w")
        self._elle = tk.BooleanVar(value=not bool(self.kayit.get("stok_adi") or self.kayit.get("barkod")))
        ttk.Checkbutton(
            sag, text="Elle örneği göster", variable=self._elle, command=self._ciz
        ).pack(anchor="w")
        ttk.Label(sag, text="Veri kaynağı").pack(anchor="w", pady=(8, 0))
        self.kaynak = ttk.Combobox(
            sag, values=list(ALAN_ADLARI.values()), state="readonly", width=24
        )
        self.kaynak.pack(anchor="w")
        ttk.Label(sag, text="Seçili alan, mm").pack(anchor="w", pady=(8, 0))
        self.xy = [ttk.Entry(sag, width=7) for _ in range(4)]
        satir = ttk.Frame(sag)
        satir.pack(anchor="w")
        for ad, kutu in zip(("X", "Y", "Genişlik", "Yükseklik"), self.xy):
            ttk.Label(satir, text=ad).pack(side="left")
            kutu.pack(side="left", padx=(0, 4))
        stil = ttk.Frame(sag)
        stil.pack(anchor="w", pady=4)
        ttk.Label(stil, text="Yazı").pack(side="left")
        self.font = ttk.Combobox(stil, values=("Arial",), width=8, state="readonly")
        self.font.set("Arial")
        self.font.pack(side="left", padx=2)
        ttk.Label(stil, text="Punto").pack(side="left")
        self.punto = ttk.Spinbox(stil, from_=6, to=28, width=4)
        self.punto.pack(side="left")
        self.kalin = tk.BooleanVar()
        self.italik = tk.BooleanVar()
        self.alt = tk.BooleanVar()
        ttk.Checkbutton(sag, text="Kalın", variable=self.kalin).pack(anchor="w")
        ttk.Checkbutton(sag, text="İtalik", variable=self.italik).pack(anchor="w")
        ttk.Checkbutton(sag, text="Altı çizili", variable=self.alt).pack(anchor="w")
        ttk.Button(sag, text="Özellikleri Uygula", command=self._konum).pack(anchor="w", pady=4)
        ttk.Button(sag, text="Sola Hizala", command=lambda: self._hizala("left")).pack(anchor="w", pady=2)
        ttk.Button(sag, text="Ortaya Hizala", command=lambda: self._hizala("center")).pack(anchor="w")
        ttk.Button(sag, text="PDF Önizle", command=self._onizle).pack(anchor="w", pady=(10, 2))
        ttk.Button(sag, text="Test Etiketi", command=self._test).pack(anchor="w")
        ttk.Label(govde, textvariable=self._uyar, wraplength=900).pack(anchor="w")
        self._doldur_adlar()
        self._form()
        self._ciz()

    def _px(self) -> float:
        return OLCEK[self._olcek.get()]

    def _doldur_adlar(self) -> None:
        self._sablonlar = sablonlari_yukle()
        self.adlar["values"] = [s.ad for s in self._sablonlar]
        for i, s in enumerate(self._sablonlar):
            if s.kimlik == self.sablon.kimlik:
                self.adlar.current(i)
                return
        self.adlar.current(0)

    def _form(self) -> None:
        self.en.delete(0, "end")
        self.en.insert(0, str(self.sablon.en_mm))
        self.boy.delete(0, "end")
        self.boy.insert(0, str(self.sablon.boy_mm))
        self.liste.delete(0, "end")
        self.ad_kutusu.delete(0, "end")
        self.ad_kutusu.insert(0, self.sablon.ad)
        for alan in self.sablon.alanlar:
            ad = ALAN_ADLARI.get(alan.tur, alan.tur)
            self.liste.insert("end", f"{ad}  {alan.x:g},{alan.y:g}")
        self._uyari()

    def _anlik(self) -> None:
        self.gecmis.append(deepcopy(self.sablon))
        self.gelecek.clear()

    def _ac(self, _e=None) -> None:
        i = self.adlar.current()
        if i < 0:
            return
        self.sablon = deepcopy(self._sablonlar[i])
        self.secili = self.sablon.alanlar[0].kimlik if self.sablon.alanlar else ""
        self._form()
        self._ciz()

    def _yeni(self) -> None:
        self._anlik()
        self.sablon = Sablon(str(uuid.uuid4()), "Yeni etiket", 58, 30, alanlar=[
            Alan("ad", "urun_adi", 2, 1.5, 54, 8, kalin=True),
            Alan("barkod", "barkod", 4, 10, 50, 17),
        ])
        self._form()
        self._ciz()

    def _olcu(self) -> None:
        try:
            en = float(self.en.get().replace(",", "."))
            boy = float(self.boy.get().replace(",", "."))
        except ValueError:
            messagebox.showwarning("Ölçü", "En ve boy milimetre olmalıdır.", parent=self)
            return
        if en <= 0 or boy <= 0:
            messagebox.showwarning("Ölçü", "Ölçü sıfır veya negatif olamaz.", parent=self)
            return
        self._anlik()
        self.sablon.en_mm = en
        self.sablon.boy_mm = boy
        self._ciz()
        self._uyari()

    def _ekle(self) -> None:
        pencere = tk.Toplevel(self)
        pencere.title("Alan Ekle")
        pencere.transient(self)
        cerceve = ttk.Frame(pencere, padding=10)
        cerceve.pack(fill="both", expand=True)
        tur = tk.StringVar(value="dinamik")
        ttk.Radiobutton(cerceve, text="Dinamik stok bilgisi", variable=tur, value="dinamik").pack(anchor="w")
        secim = ttk.Combobox(
            cerceve,
            values=[ad for anahtar, ad in ALAN_ADLARI.items() if anahtar != "metin"],
            state="readonly",
            width=28,
        )
        secim.current(0)
        secim.pack(anchor="w", pady=4)
        ttk.Radiobutton(cerceve, text="Sabit metin", variable=tur, value="sabit").pack(anchor="w")
        sabit = ttk.Entry(cerceve, width=30)
        sabit.pack(anchor="w", pady=4)

        def onay() -> None:
            if tur.get() == "sabit":
                anahtar, metin, kaynak = "metin", sabit.get() or "Metin", "sabit"
                w, h = 30, 6
            else:
                ad = secim.get()
                anahtar = next(k for k, v in ALAN_ADLARI.items() if v == ad)
                metin, kaynak = "", "dinamik"
                w, h = (50, 16) if anahtar == "barkod" else (40, 6)
            x, y = bos_konum(self.sablon, w, h)
            self._anlik()
            self.sablon.alanlar.append(
                Alan(str(uuid.uuid4())[:8], anahtar, x, y, w, h, metin=metin, kaynak=kaynak)
            )
            self.secili = self.sablon.alanlar[-1].kimlik
            pencere.destroy()
            self._form()
            self._ciz()
            self._uyari()

        ttk.Button(cerceve, text="Ekle", command=onay).pack(anchor="e", pady=(8, 0))
        pencere.grab_set()
        self.wait_window(pencere)

    def _sil(self) -> None:
        if not self.liste.curselection():
            return
        self._anlik()
        del self.sablon.alanlar[self.liste.curselection()[0]]
        self._form()
        self._ciz()

    def _secili_alan(self) -> Alan | None:
        for alan in self.sablon.alanlar:
            if alan.kimlik == self.secili:
                return alan
        return self.sablon.alanlar[0] if self.sablon.alanlar else None

    def _liste_sec(self, _e=None) -> None:
        if not self.liste.curselection():
            return
        self.secili = self.sablon.alanlar[self.liste.curselection()[0]].kimlik
        alan = self._secili_alan()
        if alan:
            for kutu, deger in zip(self.xy, (alan.x, alan.y, alan.w, alan.h)):
                kutu.delete(0, "end")
                kutu.insert(0, f"{deger:g}")
            self.kalin.set(alan.kalin)
            self.italik.set(alan.italik)
            self.alt.set(alan.alt_cizili)
            self.punto.delete(0, "end")
            self.punto.insert(0, f"{alan.punto:g}")
            self.font.set(alan.font or "Arial")
            self.kaynak.set(ALAN_ADLARI.get(alan.tur, alan.tur))
        self._ciz()

    def _konum(self) -> None:
        alan = self._secili_alan()
        if alan is None or alan.kilit:
            return
        try:
            x, y, w, h = [float(k.get().replace(",", ".")) for k in self.xy]
        except ValueError:
            messagebox.showwarning("Konum", "X, Y, genişlik ve yükseklik mm olmalıdır.", parent=self)
            return
        self._anlik()
        alan.x, alan.y, alan.w, alan.h = x, y, w, h
        try:
            alan.punto = float(str(self.punto.get()).replace(",", "."))
        except ValueError:
            alan.punto = 8
        alan.font = self.font.get() or "Arial"
        alan.kalin = bool(self.kalin.get())
        alan.italik = bool(self.italik.get())
        alan.alt_cizili = bool(self.alt.get())
        ad = self.kaynak.get()
        anahtar = next((k for k, v in ALAN_ADLARI.items() if v == ad), alan.tur)
        if anahtar != alan.tur:
            alan.tur = anahtar
            alan.kaynak = "sabit" if anahtar == "metin" else "dinamik"
            if alan.kaynak == "dinamik":
                alan.metin = ""
        self._form()
        self._ciz()

    def _stil(self) -> None:
        alan = self._secili_alan()
        if alan and alan.tur != "barkod":
            self._anlik()
            alan.kalin = bool(self.kalin.get())
            self._ciz()

    def _hizala(self, yon: str) -> None:
        alan = self._secili_alan()
        if alan is None or alan.kilit:
            return
        self._anlik()
        if yon == "left":
            alan.x = self.sablon.kenar_mm
        else:
            alan.x = round((self.sablon.en_mm - alan.w) / 2, 2)
        self._form()
        self._ciz()

    def _geri(self) -> None:
        if not self.gecmis:
            return
        self.gelecek.append(deepcopy(self.sablon))
        self.sablon = self.gecmis.pop()
        self._form()
        self._ciz()

    def _yinele(self) -> None:
        if not self.gelecek:
            return
        self.gecmis.append(deepcopy(self.sablon))
        self.sablon = self.gelecek.pop()
        self._form()
        self._ciz()

    def _ciz(self) -> None:
        c = self.tuval
        c.delete("all")
        px = self._px()
        en = self.sablon.en_mm * px
        boy = self.sablon.boy_mm * px
        c.create_rectangle(20, 20, 20 + en, 20 + boy, fill="white", outline="#333", tags=("kagit",))
        c.create_text(20, 8, anchor="w", text=f"{self.sablon.en_mm:g} × {self.sablon.boy_mm:g} mm", fill="#444")
        for alan in self.sablon.alanlar:
            x0 = 20 + alan.x * px
            y0 = 20 + alan.y * px
            x1 = x0 + alan.w * px
            y1 = y0 + alan.h * px
            renk = "#1d4ed8" if alan.kimlik == self.secili else "#888"
            c.create_rectangle(x0, y0, x1, y1, outline=renk, tags=("alan", alan.kimlik))
            ornek = self._ornek()
            yazi = alan_degeri(alan, ornek) or ALAN_ADLARI.get(alan.tur, alan.tur)
            if alan.tur == "barkod":
                yazi = yazi or "Barkod"
            c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=yazi[:40], tags=("alan", alan.kimlik))

    def _basla(self, event) -> None:
        px = self._px()
        for alan in reversed(self.sablon.alanlar):
            if 20 + alan.x * px <= event.x <= 20 + (alan.x + alan.w) * px and 20 + alan.y * px <= event.y <= 20 + (alan.y + alan.h) * px:
                if alan.kilit:
                    return
                self.secili = alan.kimlik
                self._anlik()
                self._suruklenen = (alan, event.x, event.y, alan.x, alan.y)
                self._ciz()
                return

    def _tasi(self, event) -> None:
        if not self._suruklenen:
            return
        alan, x0, y0, ax, ay = self._suruklenen
        px = self._px()
        alan.x = round(ax + (event.x - x0) / px, 2)
        alan.y = round(ay + (event.y - y0) / px, 2)
        if alan.kimlik == self.secili:
            for kutu, deger in zip(self.xy, (alan.x, alan.y, alan.w, alan.h)):
                kutu.delete(0, "end")
                kutu.insert(0, f"{deger:g}")
        self._ciz()

    def _uyari(self) -> None:
        notlar = uyari_listesi(self.sablon)
        self._uyar.set(" ; ".join(notlar) if notlar else "Baskı ölçüsü mm'dir. Yakınlaştırma şablonu değiştirmez.")

    def _ornek(self) -> dict:
        if self._elle.get() or not (self.kayit.get("stok_adi") or self.kayit.get("barkod")):
            return {
                "stok_adi": self.ad_e.get(),
                "barkod": self.barkod_e.get(),
                "stok_kodu": self.kayit.get("stok_kodu") or "",
                "birim": self.kayit.get("birim") or "",
                "fiyat_metin": self.kayit.get("fiyat_metin") or "",
                "para_birimi": self.kayit.get("para_birimi") or "",
            }
        return dict(self.kayit)

    def _kaydet(self) -> None:
        self.sablon.ad = self.ad_kutusu.get().strip() or self.sablon.ad
        try:
            kayit = sablon_kaydet(self.sablon)
        except ValueError as exc:
            messagebox.showwarning("Kayıt", str(exc), parent=self)
            return
        self.sablon = kayit
        self._sablonlar = sablonlari_yukle()
        self._doldur_adlar()
        messagebox.showinfo("Kayıt", f"Şablon kaydedildi: {kayit.ad}", parent=self)

    def _pdf(self, kayitlar, adetler=None) -> None:
        sayfalar, atlanan = pdf_sayfalari(self.sablon, kayitlar, adetler)
        if atlanan:
            messagebox.showwarning("Atlanan", "\n".join(atlanan), parent=self)
        if not sayfalar:
            return
        klasor = Path(tempfile.gettempdir()) / "muhasebe_etiket"
        klasor.mkdir(exist_ok=True)
        yol = klasor / "etiket_tasarim.pdf"
        pdf_yaz(yol, self.sablon, sayfalar)
        webbrowser.open(yol.as_uri())

    def _onizle(self) -> None:
        self._pdf([self._ornek()])

    def _test(self) -> None:
        self._pdf([{"stok_adi": "ÖLÇÜ TEST", "barkod": "0123", "stok_kodu": "", "birim": ""}])


def sablon_pdf_ac(sablon_id: str, kayitlar: list[dict], adetler: list[int] | None = None, en=None, boy=None):
    bulunan = sablon_bul(sablon_id) if sablon_id else None
    if bulunan is None:
        return None, ["Seçilen etiket şablonu bulunamadı. Başka etikete geçilmedi; listeden yeniden seçin."], None
    sablon = deepcopy(bulunan)
    if en:
        sablon.en_mm = float(en)
    if boy:
        sablon.boy_mm = float(boy)
    sayfalar, atlanan = pdf_sayfalari(sablon, kayitlar, adetler)
    if not sayfalar:
        return None, atlanan, sablon
    klasor = Path(tempfile.gettempdir()) / "muhasebe_etiket"
    klasor.mkdir(exist_ok=True)
    yol = klasor / "barkod_urun_adi.pdf"
    pdf_yaz(yol, sablon, sayfalar)
    webbrowser.open(yol.as_uri())
    return yol, atlanan, sablon
