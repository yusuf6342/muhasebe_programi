"""Kalıcı işlem anahtarları. Sonuç, belgeyle aynı veritabanı işleminde yazılır."""
from __future__ import annotations

import contextvars
import json
import re
import uuid

from sqlalchemy import (
    Column, Integer, MetaData, String, Table, Text, UniqueConstraint,
    event, insert, select, text, update,
)
from sqlalchemy.orm import Session

from mobil.ortak import Hata, json_metin, ozet_hash, simdi

meta = MetaData()
islemler = Table(
    "mobil_islemler", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kullanici_id", Integer, nullable=False),
    Column("firma_id", Integer, nullable=False),
    Column("tur", String(30), nullable=False),
    Column("anahtar", String(80), nullable=False),
    Column("icerik_hash", String(64), nullable=False),
    Column("durum", String(20), nullable=False),
    Column("sonuc", Text),
    Column("hata", Text),
    Column("cihaz", String(120)),
    Column("onceki_anahtar", String(80)),
    Column("olusturma", String(40), nullable=False),
    Column("guncelleme", String(40), nullable=False),
    UniqueConstraint("kullanici_id", "firma_id", "tur", "anahtar", name="uq_mobil_islem"),
)
meta_tablo = Table(
    "mobil_meta", meta,
    Column("anahtar", String(50), primary_key=True),
    Column("deger", Text, nullable=False),
)
denetim = Table(
    "mobil_denetim", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("zaman", String(40), nullable=False),
    Column("kullanici_id", Integer),
    Column("firma_id", Integer),
    Column("cihaz", String(120)),
    Column("islem", String(160), nullable=False),
    Column("islem_anahtari", String(80)),
    Column("belge", String(120)),
    Column("sonuc", String(40), nullable=False),
)

aktif = contextvars.ContextVar("mobil_islem", default=None)


def gecis(engine) -> None:
    meta.create_all(engine, checkfirst=True)
    from database.modul_sema import ek_tablolari_hazirla

    ek_tablolari_hazirla(engine)
    with engine.begin() as c:
        if c.execute(select(meta_tablo.c.deger).where(meta_tablo.c.anahtar == "nesil")).first() is None:
            c.execute(insert(meta_tablo).values(anahtar="nesil", deger=uuid.uuid4().hex))
            c.execute(insert(meta_tablo).values(anahtar="sema", deger="1"))


def nesil(engine) -> str | None:
    from sqlalchemy import inspect

    if not inspect(engine).has_table("mobil_meta"):
        return None
    with engine.connect() as c:
        return c.execute(select(meta_tablo.c.deger).where(meta_tablo.c.anahtar == "nesil")).scalar()


def nesil_yenile(engine) -> str:
    yeni = uuid.uuid4().hex
    gecis(engine)
    with engine.begin() as c:
        c.execute(update(meta_tablo).where(meta_tablo.c.anahtar == "nesil").values(deger=yeni))
    return yeni


