"""Altı mobil kayıt türünün ortak API yönlendirmesi ve okuma ayrıntıları."""
from __future__ import annotations

import re
from decimal import Decimal

from sqlalchemy import select

from database.database import get_session
from mobil import islem, makbuz, okuma, ticari, yazma
from mobil.ortak import (
    D, Hata, alanlar, gerekli, hesap_izinli, izin, kimlik, metin, pb,
    sayfa_listesi, sayfa_sorgu,
)

SIFIR = Decimal("0")
TURLER = ("siparis", "satis_fatura", "alis_fatura", "alis_siparis", "tahsilat", "odeme")
ISLEMLER = {
    "siparis": "siparis", "siparis_duzenle": "siparis", "siparis_onay": "siparis",
    "satis_fatura": "satis_fatura", "satis_fatura_duzenle": "satis_fatura",
    "satis_fatura_onay": "satis_fatura",
    "alis_fatura": "alis_fatura", "alis_fatura_duzenle": "alis_fatura", "alis_fatura_onay": "alis_fatura",
    "alis_siparis": "alis_siparis", "alis_siparis_duzenle": "alis_siparis",
    "alis_siparis_onay": "alis_siparis",
    "tahsilat": "tahsilat", "odeme": "odeme",
    "avans_mahsup": None, "cari_yeni": None,
}


def etkin(app) -> list[str]:
    if not app.yazma:
        return []
    secilen = app.ayar.get("yazma_turleri")
    if secilen is None:
        return list(TURLER)
    return [t for t in TURLER if t in secilen]


def kullanici_islemleri(app) -> dict:
    acik = set(etkin(app))
    sonuc = {
        t: t in acik and all(izin(y) for y in ticari.YAZMA[t])
        for t in TURLER
    }
    sonuc["cari_yeni"] = bool(acik) and izin("cari_yaz") and izin("cari")
    return sonuc


def yazma_kontrol(app, tur):
    if not app.yazma:
        raise Hata(403, "salt_okunur", "Bu bağlantı salt okunur; mobil kayıt kapalı.")
    acik = etkin(app)
    if tur is None:
        if not acik:
            raise Hata(403, "salt_okunur", "Bu bağlantıda mobil kayıt kapalı.")
    elif tur not in acik:
        raise Hata(403, "tur_kapali", "Bu işlem türü sunucuda kayıt için açık değil.")
    if (app.durum_dir / "bakim").exists() or (app.durum_dir / "durdur").exists():
        raise Hata(503, "bakim", "Servis bakımda. Taslağınız korunuyor.")


def islem_yetkisi(tur, v=None):
    if tur == "cari_yeni":
        gerekli("cari_yaz", "cari")
        return
    if tur == "avans_mahsup":
        if isinstance(v, dict) and v.get("tur") in ("tahsilat", "odeme"):
            gerekli(v["tur"], "cari")
        elif not ((izin("tahsilat") or izin("odeme")) and izin("cari")):
            raise Hata(403, "yetkisiz", "Bu işlem için yetkiniz yok.")
        return
    temel = ISLEMLER[tur]
    ticari.yetki(temel)


def _odeme_bilgileri(s, faturalar, tur):
    """Sayfadaki faturaların gerçek cari açık kalemlerini tek sorguda okur."""
    from database.models.cari import SatisHareketi

    sonuc = {}
    if not faturalar:
        return sonuc
    nolar = [f.fatura_no for f in faturalar]
    cariler = {f.cari_id for f in faturalar if f.cari_id}
    hareketler = {}
    for h in s.scalars(select(SatisHareketi).where(
        SatisHareketi.belge_no.in_(nolar), SatisHareketi.cari_id.in_(cariler),
        SatisHareketi.satis_tutari != 0,
    )):
        tutar = D(h.satis_tutari)
        if (tur == "satis" and tutar > 0) or (tur == "alis" and tutar < 0):
            hareketler.setdefault((h.cari_id, h.belge_no), []).append(h)
    for f in faturalar:
        hs = hareketler.get((f.cari_id, f.fatura_no), [])
        if (f.durum or "") in ("İPTAL", "IPTAL"):
            sonuc[f.id] = {"odeme_durumu": "iptal"}
        elif not hs:
            sonuc[f.id] = {"odeme_durumu": "onay_bekliyor" if not f.onaylandi else "hareket_yok"}
        else:
            ilk = sum((abs(D(h.satis_tutari)) for h in hs), SIFIR)
            acik = sum((abs(D(h.kalan_acik_tutar)) for h in hs), SIFIR)
            sonuc[f.id] = {
                "odenen": max(SIFIR, ilk - acik), "acik_tutar": acik,
                "odeme_durumu": "kapali" if acik == 0 else ("kismi" if acik < ilk else "acik"),
                "fatura_kalemleri": [int(h.id) for h in hs if D(h.kalan_acik_tutar) != 0],
            }
    return sonuc


