"""Banka hareket / hesap listeleri için ortak araçlar.

* ``excel_e_gonder``            — gerçek .xlsx (boş sonuçta bile başlıklar yazılır)
* ``hesap_ekstresi_dialog``     — mevduat / KMH / kredi kartı hesap ekstresi (Önizle + Excel)
* ``hareket_tablosuna_filtre_bagla`` — liste_filtre_ui operatörlü kolon filtresi sarmalayıcı
* ``hareket_arac_cubugu_ekle``  — «Excel'e Gönder / Hesap Ekstresi Oluştur / Filtreleri Temizle»

Hiçbir fonksiyon mali evrak, hareket veya cari kaydı üretmez; PDF / yazdırma
şablonlarına dokunmaz (kredi kartı için mevcut ``kk_ekstre_rapor_service`` yalnızca okunur).
"""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Iterable, Mapping, Sequence

from liste_filtre_ui import (
    TIP_METIN,
    TIP_SAYI,
    TIP_TARIH,
    filtre_ozet_aciklama,
    sayi_oku_tr,
    satir_kolon_filtre_uygun,
    tarih_oku,
    tarih_oku_tr,
    treeview_filtre_bagla,
)

TARIH_FORMAT = "DD.MM.YYYY"
TUTAR_FORMAT = "#,##0.00"


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

def _sutun_coz(sutun) -> tuple[str, str]:
    """'Başlık' | ('Başlık', 'tip') | {'baslik':..,'tip':..} → (baslik, tip)."""
    if isinstance(sutun, Mapping):
        return str(sutun.get("baslik", "")), str(sutun.get("tip") or TIP_METIN)
    if isinstance(sutun, (tuple, list)):
        baslik = str(sutun[0])
        tip = str(sutun[1]) if len(sutun) > 1 and sutun[1] else TIP_METIN
        return baslik, tip
    return str(sutun), TIP_METIN


def hucre_degeri(deger, tip: str):
    """Excel hücre değeri: sayı → float (0 korunur), tarih → date, boş → None.

    Sayı/tarih kolonunda çözülemeyen dolu metin (ör. «Uygulanmaz») bilgi kaybı olmasın diye
    metin olarak korunur; «—» ve boş hücre boş bırakılır.
    """
    if deger is None:
        return None
    bos = str(deger).strip() in ("", "—", "–")
    if tip == TIP_SAYI:
        d = sayi_oku_tr(deger)
        if d is not None:
            return float(d)
        return None if bos else str(deger)
    if tip == TIP_TARIH:
        if isinstance(deger, datetime):
            return deger.date()
        if isinstance(deger, date):
            return deger
        t = tarih_oku_tr(deger)
        if t is not None:
            return t
        return None if bos else str(deger)
    if isinstance(deger, Decimal):
        return float(deger)
    if isinstance(deger, (datetime, date)):
        return deger.date() if isinstance(deger, datetime) else deger
    return str(deger)


