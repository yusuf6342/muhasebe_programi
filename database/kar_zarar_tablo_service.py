"""Kâr/Zarar tablosu — Satış Kâr Analizi ve Gelir Tablosu ortak kaynağı.

Ürün net satış, maliyet ve brüt kâr Satış Kâr Analizi motorundan alınır.
Diğer gelir ve dönem giderleri Gelir Tablosu'nun ortak gelir/gider kaynağından alınır.
Toplam brüt kâr ikinci gelir sayılmaz. Gider bir kez düşülür.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable

from database.access import kar_zorunlu, maliyet_zorunlu
from database.rapor_donem import alti_donem, aralik_tr

_LOG = logging.getLogger("cin_muhasebe.branding.kar_zarar")

SIFIR = Decimal("0.00")
YUZ = Decimal("100")
_Q = Decimal("0.01")

SATIRLAR = (
    ("net_satis", "Net Satışlar — KDV Hariç", "tutar"),
    ("satis_maliyeti", "(-) Satışların Maliyeti", "gider"),
    ("brut_kar", "(=) Ürün Brüt Kârı", "kar"),
    ("diger_gelir", "(+) Diğer Gelirler — Net Katkı", "tutar"),
    ("gider_oncesi", "(=) Giderler Öncesi Kâr", "kar"),
    ("faaliyet", "(-) Faaliyet Giderleri", "gider"),
    ("finansman", "(-) Finansman Giderleri", "gider"),
    ("diger_gider", "(-) Diğer Giderler", "gider"),
    ("toplam_gider", "(=) Toplam Dönem Giderleri", "gider"),
    ("sonuc", "(=) Kâr / Zarar — Vergi Öncesi", "sonuc"),
    ("sonuc_oran", "Vergi Öncesi Sonuç / Ürün Net Satışları (%)", "oran"),
)
SATIR_ADI = {k: e for k, e, _t in SATIRLAR}

_VURGU = {"brut_kar", "gider_oncesi", "toplam_gider", "sonuc"}
_GIDER_SATIRLARI = ("faaliyet", "finansman", "diger_gider")


class IptalEdildi(Exception):
    """Eski istek yeni kapsamla değiştirildi."""


def _d(v) -> Decimal:
    if v is None:
        return SIFIR
    if isinstance(v, Decimal):
        return v
    return Decimal(str(v))


def _q(v) -> Decimal:
    return _d(v).quantize(_Q, rounding=ROUND_HALF_UP)


def _tl(v) -> str:
    return f"{_q(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " TL"


def gider_gosterim_tutari(net_gider) -> Decimal:
    """Kaynak net gider E ise ekran etkisi -E. İade E'yi eksi yapmışsa etki artıdır."""
    sonuc = _q(-_d(net_gider))
    return SIFIR if sonuc == 0 else sonuc


def oturum_kapsami() -> tuple:
    from database.session_manager import oturum

    return (
        getattr(oturum, "user_id", None), getattr(oturum, "role_kod", None),
        tuple(sorted(getattr(oturum, "permissions", None) or ())),
        getattr(oturum, "company_id", None), getattr(oturum, "firma_uid", None),
        str(getattr(oturum, "db_path", "") or ""), getattr(oturum, "period_id", None),
    )


def _neden_ekle(hucre: dict, neden: str) -> None:
    hucre["kismi"] = True
    liste = hucre.setdefault("nedenler", [])
    if neden not in liste:
        liste.append(neden)


