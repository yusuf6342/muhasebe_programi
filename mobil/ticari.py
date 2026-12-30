"""Mobil satış faturası, alış faturası ve alış siparişi; mevcut ortak servisleri kullanır."""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from types import SimpleNamespace

from sqlalchemy import select

from database.database import get_session
from mobil import okuma, yazma
from mobil.ortak import (
    D, Hata, alanlar, aralik, bugun, gerekli, izin, kimlik, metin, norm,
    ozet_hash, pb, sayfa_listesi, sayi, simdi, tarih,
)

SIFIR = Decimal("0")
KAPALI = {"İPTAL", "IPTAL", "TASLAK", "İADE"}
YAZMA = {
    "siparis": ("siparis_yaz", "stok", "cari", "fiyat"),
    "satis_fatura": ("satis_fatura_yaz", "satis", "stok", "cari", "fiyat"),
    "alis_fatura": ("alis_fatura_yaz", "alis", "stok", "cari", "alis_fiyat"),
    "alis_siparis": ("alis_siparis_yaz", "alis_siparis", "stok", "cari", "alis_fiyat"),
    "tahsilat": ("tahsilat", "cari"),
    "odeme": ("odeme", "cari"),
}
KAYNAKLAR = {
    "siparis": ("satis_fatura", "satis"),
    "satis_irsaliye": ("satis_fatura", "satis_irsaliye"),
    "alis_siparis": ("alis_fatura", "alis_siparis"),
    "alis_irsaliye": ("alis_fatura", "alis_irsaliye"),
}
ALANLAR = {
    "cari_id", "depo_id", "sube_id", "tarih", "termin_tarihi", "para_birimi", "kur",
    "referans", "aciklama", "not", "teslimat_adresi", "teslim_sekli", "satirlar",
    "onay_toplam", "kaynak", "tedarikci_fatura_no", "tedarikci_fatura_tarihi",
    "gelis_tarihi", "kayit", "odemeler", "belge_id", "surum", "islem_saati",
    "tahsilat_tercihi", "silinen_satirlar",
}
SATIR = {
    "id", "stok_id", "hizmet_id", "birim", "miktar", "birim_fiyat", "iskonto",
    "iskonto_2", "iskonto_3", "manuel_fiyat", "kdv_dahil", "kdv_orani",
    "giris_turu", "giris_tutari", "kaynak_satir_id", "depo_id", "aciklama", "barkod", "satir_uid",
}


def yetki(tur):
    gerekli(*YAZMA[tur])


def fiyat_izni(alis: bool) -> bool:
    return izin("alis_fiyat") if alis else izin("fiyat_degistir")


def kaynak_model(tur):
    from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
    from database.models.alis_siparisi import AlisSiparisi, AlisSiparisiSatiri
    from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
    from database.models.satis_siparisi import SatisSiparisi, SatisSiparisiSatiri

    m = {
        "siparis": SatisSiparisi, "satis_irsaliye": SatisIrsaliyesi,
        "alis_siparis": AlisSiparisi, "alis_irsaliye": AlisIrsaliyesi,
    }
    if tur not in m:
        raise Hata(404, "bulunamadi", "Kaynak belge türü bulunamadı.")
    return m[tur]


def _irsaliye_model(tur):
    if tur.startswith("alis"):
        from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
        from database.models.alis_siparisi import AlisSiparisiSatiri
        return AlisIrsaliyesi, AlisIrsaliyesiSatiri, AlisSiparisiSatiri
    from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
    from database.models.satis_siparisi import SatisSiparisiSatiri
    return SatisIrsaliyesi, SatisIrsaliyesiSatiri, SatisSiparisiSatiri


def _depo_adi(obj):
    for a in ("depo", "teslim_depo", "giris_depo"):
        if hasattr(obj, a):
            return getattr(obj, a)
    return None


def _belge_no(obj):
    return getattr(obj, "siparis_no", None) or getattr(obj, "irsaliye_no", None) or getattr(obj, "fatura_no", None)


def _fiyat_al(x):
    for a in ("birim_fiyat", "birim_satis_fiyati", "birim_alis_fiyati"):
        v = getattr(x, a, None)
        if v is not None:
            return D(v)
    return SIFIR


def _stok(s, kod):
    from database.models.stok import StokKarti

    return s.scalar(select(StokKarti).where(StokKarti.stok_kodu == kod))


def _depo_id(s, ad):
    from database.models.stok import Depo

    if not ad:
        return None
    d = s.scalar(select(Depo).where(Depo.ad == ad))
    return d.id if d else None


def kaynak_veri(s, tur, bid, *, kilit=False):
    """Kaynağın faturalanabilir kalanları. Sevk edilmiş miktar irsaliyesinden faturalanır."""
    if tur not in KAYNAKLAR:
        raise Hata(404, "bulunamadi", "Kaynak belge türü bulunamadı.")
    gerekli(KAYNAKLAR[tur][1])
    m = kaynak_model(tur)
    sorgu = select(m).where(m.id == kimlik(bid, "Kaynak belge"))
    if kilit:
        sorgu = sorgu.with_for_update().execution_options(populate_existing=True)
    b = s.scalar(sorgu)
    okuma.belge_kontrol(s, b)
    if kilit:
        s.expire(b, ["satirlar"])
    irs = tur.endswith("irsaliye")
    alis = tur.startswith("alis")
    IM, IS, SS = _irsaliye_model(tur)
    satirlar = []
    for x in sorted(b.satirlar, key=lambda z: z.id):
        if kilit:
            s.execute(select(type(x).id).where(type(x).id == x.id).with_for_update())
            s.refresh(x)
        kalan = D(x.miktar) - D(x.faturalanan_miktar)
        irsaliyede = SIFIR
        if irs:
            if x.siparis_satiri_id:
                sp = s.get(SS, x.siparis_satiri_id)
                if sp is not None:
                    if kilit:
                        s.execute(select(SS.id).where(SS.id == sp.id).with_for_update())
                        s.refresh(sp)
                    if (sp.siparis.durum or "") in KAPALI:
                        kalan = SIFIR
                    else:
                        kalan = min(kalan, D(sp.miktar) - D(sp.faturalanan_miktar))
        else:
            for il in s.scalars(
                select(IS).join(IM, IS.irsaliye_id == IM.id).where(
                    IS.siparis_satiri_id == x.id,
                    IM.durum.notin_(["İPTAL", "IPTAL"]),
                )
            ):
                irsaliyede += max(SIFIR, D(il.miktar) - D(il.faturalanan_miktar))
            kalan -= irsaliyede
        if (b.durum or "") in KAPALI:
            kalan = SIFIR
        st = _stok(s, x.urun_kodu)
        r = {
            "id": x.id, "stok_id": st.id if st else None,
            "hizmet_id": getattr(x, "hizmet_id", None),
            "urun_kodu": x.urun_kodu, "urun_adi": x.urun_adi,
            "birim": x.birim or "Adet", "miktar": D(x.miktar),
            "faturalanan": D(x.faturalanan_miktar),
            "kalan": max(SIFIR, kalan), "irsaliyede_bekleyen": irsaliyede,
            "kdv_orani": D(x.kdv_orani), "aciklama": x.aciklama,
            "siparis_satiri_id": x.siparis_satiri_id if irs else x.id,
            "depo": getattr(x, "depo", None) or _depo_adi(b),
        }
        if (izin("alis_fiyat") or izin("maliyet")) if alis else izin("fiyat"):
            fiyat = _fiyat_al(x)
            if getattr(x, "fiyat_bekleniyor", False) or (irs and hasattr(b, "is_priced") and b.is_priced is False):
                fiyat = SIFIR
            r.update(
                birim_fiyat=fiyat, iskonto=D(x.iskonto_orani),
                iskonto_2=D(getattr(x, "iskonto_orani_2", 0)),
                iskonto_3=D(getattr(x, "iskonto_orani_3", 0)),
                kdv_dahil=bool(x.fiyat_kdv_dahil),
            )
        satirlar.append(r)
    depo = _depo_adi(b)
    v = {
        "id": b.id, "tur": tur, "belge_no": _belge_no(b),
        "tarih": getattr(b, "siparis_tarihi", None) or getattr(b, "irsaliye_tarihi", None),
        "cari_id": b.cari_id, "cari": b.cari.unvan if b.cari else "",
        "durum": b.durum, "depo": depo, "depo_id": _depo_id(s, depo),
        "sube_id": b.sube_id, "para_birimi": pb(getattr(b, "para_birimi", None)),
        "kur": D(getattr(b, "kur", None) or 1),
        "teslimat_adresi": getattr(b, "teslimat_adresi", None) or getattr(b, "sevk_adresi", None)
        or getattr(b, "teslim_adresi", None) or "",
        "teslim_sekli": getattr(b, "teslim_sekli", None) or getattr(b, "sevkiyat_yontemi", None) or "",
        "aciklama": b.aciklama or "", "satirlar": satirlar,
    }
    # Sürüm, kullanıcının fiyat görme yetkisinden bağımsız olarak gerçek kaydı temsil eder.
    ham = {
        "id": b.id, "durum": b.durum, "cari": b.cari_id, "depo": depo,
        "sube": b.sube_id, "para": v["para_birimi"], "kur": v["kur"],
        "satirlar": [
            [x.id, x.urun_kodu, str(D(x.miktar).normalize()), x.birim,
             str(_fiyat_al(x).normalize()), str(D(x.kdv_orani).normalize()),
             str(D(x.faturalanan_miktar).normalize()),
             str(D(getattr(x, "irsaliyelenen_miktar", 0)).normalize()),
             str(D(x.iskonto_orani).normalize()),
             str(D(getattr(x, "iskonto_orani_2", 0)).normalize()),
             str(D(getattr(x, "iskonto_orani_3", 0)).normalize()),
             bool(x.fiyat_kdv_dahil)]
            for x in sorted(b.satirlar, key=lambda z: z.id)
        ],
    }
    v["surum"] = ozet_hash(ham)[:32]
    return v


