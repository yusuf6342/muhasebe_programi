"""POS işlem saati — kayıt anı veya kullanıcının yazdığı saat.

Boş değer bilinmeyen saattir. 00:00 yalnızca kullanıcı gece yarısını yazdıysa saklanır.
Saniye yoksa saniye üretilmez.
"""

from __future__ import annotations

import functools
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from zoneinfo import ZoneInfo

OTOMATIK = object()
# Formdan servise taşınabilen otomatik işaret: saat kayıt anında sunucudan alınır.
OTOMATIK_METIN = "OTOMATIK"
_AKTARIM: ContextVar[bool] = ContextVar("islem_saati_aktarim", default=False)
ISTANBUL = ZoneInfo("Europe/Istanbul")
BILINMIYOR = "Saati bilinmiyor"
ZAMAN_CELISKI = "Zaman kaynağı çelişkili / Kontrol gerekli"
CARI_OLAY_TURLERI = frozenset({
    "Cari Virman", "KK Çekimi", "Virman Tahsilat", "Virman Ödeme",
})


def simdi_istanbul() -> datetime:
    """Kayıt anı Türkiye saati; makine saat diliminden gün kayması olmasın."""
    return datetime.now(ISTANBUL).replace(tzinfo=None)


def bugun_istanbul() -> date:
    """İşlem günü Europe/Istanbul takvimine göre."""
    return simdi_istanbul().date()


def saat_csv(ham) -> str:
    """CSV hücresi: saat metin kalır, Excel tarih/saat sanmasın."""
    metin = "" if ham is None else str(ham).strip()
    if not metin:
        return ""
    try:
        saat = saat_ayikla(metin)
    except SaatHatasi:
        saat = None
    if saat:
        return f"\t{saat}"
    return metin


class SaatHatasi(ValueError):
    pass


def otomatik_mi(ham) -> bool:
    return ham is OTOMATIK or (isinstance(ham, str) and ham.strip() == OTOMATIK_METIN)


@contextmanager
def aktarim_kapsami():
    """Dış aktarım: kaynakta saat yoksa program kayıt anı işlem saati yapılmaz."""
    jeton = _AKTARIM.set(True)
    try:
        yield
    finally:
        _AKTARIM.reset(jeton)


def aktarim_mi(session=None) -> bool:
    if _AKTARIM.get():
        return True
    return bool(session is not None and session.info.get("finans_aktarim"))


def aktarim_islemi(fn):
    @functools.wraps(fn)
    def sar(*a, **kw):
        with aktarim_kapsami():
            return fn(*a, **kw)

    return sar


def saat_hassasiyeti(ham) -> str | None:
    saat = saat_sec(ham)
    if not saat:
        return None
    return "saniye" if len(saat) == 8 else "dakika"


def saat_sira(ham) -> tuple[int, str]:
    """Bilinen saatler önce; bilinmeyenler tutarlı biçimde sonda."""
    saat = saat_sec(ham)
    if not saat:
        return (1, "")
    return (0, saat if len(saat) == 8 else saat + ":00")


def form_saati(gosterilen, otomatik, *, yeni: bool):
    """Formdaki saat kullanıcı tarafından değiştirilmediyse otomatik işaret döner."""
    metin = (gosterilen or "").strip()
    if yeni and otomatik and metin == otomatik:
        return OTOMATIK_METIN
    return metin


def saat_ayikla(ham) -> str | None:
    """HH:mm veya HH:mm:ss. Boş → None. Geçersiz → SaatHatasi."""
    if ham is None or otomatik_mi(ham):
        return None
    if isinstance(ham, datetime):
        return ham.strftime("%H:%M:%S")
    metin = str(ham).strip()
    if not metin or metin in {"—", "-", "Saat bilgisi yok", BILINMIYOR}:
        return None
    if not re.fullmatch(r"\d{1,2}:\d{1,2}(:\d{1,2})?", metin):
        raise SaatHatasi("İşlem saati SS:dd veya SS:dd:ss olmalıdır.")
    for bicim, cikti in (("%H:%M:%S", "%H:%M:%S"), ("%H:%M", "%H:%M")):
        try:
            return datetime.strptime(metin, bicim).strftime(cikti)
        except ValueError:
            continue
    raise SaatHatasi("İşlem saati SS:dd veya SS:dd:ss olmalıdır.")


