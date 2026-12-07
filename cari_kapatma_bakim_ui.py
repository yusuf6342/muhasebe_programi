"""Servis menüsü: cari kapatma ve valör bakımı. Açılış kayıt yazmaz."""

from __future__ import annotations

import csv
from datetime import date, datetime
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

from database.cari_kapatma_bakim import (
    canli_oku,
    canli_uygula,
    gecmis_liste,
    gecmis_yaz,
    geri_al_son,
    kayit_satiri,
)
from database.session_manager import oturum
from ui_bg import arka_planda


def _tarih(metin: str) -> date:
    return datetime.strptime(metin.strip(), "%d.%m.%Y").date()


def _firma() -> str:
    return str(getattr(oturum, "firma_kodu", None) or getattr(oturum, "firma_adi", None) or "")


def _kullanici() -> str:
    return str(getattr(oturum, "kullanici_adi", None) or "")


def _eksik_rapor(app) -> None:
    try:
        from tools.dnm_d2.d2_cin_eksik_evrak_raporu import raporla

        xlsx, pdf, ozet = raporla()
    except Exception as exc:  # noqa: BLE001
        messagebox.showerror("Rapor", str(exc), parent=app)
        return
    grup = ozet.get("grup") or {}
    messagebox.showinfo(
        "Rapor",
        f"{xlsx}\n{pdf}\n" + ", ".join(f"{k}:{v['adet']}" for k, v in grup.items()),
        parent=app,
    )


