"""Kayıtlı faturalarda satır kimliğine dayalı fark düzeltmesi.

Alış, onaylı satış ve iade faturaları masaüstü, hızlı satış ve mobil/API yollarından bu
servisle düzeltilir. Değişmeyen satırların stok, lot, maliyet ve belge bağlantıları korunur;
cari etki yalnız eski-yeni toplam farkı kadar güncellenir. Belgenin onay durumu değişmez.

Sözleşme (satır):
- ``satir_id`` (satışta ``lot_satir_id``): kayıtlı satırın kalıcı kimliği.
- ``satir_uid``: yeni satırın form boyunca sabit geçici kimliği.
- Gönderilmeyen alan kayıtlı değerini korur.
Sözleşme (başlık):
- ``silinen_satirlar``: açıkça kaldırılan satır kimlikleri. Liste verildiğinde gönderilmeyen
  diğer satırlar korunur.
- ``_guncelleme_kimligi``: tekrar denemede aynı düzeltmenin ikinci kez uygulanmasını önler.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from types import SimpleNamespace

from sqlalchemy import delete, func, inspect as sa_inspect, select, update
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu

log = logging.getLogger(__name__)

ALIS, SATIS, SATIS_IADE, ALIS_IADE = "alis_faturasi", "satis_faturasi", "satis_iade", "alis_iade"
ISLEM = "SATIR_DUZELTME"
SIFIR = Decimal("0")
DORT = Decimal("0.0001")
IKI = Decimal("0.01")
MALI = ("birim_fiyat", "iskonto_orani", "iskonto_orani_2", "iskonto_orani_3", "kdv_orani", "fiyat_kdv_dahil")
BAGLAR = ("irsaliye_satiri_id", "siparis_satiri_id", "konsinye_teslim_satiri_id", "kaynak_fatura_satiri_id")
ETIKET = {
    "urun_kodu": "Ürün", "miktar": "Miktar", "birim": "Birim", "birim_fiyat": "Birim fiyat",
    "iskonto_orani": "İskonto", "iskonto_orani_2": "İskonto 2", "iskonto_orani_3": "İskonto 3",
    "kdv_orani": "KDV", "fiyat_kdv_dahil": "KDV dahil fiyat", "lot_no": "Lot", "depo": "Depo",
}


class DuzeltmeHatasi(ValueError):
    """Tek bir satıra veya alana ait, uygulanabilir düzeltme yolu içeren hata."""

    def __init__(self, mesaj, satir=None, alan=None, bagli=None):
        super().__init__(mesaj)
        self.satir, self.alan, self.bagli_belgeler = satir, alan, list(bagli or [])


# ---------------------------------------------------------------- yardımcılar

def _d(v) -> Decimal:
    if v is None or v == "":
        return SIFIR
    if isinstance(v, Decimal):
        return v
    s = str(v).strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return SIFIR


def q(v) -> Decimal:
    return _d(v).quantize(DORT, rounding=ROUND_HALF_UP)


def k2(v) -> Decimal:
    return _d(v).quantize(IKI, rounding=ROUND_HALF_UP)


def _m(v) -> str:
    s = f"{_d(v):f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return (s or "0").replace(".", ",")


def _t(v) -> str:
    return str(v or "").strip()


def _id(v):
    if v in (None, "", 0, "0"):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise DuzeltmeHatasi(f"Geçersiz kayıt kimliği: {v}") from None


def _sayi(v, alan, minimum=SIFIR, azami=None) -> Decimal:
    from database.satis_siparisi_service import decimal

    d = decimal(v, alan, minimum)
    if not d.is_finite():
        raise ValueError(f"{alan} geçerli bir sayı olmalıdır.")
    if azami is not None and d > azami:
        raise ValueError(f"{alan} {azami} değerinden büyük olamaz.")
    return d


def _birim_esit(a, b) -> bool:
    from database.stok_service import birim_anahtari

    return birim_anahtari(a or "Adet") == birim_anahtari(b or "Adet")


def _hizmet(x) -> bool:
    al = x.get if isinstance(x, dict) else (lambda a, d=None: getattr(x, a, d))
    return bool(al("hizmet_satiri", False) or al("hizmet_id", None))


def _pb(f) -> str:
    pb = (getattr(f, "para_birimi", None) or "TRY").upper()
    return "TRY" if pb == "TL" else pb


def _tablo_var(session, ad) -> bool:
    c = session.info.setdefault("_duzeltme_tablolar", {})
    if ad not in c:
        c[ad] = sa_inspect(session.connection()).has_table(ad)
    return c[ad]


def _kilitli(session, model, kimlik):
    from database.ortak_islem import kaynak_kilitle

    return kaynak_kilitle(session, model, kimlik)


def _kart(session, kod):
    kod = _t(kod)
    if not kod:
        return None
    return session.scalar(select(StokKarti).where(StokKarti.stok_kodu == kod)
                          .options(selectinload(StokKarti.birimler)))


def _depo(session, ad):
    depo = session.scalar(select(Depo).where(Depo.ad == (ad or "ANA DEPO")))
    if depo is None:
        raise DuzeltmeHatasi(f"Depo: {ad} deposu bulunamadı. Listeden geçerli bir depo seçin.", alan="depo")
    return depo


def _donem(session, *tarihler):
    from database.muhasebe_service import kapali_donem_mi

    for t in {t for t in tarihler if t}:
        if kapali_donem_mi(session, t):
            raise DuzeltmeHatasi(
                f"Belge tarihi {t:%d.%m.%Y} kapalı (kilitli) bir döneme düşüyor; bu belgede düzeltme "
                "kaydedilmedi. Dönemi yetkili kullanıcıyla açın veya farkı açık dönemde ayrı bir "
                "iade/düzeltme belgesiyle kaydedin.", alan="tarih")


def _carpan(session, satir, kart=None) -> Decimal:
    from database.stok_service import StokService

    c = _d(getattr(satir, "birim_carpani", None))
    if c > 0:
        return c
    if _hizmet(satir):
        return Decimal("1")
    kart = kart or _kart(session, satir.urun_kodu)
    if kart is None:
        return Decimal("1")
    return _d(StokService.birim_carpani_kesin(kart, satir.birim or kart.birim or "Adet"))


def _yeni_carpan(kart, birim, hizmet=False) -> Decimal:
    from database.stok_service import StokService

    if hizmet or kart is None:
        return Decimal("1")
    return _d(StokService.birim_carpani_kesin(kart, birim or kart.birim or "Adet"))


def _parcalar(metin):
    sonuc = []
    for p in (metin or "").split(","):
        if ":" not in p:
            continue
        no, m = p.rsplit(":", 1)
        try:
            sonuc.append((no.strip(), q(Decimal(m.strip()))))
        except InvalidOperation:
            continue
    return sonuc


def _cikis_metni(session, hareketler) -> str:
    from database.satis_lot_service import _cikis_metni as cm

    gruplar: dict[int, Decimal] = {}
    for h in hareketler:
        gruplar[h.lot_id] = gruplar.get(h.lot_id, SIFIR) + _d(h.miktar)
    liste = []
    for lid, m in gruplar.items():
        lot = session.get(StokLotu, lid) if lid else None
        liste.append((lot.lot_no if lot else "?", m))
    return cm(liste)


def _ort_maliyet(hareketler) -> Decimal:
    top = sum((_d(h.miktar) for h in hareketler), SIFIR)
    if top <= 0:
        return SIFIR
    return q(sum((_d(h.miktar) * _d(h.birim_maliyet) for h in hareketler), SIFIR) / top)


def _lot_silinebilir(session, lot) -> bool:
    from database import satis_lot_service as sls
    from sqlalchemy import text

    session.flush()
    if session.scalar(select(StokHareketi.id).where(StokHareketi.lot_id == lot.id).limit(1)):
        return False
    if not sls.lot_silinebilir(session, lot.id):
        return False
    for tablo, kolon in (("stok_lot_barkodlari", "lot_id"), ("stok_etiket_is_satirlari", "lot_id"),
                         ("alis_iade_faturasi_satirlari", "kaynak_lot_id"),
                         ("alis_iade_kaynak_dagilimlari", "lot_id")):
        if _tablo_var(session, tablo) and session.execute(
                text(f"SELECT 1 FROM {tablo} WHERE {kolon} = :i LIMIT 1"), {"i": int(lot.id)}).first():
            return False
    from database.database import Base

    for t in Base.metadata.tables.values():
        for fk in t.foreign_keys:
            if fk.target_fullname == "stok_lotlari.id" and t.name != "stok_hareketleri":
                if _tablo_var(session, t.name) and session.execute(
                        select(fk.parent).where(fk.parent == lot.id).limit(1)).first():
                    return False
    return True


def _lotu_bosalt(session, lot):
    if lot is not None and _d(lot.kalan_miktar) == 0 and _lot_silinebilir(session, lot):
        session.delete(lot)
        session.flush()


# ---------------------------------------------------------------- satır farkı

def satir_kimligi(v):
    return _id(v.get("satir_id") or v.get("lot_satir_id"))


def bos_satir(v) -> bool:
    return (isinstance(v, dict) and not _t(v.get("urun_kodu")) and not _t(v.get("urun_adi"))
            and not v.get("hizmet_id") and not satir_kimligi(v))


def _ozet_satir(s) -> dict:
    d = {"satir_id": int(s.id) if s.id else None, "urun_kodu": s.urun_kodu, "urun_adi": s.urun_adi,
         "miktar": _m(s.miktar), "birim": s.birim}
    for a in MALI:
        if hasattr(s, a):
            v = getattr(s, a)
            d[a] = bool(v) if a == "fiyat_kdv_dahil" else _m(v)
    for a in ("lot_girisi", "lot_cikisi", "lot_no"):
        if getattr(s, a, None):
            d["lot"] = getattr(s, a)
            break
    return d


class Fark:
    def __init__(self, sira, eski, veri):
        self.sira, self.eski, self.veri = sira, eski, veri
        self.satir = eski
        self.once = _ozet_satir(eski) if eski is not None else None
        self.degisen: dict = {}
        self.yeni: dict = {}
        self.fiziksel = False
        self.yeniden = False  # ürün/kaynak/depo değişti: eski zincir çözülür, yenisi kurulur
        self.mali = False
        self.bilgi: dict = {}
        self.uid = _t((veri or {}).get("satir_uid")) or None

    @property
    def tur(self):
        if self.eski is None:
            return "yeni"
        if self.veri is None:
            return "kaldirilan"
        return "degisen" if (self.degisen or self.fiziksel or self.bilgi) else "ayni"

    @property
    def ad(self):
        k = (self.veri or {}).get("urun_kodu") or getattr(self.eski, "urun_kodu", "")
        a = (self.veri or {}).get("urun_adi") or getattr(self.eski, "urun_adi", "")
        bas = f"{self.sira + 1}. satır" if self.sira is not None else "Kaldırılan satır"
        return f"{bas} ({a or k} / {k})" if a and a != k else f"{bas} ({k})"


@contextmanager
def _satirda(f: Fark, alan=None):
    from database.satis_lot_service import LotHatasi

    try:
        yield
    except LotHatasi as h:
        raise LotHatasi(f"{f.ad}: {h}", f.sira) from h
    except DuzeltmeHatasi as h:
        if getattr(h, "_etiketli", False):
            raise
        yeni = DuzeltmeHatasi(f"{f.ad}: {h}", f.sira, h.alan or alan, h.bagli_belgeler)
        yeni._etiketli = True
        raise yeni from h
    except ValueError as h:
        if type(h) is not ValueError and not isinstance(h, PermissionError):
            # Birim tanımı gibi özel hata sınıfları kendi arayüz yönlendirmesini korur.
            if h.args and isinstance(h.args[0], str) and not h.args[0].startswith(f.ad):
                h.args = (f"{f.ad}: {h.args[0]}", *h.args[1:])
            raise
        yeni = DuzeltmeHatasi(f"{f.ad}: {h}", f.sira, alan)
        yeni._etiketli = True
        raise yeni from h


def eslestir(mevcut, gelen, veriler) -> list[Fark]:
    """Kayıtlı ve gönderilen satırları kalıcı kimlikle eşler."""
    mevcut = sorted(mevcut, key=lambda s: int(s.id))
    harita = {int(s.id): s for s in mevcut}
    gelen = [(i, v) for i, v in enumerate(gelen or []) if not bos_satir(v)]
    kimlikli = any(satir_kimligi(v) for _, v in gelen) or "silinen_satirlar" in veriler
    eslesme: dict[int, object] = {}
    kullanilan: set[int] = set()
    uidler = set()
    for i, v in gelen:
        uid = _t(v.get("satir_uid"))
        if uid:
            if uid in uidler:
                raise DuzeltmeHatasi(f"{i + 1}. satır: aynı geçici satır kimliği iki kez gönderildi.", i)
            uidler.add(uid)
        sid = satir_kimligi(v)
        if sid is None:
            continue
        if sid not in harita or sid in kullanilan:
            raise DuzeltmeHatasi(
                f"{i + 1}. satır: satır kimliği bu faturaya ait değil veya iki kez kullanılmış. "
                "Faturayı yeniden açın.", i)
        kullanilan.add(sid)
        eslesme[i] = harita[sid]

    if not kimlikli:
        # Kimlik göndermeyen eski istemciler: önce birebir aynı, sonra aynı ürünlü satırlar.
        def _esle(kosul):
            for i, v in gelen:
                if i in eslesme:
                    continue
                for s in mevcut:
                    if int(s.id) not in kullanilan and kosul(s, v):
                        eslesme[i] = s
                        kullanilan.add(int(s.id))
                        break

        ayni_kod = lambda s, v: _t(s.urun_kodu) == _t(v.get("urun_kodu"))
        _esle(lambda s, v: ayni_kod(s, v) and q(s.miktar) == q(v.get("miktar"))
              and ("birim_fiyat" not in v or q(s.birim_fiyat) == q(v.get("birim_fiyat"))))
        _esle(lambda s, v: ayni_kod(s, v) and q(s.miktar) == q(v.get("miktar")))
        _esle(ayni_kod)
        if len(gelen) == len(mevcut):
            for (i, v), s in zip(gelen, mevcut):
                if i not in eslesme and int(s.id) not in kullanilan:
                    eslesme[i] = s
                    kullanilan.add(int(s.id))

    if "silinen_satirlar" in veriler:
        silinen = {_id(x) for x in (veriler.get("silinen_satirlar") or [])} - {None}
        for sid in silinen:
            if sid not in harita:
                raise DuzeltmeHatasi("Silinmek istenen satır bu faturada bulunamadı. Faturayı yeniden açın.")
            if sid in kullanilan:
                raise DuzeltmeHatasi("Aynı satır hem güncellenmek hem silinmek isteniyor.")
    elif kimlikli and not veriler.get("_lot_istemci"):
        silinen = set()  # açık silme niyeti yok: eksik satır korunur
    else:
        silinen = set(harita) - kullanilan

    plan = [Fark(i, eslesme.get(i), dict(v)) for i, v in gelen]
    plan += [Fark(None, s, None) for s in mevcut if int(s.id) in silinen]
    if not any(f.veri is not None for f in plan) and len(silinen) >= len(mevcut):
        raise DuzeltmeHatasi("En az bir fatura satırı kalmalıdır.")
    return plan


def _fiyat(belge, v, eski, tur):
    """(TL birim fiyat, döviz birim fiyat)."""
    pb, kur = _pb(belge), _d(getattr(belge, "kur", 1)) or Decimal("1")
    ham = v.get("birim_fiyat", v.get("birim_alis_fiyati", v.get("birim_satis_fiyati")))
    if pb == "TRY":
        if ham is None and eski is not None:
            return _d(eski.birim_fiyat), SIFIR
        return _sayi(ham if ham is not None else 0, "Birim fiyat"), SIFIR
    from database.doviz_service import DovizService

    dv = v.get("birim_fiyat_doviz")
    if eski is not None and ham is None and dv in (None, ""):
        return _d(eski.birim_fiyat), _d(eski.birim_fiyat_doviz)
    if tur in (SATIS, SATIS_IADE, ALIS_IADE) and v.get("tl_esas") and ham is not None:
        tl = _sayi(ham, "Birim fiyat")
        if eski is not None and q(tl) == q(eski.birim_fiyat):
            return _d(eski.birim_fiyat), _d(eski.birim_fiyat_doviz)
        return tl, q(tl / kur)
    dv = _sayi(dv or ham or 0, "Birim fiyat")
    if eski is not None and q(dv) == q(eski.birim_fiyat_doviz) and dv > 0:
        return _d(eski.birim_fiyat), _d(eski.birim_fiyat_doviz)
    if dv > 0:
        return DovizService.dovizden_tle(dv, kur, DORT), dv
    return _sayi(ham or 0, "Birim fiyat"), SIFIR


def cozumle(session, tur, belge, model, plan, *, depo_degisti=False, kdv_vars=20):
    kolonlar = model.__table__.c
    for f in plan:
        if f.veri is None:
            f.fiziksel = f.yeniden = True
            continue
        with _satirda(f):
            v, s = f.veri, f.eski

            def al(a, vars_=None):
                if a in v and (v[a] is not None or s is None):
                    return v[a]
                return getattr(s, a, vars_) if s is not None else vars_

            y = {"urun_kodu": _t(al("urun_kodu"))}
            if "hizmet_satiri" in kolonlar:
                y["hizmet_id"] = _id(v["hizmet_id"]) if "hizmet_id" in v else _id(getattr(s, "hizmet_id", None))
                y["hizmet_satiri"] = bool(al("hizmet_satiri", False) or y["hizmet_id"])
            hizmet = bool(y.get("hizmet_satiri"))
            if not y["urun_kodu"]:
                raise DuzeltmeHatasi("Ürün kodu boş. Satır için listeden ürün seçin.", alan="urun_kodu")
            urun_degisti = s is None or y["urun_kodu"] != _t(s.urun_kodu)
            kart = _kart(session, y["urun_kodu"])
            f.kart = kart
            if urun_degisti and kart is None and not hizmet:
                raise DuzeltmeHatasi(f"{y['urun_kodu']} kodlu ürünün stok kartı yok. Geçerli bir stok kartı seçin.",
                                     alan="urun_kodu")
            y["urun_adi"] = _t(al("urun_adi")) or (kart.stok_adi if kart is not None else y["urun_kodu"])
            y["miktar"] = _sayi(al("miktar"), "Miktar", DORT)
            y["birim"] = _t(al("birim")) or ((kart.birim if kart is not None else None) or "Adet")
            y["birim_fiyat"], y["birim_fiyat_doviz"] = _fiyat(belge, v, s, tur)
            for a in ("iskonto_orani", "iskonto_orani_2", "iskonto_orani_3", "kdv_orani"):
                if a in kolonlar:
                    ham = al(a, kdv_vars if a == "kdv_orani" else 0)
                    y[a] = _sayi(ham if ham not in (None, "") else 0, ETIKET[a], SIFIR, Decimal("100"))
            y["fiyat_kdv_dahil"] = bool(al("fiyat_kdv_dahil", False))
            for a in BAGLAR:
                if a in kolonlar:
                    y[a] = _id(v[a]) if a in v else _id(getattr(s, a, None))
            f.yeni = y
            if s is None:
                f.fiziksel = f.mali = True
                continue
            birim_degisti = not _birim_esit(y["birim"], s.birim)
            if urun_degisti:
                f.degisen["urun_kodu"] = (s.urun_kodu, y["urun_kodu"])
            if birim_degisti:
                f.degisen["birim"] = (s.birim, y["birim"])
            if q(y["miktar"]) != q(s.miktar):
                f.degisen["miktar"] = (_m(s.miktar), _m(y["miktar"]))
            for a in MALI:
                if a not in y:
                    continue
                eski = getattr(s, a)
                farkli = bool(eski) != y[a] if a == "fiyat_kdv_dahil" else (
                    q(eski) != q(y[a]) if a == "birim_fiyat" else k2(eski) != k2(y[a]))
                if farkli:
                    f.degisen[a] = (str(bool(eski)) if a == "fiyat_kdv_dahil" else _m(eski),
                                    str(y[a]) if a == "fiyat_kdv_dahil" else _m(y[a]))
                    f.mali = True
                else:
                    y[a] = bool(eski) if a == "fiyat_kdv_dahil" else _d(eski)
            bag = False
            for a in BAGLAR:
                if a in y and y[a] != _id(getattr(s, a)):
                    if a == "siparis_satiri_id" and y.get("irsaliye_satiri_id") and \
                            y["irsaliye_satiri_id"] == _id(s.irsaliye_satiri_id):
                        y[a] = _id(s.siparis_satiri_id)
                        continue
                    f.degisen[a] = (getattr(s, a), y[a])
                    bag = True
            if "hizmet_satiri" in y and y["hizmet_satiri"] != _hizmet(s):
                f.degisen["hizmet_satiri"] = (_hizmet(s), y["hizmet_satiri"])
                bag = True
            if depo_degisti and not hizmet:
                f.degisen["depo"] = True
                bag = True
            f.yeniden = urun_degisti or bag
            f.fiziksel = f.yeniden or birim_degisti or "miktar" in f.degisen
            if urun_degisti or birim_degisti:
                f.mali = True
            for a in ("urun_adi", "aciklama", "barkod"):
                if a in kolonlar and a in v and _t(v[a]) != _t(getattr(s, a)):
                    if a == "urun_adi" and not _t(v[a]):
                        continue
                    if a == "barkod" and not _t(v[a]) and not urun_degisti:
                        continue
                    f.bilgi[a] = _t(v[a]) or None


def _alanlari_yaz(f: Fark):
    s = f.satir
    for a, deger in f.yeni.items():
        if f.eski is not None:
            if a == "urun_adi":
                continue
            if a in ("urun_kodu", "birim", "miktar", *MALI, *BAGLAR) and a not in f.degisen:
                continue
            if a == "birim_fiyat_doviz" and "birim_fiyat" not in f.degisen:
                continue
            if a in ("hizmet_id", "hizmet_satiri") and not f.yeniden:
                continue
        setattr(s, a, deger)
    for a, deger in f.bilgi.items():
        setattr(s, a, deger)


# ---------------------------------------------------------------- denetim ve tekrar koruması

def icerik_ozeti(veriler, satirlar, ek=None) -> str:
    def n(x):
        if isinstance(x, dict):
            return {str(k): n(v) for k, v in x.items()
                    if not str(k).startswith("_") and k not in ("bagli_kayit_imzasi", "cari_degisiklik_istek")}
        if isinstance(x, (list, tuple)):
            return [n(i) for i in x]
        if isinstance(x, (Decimal, float)):
            return f"{_d(x).normalize():f}"
        return x

    ham = json.dumps([n(dict(veriler)), n(list(satirlar or [])), n(ek)], ensure_ascii=False,
                     sort_keys=True, default=str)
    return hashlib.sha256(ham.encode("utf-8")).hexdigest()


def _kayitlar(session, tur, fid, limit=None):
    from database.fatura_cari_tasima_service import FaturaCariDegisikligi as D, _var

    if not _var(session, D):
        return []
    sorgu = select(D).where(D.islem == ISLEM, D.fatura_turu == tur, D.fatura_id == int(fid)).order_by(D.id.desc())
    if limit:
        sorgu = sorgu.limit(limit)
    return list(session.scalars(sorgu))


def _tekrar_mi(session, tur, fid, veriler, ozet, surum) -> bool:
    from database.fatura_cari_tasima_service import FaturaCariDegisikligi as D, _var

    if not _var(session, D):
        return False
    istek = veriler.get("_guncelleme_kimligi")
    if istek:
        r = session.scalar(select(D).where(D.islem == ISLEM, D.istek_anahtari == f"duz:{istek}"[:100]))
        if r is not None:
            if r.fatura_turu != tur or int(r.fatura_id) != int(fid) or json.loads(r.detay_json).get("ozet") != ozet:
                raise DuzeltmeHatasi("Bu kayıt isteği daha önce farklı içerikle kaydedilmiş. "
                                     "Değişiklik uygulanmadı; güncel belgeyi kontrol edin.")
            return True
    if surum is not None:
        son = _kayitlar(session, tur, fid, 1)
        if son:
            d = json.loads(son[0].detay_json)
            return d.get("ozet") == ozet and str(d.get("onceki_surum")) == str(surum)
    return False


def istek_sonucu(istek):
    from database.fatura_cari_tasima_service import FaturaCariDegisikligi as D, _var

    with get_session() as s:
        if not istek or not _var(s, D):
            return None
        return s.scalar(select(D.fatura_id).where(D.islem == ISLEM, D.istek_anahtari == f"duz:{istek}"[:100]))


def gecmis(tur, fid) -> list[dict]:
    with get_session() as s:
        return [{"id": r.id, "kullanici_id": r.kullanici_id, "kullanici": r.kullanici_adi, "zaman": r.zaman,
                 **json.loads(r.detay_json)} for r in _kayitlar(s, tur, fid)]


def surum_imzasi(belge) -> str:
    """Sürüm kolonu olmayan belgeler (satış iadesi) için içerik imzası."""
    veri = [str(getattr(belge, "iade_tarihi", "")), belge.cari_id, belge.depo, _t(belge.aciklama),
            [_ozet_satir(s) for s in sorted(belge.satirlar, key=lambda x: x.id)]]
    return hashlib.sha256(json.dumps(veri, sort_keys=True, default=str).encode()).hexdigest()[:24]


class Baglam:
    def __init__(self, session, tur, belge, no, veriler, ozet, surum):
        self.s, self.tur, self.b, self.no = session, tur, belge, no
        self.veriler, self.ozet, self.surum = veriler, ozet, surum
        self.baslik: dict = {}
        self.etkiler: list = []
        self.notlar: list[str] = []
        self.satislar: set[int] = set()

    def yaz(self, alan, deger):
        eski = getattr(self.b, alan, None)
        if (eski or None) == (deger or None):
            return False
        self.baslik[alan] = (eski, deger)
        setattr(self.b, alan, deger)
        return True

    def metinler(self, *alanlar):
        for a in alanlar:
            if a in self.veriler and hasattr(self.b, a):
                yeni = _t(self.veriler[a]) or None
                if " ".join(_t(getattr(self.b, a)).split()) != " ".join((yeni or "").split()):
                    self.yaz(a, yeni)

    def bitir(self, plan, once, sonra, cari):
        from database.fatura_cari_tasima_service import denetim_yaz

        satirlar, eslesme = [], {}
        for f in plan:
            if f.tur == "ayni":
                continue
            if f.uid and f.eski is None:
                eslesme[f.uid] = int(f.satir.id)
            satirlar.append({"islem": f.tur, "once": f.once,
                             "sonra": None if f.veri is None else _ozet_satir(f.satir),
                             "alanlar": sorted([*f.degisen, *f.bilgi])})
        detay = {"ozet": self.ozet, "onceki_surum": self.surum,
                 "yeni_surum": getattr(self.b, "row_version", None),
                 "once": {"toplam": str(k2(once))}, "sonra": {"toplam": str(k2(sonra))},
                 "fark": str(k2(sonra) - k2(once)), "baslik": self.baslik, "satirlar": satirlar,
                 "cari": cari, "etkiler": self.etkiler, "notlar": self.notlar, "eslesme": eslesme}
        istek = self.veriler.get("_guncelleme_kimligi")
        cid = int(self.b.cari_id)
        denetim_yaz(self.s, islem=ISLEM, tur=self.tur, fatura_id=int(self.b.id), belge_no=self.no,
                    eski=cid, yeni=cid, detay=detay, istek=f"duz:{istek}" if istek else None)
        self.detay = detay
        return detay


def _dis_denetim(tur, fid, no, detay):
    if not detay:
        return

    def _yaz():
        try:
            from database.user_audit import audit_document

            audit_document(
                "FATURA_DUZELTME", modul=tur, kayit_id=str(fid), belge_no=no,
                eski={**detay["once"], "satirlar": [x["once"] for x in detay["satirlar"] if x["once"]][:60]},
                yeni={**detay["sonra"], "fark": detay["fark"], "baslik": detay["baslik"],
                      "satirlar": [x["sonra"] for x in detay["satirlar"] if x["sonra"]][:60]},
                aciklama="Fatura satır düzeltmesi")
        except Exception:  # noqa: BLE001
            log.debug("Denetim kaydı yazılamadı", exc_info=True)

    from database import ortak_islem

    if not ortak_islem.sonra(_yaz):
        _yaz()


def _sonuc(belge, detay):
    if belge is not None:
        try:
            belge._duzeltme = detay
        except Exception:  # noqa: BLE001
            pass
    return belge


# ---------------------------------------------------------------- cari farkı

def _kalem(session, no, cari_id):
    from database.models.cari import SatisHareketi

    sorgu = (select(SatisHareketi).where(SatisHareketi.belge_no == no, SatisHareketi.cari_id == int(cari_id))
             .order_by(SatisHareketi.id))
    session.flush()
    if session.get_bind().dialect.name == "postgresql":
        sorgu = sorgu.with_for_update().execution_options(populate_existing=True)
    rows = list(session.scalars(sorgu))
    dolu = [h for h in rows if _d(h.satis_tutari) != 0]
    return (dolu or rows or [None])[0]


def _kapatmalar(session, h):
    from database.acik_kalem_service import AcikKalemService
    from database.models.cari import CariKapatma

    if not AcikKalemService._tablo_var(session):
        return []
    return list(session.scalars(select(CariKapatma).where(
        CariKapatma.hedef_hareket_id == int(h.id), CariKapatma.iptal.is_(False)).order_by(CariKapatma.id.desc())))


def _bagsiz_makbuzlar(session, b):
    """Kapatma kaydı olmadan satış kalanını düşüren bağlı makbuzlar."""
    from database.models.finans import KasaMakbuzu, SatisFaturaMakbuzBagi

    if not _tablo_var(session, SatisFaturaMakbuzBagi.__tablename__):
        return []
    return list(session.execute(
        select(SatisFaturaMakbuzBagi, KasaMakbuzu).join(KasaMakbuzu, KasaMakbuzu.id == SatisFaturaMakbuzBagi.makbuz_id)
        .where(SatisFaturaMakbuzBagi.fatura_id == int(b.id)).order_by(SatisFaturaMakbuzBagi.id.desc())).all())


def cari_farki(ctx: Baglam, h, fark: Decimal, *, alis: bool, tarih, eski_toplam) -> dict:
    """Açık kalemi yalnız fark kadar günceller; ödeme/tahsilat belgeleri yerinde kalır."""
    from database.acik_kalem_service import AcikKalemService as A, para_anahtari
    from database.models.cari import CariIslem, CariKapatma, SatisHareketi

    s, b, cid = ctx.s, ctx.b, int(ctx.b.cari_id)
    fark = k2(fark)
    if h is None:
        if fark == 0:
            return {}
        isaret = -1 if alis else 1
        tutar = k2(eski_toplam) + fark
        h = SatisHareketi(cari_id=cid, belge_no=ctx.no, satis_tarihi=tarih, satis_tutari=isaret * tutar,
                          kalan_acik_tutar=isaret * tutar, para_birimi=_pb(b),
                          kur=_d(getattr(b, "kur", 1)) or Decimal("1"),
                          borc_esasi=getattr(b, "borc_esasi", None) or "TL_SABIT")
        s.add(h)
        s.flush()
        if k2(eski_toplam) != 0:
            ctx.notlar.append(f"{ctx.no} için cari hareket bulunamadığından güncel toplamla oluşturuldu.")
        return {"hareket_id": h.id, "once": "0.00", "sonra": str(tutar), "acik": str(tutar)}
    isaret = -1 if (_d(h.satis_tutari) < 0 or (alis and _d(h.satis_tutari) == 0)) else 1
    tutar = k2(_d(h.satis_tutari) * isaret)
    acik = k2(A._guncel_kalan(s, h) * isaret)
    sonuc = {"hareket_id": int(h.id), "once": str(tutar), "acik_once": str(acik)}
    if fark == 0:
        return {**sonuc, "sonra": str(tutar), "acik": str(acik)}
    yeni = tutar + fark
    if yeni < 0:
        raise DuzeltmeHatasi(
            f"Cari hareket tutarı ({tutar}) azaltılan tutardan ({-fark}) küçük. Cari ekstrede bu belgenin "
            "kaydını kontrol edin.")
    neden = f"Fatura düzeltmesi {ctx.no}"
    pb = para_anahtari(h)
    avans = SIFIR
    if fark > 0:
        h.satis_tutari = isaret * yeni
        acik += fark
        A._ekle(s, h, isaret * fark)
        # Daha önceki azaltmada bu belgeden serbest kalan ödeme payı geri bağlanır.
        if acik > 0 and A._tablo_var(s):
            kaynaklar = list(dict.fromkeys(s.scalars(select(CariKapatma.kaynak_belge_no).where(
                CariKapatma.hedef_hareket_id == int(h.id), CariKapatma.iptal.is_(True),
                CariKapatma.iptal_nedeni == neden))))
            for kn in kaynaklar:
                av = s.scalar(select(SatisHareketi).where(
                    SatisHareketi.cari_id == cid, SatisHareketi.belge_no == kn,
                    SatisHareketi.satis_tutari == 0, SatisHareketi.kalan_acik_tutar < 0))
                if av is None or acik <= 0:
                    continue
                pay = min(acik, -A._guncel_kalan(s, av))
                r = A.kapat(s, cid, pay, belge_no=kn, kaynak_tur="AVANS", tarih=date.today(),
                            dagitim=[(int(h.id), pay)], fifo=False, para_birimi=pb,
                            kaynak_hareket_id=int(av.id), dagitim_yontem="BAGLI")
                if r.kapanan > 0:
                    A._ekle(s, av, r.kapanan)
                    acik -= r.kapanan
    else:
        azalt = -fark
        dus = min(max(acik, SIFIR), azalt)
        if dus > 0:
            A._ekle(s, h, -isaret * dus)
            acik -= dus
        fazla = azalt - dus
        kimlik = str(uuid.uuid4())
        kayitlar = _kapatmalar(s, h) if fazla > 0 else []
        baglar = {} if alis or fazla <= 0 else {m.belge_no: (bg, m) for bg, m in _bagsiz_makbuzlar(s, b)}
        for r in kayitlar:
            if fazla <= 0:
                break
            pay = min(fazla, k2(r.tutar))
            kaynak = s.get(SatisHareketi, int(r.kaynak_hareket_id)) if r.kaynak_hareket_id else None
            if kaynak is not None:
                A._ekle(s, kaynak, -pay)
            else:
                A.avans_ekle(s, cid, pay, belge_no=r.kaynak_belge_no, tarih=r.tarih, para_birimi=r.para_birimi)
            A._kaydi_bol(s, r, pay, neden, kimlik)
            A.belge_senkron(s, h, -pay, kaynak_tur=r.kaynak_tur)
            if r.kaynak_belge_no in baglar:
                bg = baglar[r.kaynak_belge_no][0]
                bg.fatura_kapanan = max(SIFIR, k2(bg.fatura_kapanan) - pay)
            ctx.etkiler.append({"avansa_alinan": r.kaynak_belge_no, "tutar": str(pay)})
            fazla -= pay
            avans += pay
        kapatmali = {r.kaynak_belge_no for r in kayitlar}
        for kn, (bg, m) in baglar.items():
            if fazla <= 0:
                break
            if kn in kapatmali or (m.durum or "").upper() in ("IPTAL", "İPTAL"):
                continue
            if not s.scalar(select(CariIslem.id).where(CariIslem.belge_no == kn).limit(1)):
                continue
            pay = min(fazla, k2(bg.fatura_kapanan))
            if pay <= 0:
                continue
            A.avans_ekle(s, cid, pay, belge_no=kn, tarih=getattr(m, "tarih", None) or tarih, para_birimi=pb)
            bg.fatura_kapanan = k2(bg.fatura_kapanan) - pay
            b.tahsilat_tutari = max(SIFIR, k2(b.tahsilat_tutari) - pay)
            ctx.etkiler.append({"avansa_alinan": kn, "tutar": str(pay)})
            fazla -= pay
            avans += pay
        h.satis_tutari = isaret * yeni
        if fazla > 0:
            if alis:
                # Tedarikçi ödemesi kendi cari kaydında durur; bakiye farkı kendiliğinden yansır.
                ctx.notlar.append(f"{fazla} TL fazla ödeme tedarikçi bakiyesinde alacak olarak kaldı.")
            elif yeni == 0:
                raise DuzeltmeHatasi(
                    "Tahsil edilmiş faturanın toplamı sıfıra indirilemez. Tahsilatı ayrı düzeltin veya "
                    "faturayı iptal edin.", alan="toplam")
            else:
                # Fatura içi tahsilat: mevcut sessiz fazla tahsilat kuralı.
                A._ekle(s, h, -fazla)
                acik -= fazla
                ctx.notlar.append(f"{fazla} TL fazla tahsilat müşteri bakiyesinde alacak olarak kaldı.")
            avans += fazla
    if _d(getattr(h, "doviz_tutari", 0)) and _d(getattr(b, "doviz_ara_toplam", 0)):
        h.doviz_tutari = b.doviz_ara_toplam
    s.flush()
    return {**sonuc, "sonra": str(yeni), "acik": str(k2(acik)), "fazla_odeme": str(k2(avans))}


def alacak_farki(ctx: Baglam, fark, tarih, islem_turu, alan, dagitim_fn):
    """İade belgesinin cari kaydını ve kapamalarını fark kadar günceller."""
    from database.cari_service import CariService
    from database.models.cari import CariIslem

    s, cid, fark = ctx.s, int(ctx.b.cari_id), k2(fark)
    ci = s.scalar(select(CariIslem).where(CariIslem.belge_no == ctx.no, CariIslem.cari_id == cid,
                                          CariIslem.islem_turu == islem_turu).order_by(CariIslem.id))
    if ci is None:
        ci = s.scalar(select(CariIslem).where(CariIslem.belge_no == ctx.no, CariIslem.cari_id == cid,
                                              getattr(CariIslem, alan) > 0).order_by(CariIslem.id))
    if ci is not None and "iade_tarihi" in ctx.baslik:
        ci.tarih = tarih
    if fark == 0:
        return {}
    once = k2(getattr(ci, alan)) if ci is not None else SIFIR
    if ci is None:
        if fark < 0:
            raise DuzeltmeHatasi(f"{ctx.no} iadesinin cari kaydı bulunamadı; cari ekstreyi kontrol edin.")
        ci = CariIslem(cari_id=cid, tarih=tarih, islem_turu=islem_turu, belge_no=ctx.no,
                       aciklama=ctx.b.aciklama or islem_turu, borc=SIFIR, alacak=SIFIR)
        s.add(ci)
    if once + fark < 0:
        raise DuzeltmeHatasi(f"{ctx.no} cari kaydı ({once}) azaltılan tutardan küçük.")
    setattr(ci, alan, once + fark)
    s.flush()
    if fark > 0:
        dagitim, fazla = dagitim_fn(fark)
        CariService._alacak_uygula(s, cid, fark, ctx.no, tarih, kaynak_tur="IADE", dagitim=dagitim, fazla=fazla)
    else:
        from database.acik_kalem_service import AcikKalemService as A
        from database.models.cari import SatisHareketi

        kalan = -fark
        av = s.scalar(select(SatisHareketi).where(SatisHareketi.cari_id == cid, SatisHareketi.belge_no == ctx.no,
                                                  SatisHareketi.satis_tutari == 0))
        if av is not None:
            pay = min(kalan, max(SIFIR, -A._guncel_kalan(s, av)))
            if pay > 0:
                A._ekle(s, av, pay)
                kalan -= pay
                if A._guncel_kalan(s, av) == 0:
                    s.delete(av)
                s.flush()
        if kalan > 0:
            CariService._aciklara_geri_al(s, cid, kalan, ctx.no)
    return {"cari_islem_id": ci.id, "once": str(once), "sonra": str(once + fark)}


# ---------------------------------------------------------------- maliyet zinciri

def _satis_hareketleri(session, fatura) -> dict[int, list]:
    """Satış satırı → kendi FATURA ÇIKIŞ hareketleri."""
    from database import konsinye_satis_service as kss, satis_lot_service as sls

    session.flush()
    hareketler = list(session.scalars(select(StokHareketi).where(
        StokHareketi.belge_no == fatura.fatura_no, StokHareketi.hareket_turu == "FATURA ÇIKIŞ")
        .order_by(StokHareketi.id)))
    if not hareketler:
        return {}
    by_id = {int(h.id): h for h in hareketler}
    sonuc: dict[int, list] = {}
    for sid, liste in sls.tahsisler(session, fatura.id).items():
        for t in liste:
            if t["durum"] == sls.UYGULANDI and t["tur"] != sls.IRSALIYE and t["hareket_id"] in by_id:
                sonuc.setdefault(sid, []).append(by_id.pop(t["hareket_id"]))
    for sid, liste in kss.satis_tahsisleri(session, fatura.id).items():
        lotlar = {t.firma_lot_id for t in liste if t.firma_lot_id}
        for hid in [i for i, h in by_id.items() if h.lot_id in lotlar]:
            sonuc.setdefault(sid, []).append(by_id.pop(hid))
    if not by_id:
        return sonuc
    kalan = [s for s in sorted(fatura.satirlar, key=lambda x: x.id)
             if int(s.id) not in sonuc and not _hizmet(s) and not s.konsinye_teslim_satiri_id
             and (s.lot_cikisi or "") != "İrsaliye stokundan"]
    kodlar = {i: k for i, k in session.execute(select(StokKarti.id, StokKarti.stok_kodu).where(
        StokKarti.id.in_({h.stok_id for h in by_id.values()})))}
    lotno = {i: n for i, n in session.execute(select(StokLotu.id, StokLotu.lot_no).where(
        StokLotu.id.in_({h.lot_id for h in by_id.values() if h.lot_id} or {0})))}
    gruplar: dict[str, list] = {}
    for h in by_id.values():
        gruplar.setdefault(kodlar.get(h.stok_id, ""), []).append(h)
    for kod, havuz in gruplar.items():
        satirlar = [s for s in kalan if _t(s.urun_kodu) == kod]
        if len(satirlar) == 1:
            sonuc[int(satirlar[0].id)] = havuz
            continue
        for s in satirlar:
            alinan = []
            for no, m in _parcalar(s.lot_cikisi):
                h = next((h for h in havuz if lotno.get(h.lot_id) == no and q(h.miktar) == m), None)
                if h is not None:
                    havuz.remove(h)
                    alinan.append(h)
            if not alinan:
                try:
                    hedef = q(_d(s.miktar) * _carpan(session, s))
                except ValueError:
                    hedef = q(s.miktar)
                while havuz and hedef > 0 and q(havuz[0].miktar) <= hedef:
                    h = havuz.pop(0)
                    alinan.append(h)
                    hedef -= q(h.miktar)
            if alinan:
                sonuc[int(s.id)] = alinan
    return sonuc


def _satis_satiri_yenile(session, fatura, harita, sid, metin=False):
    from database import satis_lot_service as sls

    s = next((x for x in fatura.satirlar if int(x.id) == sid), None)
    hs = harita.get(sid) or []
    if s is None or not hs:
        return
    s.fifo_birim_maliyeti = _ort_maliyet(hs)
    if metin:
        s.lot_cikisi = _cikis_metni(session, hs)
    if sls._var(session):
        for h in hs:
            session.execute(update(sls.T).where(sls.T.c.hareket_id == int(h.id))
                            .values(birim_maliyet=q(h.birim_maliyet)))


def _satis_faturasi(session, no):
    from database.models.satis_faturasi import SatisFaturasi

    return session.scalar(select(SatisFaturasi).where(SatisFaturasi.fatura_no == no,
                                                      SatisFaturasi.durum != "İPTAL"))


def _irsaliye_satislarini_yenile(ctx, no, stok_id):
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
    from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
    from database.satis_faturasi_service import SatisFaturasiService
    from database import satis_lot_service as sls

    kod = ctx.s.scalar(select(StokKarti.stok_kodu).where(StokKarti.id == stok_id))
    ctx.s.flush()
    for s in ctx.s.scalars(select(SatisFaturasiSatiri)
                           .join(SatisFaturasi, SatisFaturasi.id == SatisFaturasiSatiri.fatura_id)
                           .join(SatisIrsaliyesiSatiri, SatisIrsaliyesiSatiri.id == SatisFaturasiSatiri.irsaliye_satiri_id)
                           .join(SatisIrsaliyesi, SatisIrsaliyesi.id == SatisIrsaliyesiSatiri.irsaliye_id)
                           .where(SatisIrsaliyesi.irsaliye_no == no, SatisFaturasiSatiri.urun_kodu == kod,
                                  SatisFaturasi.onaylandi.is_(True))):
        m = SatisFaturasiService.irsaliye_birim_maliyeti(ctx.s, s)
        if m is not None:
            s.fifo_birim_maliyeti = m
            ctx.satislar.add(int(s.fatura_id))
    if sls._var(ctx.s):
        for h in ctx.s.scalars(select(StokHareketi).where(StokHareketi.belge_no == no, StokHareketi.stok_id == stok_id)):
            ctx.s.execute(update(sls.T).where(sls.T.c.hareket_id == int(h.id)).values(birim_maliyet=q(h.birim_maliyet)))


def maliyet_yansit(ctx: Baglam, lot, yeni, gorulen=None):
    """Lot maliyetini yalnız bu lotun hareket zincirine ve bağlı satış satırlarına yansıtır."""
    from database.muhasebe_service import kapali_donem_mi

    s, yeni = ctx.s, q(yeni)
    gorulen = gorulen if gorulen is not None else set()
    if lot.id in gorulen:
        return
    gorulen.add(lot.id)
    eski = q(lot.birim_maliyet)
    lot.birim_maliyet = yeni
    satislar, irsaliyeler, hedefler = set(), set(), []
    for h in s.scalars(select(StokHareketi).where(StokHareketi.lot_id == lot.id).order_by(StokHareketi.id)).all():
        if h.hareket_turu != "FATURA GİRİŞ" and h.tarih and kapali_donem_mi(s, h.tarih):
            ctx.notlar.append(f"{h.belge_no} kapalı dönemde olduğu için maliyeti değiştirilmedi.")
            continue
        if h.hareket_turu == "TRANSFER ÇIKIŞ":
            adaylar = s.execute(select(StokHareketi, StokLotu).join(StokLotu, StokLotu.id == StokHareketi.lot_id)
                                .where(StokHareketi.belge_no == h.belge_no, StokHareketi.stok_id == h.stok_id,
                                       StokHareketi.hareket_turu == "TRANSFER GİRİŞ")).all()
            eslesen = [l for g, l in adaylar if q(g.miktar) == q(h.miktar) and q(g.birim_maliyet) == eski]
            if len(eslesen) == 1:
                hedefler.append(eslesen[0])
            elif adaylar:
                ctx.notlar.append(f"{h.belge_no} transferinin hedef lotu tekil eşleşmedi; maliyeti incelenmeli.")
        h.birim_maliyet = yeni
        if h.hareket_turu == "FATURA ÇIKIŞ":
            satislar.add(h.belge_no)
        elif h.hareket_turu == "İRSALİYE ÇIKIŞ":
            irsaliyeler.add(h.belge_no)
    s.flush()
    for no in sorted(satislar):
        f = _satis_faturasi(s, no)
        if f is None:
            continue
        harita = _satis_hareketleri(s, f)
        for sid, hs in harita.items():
            if any(h.lot_id == lot.id for h in hs):
                _satis_satiri_yenile(s, f, harita, sid)
                ctx.satislar.add(int(f.id))
    for no in sorted(irsaliyeler):
        _irsaliye_satislarini_yenile(ctx, no, lot.stok_id)
    for l in hedefler:
        maliyet_yansit(ctx, l, yeni, gorulen)


def _satis_fisleri(ctx):
    if not ctx.satislar:
        return
    from database.muhasebe_entegrasyon import muhasebe_hook

    ctx.s.flush()
    for fid in sorted(ctx.satislar):
        muhasebe_hook("satis_faturasi_fisi", fid, yeniden=True, session=ctx.s)


# ---------------------------------------------------------------- tüketilmiş alış lotu

def _lot_diger(session, lot, giris):
    return list(session.scalars(select(StokHareketi).where(
        StokHareketi.lot_id == lot.id, StokHareketi.id != giris.id).order_by(StokHareketi.tarih, StokHareketi.id)))


def _bagli_liste(hs):
    return [{"hareket_id": h.id, "belge_no": h.belge_no, "hareket_turu": h.hareket_turu, "tarih": h.tarih,
             "miktar": _d(h.miktar)} for h in hs]


def _satis_iadeleri(session, sid):
    from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeFaturasiSatiri

    return list(session.execute(
        select(SatisIadeFaturasi.iade_no, SatisIadeFaturasi.durum, SatisIadeFaturasiSatiri)
        .join(SatisIadeFaturasiSatiri, SatisIadeFaturasiSatiri.iade_id == SatisIadeFaturasi.id)
        .where(SatisIadeFaturasiSatiri.kaynak_fatura_satiri_id == int(sid))).all())


def _tuketimi_aktar(ctx: Baglam, lot, giris, gereken: Decimal, haric_lotlar, alan, oneri):
    """Otomatik FIFO ile bu lottan çıkmış satış payını aynı ürün ve depodaki gerçek lotlara aktarır.

    Elle seçilmiş lot, transfer, iade ve sayım hareketleri taşınmaz.
    """
    from database import satis_lot_service as sls
    from database.konsinye_satis_service import firma_lotu_kosulu
    from database.muhasebe_service import kapali_donem_mi

    s = ctx.s
    s.flush()
    diger = _lot_diger(s, lot, giris)
    sorgu = (select(StokLotu).where(StokLotu.stok_id == lot.stok_id, StokLotu.depo_id == lot.depo_id,
                                    StokLotu.kalan_miktar > 0, StokLotu.id != lot.id, firma_lotu_kosulu())
             .order_by(StokLotu.giris_tarihi, StokLotu.id))
    if s.get_bind().dialect.name == "postgresql":
        sorgu = sorgu.with_for_update().execution_options(populate_existing=True)
    adaylar = [l for l in s.scalars(sorgu) if l.id not in haric_lotlar
               and not getattr(l, "maliyet_bekleniyor", False) and not (l.lot_no or "").startswith("EVB-OTO-")]
    kalan = gereken
    engeller = []
    for h in reversed(diger):
        if kalan <= 0:
            break
        etiket = f"{h.belge_no} ({h.hareket_turu}, {_m(h.miktar)})"
        if h.hareket_turu != "FATURA ÇIKIŞ":
            engeller.append(etiket)
            continue
        f = _satis_faturasi(s, h.belge_no)
        if f is None or kapali_donem_mi(s, h.tarih):
            engeller.append(etiket)
            continue
        harita = _satis_hareketleri(s, f)
        sid = next((i for i, hs in harita.items() if any(x.id == h.id for x in hs)), None)
        tahsis = sls.tahsisler(s, f.id).get(sid, []) if sid else []
        if sid is None or any(t["tur"] == sls.MANUEL for t in tahsis):
            engeller.append(etiket + (" — elle seçilmiş lot" if sid else ""))
            continue
        if any(d != "İPTAL" for _, d, _x in _satis_iadeleri(s, sid)):
            engeller.append(etiket + " — iadesi var")
            continue
        uygun = [l for l in adaylar if _d(l.kalan_miktar) > 0 and (not l.giris_tarihi or l.giris_tarihi <= h.tarih)]
        if not uygun:
            engeller.append(etiket)
            continue
        t = next((t for t in tahsis if t["hareket_id"] == h.id), None)
        satir = next(x for x in f.satirlar if int(x.id) == sid)
        tasinacak = min(kalan, q(h.miktar))
        for l in uygun:
            if tasinacak <= 0:
                break
            pay = min(tasinacak, q(l.kalan_miktar))
            l.kalan_miktar = _d(l.kalan_miktar) - pay
            lot.kalan_miktar = _d(lot.kalan_miktar) + pay
            if pay == q(h.miktar):
                h.lot_id, h.birim_maliyet = l.id, l.birim_maliyet
                if t:
                    s.execute(update(sls.T).where(sls.T.c.id == t["id"]).values(
                        lot_id=int(l.id), lot_no=(l.lot_no or "")[:100], birim_maliyet=q(l.birim_maliyet)))
            else:
                h.miktar = _d(h.miktar) - pay
                yeni = StokHareketi(tarih=h.tarih, hareket_turu=h.hareket_turu, belge_no=h.belge_no,
                                    stok_id=h.stok_id, depo_id=h.depo_id, lot_id=l.id, miktar=pay,
                                    birim_maliyet=l.birim_maliyet, sube_id=h.sube_id)
                s.add(yeni)
                s.flush()
                harita[sid].append(yeni)
                if t:
                    s.execute(update(sls.T).where(sls.T.c.id == t["id"]).values(miktar=q(h.miktar)))
                    sls._ekle(s, f, satir, l, sls.OTO, sls.UYGULANDI, pay, t["carpan"],
                              hareket_id=int(yeni.id), birim_maliyet=q(l.birim_maliyet))
            ctx.etkiler.append({"satis": f.fatura_no, "kaynak_lot": lot.lot_no, "hedef_lot": l.lot_no,
                                "miktar": _m(pay)})
            tasinacak -= pay
            kalan -= pay
        _satis_satiri_yenile(s, f, harita, sid, metin=True)
        ctx.satislar.add(int(f.id))
    if kalan > 0:
        liste = "; ".join(engeller[:6]) + (f" ve {len(engeller) - 6} hareket daha" if len(engeller) > 6 else "")
        raise DuzeltmeHatasi(
            f"{ETIKET.get(alan, alan)} değiştirilemedi. {lot.lot_no} lotundan kullanılmış {_m(kalan)} birim "
            f"aynı depodaki başka bir stok girişinden karşılanamıyor"
            + (f" ({liste})" if liste else "") + f". {oneri}",
            alan=alan, bagli=_bagli_liste(diger))
    s.flush()


# ---------------------------------------------------------------- kaynak bağları

def _bag_farki(session, tur, belge, irs_id, sip_id, fark, kod, birim, yeni_bag):
    """Sipariş/irsaliye faturalanan miktarını fark kadar günceller; sipariş satırı kimliğini döner."""
    if not (irs_id or sip_id):
        return sip_id
    if tur == ALIS:
        from database import alis_siparis_aktarim_service as akt
        from database.models.alis_irsaliyesi import AlisIrsaliyesiSatiri as IM
        from database.models.alis_siparisi import AlisSiparisiSatiri as SM
    else:
        from database.models.satis_irsaliyesi import SatisIrsaliyesiSatiri as IM
        from database.models.satis_siparisi import SatisSiparisiSatiri as SM

    def uygula(k, ad):
        if k is None:
            if fark > 0:
                raise DuzeltmeHatasi(f"Bağlı {ad} satırı bulunamadı. Satırı kaldırıp bağımsız satır ekleyin.")
            return
        if fark > 0:
            if not _birim_esit(birim, k.birim):
                raise DuzeltmeHatasi(f"Birim, kaynak {ad} birimiyle aynı olmalıdır ({k.birim}).", alan="birim")
            if _t(k.urun_kodu) != kod and yeni_bag:
                raise DuzeltmeHatasi(f"Ürün kaynak {ad} satırıyla ({k.urun_kodu}) aynı olmalıdır. "
                                     "Farklı ürün için bağımsız yeni satır ekleyin.", alan="urun_kodu")
            bos = _d(k.miktar) - _d(k.faturalanan_miktar)
            if fark > bos:
                raise DuzeltmeHatasi(
                    f"Miktar {ad} kalanını aşıyor (en fazla {_m(bos)} {k.birim} eklenebilir). "
                    "Fazla miktarı bağımsız yeni satır olarak girin.", alan="miktar")
            k.fatura_belge_baglantisi = belge.fatura_no
        k.faturalanan_miktar = max(SIFIR, _d(k.faturalanan_miktar) + fark)

    if irs_id:
        k = _kilitli(session, IM, irs_id)
        if k is not None and fark > 0 and tur == ALIS:
            akt.irsaliye_satiri_dogrula(session, k, cari_id=belge.cari_id, urun_kodu=kod, yeni_bag=yeni_bag)
        uygula(k, "irsaliye")
        if k is not None:
            if tur == ALIS and fark > 0 and not belge.irsaliye_id:
                belge.irsaliye_id = k.irsaliye_id
            if k.siparis_satiri_id:
                sip_id = int(k.siparis_satiri_id)
                sk = _kilitli(session, SM, sip_id)
                if sk is not None:
                    uygula(sk, "sipariş")
                    if tur == ALIS and fark > 0 and not belge.siparis_id:
                        belge.siparis_id = sk.siparis_id
        return sip_id
    k = _kilitli(session, SM, sip_id)
    if k is not None and fark > 0 and tur == ALIS:
        akt.siparis_satiri_dogrula(session, k, cari_id=belge.cari_id, urun_kodu=kod, yeni_bag=yeni_bag,
                                   hedef="faturaya")
        if fark <= _d(k.miktar) - _d(k.faturalanan_miktar):
            akt.teslim_siniri(session, k, fark, "fatura")
        if not belge.siparis_id:
            belge.siparis_id = k.siparis_id
    uygula(k, "sipariş")
    return sip_id


def _konsinye_coz(session, tur, belge, sid):
    from database import konsinye_satis_service as kss

    for b in kss._baglar(session, tur, int(belge.id)):
        if int(b.fatura_satir_id or 0) == int(sid):
            kss._bagi_coz(session, b)


def _konsinye_kur(session, tur, belge, satir):
    from database import konsinye_satis_service as kss

    kaynak, teslim = kss._kaynak_dogrula(session, tur, belge, satir, satir.konsinye_teslim_satiri_id)
    maliyet = kss._alis_maliyeti(belge, satir) if tur == "ALIS" else SIFIR
    kss._bag_ekle(session, tur, belge, satir, kaynak, teslim, kss._fatura_temel(session, satir, kaynak), maliyet)
    if tur == "ALIS":
        for b in kss._baglar(session, tur, int(belge.id)):
            if int(b.fatura_satir_id or 0) == int(satir.id):
                kss._maliyet_uygula(session, b)
    if getattr(belge, "onaylandi", False):
        kss.fatura_baglarini_onayla(session, tur, belge)


def _ortak_baslik(ctx: Baglam, tarih_alani="fatura_tarihi"):
    from database.islem_saati import belge_saati_belirle, belgeye_saat_yaz

    b, v = ctx.b, ctx.veriler
    eski_t = getattr(b, tarih_alani)
    tarih = v.get(tarih_alani) or eski_t
    _donem(ctx.s, eski_t, tarih)
    if v.get("para_birimi") and ("TRY" if v["para_birimi"].upper() == "TL" else v["para_birimi"].upper()) != _pb(b):
        raise DuzeltmeHatasi(
            f"Para birimi: işlenmiş belgenin para birimi ({_pb(b)}) değiştirilemez. Para birimini "
            f"{_pb(b)} olarak bırakın; farklı para birimi için ayrı belge düzenleyin.", alan="para_birimi")
    if _pb(b) != "TRY" and v.get("kur") not in (None, "") and q(v["kur"]) != q(b.kur):
        raise DuzeltmeHatasi(
            f"Kur: işlenmiş dövizli belgenin kuru ({_m(b.kur)}) değiştirilemez. Kuru eski değerine getirin; "
            "satır fiyatlarını düzeltebilirsiniz.", alan="kur")
    if v.get("cari_id") and int(v["cari_id"]) != int(b.cari_id):
        from database import fatura_cari_tasima_service as ct

        if ctx.tur in (ALIS, SATIS):
            from database.konsinye_satis_service import cari_degisikligi_denetle

            cari_degisikligi_denetle(ctx.s, "ALIS" if ctx.tur == ALIS else "SATIS", b, v)
        eski_c = int(b.cari_id)
        ct.tasi(ctx.s, ctx.tur, b, int(v["cari_id"]), eski_cari_id=eski_c, veriler=v, surum_artir=False)
        ctx.baslik["cari_id"] = (eski_c, int(v["cari_id"]))
        ctx.s.flush()
    ctx.yaz(tarih_alani, tarih)
    if hasattr(b, "vade_tarihi"):
        vade = v.get("vade_tarihi") or b.vade_tarihi
        if vade < tarih:
            raise DuzeltmeHatasi("Vade tarihi fatura tarihinden önce olamaz.", alan="vade_tarihi")
        if ctx.yaz("vade_tarihi", vade) or "fatura_tarihi" in ctx.baslik:
            b.vade_gunu = (vade - tarih).days
    if v.get("islem_saati") and hasattr(b, "islem_saati") and (
            b.islem_saati or v.get("_saat_degisti") or tarih_alani in ctx.baslik):
        bicim = "%H:%M:%S" if ctx.tur == SATIS_IADE else "%H:%M"
        saat = belge_saati_belirle(ctx.s, tarih=tarih, veriler=v, mevcut=b.islem_saati, guncelleme=True, bicim=bicim)
        if (saat or "")[:5] != (b.islem_saati or "")[:5]:
            ctx.baslik["islem_saati"] = (b.islem_saati, saat)
            belgeye_saat_yaz(ctx.s, b, tarih=tarih, veriler=v, bicim=bicim)
    if v.get("sube_id") and b.sube_id and int(v["sube_id"]) != int(b.sube_id):
        from database.sube_service import SubeService

        ctx.yaz("sube_id", SubeService.transaction_subesi(ctx.s, v["sube_id"]))
    ctx.metinler("aciklama", "dokuman_yolu")
    depo = _t(v.get("depo"))
    depo_degisti = bool(depo) and depo.casefold() != _t(b.depo or "ANA DEPO").casefold()
    if depo_degisti:
        _depo(ctx.s, depo)
        ctx.yaz("depo", depo)
    return tarih, depo_degisti


def _belge_kilitle(session, model, fid):
    from database.fatura_cari_tasima_service import _kilit

    b = _kilit(session, model, int(fid))
    if b is None:
        raise ValueError("Fatura bulunamadı.")
    session.refresh(b)
    return b


def _surum_denetle(b, beklenen):
    mevcut = int(getattr(b, "row_version", 1) or 1)
    if beklenen is not None and int(beklenen) != mevcut:
        from database.satis_lot_service import FaturaCakismasi, cakisma

        h = cakisma(b)
        raise FaturaCakismasi(f"Bu fatura başka bir kullanıcı tarafından değiştirilmiş. {h}", int(b.id))
    return mevcut


def _degisiklik_var(ctx, plan):
    return bool(ctx.baslik) or any(f.tur != "ayni" for f in plan)


def _toplam_yaz(b, t):
    b.tl_matrah = t["ara_toplam"] - t["iskonto"]
    b.tl_kdv = t["kdv"]
    b.tl_genel_toplam = t["genel_toplam"]


def _doviz_ara(b):
    from database.iskonto_hesap_service import iskonto_carpani

    if _pb(b) == "TRY":
        return
    b.doviz_ara_toplam = k2(sum((_d(s.miktar) * _d(s.birim_fiyat_doviz) * iskonto_carpani(
        s.iskonto_orani or 0, getattr(s, "iskonto_orani_2", 0) or 0, getattr(s, "iskonto_orani_3", 0) or 0)
        for s in b.satirlar), SIFIR))


def _muhasebe(ctx, ad):
    from database.muhasebe_entegrasyon import muhasebe_hook

    ctx.s.flush()
    muhasebe_hook(ad, int(ctx.b.id), yeniden=True, session=ctx.s)


# ---------------------------------------------------------------- ALIŞ

def _alis_girisleri(session, fatura) -> dict[int, object]:
    session.flush()
    rows = session.execute(select(StokHareketi, StokLotu, StokKarti.stok_kodu)
                           .join(StokKarti, StokKarti.id == StokHareketi.stok_id)
                           .outerjoin(StokLotu, StokLotu.id == StokHareketi.lot_id)
                           .where(StokHareketi.belge_no == fatura.fatura_no,
                                  StokHareketi.hareket_turu == "FATURA GİRİŞ").order_by(StokHareketi.id)).all()
    havuz = list(rows)
    sonuc = {}
    satirlar = [s for s in sorted(fatura.satirlar, key=lambda x: x.id) if not _hizmet(s)]
    for kosul in (lambda s, h, l: l is not None and l.lot_no in (s.lot_girisi, s.lot_no),
                  lambda s, h, l: q(h.miktar) == q(_d(s.miktar) * (_d(s.birim_carpani) or 1)),
                  lambda s, h, l: True):
        for s in satirlar:
            if int(s.id) in sonuc:
                continue
            r = next((r for r in havuz if r[2] == _t(s.urun_kodu) and kosul(s, r[0], r[1])), None)
            if r is not None:
                havuz.remove(r)
                sonuc[int(s.id)] = r[0]
    return sonuc


def _alis_irs_stoklu(session, irs_id):
    from database.models.alis_irsaliyesi import AlisIrsaliyesiSatiri

    k = session.get(AlisIrsaliyesiSatiri, int(irs_id)) if irs_id else None
    return k if k is not None and getattr(k, "stok_girildi", False) else None


def _alis_iade_bagi(session, sid):
    from database.models.alis_iade_faturasi import (
        AlisIadeFaturasi, AlisIadeFaturasiSatiri, AlisIadeKaynakDagilimi)

    a = session.scalars(select(AlisIadeFaturasi.iade_no).join(
        AlisIadeFaturasiSatiri, AlisIadeFaturasiSatiri.iade_id == AlisIadeFaturasi.id).where(
        AlisIadeFaturasiSatiri.kaynak_fatura_satiri_id == sid)).all()
    b = session.scalars(select(AlisIadeFaturasi.iade_no).join(
        AlisIadeFaturasiSatiri, AlisIadeFaturasiSatiri.iade_id == AlisIadeFaturasi.id).join(
        AlisIadeKaynakDagilimi, AlisIadeKaynakDagilimi.satir_id == AlisIadeFaturasiSatiri.id).where(
        AlisIadeKaynakDagilimi.kaynak_fatura_satiri_id == sid)).all()
    return sorted(set(a) | set(b))


def _masraf_payi(session, sid) -> Decimal:
    from database.models.alis_masraf import AlisMasrafDagitim

    from database.masraf_dagitim_service import DURUM_ONAYLANDI
    from database.models.masraf_dagitim import MasrafDagitim, MasrafDagitimSatiri

    if _tablo_var(session, MasrafDagitimSatiri.__tablename__) and session.scalar(
            select(MasrafDagitimSatiri.id).join(MasrafDagitim, MasrafDagitim.id == MasrafDagitimSatiri.dagitim_id)
            .where(MasrafDagitimSatiri.alis_fatura_satiri_id == sid,
                   MasrafDagitim.durum == DURUM_ONAYLANDI).limit(1)):
        return Decimal("1")
    if not _tablo_var(session, AlisMasrafDagitim.__tablename__):
        return SIFIR
    return _d(session.scalar(select(func.sum(AlisMasrafDagitim.tutar)).where(
        AlisMasrafDagitim.fatura_satiri_id == sid)))


def _net(x) -> Decimal:
    from database.alis_faturasi_service import AlisFaturasiService

    g = x.get if isinstance(x, dict) else (lambda a: getattr(x, a))
    return AlisFaturasiService._net_birim_maliyet(
        _d(g("birim_fiyat")), _d(g("iskonto_orani")), _d(g("iskonto_orani_2")), _d(g("iskonto_orani_3")),
        _d(g("kdv_orani")), bool(g("fiyat_kdv_dahil")))


def alis_uygun(session, fatura) -> bool:
    """Stok veya cari etkisi oluşmuş alış fark yoluyla düzeltilir; aktarım taslağı eski yoldan işlenir."""
    from database.alis_faturasi_service import AlisFaturasiService

    if fatura is None or fatura.durum == "İPTAL":
        return False
    if getattr(fatura, "onaylandi", False):
        return True
    if _kalem(session, fatura.fatura_no, fatura.cari_id) is not None:
        return True
    return AlisFaturasiService._stok_girisi_var_mi(session, fatura.fatura_no)


def alis_duzelt(fid, veriler, satirlar):
    """İşlenmiş alışı düzeltir. Taslak/iptal belgede None döner."""
    from database import alis_siparis_aktarim_service as akt
    from database.alis_faturasi_service import AlisFaturasiService as S
    from database.models.alis_faturasi import AlisFaturasi

    ozet = icerik_ozeti(veriler, satirlar)
    beklenen = veriler.get("row_version")
    detay, kodlar, no = None, [], None
    with get_session() as s:
        on = s.get(AlisFaturasi, int(fid))
        if on is None or not alis_uygun(s, on):
            return None
        ss, iss = akt.satir_kaynaklari(on.satirlar)
        ss2, iss2 = akt.satir_kaynaklari(satirlar)
        akt.kaynaklari_kilitle(s, ss | ss2, iss | iss2, siparisler=[on.siparis_id, veriler.get("siparis_id")],
                               irsaliyeler=[on.irsaliye_id, veriler.get("irsaliye_id")])
        b = _belge_kilitle(s, AlisFaturasi, fid)
        if b.durum == "İPTAL":
            raise ValueError("İptal edilmiş fatura düzenlenemez.")
        no = b.fatura_no
        if not _tekrar_mi(s, ALIS, fid, veriler, ozet, beklenen):
            if getattr(b, "onaylandi", False):
                from database.access import yazma_zorunlu

                yazma_zorunlu("alis_fatura_duzenleme", "alis_duzenleme")
            surum = _surum_denetle(b, beklenen)
            ctx = Baglam(s, ALIS, b, no, veriler, ozet, surum)
            detay, kodlar = _alis_uygula(ctx, satirlar, ss, iss)
    _dis_denetim("alis", fid, no, detay)
    if kodlar:
        S._sorulan_stok_hooklari(kodlar, f"ALIS:{no}")
    return _sonuc(S.getir(int(fid)), detay)


def _alis_uygula(ctx: Baglam, satirlar, eski_ss, eski_iss):
    from database.alis_faturasi_service import AlisFaturasiService as S
    from database.alis_iade_faturasi_service import AlisIadeFaturasiService
    from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService as AIS
    from database.models.alis_faturasi import AlisFaturasiSatiri as M
    from database.models.cari import Cari
    from database.stok_service import StokService

    s, b, v = ctx.s, ctx.b, ctx.veriler
    eski_hesap = k2(S.toplam(b.satirlar)["genel_toplam"])
    eski_toplam = k2(b.tl_genel_toplam) or eski_hesap
    eski_baslik = (b.siparis_id, b.irsaliye_id)
    tarih, depo_degisti = _ortak_baslik(ctx)
    if isinstance(v.get("gelis_tarihi"), date) and (b.gelis_tarihi or v["gelis_tarihi"] != tarih):
        ctx.yaz("gelis_tarihi", v["gelis_tarihi"])
    if "tedarikci_fatura_no" in v and _t(v["tedarikci_fatura_no"]) != _t(b.tedarikci_fatura_no):
        ted = _t(v["tedarikci_fatura_no"]) or None
        S._mukerrer_engelle(s, b.cari_id, ted, b.id, getattr(b, "kaynak_kimlik", None))
        ctx.yaz("tedarikci_fatura_no", ted)
    elif "cari_id" in ctx.baslik and b.tedarikci_fatura_no:
        S._mukerrer_engelle(s, b.cari_id, b.tedarikci_fatura_no, b.id, getattr(b, "kaynak_kimlik", None))
    for a in ("siparis_id", "irsaliye_id"):
        if v.get(a) and not getattr(b, a):
            ctx.yaz(a, int(v[a]))

    # Ödeme: yalnız kullanıcı bu faturanın kendi ödeme alanını açıkça değiştirirse işlenir.
    odeme_yeni = None
    if "odeme_tutari" in v:
        tutar = k2(_sayi(v.get("odeme_tutari") or 0, "Ödeme"))
        hesap = _t(v.get("odeme_hesabi"))
        mevcut, mhesap = k2(b.odeme_tutari), _t(b.odeme_hesabi)
        if (tutar > 0 and hesap and (tutar != mevcut or hesap != mhesap
                                     or (_t(b.odeme_sekli) and _t(v.get("odeme_sekli")) != _t(b.odeme_sekli)))) \
                or (tutar == 0 and mevcut > 0 and mhesap):
            odeme_yeni = tutar
            ctx.baslik["odeme_tutari"] = (str(mevcut), str(tutar))
        elif tutar > 0 and not hesap and tutar != mevcut:
            raise DuzeltmeHatasi("Ödeme için kasa/banka hesabı seçin. Ödeme yoksa ödeme tutarını boş bırakın.",
                                 alan="odeme_hesabi")

    plan = eslestir(b.satirlar, satirlar, v)
    cozumle(s, ALIS, b, M, plan, depo_degisti=depo_degisti, kdv_vars=0)
    girisler = _alis_girisleri(s, b)
    for f in plan:
        if f.eski is None or f.veri is None or _hizmet(f.yeni):
            continue
        lot = _t(f.veri.get("lot_no"))
        eski_lot = _t(f.eski.lot_no)
        if lot and eski_lot and lot != eski_lot and lot != _t(f.eski.lot_girisi) and not f.yeniden:
            f.degisen["lot_no"] = (eski_lot, lot)
        elif lot and not eski_lot and f.veri.get("lot_elle") and lot != _t(f.eski.lot_girisi) and not f.yeniden:
            f.degisen["lot_no"] = (eski_lot, lot)
        if f.eski.konsinye_teslim_satiri_id and (f.fiziksel or f.mali):
            f.fiziksel = f.yeniden = True
    if not _degisiklik_var(ctx, plan):
        return None, []

    cari = s.get(Cari, b.cari_id)
    tedarikci = cari.unvan if cari else ""
    haric = {h.lot_id for f in plan if f.eski is not None and f.yeniden
             for h in [girisler.get(int(f.eski.id))] if h is not None}
    kesinlesecek, etkilenen, kodlar, bag_degisti = [], [], [], False

    # 1) Kaldırılan ve yeniden kurulan satırların kendi zinciri çözülür.
    for f in plan:
        if f.eski is None or not f.yeniden:
            continue
        e = f.eski
        with _satirda(f):
            alan = "urun_kodu" if "urun_kodu" in f.degisen else "depo" if "depo" in f.degisen else "miktar"
            iadeler = _alis_iade_bagi(s, int(e.id))
            if iadeler and (f.veri is None or alan == "urun_kodu"):
                raise DuzeltmeHatasi(f"Bu satıra {', '.join(iadeler[:3])} alış iadesi bağlı. Satırı koruyun "
                                     "veya önce iade belgesini düzeltin.", alan=alan)
            if _masraf_payi(s, int(e.id)) and (f.veri is None or alan == "urun_kodu"):
                raise DuzeltmeHatasi("Bu satıra alış masrafı dağıtılmış. Önce masraf dağıtımını kaldırın.", alan=alan)
            h = girisler.pop(int(e.id), None)
            if h is not None:
                lot = _kilitli(s, StokLotu, h.lot_id) if h.lot_id else None
                if lot is not None:
                    eksik = q(h.miktar) - q(lot.kalan_miktar)
                    if eksik > 0:
                        kullanilan = eksik / _carpan(s, e)
                        _tuketimi_aktar(ctx, lot, h, eksik, haric, alan,
                                        f"Bu satırı en az {_m(kullanilan)} {e.birim} ile koruyun; farklı ürün "
                                        "için bağımsız yeni satır ekleyin veya ilgili satışta başka lot seçin.")
                    lot.kalan_miktar = _d(lot.kalan_miktar) - _d(h.miktar)
                s.delete(h)
                s.flush()
                _lotu_bosalt(s, lot)
            if e.irsaliye_satiri_id:
                AIS.fatura_maliyetini_geri_al(s, SimpleNamespace(satirlar=[e]))
            if e.irsaliye_satiri_id or e.siparis_satiri_id:
                _bag_farki(s, ALIS, b, e.irsaliye_satiri_id, e.siparis_satiri_id, -_d(e.miktar),
                           e.urun_kodu, e.birim, False)
                bag_degisti = True
            if e.konsinye_teslim_satiri_id:
                _konsinye_coz(s, "ALIS", b, e.id)
            kodlar.append(_t(e.urun_kodu))
            if f.veri is None:
                b.satirlar.remove(e)
    s.flush()

    # 2) Aynı zincirde miktar/birim/maliyet/lot düzeltmesi.
    for f in plan:
        if f.eski is None or f.veri is None or f.yeniden or f.tur == "ayni":
            continue
        e, y = f.eski, f.yeni
        with _satirda(f):
            hizmet = _hizmet(e)
            c0 = _carpan(s, e, f.kart)
            c1 = _yeni_carpan(f.kart, y["birim"], hizmet) if "birim" in f.degisen else c0
            m0, m1 = _d(e.miktar), y["miktar"]
            t0, t1 = q(m0 * c0), q(m1 * c1)
            net0, net1 = _net(e), _net(y)
            maliyet_degisti = q(net0 / c0) != q(net1 / c1)
            irs = _alis_irs_stoklu(s, e.irsaliye_satiri_id)
            if "birim" in f.degisen and (e.irsaliye_satiri_id or e.siparis_satiri_id):
                raise DuzeltmeHatasi(f"Kaynak belgeye bağlı satırın birimi {e.birim} kalmalıdır.", alan="birim")
            if t1 < t0:
                iade = _d(AlisIadeFaturasiService._onceki_iade_temel(s, int(e.id)))
                if t1 < iade:
                    raise DuzeltmeHatasi(f"Miktar, bu satırdan iade edilen {_m(iade / c1)} {y['birim']} "
                                         "altına indirilemez.", alan="miktar")
            if m1 != m0 and (e.irsaliye_satiri_id or e.siparis_satiri_id):
                _bag_farki(s, ALIS, b, e.irsaliye_satiri_id, e.siparis_satiri_id, m1 - m0,
                           y["urun_kodu"], y["birim"], False)
                bag_degisti = True
            if irs is not None and t1 != t0:
                AIS.fatura_maliyetini_geri_al(s, SimpleNamespace(satirlar=[e]))
                kesinlesecek.append(e)
            h = girisler.get(int(e.id))
            lot = _kilitli(s, StokLotu, h.lot_id) if h is not None and h.lot_id else None
            masraf = _masraf_payi(s, int(e.id))
            if masraf and (t1 != t0 or maliyet_degisti):
                raise DuzeltmeHatasi("Bu satıra alış masrafı dağıtılmış. Miktar veya fiyatı değiştirmeden önce "
                                     "masraf dağıtımını kaldırın.", alan="miktar")
            if t1 != t0 and not hizmet and irs is None:
                if h is None or lot is None:
                    raise DuzeltmeHatasi(
                        "Bu eski satırın stok girişi bulunamadı; miktar farkı uygulanacak hareket yok. "
                        "Miktarı koruyup ek miktarı yeni satır olarak girin.", alan="miktar")
                delta = t1 - t0
                if delta < 0 and q(lot.kalan_miktar) < -delta:
                    eksik = -delta - max(SIFIR, q(lot.kalan_miktar))
                    _tuketimi_aktar(ctx, lot, h, eksik, haric, "miktar",
                                    f"Miktarı en az {_m((t1 + eksik) / c1)} {y['birim']} girin veya ilgili "
                                    "satışta başka lot seçin.")
                h.miktar = _d(h.miktar) + delta
                lot.kalan_miktar = _d(lot.kalan_miktar) + delta
            if "lot_no" in f.degisen:
                yeni_lot = f.degisen["lot_no"][1]
                if lot is None:
                    raise DuzeltmeHatasi("Bu satırın lotu kaynak belgeden gelir; lotu orada düzeltin.", alan="lot_no")
                if _lot_diger(s, lot, h):
                    raise DuzeltmeHatasi(
                        f"{lot.lot_no} lotu başka hareketlerde kullanıldığı için adı değiştirilemez. "
                        f"Lotu {e.lot_no or lot.lot_no} olarak bırakın.", alan="lot_no")
                if s.scalar(select(StokLotu.id).where(StokLotu.stok_id == lot.stok_id, StokLotu.depo_id == lot.depo_id,
                                                      StokLotu.lot_no == yeni_lot, StokLotu.id != lot.id)):
                    raise DuzeltmeHatasi(f"{yeni_lot} lot numarası bu üründe kullanılıyor. Başka bir numara girin.",
                                         alan="lot_no")
                lot.lot_no = e.lot_no = e.lot_girisi = yeni_lot
            _alanlari_yaz(f)
            if c1 != c0:
                e.birim_carpani = c1
            if f.mali or f.fiziksel:
                if maliyet_degisti:
                    e.tl_birim_fiyat = net1
                    e.fifo_birim_maliyeti = q(net1 / c1)
                    if lot is not None:
                        maliyet_yansit(ctx, lot, net1 / c1)
                    elif irs is not None and e not in kesinlesecek:
                        for l in s.scalars(select(StokLotu).where(StokLotu.maliyet_fatura_satiri_id == int(e.id))).all():
                            maliyet_yansit(ctx, l, net1 / c1)
                            l.maliyet_bekleniyor = False
                e.tl_tutar = k2(m1 * (_d(e.tl_birim_fiyat) if not maliyet_degisti and _d(e.tl_birim_fiyat) else net1))
                etkilenen.append(e)
                kodlar.append(y["urun_kodu"])

    # 3) Yeni satırlar yalnız kendi girişini oluşturur.
    for f in plan:
        if f.veri is None or not (f.eski is None or f.yeniden):
            continue
        y, veri = f.yeni, f.veri
        with _satirda(f):
            hizmet = y["hizmet_satiri"]
            c = _yeni_carpan(f.kart, y["birim"], hizmet)
            if f.eski is None:
                f.satir = M(aciklama=_t(veri.get("aciklama")) or None, barkod=_t(veri.get("barkod")) or None,
                            dagitima_kapali=bool(veri.get("dagitima_kapali")))
                b.satirlar.append(f.satir)
            e = f.satir
            for a, deger in y.items():
                setattr(e, a, deger)
            for a, deger in f.bilgi.items():
                setattr(e, a, deger)
            if y.get("irsaliye_satiri_id") or y.get("siparis_satiri_id"):
                e.siparis_satiri_id = _bag_farki(
                    s, ALIS, b, y.get("irsaliye_satiri_id"), y.get("siparis_satiri_id"), y["miktar"],
                    y["urun_kodu"], y["birim"],
                    (y.get("irsaliye_satiri_id") not in eski_iss) and (y.get("siparis_satiri_id") not in eski_ss))
                bag_degisti = True
            net = _net(y)
            if f.eski is None and veri.get("fifo_birim_maliyeti") not in (None, "", 0, "0"):
                net = _sayi(veri["fifo_birim_maliyeti"], "FIFO maliyet")
            temel = q(net / c)
            e.birim_carpani, e.tl_birim_fiyat, e.tl_tutar = c, net, k2(y["miktar"] * net)
            e.fifo_birim_maliyeti = temel
            lot_no = _t(veri.get("lot_no"))
            irs = _alis_irs_stoklu(s, e.irsaliye_satiri_id)
            if hizmet:
                e.lot_no = e.lot_girisi = None
            elif e.konsinye_teslim_satiri_id:
                e.lot_no, e.lot_girisi = None, "Konsinye kesin alım"
                s.flush()
                _konsinye_kur(s, "ALIS", b, e)
            elif irs is not None:
                e.lot_no, e.lot_girisi = lot_no or None, _t(irs.lot_girisi) or lot_no or None
                kesinlesecek.append(e)
            else:
                g = StokService.fatura_girisi(s, b.fatura_no, tarih, y["urun_kodu"], b.depo or "ANA DEPO",
                                              q(y["miktar"] * c), temel, tedarikci=tedarikci, lot_no=lot_no)
                e.lot_no, e.lot_girisi = lot_no or None, g["lot_girisi"]
            etkilenen.append(e)
            kodlar.append(y["urun_kodu"])
    s.flush()
    if kesinlesecek:
        AIS.fatura_satirlarini_kesinlestir(s, SimpleNamespace(satirlar=kesinlesecek))
    if bag_degisti:
        S._kaynak_durumlari(s, eski_ss, eski_iss, *eski_baslik)
        S._durumlari_guncelle(s, b)

    h = _kalem(s, b.fatura_no, b.cari_id)
    if "fatura_tarihi" in ctx.baslik:
        for g in s.scalars(select(StokHareketi).where(StokHareketi.belge_no == b.fatura_no,
                                                      StokHareketi.hareket_turu == "FATURA GİRİŞ")).all():
            g.tarih = tarih
            lot = s.get(StokLotu, g.lot_id) if g.lot_id else None
            if lot is not None:
                lot.giris_tarihi = tarih
                erken = [x for x in _lot_diger(s, lot, g) if x.tarih and x.tarih < tarih]
                if erken:
                    ctx.notlar.append(f"{lot.lot_no}: {len(erken)} hareket yeni giriş tarihinden önce kalıyor.")
        if h is not None:
            h.satis_tarihi = tarih

    satir_degisti = any(f.tur in ("yeni", "kaldirilan") or f.fiziksel or f.mali for f in plan)
    yeni_toplam, cari_sonuc = eski_toplam, {}
    if satir_degisti:
        t = S.toplam(b.satirlar)
        fark = k2(t["genel_toplam"]) - eski_hesap
        yeni_toplam = eski_toplam + fark
        if eski_toplam == eski_hesap:
            _toplam_yaz(b, t)
            b.tl_brut_toplam = t["genel_toplam"]
        else:
            ctx.notlar.append(f"Kayıtlı toplam ({eski_toplam}) ile satır toplamı ({eski_hesap}) arasındaki "
                              "eski fark korundu; yalnız değişiklik farkı uygulandı.")
            b.tl_genel_toplam = yeni_toplam
            b.tl_matrah = t["ara_toplam"] - t["iskonto"]
            b.tl_kdv = t["kdv"]
        _doviz_ara(b)
        if h is None and fark != 0:
            raise DuzeltmeHatasi(
                f"{b.fatura_no} için bu tedarikçide cari hareket bulunamadı; {fark} TL fark işlenemedi. "
                "Cari ekstrede belgenin hangi caride durduğunu kontrol edin.", alan="cari_id")
        cari_sonuc = cari_farki(ctx, h, fark, alis=True, tarih=tarih, eski_toplam=eski_toplam)
    if odeme_yeni is not None:
        from database.finans_service import FinansService

        if odeme_yeni > yeni_toplam:
            raise DuzeltmeHatasi("Ödeme tutarı fatura toplamından büyük olamaz.", alan="odeme_tutari")
        FinansService.fatura_odemesini_geri_al(s, b.fatura_no)
        b.odeme_tutari = odeme_yeni
        b.odeme_sekli = v.get("odeme_sekli") if odeme_yeni > 0 else None
        b.odeme_hesabi = v.get("odeme_hesabi") if odeme_yeni > 0 else None
        s.flush()
        if odeme_yeni > 0:
            FinansService.fatura_odemesi(s, b.fatura_no, tarih, odeme_yeni, b.odeme_sekli, b.odeme_hesabi,
                                         cari_id=b.cari_id)
        s.flush()
    if h is not None and (satir_degisti or odeme_yeni is not None) and (k2(cari_sonuc.get("once")) != k2(
            cari_sonuc.get("sonra")) or odeme_yeni is not None):
        acik = abs(k2(h.kalan_acik_tutar))
        b.durum = "KAPALI" if acik <= IKI else "AÇIK"
    b.row_version = ctx.surum + 1
    s.flush()
    if etkilenen or kodlar:
        from database.alis_stok_fiyat_service import (
            fatura_alis_fiyatlarini_uygula, stok_alis_fiyatini_yeniden_belirle)

        if etkilenen:
            fatura_alis_fiyatlarini_uygula(s, b, yalniz_kodlar={_t(e.urun_kodu) for e in etkilenen})
        for kod in sorted(set(kodlar) - {_t(e.urun_kodu) for e in etkilenen}):
            stok_alis_fiyatini_yeniden_belirle(s, kod)
    if satir_degisti or odeme_yeni is not None or {"fatura_tarihi", "cari_id", "sube_id"} & set(ctx.baslik):
        _muhasebe(ctx, "alis_faturasi_fisi")
    _satis_fisleri(ctx)
    return ctx.bitir(plan, eski_toplam, yeni_toplam, cari_sonuc), sorted(set(kodlar))


# ---------------------------------------------------------------- SATIŞ

def satis_yeni_net(b, yeni_brut):
    """Kayıtlı genel indirim/yuvarlamayı koruyarak yeni ürün netini hesaplar."""
    from database.satis_faturasi_service import SatisFaturasiService as S

    return k2(S.urun_net_toplam(b)) + k2(yeni_brut) - k2(S.toplam(b.satirlar)["genel_toplam"])


def satis_duzelt(fid, veriler, satirlar, tahsilatlar=None):
    from database import satis_lot_service as sls
    from database.access import yazma_zorunlu
    from database.models.satis_faturasi import SatisFaturasi
    from database.satis_faturasi_service import SatisFaturasiService as S

    yazma_zorunlu("satis_duzenleme")
    sls.sema_dene()
    ozet = icerik_ozeti(veriler, satirlar, tahsilatlar)
    beklenen = veriler.get("row_version")
    detay = None
    with get_session() as s:
        b = _belge_kilitle(s, SatisFaturasi, fid)
        no = b.fatura_no
        if b.durum == "İPTAL" or getattr(b, "is_deleted", False):
            raise ValueError("İptal edilmiş fatura düzenlenemez.")
        if not b.onaylandi:
            raise sls.cakisma(b)
        if not _tekrar_mi(s, SATIS, fid, veriler, ozet, beklenen):
            surum = _surum_denetle(b, beklenen)
            ctx = Baglam(s, SATIS, b, no, veriler, ozet, surum)
            detay = _satis_uygula(ctx, satirlar, tahsilatlar)
            if veriler.get("_guncelleme_kimligi") and sls._var(s):
                sls.istek_yaz(s, b.id, veriler["_guncelleme_kimligi"],
                              sls.istek_ozeti(veriler, satirlar, list(tahsilatlar or [])))
    _dis_denetim(SATIS, fid, no, detay)
    return _sonuc(S.getir(int(fid)), detay)


def _k_imza(liste):
    return sorted((int(t["teslim_satiri_id"] if isinstance(t, dict) else t.teslim_satiri_id),
                   q(t["miktar"] if isinstance(t, dict) else t.miktar)) for t in (liste or [])
                  if q(t["miktar"] if isinstance(t, dict) else t.miktar) > 0)


def _cikis_azalt(s, h, pay, t=None):
    from database import satis_lot_service as sls

    lot = _kilitli(s, StokLotu, h.lot_id) if h.lot_id else None
    if lot is not None:
        lot.kalan_miktar = _d(lot.kalan_miktar) + pay
    if q(pay) >= q(h.miktar):
        s.delete(h)
        if t:
            s.execute(delete(sls.T).where(sls.T.c.id == t["id"]))
        return True
    h.miktar = _d(h.miktar) - pay
    if t:
        s.execute(update(sls.T).where(sls.T.c.id == t["id"]).values(miktar=q(h.miktar)))
    return False


def _satis_cik(ctx, e, miktar, c, dagilim=None, tercih=""):
    from database import satis_lot_service as sls
    from database.stok_service import StokService

    s, b = ctx.s, ctx.b
    if dagilim:
        depo = sls._depo(s, b.depo or "ANA DEPO")
        kart = sls._kart_denetle(_kart(s, e.urun_kodu), e.urun_kodu)
        s.flush()
        lotlar = {lid: _kilitli(s, StokLotu, lid) for lid, _ in sorted(dagilim)}
        for l in lotlar.values():
            sls._lot_denetle(l, kart, depo)
        sls._talep_denetle(lotlar, dict(dagilim), b.fatura_tarihi, sls._hareketler(s, list(lotlar)))
    try:
        r = StokService.fatura_cikisi(s, b.fatura_no, b.fatura_tarihi, _t(e.urun_kodu), b.depo or "ANA DEPO",
                                      miktar, tercih, **({"kesin_lotlar": dagilim} if dagilim else {}))
    except ValueError as h:
        raise DuzeltmeHatasi(f"Stok yetersiz veya çıkış yapılamadı. {h}\nMiktarı azaltın veya stoğu olan "
                             "depoyu seçin.", alan="miktar") from h
    s.flush()
    if sls._var(s):
        for h in r["parcalar"]:
            sls._ekle(s, b, e, s.get(StokLotu, h.lot_id), sls.MANUEL if dagilim else sls.OTO, sls.UYGULANDI,
                      h.miktar, c, hareket_id=int(h.id), birim_maliyet=q(h.birim_maliyet))
    return list(r["parcalar"])


def _satis_uygula(ctx: Baglam, satirlar, tahsilatlar):
    from database import fatura_genel_toplam_service as gt, konsinye_satis_service as kss, satis_lot_service as sls
    from database.fon_service import FonService
    from database.models.satis_faturasi import SatisFaturasiSatiri as M
    from database.satis_faturasi_service import SatisFaturasiService as S
    from database.user_audit import stamp_update

    s, b, v = ctx.s, ctx.b, ctx.veriler
    if _t(v.get("fatura_no")) and _t(v["fatura_no"]) != _t(b.fatura_no):
        raise DuzeltmeHatasi(f"Onaylı faturanın kayıt numarası değiştirilemez; {b.fatura_no} olarak bırakın.",
                             alan="fatura_no")
    if tahsilatlar is not None:
        eski_t = sorted((k2(t.tutar), _t(t.hesap)) for t in b.tahsilatlar)
        yeni_t = sorted((k2(t.get("tutar")), _t(t.get("hesap"))) for t in tahsilatlar)
        if eski_t != yeni_t:
            raise DuzeltmeHatasi("Fatura düzeltmesi tahsilatları değiştirmez. Tahsilat değişikliğini ayrı "
                                 "kaydedin.", alan="tahsilat")
    eski_toplam = k2(S.net_toplam(b))
    eski_net, eski_brut = k2(S.urun_net_toplam(b)), k2(S.toplam(b.satirlar)["genel_toplam"])
    eski_irs = [int(x.irsaliye_satiri_id) for x in b.satirlar if x.irsaliye_satiri_id]
    tarih, depo_degisti = _ortak_baslik(ctx)
    for a in ("siparis_id", "irsaliye_id"):
        if v.get(a) and not getattr(b, a):
            ctx.yaz(a, int(v[a]))
    if "adres_metni" in v and (_t(b.adres_metni) or v.get("_adres_degisti")):
        ctx.metinler("adres_metni", "adres_tipi")
        if "adres_metni" in ctx.baslik and v.get("adres_no") not in (None, ""):
            b.adres_no = int(v["adres_no"])
    if v.get("sales_person_id") and int(v["sales_person_id"]) != int(b.sales_person_id or 0):
        from database.satis_personeli import secimi_dogrula

        try:
            pid, pad = secimi_dogrula(v["sales_person_id"], zorunlu=False)
        except ValueError:
            pid = None
        if pid:
            ctx.yaz("sales_person_id", pid)
            b.sales_person_full_name = pad

    plan = eslestir(b.satirlar, satirlar, v)
    cozumle(s, SATIS, b, M, plan, depo_degisti=depo_degisti)
    tahsis = sls.tahsisler(s, b.id)
    kons = kss.satis_tahsisleri(s, b.id)
    for f in plan:
        f.niyet, f.dagilim = None, None
        if f.veri is None:
            continue
        with _satirda(f, "lot_no"):
            f.niyet = sls._niyet(f.veri)
            if f.eski is None:
                continue
            sid = int(f.eski.id)
            tl, kl = tahsis.get(sid, []), kons.get(sid, [])
            manuel = bool(tl) and tl[0]["tur"] == sls.MANUEL
            if f.niyet == sls.MANUEL and manuel and not f.fiziksel:
                c = Decimal(tl[0]["carpan"])
                hedef = sum((q(t["miktar"]) for t in tl), SIFIR)
                d = sls.dagit(f.kart, f.yeni["miktar"], f.yeni["birim"], c, hedef, f.veri["lot_tahsisleri"])
                if sorted(d) == sorted((int(t["lot_id"]), q(t["miktar"])) for t in tl):
                    f.niyet = None
            if f.niyet == sls.OTO and not manuel and not f.veri.get("lot_temizle"):
                f.niyet = None
            if f.niyet:
                f.degisen["lot_no"] = True
                f.fiziksel = True
                if not (f.niyet == sls.MANUEL and manuel):
                    f.yeniden = True
            elif manuel and f.niyet is None and ("urun_kodu" in f.degisen or "birim" in f.degisen
                                                 or "depo" in f.degisen):
                raise sls.LotHatasi("Elle seçilmiş lot var. Ürün, birim veya depo değiştiği için lotu yeniden "
                                    "seçin ya da otomatik seçime dönün.")
            elif not manuel and _t(f.veri.get("lot_no")) and _t(f.veri.get("lot_no")) not in (
                    _t(f.eski.lot_no), _t(f.eski.lot_cikisi), sls.etiket(tl)) \
                    and not f.yeniden and not _hizmet(f.yeni):
                f.degisen["lot_no"] = True
                f.fiziksel = f.yeniden = True
            k_degisti = "konsinye_tahsisleri" in f.veri and _k_imza(f.veri["konsinye_tahsisleri"]) != _k_imza(kl)
            if k_degisti:
                f.degisen["konsinye"] = True
            if (kl or f.eski.konsinye_teslim_satiri_id or k_degisti) and (f.fiziksel or k_degisti):
                f.fiziksel = f.yeniden = True

    # Genel indirim / masraf
    g_tur = gt.islem_turunu_normalize(v.get("genel_islem_turu", b.genel_islem_turu))
    g_tutar = k2(v.get("genel_islem_tutari", b.genel_islem_tutari))
    g_yuv = k2(v.get("invoice_rounding_adjustment", b.invoice_rounding_adjustment))
    genel_degisti = (g_tur, g_tutar, g_yuv) != (gt.islem_turunu_normalize(b.genel_islem_turu),
                                                k2(b.genel_islem_tutari), k2(b.invoice_rounding_adjustment))
    if genel_degisti and "tl_genel_toplam" in v and k2(v["tl_genel_toplam"]) == k2(S.urun_net_toplam(b)) \
            and not any(f.tur in ("yeni", "kaldirilan") or f.mali or "miktar" in f.degisen for f in plan):
        genel_degisti = False  # form aynı neti farklı biçimde ifade ediyor
    if genel_degisti:
        ctx.baslik["genel_islem"] = (f"{b.genel_islem_turu or ''} {k2(b.genel_islem_tutari)}", f"{g_tur} {g_tutar}")
    if not _degisiklik_var(ctx, plan):
        return None

    harita = _satis_hareketleri(s, b)
    bag_degisti = False

    def iade_kontrol(f, hedef, tam):
        kayitlar = _satis_iadeleri(s, int(f.eski.id))
        aktif = [(n, x) for n, d, x in kayitlar if d != "İPTAL"]
        if tam and (aktif or (kayitlar and f.veri is None)):
            nolar = ", ".join(sorted({n for n, *_ in kayitlar})[:3])
            raise DuzeltmeHatasi(f"Bu satıra {nolar} satış iadesi bağlı. Satırı koruyun veya önce iadeyi düzeltin.",
                                 alan="urun_kodu" if f.veri else "miktar")
        iade = sum((q(_d(x.miktar) * (_d(x.birim_carpani) or 1)) for _, x in aktif), SIFIR)
        if hedef < iade:
            raise DuzeltmeHatasi(f"Miktar, iade edilen {_m(iade)} temel birimin altına indirilemez "
                                 f"({aktif[0][0]}).", alan="miktar")

    for f in plan:
        if f.eski is None or not f.yeniden:
            continue
        e, sid = f.eski, int(f.eski.id)
        with _satirda(f):
            iade_kontrol(f, SIFIR, True)
            f.eski_kons = [{"teslim_satiri_id": t.teslim_satiri_id, "kaynak_lot_id": t.kaynak_lot_id,
                            "miktar": t.miktar} for t in kons.get(sid, [])]
            for h in harita.pop(sid, []):
                _cikis_azalt(s, h, _d(h.miktar))
            s.flush()
            if kons.get(sid):
                kss.satis_tahsislerini_geri_al(s, int(b.id), satir_id=sid)
                for t in kons[sid]:
                    s.delete(t)
            if tahsis.get(sid):
                s.execute(delete(sls.T).where(sls.T.c.satir_id == sid))
            if e.irsaliye_satiri_id or e.siparis_satiri_id:
                _bag_farki(s, SATIS, b, e.irsaliye_satiri_id, e.siparis_satiri_id, -_d(e.miktar),
                           e.urun_kodu, e.birim, False)
                bag_degisti = True
            if e.konsinye_teslim_satiri_id:
                _konsinye_coz(s, "SATIS", b, sid)
            if f.veri is None:
                b.satirlar.remove(e)
    s.flush()

    def mali_yaz(f):
        e = f.satir
        d = S._satir_doviz_alanlari({**f.yeni, "tl_esas": True}, _d(b.kur) or Decimal("1"), _pb(b))
        e.tl_birim_fiyat, e.tl_tutar = d["tl_birim_fiyat"], d["tl_tutar"]
        if f.veri.get("manuel_fiyat") is not None and "birim_fiyat" in f.degisen:
            e.manuel_fiyat = bool(f.veri["manuel_fiyat"])

    # Azaltmalar önce işlenir; serbest kalan stok aynı kayıtta kullanılabilir.
    yerinde = [f for f in plan if f.eski is not None and f.veri is not None and not f.yeniden and f.tur != "ayni"]
    yerinde.sort(key=lambda f: f.yeni["miktar"] - _d(f.eski.miktar))
    for f in yerinde:
        e, y, sid = f.eski, f.yeni, int(f.eski.id)
        with _satirda(f):
            tl = tahsis.get(sid, [])
            manuel = bool(tl) and tl[0]["tur"] == sls.MANUEL
            c0 = Decimal(tl[0]["carpan"]) if manuel else _carpan(s, e, f.kart)
            c1 = _yeni_carpan(f.kart, y["birim"], _hizmet(e)) if "birim" in f.degisen else c0
            m0, m1 = _d(e.miktar), y["miktar"]
            t0, t1 = q(m0 * c0), q(m1 * c1)
            ir = sls._irsaliye_cikmis(s, b, e)
            if e.irsaliye_satiri_id or e.siparis_satiri_id:
                if "birim" in f.degisen:
                    raise DuzeltmeHatasi(f"Kaynak belgeye bağlı satırın birimi {e.birim} kalmalıdır.", alan="birim")
                if m1 != m0:
                    _bag_farki(s, SATIS, b, e.irsaliye_satiri_id, e.siparis_satiri_id, m1 - m0,
                               y["urun_kodu"], y["birim"], False)
                    bag_degisti = True
            if f.fiziksel:
                iade_kontrol(f, t1, False)
            _alanlari_yaz(f)
            if f.mali or f.fiziksel:
                mali_yaz(f)
            if not f.fiziksel or _hizmet(e):
                continue
            if ir is not None:
                if f.niyet == sls.MANUEL:
                    raise sls.LotHatasi(f"Stok {ir.irsaliye_no} irsaliyesiyle çıkmış. Lotu irsaliyede düzeltin.")
                sls.irsaliye_bagla(s, b, e, ir)
                continue
            hs = list(harita.get(sid, []))
            if not hs and t0 > 0:
                raise DuzeltmeHatasi("Bu eski satırın stok çıkışı bulunamadı. Miktarı koruyup ek miktarı yeni "
                                     "satır olarak girin.", alan="miktar")
            tmap = {t["hareket_id"]: t for t in tl}
            if manuel:
                istekler = f.veri["lot_tahsisleri"] if f.niyet == sls.MANUEL else [
                    {"lot_id": t["lot_id"], "miktar": q(t["miktar"])} for t in tl]
                hedef = dict(sls.dagit(f.kart, m1, y["birim"], c1, t1, istekler))
                for h in list(hs):
                    fazla = q(h.miktar) - hedef.get(int(h.lot_id), SIFIR)
                    if fazla > 0 and _cikis_azalt(s, h, fazla, tmap.get(h.id)):
                        hs.remove(h)
                s.flush()
                mevcut = {int(h.lot_id): h for h in hs}
                for lid, m in hedef.items():
                    h = mevcut.get(lid)
                    ek = m - (q(h.miktar) if h is not None else SIFIR)
                    if ek <= 0:
                        continue
                    yeni = _satis_cik(ctx, e, ek, c1, [(lid, ek)])[0]
                    if h is None:
                        hs.append(yeni)
                    else:
                        s.execute(delete(sls.T).where(sls.T.c.hareket_id == int(yeni.id)))
                        h.miktar = _d(h.miktar) + ek
                        s.delete(yeni)
                        s.execute(update(sls.T).where(sls.T.c.id == tmap[h.id]["id"]).values(miktar=q(h.miktar)))
            elif t1 < t0:
                kalan = t0 - t1
                for h in reversed(list(hs)):
                    if kalan <= 0:
                        break
                    pay = min(kalan, q(h.miktar))
                    if _cikis_azalt(s, h, pay, tmap.get(h.id)):
                        hs.remove(h)
                    kalan -= pay
            elif t1 > t0:
                s.flush()
                hs += _satis_cik(ctx, e, t1 - t0, c1, tercih=e.lot_no or "")
            e.birim_carpani = c1
            if sls._var(s):
                s.execute(update(sls.T).where(sls.T.c.satir_id == sid).values(
                    belge_miktar=q(m1), belge_birim=(e.birim or "Adet")[:20], carpan=str(c1)[:60]))
            e.lot_cikisi = _cikis_metni(s, hs)
            e.fifo_birim_maliyeti = _ort_maliyet(hs)
            if manuel:
                e.lot_no = sls.etiket(sls.tahsisler(s, b.id).get(sid))[:100]
            s.flush()

    yeniler = [f for f in plan if f.veri is not None and (f.eski is None or f.yeniden)]
    yeniler.sort(key=lambda f: 0 if f.niyet == sls.MANUEL else 1)
    for f in yeniler:
        y, veri = f.yeni, f.veri
        with _satirda(f):
            hizmet = y["hizmet_satiri"]
            c = _yeni_carpan(f.kart, y["birim"], hizmet)
            if f.eski is None:
                f.satir = M(aciklama=_t(veri.get("aciklama")) or None, barkod=_t(veri.get("barkod")) or None,
                            manuel_fiyat=bool(veri.get("manuel_fiyat")),
                            dagitima_kapali=bool(veri.get("dagitima_kapali") or veri.get("fiyat_kilitli")))
                b.satirlar.append(f.satir)
            e = f.satir
            for a, deger in y.items():
                setattr(e, a, deger)
            for a, deger in f.bilgi.items():
                setattr(e, a, deger)
            for a in ("son_alis_birim_maliyeti", "ortalama_birim_maliyeti", "agirlikli_ortalama_birim_maliyeti"):
                setattr(e, a, _sayi(veri.get(a) or 0, "Maliyet"))
            ref = veri.get("referans_birim_fiyat")
            e.referans_birim_fiyat = None if ref in (None, "") else _sayi(ref, "Referans fiyat")
            mali_yaz(f)
            e.birim_carpani = c
            tercih = _t(veri.get("lot_no"))
            if f.eski is not None and "lot_no" not in f.degisen:
                tercih = ""
            e.lot_no, e.lot_cikisi = (tercih or None), None
            if y.get("irsaliye_satiri_id") or y.get("siparis_satiri_id"):
                e.siparis_satiri_id = _bag_farki(s, SATIS, b, y.get("irsaliye_satiri_id"),
                                                 y.get("siparis_satiri_id"), y["miktar"], y["urun_kodu"],
                                                 y["birim"], True)
                bag_degisti = True
            s.flush()
            temel = q(y["miktar"] * c)
            if hizmet:
                if f.niyet == sls.MANUEL:
                    raise sls.LotHatasi("Hizmet satırına lot seçilemez.")
                e.lot_no, e.lot_cikisi, e.fifo_birim_maliyeti = None, "Hizmet — stok yok", SIFIR
                continue
            if e.konsinye_teslim_satiri_id:
                from database.models.konsinye import KonsinyeTeslimSatiri

                _konsinye_kur(s, "SATIS", b, e)
                ks = s.get(KonsinyeTeslimSatiri, int(e.konsinye_teslim_satiri_id))
                e.lot_cikisi = "Konsinye stokundan"
                e.fifo_birim_maliyeti = _d(getattr(ks, "fifo_birim_maliyet", 0))
                continue
            ir = sls._irsaliye_cikmis(s, b, e)
            if ir is not None:
                if f.niyet == sls.MANUEL:
                    raise sls.LotHatasi(f"Stok {ir.irsaliye_no} irsaliyesiyle çıkmış; lot seçilemez.")
                e.lot_cikisi = "İrsaliye stokundan"
                e.fifo_birim_maliyeti = S.irsaliye_birim_maliyeti(s, e) or SIFIR
                sls.irsaliye_bagla(s, b, e, ir)
                continue
            k_istek = veri["konsinye_tahsisleri"] if "konsinye_tahsisleri" in veri else getattr(f, "eski_kons", [])
            if _k_imza(k_istek):
                kss.satis_tahsislerini_yaz(s, b, [(e, {"konsinye_tahsisleri": k_istek})], satir_bazli=True)
                kl = kss.satis_tahsisleri(s, b.id).get(int(e.id), [])
                kss.kaynaklari_kilitle(s, {e.id: kl})
                kesin = None
                if f.niyet == sls.MANUEL:
                    kesin = sls.dagit(f.kart, y["miktar"], y["birim"], c,
                                      temel - sum((q(t.miktar) for t in kl), SIFIR), veri["lot_tahsisleri"])
                    for lid, m in kesin:
                        lot = s.get(StokLotu, lid)
                        sls._lot_denetle(lot, f.kart, sls._depo(s, b.depo))
                        sls._ekle(s, b, e, lot, sls.MANUEL, sls.TASLAK, m, c)
                r = kss.satis_satirini_cikar(s, b, e, kl, temel, False, **({"kesin_lotlar": kesin} if kesin else {}))
                if kesin:
                    sls.cikisi_bagla(s, b, e, sls.tahsisler(s, b.id).get(int(e.id)), r, c)
                e.lot_cikisi, e.fifo_birim_maliyeti = r["lot_cikisi"], r["fifo_birim_maliyeti"]
                continue
            dagilim = sls.dagit(f.kart, y["miktar"], y["birim"], c, temel, veri["lot_tahsisleri"]) \
                if f.niyet == sls.MANUEL else None
            hs = _satis_cik(ctx, e, temel, c, dagilim, tercih)
            e.lot_cikisi, e.fifo_birim_maliyeti = _cikis_metni(s, hs), _ort_maliyet(hs)
            if dagilim:
                e.lot_no = sls.etiket(sls.tahsisler(s, b.id).get(int(e.id)))[:100]
    s.flush()
    if bag_degisti:
        S._durumlari_guncelle(s, b, onceki_irsaliye_satirlari=eski_irs)

    h = _kalem(s, b.fatura_no, b.cari_id)
    if "fatura_tarihi" in ctx.baslik:
        for g in s.scalars(select(StokHareketi).where(StokHareketi.belge_no == b.fatura_no,
                                                      StokHareketi.hareket_turu == "FATURA ÇIKIŞ")):
            g.tarih = tarih
        if h is not None:
            h.satis_tarihi = tarih

    satir_degisti = genel_degisti or any(f.tur in ("yeni", "kaldirilan") or f.fiziksel or f.mali for f in plan)
    yeni_toplam, cari_sonuc = eski_toplam, {}
    if satir_degisti or "fatura_tarihi" in ctx.baslik:
        if satir_degisti:
            t = S.toplam(b.satirlar)
            brut = k2(t["genel_toplam"])
            if "tl_genel_toplam" in v and v["tl_genel_toplam"] is not None and "genel_islem_turu" in v \
                    and abs(k2(v.get("tl_brut_toplam", brut)) - brut) <= Decimal("0.05"):
                alanlar = {**v, "para_birimi": _pb(b), "kur": b.kur, "kur_tarihi": b.kur_tarihi,
                           "kur_turu": b.kur_turu, "kur_kaynagi": b.kur_kaynagi,
                           "kur_sabitlendi": b.kur_sabitlendi, "borc_esasi": b.borc_esasi}
                S._doviz_alanlarini_yaz(b, alanlar, t)
            else:
                _toplam_yaz(b, t)
                b.tl_brut_toplam = brut
                b.tl_genel_toplam = (k2(gt.net_hesapla(brut, g_tur, g_tutar) + g_yuv) if genel_degisti
                                     else eski_net + brut - eski_brut)
                if genel_degisti:
                    b.genel_islem_turu = v.get("genel_islem_turu", b.genel_islem_turu)
                    b.genel_islem_tutari, b.invoice_rounding_adjustment = g_tutar, g_yuv
                elif g_tutar:
                    b.genel_islem_orani = gt.tutardan_oran(brut, g_tutar)
                if b.rounding_applied:
                    b.rounding_target_total = b.tl_genel_toplam
                _doviz_ara(b)
        FonService.satis_onayi_geri_alindi(s, b, f"Fatura düzeltmesi {b.fatura_no}")
        ek = FonService.ek_bedel_uygula(s, b)
        s.flush()
        FonService.ek_bedel_kaydet(s, b, ek)
        s.flush()
        FonService.satis_onaylandi(s, b)
        yeni_toplam = k2(S.net_toplam(b))
        if h is None and yeni_toplam != eski_toplam and eski_toplam:
            raise DuzeltmeHatasi(f"{b.fatura_no} için bu müşteride cari hareket bulunamadı. Cari ekstrede "
                                 "belgenin hangi caride durduğunu kontrol edin.", alan="cari_id")
        cari_sonuc = cari_farki(ctx, h, yeni_toplam - eski_toplam, alis=False, tarih=tarih, eski_toplam=eski_toplam)
        if b.durum == "KAPALI" and k2(cari_sonuc.get("acik")) > 0:
            b.durum = "AÇIK"
    b.row_version = ctx.surum + 1
    stamp_update(b)
    s.flush()
    if satir_degisti or {"fatura_tarihi", "cari_id", "sube_id"} & set(ctx.baslik):
        _muhasebe(ctx, "satis_faturasi_fisi")
    return ctx.bitir(plan, eski_toplam, yeni_toplam, cari_sonuc)


# ---------------------------------------------------------------- SATIŞ İADESİ

def iade_uygun(belge, veriler, odeme_alani="iade_odeme_tutari") -> bool:
    """Para birimi, kur veya gömülü iade ödemesi açıkça değişen kayıtlarda mevcut tam akış kullanılır."""
    if belge is None:
        return False
    pb = (veriler.get("para_birimi") or _pb(belge)).upper()
    if ("TRY" if pb == "TL" else pb) != _pb(belge):
        return False
    if _pb(belge) != "TRY" and veriler.get("kur") not in (None, "") and q(veriler["kur"]) != q(belge.kur):
        return False
    if odeme_alani in veriler and k2(veriler.get(odeme_alani)) != k2(getattr(belge, odeme_alani)):
        return False
    return True


def _iade_girisleri(s, iade):
    s.flush()
    havuz = list(s.execute(select(StokHareketi, StokLotu, StokKarti.stok_kodu)
                           .join(StokKarti, StokKarti.id == StokHareketi.stok_id)
                           .outerjoin(StokLotu, StokLotu.id == StokHareketi.lot_id)
                           .where(StokHareketi.belge_no == iade.iade_no, StokHareketi.hareket_turu == "İADE GİRİŞ")
                           .order_by(StokHareketi.id)).all())
    sonuc = {}
    satirlar = sorted(iade.satirlar, key=lambda x: x.id)
    for e in satirlar:
        aday = [r for r in havuz if r[2] == _t(e.urun_kodu)]
        if sum(1 for x in satirlar if _t(x.urun_kodu) == _t(e.urun_kodu)) == 1:
            secilen = aday
        else:
            secilen = []
            for no, m in _parcalar(e.lot_no):
                r = next((r for r in aday if r not in secilen and r[1] is not None and r[1].lot_no == no
                          and q(r[0].miktar) == m), None)
                if r is not None:
                    secilen.append(r)
            if not secilen:
                hedef = q(_d(e.miktar) * (_d(e.birim_carpani) or 1))
                for r in aday:
                    if hedef > 0 and q(r[0].miktar) <= hedef:
                        secilen.append(r)
                        hedef -= q(r[0].miktar)
        for r in secilen:
            havuz.remove(r)
        sonuc[int(e.id)] = [r[0] for r in secilen]
    return sonuc


def _iade_azalt(ctx, e, hs, miktar):
    from database import satis_lot_service as sls

    s = ctx.s
    for h in reversed(list(hs)):
        if miktar <= 0:
            break
        pay = min(miktar, q(h.miktar))
        lot = _kilitli(s, StokLotu, h.lot_id) if h.lot_id else None
        if lot is not None:
            if q(lot.kalan_miktar) < pay:
                diger = _lot_diger(s, lot, h)
                raise DuzeltmeHatasi(
                    f"İadeyle giren {lot.lot_no} lotunda {_m(lot.kalan_miktar)} kaldı, {_m(pay)} geri alınmak "
                    "isteniyor. Miktarı kullanılmamış kısım kadar azaltın.", alan="miktar", bagli=_bagli_liste(diger))
            lot.kalan_miktar = _d(lot.kalan_miktar) - pay
        if e.kaynak_fatura_satiri_id and sls._var(s):
            kalan = pay
            for r in s.execute(select(sls.I).where(sls.I.c.iade_no == ctx.no, sls.I.c.lot_id == h.lot_id,
                                                   sls.I.c.satir_id == int(e.kaynak_fatura_satiri_id))
                               .order_by(sls.I.c.id.desc())).mappings().all():
                al = min(kalan, q(r["miktar"]))
                if al <= 0:
                    break
                if al == q(r["miktar"]):
                    s.execute(delete(sls.I).where(sls.I.c.id == r["id"]))
                else:
                    s.execute(update(sls.I).where(sls.I.c.id == r["id"]).values(miktar=q(r["miktar"]) - al))
                kalan -= al
        if pay == q(h.miktar):
            s.delete(h)
            hs.remove(h)
            s.flush()
            if lot is not None and (lot.tedarikci or "") == "SATIŞ İADESİ":
                _lotu_bosalt(s, lot)
        else:
            h.miktar = _d(h.miktar) - pay
        miktar -= pay
    s.flush()


def _son_hareket(s):
    s.flush()
    return int(s.scalar(select(func.max(StokHareketi.id))) or 0)


def satis_iade_duzelt(s, b, veriler, satirlar):
    from database import satis_iade_odeme_service as odeme, satis_lot_service as sls
    from database.fon_service import FonService
    from database.models.satis_faturasi import SatisFaturasiSatiri
    from database.models.satis_iade_faturasi import SatisIadeFaturasiSatiri as M
    from database.satis_iade_faturasi_service import SatisIadeFaturasiService as S

    ozet = icerik_ozeti(veriler, satirlar)
    beklenen = veriler.get("surum_imzasi")
    if _tekrar_mi(s, SATIS_IADE, b.id, veriler, ozet, beklenen):
        return None
    imza = surum_imzasi(b)
    if beklenen and beklenen != imza:
        raise DuzeltmeHatasi("Bu iade başka bir kullanıcı tarafından değiştirilmiş. Belgeyi yeniden açın.")
    ctx = Baglam(s, SATIS_IADE, b, b.iade_no, veriler, ozet, imza)
    eski_toplam = k2(S.toplam(b.satirlar)["genel_toplam"] + S.ek_fon_bedeli_toplami(b))
    tarih, depo_degisti = _ortak_baslik(ctx, "iade_tarihi")
    if veriler.get("kaynak_fatura_id"):
        ctx.yaz("kaynak_fatura_id", int(veriler["kaynak_fatura_id"]))
    plan = eslestir(b.satirlar, satirlar, veriler)
    cozumle(s, SATIS_IADE, b, M, plan, depo_degisti=depo_degisti)
    for f in plan:
        if f.eski is not None and f.veri is not None and "kaynak_yok_onay" in f.veri \
                and bool(f.veri["kaynak_yok_onay"]) != bool(f.eski.kaynak_yok_onay):
            f.bilgi["kaynak_yok_onay"] = bool(f.veri["kaynak_yok_onay"]) or None
            for a in ("kaynak_yok_gerekce", "kaynak_yok_kullanici", "kaynak_yok_tarih"):
                f.bilgi[a] = f.veri.get(a) or None
    if not _degisiklik_var(ctx, plan):
        return None
    odemeler = odeme.odemeler_oturum(s, b.id)
    harita = _iade_girisleri(s, b)

    def gir(f, miktar, maliyet, kaynak, lot=""):
        son = _son_hareket(s)
        r = S._iade_girisi(s, b.iade_no, tarih, f.yeni["urun_kodu"], b.depo, miktar, maliyet, lot, kaynak)
        s.flush()
        return r, list(s.scalars(select(StokHareketi).where(
            StokHareketi.id > son, StokHareketi.belge_no == b.iade_no).order_by(StokHareketi.id)))

    for f in plan:
        if f.eski is not None and f.yeniden:
            with _satirda(f):
                hs = harita.get(int(f.eski.id), [])
                _iade_azalt(ctx, f.eski, hs, sum((q(h.miktar) for h in hs), SIFIR))
                if f.veri is None:
                    b.satirlar.remove(f.eski)
    for f in plan:
        if f.veri is None or f.tur == "ayni":
            continue
        y, veri = f.yeni, f.veri
        with _satirda(f):
            kid = y.get("kaynak_fatura_satiri_id")
            kaynak = s.get(SatisFaturasiSatiri, kid) if kid else None
            if f.eski is not None and not f.yeniden:
                e = f.eski
                c0 = _carpan(s, e, f.kart)
                c1 = _yeni_carpan(f.kart, y["birim"]) if "birim" in f.degisen else c0
                delta = q(y["miktar"] * c1) - q(_d(e.miktar) * c0)
                hs = harita.get(int(e.id), [])
                if delta < 0:
                    _iade_azalt(ctx, e, hs, -delta)
                elif delta > 0:
                    hs += gir(f, delta, e.fifo_birim_maliyeti, kaynak)[1]
                _alanlari_yaz(f)
                if delta:
                    e.birim_carpani = c1
                    e.lot_no = _cikis_metni(s, hs)
                continue
            if kid and (kaynak is None or int(kaynak.fatura.cari_id) != int(b.cari_id)
                        or not kaynak.fatura.onaylandi or kaynak.fatura.durum == "İPTAL"):
                raise DuzeltmeHatasi("Kaynak satış satırı bu müşterinin onaylı bir satışı değil. Başka kaynak seçin.")
            maliyet, kaynak = S._fifo_maliyet_coz(s, {**veri, **y}, b.depo)
            c = None
            if kaynak is not None and _birim_esit(kaynak.birim, y["birim"]):
                c = sls.kayitli_carpan(sls.tahsisler(s, kaynak.fatura_id).get(int(kaynak.id))) \
                    or S._kayitli_carpan(kaynak)
            c = _d(c) if c else _yeni_carpan(f.kart, y["birim"])
            lot = _t(veri.get("lot_no"))
            r, _hs = gir(f, q(y["miktar"] * c), maliyet, kaynak, "" if ":" in lot else lot)
            if f.eski is None:
                f.satir = M()
                b.satirlar.append(f.satir)
            e = f.satir
            for a, deger in {**y, **f.bilgi}.items():
                setattr(e, a, deger)
            onceki = veri.get("onceki_alis_fiyati")
            e.onceki_alis_fiyati = _sayi(onceki, "Önceki alış") if onceki not in (None, "") else None
            e.onceki_fatura_no = veri.get("onceki_fatura_no") or None
            e.kaynak_yok_onay = bool(veri.get("kaynak_yok_onay")) or None
            for a in ("kaynak_yok_gerekce", "kaynak_yok_kullanici", "kaynak_yok_tarih"):
                setattr(e, a, veri.get(a) or None)
            e.fifo_birim_maliyeti, e.birim_carpani, e.lot_no = r["fifo_birim_maliyeti"], c, r["lot_girisi"]
            if kaynak is not None:
                e.kaynak_fatura_satiri_id = kaynak.id
    s.flush()
    if "iade_tarihi" in ctx.baslik:
        for g in s.scalars(select(StokHareketi).where(StokHareketi.belge_no == b.iade_no,
                                                      StokHareketi.hareket_turu == "İADE GİRİŞ")):
            g.tarih = tarih
    degisti = any(f.tur in ("yeni", "kaldirilan") or f.fiziksel or f.mali for f in plan) \
        or "iade_tarihi" in ctx.baslik
    yeni_toplam, cari = eski_toplam, {}
    if degisti:
        t = S.toplam(b.satirlar)
        _toplam_yaz(b, {a: k2(x) for a, x in t.items()})
        s.flush()
        FonService.iade_kaydedildi(s, b)
        s.flush()
        yeni_toplam = k2(t["genel_toplam"] + S.ek_fon_bedeli_toplami(b))
        if k2(b.iade_odeme_tutari) > yeni_toplam:
            raise DuzeltmeHatasi(f"Yeni iade toplamı ({yeni_toplam}) müşteriye ödenmiş "
                                 f"{k2(b.iade_odeme_tutari)} tutarının altında. Tutarı artırın veya önce iade "
                                 "ödemesini düzeltin.", alan="toplam")
        if odemeler:
            gruplar = odeme._kaynak_gruplari(s, b)
            odenen: dict = {}
            for r in odemeler:
                odenen[r.kaynak_fatura_id] = odenen.get(r.kaynak_fatura_id, SIFIR) + _d(r.tutar)
            for kfid, tutar in odenen.items():
                if tutar > k2(gruplar.get(kfid, {}).get("tutar", SIFIR)) + IKI:
                    raise DuzeltmeHatasi(f"Yeni iade tutarı, bu kaynak için müşteriye ödenmiş {k2(tutar)} "
                                         "tutarının altında.")
        cari = alacak_farki(ctx, yeni_toplam - eski_toplam, tarih, "Satış İadesi", "alacak",
                            lambda x: S._iade_kapatma_dagitim(s, b, x))
        if _pb(b) != "TRY":
            from database.models.cari import CariIslem

            # Satış iadesinde döviz ara toplamı iskonto düşülmeden tutulur.
            b.doviz_ara_toplam = k2(sum((_d(x.miktar) * _d(x.birim_fiyat_doviz) for x in b.satirlar), SIFIR))
            ek = _d(S.ek_fon_bedeli_toplami(b))
            ci = s.scalar(select(CariIslem).where(
                CariIslem.belge_no == b.iade_no, CariIslem.cari_id == b.cari_id,
                CariIslem.islem_turu == "Satış İadesi").order_by(CariIslem.id))
            if ci is not None:
                ci.para_birimi, ci.kur = _pb(b), _d(b.kur)
                ci.borc_esasi = b.borc_esasi or "TL_SABIT"
                ci.doviz_alacak = b.doviz_ara_toplam + (k2(ek / _d(b.kur)) if ek > 0 and _d(b.kur) > 0 else SIFIR)
        b.durum = "KAPALI" if k2(b.iade_odeme_tutari) >= yeni_toplam else "AÇIK"
        if odemeler:
            odeme._durum_yenile(s, b)
        _muhasebe(ctx, "satis_iade_fisi")
    return ctx.bitir(plan, eski_toplam, yeni_toplam, cari)


# ---------------------------------------------------------------- ALIŞ İADESİ

def alis_iade_duzelt(s, b, veriler, satirlar):
    from database import alis_iade_faturasi_service as mod
    from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
    from database.models.alis_iade_faturasi import AlisIadeFaturasiSatiri as M, AlisIadeKaynakDagilimi as D
    from database.models.cari import SatisHareketi

    S = mod.AlisIadeFaturasiService
    ozet = icerik_ozeti(veriler, satirlar)
    beklenen = veriler.get("row_version")
    if _tekrar_mi(s, ALIS_IADE, b.id, veriler, ozet, beklenen):
        return None
    surum = int(b.row_version or 1)
    if beklenen is not None and int(beklenen) != surum:
        raise mod.IadeDegisti("Bu iade başka bir kullanıcı tarafından değiştirilmiş. Belgeyi yeniden açın.")
    ctx = Baglam(s, ALIS_IADE, b, b.iade_no, veriler, ozet, surum)
    eski_toplam = k2(S.belge_toplami(b)["genel_toplam"])
    tarih, depo_degisti = _ortak_baslik(ctx, "iade_tarihi")
    ctx.metinler("iade_nedeni")
    if veriler.get("kaynak_fatura_id"):
        ctx.yaz("kaynak_fatura_id", int(veriler["kaynak_fatura_id"]))
    satirlar = [dict(v) for v in satirlar]
    for v in satirlar:
        ks = [k for k in (v.get("kaynaklar") or []) if k.get("kaynak_fatura_satiri_id")]
        if ks and not v.get("kaynak_fatura_satiri_id"):
            v["kaynak_fatura_satiri_id"] = ks[0]["kaynak_fatura_satiri_id"]
    plan = eslestir(b.satirlar, satirlar, veriler)
    cozumle(s, ALIS_IADE, b, M, plan, depo_degisti=depo_degisti)

    def kaynak_imza(liste):
        r: dict = {}
        for k, m in liste:
            if k:
                r[int(k)] = r.get(int(k), SIFIR) + q(m)
        return r

    for f in plan:
        if f.eski is None or f.veri is None:
            continue
        ks = f.veri.get("kaynaklar") or []
        if ks and kaynak_imza((k.get("kaynak_fatura_satiri_id"), k.get("miktar")) for k in ks) != kaynak_imza(
                (d.kaynak_fatura_satiri_id, d.miktar) for d in f.eski.dagilimlar):
            f.degisen["kaynaklar"] = True
            f.fiziksel = True
        if f.fiziksel:
            f.yeniden = True
    if not _degisiklik_var(ctx, plan):
        return None
    depo = _depo(s, b.depo)
    for f in plan:
        if f.eski is None or not f.yeniden:
            continue
        e = f.eski
        with _satirda(f):
            f.eski_kaynak = kaynak_imza((d.kaynak_fatura_satiri_id, d.miktar) for d in e.dagilimlar)
            if not e.dagilimlar:
                raise DuzeltmeHatasi("Bu eski iade satırının stok çıkış kaydı yok. Satırı koruyup yeni satır ekleyin.")
            for d in list(e.dagilimlar):
                h = s.get(StokHareketi, d.stok_hareket_id) if d.stok_hareket_id else None
                if h is not None:
                    _cikis_azalt(s, h, _d(h.miktar))
                e.dagilimlar.remove(d)
            if f.veri is None:
                b.satirlar.remove(e)
    s.flush()
    kullanim: dict = {}
    for e in b.satirlar:
        for d in e.dagilimlar:
            if d.kaynak_fatura_satiri_id and d.lot_id:
                kullanim[int(d.kaynak_fatura_satiri_id)] = kullanim.get(int(d.kaynak_fatura_satiri_id), SIFIR) \
                    + _d(d.temel_miktar)
    for f in plan:
        if f.veri is None or f.tur == "ayni":
            continue
        if f.eski is not None and not f.yeniden:
            _alanlari_yaz(f)
            continue
        y, veri = f.yeni, f.veri
        with _satirda(f):
            c = _yeni_carpan(f.kart, y["birim"])
            temel = q(y["miktar"] * c)
            if f.eski is None:
                f.satir = M(fifo_birim_maliyeti=SIFIR, barkod=veri.get("barkod") or None)
                b.satirlar.append(f.satir)
            e = f.satir
            for a, deger in {**y, **f.bilgi}.items():
                setattr(e, a, deger)
            e.birim_carpani, e.temel_miktar = c, temel
            ks = kaynak_imza((k.get("kaynak_fatura_satiri_id"), k.get("miktar")) for k in veri.get("kaynaklar") or [])
            if e.kaynak_fatura_satiri_id:
                if not ks:
                    onceki = getattr(f, "eski_kaynak", {})
                    ks = onceki if len(onceki) > 1 else {int(e.kaynak_fatura_satiri_id): q(y["miktar"])}
                if sum(ks.values(), SIFIR) != q(y["miktar"]):
                    raise DuzeltmeHatasi("Kaynak dağılımı satır miktarına eşit olmalı. Kaynakları yeniden seçin.")
                kaynak = S._kaynak_dogrula(s, int(e.kaynak_fatura_satiri_id), b.cari_id, e.urun_kodu)
                from database.alis_faturasi_service import AlisFaturasiService

                e.kaynak_durumu = mod.KAYNAKLI
                e.kaynak_birim_fiyat = AlisFaturasiService._net_birim_maliyet(
                    kaynak.birim_fiyat, kaynak.iskonto_orani, kaynak.iskonto_orani_2 or 0, kaynak.iskonto_orani_3 or 0)
                e.kaynak_kur, e.kaynak_para_birimi = _d(kaynak.fatura.kur or 1), _pb(kaynak.fatura)
                e.kaynak_kur_tarihi = kaynak.fatura.kur_tarihi or kaynak.fatura.fatura_tarihi
                e.onceki_fatura_no = veri.get("onceki_fatura_no") or kaynak.fatura.fatura_no
                e.onceki_alis_fiyati = _d(veri.get("onceki_alis_fiyati")) or e.kaynak_birim_fiyat
                for k, m in ks.items():
                    e.dagilimlar.append(D(kaynak_fatura_satiri_id=k, miktar=m, temel_miktar=q(m * c)))
            else:
                durum = veri.get("kaynak_durumu") or e.kaynak_durumu
                gerekce = _t(veri.get("kaynak_gerekce") or e.kaynak_gerekce)
                lot_id = veri.get("kaynak_lot_id") or e.kaynak_lot_id
                if durum not in (mod.DEVIR, mod.KAYNAKSIZ, mod.BASKA_TEDARIKCI) or (
                        durum in mod.GEREKCELI_DURUMLAR and not gerekce):
                    raise mod.KaynakTercihiGerekli(
                        f"{e.urun_kodu}: kaynak alış seçin veya bağlantısız iade gerekçesi yazın.",
                        [int(e.id)] if e.id else [])
                if durum == mod.DEVIR and not lot_id:
                    raise DuzeltmeHatasi("Devir kaynağı için devir katmanını seçin.")
                e.kaynak_durumu, e.kaynak_gerekce = durum, gerekce or None
                e.kaynak_lot_id = int(lot_id) if lot_id else None
                e.kaynak_onay_imza = mod.kaynak_imzasi(e.urun_kodu, temel, b.cari_id, b.depo)
                e.kaynak_onaylayan, e.kaynak_onay_tarihi = mod._kullanici(), datetime.now()
            s.flush()
            S._satir_cik(s, b, e, depo, kullanim)
    s.flush()
    if "iade_tarihi" in ctx.baslik:
        for g in s.scalars(select(StokHareketi).where(StokHareketi.belge_no == b.iade_no)):
            g.tarih = tarih
    dovizli = _pb(b) != "TRY"
    if "cari_id" in ctx.baslik:
        for e in b.satirlar:
            for d in e.dagilimlar:
                if d.kaynak_fatura_satiri_id:
                    S._kaynak_dogrula(s, int(d.kaynak_fatura_satiri_id), b.cari_id, e.urun_kodu)
            if not e.kaynak_fatura_satiri_id and e.kaynak_onay_imza:
                e.kaynak_onay_imza = mod.kaynak_imzasi(e.urun_kodu, _d(e.temel_miktar), b.cari_id, b.depo)
    yeni_toplam, cari = eski_toplam, {}
    if any(f.tur in ("yeni", "kaldirilan") or f.fiziksel or f.mali for f in plan) or "iade_tarihi" in ctx.baslik \
            or (dovizli and "cari_id" in ctx.baslik):
        t = S.toplam(b.satirlar)
        _toplam_yaz(b, {a: k2(x) for a, x in t.items()})
        if dovizli:
            from database.kur_farki_service import KAPATMA_ALIS_IADE, KAPATMA_ALIS_IADE_KAYNAKSIZ, KurFarkiService

            _doviz_ara(b)
            # Onay anındaki KDV kuru yöntemi korunur.
            S._kdv_kuru_uygula(s, b, yontem=b.kdv_kur_yontemi or "")
            t = S.belge_toplami(b)
            KurFarkiService.kapatma_belgesi_iptal(s, (KAPATMA_ALIS_IADE, KAPATMA_ALIS_IADE_KAYNAKSIZ), b.iade_no,
                                                  f"Alış iade düzeltmesi {b.iade_no}")
            S._kur_farki_yaz(s, b)
        yeni_toplam = k2(t["genel_toplam"])
        odenen = k2(b.iade_odeme_tutari)
        if odenen > yeni_toplam:
            raise DuzeltmeHatasi(f"Yeni iade toplamı ({yeni_toplam}) tahsil edilmiş {odenen} tutarının altında.",
                                 alan="toplam")

        def dagitim(x):
            from database.acik_kalem_service import AcikKalemService as A

            m = (b.mahsup_modu or "FIFO").upper()
            if m == "AVANS":
                return None, "AVANS"
            if m != "KAYNAK":
                return None, "FIFO"
            nolar = set()
            if b.kaynak_fatura_id and (kf := s.get(AlisFaturasi, int(b.kaynak_fatura_id))):
                nolar.add(kf.fatura_no)
            for e in b.satirlar:
                for d in e.dagilimlar:
                    k = s.get(AlisFaturasiSatiri, int(d.kaynak_fatura_satiri_id)) if d.kaynak_fatura_satiri_id else None
                    if k is not None:
                        nolar.add(k.fatura.fatura_no)
            sonuc = []
            for h in s.scalars(select(SatisHareketi).where(
                    SatisHareketi.cari_id == b.cari_id, SatisHareketi.belge_no.in_(sorted(nolar) or [""]),
                    SatisHareketi.satis_tutari != 0).order_by(SatisHareketi.satis_tarihi, SatisHareketi.id)):
                ham = A._guncel_kalan(s, h)
                acik = abs(ham) if ham < 0 and _d(h.satis_tutari) < 0 else ham
                pay = min(acik, x)
                if pay > 0:
                    sonuc.append((int(h.id), pay))
                    x -= pay
            return sonuc or None, "AVANS"

        cari = alacak_farki(ctx, yeni_toplam - eski_toplam, tarih, "Alış İadesi", "borc", dagitim)
        b.durum = "KAPALI" if odenen >= yeni_toplam and yeni_toplam > 0 else "AÇIK"
        _muhasebe(ctx, "alis_iade_fisi")
    b.row_version = surum + 1
    return ctx.bitir(plan, eski_toplam, yeni_toplam, cari)


# ---------------------------------------------------------------- inceleme notları

def inceleme_notlari(tur, fid) -> list[str]:
    """Eski bağlantılardaki tarih/kimlik uyumsuzlukları. Salt okunurdur; kaydı engellemez."""
    notlar = []
    with get_session() as s:
        if tur == ALIS:
            from database.models.alis_faturasi import AlisFaturasi

            b = s.get(AlisFaturasi, int(fid))
            if b is None:
                return []
            girisler = _alis_girisleri(s, b)
            for i, e in enumerate(sorted(b.satirlar, key=lambda x: x.id), 1):
                if _hizmet(e) or e.konsinye_teslim_satiri_id or e.irsaliye_satiri_id:
                    continue
                ad = f"{i}. satır {e.urun_adi}"
                h = girisler.get(int(e.id))
                if h is None:
                    notlar.append(f"{ad}: stok girişi bulunamadı.")
                    continue
                beklenen = q(_d(e.miktar) * (_d(e.birim_carpani) or 1))
                if q(h.miktar) != beklenen:
                    notlar.append(f"{ad}: satır {_m(beklenen)}, stok girişi {_m(h.miktar)}.")
                lot = s.get(StokLotu, h.lot_id) if h.lot_id else None
                if lot is None:
                    continue
                erken = [x for x in _lot_diger(s, lot, h) if x.tarih and x.tarih < b.fatura_tarihi]
                if erken:
                    notlar.append(f"{ad}: {len(erken)} çıkış ({_m(sum((_d(x.miktar) for x in erken), SIFIR))}) "
                                  f"alış tarihinden ({b.fatura_tarihi:%d.%m.%Y}) önce tarihli.")
            hesap = k2(__import__("database.alis_faturasi_service", fromlist=["x"]).AlisFaturasiService
                       .toplam(b.satirlar)["genel_toplam"])
            if k2(b.tl_genel_toplam) and k2(b.tl_genel_toplam) != hesap:
                notlar.append(f"Kayıtlı toplam {k2(b.tl_genel_toplam)}, satır toplamı {hesap}.")
            if _kalem(s, b.fatura_no, b.cari_id) is None:
                notlar.append("Bu tedarikçide faturaya ait cari hareket bulunamadı.")
        elif tur == SATIS:
            from database.models.satis_faturasi import SatisFaturasi

            b = s.get(SatisFaturasi, int(fid))
            if b is None or not b.onaylandi:
                return []
            harita = _satis_hareketleri(s, b)
            for i, e in enumerate(sorted(b.satirlar, key=lambda x: x.id), 1):
                if _hizmet(e) or e.konsinye_teslim_satiri_id or e.irsaliye_satiri_id:
                    continue
                hs = harita.get(int(e.id), [])
                ad = f"{i}. satır {e.urun_adi}"
                if not hs:
                    notlar.append(f"{ad}: stok çıkışı bulunamadı.")
                    continue
                for h in hs:
                    lot = s.get(StokLotu, h.lot_id) if h.lot_id else None
                    if lot is not None and lot.giris_tarihi and lot.giris_tarihi > b.fatura_tarihi:
                        notlar.append(f"{ad}: {lot.lot_no} lotunun girişi ({lot.giris_tarihi:%d.%m.%Y}) "
                                      "satış tarihinden sonra.")
        for r in _kayitlar(s, tur, fid, 5):
            notlar += [n for n in json.loads(r.detay_json).get("notlar", []) if n not in notlar]
        s.rollback()
    return notlar
