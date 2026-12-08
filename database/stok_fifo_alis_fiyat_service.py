"""Stok kartı ALIŞ FİYATI = açık FIFO katmanlarının ağırlıklı birim maliyeti.

Katman tüketim sırasını değiştirmez. Yeni stok/fatura/kasa hareketi yazmaz.
Kart açılışı bu servisi çağırmaz; fiyat yalnız açık uygulama ile kalıcı olur.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.stok import StokFiyatGecmisi, StokFiyati, StokHareketi, StokKarti, StokLotu
from database.stok_service import GIRIS_HAREKETLERI

FIYAT_ADI = "ALIŞ FİYATI"
_Q = Decimal("0.0001")
_SIFIR = Decimal("0")


def _d(v) -> Decimal:
    if v is None:
        return _SIFIR
    return Decimal(str(v))


def _q(v: Decimal) -> Decimal:
    return _d(v).quantize(_Q, rounding=ROUND_HALF_UP)


def agirlikli_birim(katmanlar: list[dict]) -> dict[str, Any]:
    """Açık katmanlardan kart fiyatı. Eksik maliyet bilinen tutara bölünmez."""
    if not katmanlar:
        return {"durum": "stok_yok", "fiyat": None, "yontem": ""}
    bilinmeyen = [k for k in katmanlar if not k.get("maliyet_biliniyor")]
    if bilinmeyen:
        return {
            "durum": "eksik_kaynak",
            "fiyat": None,
            "yontem": "",
            "eksik": len(bilinmeyen),
        }
    miktar = sum((_d(k["miktar"]) for k in katmanlar), _SIFIR)
    if miktar <= 0:
        return {"durum": "stok_yok", "fiyat": None, "yontem": ""}
    tutar = sum((_d(k["miktar"]) * _d(k["birim_maliyet"]) for k in katmanlar), _SIFIR)
    sifir_belgeli = all(_d(k["birim_maliyet"]) == 0 for k in katmanlar)
    return {
        "durum": "belgeli_sifir" if sifir_belgeli else "fifo_agirlikli",
        "fiyat": _q(tutar / miktar),
        "yontem": "belgeli_sifir" if sifir_belgeli else "fifo_kalan_agirlikli",
        "miktar": miktar,
        "tutar": tutar,
        "katman": len(katmanlar),
    }


def son_giris_fiyati(giris: dict | None) -> dict[str, Any]:
    """Stok yokken son geçerli giriş maliyeti. Satış fiyatı kabul edilmez."""
    if not giris or not giris.get("maliyet_biliniyor"):
        return {"durum": "eksik_kaynak", "fiyat": None, "yontem": ""}
    return {
        "durum": "son_giris",
        "fiyat": _q(giris["birim_maliyet"]),
        "yontem": "son_gecerli_giris_maliyeti",
        "belge_no": giris.get("belge_no") or "",
        "tarih": giris.get("tarih"),
    }


def fifo_alis_fiyatlarini_uygula(session: Session) -> list[dict[str, Any]]:
    """Silinmemiş bütün kartlar. Aynı fiyat yeniden yazılmaz. Tek transaction."""
    kartlar = list(
        session.scalars(
            select(StokKarti).where(StokKarti.is_deleted.is_(False)).order_by(StokKarti.id)
        ).all()
    )
    fiyatlar = {
        int(f.stok_id): f
        for f in session.scalars(select(StokFiyati).where(StokFiyati.fiyat_adi == FIYAT_ADI)).all()
    }
    lotlar = list(
        session.scalars(
            select(StokLotu).where(
                StokLotu.kalan_miktar > 0,
                StokLotu.sahip_turu == "BIZE",
            )
        ).all()
    )
    lot_giris = {}
    if lotlar:
        hareketler = session.execute(
            select(
                StokHareketi.lot_id,
                StokHareketi.belge_no,
                StokHareketi.tarih,
                StokHareketi.birim_maliyet,
                StokHareketi.id,
            )
            .where(
                StokHareketi.lot_id.in_([int(l.id) for l in lotlar]),
                StokHareketi.hareket_turu.in_(GIRIS_HAREKETLERI),
            )
            .order_by(StokHareketi.tarih.asc(), StokHareketi.id.asc())
        ).all()
        for lot_id, belge, tarih, maliyet, _hid in hareketler:
            lot_giris.setdefault(int(lot_id), (belge, tarih, _d(maliyet)))

    sifir_belgeler = {
        (int(l.stok_id), (lot_giris.get(int(l.id)) or ("", None, _SIFIR))[0])
        for l in lotlar
        if _d(l.birim_maliyet) == 0 and lot_giris.get(int(l.id))
    }
    belge_net = _belge_netleri(session, sifir_belgeler)

    katman_haritasi: dict[int, list[dict]] = {}
    for lot in lotlar:
        gid = lot_giris.get(int(lot.id))
        belge = (gid[0] if gid else "") or ""
        maliyet = _d(lot.birim_maliyet)
        biliniyor = maliyet > 0
        if not biliniyor:
            anahtar = (int(lot.stok_id), belge)
            if belge and anahtar in belge_net:
                maliyet = belge_net[anahtar]
                biliniyor = True
        katman_haritasi.setdefault(int(lot.stok_id), []).append(
            {
                "miktar": _d(lot.kalan_miktar),
                "birim_maliyet": maliyet,
                "maliyet_biliniyor": biliniyor,
                "belge_no": belge,
            }
        )

    son_giris = _son_girisler(session, [int(k.id) for k in kartlar if int(k.id) not in katman_haritasi])
    simdi = datetime.now()
    rapor: list[dict[str, Any]] = []
    for kart in kartlar:
        kid = int(kart.id)
        mevcut = fiyatlar.get(kid)
        eski = _d(mevcut.tutar) if mevcut is not None else None
        katmanlar = katman_haritasi.get(kid) or []
        if katmanlar:
            hesap = agirlikli_birim(katmanlar)
        else:
            hesap = son_giris_fiyati(son_giris.get(kid))
        fiyat = hesap.get("fiyat")
        satir = {
            "stok_id": kid,
            "stok_kodu": kart.stok_kodu,
            "stok_adi": kart.stok_adi,
            "aktif": bool(kart.aktif),
            "birim": kart.birim or "Adet",
            "eski": eski,
            "yeni": fiyat,
            "yontem": hesap.get("yontem") or "",
            "durum": hesap.get("durum"),
            "belge_no": hesap.get("belge_no") or "",
            "tarih": hesap.get("tarih"),
            "katman": hesap.get("katman") or (1 if hesap.get("durum") == "son_giris" else 0),
            "miktar": hesap.get("miktar"),
            "tutar": hesap.get("tutar"),
        }
        if fiyat is None:
            rapor.append(satir)
            continue
        if mevcut is not None and eski is not None and _q(eski) == fiyat:
            satir["durum"] = "ayni"
            rapor.append(satir)
            continue
        if mevcut is None:
            mevcut = StokFiyati(
                stok_id=kid,
                fiyat_adi=FIYAT_ADI,
                tutar=fiyat,
                para_birimi="TL",
                kdv_durumu="HARIC",
            )
            session.add(mevcut)
            fiyatlar[kid] = mevcut
        else:
            mevcut.tutar = fiyat
        aciklama = hesap.get("yontem") or ""
        if hesap.get("belge_no"):
            tarih = hesap.get("tarih")
            aciklama = f"{aciklama} · {hesap.get('belge_no')}"
            if tarih:
                aciklama = f"{aciklama} · {tarih:%d.%m.%Y}"
        session.add(
            StokFiyatGecmisi(
                stok_id=kid,
                fiyat_adi=FIYAT_ADI,
                eski_tutar=eski,
                yeni_tutar=fiyat,
                degisim_tarihi=simdi,
                para_birimi="TL",
                birim=(kart.birim or "Adet")[:30],
                kaynak_fatura_no=(hesap.get("belge_no") or "")[:50] or None,
                aciklama=aciklama[:300],
            )
        )
        satir["durum"] = "guncellendi" if hesap.get("durum") != "belgeli_sifir" else "belgeli_sifir"
        if hesap.get("durum") == "belgeli_sifir":
            satir["durum"] = "belgeli_sifir"
        rapor.append(satir)
    return rapor


def _belge_netleri(session: Session, anahtarlar: set[tuple[int, str]]) -> dict[tuple[int, str], Decimal]:
    """Sıfır maliyetli katman için yalnız aynı stok + belge no alış satırı."""
    if not anahtarlar:
        return {}
    from database.alis_stok_fiyat_service import satir_net_birim_ana
    from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri

    belgeler = {b for _s, b in anahtarlar if b}
    if not belgeler:
        return {}
    satirlar = session.execute(
        select(AlisFaturasi, AlisFaturasiSatiri)
        .join(AlisFaturasiSatiri, AlisFaturasiSatiri.fatura_id == AlisFaturasi.id)
        .where(AlisFaturasi.fatura_no.in_(list(belgeler)))
    ).all()
    kod_id = {
        (k.stok_kodu or "").strip(): int(k.id)
        for k in session.scalars(select(StokKarti).where(StokKarti.is_deleted.is_(False))).all()
    }
    sonuc: dict[tuple[int, str], Decimal] = {}
    for fatura, satir in satirlar:
        kod = (satir.urun_kodu or "").strip()
        sid = kod_id.get(kod)
        if sid is None:
            continue
        anahtar = (sid, fatura.fatura_no or "")
        if anahtar not in anahtarlar or anahtar in sonuc:
            continue
        net = satir_net_birim_ana(satir, fatura, kdv_dahil=False)
        if net is None:
            continue
        sonuc[anahtar] = _d(net)
    return sonuc


def _son_girisler(session: Session, stok_idler: list[int]) -> dict[int, dict]:
    if not stok_idler:
        return {}
    hareketler = session.execute(
        select(
            StokHareketi.stok_id,
            StokHareketi.belge_no,
            StokHareketi.tarih,
            StokHareketi.birim_maliyet,
            StokHareketi.id,
        )
        .where(
            StokHareketi.stok_id.in_(stok_idler),
            StokHareketi.hareket_turu.in_(GIRIS_HAREKETLERI),
            StokHareketi.miktar > 0,
        )
        .order_by(StokHareketi.tarih.desc(), StokHareketi.id.desc())
    ).all()
    sonuc: dict[int, dict] = {}
    bekleyen_sifir: dict[int, tuple] = {}
    for sid, belge, tarih, maliyet, _hid in hareketler:
        sid = int(sid)
        if sid in sonuc:
            continue
        if _d(maliyet) > 0:
            sonuc[sid] = {
                "birim_maliyet": _d(maliyet),
                "maliyet_biliniyor": True,
                "belge_no": belge or "",
                "tarih": tarih,
            }
        elif sid not in bekleyen_sifir:
            bekleyen_sifir[sid] = (belge or "", tarih)
    if bekleyen_sifir:
        netler = _belge_netleri(
            session, {(sid, belge) for sid, (belge, _t) in bekleyen_sifir.items() if belge}
        )
        for sid, (belge, tarih) in bekleyen_sifir.items():
            if sid in sonuc:
                continue
            if (sid, belge) in netler:
                sonuc[sid] = {
                    "birim_maliyet": netler[(sid, belge)],
                    "maliyet_biliniyor": True,
                    "belge_no": belge,
                    "tarih": tarih,
                }
    return sonuc
