"""Döneme özel banka kesim tarihi. Ekstre borcunu ve ödeme dağılımını yazmaz."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from database.database import get_session
from database.models.finans import KkEkstreKesimAyari

SIFIR = Decimal("0")


class KesimAyariHatasi(ValueError):
    def __init__(self, mesaj: str, alan: str):
        super().__init__(mesaj)
        self.alan = alan


def donem_baslangici(onceki_kesim: date | None) -> date | None:
    """Başlangıç, önceki gerçek kesimin ertesi günüdür. Ayın 1'i veya standart günden türetilmez."""
    if onceki_kesim is None:
        return None
    return onceki_kesim + timedelta(days=1)


def tarih_donemde(gun: date, baslangic: date, bitis: date) -> bool:
    """Takvim günü: başlangıç ve kesim günü dahil, ertesi gün hariç."""
    return baslangic <= gun <= bitis


def sira_dogrula(onceki: date | None, secili: date, sonraki: date | None) -> None:
    if onceki is not None and secili <= onceki:
        raise KesimAyariHatasi(
            f"Yeni kesim tarihi önceki kesimden sonra olmalı. "
            f"Önceki kesim: {onceki:%d.%m.%Y}, girdiğiniz tarih: {secili:%d.%m.%Y}. "
            "Bankadaki kesim tarihini düzeltin.",
            "banka_kesim",
        )
    if sonraki is not None and secili >= sonraki:
        raise KesimAyariHatasi(
            f"Bu tarih sonraki kayıtlı kesimle çakışıyor. "
            f"Girdiğiniz tarih: {secili:%d.%m.%Y}, sonraki kesim: {sonraki:%d.%m.%Y}. "
            "İlgili iki dönemin banka tarihlerini kontrol edin.",
            "banka_kesim",
        )


def onceki_kesimi_bul(
    secili_mantiksal: date,
    donem_kesimleri: list[date],
    kullanilan: dict[date, date],
    kullanici_referans: date | None,
) -> dict[str, Any]:
    """Önceki dönem, seçili mantıksal kesimden önceki kayıtlı dönemdir.

    Yeni girilen tarihe göre başka bir eski dönem seçilmez.
    Arada bir aydan uzun boşluk varsa eski tarih sessizce önceki kesim sayılmaz.
    """
    aday = [k for k in donem_kesimleri if k < secili_mantiksal]
    if not aday:
        if kullanici_referans is not None:
            return {
                "tarih": kullanici_referans,
                "kaynak": "kullanici",
                "eksik_donem": False,
                "belirsiz": False,
            }
        return {"tarih": None, "kaynak": "yok", "eksik_donem": False, "belirsiz": True}
    hemen = max(aday)
    if (secili_mantiksal - hemen).days > 40:
        return {
            "tarih": None,
            "kaynak": "eksik",
            "eksik_donem": True,
            "belirsiz": True,
            "bulunan_eski": hemen,
        }
    return {
        "tarih": kullanilan.get(hemen, hemen),
        "kaynak": "ekstre",
        "mantiksal": hemen,
        "eksik_donem": False,
        "belirsiz": False,
    }


def sonraki_kesim(secili_mantiksal: date, donem_kesimleri: list[date], kullanilan: dict[date, date]) -> date | None:
    aday = [k for k in donem_kesimleri if k > secili_mantiksal]
    if not aday:
        return None
    hemen = min(aday)
    return kullanilan.get(hemen, hemen)


def yansima_gunu(satir: dict) -> date | None:
    gun = satir.get("taksit_vade_tarihi") or satir.get("yansima_tarihi")
    if isinstance(gun, datetime):
        return gun.date()
    if isinstance(gun, date):
        return gun
    return None


def satirlari_pencereye_al(satirlar: list[dict], baslangic: date, bitis: date) -> tuple[list[dict], list[dict]]:
    """Yansıma tarihi pencereye girenler. Tarihi olmayan satır uydurulmaz, belirsizde kalır."""
    icinde: list[dict] = []
    belirsiz: list[dict] = []
    for s in satirlar:
        gun = yansima_gunu(s)
        if gun is None:
            belirsiz.append(s)
            continue
        if tarih_donemde(gun, baslangic, bitis):
            icinde.append(s)
    return icinde, belirsiz