def kaynak_detay(tur, bid):
    with get_session() as s:
        return kaynak_veri(s, tur, bid)


def kaynak_liste(tur, q):
    if tur not in KAYNAKLAR:
        raise Hata(404, "bulunamadi", "Kaynak belge türü bulunamadı.")
    gerekli(KAYNAKLAR[tur][1])
    m = kaynak_model(tur)
    with get_session() as s:
        sorgu = okuma.belge_kapsami(s, select(m), m)
        sorgu = sorgu.where(m.durum.notin_(list(KAPALI)))
        if q.get("cari_id"):
            sorgu = sorgu.where(m.cari_id == kimlik(q["cari_id"], "Cari"))
        sonuc = []
        for b in s.scalars(sorgu.order_by(m.id.desc())):
            if not okuma._eslesir(q.get("q") or "", _belge_no(b), b.cari.unvan if b.cari else ""):
                continue
            if not any(D(x.miktar) > D(x.faturalanan_miktar) for x in b.satirlar):
                continue
            v = kaynak_veri(s, tur, b.id)
            if any(x["kalan"] > 0 for x in v["satirlar"]):
                sonuc.append({a: v[a] for a in ("id", "tur", "belge_no", "tarih", "cari_id", "cari", "durum", "depo")})
        return sayfa_listesi(sonuc, q)


def alis_fiyati(st, birim, para, kur):
    """Karttaki alış fiyatı; KDV hariç birim fiyat olarak döner."""
    from database.fiyat_esas_service import haric_birim_fiyat
    from database.stok_service import StokService

    carpan = D(StokService.birim_carpani_kesin(st, birim))
    kdv = D(st.kdv_orani) if st.kdv_orani is not None else Decimal("20")
    b = next((x for x in st.birimler or [] if norm(x.birim_adi) == norm(birim) and x.aktif is not False), None)
    if b is not None and b.alis_fiyati is not None and D(b.alis_fiyati) > 0:
        p, kaynak_pb = D(b.alis_fiyati), "TRY"
    else:
        f = next((x for x in st.fiyatlar or [] if x.fiyat_adi == "ALIŞ FİYATI"), None)
        if f is None or D(f.tutar) <= 0:
            return None
        p = haric_birim_fiyat(D(f.tutar), kdv, (f.kdv_durumu or "").upper() == "DAHIL") * carpan
        kaynak_pb = pb(f.para_birimi)
    if kaynak_pb != pb(para):
        if kaynak_pb != "TRY":
            return None
        if not kur:
            raise Hata(422, "kur_yok", f"{para} kuru bulunamadı.")
        p = p / D(kur)
    return p.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def urun_fiyati(q):
    from database.models.hizmet import HizmetKarti
    from database.models.stok import StokKarti
    from database.stok_service import StokService

    tur = q.get("tur") or "satis_fatura"
    if tur not in ("siparis", "satis_fatura", "alis_fatura", "alis_siparis"):
        raise Hata(400, "gecersiz", "Belge türü geçersiz.")
    yetki(tur)
    alis = tur.startswith("alis")
    para = pb(q.get("para_birimi"))
    gun = tarih(q["tarih"]) if q.get("tarih") else bugun()
    k = okuma.kur_bilgisi(para, gun)
    with get_session() as s:
        cari = okuma.cari_getir(s, q["cari_id"], aktif=True) if q.get("cari_id") else None
        if q.get("hizmet_id"):
            h = s.get(HizmetKarti, kimlik(q["hizmet_id"], "Hizmet"))
            if h is None or not h.aktif:
                raise Hata(404, "bulunamadi", "Hizmet bulunamadı.")
            p = D(h.alis_fiyati if alis else h.satis_fiyati)
            if para != "TRY":
                p = (p / D(k["kur"])).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            return {"birim": h.birim or "Adet", "birimler": [h.birim or "Adet"],
                    "birim_fiyat": p if p > 0 else None, "kdv_orani": D(h.kdv_orani),
                    "kdv_dahil": False, "ad": h.hizmet_adi, "kod": h.hizmet_kodu}
        st = s.get(StokKarti, kimlik(q.get("stok_id"), "Ürün"))
        if st is None or st.is_deleted or not st.aktif:
            raise Hata(404, "bulunamadi", "Ürün bulunamadı.")
        birim = q.get("birim") or st.birim or "Adet"
        StokService.birim_carpani_kesin(st, birim)
        if alis:
            p = alis_fiyati(st, birim, para, k["kur"])
        else:
            p = okuma.fiyat(st, birim, cari, para, {para: D(k["kur"])} if para != "TRY" else {})
        birimler = [st.birim or "Adet"]
        for b in st.birimler or []:
            uygun = b.alis_kullanilabilir if alis else b.satis_kullanilabilir
            if b.aktif is not False and uygun is not False and b.birim_adi not in birimler:
                birimler.append(b.birim_adi)
        return {"birim": birim, "birimler": birimler, "birim_fiyat": p,
                "kdv_orani": D(st.kdv_orani) if st.kdv_orani is not None else Decimal("20"),
                "kdv_dahil": False, "ad": st.stok_adi, "kod": st.stok_kodu}


def hizmetler(q):
    from database.models.hizmet import HizmetKarti

    tur = q.get("tur") or "satis_fatura"
    if tur not in ("satis_fatura", "alis_fatura"):
        raise Hata(400, "gecersiz", "Hizmet satırı yalnız faturalarda kullanılabilir.")
    yetki(tur)
    with get_session() as s:
        liste = []
        for h in s.scalars(select(HizmetKarti).where(HizmetKarti.aktif.is_(True)).order_by(HizmetKarti.hizmet_adi)):
            if okuma._eslesir(q.get("q") or "", h.hizmet_kodu, h.hizmet_adi):
                liste.append({"id": h.id, "kod": h.hizmet_kodu, "ad": h.hizmet_adi,
                              "birim": h.birim, "tur": h.hizmet_turu, "kdv_orani": h.kdv_orani})
        return sayfa_listesi(liste, q)


def _bool(v, ad):
    if not isinstance(v, bool):
        raise Hata(400, "gecersiz", f"{ad} geçersiz.")
    return v


