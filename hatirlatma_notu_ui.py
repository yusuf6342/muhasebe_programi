"""Aktivite hatırlatma notları — liste, form, pencere ve tek zamanlayıcı."""

from __future__ import annotations

import threading
import tkinter as tk
import uuid
from datetime import datetime
from tkinter import messagebox, ttk

from database.hatirlatma_notu_service import (
    VARSAYILAN_TEKRAR_DK,
    HatirlatmaNotuService,
    tekrar_dakika_dogrula,
)
from database.islem_saati import bugun_istanbul
from fatura_tema import tk_buton

TEKRAR_SECENEKLERI = (
    ("15 dakika", 15),
    ("30 dakika", 30),
    ("1 saat", 60),
    ("2 saat", 120),
    ("Özel süre", None),
)


def _zaman_yazi(deger) -> str:
    if deger is None:
        return "—"
    if isinstance(deger, datetime):
        return deger.strftime("%d.%m.%Y %H:%M")
    return str(deger)


def _tekrar_yazi(dakika: int) -> str:
    dakika = int(dakika)
    if dakika % 60 == 0 and dakika >= 60:
        saat = dakika // 60
        return "1 saat" if saat == 1 else f"{saat} saat"
    return f"{dakika} dakika"


def bildirim_sesi_cal() -> bool:
    """Windows kısa bildirim sesi. Başarısız olsa da çağıran çökmez."""
    try:
        import winsound

        winsound.PlaySound(
            "SystemNotification",
            winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
        return True
    except Exception:
        return False


def hatirlatma_notlari_goster(app) -> None:
    app._icerigi_temizle()
    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk is not None:
        kabuk.menu_secili_guncelle("aktivite")

    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x", padx=16, pady=(16, 8))
    ttk.Label(ust, text="HATIRLATMA NOTLARI", font=("Segoe UI", 16, "bold")).pack(side="left")
    ttk.Label(
        ust,
        text="Program kapalıyken bildirim verilmez. Açılışta geciken notlar birer kez sırayla gösterilir.",
        foreground="#475569",
    ).pack(side="left", padx=12)

    arac = ttk.Frame(app.icerik)
    arac.pack(fill="x", padx=16, pady=4)
    filtre = tk.StringVar(value="acik")
    for etiket, kod in (("Açık", "acik"), ("Zamanı gelen", "zamani_gelen"), ("Tamamlanan", "tamamlanan")):
        ttk.Radiobutton(arac, text=etiket, value=kod, variable=filtre).pack(side="left", padx=4)
    ttk.Label(arac, text="Ara").pack(side="left", padx=(16, 4))
    arama = ttk.Entry(arac, width=28)
    arama.pack(side="left")

    cerceve = ttk.Frame(app.icerik)
    cerceve.pack(fill="both", expand=True, padx=16, pady=8)
    sutunlar = ("baslik", "ilk", "tekrar", "alicilar", "durum", "sonraki")
    tablo = ttk.Treeview(cerceve, columns=sutunlar, show="headings", height=16)
    for kod, baslik, gen in (
        ("baslik", "Başlık", 220),
        ("ilk", "İlk hatırlatma", 140),
        ("tekrar", "Tekrar", 90),
        ("alicilar", "Alıcılar", 220),
        ("durum", "Durum", 100),
        ("sonraki", "Sonraki hatırlatma", 140),
    ):
        tablo.heading(kod, text=baslik)
        tablo.column(kod, width=gen, anchor="w")
    tablo.pack(side="left", fill="both", expand=True)
    ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview).pack(side="right", fill="y")

    detay = tk.Text(app.icerik, height=6, wrap="word")
    detay.pack(fill="x", padx=16, pady=(0, 8))
    detay.configure(state="disabled")

    kullanici_ad = {}

    def _adlar():
        try:
            return {int(k["id"]): k["etiket"] for k in HatirlatmaNotuService.firma_kullanicilari()}
        except Exception:
            return {}

    def yenile(*_):
        kullanici_ad.clear()
        kullanici_ad.update(_adlar())
        for iid in tablo.get_children():
            tablo.delete(iid)
        try:
            kayitlar = HatirlatmaNotuService.listele(filtre=filtre.get(), arama=arama.get())
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Hatırlatma Notları", str(exc), parent=app)
            return
        for kayit in kayitlar:
            adlar = ", ".join(
                kullanici_ad.get(uid, f"Kullanıcı {uid}") for uid in kayit["alici_user_idleri"]
            )
            durum = "Tamamlandı" if kayit["durum"] == "TAMAMLANDI" else "Açık"
            tablo.insert(
                "",
                "end",
                iid=str(kayit["id"]),
                values=(
                    kayit["baslik"],
                    _zaman_yazi(kayit["ilk_vade"]),
                    _tekrar_yazi(kayit["tekrar_dakika"]),
                    adlar,
                    durum,
                    _zaman_yazi(kayit["sonraki_vade"]) if kayit["durum"] == "ACIK" else "—",
                ),
            )
        _detay_yaz(None)

    def _detay_yaz(kayit):
        detay.configure(state="normal")
        detay.delete("1.0", "end")
        if kayit:
            detay.insert("1.0", kayit.get("metin") or "")
        detay.configure(state="disabled")

    def secildi(_e=None):
        sec = tablo.selection()
        if not sec:
            _detay_yaz(None)
            return
        try:
            _detay_yaz(HatirlatmaNotuService.getir(int(sec[0])))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Hatırlatma Notları", str(exc), parent=app)

    def ac():
        sec = tablo.selection()
        if not sec:
            messagebox.showinfo("Hatırlatma Notları", "Not seçin.", parent=app)
            return
        HatirlatmaNotuDialog(app, not_id=int(sec[0]), on_kayit=yenile)

    def tamamla():
        sec = tablo.selection()
        if not sec:
            messagebox.showinfo("Hatırlatma Notları", "Not seçin.", parent=app)
            return
        if not messagebox.askyesno(
            "Tamamlandı",
            "Bu not tamamlanınca seçilmiş bütün alıcılarda hatırlatma durur.",
            parent=app,
        ):
            return
        try:
            HatirlatmaNotuService.tamamla(int(sec[0]))
            yenile()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Tamamlandı", str(exc), parent=app)

    filtre.trace_add("write", yenile)
    arama.bind("<Return>", yenile)
    tablo.bind("<<TreeviewSelect>>", secildi)
    tablo.bind("<Double-1>", lambda _e: ac())

    alt = ttk.Frame(app.icerik)
    alt.pack(fill="x", padx=16, pady=(0, 16))
    tk_buton(alt, "Yenile", yenile, rol="ara").pack(side="left", padx=2)
    tk_buton(alt, "Yeni Not", lambda: HatirlatmaNotuDialog(app, on_kayit=yenile), rol="yeni").pack(
        side="left", padx=2
    )
    tk_buton(alt, "Aç / Düzenle", ac, rol="ikincil").pack(side="left", padx=2)
    tk_buton(alt, "Tamamlandı", tamamla, rol="onay").pack(side="left", padx=2)
    yenile()
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: hatirlatma_notlari_goster(app))