def _sema() -> None:
    from database.database import Base, engine

    if engine is None:
        return
    Base.metadata.create_all(bind=engine, tables=[KkEkstreKesimAyari.__table__])


def ayarlari_oku(session, kart_id: int) -> dict[date, KkEkstreKesimAyari]:
    try:
        _sema()
        with session.begin_nested():
            rows = session.scalars(
                select(KkEkstreKesimAyari).where(KkEkstreKesimAyari.kredi_karti_id == int(kart_id))
            ).all()
    except Exception:
        return {}
    return {r.mantiksal_kesim: r for r in rows}


def kullanilan_kesimler(ayarlar: dict[date, KkEkstreKesimAyari]) -> dict[date, date]:
    return {k: (a.banka_kesim or k) for k, a in ayarlar.items() if a.banka_kesim}


def son_odeme_katmani(session, kart_id: int, mantiksal_kesim: date | None, varsayilan: date | None) -> date | None:
    """Banka son ödemesi varsa ödeme ayı onu kullanır. Kesim günü vade yerine yazılmaz."""
    if mantiksal_kesim is None:
        return varsayilan
    try:
        _sema()
        with session.begin_nested():
            row = session.scalar(
                select(KkEkstreKesimAyari).where(
                    KkEkstreKesimAyari.kredi_karti_id == int(kart_id),
                    KkEkstreKesimAyari.mantiksal_kesim == mantiksal_kesim,
                )
            )
    except Exception:
        return varsayilan
    # Son ödeme kesimden sonra olmalı; kesim gününe eşit/önceki tarih doğrulanmış sayılmaz.
    if row is not None and row.banka_son_odeme is not None:
        alt_sinir = min(mantiksal_kesim, row.banka_kesim) if row.banka_kesim else mantiksal_kesim
        if row.banka_son_odeme > alt_sinir:
            return row.banka_son_odeme
    return varsayilan


def katman_hazirla(
    *,
    mantiksal: date,
    donem_kesimleri: list[date],
    ayarlar: dict[date, KkEkstreKesimAyari],
    banka_kesim: date | None = None,
    onceki_referans: date | None = None,
    banka_son_odeme: date | None = None,
) -> dict[str, Any]:
    kayit = ayarlar.get(mantiksal)
    kullanilan_map = kullanilan_kesimler(ayarlar)
    secili = banka_kesim if banka_kesim is not None else (
        kayit.banka_kesim if kayit and kayit.banka_kesim else mantiksal
    )
    referans = onceki_referans if onceki_referans is not None else (
        kayit.onceki_referans if kayit else None
    )
    onceki = onceki_kesimi_bul(mantiksal, donem_kesimleri, kullanilan_map, referans)
    sonraki = sonraki_kesim(mantiksal, donem_kesimleri, kullanilan_map)
    if banka_kesim is not None or (kayit and kayit.banka_kesim):
        sira_dogrula(onceki["tarih"] if not onceki["belirsiz"] else None, secili, sonraki)
    bas = donem_baslangici(onceki["tarih"]) if not onceki["belirsiz"] else None
    return {
        "mantiksal_kesim": mantiksal,
        "planlanan_kesim": mantiksal,
        "kullanilan_kesim": secili,
        "kesim_kaynak": "banka" if secili != mantiksal else "standart",
        "onceki_kesim": onceki["tarih"],
        "onceki_kaynak": onceki["kaynak"],
        "eksik_donem": onceki["eksik_donem"],
        "belirsiz": onceki["belirsiz"],
        "bulunan_eski": onceki.get("bulunan_eski"),
        "sonraki_kesim": sonraki,
        "donem_baslangic": bas,
        "donem_bitis": secili,
        "planlanan_son_odeme": None,
        "banka_son_odeme": banka_son_odeme if banka_son_odeme is not None else (
            kayit.banka_son_odeme if kayit else None
        ),
        "version": int(kayit.version) if kayit else 0,
        "mesaj": _mesaj(onceki, bas, secili),
    }


