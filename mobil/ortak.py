from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from database.session_manager import oturum

TR = timezone(timedelta(hours=3), "Europe/Istanbul")


class Hata(Exception):
    def __init__(self, durum: int, kod: str, mesaj: str, detay=None):
        super().__init__(mesaj)
        self.durum = durum
        self.kod = kod
        self.mesaj = mesaj
        self.detay = detay


def simdi() -> datetime:
    return datetime.now(TR)


def bugun() -> date:
    return simdi().date()


def D(v) -> Decimal:
    if v is None or v == "":
        return Decimal("0")
    return Decimal(str(v))


def temiz(v):
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, float):
        return format(Decimal(str(v)), "f")
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): temiz(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [temiz(x) for x in v]
    if isinstance(v, (bytes, bytearray, memoryview)):
        raise TypeError("İkili veri JSON olarak gönderilemez.")
    return v


def json_metin(v) -> str:
    return json.dumps(temiz(v), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def ozet_hash(v) -> str:
    return hashlib.sha256(json_metin(v).encode("utf-8")).hexdigest()


YETKILER = {
    "stok": ("stok_goruntuleme",),
    "cari": ("cari_goruntuleme",),
    "satis": ("satis_goruntuleme", "satis_duzenleme"),
    "alis": ("alis_fatura_goruntuleme", "alis_goruntuleme"),
    "finans": ("finans_goruntuleme",),
    "kart": ("banka_kredi_goruntuleme",),
    "maliyet": ("maliyet_gorma",),
    "kar": ("kar_gorma",),
    "fiyat": ("satis_goruntuleme", "satis_duzenleme"),
    "fiyat_degistir": ("satis_fiyat_degistirme",),
    "siparis_yaz": ("satis_duzenleme", "yeni_kayit"),
    "tahsilat": ("finans_duzenleme",),
    "odeme": ("finans_duzenleme",),
    "satis_fatura_yaz": ("satis_duzenleme", "yeni_kayit"),
    "satis_fatura_onay": ("satis_duzenleme",),
    "alis_siparis": ("alis_siparis_goruntuleme", "alis_goruntuleme", "alis_siparis_duzenleme", "alis_duzenleme"),
    "alis_siparis_yaz": ("alis_siparis_duzenleme", "alis_duzenleme", "yeni_kayit"),
    "alis_fatura_yaz": ("alis_fatura_duzenleme", "alis_duzenleme", "yeni_kayit"),
    "alis_fatura_onay": ("alis_fatura_duzenleme", "alis_duzenleme"),
    "alis_fiyat": ("maliyet_gorma", "alis_fatura_duzenleme", "alis_siparis_duzenleme", "alis_duzenleme"),
    "satis_irsaliye": ("satis_goruntuleme", "satis_duzenleme"),
    "alis_irsaliye": ("alis_irsaliye_goruntuleme", "alis_irsaliye_duzenleme", "alis_goruntuleme"),
    "cari_yaz": ("cari_duzenleme", "yeni_kayit"),
    "pdf": ("yazdirma", "excel_pdf"),
    "yonetim": ("kullanici_yonetme", "sistem_ayarlari"),
}


def izin(ad: str) -> bool:
    if oturum.role_kod == "YONETICI":
        return True
    return any(k in oturum.permissions for k in YETKILER[ad])


def gerekli(*adlar: str) -> None:
    for ad in adlar:
        if not izin(ad):
            raise Hata(403, "yetkisiz", "Bu işlem için yetkiniz yok.")


def kimlik(v, ad="Kimlik") -> int:
    if isinstance(v, bool):
        raise Hata(400, "gecersiz", f"{ad} geçersiz.")
    s = str(v if v is not None else "").strip()
    if not re.fullmatch(r"[0-9]{1,12}", s) or int(s) <= 0:
        raise Hata(400, "gecersiz", f"{ad} geçersiz.")
    return int(s)


def sayi(v, ad="Tutar", *, minimum=Decimal("0"), maximum=Decimal("100000000000"), olcek=6) -> Decimal:
    """API ondalıkları nokta ayraçlı metindir: '1234.5600'."""
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        raise Hata(400, "gecersiz", f"{ad} ondalık metin olarak gönderilmelidir.")
    s = str(v).strip()
    if not re.fullmatch(r"-?[0-9]{1,15}(\.[0-9]{1,10})?", s):
        raise Hata(400, "gecersiz", f"{ad} geçersiz.")
    try:
        d = Decimal(s)
    except InvalidOperation as exc:
        raise Hata(400, "gecersiz", f"{ad} geçersiz.") from exc
    if d < minimum or d > maximum:
        raise Hata(400, "gecersiz", f"{ad} izin verilen aralığın dışında.")
    if d != d.quantize(Decimal(1).scaleb(-olcek)):
        raise Hata(400, "gecersiz", f"{ad} en fazla {olcek} ondalık basamak içerebilir.")
    return d


def tarih(v, ad="Tarih") -> date:
    try:
        return date.fromisoformat(str(v))
    except (TypeError, ValueError) as exc:
        raise Hata(400, "gecersiz", f"{ad} geçersiz.") from exc


def metin(v, ad="Alan", sinir=500) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise Hata(400, "gecersiz", f"{ad} metin olmalıdır.")
    if len(v) > sinir:
        raise Hata(400, "gecersiz", f"{ad} çok uzun.")
    return v.strip()


def alanlar(v: dict, izinli) -> None:
    if not isinstance(v, dict):
        raise Hata(400, "gecersiz", "İstek içeriği geçersiz.")
    fazla = set(v) - set(izinli)
    if fazla:
        raise Hata(400, "gecersiz_alan", "İzin verilmeyen alan: " + ", ".join(sorted(fazla)))


def pb(v) -> str:
    s = str(v or "TRY").upper()
    return "TRY" if s in ("TL", "TRY", "YTL") else s


def norm(v) -> str:
    return str(v or "").translate(str.maketrans("İIıŞşĞğÜüÖöÇç", "iiissgguuoocc")).lower()


def sayfalama(q: dict) -> tuple[int, int]:
    sayfa = kimlik(q.get("sayfa") or 1, "Sayfa")
    adet = kimlik(q.get("adet") or 20, "Sayfa boyutu")
    if adet > 100:
        raise Hata(400, "gecersiz", "Sayfa boyutu en fazla 100 olabilir.")
    return sayfa, adet


def aralik(q: dict):
    bas = tarih(q["bas"], "Başlangıç tarihi") if q.get("bas") else None
    son = tarih(q["son"], "Bitiş tarihi") if q.get("son") else None
    if bas and son and bas > son:
        raise Hata(400, "gecersiz", "Başlangıç tarihi bitiş tarihinden sonra olamaz.")
    return bas, son


def tarih_filtre(sorgu, kolon, q):
    bas, son = aralik(q)
    if bas:
        sorgu = sorgu.where(kolon >= bas)
    if son:
        sorgu = sorgu.where(kolon <= son)
    return sorgu


def sayfa_listesi(liste: list, q: dict) -> dict:
    sayfa, adet = sayfalama(q)
    bas = (sayfa - 1) * adet
    return {
        "kayitlar": liste[bas : bas + adet],
        "toplam": len(liste),
        "sayfa": sayfa,
        "devam": bas + adet < len(liste),
    }


def sayfa_sorgu(s, sorgu, q, donustur) -> dict:
    from sqlalchemy import func, select

    sayfa, adet = sayfalama(q)
    toplam = s.scalar(select(func.count()).select_from(sorgu.order_by(None).subquery())) or 0
    kayitlar = list(s.scalars(sorgu.offset((sayfa - 1) * adet).limit(adet)).all())
    return {
        "kayitlar": [donustur(k) for k in kayitlar],
        "toplam": toplam,
        "sayfa": sayfa,
        "devam": sayfa * adet < toplam,
    }


def sec(obj, *adlar) -> dict:
    return {a: getattr(obj, a, None) for a in adlar}


# İstek bağlamında sunucu yapılandırmasından gelen kapsam sınırları.
import contextvars

kapsam = contextvars.ContextVar("mobil_kapsam", default=None)


def depo_izinli(depo_id) -> bool:
    k = kapsam.get() or {}
    izinli = k.get("depolar")
    return izinli is None or int(depo_id) in {int(x) for x in izinli}


def sube_izinli(sube_id) -> bool:
    k = kapsam.get() or {}
    izinli = k.get("subeler")
    if izinli is None:
        return True
    return sube_id is not None and int(sube_id) in {int(x) for x in izinli}


def hesap_izinli(hesap_id) -> bool:
    k = kapsam.get() or {}
    izinli = k.get("hesaplar")
    return izinli is None or int(hesap_id) in {int(x) for x in izinli}