def _kaynak_ozeti(k) -> dict:
    return {"kullanici": k["kullanici"], "kaynak": k["kaynak"], "cihaz": k["cihaz"]}


def _fatura_ozetleri(s, faturalar, tur):
    from database import kayit_kaynagi

    odeme = _odeme_bilgileri(s, faturalar, tur)
    kaynaklar = kayit_kaynagi.toplu(s, kayit_kaynagi.SATIS, faturalar) if tur == "satis" else {}
    sonuc = []
    for f in faturalar:
        v = okuma._fatura_ozet(s, f, tur)
        if f.id in kaynaklar:
            v["kayit_kaynagi"] = _kaynak_ozeti(kaynaklar[f.id])
        if "tutar" in v:
            o = dict(odeme.get(f.id, {}))
            o.pop("fatura_kalemleri", None)
            v.update(o)
        sonuc.append(v)
    return sonuc


def fatura_liste(tur, q):
    with get_session() as s:
        sorgu = okuma._fatura_liste_ham(s, tur, q)
        m = okuma._fatura_model(tur)
        if q.get("belge_no"):
            aranan = q["belge_no"]
            kolon = [m.id, m.fatura_no]
            if tur == "alis":
                kolon.append(m.tedarikci_fatura_no)
            ids = [r[0] for r in s.execute(sorgu.with_only_columns(*kolon)) if okuma._eslesir(aranan, *r[1:])]
            sorgu = sorgu.where(m.id.in_(ids)) if ids else sorgu.where(m.id < 0)
        if tur == "satis" and q.get("kaynak"):
            from database import kayit_kaynagi

            aranan = q["kaynak"]
            adaylar = s.execute(sorgu.with_only_columns(
                m.id, m.olusturma_tarihi, m.created_by_user_id, m.created_by_username,
                m.created_by_full_name)).all()
            ids = [i for i, k in kayit_kaynagi.toplu(s, kayit_kaynagi.SATIS, adaylar).items()
                   if okuma._eslesir(aranan, k["kullanici"], k["kaynak"], k["cihaz"])]
            sorgu = sorgu.where(m.id.in_(ids)) if ids else sorgu.where(m.id < 0)
        durum = q.get("durum") or ""
        if durum == "onay_bekliyor":
            sorgu = sorgu.where(m.onaylandi.is_not(True), m.durum.notin_(["İPTAL", "IPTAL"]))
        elif durum == "iptal":
            sorgu = sorgu.where(m.durum.in_(["İPTAL", "IPTAL"]))
        elif durum in ("acik", "kapali"):
            from database.models.cari import SatisHareketi

            acik = select(SatisHareketi.id).where(
                SatisHareketi.cari_id == m.cari_id, SatisHareketi.belge_no == m.fatura_no,
                SatisHareketi.satis_tutari > 0 if tur == "satis" else SatisHareketi.satis_tutari < 0,
                SatisHareketi.kalan_acik_tutar != 0,
            ).exists()
            sorgu = sorgu.where(m.durum.notin_(["İPTAL", "IPTAL"]))
            if durum == "acik":
                sorgu = sorgu.where(acik)
            else:
                var = select(SatisHareketi.id).where(
                    SatisHareketi.cari_id == m.cari_id, SatisHareketi.belge_no == m.fatura_no,
                    SatisHareketi.satis_tutari != 0).exists()
                sorgu = sorgu.where(var, ~acik)
        elif durum:
            sorgu = sorgu.where(m.durum == durum)
        sayfa = sayfa_sorgu(s, sorgu, q, lambda f: f)
        sayfa["kayitlar"] = _fatura_ozetleri(s, sayfa["kayitlar"], tur)
        return sayfa