def anahtar_dogrula(a) -> str:
    if not isinstance(a, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", a):
        raise Hata(400, "gecersiz_anahtar", "İşlem anahtarı geçersiz.")
    return a


def _kosul(kullanici, firma, tur, anahtar):
    return (
        (islemler.c.kullanici_id == kullanici)
        & (islemler.c.firma_id == firma)
        & (islemler.c.tur == tur)
        & (islemler.c.anahtar == anahtar)
    )


def bul(engine, kullanici, firma, tur, anahtar):
    with engine.connect() as c:
        r = c.execute(select(islemler).where(_kosul(kullanici, firma, tur, anahtar))).mappings().first()
        return dict(r) if r else None


def gorunum(r) -> dict:
    if r is None:
        return {"durum": "bilinmiyor", "mesaj": "İşlem sonucu henüz bulunamadı. Aynı işlem anahtarıyla tekrar sorgulayın."}
    sonuc = {"durum": r["durum"], "anahtar": r["anahtar"], "tur": r["tur"], "zaman": r["guncelleme"]}
    if r["sonuc"]:
        sonuc["sonuc"] = json.loads(r["sonuc"])
    if r["hata"]:
        sonuc["hata"] = json.loads(r["hata"])
    return sonuc


def _hedef_mi(c, obj) -> bool:
    ad = type(obj).__name__
    if c["tur"] == "tahsilat":
        return ad == "KasaMakbuzu" and getattr(obj, "istek_anahtari", None) == c["servis_anahtari"]
    if ad != "SatisSiparisi":
        return False
    if c["tur"] == "siparis_duzenle":
        return getattr(obj, "id", None) == c.get("belge_id")
    return obj in c.get("yeni", []) or id(obj) in c["yeni_idler"]


@event.listens_for(Session, "before_flush")
def _flush_oncesi(session, _ctx, _instances):
    c = aktif.get()
    if c is None or c.get("tamam") or c.get("birlesik"):
        return
    for obj in list(session.new):
        if c["tur"] == "siparis" and type(obj).__name__ == "SatisSiparisi":
            c["yeni_idler"].add(id(obj))
            c["nesneler"].append(obj)
    for obj in list(session.new) + list(session.dirty):
        if _hedef_mi(c, obj) and not any(x is obj for x in c["nesneler"]):
            c["nesneler"].append(obj)


@event.listens_for(Session, "before_commit")
def _commit_oncesi(session):
    c = aktif.get()
    if c is None or c.get("tamam") or c.get("birlesik") or session.in_nested_transaction():
        return
    if session.get_bind() is not c["engine"]:
        # Aynı bağlantıya bağlı oturumlar da olabilir.
        bind = session.get_bind()
        if getattr(bind, "engine", bind) is not c["engine"]:
            return
    session.flush()
    aday = None
    for obj in list(c["nesneler"]) + list(session.identity_map.values()):
        if _hedef_mi(c, obj):
            # Düzenlemede yalnız belgeyi kilitleyen oturum esas alınır.
            if c["tur"] == "siparis_duzenle" and not session.info.get("mobil_dogrulandi"):
                continue
            aday = obj
            break
    if aday is None:
        return
    session.flush()
    if c["tur"] == "tahsilat":
        from database.models.cari import CariKapatma, SatisHareketi
        from database.models.finans import PosValorKaydi
        from mobil.ortak import D
        from decimal import Decimal

        kapanan = list(session.scalars(select(CariKapatma).where(
            CariKapatma.cari_id == aday.cari_id,
            CariKapatma.kaynak_belge_no == aday.belge_no,
            CariKapatma.iptal.is_(False),
        )).all())
        dagitim = [
            {"hareket_id": k.hedef_hareket_id, "evrak_no": k.hedef_belge_no, "tutar": D(k.tutar)}
            for k in kapanan
        ]
        toplam_kapanan = sum((D(k.tutar) for k in kapanan), Decimal("0"))
        beklenen = c.get("dagitim")
        if beklenen:
            gercek = {}
            for k in kapanan:
                gercek[int(k.hedef_hareket_id)] = gercek.get(int(k.hedef_hareket_id), Decimal("0")) + D(k.tutar)
            if gercek != beklenen:
                raise Hata(409, "dagitim_degisti", "Tahsilat dağılımı onaylanan dağılımdan farklı. Kayıt yapılmadı.")
        avans = sum(
            (-D(h.kalan_acik_tutar) for h in session.scalars(select(SatisHareketi).where(
                SatisHareketi.cari_id == aday.cari_id,
                SatisHareketi.belge_no == aday.belge_no,
                SatisHareketi.satis_tutari == 0,
            )).all() if D(h.kalan_acik_tutar) < 0),
            Decimal("0"),
        )
        pos = session.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == aday.belge_no))
        pos_onay = c.get("pos_onay")
        if pos_onay is not None and (
            pos is None or D(pos.komisyon_tutari) != pos_onay["komisyon"]
            or pos.valor_tarihi != pos_onay["valor_tarihi"]
        ):
            raise Hata(409, "pos_degisti", "POS komisyonu veya valör tarihi değişti. Dağılımı yeniden onaylayın.")
        sonuc = {
            "id": int(aday.id),
            "tur": "tahsilat",
            "belge_no": aday.belge_no,
            "makbuz_no": aday.makbuz_no or aday.belge_no,
            "tutar": D(aday.tutar),
            "para_birimi": "TRY",
            "kapanan": toplam_kapanan,
            "avans": avans,
            "dagitim": dagitim,
            "pos": None if pos is None else {
                "brut": D(pos.brut_tutar), "komisyon": D(pos.komisyon_tutari),
                "net": D(pos.net_tutar), "valor_tarihi": pos.valor_tarihi,
                "taksit_sayisi": pos.taksit_sayisi,
            },
        }
    else:
        from mobil.okuma import siparis_surumu

        sonuc = {
            "id": int(aday.id), "tur": "siparis", "belge_no": aday.siparis_no,
            "tutar": aday.genel_toplam, "para_birimi": aday.para_birimi or "TRY",
            "belge_durumu": aday.durum, "surum": siparis_surumu(aday),
        }
    zaman = simdi().isoformat()
    sonuc["kayit_zamani"] = zaman
    conn = session.connection()
    r = conn.execute(
        update(islemler)
        .where((islemler.c.id == c["id"]) & (islemler.c.durum == "isleniyor"))
        .values(durum="kaydedildi", sonuc=json_metin(sonuc), guncelleme=zaman)
    )
    if r.rowcount != 1:
        raise Hata(409, "islem_cakismasi", "İşlem durumu değişti; aynı anahtarla sonucu sorgulayın.")
    conn.execute(insert(denetim).values(
        zaman=zaman, kullanici_id=c["kullanici"], firma_id=c["firma"], cihaz=c["cihaz"],
        islem=c["tur"], islem_anahtari=c["anahtar"],
        belge=f'{sonuc["tur"]}:{sonuc["id"]}', sonuc="kaydedildi",
    ))
    c["yazildi"] = True


