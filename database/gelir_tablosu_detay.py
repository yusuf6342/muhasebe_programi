"""Gelir tablosu ara toplamı ve kalem evrak detayı.

Brüt kâr (satış kâr motoru) içindeki gelir burada yeniden eklenmez.
Banka faiz / diğer banka geliri satış kârında yoktur; toplam brüt kâra bir kez girer.
Detay satırlarının katkı toplamı, tıklanan rapor satırıyla aynı sınıflandırmadandır.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

_Q = Decimal("0.01")
_SIFIR = Decimal("0")


def _q(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(_Q, rounding=ROUND_HALF_UP)


def toplam_brut_kar_hesapla(
    *,
    brut_kar,
    hizmet_katki=0,
    banka_faiz=0,
    faaliyet=0,
    finansman=0,
    diger_gelir=0,
) -> dict[str, Decimal]:
    """Ürün brüt kârı + doğrulanmış hizmet katkısı + satış kârında olmayan banka geliri.

    Hizmet ürün brütüne dahil değildir. Banka geliri bu toplamdan sonra tekrar eklenmez.
    """
    hizmet = _q(hizmet_katki)
    banka = _q(_q(banka_faiz) + _q(diger_gelir))
    toplam = _q(_q(brut_kar) + hizmet + banka)
    o = _q(faaliyet)
    f = _q(finansman)
    return {
        "hizmet_katki": hizmet,
        "ek_gelir": banka,
        "toplam_brut_kar": toplam,
        "yonetim_sonucu": _q(toplam - o - f),
    }


def _paylastir(hedef: Decimal, parcalar: list[Decimal]) -> list[Decimal]:
    hedef = _q(hedef)
    if not parcalar:
        return []
    ham = [_q(p) for p in parcalar]
    taban = sum(ham, _SIFIR)
    if taban == 0:
        out = [_SIFIR] * (len(ham) - 1)
        out.append(hedef)
        return out
    kalan = hedef
    out: list[Decimal] = []
    for i, p in enumerate(ham):
        if i == len(ham) - 1:
            out.append(_q(kalan))
        else:
            pay = _q(hedef * p / taban)
            out.append(pay)
            kalan -= pay
    return out


def hizmet_gelir_kayitlari(baslangic: date, bitis: date) -> list[dict[str, Any]]:
    """Hizmet satış (GELIR / GELIR_IADE) satırları. Katkı, gelir tablosu hizmet satırıyla aynı."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from database.database import get_session
    from database.hizmet_faturasi_service import HizmetFaturasiService
    from database.models.hizmet_faturasi import HizmetFaturasi

    kayitlar: list[dict[str, Any]] = []
    with get_session() as session:
        faturalar = list(
            session.scalars(
                select(HizmetFaturasi)
                .where(HizmetFaturasi.durum != "İPTAL")
                .options(
                    selectinload(HizmetFaturasi.satirlar),
                    selectinload(HizmetFaturasi.cari),
                )
            ).all()
        )
        for fatura in faturalar:
            if fatura.fatura_tarihi is None:
                continue
            if fatura.fatura_tarihi < baslangic or fatura.fatura_tarihi > bitis:
                continue
            tur = (fatura.fatura_turu or "").upper()
            if tur not in ("GELIR", "GELIR_IADE"):
                continue
            t = HizmetFaturasiService.toplam(fatura.satirlar)
            net = _q(t["ara_toplam"]) - _q(t["iskonto"])
            isaret = Decimal("-1") if tur == "GELIR_IADE" else Decimal("1")
            hedef = _q(net * isaret)
            satirlar = list(fatura.satirlar or [])
            ham = []
            for s in satirlar:
                miktar = Decimal(str(s.miktar or 0))
                fiyat = Decimal(str(s.birim_fiyat or 0))
                indirim = miktar * fiyat * Decimal(str(s.iskonto_orani or 0)) / Decimal("100")
                ham.append(miktar * fiyat - indirim)
            paylar = _paylastir(hedef, ham) if ham else [hedef]
            if not satirlar:
                satirlar = [None]
            cari = fatura.cari
            cari_ad = (
                f"{cari.cari_kodu} — {cari.unvan}" if cari is not None else "—"
            )
            tur_ad = "Hizmet satış iadesi" if tur == "GELIR_IADE" else "Hizmet satış faturası"
            for s, pay in zip(satirlar, paylar):
                acik = (getattr(s, "aciklama", None) or getattr(s, "hizmet_adi", None) or "") if s else ""
                kod = (getattr(s, "hizmet_kodu", None) or "") if s else ""
                ad = (getattr(s, "hizmet_adi", None) or "") if s else ""
                hesap = " — ".join(p for p in (kod, ad) if p) or "Hizmet"
                kayitlar.append(
                    {
                        "tarih": fatura.fatura_tarihi,
                        "evrak_turu": tur_ad,
                        "belge_no": fatura.fatura_no or "",
                        "cari_banka": cari_ad,
                        "hesap": hesap,
                        "aciklama": acik or tur_ad,
                        "belge_tutar": net,
                        "katki": pay,
                        "pb": (fatura.para_birimi or "TRY").upper(),
                        "tl": pay,
                        "satir_id": int(s.id) if s is not None and s.id else None,
                        "ac": {
                            "modul": "hizmet_fatura",
                            "id": int(fatura.id),
                            "belge_no": fatura.fatura_no or "",
                        },
                    }
                )
    kayitlar.sort(key=lambda r: (r["tarih"] or date.min, r["belge_no"], r.get("satir_id") or 0))
    return kayitlar