def tablo_satirlarini_kur(kaynak: dict[str, Any]) -> dict[str, Any]:
    """Tek dönem kaynak özetinden tablo satırları. İkinci kâr motoru yoktur."""
    net = _q(kaynak.get("net_satis"))
    maliyet = _q(kaynak.get("satis_maliyeti"))
    brut = _q(kaynak.get("brut_kar"))
    hizmet_katki = _q(kaynak.get("hizmet_katki"))
    hizmet_gelir = _q(kaynak.get("hizmet_gelir"))
    hizmet_eksik = _q(kaynak.get("hizmet_eksik"))
    banka = _q(kaynak.get("banka_gelir"))
    ek_gelir = _q(kaynak.get("ek_gelir"))
    diger_gelir = _q(hizmet_katki + banka + ek_gelir)
    faaliyet = _q(kaynak.get("faaliyet"))
    finansman = _q(kaynak.get("finansman"))
    diger_gider = _q(kaynak.get("diger_gider"))
    toplam_gider = _q(faaliyet + finansman + diger_gider)
    gider_oncesi = _q(brut + diger_gelir)
    sonuc = _q(gider_oncesi - toplam_gider)
    kar_eksik = bool(kaynak.get("kar_eksik"))
    hizmet_belirsiz = hizmet_eksik != 0 or bool(kaynak.get("hizmet_eksik_adet"))
    kapsam_sinirli = bool(kaynak.get("kapsam_sinirli"))
    gider_eksik = bool(kaynak.get("gider_eksik"))
    gelir_eksik = hizmet_belirsiz or bool(kaynak.get("gelir_eksik"))
    kismi = kar_eksik or gelir_eksik or gider_eksik or kapsam_sinirli
    oran = None
    oran_neden = ""
    if kismi:
        oran_neden = "Kısmi — eksik maliyet/veri; tam dönem yüzdesi hesaplanmaz."
    elif net <= 0:
        oran_neden = "Ürün net satışı pozitif değil; oran gösterilmez."
    else:
        oran = (sonuc / net * YUZ).quantize(_Q, rounding=ROUND_HALF_UP)
    brut_marj = kaynak.get("brut_marj")
    if brut_marj is not None:
        brut_marj = _q(brut_marj)
    hucreler = {
        "net_satis": {"tutar": net, "tur": "tutar", "kismi": False},
        "satis_maliyeti": {"tutar": maliyet, "tur": "gider", "kismi": kar_eksik},
        "brut_kar": {"tutar": brut, "tur": "kar", "kismi": kar_eksik, "brut_marj": brut_marj},
        "diger_gelir": {
            "tutar": diger_gelir, "tur": "tutar", "kismi": gelir_eksik,
            "hizmet_gelir": hizmet_gelir, "hizmet_katki": hizmet_katki,
            "hizmet_eksik": hizmet_eksik, "banka_gelir": banka, "ek_gelir": ek_gelir,
        },
        "gider_oncesi": {"tutar": gider_oncesi, "tur": "kar", "kismi": kar_eksik or gelir_eksik or kapsam_sinirli},
        "faaliyet": {"tutar": faaliyet, "tur": "gider", "kismi": False},
        "finansman": {"tutar": finansman, "tur": "gider", "kismi": False},
        "diger_gider": {"tutar": diger_gider, "tur": "gider", "kismi": False},
        "toplam_gider": {"tutar": toplam_gider, "tur": "gider", "kismi": gider_eksik},
        "sonuc": {"tutar": sonuc, "tur": "sonuc", "kismi": kismi},
        "sonuc_oran": {"tutar": oran, "tur": "oran", "kismi": kismi, "neden": oran_neden},
    }
    return {
        "hucreler": hucreler,
        "kismi": kismi,
        "gider_oncesi": gider_oncesi,
        "toplam_gider": toplam_gider,
        "sonuc": sonuc,
        "diger_gelir": diger_gelir,
    }


def _filtre(bas: date, bit: date, yontem: str, sube_id: int | None):
    from database.satis_kar_analiz_service import KarAnalizFiltre

    return KarAnalizFiltre(baslangic=bas, bitis=bit, maliyet_yontemi=yontem, iadeleri_dahil=True,
                           karlilik="tumu", sube_id=sube_id)


def _belge_modulu(s) -> str:
    if getattr(s, "hizmet_faturasi", False):
        return "hizmet_fatura"
    return "satis_iade" if s.belge_turu == "IADE" else "satis_fatura"


def _belge_turu(s) -> str:
    if getattr(s, "hizmet_faturasi", False):
        return "Hizmet satış iadesi" if s.belge_turu == "IADE" else "Hizmet satış faturası"
    if s.belge_turu == "IADE":
        return "Satış iadesi"
    return "Hızlı satış" if s.kanal == "Hızlı Satış" else "Satış faturası"


def _satir_kimligi(s) -> tuple:
    return (_belge_modulu(s), int(s.belge_id), s.satir_id)


def _eksik_pay(s) -> Decimal | None:
    """Maliyeti çözülemeyen işaretli net satış/iade payı; tam satırda None."""
    from database.satis_kar_analiz_service import _KAR_HARIC_KODLAR, PARTIAL_MISSING

    if getattr(s, "kapsam", "urun") == "hizmet":
        if s.brut_kar is None or s.maliyet_kodu in _KAR_HARIC_KODLAR:
            return _q(s.net_satis)
        return None
    if s.maliyet_kodu == PARTIAL_MISSING and s.toplam_maliyet is not None and s.brut_kar is not None:
        return _q(s.net_satis - _q(s.brut_kar + s.toplam_maliyet))
    if s.maliyet_kodu in _KAR_HARIC_KODLAR or s.toplam_maliyet is None or s.brut_kar is None:
        return _q(s.net_satis)
    return None


def eksik_maliyet_kayitlari(satirlar) -> list[dict[str, Any]]:
    from database.satis_kar_analiz_service import PARTIAL_MISSING

    out = []
    for s in satirlar:
        pay = _eksik_pay(s)
        if pay is None:
            continue
        modul = _belge_modulu(s)
        if s.belge_turu == "IADE" and not getattr(s, "hizmet_faturasi", False):
            bag = (f"Kaynak satış {s.kaynak_belge_no}" if s.kaynak_bagli and s.kaynak_belge_no
                   else "Kaynak satış satırı bağlantısı yok")
        elif s.maliyet_kodu == PARTIAL_MISSING and s.toplam_maliyet is not None:
            bag = f"Bilinen kısım {_tl(s.toplam_maliyet)}; kalan miktar için maliyet katmanı yok"
        elif getattr(s, "kapsam", "urun") == "hizmet":
            bag = "Doğrulanmış hizmet maliyeti bağlantısı yok"
        else:
            bag = f"{s.maliyet_yontemi or 'FIFO'} maliyet katmanı bağlantısı yok"
        out.append({
            "kimlik": _satir_kimligi(s),
            "belge_turu": _belge_turu(s),
            "belge_no": s.belge_no or "",
            "belge_id": int(s.belge_id),
            "satir_id": s.satir_id,
            "tarih": s.tarih,
            "cari": s.cari_unvan or "",
            "urun": " — ".join(p for p in (s.urun_kodu, s.urun_adi) if p),
            "tutar": pay,
            "net": _q(s.net_satis),
            "neden": s.maliyet_kaynagi or s.maliyet_durumu or "Maliyet bulunamadı",
            "baglanti": bag,
            "kapsam": getattr(s, "kapsam", "urun"),
            "ac": {"modul": modul, "id": int(s.belge_id), "belge_no": s.belge_no or ""},
        })
    return out


