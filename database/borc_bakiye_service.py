"""Ortak borç bakiyeleri — Bankalar listesi, giriş paneli ve aynı kavramı kullanan özetler.

Aynı kavram aynı kaynaktan okunur:
- Kredi kartı borcu = ekstre/dönem kalanı (``donem_borclari``), ledger neti değil.
- Kredi kalan anapara = ``BankaKrediService._kalan_anapara`` (ana para − T itibarıyla ödemeler).
  Açık taksit planı satır toplamı, plan ana paradan sapmışsa tek başına kullanılmaz.

Kapsamı farklı metrikler (ledger işletme bakiyesi, vadesi gelmiş faiz tahakkuku,
gelecek taksit brütü) buradaki «kalan anapara» / «kart dönemi borcu» ile
zorla eşitlenmez; ayrı bileşen olarak üretilir.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.models.finans import BankaKredisi, KrediKartiTanimi

SIFIR = Decimal("0.00")
KURUS = Decimal("0.01")


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(KURUS, rounding=ROUND_HALF_UP)


def kredi_kalan_anapara(session, kredi, tarih: date | None = None) -> Decimal:
    """Tek kredinin T itibarıyla kalan anaparası — giriş paneli ile aynı formül."""
    from database.banka_kredi_service import BankaKrediService

    return _q2(BankaKrediService._kalan_anapara(session, kredi, tarih))


def kredi_vadesi_gelmis_tahakkuk(session, kredi, tarih: date) -> Decimal:
    """Vadesi T ve öncesi açık taksitlerde anapara dışı kalan (faiz/masraf/vergi)."""
    from database.banka_kredi_service import BankaKrediService

    tahakkuk = SIFIR
    for t in kredi.taksitler or []:
        kalan = _q2(BankaKrediService.taksit_kalan_asof(session, t, tarih))
        if kalan <= 0:
            continue
        bil = BankaKrediService.taksit_bilesenleri(t)
        odenen_ana = _q2(BankaKrediService._taksit_anapara_odenen_asof(session, t, tarih))
        ana_kalan = max(SIFIR, _q2(bil.get("anapara")) - odenen_ana)
        vade = t.vade_tarihi
        if vade is not None and vade <= tarih:
            tahakkuk += max(SIFIR, kalan - ana_kalan)
    return _q2(tahakkuk)


def kredi_kalan_anapara_banka_haritasi(
    tarih: date | None = None,
    *,
    session=None,
    yalniz_kullandirildi: bool = True,
    banka_karti_id: int | None = None,
) -> tuple[dict[int, Decimal], set[int]]:
    """``(banka_id → pozitif kalan anapara, kredi kaydı olan banka id seti)``.

    Varsayılan: yalnız ``KULLANDIRILDI`` (giriş paneli kapsamı).
    Plan satır toplamı ana paradan büyük olsa bile ana para − ödemeler esas alınır.
    """

    def _hesapla(s) -> tuple[dict[int, Decimal], set[int]]:
        q = select(BankaKredisi).options(selectinload(BankaKredisi.taksitler))
        if yalniz_kullandirildi:
            q = q.where(BankaKredisi.durum == "KULLANDIRILDI")
        if banka_karti_id is not None:
            q = q.where(BankaKredisi.banka_karti_id == int(banka_karti_id))
        krediler = list(s.scalars(q).all())
        # kredi_olan: bankada tanım var mı (ledger yedeği için tüm kayıtlar)
        tum_q = select(BankaKredisi.banka_karti_id)
        if banka_karti_id is not None:
            tum_q = tum_q.where(BankaKredisi.banka_karti_id == int(banka_karti_id))
        tum = list(s.scalars(tum_q).all())
        kredi_olan = {int(bid) for bid in tum if bid is not None}
        harita: dict[int, Decimal] = {}
        for k in krediler:
            bid = int(k.banka_karti_id)
            kredi_olan.add(bid)
            kalan = kredi_kalan_anapara(s, k, tarih)
            if kalan <= 0:
                continue
            harita[bid] = harita.get(bid, SIFIR) + kalan
        for bid in list(harita):
            harita[bid] = _q2(harita[bid])
        return harita, kredi_olan

    if session is not None:
        return _hesapla(session)
    with get_session() as s:
        return _hesapla(s)


def kart_donem_borclari(
    tarih: date | None = None,
    *,
    session=None,
) -> dict[int, dict[str, Any]]:
    """Kart id → dönem kalan borcu ve banka bağları (ledger neti değil)."""
    from database.kredi_karti_ekstre_service import KrediKartiEkstreService

    def _hesapla(s) -> dict[int, dict[str, Any]]:
        donem = KrediKartiEkstreService.donem_borclari(s, tarih=tarih)
        sonuc: dict[int, dict[str, Any]] = {}
        for kid, kv in donem.items():
            kart = kv["kart"]
            kalan = _q2(
                sum((_q2(g.get("kalan")) for g in (kv.get("donemler") or {}).values()), SIFIR)
                + _q2(kv.get("belirsiz"))
            )
            pb = (getattr(kart, "para_birimi", None) or "TRY").upper()
            if pb not in ("TRY", "TL"):
                # Giriş paneli kuru olmayan döviz kartını TL borca katmaz.
                kalan = SIFIR
            sonuc[int(kid)] = {
                "kart_id": int(kid),
                "banka_karti_id": int(kart.banka_karti_id) if kart.banka_karti_id else None,
                "bagli_hesap_id": int(kart.bagli_hesap_id) if kart.bagli_hesap_id else None,
                "kart_adi": kart.kart_adi or "",
                "kalan": kalan,
                "para_birimi": pb,
            }
        return sonuc

    if session is not None:
        return _hesapla(session)
    with get_session() as s:
        return _hesapla(s)


def banka_kart_donem_borcu(
    banka_karti_id: int,
    tarih: date | None = None,
    *,
    session=None,
) -> Decimal:
    """Tek bankanın kart dönemi borcu (pozitif). Formül tüm banka haritasıyla aynıdır."""
    from database.kredi_karti_ekstre_service import KrediKartiEkstreService

    def _hesapla(s) -> Decimal:
        kart_ids = [
            int(kid)
            for kid in s.scalars(
                select(KrediKartiTanimi.id).where(
                    KrediKartiTanimi.banka_karti_id == int(banka_karti_id)
                )
            ).all()
        ]
        if not kart_ids:
            return SIFIR
        donem = KrediKartiEkstreService.donem_borclari(
            s, tarih=tarih, kart_ids=kart_ids, sema_hazirla=False
        )
        toplam = SIFIR
        for kv in donem.values():
            kart = kv["kart"]
            kalan = _q2(
                sum((_q2(g.get("kalan")) for g in (kv.get("donemler") or {}).values()), SIFIR)
                + _q2(kv.get("belirsiz"))
            )
            pb = (getattr(kart, "para_birimi", None) or "TRY").upper()
            if pb not in ("TRY", "TL"):
                continue
            if kalan > 0:
                toplam += kalan
        return _q2(toplam)

    if session is not None:
        return _hesapla(session)
    KrediKartiEkstreService.schema_hazirla()
    with get_session() as s:
        return _hesapla(s)


def kart_donem_borc_banka_haritasi(
    tarih: date | None = None,
    *,
    session=None,
) -> dict[int, Decimal]:
    """``banka_id → pozitif kart dönemi borcu`` (kartlar arası fazla ödeme netlenmez)."""
    harita: dict[int, Decimal] = {}
    for sat in kart_donem_borclari(tarih, session=session).values():
        bid = sat.get("banka_karti_id")
        if bid is None:
            continue
        kalan = _q2(sat.get("kalan"))
        if kalan <= 0:
            continue
        harita[int(bid)] = harita.get(int(bid), SIFIR) + kalan
    for bid in list(harita):
        harita[bid] = _q2(harita[bid])
    return harita


def banka_kart_borc_gosterim(
    banka_karti_id: int,
    *,
    kart_harita: dict[int, Decimal] | None = None,
    tarih: date | None = None,
) -> Decimal:
    """Bankalar Kredi Kartı kolonu: dönem borcu (negatif). Kart yoksa 0."""
    if kart_harita is None:
        kart_harita = kart_donem_borc_banka_haritasi(tarih)
    kalan = _q2(kart_harita.get(int(banka_karti_id), SIFIR))
    if kalan <= 0:
        return SIFIR
    return _q2(-kalan)


def plan_ana_para_sapmasi(session, kredi) -> dict[str, Any]:
    """Plan anapara toplamı ile kredi.ana_para farkı (tanı; yazmaz)."""
    ana = _q2(getattr(kredi, "ana_para", 0))
    plan = _q2(sum((_q2(t.anapara) for t in (kredi.taksitler or [])), SIFIR))
    return {
        "belge_no": getattr(kredi, "belge_no", None),
        "kredi_id": int(kredi.id) if getattr(kredi, "id", None) else None,
        "ana_para": ana,
        "plan_anapara_toplam": plan,
        "fark": _q2(plan - ana),
        "taksit_sayisi": int(getattr(kredi, "taksit_sayisi", 0) or 0),
        "plan_satir": len(kredi.taksitler or []),
    }