def hizmet_gelir_toplam(baslangic: date, bitis: date) -> Decimal:
    return _q(sum((k["katki"] for k in hizmet_gelir_kayitlari(baslangic, bitis)), _SIFIR))


def gider_kaynaga_uyar(satir: dict, kaynak: str) -> bool:
    """Grup / alt grup kimliğiyle seçer. Aynı metinli satırları gruplar arasında birleştirmez."""
    kod = satir.get("ana_grup_kod") or ""
    alt = satir.get("alt_grup_kod") or "_DOGRUDAN"
    yer = satir.get("sonuc_yeri") or "O"
    if kaynak == "O":
        return yer != "F"
    if kaynak == "F":
        return yer == "F"
    if kaynak == "E":
        return True
    if kaynak.startswith("finans:"):
        return kod == kaynak.split(":", 1)[1] and yer == "F"
    if kaynak.startswith("grup:"):
        return kod == kaynak.split(":", 1)[1] and yer != "F"
    if kaynak.startswith("alt:"):
        _p, ana, ak = kaynak.split(":", 2)
        return kod == ana and alt == ak
    return False


def _gider_kaydi(s: dict) -> dict[str, Any]:
    kaynak = s.get("kaynak") or ""
    if kaynak == "hizmet_fatura":
        modul = "hizmet_fatura"
        tur = "Hizmet gider iadesi" if s.get("iade") else "Hizmet gider faturası"
    elif kaynak in ("gelir_fis_komisyon", "gelir_fis_kesinti"):
        modul = "gelir_fis"
        tur = "Gelir fişi (gider etkisi)"
    elif kaynak == "banka_dekont":
        modul, tur = "banka_dekont", "Banka dekontu"
    elif kaynak == "sarf_tuketim":
        modul, tur = "sarf_tuketim", "Sarf tüketim fişi"
    elif kaynak == "cari_dekont":
        modul, tur = "cari_dekont", "Cari alacak dekontu"
    elif kaynak == "kur_farki":
        modul, tur = "", "Kur farkı"
    elif kaynak == "hesap_hareketi":
        modul, tur = "", "Gider hesabı hareketi"
    else:
        modul = "gider_fis"
        tur = "Gider fişi"
    hesap = " — ".join(
        p
        for p in (
            s.get("ana_grup_ad") or "",
            s.get("hizmet_kodu") or "",
            s.get("hizmet_adi") or s.get("alt_grup_ad") or "",
        )
        if p
    )
    return {
        "tarih": s.get("tarih"),
        "evrak_turu": tur,
        "belge_no": s.get("belge_no") or "",
        "cari_banka": s.get("cari_ad") or "—",
        "hesap": hesap or "—",
        "aciklama": s.get("cari_ad") or "",
        "belge_tutar": _q(s.get("belge_tutar", s.get("net"))),
        "katki": _q(s.get("net")),
        "pb": "TRY",
        "tl": _q(s.get("net")),
        "satir_id": s.get("satir_id"),
        "ac": {
            "modul": modul,
            "id": int(s["kaynak_id"]),
            "belge_no": s.get("belge_no") or "",
            "satir_id": s.get("satir_id"),
        } if modul else None,
    }


