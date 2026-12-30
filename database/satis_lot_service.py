"""Satış faturası satırlarının lot tahsisleri.

Bir satış satırına birden fazla gerçek lot (``stok_lotlari.id``) bağlanır. Taslak tahsis stok
hareketi veya rezervasyon üretmez; düşüm yalnız onayda ``StokService.fatura_cikisi`` ile yapılır.

Satır isteği sözleşmesi:
- ``lot_secim="MANUEL"`` + ``lot_tahsisleri=[{"lot_id", "miktar", "birim"?}]``: açık seçim.
  ``birim`` verilmezse miktar stok kartının temel birimindedir.
- ``lot_secim="OTO"``: seçimi kaldırıp otomatik FIFO'ya dön.
- Alan hiç yoksa veya ``lot_koru=True`` ise kayıtlı seçim korunur.
- ``lot_satir_id``: düzenlenen faturadaki önceki satır kimliği.
"""

from __future__ import annotations

import logging
import sys
import weakref
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import (
    Column, DateTime, Integer, MetaData, Numeric, String, Table, UniqueConstraint,
    delete, func, insert, inspect, select, update,
)
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu

log = logging.getLogger(__name__)

MANUEL, OTO, IRSALIYE = "MANUEL", "OTO", "IRSALIYE"
TASLAK, UYGULANDI = "TASLAK", "UYGULANDI"
SIFIR = Decimal("0")
ADIM = Decimal("0.0001")
COKLU = "Çoklu Lot"
SEMA_SURUMU = 1

meta = MetaData()
# Kimlikler bilinçli olarak zincirleme silen FK değildir; lot izi kendiliğinden silinmez.
T = Table(
    "satis_lot_tahsisleri", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("fatura_id", Integer, nullable=False, index=True),
    Column("satir_id", Integer, nullable=False, index=True),
    Column("lot_id", Integer, nullable=False, index=True),
    Column("stok_id", Integer, nullable=False, index=True),
    Column("depo_id", Integer, nullable=False),
    Column("lot_no", String(100), nullable=False),
    Column("tur", String(10), nullable=False),
    Column("durum", String(12), nullable=False),
    Column("miktar", Numeric(18, 4), nullable=False),
    Column("belge_miktar", Numeric(18, 4), nullable=False),
    Column("belge_birim", String(20), nullable=False),
    Column("carpan", String(60), nullable=False),
    Column("hareket_id", Integer, index=True),
    Column("irsaliye_satiri_id", Integer),
    Column("birim_maliyet", Numeric(18, 4)),
    Column("kullanici_id", Integer),
    Column("kullanici", String(120)),
    Column("zaman", DateTime, nullable=False),
)
I = Table(
    "satis_lot_iadeleri", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("iade_no", String(50), nullable=False, index=True),
    Column("tahsis_id", Integer, nullable=False, index=True),
    Column("satir_id", Integer, nullable=False, index=True),
    Column("lot_id", Integer, nullable=False),
    Column("miktar", Numeric(18, 4), nullable=False),
)
R = Table(
    "satis_fatura_guncelleme_istekleri", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("istek", String(64), nullable=False),
    Column("fatura_id", Integer, nullable=False, index=True),
    Column("icerik_ozeti", String(64), nullable=False),
    Column("zaman", DateTime, nullable=False),
    UniqueConstraint("istek", name="uq_satis_guncelleme_istegi"),
)
_hazir: weakref.WeakSet = weakref.WeakSet()


class LotHatasi(ValueError):
    """Lot seçimi düzeltme gerektiriyor; ``satir`` 0 tabanlı satır sırasıdır."""

    def __init__(self, mesaj, satir=None):
        super().__init__(mesaj)
        self.satir = satir


class FaturaCakismasi(ValueError):
    def __init__(self, mesaj, fatura_id=None):
        super().__init__(mesaj)
        self.fatura_id = fatura_id


# ------------------------------------------------------------------ şema
def schema_hazirla(motor) -> None:
    """Yalnız yeni tablolar eklenir; mevcut fatura, lot ve hareket kayıtlarına dokunulmaz."""
    if motor is None or motor in _hazir:
        return
    from database.modul_sema import surum_uygula

    def _gecis(e):
        if e.dialect.name == "postgresql":
            from sqlalchemy import text

            with e.begin() as conn:
                conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('cin_ek_sema'))"))
                meta.create_all(conn, checkfirst=True)
            return
        meta.create_all(e, checkfirst=True)

    from sqlalchemy.exc import IntegrityError

    try:
        surum_uygula(motor, "satis_lot", SEMA_SURUMU, _gecis)
    except IntegrityError:
        # Eşzamanlı açılan başka istemci aynı sürümü kaydetti.
        surum_uygula(motor, "satis_lot", SEMA_SURUMU, _gecis)
    insp = inspect(motor)
    if not all(insp.has_table(t.name) for t in (T, I, R)):
        _gecis(motor)
    _hazir.add(motor)


def _aktif_motor():
    from database import database as db

    return getattr(db.company_db, "_engine", None) or getattr(db, "engine", None)


def sema_dene(zorunlu=False) -> None:
    """İşlem başlamadan önce çağrılır."""
    from database import ortak_islem

    motor = _aktif_motor()
    if motor is None or motor in _hazir or ortak_islem.aktif.get() is not None:
        return
    try:
        schema_hazirla(motor)
    except Exception:
        if zorunlu:
            raise
        log.exception("Lot tahsis şeması hazırlanamadı")


def _var(session) -> bool:
    bind = session.get_bind()
    motor = getattr(bind, "engine", bind)
    try:
        if motor in _hazir:
            return True
    except TypeError:
        motor = None
    onbellek = session.info.get("_satis_lot_tablosu")
    if onbellek is None:
        onbellek = inspect(session.connection()).has_table(T.name)
        session.info["_satis_lot_tablosu"] = onbellek
        if onbellek and motor is not None:
            _hazir.add(motor)
    return bool(onbellek)


# ------------------------------------------------------------------ yardımcılar
def _d(v) -> Decimal:
    return Decimal(str(v if v is not None else 0))


def q(v) -> Decimal:
    return _d(v).quantize(ADIM, rounding=ROUND_HALF_UP)


def metin(v) -> str:
    d = _d(v)
    s = f"{d:f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return (s or "0").replace(".", ",")


def miktar_coz(v, alan="Lot miktarı") -> Decimal:
    """Sonlu, pozitif ve en çok 4 ondalıklı miktar. Türkçe virgül kabul edilir."""
    if v is None or isinstance(v, bool):
        raise LotHatasi(f"{alan} girilmelidir.")
    try:
        if isinstance(v, (Decimal, int, float)):
            d = Decimal(str(v))
        else:
            s = str(v).strip()
            if not s:
                raise LotHatasi(f"{alan} girilmelidir.")
            if "," in s:
                if s.count(",") > 1:
                    raise InvalidOperation
                s = s.replace(".", "").replace(",", ".")
            d = Decimal(s)
    except (InvalidOperation, ValueError) as exc:
        if isinstance(exc, LotHatasi):
            raise
        raise LotHatasi(f"{alan} geçerli bir sayı olmalıdır: {v}") from None
    if not d.is_finite():
        raise LotHatasi(f"{alan} geçerli bir sayı olmalıdır.")
    if d <= 0:
        raise LotHatasi(f"{alan} sıfırdan büyük olmalıdır.")
    if d >= Decimal("1e13"):
        raise LotHatasi(f"{alan} çok büyük.")
    if d != d.quantize(ADIM):
        raise LotHatasi(f"{alan} en fazla 4 ondalık basamak içerebilir.")
    return d.quantize(ADIM)


def _kimlik(v, alan="Lot"):
    if isinstance(v, bool) or v in (None, ""):
        raise LotHatasi(f"{alan} listeden seçilmelidir.")
    try:
        i = int(v)
    except (TypeError, ValueError):
        raise LotHatasi(f"{alan} listeden seçilmelidir.") from None
    if i <= 0 or (isinstance(v, float) and v != i):
        raise LotHatasi(f"{alan} listeden seçilmelidir.")
    return i