def _mesaj(onceki: dict, bas: date | None, secili: date) -> str:
    if onceki["eksik_donem"]:
        eski = onceki.get("bulunan_eski")
        return (
            "Arada eksik ekstre dönemi var. "
            f"Bulunan daha eski kesim {eski:%d.%m.%Y} bu dönemin hemen öncesi sayılmadı. "
            "Eksik dönemin banka kesimini ayrıca girin."
        )
    if onceki["belirsiz"] or bas is None:
        return (
            "Önceki kesim tarihi bulunamadı. Banka ekstresindeki önceki kesim tarihini girin; "
            "dönem başlangıcı ertesi gün hesaplanacak."
        )
    return f"Dönem {bas:%d.%m.%Y} – {secili:%d.%m.%Y}. Başlangıç, önceki kesimin ertesi günüdür."


def rapor_kesim_katmani(
    kart_id: int,
    detay: dict,
    tum_donemler: list[dict],
    *,
    onizleme_kesim: date | None = None,
    onizleme_onceki: date | None = None,
    onizleme_son_odeme: date | None = None,
) -> dict:
    """Rapor satırlarını banka penceresine göre seçer. Kayıtlı ekstre toplamını değiştirmez."""
    mantiksal = detay.get("kesim_tarihi")
    if not isinstance(mantiksal, date):
        detay["kesim_katmani"] = None
        return detay
    kesimler = [d["kesim_tarihi"] for d in tum_donemler if isinstance(d.get("kesim_tarihi"), date)]
    try:
        from database.database import get_session as _oturum

        with _oturum() as session:
            ayarlar = ayarlari_oku(session, int(kart_id))
    except Exception:
        detay = dict(detay)
        detay["kesim_katmani"] = None
        return detay
    try:
        bilgi = katman_hazirla(
            mantiksal=mantiksal,
            donem_kesimleri=kesimler,
            ayarlar=ayarlar,
            banka_kesim=onizleme_kesim,
            onceki_referans=onizleme_onceki,
            banka_son_odeme=onizleme_son_odeme,
        )
    except KesimAyariHatasi as exc:
        bilgi = {
            "mantiksal_kesim": mantiksal,
            "planlanan_kesim": mantiksal,
            "kullanilan_kesim": onizleme_kesim or mantiksal,
            "kesim_kaynak": "onizleme",
            "onceki_kesim": onizleme_onceki,
            "onceki_kaynak": "kullanici" if onizleme_onceki else "yok",
            "belirsiz": onizleme_onceki is None,
            "eksik_donem": False,
            "donem_baslangic": donem_baslangici(onizleme_onceki),
            "donem_bitis": onizleme_kesim or mantiksal,
            "banka_son_odeme": onizleme_son_odeme,
            "mesaj": str(exc),
            "version": 0,
        }
    kayitli = detay.get("tl_tutar")
    detay = dict(detay)
    detay["planlanan_kesim"] = mantiksal
    detay["kesim_katmani"] = bilgi
    detay["kayitli_ekstre_toplami"] = kayitli
    if bilgi.get("banka_son_odeme"):
        detay["planlanan_son_odeme"] = detay.get("son_odeme_tarihi")
        detay["son_odeme_tarihi"] = bilgi["banka_son_odeme"]
    else:
        detay["planlanan_son_odeme"] = detay.get("son_odeme_tarihi")
    alternatif = bilgi["kesim_kaynak"] != "standart" or onizleme_kesim is not None
    if not alternatif:
        detay["gosterilen_kesim"] = mantiksal
        if bilgi.get("eksik_donem"):
            detay["kesim_uyari_mesaji"] = bilgi.get("mesaj")
        return detay
    if bilgi.get("belirsiz") or bilgi.get("donem_baslangic") is None:
        detay["kesim_uyari_mesaji"] = bilgi.get("mesaj")
        return detay
    # Belgelenmiş üyelik, banka penceresindeki sınır günüyle ezilmez.
    # 13.11 yansıması kasım kesimi 13.11 olsa da aralık üyesiyse kasım raporuna geri alınmaz.
    havuz = []
    for d in tum_donemler:
        havuz.extend(d.get("detay_satirlari") or [])
    uyeler = []
    pencere_disi = []
    for s in havuz:
        uye = s.get("ekstre_kesim_tarihi")
        if uye == mantiksal:
            uyeler.append(s)
        elif uye is None:
            pencere_disi.append(s)
    if uyeler or any(s.get("ekstre_kesim_tarihi") for s in havuz):
        icinde = uyeler
        belirsiz = pencere_disi
    else:
        icinde, belirsiz = satirlari_pencereye_al(
            havuz, bilgi["donem_baslangic"], bilgi["donem_bitis"]
        )
    eski = list(detay.get("detay_satirlari") or [])
    eski_idler = {s.get("taksit_id") for s in eski}
    yeni_idler = {s.get("taksit_id") for s in icinde}
    detay["detay_satirlari"] = icinde
    detay["gosterilen_kesim"] = bilgi["kullanilan_kesim"]
    detay["donem_baslangic"] = bilgi["donem_baslangic"]
    detay["donem_bitis"] = bilgi["donem_bitis"]
    detay["hesaplanan_donem_harcamasi"] = sum(
        (Decimal(str(s.get("tutar") or 0)) for s in icinde), SIFIR
    )
    detay["kesim_uyari_mesaji"] = bilgi.get("mesaj")
    detay["eklenen_satir"] = len(yeni_idler - eski_idler)
    detay["cikan_satir"] = len(eski_idler - yeni_idler)
    detay["tarihsiz_satir"] = len(belirsiz)
    if detay.get("odemeler"):
        detay["odeme_uyarisi"] = (
            "Bu ekstreye ödeme bağlı. Tarih değişikliğinin rapor tutarına etkisini inceleyin; "
            "ödeme tutarı ve dağılımı bu önizlemede değiştirilmedi."
        )
    return detay