class HatirlatmaNotuDialog(tk.Toplevel):
    def __init__(self, parent, not_id=None, on_kayit=None):
        super().__init__(parent)
        self.not_id = not_id
        self.on_kayit = on_kayit
        self.title("Hatırlatma Notu")
        self.transient(parent)
        self.geometry("640x560")
        self._kullanicilar = []
        try:
            self._kullanicilar = HatirlatmaNotuService.firma_kullanicilari()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Hatırlatma Notu", str(exc), parent=parent)
            self.destroy()
            return

        govde = ttk.Frame(self, padding=12)
        govde.pack(fill="both", expand=True)
        ttk.Label(govde, text="Başlık *").grid(row=0, column=0, sticky="w")
        self.baslik = ttk.Entry(govde, width=56)
        self.baslik.grid(row=0, column=1, columnspan=3, sticky="ew", pady=4)
        ttk.Label(govde, text="Not").grid(row=1, column=0, sticky="nw")
        self.metin = tk.Text(govde, width=56, height=8, wrap="word")
        self.metin.grid(row=1, column=1, columnspan=3, sticky="nsew", pady=4)

        ttk.Label(govde, text="İlk hatırlatma tarihi *").grid(row=2, column=0, sticky="w")
        self.tarih = ttk.Entry(govde, width=14)
        self.tarih.insert(0, bugun_istanbul().strftime("%d.%m.%Y"))
        self.tarih.grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(govde, text="Saat").grid(row=2, column=2, sticky="e")
        self.saat = ttk.Entry(govde, width=8)
        self.saat.grid(row=2, column=3, sticky="w")
        self.saat_notu = ttk.Label(
            govde,
            text="Saat boş bırakılırsa seçilen günün 00:00'ı kabul edilir.",
            foreground="#475569",
        )
        self.saat_notu.grid(row=3, column=1, columnspan=3, sticky="w")

        ttk.Label(govde, text="Kimlere hatırlatılsın? *").grid(row=4, column=0, sticky="nw", pady=6)
        self.alici_liste = tk.Listbox(govde, selectmode="multiple", height=7, exportselection=False)
        self.alici_liste.grid(row=4, column=1, columnspan=3, sticky="ew", pady=6)
        from database.session_manager import oturum

        kendi = int(oturum.user_id or 0)
        for i, kisi in enumerate(self._kullanicilar):
            self.alici_liste.insert("end", kisi["etiket"])
            if int(kisi["id"]) == kendi:
                self.alici_liste.selection_set(i)

        ttk.Label(govde, text="Tekrar aralığı *").grid(row=5, column=0, sticky="w")
        self.tekrar = ttk.Combobox(
            govde, state="readonly", width=16, values=[ad for ad, _ in TEKRAR_SECENEKLERI]
        )
        self.tekrar.set("30 dakika")
        self.tekrar.grid(row=5, column=1, sticky="w", pady=4)
        self.tekrar.bind("<<ComboboxSelected>>", lambda _e: self._ozel_gorun())
        self.ozel = ttk.Entry(govde, width=8)
        self.ozel_birim = ttk.Combobox(govde, state="readonly", width=8, values=("dakika", "saat"))
        self.ozel_birim.set("dakika")
        self._ozel_gorun()

        self.durum_lbl = ttk.Label(govde, text="Durum: Açık")
        self.durum_lbl.grid(row=6, column=1, columnspan=3, sticky="w", pady=4)

        dugmeler = ttk.Frame(govde)
        dugmeler.grid(row=7, column=0, columnspan=4, sticky="e", pady=8)
        tk_buton(dugmeler, "Kaydet", self.kaydet, rol="kaydet").pack(side="left", padx=4)
        tk_buton(dugmeler, "Vazgeç", self.destroy, rol="ikincil").pack(side="left")
        govde.columnconfigure(1, weight=1)
        govde.rowconfigure(1, weight=1)

        if not_id:
            self._doldur(int(not_id))

    def _ozel_gorun(self):
        if self.tekrar.get() == "Özel süre":
            self.ozel.grid(row=5, column=2, sticky="w")
            self.ozel_birim.grid(row=5, column=3, sticky="w")
        else:
            self.ozel.grid_remove()
            self.ozel_birim.grid_remove()

    def _tekrar_dakika(self) -> int:
        secim = self.tekrar.get()
        for ad, dakika in TEKRAR_SECENEKLERI:
            if ad == secim and dakika is not None:
                return dakika
        ham = (self.ozel.get() or "").strip()
        try:
            miktar = int(ham)
        except ValueError as exc:
            raise ValueError("Özel süre sayı olmalıdır.") from exc
        if self.ozel_birim.get() == "saat":
            miktar *= 60
        return tekrar_dakika_dogrula(miktar)

    def _doldur(self, not_id: int):
        kayit = HatirlatmaNotuService.getir(not_id)
        self.baslik.delete(0, "end")
        self.baslik.insert(0, kayit["baslik"])
        self.metin.delete("1.0", "end")
        self.metin.insert("1.0", kayit["metin"])
        ilk = kayit["ilk_vade"]
        self.tarih.delete(0, "end")
        self.tarih.insert(0, ilk.strftime("%d.%m.%Y"))
        self.saat.delete(0, "end")
        self.saat.insert(0, ilk.strftime("%H:%M"))
        self.alici_liste.selection_clear(0, "end")
        secili = set(kayit["alici_user_idleri"])
        for i, kisi in enumerate(self._kullanicilar):
            if int(kisi["id"]) in secili:
                self.alici_liste.selection_set(i)
        dakika = int(kayit["tekrar_dakika"])
        etiket = next((ad for ad, dk in TEKRAR_SECENEKLERI if dk == dakika), "Özel süre")
        self.tekrar.set(etiket)
        if etiket == "Özel süre":
            self.ozel.delete(0, "end")
            self.ozel.insert(0, str(dakika))
            self.ozel_birim.set("dakika")
        self._ozel_gorun()
        if kayit["durum"] == "TAMAMLANDI":
            zaman = _zaman_yazi(kayit.get("tamamlanma_tarihi"))
            self.durum_lbl.configure(text=f"Durum: Tamamlandı · {zaman}")
        else:
            self.durum_lbl.configure(text="Durum: Açık")

    def kaydet(self):
        try:
            from datetime import datetime as dt

            tarih = dt.strptime(self.tarih.get().strip(), "%d.%m.%Y").date()
            alicilar = [int(self._kullanicilar[i]["id"]) for i in self.alici_liste.curselection()]
            HatirlatmaNotuService.kaydet(
                {
                    "id": self.not_id,
                    "baslik": self.baslik.get(),
                    "metin": self.metin.get("1.0", "end"),
                    "tarih": tarih,
                    "saat": self.saat.get(),
                    "tekrar_dakika": self._tekrar_dakika(),
                    "alici_user_idleri": alicilar,
                }
            )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Hatırlatma Notu", str(exc), parent=self)
            return
        if callable(self.on_kayit):
            self.on_kayit()
        self.destroy()