def _birim_esit(a, b) -> bool:
    from database.stok_service import birim_anahtari

    return birim_anahtari(a or "Adet") == birim_anahtari(b or "Adet")


def _aktor():
    from database.session_manager import oturum

    return getattr(oturum, "user_id", None), (
        getattr(oturum, "ad_soyad", None) or getattr(oturum, "kullanici_adi", None) or "")[:120]


def firma_kimligi():
    from database.database import company_db

    return getattr(company_db, "_company_id", None)


def _depo_denetle(depo, ad=None):
    from database.konsinye_service import KonsinyeService

    if depo is None:
        raise LotHatasi(f"{ad or ''} deposu bulunamadı.".strip())
    if KonsinyeService.sanal_depo_mu(depo.ad):
        raise LotHatasi(f"{depo.ad} konsinye deposudur; buradaki lotlar doğrudan satışa seçilemez.")
    if getattr(depo, "aktif", True) is False:
        raise LotHatasi(f"{depo.ad} deposu pasif; bu depodan lot seçilemez.")
    ortak = sys.modules.get("mobil.ortak")
    if ortak is not None and not ortak.depo_izinli(depo.id):
        raise LotHatasi(f"{depo.ad} deposu için yetkiniz yok.")
    return depo


def _depo(session, ad):
    return _depo_denetle(session.scalar(select(Depo).where(Depo.ad == (ad or "").strip())), ad)


def _kartlar(session, kodlar) -> dict:
    kodlar = sorted({(k or "").strip() for k in kodlar if (k or "").strip()})
    if not kodlar:
        return {}
    return {k.stok_kodu: k for k in session.scalars(
        select(StokKarti).where(StokKarti.stok_kodu.in_(kodlar)).options(selectinload(StokKarti.birimler)))}


def _kart_denetle(kart, kod):
    if kart is None:
        raise LotHatasi(f"{kod}: stok kartı bulunamadı.")
    if getattr(kart, "is_deleted", False) or getattr(kart, "aktif", True) is False:
        raise LotHatasi(f"{kod}: stok kartı pasif veya silinmiş.")
    return kart


def _donem_denetle(session, tarih):
    from database.muhasebe_service import kapali_donem_zorunlu_degil

    kapali_donem_zorunlu_degil(session, tarih, "Fatura")


def _rows(session, *kosul) -> list[dict]:
    return [dict(r) for r in session.execute(select(T).where(*kosul).order_by(T.c.id)).mappings()]


def _grupla(rows) -> dict[int, list[dict]]:
    sonuc: dict[int, list[dict]] = {}
    for r in rows:
        sonuc.setdefault(int(r["satir_id"]), []).append(r)
    return sonuc


def tahsisler(session, fatura_id) -> dict[int, list[dict]]:
    if not fatura_id or not _var(session):
        return {}
    return _grupla(_rows(session, T.c.fatura_id == int(fatura_id)))


def manuel_var(session, fatura_id) -> bool:
    if not fatura_id or not _var(session):
        return False
    return session.execute(select(T.c.id).where(
        T.c.fatura_id == int(fatura_id), T.c.tur == MANUEL).limit(1)).first() is not None


def manuel_istek_mi(satir_verileri) -> bool:
    return any(isinstance(v, dict) and (v.get("lot_secim") == MANUEL or v.get("lot_tahsisleri"))
               for v in (satir_verileri or []))


def etiket(liste) -> str:
    liste = list(liste or [])
    if not liste:
        return ""
    return str(liste[0].get("lot_no") or "") if len(liste) == 1 else COKLU


def _cikis_metni(parcalar) -> str:
    s = ", ".join(f"{no}:{_d(m).normalize():f}" for no, m in parcalar)
    return s if len(s) <= 100 else f"{COKLU} ({len(parcalar)} lot)"


# ------------------------------------------------------------------ uygunluk
def _hareketler(session, lot_idler) -> dict[int, list]:
    if not lot_idler:
        return {}
    sonuc: dict[int, list] = {}
    for r in session.execute(
        select(StokHareketi.lot_id, StokHareketi.tarih, StokHareketi.hareket_turu,
               StokHareketi.miktar, StokHareketi.belge_no)
        .where(StokHareketi.lot_id.in_(list(lot_idler)))
        .order_by(StokHareketi.tarih, StokHareketi.id)
    ):
        sonuc.setdefault(int(r[0]), []).append(r)
    return sonuc


def uygunluk(lot, hareketler, tarih) -> dict:
    """Fatura tarihinde ve sonrasındaki her günde lotu eksiye düşürmeden kullanılabilecek miktar."""
    from database.stok_service import CIKIS_HAREKETLERI, GIRIS_HAREKETLERI

    guncel = q(lot.kalan_miktar)
    gunler: dict[date, Decimal] = {}
    kaynak = ""
    net = SIFIR
    for _lid, gun, tur, m, bno in hareketler or ():
        if tur in GIRIS_HAREKETLERI:
            isaret = q(m)
            kaynak = kaynak or (bno or "")
        elif tur in CIKIS_HAREKETLERI:
            isaret = -q(m)
        else:
            continue
        net += isaret
        gunler[gun] = gunler.get(gun, SIFIR) + isaret
    uyumsuz = bool(gunler) and net != guncel
    kullanilabilir = max(SIFIR, guncel)
    neden = ""
    if tarih is not None and lot.giris_tarihi and lot.giris_tarihi > tarih:
        kullanilabilir = SIFIR
        neden = f"Lot girişi {lot.giris_tarihi:%d.%m.%Y}, fatura tarihinden sonra"
    elif tarih is not None:
        sonraki = sorted(g for g in gunler if g > tarih)
        if sonraki:
            bakiye = guncel - sum((gunler[g] for g in sonraki), SIFIR)
            en_az = bakiye
            for g in sonraki:
                bakiye += gunler[g]
                en_az = min(en_az, bakiye)
            en_az = max(SIFIR, en_az)
            if en_az < kullanilabilir:
                kullanilabilir = en_az
                neden = f"{tarih:%d.%m.%Y} tarihi ve sonraki hareketlere göre {metin(en_az)}"
    if guncel <= 0 and not neden:
        neden = "Lot tükenmiş"
    return {"fiziksel": guncel, "kullanilabilir": kullanilabilir, "neden": neden,
            "kaynak": kaynak, "uyumsuz": uyumsuz, "hareket_bakiyesi": net}


def _lot_denetle(lot, kart, depo):
    from database.konsinye_service import KonsinyeService

    if lot is None:
        raise LotHatasi(f"{kart.stok_kodu}: seçilen lot bu firmada bulunamadı veya silinmiş.")
    if int(lot.stok_id) != int(kart.id):
        raise LotHatasi(f"{kart.stok_kodu}: seçilen lot başka bir ürüne ait.")
    if int(lot.depo_id) != int(depo.id):
        raise LotHatasi(f"{kart.stok_kodu}: {lot.lot_no} lotu {depo.ad} deposunda değil.")
    if not KonsinyeService.lot_firma_mulkiyeti_mi(lot):
        raise LotHatasi(
            f"{kart.stok_kodu}: {lot.lot_no} lotu firma malı değil. "
            "Alınan konsinye için Kaynak Seç'i kullanın.")


def _talep_denetle(lotlar, talep, tarih, hareketler, sira=None):
    for lid in sorted(talep):
        lot = lotlar[lid]
        u = uygunluk(lot, hareketler.get(lid), tarih)
        if talep[lid] > u["kullanilabilir"]:
            ek = f" ({u['neden']})" if u["neden"] else ""
            raise LotHatasi(
                f"{lot.lot_no} lotunda yetersiz stok: kullanılabilir {metin(u['kullanilabilir'])}{ek}, "
                f"bu faturada istenen {metin(talep[lid])}.\n"
                "Başka lottan otomatik düşülmedi. Miktarı düzeltin, başka lot ekleyin "
                "veya Lot Seç penceresinden otomatik seçime dönün.",
                (sira or {}).get(lid))


