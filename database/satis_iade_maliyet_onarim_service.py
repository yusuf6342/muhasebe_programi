"""Satış iadesi stok maliyeti onarımı — Cin mevcut kuralı.

Kural (``SatisIadeFaturasiService._iade_girisi`` / ``_fifo_maliyet_coz``):
1) Kaynak satış satırının kaydedilmiş FIFO birim maliyeti
2) Yoksa iade anındaki açık katmanların ağırlıklı FIFO maliyeti
3) Ticari iade/satış bedeli maliyet değildir; tahmin üretilmez

Yeni stok/fatura/kasa hareketi yazmaz. Yalnız ``birim_maliyet`` / lot maliyeti
ve bağlı çıkış maliyetlerini günceller.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.satis_faturasi import SatisFaturasiSatiri
from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeFaturasiSatiri
from database.models.stok import StokHareketi, StokKarti, StokLotu
from database.satis_faturasi_service import SatisFaturasiService
from database.stok_service import CIKIS_HAREKETLERI, GIRIS_HAREKETLERI

_Q = Decimal("0.0001")
_SIFIR = Decimal("0")
_GIRIS = set(GIRIS_HAREKETLERI) | {"İRSALİYE İADE GİRİŞ"}
_CIKIS = set(CIKIS_HAREKETLERI) | {"İRSALİYE ÇIKIŞ"}


def _d(v) -> Decimal:
    if v is None:
        return _SIFIR
    return Decimal(str(v))


def _q(v: Decimal) -> Decimal:
    return _d(v).quantize(_Q, rounding=ROUND_HALF_UP)


def _fifo_aninda(lots: list[list[Decimal]]) -> Decimal | None:
    miktar = sum((x[0] for x in lots), _SIFIR)
    if miktar <= 0:
        return None
    tutar = sum((x[0] * x[1] for x in lots), _SIFIR)
    return _q(tutar / miktar)


def _giris_uygula(lots: list[list[Decimal]], miktar: Decimal, maliyet: Decimal) -> None:
    m = _d(miktar)
    if m > 0:
        lots.append([m, _d(maliyet)])


def _cikis_uygula(lots: list[list[Decimal]], miktar: Decimal) -> Decimal | None:
    """Tüketilen ağırlıklı birim maliyet; katman yoksa None."""
    kalan = _d(miktar)
    tutar = _SIFIR
    tuket = _SIFIR
    while kalan > 0 and lots:
        al = min(kalan, lots[0][0])
        tutar += al * lots[0][1]
        lots[0][0] -= al
        kalan -= al
        tuket += al
        if lots[0][0] <= 0:
            lots.pop(0)
    if tuket <= 0:
        return None
    return _q(tutar / tuket)


def iade_maliyetlerini_onar(session: Session) -> dict[str, Any]:
    """Tüm İADE GİRİŞ hareketlerini Cin kuralıyla tarar/onarır. Tek transaction."""
    iade_hareketleri = list(
        session.scalars(
            select(StokHareketi)
            .where(StokHareketi.hareket_turu == "İADE GİRİŞ")
            .order_by(StokHareketi.tarih.asc(), StokHareketi.id.asc())
        ).all()
    )
    if not iade_hareketleri:
        return {
            "taranan_hareket": 0,
            "taranan_kart": 0,
            "kanitlanan_kart": 0,
            "duzeltilen_kart": 0,
            "duzeltilen_hareket": 0,
            "cozulemeyen_kart": 0,
            "satirlar": [],
        }

    stok_idler = sorted({int(h.stok_id) for h in iade_hareketleri})
    kartlar = {
        int(k.id): k
        for k in session.scalars(select(StokKarti).where(StokKarti.id.in_(stok_idler))).all()
    }
    tum_hareket = list(
        session.scalars(
            select(StokHareketi)
            .where(StokHareketi.stok_id.in_(stok_idler))
            .order_by(StokHareketi.stok_id.asc(), StokHareketi.tarih.asc(), StokHareketi.id.asc())
        ).all()
    )
    by_stok: dict[int, list[StokHareketi]] = defaultdict(list)
    for h in tum_hareket:
        by_stok[int(h.stok_id)].append(h)

    iade_satirlar = session.execute(
        select(SatisIadeFaturasi, SatisIadeFaturasiSatiri)
        .join(SatisIadeFaturasiSatiri, SatisIadeFaturasiSatiri.iade_id == SatisIadeFaturasi.id)
        .where(SatisIadeFaturasi.durum.is_distinct_from("İPTAL"))
    ).all()
    iade_map: dict[tuple[str, str], SatisIadeFaturasiSatiri] = {}
    for fatura, satir in iade_satirlar:
        iade_map[(fatura.iade_no or "", (satir.urun_kodu or "").strip())] = satir

    kaynak_idler = {
        int(s.kaynak_fatura_satiri_id)
        for s in iade_map.values()
        if s.kaynak_fatura_satiri_id
    }
    kaynaklar = {
        int(s.id): s
        for s in session.scalars(
            select(SatisFaturasiSatiri).where(SatisFaturasiSatiri.id.in_(list(kaynak_idler) or [0]))
        ).all()
    } if kaynak_idler else {}

    lotlar = {
        int(l.id): l
        for l in session.scalars(
            select(StokLotu).where(StokLotu.stok_id.in_(stok_idler))
        ).all()
    }

    rapor: list[dict[str, Any]] = []
    etkilenen_kart: set[int] = set()
    kanit_kart: set[int] = set()
    cozulemeyen: set[int] = set()
    duzeltilen_hareket = 0
    simdi = datetime.now()

    for sid in stok_idler:
        kart = kartlar.get(sid)
        if kart is None or getattr(kart, "is_deleted", False):
            continue
        lots: list[list[Decimal]] = []
        # lot_id → güncel birim maliyet (simülasyon + yazım)
        lot_maliyet: dict[int, Decimal] = {}
        for h in by_stok[sid]:
            tur = h.hareket_turu
            m = _d(h.miktar)
            mevcut = _d(h.birim_maliyet)
            if tur == "İADE GİRİŞ":
                kod = (kart.stok_kodu or "").strip()
                satir = iade_map.get((h.belge_no or "", kod))
                dogru: Decimal | None = None
                yontem = ""
                kaynak_bilgi = ""
                if satir and satir.kaynak_fatura_satiri_id:
                    kay = kaynaklar.get(int(satir.kaynak_fatura_satiri_id))
                    if kay is not None:
                        birim = SatisFaturasiService.satir_birim_maliyeti(session, kay)
                        if birim is not None and _d(birim) > 0:
                            dogru = _q(birim)
                            yontem = "kaynak_satis_fifo"
                            kaynak_bilgi = (
                                f"kaynak_satir_id={kay.id}"
                            )
                if dogru is None:
                    fifo = _fifo_aninda(lots)
                    if fifo is not None and fifo > 0:
                        dogru = fifo
                        yontem = "iade_ani_fifo"
                        kaynak_bilgi = f"once_hareket_id<{h.id}"
                satir_oz = {
                    "stok_id": sid,
                    "stok_kodu": kart.stok_kodu,
                    "stok_adi": kart.stok_adi,
                    "aktif": bool(kart.aktif),
                    "kart_turu": kart.kart_turu,
                    "hareket_id": int(h.id),
                    "belge_no": h.belge_no,
                    "tarih": h.tarih,
                    "miktar": m,
                    "eski_maliyet": mevcut,
                    "yeni_maliyet": dogru,
                    "yontem": yontem,
                    "kaynak": kaynak_bilgi,
                    "lot_id": int(h.lot_id) if h.lot_id else None,
                    "iade_fatura_var": satir is not None,
                }
                if dogru is None:
                    satir_oz["durum"] = "eksik_kaynak"
                    cozulemeyen.add(sid)
                    rapor.append(satir_oz)
                    # Maliyet bilinmiyor; katmana mevcut (0 olabilir) ile devam
                    _giris_uygula(lots, m, mevcut)
                    if h.lot_id:
                        lot_maliyet[int(h.lot_id)] = mevcut
                    continue
                if _q(mevcut) == dogru:
                    satir_oz["durum"] = "dogru"
                    rapor.append(satir_oz)
                    _giris_uygula(lots, m, dogru)
                    if h.lot_id:
                        lot_maliyet[int(h.lot_id)] = dogru
                    continue
                # Onar
                kanit_kart.add(sid)
                etkilenen_kart.add(sid)
                h.birim_maliyet = dogru
                if h.lot_id and int(h.lot_id) in lotlar:
                    lot = lotlar[int(h.lot_id)]
                    lot.birim_maliyet = dogru
                    lot_maliyet[int(h.lot_id)] = dogru
                if satir is not None:
                    satir.fifo_birim_maliyeti = dogru
                # Bu lotu tüketen sonraki çıkışlar aynı turda lot_maliyet ile güncellenir
                satir_oz["durum"] = "duzeltildi"
                satir_oz["zaman"] = simdi.isoformat(timespec="seconds")
                rapor.append(satir_oz)
                duzeltilen_hareket += 1
                _giris_uygula(lots, m, dogru)
            elif tur in _GIRIS:
                _giris_uygula(lots, m, mevcut)
                if h.lot_id:
                    lot_maliyet[int(h.lot_id)] = mevcut
            elif tur in _CIKIS:
                # Lot bağlıysa lotun (onarılmış) maliyeti; değilse FIFO tüketimi
                if h.lot_id and int(h.lot_id) in lot_maliyet:
                    hedef = lot_maliyet[int(h.lot_id)]
                    if _q(mevcut) != _q(hedef):
                        h.birim_maliyet = hedef
                        etkilenen_kart.add(sid)
                        duzeltilen_hareket += 1
                    _cikis_uygula(lots, m)
                else:
                    _cikis_uygula(lots, m)

    return {
        "taranan_hareket": len(iade_hareketleri),
        "taranan_kart": len(stok_idler),
        "kanitlanan_kart": len(kanit_kart),
        "duzeltilen_kart": len(etkilenen_kart),
        "duzeltilen_hareket": duzeltilen_hareket,
        "cozulemeyen_kart": len(cozulemeyen),
        "etkilenen_stok_idler": sorted(etkilenen_kart),
        "satirlar": rapor,
    }
