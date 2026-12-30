"""GİRİŞ ekranı: satış, tahsilat, ödeme yükü ve tedarikçi bakiyeleri özeti (sarı-lacivert).

Hesap ``database.giris_ozet_service`` içindedir; bu modül yalnız gösterir. Ana kart, bölüm tablosu ve
ayrıntı listesi aynı hesap sonucunu kullanır. Eski giriş ekranı ``ana_panel_ui.eski_giris_dashboard_goster``.

Tedarikçi bölümü: açık alacak (firmamızın borcu, kırmızı) + açık borç (ön/fazla ödeme).
"""

from __future__ import annotations

import csv
import json
import os
import re
import time
import tkinter as tk
import tkinter.font as tkfont
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from tkinter import filedialog, messagebox, ttk

from ana_panel_tema import (
    ACIK_BG,
    BASARI,
    BEYAZ,
    CIZGI,
    FONT_ALT,
    FONT_KUCUK,
    FONT_UI,
    FONT_UI_BOLD,
    KOYU_LACIVERT,
    LACIVERT,
    LACIVERT_HOVER,
    METIN,
    PASIF,
    SARI,
    SARI_HOVER,
    UYARI,
    para_tr,
    sayi_tr,
)
from database import giris_ozet_service as go
from database.session_manager import oturum

DAR_ESIK = 1180
MIN_GENISLIK = 720
# ≤5 sn hedefi: 2 sn yoklama + arka plan özet hesabı; mükerrer zamanlayıcı yok (tek after zinciri).
YOKLAMA_MS = 2000
GIRIS_OZET_DAHIL = {
    "satis", "tahsilat", "urun_grup", "borc", "likit", "mutabakat", "tedarikci_acik",
    "bekleyen_siparis",
}
SATIR_ACIK = "#F7F9FB"
SATIR_TOPLAM = "#FFF6D6"
# Panel tablo ızgarası — açık zeminde ve lacivert başlıkta görünür nötr gri
IZGARA = "#B0BCC8"
# Ortak tek satır yüksekliği (~22–24 px @ %100; ölçekle orantılı tutulur)
SATIR_YUKSEKLIK = 24
FONT_KART_DEGER = ("Segoe UI", 15, "bold")
FONT_BOLUM = ("Segoe UI", 11, "bold")

# Kritik sütunlar ilk görünümde sığar (tür, no, tarih, işlem saati, cari, tutar, kapanan, açık);
# vade/yöntem/açıklama ikincil.
AYRINTI_KOLONLARI = (
    ("kaynak", "Belge türü", 110, "w", True),
    ("belge_no", "Belge / hesap", 118, "w", True),
    ("tarih", "Tarih", 82, "w", True),
    ("islem_saati", "İşlem Saati", 118, "w", True),
    ("cari", "Cari / banka", 148, "w", True),
    ("tahsilat_hesabi", "Tahsilat hesabı", 170, "w", True),
    ("tutar", "Tutar", 100, "e", True),
    ("kapanan_tutar", "Kapanan Tutar", 100, "e", True),
    ("acik_kalan_tutar", "Açık Kalan Tutar", 110, "e", True),
    ("vade", "Vade", 78, "w", True),
    ("yontem", "Yöntem", 220, "w", True),
    ("aciklama", "Açıklama", 140, "w", True),
    ("hesap_bakiye", "Hesap bakiyesi", 110, "e", False),
    ("likit_katki", "Likit toplama dahil TL", 150, "e", False),
)
LISTE_ISLEM = "islem"
LISTE_OZET = "ozet"
LISTE_PLAN = "plan"
LISTE_CARI_BAKIYE = "cari_bakiye"
VALOR_KOLONU = ("valor_gun", "Valör Gün", 96, "e", True)
# Yalnız sütun tanımı anahtarı; liste davranışı LISTE_ISLEM olarak kalır.
KOLON_SATIS_ISLEM = "satis_islem"
SATIS_KAYNAK_KOLONLARI = (
    ("satisi_giren", "Satışı Giren", 120, "w", True),
    ("kayit_kaynagi", "Kayıt Kaynağı", 110, "w", True),
    ("kayit_cihazi", "Cihaz", 130, "w", True),
)


def ayrinti_kolonlari(liste_turu: str = LISTE_ISLEM) -> tuple:
    """Liste türüne göre izinli sütunlar. İşlem Saati yalnız tekil işlem listelerinde bulunur."""
    if liste_turu == LISTE_ISLEM:
        return AYRINTI_KOLONLARI
    if liste_turu == KOLON_SATIS_ISLEM:
        return AYRINTI_KOLONLARI + SATIS_KAYNAK_KOLONLARI
    kolonlar = [k for k in AYRINTI_KOLONLARI if k[0] != "islem_saati"]
    if liste_turu == LISTE_CARI_BAKIYE:
        ix = next(i for i, k in enumerate(kolonlar) if k[0] == "acik_kalan_tutar")
        kolonlar.insert(ix + 1, VALOR_KOLONU)
    return tuple(kolonlar)


def ayrinti_kolon_turu(liste_turu: str, kalemler=()) -> str:
    if liste_turu != LISTE_ISLEM or not any(
            k.get("belge_turu") == "satis" and k.get("belge_id") for k in kalemler or ()):
        return liste_turu
    from database.access import yetki_var

    return KOLON_SATIS_ISLEM if yetki_var("satis_goruntuleme", "satis_duzenleme") else liste_turu


def liste_turu_bul(baslik: str, kalemler=(), borc_kapsami=None) -> str:
    """Açık tür verilmeyen eski çağrılar için geriye dönük sınıflama."""
    b = baslik or ""
    if b.startswith(("Müşteri borçları", "Müşteri alacakları", "Tedarikçi alacakları", "Tedarikçi borçları",
                     "Tedarikçi açık alacağı", "Tedarikçi açık borcu")):
        return LISTE_CARI_BAKIYE
    if any(k.get("fis_tur") == "cari_bakiye" for k in kalemler or ()):
        return LISTE_CARI_BAKIYE
    if b.startswith(("Likit varlıklar", "Mutabakat bekleyen", "KMH", "Diğer banka borçları",
                     "Verilen çek", "Kredi kartı borcu")):
        return LISTE_OZET
    if borc_kapsami is not None or b.startswith("Bu ay ödenecek"):
        return LISTE_PLAN
    return LISTE_ISLEM


AYRINTI_ZORUNLU = frozenset({"kaynak", "belge_no", "tutar"})
AYRINTI_META = {k: (baslik, gen, hiza, gorunur) for k, baslik, gen, hiza, gorunur in AYRINTI_KOLONLARI}
AYRINTI_TUTAR_IX = next(i for i, k in enumerate(AYRINTI_KOLONLARI) if k[0] == "tutar")
AYRINTI_BELGE_IX = next(i for i, k in enumerate(AYRINTI_KOLONLARI) if k[0] == "belge_no")


def _tl(v) -> str:
    return "—" if v is None else para_tr(v)


def _yuzde(v, mesaj: str = "") -> str:
    if v is None:
        return mesaj or "—"
    return ("-%" if v < 0 else "%") + sayi_tr(abs(v), 2)


def _tarih_tr(t) -> str:
    return t.strftime("%d.%m.%Y") if isinstance(t, date) else ""


def _islem_saati_goster(saat) -> str:
    """Boş / geçersiz kaynakta saat bilinmiyor; tahmini saat yazılmaz."""
    if saat is None:
        return "Saati bilinmiyor"
    metin = str(saat).strip()
    return metin if metin else "Saati bilinmiyor"


def tarih_oku(metin: str) -> date:
    metin = (metin or "").strip()
    for bicim in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(metin, bicim).date()
        except ValueError:
            continue
    raise ValueError("Tarih GG.AA.YYYY biçiminde olmalı.")


def _toplam(kalemler) -> Decimal:
    return sum((Decimal(str(k["tutar"])) for k in kalemler), Decimal("0"))


NET_SATIS_AYRINTI_ACIKLAMA = "Hizmet faturaları hariç"


def tahsilat_hesabi_listesi_mi(baslik: str) -> bool:
    """Giriş panelindeki Nakit / Alınan havale / Kredi kartı tahsilat ayrıntısı (günlük ve aylık)."""
    onekler = tuple(f"{ad} — ".casefold() for ad in (go.NAKIT, go.HAVALE, go.KART))
    return (baslik or "").casefold().startswith(onekler)


def tahsilat_hesabi_metni(k: dict) -> str:
    """Tek hesapta yalnız adı; birden çok hesapta her hesap ve o hesaba düşen tutar."""
    hesaplar = k.get("tahsilat_hesaplari")
    if hesaplar is None:
        return ""
    if not hesaplar:
        return go.HESAP_BILGISI_YOK
    if len(hesaplar) == 1:
        return hesaplar[0]["ad"]
    return "; ".join(f"{h['ad']}: {para_tr(h['tutar'])}" for h in hesaplar)


def net_satis_ayrinti_kalemleri(kalemler: list[dict] | None) -> list[dict]:
    """Net satış özet/ayrıntı: ``belge_turu=hizmet_gelir`` dışlar (çift güvenlik).

    Ana kaynak ``satis_bolumu`` hizmeti zaten katmaz. Satış faturası içinde hizmet
    satırı olsa bile ``belge_turu=satis`` kalır ve listede kalır.
    """
    return [
        x for x in (kalemler or [])
        if (x.get("belge_turu") or "") != "hizmet_gelir"
    ]


def _toplam_alan(kalemler, alan: str) -> Decimal:
    """None olmayan alanları topla (iade satırlarında kapanan/açık boş olabilir)."""
    top = Decimal("0")
    for k in kalemler:
        v = k.get(alan)
        if v is None or v == "":
            continue
        top += Decimal(str(v))
    return top


def _ayrinti_tablo_anahtari(baslik: str) -> str:
    metin = (baslik or "ayrinti").casefold()
    metin = (metin.replace("—", " ").replace("-", " ").replace("ı", "i").replace("ş", "s")
             .replace("ğ", "g").replace("ü", "u").replace("ö", "o").replace("ç", "c"))
    temiz = re.sub(r"[^a-z0-9]+", "_", metin).strip("_")
    return (temiz or "ayrinti")[:80]


def ayrinti_varsayilan_ayarlari(liste_turu: str = LISTE_ISLEM) -> dict:
    tanim = ayrinti_kolonlari(liste_turu)
    sira = [k for k, *_ in tanim]
    kolonlar = {
        anahtar: {"baslik": baslik, "genislik": genislik, "gorunur": gorunur}
        for anahtar, baslik, genislik, _hiza, gorunur in tanim
    }
    return {"sira": sira, "kolonlar": kolonlar}


def _ayrinti_ayar_kimlik() -> tuple[str, str]:
    firma = str(oturum.company_id or oturum.firma_kodu or "0")
    kullanici = str(oturum.user_id or oturum.kullanici_adi or "0")
    return firma, kullanici


def ayrinti_ayar_dosyasi(tablo_anahtari: str) -> Path:
    firma, kullanici = _ayrinti_ayar_kimlik()
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MuhasebeProgrami" / "ayarlar"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"giris_ayrinti_kolon_{tablo_anahtari}_{firma}_{kullanici}.json"


def ayrinti_ayarlari_yukle(tablo_anahtari: str, liste_turu: str = LISTE_ISLEM) -> dict:
    tanim = ayrinti_kolonlari(liste_turu)
    varsayilan = ayrinti_varsayilan_ayarlari(liste_turu)
    yol = ayrinti_ayar_dosyasi(tablo_anahtari)
    if not yol.exists():
        return deepcopy(varsayilan)
    try:
        kayit = json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return deepcopy(varsayilan)
    bilinen = {k for k, *_ in tanim}
    sira = [k for k in (kayit.get("sira") or []) if k in bilinen]
    gelen = kayit.get("kolonlar") or {}
    for k, *_ in tanim:
        if k in sira:
            continue
        # Yeni "Tahsilat hesabı" sütunu eski kayıtlarda "Cari / banka"nın hemen ardına, görünür girer
        if k == "tahsilat_hesabi" and k not in gelen and "cari" in sira:
            sira.insert(sira.index("cari") + 1, k)
        elif k == "valor_gun" and "acik_kalan_tutar" in sira:
            sira.insert(sira.index("acik_kalan_tutar") + 1, k)
        elif k == "valor_gun" and "tutar" in sira:
            sira.insert(sira.index("tutar") + 1, k)
        else:
            sira.append(k)
    kolonlar = {}
    for anahtar, baslik, genislik, _hiza, gorunur in tanim:
        cfg = gelen.get(anahtar) or {}
        try:
            w = int(cfg.get("genislik", genislik))
        except (TypeError, ValueError):
            w = genislik
        g = bool(cfg.get("gorunur", gorunur))
        if anahtar in AYRINTI_ZORUNLU:
            g = True
        if anahtar == "yontem" and w < 160:
            w = 220
        kolonlar[anahtar] = {
            "baslik": baslik,
            "genislik": max(40, min(w, 600)),
            "gorunur": g,
        }
    return {"sira": sira, "kolonlar": kolonlar}


