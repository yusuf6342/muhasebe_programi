"""Cari karta bağlı ürün arama ve ürün hareketleri — salt okunur pencere."""

from __future__ import annotations

import csv
import threading
from datetime import date, datetime
from decimal import Decimal
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

from cari_kart_tema import (
    ACIK_BG,
    BEYAZ,
    IKINCIL,
    LACIVERT,
    METIN,
    STRIPE,
    font,
    tk_buton,
)
from database.cari_urun_hareket_service import (
    BOS_SONUC,
    CARI_GEREKLI,
    CariUrunHareketService,
)
from ui_tablo_siralama import (
    dogal_belge_anahtar,
    liste_sirala,
    islem_siralamasi_degistir,
    treeview_basliklari_guncelle,
)
from ui_takvim import takvim_butonu

KOLONLAR = (
    "tarih", "saat", "tur", "belge", "kod", "barkod", "urun", "miktar", "birim",
    "fiyat", "net_fiyat", "iskonto", "kdv", "tutar", "pb", "durum", "depo", "sube", "kaynak",
)
BASLIKLAR = {
    "tarih": "Tarih",
    "saat": "Saat",
    "tur": "Belge türü",
    "belge": "Belge no",
    "kod": "Ürün kodu",
    "barkod": "Barkod",
    "urun": "Ürün adı",
    "miktar": "Miktar",
    "birim": "Birim",
    "fiyat": "Birim fiyat",
    "net_fiyat": "Net birim",
    "iskonto": "İskonto",
    "kdv": "KDV",
    "tutar": "Satır tutarı",
    "pb": "PB",
    "durum": "Durum",
    "depo": "Depo",
    "sube": "Şube",
    "kaynak": "Kaynak belge",
}
SAYISAL = frozenset({"miktar", "fiyat", "net_fiyat", "iskonto", "kdv", "tutar"})
HIZALAR = {k: ("e" if k in SAYISAL else "w") for k in KOLONLAR}
GENISLIK = {
    "tarih": 88, "saat": 52, "tur": 100, "belge": 110, "kod": 90, "barkod": 110,
    "urun": 180, "miktar": 70, "birim": 54, "fiyat": 90, "net_fiyat": 90,
    "iskonto": 70, "kdv": 70, "tutar": 100, "pb": 44, "durum": 220, "depo": 90,
    "sube": 90, "kaynak": 110,
}
TURLER = ("Tümü", "Alış", "Satış", "Alış İade", "Satış İade", "Alış İrsaliye", "Satış İrsaliye")


def _sayi(deger, basamak: int = 2) -> str:
    if deger is None or deger == "":
        return ""
    try:
        n = Decimal(str(deger))
    except Exception:
        return str(deger)
    metin = f"{n:,.{basamak}f}"
    return metin.replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih_oku(metin: str) -> date | None:
    ham = (metin or "").strip()
    if not ham:
        return None
    for kalip in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(ham, kalip).date()
        except ValueError:
            continue
    raise ValueError("Tarih gg.aa.yyyy biçiminde olmalı.")


