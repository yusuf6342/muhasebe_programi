"""Sipariş ve tahsilat: doğrulama sonrası mevcut ortak servisleri kullanır."""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.session_manager import oturum
from mobil import okuma
from mobil.ortak import (
    D, Hata, alanlar, bugun, gerekli, hesap_izinli, izin, kapsam, kimlik,
    metin, norm, pb, sayi, simdi, sube_izinli, tarih,
)

TESLIM_SEKILLERI = ("İşyerinden", "Kargo", "Ambar", "Bizim araçla teslim")
ODEME = {
    "nakit": "NAKİT / KASA",
    "havale": "GELEN HAVALE",
    "pos": "KREDİ KARTIYLA TAHSİLAT",
}
SIPARIS_ALANLARI = {
    "cari_id", "depo_id", "sube_id", "tarih", "termin_tarihi", "teslimat_adresi",
    "teslim_sekli", "aciklama", "para_birimi", "satirlar", "onay_toplam",
    "siparis_id", "surum", "kayit", "referans", "not", "kur",
}
SATIR_ALANLARI = {
    "id", "stok_id", "birim", "miktar", "birim_fiyat", "iskonto", "iskonto_2",
    "iskonto_3", "manuel_fiyat", "kdv_dahil", "kdv_orani", "giris_turu",
    "giris_tutari", "aciklama", "depo_id", "barkod",
}
TAHSILAT_ALANLARI = {
    "cari_id", "tarih", "islem_saati", "saat_kaynagi", "tutar", "para_birimi",
    "yontem", "hesap_id", "aciklama", "dagitim", "beklenen", "taksit_sayisi",
    "kart_tipi", "fatura_id", "sube_id", "pos_onay",
}


def donem_kontrol(gun) -> None:
    from database.models.donem import Donem

    if gun > bugun():
        raise Hata(422, "tarih", "İşlem tarihi gelecek bir tarih olamaz.")
    with get_session() as s:
        donemler = list(s.scalars(select(Donem)).all())
        if oturum.period_id:
            secili = next((d for d in donemler if d.id == oturum.period_id), None)
            if secili is None:
                raise Hata(422, "donem", "Seçili dönem bulunamadı.")
            if not (secili.baslangic_tarihi <= gun <= secili.bitis_tarihi):
                raise Hata(422, "donem", "İşlem tarihi seçili dönemin dışında.")
        uygun = [d for d in donemler if d.baslangic_tarihi <= gun <= d.bitis_tarihi]
        if donemler and not uygun:
            raise Hata(422, "donem", "İşlem tarihi için çalışma dönemi bulunamadı.")
        # Mobil istemci kapalı döneme kayıt yazmaz.
        if uygun and all(bool(d.kapali) for d in uygun):
            raise Hata(422, "donem_kapali", "İşlem tarihinin dönemi kapalı.")
        if oturum.period_id:
            secili = next(d for d in donemler if d.id == oturum.period_id)
            if secili.kapali:
                raise Hata(422, "donem_kapali", "Seçili çalışma dönemi kapalı.")


def _sube(s, v, eski=None):
    from database.models.sube import Sube

    sid = v.get("sube_id") or (eski.sube_id if eski is not None else None)
    if sid:
        sube = s.get(Sube, kimlik(sid, "Şube"))
    else:
        sube = s.scalar(select(Sube).where(Sube.merkez.is_(True), Sube.aktif.is_(True)))
        k = kapsam.get() or {}
        if k.get("subeler") is not None and (sube is None or not sube_izinli(sube.id)):
            adaylar = [x for x in s.scalars(select(Sube).where(Sube.aktif.is_(True)).order_by(Sube.id))
                       if sube_izinli(x.id)]
            if len(adaylar) == 1:
                sube = adaylar[0]
            elif len(adaylar) > 1:
                raise Hata(422, "sube", "İşlemin kaydedileceği şubeyi seçin.")
    if sube is None or not sube.aktif:
        raise Hata(422, "sube", "Aktif şube bulunamadı.")
    if not sube_izinli(sube.id):
        raise Hata(403, "yetkisiz", "Bu şube için yetkiniz yok.")
    return int(sube.id)


