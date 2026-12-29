"""Kredi taksit masraf düzenleme ve bağlı ödeme düzeltme pencereleri."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from tkinter import messagebox, ttk
import tkinter as tk

from database import kredi_erisim_service as KE
from database.banka_kredi_service import ALAN_ETIKET, GIDER_ALANLARI, BankaKrediService
from database.kredi_taksit_masraf_service import (
    BIRLESIK_ETIKET,
    DURUM_BEKLIYOR,
    DURUM_KESIN,
    DURUM_TAHMINI,
    KrediTaksitMasrafService,
    satirlar_alan,
)
from kredi_erisim_ui import (
    alt_cubuk, durum_adi, kayit_sonrasi, odeme_ac, odeme_iptal_sor, para as _para,
    pencere_hazirla, tablo_yap, tarih as _tarih, tarih_oku, tutar_oku, ust_pencere,
)

TUR_SECENEKLERI = (
    ("FAIZ", "Faiz"),
    ("BSMV", "BSMV"),
    ("KKDF", "KKDF"),
    ("KOMISYON", "Komisyon"),
    ("SIGORTA", "Sigorta"),
    ("DOSYA", "Dosya masrafı"),
    ("DIGER", "Diğer masraf"),
    ("GECIKME", "Gecikme faizi"),
    ("BIRLESIK", BIRLESIK_ETIKET),
)
DURUM_SECENEKLERI = (
    (DURUM_TAHMINI, "Tahmini"),
    (DURUM_BEKLIYOR, "Tutar bekleniyor"),
    (DURUM_KESIN, "Kesin"),
)
TUR_ETIKET = dict(TUR_SECENEKLERI)
DURUM_ETIKET = dict(DURUM_SECENEKLERI)


def masraflari_duzenle_ac(parent, taksit_id, yenile_cb=None):
    parent = ust_pencere(parent)
    try:
        dlg = KrediTaksitMasrafDialog(parent, int(taksit_id), yenile_cb=yenile_cb)
    except Exception as hata:
        messagebox.showerror("Masraflar", str(hata), parent=parent)
        return None
    parent.wait_window(dlg)
    return getattr(dlg, "result", None)


def bagli_kredi_odeme_ac(parent, *, fis_id=None, gider_belge_no=None, odeme_belge_no=None, yenile_cb=None):
    parent = ust_pencere(parent)
    bilgi = KrediTaksitMasrafService.bagli_odeme(
        fis_id=fis_id, gider_belge_no=gider_belge_no, odeme_belge_no=odeme_belge_no
    )
    if not bilgi.get("baglanti"):
        messagebox.showinfo(
            "Bağlı kredi ödemesi",
            bilgi.get("mesaj") or "Bağlantı doğrulanamadı — kontrol gerekli",
            parent=parent,
        )
        return None
    try:
        b = KE.baglam_al(odeme_id=bilgi["odeme_id"], kredi_id=bilgi["kredi_id"],
                         taksit_id=bilgi["taksit_id"], gider_id=fis_id)
        dlg = KrediOdemeMasrafDuzeltDialog(parent, b, yenile_cb=yenile_cb)
    except Exception as hata:
        messagebox.showerror("Bağlı kredi ödemesi", str(hata), parent=parent)
        return None
    parent.wait_window(dlg)
    return getattr(dlg, "result", None)


class KrediTaksitMasrafDialog(tk.Toplevel):
    def __init__(self, parent, taksit_id, yenile_cb=None, *, baglam=None, secili_odeme=None, secili_gider=None):
        baglam = baglam or KE.baglam_al(taksit_id=int(taksit_id))
        ozet = KE.taksit_detay(baglam.taksit_id, baglam.kredi_id)
        super().__init__(parent)
        self.baglam = baglam
        self.taksit_id = baglam.taksit_id
        self.yenile_cb = yenile_cb
        self.result = None
        self.ozet = ozet
        self.yetki = KE.yetkiler()
        self._satirlar: list[dict] = [dict(s) for s in (ozet.get("satirlar") or [])]
        self._ilk = [dict(s) for s in self._satirlar]
        self.title("Masrafları Düzenle")
        pencere_hazirla(self, parent, 980, 640, min_g=760, min_y=480)
        self._kur()
        if secili_odeme or secili_gider:
            self.nb.select(self.gercek_f)
            for iid, (oid, gid) in self.gercek.items():
                if (secili_gider and gid == secili_gider) or (not secili_gider and oid == secili_odeme):
                    self.gercek_tablo.selection_set(iid)
                    self.gercek_tablo.see(iid)
                    break

    def _kur(self):
        o = self.ozet
        alt = alt_cubuk(self)
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right", padx=4)
        self.kaydet_btn = ttk.Button(alt, text="Planlanan Masrafı Kaydet", command=self._kaydet)
        self.kaydet_btn.pack(side="right", padx=4)
        self.plan_acik = bool(o["plan_duzenlenebilir"] and self.yetki["plan"])
        if not self.plan_acik:
            self.kaydet_btn.state(["disabled"])
            neden = "Masraf planını düzenleme yetkiniz yok." if not self.yetki["plan"] else (
                "Bu taksit veya kredi kapalı; plan değiştirilemez.")
            ttk.Label(alt, text=neden, foreground="#8a4b00").pack(side="left")

        ust = ttk.Frame(self, padding=(10, 8, 10, 4))
        ust.pack(fill="x")
        ttk.Label(
            ust,
            text=f"{o.get('kredi_adi')}  ·  Taksit {o.get('taksit_no')}  ·  Vade {_tarih(o.get('vade_tarihi'))}  ·  {o.get('para_birimi')}",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w")
        ozet = ttk.Frame(ust)
        ozet.pack(fill="x", pady=(4, 0))
        for i, (etiket, deger) in enumerate((
            ("Anapara", o.get("anapara")),
            ("Planlanan giderler", o.get("planlanan_gider")),
            ("Planlanan toplam", o.get("planlanan_toplam")),
            ("Gerçek ödenen", o.get("gercek_odenen")),
            ("Anapara kalanı", o.get("anapara_kalan")),
            (o.get("kalan_etiket") or "Kalan", o.get("guncel_kalan")),
        )):
            r, c = divmod(i, 3)
            ttk.Label(ozet, text=f"{etiket}:").grid(row=r, column=c * 2, sticky="w", padx=(0, 4))
            ttk.Label(ozet, text=_para(deger), font=("Segoe UI", 9, "bold")).grid(
                row=r, column=c * 2 + 1, sticky="w", padx=(0, 18))
        ttk.Label(ust, text=f"Durum: {durum_adi(o.get('durum_etiket'))}").pack(anchor="w", pady=(2, 0))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=10, pady=4)
        self.plan_f = ttk.Frame(self.nb, padding=8)
        self.gercek_f = ttk.Frame(self.nb, padding=8)
        self.nb.add(self.plan_f, text="Planlanan / Kalan Masraf")
        self.nb.add(self.gercek_f, text="Gerçekleşen Giderler")
        self._plan_kur()
        self._gercek_kur()
        self.nb.bind("<<NotebookTabChanged>>", lambda _e: self._sekme())

    def _sekme(self):
        plan = self.nb.index("current") == 0
        self.kaydet_btn.state(["!disabled"] if plan and self.plan_acik else ["disabled"])

    def _plan_kur(self):
        f = self.plan_f
        ttk.Label(
            f, text="Bu bölüm yalnız taksidin masraf planını değiştirir. Ödeme, banka çıkışı veya gider fişi oluşturmaz.",
            wraplength=900,
        ).pack(anchor="w", pady=(0, 4))
        form = ttk.Frame(f)
        form.pack(side="bottom", fill="x", pady=(6, 0))
        self.tur = ttk.Combobox(form, values=[e for _k, e in TUR_SECENEKLERI], state="readonly", width=24)
        self.tur.set("Faiz")
        self.aciklama = ttk.Entry(form, width=30)
        self.tutar = ttk.Entry(form, width=14, justify="right")
        self.durum = ttk.Combobox(form, values=[e for _k, e in DURUM_SECENEKLERI], state="readonly", width=16)
        self.durum.set("Tahmini")
        self.hesap = ttk.Entry(form, width=14)
        for i, (etiket, wdg) in enumerate((("Tür", self.tur), ("Açıklama", self.aciklama), ("Tutar", self.tutar),
                                           ("Durum", self.durum), ("Gider hesabı", self.hesap))):
            r, c = divmod(i, 3)
            ttk.Label(form, text=etiket).grid(row=r, column=c * 2, sticky="w", padx=(0, 4), pady=2)
            wdg.grid(row=r, column=c * 2 + 1, sticky="w", padx=(0, 10), pady=2)
        btn = ttk.Frame(form)
        btn.grid(row=2, column=0, columnspan=6, sticky="w", pady=(4, 0))
        for metin, komut in (("Seçili satırı güncelle", self._satir_guncelle), ("Yeni satır ekle", self._satir_ekle),
                             ("Satırı kaldır", self._satir_kaldir), ("Banka masraf almadı (kesin 0,00)", self._sifir_kesin)):
            b = ttk.Button(btn, text=metin, command=komut)
            b.pack(side="left", padx=(0, 4))
            if not self.plan_acik:
                b.state(["disabled"])
        self.plan_ozet = ttk.Label(f, text="", font=("Segoe UI", 9, "bold"))
        self.plan_ozet.pack(side="bottom", anchor="w", pady=(4, 0))
        self.tablo = tablo_yap(f, (
            ("tur", "Tür", 170, "w"), ("aciklama", "Açıklama", 260, "w"), ("tutar", "Tutar", 100, "e"),
            ("durum", "Durum", 130, "w"), ("hesap", "Gider hesabı", 110, "w"),
        ), yukseklik=6)
        self.tablo.bind("<<TreeviewSelect>>", lambda _e: self._secimi_forma())
        self._ciz()

    def _gercek_kur(self):
        f = self.gercek_f
        ttk.Label(
            f, text="Ödenmiş giderler bağlı ödeme kaydı üzerinden düzeltilir. Plan kaydı bu giderleri değiştirmez.",
            wraplength=900,
        ).pack(anchor="w", pady=(0, 4))
        btn = ttk.Frame(f)
        btn.pack(side="bottom", fill="x", pady=(6, 0))
        self.duzelt_btn = ttk.Button(btn, text="Seçili Gideri Bağlı Ödemede Düzelt", command=self._gercek_duzelt)
        self.duzelt_btn.pack(side="left", padx=(0, 4))
        self.ek_btn = ttk.Button(btn, text="Sonradan Kesilen Ek Masraf", command=self._ek_masraf)
        self.ek_btn.pack(side="left")
        if not (self.ozet["ek_masraf_olabilir"] and self.yetki["odeme"]):
            self.ek_btn.state(["disabled"])
        self.gercek_tablo = tablo_yap(f, (
            ("tarih", "Tarih", 85, "center"), ("odeme", "Ödeme", 130, "w"), ("fis", "Gider fişi", 140, "w"),
            ("tur", "Tür", 150, "w"), ("tutar", "Tutar", 100, "e"), ("hesap", "Hesap", 140, "w"),
            ("durum", "Durum", 110, "w"),
        ), yukseklik=8)
        self.gercek_tablo.bind("<Double-1>", lambda _e: self._gercek_duzelt())
        self.gercek_tablo.bind("<Return>", lambda _e: self._gercek_duzelt())
        self.gercek = {}
        for o in self.ozet["odemeler"]:
            if not o["gecerli"]:
                continue
            if o["giderler"]:
                for g in o["giderler"]:
                    iid = f"{o['odeme_id']}:{g['id']}"
                    self.gercek[iid] = (o["odeme_id"], g["id"])
                    self.gercek_tablo.insert("", "end", iid=iid, values=(
                        _tarih(o["tarih"]), o["belge_no"], g["belge_no"], g["tur"], _para(g["tutar"]), o["hesap"], g["durum"]))
            elif o["gider"] > 0:
                iid = f"{o['odeme_id']}:0"
                self.gercek[iid] = (o["odeme_id"], None)
                self.gercek_tablo.insert("", "end", iid=iid, values=(
                    _tarih(o["tarih"]), o["belge_no"], "Fiş yok", KE.dagilim_metni(o["dagilim"]),
                    _para(o["gider"]), o["hesap"], o["durum"]))
        if not self.gercek:
            self.duzelt_btn.state(["disabled"])
            ttk.Label(btn, text="Gerçekleşen gider yok.").pack(side="left", padx=8)

    def _plan_degisti(self) -> bool:
        return self._satirlar != self._ilk

    def _gecis_onayi(self) -> bool:
        return not self._plan_degisti() or messagebox.askyesno(
            "Masraf", "Kaydedilmemiş plan değişiklikleri bırakılsın mı?", parent=self)

    def _gercek_duzelt(self):
        sec = self.gercek_tablo.selection()
        if not sec:
            messagebox.showinfo("Gerçekleşen Giderler", "Düzeltilecek gideri listeden seçin.", parent=self)
            return None
        oid, gid = self.gercek[sec[0]]
        if not self._gecis_onayi():
            return None
        o = next(x for x in self.ozet["odemeler"] if x["odeme_id"] == oid)
        try:
            b = KE.baglam_al(odeme_id=oid, kredi_id=self.baglam.kredi_id, taksit_id=o["taksit_id"],
                             gider_id=gid, firma=self.baglam.firma)
            parent = ust_pencere(self.master)
            self.destroy()
            return odeme_ac(parent, b)
        except Exception as hata:
            messagebox.showerror("Gerçekleşen Giderler", str(hata), parent=self if self.winfo_exists() else None)
            return None

    def _ek_masraf(self):
        if not self._gecis_onayi():
            return None
        parent = ust_pencere(self.master)
        try:
            b = KE.baglam_yenile(self.baglam)
            self.destroy()
            return EkMasrafDialog(parent, b)
        except Exception as hata:
            messagebox.showerror("Ek Masraf", str(hata), parent=parent)
            return None

    def _ciz(self):
        self.tablo.delete(*self.tablo.get_children())
        for idx, s in enumerate(self._satirlar):
            if s.get("sil"):
                continue
            tutar = "—" if s.get("durum") == DURUM_BEKLIYOR and s.get("tutar") in (None, "") else _para(s.get("tutar"))
            self.tablo.insert("", "end", iid=str(idx), values=(
                TUR_ETIKET.get(s.get("tur"), s.get("tur")), s.get("aciklama") or "", tutar,
                DURUM_ETIKET.get(s.get("durum"), s.get("durum")), s.get("muhasebe_hesap_kodu") or ""))
        try:
            alanlar = satirlar_alan([s for s in self._satirlar if s.get("durum") != DURUM_BEKLIYOR])
            toplam = sum((Decimal(str(v)) for v in alanlar.values()), Decimal("0"))
            kalan = toplam - self.ozet["odenen_gider"]
            self.plan_ozet.configure(text=f"Planlanan gider: {_para(toplam)}   Gerçekleşen: "
                                          f"{_para(self.ozet['odenen_gider'])}   Kalan masraf: {_para(kalan)}")
        except ValueError as hata:
            self.plan_ozet.configure(text=str(hata))

    def _secimi_forma(self):
        sec = self.tablo.selection()
        if not sec:
            return
        s = self._satirlar[int(sec[0])]
        self.tur.set(TUR_ETIKET.get(s.get("tur"), "Diğer masraf"))
        self.aciklama.delete(0, "end")
        self.aciklama.insert(0, s.get("aciklama") or "")
        self.tutar.delete(0, "end")
        if s.get("tutar") is not None:
            self.tutar.insert(0, _para(s.get("tutar")))
        self.durum.set(DURUM_ETIKET.get(s.get("durum"), "Tahmini"))
        self.hesap.delete(0, "end")
        self.hesap.insert(0, s.get("muhasebe_hesap_kodu") or "")

    def _form_satiri(self):
        durum = next(k for k, a in DURUM_SECENEKLERI if a == self.durum.get())
        tur = next(k for k, a in TUR_SECENEKLERI if a == self.tur.get())
        metin = self.tutar.get().strip()
        tutar = None
        if durum != DURUM_BEKLIYOR or metin:
            if not metin:
                messagebox.showerror("Masraf", "Tutar girin; bilinmiyorsa “Tutar bekleniyor” seçin.", parent=self)
                return None
            try:
                tutar = tutar_oku(metin)
            except ValueError as hata:
                messagebox.showerror("Masraf", str(hata), parent=self)
                return None
        return {"tur": tur, "aciklama": self.aciklama.get().strip(), "tutar": tutar, "durum": durum,
                "para_birimi": self.ozet.get("para_birimi") or "TRY",
                "muhasebe_hesap_kodu": self.hesap.get().strip() or None}

    def _satir_guncelle(self):
        sec = self.tablo.selection()
        if not sec:
            messagebox.showinfo("Masraf", "Güncellenecek satırı seçin.", parent=self)
            return
        satir = self._form_satiri()
        if satir is None:
            return
        idx = int(sec[0])
        self._satirlar[idx] = {**self._satirlar[idx], **satir}
        self._ciz()

    def _satir_ekle(self):
        satir = self._form_satiri()
        if satir is None:
            return
        self._satirlar.append(satir)
        self._ciz()

    def _satir_kaldir(self):
        sec = self.tablo.selection()
        if not sec:
            return
        idx = int(sec[0])
        if self._satirlar[idx].get("odeme_id") or self._satirlar[idx].get("tahakkuk_fis_id"):
            messagebox.showinfo("Masraf", "Gider fişine bağlı satır kaldırılamaz.", parent=self)
            return
        self._satirlar[idx]["sil"] = True
        self._ciz()

    def _sifir_kesin(self):
        yeni = []
        for s in self._satirlar:
            if s.get("sil"):
                yeni.append(s)
                continue
            if s.get("tur") == "FAIZ":
                yeni.append(s)
                continue
            kopya = dict(s)
            kopya["tutar"] = Decimal("0.00")
            kopya["durum"] = DURUM_KESIN
            kopya["aciklama"] = kopya.get("aciklama") or "Banka masraf almadı"
            yeni.append(kopya)
        if not any(s.get("tur") != "FAIZ" and not s.get("sil") for s in yeni):
            yeni.append({"tur": "DIGER", "aciklama": "Banka masraf almadı", "tutar": Decimal("0.00"),
                         "durum": DURUM_KESIN, "para_birimi": self.ozet.get("para_birimi") or "TRY"})
        self._satirlar = yeni
        self._ciz()

    def _kaydet(self):
        if not self._plan_degisti():
            messagebox.showinfo("Masraf", "Plan değişikliği yok. Önce satırı ekleyin veya güncelleyin.", parent=self)
            return
        try:
            with KE.kayit_baglami(self.baglam):
                self.result = KrediTaksitMasrafService.plan_kaydet(
                    self.taksit_id, self._satirlar, beklenen_surum=self.baglam.taksit_surum)
        except Exception as hata:
            messagebox.showerror("Masraf", str(hata), parent=self)
            return
        kayit_sonrasi(self, self.baglam, mesaj="Masraf planı kaydedildi.", yenile_cb=self.yenile_cb)


class KrediOdemeMasrafDuzeltDialog(tk.Toplevel):
    """Mevcut kredi ödemesini görüntüler ve aynı kayıt üzerinde düzeltir."""

    def __init__(self, parent, baglam, yenile_cb=None):
        if isinstance(baglam, dict):
            baglam = KE.baglam_al(odeme_id=baglam["odeme_id"], kredi_id=baglam.get("kredi_id"),
                                  taksit_id=baglam.get("taksit_id"))
        KE.firma_kontrol(baglam)
        o = KE.odeme_detay(baglam.odeme_id, hareket_id=baglam.hareket_id)
        super().__init__(parent)
        self.baglam, self.o, self.yenile_cb, self.result = baglam, o, yenile_cb, None
        yetki = KE.yetkiler()
        self.tutar_acik = yetki["odeme"] and not o["duzeltme_engeli"]
        self.aciklama_acik = yetki["odeme"] and o["aciklama_duzenlenebilir"]
        self.title(f"Kredi Ödemesi — {o['belge_no']}")
        pencere_hazirla(self, parent, 900, 660, min_g=720, min_y=500)

        alt = alt_cubuk(self)
        ttk.Button(alt, text="Vazgeç" if self.aciklama_acik else "Kapat", command=self.destroy).pack(side="right", padx=4)
        self.kaydet_btn = ttk.Button(alt, text="Düzeltmeyi Kaydet", command=self._kaydet)
        self.kaydet_btn.pack(side="right", padx=4)
        if not self.aciklama_acik:
            self.kaydet_btn.state(["disabled"])
        self.iptal_btn = ttk.Button(alt, text="Ödemeyi İptal Et", command=self._iptal)
        self.iptal_btn.pack(side="left")
        if not (o["gecerli"] and yetki["iptal"]):
            self.iptal_btn.state(["disabled"])

        ust = ttk.Frame(self, padding=(12, 8))
        ust.pack(fill="x")
        taksit = f"{o['taksit_no']}. taksit" if o["taksit_no"] else "Takside bağlı değil"
        ttk.Label(ust, text=f"{o['kredi_adi']} ({o['kredi_belge_no']}) — {taksit}",
                  font=("Segoe UI", 11, "bold"), wraplength=860).pack(anchor="w")
        satir = [
            f"Belge: {o['belge_no']}   Durum: {o['durum']}   Tür: {o['tur']}",
            f"Ödeme tarihi: {_tarih(o['tarih'])}   Hesap: {o['hesap']}   Para birimi: {o['para_birimi']}"
            + (f"   Dekont: {o['dekont']}" if o["dekont"] else ""),
            f"Ödemenin Genel Toplamı: {_para(o['genel_toplam'])}   Bu Takside Uygulanan Pay: {_para(o['pay'])}",
            f"Anapara: {_para(o['anapara'])}   Gider: {_para(o['gider'])}",
        ]
        if o["paylasimli"]:
            satir.append("Paylar: " + "; ".join(
                f"{p['kredi_adi']} {p['taksit_no'] or '—'}. taksit {_para(p['pay'])}" for p in o["paylar"]))
        if o["karma"]:
            satir.append("Çıkış bacakları: " + "; ".join(
                f"#{b['hareket_id']} {b['hesap']} {_para(b['tutar'])}" for b in o["bacaklar"]))
        bc = o["secili_bacak"]
        if bc:
            satir.append(f"Seçili hareket #{bc['hareket_id']} ({bc['hesap']}, {bc['tur']}): {_para(bc['tutar'])}"
                         f"   Belge toplamı: {_para(o['genel_toplam'])}")
        if o["iptal_nedeni"]:
            satir.append(f"İptal nedeni: {o['iptal_nedeni']}")
        self.bilgi = ttk.Label(ust, text="\n".join(satir), justify="left", wraplength=860)
        self.bilgi.pack(anchor="w", pady=(4, 0))
        uyari = o["duzeltme_engeli"]
        if not uyari and not yetki["odeme"]:
            uyari = "Kredi ödemesini düzeltme yetkiniz yok; salt okunur."
        if not uyari and (o["paylasimli"] or o["karma"]):
            uyari = "Paylaşımlı veya çok bacaklı ödeme: yalnız aynı toplam içinde gider dağılımı değiştirilebilir."
        if uyari:
            ttk.Label(ust, text=uyari, foreground="#8a4b00", wraplength=860).pack(anchor="w", pady=(4, 0))

        form = ttk.LabelFrame(self, text="Gider dağılımı", padding=8)
        form.pack(fill="x", padx=12)
        self.alanlar = {}
        for i, alan in enumerate(GIDER_ALANLARI):
            r, c = divmod(i, 2)
            ttk.Label(form, text=ALAN_ETIKET[alan]).grid(row=r, column=c * 2, sticky="w", pady=2, padx=(0, 6))
            var = tk.StringVar(master=self, value=_para(o["dagilim"][alan]))
            e = ttk.Entry(form, textvariable=var, width=16, justify="right")
            e.grid(row=r, column=c * 2 + 1, sticky="w", padx=(0, 24))
            if not self.tutar_acik:
                e.state(["readonly"])
            var.trace_add("write", lambda *_a: self._toplam())
            self.alanlar[alan] = var
        self.toplam_lbl = ttk.Label(form, text="", font=("Segoe UI", 9, "bold"))
        self.toplam_lbl.grid(row=4, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Label(form, text="Açıklama").grid(row=5, column=0, sticky="w", pady=2)
        self.aciklama = ttk.Entry(form, width=80)
        self.aciklama.insert(0, o["aciklama"])
        self.aciklama.grid(row=5, column=1, columnspan=3, sticky="ew")
        if not self.aciklama_acik:
            self.aciklama.state(["readonly"])
        ttk.Label(form, text="Düzeltme gerekçesi").grid(row=6, column=0, sticky="w", pady=2)
        self.gerekce = ttk.Entry(form, width=80)
        self.gerekce.grid(row=6, column=1, columnspan=3, sticky="ew")
        if not self.tutar_acik:
            self.gerekce.state(["disabled"])
        ttk.Label(form, text="Anapara, ödeme tarihi ve hesap bu ekranda değişmez.").grid(
            row=7, column=0, columnspan=4, sticky="w")
        self._toplam()

        gf = ttk.LabelFrame(self, text="Bağlı gider fişleri", padding=6)
        gf.pack(fill="both", expand=True, padx=12, pady=6)
        self.gider_tablo = tablo_yap(gf, (
            ("belge", "Fiş", 140, "w"), ("tarih", "Tarih", 85, "center"), ("tur", "Tür", 140, "w"),
            ("tutar", "Tutar", 100, "e"), ("hesap", "Hesap", 90, "w"), ("durum", "Durum", 70, "w"),
        ), yukseklik=4)
        for g in o["giderler"]:
            self.gider_tablo.insert("", "end", iid=str(g["id"]), values=(
                g["belge_no"], _tarih(g["tarih"]), g["tur"], _para(g["tutar"]), g["hesap"], g["durum"]))
        if baglam.gider_id and self.gider_tablo.exists(str(baglam.gider_id)):
            self.gider_tablo.selection_set(str(baglam.gider_id))
            self.gider_tablo.see(str(baglam.gider_id))

    def _yeni(self):
        return {a: tutar_oku(v.get(), ALAN_ETIKET[a]) for a, v in self.alanlar.items()}

    def _toplam(self):
        try:
            gider = sum(self._yeni().values(), Decimal("0"))
            self.toplam_lbl.configure(text=f"Yeni gider: {_para(gider)}   Yeni toplam: {_para(self.o['anapara'] + gider)}")
        except ValueError as hata:
            self.toplam_lbl.configure(text=str(hata))

    def _kaydet(self):
        try:
            yeni = self._yeni()
            ayni = all(self.o["dagilim"][a] == yeni[a] for a in yeni)
            aciklama = self.aciklama.get().strip()
            aciklama_degisti = aciklama != (self.o["aciklama"] or "").strip()
            if ayni and not aciklama_degisti:
                messagebox.showinfo("Düzeltme", "Değişiklik yok.", parent=self)
                return
            yeni_toplam = self.o["anapara"] + sum(yeni.values(), Decimal("0"))
            if not ayni:
                if not self.gerekce.get().strip():
                    raise ValueError("Düzeltme gerekçesi zorunludur.")
                if yeni_toplam != self.o["pay"] and not messagebox.askyesno(
                    "Düzeltme",
                    f"Bu ödemenin banka/kasa çıkışı {_para(self.o['pay'])} yerine {_para(yeni_toplam)} olacak. "
                    "Onaylıyor musunuz?", parent=self,
                ):
                    return
            with KE.kayit_baglami(self.baglam):
                self.result = KrediTaksitMasrafService.odeme_duzelt(
                    self.baglam.odeme_id, yeni,
                    gerekce=self.gerekce.get().strip() if not ayni else "Açıklama",
                    beklenen_surum=self.baglam.odeme_surum,
                    gercek_cikan=None if ayni else yeni_toplam,
                    yalniz_aciklama=ayni,
                    yeni_aciklama=aciklama if aciklama_degisti else None,
                )
        except Exception as hata:
            messagebox.showerror("Düzeltme", str(hata), parent=self)
            return
        kayit_sonrasi(self, self.baglam, mesaj="Ödeme düzeltmesi kaydedildi.", yenile_cb=self.yenile_cb)

    def _iptal(self):
        if odeme_iptal_sor(self, self.baglam, self.o["belge_no"]):
            self.result = {"iptal": True}
            kayit_sonrasi(self, self.baglam, mesaj="Ödeme iptal edildi.", yenile_cb=self.yenile_cb)


class EkMasrafDialog(tk.Toplevel):
    def __init__(self, parent, baglam):
        d = KE.taksit_detay(baglam.taksit_id, baglam.kredi_id)
        super().__init__(parent)
        self.baglam, self.d, self.result = baglam, d, None
        self.tx = uuid.uuid4().hex
        self.title("Sonradan Kesilen Ek Masraf")
        pencere_hazirla(self, parent, 560, 360, min_g=480, min_y=320)
        alt = alt_cubuk(self)
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(alt, text="Ek Masrafı Kaydet", command=self._kaydet).pack(side="right", padx=4)
        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=f"{d['kredi_adi']} — {d['taksit_no']}. taksit", font=("Segoe UI", 10, "bold"),
                  wraplength=520).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(f, text="Kendi tarihinde ayrı bir gider ödemesi oluşur; anapara değişmez.",
                  wraplength=520).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.turler = [(k, a) for k, a in TUR_SECENEKLERI if k != "BIRLESIK"]
        self.tur = ttk.Combobox(f, values=[a for _k, a in self.turler], state="readonly", width=30)
        self.tur.set("Diğer masraf")
        self.tutar = ttk.Entry(f, width=16, justify="right")
        self.tarih = ttk.Entry(f, width=16)
        self.tarih.insert(0, date.today().strftime("%d.%m.%Y"))
        self.hesaplar = {s["etiket"]: s["id"] for s in BankaKrediService.odeme_hesap_secenekleri(taksit_id=baglam.taksit_id)}
        self.hesap = ttk.Combobox(f, values=list(self.hesaplar), state="readonly", width=44)
        if self.hesaplar:
            self.hesap.current(0)
        self.aciklama = ttk.Entry(f, width=46)
        for i, (e, w) in enumerate((("Tür", self.tur), ("Tutar", self.tutar), ("Kesinti tarihi", self.tarih),
                                    ("Hesap", self.hesap), ("Açıklama", self.aciklama)), start=2):
            ttk.Label(f, text=e).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 8))
            w.grid(row=i, column=1, sticky="w", pady=3)

    def _kaydet(self):
        try:
            tutar = tutar_oku(self.tutar.get(), "Ek masraf")
            if tutar <= 0:
                raise ValueError("Ek masraf tutarı girin.")
            hesap = self.hesaplar.get(self.hesap.get())
            if not hesap:
                raise ValueError("Hesap seçin.")
            tur = next(k for k, a in self.turler if a == self.tur.get())
            aciklama = self.aciklama.get().strip() or None
            with KE.kayit_baglami(self.baglam):
                self.result = KrediTaksitMasrafService.ek_masraf_tahsil(
                    self.baglam.taksit_id,
                    [{"tur": tur, "tutar": tutar, "durum": DURUM_KESIN, "aciklama": aciklama,
                      "para_birimi": self.d["para_birimi"]}],
                    odeme_tarihi=tarih_oku(self.tarih.get()), banka_hesap_id=hesap, transaction_id=self.tx,
                    gercek_cikan=tutar, beklenen_surum=self.baglam.taksit_surum, aciklama=aciklama,
                )
        except Exception as hata:
            messagebox.showerror("Ek Masraf", str(hata), parent=self)
            return
        kayit_sonrasi(self, self.baglam, odeme_id=self.result.get("odeme_id"), mesaj="Ek masraf kaydedildi.")
