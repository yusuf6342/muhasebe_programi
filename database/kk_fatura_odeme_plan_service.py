"""Faturanın kredi kartıyla ödemesini ekstre / limit planına bağlar.

Hizmet / alış faturası ``KREDİ KARTIYLA ÖDEME`` ile kapatıldığında defter
``FATURA ÖDEMESİ`` olarak kart hesabına yazılır (``FinansService.fatura_odemesi``).
Bu kayıt tek başına kart planına (KrediKartiOdeme/Taksit) girmediği için ekstre
borcu ve kullanılan limitte görünmüyordu.

Bu modül **yeni gider / ödeme / defter satırı üretmez**: mevcut ``FATURA ÖDEMESİ``
satırını tek bir plan kaydıyla (``kaynak_turu="FATURA"``, tek çekim) ekstreye
bağlar. Borç ledger'da zaten vardır; taksit hareketi nötr ``KK TAKSİT``'tir.
İşlem idempotenttir (aynı fatura belgesi için ikinci plan yazılmaz).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from database.models.finans import (
    FinansHareketi,
    FinansHesabi,
    KrediKartiOdeme,
    KrediKartiTanimi,
)

KAYNAK_FATURA = "FATURA"
PLAN_ON_EK = "KKO-"


def plan_belge_no(fatura_belge_no: str) -> str:
    return f"{PLAN_ON_EK}{(fatura_belge_no or '').strip()}"


def _kart_hesabi_mi(hesap: FinansHesabi | None) -> bool:
    return hesap is not None and (hesap.alt_hesap_turu or "").strip().upper() == "KREDI_KARTI"


def fatura_odemesi_plana_bagla(
    session,
    *,
    belge_no: str,
    hesap_id: int | None = None,
    cari_id: int | None = None,
    aciklama: str | None = None,
) -> dict[str, Any]:
    """Kart hesabındaki ``FATURA ÖDEMESİ`` satırı için plan kaydı yoksa yazar.

    Dönüş ``durum``: ``yazildi`` | ``zaten_var`` | ``kart_degil`` | ``hareket_yok``
    | ``kart_tanimi_yok`` | ``vade_dogrulanamadi``.
    """
    from database.kk_vade_aktarim_service import KkVadeAktarimService

    belge = (belge_no or "").strip()
    sorgu = select(FinansHareketi).where(
        FinansHareketi.belge_no == belge,
        FinansHareketi.hareket_turu == "FATURA ÖDEMESİ",
    )
    if hesap_id is not None:
        sorgu = sorgu.where(FinansHareketi.hesap_id == int(hesap_id))
    adaylar = [
        h for h in session.scalars(sorgu).all()
        if _kart_hesabi_mi(session.get(FinansHesabi, int(h.hesap_id)))
    ]
    if not adaylar:
        return {"durum": "hareket_yok", "belge_no": belge}
    sonuc: dict[str, Any] = {"durum": "zaten_var", "belge_no": belge, "planlar": []}
    for har in adaylar:
        kart = session.scalar(
            select(KrediKartiTanimi).where(KrediKartiTanimi.bagli_hesap_id == int(har.hesap_id))
        )
        if kart is None:
            sonuc["durum"] = "kart_tanimi_yok"
            continue
        plan_no = plan_belge_no(belge)
        if session.scalar(
            select(KrediKartiOdeme.id).where(KrediKartiOdeme.belge_no == plan_no)
        ) is not None:
            sonuc["planlar"].append({"plan_belge": plan_no, "sonuc": "zaten_var"})
            continue
        tutar = Decimal(str(har.tutar or 0)).quantize(Decimal("0.01"))
        yaz = KkVadeAktarimService._plan_odeme_yaz(
            session,
            kart=kart,
            belge_no=plan_no,
            tarih=har.tarih if isinstance(har.tarih, date) else date.today(),
            tutar=tutar,
            vtarih=har.tarih if isinstance(har.tarih, date) else date.today(),
            taksit_sayisi=1,
            taksit_no=1,
            aciklama=(aciklama or f"Fatura {belge} kredi kartıyla ödeme"),
            kaynak_turu=KAYNAK_FATURA,
            referans_no=belge,
            cari_id=int(cari_id or 0) or None,
        )
        sonuc["planlar"].append({"plan_belge": plan_no, "sonuc": yaz, "tutar": str(tutar)})
        if yaz.startswith("yazildi"):
            sonuc["durum"] = "yazildi"
        elif yaz != "zaten_var":
            sonuc["durum"] = yaz
    return sonuc


def fatura_odeme_plani_iptal(session, belge_no: str) -> int:
    """Fatura ödemesi geri alınırken bağlı plan kaydını pasifleştirir (kaç plan)."""
    from database.models.finans import KrediKartiOdemeTaksit

    plan_no = plan_belge_no(belge_no)
    odeme = session.scalar(select(KrediKartiOdeme).where(KrediKartiOdeme.belge_no == plan_no))
    if odeme is None:
        return 0
    for t in session.scalars(
        select(KrediKartiOdemeTaksit).where(KrediKartiOdemeTaksit.odeme_id == int(odeme.id))
    ).all():
        hb = (t.kk_hareket_belge_no or "").strip()
        if hb:
            # yalnız bu planın nötr KK TAKSİT satırı (borç satırı FATURA ÖDEMESİ'dir)
            for h in session.scalars(
                select(FinansHareketi).where(
                    FinansHareketi.belge_no == hb,
                    FinansHareketi.hareket_turu == "KK TAKSİT",
                )
            ).all():
                session.delete(h)
        t.durum = "PLAN_IPTAL"
        t.aktif = False
        t.kk_hareket_belge_no = None
    odeme.durum = "İPTAL"
    session.flush()
    return 1
