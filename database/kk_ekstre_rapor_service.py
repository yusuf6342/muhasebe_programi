"""Firma kredi kartı hesap ekstresi — ekran / PDF / Excel ortak veri kümesi."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from database.kredi_karti_ekstre_service import KrediKartiEkstreService
from database.finans_service import FinansService
from database.kk_cari_cozucu import bos_cari_alanlari

SIFIR = Decimal("0.00")
ODEME_DURUM_DIGER_EKSTRE = "Diğer ekstreye mahsup edilen ödeme"


def _cari_bos(*, uygulanmaz: bool = True) -> dict[str, Any]:
    """Devir / ekstre ödemesi / açılış satırları — karşı cari yok."""
    a = bos_cari_alanlari(uygulanmaz=uygulanmaz)
    return {
        "cari_kodu": a["cari_kodu"],
        "cari_adi": a["cari_adi"],
        "cari_durum": a["cari_durum"],
        "cari_id": a["cari_id"],
    }


def _d(val) -> Decimal:
    return Decimal(str(val or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _maskeli_kart(kart) -> str:
    son4 = (getattr(kart, "son_dort_hane", None) or "").strip()
    if not son4 and getattr(kart, "kart_numarasi", None):
        no = "".join(ch for ch in str(kart.kart_numarasi) if ch.isdigit())
        son4 = no[-4:] if len(no) >= 4 else ""
    return f"****{son4}" if son4 else "****"


def _dosya_ad_parca(kart, donem_etiket: str) -> str:
    maske = _maskeli_kart(kart).replace("*", "")
    guvenli = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in donem_etiket)
    return f"KK_Ekstre_{maske}_{guvenli}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def _odeme_aciklama_temiz(aciklama: str | None) -> str:
    """Kullanıcıya teknik köprü etiketlerini sadeleştir."""
    metin = (aciklama or "").strip()
    if not metin:
        return ""
    for ham, sade in (
        ("KK_ODEME_KOPRU_FIFO_V1 dilim", "Kart ödemesi mahsup payı"),
        ("KK_ODEME_KOPRU_FIFO_V1", "Kart ödemesi (banka virmanından)"),
        ("KK_ODEME_SAHTE_EKSTRE_BAG_V1", "Mahsup bağlantısı düzeltildi"),
        ("Evo kart ödemesi (plan köprüsü)", "banka ekstresinden aktarılan ödeme"),
        ("dilim ", "pay "),
    ):
        metin = metin.replace(ham, sade)
    while "  " in metin:
        metin = metin.replace("  ", " ")
    return metin.strip(" |")


def _odeme_detay_satiri(o: dict, *, ekstre_kesim: date | None, mahsup: Decimal) -> dict[str, Any]:
    finans_belge = (o.get("finans_belge_no") or "").strip()
    belge = (o.get("belge_no") or "").strip()
    return {
        "id": o.get("id"),
        "tarih": o.get("tarih"),
        "belge_no": belge,
        "finans_belge_no": finans_belge,
        "asıl_odeme_belgesi": finans_belge or belge,
        "tutar": _d(o.get("tutar")),
        "toplu_odeme_tutari": _d(o.get("tutar")),  # gruplamada güncellenir
        "mahsup": _d(mahsup),
        "ekstre_kesim_tarihi": ekstre_kesim,
        "dekont_no": o.get("dekont_no") or "",
        "aciklama": _odeme_aciklama_temiz(o.get("aciklama")),
        "aciklama_ham": o.get("aciklama") or "",
        "kaynak": o.get("kaynak") or "",
        "iptal": bool(o.get("iptal")),
        "iptal_tarihi": o.get("iptal_tarihi"),
        "finans_hesap_id": o.get("finans_hesap_id"),
        "fazla_odeme": _d(o.get("fazla_odeme") or 0),
        "odeme_yontemi": o.get("odeme_yontemi") or "",
    }


def _odeme_grupla(
    satirlar: list[dict],
    *,
    toplu_tutar_map: dict[str, Decimal] | None = None,
) -> list[dict]:
    """Aynı banka ödemesini tek ana satır + mahsup payları olarak gruplar.

    ``toplu_tutar_map``: finans_belge_no → asıl banka ödeme tutarı (tüm mahsup
    dilimlerinin toplamı). Verilmezse görünür pay toplamı kullanılır.
    """
    from collections import OrderedDict

    gruplar: "OrderedDict[str, dict]" = OrderedDict()
    for s in satirlar:
        anahtar = (s.get("finans_belge_no") or s.get("belge_no") or f"id:{s.get('id')}").strip()
        g = gruplar.get(anahtar)
        if g is None:
            g = {
                "grup_anahtar": anahtar,
                "tarih": s.get("tarih"),
                "belge_no": s.get("asıl_odeme_belgesi") or s.get("belge_no") or "",
                "finans_belge_no": s.get("finans_belge_no") or "",
                "asıl_odeme_belgesi": s.get("asıl_odeme_belgesi") or s.get("belge_no") or "",
                "toplu_odeme_tutari": SIFIR,
                "mahsup_toplam": SIFIR,
                "dagitilmamis": SIFIR,
                "kullanilmayan": SIFIR,
                "finans_hesap_id": s.get("finans_hesap_id"),
                "aciklama": s.get("aciklama") or "",
                "kaynak": s.get("kaynak") or "",
                "paylar": [],
            }
            gruplar[anahtar] = g
        pay = _d(s.get("mahsup") if s.get("mahsup") is not None else s.get("tutar"))
        g["mahsup_toplam"] = _d(g["mahsup_toplam"] + pay)
        g["kullanilmayan"] = _d(g["kullanilmayan"] + _d(s.get("fazla_odeme")))
        g["paylar"].append(s)
        if s.get("tarih") and (g["tarih"] is None or s["tarih"] < g["tarih"]):
            g["tarih"] = s["tarih"]
    for g in gruplar.values():
        fb = (g.get("finans_belge_no") or g.get("grup_anahtar") or "").strip()
        asil = None
        if toplu_tutar_map and fb in toplu_tutar_map:
            asil = _d(toplu_tutar_map[fb])
        elif toplu_tutar_map and g.get("asıl_odeme_belgesi") in toplu_tutar_map:
            asil = _d(toplu_tutar_map[g["asıl_odeme_belgesi"]])
        g["toplu_odeme_tutari"] = asil if asil is not None else _d(g["mahsup_toplam"])
        # Mahsup toplamı asıl ödemeyi aşmasın (görüntü)
        if g["mahsup_toplam"] > g["toplu_odeme_tutari"] > 0:
            g["mahsup_toplam"] = g["toplu_odeme_tutari"]
        g["dagitilmamis"] = max(SIFIR, _d(g["toplu_odeme_tutari"] - g["mahsup_toplam"]))
        for p in g["paylar"]:
            p["toplu_odeme_tutari"] = g["toplu_odeme_tutari"]
    return list(gruplar.values())


def _satirdan_hareket(s: dict, *, satir_turu: str = "TAKSIT") -> dict[str, Any]:
    yansima = s.get("taksit_vade_tarihi") or s.get("yansima_tarihi") or s.get("islem_tarihi")
    return {
        "satir_turu": satir_turu,
        "kaynak_tarihi": s.get("islem_tarihi"),
        "yansima_tarihi": yansima,
        "tarih": yansima,  # sıralama / dönem: yansıma
        "vade_tarihi": s.get("taksit_vade_tarihi") or yansima,
        "belge": s.get("kaynak_evrak") or s.get("belge_no") or "",
        "aciklama": s.get("aciklama") or "",
        "cari_kodu": s.get("cari_kodu") or "",
        "cari_adi": s.get("cari_adi") or "",
        "cari_durum": s.get("cari_durum") or "",
        "cari_id": s.get("cari_id"),
        "taksit_no": s.get("tek_cekim_taksit") or (
            f"{s.get('taksit_no')}/{s.get('taksit_sayisi')}"
            if s.get("taksit_no")
            else ""
        ),
        "taksit_sira": s.get("taksit_no"),
        "taksit_sayisi": s.get("taksit_sayisi"),
        "ekstre_kesim_tarihi": s.get("ekstre_kesim_tarihi"),
        "son_odeme_tarihi": s.get("son_odeme_tarihi"),
        "plan_vadesi": s.get("taksit_vade_tarihi"),
        "banka_vadesi": s.get("son_odeme_tarihi"),
        "borc": _d(s.get("borc")),
        "odeme": _d(s.get("alacak")),
        "bakiye": SIFIR,  # sonra doldurulur
        "kalan": SIFIR,  # geriye uyum alias → bakiye
        "odeme_id": s.get("odeme_id"),
        "taksit_id": s.get("taksit_id"),
    }


def _yuruyen_bakiye(satirlar: list[dict], *, acilis: Decimal) -> list[dict]:
    """Kart ekranı işareti: borç eksi, ödeme/iade artı. Yeni = önceki − borç + ödeme."""
    bakiye = _d(acilis)
    out: list[dict] = []
    for s in satirlar:
        borc = _d(s.get("borc"))
        odeme = _d(s.get("odeme"))
        bakiye = _d(bakiye - borc + odeme)
        row = dict(s)
        row["bakiye"] = bakiye
        row["kalan"] = bakiye
        out.append(row)
    return out


def _donem_mahsuplari(donem: dict) -> list[dict]:
    return donem.get("mahsup_odemeleri", donem.get("odemeler")) or []


def _odeme_as_of(o: dict, as_of: date) -> bool:
    if o.get("iptal"):
        return False
    ot = o.get("tarih")
    return not (isinstance(ot, date) and ot > as_of)


def _banka_kapama_odenen(donemler: list[dict], belge: str, as_of: date) -> Decimal:
    """Aynı kapama belgesinin dilimleri bir kez toplanır; PC mahsup payı ikinci borç değildir."""
    from database.kredi_karti_ekstre_service import _kapama_belgesi_mi

    top = SIFIR
    gorulen: set[int] = set()
    for d in donemler:
        for o in d.get("odemeler") or []:
            if not _odeme_as_of(o, as_of):
                continue
            anahtar = (o.get("finans_belge_no") or o.get("belge_no") or "").strip()
            if not _kapama_belgesi_mi(anahtar, belge):
                continue
            oid = o.get("id")
            if isinstance(oid, int):
                if oid in gorulen:
                    continue
                gorulen.add(oid)
            top += _d(o.get("tutar"))
    return _d(top)


def _onceki_devir(
    donemler: list[dict],
    *,
    kesim: date | None,
    as_of: date,
) -> tuple[Decimal, list[dict]]:
    """Önceki kesilmiş dönemlerin ``as_of`` itibarıyla kalan banka borcu (devir).

    Banka referansı olan dönemde taşınan tutar, referans eksi o ekstreyi kapatan
    belgenin ``as_of`` kadar olan kısmıdır. PC harcaması düşükse aradaki fark
    sonraki kesime borç yazılmaz. Referansı olmayan dönemde eski kural durur:
    dönem harcaması eksi bu döneme düşen mahsup.
    """
    if kesim is None:
        return SIFIR, []
    top = SIFIR
    detay: list[dict] = []
    for d in donemler:
        k = d.get("kesim_tarihi")
        if not isinstance(k, date) or k >= kesim:
            continue
        if k > as_of:
            continue
        harcama = _d(d.get("tl_tutar") or d.get("toplam_borc") or 0)
        ref = d.get("banka_referans_borc")
        if ref is not None:
            belge = (d.get("banka_odeme_belgesi") or "").strip()
            odenen = _banka_kapama_odenen(donemler, belge, as_of) if belge else SIFIR
            kalan = max(SIFIR, _d(_d(ref) - odenen))
            harcama_goster = _d(ref)
        else:
            odenen = SIFIR
            for o in _donem_mahsuplari(d):
                if not _odeme_as_of(o, as_of):
                    continue
                odenen += _d(o.get("tutar"))
            kalan = max(SIFIR, _d(harcama - odenen))
            harcama_goster = harcama
        if kalan <= 0:
            continue
        top += kalan
        detay.append({
            "kesim_tarihi": k,
            "son_odeme_tarihi": d.get("son_odeme_tarihi"),
            "kesim_tutari": harcama_goster,
            "odenen": odenen,
            "kalan": kalan,
            "banka_referans": ref is not None,
        })
    return _d(top), detay


def _donem_dagilimi(kredi_karti_id: int, *, bugun: date) -> list[dict]:
    """Her gerçek ekstre dönemi için tek özet satırı (kesim / ödenen / kalan)."""
    satirlar: list[dict] = []
    gorulen: set[date] = set()
    for d in KrediKartiEkstreService.ekstreleri_hesapla(
        bugun=bugun, kredi_karti_id=int(kredi_karti_id), odenenleri_dahil=True
    ):
        kesim = d.get("kesim_tarihi")
        if not isinstance(kesim, date):
            continue
        if kesim in gorulen:
            continue
        gorulen.add(kesim)
        kesin = bool(d.get("kesin"))
        kalan = _d(d.get("kalan"))
        harcama = _d(d.get("tl_tutar"))
        # Harcaması olmayan boş dönemleri «ödendi» diye gösterme
        if harcama <= 0 and kalan <= 0 and kesin:
            continue
        if not kesin:
            durum = "Henüz kesinleşmedi (planlanan taksitler)"
        elif kalan <= 0 and _d(d.get("eslesme_bekleyen")) > 0:
            durum = f"Ödendi · harcama eşleştirmesi bekliyor ({_d(d.get('eslesme_bekleyen'))})"
        elif kalan <= 0 and d.get("banka_kapandi") and _d(d.get("pc_fark")) > 0:
            durum = f"Banka ekstresi ödendi · PC farkı {_d(d.get('pc_fark'))} ödeme yükünde değil"
        elif kalan <= 0:
            durum = "Ödendi / kapandı"
        elif _d(d.get("odenen")) > 0:
            durum = "Kısmen ödendi"
        else:
            durum = "Ödenmedi"
        satirlar.append({
            "kesim_tarihi": kesim,
            "donem_baslangic": d.get("donem_baslangic"),
            "donem_bitis": d.get("donem_bitis") or kesim,
            "son_odeme_tarihi": d.get("son_odeme_tarihi"),
            "taksit_sayisi": len(d.get("detay_satirlari") or []),
            "kesim_tutari": harcama,
            "donem_harcamalari": harcama,
            "odenen": _d(d.get("odenen")),
            "kalan": kalan,
            "planli_borc": kalan,  # geriye uyum
            "kesin": kesin,
            "durum": durum,
            "etiket": durum,
        })
    return satirlar


def rapor_verisi(
    kredi_karti_id: int,
    *,
    ekstre_id: int | None = None,
    kesim_tarihi: date | None = None,
    rapor_tarihi: date | None = None,
    mod: str = "ekstre",
    baslangic: date | None = None,
    bitis: date | None = None,
    onizleme_kesim: date | None = None,
    onizleme_onceki: date | None = None,
    onizleme_son_odeme: date | None = None,
) -> dict[str, Any]:
    """Salt okunur ekstre / tarih aralığı raporu; faiz tahakkuku ve mali evrak üretmez.

    ``mod``: ``ekstre`` (varsayılan) | ``tarih_araligi``
    Dönüş yalnız düz Python değerleridir (lazy-load yok).
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from database.database import get_session
    from database.models.finans import KrediKartiTanimi

    rapor_tarihi = rapor_tarihi or date.today()
    mod = (mod or "ekstre").strip().lower()
    if mod == "tarih_araligi":
        if baslangic is None or bitis is None:
            raise ValueError("İki tarih arası rapor için başlangıç ve bitiş zorunludur.")
        if baslangic > bitis:
            raise ValueError("Başlangıç tarihi bitişten sonra olamaz.")

    KrediKartiEkstreService.schema_hazirla()

    with get_session() as session:
        kart = session.scalar(
            select(KrediKartiTanimi)
            .where(KrediKartiTanimi.id == int(kredi_karti_id))
            .options(selectinload(KrediKartiTanimi.banka_karti))
        )
        if not kart:
            raise ValueError("Kredi kartı bulunamadı.")
        banka = kart.banka_karti
        banka_adi = (
            (getattr(banka, "banka_adi", None) if banka else None)
            or (kart.kart_bankasi or "").strip()
            or "—"
        )
        kart_adi = kart.kart_adi or ""
        banka_karti_id = int(kart.banka_karti_id) if kart.banka_karti_id else None
        para_birimi = (kart.para_birimi or "TRY").upper()
        son4 = (kart.son_dort_hane or "").strip()
        if not son4 and kart.kart_numarasi:
            no = "".join(ch for ch in str(kart.kart_numarasi) if ch.isdigit())
            son4 = no[-4:] if len(no) >= 4 else ""
        maskeli_no = f"****{son4}" if son4 else "****"
        # Güncel limit = ekran ile aynı kaynak (tarih=None → ledger + plan-only)
        ozet = KrediKartiEkstreService.kart_borc_ozeti(
            int(kredi_karti_id), session=session
        )

    tum_donemler = KrediKartiEkstreService.ekstreleri_hesapla(
        bugun=rapor_tarihi, kredi_karti_id=int(kredi_karti_id), odenenleri_dahil=True
    )

    if mod == "tarih_araligi":
        return _rapor_tarih_araligi(
            kredi_karti_id=int(kredi_karti_id),
            banka_adi=banka_adi,
            kart_adi=kart_adi,
            maskeli_no=maskeli_no,
            para_birimi=para_birimi,
            banka_karti_id=banka_karti_id,
            ozet=ozet,
            rapor_tarihi=rapor_tarihi,
            baslangic=baslangic,
            bitis=bitis,
            tum_donemler=tum_donemler,
        )

    detay = None
    if ekstre_id:
        detay = KrediKartiEkstreService.ekstre_detay(int(ekstre_id))
    elif kesim_tarihi is not None:
        for s in tum_donemler:
            if s.get("kesim_tarihi") == kesim_tarihi:
                detay = s
                break
    if detay is None:
        # En son kesilmiş dönem
        gecmis = [s for s in tum_donemler if s.get("kesim_tarihi") and s["kesim_tarihi"] <= rapor_tarihi]
        detay = gecmis[-1] if gecmis else {
            "ekstre_id": None,
            "kesim_tarihi": None,
            "donem_baslangic": None,
            "donem_bitis": None,
            "son_odeme_tarihi": None,
            "tl_tutar": SIFIR,
            "odenen": SIFIR,
            "kalan": SIFIR,
            "asgari_tutar": None,
            "asgari_odenen": SIFIR,
            "ekstre_durum": "GECICI",
            "kesin": False,
            "detay_satirlari": [],
            "odemeler": [],
        }

    from database.kk_kesim_ayari_service import KesimAyariHatasi, rapor_kesim_katmani

    try:
        detay = rapor_kesim_katmani(
            int(kredi_karti_id),
            detay,
            tum_donemler,
            onizleme_kesim=onizleme_kesim,
            onizleme_onceki=onizleme_onceki,
            onizleme_son_odeme=onizleme_son_odeme,
        )
    except KesimAyariHatasi:
        raise
    kesim = detay.get("kesim_tarihi")
    gosterilen_kesim = detay.get("gosterilen_kesim") or kesim
    kayitli_toplam = _d(detay.get("kayitli_ekstre_toplami") if detay.get("kayitli_ekstre_toplami") is not None else detay.get("tl_tutar"))
    if detay.get("hesaplanan_donem_harcamasi") is not None:
        kesim_tutari = _d(detay.get("hesaplanan_donem_harcamasi"))
    else:
        kesim_tutari = _d(detay.get("tl_tutar"))
    # Devir: yeni kesime kadar gerçekleşmiş ödemeler sonrası önceki kalan
    devir_kesimde, onceki_detay = _onceki_devir(
        tum_donemler, kesim=kesim if isinstance(kesim, date) else None, as_of=kesim or rapor_tarihi
    )
    # Rapor tarihine kadar ek ödemeler (kesimden sonra) — geçmiş kesim tutarını değiştirmez
    if isinstance(kesim, date) and rapor_tarihi > kesim:
        devir_rapor, _ = _onceki_devir(tum_donemler, kesim=kesim, as_of=rapor_tarihi)
    else:
        devir_rapor = devir_kesimde

    # Asıl banka ödeme tutarları (tüm dönemlerdeki mahsup dilimleri toplamı)
    toplu_tutar_map: dict[str, Decimal] = {}
    for d in tum_donemler:
        for o in d.get("odemeler") or []:
            if o.get("iptal"):
                continue
            fb = (o.get("finans_belge_no") or o.get("belge_no") or "").strip()
            if not fb:
                continue
            toplu_tutar_map[fb] = _d(toplu_tutar_map.get(fb, SIFIR) + _d(o.get("tutar")))

    # Bu dönem ödemeleri: yalnız bu ekstreye gerçekten mahsup edilenler
    odeme_satirlari: list[dict] = []
    donem_odenen = SIFIR
    for o in _donem_mahsuplari(detay):
        if o.get("iptal"):
            continue
        tut = _d(o.get("tutar"))
        donem_odenen += tut
        odeme_satirlari.append(
            _odeme_detay_satiri(o, ekstre_kesim=kesim if isinstance(kesim, date) else None, mahsup=tut)
        )
    odeme_gruplari = _odeme_grupla(odeme_satirlari, toplu_tutar_map=toplu_tutar_map)
    # Önceki dönem mahsupları (seçili ekstreyi kapatmaz; bilgilendirme)
    onceki_odeme_mahsup: list[dict] = []
    if isinstance(kesim, date):
        for d in tum_donemler:
            k = d.get("kesim_tarihi")
            if not isinstance(k, date) or k >= kesim:
                continue
            for o in _donem_mahsuplari(d):
                if o.get("iptal"):
                    continue
                ot = o.get("tarih")
                if not isinstance(ot, date):
                    continue
                if ot <= (kesim if isinstance(kesim, date) else rapor_tarihi):
                    onceki_odeme_mahsup.append(
                        _odeme_detay_satiri(o, ekstre_kesim=k, mahsup=_d(o.get("tutar")))
                    )
    onceki_odeme_gruplari = _odeme_grupla(onceki_odeme_mahsup, toplu_tutar_map=toplu_tutar_map)

    # Dönem penceresi içinde yapılmış ama başka ekstreye / eski borca mahsup edilen
    # ödemeler: görünür kalır, bu ekstrenin «Ödenen»ine ve yürüyen bakiyesine girmez.
    diger_odeme_gruplari: list[dict] = []
    if isinstance(kesim, date) and isinstance(detay.get("donem_baslangic"), date):
        pencere_bas = detay["donem_baslangic"]
        pencere_bit = min(kesim, rapor_tarihi)
        bilinen = {g.get("grup_anahtar") for g in odeme_gruplari} | {
            g.get("grup_anahtar") for g in onceki_odeme_gruplari
        }
        ek_satirlar: list[dict] = []
        for d in tum_donemler:
            for o in d.get("odemeler") or []:
                if o.get("iptal"):
                    continue
                ot = o.get("tarih")
                if not isinstance(ot, date) or not (pencere_bas <= ot <= pencere_bit):
                    continue
                fb = (o.get("finans_belge_no") or o.get("belge_no") or "").strip()
                if not fb or fb in bilinen:
                    continue
                ek_satirlar.append(
                    _odeme_detay_satiri(o, ekstre_kesim=d.get("kesim_tarihi"), mahsup=SIFIR)
                )
        onceki_odeme_gruplari = list(onceki_odeme_gruplari) + _odeme_grupla(
            ek_satirlar, toplu_tutar_map=toplu_tutar_map
        )
        for g in onceki_odeme_gruplari:
            gt = g.get("tarih")
            if isinstance(gt, date) and pencere_bas <= gt <= pencere_bit:
                g["durum"] = ODEME_DURUM_DIGER_EKSTRE
                g["mahsup_ekstreleri"] = sorted(
                    {p.get("ekstre_kesim_tarihi") for p in g.get("paylar") or []
                     if isinstance(p.get("ekstre_kesim_tarihi"), date)}
                )
                diger_odeme_gruplari.append(g)

    hareketler: list[dict] = []
    if devir_kesimde > 0:
        hareketler.append({
            "satir_turu": "DEVIR",
            "kaynak_tarihi": None,
            "yansima_tarihi": detay.get("donem_baslangic") or kesim,
            "tarih": detay.get("donem_baslangic") or kesim,
            "vade_tarihi": None,
            "belge": "",
            "aciklama": "Önceki dönemden devir",
            "taksit_no": "",
            "taksit_sira": None,
            "taksit_sayisi": None,
            "ekstre_kesim_tarihi": None,
            "son_odeme_tarihi": None,
            "plan_vadesi": None,
            "banka_vadesi": None,
            "borc": devir_kesimde,
            "odeme": SIFIR,
            "bakiye": SIFIR,
            "kalan": SIFIR,
            "odeme_id": None,
            "taksit_id": None,
            **_cari_bos(uygulanmaz=True),
        })
    for s in detay.get("detay_satirlari") or []:
        hareketler.append(_satirdan_hareket(s))

    # Ödemeler hareket listesinde alacak olarak (dönem ödemeleri); önceki mahsup ayrı tabloda
    for o in odeme_satirlari:
        hareketler.append({
            "satir_turu": "ODEME",
            "kaynak_tarihi": o.get("tarih"),
            "yansima_tarihi": o.get("tarih"),
            "tarih": o.get("tarih"),
            "vade_tarihi": None,
            "belge": o.get("belge_no") or "",
            "aciklama": (o.get("aciklama") or "Ekstre ödemesi")[:200],
            "taksit_no": "",
            "taksit_sira": None,
            "taksit_sayisi": None,
            "ekstre_kesim_tarihi": o.get("ekstre_kesim_tarihi"),
            "son_odeme_tarihi": detay.get("son_odeme_tarihi"),
            "plan_vadesi": None,
            "banka_vadesi": detay.get("son_odeme_tarihi"),
            "borc": SIFIR,
            "odeme": _d(o.get("mahsup")),
            "bakiye": SIFIR,
            "kalan": SIFIR,
            "odeme_id": o.get("id"),
            "taksit_id": None,
            **_cari_bos(uygulanmaz=True),
        })

    # Diğer ekstreye mahsup edilen dönem içi ödeme: yalnız bilgi satırı (tutar 0, bakiye değişmez)
    for g in diger_odeme_gruplari:
        ek = ", ".join(e.strftime("%d.%m.%Y") for e in g.get("mahsup_ekstreleri") or []) or "—"
        parca = [
            f"{ODEME_DURUM_DIGER_EKSTRE} · asıl ödeme {_d(g.get('toplu_odeme_tutari'))}",
            f"mahsup edilen ekstre: {ek} ({_d(g.get('mahsup_toplam'))})",
        ]
        if _d(g.get("kullanilmayan")) > 0:
            parca.append(f"kullanılmayan {_d(g.get('kullanilmayan'))} (borçtan tekrar düşülmez)")
        hareketler.append({
            "satir_turu": "ODEME_DIGER",
            "kaynak_tarihi": g.get("tarih"),
            "yansima_tarihi": g.get("tarih"),
            "tarih": g.get("tarih"),
            "vade_tarihi": None,
            "belge": g.get("asıl_odeme_belgesi") or g.get("belge_no") or "",
            "aciklama": " · ".join(parca)[:300],
            "taksit_no": "",
            "taksit_sira": None,
            "taksit_sayisi": None,
            "ekstre_kesim_tarihi": (g.get("mahsup_ekstreleri") or [None])[0],
            "son_odeme_tarihi": None,
            "plan_vadesi": None,
            "banka_vadesi": None,
            "borc": SIFIR,
            "odeme": SIFIR,
            "bakiye": SIFIR,
            "kalan": SIFIR,
            "odeme_id": None,
            "taksit_id": None,
            **_cari_bos(uygulanmaz=True),
        })

    # Kesimden sonra / rapor tarihine kadar önceki borç ödemeleri → yürüyen bakiyede
    # (geçmiş kesim tutarını değiştirmez; devir satırı kesim anındaki tutarı korur)
    ekstra_odeme = max(SIFIR, _d(devir_kesimde - devir_rapor))
    if ekstra_odeme > 0:
        # Net düşüşü tek satırda gösterme; mahsup detayından kesim sonrası olanları ekle
        for o in onceki_odeme_mahsup:
            ot = o.get("tarih")
            if isinstance(kesim, date) and isinstance(ot, date) and ot > kesim and ot <= rapor_tarihi:
                hareketler.append({
                    "satir_turu": "ODEME_ONCEKI",
                    "kaynak_tarihi": ot,
                    "yansima_tarihi": ot,
                    "tarih": ot,
                    "vade_tarihi": None,
                    "belge": o.get("belge_no") or "",
                    "aciklama": f"Önceki dönem mahsubu ({_d(o.get('mahsup'))})",
                    "taksit_no": "",
                    "taksit_sira": None,
                    "taksit_sayisi": None,
                    "ekstre_kesim_tarihi": o.get("ekstre_kesim_tarihi"),
                    "son_odeme_tarihi": None,
                    "plan_vadesi": None,
                    "banka_vadesi": None,
                    "borc": SIFIR,
                    "odeme": _d(o.get("mahsup")),
                    "bakiye": SIFIR,
                    "kalan": SIFIR,
                    "odeme_id": o.get("id"),
                    "taksit_id": None,
                    **_cari_bos(uygulanmaz=True),
                })

    hareketler.sort(
        key=lambda r: (
            r.get("tarih") or date.min,
            0 if r.get("satir_turu") == "DEVIR" else 1,
            str(r.get("belge") or ""),
            int(r.get("taksit_sira") or 0),
        )
    )
    # Açılış 0; devir satırı borç olarak girer (çift sayılmaz)
    hareketler = _yuruyen_bakiye(hareketler, acilis=SIFIR)
    kapanis = hareketler[-1]["bakiye"] if hareketler else SIFIR

    # Kalan ödenecek = yürüyen kapanışın borç mutlağı (eksi bakiye → pozitif kalan)
    donem_kalan = max(SIFIR, _d(-kapanis)) if kapanis < 0 else SIFIR
    _ = ekstra_odeme  # kesim sonrası önceki mahsup yürüyen bakiyede ODEME_ONCEKI satırlarıyla yansır

    asgari = detay.get("asgari_tutar")
    asgari_odenen = _d(detay.get("asgari_odenen") or 0)
    kalan_asgari = None
    if asgari is None:
        asgari_metin = "Tanımlanmadı"
    else:
        asgari_d = _d(asgari)
        kalan_asgari = max(SIFIR, asgari_d - asgari_odenen)
        asgari_metin = str(asgari_d)

    donem_etiket = (
        kesim.strftime("%Y%m%d")
        if isinstance(kesim, date)
        else "gecici"
    )
    pb = (ozet.get("para_birimi") or para_birimi or "TRY").upper()
    hesap_borc = ozet.get("hesap_borc")
    hesap_bakiyesi = None if hesap_borc is None else _d(-_d(hesap_borc))  # eksi borç

    donem_dagilimi = _donem_dagilimi(int(kredi_karti_id), bugun=rapor_tarihi)
    return {
        "mod": "ekstre",
        "kapsam": (
            "Seçili ekstre: dönem harcamaları + önceki dönemden kalan bakiye. "
            "«Ödenen» yalnızca bu ekstreye mahsup edilen gerçek ödemelerdir; "
            "dönem tarihine denk gelen ama başka borcu kapatan ödemeler «Diğer ekstreye "
            "mahsup edilen ödeme» olarak ayrıca listelenir; bu ekstrenin ödenenine "
            "ve bakiyesine ikinci kez yazılmaz. "
            "Kullanılan limit kart ekranı ile aynıdır."
        ),
        "rapor_tarihi": rapor_tarihi,
        "banka_adi": banka_adi,
        "kart_adi": kart_adi,
        "maskeli_no": maskeli_no,
        "para_birimi": pb,
        "kesin": bool(detay.get("kesin")),
        "gecici": not bool(detay.get("kesin")),
        "kesim_tarihi": gosterilen_kesim,
        "planlanan_kesim": detay.get("planlanan_kesim") or detay.get("kesim_tarihi"),
        "kesim_kaynak": (detay.get("kesim_katmani") or {}).get("kesim_kaynak") or "standart",
        "onceki_gercek_kesim": (detay.get("kesim_katmani") or {}).get("onceki_kesim"),
        "onceki_kesim_kaynak": (detay.get("kesim_katmani") or {}).get("onceki_kaynak"),
        "kesim_uyari": " ".join(
            p for p in (detay.get("kesim_uyari_mesaji"), detay.get("odeme_uyarisi")) if p
        ),
        "kayitli_ekstre_toplami": kayitli_toplam,
        "hesaplanan_donem_harcamasi": detay.get("hesaplanan_donem_harcamasi"),
        "eklenen_satir": detay.get("eklenen_satir"),
        "cikan_satir": detay.get("cikan_satir"),
        "kesim_version": (detay.get("kesim_katmani") or {}).get("version") or 0,
        "donem_baslangic": detay.get("donem_baslangic"),
        "donem_bitis": detay.get("donem_bitis"),
        "son_odeme_tarihi": detay.get("son_odeme_tarihi"),
        "planlanan_son_odeme": detay.get("planlanan_son_odeme"),
        "donem_borc": kesim_tutari,
        "kesim_tutari": kesim_tutari,
        "donem_harcamalari": kesim_tutari,
        "onceki_devir": devir_kesimde,
        "onceki_devir_rapor": devir_rapor,
        "onceki_devir_detay": onceki_detay,
        "donem_odenen": donem_odenen,
        "donem_kalan": donem_kalan,
        "kalan_odenecek": donem_kalan,
        "kapanis_bakiye": kapanis,
        "toplam_kart_borcu": _d(ozet.get("toplam_borc")),
        "hesap_bakiyesi": hesap_bakiyesi,
        "hesap_borc": _d(hesap_borc) if hesap_borc is not None else None,
        "kullanilan_limit": _d(ozet.get("kullanilan")),
        "gelecek_taksit_toplami": _d(ozet.get("kesilmemis")),
        "kesilmis_kalan": _d(ozet.get("kesilmis_kalan")),
        "asgari_tutar": _d(asgari) if asgari is not None else None,
        "asgari_metin": asgari_metin,
        "asgari_odenen": asgari_odenen,
        "kalan_asgari": kalan_asgari,
        "limit": ozet.get("limit"),
        "limit_tanimli": bool(ozet.get("limit_tanimli")),
        "kullanilabilir": ozet.get("kullanilabilir"),
        "hareketler": hareketler,
        "odemeler": odeme_satirlari,
        "odeme_gruplari": odeme_gruplari,
        "onceki_odeme_mahsuplari": onceki_odeme_mahsup,
        "onceki_odeme_gruplari": onceki_odeme_gruplari,
        "diger_ekstreye_mahsup_odemeler": diger_odeme_gruplari,
        "gelecek_taksitler": [],
        "gelecek_donemler": donem_dagilimi,
        "donem_dagilimi": donem_dagilimi,
        "dosya_kok": (
            f"KK_Ekstre_{maskeli_no.replace('*', '')}_{donem_etiket}_"
            f"{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        ),
        "cvv": None,
        "kart_numarasi": None,
    }


def _rapor_tarih_araligi(
    *,
    kredi_karti_id: int,
    banka_adi: str,
    kart_adi: str,
    maskeli_no: str,
    para_birimi: str,
    banka_karti_id: int | None,
    ozet: dict,
    rapor_tarihi: date,
    baslangic: date,
    bitis: date,
    tum_donemler: list[dict],
) -> dict[str, Any]:
    """Yansıma tarihine göre iki tarih arası hareket; açılış bakiyesi + yürüyen bakiye.

    Kesilmiş ekstre değildir. Özet etiketleri aralık kapsamını anlatır; mahsup
    dilimleri tek banka ödemesi olarak gruplanır (mükerrer mali etki yok).
    """
    # Asıl banka ödeme tutarları (tüm dönem mahsup dilimleri)
    toplu_tutar_map: dict[str, Decimal] = {}
    for d in tum_donemler:
        for o in d.get("odemeler") or []:
            if o.get("iptal"):
                continue
            fb = (o.get("finans_belge_no") or o.get("belge_no") or "").strip()
            if not fb:
                continue
            toplu_tutar_map[fb] = _d(toplu_tutar_map.get(fb, SIFIR) + _d(o.get("tutar")))

    # Açılış: başlangıçtan önce yansıyan borç − ödemeler (kart işareti eksi borç)
    acilis_borc = SIFIR
    acilis_odeme = SIFIR
    borc_hareketler: list[dict] = []
    odeme_satirlari: list[dict] = []
    for d in tum_donemler:
        donem_kesim = d.get("kesim_tarihi") if isinstance(d.get("kesim_tarihi"), date) else None
        for s in d.get("detay_satirlari") or []:
            y = s.get("taksit_vade_tarihi") or s.get("islem_tarihi")
            if not isinstance(y, date):
                continue
            row = _satirdan_hareket(s)
            if y < baslangic:
                acilis_borc += _d(row["borc"])
                acilis_odeme += _d(row["odeme"])
            elif baslangic <= y <= bitis:
                borc_hareketler.append(row)
        for o in d.get("odemeler") or []:
            if o.get("iptal"):
                continue
            ot = o.get("tarih")
            if not isinstance(ot, date):
                continue
            tut = _d(o.get("tutar"))
            if ot < baslangic:
                acilis_odeme += tut
            elif baslangic <= ot <= bitis:
                odeme_satirlari.append(
                    _odeme_detay_satiri(o, ekstre_kesim=donem_kesim, mahsup=tut)
                )

    # Aralık borçları: yeni alışveriş + döneme yansıyan taksitler (0 alışveriş taksiti gizlemez)
    aralik_borc = sum((_d(h.get("borc")) for h in borc_hareketler), SIFIR)
    taksit_borc = SIFIR
    tek_cekim_borc = SIFIR
    for h in borc_hareketler:
        sayi = h.get("taksit_sayisi")
        try:
            coklu = int(sayi or 0) > 1
        except (TypeError, ValueError):
            coklu = False
        tn = str(h.get("taksit_no") or "")
        if not coklu and "/" in tn:
            try:
                _sira, toplam = tn.split("/", 1)
                coklu = int(toplam) > 1
            except (ValueError, TypeError):
                coklu = False
        if coklu:
            taksit_borc += _d(h.get("borc"))
        else:
            tek_cekim_borc += _d(h.get("borc"))

    odeme_gruplari = _odeme_grupla(odeme_satirlari, toplu_tutar_map=toplu_tutar_map)
    # Hareket listesinde her banka ödemesi tek mali etki (paylar ödeme panelinde)
    odeme_hareketler: list[dict] = []
    for g in odeme_gruplari:
        ot = g.get("tarih")
        if not isinstance(ot, date):
            continue
        odeme_hareketler.append({
            "satir_turu": "ODEME",
            "kaynak_tarihi": ot,
            "yansima_tarihi": ot,
            "tarih": ot,
            "vade_tarihi": None,
            "belge": g.get("asıl_odeme_belgesi") or g.get("belge_no") or "",
            "aciklama": _odeme_aciklama_temiz(g.get("aciklama")) or "Kart ödemesi",
            "taksit_no": "",
            "taksit_sira": None,
            "taksit_sayisi": None,
            "ekstre_kesim_tarihi": None,
            "son_odeme_tarihi": None,
            "plan_vadesi": None,
            "banka_vadesi": None,
            "borc": SIFIR,
            "odeme": _d(g.get("toplu_odeme_tutari")),
            "bakiye": SIFIR,
            "kalan": SIFIR,
            "odeme_id": None,
            "taksit_id": None,
            "odeme_grup_anahtar": g.get("grup_anahtar"),
            **_cari_bos(uygulanmaz=True),
        })

    donem_odenen = sum((_d(g.get("mahsup_toplam")) for g in odeme_gruplari), SIFIR)
    hareketler = list(borc_hareketler) + odeme_hareketler

    acilis_net = _d(-(acilis_borc - acilis_odeme))  # eksi = borç
    onceki_devir = max(SIFIR, -acilis_net)
    hareketler.sort(
        key=lambda r: (
            r.get("tarih") or date.min,
            0 if r.get("satir_turu") == "ODEME" else 1,
            str(r.get("belge") or ""),
        )
    )
    baslangic_satir = [{
        "satir_turu": "ACILIS",
        "kaynak_tarihi": None,
        "yansima_tarihi": baslangic,
        "tarih": baslangic,
        "vade_tarihi": None,
        "belge": "",
        "aciklama": (
            f"Açılış / devir ({baslangic.strftime('%d.%m.%Y')} öncesi) — "
            f"borç {_d(acilis_borc)} − ödeme {_d(acilis_odeme)}"
        ),
        "taksit_no": "",
        "taksit_sira": None,
        "taksit_sayisi": None,
        "ekstre_kesim_tarihi": None,
        "son_odeme_tarihi": None,
        "plan_vadesi": None,
        "banka_vadesi": None,
        "borc": max(SIFIR, -acilis_net) if acilis_net < 0 else SIFIR,
        "odeme": max(SIFIR, acilis_net) if acilis_net > 0 else SIFIR,
        "bakiye": SIFIR,
        "kalan": SIFIR,
        "odeme_id": None,
        "taksit_id": None,
        **_cari_bos(uygulanmaz=True),
    }]
    # Açılış satırı bakiyeyi kursun: acilis 0'dan başla, açılış satırı borç/ödeme taşır
    tum = _yuruyen_bakiye(baslangic_satir + hareketler, acilis=SIFIR)
    kapanis = tum[-1]["bakiye"] if tum else SIFIR
    pb = (ozet.get("para_birimi") or para_birimi or "TRY").upper()
    hesap_borc = ozet.get("hesap_borc")
    kapsam_ek = (
        f" Aralıktaki borç {_d(aralik_borc)} TL"
        f" (tek çekim/yeni {_d(tek_cekim_borc)} · taksit {_d(taksit_borc)})."
        if aralik_borc > 0 or taksit_borc > 0 or tek_cekim_borc > 0
        else " Aralıktaki yeni borç hareketi yok (taksit/alışveriş 0)."
    )
    return {
        "mod": "tarih_araligi",
        "kapsam": (
            f"İki tarih arası hareket raporu: yansıma tarihi "
            f"{baslangic.strftime('%d.%m.%Y')}–{bitis.strftime('%d.%m.%Y')} (uçlar dahil). "
            "Kesilmiş ekstre raporu değildir; açılış bakiyesi aralık öncesi neti gösterir."
            f"{kapsam_ek} "
            "Kesim / son ödeme bu modda uygulanmaz."
        ),
        "ozet_etiketleri": {
            "kesim_tutari": "Aralıktaki kart borçları",
            "onceki_devir": "Aralık öncesi açılış borcu",
            "odenen": "Aralıktaki kart ödemeleri",
            "kalan": "Aralık sonu borç",
            "kullanilan_limit": "Kullanılan limit",
            "hesap_bakiyesi": "Hesap bakiyesi",
            "gelecek_kalan": "Gelecek taksitler",
        },
        "rapor_tarihi": rapor_tarihi,
        "banka_adi": banka_adi,
        "kart_adi": kart_adi,
        "maskeli_no": maskeli_no,
        "para_birimi": pb,
        "kesin": False,
        "gecici": True,
        "kesim_tarihi": None,
        "donem_baslangic": baslangic,
        "donem_bitis": bitis,
        "son_odeme_tarihi": None,
        "baslangic": baslangic,
        "bitis": bitis,
        "donem_borc": _d(aralik_borc),
        "kesim_tutari": _d(aralik_borc),
        "donem_harcamalari": _d(aralik_borc),
        "aralik_tek_cekim": _d(tek_cekim_borc),
        "aralik_taksit": _d(taksit_borc),
        "onceki_devir": onceki_devir,
        "onceki_devir_rapor": onceki_devir,
        "onceki_devir_detay": [
            {
                "aciklama": "Aralık öncesi yansıyan borç toplamı",
                "tutar": _d(acilis_borc),
            },
            {
                "aciklama": "Aralık öncesi ödemeler",
                "tutar": _d(acilis_odeme),
            },
            {
                "aciklama": "Açılış net borç",
                "tutar": onceki_devir,
            },
        ],
        "donem_odenen": _d(donem_odenen),
        "donem_kalan": max(SIFIR, -kapanis) if kapanis < 0 else SIFIR,
        "kalan_odenecek": max(SIFIR, -kapanis) if kapanis < 0 else SIFIR,
        "kapanis_bakiye": kapanis,
        "toplam_kart_borcu": _d(ozet.get("toplam_borc")),
        "hesap_bakiyesi": None if hesap_borc is None else _d(-_d(hesap_borc)),
        "hesap_borc": _d(hesap_borc) if hesap_borc is not None else None,
        "kullanilan_limit": _d(ozet.get("kullanilan")),
        "gelecek_taksit_toplami": _d(ozet.get("kesilmemis")),
        "kesilmis_kalan": _d(ozet.get("kesilmis_kalan")),
        "asgari_tutar": None,
        "asgari_metin": "—",
        "asgari_odenen": SIFIR,
        "kalan_asgari": None,
        "limit": ozet.get("limit"),
        "limit_tanimli": bool(ozet.get("limit_tanimli")),
        "kullanilabilir": ozet.get("kullanilabilir"),
        "hareketler": tum,
        "odemeler": odeme_satirlari,
        "odeme_gruplari": odeme_gruplari,
        "onceki_odeme_mahsuplari": [],
        "onceki_odeme_gruplari": [],
        "gelecek_taksitler": [],
        "gelecek_donemler": _donem_dagilimi(int(kredi_karti_id), bugun=rapor_tarihi),
        "donem_dagilimi": _donem_dagilimi(int(kredi_karti_id), bugun=rapor_tarihi),
        "dosya_kok": (
            f"KK_Hareket_{maskeli_no.replace('*', '')}_"
            f"{baslangic.strftime('%Y%m%d')}_{bitis.strftime('%Y%m%d')}_"
            f"{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        ),
        "cvv": None,
        "kart_numarasi": None,
    }


def excel_kaydet(rapor: dict, yol: str | Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Border, Font, Side
    from openpyxl.utils import get_column_letter

    yol = Path(yol)
    kenar = Border(
        left=Side(style="thin", color="C6CCD3"),
        right=Side(style="thin", color="C6CCD3"),
        top=Side(style="thin", color="C6CCD3"),
        bottom=Side(style="thin", color="C6CCD3"),
    )
    wb = Workbook()
    ws = wb.active
    ws.title = "Özet"
    ws.append(["Firma Kredi Kartı Hesap Ekstresi"])
    ws["A1"].font = Font(bold=True, size=14)
    et = rapor.get("ozet_etiketleri") or {}
    tarih_modu = (rapor.get("mod") or "") == "tarih_araligi"
    satirlar = [
        ("Mod", rapor.get("mod")),
        ("Kapsam", rapor.get("kapsam")),
        ("Rapor tarihi", rapor["rapor_tarihi"]),
        ("Banka", rapor["banka_adi"]),
        ("Kart", rapor["kart_adi"]),
        ("Kart no", rapor["maskeli_no"]),
        ("Para birimi", rapor["para_birimi"]),
        (
            "Kesim",
            "Bu modda uygulanmaz" if tarih_modu else rapor.get("kesim_tarihi"),
        ),
        ("Dönem", f"{rapor.get('donem_baslangic') or '—'} – {rapor.get('donem_bitis') or '—'}"),
        ("Planlanan kesim", rapor.get("planlanan_kesim")),
        ("Önceki gerçek kesim", rapor.get("onceki_gercek_kesim")),
        ("Kesim kaynağı", rapor.get("kesim_kaynak")),
        ("Kayıtlı ekstre toplamı", rapor.get("kayitli_ekstre_toplami")),
        ("Hesaplanan dönem harcaması", rapor.get("hesaplanan_donem_harcamasi")),
        (
            "Banka son ödeme",
            "Bu modda uygulanmaz" if tarih_modu else (rapor.get("son_odeme_tarihi") or "Tanımlanmadı"),
        ),
        (et.get("kesim_tutari") or "Kesim tutarı", float(rapor["kesim_tutari"])),
        (et.get("onceki_devir") or "Önceki dönemden devir", float(rapor.get("onceki_devir") or 0)),
        (et.get("odenen") or "Dönem ödenen", float(rapor["donem_odenen"])),
        (et.get("kalan") or "Kalan ödenecek", float(rapor["donem_kalan"])),
        ("Kapanış bakiyesi", float(rapor.get("kapanis_bakiye") or 0)),
        ("Hesap bakiyesi (eksi=borç)", float(rapor["hesap_bakiyesi"]) if rapor.get("hesap_bakiyesi") is not None else "—"),
        ("Kullanılan limit (ekran ile aynı)", float(rapor["kullanilan_limit"])),
        ("Kesilmiş ekstre kalan", float(rapor.get("kesilmis_kalan") or 0)),
        ("Gelecek dönem kalan (bilgi)", float(rapor["gelecek_taksit_toplami"])),
        ("Ekstre asgari", rapor["asgari_metin"]),
        (
            "Hesaplanan kullanılabilir limit",
            float(rapor["kullanilabilir"])
            if rapor.get("limit_tanimli") and rapor.get("kullanilabilir") is not None
            else "Tanımlanmadı",
        ),
    ]
    for etiket, deger in satirlar:
        ws.append([etiket, deger])
        for col in (1, 2):
            ws.cell(row=ws.max_row, column=col).border = kenar

    def _kenarlik_uygula(sheet, baslik_satiri: int = 1):
        for row in sheet.iter_rows(
            min_row=baslik_satiri,
            max_row=sheet.max_row,
            max_col=sheet.max_column,
        ):
            for cell in row:
                cell.border = kenar

    wh = wb.create_sheet("Hareketler")
    wh.append([
        "Kaynak tarihi", "Yansıma", "Vade", "Belge",
        "Cari Hesap Kodu", "Cari Hesap Adı", "Açıklama", "Taksit",
        "Ekstre kesim", "Son ödeme", "Borç", "Ödeme/İade", "Bakiye",
    ])
    for h in rapor["hareketler"]:
        wh.append([
            h.get("kaynak_tarihi"), h.get("yansima_tarihi") or h.get("tarih"),
            h.get("vade_tarihi"), h.get("belge"),
            h.get("cari_kodu") or "", h.get("cari_adi") or "",
            h.get("aciklama"), h.get("taksit_no"),
            h.get("ekstre_kesim_tarihi"), h.get("son_odeme_tarihi"),
            float(h["borc"]), float(h["odeme"]), float(h.get("bakiye") if h.get("bakiye") is not None else h.get("kalan") or 0),
        ])
    _kenarlik_uygula(wh)
    wh.auto_filter.ref = wh.dimensions
    wh.freeze_panes = "A2"

    wo = wb.create_sheet("Ödemeler")
    wo.append([
        "Ödeme tarihi", "Asıl ödeme belgesi", "Toplu ödeme tutarı",
        "Bu borca mahsup", "Mahsup edilen ekstre", "Kaynak", "Açıklama", "İptal",
        "Durum", "Kullanılmayan",
    ])
    for g in list(rapor.get("odeme_gruplari") or []) + list(rapor.get("onceki_odeme_gruplari") or []):
        ek = ", ".join(e.strftime("%d.%m.%Y") for e in g.get("mahsup_ekstreleri") or [])
        wo.append([
            g.get("tarih"),
            g.get("asıl_odeme_belgesi") or g.get("belge_no"),
            float(g.get("toplu_odeme_tutari") or 0),
            float(g.get("mahsup_toplam") or 0),
            ek,
            g.get("kaynak"),
            g.get("aciklama"),
            False,
            g.get("durum") or "",
            float(g.get("kullanilmayan") or 0),
        ])
        for o in g.get("paylar") or []:
            wo.append([
                o.get("tarih"), o.get("belge_no"),
                float(o.get("toplu_odeme_tutari") or 0),
                float(o.get("mahsup") or 0), o.get("ekstre_kesim_tarihi"),
                o.get("kaynak"), o.get("aciklama"), bool(o.get("iptal")),
                "", "",
            ])
    _kenarlik_uygula(wo)
    wo.freeze_panes = "A2"

    wd = wb.create_sheet("Dönem Dağılımı")
    wd.append([
        "Kesim", "Başlangıç", "Bitiş", "Son ödeme", "Taksit",
        "Kesim tutarı", "Ödenen", "Kalan", "Durum",
    ])
    for g in rapor.get("donem_dagilimi") or rapor.get("gelecek_donemler") or []:
        wd.append([
            g.get("kesim_tarihi"), g.get("donem_baslangic"), g.get("donem_bitis"),
            g.get("son_odeme_tarihi"), g.get("taksit_sayisi"),
            float(g.get("kesim_tutari") or g.get("planli_borc") or 0),
            float(g.get("odenen") or 0),
            float(g.get("kalan") or g.get("planli_borc") or 0),
            g.get("durum") or g.get("etiket"),
        ])
    _kenarlik_uygula(wd)
    wd.freeze_panes = "A2"

    wf = wb.create_sheet("Faiz Detayı")
    wf.append(["Bilgi", "Değer"])
    wf.append([
        "Not",
        "Faiz tahakkuku bu raporda yapılmaz. Doğrulanmış profil yoksa tutar uydurulmaz.",
    ])
    _kenarlik_uygula(wf)

    for sheet in wb.worksheets:
        for col in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(col)].width = 18

    yol.parent.mkdir(parents=True, exist_ok=True)
    wb.save(yol)
    return yol


def pdf_kaydet(rapor: dict, yol: str | Path) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas as pdf_canvas

    yol = Path(yol)
    yol.parent.mkdir(parents=True, exist_ok=True)
    font = "Helvetica"
    try:
        pdfmetrics.registerFont(TTFont("ArialTR", "C:/Windows/Fonts/arial.ttf"))
        font = "ArialTR"
    except Exception:
        pass

    c = pdf_canvas.Canvas(str(yol), pagesize=landscape(A4))
    genislik, yukseklik = landscape(A4)
    y = yukseklik - 15 * mm

    def satir(metin, *, boyut=10, dx=15 * mm):
        nonlocal y
        c.setFont(font, boyut)
        c.drawString(dx, y, str(metin)[:150])
        y -= (boyut + 4)

    c.setFont(font, 14)
    c.drawString(15 * mm, y, "FİRMA KREDİ KARTI HESAP EKSTRESİ")
    y -= 8 * mm
    satir(f"{rapor['banka_adi']} / {rapor['kart_adi']} / {rapor['maskeli_no']}", boyut=11)
    satir(
        f"Rapor: {rapor['rapor_tarihi'].strftime('%d.%m.%Y')}  ·  PB: {rapor['para_birimi']}  ·  "
        f"{'Kesinleşmiş' if rapor['kesin'] else 'Geçici / güncel'}  ·  Mod: {rapor.get('mod')}"
    )
    pdf_tarih = (rapor.get("mod") or "") == "tarih_araligi"
    et_pdf = rapor.get("ozet_etiketleri") or {}
    satir(
        f"Kesim: {'Bu modda uygulanmaz' if pdf_tarih else (rapor.get('kesim_tarihi') or '—')}  ·  "
        f"Planlanan: {rapor.get('planlanan_kesim') or '—'}  ·  "
        f"Önceki: {rapor.get('onceki_gercek_kesim') or '—'}  ·  "
        f"Dönem: {rapor.get('donem_baslangic') or '—'} – {rapor.get('donem_bitis') or '—'}  ·  "
        f"Banka son ödeme: {'Bu modda uygulanmaz' if pdf_tarih else (rapor.get('son_odeme_tarihi') or 'Tanımlanmadı')}"
    )
    satir(
        f"{et_pdf.get('kesim_tutari') or 'Kesim tutarı'}: {rapor['kesim_tutari']}  ·  "
        f"{et_pdf.get('onceki_devir') or 'Devir'}: {rapor.get('onceki_devir') or 0}  ·  "
        f"{et_pdf.get('odenen') or 'Ödenen'}: {rapor['donem_odenen']}  ·  "
        f"{et_pdf.get('kalan') or 'Kalan'}: {rapor['donem_kalan']}"
    )
    satir(
        f"Kullanılan limit: {rapor['kullanilan_limit']}  ·  "
        f"Hesap bakiyesi: {rapor.get('hesap_bakiyesi') if rapor.get('hesap_bakiyesi') is not None else '—'}  ·  "
        f"Gelecek dönem kalan: {rapor['gelecek_taksit_toplami']}"
    )
    y -= 2 * mm
    satir("Hareketler", boyut=11)
    headers = ("Yansıma", "Belge", "Cari kod", "Cari ad", "Tk", "Borç", "Ödeme", "Bakiye")
    x0 = 8 * mm
    col_w = [22 * mm, 32 * mm, 22 * mm, 48 * mm, 20 * mm, 24 * mm, 24 * mm, 24 * mm]
    satir_h = 5 * mm
    baslik_h = 7 * mm
    cizgi = colors.Color(0.776, 0.800, 0.827)  # #C6CCD3

    def _tablo_baslik_ciz():
        nonlocal y
        c.setFillColor(colors.Color(0.05, 0.15, 0.35))
        c.rect(x0, y - 2 * mm, sum(col_w), baslik_h, fill=1, stroke=0)
        c.setStrokeColor(cizgi)
        c.setLineWidth(0.6)
        c.setFillColor(colors.white)
        c.setFont(font, 8)
        x = x0
        for h, w in zip(headers, col_w):
            c.drawString(x + 1 * mm, y, h)
            c.rect(x, y - 2 * mm, w, baslik_h, fill=0, stroke=1)
            x += w
        y -= baslik_h + 1 * mm
        c.setFillColor(colors.black)

    def _hucre_izgara(y_ust: float):
        c.setStrokeColor(cizgi)
        c.setLineWidth(0.5)
        x = x0
        for w in col_w:
            c.rect(x, y_ust - satir_h + 1.5 * mm, w, satir_h, fill=0, stroke=1)
            x += w

    _tablo_baslik_ciz()
    sayfa = 1

    def _fmt_t(d):
        return d.strftime("%d.%m.%Y") if hasattr(d, "strftime") else str(d or "")

    def yeni_sayfa():
        nonlocal y, sayfa
        c.setFont(font, 8)
        c.drawRightString(genislik - 12 * mm, 8 * mm, f"Sayfa {sayfa}")
        c.showPage()
        sayfa += 1
        y = yukseklik - 15 * mm
        c.setFont(font, 9)
        c.drawString(15 * mm, y, f"{rapor['kart_adi']} / {rapor['maskeli_no']} — devam")
        y -= 10 * mm
        _tablo_baslik_ciz()

    for h in rapor["hareketler"]:
        # Ekran/Excel bilgi satırı; PDF düzeni değişmez (PDF/yazıcı koruması).
        if h.get("satir_turu") == "ODEME_DIGER":
            continue
        if y < 20 * mm:
            yeni_sayfa()
        bak = h.get("bakiye") if h.get("bakiye") is not None else h.get("kalan")
        degerler = [
            _fmt_t(h.get("yansima_tarihi") or h.get("tarih")),
            str(h.get("belge") or "")[:18],
            str(h.get("cari_kodu") or "")[:12],
            str(h.get("cari_adi") or "")[:26],
            str(h.get("taksit_no") or "")[:12],
            f"{h['borc']:,.2f}",
            f"{h['odeme']:,.2f}",
            f"{_d(bak):,.2f}",
        ]
        _hucre_izgara(y)
        c.setFillColor(colors.black)
        c.setFont(font, 7)
        x = x0
        for deger, w in zip(degerler, col_w):
            c.drawString(x + 1 * mm, y, deger)
            x += w
        y -= satir_h

    c.setFont(font, 8)
    c.drawRightString(genislik - 12 * mm, 8 * mm, f"Sayfa {sayfa}")
    c.save()
    return yol


def email_icin_hazirla(rapor: dict, klasor: str | Path) -> dict[str, Path]:
    """PDF (+ Excel) üretir; otomatik gönderim yapmaz."""
    klasor = Path(klasor)
    klasor.mkdir(parents=True, exist_ok=True)
    pdf_yol = pdf_kaydet(rapor, klasor / f"{rapor['dosya_kok']}.pdf")
    xlsx_yol = excel_kaydet(rapor, klasor / f"{rapor['dosya_kok']}.xlsx")
    return {"pdf": pdf_yol, "excel": xlsx_yol}
