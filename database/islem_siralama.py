"""İşlem listeleri için ortak tarih/saat görünüm sırası.

Yalnız yeni bir liste döner; kaynak liste ve hesap sırası değişmez.
"""
from __future__ import annotations

from datetime import date, datetime, time
from functools import lru_cache

from database.islem_saati import ISTANBUL, saat_sec

ZAMAN_KOLONLARI = frozenset({"tarih", "saat", "islem_saati", "fatura_tarihi", "iade_tarihi"})


def gun_coz(deger) -> date | None:
    if isinstance(deger, datetime):
        if deger.tzinfo is not None:
            deger = deger.astimezone(ISTANBUL)
        return deger.date()
    if isinstance(deger, date):
        return None if deger == date.min else deger
    if isinstance(deger, str) and deger.strip():
        metin = deger.strip()
        for bicim in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(metin[:10], bicim).date()
            except ValueError:
                continue
    return None


@lru_cache(maxsize=4096)
def _metin_saniye(metin: str) -> int | None:
    saat = saat_sec(metin)
    if not saat:
        return None
    p = [int(x) for x in saat.split(":")]
    return p[0] * 3600 + p[1] * 60 + (p[2] if len(p) > 2 else 0)


def saniye_coz(deger) -> float | None:
    """Gün içindeki saniye. Bilinmeyen veya çözülemeyen saat None; gerçek 00:00 sıfırdır."""
    if deger is None or deger == "":
        return None
    if isinstance(deger, datetime):
        if deger.tzinfo is not None:
            deger = deger.astimezone(ISTANBUL)
        deger = deger.time()
    if isinstance(deger, time):
        return deger.hour * 3600 + deger.minute * 60 + deger.second + deger.microsecond / 1_000_000
    return _metin_saniye(str(deger).strip())


def _kimlik(deger) -> tuple:
    if deger is None or deger == "":
        return (3, 0, "", ())
    if isinstance(deger, (tuple, list)):
        return (1, 0, "", tuple(_kimlik(x) for x in deger))
    try:
        return (0, -int(deger), "", ())
    except (TypeError, ValueError):
        return (2, 0, str(deger), ())


def zaman_anahtari(tarih, saat, *, kaynak="", kimlik=None, alt_kimlik=None, azalan: bool = True) -> tuple:
    """Tarih, aynı gün içinde saat; bilinmeyen saat ve tarih her yönde sonda."""
    gun = gun_coz(tarih)
    sn = saniye_coz(saat) if gun is not None else None
    yon = -1 if azalan else 1
    return (
        (1, 0) if gun is None else (0, yon * gun.toordinal()),
        (1, 0) if sn is None else (0, yon * sn),
        str(kaynak or ""),
        _kimlik(kimlik),
        _kimlik(alt_kimlik),
    )


def zaman_sirala(kayitlar, tarih, saat, kimlik, *, kaynak=None, alt_kimlik=None, azalan: bool = True) -> list:
    """Görünüme özel sıralanmış yeni liste."""
    def anahtar(k):
        return zaman_anahtari(
            tarih(k), saat(k),
            kaynak=kaynak(k) if kaynak else "",
            kimlik=kimlik(k),
            alt_kimlik=alt_kimlik(k) if alt_kimlik else None,
            azalan=azalan,
        )

    return sorted(kayitlar, key=anahtar)


def _al(k, ad):
    return k.get(ad) if isinstance(k, dict) else getattr(k, ad, None)


def kayitlari_sirala(kayitlar, *, tarih="tarih", saat="islem_saati", kimlik="id", kaynak=None,
                     alt_kimlik=None, azalan: bool = True) -> list:
    """Alan adlarıyla sıralama; sözlük veya nesne kabul eder."""
    return zaman_sirala(
        kayitlar, lambda k: _al(k, tarih), lambda k: _al(k, saat), lambda k: _al(k, kimlik),
        kaynak=(lambda k: _al(k, kaynak)) if kaynak else None,
        alt_kimlik=(lambda k: _al(k, alt_kimlik)) if alt_kimlik else None,
        azalan=azalan,
    )


def kalem_kimligi(k: dict) -> tuple:
    """Giriş paneli ayrıntı kaleminin (kaynak türü, kimlik, alt kimlik) değeri."""
    odeme = k.get("odeme_kimligi")
    if odeme:
        dagitim = k.get("odeme_dagitim_kimligi")
        return (str(odeme[0]), odeme[1], dagitim[1] if dagitim else None)
    sira = k.get("sira_kimligi")
    if sira:
        return (str(sira[0]), sira[1], None)
    if k.get("belge_id"):
        return (str(k.get("belge_turu") or k.get("tur") or ""), k["belge_id"], None)
    if k.get("fis_id"):
        return (str(k.get("fis_tur") or "fis"), k["fis_id"], None)
    if k.get("id"):
        return (str(k.get("belge_turu") or ""), k["id"], None)
    return ("~", None, None)