def siparis_hazirla(v: dict, ctx=None, *, onizleme=False) -> dict:
    from database.models.satis_siparisi import SatisSiparisi
    from database.models.stok import StokKarti
    from database.satis_siparisi_service import belge_toplamlari, satir_hesapla
    from database.stok_service import StokService

    gerekli("siparis_yaz", "stok", "cari", "fiyat")
    alanlar(v, SIPARIS_ALANLARI)
    sid = kimlik(v["siparis_id"], "Sipariş") if v.get("siparis_id") else None
    if sid and not (oturum.role_kod == "YONETICI" or "satis_duzenleme" in oturum.permissions
                    or "duzenleme" in oturum.permissions):
        raise Hata(403, "yetkisiz", "Sipariş düzenleme yetkiniz yok.")
    para = pb(v.get("para_birimi"))
    if not re.fullmatch(r"[A-Z]{3}", para):
        raise Hata(400, "gecersiz", "Para birimi geçersiz.")
    satirlar = v.get("satirlar")
    if not isinstance(satirlar, list) or not satirlar:
        raise Hata(422, "gecersiz", "En az bir ürün ekleyin.")
    if len(satirlar) > 200:
        raise Hata(422, "gecersiz", "Bir siparişte en fazla 200 satır olabilir.")

    with get_session() as s:
        eski = None
        eski_satirlar = {}
        if sid:
            eski = s.get(SatisSiparisi, sid)
            okuma.belge_kontrol(s, eski)
            if (eski.durum or "") in ("İPTAL", "IPTAL"):
                raise Hata(409, "iptal", "İptal edilmiş sipariş düzenlenemez.")
            if any(D(x.irsaliyelenen_miktar) > 0 or D(x.faturalanan_miktar) > 0 for x in eski.satirlar):
                raise Hata(409, "teslim_edilmis", "Teslim veya fatura bağlantısı olan sipariş mobilden düzenlenemez.")
            if eski.genel_islem_turu or any(x.is_manual_item or (x.line_type or "STOCK_PRODUCT") != "STOCK_PRODUCT"
                                            for x in eski.satirlar):
                raise Hata(409, "masaustu_gerekli", "Genel iskonto veya özel satır içeren bu siparişi masaüstünde düzenleyin.")
            guncel = okuma.siparis_surumu(eski)
            if v.get("surum") != guncel:
                raise Hata(409, "surum_cakismasi", "Sipariş başka bir kullanıcı tarafından değiştirildi.",
                           {"guncel_surum": guncel})
            eski_satirlar = {int(x.id): x for x in eski.satirlar}
            if eski.tahsilatlar:
                # Mevcut avansların yeniden yazılmasını önlemek için masaüstüne bırak.
                raise Hata(409, "masaustu_gerekli", "Avans bağlantısı olan siparişi masaüstünde düzenleyin.")

        gun = tarih(v.get("tarih") or (eski.siparis_tarihi.isoformat() if eski else bugun().isoformat()))
        termin = tarih(v.get("termin_tarihi") or gun.isoformat(), "Teslim tarihi")
        if termin < gun:
            raise Hata(422, "tarih", "Teslim tarihi sipariş tarihinden önce olamaz.")
        cari = okuma.cari_getir(s, v.get("cari_id"), aktif=True)
        depo = okuma.depo_getir(s, v.get("depo_id"))
        sube = _sube(s, v, eski)
        if eski is not None and para == pb(eski.para_birimi):
            kur = {"para_birimi": para, "kur": D(eski.kur or 1), "kur_tarihi": eski.siparis_tarihi,
                   "kur_kaynagi": "Kayıtlı sipariş" if para != "TRY" else None}
        else:
            kur = okuma.kur_bilgisi(para, gun)
        kurlar = {para: D(kur["kur"])} if para != "TRY" else {}

        sonuc = []
        gorulen = set()
        farklar = []
        uyarilar = []
        talep = {}
        for i, r in enumerate(satirlar, 1):
            alanlar(r, SATIR_ALANLARI)
            st = s.scalar(select(StokKarti).where(
                StokKarti.id == kimlik(r.get("stok_id"), "Ürün")
            ).options(selectinload(StokKarti.birimler), selectinload(StokKarti.fiyatlar),
                      selectinload(StokKarti.lotlar)))
            if st is None or st.is_deleted or not st.aktif:
                raise Hata(422, "urun", f"Satır {i}: ürün bulunamadı veya pasif.")
            birim = metin(r.get("birim") or st.birim or "Adet", "Birim", 30)
            carpan = StokService.birim_carpani_kesin(st, birim)
            for b in st.birimler or []:
                if norm(b.birim_adi) == norm(birim) and b.satis_kullanilabilir is False:
                    raise Hata(422, "birim", f"{st.stok_adi}: {birim} birimi satışta kullanılamaz.")
            miktar = sayi(r.get("miktar"), "Miktar", minimum=Decimal("0.0001"), olcek=4)
            lid = kimlik(r["id"], "Satır") if r.get("id") else None
            onceki = None
            if lid:
                if lid not in eski_satirlar or lid in gorulen:
                    raise Hata(422, "satir", "Sipariş satırı bu belgeye ait değil veya tekrarlandı.")
                gorulen.add(lid)
                onceki = eski_satirlar[lid]

            ayni = (
                onceki is not None and onceki.urun_kodu == st.stok_kodu
                and norm(onceki.birim) == norm(birim)
                and eski.cari_id == cari.id and pb(eski.para_birimi) == para
            )
            manuel = r.get("manuel_fiyat", False)
            if not isinstance(manuel, bool):
                raise Hata(400, "gecersiz", "Manuel fiyat bilgisi geçersiz.")
            if r.get("depo_id") and kimlik(r["depo_id"], "Satır deposu") != depo.id:
                raise Hata(422, "depo", f"Satır {i}: bütün satırlar {depo.ad} deposunu kullanmalıdır.")
            if ayni:
                temel = D(onceki.birim_satis_fiyati)
                kdv = D(onceki.kdv_orani)
                dahil = bool(onceki.fiyat_kdv_dahil)
            else:
                temel = okuma.fiyat(st, birim, cari, para, kurlar)
                kdv = D(st.kdv_orani) if st.kdv_orani is not None else Decimal("20")
                dahil = False

            if r.get("kdv_orani") not in (None, ""):
                yeni_kdv = sayi(r["kdv_orani"], "KDV", maximum=Decimal("100"), olcek=2)
                if yeni_kdv != kdv and not izin("fiyat_degistir"):
                    raise Hata(403, "yetkisiz", "KDV değiştirme yetkiniz yok.")
                kdv = yeni_kdv
            giris = r.get("giris_turu") or "birim"
            if giris != "birim":
                manuel = True
            istenen = r.get("kdv_dahil", dahil)
            if not isinstance(istenen, bool):
                raise Hata(400, "gecersiz", "KDV bilgisi geçersiz.")
            if manuel:
                if giris != "birim":
                    from mobil.ticari import giris_fiyati
                    iskler = [sayi(r.get(a, "0"), "İskonto", maximum=Decimal("100"), olcek=2)
                              for a in ("iskonto", "iskonto_2", "iskonto_3")]
                    fiyat, yeni_dahil = giris_fiyati(r, miktar, iskler, kdv, istenen)
                else:
                    fiyat, yeni_dahil = sayi(r.get("birim_fiyat"), "Birim fiyat", olcek=4), istenen
                if temel is None or fiyat != temel or yeni_dahil != dahil:
                    if not izin("fiyat_degistir"):
                        raise Hata(403, "yetkisiz", "Fiyat değiştirme yetkiniz yok.")
                dahil = yeni_dahil
            elif istenen != dahil and temel is not None:
                from decimal import ROUND_HALF_UP
                from database.fiyat_esas_service import kdv_katsayisi
                kat = kdv_katsayisi(kdv)
                fiyat = (D(temel) * kat if istenen else D(temel) / kat).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP)
                dahil = istenen
            else:
                fiyat = temel
                if fiyat is None:
                    raise Hata(422, "fiyat_yok", f"{st.stok_adi}: satış fiyatı tanımlı değil.")
                if r.get("birim_fiyat") not in (None, ""):
                    gelen = sayi(r["birim_fiyat"], "Birim fiyat", olcek=6)
                    if gelen != fiyat:
                        farklar.append({"satir": i, "urun": st.stok_adi, "eski_fiyat": gelen, "yeni_fiyat": fiyat})
            if fiyat is None or fiyat <= 0:
                raise Hata(422, "fiyat_yok", f"{st.stok_adi}: geçerli bir fiyat girin.")

            iskontolar = []
            for ad, eski_ad in (("iskonto", "iskonto_orani"), ("iskonto_2", "iskonto_orani_2"),
                                ("iskonto_3", "iskonto_orani_3")):
                varsayilan = format(D(getattr(onceki, eski_ad)), "f") if ayni else "0"
                isk = sayi(r.get(ad, varsayilan), "İskonto", maximum=Decimal("100"), olcek=2)
                onceki_isk = D(getattr(onceki, eski_ad)) if ayni else Decimal("0")
                if isk != onceki_isk and not izin("fiyat_degistir"):
                    raise Hata(403, "yetkisiz", "İskonto değiştirme yetkiniz yok.")
                iskontolar.append(isk)

            h = satir_hesapla(miktar, fiyat, *iskontolar, kdv, dahil)
            veri = {
                "urun_kodu": st.stok_kodu, "urun_adi": st.stok_adi, "miktar": miktar,
                "birim": birim, "birim_satis_fiyati": fiyat,
                "iskonto_orani": iskontolar[0], "iskonto_orani_2": iskontolar[1],
                "iskonto_orani_3": iskontolar[2], "kdv_orani": kdv,
                "fiyat_kdv_dahil": dahil, "product_id": st.id, "line_type": "STOCK_PRODUCT",
            }
            if onceki is not None:
                veri.update({
                    "id": onceki.id, "aciklama": onceki.aciklama,
                    "fifo_birim_maliyeti": onceki.fifo_birim_maliyeti or 0,
                    "son_alis_birim_maliyeti": onceki.son_alis_birim_maliyeti or 0,
                    "ortalama_birim_maliyeti": onceki.ortalama_birim_maliyeti or 0,
                    "agirlikli_ortalama_birim_maliyeti": onceki.agirlikli_ortalama_birim_maliyeti or 0,
                    "delivery_term_days": onceki.delivery_term_days,
                    "estimated_delivery_date": onceki.estimated_delivery_date,
                    "delivery_term_note": onceki.delivery_term_note,
                    "stock_pending": bool(onceki.stock_pending),
                })
            if r.get("aciklama"):
                veri["aciklama"] = metin(r["aciklama"], "Satır açıklaması", 500)
            veri["_onizleme"] = {
                "stok_id": st.id, "urun_adi": st.stok_adi, "birim": birim, "miktar": miktar,
                "birim_fiyat": fiyat, "iskonto": iskontolar[0], "kdv_orani": kdv,
                "kdv_dahil": dahil, "toplam": h["toplam"], "carpan": carpan,
                "depo": depo.ad, "net": h["net"], "kdv": h["kdv"], "iskonto_tutari": h["iskonto"],
            }
            sonuc.append(veri)
            talep.setdefault(st.id, [st, Decimal("0")])
            talep[st.id][1] += miktar * carpan

        for st, miktar in talep.values():
            mevcut = sum((D(l.kalan_miktar) for l in st.lotlar or [] if l.depo_id == depo.id), Decimal("0"))
            if miktar > mevcut:
                uyarilar.append(f"{st.stok_adi}: {depo.ad} deposunda mevcut {format(mevcut.normalize(), 'f')} {st.birim}.")

        teslim = metin(v.get("teslim_sekli"), "Teslimat türü", 80)
        if teslim and teslim not in TESLIM_SEKILLERI and not (eski and teslim == eski.teslim_sekli):
            raise Hata(422, "gecersiz", "Teslimat türü geçersiz.")
        temiz_satirlar = [{k: x for k, x in r.items() if k != "_onizleme"} for r in sonuc]
        toplam = belge_toplamlari(temiz_satirlar)
        veriler = {
            "siparis_tarihi": gun, "termin_tarihi": termin, "cari_id": cari.id,
            "depo": depo.ad, "sube_id": sube, "para_birimi": para, "kur": D(kur["kur"]),
            "teslimat_adresi": metin(v.get("teslimat_adresi"), "Teslimat adresi", 1000),
            "teslim_sekli": teslim, "aciklama": metin(v.get("aciklama"), "Not", 2000),
            "genel_toplam": toplam["genel_toplam"],
        }
        kayit = v.get("kayit")
        if kayit is not None:
            if kayit not in ("kesin", "onaya_gonder"):
                raise Hata(400, "gecersiz", "Kayıt türü geçersiz.")
            if kayit == "kesin":
                if oturum.role_kod != "YONETICI" and not (
                    "satis_duzenleme" in oturum.permissions or "onay" in oturum.permissions):
                    raise Hata(403, "yetkisiz", "Sipariş onaylama yetkiniz yok. Siparişi onaya gönderebilirsiniz.")
                veriler["onayla"] = True
        if v.get("referans"):
            veriler["musteri_siparis_no"] = metin(v["referans"], "Belge referansı", 100)
        if v.get("not"):
            ek = "Not: " + metin(v["not"], "Not", 1000)
            veriler["aciklama"] = (veriler["aciklama"] + "\n" if veriler["aciklama"] else "") + ek
        if v.get("kur") not in (None, ""):
            if sayi(v["kur"], "Kur", minimum=Decimal("0.000001"), olcek=6) != D(kur["kur"]):
                raise Hata(409, "kur_degisti", "Kur değişti. Güncel kurla yeniden önizleyin.", kur)
        if eski is None:
            veriler["siparis_saati"] = simdi().strftime("%H:%M:%S") if gun == bugun() else None
        on = {
            "cari": cari.unvan, "depo": depo.ad, **kur, "toplamlar": toplam,
            "satirlar": [r["_onizleme"] for r in sonuc], "farklar": farklar, "uyarilar": uyarilar,
        }

    if onizleme:
        return on
    donem_kontrol(gun)
    if v.get("onay_toplam") in (None, ""):
        raise Hata(422, "onay_gerekli", "Kaydetmeden önce sipariş özetini onaylayın.")
    onay = sayi(v["onay_toplam"], "Onaylanan toplam", olcek=6)
    if farklar or onay != toplam["genel_toplam"]:
        raise Hata(409, "fiyat_degisti", "Fiyat veya toplam değişti. Güncel özeti yeniden onaylayın.", on)
    if ctx is not None and sid:
        ctx["belge_id"] = sid
        ctx["surum"] = v["surum"]
    return {"veriler": veriler, "satirlar": temiz_satirlar, "sid": sid}


