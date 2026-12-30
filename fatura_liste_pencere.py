"""Fatura ekranından modeless fatura listesi (bağlama duyarlı).

document_type:
  SALES_INVOICE     → yalnız satış faturaları
  PURCHASE_INVOICE  → yalnız alış faturaları
"""

from __future__ import annotations

import json
import os
import tkinter as tk
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tkinter import messagebox, ttk
from database.turkce_normalize import turkce_normalize

SAYFA_BOYUTU = 100
ODEME_FILTRELERI = ("Tümü", "Ödenmedi", "Kısmen Ödendi", "Kapandı")
DOC_SATIS = "SALES_INVOICE"
DOC_ALIS = "PURCHASE_INVOICE"


def _para(tutar) -> str:
    try:
        d = Decimal(str(tutar or 0))
    except Exception:
        d = Decimal("0")
    return f"{d:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih_goster(d) -> str:
    if d is None:
        return ""
    if hasattr(d, "strftime"):
        return d.strftime("%d.%m.%Y")
    return str(d)


def _prefs_yol(document_type: str) -> Path:
    base = (
        Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
        / "MuhasebeProgrami"
        / "ayarlar"
    )
    base.mkdir(parents=True, exist_ok=True)
    kod = "satis" if document_type == DOC_SATIS else "alis"
    return base / f"fatura_liste_pencere_{kod}.json"