def cari_kapatma_bakim_goster(app) -> None:
    app._icerigi_temizle()
    for anahtar, dugme in app.menu_dugmeleri.items():
        dugme.configure(style="SeciliMenu.TButton" if anahtar == "servis" else "Menu.TButton")
    ttk.Label(app.icerik, text="CARİ KAPATMA VE VALÖR BAKIMI", style="Baslik.TLabel").pack(anchor="w")
    ttk.Label(
        app.icerik,
        text=f"Firma: {_firma() or '—'}  ·  Evrak bağı önce, serbest pay FIFO. Kontrol kayıt yazmaz.",
    ).pack(anchor="w", pady=(4, 8))

    filtre = ttk.Frame(app.icerik)
    filtre.pack(fill="x", pady=(0, 6))
    ttk.Label(filtre, text="Kontrol tarihi").pack(side="left")
    tarih_e = ttk.Entry(filtre, width=12)
    tarih_e.insert(0, date.today().strftime("%d.%m.%Y"))
    tarih_e.pack(side="left", padx=6)
    ttk.Label(filtre, text="Cari no (boş=tümü)").pack(side="left")
    cari_e = ttk.Entry(filtre, width=8)
    cari_e.pack(side="left", padx=6)
    ttk.Label(filtre, text="Durum").pack(side="left")
    durum = tk.StringVar(value="Fark")
    ttk.Combobox(filtre, textvariable=durum, values=["Fark", "Düzeltilebilir", "Kaynak bekleyen", "Tümü"], width=16, state="readonly").pack(side="left", padx=6)

    ozet = tk.StringVar(value="Henüz kontrol edilmedi.")
    ttk.Label(app.icerik, textvariable=ozet, justify="left").pack(anchor="w", pady=(0, 6))

    kolon = ("grup", "neden", "kural", "belge", "odeme", "mevcut", "beklenen", "tutar", "durum")
    tablo = ttk.Treeview(app.icerik, columns=kolon, show="headings", selectmode="extended", height=16)
    for k, b, w in (
        ("grup", "Cari / para / yön", 140),
        ("neden", "Fark nedeni", 140),
        ("kural", "Kural", 80),
        ("belge", "Belge", 80),
        ("odeme", "Ödeme", 80),
        ("mevcut", "Mevcut", 140),
        ("beklenen", "Beklenen", 140),
        ("tutar", "Tutar", 90),
        ("durum", "Durum", 120),
    ):
        tablo.heading(k, text=b)
        tablo.column(k, width=w, anchor="w")
    tablo.pack(fill="both", expand=True)
    durum_l = tk.StringVar(value="")
    ttk.Label(app.icerik, textvariable=durum_l).pack(anchor="w", pady=4)

    tut = {"plan": None, "mevcut": [], "dur": False}

    def _satir_goster():
        plan = tut["plan"]
        tablo.delete(*tablo.get_children())
        if plan is None:
            return
        sec = durum.get()
        for f in plan.farklar:
            if sec == "Düzeltilebilir" and not f.duzeltilebilir:
                continue
            if sec == "Kaynak bekleyen" and f.duzeltilebilir:
                continue
            if sec == "Fark" and f.neden == "AVANS":
                continue
            tablo.insert("", "end", iid=f"{f.grup}|{f.odeme_id}|{f.belge_id}|{f.neden}", values=(
                f.grup, f.neden, "Evrak" if f.neden == "EVRAK_ONCELIK" else f.neden,
                f.belge_id or "", f.odeme_id or "", f.mevcut, f.beklenen, f.tutar,
                "Düzeltilebilir" if f.duzeltilebilir else "Kaynak bekliyor",
            ))
        aciklar = []
        for anahtar, v in list(plan.acik.items())[:8]:
            kap = plan.kapanan.get(anahtar)
            aciklar.append(
                f"{anahtar} açık {v.ham} → {v.gun} gün; kapanan {None if kap is None else kap.ham} → {None if kap is None else kap.gun}"
            )
        ozet.set(
            f"Belge {plan.ozet.get('taranan_belge', 0)} · fark {plan.ozet.get('fark', 0)} · "
            f"düzeltilebilir grup {plan.ozet.get('duzeltilebilir_grup', 0)} · "
            f"kaynak bekleyen {plan.ozet.get('kaynak_bekleyen', 0)}\n" + "\n".join(aciklar)
        )

    def kontrol():
        try:
            t = _tarih(tarih_e.get())
        except ValueError:
            messagebox.showwarning("Tarih", "Tarih gg.aa.yyyy olmalı.", parent=app)
            return
        cari = cari_e.get().strip()
        tut["dur"] = False
        durum_l.set("Kontrol ediliyor…")

        def dur():
            return tut["dur"]

        def bitti(sonuc):
            plan, mevcut = sonuc
            tut["plan"] = plan
            tut["mevcut"] = mevcut
            durum_l.set("Kontrol bitti. Kayıt yazılmadı.")
            _satir_goster()

        def hata(exc):
            durum_l.set("Kontrol durdu.")
            messagebox.showerror("Kontrol", str(exc), parent=app)

        arka_planda(
            app,
            lambda: canli_oku(t, int(cari) if cari else None, dur),
            on_ok=bitti,
            on_err=hata,
        )

    def _secili_gruplar():
        gruplar = []
        for iid in tablo.selection():
            grup = iid.split("|", 1)[0]
            if grup not in gruplar:
                gruplar.append(grup)
        return gruplar

    def duzelt():
        plan = tut["plan"]
        if plan is None:
            messagebox.showinfo("Bakım", "Önce Kontrol Et.", parent=app)
            return
        gruplar = _secili_gruplar()
        if not gruplar:
            messagebox.showinfo("Bakım", "Düzeltilecek grubu seçin. Belirsiz satır uygulanmaz.", parent=app)
            return
        if not messagebox.askyesno(
            "Kapatma",
            "Seçilen grupların beklenen payı uygulanacak ve valör kaydı yazılacak.\n"
            "Kasa, banka ve fatura tutarı değişmez.",
            parent=app,
        ):
            return
        try:
            sonuc = canli_uygula(plan, gruplar, tut["mevcut"], _kullanici(), _firma())
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Uygulanamadı", str(exc), parent=app)
            return
        if sonuc.get("catisma"):
            messagebox.showwarning("Çatışma", "Veri değişmiş veya grup yarım. Yeniden kontrol edin.", parent=app)
            return
        messagebox.showinfo("Bakım", f"Uygulanan grup: {', '.join(sonuc.get('uygulandi') or [])}", parent=app)
        kontrol()

    def yalniz_valor():
        plan = tut["plan"]
        if plan is None:
            messagebox.showinfo("Bakım", "Önce Kontrol Et.", parent=app)
            return
        for anahtar in list(plan.acik)[:50]:
            gecmis_yaz(kayit_satiri(
                kullanici=_kullanici(), firma=_firma(), plan=plan, eylem="VALOR", grup=anahtar,
                onceki=None, yeni=None,
            ))
        messagebox.showinfo("Valör", "Kapatma değişmedi. Hesap geçmişe yazıldı.", parent=app)

    def gecmis():
        try:
            satirlar = gecmis_liste()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Geçmiş", str(exc), parent=app)
            return
        win = tk.Toplevel(app)
        win.title("İşlem geçmişi")
        win.geometry("760x360")
        agac = ttk.Treeview(win, columns=("z", "e", "g", "a", "k"), show="headings")
        for k, b in (("z", "Zaman"), ("e", "Eylem"), ("g", "Grup"), ("a", "Açık gün"), ("k", "Kapanan gün")):
            agac.heading(k, text=b)
        agac.pack(fill="both", expand=True)
        for s in satirlar:
            agac.insert("", "end", values=(s.get("zaman"), s.get("eylem"), s.get("grup"), s.get("son_acik"), s.get("son_kapanan")))

    def disa():
        plan = tut["plan"]
        if plan is None:
            return
        yol = filedialog.asksaveasfilename(parent=app, defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not yol:
            return
        with open(yol, "w", newline="", encoding="utf-8-sig") as f:
            yaz = csv.writer(f)
            yaz.writerow(["grup", "neden", "belge", "odeme", "mevcut", "beklenen", "tutar", "duzeltilebilir"])
            for fr in plan.farklar:
                yaz.writerow([fr.grup, fr.neden, fr.belge_id, fr.odeme_id, fr.mevcut, fr.beklenen, fr.tutar, fr.duzeltilebilir])
        durum_l.set(yol)

    def durdur():
        tut["dur"] = True
        durum_l.set("Durdurma istendi. Süregelen cari bitince durur.")

    dugme = ttk.Frame(app.icerik)
    dugme.pack(fill="x", pady=6)
    for metin, cmd in (
        ("Kontrol Et", kontrol),
        ("Durdur", durdur),
        ("Seçilenleri Düzelt ve Valörleri Hesapla", duzelt),
        ("Yalnız Valörleri Yeniden Hesapla", yalniz_valor),
        ("İşlem Geçmişi", gecmis),
        ("Geri Al", lambda: messagebox.showinfo("Geri Al", geri_al_son(_kullanici(), _firma()), parent=app)),
        ("CİN'de Bulunamayan Evrak ve Ödemeler", lambda: _eksik_rapor(app)),
        ("Sonuçları Dışa Aktar", disa),
    ):
        ttk.Button(dugme, text=metin, command=cmd).pack(side="left", padx=(0, 6))
    durum.trace_add("write", lambda *_: _satir_goster())
