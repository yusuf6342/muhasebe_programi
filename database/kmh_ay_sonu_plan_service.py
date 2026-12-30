"""KMH açık borç ve ay sonu planlanan ödeme — bütün ekran ve raporların ortak kaynağı.

Plan satırı mali hareket, faiz veya mahsup üretmez. Bakiye, giriş özeti ve
Finans ekranı ile aynı ``defter_isareti`` / açılış kuralını kullanır.
"""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.finans_service import FinansService
from database.models.finans import (
    MEVDUAT_KMH_ALT_TURLER,
    BankaKarti,
    FinansHareketi,
    FinansHesabi,
    mevduat_kmh_turu_mu,
)

# Birleşik mevduat/KMH hesapları. Ayrı MEVDUAT hesabı kart limiti olsa da KMH sayılmaz.
_KMH_BIRLESIK = frozenset(MEVDUAT_KMH_ALT_TURLER) - {"MEVDUAT"}
PLAN_ETIKETI = "KMH — ay sonu planlanan ödeme"
_ISTEK_ETIKET = "KMH-ISTEK:"

SIFIR = Decimal("0.00")
KURUS = Decimal("0.01")


def _d(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(KURUS, ROUND_HALF_UP)


def ay_sonu(t: date) -> date:
    return date(t.year, t.month, calendar.monthrange(t.year, t.month)[1])


def kmh_limiti_hesap(hesap, kart=None) -> Decimal:
    if kart is not None:
        return abs(_d(getattr(kart, "kmh_limiti", 0)))
    kart = getattr(hesap, "banka_karti", None)
    if kart is not None:
        return abs(_d(getattr(kart, "kmh_limiti", 0)))
    return SIFIR


def kmh_nitelikli(hesap, kart=None) -> bool:
    """KMH niteliği: alt tür KMH veya birleşik mevduat/KMH + tanımlı KMH limiti > 0.

    Yalnız ``MEVDUAT`` hesabı, aynı kartta limit olsa bile KMH kabul edilmez.
    """
    alt = (getattr(hesap, "alt_hesap_turu", None) or "").strip().upper()
    if alt == "KMH":
        return True
    if alt not in _KMH_BIRLESIK:
        return False
    return kmh_limiti_hesap(hesap, kart) > 0


def acik_kmh_borcu(bakiye) -> Decimal:
    """D(T) = max(0, -B(T)). Bakiye eksi ise kullanılan KMH."""
    b = _d(bakiye)
    return _d(-b) if b < 0 else SIFIR


def para_birimi(hesap) -> str:
    pb = (getattr(hesap, "para_birimi", None) or "TRY").strip().upper() or "TRY"
    return "TRY" if pb == "TL" else pb


def tl_mi(satir: dict) -> bool:
    """Ortak kur politikası: TL ödeme yüküne yalnız TRY KMH borcu girer; döviz ayrı gösterilir."""
    return (satir.get("para_birimi") or "TRY").upper() == "TRY"


def limit_ozeti(bakiye, limit, *, kullanilan=None) -> dict:
    """Limit, kullanılan, kalan limit ve çıkışa uygun tutar. Limit nakit varlık değildir."""
    b, lim = _d(bakiye), abs(_d(limit))
    kul = acik_kmh_borcu(b) if kullanilan is None else _d(kullanilan)
    uygun = b + lim
    return {
        "limit": lim,
        "kullanilan": kul,
        "kalan_limit": max(SIFIR, lim - kul),
        "kullanilabilir": max(SIFIR, uygun),
        "asim": -uygun if uygun < 0 else SIFIR,
    }


def kart_kmh_ozeti(kart) -> dict:
    """Banka kartındaki KMH alt hesaplarının TL defter toplamı; hesaplar birbirini kapatmaz."""
    borc = varlik = SIFIR
    adet = 0
    for h in getattr(kart, "alt_hesaplar", None) or []:
        if getattr(h, "aktif", True) is False or not kmh_nitelikli(h, kart):
            continue
        adet += 1
        b = _d(FinansService.isletme_tl_kayit_bakiyesi(h))
        borc += acik_kmh_borcu(b)
        varlik += b if b > 0 else SIFIR
    return {"hesap_adedi": adet, "borc": _d(borc), "varlik": _d(varlik)}


def plan_durumu(plan_tarihi: date, rapor: date, borc: Decimal) -> str:
    if borc <= 0:
        return "Kapalı"
    if plan_tarihi > rapor:
        return "Planlandı"
    if plan_tarihi == rapor:
        return "Bugün"
    return "Plan tarihi geçti"


def hesap_bakiyesi_tarihte(session, hesap: FinansHesabi, rapor: date) -> Decimal:
    """Rapor tarihi T sonu bakiyesi. T sonrası hareketler dahil edilmez."""
    bak = _d(hesap.acilis_bakiyesi)
    FinansService.dekont_hesap_turunu_hatirla(hesap)
    evo = FinansService.evo_yonlu_kart_hesap_idleri([int(hesap.id)], session=session)
    hid = int(hesap.id)
    for tur, tutar in session.execute(
        select(FinansHareketi.hareket_turu, FinansHareketi.tutar).where(
            FinansHareketi.hesap_id == hid,
            FinansHareketi.tarih <= rapor,
        )
    ):
        isaret = FinansService.defter_isareti(tur, hid, evo_yonlu=hid in evo)
        bak += _d(tutar) * isaret
    return _d(bak)


def son_hareket_tarihi(session, hesap_id: int, rapor: date) -> date | None:
    t = session.scalar(
        select(FinansHareketi.tarih)
        .where(FinansHareketi.hesap_id == int(hesap_id), FinansHareketi.tarih <= rapor)
        .order_by(FinansHareketi.tarih.desc(), FinansHareketi.id.desc())
        .limit(1)
    )
    return t


def _toplu_bakiyeler(session, hesaplar: dict[int, Any], rapor: date) -> dict[int, Decimal]:
    if not hesaplar:
        return {}
    for h in hesaplar.values():
        FinansService.dekont_hesap_turunu_hatirla(h)
    evo = FinansService.evo_yonlu_kart_hesap_idleri(list(hesaplar), session=session)
    bak = {hid: _d(h.acilis_bakiyesi) for hid, h in hesaplar.items()}
    for hid, tur, tutar in session.execute(
        select(FinansHareketi.hesap_id, FinansHareketi.hareket_turu, func.sum(FinansHareketi.tutar))
        .where(FinansHareketi.hesap_id.in_(list(hesaplar)), FinansHareketi.tarih <= rapor)
        .group_by(FinansHareketi.hesap_id, FinansHareketi.hareket_turu)
    ):
        hid = int(hid)
        bak[hid] += _d(tutar) * FinansService.defter_isareti(tur, hid, evo_yonlu=hid in evo)
    return {hid: _d(v) for hid, v in bak.items()}


def gercek_kapamalar(bas: date, bit: date, *, session=None) -> list[dict]:
    """[bas, bit] aralığında KMH borcunu azaltan gerçek girişler (borcu aşan kısım hariç)."""

    def _calis(s) -> list[dict]:
        sonuc = []
        for h in s.scalars(select(FinansHesabi).options(selectinload(FinansHesabi.banka_karti))).all():
            if getattr(h, "aktif", True) is False or (h.hesap_turu or "").upper() != "BANKA":
                continue
            if not kmh_nitelikli(h):
                continue
            hid = int(h.id)
            FinansService.dekont_hesap_turunu_hatirla(h)
            evo = hid in FinansService.evo_yonlu_kart_hesap_idleri([hid], session=s)
            bak = _d(h.acilis_bakiyesi)
            for m in s.scalars(
                select(FinansHareketi)
                .where(FinansHareketi.hesap_id == hid, FinansHareketi.tarih <= bit)
                .order_by(FinansHareketi.tarih, FinansHareketi.id)
            ):
                yeni = bak + _d(m.tutar) * FinansService.defter_isareti(m.hareket_turu, hid, evo_yonlu=evo)
                kapanan = acik_kmh_borcu(bak) - acik_kmh_borcu(yeni)
                if kapanan > 0 and m.tarih >= bas:
                    sonuc.append({
                        "hareket_id": int(m.id), "hesap_id": hid, "hesap_adi": h.hesap_adi,
                        "tarih": m.tarih, "belge_no": m.belge_no or "", "hareket_turu": m.hareket_turu,
                        "para_birimi": para_birimi(h), "tutar": _d(kapanan),
                    })
                bak = yeni
        return sonuc

    if session is not None:
        return _calis(session)
    with get_session() as s:
        return _calis(s)


def degisim_imzasi() -> tuple:
    """Başka terminaldeki mevduat/KMH hareketi ve limit değişikliğini algılar."""
    try:
        with get_session() as s:
            h = s.execute(
                select(
                    func.count(FinansHareketi.id),
                    func.coalesce(func.max(FinansHareketi.id), 0),
                    func.coalesce(func.sum(FinansHareketi.tutar), 0),
                    func.coalesce(func.sum(FinansHareketi.hesap_id), 0),
                    func.max(FinansHareketi.tarih),
                )
                .join(FinansHesabi, FinansHesabi.id == FinansHareketi.hesap_id)
                .where(FinansHesabi.hesap_turu == "BANKA", FinansHesabi.alt_hesap_turu.in_(sorted(_KMH_BIRLESIK)))
            ).one()
            a = s.execute(
                select(
                    func.coalesce(func.sum(FinansHesabi.acilis_bakiyesi), 0),
                    func.coalesce(func.sum(case((FinansHesabi.aktif.is_(True), FinansHesabi.id), else_=0)), 0),
                ).where(FinansHesabi.alt_hesap_turu.in_(sorted(_KMH_BIRLESIK)))
            ).one()
            lim = s.scalar(select(func.coalesce(func.sum(BankaKarti.kmh_limiti), 0)))
        return tuple(str(x) for x in (*h, *a, lim))
    except Exception:  # noqa: BLE001
        return ()


def planlari_hesapla(
    rapor: date | None = None,
    *,
    session=None,
    bakiyeler: dict[int, Decimal] | None = None,
    hesaplar: dict[int, Any] | None = None,
) -> dict:
    """Aktif KMH hesapları için ay sonu plan satırları. Yazma yok."""
    rapor = rapor or date.today()
    plan_tarihi = ay_sonu(rapor)

    def _calis(s) -> dict:
        if hesaplar is None:
            hs = {
                int(h.id): h
                for h in s.scalars(
                    select(FinansHesabi).options(selectinload(FinansHesabi.banka_karti))
                ).all()
            }
        else:
            hs = hesaplar
        kartlar = {
            int(k.id): k
            for k in s.scalars(select(BankaKarti)).all()
        }
        satirlar = []
        tutarsiz = []
        adaylar = {
            hid: h for hid, h in hs.items()
            if getattr(h, "aktif", True) is not False
            and (h.hesap_turu or "").upper() == "BANKA"
            and mevduat_kmh_turu_mu(h.alt_hesap_turu)
        }
        bak_harita = dict(bakiyeler or {})
        bak_harita.update(_toplu_bakiyeler(
            s, {hid: h for hid, h in adaylar.items() if hid not in bak_harita}, rapor))
        for hid, h in sorted(adaylar.items()):
            kart = getattr(h, "banka_karti", None) or kartlar.get(int(h.banka_karti_id or 0))
            bak = bak_harita[hid]
            nitelik = kmh_nitelikli(h, kart)
            if not nitelik:
                if _d(bak) < 0 and (
                    mevduat_kmh_turu_mu(h.alt_hesap_turu)
                    or (h.alt_hesap_turu or "").upper() in _KMH_BIRLESIK
                ):
                    tutarsiz.append({
                        "hesap_id": hid,
                        "hesap_adi": h.hesap_adi,
                        "bakiye": str(_d(bak)),
                        "neden": "Mevduat/KMH eksi; KMH limiti yok — KMH planına alınmadı",
                    })
                continue
            borc = acik_kmh_borcu(bak)
            if borc <= 0:
                continue
            pb = para_birimi(h)
            son = son_hareket_tarihi(s, hid, rapor)
            banka = (
                getattr(kart, "banka_adi", None)
                or getattr(h, "banka_adi", None)
                or ""
            )
            satirlar.append({
                "hesap_id": hid,
                "hesap_turu": (h.alt_hesap_turu or "").strip().upper(),
                "banka_karti_id": int(h.banka_karti_id) if h.banka_karti_id else None,
                "etiket": PLAN_ETIKETI,
                "hesap_adi": h.hesap_adi,
                "banka_adi": banka,
                "para_birimi": pb,
                "bakiye": _d(bak),
                "acik_borc": borc,
                "rapor_tarihi": rapor,
                "plan_tarihi": plan_tarihi,
                "kaynak_tarihi": son,
                "banka_son_odeme": None,  # kaynakta yok; plan banka vadesi değildir
                "durum": plan_durumu(plan_tarihi, rapor, borc),
                "kmh_limiti": kmh_limiti_hesap(h, kart),
                "anahtar": f"KMH:{hid}:{pb}:{rapor.year}-{rapor.month:02d}",
            })
        toplam_pb: dict[str, Decimal] = {}
        for r in satirlar:
            toplam_pb[r["para_birimi"]] = toplam_pb.get(r["para_birimi"], SIFIR) + r["acik_borc"]
        try_toplam = toplam_pb.get("TRY", SIFIR)
        return {
            "rapor_tarihi": rapor,
            "plan_tarihi": plan_tarihi,
            "satirlar": satirlar,
            "toplam_pb": {k: str(_d(v)) for k, v in toplam_pb.items()},
            "toplam_try": _d(try_toplam),
            "doviz_satirlari": [r for r in satirlar if not tl_mi(r)],
            "tutarsiz_eksi": tutarsiz,
        }

    if session is not None:
        return _calis(session)
    with get_session() as s:
        return _calis(s)


def kmh_borc_ode(
    *,
    kaynak_hesap_id: int,
    hedef_kmh_hesap_id: int,
    tarih: date,
    tutar,
    aciklama: str | None = None,
    dekont_no: str | None = None,
    istek_anahtari: str | None = None,
) -> dict:
    """KMH borcunu gerçek hareketle kapatır. Planı 'ödendi' işaretlemez."""
    from database.access import yazma_zorunlu

    yazma_zorunlu("finans_duzenleme")
    tutar = _d(tutar)
    if tutar <= 0:
        raise ValueError("Ödeme tutarı sıfırdan büyük olmalıdır.")
    if int(kaynak_hesap_id) == int(hedef_kmh_hesap_id):
        raise ValueError("Kaynak ve hedef hesap aynı olamaz.")
    with get_session() as s:
        hedef = s.get(FinansHesabi, int(hedef_kmh_hesap_id))
        kaynak = s.scalar(
            select(FinansHesabi)
            .where(FinansHesabi.id == int(kaynak_hesap_id))
            .options(selectinload(FinansHesabi.banka_karti))
        )
        if hedef is None or kaynak is None:
            raise ValueError("Hesap bulunamadı.")
        hedef = s.scalar(
            select(FinansHesabi)
            .where(FinansHesabi.id == int(hedef_kmh_hesap_id))
            .options(selectinload(FinansHesabi.banka_karti))
        )
        if not kmh_nitelikli(hedef, getattr(hedef, "banka_karti", None)):
            raise ValueError("Hedef hesap KMH niteliğinde değil.")
        once = hesap_bakiyesi_tarihte(s, hedef, tarih)
        once_borc = acik_kmh_borcu(once)
        kaynak_tur = (kaynak.hesap_turu or "").upper()

    istek = (istek_anahtari or "").strip()[:64] or None
    if istek:
        with get_session() as s:
            mevcut = s.scalar(
                select(FinansHareketi).where(
                    FinansHareketi.aciklama.contains(f"{_ISTEK_ETIKET}{istek}")
                )
            )
            if mevcut is not None:
                hedef = s.get(FinansHesabi, int(hedef_kmh_hesap_id))
                sonra = hesap_bakiyesi_tarihte(s, hedef, tarih)
                sonra_borc = acik_kmh_borcu(sonra)
                return {
                    "belge_no": mevcut.belge_no,
                    "once_bakiye": once,
                    "sonra_bakiye": sonra,
                    "once_borc": once_borc,
                    "sonra_borc": sonra_borc,
                    "kapanan_kmh": _d(max(SIFIR, once_borc - sonra_borc)),
                    "fazla_mevduat": sonra if sonra > 0 else SIFIR,
                    "yinelenen": True,
                }

    acik = aciklama or "KMH borç kapatma"
    if istek:
        acik = f"{acik} | {_ISTEK_ETIKET}{istek}"

    if kaynak_tur == "KASA":
        belge = FinansService.kasadan_bankaya_yatan(
            int(kaynak_hesap_id),
            int(hedef_kmh_hesap_id),
            tarih,
            tutar,
            aciklama=acik,
            dekont_no=dekont_no,
            istek_anahtari=istek,
        )
    elif kaynak_tur == "BANKA":
        belge = FinansService.banka_hesaplari_arasi_virman(
            int(kaynak_hesap_id),
            int(hedef_kmh_hesap_id),
            tarih,
            tutar,
            aciklama=acik,
            belge_turu="VIRMAN",
            dekont_no=dekont_no,
            istek_anahtari=istek,
        )
    else:
        raise ValueError("Kaynak yalnız kasa veya banka hesabı olabilir.")

    with get_session() as s:
        hedef = s.get(FinansHesabi, int(hedef_kmh_hesap_id))
        sonra = hesap_bakiyesi_tarihte(s, hedef, tarih)
    try:
        from database.giris_ozet_service import onbellegi_temizle

        onbellegi_temizle()
    except Exception:  # noqa: BLE001
        pass
    sonra_borc = acik_kmh_borcu(sonra)
    kapanan = _d(max(SIFIR, once_borc - sonra_borc))
    fazla = _d(max(SIFIR, tutar - kapanan)) if sonra > 0 else SIFIR
    if sonra > 0 and once_borc > 0:
        fazla = _d(sonra)
    return {
        "belge_no": belge if isinstance(belge, str) else str(belge),
        "once_bakiye": once,
        "sonra_bakiye": sonra,
        "once_borc": once_borc,
        "sonra_borc": sonra_borc,
        "kapanan_kmh": kapanan,
        "fazla_mevduat": fazla if sonra > 0 else SIFIR,
        "yinelenen": False,
    }
