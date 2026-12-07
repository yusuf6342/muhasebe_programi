"""Tahsilat ve mahsup esaslı kâr gerçekleşme — ürün kârı satış kâr analiziyle ortaktır.

Ürün brüt satış kârı, Satış Kâr Analizi'nin doğrulanmış maliyet kapsamıdır.
Tahsilat bu toplamı daraltmaz; yalnız gerçekleşen ve bekleyen payı böler.

  G = doğrulanmış ürün kârı (hizmet ve maliyeti bulunamayan satış hariç)
  F = belgenin KDV dahil karşılanabilir alacağı
  S = değerlendirme tarihine kadar iptal edilmemiş kapatma payı
  r = min(1, S/F)   F=0 ise oran yok, yeni kâr üretilmez
  R = G × r    B = G − R
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import func, select

from database.database import get_session

_Q = Decimal("0.01")
_SIFIR = Decimal("0")
_BIR = Decimal("1")


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(_Q, rounding=ROUND_HALF_UP)


def satir_urun_kara_dahil(satir) -> bool:
    """Satış kâr özetinin ürüne kattığı satır. Hizmet ve bulunamayan maliyet dışarıda."""
    from database.satis_kar_analiz_service import (
        PARTIAL_MISSING,
        VERIFIED_ZERO,
        _KAR_HARIC_KODLAR,
    )

    if getattr(satir, "kapsam", "urun") == "hizmet":
        return False
    kod = satir.maliyet_kodu
    if kod == VERIFIED_ZERO and satir.brut_kar is not None:
        return True
    if kod == PARTIAL_MISSING and satir.toplam_maliyet is not None and satir.brut_kar is not None:
        return True
    if (
        satir.toplam_maliyet is not None
        and satir.brut_kar is not None
        and kod not in _KAR_HARIC_KODLAR
    ):
        return True
    return False


def oran_hesapla(brut: Decimal, alacak: Decimal, karsilanan: Decimal) -> dict[str, Any]:
    """Aynı işaretli dağılım. Fazla bağlama %100 üstü kâr yaratmaz; aşan tutar ayrıca durur."""
    g = _q2(brut)
    f = _q2(abs(alacak))
    s = _q2(abs(karsilanan))
    asan = _q2(s - f) if f > 0 and s > f else _SIFIR
    if f <= 0:
        return {
            "oran": None,
            "gerceklesen": _SIFIR,
            "bekleyen": g,
            "asan": _SIFIR,
            "durum": "Alacak yok",
        }
    oran = min(_BIR, s / f)
    gerceklesen = _q2(g * oran)
    bekleyen = _q2(g - gerceklesen)
    if asan > 0:
        durum = "Tam gerçekleşti · fazla bağlama avans"
    elif s <= 0:
        durum = "Gerçekleşmedi"
    elif s >= f:
        durum = "Tam gerçekleşti"
    else:
        durum = "Kısmen gerçekleşti"
    return {
        "oran": oran,
        "gerceklesen": gerceklesen,
        "bekleyen": bekleyen,
        "asan": asan,
        "durum": durum,
    }


def gerceklesme_derle(
    satirlar: list,
    ozet: dict[str, Any] | None,
    kapanma: dict[tuple, dict[str, Any]],
    *,
    rapor_tarihi: date,
    maliyet_yontemi: str = "FIFO",
) -> dict[str, Any]:
    """Belge katkıları. Ürün kârı toplamı, verilen özetin doğrulanmış brüt kârına eşitlenir."""
    from database.satis_kar_analiz_service import _KAR_HARIC_KODLAR

    belgeler: dict[tuple, dict[str, Any]] = {}
    for s in satirlar:
        anahtar = (s.belge_turu, int(s.belge_id))
        b = belgeler.get(anahtar)
        if b is None:
            b = {
                "belge_turu": s.belge_turu,
                "fatura_id": int(s.belge_id),
                "fatura_no": s.belge_no,
                "tarih": s.tarih,
                "cari_id": s.cari_id,
                "musteri": s.cari_unvan or "",
                "net_satis": _SIFIR,
                "maliyet": _SIFIR,
                "brut_kar": _SIFIR,
                "bilinen": False,
                "urun_satir": 0,
                "eksik_net": _SIFIR,
                "hizmet_katki": _SIFIR,
            }
            belgeler[anahtar] = b
        if getattr(s, "kapsam", "urun") == "hizmet":
            if s.brut_kar is not None and s.maliyet_kodu not in _KAR_HARIC_KODLAR:
                b["hizmet_katki"] += _q2(s.brut_kar)
            continue
        b["urun_satir"] += 1
        b["net_satis"] += _q2(s.net_satis)
        if satir_urun_kara_dahil(s):
            b["bilinen"] = True
            b["maliyet"] += _q2(s.toplam_maliyet)
            b["brut_kar"] += _q2(s.brut_kar)
        elif s.maliyet_kodu in _KAR_HARIC_KODLAR or s.brut_kar is None:
            b["eksik_net"] += _q2(s.net_satis)

    satir_cikti: list[dict[str, Any]] = []
    for b in belgeler.values():
        if b["urun_satir"] == 0:
            continue
        kap = kapanma.get((b["belge_turu"], b["fatura_id"]), {})
        hesap_disi = b["urun_satir"] > 0 and not b["bilinen"]
        if hesap_disi:
            pay = {
                "oran": None,
                "gerceklesen": None,
                "bekleyen": None,
                "asan": _SIFIR,
                "durum": "Kâr hesaplanamıyor",
            }
            kar = None
        else:
            kar = _q2(b["brut_kar"]) if b["bilinen"] else _SIFIR
            pay = oran_hesapla(kar, _q2(kap.get("alacak") or 0), _q2(kap.get("karsilanan") or 0))
            if not kap.get("hareket"):
                pay = dict(pay)
                if pay["durum"] == "Alacak yok":
                    pay["durum"] = "Açık kalem yok · tahsilat isimden sayılmadı"
        satir_cikti.append(
            {
                **{k: b[k] for k in (
                    "belge_turu", "fatura_id", "fatura_no", "tarih", "cari_id", "musteri",
                )},
                "net_satis": _q2(b["net_satis"]),
                "maliyet": _q2(b["maliyet"]) if b["bilinen"] else None,
                "brut_kar": kar,
                "eksik_net": _q2(b["eksik_net"]),
                "hizmet_katki": _q2(b["hizmet_katki"]),
                "alacak_f": _q2(kap.get("alacak") or 0),
                "karsilanan_s": _q2(kap.get("karsilanan") or 0),
                "oran": pay["oran"],
                "gerceklesen": pay["gerceklesen"],
                "bekleyen": pay["bekleyen"],
                "asan": pay["asan"],
                "durum": pay["durum"],
                "hesap_disi": hesap_disi,
                "acik_kalem": bool(kap.get("hareket")),
            }
        )

    hedef = _q2((ozet or {}).get("brut_kar") or 0) if ozet else None
    if hedef is not None:
        _kurus_dengele(satir_cikti, hedef)

    toplam = gerceklesen = bekleyen = bekleyen_tahsilat = _SIFIR
    hesap_disi = 0
    asan = _SIFIR
    for s in satir_cikti:
        bekleyen_tahsilat += _q2(s.get("alacak_f") or 0) - _q2(s.get("karsilanan_s") or 0)
        if s["hesap_disi"] or s["brut_kar"] is None:
            hesap_disi += 1
            continue
        toplam += s["brut_kar"]
        gerceklesen += s["gerceklesen"] or _SIFIR
        bekleyen += s["bekleyen"] or _SIFIR
        asan += s["asan"]
    satir_cikti.sort(key=lambda s: (s["tarih"], s["fatura_id"]), reverse=True)
    hizmet = _q2((ozet or {}).get("hizmet_katki") or 0)
    return {
        "rapor_tarihi": rapor_tarihi,
        "maliyet_yontemi": maliyet_yontemi,
        "esas": "Kesin tahsilat ve mahsup",
        "ozet": {
            "toplam_brut_kar": _q2(toplam),
            "gerceklesen_brut_kar": _q2(gerceklesen),
            "bekleyen_brut_kar": _q2(bekleyen),
            "bekleyen_tahsilat": _q2(bekleyen_tahsilat),
            "toplam_net_satis": _q2((ozet or {}).get("net_satis") or 0),
            "maliyet": _q2((ozet or {}).get("maliyet") or 0),
            "bulunamayan_net": _q2((ozet or {}).get("bulunamayan_net") or 0),
            "bulunamayan_satir": int((ozet or {}).get("bulunamayan_satir") or 0),
            "bulunamayan_urun": int((ozet or {}).get("bulunamayan_urun") or 0),
            "dogrulanmis_sifir_satir": int((ozet or {}).get("dogrulanmis_sifir_satir") or 0),
            "dogrulanmis_sifir_net": _q2((ozet or {}).get("dogrulanmis_sifir_net") or 0),
            "hizmet_katki": hizmet,
            "hizmet_net": _q2((ozet or {}).get("hizmet_net") or 0),
            "hesap_disi": hesap_disi,
            "fatura_sayisi": len(satir_cikti),
            "asan_baglama": _q2(asan),
            "maliyet_yontemi": maliyet_yontemi,
        },
        "satirlar": satir_cikti,
    }


def _kurus_dengele(satirlar: list[dict[str, Any]], hedef: Decimal) -> None:
    aday = [s for s in satirlar if s.get("brut_kar") is not None and not s.get("hesap_disi")]
    if not aday:
        return
    fark = _q2(hedef - sum((s["brut_kar"] for s in aday), _SIFIR))
    if fark == 0:
        return
    secilen = sorted(aday, key=lambda s: (s["tarih"], s["belge_turu"], s["fatura_id"]))[-1]
    secilen["brut_kar"] = _q2(secilen["brut_kar"] + fark)
    pay = oran_hesapla(secilen["brut_kar"], secilen["alacak_f"], secilen["karsilanan_s"])
    if secilen["durum"].startswith("Açık kalem yok") and pay["durum"] == "Alacak yok":
        pay["durum"] = secilen["durum"]
    secilen["gerceklesen"] = pay["gerceklesen"]
    secilen["bekleyen"] = pay["bekleyen"]
    secilen["oran"] = pay["oran"]


def _fatura_tahsilatlari(
    session, fatura_idler: list[int], rapor_tarihi: date, *, baslik_yedek: bool = False
) -> dict[int, Decimal]:
    """Faturanın ödeme satırları. Başlık yedeği ayrıca istenirse, satırı olmayan faturada kullanılır."""
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiTahsilati

    idler = sorted({int(i) for i in fatura_idler if i})
    if not idler:
        return {}
    sonuc: dict[int, Decimal] = {}
    for fid, tutar in session.execute(
        select(SatisFaturasiTahsilati.fatura_id, func.sum(SatisFaturasiTahsilati.tutar))
        .where(
            SatisFaturasiTahsilati.fatura_id.in_(idler),
            SatisFaturasiTahsilati.tahsilat_tarihi <= rapor_tarihi,
        )
        .group_by(SatisFaturasiTahsilati.fatura_id)
    ).all():
        sonuc[int(fid)] = _q2(tutar)
    eksik = [i for i in idler if i not in sonuc]
    if baslik_yedek and eksik:
        for fid, tutar, tarih in session.execute(
            select(SatisFaturasi.id, SatisFaturasi.tahsilat_tutari, SatisFaturasi.fatura_tarihi).where(
                SatisFaturasi.id.in_(eksik)
            )
        ).all():
            if _q2(tutar) > 0 and isinstance(tarih, date) and tarih <= rapor_tarihi:
                sonuc[int(fid)] = _q2(tutar)
    return sonuc


def karsilama_birlestir(kapatma, fatura_tahsilati, alacak) -> Decimal:
    """Kapatma ile faturanın kendi tahsilatı aynı para olabilir; büyük olan alınır, toplanmaz.

    Sonuç fatura borcuyla kırpılmaz. Borcu aşan gerçek bağlama raporda görünür.
    ``alacak`` çağrı uyumu için durur; tutarı sınırlamaz.
    """
    del alacak
    return max(_q2(kapatma), _q2(fatura_tahsilati))


def karsilanan_tutar(kapatma, kalem_kapanan, odeme_satiri, alacak) -> Decimal:
    """S, belgeye düşen gerçek paylardır. Aynı paranın ikinci gösterimi eklenmez.

    Kapatma payları kendi aralarında toplanmış kabul edilir; ödeme satırları da öyle.
    İkisi birden varsa bunlar ayrı kimlikli paydır ve birlikte sayılır. Borcu aşan tutar gizlenmez.
    Yalnız biri varsa açık kalemde kapanmış tutar onun türetilmiş karşılığıdır; büyük olan alınır.
    İkisi de yoksa doğrudan kapanış (açık kalem) geçerlidir. Fatura başlığı bu hesaba girmez.
    """
    kapatma_t = _q2(kapatma)
    kalem = _q2(kalem_kapanan)
    odeme = _q2(odeme_satiri)
    if kapatma_t > 0 and odeme > 0:
        tutar = _q2(kapatma_t + odeme)
    elif kapatma_t > 0:
        tutar = max(kapatma_t, kalem)
    elif odeme > 0:
        tutar = max(odeme, kalem)
    else:
        tutar = kalem
    return karsilama_birlestir(tutar, 0, alacak)


def _kapanma_haritasi(satirlar: list, rapor_tarihi: date) -> dict[tuple, dict[str, Any]]:
    """Belge başına F ve S. S, değerlendirme gününe kadar iptal edilmemiş kapatma payıdır."""
    from database.models.cari import CariKapatma, SatisHareketi

    anahtarlar = {(s.belge_turu, int(s.belge_id), s.belge_no, s.cari_id) for s in satirlar}
    if not anahtarlar:
        return {}
    nolar = list({a[2] for a in anahtarlar if a[2]})
    sonuc: dict[tuple, dict[str, Any]] = {}
    with get_session() as session:
        hareketler = list(
            session.scalars(
                select(SatisHareketi)
                .where(SatisHareketi.belge_no.in_(nolar))
                .order_by(SatisHareketi.id)
            ).all()
        )
        gruplar: dict[tuple[str, int | None], list] = {}
        for h in hareketler:
            k = ((h.belge_no or "").strip(), int(h.cari_id) if h.cari_id else None)
            gruplar.setdefault(k, []).append(h)
        idler = [int(h.id) for hs in gruplar.values() for h in hs]
        paylar: dict[int, Decimal] = {}
        if idler:
            for k in session.scalars(
                select(CariKapatma).where(
                    CariKapatma.hedef_hareket_id.in_(idler),
                    CariKapatma.iptal.is_(False),
                    CariKapatma.tarih <= rapor_tarihi,
                )
            ).all():
                paylar[int(k.hedef_hareket_id)] = paylar.get(int(k.hedef_hareket_id), _SIFIR) + _q2(k.tutar)
        fatura_tahsilati = _fatura_tahsilatlari(
            session,
            [belge_id for tur, belge_id, _, _ in anahtarlar if tur == "SATIS"],
            rapor_tarihi,
        )
        for tur, belge_id, no, cari_id in anahtarlar:
            hs = gruplar.get(((no or "").strip(), int(cari_id) if cari_id else None), [])
            if not hs:
                sonuc[(tur, belge_id)] = {"alacak": _SIFIR, "karsilanan": _SIFIR, "hareket": False}
                continue
            kapatilan = _q2(sum((paylar.get(int(h.id), _SIFIR) for h in hs), _SIFIR))
            esas = _q2(next((h.satis_tutari for h in hs if _q2(h.satis_tutari) != 0), hs[0].satis_tutari))
            if esas == 0:
                esas = _q2(abs(_q2(hs[0].kalan_acik_tutar)) + kapatilan)
            else:
                esas = _q2(abs(esas))
            kalan_acik = _q2(sum((max(_q2(h.kalan_acik_tutar), _SIFIR) for h in hs), _SIFIR))
            kalem_kapanan = _q2(max(_SIFIR, esas - kalan_acik))
            odeme = fatura_tahsilati.get(int(belge_id), _SIFIR) if tur == "SATIS" else _SIFIR
            sonuc[(tur, belge_id)] = {
                "alacak": esas,
                "karsilanan": karsilanan_tutar(kapatilan, kalem_kapanan, odeme, esas),
                "hareket": True,
            }
    return sonuc


def fatura_kar_gerceklesme(
    bas: date,
    bit: date,
    *,
    rapor_tarihi: date | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Satış döneminin ürün kârı + değerlendirme tarihine kadar gerçekleşme.

    ``limit`` toplamı kesmez. Eski 500 kayıt sınırı ürün kârını eksik bırakıyordu.
    """
    from database.satis_kar_analiz_service import KarAnalizFiltre, SatisKarAnalizService

    rapor_tarihi = rapor_tarihi or date.today()
    filtre = KarAnalizFiltre(
        baslangic=bas,
        bitis=bit,
        maliyet_yontemi="FIFO",
        iadeleri_dahil=True,
        karlilik="tumu",
    )
    analiz = SatisKarAnalizService.analiz(filtre)
    kapanma = _kapanma_haritasi(analiz.satirlar, rapor_tarihi)
    paket = gerceklesme_derle(
        analiz.satirlar,
        analiz.ozet,
        kapanma,
        rapor_tarihi=rapor_tarihi,
        maliyet_yontemi="FIFO",
    )
    paket["bas"] = bas
    paket["bit"] = bit
    paket["maliyet_ok"] = True
    if limit is not None and int(limit) > 0:
        paket["satirlar_tam"] = paket["satirlar"]
        paket["satirlar"] = paket["satirlar"][: int(limit)]
    return paket
