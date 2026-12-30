"""Stok ve demirbaş raporu. Salt okuma; kart türü ve hareket yazmaz.

Demirbaş: kart türü Demirbaş, muhasebe stok/maliyet kodu 2… veya işaretli demirbaş grubu.
Ürün adına bakılmaz. Miktar hareketlerden gelir; kayıt yoksa 0 gösterilir, 1 uydurulmaz.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from database.database import get_session
from database.donen_sermaye_service import demirbas_mi
from database.models.stok import Depo, StokGrubu, StokHareketi, StokKarti, StokLotu
from database.stok_kapsam import AKTIF, kapsam_coz, kapsam_etiketi, kapsam_kosullari, kart_durumu
from database.stok_service import CIKIS_HAREKETLERI, GIRIS_HAREKETLERI
from database.turkce_normalize import turkce_normalize

SIFIR = Decimal("0")
KURUS = Decimal("0.01")


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def _q(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.0001"))


def imza() -> tuple:
    """Açık raporun yenilenmesi için salt okuma: hareket ve kart sayısı."""
    with get_session() as session:
        hareket = session.execute(
            select(func.count(StokHareketi.id), func.max(StokHareketi.id))
        ).one()
        kart = session.execute(
            select(func.count(StokKarti.id)).where(StokKarti.is_deleted.is_(False))
        ).scalar()
        return (int(hareket[0] or 0), int(hareket[1] or 0), int(kart or 0))


def rapor(
    *,
    kapsam: str = "demirbas",
    depo: str | None = None,
    durum: str | None = AKTIF,
    sifir_goster: bool = True,
    arama: str = "",
    grup_id: int | None = None,
    bakiye_tarihi: date | None = None,
) -> dict:
    """kapsam: demirbas | ticari | tumu. bakiye_tarihi yoksa tüm tarihler."""
    kapsam = (kapsam or "demirbas").strip().lower()
    if kapsam not in {"demirbas", "ticari", "tumu"}:
        raise ValueError("Kart türü Ticari Stok, Demirbaş veya Tümü olmalıdır.")
    durum = kapsam_coz(durum)
    with get_session() as session:
        gruplar = {
            int(g.id): {"ad": g.ad or "", "parent_id": g.parent_id}
            for g in session.scalars(select(StokGrubu)).all()
        }
        isaretli = _isaretli_gruplar(session)
        depolar = {int(d.id): d.ad or "" for d in session.scalars(select(Depo)).all()}
        kartlar = list(
            session.scalars(
                select(StokKarti).where(*kapsam_kosullari(durum)).order_by(StokKarti.id)
            ).all()
        )
        hareket = _hareketler(session, bakiye_tarihi)
        deger = _lot_degeri(session) if bakiye_tarihi is None else {}
        maliyet_ok = True
        try:
            from database.access import maliyet_izinli

            maliyet_ok = bool(maliyet_izinli())
        except Exception:
            maliyet_ok = False

    satirlar = []
    sayim = {"taranan": len(kartlar), "demirbas": 0, "ticari": 0}
    aranan = turkce_normalize((arama or "").strip()).split()
    for kart in kartlar:
        bilgi = {
            "ana_grup_id": kart.ana_grup_id,
            "tali_grup_id": kart.tali_grup_id,
            "alt_grup_id": kart.alt_grup_id,
            "kart_turu": kart.kart_turu,
            "muhasebe_stok_kodu": kart.muhasebe_stok_kodu,
            "muhasebe_maliyet_kodu": kart.muhasebe_maliyet_kodu,
        }
        demir = demirbas_mi(bilgi, gruplar, isaretli)
        if demir:
            sayim["demirbas"] += 1
        else:
            sayim["ticari"] += 1
        if kapsam == "demirbas" and not demir:
            continue
        if kapsam == "ticari" and demir:
            continue
        if grup_id and grup_id not in {
            kart.ana_grup_id,
            kart.tali_grup_id,
            kart.alt_grup_id,
        }:
            continue
        grup_ad = _grup_adi(kart, gruplar)
        if aranan:
            metin = turkce_normalize(" ".join(
                [kart.stok_kodu or "", kart.stok_adi or "", kart.barkod or "", grup_ad, kart.kart_turu or ""]
            ))
            if not all(a in metin for a in aranan):
                continue
        parcalar = hareket.get(int(kart.id)) or {}
        if depo:
            parcalar = {k: v for k, v in parcalar.items() if depolar.get(k) == depo}
        if not parcalar:
            parcalar = {None: {"devir": SIFIR, "giris": SIFIR, "cikis": SIFIR}}
        for depo_id, h in parcalar.items():
            devir, giris, cikis = h["devir"], h["giris"], h["cikis"]
            kalan = devir + giris - cikis
            if not sifir_goster and kalan == 0 and devir == 0 and giris == 0 and cikis == 0:
                continue
            if not sifir_goster and kalan == 0:
                continue
            tutar = None
            if maliyet_ok and bakiye_tarihi is None and depo_id is not None:
                ham = deger.get((int(kart.id), int(depo_id)))
                tutar = ham.quantize(KURUS) if ham is not None else None
            satirlar.append(
                {
                    "stok_id": int(kart.id),
                    "kod": kart.stok_kodu or "",
                    "ad": kart.stok_adi or "",
                    "kart_turu": kart.kart_turu or "",
                    "sinif": "Demirbaş" if demir else "Ticari stok",
                    "grup": grup_ad,
                    "depo": depolar.get(depo_id, "") if depo_id is not None else "",
                    "birim": kart.birim or "",
                    "devir": _q(devir),
                    "giris": _q(giris),
                    "cikis": _q(cikis),
                    "kalan": _q(kalan),
                    "durum": kart_durumu(kart),
                    "deger": tutar,
                    "pb": "TRY" if tutar is not None else "",
                    "acilis": kart.kart_acilis_tarihi.date()
                    if getattr(kart, "kart_acilis_tarihi", None)
                    else None,
                }
            )
    satirlar.sort(key=lambda r: (r["sinif"], r["kod"], r["depo"], r["stok_id"]))
    return {
        "satirlar": satirlar,
        "sayim": sayim,
        "stok_kapsami": kapsam_etiketi(durum),
        "kapsam_notu": f"{kapsam_etiketi(durum)}. " + _not(bakiye_tarihi, maliyet_ok),
        "toplam": _toplam(satirlar),
    }


def _not(tarih: date | None, maliyet_ok: bool) -> str:
    if tarih is None:
        metin = (
            "Tüm tarihler. Kalan = bütün girişler − bütün çıkışlar. "
            "Eski ve devirle gelen kayıtlar dahildir; devir sütunu bu görünümde ayrıca ayrılmaz."
        )
    else:
        metin = (
            f"Bakiye tarihi {tarih:%d.%m.%Y}: devir bu günden önceki net, "
            "giriş/çıkış bu gün, kalan gün sonu."
        )
    if not maliyet_ok:
        metin += " Maliyet görme yetkisi yok; değer boş."
    else:
        metin += " Değer, bugünkü açık FIFO katmanının kayıtlı TL tutarıdır; amortisman hesaplanmaz."
        if tarih is not None:
            metin += " Tarih seçilince geçmiş değer üretilmez."
    return metin


def _toplam(satirlar: list[dict]) -> dict:
    birim: dict[tuple[str, str], Decimal] = {}
    deger: dict[str, Decimal] = {}
    kart = {"Demirbaş": set(), "Ticari stok": set()}
    for r in satirlar:
        kart[r["sinif"]].add(r["stok_id"])
        anahtar = (r["sinif"], r["birim"] or "")
        birim[anahtar] = birim.get(anahtar, SIFIR) + r["kalan"]
        if r["deger"] is not None:
            deger[r["sinif"]] = deger.get(r["sinif"], SIFIR) + r["deger"]
    return {
        "kart": {k: len(v) for k, v in kart.items()},
        "birim": [
            {"sinif": s, "birim": b, "kalan": _q(t)} for (s, b), t in sorted(birim.items())
        ],
        "deger": {k: v.quantize(KURUS) for k, v in deger.items()},
    }


def _isaretli_gruplar(session) -> set[int]:
    from sqlalchemy import inspect

    from database.models.demirbas_grup import DemirbasStokGrubu

    if not inspect(session.connection()).has_table(DemirbasStokGrubu.__tablename__):
        return set()
    return {int(g) for g in session.scalars(select(DemirbasStokGrubu.grup_id)).all()}


def _grup_adi(kart, gruplar: dict) -> str:
    for gid in (kart.ana_grup_id, kart.tali_grup_id, kart.alt_grup_id):
        if gid is not None and int(gid) in gruplar:
            return gruplar[int(gid)]["ad"]
    return ""


def _hareketler(session, bakiye_tarihi: date | None) -> dict:
    giris = tuple(GIRIS_HAREKETLERI)
    cikis = tuple(CIKIS_HAREKETLERI)
    sorgu = select(
        StokHareketi.stok_id,
        StokHareketi.depo_id,
        StokHareketi.hareket_turu,
        StokHareketi.tarih,
        func.coalesce(func.sum(StokHareketi.miktar), 0),
    ).group_by(
        StokHareketi.stok_id,
        StokHareketi.depo_id,
        StokHareketi.hareket_turu,
        StokHareketi.tarih,
    )
    if bakiye_tarihi is not None:
        sorgu = sorgu.where(StokHareketi.tarih <= bakiye_tarihi)
    sonuc: dict[int, dict] = {}
    for sid, did, tur, tarih, miktar in session.execute(sorgu):
        m = _d(miktar)
        h = sonuc.setdefault(int(sid), {}).setdefault(
            int(did) if did is not None else None,
            {"devir": SIFIR, "giris": SIFIR, "cikis": SIFIR},
        )
        once = bakiye_tarihi is not None and tarih < bakiye_tarihi
        if tur in giris:
            if once:
                h["devir"] += m
            else:
                h["giris"] += m
        elif tur in cikis:
            if once:
                h["devir"] -= m
            else:
                h["cikis"] += m
    return sonuc


def _lot_degeri(session) -> dict[tuple[int, int], Decimal]:
    rows = session.execute(
        select(
            StokLotu.stok_id,
            StokLotu.depo_id,
            func.coalesce(func.sum(StokLotu.kalan_miktar * StokLotu.birim_maliyet), 0),
        ).group_by(StokLotu.stok_id, StokLotu.depo_id)
    )
    return {
        (int(sid), int(did)): _d(tutar)
        for sid, did, tutar in rows
        if sid is not None and did is not None
    }