def dagit(kart, satir_miktar, satir_birim, carpan, hedef, istekler) -> list[tuple[int, Decimal]]:
    """İstekleri temel birime çevirir; toplam hedefe 4 ondalıkta tam eşit olmalıdır."""
    from database.stok_service import StokService

    temel_birim = kart.birim or "Adet"
    if not isinstance(istekler, (list, tuple)) or not istekler:
        raise LotHatasi(f"{kart.stok_kodu}: manuel lot seçimi için en az bir lot ve miktar gerekir.")
    parcalar = []
    gorulen = set()
    for t in istekler:
        if not isinstance(t, dict):
            raise LotHatasi(f"{kart.stok_kodu}: geçersiz lot dağılımı.")
        lid = _kimlik(t.get("lot_id"))
        if lid in gorulen:
            raise LotHatasi(f"{kart.stok_kodu}: aynı lot bir satırda iki kez seçilemez.")
        gorulen.add(lid)
        firma = t.get("firma_id")
        if firma not in (None, "") and str(firma) != str(firma_kimligi()):
            raise LotHatasi(f"{kart.stok_kodu}: seçilen lot başka bir firmaya ait.")
        m = miktar_coz(t.get("miktar"))
        birim = (t.get("birim") or temel_birim).strip()
        if _birim_esit(birim, temel_birim):
            parcalar.append((lid, m, None))
        elif _birim_esit(birim, satir_birim):
            parcalar.append((lid, q(m * carpan), m))
        else:
            StokService.birim_carpani_kesin(kart, birim)  # tanımsız birim hatası
            raise LotHatasi(f"{kart.stok_kodu}: lot miktarı {satir_birim} veya {temel_birim} biriminde girilmelidir.")
    if all(b is not None for _, _, b in parcalar):
        belge_top = sum((b for _, _, b in parcalar), SIFIR)
        tam = q(_d(satir_miktar) * carpan)
        if hedef == tam and belge_top != q(satir_miktar):
            raise LotHatasi(
                f"{kart.stok_kodu}: lot dağılımı {metin(belge_top)} {satir_birim}, "
                f"satır miktarı {metin(satir_miktar)} {satir_birim}. Toplamlar eşit olmalıdır.")
        if hedef == tam:
            # Yalnız dönüşüm yuvarlaması son paya yansır.
            fark = hedef - sum((m for _, m, _ in parcalar), SIFIR)
            if abs(fark) <= ADIM * len(parcalar):
                lid, m, b = parcalar[-1]
                parcalar[-1] = (lid, m + fark, b)
    sonuc = [(lid, m) for lid, m, _ in parcalar]
    if any(m <= 0 for _, m in sonuc):
        raise LotHatasi(f"{kart.stok_kodu}: lot miktarı temel birimde çok küçük.")
    toplam = sum((m for _, m in sonuc), SIFIR)
    if toplam != hedef:
        raise LotHatasi(
            f"{kart.stok_kodu}: lot dağılımı {metin(toplam)} {temel_birim}, "
            f"bu satırdan çıkacak miktar {metin(hedef)} {temel_birim}. Lot Seç ile dağılımı düzeltin.")
    return sonuc


# ------------------------------------------------------------------ kayıt
def on_hazirlik(veriler, satir_verileri) -> None:
    zorunlu = manuel_istek_mi(satir_verileri) or bool(veriler.get("_guncelleme_kimligi"))
    if zorunlu or any(isinstance(v, dict) and v.get("irsaliye_satiri_id") for v in satir_verileri or []):
        sema_dene(zorunlu)


def anlik(session, fatura) -> dict:
    """Satırlar yeniden yazılmadan önce mevcut durum."""
    harita = tahsisler(session, fatura.id)
    return {
        "depo": fatura.depo, "tarih": fatura.fatura_tarihi, "harita": harita,
        "satirlar": {int(s.id): {"kod": (s.urun_kodu or "").strip(), "birim": s.birim or "Adet",
                                 "miktar": q(s.miktar), "irs": s.irsaliye_satiri_id}
                     for s in fatura.satirlar},
    }


def _niyet(veri):
    mod = veri.get("lot_secim")
    liste = veri.get("lot_tahsisleri")
    if mod in (None, ""):
        if liste:
            raise LotHatasi(f"{veri.get('urun_kodu')}: lot dağılımı için seçim türü belirtilmemiş.")
        return None
    if mod == OTO:
        if liste:
            raise LotHatasi(f"{veri.get('urun_kodu')}: otomatik seçimle birlikte lot dağılımı gönderilemez.")
        return OTO
    if mod != MANUEL:
        raise LotHatasi(f"{veri.get('urun_kodu')}: geçersiz lot seçim türü.")
    if not liste:
        raise LotHatasi(f"{veri.get('urun_kodu')}: manuel lot seçimi için lot ve miktar eksik.")
    return MANUEL


def _eslestir(onceki, ciftler, kimlikli) -> dict[int, int]:
    """Yeni satır sırası → önceki satır kimliği."""
    eski = onceki["satirlar"] if onceki else {}
    harita = onceki["harita"] if onceki else {}
    eslesme, kullanilan = {}, set()
    for i, (_s, v) in enumerate(ciftler):
        sid = v.get("lot_satir_id")
        if sid in (None, ""):
            continue
        sid = _kimlik(sid, "Satır")
        if sid not in eski or sid in kullanilan:
            raise LotHatasi("Satır kimliği bu faturaya ait değil veya tekrar kullanılmış. "
                            "Faturayı yeniden açın.", i)
        kullanilan.add(sid)
        eslesme[i] = sid
    if kimlikli:
        return eslesme
    # Eski istemci: satır kimliği göndermez. Kayıtlı seçim sessizce silinmez.
    bekleyen = [sid for sid in sorted(eski) if sid not in kullanilan and harita.get(sid)]
    for sid in bekleyen:
        e = eski[sid]
        manuel = harita[sid][0]["tur"] == MANUEL
        adaylar = [i for i, (s, _v) in enumerate(ciftler)
                   if i not in eslesme and (s.urun_kodu or "").strip() == e["kod"]
                   and _birim_esit(s.birim, e["birim"]) and q(s.miktar) == e["miktar"]]
        if not adaylar and manuel:
            adaylar = [i for i, (s, _v) in enumerate(ciftler)
                       if i not in eslesme and (s.urun_kodu or "").strip() == e["kod"]]
            if len(adaylar) != 1:
                raise LotHatasi(
                    f"{e['kod']}: bu faturada kayıtlı manuel lot seçimi var ve satır eşleştirilemedi. "
                    "Seçim silinmedi; faturayı güncel masaüstü programında düzenleyin.")
        if adaylar:
            eslesme[adaylar[0]] = sid
    return eslesme


def _iz(harita, kodlar) -> dict:
    return {"satirlar": [
        {"satir_id": sid, "urun": kodlar.get(sid, ""),
         "lotlar": [{"lot_id": t["lot_id"], "lot_no": t["lot_no"], "miktar": f"{q(t['miktar'])}"} for t in liste]}
        for sid, liste in harita.items() if liste and liste[0]["tur"] == MANUEL]}


def _iz_ozet(iz):
    return sorted((s["urun"], tuple(sorted((t["lot_id"], t["miktar"]) for t in s["lotlar"])))
                  for s in iz["satirlar"])


def _irsaliye_cikmis(session, fatura, satir):
    if not getattr(satir, "irsaliye_satiri_id", None):
        return None
    from database.satis_faturasi_service import SatisFaturasiService
    from database.satis_irsaliyesi_service import stok_cikis_gerekli

    ir = SatisFaturasiService._satir_irsaliyesi(session, fatura, satir)
    return ir if ir is not None and not stok_cikis_gerekli(ir) else None


