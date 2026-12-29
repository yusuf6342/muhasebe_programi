"""Kâr/Zarar tablosu — Satış Kâr Analizi ve Gelir Tablosu ortak kaynağı.

Ürün net satış, maliyet ve brüt kâr Satış Kâr Analizi özetinden alınır.
Diğer gelir ve dönem giderleri Gelir Tablosu özetinden alınır.
Toplam brüt kâr ikinci gelir sayılmaz. Gider bir kez düşülür.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from database.access import kar_zorunlu, maliyet_zorunlu
from database.rapor_donem import alti_donem, aralik_tr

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

_VURGU = {"brut_kar", "gider_oncesi", "toplam_gider", "sonuc"}


def _d(v) -> Decimal:
    if v is None:
        return SIFIR
    if isinstance(v, Decimal):
        return v
    return Decimal(str(v))


def _q(v) -> Decimal:
    return _d(v).quantize(_Q, rounding=ROUND_HALF_UP)


def gider_gosterim_tutari(net_gider) -> Decimal:
    """Kaynak net gider E ise ekran etkisi -E. İade E'yi eksi yapmışsa etki artıdır."""
    return _q(-_d(net_gider))


def tablo_satirlarini_kur(kaynak: dict[str, Any]) -> dict[str, Any]:
    """Tek dönem kaynak özetinden tablo satırları. İkinci kâr motoru yoktur."""
    net = _q(kaynak.get("net_satis"))
    maliyet = _q(kaynak.get("satis_maliyeti"))
    brut = _q(kaynak.get("brut_kar"))
    hizmet_katki = _q(kaynak.get("hizmet_katki"))
    hizmet_gelir = _q(kaynak.get("hizmet_gelir"))
    hizmet_eksik = _q(kaynak.get("hizmet_eksik"))
    banka = _q(kaynak.get("banka_gelir"))
    diger_gelir = _q(hizmet_katki + banka)
    faaliyet = _q(kaynak.get("faaliyet"))
    finansman = _q(kaynak.get("finansman"))
    diger_gider = _q(kaynak.get("diger_gider"))
    toplam_gider = _q(faaliyet + finansman + diger_gider)
    gider_oncesi = _q(brut + diger_gelir)
    sonuc = _q(gider_oncesi - toplam_gider)
    kar_eksik = bool(kaynak.get("kar_eksik"))
    hizmet_belirsiz = hizmet_eksik != 0
    kismi = kar_eksik or hizmet_belirsiz or bool(kaynak.get("kapsam_sinirli"))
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
        "brut_kar": {
            "tutar": brut,
            "tur": "kar",
            "kismi": kar_eksik,
            "brut_marj": brut_marj,
        },
        "diger_gelir": {
            "tutar": diger_gelir,
            "tur": "tutar",
            "kismi": hizmet_belirsiz,
            "hizmet_gelir": hizmet_gelir,
            "hizmet_katki": hizmet_katki,
            "hizmet_eksik": hizmet_eksik,
            "banka_gelir": banka,
        },
        "gider_oncesi": {"tutar": gider_oncesi, "tur": "kar", "kismi": kismi},
        "faaliyet": {"tutar": faaliyet, "tur": "gider", "kismi": False},
        "finansman": {"tutar": finansman, "tur": "gider", "kismi": False},
        "diger_gider": {"tutar": diger_gider, "tur": "gider", "kismi": False},
        "toplam_gider": {"tutar": toplam_gider, "tur": "gider", "kismi": False},
        "sonuc": {"tutar": sonuc, "tur": "sonuc", "kismi": kismi},
        "sonuc_oran": {
            "tutar": oran,
            "tur": "oran",
            "kismi": kismi or oran is None,
            "neden": oran_neden,
        },
    }
    return {
        "hucreler": hucreler,
        "kismi": kismi,
        "gider_oncesi": gider_oncesi,
        "toplam_gider": toplam_gider,
        "sonuc": sonuc,
        "diger_gelir": diger_gelir,
    }


