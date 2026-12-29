"""Kredi taksidi, ödemesi ve bağlı giderine ekranlardan ortak erişim.

Yeni bir ödeme veya bakiye sistemi değildir. Kaynak kimliğini çözer, formun
açıldığı andaki firma/kredi/taksit/ödeme bağlamını sabitler ve kayıt anında
mevcut servislerin kendi işlemi içinde yeniden doğrular.
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, inspect, or_, select

from database.banka_kredi_service import (
    ACIK_TAKSIT_DURUMLARI,
    ALAN_ETIKET,
    BILESEN_ALANLARI,
    GIDER_ALANLARI,
    HAREKET_ANAPARA_IPTAL,
    HAREKET_ANAPARA_ODEME,
    HAREKET_ODEME_IPTAL,
    HAREKET_TAKSIT_ODEME,
    SIFIR,
    BankaKrediService,
)
from database.database import get_session
from database.models.finans import (
    BankaKarti,
    BankaKrediOdeme,
    BankaKredisi,
    BankaKrediTaksit,
    FinansHareketi,
    FinansHesabi,
    GiderFisi,
)

KREDI_HAREKET_TURLERI = frozenset({
    HAREKET_TAKSIT_ODEME, HAREKET_ANAPARA_ODEME, HAREKET_ODEME_IPTAL, HAREKET_ANAPARA_IPTAL,
})
KAPALI_PLAN = ("IPTAL", "YAPILANDIRILDI", "ERKEN_KAPATILDI")

ODEME_YETKI = ("banka_kredi_odeme", "finans_duzenleme")
PLAN_YETKI = ("banka_kredi_duzenleme", "finans_duzenleme", "banka_kredi_odeme")
OKUMA_YETKI = (
    "banka_kredi_goruntuleme", "finans_goruntuleme", "finans_duzenleme",
    "banka_kredi_odeme", "banka_kredi_rapor", "odeme_durumu_goruntuleme",
)

_BAGLAM: contextvars.ContextVar = contextvars.ContextVar("kredi_kayit_baglami", default=None)


class KrediBaglantiHatasi(ValueError):
    """Kaynak kimliği yok, değişmiş veya çelişkili."""


def _d(v) -> Decimal:
    return BankaKrediService._d(v or 0)


def _pb(v) -> str:
    p = (v or "TRY").strip().upper()
    return "TRY" if p in ("TL", "YTL") else p


def _surum(o) -> int:
    return int(getattr(o, "kayit_surum", None) or 1)


def firma_kimligi(session=None) -> str:
    from database.session_manager import oturum

    if session is None:
        with get_session() as s:
            return firma_kimligi(s)
    url = session.get_bind().url
    return (
        f"{getattr(oturum, 'company_id', None)}|{getattr(oturum, 'db_path', None) or ''}|"
        f"{url.get_backend_name()}|{url.host or ''}|{url.database or ''}"
    )


def yetkiler() -> dict:
    from database.access import yetki_var

    return {
        "okuma": yetki_var(*OKUMA_YETKI),
        "odeme": yetki_var(*ODEME_YETKI),
        "plan": yetki_var(*PLAN_YETKI),
        "iptal": yetki_var("banka_kredi_odeme_iptal") or (yetki_var("finans_duzenleme") and yetki_var("iptal")),
    }


def _okuma_izni() -> None:
    BankaKrediService._izin(*OKUMA_YETKI, yazma=False, mesaj="Kredi kayıtlarını görüntüleme yetkiniz yok.")


@dataclass(frozen=True)
class KrediBaglami:
    firma: str
    kredi_id: int
    taksit_id: int | None = None
    odeme_id: int | None = None
    gider_id: int | None = None
    hareket_id: int | None = None
    para_birimi: str = "TRY"
    taksit_surum: int | None = None
    odeme_surum: int | None = None
    kalan: Decimal | None = None


def gecerli_odeme_mi(o) -> bool:
    return (o.durum or "").upper() == "AKTIF" and (o.odeme_turu or "").upper() != "IPTAL"


def _taksit(session, taksit_id, kredi_id=None):
    t = session.get(BankaKrediTaksit, int(taksit_id)) if taksit_id else None
    if t is None:
        raise KrediBaglantiHatasi("Kaynak taksit bulunamadı. Başka taksit açılmadı; listeyi yenileyin.")
    if kredi_id is not None and int(t.kredi_id) != int(kredi_id):
        raise KrediBaglantiHatasi("Taksit seçilen krediye ait değil. Başka kayıt açılmadı.")
    k = session.get(BankaKredisi, int(t.kredi_id))
    if k is None:
        raise KrediBaglantiHatasi("Taksidin bağlı olduğu kredi bulunamadı.")
    return t, k


def _odeme(session, odeme_id):
    o = session.get(BankaKrediOdeme, int(odeme_id)) if odeme_id else None
    if o is None:
        raise KrediBaglantiHatasi("Kaynak kredi ödemesi bulunamadı. Başka ödeme açılmadı.")
    return o


def _kalan(session, t) -> Decimal:
    plan = BankaKrediService.taksit_bilesenleri(t)
    odenen = BankaKrediService._odenen_bilesenler(session, t.id)
    return sum((max(SIFIR, plan[a] - odenen[a]) for a in BILESEN_ALANLARI), SIFIR)


def baglam_al(*, taksit_id=None, kredi_id=None, odeme_id=None, gider_id=None, hareket_id=None,
              firma: str | None = None) -> KrediBaglami:
    """İşleme basıldığı andaki kaynağı doğrulayıp sabitler."""
    _okuma_izni()
    with get_session() as s:
        aktif = firma_kimligi(s)
        if firma is not None and firma != aktif:
            raise KrediBaglantiHatasi("Aktif firma değişti. Listeyi yeniden açın.")
        o = None
        if odeme_id:
            o = _odeme(s, odeme_id)
            if kredi_id is not None and int(o.kredi_id) != int(kredi_id):
                raise KrediBaglantiHatasi("Ödeme seçilen krediye ait değil.")
            if taksit_id is not None and (o.taksit_id is None or int(o.taksit_id) != int(taksit_id)):
                raise KrediBaglantiHatasi("Ödeme seçilen takside bağlı değil.")
            kredi_id = int(o.kredi_id)
            taksit_id = int(o.taksit_id) if o.taksit_id else None
        t = None
        if taksit_id:
            t, k = _taksit(s, taksit_id, kredi_id)
        else:
            k = s.get(BankaKredisi, int(kredi_id)) if kredi_id else None
            if k is None:
                raise KrediBaglantiHatasi("Kaynak kredi bulunamadı. Başka kayıt açılmadı.")
        if gider_id:
            f = s.get(GiderFisi, int(gider_id))
            if f is None:
                raise KrediBaglantiHatasi("Kaynak gider fişi bulunamadı.")
            if o is not None and (f.bagli_belge_no or "") != o.odeme_belge_no and f.belge_no != o.gider_belge_no:
                raise KrediBaglantiHatasi("Gider fişi bu ödemeye bağlı değil.")
            if f.kaynak_kredi_id and int(f.kaynak_kredi_id) != int(k.id):
                raise KrediBaglantiHatasi("Gider fişi başka bir krediye bağlı.")
        if hareket_id and o is not None:
            h = s.get(FinansHareketi, int(hareket_id))
            if h is None or not _hareket_odemeye_ait(s, h, o):
                raise KrediBaglantiHatasi("Seçilen banka/kasa hareketi bu ödemeye bağlı değil.")
        return KrediBaglami(
            firma=aktif,
            kredi_id=int(k.id),
            taksit_id=int(t.id) if t is not None else None,
            odeme_id=int(o.id) if o is not None else None,
            gider_id=int(gider_id) if gider_id else None,
            hareket_id=int(hareket_id) if hareket_id else None,
            para_birimi=_pb(k.para_birimi),
            taksit_surum=_surum(t) if t is not None else None,
            odeme_surum=_surum(o) if o is not None else None,
            kalan=_kalan(s, t) if t is not None else None,
        )


def taksit_baglami(b: KrediBaglami) -> KrediBaglami:
    if not b.taksit_id:
        raise KrediBaglantiHatasi("Bu kayıt belirli bir takside bağlı değil.")
    return baglam_al(taksit_id=b.taksit_id, kredi_id=b.kredi_id, firma=b.firma)


def odeme_baglami(b: KrediBaglami, odeme_id: int, gider_id=None) -> KrediBaglami:
    return baglam_al(
        odeme_id=odeme_id, kredi_id=b.kredi_id, taksit_id=b.taksit_id,
        gider_id=gider_id, firma=b.firma,
    )


@contextmanager
def kayit_baglami(b: KrediBaglami | None):
    """Mevcut servis çağrısı sırasında kayıt bağlamını etkinleştirir."""
    jeton = _BAGLAM.set(b)
    try:
        yield b
    finally:
        _BAGLAM.reset(jeton)


def kayit_dogrula(session, *, taksit=None, odeme=None, kredi=None) -> None:
    """Servis işlemi içinde çağrılır. Bağlam yoksa eski çağrılar etkilenmez."""
    b = _BAGLAM.get()
    if b is None:
        return
    if firma_kimligi(session) != b.firma:
        raise KrediBaglantiHatasi("Aktif firma değişti. Bu form kaydedilmedi; kaydı yeniden açın.")
    if odeme is not None:
        if b.odeme_id is None or int(odeme.id) != b.odeme_id:
            raise KrediBaglantiHatasi("Kaydedilmek istenen ödeme formun açıldığı ödeme değil.")
        if int(odeme.kredi_id) != b.kredi_id or (odeme.taksit_id or None) != b.taksit_id:
            raise KrediBaglantiHatasi("Ödemenin kredi/taksit bağlantısı değişti. Kaydı yeniden açın.")
        if b.odeme_surum is not None and _surum(odeme) != b.odeme_surum:
            raise KrediBaglantiHatasi("Ödeme başka bir işlemle değişti. Güncel kaydı yeniden açın.")
    if taksit is not None:
        if b.taksit_id is None or int(taksit.id) != b.taksit_id or int(taksit.kredi_id) != b.kredi_id:
            raise KrediBaglantiHatasi("Kaydedilmek istenen taksit formun açıldığı taksit değil.")
        if b.taksit_surum is not None and _surum(taksit) != b.taksit_surum:
            raise KrediBaglantiHatasi("Taksit başka bir işlemle değişti. Güncel masraf ve kalan tutarı yenileyin.")
        if b.kalan is not None and _kalan(session, taksit) != b.kalan:
            raise KrediBaglantiHatasi("Taksidin kalan tutarı değişti. Güncel kaydı yeniden açın.")
    kredi = kredi or session.get(BankaKredisi, b.kredi_id)
    if kredi is None or int(kredi.id) != b.kredi_id:
        raise KrediBaglantiHatasi("Kaynak kredi değişti. Kaydı yeniden açın.")
    if _pb(kredi.para_birimi) != b.para_birimi:
        raise KrediBaglantiHatasi("Kredinin para birimi değişti. Kaydı yeniden açın.")


def kilitle(session, model, kayit_id):
    """Kayıt satırını kilitleyip güncel halini okur."""
    return session.scalar(
        select(model).where(model.id == int(kayit_id)).with_for_update().execution_options(populate_existing=True)
    )


def baglam_firmasi_kontrol(session=None) -> None:
    b = _BAGLAM.get()
    if b is not None and firma_kimligi(session) != b.firma:
        raise KrediBaglantiHatasi("Aktif firma değişti. Bu form kaydedilmedi; kaydı yeniden açın.")


def firma_kontrol(b: KrediBaglami) -> None:
    if firma_kimligi() != b.firma:
        raise KrediBaglantiHatasi("Aktif firma değişti. Kaydı yeniden açın.")


# ------------------------------------------------------------------ okuma

def _hareket_odemeye_ait(s, h, o) -> bool:
    if o.banka_hareket_id and int(h.id) == int(o.banka_hareket_id):
        return True
    no = (h.belge_no or "").strip()
    if no and no == o.odeme_belge_no:
        return True
    if o.banka_hareket_id:
        ana = s.get(FinansHareketi, int(o.banka_hareket_id))
        return bool(ana is not None and no and (ana.belge_no or "").strip() == no
                    and (h.hareket_turu or "") == (ana.hareket_turu or ""))
    return False


def paylasilan_odemeler(s, o) -> list:
    """Aynı banka/kasa çıkışına bağlı geçerli ödeme payları."""
    if not o.banka_hareket_id or not gecerli_odeme_mi(o):
        return [o]
    grup = [
        x for x in s.scalars(
            select(BankaKrediOdeme).where(BankaKrediOdeme.banka_hareket_id == int(o.banka_hareket_id))
            .order_by(BankaKrediOdeme.id)
        ).all() if gecerli_odeme_mi(x)
    ]
    return grup or [o]


def odeme_bacaklari(s, o) -> list:
    """Ödemenin banka/kasa çıkış bacakları. Anapara karşı kaydı bacak sayılmaz."""
    if not o.banka_hareket_id:
        return []
    ana = s.get(FinansHareketi, int(o.banka_hareket_id))
    if ana is None:
        return []
    no = (ana.belge_no or "").strip()
    if not no or (ana.hareket_turu or "") != HAREKET_TAKSIT_ODEME:
        return [ana]
    bacaklar = list(s.scalars(
        select(FinansHareketi).where(
            FinansHareketi.belge_no == no, FinansHareketi.hareket_turu == ana.hareket_turu,
        ).order_by(FinansHareketi.id)
    ).all())
    return bacaklar or [ana]


def _giderler(s, o, *, iptal_dahil=False) -> list:
    kosul = [GiderFisi.bagli_belge_no == o.odeme_belge_no]
    if o.gider_belge_no:
        kosul.append(GiderFisi.belge_no == o.gider_belge_no)
    out = []
    for f in s.scalars(select(GiderFisi).where(or_(*kosul)).order_by(GiderFisi.id)).all():
        if f.kaynak_kredi_id and int(f.kaynak_kredi_id) != int(o.kredi_id):
            continue
        if not iptal_dahil and (f.durum or "").upper() == "IPTAL":
            continue
        out.append(f)
    return out


def duzeltme_engeli(s, o) -> str | None:
    """Tutar düzeltmesini engelleyen bağlantı eksikliği."""
    if not gecerli_odeme_mi(o):
        return "İptal edilmiş veya ters kayıt; salt okunur."
    if not o.taksit_id:
        return "Bu ödeme belirli bir takside bağlı değil; taksit düzeltmesi yapılamaz."
    t = s.get(BankaKrediTaksit, int(o.taksit_id))
    if t is None or int(t.kredi_id) != int(o.kredi_id):
        return "Ödemenin taksit bağlantısı çelişkili."
    if (o.odeme_turu or "").upper() == "MUTABAKAT":
        return "Önceki sistem mutabakat kaydı; banka çıkışı ve gider fişi bu kayıtla oluşmamış."
    gider = _d(o.toplam) - _d(o.anapara)
    bagli = [
        f for f in s.scalars(select(GiderFisi).where(GiderFisi.bagli_belge_no == o.odeme_belge_no)).all()
        if (f.durum or "").upper() != "IPTAL"
    ]
    if gider > 0 and not bagli:
        return "Bağlı gider fişi doğrulanamadı; gider tutarı düzeltilemez."
    if any(f.kaynak_kredi_id and int(f.kaynak_kredi_id) != int(o.kredi_id) for f in bagli):
        return "Bağlı gider fişi başka bir krediye ait."
    if not o.banka_hareket_id:
        return "Bağlı banka/kasa hareketi yok."
    h = s.get(FinansHareketi, int(o.banka_hareket_id))
    if h is None:
        return "Bağlı banka/kasa hareketi bulunamadı."
    grup = paylasilan_odemeler(s, o)
    bacaklar = odeme_bacaklari(s, o)
    if len(grup) == 1 and len(bacaklar) == 1 and (h.belge_no or "") != o.odeme_belge_no:
        return "Aktarılmış banka hareketine bağlı ödeme; tutar düzeltmesi bu yoldan yapılmaz."
    return None


def _hesap_adi(s, hid) -> str:
    h = s.get(FinansHesabi, int(hid)) if hid else None
    return (h.hesap_adi if h else "") or ""


def _odeme_sozluk(s, o, *, hareket_id=None) -> dict:
    gecerli = gecerli_odeme_mi(o)
    dag = {a: _d(getattr(o, a, 0)) for a in BILESEN_ALANLARI}
    grup = paylasilan_odemeler(s, o)
    bacaklar = odeme_bacaklari(s, o)
    genel = sum((_d(x.toplam) for x in grup), SIFIR)
    paylar = []
    for x in grup:
        t = s.get(BankaKrediTaksit, int(x.taksit_id)) if x.taksit_id else None
        k = s.get(BankaKredisi, int(x.kredi_id))
        paylar.append({
            "odeme_id": int(x.id), "kredi_id": int(x.kredi_id),
            "taksit_id": int(x.taksit_id) if x.taksit_id else None,
            "taksit_no": t.taksit_no if t else None,
            "kredi_adi": k.kredi_adi if k else "",
            "belge_no": x.odeme_belge_no, "pay": _d(x.toplam),
        })
    bacak_list = [{
        "hareket_id": int(h.id), "hesap_id": int(h.hesap_id), "hesap": _hesap_adi(s, h.hesap_id),
        "tutar": _d(h.tutar), "tarih": h.tarih, "tur": h.hareket_turu, "belge_no": h.belge_no,
    } for h in bacaklar]
    secili_bacak = None
    if hareket_id:
        h = s.get(FinansHareketi, int(hareket_id))
        if h is not None:
            secili_bacak = {"hareket_id": int(h.id), "hesap": _hesap_adi(s, h.hesap_id),
                            "tutar": _d(h.tutar), "tur": h.hareket_turu, "belge_no": h.belge_no}
    giderler = [{
        "id": int(f.id), "belge_no": f.belge_no, "tarih": f.tarih, "tur": f.gider_turu,
        "tutar": _d(f.tutar), "durum": f.durum, "aciklama": f.aciklama or "",
        "hesap": f.muhasebe_hesap_kodu or "",
    } for f in _giderler(s, o, iptal_dahil=not gecerli)]
    tur = (o.odeme_turu or "").upper()
    if tur == "IPTAL":
        durum = "Ters kayıt"
    elif not gecerli:
        durum = "İptal"
    elif tur == "MUTABAKAT":
        durum = "Geçerli (mutabakat)"
    else:
        durum = "Geçerli"
    t = s.get(BankaKrediTaksit, int(o.taksit_id)) if o.taksit_id else None
    k = s.get(BankaKredisi, int(o.kredi_id))
    engel = duzeltme_engeli(s, o)
    return {
        "odeme_id": int(o.id), "belge_no": o.odeme_belge_no, "kredi_id": int(o.kredi_id),
        "kredi_adi": k.kredi_adi if k else "", "kredi_belge_no": k.belge_no if k else "",
        "taksit_id": int(o.taksit_id) if o.taksit_id else None,
        "taksit_no": t.taksit_no if t else None,
        "tarih": o.odeme_tarihi, "kayit_zamani": o.created_at, "tur": o.odeme_turu,
        "hesap_id": int(o.banka_hesap_id), "hesap": _hesap_adi(s, o.banka_hesap_id),
        "dekont": o.banka_dekont_no or "", "aciklama": o.aciklama or "",
        "para_birimi": _pb(o.para_birimi), "dagilim": dag,
        "anapara": dag["anapara"], "gider": sum((dag[a] for a in GIDER_ALANLARI), SIFIR),
        "pay": _d(o.toplam), "genel_toplam": genel, "paylar": paylar,
        "paylasimli": len(grup) > 1, "bacaklar": bacak_list, "karma": len(bacak_list) > 1,
        "secili_bacak": secili_bacak, "banka_hareket_id": o.banka_hareket_id,
        "gecerli": gecerli, "durum": durum, "iptal_nedeni": o.iptal_nedeni or "",
        "giderler": giderler, "kayit_surum": _surum(o), "transaction_id": o.transaction_id,
        "duzeltme_engeli": engel,
        "aciklama_duzenlenebilir": gecerli and bool(o.taksit_id) and t is not None
        and int(t.kredi_id) == int(o.kredi_id),
    }


def odeme_detay(odeme_id: int, *, hareket_id=None) -> dict:
    _okuma_izni()
    with get_session() as s:
        return _odeme_sozluk(s, _odeme(s, odeme_id), hareket_id=hareket_id)


def taksit_detay(taksit_id: int, kredi_id=None) -> dict:
    _okuma_izni()
    from database.kredi_taksit_masraf_service import KrediTaksitMasrafService as M

    with get_session() as s:
        t, k = _taksit(s, taksit_id, kredi_id)
        ozet = M._ozet_sozluk(s, t, k, M._satirlar_oku(s, t, k, kaydetme=False))
        kart = s.get(BankaKarti, int(k.banka_karti_id)) if k.banka_karti_id else None
        odemeler = [
            _odeme_sozluk(s, o) for o in s.scalars(
                select(BankaKrediOdeme).where(BankaKrediOdeme.taksit_id == t.id)
                .order_by(BankaKrediOdeme.odeme_tarihi, BankaKrediOdeme.id)
            ).all()
        ]
        durum = (t.durum or "").upper()
        uyarilar = []
        if durum == "ERKEN_KAPATILDI" and t.odeme_belge_no:
            ek = s.scalar(select(BankaKrediOdeme).where(
                BankaKrediOdeme.odeme_belge_no == t.odeme_belge_no, BankaKrediOdeme.kredi_id == k.id,
                BankaKrediOdeme.odeme_turu == "ERKEN_KAPAMA",
            ))
            if ek is not None and not any(o["odeme_id"] == ek.id for o in odemeler):
                odemeler.append(_odeme_sozluk(s, ek))
                uyarilar.append("Bu taksit erken kapama ödemesiyle kapatılmış; taksit bazında ayrı pay kaydı yok.")
        gecerli = [o for o in odemeler if o["gecerli"] and o["taksit_id"] == t.id]
        odenen = sum((o["pay"] for o in gecerli), SIFIR)
        if durum == "ODENDI" and not gecerli:
            uyarilar.append("Taksit ödenmiş görünüyor ancak bağlı geçerli ödeme kaydı bulunamadı.")
        plan = BankaKrediService.taksit_bilesenleri(t)
        od_b = BankaKrediService._odenen_bilesenler(s, t.id)
        kalan_b = {a: max(SIFIR, plan[a] - od_b[a]) for a in BILESEN_ALANLARI}
        kalan = sum(kalan_b.values(), SIFIR)
        odenebilir = (
            (k.durum or "") == "KULLANDIRILDI" and durum in ACIK_TAKSIT_DURUMLARI and kalan > 0
        )
        return {
            **ozet,
            "firma": firma_kimligi(s),
            "kredi_belge_no": k.belge_no or "",
            "kredi_durum": k.durum or "",
            "kredi_turu": k.kredi_turu or "",
            "banka": kart.banka_adi if kart else "",
            "taksit_sayisi": k.taksit_sayisi,
            "plan_bilesen": {a: plan[a] for a in BILESEN_ALANLARI},
            "odenen_bilesen": od_b,
            "kalan_bilesen": kalan_b,
            "odemeler": odemeler,
            "gecerli_odenen": odenen,
            "odenebilir": odenebilir,
            "plan_duzenlenebilir": durum not in KAPALI_PLAN and (k.durum or "") == "KULLANDIRILDI",
            "ek_masraf_olabilir": durum not in KAPALI_PLAN and (k.durum or "") in ("KULLANDIRILDI", "KAPALI")
            and bool(gecerli),
            "uyarilar": uyarilar,
        }


def taksit_listesi(*, kredi_idler=None, taksit_idler=None, bas: date | None = None, bit: date | None = None,
                   durum: str = "TUMU") -> list[dict]:
    """Kapsamdaki gerçek taksitler. durum: ACIK, KISMI, ODENMIS, TUMU."""
    _okuma_izni()
    with get_session() as s:
        q = select(BankaKrediTaksit, BankaKredisi).join(BankaKredisi, BankaKrediTaksit.kredi_id == BankaKredisi.id)
        if kredi_idler is not None:
            ids = [int(i) for i in kredi_idler]
            if not ids:
                return []
            q = q.where(BankaKrediTaksit.kredi_id.in_(ids))
        if taksit_idler is not None:
            ids = [int(i) for i in taksit_idler]
            if not ids:
                return []
            q = q.where(BankaKrediTaksit.id.in_(ids))
        if bas is not None:
            q = q.where(BankaKrediTaksit.vade_tarihi >= bas)
        if bit is not None:
            q = q.where(BankaKrediTaksit.vade_tarihi <= bit)
        out = []
        for t, k in s.execute(q.order_by(BankaKrediTaksit.vade_tarihi, BankaKrediTaksit.id)).all():
            d = (t.durum or "").upper()
            if d in ("IPTAL", "YAPILANDIRILDI") and durum != "TUMU":
                continue
            plan = BankaKrediService.taksit_bilesenleri(t)
            odenen = BankaKrediService.taksit_toplam(BankaKrediService._odenen_bilesenler(s, t.id))
            kalan = SIFIR if d in KAPALI_PLAN or d == "ODENDI" else max(SIFIR, plan["toplam"] - odenen)
            if d in ("ODENDI", "ERKEN_KAPATILDI"):
                sinif = "ODENMIS"
            elif d in KAPALI_PLAN:
                sinif = "KAPALI"
            elif odenen > 0:
                sinif = "KISMI"
            else:
                sinif = "ACIK"
            if durum == "ACIK" and sinif == "KISMI":
                pass
            elif durum != "TUMU" and sinif != durum:
                continue
            out.append({
                "taksit_id": int(t.id), "kredi_id": int(k.id), "kredi_adi": k.kredi_adi or "",
                "kredi_belge_no": k.belge_no or "", "taksit_no": t.taksit_no, "vade": t.vade_tarihi,
                "plan": plan["toplam"], "odenen": odenen, "kalan": kalan, "durum": d, "sinif": sinif,
                "para_birimi": _pb(k.para_birimi),
            })
        return out


def odeme_gecmisi(*, kredi_idler=None, taksit_idler=None, bas: date | None = None,
                  bit: date | None = None, limit: int = 1000) -> list[dict]:
    """Taksit vadesi kapsamındaki ödeme geçmişi; iptal ve ters kayıtlar durumuyla listelenir."""
    _okuma_izni()
    with get_session() as s:
        q = select(BankaKrediOdeme).outerjoin(BankaKrediTaksit, BankaKrediOdeme.taksit_id == BankaKrediTaksit.id)
        if kredi_idler is not None:
            ids = [int(i) for i in kredi_idler]
            if not ids:
                return []
            q = q.where(BankaKrediOdeme.kredi_id.in_(ids))
        if taksit_idler is not None:
            ids = [int(i) for i in taksit_idler]
            if not ids:
                return []
            q = q.where(BankaKrediOdeme.taksit_id.in_(ids))
        tarih = func.coalesce(BankaKrediTaksit.vade_tarihi, BankaKrediOdeme.odeme_tarihi)
        if bas is not None:
            q = q.where(tarih >= bas)
        if bit is not None:
            q = q.where(tarih <= bit)
        q = q.order_by(BankaKrediOdeme.odeme_tarihi.desc(), BankaKrediOdeme.id.desc()).limit(limit)
        return [_odeme_sozluk(s, o) for o in s.scalars(q).all()]


def islem_kimligiyle_odeme(transaction_id: str) -> dict | None:
    with get_session() as s:
        o = s.scalar(select(BankaKrediOdeme).where(BankaKrediOdeme.transaction_id == transaction_id))
        return BankaKrediService._odeme_sonuc(s, o) if o is not None else None


# ------------------------------------------------------------------ kaynak çözme

def _kredi_tablosu_var(s) -> bool:
    return inspect(s.connection()).has_table(BankaKrediOdeme.__tablename__)


def hareketten_coz(hareket_id: int, session=None) -> dict | None:
    """Banka/kasa hareketinin gerçek kredi ödemesini bulur. Kredi hareketi değilse None."""
    from contextlib import nullcontext

    with (nullcontext(session) if session is not None else get_session()) as s:
        h = s.get(FinansHareketi, int(hareket_id))
        if h is None or not _kredi_tablosu_var(s):
            return None
        no = (h.belge_no or "").strip()
        tur = (h.hareket_turu or "").strip()
        adaylar = list(s.scalars(select(BankaKrediOdeme).where(BankaKrediOdeme.banka_hareket_id == h.id)).all())
        if not adaylar and no:
            o = s.scalar(select(BankaKrediOdeme).where(BankaKrediOdeme.odeme_belge_no == no))
            if o is not None:
                adaylar = [o]
            else:
                kardes = select(FinansHareketi.id).where(
                    FinansHareketi.belge_no == no, FinansHareketi.hareket_turu == h.hareket_turu,
                )
                adaylar = list(s.scalars(
                    select(BankaKrediOdeme).where(BankaKrediOdeme.banka_hareket_id.in_(kardes))
                ).all())
        if not adaylar:
            if tur in KREDI_HAREKET_TURLERI:
                return {"hata": f"{no or h.id} hareketine bağlı kredi ödemesi bulunamadı.",
                        "hareket_id": int(h.id), "belge_no": no, "tur": tur, "tutar": _d(h.tutar)}
            if tur in ("GİDER FİŞİ", "GIDER FISI") and no:
                f = s.scalar(select(GiderFisi).where(GiderFisi.belge_no == no))
                if f is not None:
                    return _giderden(s, f)
            return None
        gecerli = [o for o in adaylar if gecerli_odeme_mi(o)]
        secilen = gecerli or adaylar
        o = secilen[0]
        return {
            "kredi_id": int(o.kredi_id), "taksit_id": int(o.taksit_id) if o.taksit_id else None,
            "odeme_id": int(o.id), "hareket_id": int(h.id),
            "odeme_idler": [int(x.id) for x in secilen],
        }


def _giderden(s, f) -> dict | None:
    no = (f.bagli_belge_no or "").strip()
    o = s.scalar(select(BankaKrediOdeme).where(BankaKrediOdeme.odeme_belge_no == no)) if no else None
    if o is None:
        adaylar = list(s.scalars(select(BankaKrediOdeme).where(BankaKrediOdeme.gider_belge_no == f.belge_no)).all())
        if len(adaylar) == 1:
            o = adaylar[0]
        elif len(adaylar) > 1:
            return {"hata": f"{f.belge_no} birden fazla kredi ödemesine bağlı.", "gider_id": int(f.id),
                    "belge_no": f.belge_no, "tutar": _d(f.tutar), "tur": f.gider_turu}
    if o is None:
        if f.kaynak_kredi_id:
            from database.models.finans import BankaKrediTaksitMasrafSatir

            if inspect(s.connection()).has_table(BankaKrediTaksitMasrafSatir.__tablename__):
                satir = s.scalar(select(BankaKrediTaksitMasrafSatir).where(
                    BankaKrediTaksitMasrafSatir.tahakkuk_fis_id == f.id,
                    BankaKrediTaksitMasrafSatir.aktif.is_(True),
                ))
                if satir is not None and int(satir.kredi_id) == int(f.kaynak_kredi_id):
                    return {"kredi_id": int(satir.kredi_id), "taksit_id": int(satir.taksit_id),
                            "gider_id": int(f.id), "odeme_id": None}
            return {"hata": f"{f.belge_no} gider fişinin bağlı kredi ödemesi doğrulanamadı.",
                    "gider_id": int(f.id), "kredi_id": int(f.kaynak_kredi_id),
                    "belge_no": f.belge_no, "tutar": _d(f.tutar), "tur": f.gider_turu}
        return None
    if f.kaynak_kredi_id and int(f.kaynak_kredi_id) != int(o.kredi_id):
        return {"hata": f"{f.belge_no} gider fişinin kredi bağlantısı ödemeyle çelişiyor.",
                "gider_id": int(f.id), "belge_no": f.belge_no, "tutar": _d(f.tutar), "tur": f.gider_turu}
    return {"kredi_id": int(o.kredi_id), "taksit_id": int(o.taksit_id) if o.taksit_id else None,
            "odeme_id": int(o.id), "gider_id": int(f.id)}


def giderden_coz(gider_id: int) -> dict | None:
    with get_session() as s:
        f = s.get(GiderFisi, int(gider_id))
        if f is None or not _kredi_tablosu_var(s):
            return None
        return _giderden(s, f)


def kredi_gider_idleri() -> set[int]:
    """Gerçek kredi bağlantısı olan gider fişleri (liste düğmelerini göstermek için)."""
    with get_session() as s:
        if not _kredi_tablosu_var(s):
            return set()
        odeme_no = select(BankaKrediOdeme.odeme_belge_no)
        gider_no = select(BankaKrediOdeme.gider_belge_no).where(BankaKrediOdeme.gider_belge_no.is_not(None))
        return {int(i) for i in s.scalars(select(GiderFisi.id).where(or_(
            GiderFisi.kaynak_kredi_id.is_not(None),
            GiderFisi.bagli_belge_no.in_(odeme_no),
            GiderFisi.belge_no.in_(gider_no),
        ))).all()}


def kredi_hareket_idleri(hesap_id: int | None = None) -> set[int]:
    with get_session() as s:
        if not _kredi_tablosu_var(s):
            return set()
        no = select(BankaKrediOdeme.odeme_belge_no)
        hid = select(BankaKrediOdeme.banka_hareket_id).where(BankaKrediOdeme.banka_hareket_id.is_not(None))
        ana_no = select(FinansHareketi.belge_no).where(FinansHareketi.id.in_(hid))
        q = select(FinansHareketi.id).where(or_(
            FinansHareketi.id.in_(hid), FinansHareketi.belge_no.in_(no),
            FinansHareketi.hareket_turu.in_(tuple(KREDI_HAREKET_TURLERI)),
            FinansHareketi.belge_no.in_(ana_no),
        ))
        if hesap_id:
            q = q.where(FinansHareketi.hesap_id == int(hesap_id))
        return {int(i) for i in s.scalars(q).all()}


def dagilim_metni(dag: dict) -> str:
    return ", ".join(f"{ALAN_ETIKET[a]} {_d(dag.get(a)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                     for a in GIDER_ALANLARI if _d(dag.get(a)) > 0) or "—"


def baglam_yenile(b: KrediBaglami) -> KrediBaglami:
    return baglam_al(taksit_id=b.taksit_id, kredi_id=b.kredi_id, odeme_id=b.odeme_id,
                     gider_id=b.gider_id, hareket_id=b.hareket_id, firma=b.firma)

