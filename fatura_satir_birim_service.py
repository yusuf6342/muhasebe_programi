"""Satış faturası satır — miktar/birim düzenleme ve birim dönüşüm hesapları.

UI yalnızca sonucu gösterir; hesaplar burada (Decimal).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any

from database.stok_service import StokService, birim_anahtari


def miktar_metninden_barkod_adayi(metin: str) -> str | None:
    """Miktar hücresine düşmüş barkod adayı (yoksa None).

    Ondalıksız ≥8 rakam → okutma yoluna yönlendirilir. Manuel ``2`` / ``2,5`` /
    ``100`` etkilenmez; yalnız rakam uzunluğuna bakılmaz diye stok araması
    zorunlu değildir — kısa miktarlar zaten 8 hanenin altındadır.
    """
    ham = (metin or "").strip().replace(" ", "")
    if not ham or "," in ham or "." in ham:
        return None
    if ham.isdigit() and len(ham) >= 8:
        return ham
    return None


def miktar_metnini_coz(metin: str) -> Decimal:
    """TR/EN ondalık: 1,5 / 1.5 / 10,25. Sıfır ve negatif reddedilir.

    Uzun ondalıksız rakam dizileri (barkod benzeri) reddedilir — barkod
    miktar hücresine yazılmasın.
    """
    ham = (metin or "").strip()
    if not ham:
        raise ValueError("Miktar boş olamaz.")
    if miktar_metninden_barkod_adayi(ham):
        raise ValueError(
            "Miktar alanına barkod yazılamaz. Geçerli bir miktar girin."
        )
    if "," in ham and "." in ham:
        if ham.rfind(",") > ham.rfind("."):
            ham = ham.replace(".", "").replace(",", ".")
        else:
            ham = ham.replace(",", "")
    elif "," in ham:
        ham = ham.replace(".", "").replace(",", ".")
    try:
        deger = Decimal(ham)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Geçerli bir miktar girin.") from exc
    if deger <= 0:
        raise ValueError("Miktar sıfırdan büyük olmalıdır.")
    return deger.quantize(Decimal("0.000001"))


def stok_aktif_birimleri(urun_kodu: str) -> list[str]:
    """Kart ana birimi + tanımlı aktif alternatif birimler (sıralı, tekrarsız)."""
    stok = _stok_yukle(urun_kodu)
    if stok is None:
        return ["Adet"]
    ana = (getattr(stok, "birim", None) or "Adet").strip() or "Adet"
    sonuc = [ana]
    for b in getattr(stok, "birimler", None) or []:
        if getattr(b, "aktif", True) is False:
            continue
        ad = (getattr(b, "birim_adi", None) or "").strip()
        if not ad:
            continue
        if birim_anahtari(ad) == birim_anahtari(ana):
            continue
        if ad not in sonuc:
            sonuc.append(ad)
    return sonuc


def _stok_yukle(urun_kodu: str):
    """Stok kartını birimler/fiyatlarla birlikte yükler (session dışı güvenli kopya)."""
    kod = (urun_kodu or "").strip()
    if not kod:
        return None
    try:
        from sqlalchemy.orm import selectinload
        from sqlalchemy import select
        from database.database import get_session
        from database.models.stok import StokKarti

        with get_session() as session:
            stok = session.scalar(
                select(StokKarti)
                .where(StokKarti.stok_kodu == kod)
                .options(
                    selectinload(StokKarti.birimler),
                    selectinload(StokKarti.fiyatlar),
                )
            )
            if stok is None:
                return None
            # DetachedInstanceError önlemek için değerleri kopyala
            birimler = []
            for b in stok.birimler or []:
                birimler.append(
                    SimpleNamespace(
                        birim_adi=b.birim_adi,
                        carpan=b.carpan,
                        aktif=getattr(b, "aktif", True),
                        fiyat_modu=getattr(b, "fiyat_modu", "manuel"),
                        alis_fiyati=getattr(b, "alis_fiyati", None),
                        **{
                            f"satis_{i}": getattr(b, f"satis_{i}", None)
                            for i in range(1, 11)
                        },
                    )
                )
            fiyatlar = [
                SimpleNamespace(
                    fiyat_adi=f.fiyat_adi,
                    tutar=f.tutar,
                    para_birimi=getattr(f, "para_birimi", None) or "TL",
                    kdv_durumu=getattr(f, "kdv_durumu", None),
                )
                for f in (stok.fiyatlar or [])
            ]
            return SimpleNamespace(
                stok_kodu=stok.stok_kodu,
                birim=stok.birim or "Adet",
                birimler=birimler,
                fiyatlar=fiyatlar,
            )
    except Exception:
        return None


def musteri_fiyat_adi(musteri) -> str | None:
    try:
        from hizli_satis_musteri import fiyat_listesi_coz

        return fiyat_listesi_coz(
            satis_fiyat_listesi=getattr(musteri, "satis_fiyat_listesi", None),
            musteri_grubu=getattr(musteri, "musteri_grubu", None),
        )
    except Exception:
        return None


def para_birimi_normalle(pb) -> str:
    kod = (str(pb or "").strip() or "TRY").upper()
    return "TRY" if kod in ("TL", "TRY", "YTL") else kod


def satis_fiyati_para_birimi(urun_kodu: str, *, musteri=None) -> str:
    """Stok kartı satış fiyatının para birimi (birim_satis_fiyati ile aynı liste seçimi)."""
    stok = _stok_yukle(urun_kodu)
    if stok is None:
        return "TRY"
    from database.stok_service import ESKI_FIYAT_ESLEME

    hedef = (musteri_fiyat_adi(musteri) or "SATIŞ FİYATI 1").strip().upper()
    hedef = ESKI_FIYAT_ESLEME.get(hedef, hedef).upper()
    fiyatlar = list(getattr(stok, "fiyatlar", None) or [])
    for aday in (hedef, "SATIŞ FİYATI 1"):
        for f in fiyatlar:
            if (f.fiyat_adi or "").strip().upper() == aday:
                return para_birimi_normalle(getattr(f, "para_birimi", None))
    for f in fiyatlar:
        if (f.fiyat_adi or "").strip().upper().startswith("SATIŞ FİYATI"):
            return para_birimi_normalle(getattr(f, "para_birimi", None))
    return "TRY"


def fiyat_cevir(
    tutar,
    kaynak_pb: str,
    hedef_pb: str,
    *,
    kurlar: dict[str, Decimal] | None = None,
    tarih=None,
) -> Decimal:
    """Tutarı kaynak para biriminden hedefe TL üzerinden bir kez çevirir.

    ``kurlar`` belgede bilinen kurlar (ör. fatura başlık kuru); olmayan kur
    işlem tarihindeki kayıtlı kurdan okunur. Kur yoksa ValueError.
    """
    from datetime import date

    kaynak = para_birimi_normalle(kaynak_pb)
    hedef = para_birimi_normalle(hedef_pb)
    deger = Decimal(str(tutar or 0))
    if kaynak == hedef or deger == 0:
        return deger
    bilinen = {para_birimi_normalle(k): Decimal(str(v)) for k, v in (kurlar or {}).items()}

    def _kur(pb: str) -> Decimal:
        if pb == "TRY":
            return Decimal("1")
        kur = bilinen.get(pb)
        if kur is not None and kur > 0:
            return kur
        from database.doviz_service import DovizService

        kur = Decimal(str(DovizService.kur_degeri(tarih or date.today(), pb)))
        if kur <= 0:
            raise ValueError(f"{pb} kuru bulunamadı.")
        return kur

    tl = deger * _kur(kaynak)
    return (tl / _kur(hedef)).quantize(Decimal("0.0001"))


def birim_satis_fiyati(
    urun_kodu: str,
    birim: str,
    *,
    musteri=None,
    varsayilan: Decimal | None = None,
) -> Decimal | None:
    """Seçilen birim için satış fiyatı (manuel birim fiyat veya oto×çarpan)."""
    stok = _stok_yukle(urun_kodu)
    if stok is None:
        return varsayilan
    fiyat_adi = musteri_fiyat_adi(musteri) or "SATIŞ FİYATI 1"
    try:
        fiyat = StokService.birim_fiyati_getir(stok, birim, fiyat_adi=fiyat_adi)
    except Exception:
        fiyat = None
    if fiyat is not None:
        return fiyat
    # Temel kart fiyatı × çarpan
    try:
        temel = StokService.satis_fiyati_adi_ile(
            urun_kodu, fiyat_adi, varsayilan=varsayilan or Decimal("0")
        )
    except Exception:
        temel = varsayilan or Decimal("0")
    carpan = _kart_carpani(stok, birim)
    if carpan == 1:
        return Decimal(str(temel)) if temel is not None else varsayilan
    return (Decimal(str(temel)) * carpan).quantize(Decimal("0.0001"))


def birim_satis_fiyati_tl(
    urun_kodu: str,
    birim: str,
    *,
    musteri=None,
    varsayilan: Decimal | None = None,
    kurlar: dict[str, Decimal] | None = None,
    tarih=None,
) -> Decimal | None:
    """``birim_satis_fiyati`` sonucunu kartın para biriminden TL'ye çevirir; kur yoksa None."""
    fiyat = birim_satis_fiyati(urun_kodu, birim, musteri=musteri, varsayilan=None)
    if fiyat is None:
        return varsayilan
    try:
        return fiyat_cevir(
            fiyat,
            satis_fiyati_para_birimi(urun_kodu, musteri=musteri),
            "TRY",
            kurlar=kurlar,
            tarih=tarih,
        )
    except ValueError:
        return None


