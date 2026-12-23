"""Ana panel bekleyen satış siparişi özeti.

Sipariş tutarı satış, tahsilat, cari veya muhasebeye eklenmez.
Kalan, satır bazında fatura kalanıdır: sipariş miktarı − faturalanan miktar.
İrsaliye ve ona bağlı fatura aynı miktarı iki kez düşürmez.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.fatura_genel_toplam_service import (
    ISLEM_YOK,
    islem_turunu_normalize,
    kurus,
    net_hesapla,
)
from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
from database.models.satis_siparisi import SatisSiparisi
from database.satis_siparisi_service import belge_toplamlari, decimal, satir_hesapla

IPTAL = frozenset({"İPTAL", "IPTAL"})
KURUS = Decimal("0.01")


def _q2(deger) -> Decimal:
    return Decimal(str(deger or 0)).quantize(KURUS, rounding=ROUND_HALF_UP)


def _gun(deger) -> date | None:
    if isinstance(deger, datetime):
        return deger.date()
    if isinstance(deger, date):
        return deger
    return None


def _iptal_mi(durum) -> bool:
    return (durum or "").strip().upper() in IPTAL


def _belge_gecerli(belge, rapor: date, bugun: date) -> bool:
    if belge is None or getattr(belge, "is_deleted", False):
        return False
    tarih = getattr(belge, "fatura_tarihi", None) or getattr(belge, "irsaliye_tarihi", None)
    iptal_gun = _gun(getattr(belge, "cancelled_at", None))
    if rapor >= bugun:
        return not _iptal_mi(getattr(belge, "durum", None))
    if not isinstance(tarih, date) or tarih > rapor:
        return False
    if _iptal_mi(getattr(belge, "durum", None)):
        return iptal_gun is not None and iptal_gun > rapor
    return True


def _siparis_kapsamda(siparis, rapor: date, bugun: date, sube_id: int | None) -> bool:
    if getattr(siparis, "is_deleted", False):
        return False
    if not isinstance(siparis.siparis_tarihi, date) or siparis.siparis_tarihi > rapor:
        return False
    if sube_id is not None and siparis.sube_id != int(sube_id):
        return False
    durum = (siparis.durum or "").strip().upper()
    if durum == "TASLAK":
        return False
    if _iptal_mi(durum):
        iptal_gun = _gun(siparis.cancelled_at)
        return rapor < bugun and iptal_gun is not None and iptal_gun > rapor
    return True


def _miktar_haritasi(session, satir_model, belge_model, fk, satir_ids: list[int], rapor: date, bugun: date) -> dict[int, Decimal]:
    sonuc: dict[int, Decimal] = {}
    if not satir_ids:
        return sonuc
    for i in range(0, len(satir_ids), 400):
        parca = satir_ids[i : i + 400]
        for satir, belge in session.execute(
            select(satir_model, belge_model)
            .join(belge_model, fk == belge_model.id)
            .where(satir_model.siparis_satiri_id.in_(parca))
        ).all():
            if satir.siparis_satiri_id is None or not _belge_gecerli(belge, rapor, bugun):
                continue
            sid = int(satir.siparis_satiri_id)
            sonuc[sid] = sonuc.get(sid, Decimal("0")) + decimal(satir.miktar or 0, "Miktar", Decimal("0"))
    return sonuc


def _satir_tutar(satir, miktar) -> Decimal:
    return satir_hesapla(
        miktar,
        satir.birim_satis_fiyati,
        satir.iskonto_orani,
        getattr(satir, "iskonto_orani_2", 0) or 0,
        getattr(satir, "iskonto_orani_3", 0) or 0,
        satir.kdv_orani,
        bool(getattr(satir, "fiyat_kdv_dahil", False)),
    )["toplam"]


def _belge_net(siparis, satir_genel: Decimal) -> Decimal:
    """Belge indirim/masrafı veya kayıtlı uzlaşılan toplam varsa net; yoksa satır toplamı."""
    satir = kurus(satir_genel)
    tur = islem_turunu_normalize(getattr(siparis, "genel_islem_turu", None))
    islem = kurus(getattr(siparis, "genel_islem_tutari", 0) or 0)
    baslik = kurus(getattr(siparis, "genel_toplam", 0) or 0)
    if tur != ISLEM_YOK and islem != 0:
        if baslik > 0:
            return baslik
        return kurus(net_hesapla(satir, tur, islem))
    if baslik > 0 and abs(baslik - satir) > Decimal("0.02"):
        return baslik
    return satir if satir > 0 else baslik


def bekleyen_satis_siparis_ozeti(
    rapor_tarihi: date,
    sube_id: int | None = None,
    *,
    bugun: date | None = None,
) -> dict[str, Any]:
    bugun = bugun or date.today()
    rapor = rapor_tarihi or bugun
    with get_session() as session:
        stmt = (
            select(SatisSiparisi)
            .options(selectinload(SatisSiparisi.satirlar), selectinload(SatisSiparisi.cari))
            .where(SatisSiparisi.siparis_tarihi <= rapor)
            .order_by(
                SatisSiparisi.siparis_tarihi.desc(),
                SatisSiparisi.siparis_saati.desc(),
                SatisSiparisi.id.desc(),
            )
        )
        if sube_id is not None:
            stmt = stmt.where(SatisSiparisi.sube_id == int(sube_id))
        siparisler = [s for s in session.scalars(stmt).all() if _siparis_kapsamda(s, rapor, bugun, sube_id)]
        satir_ids = [int(s.id) for sip in siparisler for s in (sip.satirlar or [])]
        gecmis = rapor < bugun
        fat_map: dict[int, Decimal] = {}
        sevk_map: dict[int, Decimal] = {}
        if gecmis and satir_ids:
            fat_map = _miktar_haritasi(
                session, SatisFaturasiSatiri, SatisFaturasi, SatisFaturasiSatiri.fatura_id, satir_ids, rapor, bugun
            )
            sevk_map = _miktar_haritasi(
                session, SatisIrsaliyesiSatiri, SatisIrsaliyesi, SatisIrsaliyesiSatiri.irsaliye_id, satir_ids, rapor, bugun
            )

        kayitlar = []
        for siparis in siparisler:
            satirlar = list(siparis.satirlar or [])
            if not satirlar:
                continue
            satir_kalan = Decimal("0")
            satir_tam = Decimal("0")
            tamam_miktar = Decimal("0")
            kalan_miktar = Decimal("0")
            sevk_var = False
            fat_var = False
            birimler = set()
            ayrinti = []
            for satir in satirlar:
                miktar = decimal(satir.miktar or 0, "Miktar", Decimal("0"))
                if gecmis:
                    fat = min(miktar, fat_map.get(int(satir.id), Decimal("0")))
                    sevk = min(miktar, sevk_map.get(int(satir.id), Decimal("0")))
                else:
                    fat = min(miktar, decimal(satir.faturalanan_miktar or 0, "Fatura", Decimal("0")))
                    sevk = min(miktar, decimal(satir.irsaliyelenen_miktar or 0, "Sevk", Decimal("0")))
                kalan = miktar - fat
                if kalan < 0:
                    kalan = Decimal("0")
                tam_tutar = _satir_tutar(satir, miktar)
                kalan_tutar_satir = _satir_tutar(satir, kalan)
                satir_tam += tam_tutar
                satir_kalan += kalan_tutar_satir
                tamam_miktar += fat
                kalan_miktar += kalan
                sevk_var = sevk_var or sevk > 0
                fat_var = fat_var or fat > 0
                birim = (satir.birim or "").strip()
                if birim:
                    birimler.add(birim)
                ayrinti.append({
                    "urun_kodu": satir.urun_kodu or "",
                    "urun_adi": satir.urun_adi or "",
                    "birim": birim,
                    "miktar": miktar,
                    "tamamlanan_miktar": fat,
                    "kalan_miktar": kalan,
                    "sevk_miktar": sevk,
                    "bekleyen_tutar": _q2(kalan_tutar_satir),
                })
            if kalan_miktar <= 0:
                continue
            siparis_toplam = _q2(_belge_net(siparis, satir_tam))
            if satir_tam > 0 and siparis_toplam != _q2(satir_tam):
                oran = siparis_toplam / satir_tam
                kalan_tutar = _q2(satir_kalan * oran)
                for satir_ozet in ayrinti:
                    satir_ozet["bekleyen_tutar"] = _q2(Decimal(str(satir_ozet["bekleyen_tutar"])) * oran)
            else:
                kalan_tutar = _q2(satir_kalan)
            if kalan_tutar <= 0:
                continue
            pb = (siparis.para_birimi or "TRY").upper()
            kur = decimal(siparis.kur or 1, "Kur", Decimal("0"))
            if pb != "TRY" and kur <= 0:
                raise ValueError(f"{siparis.siparis_no} siparişinde kayıtlı kur yok.")
            tl = kalan_tutar if pb == "TRY" else _q2(kalan_tutar * kur)
            kismen = fat_var or sevk_var
            cari = siparis.cari
            ayni_birim = len(birimler) <= 1
            kayitlar.append({
                "siparis_id": int(siparis.id),
                "siparis_no": siparis.siparis_no or "",
                "siparis_tarihi": siparis.siparis_tarihi,
                "siparis_saati": siparis.siparis_saati or "",
                "termin_tarihi": siparis.termin_tarihi,
                "musteri_kodu": (cari.cari_kodu if cari else "") or "",
                "musteri_adi": (cari.unvan if cari else "") or "",
                "para_birimi": pb,
                "kur": kur,
                "siparis_toplam": siparis_toplam,
                "tamamlanan_miktar": tamam_miktar if ayni_birim else None,
                "kalan_miktar": kalan_miktar if ayni_birim else None,
                "birim": next(iter(birimler)) if ayni_birim and birimler else "",
                "bekleyen_tutar": kalan_tutar,
                "bekleyen_tl": tl,
                "kismen": kismen,
                "durum": "Kısmen tamamlandı" if kismen else "Bekliyor",
                "sevk_fatura": (
                    ("Sevk var" if sevk_var else "Sevk yok")
                    + " · "
                    + ("Fatura kısmi" if fat_var else "Fatura yok")
                ),
                "satirlar": ayrinti,
            })

    kayitlar.sort(
        key=lambda k: (k["siparis_tarihi"] or date.min, k["siparis_saati"] or "", int(k["siparis_id"])),
        reverse=True,
    )
    toplam_tl = _q2(sum((k["bekleyen_tl"] for k in kayitlar), Decimal("0")))
    return {
        "durum": "hazir",
        "tarih": rapor,
        "sube_id": sube_id,
        "bekleyen_tutar": toplam_tl,
        "adet": len(kayitlar),
        "kismen_adet": sum(1 for k in kayitlar if k["kismen"]),
        "kayitlar": kayitlar,
    }


def _belge_imza(session, model) -> tuple:
    from sqlalchemy import case

    adet, son, iptal, guncel = session.execute(
        select(
            func.count(model.id),
            func.coalesce(func.max(model.id), 0),
            func.coalesce(func.sum(case((model.durum == "İPTAL", 1), else_=0)), 0),
            func.coalesce(func.max(model.updated_at), datetime.min),
        )
    ).one()
    return (int(adet or 0), int(son or 0), int(iptal or 0), str(guncel or ""))


def siparis_degisim_imzasi() -> tuple:
    """Sipariş, irsaliye ve satış faturası değişince giriş özeti yenilensin."""
    with get_session() as session:
        return (
            _belge_imza(session, SatisSiparisi),
            _belge_imza(session, SatisIrsaliyesi),
            _belge_imza(session, SatisFaturasi),
        )
