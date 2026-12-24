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
from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
from database.models.alis_siparisi import AlisSiparisi, AlisSiparisiSatiri
from database.satis_siparisi_service import decimal

IRSALIYE_DURUMLARI = ("AÇIK", "KISMİ FATURALANDI", "FATURALANDI", "İPTAL")


class AlisIrsaliyesiService:
    # Giriş deposu, harici irsaliye ve teslim alma / sevkiyat alanları (veriler → model)
    SEVKIYAT_ALANLARI = (
        "giris_depo", "harici_irsaliye_no", "harici_irsaliye_tarihi",
        "teslim_adresi", "teslim_il", "teslim_ilce", "planlanan_teslim",
        "teslim_kisi", "teslim_telefon", "sevkiyat_yontemi",
        "nakliyeci", "arac_plaka", "sofor_adi", "sofor_telefon", "takip_no",
    )

    @staticmethod
    def _siparis_durumunu_guncelle(session, siparis_id: int | None) -> None:
        if not siparis_id:
            return
        from database.alis_siparisi_service import AlisSiparisiService
        AlisSiparisiService.durumu_guncelle(session, siparis_id)

    @staticmethod
    def iptal_et(irsaliye_id: int) -> None:
        yazma_zorunlu("alis_irsaliye_duzenleme", "alis_duzenleme", "iptal")
        from database.database import alis_irsaliye_schemasini_guncelle

        alis_irsaliye_schemasini_guncelle()
        with get_session() as session:
            irsaliye = session.scalar(
                select(AlisIrsaliyesi)
                .options(selectinload(AlisIrsaliyesi.satirlar))
                .where(AlisIrsaliyesi.id == irsaliye_id)
            )
            if irsaliye is None:
                raise ValueError("İrsaliye bulunamadı.")
            if irsaliye.durum == "İPTAL":
                for satir in irsaliye.satirlar:
                    satir.stok_girildi = False
                    satir.lot_girisi = None
                return
            if any(satir.faturalanan_miktar > 0 for satir in irsaliye.satirlar):
                from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri

                satir_idler = [int(s.id) for s in irsaliye.satirlar if s.id]
                faturalar = []
                if satir_idler:
                    faturalar = list(
                        session.scalars(
                            select(AlisFaturasi.fatura_no)
                            .join(AlisFaturasiSatiri, AlisFaturasiSatiri.fatura_id == AlisFaturasi.id)
                            .where(AlisFaturasiSatiri.irsaliye_satiri_id.in_(satir_idler))
                        ).all()
                    )
                bag = ", ".join(sorted({n for n in faturalar if n})) or "bağlı fatura"
                raise ValueError(
                    f"{irsaliye.irsaliye_no} faturalanmış veya kısmen faturalanmış. "
                    f"Bağlı fatura: {bag}. Faturalanan miktar sessizce silinmez."
                )
            from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

            AlisIrsaliyeStokService.girisleri_geri_al(session, irsaliye)
            for satir in irsaliye.satirlar:
                satir.stok_girildi = False
                satir.lot_girisi = None
            for satir in irsaliye.satirlar:
                if satir.siparis_satiri_id:
                    siparis_satiri = session.get(AlisSiparisiSatiri, satir.siparis_satiri_id)
                    if siparis_satiri:
                        siparis_satiri.irsaliyelenen_miktar = max(
                            Decimal("0"), siparis_satiri.irsaliyelenen_miktar - satir.miktar
                        )
            irsaliye.durum = "İPTAL"
            AlisIrsaliyesiService._siparis_durumunu_guncelle(session, irsaliye.siparis_id)
        from database.deleted_record_service import ENTITY_ALIS_IRSALIYE, safe_log_cancel

        safe_log_cancel(ENTITY_ALIS_IRSALIYE, irsaliye_id, note="Alış irsaliyesi iptal")

    @staticmethod
    def aktif_tedarikcileri() -> list[Cari]:
        from database.alis_siparisi_service import AlisSiparisiService
        return AlisSiparisiService.aktif_tedarikcileri()

    @staticmethod
    def acik_siparisler() -> list[AlisSiparisi]:
        from database.database import alis_siparis_schemasini_guncelle

        alis_siparis_schemasini_guncelle()
        with get_session() as session:
            return list(
                session.scalars(
                    select(AlisSiparisi)
                    .where(AlisSiparisi.durum.notin_(("İPTAL", "TASLAK")))
                    .options(selectinload(AlisSiparisi.satirlar), selectinload(AlisSiparisi.cari))
                    .order_by(AlisSiparisi.id.desc())
                ).all()
            )

    @staticmethod
    def listele() -> list[dict[str, Any]]:
        with get_session() as session:
            irsaliyeler = session.scalars(
                select(AlisIrsaliyesi)
                .options(
                    selectinload(AlisIrsaliyesi.cari),
                    selectinload(AlisIrsaliyesi.siparis),
                    selectinload(AlisIrsaliyesi.satirlar),
                )
                .order_by(AlisIrsaliyesi.id.desc())
            ).all()
            sonuc = []
            for irsaliye in irsaliyeler:
                toplam = AlisIrsaliyesiService.toplam(irsaliye.satirlar)
                faturalanan = sum(
                    (satir.faturalanan_miktar * satir.birim_fiyat for satir in irsaliye.satirlar),
                    Decimal("0"),
                )
                sonuc.append({
                    "irsaliye": irsaliye,
                    "toplam": toplam["genel_toplam"],
                    "faturalanan": faturalanan,
                    "kalan": toplam["genel_toplam"] - faturalanan,
                })
            return sonuc

    @staticmethod
    def getir(irsaliye_id: int) -> AlisIrsaliyesi | None:
        with get_session() as session:
            irsaliye = session.scalar(
                select(AlisIrsaliyesi)
                .options(
                    selectinload(AlisIrsaliyesi.satirlar),
                    selectinload(AlisIrsaliyesi.cari),
                    selectinload(AlisIrsaliyesi.siparis),
                )
                .where(AlisIrsaliyesi.id == irsaliye_id)
            )
            depo = ""
            if irsaliye is not None and not (getattr(irsaliye, "giris_depo", None) or "").strip():
                from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

                depo = AlisIrsaliyeStokService.stok_deposu(session, irsaliye)
        if irsaliye is not None and depo and not (getattr(irsaliye, "giris_depo", None) or "").strip():
            # Yalnız ekran: boş başlık, hareketin gerçek deposunu gösterir. Okuma kaydı yazmaz.
            irsaliye.giris_depo = depo
        return irsaliye

    @staticmethod
    def siparis_satirlari(siparis_id: int) -> list[AlisSiparisiSatiri]:
        with get_session() as session:
            siparis = session.get(AlisSiparisi, siparis_id)
            if siparis is None:
                raise ValueError("Sipariş bulunamadı.")
            return [satir for satir in siparis.satirlar if satir.miktar - satir.irsaliyelenen_miktar > 0]

    @staticmethod
    def kaydet(
        veriler: dict[str, Any],
        satir_verileri: list[dict[str, Any]],
        irsaliye_id: int | None = None,
    ) -> AlisIrsaliyesi:
        yazma_zorunlu("alis_irsaliye_duzenleme", "alis_duzenleme", "yeni_kayit")
        from database.database import alis_irsaliye_schemasini_guncelle

        alis_irsaliye_schemasini_guncelle()
        irsaliye_tarihi = veriler["irsaliye_tarihi"]
        if irsaliye_tarihi > date.today():
            raise ValueError("İrsaliye tarihi gelecek bir tarih olamaz.")
        beklenen_versiyon = veriler.get("row_version")
        with get_session() as session:
            if irsaliye_id:
                irsaliye = session.get(AlisIrsaliyesi, irsaliye_id)
                if irsaliye is None:
                    raise ValueError("İrsaliye bulunamadı.")
                if irsaliye.durum == "İPTAL":
                    raise ValueError("İptal edilmiş irsaliye düzenlenemez.")
                mevcut_v = int(getattr(irsaliye, "row_version", 1) or 1)
                if beklenen_versiyon is not None and int(beklenen_versiyon) != mevcut_v:
                    raise ValueError(
                        "Bu irsaliye başka bir kullanıcı tarafından değiştirilmiş. "
                        "Listeyi yenileyip tekrar açın."
                    )
                if any(satir.faturalanan_miktar > 0 for satir in irsaliye.satirlar):
                    raise ValueError("Faturalanmış irsaliye satırı düzenlenemez.")
                from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

                AlisIrsaliyeStokService.girisleri_geri_al(session, irsaliye)
                for eski_satir in irsaliye.satirlar:
                    if eski_satir.siparis_satiri_id:
                        siparis_satiri = session.get(AlisSiparisiSatiri, eski_satir.siparis_satiri_id)
                        if siparis_satiri:
                            siparis_satiri.irsaliyelenen_miktar -= eski_satir.miktar
                irsaliye.satirlar.clear()
                irsaliye.row_version = mevcut_v + 1
            else:
                ozel_no = (veriler.get("irsaliye_no") or "").strip()
                irsaliye = AlisIrsaliyesi(
                    irsaliye_no=ozel_no or AlisIrsaliyesiService.irsaliye_no(session),
                    durum="AÇIK",
                    row_version=1,
                )
                session.add(irsaliye)
            irsaliye.irsaliye_tarihi = irsaliye_tarihi
            irsaliye.cari_id = int(veriler["cari_id"])
            from database.sube_service import SubeService

            irsaliye.sube_id = SubeService.transaction_subesi(session, veriler.get("sube_id"))
            irsaliye.siparis_id = veriler.get("siparis_id")
            irsaliye.aciklama = veriler.get("aciklama")
            irsaliye.ayrintili_notlar = veriler.get("ayrintili_notlar")
            for alan in AlisIrsaliyesiService.SEVKIYAT_ALANLARI:
                if alan in veriler:
                    deger = veriler.get(alan)
                    if isinstance(deger, str):
                        deger = deger.strip() or None
                    setattr(irsaliye, alan, deger)
            from database.stok_service import StokService, birim_anahtari

            StokService.belge_birimlerini_dogrula(session, satir_verileri, "Alış irsaliyesi")
            for veri in satir_verileri:
                miktar = decimal(veri["miktar"], "İrsaliye miktarı", Decimal("0.0001"))
                siparis_satiri_id = veri.get("siparis_satiri_id")
                if siparis_satiri_id:
                    siparis_satiri = session.get(AlisSiparisiSatiri, int(siparis_satiri_id))
                    if siparis_satiri is None:
                        raise ValueError("Bağlı sipariş satırı bulunamadı.")
                    if siparis_satiri.siparis.durum == "TASLAK":
                        raise ValueError("Taslak sipariş irsaliyeye çevrilemez; önce siparişi kesinleştirin.")
                    siparis_birim = (siparis_satiri.birim or "Adet").strip() or "Adet"
                    if birim_anahtari(veri.get("birim") or "Adet") != birim_anahtari(siparis_birim):
                        raise ValueError(
                            f"{veri['urun_kodu']}: siparişten aktarılan satırın birimi "
                            f"sipariş birimiyle aynı olmalıdır ({siparis_birim})."
                        )
                    acik = siparis_satiri.miktar - siparis_satiri.irsaliyelenen_miktar
                    if miktar > acik:
                        raise ValueError("İrsaliye miktarı siparişin açık miktarından büyük olamaz.")
                    siparis_satiri.irsaliyelenen_miktar += miktar
                from database.alis_irsaliye_stok_service import satir_fiyati

                birim_fiyat, fiyat_bekleniyor = satir_fiyati(veri)
                irsaliye.satirlar.append(
                    AlisIrsaliyesiSatiri(
                        irsaliye_id=irsaliye.id if irsaliye.id else None,
                        siparis_satiri_id=siparis_satiri_id,
                        urun_kodu=veri["urun_kodu"],
                        urun_adi=veri["urun_adi"],
                        aciklama=veri.get("aciklama"),
                        miktar=miktar,
                        birim=veri["birim"],
                        birim_fiyat=birim_fiyat,
                        iskonto_orani=decimal(veri.get("iskonto_orani", 0), "İskonto", Decimal("0")),
                        kdv_orani=decimal(veri.get("kdv_orani", 20), "KDV", Decimal("0")),
                        fiyat_kdv_dahil=bool(veri.get("fiyat_kdv_dahil")),
                        faturalanan_miktar=Decimal("0"),
                        fiyat_bekleniyor=fiyat_bekleniyor,
                        hizmet_id=int(veri["hizmet_id"]) if veri.get("hizmet_id") not in (None, "") else None,
                        hizmet_satiri=bool(veri.get("hizmet_satiri") or veri.get("hizmet_id")),
                    )
                )
            if not irsaliye.satirlar:
                raise ValueError("En az bir irsaliye satırı ekleyin.")
            AlisIrsaliyesiService._siparis_durumunu_guncelle(session, irsaliye.siparis_id)
            try:
                session.flush()
            except IntegrityError as hata:
                raise ValueError("İrsaliye kaydedilemedi.") from hata
            from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

            AlisIrsaliyeStokService.stok_girisi_yaz(session, irsaliye)
            session.flush()
            return irsaliye

    @staticmethod
    def faturaya_aktarilabilir_miktar(satir: AlisIrsaliyesiSatiri) -> Decimal:
        return satir.miktar - satir.faturalanan_miktar

    @staticmethod
    def faturalanan_miktar_artir(irsaliye_satiri_id: int, miktar: Decimal, belge_baglantisi: str) -> None:
        with get_session() as session:
            satir = session.get(AlisIrsaliyesiSatiri, irsaliye_satiri_id)
            if satir is None:
                raise ValueError("İrsaliye satırı bulunamadı.")
            miktar = decimal(miktar, "Faturalanan miktar", Decimal("0.0001"))
            if miktar > AlisIrsaliyesiService.faturaya_aktarilabilir_miktar(satir):
                raise ValueError("Faturalanan miktar kalan miktardan büyük olamaz.")
            satir.faturalanan_miktar += miktar
            satir.fatura_belge_baglantisi = belge_baglantisi
            irsaliye = session.get(AlisIrsaliyesi, satir.irsaliye_id)
            if irsaliye:
                irsaliye.durum = (
                    "FATURALANDI"
                    if all(AlisIrsaliyesiService.faturaya_aktarilabilir_miktar(item) <= 0 for item in irsaliye.satirlar)
                    else "KISMİ FATURALANDI"
                )

    @staticmethod
    def irsaliye_no(session=None) -> str:
        """AIR-00001 sıralı numara; okunamazsa benzersiz zaman damgalı AIRS-… numarasına düşer."""
        zaman_damgali = f"AIRS-{datetime.now():%Y%m%d%H%M%S%f}"
        try:
            if session is None:
                with get_session() as yeni:
                    return AlisIrsaliyesiService.irsaliye_no(yeni)
            nolar = session.scalars(
                select(AlisIrsaliyesi.irsaliye_no).where(AlisIrsaliyesi.irsaliye_no.like("AIR-%"))
            ).all()
            son = 0
            for no in nolar:
                parca = (no or "")[4:]
                if parca.isdigit() and len(parca) <= 9:
                    son = max(son, int(parca))
            aday = f"AIR-{son + 1:05d}"
            if session.scalar(select(AlisIrsaliyesi.id).where(AlisIrsaliyesi.irsaliye_no == aday)) is not None:
                return zaman_damgali
            return aday
        except Exception:
            return zaman_damgali

    @staticmethod
    def toplam(satirlar: list[AlisIrsaliyesiSatiri]) -> dict[str, Decimal]:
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
        return {"ara_toplam": ara, "iskonto": iskonto, "kdv": kdv, "genel_toplam": ara - iskonto + kdv}

    @staticmethod
    def mevcut_bakiye(cari_id: int) -> Decimal:
        ozet = next((item for item in CariService.listele(hizli=True) if item["cari"].id == cari_id), None)
        return ozet["bakiye"] if ozet else Decimal("0")
