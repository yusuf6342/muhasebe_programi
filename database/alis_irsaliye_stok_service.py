"""Alış irsaliyesi fiili teslim stok girişi ve bağlı faturada maliyet kesinleştirme."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu
from database.satis_siparisi_service import decimal

IRSALIYE_GIRIS = "İRSALİYE GİRİŞ"
_QTY = Decimal("0.0001")
_COST = Decimal("0.0001")


def _q(deger, hane=_COST) -> Decimal:
    return Decimal(str(deger or 0)).quantize(hane)


def fiyat_bekliyor_mu(veri: dict) -> bool:
    """Boş fiyat ile gerçek sıfır fiyatı ayırır."""
    if veri.get("fiyat_bekleniyor") is True:
        return True
    if "birim_fiyat" not in veri and "birim_alis_fiyati" not in veri:
        return False
    fiyat = veri.get("birim_fiyat", veri.get("birim_alis_fiyati"))
    return fiyat in (None, "")


def satir_fiyati(veri: dict) -> tuple[Decimal, bool]:
    bekliyor = fiyat_bekliyor_mu(veri)
    if bekliyor:
        return Decimal("0"), True
    ham = veri.get("birim_fiyat", veri.get("birim_alis_fiyati", 0))
    return decimal(ham, "Birim fiyat", Decimal("0")), False


class AlisIrsaliyeStokService:
    @staticmethod
    def _fiziksel_kart(session, urun_kodu: str, hizmet: bool):
        if hizmet:
            return None
        kart = session.scalar(
            select(StokKarti).where(StokKarti.stok_kodu == (urun_kodu or "").strip())
        )
        if kart is None:
            raise ValueError(f"{urun_kodu} kodlu ürünün stok kartı yok.")
        tur = (getattr(kart, "kart_turu", None) or "").casefold()
        if "hizmet" in tur:
            return None
        return kart

    @staticmethod
    def _depo(session, irsaliye: AlisIrsaliyesi) -> Depo:
        ad = (getattr(irsaliye, "giris_depo", None) or "").strip() or "ANA DEPO"
        depo = session.scalar(select(Depo).where(Depo.ad == ad))
        if depo is None:
            raise ValueError(f"{ad} deposu bulunamadı.")
        return depo

    @staticmethod
    def _gecici_maliyet(satir: AlisIrsaliyesiSatiri, kart) -> Decimal:
        from database.alis_faturasi_service import AlisFaturasiService
        from database.stok_service import StokService

        if bool(getattr(satir, "fiyat_bekleniyor", False)):
            return Decimal("0")
        carpan = StokService.birim_carpani_kesin(kart, satir.birim or kart.birim or "Adet")
        net = AlisFaturasiService._net_birim_maliyet(
            Decimal(str(satir.birim_fiyat or 0)),
            Decimal(str(satir.iskonto_orani or 0)),
            Decimal(str(getattr(satir, "iskonto_orani_2", 0) or 0)),
            Decimal(str(getattr(satir, "iskonto_orani_3", 0) or 0)),
            satir.kdv_orani or 0,
            bool(getattr(satir, "fiyat_kdv_dahil", False)),
        )
        return (net / carpan).quantize(_COST)

    @staticmethod
    def girisleri_geri_al(session, irsaliye: AlisIrsaliyesi) -> None:
        """İrsaliye girişini miktar değiştirmeden geri alır. Tüketilmiş lot varsa durur."""
        from database.stok_service import StokService

        bagli = StokService.giris_lotu_bagli_hareketleri(
            session, irsaliye.irsaliye_no, hareket_turu=IRSALIYE_GIRIS
        )
        if bagli:
            ornek = "; ".join(
                f"{b.get('belge_no')} ({b.get('hareket_turu')}) "
                f"{Decimal(str(b.get('miktar') or 0)).normalize():f}"
                for b in bagli[:6]
            )
            raise ValueError(
                f"{irsaliye.irsaliye_no} irsaliyesinin stoğundan çıkış yapılmış. "
                f"Engel: {ornek}. "
                "Tüketilmiş miktar silinmez; önce ilgili çıkış belgesini düzeltin."
            )
        hareketler = session.scalars(
            select(StokHareketi).where(
                StokHareketi.belge_no == irsaliye.irsaliye_no,
                StokHareketi.hareket_turu == IRSALIYE_GIRIS,
            )
        ).all()
        for hareket in list(hareketler):
            if hareket.lot_id:
                lot = session.get(StokLotu, int(hareket.lot_id))
                if lot is not None:
                    from database.satis_lot_service import lot_silinebilir

                    if (Decimal(str(lot.kalan_miktar)) == Decimal(str(hareket.miktar))
                            and lot_silinebilir(session, lot.id)):
                        session.delete(lot)
                    else:
                        lot.kalan_miktar = Decimal(str(lot.kalan_miktar)) - Decimal(str(hareket.miktar))
            session.delete(hareket)
        session.flush()

    @staticmethod
    def stok_girisi_yaz(session, irsaliye: AlisIrsaliyesi) -> None:
        """Normal kayıt = fiili teslim. Aynı belge için önceki giriş varsa yazmaz."""
        from database.stok_service import StokService

        mevcut = session.scalar(
            select(StokHareketi.id).where(
                StokHareketi.belge_no == irsaliye.irsaliye_no,
                StokHareketi.hareket_turu == IRSALIYE_GIRIS,
            )
        )
        if mevcut is not None:
            return
        depo = None
        from database.models.cari import Cari

        cari = irsaliye.cari or session.get(Cari, irsaliye.cari_id)
        tedarikci = cari.unvan if cari is not None else ""
        for satir in irsaliye.satirlar:
            hizmet = bool(getattr(satir, "hizmet_satiri", False) or getattr(satir, "hizmet_id", None))
            kart = AlisIrsaliyeStokService._fiziksel_kart(session, satir.urun_kodu, hizmet)
            if kart is None:
                satir.stok_girildi = False
                satir.lot_girisi = None
                continue
            if depo is None:
                depo = AlisIrsaliyeStokService._depo(session, irsaliye)
            carpan = StokService.birim_carpani_kesin(kart, satir.birim or kart.birim or "Adet")
            miktar = (Decimal(str(satir.miktar)) * carpan).quantize(_QTY)
            maliyet = AlisIrsaliyeStokService._gecici_maliyet(satir, kart)
            lot_no = f"{irsaliye.irsaliye_no}-{int(satir.id)}"
            lot = StokLotu(
                stok_id=kart.id,
                depo_id=depo.id,
                lot_no=lot_no,
                tedarikci=tedarikci or None,
                giris_tarihi=irsaliye.irsaliye_tarihi,
                kalan_miktar=miktar,
                birim_maliyet=maliyet,
                maliyet_bekleniyor=bool(getattr(satir, "fiyat_bekleniyor", False)),
                gecici_birim_maliyet=maliyet,
                irsaliye_satiri_id=int(satir.id),
            )
            session.add(lot)
            session.flush()
            session.add(
                StokHareketi(
                    tarih=irsaliye.irsaliye_tarihi,
                    hareket_turu=IRSALIYE_GIRIS,
                    belge_no=irsaliye.irsaliye_no,
                    stok_id=kart.id,
                    depo_id=depo.id,
                    lot_id=lot.id,
                    miktar=miktar,
                    birim_maliyet=maliyet,
                    sube_id=getattr(irsaliye, "sube_id", None),
                )
            )
            satir.stok_girildi = True
            satir.lot_girisi = lot_no
            satir.maliyet_kesin = False
        if depo is not None and not (getattr(irsaliye, "giris_depo", None) or "").strip():
            irsaliye.giris_depo = depo.ad
        session.flush()

    @staticmethod
    def stok_deposu(session, irsaliye: AlisIrsaliyesi) -> str:
        """Başlık boşsa gerçek İRSALİYE GİRİŞ hareketinin deposunu döndürür."""
        ad = (getattr(irsaliye, "giris_depo", None) or "").strip()
        if ad:
            return ad
        depo_id = session.scalar(
            select(StokHareketi.depo_id).where(
                StokHareketi.belge_no == irsaliye.irsaliye_no,
                StokHareketi.hareket_turu == IRSALIYE_GIRIS,
            ).order_by(StokHareketi.id)
        )
        if not depo_id:
            return ""
        depo = session.get(Depo, int(depo_id))
        return (depo.ad if depo is not None else "") or ""

    @staticmethod
    def _lot_giris_hareketi(session, lot_id: int) -> StokHareketi | None:
        return session.scalar(
            select(StokHareketi)
            .where(
                StokHareketi.lot_id == int(lot_id),
                StokHareketi.hareket_turu == IRSALIYE_GIRIS,
            )
            .order_by(StokHareketi.id)
        )

    @staticmethod
    def _cikislar(session, lot_id: int) -> list[StokHareketi]:
        return list(
            session.scalars(
                select(StokHareketi)
                .where(
                    StokHareketi.lot_id == int(lot_id),
                    StokHareketi.hareket_turu != IRSALIYE_GIRIS,
                )
                .order_by(StokHareketi.tarih, StokHareketi.id)
            ).all()
        )

    @staticmethod
    def _satis_maliyetini_yenile(session, lot: StokLotu) -> None:
        from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri

        cikislar = AlisIrsaliyeStokService._cikislar(session, int(lot.id))
        belge_nolar = {h.belge_no for h in cikislar if h.belge_no}
        if not belge_nolar:
            return
        faturalar = session.scalars(
            select(SatisFaturasi).where(SatisFaturasi.fatura_no.in_(belge_nolar))
        ).all()
        for fatura in faturalar:
            for satir in fatura.satirlar:
                metin = satir.lot_cikisi or ""
                if lot.lot_no not in metin and (satir.lot_no or "") != lot.lot_no:
                    continue
                hareketler = session.scalars(
                    select(StokHareketi).where(
                        StokHareketi.belge_no == fatura.fatura_no,
                        StokHareketi.stok_id == lot.stok_id,
                        StokHareketi.hareket_turu.in_(("FATURA ÇIKIŞ", "İRSALİYE ÇIKIŞ")),
                    )
                ).all()
                miktar = sum((Decimal(str(h.miktar or 0)) for h in hareketler), Decimal("0"))
                if miktar <= 0:
                    continue
                toplam = sum(
                    (Decimal(str(h.miktar or 0)) * Decimal(str(h.birim_maliyet or 0)) for h in hareketler),
                    Decimal("0"),
                )
                satir.fifo_birim_maliyeti = (toplam / miktar).quantize(_COST)

    @staticmethod
    def _lot_maliyet_yaz(session, lot: StokLotu, maliyet: Decimal, bekleniyor: bool, fatura_satiri_id) -> None:
        lot.birim_maliyet = maliyet
        lot.maliyet_bekleniyor = bekleniyor
        lot.maliyet_fatura_satiri_id = fatura_satiri_id
        giris = AlisIrsaliyeStokService._lot_giris_hareketi(session, int(lot.id))
        if giris is not None:
            giris.birim_maliyet = maliyet
        for hareket in AlisIrsaliyeStokService._cikislar(session, int(lot.id)):
            hareket.birim_maliyet = maliyet
        AlisIrsaliyeStokService._satis_maliyetini_yenile(session, lot)

    @staticmethod
    def _cikis_payi_ayir(session, kaynak: StokLotu, hedef: StokLotu, miktar: Decimal) -> Decimal:
        """Kaynak lottaki çıkışların ilk ``miktar`` kadarını hedef lota taşır."""
        kalan = miktar
        for hareket in AlisIrsaliyeStokService._cikislar(session, int(kaynak.id)):
            if kalan <= 0:
                break
            hm = Decimal(str(hareket.miktar or 0))
            if hm <= 0:
                continue
            al = hm if hm <= kalan else kalan
            if al == hm:
                hareket.lot_id = hedef.id
            else:
                hareket.miktar = hm - al
                session.add(
                    StokHareketi(
                        tarih=hareket.tarih,
                        hareket_turu=hareket.hareket_turu,
                        belge_no=hareket.belge_no,
                        stok_id=hareket.stok_id,
                        depo_id=hareket.depo_id,
                        lot_id=hedef.id,
                        miktar=al,
                        birim_maliyet=hareket.birim_maliyet,
                        sube_id=hareket.sube_id,
                    )
                )
            kalan -= al
        return miktar - kalan

    @staticmethod
    def maliyeti_kesinlestir(session, irs_satir, fatura_satir, temel_miktar, temel_maliyet) -> str | None:
        """Bağlı irsaliye miktarının maliyetini faturadan kesinleştirir; miktar artmaz."""
        if not bool(getattr(irs_satir, "stok_girildi", False)):
            return None
        ihtiyac = _q(temel_miktar, _QTY)
        maliyet = _q(temel_maliyet)
        if ihtiyac <= 0:
            return getattr(irs_satir, "lot_girisi", None)
        onceki = list(
            session.scalars(
                select(StokLotu).where(StokLotu.maliyet_fatura_satiri_id == int(fatura_satir.id))
            ).all()
        )
        if onceki:
            return onceki[0].lot_no
        lotlar = list(
            session.scalars(
                select(StokLotu)
                .where(
                    StokLotu.irsaliye_satiri_id == int(irs_satir.id),
                    StokLotu.maliyet_fatura_satiri_id.is_(None),
                )
                .order_by(StokLotu.id)
            ).all()
        )
        son_lot = None
        for lot in lotlar:
            if ihtiyac <= 0:
                break
            giris = AlisIrsaliyeStokService._lot_giris_hareketi(session, int(lot.id))
            katman = Decimal(str(giris.miktar if giris is not None else lot.kalan_miktar or 0))
            if katman <= 0:
                continue
            al = katman if katman <= ihtiyac else ihtiyac
            if al == katman:
                AlisIrsaliyeStokService._lot_maliyet_yaz(
                    session, lot, maliyet, False, int(fatura_satir.id)
                )
                son_lot = lot
            else:
                yeni = StokLotu(
                    stok_id=lot.stok_id,
                    depo_id=lot.depo_id,
                    lot_no=f"{lot.lot_no}-F{int(fatura_satir.id)}",
                    tedarikci=lot.tedarikci,
                    giris_tarihi=lot.giris_tarihi,
                    kalan_miktar=Decimal("0"),
                    birim_maliyet=maliyet,
                    maliyet_bekleniyor=False,
                    gecici_birim_maliyet=lot.gecici_birim_maliyet,
                    irsaliye_satiri_id=lot.irsaliye_satiri_id,
                    maliyet_fatura_satiri_id=int(fatura_satir.id),
                    sahip_turu=lot.sahip_turu,
                    sahip_cari_id=lot.sahip_cari_id,
                )
                session.add(yeni)
                session.flush()
                tasinan_cikis = AlisIrsaliyeStokService._cikis_payi_ayir(session, lot, yeni, al)
                kalan_hedef = al - tasinan_cikis
                if kalan_hedef > 0:
                    lot.kalan_miktar = Decimal(str(lot.kalan_miktar)) - kalan_hedef
                    yeni.kalan_miktar = Decimal(str(yeni.kalan_miktar)) + kalan_hedef
                if giris is not None:
                    giris.miktar = Decimal(str(giris.miktar)) - al
                    session.add(
                        StokHareketi(
                            tarih=giris.tarih,
                            hareket_turu=IRSALIYE_GIRIS,
                            belge_no=giris.belge_no,
                            stok_id=giris.stok_id,
                            depo_id=giris.depo_id,
                            lot_id=yeni.id,
                            miktar=al,
                            birim_maliyet=maliyet,
                            sube_id=giris.sube_id,
                        )
                    )
                AlisIrsaliyeStokService._lot_maliyet_yaz(
                    session, yeni, maliyet, False, int(fatura_satir.id)
                )
                son_lot = yeni
            ihtiyac -= al
        if ihtiyac > Decimal("0.00005"):
            raise ValueError("Faturalanan miktar irsaliye stok girişini aşıyor.")
        irs_satir.maliyet_kesin = Decimal(str(irs_satir.faturalanan_miktar or 0)) >= Decimal(str(irs_satir.miktar or 0))
        session.flush()
        return son_lot.lot_no if son_lot is not None else getattr(irs_satir, "lot_girisi", None)

    @staticmethod
    def fatura_maliyetini_geri_al(session, fatura) -> None:
        """Fatura bağını ve maliyet kesinliğini çözer; fiziki stok miktarı kalır."""
        satir_idler = [int(s.id) for s in (fatura.satirlar or []) if getattr(s, "id", None)]
        if not satir_idler:
            return
        lotlar = list(
            session.scalars(
                select(StokLotu).where(StokLotu.maliyet_fatura_satiri_id.in_(satir_idler))
            ).all()
        )
        etkilenen_satirlar = set()
        for lot in lotlar:
            gecici = Decimal(str(lot.gecici_birim_maliyet or 0))
            kaynak = None
            if lot.irsaliye_satiri_id:
                kaynak = session.get(AlisIrsaliyesiSatiri, int(lot.irsaliye_satiri_id))
                etkilenen_satirlar.add(int(lot.irsaliye_satiri_id))
            bekleniyor = bool(getattr(kaynak, "fiyat_bekleniyor", False)) if kaynak is not None else False
            AlisIrsaliyeStokService._lot_maliyet_yaz(session, lot, gecici, bekleniyor, None)
        for sid in etkilenen_satirlar:
            kaynak = session.get(AlisIrsaliyesiSatiri, sid)
            if kaynak is not None:
                kaynak.maliyet_kesin = False
        session.flush()

    @staticmethod
    def fatura_satirlarini_kesinlestir(session, fatura) -> None:
        from database.stok_service import StokService

        for satir in fatura.satirlar or []:
            if not satir.irsaliye_satiri_id:
                continue
            if bool(getattr(satir, "hizmet_satiri", False) or getattr(satir, "hizmet_id", None)):
                continue
            kaynak = session.get(AlisIrsaliyesiSatiri, int(satir.irsaliye_satiri_id))
            if kaynak is None or not bool(getattr(kaynak, "stok_girildi", False)):
                continue
            kart = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == satir.urun_kodu))
            if kart is None:
                continue
            carpan = Decimal(str(getattr(satir, "birim_carpani", None) or 1))
            if carpan <= 0:
                carpan = StokService.birim_carpani_kesin(kart, satir.birim or kart.birim or "Adet")
            temel_miktar = (Decimal(str(satir.miktar)) * carpan).quantize(_QTY)
            stok_maliyeti = Decimal(str(getattr(satir, "tl_birim_fiyat", None) or satir.birim_fiyat or 0))
            temel_maliyet = (stok_maliyeti / carpan).quantize(_COST)
            lot_no = AlisIrsaliyeStokService.maliyeti_kesinlestir(
                session, kaynak, satir, temel_miktar, temel_maliyet
            )
            if lot_no:
                satir.lot_girisi = lot_no
                satir.fifo_birim_maliyeti = temel_maliyet
        session.flush()

    @staticmethod
    def eski_stoksuz_teslimler(session) -> list[dict]:
        """Faturalanmamış ve stok girişi olmayan eski fiili teslimleri listeler. Yazmaz."""
        irsaliyeler = session.scalars(
            select(AlisIrsaliyesi).where(AlisIrsaliyesi.durum != "İPTAL")
        ).all()
        sonuc = []
        for irs in irsaliyeler:
            giris = session.scalar(
                select(StokHareketi.id).where(
                    StokHareketi.belge_no == irs.irsaliye_no,
                    StokHareketi.hareket_turu.in_((IRSALIYE_GIRIS, "FATURA GİRİŞ")),
                )
            )
            for satir in irs.satirlar:
                if Decimal(str(satir.faturalanan_miktar or 0)) > 0:
                    continue
                if bool(getattr(satir, "stok_girildi", False)):
                    continue
                if giris is not None:
                    continue
                sonuc.append(
                    {
                        "irsaliye_no": irs.irsaliye_no,
                        "satir_id": int(satir.id),
                        "urun_kodu": satir.urun_kodu,
                        "miktar": str(satir.miktar),
                    }
                )
        return sonuc