def _satis_ozeti(bas: date, bit: date, yontem: str, sube_id: int | None, satirlar=None) -> dict[str, Any]:
    from database.satis_kar_analiz_service import SatisKarAnalizService

    filtre = _filtre(bas, bit, yontem, sube_id)
    if satirlar is None:
        satirlar = SatisKarAnalizService._satirlari_yukle(filtre)
    else:
        satirlar = [s for s in satirlar if bas <= s.tarih <= bit]
    ortak_hizmet = SIFIR
    if sube_id is not None:
        ortak_hizmet = _q(sum((_d(s.net_satis) for s in satirlar if getattr(s, "hizmet_faturasi", False)), SIFIR))
        satirlar = [s for s in satirlar if not getattr(s, "hizmet_faturasi", False)]
    sonuc = SatisKarAnalizService._derle(filtre, list(satirlar))
    o = sonuc.ozet
    eksikler = eksik_maliyet_kayitlari(sonuc.satirlar)
    urun_eksik = [e for e in eksikler if e["kapsam"] != "hizmet"]
    hizmet_eksik = [e for e in eksikler if e["kapsam"] == "hizmet"]
    return {
        "net_satis": _q(o.get("net_satis")),
        "brut_satis": _q(o.get("brut_satis")),
        "iskonto": _q(o.get("iskonto")),
        "iade_tutari": _q(o.get("iade_tutari")),
        "satis_maliyeti": _q(o.get("maliyet")),
        "brut_kar": _q(o.get("brut_kar")),
        "brut_marj": o.get("kar_marji"),
        "maliyetli_net": _q(o.get("maliyetli_net")),
        "bulunamayan_net": _q(o.get("bulunamayan_net")),
        "dogrulanmis_sifir_net": _q(o.get("dogrulanmis_sifir_net")),
        "kar_eksik": bool(o.get("kar_eksik")) or bool(urun_eksik),
        "hizmet_gelir": _q(o.get("hizmet_net")),
        "hizmet_maliyet": _q(o.get("hizmet_maliyet")),
        "hizmet_katki": _q(o.get("hizmet_katki")),
        "hizmet_eksik": _q(o.get("hizmet_bulunamayan")),
        "hizmet_eksik_adet": len(hizmet_eksik),
        "hesaplama_surum": o.get("hesaplama_surum"),
        "satirlar": list(sonuc.satirlar or []),
        "eksikler": eksikler,
        "ortak_hizmet": ortak_hizmet,
    }


def _gider_yeri(g: dict) -> str:
    if g.get("sonuc_yeri") == "F":
        return "finansman"
    if g.get("siniflandirilmamis") or (g.get("ana_grup_kod") or "") == "DIGER":
        return "diger_gider"
    return "faaliyet"


def _gelir_ozeti(bas: date, bit: date, yontem: str, satis: dict, *, kayitlar=None, sube_id=None) -> dict[str, Any]:
    from database.gelir_gider_kaynak import gelir_gider_ozeti
    from database.gelir_tablosu_detay import toplam_brut_kar_hesapla

    gg = gelir_gider_ozeti(bas, bit, kayitlar=kayitlar, sube_id=sube_id)
    diger = _q(sum((_q(g["net"]) for g in gg["gider_kayitlari"] if _gider_yeri(g) == "diger_gider"), SIFIR))
    diger -= sum((p["pay"] for p in gg["aktarim_paylari"] if p["sinifsiz"] and p["yer"] == "O"), SIFIR)
    diger = _q(diger)
    kar = toplam_brut_kar_hesapla(brut_kar=satis["brut_kar"], hizmet_katki=satis["hizmet_katki"],
                                  banka_faiz=gg["banka_gelir"], diger_gelir=gg["diger_gelir"],
                                  faaliyet=gg["O"], finansman=gg["F"])
    return {
        **gg,
        "faaliyet_gt": gg["O"],
        "faaliyet": _q(gg["O"] - diger),
        "finansman": gg["F"],
        "diger_gider": diger,
        "toplam_gider": gg["E"],
        "toplam_brut_kar": kar["toplam_brut_kar"],
        "yonetim_sonucu": kar["yonetim_sonucu"],
    }