def siparis_uygula(h, ctx):
    from database.satis_siparisi_service import SatisSiparisiService

    son = None
    for _ in range(3):
        try:
            return SatisSiparisiService.kaydet(dict(h["veriler"]), [dict(x) for x in h["satirlar"]],
                                               None, h["sid"])
        except ValueError as exc:
            son = exc
            if ctx.get("tamam") or "sipariş numarası başka bir kayıtta" not in str(exc):
                raise
            ctx["nesneler"].clear()
            ctx["yeni_idler"].clear()
    raise son


def acik_kalemler(cid, q=None):
    from database.acik_kalem_service import AcikKalemService

    gerekli("tahsilat", "cari")
    with get_session() as s:
        c = okuma.cari_getir(s, cid, aktif=True)
        kalemler = AcikKalemService.secim_listesi(s, cid, para_birimi="TRY")
        k = kapsam.get() or {}
        if k.get("subeler") is not None or k.get("depolar") is not None:
            kalemler = [x for x in kalemler if _kalem_kapsamda(s, cid, x)]
        return {
            "cari_id": cid, "cari": c.unvan, "para_birimi": "TRY",
            "evrak_secimi_zorunlu": okuma.ortak_cari(s, c) or (
                (k.get("subeler") is not None or k.get("depolar") is not None)
                and bool(AcikKalemService.secim_listesi(s, cid, para_birimi="TRY"))
            ),
            "kalemler": [
                {a: x.get(a) for a in ("hareket_id", "tarih", "tur", "evrak_no", "ilk_tutar",
                                       "kapanan", "kalan", "vade", "para_birimi")}
                for x in kalemler
            ],
        }