def saat_goster(ham, *, evrak: bool = False) -> str:
    metin = "" if ham is None else str(ham).strip()
    if metin == ZAMAN_CELISKI:
        return ZAMAN_CELISKI
    try:
        deger = saat_ayikla(ham)
    except SaatHatasi:
        deger = None
    if not deger:
        return BILINMIYOR
    return deger


def saat_metni(ham, *, bilinmiyor: bool = True) -> str:
    """Liste/ayrıntı yazısı. Çelişki metni korunur; boş saat uydurulmaz."""
    metin = "" if ham is None else str(ham).strip()
    if metin == ZAMAN_CELISKI:
        return ZAMAN_CELISKI
    try:
        deger = saat_ayikla(ham)
    except SaatHatasi:
        deger = None
    if deger:
        return deger
    if metin == BILINMIYOR:
        return BILINMIYOR
    return BILINMIYOR if bilinmiyor else ""


def saat_bilinen_mi(ham) -> bool:
    try:
        return bool(saat_ayikla(ham))
    except SaatHatasi:
        return False


def saat_sec(*adaylar) -> str | None:
    """İlk güvenilir saat. Sıra: kendi, bağlı fiş, bağlı fatura. Valör ve kayıt anı aday değildir."""
    for aday in adaylar:
        if aday is None or aday is OTOMATIK:
            continue
        try:
            deger = saat_ayikla(aday)
        except SaatHatasi:
            continue
        if deger:
            return deger
    return None


def kayit_ani(session=None) -> datetime:
    """İşlem içindeki merkezi kayıt anı. Aynı işlemdeki bağlı bacaklar aynı anı kullanır."""
    if session is None:
        return simdi_istanbul()
    from database.finans_zaman_service import oturum_ani

    return oturum_ani(session)


def yeni_olay_saati(tarih: date, session=None) -> str | None:
    """Yeni gerçekleşen işlem: belge tarihi bugünse kayıt anı; geçmiş tarih boş kalır."""
    if aktarim_mi(session):
        return None
    _yaz, deger = kayit_saati_belirle(
        tarih=tarih, girilen=OTOMATIK, simdi=kayit_ani(session), guncelleme=False
    )
    return deger


def belge_saati_belirle(session, *, tarih: date, veriler: dict, mevcut=None, guncelleme: bool,
                        bicim: str = "%H:%M") -> str | None:
    """Fatura ve iade belgelerinin işlem saati.

    Açıkça verilen saat korunur. Otomatik saat yalnız bugünkü yeni belgede kayıt anıdır.
    Güncellemede boş veya otomatik değer kayıtlı saati değiştirmez.
    """
    girilen = veriler.get("islem_saati") if "islem_saati" in veriler else OTOMATIK
    if girilen is None:
        girilen = OTOMATIK
    if otomatik_mi(girilen):
        if guncelleme:
            return mevcut
        if aktarim_mi(session):
            return None
        an = kayit_ani(session)
        return an.strftime(bicim) if tarih == an.date() else None
    try:
        deger = saat_ayikla(girilen)
    except SaatHatasi as hata:
        raise ValueError(str(hata)) from hata
    if deger is None:
        return mevcut if guncelleme else None
    return deger


def belgeye_saat_yaz(session, belge, *, tarih: date, veriler: dict, bicim: str = "%H:%M") -> None:
    from database.finans_zaman_service import kaynak_belirle
    from database.olay_zaman_service import OLAYLAR, kaynak_bildir

    guncelleme = getattr(belge, "id", None) is not None
    mevcut = getattr(belge, "islem_saati", None)
    deger = belge_saati_belirle(session, tarih=tarih, veriler=veriler, mevcut=mevcut,
                                guncelleme=guncelleme, bicim=bicim)
    tablo = belge.__tablename__
    no = getattr(belge, OLAYLAR[tablo][0], "") or ""
    if not guncelleme:
        kaynak_bildir(session, tablo, no, kaynak_belirle(veriler.get("islem_saati"), deger, tarih,
                                                         kayit_ani(session)))
    belge.islem_saati = deger