def kalemleri_sirala(kalemler, *, azalan: bool = True) -> list:
    def anahtar(k):
        kaynak, kimlik, alt = kalem_kimligi(k)
        return zaman_anahtari(k.get("tarih"), k.get("islem_saati"), kaynak=kaynak, kimlik=kimlik,
                              alt_kimlik=alt, azalan=azalan)

    return sorted(kalemler, key=anahtar)


def sonraki_siralama(mevcut, kolon: str, zaman_kolonlari=ZAMAN_KOLONLARI) -> tuple[str, bool]:
    """Başlık tıklaması. Tarih ve saat tek sıra gibi davranır; dönüşte en yeni üstte."""
    if kolon in zaman_kolonlari:
        if not mevcut:
            return (kolon, False)
        if mevcut[0] in zaman_kolonlari:
            return (kolon, not mevcut[1])
        return (kolon, True)
    if mevcut and mevcut[0] == kolon:
        return (kolon, not mevcut[1])
    return (kolon, False)


def zaman_yonu(siralama) -> bool | None:
    """(kolon, azalan) seçiminden zaman yönü. None: kullanıcı başka sütun seçmiş."""
    if not siralama:
        return True
    kolon, azalan = siralama[0], siralama[1]
    if kolon in ZAMAN_KOLONLARI:
        return bool(azalan)
    return None