class HatirlatmaPenceresi(tk.Toplevel):
    def __init__(self, app, kayit: dict, *, on_kapandi):
        super().__init__(app)
        self.app = app
        self.kayit = kayit
        self.on_kapandi = on_kapandi
        self.title("Hatırlatma")
        self.transient(app)
        # grab_set yok: fatura/sipariş odağını kilitlemez.
        govde = ttk.Frame(self, padding=12)
        govde.pack(fill="both", expand=True)
        ttk.Label(govde, text=kayit["baslik"], font=("Segoe UI", 12, "bold")).pack(anchor="w")
        metin = tk.Text(govde, width=64, height=10, wrap="word")
        metin.pack(fill="both", expand=True, pady=6)
        metin.insert("1.0", kayit.get("metin") or "")
        metin.configure(state="disabled")
        ttk.Label(govde, text=f"İlk vade: {_zaman_yazi(kayit.get('ilk_vade'))}").pack(anchor="w")
        ttk.Label(govde, text=f"Tekrar: {_tekrar_yazi(kayit.get('tekrar_dakika') or 30)}").pack(anchor="w")
        ttk.Label(
            govde,
            text=f"Sonraki hatırlatma: {_zaman_yazi(kayit.get('sonraki_vade'))}",
        ).pack(anchor="w")
        ttk.Label(
            govde,
            text="Tamamlandı, seçilmiş bütün alıcılarda bu hatırlatmayı bitirir.",
            foreground="#475569",
        ).pack(anchor="w", pady=(6, 0))
        alt = ttk.Frame(govde)
        alt.pack(fill="x", pady=(8, 0))
        tk_buton(alt, "Tamamlandı", self._tamamla, rol="onay").pack(side="left")
        tk_buton(alt, "Kapat / Sonra hatırlat", self._sonra, rol="ikincil").pack(side="left", padx=8)
        self.protocol("WM_DELETE_WINDOW", self._sonra)
        self.bind("<Escape>", lambda _e: self._sonra())

    def _tamamla(self):
        try:
            HatirlatmaNotuService.tamamla(int(self.kayit["id"]))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Tamamlandı", str(exc), parent=self)
            return
        self._kapat()

    def _sonra(self):
        self._kapat()

    def _kapat(self):
        try:
            self.destroy()
        finally:
            if callable(self.on_kapandi):
                self.on_kapandi()