def veri_kapsam_baslangici() -> tuple[date | None, str]:
    """Firmanın kayıtlı veri kapsamı başlangıcı: tanımlı dönem veya devir açılışı."""
    from sqlalchemy import func, select

    from database.database import get_session
    from database.kart_acilis import DAYANAK_DEVIR
    from database.models.cari import Cari
    from database.models.donem import Donem
    from database.models.stok import StokKarti

    adaylar: list[tuple[date, str]] = []
    with get_session() as session:
        ilk = session.scalar(select(func.min(Donem.baslangic_tarihi)))
        if ilk is not None:
            adaylar.append((ilk, "firma dönemi"))
        for model in (Cari, StokKarti):
            devir = session.scalar(select(func.min(model.kart_acilis_tarihi)).where(
                model.kart_acilis_dayanak == DAYANAK_DEVIR))
            if devir is not None:
                adaylar.append((devir.date() if isinstance(devir, datetime) else devir, "devir açılışı"))
    if not adaylar:
        return None, ""
    devirler = [a for a in adaylar if a[1] == "devir açılışı"]
    donemler = [a for a in adaylar if a[1] == "firma dönemi"]
    if devirler and donemler:
        return max(min(devirler), donemler[0])
    return min(adaylar)


def _donem_kapsam_uyarisi(hesap_bas: date, kapsam=None) -> str:
    if kapsam is None:
        kapsam = veri_kapsam_baslangici()
    ilk, neden = kapsam
    if ilk is not None and hesap_bas < ilk:
        return (f"Veri kapsamı {ilk:%d.%m.%Y} tarihinde başlıyor ({neden}). "
                f"{hesap_bas:%d.%m.%Y} ile bu tarih arasındaki hareketler kayıtlı değil; sıfır sayılmaz.")
    return ""


def donem_kaynagi(
    bas: date,
    bit: date,
    *,
    maliyet_yontemi: str = "FIFO",
    sube_id: int | None = None,
    _ortak: dict | None = None,
) -> dict[str, Any]:
    maliyet_zorunlu()
    kar_zorunlu()
    yontem = maliyet_yontemi or "FIFO"
    ortak = _ortak or {}
    t0 = time.perf_counter()
    satis = _satis_ozeti(bas, bit, yontem, sube_id, ortak.get("satis"))
    t1 = time.perf_counter()
    gelir = _gelir_ozeti(bas, bit, yontem, satis, kayitlar=ortak.get("gelir"), sube_id=sube_id)
    t2 = time.perf_counter()
    kapsam = _donem_kapsam_uyarisi(bas, ortak.get("kapsam"))
    belirsiz = gelir["belirsiz"]
    bagsiz = [p for p in gelir["aktarim_paylari"] if not p["bagli"]]
    kaynak = {
        **satis,
        "banka_gelir": gelir["banka_gelir"],
        "ek_gelir": gelir["diger_gelir"],
        "faaliyet": gelir["faaliyet"],
        "finansman": gelir["finansman"],
        "diger_gider": gelir["diger_gider"],
        "kapsam_sinirli": bool(kapsam) or sube_id is not None,
        "gelir_eksik": bool(belirsiz),
        "gider_eksik": bool(belirsiz) or bool(bagsiz),
        "gt_yonetim": gelir["yonetim_sonucu"],
        "gt_toplam_brut": gelir["toplam_brut_kar"],
        "gt_toplam_gider": gelir["toplam_gider"],
    }
    kurulan = tablo_satirlarini_kur(kaynak)
    h = kurulan["hucreler"]
    uyarilar: list[str] = []
    notlar: list[str] = []

    def uyar(metin: str, hucre_adlari) -> None:
        uyarilar.append(metin)
        for ad in hucre_adlari:
            _neden_ekle(h[ad], metin)

    sonuc_zinciri = ("sonuc", "sonuc_oran")
    if kapsam:
        uyar(kapsam, [k for k, _e, _t in SATIRLAR])
    if sube_id is not None:
        ortak_tutar = _q(gelir["ortak_tutar"] + satis["ortak_hizmet"])
        uyar(f"Tek şube görünümü sınırlı kapsamdır. Şubesi olmayan firma ortak gelir/gideri "
             f"({_tl(ortak_tutar)}) şubeye dağıtılmadı.",
             ("diger_gelir", "gider_oncesi", *_GIDER_SATIRLARI, "toplam_gider", *sonuc_zinciri))
    if satis["kar_eksik"]:
        adet = sum(1 for e in satis["eksikler"] if e["kapsam"] != "hizmet")
        uyar(f"{adet} satırın maliyeti çözülemedi. Maliyeti çözülemeyen net satış/iade "
             f"{_tl(satis['bulunamayan_net'])} brüt kâra katılmadı.",
             ("satis_maliyeti", "brut_kar", "gider_oncesi", *sonuc_zinciri))
    if satis["hizmet_eksik_adet"]:
        uyar(f"Maliyeti doğrulanamayan hizmet geliri {_tl(satis['hizmet_eksik'])} diğer gelire katılmadı.",
             ("diger_gelir", "gider_oncesi", *sonuc_zinciri))
    if belirsiz:
        uyar(f"{len(belirsiz)} hareketin gelir/gider niteliği veya tutarı doğrulanamadı "
             f"({_tl(sum((b['tutar'] for b in belirsiz), SIFIR))}); inceleme gerekiyor.",
             ("diger_gelir", "gider_oncesi", "toplam_gider", *sonuc_zinciri))
    if bagsiz:
        uyar(f"Maliyete aktarılan {_tl(sum((p['pay'] for p in bagsiz), SIFIR))} masrafın kaynak gideri "
             "bu dönemde bulunamadı.", ("faaliyet", "toplam_gider", *sonuc_zinciri))
    if (kurulan["gider_oncesi"], kurulan["toplam_gider"], kurulan["sonuc"]) != (
            gelir["toplam_brut_kar"], gelir["toplam_gider"], gelir["yonetim_sonucu"]):
        uyar("Gelir Tablosu ortak sonucu ile mutabakat farkı var.",
             ("gider_oncesi", "toplam_gider", *sonuc_zinciri))
    if gelir["siniflandirilmamis"]:
        notlar.append(f"Sınıflandırılmamış gider {_tl(gelir['siniflandirilmamis'])} Diğer Giderler içinde.")
    if uyarilar:
        kurulan["kismi"] = True
        h["sonuc_oran"]["tutar"] = None
        h["sonuc_oran"]["neden"] = "Kısmi veri nedeniyle tam dönem yüzdesi hesaplanmaz. " + uyarilar[0]
    return {
        "baslangic": bas,
        "bitis": bit,
        "kaynak": kaynak,
        "satir": kurulan,
        "uyarilar": uyarilar,
        "notlar": notlar,
        "gelir": gelir,
        "durum": "kismi" if kurulan["kismi"] else "hazir",
        "sure": {"satis": t1 - t0, "gelir": t2 - t1},
    }


