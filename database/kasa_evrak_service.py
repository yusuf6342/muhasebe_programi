"""Kasa hareketinden kaynak evrakı çözme, düzenleme ve kalıcı silme."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from sqlalchemy import inspect, or_, select

from database.database import get_session
from database.models.finans import (
    FinansEvrakKimligi, FinansHareketi, FinansHesabi, GelirFisi, GiderFisi, KasaMakbuzu,
)

TRANSFERLER = {
    "kvr": ("KASA VİRMAN ÇIKIŞ", "KASA VİRMAN GİRİŞ", "KASA", "KASA", "Kasalar Arası Virman"),
    "kby": ("KASADAN BANKAYA (KASA)", "KASADAN BANKAYA YATAN", "KASA", "BANKA", "Kasadan Bankaya Yatırma"),
    "bnc": ("BANKADAN NAKİT ÇEKİLEN", "BANKADAN NAKİT (KASA)", "BANKA", "KASA", "Bankadan Kasaya Çekme"),
}
TRANSFER_TURU = {t: k for k, v in TRANSFERLER.items() for t in v[:2]}
ACILIS = {"AÇILIŞ", "AÇILIŞ BAKİYESİ", "DEVİR", "KASA DEVİR", "KASA DÜZELTME", "KASA GİRİŞ", "KASA ÇIKIŞ"}
SIFIR = Decimal("0")


def D(v) -> Decimal:
    return Decimal(str(v if v is not None else 0))


def K(v) -> Decimal:
    return D(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def tutar_ayikla(v) -> Decimal:
    if isinstance(v, str):
        s = v.strip().replace(" ", "")
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        v = s
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Geçerli bir tutar girin.")
    if not d.is_finite() or d <= 0:
        raise ValueError("Tutar sıfırdan büyük olmalıdır.")
    if d != K(d):
        raise ValueError("Tutar en fazla iki ondalık basamak içerebilir.")
    return K(d)


def tarih_ayikla(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    for f in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(v or "").strip(), f).date()
        except ValueError:
            pass
    raise ValueError("Tarih GG.AA.YYYY biçiminde olmalıdır.")


def firma_kimligi(session) -> str:
    from database.session_manager import oturum

    url = session.get_bind().url
    return f"{getattr(oturum, 'company_id', None)}|{url.get_backend_name()}|{url.host or ''}|{url.database or ''}"


def _satir(o) -> dict:
    return {c.key: getattr(o, c.key) for c in o.__table__.columns}


def _var(session, model) -> bool:
    return inspect(session.connection()).has_table(model.__tablename__)


def _pb(h) -> str:
    p = (getattr(h, "para_birimi", None) or "TRY").upper()
    return "TRY" if p in ("TL", "YTL") else p


def _pb_deger(v) -> str:
    p = (v or "TRY").upper()
    return "TRY" if p in ("TL", "YTL") else p


def _tek(liste, no, ad):
    if len(liste) > 1:
        raise ValueError(f"{no} için birden fazla {ad} bulundu. Başka evrak açılmadı.")
    return liste[0] if liste else None


def _bul(session, model, alan, no, *ek):
    return list(session.scalars(select(model).where(getattr(model, alan) == no, *ek)).all())


def _satis_tahsilati_esle(session, h, fatura):
    from database.models.satis_faturasi import SatisFaturasiTahsilati
    from database.pos_hesap_adi import pos_hesap_adi_coz

    tahsilatlar = list(session.scalars(
        select(SatisFaturasiTahsilati).where(SatisFaturasiTahsilati.fatura_id == fatura.id)
        .order_by(SatisFaturasiTahsilati.id)
    ).all())
    finans = list(session.scalars(
        select(FinansHareketi).where(
            FinansHareketi.belge_no == fatura.fatura_no,
            FinansHareketi.hareket_turu == "FATURA TAHSİLATI",
        ).order_by(FinansHareketi.id)
    ).all())

    def hesap(t):
        ad = pos_hesap_adi_coz(t.hesap) if t.hesap else ""
        return session.scalar(select(FinansHesabi).where(FinansHesabi.hesap_adi == ad)) if ad else None

    # Her finans hareketini aynı tarih, tutar ve hesaptaki tahsilat satırına bağla.
    kalan = list(tahsilatlar)
    esleme = {}
    for f in finans:
        for t in kalan:
            a = hesap(t)
            if a is not None and int(a.id) == int(f.hesap_id) and t.tahsilat_tarihi == f.tarih and K(t.tutar) == K(f.tutar):
                esleme[int(f.id)] = t
                kalan.remove(t)
                break
    if int(h.id) in esleme:
        return esleme[int(h.id)]
    # Hesap birleştirmesiyle adı değişmiş eski tek tahsilat
    if len(finans) == 1 and len(tahsilatlar) == 1:
        t = tahsilatlar[0]
        if t.tahsilat_tarihi == h.tarih and K(t.tutar) == K(h.tutar):
            return t
    return None


def coz(session, hareket_id: int, *, kilitle: bool = False) -> dict:
    """Finans hareketinin gerçek kaynağını tür ve kalıcı kimlikle çözer."""
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.alis_iade_faturasi import AlisIadeFaturasi
    from database.models.cari import Cari, CariIslem, CariKapatma, SatisHareketi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeOdemesi
    from database.finans_service import FinansService
    from database.finans_zaman_service import hareket_zamanlari, teknik_kayit_zamani

    q = select(FinansHareketi).where(FinansHareketi.id == int(hareket_id))
    if kilitle:
        q = q.with_for_update().execution_options(populate_existing=True)
    h = session.scalar(q)
    if h is None:
        raise ValueError(f"Finans hareketi kaydı {hareket_id} bulunamadı; silinmiş veya değişmiş olabilir.")
    no = (h.belge_no or "").strip()
    tur = (h.hareket_turu or "").strip()
    aktarim = no.upper().startswith("EVB-")
    d = {
        "firma": firma_kimligi(session), "id": int(h.id), "belge_no": no, "hareket_turu": tur,
        "hesap_id": int(h.hesap_id), "tur": "diger", "kaynak_id": None, "kaynak_tur": None,
        "kaynak_belge": no, "cari_id": None, "hata": None, "notlar": [], "aktarim": aktarim,
        "odeme_id": None,
    }
    bacaklar = [h]

    def eksik(mesaj):
        d["tur"] = "eksik"
        d["hata"] = mesaj

    def kaynak(kategori, obj, kaynak_tur=None):
        d["tur"] = kategori
        d["kaynak_id"] = int(obj.id)
        d["kaynak_tur"] = kaynak_tur or kategori
        d["cari_id"] = getattr(obj, "cari_id", None)

    try:
        if not no:
            raise ValueError("Finans hareketinin belge numarası yok.")
        if tur in TRANSFER_TURU:
            kod = TRANSFER_TURU[tur]
            cikis_t, giris_t = TRANSFERLER[kod][:2]
            q2 = select(FinansHareketi).where(
                FinansHareketi.belge_no == no,
                FinansHareketi.hareket_turu.in_((cikis_t, giris_t)),
            ).order_by(FinansHareketi.id)
            if kilitle:
                q2 = q2.with_for_update().execution_options(populate_existing=True)
            grup = list(session.scalars(q2).all())
            cikis = [x for x in grup if x.hareket_turu == cikis_t]
            giris = [x for x in grup if x.hareket_turu == giris_t]
            kimlik = session.scalar(select(FinansEvrakKimligi).where(
                FinansEvrakKimligi.evrak_turu == "kasa_banka_virman",
                FinansEvrakKimligi.belge_no == no,
            )) if _var(session, FinansEvrakKimligi) else None
            if len(cikis) == 1 and len(giris) == 1:
                bacaklar = [cikis[0], giris[0]]
                d.update(tur="transfer", transfer=kod, kaynak_id=int(kimlik.id) if kimlik else int(cikis[0].id),
                         kaynak_tur="kasa_banka_virman")
            elif aktarim and len(grup) == 1:
                d.update(tur="aktarim", kaynak_id=int(h.id), kaynak_tur="finans_hareketi")
                d["notlar"].append(
                    "Bu aktarım hareketi ayrı belge numarasıyla aktarılmış; karşı bacağı gösteren kayıtlı "
                    "bağlantı yok. Düzenleme ve silme yalnız bu hareketi kapsar."
                )
            else:
                bacaklar = grup or [h]
                raise ValueError(f"{no} transferinin çıkış ve giriş bacakları birlikte doğrulanamadı.")
        elif tur in ("TAHSİLAT MAKBUZU", "ÖDEME MAKBUZU"):
            m = _tek(_bul(session, KasaMakbuzu, "belge_no", no), no, "makbuz")
            if m is not None:
                beklenen = "TAHSILAT" if tur == "TAHSİLAT MAKBUZU" else "ODEME"
                if (m.makbuz_turu or "").upper() != beklenen:
                    raise ValueError(f"{no} makbuzunun türü seçilen kasa hareketiyle uyuşmuyor.")
                kaynak("makbuz", m)
                bacaklar = list(session.scalars(select(FinansHareketi).where(
                    FinansHareketi.belge_no == no,
                    FinansHareketi.hareket_turu == tur,
                ).order_by(FinansHareketi.id)).all())
            elif aktarim:
                ci = _bul(session, CariIslem, "belge_no", no)
                if len(ci) == 1:
                    kaynak("cari", ci[0])
                elif ci:
                    raise ValueError(f"{no} için birden fazla cari hareket bulundu.")
                else:
                    d.update(tur="aktarim", kaynak_id=int(h.id), kaynak_tur="finans_hareketi")
            else:
                raise ValueError(f"{no} makbuz kaydı bulunamadı.")
        elif tur == "GİDER FİŞİ":
            g = _tek(_bul(session, GiderFisi, "belge_no", no), no, "gider fişi")
            if g is None:
                raise ValueError(f"{no} gider fişi bulunamadı.")
            kaynak("gider", g)
        elif tur == "GELİR FİŞİ":
            g = _tek(_bul(session, GelirFisi, "belge_no", no), no, "gelir fişi")
            if g is None:
                raise ValueError(f"{no} gelir fişi bulunamadı.")
            kaynak("gelir", g)
        elif tur in ("CARİ TAHSİLAT", "CARİ ÖDEME"):
            beklenen = "Tahsilat" if tur == "CARİ TAHSİLAT" else "Ödeme"
            ci = _tek(_bul(session, CariIslem, "belge_no", no, CariIslem.islem_turu == beklenen), no, "cari hareket")
            if ci is None:
                if aktarim:
                    d.update(tur="aktarim", kaynak_id=int(h.id), kaynak_tur="finans_hareketi")
                else:
                    raise ValueError(f"{no} cari tahsilat/ödeme kaydı bulunamadı.")
            else:
                kaynak("cari", ci)
        elif tur in ("FATURA TAHSİLATI", "FATURA ÖDEMESİ"):
            adaylar = []
            if tur == "FATURA TAHSİLATI":
                adaylar += [("satis", f) for f in _bul(session, SatisFaturasi, "fatura_no", no)]
                adaylar += [("hizmet", f) for f in _bul(session, HizmetFaturasi, "fatura_no", no)
                            if f.fatura_turu == "GELIR"]
            else:
                adaylar += [("alis", f) for f in _bul(session, AlisFaturasi, "fatura_no", no)]
                adaylar += [("hizmet", f) for f in _bul(session, HizmetFaturasi, "fatura_no", no)
                            if f.fatura_turu in ("GIDER", "GIDER_IADE")]
                if not adaylar and no.startswith("FZO-"):
                    ana = re.sub(r"-\d+$", "", no[4:])
                    for ad in dict.fromkeys((no[4:], ana)):
                        adaylar = [("hizmet", f) for f in _bul(session, HizmetFaturasi, "fatura_no", ad)
                                   if f.fatura_turu in ("GIDER", "GIDER_IADE")]
                        if adaylar:
                            break
            if len(adaylar) != 1:
                raise ValueError(
                    f"{no} için kaynak fatura bulunamadı." if not adaylar
                    else f"{no} birden fazla kaynak faturayla eşleşiyor. Başka evrak açılmadı."
                )
            kt, f = adaylar[0]
            if getattr(f, "is_deleted", False):
                raise ValueError(f"{no} kaynak faturası silinmiş.")
            kaynak("fatura", f, kt)
            d["kaynak_belge"] = f.fatura_no
            if kt == "satis":
                t = _satis_tahsilati_esle(session, h, f)
                if t is None:
                    raise ValueError(f"{no} faturasında bu kasa hareketine karşılık gelen tahsilat satırı doğrulanamadı.")
                d["odeme_id"] = int(t.id)
        elif tur == "SATIŞ İADE ÖDEMESİ":
            o = None
            if _var(session, SatisIadeOdemesi):
                o = _tek(_bul(session, SatisIadeOdemesi, "belge_no", no), no, "iade ödemesi")
            if o is not None:
                if o.iptal:
                    raise ValueError(f"{no} iade ödemesi iptal edilmiş.")
                iade = session.get(SatisIadeFaturasi, int(o.iade_id))
                if iade is None:
                    raise ValueError(f"{no} için kaynak satış iadesi bulunamadı.")
                d["odeme_id"] = int(o.id)
            else:
                iade = _tek(_bul(session, SatisIadeFaturasi, "iade_no", no), no, "satış iadesi")
            if iade is None:
                raise ValueError(f"{no} için kaynak satış iadesi bulunamadı.")
            kaynak("iade", iade, "satis_iade")
            d["kaynak_belge"] = iade.iade_no
        elif tur == "ALIŞ İADE TAHSİLATI":
            ana = re.sub(r"-T\d+$", "", no)
            iade = _tek(_bul(session, AlisIadeFaturasi, "iade_no", ana), no, "alış iadesi")
            if iade is None:
                raise ValueError(f"{no} için kaynak alış iadesi bulunamadı.")
            kaynak("iade", iade, "alis_iade")
            d["kaynak_belge"] = iade.iade_no
        elif tur in ACILIS or aktarim:
            ci = _bul(session, CariIslem, "belge_no", no)
            if ci or _bul(session, SatisHareketi, "belge_no", no):
                if aktarim and len(ci) == 1 and ci[0].islem_turu in ("Tahsilat", "Ödeme"):
                    kaynak("cari", ci[0])
                else:
                    d["tur"] = "diger"
            elif aktarim:
                d.update(tur="aktarim", kaynak_id=int(h.id), kaynak_tur="finans_hareketi")
            else:
                d.update(tur="bagimsiz", kaynak_id=int(h.id), kaynak_tur="finans_hareketi")
    except ValueError as e:
        eksik(str(e))

    # Bağımsız aktarımın başka bir mali kayda bağlı olmadığını doğrula.
    if d["tur"] in ("aktarim", "bagimsiz"):
        bagli = (
            _bul(session, CariIslem, "belge_no", no)
            or _bul(session, SatisHareketi, "belge_no", no)
            or _bul(session, CariKapatma, "kaynak_belge_no", no, CariKapatma.iptal.is_(False))
        )
        if bagli:
            eksik(f"{no} hareketinin cari veya kapama bağlantısı var; bağımsız hareket olarak değiştirilemez.")

    zamanlar = hareket_zamanlari(session, [h])
    z = zamanlar.get(int(h.id), {})
    d["zaman"] = dict(z)
    if not d["zaman"].get("kayit_zamani"):
        d["zaman"]["kayit_zamani"] = teknik_kayit_zamani(session, h)

    hesaplar = {}
    for x in bacaklar:
        a = session.get(FinansHesabi, int(x.hesap_id))
        hesaplar[int(x.hesap_id)] = a.hesap_adi if a else f"Hesap {x.hesap_id}"
    d["bacaklar"] = []
    for x in bacaklar:
        r = _satir(x)
        r["hesap_adi"] = hesaplar[int(x.hesap_id)]
        r["isaret"] = FinansService.hareket_isareti(x.hareket_turu)
        d["bacaklar"].append(r)
    d["secili"] = dict(_satir(h), hesap_adi=hesaplar.get(int(h.hesap_id), ""))
    cari = session.get(Cari, int(d["cari_id"])) if d.get("cari_id") else None
    d["cari"] = f"{cari.cari_kodu} — {cari.unvan}" if cari else ""

    ilgili_nolar = {no}
    if d["tur"] == "fatura" and tur == "FATURA ÖDEMESİ" and not no.startswith("FZO-"):
        ilgili_nolar.add(f"FZO-{no}")
    if d.get("kaynak_belge"):
        ilgili_nolar.add(d["kaynak_belge"])
    kap = list(session.scalars(select(CariKapatma).where(
        CariKapatma.kaynak_belge_no.in_(sorted(ilgili_nolar)), CariKapatma.iptal.is_(False)
    ).order_by(CariKapatma.id)).all())
    d["kapatmalar"] = [
        {"id": int(k.id), "kaynak": k.kaynak_belge_no, "hedef": k.hedef_belge_no, "tutar": D(k.tutar)}
        for k in kap
    ]

    kaynak_veri = {}
    if d.get("kaynak_id") and d["tur"] in ("fatura", "iade", "cari", "makbuz", "gider", "gelir"):
        model = {
            "satis": SatisFaturasi, "alis": AlisFaturasi, "hizmet": HizmetFaturasi,
            "satis_iade": SatisIadeFaturasi, "alis_iade": AlisIadeFaturasi,
            "cari": CariIslem, "makbuz": KasaMakbuzu, "gider": GiderFisi, "gelir": GelirFisi,
        }[d["kaynak_tur"]]
        obj = session.get(model, int(d["kaynak_id"]))
        if obj is not None:
            kaynak_veri = _satir(obj)
            if d["tur"] == "fatura":
                d["fatura_toplam"] = D(getattr(obj, "tl_genel_toplam", 0))
                d["fatura_odenen"] = D(
                    getattr(obj, "tahsilat_tutari", None) if d["kaynak_tur"] == "satis"
                    else getattr(obj, "odeme_tutari", 0)
                )
    d["diger_odemeler"] = []
    if d["tur"] in ("fatura", "iade"):
        for x in session.scalars(select(FinansHareketi).where(
            FinansHareketi.belge_no == d["kaynak_belge"], FinansHareketi.id != h.id,
            FinansHareketi.hareket_turu.in_(
                ("FATURA TAHSİLATI", "FATURA ÖDEMESİ", "POS TAHSİLAT", "SATIŞ İADE ÖDEMESİ", "ALIŞ İADE TAHSİLATI")
            ),
        ).order_by(FinansHareketi.id)).all():
            a = session.get(FinansHesabi, int(x.hesap_id))
            d["diger_odemeler"].append(
                {"id": int(x.id), "hesap": a.hesap_adi if a else "", "tutar": D(x.tutar), "para_birimi": _pb(x)}
            )

    imza = {
        "firma": d["firma"], "tur": d["tur"], "kaynak": d["kaynak_id"], "odeme": d["odeme_id"],
        "bacaklar": [{k: v for k, v in r.items() if k not in ("hesap_adi", "isaret")} for r in d["bacaklar"]],
        "kaynak_veri": kaynak_veri, "kapatmalar": d["kapatmalar"],
    }
    d["surum"] = hashlib.sha256(json.dumps(imza, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    return d


def getir(hareket_id: int) -> dict:
    with get_session() as session:
        return coz(session, int(hareket_id))


def _dogrula(session, beklenen: dict) -> dict:
    if firma_kimligi(session) != beklenen.get("firma"):
        raise ValueError("Aktif firma değişti. Evrakı yeniden açın.")
    d = coz(session, int(beklenen["id"]), kilitle=True)
    if (
        d["belge_no"] != beklenen.get("belge_no")
        or d["hareket_turu"] != beklenen.get("hareket_turu")
        or d["surum"] != beklenen.get("surum")
    ):
        raise ValueError(
            f"{beklenen.get('belge_no')} evrakı açıldıktan sonra değiştirilmiş. "
            "İşlem yapılmadı; evrakı yeniden açıp güncel bilgileri kontrol edin."
        )
    if d["tur"] == "eksik":
        raise ValueError(d["hata"])
    from database.kredi_erisim_service import hareketten_coz

    if hareketten_coz(int(beklenen["id"]), session):
        raise ValueError("Krediye bağlı kasa hareketi yalnız bağlı kredi ödemesi üzerinden değiştirilir.")
    return d


def _hesap(session, hesap_id, pb=None, tur=None, *, mevcut_id=None):
    a = session.get(FinansHesabi, int(hesap_id)) if hesap_id else None
    if a is None:
        raise ValueError("Geçerli bir kasa/banka hesabı seçin.")
    if not a.aktif and (mevcut_id is None or int(a.id) != int(mevcut_id)):
        raise ValueError(f"{a.hesap_adi} hesabı pasif.")
    if pb and _pb(a) != pb:
        raise ValueError(f"{a.hesap_adi} hesabının para birimi {_pb(a)}; bu evrak {pb} olmalıdır.")
    at = (a.hesap_turu or "").upper()
    if tur == "KASA" and at != "KASA":
        raise ValueError(f"{a.hesap_adi} bir kasa değil.")
    if tur == "BANKA" and at not in ("BANKA", "KREDİ KARTI"):
        raise ValueError(f"{a.hesap_adi} bir banka hesabı değil.")
    if tur is None and at not in ("KASA", "BANKA"):
        raise ValueError("Nakit veya banka hesabı seçin. Kart ödemeleri kaynak evrakından değiştirilir.")
    if tur is None and (a.alt_hesap_turu or "").upper() in ("POS", "KREDI_KARTI"):
        raise ValueError("POS/kart ödemeleri kaynak evrakından değiştirilir.")
    return a


def _kilitler(session, d, yeni_tarih=None):
    from database.muhasebe_service import kapali_donem_zorunlu_degil

    tarihler = {b["tarih"] for b in d["bacaklar"]}
    if yeni_tarih:
        tarihler.add(yeni_tarih)
    for t in sorted(tarihler):
        kapali_donem_zorunlu_degil(session, t, d["belge_no"])

    if d["tur"] in ("fatura", "iade", "cari"):
        a = session.get(FinansHesabi, int(d["hesap_id"]))
        if a is not None and (
            (a.hesap_turu or "").upper() == "KREDİ KARTI"
            or (a.alt_hesap_turu or "").upper() in ("POS", "KREDI_KARTI")
        ):
            raise ValueError(
                f"{d['belge_no']} POS/kredi kartı hareketidir. Kaynak fatura veya kart evrakından değiştirin."
            )

    from database.models.devir import DevirEslesme

    if _var(session, DevirEslesme):
        ids = [str(b["id"]) for b in d["bacaklar"]]
        devir = session.scalar(select(DevirEslesme.id).where(
            DevirEslesme.kaynak_tip.in_(("finans_hareketi", "finans_hareketleri", "FinansHareketi")),
            DevirEslesme.kaynak_id.in_(ids),
            DevirEslesme.durum == "YAZILDI",
        ).limit(1))
        if devir:
            raise ValueError(f"{d['belge_no']} sonraki döneme devredilmiş. Önce ilgili devri geri alın.")


def _bakiyeler(session, ids):
    from database.finans_service import FinansService

    sonuc = {}
    for aid in sorted(set(int(i) for i in ids)):
        a = session.scalar(select(FinansHesabi).where(FinansHesabi.id == aid).with_for_update())
        if a is None:
            continue
        toplam = D(a.acilis_bakiyesi)
        hareketler = session.execute(select(FinansHareketi.hareket_turu, FinansHareketi.tutar).where(
            FinansHareketi.hesap_id == aid)).all()
        evo = FinansService.evo_yonlu_kart_hesap_mi(
            a, hareket_turlari=[(t or "").strip().upper() for t, _ in hareketler]
        )
        for t, tutar in hareketler:
            toplam += D(tutar) * FinansService.defter_isareti(t, aid, evo_yonlu=evo)
        sonuc[aid] = (toplam, (a.hesap_turu or "").upper(), a.hesap_adi)
    return sonuc


def _bakiye_dogrula(session, once):
    session.flush()
    sonra = _bakiyeler(session, once.keys())
    for aid, (b, tur, ad) in sonra.items():
        if tur == "KASA" and b < 0 and b < once[aid][0]:
            raise ValueError(f"{ad} bakiyesi yetersiz. İşlem sonrası bakiye {b:.2f} olurdu; değişiklik yapılmadı.")


def _finans_yaz(h, *, tarih, tutar, hesap, aciklama=None, aciklama_var=False):
    h.tarih = tarih
    h.hesap_id = int(hesap.id)
    if K(h.tutar) != K(tutar):
        h.tutar = K(tutar)
        pb = _pb(h)
        kur = Decimal("1") if pb == "TRY" else D(h.kur)
        if kur <= 0:
            raise ValueError("Kayıtlı kur bulunamadı; tutar değiştirilemez.")
        h.tl_karsiligi = K(K(tutar) * kur)
    if aciklama_var:
        h.aciklama = aciklama or None


def _fatura_model(kt):
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.alis_iade_faturasi import AlisIadeFaturasi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi

    return {
        "satis": SatisFaturasi, "alis": AlisFaturasi, "hizmet": HizmetFaturasi,
        "satis_iade": SatisIadeFaturasi, "alis_iade": AlisIadeFaturasi,
    }[kt]


def _muhasebe(session, d, *, sil=False, neden=""):
    from database.muhasebe_entegrasyon import muhasebe_hook

    t = d["tur"]
    if t == "transfer":
        from database.finans_evrak_kimligi import kimlik_al

        if sil:
            k = session.scalar(select(FinansEvrakKimligi).where(
                FinansEvrakKimligi.evrak_turu == "kasa_banka_virman",
                FinansEvrakKimligi.belge_no == d["belge_no"]))
            if k is not None:
                muhasebe_hook("iptal_kaynak", "kasa_banka_virman", int(k.id), neden, session=session)
        else:
            kid = kimlik_al(session, "kasa_banka_virman", d["belge_no"])
            muhasebe_hook("kasa_banka_virman_fisi", kid, yeniden=True, session=session)
    elif t == "fatura":
        fn = {"satis": "satis_faturasi_fisi", "alis": "alis_faturasi_fisi",
              "hizmet": "hizmet_faturasi_fisi"}[d["kaynak_tur"]]
        muhasebe_hook(fn, int(d["kaynak_id"]), yeniden=True, session=session)
    elif t == "iade":
        fn = "satis_iade_fisi" if d["kaynak_tur"] == "satis_iade" else "alis_iade_fisi"
        muhasebe_hook(fn, int(d["kaynak_id"]), yeniden=True, session=session)
    elif t == "cari":
        from database.models.cari import CariIslem

        ci = session.get(CariIslem, int(d["kaynak_id"]))
        k = session.scalar(select(FinansEvrakKimligi).where(
            FinansEvrakKimligi.cari_islem_id == int(d["kaynak_id"])))
        if k is None and ci is not None:
            from database.cari_service import CariService

            k = CariService._eski_tahsilat_odeme_kimligi(session, ci)
        if k is not None:
            if sil:
                muhasebe_hook(f"{k.evrak_turu}_iptal", int(k.id), neden, session=session)
                k.cari_islem_id = None
            else:
                muhasebe_hook(f"{k.evrak_turu}_fisi", int(k.id), yeniden=True, session=session)


def _bagimsiz_muhasebe_kontrol(session, d):
    from database.models.genel_muhasebe import MuhasebeFisi

    if d["tur"] not in ("aktarim", "bagimsiz"):
        return
    fis = session.scalar(select(MuhasebeFisi).where(
        MuhasebeFisi.belge_no == d["belge_no"], MuhasebeFisi.durum != "İptal").limit(1))
    if fis is not None:
        raise ValueError(
            f"{d['belge_no']} muhasebe fişine ({fis.fis_no}) bağlı. "
            "Önce Muhasebe ekranından bu fişin muhasebeleştirmesini geri alın."
        )


def _cari_geri_al(session, ci, neden):
    from database.acik_kalem_service import AcikKalemService
    from database.cari_service import CariService
    from database.models.cari import CariIslem, CariKapatma, SatisHareketi

    tutar = D(ci.borc) + D(ci.alacak)
    # Bu ödemeden doğan avans başka belgede kullanıldıysa sessizce çözme.
    avanslar = list(session.scalars(select(SatisHareketi).where(
        SatisHareketi.cari_id == ci.cari_id, SatisHareketi.belge_no == ci.belge_no)).all())
    for a in avanslar:
        kullanim = list(session.scalars(select(CariKapatma).where(
            CariKapatma.kaynak_hareket_id == a.id,
            CariKapatma.kaynak_belge_no != ci.belge_no,
            CariKapatma.iptal.is_(False))).all())
        if kullanim:
            belgeler = ", ".join(sorted({k.hedef_belge_no or str(k.hedef_hareket_id) for k in kullanim}))
            raise ValueError(
                f"{ci.belge_no} avansı başka belgelerde kullanılmış ({belgeler}). "
                "Önce bu kapamaları Kapatma Detayı ekranından kaldırın."
            )
    borc_kalemleri = [a for a in avanslar if D(a.satis_tutari) > 0]
    if ci.islem_turu in ("Ödeme", "Alış İade Tahsilatı") and borc_kalemleri:
        for a in borc_kalemleri:
            AcikKalemService.kalem_kaldir(session, a, neden=neden)
            session.delete(a)
        session.flush()
    elif AcikKalemService.belge_kayitli_mi(session, ci.cari_id, ci.belge_no):
        AcikKalemService.belge_geri_al(session, ci.cari_id, ci.belge_no, tutar)
    elif ci.islem_turu in ("Tahsilat", "Ödeme"):
        CariService._aciklara_geri_al(session, ci.cari_id, tutar, ci.belge_no)
    else:
        raise ValueError(f"{ci.belge_no} cari etkisinin kapama kaydı bulunamadı; işlem yapılmadı.")
    session.flush()


def _dagitim(session, cari_id, belge_no):
    from database.models.cari import CariKapatma

    return [
        (int(k.hedef_hareket_id), D(k.tutar))
        for k in session.scalars(select(CariKapatma).where(
            CariKapatma.cari_id == int(cari_id),
            CariKapatma.kaynak_belge_no == belge_no,
            CariKapatma.iptal.is_(False),
        ).order_by(CariKapatma.id)).all()
    ]


def _dagitimi_sinirla(dagitim, tutar):
    kalan = D(tutar)
    sonuc = []
    for hid, t in dagitim:
        pay = min(kalan, D(t))
        if pay > 0:
            sonuc.append((hid, pay))
            kalan -= pay
    return sonuc


def _yontem(hesap, *, giris=False):
    if (hesap.hesap_turu or "").upper() == "KASA":
        return "NAKİT / KASA" if giris else "KASA ÖDEME"
    return "HAVALE / EFT"


def _acik_kalem(session, f):
    from database.models.cari import SatisHareketi

    no = getattr(f, "fatura_no", None) or getattr(f, "iade_no", None)
    return _tek(list(session.scalars(select(SatisHareketi).where(
        SatisHareketi.belge_no == no, SatisHareketi.cari_id == f.cari_id)).all()), no, "cari açık kalem")


def _fatura_degistir(session, d, h, tarih, yeni, hesap, aciklama, aciklama_var, sil):
    from database.models.cari import CariIslem
    from database.models.satis_faturasi import SatisFaturasiTahsilati
    from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeOdemesi
    from database.finans_service import FinansService

    kt = d["kaynak_tur"]
    model = _fatura_model(kt)
    f = session.scalar(select(model).where(model.id == int(d["kaynak_id"])).with_for_update()
                       .execution_options(populate_existing=True))
    if f is None or (f.durum or "") in ("İPTAL", "IPTAL"):
        raise ValueError("Kaynak fatura bulunamadı veya iptal edilmiş.")
    eski = K(h.tutar)
    yeni = SIFIR if sil else K(yeni)
    fark = yeni - eski
    mali = fark != 0 or (not sil and (tarih != h.tarih or int(hesap.id) != int(h.hesap_id)))

    if not mali:
        if aciklama_var:
            h.aciklama = aciklama or None
            if kt == "satis" and d.get("odeme_id"):
                session.get(SatisFaturasiTahsilati, int(d["odeme_id"])).aciklama = aciklama or None
        return

    if _pb(h) != "TRY" or _pb(f) != "TRY":
        raise ValueError(
            "Dövizli fatura ödemesinin tutarı, tarihi ve hesabı kaynak faturadaki kur ve kapama "
            "kurallarıyla değiştirilir. Kaynak Faturayı Aç ile devam edin."
        )
    if kt in ("satis", "alis") and not getattr(f, "onaylandi", False):
        raise ValueError("Kaynak fatura onaylı değil. Ödemeyi kaynak faturadan düzenleyin.")

    sh = _acik_kalem(session, f)
    if sh is None:
        raise ValueError(f"{d['kaynak_belge']} kaynak faturasının cari açık kalemi bulunamadı.")

    if kt == "satis":
        t = session.get(SatisFaturasiTahsilati, int(d["odeme_id"]))
        if t is None or int(t.fatura_id) != int(f.id):
            raise ValueError("Fatura tahsilat satırı değişmiş.")
        if fark < 0:
            iadeler = list(session.scalars(select(SatisIadeFaturasi).where(
                SatisIadeFaturasi.kaynak_fatura_id == f.id,
                SatisIadeFaturasi.durum != "İPTAL",
                SatisIadeFaturasi.iade_odeme_tutari > 0)).all())
            if iadeler:
                raise ValueError(
                    "Bu faturaya bağlı para iadesi var: "
                    + ", ".join(i.iade_no for i in iadeler)
                    + ". Önce ilgili para iadesini düzenleyin veya silin."
                )
        if fark > D(sh.kalan_acik_tutar):
            raise ValueError(f"Tahsilat faturanın açık tutarını aşıyor (açık {D(sh.kalan_acik_tutar):.2f}).")
        sh.kalan_acik_tutar = K(D(sh.kalan_acik_tutar) - fark)
        f.tahsilat_tutari = K(D(f.tahsilat_tutari) + fark)
        if sil:
            f.tahsilatlar.remove(t)
            session.delete(t)
            session.delete(h)
            session.flush()
        else:
            t.tutar = yeni
            t.tahsilat_tarihi = tarih
            if int(hesap.id) != int(h.hesap_id):
                t.hesap = hesap.hesap_adi
                t.odeme_sekli = _yontem(hesap, giris=True)
            if aciklama_var:
                t.aciklama = aciklama or None
            _finans_yaz(h, tarih=tarih, tutar=yeni, hesap=hesap, aciklama=aciklama, aciklama_var=aciklama_var)
        session.flush()
        kalanlar = list(session.scalars(select(SatisFaturasiTahsilati).where(
            SatisFaturasiTahsilati.fatura_id == f.id).order_by(SatisFaturasiTahsilati.id)).all())
        if kalanlar:
            f.tahsilat_sekli = kalanlar[0].odeme_sekli
            f.tahsilat_hesabi = kalanlar[0].hesap
        else:
            f.tahsilat_sekli = None
            f.tahsilat_hesabi = None
        f.row_version = int(f.row_version or 1) + 1
        return

    if kt in ("alis", "hizmet"):
        gelir = kt == "hizmet" and f.fatura_turu == "GELIR"
        if gelir:
            isaret = Decimal("1") if D(sh.satis_tutari) >= 0 else Decimal("-1")
            acik = abs(D(sh.kalan_acik_tutar))
            if fark > acik:
                raise ValueError(f"Tahsilat faturanın açık tutarını aşıyor (açık {acik:.2f}).")
            sh.kalan_acik_tutar = K(isaret * (acik - fark))
        else:
            fzo = h.belge_no if h.belge_no.startswith("FZO-") else FinansService.fatura_odeme_cari_belge_no(f.fatura_no)
            ci = _tek(_bul(session, CariIslem, "belge_no", fzo, CariIslem.cari_id == f.cari_id), fzo, "cari ödeme")
            if ci is not None:
                if K(D(ci.borc) + D(ci.alacak)) != eski:
                    raise ValueError(f"{fzo} cari ödemesi ile kasa hareketinin tutarları farklı.")
                _cari_geri_al(session, ci, f"Kasa evrakı değişikliği {h.belge_no}")
                if sil:
                    session.delete(ci)
                else:
                    acik = abs(D(sh.kalan_acik_tutar))
                    if yeni > acik:
                        raise ValueError(f"Ödeme faturanın açık tutarını aşıyor (açık {acik:.2f}).")
                    from database.acik_kalem_service import AcikKalemService

                    sonuc = AcikKalemService.kapat(
                        session, int(f.cari_id), yeni, belge_no=fzo, kaynak_tur="ODEME",
                        tarih=tarih, dagitim=[(int(sh.id), yeni)], fifo=False,
                        dagitim_yontem="BAGLI",
                    )
                    if D(sonuc.kapanan) != yeni:
                        raise ValueError("Ödeme kaynak faturaya bağlanamadı; işlem geri alındı.")
                    ci.borc = yeni
                    ci.alacak = SIFIR
                    ci.tarih = tarih
                    ci.hesap_adi = hesap.hesap_adi
            else:
                # Eski alış: ödeme doğrudan fatura açık kaleminden düşülmüş.
                isaret = Decimal("-1") if D(sh.satis_tutari) < 0 else Decimal("1")
                acik = abs(D(sh.kalan_acik_tutar))
                if fark > acik:
                    raise ValueError(f"Ödeme faturanın açık tutarını aşıyor (açık {acik:.2f}).")
                sh.kalan_acik_tutar = K(isaret * (acik - fark))
        session.flush()
        toplam_odeme = K(D(f.odeme_tutari) + fark)
        if toplam_odeme < 0:
            raise ValueError("Faturanın ödeme toplamı kasa hareketiyle uyuşmuyor.")
        f.odeme_tutari = toplam_odeme
        if sil:
            session.delete(h)
            if toplam_odeme == 0:
                f.odeme_sekli = None
                f.odeme_hesabi = None
        else:
            if int(hesap.id) != int(h.hesap_id):
                f.odeme_sekli = _yontem(hesap, giris=gelir)
            f.odeme_hesabi = hesap.hesap_adi
            _finans_yaz(h, tarih=tarih, tutar=yeni, hesap=hesap, aciklama=aciklama, aciklama_var=aciklama_var)
        f.durum = "KAPALI" if abs(D(sh.kalan_acik_tutar)) <= Decimal("0.01") else "AÇIK"
        if hasattr(f, "row_version"):
            f.row_version = int(f.row_version or 1) + 1


def _iade_degistir(session, d, h, tarih, yeni, hesap, aciklama, aciklama_var, sil):
    from database.acik_kalem_service import AcikKalemService
    from database.models.cari import CariIslem, SatisHareketi
    from database.models.satis_iade_faturasi import SatisIadeOdemesi
    from database import satis_iade_odeme_service as ios

    kt = d["kaynak_tur"]
    model = _fatura_model(kt)
    iade = session.scalar(select(model).where(model.id == int(d["kaynak_id"])).with_for_update()
                          .execution_options(populate_existing=True))
    if iade is None or (iade.durum or "") in ("İPTAL", "IPTAL"):
        raise ValueError("Kaynak iade bulunamadı veya iptal edilmiş.")
    eski = K(h.tutar)
    yeni = SIFIR if sil else K(yeni)
    fark = yeni - eski
    if fark == 0 and not sil and tarih == h.tarih and int(hesap.id) == int(h.hesap_id):
        if aciklama_var:
            h.aciklama = aciklama or None
        return
    if _pb(h) != "TRY" or _pb(iade) != "TRY":
        raise ValueError("Dövizli para iadesi Kaynak Faturayı Aç ile kaynak iade evrakından değiştirilir.")
    toplam = K(D(iade.iade_odeme_tutari) + fark)
    if toplam < 0 or toplam > K(iade.tl_genel_toplam):
        raise ValueError("Para iadesi toplamı kaynak iade tutarıyla uyuşmuyor.")

    if kt == "satis_iade" and d.get("odeme_id"):
        r = session.get(SatisIadeOdemesi, int(d["odeme_id"]))
        ci = _tek(_bul(session, CariIslem, "belge_no", h.belge_no,
                       CariIslem.cari_id == iade.cari_id), h.belge_no, "iade cari hareketi")
        if ci is None:
            raise ValueError(f"{h.belge_no} iade ödemesinin cari hareketi bulunamadı.")
        ios._kalemleri_kaldir(session, [r], f"Para iadesi değişikliği {h.belge_no}")
        if sil:
            session.delete(ci)
            session.delete(r)
        else:
            if tarih < iade.iade_tarihi:
                raise ValueError("İade ödeme tarihi iade tarihinden önce olamaz.")
            ios._avanstan_dus(session, iade, h.belge_no, yeni, tarih)
            ci.borc, ci.tarih, ci.hesap_adi = yeni, tarih, hesap.hesap_adi
            r.tutar, r.tarih = yeni, tarih
            r.hesap_id, r.hesap_adi = int(hesap.id), hesap.hesap_adi
            r.yontem = "NAKIT" if (hesap.hesap_turu or "").upper() == "KASA" else "HAVALE"
            r.banka_durumu = None if r.yontem == "NAKIT" else ios.BANKA_TEYIT
            if aciklama_var:
                r.aciklama = aciklama or None
    elif kt == "alis_iade":
        ci = _tek(_bul(session, CariIslem, "belge_no", h.belge_no,
                       CariIslem.cari_id == iade.cari_id), h.belge_no, "iade cari hareketi")
        if ci is None:
            raise ValueError(f"{h.belge_no} iade tahsilatının cari hareketi bulunamadı.")
        _cari_geri_al(session, ci, f"İade tahsilatı değişikliği {h.belge_no}")
        if sil:
            session.delete(ci)
        else:
            ci.borc, ci.tarih, ci.hesap_adi = yeni, tarih, hesap.hesap_adi
            AcikKalemService.borc_etkisi(session, int(iade.cari_id), yeni, belge_no=h.belge_no, tarih=tarih)
    else:
        # Eski tek satırlı iade ödemesi ayrı cari kayıt yazmaz; kalan iade alacağı
        # kaynak iadenin iade_odeme_tutari alanından hesaplanır.
        if fark > 0:
            plan = ios.iade_odeme_plani_oturum(session, int(iade.id))
            if fark > D(plan["kalan"]):
                raise ValueError(f"Para iadesi kalan iade alacağını aşıyor (kalan {D(plan['kalan']):.2f}).")

    if sil:
        session.delete(h)
    else:
        _finans_yaz(h, tarih=tarih, tutar=yeni, hesap=hesap, aciklama=aciklama, aciklama_var=aciklama_var)
    iade.iade_odeme_tutari = toplam
    if sil and toplam == 0:
        iade.iade_odeme_sekli = None
        iade.iade_odeme_hesabi = None
    elif not sil and not d.get("odeme_id"):
        iade.iade_odeme_hesabi = hesap.hesap_adi
        iade.iade_odeme_sekli = _yontem(hesap, giris=kt == "alis_iade")
    session.flush()
    if kt == "satis_iade" and d.get("odeme_id"):
        ios._durum_yenile(session, iade)
    else:
        iade.durum = "KAPALI" if toplam >= K(iade.tl_genel_toplam) else "AÇIK"
    if hasattr(iade, "row_version"):
        iade.row_version = int(iade.row_version or 1) + 1


def _cari_degistir(session, d, h, tarih, yeni, hesap, aciklama, aciklama_var, sil, cari_id=None):
    from database.acik_kalem_service import AcikKalemService
    from database.cari_service import CariService
    from database.models.cari import Cari, CariIslem, CariKapatma

    ci = session.scalar(select(CariIslem).where(CariIslem.id == int(d["kaynak_id"])).with_for_update())
    if ci is None:
        raise ValueError("Cari hareket bulunamadı.")
    hedef_cari = int(cari_id or ci.cari_id)
    cari = session.get(Cari, hedef_cari)
    if cari is None or getattr(cari, "is_deleted", False):
        raise ValueError("Cari bulunamadı.")
    eski = K(h.tutar)
    yeni = SIFIR if sil else K(yeni)
    mali = sil or yeni != eski or tarih != h.tarih or int(hesap.id) != int(h.hesap_id) or hedef_cari != int(ci.cari_id)
    if not mali:
        if aciklama_var:
            h.aciklama = aciklama or None
            ci.aciklama = aciklama or None
        return
    if _pb(h) != "TRY" or _pb(ci) != "TRY":
        raise ValueError("Dövizli cari tahsilat/ödeme bu ekrandan değiştirilemez; kayıtlı kur ve döviz kapamaları korunur.")
    if K(D(ci.borc) + D(ci.alacak)) != eski:
        raise ValueError("Cari hareket ile kasa hareketinin tutarları farklı; işlem yapılmadı.")

    if sil:
        _muhasebe(session, d, sil=True, neden=f"Kasa evrakı kalıcı silindi {h.belge_no}")
        _cari_geri_al(session, ci, f"Kalıcı silme {h.belge_no}")
        session.delete(ci)
        session.delete(h)
        return

    onceki = _dagitim(session, ci.cari_id, ci.belge_no)
    _cari_geri_al(session, ci, f"Düzenleme {h.belge_no}")
    ci.cari_id = hedef_cari
    ci.tarih = tarih
    ci.hesap_adi = hesap.hesap_adi
    if ci.islem_turu == "Tahsilat":
        ci.alacak, ci.borc = yeni, SIFIR
    else:
        ci.borc, ci.alacak = yeni, SIFIR
    if aciklama_var:
        ci.aciklama = aciklama or None
    session.flush()

    dagitim = _dagitimi_sinirla(onceki, yeni) if hedef_cari == int(d["cari_id"]) else []
    # Önceki seçimli kapamalar korunur; yalnız artan tutar FIFO ile dağıtılır.
    if ci.islem_turu == "Ödeme" and (cari.cari_turu or "") != "Tedarikçi":
        AcikKalemService.borc_etkisi(session, hedef_cari, yeni, belge_no=ci.belge_no, tarih=tarih)
    else:
        CariService._alacak_uygula(
            session, hedef_cari, yeni, ci.belge_no, tarih,
            kaynak_tur="TAHSILAT" if ci.islem_turu == "Tahsilat" else "ODEME",
            dagitim=dagitim or None,
            fazla="FIFO" if (yeni > eski or hedef_cari != int(d["cari_id"])) else "AVANS",
        )
    _finans_yaz(h, tarih=tarih, tutar=yeni, hesap=hesap, aciklama=aciklama, aciklama_var=aciklama_var)


def guncelle(beklenen: dict, veriler: dict) -> dict:
    """Aynı evrakı yerinde günceller; değişiklik yoksa hiçbir kayıt yazmaz."""
    from database.access import yazma_zorunlu
    from database.islem_saati import bugun_istanbul

    yazma_zorunlu("finans_duzenleme")
    with get_session() as session:
        d = _dogrula(session, beklenen)
        if d["tur"] not in ("transfer", "aktarim", "bagimsiz", "fatura", "iade", "cari"):
            raise ValueError("Bu evrak kendi kayıtlı formundan düzenlenir.")
        h = session.get(FinansHareketi, int(d["id"]))
        tarih = tarih_ayikla(veriler.get("tarih", h.tarih))
        tutar = tutar_ayikla(veriler.get("tutar", h.tutar))
        aciklama_var = "aciklama" in veriler
        aciklama = (veriler.get("aciklama") or "").strip() if aciklama_var else (h.aciklama or "")
        if len(aciklama) > 500:
            raise ValueError("Açıklama en fazla 500 karakter olabilir.")
        aciklama_degisti = aciklama_var and aciklama != (h.aciklama or "")

        if d["tur"] == "transfer":
            cikis = session.get(FinansHareketi, int(d["bacaklar"][0]["id"]))
            giris = session.get(FinansHareketi, int(d["bacaklar"][1]["id"]))
            kaynak_id = int(veriler.get("kaynak_hesap_id") or cikis.hesap_id)
            hedef_id = int(veriler.get("hedef_hesap_id") or giris.hesap_id)
            if (
                tarih == h.tarih and tutar == K(h.tutar) and not aciklama_degisti
                and kaynak_id == int(cikis.hesap_id) and hedef_id == int(giris.hesap_id)
            ):
                return {"degisti": False, "id": int(h.id)}
            if tarih > bugun_istanbul():
                raise ValueError("İşlem tarihi gelecek olamaz.")
            _kilitler(session, d, tarih)
            tanim = TRANSFERLER[d["transfer"]]
            pb = _pb(h)
            kaynak = _hesap(session, kaynak_id, pb, tanim[2], mevcut_id=cikis.hesap_id)
            hedef = _hesap(session, hedef_id, pb, tanim[3], mevcut_id=giris.hesap_id)
            if int(kaynak.id) == int(hedef.id):
                raise ValueError("Kaynak ve hedef hesap aynı olamaz.")
            if _pb(cikis) != _pb(giris):
                raise ValueError("Farklı para birimli transferin bacakları bu ekrandan değiştirilemez.")
            once = _bakiyeler(session, [cikis.hesap_id, giris.hesap_id, kaynak.id, hedef.id])
            # Seçilen bacağın tutarı esas alınır; eşit bacaklar birlikte değişir.
            if K(cikis.tutar) != K(giris.tutar) and tutar != K(h.tutar):
                raise ValueError("Transfer bacaklarının tutarları farklı; tutar değiştirilemedi.")
            for x, a in ((cikis, kaynak), (giris, hedef)):
                yeni_tutar = tutar if tutar != K(h.tutar) else K(x.tutar)
                _finans_yaz(
                    x, tarih=tarih if tarih != h.tarih else x.tarih, tutar=yeni_tutar, hesap=a,
                    aciklama=aciklama, aciklama_var=aciklama_degisti,
                )
            session.flush()
            _bakiye_dogrula(session, once)
            if tarih != d["secili"]["tarih"] or tutar != K(d["secili"]["tutar"]) or \
                    kaynak_id != d["bacaklar"][0]["hesap_id"] or hedef_id != d["bacaklar"][1]["hesap_id"]:
                _muhasebe(session, d)
            session.flush()
            return {"degisti": True, "id": int(h.id)}

        hesap_id = int(veriler.get("hesap_id") or h.hesap_id)
        cari_id = int(veriler["cari_id"]) if veriler.get("cari_id") else d.get("cari_id")
        cari_degisti = d["tur"] == "cari" and cari_id and int(cari_id) != int(d["cari_id"])
        if tarih == h.tarih and tutar == K(h.tutar) and hesap_id == int(h.hesap_id) \
                and not aciklama_degisti and not cari_degisti:
            return {"degisti": False, "id": int(h.id)}
        if tarih > bugun_istanbul():
            raise ValueError("İşlem tarihi gelecek olamaz.")
        _kilitler(session, d, tarih)
        hesap = _hesap(session, hesap_id, _pb(h), mevcut_id=h.hesap_id)
        once = _bakiyeler(session, [h.hesap_id, hesap.id])
        mali = tarih != h.tarih or tutar != K(h.tutar) or hesap_id != int(h.hesap_id) or cari_degisti

        if d["tur"] in ("aktarim", "bagimsiz"):
            if mali:
                _bagimsiz_muhasebe_kontrol(session, d)
            if d["aktarim"] and aciklama_degisti:
                for etiket in re.findall(r"\[EVB_MUDUL_REF=\d+\]", h.aciklama or ""):
                    if etiket not in aciklama:
                        aciklama = f"{aciklama} {etiket}".strip()
            _finans_yaz(h, tarih=tarih, tutar=tutar, hesap=hesap,
                        aciklama=aciklama, aciklama_var=aciklama_degisti)
        elif d["tur"] == "fatura":
            _fatura_degistir(session, d, h, tarih, tutar, hesap, aciklama, aciklama_degisti, False)
        elif d["tur"] == "iade":
            _iade_degistir(session, d, h, tarih, tutar, hesap, aciklama, aciklama_degisti, False)
        elif d["tur"] == "cari":
            _cari_degistir(session, d, h, tarih, tutar, hesap, aciklama, aciklama_degisti, False, cari_id)
        session.flush()
        _bakiye_dogrula(session, once)
        if mali:
            _muhasebe(session, d)
        session.flush()
        return {"degisti": True, "id": int(h.id)}


def sil(beklenen: dict, *, neden: str = "Kasa evrakı kullanıcı tarafından kalıcı silindi") -> dict:
    from database.access import yazma_zorunlu
    from database.deleted_record_service import AuditDeleteService

    yazma_zorunlu("finans_duzenleme")
    yazma_zorunlu("iptal", "silme")
    AuditDeleteService.schema_hazirla()
    neden = (neden or "").strip()
    if not neden:
        raise ValueError("Silme nedeni yazın.")
    with get_session() as session:
        d = _dogrula(session, beklenen)
        if d["tur"] not in ("transfer", "aktarim", "bagimsiz", "fatura", "iade", "cari"):
            raise ValueError("Bu evrak kendi kayıtlı formundan silinir.")
        _kilitler(session, d)
        h = session.get(FinansHareketi, int(d["id"]))
        once = _bakiyeler(session, [b["hesap_id"] for b in d["bacaklar"]])
        hesap = session.get(FinansHesabi, int(h.hesap_id))
        if d["tur"] == "transfer":
            _muhasebe(session, d, sil=True, neden=neden)
            for b in d["bacaklar"]:
                session.delete(session.get(FinansHareketi, int(b["id"])))
        elif d["tur"] in ("aktarim", "bagimsiz"):
            _bagimsiz_muhasebe_kontrol(session, d)
            session.delete(h)
        elif d["tur"] == "fatura":
            _fatura_degistir(session, d, h, h.tarih, SIFIR, hesap, None, False, True)
        elif d["tur"] == "iade":
            _iade_degistir(session, d, h, h.tarih, SIFIR, hesap, None, False, True)
        elif d["tur"] == "cari":
            _cari_degistir(session, d, h, h.tarih, SIFIR, hesap, None, False, True)
        session.flush()
        _bakiye_dogrula(session, once)
        if d["tur"] in ("fatura", "iade"):
            _muhasebe(session, d)

        if d["aktarim"]:
            from database.evo_belge_engel_service import evo_belge_engel_yaz

            evo_belge_engel_yaz(session, belge_no=d["belge_no"], belge_turu=d["hareket_turu"], neden=neden)
        elif d["tur"] in ("transfer", "cari", "bagimsiz"):
            from database.gider_kart_odeme_service import _belge_no_rezerve_et

            _belge_no_rezerve_et(session, d["belge_no"], evrak_turu="KASA", neden=neden)
        if d["tur"] in ("transfer", "cari", "aktarim", "bagimsiz"):
            from database.odeme_sozu_service import OdemeSozuService

            OdemeSozuService.evrak_baglantilarini_iptal(session, d["belge_no"], neden=neden)
        AuditDeleteService.log_cancel_snapshot(
            "kasa_evrak", d["belge_no"], reason=neden, note="Kasa evrakı kalıcı silindi",
            snapshot={"entity": json.loads(json.dumps(d["secili"], default=str)),
                      "related": json.loads(json.dumps(d["bacaklar"], default=str))},
            record_code=d["belge_no"], amount=D(d["secili"]["tutar"]),
            module="finans", session=session,
        )
        session.flush()
        return {"silindi": True, "belge_no": d["belge_no"]}


def secenekler() -> dict:
    from database.models.cari import Cari

    with get_session() as session:
        hesaplar = [
            {"id": int(a.id), "ad": a.hesap_adi, "tur": (a.hesap_turu or "").upper(),
             "pb": _pb(a), "aktif": bool(a.aktif), "alt": (a.alt_hesap_turu or "").upper()}
            for a in session.scalars(select(FinansHesabi).order_by(FinansHesabi.hesap_adi)).all()
        ]
        cariler = [
            {"id": int(c.id), "ad": f"{c.cari_kodu} — {c.unvan}"}
            for c in session.scalars(select(Cari).where(Cari.is_deleted.is_(False)).order_by(Cari.unvan)).all()
        ]
        return {"hesaplar": hesaplar, "cariler": cariler}