def _ekle(session, fatura, satir, lot, tur, durum, miktar, carpan, **ek):
    uid, ad = _aktor()
    session.execute(insert(T).values(
        fatura_id=int(fatura.id), satir_id=int(satir.id), lot_id=int(lot.id), stok_id=int(lot.stok_id),
        depo_id=int(lot.depo_id), lot_no=(lot.lot_no or "")[:100], tur=tur, durum=durum, miktar=q(miktar),
        belge_miktar=q(satir.miktar), belge_birim=(satir.birim or "Adet")[:20], carpan=str(carpan)[:60],
        kullanici_id=uid, kullanici=ad, zaman=datetime.now(), **ek))


def _satira_yaz(satir, liste):
    satir.lot_no = etiket(liste)[:100]
    satir.lot_cikisi = _cikis_metni([(t["lot_no"], t["miktar"]) for t in liste])
    satir.birim_carpani = Decimal(liste[0]["carpan"])


def kaydet(session, fatura, ciftler, onceki=None, *, kimlikli=False):
    """Taslak tahsisleri aynı işlemde yazar. Değişiklik varsa (eski, yeni) denetim izi döner."""
    from database import konsinye_satis_service as kss
    from database.stok_service import StokService

    niyetler = []
    for i, (_s, v) in enumerate(ciftler):
        try:
            niyetler.append(_niyet(v))
        except LotHatasi as exc:
            exc.satir = i
            raise
    harita = onceki["harita"] if onceki else {}
    if not harita and MANUEL not in niyetler:
        if not onceki and any(v.get("lot_satir_id") for _s, v in ciftler):
            raise LotHatasi("Yeni faturaya başka faturanın satır kimliği taşınamaz.")
        return None
    if not _var(session):
        raise LotHatasi("Lot tahsis tablosu hazır değil. Programı yeniden açın.")
    if any(t["durum"] == UYGULANDI for liste in harita.values() for t in liste):
        raise LotHatasi("Uygulanmış lot tahsisi değiştirilemez. Önce onayı kaldırın.")

    eslesme = _eslestir(onceki, ciftler, kimlikli)
    eski_satir = onceki["satirlar"] if onceki else {}
    eski_iz = _iz(harita, {sid: e["kod"] for sid, e in eski_satir.items()})
    konsinye = kss.satis_tahsisleri(session, fatura.id)
    kartlar = _kartlar(session, [s.urun_kodu for s, _v in ciftler])
    ayni_baslik = bool(onceki) and onceki["depo"] == fatura.depo and onceki["tarih"] == fatura.fatura_tarihi

    plan = []  # (i, satir, kart, carpan, dagilim, korunan)
    korunan_oto = []
    depo = None
    for i, (satir, v) in enumerate(ciftler):
        try:
            kod = (satir.urun_kodu or "").strip()
            sid = eslesme.get(i)
            e = eski_satir.get(sid)
            eski = harita.get(sid, [])
            eski_manuel = bool(eski) and eski[0]["tur"] == MANUEL
            niyet = niyetler[i]
            ayni_urun = bool(e) and e["kod"] == kod and _birim_esit(e["birim"], satir.birim)
            ayni_satir = ayni_urun and e["miktar"] == q(satir.miktar)
            k_top = sum((q(t.miktar) for t in konsinye.get(int(satir.id), ())), SIFIR)

            if niyet is None and not eski_manuel:
                if eski and eski[0]["tur"] == OTO and ayni_satir and ayni_baslik and not k_top:
                    korunan_oto.append((satir, eski))
                continue
            if niyet == OTO:
                if eski_manuel or v.get("lot_temizle"):
                    satir.lot_no = None
                    satir.lot_cikisi = None
                elif eski and eski[0]["tur"] == OTO and ayni_satir and ayni_baslik and not k_top:
                    korunan_oto.append((satir, eski))
                continue

            if getattr(satir, "hizmet_satiri", False) or getattr(satir, "hizmet_id", None):
                raise LotHatasi(f"{kod}: hizmet satırına lot seçilemez.")
            if getattr(satir, "konsinye_teslim_satiri_id", None):
                raise LotHatasi(f"{kod}: verilen konsinye satırının lotu konsinye belgesinden gelir.")
            ir = _irsaliye_cikmis(session, fatura, satir)
            if ir is not None:
                raise LotHatasi(
                    f"{kod}: stok {ir.irsaliye_no} irsaliyesiyle çıkmış. Lot değişikliği için "
                    "irsaliyede Sevki Geri Al yapıp irsaliyeyi düzeltin.")
            if niyet is None and not ayni_urun:
                raise LotHatasi(f"{kod}: ürün veya birim değişti. Lotu yeniden seçin ya da otomatik seçime dönün.")
            kart = _kart_denetle(kartlar.get(kod), kod)
            if depo is None:
                depo = _depo(session, fatura.depo or "ANA DEPO")
            if eski_manuel and ayni_urun and not v.get("lot_carpan_yenile"):
                carpan = Decimal(eski[0]["carpan"])
            else:
                carpan = Decimal(str(StokService.birim_carpani_kesin(kart, satir.birim or kart.birim or "Adet")))
            hedef = q(q(satir.miktar) * carpan) - k_top
            if hedef <= 0:
                raise LotHatasi(f"{kod}: satırın tamamı konsinyeden karşılanıyor; kendi stok lotu seçilemez.")
            if niyet is None:
                istekler = [{"lot_id": t["lot_id"], "miktar": q(t["miktar"])} for t in eski]
            else:
                istekler = v.get("lot_tahsisleri")
                gecerli = {int(t["id"]): int(t["lot_id"]) for t in eski} if eski_manuel else {}
                for t in istekler if isinstance(istekler, (list, tuple)) else ():
                    if isinstance(t, dict) and t.get("tahsis_id") not in (None, ""):
                        tid = _kimlik(t["tahsis_id"], "Tahsis")
                        if gecerli.get(tid) != _kimlik(t.get("lot_id")):
                            raise LotHatasi(f"{kod}: lot tahsisi bu fatura satırına ait değil.")
            dagilim = dagit(kart, satir.miktar, satir.birim, carpan, hedef, istekler)
            ayni = (eski_manuel and ayni_satir and ayni_baslik
                    and sorted(dagilim) == sorted((int(t["lot_id"]), q(t["miktar"])) for t in eski)
                    and all(int(t["depo_id"]) == int(depo.id) for t in eski))
            plan.append((i, satir, kart, carpan, dagilim, eski if ayni else None))
        except LotHatasi as exc:
            exc.satir = i
            raise

    lot_idler = sorted({lid for p in plan for lid, _m in p[4]})
    lotlar = {int(l.id): l for l in session.scalars(
        select(StokLotu).where(StokLotu.id.in_(lot_idler)))} if lot_idler else {}
    degisen = [p for p in plan if p[5] is None]
    if degisen:
        _donem_denetle(session, fatura.fatura_tarihi)
        talep, sira = {}, {}
        degisen_lotlar = {lid for p in degisen for lid, _m in p[4]}
        for i, _s, kart, _c, dagilim, _k in plan:
            for lid, m in dagilim:
                if lid not in degisen_lotlar:
                    continue
                try:
                    _lot_denetle(lotlar.get(lid), kart, depo)
                except LotHatasi as exc:
                    exc.satir = i
                    raise
                talep[lid] = talep.get(lid, SIFIR) + m
                sira[lid] = i
        _talep_denetle(lotlar, talep, fatura.fatura_tarihi, _hareketler(session, list(talep)), sira)

    tutulan = set()
    for satir, eski in korunan_oto + [(p[1], p[5]) for p in plan if p[5]]:
        idler = [int(t["id"]) for t in eski]
        tutulan.update(idler)
        session.execute(update(T).where(T.c.id.in_(idler)).values(satir_id=int(satir.id)))
        if eski[0]["tur"] == MANUEL:
            _satira_yaz(satir, eski)
    silinecek = [int(t["id"]) for liste in harita.values() for t in liste if int(t["id"]) not in tutulan]
    if silinecek:
        session.execute(delete(T).where(T.c.id.in_(silinecek)))
    for _i, satir, _kart, carpan, dagilim, _k in degisen:
        liste = []
        for lid, m in dagilim:
            _ekle(session, fatura, satir, lotlar[lid], MANUEL, TASLAK, m, carpan)
            liste.append({"lot_no": lotlar[lid].lot_no, "miktar": m, "carpan": str(carpan)})
        _satira_yaz(satir, liste)
    session.flush()
    yeni_iz = _iz(tahsisler(session, fatura.id), {int(s.id): s.urun_kodu for s, _v in ciftler})
    return (eski_iz, yeni_iz) if _iz_ozet(eski_iz) != _iz_ozet(yeni_iz) else None