_onbellek_kilit = threading.Lock()
_satis_onbellek: dict[tuple, list] = {}
_tablo_onbellek: dict[tuple, dict] = {}


def onbellegi_temizle() -> None:
    with _onbellek_kilit:
        _satis_onbellek.clear()
        _tablo_onbellek.clear()


def _satis_satirlari(bas, bit, yontem, sube_id, imza, kapsam_kimligi):
    from database.satis_kar_analiz_service import SatisKarAnalizService

    anahtar = (kapsam_kimligi, bas, bit, yontem, sube_id, imza)
    with _onbellek_kilit:
        hazir = _satis_onbellek.get(anahtar)
    if hazir is not None:
        return hazir, True
    satirlar = SatisKarAnalizService._satirlari_yukle(_filtre(bas, bit, yontem, sube_id))
    with _onbellek_kilit:
        _satis_onbellek.clear()
        _satis_onbellek[anahtar] = satirlar
    return satirlar, False


def _hata_donemi(d: dict, hata: BaseException) -> dict[str, Any]:
    from database.giris_ozet_service import _kullanici_hata_mesaji

    neden = _kullanici_hata_mesaji(hata)
    hucreler = {k: {"tutar": None, "tur": t, "kismi": False, "hata": True, "neden": neden,
                    "nedenler": [neden]} for k, _e, t in SATIRLAR}
    return {**d, "baslangic": d["hesap_baslangic"], "bitis": d["hesap_bitis"], "kaynak": {},
            "satir": {"hucreler": hucreler, "kismi": False}, "uyarilar": [neden], "notlar": [],
            "gelir": {}, "durum": "hata", "takvim": aralik_tr(d["takvim_baslangic"], d["takvim_bitis"])}