def _prefs_yukle(document_type: str) -> dict:
    yol = _prefs_yol(document_type)
    if not yol.exists():
        return {}
    try:
        return json.loads(yol.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _prefs_kaydet(document_type: str, data: dict) -> None:
    try:
        _prefs_yol(document_type).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def fatura_listesi_ac(kart, *, document_type: str) -> None:
    """Açık fatura kartından modeless liste aç / öne getir."""
    if document_type not in (DOC_SATIS, DOC_ALIS):
        raise ValueError(f"Geçersiz belge türü: {document_type}")

    # Yetki
    try:
        from database.session_manager import oturum

        if document_type == DOC_SATIS:
            if not (
                oturum.has_permission("satis_goruntuleme")
                or oturum.has_permission("satis_duzenleme")
                or oturum.has_permission("goruntuleme")
                or (oturum.role_kod or "").upper() == "YONETICI"
            ):
                messagebox.showwarning("Yetki", "Satış faturalarını görüntüleme yetkiniz yok.", parent=kart)
                return
        else:
            if not (
                oturum.has_permission("alis_fatura_goruntuleme")
                or oturum.has_permission("alis_goruntuleme")
                or oturum.has_permission("goruntuleme")
                or (oturum.role_kod or "").upper() == "YONETICI"
            ):
                messagebox.showwarning("Yetki", "Alış faturalarını görüntüleme yetkiniz yok.", parent=kart)
                return
    except Exception:
        pass

    mevcut = getattr(kart, "_bagli_fatura_liste_pencere", None)
    if mevcut is not None:
        try:
            if mevcut.winfo_exists():
                mevcut.deiconify()
                mevcut.lift()
                mevcut.focus_force()
                mevcut.yenile()
                return
        except tk.TclError:
            pass

    win = FaturaListePencere(kart, document_type=document_type)
    kart._bagli_fatura_liste_pencere = win

    def _kart_kapaninca(event=None):
        if event is not None and getattr(event, "widget", None) is not kart:
            return
        try:
            if win.winfo_exists():
                win.destroy()
        except tk.TclError:
            pass

    try:
        kart.bind("<Destroy>", _kart_kapaninca, add="+")
    except tk.TclError:
        pass


class FaturaListePencere(tk.Toplevel):
    def __init__(self, kart, *, document_type: str):
        super().__init__(kart)
        self.kart = kart
        self.document_type = document_type
        self._ham: list[dict] = []
        self._filtreli: list[dict] = []
        self._sayfa = 0
        self._ara_after = None
        self._siralama = ("fatura_tarihi", True)  # kolon, reverse
        self._kolon_filtre: dict[str, set[str]] = {}
        self._filtre_popup = None
        self._satir_deger_cache: dict[int, tuple] = {}

        satis = document_type == DOC_SATIS
        self.title("Satış Fatura Listesi" if satis else "Alış Fatura Listesi")
        self.geometry("980x560")
        self.minsize(720, 400)
        self.transient(kart)  # sahip; grab yok → modeless

        prefs = _prefs_yukle(document_type)
        if prefs.get("geometry"):
            try:
                self.geometry(prefs["geometry"])
            except tk.TclError:
                pass

        ust = ttk.Frame(self, padding=8)
        ust.pack(fill="x")
        from ui_takvim import takvim_entry_bagla

        ttk.Label(ust, text="Fatura Tarihi:").pack(side="left")
        self.tarih_bas = ttk.Entry(ust, width=10)
        self.tarih_bas.pack(side="left", padx=2)
        takvim_entry_bagla(self.tarih_bas, on_select=self._tarih_degisti)
        ttk.Label(ust, text="–").pack(side="left")
        self.tarih_bit = ttk.Entry(ust, width=10)
        self.tarih_bit.pack(side="left", padx=2)
        takvim_entry_bagla(self.tarih_bit, on_select=self._tarih_degisti)
        bugun = date.today()
        self.tarih_bas.insert(0, (bugun - timedelta(days=30)).strftime("%d.%m.%Y"))
        self.tarih_bit.insert(0, bugun.strftime("%d.%m.%Y"))

        ttk.Label(ust, text="Fatura No:").pack(side="left", padx=(10, 2))
        self.no_ara = ttk.Entry(ust, width=12)
        self.no_ara.pack(side="left")
        cari_etiket = "Cari Ünvanı Ara:" if satis else "Tedarikçi Ünvanı Ara:"
        ttk.Label(ust, text=cari_etiket).pack(side="left", padx=(10, 2))
        self.cari_ara = ttk.Entry(ust, width=18)
        self.cari_ara.pack(side="left")
        ttk.Label(ust, text="Durum:").pack(side="left", padx=(10, 2))
        durumlar = ("", "TASLAK", "AÇIK", "İPTAL") if satis else ("", "ONAYSIZ", "ONAYLI", "İPTAL")
        self.durum = ttk.Combobox(ust, values=durumlar, width=10, state="readonly")
        self.durum.set("")
        self.durum.pack(side="left")
        ttk.Label(ust, text="Ödeme:").pack(side="left", padx=(10, 2))
        self.odeme_filtre = ttk.Combobox(
            ust, values=ODEME_FILTRELERI, width=13, state="readonly"
        )
        self.odeme_filtre.set("Tümü")
        self.odeme_filtre.pack(side="left")
        self.odeme_filtre.bind("<<ComboboxSelected>>", lambda _e: self._filtre_degisti())

        ttk.Label(ust, text="Tutar:").pack(side="left", padx=(10, 2))
        self.tutar_min = ttk.Entry(ust, width=8)
        self.tutar_min.pack(side="left")
        ttk.Label(ust, text="–").pack(side="left")
        self.tutar_max = ttk.Entry(ust, width=8)
        self.tutar_max.pack(side="left")

        personel_etiket = "Satış Personeli:" if satis else "Kullanıcı:"
        ttk.Label(ust, text=personel_etiket).pack(side="left", padx=(10, 2))
        self.personel_ara = ttk.Entry(ust, width=14)
        self.personel_ara.pack(side="left")

        ttk.Button(ust, text="Yenile", command=self.yenile).pack(side="left", padx=(10, 2))
        ttk.Button(ust, text="Filtreleri Temizle", command=self._filtre_temizle).pack(side="left", padx=2)

        self.no_ara.bind("<KeyRelease>", self._gecikmeli_filtre)
        self.cari_ara.bind("<KeyRelease>", self._gecikmeli_filtre)
        self.personel_ara.bind("<KeyRelease>", self._gecikmeli_filtre)
        self.tutar_min.bind("<KeyRelease>", self._gecikmeli_filtre)
        self.tutar_max.bind("<KeyRelease>", self._gecikmeli_filtre)
        self.durum.bind("<<ComboboxSelected>>", lambda _e: self._filtre_degisti())

        orta = ttk.Frame(self, padding=(8, 0))
        orta.pack(fill="both", expand=True)
        cari_baslik = "Müşteri" if satis else "Tedarikçi"
        self.kolonlar = (
            "no",
            "tarih",
            "cari_kod",
            "cari_ad",
            "vergi",
            "durum",
            "muhasebe",
            "matrah",
            "kdv",
            "toplam",
            "kapanan",
            "acik",
            "odeme",
            "pb",
            "personel",
            "olusturma",
        )
        basliklar = (
            "Evrak No",
            "Tarih",
            "Cari Kod",
            f"{cari_baslik} Ünvanı",
            "Vergi No",
            "Evrak Durumu",
            "Muhasebe",
            "KDV Hariç",
            "KDV",
            "Toplam",
            "Kapanan",
            "Kalan",
            "Ödeme Durumu",
            "Döviz",
            "Satış Personeli" if satis else "Kullanıcı",
            "Oluşturma",
        )
        if satis:
            self.kolonlar += ("satisi_giren", "kayit_kaynagi", "kayit_cihazi")
            basliklar += ("Satışı Giren", "Kayıt Kaynağı", "Cihaz")
        if not satis:
            self.kolonlar = ("no", "ted_no") + self.kolonlar[1:]
            basliklar = ("Kayıt No", "Tedarikçi Fatura No") + basliklar[1:]
        self._basliklar = dict(zip(self.kolonlar, basliklar))
        from belge_liste_secim import (
            BelgeListeSecim,
            kolonlara_sec_ekle,
            sayac_etiket_yaz,
        )

        # Veri kolonları (self.kolonlar) Seç içermez; ağaç kolonları başa Seç ekler
        self.tree_kolonlar, _tree_bas = kolonlara_sec_ekle(self.kolonlar, basliklar)
        self.tablo = ttk.Treeview(
            orta, columns=self.tree_kolonlar, show="headings", selectmode="browse"
        )
        para_kolonlari = {"matrah", "kdv", "toplam", "kapanan", "acik"}
        from liste_filtre_ui import baslik_filtre_metni

        for k, b in zip(self.kolonlar, basliklar):
            self.tablo.heading(
                k, text=baslik_filtre_metni(b), command=lambda c=k: self._sirala(c)
            )
            self.tablo.column(
                k,
                width=180 if k == "cari_ad" else (100 if k in para_kolonlari or k == "odeme" else 90),
                minwidth=60,
                anchor="e" if k in para_kolonlari else ("w" if k == "cari_ad" else "center"),
                stretch=(k == "cari_ad"),
            )
        dikey = ttk.Scrollbar(orta, orient="vertical", command=self.tablo.yview)
        self.tablo.configure(yscrollcommand=dikey.set)
        self.tablo.pack(side="left", fill="both", expand=True)
        dikey.pack(side="right", fill="y")
        self.secilen_lbl = ttk.Label(self, text="Seçilen: 0", foreground="#555555")
        self._secim = BelgeListeSecim(
            self.tablo,
            belge_turu="fatura_liste_" + ("satis" if satis else "alis"),
            host=self,
            sayac_cb=lambda n: sayac_etiket_yaz(getattr(self, "secilen_lbl", None), n),
        )
        self._secim.bagla()
        self.tablo.bind("<Button-1>", self._tablo_sol_tik, add="+")
        self.tablo.bind("<Double-1>", self._tablo_cift_tik)
        self.tablo.bind("<Return>", lambda _e: self.seciliyi_ac())
        self.tablo.bind("<KP_Enter>", lambda _e: self.seciliyi_ac())
        self.tablo.bind("<Button-3>", self._baslik_sag_tik)

        alt = ttk.Frame(self, padding=8)
        alt.pack(fill="x")
        self.ozet = ttk.Label(alt, text="")
        self.ozet.pack(side="left")
        self.secilen_lbl.pack(in_=alt, side="left", padx=(12, 0))
        ttk.Button(alt, text="◀", width=3, command=self._onceki).pack(side="left", padx=(12, 2))
        ttk.Button(alt, text="▶", width=3, command=self._sonraki).pack(side="left")
        ttk.Button(alt, text="Seçili Faturayı Aç", command=self.seciliyi_ac).pack(side="right", padx=4)
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._kapat)
        self.bind("<Escape>", lambda _e: self._kapat())
        self.yenile()

    def _kapat(self):
        try:
            geo = self.geometry()
            _prefs_kaydet(self.document_type, {"geometry": geo})
        except Exception:
            pass
        if getattr(self.kart, "_bagli_fatura_liste_pencere", None) is self:
            self.kart._bagli_fatura_liste_pencere = None
        self.destroy()

    def _parse_tarih(self, entry) -> date | None:
        ham = (entry.get() or "").strip()
        if not ham:
            return None
        try:
            return date(int(ham[6:10]), int(ham[3:5]), int(ham[0:2]))
        except Exception:
            return None

    def yenile(self):
        bas = self._parse_tarih(self.tarih_bas)
        bit = self._parse_tarih(self.tarih_bit)
        if bas is None and bit is None:
            bit = date.today()
            bas = bit - timedelta(days=30)
        token = getattr(self, "_yenile_token", 0) + 1
        self._yenile_token = token
        try:
            self.ozet.configure(text="Liste yükleniyor…")
        except tk.TclError:
            pass

        doc = self.document_type

        def _yukle():
            if doc == DOC_SATIS:
                from database.satis_faturasi_service import SatisFaturasiService

                ham = list(SatisFaturasiService.listele_ozet(tarih_bas=bas, tarih_bit=bit))
                for r in ham:
                    r["document_type"] = DOC_SATIS
            else:
                from database.alis_faturasi_service import AlisFaturasiService

                from database.islem_siralama import tablo_saatleri

                ham = list(AlisFaturasiService.listele_ozet(tarih_bas=bas, tarih_bit=bit))
                saatler = tablo_saatleri("alis_faturalari", [r.get("id") for r in ham])
                for r in ham:
                    r["document_type"] = DOC_ALIS
                    r["islem_saati"] = saatler.get(int(r["id"])) if r.get("id") is not None else None
            from muhasebe_durum_ui import toplu_durum

            evrak = "satis_faturasi" if doc == DOC_SATIS else "alis_faturasi"
            muhasebe = toplu_durum(evrak, [r.get("id") for r in ham])
            for r in ham:
                r["muhasebe_durumu"] = muhasebe.get(r.get("id"), "")
            return ham

        def _ok(ham):
            if getattr(self, "_yenile_token", 0) != token:
                return
            self._ham = ham or []
            self._satir_deger_cache = {}
            self._sayfa = 0
            self._filtre_uygula()
            if not self._ham:
                try:
                    self.ozet.configure(text="Seçilen filtrelere uygun fatura bulunamadı")
                except tk.TclError:
                    pass

        def _err(exc):
            if getattr(self, "_yenile_token", 0) != token:
                return
            self._ham = []
            self._satir_deger_cache = {}
            self._sayfa = 0
            self._filtre_uygula()
            messagebox.showerror("Liste", str(exc), parent=self)

        def _timeout():
            if getattr(self, "_yenile_token", 0) != token:
                return
            try:
                self.ozet.configure(text="Liste zaman aşımı — Yenile")
            except tk.TclError:
                pass
            messagebox.showerror(
                "Liste",
                "Liste 25 sn içinde yüklenemedi. Yenile ile tekrar deneyin.",
                parent=self,
            )

        from ui_bg import arka_planda

        arka_planda(
            self,
            _yukle,
            on_ok=_ok,
            on_err=_err,
            timeout_s=25,
            on_timeout=_timeout,
        )

    def _filtre_imza(self) -> tuple:
        """Filtre durumunun özeti: değişmediyse Seç işaretleri korunur."""
        return (
            self.tarih_bas.get().strip(),
            self.tarih_bit.get().strip(),
            self.no_ara.get().strip(),
            self.cari_ara.get().strip(),
            self.personel_ara.get().strip(),
            self.tutar_min.get().strip(),
            self.tutar_max.get().strip(),
            self.durum.get().strip(),
            self.odeme_filtre.get().strip(),
            tuple(sorted((k, tuple(sorted(v))) for k, v in self._kolon_filtre.items())),
        )

    def _isaretleri_filtreye_gore_temizle(self) -> None:
        """Filtre/tarih gerçekten değiştiyse Seç işaretlerini temizle."""
        imza = self._filtre_imza()
        if imza != getattr(self, "_son_filtre_imza", None):
            self._son_filtre_imza = imza
            secim = getattr(self, "_secim", None)
            if secim is not None:
                secim.filtre_degisti_temizle()

    def _filtre_degisti(self):
        self._isaretleri_filtreye_gore_temizle()
        self._filtre_uygula()

    def _tarih_degisti(self):
        self._isaretleri_filtreye_gore_temizle()
        self.yenile()

    def _filtre_temizle(self):
        self.no_ara.delete(0, "end")
        self.cari_ara.delete(0, "end")
        self.personel_ara.delete(0, "end")
        self.tutar_min.delete(0, "end")
        self.tutar_max.delete(0, "end")
        self.durum.set("")
        self.odeme_filtre.set("Tümü")
        self._kolon_filtre = {}
        bugun = date.today()
        self.tarih_bas.delete(0, "end")
        self.tarih_bas.insert(0, (bugun - timedelta(days=30)).strftime("%d.%m.%Y"))
        self.tarih_bit.delete(0, "end")
        self.tarih_bit.insert(0, bugun.strftime("%d.%m.%Y"))
        self._isaretleri_filtreye_gore_temizle()
        self.yenile()

    def _satir_degerleri(self, r: dict) -> tuple:
        rid = r.get("id")
        if rid in self._satir_deger_cache:
            return self._satir_deger_cache[rid]
        personel = r.get("sales_person_full_name") or r.get("created_by_full_name") or ""
        degerler = (
            r.get("fatura_no") or "",
            _tarih_goster(r.get("fatura_tarihi")),
            r.get("cari_kodu") or "",
            r.get("cari_ad") or r.get("musteri") or "",
            r.get("vergi_no") or "",
            r.get("evrak_durumu") or r.get("durum") or "",
            r.get("muhasebe_durumu") or "",
            _para(r.get("matrah")),
            _para(r.get("kdv")),
            _para(r.get("genel_toplam")),
            _para(r.get("kapanan_tutar")) if "kapanan_tutar" in r else "",
            _para(r.get("acik_tutar")) if "acik_tutar" in r else "",
            r.get("odeme_durumu") or "",
            r.get("para_birimi") or "TRY",
            personel,
            _tarih_goster(r.get("olusturma_tarihi")),
        )
        if "ted_no" in self.kolonlar:
            degerler = (degerler[0], r.get("tedarikci_fatura_no") or "") + degerler[1:]
        if "satisi_giren" in self.kolonlar:
            from database.kayit_kaynagi import ESKI

            degerler += tuple(r.get(k) or ESKI for k in ("satisi_giren", "kayit_kaynagi", "kayit_cihazi"))
        self._satir_deger_cache[rid] = degerler
        return degerler

    def _baslik_sag_tik(self, event):
        if self.tablo.identify_region(event.x, event.y) != "heading":
            return
        kolon_id = self.tablo.identify_column(event.x)
        try:
            idx = int(kolon_id.replace("#", "")) - 1
            kolon = self.tree_kolonlar[idx]
        except (ValueError, IndexError):
            return
        if kolon == "sec":
            return "break"
        self._kolon_filtre_ac(kolon)
        return "break"

    def _kolon_filtre_haric_satirlar(self, haric_kolon: str) -> list[dict]:
        """Belirtilen kolon hariç mevcut filtrelerle satır listesi (UI güncellemez)."""
        onceki = self._kolon_filtre
        self._kolon_filtre = {
            k: v for k, v in onceki.items() if k != haric_kolon and v is not None
        }
        try:
            # _filtre_uygula tabloyu da doldurur; aday için geçici kullanıp geri yükleriz
            self._filtre_uygula()
            return list(self._filtreli)
        finally:
            self._kolon_filtre = onceki

    def _kolon_filtre_ac(self, kolon):
        from liste_filtre_ui import TreeviewKolonFiltrePopup

        eski = self._filtre_popup
        if eski is not None:
            try:
                if eski.winfo_exists():
                    eski.destroy()
            except tk.TclError:
                pass
        try:
            idx = self.kolonlar.index(kolon)
        except ValueError:
            return
        adaylar = self._kolon_filtre_haric_satirlar(kolon)
        self._filtre_uygula()  # görüntüyü geri yükle
        degerler = {str(self._satir_degerleri(r)[idx] or "") for r in adaylar}
        mevcut = self._kolon_filtre.get(kolon)
        pop = TreeviewKolonFiltrePopup(
            self,
            self._basliklar.get(kolon, kolon),
            degerler,
            secili=mevcut,
            uygula_cb=lambda secilen, c=kolon: self._kolon_filtre_uygula(c, secilen),
            temizle_cb=lambda c=kolon: self._kolon_filtre_temizle(c),
        )
        self._filtre_popup = pop

    def _kolon_filtre_uygula(self, kolon, secilen):
        try:
            idx = self.kolonlar.index(kolon)
        except ValueError:
            return
        adaylar = self._kolon_filtre_haric_satirlar(kolon)
        tum = {str(self._satir_degerleri(r)[idx] or "") for r in adaylar}
        if not secilen:
            self._kolon_filtre[kolon] = set()
        elif tum and secilen >= tum:
            self._kolon_filtre.pop(kolon, None)
        else:
            self._kolon_filtre[kolon] = set(secilen)
        self._sayfa = 0
        self._filtre_degisti()

    def _kolon_filtre_temizle(self, kolon):
        self._kolon_filtre.pop(kolon, None)
        self._sayfa = 0
        self._filtre_degisti()

    def _basliklari_guncelle(self):
        from liste_filtre_ui import baslik_filtre_metni

        aktif = getattr(self, "_siralama_kolon", "tarih")
        for kolon, baslik in self._basliklar.items():
            try:
                self.tablo.heading(
                    kolon,
                    text=baslik_filtre_metni(
                        baslik,
                        filtre_aktif=kolon in self._kolon_filtre,
                        siralama=(aktif, bool(self._siralama[1])),
                        kolon=kolon,
                    ),
                )
            except tk.TclError:
                pass

    def _gecikmeli_filtre(self, _e=None):
        if self._ara_after:
            try:
                self.after_cancel(self._ara_after)
            except Exception:
                pass
        self._ara_after = self.after(350, self._filtre_degisti)

    def _tutar_oku(self, entry) -> Decimal | None:
        ham = (entry.get() or "").strip().replace(".", "").replace(",", ".")
        if not ham:
            return None
        try:
            return Decimal(ham)
        except Exception:
            return None

    def _filtre_uygula(self):
        no_q = turkce_normalize((self.no_ara.get() or "").strip())
        cari_q = turkce_normalize((self.cari_ara.get() or "").strip())
        durum_q = (self.durum.get() or "").strip().upper()
        odeme_q = (self.odeme_filtre.get() or "Tümü").strip()
        personel_q = turkce_normalize((self.personel_ara.get() or "").strip())
        tmin = self._tutar_oku(self.tutar_min)
        tmax = self._tutar_oku(self.tutar_max)
        sonuc = []
        for r in self._ham:
            # Tür güvenliği
            if r.get("document_type") != self.document_type:
                continue
            if no_q and no_q not in turkce_normalize(
                f"{r.get('fatura_no') or ''} {r.get('tedarikci_fatura_no') or ''}"
            ):
                continue
            if cari_q:
                blob = turkce_normalize(f"{r.get('cari_kodu') or ''} {r.get('cari_ad') or r.get('musteri') or ''}")
                if cari_q not in blob:
                    continue
            if durum_q and (r.get("evrak_durumu") or r.get("durum") or "").upper() != durum_q:
                continue
            if odeme_q != "Tümü" and (r.get("odeme_durumu") or "") != odeme_q:
                continue
            if personel_q:
                pblob = turkce_normalize((
                    f"{r.get('sales_person_full_name') or ''} "
                    f"{r.get('created_by_full_name') or ''} {r.get('satisi_giren') or ''} "
                    f"{r.get('kayit_kaynagi') or ''} {r.get('kayit_cihazi') or ''}"
                ))
                if personel_q not in pblob:
                    continue
            try:
                genel = Decimal(str(r.get("genel_toplam") or 0))
            except Exception:
                genel = Decimal("0")
            if tmin is not None and genel < tmin:
                continue
            if tmax is not None and genel > tmax:
                continue
            if self._kolon_filtre:
                vals = self._satir_degerleri(r)
                uygun = True
                for i, kolon in enumerate(self.kolonlar):
                    if kolon not in self._kolon_filtre:
                        continue
                    deger = "" if i >= len(vals) or vals[i] is None else str(vals[i])
                    if deger not in self._kolon_filtre[kolon]:
                        uygun = False
                        break
                if not uygun:
                    continue
            sonuc.append(r)
        kolon, reverse = self._siralama
        def _anahtar(row):
            v = row.get(kolon)
            if kolon == "fatura_tarihi" and v is None:
                return date.min
            if kolon in ("matrah", "kdv", "genel_toplam", "toplam", "kapanan_tutar", "acik_tutar"):
                try:
                    return Decimal(str(row.get("genel_toplam") if kolon == "toplam" else row.get(kolon) or 0))
                except Exception:
                    return Decimal("0")
            return str(v or "").lower()

        from database.islem_siralama import kayitlari_sirala

        # Varsayılan: tarih ve işlem saati ↓
        sonuc = kayitlari_sirala(sonuc, tarih="fatura_tarihi",
                                 azalan=bool(reverse) if kolon == "fatura_tarihi" else True)
        if kolon != "fatura_tarihi":
            sonuc.sort(key=_anahtar, reverse=reverse)
        self._filtreli = sonuc
        self._sayfa = min(self._sayfa, max(0, (len(sonuc) - 1) // SAYFA_BOYUTU))
        self._tabloyu_doldur()

    def _sirala(self, kolon: str):
        map_kolon = {
            "no": "fatura_no",
            "ted_no": "tedarikci_fatura_no",
            "tarih": "fatura_tarihi",
            "cari_kod": "cari_kodu",
            "cari_ad": "cari_ad",
            "vergi": "vergi_no",
            "durum": "durum",
            "muhasebe": "muhasebe_durumu",
            "matrah": "matrah",
            "kdv": "kdv",
            "toplam": "genel_toplam",
            "kapanan": "kapanan_tutar",
            "acik": "acik_tutar",
            "odeme": "odeme_durumu",
            "pb": "para_birimi",
            "personel": "sales_person_full_name",
            "olusturma": "olusturma_tarihi",
        }
        gercek = map_kolon.get(kolon, kolon)
        self._siralama_kolon = kolon
        if self._siralama[0] == gercek:
            self._siralama = (gercek, not self._siralama[1])
        else:
            self._siralama = (gercek, True)
        self._filtre_uygula()

    def _tabloyu_doldur(self, *, sayfa_degisti: bool = False):
        secim = getattr(self, "_secim", None)
        from islem_liste_sira_ui import gorunum_al, gorunum_ver

        gorunum = (None, 0.0) if sayfa_degisti else gorunum_al(self.tablo)
        onceki_isaret = set(getattr(secim, "isaretli", set()) or ())
        for i in self.tablo.get_children():
            self.tablo.delete(i)
        bas = self._sayfa * SAYFA_BOYUTU
        dilim = self._filtreli[bas : bas + SAYFA_BOYUTU]
        for sira, r in enumerate(dilim):
            iid = str(r["id"])
            vals = self._satir_degerleri(r)
            self.tablo.insert(
                "", "end", iid=iid,
                values=secim.values_ile(iid, vals) if secim else vals,
                tags=("cift" if sira % 2 else "tek",),
            )
        if secim is not None:
            secim.yenile_sonrasi_koru(onceki_isaret)
            if sayfa_degisti:
                # Sayfa değişiminde diğer sayfadaki işaretler silinmesin
                secim.isaretli |= onceki_isaret
                secim.sayac_guncelle()
        gorunum_ver(self.tablo, gorunum)
        self._basliklari_guncelle()
        toplam = len(self._filtreli)
        sayfa_say = max(1, (toplam + SAYFA_BOYUTU - 1) // SAYFA_BOYUTU)
        sigma = Decimal("0")
        for r in self._filtreli:
            try:
                sigma += Decimal(str(r.get("genel_toplam") or 0))
            except Exception:
                pass
        aktif = len(self._kolon_filtre)
        parcalar = [
            f"{toplam} kayıt",
            f"Sayfa {self._sayfa + 1}/{sayfa_say}",
            f"{SAYFA_BOYUTU}/sayfa",
            f"Σ Toplam: {_para(sigma)}",
        ]
        if aktif:
            parcalar.append(f"Kolon filtre: {aktif}")
        self.ozet.configure(text="  |  ".join(parcalar))

    def _onceki(self):
        if self._sayfa > 0:
            self._sayfa -= 1
            self._tabloyu_doldur(sayfa_degisti=True)

    def _sonraki(self):
        max_s = max(0, (len(self._filtreli) - 1) // SAYFA_BOYUTU)
        if self._sayfa < max_s:
            self._sayfa += 1
            self._tabloyu_doldur(sayfa_degisti=True)

    def _secili_id(self, *, sessiz: bool = False) -> int | None:
        sec = self.tablo.selection()
        if not sec:
            if not sessiz:
                messagebox.showinfo("Seçim", "Lütfen bir fatura seçin.", parent=self)
            return None
        try:
            return int(sec[0])
        except (TypeError, ValueError):
            return None

    def _tablo_sol_tik(self, event):
        """Evrak No / Kayıt No hücresine tek tık → id ile aç. Seç kutusu belge açmaz."""
        secim = getattr(self, "_secim", None)
        if secim is not None and secim.acma_yok_mu(event):
            return "break"
        try:
            if self.tablo.identify_region(event.x, event.y) != "cell":
                return
            kolon_id = self.tablo.identify_column(event.x)
            satir_id = self.tablo.identify_row(event.y)
        except tk.TclError:
            return
        # Seç sütunu #1 ise Evrak No / Kayıt No #2
        hedef = "#2" if self.tree_kolonlar and self.tree_kolonlar[0] == "sec" else "#1"
        if not satir_id or kolon_id != hedef:
            return
        try:
            self.tablo.selection_set(satir_id)
            self.tablo.focus(satir_id)
        except tk.TclError:
            pass
        self.after_idle(self.seciliyi_ac)

    def _tablo_cift_tik(self, event):
        """Çift tık: satırın iid'si (fatura kimliği) ile açar; Seç kutusu açmaz."""
        secim = getattr(self, "_secim", None)
        if secim is not None and secim.acma_yok_mu(event):
            return "break"
        satir_id = self.tablo.identify_row(event.y)
        if not satir_id:
            return "break"
        try:
            self.tablo.selection_set(satir_id)
            self.tablo.focus(satir_id)
        except tk.TclError:
            pass
        self.seciliyi_ac()
        return "break"

    def seciliyi_ac(self):
        fatura_id = self._secili_id()
        if fatura_id is None:
            return
        # Tür doğrulama (ham listeden) — satır sırası / no metni değil, iid=id
        kayit = next((r for r in self._filtreli if r.get("id") == fatura_id), None)
        if not kayit or kayit.get("document_type") != self.document_type:
            messagebox.showerror(
                "Tür uyuşmazlığı",
                "Seçilen belge bu fatura ekranının türüne ait değil.",
                parent=self,
            )
            return
        ac = getattr(self.kart, "bagli_listeden_fatura_ac", None)
        if not callable(ac):
            messagebox.showerror("Açma", "Fatura ekranı liste açmayı desteklemiyor.", parent=self)
            return
        try:
            # Açılışta tam liste yenileme geciktirir; kayıt sonrası kart Destroy/yenile yeterlidir.
            ac(fatura_id, document_type=self.document_type)
        except Exception as hata:
            messagebox.showerror("Açma", str(hata), parent=self)