def ayrinti_ayarlari_kaydet(tablo_anahtari: str, ayarlar: dict, liste_turu: str = LISTE_ISLEM) -> None:
    tanim = ayrinti_kolonlari(liste_turu)
    bilinen = {k for k, *_ in tanim}
    sira = [k for k in (ayarlar.get("sira") or []) if k in bilinen]
    for k, *_ in tanim:
        if k not in sira:
            sira.append(k)
    temiz = {}
    for anahtar, _baslik, genislik, _hiza, gorunur in tanim:
        cfg = (ayarlar.get("kolonlar") or {}).get(anahtar) or {}
        g = bool(cfg.get("gorunur", gorunur))
        if anahtar in AYRINTI_ZORUNLU:
            g = True
        try:
            w = int(cfg.get("genislik", genislik))
        except (TypeError, ValueError):
            w = genislik
        temiz[anahtar] = {"genislik": max(40, min(w, 600)), "gorunur": g}
    ayrinti_ayar_dosyasi(tablo_anahtari).write_text(
        json.dumps({"sira": sira, "kolonlar": temiz}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


TABLO_STILI = "Giris.Treeview"


def tablo_stili(widget) -> str:
    """Liste stili. Windows 'vista' teması başlık zeminini yok saydığı için başlık metni lacivert."""
    stil = ttk.Style(widget)
    stil.configure(TABLO_STILI, font=FONT_ALT, rowheight=24, background=BEYAZ, fieldbackground=BEYAZ,
                   foreground=METIN)
    stil.configure(TABLO_STILI + ".Heading", font=FONT_UI_BOLD, foreground=LACIVERT)
    stil.map(TABLO_STILI, background=[("selected", SARI)], foreground=[("selected", KOYU_LACIVERT)])
    return TABLO_STILI


def _buton(parent, metin, komut, *, vurgu=False, **kw):
    return tk.Button(
        parent, text=metin, command=komut, relief="flat", bd=0, cursor="hand2", font=FONT_ALT,
        bg=SARI if vurgu else BEYAZ, fg=KOYU_LACIVERT if vurgu else LACIVERT,
        activebackground=SARI_HOVER if vurgu else ACIK_BG, highlightthickness=1,
        highlightbackground=SARI if vurgu else CIZGI, padx=kw.pop("padx", 12), pady=kw.pop("pady", 6), **kw)


# ----------------------------------------------------------------------------- ayrıntı listesi
def _kredi_kalemi_mi(k: dict) -> bool:
    return k.get("satir") == go.KREDI or bool(k.get("taksit_id") and k.get("kredi_id"))


def yenileme_kapsami(panel, bolum: str, tur: str, aralik: str, d: date) -> dict:
    sonuc = getattr(panel, "_sonuc", None) or {}
    return {"bolum": bolum, "tur": tur, "aralik": aralik, "tarih": d, "sube_id": sonuc.get("sube_id"),
            "firma": (oturum.company_id, oturum.db_path)}


def yenileme_kalemleri(bolum: dict, yk: dict) -> list[dict]:
    aralik = go.donemler(yk["tarih"])[yk["aralik"]]
    tur = yk["tur"]
    if yk["bolum"] == "tahsilat":
        gercek = bolum.get("gercek") or []
        if tur == "Gerçek tahsilat":
            liste = bolum.get("gercek_toplam") or (
                list(gercek) + [x for x in bolum.get("mus_ted") or []
                                if x.get("belge_no") not in {y.get("belge_no") for y in gercek}])
        elif tur == go.VIRMAN:
            liste = bolum.get("virmanlar") or []
        elif tur == go.MUS_TED:
            liste = bolum.get("mus_ted") or []
        else:
            liste = [x for x in gercek if x.get("yontem") == tur]
        return [x for x in liste if go._icinde(x["tarih"], aralik)]
    liste = [x for x in bolum.get("kalemler") or []
             if go._icinde(x["tarih"], aralik) and (tur in ("", "onceki") or x.get("tur") == tur)]
    if tur == "iade":
        liste = [{**x, "tutar": -x["tutar"]} for x in liste]
    return liste


class AyrintiPenceresi(tk.Toplevel):
    """Kalem listesi; alt toplam ekrandaki rakamla aynı kapsamdır. CSV dışa aktarma.

    Net satış satırlarında belge numarasına tıklayınca gerçek evrak (kimlikle) açılır.
    grab_set kullanılmaz — evrak düzenlemesi engellenmez.
    Kolon düzeni kullanıcı+tablo anahtarına göre kalıcı saklanır.
    """

    def __init__(
        self,
        parent,
        baslik: str,
        kalemler: list[dict],
        *,
        aciklama: str = "",
        panel=None,
        odenmis_kalemler: list[dict] | None = None,
        borc_kapsami: dict | None = None,
        liste_turu: str | None = None,
        yenileme_kapsami: dict | None = None,
    ):
        super().__init__(parent)
        self._liste_turu = liste_turu or liste_turu_bul(baslik, kalemler, borc_kapsami)
        self._kolon_turu = ayrinti_kolon_turu(self._liste_turu, kalemler)
        self._kolon_tanimi = ayrinti_kolonlari(self._kolon_turu)
        self._satis_kaynak: dict[int, dict] = {}
        self._yenileme_kapsami = dict(yenileme_kapsami) if yenileme_kapsami else None
        self._valor: dict[int, dict] = {}
        self._valor_jeton = 0
        self._valor_yon = None
        self._borc_kapsami = dict(borc_kapsami) if borc_kapsami else None
        self._kredi_cubuk = None
        self.title(baslik)
        self.configure(bg=ACIK_BG)
        self.minsize(860, 360)
        self.resizable(True, True)
        # grab_set yok: evrak diyaloğu ayrıntı arkasında kilitlenmesin
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self._baslik = baslik
        self._likit_liste = (baslik or "").startswith("Likit varlıklar")
        self._musteri_bakiye = (baslik or "").startswith(("Müşteri borçları", "Müşteri alacakları"))
        self._tedarikci_bakiye = (baslik or "").startswith((
            "Tedarikçi alacakları", "Tedarikçi borçları",
            "Tedarikçi açık alacağı", "Tedarikçi açık borcu",
        ))
        self._cari_bakiye_liste = self._musteri_bakiye or self._tedarikci_bakiye
        self._tablo_anahtari = _ayrinti_tablo_anahtari(baslik)
        self._ayar = ayrinti_ayarlari_yukle(self._tablo_anahtari, self._kolon_turu)
        if self._liste_turu == LISTE_CARI_BAKIYE:
            from database.valor_gun_service import ACIKLAMA as _VALOR_ACIKLAMA

            aciklama = f"{aciklama}\n{_VALOR_ACIKLAMA}".strip()
        if self._likit_liste:
            self._likit_ayirt_kolonlari_ac()
        self._acik_kalemler = list(kalemler)
        self._odenmis_kalemler = list(odenmis_kalemler or [])
        self._odenmis_goster = tk.BooleanVar(value=False)
        self._tum_kalemler = list(kalemler)
        self._kalemler = list(kalemler)
        self._panel = panel
        self._iid_kalem: dict[str, dict] = {}
        self._belge_aciliyor = False
        self._belge_tik_after = None
        self._ozet_lbl = None
        self._bos_lbl = None
        # Cari bakiye listeleri: varsayılan büyükten küçüğe
        self._tutar_yon = "desc" if self._cari_bakiye_liste else None  # None | "desc" | "asc"
        self._yontem_yon = None
        self._hesap_yon = None
        # Plan listelerinde varsayılan: ödeme/vade tarihi artan (kullanıcı tutar/yöntem seçene kadar)
        self._zaman_listesi = self._liste_turu == LISTE_ISLEM
        self._zaman_yon = "desc"
        self._vade_yon = "asc" if not self._zaman_listesi and self._odeme_listesi_mi(baslik) else None
        self._arama_metni = ""
        self._kolon_menu = None

        self._geometri_ayarla()

        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(fill="x")
        tk.Label(ust, text=baslik, bg=LACIVERT, fg=BEYAZ, font=FONT_BOLUM).pack(side="left", padx=14, pady=8)
        tk.Frame(self, bg=SARI, height=3).pack(fill="x")
        if aciklama:
            self._aciklama_lbl = tk.Label(
                self, text=aciklama, bg=ACIK_BG, fg=PASIF, font=FONT_KUCUK, justify="left", wraplength=900
            )
            self._aciklama_lbl.pack(anchor="w", padx=14, pady=(6, 0))
        else:
            self._aciklama_lbl = None

        alt = tk.Frame(self, bg=ACIK_BG)
        alt.pack(side="bottom", fill="x", padx=12, pady=(0, 10))
        ara = tk.Frame(self, bg=ACIK_BG)
        ara.pack(fill="x", padx=12, pady=(6, 0))
        if self._musteri_bakiye:
            ara_etiket = "Müşteri adı / ünvanı ara"
        elif self._tedarikci_bakiye:
            ara_etiket = "Tedarikçi adı / ünvanı ara"
        else:
            ara_etiket = "Ara / yöntem"
        tk.Label(ara, text=ara_etiket, bg=ACIK_BG, fg=LACIVERT, font=FONT_KUCUK).pack(side="left")
        self._arama = tk.Entry(ara, width=32)
        self._arama.pack(side="left", padx=6)
        self._arama.bind("<KeyRelease>", lambda _e: self._arama_uygula())
        if self._cari_bakiye_liste:
            _buton(ara, "Temizle", self._arama_temizle, padx=8, pady=2).pack(side="left", padx=(4, 0))
        if self._odeme_listesi_mi(baslik) and self._odenmis_kalemler:
            tk.Checkbutton(
                ara,
                text="Bu ayın ödenmiş kredi taksitlerini göster",
                variable=self._odenmis_goster,
                command=self._odenmis_gorunum_degisti,
                bg=ACIK_BG,
                fg=LACIVERT,
                activebackground=ACIK_BG,
                font=FONT_KUCUK,
                selectcolor=BEYAZ,
            ).pack(side="left", padx=(12, 0))
        kredi_var = any(_kredi_kalemi_mi(k) for k in (*self._acik_kalemler, *self._odenmis_kalemler)) or (
            self._borc_kapsami is not None and self._borc_kapsami.get("satir") in (None, go.KREDI)
            and self._borc_kapsami.get("sutun") != "vadesiz"
        )
        if kredi_var:
            self._ozet_lbl = tk.Label(self, text="", bg=ACIK_BG, fg=LACIVERT, font=FONT_UI_BOLD,
                                      justify="left", anchor="w", wraplength=1100)
            self._ozet_lbl.pack(side="bottom", fill="x", padx=12, pady=(0, 6))
            self._kredi_bar = tk.Frame(self, bg=ACIK_BG)
            self._kredi_bar.pack(side="bottom", fill="x", padx=12, pady=(0, 6))
        else:
            self._ozet_lbl = tk.Label(alt, text="", bg=ACIK_BG, fg=LACIVERT, font=FONT_UI_BOLD)
            self._ozet_lbl.pack(side="left")
        _buton(alt, "Kapat", self.destroy).pack(side="right", padx=(6, 0))
        _buton(alt, "CSV olarak kaydet", self.csv_kaydet, vurgu=True).pack(side="right")
        _buton(alt, "Kolon Ayarları", self._kolon_ayarlari_ac).pack(side="right", padx=(0, 6))
        if self._liste_turu == LISTE_CARI_BAKIYE:
            _buton(alt, "Valör Ayrıntısı", self._valor_ayrintisi).pack(side="right", padx=(0, 6))

        orta = tk.Frame(self, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        orta.pack(fill="both", expand=True, padx=12, pady=8)
        self.tablo = ttk.Treeview(
            orta, columns=[k[0] for k in self._kolon_tanimi], show="headings", style=tablo_stili(self)
        )
        self._kolonlari_uygula()
        dsb = ttk.Scrollbar(orta, orient="vertical", command=self.tablo.yview)
        ysb = ttk.Scrollbar(orta, orient="horizontal", command=self.tablo.xview)
        self.tablo.configure(yscrollcommand=dsb.set, xscrollcommand=ysb.set)
        self.tablo.grid(row=0, column=0, sticky="nsew")
        dsb.grid(row=0, column=1, sticky="ns")
        ysb.grid(row=1, column=0, sticky="ew")
        orta.rowconfigure(0, weight=1)
        orta.columnconfigure(0, weight=1)
        self.tablo.tag_configure("cift", background=SATIR_ACIK)
        self.tablo.tag_configure("tahmini", foreground=PASIF)
        self.tablo.tag_configure("odenmis", foreground=PASIF)
        try:
            from treeview_excel_cizgi import tabloya_izgara_bagla

            self.tablo.after_idle(
                lambda: tabloya_izgara_bagla(
                    self, self.tablo, bag_adi="giris_ayrinti"
                )
            )
        except Exception:
            pass
        self._sirala_ve_doldur()
        self._ozet_guncelle()

        self.tablo.bind("<Button-1>", self._belge_no_tik, add="+")
        self.tablo.bind("<Button-3>", self._baslik_sag_tik, add="+")
        self.tablo.bind("<ButtonRelease-1>", self._genislik_kaydet, add="+")
        self._ipucu = None
        if tahsilat_hesabi_listesi_mi(baslik) or self._liste_turu in (LISTE_ISLEM, LISTE_CARI_BAKIYE):
            self.tablo.bind("<Motion>", self._hesap_ipucu, add="+")
            self.tablo.bind("<Leave>", lambda _e: self._ipucu_kapat(), add="+")
        self.tablo.bind("<Double-1>", self._belge_cift_tik)
        self.tablo.bind("<Return>", self._belge_enter)
        self.tablo.bind("<KP_Enter>", self._belge_enter)
        if kredi_var:
            from kredi_erisim_ui import KrediIslemCubugu

            yalniz_kredi = bool(self._borc_kapsami and self._borc_kapsami.get("satir") == go.KREDI)
            self._kredi_cubuk = KrediIslemCubugu(
                self._kredi_bar, self.tablo, self._kredi_kaynagi, gecmis_fn=self._kredi_gecmis_kapsami,
                cift_tik=False, enter=False, karma=not yalniz_kredi,
                bos_mesaj="İşlem için listeden bir kredi taksidi seçin.",
            )
            self._kredi_cubuk.pack(side="left", fill="x")
            if not yalniz_kredi:
                self._kredi_cubuk.mesaj("Kredi taksidi seçildiğinde kullanılabilir.")
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Configure>", self._pencere_sar, add="+")
        self.protocol("WM_DELETE_WINDOW", self._kapat)
        if self._cari_bakiye_liste:
            self._bos_lbl = tk.Label(
                orta, text="", bg=BEYAZ, fg=PASIF, font=FONT_UI,
            )
            # Tablo boşken ortada gösterilir (_satirlari_doldur)
        if self._liste_turu == LISTE_CARI_BAKIYE:
            self._valor_yukle()

    def _kredi_kaynagi(self, iid):
        k = self._iid_kalem.get(iid)
        if not k or not _kredi_kalemi_mi(k):
            return None
        if not k.get("taksit_id"):
            return {"hata": "Bu kredi satırının taksit kimliği yok.", "belge_no": k.get("belge_no"),
                    "tutar": k.get("tutar"), "tur": k.get("kaynak")}
        from kredi_erisim_ui import kaynak_taksit

        return kaynak_taksit(k["taksit_id"], k.get("kredi_id"), odenebilir=not k.get("odenmis"))

    def _kredi_gecmis_kapsami(self) -> dict:
        from datetime import timedelta

        kapsam = self._borc_kapsami or {}
        d = kapsam.get("tarih") or self._rapor_tarihi()
        sutun = kapsam.get("sutun") or "ay1"
        if sutun == "bugun":
            return {"bas": go.ay_araliklari(d)["ay1"][0], "bit": d}
        if sutun == "gecikmis":
            return {"bit": d - timedelta(days=1)}
        if sutun in ("ay1", "ay2", "ay3"):
            bas, bit = go.ay_araliklari(d)[sutun]
            return {"bas": bas, "bit": bit}
        if sutun == "plan_uc":
            ar = go.ay_araliklari(d)
            return {"bas": ar["ay1"][0], "bit": ar["ay3"][1]}
        return {}

    def _kredi_mesaji(self, metin: str) -> None:
        if self._kredi_cubuk is not None:
            self._kredi_cubuk.mesaj(metin)

    def _borc_kapsamindan(self, sonuc: dict):
        from database.session_manager import oturum

        kapsam = self._borc_kapsami
        if tuple(kapsam["firma"]) != (oturum.company_id, oturum.db_path):
            return [], "Firma değişti; ayrıntıyı yeniden açın."
        if sonuc.get("tarih") != kapsam["tarih"] or sonuc.get("sube_id") != kapsam.get("sube_id"):
            return None
        bolum = sonuc.get("borc") or {}
        if bolum.get("durum") in (go.HATA, go.YETKISIZ):
            return [], bolum.get("mesaj") or "Ödeme yükü yüklenemedi."
        if "kalemler" not in bolum:
            return None
        d, sutun, satir = kapsam["tarih"], kapsam["sutun"], kapsam.get("satir")
        kalemler = bolum.get("kalemler") or []
        if satir is not None:
            kalemler = [x for x in kalemler if x.get("satir") == satir]
        if sutun == "plan_uc":
            plan = [x for x in kalemler if not x["gercek_borc"]]
            acik = [x for s in ("ay1", "ay2", "ay3") for x in go.sutun_kalemleri(plan, d, s)]
        else:
            acik = go.sutun_kalemleri(kalemler, d, sutun)
        if kapsam.get("odenmis"):
            odenmis = go.sutun_kalemleri(bolum.get("odenmis_kredi_kalemleri") or [], d, sutun, yalniz_acik=False)
            return acik, None, odenmis
        return acik, None

    def _odeme_uyarilarini_yaz(self, uyarilar) -> None:
        """Ödeme raporundaki tutarsızlıkları ayrıntıda da göster."""
        ilgili = [str(u) for u in uyarilar if "İnceleyin" in str(u) or "Dağıtım tutarsız" in str(u)]
        metin = "\n".join(ilgili)
        lbl = getattr(self, "_odeme_uyari_lbl", None)
        if lbl is None:
            if not metin:
                return
            lbl = tk.Label(self, text=metin, bg=ACIK_BG, fg=UYARI, font=FONT_KUCUK,
                           justify="left", wraplength=900)
            lbl.pack(side="bottom", anchor="w", padx=14)
            self._odeme_uyari_lbl = lbl
        else:
            lbl.configure(text=metin)

    def _geometri_ayarla(self) -> None:
        """İlk açılışta kritik sütunlar (tür, no, tarih, saat, cari, tutar) sığsın."""
        try:
            self.update_idletasks()
            sw = int(self.winfo_screenwidth() or 1280)
            sh = int(self.winfo_screenheight() or 800)
        except tk.TclError:
            sw, sh = 1280, 800
        # Kritik 6 sütun ≈ 110+118+82+78+148+100 + kenarlık ≈ 720; ikinciller için pay
        gen = max(900, min(1220, int(sw * 0.85)))
        yuk = max(420, min(640, int(sh * 0.62)))
        self.geometry(f"{gen}x{yuk}")
        try:
            self.lift()
        except tk.TclError:
            pass

    def _pencere_sar(self, event=None):
        if event is not None and event.widget is not self:
            return
        try:
            gen = max(400, int(self.winfo_width()) - 40)
            if self._kredi_cubuk is not None and self._ozet_lbl is not None:
                self._ozet_lbl.configure(wraplength=gen)
            if self._aciklama_lbl is None:
                return
            self._aciklama_lbl.configure(wraplength=gen)
        except tk.TclError:
            pass

    def _likit_ayirt_kolonlari_ac(self) -> None:
        """Eski kolon kaydı yeni ayırt edici sütunları gizlemesin. Kullanıcı sonradan kapatabilir."""
        kayitli: set[str] = set()
        yol = ayrinti_ayar_dosyasi(self._tablo_anahtari)
        if yol.exists():
            try:
                kayitli = set((json.loads(yol.read_text(encoding="utf-8")).get("kolonlar") or {}))
            except (OSError, json.JSONDecodeError):
                kayitli = set()
        for kod in ("hesap_bakiye", "likit_katki"):
            cfg = self._ayar.setdefault("kolonlar", {}).setdefault(kod, {})
            if kod not in kayitli:
                cfg["gorunur"] = True

    def _gorunen_sira(self) -> list[str]:
        kolonlar = self._ayar.get("kolonlar") or {}
        sira = []
        izinli = {k[0] for k in self._kolon_tanimi}
        for kod in self._ayar.get("sira") or [k[0] for k in self._kolon_tanimi]:
            if kod not in izinli:
                continue
            cfg = kolonlar.get(kod) or {}
            if kod == "tahsilat_hesabi" and not tahsilat_hesabi_listesi_mi(self._baslik):
                continue
            if kod in AYRINTI_ZORUNLU or bool(cfg.get("gorunur", True)):
                sira.append(kod)
        if not sira:
            sira = [k for k, *_ in self._kolon_tanimi if k in AYRINTI_ZORUNLU]
        return sira

    def _kalan_tutar_mi(self) -> bool:
        """Tutar zaten açık kalansa sütun brüt borç gibi adlandırılmaz."""
        from decimal import Decimal

        kalemler = [k for k in getattr(self, "_kalemler", []) if not k.get("odenmis")]
        if not kalemler:
            return False
        for k in kalemler:
            if k.get("acik_kalan_tutar") is None:
                return False
            try:
                if Decimal(str(k.get("tutar") or 0)) != Decimal(str(k.get("acik_kalan_tutar") or 0)):
                    return False
            except Exception:
                return False
        return True

    def _tutar_baslik_metni(self) -> str:
        if self._cari_bakiye_liste:
            baslik = "Bakiye"
        elif self._kalan_tutar_mi():
            baslik = "Açık kalan"
        else:
            baslik = "Tutar"
        if self._tutar_yon == "desc":
            return f"{baslik} ▼"
        if self._tutar_yon == "asc":
            return f"{baslik} ▲"
        return baslik

    def _kolon_basligi(self, kod, baslik):
        if self._cari_bakiye_liste:
            return {
                "belge_no": "Cari Kodu",
                "cari": "Ünvan",
                "tarih": "Bakiye Tarihi",
                "tutar": "Bakiye",
                "yontem": "Yön",
            }.get(kod, baslik)
        return baslik

    def _kolonlari_uygula(self) -> None:
        kolonlar = self._ayar.setdefault("kolonlar", {})
        for kod, baslik, genislik, hiza, gorunur in self._kolon_tanimi:
            cfg = kolonlar.setdefault(kod, {"baslik": baslik, "genislik": genislik, "gorunur": gorunur})
            try:
                w = int(cfg.get("genislik", genislik))
            except (TypeError, ValueError):
                w = genislik
            stretch = kod in ("cari", "aciklama", "yontem")
            min_w = 90 if kod == "tutar" else (160 if kod == "yontem" else (64 if kod in ("tarih", "islem_saati") else 56))
            metin = self._tutar_baslik_metni() if kod == "tutar" else self._kolon_basligi(kod, baslik)
            if kod == "tutar":
                komut = self._tutar_sirala
            elif kod == "yontem":
                komut = self._yontem_sirala
            elif kod == "vade":
                komut = self._vade_sirala
                metin = "Vade / Ödeme tarihi"
            elif kod == "tahsilat_hesabi":
                komut = self._hesap_sirala
            elif kod == "valor_gun":
                komut = self._valor_sirala
            elif kod in ("tarih", "islem_saati") and self._zaman_listesi:
                komut = self._zaman_sirala
            else:
                komut = ""
            self.tablo.heading(kod, text=metin, anchor=hiza, command=komut)
            if kod == "tahsilat_hesabi":
                min_w = 110
            self.tablo.column(kod, width=max(40, min(w, 600)), minwidth=min_w, anchor=hiza,
                              stretch=stretch or kod == "tahsilat_hesabi")
        self.tablo["displaycolumns"] = self._gorunen_sira()

    def _satir_sozluk(self, k: dict) -> dict:
        aciklama = k.get("aciklama") or ""
        if k.get("tahmini") and "tahmini" not in aciklama:
            aciklama = (aciklama + " · tahmini").strip(" ·")
        vade = _tarih_tr(k.get("vade")) or ("Vadesiz" if "vade" in k and k.get("satir") else "")
        kapanan = k.get("kapanan_tutar")
        acik = k.get("acik_kalan_tutar")
        yontem = k.get("yontem", "")
        if (
            self._odeme_listesi_mi(self._baslik)
            and not k.get("odenmis")
            and k.get("vade") is not None
            and k.get("vade") < self._rapor_tarihi()
            and go.odeme_acik_tutari(k) > 0
        ):
            yontem = "Gecikmiş"
        kaynak_bilgi = {}
        if getattr(self, "_kolon_turu", None) == KOLON_SATIS_ISLEM and k.get("belge_turu") == "satis":
            kaynak_bilgi = self._satis_kaynak.get(int(k.get("belge_id") or 0)) or {}
        return {
            "satisi_giren": kaynak_bilgi.get("kullanici", ""),
            "kayit_kaynagi": kaynak_bilgi.get("kaynak", ""),
            "kayit_cihazi": kaynak_bilgi.get("cihaz", ""),
            "kaynak": k.get("kaynak", ""),
            "belge_no": k.get("belge_no", ""),
            "tarih": _tarih_tr(k.get("tarih")),
            "islem_saati": _islem_saati_goster(k.get("islem_saati")),
            "valor_gun": self._valor_metni(k),
            "cari": k.get("cari", ""),
            "tahsilat_hesabi": tahsilat_hesabi_metni(k),
            "tutar": para_tr(k.get("tutar")),
            "kapanan_tutar": para_tr(kapanan) if kapanan is not None else "—",
            "acik_kalan_tutar": para_tr(acik) if acik is not None else "—",
            "vade": vade,
            "yontem": yontem,
            "aciklama": aciklama,
            "hesap_bakiye": para_tr(k["hesap_bakiye"]) if k.get("hesap_bakiye") is not None else "—",
            "likit_katki": para_tr(k["likit_katki"]) if k.get("likit_katki") is not None else "—",
        }

    def _satir_degerleri(self, k: dict) -> tuple:
        soz = self._satir_sozluk(k)
        return tuple(soz.get(kod, "") for kod, *_ in self._kolon_tanimi)

    def _csv_sira(self) -> list[str]:
        bilinen = {k for k, *_ in self._kolon_tanimi}
        sira = [k for k in (self._ayar.get("sira") or []) if k in bilinen]
        for k, *_ in self._kolon_tanimi:
            if k not in sira:
                sira.append(k)
        if not tahsilat_hesabi_listesi_mi(self._baslik):
            sira = [k for k in sira if k != "tahsilat_hesabi"]
        ekran_ozel = {k for k, *_ in SATIS_KAYNAK_KOLONLARI}
        return [k for k in sira if k not in ekran_ozel]

    def _satis_kaynaklarini_yukle(self) -> None:
        if getattr(self, "_kolon_turu", None) != KOLON_SATIS_ISLEM:
            return
        eksik = {int(k["belge_id"]) for k in getattr(self, "_tum_kalemler", self._kalemler)
                 if k.get("belge_turu") == "satis" and k.get("belge_id")} - set(self._satis_kaynak)
        if not eksik:
            return
        from database.kayit_kaynagi import satis_kaynaklari

        try:
            self._satis_kaynak.update(satis_kaynaklari(eksik))
        except Exception:
            pass

    def _satirlar(self) -> list[tuple]:
        sira = self._csv_sira()
        return [tuple(self._satir_sozluk(k).get(c, "") for c in sira) for k in self._kalemler]

    def _arama_uygula(self) -> None:
        try:
            self._arama_metni = self._arama.get()
        except tk.TclError:
            return
        self._sirala_ve_doldur()

    def _arama_temizle(self) -> None:
        try:
            self._arama.delete(0, "end")
        except tk.TclError:
            return
        self._arama_metni = ""
        self._sirala_ve_doldur()

    def _odenmis_gorunum_degisti(self) -> None:
        acik = list(getattr(self, "_acik_kalemler", self._tum_kalemler))
        if getattr(self, "_odenmis_goster", None) is not None and self._odenmis_goster.get():
            self._tum_kalemler = acik + list(getattr(self, "_odenmis_kalemler", []) or [])
        else:
            self._tum_kalemler = acik
        self._sirala_ve_doldur()
        self._ozet_guncelle()

    def _filtreli_kalemler(self) -> list[dict]:
        from database.turkce_normalize import turkce_normalize

        kaynak = list(getattr(self, "_tum_kalemler", self._kalemler))
        q_ham = (getattr(self, "_arama_metni", "") or "").strip()
        if not q_ham:
            return kaynak
        q = turkce_normalize(q_ham)
        out = []
        for k in kaynak:
            if self._cari_bakiye_liste:
                # İsim / ünvan (+ kod) kısmi arama; Türkçe İ/i I/ı
                metin = turkce_normalize(
                    f"{k.get('cari') or ''} {k.get('cari_kodu') or k.get('belge_no') or ''}"
                )
            else:
                soz = self._satir_sozluk(k)
                kodlar = " ".join(h.get("kod") or "" for h in k.get("tahsilat_hesaplari") or [])
                metin = turkce_normalize(
                    " ".join(str(soz.get(kod) or "") for kod, *_ in self._kolon_tanimi) + " " + kodlar
                )
            if q in metin:
                out.append(k)
        return out

    def _secim_anahtari(self, k: dict):
        if _kredi_kalemi_mi(k) and k.get("taksit_id"):
            return ("kredi_taksit", k.get("kredi_id"), k.get("taksit_id"))
        if getattr(self, "_zaman_listesi", False):
            from database.islem_siralama import kalem_kimligi

            kimlik = kalem_kimligi(k)
            if kimlik[1] is not None:
                return kimlik
        return (k.get("belge_turu"), k.get("belge_id"), k.get("belge_no"))

    @staticmethod
    def _odeme_listesi_mi(baslik: str) -> bool:
        b = (baslik or "").casefold()
        return any(
            x in b
            for x in (
                "ödenecek",
                "odenecek",
                "ödeme",
                "odeme",
                "vadesi geçmiş",
                "vadesiz",
                "taksit",
            )
        )

    @staticmethod
    def _vade_sira_anahtar(k: dict):
        from datetime import date as _date

        v = k.get("vade")
        if v is None:
            return (1, _date.max, "", (k.get("cari") or "").casefold(), k.get("belge_no") or "")
        saat = k.get("islem_saati") or ""
        return (0, v, 0 if saat else 1, saat, k.get("id") or 0, (k.get("cari") or "").casefold(), k.get("belge_no") or "")

    def _zaman_etkin_mi(self) -> bool:
        return self._zaman_listesi and not any(
            (self._valor_yon, self._yontem_yon, self._hesap_yon, self._tutar_yon, self._vade_yon))

    def _zaman_sirala(self) -> None:
        """Tarih ve İşlem Saati birlikte sıralanır; başka sütundan dönüşte en yeni üstte."""
        if self._zaman_etkin_mi():
            self._zaman_yon = "asc" if self._zaman_yon == "desc" else "desc"
        else:
            self._zaman_yon = "desc"
        self._valor_yon = self._tutar_yon = self._yontem_yon = self._vade_yon = self._hesap_yon = None
        self._sirala_ve_doldur()

    def _sirala_ve_doldur(self) -> None:
        self._satis_kaynaklarini_yukle()
        secili = None
        kaydir = (0.0, 1.0)
        try:
            sec = self.tablo.selection()
            if sec:
                eski = self._iid_kalem.get(sec[0])
                if eski:
                    secili = self._secim_anahtari(eski)
            kaydir = self.tablo.yview()
        except tk.TclError:
            pass
        self._kalemler = self._filtreli_kalemler()
        if self._zaman_listesi:
            from database.islem_siralama import kalemleri_sirala

            # Diğer sütun sıralarında eşit değerler de kararlı tarih/saat sırasını korur.
            self._kalemler = kalemleri_sirala(
                self._kalemler, azalan=self._zaman_yon == "desc" or not self._zaman_etkin_mi())
        if self._valor_yon:
            from database.valor_gun_service import sirala

            self._kalemler = sirala(self._kalemler, self._valor_kaydi, azalan=self._valor_yon == "desc")
        elif self._yontem_yon:
            self._kalemler.sort(
                key=lambda k: (k.get("yontem") or "").casefold(),
                reverse=self._yontem_yon == "desc",
            )
        elif self._hesap_yon:
            self._kalemler.sort(key=lambda k: tahsilat_hesabi_metni(k).casefold(), reverse=self._hesap_yon == "desc")
        elif self._tutar_yon == "desc":
            self._kalemler.sort(key=lambda k: Decimal(str(k.get("tutar") or 0)), reverse=True)
        elif self._tutar_yon == "asc":
            self._kalemler.sort(key=lambda k: Decimal(str(k.get("tutar") or 0)))
        elif self._vade_yon:
            self._kalemler.sort(
                key=self._vade_sira_anahtar,
                reverse=self._vade_yon == "desc",
            )
        self._satirlari_doldur()
        if getattr(self, "_kredi_cubuk", None) is not None:
            try:
                self.tablo.yview_moveto(kaydir[0])
                if secili is not None:
                    for iid, k in self._iid_kalem.items():
                        if self._secim_anahtari(k) == secili:
                            self.tablo.selection_set(iid)
                            self.tablo.focus(iid)
                            break
                self._kredi_cubuk.guncelle()
            except tk.TclError:
                pass
        elif secili is not None:
            for iid, k in self._iid_kalem.items():
                if self._secim_anahtari(k) == secili:
                    try:
                        self.tablo.selection_set(iid)
                        self.tablo.focus(iid)
                        if self._zaman_listesi and kaydir[0] <= 0.0:
                            self.tablo.yview_moveto(0)
                        else:
                            self.tablo.see(iid)
                    except tk.TclError:
                        pass
                    break
        else:
            try:
                self.tablo.yview_moveto(kaydir[0])
            except tk.TclError:
                pass
        try:
            if self._zaman_listesi:
                zok = ""
                if self._zaman_etkin_mi():
                    zok = " ▼" if self._zaman_yon == "desc" else " ▲"
                for kod in ("tarih", "islem_saati"):
                    self.tablo.heading(kod, text=f"{AYRINTI_META[kod][0]}{zok}", command=self._zaman_sirala)
            ok = " ▲" if self._yontem_yon == "asc" else (" ▼" if self._yontem_yon == "desc" else "")
            self.tablo.heading("yontem", text=f"Yöntem{ok}", command=self._yontem_sirala)
            self.tablo.heading("tutar", text=self._tutar_baslik_metni(), command=self._tutar_sirala)
            vok = " ▲" if self._vade_yon == "asc" else (" ▼" if self._vade_yon == "desc" else "")
            self.tablo.heading("vade", text=f"Vade / Ödeme tarihi{vok}", command=self._vade_sirala)
            if tahsilat_hesabi_listesi_mi(self._baslik):
                hok = " ▲" if self._hesap_yon == "asc" else (" ▼" if self._hesap_yon == "desc" else "")
                self.tablo.heading("tahsilat_hesabi", text=f"Tahsilat hesabı{hok}", command=self._hesap_sirala)
            if self._liste_turu == LISTE_CARI_BAKIYE:
                gok = " ▲" if self._valor_yon == "asc" else (" ▼" if self._valor_yon == "desc" else "")
                self.tablo.heading("valor_gun", text=f"Valör Gün{gok}", command=self._valor_sirala)
        except tk.TclError:
            pass
        self._ozet_guncelle()

    def _valor_sirala(self) -> None:
        self._tutar_yon = self._yontem_yon = self._vade_yon = self._hesap_yon = None
        self._valor_yon = "asc" if self._valor_yon == "desc" else "desc"
        self._sirala_ve_doldur()

    def _valor_kaydi(self, k: dict) -> dict | None:
        cid = k.get("cari_id")
        return self._valor.get(int(cid)) if cid else None

    def _valor_metni(self, k: dict) -> str:
        if self._liste_turu != LISTE_CARI_BAKIYE:
            return ""
        v = self._valor_kaydi(k)
        if v is None:
            return "…" if k.get("cari_id") else "—"
        return v["metin"]

    def _valor_yukle(self, *, taze: bool = False) -> None:
        """Cari bakiye satırlarının Valör Gün değerlerini arka planda toplu okur."""
        from database.valor_gun_service import HESAPLANAMADI, sunum, toplu_valor_gun
        from ui_bg import arka_planda

        bakiyeler: dict[int, Decimal] = {}
        tarihler = set()
        for k in self._acik_kalemler:
            if not k.get("cari_id"):
                continue
            tutar = Decimal(str(k.get("tutar") or 0))
            yon = k.get("yontem")
            if yon not in ("A", "B"):
                yon = "A" if (k.get("kaynak") in (go.TEDARIKCI_ACIK_ALACAK, go.MUSTERI_ALACAK)
                              or self._baslik.startswith(("Müşteri alacakları", "Tedarikçi alacakları",
                                                          "Tedarikçi açık alacağı"))) else "B"
            bakiyeler[int(k["cari_id"])] = -tutar if yon == "A" else tutar
            if isinstance(k.get("tarih"), date):
                tarihler.add(k["tarih"])
        self._valor_jeton += 1
        jeton = self._valor_jeton
        self._valor = {}
        if not bakiyeler:
            return
        referans = max(tarihler) if tarihler else date.today()
        firma = (oturum.company_id, oturum.db_path)

        def _guncel():
            try:
                return (jeton == self._valor_jeton and self.winfo_exists()
                        and firma == (oturum.company_id, oturum.db_path))
            except tk.TclError:
                return False

        def _geldi(sonuc):
            if _guncel():
                self._valor = sonuc
                self._sirala_ve_doldur()

        def _hata(hata):
            import logging

            logging.getLogger("giris_paneli").error("Valör Gün hesaplanamadı: %s", hata)
            if _guncel():
                self._valor = {}
                for cid, bak in bakiyeler.items():
                    v = sunum(None, bak, referans)
                    v.update(metin=HESAPLANAMADI, sebep=f"Valör hesabı yapılamadı: {hata}")
                    self._valor[cid] = v
                self._sirala_ve_doldur()

        def _is():
            if taze:
                from database.valor_gun_service import onbellegi_temizle

                onbellegi_temizle()
            return toplu_valor_gun(bakiyeler, rapor_tarihi=referans)

        arka_planda(self, _is,
                    on_ok=_geldi, on_err=_hata)

    def _valor_ayrintisi(self) -> None:
        k = self._secili_kalem()
        if not k:
            messagebox.showinfo("Valör Gün", "Ayrıntı için bir cari satırı seçin.", parent=self)
            return
        from valor_gun_ui import ValorGunAyrintiDialog

        ValorGunAyrintiDialog(self, f"{k.get('cari_kodu') or ''} {k.get('cari') or ''}".strip(),
                              self._valor_kaydi(k))

    def _tutar_sirala(self) -> None:
        self._valor_yon = None
        self._yontem_yon = None
        self._vade_yon = None
        self._hesap_yon = None
        self._tutar_yon = "asc" if self._tutar_yon == "desc" else "desc"
        self._sirala_ve_doldur()

    def _yontem_sirala(self) -> None:
        self._valor_yon = None
        self._tutar_yon = None
        self._vade_yon = None
        self._hesap_yon = None
        self._yontem_yon = "desc" if self._yontem_yon == "asc" else "asc"
        self._sirala_ve_doldur()

    def _vade_sirala(self) -> None:
        self._valor_yon = None
        self._tutar_yon = None
        self._yontem_yon = None
        self._hesap_yon = None
        self._vade_yon = "desc" if self._vade_yon == "asc" else "asc"
        self._sirala_ve_doldur()

    def _hesap_sirala(self) -> None:
        self._valor_yon = None
        self._tutar_yon = None
        self._yontem_yon = None
        self._vade_yon = None
        self._hesap_yon = "desc" if self._hesap_yon == "asc" else "asc"
        self._sirala_ve_doldur()

    def _ipucu_kapat(self) -> None:
        if self._ipucu is not None:
            try:
                self._ipucu.destroy()
            except tk.TclError:
                pass
            self._ipucu = None

    def _hesap_ipucu(self, event) -> None:
        """Sütuna sığmayan tahsilat hesabı metninin tamamı imleç üstündeyken gösterilir."""
        satir, sutun = self.tablo.identify_row(event.y), self.tablo.identify_column(event.x)
        kod = self._gorunen_kolon_kodu(sutun)
        k = self._iid_kalem.get(satir)
        metin = tahsilat_hesabi_metni(k) if k is not None and kod == "tahsilat_hesabi" else ""
        ayrinti = False
        if kod == "valor_gun":
            from database.valor_gun_service import ACIKLAMA, ayrinti_metni

            metin = ayrinti_metni(self._valor_kaydi(k)) if k is not None else ACIKLAMA
            ayrinti = True
        elif kod == "islem_saati" and k is not None:
            from database.olay_zaman_service import zaman_aciklamasi

            metin = zaman_aciklamasi(k.get("zaman_bilgisi") or {"islem_saati": k.get("islem_saati")})
            ayrinti = True
        if metin == getattr(self, "_ipucu_metin", None) and (self._ipucu is not None or not metin):
            return
        self._ipucu_kapat()
        self._ipucu_metin = metin
        if not metin:
            return
        from tkinter import font as tkfont

        genislik = int(self.tablo.column(kod, "width"))
        yazi = ttk.Style(self.tablo).lookup(TABLO_STILI, "font") or "TkDefaultFont"
        if (not ayrinti and tkfont.Font(font=yazi).measure(metin) <= genislik - 8
                and len(k.get("tahsilat_hesaplari") or []) < 2):
            return
        self._ipucu = tk.Toplevel(self)
        self._ipucu.wm_overrideredirect(True)
        self._ipucu.wm_geometry(f"+{event.x_root + 12}+{event.y_root + 16}")
        tk.Label(self._ipucu, text=metin, bg="#FFFFE0", fg=KOYU_LACIVERT, relief="solid", bd=1,
                 font=FONT_KUCUK, justify="left", wraplength=460).pack()

    def _satirlari_doldur(self) -> None:
        self._iid_kalem.clear()
        for iid in self.tablo.get_children():
            self.tablo.delete(iid)
        for i, k in enumerate(self._kalemler):
            etiket = ["cift"] if i % 2 else []
            if k.get("tahmini"):
                etiket.append("tahmini")
            if k.get("odenmis"):
                etiket.append("odenmis")
            iid = self.tablo.insert("", "end", values=self._satir_degerleri(k), tags=tuple(etiket))
            self._iid_kalem[iid] = k
        if self._bos_lbl is not None:
            if self._kalemler:
                try:
                    self._bos_lbl.place_forget()
                except tk.TclError:
                    pass
            else:
                mesaj = (
                    "Eşleşen cari bulunamadı"
                    if (getattr(self, "_arama_metni", "") or "").strip()
                    else "Listelenecek cari yok"
                )
                try:
                    self._bos_lbl.configure(text=mesaj)
                    self._bos_lbl.place(relx=0.5, rely=0.45, anchor="center")
                except tk.TclError:
                    pass

    def _ozet_guncelle(self) -> None:
        if self._ozet_lbl is None:
            return
        try:
            if not self.winfo_exists():
                return
            # Ödenmiş satırlar açık borca katılmaz (tutar=0); üst kartla aynı açık toplam
            acik_kaynak = [
                k for k in self._kalemler if not k.get("odenmis")
            ]
            top_kap = _toplam_alan(self._kalemler, "kapanan_tutar")
            top_acik = _toplam_alan(acik_kaynak, "acik_kalan_tutar")
            if top_acik <= 0 and not any(k.get("acik_kalan_tutar") is not None for k in acik_kaynak):
                top_acik = _toplam(acik_kaynak)
            ek = ""
            if not self._cari_bakiye_liste and any(
                   k.get("kapanan_tutar") is not None or k.get("acik_kalan_tutar") is not None
                   for k in self._kalemler):
                ek = (
                    f" · Toplam Kapanan {para_tr(top_kap)} TL"
                    f" · Toplam Açık Kalan {para_tr(top_acik)} TL"
                    " · Açık kalan özet tutarıdır; kapanan tekrar düşülmez"
                )
            odenmis_n = sum(1 for k in self._kalemler if k.get("odenmis"))
            if odenmis_n:
                ek += f" · ödenmiş {sayi_tr(odenmis_n)} satır (açık toplama dahil değil)"
            belge_say = len({(k.get("belge_no") or "").strip() for k in self._kalemler if (k.get("belge_no") or "").strip()})
            arama_acik = bool((getattr(self, "_arama_metni", "") or "").strip())
            if self._cari_bakiye_liste:
                genel_n = len(getattr(self, "_tum_kalemler", self._kalemler) or [])
                genel_top = _toplam(getattr(self, "_tum_kalemler", self._kalemler) or [])
                if arama_acik:
                    bas = (
                        f"Arama sonucu: {sayi_tr(len(self._kalemler))} cari · "
                        f"toplam {para_tr(_toplam(acik_kaynak))} TL"
                        f"  |  Genel liste: {sayi_tr(genel_n)} cari · {para_tr(genel_top)} TL"
                    )
                else:
                    bas = (
                        f"{sayi_tr(len(self._kalemler))} cari · "
                        f"Genel toplam {para_tr(_toplam(acik_kaynak))} TL"
                    )
            elif getattr(self, "_odeme_kapsami", None) is not None:
                belgeler = set()
                for i, k in enumerate(self._kalemler):
                    kimlik = k.get("odeme_kimligi")
                    no = (k.get("belge_no") or "").strip()
                    if kimlik:
                        belgeler.add(tuple(kimlik))
                    elif no:
                        belgeler.add(("belge", no))
                    else:
                        belgeler.add(("satir", i))
                ad = self._odeme_kapsami.get("tur")
                etiket = "Toplam" if ad in (go.VIRMAN, go.MUS_TED) else "Ödeme toplamı"
                bas = (
                    f"{sayi_tr(len(self._kalemler))} satır · {sayi_tr(len(belgeler))} belge · "
                    f"{sayi_tr(len(belgeler))} ödeme/işlem · "
                    f"{etiket} {para_tr(_toplam(self._kalemler))} TL"
                )
                if arama_acik:
                    bas = (
                        f"Arama sonucu: {bas}  |  Genel liste: "
                        f"{para_tr(_toplam(getattr(self, '_tum_kalemler', self._kalemler) or []))} TL"
                    )
            elif self._likit_liste:
                kapsam = f"{sayi_tr(len(self._kalemler))} satır · {sayi_tr(belge_say)} belge"
                bas = (
                    f"{kapsam} · "
                    f"Likit varlığa dahil toplam {para_tr(_toplam(self._kalemler))} TL "
                    f"(Likit toplama dahil TL)"
                )
            else:
                kapsam = f"{sayi_tr(len(self._kalemler))} satır · {sayi_tr(belge_say)} belge"
                bas = (
                    f"{kapsam} · "
                    f"Açık toplam {para_tr(_toplam(acik_kaynak))} TL{ek}"
                )
            self._ozet_lbl.configure(text=bas)
        except tk.TclError:
            pass

    def kalemleri_yenile(
        self,
        kalemler: list[dict] | None,
        *,
        hata: str | None = None,
        odenmis_kalemler: list[dict] | None = None,
    ) -> None:
        """Evrak kaydı sonrası listeyi güncelle (pencere kapanmışsa no-op)."""
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if hata:
            self._kalemler = []
            self._sirala_ve_doldur()
            if self._ozet_lbl is not None:
                try:
                    self._ozet_lbl.configure(text=f"Yükleme hatası — {hata}")
                except tk.TclError:
                    pass
            if self._aciklama_lbl is not None:
                try:
                    self._aciklama_lbl.configure(text=hata, fg=UYARI)
                except tk.TclError:
                    pass
            import logging

            logging.getLogger("giris_paneli").error("Ayrıntı yükleme hatası (%s): %s", self._baslik, hata)
            return
        if odenmis_kalemler is not None:
            self._odenmis_kalemler = list(odenmis_kalemler)
        self._acik_kalemler = list(kalemler or [])
        if getattr(self, "_odenmis_goster", None) is not None and self._odenmis_goster.get():
            self._tum_kalemler = self._acik_kalemler + list(self._odenmis_kalemler or [])
        else:
            self._tum_kalemler = list(self._acik_kalemler)
        if self._liste_turu == LISTE_CARI_BAKIYE:
            self._valor_yukle(taze=True)
        self._sirala_ve_doldur()
        self._ozet_guncelle()

    def csv_kaydet(self) -> None:
        ad = "".join(c if c.isalnum() else "_" for c in self._baslik)[:60]
        yol = filedialog.asksaveasfilename(
            parent=self, defaultextension=".csv", initialfile=f"{ad}.csv", filetypes=[("CSV", "*.csv")]
        )
        if not yol:
            return
        sira = self._csv_sira()
        basliklar = {k: self._kolon_basligi(k, b) for k, b, *_ in self._kolon_tanimi}

        def _sayi(alan: str) -> str:
            return f"{_toplam_alan(self._kalemler, alan):.2f}"

        try:
            with open(yol, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow([basliklar[k] for k in sira])
                from database.islem_saati import saat_csv

                if self._likit_liste:
                    for k in self._kalemler:
                        soz = self._satir_sozluk(k)
                        for alan in ("tutar", "hesap_bakiye", "likit_katki", "kapanan_tutar", "acik_kalan_tutar"):
                            if k.get(alan) is not None:
                                soz[alan] = f"{Decimal(str(k[alan])):.2f}"
                        if "islem_saati" in soz:
                            soz["islem_saati"] = saat_csv(soz.get("islem_saati"))
                        w.writerow([soz.get(c, "") for c in sira])
                else:
                    for satir in self._satirlar():
                        hucreler = list(satir)
                        if "islem_saati" in sira:
                            i = sira.index("islem_saati")
                            if i < len(hucreler):
                                hucreler[i] = saat_csv(hucreler[i])
                        w.writerow(hucreler)
                toplam_satir = [""] * len(sira)
                toplam_satir[0] = "Likit varlığa dahil toplam" if self._likit_liste else "Toplam"
                if "tutar" in sira:
                    toplam_satir[sira.index("tutar")] = (
                        _sayi("tutar") if self._likit_liste else para_tr(_toplam(self._kalemler))
                    )
                if "likit_katki" in sira and self._likit_liste:
                    toplam_satir[sira.index("likit_katki")] = _sayi("likit_katki")
                if "hesap_bakiye" in sira and self._likit_liste:
                    toplam_satir[sira.index("hesap_bakiye")] = _sayi("hesap_bakiye")
                if "kapanan_tutar" in sira and not self._tedarikci_bakiye:
                    toplam_satir[sira.index("kapanan_tutar")] = (
                        _sayi("kapanan_tutar") if self._likit_liste else para_tr(
                            _toplam_alan(self._kalemler, "kapanan_tutar")
                        )
                    )
                if "acik_kalan_tutar" in sira:
                    toplam_satir[sira.index("acik_kalan_tutar")] = (
                        _sayi("acik_kalan_tutar") if self._likit_liste else para_tr(
                            _toplam_alan(self._kalemler, "acik_kalan_tutar")
                        )
                    )
                if "valor_gun" in sira:
                    toplam_satir[sira.index("valor_gun")] = "—"
                w.writerow(toplam_satir)
        except OSError as hata:
            messagebox.showerror("CSV", f"Dosya yazılamadı:\n{hata}", parent=self)
            return
        messagebox.showinfo("CSV", f"{len(self._kalemler)} kayıt kaydedildi.", parent=self)

    def _genislik_kaydet(self, _event=None) -> None:
        try:
            for kod, *_ in self._kolon_tanimi:
                self._ayar.setdefault("kolonlar", {}).setdefault(kod, {})["genislik"] = int(
                    self.tablo.column(kod, "width")
                )
            ayrinti_ayarlari_kaydet(self._tablo_anahtari, self._ayar, self._kolon_turu)
        except (tk.TclError, TypeError, ValueError):
            pass

    def _kapat(self) -> None:
        self._genislik_kaydet()
        self.destroy()

    def _kolon_ayarlari_ac(self) -> None:
        AyrintiKolonAyarDialog(self, self._ayar, on_uygula=self._ayar_uygula,
                               hesap_sutunu=tahsilat_hesabi_listesi_mi(self._baslik),
                               liste_turu=self._kolon_turu)

    def _ayar_uygula(self, ayarlar: dict) -> None:
        self._ayar = deepcopy(ayarlar)
        ayrinti_ayarlari_kaydet(self._tablo_anahtari, self._ayar, self._kolon_turu)
        self._kolonlari_uygula()
        self._sirala_ve_doldur()

    def _varsayilana_don(self) -> None:
        self._ayar = ayrinti_varsayilan_ayarlari(self._kolon_turu)
        ayrinti_ayarlari_kaydet(self._tablo_anahtari, self._ayar, self._kolon_turu)
        self._kolonlari_uygula()
        self._sirala_ve_doldur()

    def _baslik_sag_tik(self, event) -> None:
        if self.tablo.identify_region(event.x, event.y) != "heading":
            return
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Kolon Ayarları…", command=self._kolon_ayarlari_ac)
        menu.add_command(label="Varsayılana Dön", command=self._varsayilana_don)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _gorunen_kolon_kodu(self, col: str) -> str | None:
        """Treeview ``#n`` görünen sütun indeksini kolon anahtarına çevirir."""
        if not col or not col.startswith("#"):
            return None
        try:
            ix = int(col[1:]) - 1
        except ValueError:
            return None
        gorunen = self.tablo["displaycolumns"]
        if gorunen in ("#all", ("#all",)):
            gorunen = self.tablo["columns"]
        if ix < 0 or ix >= len(gorunen):
            return None
        return gorunen[ix]

    def _secili_kalem(self) -> dict | None:
        secim = self.tablo.selection()
        if not secim:
            return None
        return self._iid_kalem.get(secim[0])

    def _belge_tik_iptal(self) -> None:
        aid = self._belge_tik_after
        if aid is not None:
            try:
                self.after_cancel(aid)
            except (tk.TclError, ValueError):
                pass
            self._belge_tik_after = None

    def _belge_no_tik(self, event):
        """Belge/hesap sütununa tek tık → evrak aç (çift tıkla çakışmasın diye kısa gecikme)."""
        if self.tablo.identify_region(event.x, event.y) != "cell":
            return
        col = self.tablo.identify_column(event.x)
        row = self.tablo.identify_row(event.y)
        if not row or self._gorunen_kolon_kodu(col) != "belge_no":
            return
        self.tablo.selection_set(row)
        self._belge_tik_iptal()
        self._belge_tik_after = self.after(280, self._secili_belgeyi_ac)

    def _belge_cift_tik(self, event=None):
        self._belge_tik_iptal()
        if event is not None:
            try:
                if self.tablo.identify_region(event.x, event.y) != "cell":
                    return "break"
            except tk.TclError:
                return "break"
        self._secili_belgeyi_ac()
        return "break"

    def _belge_enter(self, _event=None):
        self._secili_belgeyi_ac()
        return "break"

    def _evrak_parent(self):
        panel = self._panel
        if panel is not None:
            app = getattr(panel, "app", None)
            if app is not None:
                return app
        try:
            return self.winfo_toplevel()
        except tk.TclError:
            return self

    def _secili_belgeyi_ac(self) -> None:
        if self._belge_aciliyor:
            return
        kalem = self._secili_kalem()
        if not kalem:
            messagebox.showinfo("Belge", "Lütfen açılacak satırı seçin.", parent=self)
            return
        if _kredi_kalemi_mi(kalem):
            if self._kredi_cubuk is not None:
                self._kredi_cubuk.calistir("ayrinti")
            else:
                from kredi_erisim_ui import islem_calistir

                islem_calistir(self, "ayrinti", self._kredi_kaynagi(self.tablo.selection()[0]))
            return
        hesap_id = kalem.get("hesap_id")
        belge_id = kalem.get("belge_id")
        belge_no = (kalem.get("belge_no") or "").strip()
        if not hesap_id and not belge_id and not belge_no:
            messagebox.showinfo("Belge", "Bu satırda açılabilir evrak yok.", parent=self)
            return
        self._belge_aciliyor = True
        parent = self._evrak_parent()
        try:
            if kalem.get("fis_tur") == "cari_bakiye" and kalem.get("cari_id"):
                from app import CariDialog
                from database.cari_service import CariService
                from database.giris_ozet_service import yetkiler

                if not yetkiler()["cari"]:
                    raise ValueError("Cari kartı görüntüleme yetkiniz yok.")
                cari = CariService.getir(int(kalem["cari_id"]))
                if cari is None:
                    raise ValueError("Cari kart bulunamadı.")
                dialog = CariDialog(parent, cari, cari_turu=cari.cari_turu or "Tedarikçi")
                self.wait_window(dialog)
                if dialog.result:
                    self._kayit_sonrasi_yenile()
                return
            if hesap_id:
                LikitHesapHareketDialog(parent, int(hesap_id), rapor_tarihi=self._rapor_tarihi())
                self._kayit_sonrasi_yenile()
                return
            if kalem.get("ekstre_id") and kalem.get("kart_id") and kalem.get("kesim"):
                from kk_ekstre_ui import KkEkstreDetayDialog

                kaynak = f"{int(kalem['kart_id'])}:{kalem['kesim'].isoformat()}"
                KkEkstreDetayDialog(parent, {"source_id": kaynak}, yenile_cb=self._kayit_sonrasi_yenile)
                return
            from belge_onizleme_ui import belge_id_ile_ac, hareket_belgeyi_ac

            kimlik = kalem.get("odeme_kimligi")
            kapsam = getattr(self, "_odeme_kapsami", None)
            if kapsam is not None:
                from database.session_manager import oturum

                if tuple(kapsam["firma"]) != (oturum.company_id, oturum.db_path):
                    raise ValueError("Firma değişti; ödeme ayrıntısını yeniden açın.")
            if kimlik:
                from database.database import get_session
                from database.models.finans import KasaMakbuzu, KrediKartiOdeme

                model = {"kasa_makbuzlari": KasaMakbuzu, "kredi_karti_odemeleri": KrediKartiOdeme}.get(kimlik[0])
                if model is not None:
                    with get_session() as s:
                        kayit = s.get(model, int(kimlik[1]))
                        if kayit is None or (kayit.belge_no or "").strip() != belge_no:
                            raise ValueError("Kaynak ödeme belgesi değişmiş veya bulunamadı. Raporu yenileyin.")
                        if model is KasaMakbuzu and kayit.makbuz_turu != "ODEME":
                            raise ValueError("Kaynak belge ödeme makbuzu değil.")

            acildi = False
            if belge_id:
                acildi = belge_id_ile_ac(
                    parent,
                    belge_id=int(belge_id),
                    belge_turu=kalem.get("belge_turu") or kalem.get("tur"),
                    kaynak=kalem.get("kaynak"),
                )
            if not acildi and belge_no:
                # Kimlik yoksa (diğer özet listeleri) mevcut numara eşlemesi
                tur_metin = (kalem.get("kaynak") or "").strip()
                if (kalem.get("tur") or "") == "satis" or tur_metin == "Satış faturası":
                    tur_metin = "Satış"
                elif (kalem.get("tur") or "") == "iade" or tur_metin == "Satış iadesi":
                    tur_metin = "Satış İadesi"
                acildi = hareket_belgeyi_ac(parent, tur_metin, belge_no)
            if not acildi:
                messagebox.showinfo(
                    "Belge",
                    f"{kalem.get('kaynak') or 'Kayıt'} / {belge_no or belge_id} için açılabilir evrak bulunamadı.",
                    parent=self,
                )
                return
            self._kayit_sonrasi_yenile()
        except ValueError as hata:
            messagebox.showerror("Belge açılamadı", str(hata), parent=self)
        except tk.TclError:
            pass
        finally:
            self._belge_aciliyor = False

    def _rapor_tarihi(self):
        panel = self._panel
        if panel is not None:
            try:
                d, _sube = panel._parametreler()
                return d
            except Exception:
                pass
        return date.today()

    def _kayit_sonrasi_yenile(self) -> None:
        """Evrak kapandıktan sonra panel + bu listeyi güncelle; pencere yoksa hata yok."""
        panel = self._panel
        if panel is None:
            return
        try:
            panel_var = panel.winfo_exists()
        except tk.TclError:
            panel_var = False
        if not panel_var:
            return
        try:
            d, sube = panel._parametreler()
        except Exception:
            try:
                panel.yenile(zorla=True)
            except Exception:
                pass
            return
        try:
            sonuc = go.ozet(d, sube, zorla=True, dahil=GIRIS_OZET_DAHIL)
        except Exception:
            try:
                panel.yenile(zorla=True)
            except Exception:
                pass
            return
        try:
            if panel.winfo_exists():
                panel._sonuc = sonuc
                panel._sayac = go.degisim_sayaci()
                try:
                    panel._imza = go.giris_degisim_imzasi()
                except Exception:
                    pass
                panel.bayat_lbl.configure(text="")
                panel._ciz(sonuc)
        except tk.TclError:
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        paket = self._kalemleri_sonuctan(sonuc)
        if paket is None:
            return
        if len(paket) == 3:
            kalemler, hata, odenmis = paket
        else:
            kalemler, hata = paket
            odenmis = None
        self.kalemleri_yenile(kalemler, hata=hata, odenmis_kalemler=odenmis)

    def _kalemleri_sonuctan(self, sonuc: dict):
        """Açık pencerenin kapsamına göre kalemleri yeniden seç (hesap kuralları aynı).

        Dönüş: ``(kalemler, hata)`` veya ``(kalemler, hata, odenmis)``; kapsam dışıysa None.
        """
        from database.session_manager import oturum

        baslik = self._baslik or ""
        yk = getattr(self, "_yenileme_kapsami", None)
        if yk is not None:
            if tuple(yk["firma"]) != (oturum.company_id, oturum.db_path):
                return [], "Firma değişti; ayrıntıyı yeniden açın."
            if sonuc.get("tarih") != yk["tarih"] or sonuc.get("sube_id") != yk.get("sube_id"):
                return None
            bolum = sonuc.get(yk["bolum"]) or {}
            if bolum.get("durum") in (go.HATA, go.YETKISIZ):
                return [], bolum.get("mesaj") or "Ayrıntı yüklenemedi."
            if bolum.get("yuklenmedi") or "kalemler" not in bolum and "gercek" not in bolum:
                return None
            try:
                liste = yenileme_kalemleri(bolum, yk)
                if baslik.startswith("Net satış"):
                    liste = net_satis_ayrinti_kalemleri(liste)
                return liste, None
            except Exception as hata:
                import logging

                logging.getLogger("giris_paneli").exception("Ayrıntı yenilenemedi (%s)", baslik)
                return [], str(hata)[:120]
        if getattr(self, "_borc_kapsami", None) is not None:
            try:
                return self._borc_kapsamindan(sonuc)
            except Exception as hata:
                import logging

                logging.getLogger("giris_paneli").exception("Borç ayrıntısı yenilenemedi (%s)", baslik)
                return [], str(hata)[:120]
        kapsam = getattr(self, "_odeme_kapsami", None)
        if kapsam is not None:
            if tuple(kapsam["firma"]) != (oturum.company_id, oturum.db_path):
                return [], "Firma değişti; ödeme ayrıntısını yeniden açın."
            try:
                if sonuc.get("tarih") != kapsam["tarih"] or sonuc.get("sube_id") != kapsam["sube_id"]:
                    sonuc = go.ozet(kapsam["tarih"], kapsam["sube_id"], zorla=True, dahil={"odeme"})
                bolum = sonuc.get("odeme") or {}
                if bolum.get("durum") in (go.HATA, go.YETKISIZ):
                    return [], bolum.get("mesaj") or "Ödeme özeti yüklenemedi."
                if bolum.get("yuklenmedi"):
                    return None
                ad = kapsam["tur"]
                if ad.startswith("Gerçek ödeme"):
                    liste = bolum.get("gercek_toplam")
                    if liste is None:
                        liste = bolum.get("gercek") or []
                elif ad == go.VIRMAN:
                    liste = bolum.get("virmanlar") or []
                elif ad == go.MUS_TED:
                    liste = bolum.get("mus_ted") or []
                elif ad == go.BELIRSIZ:
                    liste = [x for x in (bolum.get("kalemler") or []) if x.get("yontem") == go.BELIRSIZ]
                else:
                    liste = [x for x in (bolum.get("gercek") or []) if x.get("yontem") == ad]
                aralik = go.donemler(kapsam["tarih"])[kapsam["aralik"]]
                self._odeme_uyarilarini_yaz(bolum.get("uyarilar") or [])
                return [x for x in liste if go._icinde(x["tarih"], aralik)], None
            except Exception as hata:
                import logging

                logging.getLogger("giris_paneli").exception("Ödeme ayrıntısı yenilenemedi (%s)", baslik)
                return [], str(hata)[:120]
        try:
            if baslik.startswith("Net satış"):
                bolum = sonuc.get("satis") or {}
                if bolum.get("durum") == go.HATA:
                    return [], bolum.get("mesaj") or "Satış özeti yüklenemedi"
                d = sonuc["tarih"]
                dn = go.donemler(d)
                aralik = dn["bugun"] if "bugün" in baslik else dn["ay"]
                sec = [x for x in (bolum.get("kalemler") or []) if go._icinde(x["tarih"], aralik)]
                return net_satis_ayrinti_kalemleri(sec), None
            if baslik.startswith("Likit varlıklar"):
                bolum = sonuc.get("likit") or {}
                if bolum.get("durum") == go.HATA:
                    return [], bolum.get("mesaj") or "Likit varlıklar yüklenemedi"
                return list(bolum.get("kalemler") or []), None
            baslik_kf = baslik.casefold()
            if (
                "ödeme yükü" in baslik_kf or "odeme yuku" in baslik_kf
                or "ödenecek toplam" in baslik_kf or "aylık ödeme" in baslik_kf
            ):
                bolum = sonuc.get("borc") or {}
                if bolum.get("durum") == go.HATA:
                    return [], bolum.get("mesaj") or "Ödeme yükü yüklenemedi", []
                acik = go.sutun_kalemleri(bolum.get("kalemler") or [], sonuc["tarih"], "ay1")
                odenmis = go.sutun_kalemleri(
                    bolum.get("odenmis_kredi_kalemleri") or [], sonuc["tarih"], "ay1", yalniz_acik=False
                )
                return acik, None, odenmis
            bk = baslik.casefold()
            if (
                "tedarikçi" in bk or "tedarikci" in bk
                or "müşteri" in bk or "musteri" in bk
            ):
                bolum = sonuc.get("tedarikci_acik") or {}
                if bolum.get("durum") == go.HATA:
                    return [], bolum.get("mesaj") or "Cari bakiyeleri yüklenemedi"
                mus_borc = (bolum.get("musteri_borc") or {})
                mus_alacak = (bolum.get("musteri_alacak") or {})
                ted_alacak = (bolum.get("tedarikci_alacak") or bolum.get("acik_alacak") or {})
                ted_borc = (bolum.get("tedarikci_borc") or bolum.get("acik_borc") or {})
                if "müşteri borç" in bk or "musteri borc" in bk:
                    return list(mus_borc.get("kalemler") or []), None
                if "müşteri alacak" in bk or "musteri alacak" in bk:
                    return list(mus_alacak.get("kalemler") or []), None
                if "tedarikçi borç" in bk or "tedarikci borc" in bk or "açık borcu" in bk or "acik borcu" in bk:
                    return list(ted_borc.get("kalemler") or []), None
                if "tedarikçi alacak" in bk or "tedarikci alacak" in bk or "açık alacağı" in bk or "acik alacagi" in bk:
                    return list(ted_alacak.get("kalemler") or []), None
                return list(ted_alacak.get("kalemler") or bolum.get("kalemler") or []), None
        except Exception as hata:
            import logging

            logging.getLogger("giris_paneli").exception("Ayrıntı kalem yenileme (%s)", baslik)
            return [], str(hata)[:120]
        return None


class LikitHesapHareketDialog(tk.Toplevel):
    """Likit ayrıntı satırından kasa/mevduat hesabının hareketleri (salt okunur liste)."""

    def __init__(self, parent, hesap_id: int, *, rapor_tarihi: date | None = None):
        super().__init__(parent)
        self.transient(parent)
        self.geometry("760x480")
        self.minsize(560, 320)
        try:
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except Exception:
            pass
        from database.finans_service import FinansService

        hesap = FinansService.hesap_getir(int(hesap_id))
        if not hesap:
            messagebox.showerror("Hesap", f"Hesap bulunamadı (id={hesap_id}).", parent=parent)
            self.destroy()
            return
        pb = FinansService.hesap_pb(hesap)
        bak = FinansService.bakiye(hesap)
        pos_not = ""
        if (hesap.alt_hesap_turu or "").upper() == "POS":
            acik = FinansService.pos_aktif_alacak_ozeti(pos_hesap_id=int(hesap_id)).get("net") or 0
            katki = acik if Decimal(str(acik)) > 0 else 0
            pos_not = (
                f" · açık net POS {para_tr(acik)} · likit katkı {para_tr(katki)} "
                "(hareket bakiyesi ayrı)"
            )
        self.title(f"{hesap.hesap_adi} — hareketler")
        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(fill="x")
        tk.Label(
            ust,
            text=f"{hesap.hesap_adi} · bakiye {para_tr(bak)} {pb}{pos_not}",
            bg=LACIVERT,
            fg=BEYAZ,
            font=FONT_BOLUM,
        ).pack(side="left", padx=12, pady=8)
        tk.Frame(self, bg=SARI, height=3).pack(fill="x")
        if rapor_tarihi:
            tk.Label(
                self,
                text=f"Rapor tarihi {_tarih_tr(rapor_tarihi)} — canlı hesap hareketleri (son 300)",
                bg=ACIK_BG,
                fg=PASIF,
                font=FONT_KUCUK,
            ).pack(anchor="w", padx=12, pady=(6, 0))

        alt = tk.Frame(self, bg=ACIK_BG)
        alt.pack(side="bottom", fill="x", padx=12, pady=(0, 10))
        orta = tk.Frame(self, bg=BEYAZ)
        orta.pack(fill="both", expand=True, padx=12, pady=8)
        tablo = ttk.Treeview(
            orta,
            columns=("tarih", "islem_saati", "tur", "belge", "giris", "cikis", "aciklama"),
            show="headings",
            style=tablo_stili(self),
        )
        for kod, ad, gen in (
            ("tarih", "Tarih", 90),
            ("islem_saati", "İşlem Saati", 110),
            ("tur", "Hareket", 130),
            ("belge", "Belge", 120),
            ("giris", "Giriş", 100),
            ("cikis", "Çıkış", 100),
            ("aciklama", "Açıklama", 220),
        ):
            tablo.heading(kod, text=ad)
            tablo.column(kod, width=gen, anchor="e" if kod in ("giris", "cikis") else "w")
        kaydir = ttk.Scrollbar(orta, orient="vertical", command=tablo.yview)
        tablo.configure(yscrollcommand=kaydir.set)
        tablo.pack(side="left", fill="both", expand=True)
        kaydir.pack(side="right", fill="y")
        from kredi_erisim_ui import HareketKaynaklari, KrediIslemCubugu, bagla_yenileme, gorunum_koru

        kaynaklar = HareketKaynaklari(int(hesap_id))

        def _doldur():
            tablo.delete(*tablo.get_children())
            from database.islem_siralama import kayitlari_sirala, sinirli_hareketler

            try:
                hareketler, zamanlar = sinirli_hareketler(hesap_id=int(hesap_id), limit=300)
            except Exception:
                import logging

                logging.getLogger("giris_paneli").exception("Likit hesap hareket saatleri")
                zamanlar = {}
                hareketler = kayitlari_sirala(FinansService.hareketler(hesap_id=int(hesap_id), limit=300))
            for har in hareketler:
                isaret = FinansService.hareket_isareti(har.hareket_turu)
                giris = para_tr(har.tutar) if isaret > 0 else ""
                cikis = para_tr(har.tutar) if isaret < 0 else ""
                tablo.insert(
                    "",
                    "end",
                    iid=str(har.id),
                    values=(
                        _tarih_tr(har.tarih),
                        _islem_saati_goster((zamanlar.get(int(har.id)) or {}).get("islem_saati")),
                        har.hareket_turu or "",
                        har.belge_no or "",
                        giris,
                        cikis,
                        (har.aciklama or "")[:80],
                    ),
                )

        try:
            _doldur()
        except Exception as hata:
            import logging

            logging.getLogger("giris_paneli").exception("Likit hesap hareketleri (id=%s)", hesap_id)
            messagebox.showerror("Hareketler", f"Hareketler yüklenemedi:\n{hata}", parent=self)
        _buton(alt, "Kapat", self.destroy).pack(side="right")
        self.geometry("1100x560")
        self._kredi_cubuk = KrediIslemCubugu(alt, tablo, kaynaklar, karma=True)
        self._kredi_cubuk.pack(side="left")

        def _yenile():
            kaynaklar.yenile()
            gorunum_koru(tablo, _doldur)

        bagla_yenileme(self, _yenile, ad="likit_hareket")
        self.bind("<Escape>", lambda _e: self.destroy())


class AyrintiKolonAyarDialog(tk.Toplevel):
    """Ayrıntı tablosu kolon göster/gizle, genişlik ve sıra."""

    def __init__(self, parent, ayarlar: dict, *, on_uygula=None, hesap_sutunu: bool = False,
                 liste_turu: str = LISTE_ISLEM):
        super().__init__(parent)
        self._liste_turu = liste_turu
        self._kolon_tanimi = ayrinti_kolonlari(liste_turu)
        self.title("Kolon Ayarları")
        self.geometry("560x480")
        self.minsize(480, 360)
        self.transient(parent)
        try:
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except Exception:
            pass
        self._on_uygula = on_uygula
        self.ayarlar = deepcopy(ayarlar or ayrinti_varsayilan_ayarlari(self._liste_turu))
        self._vars: dict[str, tk.BooleanVar] = {}
        self._genislik: dict[str, tk.StringVar] = {}
        izinli = {k for k, *_ in self._kolon_tanimi}
        self._sira: list[str] = [k for k in (self.ayarlar.get("sira") or []) if k in izinli]
        for k, *_ in self._kolon_tanimi:
            if k not in self._sira:
                self._sira.append(k)

        govde = ttk.Frame(self, padding=10)
        govde.pack(fill="both", expand=True)
        ttk.Label(
            govde,
            text="Görünürlük, genişlik (px) ve sıra — bu tabloya özel saklanır",
            font=FONT_UI_BOLD,
        ).pack(anchor="w", pady=(0, 6))

        canvas = tk.Canvas(govde, highlightthickness=0)
        scroll = ttk.Scrollbar(govde, orient="vertical", command=canvas.yview)
        self._ic = ttk.Frame(canvas)
        self._ic.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self._ic, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self._hesap_sutunu = hesap_sutunu
        if not hesap_sutunu:
            self._sira = [k for k in self._sira if k != "tahsilat_hesabi"]
        self._basliklar = {k: b for k, b, *_ in self._kolon_tanimi}
        for anahtar, _baslik, varsayilan_w, _hiza, gorunur in self._kolon_tanimi:
            if anahtar == "tahsilat_hesabi" and not hesap_sutunu:
                continue
            cfg = (self.ayarlar.get("kolonlar") or {}).get(anahtar) or {}
            var = tk.BooleanVar(value=bool(cfg.get("gorunur", gorunur)))
            if anahtar in AYRINTI_ZORUNLU:
                var.set(True)
            self._vars[anahtar] = var
            self._genislik[anahtar] = tk.StringVar(value=str(cfg.get("genislik") or varsayilan_w))
        self._satirlari_ciz()

        alt = ttk.Frame(self, padding=10)
        alt.pack(fill="x")
        ttk.Button(alt, text="Varsayılana Dön", command=self._varsayilan).pack(side="left")
        ttk.Button(alt, text="Uygula", command=self._uygula).pack(side="right", padx=(6, 0))
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        self.grab_set()

    def _satirlari_ciz(self):
        for w in self._ic.winfo_children():
            w.destroy()
        for i, anahtar in enumerate(self._sira):
            satir = ttk.Frame(self._ic)
            satir.pack(fill="x", pady=2)
            cb = ttk.Checkbutton(satir, text=self._basliklar[anahtar], variable=self._vars[anahtar], width=28)
            cb.pack(side="left")
            if anahtar in AYRINTI_ZORUNLU:
                cb.state(["disabled"])
            ttk.Spinbox(
                satir, from_=40, to=600, increment=10, width=6, textvariable=self._genislik[anahtar]
            ).pack(side="left", padx=(6, 6))
            yukari = ttk.Button(satir, text="▲", width=3, command=lambda a=anahtar: self._tasi(a, -1))
            yukari.pack(side="left")
            asagi = ttk.Button(satir, text="▼", width=3, command=lambda a=anahtar: self._tasi(a, 1))
            asagi.pack(side="left", padx=(2, 0))
            if i == 0:
                yukari.state(["disabled"])
            if i == len(self._sira) - 1:
                asagi.state(["disabled"])

    def _tasi(self, anahtar: str, yon: int):
        i = self._sira.index(anahtar)
        j = i + yon
        if not 0 <= j < len(self._sira):
            return
        self._sira[i], self._sira[j] = self._sira[j], self._sira[i]
        self._satirlari_ciz()

    def _varsayilan(self):
        self.ayarlar = ayrinti_varsayilan_ayarlari(self._liste_turu)
        self._sira = [k for k, *_ in self._kolon_tanimi if self._hesap_sutunu or k != "tahsilat_hesabi"]
        for anahtar, _b, w, _h, g in self._kolon_tanimi:
            if anahtar not in self._vars:
                continue
            self._vars[anahtar].set(True if anahtar in AYRINTI_ZORUNLU else g)
            self._genislik[anahtar].set(str(w))
        self._satirlari_ciz()

    def _uygula(self):
        kolonlar = self.ayarlar.setdefault("kolonlar", {})
        varsayilan_w = {k: w for k, _b, w, *_ in self._kolon_tanimi}
        for anahtar, var in self._vars.items():
            cfg = kolonlar.setdefault(anahtar, {})
            cfg["gorunur"] = True if anahtar in AYRINTI_ZORUNLU else bool(var.get())
            try:
                w = int(str(self._genislik[anahtar].get()).strip())
            except (TypeError, ValueError):
                w = int(cfg.get("genislik") or varsayilan_w[anahtar])
            cfg["genislik"] = max(40, min(w, 600))
        # Tahsilat dışı listede gizli kalan sütun kayıttan düşmesin
        self.ayarlar["sira"] = list(self._sira) + (["tahsilat_hesabi"] if not self._hesap_sutunu else [])
        if self._on_uygula:
            self._on_uygula(self.ayarlar)
        self.destroy()


# ----------------------------------------------------------------------------- bölüm kutusu
class _Grup(tk.Frame):
    """İki iç paneli saran belirgin dış çerçeve."""

    def __init__(self, parent, baslik: str, *, kenar: str, baslik_bg: str, baslik_fg: str, zemin: str):
        super().__init__(parent, bg=zemin, highlightthickness=2, highlightbackground=kenar, highlightcolor=kenar)
        ust = tk.Frame(self, bg=baslik_bg)
        ust.pack(fill="x")
        tk.Label(ust, text=baslik, bg=baslik_bg, fg=baslik_fg, font=("Segoe UI", 10, "bold"),
                 anchor="w").pack(fill="x", padx=8, pady=4)
        self.ic = tk.Frame(self, bg=zemin)
        self.ic.pack(fill="both", expand=True, padx=8, pady=6)


class _Kutu(tk.Frame):
    def __init__(self, parent, baslik: str, *, serit: str = SARI, kenar: str = CIZGI, genislet=None):
        super().__init__(parent, bg=BEYAZ, highlightthickness=1, highlightbackground=kenar)
        serit_f = tk.Frame(self, bg=serit, height=3)
        serit_f.pack(fill="x")
        self.ust = tk.Frame(self, bg=BEYAZ)
        self.ust.pack(fill="x", padx=8, pady=(6, 2))
        self.baslik_lbl = tk.Label(self.ust, text=baslik, bg=BEYAZ, fg=LACIVERT, font=FONT_BOLUM)
        self.baslik_lbl.pack(side="left")
        self.durum_lbl = tk.Label(self.ust, text="", bg=BEYAZ, fg=PASIF, font=FONT_KUCUK)
        self.durum_lbl.pack(side="left", padx=8)
        self.sag = tk.Frame(self.ust, bg=BEYAZ)
        self.sag.pack(side="right")
        self.genislet_btn = None
        if genislet is not None:
            def _baslik_tik(e, kutu=self):
                if e.widget is kutu.genislet_btn:
                    return
                genislet(kutu)

            self.baslik_lbl.configure(cursor="hand2")
            self.baslik_lbl.bind("<Button-1>", _baslik_tik)
            self.ust.bind("<Button-1>", _baslik_tik)
            serit_f.bind("<Button-1>", lambda _e: genislet(self))
            self.genislet_btn = _buton(self.sag, "Büyüt", lambda: genislet(self))
            self.genislet_btn.pack(side="right")
            self.bind("<Button-1>", lambda e: genislet(self) if e.widget is self else None)
        self.govde = tk.Frame(self, bg=BEYAZ)
        self.govde.pack(fill="x", padx=6, pady=(0, 2))
        if genislet is not None:
            self.govde.bind("<Button-1>", lambda e: genislet(self) if e.widget is self.govde else None)
        self.not_f = tk.Frame(self, bg=BEYAZ)
        self.not_f.pack(fill="x", padx=6, pady=(0, 6))
        self._sarma = 0
        self.bind("<Configure>", self._sar)

    def _sar(self, e):
        # Kutu genişliği yerleşimden gelir; metin genişliği ondan küçük tutulur, aksi halde
        # <Configure> → wraplength → yeniden boyut döngüsü oluşur.
        gen = max(200, e.width - 34)
        if abs(gen - self._sarma) < 6:
            return
        self._sarma = gen
        for w in self.not_f.winfo_children():
            if isinstance(w, tk.Label):
                w.configure(wraplength=gen)

    def temizle(self):
        for f in (self.govde, self.not_f):
            for w in f.winfo_children():
                w.destroy()

    def durum(self, metin: str, renk=PASIF):
        self.durum_lbl.configure(text=metin, fg=renk)

    def mesaj(self, metin: str, renk=PASIF):
        tk.Label(self.govde, text=metin, bg=BEYAZ, fg=renk, font=FONT_UI, justify="left").pack(anchor="w", pady=8)

    def notlar(self, uyarilar=(), notlar=()):
        gen = self._sarma or max(200, self.winfo_width() - 34)
        for u in uyarilar:
            tk.Label(self.not_f, text="Uyarı: " + u, bg=BEYAZ, fg=UYARI, font=FONT_KUCUK, justify="left",
                     anchor="w", wraplength=gen).pack(fill="x", anchor="w")
        for n in notlar:
            tk.Label(self.not_f, text=n, bg=BEYAZ, fg=PASIF, font=FONT_KUCUK, justify="left", anchor="w",
                     wraplength=gen).pack(fill="x", anchor="w")


def _hucre_metni(h) -> str:
    return str(h.get("m", "") if isinstance(h, dict) else h)


_OLCU_FONT: dict[tuple, tkfont.Font] = {}


def _olcu_font(aile: str, boyut: int, agir: str) -> tkfont.Font:
    anahtar = (aile, int(boyut), agir)
    font = _OLCU_FONT.get(anahtar)
    if font is None:
        font = tkfont.Font(family=aile, size=int(boyut), weight=agir)
        _OLCU_FONT[anahtar] = font
    return font


def _sigdir_font(metin: str, azami: int, *, kalin: bool, tavan: int = 10, taban: int = 8):
    """Tutar sığsın diye yalnız bu yazının puntosunu küçültür. Metni kesmez."""
    aile = FONT_UI_BOLD[0]
    agir = "bold" if kalin else "normal"
    sinir = max(24, int(azami))
    secilen = taban
    for boyut in range(tavan, taban - 1, -1):
        try:
            olcu = _olcu_font(aile, boyut, agir)
            gen = olcu.measure(metin)
        except tk.TclError:
            _OLCU_FONT.clear()
            olcu = _olcu_font(aile, boyut, agir)
            gen = olcu.measure(metin)
        if gen <= sinir:
            secilen = boyut
            break
    return (aile, secilen, agir)


def _sutun_paylari(basliklar: list[str], genislik: int, *, etiket_genis: bool = False) -> list[int]:
    """Panel payına göre sütun. Adet/B-A dar, tutar kalanı paylaşır; panel büyütülmez."""
    n = len(basliklar)
    genislik = max(220, int(genislik))
    adet = [i for i in range(1, n) if "adet" in basliklar[i].lower() or "belge" in basliklar[i].lower()]
    ba = [i for i in range(n) if basliklar[i].strip().upper().replace(" ", "") in ("B/A", "B-A")]
    # Cari özet: Kalem | Tutar | B/A | Açıklama
    if n == 4 and ba and basliklar[1].strip().casefold() == "tutar":
        ba_w = 36
        tutar_w = max(88, min(120, int(genislik * 0.22)))
        acik_w = max(100, int(genislik * 0.34))
        etiket = max(88, genislik - tutar_w - ba_w - acik_w)
        return [etiket, tutar_w, ba_w, acik_w]
    # Ürün grubu: tutar sütunlarına yeterli alan, kalan ad sütununa (FIFO ile 3 tutar)
    if etiket_genis and n >= 3:
        tutar_ix = [i for i in range(1, n) if i not in adet and i not in ba]
        oran = 0.18 if len(tutar_ix) >= 3 else 0.24
        tutar_w = max(72 if len(tutar_ix) >= 3 else 92, min(118, int(genislik * oran)))
        adet_w = 36
        ba_w = 36
        etiket = max(96, genislik - tutar_w * len(tutar_ix) - adet_w * len(adet) - ba_w * len(ba))
        pay = [etiket]
        for i in range(1, n):
            if i in ba:
                pay.append(ba_w)
            elif i in adet:
                pay.append(adet_w)
            else:
                pay.append(tutar_w)
        return pay
    tutar = [i for i in range(1, n) if i not in adet and i not in ba]
    etiket = min(120, max(72, int(genislik * (0.40 if n <= 2 else 0.26))))
    adet_w = 34
    ba_w = 36
    kalan = genislik - etiket - adet_w * len(adet) - ba_w * len(ba)
    tutar_w = max(72, kalan // max(1, len(tutar)))
    toplam = etiket + adet_w * len(adet) + ba_w * len(ba) + tutar_w * len(tutar)
    if toplam > genislik:
        etiket = max(80, etiket - (toplam - genislik))
    pay = [etiket]
    for i in range(1, n):
        if i in ba:
            pay.append(ba_w)
        elif i in adet:
            pay.append(adet_w)
        else:
            pay.append(tutar_w)
    return pay


def _kisalt_tek_satir(metin: str, azami_px: int, yazi) -> str:
    """Sığmayan metni sonundan «…» ile kısalt; karakter sabiti kullanmaz."""
    metin = str(metin or "")
    if not metin:
        return ""
    try:
        if isinstance(yazi, tuple) and len(yazi) >= 2:
            aile = str(yazi[0])
            boyut = int(yazi[1])
            agir = str(yazi[2]) if len(yazi) > 2 else "normal"
            olcu = _olcu_font(aile, boyut, agir)
        else:
            olcu = tkfont.Font(font=yazi)
    except (tk.TclError, TypeError, ValueError):
        _OLCU_FONT.clear()
        try:
            olcu = _olcu_font(FONT_ALT[0], int(FONT_ALT[1]), "normal")
        except tk.TclError:
            olcu = tkfont.Font(family=FONT_ALT[0], size=FONT_ALT[1])
    sinir = max(16, int(azami_px))
    try:
        sigar = olcu.measure(metin) <= sinir
    except tk.TclError:
        _OLCU_FONT.clear()
        olcu = _olcu_font(FONT_ALT[0], int(FONT_ALT[1]), "normal")
        sigar = olcu.measure(metin) <= sinir
    if sigar:
        return metin
    ell = "…"
    ell_w = olcu.measure(ell)
    if ell_w >= sinir:
        return ell
    lo, hi = 0, len(metin)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if olcu.measure(metin[:mid] + ell) <= sinir:
            lo = mid
        else:
            hi = mid - 1
    return (metin[:lo] + ell) if lo > 0 else ell


def _ipucu_bagla(widget, metin: str) -> None:
    """Hover'da tam metin; kısaltılmış hücreler için."""
    metin = (metin or "").strip()
    if not metin:
        return
    durum: dict = {"tip": None}

    def goster(_e=None):
        if durum["tip"] is not None:
            return
        try:
            x = widget.winfo_rootx() + 8
            y = widget.winfo_rooty() + widget.winfo_height() + 2
        except tk.TclError:
            return
        tip = tk.Toplevel(widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(
            tip, text=metin, justify="left", bg="#1F2937", fg=BEYAZ,
            font=FONT_KUCUK, padx=8, pady=4, wraplength=360, relief="solid", bd=1,
        ).pack()
        durum["tip"] = tip

    def gizle(_e=None):
        tip = durum.get("tip")
        if tip is None:
            return
        try:
            tip.destroy()
        except tk.TclError:
            pass
        durum["tip"] = None

    widget.bind("<Enter>", goster, add="+")
    widget.bind("<Leave>", gizle, add="+")


def _sayisal_hucre_mi(h: dict, metin: str) -> bool:
    """Tutar/adet/yüzde hücreleri «…» ile kesilmez."""
    if h.get("sayi"):
        return True
    s = (metin or "").strip()
    if not s or s in ("—", "-", ""):
        return True
    # TL / % / sayısal görünüm
    if any(ch.isdigit() for ch in s) and (
        "TL" in s or "%" in s or "," in s or s.replace(".", "").replace(",", "").replace("-", "").isdigit()
    ):
        return True
    return False


def _tablo(
    parent,
    basliklar: list[str],
    satirlar: list[list],
    *,
    toplam_satirlari=(),
    ilk_gen=26,
    genislik=None,
    izgara: bool = False,
    tek_satir_etiket: bool = False,
    satir_yukseklik: int | None = None,
    hizalar: list[str] | None = None,
):
    """Etiket tablosu. Sabit satır yüksekliği; metin «…», tutar eksiksiz.

    ``izgara``: ince yatay/dikey hücre çizgileri.
    ``tek_satir_etiket``: metin sütunları kaydırmasız; sığmazsa sonundan «…» + ipucu.
    ``hizalar``: sütun bazında ``w`` / ``e`` / ``center`` (yoksa 0=sol, diğer=sağ).
    """
    del ilk_gen
    yuk = int(satir_yukseklik or SATIR_YUKSEKLIK)
    zemin = IZGARA if izgara else BEYAZ
    dis = tk.Frame(parent, bg=zemin)
    dis.pack(fill="x")
    t = tk.Frame(dis, bg=zemin)
    if izgara:
        t.pack(fill="x", padx=1, pady=1)
        # Dış çerçeve: ızgara zemini kenarda ince çizgi gibi görünür
        dis.configure(highlightthickness=1, highlightbackground=IZGARA)
    else:
        t.pack(fill="x")
    pay = _sutun_paylari(basliklar, int(genislik or 880), etiket_genis=tek_satir_etiket)
    t.columnconfigure(0, weight=1, minsize=pay[0])
    for i in range(1, len(basliklar)):
        t.columnconfigure(i, weight=0, minsize=pay[i])

    def _hiza(col: int) -> str:
        if hizalar and 0 <= col < len(hizalar):
            h = (hizalar[col] or "w").lower()
            if h in ("center", "centre", "c"):
                return "center"
            if h in ("e", "right", "east"):
                return "e"
            return "w"
        return "w" if col == 0 else "e"

    def _hucre_yerlestir(row: int, col: int, bg: str, olustur):
        if izgara:
            cer = tk.Frame(t, bg=zemin, height=yuk)
            cer.grid(row=row, column=col, sticky="nsew", padx=(0, 1), pady=(0, 1))
            cer.grid_propagate(False)
            cer.pack_propagate(False)
            ic = tk.Frame(cer, bg=bg, height=yuk)
            ic.pack(fill="both", expand=True)
            ic.pack_propagate(False)
            return olustur(ic)
        # İzgarasız: sabit yükseklik çerçevesi
        cer = tk.Frame(t, bg=bg, height=yuk)
        cer.grid(row=row, column=col, sticky="nsew")
        cer.grid_propagate(False)
        return olustur(cer)

    hucreler: list[dict] = []
    for c, b in enumerate(basliklar):
        tam_baslik = str(b).replace("\n", " · ")
        yazi_b = FONT_KUCUK
        goster_b = _kisalt_tek_satir(tam_baslik, pay[c] - 10, yazi_b) if tek_satir_etiket else tam_baslik
        hiza_c = _hiza(c)

        def _baslik_lbl(kap, *, _c=c, _g=goster_b, _tam=tam_baslik, _h=hiza_c):
            lbl = tk.Label(
                kap, text=_g, bg=LACIVERT, fg=BEYAZ, font=FONT_KUCUK,
                anchor=_h, padx=4, pady=0,
                justify="center" if _h == "center" else ("left" if _h == "w" else "right"),
                wraplength=0,
            )
            lbl._cin_hucre = kap.master.master if izgara else kap.master
            lbl.pack(fill="both", expand=True)
            if _g.endswith("…") and _tam:
                _ipucu_bagla(lbl, _tam)
            elif _tam != _g:
                _ipucu_bagla(lbl, _tam)
            return lbl

        lbl_b = _hucre_yerlestir(0, c, LACIVERT, _baslik_lbl)
        hucreler.append({
            "lbl": lbl_b, "baslik": True, "col": c, "ham": tam_baslik,
            "tek": tek_satir_etiket,
        })

    for r, satir in enumerate(satirlar, start=1):
        toplam = (r - 1) in toplam_satirlari
        bg = SATIR_TOPLAM if toplam else (SATIR_ACIK if r % 2 == 0 else BEYAZ)
        for c, h in enumerate(satir):
            h = h if isinstance(h, dict) else {"m": h}
            kalin = bool(toplam or h.get("kalin"))
            hiza_c = h.get("hiza") or _hiza(c)
            renk = h.get("renk") or (METIN if c == 0 or hiza_c == "w" else LACIVERT)
            metin = str(h.get("m", "") or "")
            tam = str(h.get("tam") or metin)
            sayi = _sayisal_hucre_mi(h, metin)
            sarma = int(h.get("wraplength") or 0)
            if sayi:
                yazi = _sigdir_font(
                    metin, pay[c] - 8, kalin=kalin, tavan=10 if kalin else 9, taban=8,
                )
                goster = metin
            else:
                yazi = FONT_UI_BOLD if kalin else FONT_ALT
                if sarma > 0:
                    goster = metin
                elif tek_satir_etiket or c == 0 or hiza_c == "w":
                    goster = _kisalt_tek_satir(metin, pay[c] - 12, yazi)
                else:
                    goster = metin

            def _veri_lbl(
                kap, *, _g=goster, _bg=bg, _renk=renk, _yazi=yazi,
                _h=hiza_c, _cmd=h.get("cmd"), _tam=tam, _sayi=sayi, _sarma=sarma,
            ):
                lbl = tk.Label(
                    kap, text=_g, bg=_bg, fg=_renk,
                    anchor=_h, padx=4, pady=0,
                    font=_yazi,
                    justify="center" if _h == "center" else ("left" if _h == "w" else "right"),
                    wraplength=_sarma if _sarma > 0 else 0,
                )
                lbl._cin_hucre = kap.master.master if izgara else kap.master
                lbl.pack(fill="both", expand=True)
                if _cmd:
                    lbl.configure(cursor="hand2", font=_yazi + ("underline",))
                    lbl.bind("<Button-1>", lambda _e, f=_cmd: f())
                if (not _sayi) and _tam and (str(_g).endswith("…") or (_sarma > 0 and _tam != _g)):
                    _ipucu_bagla(lbl, _tam)
                return lbl

            lbl_v = _hucre_yerlestir(r, c, bg, _veri_lbl)
            hucreler.append({
                "lbl": lbl_v, "baslik": False, "col": c, "ham": metin, "tam": tam,
                "sayi": sayi, "kalin": kalin, "sarma": sarma, "hiza": hiza_c,
                "alti": bool(h.get("cmd")), "tek": bool(tek_satir_etiket or c == 0 or hiza_c == "w"),
            })
    dis._cin_tablo = {
        "t": t,
        "basliklar": list(basliklar),
        "tek": bool(tek_satir_etiket),
        "genislik": int(genislik or 880),
        "hucreler": hucreler,
    }
    return dis


def _tablo_genislik_uygula(tablo, genislik: int, *, metin: bool = True) -> None:
    """Boyut değişiminde tabloyu silmeden sütun payı, kısaltma ve tutar puntosunu günceller.

    ``metin=False`` yalnız sütun ve hücre genişliğini değiştirir; yazı sığdırma
    bir sonraki boşta yapılır ki boyut olayı arayüzü bekletmesin.
    """
    meta = getattr(tablo, "_cin_tablo", None)
    if not meta:
        return
    genislik = max(220, int(genislik))
    t = meta["t"]
    basliklar = meta["basliklar"]
    pay = _sutun_paylari(basliklar, genislik, etiket_genis=bool(meta.get("tek")))
    meta["genislik"] = genislik
    meta["pay"] = list(pay)
    metin_ayni = meta.get("metin_pay") == pay
    try:
        t.columnconfigure(0, weight=1, minsize=pay[0])
        for i in range(1, len(basliklar)):
            t.columnconfigure(i, weight=0, minsize=pay[i])
    except tk.TclError:
        return
    for h in meta.get("hucreler") or []:
        lbl = h.get("lbl")
        if lbl is None:
            continue
        col = int(h.get("col") or 0)
        if col < 0 or col >= len(pay):
            continue
        try:
            if not lbl.winfo_exists():
                continue
            # grid_propagate(False) hücre, önceki yerleşim genişliğini sütunda tutabiliyor.
            # Yeni payı hücreye yazmak grid'i yeniden hesaplatır; tablo silinmez.
            hucre = getattr(lbl, "_cin_hucre", None)
            if hucre is not None and hucre.winfo_exists():
                hedef = max(24, pay[col] - 1)
                try:
                    mevcut = int(float(hucre.cget("width") or 0))
                except (tk.TclError, TypeError, ValueError):
                    mevcut = -1
                if mevcut != hedef:
                    hucre.configure(width=hedef)
            if (not metin) or metin_ayni:
                continue
            if h.get("baslik"):
                ham = str(h.get("ham") or "")
                goster = _kisalt_tek_satir(ham, pay[col] - 10, FONT_KUCUK) if h.get("tek") else ham
                if h.get("_goster") != goster:
                    lbl.configure(text=goster)
                    h["_goster"] = goster
                continue
            ham = str(h.get("ham") or "")
            if h.get("sayi"):
                yazi = _sigdir_font(
                    ham, pay[col] - 8, kalin=bool(h.get("kalin")),
                    tavan=10 if h.get("kalin") else 9, taban=8,
                )
                if h.get("alti"):
                    yazi = yazi + ("underline",)
                if h.get("_yazi") != yazi or h.get("_goster") != ham:
                    lbl.configure(text=ham, font=yazi, wraplength=0)
                    h["_yazi"] = yazi
                    h["_goster"] = ham
                continue
            sarma = int(h.get("sarma") or 0)
            if sarma > 0:
                hedef_sarma = max(40, pay[col] - 12)
                if h.get("_goster") != ham or h.get("_sarma") != hedef_sarma:
                    lbl.configure(text=ham, wraplength=hedef_sarma)
                    h["_goster"] = ham
                    h["_sarma"] = hedef_sarma
            elif h.get("tek"):
                yazi = FONT_UI_BOLD if h.get("kalin") else FONT_ALT
                goster = _kisalt_tek_satir(ham, pay[col] - 12, yazi)
                if h.get("_goster") != goster:
                    lbl.configure(text=goster)
                    h["_goster"] = goster
        except tk.TclError:
            continue
    if metin:
        meta["metin_pay"] = list(pay)


def _tablo_sutun_sinirlari(pay: list[int], genislik: int) -> list[int]:
    """Sütun sol kenarları. Artan genişlik ilk sütuna gider."""
    pay = list(pay)
    fazla = int(genislik) - sum(pay)
    if fazla > 0 and pay:
        pay[0] += fazla
    x = 0
    sinir = [0]
    for w in pay:
        x += max(24, int(w))
        sinir.append(x)
    return sinir


def _tablo_hucre_yazisi(h: dict, pay_w: int) -> tuple[str, tuple, str]:
    ham = str(h.get("ham") or "")
    if h.get("baslik"):
        goster = _kisalt_tek_satir(ham, pay_w - 10, FONT_KUCUK) if h.get("tek") else ham
        return goster, FONT_KUCUK, BEYAZ
    if h.get("sayi"):
        yazi = _sigdir_font(
            ham, pay_w - 8, kalin=bool(h.get("kalin")),
            tavan=10 if h.get("kalin") else 9, taban=8,
        )
        if h.get("alti"):
            yazi = yazi + ("underline",)
        return ham, yazi, str(h.get("renk") or LACIVERT)
    yazi = FONT_UI_BOLD if h.get("kalin") else FONT_ALT
    if int(h.get("sarma") or 0) > 0:
        goster = ham
    elif h.get("tek"):
        goster = _kisalt_tek_satir(ham, pay_w - 12, yazi)
    else:
        goster = ham
    if h.get("alti"):
        yazi = yazi + ("underline",)
    return goster, yazi, str(h.get("renk") or METIN)


def _tablo_ciz(tuval, genislik=None, *, metin: bool = True) -> None:
    meta = getattr(tuval, "_cin_tablo", None)
    if not meta:
        return
    try:
        istenen = int(genislik or 0)
    except (TypeError, ValueError):
        istenen = 0
    try:
        gen = int(tuval.winfo_width() or 0)
    except tk.TclError:
        return
    # Yerleşim henüz yeni genişliği yazmadıysa panelin verdiği hedefle çiz.
    if istenen >= 40:
        gen = istenen
    elif gen < 40:
        gen = int(meta.get("genislik") or 880)
    imza = tuple(
        (h.get("ham"), h.get("tam"), h.get("bg"), h.get("renk"), h.get("kalin"))
        for h in (meta.get("hucreler") or [])
    )
    # Aynı genişlik ve aynı veri ise öğeleri silme. Yalnız genişlik aynı diye yeni tutarı atlama.
    if (
        int(meta.get("cizilen_gen") or -1) == gen
        and meta.get("kutular")
        and meta.get("veri_imza") == imza
        and meta.get("ogeler")
        and (not metin or meta.get("metin_tamam"))
    ):
        return
    basliklar = meta["basliklar"]
    pay = _sutun_paylari(basliklar, gen, etiket_genis=bool(meta.get("tek")))
    sinir = _tablo_sutun_sinirlari(pay, gen)
    yuk = int(meta.get("satir_yuk") or SATIR_YUKSEKLIK)
    satir_say = 1 + len(meta.get("satirlar") or [])
    yukseklik = satir_say * yuk + 2
    hucre_say = satir_say * len(basliklar)
    try:
        try:
            mevcut_h = int(float(tuval.cget("height") or 0))
        except (tk.TclError, TypeError, ValueError):
            mevcut_h = -1
        if mevcut_h != yukseklik:
            tuval.configure(height=yukseklik, scrollregion=(0, 0, max(gen, sinir[-1]), yukseklik))
        else:
            tuval.configure(scrollregion=(0, 0, max(gen, sinir[-1]), yukseklik))
    except tk.TclError:
        return
    meta["pay"] = list(pay)
    meta["genislik"] = gen
    meta["cizilen_gen"] = gen
    meta["veri_imza"] = imza
    meta["metin_tamam"] = bool(metin)
    kutular = []
    izgara = bool(meta.get("izgara"))
    zemin = IZGARA if izgara else BEYAZ
    ogeler = list(meta.get("ogeler") or [])
    yeniden = len(ogeler) != hucre_say
    if yeniden:
        try:
            tuval.delete("all")
        except tk.TclError:
            return
        ogeler = []
    sira = 0
    for r in range(satir_say):
        y1 = 1 + r * yuk
        y2 = y1 + yuk - (1 if izgara else 0)
        for c in range(len(basliklar)):
            x1 = sinir[c]
            x2 = sinir[c + 1] - (1 if izgara else 0)
            h = meta["hucreler"][r * len(basliklar) + c]
            if h.get("baslik"):
                bg = LACIVERT
            else:
                bg = h.get("bg") or BEYAZ
            hiza = h.get("hiza") or ("w" if c == 0 else "e")
            if hiza == "e":
                tx, anchor = x2 - 4, "e"
            elif hiza == "center":
                tx, anchor = (x1 + x2) // 2, "center"
            else:
                tx, anchor = x1 + 4, "w"
            if metin or yeniden:
                goster, yazi, renk = _tablo_hucre_yazisi(h, max(24, sinir[c + 1] - sinir[c]))
            else:
                goster, yazi, renk = None, None, None
            try:
                if yeniden:
                    if goster is None:
                        goster, yazi, renk = _tablo_hucre_yazisi(h, max(24, sinir[c + 1] - sinir[c]))
                    dikdortgen = tuval.create_rectangle(
                        x1, y1, max(x1 + 1, x2), y2, fill=bg, outline=zemin if izgara else bg,
                    )
                    yazi_oge = tuval.create_text(
                        tx, (y1 + y2) // 2, text=goster, fill=renk, font=yazi, anchor=anchor,
                    )
                    ogeler.append((dikdortgen, yazi_oge))
                else:
                    dikdortgen, yazi_oge = ogeler[sira]
                    tuval.coords(dikdortgen, x1, y1, max(x1 + 1, x2), y2)
                    tuval.itemconfigure(dikdortgen, fill=bg, outline=zemin if izgara else bg)
                    tuval.coords(yazi_oge, tx, (y1 + y2) // 2)
                    if metin:
                        tuval.itemconfigure(yazi_oge, text=goster, fill=renk, font=yazi, anchor=anchor)
                    else:
                        tuval.itemconfigure(yazi_oge, anchor=anchor)
            except tk.TclError:
                return
            tip = ""
            tam = str(h.get("tam") or h.get("ham") or "")
            if goster is None:
                try:
                    goster = str(tuval.itemcget(ogeler[sira][1], "text") or "")
                except (tk.TclError, IndexError):
                    goster = tam
            if tam and goster != tam:
                tip = tam
            kutular.append((x1, y1, x2, y2, h.get("cmd"), tip, bool(h.get("alti"))))
            sira += 1
    meta["ogeler"] = ogeler
    meta["kutular"] = kutular
    if izgara:
        cerceve = meta.get("izgara_oge")
        try:
            if cerceve and not yeniden:
                tuval.coords(cerceve, 0, 0, max(gen, sinir[-1]) - 1, yukseklik - 1)
            else:
                meta["izgara_oge"] = tuval.create_rectangle(
                    0, 0, max(gen, sinir[-1]) - 1, yukseklik - 1, outline=IZGARA,
                )
        except tk.TclError:
            return
    else:
        meta["izgara_oge"] = None
    try:
        beklenen = hucre_say * 2 + (1 if izgara else 0)
        if len(tuval.find_all()) != beklenen and not meta.get("_onarim"):
            meta["_onarim"] = True
            meta["ogeler"] = []
            meta["izgara_oge"] = None
            meta["cizilen_gen"] = -1
            _tablo_ciz(tuval, gen, metin=True)
            meta["_onarim"] = False
    except tk.TclError:
        return


def _tablo_tik(tuval, event) -> None:
    meta = getattr(tuval, "_cin_tablo", None) or {}
    for x1, y1, x2, y2, cmd, _tip, _alti in meta.get("kutular") or []:
        if cmd and x1 <= event.x <= x2 and y1 <= event.y <= y2:
            cmd()
            return


def _tablo_imlec(tuval, event) -> None:
    meta = getattr(tuval, "_cin_tablo", None) or {}
    el = False
    tip = ""
    for x1, y1, x2, y2, cmd, ipucu, _alti in meta.get("kutular") or []:
        if x1 <= event.x <= x2 and y1 <= event.y <= y2:
            el = bool(cmd)
            tip = ipucu
            break
    try:
        tuval.configure(cursor="hand2" if el else "")
    except tk.TclError:
        return
    once = getattr(tuval, "_cin_tip", None)
    if once and (not tip or getattr(tuval, "_cin_tip_metin", "") != tip):
        try:
            once.destroy()
        except tk.TclError:
            pass
        tuval._cin_tip = None
    if not tip or getattr(tuval, "_cin_tip", None) is not None:
        return
    try:
        px = tuval.winfo_rootx() + event.x + 8
        py = tuval.winfo_rooty() + event.y + 16
    except tk.TclError:
        return
    pencere = tk.Toplevel(tuval)
    pencere.wm_overrideredirect(True)
    pencere.wm_geometry(f"+{px}+{py}")
    tk.Label(
        pencere, text=tip, justify="left", bg="#1F2937", fg=BEYAZ,
        font=FONT_KUCUK, padx=8, pady=4, wraplength=360, relief="solid", bd=1,
    ).pack()
    tuval._cin_tip = pencere
    tuval._cin_tip_metin = tip


def _tablo_tip_kapat(tuval, _event=None) -> None:
    tip = getattr(tuval, "_cin_tip", None)
    if tip is None:
        return
    try:
        tip.destroy()
    except tk.TclError:
        pass
    tuval._cin_tip = None


def _tablo(
    parent,
    basliklar: list[str],
    satirlar: list[list],
    *,
    toplam_satirlari=(),
    ilk_gen=26,
    genislik=None,
    izgara: bool = False,
    tek_satir_etiket: bool = False,
    satir_yukseklik: int | None = None,
    hizalar: list[str] | None = None,
):
    """Tek tuvalde tablo. Boyut değişince yüzlerce etiket penceresi yeniden boyanmaz."""
    del ilk_gen
    yuk = int(satir_yukseklik or SATIR_YUKSEKLIK)
    zemin = IZGARA if izgara else BEYAZ
    pay = _sutun_paylari(basliklar, int(genislik or 880), etiket_genis=tek_satir_etiket)

    def _hiza(col: int) -> str:
        if hizalar and 0 <= col < len(hizalar):
            h = (hizalar[col] or "w").lower()
            if h in ("center", "centre", "c"):
                return "center"
            if h in ("e", "right", "east"):
                return "e"
            return "w"
        return "w" if col == 0 else "e"

    hucreler: list[dict] = []
    for c, b in enumerate(basliklar):
        hucreler.append({
            "baslik": True, "col": c, "ham": str(b).replace("\n", " · "),
            "tam": str(b).replace("\n", " · "), "tek": tek_satir_etiket,
            "hiza": _hiza(c), "renk": BEYAZ,
        })
    for r, satir in enumerate(satirlar):
        toplam = r in toplam_satirlari
        bg = SATIR_TOPLAM if toplam else (SATIR_ACIK if (r + 1) % 2 == 0 else BEYAZ)
        for c in range(len(basliklar)):
            ham_h = satir[c] if c < len(satir) else ""
            h = ham_h if isinstance(ham_h, dict) else {"m": ham_h}
            kalin = bool(toplam or h.get("kalin"))
            hiza_c = h.get("hiza") or _hiza(c)
            renk = h.get("renk") or (METIN if c == 0 or hiza_c == "w" else LACIVERT)
            metin = str(h.get("m", "") or "")
            hucreler.append({
                "baslik": False, "col": c, "ham": metin, "tam": str(h.get("tam") or metin),
                "sayi": _sayisal_hucre_mi(h, metin), "kalin": kalin,
                "sarma": int(h.get("wraplength") or 0), "hiza": hiza_c, "renk": renk,
                "bg": bg, "alti": bool(h.get("cmd")), "cmd": h.get("cmd"),
                "tek": bool(tek_satir_etiket or c == 0 or hiza_c == "w"),
            })
    satir_say = 1 + len(satirlar)
    tuval = tk.Canvas(
        parent, bg=zemin, highlightthickness=1 if izgara else 0,
        highlightbackground=IZGARA, width=int(genislik or 880),
        height=satir_say * yuk + 2, bd=0,
    )
    tuval.pack(fill="x")
    tuval._cin_tablo = {
        "t": tuval,
        "basliklar": list(basliklar),
        "satirlar": list(satirlar),
        "tek": bool(tek_satir_etiket),
        "izgara": bool(izgara),
        "satir_yuk": yuk,
        "genislik": int(genislik or 880),
        "pay": list(pay),
        "hucreler": hucreler,
        "kutular": [],
    }
    def _boyut_ciz(event, t=tuval):
        if event.widget is not t:
            return
        gen = int(getattr(event, "width", 0) or 0)
        meta = getattr(t, "_cin_tablo", None) or {}
        # Yükseklik değişimi yeniden çizim başlatmasın; yalnız gerçek genişlik farkı.
        if gen < 40 or int(meta.get("cizilen_gen") or -1) == gen:
            return
        # Panel son ölçüyü uygularken tablolar ayrı ayrı sıçramasın.
        panel = getattr(t, "_cin_panel", None)
        if panel is not None and getattr(panel, "_boyut_after", None) is not None:
            return
        aid = getattr(t, "_cin_ciz_after", None)
        if aid is not None:
            try:
                t.after_cancel(aid)
            except (tk.TclError, ValueError):
                pass
        try:
            t._cin_ciz_after = t.after_idle(lambda: _tablo_ciz(t))
        except tk.TclError:
            _tablo_ciz(t)

    tuval.bind("<Configure>", _boyut_ciz)
    tuval.bind("<Button-1>", lambda e, t=tuval: _tablo_tik(t, e))
    tuval.bind("<Motion>", lambda e, t=tuval: _tablo_imlec(t, e))
    tuval.bind("<Leave>", lambda e, t=tuval: _tablo_tip_kapat(t, e))
    _tablo_ciz(tuval)
    return tuval


def _tablo_genislik_uygula(tablo, genislik: int, *, metin: bool = True) -> None:
    """Tuval tablosunu silmeden yeni genişliğe göre günceller. metin=False yalnız koordinat."""
    meta = getattr(tablo, "_cin_tablo", None)
    if not meta:
        return
    meta["genislik"] = max(220, int(genislik))
    _tablo_ciz(tablo, meta["genislik"], metin=metin)


# ----------------------------------------------------------------------------- ürün grubu satış detayı
class UrunGrupSatisDetayPenceresi(tk.Toplevel):
    """Tıklanan günlük/aylık grup tutarının ürün kırılımı."""

    def __init__(
        self,
        parent,
        sonuc: dict,
        *,
        rapor_tarihi: date,
        sube_adi: str = "Tümü",
        yol: list | None = None,
        grup_ad: str = "",
        sekme: str = "satis",
    ):
        super().__init__(parent)
        self._sonuc = sonuc
        self.configure(bg=ACIK_BG)
        self.minsize(920, 420)
        self.resizable(True, True)
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        donem = sonuc.get("donem") or "gunluk"
        bas = sonuc.get("bas") or rapor_tarihi
        bit = sonuc.get("bit") or rapor_tarihi
        yol_ad = (sonuc.get("yol_ad") or grup_ad or "").strip()
        if yol:
            yol_metin = " > ".join(x.get("ad") or "" for x in yol)
            if yol_ad and yol_ad not in yol_metin:
                yol_metin = f"{yol_metin} > {yol_ad}" if yol_metin else yol_ad
        else:
            yol_metin = yol_ad or "Ana gruplar"
        donem_etiket = "Günlük" if donem == "gunluk" else "Aylık"
        if bas == bit:
            tarih_metin = _tarih_tr(bas)
        else:
            tarih_metin = f"{_tarih_tr(bas)}–{_tarih_tr(bit)}"
        if sekme == "fifo":
            baslik = f"FIFO stok — {yol_metin} · {_tarih_tr(rapor_tarihi)} itibarıyla"
        else:
            baslik = f"Satılan ürünler — {yol_metin} · {donem_etiket} · {tarih_metin}"
        self._baslik = baslik
        self.title(baslik)

        ust = tk.Frame(self, bg=LACIVERT)
        ust.pack(fill="x")
        tk.Label(ust, text=baslik, bg=LACIVERT, fg=BEYAZ, font=FONT_BOLUM).pack(
            side="left", padx=14, pady=8,
        )
        tk.Frame(self, bg=SARI, height=3).pack(fill="x")
        bilgi = (
            f"Şube: {sube_adi or 'Tümü'} · "
            f"Beklenen net {_tl(sonuc.get('beklenen'))} · "
            f"Liste net {_tl(sonuc.get('net'))} · "
            f"Açıklanamayan fark {_tl(sonuc.get('aciklanamayan_fark'))}"
        )
        if sekme == "fifo":
            bilgi += f" · FIFO bileşenleri toplamı {_tl(sonuc.get('fifo_toplam'))}"
        tk.Label(self, text=bilgi, bg=ACIK_BG, fg=PASIF, font=FONT_KUCUK, anchor="w").pack(
            fill="x", padx=14, pady=(6, 0),
        )
        for u in sonuc.get("uyarilar") or []:
            tk.Label(self, text="Uyarı: " + u, bg=ACIK_BG, fg=UYARI, font=FONT_KUCUK, anchor="w").pack(
                fill="x", padx=14,
            )

        self._sekmeler = ttk.Notebook(self)
        self._sekmeler.pack(fill="both", expand=True, padx=12, pady=8)
        govde = tk.Frame(self._sekmeler, bg=ACIK_BG)
        self._sekmeler.add(govde, text="Satılan ürünler")
        urunler = list(sonuc.get("urunler") or [])
        if not urunler:
            tk.Label(
                govde,
                text="Seçili kapsamda satış/iade hareketi yok.",
                bg=ACIK_BG, fg=PASIF, font=FONT_UI, anchor="w",
            ).pack(fill="x", pady=20)
        else:
            basliklar = [
                "Ürün kodu", "Ürün adı", "Birim", "Barkod",
                "Satış miktar", "İade miktar", "Net miktar",
                "Satış tutarı", "İade tutarı", "Net satış",
                "Grup durumu", "Kaynak belgeler",
            ]
            satirlar = []
            for u in urunler:
                belgeler = list(u.get("belgeler") or [])
                belge_metin = ", ".join(belgeler[:3]) + (f" (+{len(belgeler) - 3})" if len(belgeler) > 3 else "")
                satirlar.append([
                    {"m": u.get("urun_kodu") or "", "tam": u.get("urun_kodu") or ""},
                    {"m": u.get("urun_adi") or "", "tam": u.get("urun_adi") or ""},
                    {"m": u.get("birim") or "", "sayi": True},
                    {"m": u.get("barkod") or "", "tam": u.get("barkod") or ""},
                    {"m": sayi_tr(u.get("satis_miktar") or 0, 4), "sayi": True},
                    {"m": sayi_tr(u.get("iade_miktar") or 0, 4), "sayi": True},
                    {"m": sayi_tr(u.get("net_miktar") or 0, 4), "sayi": True},
                    {"m": _tl(u.get("satis_tutar")), "sayi": True},
                    {"m": _tl(u.get("iade_tutar")), "sayi": True},
                    {
                        "m": _tl(u.get("net_tutar")), "sayi": True, "kalin": True,
                        "renk": UYARI if _d_neg(u.get("net_tutar")) else LACIVERT,
                    },
                    {"m": u.get("grup_durumu") or "", "tam": u.get("grup_durumu") or ""},
                    {"m": belge_metin, "tam": ", ".join(belgeler)},
                ])
            satirlar.append([
                {"m": "TOPLAM", "kalin": True},
                {"m": "", "kalin": True},
                {"m": "", "sayi": True},
                {"m": "", "sayi": True},
                {"m": "", "sayi": True},
                {"m": "", "sayi": True},
                {"m": "", "sayi": True},
                {
                    "m": _tl(sum((_d_dec(u.get("satis_tutar")) for u in urunler), Decimal("0"))),
                    "sayi": True, "kalin": True,
                },
                {
                    "m": _tl(sum((_d_dec(u.get("iade_tutar")) for u in urunler), Decimal("0"))),
                    "sayi": True, "kalin": True,
                },
                {"m": _tl(sonuc.get("net")), "sayi": True, "kalin": True},
                {"m": "", "kalin": True},
                {"m": "", "kalin": True},
            ])
            kaydir = tk.Frame(govde, bg=ACIK_BG)
            kaydir.pack(fill="both", expand=True)
            tuval = tk.Canvas(kaydir, bg=ACIK_BG, highlightthickness=0)
            vsb = ttk.Scrollbar(kaydir, orient="vertical", command=tuval.yview)
            hsb = ttk.Scrollbar(kaydir, orient="horizontal", command=tuval.xview)
            ic = tk.Frame(tuval, bg=ACIK_BG)
            ic.bind("<Configure>", lambda e: tuval.configure(scrollregion=tuval.bbox("all")))
            tuval.create_window((0, 0), window=ic, anchor="nw")
            tuval.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
            vsb.pack(side="right", fill="y")
            hsb.pack(side="bottom", fill="x")
            tuval.pack(side="left", fill="both", expand=True)
            _tablo(
                ic, basliklar, satirlar,
                toplam_satirlari=(len(satirlar) - 1,),
                genislik=1100,
                izgara=True,
                tek_satir_etiket=True,
            )

        # Kaynak belge / satır kimlikleriyle ayrıntı (ürün toplamının dayanağı)
        self._tablolar: dict[str, tuple[list[str], list[list[str]]]] = {}
        kaynak = list(sonuc.get("kaynak_satirlari") or [])
        if kaynak:
            kb = ["Belge türü", "Belge no", "Belge kimliği", "Tarih", "Satır kimliği", "Ürün kodu",
                  "Kayıtlı ürün adı", "Barkod", "Miktar", "Birim", "Tutar", "Grup durumu"]
            kv = [[
                x.get("belge_turu") or "", x.get("belge_no") or "", str(x.get("belge_id") or ""),
                _tarih_tr(x["tarih"]) if x.get("tarih") else "", str(x.get("satir_id") or ""),
                x.get("urun_kodu") or "", x.get("urun_adi") or "", x.get("barkod") or "",
                sayi_tr(x.get("miktar") or 0, 4), x.get("birim") or "", _tl(x.get("tutar")),
                x.get("grup_durumu") or "",
            ] for x in kaynak]
            self._tablolar["Kaynak belge satırları"] = (kb, kv)
            self._treeview_sekmesi("Kaynak belge satırları", kb, kv, sag_sutunlar=(8, 10))
        fifo = list(sonuc.get("fifo_kalemleri") or [])
        if fifo:
            fb = ["Ürün kodu", "Ürün adı", "Depo", "Kalan miktar", "Birim", "FIFO birim maliyet",
                  "FIFO stok değeri", "Grup durumu"]
            fv = [[
                x.get("stok_kodu") or "", x.get("stok_adi") or "", x.get("depo") or "",
                sayi_tr(x.get("miktar") or 0, 4), x.get("birim") or "", _tl(x.get("birim_maliyet")),
                _tl(x.get("deger")), x.get("grup_durumu") or "",
            ] for x in fifo]
            self._tablolar["FIFO stok"] = (fb, fv)
            self._treeview_sekmesi("FIFO stok", fb, fv, sag_sutunlar=(3, 5, 6))
        if sekme == "fifo" and "FIFO stok" in self._tablolar:
            self._sekmeler.select(self._sekmeler.tabs()[-1])

        alt = tk.Frame(self, bg=ACIK_BG)
        alt.pack(fill="x", padx=12, pady=(0, 10))
        for n in sonuc.get("notlar") or []:
            tk.Label(alt, text=n, bg=ACIK_BG, fg=PASIF, font=FONT_KUCUK, anchor="w").pack(fill="x")
        _buton(alt, "Kapat", self.destroy).pack(side="right", pady=(6, 0))
        _buton(alt, "CSV olarak kaydet", self._csv_kaydet, vurgu=True).pack(side="right", padx=(0, 6))
        try:
            from ui_pencere import popup_ortala

            popup_ortala(self, parent, genislik=980, yukseklik=520)
        except Exception:
            self.geometry("980x520")

    def _treeview_sekmesi(self, ad: str, basliklar: list[str], satirlar: list[list[str]], *, sag_sutunlar=()) -> None:
        cerceve = tk.Frame(self._sekmeler, bg=ACIK_BG)
        self._sekmeler.add(cerceve, text=f"{ad} ({len(satirlar)})")
        agac = ttk.Treeview(cerceve, columns=list(range(len(basliklar))), show="headings")
        for i, b in enumerate(basliklar):
            agac.heading(i, text=b)
            agac.column(i, width=110 if i not in (6, 1) else 220, anchor="e" if i in sag_sutunlar else "w")
        dsb = ttk.Scrollbar(cerceve, orient="vertical", command=agac.yview)
        ysb = ttk.Scrollbar(cerceve, orient="horizontal", command=agac.xview)
        agac.configure(yscrollcommand=dsb.set, xscrollcommand=ysb.set)
        agac.grid(row=0, column=0, sticky="nsew")
        dsb.grid(row=0, column=1, sticky="ns")
        ysb.grid(row=1, column=0, sticky="ew")
        cerceve.rowconfigure(0, weight=1)
        cerceve.columnconfigure(0, weight=1)
        for v in satirlar:
            agac.insert("", "end", values=v)

    def _csv_kaydet(self) -> None:
        """Açık sekmeyi (ürünler / kaynak belge satırları / FIFO) CSV'ye yazar."""
        sonuc = self._sonuc
        try:
            secili = self._sekmeler.tab(self._sekmeler.select(), "text")
        except tk.TclError:
            secili = "Satılan ürünler"
        if secili.startswith("Kaynak belge satırları"):
            basliklar, satirlar = self._tablolar["Kaynak belge satırları"]
        elif secili.startswith("FIFO stok"):
            basliklar, satirlar = self._tablolar["FIFO stok"]
        else:
            basliklar = ["Ürün kodu", "Ürün adı", "Birim", "Barkod", "Satış miktar", "İade miktar",
                         "Net miktar", "Satış tutarı", "İade tutarı", "Net satış", "Grup durumu", "Kaynak belgeler"]
            satirlar = [[
                u.get("urun_kodu") or "", u.get("urun_adi") or "", u.get("birim") or "", u.get("barkod") or "",
                f"{_d_dec(u.get('satis_miktar')):.4f}", f"{_d_dec(u.get('iade_miktar')):.4f}",
                f"{_d_dec(u.get('net_miktar')):.4f}", f"{_d_dec(u.get('satis_tutar')):.2f}",
                f"{_d_dec(u.get('iade_tutar')):.2f}", f"{_d_dec(u.get('net_tutar')):.2f}",
                u.get("grup_durumu") or "", ", ".join(u.get("belgeler") or []),
            ] for u in (sonuc.get("urunler") or [])]
        ad = "".join(c if c.isalnum() else "_" for c in f"{self._baslik}_{secili}")[:70]
        yol = filedialog.asksaveasfilename(
            parent=self, defaultextension=".csv", initialfile=f"{ad}.csv", filetypes=[("CSV", "*.csv")]
        )
        if not yol:
            return
        try:
            with open(yol, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(basliklar)
                w.writerows(satirlar)
        except OSError as hata:
            messagebox.showerror("CSV", f"Dosya yazılamadı:\n{hata}", parent=self)
            return
        messagebox.showinfo("CSV", f"{len(satirlar)} kayıt kaydedildi.", parent=self)


def _d_dec(v) -> Decimal:
    try:
        return Decimal(str(v or 0))
    except Exception:
        return Decimal("0")


def _d_neg(v) -> bool:
    try:
        return Decimal(str(v or 0)) < 0
    except Exception:
        return False


# ----------------------------------------------------------------------------- ana panel
class GirisPaneli(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=ACIK_BG)
        self.app = app
        self._istek = 0
        self._calisan: tuple | None = None
        self._sonuc: dict | None = None
        self._sayac = None
        self._tek_sutun: bool | None = None
        self._buyuk = None
        self._takvim_gorunum = tk.StringVar(value="takvim")
        self._subeler: dict[str, int | None] = {"Tümü": None}
        self._ust_bar()
        self._kaydirma()
        self._govde()
        self._imza = None
        self._imza_sorgusu = False
        self._ayrinti_pencereleri: list[AyrintiPenceresi] = []
        try:
            from kredi_erisim_ui import dinle

            dinle(self, self._kredi_degisti, ad="giris_paneli")
        except Exception:
            import logging

            logging.getLogger("giris_paneli").exception("Kredi yenileme bağlanamadı")
        self._yokla_after = None
        self._boyut_after = None
        self.after(50, lambda: self.yenile())
        self._yokla_after = self.after(YOKLAMA_MS, self._yokla)
        self.bind("<Destroy>", self._yokla_iptal, add="+")
        self.after_idle(self._ilk_yerlesim)

    # --- üst bar ---
    def _ust_bar(self):
        from database.session_manager import oturum

        bar = tk.Frame(self, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
        bar.pack(fill="x")
        sol = tk.Frame(bar, bg=BEYAZ)
        sol.pack(side="left", padx=14, pady=8)
        tk.Label(sol, text="GİRİŞ", bg=BEYAZ, fg=LACIVERT, font=("Segoe UI", 14, "bold")).pack(side="left")
        tk.Frame(sol, bg=SARI, width=3, height=22).pack(side="left", padx=10)
        tk.Label(sol, text=oturum.firma_unvan or "", bg=BEYAZ, fg=METIN, font=FONT_UI_BOLD).pack(side="left")

        sag = tk.Frame(bar, bg=BEYAZ)
        sag.pack(side="right", padx=12, pady=6)
        self.yenile_btn = _buton(sag, "Yenile", lambda: self.yenile(zorla=True), vurgu=True, padx=16)
        self.yenile_btn.pack(side="right", padx=(8, 0))
        _buton(sag, "Eski Eski Giriş Ekranı", self._eski_ekran).pack(side="right", padx=(8, 0))

        orta = tk.Frame(bar, bg=BEYAZ)
        orta.pack(side="right", padx=8)
        tk.Label(orta, text="Rapor tarihi", bg=BEYAZ, fg=PASIF, font=FONT_KUCUK).pack(side="left")
        self.tarih_e = ttk.Entry(orta, width=11)
        self.tarih_e.insert(0, _tarih_tr(date.today()))
        self.tarih_e.pack(side="left", padx=(4, 0))
        self.tarih_e.bind("<Return>", lambda _e: self._tarih_degisti())
        try:
            from ui_takvim import takvim_butonu

            takvim_butonu(orta, self.tarih_e, on_select=lambda *_a: self._tarih_degisti(), width=7)
        except Exception:  # noqa: BLE001
            pass
        tk.Label(orta, text="Şube", bg=BEYAZ, fg=PASIF, font=FONT_KUCUK).pack(side="left", padx=(12, 4))
        self.sube_cb = ttk.Combobox(orta, values=["Tümü"], state="readonly", width=16)
        self.sube_cb.set("Tümü")
        self.sube_cb.pack(side="left")
        self.sube_cb.bind("<<ComboboxSelected>>", lambda _e: self.yenile())
        try:
            for sid, ad in go.subeler():
                self._subeler[ad] = sid
            self.sube_cb.configure(values=list(self._subeler))
        except Exception:  # noqa: BLE001 — şube tablosu yoksa yalnız Tümü
            pass

        durum = tk.Frame(self, bg=ACIK_BG)
        durum.pack(fill="x", padx=16, pady=(6, 0))
        self.durum_lbl = tk.Label(durum, text="Hazırlanıyor…", bg=ACIK_BG, fg=PASIF, font=FONT_KUCUK)
        self.durum_lbl.pack(side="left")
        self.bayat_lbl = tk.Label(durum, text="", bg=ACIK_BG, fg=UYARI, font=FONT_UI_BOLD)
        self.bayat_lbl.pack(side="left", padx=10)

    # --- kaydırma ---
    def _kaydirma_yok_et(self, _e=None):
        for w in (
            getattr(self, "canvas", None),
            getattr(self, "_kaydirma_dis", None),
            getattr(self, "_dikey", None),
            getattr(self, "_yatay", None),
        ):
            if w is None:
                continue
            try:
                w.destroy()
            except tk.TclError:
                pass

    def _kaydirma_yerlestir(self, _e=None):
        """Kaydırma alanı, üst çubukların altında kalsın; kök yerleşimi varsa onu kullan."""
        yerlestir = getattr(self.app, "_giris_tuval_yerlestir", None)
        if callable(yerlestir) and getattr(self.app, "_son_kab_kutu", None):
            yerlestir()
            return
        dis = getattr(self, "_kaydirma_dis", None)
        if dis is None:
            return
        ust = 0
        try:
            for w in self.winfo_children():
                if w.winfo_manager() != "pack":
                    continue
                yuk = int(w.winfo_height() or 0)
                if yuk < 8:
                    yuk = int(w.winfo_reqheight() or 0)
                ust = max(ust, int(w.winfo_y() or 0) + yuk)
            if ust < 8:
                return
            # Test kabında kök yerleşimi yoksa tuvali panelin altında tut.
            x = int(self.winfo_rootx() - self.winfo_toplevel().winfo_rootx())
            y = int(self.winfo_rooty() - self.winfo_toplevel().winfo_rooty()) + ust
            gen = max(1, int(self.winfo_width()))
            yuk = max(1, int(self.winfo_height()) - ust)
            dis.place(x=x, y=y, width=gen, height=yuk)
            self.canvas.place(x=x, y=y, width=max(1, gen - 18), height=max(1, yuk - 18))
            dikey = getattr(self, "_dikey", None)
            yatay = getattr(self, "_yatay", None)
            if dikey is not None:
                dikey.place(x=x + max(1, gen - 18), y=y, width=18, height=max(1, yuk - 18))
            if yatay is not None:
                yatay.place(x=x, y=y + max(1, yuk - 18), width=gen, height=18)
            self.canvas.lift()
            if dikey is not None:
                dikey.lift()
            if yatay is not None:
                yatay.lift()
        except tk.TclError:
            pass

    def _kaydirma(self):
        # Tuval ve kaydırma kabı kök çocuğu: panel HWND'si geç kalsa da tuval kök ölçüsünü alır.
        kok = self.winfo_toplevel()
        dis = tk.Frame(kok, bg=ACIK_BG)
        self.canvas = tk.Canvas(kok, bg=ACIK_BG, highlightthickness=0)
        # Kaydırma çubuğu kök çocuğu olmalı; dis içindeki çubuğu kaldırmak dis'i tuvalin üstüne çıkarır.
        dsb = ttk.Scrollbar(kok, orient="vertical", command=self.canvas.yview)
        ysb = ttk.Scrollbar(kok, orient="horizontal", command=self.canvas.xview)
        self.ic = tk.Frame(self.canvas, bg=ACIK_BG)
        self.ic.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._pencere = self.canvas.create_window((0, 0), window=self.ic, anchor="nw")
        self.canvas.configure(yscrollcommand=dsb.set, xscrollcommand=ysb.set)
        dsb.lift()
        ysb.lift()
        self.canvas.bind("<Configure>", self._boyut_olay)
        self._kaydirma_dis = dis
        self._dikey = dsb
        self.bind("<Configure>", self._kaydirma_yerlestir, add="+")
        self.after_idle(self._kaydirma_yerlestir)
        self._yatay = ysb
        self.bind("<Destroy>", self._kaydirma_yok_et, add="+")
        self.bind("<Escape>", self._esc_panel)
        self.canvas.bind("<Escape>", self._esc_panel)

        def tekerlek(e):
            if self.canvas.winfo_ismapped():
                self.canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")

        self.canvas.bind("<Enter>", lambda _e: self.canvas.bind_all("<MouseWheel>", tekerlek))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))
        self.ic.bind("<Destroy>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))

    def _gorunen_gen(self) -> int:
        """Tuvalin ekranda görünen genişliği. İçeriğin istediği genişlik burayı büyütemez."""
        try:
            gen = int(self.canvas.winfo_width())
        except tk.TclError:
            gen = 1
        try:
            ust = int(self.winfo_toplevel().winfo_width())
        except tk.TclError:
            ust = 0
        if ust > 200 and gen > ust:
            gen = ust
        if gen < 80:
            gen = int(getattr(self, "_icerik_gen", 0) or 0)
        return gen if gen >= 80 else 1280

    def _yatay_sigdir(self):
        """Dört panel tuval genişliğinde kalsın; dördüncüyü bulmak için yatay kaydırma olmasın."""
        if getattr(self, "_sigdir_icinde", False):
            return
        self._sigdir_icinde = True
        try:
            # Tuval olayı geç geldiyse eski küçük genişliğe geri çekme.
            # Tuval yeni ölçüye yetiştiyse iç genişliği görünen alanda tut.
            hedef = int(getattr(self, "_icerik_gen", 0) or 0)
            gen = int(self.canvas.winfo_width())
            if hedef >= 80 and gen >= 80 and abs(gen - hedef) <= 36:
                gen = min(hedef, gen)
            elif hedef >= 80:
                gen = hedef
            elif gen < 80:
                return
            self.canvas.itemconfigure(self._pencere, width=gen)
            y0, _y1 = self.canvas.yview()
            yuk = max(int(self.ic.winfo_reqheight()), int(self.canvas.winfo_height()), 1)
            self.canvas.configure(scrollregion=(0, 0, gen, yuk))
            self.canvas.xview_moveto(0)
            self.canvas.yview_moveto(y0)
        except tk.TclError:
            return
        finally:
            self._sigdir_icinde = False

    def _boyut_hedef(self, gen):
        """Kök ölçüden gelen hedef. Tablo çizimi idle'da bir kez yapılır."""
        try:
            gen = int(gen or 0)
        except (TypeError, ValueError):
            return
        if gen < 80:
            return
        self._boyut_bekleyen = gen
        if gen != int(getattr(self, "_icerik_gen", 0) or 0):
            self._icerik_gen = gen
            try:
                self.canvas.itemconfigure(self._pencere, width=gen)
            except tk.TclError:
                return
        self._boyut_planla()

    def _boyut_olay(self, e):
        """Tuval büyürken yalnız iç genişliği yaz; tablo çizimini idle'a bırak."""
        olay = int(getattr(e, "width", 0) or 0)
        if olay < 80:
            return
        if abs(olay - int(getattr(self, "_icerik_gen", 0) or 0)) < 2 and getattr(self, "_boyut_after", None) is not None:
            self._boyut_bekleyen = olay
            return
        self._boyut_bekleyen = olay
        if olay != int(getattr(self, "_icerik_gen", 0) or 0):
            self._icerik_gen = olay
            try:
                self.canvas.itemconfigure(self._pencere, width=olay)
            except tk.TclError:
                return
        self._boyut_planla()

    def _boyut(self, e):
        olay = int(getattr(e, "width", 0) or 0)
        # Sığdırma sürerken gelen son ölçüyü düşürme; bitince uygula.
        if getattr(self, "_sigdir_icinde", False) or getattr(self, "_boyut_icinde", False):
            if olay >= 80 or int(getattr(self, "_boyut_bekleyen", 0) or 0) < 80:
                self._boyut_bekleyen = olay
            return
        self._boyut_icinde = True
        try:
            self._boyut_uygula_olay(olay)
        finally:
            self._boyut_icinde = False
            bekleyen = int(getattr(self, "_boyut_bekleyen", 0) or 0)
            self._boyut_bekleyen = 0
            if bekleyen >= 80 and bekleyen != int(getattr(self, "_icerik_gen", 0) or 0):
                try:
                    self.after_idle(lambda w=bekleyen: self._boyut(SimpleNamespace(width=w)))
                except tk.TclError:
                    pass

    def _boyut_idle(self):
        self._boyut_after = None
        if not self.winfo_exists():
            return
        bek = int(getattr(self, "_boyut_bekleyen", 0) or 0)
        self._boyut_bekleyen = 0
        if bek < 80:
            bek = int(getattr(self, "_icerik_gen", 0) or 0)
        if bek >= 80:
            self._boyut(SimpleNamespace(width=bek))

    def _boyut_uygula_olay(self, olay):
        olay = int(olay or 0)
        try:
            gorunen = int(self.canvas.winfo_width())
        except tk.TclError:
            gorunen = 0
        # Yeni ölçü olaydan gelir. Henüz yerleşmemiş eski tuval genişliğini son ölçü sayma.
        if olay >= 80:
            gen = olay
        elif gorunen >= 80:
            gen = gorunen
        else:
            gen = self._gorunen_gen()
        self._icerik_gen = gen
        try:
            self._yatay_sigdir()
        except tk.TclError:
            return
        if not getattr(self, "_ilk_konum", False) and gen > 400:
            self.canvas.yview_moveto(0)
            self._ilk_konum = True
        tek = gen < DAR_ESIK
        if tek != self._tek_sutun:
            self._tek_sutun = tek
            self._yerlestir()
        # Boyut değişince panelleri silip yeniden kurma; sütun yerleşimini birleştir.
        self._boyut_uygula()

    def _ilk_yerlesim(self):
        if not self.winfo_exists():
            return
        try:
            gen = int(self.canvas.winfo_width())
        except tk.TclError:
            return
        if gen >= 80:
            self._boyut(SimpleNamespace(width=gen))
            self._boyut_hemen()

    def _boyut_hemen(self):
        """Bekleyen boyut işini iptal edip yerleşimi ve tek tablo çizimini şimdi bitir."""
        for ad in ("_boyut_after", "_boyut_son_after"):
            aid = getattr(self, ad, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except (tk.TclError, ValueError):
                    pass
                setattr(self, ad, None)
        self._boyut_uygula()
        aid = getattr(self, "_boyut_son_after", None)
        if aid is not None:
            try:
                self.after_cancel(aid)
            except (tk.TclError, ValueError):
                pass
            self._boyut_son_after = None
        # İlk görünüş ve veri gelişi parçalı after beklemesin; her tablo bir kez çizilsin.
        for tablo in self._tablolari_bul():
            genislik = self._tablo_pay_genislik(tablo)
            if genislik:
                _tablo_genislik_uygula(tablo, genislik, metin=True)
        self._kart_font_sigdir()
        try:
            self._yatay_sigdir()
        except tk.TclError:
            pass

    def _boyut_planla(self):
        # Aynı geçiş için tek idle işi. Son ölçü _boyut_bekleyen içinde kalır.
        if getattr(self, "_boyut_after", None) is not None:
            return
        try:
            self._boyut_after = self.after_idle(self._boyut_idle)
        except tk.TclError:
            self._boyut_after = None

    def _boyut_uygula(self):
        self._boyut_after = None
        if not self.winfo_exists():
            return
        if getattr(self, "_boyut_uygula_icinde", False):
            self._boyut_uygula_bekliyor = True
            return
        self._boyut_uygula_icinde = True
        self._boyut_uygula_bekliyor = False
        try:
            self._boyut_uygula_govde()
        finally:
            self._boyut_uygula_icinde = False
            if getattr(self, "_boyut_uygula_bekliyor", False):
                self._boyut_uygula_bekliyor = False
                try:
                    self.after_idle(self._boyut_uygula)
                except tk.TclError:
                    pass

    def _boyut_uygula_govde(self):
        self._cizilen_gen = int(getattr(self, "_icerik_gen", 0) or 0)
        # Önce sütun yerleşimi; yazı sığdırma bir sonraki dilimde, olay döngüsü kilitlenmesin.
        self._metin_nesil = int(getattr(self, "_metin_nesil", 0) or 0) + 1
        try:
            self._yatay_sigdir()
        except tk.TclError:
            pass
        try:
            self._tablolari_sigdir(metin=False)
        except tk.TclError:
            pass
        self._kart_font_sigdir()
        aid = getattr(self, "_boyut_son_after", None)
        if aid is not None:
            try:
                self.after_cancel(aid)
            except (tk.TclError, ValueError):
                pass
            self._boyut_son_after = None
        try:
            self._boyut_son_after = self.after(40, self._boyut_son_uygula)
        except tk.TclError:
            self._boyut_son_after = None

    def _boyut_son_uygula(self):
        self._boyut_son_after = None
        if not self.winfo_exists():
            return
        try:
            tuval = int(self.canvas.winfo_width() or 0)
        except tk.TclError:
            tuval = 0
        hedef = int(getattr(self, "_icerik_gen", 0) or 0)
        # Tuval henüz yeni genişliğe gelmediyse yazı sığdırmayı başlatma; eski metin görünsün.
        if hedef >= 80 and tuval >= 80 and abs(tuval - hedef) > 36:
            try:
                self._boyut_son_after = self.after(30, self._boyut_son_uygula)
            except tk.TclError:
                self._boyut_son_after = None
            return
        self._metin_kuyruk = self._tablolari_bul()
        self._metin_parca(int(getattr(self, "_metin_nesil", 0) or 0))

    def _tablolari_bul(self) -> list:
        bulunan = []

        def gez(w):
            if getattr(w, "_cin_tablo", None) is not None:
                bulunan.append(w)
                return
            try:
                cocuklar = w.winfo_children()
            except tk.TclError:
                return
            for c in cocuklar:
                gez(c)

        try:
            gez(self.ic)
        except tk.TclError:
            return []
        return bulunan

    def _tablo_kutu(self, tablo):
        w = tablo
        while w is not None and not isinstance(w, _Kutu):
            w = getattr(w, "master", None)
        return w

    def _tablo_satir_adedi(self, tablo) -> int:
        """Yan yana panellerde tablo tüm içerik genişliğini almasın."""
        kutu = self._tablo_kutu(tablo)
        if kutu is None:
            return 1
        if getattr(self, "_buyuk", None) is kutu:
            return 1
        satir = getattr(kutu, "master", None)
        if satir is getattr(self, "orta_f", None):
            return 1 if getattr(self, "_buyuk", None) is not None else 3
        if satir is getattr(self, "borc_cari_f", None):
            return 2
        return 1

    def _tablo_pay_genislik(self, tablo) -> int:
        """Tablo genişliği kendi panel payıdır. İçerik genişliği yalnız üst sınır ve eski ölçü içindir."""
        def _gen(widget) -> int:
            try:
                return int(widget.winfo_width() or 0) if widget is not None else 0
            except tk.TclError:
                return 0

        hedef = int(getattr(self, "_icerik_gen", 0) or 0)
        tuval = _gen(self.canvas)
        # Tuval yeni ölçüye geldiyse onu kullan; henüz eski küçükse hedefi son ölçü sayma.
        if hedef >= 80 and tuval >= 80 and abs(tuval - hedef) <= 36:
            ust = tuval
        elif hedef >= 80:
            ust = hedef
        else:
            ust = tuval
        kutu = self._tablo_kutu(tablo)
        kutu_w = _gen(kutu)
        adet = max(1, self._tablo_satir_adedi(tablo))
        beklenen = max(120, (ust - 24) // adet) if ust >= 80 else 0
        pay = kutu_w if kutu_w >= 120 else _gen(tablo.master)
        if beklenen >= 120 and (pay < 120 or pay + 48 < beklenen or pay > beklenen + 48):
            # Panel henüz yerleşmedi veya yanlışlıkla tüm satır genişliğini aldı.
            pay = beklenen
        if pay > 120:
            return max(220, pay - 16)
        return 0

    def _metin_parca(self, nesil: int):
        if nesil != int(getattr(self, "_metin_nesil", 0) or 0) or not self.winfo_exists():
            return
        kuyruk = getattr(self, "_metin_kuyruk", None) or []
        bas = time.perf_counter()
        while kuyruk and (time.perf_counter() - bas) < 0.012:
            tablo = kuyruk.pop(0)
            try:
                if not tablo.winfo_exists():
                    continue
            except tk.TclError:
                continue
            genislik = self._tablo_pay_genislik(tablo)
            if genislik:
                _tablo_genislik_uygula(tablo, genislik, metin=True)
        self._metin_kuyruk = kuyruk
        if kuyruk:
            try:
                self.after(1, lambda n=nesil: self._metin_parca(n))
            except tk.TclError:
                pass
            return
        self._kart_font_sigdir()
        try:
            self._yatay_sigdir()
        except tk.TclError:
            pass

    def _tablolari_sigdir(self, *, metin: bool = True):
        for tablo in self._tablolari_bul():
            genislik = self._tablo_pay_genislik(tablo)
            if genislik:
                _tablo_genislik_uygula(tablo, genislik, metin=metin)

    def _kart_font_sigdir(self):
        gen = int(getattr(self, "_icerik_gen", 0) or 0)
        if gen < 80:
            return
        kart_pay = max(110, (gen - 48) // 5)
        for k in self.kartlar:
            try:
                deger = str(k["deger"].cget("text") or "")
                if deger and deger not in ("…",):
                    k["deger"].configure(
                        font=_sigdir_font(deger, kart_pay - 28, kalin=True, tavan=15, taban=11),
                    )
            except tk.TclError:
                return

    # --- gövde ---
    def _govde(self):
        p = tk.Frame(self.ic, bg=ACIK_BG)
        p.pack(fill="both", expand=True, padx=14, pady=10)
        self._govde_p = p
        self.kartlar_f = tk.Frame(p, bg=ACIK_BG)
        self.kartlar_f.pack(fill="x")
        # Geniş görünümde kartlar tek satır; boş 2. satır minsize boş şerit oluşturmasın
        self.kartlar_f.rowconfigure(0, minsize=78)
        self.kartlar_f.rowconfigure(1, minsize=0, weight=0)
        self.kartlar = [self._kart(i, b) for i, b in enumerate(
            ("Bugün net satış", "Bekleyen siparişler", "Bu ay net satış", "Likit varlıklar", "Bu ay ödenecek toplam"))]

        self.orta_f = tk.Frame(p, bg=ACIK_BG)
        # Kartların hemen altı — ekstra dikey boş şerit yok
        self.orta_f.pack(fill="x", pady=(2, 0))
        turkuaz = "#1F7A8C"
        yesil = "#2E7D4F"
        # Üç eşit panel: Satışlar | Tahsilatlar | Ürün gruplarına göre satışlar
        # Alışlar / Ödemeler girişten kaldırıldı → Satın Alma > Raporlar
        self.k_satis = _Kutu(self.orta_f, "Satışlar", serit=turkuaz, kenar=turkuaz, genislet=self._panel_tik)
        self.k_tahsilat = _Kutu(
            self.orta_f, "Tahsilatlar ve cari işlemler", serit=turkuaz, kenar=turkuaz, genislet=self._panel_tik,
        )
        self.k_urun_grup = _Kutu(
            self.orta_f, "Ürün gruplarına göre satışlar", serit=yesil, kenar=yesil, genislet=self._panel_tik,
        )
        self._urun_grup_parent_id: int | None = None
        self._urun_grup_yol: list[dict] = []
        # Menü raporları için saklı çizim hedefleri (girişte görünmez)
        self.k_alis = None
        self.k_odeme = None
        # Aynı satırda iki eşit panel: Borçlar | Müşteriler/Tedarikçiler
        self.borc_cari_f = tk.Frame(p, bg=ACIK_BG)
        self.borc_cari_f.pack(fill="x", pady=(0, 10))
        self.borc_cari_f.columnconfigure(0, weight=1, uniform="borc_cari")
        self.borc_cari_f.columnconfigure(1, weight=1, uniform="borc_cari")
        self.borc_cari_f.rowconfigure(0, weight=1)
        self.k_borc = _Kutu(self.borc_cari_f, "Borçlar ve ödeme yükü")
        self.k_cari = _Kutu(self.borc_cari_f, "Müşteriler / Tedarikçiler")
        self.k_tedarikci = self.k_cari  # geriye dönük ad (yenile / mutabakat yerleşimi)
        self.k_borc.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        self.k_cari.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.k_mutabakat = _Kutu(p, "Mutabakat bekleyen")
        for deger, ad in (("takvim", "Ödeme takvimi"), ("bakiye", "Borç bakiyeleri")):
            tk.Radiobutton(self.k_borc.sag, text=ad, value=deger, variable=self._takvim_gorunum, indicatoron=False,
                           bg=BEYAZ, fg=LACIVERT, selectcolor=SARI, activebackground=SARI_HOVER, relief="flat",
                           bd=0, padx=10, pady=3, font=FONT_KUCUK, highlightthickness=1,
                           highlightbackground=CIZGI, command=self._borc_ciz).pack(side="left", padx=(4, 0))

        self.k_hizli = _Kutu(p, "Hızlı işlemler")
        self.k_hizli.pack(fill="x", pady=(0, 10))
        self._hizli_islemler()
        self._yerlestir()
        for kutu in (self.k_satis, self.k_tahsilat, self.k_urun_grup, self.k_borc, self.k_cari):
            kutu.durum("Yükleniyor…", PASIF)
            kutu.mesaj("Yükleniyor…", PASIF)

    def _kart(self, i, baslik):
        k = tk.Frame(self.kartlar_f, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI, cursor="hand2")
        serit = SARI if i in (0, 2) else ("#1F7A8C" if i == 1 else LACIVERT)
        tk.Frame(k, bg=serit, height=3).pack(fill="x")
        g = tk.Frame(k, bg=BEYAZ)
        g.pack(fill="both", expand=True, padx=12, pady=8)
        tk.Label(g, text=baslik, bg=BEYAZ, fg=PASIF, font=FONT_ALT).pack(anchor="w")
        deger = tk.Label(g, text="…", bg=BEYAZ, fg=LACIVERT, font=FONT_KART_DEGER)
        deger.pack(anchor="w", pady=(2, 0))
        alt = tk.Label(g, text="Yükleniyor…", bg=BEYAZ, fg=PASIF, font=FONT_KUCUK, justify="left", anchor="w")
        alt.pack(fill="x", anchor="w")
        karsilama = None
        if i == 3:
            karsilama = tk.Label(
                g, text="", bg=BEYAZ, fg=LACIVERT, font=FONT_ALT, justify="left", anchor="w"
            )
            karsilama.pack(fill="x", anchor="w", pady=(4, 0))
        rozet = tk.Label(g, text="", bg=BEYAZ, fg=UYARI, font=FONT_KUCUK)
        rozet.pack(anchor="w")
        kayit = {
            "cerceve": k, "deger": deger, "alt": alt, "karsilama": karsilama,
            "rozet": rozet, "cmd": None, "sarma": 0,
        }

        def sar(e):
            gen = max(120, e.width - 30)
            if abs(gen - kayit["sarma"]) >= 6:
                kayit["sarma"] = gen
                alt.configure(wraplength=gen)
                if karsilama is not None:
                    karsilama.configure(wraplength=gen)

        k.bind("<Configure>", sar)

        def tikla(_e=None):
            if kayit["cmd"]:
                kayit["cmd"]()

        for w in (k, g, deger, alt, rozet, karsilama):
            if w is not None:
                w.bind("<Button-1>", tikla)
        return kayit

    def _yerlestir(self):
        for i, k in enumerate(self.kartlar):
            k["cerceve"].grid(row=0, column=i, sticky="nsew", padx=4, pady=2)
        # Beş özet kartı her genişlikte aynı sırada ve eşit kolonda kalır.
        self.kartlar_f.rowconfigure(0, minsize=72)
        self.kartlar_f.rowconfigure(1, minsize=0, weight=0)
        for c in range(5):
            self.kartlar_f.columnconfigure(c, weight=1, uniform="kart")
        for c in range(3):
            self.orta_f.columnconfigure(c, weight=1, uniform="ucpanel")
        self.orta_f.rowconfigure(0, weight=1)
        self._panelleri_uygula()

    def _panel_tik(self, kutu):
        self._buyuk = None if self._buyuk is kutu else kutu
        self._panelleri_uygula()
        self._boyut_planla()
        self._yatay_sigdir()

    def _esc_panel(self, _e=None):
        if self._buyuk is None:
            return
        w = self.focus_get()
        if isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text)):
            return
        self._buyuk = None
        self._panelleri_uygula()
        self._boyut_planla()
        self._yatay_sigdir()
        return "break"

    def _panelleri_uygula(self):
        paneller = (self.k_satis, self.k_tahsilat, self.k_urun_grup)
        buyuk = self._buyuk
        for i, k in enumerate(paneller):
            if k.genislet_btn is not None:
                k.genislet_btn.configure(text="Üçlü görünüme dön" if buyuk is k else "Büyüt")
            if str(k.winfo_manager()) == "place":
                k.place_forget()
            if buyuk is not None and buyuk is not k:
                k.grid_remove()
                continue
            if buyuk is k:
                k.grid(row=0, column=0, columnspan=3, sticky="nsew", padx=0, pady=(0, 10))
            else:
                padx = (0, 4) if i == 0 else ((4, 0) if i == 2 else (4, 4))
                k.grid(row=0, column=i, columnspan=1, sticky="nsew", padx=padx, pady=(0, 10))
        for c in range(3):
            self.orta_f.columnconfigure(
                c, weight=1, uniform="" if buyuk is not None else "ucpanel",
            )

    # --- hızlı işlemler (eski giriş kısayolları korunur) ---
    def _hizli_islemler(self):
        from ana_panel_ui import HIZLI_ISLEMLER, _hizli_islem_calistir

        g = self.k_hizli.govde
        ust = tk.Frame(g, bg=BEYAZ)
        ust.pack(fill="x", pady=(2, 6))
        app = self.app
        for metin, komut in (("Satış faturası", lambda: app._menu_islemi(app.hizli_fatura_ac)),
                             ("Tahsilat", lambda: app._menu_islemi(app.tahsilat_makbuzu_ac)),
                             ("Ödeme", lambda: app._menu_islemi(app.odeme_makbuzu_ac)),
                             ("Cari listesi", self._cari_listesi)):
            _buton(ust, metin, komut, vurgu=True, padx=14).pack(side="left", padx=(0, 6))
        _buton(ust, "Sabit gider planları", self._sabit_gider).pack(side="left", padx=(12, 0))
        alt = tk.Frame(g, bg=BEYAZ)
        alt.pack(fill="x")
        for i, (etiket, kod) in enumerate(HIZLI_ISLEMLER):
            _buton(alt, etiket, lambda k=kod: _hizli_islem_calistir(app, k), pady=4).grid(
                row=i // 5, column=i % 5, sticky="ew", padx=3, pady=3)
        for c in range(5):
            alt.columnconfigure(c, weight=1)
        self.soz_f = tk.Frame(g, bg=BEYAZ)
        self.soz_f.pack(fill="x", pady=(6, 0))

    def _cari_listesi(self):
        app = self.app
        if not hasattr(app, "cariler_goster"):
            return
        app.sayfa_goster("satislar", ust_duzey=True)

        def ac(deneme=0):
            if getattr(app, "_busy_pending", False) or getattr(app, "_aktif_sayfa", None) != "satislar":
                if deneme < 100:
                    app.after(50, lambda: ac(deneme + 1))
                return
            app._menu_islemi(app.cariler_goster)

        app.after(50, ac)

    def _sabit_gider(self):
        from sabit_gider_ui import SabitGiderPlanlariDialog

        try:
            SabitGiderPlanlariDialog(self.app, on_degisti=lambda: self.yenile())
        except PermissionError as hata:
            messagebox.showwarning("Yetki", str(hata), parent=self)

    def _eski_ekran(self):
        from kar_zarar_tablo_ui import kar_zarar_tablosu_goster

        kar_zarar_tablosu_goster(self.app)

    # --- yenileme ---
    def _parametreler(self) -> tuple[date, int | None]:
        return tarih_oku(self.tarih_e.get()), self._subeler.get(self.sube_cb.get())

    def _tarih_degisti(self):
        try:
            d = tarih_oku(self.tarih_e.get())
        except ValueError as hata:
            messagebox.showwarning("Rapor tarihi", str(hata), parent=self)
            return
        if d > date.today():
            messagebox.showwarning("Rapor tarihi", "Rapor tarihi bugünden sonra olamaz.", parent=self)
            self.tarih_e.delete(0, "end")
            self.tarih_e.insert(0, _tarih_tr(date.today()))
        self.yenile()

    def yenile(self, zorla: bool = False):
        try:
            d, sube = self._parametreler()
        except ValueError as hata:
            messagebox.showwarning("Rapor tarihi", str(hata), parent=self)
            return
        if d > date.today():
            d = date.today()
        anahtar = (d, sube)
        if self._calisan == anahtar and not zorla:
            return
        self._istek += 1
        jeton = self._istek
        self._calisan = anahtar
        self.yenile_btn.configure(state="disabled", text="Hesaplanıyor…")
        self.durum_lbl.configure(text="Hesaplanıyor…", fg=PASIF)
        from ui_bg import arka_planda

        arka_planda(self, lambda: go.ozet(d, sube, zorla=zorla, dahil=GIRIS_OZET_DAHIL),
                    on_ok=lambda s, j=jeton: self._geldi(j, s),
                    on_err=lambda e, j=jeton: self._hata(j, e))

    def _kredi_degisti(self, olay: dict) -> None:
        """Kredi kaydından sonra paneli ve açık ayrıntıları arka planda yeniler."""
        acik = [p for p in self._ayrinti_pencereleri if p.winfo_exists()]
        for p in acik:
            p._kredi_mesaji(olay.get("mesaj") or "")
        if self.winfo_ismapped() or acik:
            self.yenile(zorla=True)

    def _bitti(self, jeton) -> bool:
        if jeton != self._istek or not self.winfo_exists():
            return False
        self._calisan = None
        self.yenile_btn.configure(state="normal", text="Yenile")
        return True

    def _hata(self, jeton, hata):
        if not self._bitti(jeton):
            return
        self.bayat_lbl.configure(text="Güncel değil")
        try:
            from database.giris_ozet_service import _kullanici_hata_mesaji

            kisa = _kullanici_hata_mesaji(hata if isinstance(hata, BaseException) else Exception(str(hata)))
        except Exception:
            kisa = "Veri yüklenemedi"
        self.durum_lbl.configure(text=f"Yenileme başarısız: {kisa}", fg=UYARI)
        # Kartlara SQL basma — tutar alanı — kalsın
        for i in range(len(self.kartlar)):
            deger = self.kartlar[i]["deger"].cget("text")
            if deger in ("…", "Hata", "") or (isinstance(deger, str) and "OperationalError" in deger):
                self._kart_yaz(i, "—", kisa, renk=PASIF)

    def _geldi(self, jeton, sonuc):
        if not self._bitti(jeton):
            return
        self._sonuc = sonuc
        self._sayac = go.degisim_sayaci()
        if not self._imza_sorgusu:
            self._imza_sorgusu = True
            from ui_bg import arka_planda

            def _imza_ok(imza):
                self._imza_sorgusu = False
                if self.winfo_exists():
                    self._imza = imza

            arka_planda(
                self,
                go.giris_degisim_imzasi,
                on_ok=_imza_ok,
                on_err=lambda _e: setattr(self, "_imza_sorgusu", False),
            )
        self.bayat_lbl.configure(text="")
        sure = sonuc.get("sureler", {}).get("toplam", 0) / 1000
        ek = " · önbellekten" if sonuc.get("onbellek") else f" · {sayi_tr(sure, 1)} sn"
        if sonuc.get("veri_degisti"):
            ek += " · hesap sırasında veri değişti"
        self.durum_lbl.configure(text=f"Son yenileme: {sonuc['zaman']:%d.%m.%Y %H:%M:%S}{ek}", fg=PASIF)
        try:
            self._ciz(sonuc)
        except Exception as hata:  # noqa: BLE001 — çizim hatası eski veriyi bozmasın
            import logging

            logging.getLogger("giris_paneli").exception("GİRİŞ çizimi")
            self.bayat_lbl.configure(text="Güncel değil")
            self.durum_lbl.configure(text=f"Ekran çizilemedi: {hata}", fg=UYARI)
        if sonuc["tarih"] == date.today():
            self._soz_hatirlatma()

    def _yokla_iptal(self, _event=None):
        aid = getattr(self, "_yokla_after", None)
        if aid is not None:
            try:
                self.after_cancel(aid)
            except Exception:  # noqa: BLE001
                pass
            self._yokla_after = None
        bid = getattr(self, "_boyut_after", None)
        if bid is not None:
            try:
                self.after_cancel(bid)
            except Exception:  # noqa: BLE001
                pass
            self._boyut_after = None
        sid = getattr(self, "_boyut_son_after", None)
        if sid is not None:
            try:
                self.after_cancel(sid)
            except Exception:  # noqa: BLE001
                pass
            self._boyut_son_after = None
        self._metin_nesil = int(getattr(self, "_metin_nesil", 0) or 0) + 1
        self._metin_kuyruk = []

    def _imza_hatasi(self, _hata=None):
        self._imza_sorgusu = False
        self._baglanti_koptu = True

    def _imza_geldi(self, imza):
        self._imza_sorgusu = False
        if not self.winfo_exists() or self._calisan is not None:
            return
        if getattr(self, "_baglanti_koptu", False):
            self._baglanti_koptu = False
            self._imza = imza
            self.bayat_lbl.configure(text="Güncel değil")
            self.yenile(zorla=True)
            return
        once = getattr(self, "_imza", None)
        if once is None:
            self._imza = imza
            return
        if imza != once:
            self._imza = imza
            self.bayat_lbl.configure(text="Güncel değil")
            self.yenile(zorla=True)

    def _yokla(self):
        if not self.winfo_exists():
            return
        try:
            acik_odeme = False
            if not self.winfo_ismapped():
                for pencere in getattr(self, "_ayrinti_pencereleri", ()):
                    try:
                        if (getattr(pencere, "_odeme_kapsami", None) is not None
                                or getattr(pencere, "_borc_kapsami", None) is not None
                                or getattr(pencere, "_yenileme_kapsami", None) is not None
                                or getattr(pencere, "_liste_turu", None) == LISTE_CARI_BAKIYE
                                or getattr(pencere, "_likit_liste", False)) and pencere.winfo_exists():
                            acik_odeme = True
                            break
                    except tk.TclError:
                        continue
            if self._sonuc is not None and self._calisan is None and (self.winfo_ismapped() or acik_odeme):
                bugun = date.today()
                onceki_gun = getattr(self, "_izlenen_gun", None) or bugun
                self._izlenen_gun = bugun
                if bugun != onceki_gun:
                    try:
                        if tarih_oku(self.tarih_e.get()) == onceki_gun:
                            self.tarih_e.delete(0, "end")
                            self.tarih_e.insert(0, _tarih_tr(bugun))
                    except (ValueError, tk.TclError):
                        pass
                    self.bayat_lbl.configure(text="Güncel değil")
                    self.yenile(zorla=True)
                elif go.degisim_sayaci() != self._sayac:
                    self.bayat_lbl.configure(text="Güncel değil")
                    self.yenile()
                elif not self._imza_sorgusu:
                    self._imza_sorgusu = True
                    from ui_bg import arka_planda

                    arka_planda(
                        self,
                        go.giris_degisim_imzasi,
                        on_ok=self._imza_geldi,
                        on_err=self._imza_hatasi,
                    )
        finally:
            if self.winfo_exists():
                self._yokla_after = self.after(YOKLAMA_MS, self._yokla)

    def _soz_hatirlatma(self):
        def metin():
            from database.odeme_sozu_service import OdemeSozuService

            return OdemeSozuService.hatirlatma_metni()

        def goster(m):
            if not self.soz_f.winfo_exists():
                return
            for w in self.soz_f.winfo_children():
                w.destroy()
            if not m:
                return
            tk.Label(self.soz_f, text="Ödeme sözü hatırlatması: " + m, bg=BEYAZ, fg=UYARI, font=FONT_KUCUK,
                     justify="left", wraplength=800).pack(side="left")

            def ac():
                from odeme_sozu_ui import OdemeSozleriMerkezDialog

                OdemeSozleriMerkezDialog(self.app)

            _buton(self.soz_f, "Ödeme Sözleri Takvimi", ac, pady=3).pack(side="right")

        from ui_bg import arka_planda

        arka_planda(self, metin, on_ok=goster, on_err=lambda _e: None)

    # --- ayrıntı ---
    def _borc_kapsami_yap(self, sutun, d, satir=None, *, odenmis=False) -> dict:
        from database.session_manager import oturum

        return {"sutun": sutun, "satir": satir, "tarih": d, "odenmis": odenmis,
                "sube_id": (self._sonuc or {}).get("sube_id"),
                "firma": (oturum.company_id, oturum.db_path)}

    def _ac(self, baslik, kalemler, aciklama="", *, odenmis_kalemler=None, odeme_kapsami=None, borc_kapsami=None,
            liste_turu=None, yenileme=None):
        liste = list(kalemler)
        not_metin = aciklama or ""
        if (baslik or "").startswith("Net satış"):
            liste = net_satis_ayrinti_kalemleri(liste)
            if NET_SATIS_AYRINTI_ACIKLAMA not in not_metin:
                not_metin = (
                    f"{not_metin} · {NET_SATIS_AYRINTI_ACIKLAMA}".strip(" ·")
                    if not_metin
                    else NET_SATIS_AYRINTI_ACIKLAMA
                )
        pencere = AyrintiPenceresi(
            self,
            baslik,
            liste,
            aciklama=not_metin,
            panel=self,
            odenmis_kalemler=odenmis_kalemler,
            borc_kapsami=borc_kapsami,
            liste_turu=liste_turu or (LISTE_PLAN if borc_kapsami is not None else
                                      LISTE_ISLEM if odeme_kapsami is not None else None),
            yenileme_kapsami=yenileme,
        )
        if odeme_kapsami is not None:
            pencere._odeme_kapsami = dict(odeme_kapsami)
            pencere._odeme_uyarilarini_yaz(odeme_kapsami.get("uyarilar") or [])
            pencere._ozet_guncelle()
        self._ayrinti_pencereleri.append(pencere)

        def _unut(event, p=pencere):
            if event.widget is not p:
                return
            try:
                self._ayrinti_pencereleri.remove(p)
            except ValueError:
                pass

        pencere.bind("<Destroy>", _unut, add="+")
        return pencere

    def _acik_ayrintilari_yenile(self, sonuc: dict) -> None:
        """Panel yenilenince açık net satış ayrıntısı eski kapanan/kalan satırını tutmasın."""
        for pencere in list(self._ayrinti_pencereleri):
            try:
                if not pencere.winfo_exists():
                    continue
            except tk.TclError:
                continue
            paket = pencere._kalemleri_sonuctan(sonuc)
            if paket is None:
                continue
            if len(paket) == 3:
                kalemler, hata, odenmis = paket
            else:
                kalemler, hata = paket
                odenmis = None
            pencere.kalemleri_yenile(kalemler, hata=hata, odenmis_kalemler=odenmis)

    def _hucre(self, tutar, baslik, kalemler, *, kalin=False, aciklama="", renk=None, odeme_kapsami=None,
               borc_kapsami=None, liste_turu=None, yenileme=None):
        h = {"m": _tl(tutar), "kalin": kalin}
        if renk:
            h["renk"] = renk
        if tutar is not None and kalemler is not None:
            kopya = list(kalemler)
            if liste_turu is not None or yenileme is not None:
                h["cmd"] = lambda k=kopya, b=baslik, a=aciklama, t=liste_turu, y=yenileme: self._ac(
                    b, k, a, liste_turu=t, yenileme=y)
            elif borc_kapsami is not None:
                h["cmd"] = lambda k=kopya, b=baslik, a=aciklama, o=dict(borc_kapsami): self._ac(
                    b, k, a, borc_kapsami=o)
            elif odeme_kapsami is not None:
                kapsam = dict(odeme_kapsami)
                h["cmd"] = lambda k=kopya, b=baslik, a=aciklama, o=kapsam: self._ac(b, k, a, odeme_kapsami=o)
            else:
                h["cmd"] = lambda k=kopya, b=baslik, a=aciklama: self._ac(b, k, a)
        return h

    # --- çizim ---
    def _yarim_panel_mi(self, parent) -> bool:
        """Borçlar | Cari iki eşit paneli içinde mi?"""
        w = parent
        hedef = getattr(self, "borc_cari_f", None)
        for _ in range(8):
            if w is None or hedef is None:
                return False
            if w is hedef:
                return True
            try:
                w = w.master
            except tk.TclError:
                return False
        return False

    def _panel_tablo(self, parent, basliklar, satirlar, **kw):
        genislik = kw.pop("genislik", None)
        if genislik is None:
            try:
                pw = int(parent.winfo_width() or 0)
            except tk.TclError:
                pw = 0
            if pw > 120:
                genislik = max(220, pw - 16)
            else:
                gen = int(getattr(self, "_icerik_gen", 0) or 0)
                if gen < 80:
                    gorunen = getattr(self, "_gorunen_gen", None)
                    gen = int(gorunen()) if callable(gorunen) else 880
                yarim = getattr(self, "_yarim_panel_mi", None)
                if callable(yarim) and yarim(parent):
                    genislik = max(220, (gen - 40) // 2)
                else:
                    parca = 1 if getattr(self, "_buyuk", None) is not None else 3
                    genislik = max(220, (gen - 160) // parca)
        tablo = _tablo(parent, basliklar, satirlar, genislik=int(genislik), **kw)
        try:
            tablo._cin_panel = self
        except Exception:
            pass
        return tablo

    def _ciz(self, s: dict):
        d = s["tarih"]
        self._kartlari_ciz(s)
        self._satis_ciz(s["satis"], d)
        self._tahsilat_ciz(s["tahsilat"], d)
        ug = s.get("urun_grup")
        if self._urun_grup_parent_id is not None:
            # Tarih/şube yenilemesinde seçili grup yolunu koru
            self._urun_grup_yenile_drill(d, s.get("sube_id"))
        elif ug and not ug.get("yuklenmedi"):
            self._urun_grup_ciz(ug, d)
        else:
            self._urun_grup_ciz(
                ug or {"durum": go.HATA, "mesaj": "Grup özeti yok"}, d,
            )
        if self.k_alis is not None and not (s.get("alis") or {}).get("yuklenmedi"):
            self._alis_ciz(s.get("alis") or {"durum": go.HATA, "mesaj": "Alış özeti yok"}, d)
        if self.k_odeme is not None and not (s.get("odeme") or {}).get("yuklenmedi"):
            self._odeme_ciz(s.get("odeme") or {"durum": go.HATA, "mesaj": "Ödeme özeti yok"}, d)
        self._acik_ayrintilari_yenile(s)
        self._not_hizala()
        self._borc_ciz()
        self._mutabakat_ciz(s.get("mutabakat") or {})
        self._cari_ozet_ciz(s["tedarikci_acik"])
        try:
            y0 = float(self.canvas.yview()[0])
        except (tk.TclError, TypeError, ValueError, IndexError):
            y0 = 0.0
        self._boyut_hemen()
        try:
            # İlk veri gelişinde kartlar üstte kalsın; sonraki yenileme kaydırma yerini korur.
            if not getattr(self, "_ilk_veri_konum", False):
                self.canvas.yview_moveto(0)
                self._ilk_veri_konum = True
            else:
                self.canvas.yview_moveto(y0)
        except tk.TclError:
            pass

    def _urun_grup_yenile_drill(self, d: date, sube_id):
        """Seçili grup yolu için arka planda yeniden hesapla."""
        parent = self._urun_grup_parent_id
        from ui_bg import arka_planda
        from database.database import get_session
        from database.giris_ozet_service import _Baglam, urun_grubu_satis_bolumu

        def hesapla():
            with get_session() as session:
                b = _Baglam(session, d, date.today(), sube_id)
                return urun_grubu_satis_bolumu(b, parent_id=parent)

        def geldi(bolum):
            if not self.winfo_exists():
                return
            if self._urun_grup_parent_id != parent:
                return
            self._urun_grup_ciz(bolum, d)

        def hata(e):
            if not self.winfo_exists():
                return
            self._urun_grup_ciz({"durum": go.HATA, "mesaj": str(e)}, d)

        arka_planda(self, hesapla, on_ok=geldi, on_err=hata)

    def _urun_grup_ciz(self, bolum: dict, d: date):
        k = self.k_urun_grup
        if k is None:
            return
        if not self._hazirla(k, bolum):
            return
        yol = list(bolum.get("yol") or [])
        self._urun_grup_yol = yol
        self._urun_grup_parent_id = bolum.get("parent_id")
        nav = tk.Frame(k.govde, bg=BEYAZ)
        nav.pack(fill="x", pady=(0, 4))
        yol_metin = "Ana gruplar"
        if yol:
            yol_metin = "Ana gruplar > " + " > ".join(x.get("ad") or "" for x in yol)
        tk.Label(
            nav, text=yol_metin, bg=BEYAZ, fg=PASIF, font=FONT_KUCUK, anchor="w",
            wraplength=max(180, getattr(self, "_sarma", 0) or 240),
        ).pack(side="left", fill="x", expand=True)
        if self._urun_grup_parent_id is not None:
            _buton(nav, "Ana gruplar", lambda: self._urun_grup_git(None), pady=2).pack(side="right", padx=2)
            if len(yol) >= 2:
                ust_id = yol[-2]["id"]
            else:
                ust_id = None
            _buton(nav, "Üst gruba dön", lambda u=ust_id: self._urun_grup_git(u), pady=2).pack(
                side="right", padx=2,
            )
        gun_etiket = f"Günlük ({_tarih_tr(d)})"
        ay_bas = go.donemler(d)["ay"][0]
        ay_etiket = f"Aylık ({_tarih_tr(ay_bas)}–{_tarih_tr(d)})"
        fifo_etiket = f"FIFO stok ({_tarih_tr(d)})"
        satirlar = []
        for s in bolum.get("satirlar") or []:
            tam_ad = (s.get("ad") or "").strip()
            goster = ("▸ " + tam_ad) if s.get("cocuk_var") else tam_ad
            hucre_ad = {"m": goster, "tam": tam_ad}
            if s.get("tur") == "grup" and s.get("cocuk_var"):
                gid = s.get("id")
                hucre_ad["cmd"] = lambda g=gid: self._urun_grup_git(int(g))
                hucre_ad["renk"] = LACIVERT
            gun_net = s.get("gunluk_net")
            ay_net = s.get("aylik_net")
            fifo_stok = s.get("fifo_stok")
            kapsam = {
                "tur": s.get("tur") or "grup",
                "hedef_id": s.get("id"),
                "ad": tam_ad,
            }
            satirlar.append([
                hucre_ad,
                {
                    "m": _tl(gun_net), "kalin": False, "sayi": True,
                    "cmd": lambda k=kapsam, t=gun_net: self._urun_grup_urun_ac(k, "gunluk", t),
                    "renk": LACIVERT,
                },
                {
                    "m": _tl(ay_net), "kalin": False, "sayi": True,
                    "cmd": lambda k=kapsam, t=ay_net: self._urun_grup_urun_ac(k, "aylik", t),
                    "renk": LACIVERT,
                },
                {
                    "m": _tl(fifo_stok), "kalin": False, "sayi": True,
                    "cmd": lambda k=kapsam, t=fifo_stok: self._urun_grup_urun_ac(k, "aylik", t, sekme="fifo"),
                    "renk": LACIVERT,
                },
            ])
        genel = bolum.get("genel") or {}
        secili = bolum.get("secili_toplam")
        if secili is not None:
            # Seçilen grup toplamı = ekrandaki alt kırılım özeti; ürün listesi genel kapsama gitmez
            satirlar.append([
                {"m": "Seçilen grup toplamı", "tam": "Seçilen grup toplamı", "kalin": True},
                {"m": _tl(secili.get("gunluk")), "kalin": True, "sayi": True},
                {"m": _tl(secili.get("aylik")), "kalin": True, "sayi": True},
                {"m": _tl(secili.get("fifo_stok")), "kalin": True, "sayi": True},
            ])
            toplam_ix = (len(satirlar) - 1,)
        else:
            genel_kapsam = {"tur": "genel", "hedef_id": None, "ad": "GENEL TOPLAM"}
            satirlar.append([
                {"m": "GENEL TOPLAM", "tam": "GENEL TOPLAM", "kalin": True},
                {
                    "m": _tl(genel.get("gunluk")), "kalin": True, "sayi": True,
                    "cmd": lambda k=genel_kapsam, t=genel.get("gunluk"): self._urun_grup_urun_ac(k, "gunluk", t),
                    "renk": LACIVERT,
                },
                {
                    "m": _tl(genel.get("aylik")), "kalin": True, "sayi": True,
                    "cmd": lambda k=genel_kapsam, t=genel.get("aylik"): self._urun_grup_urun_ac(k, "aylik", t),
                    "renk": LACIVERT,
                },
                {
                    "m": _tl(genel.get("fifo_stok")), "kalin": True, "sayi": True,
                    "cmd": lambda k=genel_kapsam, t=genel.get("fifo_stok"): self._urun_grup_urun_ac(
                        k, "aylik", t, sekme="fifo"
                    ),
                    "renk": LACIVERT,
                },
            ])
            toplam_ix = (len(satirlar) - 1,)
        self._panel_tablo(
            k.govde,
            ["Ürün grubu", gun_etiket, ay_etiket, fifo_etiket],
            satirlar,
            toplam_satirlari=toplam_ix,
            izgara=True,
            tek_satir_etiket=True,
        )
        k.notlar(bolum.get("uyarilar") or [], ())

    def _urun_grup_git(self, parent_id: int | None):
        self._urun_grup_parent_id = parent_id
        try:
            d, sube = self._parametreler()
        except ValueError:
            return
        self.k_urun_grup.temizle()
        self.k_urun_grup.durum("Yükleniyor…", PASIF)
        self._urun_grup_yenile_drill(d, sube)

    def _urun_grup_urun_ac(self, kapsam: dict, donem: str, beklenen, sekme: str = "satis"):
        """Günlük/aylık tutara tıklanınca satılan ürün listesini, FIFO hücresine tıklanınca FIFO
        stok bileşenlerini aç (grup drill'den ayrı; özetle aynı dağıtım)."""
        fifo = sekme == "fifo"
        try:
            d, sube = self._parametreler()
        except ValueError as hata:
            messagebox.showwarning("Rapor tarihi", str(hata), parent=self)
            return
        tur = (kapsam or {}).get("tur") or "grup"
        hedef = (kapsam or {}).get("hedef_id")
        if tur == "dogrudan" and isinstance(hedef, str) and hedef.startswith("dogrudan:"):
            try:
                hedef = int(hedef.split(":", 1)[1])
            except ValueError:
                hedef = self._urun_grup_parent_id
        ad = (kapsam or {}).get("ad") or ""
        yol = list(self._urun_grup_yol or [])
        from ui_bg import arka_planda
        from database.database import get_session
        from database.giris_ozet_service import _Baglam, urun_grubu_urun_detayi

        def hesapla():
            with get_session() as session:
                b = _Baglam(session, d, date.today(), sube)
                return urun_grubu_urun_detayi(
                    b,
                    tur=tur,
                    hedef_id=hedef,
                    donem=donem,
                    beklenen_net=None if fifo else beklenen,
                    fifo_dahil=fifo,
                    beklenen_fifo=beklenen if fifo else None,
                )

        def geldi(sonuc):
            if not self.winfo_exists():
                return
            UrunGrupSatisDetayPenceresi(
                self,
                sonuc,
                rapor_tarihi=d,
                sube_adi=self.sube_cb.get(),
                yol=yol,
                grup_ad=ad,
                sekme=sekme,
            )

        def hata(e):
            if not self.winfo_exists():
                return
            messagebox.showerror("Ürün satışları", str(e), parent=self)

        arka_planda(self, hesapla, on_ok=geldi, on_err=hata)

    @staticmethod
    def _kullanilamaz(bolum: dict) -> str | None:
        if bolum["durum"] == go.YETKISIZ:
            return "Yetkisiz"
        if bolum["durum"] == go.HATA:
            return "Hata"
        return None

    def _kart_yaz(self, i, deger, alt, rozet="", cmd=None, renk=LACIVERT):
        k = self.kartlar[i]
        kart_pay = max(110, ((getattr(self, "_icerik_gen", 0) or 1280) - 48) // 5)
        k["deger"].configure(
            text=deger, fg=renk,
            font=_sigdir_font(deger, kart_pay - 28, kalin=True, tavan=15, taban=11),
        )
        k["alt"].configure(text=alt)
        k["rozet"].configure(text=rozet)
        k["cmd"] = cmd
        k["cerceve"].configure(cursor="hand2" if cmd else "arrow")

    def _kartlari_ciz(self, s):
        d = s["tarih"]
        sat = s["satis"]
        engel = self._kullanilamaz(sat)
        if engel:
            # Hata/yetkisiz: tutar 0,00 değil; — + kısa mesaj (SQL kartta yok)
            alt = sat.get("mesaj") or (
                "Bu bölümü görüntüleme yetkiniz yok." if engel == "Yetkisiz" else "Veri yüklenemedi"
            )
            for i in (0, 2):
                self._kart_yaz(i, "—", alt, renk=PASIF)
        else:
            dn = go.donemler(d)
            for i, ad in ((0, "bugun"), (2, "ay")):
                r = sat["satirlar"][ad]
                kal = [x for x in sat["kalemler"] if go._icinde(x["tarih"], dn[ad])]
                alt = (
                    f"{sayi_tr(r['belge_adedi'])} belge · "
                    f"{para_tr(r['onceki_net'])} · "
                    f"{_yuzde(r['yuzde'], r['yuzde_mesaj'])}"
                )
                rozet = "Gün devam ediyor" if sat.get("gun_devam") else ""
                self._kart_yaz(
                    i,
                    para_tr(r["net"]),
                    alt,
                    rozet,
                    cmd=lambda k=kal, a=ad: self._ac(
                        f"Net satış — {'bugün' if a == 'bugun' else 'bu ay'}",
                        k,
                        aciklama=NET_SATIS_AYRINTI_ACIKLAMA,
                        liste_turu=LISTE_ISLEM,
                    ),
                )
        self._bekleyen_kart_ciz(s.get("bekleyen_siparis") or {})
        v = s["likit"]
        engel = self._kullanilamaz(v)
        if engel:
            alt = v.get("mesaj") or (
                "Bu bölümü görüntüleme yetkiniz yok." if engel == "Yetkisiz" else "Veri yüklenemedi"
            )
            self._kart_yaz(3, "—", alt, renk=PASIF)
        else:
            # Varsayılan argüman zorunlu: sonraki satırda `kal` borç kalemlerine yazılırsa
            # geç bağlanan lambda boş/yanlış liste açıyordu (kart tutarı ≠ ayrıntı).
            likit_kal = list(v.get("kalemler") or [])
            uyari_metin = " · ".join(v.get("uyarilar") or [])
            grup = v.get("grup_katki") or {}
            grup_sira = ("Kasa", "Banka mevduatı", "KMH", "POS", "Yatırım")
            grup_metin = " · ".join(
                f"{ad} {para_tr(grup[ad])}" for ad in grup_sira if ad in grup
            )
            acik = " ".join(v.get("notlar") or []) or (
                "Rapor tarihindeki likit katkı (kasa, mevduat/KMH, açık net POS, yatırım)."
            )
            if grup_metin:
                acik = f"{acik} Grup katkıları: {grup_metin}."
            if uyari_metin:
                acik = f"{acik} {uyari_metin}"
            likit_alt = grup_metin
            self._kart_yaz(
                3,
                para_tr(v["likit"]),
                likit_alt,
                cmd=lambda k=likit_kal, a=acik: self._ac(
                    "Likit varlıklar — kasa, banka, POS ve yatırım", k, aciklama=a, liste_turu=LISTE_OZET
                ),
            )
        oran = s.get("karsilama") or {}
        etiket = self.kartlar[3].get("karsilama")
        if etiket is not None:
            satir = oran.get("satir") or "Bu ayki ödemeleri karşılama: Veriler yükleniyor"
            etiket.configure(text=satir)
        b = s["borc"]
        engel = self._kullanilamaz(b)
        if engel:
            alt = b.get("mesaj") or (
                "Bu bölümü görüntüleme yetkiniz yok." if engel == "Yetkisiz" else "Veri yüklenemedi"
            )
            self._kart_yaz(4, "—", alt, renk=PASIF)
        else:
            t = b["toplam"]
            rozet = []
            if t["vadesiz"] > 0:
                rozet.append("Vade eksik")
            if b.get("eksik"):
                rozet.append("Eksik veri")
            if b["durum"] == go.TARIHSEL_YOK:
                rozet.append("Bilinen tutarlar")
            elif b["durum"] == go.EKSIK and b.get("eksik"):
                rozet.append("Bilinen ödemeler — eksik kapsam")
            borc_kal = go.sutun_kalemleri(b["kalemler"], d, "ay1")
            odenmis_kal = go.sutun_kalemleri(
                b.get("odenmis_kredi_kalemleri") or [], d, "ay1", yalniz_acik=False
            )
            self._kart_yaz(
                4,
                para_tr(t["ay1"]),
                f"Bu ay ödenecek toplam · {go.ay_etiket(go.ay_araliklari(d)['ay1'][0])} · "
                f"vadesi geçmiş {para_tr(t['gecikmis'])} · vadesiz {para_tr(t['vadesiz'])}"
                + f" · İçinde KMH: {para_tr(b.get('kmh') or 0)}",
                " · ".join(rozet),
                cmd=lambda k=borc_kal, o=odenmis_kal, bk=self._borc_kapsami_yap("ay1", d, odenmis=True): self._ac(
                    "Bu ay ödenecek toplam", k, odenmis_kalemler=o, borc_kapsami=bk
                ),
            )

    def _bekleyen_kart_ciz(self, bolum: dict):
        engel = self._kullanilamaz(bolum) if bolum.get("durum") else "Hata"
        if not bolum.get("durum"):
            self._kart_yaz(1, "—", "Bekleyen siparişler okunamadı.", renk=PASIF, cmd=lambda b=bolum: self._bekleyen_ac(b))
            return
        if engel:
            alt = bolum.get("mesaj") or (
                "Bu bölümü görüntüleme yetkiniz yok." if engel == "Yetkisiz" else "Veri yüklenemedi"
            )
            self._kart_yaz(
                1, "—", alt, renk=PASIF,
                cmd=None if engel == "Yetkisiz" else (lambda b=dict(bolum): self._bekleyen_ac(b)),
            )
            return
        tutar = bolum.get("bekleyen_tutar")
        if tutar is None:
            self._kart_yaz(1, "—", "Bekleyen siparişler okunamadı.", renk=PASIF, cmd=lambda b=dict(bolum): self._bekleyen_ac(b))
            return
        adet = int(bolum.get("adet") or 0)
        kismen = int(bolum.get("kismen_adet") or 0)
        self._kart_yaz(
            1,
            f"{para_tr(tutar)} TL",
            f"{sayi_tr(adet)} sipariş · {sayi_tr(kismen)} kısmen tamamlandı",
            cmd=lambda b=dict(bolum): self._bekleyen_ac(b),
        )

    def _bekleyen_ac(self, bolum: dict):
        from bekleyen_satis_siparis_ui import BekleyenSatisSiparisleriPenceresi

        def yenile():
            if self.winfo_exists():
                self.yenile(zorla=True)

        pencere = BekleyenSatisSiparisleriPenceresi(self.winfo_toplevel(), bolum, on_degisti=yenile)
        pencere.bind("<Destroy>", lambda e: yenile() if e.widget is pencere else None)

    def _hazirla(self, kutu: _Kutu, bolum: dict) -> bool:
        kutu.temizle()
        durum = bolum["durum"]
        renk = {go.HAZIR: BASARI, go.BOS: PASIF, go.HATA: UYARI, go.YETKISIZ: UYARI}.get(durum, UYARI)
        kutu.durum(go.DURUM_ADI.get(durum, durum), renk)
        if durum in (go.YETKISIZ, go.HATA):
            kutu.mesaj(bolum.get("mesaj") or go.DURUM_ADI[durum], UYARI)
            return False
        return True

    def _satis_ciz(self, sat, d):
        k = self.k_satis
        if not self._hazirla(k, sat):
            return
        if sat.get("gun_devam"):
            k.durum("Hazır · Gün devam ediyor", BASARI)
        dn = go.donemler(d)
        kal = sat["kalemler"]

        def sec(aralik, tur=None):
            return [x for x in kal if go._icinde(x["tarih"], aralik) and (tur is None or x["tur"] == tur)]

        b, a = sat["satirlar"]["bugun"], sat["satirlar"]["ay"]
        satirlar = []
        for ad, alan, tur in (("Satış belgesi adedi", "belge_adedi", None), ("Satış tutarı", "satis_tutari", "satis"),
                              ("İade adedi", "iade_adedi", None), ("İade tutarı", "iade_tutari", "iade"),
                              ("Net satış", "net", ""), ("KDV hariç net satış", "kdv_haric_net", None),
                              ("Net KDV", "net_kdv", None),
                              ("Önceki dönem net satış", "onceki_net", "onceki"), ("Fark", "fark", None),
                              ("Değişim %", "yuzde", None)):
            satir = [ad]
            for r, ak, ok in ((b, "bugun", "onceki_gun"), (a, "ay", "onceki_ay")):
                v = r[alan]
                if alan in ("belge_adedi", "iade_adedi"):
                    satir.append(sayi_tr(v))
                elif alan == "yuzde":
                    satir.append(_yuzde(v, r["yuzde_mesaj"]))
                elif tur is None:
                    satir.append({"m": _tl(v), "renk": UYARI if alan == "fark" and v < 0 else None})
                else:
                    aralik = dn[ok] if tur == "onceki" else dn[ak]
                    liste = sec(aralik, None if tur in ("", "onceki") else tur)
                    if tur == "iade":
                        liste = [{**x, "tutar": -x["tutar"]} for x in liste]
                    satir.append(self._hucre(v, f"{ad} — {_tarih_tr(aralik[0])}–{_tarih_tr(aralik[1])}", liste,
                                             kalin=alan == "net", liste_turu=LISTE_ISLEM,
                                             yenileme=yenileme_kapsami(self, "satis", tur,
                                                                       ok if tur == "onceki" else ak, d)))
            satirlar.append(satir)
        self._panel_tablo(
            k.govde,
            ["", f"Bugün ({_tarih_tr(d)})", f"Bu ay ({_tarih_tr(dn['ay'][0])}–{_tarih_tr(d)})"],
            satirlar,
            toplam_satirlari=(4,),
            izgara=True,
            tek_satir_etiket=True,
        )
        k.notlar(sat.get("uyarilar") or [], ())

    def _alis_ciz(self, sat, d):
        k = self.k_alis
        if k is None:
            return
        if not self._hazirla(k, sat):
            return
        if sat.get("gun_devam"):
            k.durum("Hazır · Gün devam ediyor", BASARI)
        dn = go.donemler(d)
        kal = sat.get("kalemler") or []

        def sec(aralik, tur=None):
            return [x for x in kal if go._icinde(x["tarih"], aralik) and (tur is None or x["tur"] == tur)]

        b, a = sat["satirlar"]["bugun"], sat["satirlar"]["ay"]
        satirlar = []
        for ad, alan, tur in (
            ("Alış belgesi adedi", "belge_adedi", None),
            ("Alış tutarı", "satis_tutari", "alis"),
            ("Alış iade adedi", "iade_adedi", None),
            ("Alış iade tutarı", "iade_tutari", "iade"),
            ("Net alış", "net", ""),
            ("KDV hariç net alış", "kdv_haric_net", None),
            ("Net alış KDV'si", "net_kdv", None),
            ("Önceki dönem net alış", "onceki_net", "onceki"),
            ("Fark", "fark", None),
            ("Değişim %", "yuzde", None),
        ):
            satir = [ad]
            for r, ak, ok in ((b, "bugun", "onceki_gun"), (a, "ay", "onceki_ay")):
                v = r[alan]
                if alan in ("belge_adedi", "iade_adedi"):
                    satir.append(sayi_tr(v))
                elif alan == "yuzde":
                    satir.append(_yuzde(v, r["yuzde_mesaj"]))
                elif tur is None:
                    satir.append({"m": _tl(v), "renk": UYARI if alan == "fark" and v < 0 else None})
                else:
                    aralik = dn[ok] if tur == "onceki" else dn[ak]
                    liste = sec(aralik, None if tur in ("", "onceki") else tur)
                    if tur == "iade":
                        liste = [{**x, "tutar": -x["tutar"]} for x in liste]
                    satir.append(self._hucre(
                        v, f"{ad} — {_tarih_tr(aralik[0])}–{_tarih_tr(aralik[1])}", liste, kalin=alan == "net",
                        liste_turu=LISTE_ISLEM,
                        yenileme=yenileme_kapsami(self, "alis", tur, ok if tur == "onceki" else ak, d),
                    ))
            satirlar.append(satir)
        self._panel_tablo(
            k.govde,
            ["", f"Bugün ({_tarih_tr(d)})", f"Bu ay ({_tarih_tr(dn['ay'][0])}–{_tarih_tr(d)})"],
            satirlar,
            toplam_satirlari=(4,),
        )
        k.notlar(sat.get("uyarilar") or [], ())

    def _not_hizala(self):
        """Üç panelin not alanı aynı yükseklikte; tablo satırları kaymaz."""
        paneller = [self.k_satis, self.k_tahsilat, self.k_urun_grup]
        try:
            dolu = [p for p in paneller if p.not_f.winfo_children()]
            h = max((p.not_f.winfo_reqheight() for p in dolu), default=0)
        except tk.TclError:
            return
        for p in paneller:
            try:
                if not p.not_f.winfo_children():
                    p.not_f.pack_forget()
                    continue
                if p.not_f.winfo_manager() != "pack":
                    p.not_f.pack(fill="x", padx=6, pady=(0, 6))
                p.not_f.pack_propagate(False)
                p.not_f.configure(height=max(h, 1))
            except tk.TclError:
                return

    def _tahsilat_ciz(self, th, d):
        k = self.k_tahsilat
        if not self._hazirla(k, th):
            return
        dn = go.donemler(d)
        listeler = {go.NAKIT: [x for x in th["gercek"] if x["yontem"] == go.NAKIT],
                    go.HAVALE: [x for x in th["gercek"] if x["yontem"] == go.HAVALE],
                    go.KART: [x for x in th["gercek"] if x["yontem"] == go.KART],
                    go.VIRMAN: th["virmanlar"], go.MUS_TED: th["mus_ted"]}

        def hucreler(liste, ad, deger, aralik_kod):
            aralik = dn[aralik_kod]
            sec = [x for x in liste if go._icinde(x["tarih"], aralik)]
            return [sayi_tr(deger["adet"]),
                    self._hucre(deger["tutar"], f"{ad} — {_tarih_tr(aralik[0])}–{_tarih_tr(aralik[1])}", sec,
                                liste_turu=LISTE_ISLEM, yenileme=yenileme_kapsami(self, "tahsilat", ad, aralik_kod, d))]

        satirlar = []
        for r in th["turler"]:
            satirlar.append([r["tur"]] + hucreler(listeler[r["tur"]], r["tur"], r["bugun"], "bugun")
                            + hucreler(listeler[r["tur"]], r["tur"], r["ay"], "ay"))
        tb, ta = th["toplam"]["bugun"], th["toplam"]["ay"]
        gercek_toplam = th.get("gercek_toplam") or (
            list(th["gercek"]) + [x for x in th["mus_ted"]
                                  if x.get("belge_no") not in {y.get("belge_no") for y in th["gercek"]}]
        )
        satirlar.append(["Gerçek tahsilat toplamı"] + hucreler(gercek_toplam, "Gerçek tahsilat", tb, "bugun")
                        + hucreler(gercek_toplam, "Gerçek tahsilat", ta, "ay"))
        satirlar.append(["Önceki dönem", sayi_tr(tb["onceki_adet"]),
                         self._hucre(tb["onceki_tutar"], "Gerçek tahsilat — önceki ay aynı gün",
                                     [x for x in gercek_toplam if go._icinde(x["tarih"], dn["onceki_gun"])],
                                     liste_turu=LISTE_ISLEM,
                                     yenileme=yenileme_kapsami(self, "tahsilat", "Gerçek tahsilat", "onceki_gun", d)),
                         sayi_tr(ta["onceki_adet"]),
                         self._hucre(ta["onceki_tutar"], "Gerçek tahsilat — önceki ay aynı dönem",
                                     [x for x in gercek_toplam if go._icinde(x["tarih"], dn["onceki_ay"])],
                                     liste_turu=LISTE_ISLEM,
                                     yenileme=yenileme_kapsami(self, "tahsilat", "Gerçek tahsilat", "onceki_ay", d))])
        satirlar.append(["Fark", "", {"m": _tl(tb["fark"]), "renk": UYARI if tb["fark"] < 0 else None},
                         "", {"m": _tl(ta["fark"]), "renk": UYARI if ta["fark"] < 0 else None}])
        satirlar.append(["Değişim %", "", _yuzde(tb["yuzde"], tb["yuzde_mesaj"]), "",
                         _yuzde(ta["yuzde"], ta["yuzde_mesaj"])])
        satirlar.append(["Tahsilat / net satış oranı", "", _yuzde(tb["oran"], tb["oran_mesaj"]), "",
                         _yuzde(ta["oran"], ta["oran_mesaj"])])
        self._panel_tablo(
            k.govde,
            ["Tür", "Bugün belge", "Bugün tutar", "Bu ay belge", "Bu ay tutar"],
            satirlar,
            toplam_satirlari=(len(th["turler"]),),
            izgara=True,
            tek_satir_etiket=True,
        )
        k.notlar(th.get("uyarilar") or [], ())

    def _odeme_ciz(self, th, d):
        k = self.k_odeme
        if k is None:
            return
        if not self._hazirla(k, th):
            return
        dn = go.donemler(d)
        listeler = {
            go.ODEME_NAKIT: [x for x in th.get("gercek") or [] if x["yontem"] == go.ODEME_NAKIT],
            go.ODEME_HAVALE: [x for x in th.get("gercek") or [] if x["yontem"] == go.ODEME_HAVALE],
            go.ODEME_KART: [x for x in th.get("gercek") or [] if x["yontem"] == go.ODEME_KART],
            go.VIRMAN: th.get("virmanlar") or [],
            go.MUS_TED: th.get("mus_ted") or [],
            go.BELIRSIZ: [x for x in (th.get("kalemler") or []) if x.get("yontem") == go.BELIRSIZ],
        }

        from database.session_manager import oturum

        sonuc = getattr(self, "_sonuc", None) or {}
        sube = sonuc.get("sube_id")
        if not sonuc:
            try:
                _d, sube = self._parametreler()
            except Exception:
                sube = None

        def hucreler(liste, ad, deger, aralik_kod):
            aralik = dn[aralik_kod]
            sec = [x for x in liste if go._icinde(x["tarih"], aralik)]
            kapsam = {
                "tur": ad, "aralik": aralik_kod, "tarih": d, "sube_id": sube,
                "firma": (oturum.company_id, oturum.db_path),
                "uyarilar": list(th.get("uyarilar") or []),
            }
            return [
                sayi_tr(deger["adet"]),
                self._hucre(deger["tutar"], f"{ad} — {_tarih_tr(aralik[0])}–{_tarih_tr(aralik[1])}", sec,
                            odeme_kapsami=kapsam),
            ]

        satirlar = []
        for r in th["turler"]:
            satirlar.append(
                [r["tur"]]
                + hucreler(listeler[r["tur"]], r["tur"], r["bugun"], "bugun")
                + hucreler(listeler[r["tur"]], r["tur"], r["ay"], "ay")
            )
        tb, ta = th["toplam"]["bugun"], th["toplam"]["ay"]
        gercek_toplam = th.get("gercek_toplam") or list(th.get("gercek") or [])
        satirlar.append(
            ["Gerçek ödeme toplamı"]
            + hucreler(gercek_toplam, "Gerçek ödeme", tb, "bugun")
            + hucreler(gercek_toplam, "Gerçek ödeme", ta, "ay")
        )
        satirlar.append([
            "Önceki dönem",
            sayi_tr(tb["onceki_adet"]),
            self._hucre(
                tb["onceki_tutar"], "Gerçek ödeme — önceki ay aynı gün",
                [x for x in gercek_toplam if go._icinde(x["tarih"], dn["onceki_gun"])],
                odeme_kapsami={
                    "tur": "Gerçek ödeme", "aralik": "onceki_gun", "tarih": d, "sube_id": sube,
                    "firma": (oturum.company_id, oturum.db_path),
                    "uyarilar": list(th.get("uyarilar") or []),
                },
            ),
            sayi_tr(ta["onceki_adet"]),
            self._hucre(
                ta["onceki_tutar"], "Gerçek ödeme — önceki ay aynı dönem",
                [x for x in gercek_toplam if go._icinde(x["tarih"], dn["onceki_ay"])],
                odeme_kapsami={
                    "tur": "Gerçek ödeme", "aralik": "onceki_ay", "tarih": d, "sube_id": sube,
                    "firma": (oturum.company_id, oturum.db_path),
                    "uyarilar": list(th.get("uyarilar") or []),
                },
            ),
        ])
        satirlar.append([
            "Fark", "", {"m": _tl(tb["fark"]), "renk": UYARI if tb["fark"] < 0 else None},
            "", {"m": _tl(ta["fark"]), "renk": UYARI if ta["fark"] < 0 else None},
        ])
        satirlar.append(["Değişim %", "", _yuzde(tb["yuzde"], tb["yuzde_mesaj"]), "",
                         _yuzde(ta["yuzde"], ta["yuzde_mesaj"])])
        satirlar.append(["Ödeme / net alış oranı", "", _yuzde(tb["oran"], tb["oran_mesaj"]), "",
                         _yuzde(ta["oran"], ta["oran_mesaj"])])
        self._panel_tablo(k.govde, ["Tür", "Bugün\nadet", "Bugün\ntutar", "Bu ay\nadet", "Bu ay\ntutar"], satirlar,
               toplam_satirlari=(len(th["turler"]),))
        k.notlar(th.get("uyarilar") or [], ())

    def _sutun_basliklari(self, d):
        ar = go.ay_araliklari(d)
        return ["Kalem", f"Bugün\n{_tarih_tr(d)}", go.ay_etiket(ar["ay1"][0]),
                go.ay_etiket(ar["ay2"][0]), go.ay_etiket(ar["ay3"][0])]

    def _sutun_satiri(self, ad, toplamlar, kalemler, d, *, durum=go.HAZIR, kalin=False, kod=None):
        if durum in (go.TARIHSEL_YOK, go.YETKISIZ, go.HATA):
            metin = go.GECMIS_METNI if durum == go.TARIHSEL_YOK else go.DURUM_ADI[durum]
            return [ad, {"m": metin, "renk": PASIF}, "", "", ""]
        return [ad] + [self._hucre(toplamlar[s], f"{ad} — {self._sutun_adi(s, d)}",
                                   go.sutun_kalemleri(kalemler, d, s), kalin=kalin,
                                   borc_kapsami=self._borc_kapsami_yap(s, d, kod)) for s in go.AYLIK_SUTUNLAR]

    @staticmethod
    def _sutun_adi(s, d):
        ar = go.ay_araliklari(d)
        return {
            "bugun": f"bugün ({_tarih_tr(d)})",
            "ay1": go.ay_etiket(ar["ay1"][0]),
            "ay2": go.ay_etiket(ar["ay2"][0]),
            "ay3": go.ay_etiket(ar["ay3"][0]),
            "tamami": "tamamı kayıtlı kapsam",
            "gecikmis": "vadesi geçmiş açık ödemeler",
            "vadesiz": "vadesiz",
        }[s]

    def _borc_ciz(self):
        if self._sonuc is None:
            return
        b, d = self._sonuc["borc"], self._sonuc["tarih"]
        k = self.k_borc
        if not self._hazirla(k, b):
            return
        if self._takvim_gorunum.get() == "takvim":
            satirlar = [self._sutun_satiri(r["ad"], r, [x for x in b["kalemler"] if x.get("satir") == r["kod"]], d,
                                           durum=r["durum"], kod=r["kod"]) for r in b["satirlar"]]
            satirlar.append(self._sutun_satiri("Aylık ödeme toplamı", b["toplam"], b["kalemler"], d, kalin=True))
            self._panel_tablo(
                k.govde, self._sutun_basliklari(d), satirlar,
                toplam_satirlari=(len(satirlar) - 1,), izgara=True,
            )
            t = b["toplam"]
            plan = [x for x in b["kalemler"] if not x["gercek_borc"]]
            plan_uc = sum((b["planlanan_ek"][s] for s in go.AYLIK_SUTUNLAR if s != "bugun"), Decimal("0"))
            plan_liste = []
            for s in ("ay1", "ay2", "ay3"):
                plan_liste.extend(go.sutun_kalemleri(plan, d, s))
            # Alt özet: aynı hizada çizgili hücreler (TL yok)
            alt_satirlar = []
            for ad, deger, liste, sutun in (
                    ("Vadesi geçmiş açık ödemeler", t["gecikmis"], go.sutun_kalemleri(b["kalemler"], d, "gecikmis"), "gecikmis"),
                    ("Vadesiz tutar", t["vadesiz"], go.sutun_kalemleri(b["kalemler"], d, "vadesiz"), "vadesiz"),
                    ("Tamamı kayıtlı kapsam", t["tamami"], go.sutun_kalemleri(b["kalemler"], d, "tamami"), "tamami"),
                    ("Üç aylık planlanan ek çıkış", plan_uc, plan_liste, "plan_uc")):
                alt_satirlar.append([
                    ad,
                    self._hucre(deger, ad, liste, renk=UYARI if deger and deger > 0 else None,
                                borc_kapsami=self._borc_kapsami_yap(sutun, d)),
                ])
            tk.Frame(k.govde, bg=BEYAZ, height=6).pack(fill="x")
            self._panel_tablo(
                k.govde, ["Özet", "Tutar"], alt_satirlar, izgara=True,
            )
        else:
            satirlar = []
            for ad, deger in b["borc_satirlari"]:
                liste = self._bakiye_kalemleri(ad, b)
                if deger is None:
                    satirlar.append([ad, {"m": go.GECMIS_METNI if b["durum"] == go.TARIHSEL_YOK else "Eksik veri",
                                          "renk": PASIF}])
                elif liste is not None and abs(_toplam(liste) - deger) <= Decimal("0.01"):
                    satirlar.append([ad, self._hucre(deger, ad, liste, liste_turu=LISTE_OZET)])
                elif ad.startswith("Kredi borcu") and deger:
                    satirlar.append([ad, {"m": _tl(deger), "cmd": self._kredi_borcu_ac}])
                else:
                    satirlar.append([ad, _tl(deger)])
            gb = b.get("gercek_borc")
            satirlar.append(["Gerçek borç toplamı (tedarikçi açık borcu hariç)",
                             {"m": _tl(gb) if gb is not None else f"Bilinen tutarlar: {_tl(b['bilinen_borc'])}",
                              "kalin": True}])
            self._panel_tablo(
                k.govde, ["Kalem", "Tutar"], satirlar,
                toplam_satirlari=(len(satirlar) - 1,), ilk_gen=40, izgara=True,
            )
            k.notlar(b.get("uyarilar") or [], (f"{_tarih_tr(d)} itibarıyla",))
            return
        k.notlar(b.get("uyarilar") or [], ())

    def _kredi_borcu_ac(self):
        """Kredi borcu toplamından açık taksitleri seçtirir."""
        from kredi_erisim_ui import TaksitSecimPenceresi, _guvenli
        from database.kredi_erisim_service import firma_kimligi

        b = (self._sonuc or {}).get("borc") or {}
        idler = sorted({x["kredi_id"] for x in b.get("kalemler") or [] if x.get("kredi_id")})
        if not idler:
            messagebox.showinfo("Kredi borcu", "Açık kredi taksidi bulunamadı.", parent=self)
            return None
        return _guvenli(self, lambda: TaksitSecimPenceresi(
            self.winfo_toplevel(), {"kredi_idler": idler}, firma=firma_kimligi(),
            baslik="Kredi borcu — taksitler"))

    def _mutabakat_ciz(self, m: dict):
        k = self.k_mutabakat
        kalemler = list(m.get("kalemler") or [])
        if m.get("durum") not in (go.YETKISIZ, go.HATA) and not kalemler:
            k.pack_forget()
            return
        k.pack(fill="x", pady=(0, 10), before=self.k_hizli)
        if not self._hazirla(k, m):
            return
        for kal in kalemler:
            satir = tk.Frame(k.govde, bg=BEYAZ)
            satir.pack(fill="x", pady=(2, 2))
            tk.Label(satir, text=kal.get("belge_no") or "Mutabakat", bg=BEYAZ, fg=METIN,
                     font=FONT_UI).pack(side="left")
            lbl = tk.Label(
                satir, text=para_tr(kal["tutar"]), bg=BEYAZ, fg=LACIVERT, cursor="hand2",
                font=FONT_KART_DEGER + ("underline",),
            )
            lbl.pack(side="left", padx=(12, 0))
            tk.Label(satir, text=kal.get("aciklama") or "", bg=BEYAZ, fg=PASIF,
                     font=FONT_KUCUK).pack(side="left", padx=(10, 0))
            lbl.bind("<Button-1>", lambda _e, kl=[kal]: self._ac(
                "Mutabakat bekleyen", kl,
                aciklama="Banka/KMH borcuna ve kullanılabilir banka bakiyesine eklenmez.",
                liste_turu=LISTE_OZET,
            ))
        k.notlar(m.get("uyarilar") or [], ())

    @staticmethod
    def _bakiye_kalemleri(ad, b):
        kal = b["kalemler"]
        if ad.startswith("KMH"):
            return [x for x in kal if x.get("satir") == go.KMH]
        if ad == "Diğer banka borçları":
            return [x for x in kal if x["kaynak"] == "Diğer banka borçları"]
        if ad.startswith("Verilen çek"):
            return [x for x in kal if x["kaynak"] == "Verilen çek / senet"]
        if ad == "Kredi kartı borcu":
            return [x for x in kal if x.get("satir") == go.KK]
        return None

    def _cari_ozet_ciz(self, t):
        """Sağ panel ızgara: müşteri B/A + tedarikçi A/B (TL yok)."""
        k = self.k_cari
        if not self._hazirla(k, t):
            return
        mus_borc = t.get("musteri_borc") or {
            "toplam": Decimal("0"), "kalemler": [],
            "aciklama": "Müşterilerin firmamıza olan borcu", "yon": "B",
        }
        mus_alacak = t.get("musteri_alacak") or {
            "toplam": Decimal("0"), "kalemler": [],
            "aciklama": "Firmamızın müşterilere olan borcu / avans", "yon": "A",
        }
        ted_alacak = t.get("tedarikci_alacak") or t.get("acik_alacak") or {
            "toplam": t.get("toplam") or Decimal("0"),
            "kalemler": t.get("kalemler") or [],
            "aciklama": "Firmamızın tedarikçilere olan borcu", "yon": "A",
        }
        ted_borc = t.get("tedarikci_borc") or t.get("acik_borc") or {
            "toplam": Decimal("0"), "kalemler": [],
            "aciklama": "Tedarikçiye ön / fazla ödeme", "yon": "B",
        }

        def _satir(etiket: str, tutar, yon: str, renk, baslik: str, bolum: dict, aciklama: str):
            kalemler = list(bolum.get("kalemler") or [])
            tutar_h = self._hucre(tutar, baslik, kalemler, renk=renk, aciklama=aciklama,
                                  liste_turu=LISTE_CARI_BAKIYE)
            return [
                etiket,
                tutar_h,
                {"m": f"({yon})", "hiza": "center", "renk": renk, "kalin": True},
                {
                    "m": aciklama,
                    "hiza": "w",
                    "renk": PASIF,
                    "tam": aciklama,
                    "wraplength": max(80, int((getattr(self, "_icerik_gen", 400) or 400) // 6)),
                },
            ]

        tarih = _tarih_tr(t["tarih"])
        satirlar = [
            _satir(
                "Müşteri borçları", mus_borc.get("toplam") or Decimal("0"), "B", LACIVERT,
                f"Müşteri borçları — {tarih} itibarıyla", mus_borc,
                mus_borc.get("aciklama") or "Müşterilerin firmamıza olan borcu",
            ),
            _satir(
                "Müşteri alacakları", mus_alacak.get("toplam") or Decimal("0"), "A", UYARI,
                f"Müşteri alacakları — {tarih} itibarıyla", mus_alacak,
                mus_alacak.get("aciklama") or "Firmamızın müşterilere olan borcu / avans",
            ),
            _satir(
                "Tedarikçi alacakları", ted_alacak.get("toplam") or Decimal("0"), "A", UYARI,
                f"Tedarikçi alacakları — {tarih} itibarıyla", ted_alacak,
                ted_alacak.get("aciklama") or "Firmamızın tedarikçilere olan borcu",
            ),
            _satir(
                "Tedarikçi borçları", ted_borc.get("toplam") or Decimal("0"), "B", LACIVERT,
                f"Tedarikçi borçları — {tarih} itibarıyla", ted_borc,
                ted_borc.get("aciklama") or "Tedarikçiye ön / fazla ödeme",
            ),
        ]
        self._panel_tablo(
            k.govde,
            ["Kalem", "Tutar", "B/A", "Açıklama"],
            satirlar,
            izgara=True,
            hizalar=["w", "e", "center", "w"],
            satir_yukseklik=32,
        )
        tarih_metin = f"Bugün itibarıyla ({tarih})"
        kapsam = t.get("kapsam") or "Aktif cariler · bugünün cari listesi bakiyesi"
        k.notlar(t.get("uyarilar") or [], (tarih_metin, kapsam))

    def _tedarikci_ciz(self, t):
        """Geriye dönük ad — sağ cari özet paneli."""
        self._cari_ozet_ciz(t)


def giris_paneli_goster(app) -> None:
    """Ana sayfa (giriş) içeriği — yeni özet paneli."""
    eski = getattr(app, "_giris_paneli", None)
    if eski is not None:
        try:
            eski.destroy()
        except tk.TclError:
            pass
    for w in app.icerik.winfo_children():
        w.destroy()
    panel = GirisPaneli(app.icerik, app)
    panel.place(x=0, y=0, relwidth=1.0, relheight=1.0)
    yerlestir = getattr(app, "_tasiyici_yerlestir", None)
    if callable(yerlestir):
        yerlestir()
    app._giris_paneli = panel
    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk:
        kabuk.durum_guncelle()


def giris_rapor_penceresi_ac(app, *, tur: str = "alis") -> None:
    """Satın Alma > Raporlar: eski giriş Alışlar / Ödemeler özetini ayrı pencerede gösterir."""
    from ui_bg import arka_planda
    from ui_pencere import pencere_os_krom_ac, popup_ortala

    baslik = "Alışlar" if tur == "alis" else "Ödemeler ve cari işlemler"
    dahil = {"alis"} if tur == "alis" else {"alis", "odeme"}
    win = tk.Toplevel(app)
    win.title(f"Satın Alma — {baslik}")
    win.geometry("920x560")
    pencere_os_krom_ac(win)
    try:
        popup_ortala(win, app, genislik=920, yukseklik=560)
    except Exception:
        pass
    ust = tk.Frame(win, bg=BEYAZ, highlightthickness=1, highlightbackground=CIZGI)
    ust.pack(fill="x")
    tk.Label(ust, text=baslik, bg=BEYAZ, fg=LACIVERT, font=("Segoe UI", 12, "bold")).pack(
        side="left", padx=12, pady=8,
    )
    tarih_e = ttk.Entry(ust, width=11)
    tarih_e.insert(0, _tarih_tr(date.today()))
    tk.Label(ust, text="Rapor tarihi", bg=BEYAZ, fg=PASIF, font=FONT_KUCUK).pack(side="left", padx=(16, 4))
    tarih_e.pack(side="left")
    durum = tk.Label(ust, text="Hesaplanıyor…", bg=BEYAZ, fg=PASIF, font=FONT_KUCUK)
    durum.pack(side="right", padx=12)
    govde = tk.Frame(win, bg=ACIK_BG)
    govde.pack(fill="both", expand=True, padx=10, pady=10)
    kutu = _Kutu(govde, baslik, serit=SARI, kenar=SARI)
    kutu.pack(fill="both", expand=True)

    # Geçici panel bağlamı — çizim yardımcıları için
    sahte = SimpleNamespace(
        app=app,
        k_alis=kutu if tur == "alis" else None,
        k_odeme=kutu if tur == "odeme" else None,
        k_satis=None,
        k_tahsilat=None,
        k_urun_grup=None,
        _buyuk=kutu,
        _icerik_gen=880,
        _ac=lambda *a, **k: None,
        _hucre=None,
        _panel_tablo=None,
        _hazirla=None,
        _sonuc=None,
        _ayrinti_pencereleri=[],
    )
    izleme = {"jeton": 0, "calisiyor": False, "sayac": None, "imza": None, "sorgu": False,
              "koptu": False, "firma": (oturum.company_id, oturum.db_path)}

    def _bagla():
        # GirisPaneli metotlarını bound-method gibi kullan
        sahte._hazirla = GirisPaneli._hazirla.__get__(sahte, GirisPaneli)
        sahte._hucre = lambda *a, **kw: GirisPaneli._hucre(sahte, *a, **kw)
        sahte._panel_tablo = lambda *a, **kw: GirisPaneli._panel_tablo(sahte, *a, **kw)
        def _ac(baslik_, kalemler, aciklama="", *, odenmis_kalemler=None, odeme_kapsami=None, borc_kapsami=None,
                liste_turu=None, yenileme=None):
            p = AyrintiPenceresi(win, baslik_, list(kalemler), aciklama=aciklama, panel=None,
                                 odenmis_kalemler=odenmis_kalemler, borc_kapsami=borc_kapsami,
                                 liste_turu=liste_turu or (LISTE_ISLEM if odeme_kapsami is not None else None),
                                 yenileme_kapsami=yenileme)
            if odeme_kapsami is not None:
                p._odeme_kapsami = dict(odeme_kapsami)
                p._odeme_uyarilarini_yaz(odeme_kapsami.get("uyarilar") or [])
                p._ozet_guncelle()
            sahte._ayrinti_pencereleri.append(p)
            return p

        sahte._ac = _ac

    _bagla()

    def yenile(sessiz: bool = False):
        try:
            d = sahte._sonuc["tarih"] if sessiz and sahte._sonuc else tarih_oku(tarih_e.get())
        except ValueError as hata:
            messagebox.showwarning("Rapor tarihi", str(hata), parent=win)
            return
        izleme["jeton"] += 1
        jeton = izleme["jeton"]
        izleme["calisiyor"] = True
        durum.configure(text="Hesaplanıyor…")
        if not sessiz:
            kutu.temizle()
            kutu.durum("Yükleniyor…", PASIF)

        def ok(s):
            if not win.winfo_exists() or jeton != izleme["jeton"]:
                return
            izleme["calisiyor"] = False
            izleme["sayac"] = go.degisim_sayaci()
            if izleme["firma"] != (oturum.company_id, oturum.db_path):
                durum.configure(text="Firma değişti")
                return
            sahte._sonuc = s
            kutu.temizle()
            durum.configure(text=f"Son yenileme: {s['zaman']:%d.%m.%Y %H:%M:%S}")
            if tur == "alis":
                GirisPaneli._alis_ciz(sahte, s.get("alis") or {}, d)
            else:
                GirisPaneli._odeme_ciz(sahte, s.get("odeme") or {}, d)
            sahte._ayrinti_pencereleri = [p for p in sahte._ayrinti_pencereleri if p.winfo_exists()]
            GirisPaneli._acik_ayrintilari_yenile(sahte, s)

        def err(e):
            if not win.winfo_exists() or jeton != izleme["jeton"]:
                return
            izleme["calisiyor"] = False
            izleme["sayac"] = go.degisim_sayaci()
            if sessiz:
                durum.configure(text="Güncel değil")
                return
            durum.configure(text="Hata")
            kutu.temizle()
            kutu.durum("Hata", UYARI)
            kutu.mesaj(str(e), UYARI)

        arka_planda(win, lambda: go.ozet(d, None, zorla=True, dahil=dahil), on_ok=ok, on_err=err)

    _buton(ust, "Yenile", yenile, vurgu=True).pack(side="right", padx=(0, 8), pady=6)
    tarih_e.bind("<Return>", lambda _e: yenile())
    try:
        from ui_takvim import takvim_butonu

        takvim_butonu(ust, tarih_e, on_select=lambda *_a: yenile(), width=7)
    except Exception:
        pass

    def _imza_geldi(imza):
        izleme["sorgu"] = False
        if not win.winfo_exists() or izleme["calisiyor"]:
            return
        once, izleme["imza"] = izleme["imza"], imza
        if izleme["koptu"] or (once is not None and imza != once):
            izleme["koptu"] = False
            yenile(sessiz=True)

    def _imza_hatasi(_e):
        izleme["sorgu"] = False
        izleme["koptu"] = True

    def _yokla():
        if not win.winfo_exists():
            return
        try:
            if (sahte._sonuc is not None and not izleme["calisiyor"]
                    and izleme["firma"] == (oturum.company_id, oturum.db_path)):
                if go.degisim_sayaci() != izleme["sayac"]:
                    yenile(sessiz=True)
                elif not izleme["sorgu"]:
                    izleme["sorgu"] = True
                    arka_planda(win, go.giris_degisim_imzasi, on_ok=_imza_geldi, on_err=_imza_hatasi)
        finally:
            if win.winfo_exists():
                win.after(YOKLAMA_MS, _yokla)

    yenile()
    win.after(YOKLAMA_MS, _yokla)
