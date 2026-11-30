"""Müşteri cari kartı — salt okunur kârlılık / analiz servisi.

Mevcut ``SatisKarAnalizService`` motorunu kullanır; maliyet uydurmaz, stok/fatura
yazmaz. Cari bakiyesi / tahsilat kâr üretmez.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from database.access import AccessError, kar_izinli, kar_zorunlu, maliyet_izinli, maliyet_zorunlu
from database.satis_kar_analiz_service import (
    MALIYET_YONTEMLERI,
    VERIFIED_ZERO,
    KarAnalizFiltre,
    KarAnalizSonuc,
    SatirAnaliz,
    SatisKarAnalizService,
    _BULUNAMAYAN_KODLAR,
    _KAR_HARIC_KODLAR,
    _q2,
)

SIFIR = Decimal("0")
AY_ADLARI = (
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
)


@dataclass
class MusteriAnalizKapsam:
    cari_id: int
    cari_kodu: str
    unvan: str
    baslangic: date
    bitis: date
    maliyet_yontemi: str = "FIFO"
    para_birimi: str = "TUM"  # TUM | TRY | USD | EUR ...
    gosterim: str = "FIRMA"  # FIRMA = kayıtlı firma PB; BELGE = belge PB gruplu
    iadeleri_dahil: bool = True


def varsayilan_tarih_araligi(*, bugun: date | None = None) -> tuple[date, date]:
    b = bugun or date.today()
    return date(b.year, 1, 1), b


def desteklenen_maliyet_turleri() -> list[dict[str, str]]:
    """UI seçici — motorun gerçekten desteklediği türler."""
    etiket = {
        "FIFO": "Fiilî / Kayıtlı (FIFO)",
        "SON ALIŞ FİYATI": "Son Alış (satır alanı)",
        "ORTALAMA ALIŞ FİYATI": "Ortalama Alış (satır alanı)",
        "AĞIRLIKLI ORTALAMA ALIŞ FİYATI": "Ağırlıklı Ort. (satır alanı)",
    }
    sonuc = []
    for y in MALIYET_YONTEMLERI:
        if y in etiket:
            sonuc.append({"kod": y, "etiket": etiket[y], "senaryo": False})
        else:
            # Geçmiş motor yöntemleri = karşılaştırma senaryosu
            sonuc.append({"kod": y, "etiket": f"Senaryo: {y}", "senaryo": True})
    return sonuc


def _yetki_zorunlu() -> None:
    maliyet_zorunlu()
    kar_zorunlu()


def _filtre(k: MusteriAnalizKapsam) -> KarAnalizFiltre:
    yontem = (k.maliyet_yontemi or "FIFO").strip() or "FIFO"
    if yontem not in MALIYET_YONTEMLERI:
        raise ValueError(f"Desteklenmeyen maliyet türü: {yontem}")
    if k.bitis < k.baslangic:
        raise ValueError("Bitiş tarihi başlangıçtan önce olamaz.")
    return KarAnalizFiltre(
        baslangic=k.baslangic,
        bitis=k.bitis,
        maliyet_yontemi=yontem,
        cari_id=int(k.cari_id),
        iadeleri_dahil=bool(k.iadeleri_dahil),
    )


def _pb_filtrele(satirlar: list[SatirAnaliz], pb: str) -> list[SatirAnaliz]:
    u = (pb or "TUM").strip().upper()
    if not u or u == "TUM":
        return list(satirlar)
    return [s for s in satirlar if (s.para_birimi or "TRY").upper() == u]


def _marj(kar: Decimal | None, net: Decimal | None) -> Decimal | None:
    if kar is None or net is None:
        return None
    if net == 0:
        return None
    return (kar / net * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _kapsama(ozet: dict) -> dict[str, Any]:
    """Maliyet kapsama oranı: maliyet gerektiren satırlardan doğrulanabilenler."""
    satir = int(ozet.get("satir_sayisi") or 0)
    bulunamayan = int(ozet.get("bulunamayan_satir") or 0)
    # Hizmet satırları da maliyet gerektiren sayılır; bilinmeyen ayrılmış
    bilinen = max(0, satir - bulunamayan)
    oran = None
    if satir > 0:
        oran = (Decimal(bilinen) / Decimal(satir) * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    return {
        "satir_sayisi": satir,
        "maliyet_bilinen_satir": bilinen,
        "maliyet_eksik_satir": bulunamayan,
        "kapsama_orani": oran,
        "kar_eksik": bool(ozet.get("kar_eksik")),
        "kar_tamamlandi": not bool(ozet.get("kar_eksik")),
    }


def analiz_calistir(kapsam: MusteriAnalizKapsam) -> dict[str, Any]:
    """Tek sorguda özet + satırlar + istisnalar + aylık/dönem kırılımı (yazma yok)."""
    _yetki_zorunlu()
    sonuc: KarAnalizSonuc = SatisKarAnalizService.analiz(_filtre(kapsam))
    satirlar = _pb_filtrele(sonuc.satirlar, kapsam.para_birimi)

    # PB filtresi sonrası özeti yeniden topla (motor özeti tüm PB'ler içindi)
    ozet = _satirlardan_ozet(satirlar, maliyet_yontemi=kapsam.maliyet_yontemi)
    kapsama = _kapsama(ozet)

    sifir = [s for s in satirlar if s.maliyet_kodu == VERIFIED_ZERO and s.belge_turu == "SATIS"]
    zarar = [
        s for s in satirlar
        if s.belge_turu == "SATIS" and s.brut_kar is not None and s.brut_kar < 0
    ]
    eksik = [s for s in satirlar if s.maliyet_kodu in _BULUNAMAYAN_KODLAR]

    aylik = _aylik_ozet(satirlar)
    donem = _donem_ozet(satirlar, kapsam.baslangic, kapsam.bitis)
    belgeler = _belge_ozet(satirlar)
    urunler = _urun_ozet(satirlar)
    para_set = sorted({(s.para_birimi or "TRY").upper() for s in sonuc.satirlar})

    senaryo = False
    for t in desteklenen_maliyet_turleri():
        if t["kod"] == kapsam.maliyet_yontemi:
            senaryo = bool(t.get("senaryo"))
            break

    return {
        "kapsam": {
            "cari_id": int(kapsam.cari_id),
            "cari_kodu": kapsam.cari_kodu,
            "unvan": kapsam.unvan,
            "baslangic": kapsam.baslangic,
            "bitis": kapsam.bitis,
            "maliyet_yontemi": kapsam.maliyet_yontemi,
            "para_birimi": kapsam.para_birimi,
            "gosterim": kapsam.gosterim,
            "iadeleri_dahil": kapsam.iadeleri_dahil,
            "senaryo": senaryo,
            "yenileme": datetime.now(),
            "sorgu_ms": sonuc.sorgu_ms,
        },
        "ozet": ozet,
        "kapsama": kapsama,
        "aylik": aylik,
        "donem": donem,
        "belgeler": belgeler,
        "urunler": urunler,
        "satirlar": satirlar,
        "istisnalar": {
            "sifir_maliyet": sifir,
            "zararina": zarar,
            "eksik_maliyet": eksik,
        },
        "para_birimleri": para_set,
        "bulgular": list(sonuc.bulgular or []),
    }


def _satirlardan_ozet(satirlar: list[SatirAnaliz], *, maliyet_yontemi: str) -> dict[str, Any]:
    net = maliyet = kar = SIFIR
    maliyetli_net = SIFIR
    bulunamayan_adet = 0
    bulunamayan_net = SIFIR
    iade_tutar = SIFIR
    miktar = SIFIR
    for s in satirlar:
        net += s.net_satis
        miktar += s.miktar
        if s.belge_turu == "IADE":
            iade_tutar += abs(s.net_satis)
        if s.toplam_maliyet is not None and s.brut_kar is not None:
            if s.maliyet_kodu not in _KAR_HARIC_KODLAR:
                maliyet += s.toplam_maliyet
                kar += s.brut_kar
                maliyetli_net += s.net_satis
        if s.maliyet_kodu in _BULUNAMAYAN_KODLAR:
            bulunamayan_adet += 1
            bulunamayan_net += s.net_satis
    net_q = _q2(net)
    maliyet_q = _q2(maliyet)
    # Brüt kâr = maliyetli net − maliyet (eksik satırlar şişirmez)
    maliyetli_net_q = _q2(maliyetli_net)
    brut_kar = _q2(maliyetli_net_q - maliyet_q)
    return {
        "net_satis": net_q,
        "maliyet": maliyet_q,
        "brut_kar": brut_kar,
        "kar_marji": _marj(brut_kar, maliyetli_net_q if maliyetli_net_q != 0 else None),
        "maliyetli_net": maliyetli_net_q,
        "kar_eksik": maliyetli_net_q != net_q,
        "iade_tutari": _q2(iade_tutar),
        "net_miktar": miktar,
        "belge_sayisi": len({(s.belge_turu, s.belge_id) for s in satirlar}),
        "satir_sayisi": len(satirlar),
        "bulunamayan_satir": bulunamayan_adet,
        "bulunamayan_net": _q2(bulunamayan_net),
        "maliyet_yontemi": maliyet_yontemi,
    }


def _aylik_ozet(satirlar: list[SatirAnaliz]) -> list[dict[str, Any]]:
    grup: dict[tuple[int, int], list[SatirAnaliz]] = defaultdict(list)
    for s in satirlar:
        grup[(s.tarih.year, s.tarih.month)].append(s)
    out = []
    for (yil, ay) in sorted(grup.keys()):
        o = _satirlardan_ozet(grup[(yil, ay)], maliyet_yontemi="")
        out.append(
            {
                "yil": yil,
                "ay": ay,
                "etiket": f"{yil} / {AY_ADLARI[ay - 1]}",
                "baslangic": date(yil, ay, 1),
                "bitis": _ay_sonu(yil, ay),
                **o,
            }
        )
    return out


def _ay_sonu(yil: int, ay: int) -> date:
    import calendar

    return date(yil, ay, calendar.monthrange(yil, ay)[1])


def _donem_ozet(satirlar: list[SatirAnaliz], bas: date, bit: date) -> list[dict[str, Any]]:
    """Seçili aralıkta çeyrek + yıllık kırılım (mali takvim varsayımı yok: takvim çeyreği)."""
    # Yıllık
    yillik: dict[int, list[SatirAnaliz]] = defaultdict(list)
    for s in satirlar:
        yillik[s.tarih.year].append(s)
    out = []
    for yil in sorted(yillik.keys()):
        o = _satirlardan_ozet(yillik[yil], maliyet_yontemi="")
        out.append(
            {
                "tur": "YIL",
                "etiket": f"Yıl {yil}",
                "baslangic": max(bas, date(yil, 1, 1)),
                "bitis": min(bit, date(yil, 12, 31)),
                **o,
            }
        )
    # Çeyrek
    ceyrek: dict[tuple[int, int], list[SatirAnaliz]] = defaultdict(list)
    for s in satirlar:
        q = (s.tarih.month - 1) // 3 + 1
        ceyrek[(s.tarih.year, q)].append(s)
    for (yil, q) in sorted(ceyrek.keys()):
        o = _satirlardan_ozet(ceyrek[(yil, q)], maliyet_yontemi="")
        ay0 = (q - 1) * 3 + 1
        out.append(
            {
                "tur": "CEYREK",
                "etiket": f"{yil} Q{q}",
                "baslangic": max(bas, date(yil, ay0, 1)),
                "bitis": min(bit, _ay_sonu(yil, ay0 + 2)),
                **o,
            }
        )
    return out


def _belge_ozet(satirlar: list[SatirAnaliz]) -> list[dict[str, Any]]:
    grup: dict[tuple, list[SatirAnaliz]] = defaultdict(list)
    for s in satirlar:
        grup[(s.belge_turu, s.belge_id, s.belge_no, s.tarih)].append(s)
    out = []
    for (tur, bid, bno, tarih), ls in sorted(grup.items(), key=lambda x: x[0][3], reverse=True):
        o = _satirlardan_ozet(ls, maliyet_yontemi="")
        out.append(
            {
                "belge_turu": tur,
                "belge_id": bid,
                "belge_no": bno,
                "tarih": tarih,
                "para_birimi": (ls[0].para_birimi or "TRY") if ls else "TRY",
                **o,
            }
        )
    return out


def _urun_ozet(satirlar: list[SatirAnaliz]) -> list[dict[str, Any]]:
    grup: dict[str, list[SatirAnaliz]] = defaultdict(list)
    for s in satirlar:
        grup[s.urun_kodu or ""].append(s)
    out = []
    for kod, ls in grup.items():
        o = _satirlardan_ozet(ls, maliyet_yontemi="")
        # Birim karışmasın: birim bazlı miktar
        birim_miktar: dict[str, Decimal] = defaultdict(lambda: SIFIR)
        for s in ls:
            birim_miktar[s.birim or ""] += s.miktar
        out.append(
            {
                "urun_kodu": kod,
                "urun_adi": ls[0].urun_adi if ls else "",
                "birim_miktarlar": {k: _q2(v) for k, v in birim_miktar.items()},
                **o,
            }
        )
    out.sort(key=lambda r: r.get("net_satis") or SIFIR, reverse=True)
    return out


def satir_dict(s: SatirAnaliz) -> dict[str, Any]:
    return {
        "belge_turu": s.belge_turu,
        "belge_id": s.belge_id,
        "belge_no": s.belge_no,
        "tarih": s.tarih,
        "urun_kodu": s.urun_kodu,
        "urun_adi": s.urun_adi,
        "miktar": s.miktar,
        "birim": s.birim,
        "net_satis": s.net_satis,
        "birim_maliyet": s.birim_maliyet,
        "toplam_maliyet": s.toplam_maliyet,
        "brut_kar": s.brut_kar,
        "kar_marji": s.kar_marji,
        "para_birimi": s.para_birimi or "TRY",
        "maliyet_yontemi": s.maliyet_yontemi,
        "maliyet_durumu": s.maliyet_durumu,
        "maliyet_kodu": s.maliyet_kodu,
        "maliyet_kaynagi": s.maliyet_kaynagi,
        "durum": s.durum,
        "satir_id": s.satir_id,
        "kaynak_belge_no": s.kaynak_belge_no,
    }


def yetki_var_mi() -> bool:
    return bool(maliyet_izinli() and kar_izinli())
