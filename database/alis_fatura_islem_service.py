"""Alış faturası — Çoğalt taslağı ve Toplu Fiyat Güncelle (stok satış fiyatı).

Kaynak faturayı değiştirmez. Çoğalt yalnız bellek taslağı üretir; Kaydet kullanıcıya aittir.
Toplu fiyat, alış fatura satır tutarlarını değiştirmez — seçilen stok satış fiyatı alanını günceller.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.access import AccessError, yazma_zorunlu, yetki_var
from database.alis_stok_fiyat_service import satir_net_birim_ana
from database.database import get_session
from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
from database.models.stok import StokKarti
from database.stok_service import (
    SATIS_FIYAT_ADLARI,
    StokService,
    aktif_satis_fiyat_kodlari,
    decimal,
    satis_fiyat_gorunen_ad,
)

SIFIR = Decimal("0")
HEDEF_SATIS_FIYAT = "SATIŞ FİYATI 1"
_ARA_Q = Decimal("0.00000001")
_KAR_GOSTER_Q = Decimal("0.01")

KRITER_FATURA_ALIS = "FATURA_ALIS"
KRITER_STOK_ALIS = "STOK_ALIS"
KRITER_FATURA_NET = "FATURA_NET"
KRITERLER = {
    KRITER_FATURA_ALIS: "Fatura Alış Fiyatı",
    KRITER_STOK_ALIS: "Stok Kartı Alış Fiyatı",
    KRITER_FATURA_NET: "Fatura Alış Net Fiyatı",
}

# R2 sırası — projede karşılığı olanlar aktif
COGALT_HEDEFLER: list[dict[str, Any]] = [
    {"kod": "ALIS_FATURA", "etiket": "Alış Faturası", "destek": True},
    {
        "kod": "SATIS_FATURA",
        "etiket": "Satış Faturası",
        "destek": False,
        "neden": "Tedarikçi cari müşteriye otomatik eşlenmez; satış faturası ayrı açılmalı.",
    },
    {
        "kod": "ALIS_IADE",
        "etiket": "Alış İade Faturası",
        "destek": True,
    },
    {
        "kod": "SATIS_IADE",
        "etiket": "Satış İade Faturası",
        "destek": False,
        "neden": "Cari rolü (müşteri) bu kaynaktan türetilmez.",
    },
    {"kod": "ON_SATIS", "etiket": "Ön Satış Faturası", "destek": False, "neden": "Modül yok."},
    {"kod": "SATIS_FIS", "etiket": "Satış Fişi", "destek": False, "neden": "Modül yok."},
    {"kod": "ALIS_FIS", "etiket": "Alış Fişi", "destek": False, "neden": "Modül yok."},
    {"kod": "ALIS_IADE_FIS", "etiket": "Alış İade Fişi", "destek": False, "neden": "Modül yok."},
    {"kod": "SATIS_IADE_FIS", "etiket": "Satış İade Fişi", "destek": False, "neden": "Modül yok."},
    {"kod": "STOK_GIRIS", "etiket": "Stok Giriş Fişi", "destek": False, "neden": "Modül yok."},
    {"kod": "STOK_CIKIS", "etiket": "Stok Çıkış Fişi", "destek": False, "neden": "Modül yok."},
    {
        "kod": "ALINAN_SIPARIS",
        "etiket": "Alınan Sipariş",
        "destek": False,
        "neden": "Satış siparişi; tedarikçi cari aktarılamaz.",
    },
    {"kod": "VERILEN_TEKLIF", "etiket": "Verilen Teklif", "destek": False, "neden": "Teklif müşteri carisi ister."},
    {
        "kod": "ALIS_IRSALIYE",
        "etiket": "Alış İrsaliyesi",
        "destek": False,
        "neden": "İrsaliye dönüşümü ayrı akışta (sipariş/irsaliye ekranı).",
    },
    {
        "kod": "SATIS_IRSALIYE",
        "etiket": "Satış İrsaliyesi",
        "destek": False,
        "neden": "Cari rolü uyumsuz.",
    },
]


def _d(v) -> Decimal:
    try:
        return Decimal(str(v if v not in (None, "") else 0))
    except Exception:
        return SIFIR


def _q(v, q=_ARA_Q) -> Decimal:
    return _d(v).quantize(q, rounding=ROUND_HALF_UP)


def kar_yuzdesi(baz: Decimal | None, satis: Decimal | None) -> Decimal | None:
    """Maliyet üzeri artış: r = (S/B − 1) × 100. Ara hesap yuvarlanmaz."""
    b, s = _d(baz), _d(satis)
    if b <= 0 or s is None:
        return None
    return ((s / b) - Decimal("1")) * Decimal("100")


def kar_yuzdesi_goster(baz: Decimal | None, satis: Decimal | None) -> Decimal | None:
    r = kar_yuzdesi(baz, satis)
    if r is None:
        return None
    return r.quantize(_KAR_GOSTER_Q, rounding=ROUND_HALF_UP)


def _satis_yuvarla(tutar: Decimal) -> Decimal:
    """Alış→satış toplu güncelleme: kuruş (0,01). Stok ``fiyat_yuvarla`` tavanı K7 (47,50) ile çelişir."""
    return _d(tutar).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def satis_onizleme(baz: Decimal | None, kar_yuzde: Decimal | None) -> Decimal | None:
    """S = B × (1 + r/100)."""
    b = _d(baz)
    if b <= 0 or kar_yuzde is None:
        return None
    r = _d(kar_yuzde)
    return _satis_yuvarla(b * (Decimal("1") + r / Decimal("100")))


def _fatura_yukle(fatura_id: int) -> AlisFaturasi:
    with get_session() as session:
        fatura = session.scalar(
            select(AlisFaturasi)
            .where(AlisFaturasi.id == int(fatura_id))
            .options(
                selectinload(AlisFaturasi.satirlar),
                selectinload(AlisFaturasi.cari),
            )
        )
        if fatura is None:
            raise ValueError("Alış faturası bulunamadı.")
        if (fatura.durum or "") == "İPTAL":
            raise ValueError("İptal edilmiş faturadan işlem yapılamaz.")
        session.expunge_all()
        return fatura


def _satir_ui_dict(satir: AlisFaturasiSatiri, fatura: AlisFaturasi) -> dict:
    """Yeni taslak satırı — kimlik / sipariş / irsaliye / ödeme bağlantısı yok."""
    pb = (getattr(fatura, "para_birimi", None) or "TRY").upper()
    bf = satir.birim_fiyat
    bf_doviz = getattr(satir, "birim_fiyat_doviz", None) or 0
    if pb != "TRY" and bf_doviz:
        bf = bf_doviz
    return {
        "urun_kodu": (satir.urun_kodu or "").strip(),
        "urun_adi": satir.urun_adi or "",
        "barkod": satir.barkod or "",
        "aciklama": satir.aciklama or "",
        "miktar": satir.miktar,
        "birim": satir.birim,
        "birim_fiyat": bf,
        "birim_alis_fiyati": bf,
        "birim_fiyat_doviz": bf_doviz or None,
        "iskonto_orani": satir.iskonto_orani or 0,
        "iskonto_orani_2": getattr(satir, "iskonto_orani_2", 0) or 0,
        "iskonto_orani_3": getattr(satir, "iskonto_orani_3", 0) or 0,
        "kdv_orani": satir.kdv_orani or 0,
        "lot_no": "",
        "lot_girisi": "",
        "hizmet_satiri": bool(getattr(satir, "hizmet_satiri", False)),
        "hizmet_id": getattr(satir, "hizmet_id", None),
        "siparis_satiri_id": None,
        "irsaliye_satiri_id": None,
    }


def cogalt_hedefleri() -> list[dict[str, Any]]:
    return [dict(h) for h in COGALT_HEDEFLER]


def cogalt_taslak(fatura_id: int, hedef_kod: str) -> dict[str, Any]:
    """Kaynak faturadan yeni belge taslağı (kalıcı yazım yok)."""
    hedef = next((h for h in COGALT_HEDEFLER if h["kod"] == hedef_kod), None)
    if hedef is None:
        raise ValueError(f"Bilinmeyen hedef: {hedef_kod}")
    if not hedef.get("destek"):
        raise ValueError(hedef.get("neden") or f"{hedef['etiket']} bu sürümde desteklenmiyor.")

    fatura = _fatura_yukle(int(fatura_id))
    satirlar = [_satir_ui_dict(s, fatura) for s in (fatura.satirlar or [])]
    if not satirlar:
        raise ValueError("Kaynak faturada satır yok.")

    uyarılar: list[str] = []
    if hedef_kod == "ALIS_FATURA":
        # Hizmet satırları alış faturasında servis katmanında destekli; UI sınırlı olabilir
        pass
    elif hedef_kod == "ALIS_IADE":
        hizmetler = [s for s in satirlar if s.get("hizmet_satiri") or s.get("hizmet_id")]
        if hizmetler:
            uyarılar.append(
                f"{len(hizmetler)} hizmet satırı iade taslağına taşınmadı (stok iade satırı değil)."
            )
            satirlar = [s for s in satirlar if not (s.get("hizmet_satiri") or s.get("hizmet_id"))]
        if not satirlar:
            raise ValueError("İade için taşınabilir stok satırı kalmadı.")

    bugun = date.today()
    return {
        "hedef_kod": hedef_kod,
        "hedef_etiket": hedef["etiket"],
        "kaynak_fatura_id": int(fatura.id),
        "kaynak_fatura_no": fatura.fatura_no or "",
        "cari_id": int(fatura.cari_id),
        "cari": fatura.cari,
        "depo": fatura.depo or "ANA DEPO",
        "para_birimi": getattr(fatura, "para_birimi", None) or "TRY",
        "kur": getattr(fatura, "kur", None),
        "fatura_tarihi": bugun,
        "vade_tarihi": bugun,
        "aciklama": f"Çoğaltıldı: {fatura.fatura_no or fatura.id}",
        "satirlar": satirlar,
        "uyarilar": uyarılar,
        # Kimlik / onay / hareket kopyalanmaz
        "fatura_no": None,
        "onaylandi": False,
        "siparis_id": None,
        "irsaliye_id": None,
        "odemeler": [],
    }


def _stok_kod_map(kodlar: list[str]) -> dict[str, StokKarti]:
    temiz = sorted({(k or "").strip() for k in kodlar if (k or "").strip()})
    if not temiz:
        return {}
    with get_session() as session:
        kartlar = list(
            session.scalars(
                select(StokKarti)
                .where(StokKarti.stok_kodu.in_(temiz))
                .options(
                    selectinload(StokKarti.fiyatlar),
                    selectinload(StokKarti.birimler),
                )
            ).all()
        )
        session.expunge_all()
    return {(k.stok_kodu or "").strip(): k for k in kartlar}


def _maliyetler(stok: StokKarti | None, depo: str = "ANA DEPO") -> dict[str, Decimal | None]:
    bos = {"ortalama": None, "agirlikli": None, "fifo": None}
    if stok is None:
        return bos
    if not yetki_var("maliyet_gorma"):
        return bos
    try:
        m = StokService.maliyetler((stok.stok_kodu or "").strip(), (depo or "ANA DEPO").strip() or "ANA DEPO")
    except Exception:
        return bos
    if not isinstance(m, dict):
        return bos

    def _none0(v):
        d = _d(v)
        return d if d > 0 else None

    return {
        "ortalama": _none0(m.get("ortalama")),
        "agirlikli": _none0(m.get("agirlikli")),
        "fifo": _none0(m.get("fifo")),
    }


def _satis_fiyat_adi_mi(ad: str | None) -> bool:
    a = (ad or "").strip().upper()
    if not a:
        return False
    if a in {(x or "").strip().upper() for x in SATIS_FIYAT_ADLARI}:
        return True
    if a.startswith("SATIŞ FİYATI") or a.startswith("SATIS FIYATI"):
        return True
    try:
        aktif = {(x or "").strip().upper() for x in aktif_satis_fiyat_kodlari()}
        if a in aktif:
            return True
    except Exception:
        pass
    return False


def _kdv_etiket(kdv_durumu: str | None) -> str:
    d = (kdv_durumu or "").strip().upper()
    if d == "DAHIL":
        return "KDV dahil"
    if d == "HARIC":
        return "KDV hariç"
    return "KDV tanımsız"


def _fiyat_kayit_meta(stok: StokKarti | None, fiyat_adi: str) -> dict[str, Any]:
    """Karttaki hedef satış fiyatı kaydı (tutar/para/kdv); yoksa boş meta."""
    hedef = (fiyat_adi or HEDEF_SATIS_FIYAT).strip()
    hedef_u = hedef.upper()
    if stok is None:
        return {"tutar": None, "para_birimi": "", "kdv_durumu": None, "kdv_etiket": _kdv_etiket(None)}
    bulunan = None
    for f in getattr(stok, "fiyatlar", None) or []:
        if (f.fiyat_adi or "").strip().upper() == hedef_u:
            bulunan = f
            break
    if bulunan is None:
        return {"tutar": None, "para_birimi": "", "kdv_durumu": None, "kdv_etiket": _kdv_etiket(None)}
    tutar = _q(bulunan.tutar) if bulunan.tutar is not None else None
    return {
        "tutar": tutar,
        "para_birimi": (getattr(bulunan, "para_birimi", None) or "TL").strip() or "TL",
        "kdv_durumu": getattr(bulunan, "kdv_durumu", None),
        "kdv_etiket": _kdv_etiket(getattr(bulunan, "kdv_durumu", None)),
    }


def hedef_fiyat_gorunen(fiyat_adi: str | None) -> str:
    """Kod → kullanıcıya gösterilecek ad (özel ad varsa o)."""
    kod = (fiyat_adi or HEDEF_SATIS_FIYAT).strip() or HEDEF_SATIS_FIYAT
    gorunen = (satis_fiyat_gorunen_ad(kod) or "").strip()
    return gorunen or kod


def _fiyat_sira(kod: str) -> tuple:
    u = (kod or "").strip().upper()
    for i, ad in enumerate(SATIS_FIYAT_ADLARI):
        if (ad or "").strip().upper() == u:
            return (0, i, u)
    try:
        aktif = list(aktif_satis_fiyat_kodlari())
        for i, ad in enumerate(aktif):
            if (ad or "").strip().upper() == u:
                return (1, i, u)
    except Exception:
        pass
    return (2, 99, u)


def hedef_satis_fiyat_secenekleri(fatura_id: int) -> list[dict[str, Any]]:
    """Faturadaki stok kartlarında gerçekten tanımlı satış fiyatı alanları."""
    fatura = _fatura_yukle(int(fatura_id))
    kodlar = [
        (s.urun_kodu or "").strip()
        for s in (fatura.satirlar or [])
        if (s.urun_kodu or "").strip() and not (getattr(s, "hizmet_satiri", False) or getattr(s, "hizmet_id", None))
    ]
    kartlar = _stok_kod_map(kodlar)
    bulunan: dict[str, str] = {}  # kod_upper -> gerçek kod
    for stok in kartlar.values():
        for f in getattr(stok, "fiyatlar", None) or []:
            ad = (f.fiyat_adi or "").strip()
            if not _satis_fiyat_adi_mi(ad):
                continue
            bulunan.setdefault(ad.upper(), ad)
    if not bulunan:
        bulunan[HEDEF_SATIS_FIYAT.upper()] = HEDEF_SATIS_FIYAT
    sonuc = []
    for _u, kod in sorted(bulunan.items(), key=lambda kv: _fiyat_sira(kv[1])):
        sonuc.append({"kod": kod, "etiket": hedef_fiyat_gorunen(kod)})
    return sonuc


def satir_hedef_fiyat_uygula(satir: dict, stok: StokKarti | None, fiyat_adi: str, *, satis_koru: bool = False) -> None:
    """Satırın mevcut/önerilen satışını seçilen hedef alana göre yeniler (yazma yok)."""
    hedef = (fiyat_adi or HEDEF_SATIS_FIYAT).strip() or HEDEF_SATIS_FIYAT
    meta = _fiyat_kayit_meta(stok, hedef)
    birim = (satir.get("birim") or (stok.birim if stok is not None else "") or "").strip()
    # Birim çarpanlı tutar (kart birim fiyatı)
    stok_satis = meta["tutar"]
    if stok is not None and birim:
        birim_t = StokService.birim_fiyati_getir(stok, birim, fiyat_adi=hedef)
        if birim_t is not None:
            stok_satis = _q(birim_t)
    satir["hedef_fiyat_adi"] = hedef
    satir["hedef_fiyat_etiket"] = hedef_fiyat_gorunen(hedef)
    satir["stok_satis"] = stok_satis
    satir["satis_para"] = meta["para_birimi"] or "TL"
    satir["satis_kdv"] = meta["kdv_durumu"]
    satir["satis_kdv_etiket"] = meta["kdv_etiket"]
    if not satis_koru:
        satir["yeni_satis"] = stok_satis
        satir["manuel"] = False


def fatura_toplu_fiyat_satirlari(fatura_id: int, *, fiyat_adi: str | None = None) -> list[dict[str, Any]]:
    """Faturadaki stoklu satırlar + karşılaştırma fiyatları (yazma yok)."""
    hedef = (fiyat_adi or HEDEF_SATIS_FIYAT).strip() or HEDEF_SATIS_FIYAT
    fatura = _fatura_yukle(int(fatura_id))
    stok_satirlar = [
        s
        for s in (fatura.satirlar or [])
        if (s.urun_kodu or "").strip() and not (getattr(s, "hizmet_satiri", False) or getattr(s, "hizmet_id", None))
    ]
    if not stok_satirlar:
        raise ValueError("Bu faturada fiyat güncellenecek stok satırı yok.")

    kartlar = _stok_kod_map([s.urun_kodu for s in stok_satirlar])
    sonuc: list[dict[str, Any]] = []
    for s in stok_satirlar:
        kod = (s.urun_kodu or "").strip()
        stok = kartlar.get(kod)
        fatura_alis = _q(_d(s.birim_fiyat))  # tam hassasiyet (KDV hariç belge birim)
        # Döviz satırında TL birim_fiyat 0 olabilir
        pb = (getattr(fatura, "para_birimi", None) or "TRY").upper()
        if fatura_alis <= 0 and pb != "TRY":
            doviz = _d(getattr(s, "birim_fiyat_doviz", 0) or 0)
            kur = _d(getattr(fatura, "kur", None) or 0)
            if doviz > 0 and kur > 0:
                fatura_alis = _q(doviz * kur)
            elif doviz > 0 and kur <= 0:
                fatura_alis = None  # kur yok — dönüşüm hatası

        fatura_net = None
        try:
            fatura_net = satir_net_birim_ana(s, fatura, kdv_dahil=True)
            if fatura_net is not None:
                fatura_net = _q(fatura_net)
        except Exception:
            fatura_net = None

        stok_alis = None
        if stok is not None:
            stok_alis = StokService.birim_fiyati_getir(stok, s.birim or stok.birim, alis=True)
            if stok_alis is not None:
                stok_alis = _q(stok_alis)

        maliyet = _maliyetler(stok, getattr(fatura, "depo", None) or "ANA DEPO")
        hata = None
        if stok is None:
            hata = "Stok kartı bulunamadı"
        elif fatura_alis is None:
            hata = "Kur veya birim fiyat dönüşümü yok"

        satir = {
            "satir_id": int(s.id),
            "stok_id": int(stok.id) if stok is not None else None,
            "stok_kodu": kod,
            "stok_adi": (stok.stok_adi if stok is not None else None) or (s.urun_adi or ""),
            "birim": s.birim or (stok.birim if stok is not None else "") or "",
            "barkod": s.barkod or "",
            "fatura_alis": fatura_alis,
            "stok_alis": stok_alis,
            "fatura_net": fatura_net,
            "ortalama": maliyet["ortalama"],
            "agirlikli": maliyet["agirlikli"],
            "fifo": maliyet["fifo"],
            "stok_satis": None,
            "yeni_satis": None,
            "kar_yuzde": None,
            "hata": hata,
            "secili": True,
            "manuel": False,
        }
        satir_hedef_fiyat_uygula(satir, stok, hedef, satis_koru=False)
        satir["kar_yuzde"] = kar_yuzdesi_goster(fatura_alis, satir.get("yeni_satis"))
        sonuc.append(satir)
    return sonuc


def satirlar_hedef_degistir(satirlar: list[dict], fatura_id: int, fiyat_adi: str) -> None:
    """Hedef satış alanı değişince mevcut/önerilen/meta birlikte yenilenir (yazma yok)."""
    hedef = (fiyat_adi or HEDEF_SATIS_FIYAT).strip() or HEDEF_SATIS_FIYAT
    kartlar = _stok_kod_map([s.get("stok_kodu") or "" for s in satirlar])
    for s in satirlar:
        stok = kartlar.get((s.get("stok_kodu") or "").strip())
        satir_hedef_fiyat_uygula(s, stok, hedef, satis_koru=False)


def fatura_stok_satis_fiyat_listesi(
    fatura_id: int,
    *,
    stok_idler: set[int] | None = None,
) -> dict[str, Any]:
    """Kapsamdaki stokların kartındaki kayıtlı satış fiyatları (öneri karışmaz, yazma yok)."""
    fatura = _fatura_yukle(int(fatura_id))
    stok_satirlar = [
        s
        for s in (fatura.satirlar or [])
        if (s.urun_kodu or "").strip() and not (getattr(s, "hizmet_satiri", False) or getattr(s, "hizmet_id", None))
    ]
    kartlar = _stok_kod_map([s.urun_kodu for s in stok_satirlar])
    # Benzersiz stok (kod)
    secili_kodlar: list[str] = []
    gorulen: set[str] = set()
    for s in stok_satirlar:
        kod = (s.urun_kodu or "").strip()
        stok = kartlar.get(kod)
        if stok is None:
            continue
        if stok_idler is not None and int(stok.id) not in stok_idler:
            continue
        if kod in gorulen:
            continue
        gorulen.add(kod)
        secili_kodlar.append(kod)

    kolon_kodlari: dict[str, str] = {}
    for kod in secili_kodlar:
        stok = kartlar.get(kod)
        if stok is None:
            continue
        for f in getattr(stok, "fiyatlar", None) or []:
            ad = (f.fiyat_adi or "").strip()
            if _satis_fiyat_adi_mi(ad):
                kolon_kodlari.setdefault(ad.upper(), ad)

    kolonlar = [
        {"kod": kolon_kodlari[u], "etiket": hedef_fiyat_gorunen(kolon_kodlari[u])}
        for u in sorted(kolon_kodlari.keys(), key=lambda x: _fiyat_sira(kolon_kodlari[x]))
    ]

    satirlar_out: list[dict[str, Any]] = []
    for kod in secili_kodlar:
        stok = kartlar[kod]
        fiyat_map: dict[str, dict[str, Any]] = {}
        for f in getattr(stok, "fiyatlar", None) or []:
            ad = (f.fiyat_adi or "").strip()
            if not _satis_fiyat_adi_mi(ad):
                continue
            fiyat_map[ad.upper()] = {
                "tutar": _q(f.tutar) if f.tutar is not None else None,
                "para_birimi": (getattr(f, "para_birimi", None) or "TL"),
                "kdv_durumu": getattr(f, "kdv_durumu", None),
            }
        degerler = {}
        for kol in kolonlar:
            meta = fiyat_map.get(kol["kod"].upper())
            degerler[kol["kod"]] = meta  # None = bu stokta alan yok (oluşturma)
        satirlar_out.append(
            {
                "stok_id": int(stok.id),
                "stok_kodu": kod,
                "stok_adi": stok.stok_adi or "",
                "birim": (stok.birim or "").strip(),
                "fiyatlar": degerler,
            }
        )
    return {"kolonlar": kolonlar, "satirlar": satirlar_out}


def baz_sec(satir: dict, kriter: str) -> Decimal | None:
    if kriter == KRITER_STOK_ALIS:
        return satir.get("stok_alis")
    if kriter == KRITER_FATURA_NET:
        return satir.get("fatura_net")
    return satir.get("fatura_alis")


def satir_kar_yenile(satir: dict, kriter: str) -> None:
    baz = baz_sec(satir, kriter)
    satir["kar_yuzde"] = kar_yuzdesi_goster(baz, satir.get("yeni_satis"))


def satir_satis_yenile(satir: dict, kriter: str, kar_yuzde) -> None:
    baz = baz_sec(satir, kriter)
    if baz is None or _d(baz) <= 0:
        satir["hata"] = satir.get("hata") or "Baz alış fiyatı yok; yüzde uygulanamaz"
        return
    yeni = satis_onizleme(baz, decimal(kar_yuzde, "Kâr %", SIFIR))
    satir["yeni_satis"] = yeni
    satir["kar_yuzde"] = kar_yuzdesi_goster(baz, yeni)
    if satir.get("hata") == "Baz alış fiyatı yok; yüzde uygulanamaz":
        satir["hata"] = None


@dataclass
class TopluFiyatKayitSonuc:
    stok_adet: int
    mesaj: str


def ayni_stok_onerilen_celiskileri(satirlar: list[dict]) -> list[str]:
    """Aynı stok_id için farklı önerilen satış tutarları (sessiz üzerine yazma yok)."""
    grup: dict[int, set[str]] = {}
    kod_map: dict[int, str] = {}
    for s in satirlar:
        sid = s.get("stok_id")
        if not sid or s.get("yeni_satis") is None:
            continue
        sid = int(sid)
        kod_map.setdefault(sid, s.get("stok_kodu") or str(sid))
        grup.setdefault(sid, set()).add(str(_satis_yuvarla(_d(s["yeni_satis"]))))
    return [
        f"{kod_map[sid]}: aynı stok için çelişen önerilen satış ({', '.join(sorted(degerler))})"
        for sid, degerler in grup.items()
        if len(degerler) > 1
    ]


def toplu_satis_fiyat_kaydet(
    fatura_id: int,
    *,
    kriter: str,
    degisimler: list[dict],
    fatura_no: str = "",
    fiyat_adi: str | None = None,
) -> TopluFiyatKayitSonuc:
    """Önizlenen satış fiyatlarını tek transaction'da yazar. Alış faturasına dokunmaz."""
    from fatura_manuel_fiyat_ui import fiyat_degistirme_yetkisi
    from database.user_audit import audit_document

    if not fiyat_degistirme_yetkisi():
        raise AccessError("Stok satış fiyatı değiştirme yetkiniz yok.")
    yazma_zorunlu(
        "stok_duzenleme",
        "alis_fatura_duzenleme",
        "alis_duzenleme",
        mesaj="Stok fiyatı güncelleme yetkiniz yok.",
    )
    if kriter not in KRITERLER:
        raise ValueError("Geçersiz hesaplama kriteri.")
    if not degisimler:
        raise ValueError("Güncellenecek satır yok.")

    hedef = (fiyat_adi or "").strip() or HEDEF_SATIS_FIYAT
    if not _satis_fiyat_adi_mi(hedef):
        raise ValueError(f"Geçersiz satış fiyatı alanı: {hedef}")
    hedef_etiket = hedef_fiyat_gorunen(hedef)

    # Aynı stok bir kez; çelişen yeni fiyatlar reddedilir
    by_stok: dict[int, dict] = {}
    for d in degisimler:
        sid = int(d["stok_id"])
        yeni = decimal(d.get("yeni_tutar"), "Satış fiyatı", SIFIR)
        if yeni < 0:
            raise ValueError("Negatif satış fiyatı kabul edilmez.")
        yeni = _satis_yuvarla(yeni)
        if sid in by_stok and _satis_yuvarla(by_stok[sid]["yeni_tutar"]) != yeni:
            raise ValueError(
                f"Aynı stok için çelişen satış fiyatı önizlemesi var (stok_id={sid}). "
                "Hangi satırın baz alınacağını netleştirin."
            )
        by_stok[sid] = {
            "stok_id": sid,
            "fiyat_adi": hedef,
            "yeni_tutar": yeni,
            "eski_tutar": d.get("eski_tutar"),
        }

    # Doğrudan yaz: fiyat_yuvarla tavanı (47,50→48) bu akışta kullanılmaz
    from database.models.stok import StokFiyatGecmisi, StokFiyati

    guncellenen = 0
    with get_session() as session:
        for v in by_stok.values():
            stok = StokService._stok_yukle(session, stok_id=int(v["stok_id"]))
            if not stok:
                raise ValueError(f"Stok bulunamadı: {v['stok_id']}")
            ad = hedef
            yeni = _satis_yuvarla(v["yeni_tutar"])
            # İsim eşleşmesi (büyük/küçük harf)
            mevcut_by_u = {(f.fiyat_adi or "").strip().upper(): f for f in list(stok.fiyatlar)}
            eski_f = mevcut_by_u.get(ad.upper())
            eski = eski_f.tutar if eski_f else None
            para = (getattr(eski_f, "para_birimi", None) if eski_f else None) or "TL"
            kdv = getattr(eski_f, "kdv_durumu", None) if eski_f else None
            if eski_f is None:
                stok.fiyatlar.append(
                    StokFiyati(fiyat_adi=ad, tutar=yeni, para_birimi=para, kdv_durumu=kdv)
                )
            else:
                if Decimal(str(eski_f.tutar)) == yeni:
                    continue
                eski_f.tutar = yeni
            session.add(
                StokFiyatGecmisi(
                    stok_id=stok.id,
                    fiyat_adi=ad,
                    eski_tutar=eski,
                    yeni_tutar=yeni,
                    degisim_tarihi=datetime.now(),
                )
            )
            guncellenen += 1
        session.flush()
    sonuc = {"stok_adet": guncellenen}
    try:
        audit_document(
            "ALIS_FATURA_TOPLU_SATIS_FIYAT",
            modul="alis",
            kayit_id=str(int(fatura_id)),
            belge_no=fatura_no or str(fatura_id),
            aciklama=f"Kriter: {KRITERLER.get(kriter)} · hedef {hedef_etiket}",
            yeni={
                "kriter": kriter,
                "stok_adet": sonuc.get("stok_adet"),
                "hedef": hedef,
                "degisimler": [
                    {
                        "stok_id": v["stok_id"],
                        "eski": str(v.get("eski_tutar")),
                        "yeni": str(v["yeni_tutar"]),
                    }
                    for v in by_stok.values()
                ],
            },
        )
    except Exception:
        pass
    adet = int(sonuc.get("stok_adet") or 0)
    return TopluFiyatKayitSonuc(
        stok_adet=adet,
        mesaj=f"{adet} ürünün {hedef_etiket} güncellendi.",
    )


def ayni_stok_baz_celiskileri(satirlar: list[dict], kriter: str) -> list[str]:
    """Aynı stok_id için farklı baz alış değerleri."""
    grup: dict[int, set[str]] = {}
    for s in satirlar:
        sid = s.get("stok_id")
        if not sid:
            continue
        baz = baz_sec(s, kriter)
        if baz is None:
            continue
        grup.setdefault(int(sid), set()).add(str(_q(baz)))
    uyari = []
    for sid, degerler in grup.items():
        if len(degerler) > 1:
            kod = next((x["stok_kodu"] for x in satirlar if x.get("stok_id") == sid), sid)
            uyari.append(f"{kod}: aynı stok için farklı alış bazları ({', '.join(sorted(degerler))})")
    return uyari