@event.listens_for(Session, "after_commit")
def _commit_sonrasi(session):
    c = aktif.get()
    if c is not None and c.get("yazildi") and not session.in_nested_transaction():
        c["tamam"] = True


def islem_baslangici(session, belge=None) -> None:
    """Ortak servislerin yazma işleminin başında çağrılır; mobil dışı işlemleri etkilemez."""
    c = aktif.get()
    if c is None or c.get("tamam") or c.get("birlesik"):
        return
    bind = session.get_bind()
    if getattr(bind, "engine", bind) is not c["engine"]:
        return
    pg = session.get_bind().dialect.name == "postgresql"
    if c["tur"] in ("siparis", "siparis_duzenle"):
        if pg:
            # Masaüstü ve mobil sipariş numaralarını aynı veritabanı kilidiyle sıralar.
            session.execute(text("SELECT pg_advisory_xact_lock(28122026, 1)"))
        if c["tur"] == "siparis_duzenle":
            from database.models.satis_siparisi import SatisSiparisi
            from mobil.okuma import siparis_surumu

            s = session.scalar(
                select(SatisSiparisi).where(SatisSiparisi.id == c["belge_id"])
                .with_for_update().execution_options(populate_existing=True)
            )
            if s is None:
                raise Hata(404, "bulunamadi", "Sipariş bulunamadı.")
            session.expire(s, ["satirlar"])
            if any((x.irsaliyelenen_miktar or 0) > 0 or (x.faturalanan_miktar or 0) > 0 for x in s.satirlar):
                raise Hata(409, "teslim_edilmis", "Teslim veya fatura bağlantısı olan sipariş mobilden düzenlenemez.")
            if (s.durum or "") in ("İPTAL", "IPTAL"):
                raise Hata(409, "iptal", "İptal edilmiş sipariş düzenlenemez.")
            if siparis_surumu(s) != c["surum"]:
                raise Hata(409, "surum_cakismasi", "Sipariş başka bir kullanıcı tarafından değiştirildi. Güncel siparişi açın.")
        session.info["mobil_dogrulandi"] = True
    elif c["tur"] == "tahsilat":
        from database.models.cari import Cari, SatisHareketi
        from database.acik_kalem_service import AcikKalemService

        session.execute(select(Cari.id).where(Cari.id == c["cari_id"]).with_for_update())
        session.execute(
            select(SatisHareketi.id).where(SatisHareketi.cari_id == c["cari_id"])
            .order_by(SatisHareketi.id).with_for_update()
        ).all()
        beklenen = c.get("beklenen") or {}
        guncel = {
            int(k["hareket_id"]): k["kalan"]
            for k in AcikKalemService.secim_listesi(session, c["cari_id"], para_birimi="TRY")
        }
        from mobil.ortak import D

        if c.get("fifo"):
            farkli = {k: D(v) for k, v in guncel.items()} != beklenen
        else:
            farkli = any(k not in guncel or D(guncel[k]) != v for k, v in beklenen.items())
        if farkli:
            raise Hata(409, "acik_kalem_degisti", "Açık evrak tutarları değişti. Dağılımı yenileyip tekrar onaylayın.")
        session.info["mobil_dogrulandi"] = True