def giris_fiyati(r, miktar, iskontolar, kdv, dahil):
    """B/H/D ve satır tutarı girişini ortak fiyat servisiyle birim fiyata çevirir."""
    from database.fiyat_esas_service import (
        b_miktara_bol, h_ciplak_fiyat, net_tutardan_birim_fiyat,
    )

    tur = r.get("giris_turu") or "birim"
    if tur == "birim":
        return sayi(r.get("birim_fiyat"), "Birim fiyat", olcek=4), dahil
    t = sayi(r.get("giris_tutari"), "Girilen tutar", minimum=Decimal("0.0001"), olcek=4)
    if tur in ("net", "brut"):
        hedef_dahil = tur == "brut"
        p = net_tutardan_birim_fiyat(
            hedef=format(t, "f"), miktar=miktar, iskonto1=iskontolar[0],
            iskonto2=iskontolar[1], iskonto3=iskontolar[2], kdv_orani=kdv,
            fiyat_kdv_dahil=hedef_dahil, hedef_kdv_dahil=hedef_dahil,
        )
        dahil = hedef_dahil
    elif tur == "B":
        p = b_miktara_bol(format(t, "f"), miktar)
    elif tur == "H":
        p = h_ciplak_fiyat(format(t, "f"), kdv)
        dahil = False
    elif tur == "D":
        p = t
        dahil = True
    else:
        raise Hata(400, "gecersiz", "Fiyat giriş türü geçersiz.")
    return D(p).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), dahil


def kur_al(para, gun):
    if not re.fullmatch(r"[A-Z]{3}", para):
        raise Hata(400, "gecersiz", "Para birimi geçersiz.")
    try:
        k = okuma.kur_bilgisi(para, gun)
    except ValueError as exc:
        raise Hata(422, "kur_yok", f"{para} kuru bulunamadı.") from exc
    if k is None or D(k.get("kur")) <= 0:
        raise Hata(422, "kur_yok", f"{para} kuru bulunamadı.")
    return k


def aciklama_birlestir(v, tur):
    parca = []
    a = metin(v.get("aciklama"), "Açıklama", 1000)
    n = metin(v.get("not"), "Not", 1000)
    ref = metin(v.get("referans"), "Belge referansı", 100)
    if a:
        parca.append(a)
    if n:
        parca.append("Not: " + n)
    if ref and tur != "siparis":
        parca.append("Referans: " + ref)
    return "\n".join(parca)


def saat_al(v, gun):
    saat = metin(v.get("islem_saati"), "İşlem saati", 8)
    if saat and not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?", saat):
        raise Hata(422, "saat", "İşlem saati geçersiz.")
    if saat:
        return saat
    return simdi().strftime("%H:%M:%S") if gun == bugun() else None


def _model(tur):
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.alis_siparisi import AlisSiparisi
    from database.models.satis_faturasi import SatisFaturasi

    return {"satis_fatura": SatisFaturasi, "alis_fatura": AlisFaturasi, "alis_siparis": AlisSiparisi}[tur]


def belge_surumu(b) -> str:
    return ozet_hash({
        "id": b.id, "v": getattr(b, "row_version", None), "durum": b.durum,
        "onay": bool(getattr(b, "onaylandi", False)), "cari": b.cari_id,
        "satirlar": [[x.id, str(D(x.miktar).normalize()), str(_fiyat_al(x).normalize())] for x in b.satirlar],
    })[:32]


def _konsinye_tahsisi_var(b) -> bool:
    from sqlalchemy.orm import object_session

    from database.konsinye_satis_service import satis_tahsisleri, satis_tahsisleri_oku

    from database import satis_lot_service as sls

    s = object_session(b)
    if s is not None:
        return bool(satis_tahsisleri(s, b.id)) or sls.manuel_var(s, b.id)
    lotlar = {}
    return bool(satis_tahsisleri_oku(b.id, lotlar)) or any(l[0]["tur"] == sls.MANUEL for l in lotlar.values())


def duzeltme_mi(tur, b) -> bool:
    """Mali etkisi oluşmuş fatura ortak satır farkı servisiyle düzeltilir."""
    if b is None or tur not in ("satis_fatura", "alis_fatura"):
        return False
    if getattr(b, "onaylandi", False):
        return True
    if tur == "alis_fatura":
        from sqlalchemy.orm import object_session

        from database.fatura_duzeltme_service import alis_uygun

        s = object_session(b)
        return s is not None and alis_uygun(s, b)
    return False


def duzenlenebilir(tur, b) -> bool:
    if (b.durum or "") in ("İPTAL", "IPTAL"):
        return False
    if tur == "alis_siparis":
        return not b.odemeler and not any(
            D(x.irsaliyelenen_miktar) > 0 or D(x.faturalanan_miktar) > 0 for x in b.satirlar)
    if duzeltme_mi(tur, b):
        return True
    if tur == "satis_fatura":
        return (not b.onaylandi and not b.tahsilatlar and not b.genel_islem_turu
                and not any(getattr(x, "konsinye_teslim_satiri_id", None) for x in b.satirlar)
                and not _konsinye_tahsisi_var(b))
    return False


def tahsilat_tercihi(tur, v):
    """Yeni satış faturasının oluşturma tercihi. Fatura kaydı kendisi tahsilat oluşturmaz."""
    from database.kayit_kaynagi import TERCIHLER

    tercih = v.get("tahsilat_tercihi")
    if tur != "satis_fatura":
        if tercih is not None:
            raise Hata(400, "gecersiz_alan", "Tahsilat tercihi yalnız satış faturasında kullanılır.")
        return None
    if v.get("odemeler"):
        if tercih == "acik_hesap":
            raise Hata(422, "acik_hesap_celiskisi",
                       "Açık Hesap seçilen faturaya tahsilat satırı eklenemez. Tahsilat satırlarını kaldırın.")
        raise Hata(422, "tahsilat_ayri",
                   "Satış faturası kaydı tahsilat oluşturmaz. Tahsilatı fatura kaydından sonra açılan makbuzla kaydedin.")
    if tercih is None:
        return None
    if v.get("belge_id"):
        raise Hata(422, "tahsilat_tercihi", "Kayıtlı faturanın oluşturma tercihi değiştirilemez.")
    if not isinstance(tercih, str) or tercih not in TERCIHLER:
        raise Hata(422, "tahsilat_tercihi", "Tahsilat tercihi geçersiz.")
    if tercih == "sonra_tahsilat" and not all(izin(y) for y in YAZMA["tahsilat"]):
        raise Hata(403, "tahsilat_yetkisi", "Tahsilat yetkiniz yok. Satışı Açık Hesap olarak kaydedebilirsiniz.")
    return tercih


