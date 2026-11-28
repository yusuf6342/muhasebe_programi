"""Firma kredi kartı — Nakit Avans formu (tüm banka kartları / taksitli)."""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, ttk

from database.nakit_avans_service import (
    DURUM_IPTAL,
    DURUM_KARTA,
    DURUM_PLAN,
    KAPSAM_TEK,
    KAPSAM_TUM,
    NakitAvansService,
    firma_kredi_kartlari_aktif,
    hedef_hesaplari_kart_bankasi,
    plan_hesapla,
    plan_ozeti,
)


def _para(v) -> str:
    try:
        d = Decimal(str(v or 0))
    except (InvalidOperation, TypeError):
        d = Decimal("0")
    return f"{d:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih_oku(metin: str, alan: str) -> date:
    m = (metin or "").strip()
    if not m:
        raise ValueError(f"{alan} zorunludur.")
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(m, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"{alan} GG.AA.YYYY biçiminde olmalıdır.")


def _decimal_oku(metin: str, alan: str, *, sifir_ok: bool = False) -> Decimal:
    m = (metin or "").strip().replace(" ", "").replace(",", ".")
    if not m:
        if sifir_ok:
            return Decimal("0")
        raise ValueError(f"{alan} zorunludur.")
    try:
        d = Decimal(m)
    except InvalidOperation as hata:
        raise ValueError(f"{alan} geçersiz sayı.") from hata
    if d < 0:
        raise ValueError(f"{alan} negatif olamaz.")
    if not sifir_ok and d == 0:
        raise ValueError(f"{alan} sıfır olamaz.")
    return d


