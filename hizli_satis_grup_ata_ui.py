"""Hızlı Satış — mevcut stok kartını gerçek stok grubuna taşır. Sepete yazmaz."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from database.stok_grup_service import StokGrupService
from database.stok_service import StokService


class HizliSatisGrupAtaDialog(tk.Toplevel):
    def __init__(self, parent, *, stoklar: list[dict] | None = None, hedef_kod: str | None = None):
        super().__init__(parent)
        self.title("Gruba ürün ata")
        self.geometry("720x520")
        self.transient(parent)
        self.grab_set()
        self.sonuc = None
        self._hedef: dict | None = None
        self._gruplar = [g for g in StokGrupService.hizli_agac_dugumleri() if g.get("secilebilir")]
        self._secili: dict[int, dict] = {}
        for s in stoklar or []:
            if s.get("stok_id"):
                self._secili[int(s["stok_id"])] = s

        ust = ttk.Frame(self)
        ust.pack(fill="x", padx=8, pady=8)
        ttk.Label(ust, text="Hedef grup").pack(side="left")
        self.hedef_var = tk.StringVar()
        self.hedef_kutu = ttk.Combobox(ust, textvariable=self.hedef_var, width=48)
        self.hedef_kutu.pack(side="left", padx=6)
        self.hedef_kutu.bind("<<ComboboxSelected>>", lambda _e: self._hedef_uygula())
        self.hedef_kutu.bind("<KeyRelease>", lambda _e: self._hedef_listele())
        self._hedef_listele()
        if hedef_kod and str(hedef_kod).startswith("SG:"):
            gid = int(str(hedef_kod).split(":", 1)[1])
            for g in self._gruplar:
                if int(g["id"]) == gid:
                    self.hedef_var.set(g["yol"])
                    self._hedef = g
                    break

        ara = ttk.Frame(self)
        ara.pack(fill="x", padx=8)
        ttk.Label(ara, text="Ürün ara").pack(side="left")
        self.ara_var = tk.StringVar()
        ent = ttk.Entry(ara, textvariable=self.ara_var, width=36)
        ent.pack(side="left", padx=6)
        ent.bind("<Return>", lambda _e: self._ara())
        ttk.Button(ara, text="Bul", command=self._ara).pack(side="left")

        self.liste = ttk.Treeview(
            self,
            columns=("kod", "ad", "grup", "durum"),
            show="headings",
            selectmode="extended",
        )
        for k, t, w in (
            ("kod", "Kod / barkod", 140),
            ("ad", "Ürün", 220),
            ("grup", "Mevcut grup", 220),
            ("durum", "Durum", 100),
        ):
            self.liste.heading(k, text=t)
            self.liste.column(k, width=w)
        self.liste.pack(fill="both", expand=True, padx=8, pady=8)
        self._satir: dict[str, dict] = {}

        self.ozet = ttk.Label(self, text="Ürün seçin ve hedef grubu doğrulayın.")
        self.ozet.pack(anchor="w", padx=8)
        alt = ttk.Frame(self)
        alt.pack(fill="x", padx=8, pady=8)
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right")
        ttk.Button(alt, text="Gruba Ata", command=self._kaydet).pack(side="right", padx=6)
        if self._secili:
            self._seciliyi_goster()
        self._ozet_yaz()

    def _hedef_listele(self) -> None:
        metin = (self.hedef_var.get() or "").casefold()
        yollar = [g["yol"] for g in self._gruplar if not metin or metin in g["yol"].casefold() or metin in (g["kod"] or "").casefold()]
        self.hedef_kutu["values"] = yollar[:80]

    def _hedef_uygula(self) -> None:
        yol = self.hedef_var.get()
        self._hedef = next((g for g in self._gruplar if g["yol"] == yol), None)
        self._durumlari_yaz()
        self._ozet_yaz()

    def _ara(self) -> None:
        sonuc = StokService.hizli_satis_urun_ara(self.ara_var.get(), limit=80)
        self.liste.delete(*self.liste.get_children())
        self._satir.clear()
        for u in sonuc.get("urunler") or []:
            self._satir_ekle(u)
        self._durumlari_yaz()

    def _seciliyi_goster(self) -> None:
        self.liste.delete(*self.liste.get_children())
        self._satir.clear()
        for u in self._secili.values():
            self._satir_ekle(u)
        self._durumlari_yaz()

    def _satir_ekle(self, u: dict) -> None:
        sid = int(u["stok_id"])
        iid = f"s{sid}"
        self._satir[iid] = u
        self._secili[sid] = u
        self.liste.insert(
            "",
            "end",
            iid=iid,
            values=(
                u.get("barkod") or u.get("stok_kodu") or "",
                u.get("stok_adi") or "",
                u.get("rapor_grubu") or "—",
                "",
            ),
        )
        self.liste.selection_add(iid)

    def _durumlari_yaz(self) -> None:
        hedef = self._hedef
        for iid, u in self._satir.items():
            vals = list(self.liste.item(iid, "values"))
            if hedef and self._ayni_grup(u, hedef):
                vals[3] = "Zaten bu grupta"
            elif (u.get("rapor_grubu") or "").strip():
                vals[3] = "Taşınacak"
            else:
                vals[3] = "Atanacak"
            self.liste.item(iid, values=vals)

    @staticmethod
    def _ayni_grup(u: dict, hedef: dict) -> bool:
        seviye = int(hedef.get("seviye") or 0)
        if seviye == 3:
            return int(u.get("alt_grup_id") or 0) == int(hedef["id"])
        if seviye == 2:
            return int(u.get("tali_grup_id") or 0) == int(hedef["id"]) and not u.get("alt_grup_id")
        return int(u.get("ana_grup_id") or 0) == int(hedef["id"]) and not u.get("tali_grup_id")

    def _secilen_urunler(self) -> list[dict]:
        sec = self.liste.selection()
        if sec:
            return [self._satir[i] for i in sec if i in self._satir]
        return list(self._satir.values())

    def _ozet_yaz(self) -> None:
        urunler = self._secilen_urunler()
        hedef = self._hedef["yol"] if self._hedef else "seçilmedi"
        tasinacak = 0
        if self._hedef:
            tasinacak = sum(1 for u in urunler if (u.get("rapor_grubu") or "").strip() and not self._ayni_grup(u, self._hedef))
        self.ozet.configure(
            text=f"{len(urunler)} ürün · hedef: {hedef} · başka gruptan taşınacak: {tasinacak}"
        )

    def _kaydet(self) -> None:
        if not self._hedef or not self._hedef.get("secilebilir", True):
            messagebox.showwarning("Hedef", "Aktif bir stok grubu seçin. Sık Satılanlar hedef olamaz.", parent=self)
            return
        urunler = self._secilen_urunler()
        if not urunler:
            messagebox.showwarning("Ürün", "Atanacak ürün seçin.", parent=self)
            return
        self._ozet_yaz()
        beklenen = {
            int(u["stok_id"]): (u.get("ana_grup_id"), u.get("tali_grup_id"), u.get("alt_grup_id"))
            for u in urunler
        }
        try:
            sonuc = StokGrupService.hedefe_tasi(
                list(beklenen),
                int(self._hedef["id"]),
                beklenen=beklenen,
            )
        except (ValueError, PermissionError) as exc:
            messagebox.showerror("Atama", str(exc), parent=self)
            return
        self.sonuc = sonuc
        messagebox.showinfo(
            "Atama",
            (
                f"{sonuc['atanan']} kart «{sonuc['yol']}» grubuna yazıldı.\n"
                f"Başka gruptan taşınan: {sonuc['tasinan']}. "
                f"Zaten bu grupta: {sonuc['zaten']}. "
                f"Atlanan: {len(sonuc['atlanan'])}."
            ),
            parent=self,
        )
        self.destroy()