def hazirla(tur, v, ctx=None, *, onizleme=False):
    from database.cari_service import CariService
    from database.doviz_service import DovizService
    from database.models.hizmet import HizmetKarti
    from database.models.stok import StokKarti
    from database.satis_siparisi_service import satir_hesapla
    from database.stok_service import StokService

    yetki(tur)
    alanlar(v, ALANLAR)
    tercih = tahsilat_tercihi(tur, v)
    alis = tur.startswith("alis")
    fatura = tur in ("satis_fatura", "alis_fatura")
    satirlar = v.get("satirlar")
    if not isinstance(satirlar, list) or not satirlar:
        raise Hata(422, "gecersiz", "En az bir ürün veya hizmet ekleyin.")
    if len(satirlar) > 200:
        raise Hata(422, "gecersiz", "Bir belgede en fazla 200 satır olabilir.")
    kayit = v.get("kayit") or "kesin"
    if kayit not in ("kesin", "onaya_gonder"):
        raise Hata(400, "gecersiz", "Kayıt türü geçersiz.")
    para = pb(v.get("para_birimi"))
    if tur == "alis_siparis" and para != "TRY":
        raise Hata(422, "para_birimi", "Mevcut alış siparişi servisi TRY ile kayıt yapar.")
    gun = tarih(v.get("tarih") or bugun().isoformat())
    kur = None
    if fatura and v.get("belge_id") and para != "TRY":
        with get_session() as s:
            b0 = s.get(_model(tur), kimlik(v["belge_id"], "Belge"))
            if b0 is not None and duzeltme_mi(tur, b0) and pb(b0.para_birimi) == para:
                okuma.belge_kontrol(s, b0)
                kur = {"para_birimi": para, "kur": D(b0.kur), "kur_tarihi": b0.kur_tarihi,
                       "kur_kaynagi": b0.kur_kaynagi}
    kur = kur or kur_al(para, gun)
    if v.get("kur") not in (None, ""):
        gelen_kur = sayi(v["kur"], "Kur", minimum=Decimal("0.000001"), olcek=6)
        if gelen_kur != D(kur["kur"]):
            raise Hata(409, "kur_degisti", "Kur değişti. Güncel kurla yeniden önizleyin.", kur)

    with get_session() as s:
        cari = okuma.cari_getir(s, v.get("cari_id"), aktif=True)
        if not CariService.evrak_cari_mi(cari.cari_turu):
            raise Hata(422, "cari", "Seçilen kart belge carisi olarak kullanılamaz.")
        depo = okuma.depo_getir(s, v.get("depo_id"))
        eski = None
        duzeltme = False
        if v.get("belge_id"):
            eski = s.get(_model(tur), kimlik(v["belge_id"], "Belge"))
            okuma.belge_kontrol(s, eski)
            if not duzenlenebilir(tur, eski):
                raise Hata(409, "duzenlenemez", "Bu belge mobilden düzenlenemez.")
            if v.get("surum") != belge_surumu(eski):
                raise Hata(409, "surum_cakismasi", "Belge başka bir kullanıcı tarafından değiştirildi. Güncel belgeyi açın.")
            duzeltme = duzeltme_mi(tur, eski)
            if tur == "satis_fatura":
                gerekli("satis_fatura_onay")
            elif duzeltme:
                gerekli("alis_fatura_onay")
            if int(eski.cari_id) != int(cari.id):
                raise Hata(422, "cari", "Kayıtlı belgenin carisi bu mobil düzeltmede değiştirilemez.")
        sube = yazma._sube(s, v, eski)
        if v.get("termin_tarihi"):
            termin = tarih(v["termin_tarihi"], "Vade / teslim tarihi")
        elif duzeltme:
            termin = max(gun, eski.vade_tarihi or gun)
        elif fatura:
            gun_sayisi = (cari.alis_vade_gunu if alis else cari.satis_vade_gunu) or 0
            termin = gun + timedelta(days=int(gun_sayisi))
        else:
            termin = gun
        if termin < gun:
            raise Hata(422, "tarih", "Vade veya teslim tarihi belge tarihinden önce olamaz.")

        kaynak = None
        kaynak_tur = None
        kaynak_satir = {}
        if v.get("kaynak") and not duzeltme:
            if not fatura:
                raise Hata(400, "gecersiz", "Kaynak belge yalnız faturada seçilebilir.")
            alanlar(v["kaynak"], {"tur", "id", "surum"})
            kaynak_tur = v["kaynak"].get("tur")
            if kaynak_tur not in KAYNAKLAR or KAYNAKLAR[kaynak_tur][0] != tur:
                raise Hata(422, "kaynak", "Kaynak belge türü faturayla uyumlu değil.")
            kaynak = kaynak_veri(s, kaynak_tur, v["kaynak"].get("id"), kilit=not onizleme and ctx is not None)
            if int(kaynak["cari_id"]) != int(cari.id):
                raise Hata(422, "kaynak", "Kaynak belge seçilen cariye ait değil.")
            if kaynak["depo"] and kaynak["depo"] != depo.ad:
                raise Hata(422, "kaynak", "Fatura deposu kaynak belgenin deposuyla aynı olmalıdır.")
            if kaynak["para_birimi"] != para:
                raise Hata(422, "kaynak", "Fatura para birimi kaynak belgeyle aynı olmalıdır.")
            if kaynak["sube_id"] and int(kaynak["sube_id"]) != int(sube):
                raise Hata(422, "kaynak", "Fatura şubesi kaynak belgenin şubesiyle aynı olmalıdır.")
            if (kaynak["durum"] or "") in KAPALI:
                raise Hata(409, "kaynak_degisti", "Kaynak belge iptal edilmiş veya henüz kesinleşmemiş.")
            if v["kaynak"].get("surum") != kaynak["surum"]:
                raise Hata(409, "kaynak_degisti", "Kaynak belge değişti. Kaynak belgeyi yeniden çağırın.")
            kaynak_satir = {int(x["id"]): x for x in kaynak["satirlar"]}

        if eski is not None and not duzeltme:
            eski_kaynak = None
            if tur == "satis_fatura":
                if eski.irsaliye_id:
                    eski_kaynak = ("satis_irsaliye", eski.irsaliye_id)
                elif eski.siparis_id:
                    eski_kaynak = ("siparis", eski.siparis_id)
            yeni_kaynak = (kaynak_tur, kaynak["id"]) if kaynak else None
            if eski_kaynak != yeni_kaynak:
                raise Hata(422, "kaynak", "Düzenlemede belgenin kaynak bağlantısı korunmalıdır.")

        sonuc, onizlenen, farklar, uyarilar = [], [], [], []
        kullanilan = {}
        eski_satirlar = {int(x.id): x for x in eski.satirlar} if duzeltme else {}
        for i, r in enumerate(satirlar, 1):
            alanlar(r, SATIR)
            kayitli = None
            if duzeltme and r.get("id"):
                kayitli = eski_satirlar.get(kimlik(r["id"], "Satır"))
                if kayitli is None:
                    raise Hata(422, "satir", f"Satır {i}: düzenlenen satır belgeye ait değil.")
            if r.get("depo_id") and kimlik(r["depo_id"], "Satır deposu") != depo.id:
                raise Hata(422, "depo", f"Satır {i}: bu belgede bütün satırlar {depo.ad} deposunu kullanır. Farklı depo için ayrı belge oluşturun.")
            hizmet = None
            st = None
            if r.get("hizmet_id"):
                if not fatura or r.get("stok_id"):
                    raise Hata(422, "urun", f"Satır {i}: hizmet seçimi geçersiz.")
                hizmet = s.get(HizmetKarti, kimlik(r["hizmet_id"], "Hizmet"))
                if hizmet is None or (not hizmet.aktif and not (kayitli is not None and kayitli.hizmet_id == hizmet.id)):
                    raise Hata(422, "urun", f"Satır {i}: hizmet bulunamadı veya pasif.")
                kod, ad, ana = hizmet.hizmet_kodu, hizmet.hizmet_adi, hizmet.birim or "Adet"
            else:
                st = s.get(StokKarti, kimlik(r.get("stok_id"), "Ürün"))
                if st is None or ((st.is_deleted or not st.aktif)
                                  and not (kayitli is not None and kayitli.urun_kodu == st.stok_kodu)):
                    raise Hata(422, "urun", f"Satır {i}: ürün bulunamadı veya pasif.")
                kod, ad, ana = st.stok_kodu, st.stok_adi, st.birim or "Adet"
            birim = metin(r.get("birim") or ana, "Birim", 30)
            ayni = kayitli is not None and kayitli.urun_kodu == kod and norm(kayitli.birim) == norm(birim)
            if kayitli is not None and kayitli.urun_kodu == kod:
                ad = kayitli.urun_adi or ad
            if ayni:
                carpan = D(kayitli.birim_carpani or 1)
            elif st is not None:
                carpan = D(StokService.birim_carpani_kesin(st, birim))
                for b in st.birimler or []:
                    uygun = b.alis_kullanilabilir if alis else b.satis_kullanilabilir
                    if norm(b.birim_adi) == norm(birim) and uygun is False:
                        raise Hata(422, "birim", f"{ad}: {birim} birimi bu işlemde kullanılamaz.")
            else:
                if norm(birim) != norm(ana):
                    raise Hata(422, "birim", f"{ad}: hizmet birimi {ana} olmalıdır.")
                carpan = Decimal("1")
            miktar = sayi(r.get("miktar"), "Miktar", minimum=Decimal("0.0001"), olcek=4)

            onceki = None
            kaynak_id = kimlik(r["kaynak_satir_id"], "Kaynak satır") if r.get("kaynak_satir_id") and not duzeltme else None
            if kaynak_id:
                if kaynak is None or kaynak_id not in kaynak_satir:
                    raise Hata(422, "kaynak", f"Satır {i}: kaynak satır seçilen belgeye ait değil.")
                onceki = kaynak_satir[kaynak_id]
                if onceki["urun_kodu"] != kod or norm(onceki["birim"]) != norm(birim):
                    raise Hata(422, "kaynak", f"Satır {i}: ürün ve birim kaynak satırla aynı olmalıdır.")
                if onceki.get("depo") and onceki["depo"] != depo.ad:
                    raise Hata(422, "depo", f"Satır {i}: kaynak satırın deposu farklı.")
                kullanilan[kaynak_id] = kullanilan.get(kaynak_id, SIFIR) + miktar
                izinli = onceki["kalan"]
                if eski is not None and tur == "satis_fatura":
                    for ex in eski.satirlar:
                        eid = ex.irsaliye_satiri_id if kaynak_tur.endswith("irsaliye") else ex.siparis_satiri_id
                        if eid == kaynak_id:
                            izinli += D(ex.miktar)
                if kullanilan[kaynak_id] > izinli:
                    raise Hata(409, "kaynak_degisti",
                               f"{ad}: fatura miktarı kaynakta kalan miktarı aşıyor (kalan {format(izinli.normalize(), 'f')}).")
            elif eski is not None and r.get("id"):
                ex = next((x for x in eski.satirlar if int(x.id) == kimlik(r["id"], "Satır")), None)
                if ex is None or (ex.urun_kodu != kod and not duzeltme):
                    raise Hata(422, "satir", f"Satır {i}: düzenlenen satır belgeye ait değil.")
                ef = _fiyat_al(ex)
                if pb(getattr(eski, "para_birimi", None)) != "TRY":
                    ef = D(getattr(ex, "birim_fiyat_doviz", 0))
                if ex.urun_kodu == kod and norm(ex.birim) == norm(birim) and pb(getattr(eski, "para_birimi", None)) == para:
                    onceki = {
                        "birim_fiyat": ef, "kdv_orani": D(ex.kdv_orani),
                        "kdv_dahil": bool(ex.fiyat_kdv_dahil), "iskonto": D(ex.iskonto_orani),
                        "iskonto_2": D(getattr(ex, "iskonto_orani_2", 0)),
                        "iskonto_3": D(getattr(ex, "iskonto_orani_3", 0)), "aciklama": ex.aciklama,
                    }
            elif kaynak is not None:
                raise Hata(422, "kaynak", f"Satır {i}: kaynak belgeden oluşturulan faturada her satır kaynak satıra bağlı olmalıdır.")

            if st is not None:
                kart_kdv = D(st.kdv_orani) if st.kdv_orani is not None else Decimal("20")
            else:
                kart_kdv = D(hizmet.kdv_orani)
            if onceki is not None:
                kdv = D(onceki["kdv_orani"])
                dahil = bool(onceki.get("kdv_dahil", False))
                temel = onceki.get("birim_fiyat")
                if temel is not None and D(temel) <= 0:
                    temel = None
            else:
                kdv, dahil, temel = kart_kdv, False, None

            if onceki is None or temel is None:
                if alis:
                    if st is not None:
                        temel = alis_fiyati(st, birim, para, kur["kur"])
                    else:
                        temel = D(hizmet.alis_fiyati) or None
                        if temel is not None and para != "TRY":
                            temel = (temel / D(kur["kur"])).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                else:
                    if st is not None:
                        temel = okuma.fiyat(st, birim, cari, para, {para: D(kur["kur"])} if para != "TRY" else {})
                    else:
                        temel = D(hizmet.satis_fiyati) or None
                        if temel is not None and para != "TRY":
                            temel = (temel / D(kur["kur"])).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

            degistirebilir = fiyat_izni(alis)
            if r.get("kdv_orani") not in (None, ""):
                yeni_kdv = sayi(r["kdv_orani"], "KDV", maximum=Decimal("100"), olcek=2)
                if yeni_kdv != kdv and not degistirebilir:
                    raise Hata(403, "yetkisiz", "KDV değiştirme yetkiniz yok.")
                kdv = yeni_kdv
            iskontolar = []
            for ad_i in ("iskonto", "iskonto_2", "iskonto_3"):
                eski_i = D(onceki.get(ad_i, 0)) if onceki is not None else SIFIR
                isk = sayi(r.get(ad_i, format(eski_i, "f")), "İskonto", maximum=Decimal("100"), olcek=2)
                if isk != eski_i and not degistirebilir:
                    raise Hata(403, "yetkisiz", "İskonto değiştirme yetkiniz yok.")
                iskontolar.append(isk)

            manuel = _bool(r.get("manuel_fiyat", False), "Manuel fiyat bilgisi")
            giris = r.get("giris_turu") or "birim"
            if giris != "birim":
                manuel = True
            if "kdv_dahil" in r:
                istenen_dahil = _bool(r["kdv_dahil"], "KDV bilgisi")
            else:
                istenen_dahil = dahil
            if manuel:
                fiyat, yeni_dahil = giris_fiyati(r, miktar, iskontolar, kdv, istenen_dahil)
                if (temel is None or fiyat != D(temel) or yeni_dahil != dahil) and not degistirebilir:
                    raise Hata(403, "yetkisiz", "Fiyat değiştirme yetkiniz yok.")
                dahil = yeni_dahil
            else:
                fiyat = D(temel) if temel is not None else None
                if fiyat is None:
                    raise Hata(422, "fiyat_yok", f"{ad}: fiyat tanımlı değil. Yetkili kullanıcı fiyat girmelidir.")
                if istenen_dahil != dahil:
                    from database.fiyat_esas_service import kdv_katsayisi

                    kat = kdv_katsayisi(kdv)
                    fiyat = (fiyat * kat if istenen_dahil else fiyat / kat).quantize(
                        Decimal("0.0001"), rounding=ROUND_HALF_UP)
                    dahil = istenen_dahil
                elif r.get("birim_fiyat") not in (None, ""):
                    gelen = sayi(r["birim_fiyat"], "Birim fiyat", olcek=6)
                    if gelen != fiyat:
                        farklar.append({"satir": i, "urun": ad, "eski_fiyat": gelen, "yeni_fiyat": fiyat})
            if fiyat is None or fiyat < 0 or (fiyat == 0 and not ayni):
                raise Hata(422, "fiyat_yok", f"{ad}: geçerli bir fiyat girin.")

            veri = {
                "urun_kodu": kod, "urun_adi": ad, "miktar": miktar, "birim": birim,
                "birim_fiyat": fiyat, "iskonto_orani": iskontolar[0],
                "iskonto_orani_2": iskontolar[1], "iskonto_orani_3": iskontolar[2],
                "kdv_orani": kdv, "fiyat_kdv_dahil": dahil,
                "aciklama": metin(r.get("aciklama"), "Satır açıklaması", 500)
                or (onceki.get("aciklama") if onceki else None),
            }
            if duzeltme:
                if kayitli is not None:
                    veri["satir_id"] = int(kayitli.id)
                elif r.get("satir_uid"):
                    veri["satir_uid"] = metin(r["satir_uid"], "Satır kimliği", 64)
            if st is not None:
                veri["barkod"] = metin(r.get("barkod"), "Barkod", 100) or st.barkod or None
                if kayitli is not None and kayitli.urun_kodu == kod:
                    veri.pop("barkod")
                    veri["hizmet_satiri"] = bool(kayitli.hizmet_satiri)
                elif norm(st.kart_turu) == "hizmet" and fatura:
                    veri["hizmet_satiri"] = True
            if hizmet is not None:
                veri.update(hizmet_id=hizmet.id, hizmet_satiri=True)
            if kaynak_id:
                if kaynak_tur.endswith("irsaliye"):
                    veri["irsaliye_satiri_id"] = kaynak_id
                    if onceki.get("siparis_satiri_id"):
                        veri["siparis_satiri_id"] = onceki["siparis_satiri_id"]
                else:
                    veri["siparis_satiri_id"] = kaynak_id
            if tur == "alis_siparis":
                veri["birim_alis_fiyati"] = fiyat
            if tur == "satis_fatura":
                veri["manuel_fiyat"] = manuel
            tl = fiyat
            if para != "TRY":
                veri["birim_fiyat_doviz"] = fiyat
                tl = DovizService.dovizden_tle(fiyat, D(kur["kur"]), Decimal("0.0001"))
            h = satir_hesapla(miktar, tl, *iskontolar, kdv, dahil)
            onizlenen.append({
                "stok_id": st.id if st else None, "hizmet_id": hizmet.id if hizmet else None,
                "urun_adi": ad, "birim": birim, "depo": depo.ad, "miktar": miktar,
                "birim_fiyat": fiyat, "iskonto": iskontolar[0], "iskonto_2": iskontolar[1],
                "iskonto_3": iskontolar[2], "kdv_orani": kdv, "kdv_dahil": dahil,
                "brut": h["brut"], "iskonto_tutari": h["iskonto"], "net": h["net"],
                "kdv": h["kdv"], "toplam": h["toplam"], "carpan": carpan,
            })
            if tur == "satis_fatura" and st is not None and not veri.get("hizmet_satiri") and not veri.get("irsaliye_satiri_id"):
                mevcut = sum((D(l.kalan_miktar) for l in st.lotlar or [] if l.depo_id == depo.id
                              and (getattr(l, "sahip_turu", None) or "BIZE").upper() != "TEDARIKCI"), SIFIR)
                if ayni and eski.depo == depo.ad:
                    mevcut += D(kayitli.miktar) * carpan
                if miktar * carpan > mevcut:
                    uyarilar.append(f"{ad}: {depo.ad} deposunda mevcut {format(mevcut.normalize(), 'f')} {st.birim}.")
            sonuc.append(veri)

        silinen = []
        if duzeltme:
            gelen = {x["satir_id"] for x in sonuc if x.get("satir_id")}
            ham = v.get("silinen_satirlar")
            if ham is None:
                silinen = []
            elif isinstance(ham, list):
                silinen = [kimlik(x, "Silinen satır") for x in ham]
            else:
                raise Hata(400, "gecersiz", "Silinen satır listesi geçersiz.")
            for sid, x in eski_satirlar.items():
                if sid not in gelen and sid not in silinen:
                    sonuc.append({"satir_id": sid, "urun_kodu": x.urun_kodu, "urun_adi": x.urun_adi,
                                  "miktar": D(x.miktar), "birim": x.birim,
                                  "birim_fiyat": D(x.birim_fiyat if para == "TRY" else x.birim_fiyat_doviz),
                                  "iskonto_orani": D(x.iskonto_orani), "iskonto_orani_2": D(x.iskonto_orani_2),
                                  "iskonto_orani_3": D(x.iskonto_orani_3), "kdv_orani": D(x.kdv_orani),
                                  "fiyat_kdv_dahil": bool(x.fiyat_kdv_dahil),
                                  **({"birim_fiyat_doviz": D(x.birim_fiyat_doviz)} if para != "TRY" else {})})
        tl_satirlar = []
        for x in sonuc:
            y = dict(x)
            if para != "TRY":
                y["birim_fiyat"] = DovizService.dovizden_tle(x["birim_fiyat"], D(kur["kur"]), Decimal("0.0001"))
            tl_satirlar.append(y)
        if tur == "alis_siparis":
            from database.alis_siparisi_service import AlisSiparisiService

            toplam = AlisSiparisiService.siparis_toplami([SimpleNamespace(**x) for x in sonuc])
        elif tur == "alis_fatura":
            from database.alis_faturasi_service import AlisFaturasiService

            toplam = AlisFaturasiService.toplam(tl_satirlar)
        else:
            from database.satis_faturasi_service import SatisFaturasiService

            toplam = SatisFaturasiService.toplam(tl_satirlar)
        toplam = dict(toplam)
        toplam.setdefault("net", toplam["ara_toplam"] - toplam["iskonto"])
        if duzeltme:
            from database import fatura_duzeltme_service as fds

            if tur == "satis_fatura":
                toplam["genel_toplam"] = fds.satis_yeni_net(eski, toplam["genel_toplam"]) + sum(
                    SatisFaturasiService.ek_fon_bedeli(eski), SIFIR)
            elif D(eski.tl_genel_toplam):
                toplam["genel_toplam"] = fds.k2(eski.tl_genel_toplam) + fds.k2(toplam["genel_toplam"]) - fds.k2(
                    AlisFaturasiService.toplam(eski.satirlar)["genel_toplam"])

        ted_no = None
        if tur == "alis_fatura":
            ted_no = metin(v.get("tedarikci_fatura_no"), "Tedarikçi fatura numarası", 80)
            if duzeltme and not ted_no:
                ted_no = eski.tedarikci_fatura_no or ""
            if not ted_no and not duzeltme:
                raise Hata(422, "tedarikci_fatura_no", "Tedarikçinin fatura numarasını girin.")
            from database.alis_faturasi_service import AlisFaturasiService

            mevcut = None if duzeltme and ted_no == (eski.tedarikci_fatura_no or "") else \
                AlisFaturasiService.mukerrer_tedarikci_faturasi(
                    s, cari.id, ted_no, int(eski.id) if duzeltme else None, None)
            if mevcut is not None:
                raise Hata(409, "mukerrer", f"Bu tedarikçinin {ted_no} numaralı faturası zaten kayıtlı ({mevcut.fatura_no}).")
        elif v.get("tedarikci_fatura_no"):
            raise Hata(400, "gecersiz", "Tedarikçi fatura numarası yalnız alış faturasında kullanılır.")

        if kayit == "kesin" and fatura:
            onay_yetki = izin("alis_fatura_onay" if alis else "satis_fatura_onay")
            if not onay_yetki and tur == "satis_fatura":
                raise Hata(403, "yetkisiz", "Fatura onaylama yetkiniz yok. Faturayı onaya gönderebilirsiniz.")
            if not onay_yetki and tur == "alis_fatura":
                raise Hata(403, "yetkisiz", "Alış faturası onaylama yetkiniz yok. Faturayı onaya gönderebilirsiniz.")

        odemeler = v.get("odemeler") or []
        if odemeler and duzeltme:
            raise Hata(422, "odeme", "Fatura düzeltmesi ödeme oluşturmaz. Ödemeyi ayrı makbuzla kaydedin.")
        if odemeler:
            if not fatura:
                raise Hata(422, "odeme", "Sipariş kaydı ödeme veya tahsilat oluşturmaz.")
            if kayit != "kesin":
                raise Hata(422, "odeme", "Onaya gönderilen faturaya aynı anda ödeme veya tahsilat eklenemez.")
        odeme_verisi = None
        if odemeler:
            from mobil import makbuz

            if alis and not makbuz.tedarikci_yonu(cari):
                raise Hata(422, "cari", "Ödemeli alış faturası için tedarikçi kartı seçin.")
            odeme_verisi = makbuz.parcalari_dogrula(s, "odeme" if alis else "tahsilat", odemeler)
            odeme_toplam = sum((x["tutar"] for x in odeme_verisi["satirlar"]), SIFIR)
            if odeme_toplam > D(toplam["genel_toplam"]):
                raise Hata(422, "odeme", "Ödeme toplamı fatura tutarını aşamaz.")

        saat = saat_al(v, gun)
        aciklama = aciklama_birlestir(v, tur)
        if tur == "alis_fatura" and v.get("tedarikci_fatura_tarihi"):
            tt = tarih(v["tedarikci_fatura_tarihi"], "Tedarikçi fatura tarihi")
            if tt > bugun():
                raise Hata(422, "tarih", "Tedarikçi fatura tarihi gelecek bir tarih olamaz.")
            if tt != gun:
                aciklama = (aciklama + "\n" if aciklama else "") + "Tedarikçi fatura tarihi: " + tt.strftime("%d.%m.%Y")
        adres = metin(v.get("teslimat_adresi"), "Teslimat adresi", 1000) or (kaynak["teslimat_adresi"] if kaynak else "")
        teslim = metin(v.get("teslim_sekli"), "Teslimat türü", 80)

        if tur == "alis_siparis":
            veriler = {
                "siparis_tarihi": gun, "termin_tarihi": termin, "cari_id": cari.id,
                "teslim_depo": depo.ad, "sube_id": sube, "aciklama": aciklama or None,
                "durum": "TASLAK" if kayit == "onaya_gonder" else "AÇIK",
            }
            if teslim or adres:
                ek = " | ".join(x for x in (teslim, adres) if x)
                veriler["aciklama"] = ((veriler["aciklama"] + "\n") if veriler["aciklama"] else "") + "Teslimat: " + ek
        else:
            veriler = {
                "fatura_tarihi": gun, "vade_tarihi": termin, "cari_id": cari.id,
                "depo": depo.ad, "sube_id": sube, "aciklama": aciklama or None,
                "para_birimi": para, "kur": D(kur["kur"]), "kur_tarihi": kur["kur_tarihi"],
                "kur_kaynagi": kur["kur_kaynagi"], "islem_saati": saat or "",
            }
            if kaynak:
                if kaynak_tur.endswith("irsaliye"):
                    veriler["irsaliye_id"] = kaynak["id"]
                    b = s.get(kaynak_model(kaynak_tur), kaynak["id"])
                    if b.siparis_id:
                        veriler["siparis_id"] = b.siparis_id
                else:
                    veriler["siparis_id"] = kaynak["id"]
            if tur == "satis_fatura":
                veriler["adres_metni"] = adres or cari.adres or None
            else:
                veriler["tedarikci_fatura_no"] = ted_no
                if v.get("gelis_tarihi"):
                    veriler["gelis_tarihi"] = tarih(v["gelis_tarihi"], "Geliş tarihi")
                veriler["hareket_yaz"] = kayit == "kesin"
        if eski is not None:
            veriler["row_version"] = int(eski.row_version or 1)
        if duzeltme:
            veriler["silinen_satirlar"] = silinen
            veriler.pop("hareket_yaz", None)
            if "aciklama" not in v and not aciklama:
                veriler.pop("aciklama")
            if tur == "satis_fatura":
                if v.get("teslimat_adresi"):
                    veriler["_adres_degisti"] = True
                else:
                    veriler.pop("adres_metni", None)

        on = {
            "cari": cari.unvan, "depo": depo.ad, **kur, "toplamlar": toplam,
            "toplam_para_birimi": "TRY", "satirlar": onizlenen, "farklar": farklar,
            "uyarilar": uyarilar, "termin_tarihi": termin,
            "odeme_toplami": sum((x["tutar"] for x in odeme_verisi["satirlar"]), SIFIR) if odeme_verisi else SIFIR,
        }
        if tur == "satis_fatura":
            on["tahsilat_tercihi"] = tercih
            on["mevcut_avans"] = _mevcut_avans(s, cari) if eski is None else SIFIR
        eski_id = int(eski.id) if eski is not None else None
        eski_durum = eski.durum if eski is not None else None

    if onizleme:
        return on
    yazma.donem_kontrol(gun)
    if v.get("onay_toplam") in (None, ""):
        raise Hata(422, "onay_gerekli", "Kaydetmeden önce belge özetini onaylayın.")
    onay = sayi(v["onay_toplam"], "Onaylanan toplam", olcek=6)
    if farklar or onay != D(toplam["genel_toplam"]):
        raise Hata(409, "fiyat_degisti", "Fiyat veya toplam değişti. Güncel özeti yeniden onaylayın.", on)
    return {
        "tur": tur, "veriler": veriler, "satirlar": sonuc, "kayit": kayit,
        "odeme": odeme_verisi, "belge_id": eski_id, "surum": v.get("surum"),
        "duzeltme": duzeltme, "eski_durum": eski_durum, "toplam": D(toplam["genel_toplam"]), "saat": saat, "saat_acik": bool(v.get("islem_saati")),
        "tahsilat_tercihi": tercih,
    }