def denetim_yaz(fatura_id, fatura_no, iz):
    if not iz:
        return
    from database.user_audit import audit_document

    audit_document("FATURA_LOT_DEGISTI", modul="satis_faturasi", kayit_id=str(fatura_id),
                   belge_no=fatura_no, eski=iz[0], yeni=iz[1], aciklama="Satış lot tahsisi değişti")


# ------------------------------------------------------------------ güncelleme isteği
def istek_ozeti(veriler, satirlar, ek=None) -> str:
    from database.fatura_no_service import _ozet

    return _ozet(veriler, satirlar, ek)


def istek_kontrol(session, fatura_id, istek, ozet) -> bool:
    """Aynı güncelleme isteği daha önce işlendiyse True; farklı içerikte çakışma."""
    if not istek:
        return False
    if len(str(istek)) > 64:
        raise ValueError("Geçersiz güncelleme isteği kimliği.")
    if not _var(session):
        raise ValueError("Güncelleme isteği tablosu hazır değil. Programı yeniden açın.")
    r = session.execute(select(R).where(R.c.istek == str(istek))).mappings().first()
    if r is None:
        return False
    if int(r["fatura_id"]) != int(fatura_id) or r["icerik_ozeti"] != ozet:
        raise FaturaCakismasi(
            "Bu kayıt isteği daha önce farklı içerikle kaydedilmiş. Değişiklik uygulanmadı; "
            "güncel faturayı kontrol edin.", int(r["fatura_id"]))
    return True


def istek_yaz(session, fatura_id, istek, ozet):
    if istek:
        session.execute(insert(R).values(istek=str(istek), fatura_id=int(fatura_id),
                                         icerik_ozeti=ozet, zaman=datetime.now()))


def istek_sonucu(istek):
    with get_session() as s:
        if not istek or not _var(s):
            return None
        return s.execute(select(R.c.fatura_id).where(R.c.istek == str(istek))).scalar()


def cakisma(fatura) -> FaturaCakismasi:
    kim = getattr(fatura, "updated_by_full_name", None) or getattr(fatura, "created_by_full_name", None)
    ne = getattr(fatura, "updated_at", None)
    ek = ""
    if kim:
        ek = f" Son değiştiren: {kim}" + (f" ({ne:%d.%m.%Y %H:%M})." if ne else ".")
    return FaturaCakismasi(
        "Bu fatura başka bir ekranda veya kullanıcıda değiştirilmiş." + ek +
        " Listeyi yenileyip faturayı tekrar açın.", int(fatura.id))


# ------------------------------------------------------------------ onay
def onay_hazirla(session, fatura, konsinye=None) -> dict[int, list[dict]]:
    """Lotları sabit sırayla kilitler ve manuel tahsisleri güncel bakiyeyle doğrular."""
    harita = tahsisler(session, fatura.id)
    manuel = {sid: l for sid, l in harita.items() if l[0]["tur"] == MANUEL}
    if not manuel:
        return harita
    _donem_denetle(session, fatura.fatura_tarihi)
    depo = _depo(session, fatura.depo)
    satirlar = {int(s.id): (i, s) for i, s in enumerate(fatura.satirlar)}
    kartlar = _kartlar(session, [satirlar[sid][1].urun_kodu for sid in manuel if sid in satirlar])
    stok_idler = sorted({int(k.id) for k in kartlar.values()})
    session.flush()
    sorgu = (select(StokLotu).where(StokLotu.stok_id.in_(stok_idler), StokLotu.depo_id == depo.id)
             .order_by(StokLotu.id))
    if session.get_bind().dialect.name == "postgresql":
        sorgu = sorgu.with_for_update()
    lotlar = {int(l.id): l for l in session.scalars(sorgu.execution_options(populate_existing=True))}
    eksik = [int(t["lot_id"]) for l in manuel.values() for t in l if int(t["lot_id"]) not in lotlar]
    if eksik:
        lotlar.update({int(l.id): l for l in session.scalars(select(StokLotu).where(StokLotu.id.in_(eksik)))})
    talep, sira = {}, {}
    for sid, liste in manuel.items():
        if sid not in satirlar:
            raise LotHatasi("Lot tahsisi fatura satırıyla eşleşmiyor.")
        i, satir = satirlar[sid]
        try:
            kart = _kart_denetle(kartlar.get((satir.urun_kodu or "").strip()), satir.urun_kodu)
            if _irsaliye_cikmis(session, fatura, satir) is not None:
                raise LotHatasi(f"{satir.urun_kodu}: stok irsaliyeyle çıkmış; manuel lot seçimini kaldırın.")
            k_top = sum((q(t.miktar) for t in (konsinye or {}).get(sid, ())), SIFIR)
            hedef = q(q(satir.miktar) * Decimal(liste[0]["carpan"])) - k_top
            if sum((q(t["miktar"]) for t in liste), SIFIR) != hedef:
                raise LotHatasi(f"{satir.urun_kodu}: lot dağılımı satır miktarıyla uyuşmuyor.")
            for t in liste:
                if t["durum"] != TASLAK:
                    raise LotHatasi(f"{satir.urun_kodu}: lot tahsisi zaten uygulanmış.")
                lid = int(t["lot_id"])
                _lot_denetle(lotlar.get(lid), kart, depo)
                talep[lid] = talep.get(lid, SIFIR) + q(t["miktar"])
                sira[lid] = i
        except LotHatasi as exc:
            exc.satir = i
            raise
    _talep_denetle(lotlar, talep, fatura.fatura_tarihi, _hareketler(session, list(talep)), sira)
    return harita


def kayitli_carpan(liste):
    return Decimal(liste[0]["carpan"]) if liste and liste[0]["tur"] == MANUEL else None


def kesin_dagilim(liste):
    if liste and liste[0]["tur"] == MANUEL:
        return [(int(t["lot_id"]), q(t["miktar"])) for t in liste]
    return None


def onceki_oto(session, fatura, satir, liste, stok_miktar, carpan):
    """Değişmeyen otomatik satır yeniden onaylanırken önceki gerçek lotları kullanır."""
    from database.konsinye_service import KonsinyeService

    if not liste or liste[0]["tur"] != OTO:
        return None
    dagilim = [(int(t["lot_id"]), q(t["miktar"])) for t in liste]
    if (q(liste[0]["belge_miktar"]) != q(satir.miktar) or Decimal(liste[0]["carpan"]) != _d(carpan)
            or sum((m for _, m in dagilim), SIFIR) != _d(stok_miktar)):
        return None
    depo_id = session.scalar(select(Depo.id).where(Depo.ad == fatura.depo))
    session.flush()
    sorgu = select(StokLotu).where(StokLotu.id.in_([l for l, _ in dagilim])).order_by(StokLotu.id)
    if session.get_bind().dialect.name == "postgresql":
        sorgu = sorgu.with_for_update()
    lotlar = {int(l.id): l for l in session.scalars(sorgu.execution_options(populate_existing=True))}
    for lid, m in dagilim:
        lot = lotlar.get(lid)
        if (lot is None or lot.depo_id != depo_id or int(lot.stok_id) != int(liste[0]["stok_id"])
                or not KonsinyeService.lot_firma_mulkiyeti_mi(lot) or _d(lot.kalan_miktar) < m):
            return None
    return dagilim


