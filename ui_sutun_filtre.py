"""Sütun başlığının altında hizalı filtre kutusu ve huni menüsü.

Koşul mantığı database.liste_filtre içindedir. Bu bileşen kayıt yazmaz.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from database.liste_filtre import FiltreHatasi, filtre_ozeti, satir_uyuyor

KOSULLAR = {
    "metin": (
        ("icerir", "İçerir"),
        ("baslar", "Başlar"),
        ("biter", "Biter"),
        ("icermez", "İçermez"),
        ("esit", "Eşit"),
        ("esit_degil", "Eşit Değil"),
        ("bos", "Boş"),
        ("bos_degil", "Boş Değil"),
        ("temizle", "Temizle"),
    ),
    "tarih": (
        ("esit", "Eşit"),
        ("esit_degil", "Eşit Değil"),
        ("oncesinde", "Öncesinde"),
        ("oncesinde_esit", "Öncesinde veya Eşit"),
        ("sonrasinda", "Sonrasında"),
        ("sonrasinda_esit", "Sonrasında veya Eşit"),
        ("arasinda", "Arasında"),
        ("bos", "Boş"),
        ("bos_degil", "Boş Değil"),
        ("temizle", "Temizle"),
    ),
    "saat": (
        ("esit", "Eşit"),
        ("esit_degil", "Eşit Değil"),
        ("oncesinde", "Öncesinde"),
        ("oncesinde_esit", "Öncesinde veya Eşit"),
        ("sonrasinda", "Sonrasında"),
        ("sonrasinda_esit", "Sonrasında veya Eşit"),
        ("arasinda", "Arasında"),
        ("saat_yok", "Saat Bilgisi Yok"),
        ("saat_var", "Saat Bilgisi Var"),
        ("temizle", "Temizle"),
    ),
    "sayi": (
        ("esit", "Eşit"),
        ("esit_degil", "Eşit Değil"),
        ("buyuk", "Büyük"),
        ("buyuk_esit", "Büyük Eşit"),
        ("kucuk", "Küçük"),
        ("kucuk_esit", "Küçük Eşit"),
        ("arasinda", "Arasında"),
        ("bos", "Boş"),
        ("bos_degil", "Boş Değil"),
        ("temizle", "Temizle"),
    ),
}

VARSAYILAN = {"metin": "icerir", "tarih": "esit", "saat": "esit", "sayi": "esit"}
ETIKET = {kod: ad for grup in KOSULLAR.values() for kod, ad in grup}
DEGERSIZ = {"bos", "bos_degil", "saat_yok", "saat_var", "temizle"}


class SutunFiltreSatiri(ttk.Frame):
    """Tablo sütunlarının hemen üstünde, yatay kaydırmayla birlikte hizalanır."""

    YUKSEKLIK = 24

    def __init__(self, parent, tablo, kolonlar, *, on_uygula, spacer=50):
        super().__init__(parent, height=self.YUKSEKLIK)
        self.pack_propagate(False)
        self.tablo = tablo
        self.kolonlar = list(kolonlar)
        self.on_uygula = on_uygula
        self.spacer = spacer
        self._kutular: dict[str, dict] = {}
        self._kilit = False
        self._kayma = 0.0
        for anahtar, _baslik, tur in self.kolonlar:
            hucre = tk.Frame(self, height=self.YUKSEKLIK, bg="#F3F4F6")
            giris = ttk.Entry(hucre, width=4)
            giris.pack(side="left", fill="both", expand=True, padx=(1, 0), pady=1)
            huni = tk.Button(
                hucre,
                text="▾",
                font=("Segoe UI", 7),
                width=1,
                padx=0,
                pady=0,
                relief="flat",
                bd=0,
                bg="#F3F4F6",
                activebackground="#E5E7EB",
                command=lambda a=anahtar: self._menu(a),
            )
            huni.pack(side="right", fill="y")
            self._kutular[anahtar] = {
                "tur": tur,
                "kosul": VARSAYILAN.get(tur, "icerir"),
                "giris": giris,
                "huni": huni,
                "hucre": hucre,
                "deger2": "",
            }
            giris.bind("<Return>", lambda _e: self.on_uygula())
        self.hizala()
        tablo.bind("<Configure>", lambda _e: self.hizala(), add="+")
        tablo.bind("<ButtonRelease-1>", lambda _e: self.hizala(), add="+")
        tablo.bind("<B1-Motion>", lambda _e: self.hizala(), add="+")
        self.bind("<Configure>", lambda _e: self.hizala(), add="+")

    def kaydir(self, ilk: float) -> None:
        self._kayma = float(ilk or 0)
        self.hizala()

    def hizala(self):
        try:
            sol = int(self.tablo.column("#0", "width")) + int(self.tablo.column("sec", "width"))
        except tk.TclError:
            sol = self.spacer
        genislikler = []
        for anahtar, _b, _t in self.kolonlar:
            try:
                genislikler.append(max(int(self.tablo.column(anahtar, "width")), 36))
            except tk.TclError:
                genislikler.append(80)
        toplam = sol + sum(genislikler)
        gorunen = max(self.winfo_width(), 1)
        kayma = int(self._kayma * toplam) if toplam > gorunen else 0
        x = sol - kayma
        for (anahtar, _b, _t), gen in zip(self.kolonlar, genislikler):
            hucre = self._kutular[anahtar]["hucre"]
            if x + gen < 0 or x > gorunen:
                hucre.place_forget()
            else:
                hucre.place(x=x, y=0, width=gen, height=self.YUKSEKLIK)
            x += gen

    def _hizala(self):
        self.hizala()

    def _menu(self, anahtar):
        kutu = self._kutular[anahtar]
        menu = tk.Menu(self, tearoff=0)
        for kod, ad in KOSULLAR[kutu["tur"]]:
            menu.add_command(label=ad, command=lambda c=kod, a=anahtar: self._kosul_sec(a, c))
        menu.post(self.winfo_pointerx(), self.winfo_pointery())

    def _kosul_sec(self, anahtar, kosul):
        kutu = self._kutular[anahtar]
        if kosul == "temizle":
            self.temizle_alan(anahtar)
            self.on_uygula()
            return
        if kosul == "arasinda":
            if not self._aralik_penceresi(anahtar):
                return
            kutu["kosul"] = kosul
            self._isaret(anahtar)
            self.on_uygula()
            return
        kutu["kosul"] = kosul
        self._isaret(anahtar)
        if kosul in DEGERSIZ:
            self.on_uygula()

    def _isaret(self, anahtar):
        kutu = self._kutular[anahtar]
        kosul = kutu["kosul"]
        kisa = {"icerir": "iç", "esit": "=", "arasinda": "↔"}.get(kosul, ETIKET.get(kosul, kosul)[:3])
        kutu["huni"].configure(text=kisa[:3])
        ipucu = ETIKET.get(kosul, kosul)
        if kosul == "arasinda" and kutu["deger2"]:
            ipucu = f"Arasında {kutu['giris'].get()} – {kutu['deger2']}"
        kutu["huni"].configure(takefocus=True)
        try:
            kutu["giris"].configure(foreground="#1D4ED8" if self._etkin(anahtar) else "")
        except tk.TclError:
            pass
        kutu["huni"].tooltip = ipucu

    def _etkin(self, anahtar) -> bool:
        kutu = self._kutular[anahtar]
        if kutu["kosul"] in DEGERSIZ - {"temizle"}:
            return True
        if kutu["kosul"] == "arasinda":
            return bool((kutu["giris"].get() or "").strip() and (kutu["deger2"] or "").strip())
        return bool((kutu["giris"].get() or "").strip())

    def _aralik_penceresi(self, anahtar) -> bool:
        kutu = self._kutular[anahtar]
        pencere = tk.Toplevel(self)
        pencere.title("Arasında")
        pencere.transient(self.winfo_toplevel())
        pencere.grab_set()
        ttk.Label(pencere, text="Başlangıç").grid(row=0, column=0, padx=8, pady=6)
        bas = ttk.Entry(pencere, width=16)
        bas.grid(row=0, column=1, padx=8, pady=6)
        bas.insert(0, kutu["giris"].get())
        ttk.Label(pencere, text="Bitiş").grid(row=1, column=0, padx=8, pady=6)
        bit = ttk.Entry(pencere, width=16)
        bit.grid(row=1, column=1, padx=8, pady=6)
        bit.insert(0, kutu["deger2"])
        sonuc = {"tamam": False}

        def _ok(_e=None):
            sonuc["tamam"] = True
            pencere.destroy()

        ttk.Button(pencere, text="Uygula", command=_ok).grid(row=2, column=1, padx=8, pady=8, sticky="e")
        bas.bind("<Return>", _ok)
        bit.bind("<Return>", _ok)
        pencere.wait_window()
        if not sonuc["tamam"]:
            return False
        kutu["giris"].delete(0, "end")
        kutu["giris"].insert(0, f"{bas.get().strip()} – {bit.get().strip()}")
        kutu["deger2"] = bit.get().strip()
        kutu["_bas"] = bas.get().strip()
        return True

    def temizle_alan(self, anahtar, *, sessiz=False):
        kutu = self._kutular.get(anahtar)
        if not kutu:
            return
        kutu["kosul"] = VARSAYILAN.get(kutu["tur"], "icerir")
        kutu["deger2"] = ""
        kutu.pop("_bas", None)
        kutu["giris"].delete(0, "end")
        kutu["huni"].configure(text="▾")
        if not sessiz:
            return

    def temizle(self):
        for anahtar in list(self._kutular):
            self.temizle_alan(anahtar, sessiz=True)

    def oku(self) -> list[dict]:
        filtreler = []
        for anahtar, _baslik, tur in self.kolonlar:
            kutu = self._kutular[anahtar]
            kosul = kutu["kosul"]
            if not self._etkin(anahtar):
                continue
            if kosul == "arasinda":
                deger = kutu.get("_bas") or ""
                deger2 = kutu.get("deger2") or ""
                if "–" in kutu["giris"].get() and not deger:
                    parca = kutu["giris"].get().split("–", 1)
                    deger = parca[0].strip()
                    deger2 = parca[1].strip() if len(parca) > 1 else deger2
            else:
                deger = kutu["giris"].get().strip()
                deger2 = None
            filtreler.append(
                {"alan": anahtar, "tur": tur, "kosul": kosul, "deger": deger, "deger2": deger2}
            )
        return filtreler

    def ozet(self, basliklar: dict[str, str]) -> str:
        try:
            return filtre_ozeti(self.oku(), basliklar)
        except FiltreHatasi:
            return ""


def pos_satirlari_suz(kayitlar: list[dict], filtreler: list[dict]) -> list[dict]:
    if not filtreler:
        return list(kayitlar)

    def _deger(s, alan):
        harita = {
            "tarih": s.get("tarih"),
            "islem_saati": s.get("islem_saati"),
            "belge": s.get("belge_no"),
            "fatura": s.get("fatura_no"),
            "cari_kod": s.get("cari_kodu"),
            "cari": s.get("cari"),
            "pos": s.get("pos_hesap"),
            "banka": s.get("banka"),
            "hedef": s.get("hedef_hesap"),
            "brut": s.get("brut"),
            "oran": s.get("komisyon_orani"),
            "komisyon": s.get("komisyon"),
            "kesinti": s.get("diger_kesinti"),
            "net": s.get("net"),
            "valor_gun": s.get("valor_gun"),
            "valor": s.get("valor_tarihi"),
            "yatis": s.get("gercek_yatis_tarihi"),
            "aktarilan": s.get("aktarilan_net"),
            "kalan": s.get("kalan_net"),
            "durum": s.get("durum"),
            "aktarim": s.get("aktarim_belge_no"),
            "yontem": s.get("aktarim_yontemi"),
            "teyit": "var" if s.get("banka_teyidi") else "",
            "cekim": s.get("cekim"),
            "aciklama": s.get("aciklama"),
        }
        return harita.get(alan)

    sonuc = []
    for s in kayitlar:
        degerler = {f["alan"]: _deger(s, f["alan"]) for f in filtreler}
        if satir_uyuyor(degerler, filtreler):
            sonuc.append(s)
    return sonuc
