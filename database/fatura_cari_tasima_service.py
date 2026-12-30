"""Fatura carisi değişince bağlı cari ve finans bağlantılarını tek işlemde taşır.

Fiziksel kasa/banka/POS hareketleri ve stok hareketleri yeniden yazılmaz.
Paylaştırılmış ödemede yalnız cari dağılım satırı bölünür.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import (
    DateTime, Integer, Numeric, String, Text, event, inspect as sa_inspect,
    or_, select,
)
from sqlalchemy.orm import Mapped, Session, mapped_column

from database.database import Base

logger = logging.getLogger(__name__)
ZERO = Decimal("0.00")
KURUS = Decimal("0.01")
IPTAL = {"İPTAL", "IPTAL"}


class FaturaCariDegisikligi(Base):
    """Denetim izi. Cari bakiye veya ekstre hareketi değildir."""

    __tablename__ = "fatura_cari_degisiklikleri"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    islem: Mapped[str] = mapped_column(String(30), nullable=False)
    fatura_turu: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    fatura_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    belge_no: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    eski_cari_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    yeni_cari_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kullanici_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kullanici_adi: Mapped[str | None] = mapped_column(String(120), nullable=True)
    zaman: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
    istek_anahtari: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    detay_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class FaturaCariOdemePayi(Base):
    """Tek kaynak ödemenin farklı carilere düşen cari dağılımı."""

    __tablename__ = "fatura_cari_odeme_paylari"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    belge_no: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    cari_islem_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    kaynak_cari_islem_id: Mapped[int] = mapped_column(Integer, nullable=False)
    cari_id: Mapped[int] = mapped_column(Integer, nullable=False)
    tutar: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    olusturma: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)


def _d(v) -> Decimal:
    if v is None or v == "":
        return ZERO
    return Decimal(str(v)).quantize(KURUS, rounding=ROUND_HALF_UP)


def _turler():
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.alis_iade_faturasi import AlisIadeFaturasi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi

    return {
        "alis_faturasi": (AlisFaturasi, "fatura_no"),
        "satis_faturasi": (SatisFaturasi, "fatura_no"),
        "hizmet_faturasi": (HizmetFaturasi, "fatura_no"),
        "alis_iade": (AlisIadeFaturasi, "iade_no"),
        "satis_iade": (SatisIadeFaturasi, "iade_no"),
    }


def tur_bul(obj) -> str | None:
    for tur, (model, _) in _turler().items():
        if isinstance(obj, model):
            return tur
    return None


def _kullanici():
    try:
        from database.session_manager import oturum
        return getattr(oturum, "user_id", None), (
            getattr(oturum, "kullanici_adi", None) or getattr(oturum, "ad_soyad", None)
        )
    except Exception:
        return None, None


def _json(v):
    return json.dumps(v, ensure_ascii=False, default=str, sort_keys=True)


def _satir(obj) -> dict:
    return {c.key: getattr(obj, c.key) for c in sa_inspect(obj).mapper.column_attrs}


def schema_hazirla(session) -> None:
    conn = session.connection()
    insp = sa_inspect(conn)
    for model in (FaturaCariDegisikligi, FaturaCariOdemePayi):
        if not insp.has_table(model.__tablename__):
            model.__table__.create(bind=conn, checkfirst=True)
    try:
        _denetim_tablosu.pop(conn.engine, None)
    except (TypeError, NameError):
        pass


def _var(session, model) -> bool:
    if model is None:
        return False
    cache = session.info.setdefault("_fatura_cari_tablolar", {})
    # Tablo varlığı işlemler arasında değişebilir; yalnız mevcut olanları önbelleğe al.
    ad = model.__tablename__
    conn = session.connection()
    key = (id(conn.engine), ad)
    if cache.get(key):
        return True
    var = sa_inspect(conn).has_table(ad)
    if var:
        cache[key] = True
    return var


def _liste(session, model, *kosul, kilit=False):
    if model is None or not _var(session, model):
        return []
    q = select(model).where(*kosul)
    if kilit:
        q = q.with_for_update().execution_options(populate_existing=True)
    return list(session.scalars(q).all())


def _m(tablo):
    for mp in Base.registry.mappers:
        if mp.local_table is not None and getattr(mp.local_table, "name", None) == tablo:
            return mp.class_
    return None


def _modeller():
    import importlib
    for ad in (
        "database.models.cari", "database.models.finans", "database.models.genel_muhasebe",
        "database.models.hizmet", "database.models.stok", "database.models.fon",
        "database.models.haftalik_odeme", "database.models.cek_senet",
    ):
        importlib.import_module(ad)


def denetim_yaz(session, *, islem, tur, fatura_id, belge_no, eski, yeni, detay, istek=None):
    schema_hazirla(session)
    uid, ad = _kullanici()
    kayit = FaturaCariDegisikligi(
        islem=islem, fatura_turu=tur, fatura_id=int(fatura_id), belge_no=belge_no,
        eski_cari_id=eski, yeni_cari_id=yeni, kullanici_id=uid, kullanici_adi=ad,
        zaman=datetime.now(), istek_anahtari=(str(istek)[:100] if istek else None),
        detay_json=_json(detay),
    )
    session.add(kayit)
    session.flush()
    return kayit


def _cari_ata(obj, cari) -> None:
    obj.cari_id = int(cari.id)
    mapper = sa_inspect(obj).mapper
    if "cari" in mapper.relationships:
        rel = mapper.relationships["cari"]
        if not rel.uselist and any(getattr(c, "name", None) == "cari_id" for c in rel.local_columns):
            obj.cari = cari


def _ci_tutar(ci) -> Decimal:
    return _d(ci.borc) - _d(ci.alacak)


def _finans_ozeti(session, belgeler):
    from database.models.finans import FinansHareketi

    if not belgeler:
        return []
    rows = _liste(session, FinansHareketi, FinansHareketi.belge_no.in_(sorted(belgeler)), kilit=True)
    return sorted(
        [
            {
                "id": int(r.id), "hesap_id": r.hesap_id, "tarih": str(r.tarih),
                "tur": r.hareket_turu, "belge_no": r.belge_no, "tutar": str(_d(r.tutar)),
                "para_birimi": r.para_birimi, "kur": str(r.kur),
            }
            for r in rows
        ],
        key=lambda x: x["id"],
    )


def _kilit(session, model, fid):
    q = select(model).where(model.id == int(fid)).with_for_update()
    if session.get_bind().dialect.name == "sqlite":
        # SQLite FOR UPDATE desteklemez; yazma kilidini veri değiştirmeden al.
        from sqlalchemy import update
        session.execute(
            update(model.__table__).where(model.__table__.c.id == int(fid))
            .values(id=model.__table__.c.id)
        )
    return session.scalar(q)


def bagli_imza(session, tur: str, fatura_id: int) -> str:
    """Faturanın bağlı cari/ödeme kayıtlarının ekran açılışındaki parmak izi."""
    _modeller()
    from database.models.cari import CariIslem, CariKapatma, SatisHareketi
    from database.models.finans import KasaMakbuzu

    model, alan = _turler()[tur]
    f = session.get(model, int(fatura_id))
    if f is None:
        return ""
    no = getattr(f, alan)
    cid = int(f.cari_id or 0)
    sh = _liste(session, SatisHareketi, SatisHareketi.belge_no == no, SatisHareketi.cari_id == cid)
    ids = [int(h.id) for h in sh]
    kap = []
    if ids:
        kap = _liste(
            session, CariKapatma,
            or_(CariKapatma.hedef_hareket_id.in_(ids),
                (CariKapatma.cari_id == cid) & (CariKapatma.kaynak_belge_no == no)),
            CariKapatma.iptal.is_(False),
        )
    belgeler = {no, f"FZO-{no}"} | {k.kaynak_belge_no for k in kap}
    ci = _liste(session, CariIslem, CariIslem.cari_id == cid, CariIslem.belge_no.in_(sorted(belgeler)))
    mk = _liste(session, KasaMakbuzu, KasaMakbuzu.belge_no.in_(sorted(belgeler)))
    veri = {
        "sh": sorted((h.id, h.cari_id, str(_d(h.satis_tutari)), str(_d(h.kalan_acik_tutar))) for h in sh),
        "kap": sorted((k.id, k.cari_id, k.kaynak_belge_no, k.hedef_hareket_id, str(_d(k.tutar))) for k in kap),
        "ci": sorted((c.id, c.cari_id, str(_d(c.borc)), str(_d(c.alacak)), str(c.tarih)) for c in ci),
        "mk": sorted((m.id, m.cari_id, str(_d(m.tutar)), m.durum) for m in mk),
    }
    return hashlib.sha256(_json(veri).encode("utf-8")).hexdigest()


def form_imzasi_al(dialog, tur: str, fatura) -> None:
    dialog._cari_tasima_imzasi = None
    fid = getattr(fatura, "id", None) if fatura is not None else None
    if not fid:
        return
    from database.database import get_session

    try:
        with get_session() as session:
            dialog._cari_tasima_imzasi = {
                "id": int(fid),
                "cari_id": int(fatura.cari_id or 0),
                "imza": bagli_imza(session, tur, int(fid)),
            }
    except Exception:
        logger.exception("Faturanın bağlı ödeme bilgisi okunamadı.")


def form_imzasi_ekle(dialog, veriler: dict) -> None:
    fatura = getattr(dialog, "fatura", None)
    kayit = getattr(dialog, "_cari_tasima_imzasi", None)
    if fatura is None or not getattr(fatura, "id", None):
        return
    if kayit and int(kayit["id"]) == int(fatura.id):
        veriler["beklenen_cari_id"] = int(kayit["cari_id"])
        veriler["bagli_kayit_imzasi"] = kayit["imza"]


def _diger_belge_mi(session, belge_no: str, haric: tuple[str, int] | None = None) -> bool:
    for tur, (model, alan) in _turler().items():
        if not _var(session, model):
            continue
        for f in session.scalars(select(model).where(getattr(model, alan) == belge_no)).all():
            if haric and (tur, int(f.id)) == haric:
                continue
            return True
    return False


def _askidaki_tahsisler(session, tur, fatura, onay_sirasinda=False):
    """Satış onayı kaldırılırken serbest kalan, henüz yeniden bağlanmamış tahsisler."""
    if tur != "satis_faturasi" or (getattr(fatura, "onaylandi", False) and not onay_sirasinda):
        return None, []
    if not _var(session, FaturaCariDegisikligi):
        return None, []
    son = session.scalar(
        select(FaturaCariDegisikligi)
        .where(
            FaturaCariDegisikligi.fatura_turu == tur,
            FaturaCariDegisikligi.fatura_id == int(fatura.id),
            FaturaCariDegisikligi.islem.in_(("ONAY_KALDIR", "ASKI_TASI", "ASKI_BITTI")),
        )
        .order_by(FaturaCariDegisikligi.id.desc())
        .limit(1)
    )
    if son is None or son.islem == "ASKI_BITTI":
        return None, []
    return son, list(json.loads(son.detay_json or "{}").get("tahsisler") or [])


def satis_onay_kaldirma_kaydet(session, fatura) -> None:
    from database.models.cari import CariKapatma, SatisHareketi

    session.flush()
    sh = _liste(session, SatisHareketi, SatisHareketi.belge_no == fatura.fatura_no,
                SatisHareketi.cari_id == int(fatura.cari_id))
    if not sh:
        return
    kap = _liste(session, CariKapatma, CariKapatma.hedef_hareket_id.in_([h.id for h in sh]),
                 CariKapatma.iptal.is_(False))
    if not kap:
        return
    tahsisler = [
        {
            "kapatma_id": int(k.id), "kaynak_belge_no": k.kaynak_belge_no,
            "kaynak_tur": k.kaynak_tur, "tutar": str(_d(k.tutar)),
            "para_birimi": k.para_birimi, "tarih": str(k.tarih),
            "cari_id": int(k.cari_id),
        }
        for k in kap
    ]
    denetim_yaz(session, islem="ONAY_KALDIR", tur="satis_faturasi", fatura_id=fatura.id,
                belge_no=fatura.fatura_no, eski=int(fatura.cari_id), yeni=int(fatura.cari_id),
                detay={"tahsisler": tahsisler})


def _pay_kaydi(session, ci, kaynak_id):
    mevcut = session.scalar(
        select(FaturaCariOdemePayi).where(FaturaCariOdemePayi.cari_islem_id == int(ci.id))
    )
    if mevcut is None:
        mevcut = FaturaCariOdemePayi(
            belge_no=ci.belge_no, cari_islem_id=int(ci.id),
            kaynak_cari_islem_id=int(kaynak_id), cari_id=int(ci.cari_id),
            tutar=abs(_ci_tutar(ci)),
        )
        session.add(mevcut)
    else:
        mevcut.cari_id = int(ci.cari_id)
        mevcut.tutar = abs(_ci_tutar(ci))
    return mevcut


def _birlestir(session, hedef, kaynak) -> None:
    """Aynı ödemenin aynı cariye dönen iki dağılımını birleştirir."""
    from database.models.cari import CariUsdKarsilik

    hedef.borc = _d(hedef.borc) + _d(kaynak.borc)
    hedef.alacak = _d(hedef.alacak) + _d(kaynak.alacak)
    hedef.doviz_borc = Decimal(str(hedef.doviz_borc or 0)) + Decimal(str(kaynak.doviz_borc or 0))
    hedef.doviz_alacak = Decimal(str(hedef.doviz_alacak or 0)) + Decimal(str(kaynak.doviz_alacak or 0))
    if _var(session, CariUsdKarsilik):
        for u in _liste(session, CariUsdKarsilik, CariUsdKarsilik.kaynak == "CARI_ISLEM",
                        CariUsdKarsilik.kaynak_id == int(kaynak.id)):
            session.delete(u)
    for p in _liste(session, FaturaCariOdemePayi, FaturaCariOdemePayi.cari_islem_id == int(kaynak.id)):
        session.delete(p)
    session.flush()
    session.delete(kaynak)
    session.flush()


def _bol(session, ci, pay: Decimal, yeni_cari):
    """Cari dağılımını böler; finans hareketi oluşturmaz."""
    from database.models.cari import CariIslem

    borc, alacak = _d(ci.borc), _d(ci.alacak)
    if (borc > 0 and alacak > 0) or (borc < 0 or alacak < 0):
        raise ValueError(f"{ci.belge_no}: ödeme yönü belirsiz; cari değişikliği kaydedilmedi.")
    toplam = borc if borc > 0 else alacak
    if pay <= 0 or pay >= toplam:
        raise ValueError(f"{ci.belge_no}: dağıtılacak ödeme payı geçersiz.")
    oran = pay / toplam
    deger = _satir(ci)
    deger.pop("id", None)
    deger["istek_anahtari"] = None
    deger["cari_id"] = int(yeni_cari.id)
    db = (Decimal(str(ci.doviz_borc or 0)) * oran).quantize(KURUS, rounding=ROUND_HALF_UP)
    da = (Decimal(str(ci.doviz_alacak or 0)) * oran).quantize(KURUS, rounding=ROUND_HALF_UP)
    deger.update(
        borc=pay if borc > 0 else ZERO,
        alacak=pay if alacak > 0 else ZERO,
        doviz_borc=db, doviz_alacak=da,
    )
    ci.borc = borc - deger["borc"]
    ci.alacak = alacak - deger["alacak"]
    ci.doviz_borc = Decimal(str(ci.doviz_borc or 0)) - db
    ci.doviz_alacak = Decimal(str(ci.doviz_alacak or 0)) - da
    yeni = CariIslem(**deger)
    session.add(yeni)
    session.flush()
    kok = session.scalar(select(FaturaCariOdemePayi).where(
        FaturaCariOdemePayi.cari_islem_id == int(ci.id)))
    kaynak_id = int(kok.kaynak_cari_islem_id) if kok is not None else int(ci.id)
    _pay_kaydi(session, ci, kaynak_id)
    _pay_kaydi(session, yeni, kaynak_id)
    session.flush()
    return yeni


def _satir_iade_kontrol(session, tur, fatura, eski_id, yeni_id):
    if tur not in ("satis_faturasi", "alis_faturasi", "satis_iade", "alis_iade"):
        return
    from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
    from database.models.alis_iade_faturasi import AlisIadeFaturasi, AlisIadeFaturasiSatiri
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
    from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeFaturasiSatiri

    if tur in ("satis_faturasi", "satis_iade"):
        fm, fs, im, ins = SatisFaturasi, SatisFaturasiSatiri, SatisIadeFaturasi, SatisIadeFaturasiSatiri
    else:
        fm, fs, im, ins = AlisFaturasi, AlisFaturasiSatiri, AlisIadeFaturasi, AlisIadeFaturasiSatiri
    if not all(_var(session, m) for m in (fm, fs, im, ins)):
        return
    q = (
        select(im, fm)
        .join(ins, ins.iade_id == im.id)
        .join(fs, fs.id == ins.kaynak_fatura_satiri_id)
        .join(fm, fm.id == fs.fatura_id)
    )
    if tur in ("satis_faturasi", "alis_faturasi"):
        q = q.where(fm.id == int(fatura.id), im.cari_id == eski_id)
    else:
        q = q.where(im.id == int(fatura.id), fm.cari_id == eski_id)
    for iade, kaynak in session.execute(q).all():
        if (iade.durum or "") not in IPTAL:
            raise ValueError(
                f"{iade.iade_no} iadesi {kaynak.fatura_no} faturasının satırına bağlı. "
                "İade ile kaynak fatura farklı carilerde bırakılamaz; cari değişikliği kaydedilmedi."
            )


def tasi(session, tur: str, fatura, yeni_cari_id: int, *, eski_cari_id: int | None = None,
         veriler: dict | None = None, surum_artir: bool = False) -> dict:
    """Faturayı ve bağlı etkileri aynı oturumda taşır. Commit çağırmaz."""
    from database.models.cari import Cari, CariIslem, CariKapatma, CariUsdKarsilik, SatisHareketi
    from database.models.finans import (
        FinansEvrakKimligi, KasaMakbuzu, KrediKartiOdeme, PosValorKaydi, SatisFaturaMakbuzBagi,
    )

    _modeller()
    veriler = veriler or {}
    model, alan = _turler()[tur]
    fid = int(fatura.id)
    no = (getattr(fatura, alan) or "").strip()
    yeni_id = int(yeni_cari_id or 0)

    # Veritabanındaki güncel cariyi kilitleyerek oku.
    db = session.execute(
        select(model.__table__).where(model.__table__.c.id == fid).with_for_update()
    ).mappings().first()
    if db is None:
        raise ValueError("Fatura bulunamadı.")
    eski_id = int(eski_cari_id if eski_cari_id is not None else (db["cari_id"] or 0))
    if int(db["cari_id"] or 0) != eski_id:
        raise ValueError("Bu fatura başka bir kullanıcı tarafından değiştirilmiş. Listeyi yenileyip tekrar açın.")
    if eski_id == yeni_id:
        return {"degisti": False}
    if (db.get("durum") or "") in IPTAL or bool(db.get("is_deleted") or False):
        raise ValueError("İptal edilmiş veya silinmiş faturanın carisi değiştirilemez.")
    beklenen = veriler.get("row_version")
    if beklenen is not None and "row_version" in db and int(beklenen) != int(db["row_version"] or 1):
        raise ValueError("Bu fatura başka bir kullanıcı tarafından değiştirilmiş. Listeyi yenileyip tekrar açın.")
    if veriler.get("beklenen_cari_id") not in (None, "") and int(veriler["beklenen_cari_id"]) != eski_id:
        raise ValueError("Faturanın carisi başka bir kullanıcı tarafından değiştirilmiş. Faturayı tekrar açın.")

    schema_hazirla(session)
    istek = veriler.get("cari_degisiklik_istek")
    if istek:
        onceki = session.scalar(select(FaturaCariDegisikligi).where(
            FaturaCariDegisikligi.istek_anahtari == str(istek)[:100]))
        if onceki is not None:
            raise ValueError("Bu cari değişiklik isteği daha önce işlendi. Faturayı yeniden açın.")

    eski = session.get(Cari, eski_id)
    yeni = session.get(Cari, yeni_id)
    if yeni is None or bool(getattr(yeni, "is_deleted", False)):
        raise ValueError("Seçilen cari hesap bu firmada bulunamadı.")

    imza = veriler.get("bagli_kayit_imzasi")
    if imza and imza != bagli_imza(session, tur, fid):
        raise ValueError("Faturaya bağlı ödeme veya kapama başka bir kullanıcı tarafından değiştirilmiş. Faturayı tekrar açın.")

    # Aynı numara farklı belge türünde ve bu carilerden birindeyse belirsiz taşıma yapma.
    for diger_tur, (diger, diger_alan) in _turler().items():
        if diger_tur == tur or not _var(session, diger):
            continue
        cakisan = session.scalar(select(diger.id).where(
            getattr(diger, diger_alan) == no, diger.cari_id.in_([eski_id, yeni_id])).limit(1))
        if cakisan is not None:
            raise ValueError(
                f"{no} numarası başka bir belge türünde de kullanılıyor. "
                "Bağlantılar kesin ayrıştırılamadığı için cari değişikliği kaydedilmedi."
            )

    # Bağlı iadeler ayrı belgelerdir; kaynak faturayla farklı carilerde bırakılamaz.
    for iade_tur in ("satis_iade", "alis_iade"):
        if (tur, iade_tur) not in (("satis_faturasi", "satis_iade"), ("alis_faturasi", "alis_iade")):
            continue
        imodel, ialan = _turler()[iade_tur]
        for iade in _liste(session, imodel, imodel.kaynak_fatura_id == fid, kilit=True):
            if (iade.durum or "") not in IPTAL and int(iade.cari_id or 0) != yeni_id:
                raise ValueError(
                    f"{no} faturasına bağlı {getattr(iade, ialan)} iadesi var. "
                    "Önce bağlı iadeyi iptal edin; cari değişikliği kaydedilmedi."
                )
    if tur in ("satis_iade", "alis_iade") and getattr(fatura, "kaynak_fatura_id", None):
        kaynak_model = _turler()["satis_faturasi" if tur == "satis_iade" else "alis_faturasi"][0]
        kaynak = session.get(kaynak_model, int(fatura.kaynak_fatura_id))
        if kaynak is not None and int(kaynak.cari_id or 0) != yeni_id:
            raise ValueError(
                f"{no} iadesi {kaynak.fatura_no} faturasına bağlı. "
                "İade, kaynak faturadan farklı bir cariye taşınamaz."
            )

    # Başlıkta kaynak gösterilmeyen, satır üzerinden bağlı iadeler.
    _satir_iade_kontrol(session, tur, fatura, eski_id, yeni_id)

    session.flush()
    sh = _liste(session, SatisHareketi, SatisHareketi.belge_no == no,
                SatisHareketi.cari_id == eski_id, kilit=True)
    hedef_sh = _liste(session, SatisHareketi, SatisHareketi.belge_no == no,
                      SatisHareketi.cari_id == yeni_id, kilit=True)
    if hedef_sh:
        raise ValueError(
            f"{no} için yeni caride zaten bir cari hareket var. "
            "Mükerrer etkiyi önlemek için cari değişikliği kaydedilmedi."
        )
    sh_ids = {int(h.id) for h in sh}

    gelen = _liste(session, CariKapatma, CariKapatma.hedef_hareket_id.in_(sorted(sh_ids)),
                   CariKapatma.iptal.is_(False), kilit=True) if sh_ids else []
    for k in gelen:
        if int(k.cari_id) != eski_id:
            raise ValueError(f"{no}: kapama kaydı farklı bir cariye ait. Cari değişikliği kaydedilmedi.")

    iade_once: list[dict] = []
    iade_degisen: dict[str, list] = defaultdict(list)
    iade_odeme_nolari: set[str] = set()
    # Satış iadesinin müşteriye yapılan para iadeleri aynı iadeye aittir.
    if tur in ("satis_iade", "alis_iade"):
        from types import SimpleNamespace

        from database.models.satis_iade_faturasi import SatisIadeOdemesi

        if tur == "satis_iade":
            iade_odemeleri = _liste(session, SatisIadeOdemesi, SatisIadeOdemesi.iade_id == fid,
                                    SatisIadeOdemesi.iptal.is_(False), kilit=True)
        else:
            # Alış iadesinin tahsilatları "<iade no>-T<sıra>" numarasıyla yazılır.
            iade_odemeleri = [
                SimpleNamespace(belge_no=b) for b in sorted({
                    c.belge_no for c in _liste(session, CariIslem, CariIslem.cari_id == eski_id,
                                               CariIslem.islem_turu == "Alış İade Tahsilatı",
                                               CariIslem.belge_no.like(f"{no}-T%"), kilit=True)
                    if c.belge_no.startswith(f"{no}-T") and c.belge_no[len(no) + 2:].isdigit()})]
        for io in iade_odemeleri:
            for mdl in (SatisHareketi, CariIslem):
                for r in _liste(session, mdl, mdl.cari_id == eski_id, mdl.belge_no == io.belge_no, kilit=True):
                    if _liste(session, mdl, mdl.cari_id == yeni_id, mdl.belge_no == io.belge_no):
                        raise ValueError(f"{io.belge_no} iade ödemesi yeni caride de bulunuyor. Cari değişikliği kaydedilmedi.")
                    iade_once.append({"tablo": r.__tablename__, **_satir(r)})
                    _cari_ata(r, yeni)
                    iade_degisen[r.__tablename__].append(int(r.id))
            iade_odeme_nolari.add(io.belge_no)
        session.flush()
        if iade_odeme_nolari:
            for k in _liste(session, CariKapatma, CariKapatma.cari_id == eski_id,
                            CariKapatma.kaynak_belge_no == no,
                            CariKapatma.hedef_belge_no.in_(sorted(iade_odeme_nolari)),
                            CariKapatma.iptal.is_(False), kilit=True):
                iade_once.append({"tablo": k.__tablename__, **_satir(k)})
                k.cari_id = yeni_id
                iade_degisen["cari_kapatmalar"].append(int(k.id))
            session.flush()

    giden = _liste(session, CariKapatma, CariKapatma.cari_id == eski_id,
                   CariKapatma.kaynak_belge_no == no, CariKapatma.iptal.is_(False), kilit=True)
    for k in giden:
        if int(k.hedef_hareket_id) not in sh_ids:
            raise ValueError(
                f"{no} belgesi eski carideki {k.hedef_belge_no} belgesiyle mahsup edilmiş. "
                "Önce bu mahsubu kaldırın; cari değişikliği kaydedilmedi."
            )

    # Ödeme kaynakları: kapamalar + faturanın kendi ürettiği ödemeler.
    paylar: dict[str, Decimal] = defaultdict(lambda: ZERO)
    kap_grup: dict[str, list] = defaultdict(list)
    for k in gelen:
        paylar[k.kaynak_belge_no] += _d(k.tutar)
        kap_grup[k.kaynak_belge_no].append(k)

    askı_kayit, askida = _askidaki_tahsisler(session, tur, fatura)
    askida = [a for a in askida if int(a.get("cari_id") or 0) == eski_id]
    for a in askida:
        paylar[a["kaynak_belge_no"]] += _d(a["tutar"])

    dogrudan: set[str] = set()
    eski_ci_aday = _liste(
        session, CariIslem, CariIslem.cari_id == eski_id,
        or_(CariIslem.belge_no == no, CariIslem.belge_no == f"FZO-{no}",
            CariIslem.belge_no.like(f"FZO-{no}-%")),
        kilit=True,
    )
    for ci in eski_ci_aday:
        b = ci.belge_no or ""
        kok = f"FZO-{no}"
        if b == no or b == kok or (b.startswith(kok + "-") and b[len(kok) + 1:].isdigit()):
            dogrudan.add(b)

    makbuz_baglari = []
    if tur == "satis_faturasi":
        makbuz_baglari = _liste(session, SatisFaturaMakbuzBagi,
                                SatisFaturaMakbuzBagi.fatura_id == fid, kilit=True)
        for bag in makbuz_baglari:
            mk = session.get(KasaMakbuzu, int(bag.makbuz_id))
            if mk is None or (mk.durum or "") in IPTAL:
                continue
            if int(mk.cari_id) == eski_id:
                if mk.belge_no not in paylar:
                    paylar[mk.belge_no] += _d(bag.fatura_kapanan)
                dogrudan.add(mk.belge_no)

    kartlar = []
    kart_turleri = {
        "alis_faturasi": ("ALIS",),
        "hizmet_faturasi": ("HIZMET", "HIZMET_FATURA", "GIDER", "GELIR"),
        "satis_faturasi": ("SATIS",),
    }.get(tur, ())
    if kart_turleri:
        kartlar = _liste(session, KrediKartiOdeme, KrediKartiOdeme.kaynak_fatura_id == fid,
                         KrediKartiOdeme.kaynak_fatura_turu.in_(kart_turleri), kilit=True)
        for kk in kartlar:
            if int(kk.cari_id or 0) == eski_id and kk.belge_no:
                dogrudan.add(kk.belge_no)

    odeme_belgeleri = sorted((set(paylar) | dogrudan) - {no})
    tum_belgeler = {no} | set(odeme_belgeleri) | iade_odeme_nolari
    finans_once = _finans_ozeti(session, tum_belgeler)

    degisen: dict[str, list] = iade_degisen
    once: list[dict] = iade_once

    def kaydet_once(obj):
        once.append({"tablo": obj.__tablename__, **_satir(obj)})

    for h in sh:
        kaydet_once(h)
        _cari_ata(h, yeni)
        degisen["cari_satis_hareketleri"].append(int(h.id))

    # İadenin kendi cari satırı belgeyi temsil eder.
    for ci in eski_ci_aday:
        if ci.belge_no == no:
            kaydet_once(ci)
            _cari_ata(ci, yeni)
            degisen["cari_islemleri"].append(int(ci.id))

    tam_tasinan: set[str] = set()
    bolunen: dict[str, dict] = {}

    for b in odeme_belgeleri:
        cis = _liste(session, CariIslem, CariIslem.cari_id == eski_id,
                     CariIslem.belge_no == b, kilit=True)
        kaynak_sh = _liste(session, SatisHareketi, SatisHareketi.cari_id == eski_id,
                           SatisHareketi.belge_no == b, kilit=True)
        if _diger_belge_mi(session, b) or any(_d(h.satis_tutari) != 0 for h in kaynak_sh):
            raise ValueError(
                f"{no} belgesi {b} belgesiyle mahsup edilmiş. "
                "Önce bu mahsubu kaldırın; cari değişikliği kaydedilmedi."
            )
        diger_kap = [
            k for k in _liste(session, CariKapatma, CariKapatma.cari_id == eski_id,
                              CariKapatma.kaynak_belge_no == b, CariKapatma.iptal.is_(False), kilit=True)
            if int(k.hedef_hareket_id) not in sh_ids
        ]
        makbuzlar = _liste(session, KasaMakbuzu, KasaMakbuzu.belge_no == b,
                           KasaMakbuzu.cari_id == eski_id, kilit=True)
        pay = _d(paylar.get(b, ZERO))
        toplam = sum((abs(_ci_tutar(c)) for c in cis), ZERO)

        if not cis:
            if pay > 0:
                raise ValueError(
                    f"{no}: {b} kapamasının kaynak cari hareketi bulunamadı. "
                    "Cari değişikliği kaydedilmedi."
                )
            # Yalnız kart/POS bağlantısı olabilir; aşağıda ayrıca taşınır.
            tam_tasinan.add(b)
        else:
            if pay > toplam + KURUS:
                raise ValueError(f"{b}: kapama payı kaynak ödeme tutarını aşıyor. Cari değişikliği kaydedilmedi.")
            dogrudan_tam = b in dogrudan and not diger_kap and (
                b.startswith(f"FZO-{no}") or pay <= 0 or abs(toplam - pay) <= KURUS
            )
            tam = not diger_kap and (abs(toplam - pay) <= KURUS or dogrudan_tam)
            hedef_ci = _liste(session, CariIslem, CariIslem.cari_id == yeni_id,
                              CariIslem.belge_no == b, kilit=True)
            if hedef_ci:
                dagilim_var = _liste(session, FaturaCariOdemePayi, FaturaCariOdemePayi.belge_no == b)
                if not dagilim_var:
                    raise ValueError(
                        f"{b} ödemesi yeni caride de bulunuyor. Mükerrer etkiyi önlemek için "
                        "cari değişikliği kaydedilmedi."
                    )

            for c in cis:
                kaydet_once(c)
            if tam:
                for c in cis:
                    if hedef_ci and len(hedef_ci) == 1 and (
                        (_d(hedef_ci[0].borc) > 0) == (_d(c.borc) > 0)
                    ):
                        # Kimlik kaydı silinecek satıra bağlıysa korunan satıra yönelt.
                        for kim in _liste(session, FinansEvrakKimligi,
                                          FinansEvrakKimligi.cari_islem_id == int(c.id)):
                            kim.cari_islem_id = None
                            session.flush()
                            kim.cari_islem_id = int(hedef_ci[0].id)
                            session.flush()
                        _birlestir(session, hedef_ci[0], c)
                        degisen["cari_islemleri"].append(int(hedef_ci[0].id))
                    else:
                        _cari_ata(c, yeni)
                        degisen["cari_islemleri"].append(int(c.id))
                tam_tasinan.add(b)
            else:
                if pay <= 0:
                    raise ValueError(f"{b}: faturaya ait ödeme payı belirlenemedi. Cari değişikliği kaydedilmedi.")
                kalan_pay = pay
                yeni_paylar = []
                for c in cis:
                    if kalan_pay <= 0:
                        break
                    ct = abs(_ci_tutar(c))
                    if ct <= 0:
                        continue
                    al = min(ct, kalan_pay)
                    if al == ct:
                        # Bu dağılım satırının tamamı taşınıyor.
                        parca = c
                        _cari_ata(parca, yeni)
                    else:
                        parca = _bol(session, c, al, yeni)
                    session.flush()
                    if hedef_ci:
                        hci = hedef_ci[0]
                        for kim in _liste(session, FinansEvrakKimligi,
                                          FinansEvrakKimligi.cari_islem_id == int(parca.id)):
                            kim.cari_islem_id = None
                            session.flush()
                            kim.cari_islem_id = int(hci.id)
                            session.flush()
                        _birlestir(session, hci, parca)
                        parca = hci
                    else:
                        hedef_ci = [parca]
                    yeni_paylar.append(int(parca.id))
                    degisen["cari_islemleri"].append(int(parca.id))
                    kalan_pay -= al
                if kalan_pay > 0:
                    raise ValueError(f"{b}: ödeme payı dağıtılamadı. Cari değişikliği kaydedilmedi.")
                bolunen[b] = {"pay": str(pay), "kaynak_toplam": str(toplam), "yeni_cari_islem": yeni_paylar}

        if b in tam_tasinan:
            for mk in makbuzlar:
                kaydet_once(mk)
                mk.cari_id = yeni_id
                degisen["kasa_makbuzlari"].append(int(mk.id))
            for h in kaynak_sh:
                kaydet_once(h)
                _cari_ata(h, yeni)
                degisen["cari_satis_hareketleri"].append(int(h.id))

        for k in kap_grup.get(b, []):
            kaydet_once(k)
            k.cari_id = yeni_id
            if b in bolunen and k.kaynak_hareket_id:
                # Eski caride kalan avans satırına yeni cariden bağ kurulmaz.
                k.kaynak_hareket_id = None
            degisen["cari_kapatmalar"].append(int(k.id))

    session.flush()

    # Askıdaki satış tahsisleri: serbest kalan avansın ilgili payını taşı.
    yeni_aski = []
    for a in askida:
        b = a["kaynak_belge_no"]
        a2 = dict(a)
        a2["cari_id"] = yeni_id
        if b in bolunen:
            kalan = _d(a["tutar"])
            avanslar = _liste(session, SatisHareketi, SatisHareketi.cari_id == eski_id,
                              SatisHareketi.belge_no == b, SatisHareketi.satis_tutari == 0, kilit=True)
            for av in avanslar:
                mevcut = max(ZERO, -_d(av.kalan_acik_tutar))
                al = min(mevcut, kalan)
                if al > 0:
                    av.kalan_acik_tutar = _d(av.kalan_acik_tutar) + al
                    session.add(SatisHareketi(
                        cari_id=yeni_id, satis_tarihi=av.satis_tarihi, belge_no=b,
                        satis_tutari=ZERO, kalan_acik_tutar=-al,
                        para_birimi=av.para_birimi, kur=av.kur, borc_esasi=av.borc_esasi,
                    ))
                    kalan -= al
                if kalan <= 0:
                    break
            if kalan > 0:
                raise ValueError(
                    f"{b}: onay kaldırıldıktan sonra serbest kalan tahsilat başka belgede kullanılmış. "
                    "Cari değişikliği kaydedilmedi."
                )
        elif b in tam_tasinan:
            avanslar = _liste(session, SatisHareketi, SatisHareketi.cari_id == yeni_id,
                              SatisHareketi.belge_no == b, SatisHareketi.satis_tutari == 0)
            mevcut = sum((max(ZERO, -_d(av.kalan_acik_tutar)) for av in avanslar), ZERO)
            if mevcut + KURUS < _d(a["tutar"]):
                raise ValueError(
                    f"{b}: onay kaldırıldıktan sonra serbest kalan tahsilat başka belgede kullanılmış. "
                    "Cari değişikliği kaydedilmedi."
                )
        yeni_aski.append(a2)

    # Yardımcı bağlantılar
    tam_belgeler = {no} | tam_tasinan | iade_odeme_nolari
    for tablo, kolon in (
        ("pos_valor_kayitlari", "belge_no"),
        ("kredi_karti_odemeleri", "belge_no"),
        ("hizmet_hareketleri", "belge_no"),
        ("cari_haftalik_odeme_taksitleri", "belge_no"),
    ):
        mdl = _m(tablo)
        kapsam = tam_belgeler if tablo != "hizmet_hareketleri" else {no}
        for r in _liste(session, mdl, mdl.cari_id == eski_id,
                        getattr(mdl, kolon).in_(sorted(kapsam)), kilit=True) if mdl is not None else []:
            kaydet_once(r)
            _cari_ata(r, yeni)
            degisen[tablo].append(int(r.id))

    for kk in kartlar:
        if int(kk.cari_id or 0) == eski_id:
            if kk.belge_no in bolunen:
                continue
            kaydet_once(kk)
            kk.cari_id = yeni_id
            degisen["kredi_karti_odemeleri"].append(int(kk.id))

    cek = _m("cek_senet_evraklari")
    if cek is not None:
        for r in _liste(session, cek, cek.cari_id == eski_id,
                        or_(cek.referans_belge_no.in_(sorted(tam_belgeler)),
                            cek.evrak_no.in_(sorted(tam_tasinan)) if tam_tasinan else False),
                        kilit=True):
            kaydet_once(r)
            _cari_ata(r, yeni)
            degisen["cek_senet_evraklari"].append(int(r.id))

    kf = _m("muhasebe_kur_farki_kayitlari")
    if kf is not None:
        for r in _liste(session, kf, kf.cari_id == eski_id,
                        kf.kaynak_evrak == tur, kf.kaynak_id == fid, kilit=True):
            kaydet_once(r)
            r.cari_id = yeni_id
            degisen["muhasebe_kur_farki_kayitlari"].append(int(r.id))

    fon = _m("fon_hareketleri")
    if fon is not None:
        for r in _liste(session, fon, fon.cari_id == eski_id, fon.belge_no == no,
                        fon.belge_id == fid, kilit=True):
            kaydet_once(r)
            r.cari_id = yeni_id
            degisen["fon_hareketleri"].append(int(r.id))

    # Muhasebe belge durumları ve mevcut fişlerdeki cari alt hesapları.
    durum_model = _m("muhasebe_belge_durumlari")
    fis_model = _m("muhasebe_fisleri")
    fis_satir = _m("muhasebe_fis_satirlari")
    fis_idler = set()
    if durum_model is not None:
        aday = _liste(session, durum_model, durum_model.cari_id == eski_id,
                      durum_model.belge_no.in_(sorted(tam_belgeler)), kilit=True)
        for r in aday:
            if r.belge_no == no:
                muh_tur = {"alis_iade": "alis_iade", "satis_iade": "satis_iade"}.get(tur, tur)
                if int(r.kaynak_id or 0) != fid or r.evrak_turu not in (tur, muh_tur, tur + "_faturasi"):
                    continue
            kaydet_once(r)
            r.cari_id = yeni_id
            r.cari_adi = yeni.unvan
            r.row_version = int(r.row_version or 1) + 1
            degisen["muhasebe_belge_durumlari"].append(int(r.id))
            if r.fis_id:
                fis_idler.add(int(r.fis_id))
    if fis_model is not None:
        for fis in _liste(session, fis_model, fis_model.kaynak_turu == tur,
                          fis_model.kaynak_id == fid, kilit=True):
            fis_idler.add(int(fis.id))
        if fis_idler and fis_satir is not None:
            eski_kodlar = {
                str(getattr(eski, a) or "").strip()
                for a in ("muhasebe_borclu_kodu", "muhasebe_alacakli_kodu")
            } - {""} if eski is not None else set()
            for fis in _liste(session, fis_model, fis_model.id.in_(sorted(fis_idler)), kilit=True):
                if (fis.durum or "") in IPTAL | {"İptal"}:
                    continue
                for s in _liste(session, fis_satir, fis_satir.fis_id == int(fis.id), kilit=True):
                    kod = (s.hesap_kodu or "").strip()
                    if kod in eski_kodlar:
                        alan_kod = next(
                            a for a in ("muhasebe_borclu_kodu", "muhasebe_alacakli_kodu")
                            if str(getattr(eski, a) or "").strip() == kod
                        )
                        yeni_kod = str(getattr(yeni, alan_kod) or "").strip()
                        plan = _m("muhasebe_hesap_plani")
                        hesap = None
                        if yeni_kod and plan is not None:
                            hesap = session.scalar(select(plan).where(
                                plan.hesap_kodu == yeni_kod, plan.firma_id == s.firma_id))
                        if hesap is None:
                            raise ValueError(
                                f"{no}: yeni carinin muhasebe alt hesabı bulunamadı. "
                                "Cari değişikliği kaydedilmedi."
                            )
                        kaydet_once(s)
                        s.hesap_id = int(hesap.id)
                        s.hesap_kodu = hesap.hesap_kodu
                        s.hesap_adi = hesap.hesap_adi
                        degisen["muhasebe_fis_satirlari"].append(int(s.id))
                    elif eski is not None:
                        # Genel alıcı/satıcı hesabı; cari türü değişiyorsa karşılık hesabı da değişir.
                        try:
                            from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService
                            eh = MuhasebeEntegrasyonService.cari_hesabi(eski, session=session)
                            yh = MuhasebeEntegrasyonService.cari_hesabi(yeni, session=session)
                        except ValueError:
                            eh = yh = None
                        if eh and yh:
                            eid = eh.get("hesap_id") or eh.get("id")
                            yid = yh.get("hesap_id") or yh.get("id")
                            if eid and yid and int(s.hesap_id) == int(eid) and int(eid) != int(yid):
                                plan = _m("muhasebe_hesap_plani")
                                hesap = session.get(plan, int(yid)) if plan is not None else None
                                if hesap is None:
                                    raise ValueError("Yeni carinin muhasebe hesabı bulunamadı.")
                                kaydet_once(s)
                                s.hesap_id = int(hesap.id)
                                s.hesap_kodu = hesap.hesap_kodu
                                s.hesap_adi = hesap.hesap_adi
                                degisen["muhasebe_fis_satirlari"].append(int(s.id))
                    if eski is not None and s.aciklama and eski.unvan and eski.unvan in s.aciklama:
                        s.aciklama = s.aciklama.replace(eski.unvan, yeni.unvan)[:400]

    # Alış lotundaki tedarikçi gösterimi; miktar ve maliyet değişmez.
    if tur == "alis_faturasi" and eski is not None:
        lot = _m("stok_lotlari")
        satir_idler = [int(s.id) for s in (getattr(fatura, "satirlar", None) or []) if s.id]
        if lot is not None and satir_idler:
            for r in _liste(session, lot, lot.maliyet_fatura_satiri_id.in_(satir_idler)):
                if (r.tedarikci or "") == (eski.unvan or ""):
                    r.tedarikci = yeni.unvan
                    degisen["stok_lotlari"].append(int(r.id))

    _cari_ata(fatura, yeni)
    if surum_artir and hasattr(fatura, "row_version"):
        fatura.row_version = int(db.get("row_version") or 1) + 1
    session.info.setdefault("_fatura_cari_tasinan", set()).add((tur, fid))
    session.flush()

    # USD rapor karşılıkları özgün kuru koruyarak yeni cariyi gösterir.
    if _var(session, CariUsdKarsilik):
        for u in _liste(session, CariUsdKarsilik, CariUsdKarsilik.cari_id == eski_id,
                        CariUsdKarsilik.belge_no.in_(sorted(tum_belgeler))):
            kaynak_model = SatisHareketi if u.kaynak == "SATIS_HAREKETI" else CariIslem
            kaynak = session.get(kaynak_model, int(u.kaynak_id))
            if kaynak is not None and int(kaynak.cari_id) == yeni_id:
                u.cari_id = yeni_id

    if yeni_aski:
        denetim_yaz(session, islem="ASKI_TASI", tur=tur, fatura_id=fid, belge_no=no,
                    eski=eski_id, yeni=yeni_id, detay={"tahsisler": yeni_aski})

    session.flush()
    dogrula(session, tur, fatura, eski_id=eski_id, yeni_id=yeni_id,
            tasinan=degisen, odeme_belgeleri=odeme_belgeleri, bolunen=bolunen)
    finans_sonra = _finans_ozeti(session, tum_belgeler)
    if finans_once != finans_sonra:
        raise ValueError("Cari değişikliği sırasında para hareketleri değişti. İşlem geri alındı.")

    # Taşınan belge tutarları ve açık kalanlar korunmalı.
    for kayit in once:
        if kayit["tablo"] == "cari_satis_hareketleri":
            h = session.get(SatisHareketi, int(kayit["id"]))
            if h is None or _d(h.satis_tutari) != _d(kayit["satis_tutari"]) or (
                _d(h.kalan_acik_tutar) != _d(kayit["kalan_acik_tutar"])
            ) or Decimal(str(h.kur or 1)) != Decimal(str(kayit["kur"] or 1)):
                raise ValueError("Cari değişikliğinde belge tutarı, kuru veya açık kalanı değişti. İşlem geri alındı.")

    detay = {
        "baglantilar": dict(degisen),
        "bolunen_odemeler": bolunen,
        "finans": finans_sonra,
        "once": once,
    }
    log = denetim_yaz(session, islem="TASIMA", tur=tur, fatura_id=fid, belge_no=no,
                      eski=eski_id, yeni=yeni_id, detay=detay, istek=istek)
    session.info["_fatura_cari_yenile"] = True
    return {"degisti": True, "denetim_id": int(log.id), "baglantilar": dict(degisen)}


def dogrula(session, tur, fatura, *, eski_id, yeni_id, tasinan, odeme_belgeleri=(), bolunen=None):
    from database.models.cari import CariIslem, CariKapatma, SatisHareketi

    _, alan = _turler()[tur]
    no = getattr(fatura, alan)
    hatalar = []
    if int(fatura.cari_id or 0) != int(yeni_id):
        hatalar.append("fatura carisi")
    if _liste(session, SatisHareketi, SatisHareketi.belge_no == no, SatisHareketi.cari_id == eski_id):
        hatalar.append("eski caride fatura hareketi")
    if _liste(session, CariIslem, CariIslem.belge_no == no, CariIslem.cari_id == eski_id):
        hatalar.append("eski caride belge işlemi")
    for tablo, mdl in (
        ("cari_satis_hareketleri", SatisHareketi),
        ("cari_kapatmalar", CariKapatma),
    ):
        for rid in set(tasinan.get(tablo, [])):
            r = session.get(mdl, int(rid))
            if r is None or int(r.cari_id) != int(yeni_id):
                hatalar.append(f"{tablo} #{rid}")
    for rid in set(tasinan.get("cari_islemleri", [])):
        r = session.get(CariIslem, int(rid))
        if r is not None and int(r.cari_id) != int(yeni_id):
            hatalar.append(f"cari_islemleri #{rid}")
    for b in odeme_belgeleri:
        kalan_eski = _liste(session, CariIslem, CariIslem.belge_no == b, CariIslem.cari_id == eski_id)
        if b not in (bolunen or {}) and kalan_eski:
            hatalar.append(f"eski caride ödeme {b}")
        if b in (bolunen or {}):
            tum = _liste(session, CariIslem, CariIslem.belge_no == b)
            # Aynı kaynak ödemenin dağılımları, kaynak finans hareketini aşamaz.
            from database.models.finans import FinansHareketi
            fin = _liste(session, FinansHareketi, FinansHareketi.belge_no == b)
            if fin and len({f.para_birimi for f in fin}) == 1 and (fin[0].para_birimi or "TRY") == "TRY":
                toplam_fin = sum((abs(_d(f.tutar)) for f in fin), ZERO)
                toplam_ci = sum((abs(_ci_tutar(c)) for c in tum), ZERO)
                if toplam_ci > toplam_fin + KURUS:
                    hatalar.append(f"{b} dağılımı kaynak para hareketini aşıyor")
    if hatalar:
        raise ValueError(
            f"{no}: cari taşıma doğrulanamadı ({', '.join(hatalar)}). İşlem geri alındı."
        )


def _esit(a, b) -> bool:
    if a is None or a == "":
        a = None
    if b is None or b == "":
        b = None
    if a is None or b is None:
        return a is b
    if isinstance(a, (Decimal, int, float)) or isinstance(b, (Decimal, int, float)):
        try:
            return Decimal(str(a)) == Decimal(str(b))
        except Exception:
            return str(a) == str(b)
    if isinstance(a, datetime):
        a = a.date()
    if isinstance(b, datetime):
        b = b.date()
    return str(a).strip() == str(b).strip()


def yalniz_cari_degisti(fatura, veriler: dict, satir_verileri, tahsilat_verileri=None) -> bool:
    """Gönderilen formda cari dışında değişiklik yoksa mevcut kayıtları koruyarak taşı."""
    baslik = (
        "fatura_tarihi", "iade_tarihi", "vade_tarihi", "depo", "siparis_id", "irsaliye_id",
        "odeme_tutari", "odeme_sekli", "odeme_hesabi", "aciklama", "dokuman_yolu",
        "para_birimi", "kur", "tedarikci_fatura_no", "kaynak_fatura_id",
        "iade_odeme_tutari", "iade_odeme_sekli", "iade_odeme_hesabi", "iade_nedeni",
        "fatura_turu", "borc_esasi", "mahsup_modu", "gelis_tarihi",
    )
    for a in baslik:
        if a not in veriler or not hasattr(fatura, a):
            continue
        mevcut = getattr(fatura, a)
        gelen = veriler.get(a)
        if a == "kur" and (getattr(fatura, "para_birimi", "TRY") or "TRY") == "TRY":
            continue
        if a in ("odeme_tutari", "iade_odeme_tutari"):
            if _d(mevcut) != _d(gelen):
                return False
            continue
        if not _esit(mevcut, gelen):
            return False
    for a in ("fatura_no", "iade_no"):
        if veriler.get(a) and hasattr(fatura, a) and str(veriler[a]).strip() != str(getattr(fatura, a) or "").strip():
            return False
    if veriler.get("sube_id") and hasattr(fatura, "sube_id"):
        if not _esit(fatura.sube_id, veriler.get("sube_id")):
            return False

    mevcut_satir = list(getattr(fatura, "satirlar", None) or [])
    gelen_satir = list(satir_verileri or [])
    if len(mevcut_satir) != len(gelen_satir):
        return False
    for s, v in zip(mevcut_satir, gelen_satir):
        if not isinstance(v, dict):
            return False
        for a in (
            "urun_kodu", "hizmet_kodu", "hizmet_id", "miktar", "birim", "birim_fiyat",
            "iskonto_orani", "iskonto_orani_2", "iskonto_orani_3", "kdv_orani",
            "kdv_dahil", "siparis_satiri_id", "irsaliye_satiri_id", "kaynak_fatura_satiri_id",
            "lot_no", "aciklama",
        ):
            if a not in v or not hasattr(s, a):
                continue
            mevcut, gelen = getattr(s, a), v.get(a)
            if a.startswith("iskonto_orani") or a == "kdv_orani":
                if Decimal(str(mevcut or 0)) != Decimal(str(gelen or 0)):
                    return False
                continue
            if a == "birim_fiyat" and (getattr(fatura, "para_birimi", "TRY") or "TRY") != "TRY":
                continue
            if not _esit(mevcut, gelen):
                return False

    if tahsilat_verileri is not None and hasattr(fatura, "tahsilatlar"):
        mevcut_t = list(fatura.tahsilatlar or [])
        gelen_t = list(tahsilat_verileri or [])
        if gelen_t or mevcut_t:
            if len(mevcut_t) != len(gelen_t):
                return False
            for s, v in zip(mevcut_t, gelen_t):
                for a in ("tutar", "odeme_sekli", "hesap", "tahsilat_tarihi"):
                    if a in v and not _esit(getattr(s, a), v.get(a)):
                        return False
    return True


def kayit_oncesi(session, tur: str, fatura, veriler: dict, satir_verileri,
                 tahsilat_verileri=None) -> bool:
    """Düzenleme başlamadan cari değişikliğini uygular.

    True: yalnız cari değişti ve taşıma tamamlandı; çağıran mevcut yeniden yazma
    akışını çalıştırmadan dönmelidir.
    False: değişiklik yok veya başka alanlar da değişti; taşıma yapıldıysa sonraki
    düzenleme yeni cari üzerinde devam eder.
    """
    if fatura is None or not veriler.get("cari_id"):
        return False
    model, _ = _turler()[tur]
    db_cari = session.execute(
        select(model.__table__.c.cari_id).where(model.__table__.c.id == int(fatura.id))
    ).scalar()
    yeni = int(veriler["cari_id"])
    if db_cari is None:
        return False
    beklenen_cari = veriler.get("beklenen_cari_id")
    if beklenen_cari not in (None, "") and int(beklenen_cari) != int(db_cari):
        raise ValueError(
            "Faturanın carisi başka bir kullanıcı tarafından değiştirilmiş. Faturayı tekrar açın."
        )
    if int(db_cari) == yeni:
        return False

    # Onay kısıtları mevcut servislerle aynı kalır.
    if (fatura.durum or "") in IPTAL:
        raise ValueError("İptal edilmiş fatura düzenlenemez.")
    if tur in ("alis_faturasi", "satis_faturasi") and getattr(fatura, "onaylandi", False):
        raise ValueError("Onaylı fatura değiştirilemez. Değişiklik için önce onayı kaldırın.")
    if tur == "alis_iade" and (fatura.durum or "") != "TASLAK":
        # Mevcut servis onaylı iade kontrolünü uygular.
        return False

    _kilit(session, model, int(fatura.id))
    session.refresh(fatura)
    if int(fatura.cari_id or 0) != int(db_cari):
        raise ValueError("Bu fatura başka bir kullanıcı tarafından değiştirilmiş. Listeyi yenileyip tekrar açın.")

    if tur == "alis_faturasi":
        from database.alis_faturasi_service import AlisFaturasiService
        ted = (veriler.get("tedarikci_fatura_no") if "tedarikci_fatura_no" in veriler
               else getattr(fatura, "tedarikci_fatura_no", None))
        AlisFaturasiService._mukerrer_engelle(
            session, yeni, (ted or "").strip() or None, int(fatura.id),
            getattr(fatura, "kaynak_kimlik", None),
        )

    sadece = yalniz_cari_degisti(fatura, veriler, satir_verileri, tahsilat_verileri)
    tasi(session, tur, fatura, yeni, eski_cari_id=int(db_cari), veriler=veriler,
         surum_artir=sadece)
    return sadece


def satis_yeniden_onay_geri_bagla(session, fatura) -> None:
    """Cari değişikliğinden sonra satış yeniden onaylanınca taşınan tahsisleri bağlar."""
    from database.models.cari import CariKapatma, SatisHareketi
    from database.acik_kalem_service import AcikKalemService

    son, askida = _askidaki_tahsisler(session, "satis_faturasi", fatura, onay_sirasinda=True)
    if son is None:
        return
    if son.islem == "ASKI_TASI":
        session.flush()
        h = session.scalar(select(SatisHareketi).where(
            SatisHareketi.belge_no == fatura.fatura_no,
            SatisHareketi.cari_id == int(fatura.cari_id)))
        if h is None:
            raise ValueError("Yeniden onaylanan satışın cari hareketi bulunamadı.")
        for a in askida:
            b = a["kaynak_belge_no"]
            tutar = _d(a["tutar"])
            # Onay sırasında aynı avans zaten bu faturaya uygulanmış olabilir.
            mevcut = sum((
                _d(k.tutar) for k in _liste(
                    session, CariKapatma, CariKapatma.hedef_hareket_id == int(h.id),
                    CariKapatma.kaynak_belge_no == b, CariKapatma.iptal.is_(False))
            ), ZERO)
            kalan = tutar - mevcut
            if kalan <= 0:
                continue
            avanslar = _liste(session, SatisHareketi,
                              SatisHareketi.cari_id == int(fatura.cari_id),
                              SatisHareketi.belge_no == b, SatisHareketi.satis_tutari == 0,
                              kilit=True)
            for av in avanslar:
                al = min(kalan, max(ZERO, -_d(av.kalan_acik_tutar)),
                         abs(_d(h.kalan_acik_tutar)))
                if al <= 0:
                    continue
                AcikKalemService._dus(session, h, al, kesin=True)
                AcikKalemService._ekle(session, av, al)
                uid, ad = _kullanici()
                session.add(CariKapatma(
                    islem_kimligi=str(uuid.uuid4()), cari_id=int(fatura.cari_id),
                    kaynak_belge_no=b, kaynak_tur=a["kaynak_tur"],
                    kaynak_hareket_id=int(av.id), hedef_hareket_id=int(h.id),
                    hedef_belge_no=fatura.fatura_no, tutar=al,
                    para_birimi=a.get("para_birimi") or "TRY",
                    tarih=date.fromisoformat(a["tarih"]), yontem="BAGLI",
                    kullanici_id=uid, kullanici_adi=ad, iptal=False,
                ))
                session.flush()
                kalan -= al
            if kalan > 0:
                raise ValueError(
                    f"{b}: taşınan tahsilat yeniden onaylanan faturaya bağlanamadı. Onay geri alındı."
                )
    denetim_yaz(session, islem="ASKI_BITTI", tur="satis_faturasi", fatura_id=fatura.id,
                belge_no=fatura.fatura_no, eski=int(fatura.cari_id), yeni=int(fatura.cari_id),
                detay={})


# --- Kalıcı kayıt kontrolü ve commit sonrası önbellek ---
import sys
import weakref

_denetim_tablosu = weakref.WeakKeyDictionary()


def _denetim_var(session) -> bool:
    bind = session.get_bind()
    motor = getattr(bind, "engine", bind)
    import time

    simdi = time.monotonic()
    try:
        onceki = _denetim_tablosu.get(motor)
        if onceki is not None:
            var, zaman = onceki
            if var or simdi - zaman < 5:
                return var
    except TypeError:
        pass
    var = sa_inspect(session.connection()).has_table(FaturaCariDegisikligi.__tablename__)
    try:
        _denetim_tablosu[motor] = (var, simdi)
    except TypeError:
        pass
    return var


def fatura_tutarliligini_dogrula(session, tur: str, fatura_id: int) -> None:
    """Taşınmış faturanın güncel cari ve kapama bağlantılarını doğrular."""
    from database.models.cari import CariIslem, CariKapatma, SatisHareketi

    if not _denetim_var(session):
        return
    model, alan = _turler()[tur]
    f = session.get(model, int(fatura_id))
    if f is None or (getattr(f, "durum", None) or "") in IPTAL:
        return
    gecmis = list(session.scalars(select(FaturaCariDegisikligi).where(
        FaturaCariDegisikligi.fatura_turu == tur,
        FaturaCariDegisikligi.fatura_id == int(fatura_id),
        FaturaCariDegisikligi.islem.in_(["TASIMA", "ONARIM"]),
    )).all())
    if not gecmis:
        return
    no = getattr(f, alan)
    cid = int(f.cari_id or 0)
    eskiler = {int(g.eski_cari_id) for g in gecmis if g.eski_cari_id is not None} - {cid}

    # Aynı numaralı başka belge türü eski caride bulunuyorsa ona dokunma.
    for eski in list(eskiler):
        for dt, (dm, da) in _turler().items():
            if dt != tur and _var(session, dm):
                if session.scalar(select(dm.id).where(getattr(dm, da) == no, dm.cari_id == eski).limit(1)):
                    eskiler.discard(eski)
                    break

    hatalar = []
    if eskiler:
        if session.scalar(select(SatisHareketi.id).where(
                SatisHareketi.belge_no == no, SatisHareketi.cari_id.in_(sorted(eskiler))).limit(1)):
            hatalar.append("eski caride fatura hareketi")
        if session.scalar(select(CariIslem.id).where(
                CariIslem.belge_no.in_([no, f"FZO-{no}"]),
                CariIslem.cari_id.in_(sorted(eskiler))).limit(1)):
            hatalar.append("eski caride belge veya ödeme")

    kendi = list(session.scalars(select(SatisHareketi.id).where(
        SatisHareketi.belge_no == no, SatisHareketi.cari_id == cid)).all())
    if kendi:
        for k in session.scalars(select(CariKapatma).where(
                CariKapatma.hedef_hareket_id.in_(kendi), CariKapatma.iptal.is_(False))).all():
            if int(k.cari_id) != cid:
                hatalar.append(f"farklı cariye ait kapama #{k.id}")
    if hatalar:
        raise ValueError(
            f"{no}: fatura ile bağlı cari kayıtları uyuşmuyor ({', '.join(hatalar)}). "
            "Faturayı yenileyip tekrar deneyin. İşlem kaydedilmedi."
        )


@event.listens_for(Session, "before_flush")
def _cari_degisimlerini_izle(session, _ctx, _instances):
    from database.models.cari import CariIslem, CariKapatma, SatisHareketi

    # Yalnız yüklenmiş fatura modelleri izlenir; flush sırasında yeni model
    # içe aktarmak eksik ilişki eşlemesine yol açabilir.
    import sys

    siniflar = {}
    for modul, ad, tur in (
        ("alis_faturasi", "AlisFaturasi", "alis_faturasi"),
        ("satis_faturasi", "SatisFaturasi", "satis_faturasi"),
        ("hizmet_faturasi", "HizmetFaturasi", "hizmet_faturasi"),
        ("alis_iade_faturasi", "AlisIadeFaturasi", "alis_iade"),
        ("satis_iade_faturasi", "SatisIadeFaturasi", "satis_iade"),
    ):
        model = getattr(sys.modules.get(f"database.models.{modul}"), ad, None)
        if model is not None:
            siniflar[model] = tur
    for obj in list(session.dirty):
        tur = siniflar.get(type(obj))
        if tur is None:
            continue
        h = sa_inspect(obj).attrs.cari_id.history
        if h.has_changes() and h.deleted:
            eski = h.deleted[0]
            if eski is not None and obj.cari_id is not None and int(eski) != int(obj.cari_id):
                session.info.setdefault("_fc_dogrudan", []).append((tur, int(obj.id), int(eski)))
    for obj in list(session.new) + list(session.dirty):
        if isinstance(obj, (SatisHareketi, CariIslem, CariKapatma)):
            if obj in session.dirty and not session.is_modified(obj, include_collections=False):
                continue
            session.info.setdefault("_fc_bagli", []).append(obj)


@event.listens_for(Session, "before_commit")
def _cari_commit_kontrol(session):
    if session.in_nested_transaction():
        return
    # Commit olayları flush'tan önce çalışır; bekleyen değişiklikleri önce izlemeye al.
    if session.new or session.dirty or session.deleted:
        session.flush()
    if not any(session.info.get(k) for k in ("_fc_dogrudan", "_fc_bagli", "_fatura_cari_tasinan")):
        return
    from database.models.cari import CariIslem, CariKapatma, SatisHareketi

    with session.no_autoflush:
        for tur, fid, eski in session.info.get("_fc_dogrudan", []):
            model, alan = _turler()[tur]
            f = session.get(model, fid)
            if f is None or int(f.cari_id or 0) == int(eski):
                continue
            no = getattr(f, alan)
            # Eski caride aynı numaralı başka belge varsa belirsiz kaydı silmeden durdur.
            kalan = session.scalar(select(SatisHareketi.id).where(
                SatisHareketi.belge_no == no, SatisHareketi.cari_id == eski).limit(1))
            odeme = session.scalar(select(CariIslem.id).where(
                CariIslem.belge_no.in_([no, f"FZO-{no}"]), CariIslem.cari_id == eski).limit(1))
            if kalan or odeme:
                raise ValueError(
                    f"{no}: cari değişikliğinden sonra eski caride bağlı kayıt kaldı. "
                    "İşlem kaydedilmedi."
                )

        kontrol = set(session.info.get("_fatura_cari_tasinan", set()))
        bagli = session.info.get("_fc_bagli", [])
        if bagli and _denetim_var(session):
            nolar = set()
            for obj in bagli:
                st = sa_inspect(obj)
                if st.deleted or st.detached or st.transient:
                    continue
                if isinstance(obj, CariKapatma):
                    if not obj.iptal and obj.hedef_hareket_id:
                        hedef = session.get(SatisHareketi, int(obj.hedef_hareket_id))
                        if hedef is not None:
                            nolar.add(hedef.belge_no)
                else:
                    b = obj.belge_no or ""
                    nolar.add(b)
                    if b.startswith("FZO-"):
                        nolar.add(b[4:])
            nolar.discard(None)
            nolar.discard("")
            if nolar:
                liste = sorted(nolar)
                for i in range(0, len(liste), 500):
                    for tur, fid in session.execute(select(
                        FaturaCariDegisikligi.fatura_turu, FaturaCariDegisikligi.fatura_id
                    ).where(
                        FaturaCariDegisikligi.islem.in_(["TASIMA", "ONARIM"]),
                        FaturaCariDegisikligi.belge_no.in_(liste[i:i + 500]),
                    ).distinct()):
                        kontrol.add((tur, int(fid)))
        for tur, fid in kontrol:
            if tur in _turler():
                fatura_tutarliligini_dogrula(session, tur, fid)


def _izleri_temizle(session):
    for k in ("_fc_dogrudan", "_fc_bagli", "_fatura_cari_tasinan"):
        session.info.pop(k, None)


@event.listens_for(Session, "after_commit")
def _cari_commit_sonrasi(session):
    if session.in_nested_transaction():
        return
    _izleri_temizle(session)
    if session.info.pop("_fatura_cari_yenile", False):
        try:
            go = sys.modules.get("database.giris_ozet_service")
            if go is not None:
                with go._sayac_kilit:
                    go._degisim_sayaci += 1
                go.onbellegi_temizle()
        except Exception:
            # Mali işlem tamamlandı; yalnız görünüm önbelleği yeniden denenebilir.
            logger.exception("Cari değişikliği kaydedildi; önbellek yenilenemedi.")


@event.listens_for(Session, "after_rollback")
def _cari_rollback(session):
    _izleri_temizle(session)
    session.info.pop("_fatura_cari_yenile", None)


def makbuz_degisiklik_kontrol(session, makbuz, cari_id: int) -> None:
    """Eski açık makbuz formu, taşınmış makbuzu önceki cariye döndüremez."""
    if not _denetim_var(session):
        return
    from database.models.cari import CariIslem

    paylar = _liste(session, FaturaCariOdemePayi, FaturaCariOdemePayi.belge_no == makbuz.belge_no)
    if paylar:
        aktif = list(session.scalars(select(CariIslem).where(CariIslem.belge_no == makbuz.belge_no)).all())
        if len({int(c.cari_id) for c in aktif}) > 1:
            raise ValueError(
                f"{makbuz.belge_no} makbuzu birden fazla cariye dağıtılmış. "
                "Dağılımı bozmamak için makbuz yeniden yazılmadı."
            )
    mevcut = int(makbuz.cari_id or 0)
    if mevcut == int(cari_id):
        return
    gecmis = session.scalars(select(FaturaCariDegisikligi).where(
        FaturaCariDegisikligi.islem.in_(["TASIMA", "ONARIM"]),
        FaturaCariDegisikligi.eski_cari_id == int(cari_id),
    )).all()
    for g in gecmis:
        detay = json.loads(g.detay_json or "{}")
        if int(makbuz.id) in (detay.get("baglantilar") or {}).get("kasa_makbuzlari", []):
            raise ValueError(
                f"{makbuz.belge_no} makbuzu faturayla birlikte başka cariye taşınmış. "
                "Makbuzu yeniden açın; eski cariye kaydedilmedi."
            )
