"""Fatura ile Kapat / Mahsup seçim penceresi — tüm fatura türleri ortak giriş."""

from __future__ import annotations

import tkinter as tk
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, ttk

from tutar_bicim import tr_tutar

KURUS = Decimal("0.01")
LACIVERT = "#0B2A4A"
SECILI_ZEMIN = "#D9F5E1"
ODAK_ZEMIN = "#FFE8A3"


def _para(deger) -> str:
    try:
        return tr_tutar(Decimal(str(deger or 0)))
    except Exception:
        return str(deger or "")


def _tarih(t) -> str:
    return t.strftime("%d.%m.%Y") if isinstance(t, date) else (str(t) if t else "")


def _parse_tutar(metin: str) -> Decimal:
    s = (metin or "").strip().replace(" ", "").replace(".", "").replace(",", ".")
    if not s:
        return Decimal("0")
    try:
        return Decimal(s).quantize(KURUS)
    except (InvalidOperation, ValueError):
        raise ValueError(f"Geçersiz tutar: {metin}")


class FaturaMahsupDialog(tk.Toplevel):
    """Karşı belgeleri seçip tutar dağıtarak mahsup uygular."""

    KOLONLAR = (
        ("sec", "Seç", 50),
        ("tur", "Belge Türü", 130),
        ("no", "Fatura No", 120),
        ("cari", "Cari", 160),
        ("tarih", "Tarih", 80),
        ("vade", "Vade", 80),
        ("pb", "PB", 45),
        ("toplam", "Toplam", 90),
        ("kapanan", "Kapanan", 90),
        ("acik", "Açık", 90),
        ("kapat", "Bu İşlemde", 100),
        ("ref", "Kaynak / Ref", 110),
        ("durum", "Durum", 100),
    )

    def __init__(
        self,
        parent,
        *,
        cari_id: int,
        belge_no: str,
        belge_turu: str,
        para_birimi: str = "TRY",
        cari_adi: str = "",
        yenile_callback=None,
    ):
        super().__init__(parent)
        self.cari_id = int(cari_id)
        self.belge_no = (belge_no or "").strip()
        self.belge_turu = (belge_turu or "SATIS").upper()
        self.para_birimi = (para_birimi or "TRY").upper()
        self.cari_adi = cari_adi or ""
        self.yenile_callback = yenile_callback
        self.sonuc = None
        self._islem_kimligi = str(uuid.uuid4())
        self._satirlar: dict[str, dict] = {}
        self._uygulaniyor = False

        from database.fatura_mahsup_service import BELGE_TUR_ETIKET, belge_yonu, kaynak_ozet

        self._yon = belge_yonu(self.belge_turu)
        try:
            self._ozet = kaynak_ozet(
                self.cari_id, self.belge_no, self.belge_turu, para_birimi=self.para_birimi
            )
        except ValueError as hata:
            messagebox.showwarning("Fatura ile Kapat", str(hata), parent=parent)
            self.destroy()
            return

        etiket = BELGE_TUR_ETIKET.get(self.belge_turu, self.belge_turu)
        self.title(f"Fatura ile Kapat / Mahsup — {self.belge_no}")
        self.configure(bg="#FFFFFF")
        self.transient(parent)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        self.geometry("1100x560")
        self.minsize(780, 420)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _e: self.destroy())

        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(fill="x")
        tk.Label(
            ust,
            text=f"{etiket}  {self.belge_no}",
            bg=LACIVERT,
            fg="white",
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor="w", padx=12, pady=(8, 2))
        yon_metin = (
            "Kullanılabilir alacak → açık borçlara dağıt"
            if self._yon == "ALACAK"
            else "Açık borç → uygun alacak/iade belgelerinden kapat"
        )
        tk.Label(
            ust,
            text=(
                f"{self.cari_adi or self._ozet.get('cari_unvan') or ''}  |  "
                f"Kullanılabilir: {_para(self._ozet['kullanilabilir'])} {self.para_birimi}  |  "
                f"{yon_metin}"
            ),
            bg=LACIVERT,
            fg="#E3F2FD",
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=12, pady=(0, 8))

        filtre = ttk.Frame(self, padding=(10, 6))
        filtre.pack(fill="x")
        ttk.Label(filtre, text="Ara:").pack(side="left")
        self._filtre_var = tk.StringVar()
        ent = ttk.Entry(filtre, textvariable=self._filtre_var, width=28)
        ent.pack(side="left", padx=4)
        ent.bind("<KeyRelease>", lambda _e: self._filtrele())
        ttk.Button(filtre, text="Yenile", command=self.yenile).pack(side="left", padx=4)
        ttk.Button(filtre, text="Otomatik Dağıt (önizleme)", command=self._otomatik).pack(
            side="left", padx=4
        )
        ttk.Button(filtre, text="Seçimleri Temizle", command=self._temizle).pack(side="left", padx=4)
        ttk.Label(
            filtre,
            text="Otomatik seçim yok — belgeleri işaretleyin. Ortak carilerde de seçim size ait.",
            foreground="#666666",
        ).pack(side="right")

        orta = ttk.Frame(self, padding=(10, 0))
        orta.pack(fill="both", expand=True)
        stil = ttk.Style(self)
        stil.configure("Mahsup.Treeview", rowheight=24, font=("Segoe UI", 9))
        stil.configure("Mahsup.Treeview.Heading", font=("Segoe UI", 9, "bold"))
        self.tablo = ttk.Treeview(
            orta,
            columns=[k for k, *_ in self.KOLONLAR],
            show="headings",
            selectmode="browse",
            style="Mahsup.Treeview",
        )
        for kolon, baslik, genislik in self.KOLONLAR:
            self.tablo.heading(kolon, text=baslik)
            self.tablo.column(
                kolon,
                width=genislik,
                minwidth=40,
                anchor="e" if kolon in ("toplam", "kapanan", "acik", "kapat") else "w",
                stretch=(kolon in ("cari", "tur", "ref")),
            )
        kay = ttk.Scrollbar(orta, orient="vertical", command=self.tablo.yview)
        self.tablo.configure(yscrollcommand=kay.set)
        self.tablo.pack(side="left", fill="both", expand=True)
        kay.pack(side="right", fill="y")
        self.tablo.tag_configure("secili", background=SECILI_ZEMIN)
        self.tablo.bind("<Button-1>", self._tikla)
        self.tablo.bind("<Double-1>", self._tutar_duzenle)
        self.tablo.bind("<space>", lambda _e: self._secim_degistir())
        self.tablo.bind("<Return>", lambda _e: self._tutar_duzenle())

        alt = ttk.Frame(self, padding=(10, 8))
        alt.pack(fill="x")
        self.ozet_lbl = ttk.Label(alt, text="", font=("Segoe UI", 10, "bold"))
        self.ozet_lbl.pack(side="left")
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right")
        self._uygula_btn = ttk.Button(alt, text="Uygula", command=self.uygula)
        self._uygula_btn.pack(side="right", padx=6)
        ttk.Label(
            alt,
            text="Uygula her iki tarafı birlikte günceller; karşı faturada tekrar kapatma gerekmez.",
            foreground="#555555",
        ).pack(side="right", padx=12)

        self._ham: list[dict] = []
        self.yenile()

    def yenile(self):
        from database.fatura_mahsup_service import karsi_belgeler, kaynak_ozet

        try:
            self._ozet = kaynak_ozet(
                self.cari_id, self.belge_no, self.belge_turu, para_birimi=self.para_birimi
            )
            self._ham = karsi_belgeler(
                self.cari_id, self.belge_no, self.belge_turu, para_birimi=self.para_birimi
            )
        except Exception as hata:
            messagebox.showerror("Fatura ile Kapat", str(hata), parent=self)
            return
        self._filtrele()

    def _filtrele(self):
        q = (self._filtre_var.get() or "").strip().lower()
        onceki = {
            iid: dict(s)
            for iid, s in self._satirlar.items()
            if Decimal(str(s.get("kapatilacak") or 0)) > 0
        }
        self.tablo.delete(*self.tablo.get_children())
        self._satirlar.clear()
        for i, s in enumerate(self._ham):
            metin = " ".join(
                str(s.get(k) or "")
                for k in ("belge_no", "belge_turu", "cari_kodu", "cari_unvan", "kaynak_ref", "durum")
            ).lower()
            if q and q not in metin:
                continue
            iid = str(i)
            kopya = dict(s)
            # önceki seçimi koru
            for eski in onceki.values():
                if eski.get("hareket_id") == s.get("hareket_id"):
                    kopya["kapatilacak"] = eski.get("kapatilacak") or Decimal("0")
                    break
            self._satirlar[iid] = kopya
            self._satir_yaz(iid)
        self._ozet_guncelle()

    def _satir_yaz(self, iid: str):
        s = self._satirlar[iid]
        kapat = Decimal(str(s.get("kapatilacak") or 0))
        sec = "☑" if kapat > 0 else "☐"
        cari = f"{s.get('cari_kodu') or ''} {s.get('cari_unvan') or ''}".strip()
        tags = ("secili",) if kapat > 0 else ()
        degerler = (
            sec,
            s.get("belge_turu") or "",
            s.get("belge_no") or "",
            cari,
            _tarih(s.get("tarih")),
            _tarih(s.get("vade")),
            s.get("para_birimi") or "TRY",
            _para(s.get("toplam")),
            _para(s.get("kapanan")),
            _para(s.get("acik")),
            _para(kapat) if kapat > 0 else "",
            s.get("kaynak_ref") or "",
            s.get("durum") or "",
        )
        if self.tablo.exists(iid):
            self.tablo.item(iid, values=degerler, tags=tags)
        else:
            self.tablo.insert("", "end", iid=iid, values=degerler, tags=tags)

    def _tikla(self, event):
        bolge = self.tablo.identify_region(event.x, event.y)
        if bolge != "cell":
            return
        kolon = self.tablo.identify_column(event.x)
        iid = self.tablo.identify_row(event.y)
        if not iid:
            return
        if kolon == "#1":
            self.tablo.selection_set(iid)
            self._secim_degistir()
            return "break"
        if kolon == "#11":
            self.tablo.selection_set(iid)
            self.after(10, self._tutar_duzenle)
            return "break"

    def _secim_degistir(self):
        secim = self.tablo.selection()
        if not secim:
            return
        iid = secim[0]
        s = self._satirlar.get(iid)
        if not s:
            return
        kapat = Decimal(str(s.get("kapatilacak") or 0))
        if kapat > 0:
            s["kapatilacak"] = Decimal("0")
        else:
            kalan_kaynak = self._kalan_kaynak()
            acik = Decimal(str(s.get("acik") or 0))
            s["kapatilacak"] = min(acik, kalan_kaynak) if kalan_kaynak > 0 else Decimal("0")
            if s["kapatilacak"] <= 0:
                messagebox.showinfo(
                    "Fatura ile Kapat",
                    "Kaynak belgenin kullanılabilir tutarı kalmadı.",
                    parent=self,
                )
        self._satir_yaz(iid)
        self._ozet_guncelle()

    def _kalan_kaynak(self) -> Decimal:
        kullanilan = sum(
            (Decimal(str(s.get("kapatilacak") or 0)) for s in self._satirlar.values()),
            Decimal("0"),
        )
        return max(
            Decimal("0"),
            Decimal(str(self._ozet.get("kullanilabilir") or 0)) - kullanilan,
        ).quantize(KURUS)

    def _tutar_duzenle(self, _e=None):
        secim = self.tablo.selection()
        if not secim:
            return
        iid = secim[0]
        s = self._satirlar.get(iid)
        if not s:
            return
        mevcut = Decimal(str(s.get("kapatilacak") or 0))
        acik = Decimal(str(s.get("acik") or 0))
        # diğer satırlar hariç kalan
        diger = sum(
            (
                Decimal(str(x.get("kapatilacak") or 0))
                for k, x in self._satirlar.items()
                if k != iid
            ),
            Decimal("0"),
        )
        max_izin = min(
            acik,
            Decimal(str(self._ozet.get("kullanilabilir") or 0)) - diger,
        ).quantize(KURUS)
        if max_izin < 0:
            max_izin = Decimal("0")

        dlg = tk.Toplevel(self)
        dlg.title("Kapatılacak tutar")
        dlg.transient(self)
        dlg.grab_set()
        ttk.Label(
            dlg,
            text=f"{s.get('belge_no')} — açık {_para(acik)} / en fazla {_para(max_izin)}",
        ).pack(padx=12, pady=(10, 4))
        var = tk.StringVar(value=_para(mevcut if mevcut > 0 else max_izin))
        ent = ttk.Entry(dlg, textvariable=var, width=16, justify="right")
        ent.pack(padx=12, pady=4)
        ent.select_range(0, "end")
        ent.focus_set()

        def onay():
            try:
                tut = _parse_tutar(var.get())
            except ValueError as hata:
                messagebox.showerror("Tutar", str(hata), parent=dlg)
                return
            if tut < 0:
                messagebox.showerror("Tutar", "Tutar negatif olamaz.", parent=dlg)
                return
            if tut > max_izin + KURUS:
                messagebox.showerror(
                    "Tutar",
                    f"En fazla {_para(max_izin)} ayrılabilir.",
                    parent=dlg,
                )
                return
            s["kapatilacak"] = tut.quantize(KURUS)
            self._satir_yaz(iid)
            self._ozet_guncelle()
            dlg.destroy()

        ttk.Button(dlg, text="Tamam", command=onay).pack(pady=(4, 10))
        dlg.bind("<Return>", lambda _e: onay())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())

    def _otomatik(self):
        from database.fatura_mahsup_service import otomatik_dagit

        if not self._ham:
            return
        if not messagebox.askyesno(
            "Otomatik Dağıt",
            "Kullanılabilir tutar açık belgelere sırayla dağıtılsın mı?\n"
            "Kaydetmeden önce tutarları değiştirebilirsiniz.",
            parent=self,
        ):
            return
        dagitim = otomatik_dagit(
            Decimal(str(self._ozet.get("kullanilabilir") or 0)), self._ham
        )
        by_hid = {int(s["hareket_id"]): s for s in dagitim}
        for iid, s in self._satirlar.items():
            hid = int(s["hareket_id"])
            if hid in by_hid:
                s["kapatilacak"] = Decimal(str(by_hid[hid].get("kapatilacak") or 0))
            self._satir_yaz(iid)
        self._ozet_guncelle()

    def _temizle(self):
        for iid, s in self._satirlar.items():
            s["kapatilacak"] = Decimal("0")
            self._satir_yaz(iid)
        self._ozet_guncelle()

    def _ozet_guncelle(self):
        toplam = sum(
            (Decimal(str(s.get("kapatilacak") or 0)) for s in self._satirlar.values()),
            Decimal("0"),
        ).quantize(KURUS)
        n = sum(1 for s in self._satirlar.values() if Decimal(str(s.get("kapatilacak") or 0)) > 0)
        kalan = (
            Decimal(str(self._ozet.get("kullanilabilir") or 0)) - toplam
        ).quantize(KURUS)
        self.ozet_lbl.configure(
            text=(
                f"Seçili {n} belge  |  Bu işlem: {_para(toplam)}  |  "
                f"Kaynak kalan: {_para(kalan)} / {_para(self._ozet.get('kullanilabilir'))}"
            )
        )

    def uygula(self):
        if self._uygulaniyor:
            return
        dagitim = []
        for s in self._satirlar.values():
            tut = Decimal(str(s.get("kapatilacak") or 0))
            if tut > 0:
                dagitim.append(
                    {
                        "hareket_id": int(s["hareket_id"]),
                        "belge_no": s.get("belge_no"),
                        "tutar": tut,
                    }
                )
        if not dagitim:
            messagebox.showinfo(
                "Fatura ile Kapat", "En az bir belge seçin ve tutar girin.", parent=self
            )
            return
        toplam = sum((d["tutar"] for d in dagitim), Decimal("0"))
        if not messagebox.askyesno(
            "Fatura ile Kapat",
            f"{len(dagitim)} belgeye toplam {_para(toplam)} {self.para_birimi} mahsup edilsin mi?\n\n"
            "İşlem her iki tarafı birlikte günceller; nakit hareketi oluşmaz.",
            parent=self,
        ):
            return

        self._uygulaniyor = True
        self._uygula_btn.configure(state="disabled")
        try:
            from database.acik_kalem_service import AcikKalemDegisti
            from database.fatura_mahsup_service import uygula as mahsup_uygula

            sonuc = mahsup_uygula(
                self.cari_id,
                self.belge_no,
                self.belge_turu,
                dagitim,
                para_birimi=self.para_birimi,
                islem_kimligi=self._islem_kimligi,
                aciklama="Fatura ile kapat",
            )
            self.sonuc = sonuc
            messagebox.showinfo(
                "Fatura ile Kapat",
                f"Mahsup uygulandı.\nKapanan: {_para(sonuc['kapanan'])} {self.para_birimi}\n"
                f"Kayıt: {sonuc['kayit_sayisi']}",
                parent=self,
            )
            if callable(self.yenile_callback):
                try:
                    self.yenile_callback()
                except Exception:
                    pass
            self.destroy()
        except (AcikKalemDegisti, ValueError) as hata:
            messagebox.showerror("Fatura ile Kapat", str(hata), parent=self)
            self._islem_kimligi = str(uuid.uuid4())
            self.yenile()
        except Exception as hata:
            messagebox.showerror("Fatura ile Kapat", f"Beklenmeyen hata: {hata}", parent=self)
            self._islem_kimligi = str(uuid.uuid4())
        finally:
            self._uygulaniyor = False
            try:
                self._uygula_btn.configure(state="normal")
            except tk.TclError:
                pass


def fatura_mahsup_ac(
    parent,
    *,
    cari_id: int,
    belge_no: str,
    belge_turu: str,
    para_birimi: str = "TRY",
    cari_adi: str = "",
    yenile_callback=None,
):
    """Ortak giriş: fatura / cari ekranlarından çağrılır."""
    if not cari_id:
        messagebox.showwarning("Fatura ile Kapat", "Önce cari seçin.", parent=parent)
        return None
    if not (belge_no or "").strip():
        messagebox.showwarning(
            "Fatura ile Kapat",
            "Belge kaydedilip onaylandıktan sonra mahsup yapılabilir.",
            parent=parent,
        )
        return None
    dlg = FaturaMahsupDialog(
        parent,
        cari_id=int(cari_id),
        belge_no=belge_no,
        belge_turu=belge_turu,
        para_birimi=para_birimi,
        cari_adi=cari_adi,
        yenile_callback=yenile_callback,
    )
    if not getattr(dlg, "belge_no", None):
        return None
    parent.wait_window(dlg)
    return dlg.sonuc
