"""Satış faturası satırı için lot seçimi ve lot dağılımı penceresi.

Pencere kayıt yazmaz; seçim yalnız form satırında tutulur ve fatura kaydıyla gönderilir.
"""

from __future__ import annotations

import logging
import tkinter as tk
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, ttk

from database import satis_lot_service as sls
from database.satis_lot_service import metin as _m

log = logging.getLogger(__name__)
SIFIR = Decimal("0")
ALANLAR = ("lot_satir_id", "lot_secim", "lot_tahsisleri", "lot_baglam", "lot_ozet",
           "lot_degisti", "lot_barkod_id")
SAYFA = 200


def _d(v) -> Decimal:
    try:
        s = str(v if v not in (None, "") else 0).strip()
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        d = Decimal(s)
        return d if d.is_finite() else SIFIR
    except InvalidOperation:
        return SIFIR


def _satis_mi(dialog) -> bool:
    return dialog.__class__.__name__ == "SatisFaturasiDialog"


def _uid(satir) -> str:
    if not satir.get("satir_uid"):
        satir["satir_uid"] = uuid.uuid4().hex
    return satir["satir_uid"]


def _bul(dialog, uid):
    for i, s in enumerate(dialog.satirlar):
        if s.get("satir_uid") == uid:
            return i, s
    return None, None


def _tarih(dialog):
    try:
        return datetime.strptime(dialog.girdiler["siparis_tarihi"].get(), "%d.%m.%Y").date()
    except (KeyError, ValueError, tk.TclError, AttributeError):
        return None


def _oturum():
    from database.session_manager import oturum

    return (sls.firma_kimligi(), getattr(oturum, "user_id", None))


def _konsinye(satir) -> Decimal:
    return sum((sls.q(_d(t.get("miktar"))) for t in satir.get("konsinye_tahsisleri") or ()), SIFIR)


def _hedef(satir, carpan) -> Decimal:
    return sls.q(sls.q(_d(satir.get("miktar"))) * _d(carpan)) - _konsinye(satir)


def _toplam(satir) -> Decimal:
    return sum((_d(t.get("miktar")) for t in satir.get("lot_tahsisleri") or ()), SIFIR)


def manuel_mi(satir) -> bool:
    return satir.get("lot_secim") == sls.MANUEL and bool(satir.get("lot_tahsisleri"))


def sorun(satir, depo=None) -> str:
    if not manuel_mi(satir):
        return ""
    b = satir.get("lot_baglam") or {}
    if b.get("kod") and b["kod"] != (satir.get("urun_kodu") or "").strip():
        return "Ürün değişti; lotu yeniden seçin."
    if b.get("birim") and not sls._birim_esit(b["birim"], satir.get("birim")):
        return "Birim değişti; lotu yeniden seçin."
    if depo is not None and b.get("depo") and b["depo"] != depo:
        return f"Lot {b['depo']} deposundan seçilmiş; {depo} deposu için yeniden seçin."
    if b.get("carpan"):
        hedef, top = _hedef(satir, b["carpan"]), _toplam(satir)
        if hedef != top:
            birim = b.get("temel_birim") or ""
            return (f"Lot dağılımı {_m(top)} {birim}, çıkacak miktar {_m(hedef)} {birim}. "
                    "Lot Seç ile dağılımı düzeltin.").replace("  ", " ")
    return ""


def hucre(satir, depo=None) -> str:
    if satir.get("hizmet_satiri") or satir.get("hizmet_id"):
        return "—"
    if not (satir.get("urun_kodu") or "").strip():
        return ""
    if satir.get("konsinye_teslim_satiri_id"):
        return "Konsinye"
    if manuel_mi(satir):
        ad = sls.etiket(satir["lot_tahsisleri"])
        return f"⚠ {ad}" if sorun(satir, depo) else ad
    ozet = satir.get("lot_ozet") or []
    if ozet and ozet[0].get("durum") == sls.UYGULANDI:
        return sls.etiket(ozet)
    cikis = str(satir.get("lot_cikisi") or "")
    if satir.get("irsaliye_satiri_id"):
        return "İrsaliye"
    if satir.get("lot_satir_id") and ":" in cikis:
        parca = [p.rsplit(":", 1)[0].strip() for p in cikis.split(",") if ":" in p]
        return parca[0] if len(parca) == 1 else sls.COKLU
    return "Otomatik"


# ------------------------------------------------------------------ form bağlantısı
def forma_yukle(satir_dict, satir, ozet, depo):
    if not getattr(satir, "id", None):
        return
    satir_dict["lot_satir_id"] = int(satir.id)
    _uid(satir_dict)
    if not ozet:
        return
    satir_dict["lot_ozet"] = [dict(t) for t in ozet]
    if ozet[0]["tur"] == sls.MANUEL:
        satir_dict["lot_secim"] = sls.MANUEL
        satir_dict["lot_tahsisleri"] = [dict(t) for t in ozet]
        satir_dict["lot_baglam"] = {"kod": (satir.urun_kodu or "").strip(), "birim": satir.birim,
                                    "depo": depo, "carpan": ozet[0]["carpan"]}