def cikisi_bagla(session, fatura, satir, liste, sonuc, carpan):
    """Gerçek stok hareketlerini satırın tahsislerine bağlar."""
    parcalar = sonuc.get("parcalar") or []
    if liste and liste[0]["tur"] == MANUEL:
        session.flush()
        harita = {int(h.lot_id): h for h in parcalar}
        for t in liste:
            h = harita.get(int(t["lot_id"]))
            if h is None or q(h.miktar) != q(t["miktar"]):
                raise LotHatasi(f"{satir.urun_kodu}: stok çıkışı lot tahsisiyle eşleşmedi.")
            session.execute(update(T).where(T.c.id == t["id"]).values(
                durum=UYGULANDI, hareket_id=int(h.id), birim_maliyet=q(h.birim_maliyet)))
        return
    if not _var(session):
        return
    if liste:
        session.execute(delete(T).where(T.c.satir_id == int(satir.id)))
    if not parcalar or _d(sonuc.get("eksi_miktar")) > 0:
        return
    session.flush()
    uid, ad = _aktor()
    nolar = sonuc.get("lot_nolari") or {}
    simdi = datetime.now()
    session.execute(insert(T), [dict(
        fatura_id=int(fatura.id), satir_id=int(satir.id), lot_id=int(h.lot_id), stok_id=int(h.stok_id),
        depo_id=int(h.depo_id), lot_no=(nolar.get(int(h.lot_id)) or "")[:100], tur=OTO, durum=UYGULANDI,
        miktar=q(h.miktar), belge_miktar=q(satir.miktar), belge_birim=(satir.birim or "Adet")[:20],
        carpan=str(carpan)[:60], hareket_id=int(h.id), birim_maliyet=q(h.birim_maliyet),
        kullanici_id=uid, kullanici=ad, zaman=simdi) for h in parcalar])


def irsaliye_paylari(session, fatura, satir, ir, *, ayrilan=None):
    """İrsaliye çıkışından bu satıra düşen, başka faturada kullanılmamış lot payları."""
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
    from database.models.satis_irsaliyesi import SatisIrsaliyesiSatiri
    from database.satis_irsaliyesi_service import SatisIrsaliyesiService

    kod = (satir.urun_kodu or "").strip()
    kart = _kartlar(session, [kod]).get(kod)
    kaynak = session.get(SatisIrsaliyesiSatiri, int(satir.irsaliye_satiri_id))
    if kart is None or kaynak is None or (kaynak.urun_kodu or "").strip() != kod:
        return [], Decimal("1")
    try:
        hedef = q(SatisIrsaliyesiService._temel_miktar(session, kod, satir.miktar, kaynak.birim))
        kaynak_top = q(SatisIrsaliyesiService._temel_miktar(session, kod, kaynak.miktar, kaynak.birim))
    except ValueError:
        return [], Decimal("1")
    from database.stok_service import StokService

    carpan = _d(StokService.birim_carpani_kesin(kart, kaynak.birim or kart.birim))
    hareketler = session.execute(
        select(StokHareketi, StokLotu).join(StokLotu, StokLotu.id == StokHareketi.lot_id)
        .where(StokHareketi.belge_no == ir.irsaliye_no, StokHareketi.hareket_turu == "İRSALİYE ÇIKIŞ",
               StokHareketi.stok_id == kart.id).order_by(StokHareketi.id)).all()
    if not hareketler:
        return [], carpan
    kullanilan = dict(ayrilan or {})
    bagli_satirlar = set()
    if _var(session):
        for hid, sid, m in session.execute(
            select(T.c.hareket_id, T.c.satir_id, T.c.miktar)
            .join(SatisFaturasi, SatisFaturasi.id == T.c.fatura_id)
            .where(T.c.tur == IRSALIYE, T.c.durum == UYGULANDI,
                   T.c.hareket_id.in_([h.id for h, _ in hareketler]),
                   SatisFaturasi.durum != "İPTAL")):
            kullanilan[hid] = kullanilan.get(hid, SIFIR) + q(m)
            bagli_satirlar.add(int(sid))
    # Bağ kaydı olmayan eski faturaların payı sırayla düşülür.
    eski = SIFIR
    for s in session.scalars(
        select(SatisFaturasiSatiri).join(SatisFaturasi, SatisFaturasi.id == SatisFaturasiSatiri.fatura_id)
        .join(SatisIrsaliyesiSatiri, SatisIrsaliyesiSatiri.id == SatisFaturasiSatiri.irsaliye_satiri_id)
        .where(SatisIrsaliyesiSatiri.irsaliye_id == ir.id, SatisFaturasiSatiri.urun_kodu == kod,
               SatisFaturasi.onaylandi.is_(True), SatisFaturasi.durum != "İPTAL")):
        if int(s.id) in bagli_satirlar or int(s.fatura_id) == int(getattr(fatura, "id", 0) or 0):
            continue
        try:
            eski += q(SatisIrsaliyesiService._temel_miktar(session, kod, s.miktar, s.birim))
        except ValueError:
            return [], carpan
    kalan = min(hedef, kaynak_top)
    paylar = []
    for h, lot in hareketler:
        bos = q(h.miktar) - kullanilan.get(h.id, SIFIR)
        if eski > 0 and bos > 0:
            d = min(eski, bos)
            eski -= d
            bos -= d
        if bos <= 0 or kalan <= 0:
            continue
        pay = min(bos, kalan)
        paylar.append((h, lot, pay))
        kalan -= pay
    if kalan > ADIM:
        return [], carpan
    return paylar, carpan


def irsaliye_bagla(session, fatura, satir, ir):
    if not _var(session):
        return
    session.execute(delete(T).where(T.c.satir_id == int(satir.id)))
    paylar, carpan = irsaliye_paylari(session, fatura, satir, ir)
    for h, lot, pay in paylar:
        _ekle(session, fatura, satir, lot, IRSALIYE, UYGULANDI, pay, carpan, hareket_id=int(h.id),
              irsaliye_satiri_id=int(satir.irsaliye_satiri_id), birim_maliyet=q(h.birim_maliyet))


def geri_al(session, fatura):
    """Stok çıkışı geri alınırken tahsisleri taslağa döndürür."""
    if not _var(session):
        return
    rows = _rows(session, T.c.fatura_id == int(fatura.id), T.c.durum == UYGULANDI)
    if not rows:
        return
    iade = session.execute(select(I.c.iade_no).where(
        I.c.tahsis_id.in_([r["id"] for r in rows])).limit(1)).scalar()
    if iade:
        raise LotHatasi(f"Bu faturanın lotlarına bağlı {iade} numaralı iade var. Önce iadeyi iptal edin.")
    session.execute(delete(T).where(T.c.fatura_id == int(fatura.id), T.c.tur == IRSALIYE))
    session.execute(update(T).where(T.c.fatura_id == int(fatura.id)).values(
        durum=TASLAK, hareket_id=None, birim_maliyet=None))


def sil(session, fatura_id):
    if not _var(session):
        return
    session.execute(delete(T).where(T.c.fatura_id == int(fatura_id)))
    session.execute(delete(R).where(R.c.fatura_id == int(fatura_id)))


def lot_silinebilir(session, lot_id) -> bool:
    """Açık bir satış taslağında seçili lot silinmez."""
    if not _var(session):
        return True
    from database.models.satis_faturasi import SatisFaturasi

    return session.execute(
        select(T.c.id).join(SatisFaturasi, SatisFaturasi.id == T.c.fatura_id)
        .where(T.c.lot_id == int(lot_id), T.c.tur == MANUEL, SatisFaturasi.durum != "İPTAL",
               SatisFaturasi.is_deleted.is_not(True)).limit(1)).first() is None


