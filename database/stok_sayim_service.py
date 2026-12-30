"""Stok sayım fişi servisi — sayılan miktar ile sistem miktarı farkını SAYIM GİRİŞ / SAYIM ÇIKIŞ ile düzeltir.

Sayım fişi alış/satış faturası DEĞİLDİR: cari, tahsilat/ödeme, KDV, ciro ve satış kârı üretmez.

Akış: taslak (stok değişmez) → uygula (tek işlem, kilitli, ikinci kez uygulanamaz) → gerekirse iptal.
Sayılan miktar boş (None) = sayılmadı, 0 = gerçekten sıfır sayıldı.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import selectinload

from database.access import yazma_zorunlu
from database.database import Base, company_db, get_session
from database.models.stok import Depo, StokBirim, StokHareketi, StokKarti, StokLotu
from database.models.stok_sayim import (
    DURUM_FARK_VAR,
    DURUM_IPTAL,
    DURUM_TAMAM,
    DURUM_TASLAK,
    UYGULANMIS_DURUMLAR,
    StokSayimFisi,
    StokSayimSatiri,
)
from database.satis_siparisi_service import decimal
from database.stok_service import GIRIS_HAREKETLERI, StokService

MALIYET_FIFO_SON_LOT = "FIFO son lot"
MALIYET_SON_ALIS = "Son geçerli alış"
MALIYET_KULLANICI = "Kullanıcı"
MALIYET_ESKI_BELGE = "Eski belge maliyeti"
MALIYET_KAYNAKLARI = (MALIYET_FIFO_SON_LOT, MALIYET_SON_ALIS, MALIYET_KULLANICI)

HAREKET_GIRIS = "SAYIM GİRİŞ"
HAREKET_CIKIS = "SAYIM ÇIKIŞ"
HAREKET_ETIKET = {HAREKET_GIRIS: "Sayım Fazlası", HAREKET_CIKIS: "Sayım Eksiği"}

_SIFIR = Decimal("0")
_SEMA_HAZIR: set[int] = set()


class SayimUygulanmisHatasi(ValueError):
    """Fiş zaten uygulanmış / iptal edilmiş (çift tıklama, ikinci terminal)."""


class SayimReferansDegistiHatasi(ValueError):
    """Sayım referansından sonra aynı üründe stok hareketi oldu; eski fark güncel stoğa uygulanmaz.

    ``satirlar``: etkilenen satırlar (ürün, referans miktarı, güncel miktar, sonraki hareket sayısı).
    """

    def __init__(self, fis_no: str, satirlar: list[dict[str, Any]]):
        self.fis_no = fis_no
        self.satirlar = satirlar
        ornek = "; ".join(
            f"{r['urun_kodu']} (referans {r['referans_miktar'].normalize():f} → güncel "
            f"{r['guncel_miktar'].normalize():f})" for r in satirlar[:5]
        )
        super().__init__(
            f"{fis_no}: {len(satirlar)} üründe sayım referansından sonra stok hareketi oldu; "
            f"eski fark uygulanmadı. {ornek}. Sayımı güncel miktarla yeniden doğrulayın."
        )


def _tutar(deger) -> Decimal:
    return Decimal(str(deger or 0)).quantize(Decimal("0.01"))


class StokSayimService:
    # ------------------------------------------------------------------ şema
    @staticmethod
    def schema_hazirla() -> None:
        import database.models.stok_sayim  # noqa: F401
        from sqlalchemy import inspect as sa_inspect
        from sqlalchemy import text

        from database.modul_sema import eksik_kolonlari_ekle

        eng = company_db.engine
        if eng is None:
            return
        if id(eng) in _SEMA_HAZIR:
            return
        Base.metadata.create_all(eng)
        eksik_kolonlari_ekle(
            eng,
            "stok_sayim_satirlari",
            {
                "birim_maliyet": "NUMERIC(18, 4)",
                "maliyet_kaynagi": "VARCHAR(30)",
                "eski_fark": "BOOLEAN DEFAULT FALSE",
                "cakisma_notu": "VARCHAR(300)",
            },
        )
        eksik_kolonlari_ekle(
            eng,
            "stok_sayim_fisleri",
            {
                "baslik": "VARCHAR(150)",
                "sayim_zamani": "TIMESTAMP",
                "uygulama_zamani": "TIMESTAMP",
                "uygulayan": "VARCHAR(100)",
                "iptal_zamani": "TIMESTAMP",
                "iptal_nedeni": "VARCHAR(300)",
                "eski_belge_tur": "VARCHAR(20)",
                "eski_belge_no": "VARCHAR(50)",
                "muhasebe_onerildi": "BOOLEAN DEFAULT FALSE",
                "muhasebe_islendi": "BOOLEAN DEFAULT FALSE",
                "muhasebe_islem_tarihi": "TIMESTAMP",
                "muhasebe_belge_ref": "VARCHAR(100)",
                "muhasebe_islem_kullanici": "VARCHAR(100)",
                "muhasebe_islenen_giris": "NUMERIC(18, 2)",
                "muhasebe_islenen_cikis": "NUMERIC(18, 2)",
            },
        )
        if eng.dialect.name == "postgresql":
            insp = sa_inspect(eng)
            kolonlar = {c["name"]: c for c in insp.get_columns("stok_sayim_satirlari")}
            with eng.begin() as bag:
                for ad in ("sistem_miktar", "sayilan_miktar"):
                    if ad in kolonlar and not kolonlar[ad].get("nullable", True):
                        bag.execute(text(f'ALTER TABLE stok_sayim_satirlari ALTER COLUMN "{ad}" DROP NOT NULL'))
        _SEMA_HAZIR.add(id(eng))

    # ------------------------------------------------------------------ maliyet
    @staticmethod
    def _maliyet_onerisi(session, stok_id: int, depo_id: int | None) -> dict[str, Any] | None:
        """Sayım fazlası için geçerli birim maliyet önerisi (temel birim başına).

        Sıra: depodaki (yoksa tüm depolardaki) en son girişli maliyetli lot → son maliyetli
        FATURA GİRİŞ hareketi. Sayım lotları (tedarikçi=SAYIM) kaynak sayılmaz. Bulunamazsa None.
        Satış fiyatı ya da keyfi sıfırdan maliyet türetilmez.
        """
        sifirdan_buyuk = StokLotu.birim_maliyet > 0
        sayim_degil = func.coalesce(StokLotu.tedarikci, "") != "SAYIM"
        kosullar: list[tuple] = [(StokLotu.depo_id == int(depo_id),)] if depo_id else []
        kosullar.append(())
        for depo_kosulu in kosullar:
            lot = session.scalar(
                select(StokLotu)
                .where(StokLotu.stok_id == int(stok_id), sifirdan_buyuk, sayim_degil, *depo_kosulu)
                .order_by(StokLotu.giris_tarihi.desc(), StokLotu.id.desc())
                .limit(1)
            )
            if lot is not None:
                return {
                    "birim_maliyet": Decimal(str(lot.birim_maliyet)),
                    "kaynak": MALIYET_FIFO_SON_LOT,
                    "aciklama": f"Lot {lot.lot_no or lot.id} ({lot.giris_tarihi:%d.%m.%Y})",
                }
        hareket = session.scalar(
            select(StokHareketi)
            .where(
                StokHareketi.stok_id == int(stok_id),
                StokHareketi.hareket_turu == "FATURA GİRİŞ",
                StokHareketi.birim_maliyet > 0,
            )
            .order_by(StokHareketi.tarih.desc(), StokHareketi.id.desc())
            .limit(1)
        )
        if hareket is not None:
            return {
                "birim_maliyet": Decimal(str(hareket.birim_maliyet)),
                "kaynak": MALIYET_SON_ALIS,
                "aciklama": f"{hareket.belge_no or ''} ({hareket.tarih:%d.%m.%Y})".strip(),
            }
        return None

    @staticmethod
    def maliyet_onerisi(stok_id: int, depo_id: int | None) -> dict[str, Any] | None:
        with get_session() as session:
            return StokSayimService._maliyet_onerisi(session, stok_id, depo_id)

    @staticmethod
    def _fazla_maliyeti(session, veri: dict[str, Any], stok: StokKarti, depo_id: int) -> tuple[Decimal, str]:
        """Sayım fazlası satırının maliyeti; 0 / belirsiz maliyetle giriş yapılmaz."""
        girilen = veri.get("birim_maliyet")
        oneri = StokSayimService._maliyet_onerisi(session, stok.id, depo_id)
        if girilen not in (None, ""):
            maliyet = decimal(girilen, f"{stok.stok_kodu} birim maliyet", Decimal("0"))
            if maliyet <= 0:
                raise ValueError(
                    f"{stok.stok_kodu} — {stok.stok_adi}: sayım fazlası 0 maliyetle stoğa alınamaz; "
                    "geçerli bir birim maliyet girin."
                )
            kaynak = (veri.get("maliyet_kaynagi") or "").strip()
            if kaynak not in MALIYET_KAYNAKLARI or (
                kaynak != MALIYET_KULLANICI and (oneri is None or oneri["birim_maliyet"] != maliyet)
            ):
                kaynak = MALIYET_KULLANICI
            return maliyet, kaynak
        if oneri is None:
            raise ValueError(
                f"{stok.stok_kodu} — {stok.stok_adi}: sayım fazlası için geçerli maliyet bulunamadı "
                "(lot / alış yok). Sayım ekranında birim maliyeti girin."
            )
        return oneri["birim_maliyet"], oneri["kaynak"]

    # ------------------------------------------------------------------ numara / liste
    @staticmethod
    def fis_no() -> str:
        StokSayimService.schema_hazirla()
        with get_session() as session:
            return StokSayimService._fis_no(session)

    @staticmethod
    def _fis_no(session) -> str:
        from sqlalchemy import text

        onek = "SYM"
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            session.execute(text("SELECT pg_advisory_xact_lock(hashtext('cin_stok_sayim_fis_no'))"))
        from database.belge_no_sql import max_sayisal_kuyruk

        sira = max_sayisal_kuyruk(session, tablo="stok_sayim_fisleri", kolon="fis_no", onek=onek) + 1
        return f"{onek}{sira:06d}"

    @staticmethod
    def listele(
        *,
        bas: date | None = None,
        bit: date | None = None,
        depo_id: int | None = None,
        durum: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        StokSayimService.schema_hazirla()
        with get_session() as session:
            q = (
                select(StokSayimFisi)
                .options(selectinload(StokSayimFisi.depo), selectinload(StokSayimFisi.satirlar))
                .order_by(StokSayimFisi.fis_tarihi.desc(), StokSayimFisi.id.desc())
            )
            if bas:
                q = q.where(StokSayimFisi.fis_tarihi >= bas)
            if bit:
                q = q.where(StokSayimFisi.fis_tarihi <= bit)
            if depo_id:
                q = q.where(StokSayimFisi.depo_id == int(depo_id))
            if durum:
                q = q.where(StokSayimFisi.durum == durum)
            if limit:
                q = q.limit(int(limit))
            sonuc = []
            fisler = list(session.scalars(q).all())
            ozet = StokSayimService._hareket_ozeti(
                session, [f.fis_no for f in fisler if f.durum in UYGULANMIS_DURUMLAR])
            subeler = StokSayimService._sube_adlari(session)
            for f in fisler:
                satirlar = list(f.satirlar or [])
                eksik = sum((-Decimal(str(s.fark)) for s in satirlar if Decimal(str(s.fark or 0)) < 0), _SIFIR)
                fazla = sum((Decimal(str(s.fark)) for s in satirlar if Decimal(str(s.fark or 0)) > 0), _SIFIR)
                uygulanmis = f.durum in UYGULANMIS_DURUMLAR
                o = ozet.get(f.fis_no) if uygulanmis else None
                tahmini = False
                if o is None and f.durum == DURUM_TASLAK and satirlar:
                    # Taslak: tutarlar önizleme tahminidir (stok henüz değişmedi)
                    try:
                        on = StokSayimService._onizleme(session, f)
                        o = {"giris": on["giris_tutari"], "cikis": on["cikis_tutari"],
                             "eksik": on["maliyet_eksik_satir"]}
                        tahmini = True
                    except Exception:  # noqa: BLE001 — önizleme kurulamazsa tutar boş kalır
                        o = None
                sonuc.append(
                    {
                        "baslik": f.baslik or "",
                        "tutar_tahmini": tahmini,
                        "giris_tutari": _tutar(o["giris"]) if o else None,
                        "cikis_tutari": _tutar(o["cikis"]) if o else None,
                        "net_fark": _tutar(o["giris"] - o["cikis"]) if o else None,
                        "maliyet_eksik": bool(o and o["eksik"]),
                        "manuel_islendi": bool(f.muhasebe_islendi),
                        "manuel_islem_tarihi": f.muhasebe_islem_tarihi,
                        "manuel_belge_ref": f.muhasebe_belge_ref or "",
                        "id": f.id,
                        "fis_no": f.fis_no,
                        "tarih": f.fis_tarihi,
                        "depo": f.depo.ad if f.depo else "",
                        "sube_id": f.sube_id,
                        "sube": subeler.get(f.sube_id, ""),
                        "durum": f.durum,
                        "durum_etiket": StokSayimService.durum_etiketi(f.durum),
                        "satir": len(satirlar),
                        "eksik_miktar": eksik,
                        "fazla_miktar": fazla,
                        "aciklama": f.aciklama or "",
                        "eski_belge_no": f.eski_belge_no or "",
                        "donusturuldu": bool(f.eski_belge_no),
                    }
                )
            return sonuc

    @staticmethod
    def durum_etiketi(durum: str | None) -> str:
        return {
            DURUM_TASLAK: "Taslak",
            DURUM_IPTAL: "İptal",
            DURUM_FARK_VAR: "Uygulandı (fark var)",
            DURUM_TAMAM: "Uygulandı (fark yok)",
        }.get(durum or "", durum or "")

    @staticmethod
    def _sube_adlari(session) -> dict[int, str]:
        try:
            from database.models.sube import Sube

            return {int(s.id): s.sube_adi for s in session.scalars(select(Sube)).all()}
        except Exception:  # noqa: BLE001 — şube tablosu yoksa boş
            return {}

    @staticmethod
    def getir(fis_id: int) -> dict[str, Any]:
        StokSayimService.schema_hazirla()
        with get_session() as session:
            f = session.scalar(
                select(StokSayimFisi)
                .options(
                    selectinload(StokSayimFisi.depo),
                    selectinload(StokSayimFisi.satirlar).selectinload(StokSayimSatiri.stok),
                )
                .where(StokSayimFisi.id == int(fis_id))
            )
            if f is None:
                raise ValueError("Sayım fişi bulunamadı.")
            hareketler = {}
            for h in session.scalars(
                select(StokHareketi).where(
                    StokHareketi.belge_no == f.fis_no,
                    StokHareketi.hareket_turu.in_((HAREKET_GIRIS, HAREKET_CIKIS)),
                )
            ).all():
                d = hareketler.setdefault(int(h.stok_id), {"miktar": _SIFIR, "tutar": _SIFIR, "eksik": 0, "ids": []})
                isaret = 1 if h.hareket_turu == HAREKET_GIRIS else -1
                d["miktar"] += isaret * Decimal(str(h.miktar))
                d["tutar"] += isaret * Decimal(str(h.miktar)) * Decimal(str(h.birim_maliyet or 0))
                d["ids"].append(int(h.id))
                if Decimal(str(h.birim_maliyet or 0)) <= 0:
                    d["eksik"] += 1
            taslak = f.durum == DURUM_TASLAK
            onizleme = StokSayimService._onizleme(session, f) if taslak else None
            onizleme_satir = {r["stok_id"]: r for r in (onizleme["satirlar"] if onizleme else [])}
            satirlar = []
            for s in sorted(f.satirlar, key=lambda x: x.id):
                h = hareketler.get(int(s.stok_id))
                on = onizleme_satir.get(int(s.stok_id))
                if taslak:
                    fark_tutari = on["fark_tutari"] if on else None
                    yon = on["yon"] if on else ""
                    maliyet_eksik = bool(on and on["maliyet_eksik"])
                elif h:
                    fark_tutari = _tutar(h["tutar"])
                    yon = HAREKET_GIRIS if h["miktar"] > 0 else HAREKET_CIKIS
                    maliyet_eksik = bool(h["eksik"])
                else:
                    fark_tutari = _SIFIR if (s.sayilan_miktar is not None and f.durum in UYGULANMIS_DURUMLAR) else None
                    yon = "Hareket yok" if fark_tutari is not None else ""
                    maliyet_eksik = False
                satirlar.append(
                    {
                        "yon": yon,
                        "fark_tutari": fark_tutari,
                        "tutar_kesin": not taslak and h is not None,
                        "maliyet_eksik": maliyet_eksik,
                        "hareket_idleri": list(h["ids"]) if h else [],
                        "id": s.id,
                        "stok_id": s.stok_id,
                        "urun_kodu": s.stok.stok_kodu if s.stok else "",
                        "urun_adi": s.stok.stok_adi if s.stok else "",
                        "barkod": (s.stok.barkod if s.stok else "") or "",
                        "birim": (s.stok.birim if s.stok else "") or "Adet",
                        "sistem_miktar": s.sistem_miktar,
                        "sayilan_miktar": s.sayilan_miktar,
                        "fark": Decimal(str(s.fark or 0)),
                        "fark_nedeni": s.fark_nedeni or "",
                        "birim_maliyet": s.birim_maliyet,
                        "maliyet_kaynagi": s.maliyet_kaynagi or "",
                        "eski_fark": bool(s.eski_fark),
                        "cakisma_notu": s.cakisma_notu or "",
                        "deger_etkisi": h["tutar"] if h else None,
                    }
                )
            return {
                "id": f.id,
                "fis_no": f.fis_no,
                "tarih": f.fis_tarihi,
                "depo_id": f.depo_id,
                "depo": f.depo.ad if f.depo else "",
                "durum": f.durum,
                "durum_etiket": StokSayimService.durum_etiketi(f.durum),
                "aciklama": f.aciklama or "",
                "baslik": f.baslik or "",
                "sube_id": f.sube_id,
                "sube": StokSayimService._sube_adlari(session).get(f.sube_id, ""),
                "sayim_zamani": f.sayim_zamani,
                "uygulama_zamani": f.uygulama_zamani,
                "uygulayan": f.uygulayan or "",
                "iptal_zamani": f.iptal_zamani,
                "iptal_nedeni": f.iptal_nedeni or "",
                "eski_belge_tur": f.eski_belge_tur or "",
                "eski_belge_no": f.eski_belge_no or "",
                "donusturuldu": bool(f.eski_belge_no),
                "satirlar": satirlar,
                **StokSayimService._fis_toplamlari(session, f, onizleme),
                "manuel_islendi": bool(f.muhasebe_islendi),
                "manuel_islem_tarihi": f.muhasebe_islem_tarihi,
                "manuel_belge_ref": f.muhasebe_belge_ref or "",
                "manuel_kullanici": f.muhasebe_islem_kullanici or "",
                "manuel_islenen_giris": f.muhasebe_islenen_giris,
                "manuel_islenen_cikis": f.muhasebe_islenen_cikis,
            }

    @staticmethod
    def _fis_toplamlari(session, f: StokSayimFisi, onizleme: dict[str, Any] | None) -> dict[str, Any]:
        """Fiş altı özeti: taslakta önizleme, uygulanmışta kesinleşmiş hareket tutarları."""
        if onizleme is not None:
            return {
                "giris_tutari": onizleme["giris_tutari"], "cikis_tutari": onizleme["cikis_tutari"],
                "net_fark": onizleme["net_fark"], "maliyet_eksik_satir": onizleme["maliyet_eksik_satir"],
                "tutar_kesin": False,
            }
        if f.durum not in UYGULANMIS_DURUMLAR:
            return {"giris_tutari": None, "cikis_tutari": None, "net_fark": None,
                    "maliyet_eksik_satir": 0, "tutar_kesin": False}
        o = StokSayimService._hareket_ozeti(session, [f.fis_no]).get(f.fis_no) or {}
        giris, cikis = o.get("giris", _SIFIR), o.get("cikis", _SIFIR)
        return {"giris_tutari": _tutar(giris), "cikis_tutari": _tutar(cikis), "net_fark": _tutar(giris - cikis),
                "maliyet_eksik_satir": int(o.get("eksik", 0)), "tutar_kesin": True}

    @staticmethod
    def depo_stok_listesi(depo_id: int, sayim_zamani: datetime | None = None) -> list[dict[str, Any]]:
        """Depodaki stoklar ve sistem (PC) miktarları.

        ``sayim_zamani`` verilirse miktar o andaki bakiyedir (sonraki hareketler geri alınır): taslak fiş
        yeniden açıldığında diğer ürünler de fişin referans anına göre görünür.
        """
        with get_session() as session:
            satirlar = list(
                session.execute(
                    select(
                        StokLotu.stok_id,
                        func.coalesce(func.sum(StokLotu.kalan_miktar), 0),
                    )
                    .where(StokLotu.depo_id == int(depo_id))
                    .group_by(StokLotu.stok_id)
                ).all()
            )
            if sayim_zamani is not None:
                from database.stok_service import CIKIS_HAREKETLERI, GIRIS_HAREKETLERI

                duzelt: dict[int, Decimal] = {}
                for sid, tur, m in session.execute(
                    select(StokHareketi.stok_id, StokHareketi.hareket_turu, func.sum(StokHareketi.miktar))
                    .where(StokHareketi.depo_id == int(depo_id), StokHareketi.olusturma_tarihi > sayim_zamani)
                    .group_by(StokHareketi.stok_id, StokHareketi.hareket_turu)
                ).all():
                    m = Decimal(str(m or 0))
                    if tur in GIRIS_HAREKETLERI:
                        duzelt[int(sid)] = duzelt.get(int(sid), _SIFIR) - m
                    elif tur in CIKIS_HAREKETLERI:
                        duzelt[int(sid)] = duzelt.get(int(sid), _SIFIR) + m
                satirlar = [(sid, Decimal(str(m or 0)) + duzelt.get(int(sid), _SIFIR)) for sid, m in satirlar]
            sonuc = []
            for stok_id, miktar in satirlar:
                stok = session.get(StokKarti, int(stok_id))
                if not stok or not stok.aktif or getattr(stok, "is_deleted", False):
                    continue
                sonuc.append(
                    {
                        "stok_id": int(stok_id),
                        "urun_kodu": stok.stok_kodu,
                        "urun_adi": stok.stok_adi,
                        "birim": stok.birim,
                        "sistem_miktar": Decimal(str(miktar or 0)),
                    }
                )
            sonuc.sort(key=lambda x: x["urun_kodu"])
            return sonuc

    @staticmethod
    def urun_bul(metin: str, depo_id: int | None = None,
                 sayim_zamani: datetime | None = None) -> dict[str, Any] | None:
        """Barkod / stok kodu ile tek ürün (birim barkodu dahil); bulunamazsa None."""
        aranan = (metin or "").strip()
        if not aranan:
            return None
        from database.models.stok import StokBarkod

        with get_session() as session:
            stok = session.scalar(
                select(StokKarti).where(
                    StokKarti.is_deleted.is_(False),
                    (StokKarti.stok_kodu == aranan) | (StokKarti.barkod == aranan),
                )
            )
            carpan = Decimal("1")
            birim = None
            if stok is None:
                bk = session.scalar(select(StokBarkod).where(StokBarkod.barkod == aranan))
                if bk is not None:
                    stok = session.get(StokKarti, int(bk.stok_id))
                    if stok is not None and (bk.birim or "") != (stok.birim or ""):
                        b = session.scalar(
                            select(StokBirim).where(StokBirim.stok_id == stok.id, StokBirim.birim_adi == bk.birim)
                        )
                        if b is not None:
                            bulunan = StokService.birim_carpani_bul(stok, b.birim_adi, stok.birim or "Adet")
                            carpan, birim = (bulunan if bulunan is not None else Decimal(str(b.carpan))), b.birim_adi
            if stok is None:
                b = session.scalar(select(StokBirim).where(StokBirim.birim_barkod == aranan))
                if b is not None:
                    stok = session.get(StokKarti, int(b.stok_id))
                    bulunan = StokService.birim_carpani_bul(stok, b.birim_adi, stok.birim or "Adet")
                    carpan, birim = (bulunan if bulunan is not None else Decimal(str(b.carpan))), b.birim_adi
            if stok is None or getattr(stok, "is_deleted", False):
                return None
            sistem = _SIFIR
            if depo_id:
                sistem = StokSayimService._referans_sistem_miktari(session, int(stok.id), int(depo_id), sayim_zamani)
            return {
                "stok_id": int(stok.id),
                "urun_kodu": stok.stok_kodu,
                "barkod": stok.barkod or "",
                "urun_adi": stok.stok_adi,
                "birim": stok.birim or "Adet",
                "sistem_miktar": sistem,
                "okutulan_birim": birim,
                "okutulan_carpan": carpan,
            }

    @staticmethod
    def urun_ara(metin: str, depo_id: int | None = None, limit: int = 60,
                 sayim_zamani: datetime | None = None) -> list[dict[str, Any]]:
        """Ürün adı / kod / barkod ile kısmi, Türkçe harf duyarsız arama.

        Tüm stok kartlarında aranır (ekrandaki satırlarla sınırlı değil); stoğu sıfır/eksi olan kartlar da
        gelir. Her sonuçta seçili depodaki güncel PC miktarı vardır. Kimlik (``stok_id``) ile ayrılır:
        benzer isimli farklı kartlar karışmaz.
        """
        ham = (metin or "").strip()
        if not ham:
            return []
        from database.search_service import SearchService, tokenize_query

        if not tokenize_query(ham):
            return []
        sonuc = SearchService.search_stocks(ham, limit=min(max(1, int(limit)), 100), kapsam="tumu")
        kartlar = list(sonuc.get("urunler") or [])
        if not kartlar:
            return []
        idler = [int(k.id) for k in kartlar]
        miktar: dict[int, Decimal] = {}
        if depo_id:
            with get_session() as session:
                for sid in idler:
                    miktar[sid] = StokSayimService._referans_sistem_miktari(
                        session, sid, int(depo_id), sayim_zamani)
        return [
            {
                "stok_id": int(k.id),
                "urun_kodu": k.stok_kodu,
                "barkod": k.barkod or "",
                "urun_adi": k.stok_adi,
                "birim": k.birim or "Adet",
                "sistem_miktar": miktar.get(int(k.id), _SIFIR),
                "aktif": bool(k.aktif),
            }
            for k in kartlar
        ]

    @staticmethod
    def pc_miktarlari(depo_id: int, stok_idleri, sayim_zamani: datetime | None = None) -> dict[int, Decimal]:
        """Seçili depodaki PC miktarları (sayım referans anına göre); depo değişince fiş satırlarını yenilemek için."""
        with get_session() as session:
            return {
                int(i): StokSayimService._referans_sistem_miktari(session, int(i), int(depo_id), sayim_zamani)
                for i in stok_idleri
            }

    @staticmethod
    def stok_karti_var_mi(metin: str) -> bool:
        """Arama sonuçsuzsa: gerçekten kart yok mu (normal stok kartı akışına yönlendirmek için)."""
        return bool(StokSayimService.urun_ara(metin, None, 1))

    # ------------------------------------------------------------------ miktar
    @staticmethod
    def _referans_sistem_miktari(session, stok_id: int, depo_id: int, sayim_zamani: datetime | None) -> Decimal:
        """Depodaki güncel lot bakiyesi; referans zamandan sonra oluşan hareketler geri alınmış hâli."""
        from database.stok_service import CIKIS_HAREKETLERI, GIRIS_HAREKETLERI

        mevcut = Decimal(str(session.scalar(
            select(func.coalesce(func.sum(StokLotu.kalan_miktar), 0)).where(
                StokLotu.stok_id == stok_id, StokLotu.depo_id == depo_id
            )
        ) or 0))
        if sayim_zamani is None:
            return mevcut
        sonraki = session.execute(
            select(StokHareketi.hareket_turu, StokHareketi.miktar).where(
                StokHareketi.stok_id == stok_id,
                StokHareketi.depo_id == depo_id,
                StokHareketi.olusturma_tarihi > sayim_zamani,
            )
        ).all()
        for tur, miktar in sonraki:
            m = Decimal(str(miktar or 0))
            if tur in GIRIS_HAREKETLERI:
                mevcut -= m
            elif tur in CIKIS_HAREKETLERI:
                mevcut += m
        return mevcut

    @staticmethod
    def _sonraki_hareket_sayisi(session, stok_id: int, depo_id: int, sayim_zamani: datetime | None) -> int:
        if sayim_zamani is None:
            return 0
        return int(session.scalar(
            select(func.count()).select_from(StokHareketi).where(
                StokHareketi.stok_id == stok_id,
                StokHareketi.depo_id == depo_id,
                StokHareketi.olusturma_tarihi > sayim_zamani,
            )
        ) or 0)

    @staticmethod
    def _sayilan_temel(session, stok: StokKarti, veri: dict[str, Any]) -> Decimal | None:
        """Sayılan miktarı temel birime çevirir; boş (None / '') = sayılmadı."""
        ham = veri.get("sayilan_miktar")
        if ham is None or (isinstance(ham, str) and not ham.strip()):
            return None
        sayilan = decimal(ham, f"{stok.stok_kodu} sayılan", Decimal("0"))
        if sayilan < 0:
            raise ValueError(f"{stok.stok_kodu}: sayılan miktar negatif olamaz.")
        birim = (veri.get("birim") or "").strip()
        if birim and birim != (stok.birim or ""):
            b = session.scalar(
                select(StokBirim).where(StokBirim.stok_id == stok.id, StokBirim.birim_adi == birim)
            )
            if b is None:
                raise ValueError(f"{stok.stok_kodu}: «{birim}» birimi tanımlı değil.")
            bulunan = StokService.birim_carpani_bul(stok, birim, stok.birim or "Adet")
            if bulunan is None:
                raise ValueError(f"{stok.stok_kodu}: «{birim}» birimi temel birime bağlanamadı.")
            sayilan = sayilan * bulunan
        return sayilan

    # ------------------------------------------------------------------ taslak
    @staticmethod
    def taslak_kaydet(
        depo_id: int,
        fis_tarihi: date,
        satirlar: list[dict[str, Any]],
        aciklama: str | None = None,
        sube_id: int | None = None,
        sayim_zamani: datetime | None = None,
        fis_id: int | None = None,
        baslik: str | None = None,
    ) -> int:
        """Taslak kaydeder (stok DEĞİŞMEZ). ``fis_id`` verilirse mevcut taslak güncellenir.

        Satırlarda ``sayilan_miktar`` boş (None / '') ise ürün fişte «sayılmadı» olarak saklanır.
        """
        yazma_zorunlu("stok_duzenleme", "yeni_kayit")
        StokSayimService.schema_hazirla()
        with get_session() as session:
            return StokSayimService._taslak_yaz(
                session, depo_id, fis_tarihi, satirlar, aciklama, sube_id, sayim_zamani, fis_id, baslik
            )

    @staticmethod
    def _taslak_yaz(session, depo_id, fis_tarihi, satirlar, aciklama, sube_id, sayim_zamani, fis_id,
                    baslik=None) -> int:
        from database.sube_service import SubeService

        if not satirlar:
            raise ValueError("Sayım satırı yok.")
        depo = session.get(Depo, int(depo_id))
        if not depo:
            raise ValueError("Depo bulunamadı.")
        gorulen: set[int] = set()
        for v in satirlar:
            sid = int(v["stok_id"])
            if sid in gorulen:
                raise ValueError(
                    "Aynı ürün sayım fişinde birden fazla satırda: tek satırda toplam sayılan miktarı girin."
                )
            gorulen.add(sid)
        if fis_id:
            fis = session.scalar(
                select(StokSayimFisi).where(StokSayimFisi.id == int(fis_id)).with_for_update()
            )
            if fis is None:
                raise ValueError("Sayım fişi bulunamadı.")
            if fis.durum != DURUM_TASLAK:
                raise SayimUygulanmisHatasi(f"{fis.fis_no} taslak değil ({StokSayimService.durum_etiketi(fis.durum)}); değiştirilemez.")
            fis.fis_tarihi = fis_tarihi
            fis.depo_id = depo.id
            fis.aciklama = aciklama
            fis.baslik = (baslik or "").strip()[:150] or None
            fis.sayim_zamani = sayim_zamani or fis.sayim_zamani or datetime.now()
            fis.satirlar.clear()
            session.flush()
        else:
            sube_id = SubeService.transaction_subesi(session, sube_id)
            fis = StokSayimFisi(
                fis_no=StokSayimService._fis_no(session),
                sube_id=sube_id,
                fis_tarihi=fis_tarihi,
                depo_id=depo.id,
                durum=DURUM_TASLAK,
                aciklama=aciklama,
                baslik=(baslik or "").strip()[:150] or None,
                sayim_zamani=sayim_zamani or datetime.now(),
            )
            session.add(fis)
            session.flush()
        for veri in satirlar:
            stok = session.get(StokKarti, int(veri["stok_id"]))
            if not stok:
                raise ValueError("Stok kartı bulunamadı.")
            sayilan = StokSayimService._sayilan_temel(session, stok, veri)
            sistem = StokSayimService._referans_sistem_miktari(session, stok.id, depo.id, fis.sayim_zamani)
            fark = (sayilan - sistem) if sayilan is not None else _SIFIR
            maliyet = kaynak = None
            if fark > 0 and veri.get("birim_maliyet") not in (None, ""):
                maliyet = decimal(veri["birim_maliyet"], "Birim maliyet", Decimal("0"))
                kaynak = (veri.get("maliyet_kaynagi") or MALIYET_KULLANICI).strip()[:30]
            fis.satirlar.append(
                StokSayimSatiri(
                    stok_id=stok.id,
                    sistem_miktar=sistem,
                    sayilan_miktar=sayilan,
                    fark=fark,
                    fark_nedeni=(veri.get("fark_nedeni") or None) and str(veri["fark_nedeni"])[:200],
                    birim_maliyet=maliyet,
                    maliyet_kaynagi=kaynak,
                )
            )
        session.flush()
        return int(fis.id)

    # ------------------------------------------------------------------ uygula
    @staticmethod
    def uygula(fis_id: int) -> dict[str, Any]:
        """Taslak fişi stoğa uygular. Tek işlem; ikinci çağrı/ikinci terminal ek hareket üretmez."""
        yazma_zorunlu("stok_duzenleme", "yeni_kayit")
        StokSayimService.schema_hazirla()
        with get_session() as session:
            return StokSayimService._uygula(session, int(fis_id))

    @staticmethod
    def _uygula(session, fis_id: int) -> dict[str, Any]:
        fis = session.scalar(
            select(StokSayimFisi)
            .options(selectinload(StokSayimFisi.satirlar))
            .where(StokSayimFisi.id == fis_id)
            .with_for_update()
        )
        if fis is None:
            raise ValueError("Sayım fişi bulunamadı.")
        if fis.durum != DURUM_TASLAK:
            raise SayimUygulanmisHatasi(
                f"{fis.fis_no} zaten {StokSayimService.durum_etiketi(fis.durum).lower()}; tekrar uygulanamaz."
            )
        depo = session.get(Depo, fis.depo_id)
        if depo is None:
            raise ValueError("Depo bulunamadı.")
        sayim_zamani = fis.sayim_zamani
        sayilan_satirlar = [s for s in fis.satirlar if s.sayilan_miktar is not None]
        if not sayilan_satirlar:
            raise ValueError("Sayılan hiçbir satır yok; boş miktar 'sayılmadı' demektir. 0 yazılırsa sıfır sayılır.")
        fark_var = False
        cakisan = 0
        # Referanstan sonra hareket olan ürünlerin eski farkı sessizce güncel stoğa uygulanmaz.
        degisenler = StokSayimService._referans_degisenler(session, depo.id, sayim_zamani, sayilan_satirlar)
        if degisenler:
            raise SayimReferansDegistiHatasi(fis.fis_no, degisenler)
        for satir in sayilan_satirlar:
            stok = session.get(StokKarti, satir.stok_id)
            if not stok:
                raise ValueError("Stok kartı bulunamadı.")
            sistem = StokSayimService._referans_sistem_miktari(session, satir.stok_id, depo.id, sayim_zamani)
            satir.sistem_miktar = sistem
            satir.fark = Decimal(str(satir.sayilan_miktar)) - sistem
            satir.cakisma_notu = None
            if satir.fark != 0:
                fark_var = True
            if satir.fark > 0:
                maliyet, kaynak = StokSayimService._fazla_maliyeti(
                    session,
                    {"birim_maliyet": satir.birim_maliyet, "maliyet_kaynagi": satir.maliyet_kaynagi},
                    stok, depo.id,
                )
                satir.birim_maliyet, satir.maliyet_kaynagi = maliyet, kaynak
            else:
                satir.birim_maliyet = satir.maliyet_kaynagi = None
        session.flush()

        for satir in sayilan_satirlar:
            if satir.fark == 0:
                continue
            stok = session.get(StokKarti, satir.stok_id)
            if satir.fark > 0:
                lot = StokLotu(
                    stok_id=stok.id,
                    depo_id=depo.id,
                    lot_no=f"SAYIM-{fis.fis_no}-{stok.id}",
                    tedarikci="SAYIM",
                    giris_tarihi=fis.fis_tarihi,
                    kalan_miktar=satir.fark,
                    birim_maliyet=satir.birim_maliyet,
                )
                session.add(lot)
                session.flush()
                session.add(
                    StokHareketi(
                        sube_id=fis.sube_id,
                        tarih=fis.fis_tarihi,
                        hareket_turu=HAREKET_GIRIS,
                        belge_no=fis.fis_no,
                        stok_id=stok.id,
                        depo_id=depo.id,
                        lot_id=lot.id,
                        miktar=satir.fark,
                        birim_maliyet=satir.birim_maliyet,
                    )
                )
            else:
                gereken = abs(satir.fark)
                lotlar = list(
                    session.scalars(
                        select(StokLotu)
                        .where(
                            StokLotu.stok_id == stok.id,
                            StokLotu.depo_id == depo.id,
                            StokLotu.kalan_miktar > 0,
                        )
                        .order_by(StokLotu.giris_tarihi, StokLotu.id)
                        .with_for_update()
                    ).all()
                )
                mevcut = sum((Decimal(str(l.kalan_miktar)) for l in lotlar), _SIFIR)
                if mevcut < gereken:
                    raise ValueError(
                        f"{stok.stok_kodu}: sayım çıkışı için stok yetersiz "
                        f"(mevcut {mevcut}, fark {gereken})."
                    )
                kalan = gereken
                for lot in lotlar:
                    if kalan <= 0:
                        break
                    cikan = min(kalan, Decimal(str(lot.kalan_miktar)))
                    lot.kalan_miktar = Decimal(str(lot.kalan_miktar)) - cikan
                    kalan -= cikan
                    session.add(
                        StokHareketi(
                            sube_id=fis.sube_id,
                            tarih=fis.fis_tarihi,
                            hareket_turu=HAREKET_CIKIS,
                            belge_no=fis.fis_no,
                            stok_id=stok.id,
                            depo_id=depo.id,
                            lot_id=lot.id,
                            miktar=cikan,
                            birim_maliyet=lot.birim_maliyet,
                        )
                    )
        # Sayılmamış satırlar (sayılan None) fişte kalır ama işlenmez
        fis.durum = DURUM_FARK_VAR if fark_var else DURUM_TAMAM
        fis.uygulama_zamani = datetime.now()
        try:
            from database.session_manager import oturum

            fis.uygulayan = ((oturum.ad_soyad or oturum.kullanici_adi) or None)
        except Exception:  # noqa: BLE001
            fis.uygulayan = None
        session.flush()
        return {
            "fis_id": int(fis.id),
            "fis_no": fis.fis_no,
            "durum": fis.durum,
            "farkli_satir": sum(1 for s in sayilan_satirlar if s.fark != 0),
            "cakisan_satir": cakisan,
            "sayilmayan_satir": len(fis.satirlar) - len(sayilan_satirlar),
        }

    # ------------------------------------------------------------------ referans / önizleme
    @staticmethod
    def _referans_degisenler(session, depo_id: int, sayim_zamani: datetime | None, satirlar) -> list[dict[str, Any]]:
        """Sayım referansından sonra hareketi olan sayılmış satırlar (referans ve güncel miktarla)."""
        sonuc: list[dict[str, Any]] = []
        if sayim_zamani is None:
            return sonuc
        for s in satirlar:
            if s.sayilan_miktar is None:
                continue
            sonraki = StokSayimService._sonraki_hareket_sayisi(session, s.stok_id, depo_id, sayim_zamani)
            if not sonraki:
                continue
            stok = session.get(StokKarti, s.stok_id)
            sonuc.append(
                {
                    "stok_id": int(s.stok_id),
                    "urun_kodu": stok.stok_kodu if stok else "",
                    "urun_adi": stok.stok_adi if stok else "",
                    "sayilan_miktar": Decimal(str(s.sayilan_miktar)),
                    "referans_miktar": StokSayimService._referans_sistem_miktari(session, s.stok_id, depo_id, sayim_zamani),
                    "guncel_miktar": StokSayimService._referans_sistem_miktari(session, s.stok_id, depo_id, None),
                    "sonraki_hareket": sonraki,
                }
            )
        return sonuc

    @staticmethod
    def _fifo_simule(session, stok_id: int, depo_id: int, gereken: Decimal) -> tuple[Decimal, Decimal, bool]:
        """Çıkışın tüketeceği FIFO katmanlarının toplam maliyeti (stok değişmez).

        Dönüş: (tutar, karşılanamayan miktar, maliyeti belirsiz katman var mı).
        """
        lotlar = session.scalars(
            select(StokLotu)
            .where(StokLotu.stok_id == stok_id, StokLotu.depo_id == depo_id, StokLotu.kalan_miktar > 0)
            .order_by(StokLotu.giris_tarihi, StokLotu.id)
        ).all()
        kalan, tutar, belirsiz = gereken, _SIFIR, False
        for lot in lotlar:
            if kalan <= 0:
                break
            cikan = min(kalan, Decimal(str(lot.kalan_miktar)))
            maliyet = Decimal(str(lot.birim_maliyet or 0))
            if maliyet <= 0:
                belirsiz = True
            tutar += cikan * maliyet
            kalan -= cikan
        return tutar, max(kalan, _SIFIR), belirsiz

    @staticmethod
    def _hareket_ozeti(session, belge_nolari, stok_kosulu=None) -> dict[str, dict[str, Any]]:
        """Fiş bazında oluşan SAYIM GİRİŞ/ÇIKIŞ maliyet hareketlerinin kesinleşmiş tutarları (tek sorgu)."""
        nolar = sorted({n for n in belge_nolari if n})
        sonuc: dict[str, dict[str, Any]] = {
            n: {"giris": _SIFIR, "cikis": _SIFIR, "eksik": 0, "hareket_sayisi": 0} for n in nolar
        }
        # Satır (ürün) bazında NET: sonradan düzeltme hareketleri aynı üründe giriş/çıkış üretebilir; fiş toplamında
        # ürünün net etkisi sayılır (fazla ürün → giriş, eksik ürün → çıkış). Farklı ürünler birbirini kapatmaz.
        net: dict[tuple[str, int], Decimal] = {}
        for i in range(0, len(nolar), 500):
            parca = nolar[i:i + 500]
            satirlar = session.execute(
                select(
                    StokHareketi.belge_no,
                    StokHareketi.stok_id,
                    StokHareketi.hareket_turu,
                    func.coalesce(func.sum(StokHareketi.miktar * func.coalesce(StokHareketi.birim_maliyet, 0)), 0),
                    func.sum(case((func.coalesce(StokHareketi.birim_maliyet, 0) <= 0, 1), else_=0)),
                    func.count(StokHareketi.id),
                    func.coalesce(func.sum(StokHareketi.miktar), 0),
                )
                .where(
                    StokHareketi.belge_no.in_(parca),
                    StokHareketi.hareket_turu.in_((HAREKET_GIRIS, HAREKET_CIKIS)),
                    *([stok_kosulu] if stok_kosulu is not None else []),
                )
                .group_by(StokHareketi.belge_no, StokHareketi.stok_id, StokHareketi.hareket_turu)
            ).all()
            for belge, stok_id, tur, tutar, eksik, adet, miktar in satirlar:
                d = sonuc.setdefault(belge, {"giris": _SIFIR, "cikis": _SIFIR, "eksik": 0, "hareket_sayisi": 0})
                isaret = 1 if tur == HAREKET_GIRIS else -1
                net[(belge, int(stok_id))] = net.get((belge, int(stok_id)), _SIFIR) + isaret * Decimal(str(tutar or 0))
                d["brut_giris" if tur == HAREKET_GIRIS else "brut_cikis"] = (
                    d.get("brut_giris" if tur == HAREKET_GIRIS else "brut_cikis", _SIFIR) + Decimal(str(tutar or 0)))
                d["eksik"] += int(eksik or 0)
                d["hareket_sayisi"] += int(adet or 0)
        for (belge, _sid), t in net.items():
            d = sonuc[belge]
            if t > 0:
                d["giris"] += t
            else:
                d["cikis"] += -t
        return sonuc

    @staticmethod
    def _satir_tutari(session, stok: StokKarti, depo_id: int, fark: Decimal, birim_maliyet=None, kaynak=None):
        """Tek satırın parasal farkı. Fazla: miktar × doğrulanmış giriş maliyeti; eksik: tüketilecek FIFO
        katmanlarının toplam maliyeti (negatif). Maliyet bulunamazsa tutar ``None`` (sıfır sayılmaz).

        Dönüş: (birim_maliyet, maliyet_kaynağı, işaretli tutar | None, eksiklik nedeni).
        """
        tutar = None
        neden = ""
        yeni_maliyet, yeni_kaynak = None, None
        if fark > 0:
            try:
                yeni_maliyet, yeni_kaynak = StokSayimService._fazla_maliyeti(
                    session, {"birim_maliyet": birim_maliyet, "maliyet_kaynagi": kaynak}, stok, depo_id)
                tutar = fark * yeni_maliyet
            except ValueError as hata:
                neden = str(hata)
        elif fark < 0:
            toplam, bulunamayan, belirsiz = StokSayimService._fifo_simule(session, stok.id, depo_id, abs(fark))
            yeni_kaynak = "FIFO"
            if bulunamayan > 0:
                neden = f"Çıkış için depoda yeterli stok katmanı yok (eksik {bulunamayan.normalize():f})."
            elif belirsiz:
                neden = "Tüketilecek FIFO katmanında maliyet yok."
            else:
                tutar = -toplam
                yeni_maliyet = toplam / abs(fark)
        return yeni_maliyet, yeni_kaynak, tutar, neden

    @staticmethod
    def tutar_tahmini(stok_id: int, depo_id: int, fark, birim_maliyet=None, maliyet_kaynagi=None) -> dict[str, Any]:
        """Sayım ekranı için canlı «Fark Tutarı (TL)» (stok ve kayıt DEĞİŞMEZ)."""
        fark = Decimal(str(fark))
        with get_session() as session:
            stok = session.get(StokKarti, int(stok_id))
            if stok is None:
                raise ValueError("Stok kartı bulunamadı.")
            maliyet, kaynak, tutar, neden = StokSayimService._satir_tutari(
                session, stok, int(depo_id), fark, birim_maliyet, maliyet_kaynagi)
        return {
            "birim_maliyet": maliyet, "maliyet_kaynagi": kaynak or "",
            "tutar": _tutar(tutar) if tutar is not None else None,
            "maliyet_eksik": fark != 0 and tutar is None, "not": neden,
            "yon": HAREKET_GIRIS if fark > 0 else (HAREKET_CIKIS if fark < 0 else "Hareket yok"),
        }

    @staticmethod
    def _onizleme(session, fis: StokSayimFisi) -> dict[str, Any]:
        """Taslak fişin yalnız SAYILMIŞ satırları için giriş/çıkış önizlemesi (stok DEĞİŞMEZ)."""
        depo = session.get(Depo, fis.depo_id)
        sayilanlar = sorted((s for s in fis.satirlar if s.sayilan_miktar is not None), key=lambda x: x.id)
        degisen = {r["stok_id"]: r for r in StokSayimService._referans_degisenler(
            session, fis.depo_id, fis.sayim_zamani, sayilanlar)}
        satirlar: list[dict[str, Any]] = []
        giris = cikis = _SIFIR
        eksik = hareketli = 0
        for s in sayilanlar:
            stok = session.get(StokKarti, s.stok_id)
            sistem = StokSayimService._referans_sistem_miktari(session, s.stok_id, fis.depo_id, fis.sayim_zamani)
            sayilan = Decimal(str(s.sayilan_miktar))
            fark = sayilan - sistem
            birim_maliyet, kaynak, tutar, neden = StokSayimService._satir_tutari(
                session, stok, fis.depo_id, fark, s.birim_maliyet, s.maliyet_kaynagi)
            if fark != 0:
                hareketli += 1
            if fark != 0 and tutar is None:
                eksik += 1
            elif tutar is not None:
                if tutar > 0:
                    giris += tutar
                else:
                    cikis += -tutar
            satirlar.append(
                {
                    "satir_id": int(s.id),
                    "stok_id": int(s.stok_id),
                    "urun_kodu": stok.stok_kodu if stok else "",
                    "urun_adi": stok.stok_adi if stok else "",
                    "birim": (stok.birim if stok else "") or "Adet",
                    "sistem_miktar": sistem,
                    "sayilan_miktar": sayilan,
                    "fark": fark,
                    "yon": HAREKET_GIRIS if fark > 0 else (HAREKET_CIKIS if fark < 0 else "Hareket yok"),
                    "birim_maliyet": birim_maliyet,
                    "maliyet_kaynagi": kaynak or "",
                    "fark_tutari": _tutar(tutar) if tutar is not None else None,
                    "maliyet_eksik": fark != 0 and tutar is None,
                    "maliyet_notu": neden,
                    "referans_degisti": int(s.stok_id) in degisen,
                }
            )
        toplam_satir = len(fis.satirlar)
        engeller = []
        if not sayilanlar:
            engeller.append("Sayılan hiçbir satır yok.")
        if degisen:
            engeller.append(f"{len(degisen)} üründe sayım referansından sonra stok hareketi oldu.")
        if eksik:
            engeller.append(f"{eksik} satırda maliyet bulunamadı / belirsiz.")
        return {
            "fis_id": int(fis.id),
            "fis_no": fis.fis_no,
            "depo": depo.ad if depo else "",
            "durum": fis.durum,
            "sayim_zamani": fis.sayim_zamani,
            "satirlar": satirlar,
            "sayilan_satir": len(sayilanlar),
            "sayilmayan_satir": toplam_satir - len(sayilanlar),
            "hareketli_satir": hareketli,
            "giris_tutari": _tutar(giris),
            "cikis_tutari": _tutar(cikis),
            "net_fark": _tutar(giris - cikis),
            "maliyet_eksik_satir": eksik,
            "referans_degisenler": list(degisen.values()),
            "engeller": engeller,
            "uygulanabilir": not engeller,
            "kesin": False,
        }

    @staticmethod
    def onizleme(fis_id: int) -> dict[str, Any]:
        """«Sayımı Uygula» öncesi: yalnız sayılmış satırların giriş/çıkış önizlemesi ve özeti."""
        StokSayimService.schema_hazirla()
        with get_session() as session:
            fis = session.scalar(
                select(StokSayimFisi).options(selectinload(StokSayimFisi.satirlar))
                .where(StokSayimFisi.id == int(fis_id))
            )
            if fis is None:
                raise ValueError("Sayım fişi bulunamadı.")
            if fis.durum != DURUM_TASLAK:
                raise SayimUygulanmisHatasi(
                    f"{fis.fis_no} taslak değil ({StokSayimService.durum_etiketi(fis.durum)}); önizleme yalnız taslak içindir."
                )
            return StokSayimService._onizleme(session, fis)

    @staticmethod
    def referansi_yenile(fis_id: int) -> dict[str, Any]:
        """Taslağın referans anını şimdiye alır; PC miktarlarını güncel stokla yeniden okur.

        Sayılan miktarlar KORUNUR (kullanıcı güncel miktarla yeniden doğrular); stok değişmez.
        """
        yazma_zorunlu("stok_duzenleme", "yeni_kayit")
        StokSayimService.schema_hazirla()
        with get_session() as session:
            fis = session.scalar(
                select(StokSayimFisi).options(selectinload(StokSayimFisi.satirlar))
                .where(StokSayimFisi.id == int(fis_id)).with_for_update()
            )
            if fis is None:
                raise ValueError("Sayım fişi bulunamadı.")
            if fis.durum != DURUM_TASLAK:
                raise SayimUygulanmisHatasi(f"{fis.fis_no} taslak değil; referansı yenilenemez.")
            degisenler = []
            for s in fis.satirlar:
                yeni = StokSayimService._referans_sistem_miktari(session, s.stok_id, fis.depo_id, None)
                eski = Decimal(str(s.sistem_miktar)) if s.sistem_miktar is not None else None
                if eski is None or eski != yeni:
                    stok = session.get(StokKarti, s.stok_id)
                    degisenler.append({"urun_kodu": stok.stok_kodu if stok else "", "eski": eski, "yeni": yeni})
                s.sistem_miktar = yeni
                s.cakisma_notu = None
                if s.sayilan_miktar is not None:
                    s.fark = Decimal(str(s.sayilan_miktar)) - yeni
            fis.sayim_zamani = datetime.now()
            session.flush()
            return {"fis_no": fis.fis_no, "degisen_satir": len(degisenler), "degisenler": degisenler}

    # ------------------------------------------------------------------ manuel muhasebe takibi
    @staticmethod
    def manuel_isle(fis_idleri, belge_ref: str = "", islem_tarihi: date | None = None) -> dict[str, Any]:
        """Uygulanmış fişleri «Manuel İşlendi» işaretler. Yalnız takip: stok / muhasebe / kasa / banka kaydı üretmez."""
        yazma_zorunlu("stok_duzenleme", "yeni_kayit")
        StokSayimService.schema_hazirla()
        idler = sorted({int(i) for i in fis_idleri})
        if not idler:
            raise ValueError("Fiş seçin.")
        islenen, zaten, reddedilen = [], [], []
        with get_session() as session:
            fisler = list(session.scalars(select(StokSayimFisi).where(StokSayimFisi.id.in_(idler)).with_for_update()).all())
            ozet = StokSayimService._hareket_ozeti(session, [f.fis_no for f in fisler])
            try:
                from database.session_manager import oturum

                kullanici = (oturum.ad_soyad or oturum.kullanici_adi) or None
            except Exception:  # noqa: BLE001
                kullanici = None
            zaman = datetime.combine(islem_tarihi, datetime.now().time()) if islem_tarihi else datetime.now()
            for f in fisler:
                if f.durum not in UYGULANMIS_DURUMLAR:
                    reddedilen.append(f.fis_no)
                    continue
                if f.muhasebe_islendi:
                    zaten.append(f.fis_no)
                    continue
                o = ozet.get(f.fis_no) or {"giris": _SIFIR, "cikis": _SIFIR}
                f.muhasebe_islendi = True
                f.muhasebe_islem_tarihi = zaman
                f.muhasebe_belge_ref = (belge_ref or "").strip()[:100] or None
                f.muhasebe_islem_kullanici = kullanici
                f.muhasebe_islenen_giris = _tutar(o["giris"])
                f.muhasebe_islenen_cikis = _tutar(o["cikis"])
                islenen.append(f.fis_no)
            session.flush()
        return {"islenen": islenen, "zaten_islenmis": zaten, "uygun_degil": reddedilen}

    @staticmethod
    def manuel_isaret_kaldir(fis_idleri) -> dict[str, Any]:
        """Yalnız takip işaretini kaldırır (stok / muhasebe etkisi yok)."""
        yazma_zorunlu("stok_duzenleme", "yeni_kayit")
        StokSayimService.schema_hazirla()
        idler = sorted({int(i) for i in fis_idleri})
        if not idler:
            raise ValueError("Fiş seçin.")
        kaldirilan = []
        with get_session() as session:
            for f in session.scalars(select(StokSayimFisi).where(StokSayimFisi.id.in_(idler)).with_for_update()).all():
                if not f.muhasebe_islendi:
                    continue
                f.muhasebe_islendi = False
                f.muhasebe_islem_tarihi = None
                f.muhasebe_belge_ref = None
                f.muhasebe_islem_kullanici = None
                f.muhasebe_islenen_giris = None
                f.muhasebe_islenen_cikis = None
                kaldirilan.append(f.fis_no)
            session.flush()
        return {"kaldirilan": kaldirilan}

    # ------------------------------------------------------------------ iptal / düzelt / kalıcı sil
    @staticmethod
    def _fis_hareketleri(session, fis: StokSayimFisi) -> list[StokHareketi]:
        return list(
            session.scalars(
                select(StokHareketi).where(
                    StokHareketi.belge_no == fis.fis_no,
                    StokHareketi.hareket_turu.in_((HAREKET_GIRIS, HAREKET_CIKIS)),
                ).order_by(StokHareketi.id)
            ).all()
        )

    @staticmethod
    def _geri_alma_engelleri(session, fis: StokSayimFisi, hareketler: list[StokHareketi]) -> list[dict[str, Any]]:
        """Sayım fazlası lotundan sonra başka hareket (satış/çıkış) olduysa bağımlılık listesi (boşsa güvenli)."""
        engeller: list[dict[str, Any]] = []
        kendi_idler = {int(h.id) for h in hareketler}
        for h in hareketler:
            if h.hareket_turu != HAREKET_GIRIS or not h.lot_id:
                continue
            lot = session.get(StokLotu, int(h.lot_id))
            digerleri = list(
                session.scalars(
                    select(StokHareketi).where(StokHareketi.lot_id == int(h.lot_id), StokHareketi.id != h.id)
                ).all()
            )
            # Aynı fişin kendi (düzeltme) çıkışları geri alma sırasında lota geri yazılır
            baska = [d for d in digerleri if int(d.id) not in kendi_idler]
            kendi_cikis = sum((Decimal(str(d.miktar)) for d in digerleri if int(d.id) in kendi_idler
                               and d.hareket_turu == HAREKET_CIKIS), _SIFIR)
            beklenen = Decimal(str(h.miktar)) - kendi_cikis
            if lot is None or baska or Decimal(str(lot.kalan_miktar)) != beklenen:
                stok = session.get(StokKarti, int(h.stok_id))
                engeller.append({
                    "stok_id": int(h.stok_id), "urun_kodu": stok.stok_kodu if stok else "",
                    "urun_adi": stok.stok_adi if stok else "", "miktar": Decimal(str(h.miktar)),
                    "kalan": Decimal(str(lot.kalan_miktar)) if lot else None,
                    "sonraki": [f"{d.hareket_turu} {d.belge_no or ''} ({Decimal(str(d.miktar)).normalize():f})"
                                for d in baska][:5],
                })
        return engeller

    @staticmethod
    def _stok_etkisini_kaldir(session, fis: StokSayimFisi, hareketler: list[StokHareketi]) -> None:
        """Fişin SAYIM GİRİŞ/ÇIKIŞ hareketlerini ve fazla lotlarını geri alır (engeller önceden denetlenmiş olmalı)."""
        giris_lot_idler = {int(h.lot_id) for h in hareketler if h.hareket_turu == HAREKET_GIRIS and h.lot_id}
        for h in hareketler:
            if h.hareket_turu == HAREKET_CIKIS:
                lot = session.get(StokLotu, int(h.lot_id)) if h.lot_id else None
                if lot is not None:
                    lot.kalan_miktar = Decimal(str(lot.kalan_miktar)) + Decimal(str(h.miktar))
            session.delete(h)
        session.flush()
        for lid in giris_lot_idler:
            lot = session.get(StokLotu, lid)
            if lot is not None:
                session.delete(lot)
        session.flush()

    @staticmethod
    def _engel_metni(fis_no: str, engeller: list[dict[str, Any]]) -> str:
        ornek = "; ".join(
            f"{e['urun_kodu']} {e['urun_adi']} (sayım fazlası {e['miktar'].normalize():f}, lotta kalan "
            f"{e['kalan'].normalize():f})" + (f" ← {', '.join(e['sonraki'])}" if e["sonraki"] else "")
            if e["kalan"] is not None else f"{e['urun_kodu']} {e['urun_adi']}"
            for e in engeller[:4]
        )
        return (
            f"{fis_no} geri alınamaz: sayım fazlası stoğundan sonra satış/çıkış yapılmış ({len(engeller)} satır). "
            f"{ornek}. Satış belgesi, miktar, fiyat, tahsilat ve cari borç korunur. "
            "Satış tarihinde mevcut uygun stok yoksa tüketim başka lota bağlanamaz; "
            "sonraki tarihli veya kaldırılacak irsaliye geçmiş satışın kaynağı yapılmaz."
        )

    @staticmethod
    def _lot_ilk_giris(session, lot_id: int) -> StokHareketi | None:
        return session.scalar(
            select(StokHareketi)
            .where(
                StokHareketi.lot_id == int(lot_id),
                StokHareketi.hareket_turu.in_(tuple(GIRIS_HAREKETLERI)),
            )
            .order_by(StokHareketi.tarih, StokHareketi.id)
        )

    @staticmethod
    def _cikis_kaynagini_yenile(session, hareket: StokHareketi) -> None:
        """Satış satırının lot metnini ve FIFO maliyetini hareketlerden yeniler. Miktar ve fiyat değişmez."""
        from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
        from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri

        stok = session.get(StokKarti, int(hareket.stok_id))
        if stok is None or not hareket.belge_no:
            return
        hareketler = list(
            session.scalars(
                select(StokHareketi).where(
                    StokHareketi.belge_no == hareket.belge_no,
                    StokHareketi.stok_id == int(hareket.stok_id),
                    StokHareketi.hareket_turu == hareket.hareket_turu,
                ).order_by(StokHareketi.id)
            ).all()
        )
        miktar = sum((Decimal(str(h.miktar or 0)) for h in hareketler), _SIFIR)
        if miktar <= 0:
            return
        toplam = sum(
            (Decimal(str(h.miktar or 0)) * Decimal(str(h.birim_maliyet or 0)) for h in hareketler),
            _SIFIR,
        )
        maliyet = (toplam / miktar).quantize(Decimal("0.0001"))
        parcalar = []
        for h in hareketler:
            lot = session.get(StokLotu, int(h.lot_id)) if h.lot_id else None
            if lot is not None:
                parcalar.append(f"{lot.lot_no}:{Decimal(str(h.miktar)).normalize():f}")
        metin = ", ".join(parcalar)
        if hareket.hareket_turu == "FATURA ÇIKIŞ":
            fatura = session.scalar(select(SatisFaturasi).where(SatisFaturasi.fatura_no == hareket.belge_no))
            if fatura is None:
                return
            satirlar = list(
                session.scalars(
                    select(SatisFaturasiSatiri).where(
                        SatisFaturasiSatiri.fatura_id == fatura.id,
                        SatisFaturasiSatiri.urun_kodu == stok.stok_kodu,
                    )
                ).all()
            )
        elif hareket.hareket_turu == "İRSALİYE ÇIKIŞ":
            irs = session.scalar(select(SatisIrsaliyesi).where(SatisIrsaliyesi.irsaliye_no == hareket.belge_no))
            if irs is None:
                return
            satirlar = list(
                session.scalars(
                    select(SatisIrsaliyesiSatiri).where(
                        SatisIrsaliyesiSatiri.irsaliye_id == irs.id,
                        SatisIrsaliyesiSatiri.urun_kodu == stok.stok_kodu,
                    )
                ).all()
            )
        else:
            return
        for satir in satirlar:
            if hasattr(satir, "fifo_birim_maliyeti"):
                satir.fifo_birim_maliyeti = maliyet
            if hasattr(satir, "lot_cikisi") and len(metin) <= 100:
                satir.lot_cikisi = metin

    @staticmethod
    def _tuketimi_uygun_lota_bagla(session, fis: StokSayimFisi, hareketler: list[StokHareketi], *, yaz: bool) -> None:
        """Sayım lotundaki sonraki çıkışı, çıkış anında var olan aynı ürün/depo lotuna bağlar."""
        kendi = {int(h.id) for h in hareketler}
        izinli = {"FATURA ÇIKIŞ", "İRSALİYE ÇIKIŞ"}
        for giris in hareketler:
            if giris.hareket_turu != HAREKET_GIRIS or not giris.lot_id:
                continue
            kaynak = session.get(StokLotu, int(giris.lot_id))
            if kaynak is None:
                raise ValueError(f"{fis.fis_no} sayım lotu bulunamadı.")
            yabanci = [
                d for d in session.scalars(
                    select(StokHareketi).where(
                        StokHareketi.lot_id == int(giris.lot_id),
                        StokHareketi.id != int(giris.id),
                    ).order_by(StokHareketi.tarih, StokHareketi.id)
                ).all()
                if int(d.id) not in kendi
            ]
            if not yabanci:
                kendi_cikis = sum(
                    (
                        Decimal(str(d.miktar))
                        for d in session.scalars(
                            select(StokHareketi).where(
                                StokHareketi.lot_id == int(giris.lot_id),
                                StokHareketi.id.in_(kendi or {0}),
                                StokHareketi.hareket_turu == HAREKET_CIKIS,
                            )
                        ).all()
                    ),
                    _SIFIR,
                )
                beklenen = Decimal(str(giris.miktar)) - kendi_cikis
                if Decimal(str(kaynak.kalan_miktar or 0)) != beklenen:
                    raise ValueError(
                        f"{fis.fis_no} geri alınamaz: {kaynak.lot_no} lotunda kalan "
                        f"{Decimal(str(kaynak.kalan_miktar or 0)).normalize():f}, beklenen {beklenen.normalize():f}."
                    )
                continue
            kalanlar: dict[int, Decimal] = {}
            for cikis in yabanci:
                if cikis.hareket_turu not in izinli:
                    raise ValueError(
                        f"{fis.fis_no} geri alınamaz: {cikis.belge_no} ({cikis.hareket_turu}) "
                        f"sayım lotundan {Decimal(str(cikis.miktar)).normalize():f} kullanmış. "
                        "Bu çıkış türü güvenle yeniden bağlanamaz; satış belgesi korunur."
                    )
                ihtiyac = Decimal(str(cikis.miktar or 0))
                adaylar = list(
                    session.scalars(
                        select(StokLotu).where(
                            StokLotu.stok_id == int(cikis.stok_id),
                            StokLotu.depo_id == int(cikis.depo_id),
                            StokLotu.id != int(kaynak.id),
                            StokLotu.kalan_miktar > 0,
                        ).order_by(StokLotu.giris_tarihi, StokLotu.id)
                    ).all()
                )
                for aday in adaylar:
                    if ihtiyac <= 0:
                        break
                    ilk = StokSayimService._lot_ilk_giris(session, int(aday.id))
                    if ilk is None:
                        continue
                    if (ilk.tarih, int(ilk.id)) >= (cikis.tarih, int(cikis.id)):
                        continue
                    if aday.giris_tarihi and cikis.tarih and aday.giris_tarihi > cikis.tarih:
                        continue
                    mevcut = kalanlar.get(int(aday.id), Decimal(str(aday.kalan_miktar or 0)))
                    if mevcut <= 0:
                        continue
                    al = ihtiyac if ihtiyac <= mevcut else mevcut
                    kalanlar[int(aday.id)] = mevcut - al
                    ihtiyac -= al
                    if not yaz:
                        continue
                    kaynak.kalan_miktar = Decimal(str(kaynak.kalan_miktar or 0)) + al
                    aday.kalan_miktar = Decimal(str(aday.kalan_miktar or 0)) - al
                    if al == Decimal(str(cikis.miktar or 0)) and ihtiyac <= 0:
                        cikis.lot_id = aday.id
                        cikis.birim_maliyet = aday.birim_maliyet
                    else:
                        cikis.miktar = Decimal(str(cikis.miktar or 0)) - al
                        session.add(
                            StokHareketi(
                                tarih=cikis.tarih,
                                hareket_turu=cikis.hareket_turu,
                                belge_no=cikis.belge_no,
                                stok_id=cikis.stok_id,
                                depo_id=cikis.depo_id,
                                lot_id=aday.id,
                                miktar=al,
                                birim_maliyet=aday.birim_maliyet,
                                sube_id=cikis.sube_id,
                            )
                        )
                    StokSayimService._cikis_kaynagini_yenile(session, cikis)
                if ihtiyac > Decimal("0.00005"):
                    raise ValueError(
                        f"{fis.fis_no} geri alınamaz: {cikis.belge_no} satış/çıkışında kullanılan "
                        f"{Decimal(str(cikis.miktar)).normalize():f} için satış tarihinde mevcut uygun stok kalmamış. "
                        f"Eksik {ihtiyac.normalize():f}. Sonraki irsaliye geçmiş satışın kaynağı yapılmaz; "
                        "satış belgesi, miktar, fiyat ve cari borç korunur."
                    )
            if yaz:
                session.flush()
                for cikis in yabanci:
                    StokSayimService._cikis_kaynagini_yenile(session, cikis)

    @staticmethod
    def _muhasebe_bagi(session, fis: StokSayimFisi, muhasebe_coz: bool, neden: str) -> list[str]:
        """Bağlı mahsup/sonuçlandırma varsa: onay yoksa SayimMuhasebeBagliHatasi, onaylıysa ters kayıtla çözer."""
        from database import stok_sayim_muhasebe_service as ms

        baglar = ms.bagimliliklar(session, fis)
        if not baglar:
            return []
        if not muhasebe_coz:
            raise ms.SayimMuhasebeBagliHatasi(fis.fis_no, baglar)
        return ms.bagimliliklari_coz(session, fis, f"Sayım {fis.fis_no}: {neden}")

    @staticmethod
    def _gunluge_yaz(islem: str, fis_id: int, fis_no: str, neden: str, ayrinti: dict[str, Any], amount=None) -> None:
        """İşlem günlüğü (kim/ne zaman/hangi kayıt). Günlük hatası işlemi bozmaz."""
        try:
            from database.deleted_record_service import safe_log_cancel_snapshot

            safe_log_cancel_snapshot(
                "STOK_SAYIM", int(fis_id), note=neden, reason=f"Sayım {islem}",
                snapshot={"islem": islem, **ayrinti}, record_code=fis_no, record_title=f"Stok sayım {fis_no}",
                amount=amount, module="stok",
            )
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def iptal(fis_id: int, neden: str, *, muhasebe_coz: bool = False) -> dict[str, Any]:
        """Uygulanmış fişin stok etkisini geri alır.

        Sayım lotu sonraki satışta kullanıldıysa, satış tarihinde mevcut uygun lota bağlanabiliyorsa
        tüketim oraya alınır; satış miktarı, fiyatı, tahsilatı ve cari borç değişmez.
        Bağlanamazsa işlem durur.

        Bağlı mahsup/sonuçlandırma kaydı varsa ``muhasebe_coz=True`` onayı gerekir (ters kayıt oluşur)."""
        yazma_zorunlu("stok_duzenleme", "iptal")
        neden = (neden or "").strip()
        if not neden:
            raise ValueError("İptal nedeni yazın.")
        StokSayimService.schema_hazirla()
        with get_session() as session:
            fis = session.scalar(
                select(StokSayimFisi).where(StokSayimFisi.id == int(fis_id)).with_for_update()
            )
            if fis is None:
                raise ValueError("Sayım fişi bulunamadı.")
            if fis.durum == DURUM_IPTAL:
                raise SayimUygulanmisHatasi(f"{fis.fis_no} zaten iptal edilmiş.")
            if fis.durum == DURUM_TASLAK:
                fis.durum = DURUM_IPTAL
                fis.iptal_zamani = datetime.now()
                fis.iptal_nedeni = neden[:300]
                return {"fis_no": fis.fis_no, "stok_geri_alindi": False}
            hareketler = StokSayimService._fis_hareketleri(session, fis)
            engeller = StokSayimService._geri_alma_engelleri(session, fis, hareketler)
            if engeller:
                StokSayimService._tuketimi_uygun_lota_bagla(session, fis, hareketler, yaz=True)
                hareketler = StokSayimService._fis_hareketleri(session, fis)
                engeller = StokSayimService._geri_alma_engelleri(session, fis, hareketler)
            if engeller:
                raise ValueError(StokSayimService._engel_metni(fis.fis_no, engeller))
            cozulen = StokSayimService._muhasebe_bagi(session, fis, muhasebe_coz, neden)
            StokSayimService._stok_etkisini_kaldir(session, fis, hareketler)
            fis.durum = DURUM_IPTAL
            fis.iptal_zamani = datetime.now()
            fis.iptal_nedeni = neden[:300]
            session.flush()
            sonuc = {"fis_no": fis.fis_no, "stok_geri_alindi": True, "manuel_islenmis": bool(fis.muhasebe_islendi),
                     "muhasebe_cozulen": cozulen}
            if fis.muhasebe_islendi:
                sonuc["islenen_net"] = _tutar(Decimal(str(fis.muhasebe_islenen_giris or 0))
                                              - Decimal(str(fis.muhasebe_islenen_cikis or 0)))
                sonuc["uyari"] = (
                    f"{fis.fis_no} daha önce «Manuel İşlendi» olarak işaretlenmişti (net {sonuc['islenen_net']} TL). "
                    "Fiş iptal edildi; önceki muhasebe özeti değişti, kaydınızı düzeltin."
                )
            gunluk = (fis.id, fis.fis_no, cozulen)
        StokSayimService._gunluge_yaz("iptal", gunluk[0], gunluk[1], neden, {"muhasebe_cozulen": gunluk[2]})
        return sonuc

    # ------------------------------------------------------------------ düzelt
    @staticmethod
    def duzelt(
        fis_id: int, satirlar: list[dict[str, Any]], neden: str, *, muhasebe_coz: bool = False,
    ) -> dict[str, Any]:
        """Uygulanmış sayımda sayılan miktarı düzeltir. Eski fark yeniden eklenmez: yalnız FARKIN DEĞİŞİMİ
        (yeni fark − eski fark) SAYIM GİRİŞ/ÇIKIŞ olarak yazılır; PC (sistem) miktarı fişte sabit kalır.

        Örnek: PC 20, sayılan 30 (+10 uygulandı) → 25'e düzeltilirse 5 çıkış yazılır; toplam etki +5.
        """
        yazma_zorunlu("stok_duzenleme", "duzenleme")
        neden = (neden or "").strip()
        if not neden:
            raise ValueError("Düzeltme nedeni yazın.")
        if not satirlar:
            raise ValueError("Düzeltilecek satır yok.")
        StokSayimService.schema_hazirla()
        degisen: list[dict[str, Any]] = []
        with get_session() as session:
            fis = session.scalar(
                select(StokSayimFisi).options(selectinload(StokSayimFisi.satirlar))
                .where(StokSayimFisi.id == int(fis_id)).with_for_update()
            )
            if fis is None:
                raise ValueError("Sayım fişi bulunamadı.")
            if fis.durum not in UYGULANMIS_DURUMLAR:
                raise SayimUygulanmisHatasi(f"{fis.fis_no} uygulanmış değil; taslak doğrudan güncellenir.")
            if fis.eski_belge_no:
                raise ValueError("Geçmiş sayım kaydından dönüştürülen fiş düzeltilemez; gerekirse yeni sayım yapın.")
            depo = session.get(Depo, fis.depo_id)
            # Hepsi önceden doğrulanır; hata olursa hiçbir şey yazılmaz
            plan: list[tuple[StokSayimSatiri, Decimal, Decimal, dict[str, Any]]] = []
            mevcut = {int(s.stok_id): s for s in fis.satirlar}
            gorulen: set[int] = set()
            for r in satirlar:
                sid = int(r["stok_id"])
                if sid in gorulen:
                    raise ValueError("Aynı ürün düzeltme listesinde birden fazla kez var.")
                gorulen.add(sid)
                yeni = decimal(r.get("sayilan_miktar"), "Sayılan", Decimal("0"))
                if r.get("sayilan_miktar") in (None, ""):
                    raise ValueError("Sayılan boş olamaz; sıfır için 0 yazın.")
                if yeni < 0:
                    raise ValueError("Sayılan miktar negatif olamaz.")
                stok = session.get(StokKarti, sid)
                if stok is None:
                    raise ValueError("Stok kartı bulunamadı.")
                s = mevcut.get(sid)
                if s is None:
                    sistem = StokSayimService._referans_sistem_miktari(session, sid, depo.id, None)
                    s = StokSayimSatiri(fis_id=fis.id, stok_id=sid, sistem_miktar=sistem, sayilan_miktar=None, fark=_SIFIR)
                    eski = _SIFIR
                else:
                    sistem = Decimal(str(s.sistem_miktar or 0))
                    eski = Decimal(str(s.fark or 0)) if s.sayilan_miktar is not None else _SIFIR
                yeni_fark = yeni - sistem
                delta = yeni_fark - eski
                if delta == 0 and s.sayilan_miktar is not None:
                    continue
                plan.append((s, yeni, delta, r))
            if not plan:
                return {"fis_no": fis.fis_no, "degisen_satir": 0, "satirlar": []}
            cozulen = StokSayimService._muhasebe_bagi(session, fis, muhasebe_coz, f"düzeltme: {neden}")
            for s, yeni, delta, r in plan:
                stok = session.get(StokKarti, int(s.stok_id))
                sistem = Decimal(str(s.sistem_miktar or 0))
                eski_sayilan = s.sayilan_miktar
                if delta > 0:
                    maliyet, kaynak = StokSayimService._fazla_maliyeti(
                        session, {"birim_maliyet": r.get("birim_maliyet") or s.birim_maliyet,
                                  "maliyet_kaynagi": r.get("maliyet_kaynagi") or s.maliyet_kaynagi}, stok, depo.id)
                    lot = StokLotu(
                        stok_id=stok.id, depo_id=depo.id,
                        lot_no=f"SAYIM-{fis.fis_no}-{stok.id}-D{datetime.now():%H%M%S%f}",
                        tedarikci="SAYIM", giris_tarihi=fis.fis_tarihi, kalan_miktar=delta, birim_maliyet=maliyet)
                    session.add(lot)
                    session.flush()
                    session.add(StokHareketi(
                        sube_id=fis.sube_id, tarih=fis.fis_tarihi, hareket_turu=HAREKET_GIRIS, belge_no=fis.fis_no,
                        stok_id=stok.id, depo_id=depo.id, lot_id=lot.id, miktar=delta, birim_maliyet=maliyet))
                    s.birim_maliyet, s.maliyet_kaynagi = maliyet, kaynak
                elif delta < 0:
                    StokSayimService._fifo_cikis(session, fis, depo, stok, abs(delta))
                s.sayilan_miktar = yeni
                s.fark = yeni - sistem
                not_ = f"Düzeltme {datetime.now():%d.%m.%Y}: sayılan {eski_sayilan if eski_sayilan is not None else '—'} → {yeni}"
                s.fark_nedeni = ((f"{s.fark_nedeni} | " if s.fark_nedeni else "") + not_)[:200]
                if s.id is None:
                    session.add(s)
                degisen.append({"stok_id": int(s.stok_id), "urun_kodu": stok.stok_kodu, "eski_sayilan": eski_sayilan,
                                "yeni_sayilan": yeni, "delta": delta})
            session.flush()
            fis.durum = DURUM_FARK_VAR if any(
                Decimal(str(x.fark or 0)) != 0 for x in fis.satirlar if x.sayilan_miktar is not None) else DURUM_TAMAM
            fis_id_, fis_no_ = fis.id, fis.fis_no
        StokSayimService._gunluge_yaz(
            "düzeltme", fis_id_, fis_no_, neden,
            {"satirlar": [{k: str(v) for k, v in d.items()} for d in degisen], "muhasebe_cozulen": cozulen})
        return {"fis_no": fis_no_, "degisen_satir": len(degisen), "satirlar": degisen, "muhasebe_cozulen": cozulen}

    @staticmethod
    def _fifo_cikis(session, fis: StokSayimFisi, depo: Depo, stok: StokKarti, gereken: Decimal) -> None:
        lotlar = list(
            session.scalars(
                select(StokLotu).where(StokLotu.stok_id == stok.id, StokLotu.depo_id == depo.id,
                                       StokLotu.kalan_miktar > 0)
                .order_by(StokLotu.giris_tarihi, StokLotu.id).with_for_update()
            ).all()
        )
        mevcut = sum((Decimal(str(l.kalan_miktar)) for l in lotlar), _SIFIR)
        if mevcut < gereken:
            raise ValueError(f"{stok.stok_kodu}: sayım çıkışı için stok yetersiz (mevcut {mevcut}, fark {gereken}).")
        kalan = gereken
        for lot in lotlar:
            if kalan <= 0:
                break
            cikan = min(kalan, Decimal(str(lot.kalan_miktar)))
            lot.kalan_miktar = Decimal(str(lot.kalan_miktar)) - cikan
            kalan -= cikan
            session.add(StokHareketi(
                sube_id=fis.sube_id, tarih=fis.fis_tarihi, hareket_turu=HAREKET_CIKIS, belge_no=fis.fis_no,
                stok_id=stok.id, depo_id=depo.id, lot_id=lot.id, miktar=cikan, birim_maliyet=lot.birim_maliyet))

    # ------------------------------------------------------------------ kalıcı sil
    @staticmethod
    def silme_ozeti(fis_id: int) -> dict[str, Any]:
        """Kalıcı silme öncesi kullanıcıya gösterilecek etki (kayıt DEĞİŞMEZ)."""
        StokSayimService.schema_hazirla()
        from database import stok_sayim_muhasebe_service as ms

        with get_session() as session:
            fis = session.scalar(
                select(StokSayimFisi).options(selectinload(StokSayimFisi.satirlar)).where(StokSayimFisi.id == int(fis_id))
            )
            if fis is None:
                raise ValueError("Sayım fişi bulunamadı.")
            uygulanmis = fis.durum in UYGULANMIS_DURUMLAR
            hareketler = StokSayimService._fis_hareketleri(session, fis) if uygulanmis else []
            engeller = StokSayimService._geri_alma_engelleri(session, fis, hareketler) if uygulanmis else []
            baglanamadi = ""
            if engeller:
                try:
                    StokSayimService._tuketimi_uygun_lota_bagla(session, fis, hareketler, yaz=False)
                    engeller = []
                except ValueError as hata:
                    baglanamadi = str(hata)
            ozet = StokSayimService._hareket_ozeti(session, [fis.fis_no]).get(fis.fis_no) if uygulanmis else None
            baglar = ms.bagimliliklar(session, fis) if uygulanmis else []
            engel_metinleri = []
            if fis.eski_belge_no:
                engel_metinleri.append(
                    "Geçmiş sayım kaydından dönüştürülmüş fiş kalıcı silinemez (arşiv kaydı korunur); gerekirse iptal edin.")
            if baglanamadi:
                engel_metinleri.append(baglanamadi)
            elif engeller:
                engel_metinleri.append(StokSayimService._engel_metni(fis.fis_no, engeller))
            return {
                "fis_id": int(fis.id), "fis_no": fis.fis_no, "durum": fis.durum,
                "durum_etiket": StokSayimService.durum_etiketi(fis.durum), "satir": len(fis.satirlar),
                "hareket": len(hareketler), "giris_tutari": _tutar(ozet["giris"]) if ozet else _SIFIR,
                "cikis_tutari": _tutar(ozet["cikis"]) if ozet else _SIFIR, "muhasebe_baglari": baglar,
                "engeller": engel_metinleri, "silinebilir": not engel_metinleri,
                "stok_etkisi_kalkacak": uygulanmis,
            }

    @staticmethod
    def _yedek_yaz(snapshot: dict[str, Any], fis_no: str, klasor: str | None) -> str:
        import json
        import os
        from pathlib import Path

        kok = Path(klasor) if klasor else Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CinMuhasebe" / "yedek_sayim_silme"
        kok.mkdir(parents=True, exist_ok=True)
        yol = kok / f"{fis_no}_{datetime.now():%Y%m%d_%H%M%S}.json"
        yol.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return str(yol)

    @staticmethod
    def kalici_sil(
        fis_id: int, neden: str, *, muhasebe_coz: bool = False, yedek_klasoru: str | None = None,
    ) -> dict[str, Any]:
        """Sayımı ve kendi alt kayıtlarını (satır, SAYIM GİRİŞ/ÇIKIŞ hareketi, fazla lotu) kalıcı siler.

        Önce JSON yedeği + silinen-kayıt günlüğü yazılır; başka gerçek satış/alış hareketleri korunur. Sayım
        fazlası stoğundan sonra satış yapılmışsa (çözülemeyen bağımlılık) NEDENİ açıklanır, körlemesine silinmez.
        """
        yazma_zorunlu("silme")
        neden = (neden or "").strip()
        if not neden:
            raise ValueError("Silme nedeni yazın.")
        StokSayimService.schema_hazirla()
        from database import stok_sayim_muhasebe_service as ms

        with get_session() as session:
            fis = session.scalar(
                select(StokSayimFisi).options(selectinload(StokSayimFisi.satirlar))
                .where(StokSayimFisi.id == int(fis_id)).with_for_update()
            )
            if fis is None:
                raise ValueError("Sayım fişi bulunamadı (silinmiş olabilir).")
            if fis.eski_belge_no:
                raise ValueError(
                    "Geçmiş sayım kaydından dönüştürülmüş fiş kalıcı silinemez (arşiv kaydı korunur); iptal edin.")
            uygulanmis = fis.durum in UYGULANMIS_DURUMLAR
            hareketler = StokSayimService._fis_hareketleri(session, fis) if uygulanmis else []
            if uygulanmis:
                engeller = StokSayimService._geri_alma_engelleri(session, fis, hareketler)
                if engeller:
                    StokSayimService._tuketimi_uygun_lota_bagla(session, fis, hareketler, yaz=True)
                    hareketler = StokSayimService._fis_hareketleri(session, fis)
                    engeller = StokSayimService._geri_alma_engelleri(session, fis, hareketler)
                if engeller:
                    raise ValueError(StokSayimService._engel_metni(fis.fis_no, engeller))
            baglar = ms.bagimliliklar(session, fis) if uygulanmis else []
            if baglar and not muhasebe_coz:
                raise ms.SayimMuhasebeBagliHatasi(fis.fis_no, baglar)
            ozet = StokSayimService._hareket_ozeti(session, [fis.fis_no]).get(fis.fis_no) if uygulanmis else None
            sonuclar = list(session.scalars(select(ms.StokSayimSonuc).where(ms.StokSayimSonuc.sayim_fis_id == fis.id)).all())
            snapshot = {
                "fis": {"id": fis.id, "fis_no": fis.fis_no, "tarih": fis.fis_tarihi, "depo_id": fis.depo_id,
                        "durum": fis.durum, "aciklama": fis.aciklama, "sayim_zamani": fis.sayim_zamani,
                        "uygulama_zamani": fis.uygulama_zamani, "uygulayan": fis.uygulayan},
                "satirlar": [{"id": s.id, "stok_id": s.stok_id, "sistem": s.sistem_miktar, "sayilan": s.sayilan_miktar,
                              "fark": s.fark, "birim_maliyet": s.birim_maliyet, "maliyet_kaynagi": s.maliyet_kaynagi}
                             for s in fis.satirlar],
                "hareketler": [{"id": h.id, "stok_id": h.stok_id, "tur": h.hareket_turu, "miktar": h.miktar,
                                "birim_maliyet": h.birim_maliyet, "lot_id": h.lot_id, "depo_id": h.depo_id}
                               for h in hareketler],
                "muhasebe_baglari": [{k: v for k, v in b.items()} for b in baglar],
                "sonuclar": [{"id": r.id, "taraf": r.taraf, "tutar": r.tutar, "durum": r.durum} for r in sonuclar],
                "silme_nedeni": neden, "silen": ms._kullanici(), "silme_zamani": datetime.now(),
            }
            yedek = StokSayimService._yedek_yaz(snapshot, fis.fis_no, yedek_klasoru)   # önce yedek
            cozulen = ms.bagimliliklari_coz(session, fis, f"Sayım {fis.fis_no} kalıcı silindi: {neden}") if baglar else []
            if uygulanmis:
                StokSayimService._stok_etkisini_kaldir(session, fis, hareketler)
            for r in sonuclar:
                session.delete(r)
            fis_no, fid = fis.fis_no, int(fis.id)
            net = _tutar(ozet["giris"] - ozet["cikis"]) if ozet else _SIFIR
            session.delete(fis)               # satırlar cascade
            session.flush()
        StokSayimService._gunluge_yaz(
            "kalıcı silme", fid, fis_no, neden,
            {"yedek_dosyasi": yedek, "hareket_sayisi": len(hareketler), "net_fark": str(net),
             "muhasebe_cozulen": cozulen}, amount=net)
        return {"fis_no": fis_no, "silindi": True, "yedek": yedek, "geri_alinan_hareket": len(hareketler),
                "muhasebe_cozulen": cozulen, "net_fark": net}

    # ------------------------------------------------------------------ oluşan stok fişleri
    @staticmethod
    def olusan_fisler(fis_id: int) -> dict[str, Any]:
        """Sayımdan oluşan SAYIM GİRİŞ / SAYIM ÇIKIŞ stok fişleri (ana sayım fişine bağlı, hareket düzeyinde)."""
        StokSayimService.schema_hazirla()
        with get_session() as session:
            fis = session.get(StokSayimFisi, int(fis_id))
            if fis is None:
                raise ValueError("Sayım fişi bulunamadı.")
            satir_idleri = {int(s.stok_id): int(s.id) for s in session.scalars(
                select(StokSayimSatiri).where(StokSayimSatiri.fis_id == fis.id)).all()}
            sonuc = {"fis_no": fis.fis_no, "giris": [], "cikis": []}
            for h in StokSayimService._fis_hareketleri(session, fis):
                stok = session.get(StokKarti, int(h.stok_id))
                m = Decimal(str(h.miktar))
                c = Decimal(str(h.birim_maliyet or 0))
                (sonuc["giris"] if h.hareket_turu == HAREKET_GIRIS else sonuc["cikis"]).append({
                    "hareket_id": int(h.id), "satir_id": satir_idleri.get(int(h.stok_id)), "stok_id": int(h.stok_id),
                    "urun_kodu": stok.stok_kodu if stok else "", "urun_adi": stok.stok_adi if stok else "",
                    "birim": (stok.birim if stok else "") or "Adet", "miktar": m, "birim_maliyet": c,
                    "tutar": _tutar(m * c), "lot_id": h.lot_id, "tarih": h.tarih,
                })
            for yon, etiket, ek in (("giris", "SAYIM GİRİŞ FİŞİ", "G"), ("cikis", "SAYIM ÇIKIŞ FİŞİ", "C")):
                sonuc[f"{yon}_etiket"] = f"{etiket} — {fis.fis_no}/{ek}"
                sonuc[f"{yon}_tutari"] = sum((r["tutar"] for r in sonuc[yon]), _SIFIR)
            # Kaynak sayım belgesine bağlı, ayrı numaralı stok fişleri (hareketi olmayan boş fiş oluşmaz)
            sonuc["fisler"] = [
                {
                    "yon": yon, "belge_no": f"{fis.fis_no}/{ek}", "kaynak_fis_no": fis.fis_no,
                    "tarih": fis.fis_tarihi,
                    "tur": "Sayım Giriş Fişi" if yon == "giris" else "Sayım Çıkış Fişi",
                    "tutar": sonuc[f"{yon}_tutari"], "hareket_sayisi": len(sonuc[yon]),
                    "durum": StokSayimService.durum_etiketi(fis.durum),
                }
                for yon, ek in (("giris", "G"), ("cikis", "C")) if sonuc[yon]
            ]
            return sonuc

    # ------------------------------------------------------------------ eski tek adım API
    @staticmethod
    def kaydet_ve_onayla(
        depo_id: int,
        fis_tarihi: date,
        satirlar: list[dict[str, Any]],
        aciklama: str | None = None,
        sube_id: int | None = None,
        sayim_zamani: datetime | None = None,
    ) -> int:
        """Taslak + uygula (tek işlem). Satırlardaki ``sistem_miktar`` yalnız bilgidir; fark kayıt anında
        depodaki lot bakiyesinden (referans zamandan sonraki hareketler geri alınarak) yeniden hesaplanır."""
        yazma_zorunlu("stok_duzenleme", "yeni_kayit")
        StokSayimService.schema_hazirla()
        if not satirlar:
            raise ValueError("Sayım satırı yok.")
        satirlar = [dict(v) for v in satirlar]
        ekranlar = {int(v["stok_id"]): v.get("sistem_miktar") for v in satirlar}
        with get_session() as session:
            fis_id = StokSayimService._taslak_yaz(
                session, depo_id, fis_tarihi, satirlar, aciklama, sube_id, sayim_zamani or datetime.now(), None
            )
            fis = session.get(StokSayimFisi, fis_id)
            for s in fis.satirlar:
                ekran = ekranlar.get(int(s.stok_id))
                if ekran in (None, ""):
                    continue
                ekran_d = decimal(ekran, "Sistem", Decimal("0"))
                sistem = Decimal(str(s.sistem_miktar or 0))
                if ekran_d != sistem:
                    s.fark_nedeni = (
                        (f"{s.fark_nedeni} — " if s.fark_nedeni else "")
                        + f"Ekranda {ekran_d.normalize():f} görünüyordu; sayım anı sistem miktarı {sistem.normalize():f}."
                    )[:200]
            session.flush()
            StokSayimService._uygula(session, fis_id)
            return fis_id
