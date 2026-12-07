"""Sütun filtresi — türüne göre koşul. Mali kayıt yazmaz.

Tarih ve saat aralığının iki ucu dahildir. Bilinmeyen saat aralığa girmez.
Sayılar metin olarak değil Decimal olarak karşılaştırılır.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

class FiltreHatasi(ValueError):
    pass


def tr_katla(metin) -> str:
    return str(metin or "").replace("İ", "i").replace("I", "ı").casefold()


def sayi_ayikla(ham) -> Decimal:
    if isinstance(ham, Decimal):
        return ham
    if isinstance(ham, (int, float)) and not isinstance(ham, bool):
        return Decimal(str(ham))
    s = str(ham or "").strip().replace(" ", "").replace("TL", "").replace("%", "").replace("₺", "")
    if s == "":
        raise FiltreHatasi("Sayı girin. Sıfır yazılacaksa 0 girin.")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation as hata:
        raise FiltreHatasi("Sayı anlaşılmadı. Örnek: 1.200,50") from hata


def tarih_ayikla(ham) -> date:
    if isinstance(ham, datetime):
        return ham.date()
    if isinstance(ham, date):
        return ham
    metin = str(ham or "").strip()
    for bicim in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(metin, bicim).date()
        except ValueError:
            continue
    raise FiltreHatasi("Tarih GG.AA.YYYY olmalıdır.")


def _saat_uc(metin: str) -> tuple[int, int]:
    """Dakika girişinde o dakikanın tamamı [baş, bitiş] saniye. Saniyeli girişte tek saniye."""
    metin = (metin or "").strip()
    if len(metin) == 5:
        t = datetime.strptime(metin, "%H:%M")
        bas = t.hour * 3600 + t.minute * 60
        return bas, bas + 59
    t = datetime.strptime(metin, "%H:%M:%S")
    sn = t.hour * 3600 + t.minute * 60 + t.second
    return sn, sn


def saat_saniye(ham) -> int | None:
    if ham is None:
        return None
    metin = str(ham).strip()
    if not metin or metin in {"—", "-", "Saat bilgisi yok"}:
        return None
    try:
        bas, _bit = _saat_uc(metin)
    except ValueError as hata:
        raise FiltreHatasi("Saat SS:dd veya SS:dd:ss olmalıdır.") from hata
    if len(metin) == 5:
        return bas
    return bas


def _bos(deger) -> bool:
    if deger is None:
        return True
    if isinstance(deger, str) and not deger.strip():
        return True
    return False


def _aralik_kontrol(sol, sag, etiket: str) -> None:
    if sol is None or sag is None:
        raise FiltreHatasi(f"{etiket} aralığı için başlangıç ve bitiş birlikte girilmelidir.")
    if sol > sag:
        raise FiltreHatasi(f"{etiket} aralığında başlangıç bitişten büyük olamaz.")


def kosul_uyuyor(deger, tur: str, kosul: str, a=None, b=None) -> bool:
    kosul = (kosul or "").strip()
    tur = (tur or "metin").strip()
    if kosul in {"bos", "saat_yok"}:
        if tur == "saat":
            return saat_saniye(deger) is None
        return _bos(deger)
    if kosul in {"bos_degil", "saat_var"}:
        if tur == "saat":
            return saat_saniye(deger) is not None
        return not _bos(deger)
    if kosul == "temizle":
        return True
    if tur == "metin":
        sol = tr_katla(deger)
        sag = tr_katla(a)
        if kosul == "baslar":
            return bool(sag) and sol.startswith(sag)
        if kosul == "biter":
            return bool(sag) and sol.endswith(sag)
        if kosul == "icerir":
            return bool(sag) and sag in sol
        if kosul == "icermez":
            return bool(sag) and sag not in sol
        if kosul == "esit":
            return bool(sag) and sol == sag
        if kosul == "esit_degil":
            return bool(sag) and sol != sag
        raise FiltreHatasi("Bu metin alanı için koşul uygun değil.")
    if tur == "sayi":
        if _bos(deger):
            return False
        sol = sayi_ayikla(deger)
        if kosul == "arasinda":
            alt = sayi_ayikla(a)
            ust = sayi_ayikla(b)
            _aralik_kontrol(alt, ust, "Sayı")
            return alt <= sol <= ust
        sag = sayi_ayikla(a)
        if kosul == "esit":
            return sol == sag
        if kosul == "esit_degil":
            return sol != sag
        if kosul == "buyuk":
            return sol > sag
        if kosul == "buyuk_esit":
            return sol >= sag
        if kosul == "kucuk":
            return sol < sag
        if kosul == "kucuk_esit":
            return sol <= sag
        raise FiltreHatasi("Bu sayı alanı için koşul uygun değil.")
    if tur == "tarih":
        if _bos(deger):
            return False
        sol = tarih_ayikla(deger)
        if kosul == "arasinda":
            alt = tarih_ayikla(a)
            ust = tarih_ayikla(b)
            _aralik_kontrol(alt, ust, "Tarih")
            return alt <= sol <= ust
        sag = tarih_ayikla(a)
        if kosul == "esit":
            return sol == sag
        if kosul == "esit_degil":
            return sol != sag
        if kosul == "oncesinde":
            return sol < sag
        if kosul == "oncesinde_esit":
            return sol <= sag
        if kosul == "sonrasinda":
            return sol > sag
        if kosul == "sonrasinda_esit":
            return sol >= sag
        raise FiltreHatasi("Bu tarih alanı için koşul uygun değil.")
    if tur == "saat":
        sol = saat_saniye(deger)
        if sol is None:
            return False
        if kosul == "arasinda":
            if _bos(a) or _bos(b):
                raise FiltreHatasi("Saat aralığı için başlangıç ve bitiş birlikte girilmelidir.")
            a0, _a1 = _saat_uc(str(a).strip())
            _b0, b1 = _saat_uc(str(b).strip())
            if a0 > b1:
                raise FiltreHatasi("Saat aralığında başlangıç bitişten büyük olamaz.")
            return a0 <= sol <= b1
        if _bos(a):
            raise FiltreHatasi("Saat girin.")
        s0, s1 = _saat_uc(str(a).strip())
        if kosul == "esit":
            return s0 <= sol <= s1
        if kosul == "esit_degil":
            return not (s0 <= sol <= s1)
        if kosul == "oncesinde":
            return sol < s0
        if kosul == "oncesinde_esit":
            return sol <= s1
        if kosul == "sonrasinda":
            return sol > s1
        if kosul == "sonrasinda_esit":
            return sol >= s0
        raise FiltreHatasi("Bu saat alanı için koşul uygun değil.")
    if tur == "secim":
        secilen = a if isinstance(a, (list, tuple, set)) else [a]
        secilen = [x for x in secilen if x not in (None, "", "Tümü")]
        if not secilen:
            return True
        return deger in secilen or str(deger) in {str(x) for x in secilen}
    raise FiltreHatasi("Bilinmeyen alan türü.")


def satir_uyuyor(degerler: dict, filtreler: list[dict]) -> bool:
    """Filtreler VE ile birleşir. Boş koşul yok sayılır. Hatalı aralık sessiz geçilmez."""
    for f in filtreler or []:
        kosul = (f.get("kosul") or "").strip()
        if not kosul or kosul == "temizle":
            continue
        tur = f.get("tur") or "metin"
        deger = degerler.get(f.get("alan"))
        if not kosul_uyuyor(deger, tur, kosul, f.get("deger"), f.get("deger2")):
            return False
    return True


def filtre_ozeti(filtreler: list[dict], basliklar: dict[str, str] | None = None) -> str:
    parcalar = []
    basliklar = basliklar or {}
    for f in filtreler or []:
        kosul = (f.get("kosul") or "").strip()
        if not kosul or kosul == "temizle":
            continue
        ad = basliklar.get(f.get("alan"), f.get("alan") or "")
        if kosul == "arasinda":
            parcalar.append(f"{ad}: {f.get('deger')}–{f.get('deger2')}")
        elif kosul in {"bos", "saat_yok"}:
            parcalar.append(f"{ad}: boş")
        elif kosul in {"bos_degil", "saat_var"}:
            parcalar.append(f"{ad}: dolu")
        else:
            parcalar.append(f"{ad}: {f.get('deger')}")
    return " · ".join(parcalar)
