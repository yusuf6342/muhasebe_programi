"""Gelir/gider hesabına bağlı banka borç/alacak dekontu — tek ortak form."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from tkinter import messagebox, ttk
import tkinter as tk

from database.banka_dekont_service import BankaDekontService
from database.finans_service import FinansService


def _tarih_coz(metin: str) -> date:
    gun, ay, yil = metin.strip().replace("/", ".").split(".")
    return date(int(yil), int(ay), int(gun))


def _para_coz(metin: str) -> Decimal:
    ham = (metin or "").strip().replace(" ", "").replace(".", "").replace(",", ".")
    if not ham:
        raise ValueError("Tutar girin.")
    return Decimal(ham)


def banka_dekont_formu_ac(
    parent,
    *,
    finans_hesap_id: int | None = None,
    tur: str | None = None,
    ekstre_id: int | None = None,
    dekont_id: int | None = None,
    tutar=None,
    yenile_cb=None,
) -> None:
    BankaDekontDialog(
        parent,
        finans_hesap_id=finans_hesap_id,
        tur=tur,
        ekstre_id=ekstre_id,
        dekont_id=dekont_id,
        tutar=tutar,
        yenile_cb=yenile_cb,
    )


def banka_dekont_belge_ac(parent, belge_no: str, *, hareket_id: int | None = None) -> bool:
    """Belge numarasından değil, kayıt kimliği ve hareket türünden açar."""
    from database.database import get_session
    from database.models.finans import BankaBorcAlacakDekont, FinansHareketi
    from sqlalchemy import select

    BankaDekontService.ensure_schema()
    with get_session() as session:
        dekont = None
        if hareket_id:
            hareket = session.get(FinansHareketi, int(hareket_id))
            if hareket is None:
                return False
            tur = (hareket.hareket_turu or "").upper()
            if "BANKA BORÇ DEKONTU" not in tur and "BANKA ALACAK DEKONTU" not in tur:
                return False
            dekont = session.scalar(
                select(BankaBorcAlacakDekont).where(BankaBorcAlacakDekont.belge_no == hareket.belge_no)
            )
            if dekont is None or dekont.belge_no != (belge_no or hareket.belge_no):
                messagebox.showerror(
                    "Dekont",
                    "Seçilen hareket bu dekonta ait değil. Başka evrak açılmadı.",
                    parent=parent,
                )
                return True
        else:
            dekont = session.scalar(
                select(BankaBorcAlacakDekont).where(
                    BankaBorcAlacakDekont.belge_no == (belge_no or "").strip()
                )
            )
            if dekont is None:
                return False
        hedef = int(dekont.id)
    banka_dekont_formu_ac(parent, dekont_id=hedef)
    return True


class BankaDekontDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        *,
        finans_hesap_id=None,
        tur=None,
        ekstre_id=None,
        dekont_id=None,
        tutar=None,
        yenile_cb=None,
    ):
        super().__init__(parent)
        self.yenile_cb = yenile_cb
        self.dekont_id = int(dekont_id) if dekont_id else None
        self.ekstre_id = int(ekstre_id) if ekstre_id else None
        self.istek_anahtari = uuid.uuid4().hex
        self._surum = 1
        self._hesaplar = []
        self._kartlar = BankaDekontService.karsi_hesaplar()
        self.title("Borç/Alacak Dekontu")
        self.geometry("720x640")
        self.transient(parent)
        try:
            self.grab_set()
        except tk.TclError:
            pass

        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        self._tur = tk.StringVar(value=(tur or "BORC").upper())
        ttk.Label(frm, text="Dekont türü", font=("Segoe UI", 10, "bold")).grid(row=0, column=0, sticky="w")
        tur_f = ttk.Frame(frm)
        tur_f.grid(row=0, column=1, sticky="w")
        ttk.Radiobutton(tur_f, text="Borç dekontu — hedef hesaba borç", variable=self._tur, value="BORC").pack(anchor="w")
        ttk.Radiobutton(tur_f, text="Alacak dekontu — hedef hesaba alacak", variable=self._tur, value="ALACAK").pack(anchor="w")

        ttk.Label(frm, text="Banka / kart hesabı", font=("Segoe UI", 10, "bold")).grid(row=1, column=0, sticky="w", pady=4)
        self.hesap = ttk.Combobox(frm, state="readonly", width=52)
        self.hesap.grid(row=1, column=1, sticky="w", pady=4)
        self._hesaplari_doldur(finans_hesap_id)

        ttk.Label(frm, text="İşlem tarihi", font=("Segoe UI", 10, "bold")).grid(row=2, column=0, sticky="w", pady=4)
        self.tarih = ttk.Entry(frm, width=14)
        self.tarih.insert(0, date.today().strftime("%d.%m.%Y"))
        self.tarih.grid(row=2, column=1, sticky="w", pady=4)

        ttk.Label(frm, text="Tutar", font=("Segoe UI", 10, "bold")).grid(row=3, column=0, sticky="w", pady=4)
        self.tutar = ttk.Entry(frm, width=16)
        if tutar is not None:
            self.tutar.insert(0, f"{Decimal(str(tutar)):.2f}".replace(".", ","))
        self.tutar.grid(row=3, column=1, sticky="w", pady=4)

        ttk.Label(frm, text="Kur (döviz)", font=("Segoe UI", 10, "bold")).grid(row=4, column=0, sticky="w", pady=4)
        self.kur = ttk.Entry(frm, width=16)
        self.kur.grid(row=4, column=1, sticky="w", pady=4)

        ttk.Label(frm, text="Gelir / gider hesabı *", font=("Segoe UI", 10, "bold")).grid(row=5, column=0, sticky="w", pady=4)
        self.karsi = ttk.Combobox(frm, state="readonly", width=52, values=[k["etiket"] for k in self._kartlar])
        self.karsi.grid(row=5, column=1, sticky="w", pady=4)

        ttk.Label(frm, text="Gerekçe / açıklama *", font=("Segoe UI", 10, "bold")).grid(row=6, column=0, sticky="w", pady=4)
        self.aciklama = ttk.Entry(frm, width=54)
        self.aciklama.grid(row=6, column=1, sticky="w", pady=4)

        ttk.Label(frm, text="Belge / referans", font=("Segoe UI", 10, "bold")).grid(row=7, column=0, sticky="w", pady=4)
        self.referans = ttk.Entry(frm, width=28)
        self.referans.grid(row=7, column=1, sticky="w", pady=4)

        self.ekstre_lbl = ttk.Label(frm, text="")
        self.ekstre_lbl.grid(row=8, column=0, columnspan=2, sticky="w", pady=4)
        if self.ekstre_id:
            self.ekstre_lbl.configure(text=f"Bağlı ekstre kimliği: {self.ekstre_id} — yalnız bu ekstre kapanır.")
            self._tur.set("BORC")

        self.onizleme = ttk.Label(frm, text="Kaydetmeden önce etki önizlemesi alın.", wraplength=660, justify="left")
        self.onizleme.grid(row=9, column=0, columnspan=2, sticky="w", pady=8)
        self.iz = ttk.Label(frm, text="", foreground="#444")
        self.iz.grid(row=10, column=0, columnspan=2, sticky="w")

        btn = ttk.Frame(frm)
        btn.grid(row=11, column=0, columnspan=2, sticky="ew", pady=8)
        ttk.Button(btn, text="Önizle", command=self._onizle).pack(side="left")
        ttk.Button(btn, text="Kaydet", command=self._kaydet).pack(side="left", padx=6)
        ttk.Button(btn, text="Güncelle", command=self._guncelle).pack(side="left", padx=6)
        ttk.Button(btn, text="Eşleştirmeyi Kaldır", command=self._eslesme_kaldir).pack(side="left", padx=6)
        ttk.Button(btn, text="İptal / Ters Kayıt", command=self._iptal).pack(side="left", padx=6)
        ttk.Button(btn, text="Kalıcı Sil", command=self._sil).pack(side="left", padx=6)
        ttk.Button(btn, text="Kapat", command=self.destroy).pack(side="right")

        if self.dekont_id:
            self._yukle()

    def _hesaplari_doldur(self, secili):
        from database.database import get_session
        from database.models.finans import FinansHesabi
        from sqlalchemy import select

        with get_session() as session:
            hesaplar = session.scalars(
                select(FinansHesabi).where(FinansHesabi.aktif.is_(True)).order_by(FinansHesabi.hesap_adi)
            ).all()
            self._hesaplar = [
                (h.id, f"{h.hesap_adi} ({h.alt_hesap_turu or h.hesap_turu})")
                for h in hesaplar
                if (h.hesap_turu or "").upper() != "KASA"
            ]
        self.hesap.configure(values=[h[1] for h in self._hesaplar])
        if secili:
            for i, row in enumerate(self._hesaplar):
                if int(row[0]) == int(secili):
                    self.hesap.current(i)
                    break

    def _veri(self) -> dict:
        if self.hesap.current() < 0:
            raise ValueError("Banka/kart hesabını seçin.")
        if self.karsi.current() < 0:
            raise ValueError("Gelir veya gider hesabı seçilmeden dekont tamamlanamaz.")
        kur_m = self.kur.get().strip().replace(",", ".")
        return {
            "tur": self._tur.get(),
            "finans_hesap_id": self._hesaplar[self.hesap.current()][0],
            "hizmet_id": self._kartlar[self.karsi.current()]["id"],
            "tarih": _tarih_coz(self.tarih.get()),
            "tutar": _para_coz(self.tutar.get()),
            "kur": Decimal(kur_m) if kur_m else None,
            "aciklama": self.aciklama.get().strip(),
            "referans": self.referans.get().strip(),
            "ekstre_id": self.ekstre_id,
            "istek_anahtari": self.istek_anahtari,
        }

    def _onizle(self):
        try:
            o = BankaDekontService.onizleme(self._veri())
        except Exception as exc:
            messagebox.showerror("Önizleme", str(exc), parent=self)
            return
        kalan = "" if o["kalan_sonra"] is None else f"\nKapanacak: {o['kapanacak']} · Kalan: {o['kalan_sonra']}"
        self.onizleme.configure(
            text=(
                f"{o['hedef_etki']}\n{o['karsi_etki']}\n{o['gelir_gider_etki']}\n"
                f"Defter bakiyesi: {o['bakiye']} → {o['yeni_bakiye']} {o['para_birimi']}"
                f"{kalan}"
            )
        )

    def _yukle(self):
        try:
            d = BankaDekontService.getir(self.dekont_id)
        except Exception as exc:
            messagebox.showerror("Dekont", str(exc), parent=self)
            self.destroy()
            return
        self._surum = int(d["surum"])
        self._tur.set(d["tur"])
        self._hesaplari_doldur(d["finans_hesap_id"])
        for i, k in enumerate(self._kartlar):
            if int(k["id"]) == int(d["hizmet_id"]):
                self.karsi.current(i)
                break
        self.tarih.delete(0, "end")
        self.tarih.insert(0, d["tarih"].strftime("%d.%m.%Y"))
        self.tutar.delete(0, "end")
        self.tutar.insert(0, f"{Decimal(str(d['tutar'])):.2f}".replace(".", ","))
        self.aciklama.delete(0, "end")
        self.aciklama.insert(0, d["aciklama"] or "")
        if d.get("referans"):
            self.referans.insert(0, d["referans"])
        if d.get("tahsisler"):
            self.ekstre_id = int(d["tahsisler"][0]["ekstre_id"])
            self.ekstre_lbl.configure(text=f"Bağlı ekstre kimliği: {self.ekstre_id}")
        olus = d.get("olusturma")
        saat = olus.strftime("%d.%m.%Y %H:%M") if isinstance(olus, datetime) else ""
        self.iz.configure(
            text=f"{d['belge_no']} · {d['durum']} · sürüm {d['surum']} · oluşturulma {saat}"
        )

    def _yenile(self):
        if self.yenile_cb:
            self.yenile_cb()

    def _kaydet(self):
        if self.dekont_id:
            messagebox.showinfo("Dekont", "Kayıtlı dekont için Güncelle kullanın.", parent=self)
            return
        try:
            self._onizle()
            sonuc = BankaDekontService.kaydet(self._veri())
        except Exception as exc:
            messagebox.showerror("Dekont", str(exc), parent=self)
            return
        messagebox.showinfo("Dekont", f"Kaydedildi: {sonuc['belge_no']}", parent=self)
        self._yenile()
        self.destroy()

    def _guncelle(self):
        if not self.dekont_id:
            messagebox.showinfo("Dekont", "Önce kayıtlı dekontu açın.", parent=self)
            return
        try:
            sonuc = BankaDekontService.guncelle(self.dekont_id, self._veri(), surum=self._surum)
        except Exception as exc:
            messagebox.showerror("Güncelle", str(exc), parent=self)
            return
        messagebox.showinfo("Dekont", f"Güncellendi: {sonuc['belge_no']}", parent=self)
        self._yenile()
        self.destroy()

    def _iptal(self):
        if not self.dekont_id:
            return
        neden = self.aciklama.get().strip() or "Dekont iptali"
        if not messagebox.askyesno("İptal", "Yalnız bu dekontun mali etkisi geri alınsın mı?", parent=self):
            return
        try:
            BankaDekontService.iptal(self.dekont_id, neden, surum=self._surum)
        except Exception as exc:
            messagebox.showerror("İptal", str(exc), parent=self)
            return
        self._yenile()
        self.destroy()

    def _sil(self):
        if not self.dekont_id:
            return
        try:
            d = BankaDekontService.getir(self.dekont_id)
        except Exception as exc:
            messagebox.showerror("Kalıcı Sil", str(exc), parent=self)
            return
        if not messagebox.askyesno(
            "Kalıcı Sil",
            f"{d['belge_no']} dekontu, tutar {d['tutar']} ve yalnız bu dekontun "
            "banka/kart hareketi, gelir/gider etkisi ve kapatma bağı kaldırılacak.\n"
            "Banka kartı ve gelir/gider hesabı silinmez. Devam edilsin mi?",
            parent=self,
        ):
            return
        try:
            BankaDekontService.kalici_sil(self.dekont_id, surum=int(d["surum"]))
        except Exception as exc:
            messagebox.showerror("Kalıcı Sil", str(exc), parent=self)
            return
        self._yenile()
        self.destroy()

    def _eslesme_kaldir(self):
        if not self.dekont_id:
            return
        try:
            BankaDekontService.eslestirmeyi_kaldir(self.dekont_id, surum=self._surum)
        except Exception as exc:
            messagebox.showerror("Eşleştirme", str(exc), parent=self)
            return
        messagebox.showinfo("Eşleştirme", "Kapatma bağı kalktı. Dekontun mali etkisi duruyor.", parent=self)
        self._yenile()
        self._yukle()