def _satis_ozeti(bas: date, bit: date, yontem: str, sube_id: int | None) -> dict[str, Any]:
    from database.satis_kar_analiz_service import KarAnalizFiltre, SatisKarAnalizService

    filtre = KarAnalizFiltre(
        baslangic=bas,
        bitis=bit,
        maliyet_yontemi=yontem,
        iadeleri_dahil=True,
        karlilik="tumu",
        sube_id=sube_id,
    )
    sonuc = SatisKarAnalizService.analiz(filtre)
    o = sonuc.ozet
    return {
        "net_satis": _q(o.get("net_satis")),
        "brut_satis": _q(o.get("brut_satis")),
        "iskonto": _q(o.get("iskonto")),
        "iade_tutari": _q(o.get("iade_tutari")),
        "satis_maliyeti": _q(o.get("maliyet")),
        "brut_kar": _q(o.get("brut_kar")),
        "brut_marj": o.get("kar_marji"),
        "maliyetli_net": _q(o.get("maliyetli_net")),
        "bulunamayan_net": _q(o.get("bulunamayan_net") or o.get("sifir_satis")),
        "dogrulanmis_sifir_net": _q(o.get("dogrulanmis_sifir_net")),
        "kar_eksik": bool(o.get("kar_eksik")),
        "hizmet_gelir": _q(o.get("hizmet_gelir") or o.get("hizmet_net")),
        "hizmet_maliyet": _q(o.get("hizmet_maliyet")),
        "hizmet_katki": _q(o.get("hizmet_katki")),
        "hizmet_eksik": _q(o.get("hizmet_bulunamayan")),
        "hesaplama_surum": o.get("hesaplama_surum"),
        "satirlar": list(sonuc.satirlar or []),
    }


def _gelir_ozeti(bas: date, bit: date, yontem: str) -> dict[str, Any]:
    from database.rapor_service import RaporService

    gt = RaporService.gelir_tablosu(bas, bit, maliyet_yontemi=yontem)
    oz = gt["ozet"]
    sinifsiz = _q(oz.get("siniflandirilmamis") or 0)
    # Gelir tablosu özetinde sınıflandırılmamış ayrıca yoksa satır kaynağından al.
    if "siniflandirilmamis" not in oz:
        sinifsiz = SIFIR
        for s in gt.get("satirlar") or []:
            if (s.get("kaynak") or "").startswith("grup:SINIFSIZ"):
                sinifsiz += _q(s.get("tutar"))
    faaliyet_gt = _q(oz.get("faaliyet_gider"))
    finansman = _q(oz.get("finansman_gider"))
    diger = sinifsiz
    faaliyet = _q(faaliyet_gt - diger)
    return {
        "gt": gt,
        "net_satislar": _q(oz.get("net_satislar")),
        "smm": _q(oz.get("smm")),
        "brut_kar": _q(oz.get("brut_kar")),
        "hizmet_gelir": _q(oz.get("hizmet_gelir")),
        "hizmet_katki": _q(oz.get("hizmet_katki")),
        "hizmet_eksik": _q(oz.get("hizmet_eksik")),
        "banka_gelir": _q(oz.get("banka_faiz_geliri")),
        "toplam_brut_kar": _q(oz.get("toplam_brut_kar")),
        "faaliyet_gt": faaliyet_gt,
        "faaliyet": faaliyet,
        "finansman": finansman,
        "diger_gider": diger,
        "toplam_gider": _q(oz.get("toplam_giderler")),
        "yonetim_sonucu": _q(oz.get("yonetim_sonucu")),
        "kar_eksik": bool(oz.get("kar_eksik")),
        "gruplar": (gt.get("satirlar") and oz) or {},
    }


def _donem_kapsam_uyarisi(hesap_bas: date) -> str:
    from sqlalchemy import func, select

    from database.database import get_session
    from database.models.donem import Donem

    try:
        with get_session() as session:
            ilk = session.scalar(select(func.min(Donem.baslangic_tarihi)))
    except Exception:  # noqa: BLE001 — dönem tablosu yoksa kapsam uydurulmaz
        return ""
    if ilk is not None and hesap_bas < ilk:
        return (
            f"Hesap aralığı {hesap_bas.strftime('%d.%m.%Y')} bu firmanın ilk döneminden önce. "
            "Eksik kapsam sıfır sonuç sayılmaz."
        )
    return ""


