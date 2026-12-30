"""Cari borç/alacak dekontunun hizmet kartı bağı ve tarihsel sınıflandırması.

Borç dekontu: cari borç / gelir artar. Alacak dekontu: cari alacak / gider artar.
Gelir/gider raporları bu tablodan okur; hizmet kartındaki hareket yalnız yansımadır.
"""
from __future__ import annotations

import hashlib
import json
import threading
import weakref
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import (Column, Date, DateTime, Integer, MetaData, Numeric, String, Table, Text,
                        inspect, insert, or_, select, text, update)

from database import ortak_islem
from database.database import company_db, get_session

EVRAK = "cari_dekont"
HAREKET_TURU = "CARİ DEKONT"
AKTIF, SILINDI = "AKTIF", "SILINDI"
SIFIR = Decimal("0.00")

meta = MetaData()
T = Table(
    "cari_dekont_kartlari", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("cari_islem_id", Integer, nullable=False, index=True),
    Column("belge_no", String(50), nullable=False, unique=True),
    Column("durum", String(10), nullable=False, default=AKTIF),
    Column("surum", Integer, nullable=False, default=1),
    Column("dekont_tur", String(10), nullable=False),
    Column("nitelik", String(10), nullable=False),
    Column("cari_id", Integer, nullable=False),
    Column("cari_adi", String(250)),
    Column("tarih", Date, nullable=False, index=True),
    Column("tutar", Numeric(18, 2), nullable=False),
    Column("aciklama", String(500)),
    Column("hizmet_id", Integer, nullable=False, index=True),
    Column("hizmet_kodu", String(40), nullable=False),
    Column("hizmet_adi", String(200), nullable=False),
    Column("gider_sinifi", String(20)),
    Column("sonuc_yeri", String(5)),
    Column("maliyet_davranisi", String(20)),
    Column("duzenlilik", String(20)),
    Column("hesap_kodu", String(50)),
    Column("hizmet_hareket_id", Integer),
    # Eski dekontun tutarı ayrı bir gelir/gider kaydında temsil ediliyorsa ikinci kez sayılmaz.
    Column("mevcut_kaynak", String(30)),
    Column("mevcut_kaynak_id", Integer),
    Column("mevcut_kaynak_no", String(60)),
    Column("istek_anahtari", String(80), unique=True),
    Column("icerik_hash", String(64)),
    Column("kullanici_id", Integer),
    Column("kullanici", String(120)),
    Column("kayit_zamani", DateTime, nullable=False),
    Column("guncelleme_zamani", DateTime),
)
G = Table(
    "cari_dekont_gecmisi", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("dekont_id", Integer, nullable=False, index=True),
    Column("belge_no", String(50), nullable=False),
    Column("islem", String(20), nullable=False),
    Column("surum", Integer, nullable=False),
    Column("eski", Text),
    Column("yeni", Text),
    Column("neden", String(300)),
    Column("kullanici_id", Integer),
    Column("kullanici", String(120)),
    Column("zaman", DateTime, nullable=False),
)
TABLOLAR = (T, G)

_hazir = weakref.WeakSet()
_kilit = threading.RLock()