def fatura_detay(tur, fid, q=None):
    from database.models.cari import CariKapatma
    from database.models.finans import KasaMakbuzu

    v = okuma.fatura_detay(tur, fid, q)
    tam = "satis_fatura" if tur == "satis" else "alis_fatura"
    with get_session() as s:
        f = s.get(okuma._fatura_model(tur), fid)
        okuma.belge_kontrol(s, f)
        v.update(
            sube_id=f.sube_id, depo_id=ticari._depo_id(s, f.depo),
            islem_saati=f.islem_saati, kayit_zamani=f.olusturma_tarihi,
            surum=ticari.belge_surumu(f), duzenlenebilir=ticari.duzenlenebilir(tam, f),
            e_belge={"durum": "gonderilmedi",
                     "aciklama": "Mobil kayıt resmî e-Fatura/e-Arşiv gönderimi yapmaz. Resmî gönderim mevcut masaüstü sürecinden izlenir."},
        )
        v["duzeltme"] = ticari.duzeltme_mi(tam, f)
        if tur == "alis":
            v["tedarikci_fatura_no"] = f.tedarikci_fatura_no or ""
        if tur == "satis":
            from database import kayit_kaynagi

            v["teslimat_adresi"] = f.adres_metni or ""
            k = kayit_kaynagi.oku(s, kayit_kaynagi.SATIS, f)
            v["tahsilat_tercihi"] = k.pop("tahsilat_tercihi")
            k.pop("kullanici_id")
            v["kayit_kaynagi"] = k
        kaynaklar = []
        if f.siparis_id and f.siparis is not None:
            kt = "siparis" if tur == "satis" else "alis_siparis"
            try:
                gerekli(ticari.KAYNAKLAR[kt][1])
                okuma.belge_kontrol(s, f.siparis)
                kaynaklar.append({"tur": kt, "id": f.siparis_id, "belge_no": f.siparis.siparis_no})
            except Hata:
                pass
        if f.irsaliye_id and f.irsaliye is not None:
            kt = "satis_irsaliye" if tur == "satis" else "alis_irsaliye"
            try:
                gerekli(ticari.KAYNAKLAR[kt][1])
                okuma.belge_kontrol(s, f.irsaliye)
                kaynaklar.append({"tur": kt, "id": f.irsaliye_id, "belge_no": f.irsaliye.irsaliye_no})
            except Hata:
                pass
        v["kaynaklar"] = kaynaklar
        if v["duzeltme"]:
            pass  # Kaynak bağları satır kimliğiyle sunucuda korunur.
        elif f.irsaliye_id:
            v["kaynak_kimlik"] = {"tur": "satis_irsaliye" if tur == "satis" else "alis_irsaliye", "id": f.irsaliye_id}
        elif f.siparis_id:
            v["kaynak_kimlik"] = {"tur": "siparis" if tur == "satis" else "alis_siparis", "id": f.siparis_id}
        satirlar = {x.id: x for x in f.satirlar}
        for r in v["satirlar"]:
            x = satirlar[r["id"]]
            st = ticari._stok(s, x.urun_kodu) if not x.hizmet_id else None
            r.update(stok_id=st.id if st else None, hizmet_id=x.hizmet_id, aciklama=x.aciklama,
                     siparis_satiri_id=x.siparis_satiri_id, irsaliye_satiri_id=x.irsaliye_satiri_id)
            if "birim_fiyat" in r and pb(f.para_birimi) != "TRY":
                r["birim_fiyat_tl"] = r["birim_fiyat"]
                r["birim_fiyat_doviz"] = D(x.birim_fiyat_doviz)
        if "tutar" in v:
            o = _odeme_bilgileri(s, [f], tur).get(f.id, {})
            kalemler = o.pop("fatura_kalemleri", [])
            v.update(o)
            v["acik_kalemler"] = kalemler if (
                (tur == "satis" and izin("tahsilat")) or (tur == "alis" and izin("odeme"))) else []
            bagli = []
            if f.cari_id:
                for k in s.scalars(select(CariKapatma).where(
                    CariKapatma.cari_id == f.cari_id, CariKapatma.hedef_belge_no == f.fatura_no,
                    CariKapatma.iptal.is_(False)).order_by(CariKapatma.id)):
                    d = {"belge_no": k.kaynak_belge_no, "tutar": D(k.tutar), "tarih": k.tarih}
                    m = s.scalar(select(KasaMakbuzu).where(
                        KasaMakbuzu.belge_no == k.kaynak_belge_no, KasaMakbuzu.cari_id == f.cari_id))
                    if m is not None and m.makbuz_turu in ("TAHSILAT", "ODEME"):
                        mt = "odeme" if m.makbuz_turu == "ODEME" else "tahsilat"
                        try:
                            okuma.tahsilat_detay(m.id, tur=mt)
                            d.update(tur=mt, id=m.id, makbuz_no=m.makbuz_no or m.belge_no)
                        except Hata:
                            pass
                    bagli.append(d)
            v["kapamalar"] = bagli
            if tur == "satis":
                from database import fatura_makbuz_listesi

                liste = fatura_makbuz_listesi.oku(s, f)
                gorunen = []
                for x in liste["makbuzlar"]:
                    try:
                        okuma.tahsilat_detay(x["makbuz_id"])
                    except Hata:
                        continue
                    gorunen.append(x)
                v["tahsilat_makbuzlari"] = gorunen
                v["gizli_makbuz_sayisi"] = len(liste["makbuzlar"]) - len(gorunen)
                v["avans_mahsubu"] = liste["avans_mahsubu"]
                v["diger_kapamalar"] = liste["diger_kapamalar"]
                v["tahsilata_uygun"] = bool(v["acik_kalemler"]) and bool(f.onaylandi) and pb(f.para_birimi) == "TRY"
        return v


