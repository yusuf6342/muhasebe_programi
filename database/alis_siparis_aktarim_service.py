"""Alış siparişi → alış irsaliyesi / alış faturası aktarımı ve miktar takibi.

Kalıcı bağlantılar satır kimlikleridir:
- AlisIrsaliyesiSatiri.siparis_satiri_id
- AlisFaturasiSatiri.siparis_satiri_id / irsaliye_satiri_id

Sayaçlar:
- irsaliyelenen_miktar: geçerli irsaliyelerle teslim alınan miktar.
- faturalanan_miktar: geçerli faturaların (onaylı + kayıtlı onaysız) ayırdığı miktar.

Kaydedilmemiş taslak hiçbir sayacı değiştirmez. Kayıtlı onaysız fatura miktarı ayırır;
onaylı fatura faturalanmış sayılır. İptal ve silme ayrılan miktarı serbest bırakır.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import or_, select, text
from sqlalchemy.orm import selectinload

from database.database import company_db, get_session
from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
from database.models.alis_siparisi import AlisAktarimIstegi, AlisSiparisi, AlisSiparisiSatiri

SIFIR = Decimal("0")
HASSASIYET = Decimal("0.0001")
IPTAL = ("İPTAL", "IPTAL")
IRSALIYE_ACIK = ("AÇIK", "KISMİ FATURALANDI")
YOL_IRSALIYE = "irsaliye"
YOL_DOGRUDAN = "dogrudan"
_HAZIR: set = set()


def _d(v) -> Decimal:
    if v in (None, ""):
        return SIFIR
    return v if isinstance(v, Decimal) else Decimal(str(v).replace(",", "."))


def miktar_metni(v) -> str:
    d = _d(v)
    return f"{d:.0f}" if d == d.to_integral_value() else f"{d.normalize():f}".replace(".", ",")


def _parcalar(idler: Iterable[int], n: int = 500):
    liste = sorted({int(i) for i in idler if i})
    for i in range(0, len(liste), n):
        yield liste[i:i + n]


# ------------------------------------------------------------------ şema / kilit
def sema_hazirla() -> None:
    from database.database import alis_irsaliye_schemasini_guncelle
    from database.modul_sema import surum_uygula

    eng = company_db.engine
    if eng is None:
        return
    anahtar = (id(eng), str(eng.url))
    if anahtar in _HAZIR:
        return
    alis_irsaliye_schemasini_guncelle(eng)
    surum_uygula(eng, "alis_siparis_aktarim", 1,
                 lambda e: AlisAktarimIstegi.__table__.create(e, checkfirst=True))
    AlisAktarimIstegi.__table__.create(eng, checkfirst=True)
    _HAZIR.add(anahtar)


def _kilitle_idler(session, model, idler) -> None:
    idler = sorted({int(i) for i in idler if i})
    if not idler:
        return
    if session.get_bind().dialect.name == "postgresql":
        session.execute(select(model.id).where(model.id.in_(idler)).order_by(model.id).with_for_update()).all()
        for i in idler:
            nesne = session.identity_map.get(session.identity_key(model, i))
            if nesne is not None:
                session.refresh(nesne)


def kaynaklari_kilitle(session, siparis_satirlari=(), irsaliye_satirlari=(), siparisler=(), irsaliyeler=()) -> None:
    """Aynı sipariş/irsaliye zincirini işleyen terminalleri sabit sırayla sıraya sokar."""
    ss = {int(i) for i in siparis_satirlari if i}
    iss = {int(i) for i in irsaliye_satirlari if i}
    sip = {int(i) for i in siparisler if i}
    irs = {int(i) for i in irsaliyeler if i}
    if not (ss or iss or sip or irs):
        return
    session.flush()
    if session.get_bind().dialect.name == "sqlite":
        # SQLite'ta yazma kilidini okumadan önce al.
        session.execute(text("UPDATE alis_siparisleri SET row_version = row_version WHERE 0"))
    if iss:
        for iid, sid in session.execute(
            select(AlisIrsaliyesiSatiri.irsaliye_id, AlisIrsaliyesiSatiri.siparis_satiri_id)
            .where(AlisIrsaliyesiSatiri.id.in_(iss))
        ):
            irs.add(int(iid))
            if sid:
                ss.add(int(sid))
    if irs:
        sip.update(int(i) for i in session.scalars(
            select(AlisIrsaliyesi.siparis_id).where(AlisIrsaliyesi.id.in_(irs), AlisIrsaliyesi.siparis_id.is_not(None))))
    if ss:
        sip.update(int(i) for i in session.scalars(
            select(AlisSiparisiSatiri.siparis_id).where(AlisSiparisiSatiri.id.in_(ss))))
    _kilitle_idler(session, AlisSiparisi, sip)
    if sip:
        ss.update(int(i) for i in session.scalars(
            select(AlisSiparisiSatiri.id).where(AlisSiparisiSatiri.siparis_id.in_(sip))))
    _kilitle_idler(session, AlisSiparisiSatiri, ss)
    if ss:
        irs.update(int(i) for i in session.scalars(
            select(AlisIrsaliyesiSatiri.irsaliye_id).where(AlisIrsaliyesiSatiri.siparis_satiri_id.in_(ss))))
    _kilitle_idler(session, AlisIrsaliyesi, irs)
    if irs:
        iss.update(int(i) for i in session.scalars(
            select(AlisIrsaliyesiSatiri.id).where(AlisIrsaliyesiSatiri.irsaliye_id.in_(irs))))
    _kilitle_idler(session, AlisIrsaliyesiSatiri, iss)


def satir_kaynaklari(satirlar) -> tuple[set[int], set[int]]:
    ss, iss = set(), set()
    for s in satirlar or ():
        al = s.get if isinstance(s, dict) else (lambda k, _s=s: getattr(_s, k, None))
        if al("siparis_satiri_id"):
            ss.add(int(al("siparis_satiri_id")))
        if al("irsaliye_satiri_id"):
            iss.add(int(al("irsaliye_satiri_id")))
    return ss, iss


def istek_kontrol(session, anahtar: str | None) -> None:
    anahtar = (anahtar or "").strip()
    if not anahtar:
        return
    onceki = session.get(AlisAktarimIstegi, anahtar[:64])
    if onceki is not None:
        tur = "irsaliye" if onceki.hedef_tur == "irsaliye" else "fatura"
        raise ValueError(f"Bu aktarım zaten kaydedildi; ikinci {tur} oluşturulmadı.")


def istek_yaz(session, anahtar: str | None, hedef_tur: str, hedef_id: int, siparis_id: int | None) -> None:
    anahtar = (anahtar or "").strip()
    if not anahtar:
        return
    session.add(AlisAktarimIstegi(anahtar=anahtar[:64], hedef_tur=hedef_tur, hedef_id=int(hedef_id),
                                  siparis_id=int(siparis_id) if siparis_id else None))
    session.flush()


# ------------------------------------------------------------------ miktar hesabı
def _irsaliye_faturalanan(session, satir_idleri) -> dict[int, Decimal]:
    """Sipariş satırı → irsaliye üzerinden faturalanan/ayrılan miktar (sayaçlardan)."""
    out: dict[int, Decimal] = defaultdict(lambda: SIFIR)
    for p in _parcalar(satir_idleri):
        for s in session.scalars(
            select(AlisIrsaliyesiSatiri).join(AlisIrsaliyesi, AlisIrsaliyesi.id == AlisIrsaliyesiSatiri.irsaliye_id)
            .where(AlisIrsaliyesiSatiri.siparis_satiri_id.in_(p), AlisIrsaliyesi.durum.notin_(IPTAL))
        ):
            out[int(s.siparis_satiri_id)] += _d(s.faturalanan_miktar)
    return out


def dogrudan_faturalanan(session, satir: AlisSiparisiSatiri) -> Decimal:
    """İrsaliyesiz faturayla alınan miktar; eski sayaç kalıntısı da doğrudan sayılır."""
    uzerinden = _irsaliye_faturalanan(session, [satir.id]).get(int(satir.id), SIFIR)
    return max(SIFIR, _d(satir.faturalanan_miktar) - uzerinden)


def kullanilan_teslim(session, satir: AlisSiparisiSatiri) -> Decimal:
    return _d(satir.irsaliyelenen_miktar) + dogrudan_faturalanan(session, satir)


def teslim_kullanimlari(session, satirlar) -> dict[int, Decimal]:
    """Sipariş satırı → irsaliye + doğrudan faturayla kullanılan teslim miktarı."""
    satirlar = list(satirlar)
    karma = [int(s.id) for s in satirlar if _d(s.irsaliyelenen_miktar) > 0 and _d(s.faturalanan_miktar) > 0]
    uzerinden: dict[int, Decimal] = defaultdict(lambda: SIFIR)
    for p in _parcalar(karma):
        for sid, m in session.execute(
            select(AlisIrsaliyesiSatiri.siparis_satiri_id, AlisIrsaliyesiSatiri.faturalanan_miktar)
            .join(AlisIrsaliyesi, AlisIrsaliyesi.id == AlisIrsaliyesiSatiri.irsaliye_id)
            .where(AlisIrsaliyesiSatiri.siparis_satiri_id.in_(p), AlisIrsaliyesi.durum.notin_(IPTAL))
        ):
            uzerinden[int(sid)] += _d(m)
    return {int(s.id): _d(s.irsaliyelenen_miktar) + max(SIFIR, _d(s.faturalanan_miktar) - uzerinden.get(int(s.id), SIFIR))
            for s in satirlar}


def teslim_kalani(session, satir: AlisSiparisiSatiri) -> Decimal:
    """Yeni irsaliye veya doğrudan faturayla teslim alınabilecek miktar."""
    return max(SIFIR, _d(satir.miktar) - kullanilan_teslim(session, satir))


def _takip(session, satirlar: list[AlisSiparisiSatiri]) -> dict[int, dict[str, Decimal]]:
    idler = [int(s.id) for s in satirlar]
    uzerinden = _irsaliye_faturalanan(session, idler)
    ayrilan: dict[int, Decimal] = defaultdict(lambda: SIFIR)
    ayrilan_dog: dict[int, Decimal] = defaultdict(lambda: SIFIR)
    for p in _parcalar(idler):
        for sid, iid, m in session.execute(
            select(AlisFaturasiSatiri.siparis_satiri_id, AlisFaturasiSatiri.irsaliye_satiri_id, AlisFaturasiSatiri.miktar)
            .join(AlisFaturasi, AlisFaturasi.id == AlisFaturasiSatiri.fatura_id)
            .where(AlisFaturasiSatiri.siparis_satiri_id.in_(p), AlisFaturasi.durum.notin_(IPTAL),
                   AlisFaturasi.onaylandi.is_(False))
        ):
            ayrilan[int(sid)] += _d(m)
            if not iid:
                ayrilan_dog[int(sid)] += _d(m)
    out = {}
    for s in satirlar:
        i = int(s.id)
        miktar, irs, fat = _d(s.miktar), _d(s.irsaliyelenen_miktar), _d(s.faturalanan_miktar)
        dog = max(SIFIR, fat - uzerinden.get(i, SIFIR))
        ay = min(fat, ayrilan.get(i, SIFIR))
        ay_d = min(dog, ayrilan_dog.get(i, SIFIR))
        onayli = fat - ay
        teslim = irs + dog - ay_d
        out[i] = {
            "siparis": miktar,
            "irsaliye": irs,
            "dogrudan": dog - ay_d,
            "teslim": teslim,
            "faturalanan": onayli,
            "ayrilan": ay,
            "ayrilan_dogrudan": ay_d,
            "kalan_teslim": max(SIFIR, miktar - teslim),
            "kalan_fatura": max(SIFIR, miktar - onayli),
            "teslim_aktarilabilir": max(SIFIR, miktar - irs - dog),
            "fatura_aktarilabilir": max(SIFIR, miktar - fat),
            "irsaliyede_bekleyen": max(SIFIR, irs - uzerinden.get(i, SIFIR)),
        }
    return out


def durumlar(takip: Iterable[dict[str, Decimal]]) -> tuple[str, str]:
    t = list(takip)

    def _durum(alan, yok, kismi, tam):
        if not t or all(x[alan] <= 0 for x in t):
            return yok
        return tam if all(x[alan] >= x["siparis"] for x in t) else kismi

    return (_durum("teslim", "Teslim Alınmadı", "Kısmi Teslim Alındı", "Tamamı Teslim Alındı"),
            _durum("faturalanan", "Faturalanmadı", "Kısmi Faturalandı", "Tamamı Faturalandı"))


def siparis_takibi(siparis_id: int) -> dict[str, Any]:
    sema_hazirla()
    with get_session() as session:
        sip = session.get(AlisSiparisi, int(siparis_id))
        if sip is None:
            raise ValueError("Sipariş bulunamadı.")
        satirlar = sorted(sip.satirlar, key=lambda s: s.id)
        takip = _takip(session, satirlar)
        teslim, fatura = durumlar(takip.values())
        return {"satirlar": takip, "teslim_durumu": teslim, "fatura_durumu": fatura,
                "ayrilan_var": any(x["ayrilan"] > 0 for x in takip.values())}


def toplu_durumlar(session, siparisler: list[AlisSiparisi]) -> dict[int, tuple[str, str]]:
    tum = [s for sp in siparisler for s in sp.satirlar]
    takip = _takip(session, tum) if tum else {}
    return {int(sp.id): durumlar(takip[int(s.id)] for s in sp.satirlar) for sp in siparisler}


# ------------------------------------------------------------------ kayıt kontrolleri
def siparis_satiri_dogrula(session, satir: AlisSiparisiSatiri, *, cari_id: int, urun_kodu: str,
                           yeni_bag: bool, hedef: str) -> None:
    sip = session.get(AlisSiparisi, satir.siparis_id)
    durum = (sip.durum or "").upper()
    if durum == "TASLAK":
        raise ValueError(f"Taslak sipariş {hedef} çevrilemez; önce siparişi kesinleştirin.")
    if not yeni_bag:
        return
    if durum in IPTAL:
        raise ValueError(f"{sip.siparis_no} iptal edilmiş; {hedef} aktarılamaz.")
    if int(sip.cari_id) != int(cari_id):
        raise ValueError(f"{sip.siparis_no} siparişi seçilen tedarikçiye ait değil.")
    if (satir.urun_kodu or "").strip() != (urun_kodu or "").strip():
        raise ValueError(f"{urun_kodu}: bağlı sipariş satırının ürünü farklı ({satir.urun_kodu}).")


def irsaliye_satiri_dogrula(session, satir: AlisIrsaliyesiSatiri, *, cari_id: int, urun_kodu: str,
                            yeni_bag: bool) -> None:
    irs = session.get(AlisIrsaliyesi, satir.irsaliye_id)
    durum = (irs.durum or "").upper()
    if durum in IPTAL:
        raise ValueError(f"{irs.irsaliye_no} iptal edilmiş irsaliye; faturalanamaz.")
    if durum not in (*IRSALIYE_ACIK, "FATURALANDI"):
        raise ValueError(f"{irs.irsaliye_no} irsaliyesi {irs.durum} durumunda; önce irsaliyeyi tamamlayın.")
    if not yeni_bag:
        return
    if int(irs.cari_id) != int(cari_id):
        raise ValueError(f"{irs.irsaliye_no} irsaliyesi seçilen tedarikçiye ait değil.")
    if (satir.urun_kodu or "").strip() != (urun_kodu or "").strip():
        raise ValueError(f"{urun_kodu}: bağlı irsaliye satırının ürünü farklı ({satir.urun_kodu}).")


def teslim_siniri(session, satir: AlisSiparisiSatiri, miktar: Decimal, hedef: str) -> None:
    kalan = teslim_kalani(session, satir)
    if miktar <= kalan:
        return
    bekleyen = _d(satir.irsaliyelenen_miktar) - _irsaliye_faturalanan(session, [satir.id]).get(int(satir.id), SIFIR)
    ek = ""
    if hedef == "fatura" and bekleyen > 0:
        ek = f" {miktar_metni(bekleyen)} {satir.birim} irsaliyede bekliyor; bu kısmı irsaliyeden faturalayın."
    raise ValueError(
        f"{satir.urun_kodu}: {hedef} miktarı siparişin kalan teslim miktarından "
        f"({miktar_metni(kalan)} {satir.birim}) büyük olamaz.{ek}"
    )


def onay_kontrolu(session, fatura: AlisFaturasi) -> None:
    ss, iss = satir_kaynaklari(fatura.satirlar)
    if not (ss or iss):
        return
    kaynaklari_kilitle(session, ss, iss)
    for i in sorted(iss):
        s = session.get(AlisIrsaliyesiSatiri, i)
        if s is None:
            raise ValueError("Bağlı irsaliye satırı bulunamadı.")
        irsaliye_satiri_dogrula(session, s, cari_id=fatura.cari_id, urun_kodu=s.urun_kodu, yeni_bag=False)
        if _d(s.faturalanan_miktar) > _d(s.miktar):
            raise ValueError(f"{s.urun_kodu}: irsaliye miktarından fazla faturalanmış.")
    for i in sorted(ss):
        s = session.get(AlisSiparisiSatiri, i)
        if s is None:
            raise ValueError("Bağlı sipariş satırı bulunamadı.")
        if _d(s.faturalanan_miktar) > _d(s.miktar) or kullanilan_teslim(session, s) > _d(s.miktar):
            raise ValueError(f"{s.urun_kodu}: sipariş miktarından fazla teslim veya fatura kaydı var.")


def siparis_baglari(session, satir_idleri) -> set[int]:
    """İptal edilmişler dahil herhangi bir belge satırının başvurduğu sipariş satırları."""
    out: set[int] = set()
    for p in _parcalar(satir_idleri):
        out.update(int(i) for i in session.scalars(
            select(AlisIrsaliyesiSatiri.siparis_satiri_id).where(AlisIrsaliyesiSatiri.siparis_satiri_id.in_(p))))
        out.update(int(i) for i in session.scalars(
            select(AlisFaturasiSatiri.siparis_satiri_id).where(AlisFaturasiSatiri.siparis_satiri_id.in_(p))))
    return out


def irsaliye_baglari(session, satir_idleri) -> set[int]:
    out: set[int] = set()
    for p in _parcalar(satir_idleri):
        out.update(int(i) for i in session.scalars(
            select(AlisFaturasiSatiri.irsaliye_satiri_id).where(AlisFaturasiSatiri.irsaliye_satiri_id.in_(p))))
    return out


# ------------------------------------------------------------------ aktarım hazırlığı
def _kartlar(session, kodlar) -> dict[str, Any]:
    from database.models.stok import StokKarti

    kodlar = sorted({(k or "").strip() for k in kodlar if k})
    if not kodlar:
        return {}
    return {k.stok_kodu: k for k in session.scalars(
        select(StokKarti).options(selectinload(StokKarti.birimler)).where(StokKarti.stok_kodu.in_(kodlar)))}


def _kart_bilgisi(kartlar, kod, birim) -> dict[str, Any]:
    from database.stok_service import StokService

    kart = kartlar.get((kod or "").strip())
    if kart is None:
        return {"stok_id": None, "barkod": "", "birim_carpani": None}
    try:
        carpan = StokService.birim_carpani_kesin(kart, birim or kart.birim or "Adet")
    except ValueError:
        carpan = None
    return {"stok_id": int(kart.id), "product_id": int(kart.id), "barkod": getattr(kart, "barkod", None) or "",
            "birim_carpani": carpan}


def _fiyat_alanlari(s, fiyat) -> dict[str, Any]:
    return {
        "birim_fiyat": fiyat,
        "birim_alis_fiyati": fiyat,
        "iskonto_orani": _d(s.iskonto_orani),
        "iskonto_orani_2": _d(getattr(s, "iskonto_orani_2", 0)),
        "iskonto_orani_3": _d(getattr(s, "iskonto_orani_3", 0)),
        "kdv_orani": _d(s.kdv_orani),
        "fiyat_kdv_dahil": bool(getattr(s, "fiyat_kdv_dahil", False)),
    }


def _siparis_adayi(s: AlisSiparisiSatiri, t: dict, kartlar, kalan: Decimal, *, yol: str) -> dict[str, Any]:
    onceki = t["siparis"] - kalan
    return {
        "anahtar": f"S{s.id}", "yol": yol, "yol_metni": "Doğrudan fatura" if yol == YOL_DOGRUDAN else "İrsaliye",
        "siparis_satiri_id": int(s.id), "irsaliye_satiri_id": None, "irsaliye_id": None,
        "urun_kodu": s.urun_kodu, "urun_adi": s.urun_adi, "aciklama": s.aciklama or "", "birim": s.birim,
        "kaynak_miktar": t["siparis"], "onceki_miktar": onceki, "ayrilan_miktar": t["ayrilan"],
        "kalan_miktar": kalan, "bu_belge_miktar": kalan,
        "siparis_miktar": t["siparis"], "irsaliye_miktar": t["irsaliye"], "faturalanan_miktar": t["faturalanan"],
        **_fiyat_alanlari(s, s.birim_alis_fiyati), **_kart_bilgisi(kartlar, s.urun_kodu, s.birim),
    }


def _irsaliye_adayi(irs: AlisIrsaliyesi, s: AlisIrsaliyesiSatiri, kartlar, kalan: Decimal,
                    ayrilan: Decimal = SIFIR, sip: AlisSiparisiSatiri | None = None) -> dict[str, Any]:
    bekliyor = bool(getattr(s, "fiyat_bekleniyor", False))
    fiyat = "" if bekliyor else s.birim_fiyat
    return {
        "anahtar": f"I{s.id}", "yol": YOL_IRSALIYE, "yol_metni": f"İrsaliye {irs.irsaliye_no}",
        "siparis_satiri_id": int(s.siparis_satiri_id) if s.siparis_satiri_id else None,
        "irsaliye_satiri_id": int(s.id), "irsaliye_id": int(irs.id), "irsaliye_no": irs.irsaliye_no,
        "depo": irs.giris_depo or "",
        "urun_kodu": s.urun_kodu, "urun_adi": s.urun_adi, "aciklama": s.aciklama or "", "birim": s.birim,
        "kaynak_miktar": _d(s.miktar), "onceki_miktar": _d(s.miktar) - kalan, "ayrilan_miktar": ayrilan,
        "kalan_miktar": kalan, "bu_belge_miktar": kalan,
        "siparis_miktar": _d(sip.miktar) if sip is not None else SIFIR,
        "irsaliye_miktar": _d(s.miktar), "faturalanan_miktar": _d(s.faturalanan_miktar) - ayrilan,
        "fiyat_bekleniyor": bekliyor,
        "hizmet_id": getattr(s, "hizmet_id", None), "hizmet_satiri": bool(getattr(s, "hizmet_satiri", False)),
        **_fiyat_alanlari(s, fiyat), **_kart_bilgisi(kartlar, s.urun_kodu, s.birim),
    }


def _form_toplami(satirlar, alan: str, *, dogrudan: bool = False) -> dict[int, Decimal]:
    out: dict[int, Decimal] = defaultdict(lambda: SIFIR)
    for s in satirlar or ():
        al = s.get if isinstance(s, dict) else (lambda k, _s=s: getattr(_s, k, None))
        if not al(alan) or (dogrudan and al("irsaliye_satiri_id")):
            continue
        out[int(al(alan))] += _d(al("miktar"))
    return out


def _irsaliye_ayrilan(session, idler) -> dict[int, Decimal]:
    out: dict[int, Decimal] = defaultdict(lambda: SIFIR)
    for p in _parcalar(idler):
        for iid, m in session.execute(
            select(AlisFaturasiSatiri.irsaliye_satiri_id, AlisFaturasiSatiri.miktar)
            .join(AlisFaturasi, AlisFaturasi.id == AlisFaturasiSatiri.fatura_id)
            .where(AlisFaturasiSatiri.irsaliye_satiri_id.in_(p), AlisFaturasi.durum.notin_(IPTAL),
                   AlisFaturasi.onaylandi.is_(False))
        ):
            out[int(iid)] += _d(m)
    return out


def _neden(takip: dict[int, dict], satirlar, hedef: str, engeller: list[str]) -> str:
    ayrilan = [f"{s.urun_kodu}: {miktar_metni(takip[s.id]['ayrilan'])} {s.birim}"
               for s in satirlar if takip[s.id]["ayrilan"] > 0]
    parca = []
    if hedef == "irsaliye":
        parca.append("Bu siparişte irsaliyeyle teslim alınacak kalan miktar yok.")
    else:
        parca.append("Bu siparişte faturalanacak kalan miktar yok.")
    if ayrilan:
        parca.append("Kayıtlı onaysız faturalarda ayrılan miktar:\n• " + "\n• ".join(ayrilan))
    parca.extend(engeller)
    return "\n\n".join(parca)


def aktarim_adaylari(siparis_id: int, hedef: str, *, form_satirlari=(), kayitli_satirlar=()) -> dict[str, Any]:
    """Aktarılabilecek satırlar. Salt okunur; rezervasyon oluşturmaz.

    hedef: "irsaliye" | "fatura". Formdaki satırlar düşülür, düzenlenen belgenin
    kayıtlı payı geri eklenir.
    """
    sema_hazirla()
    with get_session() as session:
        sip = session.scalar(select(AlisSiparisi).options(selectinload(AlisSiparisi.satirlar))
                             .where(AlisSiparisi.id == int(siparis_id)))
        if sip is None:
            raise ValueError("Sipariş bulunamadı.")
        durum = (sip.durum or "").upper()
        if durum in IPTAL:
            raise ValueError("İptal edilmiş sipariş aktarılamaz.")
        if durum == "TASLAK":
            raise ValueError("Taslak sipariş aktarılamaz; önce siparişi kesinleştirin.")
        satirlar = sorted(sip.satirlar, key=lambda s: s.id)
        takip = _takip(session, satirlar)
        kartlar = _kartlar(session, [s.urun_kodu for s in satirlar])
        f_dog = _form_toplami(form_satirlari, "siparis_satiri_id", dogrudan=True)
        k_dog = _form_toplami(kayitli_satirlar, "siparis_satiri_id", dogrudan=True)
        f_irs = _form_toplami(form_satirlari, "irsaliye_satiri_id")
        k_irs = _form_toplami(kayitli_satirlar, "irsaliye_satiri_id")
        adaylar: list[dict[str, Any]] = []
        engeller: list[str] = []

        if hedef == "fatura":
            harita = {int(s.id): s for s in satirlar}
            irs_satirlar = list(session.scalars(
                select(AlisIrsaliyesiSatiri).join(AlisIrsaliyesi, AlisIrsaliyesi.id == AlisIrsaliyesiSatiri.irsaliye_id)
                .where(AlisIrsaliyesiSatiri.siparis_satiri_id.in_(list(harita)), AlisIrsaliyesi.durum.notin_(IPTAL))
                .order_by(AlisIrsaliyesiSatiri.irsaliye_id, AlisIrsaliyesiSatiri.id))) if harita else []
            ayr = _irsaliye_ayrilan(session, [s.id for s in irs_satirlar])
            for s in irs_satirlar:
                irs = s.irsaliye
                kalan = _d(s.miktar) - _d(s.faturalanan_miktar) + k_irs[int(s.id)] - f_irs[int(s.id)]
                if kalan <= 0:
                    continue
                if (irs.durum or "").upper() not in (*IRSALIYE_ACIK, "FATURALANDI"):
                    engeller.append(f"{irs.irsaliye_no} irsaliyesi {irs.durum} durumunda; önce irsaliyeyi tamamlayın.")
                    continue
                adaylar.append(_irsaliye_adayi(irs, s, kartlar, kalan, ayr.get(int(s.id), SIFIR),
                                               harita[int(s.siparis_satiri_id)]))

        yol = YOL_DOGRUDAN if hedef == "fatura" else YOL_IRSALIYE
        for s in satirlar:
            t = takip[int(s.id)]
            kalan = t["teslim_aktarilabilir"] + k_dog[int(s.id)] - f_dog[int(s.id)]
            if hedef == "fatura":
                kalan = min(kalan, t["fatura_aktarilabilir"] + k_dog[int(s.id)] - f_dog[int(s.id)])
            if kalan > 0:
                adaylar.append(_siparis_adayi(s, t, kartlar, kalan, yol=yol))
        return {
            "adaylar": adaylar,
            "neden": "" if adaylar else _neden(takip, satirlar, hedef, engeller),
            "engeller": engeller,
            "ayrilan": [(s.urun_kodu, takip[s.id]["ayrilan"], s.birim) for s in satirlar if takip[s.id]["ayrilan"] > 0],
        }


def irsaliye_adaylari(irsaliye_id: int, *, form_satirlari=(), kayitli_satirlar=()) -> dict[str, Any]:
    sema_hazirla()
    with get_session() as session:
        irs = session.get(AlisIrsaliyesi, int(irsaliye_id))
        if irs is None:
            raise ValueError("İrsaliye bulunamadı.")
        if (irs.durum or "").upper() not in (*IRSALIYE_ACIK, "FATURALANDI"):
            raise ValueError(f"{irs.irsaliye_no} irsaliyesi {irs.durum} durumunda; faturalanamaz.")
        satirlar = sorted(irs.satirlar, key=lambda s: s.id)
        kartlar = _kartlar(session, [s.urun_kodu for s in satirlar])
        ayr = _irsaliye_ayrilan(session, [s.id for s in satirlar])
        f_irs = _form_toplami(form_satirlari, "irsaliye_satiri_id")
        k_irs = _form_toplami(kayitli_satirlar, "irsaliye_satiri_id")
        adaylar = []
        for s in satirlar:
            kalan = _d(s.miktar) - _d(s.faturalanan_miktar) + k_irs[int(s.id)] - f_irs[int(s.id)]
            if kalan > 0:
                sip = session.get(AlisSiparisiSatiri, s.siparis_satiri_id) if s.siparis_satiri_id else None
                adaylar.append(_irsaliye_adayi(irs, s, kartlar, kalan, ayr.get(int(s.id), SIFIR), sip))
        return {"adaylar": adaylar, "neden": "" if adaylar else "Aktarılacak yeni satır yok (kalan yok veya zaten faturada).",
                "engeller": [],
                "ayrilan": [(s.urun_kodu, ayr[s.id], s.birim) for s in satirlar if ayr.get(s.id, SIFIR) > 0]}


def secimi_dogrula(secimler: list[dict[str, Any]]) -> list[dict[str, Any]]:
    secilen = []
    for s in secimler:
        m = _d(s.get("bu_belge_miktar"))
        if not m.is_finite() or m < 0:
            raise ValueError(f"{s.get('urun_kodu')}: miktar negatif olamaz.")
        if m == 0:
            continue
        if m != m.quantize(HASSASIYET):
            raise ValueError(f"{s.get('urun_kodu')}: miktar en fazla 4 ondalık olabilir.")
        if m > _d(s.get("kalan_miktar")):
            raise ValueError(f"{s.get('urun_kodu')}: miktar kalanı ({miktar_metni(s.get('kalan_miktar'))}) aşamaz.")
        secilen.append({**s, "bu_belge_miktar": m})
    if not secilen:
        raise ValueError("En az bir satırda sıfırdan büyük miktar girin.")
    return secilen


def hedef_satirlari(secimler: list[dict[str, Any]], hedef: str) -> list[dict[str, Any]]:
    """Seçimden hedef editör satırları. Her kaynak satır ayrı kalır."""
    out = []
    for s in secimi_dogrula(secimler):
        veri = {
            "siparis_satiri_id": s.get("siparis_satiri_id"),
            "urun_kodu": s["urun_kodu"], "urun_adi": s["urun_adi"], "aciklama": s.get("aciklama") or "",
            "miktar": s["bu_belge_miktar"], "birim": s["birim"], "birim_fiyat": s["birim_fiyat"],
            "iskonto_orani": s["iskonto_orani"], "iskonto_orani_2": s["iskonto_orani_2"],
            "iskonto_orani_3": s["iskonto_orani_3"], "kdv_orani": s["kdv_orani"],
            "fiyat_kdv_dahil": s["fiyat_kdv_dahil"],
        }
        if s.get("stok_id"):
            veri["stok_id"] = veri["product_id"] = s["stok_id"]
        if s.get("birim_carpani") is not None:
            veri["birim_carpani"] = s["birim_carpani"]
        if hedef == "fatura":
            veri.update({
                "irsaliye_satiri_id": s.get("irsaliye_satiri_id"), "barkod": s.get("barkod") or "",
                "birim_alis_fiyati": s["birim_fiyat"], "lot_no": "", "lot_girisi": "",
                "siparis_miktar": s.get("siparis_miktar") or 0, "irsaliye_miktar": s.get("irsaliye_miktar") or 0,
                "faturalanan_miktar": s.get("faturalanan_miktar") or 0,
            })
            if s.get("fiyat_bekleniyor"):
                veri["fiyat_bekleniyor"] = True
            if s.get("hizmet_id") or s.get("hizmet_satiri"):
                veri["hizmet_id"], veri["hizmet_satiri"] = s.get("hizmet_id"), True
        out.append(veri)
    return out


# ------------------------------------------------------------------ bağlı belgeler
def bagli_belgeler(siparis_id: int) -> list[dict[str, Any]]:
    from database.alis_faturasi_service import alis_evrak_durumu

    sema_hazirla()

    with get_session() as session:
        idler = [int(i) for i in session.scalars(
            select(AlisSiparisiSatiri.id).where(AlisSiparisiSatiri.siparis_id == int(siparis_id)))]
        sonuc = []
        irs_q = select(AlisIrsaliyesi).options(selectinload(AlisIrsaliyesi.satirlar)).where(or_(
            AlisIrsaliyesi.siparis_id == int(siparis_id),
            AlisIrsaliyesi.id.in_(select(AlisIrsaliyesiSatiri.irsaliye_id)
                                  .where(AlisIrsaliyesiSatiri.siparis_satiri_id.in_(idler or [0])))))
        for i in session.scalars(irs_q.order_by(AlisIrsaliyesi.irsaliye_tarihi, AlisIrsaliyesi.id)):
            sonuc.append({"tur": "irsaliye", "etiket": "Alış İrsaliyesi", "id": int(i.id), "no": i.irsaliye_no,
                          "tarih": i.irsaliye_tarihi, "durum": i.durum, "iptal": (i.durum or "").upper() in IPTAL,
                          "miktar": _birimli(s for s in i.satirlar if s.siparis_satiri_id in idler)})
        fat_q = select(AlisFaturasi).options(selectinload(AlisFaturasi.satirlar)).where(or_(
            AlisFaturasi.siparis_id == int(siparis_id),
            AlisFaturasi.id.in_(select(AlisFaturasiSatiri.fatura_id)
                                .where(AlisFaturasiSatiri.siparis_satiri_id.in_(idler or [0])))))
        for f in session.scalars(fat_q.order_by(AlisFaturasi.fatura_tarihi, AlisFaturasi.id)):
            sonuc.append({"tur": "fatura", "etiket": "Alış Faturası", "id": int(f.id), "no": f.fatura_no,
                          "tarih": f.fatura_tarihi, "durum": alis_evrak_durumu(f.durum, f.onaylandi),
                          "iptal": (f.durum or "").upper() in IPTAL,
                          "miktar": _birimli(s for s in f.satirlar if s.siparis_satiri_id in idler)})
        return sonuc


def _birimli(satirlar) -> str:
    t: dict[str, Decimal] = defaultdict(lambda: SIFIR)
    for s in satirlar:
        t[s.birim or ""] += _d(s.miktar)
    return ", ".join(f"{miktar_metni(m)} {b}".strip() for b, m in t.items()) or "—"


def kaynak_siparisleri(satirlar, baslik_id: int | None = None) -> list[int]:
    ss, iss = satir_kaynaklari(satirlar)
    with get_session() as session:
        if iss:
            ss.update(int(i) for i in session.scalars(
                select(AlisIrsaliyesiSatiri.siparis_satiri_id).where(
                    AlisIrsaliyesiSatiri.id.in_(iss), AlisIrsaliyesiSatiri.siparis_satiri_id.is_not(None))))
        ids = set(int(i) for i in session.scalars(
            select(AlisSiparisiSatiri.siparis_id).where(AlisSiparisiSatiri.id.in_(ss)))) if ss else set()
    if baslik_id:
        ids.add(int(baslik_id))
    return sorted(ids)
