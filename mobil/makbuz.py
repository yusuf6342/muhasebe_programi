"""Tahsilat ve ödeme makbuzları: karma yöntem, yönüne uygun açık evrak ve avans."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select

from database.database import get_session
from mobil import okuma, yazma
from mobil.ortak import (
    D, Hata, alanlar, bugun, gerekli, hesap_izinli, izin, kapsam, kimlik,
    metin, norm, pb, sayfa_listesi, sayi, tarih, tarih_filtre,
)

SIFIR = Decimal("0")
YONTEM = {
    "tahsilat": {"nakit": "NAKİT / KASA", "havale": "GELEN HAVALE", "pos": "KREDİ KARTIYLA TAHSİLAT"},
    "odeme": {"nakit": "NAKİT / KASA", "havale": "GÖNDERİLEN HAVALE",
              "kart": "KREDİ KARTIYLA ÖDEME — FİRMA KARTI"},
}
ALANLAR = {
    "cari_id", "tarih", "islem_saati", "saat_kaynagi", "tutar", "para_birimi",
    "yontem", "hesap_id", "aciklama", "referans", "dagitim", "beklenen",
    "taksit_sayisi", "kart_tipi", "fatura_id", "sube_id", "pos_onay",
    "odemeler", "avans", "masraf", "fatura_surum", "fatura_para_birimi", "fazla_avans",
}


def tedarikci_yonu(c) -> bool:
    t = (c.cari_turu or "").strip()
    return t == "Tedarikçi" or ("müşteri" in t.casefold() and "tedarikçi" in t.casefold()) or norm(t) in (
        "musteri/tedarikci", "musteri ve tedarikci", "tedarikci/musteri")


def ortak(s, c) -> bool:
    if okuma.ortak_cari(s, c):
        return True
    u = norm(c.unvan)
    return "pesin alis" in u or "pesin perakende" in u


def _kart_hesabi(s, kk):
    from database.models.finans import FinansHesabi

    h = s.get(FinansHesabi, int(kk.bagli_hesap_id)) if kk.bagli_hesap_id else None
    if h is None or (h.alt_hesap_turu or "").upper() != "KREDI_KARTI":
        h = s.scalar(select(FinansHesabi).where(
            FinansHesabi.banka_karti_id == kk.banka_karti_id,
            FinansHesabi.alt_hesap_turu == "KREDI_KARTI",
            FinansHesabi.aktif.is_(True)))
    return h


def hesaplar(tur):
    from database.finans_service import FinansService
    from database.models.finans import FinansHesabi, KrediKartiTanimi
    from database.models.hizmet import HizmetKarti

    if tur not in YONTEM:
        raise Hata(404, "bulunamadi", "Makbuz türü bulunamadı.")
    gerekli(tur)
    with get_session() as s:
        liste = []
        for h in s.scalars(select(FinansHesabi).where(FinansHesabi.aktif.is_(True)).order_by(FinansHesabi.hesap_adi)):
            t = okuma._hesap_turu(h)
            if t in ("nakit", "havale", "pos") and t in YONTEM[tur] and hesap_izinli(h.id):
                if pb(FinansService.hesap_pb(h)) == "TRY":
                    liste.append({"id": h.id, "ad": h.hesap_adi, "tur": t, "para_birimi": "TRY"})
        if tur == "odeme":
            for kk in s.scalars(select(KrediKartiTanimi).where(KrediKartiTanimi.aktif.is_(True)).order_by(KrediKartiTanimi.id)):
                h = _kart_hesabi(s, kk)
                if h is not None and h.aktif and hesap_izinli(h.id) and pb(FinansService.hesap_pb(h)) == "TRY":
                    liste.append({"id": kk.id, "ad": kk.kart_adi, "tur": "kart", "para_birimi": "TRY"})
        giderler = []
        if tur == "odeme":
            giderler = [
                {"id": h.id, "ad": h.hizmet_adi}
                for h in s.scalars(select(HizmetKarti).where(
                    HizmetKarti.aktif.is_(True), HizmetKarti.hizmet_turu == "GIDER").order_by(HizmetKarti.hizmet_adi))
            ]
        return {"hesaplar": liste, "giderler": giderler}


def parcalari_dogrula(s, tur, parcalar):
    from database.finans_service import FinansService, POS_KART_TIPLERI, POS_MAX_TAKSIT
    from database.models.finans import FinansHesabi, KrediKartiTanimi

    gerekli(tur)
    if not isinstance(parcalar, list) or not parcalar or len(parcalar) > 20:
        raise Hata(422, "odeme", "En az bir, en fazla 20 ödeme satırı girin.")
    sonuc = []
    for i, p in enumerate(parcalar, 1):
        alanlar(p, {"yontem", "hesap_id", "tutar", "taksit_sayisi", "kart_tipi", "aciklama"})
        y = p.get("yontem")
        if y not in YONTEM[tur]:
            raise Hata(422, "odeme", f"Satır {i}: ödeme yöntemi bu işlem için geçersiz.")
        hid = kimlik(p.get("hesap_id"), "Hesap")
        tutar = sayi(p.get("tutar"), "Tutar", minimum=Decimal("0.01"), olcek=2)
        satir = {"odeme_sekli": YONTEM[tur][y], "tutar": tutar}
        if p.get("aciklama"):
            satir["aciklama"] = metin(p["aciklama"], "Satır açıklaması", 300)
        if y == "kart":
            kk = s.get(KrediKartiTanimi, hid)
            if kk is None or not kk.aktif:
                raise Hata(404, "bulunamadi", "Firma kredi kartı bulunamadı.")
            h = _kart_hesabi(s, kk)
            if h is None or not h.aktif or not hesap_izinli(h.id):
                raise Hata(404, "bulunamadi", "Firma kredi kartı hesabı bulunamadı.")
            satir["kredi_karti_id"] = kk.id
        else:
            h = s.get(FinansHesabi, hid)
            if h is None or not h.aktif or not hesap_izinli(hid):
                raise Hata(404, "bulunamadi", "Finans hesabı bulunamadı.")
            if okuma._hesap_turu(h) != y:
                raise Hata(422, "hesap", "Seçilen hesap ödeme yöntemiyle uyumlu değil.")
            satir["finans_hesap_id"] = h.id
        if pb(FinansService.hesap_pb(h)) != "TRY":
            raise Hata(422, "para_birimi", "Hesabın para birimi TRY değil.")
        taksit = p.get("taksit_sayisi", 1)
        if isinstance(taksit, bool) or not isinstance(taksit, int) or taksit < 1:
            raise Hata(422, "taksit", "Taksit sayısı geçersiz.")
        if y == "pos":
            kart_tipi = p.get("kart_tipi") or "KREDI_KARTI"
            if kart_tipi not in {a for a, _ in POS_KART_TIPLERI}:
                raise Hata(422, "kart", "Kart tipi geçersiz.")
            if kart_tipi == "BANKA_KARTI":
                taksit = 1
            if taksit > POS_MAX_TAKSIT:
                raise Hata(422, "taksit", "Taksit sayısı geçersiz.")
            satir.update(kart_tipi=kart_tipi, taksit_sayisi=taksit)
        elif y == "kart":
            if taksit > POS_MAX_TAKSIT:
                raise Hata(422, "taksit", "Taksit sayısı geçersiz.")
            satir["taksit_sayisi"] = taksit
        elif taksit != 1:
            raise Hata(422, "taksit", "Taksit yalnız kart işleminde kullanılabilir.")
        sonuc.append(satir)
    return {"satirlar": sonuc}


def _kapsamda(s, cid, no, tur):
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.satis_faturasi import SatisFaturasi

    m = AlisFaturasi if tur == "odeme" else SatisFaturasi
    f = s.scalar(select(m).where(m.fatura_no == no, m.cari_id == cid))
    if f is None:
        return False
    try:
        okuma.belge_kontrol(s, f)
        return True
    except Hata:
        return False


def kalemler(s, c, tur):
    from database.acik_kalem_service import AcikKalemService

    tum = []
    if tur == "tahsilat":
        for x in AcikKalemService.secim_listesi(s, c.id, para_birimi="TRY"):
            tum.append({a: x.get(a) for a in (
                "hareket_id", "tarih", "tur", "evrak_no", "ilk_tutar", "kapanan", "kalan", "vade", "para_birimi")})
    elif tedarikci_yonu(c):
        for h in AcikKalemService.acik_kalemler(s, c.id, yon="BORC", para_birimi="TRY"):
            if D(h.satis_tutari) < 0 and D(h.kalan_acik_tutar) < 0:
                ilk, kalan = -D(h.satis_tutari), -D(h.kalan_acik_tutar)
                esas, _ = AcikKalemService._esas_vade(s, h)
                tum.append({
                    "hareket_id": int(h.id), "tarih": h.satis_tarihi,
                    "tur": AcikKalemService._evrak_turu(s, h), "evrak_no": h.belge_no or "",
                    "ilk_tutar": ilk, "kapanan": max(SIFIR, ilk - kalan), "kalan": kalan,
                    "vade": esas, "para_birimi": "TRY",
                })
    k = kapsam.get() or {}
    kisitli = k.get("subeler") is not None or k.get("depolar") is not None
    uygun = [x for x in tum if _kapsamda(s, c.id, x["evrak_no"], tur)] if kisitli else tum
    return tum, uygun, kisitli


def acik_kalemler(tur, cid):
    from database.acik_kalem_service import AcikKalemService

    if tur not in YONTEM:
        raise Hata(404, "bulunamadi", "Makbuz türü bulunamadı.")
    gerekli(tur, "cari")
    with get_session() as s:
        c = okuma.cari_getir(s, cid, aktif=True)
        tum, uygun, kisitli = kalemler(s, c, tur)
        avanslar = []
        if not kisitli:
            for h in AcikKalemService.acik_kalemler(s, c.id, yon="AVANS", para_birimi="TRY"):
                avanslar.append({"hareket_id": h.id, "belge_no": h.belge_no, "tarih": h.satis_tarihi,
                                 "tutar": -D(h.kalan_acik_tutar)})
        return {
            "cari_id": c.id, "cari": c.unvan, "cari_turu": c.cari_turu, "para_birimi": "TRY",
            "evrak_secimi_zorunlu": ortak(s, c) or (kisitli and bool(tum)),
            "kalemler": uygun, "avanslar": avanslar,
            "tedarikci_yonu": tedarikci_yonu(c),
        }


def hazirla(tur, v, ctx=None, *, onizleme=False):
    from database.acik_kalem_service import dagitim_onizleme
    from database.finans_service import FinansService, valor_tarihi_hesapla
    from database.models.finans import BankaKarti, FinansHesabi
    from database.models.hizmet import HizmetKarti
    from mobil import ticari

    gerekli(tur, "cari")
    alanlar(v, ALANLAR)
    cid = kimlik(v.get("cari_id"), "Cari")
    if pb(v.get("para_birimi")) != "TRY":
        raise Hata(422, "para_birimi", "Mobil makbuzlar mevcut makbuz servisinin desteklediği TRY ile kaydedilir.")
    gun = tarih(v.get("tarih") or bugun().isoformat())
    saat = ticari.saat_al(v, gun)
    if v.get("saat_kaynagi") not in (None, "", "sunucu", "kullanici", "cihaz"):
        raise Hata(422, "saat", "Saat kaynağı geçersiz.")

    with get_session() as s:
        c = okuma.cari_getir(s, cid, aktif=True)
        if tur == "odeme" and not tedarikci_yonu(c):
            raise Hata(422, "cari", "Ödeme makbuzu için tedarikçi veya müşteri/tedarikçi kartı seçin.")
        sube = yazma._sube(s, v)
        if v.get("odemeler") is not None:
            parcalar = v["odemeler"]
        else:
            p = {"yontem": v.get("yontem"), "hesap_id": v.get("hesap_id"), "tutar": v.get("tutar")}
            for a in ("taksit_sayisi", "kart_tipi"):
                if a in v:
                    p[a] = v[a]
            parcalar = [p]
        servis = parcalari_dogrula(s, tur, parcalar)["satirlar"]
        tutar = sum((x["tutar"] for x in servis), SIFIR)
        if v.get("odemeler") is not None and v.get("tutar") not in (None, ""):
            if sayi(v["tutar"], "Tutar", olcek=2) != tutar:
                raise Hata(422, "odeme", "Ödeme satırlarının toplamı makbuz tutarıyla aynı değil.")

        if ctx is not None:
            from database.models.cari import Cari, SatisHareketi

            if v.get("fatura_id"):
                fm = ticari._model("alis_fatura" if tur == "odeme" else "satis_fatura")
                s.execute(select(fm.id).where(fm.id == kimlik(v["fatura_id"], "Fatura")).with_for_update())
            s.execute(select(Cari.id).where(Cari.id == cid).with_for_update())
            s.execute(select(SatisHareketi.id).where(SatisHareketi.cari_id == cid)
                      .order_by(SatisHareketi.id).with_for_update()).all()

        # Sorgu hatası yukarı taşınır; borç yok kabul edilmez.
        tum, uygun, kisitli = kalemler(s, c, tur)
        harita = {int(x["hareket_id"]): x for x in uygun}
        secim = v.get("dagitim") or []
        if not isinstance(secim, list) or len(secim) > 200:
            raise Hata(400, "gecersiz", "Evrak dağılımı geçersiz.")
        yalniz_avans = v.get("avans", False)
        if not isinstance(yalniz_avans, bool):
            raise Hata(400, "gecersiz", "Avans bilgisi geçersiz.")
        if yalniz_avans and secim:
            raise Hata(422, "dagitim", "Avans işleminde kapatılacak evrak seçilemez.")
        kaynak_fatura = None
        fazla_avans = v.get("fazla_avans", False)
        if not isinstance(fazla_avans, bool):
            raise Hata(400, "gecersiz", "Fazla tutar seçimi geçersiz.")
        if v.get("fatura_id"):
            m = ticari._model("alis_fatura" if tur == "odeme" else "satis_fatura")
            fid = kimlik(v["fatura_id"], "Fatura")
            f = s.get(m, fid)
            okuma.belge_kontrol(s, f)
            if int(f.cari_id) != cid:
                raise Hata(422, "cari", "Fatura seçilen cariye ait değil.")
            if tur == "tahsilat":
                gerekli("satis")
                if not f.onaylandi or (f.durum or "") in ("İPTAL", "IPTAL"):
                    raise Hata(409, "fatura_uygun_degil", "Kaynak fatura tahsilata uygun değil.")
                if pb(f.para_birimi) != "TRY" or pb(v.get("fatura_para_birimi") or f.para_birimi) != pb(f.para_birimi):
                    raise Hata(422, "para_birimi", "Kaynak faturanın para birimi bu makbuzla uyumlu değil.")
                if v.get("fatura_surum") not in (None, "") and v["fatura_surum"] != ticari.belge_surumu(f):
                    raise Hata(409, "surum_cakismasi", "Kaynak fatura değişti. Güncel faturayı açıp tahsilatı yeniden başlatın.")
                kaynak_fatura = {"id": int(f.id), "no": f.fatura_no}
            bagli = {int(x["hareket_id"]) for x in uygun if x["evrak_no"] == f.fatura_no}
            if not bagli:
                raise Hata(409, "acik_kalem_degisti", "Faturanın açık tutarı kalmamış.")
            if not secim:
                raise Hata(422, "evrak_gerekli", "Kaynak faturanın kapatılacak payını seçin.")
            if any(kimlik(r.get("hareket_id"), "Evrak") not in bagli for r in secim if isinstance(r, dict)):
                raise Hata(422, "dagitim", "Kaynak faturadan başlatılan makbuz yalnız o faturayı kapatabilir.")

        ortak_c = ortak(s, c)
        if not secim and (ortak_c or (kisitli and tum)):
            raise Hata(422, "evrak_gerekli", "Bu cari için kapatılacak evrakları seçin.")

        dagitim = {}
        for r in secim:
            alanlar(r, {"hareket_id", "tutar"})
            hid = kimlik(r.get("hareket_id"), "Evrak")
            if hid in dagitim:
                raise Hata(422, "gecersiz", "Aynı evrak birden fazla seçildi.")
            if hid not in harita:
                raise Hata(409, "acik_kalem_degisti", "Seçilen evrak bu cariye ait, uygun yönde açık bir evrak değil.")
            pay = sayi(r.get("tutar"), "Kapama payı", minimum=Decimal("0.01"), olcek=2)
            if pay > D(harita[hid]["kalan"]):
                raise Hata(409, "acik_kalem_degisti", f'{harita[hid]["evrak_no"]}: kapama payı açık tutarı aşıyor.')
            dagitim[hid] = pay
        if sum(dagitim.values(), SIFIR) > tutar:
            raise Hata(422, "dagitim", "Evraklara dağıtılan toplam makbuz tutarını aşıyor.")
        if kaynak_fatura is not None:
            dagitilan = sum(dagitim.values(), SIFIR)
            acik_toplam = sum((D(harita[h]["kalan"]) for h in bagli), SIFIR)
            if tutar > dagitilan:
                if dagitilan < acik_toplam:
                    raise Hata(422, "dagitim", "Kaynak faturanın açık tutarı varken tahsilatın kalanı avansa ayrılamaz.")
                if not fazla_avans:
                    raise Hata(422, "fazla_tutar",
                               "Tahsilat tutarı kaynak faturanın açık tutarını aşıyor. Tutarı düzeltin veya fazla tutarın avans olmasını açıkça seçin.")

        if dagitim:
            uygulanan = dict(dagitim)
        elif yalniz_avans:
            uygulanan = {}
        else:
            p = dagitim_onizleme(uygun, tutar)
            uygulanan = {int(h): D(t) for h, t in p["dagitim"]}
        kapanan = sum(uygulanan.values(), SIFIR)
        beklenen = ({h: D(harita[h]["kalan"]) for h in dagitim}
                    if dagitim else {h: D(x["kalan"]) for h, x in harita.items()})

        poslar = []
        for x in servis:
            if tur == "tahsilat" and x["odeme_sekli"] == YONTEM["tahsilat"]["pos"]:
                h = s.get(FinansHesabi, x["finans_hesap_id"])
                banka = s.get(BankaKarti, h.banka_karti_id) if h.banka_karti_id else None
                if banka is None:
                    raise Hata(422, "hesap", "POS hesabı bir bankaya bağlı değil.")
                oran = D(FinansService._pos_komisyon_orani(banka, x["kart_tipi"], x["taksit_sayisi"]))
                kom = (x["tutar"] * oran / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                is_gunu = bool(banka.pos_valor_is_gunu) if banka.pos_valor_is_gunu is not None else True
                poslar.append({
                    "brut": x["tutar"], "komisyon": kom, "net": x["tutar"] - kom,
                    "komisyon_orani": oran, "taksit_sayisi": x["taksit_sayisi"],
                    "valor_tarihi": valor_tarihi_hesapla(gun, int(banka.pos_valor_gun or 1), is_gunu=is_gunu),
                })

        masraf = None
        if v.get("masraf"):
            if tur != "odeme":
                raise Hata(422, "masraf", "Banka masrafı yalnız ödeme makbuzunda girilebilir.")
            alanlar(v["masraf"], {"tutar", "hizmet_id"})
            mt = sayi(v["masraf"].get("tutar"), "Banka masrafı", minimum=Decimal("0.01"), olcek=2)
            bankalar = [x for x in servis if x["odeme_sekli"] == YONTEM["odeme"]["havale"]]
            if not bankalar:
                raise Hata(422, "masraf", "Banka masrafı için havale satırı gerekir.")
            hz = s.get(HizmetKarti, kimlik(v["masraf"].get("hizmet_id"), "Masraf hizmeti"))
            if hz is None or not hz.aktif or (hz.hizmet_turu or "").upper() != "GIDER":
                raise Hata(422, "masraf", "Banka masrafı için gider hizmet kartı seçin.")
            masraf = {"tarih": gun, "tutar": mt, "hizmet_id": hz.id,
                      "finans_hesap_id": bankalar[0]["finans_hesap_id"], "sube_id": sube}

        on = {
            "cari": c.unvan, "tutar": tutar, "para_birimi": "TRY", "kapanan": kapanan,
            "avans": tutar - kapanan, "mod": "secili" if dagitim else ("avans" if yalniz_avans else "fifo"),
            "pos": poslar[0] if len(poslar) == 1 else None, "poslar": poslar,
            "masraf": masraf["tutar"] if masraf else SIFIR,
            "dagitim": [
                {"hareket_id": h, "evrak_no": harita[h]["evrak_no"], "acik": D(harita[h]["kalan"]),
                 "tutar": t, "kalan": D(harita[h]["kalan"]) - t}
                for h, t in uygulanan.items()
            ],
            "beklenen": {str(h): format(t, "f") for h, t in beklenen.items()},
        }
        tedarikci = tedarikci_yonu(c)

    if onizleme:
        return on
    yazma.donem_kontrol(gun)
    gelen = v.get("beklenen")
    if not isinstance(gelen, dict):
        raise Hata(422, "onay_gerekli", "Kaydetmeden önce makbuz dağılımını onaylayın.")
    gelen_d = {kimlik(h, "Evrak"): sayi(t, "Açık tutar", olcek=2) for h, t in gelen.items()}
    if gelen_d != beklenen:
        raise Hata(409, "acik_kalem_degisti", "Açık evrak tutarları değişti. Dağılımı yeniden onaylayın.", on)
    if v.get("pos_onay") is not None:
        po = v["pos_onay"]
        alanlar(po, {"komisyon", "valor_tarihi"})
        if len(poslar) != 1 or sayi(po.get("komisyon"), "POS komisyonu", olcek=2) != poslar[0]["komisyon"] \
                or tarih(po.get("valor_tarihi"), "Valör tarihi") != poslar[0]["valor_tarihi"]:
            raise Hata(409, "pos_degisti", "POS komisyonu veya valör tarihi değişti. Dağılımı yeniden onaylayın.", on)

    aciklama = metin(v.get("aciklama"), "Açıklama", 400)
    ref = metin(v.get("referans"), "Referans", 80)
    if ref:
        aciklama = (aciklama + " | " if aciklama else "") + "Referans: " + ref
    veri = {
        "tarih": gun, "cari_id": cid, "sube_id": sube, "makbuz_no_otomatik": True,
        "aciklama": aciklama, "satirlar": servis, "islem_saati": saat if v.get("islem_saati") else "OTOMATIK",
    }
    if dagitim:
        veri["kapatma_dagitimi"] = [{"hareket_id": h, "tutar": t} for h, t in dagitim.items()]
        veri["kapatma_fazla"] = "AVANS"
    elif uygulanan:
        # Önizlenen FIFO dağılımını açıkça uygula; yön ve kapsam dışına çıkmasın.
        veri["kapatma_dagitimi"] = [{"hareket_id": h, "tutar": t} for h, t in uygulanan.items()]
        veri["kapatma_fazla"] = "AVANS"
    else:
        veri["mobil_yalniz_avans"] = True
    if tur == "odeme" and tedarikci:
        veri["mobil_tedarikci_odemesi"] = True
    if ctx is not None:
        veri["istek_anahtari"] = ctx["servis_anahtari"]
    return {"tur": tur, "veri": veri, "dagitim": uygulanan, "masraf": masraf, "poslar": poslar,
            "kaynak_fatura": kaynak_fatura}


def servise_yaz(tur, veri):
    from database.finans_service import FinansService

    if tur == "odeme":
        return FinansService.kasa_odeme_makbuzu_kaydet(veri)
    return FinansService.kasa_tahsilat_makbuzu_kaydet(veri)


def sonuc(s, m):
    from database.models.cari import CariKapatma, SatisHareketi
    from database.models.finans import PosValorKaydi

    s.flush()
    toplamlar = {}
    nolar = {}
    for k in s.scalars(select(CariKapatma).where(
        CariKapatma.cari_id == m.cari_id, CariKapatma.kaynak_belge_no == m.belge_no,
        CariKapatma.iptal.is_(False)).order_by(CariKapatma.id)):
        hid = int(k.hedef_hareket_id)
        toplamlar[hid] = toplamlar.get(hid, SIFIR) + D(k.tutar)
        nolar[hid] = k.hedef_belge_no
    avans = sum((
        -D(h.kalan_acik_tutar) for h in s.scalars(select(SatisHareketi).where(
            SatisHareketi.cari_id == m.cari_id, SatisHareketi.belge_no == m.belge_no,
            SatisHareketi.satis_tutari == 0))
        if D(h.kalan_acik_tutar) < 0), SIFIR)
    poslar = [
        {"brut": D(p.brut_tutar), "komisyon": D(p.komisyon_tutari), "net": D(p.net_tutar),
         "valor_tarihi": p.valor_tarihi, "taksit_sayisi": p.taksit_sayisi}
        for p in s.scalars(select(PosValorKaydi).where(PosValorKaydi.belge_no == m.belge_no).order_by(PosValorKaydi.id))
    ]
    return {
        "id": int(m.id), "tur": "odeme" if m.makbuz_turu == "ODEME" else "tahsilat",
        "belge_no": m.belge_no, "makbuz_no": m.makbuz_no or m.belge_no,
        "tutar": D(m.tutar), "para_birimi": "TRY",
        "kapanan": sum(toplamlar.values(), SIFIR), "avans": avans,
        "dagitim": [{"hareket_id": h, "evrak_no": nolar[h], "tutar": t} for h, t in toplamlar.items()],
        "pos": poslar[0] if poslar else None, "poslar": poslar,
        "islem_saati": m.islem_saati, "tarih": m.tarih,
    }


def uygula(h, ctx):
    from database.finans_service import FinansService
    from database.models.finans import KasaMakbuzu

    tur = h["tur"]
    m = servise_yaz(tur, h["veri"])
    with get_session() as s:
        mm = s.get(KasaMakbuzu, int(m.id))
        r = sonuc(s, mm)
        gercek = {int(x["hareket_id"]): D(x["tutar"]) for x in r["dagitim"]}
        if gercek != h["dagitim"]:
            raise Hata(409, "dagitim_degisti", "Makbuz dağılımı onaylanan dağılımdan farklı. Kayıt yapılmadı.")
        if h["dagitim"] or r["avans"]:
            if r["kapanan"] + r["avans"] != r["tutar"]:
                raise Hata(409, "dagitim_degisti", "Kapama ve avans toplamı makbuz tutarıyla uyuşmuyor. Kayıt yapılmadı.")
        if len(r["poslar"]) != len(h["poslar"]):
            raise Hata(409, "pos_degisti", "POS kaydı doğrulanamadı. Kayıt yapılmadı.")
        for a, b in zip(r["poslar"], h["poslar"]):
            if D(a["komisyon"]) != b["komisyon"] or a["valor_tarihi"] != b["valor_tarihi"]:
                raise Hata(409, "pos_degisti", "POS komisyonu veya valör tarihi değişti. Kayıt yapılmadı.")
        from database import kayit_kaynagi

        k = kayit_kaynagi.oku(s, kayit_kaynagi.MAKBUZ, mm)
        if k["kanal"] != "mobil" or k["kullanici_id"] != ctx["kullanici"]:
            raise ValueError("Makbuzun kayıt kaynağı doğrulanamadı. Kayıt yapılmadı.")
        kf = h.get("kaynak_fatura")
        if kf:
            from database.models.finans import SatisFaturaMakbuzBagi
            from database.models.satis_faturasi import SatisFaturasi
            from database import fatura_makbuz_listesi

            s.add(SatisFaturaMakbuzBagi(makbuz_id=int(mm.id), fatura_id=kf["id"], fatura_no=kf["no"],
                                        fatura_kapanan=r["kapanan"]))
            s.flush()
            f = s.get(SatisFaturasi, kf["id"])
            r.update(fatura_id=kf["id"], fatura_no=kf["no"],
                     fatura_kalan=fatura_makbuz_listesi.oku(s, f)["kalan"])
    if h["masraf"]:
        masraf = dict(h["masraf"])
        masraf["aciklama"] = f"Banka masrafı — {r['belge_no']}"
        fis = FinansService.gider_fisi_kaydet(masraf)
        r["masraf"] = {"id": int(fis.id), "belge_no": fis.belge_no, "tutar": masraf["tutar"]}
    return r


def yontem_adi(m) -> str:
    adlar = []
    for x in m.satirlar:
        n = norm(x.odeme_sekli)
        odeme = m.makbuz_turu == "ODEME"
        if "havale" in n or "eft" in n or "fast" in n:
            ad = "Gönderilen Havale" if odeme else "Alınan Havale"
        elif "kart" in n or "pos" in n:
            ad = "Kartla Ödeme" if odeme else "POS Tahsilatı"
        elif "nakit" in n or "kasa" in n:
            ad = "Nakit Ödeme" if odeme else "Nakit Tahsilat"
        else:
            ad = x.odeme_sekli or ""
        if ad not in adlar:
            adlar.append(ad)
    return "Karma" if len(adlar) > 1 else (adlar[0] if adlar else "")


def liste(tur, q):
    from database.models.cari import Cari
    from database.models.finans import FinansHesabi, KasaMakbuzu
    from database.session_manager import oturum

    if not (izin("finans") or izin(tur)):
        gerekli("finans")
    with get_session() as s:
        sorgu = okuma.belge_kapsami(s, select(KasaMakbuzu).where(
            KasaMakbuzu.makbuz_turu == ("ODEME" if tur == "odeme" else "TAHSILAT")), KasaMakbuzu)
        sorgu = tarih_filtre(sorgu, KasaMakbuzu.tarih, q)
        if q.get("cari_id"):
            sorgu = sorgu.where(KasaMakbuzu.cari_id == kimlik(q["cari_id"], "Cari"))
        sonuc_ = []
        for m in s.scalars(sorgu.order_by(KasaMakbuzu.tarih.desc(), KasaMakbuzu.id.desc())):
            if not hesap_izinli(m.finans_hesap_id) or any(
                x.finans_hesap_id and not hesap_izinli(x.finans_hesap_id) for x in m.satirlar):
                continue
            if not izin("finans") and m.created_by_user_id != oturum.user_id:
                continue
            if q.get("durum") and (m.durum or "") != q["durum"]:
                continue
            if q.get("kesin") == "1" and (m.durum or "") in ("IPTAL", "İPTAL"):
                continue
            c = s.get(Cari, m.cari_id) if m.cari_id else None
            ad = c.unvan if c else ""
            if not okuma._eslesir(q.get("q") or "", m.makbuz_no, m.belge_no, ad):
                continue
            if q.get("belge_no") and not okuma._eslesir(q["belge_no"], m.makbuz_no, m.belge_no):
                continue
            hesap_adlari = []
            for x in m.satirlar:
                h = s.get(FinansHesabi, x.finans_hesap_id) if x.finans_hesap_id else None
                if h and h.hesap_adi not in hesap_adlari:
                    hesap_adlari.append(h.hesap_adi)
            sonuc_.append({
                "id": m.id, "tur": tur, "belge_no": m.belge_no, "makbuz_no": m.makbuz_no,
                "tarih": m.tarih, "islem_saati": m.islem_saati, "cari_id": m.cari_id, "cari": ad,
                "tutar": D(m.tutar), "durum": m.durum, "para_birimi": "TRY",
                "yontem": yontem_adi(m), "hesap": ", ".join(hesap_adlari),
            })
    return sayfa_listesi(sonuc_, q)


def avans_mahsup(v, ctx=None, *, onizleme=False):
    """Kayıtlı avansı seçilen evraka uygular; yeni para hareketi oluşturmaz."""
    from database.acik_kalem_service import AcikKalemService
    from database.models.cari import Cari, SatisHareketi

    alanlar(v, {"tur", "cari_id", "avans_id", "hareket_id", "tutar", "tarih"})
    tur = v.get("tur")
    if tur not in YONTEM:
        raise Hata(400, "gecersiz", "Mahsup yönü geçersiz.")
    gerekli(tur, "cari")
    cid = kimlik(v.get("cari_id"), "Cari")
    aid = kimlik(v.get("avans_id"), "Avans")
    hid = kimlik(v.get("hareket_id"), "Evrak")
    tutar = sayi(v.get("tutar"), "Mahsup tutarı", minimum=Decimal("0.01"), olcek=2)
    gun = tarih(v.get("tarih") or bugun().isoformat())
    yazma.donem_kontrol(gun)
    with get_session() as s:
        c = okuma.cari_getir(s, cid, aktif=True)
        s.execute(select(Cari.id).where(Cari.id == cid).with_for_update())
        s.execute(select(SatisHareketi.id).where(SatisHareketi.cari_id == cid)
                  .order_by(SatisHareketi.id).with_for_update()).all()
        _, uygun, kisitli = kalemler(s, c, tur)
        if kisitli:
            raise Hata(403, "yetkisiz", "Kısıtlı kapsamda avans mahsubu yapılamaz.")
        avanslar = {int(a.id): a for a in AcikKalemService.acik_kalemler(s, cid, yon="AVANS", para_birimi="TRY")}
        a = avanslar.get(aid)
        hedef = next((x for x in uygun if int(x["hareket_id"]) == hid), None)
        if a is None or hedef is None:
            raise Hata(409, "acik_kalem_degisti", "Avans veya kapatılacak evrak artık uygun değil.")
        if AcikKalemService._siparis_avansi_mi(s, a.belge_no):
            raise Hata(409, "avans", "Siparişe ayrılmış avans yalnız ilgili siparişin faturasında kullanılır.")
        from database.models.finans import KasaMakbuzu

        kaynak = s.scalar(select(KasaMakbuzu).where(
            KasaMakbuzu.belge_no == a.belge_no, KasaMakbuzu.cari_id == cid))
        if kaynak is None or kaynak.makbuz_turu != ("ODEME" if tur == "odeme" else "TAHSILAT"):
            raise Hata(422, "avans", "Avansın yönü seçilen evrakla doğrulanamadı.")
        if tutar > -D(a.kalan_acik_tutar) or tutar > D(hedef["kalan"]):
            raise Hata(409, "acik_kalem_degisti", "Mahsup tutarı kullanılabilir avansı veya açık evrak tutarını aşıyor.")
        r = AcikKalemService.kapat(
            s, cid, tutar, belge_no=a.belge_no, kaynak_tur="AVANS", tarih=gun,
            dagitim=[(hid, tutar)], fifo=False, kaynak_hareket_id=int(a.id),
        )
        if D(r.kapanan) != tutar:
            raise Hata(409, "acik_kalem_degisti", "Avans mahsubu tamamlanamadı.")
        AcikKalemService._ekle(s, a, tutar)
        return {
            "id": int(kaynak.id), "tur": tur, "belge_no": kaynak.belge_no,
            "tutar": tutar, "para_birimi": "TRY", "mahsup": True,
            "dagitim": [{"hareket_id": hid, "evrak_no": hedef["evrak_no"], "tutar": tutar}],
        }