# Eski istemci kartsız dekont yazamaz ve kartlı dekontu değiştiremez.
_KORUMA_FN = r"""
CREATE OR REPLACE FUNCTION cin_cari_dekont_koru() RETURNS trigger AS $$
DECLARE izin text := coalesce(current_setting('cin.cari_dekont', true), '');
BEGIN
  IF izin = '1' THEN
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.belge_no ~ '^C[AB]D-[0-9]{4}-[0-9]+$' AND NEW.islem_turu ~* 'Dekontu' THEN
      RAISE EXCEPTION 'Cari dekont için hizmet kartı zorunlu. Programı güncelleyin.';
    END IF;
    RETURN NEW;
  END IF;
  IF EXISTS (SELECT 1 FROM cari_dekont_kartlari d
             WHERE d.cari_islem_id = OLD.id AND d.belge_no = OLD.belge_no AND d.durum = 'AKTIF') THEN
    IF TG_OP = 'DELETE' OR NEW.cari_id IS DISTINCT FROM OLD.cari_id OR NEW.tarih IS DISTINCT FROM OLD.tarih
       OR NEW.borc IS DISTINCT FROM OLD.borc OR NEW.alacak IS DISTINCT FROM OLD.alacak
       OR NEW.islem_turu IS DISTINCT FROM OLD.islem_turu OR NEW.belge_no IS DISTINCT FROM OLD.belge_no
       OR NEW.hesap_adi IS DISTINCT FROM OLD.hesap_adi THEN
      RAISE EXCEPTION 'Bu cari dekont hizmet kartına bağlı. Değiştirmek için programı güncelleyin.';
    END IF;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql
"""


def _motor():
    from database import database as db

    return getattr(company_db, "_engine", None) or getattr(db, "engine", None)


def schema_hazirla(motor=None) -> None:
    from sqlalchemy.exc import IntegrityError

    from database.modul_sema import surum_uygula

    motor = motor or _motor()
    if motor is None or motor in _hazir:
        return

    def _gecis(e):
        with e.begin() as c:
            if c.dialect.name == "postgresql":
                c.execute(text("SELECT pg_advisory_xact_lock(hashtext('cin_ek_sema'))"))
            meta.create_all(c, checkfirst=True)
            if c.dialect.name == "postgresql" and inspect(c).has_table("cari_islemleri"):
                c.exec_driver_sql(_KORUMA_FN)
                c.exec_driver_sql("DROP TRIGGER IF EXISTS cin_cari_dekont_koru ON cari_islemleri")
                c.exec_driver_sql("CREATE TRIGGER cin_cari_dekont_koru BEFORE INSERT OR UPDATE OR DELETE "
                                  "ON cari_islemleri FOR EACH ROW EXECUTE FUNCTION cin_cari_dekont_koru()")

    try:
        surum_uygula(motor, "cari_dekont_kart", 1, _gecis)
    except IntegrityError:
        surum_uygula(motor, "cari_dekont_kart", 1, _gecis)
    if not inspect(motor).has_table(G.name):
        _gecis(motor)
    _hazir.add(motor)


def var(session) -> bool:
    return inspect(session.connection()).has_table(T.name)


@contextmanager
def islem():
    """Dekontun bütün yazımları tek ve sıralı işlemde."""
    if ortak_islem.aktif.get() is None:
        schema_hazirla()
        from database.hizmet_service import HizmetService

        HizmetService.ensure_schema()
    with _kilit, ortak_islem.birlesik_islem(_motor()):
        with get_session() as s:
            if s.get_bind().dialect.name == "postgresql":
                s.execute(text("SELECT set_config('cin.cari_dekont', '1', true)"))
            yield s


def ozet(*parcalar) -> str:
    return hashlib.sha256(json.dumps(parcalar, ensure_ascii=False, default=str).encode()).hexdigest()


def nitelik(dekont_tur: str) -> str:
    tur = (dekont_tur or "").strip().upper()
    if tur == "BORC":
        return "GELIR"
    if tur == "ALACAK":
        return "GIDER"
    raise ValueError("Dekont türü BORC veya ALACAK olmalıdır.")


def kart_etiketi(nit: str) -> str:
    return "Gelir Hizmet Kartı" if nit == "GELIR" else "Gider Hizmet Kartı"


def firma_kimligi():
    from database.session_manager import oturum

    return oturum.firma_uid or oturum.company_id


def firma_dogrula(firma) -> None:
    if firma is not None and str(firma) != str(firma_kimligi()):
        raise ValueError("Seçilen hizmet kartı başka bir firmaya ait. Kartı bu firmada yeniden seçin.")


