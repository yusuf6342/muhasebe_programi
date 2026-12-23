"""Satıştan iade: kaynak ödeme detayı ve «Müşteriye İade Ödemesi» inceleme / onay penceresi."""

from __future__ import annotations

import logging
import tkinter as tk
import uuid
from datetime import date, datetime
from decimal import Decimal
from tkinter import messagebox, ttk
from typing import Any

import fatura_tema as ftema
from database.satis_odeme_kaynak_service import (
    FATURA_DUZEYI_NOTU, HAVALE, KART, NAKIT, PARA_YONTEMLERI, VIRMAN, YONTEM_ADI, hesap_yontemi,
)
from tutar_bicim import tr_tutar, tutar_alani, tutar_coz

_LOG = logging.getLogger(__name__)
SIFIR = Decimal("0")
_TAHSILAT_SEKLI = {NAKIT: "NAKİT / KASA", KART: "KREDİ KARTIYLA TAHSİLAT", HAVALE: "ALINAN HAVALE / EFT"}
BANKA_UYARISI = (
    "Bu kayıt yalnız programdaki kasa/banka/POS ve cari hareketini oluşturur. Karta iade veya havale "
    "bankada / POS cihazında ayrıca yapılmalıdır."
)


def _tl(deger) -> str:
    return tr_tutar(deger, birim="TL")


def _gun(deger) -> str:
    return deger.strftime("%d.%m.%Y") if isinstance(deger, date) else "—"


def odeme_ozet_satiri(ozet: dict[str, Any] | None) -> str:
    """Seçili satışın tek satırlık ödeme özeti."""
    if not ozet:
        return ""
    parcalar = [f"Ödeme: {ozet['metin']}"]
    if ozet["toplam"] is not None:
        parcalar.append(f"tahsil edilen {_tl(ozet['para_odenen'])}")
        parcalar.append(f"ödenmemiş {_tl(ozet['acik'])}")
    if ozet["para_iadesi"] > 0:
        parcalar.append(f"önceki para iadesi {_tl(ozet['para_iadesi'])}")
    if ozet["para_odenen"] > 0:
        parcalar.append(f"iade edilebilir para {_tl(ozet['kalan_para'])}")
    return " · ".join(parcalar)


def odeme_detay_metni(ozet: dict[str, Any]) -> str:
    s = [f"Satış: {ozet['fatura_no']} · {_gun(ozet['tarih'])}", f"Ödeme şekli: {ozet['metin']}", ""]
    if ozet["toplam"] is not None:
        s += [f"Fatura borcu        : {_tl(ozet['toplam'])}",
              f"Tahsil edilen para  : {_tl(ozet['para_odenen'])}",
              f"Ödenmemiş kısım     : {_tl(ozet['acik'])}"]
        if ozet["iade_mahsubu"] > 0:
            s.append(f"Kendi iadesiyle kapanan: {_tl(ozet['iade_mahsubu'])}")
        if ozet["bilinmeyen"] > 0:
            s.append(f"Kaynağı bilinmeyen  : {_tl(ozet['bilinmeyen'])}")
    s += [f"Önceki para iadeleri: {_tl(ozet['para_iadesi'])}",
          f"İade edilebilir para: {_tl(ozet['kalan_para'])}", "", "ÖDEMELER"]
    if not ozet["odemeler"]:
        s.append("  Bu satışa bağlı ödeme kaydı yok.")
    for o in ozet["odemeler"]:
        if o["tur"] == "PARA":
            for k in o["kanallar"]:
                sinir = "" if o["kesin"] else "en çok "
                s.append(f"  {YONTEM_ADI[k['yontem']]} · {k['hesap'] or 'hesap yok'} · {_gun(k['tarih'])}")
                s.append(f"      Belge/işlem: {k['referans']}")
                s.append(f"      Bu faturaya: {sinir}{_tl(k['tutar'])} · iade edilen {_tl(k['iade_edilen'])} · "
                         f"kalan {_tl(k['kalan'])}")
        else:
            ad = {"IADE_MAHSUBU": "İade mahsubu"}.get(o["tur"]) or YONTEM_ADI.get(o["tur"], o["tur"])
            s.append(f"  {ad} · {_gun(o['tarih'])} · {_tl(o['tutar'])}")
            s.append(f"      Belge: {o['belge_no'] or '—'}")
        if o["aciklama"]:
            s.append(f"      {o['aciklama']}")
    if ozet["onceki_iadeler"]:
        s += ["", "ÖNCEKİ PARA İADELERİ"]
        for i in ozet["onceki_iadeler"]:
            s.append(f"  {i['belge_no']} · {_gun(i['tarih'])} · {_tl(i['tutar'])} · "
                     f"{YONTEM_ADI.get(i['yontem'], '')} {i['hesap']}".rstrip())
    s += [""] + [f"• {n}" for n in ozet["notlar"]] + [f"• {FATURA_DUZEYI_NOTU}"]
    return "\n".join(s)