def excel_yaz(
    yol: str | Path,
    baslik: str,
    meta_satirlari: Iterable | None,
    sutunlar: Sequence,
    satirlar: Iterable[Sequence],
) -> Path:
    """Gerçek xlsx yazar. Satır yoksa yalnızca üst bilgi + sütun başlıkları yazılır."""
    from openpyxl import Workbook
    from openpyxl.styles import Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    yol = Path(yol)
    kolonlar = [_sutun_coz(s) for s in sutunlar]
    kenar = Border(
        left=Side(style="thin", color="C6CCD3"),
        right=Side(style="thin", color="C6CCD3"),
        top=Side(style="thin", color="C6CCD3"),
        bottom=Side(style="thin", color="C6CCD3"),
    )
    wb = Workbook()
    ws = wb.active
    ws.title = (baslik or "Liste")[:31].replace("/", "-").replace("\\", "-").replace(
        "*", "").replace("?", "").replace("[", "(").replace("]", ")").replace(":", "-") or "Liste"
    ws.append([baslik])
    ws["A1"].font = Font(bold=True, size=14)

    for m in meta_satirlari or ():
        if isinstance(m, (tuple, list)) and len(m) >= 2:
            ws.append([m[0], m[1]])
            c = ws.cell(row=ws.max_row, column=2)
            if isinstance(m[1], datetime):
                c.number_format = "DD.MM.YYYY HH:MM"
            elif isinstance(m[1], date):
                c.number_format = TARIH_FORMAT
            elif isinstance(m[1], (int, float, Decimal)) and not isinstance(m[1], bool):
                c.number_format = TUTAR_FORMAT
            ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        elif isinstance(m, (tuple, list)) and len(m) == 1:
            ws.append([m[0]])
        else:
            ws.append([str(m)])
    ws.append([])

    ws.append([b for b, _t in kolonlar])
    baslik_satiri = ws.max_row
    dolgu = PatternFill("solid", fgColor="DDE6F2")
    for col in range(1, len(kolonlar) + 1):
        c = ws.cell(row=baslik_satiri, column=col)
        c.font = Font(bold=True)
        c.fill = dolgu

    for satir in satirlar:
        hucreler = []
        for i, (_b, tip) in enumerate(kolonlar):
            ham = satir[i] if i < len(satir) else None
            hucreler.append(hucre_degeri(ham, tip))
        ws.append(hucreler)
        r = ws.max_row
        for i, (_b, tip) in enumerate(kolonlar, start=1):
            h = ws.cell(row=r, column=i)
            if tip == TIP_TARIH:
                h.number_format = TARIH_FORMAT
            elif tip == TIP_SAYI:
                h.number_format = TUTAR_FORMAT
            elif tip == TIP_METIN:
                h.number_format = "@"

    # Kenarlıkları en sonda uygula (fill/font sonrası kaybolmasın)
    if kolonlar:
        for r in range(baslik_satiri, ws.max_row + 1):
            for col in range(1, len(kolonlar) + 1):
                ws.cell(row=r, column=col).border = kenar
        ws.freeze_panes = ws.cell(row=baslik_satiri + 1, column=1)
        for i in range(1, len(kolonlar) + 1):
            ws.column_dimensions[get_column_letter(i)].width = 18
        ws.column_dimensions["A"].width = max(ws.column_dimensions["A"].width or 0, 22)
    yol.parent.mkdir(parents=True, exist_ok=True)
    wb.save(yol)
    return yol


def _guvenli_dosya_adi(metin: str) -> str:
    g = "".join(c if c.isalnum() or c in "-_" else "_" for c in (metin or "liste"))
    return g.strip("_") or "liste"


def excel_e_gonder(
    parent,
    baslik: str,
    meta_satirlari: Iterable | None,
    sutunlar: Sequence,
    satirlar: Iterable[Sequence],
    *,
    dosya_adi: str | None = None,
    yol: str | Path | None = None,
    sessiz: bool = False,
) -> Path | None:
    """Kaydet penceresi → gerçek xlsx. ``yol`` verilirse pencere açılmaz (test / otomasyon).

    Satır listesi boş olsa bile başlıklar yazılır. İptalde ``None``.
    """
    satirlar = list(satirlar)
    if yol is None:
        oneri = dosya_adi or f"{_guvenli_dosya_adi(baslik)}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        yol = filedialog.asksaveasfilename(
            parent=parent,
            title="Excel'e Gönder",
            defaultextension=".xlsx",
            initialfile=f"{oneri}.xlsx",
            filetypes=[("Excel", "*.xlsx")],
        )
        if not yol:
            return None
    try:
        sonuc = excel_yaz(yol, baslik, meta_satirlari, sutunlar, satirlar)
    except PermissionError:
        if not sessiz:
            messagebox.showerror(
                "Excel", "Dosya açık olabilir; kapatıp tekrar deneyin.", parent=parent
            )
        return None
    except Exception as hata:  # noqa: BLE001
        if not sessiz:
            messagebox.showerror("Excel", f"Excel yazılamadı:\n{hata}", parent=parent)
        return None
    if not sessiz:
        messagebox.showinfo(
            "Excel", f"Kaydedildi ({len(satirlar)} satır):\n{sonuc}", parent=parent
        )
    return sonuc


# ---------------------------------------------------------------------------
# Kolon filtresi sarmalayıcı
# ---------------------------------------------------------------------------

def _satir_degerleri(satir) -> Sequence:
    if isinstance(satir, Mapping):
        return satir.get("values") or ()
    return satir


