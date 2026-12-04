"""Mevduat/KMH gelir fişi ekranı."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
import tkinter as tk
from tkinter import messagebox, ttk

from database.finans_service import FinansService
from database.gelir_fisi_service import (
    DIGER_BANKA_GELIRI,
    FAIZ_GELIRI,
    GELIR_TURLERI,
    ISLEM_ETIKETLERI,
    ISLEM_TURLERI,
    KOMISYON_DUZELTME,
    KOMISYON_TURLERI,
    GelirFisiService,
    etiket,
)
from database.models.hizmet import gider_sinifi_etiket
from ui_takvim import tarih_alani


def _para(tutar, pb="TRY") -> str:
    try:
        sayi = float(tutar or 0)
    except (TypeError, ValueError):
        sayi = 0
    metin = f"{sayi:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{metin} {pb}"


def _iliski_yuklu(nesne, ad: str) -> bool:
    """Kapalı oturumda yüklenmemiş ilişkiyi okumadan False döner."""
    try:
        from sqlalchemy import inspect as sa_inspect

        return ad not in sa_inspect(nesne).unloaded
    except Exception:
        return False


def _kart_adi(h) -> str:
    ad = getattr(h, "banka_adi_gorunen", None) or getattr(h, "banka_adi", None) or ""
    if ad or h is None or not _iliski_yuklu(h, "banka_karti"):
        return ad or ""
    kart = h.banka_karti
    return (getattr(kart, "banka_adi", None) or "") if kart else ""


def _bakiye_guvenli(h):
    if h is None:
        return Decimal("0")
    if _iliski_yuklu(h, "hareketler"):
        return FinansService.isletme_bakiyesi(h)
    hid = getattr(h, "id", None)
    if not hid:
        return Decimal("0")
    taze = FinansService.hesap_getir(int(hid))
    return FinansService.isletme_bakiyesi(taze) if taze is not None else Decimal("0")


def _hesap_etiket(h) -> str:
    banka = _kart_adi(h)
    pb = FinansService.hesap_pb(h)
    bak = _bakiye_guvenli(h)
    ad = h.hesap_adi or "Hesap"
    onek = f"{banka} — " if banka else ""
    return f"{onek}{ad} · {pb} · bakiye {_para(bak, pb)}"


class GelirFisiDialog(tk.Toplevel):
    """Mevduat/KMH gelir fişi. Cari seçilmez."""

    def __init__(self, parent, finans_hesap_id=None, banka_karti_id=None, fisi_id=None):
        super().__init__(parent)
        self.result = None
        self.hizmet_id = None
        self.kesinti_hizmet_id = None
        self._fisi_id = int(fisi_id) if fisi_id else None
        self._istek = uuid.uuid4().hex
        self._kaydediyor = False
        self.title("Gelir Fişi — Mevcut kaydı düzenle" if fisi_id else "Gelir Fişi — Yeni kayıt")
        self.geometry("760x640")
        self.minsize(680, 560)
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)

        hesaplar = GelirFisiService.mevduat_hesaplari()
        self.hesap_map = {_hesap_etiket(h): h for h in hesaplar}
        self.form = ttk.Frame(self, padding=12)
        self.form.pack(fill="both", expand=True)
        self.form.columnconfigure(1, weight=1)
        self.girdiler = {}

        self.belge_var = tk.StringVar(value="Otomatik")
        ttk.Label(self.form, text="Belge no").grid(row=0, column=0, sticky="w", padx=4, pady=4)
        ttk.Entry(self.form, textvariable=self.belge_var, state="readonly", width=24).grid(
            row=0, column=1, sticky="w", padx=4, pady=4
        )
        tarih_alani(self.form, 1, "İşlem tarihi *", "tarih", date.today().strftime("%d.%m.%Y"), self.girdiler)

        ttk.Label(self.form, text="Banka hesabı *").grid(row=2, column=0, sticky="w", padx=4, pady=4)
        self.hesap_var = tk.StringVar()
        self.hesap_combo = ttk.Combobox(
            self.form, textvariable=self.hesap_var, values=list(self.hesap_map), state="readonly", width=62
        )
        self.hesap_combo.grid(row=2, column=1, columnspan=2, sticky="ew", padx=4, pady=4)
        self.hesap_combo.bind("<<ComboboxSelected>>", lambda _e: self._doviz_goster())

        ttk.Label(self.form, text="İşlem türü *").grid(row=3, column=0, sticky="w", padx=4, pady=4)
        self.tur_var = tk.StringVar(value=ISLEM_ETIKETLERI[FAIZ_GELIRI])
        turler = [ISLEM_ETIKETLERI[k] for k in ISLEM_TURLERI]
        self.tur_combo = ttk.Combobox(self.form, textvariable=self.tur_var, values=turler, state="readonly", width=32)
        self.tur_combo.grid(row=3, column=1, sticky="w", padx=4, pady=4)
        self.tur_combo.bind("<<ComboboxSelected>>", lambda _e: self._tur_degisti())

        ttk.Label(self.form, text="Gelir / gider kartı *").grid(row=4, column=0, sticky="w", padx=4, pady=4)
        kart = ttk.Frame(self.form)
        kart.grid(row=4, column=1, columnspan=2, sticky="ew", padx=4, pady=4)
        self.hizmet_lbl = ttk.Label(kart, text="— seçilmedi —")
        self.hizmet_lbl.pack(side="left")
        ttk.Button(kart, text="Seç", command=self.hizmet_sec).pack(side="left", padx=6)
        ttk.Button(kart, text="Yeni Kart", command=self.hizmet_yeni).pack(side="left")

        ttk.Label(self.form, text="Brüt").grid(row=5, column=0, sticky="w", padx=4, pady=4)
        self.brut = ttk.Entry(self.form, width=16)
        self.brut.grid(row=5, column=1, sticky="w", padx=4, pady=4)
        self.brut.bind("<KeyRelease>", lambda _e: self._net_hesapla())
        ttk.Label(self.form, text="Kesinti").grid(row=6, column=0, sticky="w", padx=4, pady=4)
        kes = ttk.Frame(self.form)
        kes.grid(row=6, column=1, columnspan=2, sticky="ew", padx=4, pady=4)
        self.kesinti = ttk.Entry(kes, width=16)
        self.kesinti.pack(side="left")
        self.kesinti.bind("<KeyRelease>", lambda _e: self._net_hesapla())
        self.kesinti_lbl = ttk.Label(kes, text="Kesinti kartı seçilmedi")
        self.kesinti_lbl.pack(side="left", padx=8)
        ttk.Button(kes, text="Kesinti kartı", command=self.kesinti_sec).pack(side="left")

        ttk.Label(self.form, text="Net banka girişi *").grid(row=7, column=0, sticky="w", padx=4, pady=4)
        self.tutar = ttk.Entry(self.form, width=16)
        self.tutar.grid(row=7, column=1, sticky="w", padx=4, pady=4)
        self.tutar.bind("<KeyRelease>", lambda _e: self._onizleme())

        self.kur_lbl = ttk.Label(self.form, text="Kur")
        self.kur = ttk.Entry(self.form, width=16)
        self.tl_lbl = ttk.Label(self.form, text="")
        self.kur.bind("<KeyRelease>", lambda _e: self._onizleme())

        ttk.Label(self.form, text="Açıklama").grid(row=9, column=0, sticky="w", padx=4, pady=4)
        self.aciklama = ttk.Entry(self.form, width=62)
        self.aciklama.grid(row=9, column=1, columnspan=2, sticky="ew", padx=4, pady=4)

        ttk.Label(self.form, text="Şube *").grid(row=10, column=0, sticky="w", padx=4, pady=4)
        from sube_ui import sube_secim_hazirla

        self.sube, self._sube_map = sube_secim_hazirla(self.form)
        self.sube.grid(row=10, column=1, sticky="w", padx=4, pady=4)

        ttk.Label(self.form, text="İlgili eski evrak").grid(row=11, column=0, sticky="w", padx=4, pady=4)
        self.bagli = ttk.Entry(self.form, width=32)
        self.bagli.grid(row=11, column=1, sticky="w", padx=4, pady=4)

        self.onizleme = ttk.Label(self.form, text="", foreground="#1E3A8A", wraplength=640)
        self.onizleme.grid(row=12, column=0, columnspan=3, sticky="w", padx=4, pady=(10, 0))
        ttk.Label(
            self.form,
            text="Cari hesap gerekmez. Bu fiş müşteri veya tedarikçi hareketi oluşturmaz. KMH limiti bakiyeye eklenmez.",
            foreground="#555",
            wraplength=640,
        ).grid(row=13, column=0, columnspan=3, sticky="w", padx=4, pady=(6, 0))

        alt = ttk.Frame(self, padding=(12, 8))
        alt.pack(fill="x", side="bottom")
        ttk.Button(alt, text="İptal", command=self.destroy).pack(side="right", padx=(8, 0))
        self.kaydet_btn = ttk.Button(
            alt, text="Güncelle" if fisi_id else "Kaydet", width=12, command=self.kaydet
        )
        self.kaydet_btn.pack(side="right")

        self._hesap_sec(finans_hesap_id, banka_karti_id)
        self._tur_degisti()
        if self._fisi_id:
            self._duzenleme_yukle()

    def _tur_kodu(self) -> str:
        ad = self.tur_var.get()
        for kod, et in ISLEM_ETIKETLERI.items():
            if et == ad:
                return kod
        return ""

    def _hesap_sec(self, finans_hesap_id, banka_karti_id):
        sec = None
        for et, h in self.hesap_map.items():
            if finans_hesap_id and int(h.id) == int(finans_hesap_id):
                sec = et
                break
        if sec is None and banka_karti_id:
            for et, h in self.hesap_map.items():
                if int(getattr(h, "banka_karti_id", 0) or 0) == int(banka_karti_id):
                    sec = et
                    break
        if sec is None and self.hesap_map:
            sec = next(iter(self.hesap_map))
        if sec:
            self.hesap_var.set(sec)
        self._doviz_goster()

    def _secili_hesap(self):
        return self.hesap_map.get(self.hesap_var.get())

    def _doviz_goster(self):
        hesap = self._secili_hesap()
        pb = FinansService.hesap_pb(hesap) if hesap else "TRY"
        if pb != "TRY":
            self.kur_lbl.grid(row=8, column=0, sticky="w", padx=4, pady=4)
            self.kur.grid(row=8, column=1, sticky="w", padx=4, pady=4)
            self.tl_lbl.grid(row=8, column=2, sticky="w", padx=4, pady=4)
        else:
            self.kur_lbl.grid_remove()
            self.kur.grid_remove()
            self.tl_lbl.grid_remove()
        self._onizleme()

    def _tur_degisti(self):
        kod = self._tur_kodu()
        if kod in GELIR_TURLERI:
            self.hizmet_id = None
            self.hizmet_lbl.configure(text="— gelir kartı seçin —")
        else:
            self.hizmet_id = None
            self.hizmet_lbl.configure(text="— azaltılacak gider kartı seçin —")
        self._onizleme()

    def _kart_turu(self) -> str:
        return "GELIR" if self._tur_kodu() in GELIR_TURLERI else "GIDER"

    def _hizmet_yaz(self, hizmet, *, kesinti=False):
        if kesinti:
            self.kesinti_hizmet_id = int(hizmet.id) if hizmet else None
            self.kesinti_lbl.configure(
                text=f"{hizmet.hizmet_kodu} — {hizmet.hizmet_adi}" if hizmet else "Kesinti kartı seçilmedi"
            )
            return
        if not hizmet:
            self.hizmet_id = None
            self.hizmet_lbl.configure(text="— seçilmedi —")
            return
        self.hizmet_id = int(hizmet.id)
        sinif = gider_sinifi_etiket(getattr(hizmet, "gider_sinifi", None))
        ek = f" ({sinif})" if sinif and sinif != "—" else ""
        self.hizmet_lbl.configure(text=f"{hizmet.hizmet_kodu} — {hizmet.hizmet_adi}{ek}")

    def hizmet_sec(self):
        from hizmet_fatura_ui import HizmetSecDialog

        dlg = HizmetSecDialog(self, self._kart_turu())
        self.wait_window(dlg)
        if dlg.result:
            self._hizmet_yaz(dlg.result)

    def hizmet_yeni(self):
        from gelir_gider_ui import HizmetKartiDialog

        dlg = HizmetKartiDialog(self, hizmet_turu=self._kart_turu())
        self.wait_window(dlg)
        if dlg.result:
            self._hizmet_yaz(dlg.result)

    def kesinti_sec(self):
        from hizmet_fatura_ui import HizmetSecDialog

        dlg = HizmetSecDialog(self, "GIDER")
        self.wait_window(dlg)
        if dlg.result:
            self._hizmet_yaz(dlg.result, kesinti=True)

    def _sayi(self, entry) -> Decimal | None:
        metin = (entry.get() or "").strip().replace(".", "").replace(",", ".") if False else (entry.get() or "").strip()
        if not metin:
            return None
        metin = metin.replace(" ", "")
        if "," in metin and "." in metin:
            metin = metin.replace(".", "").replace(",", ".")
        elif "," in metin:
            metin = metin.replace(",", ".")
        return Decimal(metin)

    def _net_hesapla(self):
        try:
            brut = self._sayi(self.brut)
            kesinti = self._sayi(self.kesinti) or Decimal("0")
        except Exception:
            return
        if brut is None:
            self._onizleme()
            return
        net = brut - kesinti
        self.tutar.delete(0, "end")
        self.tutar.insert(0, f"{net:.2f}".replace(".", ","))
        self._onizleme()

    def _onizleme(self):
        self._doviz_satiri()
        hesap = self._secili_hesap()
        if hesap is None:
            self.onizleme.configure(text="Mevduat/KMH hesabı seçin.")
            return
        try:
            net = self._sayi(self.tutar)
        except Exception:
            self.onizleme.configure(text="Net tutar sayı olmalıdır.")
            return
        if net is None or net <= 0:
            pb = FinansService.hesap_pb(hesap)
            bak = FinansService.isletme_bakiyesi(hesap)
            self.onizleme.configure(text=f"Mevcut bakiye {_para(bak, pb)}")
            return
        try:
            on = GelirFisiService.bakiye_onizleme(int(hesap.id), net)
        except ValueError as hata:
            self.onizleme.configure(text=str(hata))
            return
        pb = on["para_birimi"]
        self.onizleme.configure(
            text=(
                f"Mevcut bakiye {_para(on['mevcut'], pb)} → işlem sonrası {_para(on['sonraki'], pb)}"
                f"  ·  KMH limiti {_para(on['limit'], 'TRY')} (değişmez)"
                f"  ·  Kullanılan KMH {_para(on['kullanilan_once'], pb)} → {_para(on['kullanilan_sonra'], pb)}"
            )
        )

    def _doviz_satiri(self):
        hesap = self._secili_hesap()
        pb = FinansService.hesap_pb(hesap) if hesap else "TRY"
        if pb == "TRY":
            return
        try:
            net = self._sayi(self.tutar) or Decimal("0")
            kur = self._sayi(self.kur) or Decimal("0")
        except Exception:
            self.tl_lbl.configure(text="")
            return
        if kur > 0 and net > 0:
            tl = (net * kur).quantize(Decimal("0.01"))
            self.tl_lbl.configure(text=f"TL karşılığı {_para(tl)}")
        else:
            self.tl_lbl.configure(text="Kur girin")

    def _veriler(self) -> dict:
        hesap = self._secili_hesap()
        if hesap is None:
            raise ValueError("Banka hesabı seçin.")
        if not self.hizmet_id:
            raise ValueError("Gelir veya gider kartı seçin.")
        tarih = datetime.strptime(self.girdiler["tarih"].get(), "%d.%m.%Y").date()
        net = self._sayi(self.tutar)
        if net is None:
            raise ValueError("Tutar girin.")
        brut = self._sayi(self.brut)
        kesinti = self._sayi(self.kesinti)
        pb = FinansService.hesap_pb(hesap)
        kur = self._sayi(self.kur) if pb != "TRY" else Decimal("1")
        return {
            "tarih": tarih,
            "islem_turu": self._tur_kodu(),
            "finans_hesap_id": int(hesap.id),
            "hizmet_id": int(self.hizmet_id),
            "kesinti_hizmet_id": self.kesinti_hizmet_id,
            "tutar": net,
            "brut_tutar": brut,
            "kesinti_tutar": kesinti,
            "kur": kur,
            "aciklama": self.aciklama.get().strip() or None,
            "sube_id": self._sube_map.get(self.sube.get()),
            "bagli_belge_no": self.bagli.get().strip() or None,
            "istek_anahtari": self._istek,
        }

    def kaydet(self):
        if self._kaydediyor:
            return
        self._kaydediyor = True
        self.kaydet_btn.configure(state="disabled")
        try:
            veriler = self._veriler()
            if self._fisi_id:
                self.result = GelirFisiService.guncelle(self._fisi_id, veriler)
            else:
                self.result = GelirFisiService.kaydet(veriler)
        except (ValueError, PermissionError) as hata:
            messagebox.showerror("Gelir fişi", str(hata), parent=self)
            self._kaydediyor = False
            self.kaydet_btn.configure(state="normal")
            return
        except Exception as hata:
            messagebox.showerror("Gelir fişi", str(hata), parent=self)
            self._kaydediyor = False
            self.kaydet_btn.configure(state="normal")
            return
        messagebox.showinfo(
            "Kaydedildi",
            f"{self.result.belge_no} — {_para(self.result.tutar, self.result.para_birimi or 'TRY')}",
            parent=self,
        )
        self.destroy()

    def _duzenleme_yukle(self):
        fis = GelirFisiService.getir(self._fisi_id)
        if fis is None:
            raise ValueError("Gelir fişi bulunamadı.")
        self.belge_var.set(fis.belge_no)
        self.girdiler["tarih"].set(fis.tarih.strftime("%d.%m.%Y"))
        self.tur_var.set(etiket(fis.islem_turu))
        self._hesap_sec(fis.finans_hesap_id, None)
        self.hizmet_id = int(fis.hizmet_id)
        hizmet = getattr(fis, "hizmet", None)
        if hizmet:
            self._hizmet_yaz(hizmet)
        else:
            self.hizmet_lbl.configure(text=f"Kart #{fis.hizmet_id}")
        if fis.kesinti_hizmet_id:
            self.kesinti_hizmet_id = int(fis.kesinti_hizmet_id)
            self.kesinti_lbl.configure(text=f"Kesinti kartı #{fis.kesinti_hizmet_id}")
        self.tutar.delete(0, "end")
        self.tutar.insert(0, f"{Decimal(str(fis.tutar)):.2f}".replace(".", ","))
        if fis.brut_tutar is not None:
            self.brut.insert(0, f"{Decimal(str(fis.brut_tutar)):.2f}".replace(".", ","))
        if fis.kesinti_tutar:
            self.kesinti.insert(0, f"{Decimal(str(fis.kesinti_tutar)):.2f}".replace(".", ","))
        if fis.kur and (fis.para_birimi or "TRY") != "TRY":
            self.kur.insert(0, str(fis.kur))
        if fis.aciklama:
            self.aciklama.insert(0, fis.aciklama)
        if fis.bagli_belge_no:
            self.bagli.insert(0, fis.bagli_belge_no)
        self._onizleme()


def gelir_fisi_alanlari(fis) -> list[tuple[str, str]]:
    hesap = getattr(fis, "finans_hesap", None)
    hizmet = getattr(fis, "hizmet", None)
    pb = fis.para_birimi or "TRY"
    return [
        ("Belge no", fis.belge_no),
        ("Tarih", fis.tarih.strftime("%d.%m.%Y") if fis.tarih else "—"),
        ("İşlem türü", etiket(fis.islem_turu)),
        ("Banka hesabı", _hesap_etiket(hesap) if hesap else "—"),
        ("Kart", f"{hizmet.hizmet_kodu} — {hizmet.hizmet_adi}" if hizmet else "—"),
        ("Brüt", _para(fis.brut_tutar, pb) if fis.brut_tutar is not None else "—"),
        ("Kesinti", _para(fis.kesinti_tutar, pb) if fis.kesinti_tutar else "—"),
        ("Net banka girişi", _para(fis.tutar, pb)),
        ("Kur", str(fis.kur or "—")),
        ("TL karşılığı", _para(fis.tl_karsiligi) if fis.tl_karsiligi is not None else "—"),
        ("Eski evrak", fis.bagli_belge_no or "—"),
        ("Açıklama", fis.aciklama or "—"),
        ("Durum", fis.durum or "—"),
    ]


def gelir_fisi_onizle(parent, belge_no: str, *, fis_id: int | None = None) -> bool:
    """Firma kaydını gerçek fiş kimliğiyle açar. Benzer numara başka evrak açmaz."""
    from belge_onizleme_ui import BelgeOnizlemeDialog

    if fis_id:
        fis = GelirFisiService.getir(int(fis_id))
        if fis is None or (belge_no and (fis.belge_no or "") != belge_no):
            messagebox.showerror(
                "Belge açılamadı",
                f"Seçilen kayıt bu belgeyle ({belge_no}) eşleşmiyor. Başka evrak açılmadı.",
                parent=parent,
            )
            return True
    else:
        fis = GelirFisiService.belge_no_ile(belge_no)
        if fis is None:
            return False
        if (fis.belge_no or "") != (belge_no or "").strip():
            messagebox.showerror(
                "Belge açılamadı",
                f"{belge_no} ile bulunan fiş aynı değil. Başka evrak açılmadı.",
                parent=parent,
            )
            return True

    def _duzenle():
        dlg = GelirFisiDialog(dialog, fisi_id=int(fis.id), finans_hesap_id=int(fis.finans_hesap_id))
        dialog.wait_window(dlg)
        if dlg.result:
            yen = GelirFisiService.getir(int(fis.id))
            if yen:
                dialog.alanlari_yenile(gelir_fisi_alanlari(yen))

    def _sil():
        from database.access import yetki_var
        from belge_onizleme_ui import _kalici_sil_uyari_penceresi

        if not yetki_var("finans_duzenleme"):
            messagebox.showerror("Yetki", "Bu fişi silme yetkiniz yok.", parent=dialog)
            return
        hesap = getattr(fis, "finans_hesap", None)
        neden = _kalici_sil_uyari_penceresi(
            dialog,
            baslik="Gelir fişini kalıcı sil",
            metin=(
                "Bu işlem iptal değildir. Fiş ve yalnız ona ait banka girişi ile gelir/gider kartı "
                "hareketi silinir. Başka evrak değişmez.\n\n"
                f"Belge: {fis.belge_no}\n"
                f"Tarih: {fis.tarih.strftime('%d.%m.%Y') if fis.tarih else '—'}\n"
                f"Tür: {etiket(fis.islem_turu)}\n"
                f"Tutar: {_para(fis.tutar, fis.para_birimi or 'TRY')}\n"
                f"Banka: {_hesap_etiket(hesap) if hesap else '—'}\n"
                f"Açıklama: {fis.aciklama or '—'}"
            ),
            onay_etiket="Kalıcı Sil",
        )
        if not neden:
            return
        try:
            GelirFisiService.kalici_sil(int(fis.id), neden)
        except (ValueError, PermissionError) as hata:
            messagebox.showerror("Silinemedi", str(hata), parent=dialog)
            return
        messagebox.showinfo("Silindi", f"{fis.belge_no} ve yalnız ona ait banka etkisi silindi.", parent=dialog)
        dialog.destroy()

    dialog = BelgeOnizlemeDialog(
        parent,
        "Gelir Fişi",
        gelir_fisi_alanlari(fis),
        duzenle_komut=_duzenle,
        sil_komut=_sil,
        dipnot="Açma mali kayıt yazmaz. Yazdırma bu fişin kendi alanlarını kullanır.",
    )
    if dialog.winfo_exists():
        parent.wait_window(dialog)
    return True


def simple_neden(parent) -> str | None:
    kutu = tk.Toplevel(parent)
    kutu.title("Silme nedeni")
    kutu.transient(parent)
    kutu.grab_set()
    ttk.Label(kutu, text="Kalıcı silme nedeni").pack(anchor="w", padx=12, pady=(12, 4))
    alan = ttk.Entry(kutu, width=48)
    alan.pack(padx=12, pady=4)
    sonuc = {"neden": None}

    def onay():
        metin = alan.get().strip()
        if not metin:
            messagebox.showwarning("Neden", "Silme nedeni yazın.", parent=kutu)
            return
        sonuc["neden"] = metin
        kutu.destroy()

    alt = ttk.Frame(kutu, padding=10)
    alt.pack(fill="x")
    ttk.Button(alt, text="Vazgeç", command=kutu.destroy).pack(side="right")
    ttk.Button(alt, text="Sil", command=onay).pack(side="right", padx=6)
    parent.wait_window(kutu)
    return sonuc["neden"]