def _mevcut_avans(s, cari):
    """Ortak onay kuralıyla uygulanabilecek kayıtlı avans; yalnız bilgi amaçlıdır."""
    from database.acik_kalem_service import AcikKalemService

    if not (izin("finans") or izin("tahsilat")) or AcikKalemService.ortak_pesin_perakende_cari_mi(s, cari.id):
        return SIFIR
    return sum((-D(a.kalan_acik_tutar) for a in AcikKalemService.acik_kalemler(s, cari.id, yon="AVANS", para_birimi="TRY")
                if not AcikKalemService._siparis_avansi_mi(s, a.belge_no)), SIFIR)


def satis_sonucu(s, f) -> dict:
    from database import fatura_makbuz_listesi, kayit_kaynagi

    kaynak = kayit_kaynagi.oku(s, kayit_kaynagi.SATIS, f)
    liste = fatura_makbuz_listesi.oku(s, f)
    kalan = liste["kalan"]
    if kalan is None and f.onaylandi and D(liste["toplam"]) == 0:
        kalan = SIFIR
    return {
        "cari_id": f.cari_id, "sube_id": f.sube_id, "belge_para_birimi": pb(f.para_birimi),
        "tahsilat_tercihi": kaynak["tahsilat_tercihi"], "acik_tutar": kalan,
        "avans_mahsubu": liste["avans_mahsubu"],
        "tahsilata_uygun": bool(f.onaylandi and (f.durum or "") not in ("İPTAL", "IPTAL")
                                and pb(f.para_birimi) == "TRY" and kalan is not None and kalan > 0),
    }


