"""Gider fişi — kasa/banka veya kredi kartıyla ödeme; kartta karşı cari opsiyonel; hizmet kartı zorunlu."""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from tkinter import messagebox, ttk

from database.finans_service import FinansService
from database.models.hizmet import gider_sinifi_etiket
from database.satis_siparisi_service import decimal
from ui_takvim import tarih_alani
from database.turkce_normalize import turkce_normalize


def _para(tutar):
    return f"{float(tutar or 0):,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")


def _tutar_sayi(tutar) -> str:
    """Yalnız sayısal TR biçim (para birimi ayrı sütunda)."""
    try:
        from decimal import Decimal

        d = Decimal(str(tutar if tutar is not None else 0))
    except Exception:
        d = 0
    return f"{float(d):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih(t):
    return t.strftime("%d.%m.%Y") if t else ""


def _hesap_etiket(h, bakiye_goster=False):
    if not h:
        return ""
    alt = (h.alt_hesap_turu or "").replace("_", " ")
    if (h.hesap_turu or "").upper() == "KASA":
        etiket = f"Kasa — {h.hesap_adi}"
    else:
        etiket = f"{h.hesap_adi}" + (f" ({alt})" if alt else "")
    if bakiye_goster:
        etiket = f"{etiket}  ({_para(FinansService.bakiye(h))})"
    return etiket