def _maliyete_aktarilan_kayitlari(baslangic: date, bitis: date, *, eksi: bool) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from database.database import get_session
    from database.masraf_dagitim_service import DURUM_ONAYLANDI
    from database.models.masraf_dagitim import MasrafDagitim

    isaret = Decimal("-1") if eksi else Decimal("1")
    kayitlar = []
    with get_session() as session:
        dagitimlar = list(
            session.scalars(
                select(MasrafDagitim).where(
                    MasrafDagitim.durum == DURUM_ONAYLANDI,
                    MasrafDagitim.dagitim_tarihi >= baslangic,
                    MasrafDagitim.dagitim_tarihi <= bitis,
                )
            ).all()
        )
        for d in dagitimlar:
            pay = _q(Decimal(str(d.stok_payi or 0)) + Decimal(str(d.smm_payi or 0)))
            if pay == 0:
                continue
            katki = _q(pay * isaret)
            modul = "hizmet_fatura" if (d.kaynak_turu or "") == "HIZMET_FATURASI" else ""
            kayitlar.append(
                {
                    "tarih": d.dagitim_tarihi,
                    "evrak_turu": "Maliyete aktarılan masraf",
                    "belge_no": d.dagitim_no or d.kaynak_no or "",
                    "cari_banka": d.kaynak_no or "—",
                    "hesap": "Stok / SMM",
                    "aciklama": d.aciklama or "Giderden maliyete aktarım",
                    "belge_tutar": _q(d.tutar),
                    "katki": katki,
                    "pb": (d.para_birimi or "TRY").upper(),
                    "tl": katki,
                    "ac": {
                        "modul": modul,
                        "id": int(d.kaynak_id) if modul and d.kaynak_id else None,
                        "belge_no": d.kaynak_no or "",
                    }
                    if modul
                    else None,
                }
            )
    return kayitlar


def _kar_katki_kayitlari(
    baslangic: date,
    bitis: date,
    kaynak: str,
    maliyet_yontemi: str = "FIFO",
) -> list[dict[str, Any]]:
    """Satış kâr satırlarından seçilen kalemin katkısı. Ürün ve hizmet ayrıdır."""
    from database.satis_kar_analiz_service import (
        _KAR_HARIC_KODLAR,
        KarAnalizFiltre,
        SatisKarAnalizService,
    )

    filtre = KarAnalizFiltre(
        baslangic=baslangic,
        bitis=bitis,
        maliyet_yontemi=maliyet_yontemi,
        iadeleri_dahil=True,
    )
    yuklenen = SatisKarAnalizService._satirlari_yukle(
        filtre,
        yalniz_hizmet=kaynak in ("hizmet_gelir", "hizmet_maliyet"),
    )
    kayitlar = []
    for s in yuklenen:
        hizmet = getattr(s, "kapsam", "urun") == "hizmet"
        if kaynak in ("hizmet_gelir", "hizmet_maliyet") and not hizmet:
            continue
        if kaynak in ("net_satis", "smm") and hizmet:
            continue
        bilinen = s.brut_kar is not None and s.maliyet_kodu not in _KAR_HARIC_KODLAR
        if kaynak == "hizmet_gelir":
            katki = _q(s.net_satis)
        elif kaynak == "hizmet_maliyet":
            if not bilinen:
                continue
            katki = _q(-(s.toplam_maliyet or 0))
        elif kaynak == "smm":
            if not bilinen:
                continue
            katki = _q(s.toplam_maliyet or 0)
        else:
            katki = _q(s.net_satis)
        kanal = s.kanal or ""
        if getattr(s, "hizmet_faturasi", False):
            modul = "hizmet_fatura"
        elif s.belge_turu == "IADE":
            modul = "satis_iade"
        else:
            modul = "satis_fatura"
        kayitlar.append(
            {
                "tarih": s.tarih,
                "evrak_turu": kanal or s.belge_turu,
                "belge_no": s.belge_no or "",
                "cari_banka": " — ".join(p for p in (s.cari_kodu, s.cari_unvan) if p) or "—",
                "hesap": " — ".join(p for p in (s.urun_kodu, s.urun_adi) if p) or "—",
                "aciklama": s.maliyet_kaynagi or "",
                "belge_tutar": _q(s.net_satis),
                "katki": katki,
                "pb": s.para_birimi or "TRY",
                "tl": katki,
                "satir_id": s.satir_id,
                "ac": {
                    "modul": modul,
                    "id": int(s.belge_id),
                    "belge_no": s.belge_no or "",
                    "satir_id": s.satir_id,
                },
            }
        )
    kayitlar.sort(key=lambda r: (r["tarih"] or date.min, r["belge_no"], r.get("satir_id") or 0))
    return kayitlar