def fatura_hareketi(s, f):
    from database.models.cari import SatisHareketi

    return s.scalar(select(SatisHareketi).where(
        SatisHareketi.cari_id == f.cari_id, SatisHareketi.belge_no == f.fatura_no,
        SatisHareketi.satis_tutari != 0,
    ).order_by(SatisHareketi.id))


def uygula(h, ctx):
    from database.alis_faturasi_service import AlisFaturasiService
    from database.alis_siparisi_service import AlisSiparisiService
    from database.satis_faturasi_service import SatisFaturasiService

    tur = h["tur"]
    bid = h["belge_id"]
    if bid:
        with get_session() as s:
            b = s.scalar(select(_model(tur)).where(_model(tur).id == bid).with_for_update())
            okuma.belge_kontrol(s, b)
            if not duzenlenebilir(tur, b) or belge_surumu(b) != h["surum"]:
                raise Hata(409, "surum_cakismasi", "Belge değişti; güncel belgeyi açın.")
    if tur == "alis_siparis":
        b = AlisSiparisiService.kaydet(dict(h["veriler"]), [dict(x) for x in h["satirlar"]], [], bid)
        fid = int(b.id)
        if bid and h["eski_durum"] == "TASLAK" and h["kayit"] == "kesin":
            AlisSiparisiService.kesinlestir(fid)
    else:
        servis = SatisFaturasiService if tur == "satis_fatura" else AlisFaturasiService
        veriler = dict(h["veriler"])
        if h.get("duzeltme"):
            if not h.get("saat_acik"):
                veriler.pop("islem_saati", None)
            veriler["_guncelleme_kimligi"] = str((ctx or {}).get("servis_anahtari") or "")[:60] or None
        elif not h.get("saat_acik"):
            veriler["islem_saati"] = "OTOMATIK"
        b = servis.kaydet(veriler, [dict(x) for x in h["satirlar"]], bid)
        fid = int(b.id)
        if h["kayit"] == "kesin" and not h.get("duzeltme"):
            servis.onayla(fid)

    makbuzlar = []
    if h["odeme"]:
        from mobil import makbuz

        with get_session() as s:
            f = s.get(_model(tur), fid)
            hareket = fatura_hareketi(s, f)
            toplam = sum((x["tutar"] for x in h["odeme"]["satirlar"]), SIFIR)
            if hareket is None:
                raise Hata(409, "acik_kalem", "Faturanın açık cari hareketi bulunamadı.")
            acik = abs(D(hareket.kalan_acik_tutar))
            if toplam > acik:
                raise Hata(409, "acik_kalem_degisti",
                           "Faturanın açık tutarı ödeme toplamından küçük. Mevcut avans mahsubunu kontrol edin.")
            hid = int(hareket.id)
            veri = {
                "tarih": f.fatura_tarihi, "cari_id": f.cari_id, "sube_id": f.sube_id,
                "makbuz_no_otomatik": True, "aciklama": f"Fatura {f.fatura_no}",
                "satirlar": [dict(x) for x in h["odeme"]["satirlar"]],
                "kapatma_dagitimi": [{"hareket_id": hid, "tutar": toplam}],
                "kapatma_fazla": "AVANS", "istek_anahtari": ctx["servis_anahtari"] + "-P",
                "islem_saati": (h["saat"] or "") if h.get("saat_acik") else "OTOMATIK",
            }
        if tur == "alis_fatura":
            veri["mobil_tedarikci_odemesi"] = True
        m = makbuz.servise_yaz("odeme" if tur == "alis_fatura" else "tahsilat", veri)
        with get_session() as s:
            from database.models.finans import KasaMakbuzu

            mm = s.get(KasaMakbuzu, int(m.id))
            sonuc = makbuz.sonuc(s, mm)
            if {int(x["hareket_id"]): D(x["tutar"]) for x in sonuc["dagitim"]} != {hid: toplam}:
                raise Hata(409, "dagitim_degisti", "Ödeme yalnız bu faturaya uygulanamadı; kayıt geri alındı.")
            makbuzlar.append({
                "id": int(mm.id), "tur": "odeme" if tur == "alis_fatura" else "tahsilat",
                "belge_no": mm.belge_no, "makbuz_no": mm.makbuz_no or mm.belge_no, "tutar": D(mm.tutar),
            })

    with get_session() as s:
        f = s.get(_model(tur), fid)
        if tur == "alis_siparis":
            from database.alis_siparisi_service import AlisSiparisiService

            tutar = AlisSiparisiService.siparis_toplami(f.satirlar)["genel_toplam"]
            no = f.siparis_no
        else:
            tutar = okuma.fatura_tutari(f, "satis" if tur == "satis_fatura" else "alis")
            no = f.fatura_no
        if abs(D(tutar) - h["toplam"]) > Decimal("0.001"):
            # Ek fon bedeli önizlemede görünmediyse kullanıcı onayı olmadan kesinleştirme.
            raise Hata(409, "fiyat_degisti", "Kesin belge toplamı onaylanan toplamdan farklı. Kayıt yapılmadı.",
                       {"onaylanan": h["toplam"], "hesaplanan": D(tutar)})
        r = {
            "id": fid, "tur": tur, "belge_no": no, "tutar": D(tutar), "para_birimi": "TRY",
            "belge_durumu": f.durum, "onaylandi": bool(getattr(f, "onaylandi", False)),
            "makbuzlar": makbuzlar, "surum": belge_surumu(f),
        }
        if tur == "satis_fatura":
            r.update(satis_sonucu(s, f))
            if not bid:
                from database import kayit_kaynagi

                k = kayit_kaynagi.oku(s, kayit_kaynagi.SATIS, f)
                if k["kanal"] != "mobil" or k["kullanici_id"] != ctx["kullanici"] \
                        or r["tahsilat_tercihi"] != h.get("tahsilat_tercihi"):
                    raise ValueError("Satış faturasının kayıt kaynağı doğrulanamadı. Kayıt yapılmadı.")
        return r