def kaydet(
    kart_id: int,
    mantiksal_kesim: date,
    *,
    banka_kesim: date | None,
    onceki_referans: date | None,
    banka_son_odeme: date | None,
    donem_kesimleri: list[date],
    beklenen_version: int,
) -> KkEkstreKesimAyari:
    """Yalnız ayar satırı yazar. Ekstre, taksit ve ödeme oluşturmaz."""
    with get_session() as session:
        _sema()
        ayarlar = ayarlari_oku(session, int(kart_id))
        bilgi = katman_hazirla(
            mantiksal=mantiksal_kesim,
            donem_kesimleri=donem_kesimleri,
            ayarlar=ayarlar,
            banka_kesim=banka_kesim,
            onceki_referans=onceki_referans,
            banka_son_odeme=banka_son_odeme,
        )
        if banka_kesim is not None and bilgi.get("belirsiz"):
            raise KesimAyariHatasi(bilgi["mesaj"], "onceki_referans")
        row = ayarlar.get(mantiksal_kesim)
        mevcut = int(row.version) if row else 0
        if mevcut != int(beklenen_version):
            raise KesimAyariHatasi(
                "Bu dönemin kesim ayarı başka bir oturumda değişmiş. "
                "Ekranı yenileyip tarihi yeniden girin. Eski metin silinmedi.",
                "version",
            )
        if row is None:
            row = KkEkstreKesimAyari(
                kredi_karti_id=int(kart_id),
                mantiksal_kesim=mantiksal_kesim,
                version=1,
            )
            session.add(row)
        row.banka_kesim = banka_kesim
        row.onceki_referans = onceki_referans
        row.banka_son_odeme = banka_son_odeme
        row.version = mevcut + 1
        row.guncelleme = datetime.now()
        session.flush()
        session.refresh(row)
        return row


def standart_kullan(kart_id: int, mantiksal_kesim: date) -> None:
    """Yalnız bu dönemin alternatif tarihini kaldırır."""
    with get_session() as session:
        _sema()
        row = session.scalar(
            select(KkEkstreKesimAyari).where(
                KkEkstreKesimAyari.kredi_karti_id == int(kart_id),
                KkEkstreKesimAyari.mantiksal_kesim == mantiksal_kesim,
            )
        )
        if row is None:
            return
        row.banka_kesim = None
        row.banka_son_odeme = None
        row.version = int(row.version or 1) + 1
        row.guncelleme = datetime.now()
        session.flush()