def fiyat_birim_donustur(
    eski_fiyat: Decimal,
    eski_birim: str,
    yeni_birim: str,
    urun_kodu: str,
) -> Decimal:
    """Aynı mal bedeli: eski birim fiyatını yeni birime çevir."""
    stok = _stok_yukle(urun_kodu)
    eski_c = _kart_carpani(stok, eski_birim)
    yeni_c = _kart_carpani(stok, yeni_birim)
    return (Decimal(str(eski_fiyat)) * (yeni_c / eski_c)).quantize(Decimal("0.0001"))


def miktar_birim_donustur(
    eski_miktar: Decimal,
    eski_birim: str,
    yeni_birim: str,
    urun_kodu: str,
) -> Decimal:
    """Aynı fiziksel miktarı yeni birimde ifade et."""
    stok = _stok_yukle(urun_kodu)
    if stok is None:
        return Decimal(str(eski_miktar or 0)).quantize(Decimal("0.000001"))
    oniz = StokService.birim_donusum_onizleme(eski_miktar, eski_birim, yeni_birim, stok, stok.birim)
    return Decimal(str(oniz["hedef_miktar"]))


def _kart_carpani(stok, birim: str) -> Decimal:
    """Kartlı satırda kesin katsayı (tanımsız birim ``BirimDonusumHatasi``); kartsız satırda 1."""
    if stok is None:
        return Decimal("1")
    return StokService._birim_carpani_zorunlu(stok, birim, stok.birim)


