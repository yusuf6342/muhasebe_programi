"""Alış, satış ve hizmet faturası ekranlarının ortak iç numara kontrolleri."""
from __future__ import annotations

import logging
import tkinter as tk
import uuid
from tkinter import messagebox, ttk

from database import fatura_no_service as n
from database.alis_fatura_kimlik import sistem_no_temizle

log = logging.getLogger(__name__)


def _firma():
    try:
        from database.database import company_db
        return (getattr(company_db, "company_id", None), str(getattr(company_db, "db_path", None)))
    except Exception:
        return None


def _yaz(entry, deger, readonly=False):
    entry.configure(state="normal")
    entry.delete(0, "end")
    entry.insert(0, deger or "")
    entry.configure(state="readonly" if readonly else "normal")


class FormNumarasi:
    def __init__(self, dialog, tur: str, entry):
        self.d = dialog
        self.tur = tur
        self.entry = entry
        self.oturum = uuid.uuid4().hex
        self.firma = _firma()
        self.otomatik = None
        self.elle = False
        self.isleniyor = False
        self.kapandi = False
        self.cerceve = None

    @property
    def kayitli(self):
        f = getattr(self.d, "fatura", None)
        return f if f is not None and getattr(f, "id", None) else None

    def seri(self):
        if self.tur == "hizmet":
            return n.hizmet_serisi(getattr(self.d, "hizmet_turu", "GIDER"))
        return self.tur

    def _firma_kontrol(self):
        if self.firma != _firma():
            raise ValueError("Aktif firma değişti. Bu formu ait olduğu firmada açın.")

    def goster(self, no):
        _yaz(self.entry, no, readonly=self.kayitli is not None)
        self.baslik(no)

    def baslik(self, no):
        d = self.d
        try:
            if self.tur == "alis":
                tb = getattr(d, "_alis_toolbar", None) or {}
                if tb.get("fatura_no"):
                    tb["fatura_no"].configure(text=no or "Yeni")
                if self.kayitli is not None:
                    d.title(d._pencere_basligi())
            elif self.tur == "satis":
                if hasattr(d, "_fatura_toolbar_meta_guncelle"):
                    d._fatura_toolbar_meta_guncelle()
            elif self.kayitli is not None:
                from muhasebe_durum_ui import baslik_guncelle
                baslik = d.title().split(" — ")[0]
                baslik_guncelle(d, baslik, "hizmet_faturasi", self.kayitli.id)
        except Exception:
            log.debug("Numara başlığı güncellenemedi", exc_info=True)

    def acilis(self) -> str:
        if self.kayitli is not None:
            return self.kayitli.fatura_no
        try:
            self._firma_kontrol()
            no = n.rezerv(self.seri(), self.oturum)
            self.otomatik = no
            return no
        except Exception as exc:
            log.exception("Yeni form numarası alınamadı")
            self.hata_bildir(str(exc))
            return ""

    def hata_bildir(self, mesaj):
        try:
            if self.cerceve is not None:
                self.durum.configure(text="Numara alınamadı")
            self.d.after_idle(lambda: self._uyari(mesaj))
        except tk.TclError:
            pass

    def _uyari(self, mesaj):
        try:
            if self.d.winfo_exists():
                messagebox.showwarning("Fatura numarası", mesaj, parent=self.d)
        except tk.TclError:
            pass

    def kur(self, cerceve=None):
        e = self.entry
        if cerceve is None:
            cerceve = e.master
        self.cerceve = cerceve
        dugmeler = ttk.Frame(cerceve)
        if cerceve is e.master and e.winfo_manager() != "pack":
            info = e.grid_info()
            if self.tur == "alis" and info and int(info.get("row", -1)) == 0:
                dugmeler.grid(row=0, column=2, columnspan=2, sticky="w")
            else:
                dugmeler.grid(row=int(info.get("row", 0)), column=4, sticky="w")
        else:
            dugmeler.pack(side="left", padx=(3, 0))

        self.duzenle_btn = ttk.Menubutton(dugmeler, text="Numara ▾", width=9)
        menu = tk.Menu(self.duzenle_btn, tearoff=0)
        menu.add_command(label="Numarayı Düzenle", command=self.duzenle)
        menu.add_command(label="Numarayı Yeniden Oluştur", command=self.yeniden)
        self.duzenle_btn.configure(menu=menu)
        self.duzenle_btn.pack(side="left")
        self.durum = ttk.Label(dugmeler, text="")
        self.durum.pack(side="left", padx=(3, 0))

        e.bind("<KeyRelease>", self._degisti, add="+")
        e.bind("<<Paste>>", lambda _e: self.d.after_idle(self._degisti), add="+")
        e.bind("<<Cut>>", lambda _e: self.d.after_idle(self._degisti), add="+")
        self.d.bind("<Destroy>", self._yok, add="+")
        if self.kayitli is None:
            e.configure(state="normal")
        else:
            e.configure(state="readonly")

    def _degisti(self, _event=None):
        if self.kayitli is not None or self.kapandi:
            return
        try:
            deger = sistem_no_temizle(self.entry.get())
        except tk.TclError:
            return
        if deger == "…":
            return
        self.elle = deger != (self.otomatik or "")
        self.d._fatura_form_kirli = True
        self.baslik(deger)

    def _mesgul(self):
        return self.isleniyor or any(
            getattr(self.d, ad, False)
            for ad in ("_kaydet_isleniyor", "_kayit_isleniyor", "_onay_isleniyor")
        )

    def duzenle(self):
        if self._mesgul():
            return
        if self.kayitli is not None:
            self.kayitli_duzelt()
            return
        if getattr(self.d, "_fatura_kilitli", False):
            messagebox.showwarning("Fatura numarası", "Bu form düzenlemeye kilitli.", parent=self.d)
            return
        self.entry.configure(state="normal")
        self.entry.focus_set()
        self.entry.selection_range(0, "end")

    def yeniden(self):
        if self._mesgul():
            return
        if self.kayitli is not None:
            self.kayitli_duzelt(yeniden=True)
            return
        if getattr(self.d, "_fatura_kilitli", False):
            messagebox.showwarning("Fatura numarası", "Bu form düzenlemeye kilitli.", parent=self.d)
            return
        try:
            self._yeni_al()
        except Exception as exc:
            log.exception("Fatura numarası yeniden oluşturulamadı")
            messagebox.showerror("Fatura numarası", str(exc), parent=self.d)

    def _yeni_al(self):
        self._firma_kontrol()
        # Önceki kayıt gerçekleşmiş ve yanıt kaybolmuş olabilir.
        mevcut = n.istek_sonucu(self.tur, self.oturum)
        if mevcut is not None:
            raise ValueError(
                f"Bu form {mevcut.fatura_no} numarasıyla daha önce kaydedilmiş. "
                "Kaydet'e basarak aynı kaydı açın; ikinci fatura oluşturulmadı."
            )
        no = n.rezerv(self.seri(), self.oturum, yeniden=True)
        self.otomatik = no
        self.elle = False
        self.goster(no)
        try:
            self.durum.configure(text="")
        except (AttributeError, tk.TclError):
            pass
        return no

    def hazirla(self, veriler):
        self._firma_kontrol()
        deger = sistem_no_temizle(self.entry.get())
        f = self.kayitli
        if f is not None:
            if deger and deger != f.fatura_no:
                raise ValueError(
                    "Kayıtlı faturanın numarasını değiştirmek için Numara ▾ → "
                    "Numarayı Düzenle işlemini kullanın."
                )
            veriler["fatura_no"] = f.fatura_no
            return
        if deger == "…":
            deger = ""
        elle = self.elle or (bool(deger) and deger != (self.otomatik or ""))
        if elle:
            deger = n.dogrula(deger)
        veriler["fatura_no"] = deger or None
        veriler["_numara_modu"] = "elle" if elle else "otomatik"
        veriler["_olusturma_kimligi"] = self.oturum

    def kaydet(self, servis, veriler, satirlar, **kwargs):
        if self.isleniyor:
            raise ValueError("Fatura kaydı devam ediyor.")
        self.isleniyor = True
        try:
            self.hazirla(veriler)
            f = self.kayitli
            fid = int(f.id) if f is not None else None
            ilk_no = veriler.get("fatura_no")
            try:
                sonuc = servis.kaydet(veriler, satirlar, fid, **kwargs)
            except n.NumaraCakismasi as exc:
                if fid is not None:
                    raise
                # Son tahsis edilen numarayı formda göster; diğer alanlara dokunma.
                if veriler.get("_numara_modu") == "otomatik" and exc.numara:
                    self.otomatik = exc.numara
                    self.elle = False
                    self.goster(exc.numara)
                secim = self._cakisma_sor(exc)
                if secim == "otomatik":
                    no = self._yeni_al()
                    veriler["fatura_no"] = no
                    veriler["_numara_modu"] = "otomatik"
                    sonuc = servis.kaydet(veriler, satirlar, None, **kwargs)
                else:
                    if secim == "elle":
                        self.d.after_idle(self._odak)
                    elif secim == "ac" and exc.fatura_id:
                        self.d.after_idle(lambda: self.mevcut_ac(exc.fatura_id))
                    raise _GosterilmisHata(str(exc)) from exc
            if sonuc is not None:
                try:
                    no = sonuc.fatura_no
                    _yaz(self.entry, no, readonly=True)
                    self.baslik(no)
                    if fid is None and ilk_no and no != ilk_no:
                        self.durum.configure(text=f"{no} kaydedildi")
                except Exception:
                    log.exception("Kaydedilen numara ekrana yazılamadı")
            return sonuc
        finally:
            self.isleniyor = False

    def _odak(self):
        try:
            self.entry.configure(state="normal")
            self.entry.focus_set()
            self.entry.selection_range(0, "end")
        except tk.TclError:
            pass

    def _cakisma_sor(self, exc):
        dlg = tk.Toplevel(self.d)
        dlg.title("Fatura numarası çakışması")
        dlg.transient(self.d.winfo_toplevel())
        dlg.resizable(False, False)
        secim = {"deger": None}
        govde = ttk.Frame(dlg, padding=14)
        govde.pack(fill="both", expand=True)
        ttk.Label(
            govde, text=str(exc) + "\n\nFormdaki ürünler ve diğer bilgiler korunuyor.",
            wraplength=460, justify="left",
        ).pack(anchor="w", pady=(0, 12))

        def bitir(deger=None):
            secim["deger"] = deger
            dlg.destroy()

        ttk.Button(govde, text="Numarayı Elle Düzelt", command=lambda: bitir("elle")).pack(fill="x", pady=2)
        ttk.Button(govde, text="Otomatik Numara ile Kaydet", command=lambda: bitir("otomatik")).pack(fill="x", pady=2)
        if exc.fatura_id:
            ttk.Button(govde, text="Mevcut Belgeyi Ayrı Aç", command=lambda: bitir("ac")).pack(fill="x", pady=2)
        ttk.Button(govde, text="Forma Dön", command=bitir).pack(fill="x", pady=2)
        dlg.protocol("WM_DELETE_WINDOW", bitir)
        dlg.bind("<Escape>", lambda _e: bitir())
        _modal(self.d, dlg)
        return secim["deger"]

    def mevcut_ac(self, fid):
        try:
            self._firma_kontrol()
            f = n._servis(self.tur).getir(int(fid))
            if f is None:
                raise ValueError("Mevcut belge bulunamadı.")
            ust = self.d.winfo_toplevel().master or self.d
            if self.tur == "alis":
                from alis_ui import AlisFaturasiDialog
                AlisFaturasiDialog(ust, fatura=f)
            elif self.tur == "satis":
                from app import SatisFaturasiDialog
                SatisFaturasiDialog(ust, fatura=f)
            else:
                from hizmet_fatura_ui import HizmetFaturaDialog
                HizmetFaturaDialog(ust, hizmet_turu=f.fatura_turu, fatura=f)
        except Exception as exc:
            log.exception("Mevcut fatura açılamadı")
            messagebox.showerror("Fatura açılamadı", str(exc), parent=self.d)

    def kayitli_duzelt(self, yeniden=False):
        from database import fatura_no_duzeltme_service as dz
        from database.access import yazma_zorunlu

        f = self.kayitli
        if f is None:
            return
        try:
            self._firma_kontrol()
            yazma_zorunlu(*dz.DUZELTME_YETKILERI[self.tur])
            with n._session() as s:
                guncel = s.get(n.model(self.tur), int(f.id))
                engel = dz.kisitlama(s, self.tur, guncel)
                if engel:
                    raise ValueError(engel)
                if guncel.fatura_no != f.fatura_no or (
                    hasattr(f, "row_version")
                    and int(guncel.row_version or 1) != int(f.row_version or 1)
                ):
                    raise ValueError(
                        "Bu fatura başka bir kullanıcı tarafından değiştirilmiş. "
                        "Formdaki bilgiler korunuyor; faturayı yeniden açın."
                    )
        except Exception as exc:
            messagebox.showwarning("Fatura numarası", str(exc), parent=self.d)
            return

        duzeltme_oturumu = uuid.uuid4().hex
        dlg = tk.Toplevel(self.d)
        dlg.title("Kayıtlı Fatura Numarasını Düzelt")
        dlg.transient(self.d.winfo_toplevel())
        dlg.resizable(False, False)
        g = ttk.Frame(dlg, padding=14)
        g.pack(fill="both", expand=True)
        ttk.Label(g, text=f"Mevcut Kayıt No: {f.fatura_no}").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Label(g, text="Yeni Kayıt No").grid(row=1, column=0, sticky="w", padx=(0, 8))
        yeni = ttk.Entry(g, width=32)
        yeni.grid(row=1, column=1, sticky="ew", pady=3)
        yeni.insert(0, f.fatura_no)
        ttk.Label(g, text="Gerekçe").grid(row=2, column=0, sticky="nw", padx=(0, 8), pady=3)
        neden = ttk.Entry(g, width=42)
        neden.grid(row=2, column=1, sticky="ew", pady=3)
        durum = {"islem": False, "tamam": False}

        def uret():
            try:
                self._firma_kontrol()
                no = n.rezerv(self.seri(), duzeltme_oturumu, yeniden=True)
                _yaz(yeni, no)
            except Exception as exc:
                messagebox.showerror("Fatura numarası", str(exc), parent=dlg)

        ttk.Button(g, text="Numarayı Yeniden Oluştur", command=uret).grid(
            row=3, column=1, sticky="w", pady=(3, 8)
        )

        def uygula():
            if durum["islem"]:
                return
            durum["islem"] = True
            try:
                self._firma_kontrol()
                sonuc = dz.duzelt(
                    self.tur, int(f.id), yeni.get(), neden.get(),
                    beklenen_versiyon=getattr(f, "row_version", None),
                    beklenen_no=f.fatura_no,
                    oturum=duzeltme_oturumu,
                )
            except Exception as exc:
                if not isinstance(exc, ValueError):
                    log.exception("Kayıtlı fatura numarası değiştirilemedi")
                messagebox.showerror("Fatura numarası değiştirilemedi", str(exc), parent=dlg)
                durum["islem"] = False
                return
            durum["tamam"] = True
            # Formdaki kaydedilmemiş alanları koru; yalnız kimlikli nesneyi güncelle.
            try:
                f.fatura_no = sonuc.fatura_no
                if hasattr(f, "row_version"):
                    f.row_version = sonuc.row_version
            except Exception:
                self.d.fatura = sonuc
            if getattr(self.d, "result", None) is not None and getattr(self.d.result, "id", None) == sonuc.id:
                try:
                    self.d.result.fatura_no = sonuc.fatura_no
                    if hasattr(self.d.result, "row_version"):
                        self.d.result.row_version = sonuc.row_version
                except Exception:
                    pass
            _yaz(self.entry, sonuc.fatura_no, readonly=True)
            self.baslik(sonuc.fatura_no)
            try:
                from database.fatura_cari_tasima_service import form_imzasi_al
                form_imzasi_al(self.d, dz.CARI_TURLERI[self.tur], self.d.fatura)
            except Exception:
                log.exception("Bağlı kayıt bilgisi yenilenemedi")
            dlg.destroy()
            listeleri_yenile(self.d)
            messagebox.showinfo(
                "Fatura numarası", f"Kayıt numarası {sonuc.fatura_no} olarak kaydedildi.", parent=self.d
            )

        alt = ttk.Frame(g)
        alt.grid(row=4, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(alt, text="Numarayı Kaydet", command=uygula).pack(side="left", padx=3)
        ttk.Button(alt, text="Vazgeç", command=dlg.destroy).pack(side="left", padx=3)
        dlg.bind("<F1>", lambda _e: (uygula(), "break")[1])
        if yeniden:
            dlg.after_idle(uret)
        yeni.focus_set()
        try:
            _modal(self.d, dlg)
        finally:
            if not durum["tamam"] and self.firma == _firma():
                try:
                    n.birak(self.tur, duzeltme_oturumu)
                except Exception:
                    log.exception("Numara rezervasyonu bırakılamadı")

    def _yok(self, event):
        if event.widget is not self.d or self.kapandi:
            return
        self.kapandi = True
        if self.kayitli is not None or self.otomatik is None:
            return
        if self.firma != _firma():
            return
        try:
            n.birak(self.tur, self.oturum)
        except Exception:
            log.exception("Kapatılan formun numara rezervasyonu bırakılamadı")


class _GosterilmisHata(ValueError):
    """Kullanıcıya zaten gösterilmiş çakışma; ikinci uyarı açılmaz."""
    _kullaniciya_gosterildi = True


def _modal(parent, dlg):
    onceki = None
    try:
        onceki = parent.grab_current()
    except tk.TclError:
        pass
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    parent.wait_window(dlg)
    try:
        if onceki is not None and onceki.winfo_exists():
            onceki.grab_set()
    except tk.TclError:
        pass


def kontrol(dialog, tur, entry, cerceve=None) -> FormNumarasi:
    k = getattr(dialog, "_fatura_no_kontrol", None)
    if k is None:
        k = FormNumarasi(dialog, tur, entry)
        dialog._fatura_no_kontrol = k
    k.entry = entry
    k.kur(cerceve)
    return k


def al(dialog, tur) -> FormNumarasi:
    k = getattr(dialog, "_fatura_no_kontrol", None)
    if k is None:
        k = FormNumarasi(dialog, tur, None)
        dialog._fatura_no_kontrol = k
    return k


def kaydet(dialog, tur, servis, veriler, satirlar, **kwargs):
    k = getattr(dialog, "_fatura_no_kontrol", None)
    if k is None:
        f = getattr(dialog, "fatura", None)
        return servis.kaydet(veriler, satirlar, f.id if f else None, **kwargs)
    return k.kaydet(servis, veriler, satirlar, **kwargs)


def listeleri_yenile(dialog):
    """Açık listeleri yeniler; açık fatura taslaklarına dokunmaz."""
    try:
        from database.giris_ozet_service import onbellegi_temizle
        onbellegi_temizle()
    except Exception:
        log.debug("Önbellek temizlenemedi", exc_info=True)
    try:
        kok = dialog._root()
    except Exception:
        return
    yigin = [kok]
    while yigin:
        w = yigin.pop()
        try:
            yigin.extend(w.winfo_children())
        except tk.TclError:
            continue
        ad = w.__class__.__name__
        try:
            if ad == "FaturaListePencere":
                w.yenile()
            elif w is kok:
                for metot in ("fatura_listesini_yenile", "alis_faturalarini_yenile", "cari_listesini_yenile"):
                    fn = getattr(w, metot, None)
                    if callable(fn):
                        fn()
        except Exception:
            log.exception("Numara değişikliği sonrası liste yenilenemedi")
