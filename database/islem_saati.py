"""POS işlem saati — kayıt anı veya kullanıcının yazdığı saat.

Boş değer bilinmeyen saattir. 00:00 yalnızca kullanıcı gece yarısını yazdıysa saklanır.
Saniye yoksa saniye üretilmez.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

OTOMATIK = object()
ISTANBUL = ZoneInfo("Europe/Istanbul")
BILINMIYOR = "Saati bilinmiyor"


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


def saat_ayikla(ham) -> str | None:
    """HH:mm veya HH:mm:ss. Boş → None. Geçersiz → SaatHatasi."""
    if ham is None or ham is OTOMATIK:
        return None
    if isinstance(ham, datetime):
        return ham.strftime("%H:%M:%S")
    metin = str(ham).strip()
    if not metin or metin in {"—", "-", "Saat bilgisi yok", BILINMIYOR}:
        return None
    for bicim, cikti in (("%H:%M:%S", "%H:%M:%S"), ("%H:%M", "%H:%M")):
        try:
            return datetime.strptime(metin, bicim).strftime(cikti)
        except ValueError:
            continue
    raise SaatHatasi("İşlem saati SS:dd veya SS:dd:ss olmalıdır.")


def saat_goster(ham, *, evrak: bool = False) -> str:
    try:
        deger = saat_ayikla(ham)
    except SaatHatasi:
        deger = None
    if not deger:
        return BILINMIYOR
    return deger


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


def kayit_saati_belirle(*, tarih: date, girilen, simdi: datetime, guncelleme: bool) -> tuple[bool, str | None]:
    """(yazılsın mı, değer).

    OTOMATIK: yeni kayıtta bugünün saati kayıt anında yazılır; geçmiş tarih boş kalır.
    Güncellemede OTOMATIK veya boş metin mevcut saate dokunmaz.
    """
    if girilen is OTOMATIK:
        if guncelleme:
            return False, None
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