def kar_zarar_tablosu(
    rapor_tarihi: date,
    *,
    maliyet_yontemi: str = "FIFO",
    sube_id: int | None = None,
    ilerleme: Callable[[dict], None] | None = None,
    iptal: Callable[[], bool] | None = None,
    onbellek: bool = True,
) -> dict[str, Any]:
    from database.gelir_gider_kaynak import gelir_gider_yukle
    from database.kar_zarar_izleme import kar_zarar_imzasi
    from database.rapor_service import MALIYET_YONTEMLERI_RAPOR

    maliyet_zorunlu()
    kar_zorunlu()
    yontem = maliyet_yontemi or "FIFO"
    if yontem not in MALIYET_YONTEMLERI_RAPOR:
        raise ValueError(f"Desteklenmeyen maliyet yöntemi: {yontem}")
    kimlik = oturum_kapsami()
    t0 = time.perf_counter()

    def kontrol():
        if iptal is not None and iptal():
            raise IptalEdildi()

    tanimlar = list(alti_donem(rapor_tarihi))
    bas = min(d["hesap_baslangic"] for d in tanimlar)
    bit = max(d["hesap_bitis"] for d in tanimlar)
    for deneme in range(2):
        imza = kar_zarar_imzasi()
        anahtar = (kimlik, rapor_tarihi, yontem, sube_id, imza)
        if onbellek:
            with _onbellek_kilit:
                hazir = _tablo_onbellek.get(anahtar)
            if hazir is not None:
                _LOG.info("Kâr/zarar önbellekten %.2f sn", time.perf_counter() - t0)
                return {**hazir, "onbellekten": True, "sure": {"toplam": time.perf_counter() - t0}}
        kontrol()
        t1 = time.perf_counter()
        satis_satir, satis_hazir = _satis_satirlari(bas, bit, yontem, sube_id, imza[0], kimlik)
        t2 = time.perf_counter()
        kontrol()
        gelir_kayit = gelir_gider_yukle(bas, bit)
        t3 = time.perf_counter()
        ortak = {"satis": satis_satir, "gelir": gelir_kayit, "kapsam": veri_kapsam_baslangici()}
        donemler = []
        for d in tanimlar:
            kontrol()
            try:
                paket = donem_kaynagi(d["hesap_baslangic"], d["hesap_bitis"], maliyet_yontemi=yontem,
                                      sube_id=sube_id, _ortak=ortak)
                donem = {**d, **paket, "takvim": aralik_tr(d["takvim_baslangic"], d["takvim_bitis"])}
            except Exception as hata:  # noqa: BLE001 — tek dönem hatası diğerlerini gizlemez
                _LOG.exception("Kâr/zarar dönemi hesaplanamadı: %s", d["anahtar"])
                donem = _hata_donemi(d, hata)
            donemler.append(donem)
            if ilerleme is not None:
                ilerleme(donem)
        t4 = time.perf_counter()
        son_imza = kar_zarar_imzasi()
        tutarli = son_imza == imza
        if tutarli:
            break
        _LOG.info("Kâr/zarar hesabı sırasında kaynak değişti (deneme %s)", deneme + 1)
    if oturum_kapsami() != kimlik:
        raise IptalEdildi()
    eksik: dict[tuple, dict] = {}
    for d in donemler:
        for e in d["kaynak"].get("eksikler") or []:
            kayit = eksik.setdefault(e["kimlik"], {**e, "donemler": []})
            kayit["donemler"].append(d["anahtar"])
    hatali = [d["anahtar"] for d in donemler if d["durum"] == "hata"]
    sure = {"imza": t1 - t0, "satis": t2 - t1, "gelir_gider": t3 - t2, "donemler": t4 - t3,
            "toplam": time.perf_counter() - t0, "satis_onbellek": satis_hazir}
    _LOG.info("Kâr/zarar süreleri: %s", {k: round(v, 2) if isinstance(v, float) else v for k, v in sure.items()})
    tablo = {
        "rapor_tarihi": rapor_tarihi,
        "maliyet_yontemi": yontem,
        "para_birimi": "TL",
        "sube_id": sube_id,
        "donemler": donemler,
        "satirlar": SATIRLAR,
        "hesap_zamani": datetime.now(),
        "kaynak_brut": "Satış Kâr Analizi",
        "kaynak_gelir": "Gelir Tablosu",
        "eksik_maliyet": sorted(eksik.values(), key=lambda e: (e["tarih"], e["belge_no"], e["satir_id"] or 0)),
        "hatali_donemler": hatali,
        "tutarli": tutarli,
        "imza": imza,
        "kimlik": kimlik,
        "kapsam": ortak["kapsam"],
        "sure": sure,
        "onbellekten": False,
    }
    if tutarli and not hatali:
        with _onbellek_kilit:
            _tablo_onbellek.clear()
            _tablo_onbellek[anahtar] = tablo
    return tablo


def _kayit_satiri(r: dict, *, tutar=None, tur=None) -> dict[str, Any]:
    return {
        "belge_turu": tur or r.get("evrak_turu") or "",
        "belge_no": r.get("belge_no") or "",
        "tarih": r.get("tarih"),
        "cari": "" if r.get("cari_banka") in (None, "—") else r.get("cari_banka"),
        "hesap": r.get("hesap") or "",
        "aciklama": r.get("aciklama") or "",
        "tutar": _q(r.get("katki") if tutar is None else tutar),
        "ac": r.get("ac"),
    }


def _satis_satiri(s, tutar) -> dict[str, Any]:
    return {
        "belge_turu": _belge_turu(s), "belge_no": s.belge_no or "", "tarih": s.tarih,
        "cari": s.cari_unvan or "", "hesap": " — ".join(p for p in (s.urun_kodu, s.urun_adi) if p),
        "aciklama": s.maliyet_kaynagi or "", "tutar": None if tutar is None else _q(tutar),
        "ac": {"modul": _belge_modulu(s), "id": int(s.belge_id), "belge_no": s.belge_no or ""},
        "satir_id": getattr(s, "satir_id", None),
    }


def _gelir_satirlari(donem) -> list[dict[str, Any]]:
    kaynak, gelir = donem["kaynak"], donem["gelir"]
    out = []
    for s in kaynak.get("satirlar") or []:
        if getattr(s, "kapsam", "urun") != "hizmet":
            continue
        if _eksik_pay(s) is not None:
            r = _satis_satiri(s, None)
            r["aciklama"] = f"Belirsiz hizmet geliri {_tl(s.net_satis)}; katkıya alınmadı"
        else:
            r = _satis_satiri(s, s.brut_kar)
            r["aciklama"] = (f"Brüt hizmet {_tl(s.net_satis)} − maliyet {_tl(s.toplam_maliyet)} "
                             f"= net katkı {_tl(s.brut_kar)}")
        out.append(r)
    for r in list(gelir.get("banka_kayitlari") or []) + list(gelir.get("diger_gelir_kayitlari") or []):
        out.append(_kayit_satiri(r, tutar=r["tl"], tur=r.get("gelir_turu") or r.get("evrak_turu")))
    return out