class GiderFisiDialog(tk.Toplevel):
    """Cari hesabı olmayan gider fişi; hizmet kartı + ödeme hesabı."""

    def __init__(self, parent, finans_hesap_id=None):
        super().__init__(parent)
        self.result = None
        self.hizmet_id = None
        self.title("Gider Fişi")
        self.geometry("620x440")
        self.minsize(560, 400)
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)

        hesaplar = FinansService.gider_fisi_odeme_hesaplari()
        self.hesap_map = {_hesap_etiket(h, bakiye_goster=True): h for h in hesaplar}
        self._tum_etiketler = list(self.hesap_map)

        form = ttk.Frame(self, padding=14)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)

        self.girdiler = {}
        tarih_alani(
            form,
            0,
            "Tarih *",
            "tarih",
            date.today().strftime("%d.%m.%Y"),
            self.girdiler,
        )

        self.form = form
        ttk.Label(form, text="Ödeme yöntemi *").grid(row=0, column=2, sticky="e", padx=(16, 4))
        self.yontem = tk.StringVar(value="HESAP")
        yontem = ttk.Frame(form)
        yontem.grid(row=0, column=3, sticky="w")
        ttk.Radiobutton(yontem, text="Kasa / banka", value="HESAP", variable=self.yontem,
                        command=self._yontem_degisti).pack(side="left")
        ttk.Radiobutton(yontem, text="Kredi kartı", value="KART", variable=self.yontem,
                        command=self._yontem_degisti).pack(side="left", padx=(8, 0))
        self.kart_paneli = None

        self.hesap_etiketi = ttk.Label(form, text="Ödeme hesabı *")
        self.hesap_etiketi.grid(row=1, column=0, sticky="nw", padx=4, pady=6)
        hesap_cerceve = ttk.Frame(form)
        hesap_cerceve.grid(row=1, column=1, columnspan=3, sticky="ew", padx=4, pady=6)
        self.hesap_cerceve = hesap_cerceve
        hesap_cerceve.columnconfigure(0, weight=1)
        self.hesap_var = tk.StringVar()
        self.hesap_combo = ttk.Combobox(
            hesap_cerceve,
            textvariable=self.hesap_var,
            values=self._tum_etiketler,
            width=48,
        )
        self.hesap_combo.grid(row=0, column=0, sticky="ew")
        self.hesap_combo.bind("<KeyRelease>", self._hesap_filtrele)
        ttk.Label(
            hesap_cerceve,
            text="Aramak için kasa/banka adından en az 3 harf yazın.",
            foreground="#555",
            font=("Segoe UI", 8),
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        if finans_hesap_id:
            for etiket, h in self.hesap_map.items():
                if h.id == int(finans_hesap_id):
                    self.hesap_var.set(etiket)
                    break
        elif self.hesap_map:
            self.hesap_combo.current(0)

        ttk.Label(form, text="Gider hizmeti *").grid(row=2, column=0, sticky="w", padx=4, pady=6)
        hz = ttk.Frame(form)
        hz.grid(row=2, column=1, columnspan=3, sticky="ew", padx=4, pady=6)
        self.hizmet_lbl = ttk.Label(hz, text="— seçilmedi —", width=36)
        self.hizmet_lbl.pack(side="left")
        ttk.Button(hz, text="Seç", command=self.hizmet_sec).pack(side="left", padx=4)
        ttk.Button(hz, text="Yeni Kart", command=self.hizmet_yeni).pack(side="left")

        ttk.Label(form, text="Tutar *").grid(row=3, column=0, sticky="w", padx=4, pady=6)
        self.tutar = ttk.Entry(form, width=18)
        self.tutar.grid(row=3, column=1, sticky="w", padx=4, pady=6)

        ttk.Label(form, text="Açıklama").grid(row=4, column=0, sticky="nw", padx=4, pady=6)
        self.aciklama = ttk.Entry(form, width=42)
        self.aciklama.grid(row=4, column=1, columnspan=3, sticky="ew", padx=4, pady=6)
        ttk.Label(form, text="Şube *").grid(row=5, column=0, sticky="w", padx=4, pady=6)
        from sube_ui import sube_secim_hazirla

        self.sube, self._sube_map = sube_secim_hazirla(form)
        self.sube.grid(row=5, column=1, sticky="w", padx=4, pady=6)

        self._cari_bilgi_lbl = ttk.Label(
            form,
            text="Cari hesap gerekmez. Örnek: kasadan ekmek alımı → işletme gideri hizmet kartı.",
            foreground="#555",
            wraplength=420,
        )
        self._cari_bilgi_lbl.grid(row=6, column=0, columnspan=4, sticky="w", pady=(12, 0))

        self._cari_id = None
        self._secili_cari_ad = ""
        self._cari_satir = ttk.Frame(form)
        ttk.Label(self._cari_satir, text="Karşı cari (opsiyonel)").pack(side="left", padx=(0, 8))
        self._cari_entry = ttk.Entry(self._cari_satir, width=36)
        self._cari_entry.pack(side="left")
        self._cari_bakiye_lbl = ttk.Label(self._cari_satir, text="", foreground="#1E3A8A")
        self._cari_bakiye_lbl.pack(side="left", padx=(8, 0))
        from cari_arama_alani import CariAramaAlani

        self._cari_arama = CariAramaAlani(
            self,
            self._cari_entry,
            cari_turu="EVRAK",
            on_secim=self._cari_secildi,
            on_temizle=self._cari_temizle,
            secili_ad=lambda: self._secili_cari_ad,
            kayit_adi="Cari",
            min_harf=1,
            bakiye_label=self._cari_bakiye_lbl,
        )

        alt = ttk.Frame(self, padding=(14, 8))
        alt.pack(fill="x", side="bottom")
        ttk.Button(alt, text="İptal", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(alt, text="Kaydet", width=12, command=self.kaydet).pack(side="right")

    def _cari_secildi(self, cari):
        self._cari_id = int(cari.id) if cari is not None and getattr(cari, "id", None) else None
        self._secili_cari_ad = (getattr(cari, "unvan", None) or "").strip() if cari else ""
        self._cari_entry.delete(0, "end")
        if self._secili_cari_ad:
            self._cari_entry.insert(0, self._secili_cari_ad)

    def _cari_temizle(self):
        self._cari_id = None
        self._secili_cari_ad = ""

    def _form_tutari(self):
        return decimal(self.tutar.get(), "Tutar", Decimal("0.01"))

    def _form_tarihi(self):
        return datetime.strptime(self.girdiler["tarih"].get(), "%d.%m.%Y").date()

    def _yontem_degisti(self):
        kart = self.yontem.get() == "KART"
        if kart and self.kart_paneli is None:
            from gider_kart_odeme_ui import KartOdemePaneli

            self.kart_paneli = KartOdemePaneli(self.form, tutar_fn=self._form_tutari, tarih_fn=self._form_tarihi)
        if kart:
            self.hesap_etiketi.grid_remove()
            self.hesap_cerceve.grid_remove()
            self._cari_bilgi_lbl.configure(
                text="Kartla giderde karşı cari opsiyoneldir; seçilirse kart ve cari ekstresinde görünür."
            )
            self._cari_satir.grid(row=7, column=0, columnspan=4, sticky="ew", padx=4, pady=(4, 0))
            self.kart_paneli.grid(row=8, column=0, columnspan=4, sticky="nsew", pady=(10, 0))
            self.form.rowconfigure(8, weight=1)
            self.geometry("800x860")
        else:
            if self.kart_paneli is not None:
                self.kart_paneli.grid_remove()
            self._cari_satir.grid_remove()
            self._cari_bilgi_lbl.configure(
                text="Cari hesap gerekmez. Örnek: kasadan ekmek alımı → işletme gideri hizmet kartı."
            )
            self.hesap_etiketi.grid()
            self.hesap_cerceve.grid()
            self.geometry("620x440")

    def _hesap_filtrele(self, _event=None):
        metin = self.hesap_var.get().strip()
        if not metin:
            self.hesap_combo["values"] = self._tum_etiketler
            return
        if len(metin) < 3:
            self.hesap_combo["values"] = ()
            return
        ara = turkce_normalize(metin)
        bulunan = []
        for etiket, h in self.hesap_map.items():
            ad = turkce_normalize(h.hesap_adi or "")
            if ara in ad or ara in turkce_normalize(etiket):
                bulunan.append(etiket)
        self.hesap_combo["values"] = bulunan

    def _hizmet_yaz(self, hizmet):
        if not hizmet:
            self.hizmet_id = None
            self.hizmet_lbl.configure(text="— seçilmedi —")
            return
        self.hizmet_id = hizmet.id
        sinif = gider_sinifi_etiket(hizmet.gider_sinifi)
        self.hizmet_lbl.configure(
            text=f"{hizmet.hizmet_kodu} — {hizmet.hizmet_adi} ({sinif})"
        )

    def hizmet_sec(self):
        from hizmet_fatura_ui import HizmetSecDialog

        dlg = HizmetSecDialog(self, "GIDER")
        self.wait_window(dlg)
        if dlg.result:
            self._hizmet_yaz(dlg.result)

    def hizmet_yeni(self):
        from gelir_gider_ui import HizmetKartiDialog

        dlg = HizmetKartiDialog(self, hizmet_turu="GIDER")
        self.wait_window(dlg)
        if dlg.result:
            self._hizmet_yaz(dlg.result)

    def kaydet(self):
        if self.yontem.get() == "KART":
            self._kartla_kaydet()
            return
        try:
            hesap = self.hesap_map.get(self.hesap_var.get())
            if not hesap:
                raise ValueError("Ödeme hesabı seçin.")
            if not self.hizmet_id:
                raise ValueError("Gider hizmet kartı seçin.")
            tarih = datetime.strptime(self.girdiler["tarih"].get(), "%d.%m.%Y").date()
            tutar = decimal(self.tutar.get(), "Tutar", Decimal("0.01"))
            self.result = FinansService.gider_fisi_kaydet(
                {
                    "tarih": tarih,
                    "finans_hesap_id": hesap.id,
                    "hizmet_id": self.hizmet_id,
                    "tutar": tutar,
                    "aciklama": self.aciklama.get().strip() or None,
                    "sube_id": self._sube_map.get(self.sube.get()),
                }
            )
        except ValueError as hata:
            messagebox.showerror("Gider fişi", str(hata), parent=self)
            return
        messagebox.showinfo(
            "Kaydedildi",
            f"{self.result.belge_no} — {_para(self.result.tutar)}",
            parent=self,
        )
        self.destroy()

    def _kartla_kaydet(self):
        from database import gider_kart_odeme_service as gk
        from gider_kart_odeme_ui import sonuc_metni

        try:
            if not self.hizmet_id:
                raise ValueError("Gider hizmet kartı seçin.")
            sonuc = gk.kart_ile_ode(
                **self.kart_paneli.veri(),
                islem_tarihi=self._form_tarihi(),
                gider_tutari=self._form_tutari(),
                hizmet_id=self.hizmet_id,
                kaynak={"tur": gk.KAYNAK_GIDER_FISI},
                aciklama=self.aciklama.get().strip(),
                sube_id=self._sube_map.get(self.sube.get()),
                cari_id=int(self._cari_id) if self._cari_id else None,
            )
        except (ValueError, PermissionError) as hata:
            messagebox.showerror("Gider fişi — kredi kartı", str(hata), parent=self)
            return
        self.result = sonuc
        messagebox.showinfo("Kaydedildi", sonuc_metni(sonuc), parent=self)
        self.destroy()


class GiderFisiDuzenleDialog(tk.Toplevel):
    """Mevcut gider fişini aynı kimlikle düzenler; kart ödeme tutarını değiştirmez."""

    def __init__(self, parent, fisi_id: int):
        super().__init__(parent)
        self.result = None
        self.fisi_id = int(fisi_id)
        self.hizmet_id = None
        fis = FinansService.gider_fisi_getir(self.fisi_id)
        if not fis:
            messagebox.showerror("Gider fişi", "Fiş bulunamadı.", parent=parent)
            self.destroy()
            return
        if (fis.durum or "") == "IPTAL":
            messagebox.showerror("Gider fişi", "İptal edilmiş fiş düzenlenemez.", parent=parent)
            self.destroy()
            return
        self.title(f"Gider Fişi Düzenle — {fis.belge_no}")
        self.geometry("560x360")
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)

        form = ttk.Frame(self, padding=14)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)
        self.girdiler = {}
        tarih_alani(
            form,
            0,
            "Tarih *",
            "tarih",
            fis.tarih.strftime("%d.%m.%Y") if fis.tarih else date.today().strftime("%d.%m.%Y"),
            self.girdiler,
        )
        ttk.Label(form, text="Belge no").grid(row=1, column=0, sticky="w", padx=4, pady=6)
        ttk.Label(form, text=fis.belge_no).grid(row=1, column=1, sticky="w", padx=4, pady=6)

        ttk.Label(form, text="Gider hizmeti *").grid(row=2, column=0, sticky="w", padx=4, pady=6)
        hz = ttk.Frame(form)
        hz.grid(row=2, column=1, sticky="ew", padx=4, pady=6)
        self.hizmet_lbl = ttk.Label(hz, text="—", width=36)
        self.hizmet_lbl.pack(side="left")
        ttk.Button(hz, text="Seç", command=self.hizmet_sec).pack(side="left", padx=4)
        if fis.hizmet:
            self.hizmet_id = fis.hizmet.id
            sinif = gider_sinifi_etiket(fis.hizmet.gider_sinifi)
            self.hizmet_lbl.configure(
                text=f"{fis.hizmet.hizmet_kodu} — {fis.hizmet.hizmet_adi} ({sinif})"
            )

        ttk.Label(form, text="Tutar *").grid(row=3, column=0, sticky="w", padx=4, pady=6)
        self.tutar = ttk.Entry(form, width=18)
        self.tutar.grid(row=3, column=1, sticky="w", padx=4, pady=6)
        self.tutar.insert(0, f"{float(fis.tutar):.2f}".replace(".", ","))
        ttk.Label(
            form,
            text="Kart ödemesi tutarı bu ekrandan değişmez. Tutar ≥ mahsup olmalıdır.",
            foreground="#555",
            wraplength=400,
        ).grid(row=4, column=0, columnspan=2, sticky="w", padx=4)

        ttk.Label(form, text="Açıklama").grid(row=5, column=0, sticky="nw", padx=4, pady=6)
        self.aciklama = ttk.Entry(form, width=42)
        self.aciklama.grid(row=5, column=1, sticky="ew", padx=4, pady=6)
        if fis.aciklama:
            self.aciklama.insert(0, fis.aciklama)

        self._bagli_kko = (fis.bagli_belge_no or "").strip()
        if not self._bagli_kko:
            from database.gider_kart_odeme_service import gider_baglanti_ozeti

            oz = gider_baglanti_ozeti(gider_fisi_id=int(fis.id)) or {}
            self._bagli_kko = (oz.get("kk_odeme_belge") or "").strip()
        self._cari_id = None
        self._secili_cari_ad = ""
        if self._bagli_kko:
            ttk.Label(
                form,
                text=f"Bağlı ödeme: {self._bagli_kko}",
                foreground="#334155",
            ).grid(row=6, column=0, columnspan=2, sticky="w", padx=4, pady=(8, 0))
            self._cari_satir = ttk.Frame(form)
            self._cari_satir.grid(row=7, column=0, columnspan=2, sticky="ew", padx=4, pady=(6, 0))
            ttk.Label(self._cari_satir, text="Karşı cari").pack(side="left", padx=(0, 8))
            self._cari_entry = ttk.Entry(self._cari_satir, width=36)
            self._cari_entry.pack(side="left")
            self._cari_bakiye_lbl = ttk.Label(self._cari_satir, text="", foreground="#1E3A8A")
            self._cari_bakiye_lbl.pack(side="left", padx=(8, 0))
            from cari_arama_alani import CariAramaAlani

            self._cari_arama = CariAramaAlani(
                self,
                self._cari_entry,
                cari_turu="EVRAK",
                on_secim=self._cari_secildi,
                on_temizle=self._cari_temizle,
                secili_ad=lambda: self._secili_cari_ad,
                kayit_adi="Cari",
                min_harf=1,
                bakiye_label=self._cari_bakiye_lbl,
            )
            ttk.Label(
                form,
                text="Cari seçilirse gider fişi o caride oluşur. Seçilmezse kayıt aynen kalır.",
                foreground="#555",
                wraplength=480,
            ).grid(row=8, column=0, columnspan=2, sticky="w", padx=4, pady=(4, 0))
            self._bagli_cariyi_yukle()
            self.geometry("640x460")

        alt = ttk.Frame(self, padding=(14, 8))
        alt.pack(fill="x", side="bottom")
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(alt, text="Kaydet", width=12, command=self.kaydet).pack(side="right")

    def _cari_secildi(self, cari):
        self._cari_id = int(cari.id) if cari is not None and getattr(cari, "id", None) else None
        self._secili_cari_ad = (getattr(cari, "unvan", None) or "").strip() if cari else ""
        self._cari_entry.delete(0, "end")
        if self._secili_cari_ad:
            self._cari_entry.insert(0, self._secili_cari_ad)

    def _cari_temizle(self):
        self._cari_id = None
        self._secili_cari_ad = ""

    def _bagli_cariyi_yukle(self):
        if not getattr(self, "_bagli_kko", ""):
            return
        from sqlalchemy import select

        from database.database import get_session
        from database.models.cari import Cari
        from database.models.finans import KrediKartiOdeme

        with get_session() as s:
            ko = s.scalar(select(KrediKartiOdeme).where(KrediKartiOdeme.belge_no == self._bagli_kko))
            cid = int(ko.cari_id or 0) if ko is not None else 0
            cari = s.get(Cari, cid) if cid > 0 else None
            if cari is not None:
                s.expunge(cari)
        if cari is not None:
            self._cari_secildi(cari)

    def hizmet_sec(self):
        from hizmet_fatura_ui import HizmetSecDialog

        dlg = HizmetSecDialog(self, "GIDER")
        self.wait_window(dlg)
        if dlg.result:
            h = dlg.result
            self.hizmet_id = h.id
            sinif = gider_sinifi_etiket(h.gider_sinifi)
            self.hizmet_lbl.configure(text=f"{h.hizmet_kodu} — {h.hizmet_adi} ({sinif})")

    def kaydet(self):
        try:
            if not self.hizmet_id:
                raise ValueError("Gider hizmet kartı seçin.")
            tarih = datetime.strptime(self.girdiler["tarih"].get(), "%d.%m.%Y").date()
            tutar = decimal(self.tutar.get(), "Tutar", Decimal("0.01"))
            self.result = FinansService.gider_fisi_guncelle(
                self.fisi_id,
                {
                    "tarih": tarih,
                    "hizmet_id": self.hizmet_id,
                    "tutar": tutar,
                    "aciklama": self.aciklama.get().strip() or None,
                },
            )
            if self._bagli_kko and self._cari_id:
                from database.gider_kart_odeme_service import gider_kk_cari_uygula

                gider_kk_cari_uygula(
                    gider_fisi_id=self.fisi_id,
                    kk_odeme_belge_no=self._bagli_kko,
                    cari_id=int(self._cari_id),
                )
        except (ValueError, PermissionError) as hata:
            messagebox.showerror("Gider fişi", str(hata), parent=self)
            return
        messagebox.showinfo(
            "Güncellendi",
            f"{self.result.belge_no} — {_para(self.result.tutar)} (kimlik korundu)",
            parent=self,
        )
        self.destroy()