def makbuz_detay(mid, q=None, tur="tahsilat"):
    from database import kayit_kaynagi
    from database.finans_service import FinansService
    from database.models.finans import KasaMakbuzu

    v = okuma.tahsilat_detay(mid, q, tur=tur)
    with get_session() as s:
        m = s.get(KasaMakbuzu, mid)
        k = kayit_kaynagi.oku(s, kayit_kaynagi.MAKBUZ, m)
        k.pop("kullanici_id")
        k.pop("tahsilat_tercihi")
        v["kayit_kaynagi"] = k
        bag = FinansService._fatura_bagi(s, mid) if tur == "tahsilat" else None
        if bag is not None and izin("satis"):
            f = s.get(okuma._fatura_model("satis"), int(bag.fatura_id))
            try:
                okuma.belge_kontrol(s, f)
                v["kaynak_fatura"] = {"id": int(f.id), "belge_no": f.fatura_no,
                                      "pay": D(bag.fatura_kapanan)}
            except Hata:
                pass
    return v


def kaynak_semasi(eng) -> None:
    """Kayıt kaynağı tablosu yoksa yazmadan önce ekler; mevcut kayıtlara dokunmaz."""
    from database import kayit_kaynagi

    from database.finans_service import FinansService

    if eng in kayit_kaynagi._hazir_motorlar and FinansService._bag_hazir_motor is eng:
        return
    if not islem.nesil(eng):
        return
    try:
        if eng not in kayit_kaynagi._hazir_motorlar:
            kayit_kaynagi.schema_hazirla(eng)
        FinansService.fatura_makbuz_bag_tablosu_hazirla()
    except Exception:
        import logging

        logging.getLogger("mobil").error("Kayıt kaynağı tablosu hazırlanamadı.")
        raise Hata(503, "sema_yok", "Kayıt kaynağı tablosu hazır değil. Masaüstü programını güncel sürümle açın.")