def temel_miktar(miktar, birim: str, urun_kodu: str) -> Decimal:
    """Temel stok birimi miktarı; kartta tanımsız birimde ``BirimDonusumHatasi``."""
    stok = _stok_yukle(urun_kodu)
    return (Decimal(str(miktar or 0)) * _kart_carpani(stok, birim)).quantize(Decimal("0.000001"))


def birim_degistir(
    satir: dict[str, Any],
    yeni_birim: str,
    *,
    musteri=None,
    manuel_fiyat_modu: str = "yeniden",  # yeniden | koru | iptal
) -> dict[str, Any] | None:
    """Satır birimini değiştir; miktar/fiyatı tutarlı güncelle.

    manuel_fiyat_modu:
      yeniden — birim fiyatını yeni birime göre hesapla
      koru — miktarı dönüştür, birim fiyatını olduğu gibi bırak (dikkat: birim etiketli)
      iptal — None döner
    """
    if manuel_fiyat_modu == "iptal":
        return None
    kod = (satir.get("urun_kodu") or "").strip()
    eski_birim = (satir.get("birim") or "Adet").strip() or "Adet"
    yeni_birim = (yeni_birim or "").strip() or eski_birim
    if birim_anahtari(yeni_birim) == birim_anahtari(eski_birim):
        return dict(satir)

    try:
        eski_miktar = Decimal(str(satir.get("miktar") or 0))
    except Exception:
        eski_miktar = Decimal("0")
    try:
        eski_fiyat = Decimal(str(satir.get("birim_satis_fiyati") or 0))
    except Exception:
        eski_fiyat = Decimal("0")

    yeni_miktar = miktar_birim_donustur(eski_miktar, eski_birim, yeni_birim, kod)
    if yeni_miktar <= 0 and eski_miktar > 0:
        # Çok küçük dönüşüm — en az bir kuantum
        yeni_miktar = Decimal("0.000001")

    sonuc = dict(satir)
    sonuc["birim"] = yeni_birim
    sonuc["miktar"] = str(yeni_miktar)
    sonuc["temel_miktar"] = str(temel_miktar(yeni_miktar, yeni_birim, kod))

    manuel = bool(satir.get("manuel_fiyat"))
    if manuel and manuel_fiyat_modu == "koru":
        # Fiyat aynı kalır; hangi birime ait olduğu satır birimi ile işaretli
        sonuc["birim_satis_fiyati"] = str(eski_fiyat)
        sonuc["manuel_fiyat"] = True
        sonuc["manuel_fiyat_birim"] = yeni_birim
    else:
        # Önce birime özel fiyat; yoksa dönüştürülmüş fiyat
        yeni_fiyat = birim_satis_fiyati(kod, yeni_birim, musteri=musteri)
        if yeni_fiyat is not None:
            # Satır birim fiyatı TL esaslıdır; kart fiyatı dövizliyse satır kuruyla çevrilir
            satir_pb = para_birimi_normalle(satir.get("satir_para_birimi") or satir.get("para_birimi"))
            kurlar = {}
            if satir_pb != "TRY":
                try:
                    kurlar[satir_pb] = Decimal(str(satir.get("kur") or 0).replace(",", "."))
                except (InvalidOperation, ValueError):
                    pass
            try:
                yeni_fiyat = fiyat_cevir(
                    yeni_fiyat,
                    satis_fiyati_para_birimi(kod, musteri=musteri),
                    "TRY",
                    kurlar=kurlar,
                )
            except ValueError:
                yeni_fiyat = None
        if yeni_fiyat is None or (yeni_fiyat <= 0 < eski_fiyat):
            yeni_fiyat = fiyat_birim_donustur(eski_fiyat, eski_birim, yeni_birim, kod)
        sonuc["birim_satis_fiyati"] = str(yeni_fiyat)
        sonuc["manuel_fiyat"] = False
        sonuc.pop("manuel_fiyat_birim", None)
    return sonuc


