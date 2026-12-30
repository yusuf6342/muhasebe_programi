"""Mobil okuma uçları. Yanıt alanları açıkça seçilir; maliyet yalnız yetkiyle eklenir."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from database.database import get_session
from mobil.ortak import (
    D, Hata, bugun, depo_izinli, hesap_izinli, izin, gerekli, kimlik, kapsam,
    norm, ozet_hash, pb, sayfa_listesi, sayfalama, sec, sube_izinli,
    tarih, tarih_filtre, aralik,
)

SIFIR = Decimal("0")


def kur_bilgisi(para: str, gun: date | None = None) -> dict:
    para = pb(para)
    gun = gun or bugun()
    if para == "TRY":
        return {"para_birimi": "TRY", "kur": Decimal("1"), "kur_tarihi": gun, "kur_kaynagi": None}
    from database.doviz_service import DovizService
    from database.models.doviz import DovizKuru

    kur = DovizService.kur_degeri(gun, para)
    with get_session() as s:
        k = s.scalar(
            select(DovizKuru).where(DovizKuru.currency_code == para, DovizKuru.rate_date <= gun)
            .order_by(DovizKuru.rate_date.desc()).limit(1)
        )
        return {
            "para_birimi": para, "kur": D(kur),
            "kur_tarihi": k.rate_date if k else None,
            "kur_kaynagi": k.source if k else None,
        }


def depolar() -> list[dict]:
    from database.models.stok import Depo

    with get_session() as s:
        return [
            sec(d, "id", "kod", "ad", "varsayilan")
            for d in s.scalars(select(Depo).where(Depo.aktif.is_(True)).order_by(Depo.ad, Depo.id)).all()
            if depo_izinli(d.id)
        ]


def depo_getir(s, depo_id, *, aktif=True):
    from database.models.stok import Depo

    d = s.get(Depo, kimlik(depo_id, "Depo"))
    if d is None or not depo_izinli(d.id):
        raise Hata(404, "bulunamadi", "Depo bulunamadı.")
    if aktif and not d.aktif:
        raise Hata(422, "pasif", "Depo pasif durumda.")
    return d


def _izinli_depo_adlari(s) -> set[str]:
    from database.models.stok import Depo

    return {d.ad for d in s.scalars(select(Depo)).all() if depo_izinli(d.id)}


def belge_kapsami(s, sorgu, model):
    k = kapsam.get() or {}
    if k.get("subeler") is not None and hasattr(model, "sube_id"):
        sorgu = sorgu.where(model.sube_id.in_([int(x) for x in k["subeler"]]))
    if k.get("depolar") is not None:
        for alan in ("depo", "teslim_depo", "giris_depo"):
            if hasattr(model, alan):
                sorgu = sorgu.where(getattr(model, alan).in_(list(_izinli_depo_adlari(s))))
                break
    return sorgu


def belge_kontrol(s, obj) -> None:
    if obj is None:
        raise Hata(404, "bulunamadi", "Belge bulunamadı.")
    if hasattr(obj, "sube_id") and not sube_izinli(obj.sube_id):
        raise Hata(404, "bulunamadi", "Belge bulunamadı.")
    k = kapsam.get() or {}
    if k.get("depolar") is not None:
        for alan in ("depo", "teslim_depo", "giris_depo"):
            if hasattr(obj, alan):
                if getattr(obj, alan) not in _izinli_depo_adlari(s):
                    raise Hata(404, "bulunamadi", "Belge bulunamadı.")
                break
    if getattr(obj, "is_deleted", False):
        raise Hata(404, "bulunamadi", "Belge bulunamadı.")


def cari_getir(s, cari_id, *, aktif=False):
    from database.models.cari import Cari

    c = s.get(Cari, kimlik(cari_id, "Cari"))
    if c is None or c.is_deleted:
        raise Hata(404, "bulunamadi", "Cari bulunamadı.")
    if aktif and not c.aktif:
        raise Hata(422, "pasif", "Cari pasif durumda.")
    return c


def _ara_sql(sorgu, q, kolonlar):
    """Türkçe karakter duyarsız arama için SQL ön filtresi yerine tüm adayları taramamak..."""
    return sorgu


def _eslesir(aranan: str, *degerler) -> bool:
    if not aranan:
        return True
    metin = norm(" ".join(str(d or "") for d in degerler))
    return all(p in metin for p in norm(aranan).split())


def _tarih_uygun(d, bas, son) -> bool:
    if isinstance(d, datetime):
        d = d.date()
    if bas and (d is None or d < bas):
        return False
    if son and (d is None or d > son):
        return False
    return True


def fiyat(stok, birim: str, cari=None, para="TRY", kurlar=None) -> Decimal | None:
    from database.fiyat_kaynagi_service import satis_kdv_haric
    from fatura_satir_birim_service import birim_satis_fiyati_tl

    p = birim_satis_fiyati_tl(stok.stok_kodu, birim, musteri=cari, kurlar=kurlar)
    if p is None or D(p) <= 0:
        return None
    kdv = stok.kdv_orani if stok.kdv_orani is not None else Decimal("20")
    p, _ = satis_kdv_haric(stok.stok_kodu, p, kdv, musteri=cari)
    if pb(para) != "TRY":
        kur = (kurlar or {}).get(pb(para))
        if not kur:
            raise Hata(422, "kur_yok", f"{para} kuru bulunamadı.")
        p = (D(p) / D(kur)).quantize(Decimal("0.0001"))
    return D(p)


def _stok_veri(s, st, q, detay=False, cari=None) -> dict:
    from database.models.stok import Depo
    from database.stok_service import StokService

    depo_id = kimlik(q["depo_id"], "Depo") if q.get("depo_id") else None
    if depo_id:
        depo_getir(s, depo_id, aktif=False)
    depo_map = {d.id: d for d in s.scalars(select(Depo)).all()}
    miktarlar = {}
    maliyet = SIFIR
    maliyet_bilinmiyor = False
    for lot in st.lotlar or []:
        if not depo_izinli(lot.depo_id) or (depo_id and lot.depo_id != depo_id):
            continue
        miktar = D(lot.kalan_miktar)
        miktarlar[lot.depo_id] = miktarlar.get(lot.depo_id, SIFIR) + miktar
        if izin("maliyet") and miktar > 0:
            if getattr(lot, "maliyet_bekleniyor", False) or lot.birim_maliyet is None:
                maliyet_bilinmiyor = True
            else:
                maliyet += miktar * D(lot.birim_maliyet)
    ana = (st.birim or "Adet").strip() or "Adet"
    v = {
        "id": st.id, "kod": st.stok_kodu, "ad": st.stok_adi, "barkod": st.barkod or "",
        "birim": ana, "aktif": bool(st.aktif), "kdv_orani": st.kdv_orani,
        "miktar": sum(miktarlar.values(), SIFIR),
        "depolar": [
            {"depo_id": i, "depo": depo_map[i].ad if i in depo_map else str(i), "miktar": m}
            for i, m in sorted(miktarlar.items(), key=lambda x: x[0] or 0)
        ],
        "resim": bool(st.resimler),
    }
    birimler = [ana]
    for b in st.birimler or []:
        if b.aktif is not False and b.birim_adi and b.birim_adi not in birimler:
            birimler.append(b.birim_adi)
    liste = []
    for b in birimler:
        try:
            carpan = StokService.birim_carpani_kesin(st, b)
        except ValueError:
            continue
        u = {"birim": b, "carpan": carpan}
        bk = next((x for x in st.birimler or [] if x.birim_adi == b and x.aktif is not False), None)
        if bk is not None:
            u["barkod"] = bk.birim_barkod or ""
            u["satis"] = bk.satis_kullanilabilir is not False
        if izin("fiyat") and (detay or b == ana):
            try:
                u["fiyat"] = fiyat(st, b, cari)
            except ValueError:
                u["fiyat"] = None
            u["para_birimi"] = "TRY"
            u["kdv_dahil"] = False
        liste.append(u)
    v["birimler"] = liste
    if izin("fiyat"):
        temel = next((u for u in liste if u["birim"] == ana), {})
        v["fiyat"] = temel.get("fiyat")
        v["para_birimi"] = "TRY"
    if izin("maliyet") and detay:
        pozitif = sum((D(l.kalan_miktar) for l in st.lotlar or []
                       if D(l.kalan_miktar) > 0 and depo_izinli(l.depo_id)
                       and (not depo_id or l.depo_id == depo_id)), SIFIR)
        if maliyet_bilinmiyor or pozitif <= 0:
            v["maliyet"] = None
            v["maliyet_durumu"] = "Maliyet bilgisi yok"
        else:
            v["maliyet"] = (maliyet / pozitif).quantize(Decimal("0.0001"))
            v["maliyet_toplami"] = maliyet.quantize(Decimal("0.01"))
            v["maliyet_durumu"] = "Kalan lotlar"
    return v


def _stok_yukle():
    from database.models.stok import StokKarti

    return [
        selectinload(StokKarti.fiyatlar), selectinload(StokKarti.lotlar),
        selectinload(StokKarti.birimler), selectinload(StokKarti.resimler),
    ]


def stok_liste(q):
    from database.models.stok import StokKarti, StokBirim, StokBarkod

    gerekli("stok")
    aranan = (q.get("q") or "").strip()
    sayfa, adet = sayfalama(q)
    with get_session() as s:
        sorgu = select(StokKarti).where(StokKarti.is_deleted.is_not(True))
        if q.get("pasif") != "1":
            sorgu = sorgu.where(StokKarti.aktif.is_(True))
        sorgu = tarih_filtre(sorgu, func.date(StokKarti.olusturma_tarihi), {}) if not (q.get("bas") or q.get("son")) else sorgu
        bas, son = aralik(q)
        if bas:
            sorgu = sorgu.where(StokKarti.olusturma_tarihi >= datetime.combine(bas, datetime.min.time()))
        if son:
            sorgu = sorgu.where(StokKarti.olusturma_tarihi < datetime.combine(son + timedelta(days=1), datetime.min.time()))
        if aranan:
            # Ad, kod ve barkodları hafif sütun sorgusuyla tara.
            ek = {}
            for sid, kod in s.execute(select(StokBirim.stok_id, StokBirim.birim_barkod).where(StokBirim.birim_barkod == aranan)):
                ek[sid] = True
            for sid, kod in s.execute(select(StokBarkod.stok_id, StokBarkod.barkod).where(StokBarkod.barkod == aranan)):
                ek[sid] = True
            aday = sorgu.with_only_columns(StokKarti.id, StokKarti.stok_kodu, StokKarti.stok_adi, StokKarti.barkod)
            idler = [
                r.id for r in s.execute(aday.order_by(StokKarti.stok_adi, StokKarti.id))
                if r.id in ek or _eslesir(aranan, r.stok_kodu, r.stok_adi, r.barkod)
            ]
        else:
            idler = list(s.scalars(sorgu.with_only_columns(StokKarti.id).order_by(StokKarti.stok_adi, StokKarti.id)))
        parca = idler[(sayfa - 1) * adet: sayfa * adet]
        kartlar = {
            st.id: st for st in s.scalars(
                select(StokKarti).where(StokKarti.id.in_(parca)).options(*_stok_yukle())
            ).all()
        } if parca else {}
        cari = cari_getir(s, q["cari_id"]) if q.get("cari_id") and izin("cari") else None
        return {
            "kayitlar": [_stok_veri(s, kartlar[i], q, detay=bool(q.get("detay")), cari=cari) for i in parca],
            "toplam": len(idler), "sayfa": sayfa, "devam": sayfa * adet < len(idler),
        }


def stok_detay(sid, q):
    from database.models.stok import StokKarti

    gerekli("stok")
    with get_session() as s:
        st = s.scalar(select(StokKarti).where(StokKarti.id == sid).options(*_stok_yukle()))
        if st is None or st.is_deleted:
            raise Hata(404, "bulunamadi", "Ürün bulunamadı.")
        cari = cari_getir(s, q["cari_id"]) if q.get("cari_id") and izin("cari") else None
        v = _stok_veri(s, st, q, detay=True, cari=cari)
    para = pb(q.get("para_birimi"))
    if para != "TRY" and izin("fiyat"):
        k = kur_bilgisi(para)
        with get_session() as s:
            st = s.get(StokKarti, sid)
            cari = cari_getir(s, q["cari_id"]) if q.get("cari_id") and izin("cari") else None
            for u in v["birimler"]:
                u["fiyat"] = fiyat(st, u["birim"], cari, para, {para: k["kur"]})
                u["para_birimi"] = para
            v["fiyat"] = next((u["fiyat"] for u in v["birimler"] if u["birim"] == v["birim"]), None)
            v["para_birimi"] = para
        v.update(k)
    return v


def barkod(q):
    from database.barkod_okut_service import barkod_ile_ara, barkod_temizle
    from database.models.stok import StokKarti

    gerekli("stok")
    kod = barkod_temizle(q.get("kod") or "")
    r = barkod_ile_ara(kod)
    if r["durum"] in ("gecersiz", "bulunamadi", "pasif", "satis_kapali", "birim_hatasi"):
        return {"durum": r["durum"], "mesaj": r["mesaj"], "barkod": kod, "urunler": []}
    kayitlar = [r["kayit"]] if r.get("kayit") else list(r.get("liste") or [])
    urunler = []
    for k in kayitlar:
        sid = int(k["stok_id"])
        u = stok_detay(sid, q)
        birim = (k.get("birim") or u["birim"]).strip()
        with get_session() as s:
            st = s.get(StokKarti, sid)
            for b in st.birimler or []:
                if b.aktif is not False and (b.birim_barkod or "").strip() == kod:
                    birim = b.birim_adi
            for b in st.barkodlar or []:
                if (b.barkod or "").strip() == kod and b.birim:
                    birim = b.birim
        secili = next((b for b in u["birimler"] if norm(b["birim"]) == norm(birim)), None)
        if secili is None:
            return {"durum": "birim_hatasi", "mesaj": "Barkodun birimi ürün kartında tanımlı değil.", "barkod": kod, "urunler": []}
        u["okunan_birim"] = secili["birim"]
        u["okunan_carpan"] = secili["carpan"]
        u["okunan_barkod"] = kod
        if izin("fiyat"):
            u["okunan_fiyat"] = secili.get("fiyat")
        urunler.append(u)
    return {"durum": r["durum"], "mesaj": r["mesaj"], "barkod": kod, "urunler": urunler}


def _vadesi_gecen(s, cid) -> Decimal:
    from database.acik_kalem_service import AcikKalemService

    toplam = SIFIR
    for k in AcikKalemService.secim_listesi(s, cid, para_birimi="TRY"):
        v = k.get("vade")
        if isinstance(v, datetime):
            v = v.date()
        if isinstance(v, date) and v < bugun():
            toplam += D(k["kalan"])
    return toplam


def _yon(b):
    return "Borçlu" if b > 0 else ("Alacaklı" if b < 0 else "Dengede")


def cari_liste(q):
    from database.models.cari import Cari
    from database.cari_bakiye_service import liste_bakiyeleri

    gerekli("cari")
    aranan = (q.get("q") or "").strip()
    sayfa, adet = sayfalama(q)
    with get_session() as s:
        sorgu = select(Cari).where(Cari.is_deleted.is_not(True))
        if q.get("pasif") != "1":
            sorgu = sorgu.where(Cari.aktif.is_(True))
        bas, son = aralik(q)
        if bas:
            sorgu = sorgu.where(Cari.olusturma_tarihi >= datetime.combine(bas, datetime.min.time()))
        if son:
            sorgu = sorgu.where(Cari.olusturma_tarihi < datetime.combine(son + timedelta(days=1), datetime.min.time()))
        tur = q.get("tur")
        adaylar = s.execute(
            sorgu.with_only_columns(Cari.id, Cari.cari_kodu, Cari.unvan, Cari.telefon, Cari.cari_turu)
            .order_by(Cari.unvan, Cari.id)
        ).all()
        idler = []
        for r in adaylar:
            if tur == "musteri" and "tedarik" in norm(r.cari_turu) and "musteri" not in norm(r.cari_turu):
                continue
            if tur == "tedarikci" and "tedarik" not in norm(r.cari_turu):
                continue
            if _eslesir(aranan, r.cari_kodu, r.unvan, r.telefon):
                idler.append(r.id)
        parca = idler[(sayfa - 1) * adet: sayfa * adet]
    bakiyeler = liste_bakiyeleri(parca) if parca else {}
    with get_session() as s:
        kayitlar = []
        for i in parca:
            c = s.get(Cari, i)
            b = D(bakiyeler.get(i))
            kayitlar.append({
                **sec(c, "id", "cari_kodu", "unvan", "cari_turu", "telefon", "aktif"),
                "bakiye": b, "yon": _yon(b), "para_birimi": "TRY",
            })
    return {"kayitlar": kayitlar, "toplam": len(idler), "sayfa": sayfa, "devam": sayfa * adet < len(idler)}


def cari_hareketleri(cid, q, tum=False):
    from database.cari_bakiye_service import _kayitlari_topla
    from database.models.cari import CariIslem

    gerekli("cari")
    bas, son = aralik(q)
    with get_session() as s:
        cari_getir(s, cid)
        kayitlar = _kayitlari_topla(s, cid, as_of=None, strict_before=False, exclude_belge_no=None, currency=None)
        islemler = {}
        for h in s.scalars(select(CariIslem).where(CariIslem.cari_id == cid).order_by(CariIslem.id)).all():
            islemler.setdefault(h.belge_no or "", []).append(h)
        from database import cari_yuruyen_bakiye
        from database.cari_service import CariService

        # Sıra ve yürüyen bakiye masaüstüyle aynı anahtardan; kapsam net bakiyeyle aynı.
        defter = CariService._defter(s, cid)
        ci_saat = {k["hareket_id"]: k.get("islem_saati") for k in defter if k["hareket_kaynak"] == "cari_islem"}
        sh_kayit = {}
        for k in defter:
            if k["hareket_kaynak"] == "satis_hareketi":
                sh_kayit.setdefault(k["belge_no"] or "", []).append(k)
        tumu = []
        kullanilan = {}
        for i, (t, belge, borc, alacak) in enumerate(kayitlar):
            if isinstance(t, datetime):
                t = t.date()
            aday = [
                h for h in islemler.get(belge or "", [])
                if h.id not in kullanilan and h.tarih == t and D(h.borc) == D(borc) and D(h.alacak) == D(alacak)
            ]
            h = aday[0] if aday else None
            if h:
                kullanilan[h.id] = True
            sh = None if h or not sh_kayit.get(belge or "") else sh_kayit[belge or ""].pop()
            tumu.append({
                "id": f"ci-{h.id}" if h else f"b-{i}",
                "tarih": t, "belge_no": belge, "borc": D(borc), "alacak": D(alacak),
                "islem_saati": (ci_saat.get(h.id, h.islem_saati) if h else (sh or {}).get("islem_saati")),
                "aciklama": (h.aciklama or h.islem_turu) if h else "",
                "tur": h.islem_turu if h else "",
                "hareket_kaynak": "cari_islem" if h else "satis_hareketi",
                "hareket_id": h.id if h else (sh or {}).get("hareket_id", i),
            })
        liste = []
        for v in reversed(cari_yuruyen_bakiye.hesapla(tumu, "bakiye")):
            for alan in ("hareket_kaynak", "hareket_id", "kronolojik_sira"):
                v.pop(alan)
            if _tarih_uygun(v["tarih"], bas, son) and _eslesir(
                    q.get("q") or "", v["belge_no"], v["aciklama"], v["tur"]):
                liste.append(v)
    return liste if tum else sayfa_listesi(liste, q)


def cari_detay(cid, q):
    from database.cari_bakiye_service import net_bakiye
    from database.acik_kalem_service import AcikKalemService

    gerekli("cari")
    with get_session() as s:
        c = cari_getir(s, cid)
        v = sec(c, "id", "cari_kodu", "unvan", "cari_turu", "telefon", "telefon2", "whatsapp",
                "email", "adres", "il", "ilce", "aktif")
        v["vadesi_gecen"] = _vadesi_gecen(s, cid)
        v["evrak_secimi_zorunlu"] = ortak_cari(s, c)
        AcikKalemService.diger_para_kalemleri  # diğer para birimleri aşağıda
    b = net_bakiye(cid)
    v.update(bakiye=D(b["bakiye"]), yon=_yon(D(b["bakiye"])), para_birimi="TRY",
             toplam_borc=b["toplam_borc"], toplam_alacak=b["toplam_alacak"])
    v["hareketler"] = cari_hareketleri(cid, q)
    return v


def ortak_cari(s, c) -> bool:
    from database.acik_kalem_service import AcikKalemService

    if AcikKalemService.ortak_pesin_perakende_cari_mi(s, c.id):
        return True
    try:
        from hizli_satis_musteri import PERAKENDE_MUSTERI_KOD, PERAKENDE_MUSTERI_UNVAN

        if c.cari_kodu == PERAKENDE_MUSTERI_KOD or norm(c.unvan) == norm(PERAKENDE_MUSTERI_UNVAN):
            return True
    except ImportError:
        pass
    return False


def _fatura_model(tur):
    if tur == "satis":
        gerekli("satis")
        from database.models.satis_faturasi import SatisFaturasi
        return SatisFaturasi
    if tur == "alis":
        gerekli("alis")
        from database.models.alis_faturasi import AlisFaturasi
        return AlisFaturasi
    raise Hata(404, "bulunamadi", "Belge türü bulunamadı.")


def fatura_tutari(f, tur) -> Decimal:
    if tur == "satis":
        from database.satis_faturasi_service import SatisFaturasiService
        return D(SatisFaturasiService.net_toplam(f))
    return D(f.tl_genel_toplam)


def _fatura_ozet(s, f, tur):
    from database.models.cari import Cari

    c = f.cari if getattr(f, "cari", None) is not None else (s.get(Cari, f.cari_id) if f.cari_id else None)
    v = {
        "id": f.id, "tur": tur, "belge_no": f.fatura_no, "tarih": f.fatura_tarihi,
        "vade_tarihi": f.vade_tarihi, "cari_id": f.cari_id, "cari": c.unvan if c else "",
        "durum": f.durum, "onaylandi": bool(f.onaylandi), "para_birimi": pb(f.para_birimi),
        "kur": f.kur, "kur_tarihi": f.kur_tarihi, "kur_kaynagi": f.kur_kaynagi,
        "depo": f.depo,
    }
    if tur == "alis":
        v["tedarikci_fatura_no"] = f.tedarikci_fatura_no
    if (izin("fiyat") and tur == "satis") or (tur == "alis" and (izin("fiyat") or izin("maliyet") or izin("alis_fiyat"))):
        v["tutar"] = fatura_tutari(f, tur)
        v["tutar_para_birimi"] = "TRY"
    return v


def _fatura_liste_ham(s, tur, q):
    from database.models.cari import Cari

    m = _fatura_model(tur)
    sorgu = belge_kapsami(s, select(m), m)
    if hasattr(m, "is_deleted"):
        sorgu = sorgu.where(m.is_deleted.is_not(True))
    sorgu = tarih_filtre(sorgu, m.fatura_tarihi, q)
    if q.get("cari_id"):
        sorgu = sorgu.where(m.cari_id == kimlik(q["cari_id"], "Cari"))
    if q.get("depo_id"):
        sorgu = sorgu.where(m.depo == depo_getir(s, q["depo_id"], aktif=False).ad)
    if q.get("kesin") == "1":
        sorgu = sorgu.where(m.onaylandi.is_(True), or_(m.durum.is_(None), m.durum.notin_(["İPTAL", "IPTAL", "TASLAK"])))
    aranan = (q.get("q") or "").strip()
    if aranan:
        # Türkçe duyarsız eşleşme için cari ve belge numaralarını süz.
        cariler = [
            r.id for r in s.execute(select(Cari.id, Cari.unvan, Cari.cari_kodu))
            if _eslesir(aranan, r.unvan, r.cari_kodu)
        ]
        kolonlar = [m.id, m.fatura_no]
        if tur == "alis":
            kolonlar.append(m.tedarikci_fatura_no)
        nolar = [
            r[0] for r in s.execute(sorgu.with_only_columns(*kolonlar))
            if _eslesir(aranan, *r[1:])
        ]
        kosullar = []
        if cariler:
            kosullar.append(m.cari_id.in_(cariler))
        if nolar:
            kosullar.append(m.id.in_(nolar))
        if not kosullar:
            sorgu = sorgu.where(m.id < 0)
        else:
            sorgu = sorgu.where(or_(*kosullar))
    return sorgu.order_by(m.fatura_tarihi.desc(), m.id.desc())


def fatura_liste(tur, q):
    from mobil.ortak import sayfa_sorgu

    with get_session() as s:
        return sayfa_sorgu(s, _fatura_liste_ham(s, tur, q), q, lambda f: _fatura_ozet(s, f, tur))


def fatura_detay(tur, fid, q=None):
    from database.satis_siparisi_service import satir_hesapla

    m = _fatura_model(tur)
    with get_session() as s:
        f = s.get(m, fid)
        belge_kontrol(s, f)
        v = _fatura_ozet(s, f, tur)
        v["aciklama"] = f.aciklama
        fiyat_var = "tutar" in v
        satirlar = []
        for x in f.satirlar:
            r = sec(x, "id", "urun_kodu", "urun_adi", "miktar", "birim", "kdv_orani")
            if fiyat_var:
                r.update(sec(x, "birim_fiyat", "iskonto_orani", "iskonto_orani_2", "iskonto_orani_3", "fiyat_kdv_dahil"))
                h = satir_hesapla(x.miktar, x.birim_fiyat, x.iskonto_orani or 0, x.iskonto_orani_2 or 0,
                                  x.iskonto_orani_3 or 0, x.kdv_orani or 0, bool(x.fiyat_kdv_dahil))
                r["toplam"] = h["toplam"]
            satirlar.append(r)
        v["satirlar"] = satirlar
        if fiyat_var:
            v["toplamlar"] = {"matrah": f.tl_matrah, "kdv": f.tl_kdv, "genel_toplam": v["tutar"]}
        if tur == "satis" and izin("tahsilat"):
            from database.acik_kalem_service import AcikKalemService

            v["acik_kalemler"] = [
                k["hareket_id"] for k in AcikKalemService.secim_listesi(s, f.cari_id)
                if k["evrak_no"] == f.fatura_no
            ] if f.cari_id else []
        return v


def siparis_surumu(sp) -> str:
    ust = sec(sp, "id", "siparis_no", "siparis_tarihi", "termin_tarihi", "teslim_sekli", "cari_id",
              "sube_id", "aciklama", "durum", "depo", "teslimat_adresi", "para_birimi", "kur",
              "genel_toplam", "genel_islem_turu", "genel_islem_tutari", "updated_at")
    satirlar = [
        sec(x, "id", "urun_kodu", "urun_adi", "miktar", "birim", "birim_satis_fiyati",
            "iskonto_orani", "iskonto_orani_2", "iskonto_orani_3", "kdv_orani",
            "fiyat_kdv_dahil", "irsaliyelenen_miktar", "faturalanan_miktar")
        for x in sorted(sp.satirlar, key=lambda z: z.id or 0)
    ]

    def sabit(v):
        if isinstance(v, Decimal):
            return format(v.normalize(), "f")
        if isinstance(v, dict):
            return {k: sabit(x) for k, x in v.items()}
        if isinstance(v, list):
            return [sabit(x) for x in v]
        return v

    return ozet_hash(sabit({"ust": ust, "satirlar": satirlar}))[:32]


def _siparis_ozet(sp) -> dict:
    from database.satis_siparisi_service import siparis_ilerleme

    bagli = any(D(x.irsaliyelenen_miktar) > 0 or D(x.faturalanan_miktar) > 0 for x in sp.satirlar)
    v = {
        "id": sp.id, "tur": "siparis", "belge_no": sp.siparis_no, "tarih": sp.siparis_tarihi,
        "termin_tarihi": sp.termin_tarihi, "cari_id": sp.cari_id,
        "cari": sp.cari.unvan if sp.cari else "", "durum": sp.durum,
        "ilerleme": siparis_ilerleme(sp), "depo": sp.depo,
        "para_birimi": pb(sp.para_birimi), "kur": sp.kur,
        "duzenlenebilir": not bagli and (sp.durum or "") not in ("İPTAL", "IPTAL"),
    }
    if izin("fiyat"):
        v["tutar"] = D(sp.genel_toplam)
    return v


def siparis_liste(q):
    from database.models.satis_siparisi import SatisSiparisi
    from database.satis_siparisi_service import siparis_ilerleme

    gerekli("satis")
    sayfa, adet = sayfalama(q)
    with get_session() as s:
        sorgu = belge_kapsami(s, select(SatisSiparisi), SatisSiparisi)
        sorgu = tarih_filtre(sorgu, SatisSiparisi.siparis_tarihi, q)
        if q.get("cari_id"):
            sorgu = sorgu.where(SatisSiparisi.cari_id == kimlik(q["cari_id"], "Cari"))
        if q.get("depo_id"):
            sorgu = sorgu.where(SatisSiparisi.depo == depo_getir(s, q["depo_id"], aktif=False).ad)
        sorgu = sorgu.options(selectinload(SatisSiparisi.satirlar), selectinload(SatisSiparisi.cari))
        sorgu = sorgu.order_by(SatisSiparisi.siparis_tarihi.desc(), SatisSiparisi.id.desc())
        durum = q.get("durum")
        harita = {
            "bekleyen": {"BEKLİYOR"}, "kismi": {"KISMEN TAMAMLANDI"},
            "tamamlanan": {"TAMAMLANDI"}, "taslak": {"TASLAK"},
            "acik": {"BEKLİYOR", "KISMEN TAMAMLANDI"},
        }
        aranan = q.get("q") or ""
        uygun = []
        for sp in s.scalars(sorgu):
            if durum in harita and siparis_ilerleme(sp) not in harita[durum]:
                continue
            if not _eslesir(aranan, sp.siparis_no, sp.cari.unvan if sp.cari else "", sp.musteri_siparis_no):
                continue
            if q.get("belge_no") and not _eslesir(q["belge_no"], sp.siparis_no):
                continue
            uygun.append(sp)
        parca = uygun[(sayfa - 1) * adet: sayfa * adet]
        return {"kayitlar": [_siparis_ozet(sp) for sp in parca], "toplam": len(uygun),
                "sayfa": sayfa, "devam": sayfa * adet < len(uygun)}


def siparis_detay(sid, q=None):
    from database.models.satis_siparisi import SatisSiparisi
    from database.satis_siparisi_service import belge_toplamlari, satir_hesapla

    gerekli("satis")
    with get_session() as s:
        sp = s.get(SatisSiparisi, sid)
        belge_kontrol(s, sp)
        v = _siparis_ozet(sp)
        v.update(sec(sp, "teslimat_adresi", "teslimat_il", "teslimat_ilce", "teslim_sekli", "aciklama", "sube_id"))
        v["surum"] = siparis_surumu(sp)
        from database.models.stok import Depo, StokKarti

        d = s.scalar(select(Depo).where(Depo.ad == sp.depo)) if sp.depo else None
        v["depo_id"] = d.id if d else None
        satirlar = []
        for x in sp.satirlar:
            st = s.get(StokKarti, x.product_id) if x.product_id else s.scalar(
                select(StokKarti).where(StokKarti.stok_kodu == x.urun_kodu))
            teslim = max(D(x.irsaliyelenen_miktar), D(x.faturalanan_miktar))
            r = {
                "id": x.id, "stok_id": st.id if st else None, "urun_kodu": x.urun_kodu,
                "urun_adi": x.urun_adi, "miktar": D(x.miktar), "birim": x.birim,
                "teslim_edilen": teslim, "sevk_edilen": D(x.irsaliyelenen_miktar),
                "faturalanan": D(x.faturalanan_miktar),
                "kalan": max(SIFIR, D(x.miktar) - teslim), "kdv_orani": x.kdv_orani,
            }
            if izin("fiyat"):
                r.update(birim_fiyat=D(x.birim_satis_fiyati), iskonto=D(x.iskonto_orani),
                         iskonto_2=D(x.iskonto_orani_2), iskonto_3=D(x.iskonto_orani_3),
                         kdv_dahil=bool(x.fiyat_kdv_dahil))
                r["toplam"] = satir_hesapla(x.miktar, x.birim_satis_fiyati, x.iskonto_orani or 0,
                                            x.iskonto_orani_2 or 0, x.iskonto_orani_3 or 0,
                                            x.kdv_orani or 0, bool(x.fiyat_kdv_dahil))["toplam"]
            satirlar.append(r)
        v["satirlar"] = satirlar
        if izin("fiyat"):
            v["toplamlar"] = belge_toplamlari(sp.satirlar)
            v["toplamlar"]["genel_toplam"] = D(sp.genel_toplam)
        return v


def _hesap_turu(h) -> str:
    alt = (h.alt_hesap_turu or "").upper()
    tur = norm(h.hesap_turu)
    if alt == "POS":
        return "pos"
    if alt == "KREDI_KARTI" or "kredi" in tur:
        return "kart"
    if tur == "kasa":
        return "nakit"
    if alt in ("MEVDUAT", "KMH") or tur == "banka":
        return "havale"
    return "diger"


def finans_liste(q):
    from database.finans_service import FinansService

    gerekli("finans")
    hesaplar = [h for h in FinansService.hesaplar(aktif_only=True, hareketler=False) if hesap_izinli(h.id)]
    bakiyeler, _ = FinansService.hesap_bakiyeleri_toplu(hesaplar)
    liste = []
    for h in hesaplar:
        if not _eslesir(q.get("q") or "", h.hesap_adi, h.banka_adi):
            continue
        liste.append({
            "id": h.id, "ad": h.hesap_adi, "tur": _hesap_turu(h), "hesap_turu": h.hesap_turu,
            "bakiye": bakiyeler.get(h.id, SIFIR), "para_birimi": pb(FinansService.hesap_pb(h)),
        })
    v = sayfa_listesi(liste, q)
    if izin("kart"):
        v["kartlar"] = kartlar()
    return v


def kartlar() -> list[dict]:
    from database.models.finans import KrediKartiTanimi
    from database.kredi_karti_ekstre_service import KrediKartiEkstreService

    gerekli("kart")
    with get_session() as s:
        kart_listesi = list(s.scalars(select(KrediKartiTanimi).where(
            KrediKartiTanimi.aktif.is_(True)).order_by(KrediKartiTanimi.id)).all())
        kart_listesi = [k for k in kart_listesi if not k.bagli_hesap_id or hesap_izinli(k.bagli_hesap_id)]
        if not kart_listesi:
            return []
        veri = KrediKartiEkstreService.donem_borclari(
            s, kart_ids=[k.id for k in kart_listesi], sema_hazirla=False)
        sonuc = []
        for k in kart_listesi:
            d = veri.get(int(k.id))
            if d is None:
                continue
            o = KrediKartiEkstreService.borc_ozeti_hesapla(d, bugun=bugun(), session=s)
            tarihler = sorted(
                g["son_odeme_tarihi"] for g in d["donemler"].values()
                if g.get("son_odeme_tarihi") and D(g.get("kalan")) > 0
            )
            sonuc.append({
                "id": k.id, "ad": k.kart_adi, "son_dort_hane": k.son_dort_hane,
                "borc": o.get("toplam_borc"), "kullanilabilir_limit": o.get("kullanilabilir"),
                "limit": o.get("limit"), "son_odeme_tarihi": tarihler[0] if tarihler else None,
                "para_birimi": o.get("para_birimi"),
            })
        return sonuc


def finans_detay(hid, q):
    from database.models.finans import FinansHesabi, FinansHareketi
    from database.finans_service import FinansService
    from database.finans_zaman_service import hareket_zamanlari
    from mobil.ortak import sayfa_sorgu

    gerekli("finans")
    with get_session() as s:
        h = s.get(FinansHesabi, hid)
        if h is None or not hesap_izinli(hid):
            raise Hata(404, "bulunamadi", "Hesap bulunamadı.")
        sorgu = select(FinansHareketi).where(FinansHareketi.hesap_id == hid)
        sorgu = tarih_filtre(sorgu, FinansHareketi.tarih, q)
        k = kapsam.get() or {}
        if k.get("subeler") is not None:
            sorgu = sorgu.where(FinansHareketi.sube_id.in_([int(x) for x in k["subeler"]]))
        aranan = (q.get("q") or "").strip()
        if aranan:
            idler = [
                r.id for r in s.execute(sorgu.with_only_columns(
                    FinansHareketi.id, FinansHareketi.belge_no, FinansHareketi.aciklama, FinansHareketi.hareket_turu))
                if _eslesir(aranan, r.belge_no, r.aciklama, r.hareket_turu)
            ]
            sorgu = sorgu.where(FinansHareketi.id.in_(idler)) if idler else sorgu.where(FinansHareketi.id < 0)
        sorgu = sorgu.order_by(FinansHareketi.tarih.desc(), FinansHareketi.id.desc())
        sayfa = sayfa_sorgu(s, sorgu, q, lambda x: x)
        zamanlar = hareket_zamanlari(s, sayfa["kayitlar"])
        sayfa["kayitlar"] = [
            {**sec(x, "id", "tarih", "hareket_turu", "belge_no", "tutar", "para_birimi", "kur", "aciklama"),
             "islem_saati": (zamanlar.get(x.id) or {}).get("islem_saati")}
            for x in sayfa["kayitlar"]
        ]
        hesap = {"id": h.id, "ad": h.hesap_adi, "tur": _hesap_turu(h),
                 "para_birimi": pb(FinansService.hesap_pb(h))}
    b, _ = FinansService.hesap_bakiyeleri_toplu([h])
    hesap["bakiye"] = b.get(hid, SIFIR)
    return {"hesap": hesap, "hareketler": sayfa}


def tahsilat_liste(q):
    from database.models.finans import KasaMakbuzu
    from database.models.cari import Cari

    gerekli("finans")
    with get_session() as s:
        sorgu = belge_kapsami(s, select(KasaMakbuzu).where(KasaMakbuzu.makbuz_turu == "TAHSILAT"), KasaMakbuzu)
        sorgu = tarih_filtre(sorgu, KasaMakbuzu.tarih, q)
        if q.get("cari_id"):
            sorgu = sorgu.where(KasaMakbuzu.cari_id == kimlik(q["cari_id"], "Cari"))
        if q.get("kesin") == "1":
            sorgu = sorgu.where(KasaMakbuzu.durum.notin_(["IPTAL", "İPTAL"]))
        liste = []
        for m in s.scalars(sorgu.order_by(KasaMakbuzu.tarih.desc(), KasaMakbuzu.id.desc())):
            if not hesap_izinli(m.finans_hesap_id):
                continue
            c = s.get(Cari, m.cari_id) if m.cari_id else None
            ad = c.unvan if c else ""
            if not _eslesir(q.get("q") or "", m.makbuz_no, m.belge_no, ad):
                continue
            liste.append({
                "id": m.id, "tur": "tahsilat", "belge_no": m.belge_no, "makbuz_no": m.makbuz_no,
                "tarih": m.tarih, "cari_id": m.cari_id, "cari": ad, "tutar": D(m.tutar),
                "durum": m.durum, "para_birimi": "TRY",
            })
    return sayfa_listesi(liste, q)


def _gunluk_tahsilat_kalemleri(s, gun: date) -> list[dict]:
    from database.giris_ozet_service import gunluk_tahsilat

    k = kapsam.get() or {}
    subeler = k.get("subeler")
    if subeler is None:
        kalemler = gunluk_tahsilat(s, gun)["kalemler"]
    else:
        kalemler = []
        for sid in sorted({int(x) for x in subeler}):
            kalemler.extend(gunluk_tahsilat(s, gun, sube_id=sid)["kalemler"])
    if k.get("hesaplar") is not None:
        sonuc = []
        for x in kalemler:
            hesaplar = x.get("tahsilat_hesaplari") or []
            if hesaplar and all(h.get("id") is not None and hesap_izinli(h["id"]) for h in hesaplar):
                sonuc.append(x)
        kalemler = sonuc
    return kalemler


def _tahsilat_ozeti(kalemler: list[dict]) -> dict:
    return {
        "tutar": sum((D(x["tutar"]) for x in kalemler), SIFIR),
        "adet": len({x["belge_no"] for x in kalemler if D(x["tutar"]) > 0}),
        "para_birimi": "TRY",
    }


def gunluk_tahsilat_liste(q):
    from database.models.finans import KasaMakbuzu
    from database.models.satis_faturasi import SatisFaturasi

    gerekli("finans")
    bas, son = aralik(q)
    if not bas and not son:
        bas = son = bugun()
    bas = bas or son
    son = son or bas
    if (son - bas).days > 30:
        raise Hata(422, "tarih_araligi", "Günlük tahsilat ayrıntısı için en fazla 31 günlük aralık seçin.")
    liste = []
    with get_session() as s:
        gun = son
        while gun >= bas:
            from database.islem_siralama import kalemleri_sirala

            for x in kalemleri_sirala(_gunluk_tahsilat_kalemleri(s, gun)):
                bn = x.get("belge_no") or ""
                if not _eslesir(q.get("q") or "", bn, x.get("cari"), x.get("kaynak"), x.get("yontem")):
                    continue
                r = {
                    "id": None, "tur": "gunluk_tahsilat", "belge_no": bn,
                    "tarih": x["tarih"], "cari": x.get("cari") or "",
                    "tutar": D(x["tutar"]), "para_birimi": "TRY",
                    "durum": " · ".join(v for v in (x.get("kaynak"), x.get("yontem")) if v),
                }
                makbuzlar = list(s.scalars(select(KasaMakbuzu).where(
                    KasaMakbuzu.belge_no == bn, KasaMakbuzu.makbuz_turu == "TAHSILAT").limit(2))) if bn else []
                m = makbuzlar[0] if len(makbuzlar) == 1 else None
                if m is not None and sube_izinli(m.sube_id) and hesap_izinli(m.finans_hesap_id):
                    r.update(id=m.id, tur="tahsilat", makbuz_no=m.makbuz_no)
                elif bn and not makbuzlar and izin("satis") and x.get("kaynak") in ("Fatura tahsilatı", "POS tahsilatı"):
                    faturalar = list(s.scalars(select(SatisFaturasi).where(SatisFaturasi.fatura_no == bn).limit(2)))
                    f = faturalar[0] if len(faturalar) == 1 else None
                    if f is not None:
                        try:
                            belge_kontrol(s, f)
                        except Hata:
                            pass
                        else:
                            r.update(id=f.id, tur="satis")
                liste.append(r)
            gun -= timedelta(days=1)
    for i, r in enumerate(liste):
        r["satir_kimligi"] = f"{r['tarih']}:{i}:{r['belge_no']}"
    sonuc = sayfa_listesi(liste, q)
    sonuc["ozet"] = _tahsilat_ozeti(liste)
    return sonuc


def tahsilat_detay(mid, q=None, tur="tahsilat"):
    from database.models.finans import KasaMakbuzu, FinansHesabi, PosValorKaydi
    from database.models.cari import Cari, CariKapatma, SatisHareketi

    if not (izin("finans") or izin(tur)):
        gerekli("finans")
    with get_session() as s:
        m = s.get(KasaMakbuzu, mid)
        if m is None or m.makbuz_turu != ("ODEME" if tur == "odeme" else "TAHSILAT"):
            raise Hata(404, "bulunamadi", "Makbuz bulunamadı.")
        belge_kontrol(s, m)
        if not hesap_izinli(m.finans_hesap_id):
            raise Hata(404, "bulunamadi", "Makbuz bulunamadı.")
        from database.session_manager import oturum

        if not izin("finans") and m.created_by_user_id != oturum.user_id:
            raise Hata(404, "bulunamadi", "Makbuz bulunamadı.")
        c = s.get(Cari, m.cari_id)
        satirlar = []
        for x in m.satirlar:
            if x.finans_hesap_id and not hesap_izinli(x.finans_hesap_id):
                raise Hata(404, "bulunamadi", "Makbuz bulunamadı.")
            h = s.get(FinansHesabi, x.finans_hesap_id) if x.finans_hesap_id else None
            hesap_adi = h.hesap_adi if h else ""
            if x.kredi_karti_id:
                from database.models.finans import KrediKartiTanimi
                kk = s.get(KrediKartiTanimi, x.kredi_karti_id)
                if kk is not None:
                    hesap_adi = kk.kart_adi
            r = {"odeme_sekli": x.odeme_sekli, "hesap": hesap_adi, "tutar": D(x.tutar)}
            if x.pos_valor_id:
                p = s.get(PosValorKaydi, x.pos_valor_id)
                if p:
                    r["pos"] = {"brut": p.brut_tutar, "komisyon": p.komisyon_tutari,
                                "net": p.net_tutar, "valor_tarihi": p.valor_tarihi,
                                "taksit_sayisi": p.taksit_sayisi}
            satirlar.append(r)
        kapanan = [
            {"evrak_no": k.hedef_belge_no, "tutar": D(k.tutar)}
            for k in s.scalars(select(CariKapatma).where(
                CariKapatma.cari_id == m.cari_id, CariKapatma.kaynak_belge_no == m.belge_no,
                CariKapatma.iptal.is_(False)).order_by(CariKapatma.id))
        ]
        avans = sum((
            -D(h.kalan_acik_tutar) for h in s.scalars(select(SatisHareketi).where(
                SatisHareketi.cari_id == m.cari_id, SatisHareketi.belge_no == m.belge_no,
                SatisHareketi.satis_tutari == 0))
            if D(h.kalan_acik_tutar) < 0
        ), SIFIR)
        from mobil.makbuz import yontem_adi
        from database.makbuz_kayit_bilgisi import _istanbul
        from database.models.finans import GiderFisi

        masraflar = [
            {"belge_no": g.belge_no, "tutar": D(g.tutar)}
            for g in s.scalars(select(GiderFisi).where(
                GiderFisi.aciklama == f"Banka masrafı — {m.belge_no}",
                GiderFisi.tarih == m.tarih))
            if (g.durum or "") not in ("IPTAL", "İPTAL")
        ] if tur == "odeme" else []
        return {
            "id": m.id, "tur": tur, "belge_no": m.belge_no,
            "yontem": yontem_adi(m), "masraflar": masraflar,
            "makbuz_no": m.makbuz_no or m.belge_no, "tarih": m.tarih,
            "islem_saati": m.islem_saati, "kayit_zamani": _istanbul(m.olusturma_tarihi),
            "cari_id": m.cari_id, "cari": c.unvan if c else "", "tutar": D(m.tutar),
            "para_birimi": "TRY", "durum": m.durum, "aciklama": m.aciklama,
            "satirlar": satirlar, "dagitim": kapanan, "avans": avans,
        }


def odemeler(q):
    gerekli("alis")
    if not (izin("finans") or izin("maliyet")):
        gerekli("finans")
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.cari import Cari

    bas, son = aralik(q)
    if not bas and not son:
        bas = bugun()
        son = bas + timedelta(days=30)
    liste = []
    with get_session() as s:
        sorgu = belge_kapsami(s, select(AlisFaturasi), AlisFaturasi)
        sorgu = sorgu.where(AlisFaturasi.vade_tarihi.is_not(None))
        if bas:
            sorgu = sorgu.where(AlisFaturasi.vade_tarihi >= bas)
        if son:
            sorgu = sorgu.where(AlisFaturasi.vade_tarihi <= son)
        for f in s.scalars(sorgu.order_by(AlisFaturasi.vade_tarihi, AlisFaturasi.id)):
            if (f.durum or "") in ("İPTAL", "IPTAL", "TASLAK"):
                continue
            kalan = D(f.tl_genel_toplam) - D(f.odeme_tutari)
            if kalan <= 0:
                continue
            c = s.get(Cari, f.cari_id) if f.cari_id else None
            ad = c.unvan if c else ""
            if not _eslesir(q.get("q") or "", f.fatura_no, ad):
                continue
            liste.append({"id": f.id, "tur": "alis", "belge_no": f.fatura_no, "cari": ad,
                          "tarih": f.fatura_tarihi, "vade_tarihi": f.vade_tarihi,
                          "tutar": kalan, "para_birimi": "TRY"})
    return sayfa_listesi(liste, q)


def ozet(q):
    gun = tarih(q["tarih"]) if q.get("tarih") else bugun()
    g = gun.isoformat()
    v = {"tarih": gun}
    with get_session() as s:
        if izin("satis") and izin("fiyat"):
            faturalar = list(s.scalars(_fatura_liste_ham(s, "satis", {"bas": g, "son": g, "kesin": "1"})))
            v["satis"] = {"tutar": sum((fatura_tutari(f, "satis") for f in faturalar), SIFIR),
                          "adet": len(faturalar), "para_birimi": "TRY"}
        if izin("finans"):
            v["tahsilat"] = _tahsilat_ozeti(_gunluk_tahsilat_kalemleri(s, gun))
    if izin("satis"):
        p = siparis_liste({"durum": "acik", "adet": "5"})
        v["siparis"] = {"adet": p["toplam"], "kayitlar": p["kayitlar"]}
    if izin("alis") and (izin("finans") or izin("maliyet")):
        p = odemeler({"adet": "5"})
        v["odemeler"] = {"adet": p["toplam"], "kayitlar": p["kayitlar"]}
    return v


def revizyon(engine) -> str:
    """Masaüstü ve diğer terminallerin doğrudan yazdığı değişiklikleri de yakalar."""
    from sqlalchemy import inspect, text

    tablolar = {
        "stok_kartlari": ["id", "aktif", "stok_adi"],
        "stok_lotlari": ["id", "kalan_miktar"],
        "stok_fiyatlari": ["id", "tutar"],
        "stok_birimleri": ["id", "carpan", "satis_1"],
        "cari_kartlar": ["id", "aktif", "unvan"],
        "cari_islemleri": ["id", "borc", "alacak", "cari_id"],
        "cari_satis_hareketleri": ["id", "kalan_acik_tutar", "cari_id"],
        "satis_faturalari": ["id", "durum", "tl_genel_toplam", "tahsilat_tutari", "row_version"],
        "alis_faturalari": ["id", "durum", "tl_genel_toplam", "odeme_tutari", "row_version"],
        "satis_siparisleri": ["id", "durum", "genel_toplam", "updated_at"],
        "satis_siparisi_satirlari": ["id", "miktar", "irsaliyelenen_miktar", "faturalanan_miktar"],
        "alis_siparisleri": ["id", "durum", "cari_id", "teslim_depo"],
        "alis_siparisi_satirlari": ["id", "miktar", "irsaliyelenen_miktar", "faturalanan_miktar", "birim_alis_fiyati"],
        "satis_irsaliyeleri": ["id", "durum"],
        "satis_irsaliyesi_satirlari": ["id", "miktar", "faturalanan_miktar"],
        "alis_irsaliyeleri": ["id", "durum"],
        "alis_irsaliyesi_satirlari": ["id", "miktar", "faturalanan_miktar"],
        "finans_hareketleri": ["id", "tutar", "hesap_id"],
        "kk_cekimleri": ["id", "durum", "tutar"],
        "cari_virman_makbuzlari": ["id", "durum", "tutar"],
        "kasa_makbuzlari": ["id", "durum", "tutar", "updated_at"],
        "pos_valor_kayitlari": ["id", "durum", "net_tutar"],
        "servis_kabulleri": ["id", "surum", "durum"],
        "servis_ekleri": ["id"],
    }
    sonuc = {}
    with engine.connect() as c:
        if engine.dialect.name == "postgresql":
            # PostgreSQL satır sürümü, güncellemeleri de yansıtır.
            mevcut = set(inspect(c).get_table_names())
            for t in tablolar:
                if t in mevcut:
                    r = c.execute(text(
                        f'SELECT count(*), coalesce(sum(xmin::text::bigint),0) FROM "{t}"'
                    )).one()
                    sonuc[t] = [str(x) for x in r]
        else:
            insp = inspect(c)
            for t, kolonlar in tablolar.items():
                if not insp.has_table(t):
                    continue
                var = {x["name"] for x in insp.get_columns(t)}
                ks = [k for k in kolonlar if k in var]
                rows = c.execute(text(f'SELECT {", ".join(ks)} FROM "{t}" ORDER BY id')).all()
                sonuc[t] = ozet_hash([[str(x) for x in r] for r in rows])
    return ozet_hash(sonuc)[:24]
