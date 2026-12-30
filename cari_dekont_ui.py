# -*- coding: utf-8 -*-
"""Cari kart — Borç / Alacak Dekontu penceresi."""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from tkinter import messagebox, ttk
import uuid

from database.cari_bakiye_service import net_bakiye
from database.cari_dekont_service import (
    DEKONT_ALACAK,
    DEKONT_BORC,
    CariDekontService,
)
from database.cari_dekont_kart import firma_kimligi, kart_etiketi, nitelik
from tutar_bicim import tr_tutar, tutar_alani, tutar_coz


def _net_tutar(cari_id: int) -> Decimal:
    """net_bakiye dict döner; UI için Decimal net tutar çıkar."""
    try:
        nb = net_bakiye(int(cari_id))
        if isinstance(nb, dict):
            return Decimal(str(nb.get("bakiye") if nb.get("bakiye") is not None else 0))
        return Decimal(str(nb or 0))
    except Exception:
        return Decimal("0")


def _kart_acabilir() -> bool:
    from database.access import yazma_zorunlu

    try:
        yazma_zorunlu()
        return True
    except Exception:
        return False


class CariDekontDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        cari,
        *,
        dekont_tur: str = DEKONT_BORC,
        kayit: dict | None = None,
        duzenle: bool = True,
    ):
        super().__init__(parent)
        self.cari = cari
        self.kayit = kayit
        self.duzenle = True if kayit is None else bool(duzenle)
        self.dekont_tur = (
            DEKONT_ALACAK if (dekont_tur or "").upper() == DEKONT_ALACAK else DEKONT_BORC
        )
        if kayit and kayit.get("dekont_tur"):
            self.dekont_tur = kayit["dekont_tur"]
        self.result = None
        self.borc_mu = self.dekont_tur == DEKONT_BORC
        self.nitelik_kod = nitelik(self.dekont_tur)
        self.kart_etiketi = kart_etiketi(self.nitelik_kod)
        self.firma = firma_kimligi()
        self.kart = None
        self._kart_metni = ""
        self._anahtar = str(uuid.uuid4())  # aynı formun tekrar gönderimi ikinci dekont üretmez
        self._kayit_isleniyor = False
        baslik = "Borç Dekontu" if self.dekont_tur == DEKONT_BORC else "Alacak Dekontu"
        if kayit and not self.duzenle:
            baslik = f"{baslik} — Görüntüle"
        elif kayit:
            baslik = f"{baslik} — Düzenle"
        self.title(f"{baslik} — {cari.cari_kodu}")
        self.transient(parent)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        try:
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except Exception:
            pass

        try:
            self._form_kur(baslik)
        except Exception as exc:
            # Başlık set edildikten sonra patlarsa boş pencere kalmasın
            try:
                messagebox.showerror("Dekont açılamadı", str(exc), parent=parent)
            except Exception:
                pass
            try:
                self.destroy()
            except Exception:
                pass
            raise RuntimeError(f"Dekont formu kurulamadı: {exc}") from exc

    def _form_kur(self, baslik: str) -> None:
        bakiye = _net_tutar(int(self.cari.id))
        yon = "B" if bakiye > 0 else ("A" if bakiye < 0 else "Kapalı")

        govde = ttk.Frame(self, padding=12)
        govde.pack(fill="both", expand=True)
        ttk.Label(
            govde,
            text=(
                f"{self.cari.cari_kodu} — {self.cari.unvan}\n"
                f"Tür: {self.cari.cari_turu or '—'}  ·  Mevcut net: {tr_tutar(abs(bakiye), birim='TL')} {yon}\n"
                f"İşlem: {baslik} (cari muhasebe hesabını "
                f"{'borçlandırır' if self.dekont_tur == DEKONT_BORC else 'alacaklandırır'})"
            ),
            justify="left",
        ).pack(anchor="w")

        form = ttk.Frame(govde)
        form.pack(fill="x", pady=10)
        kayit = self.kayit or {}
        satir = 0
        if kayit:
            ttk.Label(form, text="Belge").grid(row=satir, column=0, sticky="w", pady=4)
            self.belge = ttk.Entry(form, width=22)
            self.belge.grid(row=satir, column=1, sticky="w", padx=8)
            self.belge.insert(0, kayit.get("belge_no") or "")
            self.belge.configure(state="readonly")
            satir += 1
            ttk.Label(form, text="Cari kodu").grid(row=satir, column=0, sticky="w", pady=4)
            self.cari_kod = ttk.Entry(form, width=18)
            self.cari_kod.grid(row=satir, column=1, sticky="w", padx=8)
            self.cari_kod.insert(0, kayit.get("cari_kodu") or self.cari.cari_kodu)
            satir += 1
            ttk.Label(form, text="Yön").grid(row=satir, column=0, sticky="w", pady=4)
            yon_yazi = (
                f"Borç {tr_tutar(kayit.get('borc') or 0, birim='TL')} / "
                f"Alacak {tr_tutar(kayit.get('alacak') or 0, birim='TL')}"
            )
            ttk.Label(form, text=yon_yazi).grid(row=satir, column=1, sticky="w", padx=8)
            satir += 1
            ttk.Label(form, text="Döviz / kur").grid(row=satir, column=0, sticky="w", pady=4)
            ttk.Label(
                form,
                text=f"{kayit.get('para_birimi') or 'TRY'}  ·  kur {kayit.get('kur') or 1}",
            ).grid(row=satir, column=1, sticky="w", padx=8)
            satir += 1

        ttk.Label(form, text="Tarih").grid(row=satir, column=0, sticky="w", pady=4)
        self.tarih = ttk.Entry(form, width=14)
        self.tarih.grid(row=satir, column=1, sticky="w", padx=8)
        if kayit and kayit.get("tarih"):
            tarih = kayit["tarih"]
            self.tarih.insert(0, tarih.strftime("%d.%m.%Y") if hasattr(tarih, "strftime") else str(tarih))
        else:
            self.tarih.insert(0, date.today().strftime("%d.%m.%Y"))
        satir += 1

        ttk.Label(form, text="Tutar").grid(row=satir, column=0, sticky="w", pady=4)
        self.tutar = ttk.Entry(form, width=18)
        self.tutar.grid(row=satir, column=1, sticky="w", padx=8)
        tutar_alani(self.tutar)
        if kayit:
            self.tutar.insert(0, tr_tutar(kayit.get("tutar") or 0))
        satir += 1

        ttk.Label(form, text="Karşı nitelik").grid(row=satir, column=0, sticky="w", pady=4)
        self.nitelik = ttk.Label(form, text=(
            "Gelir artar (gelir hesabı alacak)" if self.borc_mu else "Gider artar (gider hesabı borç)"))
        self.nitelik.grid(row=satir, column=1, sticky="w", padx=8)
        satir += 1

        ttk.Label(form, text=f"{self.kart_etiketi} *").grid(row=satir, column=0, sticky="w", pady=4)
        kutu = ttk.Frame(form)
        kutu.grid(row=satir, column=1, sticky="ew", padx=8)
        self.karsi = ttk.Entry(kutu, width=34)
        self.karsi.pack(side="left", fill="x", expand=True)
        if self.duzenle:
            ttk.Button(kutu, text="Seç…", width=6, command=self.kart_sec).pack(side="left", padx=(4, 0))
            if _kart_acabilir():
                ttk.Button(kutu, text="Yeni Hizmet Kartı", command=self.yeni_kart).pack(side="left", padx=(4, 0))
            self.karsi.bind("<Return>", lambda _e: self.kart_sec())
            self.karsi.bind("<F10>", lambda _e: self.kart_sec())
            self.karsi.bind("<KeyRelease>", self._kart_yazildi)
        satir += 1
        self.kart_bilgi = tk.Label(form, text="", justify="left", anchor="w", wraplength=420)
        self.kart_bilgi.grid(row=satir, column=1, sticky="w", padx=8)
        satir += 1

        self.kaynak = None
        self._kaynaklar = {}
        if kayit and not kayit.get("hizmet_id") and self.duzenle and not kayit.get("yon_uyumsuz"):
            try:
                adaylar = CariDekontService.dekont_kaynak_adaylari(int(kayit["id"]))
            except Exception:
                adaylar = []
            if adaylar:
                ttk.Label(form, text="Ayrı gelir/gider kaydı").grid(row=satir, column=0, sticky="w", pady=4)
                yok = "Yok — tutar bu dekontla rapora girer"
                for a in adaylar:
                    self._kaynaklar[f"{a['belge_no']} · {tr_tutar(a['tutar'], birim='TL')} · {a['aciklama'][:30]}"] = (
                        a["kaynak"], a["id"])
                bagli = [m for m, a in zip(self._kaynaklar, adaylar) if a["bagli"]]
                self.kaynak = ttk.Combobox(form, state="readonly", width=50,
                                           values=([] if bagli else [yok]) + list(self._kaynaklar))
                self.kaynak.set(bagli[0] if bagli else yok)
                self.kaynak.grid(row=satir, column=1, sticky="ew", padx=8)
                self.kaynak.bind("<<ComboboxSelected>>", lambda _e: self._onizle())
                satir += 1

        ttk.Label(form, text="Açıklama").grid(row=satir, column=0, sticky="w", pady=4)
        self.aciklama = ttk.Entry(form, width=42)
        self.aciklama.grid(row=satir, column=1, sticky="ew", padx=8)
        self.aciklama.insert(0, (kayit.get("aciklama") if kayit else None) or baslik.split(" — ")[0])
        form.columnconfigure(1, weight=1)

        if kayit.get("hizmet_id"):
            self._kart_ata(kayit)
        elif kayit:
            eski = f" Eski kayıt: {kayit.get('karsi_nitelik')} {kayit.get('karsi_hesap') or ''}".rstrip()
            self._bilgi(f"Bu eski dekontta hizmet kartı yok.{eski}", hata=True)
        else:
            self._bilgi("Kod veya ad yazıp Enter'a basın ya da Seç… ile listeden seçin.")
        if kayit.get("yon_uyumsuz"):
            self._bilgi("Kayıtlı cari yön dekont türüyle uyumsuz. Bu kayıt düzenlenemez; "
                        "inceleyip gerekirse silerek yeniden girin.", hata=True)
            self.duzenle = False
        if kayit and not self.duzenle:
            for alan in (self.tarih, self.tutar, self.karsi, self.aciklama, getattr(self, "cari_kod", None)):
                if alan is not None:
                    alan.configure(state="readonly")

        # ttk.Label bazı temalarda foreground kabul etmez → tk.Label
        self.onizle_lbl = tk.Label(govde, text="", justify="left", fg="#1565c0", anchor="w", wraplength=600)
        self.onizle_lbl.pack(anchor="w", pady=4)
        self.tutar.bind("<FocusOut>", lambda _e: self._onizle(), add="+")

        alt = ttk.Frame(govde)
        alt.pack(side="bottom", fill="x", pady=(8, 0))
        if self.kayit and not self.duzenle:
            ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
            self._kaydet_btn = None
        else:
            ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right")
            self._kaydet_btn = ttk.Button(alt, text="Kaydet", command=self.kaydet)
            self._kaydet_btn.pack(side="right", padx=8)
        self._onizle()
        self.update_idletasks()
        self.minsize(max(640, self.winfo_reqwidth()), self.winfo_reqheight() + 30)

    def _bilgi(self, metin, hata=False):
        self.kart_bilgi.configure(text=metin, fg="#c62828" if hata else "#555555")

    def _kart_ata(self, kart):
        from database.models.hizmet import gider_sinifi_etiket

        self.kart = dict(kart)
        self._kart_metni = f"{kart['hizmet_kodu']} — {kart['hizmet_adi']}"
        self.karsi.delete(0, "end")
        self.karsi.insert(0, self._kart_metni)
        parca = []
        if kart.get("gider_sinifi"):
            parca.append(f"Sınıf: {gider_sinifi_etiket(kart['gider_sinifi'])}")
        if kart.get("hesap_kodu"):
            parca.append(f"Karşı hesap: {kart['hesap_kodu']}")
        if kart.get("mevcut_kaynak_no"):
            parca.append(f"Tutar {kart['mevcut_kaynak_no']} kaydında sayılıyor")
        self._bilgi("  ·  ".join(parca) or "Kart seçildi.")

    def _kart_yazildi(self, _e=None):
        if self.kart and self.karsi.get() != self._kart_metni:
            self.kart = None
            self._bilgi("Seçim kaldırıldı. Listeden bir kart seçin.", hata=True)
            self._onizle()

    def _alt_pencere(self, dialog):
        self.wait_window(dialog)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        return getattr(dialog, "result", None)

    def _kart_uygula(self, hizmet_id):
        if hizmet_id is None:
            return
        kayit = self.kayit or {}
        try:
            kart = kayit if kayit.get("hizmet_id") == hizmet_id else CariDekontService.dekont_kart_onizle(
                hizmet_id, self.dekont_tur)
        except Exception as exc:
            messagebox.showerror(self.kart_etiketi, str(exc), parent=self)
            return
        self._kart_ata(kart)
        self._onizle()

    def kart_sec(self):
        if not self.duzenle:
            return
        from hizmet_fatura_ui import HizmetSecDialog

        arama = "" if self.kart else self.karsi.get().strip()
        sonuc = self._alt_pencere(HizmetSecDialog(self, self.nitelik_kod, arama))
        self._kart_uygula(getattr(sonuc, "id", None))

    def yeni_kart(self):
        from gelir_gider_ui import HizmetKartiDialog

        sonuc = self._alt_pencere(HizmetKartiDialog(self, self.nitelik_kod))
        self._kart_uygula(getattr(sonuc, "id", None))

    def _secili_kaynak(self):
        return self._kaynaklar.get(self.kaynak.get()) if self.kaynak is not None else None

    def _onizle(self):
        try:
            t = Decimal(str(tutar_coz(self.tutar.get()) or 0)) if self.tutar.get().strip() else Decimal("0")
            if t <= 0:
                self.onizle_lbl.configure(text="Pozitif tutar girin.")
                return
            kayit = self.kayit or {}
            if kayit and not self.duzenle:
                borc, alacak = kayit["borc"], kayit["alacak"]
            else:
                borc, alacak = CariDekontService.dekont_cari_tutarlari(self.cari.cari_turu, self.dekont_tur, t)
            tutar = tr_tutar(t, birim="TL")
            if kayit.get("mevcut_kaynak_no") or self._secili_kaynak():
                gg = "Ayrı kayıtta sayılıyor; ikinci kez eklenmez."
            elif not self.kart:
                gg = f"{self.kart_etiketi} seçilmedi." if self.duzenle else "Hizmet kartı yok; rapora girmez."
            else:
                gg = f"{'Gelir' if self.borc_mu else 'Gider'} {tutar} artar — {self._kart_metni}"
            self.onizle_lbl.configure(text=(
                f"Cari satır: Borç {tr_tutar(borc, birim='TL')} / Alacak {tr_tutar(alacak, birim='TL')}\n"
                f"Rapor: {gg}\n"
                "Nakit/stok hareketi üretilmez."))
        except Exception as exc:
            self.onizle_lbl.configure(text=str(exc))

    def kaydet(self):
        if self._kayit_isleniyor or not self.duzenle:
            return
        try:
            try:
                tarih = datetime.strptime(self.tarih.get().strip(), "%d.%m.%Y").date()
            except ValueError:
                raise ValueError("Tarihi gg.aa.yyyy biçiminde girin.") from None
            tutar = Decimal(str(tutar_coz(self.tutar.get()) or 0))
            if tutar <= 0:
                raise ValueError("Tutar pozitif olmalıdır.")
            if not self.kart or self.karsi.get() != self._kart_metni:
                raise ValueError(f"{self.kart_etiketi} seçimi zorunludur. Listeden bir kart seçin.")
        except Exception as exc:
            messagebox.showerror("Dekont", str(exc), parent=self)
            return
        self._kayit_isleniyor = True
        self._kaydet_btn.configure(state="disabled")
        self.update_idletasks()
        ortak = dict(tarih=tarih, tutar=tutar, aciklama=self.aciklama.get().strip() or None,
                     karsi_nitelik=self.nitelik_kod, hizmet_id=int(self.kart["hizmet_id"]), firma=self.firma)
        try:
            if self.kayit:
                from database.cari_service import CariService

                hedef_id = int(self.kayit["cari_id"])
                kod = (self.cari_kod.get() or "").strip()
                if kod and kod != (self.kayit.get("cari_kodu") or ""):
                    bulunan = CariService.kod_ile_getir(kod)
                    if bulunan is None:
                        raise ValueError(f"Cari kodu bulunamadı: {kod}")
                    hedef_id = int(bulunan.id)
                sonuc = CariDekontService.dekont_guncelle(
                    int(self.kayit["id"]), cari_id=hedef_id, surum=self.kayit.get("surum"),
                    mevcut_kaynak=self._secili_kaynak(), **ortak)
            else:
                sonuc = CariDekontService.dekont_kaydet(
                    int(self.cari.id), dekont_tur=self.dekont_tur, istek_anahtari=self._anahtar, **ortak)
        except Exception as exc:
            messagebox.showerror("Dekont kaydedilemedi", str(exc), parent=self)
            self._kayit_isleniyor = False
            try:
                self._kaydet_btn.configure(state="normal")
            except tk.TclError:
                pass
            return
        self.result = sonuc
        messagebox.showinfo(
            "Dekont kaydedildi" if not self.kayit else "Dekont güncellendi",
            f"{sonuc['islem_turu']}\nBelge: {sonuc['belge_no']}",
            parent=self,
        )
        self.destroy()


def dekont_evragi_ac(parent, islem_id: int, *, duzenle: bool = False, belge_no: str | None = None) -> bool:
    """Mevcut borç/alacak dekontunu açar. Yeni belge üretmez."""
    from types import SimpleNamespace

    kayit = CariDekontService.dekont_getir(int(islem_id))
    if belge_no and kayit["belge_no"] != belge_no:
        raise ValueError("Seçilen dekont bulunamadı.")
    cari = SimpleNamespace(
        id=int(kayit["cari_id"]),
        cari_kodu=kayit.get("cari_kodu") or "",
        unvan=kayit.get("cari_unvan") or "",
        cari_turu=kayit.get("cari_turu") or "",
    )
    dialog = CariDekontDialog(
        parent,
        cari,
        dekont_tur=kayit.get("dekont_tur") or DEKONT_BORC,
        kayit=kayit,
        duzenle=duzenle,
    )
    parent.wait_window(dialog)
    return True