def kimlikleri_esle(dialog, fatura):
    """Kayıt sonrası form yeniden doldurulmadığında satır ve tahsis kimliklerini günceller."""
    kayitli = list(getattr(fatura, "satirlar", None) or [])
    if len(kayitli) != len(dialog.satirlar):
        return
    harita = sls.ozet_oku(fatura.id)
    for s, k in zip(dialog.satirlar, kayitli):
        if (s.get("urun_kodu") or "").strip() != (k.urun_kodu or "").strip():
            continue
        for a in ALANLAR:
            s.pop(a, None)
        forma_yukle(s, k, harita.get(int(k.id)), fatura.depo)


def kayit_verisi(dialog, veriler, satirlar):
    if not _satis_mi(dialog):
        for s in satirlar:
            for a in ALANLAR:
                s.pop(a, None)
        return
    veriler["_lot_istemci"] = True
    depo = veriler.get("depo") or ""
    for i, s in enumerate(satirlar):
        hata = sorun(s, depo)
        if hata:
            raise sls.LotHatasi(f"{i + 1}. satır ({s.get('urun_adi') or s.get('urun_kodu')}): {hata}", i)
        degisti = s.pop("lot_degisti", False)
        for a in ("lot_baglam", "lot_ozet", "lot_barkod_id"):
            s.pop(a, None)
        if degisti and s.get("lot_secim") == sls.MANUEL:
            s["lot_tahsisleri"] = [{"lot_id": t["lot_id"], "miktar": f"{sls.q(t['miktar'])}",
                                    "firma_id": t.get("firma_id")} for t in s["lot_tahsisleri"]]
            s["lot_no"] = ""
            s["lot_cikisi"] = ""
        elif degisti and s.get("lot_secim") == sls.OTO:
            s["lot_tahsisleri"] = []
            s["lot_temizle"] = True
            s["lot_no"] = ""
            s["lot_cikisi"] = ""
        else:
            s.pop("lot_secim", None)
            s.pop("lot_tahsisleri", None)


def kopyadan_temizle(satir):
    if satir.get("lot_secim") or satir.get("lot_ozet"):
        satir["lot_no"] = ""
        satir["lot_cikisi"] = ""
    for a in ALANLAR:
        satir.pop(a, None)
    if satir.get("satir_uid"):
        satir["satir_uid"] = uuid.uuid4().hex


def depo_degisti(dialog):
    if not _satis_mi(dialog):
        return
    depo = dialog._satis_stok_depo_adi()
    n = sum(1 for s in dialog.satirlar if manuel_mi(s) and (s.get("lot_baglam") or {}).get("depo") != depo)
    if n:
        messagebox.showwarning(
            "Lot Seçimi", f"{n} satırın lot seçimi önceki depoya ait. Kaydetmeden önce ⚠ işaretli "
            "satırlarda lotu yeniden seçin veya otomatik seçime dönün.", parent=dialog)


def barkod_lotu(dialog, kayit):
    if _satis_mi(dialog) and kayit.get("lot_barkod") and kayit.get("lot_id"):
        return int(kayit["lot_id"])
    return None


def barkod_bagla(dialog, satir, kayit):
    lid = barkod_lotu(dialog, kayit)
    if lid is None:
        return
    from konsinye_kaynak_ui import stok_kimligi

    kod = (satir.get("urun_kodu") or "").strip()
    _sid, temel, carpan = stok_kimligi(kod, satir.get("birim"))
    satir["lot_secim"] = sls.MANUEL
    satir["lot_degisti"] = True
    satir["lot_barkod_id"] = lid
    satir["lot_tahsisleri"] = [{"lot_id": lid, "lot_no": kayit.get("lot_no") or "",
                                "miktar": _hedef(satir, carpan), "firma_id": sls.firma_kimligi()}]
    satir["lot_baglam"] = {"kod": kod, "birim": satir.get("birim"), "depo": dialog._satis_stok_depo_adi(),
                           "carpan": str(carpan), "temel_birim": temel}


def barkod_hedefi(dialog, lid, satir):
    """Aynı lot barkoduyla eklenmiş ve elle değiştirilmemiş satır."""
    for i, s in enumerate(dialog.satirlar):
        if (s.get("lot_barkod_id") == lid and manuel_mi(s) and not sorun(s)
                and sls._birim_esit(s.get("birim"), satir.get("birim"))):
            return i
    return None


def barkod_artir(satir):
    if satir.get("lot_barkod_id") and manuel_mi(satir):
        t = dict(satir["lot_tahsisleri"][0])
        t["miktar"] = _hedef(satir, satir["lot_baglam"]["carpan"])
        satir["lot_tahsisleri"] = [t]


