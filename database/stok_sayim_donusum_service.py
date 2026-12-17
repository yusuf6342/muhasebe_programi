"""Geçmiş sayım faturalarını Stok Sayım Fişi'ne dönüştürme ve güvenli kalıcı silme.

Kapsam: «STOK SAYIM EKSİĞİ HESABI» / «STOK SAYIM FAZLASI HESABI» carileri üzerindeki satış ve alış
faturaları (tam ad eşleşmesi; yalnız ada göre başka cariler seçilmez).

Her belge TEK işlemde (geri alınabilir bütünlük):
 1. Bağlantı/engel analizi (gerçek para hareketi, resmî belge, başka belgeyle mahsup → istisna).
 2. Özgün başlık/satır/bağlantı verisi ``stok_sayim_donusumleri.arsiv_json`` içine arşivlenir.
 3. Yeni sayım fişi oluşturulur; eski faturanın stok hareketleri (aynı lot / tarih / miktar / maliyet)
    yeni fişe DEVREDİLİR (belge_no + hareket türü yeniden etiketlenir) — stok ikinci kez değişmez,
    sonraki satışların FIFO lot bağlantıları kopmaz.
 4. Mevcut güvenli kalıcı silme akışı (aynı oturumda) cari/açık kalem/kapatma/fatura kayıtlarını kaldırır;
    stok adımı yapılacak iş kalmadığı için hareketlere dokunmaz.
 5. Yapay USD karşılığı, fiyat geçmişi etkileri temizlenir; belge no rezerve edilir; EvoBulut
    yeniden aktarım engeli yazılır.
 6. Stok / lot / FIFO değeri öncesi–sonrası ürün–depo–lot bazında aynı değilse işlem GERİ ALINIR.
"""

from __future__ import annotations

import json
import logging
import unicodedata
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import bindparam, delete, func, inspect as sa_inspect, select, text
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.models.stok_sayim import DURUM_FARK_VAR, DURUM_IPTAL, StokSayimDonusum, StokSayimFisi, StokSayimSatiri
from database.stok_sayim_service import (
    HAREKET_CIKIS,
    HAREKET_GIRIS,
    MALIYET_ESKI_BELGE,
    StokSayimService,
)

log = logging.getLogger("muhasebe.stok_sayim_donusum")

SAYIM_CARI_ADLARI = ("STOK SAYIM EKSIGI HESABI", "STOK SAYIM FAZLASI HESABI")
TUR_SATIS = "SATIS"
TUR_ALIS = "ALIS"
DURUM_DONUSTURULDU = "DONUSTURULDU"
DURUM_SILINDI = "SILINDI"
DURUM_ISTISNA = "ISTISNA"
HAREKET_FATURA_GIRIS = "FATURA GİRİŞ"
HAREKET_FATURA_CIKIS = "FATURA ÇIKIŞ"

_SIFIR = Decimal("0")
# belge_no kolonlu ama dönüşümde kendimizin yönettiği tablolar (başka tablodaki iz = engel)
_YONETILEN_TABLOLAR = {
    "stok_hareketleri",
    "cari_satis_hareketleri",
    "cari_usd_karsiliklari",
    "cari_islemleri",
    "finans_belge_no_rezerv",
    "evo_belge_engelleri",
    "stok_sayim_donusumleri",
}


class DonusumEngeli(ValueError):
    """Belge güvenle dönüştürülemiyor (istisna listesine alınır)."""


def _norm(metin: str | None) -> str:
    s = (metin or "").strip().replace("ı", "I").replace("İ", "I")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.upper().split())


def _d(v) -> Decimal:
    return Decimal(str(v if v is not None else 0))