def _ham_sirala_anahtar(deger, tip: str):
    """Boşlar sonda; tipine göre karşılaştırılabilir anahtar."""
    bos = deger is None or (isinstance(deger, str) and str(deger).strip() in ("", "—", "–"))
    if tip == TIP_TARIH:
        if bos:
            return (1, date.max)
        if isinstance(deger, datetime):
            return (0, deger.date())
        if isinstance(deger, date):
            return (0, deger)
        t = tarih_oku_tr(deger)
        return (0, t) if t else (1, date.max)
    if tip == TIP_SAYI:
        if bos:
            return (1, Decimal("Infinity"))
        d = sayi_oku_tr(deger)
        return (0, d) if d is not None else (1, Decimal("Infinity"))
    metin = "" if bos else str(deger)
    return (1 if bos else 0, metin.casefold())


def hareket_tablosuna_filtre_bagla(
    dialog_or_frame,
    tablo: ttk.Treeview,
    basliklar: Mapping[str, str],
    ham_satirlar_getter: Callable[[], Sequence],
    yenile_cb: Callable[[], None],
    *,
    kolon_tipleri: Mapping[str, str] | None = None,
    haric_kolonlar: Sequence[str] | None = None,
    varsayilan_siralama: tuple[str, bool] | None = None,
    zaman_kolonlari: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Treeview: sol tık sıralama, sağ tık operatörlü kolon filtresi.

    ``ham_satirlar_getter``: tüm (filtrelenmemiş) satırlar; her satır ``values`` dizisi
    veya ``{"values": (...), "raw": (...), "iid": ...}`` sözlüğü. Filtre/sıralama
    değişince ``yenile_cb`` çağrılır; ekran ``ctrl["filtrele"](ham)`` kullanır.
    """
    kolonlar = list(tablo["columns"])
    tip_map = dict(kolon_tipleri or {})
    filtre: dict[str, Any] = {}
    siralama: dict[str, Any] = {
        "kolon": varsayilan_siralama[0] if varsayilan_siralama else None,
        "azalan": bool(varsayilan_siralama[1]) if varsayilan_siralama else False,
    }
    try:
        ust_pencere = dialog_or_frame.winfo_toplevel()
    except tk.TclError:
        ust_pencere = dialog_or_frame

    def _siralama_tup() -> tuple[str, bool] | None:
        if not siralama.get("kolon"):
            return None
        return (str(siralama["kolon"]), bool(siralama["azalan"]))

    def _sirala_tik(kolon: str) -> None:
        if zaman_kolonlari:
            from database.islem_siralama import sonraki_siralama

            siralama["kolon"], siralama["azalan"] = sonraki_siralama(_siralama_tup(), kolon, zaman_kolonlari)
            yenile_cb()
            return
        if siralama.get("kolon") == kolon:
            siralama["azalan"] = not bool(siralama.get("azalan"))
        else:
            siralama["kolon"] = kolon
            siralama["azalan"] = False
        yenile_cb()

    api = treeview_filtre_bagla(
        tablo,
        dict(basliklar),
        lambda: filtre,
        None,
        yenile_cb,
        lambda: ham_satirlar_getter() or [],
        parent=ust_pencere,
        kolonlar=kolonlar,
        values_key=_satir_degerleri,
        haric_kolonlar=haric_kolonlar,
        popup_ref_attr=f"_kolon_filtre_popup_{id(tablo)}",
        popup_owner=ust_pencere,
        operatorlu=True,
        kolon_tipleri=kolon_tipleri,
        siralama_cb=_sirala_tik,
        sag_tik_filtre=True,
    )

    def _zaman_sirasi(liste: list, azalan: bool) -> list:
        import re

        from database.islem_siralama import zaman_sirala

        t_i = kolonlar.index(zaman_kolonlari[0])
        s_i = kolonlar.index(zaman_kolonlari[1]) if len(zaman_kolonlari) > 1 else None

        def hucre(s, i):
            if i is None:
                return None
            raw = s.get("raw") if isinstance(s, Mapping) else None
            kaynak = raw if raw is not None else _satir_degerleri(s)
            return kaynak[i] if i < len(kaynak) else None

        def kimlik(s):
            if not isinstance(s, Mapping):
                return ("", None)
            iid = s.get("iid")
            if iid is None:
                return ("h", s.get("id"))
            m = re.fullmatch(r"([A-Za-z_]*)(\d+)", str(iid))
            return (m.group(1), int(m.group(2))) if m else (str(iid), None)

        return zaman_sirala(liste, lambda s: hucre(s, t_i), lambda s: hucre(s, s_i),
                            lambda s: kimlik(s)[1], kaynak=lambda s: kimlik(s)[0], azalan=azalan)

    def filtrele(satirlar: Iterable) -> list:
        liste = [
            s for s in satirlar
            if (not filtre) or satir_kolon_filtre_uygun(_satir_degerleri(s), kolonlar, filtre)
        ]
        kolon = siralama.get("kolon")
        if zaman_kolonlari:
            zamanli = not kolon or kolon in zaman_kolonlari
            liste = _zaman_sirasi(liste, bool(siralama.get("azalan")) if kolon and zamanli else True)
            if zamanli:
                return liste
        if not kolon or kolon not in kolonlar:
            return liste
        idx = kolonlar.index(kolon)
        tip = tip_map.get(kolon) or TIP_METIN
        azalan = bool(siralama.get("azalan"))

        def anahtar(s):
            vals = _satir_degerleri(s)
            raw = s.get("raw") if isinstance(s, Mapping) else None
            deger = None
            if raw is not None and idx < len(raw):
                deger = raw[idx]
            elif idx < len(vals):
                deger = vals[idx]
            kid = 0
            if isinstance(s, Mapping):
                iid = s.get("iid") or s.get("id")
                try:
                    kid = int(str(iid).lstrip("hp") or 0)
                except (TypeError, ValueError):
                    kid = hash(str(iid)) & 0x7FFFFFFF
            return (_ham_sirala_anahtar(deger, tip), kid)

        liste.sort(key=anahtar, reverse=azalan)
        if not zaman_kolonlari and tip == "tarih" and "saat" in kolonlar and "bakiye" not in kolonlar:
            from database.islem_saati import saat_sira

            sidx = kolonlar.index("saat")
            gruplar: list[list] = []
            onceki = object()
            for s in liste:
                g = anahtar(s)[0]
                if not gruplar or g != onceki:
                    gruplar.append([])
                    onceki = g
                gruplar[-1].append(s)
            liste = []
            for grup in gruplar:
                def _saat(s):
                    vals = _satir_degerleri(s)
                    return saat_sira(vals[sidx] if sidx < len(vals) else None)

                bilinen = sorted((s for s in grup if _saat(s)[0] == 0), key=lambda s: (_saat(s), anahtar(s)[1]),
                                 reverse=azalan)
                liste.extend(bilinen + [s for s in grup if _saat(s)[0] != 0])
        return liste

    def temizle_hepsi() -> None:
        api["temizle_hepsi"]()  # filtre sözlüğünü boşaltır + yenile_cb

    def aciklama() -> str:
        return filtre_ozet_aciklama(filtre, basliklar)

    def excel_gonder(
        baslik: str,
        sutunlar: Sequence,
        *,
        meta_satirlari: Iterable | None = None,
        dosya_oneki: str = "hareketler",
        yol=None,
        sessiz: bool = False,
        ek_filtre_aciklamasi: str = "",
    ) -> Path | None:
        """TÜM filtrelenmiş satırları (ekranda sayfalama/limit olmaksızın) Excel'e yazar.

        Satır sözlüğünde ``raw`` varsa onu (Decimal/date) kullanır; yoksa ekran metni.
        Filtre uygulanmışsa (kolon filtresi veya ``ek_filtre_aciklamasi``: sınıf / PB / arama
        gibi ekran filtreleri) başlık ve dosya adı «FİLTRELİ LİSTE» ile ayrıştırılır.
        """
        ham = list(ham_satirlar_getter() or [])
        secili = filtrele(ham)
        filtreli = bool(filtre) or bool(ek_filtre_aciklamasi)
        satirlar = [
            (s.get("raw") if isinstance(s, Mapping) and s.get("raw") is not None
             else _satir_degerleri(s))
            for s in secili
        ]
        gorunen = list(tablo["displaycolumns"] or ())
        if "saat" in kolonlar and len(sutunlar) == len(kolonlar) and gorunen and gorunen != ["#all"]:
            sira = [kolonlar.index(k) for k in gorunen if k in kolonlar]
            sutunlar = [sutunlar[i] for i in sira]
            satirlar = [[r[i] if i < len(r) else "" for i in sira] for r in satirlar]
        meta = list(meta_satirlari or [])
        meta.append(("Satır sayısı", len(satirlar)))
        if filtreli:
            meta.append(("Liste türü", "FİLTRELİ LİSTE (tüm kayıtlar değildir)"))
            meta.append(("Kolon filtresi öncesi kayıt", len(ham)))
            parcalar = [p for p in (ek_filtre_aciklamasi, aciklama()) if p]
            meta.append(("Filtre", "; ".join(parcalar) or "Kolon filtresi uygulandı"))
        else:
            meta.append(("Liste türü", "Tüm kayıtlar"))
        meta.append(("Oluşturma", datetime.now()))
        bas = f"{baslik} (FİLTRELİ LİSTE)" if filtreli else baslik
        oneri = (
            f"{_guvenli_dosya_adi(dosya_oneki)}{'_FILTRELI' if filtreli else ''}_"
            f"{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        )
        return excel_e_gonder(
            dialog_or_frame, bas, meta, sutunlar, satirlar,
            dosya_adi=oneri, yol=yol, sessiz=sessiz,
        )

    def guncelle_basliklar() -> None:
        tup = _siralama_tup()
        api["guncelle_basliklar"](tup)
        if zaman_kolonlari and (tup is None or tup[0] in zaman_kolonlari):
            from liste_filtre_ui import baslik_filtre_metni

            azalan = True if tup is None else tup[1]
            for k in zaman_kolonlari:
                tablo.heading(k, text=baslik_filtre_metni(
                    basliklar.get(k, k), filtre_aktif=k in filtre, siralama=(k, azalan), kolon=k))

    return {
        "filtre": filtre,
        "siralama": siralama,
        "kolonlar": kolonlar,
        "filtrele": filtrele,
        "temizle_hepsi": temizle_hepsi,
        "aktif_adet": lambda: len(filtre),
        "aciklama": aciklama,
        "guncelle_basliklar": guncelle_basliklar,
        "excel_gonder": excel_gonder,
        "api": api,
    }


def hareket_arac_cubugu_ekle(
    parent,
    *,
    excel_cb: Callable[[], None],
    ekstre_cb: Callable[[], None] | None = None,
    temizle_cb: Callable[[], None] | None = None,
    pack_side: str = "left",
) -> dict[str, ttk.Button]:
    """Hareket / liste araç çubuğu düğmeleri (Excel / Ekstre / Filtre temizle)."""
    dugmeler: dict[str, ttk.Button] = {}
    d = ttk.Button(parent, text="Excel'e Gönder", command=excel_cb)
    d.pack(side=pack_side, padx=(0, 6))
    dugmeler["excel"] = d
    if ekstre_cb is not None:
        d = ttk.Button(parent, text="Hesap Ekstresi Oluştur", command=ekstre_cb)
        d.pack(side=pack_side, padx=(0, 6))
        dugmeler["ekstre"] = d
    if temizle_cb is not None:
        d = ttk.Button(parent, text="Filtreleri Temizle", command=temizle_cb)
        d.pack(side=pack_side, padx=(0, 6))
        dugmeler["temizle"] = d
    return dugmeler


# ---------------------------------------------------------------------------
# Hesap ekstresi penceresi
# ---------------------------------------------------------------------------

def _tr_para(t) -> str:
    try:
        d = Decimal(str(t if t is not None else 0))
    except Exception:
        d = Decimal("0")
    return f"{d:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _tr_tarih(t) -> str:
    return t.strftime("%d.%m.%Y") if hasattr(t, "strftime") else (str(t) if t else "")


KK_TURU = "KREDI_KARTI"


def hesap_ekstresi_dialog(
    parent,
    *,
    hesap_id: int | None = None,
    kredi_karti_id: int | None = None,
    hesap_turu: str = "MEVDUAT",
    baslangic: date | None = None,
    bitis: date | None = None,
    filtre_aciklamasi: str | None = None,
):
    """Tarih aralıklı Hesap Ekstresi penceresi (Önizle / Excel).

    * MEVDUAT / KMH / VADELI → ``database.banka_hesap_ekstre_service``
    * kredi kartı (``kredi_karti_id`` ya da ``hesap_turu='KREDI_KARTI'``) →
      mevcut ``kk_ekstre_rapor_service.rapor_verisi(mod='tarih_araligi')`` (PDF şablonu değişmez).
    Raporu görüntülemek mali kayıt oluşturmaz.
    """
    kk_modu = bool(kredi_karti_id) or (hesap_turu or "").upper() == KK_TURU
    if kk_modu and not kredi_karti_id:
        messagebox.showinfo(
            "Hesap Ekstresi", "Önce bir kredi kartı seçin.", parent=parent
        )
        return None
    if not kk_modu and not hesap_id:
        messagebox.showinfo("Hesap Ekstresi", "Önce bir hesap seçin.", parent=parent)
        return None
    return HesapEkstresiDialog(
        parent,
        hesap_id=hesap_id,
        kredi_karti_id=kredi_karti_id,
        hesap_turu=hesap_turu,
        baslangic=baslangic,
        bitis=bitis,
        filtre_aciklamasi=filtre_aciklamasi,
    )


class HesapEkstresiDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        *,
        hesap_id=None,
        kredi_karti_id=None,
        hesap_turu="MEVDUAT",
        baslangic=None,
        bitis=None,
        filtre_aciklamasi=None,
    ):
        super().__init__(parent)
        self.hesap_id = int(hesap_id) if hesap_id else None
        self.kredi_karti_id = int(kredi_karti_id) if kredi_karti_id else None
        self.kk_modu = bool(self.kredi_karti_id)
        self.hesap_turu = (hesap_turu or "MEVDUAT").upper()
        self.filtre_aciklamasi = filtre_aciklamasi
        self._rapor: dict | None = None
        self.title("Hesap Ekstresi")
        self.geometry("980x600")
        self.minsize(820, 480)
        self.transient(parent)
        try:
            self.grab_set()
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except tk.TclError:
            pass

        bugun = date.today()
        ust = ttk.Frame(self, padding=10)
        ust.pack(fill="x")
        ttk.Label(ust, text="Dönem:").pack(side="left")
        from ui_takvim import takvim_butonu

        self.ent_bas = ttk.Entry(ust, width=11)
        self.ent_bas.pack(side="left", padx=(6, 2))
        self.ent_bas.insert(0, (baslangic or date(bugun.year, 1, 1)).strftime("%d.%m.%Y"))
        takvim_butonu(ust, self.ent_bas)
        ttk.Label(ust, text="–").pack(side="left", padx=4)
        self.ent_bit = ttk.Entry(ust, width=11)
        self.ent_bit.pack(side="left", padx=(2, 2))
        self.ent_bit.insert(0, (bitis or bugun).strftime("%d.%m.%Y"))
        takvim_butonu(ust, self.ent_bit)
        ttk.Button(ust, text="Önizle", command=self.onizle).pack(side="left", padx=(12, 4))
        ttk.Button(ust, text="Excel", command=self.excel).pack(side="left", padx=4)
        ttk.Button(ust, text="Kapat", command=self.destroy).pack(side="right")

        self.baslik_lbl = ttk.Label(self, text="", font=("Segoe UI", 11, "bold"))
        self.baslik_lbl.pack(anchor="w", padx=12)
        self.ozet_lbl = ttk.Label(self, text="", justify="left")
        self.ozet_lbl.pack(anchor="w", padx=12, pady=(2, 6))

        cerceve = ttk.Frame(self)
        cerceve.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        if self.kk_modu:
            self._cols = (
                ("tarih", "Yansıma", 90, "center"),
                ("belge", "Belge", 110, "w"),
                ("cari_kodu", "Cari Hesap Kodu", 100, "w"),
                ("cari_adi", "Cari Hesap Adı", 150, "w"),
                ("aciklama", "Açıklama", 220, "w"),
                ("taksit", "Taksit", 60, "center"),
                ("borc", "Borç", 100, "e"),
                ("odeme", "Ödeme / İade", 100, "e"),
                ("bakiye", "Bakiye", 110, "e"),
            )
        else:
            self._cols = (
                ("tarih", "Tarih", 90, "center"),
                ("tur", "Hareket / Evrak", 160, "w"),
                ("belge", "Belge No", 110, "w"),
                ("cari", "Cari / Banka", 240, "w"),
                ("giris", "Giriş", 100, "e"),
                ("cikis", "Çıkış", 100, "e"),
                ("bakiye", "Bakiye", 110, "e"),
                ("aciklama", "Açıklama", 200, "w"),
            )
        self.tv = ttk.Treeview(
            cerceve, columns=tuple(c[0] for c in self._cols), show="headings"
        )
        for k, b, w, a in self._cols:
            self.tv.heading(k, text=b, anchor=a)
            self.tv.column(k, width=w, anchor=a, stretch=True)
        kay = ttk.Scrollbar(cerceve, orient="vertical", command=self.tv.yview)
        self.tv.configure(yscrollcommand=kay.set)
        self.tv.pack(side="left", fill="both", expand=True)
        kay.pack(side="right", fill="y")
        self.bind("<Escape>", lambda _e: self.destroy())
        self._kk_filtre: dict = {}
        self._kk_filtre_bag = None
        self._kk_ham: list = []
        if not self.kk_modu and self.hesap_id:
            from kredi_erisim_ui import HareketKaynaklari, cubuk_bagla

            cubuk_bagla(self.tv, HareketKaynaklari(
                self.hesap_id, lambda iid: int(iid[1:]) if str(iid).startswith("h") and iid[1:].isdigit() else None),
                self.onizle, kap=self, karma=True, secimde=True, ad="hesap_ekstresi")
        self.after(50, self.onizle)

    def _kk_filtre_yenile(self) -> None:
        from liste_filtre_ui import satir_kolon_filtre_uygun

        for i in self.tv.get_children():
            self.tv.delete(i)
        kolonlar = list(self.tv["columns"])
        ham = getattr(self, "_kk_ham", []) or []
        filtre = getattr(self, "_kk_filtre", {}) or {}
        for item in ham:
            if satir_kolon_filtre_uygun(item["values"], kolonlar, filtre):
                self.tv.insert("", "end", values=item["values"])
        bag = getattr(self, "_kk_filtre_bag", None)
        if bag:
            bag["guncelle_basliklar"]()

    # -- tarih
    def _tarihler(self):
        bas = tarih_oku(self.ent_bas)
        bit = tarih_oku(self.ent_bit)
        if bas is None or bit is None:
            raise ValueError("Başlangıç ve bitiş tarihi GG.AA.YYYY biçiminde girilmelidir.")
        if bas > bit:
            raise ValueError("Başlangıç tarihi bitişten sonra olamaz.")
        return bas, bit

    # -- rapor
    def _rapor_uret(self) -> dict:
        bas, bit = self._tarihler()
        if self.kk_modu:
            from database.kk_ekstre_rapor_service import rapor_verisi

            return rapor_verisi(
                self.kredi_karti_id, mod="tarih_araligi", baslangic=bas, bitis=bit
            )
        from database.banka_hesap_ekstre_service import rapor_verisi

        return rapor_verisi(
            self.hesap_id, bas, bit, filtre_aciklamasi=self.filtre_aciklamasi
        )

    def onizle(self):
        try:
            rapor = self._rapor_uret()
        except ValueError as hata:
            messagebox.showwarning("Hesap Ekstresi", str(hata), parent=self)
            return
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Hesap Ekstresi", str(hata), parent=self)
            return
        self._rapor = rapor
        for i in self.tv.get_children():
            self.tv.delete(i)
        if self.kk_modu:
            self.baslik_lbl.configure(
                text=f"{rapor.get('banka_adi')} / {rapor.get('kart_adi')} / {rapor.get('maskeli_no')}"
            )
            self.ozet_lbl.configure(
                text=(
                    f"Dönem: {_tr_tarih(rapor.get('donem_baslangic'))} – {_tr_tarih(rapor.get('donem_bitis'))}"
                    f"   ·   Dönem ödenen: {_tr_para(rapor.get('donem_odenen'))}"
                    f"   ·   Kapanış bakiyesi: {_tr_para(rapor.get('kapanis_bakiye'))}"
                )
            )
            self._kk_ham = []
            for h in rapor.get("hareketler") or []:
                bak = h.get("bakiye") if h.get("bakiye") is not None else h.get("kalan")
                values = (
                    _tr_tarih(h.get("yansima_tarihi") or h.get("tarih")),
                    h.get("belge") or "",
                    h.get("cari_kodu") or "—",
                    h.get("cari_adi") or "—",
                    (h.get("aciklama") or "")[:120],
                    h.get("taksit_no") or "",
                    _tr_para(h.get("borc")),
                    _tr_para(h.get("odeme")),
                    _tr_para(bak),
                )
                self._kk_ham.append({"values": values})
            if not getattr(self, "_kk_filtre_bag", None):
                from liste_filtre_ui import treeview_filtre_bagla

                self._kk_filtre = {}
                self._kk_filtre_bag = treeview_filtre_bagla(
                    self.tv,
                    {
                        "tarih": "Yansıma",
                        "belge": "Belge",
                        "cari_kodu": "Cari Hesap Kodu",
                        "cari_adi": "Cari Hesap Adı",
                        "aciklama": "Açıklama",
                        "taksit": "Taksit",
                        "borc": "Borç",
                        "odeme": "Ödeme / İade",
                        "bakiye": "Bakiye",
                    },
                    get_filtre_dict=lambda: self._kk_filtre,
                    set_filtre_dict=None,
                    yenile_cb=self._kk_filtre_yenile,
                    deger_listesi_cb=lambda: getattr(self, "_kk_ham", []),
                    parent=self,
                    operatorlu=True,
                    kolon_tipleri={
                        "tarih": "tarih",
                        "borc": "sayi",
                        "odeme": "sayi",
                        "bakiye": "sayi",
                    },
                )
            else:
                self._kk_filtre.clear()
            self._kk_filtre_yenile()
            return
        pb = rapor.get("para_birimi") or "TRY"
        self.baslik_lbl.configure(
            text=(
                f"{rapor.get('banka_adi') or ''} — {rapor.get('hesap_adi')}  "
                f"({rapor.get('hesap_turu_etiket')}, {pb})"
            )
        )
        self.ozet_lbl.configure(
            text=(
                f"Açılış: {_tr_para(rapor['acilis'])}   ·   Dönem girişi: {_tr_para(rapor['toplam_giris'])}"
                f"   ·   Dönem çıkışı: {_tr_para(rapor['toplam_cikis'])}"
                f"   ·   Kapanış: {_tr_para(rapor['kapanis'])}"
                f"   ·   {rapor['hareket_sayisi']} hareket"
                + ("   ·   FİLTRELİ LİSTE" if rapor.get("filtreli") else "")
            )
        )
        self.tv.insert(
            "", "end",
            values=(
                _tr_tarih(rapor["baslangic"]), "Açılış / devir", "", "", "", "",
                _tr_para(rapor["acilis"]), "",
            ),
        )
        for h in rapor["hareketler"]:
            self.tv.insert(
                "", "end",
                iid=f"h{h['id']}" if h.get("id") else None,
                values=(
                    _tr_tarih(h["tarih"]),
                    h["hareket_turu"],
                    h["belge_no"],
                    h["cari"] or "—",
                    _tr_para(h["giris"]) if h["giris"] else "",
                    _tr_para(h["cikis"]) if h["cikis"] else "",
                    _tr_para(h["bakiye"]),
                    h["aciklama"],
                ),
            )
        self.tv.insert(
            "", "end",
            values=(
                _tr_tarih(rapor["bitis"]), "Kapanış", "", "",
                _tr_para(rapor["toplam_giris"]), _tr_para(rapor["toplam_cikis"]),
                _tr_para(rapor["kapanis"]), "",
            ),
        )

    def excel(self):
        if self._rapor is None:
            self.onizle()
        if self._rapor is None:
            return
        rapor = self._rapor
        yol = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".xlsx",
            initialfile=f"{rapor['dosya_kok']}.xlsx",
            filetypes=[("Excel", "*.xlsx")],
        )
        if not yol:
            return
        try:
            if self.kk_modu:
                from database.kk_ekstre_rapor_service import excel_kaydet
            else:
                from database.banka_hesap_ekstre_service import excel_kaydet
            excel_kaydet(rapor, yol)
        except PermissionError:
            messagebox.showerror("Excel", "Dosya açık olabilir; kapatıp tekrar deneyin.", parent=self)
            return
        except Exception as hata:  # noqa: BLE001
            messagebox.showerror("Excel", str(hata), parent=self)
            return
        messagebox.showinfo("Excel", f"Kaydedildi:\n{yol}", parent=self)
