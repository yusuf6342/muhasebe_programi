"""Satış satırı için alınan konsinye kaynak seçimi."""

from __future__ import annotations

import tkinter as tk
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, ttk

from database import konsinye_satis_service as kss
from database.konsinye_service import miktar_goster


def _d(v) -> Decimal:
    try:
        return Decimal(str(v if v not in (None, "") else 0))
    except InvalidOperation:
        return Decimal("0")


def _oku(metin: str) -> Decimal:
    t = (metin or "").strip()
    if not t:
        return Decimal("0")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return Decimal(t)
    except InvalidOperation as exc:
        raise ValueError(f"Miktar sayı olmalı: {metin}") from exc


def _m(v) -> str:
    return miktar_goster(v).replace(".", ",")


def stok_kimligi(kod: str, birim: str | None):
    """(stok_id, temel birim, satır çarpanı)."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from database.database import get_session
    from database.models.stok import StokKarti
    from database.stok_service import StokService

    with get_session() as s:
        k = s.scalar(select(StokKarti).where(StokKarti.stok_kodu == (kod or "").strip())
                     .options(selectinload(StokKarti.birimler)))
        if k is None:
            raise ValueError(f"{kod}: stok kartı bulunamadı.")
        return int(k.id), k.birim or "Adet", Decimal(str(StokService.birim_carpani_kesin(k, birim or k.birim)))


def satir_kaynak_metni(veri: dict) -> str:
    if veri.get("hizmet_satiri") or veri.get("hizmet_id"):
        return "—"
    if veri.get("konsinye_teslim_satiri_id"):
        return "Verilen Konsinye"
    if not (veri.get("urun_kodu") or "").strip():
        return ""
    tahsisler = veri.get("konsinye_tahsisleri") or []
    if not tahsisler:
        return "Kendi Malımız"
    carpan = _d(veri.get("konsinye_carpan")) or Decimal("1")
    return kss.kaynak_etiketi(tahsisler, (_d(veri.get("miktar")) * carpan).quantize(Decimal("0.0001")))


class KaynakSecDialog(tk.Toplevel):
    """Satırın hangi konsinye kaynaklarından karşılanacağını seçer. Kayıt yazmaz."""

    def __init__(self, parent, *, stok_id: int, urun_adi: str, depo: str, temel_miktar: Decimal,
                 mevcut=None, diger_talep: dict | None = None):
        super().__init__(parent)
        self.title("Kaynak Seç")
        self.transient(parent)
        self.result = None
        self.temel = _d(temel_miktar).quantize(Decimal("0.0001"))
        diger_talep = diger_talep or {}
        self.kaynaklar = []
        for k in kss.kaynaklar(stok_id, depo):
            kalan = k["kullanilabilir"] - _d(diger_talep.get(k["teslim_satiri_id"]))
            if kalan > 0:
                self.kaynaklar.append({**k, "kullanilabilir": kalan})
        dagilim = kss.stok_dagilimi([stok_id], depo).get(stok_id)
        self.birim = (dagilim or {}).get("birim") or ""

        ust = ttk.Frame(self, padding=10)
        ust.pack(fill="x")
        ttk.Label(ust, text=f"{urun_adi} — {depo}", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        ttk.Label(ust, text=kss.dagilim_metni(dagilim)).pack(anchor="w", pady=(4, 0))
        ttk.Label(ust, text=f"Satır miktarı: {_m(self.temel)} {self.birim}").pack(anchor="w")

        govde = ttk.Frame(self, padding=(10, 0))
        govde.pack(fill="both", expand=True)
        mevcut_map = {int(t["teslim_satiri_id"]): _d(t.get("miktar")) for t in (mevcut or [])}
        self.girdiler: list[tuple[dict, tk.StringVar]] = []
        if not self.kaynaklar:
            ttk.Label(govde, text="Bu depoda satılabilir alınan konsinye kaynağı yok.").pack(anchor="w", pady=10)
        else:
            for i, b in enumerate(("Tedarikçi", "Kaynak Teslim", "Tarih", "Lot", "Kullanılabilir", "Seçilen")):
                ttk.Label(govde, text=b, font=("Segoe UI", 9, "bold")).grid(row=0, column=i, sticky="w", padx=4, pady=4)
            for r, k in enumerate(self.kaynaklar, start=1):
                tarih = k["belge_tarihi"].strftime("%d.%m.%Y") if k.get("belge_tarihi") else ""
                for c, v in enumerate((k["tedarikci"], k["belge_no"], tarih, k["lot_no"],
                                       f"{_m(k['kullanilabilir'])} {k['birim']}")):
                    ttk.Label(govde, text=v).grid(row=r, column=c, sticky="w", padx=4, pady=2)
                oneri = mevcut_map.get(k["teslim_satiri_id"], Decimal("0"))
                if not mevcut_map and len(self.kaynaklar) == 1:
                    oneri = min(self.temel, k["kullanilabilir"])
                var = tk.StringVar(value=_m(oneri) if oneri > 0 else "")
                var.trace_add("write", lambda *_: self._ozet())
                ttk.Entry(govde, textvariable=var, width=12, justify="right").grid(row=r, column=5, padx=4)
                self.girdiler.append((k, var))
            if not mevcut_map and len(self.kaynaklar) == 1:
                ttk.Label(govde, text="Tek uygun kaynak önerildi. Uygula ile onaylayın.",
                          foreground="#92400E").grid(row=len(self.kaynaklar) + 1, column=0, columnspan=6,
                                                     sticky="w", pady=(6, 0))
        self.ozet_lbl = ttk.Label(self, text="", padding=10)
        self.ozet_lbl.pack(fill="x")
        alt = ttk.Frame(self, padding=10)
        alt.pack(fill="x")
        ttk.Button(alt, text="Kendi Malımız", command=self._kendi).pack(side="left")
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(alt, text="Uygula", command=self._uygula).pack(side="right", padx=4)
        self.bind("<Escape>", lambda _e: self.destroy())
        self._ozet()
        self.grab_set()

    def _secimler(self):
        secim, toplam = [], Decimal("0")
        for k, var in self.girdiler:
            m = _oku(var.get()).quantize(Decimal("0.0001"))
            if m < 0:
                raise ValueError("Miktar negatif olamaz.")
            if m == 0:
                continue
            if m > k["kullanilabilir"]:
                raise ValueError(f"{k['belge_no']}: kullanılabilir {_m(k['kullanilabilir'])} {k['birim']}.")
            toplam += m
            secim.append({
                "teslim_satiri_id": k["teslim_satiri_id"], "kaynak_lot_id": k["kaynak_lot_id"],
                "sahip_cari_id": k["sahip_cari_id"], "tedarikci": k["tedarikci"], "miktar": m,
            })
        if toplam > self.temel:
            raise ValueError(f"Seçilen konsinye ({_m(toplam)}) satır miktarını ({_m(self.temel)}) aşıyor.")
        return secim, toplam

    def _ozet(self):
        try:
            secim, toplam = self._secimler()
        except ValueError as exc:
            self.ozet_lbl.configure(text=str(exc), foreground="#B91C1C")
            return
        self.ozet_lbl.configure(
            text=f"{kss.kaynak_etiketi(secim, self.temel)} — Konsinye: {_m(toplam)} {self.birim}, "
                 f"Kendi stok: {_m(self.temel - toplam)} {self.birim}",
            foreground="#0F172A")

    def _kendi(self):
        self.result = []
        self.destroy()

    def _uygula(self):
        try:
            self.result, _ = self._secimler()
        except ValueError as exc:
            messagebox.showerror("Kaynak Seç", str(exc), parent=self)
            return
        self.destroy()


def kaynak_sec(parent, *, kod, ad, birim, miktar, depo, mevcut=None, digerleri=()):
    """(tahsisler, çarpan) veya vazgeçilirse None."""
    onceki = parent.grab_current()
    try:
        stok_id, _temel_birim, carpan = stok_kimligi(kod, birim)
        diger: dict[int, Decimal] = {}
        for liste in digerleri:
            for t in liste or []:
                sid = int(t["teslim_satiri_id"])
                diger[sid] = diger.get(sid, Decimal("0")) + _d(t.get("miktar"))
        dlg = KaynakSecDialog(parent, stok_id=stok_id, urun_adi=ad or kod, depo=depo,
                              temel_miktar=_d(miktar) * carpan, mevcut=mevcut, diger_talep=diger)
    except Exception as exc:  # noqa: BLE001
        messagebox.showerror("Kaynak Seç", str(exc), parent=parent)
        return None
    parent.wait_window(dlg)
    try:
        if onceki is not None and onceki.winfo_exists():
            onceki.grab_set()
    except tk.TclError:
        pass
    if dlg.result is None:
        return None
    return dlg.result, carpan


def satis_faturasi_kaynak_sec(dialog):
    if getattr(dialog, "_fatura_kilitli", False) or dialog._belge_kilitli_mi():
        messagebox.showinfo("Kaynak Seç", "Onaylı faturada kaynak değiştirilemez.", parent=dialog)
        return
    uygula = getattr(dialog, "_satir_editorlerini_uygula", None)
    if callable(uygula):
        uygula()
    from fatura_satir_araclar import _tek_secim

    idx = _tek_secim(dialog)
    if idx is None or idx >= len(dialog.satirlar):
        messagebox.showinfo("Kaynak Seç", "Önce bir ürün satırı seçin.", parent=dialog)
        return
    s = dialog.satirlar[idx]
    if s.get("hizmet_satiri") or s.get("hizmet_id") or not (s.get("urun_kodu") or "").strip():
        messagebox.showinfo("Kaynak Seç", "Kaynak yalnız stok satırında seçilir.", parent=dialog)
        return
    if s.get("konsinye_teslim_satiri_id") or s.get("irsaliye_satiri_id"):
        messagebox.showinfo("Kaynak Seç", "Bağlı belge satırında kaynak değiştirilemez.", parent=dialog)
        return
    sonuc = kaynak_sec(
        dialog, kod=s["urun_kodu"], ad=s.get("urun_adi"), birim=s.get("birim"), miktar=s.get("miktar"),
        depo=dialog._satis_stok_depo_adi(), mevcut=s.get("konsinye_tahsisleri"),
        digerleri=[x.get("konsinye_tahsisleri") for i, x in enumerate(dialog.satirlar) if i != idx],
    )
    if sonuc is None:
        return
    s["konsinye_tahsisleri"], s["konsinye_carpan"] = sonuc
    dialog._fatura_form_kirli = True
    dialog._satir_listesini_yenile()
    try:
        dialog.satir_tablosu.selection_set(str(idx))
    except tk.TclError:
        pass


DAGILIM_KOLONLARI = (
    ("kendi_stok", "Kendi Stokumuz", 105),
    ("alinan_konsinye", "Alınan Konsinye", 105),
    ("toplam_fiziksel", "Toplam Fiziksel", 105),
)


def dagilim_hucreleri(stok_idler, depo: str | None) -> dict[int, dict[str, str]]:
    try:
        harita = kss.stok_dagilimi(stok_idler, depo)
    except Exception:  # noqa: BLE001
        return {}
    sonuc = {}
    for sid, r in harita.items():
        b = r["birim"]
        sonuc[sid] = {
            "kendi_stok": f"{_m(r['kendi'])} {b}",
            "alinan_konsinye": f"{_m(r['konsinye'])} {b}",
            "toplam_fiziksel": f"{_m(r['toplam'])} {b}",
        }
    return sonuc
