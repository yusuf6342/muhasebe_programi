from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.cari_service import CariService
from database.database import get_session
from database.access import yazma_zorunlu
from database.models.cari import Cari
from database.models.alis_siparisi import (
    AlisSiparisi,
    AlisSiparisiOdemesi,
    AlisSiparisiSatiri,
)
from database.iskonto_hesap_service import satir_iskonto_hesapla
from database.satis_siparisi_service import decimal

SIPARIS_DURUMLARI = ("TASLAK", "AÇIK", "KISMİ İRSALİYELİ", "İRSALİYELİ", "KISMİ FATURALI", "FATURALI", "İPTAL")
# Taslak sipariş beklenen alıma girmez; irsaliye/faturaya çevrilmeden önce kesinleştirilir.
DURUM_TASLAK = "TASLAK"
ODEME_SEKILLERI = ("NAKİT / KASA", "GİDEN HAVALE", "KREDİ KARTI")


class AlisSiparisiService:
    @staticmethod
    def durumu_guncelle(session, siparis_id: int | None) -> None:
        if not siparis_id:
            return
        siparis = session.scalar(
            select(AlisSiparisi)
            .options(selectinload(AlisSiparisi.satirlar))
            .where(AlisSiparisi.id == siparis_id)
        )
        if siparis is None or siparis.durum in ("İPTAL", DURUM_TASLAK):
            return
        if not siparis.satirlar:
            siparis.durum = "AÇIK"
            return
        if all(s.faturalanan_miktar >= s.miktar for s in siparis.satirlar):
            siparis.durum = "FATURALI"
        elif any(s.faturalanan_miktar > 0 for s in siparis.satirlar):
            siparis.durum = "KISMİ FATURALI"
        elif all(s.irsaliyelenen_miktar >= s.miktar for s in siparis.satirlar):
            siparis.durum = "İRSALİYELİ"
        elif any(s.irsaliyelenen_miktar > 0 for s in siparis.satirlar):
            siparis.durum = "KISMİ İRSALİYELİ"
        else:
            siparis.durum = "AÇIK"

    @staticmethod
    def aktif_tedarikcileri() -> list[Cari]:
        # Alış belgelerinde tüm gerçek cari türleri seçilebilir (yalnız tedarikçi kısıtı yok).
        return CariService.aktif_evrak_carileri()

    @staticmethod
    def listele() -> list[dict[str, Any]]:
        with get_session() as session:
            siparisler = session.scalars(
                select(AlisSiparisi)
                .options(
                    selectinload(AlisSiparisi.satirlar),
                    selectinload(AlisSiparisi.odemeler),
                    selectinload(AlisSiparisi.cari),
                )
                .order_by(AlisSiparisi.id.desc())
            ).all()
            sonuc = []
            for siparis in siparisler:
                toplam = AlisSiparisiService.siparis_toplami(siparis.satirlar)
                odeme = sum((item.tutar for item in siparis.odemeler), Decimal("0"))
                sonuc.append({
                    "siparis": siparis,
                    "tedarikci": siparis.cari,
                    "toplam": toplam["genel_toplam"],
                    "odeme": odeme,
                    "kalan": toplam["genel_toplam"] - odeme,
                })
            return sonuc

    @staticmethod
    def getir(siparis_id: int) -> AlisSiparisi | None:
        with get_session() as session:
            return session.scalar(
                select(AlisSiparisi)
                .options(
                    selectinload(AlisSiparisi.satirlar),
                    selectinload(AlisSiparisi.odemeler),
                    selectinload(AlisSiparisi.cari),
                )
                .where(AlisSiparisi.id == siparis_id)
            )

    @staticmethod
    def kaydet(
        veriler: dict[str, Any],
        satir_verileri: list[dict[str, Any]],
        odeme_verileri: list[dict[str, Any]],
        siparis_id: int | None = None,
    ) -> AlisSiparisi:
        yazma_zorunlu("alis_siparis_duzenleme", "alis_duzenleme", "yeni_kayit")
        siparis_tarihi = veriler["siparis_tarihi"]
        termin_tarihi = veriler["termin_tarihi"]
        if siparis_tarihi > date.today():
            raise ValueError("Sipariş tarihi gelecek bir tarih olamaz.")
        if termin_tarihi < siparis_tarihi:
            raise ValueError("Termin tarihi sipariş tarihinden önce olamaz.")
        beklenen_versiyon = veriler.get("row_version")
        if any(v.get("talep_paylari") for v in satir_verileri):
            from database.satin_alma_talep_service import SatinAlmaTalepService

            SatinAlmaTalepService.schema_hazirla()
        with get_session() as session:
            from database.stok_service import StokService

            eski = session.get(AlisSiparisi, siparis_id) if siparis_id else None
            taslak_kalir = (eski.durum == DURUM_TASLAK) if eski is not None else veriler.get("durum") == DURUM_TASLAK
            birim_sorunu = StokService.belge_birim_sorunu(
                session, satir_verileri, "Alış siparişi",
                mevcut=list(eski.satirlar) if eski is not None and eski.durum != DURUM_TASLAK else None,
                eylem="onaylanamaz" if taslak_kalir else "kaydedilemedi")
            if birim_sorunu is not None and not taslak_kalir:
                raise birim_sorunu
            if siparis_id:
                siparis = session.get(AlisSiparisi, siparis_id)
                if siparis is None:
                    raise ValueError("Sipariş bulunamadı.")
                mevcut_v = int(getattr(siparis, "row_version", 1) or 1)
                if beklenen_versiyon is not None and int(beklenen_versiyon) != mevcut_v:
                    raise ValueError(
                        "Bu sipariş başka bir kullanıcı tarafından değiştirilmiş. "
                        "Listeyi yenileyip tekrar açın."
                    )
                siparis.satirlar.clear()
                siparis.odemeler.clear()
                siparis.row_version = mevcut_v + 1
            else:
                ozel_no = (veriler.get("siparis_no") or "").strip()
                siparis = AlisSiparisi(
                    siparis_no=ozel_no or AlisSiparisiService.siparis_no(),
                    durum=DURUM_TASLAK if veriler.get("durum") == DURUM_TASLAK else "AÇIK",
                    row_version=1,
                )
                session.add(siparis)
            if "teslim_depo" in veriler:
                siparis.teslim_depo = (veriler.get("teslim_depo") or "").strip() or None
            if "valor_gun" in veriler:
                valor = veriler.get("valor_gun")
                siparis.valor_gun = int(valor) if valor not in (None, "") else None
            siparis.siparis_tarihi = siparis_tarihi
            siparis.termin_tarihi = termin_tarihi
            siparis.cari_id = int(veriler["cari_id"])
            from database.sube_service import SubeService

            siparis.sube_id = SubeService.transaction_subesi(session, veriler.get("sube_id"))
            siparis.aciklama = veriler.get("aciklama")
            if siparis.durum == "İPTAL" and not siparis_id:
                siparis.durum = "AÇIK"
            for veri in satir_verileri:
                satir = AlisSiparisiSatiri(
                    urun_kodu=veri["urun_kodu"],
                    urun_adi=veri["urun_adi"],
                    aciklama=veri.get("aciklama"),
                    miktar=decimal(veri["miktar"], "Miktar", Decimal("0.0001")),
                    birim=veri["birim"],
                    birim_alis_fiyati=decimal(veri["birim_alis_fiyati"], "Birim alış fiyatı", Decimal("0")),
                    iskonto_orani=decimal(veri.get("iskonto_orani", 0), "İskonto oranı", Decimal("0")),
                    iskonto_orani_2=decimal(veri.get("iskonto_orani_2", 0) or 0, "İskonto 2", Decimal("0")),
                    iskonto_orani_3=decimal(veri.get("iskonto_orani_3", 0) or 0, "İskonto 3", Decimal("0")),
                    kdv_orani=decimal(veri.get("kdv_orani", 20), "KDV oranı", Decimal("0")),
                    fiyat_kdv_dahil=bool(veri.get("fiyat_kdv_dahil")),
                )
                satir.irsaliyelenen_miktar = decimal(
                    veri.get("irsaliyelenen_miktar", 0), "İrsaliyelenen miktar", Decimal("0")
                )
                satir.faturalanan_miktar = decimal(
                    veri.get("faturalanan_miktar", 0), "Faturalanan miktar", Decimal("0")
                )
                siparis.satirlar.append(satir)
            toplam = AlisSiparisiService.siparis_toplami(siparis.satirlar)
            odeme_toplam = Decimal("0")
            for veri in odeme_verileri:
                tutar = decimal(veri["tutar"], "Ödeme tutarı", Decimal("0"))
                odeme_toplam += tutar
                siparis.odemeler.append(
                    AlisSiparisiOdemesi(
                        odeme_tarihi=veri["odeme_tarihi"],
                        tutar=tutar,
                        odeme_sekli=veri["odeme_sekli"],
                        hesap=veri.get("hesap"),
                        aciklama=veri.get("aciklama"),
                    )
                )
            if odeme_toplam > toplam["genel_toplam"]:
                raise ValueError("Toplam ödeme sipariş toplamından büyük olamaz.")
            try:
                session.flush()
            except IntegrityError as hata:
                raise ValueError("Sipariş kaydedilemedi.") from hata
            from database.satin_alma_talep_service import SatinAlmaTalepService

            SatinAlmaTalepService.siparis_baglarini_yaz(session, siparis, satir_verileri)
            siparis.birim_uyarisi = str(birim_sorunu) if birim_sorunu is not None else None
            return siparis

    @staticmethod
    def kesinlestir(siparis_id: int) -> None:
        """Taslak siparişi kesinleştirir (AÇIK); ancak bundan sonra beklenen alıma girer."""
        yazma_zorunlu("alis_siparis_duzenleme", "alis_duzenleme", "onay")
        with get_session() as session:
            siparis = session.get(AlisSiparisi, siparis_id)
            if siparis is None:
                raise ValueError("Sipariş bulunamadı.")
            if siparis.durum != DURUM_TASLAK:
                return
            if not siparis.satirlar:
                raise ValueError("Satırı olmayan sipariş kesinleştirilemez.")
            from database.stok_service import StokService

            birim_sorunu = StokService.belge_birim_sorunu(session, list(siparis.satirlar), "Alış siparişi",
                                                          eylem="onaylanamaz")
            if birim_sorunu is not None:
                raise birim_sorunu
            siparis.durum = "AÇIK"
            siparis.row_version = int(siparis.row_version or 1) + 1
            session.flush()
            AlisSiparisiService.durumu_guncelle(session, siparis.id)

    @staticmethod
    def iptal_et(siparis_id: int) -> None:
        yazma_zorunlu("alis_siparis_duzenleme", "alis_duzenleme", "iptal")
        with get_session() as session:
            siparis = session.get(AlisSiparisi, siparis_id)
            if siparis is None:
                raise ValueError("Sipariş bulunamadı.")
            if siparis.durum == "İPTAL":
                return
            siparis.durum = "İPTAL"
        from database.deleted_record_service import ENTITY_ALIS_SIPARIS, safe_log_cancel

        safe_log_cancel(ENTITY_ALIS_SIPARIS, siparis_id, note="Alış siparişi iptal")

    @staticmethod
    def siparis_no() -> str:
        return f"ASIP-{datetime.now():%Y%m%d%H%M%S%f}"

    @staticmethod
    def siparis_toplami(satirlar: list[AlisSiparisiSatiri]) -> dict[str, Decimal]:
        ara = Decimal("0")
        iskonto = Decimal("0")
        kdv = Decimal("0")
        for satir in satirlar:
            # Ardışık (3 kademeli) iskonto — UI ile aynı motor (kuruş yuvarlamalı)
            from database.fiyat_esas_service import fiyat_kdv_dahil_mi, haric_birim_fiyat

            # Dahil fiyat önce hariç birime çevrilir; KDV ikinci kez eklenmez.
            fiyat = haric_birim_fiyat(
                satir.birim_alis_fiyati,
                satir.kdv_orani or 0,
                fiyat_kdv_dahil_mi(satir),
            )
            h = satir_iskonto_hesapla(
                miktar=satir.miktar,
                brut_birim_fiyat=fiyat,
                iskonto1=satir.iskonto_orani or 0,
                iskonto2=getattr(satir, "iskonto_orani_2", 0) or 0,
                iskonto3=getattr(satir, "iskonto_orani_3", 0) or 0,
                kdv_orani=satir.kdv_orani or 0,
                kdv_dahil=False,
            )
            ara += h["brut_satir"]
            iskonto += h["iskonto_tutari"]
            kdv += h["kdv_tutari"]
        net = ara - iskonto
        return {
            "ara_toplam": ara,
            "iskonto": iskonto,
            "kdv": kdv,
            "genel_toplam": net + kdv,
            "net": net,
        }

    @staticmethod
    def tahmini_bakiye(cari_id: int, siparis_toplami: Decimal, odeme: Decimal) -> Decimal:
        ozet = next((item for item in CariService.listele(hizli=True) if item["cari"].id == cari_id), None)
        return (ozet["bakiye"] if ozet else Decimal("0")) + siparis_toplami - odeme