# ------------------------------------------------------------------ pencereler
def _pencere(w, gen, yuk):
    gen = min(gen, w.winfo_screenwidth() - 60)
    yuk = min(yuk, w.winfo_screenheight() - 100)
    x = max(0, (w.winfo_screenwidth() - gen) // 2)
    y = max(0, (w.winfo_screenheight() - yuk) // 3)
    w.geometry(f"{gen}x{yuk}+{x}+{y}")
    w.minsize(min(760, gen), min(380, yuk))


def _tablo(parent, maliyet, detay=False):
    kolonlar = [("lot_no", "Lot No", 190), ("tarih", "Giriş Tarihi", 85), ("kaynak", "Kaynak Belge", 110),
                ("sahip", "Sahip / Tedarikçi", 170)]
    if detay:
        kolonlar += [("depo", "Depo", 100), ("fiziksel", "Bugünkü Kalan", 100)]
    else:
        kolonlar += [("fiziksel", "Fiziksel", 75), ("kul", "Kullanılabilir", 95)]
    kolonlar += [("birim", "Birim", 60), ("ayrilan", "Ayrılan", 85)]
    if maliyet:
        kolonlar.append(("maliyet", "Birim Maliyet", 95))
    kolonlar.append(("not", "Durum", 120 if detay else 180))
    cer = ttk.Frame(parent)
    cer.pack(fill="both", expand=True, padx=10)
    t = ttk.Treeview(cer, columns=[k for k, _, _ in kolonlar], show="headings", selectmode="browse")
    for k, b, g in kolonlar:
        t.heading(k, text=b)
        t.column(k, width=g, minwidth=50, anchor="e" if k in ("fiziksel", "kul", "ayrilan", "maliyet") else "w")
    dikey = ttk.Scrollbar(cer, orient="vertical", command=t.yview)
    yatay = ttk.Scrollbar(cer, orient="horizontal", command=t.xview)
    t.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
    t.grid(row=0, column=0, sticky="nsew")
    dikey.grid(row=0, column=1, sticky="ns")
    yatay.grid(row=1, column=0, sticky="ew")
    cer.rowconfigure(0, weight=1)
    cer.columnconfigure(0, weight=1)
    t.tag_configure("secili", background="#DCFCE7")
    t.tag_configure("pasif", foreground="#6B7280")
    t.tag_configure("hata", foreground="#B91C1C")
    return t


def _degerler(t, lot, birim, ayrilan, not_=""):
    tarih = lot.get("giris_tarihi")
    sahip = " / ".join(x for x in (lot.get("sahip"), lot.get("tedarikci")) if x)
    d = {
        "lot_no": lot.get("lot_no"), "tarih": tarih.strftime("%d.%m.%Y") if tarih else "",
        "kaynak": lot.get("kaynak") or "—", "sahip": sahip, "depo": lot.get("depo") or "",
        "fiziksel": "—" if lot.get("fiziksel") is None else _m(lot["fiziksel"]),
        "kul": _m(lot.get("kullanilabilir")), "birim": birim,
        "ayrilan": _m(ayrilan) if ayrilan else "",
        "maliyet": "Bilinmiyor" if lot.get("maliyet") is None else f"{_d(lot['maliyet']):.2f}".replace(".", ","),
        "not": not_ or lot.get("neden") or "",
    }
    return [d[k] for k in t["columns"]]


class LotDetayDialog(tk.Toplevel):
    def __init__(self, parent, veri):
        super().__init__(parent)
        self.title("Lot Dağılımı")
        self.transient(parent)
        _pencere(self, 1100, 380)
        tur = {sls.MANUEL: "Manuel seçim", sls.OTO: "Otomatik seçim (FIFO)",
               sls.IRSALIYE: "İrsaliye çıkışı", "ESKI": "Eski kayıt"}.get(veri.get("tur"), "Lot kaydı yok")
        ust = ttk.Frame(self, padding=10)
        ust.pack(fill="x")
        ttk.Label(ust, text=f"{veri['kod']} — {veri['ad']}", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(ust, text=f"Depo: {veri['depo']}    Miktar: {_m(veri['miktar'])} {veri['birim']}    "
                            f"Seçim: {tur}").pack(anchor="w", pady=(4, 0))
        if veri.get("aciklama"):
            ttk.Label(ust, text=veri["aciklama"], wraplength=1000).pack(anchor="w", pady=(4, 0))
        alt = ttk.Frame(self, padding=10)
        alt.pack(side="bottom", fill="x")
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        uyari = ""
        if veri.get("belirsiz"):
            uyari = f"Kaynağı doğrulanamayan miktar: {_m(veri['belirsiz'])} {veri['temel_birim']}"
        elif not veri["lotlar"]:
            uyari = "Bu satıra bağlı doğrulanabilir lot hareketi bulunamadı."
        if uyari:
            ttk.Label(alt, text=uyari, foreground="#B45309").pack(side="left")
        self.tablo = _tablo(self, veri.get("maliyet_izinli"), detay=True)
        for lot in veri["lotlar"]:
            self.tablo.insert("", "end", values=_degerler(self.tablo, lot, veri["temel_birim"], lot["ayrilan"]))
        self.bind("<Escape>", lambda _e: self.destroy())


class LotSecDialog(tk.Toplevel):
    """result: ("MANUEL", liste, bilgi) | ("OTO", [], bilgi) | None."""

    def __init__(self, parent, *, kod, ad, birim, miktar, depo, tarih, konsinye=SIFIR, mevcut=(),
                 diger=None, carpan=None, barkod_lot=None, arka_plan=True, duzeltme=None):
        super().__init__(parent)
        self.title("Lot Seç")
        self.transient(parent)
        _pencere(self, 1240, 540)
        self.result = None
        self.kod, self.ad, self.birim, self.miktar = kod, ad, birim, _d(miktar)
        self.depo, self.tarih, self.konsinye = depo, tarih, konsinye
        self.diger, self.carpan, self.barkod_lot = diger or {}, carpan, barkod_lot
        self.arka_plan = arka_plan
        self.duzeltme = duzeltme
        self.oturum = _oturum()
        self.mevcut = {int(t["lot_id"]): t for t in mevcut or ()}
        self.secim = {lid: _d(t["miktar"]) for lid, t in self.mevcut.items()}
        self.bilgi = None
        self.lotlar: dict[int, dict] = {}
        self.hedef = SIFIR
        self.nesil = 0
        self.sinir = SAYFA
        self.tablo = None

        ust = ttk.Frame(self, padding=10)
        ust.pack(fill="x")
        ttk.Label(ust, text=f"{kod} — {ad}", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.bilgi_lbl = ttk.Label(ust, text=f"Depo: {depo}    Satır miktarı: {_m(self.miktar)} {birim}")
        self.bilgi_lbl.pack(anchor="w", pady=(4, 0))
        ara = ttk.Frame(self, padding=(10, 0, 10, 6))
        ara.pack(fill="x")
        ttk.Label(ara, text="Ara (lot no, kaynak belge, tedarikçi):").pack(side="left")
        self.arama = tk.StringVar()
        self.arama.trace_add("write", lambda *_: self._ara())
        e = ttk.Entry(ara, textvariable=self.arama, width=36)
        e.pack(side="left", padx=6)
        ttk.Button(ara, text="Yenile", command=self.yukle).pack(side="left")
        self.devam_btn = ttk.Button(ara, text="Daha Fazla Göster", command=self._devam)

        alt = ttk.Frame(self, padding=10)
        alt.pack(side="bottom", fill="x")
        ttk.Button(alt, text="Otomatik Seçime Dön (FIFO)", command=self.otomatik).pack(side="left")
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right", padx=(6, 0))
        self.uygula_btn = ttk.Button(alt, text="Uygula", command=self.uygula)
        self.uygula_btn.pack(side="right")
        self.ozet_lbl = ttk.Label(self, text="", padding=(10, 4), wraplength=1100)
        self.ozet_lbl.pack(side="bottom", fill="x")
        giris = ttk.Frame(self, padding=(10, 8, 10, 0))
        giris.pack(side="bottom", fill="x")
        self.giris_lbl = ttk.Label(giris, text="Seçili lottan ayrılacak:")
        self.giris_lbl.pack(side="left")
        self.girdi = tk.StringVar()
        self.girdi_e = ttk.Entry(giris, textvariable=self.girdi, width=14, justify="right")
        self.girdi_e.pack(side="left", padx=6)
        self.girdi_e.bind("<Return>", lambda _e: self.ayir())
        self.girdi_e.bind("<KP_Enter>", lambda _e: self.ayir())
        ttk.Button(giris, text="Ayır", command=self.ayir).pack(side="left")
        ttk.Button(giris, text="Kalanı Bu Lottan Al", command=self.kalani_al).pack(side="left", padx=6)
        ttk.Button(giris, text="Bu Lotu Çıkar", command=self.cikar).pack(side="left")
        ttk.Label(giris, text="Çift tık: kalanı bu lottan al", foreground="#475569").pack(side="left", padx=10)
        self.govde = ttk.Frame(self)
        self.govde.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda _e: self.destroy())
        e.focus_set()
        self.yukle()

    # -- yükleme
    def yukle(self):
        self.nesil += 1
        nesil = self.nesil
        self.bilgi = None
        self.lotlar = {}
        if self.tablo is not None:
            self.tablo.delete(*self.tablo.get_children())
        self.uygula_btn.configure(state="disabled")
        self.ozet_lbl.configure(text="Lotlar yükleniyor…", foreground="#334155")
        args = (self.kod, self.birim, self.depo, self.tarih)
        kw = {"secili": list(self.secim), "carpan": self.carpan}
        if self.duzeltme:
            kw["duzeltme"] = self.duzeltme

        def is_():
            return sls.secenekler(*args, **kw)

        def tamam(v):
            if self._gecerli(nesil):
                self._geldi(v)

        def hata(exc):
            if self._gecerli(nesil):
                self.ozet_lbl.configure(
                    text=f"Lot listesi alınamadı: {exc}\nÖnceki seçiminiz korundu. Yenile ile tekrar deneyin.",
                    foreground="#B91C1C")

        if self.arka_plan:
            from ui_bg import arka_planda

            arka_planda(self, is_, tamam, hata)
        else:
            try:
                v = is_()
            except Exception as exc:  # noqa: BLE001
                hata(exc)
            else:
                tamam(v)

    def _gecerli(self, nesil):
        try:
            if not self.winfo_exists() or nesil != self.nesil:
                return False
        except tk.TclError:
            return False
        if _oturum() != self.oturum:
            self.bilgi = None
            self.ozet_lbl.configure(text="Firma veya kullanıcı değişti. Pencereyi kapatıp yeniden açın.",
                                    foreground="#B91C1C")
            return False
        return True

    def _geldi(self, v):
        self.bilgi = v
        self.hedef = sls.q(sls.q(self.miktar) * v["carpan"]) - self.konsinye
        self.lotlar = {}
        for lot in v["lotlar"]:
            lot = dict(lot)
            diger = self.diger.get(lot["lot_id"], SIFIR)
            if diger:
                lot["kullanilabilir"] = max(SIFIR, lot["kullanilabilir"] - diger)
                lot["neden"] = f"Diğer satırlarda {_m(diger)} ayrıldı"
            elif lot.get("uyumsuz") and not lot.get("neden"):
                lot["neden"] = f"Hareket toplamı farklı: {_m(lot['hareket_bakiyesi'])}"
            self.lotlar[lot["lot_id"]] = lot
        for lid in self.secim:
            if lid not in self.lotlar:
                self.lotlar[lid] = {"lot_id": lid, "lot_no": (self.mevcut.get(lid) or {}).get("lot_no", "?"),
                                    "fiziksel": None, "kullanilabilir": SIFIR, "maliyet": None,
                                    "neden": "Bu depoda bulunamadı"}
        tb = v["temel_birim"]
        s = f"Depo: {v['depo']}    Satır miktarı: {_m(self.miktar)} {self.birim}"
        if not sls._birim_esit(self.birim, tb):
            s += f" = {_m(sls.q(self.miktar * v['carpan']))} {tb}"
        if self.konsinye:
            s += f"    Konsinye: {_m(self.konsinye)} {tb}"
        s += f"    Lottan çıkacak: {_m(self.hedef)} {tb}"
        if self.tarih:
            s += f"    Tarih: {self.tarih:%d.%m.%Y}"
        self.bilgi_lbl.configure(text=s)
        self.giris_lbl.configure(text=f"Seçili lottan ayrılacak ({tb}):")
        if self.tablo is not None:
            self.tablo.master.destroy()
        self.tablo = _tablo(self.govde, v["maliyet_izinli"])
        self.tablo.bind("<<TreeviewSelect>>", self._secildi)
        self.tablo.bind("<Double-1>", lambda _e: self.kalani_al())
        self.tablo.bind("<space>", lambda _e: self.kalani_al())
        self.uygula_btn.configure(state="normal")
        self._ciz()

    # -- liste
    def _ara(self):
        self.sinir = SAYFA
        self._ciz()

    def _devam(self):
        self.sinir += SAYFA
        self._ciz()

    def _ciz(self):
        if self.bilgi is None or self.tablo is None:
            return
        onceki = self._aktif()
        self.tablo.delete(*self.tablo.get_children())
        aranan = self.arama.get().strip().casefold()
        uygun = [l for l in self.lotlar.values() if not aranan or aranan in " ".join(
            str(l.get(k) or "") for k in ("lot_no", "kaynak", "tedarikci", "sahip")).casefold()]
        goster = uygun[:self.sinir] + [l for l in uygun[self.sinir:] if l["lot_id"] in self.secim]
        for lot in goster:
            lid = lot["lot_id"]
            a = self.secim.get(lid, SIFIR)
            not_ = lot.get("neden") or ""
            etiket = ()
            if a > lot["kullanilabilir"]:
                etiket, not_ = ("hata",), "Yetersiz: " + (not_ or "lot bakiyesi azaldı")
            elif a:
                etiket = ("secili",)
            elif lot["kullanilabilir"] <= 0:
                etiket = ("pasif",)
            self.tablo.insert("", "end", iid=str(lid), tags=etiket,
                              values=_degerler(self.tablo, lot, self.bilgi["temel_birim"], a, not_))
        if len(uygun) > self.sinir:
            self.devam_btn.configure(text=f"Daha Fazla Göster ({self.sinir}/{len(uygun)})")
            self.devam_btn.pack(side="left", padx=6)
        else:
            self.devam_btn.pack_forget()
        if onceki is not None and self.tablo.exists(str(onceki)):
            self.tablo.selection_set(str(onceki))
        self._ozet(bool(uygun))

    def _aktif(self):
        if self.tablo is None:
            return None
        s = self.tablo.selection()
        return int(s[0]) if s else None

    def _secildi(self, _e=None):
        lid = self._aktif()
        if lid is None:
            return
        a = self.secim.get(lid) or self._oneri(lid)
        self.girdi.set(_m(a) if a > 0 else "")

    def _ayrilan(self):
        return sum(self.secim.values(), SIFIR)

    def _oneri(self, lid):
        kalan = self.hedef - self._ayrilan()
        return max(SIFIR, min(kalan, self.lotlar[lid]["kullanilabilir"]))

    def _hata(self, mesaj):
        self.ozet_lbl.configure(text=mesaj, foreground="#B91C1C")

    def _ozet(self, sonuc_var=True):
        tb = self.bilgi["temel_birim"]
        if not any(l["kullanilabilir"] > 0 for l in self.lotlar.values()) and not self.secim:
            self.ozet_lbl.configure(
                text=f"{self.depo} deposunda bu ürün ve tarih için uygun lot yok.", foreground="#B45309")
            return
        if not sonuc_var:
            self.ozet_lbl.configure(text="Aramaya uyan lot yok.", foreground="#B45309")
            return
        top = self._ayrilan()
        dagilim = ", ".join(f"{self.lotlar[l]['lot_no']}: {_m(m)}" for l, m in self.secim.items())
        s = f"Ayrılan: {_m(top)} / {_m(self.hedef)} {tb}    Kalan: {_m(self.hedef - top)} {tb}"
        if dagilim:
            s += f"    ({dagilim})"
        else:
            s += "    Bir lot seçip Uygula'ya basın veya miktarı birden fazla lota dağıtın."
        self.ozet_lbl.configure(text=s, foreground="#166534" if top == self.hedef else "#334155")

    def _kontrol(self):
        if self.bilgi is None:
            return None
        lid = self._aktif()
        if lid is None:
            self._hata("Önce listeden bir lot seçin.")
        return lid

    def _ata(self, lid, m):
        lot = self.lotlar[lid]
        if m > lot["kullanilabilir"]:
            self._hata(f"{lot['lot_no']} lotunda kullanılabilir miktar {_m(lot['kullanilabilir'])} "
                       f"{self.bilgi['temel_birim']}. Kalanı başka lottan ayırın.")
            return False
        if self._ayrilan() - self.secim.get(lid, SIFIR) + m > self.hedef:
            self._hata(f"Toplam dağılım {_m(self.hedef)} {self.bilgi['temel_birim']} miktarını aşamaz.")
            return False
        self.secim[lid] = m
        self._ciz()
        return True

    def ayir(self):
        lid = self._kontrol()
        if lid is None:
            return False
        try:
            return self._ata(lid, sls.miktar_coz(self.girdi.get()))
        except ValueError as exc:
            self._hata(str(exc))
            return False

    def kalani_al(self):
        lid = self._kontrol()
        if lid is None:
            return
        ek = self.hedef - self._ayrilan()
        mevcut = self.secim.get(lid, SIFIR)
        yeni = min(mevcut + ek, self.lotlar[lid]["kullanilabilir"])
        if yeni <= mevcut:
            self._hata("Dağıtılacak kalan miktar yok." if ek <= 0 else "Bu lotta kullanılabilir miktar yok.")
            return
        self._ata(lid, yeni)

    def cikar(self):
        lid = self._kontrol()
        if lid is not None:
            self.secim.pop(lid, None)
            self._ciz()

    def uygula(self):
        if self.bilgi is None or not self._gecerli(self.nesil):
            return
        tb = self.bilgi["temel_birim"]
        lid = self._aktif()
        if not self.secim:
            if lid is None:
                self._hata("Listeden bir lot seçin veya Otomatik Seçime Dön'ü kullanın.")
                return
            try:
                girilen = sls.miktar_coz(self.girdi.get()) if self.girdi.get().strip() else self.hedef
            except ValueError as exc:
                self._hata(str(exc))
                return
            if not self._ata(lid, girilen):
                return
        elif lid is not None and self.girdi.get().strip():
            beklenen = self.secim.get(lid) or self._oneri(lid)
            if _d(self.girdi.get()) != beklenen and not self.ayir():
                return
        for l, m in self.secim.items():
            lot = self.lotlar[l]
            if m > lot["kullanilabilir"]:
                self._hata(f"{lot['lot_no']} lotunda artık {_m(lot['kullanilabilir'])} {tb} var. "
                           "Miktarı düzeltin veya bu lotu çıkarın.")
                return
        if self._ayrilan() != self.hedef:
            self._hata(f"Dağılım tamamlanmadı: {_m(self._ayrilan())} / {_m(self.hedef)} {tb}. "
                       f"Kalan {_m(self.hedef - self._ayrilan())} {tb} için lot ekleyin.")
            return
        if self.barkod_lot and set(self.secim) != {self.barkod_lot}:
            if not messagebox.askyesno(
                    "Lot Seç", "Seçiminiz okutulan lot barkodundan farklı. Yeni seçim kullanılsın mı?",
                    parent=self):
                return
        liste = [{"lot_id": l, "lot_no": self.lotlar[l]["lot_no"], "miktar": m,
                  "firma_id": self.bilgi["firma_id"]} for l, m in self.secim.items()]
        self.result = (sls.MANUEL, liste, self.bilgi)
        self.destroy()

    def otomatik(self):
        self.result = (sls.OTO, [], self.bilgi)
        self.destroy()


def _bekle(parent, dlg):
    from fatura_no_ui import _modal

    _modal(parent, dlg)


def _baglam(dialog, s):
    return ((s.get("urun_kodu") or "").strip(), s.get("birim") or "Adet", _d(s.get("miktar")),
            dialog._satis_stok_depo_adi(), _tarih(dialog), _konsinye(s),
            getattr(getattr(dialog, "fatura", None), "id", None), _oturum())


def lot_sec(dialog, idx=None):
    if not _satis_mi(dialog):
        return
    try:
        dialog._satir_editorlerini_uygula()
    except ValueError as exc:
        messagebox.showwarning("Lot Seç", str(exc), parent=dialog)
        return
    if idx is None:
        from fatura_satir_araclar import _secili_indeksler

        idxs = _secili_indeksler(dialog)
        if len(idxs) > 1:
            messagebox.showinfo("Lot Seç", "Lot seçimi için tek bir satır seçin.", parent=dialog)
            return
        idx = idxs[0] if idxs else None
    if idx is None or not (0 <= idx < len(dialog.satirlar)):
        messagebox.showinfo("Lot Seç", "Önce tablodan bir ürün satırı seçin.", parent=dialog)
        return
    s = dialog.satirlar[idx]
    kod = (s.get("urun_kodu") or "").strip()
    if s.get("hizmet_satiri") or s.get("hizmet_id"):
        messagebox.showinfo("Lot Seç", "Hizmet satırında stok çıkışı olmadığı için lot seçilmez.", parent=dialog)
        return
    if not kod or s.get("cozulmemis"):
        messagebox.showinfo("Lot Seç", "Bu satırda ürün belirlenmemiş. Önce ürünü seçin.", parent=dialog)
        return
    if s.get("konsinye_teslim_satiri_id"):
        messagebox.showinfo("Lot Seç", "Bu satırın stoğu konsinye belgesiyle çıkmıştır; lot oradan gelir.",
                            parent=dialog)
        return
    fid = getattr(getattr(dialog, "fatura", None), "id", None)
    kilitli = getattr(dialog, "_fatura_kilitli", False) or dialog._belge_kilitli_mi()
    try:
        if kilitli:
            if not (fid and s.get("lot_satir_id")):
                messagebox.showinfo("Lot Seç", "Bu fatura düzenlemeye kapalı.", parent=dialog)
                return
            _bekle(dialog, LotDetayDialog(dialog, sls.ayrinti(fid, s["lot_satir_id"])))
            return
        if _d(s.get("miktar")) <= 0:
            messagebox.showinfo("Lot Seç", "Önce sıfırdan büyük bir miktar girin.", parent=dialog)
            return
        if s.get("irsaliye_satiri_id"):
            veri = sls.irsaliye_onizleme(s["irsaliye_satiri_id"], kod, _d(s.get("miktar")),
                                         s.get("birim") or "Adet", fid)
            if veri is not None:
                _bekle(dialog, LotDetayDialog(dialog, veri))
                return
    except Exception as exc:  # noqa: BLE001
        log.exception("Lot ayrıntısı alınamadı")
        messagebox.showerror("Lot Dağılımı", f"Lot bilgisi alınamadı:\n{exc}", parent=dialog)
        return

    depo = dialog._satis_stok_depo_adi()
    if not depo:
        messagebox.showinfo("Lot Seç", "Önce faturanın deposunu seçin.", parent=dialog)
        return
    uid = _uid(s)
    baglam = _baglam(dialog, s)
    diger: dict[int, Decimal] = {}
    for x in dialog.satirlar:
        if x is not s and manuel_mi(x):
            if getattr(dialog, "_duzeltme_id", None) and x.get("lot_satir_id") and not x.get("lot_degisti"):
                continue  # kayıtlı çıkış lot kalanından zaten düşülmüş
            for t in x["lot_tahsisleri"]:
                diger[int(t["lot_id"])] = diger.get(int(t["lot_id"]), SIFIR) + _d(t["miktar"])
    b = s.get("lot_baglam") or {}
    ayni_urun = b.get("kod") == kod
    ayni_birim = ayni_urun and sls._birim_esit(b.get("birim"), s.get("birim"))
    kayitli = any(t.get("tahsis_id") for t in s.get("lot_ozet") or () if t.get("tur") == sls.MANUEL)
    carpan = b.get("carpan") if (ayni_birim and kayitli) else None
    mevcut = s.get("lot_tahsisleri") if (manuel_mi(s) and ayni_urun and b.get("depo") == depo) else ()
    dlg = LotSecDialog(dialog, kod=kod, ad=s.get("urun_adi") or kod, birim=s.get("birim") or "Adet",
                       miktar=s.get("miktar"), depo=depo, tarih=_tarih(dialog), konsinye=_konsinye(s),
                       mevcut=mevcut, diger=diger, carpan=carpan, barkod_lot=s.get("lot_barkod_id"),
                       duzeltme=(fid, s["lot_satir_id"]) if getattr(dialog, "_duzeltme_id", None)
                       and fid and s.get("lot_satir_id") else None)
    _bekle(dialog, dlg)
    if dlg.result is None:
        return
    uygula_sonuc(dialog, uid, baglam, dlg.result)


def uygula_sonuc(dialog, uid, baglam, sonuc) -> bool:
    idx, s = _bul(dialog, uid)
    if s is None or _baglam(dialog, s) != baglam or getattr(dialog, "_fatura_kilitli", False):
        messagebox.showwarning("Lot Seç", "Satır veya fatura bilgisi değişti; lot seçimi uygulanmadı. "
                                          "Lot Seç'i yeniden açın.", parent=dialog)
        return False
    mod, liste, bilgi = sonuc
    s["lot_secim"] = mod
    s["lot_tahsisleri"] = liste
    s["lot_degisti"] = True
    s["lot_no"] = sls.etiket(liste)
    s["lot_cikisi"] = ""
    s.pop("lot_barkod_id", None)
    if mod == sls.MANUEL:
        s["lot_baglam"] = {"kod": baglam[0], "birim": baglam[1], "depo": baglam[3],
                           "carpan": str(bilgi["carpan"]), "temel_birim": bilgi["temel_birim"]}
    else:
        s.pop("lot_baglam", None)
    dialog._fatura_form_kirli = True
    dialog._satir_listesini_yenile()
    try:
        dialog.satir_tablosu.selection_set(str(idx))
    except tk.TclError:
        pass
    return True


# ------------------------------------------------------------------ kayıt hataları
def hata_goster(dialog, hata, baslik) -> bool:
    if not _satis_mi(dialog):
        return False
    if isinstance(hata, sls.LotHatasi):
        i = hata.satir
        if i is None or not (0 <= i < len(dialog.satirlar)):
            return False
        try:
            dialog.satir_tablosu.selection_set(str(i))
            dialog.satir_tablosu.see(str(i))
        except tk.TclError:
            pass
        if messagebox.askyesno(baslik, f"{hata}\n\nLot seçim penceresi açılsın mı?", icon="warning",
                               parent=dialog):
            dialog.after(50, lambda: lot_sec(dialog, i))
        return True
    if isinstance(hata, sls.FaturaCakismasi) and hata.fatura_id:
        if messagebox.askyesno(
                baslik, f"{hata}\n\nBu formdaki değişiklikler korunuyor. "
                "Güncel fatura ayrı pencerede açılsın mı?", icon="warning", parent=dialog):
            from fatura_no_ui import al

            al(dialog, "satis").mevcut_ac(hata.fatura_id)
        return True
    if getattr(hata, "bagli_belgeler", None) is not None:
        from fatura_duzeltme_ui import hata_satiri

        hata_satiri(dialog, hata)
    return False


def guvenli_kaydet(dialog, servis, veriler, satirlar, kaydet_fn, **kw):
    """Yanıtı belirsiz kalan kayıtta sonucu aynı işlem kimliğiyle sorgular."""
    from database import fatura_no_service as n

    if not _satis_mi(dialog):
        return kaydet_fn(dialog, "satis", servis, veriler, satirlar, **kw)
    fid = getattr(getattr(dialog, "fatura", None), "id", None)
    onceki = getattr(dialog, "_lot_belirsiz_istek", None)
    if fid:
        istek = onceki[1] if onceki and onceki[0] == fid else uuid.uuid4().hex
        veriler["_guncelleme_kimligi"] = istek
    else:
        istek = None
    dialog._lot_belirsiz_istek = None
    try:
        return kaydet_fn(dialog, "satis", servis, veriler, satirlar, **kw)
    except ValueError:
        raise
    except Exception as exc:
        try:
            if fid:
                bulunan = sls.istek_sonucu(istek)
                if not bulunan and getattr(dialog, "_duzeltme_id", None):
                    from database.fatura_duzeltme_service import istek_sonucu

                    bulunan = istek_sonucu(istek)
                sonuc = servis.getir(bulunan) if bulunan else None
            else:
                k = veriler.get("_olusturma_kimligi")
                sonuc = n.istek_sonucu("satis", k) if k else None
        except Exception:  # noqa: BLE001
            if fid:
                dialog._lot_belirsiz_istek = (fid, istek)
            raise sls.FaturaCakismasi(
                "Bağlantı kesildi ve kaydın sonucu öğrenilemedi. Formdaki bilgiler korunuyor. "
                "Bağlantı gelince yeniden Kaydet'e basın; aynı işlem kimliği kullanılacağı için "
                "ikinci kayıt oluşmaz.") from exc
        if sonuc is not None:
            return sonuc
        raise
