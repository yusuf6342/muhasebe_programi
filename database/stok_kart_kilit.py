"""Stok kartını kullanan kayıtlar ile ana birim değişikliği / kalıcı silme arasında ortak kilit."""
from __future__ import annotations

import json
import weakref
import zlib
from decimal import Decimal

from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, Text, event, inspect, select, text
from sqlalchemy.orm import Session

_meta = MetaData()
ISLEM = Table(
    "stok_kart_islemleri", _meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("stok_id", Integer, nullable=False, index=True),
    Column("stok_kodu", String(50), nullable=False, index=True),
    Column("stok_adi", String(200), nullable=False, default=""),
    Column("islem", String(20), nullable=False),
    Column("eski_birim", String(30)),
    Column("yeni_birim", String(30)),
    Column("detay_json", Text),
    Column("firma_id", Integer),
    Column("kullanici", String(120)),
    Column("zaman", DateTime, nullable=False),
)

ISLEM_SIL = "kalici_sil"
ISLEM_BIRIM = "ana_birim"

# tablo -> (kimlik kolonları, kod kolonları)
YAZICILAR: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "stok_hareketleri": (("stok_id",), ()),
    "stok_lotlari": (("stok_id",), ()),
    "alis_faturasi_satirlari": ((), ("urun_kodu",)),
    "alis_iade_faturasi_satirlari": ((), ("urun_kodu",)),
    "alis_irsaliyesi_satirlari": ((), ("urun_kodu",)),
    "alis_siparisi_satirlari": ((), ("urun_kodu",)),
    "satis_faturasi_satirlari": ((), ("urun_kodu",)),
    "satis_iade_faturasi_satirlari": ((), ("urun_kodu",)),
    "satis_irsaliyesi_satirlari": ((), ("urun_kodu",)),
    "satis_siparisi_satirlari": (("product_id",), ("urun_kodu",)),
    "satis_teklifi_satirlari": (("product_id", "converted_product_id"), ("urun_kodu",)),
    "satin_alma_talep_satirlari": (("stok_id",), ("urun_kodu",)),
    "tedarikci_teklif_satirlari": ((), ("urun_kodu",)),
    "depo_transfer_fisi_satirlari": ((), ("urun_kodu",)),
    "stok_sayim_satirlari": (("stok_id",), ()),
    "konsinye_teslim_satirlari": (("stok_id",), ("stok_kodu",)),
    "konsinye_satis_tahsisleri": (("stok_id",), ()),
    "satis_lot_tahsisleri": (("stok_id",), ()),
    "sarf_tuketim_satirlari": (("stok_id",), ("stok_kodu",)),
    "stok_paket_bilesenleri": (("paket_stok_id", "bilesen_stok_id"), ()),
    "stok_paket_uretimleri": (("paket_stok_id",), ()),
    "uretim_receteler": (("mamul_stok_id",), ("mamul_stok_kodu",)),
    "uretim_recete_satirlari": (("malzeme_stok_id",), ("malzeme_stok_kodu",)),
    "uretim_emirleri": (("mamul_stok_id",), ("mamul_stok_kodu",)),
    "uretim_emri_plan_satirlari": (("malzeme_stok_id",), ("malzeme_stok_kodu",)),
    "uretim_rezervasyonlar": ((), ("malzeme_stok_kodu",)),
    "uretim_sarf_satirlari": (("malzeme_stok_id",), ("malzeme_stok_kodu",)),
    "uretim_mamul_girisleri": (("mamul_stok_id",), ("mamul_stok_kodu",)),
    "hizli_satis_bekleyen_satirlari": (("stok_id",), ("stok_kodu",)),
    "masraf_dagitim_satirlari": ((), ("urun_kodu",)),
    "fon_hareketleri": (("stok_id",), ("urun_kodu",)),
    "fon_belge_oranlari": (("stok_id",), ()),
    "stok_lot_barkodlari": (("stok_id",), ()),
    "stok_etiket_is_satirlari": (("stok_id",), ()),
    "invoice_import_lines": (("stok_id",), ("stok_kodu",)),
    "sorulan_urun_adaylari": (("stok_id",), ()),
}

_BIRIM_DENETLENMEYEN = {"invoice_import_lines", "sorulan_urun_adaylari", "stok_hareketleri", "stok_lotlari"}
_KILIT_ID = 29122026
_KILIT_KOD = 29122027
_VAR: weakref.WeakSet = weakref.WeakSet()


class StokKartDegisti(ValueError):
    """Belge hazırlandıktan sonra stok kartı silinmiş veya ana birimi değişmiş."""


def _anahtar(birim) -> str:
    metin = " ".join(str(birim or "").split())
    return metin.replace("İ", "i").replace("I", "i").lower().replace("ı", "i").replace("i\u0307", "i")