def _json_deger(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    return v


def _satir_sozluk(obj) -> dict[str, Any]:
    m = sa_inspect(obj).mapper
    return {a.key: _json_deger(getattr(obj, a.key)) for a in m.column_attrs}


# ---------------------------------------------------------------------- kapsam
def sayim_carileri(session) -> dict[int, str]:
    """Tam ad eşleşmesiyle sayım carileri {id: unvan}."""
    from database.models.cari import Cari

    sonuc: dict[int, str] = {}
    for c in session.scalars(select(Cari)).all():
        if _norm(c.unvan) in SAYIM_CARI_ADLARI:
            sonuc[int(c.id)] = c.unvan or ""
    return sonuc


def sayim_cari_mi(session, cari_id: int | None) -> bool:
    """Normal fatura seçiminde bu cari sayım amaçlı mı (tekrar sayım faturası girilmesin)?"""
    if not cari_id:
        return False
    from database.models.cari import Cari

    c = session.get(Cari, int(cari_id))
    return c is not None and _norm(c.unvan) in SAYIM_CARI_ADLARI


def sayim_cari_korumasi(session, cari_id: int | None, *, islem: str = "fatura") -> None:
    """Sayım carisine yeni alış/satış faturası girişini engeller; kullanıcıyı Stok Sayımı'na yönlendirir."""
    if sayim_cari_mi(session, cari_id):
        raise ValueError(
            f"Bu cari yalnız stok sayımı için kullanılıyordu; sayım eksik/fazlası artık {islem} ile girilmez.\n"
            "Stoklar → Stok Sayımı ekranından sayım fişi oluşturun."
        )


def aday_belgeler(session, cari_idleri: set[int] | None = None) -> list[dict[str, Any]]:
    """Sayım carilerinin satış + alış faturaları (silinmişler hariç), tarih sırasıyla."""
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.satis_faturasi import SatisFaturasi

    ids = set(cari_idleri) if cari_idleri is not None else set(sayim_carileri(session))
    if not ids:
        return []
    sonuc: list[dict[str, Any]] = []
    for f in session.scalars(select(SatisFaturasi).where(SatisFaturasi.cari_id.in_(ids))).all():
        if getattr(f, "is_deleted", False):
            continue
        sonuc.append({"tur": TUR_SATIS, "id": int(f.id), "no": f.fatura_no, "tarih": f.fatura_tarihi, "cari_id": int(f.cari_id)})
    for f in session.scalars(select(AlisFaturasi).where(AlisFaturasi.cari_id.in_(ids))).all():
        sonuc.append({"tur": TUR_ALIS, "id": int(f.id), "no": f.fatura_no, "tarih": f.fatura_tarihi, "cari_id": int(f.cari_id)})
    sonuc.sort(key=lambda x: (x["tarih"] or date.min, x["tur"], x["id"]))
    return sonuc


# ---------------------------------------------------------------------- analiz
def _belgeyi_yukle(session, tur: str, belge_id: int, *, kilitle: bool = False):
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.satis_faturasi import SatisFaturasi

    model = SatisFaturasi if tur == TUR_SATIS else AlisFaturasi
    q = select(model).options(selectinload(model.satirlar)).where(model.id == int(belge_id))
    if kilitle:
        q = q.with_for_update()
    return session.scalar(q)


_TABLO_ONBELLEK: dict[int, list[str]] = {}


def _belge_no_kolonlu_tablolar(session) -> list[str]:
    anahtar = id(session.get_bind())
    if anahtar in _TABLO_ONBELLEK:
        return _TABLO_ONBELLEK[anahtar]
    insp = sa_inspect(session.connection())
    sonuc = []
    for t in insp.get_table_names():
        if t in _YONETILEN_TABLOLAR:
            continue
        try:
            if any(c["name"] == "belge_no" for c in insp.get_columns(t)):
                sonuc.append(t)
        except Exception:  # noqa: BLE001
            continue
    _TABLO_ONBELLEK[anahtar] = sorted(sonuc)
    return _TABLO_ONBELLEK[anahtar]


class _IzOnbellegi:
    """belge_no → {tablo: adet} (başka tablolardaki izler). Toplu sorgu: tablo başına tek SELECT."""

    def __init__(self) -> None:
        self._harita: dict[str, dict[str, int]] = {}
        self._bakilan: set[str] = set()

    def doldur(self, session, nolar) -> None:
        yeni = sorted({str(n) for n in nolar if n} - self._bakilan)
        if not yeni:
            return
        for no in yeni:
            self._harita.setdefault(no, {})
        for t in _belge_no_kolonlu_tablolar(session):
            for i in range(0, len(yeni), 400):
                parca = yeni[i:i + 400]
                try:
                    rows = session.execute(
                        text(f'SELECT "belge_no", COUNT(*) FROM "{t}" WHERE "belge_no" IN :nolar GROUP BY "belge_no"')
                        .bindparams(bindparam("nolar", expanding=True)),
                        {"nolar": parca},
                    ).all()
                except Exception:  # noqa: BLE001
                    continue
                for b, n in rows:
                    self._harita.setdefault(str(b), {})[t] = int(n)
        self._bakilan.update(yeni)

    def iz(self, session, no: str) -> dict[str, int]:
        self.doldur(session, [no])
        return self._harita.get(str(no), {})


def analiz_et(
    session, tur: str, belge_id: int, *, sayim_idleri: set[int] | None = None, onbellek: "_IzOnbellegi | None" = None
) -> dict[str, Any]:
    """Belgenin stok/cari/para bağlantılarını döker (YAZMAZ) ve engelleri belirler."""
    onbellek = onbellek or _IzOnbellegi()
    from database.models.cari import Cari, CariIslem, CariKapatma, CariUsdKarsilik, SatisHareketi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu

    f = _belgeyi_yukle(session, tur, belge_id)
    if f is None or getattr(f, "is_deleted", False):
        raise DonusumEngeli("Belge bulunamadı (zaten silinmiş olabilir).")
    sayim_idleri = sayim_idleri if sayim_idleri is not None else set(sayim_carileri(session))
    no = f.fatura_no
    engeller: list[str] = []
    uyarilar: list[str] = []

    if int(f.cari_id) not in sayim_idleri:
        engeller.append("Cari sayım carisi değil.")
    cari = session.get(Cari, int(f.cari_id))

    hareketler = list(session.scalars(select(StokHareketi).where(StokHareketi.belge_no == no).order_by(StokHareketi.id)).all())
    beklenen = HAREKET_FATURA_GIRIS if tur == TUR_ALIS else HAREKET_FATURA_CIKIS
    yabanci = sorted({h.hareket_turu for h in hareketler if h.hareket_turu != beklenen})
    if yabanci:
        engeller.append(f"Beklenmeyen stok hareket türü: {', '.join(yabanci)}")
    yon = "GIRIS" if tur == TUR_ALIS else "CIKIS"

    # Satır ↔ hareket doğrulaması (ürün bazında temel birim miktarı)
    kodlar = sorted({(s.urun_kodu or "").strip() for s in f.satirlar if (s.urun_kodu or "").strip()})
    kartlar = {k.stok_kodu: k for k in session.scalars(select(StokKarti).where(StokKarti.stok_kodu.in_(kodlar or [""]))).all()}
    kart_id_ad = {int(k.id): k for k in kartlar.values()}
    hareket_toplam: dict[int, Decimal] = {}
    for h in hareketler:
        hareket_toplam[int(h.stok_id)] = hareket_toplam.get(int(h.stok_id), _SIFIR) + _d(h.miktar)
    satir_toplam: dict[int, Decimal] = {}
    for s in f.satirlar:
        kod = (s.urun_kodu or "").strip()
        k = kartlar.get(kod)
        if k is None:
            continue
        carpan = _d(getattr(s, "birim_carpani", None) or 1)
        satir_toplam[int(k.id)] = satir_toplam.get(int(k.id), _SIFIR) + _d(s.miktar) * carpan
    for sid, hm in hareket_toplam.items():
        if sid not in kart_id_ad:
            uyarilar.append(f"Hareketteki ürün (id {sid}) belge satırlarında yok.")
        elif abs(satir_toplam.get(sid, _SIFIR) - hm) > Decimal("0.0001"):
            uyarilar.append(
                f"{kart_id_ad[sid].stok_kodu}: satır miktarı {satir_toplam.get(sid, _SIFIR)} ≠ stok hareketi {hm}."
            )
    for sid, sm in satir_toplam.items():
        if hareketler and sid not in hareket_toplam and sm != 0:
            uyarilar.append(f"{kart_id_ad[sid].stok_kodu}: satırda var, stok hareketi yok.")

    depo_idleri = sorted({int(h.depo_id) for h in hareketler})
    if len(depo_idleri) > 1:
        engeller.append("Belge birden fazla depoda stok hareketi içeriyor.")
    depo_adi = (getattr(f, "depo", None) or "").strip()
    depo = session.scalar(select(Depo).where(Depo.ad == depo_adi)) if depo_adi else None
    if depo_idleri:
        if depo is None or int(depo.id) != depo_idleri[0]:
            depo = session.get(Depo, depo_idleri[0])
            if depo_adi and depo is not None and depo.ad != depo_adi:
                uyarilar.append(f"Belge deposu «{depo_adi}» ≠ hareket deposu «{depo.ad}»; hareket deposu kullanılır.")
    if depo is None:
        engeller.append("Depo belirlenemedi.")

    if not f.satirlar:
        engeller.append("Belgede ürün satırı yok (açılış/devir kaydı; sayım faturası değil).")

    # Para / resmî belge bağlantıları
    if tur == TUR_SATIS and _d(getattr(f, "tahsilat_tutari", 0)) != 0:
        engeller.append(f"Faturada tahsilat tutarı var ({_d(f.tahsilat_tutari)}).")
    if tur == TUR_ALIS and _d(getattr(f, "odeme_tutari", 0)) != 0:
        engeller.append(f"Faturada ödeme tutarı var ({_d(f.odeme_tutari)}).")
    bagli_tablolar = dict(onbellek.iz(session, no))
    if bagli_tablolar:
        engeller.append("Başka kayıtlarda iz var: " + ", ".join(f"{t}={n}" for t, n in bagli_tablolar.items()))
    insp = sa_inspect(session.connection())
    if tur == TUR_SATIS:
        for t, kol in (("satis_faturasi_tahsilatlari", "fatura_id"), ("satis_fatura_makbuz_baglari", "fatura_id"),
                       ("satis_fatura_sevkiyatlari", "fatura_id")):
            if insp.has_table(t):
                n = session.execute(text(f'SELECT COUNT(*) FROM "{t}" WHERE "{kol}" = :i'), {"i": int(f.id)}).scalar()
                if n:
                    engeller.append(f"{t} bağlantısı var ({int(n)}).")
    if getattr(f, "siparis_id", None) or getattr(f, "irsaliye_id", None):
        uyarilar.append("Sipariş/irsaliye bağlantısı var.")
    if tur == TUR_ALIS and (getattr(f, "tedarikci_fatura_no", None) or "").strip():
        uyarilar.append(f"Tedarikçi fatura no: {f.tedarikci_fatura_no}")

    # Cari / açık kalem / kapatma
    sayim_belge_nolari = set()
    cari_hareketleri = list(session.scalars(select(SatisHareketi).where(SatisHareketi.belge_no == no)).all())
    kapatmalar = list(
        session.scalars(
            select(CariKapatma).where(
                (CariKapatma.kaynak_belge_no == no) | (CariKapatma.hedef_belge_no == no)
            ).order_by(CariKapatma.id)
        ).all()
    )
    for h in session.scalars(select(SatisFaturasi.fatura_no).where(SatisFaturasi.cari_id.in_(sayim_idleri or {0}))).all():
        sayim_belge_nolari.add(h)
    for h in session.scalars(select(AlisFaturasi.fatura_no).where(AlisFaturasi.cari_id.in_(sayim_idleri or {0}))).all():
        sayim_belge_nolari.add(h)
    gercek_kapatma = []
    for k in kapatmalar:
        if k.iptal:
            continue
        karsi = k.kaynak_belge_no if k.hedef_belge_no == no else k.hedef_belge_no
        if karsi in sayim_belge_nolari:
            continue
        if _karsi_belge_gercek_mi(session, karsi, onbellek):
            gercek_kapatma.append(f"{karsi} ({_d(k.tutar)})")
    if gercek_kapatma:
        engeller.append("Gerçek belgeyle mahsup/kapatma: " + "; ".join(gercek_kapatma[:5]))
    usd = list(session.scalars(select(CariUsdKarsilik).where(CariUsdKarsilik.belge_no == no)).all())
    cari_islemleri = list(session.scalars(select(CariIslem).where(CariIslem.belge_no == no)).all())

    lot_idleri = sorted({int(h.lot_id) for h in hareketler if h.lot_id})
    tuketilmis = 0
    if tur == TUR_ALIS and lot_idleri:
        for lid in lot_idleri:
            digerleri = session.scalar(
                select(func.count()).select_from(StokHareketi).where(
                    StokHareketi.lot_id == lid, StokHareketi.belge_no != no
                )
            )
            if digerleri:
                tuketilmis += 1

    yon_isareti = 1 if yon == "GIRIS" else -1
    satirlar_ozet = []
    for sid, hm in hareket_toplam.items():
        hs = [h for h in hareketler if int(h.stok_id) == sid]
        ag_maliyet = sum((_d(h.miktar) * _d(h.birim_maliyet) for h in hs), _SIFIR)
        satirlar_ozet.append(
            {
                "stok_id": sid,
                "urun_kodu": kart_id_ad[sid].stok_kodu if sid in kart_id_ad else str(sid),
                "miktar": hm,
                "deger": ag_maliyet,
                "birim_maliyet": (ag_maliyet / hm) if hm else _SIFIR,
            }
        )
    from database.alis_faturasi_service import AlisFaturasiService
    from database.satis_faturasi_service import SatisFaturasiService

    try:
        toplam = (AlisFaturasiService if tur == TUR_ALIS else SatisFaturasiService).toplam(f.satirlar)["genel_toplam"]
    except Exception:  # noqa: BLE001
        toplam = getattr(f, "tl_genel_toplam", None)
    return {
        "tur": tur,
        "id": int(f.id),
        "no": no,
        "tarih": f.fatura_tarihi,
        "durum": f.durum,
        "onaylandi": bool(getattr(f, "onaylandi", False)),
        "cari_id": int(f.cari_id),
        "cari_unvan": cari.unvan if cari else "",
        "toplam": toplam,
        "kaynak_sistem": getattr(f, "kaynak_sistem", None),
        "kaynak_kimlik": getattr(f, "kaynak_kimlik", None),
        "satir_sayisi": len(f.satirlar or []),
        "stok_yonu": yon,
        "yon_isareti": yon_isareti,
        "hareket_sayisi": len(hareketler),
        "hareket_idleri": [int(h.id) for h in hareketler],
        "lot_idleri": lot_idleri,
        "tuketilmis_lot_sayisi": tuketilmis,
        "depo_id": int(depo.id) if depo else None,
        "depo_adi": depo.ad if depo else depo_adi,
        "urunler": satirlar_ozet,
        "cari_hareket_sayisi": len(cari_hareketleri),
        "kapatma_sayisi": sum(1 for k in kapatmalar if not k.iptal),
        "usd_karsilik_sayisi": len(usd),
        "cari_islem_sayisi": len(cari_islemleri),
        "engeller": engeller,
        "uyarilar": uyarilar,
    }


def _karsi_belge_gercek_mi(session, belge_no: str | None, onbellek: "_IzOnbellegi") -> bool:
    """Karşı belge gerçek para hareketi ya da başka (sayım dışı) fatura mı?  Devir/açılış avansı değil."""
    if not belge_no:
        return False
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.satis_faturasi import SatisFaturasi

    if session.scalar(select(SatisFaturasi.id).where(SatisFaturasi.fatura_no == belge_no)) is not None:
        return True
    if session.scalar(select(AlisFaturasi.id).where(AlisFaturasi.fatura_no == belge_no)) is not None:
        return True
    return bool(onbellek.iz(session, belge_no))


# ---------------------------------------------------------------------- stok anlık görüntüsü
def _stok_goruntusu(session, stok_idleri: set[int]) -> dict[str, Any]:
    from database.models.stok import StokHareketi, StokLotu

    if not stok_idleri:
        return {"lotlar": {}, "toplam_deger": _SIFIR, "toplam_miktar": _SIFIR, "hareket_sayisi": 0}
    lotlar = {
        int(l.id): (int(l.stok_id), int(l.depo_id), _d(l.kalan_miktar), _d(l.birim_maliyet))
        for l in session.scalars(select(StokLotu).where(StokLotu.stok_id.in_(stok_idleri))).all()
    }
    n = session.scalar(select(func.count()).select_from(StokHareketi).where(StokHareketi.stok_id.in_(stok_idleri)))
    return {
        "lotlar": lotlar,
        "toplam_miktar": sum((v[2] for v in lotlar.values()), _SIFIR),
        "toplam_deger": sum((v[2] * v[3] for v in lotlar.values()), _SIFIR),
        "hareket_sayisi": int(n or 0),
    }


# ---------------------------------------------------------------------- dönüşüm
def donustur_ve_sil(
    tur: str,
    belge_id: int,
    *,
    kullanici: str | None = None,
    sil: bool = True,
    session=None,
    ariza_noktasi: str | None = None,
) -> dict[str, Any]:
    """Tek belgeyi dönüştürür (+ siler). ``session`` verilirse çağıranın işleminde çalışır.

    ``ariza_noktasi`` yalnız testler için: işlem ortasında hata fırlatır (tam geri alma kanıtı).
    Dönen sözlük ``durum``: SILINDI | DONUSTURULDU | ISTISNA | ATLANDI.
    """
    if session is not None:
        return _donustur_ve_sil(session, tur, int(belge_id), kullanici, sil, ariza_noktasi)
    # Önce analiz (salt okuma) — engelli belge istisna olarak ayrı işlemde kaydedilir
    with get_session() as s:
        StokSayimService.schema_hazirla()
        _tablo_hazirla(s)
    try:
        with get_session() as s:
            return _donustur_ve_sil(s, tur, int(belge_id), kullanici, sil, ariza_noktasi)
    except DonusumEngeli as e:
        with get_session() as s:
            return _istisna_yaz(s, tur, int(belge_id), str(e))


def _tablo_hazirla(session) -> None:
    bag = session.get_bind()
    if not sa_inspect(bag).has_table(StokSayimDonusum.__tablename__):
        StokSayimDonusum.__table__.create(bag, checkfirst=True)


def _istisna_yaz(session, tur: str, belge_id: int, neden: str) -> dict[str, Any]:
    f = _belgeyi_yukle(session, tur, belge_id)
    if f is None:
        return {"durum": "ATLANDI", "neden": "Belge yok"}
    kayit = session.scalar(
        select(StokSayimDonusum).where(StokSayimDonusum.kaynak_tur == tur, StokSayimDonusum.kaynak_no == f.fatura_no)
    )
    if kayit is None:
        kayit = StokSayimDonusum(kaynak_tur=tur, kaynak_id=int(f.id), kaynak_no=f.fatura_no)
        session.add(kayit)
    kayit.kaynak_tarih = f.fatura_tarihi
    kayit.cari_id = int(f.cari_id)
    kayit.durum = DURUM_ISTISNA
    kayit.istisna_nedeni = neden[:2000]
    session.flush()
    return {"durum": DURUM_ISTISNA, "no": f.fatura_no, "neden": neden}


def _donustur_ve_sil(session, tur: str, belge_id: int, kullanici: str | None, sil: bool, ariza: str | None) -> dict[str, Any]:
    from database.alis_faturasi_service import AlisFaturasiService
    from database.evo_belge_engel_service import evo_belge_engel_yaz
    from database.fatura_kalici_sil_service import kalici_sil
    from database.gider_kart_odeme_service import _belge_no_rezerve_et
    from database.models.cari import CariIslem, CariKapatma, CariUsdKarsilik, SatisHareketi
    from database.models.stok import StokFiyatGecmisi, StokHareketi, StokLotu
    from database.satis_faturasi_service import SatisFaturasiService

    if tur not in (TUR_SATIS, TUR_ALIS):
        raise DonusumEngeli(f"Desteklenmeyen belge türü: {tur}")
    _tablo_hazirla(session)
    f = _belgeyi_yukle(session, tur, belge_id, kilitle=True)
    if f is None or getattr(f, "is_deleted", False):
        kayit = session.scalar(select(StokSayimDonusum).where(StokSayimDonusum.kaynak_tur == tur, StokSayimDonusum.kaynak_id == belge_id))
        return {"durum": "ATLANDI", "neden": "Belge yok"
                + (f" (daha önce {kayit.durum}: {kayit.fis_no})" if kayit else "")}
    no = f.fatura_no
    onceki = session.scalar(
        select(StokSayimDonusum).where(StokSayimDonusum.kaynak_tur == tur, StokSayimDonusum.kaynak_no == no)
    )
    if onceki is not None and onceki.durum == DURUM_SILINDI:
        return {"durum": "ATLANDI", "no": no, "neden": "Zaten dönüştürülüp silinmiş", "fis_no": onceki.fis_no}

    sayim_idleri = set(sayim_carileri(session))
    a = analiz_et(session, tur, belge_id, sayim_idleri=sayim_idleri)
    if a["engeller"]:
        raise DonusumEngeli("; ".join(a["engeller"]))

    # —— Özgün veri arşivi ——
    hareketler = list(session.scalars(select(StokHareketi).where(StokHareketi.belge_no == no).order_by(StokHareketi.id)).all())
    lot_idleri = {int(h.lot_id) for h in hareketler if h.lot_id}
    arsiv = {
        "format": "STOK_SAYIM_DONUSUM_ARSIV_V1",
        "zaman": datetime.now().isoformat(timespec="seconds"),
        "belge": _satir_sozluk(f),
        "satirlar": [_satir_sozluk(s) for s in f.satirlar],
        "stok_hareketleri": [_satir_sozluk(h) for h in hareketler],
        "lotlar": [
            _satir_sozluk(l) for l in session.scalars(select(StokLotu).where(StokLotu.id.in_(lot_idleri or {0}))).all()
        ],
        "cari_satis_hareketleri": [_satir_sozluk(h) for h in session.scalars(select(SatisHareketi).where(SatisHareketi.belge_no == no)).all()],
        "cari_islemleri": [_satir_sozluk(h) for h in session.scalars(select(CariIslem).where(CariIslem.belge_no == no)).all()],
        "cari_kapatmalar": [
            _satir_sozluk(k) for k in session.scalars(
                select(CariKapatma).where((CariKapatma.kaynak_belge_no == no) | (CariKapatma.hedef_belge_no == no))
            ).all()
        ],
        "cari_usd_karsiliklari": [_satir_sozluk(u) for u in session.scalars(select(CariUsdKarsilik).where(CariUsdKarsilik.belge_no == no)).all()],
        "fiyat_gecmisi": [
            _satir_sozluk(g) for g in session.scalars(
                select(StokFiyatGecmisi).where(
                    ((StokFiyatGecmisi.kaynak_fatura_no == no) | (StokFiyatGecmisi.kaynak_fatura_id == int(f.id)))
                    if tur == TUR_ALIS else (StokFiyatGecmisi.kaynak_fatura_no == no)
                )
            ).all()
        ],
        "analiz": {k: (_json_deger(v) if not isinstance(v, (list, dict)) else v) for k, v in a.items() if k not in ("urunler",)},
    }

    stok_idleri = {int(u["stok_id"]) for u in a["urunler"]}
    once = _stok_goruntusu(session, stok_idleri)

    # —— Yeni fiş ——
    if a["hareket_sayisi"] == 0:
        fis_durum = DURUM_IPTAL
        iptal_nedeni = "Eski belgenin stok etkisi yoktu (taslak/iptal); fiş yalnız kayıt izi olarak aktarıldı."
    else:
        fis_durum = DURUM_FARK_VAR
        iptal_nedeni = None
    fis = StokSayimFisi(
        fis_no=StokSayimService._fis_no(session),
        sube_id=_belge_sube(f, hareketler),
        fis_tarihi=f.fatura_tarihi,
        depo_id=int(a["depo_id"]),
        durum=fis_durum,
        aciklama=(
            f"Geçmiş sayım kaydından dönüştürüldü — eski {'alış' if tur == TUR_ALIS else 'satış'} belgesi: {no}"
            f" ({a['cari_unvan']})"
            + (" | Uyarı: " + "; ".join(a["uyarilar"]) if a["uyarilar"] else "")
        )[:500],
        sayim_zamani=None,
        uygulama_zamani=datetime.now() if a["hareket_sayisi"] else None,
        uygulayan=(kullanici or "Dönüşüm")[:100],
        iptal_zamani=datetime.now() if iptal_nedeni else None,
        iptal_nedeni=iptal_nedeni,
        eski_belge_tur=tur,
        eski_belge_no=no,
    )
    session.add(fis)
    session.flush()
    isaret = 1 if a["stok_yonu"] == "GIRIS" else -1
    if a["hareket_sayisi"]:
        for u in a["urunler"]:
            fis.satirlar.append(
                StokSayimSatiri(
                    stok_id=int(u["stok_id"]),
                    sistem_miktar=None,
                    sayilan_miktar=None,
                    fark=isaret * u["miktar"],
                    fark_nedeni="Eski belgeden aktarılan fark",
                    birim_maliyet=u["birim_maliyet"].quantize(Decimal("0.0001")),
                    maliyet_kaynagi=MALIYET_ESKI_BELGE,
                    eski_fark=True,
                )
            )
    else:
        from database.models.stok import StokKarti

        kartlar = {k.stok_kodu: k for k in session.scalars(
            select(StokKarti).where(StokKarti.stok_kodu.in_(sorted({(s.urun_kodu or "").strip() for s in f.satirlar})))
        ).all()}
        for s in f.satirlar:
            k = kartlar.get((s.urun_kodu or "").strip())
            if k is None:
                continue
            fis.satirlar.append(
                StokSayimSatiri(
                    stok_id=int(k.id), sistem_miktar=None, sayilan_miktar=None,
                    fark=isaret * _d(s.miktar), fark_nedeni="Eski belgeden aktarılan fark (stok etkisiz)",
                    eski_fark=True,
                )
            )
    session.flush()
    if ariza == "fis_sonrasi":
        raise RuntimeError("test arızası: fiş sonrası")

    # —— Stok etkisini yeni fişe devret (aynı hareketler, aynı lot) ——
    yeni_tur = HAREKET_GIRIS if a["stok_yonu"] == "GIRIS" else HAREKET_CIKIS
    for h in hareketler:
        h.belge_no = fis.fis_no
        h.hareket_turu = yeni_tur
    if a["stok_yonu"] == "GIRIS" and lot_idleri:
        for l in session.scalars(select(StokLotu).where(StokLotu.id.in_(lot_idleri))).all():
            l.tedarikci = "SAYIM"   # alış fiyatı/tedarikçi önerisi kaynağı sayılmasın
    session.flush()
    if ariza == "devir_sonrasi":
        raise RuntimeError("test arızası: devir sonrası")

    # —— Kayıtlı arşiv + eşleme ——
    kayit = onceki or StokSayimDonusum(kaynak_tur=tur, kaynak_id=int(f.id), kaynak_no=no)
    kayit.kaynak_tarih = f.fatura_tarihi
    kayit.kaynak_sistem = getattr(f, "kaynak_sistem", None)
    kayit.kaynak_kimlik = (getattr(f, "kaynak_kimlik", None) or None) and str(f.kaynak_kimlik)[:100]
    kayit.cari_id = int(f.cari_id)
    kayit.cari_unvan = a["cari_unvan"]
    kayit.kaynak_toplam = _d(a["toplam"]).quantize(Decimal("0.01")) if a["toplam"] is not None else None
    kayit.stok_yonu = a["stok_yonu"]
    kayit.satir_sayisi = a["satir_sayisi"]
    kayit.fis_id = int(fis.id)
    kayit.fis_no = fis.fis_no
    kayit.durum = DURUM_DONUSTURULDU
    kayit.istisna_nedeni = None
    kayit.arsiv_json = json.dumps(arsiv, ensure_ascii=False, default=str)
    kayit.kullanici = (kullanici or "Dönüşüm")[:100]
    if onceki is None:
        session.add(kayit)
    session.flush()

    result: dict[str, Any] = {
        "durum": DURUM_DONUSTURULDU, "tur": tur, "no": no, "fis_id": int(fis.id), "fis_no": fis.fis_no,
        "satir": a["satir_sayisi"], "hareket": a["hareket_sayisi"], "uyarilar": a["uyarilar"],
        "tarih": f.fatura_tarihi, "cari_id": int(f.cari_id), "toplam": a["toplam"],
    }
    if not sil:
        return result

    # —— Mevcut güvenli kalıcı silme akışı (aynı oturum; stok zaten devredildi) ——
    urun_kodlari = sorted({(s.urun_kodu or "").strip() for s in f.satirlar if (s.urun_kodu or "").strip()})
    alis_id = int(f.id)
    kalici_sil(
        tur, int(f.id), neden=f"Stok sayım fişine dönüştürüldü ({fis.fis_no})",
        session=session, denetim=False,
    )
    session.flush()
    if ariza == "silme_sonrasi":
        raise RuntimeError("test arızası: silme sonrası")

    # —— Yapay etkileri temizle ——
    session.execute(delete(CariUsdKarsilik).where(CariUsdKarsilik.belge_no == no))
    session.execute(delete(CariIslem).where(CariIslem.belge_no == no))
    fiyat_notu = _fiyat_gecmisi_temizle(session, tur, alis_id, no, urun_kodlari)
    result["fiyat_gecmisi"] = fiyat_notu
    _belge_no_rezerve_et(session, no, evrak_turu="SAYIM_" + tur[:3], neden=f"Stok sayım fişine dönüştürüldü ({fis.fis_no})")
    kimlikler = []
    if (kayit.kaynak_sistem or "").upper().startswith("EVO") and kayit.kaynak_kimlik:
        kimlikler.append(kayit.kaynak_kimlik)
    evo_belge_engel_yaz(
        session, belge_no=no, belge_turu=f"SAYIM_{tur}",
        neden=f"Stok sayım fişine dönüştürüldü ({fis.fis_no}); yeniden aktarılmasın.", ekstra_kimlikler=kimlikler,
    )
    kayit.durum = DURUM_SILINDI
    kayit.silinme_zamani = datetime.now()
    session.flush()

    # —— Aynı işlemde doğrulama ——
    sonra = _stok_goruntusu(session, stok_idleri)
    sorunlar = []
    if sonra["lotlar"] != once["lotlar"]:
        sorunlar.append("lot kalan miktar / maliyet değişti")
    if sonra["hareket_sayisi"] != once["hareket_sayisi"]:
        sorunlar.append("stok hareket sayısı değişti")
    if session.scalar(select(func.count()).select_from(StokHareketi).where(StokHareketi.belge_no == no)):
        sorunlar.append("eski belge no ile stok hareketi kaldı")
    if session.scalar(select(func.count()).select_from(SatisHareketi).where(SatisHareketi.belge_no == no)):
        sorunlar.append("cari açık kalem kaldı")
    if _belgeyi_yukle(session, tur, belge_id) is not None:
        sorunlar.append("fatura başlığı silinmedi")
    if sorunlar:
        raise RuntimeError(f"{no}: dönüşüm doğrulaması başarısız — " + "; ".join(sorunlar))
    result["durum"] = DURUM_SILINDI
    result["stok_once"] = {"miktar": once["toplam_miktar"], "deger": once["toplam_deger"]}
    result["stok_sonra"] = {"miktar": sonra["toplam_miktar"], "deger": sonra["toplam_deger"]}
    return result


def _belge_sube(f, hareketler) -> int | None:
    for h in hareketler:
        if h.sube_id:
            return int(h.sube_id)
    return getattr(f, "sube_id", None)


def _fiyat_gecmisi_temizle(session, tur: str, alis_id: int, no: str, urun_kodlari: list[str]) -> dict[str, Any]:
    """Silinen alış faturasının stok alış fiyatı geçmişi satırlarını kaldırır; kartın ALIŞ FİYATI'nı,
    silinen belge son kaynaksa önceki geçerli değerine döndürür (uydurma fiyat yazılmaz)."""
    from database.models.stok import StokFiyati, StokFiyatGecmisi, StokKarti

    if tur != TUR_ALIS:
        return {"silinen": 0, "geri_alinan": 0}
    satirlar = list(
        session.scalars(
            select(StokFiyatGecmisi).where(
                (StokFiyatGecmisi.kaynak_fatura_id == int(alis_id)) | (StokFiyatGecmisi.kaynak_fatura_no == no)
            ).order_by(StokFiyatGecmisi.degisim_tarihi, StokFiyatGecmisi.id)
        ).all()
    )
    if not satirlar:
        return {"silinen": 0, "geri_alinan": 0}
    silinecek_idler = {int(g.id) for g in satirlar}
    geri = 0
    for stok_id in sorted({int(g.stok_id) for g in satirlar}):
        hepsi = list(
            session.scalars(
                select(StokFiyatGecmisi).where(
                    StokFiyatGecmisi.stok_id == stok_id, StokFiyatGecmisi.fiyat_adi == satirlar[0].fiyat_adi
                ).order_by(StokFiyatGecmisi.degisim_tarihi, StokFiyatGecmisi.id)
            ).all()
        )
        if not hepsi or int(hepsi[-1].id) not in silinecek_idler:
            continue  # kart fiyatı bu belgeden sonra başka kaynakla güncellendi; dokunma
        kalan = [g for g in hepsi if int(g.id) not in silinecek_idler]
        ilk_silinen = next(g for g in hepsi if int(g.id) in silinecek_idler)
        hedef = kalan[-1].yeni_tutar if kalan else ilk_silinen.eski_tutar
        if hedef is None:
            continue  # önceki değer bilinmiyor: fiyat uydurulmaz
        fiyat = session.scalar(
            select(StokFiyati).where(StokFiyati.stok_id == stok_id, StokFiyati.fiyat_adi == satirlar[0].fiyat_adi)
        )
        if fiyat is not None and _d(fiyat.tutar) != _d(hedef):
            fiyat.tutar = hedef
            geri += 1
    session.execute(delete(StokFiyatGecmisi).where(StokFiyatGecmisi.id.in_(silinecek_idler)))
    return {"silinen": len(silinecek_idler), "geri_alinan": geri}


# ---------------------------------------------------------------------- toplu
def kapsam_ozeti(session) -> dict[str, Any]:
    """Salt okuma: kapsam + belge bazında analiz (engelli/istisna listesi dahil)."""
    from database.models.cari import CariKapatma

    ids = sayim_carileri(session)
    adaylar = aday_belgeler(session, set(ids))
    onb = _IzOnbellegi()
    nolar = {ad["no"] for ad in adaylar}
    karsilar = set()
    for k in session.scalars(
        select(CariKapatma).where(
            (CariKapatma.kaynak_belge_no.in_(nolar or {""})) | (CariKapatma.hedef_belge_no.in_(nolar or {""}))
        )
    ).all():
        karsilar.add(k.kaynak_belge_no)
        karsilar.add(k.hedef_belge_no)
    onb.doldur(session, nolar | karsilar)
    belgeler = []
    for ad in adaylar:
        try:
            a = analiz_et(session, ad["tur"], ad["id"], sayim_idleri=set(ids), onbellek=onb)
        except DonusumEngeli as e:
            a = {**ad, "engeller": [str(e)], "uyarilar": []}
        belgeler.append(a)
    return {"cariler": ids, "belgeler": belgeler}


def toplu_donustur(*, kullanici: str | None = None, sinir: int | None = None, sil: bool = True) -> dict[str, Any]:
    """Aday tüm belgeleri tek tek (her biri kendi işleminde) dönüştürür; yarım kalan partiler tekrar çalıştırılınca sürer."""
    StokSayimService.schema_hazirla()
    with get_session() as s:
        _tablo_hazirla(s)
        ids = sayim_carileri(s)
        adaylar = aday_belgeler(s, set(ids))
    sonuclar = []
    for i, ad in enumerate(adaylar):
        if sinir is not None and i >= sinir:
            break
        try:
            r = donustur_ve_sil(ad["tur"], ad["id"], kullanici=kullanici, sil=sil)
        except Exception as e:  # noqa: BLE001 — belge geri alındı, sıradakine devam
            log.exception("dönüşüm hatası %s", ad["no"])
            r = {"durum": "HATA", "no": ad["no"], "tur": ad["tur"], "neden": str(e)}
        sonuclar.append(r)
    return {"cariler": ids, "sonuclar": sonuclar}