def sinirli_hareketler(hesap_id=None, hesap_turu=None, limit=500) -> tuple[list, dict]:
    """En yeni `limit` finans hareketi. Sınır gününün tamamı sıralanıp sonra kesilir."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from database.database import get_session
    from database.finans_service import FinansService
    from database.finans_zaman_service import hareket_zamanlari
    from database.models.finans import FinansHareketi, FinansHesabi

    hareketler = list(FinansService.hareketler(hesap_id=hesap_id, hesap_turu=hesap_turu, limit=limit))
    with get_session() as s:
        if limit and len(hareketler) >= limit and hareketler[-1].tarih is not None:
            var = {int(h.id) for h in hareketler}
            q = (select(FinansHareketi).options(selectinload(FinansHareketi.hesap))
                 .where(FinansHareketi.tarih == hareketler[-1].tarih))
            if hesap_id:
                q = q.where(FinansHareketi.hesap_id == int(hesap_id))
            elif hesap_turu:
                q = q.join(FinansHesabi).where(FinansHesabi.hesap_turu == hesap_turu)
            hareketler.extend(h for h in s.scalars(q).all() if int(h.id) not in var)
        zamanlar = hareket_zamanlari(s, hareketler)
    sirali = zaman_sirala(
        hareketler, lambda h: h.tarih,
        lambda h: (zamanlar.get(int(h.id)) or {}).get("islem_saati"), lambda h: h.id)
    return (sirali[:limit] if limit else sirali), zamanlar


def hareket_listesi(hesap_id, limit) -> list:
    """Saat okunamazsa tarih ve kimlikle sıralı liste."""
    from database.finans_service import FinansService

    try:
        return sinirli_hareketler(hesap_id=hesap_id, limit=limit)[0]
    except Exception:  # noqa: BLE001
        return kayitlari_sirala(FinansService.hareketler(hesap_id=hesap_id, limit=limit))


def fis_listesi(listele, limit: int = 300, tablo: str | None = None) -> list:
    """Tarih azalan sınırlı finans fiş listesini işlem saatiyle sıralar."""
    from sqlalchemy import select

    from database.database import get_session
    from database.finans_zaman_service import hareket_zamanlari
    from database.models.finans import FinansHareketi

    boyut = limit
    kayitlar = list(listele(boyut))
    while len(kayitlar) >= boyut and kayitlar[-1]["tarih"] == kayitlar[limit - 1]["tarih"]:
        boyut *= 2
        kayitlar = list(listele(boyut))
    ids = [int(k["id"]) for k in kayitlar if k.get("id")]
    if tablo:
        saatler = olay_saatleri(tablo, ids)
        return zaman_sirala(kayitlar, lambda k: k["tarih"], lambda k: saatler.get(int(k.get("id") or 0)),
                            lambda k: k.get("id"))[:limit]
    zamanlar = {}
    try:
        with get_session() as s:
            hareketler = []
            for i in range(0, len(ids), 800):
                hareketler.extend(s.scalars(select(FinansHareketi).where(FinansHareketi.id.in_(ids[i:i + 800]))))
            zamanlar = hareket_zamanlari(s, hareketler)
    except Exception:  # noqa: BLE001
        zamanlar = {}
    sirali = zaman_sirala(kayitlar, lambda k: k["tarih"],
                          lambda k: (zamanlar.get(int(k.get("id") or 0)) or {}).get("islem_saati"),
                          lambda k: k.get("id"))
    return sirali[:limit]


def sinir_gunuyle(yukle, limit, tarih, kimlik) -> list:
    """Tarih azalan sınırlı kaynağı, kesildiği günün tamamını içerecek biçimde okur."""
    kayitlar = list(yukle(None))
    if limit and len(kayitlar) >= limit:
        gun = tarih(kayitlar[-1])
        if gun is not None:
            var = {kimlik(k) for k in kayitlar}
            kayitlar.extend(k for k in yukle(gun) if kimlik(k) not in var)
    return kayitlar


def sinirli_liste(yukle, limit, tarih, kimlik, saat_bul) -> tuple[list, dict]:
    """Tarih azalan sınırlı sorguyu sınır gününün tamamıyla sıralayıp `limit` kadar döner.

    yukle(gun=None) -> kayıtlar. saat_bul(kimlikler) -> {kimlik: saat}.
    """
    kayitlar = sinir_gunuyle(yukle, limit, tarih, kimlik)
    saatler = saat_bul([kimlik(k) for k in kayitlar])
    sirali = zaman_sirala(kayitlar, tarih, lambda k: saatler.get(kimlik(k)), kimlik)
    return (sirali[:limit] if limit else sirali), saatler


def belgeleri_sirala(kayitlar, tablo: str, belge=lambda k: k, *, azalan: bool = True) -> list:
    """OLAYLAR tablosundaki belgeleri kendi işlem tarihi ve saatiyle sıralar."""
    from database.olay_zaman_service import OLAYLAR

    _no, tarih_alan, saat_alan = OLAYLAR[tablo]
    kayitlar = list(kayitlar)
    if saat_alan:
        saat = lambda k: getattr(belge(k), saat_alan, None)  # noqa: E731
    else:
        saatler = olay_saatleri(tablo, [belge(k).id for k in kayitlar])
        saat = lambda k: saatler.get(int(belge(k).id))  # noqa: E731
    return zaman_sirala(kayitlar, lambda k: getattr(belge(k), tarih_alan, None), saat,
                        lambda k: belge(k).id, azalan=azalan)


def tablo_saatleri(tablo: str, idler) -> dict[int, str]:
    """OLAYLAR tablosundaki belgelerin işlem saati. Salt okunur."""
    from sqlalchemy import select

    from database.database import Base, get_session
    from database.olay_zaman_service import OLAYLAR

    saat_alan = OLAYLAR[tablo][2]
    if not saat_alan:
        return olay_saatleri(tablo, idler)
    idler = sorted({int(i) for i in idler if i is not None})
    sonuc: dict[int, str] = {}
    if not idler:
        return sonuc
    t = Base.metadata.tables[tablo]
    try:
        with get_session() as s:
            for i in range(0, len(idler), 800):
                for kid, saat in s.execute(select(t.c.id, t.c[saat_alan]).where(t.c.id.in_(idler[i:i + 800]))):
                    deger = saat_sec(saat)
                    if deger:
                        sonuc[int(kid)] = deger
    except Exception:  # noqa: BLE001
        return {}
    return sonuc


def olay_saatleri(tablo: str, idler) -> dict[int, str]:
    """Kendi saat sütunu olmayan belgeler için yan tablodaki işlem saati. Salt okunur."""
    from sqlalchemy import select

    from database.database import get_session
    from database.olay_zaman_service import _T, tablo_var

    idler = sorted({int(i) for i in idler if i is not None})
    sonuc: dict[int, str] = {}
    if not idler:
        return sonuc
    try:
        with get_session() as s:
            conn = s.connection()
            if not tablo_var(conn):
                return sonuc
            for i in range(0, len(idler), 800):
                for kid, saat in conn.execute(
                    select(_T.c.kayit_id, _T.c.islem_saati).where(
                        _T.c.tablo == tablo, _T.c.kayit_id.in_(idler[i:i + 800]), _T.c.islem_saati.is_not(None))
                ):
                    deger = saat_sec(saat)
                    if deger:
                        sonuc[int(kid)] = deger
    except Exception:  # noqa: BLE001
        return {}
    return sonuc


def defter_sirala(kayitlar, *, tarih="tarih", belge_no="belge_no", kimlik="id", kaynak=None, alt_kimlik=None) -> list:
    """Kendi saati olmayan defter satırlarını kaynak belgenin aynı günkü işlem saatiyle sıralar."""
    from database.database import get_session
    from database.olay_zaman_service import defter_saatlerini_ekle

    kayitlar = list(kayitlar)
    kopya = [{"tarih": _al(k, tarih), "belge_no": _al(k, belge_no)} for k in kayitlar]
    try:
        with get_session() as s:
            defter_saatlerini_ekle(s, kopya)
    except Exception:  # noqa: BLE001
        pass
    saatler = {id(k): c.get("islem_saati") for k, c in zip(kayitlar, kopya)}
    return zaman_sirala(
        kayitlar, lambda k: _al(k, tarih), lambda k: saatler.get(id(k)), lambda k: _al(k, kimlik),
        kaynak=(lambda k: _al(k, kaynak)) if kaynak else None,
        alt_kimlik=(lambda k: _al(k, alt_kimlik)) if alt_kimlik else None)


def hizmet_hareketleri(hizmet_id, limit: int = 300) -> list:
    """Hizmet kartı hareketleri; sınır gününün tamamı sıralanıp sonra kesilir."""
    from sqlalchemy import select

    from database.database import get_session
    from database.hizmet_service import HizmetService
    from database.models.hizmet import HizmetHareketi

    def yukle(gun):
        if gun is None:
            return HizmetService.hareketler(hizmet_id, limit=limit)
        with get_session() as s:
            return list(s.scalars(select(HizmetHareketi).where(
                HizmetHareketi.hizmet_id == int(hizmet_id), HizmetHareketi.tarih == gun)))

    return defter_sirala(sinir_gunuyle(yukle, limit, lambda h: h.tarih, lambda h: h.id))[:limit]


def fon_hareketleri(limit: int = 500, **filtre) -> list:
    """Fon hareketlerini kaynak faturanın işlem saatiyle sıralar."""
    from database.fon_service import KAYNAK_SATIS, FonService

    def yukle(gun):
        if gun is None:
            return FonService.hareket_listesi(sayfa_boyu=limit, **filtre)
        return FonService.hareket_listesi(sayfa_boyu=1_000_000, **{**filtre, "baslangic": gun, "bitis": gun})

    kayitlar = sinir_gunuyle(yukle, limit, lambda h: h["tarih"], lambda h: h["id"])
    saatler = {}
    for tablo, satis in (("satis_faturalari", True), ("satis_iade_faturalari", False)):
        ids = [h["belge_id"] for h in kayitlar if (h["kaynak_turu"] == KAYNAK_SATIS) is satis]
        for kid, saat in tablo_saatleri(tablo, ids).items():
            saatler[(satis, kid)] = saat
    return zaman_sirala(
        kayitlar, lambda h: h["tarih"],
        lambda h: saatler.get((h["kaynak_turu"] == KAYNAK_SATIS, h["belge_id"])),
        lambda h: h["belge_id"], kaynak=lambda h: h["kaynak_turu"], alt_kimlik=lambda h: h["id"])[:limit]


def kaynakli_sirala(kayitlar, kaynak_bul, *, saatler=None, azalan: bool = True) -> list:
    """Kaynak evrakı {modul, id} ile bağlı ayrıntı satırlarını sıralar.

    saatler: satır sırası → işlem saati. Verilmezse kaynak evraktan okunur.
    """
    kayitlar = list(kayitlar)
    baglar = [kaynak_bul(k) or {} for k in kayitlar]
    if saatler is None:
        from database.kar_zarar_tablo_service import ayrinti_saatleri

        try:
            saatler = ayrinti_saatleri([{"ac": b} for b in baglar])
        except Exception:  # noqa: BLE001
            saatler = {}

    def kimlik(i):
        return baglar[i].get("id") or kayitlar[i].get("belge_no")

    def tur(i):
        k = kayitlar[i]
        return baglar[i].get("modul") or "~" + str(k.get("belge_turu") or k.get("evrak_turu") or k.get("kaynak") or "")

    def alt(i):
        k = kayitlar[i]
        return k.get("satir_id") or (str(k.get("hesap") or ""), str(k.get("tutar", k.get("katki", k.get("net")))))

    sira = zaman_sirala(range(len(kayitlar)), lambda i: kayitlar[i].get("tarih"), saatler.get, kimlik,
                        kaynak=tur, alt_kimlik=alt, azalan=azalan)
    return [kayitlar[i] for i in sira]
