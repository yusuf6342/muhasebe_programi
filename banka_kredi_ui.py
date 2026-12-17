"""FİNANS → BANKA KREDİLERİ — kredi hareketleri / taksit / rapor ekranları."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from database.access import yetki_var
from database.banka_kredi_service import BankaKrediService
from database.session_manager import oturum

_NAVY = "#0b1f3a"
_YELLOW = "#e8b923"
_BG = "#eef1f5"
_PANEL = "#ffffff"
_DURUM_RENK = {
    "BEKLIYOR": "#5b7c99",
    "YAKLASIYOR": "#c9a227",
    "VADESI_GECTI": "#c0392b",
    "KISMEN_ODENDI": "#e67e22",
    "ODENDI": "#1e8449",
    "IPTAL": "#566573",
    "YAPILANDIRILDI": "#7d3c98",
    "ERKEN_KAPATILDI": "#1a5276",
}


def _para(tutar) -> str:
    return f"{Decimal(str(tutar or 0)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _finans_menu_isaretle(app):
    try:
        from finans_ui import _finans_menu_isaretle as _isaretle

        _isaretle(app)
    except Exception:
        pass


def _odeme_hesabi_kutusu(parent, *, kredi_id=None, taksit_id=None, secili_id=None):
    """(combobox, {etiket: hesap_id}); seçili yoksa kredinin varsayılan ödeme hesabı."""
    secenekler = BankaKrediService.odeme_hesap_secenekleri(kredi_id=kredi_id, taksit_id=taksit_id)
    harita = {s["etiket"]: s["id"] for s in secenekler}
    kutu = ttk.Combobox(parent, values=list(harita), state="readonly", width=52)
    etiketler = list(harita)
    if etiketler:
        kutu.set(next((e for e, hid in harita.items() if hid == secili_id), etiketler[0]))
    return kutu, harita


def _oturum_banner(parent):
    frm = ttk.Frame(parent)
    frm.pack(fill="x", pady=(4, 8))
    firma = getattr(oturum, "company_name", None) or getattr(oturum, "firma_adi", None) or "—"
    donem = getattr(oturum, "donem_adi", None) or "—"
    kullanici = getattr(oturum, "kullanici_adi", None) or getattr(oturum, "ad_soyad", None) or "—"
    ttk.Label(
        frm,
        text=f"Firma: {firma}   |   Dönem: {donem}   |   Kullanıcı: {kullanici}",
        font=("Segoe UI", 9),
    ).pack(anchor="w")
    return frm


def _yetki(*kodlar) -> bool:
    if yetki_var("finans_duzenleme") and any(
        k.endswith("_odeme") or k.endswith("_olusturma") or k.endswith("_duzenleme") or k.endswith("_plan")
        for k in kodlar
    ):
        if yetki_var(*kodlar) or yetki_var("finans_duzenleme"):
            return True
    return yetki_var(*kodlar) or yetki_var("finans_goruntuleme")


def _ozet_kartlar(parent, ozet: dict):
    wrap = tk.Frame(parent, bg=_BG)
    wrap.pack(fill="x", pady=(8, 12))
    kartlar = (
        ("Toplam kredi borcu", ozet.get("toplam_borc")),
        ("Bu ay ödenecek", ozet.get("bu_ay_odenecek")),
        ("Gecikmiş taksit", ozet.get("gecikmis")),
        ("Bu ay ödenen anapara", ozet.get("bu_ay_odenen_anapara")),
        ("Bu ay finansman gideri", ozet.get("bu_ay_finansman_gideri")),
        ("Gelecek taksit", ozet.get("gelecek_taksit_tarihi")),
    )
    for i, (baslik, deger) in enumerate(kartlar):
        kutu = tk.Frame(wrap, bg=_PANEL, highlightbackground="#cfd6e0", highlightthickness=1)
        kutu.grid(row=0, column=i, padx=4, sticky="nsew")
        wrap.columnconfigure(i, weight=1)
        tk.Label(kutu, text=baslik, bg=_PANEL, fg="#445", font=("Segoe UI", 8)).pack(
            anchor="w", padx=10, pady=(8, 0)
        )
        if isinstance(deger, date):
            metin = deger.strftime("%d.%m.%Y")
        else:
            metin = _para(deger)
        tk.Label(
            kutu, text=metin, bg=_PANEL, fg=_NAVY, font=("Segoe UI", 12, "bold")
        ).pack(anchor="w", padx=10, pady=(2, 10))


def banka_kredileri_menusu_goster(app):
    BankaKrediService.schema_hazirla()
    if not (yetki_var("banka_kredi_goruntuleme") or yetki_var("finans_goruntuleme")):
        messagebox.showwarning("Yetki", "Banka kredilerini görüntüleme yetkiniz yok.")
        return
    app._icerigi_temizle()
    _finans_menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="BANKA KREDİLERİ", style="Baslik.TLabel").pack(side="left")
    try:
        from finans_ui import finans_menusu_goster

        ttk.Button(ust, text="← Finans Menüsü", command=lambda: finans_menusu_goster(app)).pack(
            side="right"
        )
    except Exception:
        pass
    _oturum_banner(app.icerik)
    ttk.Label(
        app.icerik,
        text="Kredi hareketleri, ödeme planları, taksit ödeme ve muhasebe eşleştirmeleri.",
    ).pack(anchor="w", pady=(4, 8))
    alt = ttk.Frame(app.icerik)
    alt.pack(fill="x", pady=(8, 0))
    alt.columnconfigure(0, weight=1, minsize=520)
    nav = getattr(app, "nav_ac", lambda c: c())
    def _faiz_tanim():
        from faiz_urun_tanim_ui import faiz_urun_tanim_goster

        faiz_urun_tanim_goster(app, urun_turu="KREDI")

    for i, (baslik, komut) in enumerate(
        (
            ("Kredi Hareketleri", lambda: kredi_hareketleri_sayfasi_goster(app)),
            ("Ödeme Planları", lambda: odeme_planlari_sayfasi_goster(app)),
            ("Bekleyen Taksitler", lambda: bekleyen_taksitler_sayfasi_goster(app)),
            ("Ödenen Taksitler", lambda: odenen_taksitler_sayfasi_goster(app)),
            ("Kredi Taksit Ödeme", lambda: kredi_taksit_odeme_sayfasi_goster(app)),
            ("Kredi Raporları", lambda: kredi_raporlari_sayfasi_goster(app)),
            ("Muhasebe Hesap Eşleştirmeleri", lambda: kredi_hesap_eslemeleri_sayfasi_goster(app)),
            ("Faiz ve Masraf Tanımları", _faiz_tanim),
        )
    ):
        ttk.Button(
            alt, text=baslik, style="AltMenu.TButton", command=lambda c=komut: nav(c)
        ).grid(row=i, column=0, sticky="ew", pady=4)
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: banka_kredileri_menusu_goster(app))


def kredi_hareketleri_sayfasi_goster(app):
    BankaKrediService.schema_hazirla()
    app._icerigi_temizle()
    _finans_menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="Kredi Hareketleri", style="Baslik.TLabel").pack(side="left")
    ttk.Button(
        ust, text="← Banka Kredileri", command=lambda: banka_kredileri_menusu_goster(app)
    ).pack(side="right")
    _oturum_banner(app.icerik)
    try:
        ozet = BankaKrediService.ozet_kartlar()
    except Exception:
        ozet = {}
    _ozet_kartlar(app.icerik, ozet)

    arac = ttk.Frame(app.icerik)
    arac.pack(fill="x", pady=(0, 8))

    kolonlar = (
        ("belge", "Belge No", 100),
        ("ad", "Kredi Adı", 160),
        ("banka", "Banka", 120),
        ("tur", "Tür", 80),
        ("pb", "PB", 45),
        ("ana", "Anapara", 95),
        ("kalan", "Kalan Anapara", 105),
        ("aylik", "Aylık Taksit", 100),
        ("odeme", "Ödeme Günü", 140),
        ("durum", "Durum", 95),
    )
    tablo = ttk.Treeview(
        app.icerik, columns=[k for k, _, _ in kolonlar], show="headings", height=16
    )
    for k, b, w in kolonlar:
        tablo.heading(k, text=b)
        tablo.column(k, width=w, anchor="e" if k in ("ana", "kalan", "aylik") else "w")
    tablo.pack(fill="both", expand=True)
    try:
        from treeview_excel_cizgi import tabloya_izgara_bagla

        tablo.after_idle(lambda: tabloya_izgara_bagla(app, tablo, bag_adi="banka_kredi_liste"))
    except Exception:
        pass

    def yenile():
        tablo.delete(*tablo.get_children())
        for k in BankaKrediService.kredi_listesi(aktif_only=False):
            tablo.insert(
                "",
                "end",
                iid=str(k["id"]),
                values=(
                    k.get("belge_no") or k.get("kredi_kodu") or "",
                    k.get("kredi_adi") or "",
                    k.get("banka_adi") or "",
                    k.get("kredi_turu") or "",
                    k.get("para_birimi") or "TRY",
                    _para(k.get("ana_para")),
                    _para(k.get("kalan_anapara")),
                    _para(k.get("aylik_taksit_tutari")),
                    _odeme_gunu_yazi(k.get("gelecek_taksit_tarihi")),
                    k.get("durum") or "",
                ),
            )

    def secili_id():
        s = tablo.selection()
        return int(s[0]) if s else None

    def yeni_kredi():
        if not (yetki_var("banka_kredi_olusturma") or yetki_var("finans_duzenleme")):
            messagebox.showwarning("Yetki", "Yeni kredi oluşturma yetkiniz yok.")
            return
        from finans_ui import BankaKrediKullandirDialog
        from database.finans_service import FinansService

        bankalar = FinansService.banka_kartlari()
        if not bankalar:
            messagebox.showinfo("Banka", "Önce banka kartı tanımlayın.")
            return
        if len(bankalar) == 1:
            kart_id = bankalar[0].id
        else:
            sec = _BankaSecDialog(app.root if hasattr(app, "root") else app.icerik.winfo_toplevel(), bankalar)
            app.icerik.wait_window(sec)
            if not sec.kart_id:
                return
            kart_id = sec.kart_id
        dlg = BankaKrediKullandirDialog(
            app.icerik.winfo_toplevel(), kart_id
        )
        app.icerik.wait_window(dlg)
        yenile()

    def detay_ac():
        kid = secili_id()
        if not kid:
            return
        KrediDetayPenceresi(app.icerik.winfo_toplevel(), kid, yenile_cb=yenile)

    def pasife_al():
        kid = secili_id()
        if not kid:
            return
        if not messagebox.askyesno("Pasife al", "Seçili kredi pasife alınsın mı?"):
            return
        try:
            BankaKrediService.kredi_pasife_al(kid)
            yenile()
        except Exception as hata:
            messagebox.showerror("Hata", str(hata))

    def kapat():
        kid = secili_id()
        if not kid:
            return
        if not messagebox.askyesno("Kapat", "Kredi kapatılsın mı?"):
            return
        try:
            BankaKrediService.kredi_kapat(kid)
            yenile()
        except Exception as hata:
            messagebox.showerror("Hata", str(hata))

    ttk.Button(arac, text="Yeni kredi", command=yeni_kredi).pack(side="left", padx=2)
    ttk.Button(arac, text="Detay / İşlemler", command=detay_ac).pack(side="left", padx=2)
    ttk.Button(arac, text="Pasife al", command=pasife_al).pack(side="left", padx=2)
    ttk.Button(arac, text="Kapat", command=kapat).pack(side="left", padx=2)
    ttk.Button(arac, text="Yenile", command=yenile).pack(side="left", padx=2)
    tablo.bind("<Double-1>", lambda _e: detay_ac())
    yenile()
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: kredi_hareketleri_sayfasi_goster(app))


# Eski ad — geriye dönük çağrılar
kredi_kartlari_sayfasi_goster = kredi_hareketleri_sayfasi_goster


class _BankaSecDialog(tk.Toplevel):
    def __init__(self, parent, bankalar):
        super().__init__(parent)
        self.title("Banka seç")
        self.kart_id = None
        self.transient(parent)
        self.grab_set()
        ttk.Label(self, text="Kredi hangi banka kartına bağlansın?").pack(padx=12, pady=8)
        self.var = tk.StringVar()
        self._map = {}
        for b in bankalar:
            etiket = f"{b.banka_adi} — {b.sube or ''}"
            self._map[etiket] = b.id
        cb = ttk.Combobox(self, textvariable=self.var, values=list(self._map), state="readonly", width=40)
        cb.pack(padx=12, pady=4)
        if self._map:
            cb.current(0)
        ttk.Button(self, text="Seç", command=self._ok).pack(pady=10)

    def _ok(self):
        self.kart_id = self._map.get(self.var.get())
        self.destroy()


class KrediDetayPenceresi(tk.Toplevel):
    def __init__(self, parent, kredi_id, yenile_cb=None):
        super().__init__(parent)
        self.kredi_id = int(kredi_id)
        self.yenile_cb = yenile_cb
        self.title("Kredi detay ve işlemler")
        self.geometry("980x620")
        self.configure(bg=_BG)
        self._yukle()

    def _yukle(self):
        for w in self.winfo_children():
            w.destroy()
        detay = BankaKrediService.kredi_detay(self.kredi_id)
        if not detay:
            ttk.Label(self, text="Kredi bulunamadı.").pack(padx=20, pady=20)
            return
        ust = tk.Frame(self, bg=_NAVY)
        ust.pack(fill="x")
        tk.Label(
            ust,
            text=detay.get("kredi_adi") or "Kredi",
            bg=_NAVY,
            fg="white",
            font=("Segoe UI", 14, "bold"),
        ).pack(side="left", padx=12, pady=10)
        tk.Label(
            ust,
            text=f"  {detay.get('belge_no', '')}  |  "
            f"Kalan: {_para((detay.get('bakiye_ozeti') or {}).get('kalan_anapara'))}",
            bg=_NAVY,
            fg=_YELLOW,
            font=("Segoe UI", 10),
        ).pack(side="left")

        arac = ttk.Frame(self)
        arac.pack(fill="x", padx=8, pady=8)
        islemler = (
            ("Ödeme planı", self._plan),
            ("Excel’den aktar", self._excel),
            ("Taksiti öde", self._ode),
            ("Ödemeyi Geri Al", self._odeme_geri_al),
            ("Kısmi ödeme", self._kismi),
            ("Ara ödeme", self._ara),
            ("Erken kapama", self._erken),
            ("Bağlı belgeler", self._bagli),
            ("İptal et", self._iptal),
        )
        for metin, komut in islemler:
            ttk.Button(arac, text=metin, command=komut).pack(side="left", padx=2)

        hesap_satiri = ttk.Frame(self)
        hesap_satiri.pack(fill="x", padx=8)
        ttk.Label(hesap_satiri, text="Ödeme hesabı:").pack(side="left")
        self._hesap_kutu, self._hesap_map = _odeme_hesabi_kutusu(
            hesap_satiri, kredi_id=self.kredi_id, secili_id=getattr(self, "_secili_hesap_id", None)
        )
        self._hesap_kutu.pack(side="left", padx=6)

        kolonlar = (
            ("no", "No", 40),
            ("vade", "Vade", 90),
            ("ana", "Anapara", 90),
            ("faiz", "Faiz", 80),
            ("bsmv", "BSMV", 70),
            ("kkdf", "KKDF", 70),
            ("masraf", "Masraf", 80),
            ("toplam", "Toplam", 90),
            ("odenen", "Ödenen", 90),
            ("durum", "Durum", 110),
        )
        self.tablo = ttk.Treeview(self, columns=[k for k, _, _ in kolonlar], show="headings", height=18)
        for k, b, w in kolonlar:
            self.tablo.heading(k, text=b)
            self.tablo.column(k, width=w, anchor="center" if k in ("no", "vade", "durum") else "e")
        for kod, renk in _DURUM_RENK.items():
            self.tablo.tag_configure(kod, foreground=renk)
        self.tablo.pack(fill="both", expand=True, padx=8, pady=4)
        try:
            from treeview_excel_cizgi import tabloya_izgara_bagla

            self.tablo.after_idle(
                lambda: tabloya_izgara_bagla(self, self.tablo, bag_adi="banka_kredi_plan")
            )
        except Exception:
            pass
        for t in detay.get("taksitler") or []:
            bilesen = t if "toplam" in t else t
            toplam = bilesen.get("toplam")
            if toplam is None:
                toplam = (
                    Decimal(str(t.get("anapara") or 0))
                    + Decimal(str(t.get("faiz") or 0))
                    + Decimal(str(t.get("masraf") or 0))
                    + Decimal(str(t.get("bsmv") or 0))
                    + Decimal(str(t.get("kkdf") or 0))
                )
            durum = t.get("durum") or "BEKLIYOR"
            self.tablo.insert(
                "",
                "end",
                iid=str(t["id"]),
                values=(
                    t.get("taksit_no"),
                    t.get("vade_tarihi").strftime("%d.%m.%Y") if t.get("vade_tarihi") else "",
                    _para(t.get("anapara")),
                    _para(t.get("faiz")),
                    _para(t.get("bsmv")),
                    _para(t.get("kkdf")),
                    _para(
                        Decimal(str(t.get("komisyon") or 0))
                        + Decimal(str(t.get("sigorta") or 0))
                        + Decimal(str(t.get("dosya_masrafi") or 0))
                        + Decimal(str(t.get("diger_masraflar") or 0))
                    ),
                    _para(toplam),
                    _para(t.get("odenen_tutar")),
                    durum,
                ),
                tags=(durum,),
            )
        self.tablo.bind("<Double-1>", lambda _e: self._ode())

    def _secili_taksit(self):
        s = self.tablo.selection()
        return int(s[0]) if s else None

    def _odeme_hesabi(self):
        self._secili_hesap_id = self._hesap_map.get(self._hesap_kutu.get())
        return self._secili_hesap_id

    def _plan(self):
        dlg = KrediPlaniDuzenleDialog(self, self.kredi_id, yenile_cb=self._yukle)
        self.wait_window(dlg)
        if getattr(dlg, "result", None) and self.yenile_cb:
            self.yenile_cb()

    def _excel(self):
        if not (yetki_var("banka_kredi_excel") or yetki_var("finans_duzenleme") or yetki_var("excel_pdf")):
            messagebox.showwarning("Yetki", "Excel aktarma yetkiniz yok.")
            return
        yol = filedialog.askopenfilename(
            title="Ödeme planı Excel/CSV",
            filetypes=[("Excel/CSV", "*.xlsx *.xls *.csv"), ("Tümü", "*.*")],
        )
        if not yol:
            return
        try:
            plan = BankaKrediService.odeme_plani_excel_aktar(yol)
            BankaKrediService.odeme_plani_kaydet(self.kredi_id, plan, aciklama=f"Excel: {yol}")
            messagebox.showinfo("Aktarım", f"{len(plan)} taksit aktarıldı.")
            self._yukle()
        except Exception as hata:
            messagebox.showerror("Hata", str(hata))

    def _ode(self):
        tid = self._secili_taksit()
        if not tid:
            messagebox.showinfo("Seçim", "Ödenecek taksiti seçin.")
            return
        KrediTaksitOdemePenceresi(self, tid, yenile_cb=self._yukle, banka_hesap_id=self._odeme_hesabi())

    def _odeme_geri_al(self):
        tid = self._secili_taksit()
        if not tid:
            messagebox.showinfo("Seçim", "Geri alınacak taksiti seçin.")
            return
        dlg = KrediOdemeGeriAlDialog(self, tid, yenile_cb=self._yukle)
        self.wait_window(dlg)
        if getattr(dlg, "result", None) and self.yenile_cb:
            self.yenile_cb()

    def _kismi(self):
        tid = self._secili_taksit()
        if not tid:
            messagebox.showinfo("Seçim", "Taksit seçin.")
            return
        tutar = simpledialog.askstring("Kısmi ödeme", "Ödenecek tutar:")
        if not tutar:
            return
        try:
            BankaKrediService.kisimi_ode(
                tid, tutar, banka_hesap_id=self._odeme_hesabi(), dagitim="ONCE_MASRAF"
            )
            messagebox.showinfo("Tamam", "Kısmi ödeme kaydedildi.")
            self._yukle()
            if self.yenile_cb:
                self.yenile_cb()
        except Exception as hata:
            messagebox.showerror("Hata", str(hata))

    def _ara(self):
        tutar = simpledialog.askstring("Ara ödeme", "Anapara / toplam ara ödeme tutarı:")
        if not tutar:
            return
        try:
            BankaKrediService.ara_ode(self.kredi_id, tutar, banka_hesap_id=self._odeme_hesabi())
            messagebox.showinfo("Tamam", "Ara ödeme kaydedildi.")
            self._yukle()
            if self.yenile_cb:
                self.yenile_cb()
        except Exception as hata:
            messagebox.showerror("Hata", str(hata))

    def _erken(self):
        if not (yetki_var("banka_kredi_erken_kapama") or yetki_var("finans_duzenleme")):
            messagebox.showwarning("Yetki", "Erken kapama yetkiniz yok.")
            return
        try:
            ozet = BankaKrediService.erken_kapama_ozeti(self.kredi_id)
            if not messagebox.askyesno(
                "Erken kapama",
                f"Kalan anapara: {_para(ozet.get('kalan_anapara'))}\n"
                f"Toplam kapama: {_para(ozet.get('toplam'))}\n\nDevam edilsin mi?",
            ):
                return
            BankaKrediService.erken_kapat(self.kredi_id, banka_hesap_id=self._odeme_hesabi())
            messagebox.showinfo("Tamam", "Erken kapama tamamlandı.")
            self._yukle()
            if self.yenile_cb:
                self.yenile_cb()
        except Exception as hata:
            messagebox.showerror("Hata", str(hata))

    def _bagli(self):
        belgeler = BankaKrediService.bagli_belgeler(kredi_id=self.kredi_id)
        win = tk.Toplevel(self)
        win.title("Bağlı belgeler")
        win.geometry("720x400")
        tv = ttk.Treeview(win, columns=("tur", "no", "tarih", "tutar"), show="headings")
        for k, b in (("tur", "Tür"), ("no", "Belge"), ("tarih", "Tarih"), ("tutar", "Tutar")):
            tv.heading(k, text=b)
            tv.column(k, width=140)
        tv.pack(fill="both", expand=True, padx=8, pady=8)
        for b in belgeler:
            tv.insert(
                "",
                "end",
                values=(
                    b.get("tur") or "",
                    b.get("belge_no") or "",
                    b.get("tarih") or "",
                    _para(b.get("tutar")),
                ),
            )

    def _iptal(self):
        if not (
            yetki_var("banka_kredi_odeme_iptal")
            or (yetki_var("finans_duzenleme") and yetki_var("iptal"))
        ):
            messagebox.showwarning("Yetki", "Ödeme iptal yetkiniz yok.")
            return
        neden = simpledialog.askstring("İptal", "İptal gerekçesi (zorunlu):")
        if not neden or not neden.strip():
            messagebox.showwarning("Gerekçe", "İptal gerekçesi zorunludur.")
            return
        odemeler = BankaKrediService.odeme_listesi(kredi_id=self.kredi_id)
        aktif = [o for o in odemeler if (o.get("durum") or "") == "AKTIF"]
        if not aktif:
            messagebox.showinfo("İptal", "İptal edilecek aktif ödeme yok.")
            return
        try:
            BankaKrediService.odeme_iptal(odeme_id=aktif[0]["id"], neden=neden.strip())
            messagebox.showinfo("Tamam", "Son ödeme iptal edildi.")
            self._yukle()
            if self.yenile_cb:
                self.yenile_cb()
        except Exception as hata:
            messagebox.showerror("Hata", str(hata))


class KrediOdemeGeriAlDialog(tk.Toplevel):
    """Seçili taksit için tahsis kaldırma / hatalı ödeme iptali / hatalı ÖDENDİ düzeltme."""

    def __init__(self, parent, taksit_id, yenile_cb=None):
        super().__init__(parent)
        self.taksit_id = int(taksit_id)
        self.yenile_cb = yenile_cb
        self.result = None
        self._kilidi = False
        self.title("Ödemeyi Geri Al")
        self.geometry("720x560")
        self.minsize(640, 480)
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        try:
            self.onizleme = BankaKrediService.odeme_geri_al_onizleme(self.taksit_id)
        except Exception as hata:
            messagebox.showerror("Ödemeyi Geri Al", str(hata), parent=self)
            self.destroy()
            return
        self._kur()

    def _kur(self):
        o = self.onizleme
        ust = ttk.Frame(self, padding=12)
        ust.pack(fill="x")
        ttk.Label(
            ust,
            text=(
                f"{o.get('belge_no') or ''} — {o.get('kredi_adi') or ''}\n"
                f"Taksit {o.get('taksit_no')} | Vade: "
                f"{o.get('vade_tarihi').strftime('%d.%m.%Y') if o.get('vade_tarihi') else '-'}"
                f" | Durum: {o.get('durum') or '-'}\n"
                f"Plan: {_para(o.get('plan_toplam'))} | Ödenen: {_para(o.get('odenen_tutar'))}"
                f" | Kalan: {_para(o.get('kalan'))}"
            ),
            justify="left",
        ).pack(anchor="w")

        ttk.Label(
            self,
            text=(
                "Bu işlem programdaki hatalı kayıt veya bağlantıyı düzeltir; "
                "gerçek bankada para transferi yapılmış/geri gönderilmiş anlamına gelmez."
            ),
            wraplength=680,
            foreground="#475569",
        ).pack(anchor="w", padx=12, pady=(0, 8))

        self.mod = tk.StringVar(value="")
        odemeler = o.get("odemeler") or []
        if odemeler:
            liste_f = ttk.LabelFrame(self, text="Bu takside bağlı aktif ödemeler", padding=8)
            liste_f.pack(fill="both", expand=True, padx=12, pady=4)
            self.odeme_tv = ttk.Treeview(
                liste_f,
                columns=("belge", "tarih", "tur", "tutar", "hesap"),
                show="headings",
                height=6,
                selectmode="browse",
            )
            for k, b, w in (
                ("belge", "Belge", 130),
                ("tarih", "Tarih", 90),
                ("tur", "Tür", 100),
                ("tutar", "Tutar", 100),
                ("hesap", "Hesap", 180),
            ):
                self.odeme_tv.heading(k, text=b)
                self.odeme_tv.column(k, width=w)
            self.odeme_tv.pack(fill="both", expand=True)
            for od in odemeler:
                tarih = od.get("odeme_tarihi")
                self.odeme_tv.insert(
                    "",
                    "end",
                    iid=str(od["id"]),
                    values=(
                        od.get("odeme_belge_no") or "",
                        tarih.strftime("%d.%m.%Y") if hasattr(tarih, "strftime") else (tarih or ""),
                        od.get("odeme_turu") or "",
                        _para(od.get("toplam")),
                        od.get("banka_hesap_adi") or "",
                    ),
                )
            if len(odemeler) == 1:
                self.odeme_tv.selection_set(str(odemeler[0]["id"]))

            secenek = ttk.LabelFrame(self, text="Geri alma türü", padding=8)
            secenek.pack(fill="x", padx=12, pady=4)
            ttk.Radiobutton(
                secenek,
                text="Bu takside ödeme bağlantısını kaldır (banka/kasa bakiyesi değişmez)",
                variable=self.mod,
                value="TAHSIS_KALDIR",
            ).pack(anchor="w")
            ttk.Radiobutton(
                secenek,
                text="Hatalı ödeme işlemini iptal et (ödemenin oluşturduğu banka/kredi etkileri geri alınır)",
                variable=self.mod,
                value="ODEME_IPTAL",
            ).pack(anchor="w")
            self.mod.set("TAHSIS_KALDIR")
        elif o.get("hatali_odendi_bayragi"):
            ttk.Label(
                self,
                text=(
                    "Aktif ödeme/tahsis yok; taksit yanlış ÖDENDİ/kapama damgası taşıyor. "
                    "Yapay banka hareketi oluşturulmadan durum düzeltilecek."
                ),
                wraplength=680,
                foreground="#a15c00",
            ).pack(anchor="w", padx=12, pady=8)
            self.mod.set("HATALI_BAYRAK")
            self.odeme_tv = None
        else:
            ttk.Label(
                self,
                text="Bu taksitte geri alınacak aktif ödeme veya hatalı ÖDENDİ damgası yok.",
                wraplength=680,
            ).pack(anchor="w", padx=12, pady=16)
            self.odeme_tv = None
            ttk.Button(self, text="Kapat", command=self.destroy).pack(pady=8)
            return

        neden_f = ttk.Frame(self, padding=12)
        neden_f.pack(fill="x")
        ttk.Label(neden_f, text="Gerekçe:").pack(side="left")
        self.neden_ent = ttk.Entry(neden_f)
        self.neden_ent.pack(side="left", fill="x", expand=True, padx=6)
        self.neden_ent.insert(0, "Hatalı ödeme / taksit kapaması düzeltmesi")

        butonlar = ttk.Frame(self, padding=12)
        butonlar.pack(fill="x", side="bottom")
        ttk.Button(butonlar, text="Vazgeç", command=self.destroy).pack(side="right")
        self.uygula_btn = ttk.Button(butonlar, text="Uygula", command=self._uygula)
        self.uygula_btn.pack(side="right", padx=8)

    def _secili_odeme_id(self):
        if not getattr(self, "odeme_tv", None):
            return None
        sec = self.odeme_tv.selection()
        return int(sec[0]) if sec else None

    def _uygula(self):
        if self._kilidi:
            return
        mod = (self.mod.get() or "").strip()
        neden = (self.neden_ent.get() or "").strip()
        if not neden:
            messagebox.showwarning("Gerekçe", "Gerekçe zorunludur.", parent=self)
            return
        odeme_id = self._secili_odeme_id()
        o = self.onizleme
        if mod in ("TAHSIS_KALDIR", "ODEME_IPTAL") and not odeme_id:
            messagebox.showinfo("Seçim", "Geri alınacak ödemeyi seçin.", parent=self)
            return

        odeme_ozet = ""
        for od in o.get("odemeler") or []:
            if int(od["id"]) == int(odeme_id or 0):
                odeme_ozet = (
                    f"Belge: {od.get('odeme_belge_no')}\n"
                    f"Tarih: {od.get('odeme_tarihi')}\n"
                    f"Tutar: {_para(od.get('toplam'))}\n"
                    f"Hesap: {od.get('banka_hesap_adi') or '-'}\n"
                )
                break

        if mod == "TAHSIS_KALDIR":
            baslik = "Bağlantıyı kaldır"
            ozet = (
                f"{o.get('belge_no')} / taksit {o.get('taksit_no')}\n"
                f"{odeme_ozet}"
                "Tür: Bu takside ödeme bağlantısını kaldır\n"
                "Banka/kasa bakiyesi değişmez; ödeme belgesi korunur.\n"
                "Taksit yeniden açık borç olarak hesaplanır."
            )
        elif mod == "ODEME_IPTAL":
            baslik = "Hatalı ödemeyi iptal et"
            ozet = (
                f"{o.get('belge_no')} / taksit {o.get('taksit_no')}\n"
                f"{odeme_ozet}"
                "Tür: Hatalı ödeme işlemini iptal et\n"
                "Ödemenin oluşturduğu banka çıkışı, anapara ve bağlı gider etkileri geri alınır.\n"
                "Taksit yeniden açık borç olarak hesaplanır."
            )
        else:
            baslik = "Hatalı ÖDENDİ düzelt"
            ozet = (
                f"{o.get('belge_no')} / taksit {o.get('taksit_no')}\n"
                "Tür: Ödeme olmadan yanlış ÖDENDİ damgasını düzelt\n"
                "Yeni banka hareketi oluşturulmaz."
            )

        if not messagebox.askyesno(baslik, ozet + "\n\nDevam edilsin mi?", parent=self):
            return

        self._kilidi = True
        self.uygula_btn.configure(state="disabled")
        try:
            if mod == "TAHSIS_KALDIR":
                self.result = BankaKrediService.odeme_taksit_bagini_kaldir(
                    odeme_id=odeme_id, neden=neden
                )
            elif mod == "ODEME_IPTAL":
                self.result = BankaKrediService.odeme_iptal(
                    odeme_id=odeme_id, neden=neden
                )
            else:
                self.result = BankaKrediService.taksit_hatali_odendi_duzelt(
                    taksit_id=self.taksit_id, neden=neden
                )
            messagebox.showinfo("Tamam", "Geri alma uygulandı.", parent=self)
            if self.yenile_cb:
                self.yenile_cb()
            self.destroy()
        except Exception as hata:
            self._kilidi = False
            self.uygula_btn.configure(state="normal")
            messagebox.showerror("Hata", str(hata), parent=self)


class KrediTaksitOdemePenceresi(tk.Toplevel):
    """Kurumsal taksit ödeme — tek banka çıkışı önizlemesi."""

    def __init__(self, parent, taksit_id, yenile_cb=None, banka_hesap_id=None):
        super().__init__(parent)
        self.taksit_id = int(taksit_id)
        self.yenile_cb = yenile_cb
        self.banka_hesap_id = banka_hesap_id
        self._kilidi = False
        self.title("Kredi Taksit Ödeme")
        self.geometry("600x760")
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        try:
            self.bilgi = BankaKrediService.bekleyen_taksitler()
            self.detay = next(
                (t for t in BankaKrediService.bekleyen_taksitler(limit=2000) if t["taksit_id"] == self.taksit_id),
                None,
            )
            if not self.detay:
                from database.finans_service import FinansService

                self.detay = FinansService.banka_kredi_taksit_detay(self.taksit_id)
                self.detay["taksit_id"] = self.taksit_id
            # Kısmen ödenmiş taksitte alanlar planın tamamıyla değil kalan tutarlarla gelir
            self.detay.update(BankaKrediService.taksit_kalan_bilesenleri(self.taksit_id))
        except Exception as hata:
            messagebox.showerror("Hata", str(hata))
            self.destroy()
            return
        self._kur()

    def _kur(self):
        d = self.detay
        tk.Frame(self, bg=_NAVY, height=48).pack(fill="x")
        sira = d.get("plan_sira") or d.get("taksit_no")
        adet = d.get("plan_adet") or d.get("taksit_sayisi")
        baslik = f"{d.get('kredi_adi', '')} — {sira}/{adet}. taksit"
        if d.get("plan_sira") and d.get("taksit_no") and int(d["plan_sira"]) != int(d["taksit_no"]):
            baslik = (
                f"{d.get('kredi_adi', '')} — {sira}/{adet}. taksit "
                f"(no {d.get('taksit_no')})"
            )
        tk.Label(
            self,
            text=baslik,
            font=("Segoe UI", 12, "bold"),
            fg=_NAVY,
        ).pack(anchor="w", padx=14, pady=(10, 2))
        ttk.Label(self, text=f"Vade: {d.get('vade_tarihi')}", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=14
        )
        # Ödeme şekli: Tam / Kısmi (talimat — görünür seçenek)
        sekil_f = ttk.LabelFrame(self, text="Ödeme şekli", padding=6)
        sekil_f.pack(fill="x", padx=14, pady=(6, 0))
        self._odeme_sekli = tk.StringVar(value="TAM")
        ttk.Radiobutton(
            sekil_f, text="Tam Ödeme", variable=self._odeme_sekli, value="TAM",
            command=self._sekil_uygula,
        ).pack(side="left", padx=4)
        ttk.Radiobutton(
            sekil_f, text="Kısmi Ödeme", variable=self._odeme_sekli, value="KISMI",
            command=self._sekil_uygula,
        ).pack(side="left", padx=4)
        self._kalan_ozet = ttk.Label(self, text="", font=("Segoe UI", 9, "bold"))
        self._kalan_ozet.pack(anchor="w", padx=14, pady=(4, 0))

        hesap_satiri = ttk.Frame(self)
        hesap_satiri.pack(fill="x", padx=14, pady=(6, 0))
        ttk.Label(hesap_satiri, text="Ödeme hesabı", font=("Segoe UI", 10, "bold")).pack(side="left")
        self.hesap_kutu, self.hesap_map = _odeme_hesabi_kutusu(
            hesap_satiri, taksit_id=self.taksit_id, secili_id=self.banka_hesap_id
        )
        self.hesap_kutu.pack(side="left", padx=6, fill="x", expand=True)

        frm = ttk.Frame(self)
        frm.pack(fill="both", expand=True, padx=14, pady=8)
        self.vars = {}
        self._tam_degerler = {
            "anapara": str(d.get("anapara") or 0),
            "faiz": str(d.get("faiz") or 0),
            "bsmv": str(d.get("bsmv") or 0),
            "kkdf": str(d.get("kkdf") or 0),
            "komisyon": str(d.get("komisyon") or 0),
            "sigorta": str(d.get("sigorta") or 0),
            "dosya_masrafi": str(d.get("dosya_masrafi") or 0),
            "diger_masraflar": str(
                (d["diger_masraflar"] if "diger_masraflar" in d else d.get("masraf")) or 0
            ),
            "gecikme_faizi": str(d.get("gecikme_faizi") or 0),
        }
        alanlar = (
            ("odeme_tarihi", "Ödeme tarihi (YYYY-MM-DD)", str(date.today())),
            ("banka_dekont_no", "Banka dekont no", ""),
            ("anapara", "Anapara", self._tam_degerler["anapara"]),
            ("faiz", "Faiz", self._tam_degerler["faiz"]),
            ("bsmv", "BSMV", self._tam_degerler["bsmv"]),
            ("kkdf", "KKDF", self._tam_degerler["kkdf"]),
            ("komisyon", "Komisyon", self._tam_degerler["komisyon"]),
            ("sigorta", "Sigorta", self._tam_degerler["sigorta"]),
            ("dosya_masrafi", "Dosya/işlem masrafı", self._tam_degerler["dosya_masrafi"]),
            ("diger_masraflar", "Diğer masraflar", self._tam_degerler["diger_masraflar"]),
            ("gecikme_faizi", "Gecikme faizi", self._tam_degerler["gecikme_faizi"]),
            ("aciklama", "Açıklama", ""),
        )
        for i, (kod, etiket, deger) in enumerate(alanlar):
            ttk.Label(frm, text=etiket).grid(row=i, column=0, sticky="w", pady=2)
            var = tk.StringVar(value=deger)
            self.vars[kod] = var
            ent = ttk.Entry(frm, textvariable=var, width=28)
            ent.grid(row=i, column=1, sticky="ew", pady=2)
            if kod in (
                "anapara",
                "faiz",
                "bsmv",
                "kkdf",
                "komisyon",
                "sigorta",
                "dosya_masrafi",
                "diger_masraflar",
                "gecikme_faizi",
            ):
                var.trace_add("write", lambda *_a: self._toplam_guncelle())

        ttk.Label(frm, text="Toplam taksit").grid(row=len(alanlar), column=0, sticky="w", pady=6)
        self.toplam_var = tk.StringVar(value="0,00")
        ttk.Entry(frm, textvariable=self.toplam_var, state="readonly", width=28).grid(
            row=len(alanlar), column=1, sticky="ew", pady=6
        )

        onizleme = tk.Text(self, height=6, wrap="word", font=("Segoe UI", 9))
        onizleme.pack(fill="x", padx=14, pady=4)
        onizleme.insert(
            "1.0",
            "Muhasebe önizleme:\n"
            "• Bankadan TOPLAM tutarda tek çıkış\n"
            "• Anapara → kredi borcu azaltılır (gider değil)\n"
            "• Faiz ve masraflar → bağlı gider fişleri (ikinci banka çıkışı yok)\n"
            "• Muhasebe fişi hesap eşleştirmeleri tanımlıysa oluşur",
        )
        onizleme.configure(state="disabled")

        alt = ttk.Frame(self)
        alt.pack(fill="x", padx=14, pady=10)
        ttk.Button(alt, text="Öde ve Kaydet", command=self._kaydet).pack(side="left", padx=4)
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="left", padx=4)
        self._sekil_uygula()
        self._toplam_guncelle()

    def _sekil_uygula(self):
        """Tam ödemede kalan bileşenleri doldur; kısmi ödemede alanlar serbest."""
        tam = bool(getattr(self, "_odeme_sekli", None) and self._odeme_sekli.get() == "TAM")
        if tam:
            for kod, deger in (getattr(self, "_tam_degerler", {}) or {}).items():
                if kod in self.vars:
                    self.vars[kod].set(deger)
        if hasattr(self, "_kalan_ozet"):
            bu_odeme = sum(
                (
                    self._d(k)
                    for k in (
                        "anapara", "faiz", "bsmv", "kkdf", "komisyon", "sigorta",
                        "dosya_masrafi", "diger_masraflar", "gecikme_faizi",
                    )
                    if k in self.vars
                ),
                Decimal("0"),
            )
            plan = Decimal(str(self.detay.get("orijinal_tutar") or self.detay.get("toplam") or 0))
            self._kalan_ozet.configure(
                text=(
                    f"Özgün / güncel kalan plan: {_para(plan)} · "
                    f"{'Tam ödeme tutarı: ' if tam else 'Bu kısmi ödeme: '}"
                    f"{_para(bu_odeme)}"
                )
            )
        self._toplam_guncelle()

    def _d(self, kod) -> Decimal:
        try:
            return Decimal(str(self.vars[kod].get() or "0").replace(",", "."))
        except Exception:
            return Decimal("0")

    def _toplam_guncelle(self):
        toplam = sum(
            (
                self._d(k)
                for k in (
                    "anapara",
                    "faiz",
                    "bsmv",
                    "kkdf",
                    "komisyon",
                    "sigorta",
                    "dosya_masrafi",
                    "diger_masraflar",
                    "gecikme_faizi",
                )
            ),
            Decimal("0"),
        )
        self.toplam_var.set(_para(toplam))

    def _kaydet(self):
        if self._kilidi:
            return
        if not (yetki_var("banka_kredi_odeme") or yetki_var("finans_duzenleme")):
            messagebox.showwarning("Yetki", "Taksit ödeme yetkiniz yok.")
            return
        self._kilidi = True
        try:
            tarih_metin = self.vars["odeme_tarihi"].get().strip()
            odeme_tarihi = datetime.strptime(tarih_metin, "%Y-%m-%d").date()
            sonuc = BankaKrediService.taksit_ode(
                taksit_id=self.taksit_id,
                odeme_tarihi=odeme_tarihi,
                banka_hesap_id=self.hesap_map.get(self.hesap_kutu.get()),
                banka_dekont_no=self.vars["banka_dekont_no"].get().strip() or None,
                aciklama=self.vars["aciklama"].get().strip() or None,
                bilesenler={
                    "anapara": self._d("anapara"),
                    "faiz": self._d("faiz"),
                    "bsmv": self._d("bsmv"),
                    "kkdf": self._d("kkdf"),
                    "komisyon": self._d("komisyon"),
                    "sigorta": self._d("sigorta"),
                    "dosya_masrafi": self._d("dosya_masrafi"),
                    "diger_masraflar": self._d("diger_masraflar"),
                    "gecikme_faizi": self._d("gecikme_faizi"),
                },
                odeme_turu="TAKSIT",
            )
            messagebox.showinfo(
                "Ödeme",
                f"Ödeme kaydedildi.\nBelge: {sonuc.get('odeme_belge_no')}\n"
                f"Toplam: {_para(sonuc.get('toplam'))}",
            )
            if self.yenile_cb:
                self.yenile_cb()
            self.destroy()
        except Exception as hata:
            self._kilidi = False
            messagebox.showerror("Hata", str(hata))


class KrediPlaniDuzenleDialog(tk.Toplevel):
    """Seçili kredi ödeme planı — ekle / düzelt / kaydet (ödeme veya kullandırım üretmez)."""

    def __init__(self, parent, kredi_id, yenile_cb=None):
        super().__init__(parent)
        self.kredi_id = int(kredi_id)
        self.yenile_cb = yenile_cb
        self.result = None
        self._satirlar: list[dict] = []
        self._orijinal: dict[int, dict] = {}
        self.title("Kredi Planını Aç / Düzenle")
        self.geometry("1040x640")
        self.minsize(900, 520)
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        self._kur()
        self._yukle()

    def _kur(self):
        ust = ttk.Frame(self, padding=10)
        ust.pack(fill="x")
        self.baslik_lbl = ttk.Label(ust, text="", font=("Segoe UI", 11, "bold"))
        self.baslik_lbl.pack(side="left", fill="x", expand=True)
        ttk.Button(ust, text="Vazgeç", command=self.destroy).pack(side="right")
        ttk.Button(ust, text="Kaydet", command=self._kaydet).pack(side="right", padx=6)

        bil = ttk.Label(
            self,
            text=(
                "Ödenmiş satırlar kilitli (bağlantılar korunur). Eksik taksit ekleyebilir, "
                "ödenmemiş satırların vade/tutarını düzeltebilirsiniz. Kaydetme ödeme veya "
                "kullandırım yazmaz; banka ödemesiyle bağlama ayrı işlemdir."
            ),
            wraplength=1000,
        )
        bil.pack(anchor="w", padx=12, pady=(0, 4))
        self.ozet_lbl = ttk.Label(self, text="", foreground="#334155")
        self.ozet_lbl.pack(anchor="w", padx=12, pady=(0, 4))
        self.uyari_lbl = ttk.Label(self, text="", foreground="#a15c00", wraplength=1000)
        self.uyari_lbl.pack(anchor="w", padx=12, pady=(0, 4))

        arac = ttk.Frame(self, padding=(10, 0))
        arac.pack(fill="x")
        ttk.Button(arac, text="Taksit Ekle", command=self._ekle).pack(side="left", padx=2)
        ttk.Button(arac, text="Satırı Düzenle", command=self._duzenle).pack(side="left", padx=2)
        ttk.Button(arac, text="Satırı Sil", command=self._sil).pack(side="left", padx=2)
        ttk.Button(arac, text="Değişiklikleri Göster", command=self._onizle_goster).pack(
            side="left", padx=8
        )

        cer = ttk.Frame(self, padding=10)
        cer.pack(fill="both", expand=True)
        kolonlar = (
            ("no", "No", 50),
            ("vade", "Vade", 95),
            ("anapara", "Anapara", 95),
            ("faiz", "Faiz", 90),
            ("masraf", "Masraf", 85),
            ("toplam", "Toplam", 95),
            ("odenen", "Ödenen", 90),
            ("kalan", "Kalan", 90),
            ("durum", "Durum", 110),
            ("belge", "Ödeme Belge", 120),
        )
        self.tablo = ttk.Treeview(
            cer, columns=[k for k, _, _ in kolonlar], show="headings", selectmode="browse"
        )
        for k, b, w in kolonlar:
            self.tablo.heading(k, text=b)
            self.tablo.column(k, width=w, anchor="e" if k not in ("vade", "durum", "belge", "no") else "center")
        kaydir = ttk.Scrollbar(cer, orient="vertical", command=self.tablo.yview)
        self.tablo.configure(yscrollcommand=kaydir.set)
        self.tablo.pack(side="left", fill="both", expand=True)
        kaydir.pack(side="right", fill="y")
        for kod, renk in _DURUM_RENK.items():
            self.tablo.tag_configure(kod, foreground=renk)
        self.tablo.tag_configure("YENI", foreground="#1a5276")
        self.tablo.tag_configure("DEGISTI", background="#fff6d5")
        self.tablo.bind("<Double-1>", lambda _e: self._duzenle())
        try:
            from treeview_excel_cizgi import tabloya_izgara_bagla

            self.tablo.after_idle(
                lambda: tabloya_izgara_bagla(self, self.tablo, bag_adi="banka_kredi_taksit")
            )
        except Exception:
            pass

    def _yukle(self):
        detay = BankaKrediService.kredi_detay(self.kredi_id)
        if not detay:
            messagebox.showerror("Kredi", "Kredi bulunamadı.", parent=self)
            self.destroy()
            return
        self.baslik_lbl.configure(
            text=(
                f"{detay.get('banka_adi') or ''} · {detay.get('kredi_adi') or ''} · "
                f"{detay.get('belge_no') or ''}"
            )
        )
        self._satirlar = []
        self._orijinal = {}
        for t in detay.get("taksitler") or []:
            no = int(t.get("taksit_no") or 0)
            masraf = Decimal(str(t.get("masraf") or 0))
            if masraf == 0:
                masraf = (
                    Decimal(str(t.get("komisyon") or 0))
                    + Decimal(str(t.get("sigorta") or 0))
                    + Decimal(str(t.get("dosya_masrafi") or 0))
                    + Decimal(str(t.get("diger_masraflar") or 0))
                )
            satir = {
                "taksit_id": t.get("taksit_id") or t.get("id"),
                "taksit_no": no,
                "vade_tarihi": t.get("vade_tarihi"),
                "anapara": Decimal(str(t.get("anapara") or 0)),
                "faiz": Decimal(str(t.get("faiz") or 0)),
                "masraf": masraf,
                "bsmv": Decimal(str(t.get("bsmv") or 0)),
                "kkdf": Decimal(str(t.get("kkdf") or 0)),
                "komisyon": Decimal(str(t.get("komisyon") or 0)),
                "sigorta": Decimal(str(t.get("sigorta") or 0)),
                "dosya_masrafi": Decimal(str(t.get("dosya_masrafi") or 0)),
                "diger_masraflar": Decimal(str(t.get("diger_masraflar") or 0)),
                "gecikme_faizi": Decimal(str(t.get("gecikme_faizi") or 0)),
                "toplam": Decimal(str(t.get("toplam") or 0)),
                "odenen_tutar": Decimal(str(t.get("odenen_tutar") or 0)),
                "kalan": Decimal(str(t.get("kalan") or 0)),
                "durum": (t.get("durum") or "BEKLIYOR").upper(),
                "odeme_belge_no": t.get("odeme_belge_no") or "",
                "_yeni": False,
            }
            self._satirlar.append(satir)
            self._orijinal[no] = dict(satir)
        self._ana_para = Decimal(str(detay.get("ana_para") or 0))
        self._taksit_sayisi = int(detay.get("taksit_sayisi") or 0)
        self._ciz()

    def _ciz(self):
        for item in self.tablo.get_children():
            self.tablo.delete(item)
        self._satirlar.sort(key=lambda s: (int(s["taksit_no"]), str(s.get("vade_tarihi") or "")))
        plan_ana = sum((Decimal(str(s["anapara"])) for s in self._satirlar), Decimal("0"))
        for s in self._satirlar:
            s["toplam"] = (
                Decimal(str(s["anapara"]))
                + Decimal(str(s["faiz"]))
                + Decimal(str(s["masraf"]))
            )
            if (s.get("durum") or "") not in ("ODENDI", "IPTAL", "YAPILANDIRILDI", "ERKEN_KAPATILDI"):
                s["kalan"] = max(
                    Decimal("0"),
                    Decimal(str(s["toplam"])) - Decimal(str(s.get("odenen_tutar") or 0)),
                )
            tags = [s.get("durum") or "BEKLIYOR"]
            if s.get("_yeni"):
                tags.append("YENI")
            elif self._satir_degisti(s):
                tags.append("DEGISTI")
            vade = s.get("vade_tarihi")
            vade_yazi = vade.strftime("%d.%m.%Y") if hasattr(vade, "strftime") else str(vade or "")
            self.tablo.insert(
                "",
                "end",
                iid=str(s["taksit_no"]),
                values=(
                    s["taksit_no"],
                    vade_yazi,
                    _para(s["anapara"]),
                    _para(s["faiz"]),
                    _para(s["masraf"]),
                    _para(s["toplam"]),
                    _para(s.get("odenen_tutar")),
                    _para(s.get("kalan")),
                    s.get("durum") or "",
                    s.get("odeme_belge_no") or "",
                ),
                tags=tuple(tags),
            )
        max_no = max((int(s["taksit_no"]) for s in self._satirlar), default=0)
        self.ozet_lbl.configure(
            text=(
                f"Satır: {len(self._satirlar)} · Plan anapara: {_para(plan_ana)} · "
                f"Kredi ana para: {_para(self._ana_para)} · "
                f"Kayıtlı taksit_sayısı: {self._taksit_sayisi} · "
                f"max(no): {max_no} → kayda {max(self._taksit_sayisi, max_no)}"
            )
        )
        uyari = []
        if plan_ana != self._ana_para:
            uyari.append(
                f"Anapara tutarsız (plan {_para(plan_ana)} ≠ {_para(self._ana_para)}). "
                "Kaydet engellenir; tutarları hizalayın."
            )
        self.uyari_lbl.configure(text=" · ".join(uyari))

    def _satir_degisti(self, s: dict) -> bool:
        o = self._orijinal.get(int(s["taksit_no"]))
        if not o:
            return True
        if o.get("vade_tarihi") != s.get("vade_tarihi"):
            return True
        for alan in ("anapara", "faiz", "masraf"):
            if Decimal(str(o.get(alan) or 0)) != Decimal(str(s.get(alan) or 0)):
                return True
        return False

    def _secili(self) -> dict | None:
        sec = self.tablo.selection()
        if not sec:
            return None
        no = int(sec[0])
        return next((s for s in self._satirlar if int(s["taksit_no"]) == no), None)

    def _kilitli(self, s: dict) -> bool:
        return (s.get("durum") or "").upper() in (
            "ODENDI",
            "IPTAL",
            "YAPILANDIRILDI",
            "ERKEN_KAPATILDI",
        )

    def _ekle(self):
        nolar = {int(s["taksit_no"]) for s in self._satirlar}
        # Eksik banka numarası tercihi: min-1 veya aralıkta boş
        aday = None
        if nolar:
            mn, mx = min(nolar), max(nolar)
            for n in range(mn, mx + 1):
                if n not in nolar:
                    aday = n
                    break
            if aday is None:
                aday = mn - 1 if mn > 1 else mx + 1
        else:
            aday = 1
        varsayilan_vade = date.today()
        # Kasım benzeri: ilk açık vadeden 1 ay önce öner
        acik = sorted(
            (s for s in self._satirlar if not self._kilitli(s)),
            key=lambda s: s.get("vade_tarihi") or date.max,
        )
        if acik and acik[0].get("vade_tarihi"):
            v0 = acik[0]["vade_tarihi"]
            y, m = v0.year, v0.month - 1
            if m < 1:
                y, m = y - 1, 12
            gun = min(v0.day, 28)
            varsayilan_vade = date(y, m, gun)
        ornek = acik[0] if acik else (self._satirlar[0] if self._satirlar else None)
        sonuc = self._satir_form(
            baslik="Taksit Ekle",
            taksit_no=aday,
            vade=varsayilan_vade,
            anapara=ornek["anapara"] if ornek else Decimal("0"),
            faiz=ornek["faiz"] if ornek else Decimal("0"),
            masraf=ornek["masraf"] if ornek else Decimal("0"),
            no_duzenlenebilir=True,
        )
        if not sonuc:
            return
        if int(sonuc["taksit_no"]) in nolar:
            messagebox.showerror("Taksit", "Bu taksit numarası zaten var.", parent=self)
            return
        sonuc["odenen_tutar"] = Decimal("0")
        sonuc["kalan"] = sonuc["toplam"]
        sonuc["durum"] = "BEKLIYOR"
        sonuc["odeme_belge_no"] = ""
        sonuc["bsmv"] = Decimal("0")
        sonuc["kkdf"] = Decimal("0")
        sonuc["komisyon"] = Decimal("0")
        sonuc["sigorta"] = Decimal("0")
        sonuc["dosya_masrafi"] = Decimal("0")
        sonuc["diger_masraflar"] = Decimal(str(sonuc["masraf"]))
        sonuc["gecikme_faizi"] = Decimal("0")
        sonuc["_yeni"] = True
        self._satirlar.append(sonuc)
        self._ciz()
        self.tablo.selection_set(str(sonuc["taksit_no"]))
        self.tablo.see(str(sonuc["taksit_no"]))

    def _duzenle(self):
        s = self._secili()
        if not s:
            messagebox.showinfo("Seçim", "Düzenlenecek taksiti seçin.", parent=self)
            return
        if self._kilitli(s):
            messagebox.showinfo(
                "Kilitli",
                "Ödenmiş/kapalı taksit düzenlenemez; ödeme bağlantısı korunur.\n"
                f"Belge: {s.get('odeme_belge_no') or '—'}",
                parent=self,
            )
            return
        sonuc = self._satir_form(
            baslik=f"Taksit Düzenle — {s['taksit_no']}",
            taksit_no=int(s["taksit_no"]),
            vade=s.get("vade_tarihi") or date.today(),
            anapara=s["anapara"],
            faiz=s["faiz"],
            masraf=s["masraf"],
            no_duzenlenebilir=bool(s.get("_yeni")),
        )
        if not sonuc:
            return
        s.update(sonuc)
        self._ciz()

    def _sil(self):
        s = self._secili()
        if not s:
            return
        if self._kilitli(s):
            messagebox.showerror(
                "Silinemez",
                "Ödenmiş/kapalı taksit plandan çıkarılamaz.",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Sil",
            f"{s['taksit_no']}. taksit plandan çıkarılsın mı?",
            parent=self,
        ):
            return
        self._satirlar = [x for x in self._satirlar if int(x["taksit_no"]) != int(s["taksit_no"])]
        self._ciz()

    def _plan_payload(self) -> list[dict]:
        out = []
        for s in self._satirlar:
            # Masraf alanı UI toplamı; alt bileşenler korunur, fark digere yazılır.
            alt = (
                Decimal(str(s.get("bsmv") or 0))
                + Decimal(str(s.get("kkdf") or 0))
                + Decimal(str(s.get("komisyon") or 0))
                + Decimal(str(s.get("sigorta") or 0))
                + Decimal(str(s.get("dosya_masrafi") or 0))
                + Decimal(str(s.get("diger_masraflar") or 0))
                + Decimal(str(s.get("gecikme_faizi") or 0))
            )
            masraf = Decimal(str(s.get("masraf") or 0))
            diger = Decimal(str(s.get("diger_masraflar") or 0))
            if masraf != alt:
                diger = max(Decimal("0"), masraf - (alt - diger))
            out.append(
                {
                    "taksit_no": int(s["taksit_no"]),
                    "vade_tarihi": s["vade_tarihi"],
                    "anapara": s["anapara"],
                    "faiz": s["faiz"],
                    "bsmv": s.get("bsmv") or 0,
                    "kkdf": s.get("kkdf") or 0,
                    "komisyon": s.get("komisyon") or 0,
                    "sigorta": s.get("sigorta") or 0,
                    "dosya_masrafi": s.get("dosya_masrafi") or 0,
                    "diger_masraflar": diger,
                    "gecikme_faizi": s.get("gecikme_faizi") or 0,
                    "masraf": masraf,
                }
            )
        return out

    def _onizle_goster(self):
        try:
            oz = BankaKrediService.plan_duzenleme_onizle(self.kredi_id, self._plan_payload())
        except Exception as hata:
            messagebox.showerror("Önizleme", str(hata), parent=self)
            return
        satirlar = []
        for e in oz.get("eklenen") or []:
            satirlar.append(
                f"+ Eklendi: {e['taksit_no']} · {e['vade_tarihi']} · toplam {_para(e['toplam'])}"
            )
        for d in oz.get("degisen") or []:
            parca = ", ".join(
                f"{k}: {_para(v['eski']) if k != 'vade_tarihi' else v['eski']} → "
                f"{_para(v['yeni']) if k != 'vade_tarihi' else v['yeni']}"
                for k, v in (d.get("farklar") or {}).items()
            )
            satirlar.append(f"~ Değişti: {d['taksit_no']} ({d.get('durum')}) · {parca}")
        for s in oz.get("silinen") or []:
            satirlar.append(f"- Silindi: {s['taksit_no']} ({s.get('durum')})")
        for u in oz.get("uyarilar") or []:
            satirlar.append(f"! {u}")
        if not satirlar:
            satirlar.append("Değişiklik yok.")
        messagebox.showinfo(
            "Değişiklik özeti",
            "\n".join(satirlar[:40])
            + (
                f"\n… (+{len(satirlar) - 40} satır)"
                if len(satirlar) > 40
                else ""
            ),
            parent=self,
        )

    def _kaydet(self):
        if not (yetki_var("banka_kredi_duzenleme") or yetki_var("finans_duzenleme") or yetki_var("banka_kredi_plan")):
            messagebox.showwarning("Yetki", "Plan düzenleme yetkiniz yok.", parent=self)
            return
        try:
            oz = BankaKrediService.plan_duzenleme_onizle(self.kredi_id, self._plan_payload())
        except Exception as hata:
            messagebox.showerror("Plan", str(hata), parent=self)
            return
        ozet = []
        ozet.append(f"Eklenen: {len(oz.get('eklenen') or [])}")
        ozet.append(f"Değişen: {len(oz.get('degisen') or [])}")
        ozet.append(f"Silinen: {len(oz.get('silinen') or [])}")
        if oz.get("uyarilar"):
            ozet.append("Uyarılar:\n- " + "\n- ".join(oz["uyarilar"][:8]))
        if not oz.get("kaydedilebilir"):
            messagebox.showerror(
                "Kaydedilemez",
                "Önizleme engelleri var:\n" + "\n".join(ozet),
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Planı kaydet",
            "Değişiklikler kaydedilsin mi?\n\n"
            + "\n".join(ozet)
            + "\n\nÖdeme / kullandırım / banka çıkışı yazılmaz.",
            parent=self,
        ):
            return
        try:
            self.result = BankaKrediService.odeme_plani_kaydet(
                self.kredi_id,
                self._plan_payload(),
                aciklama="Kredi planı düzenleme ekranı",
            )
        except Exception as hata:
            messagebox.showerror("Kayıt", str(hata), parent=self)
            return
        messagebox.showinfo(
            "Kaydedildi",
            f"Plan versiyon {self.result.get('versiyon')} · "
            f"taksit_sayısı hedefi max(no) ile güncellendi "
            f"({self.result.get('taksit_sayisi')}).",
            parent=self,
        )
        if self.yenile_cb:
            self.yenile_cb()
        self.destroy()

    def _satir_form(
        self,
        *,
        baslik: str,
        taksit_no: int,
        vade: date,
        anapara,
        faiz,
        masraf,
        no_duzenlenebilir: bool,
    ) -> dict | None:
        dlg = tk.Toplevel(self)
        dlg.title(baslik)
        dlg.transient(self)
        dlg.grab_set()
        frm = ttk.Frame(dlg, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text="Taksit no").grid(row=0, column=0, sticky="w", pady=3)
        no_ent = ttk.Entry(frm, width=12)
        no_ent.insert(0, str(taksit_no))
        no_ent.grid(row=0, column=1, sticky="w", pady=3)
        if not no_duzenlenebilir:
            no_ent.configure(state="readonly")
        ttk.Label(frm, text="Vade (GG.AA.YYYY)").grid(row=1, column=0, sticky="w", pady=3)
        vade_ent = ttk.Entry(frm, width=14)
        vade_ent.insert(0, vade.strftime("%d.%m.%Y") if hasattr(vade, "strftime") else str(vade))
        vade_ent.grid(row=1, column=1, sticky="w", pady=3)
        alanlar = []
        for i, (kod, etiket, deger) in enumerate(
            (
                ("anapara", "Anapara", anapara),
                ("faiz", "Faiz", faiz),
                ("masraf", "Masraf", masraf),
            ),
            start=2,
        ):
            ttk.Label(frm, text=etiket).grid(row=i, column=0, sticky="w", pady=3)
            ent = ttk.Entry(frm, width=16)
            ent.insert(0, f"{Decimal(str(deger or 0)):.2f}".replace(".", ","))
            ent.grid(row=i, column=1, sticky="w", pady=3)
            alanlar.append((kod, ent))
        sonuc: dict = {}

        def _coz_tutar(metin: str) -> Decimal:
            ham = (metin or "0").strip().replace(" ", "")
            if "," in ham and "." in ham:
                if ham.rfind(",") > ham.rfind("."):
                    ham = ham.replace(".", "").replace(",", ".")
                else:
                    ham = ham.replace(",", "")
            else:
                ham = ham.replace(",", ".")
            return Decimal(ham)

        def onay():
            try:
                no = int(no_ent.get().strip())
                if no < 1:
                    raise ValueError("Taksit no geçersiz.")
                vd = datetime.strptime(vade_ent.get().strip(), "%d.%m.%Y").date()
                degerler = {kod: _coz_tutar(ent.get()) for kod, ent in alanlar}
            except Exception as hata:
                messagebox.showerror("Form", str(hata), parent=dlg)
                return
            sonuc.update(
                {
                    "taksit_no": no,
                    "vade_tarihi": vd,
                    "anapara": degerler["anapara"],
                    "faiz": degerler["faiz"],
                    "masraf": degerler["masraf"],
                    "toplam": degerler["anapara"] + degerler["faiz"] + degerler["masraf"],
                }
            )
            dlg.destroy()

        alt = ttk.Frame(frm)
        alt.grid(row=5, column=0, columnspan=2, sticky="e", pady=10)
        ttk.Button(alt, text="İptal", command=dlg.destroy).pack(side="right", padx=4)
        ttk.Button(alt, text="Tamam", command=onay).pack(side="right", padx=4)
        self.wait_window(dlg)
        return sonuc or None


def odeme_planlari_sayfasi_goster(app):
    kredi_hareketleri_sayfasi_goster(app)
    messagebox.showinfo(
        "Ödeme planları",
        "Bir krediye çift tıklayıp «Ödeme planı» / Excel aktarımını kullanın.",
    )


def bekleyen_taksitler_sayfasi_goster(app):
    BankaKrediService.schema_hazirla()
    app._icerigi_temizle()
    _finans_menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="Bekleyen Taksitler", style="Baslik.TLabel").pack(side="left")
    ttk.Button(
        ust, text="← Banka Kredileri", command=lambda: banka_kredileri_menusu_goster(app)
    ).pack(side="right")
    _oturum_banner(app.icerik)
    tv = ttk.Treeview(
        app.icerik,
        columns=("kredi", "no", "vade", "toplam", "durum"),
        show="headings",
        height=18,
    )
    for k, b, w in (
        ("kredi", "Kredi", 220),
        ("no", "Taksit", 60),
        ("vade", "Vade", 100),
        ("toplam", "Kalan", 100),
        ("durum", "Durum", 110),
    ):
        tv.heading(k, text=b)
        tv.column(k, width=w)
    tv.pack(fill="both", expand=True, pady=8)
    for t in BankaKrediService.bekleyen_taksitler(limit=500):
        tv.insert(
            "",
            "end",
            iid=str(t["taksit_id"]),
            values=(
                t.get("kredi_adi"),
                t.get("taksit_no"),
                t.get("vade_tarihi"),
                _para(t.get("kalan") if t.get("kalan") is not None else t.get("toplam")),
                t.get("durum") or "BEKLIYOR",
            ),
        )

    def ode():
        s = tv.selection()
        if not s:
            return
        KrediTaksitOdemePenceresi(
            app.icerik.winfo_toplevel(),
            int(s[0]),
            yenile_cb=lambda: bekleyen_taksitler_sayfasi_goster(app),
        )

    btn_satir = ttk.Frame(app.icerik)
    btn_satir.pack(anchor="w", pady=4)

    def geri_al():
        s = tv.selection()
        if not s:
            messagebox.showinfo("Ödemeyi Geri Al", "Taksit seçin.")
            return
        dlg = KrediOdemeGeriAlDialog(
            app.icerik.winfo_toplevel(),
            int(s[0]),
            yenile_cb=lambda: bekleyen_taksitler_sayfasi_goster(app),
        )
        app.icerik.winfo_toplevel().wait_window(dlg)

    ttk.Button(btn_satir, text="Taksiti Öde", command=ode).pack(side="left", padx=(0, 6))
    ttk.Button(btn_satir, text="Ödemeyi Geri Al", command=geri_al).pack(side="left")
    tv.bind("<Double-1>", lambda _e: ode())
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: bekleyen_taksitler_sayfasi_goster(app))


def odenen_taksitler_sayfasi_goster(app):
    BankaKrediService.schema_hazirla()
    app._icerigi_temizle()
    _finans_menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="Ödenen Taksitler", style="Baslik.TLabel").pack(side="left")
    ttk.Button(
        ust, text="← Banka Kredileri", command=lambda: banka_kredileri_menusu_goster(app)
    ).pack(side="right")
    _oturum_banner(app.icerik)
    tv = ttk.Treeview(
        app.icerik,
        columns=("kredi", "no", "odeme", "toplam", "belge"),
        show="headings",
        height=18,
    )
    for k, b, w in (
        ("kredi", "Kredi", 220),
        ("no", "Taksit", 60),
        ("odeme", "Ödeme", 100),
        ("toplam", "Toplam", 100),
        ("belge", "Belge", 120),
    ):
        tv.heading(k, text=b)
        tv.column(k, width=w)
    tv.pack(fill="both", expand=True, pady=8)
    for t in BankaKrediService.odenen_taksitler(limit=500):
        tv.insert(
            "",
            "end",
            values=(
                t.get("kredi_adi"),
                t.get("taksit_no"),
                t.get("odeme_tarihi"),
                _para(t.get("toplam") or t.get("odenen_tutar")),
                t.get("odeme_belge_no") or "",
            ),
        )
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: odenen_taksitler_sayfasi_goster(app))


def kredi_taksit_odeme_sayfasi_goster(app):
    bekleyen_taksitler_sayfasi_goster(app)


def _tarih_yazi(deger) -> str:
    if deger is None:
        return ""
    if isinstance(deger, date):
        return deger.strftime("%d.%m.%Y")
    return str(deger)


def _odeme_gunu_yazi(vade, odeme_gunu=None) -> str:
    """Örn: 15.09.2026 (ayın 15'i)"""
    if isinstance(vade, date):
        gun = vade.day
        return f"{vade.strftime('%d.%m.%Y')} (ayın {gun}'i)"
    if odeme_gunu:
        return f"Ayın {int(odeme_gunu)}'i"
    return ""


def _rapor_tablo(parent, kolonlar, satirlar, satir_degerleri, *, iid_al=None, cift_tik=None):
    """kolonlar: [(kod, baslik, genislik), ...] — Treeview doldurur."""
    cerceve = ttk.Frame(parent)
    cerceve.pack(fill="both", expand=True)
    tv = ttk.Treeview(
        cerceve,
        columns=[k for k, _, _ in kolonlar],
        show="headings",
        height=16,
    )
    kaydir = ttk.Scrollbar(cerceve, orient="vertical", command=tv.yview)
    tv.configure(yscrollcommand=kaydir.set)
    tv.pack(side="left", fill="both", expand=True)
    kaydir.pack(side="right", fill="y")
    for k, b, w in kolonlar:
        tv.heading(k, text=b)
        ank = "e" if k in {
            "ana_para", "kalan_anapara", "kalan_borc", "toplam", "anapara", "faiz",
            "masraf", "tutar", "oran", "kredi_sayisi", "taksit_sayisi", "kalan_taksit",
            "aylik", "aylik_taksit",
        } else "w"
        tv.column(k, width=w, anchor=ank, stretch=True)
    if not satirlar:
        tv.insert("", "end", values=tuple("—" if i else "Kayıt yok" for i in range(len(kolonlar))))
        return tv
    for s in satirlar:
        kwargs = {}
        if iid_al is not None:
            iid = iid_al(s)
            if iid is not None:
                kwargs["iid"] = str(iid)
        tv.insert("", "end", values=satir_degerleri(s), **kwargs)
    if cift_tik is not None:
        def _acil(_event, tablo=tv, handler=cift_tik):
            secim = tablo.selection()
            if not secim:
                return
            handler(secim[0], tablo)

        tv.bind("<Double-1>", _acil)
    return tv


def kredi_raporlari_sayfasi_goster(app):
    if not (yetki_var("banka_kredi_rapor") or yetki_var("finans_goruntuleme")):
        messagebox.showwarning("Yetki", "Rapor görüntüleme yetkiniz yok.")
        return
    BankaKrediService.schema_hazirla()
    app._icerigi_temizle()
    _finans_menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="Kredi Raporları", style="Baslik.TLabel").pack(side="left")
    ttk.Button(
        ust, text="← Banka Kredileri", command=lambda: banka_kredileri_menusu_goster(app)
    ).pack(side="right")
    _oturum_banner(app.icerik)
    ttk.Label(
        app.icerik,
        text="Bir kredi satırına çift tıklayarak detay ve işlemler penceresini açabilirsiniz.",
        font=("Segoe UI", 9),
    ).pack(anchor="w", pady=(0, 4))

    parent = app.icerik.winfo_toplevel()

    def _kredi_ac(iid, _tablo=None):
        try:
            kid = int(str(iid).split(":")[-1])
        except ValueError:
            return
        KrediDetayPenceresi(parent, kid, yenile_cb=lambda: _yenile(gun_var.get()))

    def _taksit_kredi_ac(iid, _tablo=None):
        # iid formatı: kredi_id:taksit_id veya sadece kredi_id
        try:
            parcalar = str(iid).split(":")
            kid = int(parcalar[0])
        except ValueError:
            return
        KrediDetayPenceresi(parent, kid, yenile_cb=lambda: _yenile(gun_var.get()))

    def _yenile(gun=30):
        for cocuk in notebook.winfo_children():
            cocuk.destroy()
        # Bakiye özeti
        f1 = ttk.Frame(notebook)
        notebook.add(f1, text="Bakiye özeti")
        _rapor_tablo(
            f1,
            (
                ("belge", "Belge No", 100),
                ("banka", "Banka", 130),
                ("kredi", "Kredi", 160),
                ("ana", "Anapara", 95),
                ("kalan_a", "Kalan Anapara", 105),
                ("aylik", "Aylık Taksit", 105),
                ("vade", "Ödeme Günü / Vade", 150),
                ("kalan_b", "Kalan Borç", 95),
                ("taksit", "Kalan Tk.", 70),
                ("durum", "Durum", 90),
            ),
            BankaKrediService.rapor_bakiye_ozeti(),
            lambda s: (
                s.get("belge_no") or "",
                s.get("banka_adi") or "",
                s.get("kredi_adi") or "",
                _para(s.get("ana_para")),
                _para(s.get("kalan_anapara")),
                _para(s.get("aylik_taksit_tutari")),
                _odeme_gunu_yazi(s.get("gelecek_taksit_tarihi"), s.get("odeme_gunu")),
                _para(s.get("kalan_borc")),
                s.get("kalan_taksit_sayisi") or 0,
                s.get("durum") or "",
            ),
            iid_al=lambda s: s.get("kredi_id"),
            cift_tik=_kredi_ac,
        )
        # Bankalara göre
        f2 = ttk.Frame(notebook)
        notebook.add(f2, text="Bankalara göre")
        _rapor_tablo(
            f2,
            (
                ("banka", "Banka", 200),
                ("adet", "Kredi Sayısı", 100),
                ("ana", "Anapara", 120),
                ("kalan_a", "Kalan Anapara", 120),
                ("kalan_b", "Kalan Borç", 120),
            ),
            BankaKrediService.rapor_bankalara_gore(),
            lambda s: (
                s.get("banka_adi") or "",
                s.get("kredi_sayisi") or 0,
                _para(s.get("ana_para")),
                _para(s.get("kalan_anapara")),
                _para(s.get("kalan_borc")),
            ),
        )
        # Vadesi geçen
        f3 = ttk.Frame(notebook)
        notebook.add(f3, text="Vadesi geçen")
        _rapor_tablo(
            f3,
            (
                ("kredi", "Kredi", 180),
                ("no", "Taksit", 60),
                ("vade", "Vade", 100),
                ("ana", "Anapara", 90),
                ("faiz", "Faiz", 80),
                ("masraf", "Masraf", 80),
                ("toplam", "Kalan Tutar", 100),
                ("durum", "Durum", 100),
            ),
            BankaKrediService.rapor_vadesi_gecen(),
            lambda s: (
                s.get("kredi_adi") or "",
                s.get("taksit_no") or "",
                _tarih_yazi(s.get("vade_tarihi")),
                _para(s.get("kalan_anapara") if s.get("kalan_anapara") is not None else s.get("anapara")),
                _para(s.get("faiz")),
                _para(
                    Decimal(str(s.get("bsmv") or 0))
                    + Decimal(str(s.get("kkdf") or 0))
                    + Decimal(str(s.get("komisyon") or 0))
                    + Decimal(str(s.get("sigorta") or 0))
                    + Decimal(str(s.get("dosya_masrafi") or 0))
                    + Decimal(str(s.get("diger_masraflar") or 0))
                    + Decimal(str(s.get("masraf") or 0))
                    + Decimal(str(s.get("gecikme_faizi") or 0))
                ),
                _para(s.get("kalan") if s.get("kalan") is not None else s.get("toplam")),
                s.get("durum") or "",
            ),
            iid_al=lambda s: f"{s.get('kredi_id')}:{s.get('taksit_id')}",
            cift_tik=_taksit_kredi_ac,
        )
        # Takvim
        f4 = ttk.Frame(notebook)
        notebook.add(f4, text=f"{gun} gün takvim")
        _rapor_tablo(
            f4,
            (
                ("vade", "Vade", 100),
                ("adet", "Taksit Adedi", 90),
                ("ana", "Anapara", 100),
                ("faiz", "Faiz", 90),
                ("masraf", "Masraf", 90),
                ("toplam", "Taksit Tutarı", 110),
            ),
            BankaKrediService.rapor_takvim(gun),
            lambda s: (
                _tarih_yazi(s.get("vade_tarihi")),
                s.get("taksit_sayisi") or 0,
                _para(s.get("anapara")),
                _para(s.get("faiz")),
                _para(s.get("masraf")),
                _para(s.get("toplam")),
            ),
        )
        # Maliyet
        f5 = ttk.Frame(notebook)
        notebook.add(f5, text="Maliyet dağılımı")
        _rapor_tablo(
            f5,
            (
                ("etiket", "Bileşen", 220),
                ("tutar", "Tutar", 120),
                ("oran", "Oran %", 90),
            ),
            BankaKrediService.rapor_maliyet_dagilimi(),
            lambda s: (
                s.get("etiket") or s.get("bilesen") or "",
                _para(s.get("tutar")),
                _para(s.get("oran")),
            ),
        )

    arac = ttk.Frame(app.icerik)
    arac.pack(fill="x", pady=(4, 6))
    ttk.Label(arac, text="Takvim:").pack(side="left")
    gun_var = tk.IntVar(value=30)
    for g in (7, 30, 90):
        ttk.Radiobutton(
            arac, text=f"{g} gün", variable=gun_var, value=g,
            command=lambda: _yenile(gun_var.get()),
        ).pack(side="left", padx=4)
    ttk.Button(arac, text="Yenile", command=lambda: _yenile(gun_var.get())).pack(
        side="left", padx=8
    )

    notebook = ttk.Notebook(app.icerik)
    notebook.pack(fill="both", expand=True, pady=(4, 0))
    _yenile(30)

    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: kredi_raporlari_sayfasi_goster(app))