def siparis_numara_kilidi(session) -> None:
    """Bütün sipariş yazımlarında PostgreSQL işlem kilidi."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(28122026, 1)"))


def calistir(engine, *, kullanici, firma, cihaz, tur, istek, hazirla, uygula, birlesik=False) -> dict:
    from sqlalchemy.exc import IntegrityError

    anahtar = anahtar_dogrula(istek.get("anahtar"))
    icerik = istek.get("veri")
    if not isinstance(icerik, dict):
        raise Hata(400, "gecersiz", "İşlem içeriği eksik.")
    h = ozet_hash(icerik)
    mevcut = bul(engine, kullanici, firma, tur, anahtar)
    if mevcut:
        return _tekrar(mevcut, h)

    guncel_nesil = nesil(engine)
    if not guncel_nesil:
        raise Hata(503, "sema_yok", "Mobil veritabanı hazırlığı yapılmamış.")
    if istek.get("nesil") != guncel_nesil:
        raise Hata(
            409, "mutabakat",
            "Sunucu verisi geri yüklenmiş veya veri nesli değişmiş. Yönetici mutabakatı yapılmadan bu işlem gönderilemez.",
        )

    zaman = simdi().isoformat()
    onceki = istek.get("onceki_anahtar")
    if onceki:
        anahtar_dogrula(onceki)
        eski = bul(engine, kullanici, firma, tur, onceki)
        if eski is not None and eski["durum"] != "reddedildi":
            raise Hata(409, "onceki_islem",
                       "Önceki gönderimin sonucu kesin olarak reddedilmedi. Önce o işlemin sonucunu sorgulayın.")
    try:
        with engine.begin() as c:
            r = c.execute(insert(islemler).values(
                kullanici_id=kullanici, firma_id=firma, tur=tur, anahtar=anahtar,
                icerik_hash=h, durum="isleniyor", cihaz=cihaz, onceki_anahtar=onceki,
                olusturma=zaman, guncelleme=zaman,
            ))
            iid = r.inserted_primary_key[0]
    except IntegrityError:
        mevcut = bul(engine, kullanici, firma, tur, anahtar)
        if mevcut:
            return _tekrar(mevcut, h)
        raise

    ctx = {
        "id": iid, "engine": engine, "tur": tur, "anahtar": anahtar,
        "kullanici": kullanici, "firma": firma, "cihaz": cihaz,
        "servis_anahtari": "MOB-" + ozet_hash([kullanici, firma, tur, anahtar])[:60],
        "yeni_idler": set(), "nesneler": [],
    }
    ctx["birlesik"] = bool(birlesik)
    token = aktif.set(ctx)
    try:
        if birlesik:
            from database.database import get_session
            from database.ortak_islem import birlesik_islem

            with birlesik_islem(engine):
                hazir = hazirla(icerik, ctx)
                sonuc = uygula(hazir, ctx)
                if not isinstance(sonuc, dict) or not sonuc.get("id"):
                    raise RuntimeError("Birleşik işlem sonucu üretilemedi.")
                zaman = simdi().isoformat()
                sonuc = dict(sonuc)
                sonuc["kayit_zamani"] = zaman
                with get_session() as s:
                    conn = s.connection()
                    r = conn.execute(
                        update(islemler)
                        .where((islemler.c.id == ctx["id"]) & (islemler.c.durum == "isleniyor"))
                        .values(durum="kaydedildi", sonuc=json_metin(sonuc), guncelleme=zaman)
                    )
                    if r.rowcount != 1:
                        raise Hata(409, "islem_cakismasi", "İşlem durumu değişti; aynı anahtarla sonucu sorgulayın.")
                    conn.execute(insert(denetim).values(
                        zaman=zaman, kullanici_id=kullanici, firma_id=firma, cihaz=cihaz,
                        islem=tur, islem_anahtari=anahtar,
                        belge=f'{sonuc["tur"]}:{sonuc["id"]}', sonuc="kaydedildi",
                    ))
        else:
            hazir = hazirla(icerik, ctx)
            uygula(hazir, ctx)
    except Exception as exc:
        kayit = bul(engine, kullanici, firma, tur, anahtar)
        if kayit and kayit["durum"] == "kaydedildi":
            return gorunum(kayit)
        if isinstance(exc, Hata):
            hata = {"durum": exc.durum, "kod": exc.kod, "mesaj": exc.mesaj, "detay": exc.detay}
        elif isinstance(exc, PermissionError):
            hata = {"durum": 403, "kod": "yetkisiz", "mesaj": str(exc)}
        elif isinstance(exc, ValueError):
            kod = "acik_kalem_degisti" if type(exc).__name__ == "AcikKalemDegisti" else "reddedildi"
            hata = {"durum": 409 if kod != "reddedildi" else 422, "kod": kod, "mesaj": str(exc)}
        else:
            # Sonucu bilinmeyen hata başarısız sayılmaz.
            import logging
            logging.getLogger("mobil").error("İşlem sonucu belirsiz: %s %s", tur, type(exc).__name__)
            return gorunum(kayit)
        with engine.begin() as c:
            c.execute(update(islemler).where(
                (islemler.c.id == iid) & (islemler.c.durum == "isleniyor")
            ).values(durum="reddedildi", hata=json_metin(hata), guncelleme=simdi().isoformat()))
            c.execute(insert(denetim).values(
                zaman=simdi().isoformat(), kullanici_id=kullanici, firma_id=firma, cihaz=cihaz,
                islem=tur, islem_anahtari=anahtar, belge=None, sonuc="reddedildi",
            ))
    finally:
        aktif.reset(token)
    return gorunum(bul(engine, kullanici, firma, tur, anahtar))


def _tekrar(mevcut, h):
    if mevcut["icerik_hash"] != h:
        raise Hata(409, "anahtar_cakismasi", "Bu işlem anahtarı farklı bir içerikle daha önce kullanıldı.")
    return gorunum(mevcut)