def _gider_satirlari(donem, yer: str | None = None) -> list[dict[str, Any]]:
    from database.gelir_tablosu_detay import _gider_kaydi

    gelir = donem["gelir"]
    out = []
    for g in gelir.get("gider_kayitlari") or []:
        y = _gider_yeri(g)
        if yer and y != yer:
            continue
        r = _kayit_satiri(_gider_kaydi(g))
        if g.get("siniflandirilmamis"):
            r["belge_turu"] = "Sınıflandırılmamış gider"
        r["aciklama"] = g.get("ana_grup_ad") or ""
        out.append(r)
    for p in gelir.get("aktarim_paylari") or []:
        y = "finansman" if p["yer"] == "F" else ("diger_gider" if p["sinifsiz"] else "faaliyet")
        if yer and y != yer:
            continue
        out.append({"belge_turu": "Maliyete aktarılan pay", "belge_no": p["belge_no"], "tarih": p["tarih"],
                    "cari": p.get("kaynak_no") or "", "hesap": p.get("hesap") or "Stok / SMM",
                    "aciklama": "Maliyete aktarılan bileşen dönem giderinden düşüldü",
                    "tutar": _q(-p["pay"]), "ac": None})
    return out


def _bilesen(ad: str, tutar) -> dict[str, Any]:
    return {"belge_turu": "Hesap bileşeni", "belge_no": "", "tarih": None, "cari": "", "hesap": ad,
            "aciklama": "", "tutar": _q(tutar), "ac": None}


def hucre_ayrinti(tablo: dict[str, Any], satir_anahtar: str, donem_anahtar: str) -> dict[str, Any]:
    maliyet_zorunlu()
    kar_zorunlu()
    if tablo.get("kimlik") is not None and tablo["kimlik"] != oturum_kapsami():
        raise PermissionError("Oturum kapsamı değişti; raporu yenileyin.")
    donem = next(d for d in tablo["donemler"] if d["anahtar"] == donem_anahtar)
    h = donem["satir"]["hucreler"]
    hucre = h[satir_anahtar]
    kaynak = donem["kaynak"]
    satirlar: list[dict[str, Any]] = []
    bilesenler: list[dict[str, Any]] = []
    bilgi: list[str] = []
    if donem.get("durum") != "hata":
        urun = [s for s in kaynak.get("satirlar") or [] if getattr(s, "kapsam", "urun") != "hizmet"]
        if satir_anahtar == "net_satis":
            satirlar = [_satis_satiri(s, s.net_satis) for s in urun]
            satis_brut = sum((_d(s.brut_satis) for s in urun if s.belge_turu != "IADE"), SIFIR)
            iskonto = sum((_d(s.iskonto) for s in urun if s.belge_turu != "IADE"), SIFIR)
            iade = sum((_d(s.net_satis) for s in urun if s.belge_turu == "IADE"), SIFIR)
            duzeltme = _q(kaynak["net_satis"]) - _q(satis_brut) + _q(iskonto) - _q(iade)
            bilesenler = [_bilesen("Brüt ürün satışları", satis_brut), _bilesen("Satış iskontoları", -iskonto),
                          _bilesen("Satış iadeleri", iade)]
            if duzeltme:
                bilesenler.append(_bilesen("Belge geneli indirim/masraf/yuvarlama", duzeltme))
        elif satir_anahtar == "satis_maliyeti":
            for s in urun:
                eksik = _eksik_pay(s)
                r = _satis_satiri(s, s.toplam_maliyet if (eksik is None or s.brut_kar is not None) else None)
                if eksik is not None:
                    r["aciklama"] = f"Çözülemeyen net {_tl(eksik)} · {s.maliyet_kaynagi}"
                satirlar.append(r)
        elif satir_anahtar == "brut_kar":
            satirlar = [_satis_satiri(s, s.brut_kar) for s in urun]
            bilesenler = [_bilesen("Maliyeti doğrulanmış net satış", kaynak["maliyetli_net"]),
                          _bilesen("Satışların maliyeti", -kaynak["satis_maliyeti"])]
            if kaynak.get("kar_eksik"):
                bilgi.append(f"Tam kapsam net satış {_tl(kaynak['net_satis'])}; maliyeti çözülemeyen net "
                             f"satış/iade {_tl(kaynak['bulunamayan_net'])} bu kârın dışındadır.")
            if kaynak.get("brut_marj") is not None:
                bilgi.append(f"Ürün brüt kâr marjı (doğrulanmış net satış üzerinden): %{kaynak['brut_marj']}")
        elif satir_anahtar == "diger_gelir":
            satirlar = _gelir_satirlari(donem)
            if kaynak.get("hizmet_gelir"):
                bilgi.append(f"Hizmet: brüt {_tl(kaynak['hizmet_gelir'])}, maliyet {_tl(kaynak['hizmet_maliyet'])}, "
                             f"net katkı {_tl(kaynak['hizmet_katki'])}.")
        elif satir_anahtar in _GIDER_SATIRLARI:
            satirlar = _gider_satirlari(donem, satir_anahtar)
        elif satir_anahtar == "toplam_gider":
            satirlar = _gider_satirlari(donem)
            bilesenler = [_bilesen(SATIR_ADI[k], h[k]["tutar"]) for k in _GIDER_SATIRLARI]
        elif satir_anahtar == "gider_oncesi":
            bilesenler = [_bilesen("Ürün brüt kârı", h["brut_kar"]["tutar"]),
                          _bilesen("Diğer gelirler — net katkı", h["diger_gelir"]["tutar"])]
        elif satir_anahtar == "sonuc":
            bilesenler = [_bilesen("Giderler öncesi kâr", h["gider_oncesi"]["tutar"]),
                          _bilesen("Toplam dönem giderleri", -h["toplam_gider"]["tutar"])]
        elif satir_anahtar == "sonuc_oran":
            bilgi.append(f"Vergi öncesi sonuç {_tl(h['sonuc']['tutar'])} / ürün net satışları "
                         f"{_tl(h['net_satis']['tutar'])} × 100.")
        if satir_anahtar in ("diger_gelir", "toplam_gider", "sonuc"):
            for b in donem["gelir"].get("belirsiz") or []:
                bilgi.append(f"İnceleme: {b['evrak_turu']} {b['belge_no']} · {b['hesap']} · "
                             f"{_tl(b['tutar'])} · {b['neden']}")
        if satir_anahtar in ("diger_gider", "toplam_gider"):
            bilgi.extend(donem.get("notlar") or [])
    formul = {
        "net_satis": "Brüt ürün satışları − iskontolar − satış iadeleri (KDV hariç).",
        "satis_maliyeti": "Satış Kâr Analizi'nin seçili yöntemle hesapladığı satış maliyeti.",
        "brut_kar": "Maliyeti doğrulanmış net satış − satışların maliyeti.",
        "diger_gelir": "Ürün brüt kârı dışındaki doğrulanmış gelir ve net katkılar.",
        "gider_oncesi": "Ürün brüt kârı + diğer gelirler net katkısı.",
        "faaliyet": "İşletme, personel, araç ve diğer faaliyet giderleri.",
        "finansman": "Finansman sınıfındaki giderler.",
        "diger_gider": "Diğer ve sınıflandırılmamış giderler.",
        "toplam_gider": "Faaliyet + finansman + diğer giderler. Satış maliyeti bu toplamın dışındadır.",
        "sonuc": "Giderler öncesi kâr − toplam dönem giderleri. Vergi hesaplanmamıştır.",
        "sonuc_oran": hucre.get("neden") or "Vergi öncesi sonuç / KDV hariç ürün net satışları × 100.",
    }.get(satir_anahtar, "")
    satirlar.sort(key=lambda r: (r.get("tarih") or date.min, r.get("belge_no") or ""))
    toplam = _q(sum((r["tutar"] for r in satirlar if r["tutar"] is not None), SIFIR)) if satirlar else None
    if toplam is None and bilesenler:
        toplam = _q(sum((b["tutar"] for b in bilesenler), SIFIR))
    return {
        "satir": satir_anahtar,
        "donem": donem_anahtar,
        "baslik": f"{SATIR_ADI[satir_anahtar]} · {donem['baslik']}",
        "baslangic": donem["hesap_baslangic"],
        "bitis": donem["hesap_bitis"],
        "hucre": hucre,
        "satirlar": satirlar,
        "bilesenler": bilesenler,
        "toplam": toplam,
        "formul": formul,
        "bilgi": bilgi,
        "uyarilar": list(hucre.get("nedenler") or ([hucre["neden"]] if hucre.get("neden") else [])),
    }