def _aktor() -> dict:
    from database.session_manager import oturum

    return {"kullanici_id": oturum.user_id,
            "kullanici": ((oturum.ad_soyad or oturum.kullanici_adi or "").strip()[:120]) or None}


def muhasebe_acik(s) -> bool:
    from database.models.genel_muhasebe import MuhasebelestirmeAyari

    if not inspect(s.connection()).has_table(MuhasebelestirmeAyari.__tablename__):
        return False
    from database.muhasebelestirme_service import YONTEM_KAPALI, MuhasebelestirmeService

    return MuhasebelestirmeService.yontem(EVRAK, session=s) != YONTEM_KAPALI


def kart_coz(s, hizmet_id, dekont_tur: str) -> dict:
    """Kartı doğrular ve dekonta yazılacak tarihsel sınıflandırmayı döner."""
    from database.gider_rapor_service import GiderRaporService
    from database.models.hizmet import HizmetKarti

    nit = nitelik(dekont_tur)
    etiket = kart_etiketi(nit)
    if hizmet_id in (None, "", 0):
        raise ValueError(f"{etiket} seçimi zorunludur. Listeden bir kart seçin.")
    try:
        hid = int(hizmet_id)
    except (TypeError, ValueError):
        raise ValueError(f"{etiket} listeden seçilmelidir.") from None
    kart = ortak_islem.kaynak_kilitle(s, HizmetKarti, hid)
    if kart is None:
        raise ValueError(f"Seçilen {etiket} bu firmada bulunamadı.")
    ad = f"{kart.hizmet_kodu} — {kart.hizmet_adi}"
    if (kart.hizmet_turu or "").upper() != nit:
        raise ValueError(f"{ad} kartı bu dekontta kullanılamaz. {etiket} seçin.")
    if not kart.aktif:
        raise ValueError(f"{ad} kartı pasif. Aktif bir kart seçin.")
    sinif = GiderRaporService.kart_siniflandirma(kart) if nit == "GIDER" else {}
    if nit == "GIDER" and sinif.get("siniflandirilmamis"):
        raise ValueError(f"{ad} kartının gider sınıfı tanımlı değil. Gelir/Gider kartında gider sınıfını tamamlayın.")
    kod = ((kart.muhasebe_gelir_kodu if nit == "GELIR" else kart.muhasebe_gider_kodu) or "").strip()
    if muhasebe_acik(s):
        from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M

        alan = "muhasebe gelir kodu" if nit == "GELIR" else "muhasebe gider kodu"
        try:
            if kod:
                hesap = M._hesap_kodla(kod, f"{ad} kartının {alan}", session=s)
            else:
                hesap = M._hesap("yurtici_satislar" if nit == "GELIR" else "giderler", session=s)
        except ValueError as hata:
            raise ValueError(f"Karşı muhasebe hesabı geçersiz: {hata}\n"
                             f"Gelir/Gider kartında {alan} alanını tamamlayın.") from hata
        kod = hesap["kod"]
    return {
        "nitelik": nit, "hizmet_id": hid, "hizmet_kodu": kart.hizmet_kodu, "hizmet_adi": kart.hizmet_adi,
        "gider_sinifi": sinif.get("gider_sinifi") or None,
        "sonuc_yeri": sinif.get("sonuc_yeri") or (kart.sonuc_yeri or None),
        "maliyet_davranisi": sinif.get("maliyet_davranisi") or None,
        "duzenlilik": sinif.get("duzenlilik") or None,
        "hesap_kodu": kod or None,
    }


def bul(s, cari_islem):
    if not var(s):
        return None
    r = s.execute(select(T).where(T.c.cari_islem_id == int(cari_islem.id), T.c.belge_no == cari_islem.belge_no,
                                  T.c.durum == AKTIF)).mappings().first()
    return dict(r) if r else None


def anahtarla(s, anahtar):
    r = s.execute(select(T).where(T.c.istek_anahtari == anahtar)).mappings().first()
    return dict(r) if r else None