def evrak_ac(parent, satir: dict, cari_id: int) -> bool:
    """Gerçek belgeyi tür + kimlik ile açar. Numara tek başına kullanılmaz."""
    tur = (satir.get("belge_turu") or "").strip()
    belge_id = satir.get("belge_id")
    if not belge_id:
        return False
    from belge_onizleme_ui import belge_id_ile_ac

    if tur == "Satış":
        return belge_id_ile_ac(parent, belge_id=int(belge_id), belge_turu="satis")
    if tur == "Satış İade":
        return belge_id_ile_ac(parent, belge_id=int(belge_id), belge_turu="satis_iade")
    if tur == "Alış":
        return belge_id_ile_ac(parent, belge_id=int(belge_id), belge_turu="alis")
    if tur == "Alış İade":
        return belge_id_ile_ac(parent, belge_id=int(belge_id), belge_turu="alis_iade")
    if tur == "Satış İrsaliye":
        from database.satis_irsaliyesi_service import SatisIrsaliyesiService
        from satis_irsaliyesi_ui import SatisIrsaliyesiDialog

        irs = SatisIrsaliyesiService.getir(int(belge_id))
        if irs is None or int(irs.cari_id) != int(cari_id):
            raise ValueError("Satış irsaliyesi bu cariye ait değil.")
        dialog = SatisIrsaliyesiDialog(parent, irsaliye=irs)
        parent.wait_window(dialog)
        return True
    if tur == "Alış İrsaliye":
        from alis_ui import AlisIrsaliyesiDialog
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService

        irs = AlisIrsaliyesiService.getir(int(belge_id))
        if irs is None or int(irs.cari_id) != int(cari_id):
            raise ValueError("Alış irsaliyesi bu cariye ait değil.")
        dialog = AlisIrsaliyesiDialog(parent, irsaliye=irs)
        parent.wait_window(dialog)
        return True
    return False