def ayrinti_saatleri(satirlar: list[dict[str, Any]]) -> dict[int, str]:
    """Ayrıntı satır sırası → gerçek işlem saati. Salt okunur."""
    from sqlalchemy import select

    from database.database import get_session
    from database.models.finans import BankaBorcAlacakDekont, GelirFisi, GiderFisi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi
    from database.models.sarf_tuketim import SarfTuketimFisi
    from database.olay_zaman_service import olay_zamanlari

    from database.models.cari import CariIslem

    modeller = {"cari_dekont": CariIslem, "sarf_tuketim": SarfTuketimFisi, "satis_fatura": SatisFaturasi, "satis_iade": SatisIadeFaturasi, "hizmet_fatura": HizmetFaturasi,
                "gider_fis": GiderFisi, "gelir_fis": GelirFisi, "banka_dekont": BankaBorcAlacakDekont}
    gruplar: dict[str, set[int]] = {}
    for r in satirlar:
        ac = r.get("ac") or {}
        if ac.get("modul") in modeller and ac.get("id"):
            gruplar.setdefault(ac["modul"], set()).add(int(ac["id"]))
    saat: dict[tuple, str] = {}
    with get_session() as session:
        for modul, ids in gruplar.items():
            model = modeller[modul]
            liste = sorted(ids)
            for i in range(0, len(liste), 800):
                kayitlar = session.scalars(select(model).where(model.id.in_(liste[i:i + 800]))).all()
                for kid, z in olay_zamanlari(session, model.__tablename__, kayitlar).items():
                    if z.get("islem_saati"):
                        saat[(modul, kid)] = z["islem_saati"]
    out = {}
    for i, r in enumerate(satirlar):
        ac = r.get("ac") or {}
        s = saat.get((ac.get("modul"), ac.get("id")))
        if s:
            out[i] = s
    return out