class NakitAvansDialog(tk.Toplevel):
    """Seçili firmanın tüm kredi kartları: avans + plan + hedef MEVDUAT/KMH."""

    def __init__(
        self,
        parent,
        kredi_karti_id: int | None = None,
        kart_adi: str = "",
        *,
        avans_id: int | None = None,
        belge_no: str | None = None,
    ):
        super().__init__(parent)
        # Belge/kimlik ile açılış: kart id kaynak kayıttan
        self._acilis_avans = None
        if avans_id:
            self._acilis_avans = NakitAvansService.getir(int(avans_id))
        elif belge_no:
            self._acilis_avans = NakitAvansService.belgeden_getir(belge_no)
        if self._acilis_avans:
            kredi_karti_id = int(self._acilis_avans["kredi_karti_id"])
            kart_adi = kart_adi or (self._acilis_avans.get("kart_adi") or "")
        if not kredi_karti_id:
            messagebox.showerror("Nakit Avans", "Kredi kartı veya belge bulunamadı.", parent=parent)
            self.destroy()
            return
        self.title(f"Taksitli Nakit Avans — {kart_adi or kredi_karti_id}")
        self.geometry("1000x760")
        self.transient(parent)
        self.grab_set()
        self.kk_id = int(kredi_karti_id)
        self._plan: list[dict] = []
        self._avans_id: int | None = None
        self._hesap_map: dict[str, int] = {}
        self._kart_map: dict[str, int] = {}
        self._net_elle: bool = False

        ust = ttk.Frame(self, padding=10)
        ust.pack(fill="x")
        ttk.Label(ust, text="Taksitli Nakit Avans", font=("", 11, "bold")).pack(anchor="w")

        form = ttk.LabelFrame(self, text="Avans kaydı", padding=10)
        form.pack(fill="x", padx=10, pady=4)

        ttk.Label(form, text="Kredi kartı").grid(row=0, column=0, sticky="w", pady=3)
        self.kart_cb = ttk.Combobox(form, width=48, state="readonly")
        self.kart_cb.grid(row=0, column=1, sticky="w", pady=3)
        self.kart_cb.bind("<<ComboboxSelected>>", self._kart_degisti)

        self.islem_tarihi = self._satir(form, 1, "İşlem tarihi", date.today().strftime("%d.%m.%Y"))
        self.anapara = self._satir(form, 2, "Avans anaparası (TL)")
        self.anapara.bind("<KeyRelease>", self._anapara_degisti)
        self.faiz_orani = self._satir(form, 3, "Aylık faiz oranı (%)", "0")
        self.taksit_sayisi = self._satir(form, 4, "Taksit sayısı", "1")
        self.banka_taksit = self._satir(form, 5, "Banka taksit tutarı (TL)", "")
        ttk.Label(
            form,
            text="(Boşsa anüite; doluysa bankanın eşit taksiti — örn. 10.454,61)",
            foreground="#64748b",
        ).grid(row=5, column=2, sticky="w", padx=6)
        self.ilk_yansima = self._satir(form, 6, "İlk taksit karta yansıma", date.today().strftime("%d.%m.%Y"))
        self.net_giris = self._satir(form, 7, "Net hesaba geçecek tutar", "")
        self.net_giris.bind("<KeyRelease>", lambda _e: setattr(self, "_net_elle", True))
        ttk.Label(
            form,
            text="(Nakit kesintisi yoksa anapara; bankanın yatırdığı tutar)",
            foreground="#64748b",
        ).grid(row=7, column=2, sticky="w", padx=6)
        self.kul_masraf = self._satir(form, 8, "Kullandırım ücreti (ekstre)", "0")
        self.kul_vergi = self._satir(form, 9, "Kullandırım vergi/fon (ekstre)", "0")
        self.plan_masraf = self._satir(form, 10, "Plana dağıtılacak masraf", "0")
        self.plan_vergi = self._satir(form, 11, "Plana dağıtılacak vergi", "0")
        ttk.Label(form, text="Hedef banka/kasa").grid(row=12, column=0, sticky="w", pady=3)
        self.hedef = ttk.Combobox(form, width=48, state="readonly")
        self.hedef.grid(row=12, column=1, sticky="w", pady=3)
        ttk.Label(
            form,
            text="(Kart bankasının aktif MEVDUAT / KMH)",
            foreground="#64748b",
        ).grid(row=12, column=2, sticky="w", padx=6)
        ttk.Label(form, text="Açıklama").grid(row=13, column=0, sticky="w", pady=3)
        self.aciklama = ttk.Entry(form, width=50)
        self.aciklama.grid(row=13, column=1, sticky="w", pady=3)

        btn_fr = ttk.Frame(form)
        btn_fr.grid(row=14, column=0, columnspan=3, sticky="w", pady=8)
        ttk.Button(btn_fr, text="Planı Hesapla", command=self._plan_hesapla).pack(side="left", padx=4)
        self._btn_kaydet = ttk.Button(
            btn_fr, text="Kaydet (avans + tüm taksitler)", command=self._kaydet
        )
        self._btn_kaydet.pack(side="left", padx=4)

        self.ozet_lbl = ttk.Label(self, text="", foreground="#334155")
        self.ozet_lbl.pack(anchor="w", padx=12)

        plan_fr = ttk.LabelFrame(self, text="Ödeme planı (banka planı / düzenlenebilir)", padding=8)
        plan_fr.pack(fill="both", expand=True, padx=10, pady=6)
        kolonlar = (
            "no", "yansima", "faiz_valor", "son_odeme",
            "anapara", "faiz", "masraf", "vergi", "toplam", "durum",
        )
        self.tablo = ttk.Treeview(plan_fr, columns=kolonlar, show="headings", height=12)
        baslik = {
            "no": "No", "yansima": "Karta yansıma", "faiz_valor": "Faiz valörü",
            "son_odeme": "Son ödeme", "anapara": "Anapara", "faiz": "Faiz",
            "masraf": "Masraf", "vergi": "Vergi/fon", "toplam": "Toplam", "durum": "Durum",
        }
        for k in kolonlar:
            self.tablo.heading(k, text=baslik[k])
            self.tablo.column(k, width=92 if k != "durum" else 110, anchor="center")
        self.tablo.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(plan_fr, orient="vertical", command=self.tablo.yview)
        sb.pack(side="right", fill="y")
        self.tablo.configure(yscrollcommand=sb.set)

        self.geri_lbl = ttk.Label(
            self,
            text="Geri Ödenecek Toplam: 0,00 TL",
            font=("", 10, "bold"),
            foreground="#0f172a",
        )
        self.geri_lbl.pack(anchor="e", padx=16, pady=(0, 4))

        alt = ttk.Frame(self, padding=8)
        alt.pack(fill="x")
        ttk.Button(alt, text="Taksit tutarını değiştir", command=self._taksit_tutari_degistir).pack(
            side="left", padx=4
        )
        ttk.Button(alt, text="Seçiliyi Düzenle", command=self._duzenle).pack(side="left", padx=4)
        ttk.Button(alt, text="Seçiliyi Sil", command=self._sil).pack(side="left", padx=4)
        ttk.Button(alt, text="Seçiliyi Karta İşle", command=self._karta_isle).pack(side="left", padx=4)
        ttk.Button(alt, text="Gider Fişini Aç", command=self._gider_fisini_ac).pack(side="left", padx=4)
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")

        self._kartlari_yukle(self.kk_id)
        self._hesaplari_yukle()
        if self._acilis_avans:
            self._avans_yukle(self._acilis_avans)
        else:
            self._mevcut_listeyi_yukle()

    def _satir(self, parent, row, etiket, varsayilan="") -> ttk.Entry:
        ttk.Label(parent, text=etiket).grid(row=row, column=0, sticky="w", pady=3)
        e = ttk.Entry(parent, width=22)
        e.grid(row=row, column=1, sticky="w", pady=3)
        if varsayilan:
            e.insert(0, varsayilan)
        return e

    def _kartlari_yukle(self, secili_id: int | None = None):
        kartlar = firma_kredi_kartlari_aktif()
        self._kart_map.clear()
        etiketler = []
        sec_etiket = None
        for k in kartlar:
            et = k["etiket"]
            etiketler.append(et)
            self._kart_map[et] = int(k["id"])
            if secili_id is not None and int(k["id"]) == int(secili_id):
                sec_etiket = et
        self.kart_cb["values"] = etiketler
        if sec_etiket:
            self.kart_cb.set(sec_etiket)
            self.kk_id = int(secili_id)
        elif etiketler:
            self.kart_cb.set(etiketler[0])
            self.kk_id = self._kart_map[etiketler[0]]
        adi = (self.kart_cb.get() or "").split(" · ")[0]
        self.title(f"Taksitli Nakit Avans — {adi or self.kk_id}")

    def _kart_degisti(self, _e=None):
        et = self.kart_cb.get()
        if et not in self._kart_map:
            return
        self.kk_id = self._kart_map[et]
        self.title(f"Taksitli Nakit Avans — {et.split(' · ')[0]}")
        self._avans_id = None
        self._plan = []
        self._tablo_doldur()
        self._hesaplari_yukle(onceki_temizle=True)
        self._mevcut_listeyi_yukle()

    def _anapara_degisti(self, _e=None):
        if self._net_elle:
            return
        try:
            ana = _decimal_oku(self.anapara.get(), "Anapara", sifir_ok=True)
        except ValueError:
            return
        self.net_giris.delete(0, "end")
        if ana > 0:
            self.net_giris.insert(0, f"{ana:.2f}".replace(".", ","))

    def _hesaplari_yukle(self, *, onceki_temizle: bool = False):
        onceki_id = None
        if not onceki_temizle:
            ad = self.hedef.get()
            if ad in self._hesap_map:
                onceki_id = self._hesap_map[ad]
        hesaplar = hedef_hesaplari_kart_bankasi(self.kk_id)
        adlar = []
        self._hesap_map.clear()
        for h in hesaplar:
            ad = f"{h['hesap_adi']} ({h['alt_hesap_turu']})"
            adlar.append(ad)
            self._hesap_map[ad] = int(h["id"])
        self.hedef["values"] = adlar
        sec = None
        if onceki_id is not None:
            for ad, hid in self._hesap_map.items():
                if hid == onceki_id:
                    sec = ad
                    break
        if sec:
            self.hedef.set(sec)
        elif adlar:
            self.hedef.set(adlar[0])
        else:
            self.hedef.set("")

    def _mevcut_listeyi_yukle(self):
        liste = NakitAvansService.liste(kredi_karti_id=self.kk_id)
        if not liste:
            self.ozet_lbl.configure(text="")
            self._geri_odeme_guncelle()
            return
        for a in liste:
            if a["durum"] == "ACIK":
                self._avans_yukle(a)
                return
        self._avans_yukle(liste[0])

    def _avans_yukle(self, a: dict):
        self._avans_id = int(a["id"])
        self._plan = []
        for t in a.get("taksitler") or []:
            self._plan.append({
                "id": t.get("id"),
                "taksit_no": t["taksit_no"],
                "yansima_tarihi": t["yansima_tarihi"],
                "faiz_valor_tarihi": t.get("faiz_valor_tarihi"),
                "son_odeme_tarihi": t.get("son_odeme_tarihi"),
                "anapara": t["anapara"],
                "faiz": t["faiz"],
                "masraf": t["masraf"],
                "vergi": t["vergi"],
                "toplam": t["toplam"],
                "durum": t.get("durum") or DURUM_PLAN,
            })
        # Form alanlarını kaynak evraktan doldur (düzenlenebilir açılış)
        self._form_doldur(a)
        self._tablo_doldur()
        oz = a.get("plan_ozeti") or {}
        self.ozet_lbl.configure(
            text=(
                f"Belge {a['belge_no']} · Net giriş {_para(a['net_giris'])} TL · "
                f"Kalan anapara {_para(a['kalan_anapara'])} TL "
                f"(ödenen {_para(a.get('odenen_anapara') or 0)} · "
                f"karta {_para(a.get('karta_aktarilan_anapara') or 0)}) · "
                f"Plan toplam {_para(oz.get('toplam_taksit') or oz.get('geri_odenecek_toplam'))} TL"
            )
        )
        self._geri_odeme_guncelle()
        if hasattr(self, "_btn_kaydet"):
            self._btn_kaydet.configure(text="Yeni avans kaydı oluşturma — taksit tutarını kullanın")

    def _form_doldur(self, a: dict):
        def _yaz(entry: ttk.Entry, metin: str):
            entry.delete(0, "end")
            if metin is not None and metin != "":
                entry.insert(0, metin)

        it = a.get("islem_tarihi")
        _yaz(
            self.islem_tarihi,
            it.strftime("%d.%m.%Y") if hasattr(it, "strftime") else str(it or ""),
        )
        _yaz(self.anapara, f"{Decimal(str(a.get('anapara') or 0)):.2f}".replace(".", ","))
        _yaz(
            self.faiz_orani,
            f"{Decimal(str(a.get('aylik_faiz_orani') or 0)):.2f}".rstrip("0").rstrip(".").replace(".", ",")
            or "0",
        )
        _yaz(self.taksit_sayisi, str(int(a.get("taksit_sayisi") or 1)))
        iy = a.get("ilk_yansima_tarihi")
        _yaz(
            self.ilk_yansima,
            iy.strftime("%d.%m.%Y") if hasattr(iy, "strftime") else str(iy or ""),
        )
        _yaz(self.net_giris, f"{Decimal(str(a.get('net_giris') or 0)):.2f}".replace(".", ","))
        self._net_elle = True
        _yaz(self.kul_masraf, f"{Decimal(str(a.get('kullandirim_masraf') or 0)):.2f}".replace(".", ","))
        _yaz(self.kul_vergi, f"{Decimal(str(a.get('kullandirim_vergi') or 0)):.2f}".replace(".", ","))
        _yaz(self.aciklama, a.get("aciklama") or "")
        # Eşit taksit varsa banka tutarı alanını doldur
        aktif = [t for t in self._plan if (t.get("durum") or "") != DURUM_IPTAL]
        if aktif:
            toplamlar = {Decimal(str(t["toplam"])) for t in aktif}
            if len(toplamlar) == 1:
                _yaz(self.banka_taksit, f"{next(iter(toplamlar)):.2f}".replace(".", ","))
        hedef_id = a.get("hedef_hesap_id")
        if hedef_id is not None:
            self._hesaplari_yukle()
            for ad, hid in self._hesap_map.items():
                if int(hid) == int(hedef_id):
                    self.hedef.set(ad)
                    break
        # Kaynak evrakta kart değişmesin
        try:
            self.kart_cb.configure(state="disabled")
        except tk.TclError:
            pass

    def _form_plan(self) -> list[dict]:
        from database.finans_service import FinansService

        kart = FinansService.kredi_karti_getir(self.kk_id)
        ana = _decimal_oku(self.anapara.get(), "Anapara")
        n = int(_decimal_oku(self.taksit_sayisi.get(), "Taksit sayısı"))
        banka_ham = (self.banka_taksit.get() or "").strip()
        sabit = (
            _decimal_oku(banka_ham, "Banka taksit tutarı")
            if banka_ham
            else None
        )
        return plan_hesapla(
            anapara=ana,
            aylik_faiz_orani=_decimal_oku(self.faiz_orani.get(), "Faiz oranı", sifir_ok=True),
            taksit_sayisi=n,
            kullandirim_tarihi=_tarih_oku(self.islem_tarihi.get(), "İşlem tarihi"),
            ilk_yansima_tarihi=_tarih_oku(self.ilk_yansima.get(), "İlk yansıma"),
            toplam_masraf=_decimal_oku(self.plan_masraf.get(), "Plan masrafı", sifir_ok=True),
            toplam_vergi=_decimal_oku(self.plan_vergi.get(), "Plan vergisi", sifir_ok=True),
            kart=kart,
            sabit_taksit_tutari=sabit,
        )

    def _plan_hesapla(self):
        try:
            self._plan = self._form_plan()
            for p in self._plan:
                p["durum"] = DURUM_PLAN
            self._tablo_doldur()
            oz = plan_ozeti(self._plan, _decimal_oku(self.anapara.get(), "Anapara"))
            if not self._net_elle:
                self.net_giris.delete(0, "end")
                self.net_giris.insert(0, f"{oz['anapara']:.2f}".replace(".", ","))
            try:
                net = _decimal_oku(self.net_giris.get(), "Net giriş", sifir_ok=True)
            except ValueError:
                net = oz["anapara"]
            self.ozet_lbl.configure(
                text=(
                    f"Net hesaba geçecek: {_para(net)} TL · "
                    f"Plan anapara {_para(oz['plan_anapara'])} "
                    f"(fark {_para(oz['anapara_fark'])}) · "
                    f"Faiz {_para(oz['toplam_faiz'])} · "
                    f"Geri ödenecek {_para(oz['geri_odenecek_toplam'])}"
                )
            )
            self._geri_odeme_guncelle()
        except Exception as exc:
            messagebox.showerror("Plan", str(exc), parent=self)

    @staticmethod
    def _tarih_goster(v) -> str:
        if v is None or v == "":
            return "—"
        if hasattr(v, "strftime"):
            return v.strftime("%d.%m.%Y")
        return str(v)

    def _tablo_doldur(self):
        self.tablo.delete(*self.tablo.get_children())
        for p in self._plan:
            self.tablo.insert(
                "",
                "end",
                iid=str(p.get("id") or f"p{p['taksit_no']}"),
                values=(
                    p["taksit_no"],
                    self._tarih_goster(p.get("yansima_tarihi")),
                    self._tarih_goster(p.get("faiz_valor_tarihi")),
                    self._tarih_goster(p.get("son_odeme_tarihi")),
                    _para(p["anapara"]),
                    _para(p["faiz"]),
                    _para(p["masraf"]),
                    _para(p["vergi"]),
                    _para(p["toplam"]),
                    p.get("durum") or DURUM_PLAN,
                ),
            )
        self._geri_odeme_guncelle()

    def _geri_odeme_guncelle(self):
        top = Decimal("0")
        for p in self._plan:
            if (p.get("durum") or "") == DURUM_IPTAL:
                continue
            try:
                top += Decimal(str(p.get("toplam") or 0))
            except (InvalidOperation, TypeError):
                pass
        self.geri_lbl.configure(text=f"Geri Ödenecek Toplam: {_para(top)} TL")

    def _kaydet(self):
        # Mevcut kaynak evrakta yeniden kaydet = mükerrer NAV/giriş riski
        if self._avans_id:
            messagebox.showinfo(
                "Nakit Avans",
                "Bu belge zaten kayıtlı.\n"
                "Taksit tutarını değiştirmek için «Taksit tutarını değiştir» kullanın.\n"
                "Yeni nakit avans / kasa girişi oluşturulmaz.",
                parent=self,
            )
            return
        try:
            if not self._plan:
                self._plan_hesapla()
            hedef_ad = self.hedef.get()
            if hedef_ad not in self._hesap_map:
                raise ValueError("Hedef hesap seçin (kart bankasının MEVDUAT / KMH).")

            def tr_para(x):
                s = str(x).strip()
                if "," in s:
                    s = s.replace(".", "").replace(",", ".")
                return s

            manuel = []
            for iid in self.tablo.get_children():
                v = self.tablo.item(iid, "values")
                manuel.append({
                    "anapara": tr_para(v[4]),
                    "faiz": tr_para(v[5]),
                    "masraf": tr_para(v[6]),
                    "vergi": tr_para(v[7]),
                    "yansima_tarihi": v[1],
                    "faiz_valor_tarihi": None if v[2] in ("—", "", None) else v[2],
                    "son_odeme_tarihi": None if v[3] in ("—", "", None) else v[3],
                })

            net_metin = (self.net_giris.get() or "").strip()
            net_val = (
                _decimal_oku(net_metin, "Net giriş")
                if net_metin
                else _decimal_oku(self.anapara.get(), "Anapara")
            )

            banka_ham = (self.banka_taksit.get() or "").strip()
            # Manuel tablodaki satırlar banka planını taşır; sabit yalnızca boş planda
            a = NakitAvansService.kaydet(
                kredi_karti_id=self.kk_id,
                islem_tarihi=_tarih_oku(self.islem_tarihi.get(), "İşlem tarihi"),
                anapara=_decimal_oku(self.anapara.get(), "Anapara"),
                hedef_hesap_id=self._hesap_map[hedef_ad],
                aylik_faiz_orani=_decimal_oku(self.faiz_orani.get(), "Faiz", sifir_ok=True),
                taksit_sayisi=int(_decimal_oku(self.taksit_sayisi.get(), "Taksit")),
                ilk_yansima_tarihi=_tarih_oku(self.ilk_yansima.get(), "İlk yansıma"),
                aciklama=self.aciklama.get(),
                net_giris=net_val,
                kullandirim_masraf=_decimal_oku(self.kul_masraf.get(), "Kul. ücreti", sifir_ok=True),
                kullandirim_vergi=_decimal_oku(self.kul_vergi.get(), "Kul. vergi", sifir_ok=True),
                plan_masraf=_decimal_oku(self.plan_masraf.get(), "Plan masraf", sifir_ok=True),
                plan_vergi=_decimal_oku(self.plan_vergi.get(), "Plan vergi", sifir_ok=True),
                manuel_plan=manuel,
                sabit_taksit_tutari=(
                    _decimal_oku(banka_ham, "Banka taksit tutarı") if banka_ham and not manuel else None
                ),
            )
            messagebox.showinfo(
                "Nakit Avans",
                f"Kaydedildi.\nBelge: {a['belge_no']}\nNet giriş: {_para(a['net_giris'])} TL",
                parent=self,
            )
            self._avans_yukle(a)
        except Exception as exc:
            messagebox.showerror("Nakit Avans", str(exc), parent=self)

    def _secili_satir(self) -> dict | None:
        sec = self.tablo.selection()
        if not sec:
            return None
        iid = sec[0]
        try:
            tid = int(iid)
            for p in self._plan:
                if p.get("id") == tid:
                    return p
        except ValueError:
            pass
        # Kayıtsız plan satırı (pN)
        for p in self._plan:
            if str(p.get("id") or f"p{p['taksit_no']}") == iid:
                return p
        return None

    def _secili_taksit_id(self) -> int | None:
        p = self._secili_satir()
        if not p:
            return None
        try:
            return int(p["id"])
        except (KeyError, TypeError, ValueError):
            return None

    def _karta_isle(self):
        tid = self._secili_taksit_id()
        if not tid:
            messagebox.showinfo("Karta işle", "Kayıtlı bir taksit seçin (önce avansı kaydedin).", parent=self)
            return
        try:
            NakitAvansService.taksit_karta_isle(tid)
            messagebox.showinfo("Karta işle", "Taksit karta işlendi.", parent=self)
            self._mevcut_listeyi_yukle()
        except Exception as exc:
            messagebox.showerror("Karta işle", str(exc), parent=self)

    def _gider_fisini_ac(self):
        p = self._secili_satir()
        if not p:
            messagebox.showinfo("Gider Fişi", "Taksit seçin.", parent=self)
            return
        belge = (
            (p.get("faiz_gider_belge_no") or "").strip()
            or (p.get("masraf_gider_belge_no") or "").strip()
            or (p.get("vergi_gider_belge_no") or "").strip()
            or (p.get("kk_hareket_belge_no") or "").strip()
        )
        if not belge:
            messagebox.showinfo(
                "Gider Fişi",
                "Bu taksitte gider fişi yok. Önce karta işleyin (faiz/masraf oluşur).",
                parent=self,
            )
            return
        from kredi_gider_fisi_ui import kredi_gider_fisini_ac

        kredi_gider_fisini_ac(self, gider_belge_no=belge, odeme_belge_no=belge)

    def _taksit_tutari_degistir(self):
        """Yeni taksit tutarı → kapsam (tek/tüm/vazgeç) → önizleme → tek transaction."""
        if not self._avans_id:
            messagebox.showinfo(
                "Taksit tutarı",
                "Önce avansı kaydedin; ardından taksit tutarını değiştirebilirsiniz.",
                parent=self,
            )
            return
        p = self._secili_satir()
        if not p or not p.get("id"):
            messagebox.showinfo("Taksit tutarı", "Kayıtlı bir taksit seçin.", parent=self)
            return
        tid = int(p["id"])
        eski_top = Decimal(str(p.get("toplam") or 0))

        dlg = tk.Toplevel(self)
        dlg.title(f"Taksit tutarını değiştir — T{p.get('taksit_no')}")
        dlg.transient(self)
        dlg.grab_set()
        ttk.Label(dlg, text=f"Mevcut toplam: {_para(eski_top)} TL").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(10, 4)
        )
        ttk.Label(dlg, text="Yeni taksit tutarı (TL)").grid(row=1, column=0, sticky="w", padx=10, pady=4)
        tutar_e = ttk.Entry(dlg, width=18)
        tutar_e.grid(row=1, column=1, sticky="w", padx=10, pady=4)
        tutar_e.insert(0, f"{eski_top:.2f}".replace(".", ","))
        ttk.Label(
            dlg,
            text="Bileşenler (anapara/faiz/masraf/vergi) her taksidin kendi oranına göre dağıtılır.",
            foreground="#64748b",
            wraplength=420,
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=10, pady=4)

        def vazgec():
            dlg.destroy()

        def kapsam_sec(kapsam: str):
            try:
                yeni = _decimal_oku(tutar_e.get(), "Yeni taksit tutarı")
            except ValueError as exc:
                messagebox.showerror("Taksit tutarı", str(exc), parent=dlg)
                return
            if yeni == eski_top and kapsam == KAPSAM_TEK:
                messagebox.showinfo("Taksit tutarı", "Tutar değişmedi.", parent=dlg)
                return
            try:
                oniz = NakitAvansService.taksit_tutari_onizle(
                    avans_id=int(self._avans_id),
                    taksit_id=tid,
                    yeni_tutar=yeni,
                    kapsam=kapsam,
                )
            except Exception as exc:
                messagebox.showerror("Önizleme", str(exc), parent=dlg)
                return
            dlg.destroy()
            self._taksit_tutari_onayla(oniz)

        btn = ttk.Frame(dlg)
        btn.grid(row=3, column=0, columnspan=2, pady=12)
        ttk.Button(btn, text="Sadece bu taksidi değiştir", command=lambda: kapsam_sec(KAPSAM_TEK)).pack(
            side="left", padx=4
        )
        ttk.Button(btn, text="Tüm taksitlere uygula", command=lambda: kapsam_sec(KAPSAM_TUM)).pack(
            side="left", padx=4
        )
        ttk.Button(btn, text="Vazgeç", command=vazgec).pack(side="left", padx=4)

    def _taksit_tutari_onayla(self, oniz: dict):
        engeller = oniz.get("engeller") or []
        degisecek = oniz.get("degisecek") or []
        satirlar = []
        for d in degisecek:
            e, y = d["eski"], d["yeni"]
            satirlar.append(
                f"T{d['taksit_no']} ({d['durum']}): {_para(e['toplam'])} → {_para(y['toplam'])}\n"
                f"  A {_para(e['anapara'])}→{_para(y['anapara'])} · "
                f"F {_para(e['faiz'])}→{_para(y['faiz'])} · "
                f"M {_para(e['masraf'])}→{_para(y['masraf'])} · "
                f"V {_para(e['vergi'])}→{_para(y['vergi'])}"
            )
        engel_metin = ""
        if engeller:
            engel_metin = "\n\nDeğiştirilemeyen:\n" + "\n".join(
                f"T{e['taksit_no']}: {e['neden']}" for e in engeller
            )
        oz_o = oniz.get("plan_ozeti_once") or {}
        oz_s = oniz.get("plan_ozeti_sonra") or {}
        mesaj = (
            f"Belge {oniz.get('belge_no')} · kapsam={oniz.get('kapsam')}\n"
            f"Yeni tutar: {_para(oniz.get('yeni_tutar'))} TL\n"
            f"Değişecek: {len(degisecek)} taksit (sayı/vadeler korunur)\n"
            f"Plan toplam: {_para(oz_o.get('toplam_taksit'))} → {_para(oz_s.get('toplam_taksit'))}\n"
            f"Plan anapara (bileşen): {_para(oz_o.get('plan_anapara'))} → {_para(oz_s.get('plan_anapara'))}\n\n"
            + ("\n".join(satirlar) if satirlar else "(değişecek satır yok)")
            + engel_metin
            + "\n\nKaydedilsin mi?"
        )
        if engeller and oniz.get("kapsam") == KAPSAM_TUM:
            messagebox.showerror(
                "Tüm taksitler",
                "Tüm taksitlere uygulama engellendi — değiştirilemeyen kayıtlar var."
                + engel_metin,
                parent=self,
            )
            return
        if not degisecek:
            messagebox.showerror(
                "Taksit tutarı",
                "Değişecek taksit yok." + engel_metin,
                parent=self,
            )
            return
        if not messagebox.askyesno("Önizleme — kaydet", mesaj, parent=self):
            return
        try:
            a = NakitAvansService.taksit_tutari_uygula(
                avans_id=int(oniz["avans_id"]),
                taksit_id=int(oniz["secili_taksit_id"]),
                yeni_tutar=oniz["yeni_tutar"],
                kapsam=oniz["kapsam"],
                onay_anahtari=oniz.get("onay_anahtari"),
            )
            messagebox.showinfo(
                "Taksit tutarı",
                f"Güncellendi.\nBelge: {a['belge_no']}\n"
                f"Değişen: {a.get('taksit_tutari_islem', {}).get('degisen_adet')} taksit",
                parent=self,
            )
            self._avans_yukle(a)
        except Exception as exc:
            messagebox.showerror("Taksit tutarı", str(exc), parent=self)

    def _duzenle(self):
        p = self._secili_satir()
        if not p:
            messagebox.showinfo("Düzenle", "Düzenlenecek taksit seçin.", parent=self)
            return
        tid = p.get("id")
        dlg = tk.Toplevel(self)
        dlg.title(f"Taksit düzenle #{tid or p.get('taksit_no')}")
        dlg.transient(self)
        dlg.grab_set()
        alanlar = {}
        for i, (ad, et) in enumerate((
            ("anapara", "Anapara"),
            ("faiz", "Faiz"),
            ("masraf", "Masraf"),
            ("vergi", "Vergi"),
            ("yansima", "Karta yansıma (gg.aa.yyyy)"),
            ("faiz_valor", "Faiz valörü (gg.aa.yyyy)"),
            ("son_odeme", "Son ödeme (gg.aa.yyyy)"),
        )):
            ttk.Label(dlg, text=et).grid(row=i, column=0, sticky="w", padx=8, pady=4)
            e = ttk.Entry(dlg, width=18)
            e.grid(row=i, column=1, padx=8, pady=4)
            alanlar[ad] = e
        for ad in ("anapara", "faiz", "masraf", "vergi"):
            alanlar[ad].insert(0, str(p.get(ad) or "0"))
        for ad, key in (
            ("yansima", "yansima_tarihi"),
            ("faiz_valor", "faiz_valor_tarihi"),
            ("son_odeme", "son_odeme_tarihi"),
        ):
            tv = p.get(key)
            if tv:
                alanlar[ad].insert(
                    0, tv.strftime("%d.%m.%Y") if hasattr(tv, "strftime") else str(tv)
                )

        def kaydet():
            try:
                ana = _decimal_oku(alanlar["anapara"].get(), "Anapara", sifir_ok=True)
                fz = _decimal_oku(alanlar["faiz"].get(), "Faiz", sifir_ok=True)
                ms = _decimal_oku(alanlar["masraf"].get(), "Masraf", sifir_ok=True)
                vg = _decimal_oku(alanlar["vergi"].get(), "Vergi", sifir_ok=True)
                kw = dict(anapara=ana, faiz=fz, masraf=ms, vergi=vg)
                ys = (alanlar["yansima"].get() or "").strip()
                fv = (alanlar["faiz_valor"].get() or "").strip()
                ss = (alanlar["son_odeme"].get() or "").strip()
                if ys:
                    kw["yansima_tarihi"] = datetime.strptime(ys, "%d.%m.%Y").date()
                if fv:
                    kw["faiz_valor_tarihi"] = datetime.strptime(fv, "%d.%m.%Y").date()
                if ss:
                    kw["son_odeme_tarihi"] = datetime.strptime(ss, "%d.%m.%Y").date()
                if tid:
                    NakitAvansService.taksit_duzenle(int(tid), **kw)
                    dlg.destroy()
                    yen = NakitAvansService.getir(int(self._avans_id)) if self._avans_id else None
                    if yen:
                        self._avans_yukle(yen)
                    else:
                        self._mevcut_listeyi_yukle()
                else:
                    p.update(kw)
                    p["toplam"] = ana + fz + ms + vg
                    dlg.destroy()
                    self._tablo_doldur()
            except Exception as exc:
                messagebox.showerror("Düzenle", str(exc), parent=dlg)

        ttk.Button(dlg, text="Kaydet", command=kaydet).grid(row=7, column=0, columnspan=2, pady=10)
        ttk.Label(
            dlg,
            text="Toplam tutarı orantılı değiştirmek için «Taksit tutarını değiştir» kullanın.",
            foreground="#64748b",
            wraplength=320,
        ).grid(row=8, column=0, columnspan=2, padx=8, pady=(0, 8))

    def _sil(self):
        tid = self._secili_taksit_id()
        if not tid:
            messagebox.showinfo("Sil", "Kayıtlı taksit seçin.", parent=self)
            return
        if not messagebox.askyesno("Sil", "Seçili taksit silinsin / iptal edilsin mi?", parent=self):
            return
        try:
            NakitAvansService.taksit_sil(tid)
            self._mevcut_listeyi_yukle()
        except Exception as exc:
            messagebox.showerror("Sil", str(exc), parent=self)