class CariUrunAramaDialog(tk.Toplevel):
    def __init__(self, parent, cari):
        super().__init__(parent)
        self.cari_id = int(getattr(cari, "id", 0) or 0)
        self._nesil = 0
        self._adaylar: list[dict] = []
        self._satirlar: list[dict] = []
        self._ozet: dict = {}
        self._urun: dict | None = None
        self._baslik: dict = {}
        self._sira_kolon = "tarih"
        self._sira_azalan = True
        self._arama_isi = None
        self._firma = CariUrunHareketService.firma_baglami()
        self.title("Ürün Arama")
        self.geometry("1280x760")
        self.minsize(980, 600)
        self.configure(bg=ACIK_BG)
        try:
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except Exception:
            pass
        self._kur()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        if not self.cari_id:
            messagebox.showinfo("Ürün Arama", CARI_GEREKLI, parent=self)
            self.after(0, self.destroy)
            return
        self._basligi_yukle()
        self._filtre_seceneklerini_yukle()
        self._aday_ara()

    def _kur(self) -> None:
        ust = tk.Frame(self, bg=BEYAZ, padx=10, pady=8)
        ust.pack(fill="x")
        self._baslik_lbl = tk.Label(
            ust, text="Ürün Arama", bg=BEYAZ, fg=LACIVERT, font=font(13, "bold", self), anchor="w"
        )
        self._baslik_lbl.pack(fill="x")
        self._firma_lbl = tk.Label(
            ust,
            text=self._firma_metni(),
            bg=BEYAZ, fg=IKINCIL, font=font(9, root=self), anchor="w",
        )
        self._firma_lbl.pack(fill="x")
        tk.Label(
            ust,
            text="Birim fiyat ve satır tutarı KDV hariç, iskonto sonrasıdır. Para birimi ayrı PB sütunundadır.",
            bg=BEYAZ, fg=METIN, font=font(9, root=self), anchor="w",
        ).pack(fill="x", pady=(2, 0))

        ara = tk.Frame(self, bg=ACIK_BG, padx=10, pady=6)
        ara.pack(fill="x")
        tk.Label(ara, text="Ürün adı, kod veya barkod:", bg=ACIK_BG, fg=METIN, font=font(10, root=self)).pack(
            side="left"
        )
        self.arama = ttk.Entry(ara, width=36)
        self.arama.pack(side="left", padx=6)
        self.arama.bind("<KeyRelease>", self._arama_gecikmeli)
        self.arama.bind("<Return>", lambda _e: self._aday_ara())
        tk_buton(ara, "Ara", self._aday_ara, rol="ara").pack(side="left")

        govde = tk.Frame(self, bg=ACIK_BG)
        govde.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        sol = tk.Frame(govde, bg=BEYAZ)
        sol.pack(side="left", fill="y", padx=(0, 8))
        tk.Label(sol, text="Bu carinin ürünleri", bg=BEYAZ, fg=LACIVERT, font=font(10, "bold", self)).pack(
            anchor="w", padx=6, pady=4
        )
        self.aday_liste = tk.Listbox(sol, width=36, height=18, font=font(10, root=self), activestyle="dotbox")
        self.aday_liste.pack(fill="y", expand=True, padx=6, pady=(0, 6))
        self.aday_liste.bind("<<ListboxSelect>>", lambda _e: self._urun_secildi())

        sag = tk.Frame(govde, bg=ACIK_BG)
        sag.pack(side="left", fill="both", expand=True)

        filtre = tk.Frame(sag, bg=ACIK_BG)
        filtre.pack(fill="x", pady=(0, 4))
        tk.Label(filtre, text="Tür:", bg=ACIK_BG, font=font(9, root=self)).pack(side="left")
        self.tur = ttk.Combobox(filtre, values=TURLER, state="readonly", width=16)
        self.tur.set("Tümü")
        self.tur.pack(side="left", padx=4)
        tk.Label(filtre, text="Başlangıç:", bg=ACIK_BG, font=font(9, root=self)).pack(side="left")
        self.tarih_bas = ttk.Entry(filtre, width=11)
        self.tarih_bas.pack(side="left", padx=2)
        takvim_butonu(filtre, self.tarih_bas)
        tk.Label(filtre, text="Bitiş:", bg=ACIK_BG, font=font(9, root=self)).pack(side="left")
        self.tarih_bit = ttk.Entry(filtre, width=11)
        self.tarih_bit.pack(side="left", padx=2)
        takvim_butonu(filtre, self.tarih_bit)
        tk.Label(filtre, text="Depo:", bg=ACIK_BG, font=font(9, root=self)).pack(side="left")
        self.depo = ttk.Combobox(filtre, values=("Tümü",), state="readonly", width=14)
        self.depo.set("Tümü")
        self.depo.pack(side="left", padx=4)
        tk.Label(filtre, text="Şube:", bg=ACIK_BG, font=font(9, root=self)).pack(side="left")
        self.sube = ttk.Combobox(filtre, values=("Tümü",), state="readonly", width=14)
        self.sube.set("Tümü")
        self.sube.pack(side="left", padx=4)
        self._sube_idler = {"Tümü": None}
        tk_buton(filtre, "Uygula", self._hareketleri_yukle, rol="ara").pack(side="left", padx=4)
        tk_buton(filtre, "Tüm tarihler", self._tarih_temizle, rol="ikincil").pack(side="left")

        tablo_cerceve = tk.Frame(sag, bg=BEYAZ)
        tablo_cerceve.pack(fill="both", expand=True)
        self.tablo = ttk.Treeview(tablo_cerceve, columns=KOLONLAR, show="headings", selectmode="browse")
        dikey = ttk.Scrollbar(tablo_cerceve, orient="vertical", command=self.tablo.yview)
        yatay = ttk.Scrollbar(tablo_cerceve, orient="horizontal", command=self.tablo.xview)
        self.tablo.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
        self.tablo.grid(row=0, column=0, sticky="nsew")
        dikey.grid(row=0, column=1, sticky="ns")
        yatay.grid(row=1, column=0, sticky="ew")
        tablo_cerceve.rowconfigure(0, weight=1)
        tablo_cerceve.columnconfigure(0, weight=1)
        for kolon in KOLONLAR:
            self.tablo.column(kolon, width=GENISLIK[kolon], anchor=HIZALAR[kolon], stretch=kolon == "urun")
        self.tablo.tag_configure("tek", background=BEYAZ)
        self.tablo.tag_configure("cift", background=STRIPE)
        self.tablo.tag_configure("bekleyen", background="#FFF6E0")
        try:
            stil = ttk.Style(self)
            stil.configure("Treeview", font=font(10, root=self), rowheight=24)
            stil.configure("Treeview.Heading", font=font(9, "bold", self))
        except tk.TclError:
            pass
        self._basliklari_yaz()
        self.tablo.bind("<Double-1>", lambda _e: self._evrak_ac())

        self.durum_lbl = tk.Label(sag, text="", bg=ACIK_BG, fg=LACIVERT, font=font(9, root=self), anchor="w")
        self.durum_lbl.pack(fill="x", pady=(4, 0))
        self.ozet_lbl = tk.Label(
            sag, text="", bg=ACIK_BG, fg=METIN, font=font(9, root=self), anchor="w", justify="left"
        )
        self.ozet_lbl.pack(fill="x")

        alt = tk.Frame(self, bg=ACIK_BG, padx=10, pady=8)
        alt.pack(fill="x")
        tk_buton(alt, "Evrak Aç", self._evrak_ac, rol="ara").pack(side="left")
        tk_buton(alt, "Excel", lambda: self._disari("xlsx"), rol="excel").pack(side="left", padx=6)
        tk_buton(alt, "CSV", lambda: self._disari("csv"), rol="excel").pack(side="left")
        tk_buton(alt, "Kapat", self.destroy, rol="ikincil").pack(side="right")

    def _firma_metni(self) -> str:
        kod = self._firma.get("firma_kodu") or ""
        unvan = self._firma.get("firma_unvan") or ""
        return f"Firma: {kod} {unvan}".strip()

    def _baglam_ayni(self) -> bool:
        simdi = CariUrunHareketService.firma_baglami()
        return simdi.get("company_id") == self._firma.get("company_id")

    def _basligi_yukle(self) -> None:
        try:
            self._baslik = CariUrunHareketService.cari_baslik(self.cari_id)
        except ValueError as exc:
            messagebox.showinfo("Ürün Arama", str(exc), parent=self)
            self.destroy()
            return
        self._baslik_lbl.configure(
            text=f"Ürün Arama — {self._baslik.get('cari_kodu')} — {self._baslik.get('unvan')}"
        )
        self.title(f"Ürün Arama — {self._baslik.get('cari_kodu')}")

    def _filtre_seceneklerini_yukle(self) -> None:
        sec = CariUrunHareketService.filtre_secenekleri(self.cari_id)
        self.depo.configure(values=("Tümü", *sec.get("depolar", [])))
        adlar = ["Tümü"]
        self._sube_idler = {"Tümü": None}
        for sube in sec.get("subeler", []):
            adlar.append(sube["ad"])
            self._sube_idler[sube["ad"]] = sube["id"]
        self.sube.configure(values=adlar)

    def _arama_gecikmeli(self, _event=None) -> None:
        if self._arama_isi is not None:
            try:
                self.after_cancel(self._arama_isi)
            except tk.TclError:
                pass
        self._arama_isi = self.after(280, self._aday_ara)

    def _aday_ara(self) -> None:
        self._arama_isi = None
        if not self.cari_id:
            return
        self._nesil += 1
        nesil = self._nesil
        cari_id = self.cari_id
        arama = self.arama.get()
        self.durum_lbl.configure(text="Ürünler aranıyor…")

        def _is():
            try:
                sonuc = CariUrunHareketService.urun_adaylari(cari_id, arama)
                hata = None
            except Exception as exc:  # noqa: BLE001
                sonuc, hata = [], exc
            self.after(0, lambda: self._aday_yaz(nesil, cari_id, sonuc, hata))

        threading.Thread(target=_is, daemon=True).start()

    def _aday_yaz(self, nesil, cari_id, sonuc, hata) -> None:
        if nesil != self._nesil or cari_id != self.cari_id or not self.winfo_exists():
            return
        if not self._baglam_ayni():
            return
        if hata is not None:
            self.durum_lbl.configure(text=str(hata))
            return
        self._adaylar = sonuc
        self.aday_liste.delete(0, "end")
        for aday in sonuc:
            self.aday_liste.insert(
                "end", f"{aday['stok_kodu']}  {aday['stok_adi']}  {aday.get('barkod') or ''}".strip()
            )
        if not sonuc:
            self._satirlar = []
            self._urun = None
            self._tabloyu_yaz()
            self.durum_lbl.configure(text=BOS_SONUC)
            self.ozet_lbl.configure(text="")
            return
        self.durum_lbl.configure(text=f"{len(sonuc)} ürün")
        self.aday_liste.selection_set(0)
        self._urun_secildi()

    def _secili_aday(self) -> dict | None:
        sec = self.aday_liste.curselection()
        if not sec:
            return None
        i = int(sec[0])
        if i < 0 or i >= len(self._adaylar):
            return None
        return self._adaylar[i]

    def _urun_secildi(self) -> None:
        self._hareketleri_yukle()

    def _tarih_temizle(self) -> None:
        self.tarih_bas.delete(0, "end")
        self.tarih_bit.delete(0, "end")
        self._hareketleri_yukle()

    def _filtre(self) -> dict:
        depo = self.depo.get()
        sube_ad = self.sube.get()
        return {
            "tur": self.tur.get() or "Tümü",
            "tarih_bas": _tarih_oku(self.tarih_bas.get()),
            "tarih_bit": _tarih_oku(self.tarih_bit.get()),
            "depo": None if depo in ("", "Tümü") else depo,
            "sube_id": self._sube_idler.get(sube_ad),
            "sube": None if sube_ad in ("", "Tümü") else sube_ad,
        }

    def _hareketleri_yukle(self) -> None:
        aday = self._secili_aday()
        if aday is None:
            return
        try:
            filtre = self._filtre()
        except ValueError as exc:
            messagebox.showinfo("Ürün Arama", str(exc), parent=self)
            return
        self._nesil += 1
        nesil = self._nesil
        cari_id = self.cari_id
        stok_id = int(aday["stok_id"])
        self.durum_lbl.configure(text="Hareketler yükleniyor…")

        def _is():
            try:
                sonuc = CariUrunHareketService.urun_hareketleri(
                    cari_id,
                    stok_id,
                    tur=filtre["tur"],
                    tarih_bas=filtre["tarih_bas"],
                    tarih_bit=filtre["tarih_bit"],
                    depo=filtre["depo"],
                    sube_id=filtre["sube_id"],
                )
                hata = None
            except Exception as exc:  # noqa: BLE001
                sonuc, hata = None, exc
            self.after(0, lambda: self._hareket_yaz(nesil, cari_id, stok_id, sonuc, hata))

        threading.Thread(target=_is, daemon=True).start()

    def _hareket_yaz(self, nesil, cari_id, stok_id, sonuc, hata) -> None:
        if nesil != self._nesil or cari_id != self.cari_id or not self.winfo_exists():
            return
        if not self._baglam_ayni():
            return
        aday = self._secili_aday()
        if aday is None or int(aday["stok_id"]) != int(stok_id):
            return
        if hata is not None:
            self.durum_lbl.configure(text=str(hata))
            return
        self._satirlar = list(sonuc.get("satirlar") or [])
        self._ozet = sonuc.get("ozet") or {}
        self._urun = sonuc.get("urun")
        self._tabloyu_yaz()
        if not self._satirlar:
            self.durum_lbl.configure(text=sonuc.get("bos_mesaj") or BOS_SONUC)
        else:
            self.durum_lbl.configure(text=f"{len(self._satirlar)} hareket")
        self.ozet_lbl.configure(text=self._ozet_metni())

    def _basliklari_yaz(self) -> None:
        treeview_basliklari_guncelle(
            self.tablo,
            KOLONLAR,
            BASLIKLAR,
            aktif_kolon=self._sira_kolon,
            azalan=self._sira_azalan,
            hizalar=HIZALAR,
            komut_fn=self._sirala,
            zaman_kolonlari=("tarih", "saat"),
        )

    def _sirala(self, kolon: str) -> None:
        self._sira_kolon, self._sira_azalan = islem_siralamasi_degistir(
            self._sira_kolon, self._sira_azalan, kolon
        )
        self._basliklari_yaz()
        self._tabloyu_yaz()

    def _sira_anahtar(self, satir: dict):
        kolon = self._sira_kolon
        if kolon == "tarih":
            return satir.get("tarih")
        if kolon == "belge":
            return dogal_belge_anahtar(satir.get("belge_no"))
        if kolon in SAYISAL:
            alan = {
                "miktar": "miktar",
                "fiyat": "birim_fiyat",
                "net_fiyat": "net_birim_fiyat",
                "iskonto": "iskonto_tutari",
                "kdv": "kdv_tutari",
                "tutar": "satir_tutari",
            }[kolon]
            return satir.get(alan)
        esleme = {
            "saat": "saat",
            "tur": "belge_turu",
            "kod": "urun_kodu",
            "barkod": "barkod",
            "urun": "urun_adi",
            "birim": "birim",
            "pb": "para_birimi",
            "durum": "durum",
            "depo": "depo",
            "sube": "sube",
            "kaynak": "kaynak_belge",
        }
        return satir.get(esleme.get(kolon, kolon)) or ""

    def _tabloyu_yaz(self) -> None:
        from database.islem_siralama import kayitlari_sirala, zaman_yonu
        from islem_liste_sira_ui import gorunum_al, gorunum_ver

        gorunum = gorunum_al(self.tablo)
        self.tablo.delete(*self.tablo.get_children())
        yon = zaman_yonu((self._sira_kolon, self._sira_azalan))
        sirali = kayitlari_sirala(self._satirlar, saat="saat", kimlik="belge_id", kaynak="belge_turu",
                                  alt_kimlik="satir_id", azalan=True if yon is None else yon)
        if yon is None:
            sirali = liste_sirala(
                sirali,
                anahtar_fn=self._sira_anahtar,
                azalan=self._sira_azalan,
                ikincil_fn=lambda s: (int(s.get("belge_id") or 0), int(s.get("satir_id") or 0)),
            )
        self._gorunen = sirali
        for i, satir in enumerate(sirali):
            etiket = "bekleyen" if not satir.get("toplama_dahil") else ("cift" if i % 2 else "tek")
            tarih = satir.get("tarih")
            self.tablo.insert(
                "",
                "end",
                iid=f"{satir['belge_turu']}:{satir['belge_id']}:{satir['satir_id']}",
                tags=(etiket,),
                values=(
                    tarih.strftime("%d.%m.%Y") if tarih else "",
                    satir.get("saat") or "",
                    satir.get("belge_turu") or "",
                    satir.get("belge_no") or "",
                    satir.get("urun_kodu") or "",
                    satir.get("barkod") or "",
                    satir.get("urun_adi") or "",
                    _sayi(satir.get("miktar"), 4).rstrip("0").rstrip(",") if satir.get("miktar") is not None else "",
                    satir.get("birim") or "",
                    _sayi(satir.get("birim_fiyat"), 4),
                    _sayi(satir.get("net_birim_fiyat"), 4),
                    _sayi(satir.get("iskonto_tutari")),
                    _sayi(satir.get("kdv_tutari")),
                    _sayi(satir.get("satir_tutari")),
                    satir.get("para_birimi") or "TRY",
                    satir.get("durum") or "",
                    satir.get("depo") or "",
                    satir.get("sube") or "",
                    satir.get("kaynak_belge") or "",
                ),
            )
        gorunum_ver(self.tablo, gorunum)

    def _miktar_metni(self, harita: dict) -> str:
        if not harita:
            return "—"
        return ", ".join(f"{_sayi(m, 4).rstrip('0').rstrip(',')} {b}".strip() for b, m in sorted(harita.items()))

    def _tutar_metni(self, harita: dict) -> str:
        if not harita:
            return "—"
        return ", ".join(f"{_sayi(t)} {pb}" for pb, t in sorted(harita.items()))

    def _ozet_metni(self) -> str:
        o = self._ozet or {}
        if not o:
            return ""
        parca = [
            f"Alış: {self._miktar_metni(o.get('alis', {}).get('miktar') or {})} · {self._tutar_metni(o.get('alis', {}).get('tutar') or {})}",
            f"Alış iade: {self._miktar_metni(o.get('alis_iade', {}).get('miktar') or {})} · {self._tutar_metni(o.get('alis_iade', {}).get('tutar') or {})}",
            f"Net alış: {self._miktar_metni(o.get('net_alis_miktar') or {})} · {self._tutar_metni(o.get('net_alis_tutar') or {})}",
            f"Satış: {self._miktar_metni(o.get('satis', {}).get('miktar') or {})} · {self._tutar_metni(o.get('satis', {}).get('tutar') or {})}",
            f"Satış iade: {self._miktar_metni(o.get('satis_iade', {}).get('miktar') or {})} · {self._tutar_metni(o.get('satis_iade', {}).get('tutar') or {})}",
            f"Net satış: {self._miktar_metni(o.get('net_satis_miktar') or {})} · {self._tutar_metni(o.get('net_satis_tutar') or {})}",
        ]
        if o.get("irsaliye_miktar"):
            parca.append(
                "Faturalanmamış irsaliye (fatura toplamına dahil değil): "
                + self._miktar_metni(o.get("irsaliye_miktar") or {})
            )
        if o.get("bekleyen_satir"):
            parca.append(f"Bekleyen satır: {o['bekleyen_satir']} (toplama dahil değil)")
        temel = []
        for ad, anahtar in (("Alış", "alis"), ("Satış", "satis"), ("Alış iade", "alis_iade"), ("Satış iade", "satis_iade")):
            t = (o.get(anahtar) or {}).get("temel")
            if t:
                temel.append(f"{ad} {_sayi(t, 4).rstrip('0').rstrip(',')}")
        if temel:
            parca.append("Karşılaştırılabilir temel miktar: " + " · ".join(temel))
        parca.append("Tutarlar KDV hariç, iskonto sonrası. Özet filtrenin tamamını kapsar.")
        return "\n".join(parca)

    def _secili_satir(self) -> dict | None:
        sec = self.tablo.selection()
        if not sec:
            return None
        iid = sec[0]
        for satir in getattr(self, "_gorunen", self._satirlar):
            if f"{satir['belge_turu']}:{satir['belge_id']}:{satir['satir_id']}" == iid:
                return satir
        return None

    def _evrak_ac(self) -> None:
        satir = self._secili_satir()
        if satir is None:
            messagebox.showinfo("Evrak Aç", "Açılacak hareket satırını seçin.", parent=self)
            return
        try:
            acildi = evrak_ac(self, satir, self.cari_id)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Evrak açılamadı", str(exc), parent=self)
            return
        if not acildi:
            messagebox.showinfo("Evrak Aç", "Belge açılamadı.", parent=self)
            return
        self._hareketleri_yukle()

    def _disari(self, bicim: str) -> None:
        if not self._satirlar:
            messagebox.showinfo("Dışa aktar", BOS_SONUC, parent=self)
            return
        try:
            filtre = self._filtre()
        except ValueError as exc:
            messagebox.showinfo("Dışa aktar", str(exc), parent=self)
            return
        paket = CariUrunHareketService.disa_aktarim_tablosu(
            self._baslik, self._urun, self._satirlar, self._ozet, {
                "tur": filtre["tur"],
                "tarih": (
                    "Tüm tarihler"
                    if not filtre["tarih_bas"] and not filtre["tarih_bit"]
                    else f"{filtre['tarih_bas'] or '—'} – {filtre['tarih_bit'] or '—'}"
                ),
                "depo": filtre["depo"] or "Tümü",
                "sube": filtre["sube"] or "Tümü",
            },
        )
        uzanti = ".xlsx" if bicim == "xlsx" else ".csv"
        yol = filedialog.asksaveasfilename(
            parent=self,
            title="Ürün hareketlerini aktar",
            defaultextension=uzanti,
            filetypes=[("Excel", "*.xlsx")] if bicim == "xlsx" else [("CSV", "*.csv")],
            initialfile=f"CariUrun_{(self._baslik.get('cari_kodu') or 'cari')}{uzanti}",
        )
        if not yol:
            return
        if bicim == "csv":
            self._csv_yaz(yol, paket)
        else:
            self._excel_yaz(yol, paket)

    def _ust_satirlar(self, paket: dict) -> list[list]:
        f = paket.get("filtre") or {}
        return [
            ["Cari", paket.get("cari") or ""],
            ["Ürün", paket.get("urun") or ""],
            ["Belge türü", f.get("tur") or "Tümü"],
            ["Tarih", f.get("tarih") or "Tüm tarihler"],
            ["Depo", f.get("depo") or "Tümü"],
            ["Şube", f.get("sube") or "Tümü"],
            ["Tutar", paket.get("tutar_notu") or ""],
            [],
        ]

    def _ozet_satirlari(self, paket: dict) -> list[list]:
        o = paket.get("ozet") or {}
        return [
            [],
            ["Özet", "Miktar", "Tutar"],
            ["Alış", self._miktar_metni((o.get("alis") or {}).get("miktar") or {}), self._tutar_metni((o.get("alis") or {}).get("tutar") or {})],
            ["Alış iade", self._miktar_metni((o.get("alis_iade") or {}).get("miktar") or {}), self._tutar_metni((o.get("alis_iade") or {}).get("tutar") or {})],
            ["Net alış", self._miktar_metni(o.get("net_alis_miktar") or {}), self._tutar_metni(o.get("net_alis_tutar") or {})],
            ["Satış", self._miktar_metni((o.get("satis") or {}).get("miktar") or {}), self._tutar_metni((o.get("satis") or {}).get("tutar") or {})],
            ["Satış iade", self._miktar_metni((o.get("satis_iade") or {}).get("miktar") or {}), self._tutar_metni((o.get("satis_iade") or {}).get("tutar") or {})],
            ["Net satış", self._miktar_metni(o.get("net_satis_miktar") or {}), self._tutar_metni(o.get("net_satis_tutar") or {})],
        ]

    def _csv_yaz(self, yol: str, paket: dict) -> None:
        with open(yol, "w", encoding="utf-8-sig", newline="") as f:
            yaz = csv.writer(f, delimiter=";")
            for satir in self._ust_satirlar(paket):
                yaz.writerow(satir)
            yaz.writerow(paket["kolonlar"])
            for satir in paket["satirlar"]:
                yaz.writerow(satir)
            for satir in self._ozet_satirlari(paket):
                yaz.writerow(satir)

    def _excel_yaz(self, yol: str, paket: dict) -> None:
        try:
            from openpyxl import Workbook
        except ImportError:
            messagebox.showerror("Excel", "openpyxl yüklü değil.", parent=self)
            return
        wb = Workbook()
        ws = wb.active
        ws.title = "Urun hareketleri"
        for satir in self._ust_satirlar(paket):
            ws.append(satir)
        ws.append(paket["kolonlar"])
        for satir in paket["satirlar"]:
            ws.append([float(x) if isinstance(x, Decimal) else x for x in satir])
        for satir in self._ozet_satirlari(paket):
            ws.append(satir)
        wb.save(yol)
