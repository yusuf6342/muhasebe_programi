"""Fatura ile Kapat / Mahsup — tüm cariler ve geçerli fatura türleri için ortak altyapı.

Mevcut ``AcikKalemService.kapat`` + ``cari_kapatmalar`` üzerine kurulu.
Yeni cari borç/alacak veya kasa hareketi üretmez; yalnızca açık kalemleri eşleştirir.
Tek Uygula her iki tarafın açık tutarını aynı işlem grubuyla günceller.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select

from database.acik_kalem_service import (
    TOLERANS,
    AcikKalemDegisti,
    AcikKalemService,
    _d,
    _kurus,
    odeme_durumu,
    para_anahtari,
)
from database.database import get_session
from database.models.cari import Cari, CariKapatma, SatisHareketi

log = logging.getLogger("muhasebe.fatura_mahsup")

KAYNAK_TUR = "FATURA_MAHSUP"

# Kaynak belge yönü: ALACAK = kullanılabilir kredi (iade/avans); BORC = kapatılacak açık borç
BELGE_YON: dict[str, str] = {
    "SATIS": "BORC",
    "SATIS_IADE": "ALACAK",
    "ALIS": "BORC",
    "ALIS_IADE": "ALACAK",
    "HIZMET_GELIR": "BORC",
    "HIZMET_GIDER": "BORC",
    "HIZMET_GELIR_IADE": "ALACAK",
    "HIZMET_GIDER_IADE": "ALACAK",
    "GELIR": "BORC",
    "GIDER": "BORC",
    "GELIR_IADE": "ALACAK",
    "GIDER_IADE": "ALACAK",
}

BELGE_TUR_ETIKET: dict[str, str] = {
    "SATIS": "Satış Faturası",
    "SATIS_IADE": "Satıştan İade",
    "ALIS": "Alış Faturası",
    "ALIS_IADE": "Alıştan İade",
    "HIZMET_GELIR": "Hizmet Satış",
    "HIZMET_GIDER": "Hizmet Alış",
    "HIZMET_GELIR_IADE": "Hizmet Satış İade",
    "HIZMET_GIDER_IADE": "Hizmet Alış İade",
    "GELIR": "Hizmet Satış",
    "GIDER": "Hizmet Alış",
    "GELIR_IADE": "Hizmet Satış İade",
    "GIDER_IADE": "Hizmet Alış İade",
    "AVANS": "Açık Alacak / Avans",
    "BORC": "Açık Borç",
}

# Ödeme/tahsilat makbuz önekleri — mahsup karşı listesinde gösterilmez (nakit değil)
_ODEME_ONEKLERI = (
    "THS", "ODM", "MKB", "KM-", "TM-", "OM-", "CV-", "VIR", "KKÖ", "KKO", "NAV", "NAT",
)


def _pb(deger: str | None) -> str:
    return (deger or "TRY").strip().upper() or "TRY"


def belge_yonu(belge_turu: str) -> str:
    return BELGE_YON.get((belge_turu or "").upper(), "BORC")


def _odeme_belgesi_mi(belge_no: str | None) -> bool:
    no = (belge_no or "").strip().upper()
    if not no:
        return True
    return any(no.startswith(o) for o in _ODEME_ONEKLERI)


def _kalem_acik(h: SatisHareketi) -> Decimal:
    kalan = _d(h.kalan_acik_tutar)
    if _d(h.satis_tutari) < 0 and kalan < 0:
        return _kurus(-kalan)
    if _d(h.satis_tutari) == 0 and kalan < 0:
        return _kurus(-kalan)
    return _kurus(max(kalan, Decimal("0")))


def _belge_meta(session, belge_no: str, cari_id: int) -> dict[str, Any]:
    """Belge no → tür, tarih, vade, toplam, durum (bulunamazsa boş)."""
    no = (belge_no or "").strip()
    meta: dict[str, Any] = {
        "belge_turu": "",
        "belge_tur_kod": "",
        "tarih": None,
        "vade": None,
        "toplam": None,
        "durum": "",
        "onayli": False,
        "iptal": False,
        "kaynak_ref": "",
        "cari_kodu": "",
        "cari_unvan": "",
    }
    cari = session.get(Cari, int(cari_id))
    if cari is not None:
        meta["cari_kodu"] = cari.cari_kodu or ""
        meta["cari_unvan"] = cari.unvan or ""

    if not no:
        return meta

    from database.models.alis_faturasi import AlisFaturasi
    from database.models.alis_iade_faturasi import AlisIadeFaturasi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi

    sf = session.scalar(
        select(SatisFaturasi).where(
            SatisFaturasi.fatura_no == no, SatisFaturasi.cari_id == int(cari_id)
        )
    )
    if sf is not None:
        from database.satis_faturasi_service import SatisFaturasiService

        meta.update(
            {
                "belge_turu": BELGE_TUR_ETIKET["SATIS"],
                "belge_tur_kod": "SATIS",
                "tarih": sf.fatura_tarihi,
                "vade": getattr(sf, "vade_tarihi", None),
                "toplam": SatisFaturasiService.toplam(sf.satirlar)["genel_toplam"],
                "durum": sf.durum or "",
                "onayli": bool(sf.onaylandi),
                "iptal": (sf.durum or "") == "İPTAL",
            }
        )
        return meta

    si = session.scalar(
        select(SatisIadeFaturasi).where(
            SatisIadeFaturasi.iade_no == no, SatisIadeFaturasi.cari_id == int(cari_id)
        )
    )
    if si is not None:
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        toplam = SatisIadeFaturasiService.toplam(si.satirlar)["genel_toplam"]
        toplam += SatisIadeFaturasiService.ek_fon_bedeli_toplami(si)
        kaynak_ref = ""
        if getattr(si, "kaynak_fatura_id", None):
            kf = session.get(SatisFaturasi, int(si.kaynak_fatura_id))
            if kf is not None:
                kaynak_ref = kf.fatura_no or ""
        meta.update(
            {
                "belge_turu": BELGE_TUR_ETIKET["SATIS_IADE"],
                "belge_tur_kod": "SATIS_IADE",
                "tarih": si.iade_tarihi,
                "vade": getattr(si, "vade_tarihi", None),
                "toplam": toplam,
                "durum": si.durum or "",
                "onayli": (si.durum or "") not in ("TASLAK", "İPTAL", ""),
                "iptal": (si.durum or "") == "İPTAL",
                "kaynak_ref": kaynak_ref,
            }
        )
        return meta

    af = session.scalar(
        select(AlisFaturasi).where(
            AlisFaturasi.fatura_no == no, AlisFaturasi.cari_id == int(cari_id)
        )
    )
    if af is not None:
        from database.alis_faturasi_service import AlisFaturasiService

        meta.update(
            {
                "belge_turu": BELGE_TUR_ETIKET["ALIS"],
                "belge_tur_kod": "ALIS",
                "tarih": af.fatura_tarihi,
                "vade": getattr(af, "vade_tarihi", None),
                "toplam": AlisFaturasiService.toplam(af.satirlar)["genel_toplam"],
                "durum": af.durum or "",
                "onayli": bool(getattr(af, "onaylandi", False) or (af.durum or "") == "AÇIK"),
                "iptal": (af.durum or "") == "İPTAL",
            }
        )
        return meta

    ai = session.scalar(
        select(AlisIadeFaturasi).where(
            AlisIadeFaturasi.iade_no == no, AlisIadeFaturasi.cari_id == int(cari_id)
        )
    )
    if ai is not None:
        from database.alis_iade_faturasi_service import AlisIadeFaturasiService

        toplam = AlisIadeFaturasiService.toplam(ai.satirlar)["genel_toplam"]
        kaynak_ref = ""
        if getattr(ai, "kaynak_fatura_id", None):
            kf = session.get(AlisFaturasi, int(ai.kaynak_fatura_id))
            if kf is not None:
                kaynak_ref = kf.fatura_no or ""
        meta.update(
            {
                "belge_turu": BELGE_TUR_ETIKET["ALIS_IADE"],
                "belge_tur_kod": "ALIS_IADE",
                "tarih": ai.iade_tarihi,
                "vade": getattr(ai, "vade_tarihi", None),
                "toplam": toplam,
                "durum": ai.durum or "",
                "onayli": (ai.durum or "") not in ("TASLAK", "İPTAL", ""),
                "iptal": (ai.durum or "") == "İPTAL",
                "kaynak_ref": kaynak_ref,
            }
        )
        return meta

    hf = session.scalar(
        select(HizmetFaturasi).where(
            HizmetFaturasi.fatura_no == no, HizmetFaturasi.cari_id == int(cari_id)
        )
    )
    if hf is not None:
        from database.hizmet_faturasi_service import HizmetFaturasiService

        tur = (getattr(hf, "fatura_turu", None) or "GIDER").upper()
        if "IADE" in tur:
            kod = "HIZMET_GELIR_IADE" if "GELIR" in tur else "HIZMET_GIDER_IADE"
        else:
            kod = "HIZMET_GELIR" if tur in ("GELIR", "HIZMET_GELIR") else "HIZMET_GIDER"
        meta.update(
            {
                "belge_turu": BELGE_TUR_ETIKET.get(kod, "Hizmet Faturası"),
                "belge_tur_kod": kod,
                "tarih": hf.fatura_tarihi,
                "vade": getattr(hf, "vade_tarihi", None),
                "toplam": HizmetFaturasiService.toplam(hf.satirlar)["genel_toplam"],
                "durum": hf.durum or "",
                "onayli": (hf.durum or "") not in ("TASLAK", "İPTAL", ""),
                "iptal": (hf.durum or "") == "İPTAL",
            }
        )
        return meta

    return meta


@contextmanager
def _oturum_ya_da_mevcut(session=None):
    """Verilen oturumu kullanır (çağıran commit eder); yoksa kendi işlemini açar."""
    if session is not None:
        yield session
        return
    with get_session() as yeni:
        yield yeni


def _avans_hareket(session, cari_id: int, belge_no: str, *, kilitle: bool = False) -> SatisHareketi | None:
    sorgu = (
        select(SatisHareketi)
        .where(
            SatisHareketi.cari_id == int(cari_id),
            SatisHareketi.belge_no == (belge_no or "").strip(),
            SatisHareketi.satis_tutari == 0,
            SatisHareketi.kalan_acik_tutar < 0,
        )
        .order_by(SatisHareketi.id.desc())
    )
    if kilitle:
        # İki terminal aynı iade alacağını aynı anda kullanamasın (PostgreSQL satır kilidi)
        sorgu = sorgu.with_for_update()
    return session.scalar(sorgu)


def _borc_hareket(session, cari_id: int, belge_no: str) -> SatisHareketi | None:
    return session.scalar(
        select(SatisHareketi)
        .where(
            SatisHareketi.cari_id == int(cari_id),
            SatisHareketi.belge_no == (belge_no or "").strip(),
            SatisHareketi.satis_tutari != 0,
            or_(
                SatisHareketi.kalan_acik_tutar > 0,
                SatisHareketi.kalan_acik_tutar < 0,
            ),
        )
        .order_by(SatisHareketi.id.desc())
    )


def _onceki_kapanan(session, hareket_id: int) -> Decimal:
    if not AcikKalemService._tablo_var(session):
        return Decimal("0")
    return _kurus(
        session.scalar(
            select(func.coalesce(func.sum(CariKapatma.tutar), 0)).where(
                CariKapatma.hedef_hareket_id == int(hareket_id),
                CariKapatma.iptal.is_(False),
            )
        )
    )


def kaynak_ozet(
    cari_id: int,
    belge_no: str,
    belge_turu: str,
    *,
    para_birimi: str = "TRY",
) -> dict[str, Any]:
    """Kaynak belgenin kullanılabilir tutarı ve yönü."""
    yon = belge_yonu(belge_turu)
    pb = _pb(para_birimi)
    with get_session() as session:
        meta = _belge_meta(session, belge_no, cari_id)
        if meta.get("iptal"):
            raise ValueError("İptal edilmiş belgeyle mahsup yapılamaz.")
        if not meta.get("onayli") and meta.get("belge_tur_kod"):
            # Meta bulundu ama onaylı değil
            if (meta.get("durum") or "").upper() in ("TASLAK", "YENİ", "YENI", ""):
                raise ValueError("Taslak / onaylanmamış belgede gerçek kapatma oluşmaz.")

        if yon == "ALACAK":
            avans = _avans_hareket(session, cari_id, belge_no)
            kullanilabilir = _kalem_acik(avans) if avans else Decimal("0")
            hareket_id = int(avans.id) if avans else None
            ilk = meta.get("toplam") or kullanilabilir
            kapanan = _kurus(_d(ilk) - kullanilabilir) if ilk else Decimal("0")
        else:
            borc = _borc_hareket(session, cari_id, belge_no)
            if borc is None:
                # Belge onaylı ama SH yok / tamamen kapalı
                kullanilabilir = Decimal("0")
                hareket_id = None
                ilk = meta.get("toplam") or Decimal("0")
                kapanan = _d(ilk)
            else:
                if para_anahtari(borc) != pb:
                    raise ValueError(
                        f"Belge {para_anahtari(borc)} cinsinden; {pb} ile mahsup edilemez."
                    )
                kullanilabilir = _kalem_acik(borc)
                hareket_id = int(borc.id)
                ilk = _kurus(abs(_d(borc.satis_tutari)))
                kapanan = _onceki_kapanan(session, hareket_id)

        durum = odeme_durumu(ilk or Decimal("0"), kullanilabilir)
        return {
            "cari_id": int(cari_id),
            "belge_no": (belge_no or "").strip(),
            "belge_turu": belge_turu,
            "yon": yon,
            "para_birimi": pb,
            "hareket_id": hareket_id,
            "kullanilabilir": kullanilabilir,
            "toplam": _kurus(meta.get("toplam") or ilk or Decimal("0")),
            "kapanan": _kurus(kapanan),
            "odeme_durumu": durum,
            "cari_kodu": meta.get("cari_kodu") or "",
            "cari_unvan": meta.get("cari_unvan") or "",
            "tarih": meta.get("tarih"),
            "kaynak_ref": meta.get("kaynak_ref") or "",
            "otomatik_secim_yasak": True,  # ortak cariler dahil; kullanıcı seçer
        }


def karsi_belgeler(
    cari_id: int,
    kaynak_belge_no: str,
    kaynak_turu: str,
    *,
    para_birimi: str = "TRY",
) -> list[dict[str, Any]]:
    """Kaynak yönüne göre uygun karşı açık belgeler (aynı cari, aynı PB). Otomatik seçim yok."""
    yon = belge_yonu(kaynak_turu)
    pb = _pb(para_birimi)
    kaynak_no = (kaynak_belge_no or "").strip()
    satirlar: list[dict[str, Any]] = []

    with get_session() as session:
        if yon == "ALACAK":
            # Karşı: açık borçlar
            for h in AcikKalemService.acik_kalemler(
                session, cari_id, yon="BORC", para_birimi=pb
            ):
                if (h.belge_no or "").strip() == kaynak_no:
                    continue
                if _odeme_belgesi_mi(h.belge_no):
                    continue
                acik = _kalem_acik(h)
                if acik <= TOLERANS:
                    continue
                meta = _belge_meta(session, h.belge_no or "", cari_id)
                if meta.get("iptal"):
                    continue
                ilk = _kurus(abs(_d(h.satis_tutari)))
                kapanan = _onceki_kapanan(session, int(h.id))
                satirlar.append(
                    {
                        "hareket_id": int(h.id),
                        "belge_no": h.belge_no or "",
                        "belge_turu": meta.get("belge_turu")
                        or BELGE_TUR_ETIKET.get(meta.get("belge_tur_kod") or "", "Açık Borç"),
                        "belge_tur_kod": meta.get("belge_tur_kod") or "BORC",
                        "cari_kodu": meta.get("cari_kodu") or "",
                        "cari_unvan": meta.get("cari_unvan") or "",
                        "tarih": meta.get("tarih") or h.satis_tarihi,
                        "vade": meta.get("vade"),
                        "para_birimi": para_anahtari(h),
                        "toplam": meta.get("toplam") or ilk,
                        "kapanan": kapanan,
                        "acik": acik,
                        "kapatilacak": Decimal("0"),
                        "kaynak_ref": meta.get("kaynak_ref") or "",
                        "durum": odeme_durumu(ilk, acik),
                        "yon": "BORC",
                    }
                )
        else:
            # Karşı: kullanılabilir alacak / avans (fatura iade vb.; makbuz değil)
            for h in AcikKalemService.acik_kalemler(
                session, cari_id, yon="AVANS", para_birimi=pb
            ):
                no = (h.belge_no or "").strip()
                if no == kaynak_no:
                    continue
                if _odeme_belgesi_mi(no):
                    continue
                if AcikKalemService._siparis_avansi_mi(session, no):
                    continue
                acik = _kalem_acik(h)
                if acik <= TOLERANS:
                    continue
                meta = _belge_meta(session, no, cari_id)
                if meta.get("iptal"):
                    continue
                toplam = meta.get("toplam") or acik
                kapanan = _kurus(_d(toplam) - acik) if toplam else Decimal("0")
                satirlar.append(
                    {
                        "hareket_id": int(h.id),
                        "belge_no": no,
                        "belge_turu": meta.get("belge_turu")
                        or BELGE_TUR_ETIKET.get(
                            meta.get("belge_tur_kod") or "", "Açık Alacak"
                        ),
                        "belge_tur_kod": meta.get("belge_tur_kod") or "AVANS",
                        "cari_kodu": meta.get("cari_kodu") or "",
                        "cari_unvan": meta.get("cari_unvan") or "",
                        "tarih": meta.get("tarih") or h.satis_tarihi,
                        "vade": meta.get("vade"),
                        "para_birimi": para_anahtari(h),
                        "toplam": toplam,
                        "kapanan": kapanan,
                        "acik": acik,
                        "kapatilacak": Decimal("0"),
                        "kaynak_ref": meta.get("kaynak_ref") or "",
                        "durum": odeme_durumu(_d(toplam), acik),
                        "yon": "ALACAK",
                    }
                )

    satirlar.sort(
        key=lambda s: (
            s.get("tarih") or date.min,
            s.get("belge_no") or "",
        )
    )
    return satirlar


def _iade_durum_senkron(session, belge_no: str, cari_id: int) -> None:
    """Alacak belgesinin AÇIK/KAPALI durumunu kalan avansa göre günceller (tutar değiştirmez)."""
    from database.models.alis_iade_faturasi import AlisIadeFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi

    avans = _avans_hareket(session, cari_id, belge_no)
    kalan = _kalem_acik(avans) if avans else Decimal("0")

    si = session.scalar(
        select(SatisIadeFaturasi).where(
            SatisIadeFaturasi.iade_no == belge_no,
            SatisIadeFaturasi.cari_id == int(cari_id),
        )
    )
    if si is not None and (si.durum or "") != "İPTAL":
        si.durum = "KAPALI" if kalan <= TOLERANS else "AÇIK"
        return

    ai = session.scalar(
        select(AlisIadeFaturasi).where(
            AlisIadeFaturasi.iade_no == belge_no,
            AlisIadeFaturasi.cari_id == int(cari_id),
        )
    )
    if ai is not None and (ai.durum or "") != "İPTAL":
        ai.durum = "KAPALI" if kalan <= TOLERANS else "AÇIK"


def uygula(
    cari_id: int,
    kaynak_belge_no: str,
    kaynak_turu: str,
    dagitim: list[dict[str, Any]] | list[tuple[Any, Any]],
    *,
    para_birimi: str = "TRY",
    tarih: date | None = None,
    aciklama: str | None = None,
    islem_kimligi: str | None = None,
    session=None,
) -> dict[str, Any]:
    """Mahsup uygular. ``dagitim``: [{hareket_id|belge_no, tutar}, ...] veya (id, tutar).

    Aynı cari + PB zorunlu. Çift tıklamada aynı ``islem_kimligi`` mükerrer yazmaz.
    ``session`` verilirse (ör. hızlı satış kaydı) mahsup o işlemin içinde yazılır ve
    commit/rollback çağırana aittir; böylece satış ile mahsup birlikte kesinleşir.
    """
    kaynak_no = (kaynak_belge_no or "").strip()
    if not kaynak_no:
        raise ValueError("Kaynak belge numarası gerekli.")
    yon = belge_yonu(kaynak_turu)
    pb = _pb(para_birimi)
    tarih = tarih or date.today()
    kimlik = (islem_kimligi or "").strip() or str(uuid.uuid4())

    # Normalize dağıtım
    satirlar: list[tuple[int | None, str | None, Decimal]] = []
    for item in dagitim or []:
        if isinstance(item, dict):
            hid = item.get("hareket_id")
            bno = (item.get("belge_no") or "").strip() or None
            tut = _kurus(item.get("tutar") or item.get("kapatilacak") or 0)
        else:
            hid, tut = item[0], item[1]
            bno = None
            tut = _kurus(tut)
        if tut <= 0:
            continue
        satirlar.append((int(hid) if hid else None, bno, tut))

    if not satirlar:
        raise ValueError("Kapatılacak tutar seçilmedi.")

    toplam = _kurus(sum((t for _, _, t in satirlar), Decimal("0")))

    with _oturum_ya_da_mevcut(session) as session:
        AcikKalemService.schema_hazirla(session.get_bind())

        # Mükerrer: aynı kimlik zaten yazılmışsa sessizce mevcut sonucu dön
        if AcikKalemService._tablo_var(session):
            mevcut = list(
                session.scalars(
                    select(CariKapatma).where(
                        CariKapatma.islem_kimligi == kimlik,
                        CariKapatma.iptal.is_(False),
                    )
                ).all()
            )
            if mevcut:
                kapanan = _kurus(sum((_d(k.tutar) for k in mevcut), Decimal("0")))
                return {
                    "islem_kimligi": kimlik,
                    "kapanan": kapanan,
                    "kayit_sayisi": len(mevcut),
                    "tekrar": True,
                    "satirlar": [
                        {
                            "kaynak": k.kaynak_belge_no,
                            "hedef": k.hedef_belge_no,
                            "tutar": _d(k.tutar),
                        }
                        for k in mevcut
                    ],
                }

        yazilan: list[dict[str, Any]] = []
        kapanan_toplam = Decimal("0")

        if yon == "ALACAK":
            # Kaynak = alacak/avans; karşı = borç hareketleri
            avans = _avans_hareket(session, cari_id, kaynak_no, kilitle=True)
            if avans is None or _kalem_acik(avans) + TOLERANS < toplam:
                raise AcikKalemDegisti(
                    "Kaynak alacak tutarı değişti veya yetersiz; listeyi yenileyin."
                )
            # hareket_id çözümle
            dag: list[tuple[int, Decimal]] = []
            for hid, bno, tut in satirlar:
                if hid is None and bno:
                    h = _borc_hareket(session, cari_id, bno)
                    if h is None:
                        raise AcikKalemDegisti(f"{bno} açık borcu bulunamadı.")
                    hid = int(h.id)
                if hid is None:
                    raise ValueError("Dağıtım satırında hareket kimliği yok.")
                h = session.get(SatisHareketi, int(hid))
                if h is None or int(h.cari_id) != int(cari_id):
                    raise AcikKalemDegisti("Seçilen borç kalemi bulunamadı.")
                if para_anahtari(h) != pb:
                    raise ValueError(
                        f"{h.belge_no} kalemi {para_anahtari(h)}; {pb} ile kapatılamaz."
                    )
                if _kalem_acik(h) + TOLERANS < tut:
                    raise AcikKalemDegisti(
                        f"{h.belge_no} açık tutarı yetersiz ({_kalem_acik(h)} < {tut})."
                    )
                dag.append((int(hid), tut))

            sonuc = AcikKalemService.kapat(
                session,
                cari_id,
                toplam,
                belge_no=kaynak_no,
                kaynak_tur=KAYNAK_TUR,
                tarih=tarih,
                dagitim=dag,
                fifo=False,
                para_birimi=pb,
                kaynak_hareket_id=int(avans.id),
                islem_kimligi=kimlik,
                dagitim_yontem="MANUEL",
            )
            if sonuc.kapanan > 0:
                AcikKalemService._ekle(session, avans, sonuc.kapanan)
            kapanan_toplam = sonuc.kapanan
            for k in sonuc.kayitlar:
                if aciklama:
                    # açıklama alanı modelde yok; iptal_nedeni benzeri yok — log
                    pass
                yazilan.append(
                    {
                        "kaynak": k.kaynak_belge_no,
                        "hedef": k.hedef_belge_no,
                        "tutar": _d(k.tutar),
                    }
                )
            _iade_durum_senkron(session, kaynak_no, cari_id)

        else:
            # Kaynak = borç; karşı = alacak/avans belgeleri (her biri kendi kaynağı)
            borc = _borc_hareket(session, cari_id, kaynak_no)
            if borc is None or _kalem_acik(borc) + TOLERANS < toplam:
                raise AcikKalemDegisti(
                    "Kaynak borç tutarı değişti veya yetersiz; listeyi yenileyin."
                )
            borc_hid = int(borc.id)
            beklenen_acik = {borc_hid: _kalem_acik(borc)}
            AcikKalemService.beklenen_dogrula(session, cari_id, beklenen_acik)

            for hid, bno, tut in satirlar:
                av = None
                if hid is not None:
                    av = session.get(SatisHareketi, int(hid))
                elif bno:
                    av = _avans_hareket(session, cari_id, bno)
                if av is None:
                    raise AcikKalemDegisti(
                        f"{bno or hid} kullanılabilir alacağı bulunamadı."
                    )
                alacak_no = (av.belge_no or bno or "").strip()
                if int(av.cari_id) != int(cari_id):
                    raise ValueError("Farklı cariler arasında mahsup yapılamaz.")
                if para_anahtari(av) != pb:
                    raise ValueError(
                        f"{alacak_no} {para_anahtari(av)} cinsinden; {pb} ile eşlenemez."
                    )
                if _kalem_acik(av) + TOLERANS < tut:
                    raise AcikKalemDegisti(
                        f"{alacak_no} alacak tutarı yetersiz ({_kalem_acik(av)} < {tut})."
                    )
                borc = session.get(SatisHareketi, borc_hid)
                if borc is None or _kalem_acik(borc) + TOLERANS < tut:
                    raise AcikKalemDegisti(
                        f"{kaynak_no} açık tutarı yetersiz; seçimi yenileyin."
                    )

                sonuc = AcikKalemService.kapat(
                    session,
                    cari_id,
                    tut,
                    belge_no=alacak_no,
                    kaynak_tur=KAYNAK_TUR,
                    tarih=tarih,
                    dagitim=[(borc_hid, tut)],
                    fifo=False,
                    para_birimi=pb,
                    kaynak_hareket_id=int(av.id),
                    islem_kimligi=kimlik,
                    dagitim_yontem="MANUEL",
                )
                if sonuc.kapanan > 0:
                    AcikKalemService._ekle(session, av, sonuc.kapanan)
                    kapanan_toplam += sonuc.kapanan
                    for k in sonuc.kayitlar:
                        yazilan.append(
                            {
                                "kaynak": k.kaynak_belge_no,
                                "hedef": k.hedef_belge_no,
                                "tutar": _d(k.tutar),
                            }
                        )
                _iade_durum_senkron(session, alacak_no, cari_id)

        session.flush()
        log.info(
            "mahsup cari=%s kaynak=%s kapanan=%s kimlik=%s aciklama=%s",
            cari_id,
            kaynak_no,
            kapanan_toplam,
            kimlik,
            (aciklama or "")[:80],
        )
        return {
            "islem_kimligi": kimlik,
            "kapanan": _kurus(kapanan_toplam),
            "kayit_sayisi": len(yazilan),
            "tekrar": False,
            "satirlar": yazilan,
        }


def islem_geri_al(
    islem_kimligi: str,
    *,
    neden: str = "Fatura mahsup geri alındı",
) -> dict[str, Any]:
    """Aynı işlem grubundaki tüm FATURA_MAHSUP kayıtlarını iki tarafta birlikte geri alır."""
    kimlik = (islem_kimligi or "").strip()
    if not kimlik:
        raise ValueError("İşlem kimliği gerekli.")
    iptal_kimlik = str(uuid.uuid4())

    with get_session() as session:
        if not AcikKalemService._tablo_var(session):
            raise ValueError("Kapatma tablosu yok.")
        kayitlar = list(
            session.scalars(
                select(CariKapatma).where(
                    CariKapatma.islem_kimligi == kimlik,
                    CariKapatma.iptal.is_(False),
                )
            ).all()
        )
        if not kayitlar:
            # Zaten geri alınmış mı?
            eski = session.scalar(
                select(CariKapatma.id).where(
                    CariKapatma.islem_kimligi == kimlik,
                    CariKapatma.iptal.is_(True),
                ).limit(1)
            )
            if eski:
                raise ValueError("Bu mahsup işlemi zaten geri alınmış.")
            raise ValueError("Mahsup işlemi bulunamadı.")

        if any((k.kaynak_tur or "").upper() != KAYNAK_TUR for k in kayitlar):
            raise ValueError(
                "Bu işlem grubunda fatura mahsupu dışı kayıt var; "
                "yalnızca mahsup geri alınabilir."
            )

        geri = Decimal("0")
        belgeler: set[tuple[int, str]] = set()
        for kayit in kayitlar:
            miktar = _d(kayit.tutar)
            hedef = session.get(SatisHareketi, int(kayit.hedef_hareket_id))
            if hedef is not None:
                AcikKalemService._acikligi_geri_yukle(session, hedef, miktar)
                AcikKalemService.belge_senkron(session, hedef, -miktar)
            if kayit.kaynak_hareket_id:
                kaynak = session.get(SatisHareketi, int(kayit.kaynak_hareket_id))
                if kaynak is not None:
                    AcikKalemService._ekle(session, kaynak, -miktar)
            AcikKalemService._kaydi_iptal_et(kayit, neden, iptal_kimlik)
            geri += miktar
            belgeler.add((int(kayit.cari_id), kayit.kaynak_belge_no or ""))
            belgeler.add((int(kayit.cari_id), kayit.hedef_belge_no or ""))

        for cid, bno in belgeler:
            if bno:
                _iade_durum_senkron(session, bno, cid)

        session.flush()
        return {
            "islem_kimligi": kimlik,
            "iptal_islem_kimligi": iptal_kimlik,
            "geri_alinan": _kurus(geri),
            "kayit_sayisi": len(kayitlar),
        }


def otomatik_dagit(
    kullanilabilir: Decimal,
    karsi: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Kullanıcı başlatmalı önizleme dağıtımı (FIFO sırası). Kaydetmez."""
    kalan = _kurus(kullanilabilir)
    sonuc: list[dict[str, Any]] = []
    for s in karsi:
        if kalan <= 0:
            kopya = dict(s)
            kopya["kapatilacak"] = Decimal("0")
            sonuc.append(kopya)
            continue
        acik = _kurus(s.get("acik") or 0)
        pay = min(acik, kalan)
        kopya = dict(s)
        kopya["kapatilacak"] = pay
        sonuc.append(kopya)
        kalan -= pay
    return sonuc