def gider_fisleri_sayfasi(app, geri_fn=None):
    """Gider fişi listesi + sütun altı filtre + tutar/PB + cari hesap."""
    from collections import defaultdict
    from decimal import Decimal

    from gelir_gider_ui import _menu_isaretle, giderler_menusu_goster
    from database.gider_fisi_liste_service import gider_fisi_liste_satirlari
    from liste_filtre_ui import (
        TIP_METIN,
        TIP_SAYI,
        TIP_TARIH,
        filtre_operatorlu_mu,
        filtre_ozet_aciklama,
        operator_filtre_eslesir,
        satir_kolon_filtre_uygun,
    )
    from sutun_alti_filtre_ui import TreeviewSutunAltiFiltre

    app._icerigi_temizle()
    _menu_isaretle(app)
    geri = geri_fn or giderler_menusu_goster

    try:
        from satis_tema import ekran_ust_cubugu, stil_uygula, treeview_stil

        stil_uygula(root=app)
        govde = ekran_ust_cubugu(
            app,
            "GİDER FİŞİ",
            alt_baslik="Başlık altı filtre · Tutar / Para Birimi ayrı · Cari Hesap",
            geri_komut=lambda: geri(app),
            geri_metin="← Geri",
        )
    except Exception:
        treeview_stil = None  # type: ignore
        govde = app.icerik
        ust = ttk.Frame(govde)
        ust.pack(fill="x")
        ttk.Label(ust, text="GİDER FİŞİ", style="Baslik.TLabel").pack(side="left")
        ttk.Button(ust, text="← Geri", command=lambda: geri(app)).pack(side="right")

    KOLONLAR = (
        "belge",
        "tarih",
        "cari",
        "hesap",
        "hizmet",
        "tutar",
        "pb",
        "durum",
        "muhasebe",
        "aciklama",
    )
    BASLIKLAR = {
        "belge": "Belge",
        "tarih": "Tarih",
        "cari": "Cari Hesap",
        "hesap": "Hesap",
        "hizmet": "Hizmet",
        "tutar": "Tutar",
        "pb": "Para Birimi",
        "durum": "Durum",
        "muhasebe": "Muhasebe",
        "aciklama": "Açıklama",
    }
    GENISLIK = {
        "belge": 110,
        "tarih": 95,
        "cari": 170,
        "hesap": 150,
        "hizmet": 200,
        "tutar": 95,
        "pb": 75,
        "durum": 70,
        "muhasebe": 120,
        "aciklama": 200,
    }
    TIPLER = {
        "belge": TIP_METIN,
        "tarih": TIP_TARIH,
        "cari": TIP_METIN,
        "hesap": TIP_METIN,
        "hizmet": TIP_METIN,
        "tutar": TIP_SAYI,
        "pb": TIP_METIN,
        "durum": TIP_METIN,
        "muhasebe": TIP_METIN,
        "aciklama": TIP_METIN,
    }

    state: dict = {
        "ham": [],
        "filtre": {},
        "siralama": None,  # (kolon, reverse)
        "satir_meta": {},  # iid -> dict
    }

    ozet_lbl = ttk.Label(govde, text="", foreground="#344054")
    ozet_lbl.pack(anchor="w", pady=(4, 0))

    cerceve = ttk.Frame(govde)
    cerceve.pack(fill="both", expand=True, pady=4)
    # row0: başlık+filtre (Evo), row1: veri, row2: xscroll
    cerceve.rowconfigure(1, weight=1)
    cerceve.columnconfigure(0, weight=1)

    from belge_liste_secim import (
        SEC_KOLON,
        BelgeListeSecim,
        belge_liste_stil,
        kolonlara_sec_ekle,
        sayac_etiket_yaz,
    )

    TREE_KOLONLAR, TREE_BASLIK_T = kolonlara_sec_ekle(KOLONLAR, [BASLIKLAR[k] for k in KOLONLAR])
    TREE_BASLIKLAR = dict(zip(TREE_KOLONLAR, TREE_BASLIK_T or ()))
    secilen_lbl = ttk.Label(govde, text="Seçilen: 0", foreground="#555555")

    # show=() → Treeview kendi başlığını çizmez; başlıklar filtre bileşeninde
    tablo = ttk.Treeview(
        cerceve,
        columns=TREE_KOLONLAR,
        show=(),
        selectmode="browse",
    )
    belge_liste_stil(tablo, root=app)
    for k in KOLONLAR:
        anchor = "e" if k == "tutar" else "w"
        tablo.column(k, width=GENISLIK[k], minwidth=48, anchor=anchor, stretch=False)

    def _siralama_tik(kolon: str):
        if kolon == SEC_KOLON:
            return
        # Yön TreeviewSutunAltiFiltre._baslik_tik içinde çevrildi
        state["siralama"] = getattr(filtre_satir, "_siralama", None) or (kolon, False)
        _doldur()

    def _set_filtre(f: dict):
        once = state.get("filtre") or {}
        yeni_f = {k: v for k, v in (f or {}).items() if k != SEC_KOLON}
        state["filtre"] = yeni_f
        if once != yeni_f and "liste_secim" in state:
            state["liste_secim"].filtre_degisti_temizle()

    filtre_satir = TreeviewSutunAltiFiltre(
        cerceve,
        tablo,
        TREE_KOLONLAR,
        kolon_tipleri=TIPLER,
        basliklar=TREE_BASLIKLAR,
        get_filtre=lambda: state["filtre"],
        set_filtre=_set_filtre,
        yenile_cb=lambda: _doldur(),
        siralama_cb=_siralama_tik,
        zaman_kolonlari=("tarih",),
        baslik_goster=True,
        secenekler={
            "pb": ["TL", "USD", "EUR"],
            "durum": ["AÇIK", "IPTAL", "KAPALI"],
            "muhasebe": [],
        },
    )
    filtre_satir.grid(row=0, column=0, sticky="ew", columnspan=1)

    y_kaydir = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
    x_kaydir = ttk.Scrollbar(cerceve, orient="horizontal")
    tablo.configure(yscrollcommand=y_kaydir.set)
    tablo.grid(row=1, column=0, sticky="nsew")
    y_kaydir.grid(row=1, column=1, sticky="ns")
    x_kaydir.grid(row=2, column=0, sticky="ew")
    filtre_satir.bagla_xscroll(x_kaydir)

    liste_secim = BelgeListeSecim(
        tablo,
        belge_turu="gider_fisi",
        host=app,
        sayac_cb=lambda n: sayac_etiket_yaz(secilen_lbl, n),
    )
    state["liste_secim"] = liste_secim
    liste_secim.bagla()
    liste_secim.sutun_alti_sec_hucresi(filtre_satir)

    def _values_from_satir(s: dict, muh: str) -> tuple:
        return (
            s["belge_no"],
            _tarih(s.get("tarih")),
            s.get("cari_etiket") or "—",
            s.get("hesap") or "—",
            s.get("hizmet") or "—",
            _tutar_sayi(s.get("tutar")),
            s.get("para_birimi") or "TL",
            s.get("durum") or "",
            muh or "",
            (s.get("aciklama") or "")[:120],
        )

    def _sirala(satirlar: list[dict]) -> list[dict]:
        from database.islem_siralama import kayitlari_sirala, zaman_yonu

        sk = state.get("siralama")
        yon = zaman_yonu(sk)
        satirlar = kayitlari_sirala(satirlar, azalan=yon is not False)
        if yon is not None:
            return satirlar
        kolon, reverse = sk
        def key(s):
            if kolon == "tarih":
                return s.get("tarih") or date.min
            if kolon == "tutar":
                return Decimal(str(s.get("tutar") or 0))
            if kolon == "belge":
                return (s.get("belge_no") or "").casefold()
            if kolon == "cari":
                return (s.get("cari_etiket") or "").casefold()
            if kolon == "hesap":
                return (s.get("hesap") or "").casefold()
            if kolon == "hizmet":
                return (s.get("hizmet") or "").casefold()
            if kolon == "pb":
                return (s.get("para_birimi") or "").casefold()
            if kolon == "durum":
                return (s.get("durum") or "").casefold()
            if kolon == "muhasebe":
                return (s.get("_muhasebe") or "").casefold()
            if kolon == "aciklama":
                return (s.get("aciklama") or "").casefold()
            return ""
        try:
            return sorted(satirlar, key=key, reverse=bool(reverse))
        except Exception:
            return satirlar

    def _cari_filtre_uygun(s: dict, fval) -> bool:
        """Cari: boş/çoklu kart gerçek idler üzerinden; metin etiket+detayda."""
        if fval is None:
            return True
        idler = {int(x) for x in (s.get("cari_idler") or [])}
        etiket = s.get("cari_etiket") or "—"
        if filtre_operatorlu_mu(fval):
            op = fval.get("op")
            if op == "bos":
                return not idler
            if op == "bos_degil":
                return bool(idler)
            if operator_filtre_eslesir(etiket, fval):
                return True
            for d in s.get("cari_detay") or []:
                if operator_filtre_eslesir(d.get("etiket") or "", fval):
                    return True
                # Kod ile arama: "KOD —" parçası
                if operator_filtre_eslesir(str(d.get("id") or ""), fval):
                    return True
            return False
        if isinstance(fval, (set, list, tuple)):
            sec = {str(x) for x in fval}
            if "—" in sec and not idler:
                return True
            if etiket in sec:
                return True
            for d in s.get("cari_detay") or []:
                if (d.get("etiket") or "") in sec:
                    return True
            return False
        return operator_filtre_eslesir(etiket, {"op": "icerir", "deger": str(fval), "tip": TIP_METIN})

    def _satir_filtre_uygun(s: dict, values: tuple, filtre: dict) -> bool:
        for kolon, fval in filtre.items():
            if kolon == "cari":
                if not _cari_filtre_uygun(s, fval):
                    return False
            elif not satir_kolon_filtre_uygun(values, KOLONLAR, {kolon: fval}):
                return False
        return True

    def _doldur():
        from muhasebe_durum_ui import toplu_durum

        from database.islem_siralama import kayitlari_sirala, olay_saatleri
        from islem_liste_sira_ui import gorunum_al, gorunum_ver

        gorunum = gorunum_al(tablo)
        onceki_isaret = set(liste_secim.isaretli)
        for item in tablo.get_children():
            tablo.delete(item)
        state["satir_meta"].clear()
        if not state["ham"]:
            ham = gider_fisi_liste_satirlari(limit=8000, sinir_gunu=True)
            saatler = olay_saatleri("gider_fisleri", [s["id"] for s in ham])
            for s in ham:
                s["islem_saati"] = saatler.get(int(s["id"]))
            state["ham"] = kayitlari_sirala(ham)[:8000]
        muhasebe = toplu_durum("gider_fisi", [int(s["id"]) for s in state["ham"]])
        for s in state["ham"]:
            s["_muhasebe"] = muhasebe.get(int(s["id"]), "")

        filtre = state["filtre"] or {}
        uygun = []
        for s in state["ham"]:
            values = _values_from_satir(s, s.get("_muhasebe") or "")
            if filtre and not _satir_filtre_uygun(s, values, filtre):
                continue
            uygun.append(s)

        uygun = _sirala(uygun)
        pb_toplam: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        for sira, s in enumerate(uygun):
            values = _values_from_satir(s, s.get("_muhasebe") or "")
            iid = str(s["id"])
            tablo.insert(
                "", "end", iid=iid,
                values=liste_secim.values_ile(iid, values),
                tags=("cift" if sira % 2 else "tek",),
            )
            state["satir_meta"][iid] = s
            pb_toplam[s.get("para_birimi") or "TL"] += Decimal(str(s.get("tutar") or 0))
        liste_secim.yenile_sonrasi_koru(onceki_isaret)
        gorunum_ver(tablo, gorunum)

        # Combobox seçenekleri (gerçek değerler)
        pb_set = sorted({(s.get("para_birimi") or "TL") for s in state["ham"]})
        dur_set = sorted({(s.get("durum") or "") for s in state["ham"] if s.get("durum")})
        muh_set = sorted(
            {str(s.get("_muhasebe") or "").strip() for s in state["ham"] if s.get("_muhasebe")}
        )
        filtre_satir.secenekleri_guncelle("pb", pb_set or ["TL"])
        filtre_satir.secenekleri_guncelle("durum", dur_set or ["AÇIK", "IPTAL"])
        filtre_satir.secenekleri_guncelle("muhasebe", muh_set)
        filtre_satir.basliklari_guncelle(state.get("siralama"))

        if not uygun and state["ham"]:
            ozet = "Sonuç yok — filtrelere uyan gider fişi bulunamadı."
        elif not uygun:
            ozet = "Kayıt yok."
        else:
            pb_parca = ", ".join(
                f"{_tutar_sayi(t)} {pb}" for pb, t in sorted(pb_toplam.items())
            ) or "0,00"
            ozet = (
                f"Gösterilen: {len(uygun)} / {len(state['ham'])} kayıt · "
                f"Toplamlar (PB ayrı): {pb_parca}"
            )
            if filtre:
                ozet += " · " + (filtre_ozet_aciklama(filtre, BASLIKLAR) or "filtre aktif")
        ozet_lbl.configure(text=ozet)
        filtre_satir.genislikleri_senkronla()

    def yenile():
        state["ham"] = []
        _doldur()

    def _secili_meta() -> dict | None:
        sec = tablo.selection()
        if not sec:
            return None
        return state["satir_meta"].get(sec[0])

    def yeni(hesap_id=None):
        dlg = GiderFisiDialog(app, finans_hesap_id=hesap_id)
        app.wait_window(dlg)
        if dlg.result:
            yenile()

    def iptal():
        meta = _secili_meta()
        if not meta:
            messagebox.showinfo("Seçim", "Bir fiş seçin.", parent=app)
            return
        from belge_onizleme_ui import gider_fisi_sil

        if gider_fisi_sil(app, gider_fisi_id=int(meta["id"])):
            yenile()

    def ac(_event=None):
        meta = _secili_meta()
        if not meta:
            messagebox.showinfo("Seçim", "Bir fiş seçin.", parent=app)
            return
        from belge_onizleme_ui import gider_fisi_onizle

        gider_fisi_onizle(app, meta["belge_no"], fis_id=int(meta["id"]))

    def bagli_alislar():
        meta = _secili_meta()
        if not meta:
            messagebox.showinfo("Seçim", "Bir fiş seçin.", parent=app)
            return
        from database.masraf_dagitim_service import KAYNAK_GIDER_FISI
        from masraf_dagitim_ui import bagli_dagitimlar_goster

        bagli_dagitimlar_goster(app, kaynak_id=int(meta["id"]), kaynak_turu=KAYNAK_GIDER_FISI)

    def muhasebe_fisi():
        meta = _secili_meta()
        if not meta:
            messagebox.showinfo("Seçim", "Bir fiş seçin.", parent=app)
            return
        from muhasebe_durum_ui import fisi_ac

        fisi_ac(app, "gider_fisi", int(meta["id"]))

    def cari_detay():
        meta = _secili_meta()
        if not meta:
            messagebox.showinfo("Seçim", "Bir fiş seçin.", parent=app)
            return
        if meta.get("cari_coklu") or len(meta.get("cari_detay") or []) > 1:
            satirlar = "\n".join(
                f"• {d.get('etiket')}" for d in (meta.get("cari_detay") or [])
            )
            messagebox.showinfo(
                "Bağlı cariler",
                f"{meta.get('belge_no')}\n\n{satirlar or '—'}",
                parent=app,
            )
        else:
            messagebox.showinfo(
                "Cari Hesap",
                f"{meta.get('belge_no')}\n\n{meta.get('cari_etiket') or '—'}",
                parent=app,
            )

    def excel_aktar():
        from tkinter import filedialog
        from datetime import date as _date

        yol = filedialog.asksaveasfilename(
            parent=app,
            defaultextension=".xlsx",
            filetypes=[("Excel", "*.xlsx")],
            initialfile=f"gider_fisleri_{_date.today().isoformat()}.xlsx",
        )
        if not yol:
            return
        try:
            from openpyxl import Workbook

            wb = Workbook()
            ws = wb.active
            ws.title = "Gider Fişleri"
            ws.append([BASLIKLAR[k] for k in KOLONLAR])
            for iid in tablo.get_children():
                meta = state["satir_meta"].get(iid) or {}
                ws.append(
                    [
                        meta.get("belge_no"),
                        _tarih(meta.get("tarih")),
                        meta.get("cari_etiket"),
                        meta.get("hesap"),
                        meta.get("hizmet"),
                        float(meta.get("tutar") or 0),
                        meta.get("para_birimi"),
                        meta.get("durum"),
                        meta.get("_muhasebe"),
                        meta.get("aciklama"),
                    ]
                )
            # Tutar sütunu sayısal
            for row in ws.iter_rows(min_row=2, min_col=6, max_col=6):
                for cell in row:
                    cell.number_format = "#,##0.00"
            wb.save(yol)
            messagebox.showinfo("Excel", f"Kaydedildi:\n{yol}", parent=app)
        except Exception as hata:
            messagebox.showerror("Excel", str(hata), parent=app)

    def pdf_aktar():
        from tkinter import filedialog
        from datetime import date as _date

        yol = filedialog.asksaveasfilename(
            parent=app,
            defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")],
            initialfile=f"gider_fisleri_{_date.today().isoformat()}.pdf",
        )
        if not yol:
            return
        try:
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.pdfgen import canvas as pdf_canvas

            c = pdf_canvas.Canvas(yol, pagesize=landscape(A4))
            w, h = landscape(A4)
            y = h - 36
            c.setFont("Helvetica-Bold", 11)
            c.drawString(36, y, "Gider Fisleri")
            y -= 16
            c.setFont("Helvetica", 8)
            c.drawString(36, y, (ozet_lbl.cget("text") or "")[:120])
            y -= 14
            bas = ["Belge", "Tarih", "Cari", "Hesap", "Tutar", "PB", "Durum"]
            c.drawString(36, y, " | ".join(bas))
            y -= 12
            for iid in tablo.get_children():
                if y < 40:
                    c.showPage()
                    y = h - 36
                meta = state["satir_meta"].get(iid) or {}
                satir = " | ".join(
                    [
                        str(meta.get("belge_no") or "")[:12],
                        _tarih(meta.get("tarih")),
                        str(meta.get("cari_etiket") or "")[:22],
                        str(meta.get("hesap") or "")[:18],
                        _tutar_sayi(meta.get("tutar")),
                        str(meta.get("para_birimi") or ""),
                        str(meta.get("durum") or ""),
                    ]
                )
                c.drawString(36, y, satir[:140])
                y -= 11
            c.save()
            messagebox.showinfo("PDF", f"Kaydedildi:\n{yol}", parent=app)
        except Exception as hata:
            messagebox.showerror("PDF", str(hata), parent=app)

    butonlar = ttk.Frame(govde)
    butonlar.pack(fill="x", pady=6)
    ttk.Button(butonlar, text="Yeni Gider Fişi", command=lambda: yeni()).pack(side="left")
    ttk.Button(butonlar, text="Belgeyi Aç", command=ac).pack(side="left", padx=4)
    ttk.Button(butonlar, text="Bağlı Alış Faturaları / Masraf Dağıt", command=bagli_alislar).pack(
        side="left", padx=4
    )
    ttk.Button(butonlar, text="Muhasebe Fişi", command=muhasebe_fisi).pack(side="left", padx=4)
    ttk.Button(butonlar, text="Cari Detay", command=cari_detay).pack(side="left", padx=4)

    def kartla_odemeler():
        from gider_kart_odeme_ui import GiderKartOdemeleriDialog

        dlg = GiderKartOdemeleriDialog(app)
        app.wait_window(dlg)
        yenile()

    ttk.Button(butonlar, text="Kartla Gider Ödemeleri", command=kartla_odemeler).pack(
        side="left", padx=4
    )
    ttk.Button(butonlar, text="Kalıcı Sil", command=iptal).pack(side="left", padx=4)
    ttk.Button(butonlar, text="Excel", command=excel_aktar).pack(side="left", padx=4)
    ttk.Button(butonlar, text="PDF", command=pdf_aktar).pack(side="left", padx=4)
    ttk.Button(
        butonlar, text="Tablo Filtrelerini Temizle", command=lambda: filtre_satir.temizle_hepsi()
    ).pack(side="left", padx=8)
    ttk.Button(butonlar, text="Yenile", command=yenile).pack(side="left")
    secilen_lbl.pack(in_=butonlar, side="left", padx=(14, 4))

    def _cift_tik(e):
        """Çift tık: satırın iid'si (fiş kimliği) ile açar; Seç kutusu açmaz."""
        if liste_secim.acma_yok_mu(e):
            return "break"
        satir = tablo.identify_row(e.y)
        if not satir:
            return "break"
        tablo.selection_set(satir)
        tablo.focus(satir)
        ac()
        return "break"

    tablo.bind("<Double-1>", _cift_tik)
    from kredi_erisim_ui import GiderKaynaklari, cubuk_bagla

    cubuk_bagla(tablo, GiderKaynaklari(lambda iid: (state["satir_meta"].get(iid) or {}).get("id")), yenile,
                kap=govde, karma=True, cift_tik=False, secimde=True, ad="gider_fisleri")

    yenile()
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: gider_fisleri_sayfasi(app, geri_fn=geri_fn))