def onayla(tur, v, ctx):
    """Kaydedilmiş, onay bekleyen belgeyi mevcut onay servisiyle kesinleştirir."""
    from database.alis_faturasi_service import AlisFaturasiService
    from database.alis_siparisi_service import AlisSiparisiService
    from database.satis_faturasi_service import SatisFaturasiService

    alanlar(v, {"belge_id", "surum"})
    yetki(tur)
    if tur == "satis_fatura":
        gerekli("satis_fatura_onay")
    elif tur == "alis_fatura":
        gerekli("alis_fatura_onay")
    fid = kimlik(v.get("belge_id"), "Belge")
    with get_session() as s:
        m = _model(tur)
        f = s.scalar(select(m).where(m.id == fid).with_for_update())
        okuma.belge_kontrol(s, f)
        if v.get("surum") != belge_surumu(f):
            raise Hata(409, "surum_cakismasi", "Belge değişti; güncel belgeyi açın.")
        gun = f.siparis_tarihi if tur == "alis_siparis" else f.fatura_tarihi
    yazma.donem_kontrol(gun)
    if tur == "alis_siparis":
        AlisSiparisiService.kesinlestir(fid)
    elif tur == "satis_fatura":
        SatisFaturasiService.onayla(fid)
    else:
        AlisFaturasiService.onayla(fid)
    with get_session() as s:
        f = s.get(_model(tur), fid)
        if tur == "alis_siparis":
            tutar = AlisSiparisiService.siparis_toplami(f.satirlar)["genel_toplam"]
            no = f.siparis_no
        else:
            tutar = okuma.fatura_tutari(f, "satis" if tur == "satis_fatura" else "alis")
            no = f.fatura_no
        return {"id": fid, "tur": tur, "belge_no": no, "tutar": D(tutar), "para_birimi": "TRY",
                "belge_durumu": f.durum, "onaylandi": bool(getattr(f, "onaylandi", False))}


