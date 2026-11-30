"""Alış faturası — Toplu Fiyat Güncelle (seçilen stok satış fiyatı önizleme + kayıt).

Alış faturası satır tutarlarına yazmaz. İptal / kapatma / listeleme DB'ye fiyat yazmaz.
"""
from __future__ import annotations

import tkinter as tk
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, ttk

from database import alis_fatura_islem_service as svc
from database.access import AccessError
from database.stok_service import decimal
from satis_tema import ACIK_BG, BEYAZ, CIZGI, IKINCIL, LACIVERT, SARI, UYARI, font, stil_uygula, tk_buton

try:
    from fatura_tema import oval_buton as _oval
except Exception:  # noqa: BLE001
    _oval = None


def _para6(v) -> str:
    if v is None:
        return ""
    try:
        d = Decimal(str(v))
    except Exception:
        return ""
    s = f"{d:.6f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def _para2(v) -> str:
    if v is None:
        return ""
    try:
        d = Decimal(str(v))
    except Exception:
        return ""
    return f"{d:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _fiyat_metin_coz(metin: str) -> Decimal:
    """Boş/geçersiz → hata (sıfıra düşmez)."""
    ham = (metin or "").strip()
    if not ham:
        raise ValueError("Fiyat boş olamaz.")
    temiz = ham.replace("TL", "").replace("tl", "").strip().replace(" ", "")
    if "," in temiz and "." in temiz:
        temiz = temiz.replace(".", "").replace(",", ".")
    elif "," in temiz:
        temiz = temiz.replace(",", ".")
    try:
        deger = Decimal(temiz)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Geçersiz fiyat: {metin!r}") from exc
    if deger < 0:
        raise ValueError("Negatif fiyat kabul edilmez.")
    return deger