def kimlikle(s, kid):
    if not var(s):
        return None
    r = s.execute(select(T).where(T.c.id == int(kid))).mappings().first()
    return dict(r) if r else None


def _json(d):
    return None if d is None else json.dumps(d, ensure_ascii=False, default=str, sort_keys=True)


def _iz(s, r, tur, eski=None, yeni=None, neden=None):
    s.execute(insert(G).values(dekont_id=r["id"], belge_no=r["belge_no"], islem=tur, surum=r["surum"],
                               eski=_json(eski), yeni=_json(yeni), neden=(neden or "")[:300] or None,
                               zaman=datetime.now(), **_aktor()))


def _yansit(s, r) -> int | None:
    from database.models.hizmet import HizmetHareketi

    h = s.get(HizmetHareketi, r["hizmet_hareket_id"]) if r.get("hizmet_hareket_id") else None
    if r.get("mevcut_kaynak") or r["durum"] != AKTIF:
        if h is not None:
            s.delete(h)
            s.flush()
        return None
    if h is None:
        h = HizmetHareketi(hareket_turu=HAREKET_TURU, miktar=1, kdv_orani=0)
        s.add(h)
    h.hizmet_id, h.tarih, h.belge_no, h.cari_id = r["hizmet_id"], r["tarih"], r["belge_no"], r["cari_id"]
    h.tutar = h.birim_fiyat = r["tutar"]
    h.isaret = 1 if r["nitelik"] == "GELIR" else -1
    h.aciklama = (r.get("aciklama") or "")[:500]
    s.flush()
    return int(h.id)


def _muhasebe(s, kid, *, yeniden=False, iptal=None):
    from database.models.genel_muhasebe import MuhasebelestirmeAyari

    if not inspect(s.connection()).has_table(MuhasebelestirmeAyari.__tablename__):
        return
    from database.muhasebe_entegrasyon import muhasebe_hook

    if iptal is not None:
        muhasebe_hook("cari_dekont_iptal", kid, iptal, session=s)
    else:
        muhasebe_hook("cari_dekont_fisi", kid, yeniden=yeniden, session=s)


def ekle(s, veri: dict, eski=None) -> dict:
    r = {**veri, "durum": AKTIF, "surum": 1, "kayit_zamani": datetime.now(), **_aktor()}
    r["hizmet_hareket_id"] = _yansit(s, r)
    r["id"] = int(s.execute(insert(T).values(**r)).inserted_primary_key[0])
    _iz(s, r, "KART_EKLE" if eski else "KAYIT", eski, r)
    _muhasebe(s, r["id"])
    return r


def guncelle(s, eski: dict, veri: dict, *, mali: bool) -> dict:
    r = {**eski, **veri, "surum": eski["surum"] + 1, "guncelleme_zamani": datetime.now()}
    r["hizmet_hareket_id"] = _yansit(s, r)
    s.execute(update(T).where(T.c.id == r["id"]).values(
        **{k: v for k, v in r.items() if k != "id"}))
    _iz(s, r, "GUNCELLE", eski, r)
    if mali:
        _muhasebe(s, r["id"], yeniden=True)
    return r


def sil(s, eski: dict, neden: str) -> None:
    _muhasebe(s, eski["id"], iptal=f"Cari dekont silindi: {neden}"[:250])
    r = {**eski, "durum": SILINDI, "surum": eski["surum"] + 1, "guncelleme_zamani": datetime.now()}
    r["hizmet_hareket_id"] = _yansit(s, r)
    s.execute(update(T).where(T.c.id == r["id"]).values(
        durum=SILINDI, surum=r["surum"], guncelleme_zamani=r["guncelleme_zamani"], hizmet_hareket_id=None))
    _iz(s, r, "SIL", eski, None, neden)


