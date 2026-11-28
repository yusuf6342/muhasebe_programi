"""POS komisyon / kesinti gider fişi — rapor ve izlenebilirlik (ikinci kasa hareketi yok).

POS bakiyesi zaten ``POS KOMİSYON`` finans hareketiyle düşer. Bu servis yalnızca
``GiderFisi`` kaydı üretir/günceller ki Gelir-Gider ve gider raporları komisyonu
görsün. Aynı ``pos_valor_id`` için ikinci fiş üretmez; iptal / tutar değişiminde
mevcut fişi günceller veya iptal eder.

Muhasebe fişi ``pos_tahsilat_fisi`` üzerinden üretilir; gider fişi ayrıca muhasebe
fişi yazmaz (çift kayıt engeli). Eksik eşlemede ``muhasebe_durum=BEKLIYOR``.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select

from database.database import engine, get_session
from database.models.finans import GiderFisi, PosValorKaydi
from database.modul_sema import eksik_kolonlari_ekle, surum_uygula

log = logging.getLogger(__name__)

GECIS_MODULU = "pos_komisyon_gider"
GECIS_SURUMU = 2

GIDER_TURU_KOMISYON = "POS_KOMISYON"
GIDER_TURU_KESINTI = "POS_KESINTI"
POS_GIDER_TURLERI = frozenset({GIDER_TURU_KOMISYON, GIDER_TURU_KESINTI})

# Firma gider kartları — önce mevcut kart (ad/kod) aranır; yoksa oluşturulur
HIZMET_KAYNAK = "CIN_POS"
HIZMET_KOMISYON = {
    "kaynak_kimlik": "pos_komisyon",
    # Tercih edilen mevcut kart (DNM_D2: FMZ-00002)
    "tercih_kodlar": ("FMZ-00002",),
    "tercih_adlar": (
        "BANKA KREDİ KARTI KOMİSYON GİDERLERİ",
        "Banka Kredi Kartı Komisyon Giderleri",
    ),
    "kod": "FMZ-00002",
    "ad": "BANKA KREDİ KARTI KOMİSYON GİDERLERİ",
}
HIZMET_KESINTI = {
    "kaynak_kimlik": "pos_kesinti",
    "tercih_kodlar": ("FMZ-00003",),
    "tercih_adlar": (
        "BANKA HAVALE VE DİĞER KOMİSYON GİDERLERİ",
        "Banka Havale ve Diğer Komisyon Giderleri",
    ),
    "kod": "FMZ-00003",
    "ad": "BANKA HAVALE VE DİĞER KOMİSYON GİDERLERİ",
}

DURUM_BEKLIYOR = "BEKLIYOR"
DURUM_HAZIR = "HAZIR"
DURUM_AKTARILDI = "AKTARILDI"
DURUM_ETIKET = {
    DURUM_BEKLIYOR: "Muhasebe hesabı bekliyor",
    DURUM_HAZIR: "Hesap hazır",
    DURUM_AKTARILDI: "Muhasebeye aktarıldı",
}

SIFIR = Decimal("0.00")
GIDER_FISI_KOLONLAR = {
    "kaynak_pos_valor_id": "INTEGER",
    "pos_gider_kesin": "INTEGER",  # 0=tahmini, 1=kesinleşmiş
}


def _q(v) -> Decimal:
    try:
        return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        return SIFIR


def _gecis_v1(motor) -> None:
    eksik_kolonlari_ekle(motor, "gider_fisleri", GIDER_FISI_KOLONLAR)
    from sqlalchemy import text

    with motor.begin() as baglanti:
        baglanti.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_gider_fis_pos_valor "
                'ON "gider_fisleri" ("kaynak_pos_valor_id")'
            )
        )


def _gecis_v2(motor) -> None:
    """v1 kolonları + hizmet kartı şeması (hizmet_id zaten GiderFisi'nde)."""
    _gecis_v1(motor)


class PosKomisyonGiderService:
    @staticmethod
    def schema_hazirla(hedef_engine=None) -> None:
        eng = hedef_engine if hedef_engine is not None else engine
        if eng is None:
            return
        import database.models.finans  # noqa: F401
        import database.models.hizmet  # noqa: F401

        GiderFisi.__table__.create(eng, checkfirst=True)
        from database.models.hizmet import HizmetKarti

        HizmetKarti.__table__.create(eng, checkfirst=True)
        surum_uygula(eng, GECIS_MODULU, 1, _gecis_v1)
        surum_uygula(eng, GECIS_MODULU, GECIS_SURUMU, _gecis_v2)

    @staticmethod
    def durum_etiket(durum: str | None) -> str:
        d = (durum or "").strip().upper()
        return DURUM_ETIKET.get(d, d or "—")

    @staticmethod
    def pos_gider_turu_mi(gider_turu: str | None) -> bool:
        return (gider_turu or "").strip().upper() in POS_GIDER_TURLERI

    @staticmethod
    def _belge_no(session, pv: PosValorKaydi, ek: str) -> str:
        base = (pv.belge_no or f"PV{pv.id}").strip()
        aday = f"{base}-{ek}"
        mevcut = session.scalar(select(GiderFisi).where(GiderFisi.belge_no == aday))
        if mevcut is None:
            return aday
        # Çakışmada id ekle (idempotent arama kaynak_pos_valor_id ile yapılır)
        return f"{base}-{ek}-{int(pv.id)}"

    @staticmethod
    def _firma_esleme(session) -> dict | None:
        try:
            from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService

            return MuhasebeEntegrasyonService._hesap("pos_komisyon_gideri", session=session)
        except Exception:
            return None

    @staticmethod
    def hizmet_karti_coz(session, gider_turu: str):
        """POS komisyon/kesinti için gider hizmet kartı; yoksa oluşturur (idempotent).

        Öncelik:
        1) Tercih edilen mevcut kart (FMZ-00002 / «Banka Kredi Kartı Komisyon Giderleri»)
        2) kaynak_sistem+kimlik
        3) kod
        4) oluştur (yalnız yoksa; mükerrer ad üretmez)
        """
        from database.models.hizmet import HizmetKarti
        from sqlalchemy import func

        meta = HIZMET_KOMISYON if (gider_turu or "").upper() == GIDER_TURU_KOMISYON else HIZMET_KESINTI
        kart = None
        # 1) Tercih kod / ad (mevcut firma kartı)
        for kod in meta.get("tercih_kodlar") or ():
            kart = session.scalar(
                select(HizmetKarti).where(
                    func.upper(HizmetKarti.hizmet_kodu) == str(kod).upper()
                )
            )
            if kart is not None:
                break
        if kart is None:
            for ad in meta.get("tercih_adlar") or ():
                kart = session.scalar(
                    select(HizmetKarti).where(
                        func.upper(func.trim(HizmetKarti.hizmet_adi))
                        == str(ad).strip().upper()
                    )
                )
                if kart is not None:
                    break
        # 2) Kaynak izi
        if kart is None:
            kart = session.scalar(
                select(HizmetKarti).where(
                    HizmetKarti.kaynak_sistem == HIZMET_KAYNAK,
                    HizmetKarti.kaynak_kimlik == meta["kaynak_kimlik"],
                )
            )
        # 3) Kod
        if kart is None:
            kart = session.scalar(
                select(HizmetKarti).where(HizmetKarti.hizmet_kodu == meta["kod"])
            )
        if kart is None:
            # Kod çakışmasın: FMZ-00002 doluysa benzersiz yedek
            kod = meta["kod"]
            if session.scalar(select(HizmetKarti).where(HizmetKarti.hizmet_kodu == kod)):
                kod = f"SYS-POS-{meta['kaynak_kimlik'][:8].upper()}"
            kart = HizmetKarti(
                hizmet_kodu=kod,
                hizmet_adi=meta["ad"],
                hizmet_turu="GIDER",
                gider_sinifi="FINANS_MALI",
                rapor_ana_grup="POS",
                sonuc_yeri="O",
                maliyet_davranisi="DEGISKEN",
                duzenlilik="DUZENLI",
                birim="Adet",
                kdv_orani=Decimal("0"),
                kaynak_sistem=HIZMET_KAYNAK,
                kaynak_kimlik=meta["kaynak_kimlik"],
                aktif=True,
            )
            esleme = PosKomisyonGiderService._firma_esleme(session)
            if esleme and esleme.get("kod"):
                kart.muhasebe_gider_kodu = esleme["kod"]
            session.add(kart)
            session.flush()
        # Kaynak izi + rapor sınıfı (mevcut kartın adını kullanıcı düzenlediyse ezme)
        if not (kart.kaynak_sistem or "").strip() or kart.kaynak_sistem == HIZMET_KAYNAK:
            kart.kaynak_sistem = HIZMET_KAYNAK
            kart.kaynak_kimlik = meta["kaynak_kimlik"]
        if not (kart.rapor_ana_grup or "").strip():
            kart.rapor_ana_grup = "POS"
        if not (kart.gider_sinifi or "").strip():
            kart.gider_sinifi = "FINANS_MALI"
        if not (kart.sonuc_yeri or "").strip():
            kart.sonuc_yeri = "O"
        return kart

    @staticmethod
    def _hizmet_hesabi(session, hizmet_id: int | None) -> dict | None:
        """Hizmet kartındaki muhasebe_gider_kodu (yapılandırılmışsa, sabit kod uydurmaz)."""
        if not hizmet_id:
            return None
        try:
            from database.models.hizmet import HizmetKarti
            from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService

            hk = session.get(HizmetKarti, int(hizmet_id))
            kod = (getattr(hk, "muhasebe_gider_kodu", None) or "").strip() if hk else ""
            if not kod:
                return None
            return MuhasebeEntegrasyonService._hesap_kodla(
                kod, "Hizmet kartı gider hesabı", session=session
            )
        except Exception:
            return None

    @staticmethod
    def _kart_komisyon_hesabi(session, pv: PosValorKaydi, *, hizmet_id: int | None = None) -> dict | None:
        """Öncelik: POS kart komisyon hesabı → hizmet kartı gider kodu → firma eşlemesi.

        Hesap kodu uydurulmaz; eşleme/kart yoksa None (BEKLIYOR).
        """
        try:
            from database.models.finans import FinansHesabi
            from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService

            pos = session.get(FinansHesabi, int(pv.pos_hesap_id))
            if pos is not None:
                hid = getattr(pos, "muhasebe_komisyon_hesap_id", None)
                if hid:
                    from database.models.genel_muhasebe import HesapPlani

                    hp = session.get(HesapPlani, int(hid))
                    if hp is not None:
                        kod = getattr(hp, "hesap_kodu", None) or getattr(hp, "kod", None)
                        # Yalnız alt hesap kabul (üst 653 reddedilir)
                        try:
                            return MuhasebeEntegrasyonService._hesap_kodla(
                                kod, "POS komisyon hesabı", session=session
                            )
                        except Exception:
                            pass
            hz = PosKomisyonGiderService._hizmet_hesabi(session, hizmet_id)
            if hz:
                return hz
            try:
                return MuhasebeEntegrasyonService._hesap("pos_komisyon_gideri", session=session)
            except Exception:
                return PosKomisyonGiderService._firma_esleme(session)
        except Exception:
            return PosKomisyonGiderService._firma_esleme(session)

    @staticmethod
    def damgala(session, fis: GiderFisi, pv: PosValorKaydi | None = None) -> GiderFisi:
        pv_obj = pv
        if pv_obj is None and getattr(fis, "kaynak_pos_valor_id", None):
            pv_obj = session.get(PosValorKaydi, int(fis.kaynak_pos_valor_id))
        hid = int(fis.hizmet_id) if fis.hizmet_id else None
        hesap = (
            PosKomisyonGiderService._kart_komisyon_hesabi(session, pv_obj, hizmet_id=hid)
            if pv_obj is not None
            else (
                PosKomisyonGiderService._hizmet_hesabi(session, hid)
                or PosKomisyonGiderService._firma_esleme(session)
            )
        )
        # POS tahsilat muhasebe fişi varsa gider ayrı fiş üretmez; durum AKTARILDI
        muh_var = False
        if pv_obj is not None:
            try:
                from database.muhasebe_entegrasyon import (
                    KAYNAK_POS_TAHSILAT,
                    MuhasebeEntegrasyonService,
                )

                muh_var = bool(
                    MuhasebeEntegrasyonService.mevcut_fis_id(
                        KAYNAK_POS_TAHSILAT, int(pv_obj.id), session=session
                    )
                )
            except Exception:
                muh_var = False
        if hesap:
            fis.muhasebe_hesap_kodu = hesap.get("kod")
            fis.muhasebe_hesap_id = hesap.get("id")
            if muh_var:
                fis.muhasebe_durum = DURUM_AKTARILDI
            elif (getattr(fis, "muhasebe_durum", None) or "") != DURUM_AKTARILDI:
                fis.muhasebe_durum = DURUM_HAZIR
        else:
            fis.muhasebe_hesap_kodu = None
            fis.muhasebe_hesap_id = None
            if muh_var:
                fis.muhasebe_durum = DURUM_AKTARILDI
            elif (getattr(fis, "muhasebe_durum", None) or "") != DURUM_AKTARILDI:
                fis.muhasebe_durum = DURUM_BEKLIYOR
        return fis

    @staticmethod
    def _acik_fis(session, pv_id: int, gider_turu: str) -> GiderFisi | None:
        return session.scalar(
            select(GiderFisi)
            .where(GiderFisi.kaynak_pos_valor_id == int(pv_id))
            .where(GiderFisi.gider_turu == gider_turu)
            .where(GiderFisi.durum != "IPTAL")
            .order_by(GiderFisi.id.desc())
        )

    @staticmethod
    def _fis_yaz_veya_guncelle(
        session,
        pv: PosValorKaydi,
        *,
        gider_turu: str,
        tutar: Decimal,
        ek: str,
        aciklama: str,
        kesin: bool = False,
    ) -> GiderFisi | None:
        tutar = _q(tutar)
        mevcut = PosKomisyonGiderService._acik_fis(session, int(pv.id), gider_turu)
        if tutar <= SIFIR:
            if mevcut is not None and (mevcut.durum or "") != "IPTAL":
                mevcut.durum = "IPTAL"
                mevcut.aciklama = ((mevcut.aciklama or "") + " | tutar sıfır — iptal")[:500]
            return mevcut
        hizmet = PosKomisyonGiderService.hizmet_karti_coz(session, gider_turu)
        hizmet_id = int(hizmet.id) if hizmet is not None else None
        if mevcut is not None:
            mevcut.tutar = tutar
            mevcut.tarih = pv.tahsilat_tarihi
            mevcut.finans_hesap_id = int(pv.pos_hesap_id)
            mevcut.bagli_belge_no = (pv.belge_no or "")[:50]
            mevcut.aciklama = aciklama[:500]
            if hizmet_id and not getattr(mevcut, "hizmet_id", None):
                mevcut.hizmet_id = hizmet_id
            elif hizmet_id:
                mevcut.hizmet_id = hizmet_id
            if hasattr(mevcut, "pos_gider_kesin"):
                mevcut.pos_gider_kesin = 1 if kesin else 0
            if (mevcut.durum or "").upper() == "IPTAL":
                mevcut.durum = "AÇIK"
            PosKomisyonGiderService.damgala(session, mevcut, pv)
            return mevcut
        fis = GiderFisi(
            belge_no=PosKomisyonGiderService._belge_no(session, pv, ek),
            tarih=pv.tahsilat_tarihi,
            gider_turu=gider_turu,
            tutar=tutar,
            finans_hesap_id=int(pv.pos_hesap_id),
            hizmet_id=hizmet_id,
            bagli_belge_no=(pv.belge_no or "")[:50],
            aciklama=aciklama[:500],
            durum="AÇIK",
        )
        if hasattr(fis, "kaynak_pos_valor_id"):
            fis.kaynak_pos_valor_id = int(pv.id)
        if hasattr(fis, "pos_gider_kesin"):
            fis.pos_gider_kesin = 1 if kesin else 0
        session.add(fis)
        session.flush()
        PosKomisyonGiderService.damgala(session, fis, pv)
        return fis

    @staticmethod
    def senkronize(
        session,
        pv: PosValorKaydi,
        *,
        kesin: bool | None = None,
    ) -> dict[str, Any]:
        """Tek POS valör kaydı için komisyon + diğer kesinti gider fişlerini senkronize eder.

        İkinci finans hareketi yazmaz. Tekrar çağrıda mevcut fişi günceller.
        """
        if pv is None or not getattr(pv, "id", None):
            return {"ok": False, "neden": "kayit_yok"}
        durum = (pv.durum or "").strip().upper()
        if durum in ("IPTAL", "İPTAL"):
            return PosKomisyonGiderService.iptal(session, int(pv.id), neden="POS iptal")

        kesin_mi = bool(kesin) if kesin is not None else bool(
            (getattr(pv, "aktarim_belge_no", None) or "").strip()
            or Decimal(str(getattr(pv, "gercek_yatis_tutari", 0) or 0)) > Decimal("0.005")
        )
        kom = _q(pv.komisyon_tutari)
        kes = _q(getattr(pv, "diger_kesinti", 0) or 0)
        oran = _q(pv.komisyon_orani)
        kom_fis = PosKomisyonGiderService._fis_yaz_veya_guncelle(
            session,
            pv,
            gider_turu=GIDER_TURU_KOMISYON,
            tutar=kom,
            ek="PK",
            aciklama=(
                f"POS komisyon %{oran:g} | {pv.belge_no} | "
                f"{'kesin' if kesin_mi else 'tahmini'}"
            ),
            kesin=kesin_mi,
        )
        kes_fis = PosKomisyonGiderService._fis_yaz_veya_guncelle(
            session,
            pv,
            gider_turu=GIDER_TURU_KESINTI,
            tutar=kes,
            ek="PKS",
            aciklama=f"POS diğer kesinti | {pv.belge_no}",
            kesin=kesin_mi,
        )
        return {
            "ok": True,
            "pos_valor_id": int(pv.id),
            "komisyon": kom,
            "kesinti": kes,
            "kesin": kesin_mi,
            "komisyon_fis_id": int(kom_fis.id) if kom_fis is not None else None,
            "kesinti_fis_id": int(kes_fis.id) if kes_fis is not None else None,
            "muhasebe_durum": getattr(kom_fis, "muhasebe_durum", None) if kom_fis else None,
        }

    @staticmethod
    def iptal(session, pv_id: int, *, neden: str = "") -> dict[str, Any]:
        fisler = list(
            session.scalars(
                select(GiderFisi).where(GiderFisi.kaynak_pos_valor_id == int(pv_id))
            ).all()
        )
        n = 0
        for f in fisler:
            if (f.durum or "").upper() == "IPTAL":
                continue
            f.durum = "IPTAL"
            ek = f" | iptal: {(neden or 'POS').strip()}"[:80]
            f.aciklama = ((f.aciklama or "") + ek)[:500]
            n += 1
        return {"ok": True, "iptal_adet": n, "pos_valor_id": int(pv_id)}

    @staticmethod
    def senkronize_id(pv_id: int, *, kesin: bool | None = None) -> dict[str, Any]:
        PosKomisyonGiderService.schema_hazirla()
        with get_session() as session:
            pv = session.get(PosValorKaydi, int(pv_id))
            if pv is None:
                return {"ok": False, "neden": "kayit_yok"}
            sonuc = PosKomisyonGiderService.senkronize(session, pv, kesin=kesin)
            session.commit()
            return sonuc

    @staticmethod
    def kart_baglantisi_duzelt(*, dry_run: bool = True, limit: int = 8000) -> dict[str, Any]:
        """Yanlış/eksik hizmet kartı bağlantılarını kanonik karta taşır (ikinci gider yok).

        SYS-POS-KOM gibi geçici kartları FMZ-00002'ye bağlar; tutar değiştirmez.
        """
        PosKomisyonGiderService.schema_hazirla()
        from database.models.hizmet import HizmetKarti

        degisen: list[dict] = []
        with get_session() as session:
            hedef_kom = PosKomisyonGiderService.hizmet_karti_coz(session, GIDER_TURU_KOMISYON)
            hedef_kes = PosKomisyonGiderService.hizmet_karti_coz(session, GIDER_TURU_KESINTI)
            fisler = list(
                session.scalars(
                    select(GiderFisi)
                    .where(GiderFisi.gider_turu.in_(tuple(POS_GIDER_TURLERI)))
                    .order_by(GiderFisi.id.desc())
                    .limit(int(limit))
                ).all()
            )
            for f in fisler:
                hedef = (
                    hedef_kom
                    if (f.gider_turu or "").upper() == GIDER_TURU_KOMISYON
                    else hedef_kes
                )
                if hedef is None:
                    continue
                eski = int(f.hizmet_id) if f.hizmet_id else None
                if eski == int(hedef.id):
                    continue
                degisen.append(
                    {
                        "fis_id": int(f.id),
                        "belge_no": f.belge_no,
                        "gider_turu": f.gider_turu,
                        "eski_hizmet_id": eski,
                        "yeni_hizmet_id": int(hedef.id),
                        "yeni_hizmet_kodu": hedef.hizmet_kodu,
                    }
                )
                if not dry_run:
                    f.hizmet_id = int(hedef.id)
                    PosKomisyonGiderService.damgala(session, f)
            # Geçici SYS kartını pasife al (başka açık fiş yoksa)
            if not dry_run:
                for kod in ("SYS-POS-KOM", "SYS-POS-KES"):
                    sys_kart = session.scalar(
                        select(HizmetKarti).where(HizmetKarti.hizmet_kodu == kod)
                    )
                    if sys_kart is None:
                        continue
                    kalan = session.scalar(
                        select(GiderFisi.id)
                        .where(GiderFisi.hizmet_id == int(sys_kart.id))
                        .where(GiderFisi.durum != "IPTAL")
                        .limit(1)
                    )
                    if kalan is None and not bool(getattr(sys_kart, "kullanici_duzenledi", False)):
                        sys_kart.aktif = False
                session.commit()
        return {
            "dry_run": dry_run,
            "degisen_adet": len(degisen),
            "degisen": degisen,
        }

    @staticmethod
    def kontrol_raporu(*, limit: int = 5000) -> dict[str, Any]:
        """Eksik / mükerrer / yanlış kart POS komisyon giderlerini listeler; değiştirmez."""
        PosKomisyonGiderService.schema_hazirla()
        eksik: list[dict] = []
        mukerrer: list[dict] = []
        tutarsiz: list[dict] = []
        yanlis_kart: list[dict] = []
        with get_session() as session:
            hedef_kom = PosKomisyonGiderService.hizmet_karti_coz(session, GIDER_TURU_KOMISYON)
            hedef_kes = PosKomisyonGiderService.hizmet_karti_coz(session, GIDER_TURU_KESINTI)
            hedef_ids = {
                GIDER_TURU_KOMISYON: int(hedef_kom.id) if hedef_kom else None,
                GIDER_TURU_KESINTI: int(hedef_kes.id) if hedef_kes else None,
            }
            kayitlar = list(
                session.scalars(
                    select(PosValorKaydi)
                    .where(~PosValorKaydi.durum.in_(("IPTAL", "İPTAL")))
                    .order_by(PosValorKaydi.id.desc())
                    .limit(int(limit))
                ).all()
            )
            for pv in kayitlar:
                kom = _q(pv.komisyon_tutari)
                kes = _q(getattr(pv, "diger_kesinti", 0) or 0)
                for tur, beklenen in (
                    (GIDER_TURU_KOMISYON, kom),
                    (GIDER_TURU_KESINTI, kes),
                ):
                    if beklenen <= SIFIR:
                        continue
                    fisler = list(
                        session.scalars(
                            select(GiderFisi)
                            .where(GiderFisi.kaynak_pos_valor_id == int(pv.id))
                            .where(GiderFisi.gider_turu == tur)
                            .where(GiderFisi.durum != "IPTAL")
                        ).all()
                    )
                    if not fisler:
                        # Eski kayıtlar: bagli_belge_no ile de ara
                        eski = list(
                            session.scalars(
                                select(GiderFisi)
                                .where(GiderFisi.bagli_belge_no == (pv.belge_no or ""))
                                .where(GiderFisi.gider_turu == tur)
                                .where(GiderFisi.durum != "IPTAL")
                            ).all()
                        )
                        if not eski:
                            eksik.append(
                                {
                                    "pos_valor_id": int(pv.id),
                                    "belge_no": pv.belge_no,
                                    "tarih": str(pv.tahsilat_tarihi),
                                    "gider_turu": tur,
                                    "beklenen": str(beklenen),
                                }
                            )
                            continue
                        fisler = eski
                    if len(fisler) > 1:
                        mukerrer.append(
                            {
                                "pos_valor_id": int(pv.id),
                                "belge_no": pv.belge_no,
                                "gider_turu": tur,
                                "fis_idler": [int(f.id) for f in fisler],
                                "tutarlar": [str(_q(f.tutar)) for f in fisler],
                            }
                        )
                    else:
                        f = fisler[0]
                        if _q(f.tutar) != beklenen:
                            tutarsiz.append(
                                {
                                    "pos_valor_id": int(pv.id),
                                    "belge_no": pv.belge_no,
                                    "gider_turu": tur,
                                    "fis_id": int(f.id),
                                    "fis_tutar": str(_q(f.tutar)),
                                    "beklenen": str(beklenen),
                                }
                            )
                        hedef_hid = hedef_ids.get(tur)
                        if hedef_hid and int(f.hizmet_id or 0) != int(hedef_hid):
                            yanlis_kart.append(
                                {
                                    "pos_valor_id": int(pv.id),
                                    "belge_no": pv.belge_no,
                                    "gider_turu": tur,
                                    "fis_id": int(f.id),
                                    "eski_hizmet_id": int(f.hizmet_id) if f.hizmet_id else None,
                                    "hedef_hizmet_id": int(hedef_hid),
                                }
                            )
        return {
            "zaman": datetime.now().isoformat(timespec="seconds"),
            "eksik_adet": len(eksik),
            "mukerrer_adet": len(mukerrer),
            "tutarsiz_adet": len(tutarsiz),
            "yanlis_kart_adet": len(yanlis_kart),
            "eksik": eksik,
            "mukerrer": mukerrer,
            "tutarsiz": tutarsiz,
            "yanlis_kart": yanlis_kart,
        }

    # Muhasebe altyapısı — üst hesaplar firmada mevcut; yaprak kodlar TDHP  aaa.bb.cccc
    # 653 = Komisyon Giderleri (firma planında var) → POS kart komisyonu
    # 108 = Diğer Hazır Değerler → POS valör alacağı (karşı hesap akışı)
    # 120 = Alıcılar → POS tahsilat cari karşı hesabı (eşleme yoksa fiş oluşmaz)
    MUHASEBE_ALT_HESAPLAR = (
        {
            "anahtar": "pos_komisyon_gideri",
            "ust_kod": "653",
            "kod": "653.01.0001",
            "ad": "Banka Kredi Kartı Komisyon Giderleri",
            "tur": "Gider",
            "fmz_bagla": True,
        },
        {
            "anahtar": "pos_valor_alacagi",
            "ust_kod": "108",
            "kod": "108.01.0001",
            "ad": "POS Valör Alacağı",
            "tur": "Aktif",
            "fmz_bagla": False,
        },
        {
            "anahtar": "musteriler",
            "ust_kod": "120",
            "kod": "120.01.0001",
            "ad": "Alıcılar",
            "tur": "Aktif",
            "fmz_bagla": False,
        },
    )

    @staticmethod
    def muhasebe_altyapi_hazirla(*, dry_run: bool = True) -> dict[str, Any]:
        """POS komisyon muhasebesi için yaprak hesap + eşleme (idempotent).

        653 üst hesabını fiş hesabı saymaz; yalnızca ``653.01.0001`` biçiminde yaprak açar/bağlar.
        Mevcut dolu eşlemeyi değiştirmez. Gider fişi / tutar oluşturmaz.
        """
        from database.models.genel_muhasebe import HesapPlani, MuhasebeHesapEsleme
        from database.models.hizmet import HizmetKarti
        from database.muhasebe_entegrasyon import HesapEslemeService, hesap_uygunluk_sorunu
        from database.muhasebe_service import HesapPlanService, MuhasebeService
        from database.tdhp_hesap_plani import fis_icin_alt_hesap_mi

        PosKomisyonGiderService.schema_hazirla()
        MuhasebeService.esleme_sablonlarini_doldur()
        adimlar: list[dict] = []
        with get_session() as session:
            firma_id = MuhasebeService.yerel_firma_id(session)
            for meta in PosKomisyonGiderService.MUHASEBE_ALT_HESAPLAR:
                kod = meta["kod"]
                ust = session.scalar(
                    select(HesapPlani).where(
                        HesapPlani.firma_id == firma_id,
                        HesapPlani.hesap_kodu == meta["ust_kod"],
                    )
                )
                if ust is None:
                    adimlar.append(
                        {
                            "anahtar": meta["anahtar"],
                            "durum": "UST_HESAP_YOK",
                            "ust_kod": meta["ust_kod"],
                            "not": "Üst hesap firmada yok; rastgele kod üretilmedi.",
                        }
                    )
                    continue
                if not fis_icin_alt_hesap_mi(kod):
                    adimlar.append(
                        {
                            "anahtar": meta["anahtar"],
                            "durum": "GECERSIZ_KOD",
                            "kod": kod,
                        }
                    )
                    continue
                yaprak = session.scalar(
                    select(HesapPlani).where(
                        HesapPlani.firma_id == firma_id,
                        HesapPlani.hesap_kodu == kod,
                    )
                )
                olusturuldu = False
                if yaprak is None:
                    if dry_run:
                        adimlar.append(
                            {
                                "anahtar": meta["anahtar"],
                                "durum": "OLUSTURULACAK",
                                "kod": kod,
                                "ad": meta["ad"],
                                "ust_kod": meta["ust_kod"],
                            }
                        )
                        continue
                    hid = HesapPlanService.ekle(
                        {
                            "hesap_kodu": kod,
                            "hesap_adi": meta["ad"],
                            "hesap_turu": meta["tur"],
                            "ust_hesap_id": int(ust.id),
                            "aktif": True,
                        }
                    )
                    yaprak = session.get(HesapPlani, int(hid))
                    olusturuldu = True
                sorun = hesap_uygunluk_sorunu(session, yaprak, firma_id)
                if sorun:
                    adimlar.append(
                        {
                            "anahtar": meta["anahtar"],
                            "durum": "UYGUN_DEGIL",
                            "kod": kod,
                            "sorun": sorun,
                        }
                    )
                    continue
                e = session.scalar(
                    select(MuhasebeHesapEsleme).where(
                        MuhasebeHesapEsleme.firma_id == firma_id,
                        MuhasebeHesapEsleme.anahtar == meta["anahtar"],
                    )
                )
                esleme_once = int(e.hesap_id) if e and e.hesap_id else None
                esleme_degisti = False
                if e is not None and e.hesap_id is None and not dry_run:
                    HesapEslemeService.kaydet(meta["anahtar"], int(yaprak.id))
                    esleme_degisti = True
                elif e is not None and e.hesap_id is None and dry_run:
                    esleme_degisti = True  # bağlanacak
                elif e is not None and e.hesap_id is not None:
                    esleme_degisti = False  # korundu
                fmz_guncelle = False
                if meta.get("fmz_bagla"):
                    fmz = session.scalar(
                        select(HizmetKarti).where(HizmetKarti.hizmet_kodu == "FMZ-00002")
                    )
                    if fmz is not None and not (fmz.muhasebe_gider_kodu or "").strip():
                        fmz_guncelle = True
                        if not dry_run:
                            fmz.muhasebe_gider_kodu = kod
                adimlar.append(
                    {
                        "anahtar": meta["anahtar"],
                        "durum": "HAZIR" if not dry_run else "PLAN",
                        "kod": kod,
                        "hesap_id": int(yaprak.id),
                        "olusturuldu": olusturuldu,
                        "esleme_once_hesap_id": esleme_once,
                        "esleme_baglanacak_veya_baglandi": esleme_degisti or (
                            esleme_once == int(yaprak.id)
                        ),
                        "esleme_korundu": esleme_once is not None
                        and esleme_once != int(yaprak.id),
                        "fmz_muhasebe_gider_kodu": fmz_guncelle,
                    }
                )
            if not dry_run:
                session.commit()
        return {"dry_run": dry_run, "adimlar": adimlar}

    @staticmethod
    def muhasebe_damga_yenile(*, dry_run: bool = True, limit: int = 8000) -> dict[str, Any]:
        """Mevcut POS gider fişlerinin muhasebe_durum / hesap damgasını yeniler (ikinci gider yok)."""
        PosKomisyonGiderService.schema_hazirla()
        degisen: list[dict] = []
        with get_session() as session:
            fisler = list(
                session.scalars(
                    select(GiderFisi)
                    .where(GiderFisi.gider_turu.in_(tuple(POS_GIDER_TURLERI)))
                    .where(GiderFisi.durum != "IPTAL")
                    .order_by(GiderFisi.id)
                    .limit(int(limit))
                ).all()
            )
            for f in fisler:
                once = {
                    "durum": getattr(f, "muhasebe_durum", None),
                    "kod": getattr(f, "muhasebe_hesap_kodu", None),
                }
                if dry_run:
                    # damgala side-effect'siz kopya simülasyonu: hesap çöz
                    pv = (
                        session.get(PosValorKaydi, int(f.kaynak_pos_valor_id))
                        if f.kaynak_pos_valor_id
                        else None
                    )
                    hesap = (
                        PosKomisyonGiderService._kart_komisyon_hesabi(
                            session, pv, hizmet_id=int(f.hizmet_id) if f.hizmet_id else None
                        )
                        if pv is not None
                        else PosKomisyonGiderService._hizmet_hesabi(
                            session, int(f.hizmet_id) if f.hizmet_id else None
                        )
                    )
                    yeni_kod = (hesap or {}).get("kod")
                    if (once["kod"] or None) != (yeni_kod or None) or (
                        once["durum"] == DURUM_BEKLIYOR and hesap
                    ):
                        degisen.append(
                            {
                                "fis_id": int(f.id),
                                "belge_no": f.belge_no,
                                "eski": once,
                                "yeni_kod": yeni_kod,
                            }
                        )
                    continue
                PosKomisyonGiderService.damgala(session, f)
                yeni = {
                    "durum": getattr(f, "muhasebe_durum", None),
                    "kod": getattr(f, "muhasebe_hesap_kodu", None),
                }
                if once != yeni:
                    degisen.append(
                        {
                            "fis_id": int(f.id),
                            "belge_no": f.belge_no,
                            "eski": once,
                            "yeni": yeni,
                        }
                    )
            if not dry_run:
                session.commit()
        return {"dry_run": dry_run, "degisen_adet": len(degisen), "degisen": degisen[:50]}

    @staticmethod
    def muhasebe_fis_senkron(
        *,
        dry_run: bool = True,
        limit: int = 8000,
        sadece_pos_valor_idler: list[int] | None = None,
    ) -> dict[str, Any]:
        """Kaynak POS valör için ``pos_tahsilat_fisi`` çağırır (komisyon ayrı fiş değil).

        Mevcut fiş varsa atlar (uq_mh_kaynak). Kapalı dönem / eksik ayar kayıtları
        ``atlanan`` listesine düşer; yarım fiş bırakılmaz.
        """
        from database.muhasebe_entegrasyon import (
            KAYNAK_POS_TAHSILAT,
            MuhasebeEntegrasyonService,
        )

        PosKomisyonGiderService.schema_hazirla()
        olusan: list[dict] = []
        atlanan: list[dict] = []
        mevcut: list[dict] = []
        with get_session() as session:
            q = (
                select(GiderFisi.kaynak_pos_valor_id)
                .where(GiderFisi.gider_turu == GIDER_TURU_KOMISYON)
                .where(GiderFisi.durum != "IPTAL")
                .where(GiderFisi.kaynak_pos_valor_id.is_not(None))
                .distinct()
            )
            if sadece_pos_valor_idler:
                q = q.where(GiderFisi.kaynak_pos_valor_id.in_([int(x) for x in sadece_pos_valor_idler]))
            ids = [int(x) for x in session.scalars(q.limit(int(limit))).all()]
            for pvid in ids:
                var = MuhasebeEntegrasyonService.mevcut_fis_id(
                    KAYNAK_POS_TAHSILAT, pvid, session=session
                )
                if var:
                    mevcut.append({"pos_valor_id": pvid, "muhasebe_fis_id": int(var)})
                    continue
                pv = session.get(PosValorKaydi, pvid)
                if pv is None:
                    atlanan.append({"pos_valor_id": pvid, "neden": "pos_yok"})
                    continue
                if dry_run:
                    try:
                        plan = MuhasebeEntegrasyonService._plan_pos_tahsilat(session, pvid)
                        if plan is None:
                            atlanan.append({"pos_valor_id": pvid, "neden": "plan_yok"})
                        else:
                            borc = sum(float(s.get("borc") or 0) for s in plan["satirlar"])
                            alacak = sum(float(s.get("alacak") or 0) for s in plan["satirlar"])
                            olusan.append(
                                {
                                    "pos_valor_id": pvid,
                                    "belge_no": pv.belge_no,
                                    "borc": borc,
                                    "alacak": alacak,
                                    "dengeli": abs(borc - alacak) < 0.005,
                                }
                            )
                    except Exception as hata:
                        atlanan.append(
                            {
                                "pos_valor_id": pvid,
                                "belge_no": pv.belge_no,
                                "neden": str(hata)[:240],
                            }
                        )
                    continue
                try:
                    fid = MuhasebeEntegrasyonService.pos_tahsilat_fisi(pvid, session=session)
                    if fid:
                        olusan.append(
                            {
                                "pos_valor_id": pvid,
                                "belge_no": pv.belge_no,
                                "muhasebe_fis_id": int(fid),
                            }
                        )
                        # Gider damgasını AKTARILDI yap
                        for f in session.scalars(
                            select(GiderFisi)
                            .where(GiderFisi.kaynak_pos_valor_id == pvid)
                            .where(GiderFisi.gider_turu.in_(tuple(POS_GIDER_TURLERI)))
                            .where(GiderFisi.durum != "IPTAL")
                        ).all():
                            PosKomisyonGiderService.damgala(session, f, pv)
                    else:
                        atlanan.append(
                            {"pos_valor_id": pvid, "belge_no": pv.belge_no, "neden": "fis_null"}
                        )
                except Exception as hata:
                    atlanan.append(
                        {
                            "pos_valor_id": pvid,
                            "belge_no": pv.belge_no,
                            "neden": str(hata)[:240],
                        }
                    )
            if not dry_run:
                session.commit()
        return {
            "dry_run": dry_run,
            "hedef_adet": len(ids),
            "mevcut_adet": len(mevcut),
            "olusan_adet": len(olusan),
            "atlanan_adet": len(atlanan),
            "olusan": olusan[:40],
            "atlanan": atlanan[:40],
            "mevcut": mevcut[:20],
        }

    @staticmethod
    def duzelt_incelemeli(
        *,
        pos_valor_idler: list[int] | None = None,
        dry_run: bool = True,
        limit: int = 500,
    ) -> dict[str, Any]:
        """Yalnız verilen (veya kontrol raporundaki eksik) kayıtları senkronize eder.

        Kör toplu düzeltme yapmaz; dry_run=True varsayılandır.
        """
        PosKomisyonGiderService.schema_hazirla()
        rapor = PosKomisyonGiderService.kontrol_raporu(limit=limit)
        hedefler = set(int(x) for x in (pos_valor_idler or []))
        if not hedefler:
            hedefler = {int(e["pos_valor_id"]) for e in rapor["eksik"]}
            hedefler |= {int(e["pos_valor_id"]) for e in rapor["tutarsiz"]}
        islemler: list[dict] = []
        with get_session() as session:
            for pvid in sorted(hedefler):
                pv = session.get(PosValorKaydi, int(pvid))
                if pv is None:
                    continue
                once = {
                    "pos_valor_id": int(pvid),
                    "belge_no": pv.belge_no,
                    "komisyon": str(_q(pv.komisyon_tutari)),
                }
                if dry_run:
                    islemler.append({**once, "dry_run": True})
                    continue
                sonuc = PosKomisyonGiderService.senkronize(session, pv)
                islemler.append({**once, **sonuc})
            if not dry_run:
                session.commit()
        return {
            "dry_run": dry_run,
            "hedef_adet": len(hedefler),
            "islem_adet": len(islemler),
            "islemler": islemler,
            "kontrol_ozet": {
                "eksik": rapor["eksik_adet"],
                "mukerrer": rapor["mukerrer_adet"],
                "tutarsiz": rapor["tutarsiz_adet"],
            },
        }