def belge_detay(
    kaynak: str,
    baslangic: date,
    bitis: date,
    *,
    beklenen: Decimal | None = None,
    maliyet_yontemi: str = "FIFO",
) -> dict[str, Any]:
    """Tıklanan gelir/gider kaleminin evrakları. Boşsa sahte sıfır fiş eklemez."""
    from database.database import get_session
    from database.gelir_gider_kaynak import (
        _aktarim_dagit, bagimsiz_hareketler, banka_gelir_kayitlari, maliyet_aktarimlari,
    )
    from database.gider_rapor_service import GiderRaporService

    satirlar: list[dict[str, Any]] = []
    if kaynak == "banka_faiz_geliri":
        satirlar = banka_gelir_kayitlari(baslangic, bitis)
    elif kaynak == "diger_gelir":
        with get_session() as session:
            satirlar = bagimsiz_hareketler(session, baslangic, bitis)["gelir"]
    elif kaynak in ("hizmet_gelir", "hizmet_maliyet", "net_satis", "smm"):
        satirlar = _kar_katki_kayitlari(baslangic, bitis, kaynak, maliyet_yontemi)
    elif kaynak == "masraf_dagitimi":
        eksi = beklenen is not None and _q(beklenen) < 0
        satirlar = _maliyete_aktarilan_kayitlari(baslangic, bitis, eksi=eksi)
    elif (
        kaynak in ("O", "F", "E")
        or kaynak.startswith("grup:")
        or kaynak.startswith("alt:")
        or kaynak.startswith("finans:")
    ):
        ham = GiderRaporService.kaynak_satirlari(baslangic, bitis)
        satirlar = [_gider_kaydi(s) for s in ham if gider_kaynaga_uyar(s, kaynak)]
        if kaynak in ("O", "F", "E"):
            paylar = _aktarim_dagit(maliyet_aktarimlari(baslangic, bitis), ham)
            dusulecek = _q(sum((p["pay"] for p in paylar if kaynak == "E" or p["yer"] == kaynak), _SIFIR))
            if dusulecek:
                satirlar.append(
                    {
                        "tarih": bitis,
                        "evrak_turu": "Düzeltme",
                        "belge_no": "",
                        "cari_banka": "—",
                        "hesap": "Maliyete aktarılan masraflar",
                        "aciklama": "Faaliyet giderinden düşülen, stok/SMM'ye aktarılan tutar",
                        "belge_tutar": dusulecek,
                        "katki": _q(-dusulecek),
                        "pb": "TRY",
                        "tl": _q(-dusulecek),
                        "ac": None,
                    }
                )
    else:
        return {
            "satirlar": [],
            "katki_toplam": _SIFIR,
            "adet": 0,
            "kayit_yok": True,
            "uyari": "",
            "tur": "yok",
        }

    toplam = _q(sum((s["katki"] for s in satirlar), _SIFIR))
    uyari = ""
    if beklenen is not None and _q(beklenen) != toplam:
        uyari = (
            f"Detay katkısı {toplam} TL, rapor satırı {_q(beklenen)} TL. "
            "Kayıtlar rapor hesabından sonra değişmiş olabilir; raporu yenileyin."
        )
    return {
        "satirlar": satirlar,
        "katki_toplam": toplam,
        "adet": len(satirlar),
        "kayit_yok": not satirlar,
        "uyari": uyari,
        "tur": "belge",
    }


def bilesen_detay(bilesenler: list[dict], *, taraf: str = "A") -> dict[str, Any]:
    """Hesaplanan satırın bileşenleri. Eklenmeyen gelir katkıya girmez."""
    satirlar = []
    for b in bilesenler or []:
        tutar = b.get("tutar_b") if taraf == "B" else b.get("tutar")
        tutar_d = _SIFIR if tutar is None else _q(tutar)
        eklenen = bool(b.get("eklenen", True))
        neden = b.get("neden") or ""
        satirlar.append(
            {
                "tarih": None,
                "evrak_turu": "Bilgi" if not eklenen else "Hesap kalemi",
                "belge_no": "",
                "cari_banka": "—",
                "hesap": b.get("ad") or "",
                "aciklama": neden if not eklenen else (b.get("ad") or ""),
                "belge_tutar": tutar_d,
                "katki": _SIFIR if not eklenen else tutar_d,
                "pb": "TRY",
                "tl": _SIFIR if not eklenen else tutar_d,
                "ac": None,
            }
        )
    toplam = _q(sum((s["katki"] for s in satirlar), _SIFIR))
    return {
        "satirlar": satirlar,
        "katki_toplam": toplam,
        "adet": len([s for s in satirlar if s["evrak_turu"] != "Bilgi"]),
        "kayit_yok": not satirlar,
        "uyari": "",
        "tur": "bilesen",
    }
