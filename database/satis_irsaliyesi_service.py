"""Satış irsaliyesi servisi — stok çıkışı yalnızca sevk_et ile.

Stok politikası:
  - kaydet (TASLAK) → stok çıkışı YOK
  - sevk_et → StokService.irsaliye_cikisi (İRSALİYE ÇIKIŞ), stok_cikis_yapildi=True
  - iptal_et (sevkedilmiş) → irsaliye_cikis_iptal ile geri al
  - Sipariş irsaliyelenen miktar kaydet'te güncellenir (rezervasyon takibi; stok değil).
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.cari_service import CariService
from database.database import get_session
from database.access import yazma_zorunlu
from database.models.cari import Cari
from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
from database.models.satis_siparisi import SatisSiparisi, SatisSiparisiSatiri
from database.satis_siparisi_service import decimal

# Canonical status set (Turkish display with spaces where applicable)
IRSALIYE_DURUMLARI = (
    "TASLAK",
    "HAZIRLANIYOR",
    "SEVKİYATA HAZIR",
    "SEVK EDİLDİ",
    "KISMEN TESLİM EDİLDİ",
    "TESLİM EDİLDİ",
    "KISMİ FATURALANDI",
    "FATURALANDI",
    "İPTAL",
    "İADE",
)

# Legacy rows may still have AÇIK — treat as shipped-like editable display, stock not posted
LEGACY_DURUM_MAP = {
    "AÇIK": "SEVK EDİLDİ",  # display compatibility; stok_cikis_yapildi remains False until sevk
    "KISMİ FATURALANDI": "KISMİ FATURALANDI",
}

DUZENLENEBILIR_DURUMLAR = frozenset({"TASLAK", "HAZIRLANIYOR", "SEVKİYATA HAZIR", "AÇIK"})
SEVK_ONCESI = frozenset({"TASLAK", "HAZIRLANIYOR", "SEVKİYATA HAZIR", "AÇIK"})
SEVK_SONRASI = frozenset(
    {
        "SEVK EDİLDİ",
        "KISMEN TESLİM EDİLDİ",
        "TESLİM EDİLDİ",
        "KISMİ FATURALANDI",
        "FATURALANDI",
    }
)


def stok_cikis_gerekli(irsaliye) -> bool:
    """Fatura onayında stok çıkışı gerekir mi?

    İrsaliye zaten stok çıkışı yaptıysa False (fatura satırları için skip).
    Legacy AÇIK / stok_cikis_yapildi=False → True (eski fatura_cikisi davranışı).
    """
    if irsaliye is None:
        return True
    return not bool(getattr(irsaliye, "stok_cikis_yapildi", False))


def faturalanacak_kalan(satir: SatisIrsaliyesiSatiri) -> Decimal:
    return Decimal(str(satir.miktar or 0)) - Decimal(str(satir.faturalanan_miktar or 0))


def durum_gosterim(durum: str | None) -> str:
    """Legacy AÇIK → SEVK EDİLDİ görünen etiket (stok bayrağı ayrı)."""
    d = (durum or "").strip()
    return LEGACY_DURUM_MAP.get(d, d)


def faturalama_durumu(satirlar) -> str:
    """Faturalanmadı / Kısmen faturalandı / Faturalandı (satır miktarlarından)."""
    toplam = sum((Decimal(str(s.miktar or 0)) for s in satirlar or []), Decimal("0"))
    fatura = sum((Decimal(str(s.faturalanan_miktar or 0)) for s in satirlar or []), Decimal("0"))
    if fatura <= 0:
        return "Faturalanmadı"
    if toplam > 0 and all(faturalanacak_kalan(s) <= 0 for s in satirlar):
        return "Faturalandı"
    return "Kısmen faturalandı"


def fatura_sonrasi_durum(irsaliye) -> str:
    """Fatura bağı kalmayınca irsaliyenin dönmesi gereken durum (stok bayrağına göre)."""
    if getattr(irsaliye, "stok_cikis_yapildi", False):
        return "TESLİM EDİLDİ" if getattr(irsaliye, "fiili_teslim_tarihi", None) else "SEVK EDİLDİ"
    return "TASLAK"


class SatisIrsaliyesiService:
    @staticmethod
    def schema_hazirla() -> None:
        from sqlalchemy import inspect, text

        from database.database import engine

        import database.models.cari  # noqa: F401
        import database.models.satis_irsaliyesi  # noqa: F401
        import database.models.satis_siparisi  # noqa: F401

        if engine is None:
            return
        SatisIrsaliyesi.__table__.create(engine, checkfirst=True)
        SatisIrsaliyesiSatiri.__table__.create(engine, checkfirst=True)

        insp = inspect(engine)
        if insp.has_table("satis_irsaliyeleri"):
            mevcut = {c["name"] for c in insp.get_columns("satis_irsaliyeleri")}
            eklenecekler = {
                "belge_turu": "VARCHAR(40) DEFAULT 'SATIS_IRSALIYESI' NOT NULL",
                "depo": "VARCHAR(100) DEFAULT 'ANA DEPO' NOT NULL",
                "is_priced": "BOOLEAN DEFAULT 1 NOT NULL",
                "para_birimi": "VARCHAR(10) DEFAULT 'TRY'",
                "kur": "NUMERIC(18, 6) DEFAULT 1",
                "kur_tarihi": "DATE",
                "sevk_adresi": "VARCHAR(500)",
                "sevk_il": "VARCHAR(80)",
                "sevk_ilce": "VARCHAR(80)",
                "teslim_kisi": "VARCHAR(120)",
                "teslim_telefon": "VARCHAR(40)",
                "sevkiyat_yontemi": "VARCHAR(80)",
                "nakliyeci": "VARCHAR(120)",
                "arac_plaka": "VARCHAR(40)",
                "sofor_adi": "VARCHAR(120)",
                "sofor_telefon": "VARCHAR(40)",
                "takip_no": "VARCHAR(80)",
                "paket_sayisi": "NUMERIC(18, 4)",
                "net_agirlik": "NUMERIC(18, 4)",
                "brut_agirlik": "NUMERIC(18, 4)",
                "planlanan_teslim": "DATE",
                "fiili_sevk_tarihi": "DATE",
                "fiili_sevk_saati": "TIME",
                "fiili_teslim_tarihi": "DATE",
                "musteri_kodu_snap": "VARCHAR(50)",
                "musteri_unvan_snap": "VARCHAR(200)",
                "vergi_dairesi_snap": "VARCHAR(100)",
                "vergi_no_snap": "VARCHAR(40)",
                "musteri_notu": "TEXT",
                "sevk_notu": "TEXT",
                "depo_notu": "TEXT",
                "ic_not": "TEXT",
                "stok_cikis_yapildi": "BOOLEAN DEFAULT 0 NOT NULL",
                "stock_posted_at": "DATETIME",
                "quote_id": "INTEGER",
                "created_by_user_id": "INTEGER",
                "created_by_username": "VARCHAR(80)",
                "created_by_full_name": "VARCHAR(120)",
                "updated_by_user_id": "INTEGER",
                "updated_by_username": "VARCHAR(80)",
                "updated_by_full_name": "VARCHAR(120)",
                "updated_at": "DATETIME",
                "shipped_by_user_id": "INTEGER",
                "shipped_by_username": "VARCHAR(80)",
                "shipped_by_full_name": "VARCHAR(120)",
                "cancelled_by_user_id": "INTEGER",
                "cancelled_by_full_name": "VARCHAR(120)",
                "cancellation_reason": "VARCHAR(500)",
                "cancelled_at": "DATETIME",
                "approved_by_user_id": "INTEGER",
                "approved_by_full_name": "VARCHAR(120)",
                "approved_at": "DATETIME",
                "delivered_by_user_id": "INTEGER",
                "delivered_by_full_name": "VARCHAR(120)",
                "delivered_at": "DATETIME",
            }
            eksikler = {a: t for a, t in eklenecekler.items() if a not in mevcut}
            if eksikler:
                with engine.begin() as connection:
                    for alan, tip in eksikler.items():
                        connection.execute(
                            text(f'ALTER TABLE "satis_irsaliyeleri" ADD COLUMN "{alan}" {tip}')
                        )

        if insp.has_table("satis_irsaliyesi_satirlari"):
            mevcut = {c["name"] for c in insp.get_columns("satis_irsaliyesi_satirlari")}
            eklenecekler = {
                "depo": "VARCHAR(100)",
                "lot_no": "VARCHAR(80)",
                "siparis_miktar": "NUMERIC(18, 4)",
                "onceki_sevk": "NUMERIC(18, 4)",
            }
            eksikler = {a: t for a, t in eklenecekler.items() if a not in mevcut}
            if eksikler:
                with engine.begin() as connection:
                    for alan, tip in eksikler.items():
                        connection.execute(
                            text(
                                f'ALTER TABLE "satis_irsaliyesi_satirlari" ADD COLUMN "{alan}" {tip}'
                            )
                        )
        # Sipariş satırı manuel ürün kolonları — irsaliye açılışında selectinload için gerekli
        from database.satis_siparisi_service import SatisSiparisiService

        SatisSiparisiService.schema_hazirla()

    @staticmethod
    def _siparis_durumunu_guncelle(session, siparis_id: int | None) -> None:
        if not siparis_id:
            return
        from database.satis_siparisi_service import SatisSiparisiService

        SatisSiparisiService.durumu_guncelle(session, siparis_id)

    @staticmethod
    def _satir_siparis_idleri(session, satirlar) -> set[int]:
        idler: set[int] = set()
        for satir in satirlar or []:
            ssid = getattr(satir, "siparis_satiri_id", None)
            if not ssid:
                continue
            siparis_satiri = session.get(SatisSiparisiSatiri, int(ssid))
            if siparis_satiri is not None and siparis_satiri.siparis_id:
                idler.add(int(siparis_satiri.siparis_id))
        return idler

    @staticmethod
    def _siparis_sevkini_geri_al(session, satirlar) -> None:
        for satir in satirlar or []:
            if not satir.siparis_satiri_id:
                continue
            siparis_satiri = session.get(SatisSiparisiSatiri, satir.siparis_satiri_id)
            if siparis_satiri:
                siparis_satiri.irsaliyelenen_miktar = max(
                    Decimal("0"), Decimal(str(siparis_satiri.irsaliyelenen_miktar or 0)) - satir.miktar
                )

    @staticmethod
    def _temel_miktar(session, stok_kodu: str, miktar, birim: str | None) -> Decimal:
        """Evrak miktarını stok kartının temel birimine çevirir (depo lotları temel birimde tutulur)."""
        from database.models.stok import StokKarti
        from database.stok_service import StokService

        stok = session.scalar(
            select(StokKarti)
            .options(selectinload(StokKarti.birimler))
            .where(StokKarti.stok_kodu == stok_kodu)
        )
        if stok is None:
            return decimal(miktar, "Miktar", Decimal("0"))
        ana = (getattr(stok, "birim", None) or "Adet").strip() or "Adet"
        carpan = StokService.birim_carpani_kesin(stok, (birim or ana).strip() or ana)
        return (decimal(miktar, "Miktar", Decimal("0")) * carpan).quantize(Decimal("0.000001"))

    @staticmethod
    def _bagli_fatura_satirlari(session, irsaliye, *, iptal_dahil: bool = False):
        from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri

        idler = [int(s.id) for s in irsaliye.satirlar if getattr(s, "id", None) is not None]
        if not idler:
            return []
        sorgu = (
            select(SatisFaturasiSatiri, SatisFaturasi)
            .join(SatisFaturasi, SatisFaturasiSatiri.fatura_id == SatisFaturasi.id)
            .where(SatisFaturasiSatiri.irsaliye_satiri_id.in_(idler))
        )
        if not iptal_dahil:
            sorgu = sorgu.where(SatisFaturasi.durum != "İPTAL")
        return list(session.execute(sorgu).all())

    @staticmethod
    def _bagli_fatura_nolari(session, irsaliye, *, iptal_dahil: bool = False) -> list[str]:
        nolar: list[str] = []
        for _satir, fatura in SatisIrsaliyesiService._bagli_fatura_satirlari(
            session, irsaliye, iptal_dahil=iptal_dahil
        ):
            if fatura.fatura_no not in nolar:
                nolar.append(fatura.fatura_no)
        return nolar

    @staticmethod
    def _fatura_bagi_engeli(session, irsaliye, islem: str) -> None:
        nolar = SatisIrsaliyesiService._bagli_fatura_nolari(session, irsaliye)
        if nolar or any(Decimal(str(s.faturalanan_miktar or 0)) > 0 for s in irsaliye.satirlar):
            bagli = ", ".join(nolar) if nolar else "kayıtlı fatura"
            raise ValueError(
                f"Faturaya bağlanmış irsaliye {islem}.\n"
                f"Bağlı fatura: {bagli}\n"
                "Önce bağlı faturayı iptal edin veya irsaliye satırlarını faturadan çıkarın."
            )

    @staticmethod
    def bagli_faturalar(irsaliye_id: int) -> list[dict[str, Any]]:
        """İrsaliye satırlarına bağlı (iptal edilmemiş) satış faturaları."""
        with get_session() as session:
            irsaliye = session.scalar(
                select(SatisIrsaliyesi)
                .options(selectinload(SatisIrsaliyesi.satirlar))
                .where(SatisIrsaliyesi.id == int(irsaliye_id))
            )
            if irsaliye is None:
                return []
            sonuc: dict[int, dict[str, Any]] = {}
            for satir, fatura in SatisIrsaliyesiService._bagli_fatura_satirlari(session, irsaliye):
                kayit = sonuc.setdefault(
                    int(fatura.id),
                    {
                        "fatura_id": int(fatura.id),
                        "fatura_no": fatura.fatura_no,
                        "fatura_tarihi": fatura.fatura_tarihi,
                        "durum": fatura.durum,
                        "onaylandi": bool(getattr(fatura, "onaylandi", False)),
                        "miktar": Decimal("0"),
                    },
                )
                kayit["miktar"] += Decimal(str(satir.miktar or 0))
            return list(sonuc.values())

    @staticmethod
    def _faturayla_stoktan_dusen(session, irsaliye) -> list[str]:
        """İrsaliye sevk edilmeden onaylanan ve kendi stok çıkışını yapan fatura numaraları."""
        nolar: list[str] = []
        for satir, fatura in SatisIrsaliyesiService._bagli_fatura_satirlari(session, irsaliye):
            if not getattr(fatura, "onaylandi", False):
                continue
            if (satir.lot_cikisi or "") == "İrsaliye stokundan":
                continue
            if fatura.fatura_no not in nolar:
                nolar.append(fatura.fatura_no)
        return nolar

    @staticmethod
    def _musteri_snap(session, irsaliye: SatisIrsaliyesi, cari_id: int) -> None:
        cari = session.get(Cari, cari_id)
        if not cari:
            return
        irsaliye.musteri_kodu_snap = cari.cari_kodu
        irsaliye.musteri_unvan_snap = cari.unvan
        irsaliye.vergi_dairesi_snap = getattr(cari, "vergi_dairesi", None)
        irsaliye.vergi_no_snap = getattr(cari, "vergi_numarasi", None) or getattr(
            cari, "tc_kimlik", None
        )

    @staticmethod
    def _header_alanlari(irsaliye: SatisIrsaliyesi, veriler: dict[str, Any]) -> None:
        for alan in (
            "depo",
            "sevk_adresi",
            "sevk_il",
            "sevk_ilce",
            "teslim_kisi",
            "teslim_telefon",
            "sevkiyat_yontemi",
            "nakliyeci",
            "arac_plaka",
            "sofor_adi",
            "sofor_telefon",
            "takip_no",
            "musteri_notu",
            "sevk_notu",
            "depo_notu",
            "ic_not",
            "para_birimi",
            "belge_turu",
        ):
            if alan not in veriler:
                continue
            if alan in ("depo", "para_birimi", "belge_turu"):
                setattr(irsaliye, alan, veriler.get(alan) or getattr(irsaliye, alan, None))
            else:
                setattr(irsaliye, alan, (str(veriler.get(alan) or "").strip()) or None)
        if "is_priced" in veriler:
            irsaliye.is_priced = bool(veriler["is_priced"])
        if "kur" in veriler and veriler["kur"] is not None:
            irsaliye.kur = decimal(veriler["kur"], "Kur", Decimal("0"))
        if "kur_tarihi" in veriler:
            irsaliye.kur_tarihi = veriler.get("kur_tarihi")
        if "planlanan_teslim" in veriler:
            irsaliye.planlanan_teslim = veriler.get("planlanan_teslim")
        if "paket_sayisi" in veriler and veriler["paket_sayisi"] not in (None, ""):
            irsaliye.paket_sayisi = decimal(veriler["paket_sayisi"], "Paket sayısı", Decimal("0"))
        if "net_agirlik" in veriler and veriler["net_agirlik"] not in (None, ""):
            irsaliye.net_agirlik = decimal(veriler["net_agirlik"], "Net ağırlık", Decimal("0"))
        if "brut_agirlik" in veriler and veriler["brut_agirlik"] not in (None, ""):
            irsaliye.brut_agirlik = decimal(veriler["brut_agirlik"], "Brüt ağırlık", Decimal("0"))
        if "quote_id" in veriler:
            irsaliye.quote_id = veriler.get("quote_id")
        if not getattr(irsaliye, "depo", None):
            irsaliye.depo = "ANA DEPO"
        if not getattr(irsaliye, "belge_turu", None):
            irsaliye.belge_turu = "SATIS_IRSALIYESI"

    @staticmethod
    def iptal_et(irsaliye_id: int, sebep: str | None = None) -> None:
        yazma_zorunlu("satis_duzenleme", "iptal")
        from database.stok_service import StokService
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            require_user_session,
            stamp_cancel,
        )

        reason = (sebep or "").strip()
        if not reason:
            raise ValueError("İptal nedeni zorunludur.")
        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc

        with get_session() as session:
            irsaliye = session.scalar(
                select(SatisIrsaliyesi)
                .options(selectinload(SatisIrsaliyesi.satirlar))
                .where(SatisIrsaliyesi.id == irsaliye_id)
            )
            if irsaliye is None:
                raise ValueError("İrsaliye bulunamadı.")
            if irsaliye.durum == "İPTAL":
                return
            SatisIrsaliyesiService._fatura_bagi_engeli(session, irsaliye, "iptal edilemez")
            siparis_idleri = SatisIrsaliyesiService._satir_siparis_idleri(session, irsaliye.satirlar)
            SatisIrsaliyesiService._siparis_sevkini_geri_al(session, irsaliye.satirlar)
            if getattr(irsaliye, "stok_cikis_yapildi", False):
                StokService.irsaliye_cikis_iptal(session, irsaliye.irsaliye_no)
                irsaliye.stok_cikis_yapildi = False
                irsaliye.stock_posted_at = None
            irsaliye.durum = "İPTAL"
            stamp_cancel(irsaliye, reason)
            session.flush()
            for siparis_id in siparis_idleri | {irsaliye.siparis_id or 0}:
                SatisIrsaliyesiService._siparis_durumunu_guncelle(session, siparis_id or None)
            iid = int(irsaliye.id)
            ino = irsaliye.irsaliye_no
        from database.deleted_record_service import ENTITY_SATIS_IRSALIYE, safe_log_cancel

        safe_log_cancel(ENTITY_SATIS_IRSALIYE, iid, note=f"Satış irsaliyesi iptal: {reason}")
        audit_document(
            "IRSALIYE_IPTAL",
            modul="satis_irsaliyesi",
            kayit_id=str(iid),
            belge_no=ino,
            aciklama=reason,
        )

    @staticmethod
    def sevk_geri_al(irsaliye_id: int) -> SatisIrsaliyesi:
        """İRSALİYE ÇIKIŞ hareketini ters kayıtla geri alır; belge TASLAK'a döner."""
        yazma_zorunlu("satis_duzenleme")
        SatisIrsaliyesiService.schema_hazirla()
        from database.stok_service import StokService
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            require_user_session,
            stamp_update,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc

        with get_session() as session:
            irsaliye = session.scalar(
                select(SatisIrsaliyesi)
                .options(selectinload(SatisIrsaliyesi.satirlar))
                .where(SatisIrsaliyesi.id == irsaliye_id)
            )
            if irsaliye is None:
                raise ValueError("İrsaliye bulunamadı.")
            if irsaliye.durum == "İPTAL":
                raise ValueError("İptal edilmiş irsaliyenin sevki geri alınamaz.")
            if not getattr(irsaliye, "stok_cikis_yapildi", False):
                raise ValueError("Bu irsaliye için yapılmış bir stok çıkışı yok.")
            SatisIrsaliyesiService._fatura_bagi_engeli(session, irsaliye, "sevki geri alınamaz")
            StokService.irsaliye_cikis_iptal(session, irsaliye.irsaliye_no)
            irsaliye.stok_cikis_yapildi = False
            irsaliye.stock_posted_at = None
            irsaliye.fiili_sevk_tarihi = None
            irsaliye.fiili_sevk_saati = None
            irsaliye.fiili_teslim_tarihi = None
            irsaliye.durum = "TASLAK"
            stamp_update(irsaliye)
            session.flush()
            iid = int(irsaliye.id)
            ino = irsaliye.irsaliye_no
        audit_document(
            "IRSALIYE_SEVK_GERI_AL",
            modul="satis_irsaliyesi",
            kayit_id=str(iid),
            belge_no=ino,
            aciklama="İRSALİYE ÇIKIŞ ters kaydı",
        )
        return SatisIrsaliyesiService.getir(iid)

    @staticmethod
    def sil(irsaliye_id: int, sebep: str | None = None) -> str:
        """Faturaya bağlanmamış irsaliyeyi stok ve sipariş etkilerini geri alarak siler."""
        yazma_zorunlu("satis_duzenleme", "sil")
        SatisIrsaliyesiService.schema_hazirla()
        from database.stok_service import StokService
        from database.user_audit import OturumGerekli, audit_document, require_user_session

        reason = (sebep or "").strip() or "Kullanıcı tarafından silindi"
        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc

        with get_session() as session:
            irsaliye = session.scalar(
                select(SatisIrsaliyesi)
                .options(selectinload(SatisIrsaliyesi.satirlar))
                .where(SatisIrsaliyesi.id == irsaliye_id)
            )
            if irsaliye is None:
                raise ValueError("İrsaliye bulunamadı.")
            fatura_nolari = SatisIrsaliyesiService._bagli_fatura_nolari(
                session, irsaliye, iptal_dahil=True
            )
            if fatura_nolari or any(
                decimal(s.faturalanan_miktar or 0, "Fatura") > 0 for s in irsaliye.satirlar
            ):
                raise ValueError(
                    "Faturaya bağlanmış irsaliye silinemez.\n"
                    f"Bağlı fatura: {', '.join(fatura_nolari) or '-'}\n"
                    "Fatura kaydı (iptal edilmiş olsa bile) bu irsaliye satırlarına bağlıdır; "
                    "silmek yerine irsaliyeyi iptal edin."
                )
            snapshot = {
                "irsaliye_no": irsaliye.irsaliye_no,
                "tarih": str(irsaliye.irsaliye_tarihi),
                "cari_id": irsaliye.cari_id,
                "musteri": getattr(irsaliye, "musteri_unvan_snap", None) or "",
                "durum": irsaliye.durum,
                "depo": getattr(irsaliye, "depo", None) or "",
                "satirlar": [
                    {
                        "urun_kodu": s.urun_kodu,
                        "urun_adi": s.urun_adi,
                        "miktar": str(s.miktar),
                        "birim": s.birim,
                        "siparis_satiri_id": s.siparis_satiri_id,
                    }
                    for s in irsaliye.satirlar
                ],
            }
            siparis_idleri = SatisIrsaliyesiService._satir_siparis_idleri(session, irsaliye.satirlar)
            if irsaliye.durum != "İPTAL":
                SatisIrsaliyesiService._siparis_sevkini_geri_al(session, irsaliye.satirlar)
            if getattr(irsaliye, "stok_cikis_yapildi", False):
                StokService.irsaliye_cikis_iptal(session, irsaliye.irsaliye_no)
            iid = int(irsaliye.id)
            ino = irsaliye.irsaliye_no
            baslik_siparis = irsaliye.siparis_id
            session.delete(irsaliye)
            session.flush()
            for siparis_id in siparis_idleri | {baslik_siparis or 0}:
                SatisIrsaliyesiService._siparis_durumunu_guncelle(session, siparis_id or None)
        from database.deleted_record_service import (
            ENTITY_SATIS_IRSALIYE,
            safe_log_cancel_snapshot,
        )

        safe_log_cancel_snapshot(
            ENTITY_SATIS_IRSALIYE,
            iid,
            note=f"Satış irsaliyesi silindi: {reason}",
            snapshot=snapshot,
            reason=reason,
            record_code=ino,
            record_title=snapshot["musteri"],
            module="satis_irsaliyesi",
        )
        audit_document(
            "IRSALIYE_SIL",
            modul="satis_irsaliyesi",
            kayit_id=str(iid),
            belge_no=ino,
            aciklama=reason,
        )
        return ino

    @staticmethod
    def aktif_musterileri() -> list[Cari]:
        with get_session() as session:
            return list(
                session.scalars(select(Cari).where(Cari.aktif.is_(True)).order_by(Cari.cari_kodu)).all()
            )

    @staticmethod
    def acik_siparisler() -> list[SatisSiparisi]:
        # Manuel ürün kolonları soft ALTER ile eklenir; yüklemeden önce şema hazır olmalı
        from database.satis_siparisi_service import SatisSiparisiService

        SatisSiparisiService.schema_hazirla()
        with get_session() as session:
            return list(
                session.scalars(
                    select(SatisSiparisi)
                    .where(SatisSiparisi.durum != "İPTAL")
                    .options(
                        selectinload(SatisSiparisi.satirlar), selectinload(SatisSiparisi.cari)
                    )
                    .order_by(SatisSiparisi.id.desc())
                ).all()
            )

    @staticmethod
    def siparis_aktarim_adaylari(cari_id: int, irsaliye_id: int | None = None) -> list[dict[str, Any]]:
        """Müşterinin onaylı, sevk kalanı olan siparişleri (bu irsaliyenin kayıtlı payı kalan sayılır)."""
        from database.satis_siparisi_service import SatisSiparisiService

        SatisSiparisiService.schema_hazirla()
        with get_session() as session:
            bu_irsaliye: dict[int, Decimal] = {}
            if irsaliye_id:
                for ssid, miktar in session.execute(
                    select(SatisIrsaliyesiSatiri.siparis_satiri_id, SatisIrsaliyesiSatiri.miktar)
                    .join(SatisIrsaliyesi, SatisIrsaliyesiSatiri.irsaliye_id == SatisIrsaliyesi.id)
                    .where(
                        SatisIrsaliyesi.id == int(irsaliye_id),
                        SatisIrsaliyesi.durum != "İPTAL",
                        SatisIrsaliyesiSatiri.siparis_satiri_id.is_not(None),
                    )
                ).all():
                    bu_irsaliye[int(ssid)] = bu_irsaliye.get(int(ssid), Decimal("0")) + decimal(
                        miktar or 0, "Miktar"
                    )
            siparisler = session.scalars(
                select(SatisSiparisi)
                .where(
                    SatisSiparisi.cari_id == int(cari_id),
                    SatisSiparisi.durum.not_in(("İPTAL", "TASLAK")),
                )
                .options(selectinload(SatisSiparisi.satirlar), selectinload(SatisSiparisi.cari))
                .order_by(SatisSiparisi.siparis_tarihi.desc(), SatisSiparisi.id.desc())
            ).all()
            sonuc: list[dict[str, Any]] = []
            for siparis in siparisler:
                toplam = Decimal("0")
                kalan = Decimal("0")
                urunler: list[str] = []
                for satir in siparis.satirlar:
                    miktar = decimal(satir.miktar or 0, "Miktar")
                    satir_kalan = (
                        miktar
                        - decimal(satir.irsaliyelenen_miktar or 0, "Sevk")
                        + bu_irsaliye.get(int(satir.id), Decimal("0"))
                    )
                    toplam += miktar
                    if satir_kalan > 0:
                        kalan += satir_kalan
                        urunler.append(satir.urun_adi or satir.urun_kodu or "")
                if kalan <= 0:
                    continue
                sonuc.append(
                    {
                        "siparis": siparis,
                        "siparis_id": int(siparis.id),
                        "siparis_no": siparis.siparis_no,
                        "siparis_tarihi": siparis.siparis_tarihi,
                        "termin_tarihi": getattr(siparis, "termin_tarihi", None),
                        "durum": siparis.durum,
                        "urunler": ", ".join(u for u in urunler if u),
                        "siparis_miktar": toplam,
                        "kalan_miktar": kalan,
                    }
                )
            return sonuc

    @staticmethod
    def depolar() -> list[str]:
        from database.stok_service import StokService

        try:
            return [d.ad for d in StokService.depolar()]
        except Exception:
            return ["ANA DEPO"]

    @staticmethod
    def listele(
        baslangic: date | None = None,
        bitis: date | None = None,
        musteri: str | None = None,
        evrak_no: str | None = None,
        durum: str | None = None,
    ) -> list[dict[str, Any]]:
        from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri

        SatisIrsaliyesiService.schema_hazirla()
        with get_session() as session:
            sorgu = select(SatisIrsaliyesi).options(
                selectinload(SatisIrsaliyesi.cari),
                selectinload(SatisIrsaliyesi.siparis),
                selectinload(SatisIrsaliyesi.satirlar),
            )
            if baslangic:
                sorgu = sorgu.where(SatisIrsaliyesi.irsaliye_tarihi >= baslangic)
            if bitis:
                sorgu = sorgu.where(SatisIrsaliyesi.irsaliye_tarihi <= bitis)
            evrak = (evrak_no or "").strip()
            if evrak:
                sorgu = sorgu.where(SatisIrsaliyesi.irsaliye_no.ilike(f"%{evrak}%"))
            irsaliyeler = session.scalars(
                sorgu.order_by(SatisIrsaliyesi.irsaliye_tarihi.desc(), SatisIrsaliyesi.id.desc())
            ).all()
            aranan = (musteri or "").strip().casefold()
            durum_filtre = (durum or "").strip()
            fatura_satirlari = session.execute(
                select(
                    SatisFaturasiSatiri.irsaliye_satiri_id,
                    SatisFaturasi.fatura_no,
                    SatisFaturasi.durum,
                )
                .join(SatisFaturasi, SatisFaturasiSatiri.fatura_id == SatisFaturasi.id)
                .where(SatisFaturasiSatiri.irsaliye_satiri_id.is_not(None))
            ).all()
            satir_faturalari: dict[int, set[str]] = {}
            for satir_id, fatura_no, fatura_durum in fatura_satirlari:
                if (fatura_durum or "") == "İPTAL":
                    continue
                satir_faturalari.setdefault(int(satir_id), set()).add(fatura_no or "")
            sonuc = []
            for irsaliye in irsaliyeler:
                cari = irsaliye.cari
                kod = getattr(cari, "cari_kodu", "") or ""
                ad = getattr(irsaliye, "musteri_unvan_snap", None) or getattr(cari, "unvan", "") or ""
                if aranan and aranan not in f"{kod} {ad}".casefold():
                    continue
                gosterim = durum_gosterim(irsaliye.durum)
                fatura_durumu = faturalama_durumu(irsaliye.satirlar)
                if durum_filtre and durum_filtre not in (gosterim, irsaliye.durum, fatura_durumu):
                    continue
                fatura_nolari = sorted(
                    {no for s in irsaliye.satirlar for no in satir_faturalari.get(int(s.id), set())}
                )
                toplam = SatisIrsaliyesiService.toplam(irsaliye.satirlar)
                faturalanan = sum(
                    (satir.faturalanan_miktar * satir.birim_fiyat for satir in irsaliye.satirlar),
                    Decimal("0"),
                )
                sevk_miktar = sum(
                    (Decimal(str(satir.miktar or 0)) for satir in irsaliye.satirlar),
                    Decimal("0"),
                )
                fatura_miktar = sum(
                    (Decimal(str(satir.faturalanan_miktar or 0)) for satir in irsaliye.satirlar),
                    Decimal("0"),
                )
                sonuc.append(
                    {
                        "irsaliye": irsaliye,
                        "toplam": toplam["genel_toplam"],
                        "faturalanan": faturalanan,
                        "kalan": toplam["genel_toplam"] - faturalanan,
                        "sevk_miktar": sevk_miktar,
                        "fatura_miktar": fatura_miktar,
                        "fatura_kalani_miktar": sevk_miktar - fatura_miktar,
                        "musteri_kodu": kod,
                        "musteri_adi": ad,
                        "depo": getattr(irsaliye, "depo", None) or "ANA DEPO",
                        "durum": gosterim,
                        "faturalama_durumu": fatura_durumu,
                        "fatura_nolari": fatura_nolari,
                    }
                )
            return sonuc

    @staticmethod
    def getir(irsaliye_id: int) -> SatisIrsaliyesi | None:
        SatisIrsaliyesiService.schema_hazirla()
        with get_session() as session:
            return session.scalar(
                select(SatisIrsaliyesi)
                .options(
                    selectinload(SatisIrsaliyesi.satirlar),
                    selectinload(SatisIrsaliyesi.cari),
                    selectinload(SatisIrsaliyesi.siparis),
                )
                .where(SatisIrsaliyesi.id == irsaliye_id)
            )

    @staticmethod
    def siparis_satirlari(siparis_id: int) -> list[SatisSiparisiSatiri]:
        with get_session() as session:
            siparis = session.get(SatisSiparisi, siparis_id)
            if siparis is None:
                raise ValueError("Sipariş bulunamadı.")
            return [satir for satir in siparis.satirlar if satir.miktar - satir.irsaliyelenen_miktar > 0]

    @staticmethod
    def kaydet(
        veriler: dict[str, Any],
        satir_verileri: list[dict[str, Any]],
        irsaliye_id: int | None = None,
    ) -> SatisIrsaliyesi:
        """TASLAK kaydı — stok çıkışı yapmaz.

        Sipariş irsaliyelenen miktar burada güncellenir (açık miktar takibi; stok rezervasyonu değil).
        """
        yazma_zorunlu("satis_duzenleme", "yeni_kayit")
        SatisIrsaliyesiService.schema_hazirla()
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            require_user_session,
            stamp_create,
            stamp_update,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc

        irsaliye_tarihi = veriler.get("irsaliye_tarihi")
        if not isinstance(irsaliye_tarihi, date):
            raise ValueError("İrsaliye tarihi girin (GG.AA.YYYY).")
        if irsaliye_tarihi > date.today():
            raise ValueError("İrsaliye tarihi gelecek bir tarih olamaz.")
        if not veriler.get("cari_id"):
            raise ValueError("Müşteri seçin.")
        if not satir_verileri:
            raise ValueError("En az bir irsaliye satırı ekleyin.")
        for sira, veri in enumerate(satir_verileri, start=1):
            if not (str(veri.get("urun_kodu") or "").strip() and str(veri.get("urun_adi") or "").strip()):
                raise ValueError(f"{sira}. satır: ürün kodu ve adı zorunludur.")
            if decimal(veri.get("miktar") or 0, f"{sira}. satır miktarı") <= 0:
                raise ValueError(f"{sira}. satır: miktar sıfırdan büyük olmalıdır.")
        with get_session() as session:
            if session.get(Cari, int(veriler["cari_id"])) is None:
                raise ValueError("Seçilen müşteri bulunamadı.")
            eski_siparis_idleri: set[int] = set()
            mevcut_satirlar: dict[int, SatisIrsaliyesiSatiri] = {}
            if irsaliye_id:
                irsaliye = session.get(SatisIrsaliyesi, irsaliye_id)
                if irsaliye is None:
                    raise ValueError("İrsaliye bulunamadı.")
                if irsaliye.durum == "İPTAL":
                    raise ValueError("İptal edilmiş irsaliye düzenlenemez.")
                if getattr(irsaliye, "stok_cikis_yapildi", False):
                    raise ValueError(
                        "Sevk edilmiş irsaliye satırları düzenlenemez. "
                        "Önce «Sevki Geri Al» ile stok çıkışını geri alın."
                    )
                SatisIrsaliyesiService._fatura_bagi_engeli(session, irsaliye, "değiştirilemez")
                eski_siparis_idleri = SatisIrsaliyesiService._satir_siparis_idleri(
                    session, irsaliye.satirlar
                )
                SatisIrsaliyesiService._siparis_sevkini_geri_al(session, irsaliye.satirlar)
                mevcut_satirlar = {int(s.id): s for s in irsaliye.satirlar if s.id is not None}
                yeni = False
            else:
                ozel_no = (veriler.get("irsaliye_no") or "").strip()
                if ozel_no and session.scalar(
                    select(SatisIrsaliyesi.id).where(SatisIrsaliyesi.irsaliye_no == ozel_no)
                ):
                    raise ValueError(f"{ozel_no} numaralı irsaliye zaten kayıtlı; başka numara girin.")
                irsaliye = SatisIrsaliyesi(
                    irsaliye_no=ozel_no or SatisIrsaliyesiService.irsaliye_no(),
                    durum="TASLAK",
                    belge_turu="SATIS_IRSALIYESI",
                    depo=veriler.get("depo") or "ANA DEPO",
                    stok_cikis_yapildi=False,
                )
                session.add(irsaliye)
                yeni = True
            irsaliye.irsaliye_tarihi = irsaliye_tarihi
            irsaliye.cari_id = int(veriler["cari_id"])
            from database.sube_service import SubeService

            irsaliye.sube_id = SubeService.transaction_subesi(session, veriler.get("sube_id"))
            irsaliye.siparis_id = veriler.get("siparis_id")
            irsaliye.aciklama = veriler.get("aciklama")
            irsaliye.ayrintili_notlar = veriler.get("ayrintili_notlar")
            SatisIrsaliyesiService._header_alanlari(irsaliye, veriler)
            SatisIrsaliyesiService._musteri_snap(session, irsaliye, irsaliye.cari_id)
            # Taslak / hazırlık durumunda durum korunur veya TASLAK'a çekilir (legacy AÇIK düzenlemede TASLAK)
            if irsaliye.durum in ("AÇIK",) or not irsaliye.durum:
                if not getattr(irsaliye, "stok_cikis_yapildi", False):
                    irsaliye.durum = "TASLAK"
            if irsaliye.durum not in IRSALIYE_DURUMLARI and irsaliye.durum != "AÇIK":
                irsaliye.durum = "TASLAK"

            header_depo = getattr(irsaliye, "depo", None) or "ANA DEPO"
            kullanilan: set[int] = set()
            yeni_siparis_idleri: set[int] = set()
            from database.stok_service import StokService

            StokService.belge_birimlerini_dogrula(session, satir_verileri, "Satış irsaliyesi")
            for sira, veri in enumerate(satir_verileri, start=1):
                miktar = decimal(veri["miktar"], "İrsaliye miktarı", Decimal("0.0001"))
                birim = (veri.get("birim") or "Adet").strip() or "Adet"
                siparis_satiri_id = veri.get("siparis_satiri_id") or None
                siparis_miktar = None
                onceki_sevk = None
                if siparis_satiri_id:
                    siparis_satiri = session.get(SatisSiparisiSatiri, int(siparis_satiri_id))
                    if siparis_satiri is None:
                        raise ValueError(f"{sira}. satır: bağlı sipariş satırı bulunamadı.")
                    siparis = session.get(SatisSiparisi, siparis_satiri.siparis_id)
                    siparis_durum = (getattr(siparis, "durum", "") or "").upper()
                    if siparis_durum == "İPTAL":
                        raise ValueError(
                            f"{siparis.siparis_no} siparişi iptal edilmiş; satırı sevk edilemez."
                        )
                    if siparis_durum == "TASLAK":
                        raise ValueError(
                            f"{siparis.siparis_no} siparişi onaylanmamış (TASLAK); önce siparişi onaylayın."
                        )
                    if int(siparis.cari_id) != int(veriler["cari_id"]):
                        raise ValueError(
                            f"{sira}. satır başka müşterinin siparişine ({siparis.siparis_no}) bağlı."
                        )
                    siparis_birim = (siparis_satiri.birim or "Adet").strip() or "Adet"
                    if birim.casefold() != siparis_birim.casefold():
                        raise ValueError(
                            f"{sira}. satır ({veri['urun_kodu']}): siparişten aktarılan satırın birimi "
                            f"sipariş birimiyle aynı olmalıdır ({siparis_birim})."
                        )
                    acik = siparis_satiri.miktar - siparis_satiri.irsaliyelenen_miktar
                    if miktar > acik:
                        raise ValueError(
                            f"{sira}. satır ({veri['urun_kodu']}): irsaliye miktarı ({miktar}) "
                            f"siparişin kalan sevk miktarından ({acik}) büyük olamaz."
                        )
                    siparis_satiri.irsaliyelenen_miktar += miktar
                    siparis_miktar = siparis_satiri.miktar
                    onceki_sevk = siparis_satiri.irsaliyelenen_miktar - miktar
                    yeni_siparis_idleri.add(int(siparis.id))
                alanlar = {
                    "siparis_satiri_id": int(siparis_satiri_id) if siparis_satiri_id else None,
                    "urun_kodu": str(veri["urun_kodu"]).strip(),
                    "urun_adi": str(veri["urun_adi"]).strip(),
                    "aciklama": veri.get("aciklama") or None,
                    "miktar": miktar,
                    "birim": birim,
                    "birim_fiyat": decimal(veri.get("birim_fiyat") or 0, "Birim fiyat", Decimal("0")),
                    "iskonto_orani": decimal(veri.get("iskonto_orani") or 0, "İskonto", Decimal("0")),
                    "kdv_orani": decimal(
                        veri.get("kdv_orani") if veri.get("kdv_orani") not in (None, "") else 20,
                        "KDV",
                        Decimal("0"),
                    ),
                    "fiyat_kdv_dahil": bool(veri.get("fiyat_kdv_dahil")),
                    "depo": veri.get("depo") or header_depo,
                    "lot_no": (veri.get("lot_no") or "") or None,
                    "siparis_miktar": siparis_miktar
                    if siparis_miktar is not None
                    else (
                        decimal(veri["siparis_miktar"], "Sipariş miktar", Decimal("0"))
                        if veri.get("siparis_miktar") not in (None, "")
                        else None
                    ),
                    "onceki_sevk": onceki_sevk
                    if onceki_sevk is not None
                    else (
                        decimal(veri["onceki_sevk"], "Önceki sevk", Decimal("0"))
                        if veri.get("onceki_sevk") not in (None, "")
                        else None
                    ),
                }
                ham_id = veri.get("irsaliye_satiri_id")
                satir = mevcut_satirlar.get(int(ham_id)) if ham_id not in (None, "") else None
                if satir is not None and int(satir.id) not in kullanilan:
                    for alan, deger in alanlar.items():
                        setattr(satir, alan, deger)
                    kullanilan.add(int(satir.id))
                else:
                    irsaliye.satirlar.append(
                        SatisIrsaliyesiSatiri(faturalanan_miktar=Decimal("0"), **alanlar)
                    )
            silinecekler = [s for sid, s in mevcut_satirlar.items() if sid not in kullanilan]
            if silinecekler:
                from database.models.satis_faturasi import SatisFaturasiSatiri

                referansli = session.scalar(
                    select(SatisFaturasiSatiri.id).where(
                        SatisFaturasiSatiri.irsaliye_satiri_id.in_([int(s.id) for s in silinecekler])
                    )
                )
                if referansli:
                    raise ValueError(
                        "Silinen satırlardan biri (iptal edilmiş) bir faturada geçiyor; "
                        "satırı silmek yerine miktarını değiştirin."
                    )
                for satir in silinecekler:
                    irsaliye.satirlar.remove(satir)
            if not irsaliye.satirlar:
                raise ValueError("En az bir irsaliye satırı ekleyin.")
            if yeni_siparis_idleri and (
                not irsaliye.siparis_id or int(irsaliye.siparis_id) not in yeni_siparis_idleri
            ):
                irsaliye.siparis_id = min(yeni_siparis_idleri)
            if yeni:
                stamp_create(irsaliye)
            else:
                stamp_update(irsaliye)
            try:
                session.flush()
            except IntegrityError as hata:
                raise ValueError(
                    "İrsaliye kaydedilemedi (numara çakışması veya bağlı kayıt hatası)."
                ) from hata
            for siparis_id in eski_siparis_idleri | yeni_siparis_idleri | {irsaliye.siparis_id or 0}:
                SatisIrsaliyesiService._siparis_durumunu_guncelle(session, siparis_id or None)
            iid = int(irsaliye.id)
            ino = irsaliye.irsaliye_no
        audit_document(
            "IRSALIYE_KAYDET",
            modul="satis_irsaliyesi",
            kayit_id=str(iid),
            belge_no=ino,
            aciklama="TASLAK — stok çıkışı yok",
        )
        return SatisIrsaliyesiService.getir(iid)

    @staticmethod
    def hazirla(irsaliye_id: int, hedef: str = "SEVKİYATA HAZIR") -> SatisIrsaliyesi:
        yazma_zorunlu("satis_duzenleme")
        from database.user_audit import audit_document, stamp_update

        hedef = (hedef or "SEVKİYATA HAZIR").strip()
        if hedef not in ("HAZIRLANIYOR", "SEVKİYATA HAZIR"):
            raise ValueError("Geçersiz hazırlık durumu.")
        with get_session() as session:
            irsaliye = session.scalar(
                select(SatisIrsaliyesi)
                .options(selectinload(SatisIrsaliyesi.satirlar))
                .where(SatisIrsaliyesi.id == irsaliye_id)
            )
            if irsaliye is None:
                raise ValueError("İrsaliye bulunamadı.")
            if irsaliye.durum == "İPTAL":
                raise ValueError("İptal edilmiş irsaliye hazırlanamaz.")
            if getattr(irsaliye, "stok_cikis_yapildi", False):
                raise ValueError("Sevk edilmiş irsaliye tekrar hazırlanamaz.")
            if irsaliye.durum not in SEVK_ONCESI:
                raise ValueError(f"Bu durumda hazırlık yapılamaz: {irsaliye.durum}")
            if not irsaliye.satirlar:
                raise ValueError("Satır olmayan irsaliye hazırlanamaz.")
            irsaliye.durum = hedef
            stamp_update(irsaliye)
            iid = int(irsaliye.id)
            ino = irsaliye.irsaliye_no
        audit_document(
            "IRSALIYE_HAZIRLA",
            modul="satis_irsaliyesi",
            kayit_id=str(iid),
            belge_no=ino,
            aciklama=hedef,
        )
        return SatisIrsaliyesiService.getir(iid)

    @staticmethod
    def sevk_et(irsaliye_id: int) -> SatisIrsaliyesi:
        """Stok çıkışı oluşturur (İRSALİYE ÇIKIŞ) ve SEVK EDİLDİ yapar."""
        yazma_zorunlu("satis_duzenleme")
        SatisIrsaliyesiService.schema_hazirla()
        from database.stok_service import StokService
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            current_actor,
            require_user_session,
            stamp_update,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc

        with get_session() as session:
            irsaliye = session.scalar(
                select(SatisIrsaliyesi)
                .options(selectinload(SatisIrsaliyesi.satirlar))
                .where(SatisIrsaliyesi.id == irsaliye_id)
            )
            if irsaliye is None:
                raise ValueError("İrsaliye bulunamadı.")
            if irsaliye.durum == "İPTAL":
                raise ValueError("İptal edilmiş irsaliye sevk edilemez.")
            if getattr(irsaliye, "stok_cikis_yapildi", False):
                raise ValueError("Bu irsaliye için stok çıkışı zaten yapılmış.")
            stoklu_faturalar = SatisIrsaliyesiService._faturayla_stoktan_dusen(session, irsaliye)
            if stoklu_faturalar:
                raise ValueError(
                    "Bu irsaliyeden kesilen onaylı fatura stok çıkışını zaten yaptı; "
                    "irsaliye ayrıca sevk edilirse stok iki kez düşer.\n"
                    f"Bağlı fatura: {', '.join(stoklu_faturalar)}"
                )
            if irsaliye.durum in ("FATURALANDI", "KISMİ FATURALANDI"):
                pass  # fatura taslakta; stok çıkışı irsaliyeden yapılır, fatura onayı atlar
            elif irsaliye.durum not in SEVK_ONCESI and irsaliye.durum != "SEVK EDİLDİ":
                if irsaliye.durum in SEVK_SONRASI:
                    raise ValueError("Bu irsaliye zaten sevk sürecinde.")
            if not irsaliye.satirlar:
                raise ValueError("Satır olmayan irsaliye sevk edilemez.")
            depo = (getattr(irsaliye, "depo", None) or "ANA DEPO").strip()
            if not depo:
                raise ValueError("Depo seçilmeden sevk yapılamaz.")
            tarih = irsaliye.irsaliye_tarihi
            for satir in irsaliye.satirlar:
                satir_depo = (getattr(satir, "depo", None) or depo).strip()
                kod = (satir.urun_kodu or "").strip()
                line_type = (getattr(satir, "line_type", None) or "").upper()
                # Hizmet / stok takibi yok — stok hareketi oluşturma
                if (
                    bool(getattr(satir, "hizmet_satiri", False))
                    or line_type in ("SERVICE", "NON_STOCK_ITEM")
                    or (satir.birim or "").casefold() == "hizmet"
                ):
                    continue
                # Manuel / stok bekleyen fiziksel ürün — sahte çıkış yok
                if (
                    kod.upper() in ("MANUEL", "OZEL")
                    or bool(getattr(satir, "is_manual_item", False))
                    or bool(getattr(satir, "stock_pending", False))
                ):
                    raise ValueError(
                        f"'{satir.urun_adi or kod}' stok kartına bağlanmamış. "
                        "Sevkiyat ve stok işlemlerinden önce ürünün stok kartına bağlanması gerekir. "
                        "Sahte stok hareketi oluşturulmaz."
                    )
                try:
                    StokService.irsaliye_cikisi(
                        session,
                        irsaliye.irsaliye_no,
                        tarih,
                        satir.urun_kodu.strip(),
                        satir_depo,
                        SatisIrsaliyesiService._temel_miktar(
                            session, satir.urun_kodu.strip(), satir.miktar, satir.birim
                        ),
                        getattr(satir, "lot_no", None) or "",
                    )
                except ValueError as hata:
                    mesaj = str(hata)
                    if "yetersiz" in mesaj.casefold():
                        raise ValueError(
                            f"Sevk yapılamadı — eksi stoka izin yok.\n{mesaj}"
                        ) from hata
                    raise ValueError(f"Sevk yapılamadı.\n{mesaj}") from hata
            actor = current_actor()
            irsaliye.stok_cikis_yapildi = True
            irsaliye.stock_posted_at = actor["now"]
            irsaliye.shipped_by_user_id = actor["user_id"]
            irsaliye.shipped_by_username = actor["username"]
            irsaliye.shipped_by_full_name = actor["full_name"]
            irsaliye.fiili_sevk_tarihi = date.today()
            irsaliye.fiili_sevk_saati = datetime.now().time().replace(microsecond=0)
            if irsaliye.durum not in ("KISMİ FATURALANDI", "FATURALANDI"):
                irsaliye.durum = "SEVK EDİLDİ"
            stamp_update(irsaliye)
            try:
                session.flush()
            except IntegrityError as hata:
                raise ValueError("Sevk kaydedilemedi.") from hata
            iid = int(irsaliye.id)
            ino = irsaliye.irsaliye_no
        audit_document(
            "IRSALIYE_SEVK",
            modul="satis_irsaliyesi",
            kayit_id=str(iid),
            belge_no=ino,
            aciklama="Stok çıkışı (İRSALİYE ÇIKIŞ)",
        )
        return SatisIrsaliyesiService.getir(iid)

    @staticmethod
    def teslim_et(irsaliye_id: int, kismen: bool = False) -> SatisIrsaliyesi:
        yazma_zorunlu("satis_duzenleme")
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            current_actor,
            require_user_session,
            stamp_update,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc

        with get_session() as session:
            irsaliye = session.get(SatisIrsaliyesi, irsaliye_id)
            if irsaliye is None:
                raise ValueError("İrsaliye bulunamadı.")
            if irsaliye.durum == "İPTAL":
                raise ValueError("İptal edilmiş irsaliye teslim edilemez.")
            if not getattr(irsaliye, "stok_cikis_yapildi", False) and irsaliye.durum not in (
                "SEVK EDİLDİ",
                "KISMEN TESLİM EDİLDİ",
                "AÇIK",
            ):
                raise ValueError("Önce sevk işlemi yapılmalıdır.")
            actor = current_actor()
            if irsaliye.durum not in ("KISMİ FATURALANDI", "FATURALANDI"):
                irsaliye.durum = "KISMEN TESLİM EDİLDİ" if kismen else "TESLİM EDİLDİ"
            irsaliye.fiili_teslim_tarihi = date.today()
            irsaliye.delivered_by_user_id = actor["user_id"]
            irsaliye.delivered_by_full_name = actor["full_name"]
            irsaliye.delivered_at = actor["now"]
            stamp_update(irsaliye)
            iid = int(irsaliye.id)
            ino = irsaliye.irsaliye_no
        audit_document(
            "IRSALIYE_TESLIM",
            modul="satis_irsaliyesi",
            kayit_id=str(iid),
            belge_no=ino,
        )
        return SatisIrsaliyesiService.getir(iid)

    @staticmethod
    def iade_olustur(
        kaynak_irsaliye_id: int,
        satir_secimleri: list[dict[str, Any]] | None = None,
    ) -> SatisIrsaliyesi:
        """Minimal iade: kaynak irsaliyeden seçili satırlarla İADE belgesi + stok giriş.

        satir_secimleri: [{"irsaliye_satiri_id": int, "miktar": Decimal}, ...]
        Boşsa tüm satırlar tam miktarla iade edilir.
        """
        yazma_zorunlu("satis_duzenleme", "yeni_kayit")
        SatisIrsaliyesiService.schema_hazirla()
        from database.stok_service import StokService
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            require_user_session,
            stamp_create,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc

        with get_session() as session:
            kaynak = session.scalar(
                select(SatisIrsaliyesi)
                .options(selectinload(SatisIrsaliyesi.satirlar), selectinload(SatisIrsaliyesi.cari))
                .where(SatisIrsaliyesi.id == kaynak_irsaliye_id)
            )
            if kaynak is None:
                raise ValueError("Kaynak irsaliye bulunamadı.")
            if not getattr(kaynak, "stok_cikis_yapildi", False):
                raise ValueError("Sevk edilmemiş irsaliyeden iade oluşturulamaz.")
            secim_map: dict[int, Decimal] = {}
            if satir_secimleri:
                for s in satir_secimleri:
                    secim_map[int(s["irsaliye_satiri_id"])] = decimal(
                        s["miktar"], "İade miktarı", Decimal("0.0001")
                    )
            iade = SatisIrsaliyesi(
                irsaliye_no=SatisIrsaliyesiService.irsaliye_no("IAD"),
                irsaliye_tarihi=date.today(),
                cari_id=kaynak.cari_id,
                siparis_id=kaynak.siparis_id,
                durum="İADE",
                belge_turu="IADE",
                depo=getattr(kaynak, "depo", None) or "ANA DEPO",
                is_priced=bool(getattr(kaynak, "is_priced", True)),
                stok_cikis_yapildi=False,
                aciklama=f"İade — kaynak {kaynak.irsaliye_no}",
            )
            session.add(iade)
            session.flush()
            SatisIrsaliyesiService._musteri_snap(session, iade, iade.cari_id)
            depo = iade.depo
            for satir in kaynak.satirlar:
                miktar = secim_map.get(satir.id, satir.miktar if not secim_map else None)
                if miktar is None:
                    continue
                if miktar <= 0:
                    continue
                if miktar > satir.miktar:
                    raise ValueError("İade miktarı orijinal miktarı aşamaz.")
                iade.satirlar.append(
                    SatisIrsaliyesiSatiri(
                        irsaliye_id=iade.id,
                        siparis_satiri_id=None,
                        urun_kodu=satir.urun_kodu,
                        urun_adi=satir.urun_adi,
                        aciklama=satir.aciklama,
                        miktar=miktar,
                        birim=satir.birim,
                        birim_fiyat=satir.birim_fiyat,
                        iskonto_orani=satir.iskonto_orani,
                        kdv_orani=satir.kdv_orani,
                        fiyat_kdv_dahil=bool(getattr(satir, "fiyat_kdv_dahil", False)),
                        faturalanan_miktar=Decimal("0"),
                        depo=getattr(satir, "depo", None) or depo,
                        lot_no=getattr(satir, "lot_no", None),
                    )
                )
                StokService.irsaliye_iade_girisi(
                    session,
                    iade.irsaliye_no,
                    iade.irsaliye_tarihi,
                    satir.urun_kodu.strip(),
                    getattr(satir, "depo", None) or depo,
                    SatisIrsaliyesiService._temel_miktar(
                        session, satir.urun_kodu.strip(), miktar, satir.birim
                    ),
                    lot_no=getattr(satir, "lot_no", None) or "",
                )
            if not iade.satirlar:
                raise ValueError("İade için en az bir satır seçin.")
            stamp_create(iade)
            session.flush()
            iid = int(iade.id)
            ino = iade.irsaliye_no
        audit_document(
            "IRSALIYE_IADE",
            modul="satis_irsaliyesi",
            kayit_id=str(iid),
            belge_no=ino,
            aciklama=f"Kaynak #{kaynak_irsaliye_id}",
        )
        return SatisIrsaliyesiService.getir(iid)

    @staticmethod
    def faturaya_aktarilabilir_miktar(satir: SatisIrsaliyesiSatiri) -> Decimal:
        return faturalanacak_kalan(satir)

    @staticmethod
    def faturalanan_miktar_artir(irsaliye_satiri_id: int, miktar: Decimal, belge_baglantisi: str) -> None:
        with get_session() as session:
            satir = session.get(SatisIrsaliyesiSatiri, irsaliye_satiri_id)
            if satir is None:
                raise ValueError("İrsaliye satırı bulunamadı.")
            miktar = decimal(miktar, "Faturalanan miktar", Decimal("0.0001"))
            if miktar > SatisIrsaliyesiService.faturaya_aktarilabilir_miktar(satir):
                raise ValueError("Faturalanan miktar kalan miktardan büyük olamaz.")
            satir.faturalanan_miktar += miktar
            satir.fatura_belge_baglantisi = belge_baglantisi
            irsaliye = session.get(SatisIrsaliyesi, satir.irsaliye_id)
            if irsaliye:
                irsaliye.durum = (
                    "FATURALANDI"
                    if all(
                        SatisIrsaliyesiService.faturaya_aktarilabilir_miktar(item) <= 0
                        for item in irsaliye.satirlar
                    )
                    else "KISMİ FATURALANDI"
                )

    @staticmethod
    def irsaliye_no(onek: str = "IRS") -> str:
        return f"{onek}-{datetime.now():%Y%m%d%H%M%S%f}"

    @staticmethod
    def toplam(satirlar: list[SatisIrsaliyesiSatiri]) -> dict[str, Decimal]:
        ara = Decimal("0")
        iskonto = Decimal("0")
        kdv = Decimal("0")
        from database.fiyat_esas_service import hesap_birim_fiyati

        for satir in satirlar:
            brut = satir.miktar * hesap_birim_fiyati(satir, satir.birim_fiyat, satir.kdv_orani)
            indirim = brut * satir.iskonto_orani / Decimal("100")
            ara += brut
            iskonto += indirim
            kdv += (brut - indirim) * satir.kdv_orani / Decimal("100")
        return {
            "ara_toplam": ara,
            "iskonto": iskonto,
            "kdv": kdv,
            "genel_toplam": ara - iskonto + kdv,
        }

    @staticmethod
    def mevcut_bakiye(cari_id: int) -> Decimal:
        ozet = next((item for item in CariService.listele(hizli=True) if item["cari"].id == cari_id), None)
        return ozet["bakiye"] if ozet else Decimal("0")