def cari_olustur(v, ctx):
    from database.cari_service import CariService
    from database.models.cari import Cari

    gerekli("cari_yaz", "cari")
    alanlar(v, {"unvan", "cari_turu", "telefon", "email", "adres", "il", "ilce",
                "vergi_dairesi", "vergi_numarasi", "benzer_onay"})
    veri = {}
    for a, sinir in (("unvan", 200), ("telefon", 50), ("email", 120), ("adres", 1000),
                     ("il", 80), ("ilce", 80), ("vergi_dairesi", 100), ("vergi_numarasi", 20)):
        t = metin(v.get(a), a, sinir)
        if t:
            veri[a] = t
    if not veri.get("unvan"):
        raise Hata(422, "gecersiz", "Cari unvanını girin.")
    tur = v.get("cari_turu") or "Müşteri"
    if tur not in ("Müşteri", "Tedarikçi", "Müşteri/Tedarikçi"):
        raise Hata(422, "gecersiz", "Cari türü geçersiz.")
    veri["cari_turu"] = tur
    vergi = veri.get("vergi_numarasi")
    if vergi:
        if not re.fullmatch(r"\d{10,11}", vergi):
            raise Hata(422, "gecersiz", "Vergi numarası 10 veya 11 haneli olmalıdır.")
        with get_session() as s:
            ayni = s.scalar(select(Cari).where(Cari.vergi_numarasi == vergi, Cari.is_deleted.is_not(True)))
            if ayni is not None:
                raise Hata(409, "mukerrer", f"Bu vergi numarası {ayni.unvan} kartında kayıtlı.")
    kesin, adaylar = CariService.benzer_ad_adaylari(veri["unvan"])
    if kesin:
        raise Hata(409, "mukerrer", "Aynı unvanla kayıtlı cari var. Mevcut kartı seçin.", {"adaylar": adaylar})
    if adaylar and v.get("benzer_onay") is not True:
        raise Hata(409, "benzer_cari", "Benzer cari kartları var. Mevcut kartları kontrol edin.", {"adaylar": adaylar})
    c = CariService.ekle(veri)
    return {"id": int(c.id), "tur": "cari", "belge_no": c.cari_kodu, "unvan": c.unvan}


def siparis_onayla(v, ctx):
    from database.models.satis_siparisi import SatisSiparisi
    from database.satis_siparisi_service import SatisSiparisiService

    alanlar(v, {"belge_id", "surum"})
    ticari.yetki("siparis")
    sid = kimlik(v.get("belge_id"), "Sipariş")
    with get_session() as s:
        sp = s.scalar(select(SatisSiparisi).where(SatisSiparisi.id == sid).with_for_update())
        okuma.belge_kontrol(s, sp)
        if v.get("surum") != okuma.siparis_surumu(sp):
            raise Hata(409, "surum_cakismasi", "Sipariş değişti; güncel siparişi açın.")
        gun = sp.siparis_tarihi
    yazma.donem_kontrol(gun)
    SatisSiparisiService.onayla(sid)
    with get_session() as s:
        sp = s.get(SatisSiparisi, sid)
        return {"id": sid, "tur": "siparis", "belge_no": sp.siparis_no, "tutar": D(sp.genel_toplam),
                "para_birimi": pb(sp.para_birimi), "belge_durumu": sp.durum,
                "surum": okuma.siparis_surumu(sp)}


def siparis_uygula(h, ctx):
    from database.models.satis_siparisi import SatisSiparisi
    from database.satis_siparisi_service import SatisSiparisiService

    if h["sid"]:
        with get_session() as s:
            sp = s.scalar(select(SatisSiparisi).where(SatisSiparisi.id == h["sid"]).with_for_update())
            okuma.belge_kontrol(s, sp)
            if okuma.siparis_surumu(sp) != h["surum"]:
                raise Hata(409, "surum_cakismasi", "Sipariş başka bir kullanıcı tarafından değiştirildi.")
            if any(D(x.irsaliyelenen_miktar) > 0 or D(x.faturalanan_miktar) > 0 for x in sp.satirlar):
                raise Hata(409, "teslim_edilmis", "Teslim veya fatura bağlantısı olan sipariş mobilden düzenlenemez.")
    sp = SatisSiparisiService.kaydet(dict(h["veriler"]), [dict(x) for x in h["satirlar"]], None, h["sid"])
    with get_session() as s:
        sp = s.get(SatisSiparisi, int(sp.id))
        return {"id": int(sp.id), "tur": "siparis", "belge_no": sp.siparis_no,
                "tutar": D(sp.genel_toplam), "para_birimi": pb(sp.para_birimi),
                "belge_durumu": sp.durum, "surum": okuma.siparis_surumu(sp)}