# ---- Ayrı kayıtta temsil edilen tutar ----
def _kaynaklar(s, nit):
    from database.models.finans import GelirFisi, GiderFisi
    from database.models.hizmet import HizmetHareketi, HizmetKarti

    insp = inspect(s.connection())
    model, ad = (GelirFisi, "gelir_fis") if nit == "GELIR" else (GiderFisi, "gider_fis")
    if insp.has_table(model.__tablename__):
        yield ad, model
    yield "hizmet_hareket", (HizmetHareketi, HizmetKarti)


def _kaynak_tutar(ad, k) -> Decimal:
    if ad == "gelir_fis" and k.tl_karsiligi is not None:
        return Decimal(str(k.tl_karsiligi))
    return Decimal(str(k.tutar or 0))


def _kaynak_gecerli(s, ad, k, nit) -> bool:
    if ad == "hizmet_hareket":
        from database.gelir_gider_kaynak import _YANSIMA_TURLERI
        from database.models.hizmet import HizmetKarti

        kart = s.get(HizmetKarti, k.hizmet_id)
        return (kart is not None and (kart.hizmet_turu or "").upper() == nit
                and (k.hareket_turu or "").strip().upper() not in _YANSIMA_TURLERI
                and int(k.isaret or 1) == (1 if nit == "GELIR" else -1))
    return (k.durum or "").upper() not in ("IPTAL", "İPTAL")


def _model(ad):
    from database.models.finans import GelirFisi, GiderFisi
    from database.models.hizmet import HizmetHareketi

    return {"gelir_fis": GelirFisi, "gider_fis": GiderFisi, "hizmet_hareket": HizmetHareketi}.get(ad)


def kaynak_adaylari(s, nit, belge_no, tarih=None, tutar=None) -> list[dict]:
    """Aynı belge numarasına bağlı veya kullanıcının seçebileceği aynı tarih/tutarlı kayıtlar."""
    out = []
    kullanilan = {(a, b) for a, b in s.execute(select(T.c.mevcut_kaynak, T.c.mevcut_kaynak_id).where(
        T.c.durum == AKTIF, T.c.mevcut_kaynak.is_not(None)))} if var(s) else set()
    for ad, _ in _kaynaklar(s, nit):
        m = _model(ad)
        bagli = [m.belge_no == belge_no]
        if ad != "hizmet_hareket":
            bagli.append(m.bagli_belge_no == belge_no)
        kosul = list(bagli)
        if tarih is not None and tutar is not None:
            kosul.append((m.tarih == tarih) & (m.tutar == tutar))
        for k in s.scalars(select(m).where(or_(*kosul))).all():
            if (ad, k.id) in kullanilan or not _kaynak_gecerli(s, ad, k, nit):
                continue
            out.append({"kaynak": ad, "id": int(k.id), "belge_no": k.belge_no, "tarih": k.tarih,
                        "tutar": _kaynak_tutar(ad, k), "aciklama": k.aciklama or "",
                        "bagli": belge_no in (k.belge_no, getattr(k, "bagli_belge_no", None))})
    return out


def kaynak_coz(s, nit, belge_no, tutar, secim=None) -> dict:
    if secim:
        ad, kid = secim[0], int(secim[1])
        m = _model(ad)
        uygun = ad == "hizmet_hareket" or ad == ("gelir_fis" if nit == "GELIR" else "gider_fis")
        k = s.get(m, kid) if m is not None and uygun else None
        if k is None or not _kaynak_gecerli(s, ad, k, nit):
            raise ValueError("Bağlanacak gelir/gider kaydı bulunamadı veya uygun değil.")
        if s.execute(select(T.c.id).where(T.c.durum == AKTIF, T.c.mevcut_kaynak == ad,
                                          T.c.mevcut_kaynak_id == kid)).first():
            raise ValueError("Bu gelir/gider kaydı başka bir dekonta bağlı.")
        aday = {"kaynak": ad, "id": kid, "belge_no": k.belge_no, "tutar": _kaynak_tutar(ad, k)}
    else:
        adaylar = kaynak_adaylari(s, nit, belge_no)
        if not adaylar:
            return {}
        if len(adaylar) > 1:
            raise ValueError("Bu dekonta bağlı birden çok gelir/gider kaydı var. Bağlanacak kaydı seçin.")
        aday = adaylar[0]
    if Decimal(str(aday["tutar"])) != tutar:
        raise ValueError(f"Ayrı gelir/gider kaydı {aday['belge_no']} tutarı ({aday['tutar']}) dekont tutarıyla "
                         "uyuşmuyor. Çift kayıt oluşmaması için kaydedilmedi.")
    return {"mevcut_kaynak": aday["kaynak"], "mevcut_kaynak_id": aday["id"], "mevcut_kaynak_no": aday["belge_no"]}


