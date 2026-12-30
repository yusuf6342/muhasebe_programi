"""Uzlaşılan (hedef) tutarın satır değişince geçersizleşmesi — teklif / sipariş / fatura ortak.

Kural: Uzlaşılan tutar, belirlendiği andaki ürün satırlarına aittir. Satırlarda toplamı
etkileyen bir değişiklik (satır ekleme/silme/çoğaltma, ürün, miktar, fiyat, iskonto, KDV,
birim, döviz/kur) olursa eski hedef kaldırılır; Net toplam güncel satırlardan hesaplanır.
Boş giriş satırı, odak, açıklama/termin, sıralama gibi toplamı etkilemeyen işlemler imzayı
değiştirmez. Kullanıcı yeni bir uzlaşılan tutar yazarsa (veya fiyat dağıtımı uygularsa) o
andaki satırlar yeni imza olur.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

# Toplamı etkileyen satır alanları (varsa).
_SAYISAL = (
    "miktar", "birim_fiyat", "birim_satis_fiyati", "teklif_fiyati",
    "iskonto_orani", "iskonto_orani_2", "iskonto_orani_3", "kdv_orani", "kur",
)
_METIN = ("urun_kodu", "birim", "para_birimi", "satir_uid")
_KIMLIK = ("product_id", "stok_id")
_TEKLIF_YEDEK_ALANLARI = ("teklif_fiyati", "net_birim_fiyat", "satir_toplam", "is_manual_price")
_FIYAT_ALANLARI = (
    "birim_fiyat", "birim_satis_fiyati", "iskonto_orani", "iskonto_orani_2", "iskonto_orani_3",
)


def _sayi(v: Any):
    if v in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(v).replace(",", ".")) if isinstance(v, str) else Decimal(str(v))
    except (InvalidOperation, ValueError):
        return str(v)


def _satir_imzasi(s: dict) -> tuple:
    sayisal = tuple((a, _sayi(s.get(a))) for a in _SAYISAL if a in s)
    metin = tuple((a, str(s.get(a) or "").strip()) for a in _METIN if a in s)
    kimlik = tuple((a, str(s.get(a) or "")) for a in _KIMLIK if a in s)
    return (sayisal, metin, kimlik)


def _belge_imzasi(dialog) -> tuple:
    pb = ""
    try:
        w = getattr(dialog, "para_birimi", None)
        pb = (w.get() if hasattr(w, "get") else str(w or "")).strip().upper()
    except Exception:
        pb = ""
    kur = ""
    fn = getattr(dialog, "_kur_degeri", None)
    if callable(fn):
        try:
            kur = str(_sayi(fn()))
        except Exception:
            kur = ""
    return (pb, kur)


def satir_imzasi(dialog) -> tuple:
    satirlar = list(getattr(dialog, "satirlar", None) or [])
    return (_belge_imzasi(dialog), tuple(_satir_imzasi(s) for s in satirlar))


def sifirla(dialog) -> None:
    """Yeni belge / yükleme / fiyat dağıtımı sonrası: sonraki hesapta güncel satırlar kabul edilir."""
    dialog._uzlasma_imza = None
    dialog._uzlasma_imza_hedef = None


def _satir_listesini_yenile(dialog) -> None:
    for ad in ("satir_listesini_yenile", "_satir_listesini_yenile", "_satir_tablo_yenile"):
        fn = getattr(dialog, ad, None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
            return


def _dagitim_yedegini_geri_yukle(dialog, eski_imza: tuple) -> bool:
    """Fiyat dağıtımı yedeği varsa, dağıtımdan sonra dokunulmamış satırların fiyatlarını geri verir."""
    snap = getattr(dialog, "_uzlasilan_fiyat_snapshot", None)
    satirlar = getattr(dialog, "satirlar", None) or []
    if not snap or not satirlar:
        return False
    if any((s.get("referans_birim_fiyat") not in (None, "")) for s in satirlar):
        return False  # fatura: referans fiyat mekanizması geri döndürür
    eski_satirlar = eski_imza[1]
    degisti = False
    for i, yedek in enumerate(snap):
        if i >= len(satirlar) or i >= len(eski_satirlar):
            break
        s = satirlar[i]
        simdi = _satir_imzasi(s)
        if simdi != eski_satirlar[i]:
            continue  # kullanıcı bu satıra dağıtımdan sonra dokunmuş
        for alan in _FIYAT_ALANLARI + _TEKLIF_YEDEK_ALANLARI:
            if alan in yedek and yedek[alan] is not None and s.get(alan) != yedek[alan]:
                s[alan] = yedek[alan]
                degisti = True
        if yedek.get("teklif_fiyati") is not None:
            s["birim_satis_fiyati"] = yedek["teklif_fiyati"]
    return degisti


def kontrol(dialog) -> bool:
    """Toplam hesabından önce çağrılır. Eski hedef geçersizse temizler; temizlediyse True."""
    if getattr(dialog, "_uzlasma_kontrol_icinde", False):
        return False
    if getattr(dialog, "_duzeltme_id", None) and not getattr(dialog, "_fatura_yukleniyor", False):
        from fatura_duzeltme_ui import neti_koru

        if neti_koru(dialog):
            return False
    if getattr(dialog, "_fatura_yukleniyor", False):
        sifirla(dialog)
        return False
    hedef = getattr(dialog, "_uzlasilan_tutar", None)
    if hedef is None:
        sifirla(dialog)
        return False
    imza = satir_imzasi(dialog)
    kayitli = getattr(dialog, "_uzlasma_imza", None)
    if kayitli is None or getattr(dialog, "_uzlasma_imza_hedef", None) != hedef:
        dialog._uzlasma_imza = imza
        dialog._uzlasma_imza_hedef = hedef
        return False
    if imza == kayitli:
        return False

    dialog._uzlasma_kontrol_icinde = True
    try:
        fiyat_yenilendi = _dagitim_yedegini_geri_yukle(dialog, kayitli)
        if any(
            (s.get("referans_birim_fiyat") not in (None, ""))
            for s in (getattr(dialog, "satirlar", None) or [])
        ):
            fiyat_yenilendi = True
        from fatura_satir_hucre_edit import uzlasma_etkisini_kaldir

        uzlasma_etkisini_kaldir(dialog)
        # "Uzlaşma yok" = None (0 değil); kalan işaretler birlikte temizlenir.
        dialog._uzlasilan_tutar = None
        dialog._uzlasilan_fiyat_snapshot = None
        dialog._uzlasilan_snapshot_brut = None
        if fiyat_yenilendi:
            _satir_listesini_yenile(dialog)
    finally:
        dialog._uzlasma_kontrol_icinde = False
        sifirla(dialog)
    return True