class OdemeDetayDialog(tk.Toplevel):
    """Salt okunur ödeme detayı."""

    def __init__(self, parent, ozet: dict[str, Any]):
        super().__init__(parent)
        self.title(f"Ödeme Detayı · {ozet['fatura_no']}")
        self.geometry("720x480")
        self.transient(parent)
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        ttk.Button(self, text="Kapat", command=self.destroy).pack(side="bottom", anchor="e", padx=12, pady=10)
        kaydir = ttk.Scrollbar(self, orient="vertical")
        kaydir.pack(side="right", fill="y")
        self.metin = tk.Text(self, wrap="word", font=("Consolas", 10), relief="flat", padx=12, pady=10,
                             yscrollcommand=kaydir.set)
        self.metin.pack(fill="both", expand=True)
        kaydir.configure(command=self.metin.yview)
        self.metin.insert("1.0", odeme_detay_metni(ozet))
        self.metin.configure(state="disabled")
        self.bind("<Escape>", lambda _e: self.destroy())


class IadeOdemeOnayDialog(tk.Toplevel):
    """Tek inceleme/onay ekranı. Kaydet'e basılmadan hiçbir hareket oluşmaz.

    result: kaydedilen ödeme satırları | "MAHSUP" (Fatura ile Kapat istendi) | None
    """

    def __init__(self, parent, iade_id: int, musteri: str = ""):
        super().__init__(parent)
        from database.satis_iade_odeme_service import iade_odeme_plani

        self.result = None
        self.iade_id = int(iade_id)
        self.islem_kimligi = str(uuid.uuid4())
        self.satirlar: list[dict[str, Any]] = []
        self._kaydediliyor = False
        self._hesaplar = self._hesaplari_oku()
        self.plan = iade_odeme_plani(self.iade_id)
        self.title(f"Müşteriye İade Ödemesi · {self.plan['iade_no']}")
        self.geometry("1040x640")
        self.minsize(860, 480)
        self.configure(bg=ftema.BEYAZ)
        self.transient(parent)
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        self._alt_kur()
        self._ust_kur(musteri)
        self._govde_kur()
        self._ozet_yenile()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()

    @staticmethod
    def _hesaplari_oku() -> dict[str, dict[str, int]]:
        from database.finans_service import FinansService

        return {
            y: {h.hesap_adi: int(h.id) for h in FinansService.tahsilat_hesaplari(sekil)
                if (h.para_birimi or "TRY").upper() == "TRY" and hesap_yontemi(h) == y}
            for y, sekil in _TAHSILAT_SEKLI.items()
        }

    def _etiket(self, ana, metin, *, renk=None, kalin=False, boy=10, **pack):
        lbl = tk.Label(ana, text=metin, bg=ftema.BEYAZ, fg=renk or ftema.LACIVERT, anchor="w", justify="left",
                       font=ftema.font(boy, "bold" if kalin else "normal", self), wraplength=960)
        lbl.pack(fill="x", **pack)
        return lbl

    def _ust_kur(self, musteri):
        p = self.plan
        ust = tk.Frame(self, bg=ftema.BEYAZ)
        ust.pack(fill="x", padx=14, pady=(10, 4))
        self._etiket(ust, f"{p['iade_no']} · {_gun(p['iade_tarihi'])}" + (f" · {musteri}" if musteri else ""),
                     kalin=True, boy=12)
        self._etiket(ust, f"İade tutarı {_tl(p['toplam'])} · borca sayılan / mahsup {_tl(p['mahsup'])} · "
                          f"önceki para iadesi {_tl(p['odenen'])} · ödenebilecek kalan {_tl(p['kalan'])}", kalin=True)
        for o in p["odemeler"]:
            self._etiket(ust, f"Önceki ödeme: {o['belge_no']} · {_gun(o['tarih'])} · {YONTEM_ADI[o['yontem']]} · "
                              f"{o['hesap']} · {_tl(o['tutar'])}"
                              + (f" · {o['banka_durumu']}" if o["banka_durumu"] else ""), renk="#444444", boy=9)
        for n in p["notlar"]:
            self._etiket(ust, f"• {n}", renk="#b45309", boy=9)

    def _govde_kur(self):
        dis = tk.Frame(self, bg=ftema.BEYAZ)
        dis.pack(fill="both", expand=True, padx=10, pady=4)
        tuval = tk.Canvas(dis, bg=ftema.BEYAZ, highlightthickness=0)
        kaydir = ttk.Scrollbar(dis, orient="vertical", command=tuval.yview)
        tuval.configure(yscrollcommand=kaydir.set)
        kaydir.pack(side="right", fill="y")
        tuval.pack(side="left", fill="both", expand=True)
        ic = tk.Frame(tuval, bg=ftema.BEYAZ)
        pid = tuval.create_window((0, 0), window=ic, anchor="nw")
        ic.bind("<Configure>", lambda _e: tuval.configure(scrollregion=tuval.bbox("all")))
        tuval.bind("<Configure>", lambda e: tuval.itemconfigure(pid, width=e.width))
        for k in self.plan["kaynaklar"]:
            self._kaynak_kur(ic, k)

    def _kaynak_kur(self, ana, k):
        ozet = k["ozet"]
        baslik = (f"Kaynak satış {k['fatura_no']} · {_gun(ozet['tarih'])} · Ödeme: {ozet['metin']}" if ozet
                  else "Satışa bağlanmamış iade satırları")
        kutu = tk.LabelFrame(ana, text=f" {baslik} ", bg=ftema.BEYAZ, fg=ftema.LACIVERT,
                             font=ftema.font(10, "bold", self), padx=8, pady=6)
        kutu.pack(fill="x", padx=4, pady=6)
        urunler = "; ".join(f"{s['urun_kodu']} {s['urun_adi']} × {s['miktar'].normalize():f} {s['birim'] or ''}"
                            for s in k["satirlar"])
        self._etiket(kutu, f"İade edilen: {urunler} = {_tl(k['tutar'])}", renk="#222222")
        if ozet:
            if ozet["toplam"] is not None:
                self._etiket(kutu, f"Satışta tahsil edilen {_tl(ozet['para_odenen'])} · ödenmemiş {_tl(ozet['acik'])} · "
                                   f"önceki para iadeleri {_tl(ozet['para_iadesi'])}", renk="#222222")
            self._etiket(kutu, f"Bu iadeden borca sayılan {_tl(k['borc_mahsubu'])} · "
                               f"para olarak ödenebilecek en çok {_tl(k['net'])}", renk="#222222")
        izgara = tk.Frame(kutu, bg=ftema.BEYAZ)
        if k["net"] > 0 and (any(kn["kalan"] > 0 for kn in k["kanallar"]) or k["elle_sinir"] > 0):
            izgara.pack(fill="x", pady=(4, 2))
            for c, b in enumerate(("Kaynak ödeme", "Kalan", "İade yöntemi", "Kasa / banka / POS hesabı", "Tutar (TL)")):
                tk.Label(izgara, text=b, bg=ftema.BEYAZ, fg="#555555", font=ftema.font(9, "bold", self),
                         anchor="w").grid(row=0, column=c, sticky="w", padx=4)
            izgara.columnconfigure(0, weight=1)
        for kn in k["kanallar"]:
            if k["net"] > 0 and kn["kalan"] > 0:
                self._odeme_satiri(izgara, k, kn)
        if k["net"] > 0 and k["elle_sinir"] > 0:
            self._odeme_satiri(izgara, k, None)
        for n in dict.fromkeys(k["notlar"]):
            self._etiket(kutu, f"• {n}", renk="#b45309", boy=9)

    def _odeme_satiri(self, izgara, k, kn):
        r = izgara.grid_size()[1]
        if kn is not None:
            metin = f"{YONTEM_ADI[kn['yontem']]} · {kn['hesap']}\n{kn['referans']}"
            kalan = min(kn["kalan"], kn["odeme_kalan"])
        else:
            metin, kalan = "Kaynak ödeme belirlenemedi — yöntemi siz seçin", k["elle_sinir"]
        tk.Label(izgara, text=metin, bg=ftema.BEYAZ, fg="#222222", anchor="w", justify="left", wraplength=360,
                 font=ftema.font(9, root=self)).grid(row=r, column=0, sticky="w", padx=4, pady=3)
        tk.Label(izgara, text=_tl(kalan), bg=ftema.BEYAZ, fg="#222222",
                 font=ftema.font(9, "bold", self)).grid(row=r, column=1, sticky="e", padx=4)
        yontem = ttk.Combobox(izgara, state="readonly", width=20, values=[YONTEM_ADI[y] for y in PARA_YONTEMLERI])
        hesap = ttk.Combobox(izgara, state="readonly", width=34)
        tutar = ttk.Entry(izgara, width=14)
        tutar_alani(tutar)
        yontem.grid(row=r, column=2, padx=4)
        hesap.grid(row=r, column=3, padx=4)
        tutar.grid(row=r, column=4, padx=4)
        fark = tk.Label(izgara, text="", bg=ftema.BEYAZ, fg="#b45309", anchor="w", font=ftema.font(9, "bold", self))
        satir = {"kaynak": k, "kanal": kn, "yontem": yontem, "hesap": hesap, "tutar": tutar, "fark": fark}
        self.satirlar.append(satir)

        def _yontem_degisti(_e=None):
            y = self._yontem_kodu(satir)
            hesap.configure(values=list(self._hesaplar.get(y, {})))
            asil = kn is not None and y == kn["yontem"] and kn["kullanilir"] and kn["hesap"] in self._hesaplar.get(y, {})
            hesap.set(kn["hesap"] if asil else "")
            self._ozet_yenile()

        if kn is not None:
            yontem.set(YONTEM_ADI[kn["yontem"]])
            if kn["oneri"] > 0:
                tutar.insert(0, tr_tutar(kn["oneri"]))
        _yontem_degisti()
        fark.grid(row=r + 1, column=2, columnspan=3, sticky="w", padx=4)
        yontem.bind("<<ComboboxSelected>>", _yontem_degisti)
        hesap.bind("<<ComboboxSelected>>", lambda _e: self._ozet_yenile())
        tutar.bind("<KeyRelease>", lambda _e: self._ozet_yenile(), add="+")

    def _alt_kur(self):
        alt = tk.Frame(self, bg=ftema.BEYAZ)
        alt.pack(side="bottom", fill="x", padx=14, pady=(4, 12))
        self.ozet_etiket = self._etiket(alt, "", kalin=True, boy=11)
        self._etiket(alt, BANKA_UYARISI, renk="#666666", boy=9)
        cubuk = tk.Frame(alt, bg=ftema.BEYAZ)
        cubuk.pack(fill="x", pady=(8, 0))
        tk.Label(cubuk, text="Tarih", bg=ftema.BEYAZ, fg=ftema.LACIVERT).pack(side="left")
        self.tarih = ttk.Entry(cubuk, width=11)
        from database.islem_saati import bugun_istanbul

        self.tarih.insert(0, _gun(bugun_istanbul()))
        self.tarih.pack(side="left", padx=(4, 10))
        tk.Label(cubuk, text="Açıklama", bg=ftema.BEYAZ, fg=ftema.LACIVERT).pack(side="left")
        self.aciklama = ttk.Entry(cubuk, width=30)
        self.aciklama.pack(side="left", padx=4)
        self.kaydet_btn = ftema.tk_buton(cubuk, "İade Ödemesini Kaydet", self.kaydet, rol="onay")
        self.kaydet_btn.pack(side="right")
        ftema.tk_buton(cubuk, "Vazgeç", self.destroy, rol="ikincil").pack(side="right", padx=6)
        # Fatura Virman ile kapanan satışta kasa/banka çıkışı yerine mevcut mahsup akışı
        if self.plan["kalan"] > 0 or any(
            k["ozet"] and VIRMAN in k["ozet"]["yontemler"] for k in self.plan["kaynaklar"]
        ):
            ftema.tk_buton(cubuk, "Fatura ile Kapat…", self._mahsup, rol="ikincil").pack(side="right")

    def _mahsup(self):
        self.result = "MAHSUP"
        self.destroy()

    @staticmethod
    def _yontem_kodu(satir) -> str | None:
        ad = satir["yontem"].get()
        return next((y for y in PARA_YONTEMLERI if YONTEM_ADI[y] == ad), None)

    def _ozet_yenile(self):
        toplamlar: dict[str, Decimal] = {}
        hatali = False
        for s in self.satirlar:
            kn, y = s["kanal"], self._yontem_kodu(s)
            fark = ""
            if kn is not None and (y != kn["yontem"] or (s["hesap"].get() and s["hesap"].get() != kn["hesap"])):
                fark = f"Fark: asıl ödeme {YONTEM_ADI[kn['yontem']]} / {kn['hesap']}"
            s["fark"].configure(text=fark)
            try:
                t = tutar_coz(s["tutar"].get()) if s["tutar"].get().strip() else SIFIR
            except (ValueError, ArithmeticError):
                hatali = True
                continue
            if t > 0:
                ad = YONTEM_ADI.get(y, "Yöntem seçilmedi")
                toplamlar[ad] = toplamlar.get(ad, SIFIR) + t
        toplam = sum(toplamlar.values(), SIFIR)
        kalan = self.plan["kalan"] - toplam
        metin = " + ".join(f"{a} {_tl(t)}" for a, t in toplamlar.items()) or "Ödeme dağıtılmadı"
        metin += f"   |   Toplam {_tl(toplam)}   |   Ödenmeyecek kalan {_tl(kalan)}"
        self.ozet_etiket.configure(text="Tutarlardan biri okunamıyor." if hatali else metin,
                                   fg="#c62828" if hatali or kalan < 0 else ftema.LACIVERT)
        self.kaydet_btn.configure(state="disabled" if hatali or toplam <= 0 or kalan < 0 else "normal")

    def kaydet(self):
        if self._kaydediliyor:
            return
        from database.satis_iade_odeme_service import iade_odeme_kaydet

        self._kaydediliyor = True
        self.kaydet_btn.configure(state="disabled")
        try:
            tarih = datetime.strptime(self.tarih.get().strip(), "%d.%m.%Y").date()
            kalemler = []
            for s in self.satirlar:
                t = tutar_coz(s["tutar"].get()) if s["tutar"].get().strip() else SIFIR
                if t <= 0:
                    continue
                y = self._yontem_kodu(s)
                if y is None:
                    raise ValueError("Tutar girilen satırda iade yöntemini seçin.")
                hesap_id = self._hesaplar.get(y, {}).get(s["hesap"].get())
                if hesap_id is None:
                    raise ValueError(f"{YONTEM_ADI[y]} iadesi için hesabı seçin.")
                kalemler.append({"fatura_id": s["kaynak"]["fatura_id"], "yontem": y, "hesap_id": hesap_id, "tutar": t,
                                 "kanal": s["kanal"]["anahtar"] if s["kanal"] else None})
            self.result = iade_odeme_kaydet(self.iade_id, kalemler, tarih=tarih, islem_kimligi=self.islem_kimligi,
                                            aciklama=self.aciklama.get().strip() or None)
        except ValueError as hata:
            metin = str(hata)
            if "time data" in metin or "unconverted" in metin:
                metin = "Tarih GG.AA.YYYY biçiminde olmalıdır."
            messagebox.showerror("İade ödemesi kaydedilmedi", metin, parent=self)
        except Exception:  # noqa: BLE001
            _LOG.exception("İade ödemesi kaydı")
            messagebox.showerror("İade ödemesi kaydedilmedi", "Kayıt tamamlanamadı; hiçbir hareket oluşmadı. "
                                                             "Yeniden deneyin.", parent=self)
        finally:
            self._kaydediliyor = False
        if self.result:
            self.destroy()
        else:
            self._ozet_yenile()