def satir_temel_talep(satir: dict) -> Decimal:
    """Stok kontrolü için satırın temel birim miktarı."""
    kod = (satir.get("urun_kodu") or "").strip()
    birim = (satir.get("birim") or "Adet").strip()
    try:
        m = Decimal(str(satir.get("miktar") or 0))
    except Exception:
        m = Decimal("0")
    kayitli = satir.get("temel_miktar")
    if kayitli not in (None, ""):
        try:
            return Decimal(str(kayitli))
        except Exception:
            pass
    return temel_miktar(m, birim, kod)


def satir_hesap_ozeti(
    satir: dict,
    *,
    kdv_dahil: bool = True,
) -> dict[str, Decimal]:
    """Satır brüt / iskonto / KDV matrahı / KDV / net — Decimal (UI dışı)."""
    from database.satis_faturasi_service import SatisFaturasiService

    try:
        miktar = Decimal(str(satir.get("miktar") or 0))
    except Exception:
        miktar = Decimal("0")
    try:
        fiyat = Decimal(str(satir.get("birim_satis_fiyati") or satir.get("birim_fiyat") or 0))
    except Exception:
        fiyat = Decimal("0")
    try:
        kdv_oran = Decimal(str(satir.get("kdv_orani") or 0))
    except Exception:
        kdv_oran = Decimal("0")
    brut, iskonto, matrah = SatisFaturasiService._satir_net(
        miktar,
        fiyat,
        satir.get("iskonto_orani") or 0,
        satir.get("iskonto_orani_2") or 0,
        satir.get("iskonto_orani_3") or 0,
    )
    kdv_tutar = (matrah * kdv_oran / Decimal("100")).quantize(Decimal("0.0001"))
    net = matrah + kdv_tutar if kdv_dahil else matrah
    return {
        "brut": brut,
        "iskonto": iskonto,
        "matrah": matrah,
        "kdv": kdv_tutar,
        "net": net,
        "temel": satir_temel_talep(satir),
    }
