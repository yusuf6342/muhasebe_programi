"""Satış faturasına uygulanan tahsilat makbuzları — masaüstü ve mobil için ortak salt okunur liste.

Paylar kayıtlı kapatma tahsislerinden ve kalıcı fatura-makbuz bağından okunur.
Açıklama veya tutar benzerliğiyle eşleştirme yapılmaz.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

SIFIR = Decimal("0")


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def _yontem(m) -> str:
    adlar = []
    for x in m.satirlar:
        n = (x.odeme_sekli or "").casefold()
        if any(a in n for a in ("havale", "eft", "fast")):
            ad = "Havale"
        elif "kart" in n or "pos" in n:
            ad = "POS"
        elif "nak" in n or "kasa" in n:
            ad = "Nakit"
        else:
            ad = x.odeme_sekli or ""
        if ad and ad not in adlar:
            adlar.append(ad)
    return " + ".join(adlar)


def _hesap(session, m) -> str:
    from database.models.finans import FinansHesabi

    adlar = []
    for hid in [x.finans_hesap_id for x in m.satirlar] or [m.finans_hesap_id]:
        h = session.get(FinansHesabi, hid) if hid else None
        if h is not None and h.hesap_adi not in adlar:
            adlar.append(h.hesap_adi)
    return ", ".join(adlar)


def oku(session, fatura) -> dict:
    from database import kayit_kaynagi
    from database.finans_service import FinansService
    from database.islem_siralama import kayitlari_sirala
    from database.models.cari import CariKapatma, SatisHareketi
    from database.models.finans import KasaMakbuzu, SatisFaturaMakbuzBagi

    hareketler = []
    if fatura.cari_id and (fatura.durum or "") not in ("İPTAL", "IPTAL"):
        hareketler = [h for h in session.scalars(select(SatisHareketi).where(
            SatisHareketi.cari_id == fatura.cari_id, SatisHareketi.belge_no == fatura.fatura_no))
            if _d(h.satis_tutari) > 0]
    paylar: dict[str, dict] = {}
    from database.acik_kalem_service import AcikKalemService

    if hareketler and AcikKalemService._tablo_var(session):
        for k in session.scalars(select(CariKapatma).where(
                CariKapatma.cari_id == fatura.cari_id,
                CariKapatma.hedef_hareket_id.in_([h.id for h in hareketler]),
                CariKapatma.iptal.is_(False)).order_by(CariKapatma.id)):
            p = paylar.setdefault(k.kaynak_belge_no, {"tutar": SIFIR, "avans": SIFIR, "tur": k.kaynak_tur,
                                                       "tarih": k.tarih})
            p["tutar"] += _d(k.tutar)
            if (k.kaynak_tur or "").upper() == "AVANS":
                p["avans"] += _d(k.tutar)

    makbuzlar: dict[int, KasaMakbuzu] = {}
    if paylar:
        for m in session.scalars(select(KasaMakbuzu).where(
                KasaMakbuzu.cari_id == fatura.cari_id, KasaMakbuzu.belge_no.in_(list(paylar)),
                KasaMakbuzu.makbuz_turu == "TAHSILAT")):
            makbuzlar[int(m.id)] = m
    baglar = {}
    if FinansService._bag_tablosu_var(session):
        for b in session.scalars(select(SatisFaturaMakbuzBagi).where(SatisFaturaMakbuzBagi.fatura_id == fatura.id)):
            m = makbuzlar.get(int(b.makbuz_id)) or session.get(KasaMakbuzu, int(b.makbuz_id))
            if m is None or m.cari_id != fatura.cari_id:
                continue
            makbuzlar[int(m.id)] = m
            baglar[int(m.id)] = _d(b.fatura_kapanan)

    kaynaklar = kayit_kaynagi.toplu(session, kayit_kaynagi.MAKBUZ, makbuzlar.values())
    liste = []
    kullanilan = set()
    for mid, m in makbuzlar.items():
        p = paylar.get(m.belge_no)
        kullanilan.add(m.belge_no)
        iptal = (m.durum or "") in ("IPTAL", "İPTAL")
        if p is not None:
            pay, avans = p["tutar"], p["avans"]
        else:
            # Onay kaldırma veya eski kayıtta bağ payı tahsissiz tutulur.
            pay, avans = baglar.get(mid, SIFIR), SIFIR
        if iptal:
            pay = avans = SIFIR
        kaynak = kaynaklar[mid]
        liste.append({
            "makbuz_id": mid, "makbuz_no": (m.makbuz_no or "").strip() or m.belge_no,
            "belge_no": m.belge_no, "tarih": m.tarih, "islem_saati": m.islem_saati,
            "yontem": _yontem(m), "hesap": _hesap(session, m),
            "tutar": _d(m.tutar), "fatura_kapanan": pay, "avans_mahsubu": avans,
            "durum": m.durum or "AÇIK", "bagli": mid in baglar,
            "kullanici": kaynak["kullanici"], "kaynak": kaynak["kaynak"], "cihaz": kaynak["cihaz"],
        })
    diger = [{"belge_no": no, "tur": p["tur"], "tutar": p["tutar"], "tarih": p["tarih"],
              "avans_mahsubu": p["avans"]} for no, p in paylar.items() if no not in kullanilan]
    liste = kayitlari_sirala(liste, tarih="tarih", kimlik="makbuz_id")
    if hareketler:
        toplam = sum((_d(h.satis_tutari) for h in hareketler), SIFIR)
        kalan = sum((max(SIFIR, _d(h.kalan_acik_tutar)) for h in hareketler), SIFIR)
        kapanan = max(SIFIR, toplam - kalan)
    else:
        toplam, kalan, kapanan = FinansService._fatura_genel_toplami(fatura), None, None
    return {
        "fatura_id": int(fatura.id), "fatura_no": fatura.fatura_no,
        "toplam": toplam, "kapanan": kapanan, "kalan": kalan,
        "makbuzlar": liste, "diger_kapamalar": diger,
        "makbuz_payi": sum((x["fatura_kapanan"] for x in liste), SIFIR),
        "avans_mahsubu": sum((p["avans"] for p in paylar.values()), SIFIR),
    }


def fatura_makbuzlari(fatura_id) -> dict:
    from database.database import get_session
    from database.models.satis_faturasi import SatisFaturasi

    with get_session() as s:
        f = s.get(SatisFaturasi, int(fatura_id))
        if f is None or getattr(f, "is_deleted", False):
            raise ValueError("Satış faturası bulunamadı.")
        return oku(s, f)
