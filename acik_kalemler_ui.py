"""Cari kart "Açık Kalemler" görünümü — Açık Borçlar raporu ile aynı kaynak (salt okunur)."""

from __future__ import annotations

import tkinter as tk
from decimal import Decimal
from tkinter import messagebox, ttk

from database.kapatma_izleme_service import acik_kalemler_listesi, tutarsizlik_raporu
from kapatma_detay_ui import _para, _tarih, kapatma_detayi_ac


class CariAcikKalemlerDialog(tk.Toplevel):
    KOLONLAR = (
        ("tur", "Evrak Türü", 150, "w"),
        ("no", "Evrak No", 120, "w"),
        ("tarih", "Evrak Tarihi", 85, "center"),
        ("vade", "Vade", 85, "center"),
        ("gecikme", "Gecikme (gün)", 90, "e"),
        ("ilk", "Asıl Tutar", 105, "e"),
        ("kapanan", "Kapatılan", 105, "e"),
        ("kalan", "Kalan", 105, "e"),
        ("durum", "Ödeme Durumu", 105, "center"),
        ("pb", "Döviz", 50, "center"),
    )

    def __init__(self, parent, cari_id: int, cari_adi: str = ""):
        super().__init__(parent)
        self.cari_id = int(cari_id)
        self.title(f"Açık Kalemler — {cari_adi}")
        self.transient(parent)
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        self.geometry("1020x480")
        self.minsize(640, 320)
        self._satirlar: dict[str, dict] = {}

        ust = ttk.Frame(self, padding=(10, 8))
        ust.pack(fill="x")
        self.vadesi_gecen = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            ust, text="Yalnız vadesi geçenler", variable=self.vadesi_gecen, command=self.yenile
        ).pack(side="left")
        ttk.Button(ust, text="Yenile", command=self.yenile).pack(side="left", padx=6)
        ttk.Button(ust, text="Tutarlılık Kontrolü", command=self.tutarlilik).pack(side="left")
        self.ozet_lbl = ttk.Label(ust, text="", font=("Segoe UI", 10, "bold"))
        self.ozet_lbl.pack(side="right")

        orta = ttk.Frame(self, padding=(10, 0))
        orta.pack(fill="both", expand=True)
        self.tablo = ttk.Treeview(
            orta, columns=[k for k, *_ in self.KOLONLAR], show="headings", selectmode="browse"
        )
        for kolon, baslik, genislik, hiza in self.KOLONLAR:
            self.tablo.heading(kolon, text=baslik, anchor=hiza)
            self.tablo.column(kolon, width=genislik, minwidth=50, anchor=hiza, stretch=(hiza == "w"))
        dikey = ttk.Scrollbar(orta, orient="vertical", command=self.tablo.yview)
        self.tablo.configure(yscrollcommand=dikey.set)
        self.tablo.pack(side="left", fill="both", expand=True)
        dikey.pack(side="right", fill="y")
        self.tablo.tag_configure("gecikmis", foreground="#C62828")
        self.tablo.tag_configure("avans", foreground="#2E7D32")
        self.tablo.bind("<Double-1>", lambda _e: self.detay())

        alt = ttk.Frame(self, padding=(10, 8))
        alt.pack(fill="x")
        ttk.Label(
            alt,
            text="Cari bakiye ile evrak bazlı açık tutar ayrıdır; burada yalnız açık evrak kalemleri listelenir.",
            foreground="#666666",
        ).pack(side="left")
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        ttk.Button(alt, text="Kapatma Detayı", command=self.detay).pack(side="right", padx=6)
        ttk.Button(alt, text="Fatura ile Kapat", command=self.mahsup).pack(side="right", padx=6)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.yenile()

    def yenile(self):
        from database.acik_kalem_service import odeme_durumu

        self.tablo.delete(*self.tablo.get_children())
        self._satirlar.clear()
        try:
            satirlar = acik_kalemler_listesi(self.cari_id, sadece_vadesi_gecen=self.vadesi_gecen.get())
        except Exception as hata:
            messagebox.showerror("Açık Kalemler", str(hata), parent=self)
            return
        acik = Decimal("0")
        avans = Decimal("0")
        gecikmis = Decimal("0")
        for i, s in enumerate(satirlar):
            iid = str(i)
            self._satirlar[iid] = s
            if s["acik"] < 0:
                etiket = "avans"
                avans += -s["acik"]
            else:
                acik += s["acik"]
                etiket = "gecikmis" if s["gecikme_gunu"] > 0 else ""
                if s["gecikme_gunu"] > 0:
                    gecikmis += s["acik"]
            self.tablo.insert(
                "",
                "end",
                iid=iid,
                tags=(etiket,) if etiket else (),
                values=(
                    s["evrak_turu"],
                    s["evrak_no"],
                    _tarih(s["evrak_tarihi"]),
                    _tarih(s["vade"]),
                    s["gecikme_gunu"] or "",
                    _para(s["orijinal"]) if s["orijinal"] > 0 else "",
                    _para(s["kapanan"]) if s["orijinal"] > 0 else "",
                    _para(s["acik"]),
                    odeme_durumu(s["orijinal"], s["kapanan"]) if s["orijinal"] > 0 else "Avans",
                    s["para_birimi"],
                ),
            )
        self.ozet_lbl.configure(
            text=f"Açık: {_para(acik)}   Vadesi geçen: {_para(gecikmis)}   Avans: {_para(avans)}"
        )

    def detay(self):
        secim = self.tablo.selection()
        if not secim:
            messagebox.showinfo("Kapatma Detayı", "Bir satır seçin.", parent=self)
            return
        s = self._satirlar.get(secim[0]) or {}
        kapatma_detayi_ac(self, s.get("evrak_no") or "", self.cari_id)
        self.yenile()

    def mahsup(self):
        """Seçili açık kalemden ortak fatura mahsup ekranını açar."""
        from fatura_mahsup_ui import fatura_mahsup_ac

        secim = self.tablo.selection()
        if not secim:
            messagebox.showinfo("Fatura ile Kapat", "Bir açık belge seçin.", parent=self)
            return
        s = self._satirlar.get(secim[0]) or {}
        belge_no = (s.get("evrak_no") or "").strip()
        if not belge_no:
            messagebox.showinfo("Fatura ile Kapat", "Seçili satırın belge numarası yok.", parent=self)
            return
        acik = Decimal(str(s.get("acik") or 0))
        # Negatif açık = alacak/avans; pozitif = borç
        if acik < 0:
            belge_turu = "SATIS_IADE"
        else:
            belge_turu = "SATIS"
        # Tür etiketinden daha iyi kod
        tur = (s.get("tur") or s.get("evrak_turu") or "").upper()
        if "ALIŞ" in tur or "ALIS" in tur:
            belge_turu = "ALIS_IADE" if acik < 0 else "ALIS"
        elif "HİZMET" in tur or "HIZMET" in tur or "GİDER" in tur or "GELİR" in tur:
            if acik < 0:
                belge_turu = "HIZMET_GELIR_IADE" if "GELİR" in tur or "GELIR" in tur else "HIZMET_GIDER_IADE"
            else:
                belge_turu = "HIZMET_GELIR" if "GELİR" in tur or "GELIR" in tur else "HIZMET_GIDER"
        elif "İADE" in tur or "IADE" in tur:
            belge_turu = "SATIS_IADE" if acik < 0 else "SATIS"

        fatura_mahsup_ac(
            self,
            cari_id=self.cari_id,
            belge_no=belge_no,
            belge_turu=belge_turu,
            para_birimi=s.get("para_birimi") or "TRY",
            yenile_callback=self.yenile,
        )

    def tutarlilik(self):
        try:
            sorunlar = tutarsizlik_raporu(self.cari_id)
        except Exception as hata:
            messagebox.showerror("Tutarlılık", str(hata), parent=self)
            return
        if not sorunlar:
            messagebox.showinfo(
                "Tutarlılık",
                "Bakiye ile açık kalemler uyumlu; kapatma payları + kalan = evrak tutarı.",
                parent=self,
            )
            return
        satirlar = []
        onarilabilir = False
        for s in sorunlar[:40]:
            tur = s.get("tur") or "KALEM_PAY"
            bel = s.get("belge_no") or "—"
            tutar = _para(s.get("fark") or s.get("kalan") or 0)
            if tur == "KALEM_PAY":
                satirlar.append(
                    f"{bel}: pay {_para(s['aktif_pay'])} + kalan {_para(s['kalan'])} "
                    f"≠ tutar {_para(s['esas'])}"
                )
            elif tur == "TAHSIS_EKSIK":
                onarilabilir = True
                satirlar.append(
                    f"{bel}: mahsup edilmemiş {_para(s.get('kalan') or 0)} "
                    f"— {s.get('aciklama') or tur}"
                )
            elif tur == "KALEMSIZ_BORC":
                onarilabilir = True
                satirlar.append(
                    f"{bel}: açık kalemsiz {_para(s.get('kalan') or 0)} "
                    f"— {s.get('aciklama') or tur}"
                )
            else:
                satirlar.append(f"{bel}: {s.get('aciklama') or tur} ({tutar})")
        metin = (
            f"{len(sorunlar)} tutarsızlık (belge + tutar):\n\n" + "\n".join(satirlar)
        )
        if onarilabilir:
            if messagebox.askyesno(
                "Tutarlılık Kontrolü",
                metin
                + "\n\nEksik mahsup / kalemsiz borç belgelerini açık kaleme bağlamak ister misiniz?",
                parent=self,
            ):
                self._tahsis_onar()
            return
        messagebox.showwarning("Tutarlılık Kontrolü", metin, parent=self)

    def _tahsis_onar(self):
        from database.acik_kalem_service import AcikKalemService
        from database.database import get_session

        try:
            with get_session() as session:
                sonuc = AcikKalemService.eksik_tahsisleri_onar(
                    session, self.cari_id, dry_run=False
                )
                session.commit()
        except Exception as hata:
            messagebox.showerror("Tutarlılık", str(hata), parent=self)
            return
        sonra = sonuc.get("sonra") or {}
        adet = len(sonuc.get("uygulanan") or [])
        messagebox.showinfo(
            "Tutarlılık",
            f"{adet} belge işlendi.\n"
            f"Önce fark: {_para(sonuc.get('once', {}).get('fark') or 0)}\n"
            f"Sonra fark: {_para(sonra.get('fark') or 0)}"
            + ("\nUyumlu." if sonra.get("uyumlu") else "\nKalan fark için belge listesine bakın."),
            parent=self,
        )
        self.yenile()