class HatirlatmaZamanlayici:
    """Uygulama başına tek zamanlayıcı. Arayüz iş parçacığında beklemez."""

    def __init__(self, app):
        self.app = app
        self.anahtar = uuid.uuid4().hex
        self._after_id = None
        self._calisiyor = False
        self._sorgu = False
        self.pencere = None
        self._onceki_odak = None

    def baslat(self):
        if self._calisiyor:
            return
        self._calisiyor = True
        self._planla(1500)

    def durdur(self):
        self._calisiyor = False
        if self._after_id is not None:
            try:
                self.app.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        if self.pencere is not None:
            try:
                if self.pencere.winfo_exists():
                    self.pencere.destroy()
            except Exception:
                pass
            self.pencere = None

    def _planla(self, ms=5000):
        if not self._calisiyor:
            return
        try:
            self._after_id = self.app.after(ms, self._tik)
        except tk.TclError:
            self._calisiyor = False

    def _tik(self):
        self._after_id = None
        if not self._calisiyor or self._sorgu:
            self._planla()
            return
        if self.pencere is not None:
            try:
                if not self.pencere.winfo_exists():
                    self.pencere = None
            except tk.TclError:
                self.pencere = None
        self._sorgu = True

        def is_():
            from database.session_manager import oturum

            uid = oturum.user_id
            if not uid or not oturum.company_id:
                return None
            if self.pencere is not None:
                try:
                    acik_id = int(self.pencere.kayit["id"])
                except Exception:
                    acik_id = None
                if acik_id and not HatirlatmaNotuService.acik_mi(acik_id):
                    return {"kapat": acik_id}
            return HatirlatmaNotuService.siradaki(int(uid), self.anahtar)

        def bitti(sonuc):
            self._sorgu = False
            if not self._calisiyor:
                return
            try:
                self._sonuc(sonuc)
            finally:
                self._planla()

        def hata(_exc):
            self._sorgu = False
            self._planla()

        threading.Thread(target=lambda: self._arkaplan(is_, bitti, hata), daemon=True).start()

    def _arkaplan(self, is_, bitti, hata):
        try:
            sonuc = is_()
        except Exception as exc:  # noqa: BLE001
            self.app.after(0, lambda: hata(exc))
            return
        self.app.after(0, lambda: bitti(sonuc))

    def _sonuc(self, sonuc):
        if not sonuc:
            return
        if sonuc.get("kapat"):
            if self.pencere is not None:
                try:
                    self.pencere.destroy()
                except tk.TclError:
                    pass
                self.pencere = None
            return
        if self.pencere is not None:
            try:
                if self.pencere.winfo_exists() and int(self.pencere.kayit["id"]) == int(sonuc["id"]):
                    return
                # Açık not kuyruğu sonsuza kadar kilitlemesin; kapatmak tamamlamak değildir.
                if self.pencere.winfo_exists():
                    self.pencere.destroy()
            except tk.TclError:
                pass
            self.pencere = None
        self._goster(sonuc)

    def _goster(self, kayit):
        from database.session_manager import oturum

        try:
            self._onceki_odak = self.app.focus_get()
        except Exception:
            self._onceki_odak = None
        pencere = HatirlatmaPenceresi(self.app, kayit, on_kapandi=self._pencere_kapandi)
        self.pencere = pencere
        uid = int(oturum.user_id)
        yazildi = HatirlatmaNotuService.gosterildi(int(kayit["id"]), uid, self.anahtar)
        if not yazildi:
            try:
                pencere.destroy()
            except tk.TclError:
                pass
            self.pencere = None
            return
        bildirim_sesi_cal()
        if self._onceki_odak is not None:
            try:
                self.app.after(30, lambda: self._odak_iade())
            except tk.TclError:
                pass

    def _odak_iade(self):
        try:
            if self._onceki_odak is not None and self._onceki_odak.winfo_exists():
                self._onceki_odak.focus_set()
        except Exception:
            pass

    def _pencere_kapandi(self):
        self.pencere = None


def zamanlayici_baslat(app) -> None:
    mevcut = getattr(app, "_hatirlatma_zamanlayici", None)
    if mevcut is not None:
        mevcut.durdur()
    zamanlayici = HatirlatmaZamanlayici(app)
    app._hatirlatma_zamanlayici = zamanlayici
    zamanlayici.baslat()


def zamanlayici_durdur(app) -> None:
    mevcut = getattr(app, "_hatirlatma_zamanlayici", None)
    if mevcut is not None:
        mevcut.durdur()
        app._hatirlatma_zamanlayici = None