def _siparis_hazirla(v, ctx):
    h = yazma.siparis_hazirla(v, ctx)
    h["surum"] = v.get("surum")
    return h


def calistir(app, tur, body, o, u, f, eng):
    alanlar(body, {"anahtar", "veri", "nesil", "onceki_anahtar"})
    veri = body.get("veri")
    islem_yetkisi(tur, veri)
    temel = ISLEMLER[tur]
    if tur == "avans_mahsup" and isinstance(veri, dict):
        temel = veri.get("tur")
    yazma_kontrol(app, temel)
    if isinstance(veri, dict):
        if tur in ("siparis", "satis_fatura", "alis_fatura", "alis_siparis"):
            if veri.get("belge_id") or (tur == "siparis" and veri.get("siparis_id")):
                raise Hata(400, "gecersiz", "Yeni belge mevcut belge kimliği içeremez.")
        if tur.endswith("_duzenle"):
            if not veri.get("siparis_id" if tur == "siparis_duzenle" else "belge_id"):
                raise Hata(400, "gecersiz", "Düzenlenecek belge belirtilmedi.")
    if tur == "alis_fatura" and isinstance(veri, dict) and veri.get("odemeler"):
        yazma_kontrol(app, "odeme")
    tercih = None
    if tur == "satis_fatura" and isinstance(veri, dict) and isinstance(veri.get("tahsilat_tercihi"), str):
        tercih = veri["tahsilat_tercihi"]
    if tur in ("siparis", "siparis_duzenle"):
        hazirla, uygula = _siparis_hazirla, siparis_uygula
    elif tur == "siparis_onay":
        hazirla, uygula = (lambda v, c: v), siparis_onayla
    elif tur in ("tahsilat", "odeme"):
        hazirla, uygula = (lambda v, c: makbuz.hazirla(tur, v, c)), makbuz.uygula
    elif tur == "avans_mahsup":
        hazirla, uygula = (lambda v, c: v), makbuz.avans_mahsup
    elif tur == "cari_yeni":
        hazirla, uygula = (lambda v, c: v), cari_olustur
    elif tur.endswith("_onay"):
        hazirla = lambda v, c: v
        uygula = lambda v, c: ticari.onayla(temel, v, c)
    else:
        hazirla = lambda v, c: ticari.hazirla(temel, v, c)
        uygula = ticari.uygula
    if tercih == "sonra_tahsilat":
        asil = hazirla

        def hazirla(v, c):
            h = asil(v, c)
            yazma_kontrol(app, "tahsilat")
            return h
    kaynak_semasi(eng)
    with app.kaynak_baglami(o, f, tercih):
        sonuc = islem.calistir(eng, kullanici=u["id"], firma=f["id"], cihaz=o["cihaz_id"],
                               tur=tur, istek=body, hazirla=hazirla, uygula=uygula, birlesik=True)
    app.revizyonlar.pop(("rev", f["id"]), None)
    app.denetle(o, f["id"], tur, sonuc.get("durum"))
    return sonuc


YOK = object()


