"""Raporlar > Finans > POS Komisyon Giderleri — gerçek GiderFisi / PosValor kayıtları."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from tkinter import messagebox, ttk
import tkinter as tk

from ui_takvim import takvim_butonu
from database.pos_komisyon_rapor_service import PosKomisyonRaporService
from database.pos_komisyon_gider_service import (
    GIDER_TURU_KOMISYON,
    PosKomisyonGiderService,
)

_log = logging.getLogger(__name__)

KOLONLAR = (
    ("pos_tarih", "POS Tar.", 90),
    ("gider_tarih", "Gider Tar.", 90),
    ("aktarim_tarih", "Aktarım Tar.", 90),
    ("muhasebe_tarih", "Muh. Tar.", 90),
    ("banka", "Banka", 110),
    ("pos_hesap", "POS Hesabı", 120),
    ("belge_no", "Kaynak Belge", 110),
    ("cari", "Cari", 150),
    ("hizmet_kod", "Kart Kod", 90),
    ("hizmet_ad", "Kart Adı", 160),
    ("brut", "Brüt", 90),
    ("oran", "Oran %", 70),
    ("tahmini_komisyon", "Tahmini Kom.", 95),
    ("kesin_komisyon", "Kesin Kom.", 95),
    ("komisyon_fark", "Fark", 80),
    ("diger_kesinti", "Diğer Kes.", 90),
    ("iade_duzeltme", "İade/Düz.", 85),
    ("net_gider", "Net Gider", 95),
    ("gider_belge_no", "Gider Fiş No", 110),
    ("muhasebe_fis_no", "Muh. Fiş No", 100),
    ("gider_durum", "Gider Durum", 90),
    ("muhasebe_durum", "Muh. Durum", 100),
    ("baglanti_kontrol", "Bağlantı", 120),
)


def _para(v) -> str:
    try:
        return f"{float(v or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return "0,00"


def _tarih_str(t) -> str:
    if t is None:
        return ""
    if isinstance(t, datetime):
        t = t.date()
    if isinstance(t, date):
        return t.strftime("%d.%m.%Y")
    return str(t)


def _tarih_oku(entry) -> date | None:
    raw = (entry.get() or "").strip()
    if not raw:
        return None
    return datetime.strptime(raw, "%d.%m.%Y").date()


def _dun() -> date:
    return date.today() - timedelta(days=1)


def pos_komisyon_giderleri_raporu_goster(
    app,
    *,
    geri_fn=None,
    baslangic_filtre: dict | None = None,
):
    """POS Komisyon Giderleri raporu.

    baslangic_filtre: POS ekranından aktarılan {pos_hesap_id, tarih_esasi, hizli/bas/bit}
    """
    app._icerigi_temizle()
    try:
        from odeme_durumu_ui import _finans_isaretle

        _finans_isaretle(app)
    except Exception:
        pass

    filtre0 = dict(baslangic_filtre or {})
    tarih_esasi0 = (filtre0.get("tarih_esasi") or "gider").strip().lower()
    if filtre0.get("hizli"):
        hizli0 = filtre0["hizli"]
    elif filtre0.get("bas") and filtre0.get("bit") and filtre0["bas"] == filtre0["bit"]:
        hizli0 = filtre0["bas"]
    else:
        hizli0 = _dun() if tarih_esasi0 == "gider" or not filtre0 else None

    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="POS KOMİSYON GİDERLERİ", style="Baslik.TLabel").pack(side="left")

    def _geri():
        if callable(geri_fn):
            geri_fn()
        else:
            try:
                from odeme_durumu_ui import finans_raporlar_menusu_goster

                finans_raporlar_menusu_goster(app)
            except Exception:
                pass

    ttk.Button(ust, text="← Geri", command=_geri).pack(side="right")

    # --- Filtreler ---
    fr = ttk.LabelFrame(app.icerik, text="Filtreler", padding=6)
    fr.pack(fill="x", pady=(8, 4))

    r1 = ttk.Frame(fr)
    r1.pack(fill="x", pady=2)
    ttk.Label(r1, text="Tarih esası").pack(side="left")
    esasi_var = tk.StringVar(value={
        "pos_islem": "POS işlem tarihi",
        "gider": "Gider tarihi",
        "aktarim": "Banka aktarım tarihi",
        "muhasebe": "Muhasebe tarihi",
    }.get(tarih_esasi0, "Gider tarihi"))
    esasi_map = {
        "POS işlem tarihi": "pos_islem",
        "Gider tarihi": "gider",
        "Banka aktarım tarihi": "aktarim",
        "Muhasebe tarihi": "muhasebe",
    }
    ttk.Combobox(
        r1, textvariable=esasi_var, values=list(esasi_map), width=22, state="readonly"
    ).pack(side="left", padx=4)

    ttk.Label(r1, text="Hızlı gün").pack(side="left", padx=(12, 0))
    hizli = ttk.Entry(r1, width=11)
    hizli.pack(side="left", padx=2)
    if hizli0:
        hizli.insert(0, hizli0.strftime("%d.%m.%Y"))
    takvim_butonu(r1, hizli, on_select=lambda _d: yenile())

    ttk.Label(r1, text="Başlangıç").pack(side="left", padx=(12, 0))
    bas_e = ttk.Entry(r1, width=11)
    bas_e.pack(side="left", padx=2)
    if filtre0.get("bas") and not hizli0:
        bas_e.insert(0, filtre0["bas"].strftime("%d.%m.%Y"))
    takvim_butonu(r1, bas_e)

    ttk.Label(r1, text="Bitiş").pack(side="left", padx=(8, 0))
    bit_e = ttk.Entry(r1, width=11)
    bit_e.pack(side="left", padx=2)
    if filtre0.get("bit") and not hizli0:
        bit_e.insert(0, filtre0["bit"].strftime("%d.%m.%Y"))
    takvim_butonu(r1, bit_e)

    r2 = ttk.Frame(fr)
    r2.pack(fill="x", pady=2)
    ttk.Label(r2, text="Ara").pack(side="left")
    ara_e = ttk.Entry(r2, width=28)
    ara_e.pack(side="left", padx=4)

    ttk.Label(r2, text="Gider durum").pack(side="left", padx=(10, 0))
    gdur_var = tk.StringVar(value="(Tümü)")
    ttk.Combobox(
        r2, textvariable=gdur_var, values=["(Tümü)", "ONAYLANDI", "IPTAL"], width=12, state="readonly"
    ).pack(side="left", padx=2)

    ttk.Label(r2, text="Muhasebe").pack(side="left", padx=(10, 0))
    mdur_var = tk.StringVar(value="(Tümü)")
    ttk.Combobox(
        r2,
        textvariable=mdur_var,
        values=["(Tümü)", "BEKLIYOR", "HAZIR", "AKTARILDI"],
        width=12,
        state="readonly",
    ).pack(side="left", padx=2)

    ttk.Label(r2, text="Bağlantı").pack(side="left", padx=(10, 0))
    bag_var = tk.StringVar(value="(Tümü)")
    ttk.Combobox(
        r2,
        textvariable=bag_var,
        values=[
            "(Tümü)",
            "UYUMLU",
            "MUHASEBE_BEKLIYOR",
            "EKSIK_KART",
            "YANLIS_KART",
            "EKSIK_KAYNAK",
            "IPTAL",
        ],
        width=18,
        state="readonly",
    ).pack(side="left", padx=2)

    iptal_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(r2, text="İptaller dahil", variable=iptal_var).pack(side="left", padx=8)

    pos_hesap_id_filtre = filtre0.get("pos_hesap_id")

    r3 = ttk.Frame(fr)
    r3.pack(fill="x", pady=2)
    ttk.Button(r3, text="Uygula", command=lambda: yenile()).pack(side="left")
    ttk.Button(r3, text="Temizle", command=lambda: _temizle()).pack(side="left", padx=4)
    ttk.Button(r3, text="Excel", command=lambda: _excel()).pack(side="left", padx=4)
    ttk.Button(r3, text="PDF", command=lambda: _pdf()).pack(side="left", padx=4)
    ttk.Button(r3, text="Bağlantı Kontrol", command=lambda: _toplu_kontrol()).pack(side="left", padx=4)
    ttk.Button(r3, text="Kart Bağlantısı Düzelt", command=lambda: _kart_duzelt()).pack(
        side="left", padx=4
    )

    # --- Aksiyonlar ---
    ax = ttk.Frame(app.icerik)
    ax.pack(fill="x", pady=4)
    ttk.Button(ax, text="Gider Fişini Aç", command=lambda: _gider_ac()).pack(side="left")
    ttk.Button(ax, text="POS / Tahsilat Aç", command=lambda: _pos_ac()).pack(side="left", padx=4)
    ttk.Button(ax, text="Muhasebe Fişi Aç", command=lambda: _muhasebe_ac()).pack(side="left", padx=4)
    ttk.Button(ax, text="Hizmet Kartı Aç", command=lambda: _hizmet_ac()).pack(side="left", padx=4)
    ttk.Button(ax, text="Bağlı Faturalar", command=lambda: _faturalar_ac()).pack(side="left", padx=4)
    ttk.Button(ax, text="Düzenle", command=lambda: _duzenle()).pack(side="left", padx=4)
    ttk.Button(ax, text="İptal Et", command=lambda: _iptal()).pack(side="left", padx=4)
    ttk.Button(ax, text="Bağlantıları Göster", command=lambda: _baglantilar()).pack(side="left", padx=4)
    ttk.Button(ax, text="Yenile", command=lambda: yenile()).pack(side="left", padx=4)

    ozet = ttk.Label(app.icerik, text="")
    ozet.pack(anchor="w", pady=(2, 4))

    cerceve = ttk.Frame(app.icerik)
    cerceve.pack(fill="both", expand=True)
    cols = [k for k, *_ in KOLONLAR]
    tablo = ttk.Treeview(cerceve, columns=cols, show="headings", selectmode="browse")
    for k, baslik, w in KOLONLAR:
        tablo.heading(k, text=baslik)
        tablo.column(k, width=w, minwidth=50, stretch=False)
    sy = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
    sx = ttk.Scrollbar(cerceve, orient="horizontal", command=tablo.xview)
    tablo.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
    tablo.grid(row=0, column=0, sticky="nsew")
    sy.grid(row=0, column=1, sticky="ns")
    sx.grid(row=1, column=0, sticky="ew")
    cerceve.rowconfigure(0, weight=1)
    cerceve.columnconfigure(0, weight=1)

    state: dict = {"satirlar": [], "iid_map": {}}

    menu = tk.Menu(app, tearoff=0)
    menu.add_command(label="Gider Fişini Aç", command=lambda: _gider_ac())
    menu.add_command(label="POS / Tahsilat Aç", command=lambda: _pos_ac())
    menu.add_command(label="Muhasebe Fişi Aç", command=lambda: _muhasebe_ac())
    menu.add_command(label="Hizmet Kartı Aç", command=lambda: _hizmet_ac())
    menu.add_command(label="Bağlı Faturalar", command=lambda: _faturalar_ac())
    menu.add_separator()
    menu.add_command(label="Düzenle", command=lambda: _duzenle())
    menu.add_command(label="Bağlantıları Göster", command=lambda: _baglantilar())
    menu.add_command(label="İptal Et", command=lambda: _iptal())

    def _secili() -> dict | None:
        sec = tablo.selection()
        if not sec:
            return None
        return state["iid_map"].get(sec[0])

    def _filtre_param() -> dict:
        nonlocal pos_hesap_id_filtre
        esasi = esasi_map.get(esasi_var.get(), "gider")
        try:
            ht = _tarih_oku(hizli)
        except ValueError:
            raise ValueError("Hızlı gün tarihi GG.AA.YYYY olmalı.")
        try:
            bas = _tarih_oku(bas_e)
            bit = _tarih_oku(bit_e)
        except ValueError:
            raise ValueError("Başlangıç/bitiş tarihi GG.AA.YYYY olmalı.")
        if ht is not None:
            bas = bit = ht
        gd = gdur_var.get()
        md = mdur_var.get()
        bg = bag_var.get()
        return {
            "tarih_esasi": esasi,
            "bas": bas,
            "bit": bit,
            "pos_hesap_id": int(pos_hesap_id_filtre) if pos_hesap_id_filtre else None,
            "ara": (ara_e.get() or "").strip() or None,
            "gider_durum": None if gd == "(Tümü)" else gd,
            "muhasebe_durum": None if md == "(Tümü)" else md,
            "baglanti": None if bg == "(Tümü)" else bg,
            "iptal_dahil": bool(iptal_var.get()),
        }

    def yenile():
        try:
            p = _filtre_param()
        except ValueError as hata:
            messagebox.showerror("Filtre", str(hata), parent=app)
            return
        try:
            rapor = PosKomisyonRaporService.listele(**p)
        except Exception as hata:
            _log.exception("POS komisyon raporu")
            messagebox.showerror("Rapor", f"Liste alınamadı:\n{hata}", parent=app)
            return
        for i in tablo.get_children():
            tablo.delete(i)
        state["satirlar"] = rapor["satirlar"]
        state["iid_map"] = {}
        for s in rapor["satirlar"]:
            vals = []
            for k, *_ in KOLONLAR:
                v = s.get(k)
                if k.endswith("tarih") or k in ("pos_tarih", "gider_tarih", "aktarim_tarih", "muhasebe_tarih"):
                    vals.append(_tarih_str(v))
                elif k in (
                    "brut",
                    "tahmini_komisyon",
                    "kesin_komisyon",
                    "komisyon_fark",
                    "diger_kesinti",
                    "iade_duzeltme",
                    "net_gider",
                    "oran",
                ):
                    vals.append(_para(v))
                else:
                    vals.append("" if v is None else str(v))
            iid = tablo.insert("", "end", values=vals)
            state["iid_map"][iid] = s
        t = rapor["toplam"]
        ozet.configure(
            text=(
                f"{t['adet']} satır  ·  Brüt {_para(t['brut'])}  ·  "
                f"Tahmini {_para(t['tahmini_komisyon'])}  ·  Kesin {_para(t['kesin_komisyon'])}  ·  "
                f"Net gider {_para(t['net_gider'])}  ·  "
                f"Muh. aktarılan {t.get('muhasebe_aktarilan_adet', 0)} / {_para(t.get('muhasebe_aktarilan'))}  ·  "
                f"Muh. bekleyen {t.get('muhasebe_bekleyen_adet', 0)} / {_para(t['muhasebe_bekleyen'])}"
                + (
                    f"  ·  Efektif %{_para(t['efektif_oran'])}"
                    if t.get("efektif_oran") is not None
                    else ""
                )
                + (f"  ·  POS hesap filtresi aktif" if pos_hesap_id_filtre else "")
            )
        )

    def _temizle():
        nonlocal pos_hesap_id_filtre
        pos_hesap_id_filtre = None
        esasi_var.set("Gider tarihi")
        hizli.delete(0, "end")
        hizli.insert(0, _dun().strftime("%d.%m.%Y"))
        bas_e.delete(0, "end")
        bit_e.delete(0, "end")
        ara_e.delete(0, "end")
        gdur_var.set("(Tümü)")
        mdur_var.set("(Tümü)")
        bag_var.set("(Tümü)")
        iptal_var.set(False)
        yenile()

    def _gider_ac():
        s = _secili()
        if not s:
            messagebox.showinfo("Gider", "Satır seçin.", parent=app)
            return
        gid = s.get("gider_fisi_id")
        if not gid:
            messagebox.showinfo("Gider", "Gider fişi bağlantısı yok.", parent=app)
            return
        try:
            from gider_fisi_ui import GiderFisiDuzenleDialog

            GiderFisiDuzenleDialog(app, int(gid))
            yenile()
        except Exception as hata:
            _log.exception("gider aç")
            messagebox.showerror("Gider", str(hata), parent=app)

    def _duzenle():
        _gider_ac()

    def _pos_ac():
        s = _secili()
        if not s or not s.get("pos_valor_id"):
            messagebox.showinfo("POS", "Kaynak POS hareketi yok veya satır seçilmedi.", parent=app)
            return
        try:
            from pos_islemleri_ui import pos_islemleri_sayfasi_goster
            from finans_ui import finans_menusu_goster

            # POS listesini aç; kullanıcı belge no ile bulabilir — doğrudan düzenleme dialogu
            from database.finans_service import FinansService

            belge = FinansService.pos_tahsilat_getir(pos_valor_id=int(s["pos_valor_id"]))
            if belge is None:
                messagebox.showinfo("POS", "POS kaydı bulunamadı.", parent=app)
                return
            pos_islemleri_sayfasi_goster(
                app,
                geri_fn=lambda: pos_komisyon_giderleri_raporu_goster(
                    app, geri_fn=geri_fn, baslangic_filtre=filtre0
                ),
            )
        except Exception as hata:
            _log.exception("pos aç")
            messagebox.showerror("POS", str(hata), parent=app)

    def _muhasebe_ac():
        s = _secili()
        if not s:
            messagebox.showinfo("Muhasebe", "Satır seçin.", parent=app)
            return
        mid = s.get("muhasebe_fis_id")
        if not mid:
            messagebox.showinfo(
                "Muhasebe",
                "Bu satıra bağlı muhasebe fişi yok (aktarım bekliyor).\n"
                f"Gider durum: {s.get('gider_durum') or '—'}\n"
                f"Muhasebe durum: {s.get('muhasebe_durum') or '—'}\n"
                f"Bağlantı: {s.get('baglanti_kontrol')}\n\n"
                "Otomatik muhasebe düzeltmesi yapılmaz; "
                "manuel muhasebeleştirme sonrası Yenile ile güncellenir.",
                parent=app,
            )
            return
        try:
            from genel_muhasebe_ui import FisDialog

            FisDialog(app, fis_id=int(mid), on_save=yenile)
        except Exception as hata:
            _log.exception("muhasebe aç")
            messagebox.showerror("Muhasebe", str(hata), parent=app)

    def _hizmet_ac():
        s = _secili()
        if not s or not s.get("hizmet_id"):
            messagebox.showinfo("Hizmet", "Hizmet kartı bağlantısı yok.", parent=app)
            return
        try:
            from gelir_gider_ui import HizmetKartiDialog

            HizmetKartiDialog(app, hizmet_turu="GIDER", hizmet_id=int(s["hizmet_id"]))
            yenile()
        except Exception as hata:
            _log.exception("hizmet aç")
            messagebox.showerror("Hizmet", str(hata), parent=app)

    def _faturalar_ac():
        s = _secili()
        if not s or not s.get("pos_valor_id"):
            messagebox.showinfo("Fatura", "Kaynak POS yok.", parent=app)
            return
        try:
            from database.finans_service import FinansService

            baglilar = FinansService.pos_bagli_faturalar(int(s["pos_valor_id"]))
            if not baglilar:
                messagebox.showinfo("Fatura", "Bağlı fatura yok.", parent=app)
                return
            if len(baglilar) == 1:
                fid = int(baglilar[0]["fatura_id"] if "fatura_id" in baglilar[0] else baglilar[0].get("id"))
            else:
                from pos_islemleri_ui import _fatura_secim_dialogu

                sec = _fatura_secim_dialogu(app, baglilar)
                if not sec:
                    return
                fid = int(sec.get("fatura_id") or sec.get("id"))
            if hasattr(app, "fatura_ac"):
                app.fatura_ac(fatura_id=fid)
            else:
                messagebox.showinfo("Fatura", f"Fatura id={fid}", parent=app)
        except Exception as hata:
            _log.exception("fatura aç")
            messagebox.showerror("Fatura", str(hata), parent=app)

    def _baglantilar():
        s = _secili()
        if not s:
            messagebox.showinfo("Bağlantı", "Satır seçin.", parent=app)
            return
        msg = (
            f"Gider fiş id: {s.get('gider_fisi_id')}\n"
            f"Gider belge: {s.get('gider_belge_no')}\n"
            f"POS valor id: {s.get('pos_valor_id')}\n"
            f"Kaynak belge: {s.get('belge_no')}\n"
            f"Hizmet: {s.get('hizmet_kod')} — {s.get('hizmet_ad')} (id={s.get('hizmet_id')})\n"
            f"Muhasebe fiş: {s.get('muhasebe_fis_no')} (id={s.get('muhasebe_fis_id')})\n"
            f"Aktarım belge: {s.get('aktarim_belge_no')}\n"
            f"Kontrol: {s.get('baglanti_kontrol')}\n"
            f"Muhasebe durum: {s.get('muhasebe_durum')}\n"
            f"Kesin: {s.get('pos_gider_kesin')}"
        )
        messagebox.showinfo("Bağlantılar", msg, parent=app)

    def _iptal():
        s = _secili()
        if not s or not s.get("gider_fisi_id"):
            messagebox.showinfo("İptal", "Gider satırı seçin.", parent=app)
            return
        if (s.get("gider_durum") or "").upper() == "IPTAL":
            messagebox.showinfo("İptal", "Zaten iptal.", parent=app)
            return
        if s.get("muhasebe_aktarildi") or s.get("muhasebe_fis_id"):
            messagebox.showwarning(
                "İptal",
                "Bu giderin bağlı muhasebe fişi var.\n"
                "Bu ekrandan otomatik muhasebe ters kaydı üretilmez.\n"
                "Önce manuel muhasebe iptali / ters kayıt gerekir.",
                parent=app,
            )
            return
        if not messagebox.askyesno(
            "İptal",
            f"{s.get('gider_belge_no')} iptal edilsin mi?\n"
            "Kaynak POS hareketi silinmez. Muhasebe otomatik düzeltilmez.",
            parent=app,
        ):
            return
        try:
            from database.finans_service import FinansService

            FinansService.gider_fisi_iptal(int(s["gider_fisi_id"]))
            yenile()
        except Exception as hata:
            _log.exception("iptal")
            messagebox.showerror("İptal", str(hata), parent=app)

    def _toplu_kontrol():
        try:
            k = PosKomisyonGiderService.kontrol_raporu(limit=5000)
            messagebox.showinfo(
                "Bağlantı kontrol",
                f"Eksik: {k['eksik_adet']}\n"
                f"Mükerrer: {k['mukerrer_adet']}\n"
                f"Tutarsız: {k['tutarsiz_adet']}\n"
                f"Yanlış kart: {k.get('yanlis_kart_adet', 0)}\n\n"
                "Kontrol veri değiştirmez. Düzeltme için ilgili düğmeleri kullanın.",
                parent=app,
            )
            yenile()
        except Exception as hata:
            messagebox.showerror("Kontrol", str(hata), parent=app)

    def _kart_duzelt():
        if not messagebox.askyesno(
            "Kart bağlantısı",
            "Yanlış/eksik hizmet kartı bağlantıları\n"
            "«Banka Kredi Kartı Komisyon Giderleri» (FMZ-00002) kartına taşınsın mı?\n"
            "Tutarlar değişmez; ikinci gider oluşmaz.",
            parent=app,
        ):
            return
        try:
            dry = PosKomisyonGiderService.kart_baglantisi_duzelt(dry_run=True)
            if dry["degisen_adet"] == 0:
                messagebox.showinfo("Kart", "Düzeltilecek bağlantı yok.", parent=app)
                return
            yaz = PosKomisyonGiderService.kart_baglantisi_duzelt(dry_run=False)
            messagebox.showinfo(
                "Kart",
                f"{yaz['degisen_adet']} gider fişi doğru karta bağlandı.",
                parent=app,
            )
            yenile()
        except Exception as hata:
            messagebox.showerror("Kart", str(hata), parent=app)

    def _excel():
        try:
            from tkinter import filedialog
            import csv

            yol = filedialog.asksaveasfilename(
                parent=app,
                defaultextension=".csv",
                filetypes=[("CSV", "*.csv")],
                initialfile=f"pos_komisyon_giderleri_{date.today().isoformat()}.csv",
            )
            if not yol:
                return
            with open(yol, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow([b for _, b, _ in KOLONLAR])
                for s in state["satirlar"]:
                    row = []
                    for k, *_ in KOLONLAR:
                        v = s.get(k)
                        if isinstance(v, (date, datetime)):
                            row.append(_tarih_str(v))
                        elif isinstance(v, Decimal):
                            row.append(str(v).replace(".", ","))
                        else:
                            row.append("" if v is None else str(v))
                    w.writerow(row)
                w.writerow([])
                w.writerow(["Özet", ozet.cget("text")])
            messagebox.showinfo("Excel", f"Kaydedildi:\n{yol}", parent=app)
        except Exception as hata:
            messagebox.showerror("Excel", str(hata), parent=app)

    def _pdf():
        if not state["satirlar"]:
            messagebox.showinfo("PDF", "Aktarılacak kayıt yok.", parent=app)
            return
        try:
            from tkinter import filedialog
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.pdfgen import canvas
            from reportlab.lib.units import mm

            yol = filedialog.asksaveasfilename(
                parent=app,
                defaultextension=".pdf",
                filetypes=[("PDF", "*.pdf")],
                initialfile=f"pos_komisyon_giderleri_{date.today().isoformat()}.pdf",
            )
            if not yol:
                return
            c = canvas.Canvas(yol, pagesize=landscape(A4))
            w, h = landscape(A4)
            y = h - 15 * mm
            c.setFont("Helvetica-Bold", 11)
            c.drawString(12 * mm, y, "POS Komisyon Giderleri")
            y -= 6 * mm
            c.setFont("Helvetica", 8)
            c.drawString(12 * mm, y, (ozet.cget("text") or "")[:160])
            y -= 8 * mm
            basliklar = ("POS Tar.", "Gider No", "Kart", "Net", "Muh.Durum", "Bağlantı")
            xler = [12, 40, 75, 140, 165, 200]
            for x, b in zip(xler, basliklar):
                c.drawString(x * mm, y, b)
            y -= 5 * mm
            for s in state["satirlar"]:
                if y < 12 * mm:
                    c.showPage()
                    y = h - 15 * mm
                    c.setFont("Helvetica", 8)
                vals = (
                    _tarih_str(s.get("pos_tarih")),
                    str(s.get("gider_belge_no") or "")[:22],
                    str(s.get("hizmet_kod") or "")[:18],
                    _para(s.get("net_gider")),
                    str(s.get("muhasebe_durum") or "")[:12],
                    str(s.get("baglanti_kontrol") or "")[:18],
                )
                for x, v in zip(xler, vals):
                    c.drawString(x * mm, y, v)
                y -= 4.2 * mm
            c.save()
            messagebox.showinfo("PDF", f"Kaydedildi:\n{yol}", parent=app)
        except Exception as hata:
            messagebox.showerror("PDF", str(hata), parent=app)

    def _sag_tik(event):
        iid = tablo.identify_row(event.y)
        if iid:
            tablo.selection_set(iid)
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

    tablo.bind("<Double-1>", lambda _e: _gider_ac())
    tablo.bind("<Button-3>", _sag_tik)
    hizli.bind("<Return>", lambda _e: yenile())
    hizli.bind("<FocusOut>", lambda _e: None)

    yenile()
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(
            lambda: pos_komisyon_giderleri_raporu_goster(
                app, geri_fn=geri_fn, baslangic_filtre=filtre0
            )
        )
