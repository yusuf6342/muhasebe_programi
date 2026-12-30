"""Banka borç/alacak dekontu — gelir/gider hesabına bağlı tekil muhasebe etkisi.

Borç dekontu hedef hesabın muhasebe borcuna, alacak dekontu alacağına yazılır.
Kart borcunun defter işareti hesap türünden çözülür. Kapatma tahsisi mali etkiyi
ikinci kez üretmez.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import func, select

from database.access import yazma_zorunlu
from database.database import company_db, get_session
from database.models.finans import (
    BankaBorcAlacakDekont,
    BankaDekontIstek,
    BankaDekontTahsis,
    FinansHareketi,
    FinansHesabi,
    KrediKartiEkstre,
    KrediKartiTanimi,
)
from database.models.genel_muhasebe import HesapPlani, MuhasebeFisi, MuhasebeFisiSatiri
from database.models.hizmet import HizmetHareketi, HizmetKarti
from database.session_manager import oturum

SIFIR = Decimal("0.00")
KURUS = Decimal("0.01")
TUR_BORC = "BORC"
TUR_ALACAK = "ALACAK"
HAREKET_BORC = "BANKA BORÇ DEKONTU"
HAREKET_ALACAK = "BANKA ALACAK DEKONTU"
KAPATMA_SEBEBI = "Dekont ile kapandı"
BANKA_ALT = {
    "MEVDUAT",
    "KMH",
    "MEVDUAT_KMH",
    "KMH-MEVDUAT",
    "KMH/MEVDUAT",
    "KMH_MEVDUAT",
    "KREDI_KARTI",
    "POS",
    "VADELI",
}


def _q(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(KURUS, rounding=ROUND_HALF_UP)


def _firma_id() -> int:
    if not oturum.company_id:
        raise ValueError("Firma seçili değil.")
    return int(oturum.company_id)


class BankaDekontService:
    @staticmethod
    def ensure_schema() -> None:
        eng = getattr(company_db, "_engine", None)
        if eng is None:
            return
        BankaBorcAlacakDekont.__table__.create(bind=eng, checkfirst=True)
        BankaDekontTahsis.__table__.create(bind=eng, checkfirst=True)
        BankaDekontIstek.__table__.create(bind=eng, checkfirst=True)

    @staticmethod
    def hareket_turu(tur: str) -> str:
        return HAREKET_BORC if tur == TUR_BORC else HAREKET_ALACAK

    @staticmethod
    def karsi_hesaplar() -> list[dict[str, Any]]:
        BankaDekontService.ensure_schema()
        with get_session() as session:
            kartlar = session.scalars(
                select(HizmetKarti).where(HizmetKarti.aktif.is_(True)).order_by(HizmetKarti.hizmet_kodu)
            ).all()
            return [
                {
                    "id": int(k.id),
                    "etiket": f"{k.hizmet_kodu} — {k.hizmet_adi} ({'Gelir' if k.hizmet_turu == 'GELIR' else 'Gider'})",
                    "tur": k.hizmet_turu,
                    "kod": (k.muhasebe_gelir_kodu if k.hizmet_turu == "GELIR" else k.muhasebe_gider_kodu) or "",
                }
                for k in kartlar
                if (k.hizmet_turu or "").upper() in ("GELIR", "GIDER")
            ]

    @staticmethod
    def _parmak(veri: dict) -> str:
        ham = "|".join(
            str(veri.get(k) or "")
            for k in (
                "tur",
                "finans_hesap_id",
                "hizmet_id",
                "tarih",
                "tutar",
                "para_birimi",
                "kur",
                "aciklama",
                "ekstre_id",
                "mevcut_hareket_id",
            )
        )
        return hashlib.sha256(ham.encode("utf-8")).hexdigest()

    @staticmethod
    def _sonraki_no(session) -> str:
        yil = date.today().year
        onek = f"BBD-{yil}-"
        son = session.scalar(
            select(func.max(BankaBorcAlacakDekont.belge_no)).where(
                BankaBorcAlacakDekont.belge_no.like(onek + "%")
            )
        )
        sira = 1
        if son:
            try:
                sira = int(str(son).rsplit("-", 1)[-1]) + 1
            except ValueError:
                sira = 1
        return f"{onek}{sira:04d}"

    @staticmethod
    def _hesap_dogrula(session, hesap_id: int) -> FinansHesabi:
        hesap = session.get(FinansHesabi, int(hesap_id))
        if hesap is None:
            raise ValueError("Banka/kart hesabı bulunamadı.")
        if not hesap.aktif:
            raise ValueError("Pasif hesap yeni dekonta bağlanamaz.")
        if (hesap.hesap_turu or "").upper() == "KASA":
            raise ValueError("Dekont banka ve kart hesapları içindir.")
        alt = (hesap.alt_hesap_turu or "").strip().upper()
        if alt and alt not in BANKA_ALT and (hesap.hesap_turu or "").upper() not in ("BANKA", "KREDİ KARTI", "KREDI_KARTI"):
            raise ValueError("Bu hesap türü dekont hedefi değil.")
        from database.finans_service import FinansService

        FinansService.dekont_hesap_turunu_hatirla(hesap)
        BankaDekontService._hedef_muhasebe(session, hesap)
        return hesap

    @staticmethod
    def _hedef_muhasebe(session, hesap: FinansHesabi) -> HesapPlani:
        """Kart hesabı veya firmanın mevcut finans eşlemesi. Rastgele hesap seçilmez."""
        from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService
        from database.muhasebe_service import fis_yaprak_hesap_zorunlu

        if hesap.muhasebe_hesap_id:
            hedef = session.get(HesapPlani, int(hesap.muhasebe_hesap_id))
            if hedef is None or not hedef.aktif:
                raise ValueError(f"{hesap.hesap_adi} muhasebe hesabı yok veya pasif.")
        else:
            anahtar = MuhasebeEntegrasyonService.finans_hesabi_anahtari(hesap)
            if not anahtar:
                raise ValueError(
                    f"{hesap.hesap_adi} için muhasebe hesap eşlemesi yok. Kartın muhasebe karşılığını tanımlayın."
                )
            try:
                bilgi = MuhasebeEntegrasyonService._hesap(anahtar, session=session)
            except ValueError as exc:
                raise ValueError(
                    f"{hesap.hesap_adi} için muhasebe eşlemesi eksik: {exc}"
                ) from exc
            hedef = session.get(HesapPlani, int(bilgi["id"]))
        if hedef is None:
            raise ValueError(f"{hesap.hesap_adi} muhasebe hesabı okunamadı.")
        fis_yaprak_hesap_zorunlu(session, hedef)
        return hedef

    @staticmethod
    def _karsi_dogrula(session, hizmet_id: int) -> tuple[HizmetKarti, HesapPlani]:
        kart = session.get(HizmetKarti, int(hizmet_id))
        if kart is None or not kart.aktif:
            raise ValueError("Gelir/gider hesabı bulunamadı veya pasif.")
        tur = (kart.hizmet_turu or "").upper()
        if tur not in ("GELIR", "GIDER"):
            raise ValueError("Karşı hesap gelir veya gider hesabı olmalı.")
        kod = (kart.muhasebe_gelir_kodu if tur == "GELIR" else kart.muhasebe_gider_kodu) or ""
        kod = kod.strip()
        if not kod:
            raise ValueError(
                f"{kart.hizmet_kodu} kartında muhasebe hesap eşlemesi yok. Rastgele hesap seçilmez."
            )
        from database.muhasebe_service import MuhasebeService

        firma_id = MuhasebeService.yerel_firma_id(session)
        hesap = session.scalar(
            select(HesapPlani).where(HesapPlani.firma_id == firma_id, HesapPlani.hesap_kodu == kod)
        )
        if hesap is None or not hesap.aktif:
            raise ValueError(f"Muhasebe hesabı {kod} bulunamadı veya pasif.")
        if hesap.hesap_turu not in ("Gelir", "Gider"):
            raise ValueError(f"{kod} gelir veya gider hesabı değil.")
        if (tur == "GELIR" and hesap.hesap_turu != "Gelir") or (tur == "GIDER" and hesap.hesap_turu != "Gider"):
            raise ValueError("Kart türü ile muhasebe hesabı türü uyuşmuyor.")
        from database.muhasebe_service import fis_yaprak_hesap_zorunlu

        fis_yaprak_hesap_zorunlu(session, hesap)
        return kart, hesap

    @staticmethod
    def _kur_ve_tl(hesap: FinansHesabi, tutar: Decimal, kur) -> tuple[str, Decimal, Decimal]:
        pb = (hesap.para_birimi or "TRY").strip().upper()
        if pb in ("TL", "YTL"):
            pb = "TRY"
        if pb == "TRY":
            return pb, Decimal("1"), tutar
        if kur is None or Decimal(str(kur)) <= 0:
            raise ValueError("Dövizli hesapta kur zorunlu; sıfır kurla tamamlanmaz.")
        kur_d = Decimal(str(kur))
        return pb, kur_d, _q(tutar * kur_d)

    @staticmethod
    def _ekstre_kalan(session, ekstre_id: int, *, haric_dekont_id: int | None = None) -> Decimal:
        ekstre = session.scalar(
            select(KrediKartiEkstre).where(KrediKartiEkstre.id == int(ekstre_id)).with_for_update()
        )
        if ekstre is None:
            raise ValueError("Ekstre bulunamadı.")
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService

        borclar = KrediKartiEkstreService.donem_borclari(
            session, kart_ids=[int(ekstre.kredi_karti_id)], sema_hazirla=False
        )
        donemler = (borclar.get(int(ekstre.kredi_karti_id)) or {}).get("donemler") or {}
        g = donemler.get(ekstre.kesim_tarihi)
        kalan = _q(g.get("kalan") if g is not None else ekstre.kalan)
        if haric_dekont_id:
            eski = session.scalar(
                select(func.coalesce(func.sum(BankaDekontTahsis.tutar), 0)).where(
                    BankaDekontTahsis.dekont_id == int(haric_dekont_id),
                    BankaDekontTahsis.ekstre_id == int(ekstre_id),
                )
            )
            kalan = _q(kalan + _q(eski))
        return kalan

    @staticmethod
    def onizleme(veri: dict) -> dict[str, Any]:
        BankaDekontService.ensure_schema()
        tur = (veri.get("tur") or "").upper()
        if tur not in (TUR_BORC, TUR_ALACAK):
            raise ValueError("Dekont türü borç veya alacak olmalı.")
        tutar = _q(veri.get("tutar"))
        if tutar <= 0:
            raise ValueError("Tutar sıfırdan büyük olmalı.")
        with get_session() as session:
            hesap = BankaDekontService._hesap_dogrula(session, int(veri["finans_hesap_id"]))
            kart, karsi = BankaDekontService._karsi_dogrula(session, int(veri["hizmet_id"]))
            pb, kur, tl = BankaDekontService._kur_ve_tl(hesap, tutar, veri.get("kur"))
            from database.finans_service import FinansService

            bakiye = FinansService.bakiye(hesap)
            kart_mi = FinansService.borc_hesabi_mi(hesap=hesap)
            yon = FinansService.defter_isareti(BankaDekontService.hareket_turu(tur), hesap.id)
            yeni = _q(bakiye + (tutar * yon))
            if tur == TUR_BORC:
                hedef_etki = f"{hesap.hesap_adi} hesabına borç {tl} TL yazılır"
                karsi_etki = f"{karsi.hesap_kodu} hesabına alacak {tl} TL yazılır"
            else:
                hedef_etki = f"{hesap.hesap_adi} hesabına alacak {tl} TL yazılır"
                karsi_etki = f"{karsi.hesap_kodu} hesabına borç {tl} TL yazılır"
            if kart_mi:
                hedef_etki += (
                    "; bu yön kart/kredi borcunu azaltır"
                    if yon < 0 and not FinansService.evo_yonlu_kart_hesap_mi(hesap)
                    else "; defter bakiyesi bu yönde değişir"
                )
            gelir_gider = BankaDekontService._gelir_gider_etki(tur, kart.hizmet_turu, tl)
            kapanacak = SIFIR
            kalan_sonra = None
            if veri.get("ekstre_id"):
                kalan = BankaDekontService._ekstre_kalan(session, int(veri["ekstre_id"]))
                if tutar > kalan:
                    raise ValueError(f"Tutar açık ekstre kalanını aşıyor ({kalan}).")
                if tur != TUR_BORC:
                    raise ValueError("Kart ekstresini kapatmayan yön kapatma olarak kaydedilemez.")
                kapanacak = tutar
                kalan_sonra = _q(kalan - tutar)
            return {
                "hedef_etki": hedef_etki,
                "karsi_etki": karsi_etki,
                "gelir_gider_etki": gelir_gider,
                "bakiye": bakiye,
                "yeni_bakiye": yeni,
                "kapanacak": kapanacak,
                "kalan_sonra": kalan_sonra,
                "para_birimi": pb,
                "tl": tl,
                "kur": kur,
            }

    @staticmethod
    def _gelir_gider_etki(tur: str, hizmet_turu: str, tl: Decimal) -> str:
        hizmet_turu = (hizmet_turu or "").upper()
        if tur == TUR_BORC and hizmet_turu == "GELIR":
            return f"Gelir {tl} TL artar"
        if tur == TUR_BORC and hizmet_turu == "GIDER":
            return f"Gider {tl} TL azalır"
        if tur == TUR_ALACAK and hizmet_turu == "GIDER":
            return f"Gider {tl} TL artar"
        return f"Gelir {tl} TL azalır"

    @staticmethod
    def _fis_yaz(session, dekont: BankaBorcAlacakDekont, hedef: HesapPlani, karsi: HesapPlani) -> int:
        from database.muhasebe_service import MuhasebeFisService

        tl = _q(dekont.tl_karsiligi)
        if dekont.tur == TUR_BORC:
            satirlar = [
                {"hesap_id": hedef.id, "borc": tl, "alacak": 0, "belge_no": dekont.belge_no},
                {"hesap_id": karsi.id, "borc": 0, "alacak": tl, "belge_no": dekont.belge_no},
            ]
        else:
            satirlar = [
                {"hesap_id": karsi.id, "borc": tl, "alacak": 0, "belge_no": dekont.belge_no},
                {"hesap_id": hedef.id, "borc": 0, "alacak": tl, "belge_no": dekont.belge_no},
            ]
        return MuhasebeFisService.kaydet(
            {
                "fis_tarihi": dekont.tarih,
                "fis_turu": "Mahsup Fişi",
                "durum": "Kesinleşmiş",
                "aciklama": dekont.aciklama,
                "belge_no": dekont.belge_no,
                "kaynak_turu": "banka_dekont",
                "kaynak_id": dekont.id,
                "satirlar": satirlar,
            },
            otomatik=True,
            session=session,
        )

    @staticmethod
    def _mali_yaz(session, dekont: BankaBorcAlacakDekont, hesap: FinansHesabi, kart: HizmetKarti) -> None:
        hareket = FinansHareketi(
            hesap_id=hesap.id,
            tarih=dekont.tarih,
            hareket_turu=BankaDekontService.hareket_turu(dekont.tur),
            belge_no=dekont.belge_no,
            tutar=dekont.tutar,
            para_birimi=dekont.para_birimi,
            kur=dekont.kur,
            tl_karsiligi=dekont.tl_karsiligi,
            aciklama=dekont.aciklama,
        )
        session.add(hareket)
        session.flush()
        dekont.finans_hareket_id = int(hareket.id)
        hedef = BankaDekontService._hedef_muhasebe(session, hesap)
        dekont.muhasebe_hedef_hesap_id = int(hedef.id)
        karsi = session.get(HesapPlani, int(dekont.muhasebe_karsi_hesap_id))
        if hedef is None or karsi is None:
            raise ValueError("Muhasebe hesabı okunamadı.")
        dekont.muhasebe_fis_id = BankaDekontService._fis_yaz(session, dekont, hedef, karsi)
        isaret = 1
        etki = BankaDekontService._gelir_gider_etki(dekont.tur, kart.hizmet_turu, dekont.tl_karsiligi)
        if "azalır" in etki:
            isaret = -1
        session.add(
            HizmetHareketi(
                hizmet_id=kart.id,
                tarih=dekont.tarih,
                hareket_turu="BANKA DEKONT",
                belge_no=dekont.belge_no,
                miktar=Decimal("1"),
                birim_fiyat=dekont.tl_karsiligi,
                tutar=dekont.tl_karsiligi,
                isaret=isaret,
                aciklama=etki,
            )
        )

    @staticmethod
    def _fis_fiziksel_sil(session, fis_id: int | None) -> None:
        if not fis_id:
            return
        from sqlalchemy.orm import selectinload

        fis = session.scalar(
            select(MuhasebeFisi).options(selectinload(MuhasebeFisi.satirlar)).where(MuhasebeFisi.id == int(fis_id))
        )
        if fis is None:
            return
        if fis.durum == "Kesinleşmiş":
            from database.muhasebe_service import MuhasebeFisService

            MuhasebeFisService._bakiye_uygula(session, fis.id, yon=-1)
        for satir in list(fis.satirlar):
            session.delete(satir)
        session.delete(fis)

    @staticmethod
    def _mali_geri_al(session, dekont: BankaBorcAlacakDekont, *, fiziksel: bool) -> None:
        """fiziksel=True: yalnız bu dekontun hareket/fiş/hizmet kaydı kalkar.
        fiziksel=False: özgün kayıt durur, bugünün ters hareketi yazılır.
        """
        if fiziksel:
            if dekont.finans_hareket_id and not dekont.mevcut_hareket_id:
                hareket = session.get(FinansHareketi, int(dekont.finans_hareket_id))
                if hareket is not None and hareket.belge_no == dekont.belge_no:
                    session.delete(hareket)
            if dekont.ters_finans_hareket_id:
                ters_h = session.get(FinansHareketi, int(dekont.ters_finans_hareket_id))
                if ters_h is not None and ters_h.belge_no == dekont.belge_no:
                    session.delete(ters_h)
            for h in session.scalars(
                select(HizmetHareketi).where(HizmetHareketi.belge_no == dekont.belge_no)
            ).all():
                session.delete(h)
            BankaDekontService._fis_fiziksel_sil(session, dekont.muhasebe_fis_id)
            BankaDekontService._fis_fiziksel_sil(session, dekont.ters_muhasebe_fis_id)
            dekont.finans_hareket_id = None
            dekont.muhasebe_fis_id = None
            dekont.ters_finans_hareket_id = None
            dekont.ters_muhasebe_fis_id = None
            return
        if dekont.mevcut_hareket_id or dekont.durum == "IPTAL":
            return
        from database.muhasebe_service import MuhasebeFisService

        if dekont.muhasebe_fis_id:
            ters_id = MuhasebeFisService.iptal(
                int(dekont.muhasebe_fis_id),
                dekont.iptal_nedeni or "Dekont iptali",
                otomatik=True,
                session=session,
            )
            dekont.ters_muhasebe_fis_id = ters_id
        if dekont.finans_hareket_id:
            asil = session.get(FinansHareketi, int(dekont.finans_hareket_id))
            if asil is not None:
                ters = FinansHareketi(
                    hesap_id=asil.hesap_id,
                    tarih=date.today(),
                    hareket_turu=BankaDekontService.hareket_turu(dekont.tur) + " İPTAL",
                    belge_no=dekont.belge_no,
                    tutar=asil.tutar,
                    para_birimi=asil.para_birimi,
                    kur=asil.kur,
                    tl_karsiligi=asil.tl_karsiligi,
                    aciklama=f"İptal: {dekont.aciklama}",
                )
                session.add(ters)
                session.flush()
                dekont.ters_finans_hareket_id = int(ters.id)
        for h in session.scalars(
            select(HizmetHareketi).where(
                HizmetHareketi.belge_no == dekont.belge_no,
                HizmetHareketi.hareket_turu == "BANKA DEKONT",
            )
        ).all():
            session.add(
                HizmetHareketi(
                    hizmet_id=h.hizmet_id,
                    tarih=date.today(),
                    hareket_turu="BANKA DEKONT İPTAL",
                    belge_no=dekont.belge_no,
                    miktar=h.miktar,
                    birim_fiyat=h.birim_fiyat,
                    tutar=h.tutar,
                    isaret=-int(h.isaret or 1),
                    aciklama=f"İptal: {h.aciklama or ''}",
                )
            )

    @staticmethod
    def kaydet(veri: dict) -> dict[str, Any]:
        yazma_zorunlu("finans_duzenleme")
        BankaDekontService.ensure_schema()
        anahtar = (veri.get("istek_anahtari") or "").strip()
        if not anahtar:
            raise ValueError("İşlem anahtarı zorunlu.")
        parmak = BankaDekontService._parmak(veri)
        firma_id = _firma_id()
        with get_session() as session:
            once = session.scalar(
                select(BankaDekontIstek).where(
                    BankaDekontIstek.firma_id == firma_id,
                    BankaDekontIstek.istek_anahtari == anahtar,
                )
            )
            if once is not None:
                if once.durum == "SILINDI":
                    raise ValueError("Bu işlem silinmiş dekonta aittir; kayıt yeniden oluşturulmaz.")
                if once.parmak_izi != parmak:
                    raise ValueError("Aynı işlem anahtarı farklı içerikle kullanılamaz.")
                mevcut = session.get(BankaBorcAlacakDekont, int(once.dekont_id))
                return {"id": mevcut.id, "belge_no": mevcut.belge_no, "mevcut": True, "surum": mevcut.surum}

            tur = (veri.get("tur") or "").upper()
            if tur not in (TUR_BORC, TUR_ALACAK):
                raise ValueError("Dekont türü borç veya alacak olmalı.")
            tutar = _q(veri.get("tutar"))
            if tutar <= 0:
                raise ValueError("Tutar sıfırdan büyük olmalı; yön tür ile seçilir.")
            aciklama = (veri.get("aciklama") or "").strip()
            if not aciklama:
                raise ValueError("Gerekçe/açıklama zorunlu.")
            tarih = veri.get("tarih")
            if not isinstance(tarih, date):
                raise ValueError("İşlem tarihi zorunlu.")
            from database.muhasebe_service import kapali_donem_zorunlu_degil

            kapali_donem_zorunlu_degil(session, tarih, "Banka dekontu")
            hesap = BankaDekontService._hesap_dogrula(session, int(veri["finans_hesap_id"]))
            kart, karsi = BankaDekontService._karsi_dogrula(session, int(veri["hizmet_id"]))
            pb, kur, tl = BankaDekontService._kur_ve_tl(hesap, tutar, veri.get("kur"))
            ekstre_id = veri.get("ekstre_id")
            if ekstre_id:
                BankaDekontService._kapatma_dogrula(session, hesap, int(ekstre_id), tur, tutar)
            mevcut_hareket_id = veri.get("mevcut_hareket_id")
            if mevcut_hareket_id:
                BankaDekontService._mevcut_hareket_dogrula(
                    session, hesap, int(mevcut_hareket_id), tur, tutar, pb
                )

            dekont = BankaBorcAlacakDekont(
                firma_id=firma_id,
                belge_no=BankaDekontService._sonraki_no(session),
                tur=tur,
                finans_hesap_id=hesap.id,
                hizmet_id=kart.id,
                muhasebe_karsi_hesap_id=karsi.id,
                muhasebe_hedef_hesap_id=int(BankaDekontService._hedef_muhasebe(session, hesap).id),
                tarih=tarih,
                tutar=tutar,
                para_birimi=pb,
                kur=kur,
                tl_karsiligi=tl,
                aciklama=aciklama,
                referans=(veri.get("referans") or "").strip() or None,
                durum="AKTIF",
                surum=1,
                mevcut_hareket_id=int(mevcut_hareket_id) if mevcut_hareket_id else None,
                kullanici=getattr(oturum, "kullanici_adi", None) or getattr(oturum, "ad_soyad", None),
            )
            session.add(dekont)
            session.flush()
            if mevcut_hareket_id:
                dekont.finans_hareket_id = int(mevcut_hareket_id)
            else:
                BankaDekontService._mali_yaz(session, dekont, hesap, kart)
            if ekstre_id:
                session.add(
                    BankaDekontTahsis(
                        dekont_id=dekont.id,
                        ekstre_id=int(ekstre_id),
                        tutar=tutar,
                        kapatma_sebebi=KAPATMA_SEBEBI,
                    )
                )
            session.add(
                BankaDekontIstek(
                    firma_id=firma_id,
                    istek_anahtari=anahtar,
                    parmak_izi=parmak,
                    dekont_id=dekont.id,
                    belge_no=dekont.belge_no,
                    durum="AKTIF",
                )
            )
            session.flush()
            sonuc = {"id": int(dekont.id), "belge_no": dekont.belge_no, "mevcut": False, "surum": 1}
        if veri.get("ekstre_id"):
            from database.kredi_karti_ekstre_service import KrediKartiEkstreService

            KrediKartiEkstreService.ekstreleri_hesapla(yaz=True)
        return sonuc

    @staticmethod
    def _kapatma_dogrula(session, hesap, ekstre_id: int, tur: str, tutar: Decimal, haric=None) -> None:
        ekstre = session.get(KrediKartiEkstre, int(ekstre_id))
        if ekstre is None:
            raise ValueError("Ekstre bulunamadı.")
        kart = session.get(KrediKartiTanimi, int(ekstre.kredi_karti_id))
        if kart is None or int(kart.bagli_hesap_id or 0) != int(hesap.id):
            raise ValueError("Ekstre seçilen kart hesabına ait değil.")
        if (ekstre.para_birimi or "TRY").upper() != (hesap.para_birimi or "TRY").upper():
            raise ValueError("Ekstre para birimi hesapla uyuşmuyor.")
        if tur != TUR_BORC:
            raise ValueError("Kart ekstresini kapatmayan yön kapatma olarak kaydedilemez.")
        kalan = BankaDekontService._ekstre_kalan(session, ekstre_id, haric_dekont_id=haric)
        if tutar > kalan:
            raise ValueError(f"Tutar açık kalanı aşıyor ({kalan}).")

    @staticmethod
    def _mevcut_hareket_dogrula(session, hesap, hareket_id, tur, tutar, pb) -> None:
        hareket = session.get(FinansHareketi, int(hareket_id))
        if hareket is None or int(hareket.hesap_id) != int(hesap.id):
            raise ValueError("Eşlenecek hareket bu hesapta yok.")
        if _q(hareket.tutar) != tutar:
            raise ValueError("Mevcut hareket tutarı dekont tutarıyla aynı değil.")
        if (hareket.para_birimi or "TRY").upper() != pb:
            raise ValueError("Mevcut hareket para birimi uyuşmuyor.")
        from database.finans_service import FinansService

        beklenen = FinansService.defter_isareti(BankaDekontService.hareket_turu(tur), hesap.id)
        gercek = FinansService.defter_isareti(hareket.hareket_turu, hesap.id)
        if beklenen != gercek:
            raise ValueError("Mevcut hareketin yönü dekont yönüyle uyuşmuyor.")

    @staticmethod
    def getir(dekont_id: int) -> dict[str, Any]:
        BankaDekontService.ensure_schema()
        with get_session() as session:
            d = session.get(BankaBorcAlacakDekont, int(dekont_id))
            if d is None:
                raise ValueError("Dekont bulunamadı veya silinmiş.")
            tahsis = session.scalars(
                select(BankaDekontTahsis).where(BankaDekontTahsis.dekont_id == d.id)
            ).all()
            return {
                "id": d.id,
                "belge_no": d.belge_no,
                "tur": d.tur,
                "finans_hesap_id": d.finans_hesap_id,
                "hizmet_id": d.hizmet_id,
                "tarih": d.tarih,
                "tutar": d.tutar,
                "para_birimi": d.para_birimi,
                "kur": d.kur,
                "tl_karsiligi": d.tl_karsiligi,
                "aciklama": d.aciklama,
                "referans": d.referans,
                "durum": d.durum,
                "surum": d.surum,
                "olusturma": d.olusturma,
                "iptal_tarihi": d.iptal_tarihi,
                "tahsisler": [{"ekstre_id": t.ekstre_id, "tutar": t.tutar} for t in tahsis],
            }

    @staticmethod
    def listele(*, finans_hesap_id: int | None = None) -> list[dict[str, Any]]:
        BankaDekontService.ensure_schema()
        with get_session() as session:
            q = select(BankaBorcAlacakDekont).order_by(BankaBorcAlacakDekont.id.desc())
            if finans_hesap_id:
                q = q.where(BankaBorcAlacakDekont.finans_hesap_id == int(finans_hesap_id))
            return [
                {
                    "id": d.id,
                    "belge_no": d.belge_no,
                    "tur": d.tur,
                    "tarih": d.tarih,
                    "tutar": d.tutar,
                    "durum": d.durum,
                    "finans_hesap_id": d.finans_hesap_id,
                    "hizmet_id": d.hizmet_id,
                }
                for d in session.scalars(q).all()
            ]

    @staticmethod
    def ekstre_kapatmalari(ekstre_id: int) -> list[dict[str, Any]]:
        BankaDekontService.ensure_schema()
        with get_session() as session:
            rows = session.execute(
                select(BankaDekontTahsis, BankaBorcAlacakDekont)
                .join(BankaBorcAlacakDekont, BankaBorcAlacakDekont.id == BankaDekontTahsis.dekont_id)
                .where(
                    BankaDekontTahsis.ekstre_id == int(ekstre_id),
                    BankaBorcAlacakDekont.durum == "AKTIF",
                )
            ).all()
            return [
                {
                    "dekont_id": d.id,
                    "belge_no": d.belge_no,
                    "tarih": d.tarih,
                    "tutar": t.tutar,
                    "aciklama": d.aciklama,
                    "kapatma_sebebi": t.kapatma_sebebi or KAPATMA_SEBEBI,
                }
                for t, d in rows
            ]

    @staticmethod
    def belge_ile_id(belge_no: str) -> int | None:
        BankaDekontService.ensure_schema()
        with get_session() as session:
            d = session.scalar(
                select(BankaBorcAlacakDekont).where(BankaBorcAlacakDekont.belge_no == (belge_no or "").strip())
            )
            return int(d.id) if d is not None else None

    @staticmethod
    def guncelle(dekont_id: int, veri: dict, *, surum: int) -> dict[str, Any]:
        yazma_zorunlu("finans_duzenleme")
        BankaDekontService.ensure_schema()
        with get_session() as session:
            d = session.get(BankaBorcAlacakDekont, int(dekont_id))
            if d is None:
                raise ValueError("Dekont bulunamadı veya silinmiş.")
            if d.durum != "AKTIF":
                raise ValueError("İptal edilmiş dekont güncellenerek yeniden etkinleşmez.")
            if int(d.surum) != int(surum):
                raise ValueError(f"Kayıt değişmiş. Güncel sürüm {d.surum}. Taslak korundu.")
            if d.mevcut_hareket_id:
                raise ValueError("Mevcut harekete bağlanan dekontun mali yönü buradan değiştirilmez.")
            from database.muhasebe_service import kapali_donem_mi

            if kapali_donem_mi(session, d.tarih):
                raise ValueError(
                    "Dekontun dönemi kapalı. Yerinde güncelleme yapılamaz; iptal/ters kayıt yolunu kullanın."
                )
            eski_tahsis = list(
                session.scalars(select(BankaDekontTahsis).where(BankaDekontTahsis.dekont_id == d.id)).all()
            )
            eski_ekstre = eski_tahsis[0].ekstre_id if eski_tahsis else None
            BankaDekontService._mali_geri_al(session, d, fiziksel=True)
            for t in eski_tahsis:
                session.delete(t)
            session.flush()
            tur = (veri.get("tur") or d.tur).upper()
            tutar = _q(veri.get("tutar", d.tutar))
            if tutar <= 0:
                raise ValueError("Tutar sıfırdan büyük olmalı.")
            aciklama = (veri.get("aciklama") or "").strip()
            if not aciklama:
                raise ValueError("Gerekçe/açıklama zorunlu.")
            hesap = BankaDekontService._hesap_dogrula(session, int(veri.get("finans_hesap_id") or d.finans_hesap_id))
            kart, karsi = BankaDekontService._karsi_dogrula(session, int(veri.get("hizmet_id") or d.hizmet_id))
            pb, kur, tl = BankaDekontService._kur_ve_tl(hesap, tutar, veri.get("kur", d.kur))
            ekstre_id = veri.get("ekstre_id", eski_ekstre)
            if ekstre_id:
                BankaDekontService._kapatma_dogrula(
                    session, hesap, int(ekstre_id), tur, tutar, haric=d.id
                )
            d.tur = tur
            d.finans_hesap_id = hesap.id
            d.hizmet_id = kart.id
            d.muhasebe_karsi_hesap_id = karsi.id
            d.muhasebe_hedef_hesap_id = int(BankaDekontService._hedef_muhasebe(session, hesap).id)
            d.tarih = veri.get("tarih") or d.tarih
            d.tutar = tutar
            d.para_birimi = pb
            d.kur = kur
            d.tl_karsiligi = tl
            d.aciklama = aciklama
            d.referans = (veri.get("referans") or "").strip() or None
            d.surum = int(d.surum) + 1
            d.guncelleme = datetime.now()
            BankaDekontService._mali_yaz(session, d, hesap, kart)
            if ekstre_id:
                session.add(
                    BankaDekontTahsis(dekont_id=d.id, ekstre_id=int(ekstre_id), tutar=tutar)
                )
            sonuc = {"id": d.id, "belge_no": d.belge_no, "surum": d.surum}
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService

        KrediKartiEkstreService.ekstreleri_hesapla(yaz=True)
        return sonuc

    @staticmethod
    def iptal(dekont_id: int, neden: str, *, surum: int) -> None:
        yazma_zorunlu("finans_duzenleme")
        if not (neden or "").strip():
            raise ValueError("İptal gerekçesi zorunlu.")
        with get_session() as session:
            d = session.get(BankaBorcAlacakDekont, int(dekont_id))
            if d is None:
                raise ValueError("Dekont bulunamadı.")
            if int(d.surum) != int(surum):
                raise ValueError(f"Kayıt değişmiş. Güncel sürüm {d.surum}.")
            if d.durum == "IPTAL":
                return
            d.iptal_nedeni = neden.strip()
            d.iptal_tarihi = date.today()
            if not d.mevcut_hareket_id:
                BankaDekontService._mali_geri_al(session, d, fiziksel=False)
            # Tahsis satırı iz için kalır; güncel kalan iptal dekontu saymaz.
            d.durum = "IPTAL"
            d.surum = int(d.surum) + 1
            d.guncelleme = datetime.now()
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService

        KrediKartiEkstreService.ekstreleri_hesapla(yaz=True)

    @staticmethod
    def kalici_sil(dekont_id: int, *, surum: int) -> None:
        yazma_zorunlu("finans_duzenleme")
        with get_session() as session:
            d = session.get(BankaBorcAlacakDekont, int(dekont_id))
            if d is None:
                raise ValueError("Dekont bulunamadı.")
            if int(d.surum) != int(surum):
                raise ValueError(f"Kayıt değişmiş. Güncel sürüm {d.surum}.")
            from database.muhasebe_service import kapali_donem_mi

            if kapali_donem_mi(session, d.tarih) or (
                d.iptal_tarihi is not None and kapali_donem_mi(session, d.iptal_tarihi)
            ):
                raise ValueError(
                    "Kapalı dönemde kalıcı silme yapılamaz. İptal/ters kayıt yolunu kullanın."
                )
            if not d.mevcut_hareket_id:
                BankaDekontService._mali_geri_al(session, d, fiziksel=True)
            for t in session.scalars(select(BankaDekontTahsis).where(BankaDekontTahsis.dekont_id == d.id)).all():
                session.delete(t)
            istekler = session.scalars(
                select(BankaDekontIstek).where(BankaDekontIstek.dekont_id == d.id)
            ).all()
            for istek in istekler:
                istek.durum = "SILINDI"
                istek.dekont_id = None
            session.delete(d)
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService

        KrediKartiEkstreService.ekstreleri_hesapla(yaz=True)

    @staticmethod
    def eslestir(dekont_id: int, ekstre_id: int, tutar, *, surum: int) -> None:
        yazma_zorunlu("finans_duzenleme")
        tutar = _q(tutar)
        with get_session() as session:
            d = session.get(BankaBorcAlacakDekont, int(dekont_id))
            if d is None or d.durum != "AKTIF":
                raise ValueError("Etkin dekont bulunamadı.")
            if int(d.surum) != int(surum):
                raise ValueError(f"Kayıt değişmiş. Güncel sürüm {d.surum}.")
            kullanilan = _q(
                session.scalar(
                    select(func.coalesce(func.sum(BankaDekontTahsis.tutar), 0)).where(
                        BankaDekontTahsis.dekont_id == d.id
                    )
                )
            )
            if tutar <= 0 or kullanilan + tutar > _q(d.tutar):
                raise ValueError("Tahsis, dekontun kullanılabilir tutarını aşamaz.")
            hesap = session.get(FinansHesabi, int(d.finans_hesap_id))
            BankaDekontService._kapatma_dogrula(session, hesap, int(ekstre_id), d.tur, tutar)
            session.add(BankaDekontTahsis(dekont_id=d.id, ekstre_id=int(ekstre_id), tutar=tutar))
            d.surum = int(d.surum) + 1
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService

        KrediKartiEkstreService.ekstreleri_hesapla(yaz=True)

    @staticmethod
    def eslestirmeyi_kaldir(dekont_id: int, *, surum: int) -> None:
        yazma_zorunlu("finans_duzenleme")
        with get_session() as session:
            d = session.get(BankaBorcAlacakDekont, int(dekont_id))
            if d is None:
                raise ValueError("Dekont bulunamadı.")
            if int(d.surum) != int(surum):
                raise ValueError(f"Kayıt değişmiş. Güncel sürüm {d.surum}.")
            for t in session.scalars(select(BankaDekontTahsis).where(BankaDekontTahsis.dekont_id == d.id)).all():
                session.delete(t)
            d.surum = int(d.surum) + 1
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService

        KrediKartiEkstreService.ekstreleri_hesapla(yaz=True)

    @staticmethod
    def donem_tahsisleri(session, *, tarih: date | None = None) -> list[tuple]:
        """(kredi_karti_id, ekstre_id, tutar, kesim, belge, tarih, dekont_id).

        İptal, iptal tarihinden sonraki raporlarda sayılmaz; iptal gününden önceki
        raporda özgün tahsis durur.
        """
        try:
            q = (
                select(BankaDekontTahsis, BankaBorcAlacakDekont, KrediKartiEkstre)
                .join(BankaBorcAlacakDekont, BankaBorcAlacakDekont.id == BankaDekontTahsis.dekont_id)
                .join(KrediKartiEkstre, KrediKartiEkstre.id == BankaDekontTahsis.ekstre_id)
            )
            satirlar = []
            for tahsis, dekont, ekstre in session.execute(q).all():
                if tarih is not None and dekont.tarih > tarih:
                    continue
                if dekont.durum == "IPTAL":
                    if tarih is None:
                        continue
                    if dekont.iptal_tarihi is not None and dekont.iptal_tarihi <= tarih:
                        continue
                elif dekont.durum != "AKTIF":
                    continue
                satirlar.append(
                    (
                        int(ekstre.kredi_karti_id),
                        int(ekstre.id),
                        _q(tahsis.tutar),
                        ekstre.kesim_tarihi,
                        dekont.belge_no,
                        dekont.tarih,
                        int(dekont.id),
                    )
                )
            return satirlar
        except Exception:
            return []

    @staticmethod
    def gelir_etkisi_tl(baslangic: date, bitis: date) -> Decimal:
        return _q(sum((k["tl"] for k in BankaDekontService.gelir_kayitlari(baslangic, bitis)), SIFIR))

    @staticmethod
    def gelir_kayitlari(baslangic: date, bitis: date) -> list[dict[str, Any]]:
        """Gelir hesabına bağlı dekontların işaretli gelir etkisi."""
        BankaDekontService.ensure_schema()
        kayitlar: list[dict[str, Any]] = []

        def _ekle(dekont, kart, tarih, tutar, aciklama):
            tutar = _q(tutar)
            kayitlar.append({
                "tarih": tarih,
                "evrak_turu": "Banka dekontu",
                "belge_no": dekont.belge_no or "",
                "cari_banka": "—",
                "hesap": f"{kart.hizmet_kodu} — {kart.hizmet_adi}",
                "aciklama": aciklama or "",
                "belge_tutar": _q(dekont.tutar),
                "katki": tutar,
                "pb": (dekont.para_birimi or "TRY").upper(),
                "tl": tutar,
                "satir_id": int(dekont.id),
                "sube_id": None,
                "gelir_turu": "Banka dekontu geliri",
                "ac": {"modul": "banka_dekont", "id": int(dekont.id), "belge_no": dekont.belge_no or ""},
            })

        with get_session() as session:
            rows = session.execute(
                select(BankaBorcAlacakDekont, HizmetKarti)
                .join(HizmetKarti, HizmetKarti.id == BankaBorcAlacakDekont.hizmet_id)
                .where(
                    BankaBorcAlacakDekont.durum.in_(("AKTIF", "IPTAL")),
                    BankaBorcAlacakDekont.tarih >= baslangic,
                    BankaBorcAlacakDekont.tarih <= bitis,
                    HizmetKarti.hizmet_turu == "GELIR",
                )
            ).all()
            for dekont, kart in rows:
                if dekont.mevcut_hareket_id:
                    continue
                _ekle(dekont, kart, dekont.tarih,
                      dekont.tl_karsiligi if dekont.tur == TUR_BORC else -dekont.tl_karsiligi, dekont.aciklama)
            iptaller = session.execute(
                select(BankaBorcAlacakDekont, HizmetKarti)
                .join(HizmetKarti, HizmetKarti.id == BankaBorcAlacakDekont.hizmet_id)
                .where(
                    BankaBorcAlacakDekont.durum == "IPTAL",
                    BankaBorcAlacakDekont.iptal_tarihi >= baslangic,
                    BankaBorcAlacakDekont.iptal_tarihi <= bitis,
                    HizmetKarti.hizmet_turu == "GELIR",
                )
            ).all()
            for dekont, kart in iptaller:
                if dekont.mevcut_hareket_id:
                    continue
                # Ters kayıt, özgün gelir etkisini iptal döneminde geri alır.
                _ekle(dekont, kart, dekont.iptal_tarihi,
                      -dekont.tl_karsiligi if dekont.tur == TUR_BORC else dekont.tl_karsiligi,
                      f"İptal: {dekont.aciklama}")
        return kayitlar

    @staticmethod
    def gider_satirlari(baslangic: date, bitis: date, session) -> list[dict[str, Any]]:
        from database.gider_rapor_service import GiderRaporService

        try:
            rows = session.execute(
                select(BankaBorcAlacakDekont, HizmetKarti)
                .join(HizmetKarti, HizmetKarti.id == BankaBorcAlacakDekont.hizmet_id)
                .where(HizmetKarti.hizmet_turu == "GIDER")
            ).all()
        except Exception:
            return []
        out = []
        for dekont, kart in rows:
            if dekont.mevcut_hareket_id:
                continue
            sinif = GiderRaporService.kart_siniflandirma(kart)
            if dekont.durum in ("AKTIF", "IPTAL") and baslangic <= dekont.tarih <= bitis:
                net = dekont.tl_karsiligi if dekont.tur == TUR_ALACAK else -dekont.tl_karsiligi
                out.append(
                    {
                        "kaynak": "banka_dekont",
                        "kaynak_id": dekont.id,
                        "satir_id": dekont.id,
                        "belge_no": dekont.belge_no,
                        "tarih": dekont.tarih,
                        "vade": dekont.tarih,
                        "cari_id": None,
                        "cari_ad": dekont.aciklama,
                        "net": net,
                        "vergi": SIFIR,
                        "brut": net,
                        "iade": net < 0,
                        "muhasebe_durum": "",
                        **sinif,
                    }
                )
            if (
                dekont.durum == "IPTAL"
                and dekont.iptal_tarihi is not None
                and baslangic <= dekont.iptal_tarihi <= bitis
            ):
                net = -(dekont.tl_karsiligi if dekont.tur == TUR_ALACAK else -dekont.tl_karsiligi)
                out.append(
                    {
                        "kaynak": "banka_dekont",
                        "kaynak_id": dekont.id,
                        "satir_id": dekont.id,
                        "belge_no": dekont.belge_no,
                        "tarih": dekont.iptal_tarihi,
                        "vade": dekont.iptal_tarihi,
                        "cari_id": None,
                        "cari_ad": f"İptal: {dekont.aciklama}",
                        "net": net,
                        "vergi": SIFIR,
                        "brut": net,
                        "iade": True,
                        "muhasebe_durum": "",
                        **sinif,
                    }
                )
        return out