def _kod_no(kod: str) -> int:
    return zlib.crc32(kod.encode("utf-8")) - 2**31


def tablo_var(conn) -> bool:
    k = conn.engine
    if k in _VAR:
        return True
    if conn.dialect.name == "postgresql":
        var = conn.execute(text("SELECT to_regclass('stok_kart_islemleri') IS NOT NULL")).scalar()
    else:
        var = conn.execute(text(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='stok_kart_islemleri'")).first() is not None
    if var:
        _VAR.add(k)
    return bool(var)


def _kilit_al(conn, idler, kodlar, *, paylasimli: bool) -> None:
    if conn.dialect.name != "postgresql":
        return
    anahtarlar = [(_KILIT_ID, int(i)) for i in sorted(set(idler))]
    anahtarlar += [(_KILIT_KOD, n) for n in sorted({_kod_no(k) for k in kodlar if k})]
    if not anahtarlar:
        return
    fn = "pg_advisory_xact_lock_shared" if paylasimli else "pg_advisory_xact_lock"
    parca = ", ".join(f"{fn}({a}, {b})" for a, b in anahtarlar)
    conn.execute(text(f"SELECT {parca}"))


def kart_kilitle(session, stok_id: int):
    """Kartı değiştiren işlem için özel kilit; kilitten sonra güncel kartı döner."""
    from database.models.stok import StokKarti

    session.flush()
    conn = session.connection()
    sid = int(stok_id)
    if conn.dialect.name == "sqlite":
        conn.execute(text("UPDATE stok_kartlari SET stok_kodu = stok_kodu WHERE 0"))
    elif conn.dialect.name == "postgresql":
        K = StokKarti.__table__
        kod = conn.execute(select(K.c.stok_kodu).where(K.c.id == sid)).scalar()
        if kod:
            _kilit_al(conn, [], [kod], paylasimli=False)
        _kilit_al(conn, [sid], [], paylasimli=False)
        yeni = conn.execute(select(K.c.stok_kodu).where(K.c.id == sid)).scalar()
        if yeni and yeni != kod:
            raise ValueError("Stok kartı başka bir kullanıcı tarafından değiştirildi. Kartı yeniden açın.")
        conn.execute(select(StokKarti.__table__.c.id).where(StokKarti.__table__.c.id == sid).with_for_update())
    nesne = session.identity_map.get(session.identity_key(StokKarti, sid))
    if nesne is not None:
        session.expire(nesne)
    return session.get(StokKarti, sid)


def _ilgili(session):
    sonuc = []
    for o in session.new:
        t = getattr(o, "__tablename__", None)
        if t in YAZICILAR:
            sonuc.append((t, o))
    for o in session.dirty:
        t = getattr(o, "__tablename__", None)
        if t not in YAZICILAR:
            continue
        ids, kods = YAZICILAR[t]
        durum = inspect(o)
        for alan in (*ids, *kods, "birim"):
            if alan in durum.attrs and durum.attrs[alan].history.has_changes():
                sonuc.append((t, o))
                break
    return sonuc


def _carpan(o):
    for alan in ("birim_carpani", "carpan"):
        v = getattr(o, alan, None)
        if v not in (None, ""):
            try:
                d = Decimal(str(v))
            except Exception:
                return None
            return d if d > 0 else None
    return None


@event.listens_for(Session, "before_flush")
def _yazici_kilidi(session, _ctx, _inst) -> None:
    if not session.new and not session.dirty:
        return
    satirlar = _ilgili(session)
    if not satirlar:
        return
    from database.models.stok import StokBirim, StokKarti

    kayitlar = []
    idler: set[int] = set()
    kodlar: set[str] = set()
    for t, o in satirlar:
        ids, kods = YAZICILAR[t]
        sidler = [int(v) for v in (getattr(o, a, None) for a in ids) if v]
        kod = next((str(v).strip() for v in (getattr(o, a, None) for a in kods) if v and str(v).strip()), "")
        if not sidler and not kod:
            continue
        if getattr(o, "hizmet_satiri", False) or (getattr(o, "is_manual_item", False) and not sidler):
            continue
        kayitlar.append((t, o, sidler, kod))
        idler.update(sidler)
        if kod:
            kodlar.add(kod)
    if not kayitlar:
        return
    conn = session.connection()
    pg = conn.dialect.name == "postgresql"
    if pg:
        _kilit_al(conn, [], kodlar, paylasimli=True)
    elif conn.dialect.name == "sqlite":
        conn.execute(text("UPDATE stok_kartlari SET stok_kodu = stok_kodu WHERE 0"))
        if not tablo_var(conn):
            return
    elif not tablo_var(conn):
        return
    K = StokKarti.__table__
    kartlar: dict[int, tuple[str, str]] = {}
    kod_id: dict[str, int] = {}
    if kodlar:
        for sid, kod, birim in conn.execute(select(K.c.id, K.c.stok_kodu, K.c.birim).where(K.c.stok_kodu.in_(kodlar))):
            kartlar[int(sid)] = (kod, birim)
            kod_id[kod] = int(sid)
    if pg:
        _kilit_al(conn, idler | set(kartlar), [], paylasimli=True)
    if not tablo_var(conn):
        return
    tum = idler | set(kartlar)
    kosul = ISLEM.c.stok_id.in_(tum) if tum else None
    if kodlar:
        kk = ISLEM.c.stok_kodu.in_(kodlar)
        kosul = kk if kosul is None else (kosul | kk)
    islemler = conn.execute(select(ISLEM).where(kosul).order_by(ISLEM.c.id)).mappings().all()
    if not islemler:
        return
    # Kilitten sonra güncel kartları oku.
    kartlar = {}
    kod_id = {}
    sorgu = K.c.id.in_(tum) if tum else K.c.stok_kodu.in_(kodlar)
    if tum and kodlar:
        sorgu = sorgu | K.c.stok_kodu.in_(kodlar)
    for sid, kod, birim in conn.execute(select(K.c.id, K.c.stok_kodu, K.c.birim).where(sorgu)):
        kartlar[int(sid)] = (kod, birim)
        kod_id[kod] = int(sid)
    yeni_kartlar = {str(o.stok_kodu or "").strip() for o in session.new if isinstance(o, StokKarti)}
    silinen_id = {int(i["stok_id"]): i for i in islemler if i["islem"] == ISLEM_SIL}
    silinen_kod = {i["stok_kodu"]: i for i in islemler if i["islem"] == ISLEM_SIL}
    degisen: dict[int, list] = {}
    for i in islemler:
        if i["islem"] == ISLEM_BIRIM:
            sil = silinen_id.get(int(i["stok_id"]))
            if sil is not None and i["id"] <= sil["id"]:
                continue
            degisen.setdefault(int(i["stok_id"]), []).append(i)
    birimler: dict[int, dict[str, Decimal]] = {}
    if degisen:
        B = StokBirim.__table__
        for sid, ad, c, aktif in conn.execute(
            select(B.c.stok_id, B.c.birim_adi, B.c.carpan, B.c.aktif).where(B.c.stok_id.in_(list(degisen)))
        ):
            if aktif:
                birimler.setdefault(int(sid), {})[_anahtar(ad)] = Decimal(str(c))
    for t, o, sidler, kod in kayitlar:
        for sid in sidler:
            if sid in silinen_id and sid not in kartlar:
                s = silinen_id[sid]
                raise StokKartDegisti(
                    f"{s['stok_kodu']} — {s['stok_adi']} stok kartı kalıcı olarak silinmiş. "
                    "Belge kaydedilmedi; satırı güncel bir stok kartıyla yeniden seçin.")
        if kod and kod not in kod_id and kod in silinen_kod and kod not in yeni_kartlar:
            s = silinen_kod[kod]
            raise StokKartDegisti(
                f"{s['stok_kodu']} — {s['stok_adi']} stok kartı kalıcı olarak silinmiş. "
                "Belge kaydedilmedi; satırı güncel bir stok kartıyla yeniden seçin.")
        if t in _BIRIM_DENETLENMEYEN:
            continue
        sid = kod_id.get(kod) if kod else (sidler[0] if sidler else None)
        if sid not in degisen or sid not in kartlar:
            continue
        birim = getattr(o, "birim", None) or getattr(o, "cikti_birimi", None)
        if not birim:
            continue
        kart_kod, ana = kartlar[sid]
        b = _anahtar(birim)
        guncel = Decimal("1") if b == _anahtar(ana) else birimler.get(sid, {}).get(b)
        gecmis = degisen[sid]
        eski_haritalar = []
        for g in gecmis:
            try:
                eski_haritalar.append(json.loads(g["detay_json"] or "{}").get("eski", {}))
            except ValueError:
                eski_haritalar.append({_anahtar(g["eski_birim"]): "1"})
        if guncel is None:
            if any(b in h for h in eski_haritalar):
                raise StokKartDegisti(
                    f"{kart_kod} stok kartının ana birimi «{ana}» olarak değiştirildi. "
                    f"«{birim}» birimiyle hazırlanan satır kaydedilmedi; satırı yeniden seçin.")
            continue
        c = _carpan(o)
        if c is None or abs(c - guncel) <= Decimal("0.000001") * max(Decimal("1"), guncel):
            continue
        for h in eski_haritalar:
            if b in h and abs(c - Decimal(str(h[b]))) <= Decimal("0.000001") * max(Decimal("1"), c):
                raise StokKartDegisti(
                    f"{kart_kod} stok kartının ana birimi «{ana}» olarak değiştirildi. "
                    "Satırın birim katsayısı eski; satırı yeniden seçin.")
