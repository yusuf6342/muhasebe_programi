"""Gelir Tablosu ve Kâr/Zarar Tablosu için ortak gelir/gider bileşenleri.

Satış Kâr Analizi kapsamındaki ürün ve hizmet satırları burada yeniden sayılmaz.
Gelir/gider niteliği bağlı hesabın türünden gelir; belirsiz hareket inceleme kaydıdır.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import inspect, select

SIFIR = Decimal("0.00")
_Q = Decimal("0.01")

# Kendi kaynak belgesinden okunan hareketlerin hizmet kartındaki yansımaları.
_YANSIMA_TURLERI = frozenset({
    "HİZMET ALIŞ (GİDER)", "HİZMET SATIŞ (GELİR)", "HİZMET ALIŞ İADE", "HİZMET SATIŞ İADE",
    "GİDER FİŞİ", "GIDER FISI", "GELİR FİŞİ", "GELIR FISI",
    "BANKA DEKONT", "BANKA DEKONT İPTAL", "CARİ DEKONT",
})
_ACILIS_IZI = ("AÇILIŞ", "ACILIS", "DEVİR", "DEVIR")


def _q(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(_Q, rounding=ROUND_HALF_UP)


def _tablo_var(session, ad: str) -> bool:
    return inspect(session.connection()).has_table(ad)


def _gelir_kaydi(*, tarih, tur, belge_no, hesap, aciklama, tutar, gelir_turu, kimlik, cari="—", ac=None):
    tutar = _q(tutar)
    return {
        "tarih": tarih, "evrak_turu": tur, "belge_no": belge_no or "", "cari_banka": cari or "—",
        "hesap": hesap, "aciklama": aciklama or tur, "belge_tutar": tutar, "katki": tutar,
        "pb": "TRY", "tl": tutar, "satir_id": kimlik, "sube_id": None, "gelir_turu": gelir_turu,
        "ac": ac,
    }


def _gider_kaydi(*, kaynak, kimlik, tarih, belge_no, cari, net, sinif, gider_turu):
    net = _q(net)
    return {
        "kaynak": kaynak, "kaynak_id": kimlik, "satir_id": kimlik, "belge_no": belge_no or "",
        "tarih": tarih, "vade": tarih, "cari_id": None, "cari_ad": cari or "—",
        "net": net, "vergi": SIFIR, "brut": net, "iade": net < 0, "muhasebe_durum": "",
        "gider_turu": gider_turu, "sube_id": None, **sinif,
    }


def _belirsiz(*, tarih, tur, belge_no, hesap, tutar, neden, kimlik):
    return {"tarih": tarih, "evrak_turu": tur, "belge_no": belge_no or "", "hesap": hesap or "—",
            "tutar": _q(tutar), "neden": neden, "kimlik": kimlik}


def bagimsiz_hareketler(session, baslangic: date, bitis: date) -> dict[str, list[dict[str, Any]]]:
    """Kaynak belgesi başka yerden okunmayan gelir/gider hesabı hareketleri ve kur farkları."""
    from database.gider_rapor_service import GiderRaporService
    from database.models.hizmet import HizmetHareketi, HizmetKarti

    gelir: list[dict[str, Any]] = []
    gider: list[dict[str, Any]] = []
    belirsiz: list[dict[str, Any]] = []

    kur_belgeleri: set[str] = set()
    if _tablo_var(session, "muhasebe_kur_farki_kayitlari"):
        from database.models.genel_muhasebe import (
            KUR_FARKI_HESAPLANDI, KUR_FARKI_INCELEME, KurFarkiKaydi,
        )

        kayitlar = list(session.scalars(select(KurFarkiKaydi).where(
            KurFarkiKaydi.tarih >= baslangic, KurFarkiKaydi.tarih <= bitis)).all())
        gider_karti = None
        if kayitlar:
            gider_karti = session.scalar(select(HizmetKarti).where(HizmetKarti.hizmet_kodu == "KURF-GIDER"))
        for k in kayitlar:
            no = k.kaynak_belge_no or ""
            kur_belgeleri.add(f"KF-{no}-{k.kapatma_id}"[:50])
            belge = k.kapatma_belge_no or no
            ac = ({"modul": "satis_fatura", "id": int(k.kaynak_id), "belge_no": no}
                  if k.kaynak_evrak == "satis_faturasi" else None)
            if k.durum == KUR_FARKI_INCELEME:
                belirsiz.append(_belirsiz(tarih=k.tarih, tur="Kur farkı", belge_no=belge, hesap="Kur farkı",
                                          tutar=0, neden=k.aciklama or "Kur farkı hesaplanamadı",
                                          kimlik=("kur_farki", k.id)))
                continue
            if k.durum != KUR_FARKI_HESAPLANDI:
                continue
            fark = _q(k.kur_farki)
            aciklama = f"{k.para_birimi} kur farkı: {k.kaynak_kur} → {k.odeme_kuru}"
            if fark > 0:
                gelir.append(_gelir_kaydi(tarih=k.tarih, tur="Kur farkı", belge_no=belge,
                                          hesap="Kur Farkı Geliri", aciklama=aciklama, tutar=fark,
                                          gelir_turu="Kur farkı geliri", kimlik=int(k.id), ac=ac))
            elif fark < 0:
                if gider_karti is not None:
                    sinif = GiderRaporService.kart_siniflandirma(gider_karti)
                else:
                    from database.models.hizmet import gider_sinifi_etiket

                    sinif = {**GiderRaporService.kart_siniflandirma(None), "ana_grup_kod": "FINANS_MALI",
                             "ana_grup_ad": gider_sinifi_etiket("FINANS_MALI"), "alt_grup_kod": "KUR_FARKI",
                             "alt_grup_ad": "Kur Farkı Gideri", "hizmet_adi": "Kur Farkı Gideri",
                             "sonuc_yeri": "F", "siniflandirilmamis": False, "gider_sinifi": "FINANS_MALI"}
                gider.append(_gider_kaydi(kaynak="kur_farki", kimlik=int(k.id), tarih=k.tarih, belge_no=belge,
                                          cari=aciklama, net=-fark, sinif=sinif, gider_turu="KUR_FARKI"))

    if _tablo_var(session, "sarf_tuketim_fisleri"):
        from database.models.hizmet import gider_sinifi_etiket
        from database.sarf_tuketim_service import gider_kayitlari

        for f in gider_kayitlari(session, baslangic, bitis):
            sinif = {**GiderRaporService.kart_siniflandirma(None), "ana_grup_kod": "ISLETME",
                     "ana_grup_ad": gider_sinifi_etiket("ISLETME"), "alt_grup_kod": "SARF_TUKETIM",
                     "alt_grup_ad": "Sarf Tüketim", "hizmet_adi": "Sarf Tüketim",
                     "sonuc_yeri": "O", "siniflandirilmamis": False, "gider_sinifi": "ISLETME"}
            kayit = _gider_kaydi(kaynak="sarf_tuketim", kimlik=int(f.id), tarih=f.fis_tarihi, belge_no=f.fis_no,
                                 cari=f"Sarf tüketim — {f.kullanim_yeri}", net=f.gider_tutari, sinif=sinif,
                                 gider_turu="SARF_TUKETIM")
            kayit["sube_id"] = f.sube_id
            gider.append(kayit)

    from database import cari_dekont_kart as dk

    for r in dk.rapor_kayitlari(session, baslangic, bitis):
        kimlik = int(r["cari_islem_id"])
        if r["nitelik"] == "GELIR":
            gelir.append(_gelir_kaydi(
                tarih=r["tarih"], tur="Cari borç dekontu", belge_no=r["belge_no"],
                hesap=f"{r['hizmet_kodu']} — {r['hizmet_adi']}", aciklama=r["aciklama"], tutar=r["tutar"],
                gelir_turu=r["hizmet_adi"], kimlik=kimlik, cari=r["cari_adi"],
                ac={"modul": "cari_dekont", "id": kimlik, "belge_no": r["belge_no"]}))
        else:
            kayit = _gider_kaydi(kaynak="cari_dekont", kimlik=kimlik, tarih=r["tarih"], belge_no=r["belge_no"],
                                 cari=r["cari_adi"], net=r["tutar"], sinif=dk.gider_sinifi(r),
                                 gider_turu="CARI_DEKONT")
            kayit["cari_id"] = r["cari_id"]
            gider.append(kayit)

    hareketler = session.execute(
        select(HizmetHareketi, HizmetKarti)
        .join(HizmetKarti, HizmetKarti.id == HizmetHareketi.hizmet_id)
        .where(HizmetHareketi.tarih >= baslangic, HizmetHareketi.tarih <= bitis,
               HizmetHareketi.hareket_turu.not_in(tuple(_YANSIMA_TURLERI)))
    ).all()
    for h, kart in hareketler:
        tur = (h.hareket_turu or "").strip().upper()
        if tur in _YANSIMA_TURLERI or any(iz in tur for iz in _ACILIS_IZI):
            continue
        if tur == "KUR FARKI" and (h.belge_no or "") in kur_belgeleri:
            continue
        isaretli = _q(Decimal(str(h.tutar or 0)) * (1 if int(h.isaret or 1) >= 0 else -1))
        hesap = f"{kart.hizmet_kodu} — {kart.hizmet_adi}"
        nitelik = (kart.hizmet_turu or "").strip().upper()
        ad = "Kur farkı" if tur == "KUR FARKI" else (h.hareket_turu or "Hesap hareketi")
        if nitelik == "GELIR":
            gelir.append(_gelir_kaydi(tarih=h.tarih, tur=ad, belge_no=h.belge_no, hesap=hesap,
                                      aciklama=h.aciklama, tutar=isaretli,
                                      gelir_turu="Kur farkı geliri" if tur == "KUR FARKI" else kart.hizmet_adi,
                                      kimlik=int(h.id)))
        elif nitelik == "GIDER":
            gider.append(_gider_kaydi(kaynak="hesap_hareketi", kimlik=int(h.id), tarih=h.tarih,
                                      belge_no=h.belge_no, cari=h.aciklama or ad, net=-isaretli,
                                      sinif=GiderRaporService.kart_siniflandirma(kart), gider_turu=tur))
        else:
            belirsiz.append(_belirsiz(tarih=h.tarih, tur=ad, belge_no=h.belge_no, hesap=hesap,
                                      tutar=isaretli, neden="Hesabın gelir/gider niteliği belirsiz",
                                      kimlik=("hesap_hareketi", h.id)))
    return {"gelir": gelir, "gider": gider, "belirsiz": belirsiz}


def _belirsiz_belgeler(session, baslangic: date, bitis: date) -> list[dict[str, Any]]:
    from database.gelir_fisi_service import GELIR_TURLERI, KOMISYON_TURLERI
    from database.models.finans import BankaBorcAlacakDekont, GelirFisi
    from database.models.hizmet import HizmetKarti

    out: list[dict[str, Any]] = []
    for fis, kart in session.execute(
        select(GelirFisi, HizmetKarti)
        .outerjoin(HizmetKarti, HizmetKarti.id == GelirFisi.hizmet_id)
        .where(GelirFisi.durum != "IPTAL", GelirFisi.tarih >= baslangic, GelirFisi.tarih <= bitis,
               GelirFisi.islem_turu.not_in(tuple(GELIR_TURLERI) + tuple(KOMISYON_TURLERI)))
    ).all():
        if kart is not None and (kart.hizmet_turu or "").upper() == "GELIR":
            continue
        out.append(_belirsiz(tarih=fis.tarih, tur="Gelir fişi", belge_no=fis.belge_no,
                             hesap=kart.hizmet_adi if kart is not None else fis.islem_turu,
                             tutar=fis.tl_karsiligi if fis.tl_karsiligi is not None else fis.tutar,
                             neden="Gelir fişi türü gelir hesabıyla doğrulanamadı",
                             kimlik=("gelir_fis", fis.id)))
    for d, kart in session.execute(
        select(BankaBorcAlacakDekont, HizmetKarti)
        .outerjoin(HizmetKarti, HizmetKarti.id == BankaBorcAlacakDekont.hizmet_id)
        .where(BankaBorcAlacakDekont.durum == "AKTIF", BankaBorcAlacakDekont.tarih >= baslangic,
               BankaBorcAlacakDekont.tarih <= bitis)
    ).all():
        if d.mevcut_hareket_id:
            continue
        if kart is not None and (kart.hizmet_turu or "").upper() in ("GELIR", "GIDER"):
            continue
        out.append(_belirsiz(tarih=d.tarih, tur="Banka dekontu", belge_no=d.belge_no,
                             hesap=kart.hizmet_adi if kart is not None else "—", tutar=d.tl_karsiligi,
                             neden="Dekontun gelir/gider hesabı belirsiz", kimlik=("banka_dekont", d.id)))
    return out


def banka_gelir_kayitlari(baslangic: date, bitis: date) -> list[dict[str, Any]]:
    from database.banka_dekont_service import BankaDekontService
    from database.gelir_fisi_service import GelirFisiService

    kayitlar = list(GelirFisiService.faiz_geliri_kayitlari(baslangic, bitis))
    kayitlar.extend(BankaDekontService.gelir_kayitlari(baslangic, bitis))
    kayitlar.sort(key=lambda r: (r["tarih"] or date.min, r.get("belge_no") or ""))
    return kayitlar


def maliyet_aktarimlari(baslangic: date, bitis: date) -> list[dict[str, Any]]:
    """Onaylı dağıtımların kaynak gider satırına bağlı maliyete aktarılan payları."""
    from sqlalchemy.orm import selectinload

    from database.database import get_session
    from database.masraf_dagitim_service import DURUM_ONAYLANDI, KAYNAK_HIZMET, MasrafDagitimService
    from database.models.masraf_dagitim import MasrafDagitim

    if not MasrafDagitimService._tablo_var():
        return []
    out: list[dict[str, Any]] = []
    with get_session() as session:
        for d in session.scalars(select(MasrafDagitim).where(
            MasrafDagitim.durum == DURUM_ONAYLANDI,
            MasrafDagitim.dagitim_tarihi >= baslangic, MasrafDagitim.dagitim_tarihi <= bitis,
        ).options(selectinload(MasrafDagitim.kaynak_satirlari))).all():
            pay = _q(Decimal(str(d.stok_payi or 0)) + Decimal(str(d.smm_payi or 0)))
            if pay == 0:
                continue
            out.append({
                "id": int(d.id), "tarih": d.dagitim_tarihi, "belge_no": d.dagitim_no or d.kaynak_no or "",
                "kaynak": "hizmet_fatura" if d.kaynak_turu == KAYNAK_HIZMET else "gider_fis",
                "kaynak_id": int(d.kaynak_id), "kaynak_no": d.kaynak_no or "", "tutar": pay,
                "satirlar": [(int(s.kaynak_satir_id), _q(s.tutar)) for s in d.kaynak_satirlari or []],
            })
    return out


def gelir_gider_yukle(baslangic: date, bitis: date) -> dict[str, list[dict[str, Any]]]:
    """Bir aralığın bütün gelir/gider kaynak kayıtları; alt dönemler buradan süzülür."""
    from database.database import get_session
    from database.gider_rapor_service import GiderRaporService

    banka = banka_gelir_kayitlari(baslangic, bitis)
    with get_session() as session:
        bagimsiz = bagimsiz_hareketler(session, baslangic, bitis)
        belirsiz = bagimsiz["belirsiz"] + _belirsiz_belgeler(session, baslangic, bitis)
    gider = GiderRaporService.kaynak_satirlari(baslangic, bitis, bagimsiz=bagimsiz["gider"])
    return {
        "banka": banka,
        "diger_gelir": bagimsiz["gelir"],
        "gider": gider,
        "belirsiz": belirsiz,
        "aktarim": maliyet_aktarimlari(baslangic, bitis),
    }


def aralik_suz(kayitlar: dict[str, list[dict[str, Any]]], baslangic: date, bitis: date):
    return {k: [r for r in v if baslangic <= r["tarih"] <= bitis] for k, v in kayitlar.items()}


def _aktarim_dagit(aktarimlar, giderler) -> list[dict[str, Any]]:
    """Aktarılan payı bağlı olduğu gider satırının sınıfından düşer."""
    satir_idx = {(g["kaynak"], g.get("kaynak_id"), g.get("satir_id")): g for g in giderler}
    belge_idx: dict[tuple, list] = {}
    for g in giderler:
        belge_idx.setdefault((g["kaynak"], g.get("kaynak_id")), []).append(g)
    out = []
    for a in aktarimlar:
        adaylar = []
        for sid, t in a["satirlar"]:
            g = satir_idx.get((a["kaynak"], a["kaynak_id"], sid))
            if g is not None and t > 0:
                adaylar.append((g, t))
        if not adaylar:
            adaylar = [(g, _q(g["net"])) for g in belge_idx.get((a["kaynak"], a["kaynak_id"]), [])
                       if _q(g["net"]) > 0]
        taban = sum((t for _, t in adaylar), SIFIR)
        if taban <= 0:
            out.append({**a, "yer": "O", "sinifsiz": False, "pay": a["tutar"], "bagli": False})
            continue
        kalan = a["tutar"]
        for i, (g, t) in enumerate(adaylar):
            pay = kalan if i == len(adaylar) - 1 else _q(a["tutar"] * t / taban)
            kalan -= pay
            out.append({**a, "yer": "F" if g.get("sonuc_yeri") == "F" else "O",
                        "sinifsiz": bool(g.get("siniflandirilmamis")), "pay": pay, "bagli": True,
                        "hesap": g.get("hizmet_adi") or g.get("alt_grup_ad") or ""})
    return out


def gelir_gider_ozeti(baslangic: date, bitis: date, *, kayitlar=None, sube_id: int | None = None) -> dict[str, Any]:
    """Ortak gelir ve dönem gideri özeti. Negatif net gider (iade) işaretini korur."""
    from database.gider_rapor_service import GiderRaporService

    k = gelir_gider_yukle(baslangic, bitis) if kayitlar is None else aralik_suz(kayitlar, baslangic, bitis)
    ortak = SIFIR
    if sube_id is not None:
        sid = int(sube_id)
        for anahtar, alan in (("banka", "tl"), ("diger_gelir", "tl"), ("gider", "net")):
            ortak += sum((_q(r[alan]) for r in k[anahtar] if r.get("sube_id") is None), SIFIR)
            k[anahtar] = [r for r in k[anahtar] if r.get("sube_id") is not None and int(r["sube_id"]) == sid]
        k["aktarim"] = []
    gider_ozet = GiderRaporService._grupla(k["gider"])
    paylar = _aktarim_dagit(k["aktarim"], k["gider"])
    akt_o = sum((p["pay"] for p in paylar if p["yer"] == "O"), SIFIR)
    akt_f = sum((p["pay"] for p in paylar if p["yer"] == "F"), SIFIR)
    akt_s = sum((p["pay"] for p in paylar if p["sinifsiz"] and p["yer"] == "O"), SIFIR)
    o = _q(gider_ozet["O"] - akt_o)
    f = _q(gider_ozet["F"] - akt_f)
    return {
        "banka_kayitlari": k["banka"],
        "diger_gelir_kayitlari": k["diger_gelir"],
        "gider_kayitlari": k["gider"],
        "belirsiz": k["belirsiz"],
        "aktarim_paylari": paylar,
        "banka_gelir": _q(sum((_q(r["tl"]) for r in k["banka"]), SIFIR)),
        "diger_gelir": _q(sum((_q(r["tl"]) for r in k["diger_gelir"]), SIFIR)),
        "maliyete_aktarilan": _q(akt_o + akt_f),
        "O": o,
        "F": f,
        "E": _q(o + f),
        "gruplar": gider_ozet["gruplar"],
        "siniflandirilmamis": _q(gider_ozet["siniflandirilmamis"] - akt_s),
        "ortak_tutar": _q(ortak),
    }
