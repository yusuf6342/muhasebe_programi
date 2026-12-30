"""Firma veritabanında ortak, atomik iç fatura numarası tahsisi.

Kalıcı kimlik fatura.id'dir. Rezervasyonlar kısa işlemlerde yazılır; form açıkken
veritabanı kilidi tutulmaz. Sayaç hiçbir zaman geriye alınmaz.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import inspect as pyinspect
import json
import logging
import re
import unicodedata
import uuid
import weakref
from contextvars import ContextVar
from datetime import datetime

from sqlalchemy import (
    BigInteger, DateTime, Integer, String, Text, UniqueConstraint,
    event, func, inspect, select, text, update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column, object_session

from database.alis_fatura_kimlik import sistem_no_anahtar, sistem_no_temizle
from database.database import Base

log = logging.getLogger(__name__)

# seri -> (belge türü, önek, hane)
SERILER = {
    "alis": ("alis", "ARAY", 6),
    "satis": ("satis", "RAY-", 5),
    "hizmet_HSG": ("hizmet", "HSG", 6),
    "hizmet_HSI": ("hizmet", "HSI", 6),
    "hizmet_HAG": ("hizmet", "HAG", 6),
    "hizmet_HAI": ("hizmet", "HAI", 6),
    "alis_iade": ("alis_iade", "AIF", 6),
}
KILITLER = {
    "alis": "cin_alis_fatura_no",
    "satis": "cin_satis_fatura_no",
    "hizmet": "cin_hizmet_fatura_no",
    "alis_iade": "cin_alis_iade_fatura_no",
}
YETKILER = {
    "alis": ("alis_fatura_duzenleme", "alis_duzenleme", "yeni_kayit"),
    "satis": ("satis_duzenleme", "yeni_kayit"),
    "hizmet": ("finans_duzenleme", "yeni_kayit"),
}
MAKS_CAKISMA = 3


class FaturaNoSayaci(Base):
    __tablename__ = "fatura_no_sayaclari"
    seri: Mapped[str] = mapped_column(String(30), primary_key=True)
    son_sira: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    surum: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class FaturaNoRezervi(Base):
    __tablename__ = "fatura_no_rezervleri"
    __table_args__ = (UniqueConstraint("belge_turu", "anahtar", name="uq_fatura_no_rezerv"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    belge_turu: Mapped[str] = mapped_column(String(20), nullable=False)
    seri: Mapped[str | None] = mapped_column(String(30), nullable=True)
    fatura_no: Mapped[str] = mapped_column(String(30), nullable=False)
    anahtar: Mapped[str] = mapped_column(String(60), nullable=False)
    oturum: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    durum: Mapped[str] = mapped_column(String(20), nullable=False)
    fatura_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kullanici: Mapped[str | None] = mapped_column(String(120), nullable=True)
    zaman: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)


class FaturaOlusturmaIstegi(Base):
    __tablename__ = "fatura_olusturma_istekleri"
    belge_turu: Mapped[str] = mapped_column(String(20), primary_key=True)
    istek: Mapped[str] = mapped_column(String(64), primary_key=True)
    fatura_id: Mapped[int] = mapped_column(Integer, nullable=False)
    icerik_ozeti: Mapped[str] = mapped_column(String(64), nullable=False)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    zaman: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)


class FaturaNoDegisikligi(Base):
    __tablename__ = "fatura_no_degisiklikleri"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    belge_turu: Mapped[str] = mapped_column(String(20), nullable=False)
    fatura_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    eski_no: Mapped[str] = mapped_column(String(30), nullable=False)
    yeni_no: Mapped[str] = mapped_column(String(30), nullable=False)
    kullanici_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kullanici: Mapped[str | None] = mapped_column(String(120), nullable=True)
    zaman: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
    neden: Mapped[str] = mapped_column(Text, nullable=False)
    baglantilar: Mapped[str | None] = mapped_column(Text, nullable=True)


_S = FaturaNoSayaci.__table__
_R = FaturaNoRezervi.__table__
_I = FaturaOlusturmaIstegi.__table__
_D = FaturaNoDegisikligi.__table__
TABLOLAR = (_S, _R, _I, _D)
_hazir = weakref.WeakKeyDictionary()
_silinen_var = weakref.WeakKeyDictionary()
_baglam: ContextVar[dict | None] = ContextVar("fatura_no_baglami", default=None)


class NumaraCakismasi(ValueError):
    def __init__(self, mesaj, *, numara=None, fatura_id=None, tur=None, elle=False):
        super().__init__(mesaj)
        self.numara = numara
        self.fatura_id = fatura_id
        self.tur = tur
        self.elle = elle


class NumaraKaynagiHatasi(ValueError):
    pass


class _TekrarIstegi(Exception):
    pass


def hizmet_serisi(tur: str | None) -> str:
    onek = {"GELIR": "HSG", "GELIR_IADE": "HSI", "GIDER": "HAG", "GIDER_IADE": "HAI"}.get(
        (tur or "GIDER").strip().upper(), "HAG"
    )
    return "hizmet_" + onek


def model(tur: str):
    if tur == "alis":
        from database.models.alis_faturasi import AlisFaturasi
        return AlisFaturasi
    if tur == "satis":
        from database.models.satis_faturasi import SatisFaturasi
        return SatisFaturasi
    if tur == "hizmet":
        from database.models.hizmet_faturasi import HizmetFaturasi
        return HizmetFaturasi
    if tur == "alis_iade":
        from database.models.alis_iade_faturasi import AlisIadeFaturasi
        return AlisIadeFaturasi
    raise ValueError(f"Bilinmeyen belge türü: {tur}")


def _kolon(tur):
    return "iade_no" if tur == "alis_iade" else "fatura_no"


def _servis(tur):
    if tur == "alis":
        from database.alis_faturasi_service import AlisFaturasiService
        return AlisFaturasiService
    if tur == "satis":
        from database.satis_faturasi_service import SatisFaturasiService
        return SatisFaturasiService
    if tur == "hizmet":
        from database.hizmet_faturasi_service import HizmetFaturasiService
        return HizmetFaturasiService
    raise ValueError(tur)


def _session():
    from database.database import get_session
    return get_session()


def _motor(conn):
    return getattr(conn, "engine", conn)


def _onbellek_al(cache, motor):
    try:
        return bool(cache.get(motor))
    except TypeError:
        return False


def _onbellek_yaz(cache, motor):
    try:
        cache[motor] = True
    except TypeError:
        pass


def schema_hazirla(conn) -> None:
    motor = _motor(conn)
    if _onbellek_al(_hazir, motor):
        return
    insp = inspect(conn)
    eksik = [t for t in TABLOLAR if not insp.has_table(t.name)]
    if eksik:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('cin_fatura_no_schema'))"))
        for t in eksik:
            t.create(bind=conn, checkfirst=True)
    _onbellek_yaz(_hazir, motor)


def _kullanici():
    try:
        from database.session_manager import oturum
        return getattr(oturum, "user_id", None), (
            getattr(oturum, "kullanici_adi", None) or getattr(oturum, "ad_soyad", None)
        )
    except Exception:
        return None, None


def kilit(conn, tur: str) -> None:
    schema_hazirla(conn)
    if conn.dialect.name == "postgresql":
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": KILITLER[tur]})
    elif conn.dialect.name == "sqlite":
        # SQLite'ta okuma öncesi yazma kilidi al; veri değişmez.
        conn.execute(update(_S).where(_S.c.seri == "__kilit__").values(son_sira=_S.c.son_sira))


def sira_coz(seri: str, no) -> int | None:
    """Yalnız tam seri öneki + ASCII rakam. Özel biçimler sayacı ilerletmez."""
    _, onek, _ = SERILER[seri]
    s = sistem_no_temizle(no)
    if len(s) <= len(onek) or s[: len(onek)].upper() != onek.upper():
        return None
    kuyruk = s[len(onek):]
    if not re.fullmatch(r"[0-9]+", kuyruk):
        return None
    return int(kuyruk)


def numara_serisi(tur: str, no) -> str | None:
    for seri, (t, _, _) in SERILER.items():
        if t == tur and sira_coz(seri, no) is not None:
            return seri
    return None


def dogrula(no) -> str:
    s = sistem_no_temizle(no)
    if not s:
        raise ValueError("Kayıt No boş bırakılamaz. Bir numara yazın veya Numarayı Yeniden Oluştur'u kullanın.")
    if len(s) > 30:
        raise ValueError("Kayıt No en fazla 30 karakter olabilir.")
    if s == "…" or any(unicodedata.category(ch).startswith("C") for ch in s):
        raise ValueError("Kayıt No geçersiz karakter içeriyor.")
    return s


def _silinen_tablosu(conn) -> bool:
    motor = _motor(conn)
    if _onbellek_al(_silinen_var, motor):
        return True
    var = inspect(conn).has_table("finans_belge_no_rezerv")
    if var:
        _onbellek_yaz(_silinen_var, motor)
    return var


def mevcut_en_buyuk(conn, seri: str) -> int:
    """Yalnız ilk geçişte kullanılır."""
    tur, onek, _ = SERILER[seri]
    m = model(tur)
    kol = m.__table__.c[_kolon(tur)]
    en = 0
    for no in conn.execute(select(kol).where(func.upper(kol).like(onek.upper() + "%"))).scalars():
        s = sira_coz(seri, no)
        if s is not None:
            en = max(en, s)
    if _silinen_tablosu(conn):
        for no in conn.execute(
            text("SELECT belge_no FROM finans_belge_no_rezerv WHERE upper(belge_no) LIKE :p"),
            {"p": onek.upper() + "%"},
        ).scalars():
            s = sira_coz(seri, no)
            if s is not None:
                en = max(en, s)
    for no in conn.execute(
        select(_R.c.fatura_no).where(_R.c.belge_turu == tur, _R.c.seri == seri)
    ).scalars():
        s = sira_coz(seri, no)
        if s is not None:
            en = max(en, s)
    return en


def _sayac(conn, seri: str) -> int:
    tur = SERILER[seri][0]
    kilit(conn, tur)
    deger = conn.execute(select(_S.c.son_sira).where(_S.c.seri == seri)).scalar()
    if deger is None:
        deger = mevcut_en_buyuk(conn, seri)
        conn.execute(_S.insert().values(seri=seri, son_sira=deger, surum=1))
    return int(deger)


def _ileri(conn, seri: str, sira: int) -> None:
    mevcut = _sayac(conn, seri)
    if sira > mevcut:
        conn.execute(
            update(_S).where(_S.c.seri == seri, _S.c.son_sira < sira)
            .values(son_sira=sira, surum=_S.c.surum + 1)
        )


def _kayitli(conn, tur: str, no, haric_id=None):
    m = model(tur)
    t = m.__table__
    kol = t.c[_kolon(tur)]
    q = select(t.c.id).where(func.lower(func.trim(kol)) == sistem_no_anahtar(no))
    if haric_id:
        q = q.where(t.c.id != int(haric_id))
    return conn.execute(q.limit(1)).scalar()


def _rezerv(conn, tur, no):
    return conn.execute(
        select(_R).where(_R.c.belge_turu == tur, _R.c.anahtar == sistem_no_anahtar(no))
    ).mappings().first()


def _silinmis(conn, no) -> bool:
    if not _silinen_tablosu(conn):
        return False
    return conn.execute(
        text("SELECT 1 FROM finans_belge_no_rezerv WHERE lower(trim(belge_no)) = :n LIMIT 1"),
        {"n": sistem_no_anahtar(no)},
    ).first() is not None


def _sonraki(conn, seri: str, son: int) -> tuple[int, str]:
    tur, onek, hane = SERILER[seri]
    sira = int(son)
    while True:
        sira += 1
        no = f"{onek}{sira:0{hane}d}"
        if len(no) > 30:
            raise ValueError("Fatura numarası serisi izin verilen uzunluğu aştı.")
        if _kayitli(conn, tur, no) is not None:
            continue
        if _rezerv(conn, tur, no) is not None:
            continue
        if _silinmis(conn, no):
            continue
        return sira, no


def ayir(session, seri: str) -> str:
    """Kayıt işleminin kendi içinde numara tahsis eder."""
    conn = session.connection()
    son = _sayac(conn, seri)
    sira, no = _sonraki(conn, seri, son)
    _ileri(conn, seri, sira)
    session.info.setdefault("_fatura_no_tahsis", set()).add((SERILER[seri][0], sistem_no_anahtar(no)))
    return no


def onizle(seri: str) -> str:
    """Tanılama için tüketmeyen önizleme. Formlar rezerv() kullanır."""
    with _session() as s:
        conn = s.connection()
        schema_hazirla(conn)
        son = conn.execute(select(_S.c.son_sira).where(_S.c.seri == seri)).scalar()
        if son is None:
            son = _sayac(conn, seri)
        return _sonraki(conn, seri, int(son))[1]


def _birak(conn, tur, oturum, haric_anahtar=None):
    q = update(_R).where(
        _R.c.belge_turu == tur, _R.c.oturum == oturum, _R.c.durum == "AKTIF"
    )
    if haric_anahtar is not None:
        q = q.where(_R.c.anahtar != haric_anahtar)
    conn.execute(q.values(durum="BIRAKILDI", zaman=datetime.now()))


def rezerv(seri: str, oturum: str | None = None, *, yeniden: bool = False) -> str:
    """Yeni form için kalıcı rezervasyon. Aynı oturum aynı numarayı alır."""
    tur = SERILER[seri][0]
    oturum = str(oturum or uuid.uuid4().hex)
    try:
        with _session() as s:
            conn = s.connection()
            kilit(conn, tur)
            if not yeniden:
                aktif = conn.execute(
                    select(_R).where(
                        _R.c.belge_turu == tur, _R.c.seri == seri,
                        _R.c.oturum == oturum, _R.c.durum == "AKTIF",
                    ).order_by(_R.c.id.desc())
                ).mappings().first()
                if aktif is not None and _kayitli(conn, tur, aktif["fatura_no"]) is None:
                    return aktif["fatura_no"]
            _birak(conn, tur, oturum)
            no = ayir(s, seri)
            _, ad = _kullanici()
            conn.execute(_R.insert().values(
                belge_turu=tur, seri=seri, fatura_no=no, anahtar=sistem_no_anahtar(no),
                oturum=oturum, durum="AKTIF", kullanici=(str(ad)[:120] if ad else None),
                zaman=datetime.now(),
            ))
        return no
    except ValueError:
        raise
    except Exception as exc:
        log.exception("Fatura numarası ayrılamadı")
        raise NumaraKaynagiHatasi(
            "Ortak fatura numarası kaynağına erişilemedi. Veritabanı bağlantısını kontrol edin. "
            "Formdaki bilgiler korunuyor; yerel numara üretilmedi."
        ) from exc


def birak(tur: str, oturum: str | None) -> None:
    if not oturum:
        return
    with _session() as s:
        conn = s.connection()
        kilit(conn, tur)
        _birak(conn, tur, str(oturum))


def yeni_numara_hazirla(session, tur: str, veriler: dict, seri: str | None = None) -> str:
    """Yeni faturanın kesin kaydında numarayı ve rezervasyonu denetler."""
    from database.alis_fatura_kimlik import sistem_cakisan, sistem_cakisma_metni

    seri = seri or tur
    conn = session.connection()
    ctx = _baglam.get()
    if ctx and ctx.get("tur") == tur and ctx.get("istek"):
        istek = ctx["istek"]
        if conn.dialect.name == "postgresql":
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                {"k": f"cin_fatura_istek|{tur}|{istek}"},
            )
    kilit(conn, tur)
    if ctx and ctx.get("tur") == tur and ctx.get("istek"):
        var = conn.execute(select(_I.c.fatura_id).where(
            _I.c.belge_turu == tur, _I.c.istek == ctx["istek"]
        )).scalar()
        if var is not None:
            raise _TekrarIstegi()

    mod = veriler.get("_numara_modu")
    oturum = veriler.get("_olusturma_kimligi")
    ham = veriler.get("fatura_no")
    if mod == "elle":
        no = dogrula(ham)
    else:
        no = sistem_no_temizle(ham)
    if not no:
        return ayir(session, seri)

    m = model(tur)
    cakisan = sistem_cakisan(session, m, no)
    if cakisan is not None:
        raise NumaraCakismasi(
            sistem_cakisma_metni(session, cakisan, no),
            numara=no, fatura_id=int(cakisan.id), tur=tur, elle=(mod == "elle"),
        )
    r = _rezerv(conn, tur, no)
    if r is not None:
        if r["durum"] == "AKTIF" and (not oturum or r["oturum"] != str(oturum)):
            raise NumaraCakismasi(
                f"{no} numarası başka bir açık fatura formuna ayrılmış. "
                "Başka bir numara yazın veya Numarayı Yeniden Oluştur'u kullanın.",
                numara=no, tur=tur, elle=(mod == "elle"),
            )
        if mod in ("elle", "otomatik") and r["durum"] in ("KULLANILDI", "ESKI"):
            raise NumaraCakismasi(
                f"{no} numarası daha önce kullanılmış. Başka bir numara seçin.",
                numara=no, tur=tur, elle=(mod == "elle"),
            )
    if mod in ("elle", "otomatik") and _silinmis(conn, no):
        raise NumaraCakismasi(
            f"{no} numarası silinmiş bir belgede kullanılmış. Başka bir numara seçin.",
            numara=no, tur=tur, elle=(mod == "elle"),
        )
    return no


def ic_numara_hatasi(exc: BaseException, tur: str) -> bool:
    """Yalnız ilgili iç numaranın benzersizlik hatası."""
    t = model(tur).__tablename__
    kol = _kolon(tur)
    kisitlar = {f"{t}_{kol}_key", f"ix_{t}_{kol}"}
    if tur in ("alis", "satis", "hizmet"):
        kisitlar.add(f"uq_{tur}_sistem_fatura_no")
    gorulen = set()
    while exc is not None and id(exc) not in gorulen:
        gorulen.add(id(exc))
        if isinstance(exc, NumaraCakismasi):
            return True
        if isinstance(exc, IntegrityError):
            orig = exc.orig
            diag = getattr(orig, "diag", None)
            ad = getattr(diag, "constraint_name", None)
            kod = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
            if ad:
                return kod in (None, "23505") and ad in kisitlar
            mesaj = str(orig).strip()
            if mesaj == f"UNIQUE constraint failed: {t}.{kol}":
                return True
            return False
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return False


def _ozet(veriler, satirlar, ek=None) -> str:
    d = {k: v for k, v in dict(veriler).items() if not str(k).startswith("_")}
    # Çakışma kurtarmasında yalnız iç numara değişebilir.
    if veriler.get("_numara_modu") != "elle":
        d.pop("fatura_no", None)
    veri = {"veriler": d, "satirlar": list(satirlar or []), "ek": ek or {}}
    return hashlib.sha256(
        json.dumps(veri, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _istek_bul(tur, istek):
    with _session() as s:
        conn = s.connection()
        schema_hazirla(conn)
        r = conn.execute(select(_I).where(
            _I.c.belge_turu == tur, _I.c.istek == str(istek)
        )).mappings().first()
        return dict(r) if r is not None else None


def istek_sonucu(tur: str, istek: str):
    r = _istek_bul(tur, istek)
    if r is None:
        return None
    return _servis(tur).getir(int(r["fatura_id"]))


def _tekrar_sonucu(fn, tur, veriler, satirlar, args, kwargs, kayit, ozet):
    from database.access import yazma_zorunlu

    yazma_zorunlu(*YETKILER[tur])
    fid = int(kayit["fatura_id"])
    mevcut = _servis(tur).getir(fid)
    if mevcut is None or getattr(mevcut, "is_deleted", False):
        raise ValueError(
            "Bu formun daha önce kaydettiği fatura artık bulunamıyor. "
            "İkinci fatura oluşturulmadı. Gerekirse Yeni Fatura açın."
        )
    if kayit["icerik_ozeti"] == ozet:
        return mevcut
    if tur == "satis":
        from database import satis_lot_service as sls

        if (veriler.get("_lot_istemci") or sls.manuel_istek_mi(satirlar)
                or any(l[0]["tur"] == sls.MANUEL for l in sls.ozet_oku(fid).values())):
            raise sls.FaturaCakismasi(
                f"Bu kayıt isteği {mevcut.fatura_no} numarasıyla farklı içerikle daha önce kaydedilmiş. "
                "Kayıtlı fatura değiştirilmedi ve ikinci fatura oluşturulmadı.", fid)
    # Yanıt kaybolduktan sonra form değiştiyse aynı belgeyi güncelle.
    guncel_v = int(getattr(mevcut, "row_version", 1) or 1)
    if guncel_v != int(kayit["row_version"]):
        raise ValueError(
            f"Bu form {mevcut.fatura_no} olarak daha önce kaydedilmiş ve ardından değiştirilmiş. "
            "İkinci fatura oluşturulmadı. Kayıtlı faturayı listeden açın."
        )
    yeni = dict(veriler)
    for k in ("_olusturma_kimligi", "_numara_modu"):
        yeni.pop(k, None)
    yeni["fatura_no"] = mevcut.fatura_no
    if hasattr(mevcut, "row_version"):
        yeni["row_version"] = guncel_v
    return fn(yeni, satirlar, fid, *args, **kwargs)


def kayit_korumasi(tur: str):
    """Yeni fatura kaydını tekilleştirir ve gerçek iç numara çakışmasında yeniden dener."""
    def deco(fn):
        imza = pyinspect.signature(fn)

        @functools.wraps(fn)
        def wrapper(veriler, satir_verileri, fatura_id=None, *args, **kwargs):
            if fatura_id or not isinstance(veriler, dict):
                return fn(veriler, satir_verileri, fatura_id, *args, **kwargs)
            istek = veriler.get("_olusturma_kimligi")
            istek = str(istek) if istek else None
            if istek and len(istek) > 64:
                raise ValueError("Geçersiz fatura oluşturma kimliği.")
            mod = veriler.get("_numara_modu")
            otomatik = mod == "otomatik" or (
                mod is None and not sistem_no_temizle(veriler.get("fatura_no"))
            )
            ek = {}
            if args or kwargs:
                ek = {"args": args, "kwargs": kwargs}
            ozet = _ozet(veriler, satir_verileri, ek) if istek else ""
            veri = dict(veriler)
            ctx = {"tur": tur, "istek": istek, "ozet": ozet, "oturum": istek}
            token = _baglam.set(ctx)
            cakisma = 0
            try:
                while True:
                    if istek:
                        onceki = _istek_bul(tur, istek)
                        if onceki is not None:
                            _baglam.set(None)
                            return _tekrar_sonucu(fn, tur, veriler, satir_verileri, args, kwargs, onceki, ozet)
                    try:
                        return fn(veri if cakisma else veriler, satir_verileri, None, *args, **kwargs)
                    except Exception as exc:
                        if istek:
                            # Eşzamanlı aynı istek tamamlandıysa onun sonucunu döndür.
                            if isinstance(exc, _TekrarIstegi) or ic_numara_hatasi(exc, tur):
                                onceki = _istek_bul(tur, istek)
                                if onceki is not None:
                                    _baglam.set(None)
                                    return _tekrar_sonucu(
                                        fn, tur, veriler, satir_verileri, args, kwargs, onceki, ozet
                                    )
                        if isinstance(exc, _TekrarIstegi):
                            raise ValueError("Fatura kayıt isteği tamamlanamadı. Tekrar deneyin.") from exc
                        if not ic_numara_hatasi(exc, tur):
                            raise
                        cakisma += 1
                        log.warning(
                            "İç fatura numarası çakıştı: tür=%s numara=%s deneme=%s",
                            tur, veri.get("fatura_no"), cakisma,
                        )
                        if not otomatik:
                            if isinstance(exc, NumaraCakismasi):
                                raise
                            no = sistem_no_temizle(veri.get("fatura_no"))
                            fid = None
                            try:
                                with _session() as s:
                                    fid = _kayitli(s.connection(), tur, no)
                            except Exception:
                                log.exception("Çakışan fatura okunamadı")
                            raise NumaraCakismasi(
                                f"{no} sistem numarası başka bir faturada kayıtlı. "
                                "Kayıt durduruldu; formdaki bilgiler korunuyor.",
                                numara=no, fatura_id=fid, tur=tur, elle=(mod == "elle"),
                            ) from exc
                        if cakisma >= MAKS_CAKISMA:
                            raise NumaraCakismasi(
                                "Fatura numarası üç kez çakıştığı için kayıt yapılamadı. "
                                "Formdaki bilgiler korunuyor. Numarayı elle düzeltin veya "
                                "Numarayı Yeniden Oluştur'u kullanın.",
                                numara=veri.get("fatura_no"), tur=tur,
                            ) from exc
                        seri = hizmet_serisi(veri.get("fatura_turu")) if tur == "hizmet" else tur
                        if istek:
                            veri["fatura_no"] = rezerv(seri, istek, yeniden=True)
                        else:
                            with _session() as s:
                                veri["fatura_no"] = ayir(s, seri)
                                # Kalıcı tahsis: başka forma verilmesin.
                                conn = s.connection()
                                no = veri["fatura_no"]
                                ctx["gecici"] = ctx.get("gecici") or uuid.uuid4().hex
                                ctx["oturum"] = ctx["gecici"]
                                conn.execute(_R.insert().values(
                                    belge_turu=tur, seri=seri, fatura_no=no,
                                    anahtar=sistem_no_anahtar(no), oturum=ctx["gecici"],
                                    durum="AKTIF", zaman=datetime.now(),
                                ))
                                veri["_olusturma_kimligi"] = ctx["gecici"]
            finally:
                _baglam.reset(token)
        wrapper.__signature__ = imza
        return wrapper
    return deco


def _tur_bul(target):
    ad = getattr(target, "__tablename__", None)
    return {
        "alis_faturalari": "alis",
        "satis_faturalari": "satis",
        "hizmet_faturalari": "hizmet",
        "alis_iade_faturalari": "alis_iade",
    }.get(ad)


def _kullanildi(conn, tur, target, no):
    ctx = _baglam.get() or {}
    oturum = ctx.get("oturum") if ctx.get("tur") == tur else None
    anahtar = sistem_no_anahtar(no)
    seri = numara_serisi(tur, no)
    kilit(conn, tur)
    r = _rezerv(conn, tur, no)
    if r is not None and r["durum"] == "AKTIF" and r["oturum"] != oturum:
        raise NumaraCakismasi(
            f"{no} numarası başka bir açık fatura formuna ayrılmış.",
            numara=no, tur=tur,
        )
    if seri:
        _ileri(conn, seri, int(sira_coz(seri, no)))
    _, ad = _kullanici()
    deger = dict(
        fatura_no=str(no), seri=seri, durum="KULLANILDI", fatura_id=int(target.id),
        zaman=datetime.now(),
    )
    if r is None:
        conn.execute(_R.insert().values(
            belge_turu=tur, anahtar=anahtar, oturum=oturum,
            kullanici=(str(ad)[:120] if ad else None), **deger,
        ))
    else:
        conn.execute(update(_R).where(_R.c.id == r["id"]).values(**deger))
    if oturum:
        _birak(conn, tur, oturum, haric_anahtar=anahtar)


def _eklendi(mapper, conn, target):
    tur = _tur_bul(target)
    if not tur:
        return
    no = getattr(target, _kolon(tur))
    if not no:
        return
    _kullanildi(conn, tur, target, no)
    ctx = _baglam.get()
    if ctx and ctx.get("tur") == tur and ctx.get("istek") and not ctx.get("yazildi"):
        conn.execute(_I.insert().values(
            belge_turu=tur, istek=ctx["istek"], fatura_id=int(target.id),
            icerik_ozeti=ctx["ozet"], row_version=int(getattr(target, "row_version", 1) or 1),
            zaman=datetime.now(),
        ))
        ctx["yazildi"] = True


def _guncellendi(mapper, conn, target):
    tur = _tur_bul(target)
    if not tur:
        return
    kol = _kolon(tur)
    gecmis = inspect(target).attrs[kol].history
    if not gecmis.has_changes():
        return
    eski = gecmis.deleted[0] if gecmis.deleted else None
    yeni = getattr(target, kol)
    if eski == yeni or not yeni:
        return
    kilit(conn, tur)
    if eski:
        r = _rezerv(conn, tur, eski)
        if r is None:
            conn.execute(_R.insert().values(
                belge_turu=tur, seri=numara_serisi(tur, eski), fatura_no=str(eski),
                anahtar=sistem_no_anahtar(eski), durum="ESKI", fatura_id=int(target.id),
                zaman=datetime.now(),
            ))
        else:
            conn.execute(update(_R).where(_R.c.id == r["id"]).values(durum="ESKI", zaman=datetime.now()))
    _kullanildi(conn, tur, target, yeni)


def _silindi(mapper, conn, target):
    tur = _tur_bul(target)
    if not tur:
        return
    no = getattr(target, _kolon(tur))
    if not no:
        return
    kilit(conn, tur)
    seri = numara_serisi(tur, no)
    if seri:
        _ileri(conn, seri, int(sira_coz(seri, no)))
    if _rezerv(conn, tur, no) is None:
        conn.execute(_R.insert().values(
            belge_turu=tur, seri=seri, fatura_no=str(no), anahtar=sistem_no_anahtar(no),
            durum="ESKI", fatura_id=int(target.id), zaman=datetime.now(),
        ))


_kayitli_modeller = False


def olaylari_kaydet():
    global _kayitli_modeller
    if _kayitli_modeller:
        return
    _kayitli_modeller = True
    try:
        for tur in ("alis", "satis", "hizmet", "alis_iade"):
            m = model(tur)
            if not event.contains(m, "after_insert", _eklendi):
                event.listen(m, "after_insert", _eklendi)
                event.listen(m, "after_update", _guncellendi)
                event.listen(m, "before_delete", _silindi)
    except Exception:
        _kayitli_modeller = False
        raise


@event.listens_for(Session, "after_soft_rollback")
def _geri_alindi(session, _transaction):
    try:
        motor = _motor(session.get_bind())
        _hazir.pop(motor, None)
        _silinen_var.pop(motor, None)
    except Exception:
        pass
    ctx = _baglam.get()
    if ctx:
        ctx["yazildi"] = False


@event.listens_for(Session, "after_transaction_end")
def _islem_bitti(session, transaction):
    if transaction.parent is None:
        session.info.pop("_fatura_no_tahsis", None)


def gecis(conn) -> dict:
    """Ek tabloları oluşturur ve sayaçları yalnız ileri eşitler."""
    schema_hazirla(conn)
    sonuc = {}
    for seri in SERILER:
        tur = SERILER[seri][0]
        if not inspect(conn).has_table(model(tur).__tablename__):
            continue
        son = _sayac(conn, seri)
        en = mevcut_en_buyuk(conn, seri)
        if en > son:
            _ileri(conn, seri, en)
            son = en
        sonuc[seri] = son
    if inspect(conn).has_table("hizmet_faturalari"):
        ifade = "lower(btrim(fatura_no))" if conn.dialect.name == "postgresql" else "lower(trim(fatura_no))"
        cift = conn.execute(text(
            f"SELECT {ifade} FROM hizmet_faturalari GROUP BY {ifade} HAVING COUNT(*) > 1 LIMIT 1"
        )).first()
        if cift is None:
            conn.execute(text(
                f"CREATE UNIQUE INDEX IF NOT EXISTS uq_hizmet_sistem_fatura_no ON hizmet_faturalari ({ifade})"
            ))
        else:
            log.warning("Hizmet faturalarında mükerrer iç numara var; benzersiz indeks eklenmedi.")
    return sonuc
