"""Masaüstünde yönetici için mobil servis tanılama penceresi."""
from __future__ import annotations

import json
import os
import ssl
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from urllib.parse import urlsplit
from urllib.request import urlopen


def ayar_yollari():
    kok = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "CinMuhasebe"
    return kok / "MobilServis" / "ayar.json", kok / "mobil_baglanti.json"


def kontrol(adres: str, ca: str | None = None) -> dict:
    u = urlsplit(adres)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("HTTPS adresi gerekli.")
    ctx = ssl.create_default_context()
    if ca and Path(ca).is_file():
        ctx.load_verify_locations(cafile=ca)
    with urlopen(adres.rstrip("/") + "/api/v1/saglik", context=ctx, timeout=8) as r:
        return json.loads(r.read().decode("utf-8"))


def goster(app):
    win = tk.Toplevel(app)
    win.title("Mobil bağlantı durumu")
    win.geometry("560x300")
    servis, terminal = ayar_yollari()
    veri = {}
    for p in (servis, terminal):
        try:
            if p.is_file():
                veri = json.loads(p.read_text(encoding="utf-8-sig"))
                break
        except (OSError, ValueError):
            pass
    ca = None
    if veri.get("durum_klasoru"):
        aday = Path(veri["durum_klasoru"]) / "tls" / "ca.pem"
        if aday.is_file():
            ca = str(aday)
    ca = veri.get("ca") or ca

    f = ttk.Frame(win, padding=14)
    f.pack(fill="both", expand=True)
    ttk.Label(f, text="Mobil API HTTPS adresi").pack(anchor="w")
    adres = tk.StringVar(value=veri.get("genel_adres") or "")
    ttk.Entry(f, textvariable=adres).pack(fill="x", pady=(2, 8))
    sonuc = tk.StringVar(value="Mobil servis adresi girilmedi." if not adres.get() else "Kontrol ediliyor…")
    ttk.Label(f, textvariable=sonuc, justify="left", wraplength=520).pack(anchor="w", fill="x", pady=8)

    def yenile():
        a = adres.get().strip()
        if not a:
            sonuc.set("Bu bilgisayarda mobil servis yapılandırılmamış.")
            return
        sonuc.set("Kontrol ediliyor…")

        def is_():
            try:
                r = kontrol(a, ca)
                h = r.get("son_hata")
                metin = (
                    f"API: çalışıyor\nVeritabanı: {'erişilebilir' if r.get('veritabani') else 'erişilemiyor'}\n"
                    f"Sürüm: {r.get('surum')}\nBakım: {'evet' if r.get('bakim') else 'hayır'}\n"
                    f"Son hata: {h.get('zaman')} — {h.get('tur')}" if h else
                    f"API: çalışıyor\nVeritabanı: {'erişilebilir' if r.get('veritabani') else 'erişilemiyor'}\n"
                    f"Sürüm: {r.get('surum')}\nBakım: {'evet' if r.get('bakim') else 'hayır'}\nSon hata: yok"
                )
            except Exception as e:
                metin = f"Mobil servise erişilemiyor ({type(e).__name__})."
            try:
                win.after(0, lambda: sonuc.set(metin) if win.winfo_exists() else None)
            except (RuntimeError, tk.TclError):
                pass

        threading.Thread(target=is_, daemon=True).start()

    def kaydet():
        a = adres.get().strip()
        u = urlsplit(a)
        if u.scheme != "https" or not u.hostname or u.username or u.password:
            sonuc.set("Geçerli bir HTTPS adresi girin.")
            return
        terminal.parent.mkdir(parents=True, exist_ok=True)
        terminal.write_text(json.dumps({"genel_adres": a}, ensure_ascii=False), encoding="utf-8")
        yenile()

    b = ttk.Frame(f)
    b.pack(anchor="w", pady=8)
    ttk.Button(b, text="Kontrol et", command=yenile).pack(side="left", padx=(0, 6))
    ttk.Button(b, text="Bu terminal için kaydet", command=kaydet).pack(side="left")
    if adres.get():
        yenile()
