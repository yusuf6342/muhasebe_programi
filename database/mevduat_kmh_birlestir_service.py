"""Aynı banka kartı + aynı PB altındaki MEVDUAT/KMH hesaplarını tek MEVDUAT_KMH hesabında birleştir.

Idempotent: tekrar çalışınca bakiye/hareket çoğalmaz. POS / KK / kredi / yatırım dokunulmaz.
Farklı PB veya farklı banka kartı birleştirilmez.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import selectinload

from database.access import yazma_zorunlu
from database.database import get_session
from database.finans_service import FinansService
from database.models.finans import (
    BankaKarti,
    FinansHareketi,
    FinansHesabi,
    KasaMakbuzSatiri,
    KasaMakbuzu,
    PosValorKaydi,
    mevduat_kmh_turu_mu,
)

SURUM = "mevduat_kmh_birlestir_v1"


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _etiket(mevcut: str | None, etiket: str) -> str:
    metin = (mevcut or "").strip()
    if etiket in metin:
        return metin
    return f"{metin}\n{etiket}".strip() if metin else etiket


def _hareket_kaynak_etiket(aciklama: str | None, eski_id: int, eski_adi: str) -> str:
    etiket = f"[KAYNAK_HESAP={int(eski_id)}:{eski_adi}]"
    metin = (aciklama or "").strip()
    if f"[KAYNAK_HESAP={int(eski_id)}" in metin:
        return metin
    return f"{metin} | {etiket}".strip(" |")


def _hesap_bakiye_har(session, hesap: FinansHesabi) -> tuple[Decimal, int]:
    hareketler = list(
        session.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == int(hesap.id))).all()
    )
    toplam = _q2(hesap.acilis_bakiyesi)
    for h in hareketler:
        toplam += _q2(h.tutar) * Decimal(str(FinansService.hareket_isareti(h.hareket_turu)))
    return _q2(toplam), len(hareketler)


def _hareketleri_tasi(session, kaynak_id: int, hedef_id: int, kaynak_adi: str) -> int:
    if int(kaynak_id) == int(hedef_id):
        return 0
    hareketler = list(
        session.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == int(kaynak_id))).all()
    )
    for har in hareketler:
        har.hesap_id = int(hedef_id)
        har.aciklama = _hareket_kaynak_etiket(har.aciklama, int(kaynak_id), kaynak_adi)
    session.flush()
    return len(hareketler)


def _bos_hesap_silinebilir_mi(session, hesap_id: int) -> bool:
    if session.scalar(
        select(FinansHareketi.id).where(FinansHareketi.hesap_id == int(hesap_id)).limit(1)
    ):
        return False
    if session.scalar(
        select(PosValorKaydi.id)
        .where(
            or_(
                PosValorKaydi.pos_hesap_id == int(hesap_id),
                PosValorKaydi.kmh_hesap_id == int(hesap_id),
                PosValorKaydi.hedef_hesap_id == int(hesap_id),
            )
        )
        .limit(1)
    ):
        return False
    if session.scalar(
        select(KasaMakbuzSatiri.id).where(KasaMakbuzSatiri.finans_hesap_id == int(hesap_id)).limit(1)
    ):
        return False
    if session.scalar(
        select(KasaMakbuzu.id).where(KasaMakbuzu.finans_hesap_id == int(hesap_id)).limit(1)
    ):
        return False
    return True


def _pb(hesap: FinansHesabi) -> str:
    pb = (getattr(hesap, "para_birimi", None) or "TRY").strip().upper()
    if pb in {"TL", "YTL"}:
        return "TRY"
    return pb if pb else "TRY"


def _survivor_sec(session, adaylar: list[FinansHesabi]) -> tuple[FinansHesabi, list[FinansHesabi]]:
    skorlu = []
    for h in adaylar:
        bak, n = _hesap_bakiye_har(session, h)
        tur = (h.alt_hesap_turu or "").upper()
        # Zaten birleşik olanı tercih et
        birlesik = 1 if tur in ("MEVDUAT_KMH", "KMH/MEVDUAT", "KMH_MEVDUAT", "KMH-MEVDUAT") else 0
        skorlu.append((birlesik, abs(bak), n, int(h.id), h))
    skorlu.sort(reverse=True)
    survivor = skorlu[0][4]
    diger = [h for *_rest, h in skorlu[1:]]
    return survivor, diger


def mevduat_kmh_birlestir_uygula(*, dry_run: bool = False) -> dict[str, Any]:
    """Tüm banka kartlarında aynı PB MEVDUAT/KMH çiftlerini birleştir."""
    yazma_zorunlu("finans_duzenleme")
    rapor: dict[str, Any] = {
        "surum": SURUM,
        "dry_run": dry_run,
        "birlesen": [],
        "tekil_guncellenen": [],
        "silinen_veya_pasif": [],
        "atlanan": [],
    }
    with get_session() as session:
        kartlar = list(
            session.scalars(
                select(BankaKarti)
                .options(selectinload(BankaKarti.alt_hesaplar))
                .order_by(BankaKarti.id)
            ).all()
        )
        for kart in kartlar:
            # Yalnız aktif Mevduat/KMH — pasif KK/kredi kabuk çiftlerine dokunma
            adaylar = [
                h
                for h in (kart.alt_hesaplar or [])
                if mevduat_kmh_turu_mu(h.alt_hesap_turu) and bool(h.aktif)
            ]
            if not adaylar:
                continue

            # PB grupları — farklı döviz hesapları ayrı kalır
            gruplar: dict[str, list[FinansHesabi]] = {}
            for h in adaylar:
                gruplar.setdefault(_pb(h), []).append(h)

            for pb, grup in gruplar.items():
                if len(grup) == 1:
                    h = grup[0]
                    if (h.alt_hesap_turu or "").upper() != "MEVDUAT_KMH":
                        if not dry_run:
                            h.alt_hesap_turu = "MEVDUAT_KMH"
                            h.aciklama = _etiket(h.aciklama, f"[{SURUM}:TEKIL→MEVDUAT_KMH]")
                        rapor["tekil_guncellenen"].append(
                            {
                                "kart_id": int(kart.id),
                                "banka": kart.banka_adi,
                                "hesap_id": int(h.id),
                                "pb": pb,
                                "eski_tur": h.alt_hesap_turu,
                            }
                        )
                    continue

                survivor, diger = _survivor_sec(session, grup)
                once_bak, once_har = _hesap_bakiye_har(session, survivor)
                kaynaklar = []
                tasinan = 0
                for src in diger:
                    bak, n = _hesap_bakiye_har(session, src)
                    adi = (src.hesap_adi or "").strip()
                    if dry_run:
                        har_n = n
                    else:
                        har_n = _hareketleri_tasi(session, int(src.id), int(survivor.id), adi)
                        survivor.acilis_bakiyesi = _q2(survivor.acilis_bakiyesi) + _q2(
                            src.acilis_bakiyesi
                        )
                        src_tl = getattr(src, "acilis_tl_karsiligi", None)
                        if src_tl is not None:
                            hedef_tl = getattr(survivor, "acilis_tl_karsiligi", None)
                            if hedef_tl is None:
                                survivor.acilis_tl_karsiligi = _q2(src_tl)
                            else:
                                survivor.acilis_tl_karsiligi = _q2(hedef_tl) + _q2(src_tl)
                        src.acilis_bakiyesi = Decimal("0")
                        if hasattr(src, "acilis_tl_karsiligi"):
                            src.acilis_tl_karsiligi = Decimal("0")
                        session.execute(
                            update(PosValorKaydi)
                            .where(PosValorKaydi.kmh_hesap_id == int(src.id))
                            .values(kmh_hesap_id=int(survivor.id))
                        )
                        session.execute(
                            update(PosValorKaydi)
                            .where(PosValorKaydi.hedef_hesap_id == int(src.id))
                            .values(hedef_hesap_id=int(survivor.id))
                        )
                        session.execute(
                            update(KasaMakbuzSatiri)
                            .where(KasaMakbuzSatiri.finans_hesap_id == int(src.id))
                            .values(finans_hesap_id=int(survivor.id))
                        )
                        session.flush()
                        if _bos_hesap_silinebilir_mi(session, int(src.id)):
                            session.delete(src)
                            rapor["silinen_veya_pasif"].append(
                                {
                                    "id": int(src.id),
                                    "adi": adi,
                                    "kart": kart.banka_adi,
                                    "islem": "silindi",
                                }
                            )
                        else:
                            src.aktif = False
                            src.aciklama = _etiket(
                                src.aciklama, f"[{SURUM}:BIRLESTI→{survivor.id}]"
                            )
                            rapor["silinen_veya_pasif"].append(
                                {
                                    "id": int(src.id),
                                    "adi": adi,
                                    "kart": kart.banka_adi,
                                    "islem": "pasif",
                                }
                            )
                    tasinan += har_n
                    kaynaklar.append(
                        {
                            "id": int(src.id),
                            "adi": adi,
                            "tur": src.alt_hesap_turu,
                            "pb": pb,
                            "bak": str(bak),
                            "har": n,
                            "tasinan": har_n,
                        }
                    )

                if not dry_run:
                    banka_kisa = (kart.banka_adi or f"Banka{kart.id}").strip()
                    pb_etiket = "TL" if pb == "TRY" else pb
                    yeni_ad = f"{banka_kisa} — Mevduat/KMH"
                    if pb != "TRY":
                        yeni_ad = f"{banka_kisa} {pb_etiket} — Mevduat/KMH"
                    cakisma = session.scalar(
                        select(FinansHesabi).where(
                            FinansHesabi.hesap_adi == yeni_ad,
                            FinansHesabi.id != int(survivor.id),
                        )
                    )
                    if cakisma is None:
                        survivor.hesap_adi = yeni_ad
                    survivor.alt_hesap_turu = "MEVDUAT_KMH"
                    survivor.aciklama = _etiket(
                        survivor.aciklama, f"[{SURUM}:MEVDUAT_KMH_HEDEF]"
                    )
                    survivor.aktif = True
                    # POS hedefi birleşik hesaba
                    if getattr(kart, "pos_aktarim_hesap_id", None) in {
                        int(s.id) for s in diger
                    } or getattr(kart, "pos_aktarim_hesap_id", None) is None:
                        kart.pos_aktarim_hesap_id = int(survivor.id)
                    kart.pos_hedef_hesap_turu = "MEVDUAT_KMH"
                    session.flush()

                sonra_bak, sonra_har = _hesap_bakiye_har(session, survivor)
                rapor["birlesen"].append(
                    {
                        "kart_id": int(kart.id),
                        "banka": kart.banka_adi,
                        "pb": pb,
                        "survivor_id": int(survivor.id),
                        "survivor_adi": survivor.hesap_adi,
                        "kaynaklar": kaynaklar,
                        "tasinan_hareket": tasinan,
                        "once_bak": str(once_bak),
                        "sonra_bak": str(sonra_bak),
                        "once_har": once_har,
                        "sonra_har": sonra_har,
                    }
                )

        if dry_run:
            session.rollback()
        else:
            session.flush()

    return rapor