def _kalem_kapsamda(s, cid, x) -> bool:
    from database.models.satis_faturasi import SatisFaturasi

    f = s.scalar(select(SatisFaturasi).where(
        SatisFaturasi.fatura_no == x["evrak_no"], SatisFaturasi.cari_id == cid))
    if f is None:
        return False
    try:
        okuma.belge_kontrol(s, f)
        return True
    except Hata:
        return False


def tahsilat_hesaplari():
    from database.finans_service import FinansService

    gerekli("tahsilat")
    sonuc = []
    for h in FinansService.hesaplar(aktif_only=True, hareketler=False):
        tur = okuma._hesap_turu(h)
        if tur in ODEME and hesap_izinli(h.id) and pb(FinansService.hesap_pb(h)) == "TRY":
            sonuc.append({"id": h.id, "ad": h.hesap_adi, "tur": tur, "para_birimi": "TRY"})
    return {"hesaplar": sonuc}


def tahsilat_hazirla(v: dict, ctx=None, *, onizleme=False) -> dict:
    from database.acik_kalem_service import AcikKalemService, dagitim_onizleme
    from database.finans_service import FinansService, valor_tarihi_hesapla
    from database.models.finans import FinansHesabi, BankaKarti
    from database.models.satis_faturasi import SatisFaturasi

    gerekli("tahsilat", "cari")
    alanlar(v, TAHSILAT_ALANLARI)
    cid = kimlik(v.get("cari_id"), "Cari")
    if pb(v.get("para_birimi")) != "TRY":
        raise Hata(422, "para_birimi", "Mobil tahsilat mevcut makbuz servisinin desteklediği TRY ile kaydedilir.")
    tutar = sayi(v.get("tutar"), "Tutar", minimum=Decimal("0.01"), olcek=2)
    gun = tarih(v.get("tarih") or bugun().isoformat())
    yontem = v.get("yontem")
    if yontem not in ODEME:
        raise Hata(422, "gecersiz", "Ödeme yöntemi geçersiz.")
    hid = kimlik(v.get("hesap_id"), "Hesap")
    saat = metin(v.get("islem_saati"), "İşlem saati", 8)
    if saat and not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?", saat):
        raise Hata(422, "saat", "İşlem saati geçersiz.")
    kaynak = v.get("saat_kaynagi") or "sunucu"
    if kaynak not in ("sunucu", "kullanici", "cihaz"):
        raise Hata(422, "saat", "Saat kaynağı geçersiz.")

    with get_session() as s:
        cari = okuma.cari_getir(s, cid, aktif=True)
        hesap = s.get(FinansHesabi, hid)
        if hesap is None or not hesap.aktif or not hesap_izinli(hid):
            raise Hata(404, "bulunamadi", "Tahsilat hesabı bulunamadı.")
        if okuma._hesap_turu(hesap) != yontem:
            raise Hata(422, "hesap", "Seçilen hesap ödeme yöntemiyle uyumlu değil.")
        if pb(FinansService.hesap_pb(hesap)) != "TRY":
            raise Hata(422, "para_birimi", "Hesabın para birimi TRY değil.")
        sube = _sube(s, v)
        # Sorgu hatası yukarı taşınır; borç yok kabul edilmez.
        tum = AcikKalemService.secim_listesi(s, cid, para_birimi="TRY")
        k = kapsam.get() or {}
        kisitli = k.get("subeler") is not None or k.get("depolar") is not None
        kalemler = [x for x in tum if _kalem_kapsamda(s, cid, x)] if kisitli else tum
        harita = {int(x["hareket_id"]): x for x in kalemler}

        secim = v.get("dagitim") or []
        if not isinstance(secim, list) or len(secim) > 200:
            raise Hata(400, "gecersiz", "Evrak dağılımı geçersiz.")
        if v.get("fatura_id"):
            f = s.get(SatisFaturasi, kimlik(v["fatura_id"], "Fatura"))
            okuma.belge_kontrol(s, f)
            if int(f.cari_id) != cid:
                raise Hata(422, "cari", "Fatura seçilen cariye ait değil.")
            bagli = {int(x["hareket_id"]) for x in kalemler if x["evrak_no"] == f.fatura_no}
            if not bagli:
                raise Hata(409, "acik_kalem_degisti", "Faturanın açık tutarı kalmamış.")
            if not secim:
                raise Hata(422, "evrak_gerekli", "Kaynak faturanın kapatılacak payını seçin.")

        ortak = okuma.ortak_cari(s, cari)
        if not secim and (ortak or (kisitli and tum)):
            raise Hata(422, "evrak_gerekli", "Bu cari için kapatılacak evrakları seçin.")

        dagitim = {}
        for r in secim:
            alanlar(r, {"hareket_id", "tutar"})
            h = kimlik(r.get("hareket_id"), "Evrak")
            if h in dagitim:
                raise Hata(422, "gecersiz", "Aynı evrak birden fazla seçildi.")
            if h not in harita:
                raise Hata(409, "acik_kalem_degisti", "Seçilen evrak bu cariye ait açık bir evrak değil.")
            pay = sayi(r.get("tutar"), "Kapama payı", minimum=Decimal("0.01"), olcek=2)
            if pay > D(harita[h]["kalan"]):
                raise Hata(409, "acik_kalem_degisti", f'{harita[h]["evrak_no"]}: kapama payı açık tutarı aşıyor.')
            dagitim[h] = pay
        if sum(dagitim.values(), Decimal("0")) > tutar:
            raise Hata(422, "dagitim", "Evraklara dağıtılan toplam tahsilat tutarını aşıyor.")

        if dagitim:
            uygulanan = dict(dagitim)
        else:
            p = dagitim_onizleme(kalemler, tutar)
            uygulanan = {int(h): D(t) for h, t in p["dagitim"]}
        kapanan = sum(uygulanan.values(), Decimal("0"))
        avans = tutar - kapanan

        beklenen = (
            {h: D(harita[h]["kalan"]) for h in dagitim}
            if dagitim else {h: D(x["kalan"]) for h, x in harita.items()}
        )
        pos = None
        taksit = v.get("taksit_sayisi", 1)
        if isinstance(taksit, bool) or not isinstance(taksit, int) or taksit < 1:
            raise Hata(422, "taksit", "Taksit sayısı geçersiz.")
        kart_tipi = v.get("kart_tipi") or "KREDI_KARTI"
        if yontem == "pos":
            from database.finans_service import POS_KART_TIPLERI, POS_MAX_TAKSIT

            if kart_tipi not in {a for a, _ in POS_KART_TIPLERI}:
                raise Hata(422, "kart", "Kart tipi geçersiz.")
            if kart_tipi == "BANKA_KARTI":
                taksit = 1
            if taksit > POS_MAX_TAKSIT:
                raise Hata(422, "taksit", "Taksit sayısı geçersiz.")
            banka = s.get(BankaKarti, hesap.banka_karti_id) if hesap.banka_karti_id else None
            if banka is None:
                raise Hata(422, "hesap", "POS hesabı bir bankaya bağlı değil.")
            oran = D(FinansService._pos_komisyon_orani(banka, kart_tipi, taksit))
            komisyon = (tutar * oran / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            is_gunu = bool(banka.pos_valor_is_gunu) if banka.pos_valor_is_gunu is not None else True
            pos = {
                "brut": tutar, "komisyon": komisyon, "net": tutar - komisyon,
                "komisyon_orani": oran, "taksit_sayisi": taksit,
                "valor_tarihi": valor_tarihi_hesapla(gun, int(banka.pos_valor_gun or 1), is_gunu=is_gunu),
            }
        elif taksit != 1:
            raise Hata(422, "taksit", "Taksit yalnız POS kaydında kullanılabilir.")

        on = {
            "cari": cari.unvan, "tutar": tutar, "para_birimi": "TRY", "kapanan": kapanan,
            "avans": avans, "mod": "secili" if dagitim else "fifo", "pos": pos,
            "dagitim": [
                {"hareket_id": h, "evrak_no": harita[h]["evrak_no"], "acik": D(harita[h]["kalan"]),
                 "tutar": t, "kalan": D(harita[h]["kalan"]) - t}
                for h, t in uygulanan.items()
            ],
            "beklenen": {str(h): format(t, "f") for h, t in beklenen.items()},
        }

    if onizleme:
        return on
    donem_kontrol(gun)
    gelen = v.get("beklenen")
    if not isinstance(gelen, dict):
        raise Hata(422, "onay_gerekli", "Kaydetmeden önce tahsilat dağılımını onaylayın.")
    gelen_d = {kimlik(h, "Evrak"): sayi(t, "Açık tutar", olcek=2) for h, t in gelen.items()}
    if gelen_d != beklenen:
        raise Hata(409, "acik_kalem_degisti", "Açık evrak tutarları değişti. Dağılımı yeniden onaylayın.", on)

    pos_onay = v.get("pos_onay")
    if pos_onay is not None:
        alanlar(pos_onay, {"komisyon", "valor_tarihi"})
        if pos is None:
            raise Hata(422, "pos", "POS onayı yalnız kart tahsilatında kullanılabilir.")
        onay_komisyon = sayi(pos_onay.get("komisyon"), "POS komisyonu", olcek=2)
        onay_valor = tarih(pos_onay.get("valor_tarihi"), "Valör tarihi")
        if onay_komisyon != pos["komisyon"] or onay_valor != pos["valor_tarihi"]:
            raise Hata(409, "pos_degisti", "POS komisyonu veya valör tarihi değişti. Dağılımı yeniden onaylayın.", on)
        if ctx is not None:
            ctx["pos_onay"] = {"komisyon": onay_komisyon, "valor_tarihi": onay_valor}

    satir = {"odeme_sekli": ODEME[yontem], "finans_hesap_id": hid, "tutar": tutar}
    if yontem == "pos":
        satir.update(kart_tipi=kart_tipi, taksit_sayisi=taksit)
    veri = {
        "tarih": gun, "cari_id": cid, "sube_id": sube, "makbuz_no_otomatik": True,
        "aciklama": metin(v.get("aciklama"), "Açıklama", 500), "satirlar": [satir],
    }
    if saat:
        veri["islem_saati"] = saat
    if dagitim:
        veri["kapatma_dagitimi"] = [{"hareket_id": h, "tutar": t} for h, t in dagitim.items()]
        veri["kapatma_fazla"] = "AVANS"
        veri["kapatma_beklenen"] = beklenen
    if ctx is not None:
        veri["istek_anahtari"] = ctx["servis_anahtari"]
        ctx.update(cari_id=cid, beklenen=beklenen, fifo=not bool(dagitim), dagitim=dagitim or None)
    return veri


def tahsilat_uygula(h, ctx):
    from database.finans_service import FinansService

    return FinansService.kasa_tahsilat_makbuzu_kaydet(h)