def kredi_hesap_eslemeleri_sayfasi_goster(app):
    if not (
        yetki_var("banka_kredi_hesap_esleme")
        or yetki_var("finans_duzenleme")
        or yetki_var("muhasebe_fis_olusturma")
    ):
        messagebox.showwarning("Yetki", "Hesap eşleştirme yetkiniz yok.")
        return
    app._icerigi_temizle()
    _finans_menu_isaretle(app)
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="Kredi Muhasebe Hesap Eşleştirmeleri", style="Baslik.TLabel").pack(
        side="left"
    )
    ttk.Button(
        ust, text="← Banka Kredileri", command=lambda: banka_kredileri_menusu_goster(app)
    ).pack(side="right")
    _oturum_banner(app.icerik)
    ttk.Label(
        app.icerik,
        text="Hesap kodları kaynak koda sabitlenmez. Firma bazında eşleştirin. "
        "Öneri: 300/400 krediler, 102 banka, 660/780 finansman giderleri.",
    ).pack(anchor="w", pady=(8, 8))
    try:
        from database.muhasebe_entegrasyon import HesapEslemeService
        from database.models.genel_muhasebe import ESLEME_ANAHTARLARI

        liste = HesapEslemeService.listele()
        kredi_anahtarlar = {a for a, _ in ESLEME_ANAHTARLARI if a.startswith("kredi_") or a.startswith("kur_")}
        kredi_anahtarlar |= {"banka", "giderler"}
        tv = ttk.Treeview(app.icerik, columns=("anahtar", "aciklama", "hesap"), show="headings", height=18)
        for k, b, w in (
            ("anahtar", "Anahtar", 180),
            ("aciklama", "Açıklama", 260),
            ("hesap", "Hesap", 200),
        ):
            tv.heading(k, text=b)
            tv.column(k, width=w)
        tv.pack(fill="both", expand=True)
        for e in liste:
            if e.get("anahtar") not in kredi_anahtarlar:
                continue
            hesap = e.get("hesap_kodu") or ""
            if e.get("hesap_adi"):
                hesap = f"{hesap} {e.get('hesap_adi')}".strip()
            tv.insert("", "end", values=(e.get("anahtar"), e.get("aciklama"), hesap or "— seçilmedi —"))

        def kaydet():
            s = tv.selection()
            if not s:
                return
            anahtar = tv.item(s[0], "values")[0]
            hesap_id = simpledialog.askinteger(
                "Hesap",
                f"{anahtar} için muhasebe hesap_id girin (boş=kaldır için 0):",
            )
            if hesap_id is None:
                return
            try:
                HesapEslemeService.kaydet(anahtar, None if hesap_id == 0 else hesap_id)
                kredi_hesap_eslemeleri_sayfasi_goster(app)
            except Exception as hata:
                messagebox.showerror("Hata", str(hata))

        ttk.Button(app.icerik, text="Seçili satırı eşleştir", command=kaydet).pack(anchor="w", pady=6)
    except Exception as hata:
        ttk.Label(app.icerik, text=f"Eşleştirme ekranı açılamadı: {hata}").pack(anchor="w")
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: kredi_hesap_eslemeleri_sayfasi_goster(app))