def _alis_siparis_ozet(s, b):
    from database.alis_siparisi_service import AlisSiparisiService

    v = {
        "id": b.id, "tur": "alis_siparis", "belge_no": b.siparis_no, "tarih": b.siparis_tarihi,
        "termin_tarihi": b.termin_tarihi, "cari_id": b.cari_id,
        "cari": b.cari.unvan if b.cari else "", "durum": b.durum, "depo": b.teslim_depo,
        "para_birimi": "TRY", "kur": Decimal("1"), "duzenlenebilir": duzenlenebilir("alis_siparis", b),
        "siparis_miktari": sum((D(x.miktar) for x in b.satirlar), SIFIR),
        "teslim_miktari": sum((D(x.irsaliyelenen_miktar) for x in b.satirlar), SIFIR),
    }
    if izin("alis_fiyat") or izin("maliyet"):
        v["tutar"] = AlisSiparisiService.siparis_toplami(b.satirlar)["genel_toplam"]
    return v


def alis_siparis_liste(q):
    from database.models.alis_siparisi import AlisSiparisi

    gerekli("alis_siparis")
    bas, son = aralik(q)
    with get_session() as s:
        sorgu = okuma.belge_kapsami(s, select(AlisSiparisi), AlisSiparisi)
        if q.get("cari_id"):
            sorgu = sorgu.where(AlisSiparisi.cari_id == kimlik(q["cari_id"], "Cari"))
        if q.get("depo_id"):
            sorgu = sorgu.where(AlisSiparisi.teslim_depo == okuma.depo_getir(s, q["depo_id"], aktif=False).ad)
        liste = []
        for b in s.scalars(sorgu.order_by(AlisSiparisi.siparis_tarihi.desc(), AlisSiparisi.id.desc())):
            if not okuma._tarih_uygun(b.siparis_tarihi, bas, son):
                continue
            if q.get("durum") and b.durum != q["durum"]:
                continue
            if not okuma._eslesir(q.get("q") or "", b.siparis_no, b.cari.unvan if b.cari else "", b.aciklama):
                continue
            if q.get("belge_no") and not okuma._eslesir(q["belge_no"], b.siparis_no):
                continue
            liste.append(b)
        sayfa = sayfa_listesi(liste, q)
        sayfa["kayitlar"] = [_alis_siparis_ozet(s, b) for b in sayfa["kayitlar"]]
        return sayfa


def alis_siparis_detay(bid, q=None):
    from database.alis_siparisi_service import AlisSiparisiService
    from database.models.alis_siparisi import AlisSiparisi
    from database.satis_siparisi_service import satir_hesapla

    gerekli("alis_siparis")
    with get_session() as s:
        b = s.get(AlisSiparisi, bid)
        okuma.belge_kontrol(s, b)
        v = _alis_siparis_ozet(s, b)
        v.update(aciklama=b.aciklama, sube_id=b.sube_id, depo_id=_depo_id(s, b.teslim_depo),
                 surum=belge_surumu(b), kayit_zamani=b.olusturma_tarihi)
        satirlar = []
        for x in b.satirlar:
            st = _stok(s, x.urun_kodu)
            teslim = D(x.irsaliyelenen_miktar)
            # Doğrudan alış faturası da mal girişi oluşturur.
            dogrudan = SIFIR
            from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri

            for fl in s.scalars(select(AlisFaturasiSatiri).join(AlisFaturasi).where(
                AlisFaturasiSatiri.siparis_satiri_id == x.id,
                AlisFaturasiSatiri.irsaliye_satiri_id.is_(None),
                AlisFaturasi.durum.notin_(["İPTAL", "IPTAL"]),
            )):
                if fl.fatura.onaylandi or fl.lot_girisi:
                    dogrudan += D(fl.miktar)
            teslim = min(D(x.miktar), teslim + dogrudan)
            r = {
                "id": x.id, "stok_id": st.id if st else None, "urun_kodu": x.urun_kodu,
                "urun_adi": x.urun_adi, "miktar": D(x.miktar), "birim": x.birim,
                "teslim_edilen": teslim, "kalan": max(SIFIR, D(x.miktar) - teslim),
                "faturalanan": D(x.faturalanan_miktar),
                "fatura_kalani": max(SIFIR, D(x.miktar) - D(x.faturalanan_miktar)),
                "kdv_orani": x.kdv_orani,
            }
            if "tutar" in v:
                r.update(birim_fiyat=D(x.birim_alis_fiyati), iskonto=D(x.iskonto_orani),
                         iskonto_2=D(x.iskonto_orani_2), iskonto_3=D(x.iskonto_orani_3),
                         kdv_dahil=bool(x.fiyat_kdv_dahil))
                h = satir_hesapla(x.miktar, x.birim_alis_fiyati, x.iskonto_orani or 0,
                                  x.iskonto_orani_2 or 0, x.iskonto_orani_3 or 0,
                                  x.kdv_orani or 0, bool(x.fiyat_kdv_dahil))
                r.update(toplam=h["toplam"], net=h["net"], kdv=h["kdv"], iskonto_tutari=h["iskonto"])
            satirlar.append(r)
        v["satirlar"] = satirlar
        if "tutar" in v:
            v["toplamlar"] = AlisSiparisiService.siparis_toplami(b.satirlar)
        return v
