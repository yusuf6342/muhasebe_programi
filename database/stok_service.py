from collections import deque
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import random
import shutil

from sqlalchemy import and_, case, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.database import BASE_DIR, get_session
from database.sqlite_funcs import tr_esit, tr_herhangi_icerir, tr_icerir
from database.access import yazma_zorunlu, maliyet_zorunlu
from database.models.stok import (
    VARSAYILAN_KDV_ORANI,
    Depo,
    DepoTransferFisi,
    DepoTransferFisiSatiri,
    StokBarkod,
    StokBirim,
    StokBirimKisaKod,
    StokFiyati,
    StokFiyatGecmisi,
    StokHareketi,
    StokKarti,
    StokLotu,
    StokPaketBilesen,
    StokPaketUretim,
    StokResmi,
    StokSecenek,
)
from database.satis_siparisi_service import decimal

GIRIS_HAREKETLERI = (
    "GİRİŞ",
    "FATURA GİRİŞ",
    "İADE GİRİŞ",
    "TRANSFER GİRİŞ",
    "PAKET GİRİŞ",
    "SAYIM GİRİŞ",
    "İRSALİYE İADE GİRİŞ",
    "İRSALİYE GİRİŞ",
)
ALIS_IADE_CIKIS = "ALIŞ İADE ÇIKIŞ"
SARF_TUKETIM_CIKIS = "SARF TÜKETİM ÇIKIŞ"
CIKIS_HAREKETLERI = (
    "FATURA ÇIKIŞ",
    ALIS_IADE_CIKIS,
    "ÇIKIŞ",
    "TRANSFER ÇIKIŞ",
    "PAKET ÇIKIŞ",
    "SAYIM ÇIKIŞ",
    "İRSALİYE ÇIKIŞ",
    SARF_TUKETIM_CIKIS,
)

STOK_SECENEK_TURLERI = (
    "rapor_grubu",
    "marka",
    "model",
    "fonksiyon1",
    "fonksiyon2",
    "renk",
    "raf_yeri",
    "birim",
    "kart_turu",
)

STOK_FIYAT_ADLARI = (
    "ALIŞ FİYATI",
    "FABRİKA FİYATI",
    "LİSTE FİYATI",
    "SPOT FİYATI",
    "İNTERNET FİYATI",
    "RAKİP FİYATI",
    "SATIŞ FİYATI 1",
    "SATIŞ FİYATI 2",
    "SATIŞ FİYATI 3",
    "SATIŞ FİYATI 4",
    "SATIŞ FİYATI 5",
    "SATIŞ FİYATI 6",
    "SATIŞ FİYATI 7",
    "SATIŞ FİYATI 8",
    "SATIŞ FİYATI 9",
    "SATIŞ FİYATI 10",
)

ALIŞ_FIYAT_ADLARI = (
    "ALIŞ FİYATI",
    "FABRİKA FİYATI",
    "LİSTE FİYATI",
    "SPOT FİYATI",
    "İNTERNET FİYATI",
    "RAKİP FİYATI",
)

SATIS_FIYAT_ADLARI = (
    "SATIŞ FİYATI 1",
    "SATIŞ FİYATI 2",
    "SATIŞ FİYATI 3",
    "SATIŞ FİYATI 4",
    "SATIŞ FİYATI 5",
    "SATIŞ FİYATI 6",
    "SATIŞ FİYATI 7",
    "SATIŞ FİYATI 8",
    "SATIŞ FİYATI 9",
    "SATIŞ FİYATI 10",
)


def aktif_satis_fiyat_kodlari() -> tuple[str, ...]:
    """Aktif satış fiyat listesi kodları (sıralı). Şema yoksa sabit 10 liste."""
    try:
        from database.satis_fiyat_listesi_service import SatisFiyatListesiService

        SatisFiyatListesiService.ensure_schema()
        kodlar = SatisFiyatListesiService.kodlar(aktif_only=True)
        if kodlar:
            return tuple(kodlar)
    except Exception:
        pass
    return SATIS_FIYAT_ADLARI


def satis_fiyat_gorunen_ad(kod: str | None) -> str:
    try:
        from database.satis_fiyat_listesi_service import SatisFiyatListesiService

        return SatisFiyatListesiService.gorunen_ad(kod) or (kod or "")
    except Exception:
        return kod or ""

# Eski kayıt adlarını yeni kart alanlarına taşımak için
ESKI_FIYAT_ESLEME = {
    "ALIŞ FİYATI 1": "ALIŞ FİYATI",
    "ALIŞ FİYATI 2": "SPOT FİYATI",
    "ALIŞ FİYATI 3": "ALIŞ FİYATI",
    "ALIŞ FİYATI 4": "LİSTE FİYATI",
    "SPOT ALIŞ FİYATI": "SPOT FİYATI",
    "LİSTE ALIŞ FİYATI": "LİSTE FİYATI",
    "NET ALIŞ FİYATI": "ALIŞ FİYATI",
    "PERAKENDE": "SATIŞ FİYATI 1",
    "NAKİT": "SATIŞ FİYATI 2",
    "AÇIK HESAP": "SATIŞ FİYATI 3",
    "KREDİ KARTI": "SATIŞ FİYATI 4",
}


def net_alis_hesapla(liste_fiyat, iskonto_1=0, iskonto_2=0, iskonto_3=0) -> Decimal:
    """Liste fiyatına ardışık 3 iskonto uygulayarak fabrika alış fiyatı üretir.

    Örnek: 100 TL, %10 + %5 + %2 → 100 × 0.90 × 0.95 × 0.98
    """
    tutar = decimal(liste_fiyat or "0", "Liste fiyatı", Decimal("0"))
    for sira, deger in enumerate((iskonto_1, iskonto_2, iskonto_3), start=1):
        oran = decimal(deger or "0", f"{sira}. iskonto", Decimal("0"))
        if oran < 0 or oran > 100:
            raise ValueError(f"{sira}. iskonto 0-100 arasında olmalıdır.")
        tutar = tutar * (Decimal("1") - oran / Decimal("100"))
    return tutar.quantize(Decimal("0.0001"))


fabrika_fiyati_hesapla = net_alis_hesapla

SATIS_FIYAT_ALANLARI = tuple(f"satis_{i}" for i in range(1, 11))


def _birim_kayit_normalize(kayit, ana_birim="Adet") -> dict:
    """Eski (adi, carpan) veya yeni dict birim kaydını standart dict'e çevirir."""
    if isinstance(kayit, dict):
        ad = (kayit.get("birim_adi") or kayit.get("birim") or "").strip()
        carpan = kayit.get("carpan") or kayit.get("temel_carpan") or "1"
        satis = dict(kayit.get("satis_fiyatlari") or {})
        for i, ad_fiyat in enumerate(SATIS_FIYAT_ADLARI, start=1):
            alan = f"satis_{i}"
            if ad_fiyat not in satis and kayit.get(alan) is not None:
                satis[ad_fiyat] = kayit.get(alan)
        return {
            "birim_adi": ad,
            "carpan": carpan,
            "referans_birim": (kayit.get("referans_birim") or kayit.get("hedef") or ana_birim or "").strip()
            or ana_birim,
            "referans_carpan": kayit.get("referans_carpan") or kayit.get("ust_carpan") or carpan,
            "ifade_kaynak": (kayit.get("ifade_kaynak") or "").strip(),
            "ifade_hedef": (kayit.get("ifade_hedef") or "").strip(),
            "ifade_carpan": kayit.get("ifade_carpan") if kayit.get("ifade_carpan") not in (None, "") else "",
            "id": kayit.get("id"),
            "fiyat_modu": (kayit.get("fiyat_modu") or "manuel").strip().lower() or "manuel",
            "alis_fiyati": kayit.get("alis_fiyati"),
            "satis_fiyatlari": satis,
            "alis_kullanilabilir": bool(kayit.get("alis_kullanilabilir", True)),
            "satis_kullanilabilir": bool(kayit.get("satis_kullanilabilir", True)),
            "varsayilan_goruntuleme": bool(kayit.get("varsayilan_goruntuleme", False)),
            "varsayilan_alis": bool(kayit.get("varsayilan_alis", False)),
            "varsayilan_satis": bool(kayit.get("varsayilan_satis", False)),
            "birim_barkod": (kayit.get("birim_barkod") or "").strip() or None,
            "ondalik": int(kayit.get("ondalik") or 0),
            "aktif": bool(kayit.get("aktif", True)),
        }
    birim_adi = (kayit[0] if kayit else "") or ""
    carpan = kayit[1] if len(kayit) > 1 else "1"
    hedef = kayit[2] if len(kayit) > 2 else ana_birim
    return _birim_kayit_normalize(
        {
            "birim_adi": birim_adi,
            "carpan": carpan,
            "referans_birim": hedef,
            "referans_carpan": carpan,
        },
        ana_birim=ana_birim,
    )


def _birim_orm_to_dict(b: StokBirim) -> dict:
    satis = {}
    for i, ad in enumerate(SATIS_FIYAT_ADLARI, start=1):
        deger = getattr(b, f"satis_{i}", None)
        if deger is not None:
            satis[ad] = f"{Decimal(deger):f}".rstrip("0").rstrip(".")
    return {
        "id": getattr(b, "id", None),
        "birim_adi": b.birim_adi,
        "carpan": f"{Decimal(b.carpan):f}".rstrip("0").rstrip("."),
        "ifade_kaynak": getattr(b, "ifade_kaynak", None) or "",
        "ifade_hedef": getattr(b, "ifade_hedef", None) or "",
        "ifade_carpan": (
            f"{Decimal(b.ifade_carpan):f}".rstrip("0").rstrip(".")
            if getattr(b, "ifade_carpan", None) is not None
            else ""
        ),
        "referans_birim": getattr(b, "referans_birim", None) or "",
        "referans_carpan": (
            f"{Decimal(b.referans_carpan):f}".rstrip("0").rstrip(".")
            if getattr(b, "referans_carpan", None) is not None
            else ""
        ),
        "fiyat_modu": getattr(b, "fiyat_modu", None) or "manuel",
        "alis_fiyati": (
            f"{Decimal(b.alis_fiyati):f}".rstrip("0").rstrip(".")
            if getattr(b, "alis_fiyati", None) is not None
            else ""
        ),
        "satis_fiyatlari": satis,
        "alis_kullanilabilir": bool(getattr(b, "alis_kullanilabilir", True)),
        "satis_kullanilabilir": bool(getattr(b, "satis_kullanilabilir", True)),
        "varsayilan_goruntuleme": bool(getattr(b, "varsayilan_goruntuleme", False)),
        "varsayilan_alis": bool(getattr(b, "varsayilan_alis", False)),
        "varsayilan_satis": bool(getattr(b, "varsayilan_satis", False)),
        "birim_barkod": getattr(b, "birim_barkod", None) or "",
        "ondalik": int(getattr(b, "ondalik", 0) or 0),
        "aktif": bool(getattr(b, "aktif", True)),
    }


KART_TURLERI = (
    "Ticari Mal",
    "Hammadde",
    "Yarı Mamul",
    "Mamul",
    "Sarf Malzeme",
    "Hizmet",
    "Demirbaş",
    "Paket",
)

RESIM_KLASORU = BASE_DIR / "data" / "stok_resimleri"

# İç kullanım / TR GS1 önekleri; varsayılan 869 (Türkiye)
EAN13_ONEK = "869"


def ean13_kontrol_hanesi(on_iki_hane: str) -> str:
    """EAN-13 kontrol hanesini hesaplar (ilk 12 hane verilmeli)."""
    if len(on_iki_hane) != 12 or not on_iki_hane.isdigit():
        raise ValueError("EAN-13 için 12 haneli sayısal gövde gerekir.")
    toplam = 0
    for i, karakter in enumerate(on_iki_hane):
        rakam = int(karakter)
        toplam += rakam if i % 2 == 0 else rakam * 3
    return str((10 - (toplam % 10)) % 10)


def ean13_dogrula(barkod: str) -> bool:
    barkod = (barkod or "").strip()
    if len(barkod) != 13 or not barkod.isdigit():
        return False
    return ean13_kontrol_hanesi(barkod[:12]) == barkod[12]


def ean13_uret(govde_12: str) -> str:
    govde_12 = (govde_12 or "").strip()
    return govde_12 + ean13_kontrol_hanesi(govde_12)


BIRIM_TANIMLAMA_YOLU = "Stok Kartı → «Barkod & Birimler» sekmesi → Alternatif Birimler (birim dönüşümü)"


def birim_anahtari(birim_adi) -> str:
    """Birim adı karşılaştırma anahtarı: büyük/küçük harf ve Türkçe I/İ/ı/i farkı yok sayılır.

    ``ADET`` = ``Adet`` = ``adet``; ``TAKIM`` = ``Takım``; ``UNIT`` = ``Unit``.
    """
    metin = " ".join(str(birim_adi or "").split())
    return metin.replace("İ", "i").replace("I", "i").lower().replace("ı", "i").replace("i\u0307", "i")


class BirimDonusumHatasi(ValueError):
    """Belge birimi stok kartında tanımlı değil (sessizce 1:1 kabul edilmez)."""

    def __init__(self, mesaj: str, urun_kodlari: list[str] | None = None):
        super().__init__(mesaj)
        self.urun_kodlari = list(dict.fromkeys(urun_kodlari or []))


class BirimZatenVar(ValueError):
    """Eklenmek istenen birim, harf/boşluk farkıyla zaten tanımlı."""

    def __init__(self, mevcut_ad: str):
        super().__init__(f"«{mevcut_ad}» birimi zaten tanımlı; yeni kayıt açılmadı.")
        self.mevcut_ad = mevcut_ad


class BagliAlisHatasi(ValueError):
    """Alış lotundan çıkış yapılmış; düzenleme/iptal stok ve maliyet bütünlüğünü bozar."""

    def __init__(self, mesaj: str, bagli_belgeler: list[dict] | None = None):
        super().__init__(mesaj)
        self.bagli_belgeler = list(bagli_belgeler or [])


def _birim_alan(kayit, ad, varsayilan=None):
    if isinstance(kayit, dict):
        return kayit.get(ad, varsayilan)
    return getattr(kayit, ad, varsayilan)


def birim_iliski_kenarlari(birimler, ana_birim="Adet", *, pasif_dahil=False) -> list[tuple[str, Decimal, str]]:
    """Her tanımı 1 kaynak = çarpan * karşılık kenarına çevirir. İfade varsa o esas alınır."""
    ana = (ana_birim or "Adet").strip() or "Adet"
    kenarlar = []
    for b in birimler or []:
        if not pasif_dahil and _birim_alan(b, "aktif", True) is False:
            continue
        ad = str(_birim_alan(b, "birim_adi") or "").strip()
        if not ad or birim_anahtari(ad) == birim_anahtari(ana):
            continue
        kaynak = str(_birim_alan(b, "ifade_kaynak") or "").strip()
        hedef = str(_birim_alan(b, "ifade_hedef") or "").strip()
        ham = _birim_alan(b, "ifade_carpan")
        if kaynak and hedef and ham not in (None, ""):
            carpan = decimal(ham, f"{ad} ilişki çarpanı", Decimal("0.000001"))
            kenarlar.append((kaynak, carpan, hedef))
            continue
        ref = str(_birim_alan(b, "referans_birim") or "").strip() or ana
        ref_c = _birim_alan(b, "referans_carpan")
        if ref_c not in (None, "") and birim_anahtari(ref) != birim_anahtari(ad):
            kenarlar.append((ad, decimal(ref_c, f"{ad} referans çarpanı", Decimal("0.000001")), ref))
            continue
        carpan = decimal(_birim_alan(b, "carpan") or 0, f"{ad} temel çarpanı", Decimal("0"))
        kenarlar.append((ad, carpan, ana))
    return kenarlar


def birim_temel_carpan_haritasi(birimler, ana_birim="Adet", *, pasif_dahil=False) -> dict[str, Decimal]:
    """Birim adı → 1 birim kaç temel birim. Çelişkili zincirde ValueError."""
    ana = (ana_birim or "Adet").strip() or "Adet"
    adlar = {birim_anahtari(ana): ana}
    for b in birimler or []:
        ad = str(_birim_alan(b, "birim_adi") or "").strip()
        if ad:
            adlar[birim_anahtari(ad)] = ad
    faktor: dict[str, Decimal] = {birim_anahtari(ana): Decimal("1")}
    kenarlar = birim_iliski_kenarlari(birimler, ana, pasif_dahil=pasif_dahil)
    for kaynak, _carpan, hedef in kenarlar:
        adlar.setdefault(birim_anahtari(kaynak), kaynak)
        adlar.setdefault(birim_anahtari(hedef), hedef)
    for _ in range(len(kenarlar) + 4):
        ilerleme = False
        for kaynak, carpan, hedef in kenarlar:
            if carpan <= 0:
                continue
            k = birim_anahtari(kaynak)
            h = birim_anahtari(hedef)
            if h in faktor and k not in faktor:
                faktor[k] = carpan * faktor[h]
                ilerleme = True
            elif k in faktor and h not in faktor:
                faktor[h] = faktor[k] / carpan
                ilerleme = True
        if not ilerleme:
            break
    for kaynak, carpan, hedef in kenarlar:
        if carpan <= 0:
            continue
        k = birim_anahtari(kaynak)
        h = birim_anahtari(hedef)
        if k not in faktor or h not in faktor:
            eksik = kaynak if k not in faktor else hedef
            raise ValueError(
                f"«{eksik}» temel birime ({ana}) bağlanamadı. Referans birimi tamamlayın."
            )
        beklenen = carpan * faktor[h]
        fark = abs(faktor[k] - beklenen)
        olcek = max(Decimal("1"), abs(beklenen), abs(faktor[k]))
        if fark > Decimal("0.000000001") * olcek:
            raise ValueError(
                f"Çelişkili dönüşüm: 1 {kaynak} = {carpan} {hedef} "
                f"mevcut tanımlarla uyuşmuyor."
            )
    return {adlar.get(anahtar, anahtar): deger for anahtar, deger in faktor.items()}


def birim_esitlik_metni(kayit, ana_birim="Adet") -> str:
    """Kullanıcının göreceği ilişki cümlesi. İfade yoksa 1 birim = temel karşılık."""
    ana = (ana_birim or "Adet").strip() or "Adet"
    kaynak = str(_birim_alan(kayit, "ifade_kaynak") or "").strip()
    hedef = str(_birim_alan(kayit, "ifade_hedef") or "").strip()
    ham = _birim_alan(kayit, "ifade_carpan")
    if kaynak and hedef and ham not in (None, ""):
        carpan = decimal(ham, "İlişki çarpanı", Decimal("0.000001"))
        metin = format(carpan, "f")
        if "." in metin:
            metin = metin.rstrip("0").rstrip(".")
        return f"1 {kaynak} = {metin} {hedef}"
    ad = str(_birim_alan(kayit, "birim_adi") or "").strip()
    ref = str(_birim_alan(kayit, "referans_birim") or "").strip() or ana
    ref_c = _birim_alan(kayit, "referans_carpan")
    if ref_c in (None, ""):
        ref_c = _birim_alan(kayit, "carpan") or ""
    return f"1 {ad} = {ref_c} {ref}"