# ------------------------------------------------------------------ iade
def iade_plani(session, kaynak_satiri, stok, miktar, lot_no=""):
    """Manuel veya irsaliye kaynaklı satışta iadenin döneceği tahsisler; diğerlerinde None."""
    if kaynak_satiri is None or not _var(session):
        return None
    rows = _rows(session, T.c.satir_id == int(kaynak_satiri.id), T.c.durum == UYGULANDI,
                 T.c.tur.in_((MANUEL, IRSALIYE)))
    if not rows:
        return None
    from database.models.satis_faturasi import SatisFaturasiSatiri
    from database.ortak_islem import kaynak_kilitle

    kaynak_kilitle(session, SatisFaturasiSatiri, int(kaynak_satiri.id))
    if int(rows[0]["stok_id"]) != int(stok.id):
        raise LotHatasi(f"{stok.stok_kodu}: iade ürünü kaynak satış satırıyla eşleşmiyor.")
    onceki = {int(t): q(m) for t, m in session.execute(
        select(I.c.tahsis_id, func.sum(I.c.miktar)).where(I.c.satir_id == int(kaynak_satiri.id))
        .group_by(I.c.tahsis_id))}
    kalanlar = [(r, q(r["miktar"]) - onceki.get(int(r["id"]), SIFIR)) for r in rows]
    toplam = sum((k for _, k in kalanlar), SIFIR)
    miktar = q(miktar)
    from database.konsinye_satis_service import satis_tahsisleri

    konsinye = sum((q(t.miktar) for t in satis_tahsisleri(session, kaynak_satiri.fatura_id)
                    .get(int(kaynak_satiri.id), ())), SIFIR)
    if miktar > toplam and not konsinye:
        raise LotHatasi(
            f"{stok.stok_kodu}: kaynak satıştan iade edilebilir kalan {metin(toplam)} {stok.birim}, "
            f"istenen {metin(miktar)}. Fazla miktar için kaynaksız iade yolunu kullanın.")
    istenen = (lot_no or "").strip()
    if istenen and ":" not in istenen:
        eslesen = [x for x in kalanlar if x[0]["lot_no"] == istenen]
        if eslesen:
            kalanlar = eslesen + [x for x in kalanlar if x[0]["lot_no"] != istenen]
    plan = []
    for r, k in kalanlar:
        if miktar <= 0:
            break
        if k > 0:
            pay = min(k, miktar)
            plan.append((r, pay))
            miktar -= pay
    return plan


def iade_yaz(session, iade_no, t, lot_id, miktar):
    session.execute(insert(I).values(iade_no=iade_no, tahsis_id=int(t["id"]), satir_id=int(t["satir_id"]),
                                     lot_id=int(lot_id), miktar=q(miktar)))


def iade_geri_al(session, iade_no):
    if _var(session):
        session.execute(delete(I).where(I.c.iade_no == iade_no))


# ------------------------------------------------------------------ okuma
def ozet(session, fatura_id) -> dict[int, list[dict]]:
    """Form için tek sorguluk özet; maliyet içermez."""
    return {sid: [{"tahsis_id": int(t["id"]), "lot_id": int(t["lot_id"]), "lot_no": t["lot_no"],
                   "miktar": q(t["miktar"]), "tur": t["tur"], "durum": t["durum"],
                   "carpan": t["carpan"], "firma_id": firma_kimligi()} for t in liste]
            for sid, liste in tahsisler(session, fatura_id).items()}


def ozet_oku(fatura_id):
    with get_session() as s:
        return ozet(s, fatura_id)


def _maliyet(lot, deger, izinli):
    if not izinli:
        return None
    if lot is not None and getattr(lot, "maliyet_bekleniyor", False):
        return None
    return _d(deger)


def _gorunum(lot, u, izinli, depo_ad=""):
    return {
        "lot_id": int(lot.id), "lot_no": lot.lot_no, "giris_tarihi": lot.giris_tarihi,
        "kaynak": u["kaynak"], "tedarikci": lot.tedarikci or "", "sahip": "Kendi Malımız",
        "depo": depo_ad, "fiziksel": u["fiziksel"], "kullanilabilir": u["kullanilabilir"],
        "neden": u["neden"], "uyumsuz": u["uyumsuz"], "hareket_bakiyesi": u["hareket_bakiyesi"],
        "maliyet": _maliyet(lot, lot.birim_maliyet, izinli),
    }


def _kendi_cikisi(s, fatura_id, satir_id):
    """Onaylı satırın kendi çıkışı düzeltmede yeniden kullanılabilir."""
    from database import fatura_duzeltme_service as fds
    from database.models.satis_faturasi import SatisFaturasi

    f = s.get(SatisFaturasi, int(fatura_id))
    if f is None or not getattr(f, "onaylandi", False):
        return []
    return [(int(h.lot_id), h.tarih, h.hareket_turu, q(h.miktar), h.belge_no)
            for h in fds._satis_hareketleri(s, f).get(int(satir_id), []) if h.lot_id]


def secenekler(kod, birim, depo_adi, tarih=None, *, secili=(), carpan=None, duzeltme=None) -> dict:
    """Seçim penceresi: ürün ve depodaki bütün uygun lotlar (sabit sınır yok)."""
    from database.access import maliyet_izinli, yetki_zorunlu
    from database.konsinye_satis_service import firma_lotu_kosulu
    from database.konsinye_service import KonsinyeService
    from database.stok_service import StokService

    yetki_zorunlu("satis_duzenleme", "yeni_kayit", mesaj="Satış faturası düzenleme yetkiniz yok.")
    izinli = maliyet_izinli()
    with get_session() as s:
        kart = _kart_denetle(_kartlar(s, [kod]).get((kod or "").strip()), kod)
        depo = _depo(s, depo_adi)
        c = _d(carpan) if carpan else _d(StokService.birim_carpani_kesin(kart, birim or kart.birim))
        kosul = StokLotu.kalan_miktar > 0
        secili = [int(x) for x in secili]
        kendi = _kendi_cikisi(s, *duzeltme) if duzeltme else []
        secili += [k[0] for k in kendi]
        if secili:
            kosul = kosul | StokLotu.id.in_(secili)
        lotlar = [l for l in s.scalars(
            select(StokLotu).where(StokLotu.stok_id == kart.id, StokLotu.depo_id == depo.id,
                                   firma_lotu_kosulu(), kosul)
            .order_by(StokLotu.giris_tarihi, StokLotu.id)) if KonsinyeService.lot_firma_mulkiyeti_mi(l)]
        hareketler = _hareketler(s, [l.id for l in lotlar])

        def _uygun(l):
            hs = list(hareketler.get(int(l.id)) or [])
            ek = SIFIR
            for lid, gun, tur, m, bno in kendi:
                if lid == int(l.id):
                    hs.append((lid, gun, tur, -m, bno))
                    ek += m
            if not ek:
                return uygunluk(l, hs, tarih)
            from types import SimpleNamespace

            u = uygunluk(SimpleNamespace(kalan_miktar=q(l.kalan_miktar) + ek, giris_tarihi=l.giris_tarihi),
                         hs, tarih)
            u["fiziksel"] = q(l.kalan_miktar)
            u["hareket_bakiyesi"] -= ek
            u["neden"] = u["neden"] or f"Bu satırın {metin(ek)} çıkışı dahil"
            return u

        return {
            "stok_id": int(kart.id), "kod": kart.stok_kodu, "ad": kart.stok_adi,
            "temel_birim": kart.birim or "Adet", "carpan": c, "depo": depo.ad,
            "maliyet_izinli": izinli, "firma_id": firma_kimligi(),
            "lotlar": [_gorunum(l, _uygun(l), izinli, depo.ad)
                       for l in lotlar],
        }


def _eski_parcalar(metin_):
    sonuc = []
    for p in (metin_ or "").split(","):
        if ":" not in p:
            continue
        ad, m = p.rsplit(":", 1)
        try:
            d = Decimal(m.strip())
        except InvalidOperation:
            continue
        if d.is_finite() and d > 0:
            sonuc.append((ad.strip(), d))
    return sonuc


