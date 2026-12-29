"""Kasalar ekranından kayıtlı finans evrakını görüntüleme, düzenleme ve silme."""
from __future__ import annotations

import logging
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from database import kasa_evrak_service as servis
from database.access import yetki_var
from database.islem_saati import ISTANBUL, saat_goster
from tutar_bicim import tr_tutar

ORTAK = {"transfer", "aktarim", "bagimsiz", "fatura", "iade", "cari"}


def _tarih(v):
    return v.strftime("%d.%m.%Y") if hasattr(v, "strftime") else str(v or "—")


def _zaman(v):
    if not v:
        return "Bilinmiyor"
    if isinstance(v, datetime):
        if v.tzinfo is not None:
            v = v.astimezone(ISTANBUL)
        return v.strftime("%d.%m.%Y %H:%M:%S")
    return str(v)


def _para(v, pb="TRY"):
    return f"{tr_tutar(v)} {pb or 'TRY'}"


def _baslik(d):
    if d["tur"] == "transfer":
        return servis.TRANSFERLER[d["transfer"]][4]
    if d["tur"] == "aktarim":
        return f"Aktarılmış Kasa Hareketi — {d['hareket_turu']}"
    return d["hareket_turu"] or "Kasa Hareketi"


class KasaEvrakDialog(tk.Toplevel):
    def __init__(self, parent, veri: dict):
        super().__init__(parent)
        self.d = veri
        self.degisti = False
        self.duzenleniyor = False
        self.kaydedilmemis = False
        self._mesgul = False
        self._onceki_grab = None
        self.alanlar = {}
        self.transient(parent.winfo_toplevel())
        self.geometry("820x650")
        self.minsize(680, 500)
        self.protocol("WM_DELETE_WINDOW", self.kapat)
        self.bind("<Escape>", lambda _e: self.kapat())
        self._ciz()
        try:
            g = self.grab_current()
            if g is not None and g is not self:
                self._onceki_grab = g
            self.grab_set()
        except tk.TclError:
            pass

    def _ciz(self):
        for w in self.winfo_children():
            w.destroy()
        d = self.d
        h = d["secili"]
        pb = servis._pb_deger(h.get("para_birimi"))
        self.title(f"{_baslik(d)} — {d['belge_no']}")
        ana = ttk.Frame(self, padding=12)
        ana.pack(fill="both", expand=True)
        alt = ttk.Frame(ana)
        alt.pack(side="bottom", fill="x", pady=(10, 0))

        ttk.Label(ana, text=f"{_baslik(d)}  ·  {d['belge_no']}",
                  font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(0, 8))
        form = ttk.Frame(ana)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        self.alanlar = {}
        self._haritalar = {}
        satir = [0]

        def ekle(etiket, widget):
            ttk.Label(form, text=etiket).grid(row=satir[0], column=0, sticky="w", padx=(0, 12), pady=3)
            widget.grid(row=satir[0], column=1, sticky="ew", pady=3)
            satir[0] += 1
            return widget

        def sabit(etiket, deger):
            ekle(etiket, ttk.Label(form, text=str(deger if deger not in (None, "") else "—"), wraplength=580))

        def giris(ad, etiket, deger):
            v = tk.StringVar(self, value=str(deger or ""))
            w = ttk.Entry(form, textvariable=v)
            self.alanlar[ad] = (v, w, "entry")
            ekle(etiket, w)

        sec = None
        if d["tur"] in ORTAK:
            sec = servis.secenekler()

        def combo(ad, etiket, secenekler, mevcut):
            harita = {f"{ad_} [#{kid}]": int(kid) for kid, ad_ in secenekler}
            v = tk.StringVar(self)
            for et, kid in harita.items():
                if mevcut is not None and kid == int(mevcut):
                    v.set(et)
                    break
            w = ttk.Combobox(form, textvariable=v, values=list(harita), state="disabled")
            self.alanlar[ad] = (v, w, "combo")
            self._haritalar[ad] = harita
            ekle(etiket, w)

        def hesaplar(tur=None, mevcut=None):
            sonuc = []
            for a in (sec or {}).get("hesaplar", []):
                if mevcut is not None and int(a["id"]) == int(mevcut):
                    sonuc.append((a["id"], a["ad"]))
                    continue
                if not a["aktif"] or a["pb"] != pb:
                    continue
                if tur == "KASA" and a["tur"] != "KASA":
                    continue
                if tur == "BANKA" and a["tur"] not in ("BANKA", "KREDİ KARTI"):
                    continue
                if tur is None and (a["tur"] not in ("KASA", "BANKA") or a["alt"] in ("POS", "KREDI_KARTI")):
                    continue
                sonuc.append((a["id"], a["ad"]))
            return sonuc

        sabit("Belge No", d["belge_no"])
        if d["tur"] in ORTAK:
            giris("tarih", "Tarih", _tarih(h["tarih"]))
        else:
            sabit("Tarih", _tarih(h["tarih"]))
        z = d.get("zaman") or {}
        sabit("İşlem Saati", saat_goster(z.get("islem_saati")))
        sabit("Kayıt Zamanı", _zaman(z.get("kayit_zamani")))
        if z.get("guncelleme_zamani"):
            sabit("Son Değişiklik", _zaman(z.get("guncelleme_zamani")))

        if d["tur"] == "transfer":
            c, g = d["bacaklar"]
            t = servis.TRANSFERLER[d["transfer"]]
            combo("kaynak_hesap_id", "Kaynak Hesap", hesaplar(t[2], c["hesap_id"]), c["hesap_id"])
            combo("hedef_hesap_id", "Hedef Hesap", hesaplar(t[3], g["hesap_id"]), g["hesap_id"])
        elif d["tur"] in ORTAK:
            combo("hesap_id", "Kasa / Banka", hesaplar(None, h["hesap_id"]), h["hesap_id"])
        else:
            sabit("Kasa / Banka", h.get("hesap_adi"))

        if d["tur"] in ORTAK:
            giris("tutar", f"Tutar ({pb})", tr_tutar(h["tutar"]))
        else:
            sabit("Tutar", _para(h["tutar"], pb))
        if pb != "TRY":
            sabit("Kur / TL Karşılığı", f"{h.get('kur')} / {_para(h.get('tl_karsiligi'), 'TRY')}")

        if d["tur"] == "cari":
            cariler = [(c["id"], c["ad"]) for c in sec["cariler"]]
            if d.get("cari_id") and not any(c[0] == int(d["cari_id"]) for c in cariler):
                cariler.append((int(d["cari_id"]), d.get("cari") or str(d["cari_id"])))
            combo("cari_id", "Cari", cariler, d.get("cari_id"))
        elif d.get("cari"):
            sabit("Cari", d["cari"])

        if d["tur"] in ORTAK:
            giris("aciklama", "Açıklama", h.get("aciklama") or "")
        else:
            sabit("Açıklama", h.get("aciklama"))
        if d["tur"] in ("fatura", "iade"):
            sabit("Kaynak Belge", d["kaynak_belge"])
            if d["tur"] == "fatura":
                sabit("Fatura Toplamı / Ödenen",
                      f"{_para(d.get('fatura_toplam'), pb)} / {_para(d.get('fatura_odenen'), pb)}")

        notlar = list(d.get("notlar") or [])
        if d.get("hata"):
            notlar.append(d["hata"] + " Bu kayıt salt okunur gösteriliyor.")
        if d["tur"] in ("fatura", "iade"):
            notlar.append(
                "Bu ekrandaki değişiklikler yalnız seçili ödeme/tahsilat payını kapsar. "
                "Cari ve ticari satırlar Kaynak Faturayı Aç ile kaynak belgeden değiştirilir."
            )
        elif d["tur"] == "transfer":
            notlar.append("Kaydetme ve silme, transferin giriş ve çıkış bacaklarının ikisini birlikte kapsar.")
        elif d["tur"] == "aktarim" and not notlar:
            notlar.append("Bu kayıt bağımsız kasa hareketi olarak aktarılmıştır. Özgün belge numarası korunur.")
        if not z.get("islem_saati"):
            notlar.append("Gerçek işlem saati kayıtlı değil. Kayıt Zamanı, sisteme kaydedildiği teknik zamandır.")
        if notlar:
            ttk.Label(ana, text="\n".join(notlar), wraplength=770,
                      foreground="#a33" if d.get("hata") else "#555").pack(anchor="w", fill="x", pady=(8, 4))

        detay = ttk.Treeview(ana, columns=("tur", "hesap", "tarih", "tutar", "pb"), show="headings", height=5)
        for k, ad, gen in (
            ("tur", "Hareket / Bağlantı", 210), ("hesap", "Hesap / Belge", 230),
            ("tarih", "Tarih", 100), ("tutar", "Tutar", 110), ("pb", "PB", 55),
        ):
            detay.heading(k, text=ad)
            detay.column(k, width=gen, anchor="e" if k == "tutar" else "w")
        detay.pack(fill="both", expand=True, pady=(6, 0))
        for b in d["bacaklar"]:
            secili = int(b["id"]) == int(d["id"])
            iid = detay.insert("", "end", values=(
                ("► " if secili else "") + (b["hareket_turu"] or ""),
                b["hesap_adi"], _tarih(b["tarih"]), tr_tutar(b["tutar"]),
                servis._pb_deger(b.get("para_birimi")),
            ))
            if secili:
                detay.selection_set(iid)
        for k in d.get("kapatmalar") or []:
            detay.insert("", "end", values=("Kapama", f"{k['kaynak']} → {k['hedef'] or ''}", "", tr_tutar(k["tutar"]), pb))
        for o in d.get("diger_odemeler") or []:
            detay.insert("", "end", values=("Aynı belgenin diğer ödemesi", o["hesap"], "", tr_tutar(o["tutar"]), o["para_birimi"]))

        self.btn_duzenle = ttk.Button(alt, text="Düzenle", command=self.duzenle)
        self.btn_kaydet = ttk.Button(alt, text="Kaydet / Güncelle", command=self.kaydet)
        self.btn_vazgec = ttk.Button(alt, text="Vazgeç", command=self.vazgec)
        self.btn_sil = ttk.Button(alt, text="Kalıcı Sil", command=self.sil)
        if d["tur"] in ORTAK:
            self.btn_duzenle.pack(side="left", padx=(0, 6))
            self.btn_kaydet.pack(side="left", padx=(0, 6))
            self.btn_vazgec.pack(side="left", padx=(0, 6))
            self.btn_sil.pack(side="left", padx=(0, 6))
        if d["tur"] in ("fatura", "iade"):
            ttk.Button(alt, text="Kaynak Faturayı Aç", command=self.kaynak_ac).pack(side="left", padx=(0, 6))
        ttk.Button(alt, text="Kapat", command=self.kapat).pack(side="right")
        self._ilk = self._ham()
        self._mod(False)

    def _ham(self):
        return {ad: v.get() for ad, (v, _w, _t) in self.alanlar.items()}

    def _mod(self, aktif):
        self.duzenleniyor = bool(aktif)
        self.kaydedilmemis = bool(aktif)
        for _ad, (_v, w, tur) in self.alanlar.items():
            w.configure(state=("readonly" if tur == "combo" else "normal") if aktif else "disabled")
        ortak = self.d["tur"] in ORTAK
        self.btn_duzenle.configure(state="normal" if ortak and not aktif and yetki_var("finans_duzenleme") else "disabled")
        self.btn_kaydet.configure(state="normal" if aktif else "disabled")
        self.btn_vazgec.configure(state="normal" if aktif else "disabled")
        self.btn_sil.configure(
            state="normal" if ortak and not aktif and yetki_var("finans_duzenleme") and yetki_var("iptal", "silme")
            else "disabled"
        )

    def duzenle(self):
        if self.d["tur"] in ORTAK and yetki_var("finans_duzenleme"):
            self._mod(True)

    def vazgec(self):
        for ad, deger in self._ilk.items():
            self.alanlar[ad][0].set(deger)
        self._mod(False)

    def _veriler(self):
        simdi = self._ham()
        sonuc = {}
        for ad, deger in simdi.items():
            if deger == self._ilk.get(ad):
                continue
            if ad in self._haritalar:
                if deger not in self._haritalar[ad]:
                    raise ValueError("Listeden geçerli bir seçim yapın.")
                sonuc[ad] = self._haritalar[ad][deger]
            else:
                sonuc[ad] = deger
        return sonuc

    def kaydet(self):
        if self._mesgul or not self.duzenleniyor:
            return
        self._mesgul = True
        try:
            veriler = self._veriler()
            if not veriler:
                self._mod(False)
                return
            sonuc = servis.guncelle(self.d, veriler)
        except Exception as e:
            messagebox.showerror("Kaydedilemedi", str(e), parent=self)
            return
        finally:
            self._mesgul = False
        self._mod(False)
        if sonuc.get("degisti"):
            self.degisti = True
        self._yeniden_yukle()

    def _yeniden_yukle(self):
        try:
            yeni = servis.getir(int(self.d["id"]))
            if yeni["firma"] != self.d["firma"]:
                self.destroy_dialog()
                return
            self.d = yeni
            self._ciz()
        except Exception as e:
            messagebox.showinfo("Kasa Evrakı", f"Evrak yeniden görüntülenemedi: {e}", parent=self)
            self.destroy_dialog()

    def silme_metni(self):
        d = self.d
        h = d["secili"]
        pb = servis._pb_deger(h.get("para_birimi"))
        if d["tur"] == "transfer":
            kapsam = "Transferin giriş ve çıkış bacakları birlikte silinecek."
        elif d["tur"] == "fatura":
            kapsam = f"Yalnız bu ödeme/tahsilat silinecek. {d['kaynak_belge']} faturası, stok ve diğer ödemeler korunacak."
        elif d["tur"] == "iade":
            kapsam = f"Yalnız bu para iadesi/tahsilatı silinecek. {d['kaynak_belge']} iade belgesi korunacak."
        elif d["tur"] == "cari":
            kapsam = "Kasa hareketi ve bağlı cari hareket silinecek; bu evrakın kapattığı tutarlar yeniden açılacak."
        else:
            kapsam = "Yalnız bu bağımsız kasa hareketi silinecek."
        if d.get("aktarim"):
            kapsam += "\nSilinen aktarım kaydı yeniden aktarımda oluşturulmayacak."
        hesap = ", ".join(dict.fromkeys(b["hesap_adi"] for b in d["bacaklar"]))
        return (
            f"{_baslik(d)}\nBelge No: {d['belge_no']}\nTarih: {_tarih(h['tarih'])}\n"
            f"Tutar: {_para(h['tutar'], pb)}\nHesap: {hesap}\n\n{kapsam}\n\nKalıcı olarak silinsin mi?"
        )

    def sil(self):
        if self._mesgul or self.duzenleniyor or self.d["tur"] not in ORTAK:
            return
        self._mesgul = True
        try:
            if not messagebox.askyesno("Kalıcı Sil", self.silme_metni(), parent=self, default="no"):
                return
            servis.sil(self.d)
        except Exception as e:
            messagebox.showerror("Silinemedi", str(e), parent=self)
            return
        finally:
            self._mesgul = False
        self.degisti = True
        self.destroy_dialog()

    def kaynak_ac(self):
        if self.duzenleniyor:
            messagebox.showinfo("Kaynak Fatura", "Önce ödeme düzenlemesini kaydedin veya Vazgeç'i kullanın.", parent=self)
            return
        try:
            guncel = servis.getir(int(self.d["id"]))
            if (
                guncel["firma"] != self.d["firma"]
                or guncel["kaynak_id"] != self.d["kaynak_id"]
                or guncel["kaynak_tur"] != self.d["kaynak_tur"]
            ):
                raise ValueError("Kaynak belge veya firma değişmiş. Evrakı yeniden açın.")
            kt, kid = guncel["kaynak_tur"], int(guncel["kaynak_id"])
            if kt == "hizmet":
                from database.hizmet_faturasi_service import HizmetFaturasiService
                from hizmet_fatura_ui import HizmetFaturaDialog

                f = HizmetFaturasiService.getir(kid)
                if not f:
                    raise ValueError("Hizmet faturası bulunamadı.")
                dlg = HizmetFaturaDialog(self, hizmet_turu=f.fatura_turu, fatura=f)
                self.wait_window(dlg)
            else:
                from belge_onizleme_ui import belge_id_ile_ac

                if not belge_id_ile_ac(self, belge_id=kid, belge_turu=kt):
                    raise ValueError("Kaynak belge açılamadı.")
        except Exception as e:
            messagebox.showerror("Kaynak Fatura", str(e), parent=self)
            return
        if self.winfo_exists():
            try:
                self.grab_set()
            except tk.TclError:
                pass
            self.degisti = True
            self._yeniden_yukle()

    def kapat(self):
        if self._mesgul:
            return
        if self.duzenleniyor and self._ham() != self._ilk:
            if not messagebox.askyesno("Kaydedilmemiş değişiklik", "Kaydedilmemiş değişiklikler bırakılıp pencere kapatılsın mı?",
                                       parent=self, default="no"):
                return
        self.destroy_dialog()

    def destroy_dialog(self):
        self.kaydedilmemis = False
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()
        try:
            if self._onceki_grab is not None and self._onceki_grab.winfo_exists():
                self._onceki_grab.grab_set()
        except tk.TclError:
            logging.getLogger(__name__).debug("Önceki pencere odağı geri alınamadı", exc_info=True)