def ortak_bacak_saati(saatler) -> str | None:
    """Aynı olayın bacakları. Çelişen doğrulanmış saatlerden biri seçilmez."""
    bulunan = set()
    for ham in saatler:
        try:
            deger = saat_ayikla(ham)
        except SaatHatasi:
            continue
        if deger:
            bulunan.add(deger)
    if len(bulunan) > 1:
        return ZAMAN_CELISKI
    if len(bulunan) == 1:
        return next(iter(bulunan))
    return None


def cari_olay_turu_mu(tur: str | None) -> bool:
    return (tur or "").strip() in CARI_OLAY_TURLERI


def cari_belge_saatleri(session, belge_nolari) -> dict[str, str | None]:
    """Cari virman / KK çekimi / virman makbuzu bacaklarından olay saati. Tahmin yok."""
    from sqlalchemy import or_, select
    from database.models.cari import CariIslem
    from database.models.finans import CariVirmanMakbuzu
    from database.models.kk_cekimi import KkCekimi

    nolar = sorted({(n or "").strip() for n in belge_nolari if (n or "").strip()})
    sonuc = {n: None for n in nolar}
    if not nolar:
        return sonuc
    bacaklar: dict[str, list] = {n: [] for n in nolar}
    for no, saat, tur in session.execute(
        select(CariIslem.belge_no, CariIslem.islem_saati, CariIslem.islem_turu).where(
            CariIslem.belge_no.in_(nolar),
            CariIslem.islem_turu.in_(tuple(CARI_OLAY_TURLERI)),
        )
    ):
        anahtar = (no or "").strip()
        if anahtar in bacaklar:
            bacaklar[anahtar].append(saat)
    makbuzlar = session.scalars(
        select(CariVirmanMakbuzu).where(
            or_(
                CariVirmanMakbuzu.belge_no.in_(nolar),
                CariVirmanMakbuzu.makbuz_no.in_(nolar),
                CariVirmanMakbuzu.tahsilat_belge_no.in_(nolar),
                CariVirmanMakbuzu.odeme_belge_no.in_(nolar),
            )
        )
    ).all()
    for m in makbuzlar:
        saatler = [
            s for (s,) in session.execute(
                select(CariIslem.islem_saati).where(
                    CariIslem.belge_no.in_((m.tahsilat_belge_no, m.odeme_belge_no)),
                    CariIslem.islem_turu.in_(("Virman Tahsilat", "Virman Ödeme")),
                )
            )
        ]
        for anahtar in (m.belge_no, m.makbuz_no, m.tahsilat_belge_no, m.odeme_belge_no):
            anahtar = (anahtar or "").strip()
            if anahtar in bacaklar:
                bacaklar[anahtar].extend(saatler)
    for fis in session.scalars(select(KkCekimi).where(KkCekimi.belge_no.in_(nolar))).all():
        anahtar = (fis.belge_no or "").strip()
        if anahtar in bacaklar and not bacaklar[anahtar]:
            bacaklar[anahtar].extend(
                session.scalars(
                    select(CariIslem.islem_saati).where(
                        CariIslem.belge_no == anahtar,
                        CariIslem.islem_turu == "KK Çekimi",
                    )
                ).all()
            )
    for no, saatler in bacaklar.items():
        sonuc[no] = ortak_bacak_saati(saatler)
    return sonuc


def kayit_saati_belirle(*, tarih: date, girilen, simdi: datetime, guncelleme: bool) -> tuple[bool, str | None]:
    """(yazılsın mı, değer).

    OTOMATIK: yeni kayıtta bugünün saati kayıt anında yazılır; geçmiş tarih boş kalır.
    Güncellemede OTOMATIK veya boş metin mevcut saate dokunmaz.
    """
    if otomatik_mi(girilen):
        if guncelleme:
            return False, None
        if _AKTARIM.get():
            return True, None
        if tarih == simdi.date():
            return True, simdi.strftime("%H:%M:%S")
        return True, None
    try:
        deger = saat_ayikla(girilen)
    except SaatHatasi as hata:
        raise ValueError(str(hata)) from hata
    if deger is None:
        # Boş metin kullanıcının saati bilmediğini gösterir; bugünün saati yazılmaz.
        if guncelleme:
            return False, None
        return True, None
    return True, deger