def donem_kaynagi(
    bas: date,
    bit: date,
    *,
    maliyet_yontemi: str = "FIFO",
    sube_id: int | None = None,
) -> dict[str, Any]:
    maliyet_zorunlu()
    kar_zorunlu()
    yontem = maliyet_yontemi or "FIFO"
    satis = _satis_ozeti(bas, bit, yontem, sube_id)
    uyarilar: list[str] = []
    kapsam = _donem_kapsam_uyarisi(bas)
    if kapsam:
        uyarilar.append(kapsam)
    if sube_id is not None:
        uyarilar.append(
            "Tek şube görünümünde ürün satışı şube kapsamındadır. "
            "Gelir Tablosu gelir ve giderleri şube dağıtımı olmadığı için firma genelidir; "
            "şube sonucu sınırlı kapsamdır."
        )
    gelir = _gelir_ozeti(bas, bit, yontem)
    if sube_id is None:
        if satis["net_satis"] != gelir["net_satislar"] or satis["brut_kar"] != gelir["brut_kar"]:
            uyarilar.append(
                "Satış Kâr Analizi ile Gelir Tablosu net satış veya brüt kârı ayrıştı. "
                "Sonuç kesin gösterilmez."
            )
        if satis["satis_maliyeti"] != gelir["smm"]:
            uyarilar.append("Satış maliyeti kaynakları ayrıştı. Sonuç kesin gösterilmez.")
    if satis["kar_eksik"]:
        uyarilar.append(
            "Maliyeti bulunamayan satış kesin brüt kâra dahil edilmedi. "
            f"Eksik net satış {satis['bulunamayan_net']} TL."
        )
    if satis["hizmet_eksik"]:
        uyarilar.append(
            "Maliyeti doğrulanamayan hizmet kesin diğer gelire katılmadı. "
            f"Belirsiz hizmet {satis['hizmet_eksik']} TL."
        )
    kaynak = {
        **satis,
        "banka_gelir": gelir["banka_gelir"],
        "faaliyet": gelir["faaliyet"],
        "finansman": gelir["finansman"],
        "diger_gider": gelir["diger_gider"],
        "kapsam_sinirli": bool(uyarilar) and (sube_id is not None or bool(kapsam)),
        "gt_yonetim": gelir["yonetim_sonucu"],
        "gt_toplam_brut": gelir["toplam_brut_kar"],
        "gt_toplam_gider": gelir["toplam_gider"],
    }
    # Diğer gelir: ürün brütü ve toplam brüt kâr satırı eklenmez.
    kurulan = tablo_satirlarini_kur(kaynak)
    if sube_id is None and not satis["kar_eksik"] and not satis["hizmet_eksik"]:
        if kurulan["gider_oncesi"] != gelir["toplam_brut_kar"]:
            uyarilar.append("Giderler öncesi kâr, Gelir Tablosu toplam brüt kârı ile mutabık değil.")
        if kurulan["toplam_gider"] != gelir["toplam_gider"]:
            uyarilar.append("Toplam dönem gideri, Gelir Tablosu gider toplamı ile mutabık değil.")
        if kurulan["sonuc"] != gelir["yonetim_sonucu"]:
            uyarilar.append("Vergi öncesi sonuç, Gelir Tablosu yönetim sonucu ile mutabık değil.")
    if uyarilar:
        kurulan["hucreler"]["sonuc"]["kismi"] = True
        kurulan["hucreler"]["gider_oncesi"]["kismi"] = True
        kurulan["hucreler"]["sonuc_oran"]["tutar"] = None
        kurulan["hucreler"]["sonuc_oran"]["neden"] = uyarilar[0]
        kurulan["kismi"] = True
    return {
        "baslangic": bas,
        "bitis": bit,
        "kaynak": kaynak,
        "satir": kurulan,
        "uyarilar": uyarilar,
        "gelir": gelir,
    }


def kar_zarar_tablosu(
    rapor_tarihi: date,
    *,
    maliyet_yontemi: str = "FIFO",
    sube_id: int | None = None,
) -> dict[str, Any]:
    maliyet_zorunlu()
    kar_zorunlu()
    donemler = []
    for d in alti_donem(rapor_tarihi):
        paket = donem_kaynagi(
            d["hesap_baslangic"],
            d["hesap_bitis"],
            maliyet_yontemi=maliyet_yontemi,
            sube_id=sube_id,
        )
        donemler.append({**d, **paket, "takvim": aralik_tr(d["takvim_baslangic"], d["takvim_bitis"])})
    return {
        "rapor_tarihi": rapor_tarihi,
        "maliyet_yontemi": maliyet_yontemi or "FIFO",
        "para_birimi": "TL",
        "sube_id": sube_id,
        "donemler": donemler,
        "satirlar": SATIRLAR,
        "hesap_zamani": datetime.now(),
        "kaynak_brut": "Satış Kâr Analizi",
        "kaynak_gelir": "Gelir Tablosu",
    }