# ---- Rapor ----
def rapor_kayitlari(s, baslangic, bitis) -> list[dict]:
    if not var(s):
        return []
    return [dict(r) for r in s.execute(select(T).where(
        T.c.durum == AKTIF, T.c.mevcut_kaynak.is_(None), T.c.tarih >= baslangic, T.c.tarih <= bitis,
    ).order_by(T.c.tarih, T.c.id)).mappings()]


def gider_sinifi(r: dict) -> dict:
    from database.gider_rapor_service import GiderRaporService

    return GiderRaporService.kart_siniflandirma(SimpleNamespace(
        id=r["hizmet_id"], hizmet_kodu=r["hizmet_kodu"], hizmet_adi=r["hizmet_adi"],
        gider_sinifi=r["gider_sinifi"], sonuc_yeri=r["sonuc_yeri"],
        maliyet_davranisi=r["maliyet_davranisi"], duzenlilik=r["duzenlilik"]))


# ---- Muhasebe ----
def _cari_hesap(s, r):
    from database.models.cari import Cari
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M

    cari = s.get(Cari, r["cari_id"])
    try:
        return M.cari_hesabi(cari, session=s)
    except ValueError as hata:
        if cari is None:
            raise
        from database.cari_virman_makbuz_service import musteri_mi, tedarikci_mi

        tur = cari.cari_turu or ""
        if musteri_mi(tur) != tedarikci_mi(tur):
            raise
        kodlar = (cari.muhasebe_borclu_kodu, cari.muhasebe_alacakli_kodu)
        if r["dekont_tur"] == "ALACAK":
            kodlar = kodlar[::-1]
        kod = next((k.strip() for k in kodlar if (k or "").strip()), "")
        if not kod:
            raise ValueError(f"{hata} Veya cari kartında muhasebe hesap kodunu tanımlayın.") from hata
        return M._hesap_kodla(kod, f"{cari.cari_kodu} cari muhasebe hesabı", session=s)


def muhasebe_disi_nedeni(s, kid) -> str | None:
    r = kimlikle(s, kid)
    if r and r["mevcut_kaynak"]:
        return f"Tutar {r['mevcut_kaynak_no']} kaydında temsil ediliyor; ikinci fiş yazılmadı."
    return None


def karar_nedeni(s, kid) -> str | None:
    r = kimlikle(s, kid)
    if not r:
        return None
    try:
        _cari_hesap(s, r)
    except ValueError as hata:
        return str(hata)
    return None


def muhasebe_satirlari(s, r) -> list[dict]:
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M

    gelir = r["nitelik"] == "GELIR"
    cari = _cari_hesap(s, r)
    karsi = (M._hesap_kodla(r["hesap_kodu"], f"{r['hizmet_kodu']} karşı hesabı", session=s) if r["hesap_kodu"]
             else M._hesap("yurtici_satislar" if gelir else "giderler", session=s))
    t, acik = r["tutar"], (r["aciklama"] or r["belge_no"])
    borc, alacak = (cari, karsi) if gelir else (karsi, cari)
    return [M._satir(borc, borc=t, aciklama=acik), M._satir(alacak, alacak=t, aciklama=acik)]