def ayrinti(fatura_id, satir_id) -> dict:
    """Kayıtlı satırın gerçek lot dağılımı. Salt okunurdur."""
    from database.access import maliyet_izinli
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri

    izinli = maliyet_izinli()
    with get_session() as s:
        fatura = s.get(SatisFaturasi, int(fatura_id))
        satir = s.get(SatisFaturasiSatiri, int(satir_id))
        if fatura is None or satir is None or int(satir.fatura_id) != int(fatura.id):
            raise LotHatasi("Fatura satırı bulunamadı. Faturayı yeniden açın.")
        kod = (satir.urun_kodu or "").strip()
        kart = _kartlar(s, [kod]).get(kod)
        rows = tahsisler(s, fatura.id).get(int(satir.id), [])
        sonuc = {"kod": kod, "ad": satir.urun_adi, "depo": fatura.depo, "miktar": q(satir.miktar),
                 "birim": satir.birim, "temel_birim": (kart.birim if kart else satir.birim) or "Adet",
                 "maliyet_izinli": izinli, "tur": "", "aciklama": "", "lotlar": [], "belirsiz": SIFIR}
        kayitlar = []  # (lot|None, lot_no, miktar, maliyet)
        if rows:
            lotlar = {int(l.id): l for l in s.scalars(
                select(StokLotu).where(StokLotu.id.in_([r["lot_id"] for r in rows])))}
            sonuc["tur"] = rows[0]["tur"]
            for r in rows:
                lot = lotlar.get(int(r["lot_id"]))
                m = r["birim_maliyet"] if r["birim_maliyet"] is not None else (lot.birim_maliyet if lot else None)
                kayitlar.append((lot, lot.lot_no if lot else r["lot_no"], q(r["miktar"]), m))
            if sonuc["tur"] == IRSALIYE:
                ir = _irsaliye_cikmis(s, fatura, satir)
                sonuc["aciklama"] = f"Stok çıkışı {ir.irsaliye_no if ir else ''} irsaliyesinde yapıldı."
            from database.konsinye_satis_service import satis_tahsisleri

            for t in satis_tahsisleri(s, fatura.id).get(int(satir.id), ()):
                lot = s.get(StokLotu, int(t.firma_lot_id or t.kaynak_lot_id))
                kayitlar.append((lot, lot.lot_no if lot else "Konsinye", q(t.miktar), t.birim_maliyet))
        elif kart is not None and getattr(fatura, "onaylandi", False):
            ir = _irsaliye_cikmis(s, fatura, satir)
            if ir is not None:
                sonuc["tur"] = IRSALIYE
                sonuc["aciklama"] = f"Stok çıkışı {ir.irsaliye_no} irsaliyesinde yapıldı."
                paylar, _c = irsaliye_paylari(s, fatura, satir, ir)
                kayitlar = [(lot, lot.lot_no, pay, h.birim_maliyet) for h, lot, pay in paylar]
            else:
                sonuc["tur"] = "ESKI"
                sonuc["aciklama"] = "Eski kayıt: seçimin manuel mi otomatik mi yapıldığı bilinmiyor."
                hareketler = s.execute(
                    select(StokHareketi, StokLotu).join(StokLotu, StokLotu.id == StokHareketi.lot_id)
                    .where(StokHareketi.belge_no == fatura.fatura_no,
                           StokHareketi.hareket_turu == "FATURA ÇIKIŞ", StokHareketi.stok_id == kart.id)
                    .order_by(StokHareketi.id)).all()
                ayni = [x for x in fatura.satirlar if (x.urun_kodu or "").strip() == kod]
                if len(ayni) == 1:
                    kayitlar = [(lot, lot.lot_no, q(h.miktar), h.birim_maliyet) for h, lot in hareketler]
                else:
                    adlar = {lot.lot_no: (h, lot) for h, lot in hareketler}
                    for ad, m in _eski_parcalar(satir.lot_cikisi):
                        if ad in adlar:
                            h, lot = adlar[ad]
                            kayitlar.append((lot, ad, q(m), h.birim_maliyet))
        if kart is not None and getattr(fatura, "onaylandi", False):
            from database.stok_service import StokService

            c = Decimal(rows[0]["carpan"]) if rows else _d(StokService.satir_birim_carpani(s, satir))
            fark = q(q(satir.miktar) * c) - sum((k[2] for k in kayitlar), SIFIR)
            if fark > ADIM:
                sonuc["belirsiz"] = fark
        hareketler = _hareketler(s, [k[0].id for k in kayitlar if k[0] is not None])
        depolar = {int(i): a for i, a in s.execute(select(Depo.id, Depo.ad))} if kayitlar else {}
        for lot, no, m, mal in kayitlar:
            if lot is None:
                g = {"lot_id": None, "lot_no": no, "giris_tarihi": None, "kaynak": "", "tedarikci": "",
                     "sahip": "", "depo": "", "fiziksel": None, "kullanilabilir": SIFIR,
                     "neden": "Lot kaydı bulunamadı", "uyumsuz": False, "maliyet": None}
            else:
                g = _gorunum(lot, uygunluk(lot, hareketler.get(int(lot.id)), None), izinli,
                             depolar.get(int(lot.depo_id), ""))
                g["neden"] = ""
                g["maliyet"] = _maliyet(lot, mal, izinli) if mal is not None else None
                if getattr(lot, "kaynak_konsinye_satir_id", None) or (lot.sahip_turu or "").upper() == "TEDARIKCI":
                    g["sahip"] = "Konsinye"
            g["ayrilan"] = m
            sonuc["lotlar"].append(g)
        return sonuc


def irsaliye_onizleme(irsaliye_satiri_id, kod, miktar, birim, fatura_id=None):
    """Stok çıkmış irsaliye satırı için gösterilecek paylar; çıkış faturada olacaksa None."""
    from types import SimpleNamespace

    from database.access import maliyet_izinli
    from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
    from database.satis_irsaliyesi_service import stok_cikis_gerekli

    izinli = maliyet_izinli()
    with get_session() as s:
        kaynak = s.get(SatisIrsaliyesiSatiri, int(irsaliye_satiri_id))
        ir = s.get(SatisIrsaliyesi, kaynak.irsaliye_id) if kaynak else None
        if ir is None or stok_cikis_gerekli(ir):
            return None
        satir = SimpleNamespace(urun_kodu=kod, miktar=_d(miktar), irsaliye_satiri_id=int(kaynak.id))
        paylar, _c = irsaliye_paylari(s, SimpleNamespace(id=fatura_id), satir, ir)
        kart = _kartlar(s, [kod]).get(kod)
        hareketler = _hareketler(s, [lot.id for _, lot, _ in paylar])
        depo = kaynak.depo or getattr(ir, "depo", None) or ""
        liste = []
        for h, lot, pay in paylar:
            g = _gorunum(lot, uygunluk(lot, hareketler.get(int(lot.id)), None), izinli, depo)
            g.update(neden="", ayrilan=pay, maliyet=_maliyet(lot, h.birim_maliyet, izinli))
            liste.append(g)
        return {"kod": kod, "ad": kaynak.urun_adi, "depo": depo, "miktar": q(miktar), "birim": birim,
                "temel_birim": (kart.birim if kart else birim) or "Adet", "maliyet_izinli": izinli,
                "tur": IRSALIYE, "lotlar": liste, "belirsiz": SIFIR,
                "aciklama": f"Stok çıkışı {ir.irsaliye_no} irsaliyesinde yapıldı. Lotu değiştirmek için "
                            "irsaliyede Sevki Geri Al yapıp irsaliyeyi düzeltin."}


def hizli_satis_hazirla(session, fatura, satir_verileri):
    """Hızlı satışta lot barkoduyla gelen kimliği ortak manuel tahsise çevirir."""
    ciftler = []
    for satir, v in zip(fatura.satirlar, satir_verileri):
        if v.get("lot_secim") or v.get("lot_tahsisleri"):
            ciftler.append((satir, v))
        elif v.get("lot_id") not in (None, "") and not v.get("konsinye_tahsisleri"):
            ciftler.append((satir, {"urun_kodu": satir.urun_kodu, "lot_secim": MANUEL, "lot_tahsisleri": [
                {"lot_id": v["lot_id"], "miktar": q(satir.miktar), "birim": satir.birim}]}))
        else:
            ciftler.append((satir, {"urun_kodu": satir.urun_kodu}))
    if not manuel_istek_mi([v for _, v in ciftler]):
        return {}
    kaydet(session, fatura, ciftler, None, kimlikli=True)
    from database.konsinye_satis_service import satis_tahsisleri

    return onay_hazirla(session, fatura, satis_tahsisleri(session, fatura.id))