def hucre_ayrinti(tablo: dict[str, Any], satir_anahtar: str, donem_anahtar: str) -> dict[str, Any]:
    donem = next(d for d in tablo["donemler"] if d["anahtar"] == donem_anahtar)
    hucre = donem["satir"]["hucreler"][satir_anahtar]
    kaynak = donem["kaynak"]
    satirlar: list[dict[str, Any]] = []
    if satir_anahtar in ("net_satis", "satis_maliyeti", "brut_kar"):
        for s in kaynak.get("satirlar") or []:
            if getattr(s, "kapsam", "urun") == "hizmet":
                continue
            satirlar.append(
                {
                    "belge_turu": getattr(s, "belge_turu", ""),
                    "belge_no": getattr(s, "belge_no", ""),
                    "tarih": getattr(s, "tarih", None),
                    "cari": getattr(s, "cari_unvan", "") or "",
                    "urun": getattr(s, "urun_adi", "") or getattr(s, "urun_kodu", ""),
                    "net": getattr(s, "net_satis", None),
                    "maliyet": getattr(s, "toplam_maliyet", None),
                    "kar": getattr(s, "brut_kar", None),
                }
            )
    elif satir_anahtar == "diger_gelir":
        satirlar.append(
            {
                "belge_turu": "Hizmet katkısı",
                "belge_no": "",
                "aciklama": (
                    f"Brüt hizmet {kaynak.get('hizmet_gelir')} · "
                    f"maliyet {kaynak.get('hizmet_maliyet')} · "
                    f"net katkı {kaynak.get('hizmet_katki')}"
                ),
                "tutar": kaynak.get("hizmet_katki"),
            }
        )
        satirlar.append(
            {
                "belge_turu": "Banka geliri",
                "belge_no": "",
                "aciklama": "Faiz ve diğer banka gelirleri",
                "tutar": kaynak.get("banka_gelir"),
            }
        )
        if kaynak.get("hizmet_eksik"):
            satirlar.append(
                {
                    "belge_turu": "Belirsiz hizmet",
                    "belge_no": "",
                    "aciklama": "Maliyeti doğrulanamadı; kesin katkıya alınmadı",
                    "tutar": kaynak.get("hizmet_eksik"),
                }
            )
    else:
        gelir = donem.get("gelir") or {}
        gt = gelir.get("gt") or {}
        for s in gt.get("satirlar") or []:
            kaynak_kod = s.get("kaynak") or ""
            if satir_anahtar in ("faaliyet", "toplam_gider", "sonuc", "gider_oncesi") and (
                kaynak_kod.startswith("grup:") or kaynak_kod.startswith("alt:")
            ):
                if kaynak_kod.startswith("grup:SINIFSIZ"):
                    continue
                if s.get("seviye") == "alt":
                    continue
                satirlar.append(
                    {
                        "belge_turu": "Gider grubu",
                        "belge_no": "",
                        "aciklama": s.get("etiket"),
                        "tutar": s.get("tutar"),
                    }
                )
            elif satir_anahtar in ("finansman", "toplam_gider", "sonuc") and kaynak_kod.startswith("finans:"):
                satirlar.append(
                    {
                        "belge_turu": "Finansman",
                        "belge_no": "",
                        "aciklama": s.get("etiket"),
                        "tutar": s.get("tutar"),
                    }
                )
            elif satir_anahtar in ("diger_gider", "toplam_gider", "sonuc") and kaynak_kod.startswith(
                "grup:SINIFSIZ"
            ):
                satirlar.append(
                    {
                        "belge_turu": "Sınıflandırılmamış gider",
                        "belge_no": "",
                        "aciklama": s.get("etiket"),
                        "tutar": s.get("tutar"),
                    }
                )
        if satir_anahtar in ("brut_kar", "gider_oncesi", "sonuc", "toplam_gider"):
            pass
    formül = {
        "brut_kar": "Net satış (maliyeti bilinen kapsam) − satışların maliyeti; tutar Satış Kâr Analizi kaynağındandır.",
        "gider_oncesi": "Ürün brüt kârı + diğer gelirler net katkısı. Toplam brüt kâr ayrıca eklenmez.",
        "toplam_gider": "Faaliyet + finansman + diğer giderler. Satış maliyeti bu toplamın dışındadır.",
        "sonuc": "Giderler öncesi kâr − toplam dönem giderleri. Vergi hesaplanmamıştır.",
        "sonuc_oran": hucre.get("neden")
        or "Vergi öncesi sonuç / KDV hariç ürün net satışları × 100.",
    }.get(satir_anahtar, "")
    return {
        "satir": satir_anahtar,
        "donem": donem_anahtar,
        "baslangic": donem["hesap_baslangic"],
        "bitis": donem["hesap_bitis"],
        "hucre": hucre,
        "satirlar": satirlar,
        "formul": formül,
        "uyarilar": donem.get("uyarilar") or [],
    }