class StokService:
    @staticmethod
    def birim_carpani_kesin(stok, birim_adi) -> Decimal:
        """Belge birimi → temel birim katsayısı; tanımsız birimde ``BirimDonusumHatasi``."""
        ana = (getattr(stok, "birim", None) or "Adet").strip() or "Adet"
        hedef = (birim_adi or "").strip()
        if not hedef or birim_anahtari(hedef) == birim_anahtari(ana):
            return Decimal("1")
        for b in getattr(stok, "birimler", None) or []:
            if birim_anahtari(getattr(b, "birim_adi", None)) != birim_anahtari(hedef):
                continue
            if getattr(b, "aktif", True) is False:
                continue
            c = StokService.birim_carpani_bul(stok, hedef, ana)
            if c is not None and c > 0:
                return c
        raise BirimDonusumHatasi(
            f"{getattr(stok, 'stok_kodu', '')} — {getattr(stok, 'stok_adi', '')}: "
            f"«{hedef}» birimi stok kartında tanımlı değil (temel birim: {ana}). "
            f"{BIRIM_TANIMLAMA_YOLU} ekranında «{hedef}» için katsayı tanımlayın "
            f"veya satırda {ana} birimini seçin.",
            [getattr(stok, "stok_kodu", "") or ""],
        )

    @staticmethod
    def belge_birimlerini_dogrula(session, satirlar, belge_adi: str = "Belge", *, mevcut=None) -> None:
        """Yeni belge satırlarında kartta tanımsız birim varsa kaydı tek mesajla engeller.

        ``satirlar`` dict veya ORM satırı olabilir (``urun_kodu`` + ``birim``). Stok kartı
        bulunmayan satırlar (hizmet / serbest satır) bu kontrolün dışındadır. ``mevcut``: düzenlenen
        belgenin kayıtlı satırları; aynı ürün + birimle zaten kayıtlı (geçmiş) satır yeniden engellenmez.
        """
        hata = StokService.belge_birim_sorunu(session, satirlar, belge_adi, mevcut=mevcut)
        if hata is not None:
            raise hata

    @staticmethod
    def belge_birim_sorunu(session, satirlar, belge_adi: str = "Belge", *, mevcut=None, eylem="kaydedilemedi"):
        """``belge_birimlerini_dogrula`` ile aynı denetim; engellemeden hatayı (yoksa None) döner."""
        def _anahtar(s) -> tuple[str, str]:
            al = s.get if isinstance(s, dict) else (lambda k, _s=s: getattr(_s, k, None))
            return (al("urun_kodu") or "").strip(), birim_anahtari(al("birim"))

        eski = {_anahtar(s) for s in (mevcut or [])}
        kartlar: dict[str, StokKarti | None] = {}
        hatalar: list[str] = []
        kodlar: list[str] = []
        for sira, satir in enumerate(satirlar or [], start=1):
            al = satir.get if isinstance(satir, dict) else (lambda k, _s=satir: getattr(_s, k, None))
            kod = (al("urun_kodu") or "").strip()
            if not kod or _anahtar(satir) in eski:
                continue
            if kod not in kartlar:
                kartlar[kod] = session.scalar(
                    select(StokKarti).where(StokKarti.stok_kodu == kod).options(selectinload(StokKarti.birimler))
                )
            kart = kartlar[kod]
            if kart is None:
                continue
            try:
                StokService.birim_carpani_kesin(kart, al("birim") or kart.birim or "Adet")
            except BirimDonusumHatasi as hata:
                hatalar.append(f"{sira}. satır: {hata}")
                if kod not in kodlar:
                    kodlar.append(kod)
        if hatalar:
            return BirimDonusumHatasi(f"{belge_adi} {eylem} — tanımsız birim:\n" + "\n".join(hatalar), kodlar)
        return None

    @staticmethod
    def satir_birim_carpani(session, satir, stok_kodu: str | None = None) -> Decimal:
        """Belge satırında saklanan katsayı; eski satırlarda (NULL) kartın güncel katsayısı."""
        kayitli = getattr(satir, "birim_carpani", None)
        if kayitli not in (None, ""):
            c = Decimal(str(kayitli))
            if c > 0:
                return c
        kod = (stok_kodu or getattr(satir, "urun_kodu", None) or "").strip()
        if not kod:
            return Decimal("1")
        stok = session.scalar(
            select(StokKarti).where(StokKarti.stok_kodu == kod).options(selectinload(StokKarti.birimler))
        )
        if stok is None:
            return Decimal("1")
        return StokService.birim_carpani(stok, getattr(satir, "birim", None), stok.birim or "Adet")

    @staticmethod
    def birim_carpani_bul(stok_veya_birimler, birim_adi, ana_birim="Adet") -> Decimal | None:
        """1 kaynak birim = kaç temel birim; kartta tanımsız / pasif / katsayısız birimde None."""
        hedef = birim_anahtari(birim_adi)
        if hasattr(stok_veya_birimler, "birim"):
            ana = (getattr(stok_veya_birimler, "birim", None) or ana_birim or "Adet").strip()
            birimler = list(getattr(stok_veya_birimler, "birimler", None) or [])
        else:
            ana = (ana_birim or "Adet").strip()
            birimler = list(stok_veya_birimler or [])
        if not hedef or hedef == birim_anahtari(ana):
            return Decimal("1")
        aktif = False
        for b in birimler:
            if birim_anahtari(_birim_alan(b, "birim_adi")) != hedef:
                continue
            if _birim_alan(b, "aktif", True) is False:
                continue
            aktif = True
            break
        if not aktif:
            return None
        try:
            harita = birim_temel_carpan_haritasi(birimler, ana)
        except ValueError:
            return None
        for ad, carpan in harita.items():
            if birim_anahtari(ad) == hedef and carpan > 0:
                return carpan
        return None

    @staticmethod
    def birim_carpani(stok_veya_birimler, birim_adi, ana_birim="Adet") -> Decimal:
        """1 kaynak birim = kaç temel birim. Bilinmeyen birim → 1.

        Yalnız geçmiş kayıtların okunması içindir (o kayıtlar bu kuralla işlendi). Yeni işlemde
        ``birim_carpani_kesin`` / ``temel_miktara_cevir`` kullanılır; tanımsız birim sessizce 1 sayılmaz.
        """
        c = StokService.birim_carpani_bul(stok_veya_birimler, birim_adi, ana_birim)
        return c if c is not None else Decimal("1")

    @staticmethod
    def _birim_carpani_zorunlu(stok_veya_birimler, birim_adi, ana_birim="Adet") -> Decimal:
        c = StokService.birim_carpani_bul(stok_veya_birimler, birim_adi, ana_birim)
        if c is not None:
            return c
        kod = getattr(stok_veya_birimler, "stok_kodu", "") or ""
        ana = (getattr(stok_veya_birimler, "birim", None) or ana_birim or "Adet").strip() or "Adet"
        raise BirimDonusumHatasi(
            (f"{kod}: " if kod else "")
            + f"«{(birim_adi or '').strip()}» birimi için dönüşüm tanımlı değil (temel birim: {ana}); "
            f"katsayı 1 kabul edilmez. {BIRIM_TANIMLAMA_YOLU} ekranında katsayı tanımlayın.",
            [kod] if kod else [],
        )

    @staticmethod
    def temel_miktara_cevir(miktar, birim_adi, stok_veya_birimler, ana_birim="Adet") -> Decimal:
        """Evrak miktarını temel stok birimine çevirir; tanımsız birimde ``BirimDonusumHatasi``."""
        m = Decimal(str(miktar or 0))
        c = StokService._birim_carpani_zorunlu(stok_veya_birimler, birim_adi, ana_birim)
        return (m * c).quantize(Decimal("0.000001"))

    @staticmethod
    def birim_fiyati_getir(
        stok,
        birim_adi,
        *,
        fiyat_adi="SATIŞ FİYATI 1",
        alis=False,
    ) -> Decimal | None:
        """Birime özel manuel fiyat; yoksa otomatik modda temel×çarpan; yoksa None.

        None = fiyat tanımsız (sessizce 0 kullanma).
        """
        birim_adi = (birim_adi or "").strip()
        ana = (getattr(stok, "birim", None) or "Adet").strip() or "Adet"
        carpan = StokService.birim_carpani(stok, birim_adi, ana)

        # Temel kart fiyatları
        ana_map = {}
        for f in getattr(stok, "fiyatlar", None) or []:
            ana_map[(f.fiyat_adi or "").strip().upper()] = Decimal(str(f.tutar))

        hedef_kayit = None
        for b in getattr(stok, "birimler", None) or []:
            if birim_anahtari(b.birim_adi) == birim_anahtari(birim_adi):
                hedef_kayit = b
                break

        if hedef_kayit is None and birim_adi and birim_anahtari(birim_adi) != birim_anahtari(ana):
            return None
        if birim_anahtari(birim_adi) == birim_anahtari(ana) or hedef_kayit is None:
            if alis:
                v = ana_map.get("ALIŞ FİYATI")
                return v
            return ana_map.get((fiyat_adi or "").strip().upper())

        mod = (getattr(hedef_kayit, "fiyat_modu", None) or "manuel").lower()
        if alis:
            manuel = getattr(hedef_kayit, "alis_fiyati", None)
            if mod.startswith("oto"):
                temel = ana_map.get("ALIŞ FİYATI")
                if temel is None:
                    return Decimal(str(manuel)) if manuel is not None else None
                return (temel * carpan).quantize(Decimal("0.0001"))
            if manuel is not None:
                return Decimal(str(manuel))
            return None

        # Satış 1-10
        idx = None
        ad_u = (fiyat_adi or "").strip().upper()
        for i, ad in enumerate(SATIS_FIYAT_ADLARI, start=1):
            if ad.upper() == ad_u:
                idx = i
                break
        if idx is None:
            idx = 1
            ad_u = "SATIŞ FİYATI 1"
        manuel = getattr(hedef_kayit, f"satis_{idx}", None)
        if mod.startswith("oto"):
            temel = ana_map.get(ad_u)
            if temel is None:
                return Decimal(str(manuel)) if manuel is not None else None
            return (temel * carpan).quantize(Decimal("0.0001"))
        if manuel is not None:
            return Decimal(str(manuel))
        return None

    @staticmethod
    def birimleri_dict_listesi(stok) -> list[dict]:
        return [_birim_orm_to_dict(b) for b in (getattr(stok, "birimler", None) or [])]

    @staticmethod
    def birim_donusum_onizleme(miktar, kaynak_birim, hedef_birim, stok_veya_birimler, ana_birim="Adet"):
        """Kaynak→hedef ve kaynak→temel önizleme; tanımsız birimde ``BirimDonusumHatasi``."""
        kaynak_c = StokService._birim_carpani_zorunlu(stok_veya_birimler, kaynak_birim, ana_birim)
        hedef_c = StokService._birim_carpani_zorunlu(stok_veya_birimler, hedef_birim, ana_birim)
        m = Decimal(str(miktar or 0))
        temel = m * kaynak_c
        hedef_miktar = (temel / hedef_c) if hedef_c > 0 else Decimal("0")
        return {
            "temel_miktar": temel,
            "hedef_miktar": hedef_miktar,
            "kaynak_carpan": kaynak_c,
            "hedef_carpan": hedef_c,
        }

    @staticmethod
    def varsayilanlari_hazirla():
        RESIM_KLASORU.mkdir(parents=True, exist_ok=True)
        with get_session() as session:
            ana = session.scalar(select(Depo).where(Depo.ad == "ANA DEPO"))
            if not ana:
                session.add(
                    Depo(kod="ANA", ad="ANA DEPO", aktif=True, varsayilan=True)
                )
            else:
                if not getattr(ana, "kod", None):
                    ana.kod = "ANA"
                if not any(
                    bool(getattr(d, "varsayilan", False))
                    for d in session.scalars(select(Depo)).all()
                ):
                    ana.varsayilan = True
            baslangic = {
                "rapor_grubu": ("GENEL", "HAMMADDE", "MAMUL", "SARF"),
                "renk": ("BEYAZ", "SİYAH", "GRİ", "MAVİ", "KIRMIZI", "YEŞİL"),
                "birim": ("Adet",),
            }
            for tur, degerler in baslangic.items():
                mevcut = {
                    birim_anahtari(a)
                    for a in session.scalars(select(StokSecenek.ad).where(StokSecenek.tur == tur))
                }
                for ad in degerler:
                    if birim_anahtari(ad) not in mevcut:
                        session.add(StokSecenek(tur=tur, ad=ad))

    @staticmethod
    def depolar(aktif_only: bool = True, *, konsinye_dahil: bool = False):
        with get_session() as session:
            q = select(Depo).order_by(Depo.ad)
            if aktif_only:
                q = q.where(Depo.aktif.is_(True))
            depolar = list(session.scalars(q).all())
            if konsinye_dahil:
                return depolar
            from database.konsinye_service import KonsinyeService

            return [d for d in depolar if not KonsinyeService.sanal_depo_mu(d.ad)]

    @staticmethod
    def depo_getir(depo_id: int) -> Depo | None:
        with get_session() as session:
            return session.get(Depo, int(depo_id))

    @staticmethod
    def _depo_normalize(metin: str) -> str:
        return (metin or "").strip()

    @staticmethod
    def depo_ekle(
        ad,
        *,
        kod: str | None = None,
        aciklama: str | None = None,
        aktif: bool = True,
        varsayilan: bool = False,
    ):
        from database.access import yazma_zorunlu
        from database.user_audit import audit_document

        yazma_zorunlu("stok_duzenleme", "yeni_kayit")
        ad_n = StokService._depo_normalize(ad).upper()
        kod_n = StokService._depo_normalize(kod or ad_n).upper()
        if not ad_n:
            raise ValueError("Depo adı zorunludur.")
        if not kod_n:
            raise ValueError("Depo kodu zorunludur.")
        with get_session() as session:
            ad_cakisan = session.scalar(
                select(Depo).where(func.lower(Depo.ad) == ad_n.lower())
            )
            if ad_cakisan:
                raise ValueError(f"Bu firma içinde «{ad_cakisan.ad}» adlı depo zaten var.")
            kod_cakisan = session.scalar(
                select(Depo).where(
                    Depo.kod.is_not(None),
                    func.lower(Depo.kod) == kod_n.lower(),
                )
            )
            if kod_cakisan:
                raise ValueError(f"Bu firma içinde «{kod_cakisan.kod}» kodlu depo zaten var.")
            if varsayilan:
                for d in session.scalars(select(Depo).where(Depo.varsayilan.is_(True))).all():
                    d.varsayilan = False
            depo = Depo(
                kod=kod_n,
                ad=ad_n,
                aciklama=(aciklama or None),
                aktif=bool(aktif),
                varsayilan=bool(varsayilan),
            )
            session.add(depo)
            session.flush()
            depo_id = int(depo.id)
            audit_document(
                "depo_olustur",
                modul="stok",
                kayit_id=str(depo_id),
                yeni={"kod": kod_n, "ad": ad_n, "varsayilan": bool(varsayilan)},
            )
            # Geriye uyum: eski çağrılar Depo nesnesi bekleyebilir
            return session.get(Depo, depo_id)

    @staticmethod
    def depo_kullanim_ozeti(depo_id: int) -> dict:
        """Silme öncesi ilişki sayıları."""
        from database.models.stok_sayim import StokSayimFisi

        with get_session() as session:
            depo = session.get(Depo, int(depo_id))
            if depo is None:
                raise ValueError("Depo bulunamadı.")
            lot_adet = int(
                session.scalar(
                    select(func.count()).select_from(StokLotu).where(StokLotu.depo_id == depo.id)
                )
                or 0
            )
            bakiye = session.scalar(
                select(func.coalesce(func.sum(StokLotu.kalan_miktar), 0)).where(
                    StokLotu.depo_id == depo.id
                )
            )
            hareket = int(
                session.scalar(
                    select(func.count())
                    .select_from(StokHareketi)
                    .where(StokHareketi.depo_id == depo.id)
                )
                or 0
            )
            sayim = 0
            try:
                sayim = int(
                    session.scalar(
                        select(func.count())
                        .select_from(StokSayimFisi)
                        .where(StokSayimFisi.depo_id == depo.id)
                    )
                    or 0
                )
            except Exception:
                sayim = 0
            transfer = int(
                session.scalar(
                    select(func.count())
                    .select_from(DepoTransferFisi)
                    .where(
                        (DepoTransferFisi.cikis_depo == depo.ad)
                        | (DepoTransferFisi.giris_depo == depo.ad)
                    )
                )
                or 0
            )
            bakiye_d = Decimal(str(bakiye or 0))
            engel = bakiye_d != 0 or hareket > 0 or lot_adet > 0 or sayim > 0 or transfer > 0
            return {
                "depo_id": depo.id,
                "kod": getattr(depo, "kod", None) or "",
                "ad": depo.ad,
                "varsayilan": bool(getattr(depo, "varsayilan", False)),
                "lot_adet": lot_adet,
                "bakiye": bakiye_d,
                "hareket": hareket,
                "sayim": sayim,
                "transfer": transfer,
                "silinebilir": not engel,
            }

    @staticmethod
    def depo_sil(depo_id: int) -> None:
        from database.access import yazma_zorunlu
        from database.user_audit import audit_document

        yazma_zorunlu("stok_duzenleme", "silme")
        ozet = StokService.depo_kullanim_ozeti(depo_id)
        if ozet["varsayilan"]:
            raise ValueError(
                "Varsayılan depo silinemez. Önce başka bir depoyu varsayılan yapın."
            )
        if not ozet["silinebilir"]:
            raise ValueError(
                f"«{ozet['kod']} / {ozet['ad']}» deposu silinemez. "
                f"Lot: {ozet['lot_adet']}, bakiye: {ozet['bakiye']}, "
                f"hareket: {ozet['hareket']}, sayım: {ozet['sayim']}, "
                f"transfer: {ozet['transfer']}. İsterseniz pasife alabilirsiniz."
            )
        with get_session() as session:
            depo = session.get(Depo, int(depo_id))
            if depo is None:
                raise ValueError("Depo bulunamadı.")
            eski = {"kod": depo.kod, "ad": depo.ad}
            session.delete(depo)
            session.flush()
            audit_document(
                "depo_sil",
                modul="stok",
                kayit_id=str(depo_id),
                eski=eski,
            )

    @staticmethod
    def depo_pasife_al(depo_id: int) -> None:
        from database.access import yazma_zorunlu
        from database.user_audit import audit_document

        yazma_zorunlu("stok_duzenleme", "duzenleme")
        with get_session() as session:
            depo = session.get(Depo, int(depo_id))
            if depo is None:
                raise ValueError("Depo bulunamadı.")
            if getattr(depo, "varsayilan", False):
                raise ValueError(
                    "Varsayılan depo pasife alınamaz. Önce başka bir varsayılan seçin."
                )
            eski = {"aktif": depo.aktif}
            depo.aktif = False
            session.flush()
            audit_document(
                "depo_pasife",
                modul="stok",
                kayit_id=str(depo.id),
                eski=eski,
                yeni={"aktif": False, "kod": depo.kod, "ad": depo.ad},
            )

    @staticmethod
    def depo_varsayilan_yap(depo_id: int) -> None:
        from database.access import yazma_zorunlu
        from database.user_audit import audit_document

        yazma_zorunlu("stok_duzenleme", "duzenleme")
        with get_session() as session:
            depo = session.get(Depo, int(depo_id))
            if depo is None:
                raise ValueError("Depo bulunamadı.")
            if not depo.aktif:
                raise ValueError("Pasif depo varsayılan yapılamaz.")
            for d in session.scalars(select(Depo).where(Depo.varsayilan.is_(True))).all():
                d.varsayilan = False
            depo.varsayilan = True
            session.flush()
            audit_document(
                "depo_varsayilan",
                modul="stok",
                kayit_id=str(depo.id),
                yeni={"kod": depo.kod, "ad": depo.ad},
            )

    @staticmethod
    def _secenek_ekle(session, tur: str, ad: str) -> None:
        """StokSecenek ekler; Türkçe İ / unique çakışmalarında sessizce geçilir."""
        deger = (ad or "").strip()
        if not deger:
            return
        mevcut = session.scalar(
            select(StokSecenek).where(StokSecenek.tur == tur, StokSecenek.ad == deger)
        )
        if mevcut:
            return
        mevcut = session.scalar(
            select(StokSecenek).where(
                StokSecenek.tur == tur,
                func.lower(StokSecenek.ad) == deger.lower(),
            )
        )
        if mevcut:
            return
        try:
            with session.begin_nested():
                session.add(StokSecenek(tur=tur, ad=deger))
                session.flush()
        except IntegrityError:
            pass

    @staticmethod
    def secenekleri_listele(tur):
        with get_session() as session:
            return list(
                session.scalars(
                    select(StokSecenek.ad).where(StokSecenek.tur == tur).order_by(StokSecenek.ad)
                ).all()
            )

    @staticmethod
    def hizli_satis_filtre_degerleri(tur: str) -> list[str]:
        """Ürün Ekle filtreleri: StokSecenek + stok kartlarındaki distinct değerler.

        Yalnızca ``rapor_grubu`` / ``marka`` için kart alanlarını birleştirir;
        seçenek tablosu boş olsa bile kartlarda varsa listelenir.
        """
        tur_n = (tur or "").strip()
        if tur_n not in ("rapor_grubu", "marka"):
            return StokService.secenekleri_listele(tur_n)
        with get_session() as session:
            secenekler = list(
                session.scalars(
                    select(StokSecenek.ad).where(StokSecenek.tur == tur_n)
                ).all()
            )
            kolon = StokKarti.rapor_grubu if tur_n == "rapor_grubu" else StokKarti.marka
            kart_degerleri = list(
                session.scalars(
                    select(kolon)
                    .where(kolon.is_not(None), kolon != "")
                    .distinct()
                ).all()
            )
            grup_adlari: list[str] = []
            if tur_n == "rapor_grubu":
                try:
                    from database.models.stok import StokGrubu

                    grup_adlari = list(
                        session.scalars(
                            select(StokGrubu.ad)
                            .where(
                                StokGrubu.ad.is_not(None),
                                StokGrubu.ad != "",
                                StokGrubu.aktif.is_(True),
                            )
                            .distinct()
                        ).all()
                    )
                except Exception:
                    grup_adlari = []
        birlesik: dict[str, str] = {}
        for ad in (*secenekler, *kart_degerleri, *grup_adlari):
            temiz = " ".join(str(ad or "").split())
            if temiz:
                birlesik.setdefault(temiz.casefold(), temiz)
        return sorted(birlesik.values(), key=lambda s: s.casefold())

    @staticmethod
    def secenek_ekle(tur, ad):
        ad = (ad or "").strip()
        if tur not in STOK_SECENEK_TURLERI:
            raise ValueError("Geçersiz seçenek türü.")
        if not ad:
            raise ValueError("Seçenek adı boş olamaz.")
        with get_session() as session:
            mevcut = session.scalar(
                select(StokSecenek).where(
                    StokSecenek.tur == tur,
                    func.lower(StokSecenek.ad) == ad.lower(),
                )
            )
            if mevcut:
                return mevcut.ad
            session.add(StokSecenek(tur=tur, ad=ad))
            session.flush()
            return ad

    @staticmethod
    def birim_listesi(sabitler=()) -> list[str]:
        """Genel birim listesi: Adet başta, sabitler + kayıtlı birimler; harf/boşluk farkı tekrarı yok."""
        sonuc, gorulen = [], set()
        for ad in ("Adet", *sabitler, *StokService.secenekleri_listele("birim")):
            temiz = " ".join(str(ad or "").split())
            if temiz and birim_anahtari(temiz) not in gorulen:
                gorulen.add(birim_anahtari(temiz))
                sonuc.append(temiz)
        return sonuc

    @staticmethod
    def birim_kisa_kodlari() -> dict[str, str]:
        """birim_anahtari(ad) → kısa kod (tablo henüz yoksa boş)."""
        with get_session() as session:
            StokBirimKisaKod.__table__.create(bind=session.connection(), checkfirst=True)
            return {birim_anahtari(k.birim_adi): k.kisa_kod for k in session.scalars(select(StokBirimKisaKod))}

    @staticmethod
    def birim_tanimi_ekle(ad, kisa_kod=None, sabitler=()) -> str:
        """Genel listeye yeni birim ekler; aynı ad (harf/boşluk farkı dahil) veya kısa kod varsa ValueError.

        Dönüşüm katsayısı burada tanımlanmaz; stok kartında kullanıcıdan alınır.
        """
        ad = " ".join(str(ad or "").split())
        kisa = " ".join(str(kisa_kod or "").split())
        if not ad:
            raise ValueError("Birim adı boş olamaz.")
        if len(ad) > 30:
            raise ValueError("Birim adı en fazla 30 karakter olabilir.")
        if len(kisa) > 10:
            raise ValueError("Kısa kod en fazla 10 karakter olabilir.")
        anahtar = birim_anahtari(ad)
        for mevcut in StokService.birim_listesi(sabitler):
            if birim_anahtari(mevcut) == anahtar:
                raise BirimZatenVar(mevcut)
        with get_session() as session:
            StokBirimKisaKod.__table__.create(bind=session.connection(), checkfirst=True)
            if kisa:
                for k in session.scalars(select(StokBirimKisaKod)):
                    if birim_anahtari(k.kisa_kod) == birim_anahtari(kisa):
                        raise ValueError(f"«{kisa}» kısa kodu «{k.birim_adi}» biriminde kullanılıyor.")
                session.add(StokBirimKisaKod(birim_adi=ad, kisa_kod=kisa))
            session.add(StokSecenek(tur="birim", ad=ad))
        return ad

    @staticmethod
    def raf_omru_secenekleri():
        """Kayıtlı raf ömrü tarihlerini gg.aa.yyyy listesi olarak döndürür."""
        with get_session() as session:
            tarihler = list(
                session.scalars(
                    select(StokKarti.raf_omru)
                    .where(StokKarti.raf_omru.is_not(None))
                    .distinct()
                    .order_by(StokKarti.raf_omru.desc())
                ).all()
            )
            return [t.strftime("%d.%m.%Y") for t in tarihler if t]

    @staticmethod
    def kart_turu_secenekleri(varsayilanlar):
        ekstra = StokService.secenekleri_listele("kart_turu")
        return list(dict.fromkeys([*(varsayilanlar or []), *ekstra]))

    @staticmethod
    def _barkod_kullaniliyor_mu(session, barkod: str, haric_stok_id=None) -> bool:
        kod = (barkod or "").strip()
        if not kod:
            return False
        q1 = select(StokKarti.id).where(StokKarti.barkod == kod)
        q2 = select(StokBarkod.id).where(StokBarkod.barkod == kod)
        q3 = select(StokBirim.id).where(StokBirim.birim_barkod == kod)
        if haric_stok_id:
            hid = int(haric_stok_id)
            q1 = q1.where(StokKarti.id != hid)
            q2 = q2.where(StokBarkod.stok_id != hid)
            q3 = q3.where(StokBirim.stok_id != hid)
        return (
            session.scalar(q1) is not None
            or session.scalar(q2) is not None
            or session.scalar(q3) is not None
        )

    @staticmethod
    def _birimleri_sessiona_yaz(session, stok, birimler: list, *, ana_birim: str | None = None,
                                ana_degisimi: bool = False) -> list[dict]:
        """Birim satırlarını stok'a yazar (transaction içinde). Eski/yeni özeti döner."""
        ana = (ana_birim or stok.birim or "Adet").strip() or "Adet"
        eski = [
            {
                "birim_adi": b.birim_adi,
                "carpan": str(b.carpan),
                "birim_barkod": b.birim_barkod,
                "aktif": b.aktif,
            }
            for b in list(stok.birimler or [])
        ]
        mevcutlar = {birim_anahtari(b.birim_adi): b for b in list(stok.birimler or [])}
        hazir = []
        gorulen_ad = set()
        gorulen_barkod = set()
        for ham in birimler or []:
            kayit = _birim_kayit_normalize(ham, ana_birim=ana)
            ad = kayit["birim_adi"]
            if not ad:
                raise ValueError("Birim adı boş olamaz.")
            if birim_anahtari(ad) == birim_anahtari(ana):
                # Ana birim satırı: katsayı 1 olmalı; DB'ye alternatif olarak yazılmaz
                try:
                    c_ana = decimal(kayit["carpan"], "Ana birim katsayısı", Decimal("1"))
                except Exception:
                    c_ana = Decimal("1")
                if c_ana != 1:
                    raise ValueError("Ana birim dönüşüm katsayısı 1 olmalıdır.")
                continue
            if birim_anahtari(ad) in gorulen_ad:
                raise ValueError(f"Aynı stokta «{ad}» birimi birden fazla tanımlı.")
            gorulen_ad.add(birim_anahtari(ad))
            hazir.append(kayit)
        for bayrak in ("varsayilan_goruntuleme", "varsayilan_alis", "varsayilan_satis"):
            secilen = [k["birim_adi"] for k in hazir if k.get(bayrak)]
            if len(secilen) > 1:
                raise ValueError("Her kullanım için aynı anda tek varsayılan birim seçilir.")
        pasif = {birim_anahtari(k["birim_adi"]) for k in hazir if not k.get("aktif", True)}
        for kayit in hazir:
            if not kayit.get("aktif", True):
                continue
            for aday in (kayit.get("referans_birim"), kayit.get("ifade_kaynak"), kayit.get("ifade_hedef")):
                if aday and birim_anahtari(aday) in pasif:
                    raise ValueError(
                        f"«{kayit['birim_adi']}» pasif «{aday}» birimine bağlı. Önce bağlı tanımı çözün."
                    )
        aktifler = [k for k in hazir if k.get("aktif", True)]
        harita = birim_temel_carpan_haritasi(aktifler, ana) if aktifler else {ana: Decimal("1")}
        for kayit in hazir:
            ad = kayit["birim_adi"]
            bulunan = None
            for harita_ad, harita_c in harita.items():
                if birim_anahtari(harita_ad) == birim_anahtari(ad):
                    bulunan = harita_c
                    break
            if kayit.get("aktif", True):
                if bulunan is None or bulunan <= 0:
                    raise ValueError(
                        f"«{ad}» birimi ana birime ({ana}) bağlanamadı. Zinciri tamamlayın."
                    )
                kayit["carpan"] = bulunan
            else:
                kayit["carpan"] = decimal(kayit.get("carpan") or 0, f"{ad} temel çarpanı", Decimal("0.000001"))
            carpan_d = decimal(kayit["carpan"], f"{ad} temel çarpanı", Decimal("0.000001"))
            if carpan_d <= 0:
                raise ValueError(f"«{ad}» dönüşüm katsayısı sıfır veya negatif olamaz.")
            kayit["_carpan_d"] = carpan_d
        tutulan = set()
        for kayit in hazir:
            ad = kayit["birim_adi"]
            carpan_d = kayit["_carpan_d"]
            bb = kayit.get("birim_barkod")
            if bb:
                if bb.casefold() in {x.casefold() for x in gorulen_barkod}:
                    raise ValueError(f"Birim barkodu mükerrer: {bb}")
                gorulen_barkod.add(bb)
                # Aynı stokun ana barkodu veya ek barkodları
                ana_bk = (getattr(stok, "barkod", None) or "").strip()
                if ana_bk and ana_bk.casefold() == bb.casefold():
                    raise ValueError(
                        f"«{bb}» barkodu bu stokun ana barkodu olarak kayıtlı."
                    )
                for ekstra in list(getattr(stok, "barkodlar", None) or []):
                    ek = (getattr(ekstra, "barkod", None) or "").strip()
                    if ek and ek.casefold() == bb.casefold():
                        raise ValueError(
                            f"«{bb}» barkodu bu stokun başka bir barkod kaydında kullanılıyor."
                        )
                if StokService._barkod_kullaniliyor_mu(session, bb, haric_stok_id=stok.id):
                    raise ValueError(
                        f"«{bb}» barkodu başka bir stokta veya birimde kullanılıyor."
                    )
            ref_c = kayit.get("referans_carpan")
            ref_c_d = None
            if ref_c not in (None, ""):
                ref_c_d = decimal(ref_c, f"{ad} referans çarpanı", Decimal("0.000001"))
                if ref_c_d <= 0:
                    raise ValueError(f"«{ad}» referans katsayısı sıfırdan büyük olmalıdır.")
            alis_d = None
            if kayit.get("alis_fiyati") not in (None, ""):
                alis_d = decimal(kayit["alis_fiyati"], f"{ad} alış", None)
                if alis_d < 0:
                    raise ValueError(f"«{ad}» alış fiyatı negatif olamaz.")
            satis_kwargs = {}
            for i, fiyat_adi in enumerate(SATIS_FIYAT_ADLARI, start=1):
                ham_f = (kayit.get("satis_fiyatlari") or {}).get(fiyat_adi)
                if ham_f not in (None, ""):
                    tutar = decimal(ham_f, fiyat_adi, None)
                    if tutar < 0:
                        raise ValueError(f"{fiyat_adi} negatif olamaz.")
                    satis_kwargs[f"satis_{i}"] = tutar
            ifade_c = None
            if kayit.get("ifade_carpan") not in (None, ""):
                ifade_c = decimal(kayit["ifade_carpan"], f"{ad} ilişki çarpanı", Decimal("0.000001"))
                if ifade_c <= 0:
                    raise ValueError(f"«{ad}» ilişki çarpanı sıfırdan büyük olmalıdır.")
            alanlar = dict(
                birim_adi=ad,
                carpan=carpan_d,
                referans_birim=(kayit.get("referans_birim") or ana).strip() or ana,
                referans_carpan=ref_c_d if ref_c_d is not None else carpan_d,
                ifade_kaynak=(kayit.get("ifade_kaynak") or "").strip() or None,
                ifade_hedef=(kayit.get("ifade_hedef") or "").strip() or None,
                ifade_carpan=ifade_c,
                fiyat_modu="otomatik"
                if (kayit.get("fiyat_modu") or "").startswith("oto")
                else "manuel",
                alis_fiyati=alis_d,
                alis_kullanilabilir=bool(kayit.get("alis_kullanilabilir", True)),
                satis_kullanilabilir=bool(kayit.get("satis_kullanilabilir", True)),
                varsayilan_goruntuleme=bool(kayit.get("varsayilan_goruntuleme", False)),
                varsayilan_alis=bool(kayit.get("varsayilan_alis", False)),
                varsayilan_satis=bool(kayit.get("varsayilan_satis", False)),
                birim_barkod=bb,
                ondalik=max(0, min(6, int(kayit.get("ondalik") or 0))),
                aktif=bool(kayit.get("aktif", True)),
                **satis_kwargs,
            )
            mevcut = mevcutlar.get(birim_anahtari(ad))
            if mevcut is None:
                stok.birimler.append(StokBirim(**alanlar))
            else:
                for alan, deger in alanlar.items():
                    setattr(mevcut, alan, deger)
                for i in range(1, 11):
                    if f"satis_{i}" not in satis_kwargs:
                        setattr(mevcut, f"satis_{i}", None)
            tutulan.add(birim_anahtari(ad))
            StokService._secenek_ekle(session, "birim", ad)
        for anahtar, mevcut in mevcutlar.items():
            if anahtar in tutulan:
                continue
            ozet = StokService.birim_kullanim_ozeti(session, stok, mevcut.birim_adi, hazir)
            if ana_degisimi:
                # Hareketsiz kartta doğrulanmış ana birim değişimi: ana birime geçen satır
                # kaldırılır, karta ait tedarikçi fiyatı aynı işlemde uyarlanır.
                kalan = [t for t in ozet["belgeler"] if t != "tedarikci_fiyatlari"]
                ozet = {"kullanildi": bool(kalan), "belgeler": kalan,
                        "referans": [] if anahtar == birim_anahtari(ana) else ozet["referans"]}
            if ozet["kullanildi"] or ozet["referans"]:
                raise ValueError(
                    f"«{mevcut.birim_adi}» kullanıldığı veya başka tanımın referansı olduğu için silinemez. "
                    "Pasife alın."
                )
            stok.birimler.remove(mevcut)
            session.delete(mevcut)
        yeni = [
            {
                "birim_adi": b.birim_adi,
                "carpan": str(b.carpan),
                "birim_barkod": b.birim_barkod,
                "aktif": b.aktif,
            }
            for b in list(stok.birimler or [])
        ]
        return [{"eski": eski, "yeni": yeni}]

    @staticmethod
    def birim_kullanim_ozeti(session, stok, birim_adi, taslak=None) -> dict:
        """Birimin belgede kullanımı ve başka tanımın referansı. Tahminle silme yok."""
        from sqlalchemy import inspect as sa_inspect

        ad = (birim_adi or "").strip()
        kod = (getattr(stok, "stok_kodu", None) or "").strip()
        kullanildi = False
        belgeler = []
        if kod and ad:
            bind = session.get_bind()
            insp = sa_inspect(bind)
            for tablo in insp.get_table_names():
                kolonlar = {c["name"] for c in insp.get_columns(tablo)}
                if "birim" not in kolonlar or "urun_kodu" not in kolonlar:
                    continue
                satir = session.execute(
                    text(
                        f'SELECT 1 FROM "{tablo}" '
                        'WHERE "urun_kodu" = :kod AND lower(trim("birim")) = lower(:birim) '
                        "LIMIT 1"
                    ),
                    {"kod": kod, "birim": ad},
                ).first()
                if satir:
                    kullanildi = True
                    belgeler.append(tablo)
        referans = []
        for kayit in taslak or []:
            if birim_anahtari(kayit.get("birim_adi")) == birim_anahtari(ad):
                continue
            adaylar = [
                kayit.get("referans_birim"),
                kayit.get("ifade_kaynak"),
                kayit.get("ifade_hedef"),
            ]
            if any(birim_anahtari(x) == birim_anahtari(ad) for x in adaylar if x):
                referans.append(kayit.get("birim_adi"))
        return {"kullanildi": kullanildi, "belgeler": belgeler, "referans": referans}

    @staticmethod
    def stok_birimleri_kaydet(
        stok_id: int,
        birimler: list,
        *,
        varsayilan_goruntuleme_birim: str | None = None,
        varsayilan_alis_birim: str | None = None,
        varsayilan_satis_birim: str | None = None,
        ana_birim: str | None = None,
    ) -> dict:
        """Birim Dönüştürücü kaydı — tek transaction, audit."""
        from database.access import yazma_zorunlu
        from database.session_manager import oturum
        from database.user_audit import audit_document

        yazma_zorunlu("stok_duzenleme", "duzenleme")
        if not stok_id:
            raise ValueError("Birim kaydı için önce stok kartını kaydedin.")
        if not oturum.firma_secili:
            raise ValueError("Aktif firma seçilmedi. Birim kaydı yapılamaz.")
        from database import stok_kart_kilit as kilit
        from database import stok_kart_kullanim_service as kul

        with get_session() as session:
            stok = kilit.kart_kilitle(session, int(stok_id))
            if stok is None or getattr(stok, "is_deleted", False):
                raise ValueError("Stok kartı bulunamadı veya silinmiş.")
            # Firma bağlamı: company_db zaten firma-scoped
            yeni_ana = (ana_birim or "").strip()
            if yeni_ana and stok.birim and birim_anahtari(yeni_ana) != birim_anahtari(stok.birim):
                raise kul.BirimOnayGerekli(
                    f"Kartın güncel ana birimi «{stok.birim}». Ana birim yalnız Stok Kartı ekranından "
                    "değiştirilir; Birim Dönüştürücü'yü yeniden açın.")
            if ana_birim:
                stok.birim = (ana_birim or "").strip() or stok.birim
            ozet = StokService._birimleri_sessiona_yaz(
                session, stok, birimler, ana_birim=stok.birim
            )
            if varsayilan_goruntuleme_birim is not None:
                stok.varsayilan_goruntuleme_birim = (
                    (varsayilan_goruntuleme_birim or "").strip() or None
                )
            if varsayilan_alis_birim is not None:
                stok.varsayilan_alis_birim = ((varsayilan_alis_birim or "").strip() or None)
            if varsayilan_satis_birim is not None:
                stok.varsayilan_satis_birim = ((varsayilan_satis_birim or "").strip() or None)
            for b in stok.birimler:
                if b.varsayilan_goruntuleme and not stok.varsayilan_goruntuleme_birim:
                    stok.varsayilan_goruntuleme_birim = b.birim_adi
                if b.varsayilan_alis and not stok.varsayilan_alis_birim:
                    stok.varsayilan_alis_birim = b.birim_adi
                if b.varsayilan_satis and not stok.varsayilan_satis_birim:
                    stok.varsayilan_satis_birim = b.birim_adi
            session.flush()
            audit_document(
                "stok_birim_kaydet",
                modul="stok",
                kayit_id=str(stok.id),
                eski=ozet[0]["eski"] if ozet else None,
                yeni={
                    "birimler": ozet[0]["yeni"] if ozet else [],
                    "stok_id": int(stok.id),
                    "stok_kodu": stok.stok_kodu,
                    "firma_id": getattr(oturum, "company_id", None),
                    "firma_kodu": getattr(oturum, "firma_kodu", None),
                    "kullanici": getattr(oturum, "kullanici_adi", None),
                    "varsayilan_goruntuleme_birim": stok.varsayilan_goruntuleme_birim,
                    "varsayilan_alis_birim": stok.varsayilan_alis_birim,
                    "varsayilan_satis_birim": stok.varsayilan_satis_birim,
                },
            )
            return {
                "stok_id": int(stok.id),
                "birim_adet": len(stok.birimler),
                "birimler": StokService.birimleri_dict_listesi(stok),
                "varsayilan_goruntuleme_birim": stok.varsayilan_goruntuleme_birim,
                "varsayilan_alis_birim": stok.varsayilan_alis_birim,
                "varsayilan_satis_birim": stok.varsayilan_satis_birim,
                "ana_birim": stok.birim,
            }

    @staticmethod
    def kart_birimi_ekle(stok_kodu: str, birim_adi: str, carpan) -> Decimal:
        """Evrak satırında seçilen, kartta tanımsız birimi kullanıcının verdiği katsayıyla karta ekler.

        Kartta pasif / katsayısız aynı birim varsa yeni satır açılmaz; o kayıt bu katsayıyla etkinleşir.
        """
        ad = (birim_adi or "").strip()
        if not ad:
            raise ValueError("Birim adı boş olamaz.")
        c = decimal(carpan, f"{ad} katsayısı", Decimal("0.000001"))
        if c <= 0:
            raise ValueError(f"«{ad}» dönüşüm katsayısı sıfırdan büyük olmalıdır.")
        with get_session() as session:
            stok = session.scalar(
                select(StokKarti)
                .where(StokKarti.stok_kodu == (stok_kodu or "").strip())
                .options(selectinload(StokKarti.birimler))
            )
            if stok is None:
                raise ValueError("Stok kartı bulunamadı.")
            ana = (stok.birim or "Adet").strip() or "Adet"
            if birim_anahtari(ad) == birim_anahtari(ana):
                return Decimal("1")
            stok_id = int(stok.id)
            liste = StokService.birimleri_dict_listesi(stok)
        metin = f"{c.normalize():f}"
        mevcut = next((b for b in liste if birim_anahtari(b.get("birim_adi")) == birim_anahtari(ad)), None)
        if mevcut is not None:
            mevcut.update(carpan=metin, referans_birim=ana, referans_carpan=metin, aktif=True)
        else:
            liste.append({"birim_adi": ad, "carpan": metin, "referans_birim": ana, "aktif": True})
        StokService.stok_birimleri_kaydet(stok_id, liste)
        return c

    @staticmethod
    def ean13_olustur(onek=EAN13_ONEK, stok_id=None, haric_barkodlar=None) -> str:
        """
        Benzersiz 13 haneli EAN-13 üretir.
        Varsayılan önek 869 (TR). Gövde: önek + artan sıra; son hane kontrol hanesi.
        """
        onek = (onek or EAN13_ONEK).strip()
        if not onek.isdigit() or not (1 <= len(onek) <= 7):
            raise ValueError("EAN-13 öneki 1-7 haneli sayı olmalıdır.")
        haric = {str(b).strip() for b in (haric_barkodlar or []) if str(b).strip()}
        govde_uzunluk = 12 - len(onek)
        if govde_uzunluk < 1:
            raise ValueError("EAN-13 öneki çok uzun.")
        maksimum = 10 ** govde_uzunluk

        with get_session() as session:
            mevcut_barkodlar = set(
                session.scalars(
                    select(StokBarkod.barkod).where(StokBarkod.barkod.like(f"{onek}%"))
                ).all()
            )
            mevcut_barkodlar.update(
                session.scalars(
                    select(StokKarti.barkod).where(
                        StokKarti.barkod.is_not(None),
                        StokKarti.barkod.like(f"{onek}%"),
                    )
                ).all()
            )
            # Kısa ürün / F6: EAN çoğu zaman yalnızca stok_kodu'na yazılır; barkod boş
            # kalınca aynı sıra tekrar üretilmesin.
            mevcut_barkodlar.update(
                session.scalars(
                    select(StokKarti.stok_kodu).where(
                        StokKarti.stok_kodu.is_not(None),
                        StokKarti.stok_kodu.like(f"{onek}%"),
                    )
                ).all()
            )
            mevcut_barkodlar |= haric
            max_sira = 0
            for barkod in mevcut_barkodlar:
                if not barkod or len(barkod) != 13 or not barkod.isdigit():
                    continue
                if not barkod.startswith(onek) or not ean13_dogrula(barkod):
                    continue
                try:
                    max_sira = max(max_sira, int(barkod[len(onek):12]))
                except ValueError:
                    continue
            baslangic = max_sira + 1
            if stok_id:
                baslangic = max(baslangic, (int(stok_id) % maksimum) or 1)

            def _musait(barkod: str) -> bool:
                if barkod in mevcut_barkodlar:
                    return False
                if StokService._barkod_kullaniliyor_mu(session, barkod, haric_stok_id=stok_id):
                    return False
                q = select(StokKarti.id).where(StokKarti.stok_kodu == barkod)
                if stok_id:
                    q = q.where(StokKarti.id != int(stok_id))
                return session.scalar(q) is None

            for aday_sira in range(baslangic, min(baslangic + 10000, maksimum)):
                govde = f"{onek}{aday_sira:0{govde_uzunluk}d}"
                barkod = ean13_uret(govde)
                if _musait(barkod):
                    return barkod
            for _ in range(5000):
                aday_sira = random.randrange(1, maksimum)
                govde = f"{onek}{aday_sira:0{govde_uzunluk}d}"
                barkod = ean13_uret(govde)
                if _musait(barkod):
                    return barkod
        raise ValueError("Uygun boş EAN-13 bulunamadı. Önek veya aralığı kontrol edin.")

    @staticmethod
    def sonraki_ean13(company_code: str = "4201") -> str:
        return StokService.ean13_olustur()

    @staticmethod
    def _stok_yukle(session, stok_id=None, stok_kodu=None, *, kart_acilis: bool = False):
        # Kart açılışında lotlar / fiyat geçmişi / resimler gereksiz (özet-depo-resim sekmesi ayrı).
        opts = [
            selectinload(StokKarti.fiyatlar),
            selectinload(StokKarti.birimler),
            selectinload(StokKarti.barkodlar),
        ]
        if not kart_acilis:
            opts.extend(
                (
                    selectinload(StokKarti.lotlar),
                    selectinload(StokKarti.resimler),
                    selectinload(StokKarti.fiyat_gecmisi),
                )
            )
        q = select(StokKarti).options(*opts)
        if stok_id:
            return session.scalar(q.where(StokKarti.id == int(stok_id)))
        if stok_kodu:
            return session.scalar(q.where(StokKarti.stok_kodu == stok_kodu.strip()))
        return None

    @staticmethod
    def stok_getir(stok_id, *, kart_acilis: bool = False):
        with get_session() as session:
            return StokService._stok_yukle(
                session, stok_id=stok_id, kart_acilis=kart_acilis
            )

    @staticmethod
    def stok_kodla_getir(stok_kodu, *, kapsam: str | None = None):
        """Stok koduyla tek kartı okur. kapsam verilmezse geçmiş evrak için durum süzülmez."""
        kod = (stok_kodu or "").strip()
        if not kod:
            return None
        with get_session() as session:
            stok = StokService._stok_yukle(session, stok_kodu=kod)
            if stok is None:
                return None
            if kapsam is not None:
                from database.stok_kapsam import kapsamda_mi

                if not kapsamda_mi(stok, kapsam):
                    return None
            return stok

    @staticmethod
    def barkod_ile_bul(barkod: str):
        """Tam barkod eşleşmesi → stok + birim çarpanı + satış fiyatı (soft-delete dışı).

        Önce lot barkodu (L########) çözülür; bulunursa lot/birim korunur (FIFO ile değiştirilmez).

        Dönüş (dict) veya None:
          stok_id, stok_kodu, stok_adi, barkod, birim, carpan, birim_fiyat,
          miktar (okutunca eklenecek miktar; paket/koli çarpanı), mevcut_stok,
          kdv_orani (stok kartındaki seçimli KDV)
        Barkod birimi kartta tanımsızsa carpan/miktar None, birim_hatasi nedeni taşır (1 sayılmaz).
        """
        kod = (barkod or "").strip()
        if not kod:
            return None
        try:
            from database.lot_barkod_service import LotBarkodService

            lot_ozet = LotBarkodService.coz(kod)
            if lot_ozet and lot_ozet.get("durum") == "ok":
                return {
                    "stok_id": lot_ozet["stok_id"],
                    "stok_kodu": lot_ozet["stok_kodu"],
                    "stok_adi": lot_ozet["stok_adi"],
                    "barkod": lot_ozet["barkod"],
                    "birim": lot_ozet["birim"],
                    "carpan": lot_ozet.get("birim_carpani") or Decimal("1"),
                    "birim_fiyat": lot_ozet.get("birim_fiyat") or Decimal("0"),
                    "miktar": lot_ozet.get("miktar") or Decimal("1"),
                    "mevcut_stok": lot_ozet.get("mevcut_stok") or Decimal("0"),
                    "kdv_orani": lot_ozet.get("kdv_orani"),
                    "lot_id": lot_ozet.get("lot_id"),
                    "lot_no": lot_ozet.get("lot_no"),
                    "lot_barkod": True,
                    "depo": lot_ozet.get("depo"),
                }
            if lot_ozet and lot_ozet.get("durum") in ("pasif", "bulunamadi"):
                return None
        except Exception:  # noqa: BLE001 — lot katmanı yoksa genel barkoda düş
            pass

        def _aktif_silinmemis(stok):
            if stok is None:
                return False
            if not stok.aktif:
                return False
            if bool(getattr(stok, "is_deleted", False)):
                return False
            return True

        def _birim_carpani(stok, birim_adi) -> Decimal | None:
            return StokService.birim_carpani_bul(stok, birim_adi)

        def _barkod_fiyati(stok, barkod_kayit) -> Decimal:
            barkod_birim = (
                (barkod_kayit.birim if barkod_kayit else None) or stok.birim or "Adet"
            ).strip() or "Adet"
            if barkod_kayit is not None:
                bf = Decimal(str(barkod_kayit.fiyat or 0))
                if bf > 0:
                    return bf
                fiyat_adi = (barkod_kayit.fiyat_adi or "").strip() or "SATIŞ FİYATI 1"
                birim_f = StokService.birim_fiyati_getir(stok, barkod_birim, fiyat_adi=fiyat_adi)
                if birim_f is not None and birim_f > 0:
                    return birim_f
            birim_f = StokService.birim_fiyati_getir(stok, barkod_birim, fiyat_adi="SATIŞ FİYATI 1")
            if birim_f is not None:
                return birim_f
            for f in stok.fiyatlar or []:
                ad = (f.fiyat_adi or "").strip().upper()
                if ad == "SATIŞ FİYATI 1":
                    return Decimal(str(f.tutar))
            for f in stok.fiyatlar or []:
                ad = (f.fiyat_adi or "").strip().upper()
                if ad.startswith("SATIŞ FİYATI"):
                    return Decimal(str(f.tutar))
            return Decimal("0")

        def _sonuc(stok, barkod_kayit=None):
            barkod_birim = (
                (barkod_kayit.birim if barkod_kayit else None) or stok.birim or "Adet"
            ).strip() or "Adet"
            # Birim barkodu eşleşmesi
            if barkod_kayit is None:
                for b in stok.birimler or []:
                    if (getattr(b, "birim_barkod", None) or "").strip() == kod:
                        barkod_birim = (b.birim_adi or barkod_birim).strip()
                        break
            carpan = _birim_carpani(stok, barkod_birim)
            paket_fiyat = _barkod_fiyati(stok, barkod_kayit)
            birim_hatasi = None
            if carpan is None:
                try:
                    StokService._birim_carpani_zorunlu(stok, barkod_birim)
                except BirimDonusumHatasi as hata:
                    birim_hatasi = str(hata)
            # Birime özel fiyat zaten paket/koli tutarıdır — ana birime bölme
            birim_ozel = StokService.birim_fiyati_getir(
                stok, barkod_birim, fiyat_adi="SATIŞ FİYATI 1"
            )
            if carpan is None:
                birim_fiyat = paket_fiyat
            elif birim_ozel is not None and birim_ozel > 0 and carpan != Decimal("1"):
                # Hızlı satışta miktar = carpan (temel), birim_fiyat = temel başına
                birim_fiyat = (birim_ozel / carpan).quantize(Decimal("0.0001"))
            elif carpan != Decimal("1") and paket_fiyat > 0:
                birim_fiyat = (paket_fiyat / carpan).quantize(Decimal("0.0001"))
            else:
                birim_fiyat = paket_fiyat
            try:
                from database.satis_stok_renk import lotlardan_satis_stok

                # Lotlar zaten yüklü; tüm depo neti (negatifse 0) — iç içe session yok
                mevcut = lotlardan_satis_stok(stok.lotlar)
            except Exception:
                mevcut = sum((lot.kalan_miktar for lot in (stok.lotlar or [])), Decimal("0"))
                if mevcut < 0:
                    mevcut = Decimal("0")
            kdv = getattr(stok, "kdv_orani", None)
            if kdv is None:
                from database.fatura_kdv_service import firma_varsayilan_kdv_orani

                kdv = firma_varsayilan_kdv_orani()
            return {
                "stok_id": stok.id,
                "stok_kodu": stok.stok_kodu,
                "stok_adi": stok.stok_adi,
                "barkod": kod,
                "birim": (stok.birim or "Adet").strip() or "Adet",
                "barkod_birim": barkod_birim,
                "carpan": carpan,
                "miktar": carpan,
                "birim_hatasi": birim_hatasi,
                "birim_fiyat": birim_fiyat,
                "paket_fiyat": paket_fiyat,
                "mevcut_stok": mevcut,
                "kdv_orani": decimal(kdv, "KDV", Decimal("0")),
            }

        with get_session() as session:
            kayit = session.scalar(
                select(StokBarkod)
                .where(StokBarkod.barkod == kod)
                .options(
                    selectinload(StokBarkod.stok).selectinload(StokKarti.fiyatlar),
                    selectinload(StokBarkod.stok).selectinload(StokKarti.birimler),
                    selectinload(StokBarkod.stok).selectinload(StokKarti.lotlar),
                )
            )
            if kayit is not None and _aktif_silinmemis(kayit.stok):
                return _sonuc(kayit.stok, kayit)

            stok = session.scalar(
                select(StokKarti)
                .where(
                    StokKarti.barkod == kod,
                    StokKarti.aktif.is_(True),
                    or_(StokKarti.is_deleted.is_(False), StokKarti.is_deleted.is_(None)),
                )
                .options(
                    selectinload(StokKarti.fiyatlar),
                    selectinload(StokKarti.birimler),
                    selectinload(StokKarti.lotlar),
                )
            )
            if stok is not None:
                return _sonuc(stok, None)

            # Birime özel barkod
            birim_kayit = session.scalar(
                select(StokBirim)
                .where(StokBirim.birim_barkod == kod, StokBirim.aktif.is_(True))
                .options(
                    selectinload(StokBirim.stok).selectinload(StokKarti.fiyatlar),
                    selectinload(StokBirim.stok).selectinload(StokKarti.birimler),
                    selectinload(StokBirim.stok).selectinload(StokKarti.lotlar),
                )
            )
            if birim_kayit is not None and _aktif_silinmemis(birim_kayit.stok):
                # Sahte barkod kaydı gibi davran: birim adını taşı
                class _Sahte:
                    birim = birim_kayit.birim_adi
                    fiyat = Decimal("0")
                    fiyat_adi = "SATIŞ FİYATI 1"

                return _sonuc(birim_kayit.stok, _Sahte())
        return None

    # —— Hızlı Satış Aşama 3: grup / kart listeleri ——

    SIK_SATILANLAR_KOD = "__SIK_SATILANLAR__"
    GRUP_YOK_KOD = "__GRUP_YOK__"
    TUM_URUNLER_KOD = "__TUM_URUNLER__"
    GRUPLANACAKLAR_KOD = "__GRUPLANACAKLAR__"

    @staticmethod
    def _aktif_stok_kosulu():
        from database.stok_kapsam import AKTIF, kapsam_kosullari

        return kapsam_kosullari(AKTIF)

    @staticmethod
    def _hizli_satis_fiyat(stok, fiyat_adi: str | None = None) -> Decimal:
        """Stok kartından satış fiyatı; fiyat_adi verilirse o liste (yoksa SF1 yedek)."""
        hedef = (fiyat_adi or "").strip().upper()
        if hedef in ESKI_FIYAT_ESLEME:
            hedef = ESKI_FIYAT_ESLEME[hedef].upper()
        if hedef:
            for f in stok.fiyatlar or []:
                ad = (f.fiyat_adi or "").strip().upper()
                if ad == hedef:
                    return Decimal(str(f.tutar))
        for f in stok.fiyatlar or []:
            ad = (f.fiyat_adi or "").strip().upper()
            if ad == "SATIŞ FİYATI 1":
                return Decimal(str(f.tutar))
        for f in stok.fiyatlar or []:
            ad = (f.fiyat_adi or "").strip().upper()
            if ad.startswith("SATIŞ FİYATI"):
                return Decimal(str(f.tutar))
        return Decimal("0")

    @staticmethod
    def satis_fiyati_adi_ile(stok_kodu, fiyat_adi: str | None = None, varsayilan=Decimal("0")):
        """Belirtilen satış fiyat listesi tutarı; yoksa SF1 / ilk satış fiyatı."""
        from hizli_satis_musteri import VARSAYILAN_FIYAT_LISTESI

        kod = (stok_kodu or "").strip()
        if not kod:
            return Decimal(str(varsayilan))
        hedef = (fiyat_adi or VARSAYILAN_FIYAT_LISTESI).strip().upper()
        if hedef in ESKI_FIYAT_ESLEME:
            hedef = ESKI_FIYAT_ESLEME[hedef].upper()
        fiyatlar = StokService.fiyatlar(kod)
        for fiyat in fiyatlar:
            if (fiyat.fiyat_adi or "").strip().upper() == hedef:
                return Decimal(str(fiyat.tutar))
        return StokService.satis_fiyati_1(kod, varsayilan=varsayilan)

    @staticmethod
    def _hizli_satis_resim_yolu(stok) -> str | None:
        resimler = list(stok.resimler or [])
        if not resimler:
            return None
        resimler.sort(key=lambda r: int(getattr(r, "sira", 0) or 0))
        yol = (resimler[0].dosya_yolu or "").strip()
        return yol or None

    @staticmethod
    def _hizli_satis_birincil_barkod(stok) -> str | None:
        """Ana barkod; yoksa stok_barkodlari listesindeki ilk dolu kod."""
        ana = (getattr(stok, "barkod", None) or "").strip()
        if ana:
            return ana
        for kayit in getattr(stok, "barkodlar", None) or []:
            kod = (getattr(kayit, "barkod", None) or "").strip()
            if kod:
                return kod
        return None

    @staticmethod
    def _hizli_satis_urun_dict(
        stok, fiyat_adi: str | None = None, *, depo_id: int | None = None
    ) -> dict:
        # Satış stoğu = depo neti (negatifse 0); sepet rengi / STOK YOK ile aynı kural
        try:
            from database.satis_stok_renk import lotlardan_satis_stok

            mevcut = lotlardan_satis_stok(stok.lotlar, depo_id=depo_id)
        except Exception:
            mevcut = sum((lot.kalan_miktar for lot in (stok.lotlar or [])), Decimal("0"))
            if mevcut < 0:
                mevcut = Decimal("0")
        kdv = getattr(stok, "kdv_orani", None)
        if kdv is None:
            try:
                from database.fatura_kdv_service import firma_varsayilan_kdv_orani

                kdv = firma_varsayilan_kdv_orani()
            except Exception:
                kdv = VARSAYILAN_KDV_ORANI
        return {
            "stok_id": int(stok.id),
            "stok_kodu": stok.stok_kodu,
            "stok_adi": stok.stok_adi,
            "birim": (stok.birim or "Adet").strip() or "Adet",
            "birim_fiyat": StokService._hizli_satis_fiyat(stok, fiyat_adi),
            "miktar": Decimal("1"),
            "carpan": Decimal("1"),
            "barkod": StokService._hizli_satis_birincil_barkod(stok),
            "mevcut_stok": mevcut,
            "resim_yolu": StokService._hizli_satis_resim_yolu(stok),
            "rapor_grubu": (stok.rapor_grubu or "").strip() or None,
            "ana_grup_id": int(stok.ana_grup_id) if stok.ana_grup_id else None,
            "tali_grup_id": int(stok.tali_grup_id) if stok.tali_grup_id else None,
            "alt_grup_id": int(stok.alt_grup_id) if stok.alt_grup_id else None,
            "fiyat_listesi": (fiyat_adi or "").strip() or None,
            "kdv_orani": decimal(kdv, "KDV", Decimal("0")),
        }

    @staticmethod
    def hizli_satis_gruplari():
        """Sol panel grupları.

        Pin sistemi aktifse: Sık Satılanlar + hızlı satış grupları.
        Değilse: Sık Satılanlar + rapor_grubu (eski davranış).
        """
        try:
            from database.hizli_satis_service import HizliSatisService

            if HizliSatisService.pin_sistemi_aktif():
                gruplar: list[dict] = [
                    {
                        "kod": StokService.SIK_SATILANLAR_KOD,
                        "ad": "Sık Satılanlar",
                        "ozel": True,
                    }
                ]
                gruplar.extend(HizliSatisService.hizli_gruplari_listele())
                return gruplar
        except Exception:
            pass

        gruplar: list[dict] = [
            {
                "kod": StokService.SIK_SATILANLAR_KOD,
                "ad": "Sık Satılanlar",
                "ozel": True,
            }
        ]
        adlar: list[str] = []
        seen: set[str] = set()

        def _ekle(ad: str) -> None:
            temiz = (ad or "").strip()
            if not temiz:
                return
            anahtar = temiz.casefold()
            if anahtar in seen:
                return
            seen.add(anahtar)
            adlar.append(temiz)

        with get_session() as session:
            for ad in session.scalars(
                select(StokSecenek.ad)
                .where(StokSecenek.tur == "rapor_grubu")
                .order_by(StokSecenek.ad)
            ).all():
                _ekle(ad)

            for ad in session.scalars(
                select(StokKarti.rapor_grubu)
                .where(
                    *StokService._aktif_stok_kosulu(),
                    StokKarti.rapor_grubu.is_not(None),
                    StokKarti.rapor_grubu != "",
                )
                .distinct()
                .order_by(StokKarti.rapor_grubu)
            ).all():
                _ekle(ad)

            grup_yok_var = session.scalar(
                select(func.count())
                .select_from(StokKarti)
                .where(
                    *StokService._aktif_stok_kosulu(),
                    or_(StokKarti.rapor_grubu.is_(None), StokKarti.rapor_grubu == ""),
                )
            )

        for ad in sorted(adlar, key=lambda x: x.casefold()):
            gruplar.append({"kod": ad, "ad": ad, "ozel": False})

        if grup_yok_var:
            gruplar.append(
                {
                    "kod": StokService.GRUP_YOK_KOD,
                    "ad": "Grup Yok",
                    "ozel": False,
                }
            )
        return gruplar

    @staticmethod
    def hizli_satis_sik_satilan_kodlari(limit: int = 48) -> list[str]:
        """Onaylı satış faturalarından en çok satılan stok kodları (best-effort)."""
        limit = max(1, min(int(limit or 48), 200))
        try:
            from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
        except Exception:
            return []

        with get_session() as session:
            try:
                satirlar = session.execute(
                    select(
                        SatisFaturasiSatiri.urun_kodu,
                        func.sum(SatisFaturasiSatiri.miktar).label("adet"),
                    )
                    .join(SatisFaturasi, SatisFaturasi.id == SatisFaturasiSatiri.fatura_id)
                    .where(
                        SatisFaturasi.onaylandi.is_(True),
                        or_(
                            SatisFaturasi.is_deleted.is_(False),
                            SatisFaturasi.is_deleted.is_(None),
                        ),
                        SatisFaturasi.durum != "İPTAL",
                    )
                    .group_by(SatisFaturasiSatiri.urun_kodu)
                    .order_by(func.sum(SatisFaturasiSatiri.miktar).desc())
                    .limit(limit)
                ).all()
            except Exception:
                return []
            return [str(r[0]).strip() for r in satirlar if r[0] and str(r[0]).strip()]

    @staticmethod
    def hizli_satis_urunleri(
        grup_kod: str | None = None,
        *,
        limit: int = 36,
        offset: int = 0,
        fiyat_adi: str | None = None,
    ) -> dict:
        """Gruba göre ürün kartı verisi (soft-delete dışı, aktif).

        HSG:* kodları → pinli ürünler. Sık Satılanlar / rapor_grubu eski yol.
        Dönüş: {"urunler": [dict, ...], "toplam": int, "limit": int, "offset": int}
        """
        # Fiyat kolonları ürün SELECT'inden önce (firma DB'de eksik kalmış olabilir)
        try:
            from database.satis_fiyat_listesi_service import SatisFiyatListesiService

            SatisFiyatListesiService.ensure_schema()
        except Exception as exc:
            import logging

            logging.getLogger(__name__).exception(
                "Hızlı satış öncesi stok_fiyatlari şema güncellemesi başarısız"
            )
            raise RuntimeError(
                "Satış fiyat tablosu güncellenemedi; ürünler yüklenemiyor.\n"
                f"Ayrıntı: {exc}\n"
                "Teknik kayıt hata günlüğüne yazıldı. Verileriniz silinmedi."
            ) from exc

        limit = max(1, min(int(limit or 36), 120))
        offset = max(0, int(offset or 0))
        kod = (grup_kod or "").strip()

        if kod.startswith("HSG:"):
            from database.hizli_satis_service import HizliSatisService

            return HizliSatisService.pinli_urunleri(
                grup_kod=kod,
                limit=limit,
                offset=offset,
                fiyat_adi=fiyat_adi,
            )

        with get_session() as session:
            opts = (
                selectinload(StokKarti.fiyatlar),
                selectinload(StokKarti.lotlar),
                selectinload(StokKarti.resimler),
                selectinload(StokKarti.barkodlar),
            )
            depo_id = None
            try:
                from database.hizli_satis_service import depo_bul, satis_deposu_adi

                _drow = depo_bul(session, satis_deposu_adi())
                if _drow is not None:
                    depo_id = int(_drow.id)
            except Exception:
                depo_id = None

            if kod == StokService.SIK_SATILANLAR_KOD:
                kodlar = StokService.hizli_satis_sik_satilan_kodlari(
                    limit=max(limit + offset, 48)
                )
                if not kodlar:
                    return {"urunler": [], "toplam": 0, "limit": limit, "offset": offset}
                # Sıra: satış adedine göre (kodlar zaten sıralı)
                stoklar = list(
                    session.scalars(
                        select(StokKarti)
                        .where(
                            *StokService._aktif_stok_kosulu(),
                            StokKarti.stok_kodu.in_(kodlar),
                        )
                        .options(*opts)
                    ).all()
                )
                sirali = {s.stok_kodu: s for s in stoklar}
                sirali_liste = [sirali[k] for k in kodlar if k in sirali]
                toplam = len(sirali_liste)
                dilim = sirali_liste[offset : offset + limit]
                return {
                    "urunler": [
                        StokService._hizli_satis_urun_dict(s, fiyat_adi, depo_id=depo_id)
                        for s in dilim
                    ],
                    "toplam": toplam,
                    "limit": limit,
                    "offset": offset,
                }

            kosullar = list(StokService._aktif_stok_kosulu())
            if kod == StokService.TUM_URUNLER_KOD:
                pass
            elif kod == StokService.GRUPLANACAKLAR_KOD or kod == StokService.GRUP_YOK_KOD:
                from database.models.stok import StokGrubu

                aktif_grup = select(StokGrubu.id).where(StokGrubu.aktif.is_(True))
                kosullar.append(
                    or_(
                        and_(
                            StokKarti.ana_grup_id.is_(None),
                            StokKarti.tali_grup_id.is_(None),
                            StokKarti.alt_grup_id.is_(None),
                        ),
                        and_(
                            StokKarti.alt_grup_id.is_not(None),
                            ~StokKarti.alt_grup_id.in_(aktif_grup),
                        ),
                        and_(
                            StokKarti.alt_grup_id.is_(None),
                            StokKarti.tali_grup_id.is_not(None),
                            ~StokKarti.tali_grup_id.in_(aktif_grup),
                        ),
                        and_(
                            StokKarti.alt_grup_id.is_(None),
                            StokKarti.tali_grup_id.is_(None),
                            StokKarti.ana_grup_id.is_not(None),
                            ~StokKarti.ana_grup_id.in_(aktif_grup),
                        ),
                    )
                )
            elif kod.startswith("SG:"):
                from database.stok_grup_service import StokGrupService
                from database.models.stok import StokGrubu

                gid = int(kod.split(":", 1)[1])

                hepsi = list(session.scalars(select(StokGrubu)).all())
                by_parent: dict = {}
                aktif_ids = set()
                for gg in hepsi:
                    by_parent.setdefault(gg.parent_id, []).append(gg)
                    if gg.aktif:
                        aktif_ids.add(int(gg.id))
                kapsam = StokGrupService._aktif_alt_kume(by_parent, gid, aktif_ids)
                if not kapsam:
                    return {"urunler": [], "toplam": 0, "limit": limit, "offset": offset}
                kosullar.append(
                    or_(
                        StokKarti.ana_grup_id.in_(kapsam),
                        StokKarti.tali_grup_id.in_(kapsam),
                        StokKarti.alt_grup_id.in_(kapsam),
                    )
                )
            elif kod == StokService.GRUP_YOK_KOD or not kod:
                kosullar.append(
                    or_(StokKarti.rapor_grubu.is_(None), StokKarti.rapor_grubu == "")
                )
            else:
                kosullar.append(func.lower(StokKarti.rapor_grubu) == kod.casefold())

            toplam = (
                session.scalar(
                    select(func.count()).select_from(StokKarti).where(*kosullar)
                )
                or 0
            )
            stoklar = list(
                session.scalars(
                    select(StokKarti)
                    .where(*kosullar)
                    .options(*opts)
                    .order_by(StokKarti.stok_adi)
                    .offset(offset)
                    .limit(limit)
                ).all()
            )
            return {
                "urunler": [
                    StokService._hizli_satis_urun_dict(s, fiyat_adi, depo_id=depo_id)
                    for s in stoklar
                ],
                "toplam": int(toplam),
                "limit": limit,
                "offset": offset,
            }

    @staticmethod
    def stok_rapor_grubu_ata(stok_id: int, rapor_grubu: str) -> dict:
        """Ana stok kartına rapor_grubu (stok grubu) yazar; StokSecenek'e de ekler."""
        temiz = (rapor_grubu or "").strip()
        if not temiz:
            raise ValueError("Stok grubu boş olamaz.")
        with get_session() as session:
            stok = session.scalar(
                select(StokKarti).where(
                    StokKarti.id == int(stok_id),
                    *StokService._aktif_stok_kosulu(),
                )
            )
            if not stok:
                raise ValueError("Stok kartı bulunamadı veya pasif/silinmiş.")
            StokService._secenek_ekle(session, "rapor_grubu", temiz)
            stok.rapor_grubu = temiz
            session.flush()
            secenek = session.scalar(
                select(StokSecenek).where(
                    StokSecenek.tur == "rapor_grubu",
                    func.lower(StokSecenek.ad) == temiz.casefold(),
                )
            )
            return {
                "stok_id": int(stok.id),
                "stok_kodu": stok.stok_kodu,
                "rapor_grubu": stok.rapor_grubu,
                "stok_secenek_id": int(secenek.id) if secenek else None,
            }

    @staticmethod
    def stok_rapor_grubu_toplu_ata(stok_idler: list[int], rapor_grubu: str) -> dict:
        """Tek transaction; hata olursa rollback (get_session context)."""
        temiz = (rapor_grubu or "").strip()
        if not temiz:
            raise ValueError("Stok grubu boş olamaz.")
        idler = [int(x) for x in (stok_idler or []) if x]
        if not idler:
            raise ValueError("Ürün seçilmedi.")
        with get_session() as session:
            StokService._secenek_ekle(session, "rapor_grubu", temiz)
            guncellenen = 0
            for sid in idler:
                stok = session.scalar(
                    select(StokKarti).where(
                        StokKarti.id == sid,
                        *StokService._aktif_stok_kosulu(),
                    )
                )
                if not stok:
                    raise ValueError(f"Stok bulunamadı (id={sid}).")
                stok.rapor_grubu = temiz
                guncellenen += 1
            session.flush()
            secenek = session.scalar(
                select(StokSecenek).where(
                    StokSecenek.tur == "rapor_grubu",
                    func.lower(StokSecenek.ad) == temiz.casefold(),
                )
            )
            return {
                "guncellenen": guncellenen,
                "rapor_grubu": temiz,
                "stok_secenek_id": int(secenek.id) if secenek else None,
            }

    @staticmethod
    def hizli_satis_urun_ara(
        arama: str = "",
        *,
        rapor_grubu: str | None = None,
        marka: str | None = None,
        sadece_stokta: bool = False,
        sadece_grupsuz: bool = False,
        limit: int = 80,
        offset: int = 0,
        fiyat_adi: str | None = None,
    ) -> dict:
        """ÜRÜN EKLE seçici: kod/ad/barkod/marka/grup/raf — soft-delete dışı."""
        limit = max(1, min(int(limit or 80), 200))
        offset = max(0, int(offset or 0))
        qmetin = (arama or "").strip()
        marka_f = (marka or "").strip()
        rapor_f = (rapor_grubu or "").strip()

        with get_session() as session:
            kosullar = list(StokService._aktif_stok_kosulu())
            if sadece_grupsuz:
                kosullar.append(
                    or_(StokKarti.rapor_grubu.is_(None), StokKarti.rapor_grubu == "")
                )
            elif rapor_f and rapor_f not in ("*", "(Tümü)", "Tümü"):
                kosullar.append(
                    func.lower(StokKarti.rapor_grubu) == rapor_f.casefold()
                )
            if marka_f and marka_f not in ("*", "(Tümü)", "Tümü"):
                kosullar.append(func.lower(StokKarti.marka) == marka_f.casefold())

            if qmetin:
                from database.search_service import _blok_sql_kosullari_stok, tokenize_query

                for blok in tokenize_query(qmetin) or [qmetin]:
                    kosullar.append(_blok_sql_kosullari_stok(blok))

            if sadece_stokta:
                stokta_alt = (
                    select(StokLotu.stok_id)
                    .where(StokLotu.kalan_miktar > 0)
                    .group_by(StokLotu.stok_id)
                )
                kosullar.append(StokKarti.id.in_(stokta_alt))

            toplam = (
                session.scalar(
                    select(func.count()).select_from(StokKarti).where(*kosullar)
                )
                or 0
            )
            stoklar = list(
                session.scalars(
                    select(StokKarti)
                    .where(*kosullar)
                    .options(
                        selectinload(StokKarti.fiyatlar),
                        selectinload(StokKarti.lotlar),
                        selectinload(StokKarti.barkodlar),
                        selectinload(StokKarti.resimler),
                        selectinload(StokKarti.birimler),
                    )
                    .order_by(StokKarti.stok_adi, StokKarti.id)
                    .offset(offset)
                    .limit(limit)
                ).all()
            )
            depo_id = None
            try:
                from database.hizli_satis_service import depo_bul, satis_deposu_adi

                _drow = depo_bul(session, satis_deposu_adi())
                if _drow is not None:
                    depo_id = int(_drow.id)
            except Exception:
                depo_id = None
            satirlar = []
            for s in stoklar:
                d = StokService._hizli_satis_urun_dict(s, fiyat_adi, depo_id=depo_id)
                d.update(
                    {
                        "marka": (s.marka or "").strip() or None,
                        "raf_yeri": (s.raf_yeri or "").strip() or None,
                        "muhasebe_kdv_satis_kodu": (s.muhasebe_kdv_satis_kodu or "").strip()
                        or None,
                    }
                )
                satirlar.append(d)
            return {
                "urunler": satirlar,
                "toplam": int(toplam),
                "limit": limit,
                "offset": offset,
            }

    @staticmethod
    def stoklari_ara(arama="", limit: int | None = None, *, kapsam: str = "aktif"):
        """Stok ara. limit verilirse en fazla o kadar kayıt döner (fatura araması).

        Dolu sorguda çoklu blok / sıra bağımsız SearchService kullanılır.
        Boş aramada limit yoksa en fazla 500 kart (UI donmasını önler).
        """
        from database.stok_kapsam import kapsam_coz, kapsam_kosullari

        kapsam = kapsam_coz(kapsam)
        ham = (arama or "").strip()
        if ham:
            from database.search_service import SearchService, tokenize_query

            if tokenize_query(ham):
                lim = 100 if limit is None else max(1, min(int(limit), 200))
                sonuc = SearchService.search_stocks(ham, limit=lim, kapsam=kapsam)
                return list(sonuc.get("urunler") or [])
            return []

        with get_session() as session:
            q = (
                select(StokKarti)
                .where(*kapsam_kosullari(kapsam))
                .options(
                    selectinload(StokKarti.fiyatlar),
                    selectinload(StokKarti.barkodlar),
                    # lotlar bilinçli yüklenmez — boş listede 500 kart × lot N+1/join
                    # listeyi şişirir; lot gerektiğinde lotlar()/toplu API kullanılır.
                )
                .order_by(StokKarti.stok_adi, StokKarti.id)
            )
            # Boş liste: varsayılan üst sınır (tüm stokları Treeview'a basmayı engelle)
            lim = 500 if limit is None else max(1, min(int(limit), 2000))
            q = q.limit(lim)
            return list(session.scalars(q).all())

    @staticmethod
    def stok_secim_listesi(*, kapsam: str = "aktif") -> list[tuple[int, str, str]]:
        """Seçim kutuları için kapsamdaki bütün kartların (id, kod, ad) listesi."""
        from database.stok_kapsam import kapsam_kosullari

        with get_session() as session:
            return [
                (int(i), k or "", a or "")
                for i, k, a in session.execute(
                    select(StokKarti.id, StokKarti.stok_kodu, StokKarti.stok_adi)
                    .where(*kapsam_kosullari(kapsam))
                    .order_by(StokKarti.stok_adi, StokKarti.id)
                ).all()
            ]

    @staticmethod
    def stoklari_ayrintili_ara(
        kelimeler=None,
        *,
        yontem: str = "and",
        hizli_arama: str = "",
        min_harf: int = 2,
        kapsam: str = "aktif",
        sadece_stokta: bool = False,
        depo_ad: str | None = None,
    ):
        """Ürün adında çoklu kelime araması (AND/OR), hızlı arama ile birleşik.

        Her dolu kutu bağımsız içerir koşuludur; kelime sırası önemli değildir.
        Yanlış:  stok_adi LIKE '%SAMET DEVE FREN%'  (birleşik/sıralı)
        Doğru:   LIKE '%SAMET%' AND LIKE '%DEVE%' AND LIKE '%FREN%'

        kelimeler: en fazla 5 ifade; boşlar atılır. Her dolu kutu ≥ min_harf olmalı.
        yontem: 'and' = tüm kelimeler (sıra bağımsız), 'or' = herhangi biri.
        hizli_arama: üstteki kod/ad/barkod kutusu (mevcut stoklari_ara mantığı).
        """
        from database.search_service import SearchService, stok_arama_kosullari, tokenize_query
        from database.stok_kapsam import kapsam_coz, kapsam_kosullari
        from database.turkce_normalize import turkce_normalize

        kapsam = kapsam_coz(kapsam)
        min_harf = max(1, int(min_harf or 2))
        yontem = (yontem or "and").strip().lower()
        if yontem not in ("and", "or"):
            yontem = "and"

        temiz = []
        for k in kelimeler or []:
            t = (k or "").strip()
            if not t:
                continue
            if len(t) < min_harf:
                continue
            temiz.append(t)
        gorulen = set()
        benzersiz = []
        for t in temiz:
            anahtar = turkce_normalize(t)
            if not anahtar or anahtar in gorulen:
                continue
            gorulen.add(anahtar)
            benzersiz.append(t)
        temiz = benzersiz[:5]

        hizli = (hizli_arama or "").strip()

        # AND + dolu bloklar: ortak SearchService (çoklu alan, sıra bağımsız)
        if yontem == "and" and (temiz or hizli):
            birlesik = " ".join([hizli, *temiz]).strip()
            if tokenize_query(birlesik):
                return list(
                    SearchService.search_stocks(
                        birlesik,
                        limit=250,
                        kapsam=kapsam,
                        sadece_stokta=sadece_stokta,
                        depo_ad=depo_ad,
                        tam_eslesme_kisayolu=not temiz,
                    ).get("urunler")
                    or []
                )
            return []

        with get_session() as session:
            q = (
                select(StokKarti)
                .where(*kapsam_kosullari(kapsam))
                .options(
                    selectinload(StokKarti.fiyatlar),
                    selectinload(StokKarti.lotlar),
                    selectinload(StokKarti.barkodlar),
                )
                .order_by(StokKarti.stok_adi, StokKarti.id)
            )
            if sadece_stokta:
                stoklu = select(StokLotu.stok_id).where(StokLotu.kalan_miktar > 0)
                if depo_ad:
                    depo = session.scalar(select(Depo).where(Depo.ad == depo_ad.strip()))
                    if depo is not None:
                        stoklu = stoklu.where(StokLotu.depo_id == depo.id)
                q = q.where(StokKarti.id.in_(stoklu.distinct()))

            if hizli:
                kosullar = stok_arama_kosullari(hizli)
                if kosullar:
                    q = q.where(*kosullar)
                else:
                    barkod_alt = select(StokBarkod.stok_id).where(tr_icerir(StokBarkod.barkod, hizli))
                    q = q.where(
                        or_(
                            tr_icerir(StokKarti.stok_kodu, hizli),
                            tr_icerir(StokKarti.barkod, hizli),
                            StokKarti.id.in_(barkod_alt),
                        )
                    )

            # OR yolu: her kelime ürün adında (eski davranış)
            kelime_kosullari = [tr_icerir(StokKarti.stok_adi, kelime) for kelime in temiz]

            if kelime_kosullari:
                q = q.where(or_(*kelime_kosullari))

            adaylar = list(session.scalars(q).all())

        if not temiz:
            return adaylar

        n_kelimeler = [turkce_normalize(k) for k in temiz]
        sonuc = []
        gorulen_id = set()
        for stok in adaylar:
            if stok.id in gorulen_id:
                continue
            n_ad = turkce_normalize(stok.stok_adi or "")
            eslesti = any(nk in n_ad for nk in n_kelimeler if nk)
            if eslesti:
                gorulen_id.add(stok.id)
                sonuc.append(stok)
        return sonuc

    @staticmethod
    def stok_liste_filtre_secenekleri():
        """Filtre paneli için grup / tür / birim / KDV / depo listeleri."""
        with get_session() as session:
            gruplar = [
                g
                for g in session.scalars(
                    select(StokKarti.rapor_grubu)
                    .where(StokKarti.rapor_grubu.is_not(None), StokKarti.rapor_grubu != "")
                    .distinct()
                    .order_by(StokKarti.rapor_grubu)
                ).all()
            ]
            turler = [
                t
                for t in session.scalars(
                    select(StokKarti.kart_turu)
                    .where(StokKarti.kart_turu.is_not(None), StokKarti.kart_turu != "")
                    .distinct()
                    .order_by(StokKarti.kart_turu)
                ).all()
            ]
            birimler = [
                b
                for b in session.scalars(
                    select(StokKarti.birim)
                    .where(StokKarti.birim.is_not(None), StokKarti.birim != "")
                    .distinct()
                    .order_by(StokKarti.birim)
                ).all()
            ]
            kdvler = [
                f"{Decimal(k):f}".rstrip("0").rstrip(".")
                for k in session.scalars(
                    select(StokKarti.kdv_orani).where(StokKarti.kdv_orani.is_not(None)).distinct()
                ).all()
                if k is not None
            ]
            kdvler = sorted(set(kdvler), key=lambda x: Decimal(x.replace(",", ".") if "," in x else x))
            depolar = list(
                session.scalars(select(Depo.ad).where(Depo.aktif.is_(True)).order_by(Depo.ad)).all()
            )
        ana_gruplar = []
        try:
            from database.stok_grup_service import SEVIYE_ANA, StokGrupService

            ana_gruplar = StokGrupService.listele(seviye=SEVIYE_ANA, aktif_only=True)
        except Exception:
            ana_gruplar = []
        return {
            "gruplar": gruplar,
            "kart_turleri": turler,
            "birimler": birimler,
            "kdv_oranlari": kdvler,
            "depolar": depolar,
            "ana_gruplar": ana_gruplar,
            "tali_gruplar": [],
            "alt_gruplar": [],
        }

    @staticmethod
    def stoklari_liste_filtreli(
        kelimeler=None,
        *,
        yontem: str = "and",
        hizli_arama: str = "",
        min_harf: int = 2,
        filtre: dict | None = None,
        limit: int = 250,
        offset: int = 0,
        siralama: str | None = None,
        siralama_desc: bool = False,
        alis_goster: bool = True,
    ):
        """Stok listesi: hızlı + ayrıntılı + gelişmiş filtre; ayrı fiyat alanları.

        Dönüş: {"satirlar": [...], "toplam": int, "gosterilen": int}
        Her satır: id + display değerleri + sort sayısal alanlar.
        """
        from database.turkce_normalize import arama_like_varyantlari, turkce_normalize

        filtre = dict(filtre or {})
        # Filtre panelindeki ek metin → hızlı aramaya birleştir
        ekstra_metin = (filtre.get("metin") or "").strip()
        hizli = (hizli_arama or "").strip()
        if ekstra_metin and ekstra_metin.casefold() not in hizli.casefold():
            hizli = f"{hizli} {ekstra_metin}".strip() if hizli else ekstra_metin

        min_harf = max(1, int(min_harf or 2))
        yontem = (yontem or "and").strip().lower()
        if yontem not in ("and", "or"):
            yontem = "and"
        limit = max(1, min(int(limit or 250), 500))
        offset = max(0, int(offset or 0))

        temiz = []
        for k in kelimeler or []:
            t = (k or "").strip()
            if t and len(t) >= min_harf:
                temiz.append(t)
        gorulen = set()
        benzersiz = []
        for t in temiz:
            anahtar = turkce_normalize(t)
            if not anahtar or anahtar in gorulen:
                continue
            gorulen.add(anahtar)
            benzersiz.append(t)
        temiz = benzersiz[:5]

        from database.stok_kapsam import durum_metni, kapsam_coz, kapsam_kosullari

        aktiflik = kapsam_coz(filtre.get("aktiflik"))
        stok_durumu = str(filtre.get("stok_durumu") or "tumu").lower()

        miktar_sub = (
            select(
                StokLotu.stok_id.label("stok_id"),
                func.coalesce(func.sum(StokLotu.kalan_miktar), 0).label("miktar"),
            )
            .group_by(StokLotu.stok_id)
        )
        depolar = [d for d in (filtre.get("depolar") or []) if d]
        if depolar:
            miktar_sub = (
                select(
                    StokLotu.stok_id.label("stok_id"),
                    func.coalesce(func.sum(StokLotu.kalan_miktar), 0).label("miktar"),
                )
                .join(Depo, Depo.id == StokLotu.depo_id)
                .where(Depo.ad.in_(depolar))
                .group_by(StokLotu.stok_id)
            )
        miktar_sub = miktar_sub.subquery()

        alis_sub = (
            select(StokFiyati.stok_id.label("stok_id"), StokFiyati.tutar.label("tutar"))
            .where(StokFiyati.fiyat_adi == "ALIŞ FİYATI")
            .subquery()
        )
        satis_sub = (
            select(StokFiyati.stok_id.label("stok_id"), StokFiyati.tutar.label("tutar"))
            .where(StokFiyati.fiyat_adi == "SATIŞ FİYATI 1")
            .subquery()
        )

        from database.search_service import stok_arama_kosullari

        with get_session() as session:
            q = (
                select(
                    StokKarti,
                    func.coalesce(miktar_sub.c.miktar, 0).label("toplam_miktar"),
                    alis_sub.c.tutar.label("alis_tutar"),
                    satis_sub.c.tutar.label("satis1_tutar"),
                )
                .outerjoin(miktar_sub, miktar_sub.c.stok_id == StokKarti.id)
                .outerjoin(alis_sub, alis_sub.c.stok_id == StokKarti.id)
                .outerjoin(satis_sub, satis_sub.c.stok_id == StokKarti.id)
                .where(*kapsam_kosullari(aktiflik))
                .options(
                    selectinload(StokKarti.fiyatlar),
                    selectinload(StokKarti.barkodlar),
                )
            )

            # Arama koşulları doğrudan liste sorgusunda; sonuç sayısı arama limitiyle kesilmez.
            if hizli:
                hizli_kosullar = stok_arama_kosullari(hizli)
                q = q.where(*hizli_kosullar) if hizli_kosullar else q.where(StokKarti.id == -1)
            if temiz:
                kelime_kosullari = [tr_icerir(StokKarti.stok_adi, kelime) for kelime in temiz]
                q = q.where(or_(*kelime_kosullari) if yontem == "or" else and_(*kelime_kosullari))

            gruplar = [g for g in (filtre.get("gruplar") or []) if g]
            if gruplar:
                q = q.where(StokKarti.rapor_grubu.in_(gruplar))
            # Üç seviyeli grup filtreleri (kademeli; üst seçim altları da kapsar)
            ana_gid = filtre.get("ana_grup_id")
            tali_gid = filtre.get("tali_grup_id")
            alt_gid = filtre.get("alt_grup_id")
            if alt_gid:
                q = q.where(StokKarti.alt_grup_id == int(alt_gid))
            elif tali_gid:
                q = q.where(StokKarti.tali_grup_id == int(tali_gid))
            elif ana_gid:
                q = q.where(StokKarti.ana_grup_id == int(ana_gid))
            turler = [t for t in (filtre.get("kart_turleri") or []) if t]
            if turler:
                q = q.where(StokKarti.kart_turu.in_(turler))
            birimler = [b for b in (filtre.get("birimler") or []) if b]
            if birimler:
                q = q.where(StokKarti.birim.in_(birimler))
            kdvler = []
            for k in filtre.get("kdv_oranlari") or []:
                try:
                    kdvler.append(Decimal(str(k).replace(",", ".")))
                except Exception:
                    pass
            if kdvler:
                q = q.where(StokKarti.kdv_orani.in_(kdvler))

            def _aralik_kosul(kolon, min_v, max_v, bos_dahil):
                kosullar = []
                if min_v is not None:
                    kosullar.append(kolon >= min_v)
                if max_v is not None:
                    kosullar.append(kolon <= max_v)
                if not kosullar:
                    return None
                aralik = and_(*kosullar)
                if bos_dahil:
                    return or_(kolon.is_(None), aralik)
                return and_(kolon.is_not(None), aralik)

            if alis_goster:
                alis_k = _aralik_kosul(
                    alis_sub.c.tutar,
                    filtre.get("alis_min"),
                    filtre.get("alis_max"),
                    bool(filtre.get("alis_bos_dahil")),
                )
                if alis_k is not None:
                    q = q.where(alis_k)
            satis_k = _aralik_kosul(
                satis_sub.c.tutar,
                filtre.get("satis1_min"),
                filtre.get("satis1_max"),
                bool(filtre.get("satis1_bos_dahil")),
            )
            if satis_k is not None:
                q = q.where(satis_k)

            miktar_kol = func.coalesce(miktar_sub.c.miktar, 0)
            miktar_k = _aralik_kosul(
                miktar_kol,
                filtre.get("miktar_min"),
                filtre.get("miktar_max"),
                False,
            )
            if miktar_k is not None:
                q = q.where(miktar_k)

            if stok_durumu == "var":
                q = q.where(miktar_kol > 0)
            elif stok_durumu == "sifir":
                q = q.where(miktar_kol == 0)
            elif stok_durumu == "eksi":
                q = q.where(miktar_kol < 0)

            # Ayrıntılı kelime kesinleştirme için önce adayları çek (normalize)
            # Sayım: sayfalama öncesi toplam
            adaylar = list(session.execute(q.order_by(StokKarti.id)).all())

            if temiz:
                n_kelimeler = [turkce_normalize(k) for k in temiz]
                filtrelenmis = []
                for stok, miktar, alis_t, satis_t in adaylar:
                    n_ad = turkce_normalize(stok.stok_adi or "")
                    if yontem == "or":
                        eslesti = any(nk in n_ad for nk in n_kelimeler if nk)
                    else:
                        eslesti = all(nk in n_ad for nk in n_kelimeler if nk)
                    if eslesti:
                        filtrelenmis.append((stok, miktar, alis_t, satis_t))
                adaylar = filtrelenmis

            # Sıralama
            siralama_map = {
                "kod": lambda r: (r[0].stok_kodu or "").casefold(),
                "ad": lambda r: (r[0].stok_adi or "").casefold(),
                "barkod": lambda r: (r[0].barkod or "").casefold(),
                "birim": lambda r: (r[0].birim or "").casefold(),
                "kdv": lambda r: Decimal(str(r[0].kdv_orani or 0)),
                "alis": lambda r: Decimal(str(r[2])) if r[2] is not None else Decimal("-1"),
                "satis1": lambda r: Decimal(str(r[3])) if r[3] is not None else Decimal("-1"),
                "miktar": lambda r: Decimal(str(r[1] or 0)),
                "tur": lambda r: (r[0].kart_turu or "").casefold(),
                "grup": lambda r: (r[0].rapor_grubu or "").casefold(),
                "aktif": lambda r: 0 if r[0].aktif else 1,
            }

            def _fiyat_map(stok):
                mp = {}
                for f in stok.fiyatlar or []:
                    ad = (f.fiyat_adi or "").strip().upper()
                    if ad:
                        mp[ad] = f.tutar
                return mp

            if siralama in ("satis2", "satis3", "satis4"):
                idx = {"satis2": "SATIŞ FİYATI 2", "satis3": "SATIŞ FİYATI 3", "satis4": "SATIŞ FİYATI 4"}[
                    siralama
                ]

                def _key(r, ad=idx):
                    v = _fiyat_map(r[0]).get(ad)
                    return Decimal(str(v)) if v is not None else Decimal("-1")

                adaylar.sort(key=_key, reverse=bool(siralama_desc))
            elif siralama in siralama_map:
                adaylar.sort(key=siralama_map[siralama], reverse=bool(siralama_desc))
            else:
                adaylar.sort(key=lambda r: (r[0].stok_adi or "").casefold())
                if hizli:
                    # Tam kod/barkod eşleşmeleri başa; diğer eşleşmeler gizlenmez.
                    tam = turkce_normalize(hizli)

                    def _tam_mi(r):
                        k = r[0]
                        degerler = [k.stok_kodu, k.barkod, *(b.barkod for b in (k.barkodlar or []))]
                        return any(d and turkce_normalize(d) == tam for d in degerler)

                    adaylar.sort(key=lambda r: 0 if _tam_mi(r) else 1)

            toplam = len(adaylar)
            sayfa = adaylar[offset : offset + limit]

            from database.models.stok import StokGrubu
            from stok_liste_ui import miktar_goster, para_goster_bos

            grup_idler = set()
            for stok, _miktar, _alis_t, _satis_t in sayfa:
                for gid in (stok.ana_grup_id, stok.tali_grup_id, stok.alt_grup_id):
                    if gid:
                        grup_idler.add(int(gid))
            grup_adlari = {}
            if grup_idler:
                for grup in session.scalars(select(StokGrubu).where(StokGrubu.id.in_(grup_idler))).all():
                    grup_adlari[int(grup.id)] = grup.ad or ""

            satirlar = []
            for stok, miktar, alis_t, satis_t in sayfa:
                fmap = _fiyat_map(stok)
                # SQL'den gelen alış/satış1 tercih; yoksa fiyat map
                alis = alis_t if alis_t is not None else fmap.get("ALIŞ FİYATI")
                s1 = satis_t if satis_t is not None else fmap.get("SATIŞ FİYATI 1")
                s2 = fmap.get("SATIŞ FİYATI 2")
                s3 = fmap.get("SATIŞ FİYATI 3")
                s4 = fmap.get("SATIŞ FİYATI 4")
                if "ALIŞ FİYATI" not in fmap and alis_t is None:
                    alis = None
                if "SATIŞ FİYATI 1" not in fmap and satis_t is None:
                    s1 = None

                kdv = getattr(stok, "kdv_orani", None)
                from database.fatura_kdv_service import satir_kdv_metin_sayisal

                kdv_metin = satir_kdv_metin_sayisal(kdv if kdv is not None else 20)
                barkod = stok.barkod or ""
                if not barkod and stok.barkodlar:
                    barkod = stok.barkodlar[0].barkod or ""

                miktar_d = Decimal(str(miktar or 0))
                values = {
                    "kod": stok.stok_kodu or "",
                    "ad": stok.stok_adi or "",
                    "barkod": barkod,
                    "birim": stok.birim or "",
                    "kdv": kdv_metin,
                    "alis": para_goster_bos(alis) if alis_goster else "—",
                    "satis1": para_goster_bos(s1),
                    "satis2": para_goster_bos(s2),
                    "satis3": para_goster_bos(s3),
                    "satis4": para_goster_bos(s4),
                    "miktar": miktar_goster(miktar_d),
                    "tur": getattr(stok, "kart_turu", "") or "",
                    "grup": getattr(stok, "rapor_grubu", "") or "",
                    "ana_grup": grup_adlari.get(int(stok.ana_grup_id), "") if stok.ana_grup_id else "",
                    "tali_grup": grup_adlari.get(int(stok.tali_grup_id), "") if stok.tali_grup_id else "",
                    "alt_grup": grup_adlari.get(int(stok.alt_grup_id), "") if stok.alt_grup_id else "",
                    "aktif": durum_metni(stok.aktif),
                }
                sort = {
                    "kod": stok.stok_kodu or "",
                    "ad": stok.stok_adi or "",
                    "barkod": barkod,
                    "birim": stok.birim or "",
                    "kdv": Decimal(kdv_metin.replace(",", ".")),
                    "alis": Decimal(str(alis)) if alis is not None and alis_goster else None,
                    "satis1": Decimal(str(s1)) if s1 is not None else None,
                    "satis2": Decimal(str(s2)) if s2 is not None else None,
                    "satis3": Decimal(str(s3)) if s3 is not None else None,
                    "satis4": Decimal(str(s4)) if s4 is not None else None,
                    "miktar": miktar_d,
                    "tur": values["tur"],
                    "grup": values["grup"],
                    "aktif": values["aktif"],
                }
                if not alis_goster:
                    values["alis"] = "—"
                    sort["alis"] = None
                satirlar.append({"id": stok.id, "values": values, "sort": sort})

        return {"satirlar": satirlar, "toplam": toplam, "gosterilen": len(satirlar)}

    @staticmethod
    def stoklari_filtrele(
        kod="",
        ad="",
        limit=250,
        sadece_stokta=False,
        depo_ad=None,
        *,
        kelime_sirasiz=False,
        min_ad_harf=1,
        kapsam="aktif",
        ek_kosullar=(),
    ):
        """Ürün kodu ve/veya adı ile AND filtre (fatura satırı seçimi).

        kelime_sirasiz=True: çoklu blok sıra bağımsız SearchService araması
        (alanlar: ad, kod, barkod, marka, grup, birim, açıklama).
        """
        kod = (kod or "").strip()
        ad = (ad or "").strip()
        depo_ad = (depo_ad or "").strip() or None
        min_ad_harf = max(1, int(min_ad_harf or 1))
        limit = max(1, min(int(limit or 250), 250))

        # Ortak çoklu blok arama (kod + ad birleşik veya yalnızca ad)
        if kelime_sirasiz:
            from database.search_service import SearchService, tokenize_query

            birlesik = " ".join(p for p in (kod, ad) if p).strip()
            if ad and not kod and len(ad) < min_ad_harf:
                return []
            if not birlesik:
                return []
            # Tek karakter bloklar tokenize'da elenir; hiç blok kalmazsa boş
            if not tokenize_query(birlesik):
                return []
            sonuc = SearchService.search_stocks(
                birlesik,
                limit=limit,
                sadece_stokta=bool(sadece_stokta),
                depo_ad=depo_ad,
                kapsam=kapsam or "aktif",
                ek_kosullar=ek_kosullar,
            )
            return list(sonuc.get("urunler") or [])

        from database.stok_kapsam import kapsam_kosullari

        with get_session() as session:
            q = (
                select(StokKarti)
                .where(*kapsam_kosullari(kapsam), *ek_kosullar)
                .options(
                    selectinload(StokKarti.fiyatlar),
                    selectinload(StokKarti.lotlar),
                    selectinload(StokKarti.barkodlar),
                )
                .order_by(StokKarti.stok_adi, StokKarti.id)
            )
            if kod:
                q = q.where(tr_icerir(StokKarti.stok_kodu, kod))
            if ad:
                if len(ad) < min_ad_harf:
                    return []
                q = q.where(tr_icerir(StokKarti.stok_adi, ad))
            if sadece_stokta:
                stoklu = select(StokLotu.stok_id).where(StokLotu.kalan_miktar > 0)
                if depo_ad:
                    depo = session.scalar(select(Depo).where(Depo.ad == depo_ad))
                    if depo is not None:
                        stoklu = stoklu.where(StokLotu.depo_id == depo.id)
                q = q.where(StokKarti.id.in_(stoklu.distinct()))
            return list(session.scalars(q.limit(limit)).all())

    @staticmethod
    def stok_kodu_onerileri(metin, limit=40, *, kapsam: str = "aktif"):
        from sqlalchemy import case

        from database.sqlite_funcs import tr_esit
        from database.stok_kapsam import kapsam_kosullari

        metin = (metin or "").strip()
        if not metin:
            return []
        with get_session() as session:
            return list(
                session.scalars(
                    select(StokKarti)
                    .where(*kapsam_kosullari(kapsam), tr_icerir(StokKarti.stok_kodu, metin))
                    .order_by(
                        case((tr_esit(StokKarti.stok_kodu, metin), 0), else_=1),
                        StokKarti.stok_kodu,
                        StokKarti.id,
                    )
                    .limit(limit)
                ).all()
            )

    @staticmethod
    def stok_adi_onerileri(metin, min_harf=3, limit=40, *, kapsam: str = "aktif"):
        from database.stok_kapsam import kapsam_kosullari

        metin = (metin or "").strip()
        if len(metin) < min_harf:
            return []
        with get_session() as session:
            return list(
                session.scalars(
                    select(StokKarti)
                    .where(*kapsam_kosullari(kapsam), tr_icerir(StokKarti.stok_adi, metin))
                    .order_by(StokKarti.stok_adi, StokKarti.id)
                    .limit(limit)
                ).all()
            )

    _teklif_arama_onbellek: dict = {}
    _liste_surum: int = 0

    @staticmethod
    def liste_surumu() -> int:
        """Kart veya grup adı değişince arama önbelleği bu sürümle düşer."""
        return int(StokService._liste_surum)

    @staticmethod
    def liste_surumunu_artir() -> None:
        StokService._liste_surum = int(StokService._liste_surum) + 1
        StokService._teklif_arama_onbellek.clear()
    _TEKLIF_ARAMA_TTL_SN = 4.0
    _TEKLIF_ARAMA_MIN = 3
    _TEKLIF_ARAMA_LIMIT = 50

    @staticmethod
    def teklif_urun_ara(
        metin: str,
        *,
        depo_ad: str | None = None,
        min_harf: int = 3,
        limit: int = 50,
        maliyet_dahil: bool | None = None,
    ) -> dict:
        """Teklif formu hızlı ürün araması (≥3 karakter, contains, TR normalize).

        Dönüş: {urunler: [...], toplam_eslesen: int, daha_fazla: bool, min_harf_uyari: bool}
        SQL parametreli LIKE; sonuçlar Python'da normalize + öncelik sıralaması.
        """
        import time

        from database.access import maliyet_izinli
        from database.fatura_kdv_service import kdv_deger
        from database.turkce_normalize import (
            arama_like_varyantlari,
            kelime_basi_eslesme,
            turkce_normalize,
        )

        q = (metin or "").strip()
        min_harf = max(1, int(min_harf or StokService._TEKLIF_ARAMA_MIN))
        limit = max(1, min(int(limit or StokService._TEKLIF_ARAMA_LIMIT), 50))
        if len(q) < min_harf:
            return {
                "urunler": [],
                "toplam_eslesen": 0,
                "daha_fazla": False,
                "min_harf_uyari": True,
                "arama": q,
            }

        if maliyet_dahil is None:
            maliyet_dahil = bool(maliyet_izinli())
        else:
            maliyet_dahil = bool(maliyet_dahil)

        depo_key = (depo_ad or "").strip() or "ANA DEPO"
        nq = turkce_normalize(q)
        from database.stok_kapsam import AKTIF, onbellek_kapsami

        cache_key = (onbellek_kapsami(), AKTIF, StokService.liste_surumu(), nq, depo_key, bool(maliyet_dahil), limit)
        now = time.monotonic()
        cached = StokService._teklif_arama_onbellek.get(cache_key)
        if cached and (now - cached[0]) < StokService._TEKLIF_ARAMA_TTL_SN:
            return dict(cached[1])

        patterns = arama_like_varyantlari(q, max_n=18)
        if not patterns:
            return {
                "urunler": [],
                "toplam_eslesen": 0,
                "daha_fazla": False,
                "min_harf_uyari": False,
                "arama": q,
            }

        def _alan_eslesir(deger: str | None) -> bool:
            return bool(deger) and nq in turkce_normalize(deger)

        with get_session() as session:
            kosullar = list(StokService._aktif_stok_kosulu())
            barkod_alt = select(StokBarkod.stok_id).where(tr_icerir(StokBarkod.barkod, q))
            kosullar.append(
                or_(
                    tr_herhangi_icerir(
                        (
                            StokKarti.stok_adi,
                            StokKarti.stok_kodu,
                            StokKarti.barkod,
                            StokKarti.marka,
                            StokKarti.model,
                            StokKarti.aciklama,
                            StokKarti.muhasebe_stok_kodu,
                        ),
                        q,
                    ),
                    StokKarti.id.in_(barkod_alt),
                )
            )

            # Fazla çek, Python filtre + sıralama sonra limit
            aday_limit = min(250, max(limit * 5, 80))
            stoklar = list(
                session.scalars(
                    select(StokKarti)
                    .where(*kosullar)
                    .options(
                        selectinload(StokKarti.fiyatlar),
                        selectinload(StokKarti.lotlar),
                        selectinload(StokKarti.barkodlar),
                        selectinload(StokKarti.birimler),
                    )
                    .order_by(StokKarti.stok_adi, StokKarti.id)
                    .limit(aday_limit)
                ).all()
            )

            depo = session.scalar(select(Depo).where(Depo.ad == depo_key))
            depo_id = depo.id if depo is not None else None
            from database.konsinye_service import KonsinyeService

            depo_adlari = {d.id: d.ad for d in session.scalars(select(Depo)).all()}

            skorlu = []
            for s in stoklar:
                kod = (s.stok_kodu or "").strip()
                ad = (s.stok_adi or "").strip()
                barkod = (s.barkod or "").strip()
                marka = (s.marka or "").strip()
                model = (s.model or "").strip()
                aciklama = (s.aciklama or "").strip()
                muh = (s.muhasebe_stok_kodu or "").strip()
                ek_barkodlar = [(b.barkod or "").strip() for b in (s.barkodlar or [])]

                # Normalize contains zorunlu (SQL geniş olabilir)
                if not (
                    _alan_eslesir(ad)
                    or _alan_eslesir(kod)
                    or _alan_eslesir(barkod)
                    or _alan_eslesir(marka)
                    or _alan_eslesir(model)
                    or _alan_eslesir(aciklama)
                    or _alan_eslesir(muh)
                    or any(_alan_eslesir(b) for b in ek_barkodlar)
                ):
                    continue

                n_kod = turkce_normalize(kod)
                n_ad = turkce_normalize(ad)
                n_barkod = turkce_normalize(barkod)
                if n_kod == nq:
                    skor = 1
                elif n_barkod == nq or any(turkce_normalize(b) == nq for b in ek_barkodlar):
                    skor = 2
                elif n_ad.startswith(nq):
                    skor = 3
                elif kelime_basi_eslesme(ad, q):
                    skor = 4
                elif nq in n_ad:
                    skor = 5
                elif _alan_eslesir(marka) or _alan_eslesir(model):
                    skor = 6
                else:
                    skor = 7

                depo_stok = Decimal("0")
                kullanilabilir = Decimal("0")
                for lot in s.lotlar or []:
                    if KonsinyeService.sanal_depo_mu(depo_adlari.get(lot.depo_id)):
                        continue
                    # Tedarikçiye ait konsinye lotu satılabilir/firma stokuna girmez
                    if not KonsinyeService.lot_firma_mulkiyeti_mi(lot):
                        continue
                    kalan = Decimal(str(lot.kalan_miktar or 0))
                    kullanilabilir += kalan
                    if depo_id is None or lot.depo_id == depo_id:
                        depo_stok += kalan

                teklif_fiyat = StokService._hizli_satis_fiyat(s)
                son_alis = None
                para = "TRY"
                if maliyet_dahil:
                    for f in s.fiyatlar or []:
                        ad_f = (f.fiyat_adi or "").strip().upper()
                        if ad_f == "ALIŞ FİYATI":
                            son_alis = Decimal(str(f.tutar or 0))
                            para = (f.para_birimi or "TRY").strip() or "TRY"
                            break

                skorlu.append(
                    (
                        skor,
                        ad.casefold(),
                        {
                            "stok_id": int(s.id),
                            "urun_kodu": kod,
                            "urun_adi": ad,
                            "marka": marka or None,
                            "model": model or None,
                            "birim": (s.birim or "Adet").strip() or "Adet",
                            "barkod": barkod or None,
                            "kdv_orani": kdv_deger(getattr(s, "kdv_orani", None)),
                            "aciklama": aciklama or None,
                            "depo_stok": depo_stok,
                            "kullanilabilir_stok": kullanilabilir,
                            "stok_yok": depo_stok <= 0,
                            "teklif_fiyati": teklif_fiyat,
                            "para_birimi": para,
                            "manuel": False,
                            **(
                                {
                                    "son_alis_fiyati": son_alis
                                    if son_alis is not None
                                    else Decimal("0"),
                                }
                                if maliyet_dahil
                                else {}
                            ),
                        },
                    )
                )

            skorlu.sort(key=lambda x: (x[0], x[1], x[2]["stok_id"]))
            toplam = len(skorlu)
            urunler = [x[2] for x in skorlu[:limit]]
            sonuc = {
                "urunler": urunler,
                "toplam_eslesen": toplam,
                "daha_fazla": toplam > limit,
                "min_harf_uyari": False,
                "arama": q,
            }
            if cache_key[2] == StokService.liste_surumu():
                StokService._teklif_arama_onbellek[cache_key] = (now, sonuc)
            # Basit önbellek temizliği
            if len(StokService._teklif_arama_onbellek) > 64:
                StokService._teklif_arama_onbellek.clear()
            return dict(sonuc)

    @staticmethod
    def stok_ozeti(stok_id):
        """Hareket/lot toplamları — satırları belleğe çekmeden SQL ile."""
        from sqlalchemy import case

        sid = int(stok_id)
        with get_session() as session:
            if session.get(StokKarti, sid) is None:
                return {
                    "toplam_giris": Decimal("0"),
                    "toplam_cikis": Decimal("0"),
                    "kalan": Decimal("0"),
                    "lot_kalan": Decimal("0"),
                    "fifo_deger": Decimal("0"),
                }
            giris_set = tuple(GIRIS_HAREKETLERI)
            cikis_set = tuple(CIKIS_HAREKETLERI)
            row = session.execute(
                select(
                    func.coalesce(
                        func.sum(
                            case(
                                (StokHareketi.hareket_turu.in_(giris_set), StokHareketi.miktar),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                    func.coalesce(
                        func.sum(
                            case(
                                (StokHareketi.hareket_turu.in_(cikis_set), StokHareketi.miktar),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                ).where(StokHareketi.stok_id == sid)
            ).one()
            toplam_giris = Decimal(str(row[0] or 0))
            toplam_cikis = Decimal(str(row[1] or 0))
            lot_row = session.execute(
                select(
                    func.coalesce(func.sum(StokLotu.kalan_miktar), 0),
                    func.coalesce(
                        func.sum(StokLotu.kalan_miktar * StokLotu.birim_maliyet),
                        0,
                    ),
                ).where(StokLotu.stok_id == sid)
            ).one()
            lot_kalan = Decimal(str(lot_row[0] or 0))
            fifo_deger = Decimal(str(lot_row[1] or 0))
            return {
                "toplam_giris": toplam_giris,
                "toplam_cikis": toplam_cikis,
                "kalan": toplam_giris - toplam_cikis,
                "lot_kalan": lot_kalan,
                "fifo_deger": fifo_deger,
            }

    @staticmethod
    def stok_hareket_indeksleri_hazirla(eng=None) -> None:
        """stok_id+tarih bileşik indeksi — IF NOT EXISTS ile mükerrer oluşturmaz."""
        from sqlalchemy import text

        import database.database as vt

        bag = eng or vt.engine
        if bag is None:
            return
        with bag.begin() as conn:
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_stok_hareket_stok_tarih "
                    "ON stok_hareketleri (stok_id, tarih)"
                )
            )

    @staticmethod
    def stok_depo_ozeti(stok_id):
        """Depo bazlı kalan miktar ve FIFO değer (lotlardan; bakiye elle değişmez)."""
        with get_session() as session:
            stok = session.get(StokKarti, int(stok_id))
            if not stok:
                return []
            satirlar = session.execute(
                select(
                    Depo.ad,
                    func.coalesce(func.sum(StokLotu.kalan_miktar), 0),
                    func.coalesce(
                        func.sum(StokLotu.kalan_miktar * StokLotu.birim_maliyet),
                        0,
                    ),
                )
                .join(StokLotu, StokLotu.depo_id == Depo.id)
                .where(StokLotu.stok_id == stok.id)
                .group_by(Depo.ad)
                .order_by(Depo.ad)
            ).all()
            raf = (stok.raf_yeri or "").strip()
            return [
                {
                    "depo": ad or "",
                    "mevcut": Decimal(str(miktar or 0)),
                    "fifo_deger": Decimal(str(deger or 0)),
                    "raf": raf,
                }
                for ad, miktar, deger in satirlar
            ]

    @staticmethod
    def fiyat_gecmisi(stok_id):
        with get_session() as session:
            return list(
                session.scalars(
                    select(StokFiyatGecmisi)
                    .where(StokFiyatGecmisi.stok_id == int(stok_id))
                    .order_by(StokFiyatGecmisi.degisim_tarihi.desc(), StokFiyatGecmisi.id.desc())
                ).all()
            )

    @staticmethod
    def stok_hareketleri(stok_id, baslangic=None, bitis=None):
        with get_session() as session:
            q = (
                select(StokHareketi, Depo.ad, StokLotu.lot_no)
                .join(Depo, Depo.id == StokHareketi.depo_id)
                .outerjoin(StokLotu, StokLotu.id == StokHareketi.lot_id)
                .where(StokHareketi.stok_id == int(stok_id))
            )
            if baslangic:
                q = q.where(StokHareketi.tarih >= baslangic)
            if bitis:
                q = q.where(StokHareketi.tarih <= bitis)
            q = q.order_by(StokHareketi.tarih.desc(), StokHareketi.id.desc())
            satirlar = []
            for hareket, depo_adi, lot_no in session.execute(q).all():
                satirlar.append(
                    {
                        "tarih": hareket.tarih,
                        "hareket_turu": hareket.hareket_turu,
                        "belge_no": hareket.belge_no,
                        "depo": depo_adi,
                        "lot_no": lot_no or "",
                        "miktar": hareket.miktar,
                        "birim_maliyet": hareket.birim_maliyet,
                        "tutar": hareket.miktar * hareket.birim_maliyet,
                    }
                )
            return satirlar

    @staticmethod
    def belge_bul(belge_no, hareket_turu):
        """Hareket türü ve belge no ile ilgili evrakı bulur. Dönüş: (tur, kayit_id|belge_no)."""
        belge_no = (belge_no or "").strip()
        if not belge_no:
            return None
        from database.models.alis_faturasi import AlisFaturasi
        from database.models.alis_iade_faturasi import AlisIadeFaturasi
        from database.models.satis_faturasi import SatisFaturasi
        from database.models.satis_iade_faturasi import SatisIadeFaturasi

        with get_session() as session:
            if hareket_turu == "FATURA ÇIKIŞ":
                fatura = session.scalar(select(SatisFaturasi).where(SatisFaturasi.fatura_no == belge_no))
                if fatura:
                    return ("satis_fatura", fatura.id)
                iade = session.scalar(select(AlisIadeFaturasi).where(AlisIadeFaturasi.iade_no == belge_no))
                if iade:
                    return ("alis_iade", iade.id)
            elif hareket_turu == ALIS_IADE_CIKIS:
                iade = session.scalar(select(AlisIadeFaturasi).where(AlisIadeFaturasi.iade_no == belge_no))
                if iade:
                    return ("alis_iade", iade.id)
            elif hareket_turu == "FATURA GİRİŞ":
                from database.alis_fatura_kimlik import alis_tekil

                fatura = alis_tekil(session, belge_no)
                if fatura:
                    return ("alis_fatura", fatura.id)
            elif hareket_turu == "İRSALİYE GİRİŞ":
                from database.models.alis_irsaliyesi import AlisIrsaliyesi

                irs = session.scalar(select(AlisIrsaliyesi).where(AlisIrsaliyesi.irsaliye_no == belge_no))
                if irs:
                    return ("alis_irsaliye", irs.id)
            elif hareket_turu == "İADE GİRİŞ":
                iade = session.scalar(select(SatisIadeFaturasi).where(SatisIadeFaturasi.iade_no == belge_no))
                if iade:
                    return ("satis_iade", iade.id)
            elif hareket_turu == "GİRİŞ":
                return ("stok_giris", belge_no)
            elif hareket_turu in ("SAYIM GİRİŞ", "SAYIM ÇIKIŞ"):
                from database.models.stok_sayim import StokSayimFisi

                fis_id = session.scalar(select(StokSayimFisi.id).where(StokSayimFisi.fis_no == belge_no))
                if fis_id:
                    return ("stok_sayim", fis_id)
            elif hareket_turu == SARF_TUKETIM_CIKIS:
                from database.models.sarf_tuketim import SarfTuketimFisi
                from database.sarf_tuketim_service import tablo_var

                if tablo_var(session):
                    fis_id = session.scalar(select(SarfTuketimFisi.id).where(SarfTuketimFisi.fis_no == belge_no))
                    if fis_id:
                        return ("sarf_tuketim", fis_id)
        return None

    @staticmethod
    def stok_kaydi(
        veriler,
        fiyatlar,
        birimler=None,
        barkodlar=None,
        resimler=None,
        kdv_durumlari=None,
        fiyat_hesaplamalari=None,
        *,
        devir_is_id: int | None = None,
        plan_acilis=None,
        kart_acilis_dayanak: str | None = None,
        kaynak_stok_id=None,
    ):
        """kdv_durumlari: {fiyat_adi: "HARIC"|"DAHIL"|None}; verilmeyen fiyatın mevcut KDV anlamı korunur.

        fiyat_hesaplamalari: {fiyat_adi: {"hesaplama_modu": "MANUEL"|"LISTE", "satis_iskonto": ...}}

        Devir: plan_acilis / devir_is_id ile Kart Açılış = plan açılışı; dayanak «Devir».
        D2 49 pasif stok (kaynak_stok_id): kart oluşturma/güncelleme engellenir.
        """
        yazma_zorunlu("stok_duzenleme", "yeni_kayit")
        from database.kart_acilis import (
            DAYANAK_DEVIR,
            d2_stok_kart_yazimi_engelli,
            devir_yeni_kart_tarihleri,
            kart_acilis_koru,
            kart_acilis_uygula,
            yeni_kart_tarihleri,
        )

        veriler = kart_acilis_koru(dict(veriler or {}))
        kaynak_sid = kaynak_stok_id if kaynak_stok_id is not None else veriler.pop("kaynak_stok_id", None)
        if d2_stok_kart_yazimi_engelli(kaynak_sid):
            raise ValueError(
                f"Kaynak stok {kaynak_sid} D2 kapsam dışı 49 pasif listesinde; "
                "kart oluşturulmaz/güncellenmez."
            )
        from database import stok_kart_kilit as kilit
        from database import stok_kart_kullanim_service as kul

        kul.kapsam_dogrula(veriler.pop("_firma_kapsami", None))
        beklenen_surum = veriler.pop("_kart_surumu", None)
        birim_onayi = veriler.pop("_birim_onayi", None)
        aktarim = bool(veriler.pop("_aktarim", False))
        birim_bilgi = None
        with get_session() as session:
            stok_id = veriler.get("stok_id")
            yeni_kod = (veriler.get("stok_kodu") or "").strip()
            if not yeni_kod:
                raise ValueError("Stok kodu zorunludur.")

            stok = None
            if stok_id:
                if kilit.kart_kilitle(session, int(stok_id)) is None:
                    raise kul.StokKartiSilinmis(
                        "Bu stok kartı silinmiş. Kayıt yapılmadı; silinen kart yeniden oluşturulmaz.")
                stok = StokService._stok_yukle(session, stok_id=stok_id)
                kul.surum_dogrula(stok, beklenen_surum)
            if not stok:
                stok = session.scalar(
                    select(StokKarti).where(StokKarti.stok_kodu == yeni_kod)
                )
                if stok and veriler.get("yalniz_yeni"):
                    raise ValueError(
                        f"'{yeni_kod}' stok kodu «{stok.stok_adi}» kartında kullanılıyor; "
                        "yeni kart mevcut kaydın üzerine yazılmaz. Farklı bir stok kodu girin."
                    )
                if stok:
                    sid_mevcut = int(stok.id)
                    if kilit.kart_kilitle(session, sid_mevcut) is None:
                        raise kul.StokKartiSilinmis("Bu stok kartı silinmiş. Kayıt yapılmadı.")
                    stok = StokService._stok_yukle(session, stok_id=sid_mevcut)

            # Aynı stok kodu başka kartta var mı? (kendi kaydı hariç)
            kod_sorgu = select(StokKarti).where(StokKarti.stok_kodu == yeni_kod)
            if stok:
                kod_sorgu = kod_sorgu.where(StokKarti.id != stok.id)
            cakisan = session.scalar(kod_sorgu)
            if cakisan:
                raise ValueError(
                    f"'{yeni_kod}' stok kodu başka bir stok kartında kullanılıyor "
                    f"(id={cakisan.id}, ad={cakisan.stok_adi})."
                )

            if not stok:
                if kart_acilis_dayanak == DAYANAK_DEVIR or devir_is_id is not None or plan_acilis is not None:
                    tarihler = devir_yeni_kart_tarihleri(
                        devir_is_id=devir_is_id, plan_acilis=plan_acilis
                    )
                else:
                    tarihler = yeni_kart_tarihleri()
                stok = StokKarti(
                    stok_kodu=yeni_kod,
                    stok_adi=veriler["stok_adi"].strip(),
                    birim=veriler.get("birim") or "Adet",
                    kart_turu=veriler.get("kart_turu") or "Ticari Mal",
                )
                kart_acilis_uygula(stok, tarihler)
                session.add(stok)
                session.flush()

            yeni_birim = (veriler.get("birim") or "Adet").strip() or "Adet"
            eski_birim = (stok.birim or "").strip()
            if eski_birim and birim_anahtari(eski_birim) != birim_anahtari(yeni_birim):
                birimler, barkodlar, birim_bilgi = kul.birim_degisimi_hazirla(
                    session, stok, yeni_birim, birimler, barkodlar, fiyatlar, birim_onayi, aktarim=aktarim)
            if stok.stok_kodu != yeni_kod:
                kul.kod_baglarini_tasi(session, stok.stok_kodu, yeni_kod)
            stok.stok_kodu = yeni_kod
            yeni_ad = veriler["stok_adi"].strip()
            ad_degisti = (stok.stok_adi or "") != yeni_ad
            stok.stok_adi = yeni_ad
            if ad_degisti:
                StokService.liste_surumunu_artir()
            if eski_birim and eski_birim != yeni_birim:
                from database.user_audit import audit_document

                audit_document(
                    "stok_ana_birim_degisti",
                    modul="stok",
                    kayit_id=str(stok.id),
                    eski={"birim": eski_birim},
                    yeni={"birim": yeni_birim, "stok_kodu": yeni_kod},
                )
            stok.birim = yeni_birim
            stok.varsayilan_goruntuleme_birim = (
                (veriler.get("varsayilan_goruntuleme_birim") or "").strip() or None
            )
            stok.varsayilan_alis_birim = (veriler.get("varsayilan_alis_birim") or "").strip() or None
            stok.varsayilan_satis_birim = (veriler.get("varsayilan_satis_birim") or "").strip() or None
            stok.kart_turu = veriler.get("kart_turu") or "Ticari Mal"
            if "aktif" in veriler:
                stok.aktif = bool(veriler["aktif"])
            if "ana_kart_turu_id" in veriler:
                ana_id = veriler.get("ana_kart_turu_id")
                alt_id = veriler.get("alt_kart_turu_id")
                if ana_id and alt_id:
                    from database.kart_turu_service import KartTuruService
                    from database.models.kart_turu import KartAltTuru

                    alt = session.get(KartAltTuru, int(alt_id))
                    if not alt or int(alt.ana_tur_id) != int(ana_id):
                        raise ValueError(
                            "Alt stok kart türü seçilen ana türe bağlı değil; kayıt engellendi."
                        )
                stok.ana_kart_turu_id = int(ana_id) if ana_id else None
                stok.alt_kart_turu_id = int(alt_id) if alt_id else None
            stok.aciklama = veriler.get("aciklama") or None
            stok.muhasebe_stok_kodu = veriler.get("muhasebe_stok_kodu") or None
            stok.muhasebe_alis_kodu = veriler.get("muhasebe_alis_kodu") or None
            stok.muhasebe_satis_kodu = veriler.get("muhasebe_satis_kodu") or None
            stok.muhasebe_maliyet_kodu = veriler.get("muhasebe_maliyet_kodu") or None
            stok.muhasebe_kdv_alis_kodu = veriler.get("muhasebe_kdv_alis_kodu") or None
            stok.muhasebe_kdv_satis_kodu = veriler.get("muhasebe_kdv_satis_kodu") or None
            from database.fatura_kdv_service import firma_varsayilan_kdv_orani, kdv_deger

            ham_kdv = veriler.get("kdv_orani", None)
            # Boş → firma varsayılanı (%0 DNM'de); 0 geçerli kalır (or 20 kullanılmaz)
            kdv = kdv_deger(ham_kdv, bos_varsayilan=firma_varsayilan_kdv_orani())
            if kdv < 0 or kdv > 100:
                raise ValueError("KDV oranı 0–100 arasında olmalıdır.")
            stok.kdv_orani = kdv
            stok.iskonto_1 = decimal(veriler.get("iskonto_1") or "0", "1. iskonto", Decimal("0"))
            stok.iskonto_2 = decimal(veriler.get("iskonto_2") or "0", "2. iskonto", Decimal("0"))
            stok.iskonto_3 = decimal(veriler.get("iskonto_3") or "0", "3. iskonto", Decimal("0"))
            stok.marka = veriler.get("marka") or None
            stok.model = veriler.get("model") or None
            stok.fonksiyon1 = veriler.get("fonksiyon1") or None
            stok.fonksiyon2 = veriler.get("fonksiyon2") or None
            stok.renk = veriler.get("renk") or None
            stok.agirlik = veriler.get("agirlik") or None
            stok.birim1 = veriler.get("birim1") or None
            stok.birim2 = veriler.get("birim2") or None
            stok.birim3 = veriler.get("birim3") or None
            stok.rapor_grubu = veriler.get("rapor_grubu") or None
            # Üç seviyeli grup (servis doğrulaması)
            ana_gid = veriler.get("ana_grup_id")
            tali_gid = veriler.get("tali_grup_id")
            alt_gid = veriler.get("alt_grup_id")
            if ana_gid or tali_gid or alt_gid or "ana_grup_id" in veriler:
                from database.stok_grup_service import StokGrupService

                dog = StokGrupService.hiyerarsi_dogrula(ana_gid, tali_gid, alt_gid)
                if dog.get("pasif_uyari"):
                    # UI uyarmış olmalı; yine de kaydet — kullanıcı onayladı
                    pass
                stok.ana_grup_id = dog["ana_grup_id"]
                stok.tali_grup_id = dog["tali_grup_id"]
                stok.alt_grup_id = dog["alt_grup_id"]
                if dog["rapor_grubu"]:
                    stok.rapor_grubu = dog["rapor_grubu"]
            stok.raf_yeri = veriler.get("raf_yeri") or None
            stok.raf_omru = veriler.get("raf_omru") or None
            try:
                stok.minimum_stok = decimal(
                    veriler.get("minimum_stok") or "0", "Minimum stok", Decimal("0")
                )
            except Exception:
                stok.minimum_stok = Decimal("0")

            for tur in STOK_SECENEK_TURLERI:
                deger = (veriler.get(tur) or "").strip()
                if deger:
                    StokService._secenek_ekle(session, tur, deger)
            for birim_alan in ("birim1", "birim2", "birim3"):
                deger = (veriler.get(birim_alan) or "").strip()
                if not deger:
                    continue
                StokService._secenek_ekle(session, "birim", deger)

            # Eski fiyat adlarını yeni isimlere taşı
            normal_fiyatlar = []
            for ad, tutar in fiyatlar:
                hedef = ESKI_FIYAT_ESLEME.get(ad, ad)
                if str(tutar).strip() == "":
                    continue
                normal_fiyatlar.append((hedef, tutar))

            # Liste + ardışık 3 iskontodan fabrika fiyatı her zaman hesaplanır
            liste_deger = None
            for ad, tutar in list(normal_fiyatlar):
                if ad == "LİSTE FİYATI":
                    liste_deger = tutar
                    break
            if liste_deger is not None and str(liste_deger).strip() != "":
                fabrika = fabrika_fiyati_hesapla(
                    liste_deger, stok.iskonto_1, stok.iskonto_2, stok.iskonto_3
                )
                normal_fiyatlar = [
                    (ad, str(fabrika) if ad == "FABRİKA FİYATI" else tutar)
                    for ad, tutar in normal_fiyatlar
                ]
                if not any(ad == "FABRİKA FİYATI" for ad, _ in normal_fiyatlar):
                    normal_fiyatlar.append(("FABRİKA FİYATI", str(fabrika)))

            eski_fiyatlar = {f.fiyat_adi: f.tutar for f in list(stok.fiyatlar)}
            eski_kdv = {f.fiyat_adi: getattr(f, "kdv_durumu", None) for f in list(stok.fiyatlar)}
            eski_hesap = {
                f.fiyat_adi: (
                    getattr(f, "hesaplama_modu", None) or "MANUEL",
                    getattr(f, "satis_iskonto", None) or Decimal("0"),
                )
                for f in list(stok.fiyatlar)
            }
            for ad, durum in (kdv_durumlari or {}).items():
                durum = (str(durum).strip().upper() if durum else "") or None
                if durum not in (None, "HARIC", "DAHIL"):
                    raise ValueError(f"{ad}: KDV durumu HARIC, DAHIL veya boş olmalıdır.")
                eski_kdv[ad] = durum
            hesap_map = dict(fiyat_hesaplamalari or {})
            # Liste Fiyatına Bağlı satış fiyatlarını sunucu tarafında yeniden hesapla
            try:
                from database.satis_fiyat_listesi_service import liste_bagli_satis_fiyati
            except Exception:
                liste_bagli_satis_fiyati = None  # type: ignore
            yeniden_hesaplanan = []
            for ad, tutar in normal_fiyatlar:
                h = hesap_map.get(ad) or {}
                modu = (str(h.get("hesaplama_modu") or eski_hesap.get(ad, ("MANUEL",))[0] or "MANUEL")).upper()
                if modu not in ("MANUEL", "LISTE"):
                    modu = "MANUEL"
                if modu != "LISTE" or liste_bagli_satis_fiyati is None:
                    yeniden_hesaplanan.append((ad, tutar, modu, h))
                    continue
                if liste_deger is None or str(liste_deger).strip() == "":
                    raise ValueError(
                        f"{ad}: Liste Fiyatına Bağlı hesaplama için Liste Fiyatı girilmelidir."
                    )
                isk = h.get("satis_iskonto")
                if isk in (None, "") and ad in eski_hesap:
                    isk = eski_hesap[ad][1]
                try:
                    hesaplanan = liste_bagli_satis_fiyati(liste_deger, isk or 0)
                except ValueError as exc:
                    raise ValueError(f"{ad}: {exc}") from exc
                yeniden_hesaplanan.append((ad, str(hesaplanan), modu, {**h, "satis_iskonto": isk or 0}))
            normal_fiyatlar = [(a, t) for a, t, _m, _h in yeniden_hesaplanan]
            # SQLite unique: önce sil + flush, sonra ekle (INSERT-before-DELETE hatasını önler)
            stok.fiyatlar.clear()
            session.flush()
            yazilan = set()
            for ad, tutar, modu, h in yeniden_hesaplanan:
                if ad in yazilan:
                    continue
                yeni = decimal(tutar, ad, Decimal("0"))
                isk_ham = h.get("satis_iskonto")
                if isk_ham in (None, "") and ad in eski_hesap:
                    isk_ham = eski_hesap[ad][1]
                isk_d = decimal(isk_ham or "0", f"{ad} satış iskontosu", Decimal("0"))
                if isk_d < 0 or isk_d > 100:
                    raise ValueError(f"{ad}: satış iskontosu 0–100 arasında olmalıdır.")
                # Alış fiyatlarında hesaplama alanı yok sayılır (MANUEL/0)
                satis_mi = (ad or "").upper().startswith("SATIŞ FİYATI") or (ad or "").upper().startswith(
                    "SATIS FIYATI"
                )
                kayit_modu = modu if satis_mi else "MANUEL"
                kayit_isk = isk_d if satis_mi else Decimal("0")
                stok.fiyatlar.append(
                    StokFiyati(
                        fiyat_adi=ad,
                        tutar=yeni,
                        para_birimi="TL",
                        kdv_durumu=eski_kdv.get(ad),
                        hesaplama_modu=kayit_modu,
                        satis_iskonto=kayit_isk,
                    )
                )
                yazilan.add(ad)
                eski = eski_fiyatlar.get(ad)
                if eski is None or Decimal(eski) != yeni:
                    session.add(
                        StokFiyatGecmisi(
                            stok_id=stok.id,
                            fiyat_adi=ad,
                            eski_tutar=eski,
                            yeni_tutar=yeni,
                            degisim_tarihi=datetime.now(),
                        )
                    )

            if birimler is not None:
                StokService._birimleri_sessiona_yaz(
                    session, stok, birimler, ana_birim=stok.birim, ana_degisimi=birim_bilgi is not None
                )
                # Kart seviyesindeki varsayılanlar birim bayraklarından da türetilebilir
                for b in stok.birimler:
                    if b.varsayilan_goruntuleme and not stok.varsayilan_goruntuleme_birim:
                        stok.varsayilan_goruntuleme_birim = b.birim_adi
                    if b.varsayilan_alis and not stok.varsayilan_alis_birim:
                        stok.varsayilan_alis_birim = b.birim_adi
                    if b.varsayilan_satis and not stok.varsayilan_satis_birim:
                        stok.varsayilan_satis_birim = b.birim_adi
            if birim_bilgi is not None:
                kul.birim_degisimi_tamamla(session, stok, birim_bilgi)

            # 13 haneli stok kodu → birincil barkod (metin; baştaki sıfır korunur)
            barkod_yaz = barkodlar is not None
            senkron_rapor = None
            try:
                from database.stok_kodu_barkod_service import sync_for_save

                kaynak_barkodlar = barkodlar
                if kaynak_barkodlar is None:
                    kaynak_barkodlar = [
                        {
                            "barkod": str(getattr(b, "barkod", "") or ""),
                            "birim": getattr(b, "birim", None) or stok.birim or "Adet",
                            "fiyat_adi": getattr(b, "fiyat_adi", None) or "",
                            "fiyat": str(getattr(b, "fiyat", 0) or 0),
                            "aciklama": getattr(b, "aciklama", None) or "",
                        }
                        for b in list(getattr(stok, "barkodlar", None) or [])
                    ]
                    if not kaynak_barkodlar and getattr(stok, "barkod", None):
                        kaynak_barkodlar = [
                            {
                                "barkod": str(stok.barkod),
                                "birim": stok.birim or "Adet",
                                "fiyat_adi": "SATIŞ FİYATI 1",
                                "fiyat": "0",
                                "aciklama": "",
                            }
                        ]
                mukerrer_atla = bool(veriler.get("_barkod_mukerrer_atla"))
                barkodlar, senkron_rapor = sync_for_save(
                    kaynak_barkodlar,
                    yeni_kod,  # metin
                    birim=stok.birim or "Adet",
                    exclude_stock_id=int(stok.id) if stok.id else None,
                    raise_on_duplicate=not mukerrer_atla,
                )
                if (
                    barkod_yaz
                    or (senkron_rapor or {}).get("eklendi")
                    or (senkron_rapor or {}).get("guncellendi")
                    or (senkron_rapor or {}).get("kaldirildi")
                ):
                    barkod_yaz = True
            except ValueError:
                raise
            except Exception:
                # Senkron hatası kayıt yolunu kırmasın (eski davranış)
                if barkodlar is None:
                    barkod_yaz = False

            if barkod_yaz and barkodlar is not None:
                temiz_barkodlar = []
                gorulen = set()
                for kayit in barkodlar:
                    kod = str(kayit.get("barkod") or "").strip()  # metin; int'e çevirme
                    if not kod:
                        continue
                    if kod in gorulen:
                        raise ValueError(f"Aynı barkod birden fazla yazılmış: {kod}")
                    gorulen.add(kod)
                    if StokService._barkod_kullaniliyor_mu(session, kod, haric_stok_id=stok.id):
                        raise ValueError(f"'{kod}' barkodu başka bir stok kartında kullanılıyor.")
                    temiz_barkodlar.append(kayit)

                stok.barkodlar.clear()
                # Ana barkod alanını geçici boşalt; unique çakışmayı önler
                stok.barkod = None
                session.flush()
                for kayit in temiz_barkodlar:
                    kod = str(kayit.get("barkod") or "").strip()
                    stok.barkodlar.append(
                        StokBarkod(
                            barkod=kod,
                            birim=(kayit.get("birim") or stok.birim or "Adet").strip(),
                            fiyat_adi=(kayit.get("fiyat_adi") or None),
                            fiyat=decimal(kayit.get("fiyat") or "0", "Barkod fiyatı", Decimal("0")),
                            aciklama=(kayit.get("aciklama") or None),
                        )
                    )
                stok.barkod = stok.barkodlar[0].barkod if stok.barkodlar else None
                if senkron_rapor and (
                    senkron_rapor.get("eklendi") or senkron_rapor.get("guncellendi")
                ):
                    try:
                        from database.user_audit import audit_document

                        audit_document(
                            "stok_kodu_barkod_otomatik",
                            modul="stok",
                            kayit_id=str(stok.id),
                            belge_no=yeni_kod,
                            yeni={
                                "stok_kodu": yeni_kod,
                                "aksiyon": senkron_rapor.get("aksiyon"),
                                "ean_ok": bool(senkron_rapor.get("ean_ok")),
                            },
                        )
                    except Exception:
                        pass
            elif veriler.get("barkod") is not None:
                # Ana barkod alanı da metin olarak saklanır
                ham = veriler.get("barkod")
                stok.barkod = str(ham).strip() if ham not in (None, "") else None

            if resimler is not None:
                stok.resimler.clear()
                session.flush()
                for sira, kayit in enumerate(resimler):
                    yol = (kayit.get("dosya_yolu") or "").strip()
                    if not yol:
                        continue
                    stok.resimler.append(
                        StokResmi(
                            dosya_yolu=yol,
                            aciklama=kayit.get("aciklama") or None,
                            sira=sira,
                        )
                    )

            try:
                session.flush()
            except IntegrityError as hata:
                metin = str(getattr(hata, "orig", hata) or hata)
                if "stok_kodu" in metin.lower() or "uq_stok" in metin.lower() and "kod" in metin.lower():
                    raise ValueError(
                        f"'{yeni_kod}' stok kodu başka bir stok kartında kullanılıyor."
                    ) from hata
                if "barkod" in metin.lower():
                    raise ValueError("Barkod başka bir stok kartında kullanılıyor.") from hata
                raise ValueError(f"Kayıt çakışması: {metin}") from hata
            return StokService._stok_yukle(session, stok_id=stok.id)

    @staticmethod
    def resim_kopyala(stok_kodu, kaynak_yol):
        RESIM_KLASORU.mkdir(parents=True, exist_ok=True)
        kaynak = Path(kaynak_yol)
        if not kaynak.exists():
            raise ValueError("Seçilen resim dosyası bulunamadı.")
        guvenli = "".join(c for c in stok_kodu if c.isalnum() or c in ("-", "_")) or "stok"
        hedef = RESIM_KLASORU / f"{guvenli}_{datetime.now():%Y%m%d%H%M%S}_{kaynak.name}"
        shutil.copy2(kaynak, hedef)
        return str(hedef)

    @staticmethod
    def fiyatlar(stok_kodu):
        with get_session() as session:
            stok = session.scalar(
                select(StokKarti)
                .where(StokKarti.stok_kodu == stok_kodu)
                .options(selectinload(StokKarti.fiyatlar))
            )
            return list(stok.fiyatlar) if stok else []

    @staticmethod
    def alis_fiyatlari(stok_kodu):
        """Stok kartındaki ALIŞ fiyatlarını döner (eski ad eşlemeleri dahil)."""
        hedef = {(ad or "").strip().upper() for ad in ALIŞ_FIYAT_ADLARI}
        for eski, yeni in ESKI_FIYAT_ESLEME.items():
            if (yeni or "").strip().upper() in hedef:
                hedef.add((eski or "").strip().upper())
        return [
            fiyat
            for fiyat in StokService.fiyatlar(stok_kodu)
            if (fiyat.fiyat_adi or "").strip().upper() in hedef
        ]

    @staticmethod
    def satis_fiyatlari(stok_kodu):
        """Stok kartındaki SATIŞ fiyatlarını döner (eski ad eşlemeleri dahil)."""
        hedef = {(ad or "").strip().upper() for ad in SATIS_FIYAT_ADLARI}
        for eski, yeni in ESKI_FIYAT_ESLEME.items():
            if (yeni or "").strip().upper() in hedef:
                hedef.add((eski or "").strip().upper())

        def _satis_mi(ad: str) -> bool:
            a = (ad or "").strip().upper()
            if not a:
                return False
            if a in hedef:
                return True
            if a.startswith("SATIŞ FİYATI") or a.startswith("SATIS FIYATI"):
                return True
            return False

        bulunan = [
            fiyat
            for fiyat in StokService.fiyatlar(stok_kodu)
            if _satis_mi(fiyat.fiyat_adi)
        ]

        def _sira(fiyat):
            ad = (fiyat.fiyat_adi or "").strip().upper()
            for i, standart in enumerate(SATIS_FIYAT_ADLARI):
                if ad == standart.upper():
                    return (0, i, ad)
            return (1, 99, ad)

        return sorted(bulunan, key=_sira)

    @staticmethod
    def satis_fiyati_1(stok_kodu, varsayilan=Decimal("0")):
        """Stok kartındaki SATIŞ FİYATI 1 tutarını döner."""
        fiyatlar = StokService.fiyatlar(stok_kodu)
        for fiyat in fiyatlar:
            if (fiyat.fiyat_adi or "").strip().upper() == "SATIŞ FİYATI 1":
                return Decimal(str(fiyat.tutar))
        for fiyat in fiyatlar:
            ad = (fiyat.fiyat_adi or "").strip().upper()
            if ad.startswith("SATIŞ FİYATI"):
                return Decimal(str(fiyat.tutar))
        return Decimal(str(varsayilan))

    @staticmethod
    def son_alis_fiyati(stok_kodu, varsayilan=Decimal("0")):
        """Son alış faturası neti; yoksa karttaki ALIŞ FİYATI."""
        kod = (stok_kodu or "").strip()
        if not kod:
            return Decimal(str(varsayilan))
        net = StokService.son_alis_faturasi_net(stok_kodu=kod)
        if net is not None:
            return Decimal(str(net))
        for fiyat in StokService.fiyatlar(kod):
            if (fiyat.fiyat_adi or "").strip().upper() == "ALIŞ FİYATI":
                return Decimal(str(fiyat.tutar))
        return Decimal(str(varsayilan))

    @staticmethod
    def alis_fiyatini_guncelle(session, stok_kodu, net_fiyat):
        """Stok kartı ALIŞ FİYATI — iskonto sonrası KDV dahil net (eski çağrılar için).

        Yeni alış faturaları ``alis_stok_fiyat_service`` kullanır; bu metot paket vb. yollar içindir.
        """
        stok = session.scalar(
            select(StokKarti)
            .where(StokKarti.stok_kodu == (stok_kodu or "").strip())
            .options(selectinload(StokKarti.fiyatlar))
        )
        if not stok:
            return None
        yeni = decimal(net_fiyat, "Alış fiyatı", Decimal("0")).quantize(Decimal("0.0001"))
        mevcut = next((f for f in stok.fiyatlar if f.fiyat_adi == "ALIŞ FİYATI"), None)
        eski = mevcut.tutar if mevcut is not None else None
        if mevcut is None:
            stok.fiyatlar.append(
                StokFiyati(fiyat_adi="ALIŞ FİYATI", tutar=yeni, para_birimi="TL", kdv_durumu="DAHIL")
            )
        else:
            if Decimal(mevcut.tutar) == yeni and (getattr(mevcut, "kdv_durumu", None) or "").upper() == "DAHIL":
                return yeni
            mevcut.tutar = yeni
            mevcut.kdv_durumu = "DAHIL"
        session.add(
            StokFiyatGecmisi(
                stok_id=stok.id,
                fiyat_adi="ALIŞ FİYATI",
                eski_tutar=eski,
                yeni_tutar=yeni,
                degisim_tarihi=datetime.now(),
            )
        )
        return yeni

    @staticmethod
    def son_alis_faturasi_net(stok_kodu=None, stok_id=None):
        """Son geçerli Cin alışının iskonto sonrası KDV dahil net birim fiyatı (yoksa None)."""
        from database.alis_stok_fiyat_service import (
            satir_net_birim_ana,
            stok_icin_en_guncel_kaynak,
        )

        with get_session() as session:
            kod = (stok_kodu or "").strip()
            if not kod and stok_id:
                stok = session.get(StokKarti, int(stok_id))
                kod = stok.stok_kodu if stok else ""
            if not kod:
                return None
            pair = stok_icin_en_guncel_kaynak(session, kod)
            if pair is None:
                return None
            fatura, satir = pair
            net = satir_net_birim_ana(satir, fatura, kdv_dahil=True)
            if net is None:
                return None
            return Decimal(str(net)).quantize(Decimal("0.0001"))

    @staticmethod
    def lotlar(stok_kodu, depo_adi):
        with get_session() as session:
            return list(
                session.scalars(
                    select(StokLotu)
                    .join(StokKarti)
                    .join(Depo)
                    .where(
                        StokKarti.stok_kodu == stok_kodu,
                        Depo.ad == depo_adi,
                        StokLotu.kalan_miktar > 0,
                    )
                    .order_by(StokLotu.giris_tarihi, StokLotu.id)
                ).all()
            )

    @staticmethod
    def _maliyet_lotlardan(lotlar: list) -> dict:
        if lotlar:
            toplam_miktar = sum((lot.kalan_miktar for lot in lotlar), Decimal("0"))
            agirlikli = sum((lot.kalan_miktar * lot.birim_maliyet for lot in lotlar), Decimal("0"))
            return {
                "fifo": lotlar[0].birim_maliyet,
                "son_alis": lotlar[-1].birim_maliyet,
                "ortalama": sum((lot.birim_maliyet for lot in lotlar), Decimal("0")) / Decimal(len(lotlar)),
                "agirlikli": agirlikli / toplam_miktar if toplam_miktar else Decimal("0"),
            }
        sifir = Decimal("0")
        return {"fifo": sifir, "son_alis": sifir, "ortalama": sifir, "agirlikli": sifir}

    @staticmethod
    def lotlar_ve_maliyetler_toplu(stok_kodlari: list[str], depo_adi: str) -> dict[str, dict]:
        """Birden fazla stok kodu için lot + maliyet — tek oturum (N+1 önler)."""
        maliyet_zorunlu()
        kodlar = sorted({(k or "").strip() for k in stok_kodlari if (k or "").strip()})
        depo_adi = (depo_adi or "").strip()
        bos = {"lotlar": [], "maliyetler": StokService._maliyet_lotlardan([])}
        if not kodlar or not depo_adi:
            return {k: dict(bos) for k in kodlar}
        with get_session() as session:
            depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
            if not depo:
                return {k: dict(bos) for k in kodlar}
            kartlar = {
                k.stok_kodu: k
                for k in session.scalars(
                    select(StokKarti).where(StokKarti.stok_kodu.in_(kodlar))
                ).all()
            }
            id_to_kod = {int(k.id): kod for kod, k in kartlar.items()}
            lot_map: dict[str, list] = {kod: [] for kod in kodlar}
            if id_to_kod:
                for lot in session.scalars(
                    select(StokLotu)
                    .where(
                        StokLotu.stok_id.in_(list(id_to_kod.keys())),
                        StokLotu.depo_id == depo.id,
                        StokLotu.kalan_miktar > 0,
                    )
                    .order_by(StokLotu.giris_tarihi, StokLotu.id)
                ).all():
                    kod = id_to_kod.get(int(lot.stok_id))
                    if kod:
                        lot_map[kod].append(lot)
            sonuc: dict[str, dict] = {}
            for kod in kodlar:
                lotlar = lot_map.get(kod) or []
                if lotlar:
                    sonuc[kod] = {
                        "lotlar": lotlar,
                        "maliyetler": StokService._maliyet_lotlardan(lotlar),
                    }
                    continue
                alis = StokService.son_alis_maliyet_net(kod, Decimal("0"))
                if alis and alis > 0:
                    m = {"fifo": alis, "son_alis": alis, "ortalama": alis, "agirlikli": alis}
                else:
                    tahmini = StokService.paket_tahmini_birim_maliyet(kod, depo_adi)
                    if tahmini and tahmini > 0:
                        m = {
                            "fifo": tahmini,
                            "son_alis": tahmini,
                            "ortalama": tahmini,
                            "agirlikli": tahmini,
                        }
                    else:
                        m = StokService._maliyet_lotlardan([])
                sonuc[kod] = {"lotlar": [], "maliyetler": m}
            return sonuc

    @staticmethod
    def son_alis_maliyet_net(stok_kodu, varsayilan=Decimal("0")):
        """Maliyet için son geçerli alışın KDV hariç net birim fiyatı (kart DAHIL fiyatına düşmez)."""
        from database.alis_stok_fiyat_service import (
            satir_net_birim_ana,
            stok_icin_en_guncel_kaynak,
        )

        kod = (stok_kodu or "").strip()
        if not kod:
            return Decimal(str(varsayilan))
        with get_session() as session:
            pair = stok_icin_en_guncel_kaynak(session, kod)
            if pair is None:
                return Decimal(str(varsayilan))
            fatura, satir = pair
            net = satir_net_birim_ana(satir, fatura, kdv_dahil=False)
            if net is None:
                return Decimal(str(varsayilan))
            return Decimal(str(net)).quantize(Decimal("0.0001"))

    @staticmethod
    def maliyetler(stok_kodu, depo_adi):
        maliyet_zorunlu()
        lotlar = StokService.lotlar(stok_kodu, depo_adi)
        if lotlar:
            return StokService._maliyet_lotlardan(lotlar)
        # Lot yoksa: KDV hariç son alış neti (kart ALIŞ FİYATI artık KDV dahil)
        alis = StokService.son_alis_maliyet_net(stok_kodu, Decimal("0"))
        if alis and alis > 0:
            return {"fifo": alis, "son_alis": alis, "ortalama": alis, "agirlikli": alis}
        tahmini = StokService.paket_tahmini_birim_maliyet(stok_kodu, depo_adi)
        if tahmini and tahmini > 0:
            return {
                "fifo": tahmini,
                "son_alis": tahmini,
                "ortalama": tahmini,
                "agirlikli": tahmini,
            }
        return StokService._maliyet_lotlardan([])

    @staticmethod
    def fifo_envanter_degerleri(session, tarih: date | None = None) -> dict:
        """Stok×depo bazında tarihli FIFO miktar ve değer: {(stok_id, depo_id): {"miktar", "deger"}}.

        Miktar = tarih ≤ T giriş/çıkış hareketlerinin neti.
        Değer = aynı hareketlerle FIFO kuyruğunda kalan giriş katmanlarının (miktar × giriş
        birim maliyeti) toplamı. Çıkış hareketinin yazılmış birim maliyeti veya lot bağının
        bozulmuş olması (ör. EvoBulut ``-EKSI`` lotlarına sıfır maliyetli çıkış) değeri
        şişirmez; çıkış her zaman depodaki en eski açık katmandan düşülür. Stok yokken yapılan
        çıkış açığı sonraki girişten önce kapatılır (o pay katmana yazılmaz). Aynı günde önce
        girişler, sonra çıkışlar uygulanır.

        T'den sonra onaylanan masraf dağıtımlarının lot maliyetine eklediği pay, T'deki lot
        miktarı kadar geri düşülür (sonraki masraf geçmişi değiştirmez). Tarih verilmezse bugün.
        """
        as_of = tarih or date.today()
        sonuc: dict[tuple[int, int], dict] = {}
        lot_miktar: dict[int, Decimal] = {}
        lot_konum: dict[int, tuple[int, int]] = {}
        bekleyen_lotlar = {
            int(lid)
            for lid in session.scalars(
                select(StokLotu.id).where(StokLotu.maliyet_bekleniyor.is_(True))
            ).all()
        }
        # Her (stok, depo) için açık katman kuyruğu: [kalan_miktar, birim_maliyet, lot_id|None]
        kuyruklar: dict[tuple[int, int], deque] = {}
        # Kuyruk boşken yapılan çıkış (geçici negatif); sonraki giriş önce bu açığı kapar,
        # ancak o pay katmana yazılmaz — aksi halde net miktar 409 iken katman 2904 gibi şişer.
        acik_cikis: dict[tuple[int, int], Decimal] = {}
        # Aynı günde Evo/aktarım bazen çıkış satırına girişten küçük id verir; FIFO için
        # önce o günün girişleri, sonra çıkışları uygulanır (id yalnızca ikincil sıra).
        giris_once = case((StokHareketi.hareket_turu.in_(GIRIS_HAREKETLERI), 0), else_=1)
        satirlar = session.execute(
            select(
                StokHareketi.stok_id,
                StokHareketi.depo_id,
                StokHareketi.hareket_turu,
                StokHareketi.miktar,
                StokHareketi.birim_maliyet,
                StokHareketi.lot_id,
            )
            .where(StokHareketi.tarih <= as_of)
            .order_by(StokHareketi.tarih, giris_once, StokHareketi.id)
        ).all()
        for stok_id, depo_id, tur, miktar, maliyet, lot_id in satirlar:
            if tur in GIRIS_HAREKETLERI:
                isaret = Decimal("1")
            elif tur in CIKIS_HAREKETLERI:
                isaret = Decimal("-1")
            else:
                continue
            m_abs = Decimal(str(miktar or 0))
            if m_abs == 0:
                continue
            key = (int(stok_id), int(depo_id))
            kayit = sonuc.setdefault(
                key,
                {"miktar": Decimal("0"), "deger": Decimal("0"), "bekleyen_miktar": Decimal("0"), "maliyet_bekleniyor": False},
            )
            lid = int(lot_id) if lot_id else None
            if isaret > 0:
                kayit["miktar"] += m_abs
                maliyet_d = Decimal(str(maliyet or 0))
                katmana = m_abs
                acik = acik_cikis.get(key, Decimal("0"))
                if acik > 0:
                    kapa = acik if acik <= katmana else katmana
                    acik_cikis[key] = acik - kapa
                    katmana -= kapa
                if katmana > 0:
                    if lid is not None and lid in bekleyen_lotlar:
                        kayit["bekleyen_miktar"] += katmana
                        kayit["maliyet_bekleniyor"] = True
                    kuyruklar.setdefault(key, deque()).append([katmana, maliyet_d, lid])
                    if lid is not None:
                        lot_miktar[lid] = lot_miktar.get(lid, Decimal("0")) + katmana
                        lot_konum[lid] = key
            else:
                kayit["miktar"] -= m_abs
                kalan = m_abs
                kuyruk = kuyruklar.setdefault(key, deque())
                while kalan > 0 and kuyruk:
                    katman = kuyruk[0]
                    al = katman[0] if katman[0] <= kalan else kalan
                    katman[0] -= al
                    kalan -= al
                    if katman[2] is not None:
                        lot_miktar[katman[2]] = lot_miktar.get(katman[2], Decimal("0")) - al
                    if katman[0] == 0:
                        kuyruk.popleft()
                if kalan > 0:
                    acik_cikis[key] = acik_cikis.get(key, Decimal("0")) + kalan
        for key, kuyruk in kuyruklar.items():
            deger = sum((k[0] * k[1] for k in kuyruk if k[0] > 0), Decimal("0"))
            sonuc.setdefault(key, {"miktar": Decimal("0"), "deger": Decimal("0")})["deger"] = deger
        # Dönem sonu (as_of) sonrası onaylanan masraf payını her zaman düş —
        # çalıştırma gününe (date.today) bağlama; aksi halde aynı T farklı günlerde sapar.
        if tarih is not None:
            StokService._sonraki_masraf_paylarini_dus(session, as_of, sonuc, lot_miktar, lot_konum)
        for kayit in sonuc.values():
            kayit["deger"] = Decimal(str(kayit["deger"])).quantize(Decimal("0.01"))
        return sonuc

    @staticmethod
    def _sonraki_masraf_paylarini_dus(session, as_of, sonuc, lot_miktar, lot_konum) -> None:
        try:
            from database.masraf_dagitim_service import DURUM_ONAYLANDI, MasrafDagitimService, _q4
            from database.models.masraf_dagitim import MasrafDagitim
        except Exception:  # noqa: BLE001
            return
        try:
            dagitimlar = session.scalars(
                select(MasrafDagitim)
                .where(MasrafDagitim.durum == DURUM_ONAYLANDI, MasrafDagitim.dagitim_tarihi > as_of)
                .options(selectinload(MasrafDagitim.satirlar))
            ).all()
        except Exception:  # noqa: BLE001 — eski/kısmi şemada masraf tablosu olmayabilir
            return
        for d in dagitimlar:
            for s in d.satirlar:
                ana = Decimal(str(s.ana_miktar or 0))
                if not s.lot_id or ana <= 0:
                    continue
                e_kok = Decimal(str(s.pay or 0)) / ana
                lotlar: dict[int, Decimal] = {}
                MasrafDagitimService._lot_izi(session, int(s.lot_id), Decimal("1"), set(), lotlar, [])
                for lot_id, carpan in lotlar.items():
                    m = lot_miktar.get(int(lot_id), Decimal("0"))
                    key = lot_konum.get(int(lot_id))
                    if m == 0 or key is None:
                        continue
                    sonuc[key]["deger"] -= m * _q4(e_kok * carpan)

    @staticmethod
    def paket_tahmini_birim_maliyet(paket_stok_kodu, depo_adi):
        """1 paket için bileşen FIFO maliyetleri toplamı (üretim öncesi / yedek)."""
        with get_session() as session:
            paket = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == (paket_stok_kodu or "").strip()))
            if not paket:
                return Decimal("0")
            bilesenler = list(
                session.scalars(
                    select(StokPaketBilesen)
                    .where(StokPaketBilesen.paket_stok_id == paket.id)
                    .options(selectinload(StokPaketBilesen.bilesen_stok))
                ).all()
            )
        if not bilesenler:
            return Decimal("0")
        toplam = Decimal("0")
        for b in bilesenler:
            m = StokService.maliyetler(b.bilesen_stok.stok_kodu, depo_adi)
            birim = m.get("fifo") or m.get("agirlikli") or Decimal("0")
            toplam += birim * b.miktar
        return toplam

    @staticmethod
    def otomatik_lot_no(tedarikci, tarih):
        onek = "".join(c for c in (tedarikci or "").upper() if c.isalnum())[:4] or "LOT"
        return f"{onek}-{tarih:%Y%m%d}"

    @staticmethod
    def stok_girisi(stok_kodu, depo_adi, tedarikci, tarih, miktar, maliyet, lot_no=""):
        yazma_zorunlu("stok_duzenleme", "yeni_kayit")
        return StokService._stok_girisi_kaydet(
            stok_kodu, depo_adi, tedarikci, tarih, miktar, maliyet, lot_no
        )

    @staticmethod
    def _stok_girisi_kaydet(stok_kodu, depo_adi, tedarikci, tarih, miktar, maliyet, lot_no=""):
        """Yetki denetimsiz giriş; oturum açılmadan önceki sistem işleri (örnek veri) için."""
        miktar = decimal(miktar, "Miktar", Decimal("0.0001"))
        maliyet = decimal(maliyet, "Birim maliyet", Decimal("0"))
        with get_session() as session:
            stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
            depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
            if not stok:
                raise ValueError("Stok kartı bulunamadı.")
            if not depo:
                raise ValueError("Depo bulunamadı.")
            temel = lot_no.strip() or StokService.otomatik_lot_no(tedarikci, tarih)
            lot_adi, sira = temel, 1
            while session.scalar(
                select(StokLotu).where(
                    StokLotu.stok_id == stok.id, StokLotu.depo_id == depo.id, StokLotu.lot_no == lot_adi
                )
            ):
                sira += 1
                lot_adi = f"{temel}-{sira}"
            lot = StokLotu(
                stok_id=stok.id,
                depo_id=depo.id,
                lot_no=lot_adi,
                tedarikci=tedarikci or None,
                giris_tarihi=tarih,
                kalan_miktar=miktar,
                birim_maliyet=maliyet,
            )
            session.add(lot)
            session.flush()
            session.add(
                StokHareketi(
                    tarih=tarih,
                    hareket_turu="GİRİŞ",
                    belge_no=lot_adi,
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_id=lot.id,
                    miktar=miktar,
                    birim_maliyet=maliyet,
                )
            )
            stok_id_hook = int(stok.id)
            lot_no_hook = lot_adi
            sonuc_lot = lot
        StokService._sorulan_arama_hook(stok_id_hook, f"GIRIS:{lot_no_hook}")
        return sonuc_lot

    @staticmethod
    def _sorulan_arama_hook(stok_id: int, olay_anahtar: str = "") -> None:
        """Sorulan ürün arama görevini tetikler; hata stok girişini bozmaz."""
        try:
            from database.sorulan_urun_service import SorulanUrunService

            SorulanUrunService.stok_girisi_sonrasi_degerlendir(
                stok_id=int(stok_id),
                olay_anahtar=olay_anahtar or f"STOK:{stok_id}",
            )
        except Exception:
            pass

    @staticmethod
    def fatura_cikislarini_geri_al(session, belge_no):
        hareketler = session.scalars(
            select(StokHareketi).where(
                StokHareketi.belge_no == belge_no, StokHareketi.hareket_turu == "FATURA ÇIKIŞ"
            )
        ).all()
        for hareket in hareketler:
            if hareket.lot_id:
                lot = session.get(StokLotu, hareket.lot_id)
                if lot:
                    lot.kalan_miktar += hareket.miktar
            session.delete(hareket)
        if hareketler:
            from database.konsinye_satis_service import _tablo_var, satis_tahsislerini_geri_al

            if _tablo_var(session):
                from database.models.satis_faturasi import SatisFaturasi

                fid = session.scalar(select(SatisFaturasi.id).where(SatisFaturasi.fatura_no == belge_no))
                if fid:
                    satis_tahsislerini_geri_al(session, int(fid))

    @staticmethod
    def irsaliye_cikisi(session, belge_no, tarih, stok_kodu, depo_adi, miktar, lot=""):
        """Satış irsaliyesi sevk çıkışı — hareket_turu=İRSALİYE ÇIKIŞ."""
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
        depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
        if not stok:
            raise ValueError(f"{stok_kodu} kodlu ürünün stok kartı yok.")
        if not depo:
            raise ValueError(f"{depo_adi} deposu bulunamadı.")
        miktar = decimal(miktar, "Çıkış miktarı", Decimal("0.0001"))
        tercih_lot = (lot or "").strip()
        from database.konsinye_satis_service import firma_lotu_kosulu

        q = select(StokLotu).where(
            StokLotu.stok_id == stok.id, StokLotu.depo_id == depo.id, StokLotu.kalan_miktar > 0,
            firma_lotu_kosulu(),
        )
        if tercih_lot:
            tercih_lotlar = list(
                session.scalars(
                    q.where(StokLotu.lot_no == tercih_lot)
                    .order_by(StokLotu.giris_tarihi, StokLotu.id)
                    .with_for_update()
                ).all()
            )
            diger_lotlar = list(
                session.scalars(
                    q.where(StokLotu.lot_no != tercih_lot)
                    .order_by(StokLotu.giris_tarihi, StokLotu.id)
                    .with_for_update()
                ).all()
            )
            lotlar = tercih_lotlar + diger_lotlar
        else:
            lotlar = list(
                session.scalars(
                    q.order_by(StokLotu.giris_tarihi, StokLotu.id).with_for_update()
                ).all()
            )
        mevcut = sum((l.kalan_miktar for l in lotlar), Decimal("0"))
        if mevcut < miktar:
            eksik = miktar - mevcut
            raise ValueError(
                f"{stok.stok_adi} ({stok.stok_kodu})\n"
                f"Depo: {depo.ad}\n"
                f"Mevcut: {mevcut}\n"
                f"Gereken: {miktar}\n"
                f"Eksik: {eksik}"
            )
        kalan, maliyet, kullanilan = miktar, Decimal("0"), []
        for stok_lot in lotlar:
            if kalan <= 0:
                break
            cikan = min(kalan, stok_lot.kalan_miktar)
            stok_lot.kalan_miktar -= cikan
            kalan -= cikan
            maliyet += cikan * stok_lot.birim_maliyet
            kullanilan.append(f"{stok_lot.lot_no}:{cikan}")
            session.add(
                StokHareketi(
                    tarih=tarih,
                    hareket_turu="İRSALİYE ÇIKIŞ",
                    belge_no=belge_no,
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_id=stok_lot.id,
                    miktar=cikan,
                    birim_maliyet=stok_lot.birim_maliyet,
                )
            )
        return {"lot_cikisi": ", ".join(kullanilan), "fifo_birim_maliyeti": maliyet / miktar}

    @staticmethod
    def irsaliye_cikis_iptal(session, belge_no):
        """İrsaliye stok çıkışlarını belge_no ile geri alır (fatura_cikislarini_geri_al aynası)."""
        hareketler = session.scalars(
            select(StokHareketi).where(
                StokHareketi.belge_no == belge_no,
                StokHareketi.hareket_turu == "İRSALİYE ÇIKIŞ",
            )
        ).all()
        for hareket in hareketler:
            if hareket.lot_id:
                lot = session.get(StokLotu, hareket.lot_id)
                if lot:
                    lot.kalan_miktar += hareket.miktar
            session.delete(hareket)

    @staticmethod
    def irsaliye_iade_girisi(session, belge_no, tarih, stok_kodu, depo_adi, miktar, lot_no=""):
        """İrsaliye iade girişi — hareket_turu=İRSALİYE İADE GİRİŞ."""
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
        depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
        if not stok:
            raise ValueError(f"{stok_kodu} kodlu ürünün stok kartı yok.")
        if not depo:
            raise ValueError(f"{depo_adi} deposu bulunamadı.")
        miktar = decimal(miktar, "Giriş miktarı", Decimal("0.0001"))
        temel = (lot_no or "").strip() or StokService.otomatik_lot_no("IRS-IADE", tarih)
        lot_adi, sira = temel, 1
        while session.scalar(
            select(StokLotu).where(
                StokLotu.stok_id == stok.id, StokLotu.depo_id == depo.id, StokLotu.lot_no == lot_adi
            )
        ):
            sira += 1
            lot_adi = f"{temel}-{sira}"
        lot = StokLotu(
            stok_id=stok.id,
            depo_id=depo.id,
            lot_no=lot_adi,
            tedarikci=None,
            giris_tarihi=tarih,
            kalan_miktar=miktar,
            birim_maliyet=Decimal("0"),
        )
        session.add(lot)
        session.flush()
        session.add(
            StokHareketi(
                tarih=tarih,
                hareket_turu="İRSALİYE İADE GİRİŞ",
                belge_no=belge_no,
                stok_id=stok.id,
                depo_id=depo.id,
                lot_id=lot.id,
                miktar=miktar,
                birim_maliyet=Decimal("0"),
            )
        )
        return {"lot_girisi": lot_adi}

    @staticmethod
    def fatura_cikisi(
        session,
        belge_no,
        tarih,
        stok_kodu,
        depo_adi,
        miktar,
        tercih_lot="",
        *,
        eksi_izin: bool = False,
        hareket_turu: str = "FATURA ÇIKIŞ",
        sube_id: int | None = None,
        kesin_lotlar=None,
    ):
        """Satış faturası stok çıkışı (FIFO).

        ``kesin_lotlar``: [(lot_id, temel miktar)]. Verilirse yalnız bu lotlardan düşülür;
        yetersizlikte başka lota veya eksi stoğa geçilmez.

        ``eksi_izin=True`` (Devir): pozitif lotlar tükenince kalan miktar ``{belge}-EKSI``
        lotuna negatif yazılır; bilinmeyen maliyet satıl fiyatı/sıfır ile «doğrulanmış FIFO»
        sayılmaz — ``maliyet_belirsiz`` ve ``eksi_miktar`` döner.
        """
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
        depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
        if not stok:
            raise ValueError(f"{stok_kodu} kodlu ürünün stok kartı yok.")
        if not depo:
            raise ValueError(f"{depo_adi} deposu bulunamadı.")
        miktar = decimal(miktar, "Çıkış miktarı", Decimal("0.0001"))
        tercih = (tercih_lot or "").strip()
        from database.konsinye_satis_service import firma_lotu_kosulu

        q = select(StokLotu).where(
            StokLotu.stok_id == stok.id, StokLotu.depo_id == depo.id, StokLotu.kalan_miktar > 0,
            firma_lotu_kosulu(),
        )
        # Devir: hayali EVB-OTO lotları FIFO'ya girmez (satış fiyatı maliyet sayılmaz)
        if eksi_izin:
            q = q.where(~StokLotu.lot_no.like("EVB-OTO-%"))
        # Tercih lot varsa önce o, kalan ihtiyaç diğer lotlardan FIFO (sert filtre yok —
        # aksi halde toplam stok yeterliyken satırdaki eski/otomatik lot onayı sahte engeller).
        kesin = {}
        if kesin_lotlar is not None:
            from database.konsinye_service import KonsinyeService

            kesin = {int(lid): Decimal(str(m)) for lid, m in kesin_lotlar}
            if len(kesin) != len(kesin_lotlar) or any(m <= 0 for m in kesin.values()) \
                    or sum(kesin.values(), Decimal("0")) != miktar:
                raise ValueError(f"{stok.stok_kodu}: lot dağılımı çıkış miktarıyla uyuşmuyor.")
            eksi_izin = False
            session.flush()
            bulunan = {int(l.id): l for l in session.scalars(
                select(StokLotu).where(StokLotu.id.in_(list(kesin))).order_by(StokLotu.id)
                .with_for_update().execution_options(populate_existing=True))}
            lotlar = []
            for lid, m in kesin.items():
                lot = bulunan.get(lid)
                if (lot is None or lot.stok_id != stok.id or lot.depo_id != depo.id
                        or not KonsinyeService.lot_firma_mulkiyeti_mi(lot)):
                    raise ValueError(f"{stok.stok_kodu}: seçilen lot bu ürün ve depoya ait değil.")
                if Decimal(str(lot.kalan_miktar)) < m:
                    raise ValueError(
                        f"{stok.stok_adi} ({stok.stok_kodu}): {lot.lot_no} lotunda yetersiz stok. "
                        f"Mevcut: {lot.kalan_miktar}, gereken: {m}.")
                lotlar.append(lot)
        elif tercih:
            tercih_lotlar = list(
                session.scalars(
                    q.where(StokLotu.lot_no == tercih)
                    .order_by(StokLotu.giris_tarihi, StokLotu.id)
                    .with_for_update()
                ).all()
            )
            diger_lotlar = list(
                session.scalars(
                    q.where(StokLotu.lot_no != tercih)
                    .order_by(StokLotu.giris_tarihi, StokLotu.id)
                    .with_for_update()
                ).all()
            )
            lotlar = tercih_lotlar + diger_lotlar
        else:
            lotlar = list(
                session.scalars(
                    q.order_by(StokLotu.giris_tarihi, StokLotu.id).with_for_update()
                ).all()
            )
        mevcut = sum((lot.kalan_miktar for lot in lotlar), Decimal("0"))
        if mevcut < miktar and not eksi_izin:
            eksik = miktar - mevcut
            raise ValueError(
                f"{stok.stok_adi} ({stok.stok_kodu})\n"
                f"Depo: {depo.ad}\n"
                f"Mevcut: {mevcut}\n"
                f"Gereken: {miktar}\n"
                f"Eksik: {eksik}"
            )
        kalan, maliyet, kullanilan = miktar, Decimal("0"), []
        bilinen_miktar = Decimal("0")
        bekleyen_maliyet = False
        parcalar, lot_nolari = [], {}
        for lot in lotlar:
            if kalan <= 0:
                break
            cikan = kesin[int(lot.id)] if kesin else min(kalan, lot.kalan_miktar)
            lot.kalan_miktar -= cikan
            kalan -= cikan
            bilinen_miktar += cikan
            maliyet += cikan * lot.birim_maliyet
            if bool(getattr(lot, "maliyet_bekleniyor", False)):
                bekleyen_maliyet = True
            kullanilan.append(f"{lot.lot_no}:{cikan.normalize():f}" if kesin else f"{lot.lot_no}:{cikan}")
            parcalar.append(
                StokHareketi(
                    sube_id=sube_id,
                    tarih=tarih,
                    hareket_turu=hareket_turu,
                    belge_no=belge_no,
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_id=lot.id,
                    miktar=cikan,
                    birim_maliyet=lot.birim_maliyet,
                )
            )
            session.add(parcalar[-1])
            lot_nolari[int(lot.id)] = lot.lot_no
        eksi_miktar = kalan if kalan > 0 else Decimal("0")
        if eksi_miktar > 0:
            # Negatif LOT: kaynak çıkışı bir kez işlenir; maliyet bilinmiyor (satış fiyatı/0 = FIFO değil)
            eksi_no = f"{str(belge_no).strip()}-EKSI"[:50]
            eksi_lot = session.scalar(
                select(StokLotu).where(
                    StokLotu.stok_id == stok.id,
                    StokLotu.depo_id == depo.id,
                    StokLotu.lot_no == eksi_no,
                )
            )
            if eksi_lot is None:
                eksi_lot = StokLotu(
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_no=eksi_no,
                    tedarikci="Eksi stok (kaynak çıkış)",
                    giris_tarihi=tarih,
                    kalan_miktar=Decimal("0"),
                    birim_maliyet=Decimal("0"),
                )
                session.add(eksi_lot)
                session.flush()
            eksi_lot.kalan_miktar = Decimal(str(eksi_lot.kalan_miktar or 0)) - eksi_miktar
            kullanilan.append(f"{eksi_no}:{eksi_miktar}")
            session.add(
                StokHareketi(
                    tarih=tarih,
                    hareket_turu="FATURA ÇIKIŞ",
                    belge_no=belge_no,
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_id=eksi_lot.id,
                    miktar=eksi_miktar,
                    # Yer tutucu — doğrulanmış FIFO maliyeti değil (maliyet_belirsiz=True)
                    birim_maliyet=Decimal("0"),
                )
            )
        # Eksi payda maliyet 0 yer tutucudur; birim = bilinen toplam / tüm miktar
        # (satır toplam maliyeti ≈ bilinen). Rapor motoru -EKSI ile «bulunamadı» ayırır;
        # bu ortalama «doğrulanmış sıfır» sayılmaz.
        fifo = (maliyet / miktar) if miktar else Decimal("0")
        cikis_metni = ", ".join(kullanilan)
        if kesin and len(cikis_metni) > 100:
            cikis_metni = f"Çoklu Lot ({len(kullanilan)} lot)"
        return {
            "lot_cikisi": cikis_metni,
            "parcalar": parcalar,
            "lot_nolari": lot_nolari,
            "fifo_birim_maliyeti": fifo,
            "bilinen_miktar": bilinen_miktar,
            "bilinen_maliyet_toplam": maliyet,
            "eksi_miktar": eksi_miktar,
            "maliyet_belirsiz": eksi_miktar > 0 or bekleyen_maliyet,
        }

    @staticmethod
    def alis_iade_cikisi(session, belge_no, tarih, stok_id, depo_id, miktar, lot_idler=None) -> list[dict]:
        """Alış iadesi stok çıkışı — hareket_turu=ALIŞ İADE ÇIKIŞ.

        ``lot_idler`` verilirse yalnız bu katmanlardan (sırasıyla) çıkılır; yoksa seçili depoda FIFO.
        Başka depodaki mal kullanılmaz. Dönüş: katman bazında miktar/maliyet/hareket kimliği.
        """
        miktar = decimal(miktar, "Çıkış miktarı", Decimal("0.0001"))
        q = select(StokLotu).where(
            StokLotu.stok_id == int(stok_id), StokLotu.depo_id == int(depo_id), StokLotu.kalan_miktar > 0
        )
        if lot_idler:
            q = q.where(StokLotu.id.in_([int(i) for i in lot_idler]))
            sira = {int(i): n for n, i in enumerate(lot_idler)}
            lotlar = sorted(session.scalars(q).all(), key=lambda l: sira.get(int(l.id), 0))
        else:
            lotlar = list(session.scalars(q.order_by(StokLotu.giris_tarihi, StokLotu.id)).all())
        mevcut = sum((Decimal(str(l.kalan_miktar)) for l in lotlar), Decimal("0"))
        if mevcut < miktar:
            raise ValueError(f"Stok yetersiz. Çıkılabilir: {mevcut.normalize()}, istenen: {miktar.normalize()}")
        kalan, parcalar = miktar, []
        for lot in lotlar:
            if kalan <= 0:
                break
            cikan = min(kalan, Decimal(str(lot.kalan_miktar)))
            lot.kalan_miktar = Decimal(str(lot.kalan_miktar)) - cikan
            kalan -= cikan
            hareket = StokHareketi(
                tarih=tarih, hareket_turu=ALIS_IADE_CIKIS, belge_no=belge_no, stok_id=int(stok_id),
                depo_id=int(depo_id), lot_id=lot.id, miktar=cikan, birim_maliyet=lot.birim_maliyet,
            )
            session.add(hareket)
            session.flush()
            parcalar.append({"lot_id": int(lot.id), "lot_no": lot.lot_no, "miktar": cikan,
                             "birim_maliyet": Decimal(str(lot.birim_maliyet)), "hareket_id": int(hareket.id)})
        return parcalar

    @staticmethod
    def alis_iade_cikislarini_geri_al(session, belge_no) -> int:
        """İadenin stok çıkışlarını aynı katmana, kaydedilmiş miktarla geri koyar (eski FATURA ÇIKIŞ dahil)."""
        hareketler = session.scalars(
            select(StokHareketi).where(
                StokHareketi.belge_no == belge_no,
                StokHareketi.hareket_turu.in_((ALIS_IADE_CIKIS, "FATURA ÇIKIŞ")),
            )
        ).all()
        for hareket in hareketler:
            if hareket.lot_id:
                lot = session.get(StokLotu, hareket.lot_id)
                if lot:
                    lot.kalan_miktar = Decimal(str(lot.kalan_miktar)) + Decimal(str(hareket.miktar))
            session.delete(hareket)
        return len(hareketler)

    @staticmethod
    def fatura_girisi(session, belge_no, tarih, stok_kodu, depo_adi, miktar, birim_maliyet, tedarikci="", lot_no=""):
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
        depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
        if not stok:
            raise ValueError(f"{stok_kodu} kodlu ürünün stok kartı yok.")
        if not depo:
            raise ValueError(f"{depo_adi} deposu bulunamadı.")
        miktar = decimal(miktar, "Giriş miktarı", Decimal("0.0001"))
        maliyet = decimal(birim_maliyet, "Birim maliyet", Decimal("0"))
        temel = (lot_no or "").strip() or StokService.otomatik_lot_no(tedarikci, tarih)
        lot_adi, sira = temel, 1
        while session.scalar(
            select(StokLotu).where(
                StokLotu.stok_id == stok.id, StokLotu.depo_id == depo.id, StokLotu.lot_no == lot_adi
            )
        ):
            sira += 1
            lot_adi = f"{temel}-{sira}"
        lot = StokLotu(
            stok_id=stok.id,
            depo_id=depo.id,
            lot_no=lot_adi,
            tedarikci=tedarikci or None,
            giris_tarihi=tarih,
            kalan_miktar=miktar,
            birim_maliyet=maliyet,
        )
        session.add(lot)
        session.flush()
        session.add(
            StokHareketi(
                tarih=tarih,
                hareket_turu="FATURA GİRİŞ",
                belge_no=belge_no,
                stok_id=stok.id,
                depo_id=depo.id,
                lot_id=lot.id,
                miktar=miktar,
                birim_maliyet=maliyet,
            )
        )
        return {
            "lot_girisi": lot_adi,
            "birim_maliyet": maliyet,
            "lot_id": int(lot.id),
            "stok_id": int(stok.id),
        }

    @staticmethod
    def giris_lotu_bagli_hareketleri(session, belge_no, hareket_turu="FATURA GİRİŞ") -> list[dict]:
        """Belgenin açtığı lotlardan yapılmış (giriş dışı) hareketler: satış, iade, transfer, sayım…"""
        girisler = session.scalars(
            select(StokHareketi).where(
                StokHareketi.belge_no == belge_no, StokHareketi.hareket_turu == hareket_turu
            )
        ).all()
        lot_idler = {int(h.lot_id) for h in girisler if h.lot_id}
        giris_idler = {int(h.id) for h in girisler}
        if not lot_idler:
            return []
        bagli = session.scalars(
            select(StokHareketi)
            .where(StokHareketi.lot_id.in_(lot_idler), StokHareketi.id.notin_(giris_idler))
            .order_by(StokHareketi.tarih, StokHareketi.id)
        ).all()
        stoklar = {
            s.id: s
            for s in session.scalars(
                select(StokKarti).where(StokKarti.id.in_({int(h.stok_id) for h in bagli} or {0}))
            ).all()
        }
        sonuc = []
        for h in bagli:
            stok = stoklar.get(int(h.stok_id))
            sonuc.append({
                "hareket_id": int(h.id),
                "belge_no": h.belge_no,
                "hareket_turu": h.hareket_turu,
                "tarih": h.tarih,
                "stok_kodu": stok.stok_kodu if stok else "",
                "stok_adi": stok.stok_adi if stok else "",
                "miktar": Decimal(str(h.miktar or 0)),
            })
        # Hareket kaydı kalmamış ama lot miktarı azalmışsa da bağlı say
        hareketli_lotlar = {int(h.lot_id) for h in bagli if h.lot_id}
        for h in girisler:
            if not h.lot_id or int(h.lot_id) in hareketli_lotlar:
                continue
            lot = session.get(StokLotu, int(h.lot_id))
            if lot is not None and Decimal(str(lot.kalan_miktar)) < Decimal(str(h.miktar)):
                sonuc.append({
                    "hareket_id": None,
                    "belge_no": "?",
                    "hareket_turu": "LOT KALANI AZALMIŞ",
                    "tarih": None,
                    "stok_kodu": "",
                    "stok_adi": "",
                    "miktar": Decimal(str(h.miktar)) - Decimal(str(lot.kalan_miktar)),
                })
        return sonuc

    @staticmethod
    def bagli_alis_mesaji(belge_no: str, bagli: list[dict], islem: str) -> str:
        satirlar = []
        for b in bagli[:12]:
            tarih = b["tarih"].strftime("%d.%m.%Y") if b.get("tarih") else ""
            satirlar.append(
                f"• {b['belge_no']} ({b['hareket_turu']}) {tarih} — {b['stok_kodu']} {b['stok_adi']}: "
                f"{b['miktar'].normalize():f}"
            )
        if len(bagli) > 12:
            satirlar.append(f"• … ve {len(bagli) - 12} hareket daha")
        return (
            f"{belge_no} alış faturası {islem}: bu alışın stoğundan satış/çıkış yapılmış.\n"
            "Bağlı hareketler:\n" + "\n".join(satirlar) + "\n\n"
            "Ürün, miktar, birim, depo veya lot değişikliği için önce ilgili satışı iptal edin "
            "veya satış/alış iadesi belgesiyle düzeltin.\n"
            "Birim fiyat, iskonto ve KDV mali düzeltmeleri bağlı satış varken yapılabilir; "
            "açıklama / belge yolu / tedarikçi fatura no da serbesttir."
        )

    @staticmethod
    def alis_giris_maliyetini_guncelle(session, belge_no: str, urun_kodu: str, yeni_birim_maliyet) -> None:
        """FATURA GİRİŞ + lot + aynı lot üzerindeki çıkış hareketlerinin birim maliyetini günceller.

        Miktar/lot bağlantısı değişmez. Stok kartı ALIŞ FİYATI (KDV dahil) buradan yazılmaz.
        """
        from database.models.stok import StokHareketi, StokLotu

        kod = (urun_kodu or "").strip()
        if not kod:
            return
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == kod))
        if stok is None:
            return
        yeni = decimal(yeni_birim_maliyet, "Birim maliyet", Decimal("0")).quantize(Decimal("0.0001"))
        girisler = list(
            session.scalars(
                select(StokHareketi).where(
                    StokHareketi.belge_no == belge_no,
                    StokHareketi.hareket_turu == "FATURA GİRİŞ",
                    StokHareketi.stok_id == int(stok.id),
                )
            ).all()
        )
        lot_idler: set[int] = set()
        for h in girisler:
            h.birim_maliyet = yeni
            if h.lot_id:
                lot_idler.add(int(h.lot_id))
                lot = session.get(StokLotu, int(h.lot_id))
                if lot is not None:
                    lot.birim_maliyet = yeni
        if not lot_idler:
            return
        # Aynı lotlardan yapılmış çıkış/transfer hareketlerinin FIFO birim maliyeti
        diger = session.scalars(
            select(StokHareketi).where(
                StokHareketi.lot_id.in_(lot_idler),
                StokHareketi.hareket_turu != "FATURA GİRİŞ",
            )
        ).all()
        for h in diger:
            h.birim_maliyet = yeni

    @staticmethod
    def fatura_girislerini_geri_al(session, belge_no):
        bagli = StokService.giris_lotu_bagli_hareketleri(session, belge_no)
        if bagli:
            raise BagliAlisHatasi(
                StokService.bagli_alis_mesaji(belge_no, bagli, "geri alınamaz"), bagli
            )
        hareketler = session.scalars(
            select(StokHareketi).where(
                StokHareketi.belge_no == belge_no, StokHareketi.hareket_turu == "FATURA GİRİŞ"
            )
        ).all()
        for hareket in hareketler:
            if hareket.lot_id:
                lot = session.get(StokLotu, hareket.lot_id)
                if lot:
                    from database.satis_lot_service import lot_silinebilir

                    if lot.kalan_miktar == hareket.miktar and lot_silinebilir(session, lot.id):
                        session.delete(lot)
                    else:
                        lot.kalan_miktar = lot.kalan_miktar - hareket.miktar
            session.delete(hareket)

    @staticmethod
    def depo_transfer_fis_no():
        """DTF000001 formatında artan depo transfer fiş numarası."""
        onek = "DTF"
        with get_session() as session:
            son = session.scalar(
                select(DepoTransferFisi.fis_no)
                .where(DepoTransferFisi.fis_no.like(f"{onek}%"))
                .order_by(DepoTransferFisi.fis_no.desc())
            )
        if not son:
            return f"{onek}000001"
        try:
            sira = int(str(son)[len(onek):]) + 1
        except ValueError:
            sira = 1
        return f"{onek}{sira:06d}"

    @staticmethod
    def depo_transfer_listele():
        with get_session() as session:
            return list(
                session.scalars(
                    select(DepoTransferFisi)
                    .options(selectinload(DepoTransferFisi.satirlar))
                    .order_by(DepoTransferFisi.fis_tarihi.desc(), DepoTransferFisi.id.desc())
                ).all()
            )

    @staticmethod
    def depo_transfer_getir(fis_id):
        with get_session() as session:
            return session.scalar(
                select(DepoTransferFisi)
                .where(DepoTransferFisi.id == fis_id)
                .options(selectinload(DepoTransferFisi.satirlar))
            )

    @staticmethod
    def _transfer_cikisi(session, belge_no, tarih, stok_kodu, depo_adi, miktar, sube_id=None):
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
        depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
        if not stok:
            raise ValueError(f"{stok_kodu} kodlu ürünün stok kartı yok.")
        if not depo:
            raise ValueError(f"{depo_adi} deposu bulunamadı.")
        miktar = decimal(miktar, "Çıkış miktarı", Decimal("0.0001"))
        lotlar = list(
            session.scalars(
                select(StokLotu)
                .where(
                    StokLotu.stok_id == stok.id,
                    StokLotu.depo_id == depo.id,
                    StokLotu.kalan_miktar > 0,
                )
                .order_by(StokLotu.giris_tarihi, StokLotu.id)
            ).all()
        )
        mevcut = sum((lot.kalan_miktar for lot in lotlar), Decimal("0"))
        if mevcut < miktar:
            raise ValueError(
                f"{stok.stok_adi} için {depo.ad} stok yetersiz. Mevcut: {mevcut}, istenen: {miktar}"
            )
        kalan, parcalar = miktar, []
        for lot in lotlar:
            if kalan <= 0:
                break
            cikan = min(kalan, lot.kalan_miktar)
            lot.kalan_miktar -= cikan
            kalan -= cikan
            parcalar.append({
                "lot_no": lot.lot_no,
                "miktar": cikan,
                "birim_maliyet": lot.birim_maliyet,
                "giris_tarihi": lot.giris_tarihi,
                "tedarikci": lot.tedarikci,
            })
            session.add(
                StokHareketi(
                    sube_id=sube_id,
                    tarih=tarih,
                    hareket_turu="TRANSFER ÇIKIŞ",
                    belge_no=belge_no,
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_id=lot.id,
                    miktar=cikan,
                    birim_maliyet=lot.birim_maliyet,
                )
            )
        return parcalar

    @staticmethod
    def _transfer_girisi(session, belge_no, tarih, stok_kodu, depo_adi, parcalar, cikis_depo, sube_id=None):
        """Çıkan her lot parçası hedef depoda aynı lot no, giriş tarihi ve birim maliyetle açılır."""
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
        depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
        if not stok:
            raise ValueError(f"{stok_kodu} kodlu ürünün stok kartı yok.")
        if not depo:
            raise ValueError(f"{depo_adi} deposu bulunamadı.")
        adlar = []
        for p in parcalar:
            temel = (p.get("lot_no") or "").strip() or StokService.otomatik_lot_no(f"TRF-{cikis_depo}", tarih)
            lot_adi, sira = temel, 1
            while session.scalar(
                select(StokLotu).where(
                    StokLotu.stok_id == stok.id, StokLotu.depo_id == depo.id, StokLotu.lot_no == lot_adi
                )
            ):
                sira += 1
                lot_adi = f"{temel}-{sira}"
            lot = StokLotu(
                stok_id=stok.id,
                depo_id=depo.id,
                lot_no=lot_adi,
                tedarikci=p.get("tedarikci") or f"TRANSFER ({cikis_depo})",
                giris_tarihi=p.get("giris_tarihi") or tarih,
                kalan_miktar=p["miktar"],
                birim_maliyet=p["birim_maliyet"],
            )
            session.add(lot)
            session.flush()
            session.add(
                StokHareketi(
                    sube_id=sube_id,
                    tarih=tarih,
                    hareket_turu="TRANSFER GİRİŞ",
                    belge_no=belge_no,
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_id=lot.id,
                    miktar=p["miktar"],
                    birim_maliyet=p["birim_maliyet"],
                )
            )
            adlar.append(lot_adi)
        return adlar

    @staticmethod
    def depo_transfer_kaydet(veriler, satirlar):
        yazma_zorunlu("stok_duzenleme")
        if not satirlar:
            raise ValueError("En az bir transfer satırı ekleyin.")
        cikis = (veriler.get("cikis_depo") or "").strip()
        giris = (veriler.get("giris_depo") or "").strip()
        if not cikis or not giris:
            raise ValueError("Çıkış ve giriş deposu seçilmelidir.")
        if cikis == giris:
            raise ValueError("Çıkış ve giriş deposu aynı olamaz.")
        tarih = veriler.get("fis_tarihi")
        if not isinstance(tarih, date):
            raise ValueError("Fiş tarihi geçersiz.")
        fis_no = (veriler.get("fis_no") or "").strip() or StokService.depo_transfer_fis_no()

        with get_session() as session:
            from database.sube_service import SubeService

            sube_id = SubeService.transaction_subesi(session, veriler.get("sube_id"))
            giris_sube_id = (
                SubeService.transaction_subesi(session, veriler.get("giris_sube_id"))
                if veriler.get("giris_sube_id")
                else sube_id
            )
            if session.scalar(select(DepoTransferFisi).where(DepoTransferFisi.fis_no == fis_no)):
                raise ValueError(f"{fis_no} numaralı fiş zaten var.")
            genel = Decimal("0")
            fis = DepoTransferFisi(
                fis_no=fis_no,
                sube_id=sube_id,
                giris_sube_id=giris_sube_id,
                fis_tarihi=tarih,
                cikis_depo=cikis,
                giris_depo=giris,
                aciklama=(veriler.get("aciklama") or "").strip() or None,
                genel_toplam=0,
            )
            session.add(fis)
            session.flush()
            for veri in satirlar:
                miktar = decimal(veri["miktar"], "Miktar", Decimal("0.0001"))
                stok = session.scalar(
                    select(StokKarti)
                    .where(StokKarti.stok_kodu == veri["urun_kodu"])
                    .options(selectinload(StokKarti.birimler))
                )
                if stok is None:
                    raise ValueError(f"{veri['urun_kodu']} kodlu ürünün stok kartı yok.")
                birim = (veri.get("birim") or stok.birim or "Adet").strip()
                temel_miktar = (miktar * StokService.birim_carpani_kesin(stok, birim)).quantize(Decimal("0.0001"))
                # Maliyet kullanıcı fiyatından değil, çıkan FIFO lotlarından taşınır
                parcalar = StokService._transfer_cikisi(
                    session, fis_no, tarih, veri["urun_kodu"], cikis, temel_miktar, sube_id=sube_id
                )
                giris_lotlari = StokService._transfer_girisi(
                    session, fis_no, tarih, veri["urun_kodu"], giris, parcalar, cikis,
                    sube_id=giris_sube_id,
                )
                tutar = sum((p["miktar"] * p["birim_maliyet"] for p in parcalar), Decimal("0"))
                fiyat = (tutar / miktar).quantize(Decimal("0.0001")) if miktar else Decimal("0")
                genel += tutar
                session.add(
                    DepoTransferFisiSatiri(
                        fis_id=fis.id,
                        urun_kodu=veri["urun_kodu"],
                        urun_adi=veri["urun_adi"],
                        birim=birim,
                        miktar=miktar,
                        birim_fiyat=fiyat,
                        tutar=tutar,
                        lot_cikisi=", ".join(f"{p['lot_no']}:{p['miktar']}" for p in parcalar)[:500],
                        lot_girisi=", ".join(giris_lotlari)[:100],
                    )
                )
            fis.genel_toplam = genel
            session.flush()
            return fis.id

    @staticmethod
    def _belge_satir_sayisi(session, urun_kodu: str) -> int:
        """Geçmiş belge satırlarını sayar; snapshot alanlarına dokunmaz."""
        from database.models.alis_faturasi import AlisFaturasiSatiri
        from database.models.alis_iade_faturasi import AlisIadeFaturasiSatiri
        from database.models.alis_irsaliyesi import AlisIrsaliyesiSatiri
        from database.models.alis_siparisi import AlisSiparisiSatiri
        from database.models.satis_faturasi import SatisFaturasiSatiri
        from database.models.satis_iade_faturasi import SatisIadeFaturasiSatiri
        from database.models.satis_irsaliyesi import SatisIrsaliyesiSatiri
        from database.models.satis_siparisi import SatisSiparisiSatiri

        kod = (urun_kodu or "").strip()
        if not kod:
            return 0
        tablolar = (
            SatisSiparisiSatiri,
            SatisIrsaliyesiSatiri,
            SatisFaturasiSatiri,
            SatisIadeFaturasiSatiri,
            AlisSiparisiSatiri,
            AlisIrsaliyesiSatiri,
            AlisFaturasiSatiri,
            AlisIadeFaturasiSatiri,
            DepoTransferFisiSatiri,
        )
        toplam = 0
        for model in tablolar:
            adet = session.scalar(
                select(func.count()).select_from(model).where(model.urun_kodu == kod)
            )
            toplam += int(adet or 0)
        return toplam

    @staticmethod
    def _hareket_miktar_ozeti(session, stok_id: int) -> dict:
        hareketler = list(
            session.scalars(select(StokHareketi).where(StokHareketi.stok_id == int(stok_id))).all()
        )
        toplam_giris = sum(
            (h.miktar for h in hareketler if h.hareket_turu in GIRIS_HAREKETLERI),
            Decimal("0"),
        )
        toplam_cikis = sum(
            (h.miktar for h in hareketler if h.hareket_turu in CIKIS_HAREKETLERI),
            Decimal("0"),
        )
        return {
            "adet": len(hareketler),
            "toplam_giris": toplam_giris,
            "toplam_cikis": toplam_cikis,
            "net": toplam_giris - toplam_cikis,
        }

    @staticmethod
    def _lot_kalan_ve_depolar(session, stok_id: int) -> tuple[Decimal, int, dict]:
        lotlar = list(
            session.scalars(select(StokLotu).where(StokLotu.stok_id == int(stok_id))).all()
        )
        depo_map: dict[int | None, Decimal] = {}
        toplam = Decimal("0")
        for lot in lotlar:
            miktar = lot.kalan_miktar or Decimal("0")
            toplam += miktar
            depo_map[lot.depo_id] = depo_map.get(lot.depo_id, Decimal("0")) + miktar
        return toplam, len({d for d in depo_map if d is not None or depo_map.get(d)}), depo_map

    @staticmethod
    def _stok_birlestir_dogrula(session, aktarilacak_id, aktarilan_id):
        if int(aktarilacak_id) == int(aktarilan_id):
            raise ValueError("Kaynak ve hedef stok aynı olamaz.")

        kaynak = session.scalar(
            select(StokKarti)
            .where(StokKarti.id == int(aktarilacak_id))
            .with_for_update()
        )
        hedef = session.scalar(
            select(StokKarti)
            .where(StokKarti.id == int(aktarilan_id))
            .with_for_update()
        )
        if not kaynak or not hedef:
            raise ValueError("Stok kartı bulunamadı.")
        if bool(getattr(kaynak, "is_deleted", False)) or getattr(
            kaynak, "birlestirildi_hedef_id", None
        ):
            raise ValueError(
                "Kaynak stok zaten birleştirilmiş veya silinmiş; işlem tekrarlanamaz."
            )
        if not kaynak.aktif:
            raise ValueError("Kaynak stok kartı pasif; birleştirilemez.")
        if bool(getattr(hedef, "is_deleted", False)):
            raise ValueError("Hedef stok silinmiş; birleştirilemez.")
        if not hedef.aktif:
            raise ValueError("Hedef stok kartı pasif; birleştirilemez.")
        # Aynı firma DB oturumunda çalışır; farklı firma stokları aynı session'da olamaz.
        return kaynak, hedef

    @staticmethod
    def _birlestir_birim_katsayisi(kaynak, hedef) -> Decimal:
        """1 kaynak temel birimi = kaç hedef temel birimi; dönüşüm tanımsızsa ``ValueError``."""
        k_birim = (kaynak.birim or "Adet").strip() or "Adet"
        h_birim = (hedef.birim or "Adet").strip() or "Adet"
        if birim_anahtari(k_birim) == birim_anahtari(h_birim):
            return Decimal("1")
        for b in hedef.birimler or []:
            if b.aktif is not False and birim_anahtari(b.birim_adi) == birim_anahtari(k_birim):
                c = StokService.birim_carpani_bul(hedef, k_birim, h_birim)
                if c is not None and c > 0:
                    return c
        for b in kaynak.birimler or []:
            if b.aktif is not False and birim_anahtari(b.birim_adi) == birim_anahtari(h_birim):
                c = StokService.birim_carpani_bul(kaynak, h_birim, k_birim)
                if c is not None and c > 0:
                    return Decimal("1") / c
        raise ValueError(
            f"Birimler farklı: kaynak {kaynak.stok_kodu} «{k_birim}», hedef {hedef.stok_kodu} «{h_birim}». "
            f"Lot ve hareket miktarları dönüştürülemeden birleştirme yapılamaz. Hedef kartta «{k_birim}» "
            f"birimini katsayısıyla tanımlayın ({BIRIM_TANIMLAMA_YOLU}) ve yeniden deneyin."
        )

    @staticmethod
    def stok_birlestir_onizleme(aktarilacak_id, aktarilan_id):
        """Birleştirme öncesi etki özeti (salt okunur)."""
        with get_session() as session:
            if int(aktarilacak_id) == int(aktarilan_id):
                raise ValueError("Kaynak ve hedef stok aynı olamaz.")
            kaynak = session.get(StokKarti, int(aktarilacak_id))
            hedef = session.get(StokKarti, int(aktarilan_id))
            if not kaynak or not hedef:
                raise ValueError("Stok kartı bulunamadı.")
            if bool(getattr(kaynak, "is_deleted", False)) or getattr(
                kaynak, "birlestirildi_hedef_id", None
            ):
                raise ValueError("Kaynak stok zaten birleştirilmiş veya silinmiş.")

            katsayi = StokService._birlestir_birim_katsayisi(kaynak, hedef)
            kaynak_h = StokService._hareket_miktar_ozeti(session, kaynak.id)
            hedef_h = StokService._hareket_miktar_ozeti(session, hedef.id)
            kaynak_lot, kaynak_depo_adet, kaynak_depo_map = StokService._lot_kalan_ve_depolar(
                session, kaynak.id
            )
            hedef_lot, _, hedef_depo_map = StokService._lot_kalan_ve_depolar(session, hedef.id)
            belge_adet = StokService._belge_satir_sayisi(session, kaynak.stok_kodu)
            beklenen_hedef = hedef_lot + kaynak_lot * katsayi
            etkilenen_depolar = set(kaynak_depo_map) | set(hedef_depo_map)

            return {
                "kaynak_id": int(kaynak.id),
                "kaynak_kod": kaynak.stok_kodu,
                "kaynak_ad": kaynak.stok_adi,
                "hedef_id": int(hedef.id),
                "hedef_kod": hedef.stok_kodu,
                "hedef_ad": hedef.stok_adi,
                "kaynak_toplam_giris": kaynak_h["toplam_giris"],
                "kaynak_toplam_cikis": kaynak_h["toplam_cikis"],
                "kaynak_net": kaynak_h["net"],
                "kaynak_lot_miktar": kaynak_lot,
                "hedef_mevcut": hedef_lot,
                "hedef_hareket_net": hedef_h["net"],
                "beklenen_hedef_miktar": beklenen_hedef,
                "kaynak_birim": kaynak.birim or "Adet",
                "hedef_birim": hedef.birim or "Adet",
                "birim_katsayisi": katsayi,
                "kaynak_mutabakat_farki": kaynak_h["net"] - kaynak_lot,
                "hedef_mutabakat_farki": hedef_h["net"] - hedef_lot,
                "hareket_adet": kaynak_h["adet"],
                "belge_satir_adet": belge_adet,
                "depo_adet": len([d for d in etkilenen_depolar if d is not None])
                or len(etkilenen_depolar),
                "kaynak_depo_bakiyeleri": {
                    str(k): v for k, v in kaynak_depo_map.items()
                },
                "hedef_depo_bakiyeleri": {
                    str(k): v for k, v in hedef_depo_map.items()
                },
            }

    @staticmethod
    def _paket_referanslarini_aktar(session, kaynak_id: int, hedef_id: int) -> int:
        """Paket bileşen / üretim stok_id bağlarını hedefe çeker."""
        adet = 0
        # Bileşen olarak kaynak → hedef
        for satir in list(
            session.scalars(
                select(StokPaketBilesen).where(StokPaketBilesen.bilesen_stok_id == kaynak_id)
            ).all()
        ):
            mevcut = session.scalar(
                select(StokPaketBilesen).where(
                    StokPaketBilesen.paket_stok_id == satir.paket_stok_id,
                    StokPaketBilesen.bilesen_stok_id == hedef_id,
                )
            )
            if mevcut is not None:
                mevcut.miktar = (mevcut.miktar or Decimal("0")) + (satir.miktar or Decimal("0"))
                session.delete(satir)
            else:
                satir.bilesen_stok_id = hedef_id
            adet += 1

        # Paket kartı olarak kaynak → hedef (bileşen satırlarını taşı / birleştir)
        for satir in list(
            session.scalars(
                select(StokPaketBilesen).where(StokPaketBilesen.paket_stok_id == kaynak_id)
            ).all()
        ):
            if satir.bilesen_stok_id == hedef_id:
                # Hedef kendi bileşeni olamaz
                session.delete(satir)
                adet += 1
                continue
            mevcut = session.scalar(
                select(StokPaketBilesen).where(
                    StokPaketBilesen.paket_stok_id == hedef_id,
                    StokPaketBilesen.bilesen_stok_id == satir.bilesen_stok_id,
                )
            )
            if mevcut is not None:
                mevcut.miktar = (mevcut.miktar or Decimal("0")) + (satir.miktar or Decimal("0"))
                session.delete(satir)
            else:
                satir.paket_stok_id = hedef_id
            adet += 1

        for uretim in list(
            session.scalars(
                select(StokPaketUretim).where(StokPaketUretim.paket_stok_id == kaynak_id)
            ).all()
        ):
            uretim.paket_stok_id = hedef_id
            adet += 1
        return adet

    @staticmethod
    def _hizli_satis_referanslarini_aktar(session, kaynak_id: int, hedef_id: int) -> int:
        """Hızlı satış pin ve bekleyen sepet satırlarında stok_id günceller (snapshot korunur)."""
        from database.models.hizli_satis import HizliSatisBekleyenSatiri, HizliSatisHizliUrun

        adet = 0
        for pin in list(
            session.scalars(
                select(HizliSatisHizliUrun).where(HizliSatisHizliUrun.stok_id == kaynak_id)
            ).all()
        ):
            mevcut = session.scalar(
                select(HizliSatisHizliUrun).where(
                    HizliSatisHizliUrun.stok_id == hedef_id,
                    HizliSatisHizliUrun.hizli_satis_grubu_id == pin.hizli_satis_grubu_id,
                )
            )
            if mevcut is not None:
                session.delete(pin)
            else:
                pin.stok_id = hedef_id
            adet += 1

        for satir in list(
            session.scalars(
                select(HizliSatisBekleyenSatiri).where(
                    HizliSatisBekleyenSatiri.stok_id == kaynak_id
                )
            ).all()
        ):
            # stok_kodu / stok_adi / birim snapshot korunur
            satir.stok_id = hedef_id
            adet += 1
        return adet

    @staticmethod
    def stok_birlestir(aktarilacak_id, aktarilan_id, gerekce: str | None = None):
        """
        Kaynak stok kartını hedef karta birleştirir.

        Hareket ve FIFO lot bağlantıları hedef stock_id'ye taşınır; geçmiş belge
        satırlarındaki ürün adı/kod/birim snapshot'ları korunur. Kaynak kart
        hard-delete edilmez (delete-orphan lot kaybını önlemek için); pasife
        alınır ve birlestirildi_hedef_id saklanır.
        """
        yazma_zorunlu("stok_duzenleme")
        gerekce_metin = (gerekce or "").strip() or "Stok birleştirme"

        with get_session() as session:
            from sqlalchemy.orm.attributes import set_committed_value

            kaynak, hedef = StokService._stok_birlestir_dogrula(
                session, aktarilacak_id, aktarilan_id
            )
            # İlişkileri kilitleme sonrası yükle
            kaynak = StokService._stok_yukle(session, stok_id=kaynak.id)
            hedef = StokService._stok_yukle(session, stok_id=hedef.id)

            eski_kod = kaynak.stok_kodu
            eski_ad = kaynak.stok_adi
            yeni_kod = hedef.stok_kodu
            yeni_ad = hedef.stok_adi
            yeni_birim = hedef.birim or "Adet"
            kaynak_id = int(kaynak.id)
            hedef_id = int(hedef.id)

            kaynak_h_once = StokService._hareket_miktar_ozeti(session, kaynak_id)
            hedef_h_once = StokService._hareket_miktar_ozeti(session, hedef_id)
            kaynak_lot_once, _, kaynak_depo_once = StokService._lot_kalan_ve_depolar(
                session, kaynak_id
            )
            hedef_lot_once, _, hedef_depo_once = StokService._lot_kalan_ve_depolar(
                session, hedef_id
            )
            belge_adet = StokService._belge_satir_sayisi(session, eski_kod)
            katsayi = StokService._birlestir_birim_katsayisi(kaynak, hedef)
            beklenen_hedef = hedef_lot_once + kaynak_lot_once * katsayi
            beklenen_fark = (hedef_h_once["net"] - hedef_lot_once) + (
                kaynak_h_once["net"] - kaynak_lot_once
            ) * katsayi

            # --- Lot / FIFO katmanları ---
            # Her kaynak lot kendi kimliği (id), giriş tarihi, deposu, maliyeti ve hareket
            # bağlarıyla (stok_hareketleri.lot_id) taşınır; hedefte aynı depo + lot_no varsa
            # maliyet ortalanmaz, lot_no ayrıştırılır — FIFO sırası ve katman maliyeti korunur.
            dolu_anahtarlar = {(lot.depo_id, lot.lot_no) for lot in list(hedef.lotlar)}
            lot_tasinan = 0
            lot_yeniden_adlanan = 0
            for lot in list(
                session.scalars(
                    select(StokLotu)
                    .where(StokLotu.stok_id == kaynak_id)
                    .order_by(StokLotu.giris_tarihi, StokLotu.id)
                ).all()
            ):
                if (lot.depo_id, lot.lot_no) in dolu_anahtarlar:
                    taban = f"{lot.lot_no}-B{kaynak_id}"
                    yeni_no, sira = taban, 1
                    while (lot.depo_id, yeni_no) in dolu_anahtarlar:
                        sira += 1
                        yeni_no = f"{taban}-{sira}"
                    lot.lot_no = yeni_no
                    lot_yeniden_adlanan += 1
                if katsayi != 1:
                    lot.kalan_miktar = (lot.kalan_miktar or Decimal("0")) * katsayi
                    lot.birim_maliyet = (lot.birim_maliyet or Decimal("0")) / katsayi
                lot.stok_id = hedef_id
                dolu_anahtarlar.add((lot.depo_id, lot.lot_no))
                lot_tasinan += 1

            # --- Stok hareketleri ---
            hareket_adet = 0
            aktarilan_giris = Decimal("0")
            aktarilan_cikis = Decimal("0")
            for hareket in list(
                session.scalars(
                    select(StokHareketi).where(StokHareketi.stok_id == kaynak_id)
                ).all()
            ):
                if katsayi != 1:
                    hareket.miktar = (hareket.miktar or Decimal("0")) * katsayi
                    hareket.birim_maliyet = (hareket.birim_maliyet or Decimal("0")) / katsayi
                if hareket.hareket_turu in GIRIS_HAREKETLERI:
                    aktarilan_giris += hareket.miktar or Decimal("0")
                elif hareket.hareket_turu in CIKIS_HAREKETLERI:
                    aktarilan_cikis += hareket.miktar or Decimal("0")
                hareket.stok_id = hedef_id
                hareket_adet += 1

            # --- Kart yan tabloları ---
            hedef_fiyat_adlari = {f.fiyat_adi for f in hedef.fiyatlar}
            for fiyat in list(
                session.scalars(select(StokFiyati).where(StokFiyati.stok_id == kaynak_id)).all()
            ):
                if fiyat.fiyat_adi in hedef_fiyat_adlari:
                    session.delete(fiyat)
                else:
                    fiyat.stok_id = hedef_id
                    hedef_fiyat_adlari.add(fiyat.fiyat_adi)

            hedef_birimler = {birim_anahtari(b.birim_adi) for b in hedef.birimler}
            hedef_birimler.add(birim_anahtari(hedef.birim or "Adet"))
            for birim in list(
                session.scalars(select(StokBirim).where(StokBirim.stok_id == kaynak_id)).all()
            ):
                if birim_anahtari(birim.birim_adi) in hedef_birimler:
                    session.delete(birim)
                else:
                    if katsayi != 1:
                        birim.carpan = (birim.carpan or Decimal("1")) * katsayi
                        birim.referans_birim = hedef.birim or "Adet"
                        birim.referans_carpan = birim.carpan
                    birim.stok_id = hedef_id
                    hedef_birimler.add(birim_anahtari(birim.birim_adi))

            hedef_barkodlar = {(b.barkod or "").strip() for b in hedef.barkodlar}
            if (hedef.barkod or "").strip():
                hedef_barkodlar.add(hedef.barkod.strip())
            for barkod in list(
                session.scalars(select(StokBarkod).where(StokBarkod.stok_id == kaynak_id)).all()
            ):
                kod = (barkod.barkod or "").strip()
                if not kod or kod in hedef_barkodlar:
                    session.delete(barkod)
                else:
                    barkod.stok_id = hedef_id
                    hedef_barkodlar.add(kod)
            kaynak_barkod = (kaynak.barkod or "").strip()
            if (
                kaynak_barkod
                and kaynak_barkod not in hedef_barkodlar
                and not (hedef.barkod or "").strip()
            ):
                hedef.barkod = kaynak_barkod
                hedef_barkodlar.add(kaynak_barkod)
            kaynak.barkod = None

            for resim in list(
                session.scalars(select(StokResmi).where(StokResmi.stok_id == kaynak_id)).all()
            ):
                resim.stok_id = hedef_id
            for gecmis in list(
                session.scalars(
                    select(StokFiyatGecmisi).where(StokFiyatGecmisi.stok_id == kaynak_id)
                ).all()
            ):
                gecmis.stok_id = hedef_id

            paket_adet = StokService._paket_referanslarini_aktar(session, kaynak_id, hedef_id)
            hizli_adet = StokService._hizli_satis_referanslarini_aktar(
                session, kaynak_id, hedef_id
            )

            session.flush()
            # İlişki koleksiyonlarını boşalt — hard-delete olmasa da orphan riskini kes
            set_committed_value(kaynak, "lotlar", [])
            set_committed_value(kaynak, "fiyatlar", [])
            set_committed_value(kaynak, "birimler", [])
            set_committed_value(kaynak, "barkodlar", [])
            set_committed_value(kaynak, "resimler", [])
            set_committed_value(kaynak, "fiyat_gecmisi", [])

            kalan_hareket = session.scalar(
                select(func.count())
                .select_from(StokHareketi)
                .where(StokHareketi.stok_id == kaynak_id)
            )
            kalan_lot = session.scalar(
                select(func.count()).select_from(StokLotu).where(StokLotu.stok_id == kaynak_id)
            )
            if kalan_hareket or kalan_lot:
                raise ValueError(
                    f"Kaynak stok boşaltılamadı (hareket={kalan_hareket}, lot={kalan_lot})."
                )

            hedef_lot_sonra, _, hedef_depo_sonra = StokService._lot_kalan_ve_depolar(
                session, hedef_id
            )
            hedef_h_sonra = StokService._hareket_miktar_ozeti(session, hedef_id)

            if abs(hedef_lot_sonra - beklenen_hedef) > Decimal("0.0001"):
                raise ValueError(
                    "Hedef stok bakiyesi doğrulanamadı: "
                    f"beklenen={beklenen_hedef}, hesaplanan={hedef_lot_sonra}."
                )
            fark_sonra = hedef_h_sonra["net"] - hedef_lot_sonra
            if abs(fark_sonra - beklenen_fark) > Decimal("0.0001"):
                raise ValueError(
                    "Birleştirme hareket bakiyesi ile lot toplamı arasındaki mutabakatı bozdu: "
                    f"hareket={hedef_h_sonra['net']}, lot={hedef_lot_sonra}, "
                    f"beklenen fark={beklenen_fark}. İşlem geri alındı."
                )

            # Soft-delete: geçmiş belgeler için kart kalır, aramalarda görünmez
            now = datetime.now()
            kaynak.aktif = False
            kaynak.is_deleted = True
            kaynak.deleted_at = now
            kaynak.birlestirildi_hedef_id = hedef_id
            session.flush()

            depo_rapor = []
            tum_depolar = set(hedef_depo_once) | set(kaynak_depo_once) | set(hedef_depo_sonra)
            for depo_id in sorted(tum_depolar, key=lambda x: (x is None, x or 0)):
                depo_rapor.append(
                    {
                        "depo_id": depo_id,
                        "onceki": hedef_depo_once.get(depo_id, Decimal("0")),
                        "kaynak": kaynak_depo_once.get(depo_id, Decimal("0")),
                        "sonra": hedef_depo_sonra.get(depo_id, Decimal("0")),
                    }
                )

            kaynak_snap = {
                "entity": {
                    "id": kaynak_id,
                    "stok_kodu": eski_kod,
                    "stok_adi": eski_ad,
                    "birlestirildi_hedef_id": hedef_id,
                },
                "related": [
                    {"type": "hedef_stok_id", "id": hedef_id, "kod": yeni_kod, "ad": yeni_ad},
                    {"type": "belge_satir_snapshot_korundu", "count": belge_adet},
                    {"type": "hareket", "count": hareket_adet},
                    {"type": "lot_tasinan", "count": lot_tasinan},
                    {"type": "lot_no_ayristirilan", "count": lot_yeniden_adlanan},
                    {"type": "birim_katsayisi", "value": str(katsayi)},
                    {
                        "type": "miktar",
                        "kaynak_once": str(kaynak_lot_once),
                        "hedef_once": str(hedef_lot_once),
                        "hedef_sonra": str(hedef_lot_sonra),
                    },
                    {"type": "gerekce", "value": gerekce_metin},
                ],
                "audit": {
                    "kaynak_stock_id": kaynak_id,
                    "kaynak_kod": eski_kod,
                    "kaynak_ad": eski_ad,
                    "hedef_stock_id": hedef_id,
                    "hedef_kod": yeni_kod,
                    "hedef_ad": yeni_ad,
                    "kaynak_miktar_once": str(kaynak_lot_once),
                    "hedef_miktar_once": str(hedef_lot_once),
                    "hedef_miktar_sonra": str(hedef_lot_sonra),
                    "aktarilan_hareket": hareket_adet,
                    "gerekce": gerekce_metin,
                    "tarih": now.isoformat(sep=" ", timespec="seconds"),
                },
            }
            sonuc = {
                "eski_kod": eski_kod,
                "eski_ad": eski_ad,
                "yeni_kod": yeni_kod,
                "yeni_ad": yeni_ad,
                "yeni_birim": yeni_birim,
                "kaynak_id": kaynak_id,
                "hedef_id": hedef_id,
                "belge_satir": belge_adet,
                "hareket": hareket_adet,
                "lot": lot_tasinan,
                "lot_tasinan": lot_tasinan,
                "lot_birlesen": 0,
                "lot_no_ayristirilan": lot_yeniden_adlanan,
                "birim_katsayisi": katsayi,
                "mutabakat_farki_sonra": fark_sonra,
                "paket_ref": paket_adet,
                "hizli_satis_ref": hizli_adet,
                "aktarilan_giris": aktarilan_giris,
                "aktarilan_cikis": aktarilan_cikis,
                "kaynak_miktar_once": kaynak_lot_once,
                "hedef_miktar_once": hedef_lot_once,
                "hedef_miktar_sonra": hedef_lot_sonra,
                "hedef_hareket_net_sonra": hedef_h_sonra["net"],
                "kaynak_hareket_giris": kaynak_h_once["toplam_giris"],
                "kaynak_hareket_cikis": kaynak_h_once["toplam_cikis"],
                "hedef_hareket_net_once": hedef_h_once["net"],
                "depo_bakiyeleri": depo_rapor,
                "kaynak_durum": "pasif_soft_delete",
                "gerekce": gerekce_metin,
            }

        from database.deleted_record_service import (
            ENTITY_STOK_BIRLESTIR,
            safe_log_cancel_snapshot,
        )

        safe_log_cancel_snapshot(
            ENTITY_STOK_BIRLESTIR,
            kaynak_id,
            note=(
                f"Stok birleştirme: {eski_kod} → {yeni_kod} | "
                f"miktar {sonuc['hedef_miktar_once']} → {sonuc['hedef_miktar_sonra']} | "
                f"{gerekce_metin}"
            ),
            snapshot=kaynak_snap,
            record_code=eski_kod,
            record_title=f"Stok birleştirildi → {yeni_kod}",
            module="stok",
            reason="Stok birleştirme",
            amount=sonuc["hedef_miktar_sonra"],
        )
        return sonuc

    # --- Stok paket tanımlama / üretim ---

    @staticmethod
    def paket_uretim_fis_no():
        onek = "PKT"
        with get_session() as session:
            son = session.scalar(
                select(StokPaketUretim.fis_no)
                .where(StokPaketUretim.fis_no.like(f"{onek}%"))
                .order_by(StokPaketUretim.fis_no.desc())
            )
        if not son:
            return f"{onek}000001"
        try:
            sira = int(str(son)[len(onek):]) + 1
        except ValueError:
            sira = 1
        return f"{onek}{sira:06d}"

    @staticmethod
    def paket_tanimlari():
        """Tanımlı paket stokları (kart_turu=Paket ve bileşeni olanlar)."""
        with get_session() as session:
            paket_idler = set(session.scalars(select(StokPaketBilesen.paket_stok_id).distinct()).all())
            if not paket_idler:
                return []
            stoklar = list(
                session.scalars(
                    select(StokKarti)
                    .where(StokKarti.id.in_(paket_idler), StokKarti.aktif.is_(True))
                    .options(selectinload(StokKarti.lotlar))
                    .order_by(StokKarti.stok_adi)
                ).all()
            )
            sonuc = []
            for stok in stoklar:
                bilesenler = StokService._paket_bilesenleri_session(session, stok.id)
                mevcut = sum((lot.kalan_miktar for lot in stok.lotlar), Decimal("0"))
                sonuc.append({"stok": stok, "bilesenler": bilesenler, "mevcut": mevcut})
            return sonuc

    @staticmethod
    def _paket_bilesenleri_session(session, paket_stok_id):
        satirlar = list(
            session.scalars(
                select(StokPaketBilesen)
                .where(StokPaketBilesen.paket_stok_id == int(paket_stok_id))
                .options(selectinload(StokPaketBilesen.bilesen_stok))
                .order_by(StokPaketBilesen.id)
            ).all()
        )
        return [
            {
                "id": s.id,
                "bilesen_stok_id": s.bilesen_stok_id,
                "urun_kodu": s.bilesen_stok.stok_kodu,
                "urun_adi": s.bilesen_stok.stok_adi,
                "birim": s.bilesen_stok.birim,
                "miktar": s.miktar,
            }
            for s in satirlar
        ]

    @staticmethod
    def paket_bilesenleri(paket_stok_id):
        with get_session() as session:
            return StokService._paket_bilesenleri_session(session, paket_stok_id)

    @staticmethod
    def paket_tanim_kaydet(paket_stok_id, bilesenler):
        yazma_zorunlu("stok_duzenleme")
        """
        bilesenler: [{"urun_kodu": "...", "miktar": 5}, ...] — 1 paket için miktarlar.
        Paket kartının türü 'Paket' yapılır.
        """
        if not bilesenler:
            raise ValueError("Pakete en az bir ürün ekleyin.")
        with get_session() as session:
            paket = session.get(StokKarti, int(paket_stok_id))
            if not paket:
                raise ValueError("Paket stok kartı bulunamadı.")
            paket.kart_turu = "Paket"

            # Eski tanımı temizle
            for eski in list(
                session.scalars(
                    select(StokPaketBilesen).where(StokPaketBilesen.paket_stok_id == paket.id)
                ).all()
            ):
                session.delete(eski)
            session.flush()

            gorulen = set()
            for veri in bilesenler:
                kod = (veri.get("urun_kodu") or "").strip()
                miktar = decimal(veri.get("miktar", 0), "Bileşen miktarı", Decimal("0.0001"))
                bilesen = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == kod))
                if not bilesen:
                    raise ValueError(f"Bileşen stok bulunamadı: {kod}")
                if bilesen.id == paket.id:
                    raise ValueError("Paket kendi içine eklenemez.")
                if bilesen.id in gorulen:
                    raise ValueError(f"{kod} pakete birden fazla eklenemez.")
                if (bilesen.kart_turu or "").strip().casefold() == "paket":
                    raise ValueError(f"{kod} zaten bir paket kartı; iç içe paket tanımlamayın.")
                gorulen.add(bilesen.id)
                session.add(
                    StokPaketBilesen(
                        paket_stok_id=paket.id,
                        bilesen_stok_id=bilesen.id,
                        miktar=miktar,
                    )
                )
            session.flush()
            return paket.id

    @staticmethod
    def paket_tanim_sil(paket_stok_id):
        yazma_zorunlu("stok_duzenleme", "silme")
        with get_session() as session:
            for eski in list(
                session.scalars(
                    select(StokPaketBilesen).where(StokPaketBilesen.paket_stok_id == int(paket_stok_id))
                ).all()
            ):
                session.delete(eski)

    @staticmethod
    def _paket_bilesen_cikisi(session, belge_no, tarih, stok_kodu, depo_adi, miktar):
        """Bileşeni depodan düşer; gerçek FIFO maliyetini döner."""
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
        depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
        if not stok:
            raise ValueError(f"{stok_kodu} kodlu ürünün stok kartı yok.")
        if not depo:
            raise ValueError(f"{depo_adi} deposu bulunamadı.")
        miktar = decimal(miktar, "Çıkış miktarı", Decimal("0.0001"))
        lotlar = list(
            session.scalars(
                select(StokLotu)
                .where(
                    StokLotu.stok_id == stok.id,
                    StokLotu.depo_id == depo.id,
                    StokLotu.kalan_miktar > 0,
                )
                .order_by(StokLotu.giris_tarihi, StokLotu.id)
            ).all()
        )
        mevcut = sum((lot.kalan_miktar for lot in lotlar), Decimal("0"))
        if mevcut < miktar:
            raise ValueError(
                f"{stok.stok_adi} ({stok.stok_kodu}) için {depo.ad} yetersiz. "
                f"Mevcut: {mevcut}, gereken: {miktar}"
            )
        kalan, maliyet = miktar, Decimal("0")
        for lot in lotlar:
            if kalan <= 0:
                break
            cikan = min(kalan, lot.kalan_miktar)
            lot.kalan_miktar -= cikan
            kalan -= cikan
            maliyet += cikan * lot.birim_maliyet
            session.add(
                StokHareketi(
                    tarih=tarih,
                    hareket_turu="PAKET ÇIKIŞ",
                    belge_no=belge_no,
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_id=lot.id,
                    miktar=cikan,
                    birim_maliyet=lot.birim_maliyet,
                )
            )
        return maliyet

    @staticmethod
    def paket_olustur(paket_stok_id, depo_adi, paket_adedi, tarih=None, aciklama=""):
        yazma_zorunlu("stok_duzenleme")
        """
        N adet paket üretir:
        - Her bileşenden (miktar × N) düşülür (maliyetleriyle)
        - Paket stoğa N adet girer; birim maliyet = toplam bileşen maliyeti / N
        """
        tarih = tarih or date.today()
        adet = decimal(paket_adedi, "Paket adedi", Decimal("0.0001"))
        depo_adi = (depo_adi or "").strip()
        if not depo_adi:
            raise ValueError("Depo seçilmelidir.")

        with get_session() as session:
            paket = session.get(StokKarti, int(paket_stok_id))
            if not paket:
                raise ValueError("Paket stok kartı bulunamadı.")
            paket.kart_turu = "Paket"
            bilesenler = list(
                session.scalars(
                    select(StokPaketBilesen)
                    .where(StokPaketBilesen.paket_stok_id == paket.id)
                    .options(selectinload(StokPaketBilesen.bilesen_stok))
                ).all()
            )
            if not bilesenler:
                raise ValueError("Önce paket içeriğini tanımlayın.")

            # Fiş no (aynı oturumda)
            son = session.scalar(
                select(StokPaketUretim.fis_no)
                .where(StokPaketUretim.fis_no.like("PKT%"))
                .order_by(StokPaketUretim.fis_no.desc())
            )
            if not son:
                fis_no = "PKT000001"
            else:
                try:
                    fis_no = f"PKT{int(str(son)[3:]) + 1:06d}"
                except ValueError:
                    fis_no = "PKT000001"
            while session.scalar(select(StokPaketUretim).where(StokPaketUretim.fis_no == fis_no)):
                try:
                    fis_no = f"PKT{int(fis_no[3:]) + 1:06d}"
                except ValueError:
                    fis_no = "PKT000001"
                    break

            toplam_maliyet = Decimal("0")
            bilesen_ozet = []
            for b in bilesenler:
                gereken = b.miktar * adet
                maliyet = StokService._paket_bilesen_cikisi(
                    session, fis_no, tarih, b.bilesen_stok.stok_kodu, depo_adi, gereken
                )
                toplam_maliyet += maliyet
                bilesen_ozet.append(
                    {
                        "urun_kodu": b.bilesen_stok.stok_kodu,
                        "urun_adi": b.bilesen_stok.stok_adi,
                        "miktar": gereken,
                        "maliyet": maliyet,
                    }
                )

            birim_maliyet = (toplam_maliyet / adet) if adet else Decimal("0")
            depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
            if not depo:
                raise ValueError(f"{depo_adi} deposu bulunamadı.")

            temel = StokService.otomatik_lot_no("PAKET", tarih)
            lot_adi, sira = temel, 1
            while session.scalar(
                select(StokLotu).where(
                    StokLotu.stok_id == paket.id,
                    StokLotu.depo_id == depo.id,
                    StokLotu.lot_no == lot_adi,
                )
            ):
                sira += 1
                lot_adi = f"{temel}-{sira}"

            lot = StokLotu(
                stok_id=paket.id,
                depo_id=depo.id,
                lot_no=lot_adi,
                tedarikci="PAKET ÜRETİM",
                giris_tarihi=tarih,
                kalan_miktar=adet,
                birim_maliyet=birim_maliyet,
            )
            session.add(lot)
            session.flush()
            session.add(
                StokHareketi(
                    tarih=tarih,
                    hareket_turu="PAKET GİRİŞ",
                    belge_no=fis_no,
                    stok_id=paket.id,
                    depo_id=depo.id,
                    lot_id=lot.id,
                    miktar=adet,
                    birim_maliyet=birim_maliyet,
                )
            )
            # Kar/zarar (SON ALIŞ vb.) için paket kart maliyeti = bileşen toplamı / adet
            StokService.alis_fiyatini_guncelle(session, paket.stok_kodu, birim_maliyet)

            uretim = StokPaketUretim(
                fis_no=fis_no,
                uretim_tarihi=tarih,
                paket_stok_id=paket.id,
                depo=depo_adi,
                paket_adedi=adet,
                birim_maliyet=birim_maliyet,
                toplam_maliyet=toplam_maliyet,
                aciklama=(aciklama or "").strip() or None,
            )
            session.add(uretim)
            session.flush()
            return {
                "fis_no": fis_no,
                "paket_kodu": paket.stok_kodu,
                "paket_adi": paket.stok_adi,
                "depo": depo_adi,
                "adet": adet,
                "birim_maliyet": birim_maliyet,
                "toplam_maliyet": toplam_maliyet,
                "lot_no": lot_adi,
                "bilesenler": bilesen_ozet,
            }

    @staticmethod
    def paket_uretimleri(limit=100):
        with get_session() as session:
            return list(
                session.scalars(
                    select(StokPaketUretim)
                    .options(selectinload(StokPaketUretim.paket_stok))
                    .order_by(StokPaketUretim.uretim_tarihi.desc(), StokPaketUretim.id.desc())
                    .limit(limit)
                ).all()
            )

    # --- Toplu fiyat değişikliği ---

    @staticmethod
    def fiyat_yuvarla(tutar) -> Decimal:
        """
        ≥ 1 TL: kuruş yok, yukarı (ceiling) tam TL.
        < 1 TL: 3 ondalık (0,001).
        """
        from decimal import ROUND_CEILING, ROUND_HALF_UP

        t = decimal(tutar, "Fiyat", Decimal("0"))
        if t >= 1:
            return t.to_integral_value(rounding=ROUND_CEILING)
        if t <= 0:
            return Decimal("0.000")
        return t.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)

    @staticmethod
    def toplu_fiyat_stoklari_filtrele(
        rapor_grubu="",
        ad_baslangic="",
        ad_bitis="",
        stok_filtre="",
        *,
        ad_icerir: str = "",
        marka: str = "",
        aktiflik: str = "aktif",
        fatura_gelis_bas=None,
        fatura_gelis_bit=None,
        tarih_esasi: str = "gelis_tarihi",
        return_uyari: bool = False,
    ):
        """
        Rapor grubu / stok adı / kod / fatura tarih filtresi; filtreler AND.
        tarih_esasi: gelis_tarihi | fatura_tarihi — seçilen alana göre filtre (DB'ye tarih yazılmaz).
        Tarih aralığı varken stoklar fatura satır kodlarından yüklenir (500 kart limiti yok).
        return_uyari=True → (stoklar, uyari_dict)
        """
        rapor = (rapor_grubu or "").strip()
        if rapor in ("", "(Tümü)"):
            rapor = ""
        ad_bas = (ad_baslangic or "").strip()
        if ad_bas in ("", "(Tümü)"):
            ad_bas = ""
        ad_bit = (ad_bitis or "").strip()
        if ad_bit in ("", "(Tümü)"):
            ad_bit = ""
        ara = (stok_filtre or "").strip()
        ad_ic = (ad_icerir or "").strip()
        marka_f = (marka or "").strip()
        if marka_f in ("", "(Tümü)"):
            marka_f = ""
        aktiflik = (aktiflik or "aktif").strip().casefold()
        esasi = StokService._tarih_esasi_normalize(tarih_esasi)

        tarih_filtre = fatura_gelis_bas is not None or fatura_gelis_bit is not None
        uyari = {
            "tarih_esasi": esasi,
            "gelis_dolu_fatura": 0,
            "gelis_bos_fatura_ornek": [],
            "gelis_bos_fatura_adet": 0,
            "fatura_tarihi_ref_stok": 0,
            "eslesen_fatura": 0,
            "eslesen_stok": 0,
        }
        fatura_kodlari: set[str] | None = None
        if tarih_filtre:
            fatura_kodlari, uyari = StokService._alis_fatura_filtre_kodlari_ve_uyari(
                fatura_gelis_bas, fatura_gelis_bit, tarih_esasi=esasi
            )

        with get_session() as session:
            q = select(StokKarti).where(
                or_(StokKarti.is_deleted.is_(False), StokKarti.is_deleted.is_(None))
            )
            if aktiflik == "pasif":
                q = q.where(StokKarti.aktif.is_(False))
            elif aktiflik not in ("tümü", "tumu", "hepsi"):
                q = q.where(StokKarti.aktif.is_(True))

            if fatura_kodlari is not None:
                if not fatura_kodlari:
                    return ([], uyari) if return_uyari else []
                q = q.where(StokKarti.stok_kodu.in_(sorted(fatura_kodlari)))
            elif ara:
                from database.search_service import _blok_sql_kosullari_stok, tokenize_query

                q = q.where(*(_blok_sql_kosullari_stok(b) for b in (tokenize_query(ara) or [ara])))
            if ad_ic:
                q = q.where(StokKarti.stok_adi.ilike(f"%{ad_ic}%"))
            if marka_f:
                q = q.where(StokKarti.marka.ilike(marka_f))
            if rapor:
                q = q.where(StokKarti.rapor_grubu.ilike(rapor))
            # Tüm stoklar: makul üst sınır (tarih/kod filtresi yoksa)
            if fatura_kodlari is None and not ara and not ad_ic:
                q = q.limit(5000)
            q = q.options(selectinload(StokKarti.fiyatlar)).order_by(StokKarti.stok_adi, StokKarti.id)
            stoklar = list(session.scalars(q).unique().all())

        sonuc = []
        for stok in stoklar:
            ad = (stok.stok_adi or "").strip()
            ad_cmp = ad.casefold()
            if ad_bas and ad_cmp < ad_bas.casefold():
                continue
            if ad_bit and ad_cmp > ad_bit.casefold():
                continue
            # rapor/marka/ad_ic SQL'de; AND tutarlılığı için tekrar
            if rapor and (stok.rapor_grubu or "").strip().upper() != rapor.upper():
                continue
            if ad_ic and ad_ic.casefold() not in ad_cmp:
                continue
            if marka_f and (stok.marka or "").strip().casefold() != marka_f.casefold():
                continue
            if fatura_kodlari is not None:
                kod = (stok.stok_kodu or "").strip()
                if kod not in fatura_kodlari:
                    continue
            sonuc.append(stok)
        sonuc.sort(key=lambda s: ((s.stok_adi or "").casefold(), s.stok_kodu or ""))
        return (sonuc, uyari) if return_uyari else sonuc

    @staticmethod
    def _tarih_esasi_normalize(esasi: str | None) -> str:
        e = (esasi or "gelis_tarihi").strip().casefold()
        if e in ("fatura_tarihi", "fatura", "fatura tarihi"):
            return "fatura_tarihi"
        return "gelis_tarihi"

    @staticmethod
    def _alis_fatura_filtre_kodlari_ve_uyari(
        bas, bit, *, tarih_esasi: str = "gelis_tarihi"
    ) -> tuple[set[str], dict]:
        """
        Seçilen tarih esasına göre aralıktaki alış faturalarının stok kodları.
        gelis_tarihi esasında: yalnız gelis dolu faturalar filtreye girer; gelis boş
        ama fatura_tarihi aralıkta olanlar uyarıya yazılır (DB'ye tarih yazılmaz).
        """
        from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri

        bas_d = bas if isinstance(bas, date) else None
        bit_d = bit if isinstance(bit, date) else None
        esasi = StokService._tarih_esasi_normalize(tarih_esasi)
        uyari = {
            "tarih_esasi": esasi,
            "gelis_dolu_fatura": 0,
            "gelis_bos_fatura_ornek": [],
            "gelis_bos_fatura_adet": 0,
            "fatura_tarihi_ref_stok": 0,
            "eslesen_fatura": 0,
            "eslesen_stok": 0,
        }
        with get_session() as session:
            tarih_kolon = (
                AlisFaturasi.gelis_tarihi
                if esasi == "gelis_tarihi"
                else AlisFaturasi.fatura_tarihi
            )
            q = (
                select(AlisFaturasiSatiri.urun_kodu, AlisFaturasi.id, AlisFaturasi.fatura_no)
                .join(AlisFaturasi, AlisFaturasi.id == AlisFaturasiSatiri.fatura_id)
                .where(
                    tarih_kolon.is_not(None),
                    ~AlisFaturasi.durum.in_(("İPTAL", "IPTAL", "TASLAK")),
                    AlisFaturasiSatiri.hizmet_satiri.is_(False),
                )
            )
            if bas_d is not None:
                q = q.where(tarih_kolon >= bas_d)
            if bit_d is not None:
                q = q.where(tarih_kolon <= bit_d)
            kodlar: set[str] = set()
            fid_eslesen: set[int] = set()
            for kod, fid, _fno in session.execute(q).all():
                k = (kod or "").strip()
                if k:
                    kodlar.add(k)
                if fid is not None:
                    fid_eslesen.add(int(fid))
            uyari["eslesen_fatura"] = len(fid_eslesen)
            uyari["eslesen_stok"] = len(kodlar)
            if esasi == "gelis_tarihi":
                uyari["gelis_dolu_fatura"] = len(fid_eslesen)
                # Aynı aralıkta fatura_tarihi olan ama gelis boş → uyarı
                q2 = (
                    select(
                        AlisFaturasi.id,
                        AlisFaturasi.fatura_no,
                        AlisFaturasi.fatura_tarihi,
                        AlisFaturasiSatiri.urun_kodu,
                    )
                    .join(AlisFaturasiSatiri, AlisFaturasiSatiri.fatura_id == AlisFaturasi.id)
                    .where(
                        AlisFaturasi.gelis_tarihi.is_(None),
                        ~AlisFaturasi.durum.in_(("İPTAL", "IPTAL", "TASLAK")),
                        AlisFaturasiSatiri.hizmet_satiri.is_(False),
                    )
                )
                if bas_d is not None:
                    q2 = q2.where(AlisFaturasi.fatura_tarihi >= bas_d)
                if bit_d is not None:
                    q2 = q2.where(AlisFaturasi.fatura_tarihi <= bit_d)
                bos_fid: set[int] = set()
                ref_stok: set[str] = set()
                ornek: list[str] = []
                for fid, fno, ft, kod in session.execute(q2).all():
                    k = (kod or "").strip()
                    if k:
                        ref_stok.add(k)
                    if fid is None:
                        continue
                    fid_i = int(fid)
                    if fid_i in bos_fid:
                        continue
                    bos_fid.add(fid_i)
                    if len(ornek) < 8:
                        ornek.append(
                            f"{fno} (fatura tar. {ft.strftime('%d.%m.%Y') if ft else '—'})"
                        )
                uyari["gelis_bos_fatura_adet"] = len(bos_fid)
                uyari["gelis_bos_fatura_ornek"] = ornek
                uyari["fatura_tarihi_ref_stok"] = len(ref_stok)
        return kodlar, uyari

    @staticmethod
    def _alis_fatura_stok_kodlari(bas, bit, *, tarih_esasi: str = "gelis_tarihi") -> set[str]:
        kodlar, _ = StokService._alis_fatura_filtre_kodlari_ve_uyari(
            bas, bit, tarih_esasi=tarih_esasi
        )
        return kodlar

    @staticmethod
    def _alis_fatura_stok_meta(
        bas=None,
        bit=None,
        *,
        stok_kodlari: list[str] | None = None,
        tarih_esasi: str = "gelis_tarihi",
    ) -> dict[str, dict]:
        """
        stok_kodu → fatura_adet, son_gelis, son_net_alis (KDV hariç), fatura_no, ...
        Tarih aralığı varsa seçilen esasa göre faturalar.
        gelis_tarihi esasında: gelis boş faturaların neti, tarih filtresi yokken
        fiyata dahil edilebilir; son_gelis alanına fatura_tarihi yazılmaz.
        """
        from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
        from database.models.cari import Cari
        from database.alis_stok_fiyat_service import satir_net_birim_ana

        bas_d = bas if isinstance(bas, date) else None
        bit_d = bit if isinstance(bit, date) else None
        tarih_filtre = bas_d is not None or bit_d is not None
        esasi = StokService._tarih_esasi_normalize(tarih_esasi)
        kod_filtre = None
        if stok_kodlari is not None:
            kod_filtre = {(k or "").strip() for k in stok_kodlari if (k or "").strip()}
            if not kod_filtre:
                return {}

        with get_session() as session:
            q = (
                select(AlisFaturasiSatiri, AlisFaturasi, Cari.unvan)
                .join(AlisFaturasi, AlisFaturasi.id == AlisFaturasiSatiri.fatura_id)
                .outerjoin(Cari, Cari.id == AlisFaturasi.cari_id)
                .where(
                    ~AlisFaturasi.durum.in_(("İPTAL", "IPTAL", "TASLAK")),
                    AlisFaturasiSatiri.hizmet_satiri.is_(False),
                )
            )
            if tarih_filtre:
                tarih_kolon = (
                    AlisFaturasi.gelis_tarihi
                    if esasi == "gelis_tarihi"
                    else AlisFaturasi.fatura_tarihi
                )
                q = q.where(tarih_kolon.is_not(None))
                if bas_d is not None:
                    q = q.where(tarih_kolon >= bas_d)
                if bit_d is not None:
                    q = q.where(tarih_kolon <= bit_d)
            if kod_filtre is not None:
                q = q.where(AlisFaturasiSatiri.urun_kodu.in_(sorted(kod_filtre)))

            grup: dict[tuple[int, str], dict] = {}
            for satir, fatura, unvan in session.execute(q).all():
                kod = (satir.urun_kodu or "").strip()
                if not kod:
                    continue
                key = (int(fatura.id), kod)
                g = grup.setdefault(
                    key,
                    {
                        "fatura": fatura,
                        "tedarikci": (unvan or "").strip(),
                        "satirlar": [],
                    },
                )
                g["satirlar"].append(satir)

            sonuc: dict[str, dict] = {}
            for (fid, kod), g in grup.items():
                fatura = g["fatura"]
                gelis = getattr(fatura, "gelis_tarihi", None)
                fatura_t = fatura.fatura_tarihi
                # Sıralama tarihi (fiyat seçimi); gösterim ayrı
                if esasi == "fatura_tarihi":
                    sira_tarih = fatura_t
                    goster_tarih = fatura_t
                    goster_kaynak = "fatura_tarihi"
                else:
                    sira_tarih = gelis if gelis is not None else fatura_t
                    # Sessizce fatura tarihini geliş gibi gösterme
                    goster_tarih = gelis
                    goster_kaynak = "gelis_tarihi" if gelis is not None else None
                if sira_tarih is None:
                    continue
                toplam_tutar = Decimal("0")
                toplam_miktar = Decimal("0")
                for sat in g["satirlar"]:
                    net = satir_net_birim_ana(sat, fatura, kdv_dahil=False)
                    if net is None:
                        continue
                    carpan = Decimal(str(getattr(sat, "birim_carpani", None) or 1))
                    if carpan <= 0:
                        carpan = Decimal("1")
                    miktar_ana = Decimal(str(sat.miktar or 0)) * carpan
                    if miktar_ana <= 0:
                        continue
                    toplam_tutar += net * miktar_ana
                    toplam_miktar += miktar_ana
                net_birim = (
                    (toplam_tutar / toplam_miktar).quantize(Decimal("0.0001"))
                    if toplam_miktar > 0
                    else None
                )
                kayit = sonuc.setdefault(
                    kod,
                    {
                        "fatura_adet": 0,
                        "son_gelis": None,
                        "son_net_alis": None,
                        "son_fatura_no": None,
                        "son_fatura_id": None,
                        "son_gelis_kaynak": None,
                        "net_alis_kaynak": None,
                        "net_alis_kaynak_etiket": None,
                        "faturalar": [],
                        "_fid": set(),
                        "_sira": None,
                    },
                )
                if fid not in kayit["_fid"]:
                    kayit["_fid"].add(fid)
                    kayit["fatura_adet"] += 1
                    kayit["faturalar"].append(
                        {
                            "id": fid,
                            "fatura_no": fatura.fatura_no,
                            "gelis_tarihi": gelis,
                            "fatura_tarihi": fatura_t,
                            "sira_tarih": sira_tarih,
                            "tedarikci": g["tedarikci"],
                            "net_alis": net_birim,
                        }
                    )
                onceki_sira = kayit.get("_sira")
                onceki_id = kayit["son_fatura_id"] or 0
                daha_yeni = onceki_sira is None or sira_tarih > onceki_sira or (
                    sira_tarih == onceki_sira and fid > onceki_id
                )
                if daha_yeni and net_birim is not None:
                    kayit["_sira"] = sira_tarih
                    kayit["son_gelis"] = goster_tarih
                    kayit["son_net_alis"] = net_birim
                    kayit["son_fatura_no"] = fatura.fatura_no
                    kayit["son_fatura_id"] = fid
                    kayit["son_gelis_kaynak"] = goster_kaynak
                    kayit["net_alis_kaynak"] = "alis_faturasi"
                    kayit["net_alis_kaynak_etiket"] = "Alış Faturası"
            for kayit in sonuc.values():
                kayit.pop("_fid", None)
                kayit.pop("_sira", None)
            return sonuc

    @staticmethod
    def _devir_alis_net_map(stok_kodlari: list[str] | set[str]) -> dict[str, Decimal]:
        """Kart ALIŞ FİYATI → KDV hariç net (devir/açılış aktarımı fiyat referansı).

        Satış fiyatı veya tahmini maliyet kullanılmaz. Para birimi TRY varsayılır.
        """
        from database.models.stok import StokFiyati, VARSAYILAN_KDV_ORANI

        kodlar = sorted({(k or "").strip() for k in stok_kodlari if (k or "").strip()})
        if not kodlar:
            return {}
        with get_session() as session:
            kartlar = {
                (k.stok_kodu or "").strip(): k
                for k in session.scalars(
                    select(StokKarti)
                    .options(selectinload(StokKarti.fiyatlar))
                    .where(StokKarti.stok_kodu.in_(kodlar))
                ).all()
            }
            sonuc: dict[str, Decimal] = {}
            for kod in kodlar:
                kart = kartlar.get(kod)
                if kart is None:
                    continue
                fiyat = next(
                    (
                        f
                        for f in (kart.fiyatlar or [])
                        if (f.fiyat_adi or "").strip().upper() == "ALIŞ FİYATI"
                    ),
                    None,
                )
                if fiyat is None or fiyat.tutar is None:
                    continue
                tutar = Decimal(str(fiyat.tutar))
                if tutar <= 0:
                    continue
                pb = (getattr(fiyat, "para_birimi", None) or "TL").upper()
                if pb not in ("TL", "TRY", "TRL", ""):
                    continue
                kdv_durum = (getattr(fiyat, "kdv_durumu", None) or "").upper()
                if kdv_durum in ("DAHIL", "KDV DAHIL", "KDV_DAHIL"):
                    kdv = Decimal(str(getattr(kart, "kdv_orani", None) or VARSAYILAN_KDV_ORANI))
                    if kdv < 0:
                        kdv = Decimal("0")
                    net = tutar / (Decimal("1") + kdv / Decimal("100")) if kdv > 0 else tutar
                else:
                    # HARIC / boş → zaten net kabul
                    net = tutar
                sonuc[kod] = net.quantize(Decimal("0.0001"))
            return sonuc

    @staticmethod
    def son_net_alis_meta_tamamla(
        meta: dict[str, dict],
        stok_kodlari: list[str] | None = None,
    ) -> dict[str, dict]:
        """Alış faturası neti yoksa devir (kart ALIŞ FİYATI) ile tamamla; fatura adedi/tarih dokunulmaz."""
        kodlar = list(stok_kodlari or [])
        if not kodlar:
            kodlar = list(meta.keys())
        eksik = [
            k
            for k in kodlar
            if (meta.get(k) or {}).get("son_net_alis") is None
        ]
        devir_map = StokService._devir_alis_net_map(eksik) if eksik else {}
        for kod in kodlar:
            kayit = meta.setdefault(
                kod,
                {
                    "fatura_adet": 0,
                    "son_gelis": None,
                    "son_net_alis": None,
                    "son_fatura_no": None,
                    "son_fatura_id": None,
                    "son_gelis_kaynak": None,
                    "net_alis_kaynak": None,
                    "net_alis_kaynak_etiket": None,
                    "faturalar": [],
                },
            )
            if kayit.get("son_net_alis") is not None:
                kayit["net_alis_kaynak"] = kayit.get("net_alis_kaynak") or "alis_faturasi"
                kayit["net_alis_kaynak_etiket"] = (
                    kayit.get("net_alis_kaynak_etiket") or "Alış Faturası"
                )
                continue
            d = devir_map.get(kod)
            if d is not None and d > 0:
                kayit["son_net_alis"] = d
                kayit["net_alis_kaynak"] = "devir"
                kayit["net_alis_kaynak_etiket"] = "Devir"
                # Fatura adedi / son geliş / fatura no dokunulmaz (sahte geliş üretme)
            else:
                kayit["net_alis_kaynak"] = "yok"
                kayit["net_alis_kaynak_etiket"] = "Bulunamadı"
        return meta

    @staticmethod
    def son_net_alis_ozet(meta: dict[str, dict]) -> dict[str, int]:
        a = d = y = 0
        for m in meta.values():
            k = m.get("net_alis_kaynak")
            if k == "alis_faturasi":
                a += 1
            elif k == "devir":
                d += 1
            else:
                y += 1
        return {"alis_faturasi": a, "devir": d, "bulunamadi": y}

    @staticmethod
    def fiyat_hesap_ham(baz, islem: str, deger) -> Decimal:
        """
        Formül ara sonucu (yuvarlamadan). islem: yuzde_artir|yuzde_azalt|sabit_ekle|
        sabit_cikar|carp|bol|kopyala|sabit_ata
        """
        b = decimal(baz, "Baz", Decimal("0"))
        islem = (islem or "").strip().lower()
        if islem == "kopyala":
            return b
        if islem == "sabit_ata":
            return decimal(deger, "Hedef", Decimal("0"))
        d = decimal(deger, "Değer", Decimal("0"))
        if islem == "yuzde_artir":
            return b * (Decimal("1") + d / Decimal("100"))
        if islem == "yuzde_azalt":
            return b * (Decimal("1") - d / Decimal("100"))
        if islem == "sabit_ekle":
            return b + d
        if islem == "sabit_cikar":
            return b - d
        if islem == "carp":
            return b * d
        if islem == "bol":
            if d == 0:
                raise ValueError("Sıfıra bölme yapılamaz.")
            return b / d
        raise ValueError(f"Bilinmeyen işlem: {islem}")

    @staticmethod
    def toplu_fiyat_onizle(
        baz_fiyat_adi,
        yuzdeler,
        stok_filtre="",
        rapor_grubu="",
        ad_baslangic="",
        ad_bitis="",
        stok_idler=None,
        *,
        yontem: str = "yuzde",
        islem_yonu: str = "zam",
        tutarlar: dict | None = None,
        ad_icerir: str = "",
        marka: str = "",
        aktiflik: str = "aktif",
        fatura_gelis_bas=None,
        fatura_gelis_bit=None,
        tarih_esasi: str = "gelis_tarihi",
        net_alis_meta: dict | None = None,
    ) -> list[dict]:
        """
        baz_fiyat_adi: ALIŞ FİYATI, SATIŞ FİYATI n, MEVCUT SATIŞ FİYATI, SON NET ALIŞ
        yuzdeler: { "SATIŞ FİYATI 1": Decimal("20"), ... }  (yontem=yuzde)
        tutarlar: aynı anahtarlarla sabit TL (yontem=sabit); yön islem_yonu ile
        stok_idler: verilirse yalnızca bu stoklar (önizleme sonrası seçim).
        SON NET ALIŞ: liste ile aynı kaynak (alış faturası → devir kart ALIŞ).
        """
        baz_adi = (baz_fiyat_adi or "").strip()
        if not baz_adi:
            raise ValueError("Baz fiyat seçin.")
        yontem = (yontem or "yuzde").strip().lower()
        islem_yonu = (islem_yonu or "zam").strip().lower()
        if yontem == "sabit":
            if not tutarlar:
                raise ValueError("En az bir satış fiyatı için tutar girin.")
            hedef_map = tutarlar
        else:
            if not yuzdeler:
                raise ValueError("En az bir satış fiyatı için yüzde girin.")
            hedef_map = yuzdeler

        id_set = None
        if stok_idler is not None:
            id_set = {int(i) for i in stok_idler}
            if not id_set:
                return []

        esasi = StokService._tarih_esasi_normalize(tarih_esasi)
        stoklar = StokService.toplu_fiyat_stoklari_filtrele(
            rapor_grubu=rapor_grubu,
            ad_baslangic=ad_baslangic,
            ad_bitis=ad_bitis,
            stok_filtre=stok_filtre,
            ad_icerir=ad_icerir,
            marka=marka,
            aktiflik=aktiflik,
            fatura_gelis_bas=fatura_gelis_bas,
            fatura_gelis_bit=fatura_gelis_bit,
            tarih_esasi=esasi,
        )
        if net_alis_meta is None:
            kodlar = [(s.stok_kodu or "").strip() for s in stoklar]
            net_alis_meta = StokService._alis_fatura_stok_meta(
                fatura_gelis_bas,
                fatura_gelis_bit,
                stok_kodlari=kodlar,
                tarih_esasi=esasi,
            )
            StokService.son_net_alis_meta_tamamla(net_alis_meta, kodlar)

        sonuc = []
        for stok in stoklar:
            if id_set is not None and stok.id not in id_set:
                continue
            fiyat_map = {(f.fiyat_adi or "").strip(): Decimal(str(f.tutar)) for f in stok.fiyatlar}
            kod = (stok.stok_kodu or "").strip()
            m = (net_alis_meta or {}).get(kod) or {}
            son_alis = m.get("son_net_alis")
            net_kaynak = m.get("net_alis_kaynak_etiket") or m.get("net_alis_kaynak")
            ortak_baz = None
            atlama = None
            if baz_adi == "SON NET ALIŞ":
                ortak_baz = son_alis
                if ortak_baz is None:
                    atlama = "Kaynak SON NET ALIŞ yok"
            elif baz_adi == "MEVCUT SATIŞ FİYATI":
                ortak_baz = None  # her hedef kendi eski fiyatını kullanır
            else:
                ortak_baz = fiyat_map.get(baz_adi)
                if ortak_baz is not None and ortak_baz <= 0:
                    ortak_baz = None
                if ortak_baz is None:
                    atlama = f"Baz fiyat yok: {baz_adi}"
            if baz_adi not in ("MEVCUT SATIŞ FİYATI",) and ortak_baz is None:
                sonuc.append({
                    "stok_id": stok.id,
                    "stok_kodu": stok.stok_kodu,
                    "stok_adi": stok.stok_adi,
                    "rapor_grubu": stok.rapor_grubu or "",
                    "baz_fiyat": None,
                    "baz_adi": baz_adi,
                    "son_alis": son_alis,
                    "net_alis_kaynak": m.get("net_alis_kaynak"),
                    "net_alis_kaynak_etiket": net_kaynak,
                    "degisimler": [],
                    "atlandi": atlama or "Kaynak fiyat yok",
                })
                continue
            degisimler = []
            for satis_adi, deger in hedef_map.items():
                eski = fiyat_map.get(satis_adi)
                if baz_adi == "MEVCUT SATIŞ FİYATI":
                    baz = eski
                else:
                    baz = ortak_baz
                if baz is None or baz <= 0:
                    continue
                if yontem == "sabit":
                    tutar = abs(decimal(deger, f"{satis_adi} tutar", Decimal("0")))
                    ham = baz + tutar if islem_yonu != "indirim" else baz - tutar
                    oran = (
                        ((ham - baz) / baz * Decimal("100")) if baz else Decimal("0")
                    )
                else:
                    oran = decimal(deger, f"{satis_adi} %", Decimal("0"))
                    if islem_yonu == "indirim" and oran > 0:
                        oran = -oran
                    ham = baz * (Decimal("1") + oran / Decimal("100"))
                if ham < 0:
                    ham = Decimal("0")
                yeni = StokService.fiyat_yuvarla(ham)
                fark = yeni - (eski if eski is not None else Decimal("0"))
                mevcut_yuzde = None
                if eski and eski > 0:
                    mevcut_yuzde = ((yeni - eski) / eski * Decimal("100")).quantize(Decimal("0.01"))
                degisimler.append({
                    "fiyat_adi": satis_adi,
                    "yuzde": oran,
                    "eski": eski,
                    "yeni": yeni,
                    "fark": fark,
                    "mevcut_yuzde": mevcut_yuzde,
                    "baz_kullanilan": baz,
                    "dusuk": bool(eski is not None and yeni < eski),
                })
            if degisimler:
                sonuc.append({
                    "stok_id": stok.id,
                    "stok_kodu": stok.stok_kodu,
                    "stok_adi": stok.stok_adi,
                    "rapor_grubu": stok.rapor_grubu or "",
                    "baz_fiyat": ortak_baz if ortak_baz is not None else degisimler[0]["baz_kullanilan"],
                    "baz_adi": baz_adi,
                    "son_alis": son_alis,
                    "net_alis_kaynak": m.get("net_alis_kaynak"),
                    "net_alis_kaynak_etiket": net_kaynak,
                    "degisimler": degisimler,
                })
            elif baz_adi == "MEVCUT SATIŞ FİYATI":
                sonuc.append({
                    "stok_id": stok.id,
                    "stok_kodu": stok.stok_kodu,
                    "stok_adi": stok.stok_adi,
                    "rapor_grubu": stok.rapor_grubu or "",
                    "baz_fiyat": None,
                    "baz_adi": baz_adi,
                    "son_alis": son_alis,
                    "net_alis_kaynak": m.get("net_alis_kaynak"),
                    "net_alis_kaynak_etiket": net_kaynak,
                    "degisimler": [],
                    "atlandi": "Mevcut satış fiyatı yok / sıfır",
                })
        return sonuc

    @staticmethod
    def toplu_fiyat_uygula(
        baz_fiyat_adi,
        yuzdeler,
        stok_filtre="",
        rapor_grubu="",
        ad_baslangic="",
        ad_bitis="",
        stok_idler=None,
        *,
        yontem: str = "yuzde",
        islem_yonu: str = "zam",
        tutarlar: dict | None = None,
        ad_icerir: str = "",
        marka: str = "",
        aktiflik: str = "aktif",
        fatura_gelis_bas=None,
        fatura_gelis_bit=None,
    ) -> dict:
        """Önizleme sonucunu stok kartlarına yazar (fiyat geçmişi dahil)."""
        onizleme = StokService.toplu_fiyat_onizle(
            baz_fiyat_adi,
            yuzdeler,
            stok_filtre=stok_filtre,
            rapor_grubu=rapor_grubu,
            ad_baslangic=ad_baslangic,
            ad_bitis=ad_bitis,
            stok_idler=stok_idler,
            yontem=yontem,
            islem_yonu=islem_yonu,
            tutarlar=tutarlar,
            ad_icerir=ad_icerir,
            marka=marka,
            aktiflik=aktiflik,
            fatura_gelis_bas=fatura_gelis_bas,
            fatura_gelis_bit=fatura_gelis_bit,
        )
        if not onizleme:
            raise ValueError("Uygulanacak stok bulunamadı (seçim yok veya baz fiyatı olan kart yok).")

        guncellenen = 0
        with get_session() as session:
            for kayit in onizleme:
                if kayit.get("atlandi") or not (kayit.get("degisimler") or []):
                    continue
                stok = StokService._stok_yukle(session, stok_id=kayit["stok_id"])
                if not stok:
                    continue
                mevcut = {f.fiyat_adi: f for f in list(stok.fiyatlar)}
                # Baz fiyatın yüzdesi: KDV anlamı bazla aynıdır (baz belirtilmemişse belirtilmemiş)
                baz_f = mevcut.get(kayit.get("baz_adi") or baz_fiyat_adi)
                baz_kdv = getattr(baz_f, "kdv_durumu", None) if baz_f is not None else None
                for d in kayit["degisimler"]:
                    ad = d["fiyat_adi"]
                    yeni = d["yeni"]
                    eski_f = mevcut.get(ad)
                    eski = eski_f.tutar if eski_f else None
                    if eski_f is None:
                        stok.fiyatlar.append(
                            StokFiyati(fiyat_adi=ad, tutar=yeni, para_birimi="TL", kdv_durumu=baz_kdv)
                        )
                    else:
                        if Decimal(eski_f.tutar) == yeni:
                            continue
                        eski_f.tutar = yeni
                        eski_f.kdv_durumu = baz_kdv
                    session.add(
                        StokFiyatGecmisi(
                            stok_id=stok.id,
                            fiyat_adi=ad,
                            eski_tutar=eski,
                            yeni_tutar=yeni,
                            degisim_tarihi=datetime.now(),
                        )
                    )
                guncellenen += 1
            session.flush()
        return {"stok_adet": guncellenen, "satir": onizleme}

    @staticmethod
    def toplu_manuel_fiyat_uygula(degisimler: list[dict]) -> dict:
        """
        Manuel hücre değişiklikleri: [{stok_id, fiyat_adi, yeni_tutar}, ...]
        Yalnız değişen alanlar; negatif reddedilir.
        """
        if not degisimler:
            raise ValueError("Uygulanacak fiyat değişikliği yok.")
        guncellenen = 0
        with get_session() as session:
            for kayit in degisimler:
                stok = StokService._stok_yukle(session, stok_id=int(kayit["stok_id"]))
                if not stok:
                    continue
                ad = (kayit.get("fiyat_adi") or "").strip()
                if not ad:
                    continue
                yeni = decimal(kayit.get("yeni_tutar"), f"{ad}", Decimal("0"))
                if yeni < 0:
                    raise ValueError(f"Negatif fiyat kabul edilmez: {stok.stok_kodu} / {ad}")
                yeni = StokService.fiyat_yuvarla(yeni)
                mevcut = {f.fiyat_adi: f for f in list(stok.fiyatlar)}
                eski_f = mevcut.get(ad)
                eski = eski_f.tutar if eski_f else None
                if eski_f is None:
                    stok.fiyatlar.append(
                        StokFiyati(fiyat_adi=ad, tutar=yeni, para_birimi="TL")
                    )
                else:
                    if Decimal(str(eski_f.tutar)) == yeni:
                        continue
                    eski_f.tutar = yeni
                session.add(
                    StokFiyatGecmisi(
                        stok_id=stok.id,
                        fiyat_adi=ad,
                        eski_tutar=eski,
                        yeni_tutar=yeni,
                        degisim_tarihi=datetime.now(),
                    )
                )
                guncellenen += 1
            session.flush()
        return {"stok_adet": guncellenen}

    @staticmethod
    def toplu_bilgi_uygula(stok_idler: list[int], alanlar: dict) -> dict:
        """
        Bilgi alanlarını toplu güncelle.
        alanlar anahtarları (yalnız verilenler yazılır):
          aktif: True|False|"temizle" yok — bool
          kdv_orani, iskonto_1, marka, model, rapor_grubu
          marka/model/rapor_grubu için None = temizle
        """
        idler = [int(i) for i in (stok_idler or [])]
        if not idler:
            raise ValueError("Uygulanacak stok seçin.")
        if not alanlar:
            raise ValueError("Değiştirilecek alan seçin.")
        izinli = {
            "aktif",
            "kdv_orani",
            "iskonto_1",
            "marka",
            "model",
            "rapor_grubu",
        }
        yazilacak = {k: v for k, v in alanlar.items() if k in izinli}
        if not yazilacak:
            raise ValueError("Geçerli alan yok.")
        if "iskonto_1" in yazilacak:
            oran = decimal(yazilacak["iskonto_1"], "İndirim", Decimal("0"))
            if oran < 0 or oran > 100:
                raise ValueError("İndirim oranı 0–100 arasında olmalı.")
            yazilacak["iskonto_1"] = oran
        if "kdv_orani" in yazilacak:
            yazilacak["kdv_orani"] = decimal(yazilacak["kdv_orani"], "KDV", Decimal("0"))
        guncellenen = 0
        with get_session() as session:
            for sid in idler:
                stok = StokService._stok_yukle(session, stok_id=sid)
                if not stok:
                    continue
                for alan, deger in yazilacak.items():
                    if alan == "aktif":
                        stok.aktif = bool(deger)
                    elif alan in ("marka", "model", "rapor_grubu"):
                        metin = (str(deger).strip() if deger is not None else "") or None
                        setattr(stok, alan, metin)
                    else:
                        setattr(stok, alan, deger)
                guncellenen += 1
            session.flush()
        return {"stok_adet": guncellenen}

    MUHASEBE_ALANLARI = (
        "muhasebe_alis_kodu",
        "muhasebe_satis_kodu",
        "muhasebe_stok_kodu",
        "muhasebe_maliyet_kodu",
        "muhasebe_kdv_alis_kodu",
        "muhasebe_kdv_satis_kodu",
    )

    @staticmethod
    def toplu_muhasebe_uygula(stok_idler: list[int], kodlar: dict) -> dict:
        """Altı muhasebe hesap kodunu toplu eşleştir. Boş string = temizle; anahtar yoksa dokunma."""
        idler = [int(i) for i in (stok_idler or [])]
        if not idler:
            raise ValueError("Uygulanacak stok seçin.")
        yazilacak = {}
        for alan in StokService.MUHASEBE_ALANLARI:
            if alan not in kodlar:
                continue
            deger = kodlar[alan]
            if deger is None:
                yazilacak[alan] = None
            else:
                yazilacak[alan] = (str(deger).strip() or None)
        if not yazilacak:
            raise ValueError("En az bir muhasebe hesabı seçin.")
        guncellenen = 0
        with get_session() as session:
            for sid in idler:
                stok = StokService._stok_yukle(session, stok_id=sid)
                if not stok:
                    continue
                for alan, deger in yazilacak.items():
                    setattr(stok, alan, deger)
                guncellenen += 1
            session.flush()
        return {"stok_adet": guncellenen}


# Stok hareketi kesinleşen her işlemde ihtiyaç kaydını aynı işlem içinde güncelleyen olaylar.
import database.stok_uyari_service  # noqa: E402,F401


# ----------------------------------------------------------------------------- arama önbelleği sürümü
def _stok_onbellek_dinleyicisi_kur() -> None:
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    isaret = "_stok_liste_degisti"
    izlenen = (StokKarti, StokBarkod, StokBirim, StokFiyati)

    @event.listens_for(Session, "after_flush")
    def _flush(session, _ctx) -> None:
        if session.info.get(isaret):
            return
        for kume in (session.new, session.dirty, session.deleted):
            if any(isinstance(o, izlenen) for o in kume):
                session.info[isaret] = True
                return

    @event.listens_for(Session, "after_commit")
    def _commit(session) -> None:
        if session.info.pop(isaret, False):
            StokService.liste_surumunu_artir()

    @event.listens_for(Session, "after_rollback")
    def _rollback(session) -> None:
        session.info.pop(isaret, None)


_stok_onbellek_dinleyicisi_kur()
