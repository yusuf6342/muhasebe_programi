"""Arızalı ürün, servis ve emanet teslim takibi.

Müşteri emanetini ayrı konumlarda izler. Bu modül stok, FIFO, cari, kasa veya
muhasebe hareketi üretmez; gerçek mali belgelere yalnız kimlikle bağlanır.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import uuid
import weakref
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from sqlalchemy import delete, func, inspect, insert, select, text, update

from database.access import AccessError, yazma_zorunlu, yetki_var, yetki_zorunlu
from database.database import company_db, get_session
from database.islem_saati import ISTANBUL, saat_ayikla, simdi_istanbul
from database.servis_takip_sema import E, I, K, O, P, S, TABLOLAR
from database.session_manager import oturum

YETKI = {
    "gor": ("satis_goruntuleme", "goruntuleme", "satis_duzenleme"),
    "kabul": ("yeni_kayit", "satis_duzenleme"),
    "teslim": ("yeni_kayit", "satis_duzenleme", "duzenleme"),
    "duzelt": ("iptal",),
    "sil": ("silme", "yeni_kayit", "satis_duzenleme"),
    "cikti": ("yazdirma", "excel_pdf"),
    "cari": ("cari_goruntuleme", "satis_goruntuleme", "satis_duzenleme", "goruntuleme"),
    "stok": ("stok_goruntuleme", "satis_goruntuleme", "satis_duzenleme", "goruntuleme"),
    "esle": ("personel_duzenleme", "kullanici_yonetme"),
}

OLAYLAR = {
    "KABUL": "Müşteriden Kabul",
    "GONDER": "Servise Gönderildi",
    "SERVIS_ALDI": "Servis Teslim Aldı",
    "YONLENDIR": "Başka Servise Yönlendirildi",
    "DONUS": "Servisten Döndü",
    "KONTROL": "Kontrol Sonucu",
    "TESLIM": "Müşteriye Teslim",
    "DOGRUDAN": "Servisten Doğrudan Müşteriye Teslim",
    "DEGISIM": "Ürün Değişimi",
    "ISTISNA": "Kayıp / Hasar İstisnası",
    "BULUNDU": "İstisna Çözüldü",
    "DURUM": "İşlem Durumu",
    "SONUC": "Servis Sonucu",
    "NOT": "İç Not",
    "PLAN": "Plan",
    "PLAN_KAPAT": "Plan Kapatıldı",
    "TAKIP": "Takip Bilgisi",
    "ILETISIM": "Müşteri İletişimi",
    "UCRET": "Ücret Bilgisi",
    "TEKLIF": "Fiyat Teklifi",
    "TEKLIF_BILDIR": "Teklif Bildirimi",
    "TEKLIF_KARAR": "Teklif Kararı",
    "DOGRUDAN_ODEME": "Servise Doğrudan Ödeme (bilgi)",
    "MALI_BAG": "Belge Bağlandı",
    "MALI_KALDIR": "Belge Bağı Kaldırıldı",
    "HATIRLATMA": "Hatırlatma",
    "DUZELTME": "Düzeltme",
    "SAHIP": "Ürün Sahibi Düzeltmesi",
}
FIZIKSEL = ("KABUL", "GONDER", "SERVIS_ALDI", "YONLENDIR", "DONUS", "KONTROL", "TESLIM",
            "DOGRUDAN", "DEGISIM", "ISTISNA", "BULUNDU")
ISLEM_DURUMLARI = {
    "": "—", "GONDERILECEK": "Servise Gönderilecek", "INCELEME": "Servis İşleminde",
    "PARCA": "Parça Bekliyor", "ONAY": "Ücret Onayı Bekliyor", "ONARIM": "Onarım Sürüyor",
    "GARANTI_DISI": "Garanti Dışı", "BEKLEME": "Beklemede",
}
SONUCLAR = {
    "ONARILDI": "Onarıldı", "DEGISTI": "Ürün Değiştirildi", "ARIZA_YOK": "Arıza Bulunamadı",
    "ONARILMADAN": "Onarılmadan İade", "VAZGECTI": "Müşteri İşlemden Vazgeçti",
}
GARANTI = {"DOGRULANMADI": "Henüz doğrulanmadı", "BEYAN": "Garanti beyanı",
           "BELGE": "Belge görüldü", "DISI": "Garanti dışı"}
UCRET = {"BELIRSIZ": "Belirsiz", "UCRETSIZ": "Ücretsiz", "UCRETLI": "Ücretli"}
EK_TURLERI = {"KABUL_FOTO": "Kabul fotoğrafı", "FOTO": "Fotoğraf", "GARANTI": "Garanti belgesi",
              "SERVIS_FISI": "Dış servis fişi", "RAPOR": "Servis raporu",
              "TESLIM_BELGESI": "İmzalı teslim belgesi (tarama)", "DIGER": "Diğer belge"}
GORUNUMLER = {
    "tumu": "Tümü", "acik": "Açık Kayıtlar", "serviste": "Serviste Bekleyenler",
    "onay": "Müşteriden Onay Bekleyenler", "hazir": "Teslime Hazır Bekleyenler",
    "geciken": "Hedef Tarihi Geçenler", "hedefsiz": "Takip Tarihi Belirlenmemiş",
    "kapali": "Tamamlananlar", "taslak": "Taslaklar",
}
MESAJLAR = {"kabul": "Kabul Kaydı Açıldı", "gonderim": "Servise Gönderildi",
            "onay": "Ücret Onayı Bekleniyor", "hazir": "Ürününüz Teslime Hazır"}

# tur: (etiket, tablo, no, tarih, tutar, yetki, müşteri tarafı mı)
_SATIS = ("satis_goruntuleme", "satis_duzenleme")
_ALIS = ("alis_fatura_goruntuleme", "alis_goruntuleme", "alis_fatura_duzenleme", "alis_duzenleme")
_FIN = ("finans_goruntuleme", "finans_duzenleme")
BELGELER = {
    "satis_fatura": ("Satış faturası", "satis_faturalari", "fatura_no", "fatura_tarihi", "tl_genel_toplam", _SATIS, True),
    "hizmet_fatura": ("Hizmet faturası", "hizmet_faturalari", "fatura_no", "fatura_tarihi", "tl_genel_toplam", _FIN + _SATIS, None),
    "alis_fatura": ("Alış faturası", "alis_faturalari", "fatura_no", "fatura_tarihi", "tl_genel_toplam", _ALIS, False),
    "satis_iade": ("Satış iadesi", "satis_iade_faturalari", "iade_no", "iade_tarihi", "tl_genel_toplam", _SATIS, True),
    "alis_iade": ("Alış iadesi", "alis_iade_faturalari", "iade_no", "iade_tarihi", "tl_genel_toplam", _ALIS, False),
    "satis_irsaliye": ("Satış irsaliyesi", "satis_irsaliyeleri", "irsaliye_no", "irsaliye_tarihi", None, _SATIS, True),
    "alis_irsaliye": ("Alış irsaliyesi", "alis_irsaliyeleri", "irsaliye_no", "irsaliye_tarihi", None,
                      ("alis_irsaliye_goruntuleme", "alis_goruntuleme", "alis_irsaliye_duzenleme"), False),
    "makbuz": ("Tahsilat / ödeme makbuzu", "kasa_makbuzlari", "belge_no", "tarih", "tutar", _FIN, None),
}
BELGE_AMAC = {"KAYNAK": "Kaynak satış/alış belgesi", "UCRET": "Servis ücreti / mali işlem",
              "DEGISIM": "Değişim belgesi"}

SIFIR = Decimal("0")
EK_SINIR = 10 * 1024 * 1024
_hazir = weakref.WeakSet()
_yerel_kilit = threading.RLock()


class ServisHatasi(ValueError):
    def __init__(self, mesaj, kod="reddedildi", detay=None):
        super().__init__(mesaj)
        self.kod, self.detay = kod, detay


# ------------------------------------------------------------------ yardımcılar
def izin(ad: str) -> bool:
    return yetki_var(*YETKI[ad])


def _gerek(ad, yaz=False):
    (yazma_zorunlu if yaz else yetki_zorunlu)(*YETKI[ad])


def _motor():
    return company_db.engine


def schema_hazirla(motor=None) -> None:
    motor = motor or _motor()
    if motor in _hazir:
        return
    mevcut = set(inspect(motor).get_table_names())
    eksik = [t for t in TABLOLAR if t.name not in mevcut]
    if eksik:
        with motor.begin() as c:
            if c.dialect.name == "postgresql":
                c.execute(text("SELECT pg_advisory_xact_lock(hashtext('cin_ek_sema'))"))
            for t in eksik:
                t.create(c, checkfirst=True)
    from database import fatura_no_service
    with motor.begin() as c:
        fatura_no_service.schema_hazirla(c)
    _hazir.add(motor)


def _var() -> bool:
    motor = _motor()
    if motor in _hazir:
        return True
    if inspect(motor).has_table(P.name):
        _hazir.add(motor)
        return True
    return False


def _j(v) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, default=_js)


def _js(v):
    if isinstance(v, Decimal):
        return format(v.normalize(), "f") if v else "0"
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    raise TypeError(type(v).__name__)


def _D(v) -> Decimal:
    return Decimal(str(v if v not in (None, "") else 0))


def sayi(v) -> str:
    d = _D(v)
    return (format(d.normalize(), "f") if d else "0").replace(".", ",")


def _norm(v) -> str:
    from database.turkce_normalize import turkce_normalize
    return " ".join(turkce_normalize(str(v or "")).split())


def _m(v, ad, n=200, zorunlu=False) -> str:
    if v is None:
        v = ""
    if not isinstance(v, (str, int)) or isinstance(v, bool):
        raise ServisHatasi(f"{ad} geçersiz.")
    v = str(v).strip()
    if len(v) > n:
        raise ServisHatasi(f"{ad} en fazla {n} karakter olabilir.")
    if zorunlu and not v:
        raise ServisHatasi(f"{ad} zorunludur.")
    return v


def _id(v, ad="Kimlik", zorunlu=True):
    if v in (None, "", 0):
        if zorunlu:
            raise ServisHatasi(f"{ad} seçilmelidir.")
        return None
    if isinstance(v, bool) or not re.fullmatch(r"[0-9]{1,10}", str(v)) or int(v) <= 0:
        raise ServisHatasi(f"{ad} geçersiz.")
    return int(v)


def _mik(v, ad="Miktar", sifir=False, hane=3) -> Decimal:
    if isinstance(v, bool) or v in (None, ""):
        raise ServisHatasi(f"{ad} girilmelidir.")
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        raise ServisHatasi(f"{ad} geçersiz.") from None
    if not d.is_finite() or d < 0 or (d == 0 and not sifir) or d > Decimal("999999999"):
        raise ServisHatasi(f"{ad} sıfırdan büyük olmalıdır.")
    if d != d.quantize(Decimal(1).scaleb(-hane)):
        raise ServisHatasi(f"{ad} en fazla {hane} ondalık içerebilir.")
    return d


def _tarih(v, ad="Tarih", zorunlu=True):
    if v in (None, ""):
        if zorunlu:
            raise ServisHatasi(f"{ad} zorunludur.")
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise ServisHatasi(f"{ad} geçersiz.") from None


def _secim(v, sozluk, ad, varsayilan=None):
    if v in (None, "") and varsayilan is not None:
        return varsayilan
    if v not in sozluk:
        raise ServisHatasi(f"{ad} geçersiz.")
    return v


def _alanlar(v, izinli):
    if not isinstance(v, dict):
        raise ServisHatasi("İstek içeriği geçersiz.")
    fazla = set(v) - set(izinli)
    if fazla:
        raise ServisHatasi("İzin verilmeyen alan: " + ", ".join(sorted(fazla)))


def _simdi(s=None) -> datetime:
    if s is not None and s.get_bind().dialect.name == "postgresql":
        from database.makbuz_kayit_bilgisi import sunucu_zamani
        return sunucu_zamani(s).astimezone(ISTANBUL).replace(tzinfo=None)
    return simdi_istanbul()


def _aktor(an) -> dict:
    from database import kayit_kaynagi as kk
    b = kk._baglam.get()
    hesap = (oturum.kullanici_adi or "").strip() or None
    return {"kullanici_id": oturum.user_id, "kullanici_adi": hesap and hesap[:80],
            "kullanici": ((oturum.ad_soyad or "").strip() or hesap or "")[:120] or None,
            "kanal": b["kanal"] if b else "pc",
            "cihaz": ((b["cihaz_adi"] if b else kk._pc_adi()) or "")[:120] or None,
            "kayit_zamani": an}


def _olay_zamani(v, an, ad="İşlem tarihi"):
    t = _tarih(v.get("tarih"), ad)
    if t > an.date():
        raise ServisHatasi(f"{ad} gelecekte olamaz. Gelecekteki işlemi Plan olarak kaydedin.")
    saat = saat_ayikla(v.get("saat"))
    if saat and t == an.date() and saat[:5] > (an + timedelta(minutes=5)).strftime("%H:%M") \
            and (an + timedelta(minutes=5)).date() == an.date():
        raise ServisHatasi("İşlem saati gelecekte olamaz.")
    kaynak = None
    if saat:
        kaynak = "otomatik" if v.get("saat_otomatik") is True and t == an.date() else "elle"
    return t, saat, kaynak


def _row(r, *jsonlar):
    d = dict(r)
    for a in jsonlar or ("veri",):
        if a in d:
            d[a] = json.loads(d[a] or "{}")
    return d


# ------------------------------------------------------------------ kaynaklar
def _personel_tablosu(s):
    from database.models.personel import Personel
    return Personel.__table__ if inspect(s.connection()).has_table(Personel.__tablename__) else None


def _personeller(s):
    from database.models.personel import DURUM_AKTIF
    T = _personel_tablosu(s)
    if T is None:
        return []
    return [{"id": r.id, "kod": r.kod, "ad": f"{r.ad} {r.soyad}".strip()} for r in s.execute(
        select(T.c.id, T.c.kod, T.c.ad, T.c.soyad).where(T.c.calisma_durumu == DURUM_AKTIF)
        .order_by(T.c.ad, T.c.soyad))]


def _personel(s, pid, ad, zorunlu=True):
    pid = _id(pid, ad, zorunlu)
    if pid is None:
        return None, None
    from database.models.personel import DURUM_AKTIF
    T = _personel_tablosu(s)
    r = s.execute(select(T.c.id, T.c.ad, T.c.soyad, T.c.calisma_durumu).where(T.c.id == pid)).first() \
        if T is not None else None
    if r is None:
        raise ServisHatasi(f"{ad}: seçilen personel bu firmada bulunamadı.")
    if r.calisma_durumu != DURUM_AKTIF:
        raise ServisHatasi(f"{ad}: seçilen personel aktif değil.")
    return int(r.id), f"{r.ad} {r.soyad}".strip()


def _ortak_mi(s, c) -> bool:
    from database.acik_kalem_service import AcikKalemService
    n = _norm(c.unvan)
    return (AcikKalemService.ortak_pesin_perakende_cari_mi(s, c.id) or (c.cari_kodu or "") == "PRK001"
            or n in ("perakende musteri", "perakende", "pesin musteri", "muhtelif musteriler"))


def _cari(s, cid):
    from database.cari_service import CariService
    from database.models.cari import Cari
    _gerek("cari")
    c = s.get(Cari, _id(cid, "Cari"))
    if c is None or c.is_deleted or not c.aktif or not CariService.evrak_cari_mi(c.cari_turu):
        raise ServisHatasi("Seçilen cari kartı bulunamadı veya kullanılamaz.")
    return c


def _cari_tel(c):
    return c.telefon or c.whatsapp or c.telefon2 or c.telefon3 or ""


def _cari_dict(s, c):
    ortak = _ortak_mi(s, c)
    return {"id": c.id, "kod": c.cari_kodu, "unvan": c.unvan, "tur": c.cari_turu, "ortak": ortak,
            "telefon": "" if ortak else _cari_tel(c)}


def cari_ara(q="", limit=30, cari_id=None):
    from database.cari_service import CariService
    from database.models.cari import Cari
    _gerek("gor")
    _gerek("cari")
    with get_session() as s:
        if cari_id:
            return [_cari_dict(s, _cari(s, cari_id))]
        n, sonuc = _norm(q), []
        for c in s.scalars(select(Cari).where(Cari.is_deleted.is_not(True), Cari.aktif.is_(True))
                           .order_by(Cari.unvan)):
            if n and n not in _norm(f"{c.unvan} {c.cari_kodu} {c.telefon or ''}"):
                continue
            if not CariService.evrak_cari_mi(c.cari_turu):
                continue
            sonuc.append(_cari_dict(s, c))
            if len(sonuc) >= limit:
                break
        return sonuc


def stok_ara(q="", limit=30, stok_id=None):
    from database.models.stok import StokKarti
    _gerek("gor")
    _gerek("stok")
    T = StokKarti.__table__
    kol = [T.c[a] for a in ("id", "stok_kodu", "stok_adi", "birim", "marka", "model", "barkod")]
    with get_session() as s:
        sorgu = select(*kol).where(T.c.is_deleted.is_not(True))
        if stok_id:
            sorgu = sorgu.where(T.c.id == _id(stok_id))
        else:
            sorgu = sorgu.where(T.c.aktif.is_(True)).order_by(T.c.stok_adi)
        n, sonuc = _norm(q), []
        for r in s.execute(sorgu).mappings():
            if n and n not in _norm(" ".join(str(r[a] or "") for a in ("stok_kodu", "stok_adi", "marka", "model", "barkod"))):
                continue
            sonuc.append({a: (v if v is not None else "") for a, v in r.items()})
            if len(sonuc) >= limit:
                break
        return sonuc


def secenekler() -> dict:
    _gerek("gor")
    var = _var()
    with get_session() as s:
        per = _personeller(s)
        benim = None
        if var:
            benim = s.execute(select(P.c.personel_id).where(P.c.kullanici_id == oturum.user_id)).scalar()
        an = _simdi(s)
    return {"personeller": per, "benim_personel_id": benim if any(p["id"] == benim for p in per) else None,
            "bugun": an.date(), "saat": an.strftime("%H:%M"),
            "kullanici": oturum.ad_soyad or oturum.kullanici_adi,
            "yetki": {a: izin(a) for a in YETKI}}


def personel_esle(kullanici_id, personel_id):
    """Uygulama kullanıcısını personel kartıyla açıkça eşler (önseçim ve hatırlatma için)."""
    from database.hatirlatma_notu_service import HatirlatmaNotuService
    _gerek("esle", True)
    uid = _id(kullanici_id, "Kullanıcı")
    if uid not in {k["id"] for k in HatirlatmaNotuService.firma_kullanicilari()}:
        raise ServisHatasi("Kullanıcı bu firmada aktif değil.")
    schema_hazirla()
    with get_session() as s:
        pid, _ = _personel(s, personel_id, "Personel", False)
        s.execute(delete(P).where(P.c.kullanici_id == uid))
        if pid:
            s.execute(delete(P).where(P.c.personel_id == pid))
            s.execute(insert(P).values(kullanici_id=uid, personel_id=pid,
                                       esleyen=oturum.ad_soyad or oturum.kullanici_adi, zaman=_simdi(s)))


def eslesmeler() -> dict:
    _gerek("gor")
    if not _var():
        return {}
    with get_session() as s:
        return {r.kullanici_id: r.personel_id for r in s.execute(select(P))}


# ------------------------------------------------------------------ işlem çatısı
def _anahtar(a):
    if not isinstance(a, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", a):
        raise ServisHatasi("İşlem anahtarı geçersiz.")
    return a


def istek_sonucu(anahtar):
    """Sonucu belirsiz isteğin gerçek kaydını döner; kayıt yoksa None."""
    _gerek("gor")
    _anahtar(anahtar)
    if not _var():
        return None
    with get_session() as s:
        r = s.execute(select(I).where(I.c.anahtar == anahtar)).mappings().first()
    if r is None or r["kullanici_id"] != oturum.user_id:
        return None
    return json.loads(r["sonuc"])


class _C:
    def __init__(self, s, an):
        self.s, self.an, self.aktor = s, an, _aktor(an)
        self.grup = uuid.uuid4().hex
        self.k = None
        self.denetim = []

    def olay(self, tur, satir_id=None, veri=None, **kw) -> int:
        kw.setdefault("gecerli", True)
        kw.setdefault("fiziksel", tur in FIZIKSEL)
        return int(self.s.execute(insert(O).values(
            kabul_id=self.k["id"], satir_id=satir_id, grup=self.grup, tur=tur, veri=_j(veri or {}),
            **kw, **self.aktor)).inserted_primary_key[0])

    def yukle(self, kid, surum=None, taslak=False):
        r = self.s.execute(select(K).where(K.c.id == _id(kid, "Servis kaydı")).with_for_update()).mappings().first()
        if r is None:
            raise ServisHatasi("Servis kaydı bulunamadı.", "bulunamadi")
        self.k = _row(r)
        if taslak != (self.k["durum"] == "TASLAK"):
            raise ServisHatasi("Bu işlem taslak kayıtta yapılamaz." if not taslak
                               else "Kabul edilmiş servis kaydı taslak gibi değiştirilemez veya silinemez.")
        if surum is not None and _id(surum, "Kayıt sürümü") != self.k["surum"]:
            raise ServisHatasi("Bu servis kaydı başka bir kullanıcı tarafından değiştirildi. "
                               "Güncel kaydı açıp yeniden deneyin.", "surum_cakismasi")
        return self.k

    def satirlar(self):
        return _satirlar(self.s, self.k["id"])

    def satir(self, sid):
        sid = _id(sid, "Ürün satırı")
        for x in self.satirlar():
            if x["id"] == sid:
                return x
        raise ServisHatasi("Ürün satırı bu servis kaydına ait değil.")


def _satirlar(s, kid):
    return [_row(r, "veri", "ozet") for r in s.execute(
        select(S).where(S.c.kabul_id == kid).order_by(S.c.sira)).mappings()]


def _olaylar(s, kid):
    return [_row(r) for r in s.execute(select(O).where(O.c.kabul_id == kid).order_by(O.c.id)).mappings()]


def _calistir(islem, yetki, anahtar, v, fn, aktivite=False):
    from database import ortak_islem
    _gerek("gor")
    _gerek(yetki, True)
    _anahtar(anahtar)
    if not isinstance(v, dict):
        raise ServisHatasi("İstek içeriği geçersiz.")
    h = hashlib.sha256(_j([islem, v]).encode()).hexdigest()
    motor = _motor()
    if ortak_islem.aktif.get() is None:
        schema_hazirla(motor)
        if aktivite:
            _aktivite_hazirla()
    with _yerel_kilit, ortak_islem.birlesik_islem(motor):
        with get_session() as s:
            r = s.execute(select(I).where(I.c.anahtar == anahtar)).mappings().first()
            if r is not None:
                if r["kullanici_id"] != oturum.user_id or r["icerik_hash"] != h:
                    raise ServisHatasi("Bu işlem anahtarı farklı bir içerikle kullanıldı.", "anahtar_cakismasi")
                return {**json.loads(r["sonuc"]), "tekrar": True}
            c = _C(s, _simdi(s))
            sonuc = fn(c, v) or {}
            if c.k is not None and c.k["durum"] != "TASLAK" and not sonuc.get("silindi"):
                _kaydet(c, yeni=islem == "kabul" and not sonuc.pop("_taslaktan", False))
            sonuc.pop("_taslaktan", None)
            if c.k is not None:
                sonuc.update(id=c.k["id"], takip_no=c.k.get("takip_no"), surum=c.k["surum"], durum=c.k["durum"])
            sonuc = json.loads(_j(sonuc))
            s.execute(insert(I).values(anahtar=anahtar, kullanici_id=int(oturum.user_id or 0), islem=islem,
                                       icerik_hash=h, sonuc=_j(sonuc), zaman=c.an))
        for tur, eski, yeni, neden in c.denetim:
            def _yaz(tur=tur, eski=eski, yeni=yeni, neden=neden):
                from database.user_audit import audit_document
                audit_document(tur, modul="servis_takip", kayit_id=str(sonuc.get("id")),
                               belge_no=sonuc.get("takip_no"), eski=eski, yeni=yeni, aciklama=neden)
            ortak_islem.sonra(_yaz)
    return sonuc


def _aktivite_hazirla():
    from database import aktivite_service
    # Modül ilk içe aktarıldığı motoru tutar; hatırlatma servisi etkin firmayı kullanmalı.
    aktivite_service.engine = _motor()
    aktivite_service.AktiviteService.ensure_schema(_motor())


# ------------------------------------------------------------------ zincir
def konum_turu(k: str) -> str:
    return (k or "").split(":", 1)[0]


MAGAZA = ("M", "MD", "MH")
ACIK_KONUM = MAGAZA + ("Y", "S", "X")
_SABIT_AD = {"M": "Mağaza (kabul)", "MD": "Mağaza (servisten döndü)", "MH": "Mağaza (teslime hazır)",
             "C": "Müşteride"}


def _zincir(satir, olaylar) -> dict:
    """Satırın geçerli fiziksel olaylarını sırayla uygular. Tutarsızlıkta hata verir."""
    bakiye = defaultdict(Decimal)
    aks = defaultdict(Decimal)
    adlar = dict(_SABIT_AD)
    giris = {}
    varliklar = {"A": {"urun_adi": satir["urun_adi"], "seri_no": satir["seri_no"] or ""}}
    aks_tanim = {a["id"]: a for a in satir["veri"].get("aksesuarlar", [])}
    son = {}
    onceki = None
    tur_sayisi = 0
    istisnalar = []
    servisler = []
    fisler = []

    def hata(o, m):
        raise ServisHatasi(f"{satir['urun_adi']} — {OLAYLAR[o['tur']]} ({o['tarih']:%d.%m.%Y}): {m}", "zincir")

    def ekle(v, k, q, o):
        if bakiye[(v, k)] == 0:
            giris[(v, k)] = (o["tarih"], o["tur"])
        bakiye[(v, k)] += q

    for o in olaylar:
        if o["satir_id"] != satir["id"] or not o["fiziksel"] or not o["gecerli"]:
            continue
        d, q, v, src, dst, tur = o["veri"], _D(o["miktar"]), o["varlik"] or "A", o["kaynak"], o["hedef"], o["tur"]
        if q <= 0:
            hata(o, "miktar sıfırdan büyük olmalıdır.")
        if onceki is not None:
            pt, ps = onceki
            if o["tarih"] < pt or (o["tarih"] == pt and ps and o["saat"] and o["saat"][:5] < ps[:5]):
                hata(o, f"tarih/saat önceki hareketten ({pt:%d.%m.%Y}{' ' + ps[:5] if ps else ''}) önce olamaz.")
            if o["tarih"] == pt and not o["saat"]:
                onceki = (pt, ps)
            else:
                onceki = (o["tarih"], o["saat"])
        else:
            onceki = (o["tarih"], o["saat"])
        if d.get("hedef_ad"):
            adlar[dst] = d["hedef_ad"]
        if d.get("servis_ad") and d["servis_ad"] not in servisler:
            servisler.append(d["servis_ad"])
        if d.get("dis_fis_no") and d["dis_fis_no"] not in fisler:
            fisler.append(d["dis_fis_no"])
        if tur == "KABUL":
            ekle("A", dst, q, o)
            for a in aks_tanim.values():
                aks[(a["id"], dst)] += _D(a["miktar"])
            continue
        if bakiye[(v, src)] < q:
            hata(o, f"{adlar.get(src, src)} konumunda {sayi(bakiye[(v, src)])} {satir['birim']} var, "
                    f"{sayi(q)} aktarılamaz.")
        bakiye[(v, src)] -= q
        if tur == "KONTROL" and (v, src) in giris and bakiye[(v, dst)] == 0:
            giris[(v, dst)] = giris[(v, src)]
            bakiye[(v, dst)] += q
        else:
            ekle(v, dst, q, o)
        for aid, aq in (d.get("aksesuarlar") or {}).items():
            aq = _D(aq)
            if aid not in aks_tanim:
                hata(o, "aksesuar bu satıra ait değil.")
            if aks[(aid, src)] < aq:
                hata(o, f"«{aks_tanim[aid]['ad']}» aksesuarından kaynakta {sayi(aks[(aid, src)])} var.")
            aks[(aid, src)] -= aq
            aks[(aid, d.get("aks_hedef") or dst)] += aq
        if tur == "DEGISIM":
            yv = f"D{o['id']}"
            varliklar[yv] = {"urun_adi": d["yeni_urun"], "seri_no": d.get("yeni_seri") or "",
                             "saglayan": d.get("saglayan"), "eski_kalan": adlar.get(dst, dst)}
            if d.get("yeni_hedef_ad"):
                adlar[d["yeni_hedef"]] = d["yeni_hedef_ad"]
            ekle(yv, d["yeni_hedef"], q, o)
            if d["yeni_hedef"] == "C":
                son["teslim"] = o["tarih"]
        if tur == "GONDER":
            tur_sayisi += 1
            son["gonderim"] = o["tarih"]
        elif tur == "DONUS":
            son["donus"] = o["tarih"]
        elif tur in ("TESLIM", "DOGRUDAN"):
            son["teslim"] = o["tarih"]
        if tur != "KONTROL":
            son["olay"] = (o["tarih"], o["saat"])
        if d.get("eksik_gerekce"):
            istisnalar.append({"olay_id": o["id"], "gerekce": d["eksik_gerekce"], "teyit": d.get("eksik_teyit")})
            son["eksik_onay"] = o["id"]
        elif tur in ("TESLIM", "DOGRUDAN", "DEGISIM"):
            son.pop("eksik_onay", None)

    toplam = _D(satir["miktar"])
    verilen = sum((q for (v, k), q in bakiye.items() if k == "C"), SIFIR)
    degisen = sum((q for (v, k), q in bakiye.items() if k == "C" and v != "A"), SIFIR)
    konumlar = []
    for (v, k), q in bakiye.items():
        if q <= 0:
            continue
        t = konum_turu(k)
        g = giris.get((v, k), (None, None))
        konumlar.append({"varlik": v, "konum": k, "tur": t, "ad": adlar.get(k, k), "miktar": q,
                         "urun": varliklar[v]["urun_adi"], "seri_no": varliklar[v]["seri_no"],
                         "giris": g[0], "giris_tur": g[1]})
    aksesuarlar = []
    kalan_aks = False
    for a in aks_tanim.values():
        dag = {k: q for (aid, k), q in aks.items() if aid == a["id"] and q > 0}
        ver = dag.get("C", SIFIR)
        kalan = _D(a["miktar"]) - ver
        kalan_aks = kalan_aks or kalan > 0
        aksesuarlar.append({"id": a["id"], "ad": a["ad"], "miktar": _D(a["miktar"]), "verilen": ver,
                            "kalan": kalan, "dagilim": dag})
    tamam = verilen == toplam and (not kalan_aks or bool(son.get("eksik_onay")))
    return json.loads(_j({
        "konumlar": konumlar, "aksesuarlar": aksesuarlar, "verilen": verilen, "degisen": degisen,
        "tamam": tamam, "aks_eksik": bool(kalan_aks and verilen == toplam), "istisnalar": istisnalar,
        "gonderim": son.get("gonderim"), "donus": son.get("donus"), "teslim": son.get("teslim"),
        "son_olay": son.get("olay"), "tur_sayisi": tur_sayisi, "servisler": servisler, "fisler": fisler,
        "varliklar": varliklar,
    }))


_ASAMA = {"M": "Müşteriden Alındı", "Y": "Servise Gönderildi (yolda)", "S": "Serviste",
          "MD": "Servisten Döndü", "MH": "Teslime Hazır", "X": "İstisna (kayıp/hasar)"}


def satir_durumu(x) -> str:
    z, d = x["ozet"], x["veri"]
    if z.get("tamam"):
        return "Değişimle Teslim Edildi" if _D(z.get("degisen")) > 0 else "Müşteriye Teslim Edildi"
    acik = []
    for k in z.get("konumlar", []):
        if k["tur"] in _ASAMA and _ASAMA[k["tur"]] not in acik:
            acik.append(_ASAMA[k["tur"]])
    metin = " / ".join(acik) or "Aksesuar teslimi bekliyor"
    if _D(z.get("verilen")) > 0 and acik:
        metin = "Kısmen Teslim — " + metin
    ek = []
    if d.get("islem_durumu"):
        ek.append(ISLEM_DURUMLARI.get(d["islem_durumu"], d["islem_durumu"]))
    if d.get("sonuc"):
        ek.append(SONUCLAR.get(d["sonuc"], d["sonuc"]) + (" (teslim bekliyor)" if d["sonuc"] == "VAZGECTI" else ""))
    return metin + (f" [{', '.join(ek)}]" if ek else "")


def konum_metni(x) -> str:
    parca = []
    ks = x["ozet"].get("konumlar", [])
    for k in ks:
        ad = k["ad"]
        if k["varlik"] != "A":
            ad = f"Yeni ürün: {ad}"
        elif k["tur"] == "K":
            ad = f"Eski ürün: {ad}"
        parca.append(ad if len(ks) == 1 else f"{ad}: {sayi(k['miktar'])}")
    return "; ".join(parca)


def _kaydet(c, yeni=False):
    k, s = c.k, c.s
    olaylar = _olaylar(s, k["id"])
    satirlar = c.satirlar()
    son_t, son_s = k["kabul_tarihi"], k["kabul_saati"]
    for o in olaylar:
        if o["fiziksel"] and o["gecerli"]:
            if (o["tarih"], o["saat"] or "") >= (son_t, son_s or ""):
                son_t, son_s = o["tarih"], o["saat"]
    hepsi = bool(satirlar)
    for x in satirlar:
        x["ozet"] = _zincir(x, olaylar)
        hepsi = hepsi and x["ozet"]["tamam"]
        s.execute(update(S).where(S.c.id == x["id"]).values(veri=_j(x["veri"]), ozet=_j(x["ozet"])))
    k["durum"] = "KAPALI" if hepsi else "ACIK"
    k["son_tarih"], k["son_saat"] = son_t, son_s
    if hepsi:
        for h in k["veri"].get("hatirlatmalar", []):
            _hatirlatma_bitir(c, h)
    if not yeni:
        k["surum"] += 1
    alan = {a: b for a, b in k.items() if a != "id"}
    alan["veri"] = _j(k["veri"])
    s.execute(update(K).where(K.c.id == k["id"]).values(**alan))


def _satir_yaz(c, x):
    c.s.execute(update(S).where(S.c.id == x["id"]).values(veri=_j(x["veri"])))


# ------------------------------------------------------------------ kabul
_KABUL_ALAN = {"taslak_id", "surum", "cari_id", "ortak_cari", "sahip_ad", "telefon", "getiren",
               "irtibat_ad", "irtibat_telefon", "tarih", "saat", "saat_otomatik", "teslim_alan_id",
               "sorumlu_id", "takip_tarihi", "takip_saati", "not", "satirlar", "benzer_onay"}
_SATIR_ALAN = {"stok_id", "urun_kodu", "urun_adi", "marka", "model", "seri_no", "barkod", "miktar", "birim",
               "ariza", "gozlem", "hasar", "garanti", "aksesuarlar", "onceki_satir_id", "servis_ad"}


def _sahip(s, v):
    cid = _id(v.get("cari_id"), "Cari", False)
    ad = _m(v.get("sahip_ad"), "Ürün sahibi")
    tel = _m(v.get("telefon"), "Telefon", 40)
    ortak, unvan = False, None
    if cid:
        c = _cari(s, cid)
        unvan = c.unvan
        ortak = _ortak_mi(s, c) or v.get("ortak_cari") is True
        if ortak:
            if not ad or _norm(ad) == _norm(unvan):
                raise ServisHatasi("Ortak cari kartında gerçek ürün sahibinin adı ayrıca yazılmalıdır.")
        elif not ad:
            ad = unvan
    if not ad:
        raise ServisHatasi("Ürün sahibi (müşteri) zorunludur.")
    return {"cari_id": cid, "cari_unvan": unvan, "ortak_cari": ortak, "sahip_ad": ad, "telefon": tel,
            "irtibat_ad": _m(v.get("irtibat_ad"), "Teslim irtibatı"),
            "irtibat_telefon": _m(v.get("irtibat_telefon"), "İrtibat telefonu", 40)}


def _numara(s, yil) -> str:
    from database import fatura_no_service as fn
    conn = s.connection()
    T = fn.FaturaNoSayaci.__table__
    seri = f"servis_{yil}"
    son = conn.execute(select(T.c.son_sira).where(T.c.seri == seri).with_for_update()).scalar()
    if son is None:
        conn.execute(T.insert().values(seri=seri, son_sira=0, surum=1))
        son = 0
    while True:
        son += 1
        no = f"SRV-{yil}-{son:04d}"
        if conn.execute(select(K.c.id).where(K.c.takip_no == no)).first() is None:
            break
    conn.execute(update(T).where(T.c.seri == seri).values(son_sira=son, surum=T.c.surum + 1))
    return no


def _benzerler(s, satirlar, sahip):
    sonuc = []
    for x in satirlar:
        seri = (x.get("seri_no") or "").strip()
        if not seri:
            continue
        q = (select(S.c.id, S.c.urun_adi, S.c.marka, S.c.model, S.c.stok_id, S.c.ozet, K.c.id.label("kid"),
                    K.c.takip_no, K.c.sahip_ad, K.c.cari_id, K.c.ortak_cari)
             .join(K, K.c.id == S.c.kabul_id)
             .where(K.c.durum == "ACIK", func.lower(S.c.seri_no) == seri.lower()))
        for r in s.execute(q).mappings():
            if json.loads(r["ozet"]).get("tamam"):
                continue
            ayni_urun = bool(x.get("stok_id") and x["stok_id"] == r["stok_id"]) or \
                _norm(x.get("urun_adi")) == _norm(r["urun_adi"]) or \
                bool(x.get("marka") and _norm(x.get("marka")) == _norm(r["marka"])
                     and _norm(x.get("model")) == _norm(r["model"]))
            ayni_sahip = bool(sahip.get("cari_id") and sahip["cari_id"] == r["cari_id"] and not r["ortak_cari"]) \
                or _norm(sahip.get("sahip_ad")) == _norm(r["sahip_ad"])
            sonuc.append({"kabul_id": r["kid"], "satir_id": r["id"], "takip_no": r["takip_no"],
                          "urun_adi": r["urun_adi"], "marka": r["marka"], "model": r["model"],
                          "sahip_ad": r["sahip_ad"], "seri_no": seri,
                          "ayni_urun": ayni_urun, "ayni_sahip": ayni_sahip})
    return sonuc


def benzer_kayitlar(seri_no, **kw):
    _gerek("gor")
    if not _var():
        return []
    with get_session() as s:
        return _benzerler(s, [{"seri_no": seri_no, **kw}], kw)


def _satir_hazirla(c, x, sahip):
    _alanlar(x, _SATIR_ALAN)
    sid = _id(x.get("stok_id"), "Stok kartı", False)
    d = {"stok_id": sid, "urun_kodu": _m(x.get("urun_kodu"), "Ürün kodu", 60),
         "urun_adi": _m(x.get("urun_adi"), "Ürün adı", 250), "marka": _m(x.get("marka"), "Marka", 120),
         "model": _m(x.get("model"), "Model", 120), "seri_no": _m(x.get("seri_no"), "Seri no", 120),
         "barkod": _m(x.get("barkod"), "Barkod", 80), "birim": _m(x.get("birim"), "Birim", 30),
         "miktar": _mik(x.get("miktar"))}
    if sid:
        from database import stok_kart_kilit
        from database.models.stok import StokKarti
        _gerek("stok")
        stok_kart_kilit._kilit_al(c.s.connection(), [sid], [], paylasimli=True)
        st = c.s.get(StokKarti, sid)
        if st is None or st.is_deleted or st.birlestirildi_hedef_id:
            raise ServisHatasi("Seçilen stok kartı bulunamadı.")
        d["urun_kodu"] = st.stok_kodu
        for a, b in (("urun_adi", st.stok_adi), ("marka", st.marka), ("model", st.model),
                     ("barkod", st.barkod), ("birim", st.birim)):
            d[a] = d[a] or (b or "")[:{"urun_adi": 250, "birim": 30, "barkod": 80}.get(a, 120)]
    if not d["urun_adi"]:
        raise ServisHatasi("Ürün adı zorunludur.")
    if not d["birim"]:
        raise ServisHatasi("Birim zorunludur.")
    if d["seri_no"] and d["miktar"] != 1:
        raise ServisHatasi("Seri numaralı her ürün ayrı satırda ve 1 adet olarak girilmelidir.")
    oid = _id(x.get("onceki_satir_id"), "Önceki servis kaydı", False)
    if oid:
        r = c.s.execute(select(S.c.ozet).where(S.c.id == oid)).scalar()
        if r is None:
            raise ServisHatasi("Önceki servis kaydı bulunamadı.")
        if not json.loads(r).get("tamam"):
            raise ServisHatasi("Tekrar arıza yalnız teslimi tamamlanmış bir kayda bağlanabilir.")
    d["onceki_satir_id"] = oid
    aks = []
    ham = x.get("aksesuarlar") or []
    if not isinstance(ham, list) or len(ham) > 30:
        raise ServisHatasi("Aksesuar listesi geçersiz.")
    for i, a in enumerate(ham, 1):
        _alanlar(a, {"ad", "miktar"})
        aks.append({"id": str(i), "ad": _m(a.get("ad"), "Aksesuar adı", 100, True),
                    "miktar": _mik(a.get("miktar", 1), "Aksesuar miktarı")})
    d["veri"] = {"ariza": _m(x.get("ariza"), "Arıza", 2000), "gozlem": _m(x.get("gozlem"), "İlk gözlem", 2000),
                 "hasar": _m(x.get("hasar"), "Görünür hasar", 1000),
                 "garanti": _secim(x.get("garanti"), GARANTI, "Garanti durumu", "DOGRULANMADI"),
                 "aksesuarlar": aks, "onerilen_servis": _m(x.get("servis_ad"), "Servis firması")}
    d["veri"]["kabul_garanti"] = d["veri"]["garanti"]
    return d


def _goruntu(k, x):
    return {"sahip_ad": k["sahip_ad"], "telefon": k["telefon"], "cari_id": k["cari_id"],
            "cari_unvan": k["cari_unvan"], "getiren": k["getiren"], "irtibat_ad": k["irtibat_ad"],
            "irtibat_telefon": k["irtibat_telefon"], "sahip_surum": k["sahip_surum"],
            **{a: x[a] for a in ("sira", "urun_adi", "urun_kodu", "marka", "model", "seri_no", "birim", "stok_id")}}


def _kabul(c, v):
    _alanlar(v, _KABUL_ALAN)
    sahip = _sahip(c.s, v)
    t, saat, sk = _olay_zamani(v, c.an, "Kabul tarihi")
    pid, pad = _personel(c.s, v.get("teslim_alan_id"), "Müşteriden teslim alan firma personeli")
    rid, rad = _personel(c.s, v.get("sorumlu_id"), "Sorumlu personel", False)
    ham = v.get("satirlar")
    if not isinstance(ham, list) or not ham or len(ham) > 50:
        raise ServisHatasi("En az bir ürün girilmelidir.")
    satirlar = [_satir_hazirla(c, x, sahip) for x in ham]
    seriler = [(x["seri_no"].lower(), _norm(x["marka"] or x["urun_adi"])) for x in satirlar if x["seri_no"]]
    if len(seriler) != len(set(seriler)):
        raise ServisHatasi("Aynı seri numarası bu kabulde birden fazla girildi.")
    benzer = _benzerler(c.s, satirlar, sahip)
    if benzer and v.get("benzer_onay") is not True:
        raise ServisHatasi("Aynı seri numarasıyla açık servis kaydı var: " + "; ".join(
            f"{b['takip_no']} {b['urun_adi']} ({b['sahip_ad']})" for b in benzer), "benzer_kayit", {"adaylar": benzer})
    tt = _tarih(v.get("takip_tarihi"), "Takip tarihi", False)
    k = {**sahip, "getiren": _m(v.get("getiren"), "Getiren kişi"), "kabul_tarihi": t, "kabul_saati": saat,
         "teslim_alan_id": pid, "teslim_alan_ad": pad, "sorumlu_id": rid, "sorumlu_ad": rad,
         "takip_tarihi": tt, "takip_saati": saat_ayikla(v.get("takip_saati")) if tt else None,
         "durum": "ACIK", "sahip_surum": 1, "son_tarih": t, "son_saat": saat,
         "veri": {"not": _m(v.get("not"), "Not", 2000), "ucret": "BELIRSIZ", "kabul_goruntu": dict(sahip)},
         **c.aktor}
    taslaktan = bool(v.get("taslak_id"))
    if taslaktan:
        eski = c.yukle(v["taslak_id"], _id(v.get("surum"), "Kayıt sürümü"), taslak=True)
        k.update(id=eski["id"], surum=eski["surum"], takip_no=_numara(c.s, t.year))
    else:
        k.update(surum=1, takip_no=_numara(c.s, t.year))
        k["id"] = int(c.s.execute(insert(K).values(**{**k, "veri": _j(k["veri"])})).inserted_primary_key[0])
    c.k = k
    idler = []
    for i, x in enumerate(satirlar, 1):
        x.update(kabul_id=k["id"], sira=i)
        x["id"] = int(c.s.execute(insert(S).values(**{**x, "veri": _j(x["veri"]), "ozet": "{}"})).inserted_primary_key[0])
        idler.append(x["id"])
        c.olay("KABUL", x["id"], {"kaynak_ad": k["sahip_ad"], "hedef_ad": _SABIT_AD["M"], "goruntu": _goruntu(k, x),
                                  "aksesuarlar": {a["id"]: a["miktar"] for a in x["veri"]["aksesuarlar"]}},
               tarih=t, saat=saat, saat_kaynak=sk, miktar=x["miktar"], varlik="A", kaynak="C0", hedef="M",
               personel_id=pid, personel_ad=pad, karsi_kisi=k["getiren"] or None)
    c.denetim.append(("servis_kabul", None, {"teslim_alan": pad, "sahip": k["sahip_ad"]}, None))
    return {"satir_idler": idler, "grup": c.grup, "_taslaktan": taslaktan}


def kabul_et(v, anahtar):
    return _calistir("kabul", "kabul", anahtar, v, _kabul)


def _taslak(c, v):
    _alanlar(v, _KABUL_ALAN)
    govde = {a: b for a, b in v.items() if a not in ("taslak_id", "surum", "benzer_onay")}
    if len(_j(govde)) > 100000:
        raise ServisHatasi("Taslak çok büyük.")
    alan = {"sahip_ad": str(v.get("sahip_ad") or "")[:200], "veri": _j({"taslak": govde})}
    if v.get("taslak_id"):
        k = c.yukle(v["taslak_id"], _id(v.get("surum"), "Kayıt sürümü"), taslak=True)
        k["surum"] += 1
        c.s.execute(update(K).where(K.c.id == k["id"]).values(surum=k["surum"], **alan))
    else:
        kid = c.s.execute(insert(K).values(durum="TASLAK", surum=1, sahip_surum=1, ortak_cari=False,
                                           **alan, **c.aktor)).inserted_primary_key[0]
        c.k = {"id": int(kid), "surum": 1, "durum": "TASLAK"}


def taslak_kaydet(v, anahtar):
    return _calistir("taslak", "kabul", anahtar, v, _taslak)


def taslak_sil(kid, surum, anahtar):
    def fn(c, v):
        k = c.yukle(v["id"], _id(v["surum"]), taslak=True)
        c.s.execute(delete(K).where(K.c.id == k["id"]))
        return {"silindi": True}
    return _calistir("taslak_sil", "sil", anahtar, {"id": kid, "surum": surum}, fn)


# ------------------------------------------------------------------ hareketler
_HAR_ALAN = {"id", "surum", "tur", "tarih", "saat", "saat_otomatik", "personel_id", "karsi_kisi", "kalemler",
             "servis_cari_id", "servis_ad", "servis_tel", "kargo", "kargo_firma", "kargo_no", "dis_fis_no",
             "referans", "aciklama", "sonuc", "teshis", "hedef_donus", "teyit", "yetki_teyit", "sahip_surum",
             "eksik_gerekce", "eksik_teyit", "hazir", "yeni_urun", "yeni_seri", "saglayan", "yeni_konum",
             "kalan_yer", "belge_tur", "belge_id", "plan_id"}
_IZINLI = {
    "GONDER": MAGAZA, "SERVIS_ALDI": ("Y",), "YONLENDIR": ("S",), "DONUS": ("S", "Y"),
    "KONTROL": MAGAZA, "TESLIM": MAGAZA, "DOGRUDAN": ("S",), "DEGISIM": MAGAZA + ("S",),
    "ISTISNA": MAGAZA + ("Y", "S"), "BULUNDU": ("X",),
}
_PERSONEL_ROL = {"KABUL": "Teslim alan firma personeli", "GONDER": "Teslim eden firma personeli",
                 "DONUS": "Teslim alan firma personeli", "KONTROL": "Kontrol eden firma personeli",
                 "TESLIM": "Teslim eden firma personeli", "BULUNDU": "Teslim alan firma personeli",
                 "ISTISNA": "Bildiren firma personeli"}
SAGLAYAN = {"SERVIS": "Servis / tedarikçi", "STOK": "Kendi stoğumuz"}


def _servis_hedef(c, v):
    cid = _id(v.get("servis_cari_id"), "Servis carisi", False)
    ad, tel = _m(v.get("servis_ad"), "Servis firması", 150), _m(v.get("servis_tel"), "Servis telefonu", 40)
    if cid:
        cr = _cari(c.s, cid)
        ad, tel = cr.unvan[:150], tel or _cari_tel(cr)
        return f"c{cid}", ad, tel, cid
    if not ad:
        raise ServisHatasi("Servis / tedarikçi firması zorunludur.")
    return "n" + hashlib.sha1(_norm(ad).encode()).hexdigest()[:12], ad, tel, None


def _teslim_kontrol(c, v, karsi, teyit):
    k = c.k
    if not karsi:
        raise ServisHatasi("Ürünü fiilen teslim alan kişinin adı zorunludur.")
    if _id(v.get("sahip_surum"), "Ürün sahibi doğrulaması", False) != k["sahip_surum"]:
        raise ServisHatasi("Ürün sahibi bilgisi değişti veya doğrulanmadı. Kaydı yeniden açın.", "surum_cakismasi")
    if k["ortak_cari"] and _norm(karsi) == _norm(k["cari_unvan"]):
        raise ServisHatasi("Ortak cari adı teslim alan kişi olamaz.")
    yetki = _m(v.get("yetki_teyit"), "Teslim yetkisi", 300)
    if _norm(karsi) != _norm(k["sahip_ad"]) and not yetki:
        raise ServisHatasi(f"Teslim alan kişi ürün sahibinden farklı. {k['sahip_ad']} adına teslim yetkisini "
                           "veya teyidini yazın.", "yetki_teyit")
    return {"adina": k["sahip_ad"], "yetki_teyit": yetki, "teyit": teyit}


def _hareket(c, v):
    _alanlar(v, _HAR_ALAN)
    k = c.yukle(v.get("id"), _id(v.get("surum"), "Kayıt sürümü"))
    tur = _secim(v.get("tur"), _IZINLI, "İşlem türü")
    if k["durum"] == "KAPALI":
        raise ServisHatasi("Kayıt tamamlandı. Tekrar arıza için yeni servis kaydı açın.")
    t, saat, sk = _olay_zamani(v, c.an)
    karsi = _m(v.get("karsi_kisi"), "Karşı taraf kişisi")
    teyit = _m(v.get("teyit"), "Teyit", 300)
    ortak = {"referans": _m(v.get("referans"), "Belge referansı", 120),
             "dis_fis_no": _m(v.get("dis_fis_no"), "Dış servis fiş no", 80),
             "aciklama": _m(v.get("aciklama"), "Açıklama", 2000),
             "teshis": _m(v.get("teshis"), "Servis teşhisi", 2000), "teyit": teyit}
    sonuc = _secim(v.get("sonuc"), SONUCLAR, "Servis sonucu", "")
    if sonuc:
        ortak["sonuc"] = sonuc
    rol = _PERSONEL_ROL.get(tur)
    hedef = None
    if tur in ("GONDER", "YONLENDIR"):
        sk_, ad, tel, cid = _servis_hedef(c, v)
        ortak.update(servis_ad=ad, servis_tel=tel, servis_cari_id=cid,
                     hedef_donus=_tarih(v.get("hedef_donus"), "Hedef dönüş tarihi", False))
        if v.get("kargo") is True:
            kf = _m(v.get("kargo_firma"), "Kargo firması", 100, True)
            ortak.update(kargo_firma=kf, kargo_no=_m(v.get("kargo_no"), "Kargo takip no", 80))
            hedef, ortak["hedef_ad"] = f"Y:{c.grup[:8]}:{sk_}", f"Yolda ({kf} → {ad})"
        else:
            hedef, ortak["hedef_ad"] = f"S:{sk_}", f"Servis: {ad}"
    if tur in ("TESLIM", "DOGRUDAN"):
        ortak.update(_teslim_kontrol(c, v, karsi, teyit))
        if tur == "DOGRUDAN" and not teyit:
            raise ServisHatasi("Servisten doğrudan teslim için teyit bilgisi zorunludur.")
        hedef = "C"
    if tur == "DONUS":
        hedef = "MD"
    if tur == "BULUNDU":
        hedef = "M"
    if tur == "KONTROL":
        if not ortak["aciklama"]:
            raise ServisHatasi("Kontrol sonucunu yazın.")
        hedef = "MH" if v.get("hazir", True) is True else None
    if tur == "ISTISNA" and not ortak["aciklama"]:
        raise ServisHatasi("İstisna açıklaması zorunludur.")
    kalemler = v.get("kalemler")
    if not isinstance(kalemler, list) or not kalemler:
        raise ServisHatasi("En az bir ürün seçilmelidir.")
    if tur == "DEGISIM":
        if len(kalemler) != 1:
            raise ServisHatasi("Değişim tek ürün satırı için kaydedilir.")
        sag = _secim(v.get("saglayan"), SAGLAYAN, "Yeni ürünü sağlayan")
        yk = _secim(v.get("yeni_konum"), ("MAGAZA", "SERVIS", "MUSTERI"), "Yeni ürünün konumu")
        if not ortak["referans"] and not v.get("belge_id"):
            raise ServisHatasi("Eski ürünün kaldığını gösteren değişim belgesi / referansı zorunludur.")
        ortak.update(yeni_urun=_m(v.get("yeni_urun"), "Yeni ürün", 250, True),
                     yeni_seri=_m(v.get("yeni_seri"), "Yeni seri no", 120), saglayan=sag, sonuc="DEGISTI")
        sonuc = "DEGISTI"
        if sag == "STOK":
            if not v.get("belge_id"):
                raise ServisHatasi("Kendi stoğumuzdan verilen ürün için mevcut stok/fatura/irsaliye belgesini bağlayın.")
            if yk == "SERVIS":
                raise ServisHatasi("Kendi stoğumuzdan verilen ürün serviste bekleyemez.")
        if v.get("belge_id"):
            b = _bag_ekle(c, v.get("belge_tur"), v.get("belge_id"), "DEGISIM", kalemler[0].get("satir_id"))
            ortak["referans"] = ortak["referans"] or b["no"]
            ortak["belge"] = {"tur": b["tur"], "id": b["id"], "no": b["no"]}
        if yk == "MAGAZA":
            rol = "Yeni ürünü teslim alan firma personeli"
        elif yk == "MUSTERI":
            ortak.update(_teslim_kontrol(c, v, karsi, teyit))
            if sag == "STOK" or konum_turu(kalemler[0].get("kaynak")) in MAGAZA:
                rol = "Yeni ürünü teslim eden firma personeli"
            elif not teyit:
                raise ServisHatasi("Servisten doğrudan teslim için teyit bilgisi zorunludur.")
    pid, pad = _personel(c.s, v.get("personel_id"), rol or "", True) if rol else (None, None)
    if not rol and v.get("personel_id"):
        raise ServisHatasi("Bu işlemde firma personeli fiziksel teslim yapmaz; personel seçmeyin.")
    ortak["rol"] = rol
    eksik_g, eksik_t = _m(v.get("eksik_gerekce"), "Eksik aksesuar gerekçesi", 500), _m(v.get("eksik_teyit"), "Eksik teyidi", 300)
    if bool(eksik_g) != bool(eksik_t):
        raise ServisHatasi("Eksik aksesuar için gerekçe ve teyit birlikte girilmelidir.")

    olaylar = _olaylar(c.s, k["id"])
    idler = []
    for kal in kalemler:
        _alanlar(kal, {"satir_id", "varlik", "kaynak", "miktar", "aksesuarlar"})
        x = c.satir(kal.get("satir_id"))
        z = _zincir(x, olaylar)
        var, src = str(kal.get("varlik") or "A"), str(kal.get("kaynak") or "")
        kn = next((a for a in z["konumlar"] if a["varlik"] == var and a["konum"] == src), None)
        if kn is None:
            raise ServisHatasi(f"{x['urun_adi']}: seçilen kaynak konumda ürün yok.", "zincir")
        if kn["tur"] not in _IZINLI[tur]:
            raise ServisHatasi(f"{OLAYLAR[tur]} işlemi «{kn['ad']}» konumundan yapılamaz.")
        q = _mik(kal.get("miktar"))
        d = {**ortak, "kaynak_ad": kn["ad"], "goruntu": _goruntu(k, x)}
        if var != "A":
            d["goruntu"].update(urun_adi=kn["urun"], seri_no=kn["seri_no"], yeni_urun=True)
        if kn["tur"] in ("S", "Y"):
            d["kaynak_servis"] = kn["ad"].removeprefix("Servis: ")
        dst = hedef
        if tur == "SERVIS_ALDI":
            dst = "S:" + src.split(":", 2)[2]
            onceki = next(o for o in olaylar if o["hedef"] == src and o["satir_id"] == x["id"])
            for a in ("servis_ad", "servis_tel", "servis_cari_id", "kargo_firma", "kargo_no", "hedef_donus"):
                d[a] = onceki["veri"].get(a)
            d["hedef_ad"] = f"Servis: {d['servis_ad']}"
        elif tur == "YONLENDIR" and dst.split(":")[-1] == src.split(":")[-1]:
            raise ServisHatasi("Hedef servis kaynak servisle aynı olamaz.")
        elif tur == "KONTROL" and dst is None:
            dst = "MD" if src == "MH" else src
        elif tur == "ISTISNA":
            dst, d["hedef_ad"] = f"X:{c.grup[:8]}", f"Belirsiz / istisna (son: {kn['ad']})"
        elif tur == "DEGISIM":
            if var != "A":
                raise ServisHatasi("Değişim yalnız kabul edilen ürün için kaydedilir.")
            if d["yeni_seri"] and (q != 1 or d["yeni_seri"].lower() == (x["seri_no"] or "").lower()):
                raise ServisHatasi("Yeni seri numarası eskisinden farklı olmalı ve tek ürün için girilmelidir.")
            kalan = _m(v.get("kalan_yer"), "Eski ürünün kaldığı yer", 150) or (
                d.get("kaynak_servis") or "Mağaza")
            dst, d["hedef_ad"] = f"K:{c.grup[:8]}", f"{kalan} (değişimde kaldı)"
            if yk == "SERVIS":
                if kn["tur"] != "S":
                    raise ServisHatasi("Eski ürün serviste değil.")
                d["yeni_hedef"] = src
            else:
                d["yeni_hedef"] = "MD" if yk == "MAGAZA" else "C"
            d["aks_hedef"] = d["yeni_hedef"]
        if dst in _SABIT_AD:
            d["hedef_ad"] = _SABIT_AD[dst]
        ham = kal.get("aksesuarlar") or {}
        if not isinstance(ham, dict):
            raise ServisHatasi("Aksesuar bilgisi geçersiz.")
        d["aksesuarlar"] = {str(a): _mik(b, "Aksesuar miktarı", True) for a, b in ham.items()}
        d["aksesuarlar"] = {a: b for a, b in d["aksesuarlar"].items() if b > 0}
        o = {"id": 10 ** 9, "satir_id": x["id"], "tur": tur, "fiziksel": True, "gecerli": True, "tarih": t,
             "saat": saat, "miktar": q, "varlik": var, "kaynak": src, "hedef": dst, "veri": json.loads(_j(d))}
        if dst == "C" or d.get("yeni_hedef") == "C":
            z2 = _zincir(x, olaylar + [o])
            if z2["aks_eksik"]:
                if not eksik_g:
                    eks = ", ".join(f"{a['ad']} ({sayi(a['kalan'])})" for a in z2["aksesuarlar"] if _D(a["kalan"]) > 0)
                    raise ServisHatasi(f"{x['urun_adi']}: teslim edilmeyen aksesuar var: {eks}. "
                                       "Eksik teslim için gerekçe ve teyit girin.", "eksik_aksesuar")
                d.update(eksik_gerekce=eksik_g, eksik_teyit=eksik_t)
        oid = c.olay(tur, x["id"], d, tarih=t, saat=saat, saat_kaynak=sk, miktar=q, varlik=var, kaynak=src,
                     hedef=dst, personel_id=pid, personel_ad=pad, karsi_kisi=karsi or None)
        idler.append(oid)
        olaylar.append({**o, "id": oid, "veri": json.loads(_j(d))})
        if sonuc:
            x["veri"]["sonuc"] = sonuc
        if d["teshis"]:
            x["veri"]["teshis"] = d["teshis"]
        if tur == "KONTROL":
            x["veri"]["kontrol"] = d["aciklama"]
        if tur in ("GONDER", "YONLENDIR"):
            x["veri"]["hedef_donus"] = _js(d["hedef_donus"]) if d["hedef_donus"] else None
        if tur in ("GONDER", "DONUS", "DEGISIM", "DOGRUDAN") or (tur == "TESLIM"):
            x["veri"]["islem_durumu"] = ""
        _satir_yaz(c, x)
        for h in k["veri"].get("hatirlatmalar", []):
            if h.get("bitiren") == tur and h.get("satir_id") in (None, x["id"]):
                _hatirlatma_bitir(c, h)
    if v.get("plan_id"):
        _plan_kapat(c, v["plan_id"], "GERCEKLESTI")
    return {"olay_idler": idler, "grup": c.grup}


def hareket(v, anahtar):
    return _calistir("hareket", "teslim", anahtar, v, _hareket)


# ------------------------------------------------------------------ düzeltme
def _duzelt(c, v):
    _alanlar(v, {"id", "surum", "olay_id", "gerekce", "tarih", "saat", "personel_id", "karsi_kisi",
                 "miktar", "referans", "dis_fis_no", "iptal"})
    k = c.yukle(v.get("id"), _id(v.get("surum"), "Kayıt sürümü"))
    neden = _m(v.get("gerekce"), "Düzeltme gerekçesi", 500, True)
    olaylar = _olaylar(c.s, k["id"])
    o = next((a for a in olaylar if a["id"] == _id(v.get("olay_id"), "Hareket")), None)
    if o is None or not o["fiziksel"] or not o["gecerli"]:
        raise ServisHatasi("Düzeltilecek geçerli hareket bulunamadı.")
    hedefler = [a for a in olaylar if a["tur"] == "KABUL"] if o["tur"] == "KABUL" else [o]
    eski, yeni = {}, {}

    def degis(a, val):
        if (o.get(a) or None) != (val or None):
            eski[a], yeni[a] = o.get(a), val

    if v.get("iptal") is True:
        if o["tur"] == "KABUL":
            raise ServisHatasi("Kabul hareketi iptal edilemez. Ürünü müşteriye teslim edin.")
        degis("gecerli", False)
    else:
        if "tarih" in v or "saat" in v:
            t, saat, _ = _olay_zamani({"tarih": v.get("tarih", o["tarih"]), "saat": v.get("saat", o["saat"])}, c.an)
            degis("tarih", t)
            degis("saat", saat)
        if "personel_id" in v and v["personel_id"] not in (None, "", o["personel_id"]):
            if o["tur"] not in _PERSONEL_ROL and not o["veri"].get("rol"):
                raise ServisHatasi("Bu harekette firma personeli fiziksel teslim yapmadı.")
            pid, pad = _personel(c.s, v["personel_id"], "Personel")
            degis("personel_id", pid)
            degis("personel_ad", pad)
        if "karsi_kisi" in v:
            kk = _m(v["karsi_kisi"], "Karşı taraf kişisi", zorunlu=o["tur"] in ("TESLIM", "DOGRUDAN"))
            degis("karsi_kisi", kk or None)
        if "miktar" in v:
            q = _mik(v["miktar"])
            if q != _D(o["miktar"]):
                if o["tur"] in ("KABUL", "DEGISIM"):
                    raise ServisHatasi("Bu hareketin miktarı düzeltilemez.")
                degis("miktar", q)
        for a, n in (("referans", 120), ("dis_fis_no", 80)):
            if a in v and _m(v[a], a, n) != (o["veri"].get(a) or ""):
                eski[a], yeni[a] = o["veri"].get(a) or "", _m(v[a], a, n)
    if not yeni:
        raise ServisHatasi("Değişiklik yok.")
    for h in hedefler:
        kol = {a: b for a, b in yeni.items() if a in O.c}
        if "saat" in kol:
            kol["saat_kaynak"] = "duzeltme" if kol["saat"] else None
        veri = dict(h["veri"])
        veri.update({a: b for a, b in yeni.items() if a not in O.c})
        veri.setdefault("ilk_deger", {a: b for a, b in eski.items()})
        c.s.execute(update(O).where(O.c.id == h["id"]).values(veri=_j(veri), **kol))
    if o["tur"] == "KABUL":
        for a, b in (("tarih", "kabul_tarihi"), ("saat", "kabul_saati"), ("personel_id", "teslim_alan_id"),
                     ("personel_ad", "teslim_alan_ad"), ("karsi_kisi", "getiren")):
            if a in yeni:
                k[b] = yeni[a]
    if "miktar" in yeni or "gecerli" in yeni:
        x = c.satir(o["satir_id"])
        z = _zincir(x, _olaylar(c.s, k["id"]))
        if z["aks_eksik"] and not z["tamam"]:
            raise ServisHatasi("Düzeltme sonrası teslim edilmemiş aksesuar kalıyor.")
    c.olay("DUZELTME", o["satir_id"], {"olay_id": o["id"], "eski": eski, "yeni": yeni, "aciklama": neden})
    c.denetim.append(("servis_duzeltme", eski, yeni, neden))


def duzelt(v, anahtar):
    return _calistir("duzelt", "duzelt", anahtar, v, _duzelt)


def _sahip_duzelt(c, v):
    _alanlar(v, {"id", "surum", "gerekce", "cari_id", "ortak_cari", "sahip_ad", "telefon", "irtibat_ad",
                 "irtibat_telefon"})
    k = c.yukle(v.get("id"), _id(v.get("surum"), "Kayıt sürümü"))
    neden = _m(v.get("gerekce"), "Düzeltme gerekçesi", 500, True)
    yeni = _sahip(c.s, v)
    eski = {a: k[a] for a in yeni}
    if eski == yeni:
        raise ServisHatasi("Değişiklik yok.")
    k.update(yeni)
    k["sahip_surum"] += 1
    c.olay("SAHIP", None, {"eski": eski, "yeni": yeni, "aciklama": neden})
    c.denetim.append(("servis_sahip_duzeltme", eski, yeni, neden))


def sahip_duzelt(v, anahtar):
    return _calistir("sahip", "duzelt", anahtar, v, _sahip_duzelt)


# ------------------------------------------------------------------ bilgi güncellemeleri
_GUNCEL = {
    "DURUM": {"satir_id", "islem_durumu", "aciklama"},
    "SONUC": {"satir_id", "sonuc", "teshis", "aciklama", "garanti"},
    "NOT": {"satir_id", "aciklama"},
    "PLAN": {"satir_id", "plan_tur", "plan_tarih", "aciklama"},
    "PLAN_KAPAT": {"plan_id"},
    "TAKIP": {"sorumlu_id", "takip_tarihi", "takip_saati", "aciklama"},
    "ILETISIM": {"kanal", "kisi", "tarih", "saat", "saat_otomatik", "sonuc_metin", "personel_id", "aciklama"},
    "UCRET": {"ucret", "tahmini", "para_birimi"},
    "TEKLIF": {"tutar", "para_birimi", "aciklama"},
    "TEKLIF_BILDIR": {"teklif_surum", "kisi", "kanal", "tarih", "saat", "saat_otomatik"},
    "TEKLIF_KARAR": {"teklif_surum", "karar", "kisi", "kanal", "tarih", "saat", "saat_otomatik", "personel_id",
                     "aciklama"},
    "DOGRUDAN_ODEME": {"tutar", "para_birimi", "tarih", "aciklama"},
    "MALI_BAG": {"belge_tur", "belge_id", "amac", "satir_id"},
    "MALI_KALDIR": {"belge_tur", "belge_id", "aciklama"},
    "HATIRLATMA": {"satir_id", "plan_tarih", "plan_saat", "alici_id", "bitiren", "aciklama"},
}


def _pb(v):
    p = (str(v or "TRY")).upper()
    p = "TRY" if p == "TL" else p
    if not re.fullmatch(r"[A-Z]{3}", p):
        raise ServisHatasi("Para birimi geçersiz.")
    return p


def _plan_kapat(c, pid, durum):
    for p in c.k["veri"].get("planlar", []):
        if p["id"] == pid and p["durum"] == "ACIK":
            p["durum"] = durum
            return p
    raise ServisHatasi("Açık plan bulunamadı.")


def _aktif_teklif(k):
    t = k["veri"].get("teklifler") or []
    return t[-1] if t else None


def _guncelle(c, v):
    tur = _secim(v.get("tur"), _GUNCEL, "İşlem türü")
    _alanlar(v, _GUNCEL[tur] | {"id", "surum", "tur"})
    k = c.yukle(v.get("id"), _id(v.get("surum"), "Kayıt sürümü"))
    kv = k["veri"]
    ac = _m(v.get("aciklama"), "Açıklama", 2000, tur == "NOT")
    d, kw = {"aciklama": ac}, {}
    x = c.satir(v["satir_id"]) if v.get("satir_id") else None
    if tur in ("DURUM", "SONUC"):
        if x is None:
            raise ServisHatasi("Ürün satırı seçilmelidir.")
        if x["ozet"].get("tamam"):
            raise ServisHatasi("Teslimi tamamlanmış satırın durumu değiştirilemez.")
    if tur == "DURUM":
        yeni = _secim(v.get("islem_durumu"), ISLEM_DURUMLARI, "İşlem durumu", "")
        d.update(eski=x["veri"].get("islem_durumu", ""), yeni=yeni, metin=ISLEM_DURUMLARI[yeni])
        x["veri"]["islem_durumu"] = yeni
    elif tur == "SONUC":
        yeni = _secim(v.get("sonuc"), SONUCLAR, "Servis sonucu", "")
        if yeni == "DEGISTI" and x["veri"].get("sonuc") != "DEGISTI":
            raise ServisHatasi("Ürün değişimi için «Ürün Değişimi» işlemini kullanın.")
        d.update(eski=x["veri"].get("sonuc", ""), yeni=yeni, metin=SONUCLAR.get(yeni, "—"))
        x["veri"]["sonuc"] = yeni
        tsh = _m(v.get("teshis"), "Servis teşhisi", 2000)
        if tsh:
            x["veri"]["teshis"] = d["teshis"] = tsh
        if v.get("garanti"):
            x["veri"]["garanti"] = d["garanti"] = _secim(v["garanti"], GARANTI, "Garanti durumu")
    elif tur == "PLAN":
        p = {"id": c.grup[:12], "satir_id": x["id"] if x else None,
             "tur": _secim(v.get("plan_tur"), _IZINLI, "Plan türü"),
             "tarih": _js(_tarih(v.get("plan_tarih"), "Plan tarihi")), "aciklama": ac, "durum": "ACIK"}
        kv.setdefault("planlar", []).append(p)
        d["metin"] = f"{OLAYLAR[p['tur']]} planı: {p['tarih']}"
    elif tur == "PLAN_KAPAT":
        d["metin"] = OLAYLAR[_plan_kapat(c, v.get("plan_id"), "IPTAL")["tur"]]
    elif tur == "TAKIP":
        if "sorumlu_id" in v and (v["sorumlu_id"] or None) != k["sorumlu_id"]:
            k["sorumlu_id"], k["sorumlu_ad"] = _personel(c.s, v["sorumlu_id"], "Sorumlu personel", False)
        if "takip_tarihi" in v:
            k["takip_tarihi"] = _tarih(v["takip_tarihi"], "Takip tarihi", False)
            k["takip_saati"] = saat_ayikla(v.get("takip_saati")) if k["takip_tarihi"] else None
        d["metin"] = f"Sorumlu: {k['sorumlu_ad'] or '—'}, takip: {k['takip_tarihi'] or 'belirlenmemiş'}"
    elif tur == "ILETISIM":
        kw["tarih"], kw["saat"], kw["saat_kaynak"] = _olay_zamani(v, c.an, "Görüşme tarihi")
        kw["personel_id"], kw["personel_ad"] = _personel(c.s, v.get("personel_id"), "Görüşen personel")
        kw["karsi_kisi"] = _m(v.get("kisi"), "Görüşülen kişi", 200, True)
        d.update(kanal=_m(v.get("kanal"), "Kanal", 40, True), metin=_m(v.get("sonuc_metin"), "Görüşme sonucu", 500, True))
    elif tur == "UCRET":
        kv["ucret"] = _secim(v.get("ucret"), UCRET, "Ücret durumu")
        kv["tahmini"] = _js(_mik(v["tahmini"], "Tahmini ücret", True, 2)) if v.get("tahmini") not in (None, "") else None
        kv["tahmini_pb"] = _pb(v.get("para_birimi"))
        d["metin"] = UCRET[kv["ucret"]] + (f", tahmini {kv['tahmini']} {kv['tahmini_pb']}" if kv["tahmini"] else "")
    elif tur == "TEKLIF":
        liste = kv.setdefault("teklifler", [])
        for e in liste:
            e["gecerli"] = False
        t = {"surum": len(liste) + 1, "tutar": _js(_mik(v.get("tutar"), "Teklif tutarı", True, 2)),
             "pb": _pb(v.get("para_birimi")), "aciklama": ac, "durum": "HAZIR", "gecerli": True,
             "tarih": _js(c.an.date()), "hazirlayan": c.aktor["kullanici"]}
        liste.append(t)
        kv["ucret"] = "UCRETLI"
        d.update(teklif=dict(t), metin=f"Sürüm {t['surum']}: {t['tutar']} {t['pb']}")
    elif tur in ("TEKLIF_BILDIR", "TEKLIF_KARAR"):
        t = _aktif_teklif(k)
        if t is None or _id(v.get("teklif_surum"), "Teklif sürümü") != t["surum"]:
            raise ServisHatasi("Teklif değişti. Güncel teklif sürümünü açın.", "surum_cakismasi")
        if t["durum"] in ("ONAY", "RET"):
            raise ServisHatasi("Bu teklif sürümü için karar verilmiş. Yeni teklif oluşturun.")
        kw["tarih"], kw["saat"], kw["saat_kaynak"] = _olay_zamani(v, c.an)
        kw["karsi_kisi"] = _m(v.get("kisi"), "Müşteri / irtibat kişisi", 200, True)
        kayit = {"kisi": kw["karsi_kisi"], "kanal": _m(v.get("kanal"), "Kanal", 40), "tarih": _js(kw["tarih"]),
                 "saat": kw["saat"], "kullanici": c.aktor["kullanici"]}
        if tur == "TEKLIF_BILDIR":
            t.update(durum="BILDIRILDI", bildirim=kayit)
            d["metin"] = f"Sürüm {t['surum']} bildirildi"
        else:
            karar = _secim(v.get("karar"), ("ONAY", "RET"), "Karar")
            kw["personel_id"], kw["personel_ad"] = _personel(c.s, v.get("personel_id"), "Kararı kaydeden personel")
            kayit.update(personel_id=kw["personel_id"], personel=kw["personel_ad"], aciklama=ac)
            t.update(durum=karar, karar=kayit)
            d["metin"] = f"Sürüm {t['surum']} ({t['tutar']} {t['pb']}): " + ("Onaylandı" if karar == "ONAY" else "Reddedildi")
            for y in c.satirlar():
                if y["veri"].get("islem_durumu") == "ONAY":
                    y["veri"]["islem_durumu"] = ""
                    _satir_yaz(c, y)
            for h in kv.get("hatirlatmalar", []):
                if h.get("bitiren") == "TEKLIF_KARAR":
                    _hatirlatma_bitir(c, h)
        d["teklif_surum"] = t["surum"]
    elif tur == "DOGRUDAN_ODEME":
        kw["tarih"] = _olay_zamani(v, c.an)[0]
        o = {"tutar": _js(_mik(v.get("tutar"), "Tutar", hane=2)), "pb": _pb(v.get("para_birimi")),
             "tarih": _js(kw["tarih"]), "aciklama": ac}
        kv.setdefault("dogrudan_odemeler", []).append(o)
        d["metin"] = f"{o['tutar']} {o['pb']} (firma kasasına girmedi)"
    elif tur == "MALI_BAG":
        b = _bag_ekle(c, v.get("belge_tur"), v.get("belge_id"), v.get("amac"), x["id"] if x else None)
        d.update(belge=b, metin=f"{BELGELER[b['tur']][0]} {b['no']}")
    elif tur == "MALI_KALDIR":
        bt = _secim(v.get("belge_tur"), BELGELER, "Belge türü")
        yetki_zorunlu(*BELGELER[bt][5])
        bid = _id(v.get("belge_id"), "Belge")
        liste = kv.get("belgeler", [])
        b = next((e for e in liste if e["tur"] == bt and e["id"] == bid), None)
        if b is None:
            raise ServisHatasi("Bağlı belge bulunamadı.")
        if not ac:
            raise ServisHatasi("Bağı kaldırma gerekçesi zorunludur.")
        liste.remove(b)
        d.update(belge=b, metin=f"{BELGELER[bt][0]} {b['no']}")
    elif tur == "HATIRLATMA":
        d["metin"] = _hatirlatma_ekle(c, v, x, ac)
    if x is not None and tur in ("DURUM", "SONUC"):
        _satir_yaz(c, x)
    c.olay(tur, x["id"] if x else None, d, **kw)


def guncelle(v, anahtar):
    return _calistir("guncelle", "teslim", anahtar, v, _guncelle,
                     aktivite=isinstance(v, dict) and v.get("tur") == "HATIRLATMA")


# ------------------------------------------------------------------ mali belge bağları
def _belge_oku(s, tur, bid=None, q=None, cari_id=None, limit=50):
    etiket, tablo, no, tr, tutar, _y, _m_ = BELGELER[tur]
    insp = inspect(s.connection())
    if not insp.has_table(tablo):
        return []
    kol = {c["name"] for c in insp.get_columns(tablo)}
    sec = [f"id", f"{no} AS no", f"{tr} AS tarih", "cari_id", "durum", f"{tutar or 'NULL'} AS tutar"]
    for a in ("makbuz_turu", "fatura_turu", "onaylandi"):
        sec.append(a if a in kol else f"NULL AS {a}")
    kos, p = ["1=1"], {}
    if "is_deleted" in kol:
        kos.append("(is_deleted IS NULL OR is_deleted = :f)")
        p["f"] = False
    if bid:
        kos.append("id = :i")
        p["i"] = bid
    if cari_id:
        kos.append("cari_id = :c")
        p["c"] = cari_id
    if q:
        kos.append(f"lower({no}) LIKE :q")
        p["q"] = f"%{q.lower()}%"
    rows = s.execute(text(f"SELECT {', '.join(sec)} FROM {tablo} WHERE {' AND '.join(kos)} "
                          f"ORDER BY {tr} DESC, id DESC LIMIT {int(limit)}"), p).mappings().all()
    sonuc = []
    for r in rows:
        r = dict(r)
        r["tarih"] = date.fromisoformat(str(r["tarih"])[:10]) if r["tarih"] else None
        r["tutar"] = _D(r["tutar"]) if r["tutar"] is not None else None
        r["iptal"] = "iptal" in _norm(r["durum"])
        r["tur"], r["etiket"] = tur, etiket
        if r["makbuz_turu"]:
            r["etiket"] = "Ödeme makbuzu" if r["makbuz_turu"] == "ODEME" else "Tahsilat makbuzu"
        sonuc.append(r)
    return sonuc


def belge_ara(tur, q="", cari_id=None):
    _gerek("gor")
    _secim(tur, BELGELER, "Belge türü")
    yetki_zorunlu(*BELGELER[tur][5])
    with get_session() as s:
        return _belge_oku(s, tur, q=(q or "").strip(), cari_id=_id(cari_id, "Cari", False))


def _musteri_tarafi(b):
    m = BELGELER[b["tur"]][6]
    if b["tur"] == "makbuz":
        return b["makbuz_turu"] != "ODEME"
    if b["tur"] == "hizmet_fatura":
        return str(b["fatura_turu"] or "").startswith("GELIR")
    return m


def _bag_ekle(c, tur, bid, amac, satir_id=None):
    _secim(tur, BELGELER, "Belge türü")
    amac = _secim(amac, BELGE_AMAC, "Bağlantı amacı", "UCRET")
    yetki_zorunlu(*BELGELER[tur][5])
    bid = _id(bid, "Belge")
    liste = c.k["veri"].setdefault("belgeler", [])
    if any(e["tur"] == tur and e["id"] == bid for e in liste):
        raise ServisHatasi("Bu belge zaten bağlı.")
    r = _belge_oku(c.s, tur, bid)
    if not r or r[0]["iptal"]:
        raise ServisHatasi("Belge bulunamadı veya iptal edilmiş.")
    if c.k["cari_id"] and _musteri_tarafi(r[0]) and r[0]["cari_id"] != c.k["cari_id"]:
        raise ServisHatasi("Belge bu kaydın carisine ait değil.")
    b = {"tur": tur, "id": bid, "no": r[0]["no"], "amac": amac, "satir_id": _id(satir_id, "Satır", False)}
    liste.append(b)
    return b


def _mali(s, k):
    kv = k["veri"]
    t = _aktif_teklif(k)
    belgeler, gizli = [], 0
    tahsil = SIFIR
    faturalar = {}
    for b in kv.get("belgeler", []):
        if not yetki_var(*BELGELER[b["tur"]][5]):
            gizli += 1
            continue
        r = _belge_oku(s, b["tur"], b["id"])
        r = r[0] if r else {"tur": b["tur"], "id": b["id"], "no": b["no"], "etiket": BELGELER[b["tur"]][0],
                            "tarih": None, "tutar": None, "durum": "Bulunamadı", "iptal": True}
        r = {**r, "amac": b["amac"], "satir_id": b.get("satir_id")}
        belgeler.append(r)
        if r["iptal"] or b["amac"] != "UCRET":
            continue
        if b["tur"] == "makbuz" and r.get("makbuz_turu") == "TAHSILAT":
            tahsil += r["tutar"] or SIFIR
        elif b["tur"] in ("satis_fatura", "hizmet_fatura") and _musteri_tarafi(r):
            faturalar[(b["tur"], b["id"])] = r
    # Fatura kalanı cari açık kaleminden okunur; aynı makbuz ikinci kez sayılmaz.
    kalan, fatura_top = SIFIR, SIFIR
    for r in faturalar.values():
        fatura_top += r["tutar"] or SIFIR
        from database.models.cari import SatisHareketi
        H = SatisHareketi.__table__
        acik = s.execute(select(func.sum(H.c.kalan_acik_tutar)).where(
            H.c.cari_id == r["cari_id"], H.c.belge_no == r["no"], H.c.satis_tutari > 0)).scalar()
        r["kalan"] = _D(acik) if acik is not None else None
        kalan += r["kalan"] or SIFIR
    onayli = _D(t["tutar"]) if t and t["durum"] == "ONAY" else None
    return {"ucret": kv.get("ucret", "BELIRSIZ"), "tahmini": kv.get("tahmini"),
            "tahmini_pb": kv.get("tahmini_pb", "TRY"), "teklifler": kv.get("teklifler", []), "aktif": t,
            "onayli": onayli, "tahsil": tahsil, "faturalanan": fatura_top,
            "fatura_kalan": kalan if faturalar else None, "belgeler": belgeler, "gizli_belge": gizli,
            "dogrudan_odemeler": kv.get("dogrudan_odemeler", [])}


# ------------------------------------------------------------------ hatırlatma
def _hatirlatma_ekle(c, v, x, ac):
    from database.hatirlatma_notu_service import HatirlatmaNotuService
    from database.models.aktivite import Aktivite, AktiviteHatirlatmaNotu, AktiviteTekillik
    k = c.k
    if k["durum"] == "KAPALI" or (x and x["ozet"].get("tamam")):
        raise ServisHatasi("Tamamlanmış kayıt için hatırlatma kurulamaz.")
    t = _tarih(v.get("plan_tarih") or k["takip_tarihi"], "Hatırlatma tarihi")
    saat = saat_ayikla(v.get("plan_saat") if v.get("plan_tarih") else k["takip_saati"])
    uid = _id(v.get("alici_id"), "Alıcı", False)
    if uid is None and k["sorumlu_id"]:
        uid = c.s.execute(select(P.c.kullanici_id).where(P.c.personel_id == k["sorumlu_id"])).scalar()
    if uid is None:
        raise ServisHatasi("Sorumlu personelin eşleşmiş kullanıcısı yok. Hatırlatma alıcısını seçin.")
    bitiren = _secim(v.get("bitiren"), (*_IZINLI, "TEKLIF_KARAR"), "Bitiren işlem", "")
    parti = f"{x['id'] if x else 0}-{bitiren or 'GENEL'}"
    liste = k["veri"].setdefault("hatirlatmalar", [])
    mevcut = next((h for h in liste if h["parti"] == parti and not h.get("bitti")), None)
    veri = {"baslik": f"Servis {k['takip_no']} — {k['sahip_ad']}"[:200],
            "metin": ac or (x["urun_adi"] if x else "Servis takibi"), "tarih": t,
            "saat": saat[:5] if saat else "", "alici_user_idleri": [uid], "tekrar_dakika": 240}
    if mevcut:
        n = c.s.get(AktiviteHatirlatmaNotu, mevcut["not_id"])
        if n is not None and n.durum == "ACIK":
            if not HatirlatmaNotuService._gorebilir(c.s, n, int(oturum.user_id or 0)):
                raise ServisHatasi("Bu iş için başka bir kullanıcının kurduğu açık hatırlatma var.")
            veri["id"] = mevcut["not_id"]
        else:
            mevcut["bitti"] = True
            mevcut = None
    c.s.flush()
    n = HatirlatmaNotuService.kaydet(veri)
    a = c.s.get(Aktivite, n["aktivite_id"])
    c.s.refresh(a)
    a.kaynak_belge_tur, a.kaynak_belge_id, a.kaynak_belge_no = "SERVIS_TAKIP", k["id"], k["takip_no"]
    a.sorumlu_personel_id, a.cari_id = k["sorumlu_id"], k["cari_id"]
    if mevcut is None:
        sira = sum(1 for h in liste if h["parti"] == parti)
        a.teslim_partisi = f"{parti}-{sira}"[:40]
        c.s.add(AktiviteTekillik(kaynak_belge_tur="SERVIS_TAKIP", kaynak_belge_id=k["id"], tur_kod="HATIRLATMA_NOTU",
                                 teslim_partisi=a.teslim_partisi, aktivite_id=a.id))
        liste.append({"parti": parti, "not_id": n["id"], "aktivite_id": n["aktivite_id"],
                      "satir_id": x["id"] if x else None, "bitiren": bitiren, "bitti": False})
    c.s.flush()
    return f"{t:%d.%m.%Y}" + (f" — «{OLAYLAR[bitiren]}» ile biter" if bitiren else " — kayıt kapanınca biter")


def _hatirlatma_bitir(c, h):
    if h.get("bitti"):
        return
    from database.models.aktivite import Aktivite, AktiviteHatirlatmaNotu
    n = c.s.get(AktiviteHatirlatmaNotu, h["not_id"])
    if n is not None and n.durum == "ACIK":
        n.durum, n.tamamlayan_user_id = "TAMAMLANDI", int(oturum.user_id or 0)
        n.tamamlanma_tarihi = n.updated_at = c.an
        a = c.s.get(Aktivite, n.aktivite_id)
        if a is not None and a.durum not in ("TAMAMLANDI", "IPTAL"):
            a.durum, a.tamamlanma_tarihi, a.sonuc_kod, a.updated_at = "TAMAMLANDI", c.an, "HATIRLATMA", c.an
        c.s.flush()
    h["bitti"] = True


# ------------------------------------------------------------------ ekler
def _ek_hazirla(ad, icerik):
    if not isinstance(icerik, (bytes, bytearray)) or not icerik:
        raise ServisHatasi("Dosya boş.")
    if len(icerik) > EK_SINIR:
        raise ServisHatasi("Dosya en fazla 10 MB olabilir.")
    icerik = bytes(icerik)
    ad = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(ad or "ek"))[-150:] or "ek"
    kok = ad.rsplit(".", 1)[0] if "." in ad else ad
    if icerik[:5] == b"%PDF-":
        return kok + ".pdf", "application/pdf", icerik
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(icerik)) as im:
            if im.format not in ("JPEG", "PNG", "WEBP", "BMP", "GIF"):
                raise ValueError
            if im.width * im.height > 60_000_000:
                raise ValueError
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((2000, 2000))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=85)
    except Exception:
        raise ServisHatasi("Dosya okunamadı. JPG, PNG veya PDF seçin.") from None
    return kok + ".jpg", "image/jpeg", out.getvalue()


def ek_ekle(v, icerik, anahtar):
    """Eki ayrı işlemde kaydeder. Başarısızlık kabul/teslim kaydını etkilemez."""
    _gerek("gor")
    _gerek("teslim", True)
    _alanlar(v, {"id", "satir_id", "olay_id", "tur", "dosya_adi", "aciklama"})
    ad, mime, veri = _ek_hazirla(v.get("dosya_adi"), icerik)
    h = hashlib.sha256(bytes(icerik)).hexdigest()

    def fn(c, _v):
        k = c.yukle(v.get("id"))
        tur = _secim(v.get("tur"), EK_TURLERI, "Ek türü", "FOTO")
        sid = _id(v.get("satir_id"), "Ürün satırı", tur in ("KABUL_FOTO", "FOTO"))
        if sid:
            c.satir(sid)
        oid = _id(v.get("olay_id"), "Hareket", False)
        if oid and c.s.execute(select(O.c.id).where(O.c.id == oid, O.c.kabul_id == k["id"])).first() is None:
            raise ServisHatasi("Hareket bu kayda ait değil.")
        eid = c.s.execute(insert(E).values(
            kabul_id=k["id"], satir_id=sid, olay_id=oid, tur=tur, dosya_adi=ad, mime=mime, boyut=len(veri),
            ozet_hash=h, aciklama=_m(v.get("aciklama"), "Açıklama", 300), icerik=veri,
            **c.aktor)).inserted_primary_key[0]
        c.k = None
        return {"id": k["id"], "ek_id": int(eid), "takip_no": k["takip_no"]}

    return _calistir("ek", "teslim", anahtar, {**v, "hash": h}, fn)


def ek_getir(kid, eid):
    _gerek("gor")
    if not _var():
        raise ServisHatasi("Ek bulunamadı.", "bulunamadi")
    with get_session() as s:
        r = s.execute(select(E).where(E.c.id == _id(eid), E.c.kabul_id == _id(kid))).mappings().first()
    if r is None:
        raise ServisHatasi("Ek bulunamadı.", "bulunamadi")
    return {**dict(r), "icerik": bytes(r["icerik"])}


# ------------------------------------------------------------------ okuma
def hedef_durumu(t, saat, an) -> str:
    if not t:
        return "YOK"
    if isinstance(t, str):
        t = date.fromisoformat(t)
    if t < an.date():
        return "GECIKTI"
    if t == an.date():
        return "GECIKTI" if saat and saat[:5] < an.strftime("%H:%M") else "BUGUN"
    return "ILERIDE"


def _gorunum(k, x, an):
    z, d = x["ozet"], x["veri"]
    acik = [a for a in z["konumlar"] if a["tur"] in ACIK_KONUM]
    turler = {a["tur"] for a in acik}
    tamam = z["tamam"]
    hedef, hsaat, htur = k["takip_tarihi"], k["takip_saati"], "Takip"
    hd = date.fromisoformat(d["hedef_donus"]) if d.get("hedef_donus") and turler & {"S", "Y"} else None
    if hd and (not hedef or hd < hedef):
        hedef, hsaat, htur = hd, None, "Dönüş"
    bek = sorted((a for a in acik if a["giris"]), key=lambda a: a["giris"])
    bekleme, bekleme_k = None, ""
    if bek and not tamam:
        g = date.fromisoformat(bek[0]["giris"])
        bekleme = (an.date() - g).days
        bekleme_k = f"{OLAYLAR[bek[0]['giris_tur']]} ({g:%d.%m.%Y})"
    t = _aktif_teklif(k)
    so = z.get("son_olay") or [k["kabul_tarihi"].isoformat(), k["kabul_saati"]]
    g = lambda a: date.fromisoformat(z[a]) if z.get(a) else None  # noqa: E731
    return {
        "id": k["id"], "satir_id": x["id"], "sira": x["sira"], "takip_no": k["takip_no"], "surum": k["surum"],
        "kayit_durumu": k["durum"], "sahip_ad": k["sahip_ad"], "telefon": k["telefon"] or "",
        "getiren": k["getiren"] or "", "cari_id": k["cari_id"], "stok_id": x["stok_id"],
        "urun_adi": x["urun_adi"], "marka_model": " ".join(a for a in (x["marka"], x["model"]) if a),
        "marka": x["marka"] or "", "seri_no": x["seri_no"] or "", "miktar": _D(x["miktar"]), "birim": x["birim"],
        "durum": satir_durumu(x), "konum": konum_metni(x), "konumlar": z["konumlar"], "tamam": tamam,
        "kabul_tarihi": k["kabul_tarihi"], "gonderim": g("gonderim"), "donus": g("donus"), "teslim": g("teslim"),
        "tarih": date.fromisoformat(so[0]), "islem_saati": so[1],
        "teslim_alan": k["teslim_alan_ad"] or "Bilinmiyor (eksik)", "teslim_alan_id": k["teslim_alan_id"],
        "sorumlu": k["sorumlu_ad"] or "", "sorumlu_id": k["sorumlu_id"],
        "hedef": None if tamam else hedef, "hedef_saat": None if tamam else hsaat, "hedef_tur": htur,
        "hedef_durum": "TAMAM" if tamam else hedef_durumu(hedef, hsaat, an),
        "bekleme": bekleme, "bekleme_kaynak": bekleme_k,
        "serviste": bool(turler & {"S", "Y"}), "hazir": "MH" in turler,
        "onay": not tamam and (d.get("islem_durumu") == "ONAY" or bool(t and t["durum"] in ("HAZIR", "BILDIRILDI"))),
        "servisler": z["servisler"], "fisler": z["fisler"], "tur_sayisi": z["tur_sayisi"],
        "tekrar": bool(x["onceki_satir_id"]), "sonuc": SONUCLAR.get(d.get("sonuc"), ""),
        "_ara": _norm(" ".join(str(a or "") for a in (
            k["takip_no"], k["sahip_ad"], k["cari_unvan"], k["telefon"], k["irtibat_telefon"], k["getiren"],
            x["urun_adi"], x["urun_kodu"], x["marka"], x["model"], x["seri_no"], x["barkod"],
            *z["servisler"], *z["fisler"], *(a["seri_no"] for a in z["varliklar"].values())))),
    }


def _tum(f, an):
    with get_session() as s:
        q = select(K).where(K.c.durum != "TASLAK")
        if f.get("cari_id"):
            q = q.where(K.c.cari_id == _id(f["cari_id"]))
        if f.get("gorunum") in ("acik", "serviste", "onay", "hazir", "geciken", "hedefsiz"):
            q = q.where(K.c.durum == "ACIK")
        bas = {r["id"]: _row(r) for r in s.execute(q).mappings()}
        sq = select(S).join(K, K.c.id == S.c.kabul_id).where(q.whereclause)
        if f.get("stok_id"):
            sq = sq.where(S.c.stok_id == _id(f["stok_id"]))
        return [_gorunum(bas[r["kabul_id"]], _row(r, "veri", "ozet"), an)
                for r in s.execute(sq).mappings() if r["kabul_id"] in bas]


_GOR = {"tumu": lambda r: True, "acik": lambda r: not r["tamam"], "kapali": lambda r: r["tamam"],
        "serviste": lambda r: r["serviste"], "onay": lambda r: r["onay"], "hazir": lambda r: r["hazir"],
        "geciken": lambda r: r["hedef_durum"] == "GECIKTI", "hedefsiz": lambda r: r["hedef_durum"] == "YOK"}


def listele(f=None, sayfa=1, adet=100, sirala=None, an=None):
    from database.islem_siralama import kayitlari_sirala
    _gerek("gor")
    f = f or {}
    an = an or _simdi()
    bos = {"kayitlar": [], "toplam": 0, "sayfa": sayfa, "devam": False, "zaman": an}
    if not _var():
        return bos
    g = _secim(f.get("gorunum"), GORUNUMLER, "Görünüm", "tumu")
    if g == "taslak":
        with get_session() as s:
            rows = [_row(r) for r in s.execute(select(K).where(K.c.durum == "TASLAK").order_by(K.c.id.desc())).mappings()]
        return {**bos, "kayitlar": rows, "toplam": len(rows)}
    rows = [r for r in _tum(f, an) if _GOR[g](r)]
    ara = _norm(f.get("q")).split()
    bas, son = _tarih(f.get("bas"), "Başlangıç", False), _tarih(f.get("son"), "Bitiş", False)
    alan = _secim(f.get("tarih_alani"), ("kabul_tarihi", "gonderim", "donus", "teslim", "tarih"), "Tarih alanı", "kabul_tarihi")

    def uyar(r):
        if any(a not in r["_ara"] for a in ara):
            return False
        for fa, metin in (("musteri", f"{r['sahip_ad']} {r['telefon']} {r['getiren']}"),
                          ("urun", f"{r['urun_adi']} {r['marka_model']} {r['seri_no']}"),
                          ("servis", " ".join(r["servisler"])), ("durum", f"{r['durum']} {r['konum']}")):
            if f.get(fa) and _norm(f[fa]) not in _norm(metin):
                return False
        if f.get("konum") and not any(a["tur"] in (("M", "MD", "MH") if f["konum"] == "MAGAZA" else (f["konum"],))
                                      for a in r["konumlar"]):
            return False
        for fa in ("sorumlu_id", "teslim_alan_id"):
            if f.get(fa) and r[fa] != _id(f[fa]):
                return False
        if (bas or son) and (r[alan] is None or (bas and r[alan] < bas) or (son and r[alan] > son)):
            return False
        return True

    rows = kayitlari_sirala([r for r in rows if uyar(r)], kimlik="satir_id")
    if sirala and rows and sirala[0] in rows[0] and sirala[0] not in ("tarih", "islem_saati"):
        a, azalan = sirala
        dolu = [r for r in rows if r[a] not in (None, "")]
        dolu.sort(key=lambda r: _norm(r[a]) if isinstance(r[a], str) else r[a], reverse=azalan)
        rows = dolu + [r for r in rows if r[a] in (None, "")]
    elif sirala and not sirala[1]:
        rows.reverse()
    i = (max(1, int(sayfa)) - 1) * adet
    return {"kayitlar": [{a: b for a, b in r.items() if a != "_ara"} for r in rows[i:i + adet]],
            "toplam": len(rows), "sayfa": sayfa, "devam": i + adet < len(rows), "zaman": an}


def getir(kid, an=None) -> dict:
    _gerek("gor")
    kid = _id(kid, "Servis kaydı")
    if not _var():
        raise ServisHatasi("Servis kaydı bulunamadı.", "bulunamadi")
    with get_session() as s:
        r = s.execute(select(K).where(K.c.id == kid)).mappings().first()
        if r is None:
            raise ServisHatasi("Servis kaydı bulunamadı.", "bulunamadi")
        k = _row(r)
        an = an or _simdi(s)
        k["zaman"] = an
        k["firma"] = getattr(oturum, "firma_unvan", "") or ""
        if k["durum"] == "TASLAK":
            return k
        k["satirlar"] = _satirlar(s, kid)
        for x in k["satirlar"]:
            x["g"] = _gorunum(k, x, an)
            x["g"].pop("_ara")
            x["onceki"] = None
            if x["onceki_satir_id"]:
                o = s.execute(select(K.c.id, K.c.takip_no).join(S, S.c.kabul_id == K.c.id)
                              .where(S.c.id == x["onceki_satir_id"])).first()
                x["onceki"] = {"id": o[0], "takip_no": o[1]} if o else None
            x["sonrakiler"] = [{"id": o[0], "takip_no": o[1]} for o in s.execute(
                select(K.c.id, K.c.takip_no).join(S, S.c.kabul_id == K.c.id).where(S.c.onceki_satir_id == x["id"]))]
        k["olaylar"] = _olaylar(s, kid)
        for o in k["olaylar"]:
            o["etiket"] = OLAYLAR.get(o["tur"], o["tur"])
            b = o["veri"].get("belge")
            if b and not yetki_var(*BELGELER[b["tur"]][5]):
                o["veri"] = {"metin": "(yetki yok)"} if not o["fiziksel"] else \
                    {a: v for a, v in o["veri"].items() if a not in ("belge", "referans")}
        k["ekler"] = [dict(e) for e in s.execute(
            select(*[c for c in E.c if c.name != "icerik"]).where(E.c.kabul_id == kid).order_by(E.c.id)).mappings()]
        k["mali"] = _mali(s, k)
        k["veri"] = {a: v for a, v in k["veri"].items() if a != "belgeler"}
        k["guncel_telefon"] = ""
        if k["cari_id"] and not k["ortak_cari"] and izin("cari"):
            from database.models.cari import Cari
            c = s.get(Cari, k["cari_id"])
            if c is not None and not c.is_deleted:
                k["guncel_telefon"] = c.whatsapp or _cari_tel(c)
    ss = k["satirlar"]
    if k["durum"] == "KAPALI":
        k["durum_metni"] = "Değişimle Teslim Edildi" if any(_D(x["ozet"]["degisen"]) for x in ss) \
            else "Müşteriye Teslim Edildi"
    elif len(ss) == 1:
        k["durum_metni"] = ss[0]["g"]["durum"]
    else:
        n = sum(1 for x in ss if x["ozet"]["tamam"])
        kismi = n or any(_D(x["ozet"]["verilen"]) for x in ss)
        k["durum_metni"] = f"{'Kısmen Teslim' if kismi else 'Açık'} — {n}/{len(ss)} satır teslim edildi"
    return k


def ozetler(an=None) -> dict:
    _gerek("gor")
    rows = _tum({}, an or _simdi()) if _var() else []
    magaza, servis, hazir = defaultdict(Decimal), defaultdict(Decimal), []
    tekrar = defaultdict(lambda: {"kayit": 0, "tekrar": 0, "tur": 0})
    sureler = []
    toplam = defaultdict(Decimal)
    for r in rows:
        toplam[r["birim"]] += r["miktar"]
        for a in r["konumlar"]:
            q = _D(a["miktar"])
            if a["tur"] in MAGAZA:
                magaza[r["birim"]] += q
            elif a["tur"] in ("S", "Y"):
                servis[(a["ad"], r["birim"])] += q
            if a["tur"] == "MH":
                hazir.append({**{b: r[b] for b in ("id", "takip_no", "sahip_ad", "urun_adi", "birim", "bekleme")},
                              "miktar": q})
        t = tekrar[r["marka"] or r["urun_adi"]]
        t["kayit"] += 1
        t["tekrar"] += 1 if r["tekrar"] else 0
        t["tur"] += r["tur_sayisi"]
        if r["tamam"] and r["teslim"]:
            sureler.append({"id": r["id"], "takip_no": r["takip_no"], "urun_adi": r["urun_adi"],
                            "gun": (r["teslim"] - r["kabul_tarihi"]).days})
    return {"kabul_sayisi": len({r["id"] for r in rows}), "satir_sayisi": len(rows), "miktar": dict(toplam),
            "tur_sayisi": sum(r["tur_sayisi"] for r in rows), "magaza": dict(magaza),
            "servis": [{"servis": a, "birim": b, "miktar": q} for (a, b), q in sorted(servis.items())],
            "hazir": hazir,
            "tekrar": [{"grup": g, **t} for g, t in sorted(tekrar.items()) if t["tekrar"] or t["tur"] > t["kayit"]],
            "sureler": sureler,
            "ortalama_gun": round(sum(x["gun"] for x in sureler) / len(sureler), 1) if sureler else None}


# ------------------------------------------------------------------ etiket ve mesaj
def etiket_kodu(kid, satir_id) -> str:
    """Yalnız kimlik taşır; açmak için yetkili oturum gerekir. Satış barkodu biçiminde değildir."""
    firma = hashlib.sha1(str(getattr(oturum, "firma_uid", "") or oturum.company_id).encode()).hexdigest()[:8]
    return f"CINSRV:{firma}:{int(kid)}:{int(satir_id)}"


def etiket_coz(kod):
    _gerek("gor")
    m = re.fullmatch(r"CINSRV:([0-9a-f]{8}):(\d{1,10}):(\d{1,10})", (kod or "").strip())
    if not m:
        raise ServisHatasi("Geçerli bir servis etiketi değil.")
    kid, sid = int(m[2]), int(m[3])
    if etiket_kodu(kid, sid) != m[0]:
        raise ServisHatasi("Bu etiket başka bir firmaya ait.")
    k = getir(kid)
    if not any(x["id"] == sid for x in k.get("satirlar", [])):
        raise ServisHatasi("Etiketteki servis satırı bulunamadı.")
    return kid, sid


def mesaj_hazirla(kid, tur, satir_id=None) -> dict:
    """Hazır metin üretir; hiçbir kayıt yazmaz."""
    k = getir(kid)
    _secim(tur, MESAJLAR, "Mesaj türü")
    ss = [x for x in k["satirlar"] if not satir_id or x["id"] == satir_id]
    if tur == "hazir":
        ss = [x for x in ss if x["g"]["hazir"]]
    elif tur == "gonderim":
        ss = [x for x in ss if x["g"]["serviste"]]
    if not ss:
        raise ServisHatasi("Bu mesaja uygun ürün yok.")
    urun = ", ".join(x["urun_adi"] for x in ss)
    no = k["takip_no"]
    if tur == "kabul":
        m = f"{urun} ürününüz {k['kabul_tarihi']:%d.%m.%Y} tarihinde servis takibi için teslim alındı."
    elif tur == "gonderim":
        m = f"{urun} ürününüz servise gönderildi."
    elif tur == "onay":
        t = k["mali"]["aktif"]
        if not t or t["durum"] in ("ONAY", "RET"):
            raise ServisHatasi("Onay bekleyen güncel teklif yok.")
        m = f"{urun} için servis ücreti {sayi(t['tutar'])} {t['pb']}. İşleme devam etmek için onayınızı bekliyoruz."
    else:
        m = f"{urun} ürününüz teslime hazır."
    tel = k["telefon"] or k["guncel_telefon"] or ""
    return {"metin": f"Sayın {k['sahip_ad']}, {m} Takip no: {no}. {k['firma']}".strip(),
            "alici": k["sahip_ad"], "telefon": tel}


def whatsapp_adresi(telefon, metin) -> str:
    n = re.sub(r"\D", "", telefon or "")
    if n.startswith("00"):
        n = n[2:]
    elif n.startswith("0"):
        n = "90" + n[1:]
    elif len(n) == 10:
        n = "90" + n
    if not 11 <= len(n) <= 15:
        raise ServisHatasi("Bu kayıtta geçerli bir telefon numarası yok.")
    return f"https://wa.me/{n}?text={quote(metin)}"