class AlisTopluFiyatDialog(tk.Toplevel):
    def __init__(self, parent, fatura_id: int, *, fatura_no: str = ""):
        super().__init__(parent)
        self.withdraw()
        self.fatura_id = int(fatura_id)
        self.fatura_no = fatura_no or str(fatura_id)
        self._kaydediliyor = False
        self.result = None
        self._edit = None  # {"iid", "entry", "idx"}
        self._liste_gorunur = False

        self.hedef_secenekleri = svc.hedef_satis_fiyat_secenekleri(self.fatura_id)
        if not self.hedef_secenekleri:
            self.hedef_secenekleri = [{"kod": svc.HEDEF_SATIS_FIYAT, "etiket": svc.hedef_fiyat_gorunen(svc.HEDEF_SATIS_FIYAT)}]
        self.hedef_kod = tk.StringVar(value=self.hedef_secenekleri[0]["kod"])
        self._hedef_etiket_map = {s["kod"]: s["etiket"] for s in self.hedef_secenekleri}

        try:
            self.satirlar = svc.fatura_toplu_fiyat_satirlari(self.fatura_id, fiyat_adi=self.hedef_kod.get())
        except Exception as hata:
            self.destroy()
            raise ValueError(str(hata)) from hata

        self.kriter = tk.StringVar(value=svc.KRITER_FATURA_ALIS)
        self.kar_uygula_var = tk.StringVar(value="")
        self.kapsam = tk.StringVar(value="TUM")

        stil_uygula(root=self)
        self.configure(bg=ACIK_BG)
        self.title(f"Toplu Fiyat Güncelle — {self.fatura_no}")
        self.geometry("1280x720")
        self.minsize(960, 520)
        self.resizable(True, True)
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._iptal)
        self.bind("<Escape>", self._escape)

        # Alt şerit önce (kesilmesin)
        self._alt_kur()
        self._ust_kur()
        self._govde_kur()
        self._yenile_karlar()
        self._basliklari_guncelle()
        self._tabloyu_doldur()
        self._meta_guncelle()
        self.deiconify()
        self.focus_set()
        # Kullanıcı kontrolü: büyütülmüş aç
        self.after(80, self._buyut)

    # —— pencere ——
    def _buyut(self):
        try:
            self.state("zoomed")
        except tk.TclError:
            try:
                self.attributes("-zoomed", True)
            except tk.TclError:
                pass

    def _escape(self, _e=None):
        if self._edit:
            self._edit_bitir(iptal=True)
            return "break"
        self._iptal()
        return "break"

    def _hedef_etiket(self) -> str:
        kod = self.hedef_kod.get()
        return self._hedef_etiket_map.get(kod) or svc.hedef_fiyat_gorunen(kod)

    # —— üst ——
    def _ust_kur(self):
        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(side="top", fill="x")
        tk.Label(
            ust,
            text="TOPLU FİYAT GÜNCELLE",
            bg=LACIVERT,
            fg=BEYAZ,
            font=font(14, "bold", self),
            anchor="w",
        ).pack(side="top", anchor="w", padx=14, pady=(10, 0))
        self.ust_alt_lbl = tk.Label(
            ust,
            text="",
            bg=LACIVERT,
            fg=SARI,
            font=font(9, root=self),
            anchor="w",
        )
        self.ust_alt_lbl.pack(side="top", anchor="w", padx=14, pady=(2, 10))
        tk.Frame(self, bg=SARI, height=3).pack(side="top", fill="x")

        kutu = tk.LabelFrame(
            self, text="Hesaplama Kriteri", bg=BEYAZ, fg=LACIVERT, font=font(10, "bold", self), padx=10, pady=8
        )
        kutu.pack(side="top", fill="x", padx=10, pady=(8, 4))
        for kod, etiket in svc.KRITERLER.items():
            tk.Radiobutton(
                kutu,
                text=etiket,
                variable=self.kriter,
                value=kod,
                bg=BEYAZ,
                font=font(10, root=self),
                command=self._kriter_degisti,
            ).pack(side="left", padx=(0, 18))

        hedef_fr = tk.LabelFrame(
            self,
            text="Güncellenecek Stok Satış Fiyatı",
            bg=BEYAZ,
            fg=LACIVERT,
            font=font(10, "bold", self),
            padx=10,
            pady=8,
        )
        hedef_fr.pack(side="top", fill="x", padx=10, pady=4)
        self.hedef_combo = ttk.Combobox(
            hedef_fr,
            state="readonly",
            width=36,
            font=font(10, root=self),
            values=[s["etiket"] for s in self.hedef_secenekleri],
        )
        self.hedef_combo.set(self._hedef_etiket())
        self.hedef_combo.pack(side="left", padx=(0, 12))
        self.hedef_combo.bind("<<ComboboxSelected>>", self._hedef_combo_secildi)
        self.meta_lbl = tk.Label(
            hedef_fr, bg=BEYAZ, fg=IKINCIL, font=font(9, root=self), anchor="w", justify="left"
        )
        self.meta_lbl.pack(side="left", fill="x", expand=True)

        arac = tk.Frame(self, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        arac.pack(side="top", fill="x", padx=10, pady=(0, 4))
        tk.Radiobutton(
            arac, text="Tüm fatura ürünleri", variable=self.kapsam, value="TUM", bg=BEYAZ, command=self._kapsam_uygula
        ).pack(side="left", padx=8, pady=6)
        tk.Radiobutton(
            arac, text="Seçili satırlar", variable=self.kapsam, value="SECILI", bg=BEYAZ, command=self._kapsam_uygula
        ).pack(side="left", padx=8, pady=6)
        tk_buton(arac, "Tümünü Seç", self._tumunu_sec, rol="geri").pack(side="left", padx=4)
        tk_buton(arac, "Seçimi Kaldır", self._secimi_kaldir, rol="geri").pack(side="left", padx=4)
        tk.Label(arac, text="Kâr %", bg=BEYAZ, fg=IKINCIL, font=font(10, root=self)).pack(side="left", padx=(16, 4))
        tk.Entry(arac, textvariable=self.kar_uygula_var, width=8, font=font(10, root=self)).pack(side="left")
        tk_buton(arac, "Seçililere Uygula", self._kar_uygula, rol="duzenle").pack(side="left", padx=6)
        tk_buton(arac, "Satış Fiyatlarını Listele", self._satis_fiyatlarini_listele, rol="duzenle").pack(
            side="left", padx=(12, 4)
        )
        self.satir_sayisi_lbl = tk.Label(arac, bg=BEYAZ, fg=LACIVERT, font=font(10, "bold", self))
        self.satir_sayisi_lbl.pack(side="right", padx=10)

    def _hedef_combo_secildi(self, _e=None):
        etiket = (self.hedef_combo.get() or "").strip()
        kod = next((s["kod"] for s in self.hedef_secenekleri if s["etiket"] == etiket), None)
        if not kod:
            return
        if kod == self.hedef_kod.get():
            return
        self._edit_bitir(iptal=True)
        self.hedef_kod.set(kod)
        svc.satirlar_hedef_degistir(self.satirlar, self.fatura_id, kod)
        self._yenile_karlar(satis_koru=True)
        self._basliklari_guncelle()
        self._tabloyu_doldur()
        self._meta_guncelle()
        if self._liste_gorunur:
            self._liste_doldur()

    def _meta_guncelle(self):
        etiket = self._hedef_etiket()
        self.ust_alt_lbl.configure(
            text=f"Kaynak alış faturası: {self.fatura_no}  ·  Hedef alan: {etiket}"
        )
        # Örnek meta: ilk geçerli satır
        birim = ""
        para = ""
        kdv = ""
        for s in self.satirlar:
            if s.get("stok_id"):
                birim = s.get("birim") or birim
                para = s.get("satis_para") or para
                kdv = s.get("satis_kdv_etiket") or kdv
                if birim or para or kdv:
                    break
        parcalar = [f"Hedef: {etiket}"]
        if birim:
            parcalar.append(f"Birim: {birim}")
        if para:
            parcalar.append(f"Para: {para}")
        if kdv:
            parcalar.append(kdv)
        parcalar.append("Kart tanımıyla uyumlu · önizleme kaydetmez")
        self.meta_lbl.configure(text="  ·  ".join(parcalar))

    # —— gövde (tablo + liste) ——
    def _govde_kur(self):
        self.govde = tk.Frame(self, bg=ACIK_BG)
        self.govde.pack(side="top", fill="both", expand=True, padx=10, pady=6)
        self.govde.rowconfigure(0, weight=3)
        self.govde.rowconfigure(1, weight=2)
        self.govde.columnconfigure(0, weight=1)

        self.tablo_fr = tk.Frame(self.govde, bg=ACIK_BG)
        self.tablo_fr.grid(row=0, column=0, sticky="nsew")
        self.tablo_fr.rowconfigure(0, weight=1)
        self.tablo_fr.columnconfigure(0, weight=1)

        self._sutunlar = (
            "sec",
            "kod",
            "ad",
            "birim",
            "f_alis",
            "s_alis",
            "f_net",
            "ort",
            "yao",
            "fifo",
            "mevcut",
            "onerilen",
            "kar",
            "durum",
        )
        self.tablo = ttk.Treeview(self.tablo_fr, columns=self._sutunlar, show="headings", selectmode="extended")
        self._gen = {
            "sec": 36,
            "kod": 120,
            "ad": 180,
            "birim": 60,
            "f_alis": 95,
            "s_alis": 90,
            "f_net": 100,
            "ort": 85,
            "yao": 95,
            "fifo": 75,
            "mevcut": 130,
            "onerilen": 140,
            "kar": 70,
            "durum": 120,
        }
        for c in self._sutunlar:
            self.tablo.column(c, width=self._gen[c], minwidth=40, anchor="center" if c in ("sec", "kar") else "w")
        sy = ttk.Scrollbar(self.tablo_fr, orient="vertical", command=self.tablo.yview)
        sx = ttk.Scrollbar(self.tablo_fr, orient="horizontal", command=self.tablo.xview)
        self.tablo.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.tablo.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        self.tablo.bind("<Button-1>", self._tablo_tik, add="+")
        self.tablo.bind("<Double-1>", self._hucre_cift_tik)

        # Satış fiyatları listesi (aynı pencere, altında)
        self.liste_fr = tk.LabelFrame(
            self.govde,
            text="Stok Kartı Satış Fiyatları (kayıtlı · öneri karışmaz)",
            bg=BEYAZ,
            fg=LACIVERT,
            font=font(10, "bold", self),
            padx=4,
            pady=4,
        )
        self.liste_fr.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.liste_fr.rowconfigure(0, weight=1)
        self.liste_fr.columnconfigure(0, weight=1)
        self.liste_tablo = ttk.Treeview(self.liste_fr, columns=("kod", "ad"), show="headings", selectmode="browse")
        self.liste_tablo.heading("kod", text="Stok Kodu")
        self.liste_tablo.heading("ad", text="Stok Adı")
        self.liste_tablo.column("kod", width=130, minwidth=80)
        self.liste_tablo.column("ad", width=200, minwidth=100)
        lsy = ttk.Scrollbar(self.liste_fr, orient="vertical", command=self.liste_tablo.yview)
        lsx = ttk.Scrollbar(self.liste_fr, orient="horizontal", command=self.liste_tablo.xview)
        self.liste_tablo.configure(yscrollcommand=lsy.set, xscrollcommand=lsx.set)
        self.liste_tablo.grid(row=0, column=0, sticky="nsew")
        lsy.grid(row=0, column=1, sticky="ns")
        lsx.grid(row=1, column=0, sticky="ew")
        self.liste_fr.grid_remove()  # ilk açılışta gizli; Listele ile açılır

    def _basliklari_guncelle(self):
        etiket = self._hedef_etiket()
        basliklar = {
            "sec": "✓",
            "kod": "Stok Kodu",
            "ad": "Stok Adı",
            "birim": "Birim",
            "f_alis": "Fatura Alış",
            "s_alis": "Stok Alış",
            "f_net": "Fatura Net Alış",
            "ort": "Ort. Maliyet",
            "yao": "Yür. Ağır. Ort.",
            "fifo": "Fifo",
            "mevcut": f"Mevcut {etiket}",
            "onerilen": f"Önerilen {etiket}",
            "kar": "(%)Kâr",
            "durum": "Durum",
        }
        for c in self._sutunlar:
            self.tablo.heading(c, text=basliklar[c])

    def _alt_kur(self):
        alt = tk.Frame(self, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        alt.pack(side="bottom", fill="x")
        self.bilgi_lbl = tk.Label(alt, bg=BEYAZ, fg=IKINCIL, font=font(9, root=self), anchor="w", justify="left")
        self.bilgi_lbl.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        dug = tk.Frame(alt, bg=BEYAZ)
        dug.pack(side="right", padx=8, pady=8)
        self.btn_kaydet = tk_buton(dug, "Kaydet", self._kaydet, rol="kaydet")
        self.btn_kaydet.pack(side="left", padx=4)
        tk_buton(dug, "İptal", self._iptal, rol="geri").pack(side="left", padx=4)

    # —— veri ——
    def _kriter_degisti(self):
        self._edit_bitir(iptal=True)
        self._yenile_karlar(satis_koru=True)
        self._tabloyu_doldur()

    def _yenile_karlar(self, *, satis_koru: bool = True):
        kriter = self.kriter.get()
        for s in self.satirlar:
            if not satis_koru:
                s["yeni_satis"] = s.get("stok_satis")
                s["manuel"] = False
            svc.satir_kar_yenile(s, kriter)

    def _kapsam_uygula(self):
        if self.kapsam.get() == "TUM":
            for s in self.satirlar:
                s["secili"] = True
        self._tabloyu_doldur()
        if self._liste_gorunur:
            self._liste_doldur()

    def _tumunu_sec(self):
        for s in self.satirlar:
            s["secili"] = True
        self.kapsam.set("SECILI")
        self._tabloyu_doldur()
        if self._liste_gorunur:
            self._liste_doldur()

    def _secimi_kaldir(self):
        for s in self.satirlar:
            s["secili"] = False
        self.kapsam.set("SECILI")
        self._tabloyu_doldur()
        if self._liste_gorunur:
            self._liste_doldur()

    def _hedef_satirlar(self) -> list[dict]:
        if self.kapsam.get() == "TUM":
            return list(self.satirlar)
        return [s for s in self.satirlar if s.get("secili")]

    def _kar_uygula(self):
        self._edit_bitir(iptal=False)
        metin = (self.kar_uygula_var.get() or "").strip()
        if not metin:
            messagebox.showwarning("Kâr %", "Uygulanacak kâr yüzdesini girin.", parent=self)
            return
        try:
            yuzde = decimal(metin, "Kâr %", Decimal("0"))
        except ValueError as hata:
            messagebox.showerror("Kâr %", str(hata), parent=self)
            return
        kriter = self.kriter.get()
        for s in self._hedef_satirlar():
            svc.satir_satis_yenile(s, kriter, yuzde)
            s["manuel"] = True
        self._tabloyu_doldur()

    def _satir_degisti(self, s: dict) -> bool:
        if s.get("yeni_satis") is None:
            return False
        if s.get("stok_satis") is None:
            return True
        return Decimal(str(s["yeni_satis"])) != Decimal(str(s["stok_satis"]))

    def _tabloyu_doldur(self):
        self._edit_bitir(iptal=True)
        self.tablo.delete(*self.tablo.get_children())
        for i, s in enumerate(self.satirlar):
            degisti = self._satir_degisti(s)
            durum = s.get("hata") or ("" if not degisti else ("Manuel" if s.get("manuel") else "Değişecek"))
            tags = ()
            if degisti:
                tags = ("manuel",) if s.get("manuel") else ("degisti",)
            self.tablo.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    "☑" if s.get("secili") else "☐",
                    s.get("stok_kodu") or "",
                    s.get("stok_adi") or "",
                    s.get("birim") or "",
                    _para6(s.get("fatura_alis")),
                    _para6(s.get("stok_alis")),
                    _para6(s.get("fatura_net")),
                    _para6(s.get("ortalama")),
                    _para6(s.get("agirlikli")),
                    _para6(s.get("fifo")),
                    _para6(s.get("stok_satis")),
                    _para6(s.get("yeni_satis")),
                    _para2(s.get("kar_yuzde")),
                    durum,
                ),
                tags=tags,
            )
        try:
            self.tablo.tag_configure("degisti", background="#FFF6D6")
            self.tablo.tag_configure("manuel", background="#FFE0B2")
        except tk.TclError:
            pass
        self.satir_sayisi_lbl.configure(text=f"Satır Sayısı: {len(self.satirlar)}")
        degisecek = {
            int(s["stok_id"])
            for s in self._hedef_satirlar()
            if s.get("stok_id") and self._satir_degisti(s)
        }
        self.bilgi_lbl.configure(
            text=f"Kapsam: {'tüm ürünler' if self.kapsam.get()=='TUM' else 'seçili satırlar'}  ·  "
            f"Kaydette değişecek benzersiz ürün: {len(degisecek)}  ·  Hedef: {self._hedef_etiket()}"
        )

    def _tablo_tik(self, event):
        if self.tablo.identify_region(event.x, event.y) != "cell":
            return
        col = self.tablo.identify_column(event.x)
        row = self.tablo.identify_row(event.y)
        if not row or col != "#1":
            return
        self._edit_bitir(iptal=False)
        idx = int(row)
        self.satirlar[idx]["secili"] = not self.satirlar[idx].get("secili")
        self.kapsam.set("SECILI")
        self._tabloyu_doldur()
        if self._liste_gorunur:
            self._liste_doldur()
        return "break"

    # —— hücre içi düzenleme ——
    def _hucre_cift_tik(self, event):
        if self.tablo.identify_region(event.x, event.y) != "cell":
            return
        col = self.tablo.identify_column(event.x)
        row = self.tablo.identify_row(event.y)
        if not row:
            return
        # onerilen = 12. sütun (#12)
        if col != "#12":
            return
        self.tablo.selection_set(row)
        self.tablo.focus(row)
        self._hucre_duzenle(row)
        return "break"

    def _hucre_duzenle(self, iid: str):
        self._edit_bitir(iptal=True)
        if not self.tablo.exists(iid):
            return
        bbox = self.tablo.bbox(iid, column="onerilen")
        if not bbox:
            self.tablo.see(iid)
            self.update_idletasks()
            bbox = self.tablo.bbox(iid, column="onerilen")
        if not bbox:
            return
        idx = int(iid)
        s = self.satirlar[idx]
        mevcut = s.get("yeni_satis")
        metin = "" if mevcut is None else _para6(mevcut)
        x, y, w, h = bbox
        entry = tk.Entry(self.tablo, font=font(10, root=self))
        entry.place(x=x, y=y, width=max(w, 90), height=h)
        entry.insert(0, metin)
        entry.select_range(0, "end")
        entry.focus_set()
        self._edit = {"iid": iid, "entry": entry, "idx": idx}

        def _enter(_e=None):
            self._edit_bitir(iptal=False, sonrakine=False)
            return "break"

        def _tab(_e=None):
            self._edit_bitir(iptal=False, sonrakine=True)
            return "break"

        def _esc(_e=None):
            self._edit_bitir(iptal=True)
            return "break"

        entry.bind("<Return>", _enter)
        entry.bind("<KP_Enter>", _enter)
        entry.bind("<Tab>", _tab)
        entry.bind("<Escape>", _esc)

    def _edit_bitir(self, iptal=False, *, sonrakine=False):
        ed = self._edit
        if not ed:
            return None
        entry = ed["entry"]
        iid = ed["iid"]
        idx = ed["idx"]
        try:
            metin = entry.get()
        except tk.TclError:
            metin = ""
        try:
            entry.destroy()
        except tk.TclError:
            pass
        self._edit = None
        if iptal:
            return None
        s = self.satirlar[idx]
        try:
            yeni = _fiyat_metin_coz(metin)
        except ValueError as hata:
            messagebox.showerror("Önerilen satış", str(hata), parent=self)
            self._tabloyu_doldur()
            return None
        # Kuruş hassasiyeti (kayıt ile aynı)
        yeni = svc._satis_yuvarla(yeni)
        s["yeni_satis"] = yeni
        s["manuel"] = True
        svc.satir_kar_yenile(s, self.kriter.get())
        self._tabloyu_doldur()
        if sonrakine:
            kids = list(self.tablo.get_children())
            try:
                ix = kids.index(iid)
            except ValueError:
                return yeni
            if ix + 1 < len(kids):
                nxt = kids[ix + 1]
                self.tablo.selection_set(nxt)
                self.tablo.focus(nxt)
                self.tablo.see(nxt)
                self.after(30, lambda: self._hucre_duzenle(nxt))
        return yeni

    # —— liste ——
    def _satis_fiyatlarini_listele(self):
        self._edit_bitir(iptal=False)
        self._liste_gorunur = True
        self.liste_fr.grid()
        self._liste_doldur()
        self.liste_fr.lift()

    def _liste_doldur(self):
        hedefler = self._hedef_satirlar()
        idler = {int(s["stok_id"]) for s in hedefler if s.get("stok_id")}
        try:
            veri = svc.fatura_stok_satis_fiyat_listesi(self.fatura_id, stok_idler=idler)
        except Exception as hata:
            messagebox.showerror("Satış Fiyatları", str(hata), parent=self)
            return
        kolonlar = veri.get("kolonlar") or []
        # Dinamik sütunlar
        cols = ["kod", "ad"] + [c["kod"] for c in kolonlar]
        self.liste_tablo.configure(columns=cols)
        self.liste_tablo.heading("kod", text="Stok Kodu")
        self.liste_tablo.heading("ad", text="Stok Adı")
        self.liste_tablo.column("kod", width=130, minwidth=80)
        self.liste_tablo.column("ad", width=200, minwidth=100)
        for c in kolonlar:
            # Gerçek numara / özel ad açık
            self.liste_tablo.heading(c["kod"], text=c["etiket"])
            self.liste_tablo.column(c["kod"], width=120, minwidth=70, anchor="e")
        self.liste_tablo.delete(*self.liste_tablo.get_children())
        for row in veri.get("satirlar") or []:
            vals = [row.get("stok_kodu") or "", row.get("stok_adi") or ""]
            fiyatlar = row.get("fiyatlar") or {}
            for c in kolonlar:
                meta = fiyatlar.get(c["kod"])
                if not meta or meta.get("tutar") is None:
                    vals.append("")  # alan yok / boş — oluşturulmaz
                else:
                    pb = (meta.get("para_birimi") or "").strip()
                    goster = _para6(meta["tutar"])
                    if pb and pb.upper() not in ("TL", "TRY"):
                        goster = f"{goster} {pb}"
                    vals.append(goster)
            self.liste_tablo.insert("", "end", values=tuple(vals))
        self.liste_fr.configure(
            text=f"Stok Kartı Satış Fiyatları (kayıtlı · {len(veri.get('satirlar') or [])} stok · öneri karışmaz)"
        )

    # —— kayıt ——
    def _iptal(self):
        self._edit_bitir(iptal=True)
        self.result = None
        self.destroy()

    def _kaydet(self):
        if self._kaydediliyor:
            return
        # Enter'a basılmamış aktif hücre de hesaba alınsın
        self._edit_bitir(iptal=False)
        hedefler = self._hedef_satirlar()
        celiski = svc.ayni_stok_baz_celiskileri(hedefler, self.kriter.get())
        if celiski:
            messagebox.showerror(
                "Çelişen baz",
                "Aynı stok için farklı alış bazları var; sessiz üzerine yazılmadı:\n\n"
                + "\n".join(celiski[:8]),
                parent=self,
            )
            return
        onerilen_celiski = svc.ayni_stok_onerilen_celiskileri(hedefler)
        if onerilen_celiski:
            messagebox.showerror(
                "Çelişen öneri",
                "Aynı stok için çelişen önerilen satış var; sessiz üzerine yazılmadı:\n\n"
                + "\n".join(onerilen_celiski[:8]),
                parent=self,
            )
            return
        hedef = self.hedef_kod.get()
        etiket = self._hedef_etiket()
        degisimler = []
        for s in hedefler:
            if not s.get("stok_id") or s.get("yeni_satis") is None:
                continue
            if s.get("hata") and "Stok kartı" in (s.get("hata") or ""):
                continue
            if not self._satir_degisti(s):
                continue
            degisimler.append(
                {
                    "stok_id": int(s["stok_id"]),
                    "yeni_tutar": s["yeni_satis"],
                    "eski_tutar": s.get("stok_satis"),
                    "stok_kodu": s.get("stok_kodu"),
                }
            )
        if not degisimler:
            messagebox.showinfo("Kaydet", "Değişecek satış fiyatı yok.", parent=self)
            return
        benzersiz = {d["stok_id"] for d in degisimler}
        if not messagebox.askyesno(
            "Kaydet",
            f"{len(benzersiz)} ürünün {etiket} alanı güncellenecek.\n"
            f"Alış faturası satırları değişmez.\n\nDevam edilsin mi?",
            parent=self,
        ):
            return
        self._kaydediliyor = True
        self.btn_kaydet.configure(state="disabled")
        try:
            sonuc = svc.toplu_satis_fiyat_kaydet(
                self.fatura_id,
                kriter=self.kriter.get(),
                degisimler=degisimler,
                fatura_no=self.fatura_no,
                fiyat_adi=hedef,
            )
        except (AccessError, ValueError) as hata:
            messagebox.showerror("Kaydet", str(hata), parent=self)
            self._kaydediliyor = False
            self.btn_kaydet.configure(state="normal")
            return
        except Exception as hata:
            messagebox.showerror("Kaydet", f"Kayıt başarısız:\n{hata}", parent=self)
            self._kaydediliyor = False
            self.btn_kaydet.configure(state="normal")
            return
        self.result = sonuc
        messagebox.showinfo("Kaydet", sonuc.mesaj, parent=self)
        self.destroy()


def alis_toplu_fiyat_ac(parent, fatura_id: int, *, fatura_no: str = ""):
    try:
        dlg = AlisTopluFiyatDialog(parent, fatura_id, fatura_no=fatura_no)
    except Exception as hata:
        messagebox.showerror("Toplu Fiyat Güncelle", str(hata), parent=parent)
        return None
    parent.wait_window(dlg)
    return getattr(dlg, "result", None)