def rota(app, method, yol, q, body, o, u, f, eng):
    if method == "GET":
        if yol == "alti/fiyat":
            return ticari.urun_fiyati(q)
        if yol == "alti/hizmetler":
            return ticari.hizmetler(q)
        if yol == "alti/kur":
            if not (izin("fiyat") or izin("alis_fiyat")):
                raise Hata(403, "yetkisiz", "Bu işlem için yetkiniz yok.")
            from mobil.ortak import tarih
            return ticari.kur_al(pb(q.get("para_birimi")), tarih(q["tarih"]) if q.get("tarih") else okuma.bugun())
        if yol == "alti/cari":
            from database.cari_service import CariService
            from database.models.cari import Cari

            gerekli("cari")
            with get_session() as s:
                liste = []
                for c in s.scalars(select(Cari).where(
                    Cari.is_deleted.is_not(True), Cari.aktif.is_(True)).order_by(Cari.unvan, Cari.id)):
                    if not CariService.evrak_cari_mi(c.cari_turu):
                        continue
                    n = okuma.norm(c.cari_turu)
                    yon = q.get("yon")
                    if yon == "satis" and "tedarik" in n and "musteri" not in n:
                        continue
                    if yon == "alis" and n == "musteri":
                        continue
                    if okuma._eslesir(q.get("q") or "", c.unvan, c.cari_kodu, c.telefon, c.vergi_numarasi):
                        liste.append({"id": c.id, "unvan": c.unvan, "cari_kodu": c.cari_kodu,
                                      "cari_turu": c.cari_turu, "aktif": True})
                return sayfa_listesi(liste, q)
        if yol == "alis-siparis":
            return ticari.alis_siparis_liste(q)
        m = re.fullmatch(r"alis-siparis/(\d+)", yol)
        if m:
            return ticari.alis_siparis_detay(int(m[1]), q)
        m = re.fullmatch(r"kaynak/(siparis|satis_irsaliye|alis_siparis|alis_irsaliye)(?:/(\d+))?", yol)
        if m:
            return ticari.kaynak_detay(m[1], int(m[2])) if m[2] else ticari.kaynak_liste(m[1], q)
        m = re.fullmatch(r"makbuz/(tahsilat|odeme)", yol)
        if m:
            return makbuz.liste(m[1], q)
        m = re.fullmatch(r"makbuz/(tahsilat|odeme)/hesaplar", yol)
        if m:
            return makbuz.hesaplar(m[1])
        m = re.fullmatch(r"makbuz/(tahsilat|odeme)/cari/(\d+)", yol)
        if m:
            return makbuz.acik_kalemler(m[1], int(m[2]))
        m = re.fullmatch(r"makbuz/(tahsilat|odeme)/(\d+)", yol)
        if m:
            return makbuz_detay(int(m[2]), q, tur=m[1])
        m = re.fullmatch(r"fatura/(satis|alis)", yol)
        if m:
            return fatura_liste(m[1], q)
        m = re.fullmatch(r"fatura/(satis|alis)/(\d+)", yol)
        if m:
            return fatura_detay(m[1], int(m[2]), q)
        m = re.fullmatch(r"islem/([a-z_]+)/([A-Za-z0-9_-]{16,80})", yol)
        if m and m[1] in ISLEMLER:
            tur = m[1]
            islem_yetkisi(tur)
            if not islem.nesil(eng):
                return islem.gorunum(None)
            return islem.gorunum(islem.bul(eng, u["id"], f["id"], tur, m[2]))
    if method == "POST":
        m = re.fullmatch(r"alti/(siparis|satis_fatura|alis_fatura|alis_siparis|tahsilat|odeme)/onizleme", yol)
        if m:
            tur = m[1]
            ticari.yetki(tur)
            if tur == "siparis":
                return yazma.siparis_hazirla(body, onizleme=True)
            if tur in ("tahsilat", "odeme"):
                return makbuz.hazirla(tur, body, onizleme=True)
            if tur == "satis_fatura" and isinstance(body, dict) and body.get("tahsilat_tercihi") == "sonra_tahsilat":
                yazma_kontrol(app, "tahsilat")
            return ticari.hazirla(tur, body, onizleme=True)
        m = re.fullmatch(r"islem/([a-z_]+)", yol)
        if m and m[1] in ISLEMLER:
            tur = m[1]
            veri = body.get("veri") if isinstance(body, dict) else None
            # Önceki sürümde gönderilmiş bekleyen işlemler kendi sözleşmesiyle tamamlanır.
            if tur in ("siparis", "siparis_duzenle"):
                if not isinstance(veri, dict) or "kayit" not in veri:
                    return YOK
            if tur == "tahsilat":
                if not isinstance(veri, dict) or "odemeler" not in veri:
                    return YOK
            return calistir(app, tur, body, o, u, f, eng)
    return YOK
