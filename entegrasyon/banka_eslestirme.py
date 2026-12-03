"""EvoBulut banka kartı ↔ Cin Muhasebe BankaKarti eşleştirme."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.models.finans import BANKA_ALT_HESAP_TURLERI, BankAccountMatchRule, BankaKarti, FinansHesabi
from entegrasyon.evb_import_common import _temiz


def normalize_iban(deger: Any) -> str:
    return _temiz(deger).replace(" ", "").upper()


def normalize_banka_adi(deger: Any) -> str:
    return " ".join(_temiz(deger).casefold().split())


class BankAccountMatchingService:
    @staticmethod
    def kural_bul(evo_banka_id: str | None = None, *, iban: str | None = None) -> BankAccountMatchRule | None:
        evo_id = _temiz(evo_banka_id)
        iban_n = normalize_iban(iban) if iban else ""
        with get_session() as session:
            if evo_id:
                k = session.scalar(
                    select(BankAccountMatchRule).where(
                        BankAccountMatchRule.evo_banka_id == evo_id,
                        BankAccountMatchRule.aktif.is_(True),
                    )
                )
                if k:
                    return k
            if iban_n:
                return session.scalar(
                    select(BankAccountMatchRule).where(
                        BankAccountMatchRule.iban == iban_n,
                        BankAccountMatchRule.aktif.is_(True),
                    )
                )
        return None

    @staticmethod
    def hafizaya_yaz(
        *,
        evo_banka_id: str,
        banka_karti_id: int,
        evo_banka_adi: str | None = None,
        finans_hesap_id: int | None = None,
        alt_hesap_turu: str = "MEVDUAT",
        iban: str | None = None,
        hesap_no: str | None = None,
        guven: Decimal = Decimal("100"),
        kaynak: str = "api",
    ) -> BankAccountMatchRule:
        evo_id = _temiz(evo_banka_id)
        if not evo_id:
            raise ValueError("evo_banka_id zorunlu")
        with get_session() as session:
            kural = session.scalar(
                select(BankAccountMatchRule).where(BankAccountMatchRule.evo_banka_id == evo_id)
            )
            if kural is None:
                kural = BankAccountMatchRule(evo_banka_id=evo_id)
                session.add(kural)
            kural.evo_banka_adi = (evo_banka_adi or "").strip() or None
            kural.banka_karti_id = int(banka_karti_id)
            kural.finans_hesap_id = int(finans_hesap_id) if finans_hesap_id else None
            kural.alt_hesap_turu = (alt_hesap_turu or "MEVDUAT").upper()
            kural.iban = normalize_iban(iban) or None
            kural.hesap_no = _temiz(hesap_no) or None
            kural.guven = guven
            kural.kaynak = kaynak
            kural.aktif = True
            kural.updated_at = datetime.now()
            session.flush()
            session.refresh(kural)
            return kural

    @staticmethod
    def mevduat_hesap_id(banka_karti_id: int, alt_hesap_turu: str = "MEVDUAT") -> int | None:
        """Kartın mevduat/KMH hesabını bulur. MEVDUAT / KMH / MEVDUAT_KMH birbirinin yerine geçer."""
        from database.models.finans import mevduat_kmh_turu_mu

        tur = (alt_hesap_turu or "MEVDUAT").upper()
        with get_session() as session:
            hesaplar = list(
                session.scalars(
                    select(FinansHesabi).where(
                        FinansHesabi.banka_karti_id == int(banka_karti_id),
                        FinansHesabi.aktif.is_(True),
                    )
                ).all()
            )
            if mevduat_kmh_turu_mu(tur):
                # Önce kanonik MEVDUAT_KMH, sonra diğer mevduat/KMH etiketleri
                for tercih in ("MEVDUAT_KMH", "MEVDUAT", "KMH", "KMH-MEVDUAT", "KMH/MEVDUAT"):
                    for h in hesaplar:
                        if (h.alt_hesap_turu or "").upper() == tercih:
                            return int(h.id)
                for h in hesaplar:
                    if mevduat_kmh_turu_mu(h.alt_hesap_turu):
                        return int(h.id)
                return None
            for h in hesaplar:
                if (h.alt_hesap_turu or "").upper() == tur:
                    return int(h.id)
            return None

    @staticmethod
    def banka_virman_icin_hesap_id(
        finans_hesap_id: int,
        *,
        karsi_finans_hesap_id: int | None = None,
    ) -> int:
        """Banka Virman hedef hesabı.

        POS eşlemesindeki bacak, karşı bacak aynı bankanın MEVDUAT/KMH hesabı
        veya aynı bankanın kredi kartı ise kartın MEVDUAT/KMH hesabına alınır.
        Kart ödemesinin banka çıkışı POS alacağında kalmaz. Karşı bacak yoksa
        veya POS ise mevcut eşleme korunur. Banka adına veya sabit id'ye bağlı değil.
        """
        from database.models.finans import mevduat_kmh_turu_mu

        with get_session() as session:
            hesap = session.get(FinansHesabi, int(finans_hesap_id))
            if hesap is None:
                return int(finans_hesap_id)
            alt = (hesap.alt_hesap_turu or "").strip().upper()
            if alt != "POS" or not hesap.banka_karti_id:
                return int(finans_hesap_id)
            if not karsi_finans_hesap_id:
                return int(finans_hesap_id)
            karsi = session.get(FinansHesabi, int(karsi_finans_hesap_id))
            if karsi is None:
                return int(finans_hesap_id)
            karsi_alt = (karsi.alt_hesap_turu or "").strip().upper().replace("İ", "I")
            ayni_banka_kart = (
                karsi_alt == "KREDI_KARTI"
                and karsi.banka_karti_id
                and int(karsi.banka_karti_id) == int(hesap.banka_karti_id)
            )
            if not mevduat_kmh_turu_mu(karsi.alt_hesap_turu) and not ayni_banka_kart:
                return int(finans_hesap_id)
            mev_id = BankAccountMatchingService.mevduat_hesap_id(
                int(hesap.banka_karti_id), "MEVDUAT_KMH"
            )
            if mev_id and mev_id != int(finans_hesap_id):
                return int(mev_id)
            return int(finans_hesap_id)

    @staticmethod
    def finans_hesap_bul(
        *,
        evo_banka_id: str | None = None,
        iban: str | None = None,
        banka_adi: str | None = None,
        alt_hesap_turu: str | None = "MEVDUAT",
        banka_virman: bool = False,
        karsi_finans_hesap_id: int | None = None,
    ) -> dict[str, Any]:
        """Hareket aktarımı için hedef finans hesabı (ürün hesabı / çatı alt türü)."""
        kural = BankAccountMatchingService.kural_bul(evo_banka_id, iban=iban)
        if kural:
            hedef_tur = kural.alt_hesap_turu or alt_hesap_turu or "MEVDUAT"
            hesap_id = kural.finans_hesap_id or BankAccountMatchingService.mevduat_hesap_id(
                kural.banka_karti_id, hedef_tur
            )
            if hesap_id:
                hid = int(hesap_id)
                if banka_virman:
                    hid = BankAccountMatchingService.banka_virman_icin_hesap_id(
                        hid, karsi_finans_hesap_id=karsi_finans_hesap_id
                    )
                return {
                    "modu": "hafiza",
                    "guven": kural.guven or Decimal("95"),
                    "finans_hesap_id": hid,
                    "banka_karti_id": kural.banka_karti_id,
                    "evo_banka_id": kural.evo_banka_id,
                }

        aranan_tur = alt_hesap_turu or "MEVDUAT"

        # IBAN ile kart
        iban_n = normalize_iban(iban) if iban else ""
        if iban_n:
            with get_session() as session:
                kart = session.scalar(
                    select(BankaKarti).where(
                        BankaKarti.iban == iban_n,
                        BankaKarti.aktif.is_(True),
                    )
                )
                if kart:
                    hesap_id = BankAccountMatchingService.mevduat_hesap_id(kart.id, aranan_tur)
                    if hesap_id:
                        hid = int(hesap_id)
                        if banka_virman:
                            hid = BankAccountMatchingService.banka_virman_icin_hesap_id(
                                hid, karsi_finans_hesap_id=karsi_finans_hesap_id
                            )
                        return {
                            "modu": "iban",
                            "guven": Decimal("90"),
                            "finans_hesap_id": hid,
                            "banka_karti_id": kart.id,
                        }

        # Ada göre
        hedef = normalize_banka_adi(banka_adi)
        if hedef:
            with get_session() as session:
                kartlar = list(
                    session.scalars(
                        select(BankaKarti)
                        .where(BankaKarti.aktif.is_(True))
                        .options(selectinload(BankaKarti.alt_hesaplar))
                    )
                )
            adaylar = []
            for kart in kartlar:
                ad = normalize_banka_adi(kart.banka_adi)
                if ad == hedef or hedef in ad or ad in hedef:
                    adaylar.append(kart)
            if len(adaylar) == 1:
                hesap_id = BankAccountMatchingService.mevduat_hesap_id(adaylar[0].id, aranan_tur)
                if hesap_id:
                    hid = int(hesap_id)
                    if banka_virman:
                        hid = BankAccountMatchingService.banka_virman_icin_hesap_id(
                            hid, karsi_finans_hesap_id=karsi_finans_hesap_id
                        )
                    return {
                        "modu": "ad",
                        "guven": Decimal("70"),
                        "finans_hesap_id": hid,
                        "banka_karti_id": adaylar[0].id,
                    }
            if len(adaylar) > 1:
                return {
                    "modu": "secim_gerekli",
                    "guven": Decimal("40"),
                    "adaylar": [{"banka_karti_id": k.id, "banka_adi": k.banka_adi} for k in adaylar],
                }

        return {"modu": "bulunamadi", "guven": Decimal("0"), "finans_hesap_id": None}
