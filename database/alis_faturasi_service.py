from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.access import yazma_zorunlu
from database.finans_service import FinansService
from database.models.cari import Cari, SatisHareketi
from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
from database.models.alis_siparisi import AlisSiparisi, AlisSiparisiSatiri
from database.satis_siparisi_service import decimal
from database.doviz_service import DovizService
from database.models.stok import StokKarti
from database.stok_service import BagliAlisHatasi, StokService, birim_anahtari

FATURA_DURUMLARI = ("AÇIK", "KAPALI", "İPTAL")
ODEME_SEKILLERI = ("KASA ÖDEME", "GÖNDERİLEN HAVALE", "KREDİ KARTIYLA ÖDEME")


def alis_evrak_durumu(durum: str | None, onaylandi: bool | None) -> str:
    """Liste/rozet için evrak durumu: İPTAL > ONAYLI > ONAYSIZ (ödeme ayrı izlenir)."""
    if (durum or "").upper() == "İPTAL":
        return "İPTAL"
    return "ONAYLI" if onaylandi else "ONAYSIZ"


def _deger(satir, alan, varsayilan=None):
    if isinstance(satir, dict):
        return satir.get(alan, varsayilan)
    return getattr(satir, alan, varsayilan)


def _sayi(deger) -> Decimal | None:
    try:
        return Decimal(str(deger if deger not in (None, "") else 0).replace(",", "."))
    except Exception:
        return None


def onay_hatalari(
    *,
    cari,
    satirlar,
    fatura_tarihi,
    vade_tarihi,
    depo,
    para_birimi="TRY",
    kur=1,
) -> list[str]:
    """Onay öncesi kontrol; boş liste = onaylanabilir. UI ve servis aynı kuralları kullanır."""
    hatalar: list[str] = []
    if cari is None:
        hatalar.append("Tedarikçi seçilmemiş.")
    else:
        if not getattr(cari, "aktif", True):
            hatalar.append("Seçili tedarikçi kartı pasif.")
        from database.cari_service import CariService

        # Alış belgesinde tüm gerçek cari türleri seçilebilir; stok/ürün kartı değil.
        if not CariService.evrak_cari_mi(getattr(cari, "cari_turu", None)):
            hatalar.append("Seçili kart belge carisi değil (stok/ürün kartı seçilemez).")
    if not fatura_tarihi:
        hatalar.append("Fatura tarihi geçersiz.")
    elif fatura_tarihi > date.today():
        hatalar.append("Fatura tarihi gelecek bir tarih olamaz.")
    if not vade_tarihi:
        hatalar.append("Vade tarihi geçersiz.")
    elif fatura_tarihi and vade_tarihi < fatura_tarihi:
        hatalar.append("Vade tarihi fatura tarihinden önce olamaz.")
    if not (depo or "").strip():
        hatalar.append("Giriş deposu seçilmemiş.")
    pb = (para_birimi or "TRY").upper()
    if pb not in ("TRY", "TL"):
        k = _sayi(kur)
        if k is None or k <= 0:
            hatalar.append(f"{pb} faturası için geçerli bir kur girilmemiş.")
    if not satirlar:
        hatalar.append("Faturada ürün satırı yok.")
    for sira, s in enumerate(satirlar or [], start=1):
        kod = (_deger(s, "urun_kodu", "") or "").strip()
        ad = f"{sira}. satır" + (f" ({kod})" if kod else "")
        if not kod:
            hatalar.append(f"{ad}: ürün kodu boş.")
        miktar = _sayi(_deger(s, "miktar"))
        if miktar is None or miktar <= 0:
            hatalar.append(f"{ad}: miktar sıfırdan büyük olmalı.")
        if not (_deger(s, "birim", "") or "").strip():
            hatalar.append(f"{ad}: birim boş.")
        fiyat = _sayi(_deger(s, "birim_fiyat", _deger(s, "birim_alis_fiyati")))
        if fiyat is None or fiyat <= 0:
            hatalar.append(f"{ad}: birim fiyat sıfırdan büyük olmalı.")
        kdv = _sayi(_deger(s, "kdv_orani"))
        if kdv is None or kdv < 0 or kdv > 100:
            hatalar.append(f"{ad}: KDV oranı geçersiz.")
        for alan in ("iskonto_orani", "iskonto_orani_2", "iskonto_orani_3"):
            isk = _sayi(_deger(s, alan, 0))
            if isk is None or isk < 0 or isk > 100:
                hatalar.append(f"{ad}: iskonto oranı 0–100 arasında olmalı.")
                break
    return hatalar


class MukerrerTedarikciFaturaHatasi(ValueError):
    def __init__(self, mesaj: str, fatura_id: int, fatura_no: str):
        super().__init__(mesaj)
        self.fatura_id = fatura_id
        self.fatura_no = fatura_no


from database.fatura_no_service import kayit_korumasi as _fatura_no_kayit_korumasi

class AlisFaturasiService:
    _sema_hazir_bag = None

    @staticmethod
    def _schema_hazirla() -> None:
        """Alış satır şeması (konsinye kolonu vb.) — eksik ALTER sessiz uygulanır.

        Başarıyla tamamlanan denetim aynı PostgreSQL bağlantısında tekrarlanmaz.
        """
        from database.database import engine

        if engine is not None and AlisFaturasiService._sema_hazir_bag is engine:
            return
        tamam = True
        try:
            from database.fiyat_esas_service import semayi_hazirla

            semayi_hazirla()
        except Exception:
            tamam = False
        try:
            from database.konsinye_service import KonsinyeService

            KonsinyeService.ensure_schema()
        except Exception:
            tamam = False
        try:
            from database.database import alis_irsaliye_schemasini_guncelle

            alis_irsaliye_schemasini_guncelle()
        except Exception:
            tamam = False
        try:
            from database.alis_fatura_kimlik import indeks_dene, sistem_indeks_dene

            indeks_dene(engine)
            sistem_indeks_dene(engine, "alis_faturalari")
        except Exception:
            tamam = False
        if tamam and engine is not None and engine.dialect.name == "postgresql":
            AlisFaturasiService._sema_hazir_bag = engine

    @staticmethod
    def mukerrer_tedarikci_faturasi(
        session, cari_id, tedarikci_fatura_no, haric_id=None, kaynak_kimlik=None
    ):
        """Aynı yasal tedarikçinin aynı belge numarası veya aynı kaynak kimliği."""
        from database.alis_fatura_kimlik import bul

        return bul(session, cari_id, tedarikci_fatura_no, haric_id, kaynak_kimlik)

    @staticmethod
    def mukerrer_kontrol(cari_id, tedarikci_fatura_no, haric_id=None, kaynak_kimlik=None):
        with get_session() as session:
            mevcut = AlisFaturasiService.mukerrer_tedarikci_faturasi(
                session, cari_id, tedarikci_fatura_no, haric_id, kaynak_kimlik
            )
            return (int(mevcut.id), mevcut.fatura_no) if mevcut else None

    @staticmethod
    def _mukerrer_engelle(session, cari_id, tedarikci_fatura_no, haric_id=None, kaynak_kimlik=None):
        from database.alis_fatura_kimlik import hata

        mevcut = AlisFaturasiService.mukerrer_tedarikci_faturasi(
            session, cari_id, tedarikci_fatura_no, haric_id, kaynak_kimlik
        )
        if mevcut is not None:
            raise hata(mevcut)

    @staticmethod
    def aktif_tedarikcileri():
        from database.alis_siparisi_service import AlisSiparisiService
        return AlisSiparisiService.aktif_tedarikcileri()

    @staticmethod
    def urun_alis_hareketleri(urun_kodu: str) -> list[dict[str, Any]]:
        """Ürün alış fatura satırları (yeniden eskiye)."""
        urun_kodu = (urun_kodu or "").strip()
        if not urun_kodu:
            return []
        AlisFaturasiService._schema_hazirla()
        with get_session() as session:
            satirlar = session.scalars(
                select(AlisFaturasiSatiri)
                .join(AlisFaturasi)
                .where(
                    AlisFaturasi.durum != "İPTAL",
                    AlisFaturasiSatiri.urun_kodu == urun_kodu,
                )
                .options(
                    selectinload(AlisFaturasiSatiri.fatura).selectinload(AlisFaturasi.cari),
                )
                .order_by(AlisFaturasi.fatura_tarihi.desc(), AlisFaturasiSatiri.id.desc())
            ).all()
            kayitlar = []
            for satir in satirlar:
                fiyat = Decimal(str(satir.birim_fiyat or 0))
                net = AlisFaturasiService._net_birim_maliyet(
                    fiyat,
                    Decimal(str(satir.iskonto_orani or 0)),
                    getattr(satir, "iskonto_orani_2", 0) or 0,
                    getattr(satir, "iskonto_orani_3", 0) or 0,
                    getattr(satir, "kdv_orani", 0) or 0,
                    getattr(satir, "fiyat_kdv_dahil", False),
                )
                cari = satir.fatura.cari if satir.fatura else None
                kayitlar.append({
                    "tarih": satir.fatura.fatura_tarihi if satir.fatura else None,
                    "belge_no": satir.fatura.fatura_no if satir.fatura else "",
                    "islem_saati": satir.fatura.islem_saati if satir.fatura else None,
                    "fatura_id": satir.fatura.id if satir.fatura else None,
                    "satir_id": satir.id,
                    "tedarikci": f"{cari.cari_kodu} - {cari.unvan}" if cari else "",
                    "miktar": Decimal(str(satir.miktar or 0)),
                    "birim": satir.birim or "",
                    "net_fiyat": net,
                })
            return kayitlar

    @staticmethod
    def listele() -> list[dict[str, Any]]:
        AlisFaturasiService._schema_hazirla()
        with get_session() as session:
            faturalar = session.scalars(
                select(AlisFaturasi)
                .options(
                    selectinload(AlisFaturasi.cari),
                    selectinload(AlisFaturasi.satirlar),
                    selectinload(AlisFaturasi.siparis),
                    selectinload(AlisFaturasi.irsaliye),
                )
                .order_by(AlisFaturasi.id.desc())
            ).all()
            return [{"fatura": f, **AlisFaturasiService.toplam(f.satirlar)} for f in faturalar]

    @staticmethod
    def listele_ozet(tarih_bas=None, tarih_bit=None) -> list[dict[str, Any]]:
        """Liste penceresi için hızlı özet (satır yüklemez)."""
        from sqlalchemy.orm import joinedload

        with get_session() as session:
            statement = (
                select(AlisFaturasi)
                .options(joinedload(AlisFaturasi.cari))
                .order_by(AlisFaturasi.fatura_tarihi.desc(), AlisFaturasi.id.desc())
            )
            # Soft-delete varsa hariç tut
            if hasattr(AlisFaturasi, "is_deleted"):
                from sqlalchemy import or_

                statement = statement.where(
                    or_(AlisFaturasi.is_deleted.is_(False), AlisFaturasi.is_deleted.is_(None))
                )
            if tarih_bas is not None:
                statement = statement.where(AlisFaturasi.fatura_tarihi >= tarih_bas)
            if tarih_bit is not None:
                statement = statement.where(AlisFaturasi.fatura_tarihi <= tarih_bit)
            faturalar = list(session.scalars(statement).unique().all())
            from database.acik_kalem_service import odeme_durumu

            acik_map: dict[tuple[int, str], Decimal] = {}
            nolar = [f.fatura_no for f in faturalar if f.fatura_no]
            for i in range(0, len(nolar), 500):
                for cid, bno, kalan in session.execute(
                    select(
                        SatisHareketi.cari_id, SatisHareketi.belge_no, SatisHareketi.kalan_acik_tutar
                    ).where(
                        SatisHareketi.belge_no.in_(nolar[i:i + 500]),
                        SatisHareketi.satis_tutari != 0,
                    )
                ).all():
                    # Alış yönü negatif kalan; UI/açık map mutlak
                    acik_map[(int(cid), bno)] = abs(Decimal(str(kalan or 0)))
            sonuc = []
            for f in faturalar:
                genel = Decimal(str(getattr(f, "tl_genel_toplam", 0) or 0))
                cari = f.cari
                iptal = (f.durum or "") == "İPTAL"
                anahtar = (int(f.cari_id), f.fatura_no)
                if iptal:
                    acik = Decimal("0")
                elif anahtar in acik_map:
                    acik = max(Decimal("0"), acik_map[anahtar])
                else:
                    acik = max(Decimal("0"), genel - Decimal(str(f.odeme_tutari or 0)))
                kapanan = Decimal("0") if iptal else max(Decimal("0"), genel - acik)
                sonuc.append({
                    "kapanan_tutar": kapanan,
                    "acik_tutar": acik,
                    "odeme_durumu": "" if iptal else odeme_durumu(genel, kapanan),
                    "id": f.id,
                    "fatura_no": f.fatura_no or "",
                    "tedarikci_fatura_no": getattr(f, "tedarikci_fatura_no", None) or "",
                    "fatura_tarihi": f.fatura_tarihi,
                    "cari_kodu": (cari.cari_kodu if cari else "") or "",
                    "cari_ad": (cari.unvan if cari else "") or "",
                    "vergi_no": (getattr(cari, "vergi_no", None) or "") if cari else "",
                    "durum": f.durum or "",
                    "onaylandi": bool(getattr(f, "onaylandi", False)),
                    "evrak_durumu": alis_evrak_durumu(f.durum, getattr(f, "onaylandi", False)),
                    "genel_toplam": genel,
                    "matrah": Decimal(str(getattr(f, "tl_matrah", 0) or 0)),
                    "kdv": Decimal(str(getattr(f, "tl_kdv", 0) or 0)),
                    "para_birimi": (getattr(f, "para_birimi", None) or "TRY"),
                    "olusturma_tarihi": getattr(f, "olusturma_tarihi", None),
                    "created_by_full_name": getattr(f, "created_by_full_name", None),
                    "document_type": "PURCHASE_INVOICE",
                })
            return sonuc

    @staticmethod
    def tedarikci_evraklari(cari_id: int) -> dict[str, list[dict[str, Any]]]:
        """Tedarikçi kartı için: faturalanmamış irsaliyeler, alış faturaları, alış iadeleri."""
        from database.alis_iade_faturasi_service import AlisIadeFaturasiService
        from database.models.alis_iade_faturasi import AlisIadeFaturasi

        with get_session() as session:
            irsaliyeler = session.scalars(
                select(AlisIrsaliyesi)
                .where(
                    AlisIrsaliyesi.cari_id == int(cari_id),
                    AlisIrsaliyesi.durum.in_(("AÇIK", "KISMİ FATURALANDI")),
                )
                .options(selectinload(AlisIrsaliyesi.satirlar), selectinload(AlisIrsaliyesi.siparis))
                .order_by(AlisIrsaliyesi.irsaliye_tarihi.desc(), AlisIrsaliyesi.id.desc())
            ).all()
            faturalar = session.scalars(
                select(AlisFaturasi)
                .where(AlisFaturasi.cari_id == int(cari_id))
                .options(selectinload(AlisFaturasi.siparis), selectinload(AlisFaturasi.irsaliye))
                .order_by(AlisFaturasi.fatura_tarihi.desc(), AlisFaturasi.id.desc())
            ).all()
            iadeler = session.scalars(
                select(AlisIadeFaturasi)
                .where(AlisIadeFaturasi.cari_id == int(cari_id))
                .options(selectinload(AlisIadeFaturasi.satirlar))
                .order_by(AlisIadeFaturasi.iade_tarihi.desc(), AlisIadeFaturasi.id.desc())
            ).all()
            from database.models.alis_siparisi import AlisSiparisi

            siparisler = session.scalars(
                select(AlisSiparisi)
                .where(AlisSiparisi.cari_id == int(cari_id))
                .options(selectinload(AlisSiparisi.satirlar))
                .order_by(AlisSiparisi.siparis_tarihi.desc(), AlisSiparisi.id.desc())
            ).all()
            try:
                from database.satin_alma_talep_service import SatinAlmaTalepService

                talepler = SatinAlmaTalepService.tedarikci_talepleri(int(cari_id))
            except Exception:  # noqa: BLE001
                talepler = []
            from database.alis_siparis_aktarim_service import teslim_kullanimlari

            kullanim = teslim_kullanimlari(session, [x for s in siparisler for x in s.satirlar])
            return {
                "siparis": [
                    {
                        "id": s.id,
                        "no": s.siparis_no,
                        "tarih": s.siparis_tarihi,
                        "termin": s.termin_tarihi,
                        "satir": len(s.satirlar),
                        "acik_satir": sum(
                            1 for x in s.satirlar
                            if x.miktar > kullanim[int(x.id)]
                        ),
                        "durum": s.durum,
                    }
                    for s in siparisler
                ],
                "talep": [
                    {
                        "id": t["id"],
                        "no": t["talep_no"],
                        "tarih": t["tarih"],
                        "termin": t["ihtiyac_tarihi"],
                        "isteyen": t["isteyen"],
                        "durum": t["durum"],
                    }
                    for t in talepler
                ],
                "irsaliye": [
                    {
                        "id": i.id,
                        "no": i.irsaliye_no,
                        "tarih": i.irsaliye_tarihi,
                        "siparis": i.siparis.siparis_no if i.siparis else "",
                        "miktar": sum((s.miktar for s in i.satirlar), Decimal("0")),
                        "kalan": sum((s.miktar - s.faturalanan_miktar for s in i.satirlar), Decimal("0")),
                        "durum": i.durum,
                    }
                    for i in irsaliyeler
                ],
                "fatura": [
                    {
                        "id": f.id,
                        "no": f.fatura_no,
                        "ted_no": f.tedarikci_fatura_no or "",
                        "tarih": f.fatura_tarihi,
                        "siparis": f.siparis.siparis_no if f.siparis else "",
                        "irsaliye": f.irsaliye.irsaliye_no if f.irsaliye else "",
                        "genel": Decimal(str(f.tl_genel_toplam or 0)),
                        "durum": f.durum,
                    }
                    for f in faturalar
                ],
                "iade": [
                    {
                        "id": i.id,
                        "no": i.iade_no,
                        "tarih": i.iade_tarihi,
                        "genel": AlisIadeFaturasiService.toplam(i.satirlar)["genel_toplam"],
                        "durum": i.durum,
                    }
                    for i in iadeler
                ],
            }

    @staticmethod
    def getir(fatura_id):
        AlisFaturasiService._schema_hazirla()
        with get_session() as session:
            return session.scalar(
                select(AlisFaturasi)
                .options(
                    selectinload(AlisFaturasi.cari),
                    selectinload(AlisFaturasi.siparis),
                    selectinload(AlisFaturasi.irsaliye),
                    selectinload(AlisFaturasi.satirlar),
                )
                .where(AlisFaturasi.id == fatura_id)
            )

    @staticmethod
    def acik_siparisler():
        with get_session() as session:
            return list(
                session.scalars(
                    select(AlisSiparisi)
                    .where(AlisSiparisi.durum.notin_(("İPTAL", "TASLAK")))
                    .options(selectinload(AlisSiparisi.cari), selectinload(AlisSiparisi.satirlar))
                    .order_by(AlisSiparisi.id.desc())
                ).all()
            )

    @staticmethod
    def acik_irsaliyeler(cari_id: int | None = None):
        with get_session() as session:
            q = (
                select(AlisIrsaliyesi)
                .where(AlisIrsaliyesi.durum.in_(("AÇIK", "KISMİ FATURALANDI")))
                .options(
                    selectinload(AlisIrsaliyesi.cari),
                    selectinload(AlisIrsaliyesi.satirlar),
                    selectinload(AlisIrsaliyesi.siparis),
                )
                .order_by(AlisIrsaliyesi.id.desc())
            )
            if cari_id is not None:
                q = q.where(AlisIrsaliyesi.cari_id == int(cari_id))
            return list(session.scalars(q).all())

    @staticmethod
    def _net_birim_maliyet(
        birim_fiyat: Decimal, iskonto_orani: Decimal, iskonto2=0, iskonto3=0, kdv_orani=0, fiyat_kdv_dahil=False
    ) -> Decimal:
        """İskonto sonrası (KDV öncesi) birim maliyet — üç kademeli."""
        from database.fiyat_esas_service import haric_birim_fiyat
        from database.iskonto_hesap_service import iskonto_carpani

        haric = haric_birim_fiyat(birim_fiyat, kdv_orani, bool(fiyat_kdv_dahil))
        return Decimal(str(haric or 0)) * iskonto_carpani(
            iskonto_orani, iskonto2, iskonto3
        )

    @staticmethod
    @_fatura_no_kayit_korumasi("alis")
    def kaydet(veriler, satir_verileri, fatura_id=None):
        AlisFaturasiService._schema_hazirla()
        yazma_zorunlu("alis_fatura_duzenleme", "alis_duzenleme", "yeni_kayit")
        tarih, vade = veriler["fatura_tarihi"], veriler["vade_tarihi"]
        if tarih > date.today():
            raise ValueError("Fatura tarihi gelecek bir tarih olamaz.")
        if vade < tarih:
            raise ValueError("Vade tarihi fatura tarihinden önce olamaz.")
        if not satir_verileri:
            raise ValueError("En az bir fatura satırı ekleyin.")
        if not fatura_id and veriler.get("cari_id"):
            from database.stok_sayim_donusum_service import sayim_cari_korumasi

            with get_session() as _koruma:
                sayim_cari_korumasi(_koruma, veriler.get("cari_id"), islem="alış faturası")
        beklenen_versiyon = veriler.get("row_version")
        from database import konsinye_satis_service as kss

        kss.kayit_oncesi_sema(satir_verileri)
        if fatura_id:
            from database.masraf_dagitim_service import MasrafDagitimService

            from database import fatura_duzeltme_service as fds
            from database.fatura_cari_tasima_service import kayit_oncesi

            with get_session() as _tasima:
                _f = _tasima.get(AlisFaturasi, int(fatura_id))
                kss.cari_degisikligi_denetle(_tasima, "ALIS", _f, veriler)
                if (
                    _f is not None
                    and veriler.get("cari_id")
                    and int(_f.cari_id or 0) != int(veriler["cari_id"])
                ):
                    from database.fatura_cari_tasima_service import yalniz_cari_degisti

                    if not getattr(_f, "onaylandi", False) and yalniz_cari_degisti(_f, veriler, satir_verileri):
                        if kayit_oncesi(_tasima, "alis_faturasi", _f, veriler, satir_verileri):
                            _tasinan_id = int(_f.id)
                        else:
                            _tasinan_id = None
                    else:
                        _tasinan_id = None
                else:
                    _tasinan_id = None
            if _tasinan_id is not None:
                return AlisFaturasiService.getir(_tasinan_id)
            duzeltilen = fds.alis_duzelt(int(fatura_id), veriler, satir_verileri)
            if duzeltilen is not None:
                return duzeltilen
            MasrafDagitimService.kilit_kontrol(alis_fatura_id=int(fatura_id))
        from database import alis_siparis_aktarim_service as akt

        istek = None if fatura_id else veriler.get("aktarim_istegi")
        if istek:
            akt.sema_hazirla()
        yeni_ss, yeni_iss = akt.satir_kaynaklari(satir_verileri)
        with get_session() as session:
            eski_ss: set[int] = set()
            eski_iss: set[int] = set()
            eski_baslik = (None, None)
            if fatura_id:
                fatura = session.get(AlisFaturasi, fatura_id)
                if not fatura:
                    raise ValueError("Fatura bulunamadı.")
                eski_ss, eski_iss = akt.satir_kaynaklari(fatura.satirlar)
                eski_baslik = (fatura.siparis_id, fatura.irsaliye_id)
                akt.kaynaklari_kilitle(session, eski_ss | yeni_ss, eski_iss | yeni_iss,
                                       siparisler=[fatura.siparis_id, veriler.get("siparis_id")],
                                       irsaliyeler=[fatura.irsaliye_id, veriler.get("irsaliye_id")])
                if (eski_ss or eski_iss or any(eski_baslik)) and session.get_bind().dialect.name == "postgresql":
                    session.refresh(fatura)
                if fatura.durum == "İPTAL":
                    raise ValueError("İptal edilmiş fatura düzenlenemez.")
                if getattr(fatura, "onaylandi", False):
                    raise ValueError(
                        "Onaylı alış faturası değiştirilemez. Değişiklik için önce onayı kaldırın."
                    )
                mevcut_v = int(getattr(fatura, "row_version", 1) or 1)
                if beklenen_versiyon is not None and int(beklenen_versiyon) != mevcut_v:
                    raise ValueError(
                        "Bu fatura başka bir kullanıcı tarafından değiştirilmiş. "
                        "Listeyi yenileyip tekrar açın."
                    )
                from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService
                from database.fatura_cari_tasima_service import kayit_oncesi

                kayit_oncesi(session, "alis_faturasi", fatura, veriler, satir_verileri)
                AlisIrsaliyeStokService.fatura_maliyetini_geri_al(session, fatura)
                AlisFaturasiService._baglantilari_geri_al(session, fatura.satirlar)
                StokService.fatura_girislerini_geri_al(session, fatura.fatura_no)
                FinansService.fatura_odemesini_geri_al(session, fatura.fatura_no)
                MasrafDagitimService.bagli_taslaklari_iptal(
                    session, alis_fatura_id=int(fatura.id),
                    neden=f"Alış faturası {fatura.fatura_no} düzenlendi; satırları yeniden oluşturuldu.",
                )
                fatura.satirlar.clear()
                fatura.row_version = mevcut_v + 1
            else:
                akt.kaynaklari_kilitle(session, yeni_ss, yeni_iss, siparisler=[veriler.get("siparis_id")],
                                       irsaliyeler=[veriler.get("irsaliye_id")])
                akt.istek_kontrol(session, istek)
                from database.fatura_no_service import yeni_numara_hazirla

                fatura = AlisFaturasi(
                    fatura_no=yeni_numara_hazirla(session, "alis", veriler),
                    row_version=1,
                )
                session.add(fatura)
            fatura.fatura_tarihi, fatura.vade_tarihi = tarih, vade
            fatura.vade_gunu = (vade - tarih).days
            gelis = veriler.get("gelis_tarihi")
            fatura.gelis_tarihi = gelis if isinstance(gelis, date) else None
            from database.islem_saati import belgeye_saat_yaz

            belgeye_saat_yaz(session, fatura, tarih=tarih, veriler=veriler)
            for alan in ("cari_id", "siparis_id", "irsaliye_id", "depo", "odeme_sekli", "odeme_hesabi", "aciklama", "dokuman_yolu"):
                setattr(fatura, alan, veriler.get(alan) or (("ANA DEPO" if alan == "depo" else None)))
            fatura.cari_id = int(veriler["cari_id"])
            ted_no = (veriler.get("tedarikci_fatura_no") or "").strip() or None
            kaynak = (veriler.get("kaynak_kimlik") or "").strip() or None
            AlisFaturasiService._mukerrer_engelle(
                session, fatura.cari_id, ted_no, fatura_id, kaynak
            )
            from database.sube_service import SubeService

            fatura.sube_id = SubeService.transaction_subesi(session, veriler.get("sube_id"))
            fatura.odeme_tutari = decimal(veriler.get("odeme_tutari", 0), "Ödeme", Decimal("0"))
            if fatura.odeme_tutari > 0 and not (fatura.odeme_hesabi or "").strip():
                raise ValueError(
                    "Ödeme için kasa/banka hesabı seçin. "
                    "Ödeme yoksa ödeme tutarını boş bırakın."
                )
            if fatura.odeme_tutari <= 0:
                fatura.odeme_tutari = Decimal("0")
                fatura.odeme_sekli = None
                fatura.odeme_hesabi = None
            pb = (veriler.get("para_birimi") or "TRY").upper()
            kur = decimal(veriler.get("kur", 1), "Kur", Decimal("0.000001"))
            fatura.para_birimi = pb
            fatura.kur = kur
            fatura.kur_tarihi = veriler.get("kur_tarihi")
            fatura.kur_turu = veriler.get("kur_turu") or "forex_selling"
            fatura.kur_kaynagi = veriler.get("kur_kaynagi") or "TCMB"
            fatura.kur_sabitlendi = bool(veriler.get("kur_sabitlendi", pb != "TRY"))

            cari = session.get(Cari, fatura.cari_id)
            tedarikci_adi = cari.unvan if cari else ""
            # Aktarım taslağı: stok/cari/finans yazılmaz; kullanıcı Onayla ile tamamlar.
            # Normal alış kaydı (varsayılan) stok girişini kaydet anında üretir.
            hareket_yaz = bool(veriler.get("hareket_yaz", True))
            if fatura_id is not None:
                hareket_yaz = True

            for veri in satir_verileri:
                miktar = decimal(veri["miktar"], "Miktar", Decimal("0.0001"))
                kart = session.scalar(
                    select(StokKarti)
                    .where(StokKarti.stok_kodu == veri["urun_kodu"].strip())
                    .options(selectinload(StokKarti.birimler))
                )
                if kart is None and (veri.get("hizmet_satiri") or veri.get("hizmet_id")):
                    carpan = Decimal("1")
                elif kart is None:
                    raise ValueError(f"{veri['urun_kodu'].strip()} kodlu ürünün stok kartı yok.")
                else:
                    carpan = StokService.birim_carpani_kesin(kart, veri.get("birim") or kart.birim or "Adet")
                birim_fiyat_doviz = decimal(
                    veri.get("birim_fiyat_doviz") or veri.get("birim_fiyat", 0),
                    "Birim fiyat",
                    Decimal("0"),
                )
                if pb != "TRY" and birim_fiyat_doviz > 0:
                    birim_fiyat = DovizService.dovizden_tle(birim_fiyat_doviz, kur, Decimal("0.0001"))
                else:
                    birim_fiyat = decimal(veri["birim_fiyat"], "Birim fiyat", Decimal("0"))
                    birim_fiyat_doviz = Decimal("0")
                iskonto_orani = decimal(veri.get("iskonto_orani", 0), "İskonto", Decimal("0"))
                iskonto_orani_2 = decimal(veri.get("iskonto_orani_2", 0), "İskonto 2", Decimal("0"))
                iskonto_orani_3 = decimal(veri.get("iskonto_orani_3", 0), "İskonto 3", Decimal("0"))
                irs_id, sip_id = veri.get("irsaliye_satiri_id"), veri.get("siparis_satiri_id")
                bagli = (session.get(AlisIrsaliyesiSatiri, int(irs_id)) if irs_id
                         else session.get(AlisSiparisiSatiri, int(sip_id)) if sip_id else None)
                if bagli is not None:
                    kaynak_birim = (bagli.birim or "Adet").strip() or "Adet"
                    if birim_anahtari(veri.get("birim") or "Adet") != birim_anahtari(kaynak_birim):
                        kaynaktan, belge = ("irsaliyeden", "irsaliye") if irs_id else ("siparişten", "sipariş")
                        raise ValueError(
                            f"{veri.get('urun_kodu')}: {kaynaktan} aktarılan satırın birimi "
                            f"{belge} birimiyle aynı olmalıdır ({kaynak_birim})."
                        )
                if irs_id:
                    kaynak = session.get(AlisIrsaliyesiSatiri, int(irs_id))
                    if not kaynak or miktar > kaynak.miktar - kaynak.faturalanan_miktar:
                        raise ValueError("Fatura miktarı irsaliyenin kalan miktarından büyük olamaz.")
                    akt.irsaliye_satiri_dogrula(session, kaynak, cari_id=fatura.cari_id, urun_kodu=veri["urun_kodu"],
                                                yeni_bag=int(irs_id) not in eski_iss)
                    if not fatura.irsaliye_id:
                        fatura.irsaliye_id = kaynak.irsaliye_id
                    kaynak.faturalanan_miktar += miktar
                    kaynak.fatura_belge_baglantisi = fatura.fatura_no
                    if kaynak.siparis_satiri_id:
                        siparis_satiri = session.get(AlisSiparisiSatiri, kaynak.siparis_satiri_id)
                        if siparis_satiri:
                            if not fatura.siparis_id:
                                fatura.siparis_id = siparis_satiri.siparis_id
                            if miktar > siparis_satiri.miktar - siparis_satiri.faturalanan_miktar:
                                raise ValueError("Fatura miktarı siparişin kalan miktarından büyük olamaz.")
                            siparis_satiri.faturalanan_miktar += miktar
                            siparis_satiri.fatura_belge_baglantisi = fatura.fatura_no
                        sip_id = kaynak.siparis_satiri_id
                elif sip_id:
                    kaynak = session.get(AlisSiparisiSatiri, int(sip_id))
                    if kaynak is not None:
                        akt.siparis_satiri_dogrula(session, kaynak, cari_id=fatura.cari_id, urun_kodu=veri["urun_kodu"],
                                                   yeni_bag=int(sip_id) not in eski_ss, hedef="faturaya")
                    if not kaynak or miktar > kaynak.miktar - kaynak.faturalanan_miktar:
                        raise ValueError("Fatura miktarı siparişin kalan miktarından büyük olamaz.")
                    akt.teslim_siniri(session, kaynak, miktar, "fatura")
                    if not fatura.siparis_id:
                        fatura.siparis_id = kaynak.siparis_id
                    kaynak.faturalanan_miktar += miktar
                    kaynak.fatura_belge_baglantisi = fatura.fatura_no

                birim_maliyet = AlisFaturasiService._net_birim_maliyet(
                    birim_fiyat,
                    iskonto_orani,
                    iskonto_orani_2,
                    iskonto_orani_3,
                    veri.get("kdv_orani", 0),
                    veri.get("fiyat_kdv_dahil", False),
                )
                # Stok kartı ALIŞ FİYATI: flush sonrası merkezi alis_stok_fiyat_service
                stok_maliyeti = birim_maliyet
                if veri.get("fifo_birim_maliyeti") not in (None, "", 0, "0"):
                    stok_maliyeti = decimal(veri["fifo_birim_maliyeti"], "FIFO maliyet", Decimal("0"))

                # Stok ve FIFO lotu temel birimde: 2 Koli (×12) → 24 Adet, maliyet koli fiyatı / 12
                temel_maliyet = (stok_maliyeti / carpan).quantize(Decimal("0.0001"))
                konsinye_sid = veri.get("konsinye_teslim_satiri_id")
                # Hizmet satırı / konsinye: stok girişi yok
                hizmet_sat = bool(veri.get("hizmet_satiri") or veri.get("hizmet_id"))
                irsaliye_stoklu = False
                if irs_id:
                    irs_kaynak = session.get(AlisIrsaliyesiSatiri, int(irs_id))
                    irsaliye_stoklu = bool(irs_kaynak is not None and getattr(irs_kaynak, "stok_girildi", False))
                if hareket_yaz and not konsinye_sid and not hizmet_sat and not irsaliye_stoklu:
                    stok_girisi = StokService.fatura_girisi(
                        session,
                        fatura.fatura_no,
                        tarih,
                        veri["urun_kodu"].strip(),
                        fatura.depo,
                        (miktar * carpan).quantize(Decimal("0.0001")),
                        temel_maliyet,
                        tedarikci=tedarikci_adi,
                        lot_no=veri.get("lot_no") or "",
                    )
                    # Stok kartı ALIŞ FİYATI: flush sonrası merkezi servis (kaynak + en güncel kural)
                    lot_girisi = stok_girisi["lot_girisi"]
                    fifo_maliyet = stok_girisi["birim_maliyet"]
                elif irsaliye_stoklu and not konsinye_sid and not hizmet_sat:
                    lot_girisi = (getattr(irs_kaynak, "lot_girisi", None) or veri.get("lot_no") or "").strip() or None
                    fifo_maliyet = temel_maliyet
                elif konsinye_sid:
                    lot_girisi = "Konsinye kesin alım"
                    fifo_maliyet = temel_maliyet
                else:
                    lot_girisi = (veri.get("lot_no") or "").strip() or None
                    fifo_maliyet = temel_maliyet
                fatura.satirlar.append(
                    AlisFaturasiSatiri(
                        siparis_satiri_id=sip_id,
                        irsaliye_satiri_id=irs_id,
                        konsinye_teslim_satiri_id=int(konsinye_sid) if konsinye_sid else None,
                        urun_kodu=veri["urun_kodu"].strip(),
                        urun_adi=veri["urun_adi"].strip(),
                        barkod=veri.get("barkod") or None,
                        aciklama=veri.get("aciklama") or None,
                        lot_no=veri.get("lot_no") or None,
                        lot_girisi=lot_girisi,
                        miktar=miktar,
                        birim=veri.get("birim") or "Adet",
                        birim_fiyat=birim_fiyat,
                        iskonto_orani=iskonto_orani,
                        iskonto_orani_2=iskonto_orani_2,
                        iskonto_orani_3=iskonto_orani_3,
                        kdv_orani=decimal(veri.get("kdv_orani", 0), "KDV", Decimal("0")),
                        fiyat_kdv_dahil=bool(veri.get("fiyat_kdv_dahil")),
                        fifo_birim_maliyeti=fifo_maliyet,
                        birim_carpani=carpan,
                        birim_fiyat_doviz=birim_fiyat_doviz,
                        tl_birim_fiyat=stok_maliyeti,
                        tl_tutar=(miktar * stok_maliyeti).quantize(Decimal("0.01")),
                        # Anlam: Fiyatlara Dağıt kilidi (satışla aynı). Kaynakta yok → False (açık).
                        dagitima_kapali=bool(veri.get("dagitima_kapali") or False),
                        hizmet_id=(
                            int(veri["hizmet_id"])
                            if veri.get("hizmet_id") not in (None, "")
                            else None
                        ),
                        hizmet_satiri=hizmet_sat,
                    )
                )

            toplam_dict = AlisFaturasiService.toplam(fatura.satirlar)
            satir_genel = toplam_dict["genel_toplam"]
            fatura.tl_matrah = toplam_dict["ara_toplam"] - toplam_dict["iskonto"]
            fatura.tl_kdv = toplam_dict["kdv"]
            fatura.tl_brut_toplam = satir_genel
            fatura.tl_genel_toplam = satir_genel
            if hasattr(fatura, "genel_islem_turu"):
                fatura.genel_islem_turu = None
                fatura.genel_islem_orani = Decimal("0")
                fatura.genel_islem_tutari = Decimal("0")
            if hasattr(fatura, "invoice_rounding_adjustment"):
                fatura.invoice_rounding_adjustment = Decimal("0.00")
            if hasattr(fatura, "rounding_applied"):
                fatura.rounding_applied = False
                fatura.rounding_target_total = None
                fatura.rounding_version = int(veriler.get("rounding_version") or 0)
            toplam = fatura.tl_genel_toplam
            if pb != "TRY":
                from database.iskonto_hesap_service import iskonto_carpani

                doviz_ara = Decimal("0")
                for satir in fatura.satirlar:
                    if satir.birim_fiyat_doviz > 0:
                        carp = iskonto_carpani(
                            satir.iskonto_orani,
                            getattr(satir, "iskonto_orani_2", 0) or 0,
                            getattr(satir, "iskonto_orani_3", 0) or 0,
                        )
                        net = satir.birim_fiyat_doviz * carp
                        doviz_ara += satir.miktar * net
                fatura.doviz_ara_toplam = doviz_ara.quantize(Decimal("0.01"))
            if fatura.odeme_tutari > toplam:
                raise ValueError("Ödeme tutarı fatura toplamından büyük olamaz.")
            fatura.durum = "KAPALI" if fatura.odeme_tutari >= toplam else "AÇIK"
            fatura.onaylandi = False
            if hasattr(fatura, "kaynak_sistem"):
                ks = (veriler.get("kaynak_sistem") or getattr(fatura, "kaynak_sistem", None) or "").strip()
                kk = (veriler.get("kaynak_kimlik") or getattr(fatura, "kaynak_kimlik", None) or "").strip()
                fatura.kaynak_sistem = ks or "CIN_MUHASEBE"
                if kk:
                    fatura.kaynak_kimlik = kk[:80]
            fatura.tedarikci_fatura_no = ted_no
            try:
                session.flush()
            except IntegrityError as hata:
                metin = str(getattr(hata, "orig", hata))
                if "fatura_no" in metin.lower() or "uq_alis_sistem" in metin.lower():
                    raise ValueError(
                        f"{fatura.fatura_no} sistem numarası başka bir alış faturasında kayıtlı. "
                        "Kayıt durduruldu; cari hareketi, stok ve ödeme yazılmadı."
                    ) from hata
                bizim = (
                    "uq_alis_cari" in metin
                    or "uq_alis_kaynak" in metin
                    or "tedarikci_fatura_no" in metin
                    or "kaynak_kimlik" in metin
                )
                if not bizim:
                    raise ValueError("Fatura kaydedilemedi.") from hata
                session.rollback()
                from database.alis_fatura_kimlik import hata as mukerrer_hata

                mevcut = AlisFaturasiService.mukerrer_tedarikci_faturasi(
                    session,
                    veriler.get("cari_id"),
                    veriler.get("tedarikci_fatura_no"),
                    fatura_id,
                    veriler.get("kaynak_kimlik"),
                )
                if mevcut is None:
                    raise ValueError("Fatura kaydedilemedi.") from hata
                raise mukerrer_hata(mevcut) from hata

            kss.fatura_baglarini_yaz(session, "ALIS", fatura)
            akt.istek_yaz(session, istek, "fatura", fatura.id, fatura.siparis_id)
            if eski_ss or eski_iss or any(eski_baslik):
                AlisFaturasiService._kaynak_durumlari(session, eski_ss, eski_iss, *eski_baslik)
            if hareket_yaz:
                from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

                AlisIrsaliyeStokService.fatura_satirlarini_kesinlestir(session, fatura)
                AlisFaturasiService._cari_finans_yaz(session, fatura, tarih, toplam, pb, kur)
                AlisFaturasiService._durumlari_guncelle(session, fatura)
                from database.acik_kalem_service import AcikKalemService

                AcikKalemService.avanslari_uygula(session, fatura.cari_id)
                from database.alis_stok_fiyat_service import fatura_alis_fiyatlarini_uygula

                fatura_alis_fiyatlarini_uygula(session, fatura)
            else:
                AlisFaturasiService._durumlari_guncelle(session, fatura)
            session.flush()
            fid = int(fatura.id)
            fno_hook = fatura.fatura_no
            urun_kodlari_hook = [
                (s.urun_kodu or "").strip()
                for s in fatura.satirlar
                if (s.urun_kodu or "").strip()
            ]
            if hareket_yaz:
                from database.muhasebe_entegrasyon import muhasebe_hook

                muhasebe_hook("alis_faturasi_fisi", fid, yeniden=True, session=session)
        if hareket_yaz:
            AlisFaturasiService._sorulan_stok_hooklari(urun_kodlari_hook, f"ALIS:{fno_hook}")
        return AlisFaturasiService.getir(fid)

    @staticmethod
    def _sorulan_stok_hooklari(urun_kodlari: list[str], olay: str) -> None:
        """Onaylı alış stok girişinden sonra sorulan arama görevlerini tetikler (bekletmez)."""
        if not urun_kodlari:
            return
        try:
            from database.models.stok import StokKarti
        except Exception:
            return
        gorulen: set[int] = set()
        for kod in urun_kodlari:
            try:
                with get_session() as session:
                    stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == kod))
                    sid = int(stok.id) if stok else None
                if sid and sid not in gorulen:
                    gorulen.add(sid)
                    StokService._sorulan_arama_hook(sid, olay)
            except Exception:
                continue

    @staticmethod
    def _cari_acik_kalem(session, fatura) -> SatisHareketi:
        """Bu faturanın kendi carisindeki açık kalemi.

        Aynı belge numarası başka bir caride duruyorsa o satırın carisi ve tutarı değişmez.
        """
        adaylar = list(
            session.scalars(
                select(SatisHareketi).where(SatisHareketi.belge_no == fatura.fatura_no)
            ).all()
        )
        kendi = [h for h in adaylar if int(h.cari_id) == int(fatura.cari_id)]
        if kendi:
            return kendi[0]
        hareket = SatisHareketi(cari_id=fatura.cari_id, belge_no=fatura.fatura_no)
        session.add(hareket)
        return hareket

    @staticmethod
    def eksik_cari_satirini_tamamla(fatura_id: int) -> str:
        """Onaylı alışta bu cariye ait defter satırı yoksa bir kez yazar.

        Stok, ödeme ve başka carinin aynı numaralı satırı değişmez.
        İkinci çağrı yeni satır üretmez.
        """
        with get_session() as session:
            fatura = session.get(AlisFaturasi, int(fatura_id))
            if fatura is None:
                raise ValueError("Fatura bulunamadı.")
            if fatura.durum == "İPTAL" or not getattr(fatura, "onaylandi", False):
                return "atlandi"
            var = session.scalar(
                select(SatisHareketi.id).where(
                    SatisHareketi.belge_no == fatura.fatura_no,
                    SatisHareketi.cari_id == fatura.cari_id,
                )
            )
            if var is not None:
                return "zaten"
            toplam = abs(Decimal(str(fatura.tl_genel_toplam or 0)))
            hareket = AlisFaturasiService._cari_acik_kalem(session, fatura)
            hareket.satis_tarihi = fatura.fatura_tarihi
            hareket.satis_tutari = -toplam
            hareket.kalan_acik_tutar = -toplam
            hareket.para_birimi = (fatura.para_birimi or "TRY").upper()
            hareket.kur = fatura.kur if hareket.para_birimi != "TRY" else Decimal("1")
            hareket.borc_esasi = "TL_SABIT"
            hareket.doviz_tutari = (
                Decimal(str(getattr(fatura, "doviz_ara_toplam", 0) or 0))
                if hareket.para_birimi != "TRY"
                else Decimal("0")
            )
            session.flush()
            return "yazildi"

    @staticmethod
    def _cari_finans_yaz(session, fatura, tarih, toplam, pb, kur) -> None:
        """Tedarikçi açık kalemi: SatisHareketi tutarları negatif (alacak yönü).

        cari_bakiye_service._satis_hareketi_borc_alacak: t<0 → (0, -t) alacak.
        acik_kalem_service zaten kalan_acik_tutar < 0 alış yönünü destekler.
        """
        hareket = AlisFaturasiService._cari_acik_kalem(session, fatura)
        hareket.satis_tarihi = tarih
        # Pozitif genel toplam → negatif satır (tedarikçiye borç = alacak)
        odeme_hesap = (getattr(fatura, "odeme_hesabi", None) or "").strip()
        odeme_q = abs(Decimal(str(fatura.odeme_tutari or 0)))
        # Hesapsız odeme_tutari (eski avans sızıntısı) peşin ödeme sayılmaz
        if odeme_q > 0 and not odeme_hesap:
            fatura.odeme_tutari = Decimal("0")
            fatura.odeme_sekli = None
            fatura.odeme_hesabi = None
            odeme_q = Decimal("0")
        # Peşin ödemede SH önce tam açık; FZO CariKapatma kalanı düşürür
        if odeme_q > 0:
            hareket.satis_tutari = -abs(toplam)
            hareket.kalan_acik_tutar = -abs(toplam)
        else:
            hareket.satis_tutari = -abs(toplam)
            kalan = abs(toplam) - odeme_q
            hareket.kalan_acik_tutar = -kalan if kalan > 0 else (kalan if kalan < 0 else 0)
        hareket.para_birimi = pb
        hareket.kur = kur if pb != "TRY" else Decimal("1")
        hareket.borc_esasi = "TL_SABIT"
        hareket.doviz_tutari = (
            Decimal(str(getattr(fatura, "doviz_ara_toplam", 0) or 0)) if pb != "TRY" else Decimal("0")
        )
        from database.fatura_kart_odeme_service import bekleyenleri_bagla

        bekleyenleri_bagla(session, int(fatura.id), "ALIS")
        if odeme_q > 0 and odeme_hesap:
            FinansService.fatura_odemesi(
                session,
                fatura.fatura_no,
                tarih,
                fatura.odeme_tutari,
                fatura.odeme_sekli,
                fatura.odeme_hesabi,
                cari_id=getattr(fatura, "cari_id", None),
            )
            session.flush()
            kalan_abs = abs(Decimal(str(hareket.kalan_acik_tutar or 0)))
            fatura.odeme_tutari = min(abs(toplam), (abs(toplam) - kalan_abs).quantize(Decimal("0.01")))
            fatura.durum = "KAPALI" if kalan_abs <= Decimal("0.01") else "AÇIK"
        else:
            fatura.durum = "AÇIK" if abs(toplam) > 0 else fatura.durum

    @staticmethod
    def _stok_girisi_var_mi(session, fatura_no: str) -> bool:
        from database.models.stok import StokHareketi

        adet = session.scalar(
            select(func.count())
            .select_from(StokHareketi)
            .where(
                StokHareketi.belge_no == fatura_no,
                StokHareketi.hareket_turu == "FATURA GİRİŞ",
            )
        )
        return int(adet or 0) > 0

    @staticmethod
    def _stok_etkisi_tamam_mi(session, fatura) -> bool:
        """Doğrudan faturada FATURA GİRİŞ; irsaliyeden gelen miktarda irsaliye girişi yeter."""
        if AlisFaturasiService._stok_girisi_var_mi(session, fatura.fatura_no):
            return True
        satirlar = [
            s for s in (fatura.satirlar or [])
            if not bool(getattr(s, "hizmet_satiri", False) or getattr(s, "hizmet_id", None))
            and not getattr(s, "konsinye_teslim_satiri_id", None)
        ]
        if not satirlar:
            return True
        for satir in satirlar:
            if not satir.irsaliye_satiri_id or not satir.lot_girisi:
                return False
            kaynak = session.get(AlisIrsaliyesiSatiri, int(satir.irsaliye_satiri_id))
            if kaynak is None or not bool(getattr(kaynak, "stok_girildi", False)):
                return False
        return True

    @staticmethod
    def _aktarim_stok_ve_mali_yaz(session, fatura) -> None:
        """Excel/PDF aktarımında ertelenmiş stok + cari + finans + muhasebe yazımı."""
        cari = fatura.cari or session.get(Cari, fatura.cari_id)
        tedarikci_adi = cari.unvan if cari else ""
        tarih = fatura.fatura_tarihi
        pb = (fatura.para_birimi or "TRY").upper()
        kur = fatura.kur or Decimal("1")
        for satir in fatura.satirlar:
            if bool(getattr(satir, "hizmet_satiri", False) or getattr(satir, "hizmet_id", None)):
                continue
            if getattr(satir, "konsinye_teslim_satiri_id", None):
                continue
            kaynak = (
                session.get(AlisIrsaliyesiSatiri, int(satir.irsaliye_satiri_id))
                if satir.irsaliye_satiri_id
                else None
            )
            if kaynak is not None and bool(getattr(kaynak, "stok_girildi", False)):
                continue
            carpan = decimal(getattr(satir, "birim_carpani", None) or 1, "Çarpan", Decimal("1"))
            if carpan <= 0:
                carpan = Decimal("1")
            miktar = decimal(satir.miktar, "Miktar", Decimal("0.0001"))
            stok_maliyeti = decimal(
                getattr(satir, "tl_birim_fiyat", None) or satir.birim_fiyat or 0,
                "Maliyet",
                Decimal("0"),
            )
            temel_maliyet = (stok_maliyeti / carpan).quantize(Decimal("0.0001"))
            stok_girisi = StokService.fatura_girisi(
                session,
                fatura.fatura_no,
                tarih,
                satir.urun_kodu,
                fatura.depo or "ANA DEPO",
                (miktar * carpan).quantize(Decimal("0.0001")),
                temel_maliyet,
                tedarikci=tedarikci_adi,
                lot_no=satir.lot_no or satir.lot_girisi or "",
            )
            satir.lot_girisi = stok_girisi["lot_girisi"]
            satir.fifo_birim_maliyeti = stok_girisi["birim_maliyet"]
        from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

        AlisIrsaliyeStokService.fatura_satirlarini_kesinlestir(session, fatura)

        toplam = fatura.tl_genel_toplam or Decimal("0")
        AlisFaturasiService._cari_finans_yaz(session, fatura, tarih, toplam, pb, kur)
        from database.acik_kalem_service import AcikKalemService

        AcikKalemService.avanslari_uygula(session, fatura.cari_id)
        session.flush()
        from database.alis_stok_fiyat_service import fatura_alis_fiyatlarini_uygula

        fatura_alis_fiyatlarini_uygula(session, fatura)
        from database.muhasebe_entegrasyon import muhasebe_hook

        muhasebe_hook("alis_faturasi_fisi", int(fatura.id), yeniden=True, session=session)

    @staticmethod
    def _q4(v) -> Decimal:
        try:
            return Decimal(str(v if v not in (None, "") else 0)).quantize(Decimal("0.0001"))
        except Exception:  # noqa: BLE001
            return Decimal("0")

    @staticmethod
    def _metin_kucuk(v) -> str:
        return (str(v or "")).strip().casefold()

    @staticmethod
    def _fiziksel_degisiklikler(fatura, veriler, satir_verileri) -> list[str]:
        """Bağlı satış varken engellenen alanlar: ürün/miktar/birim/depo/lot/cari/ödeme yapısı."""
        _d = AlisFaturasiService._q4
        _m = AlisFaturasiService._metin_kucuk
        degisen = []
        if veriler.get("fatura_tarihi") != fatura.fatura_tarihi:
            degisen.append("Fatura tarihi")
        if int(veriler.get("cari_id") or 0) != int(fatura.cari_id or 0):
            degisen.append("Tedarikçi")
        if _m(veriler.get("depo") or "ANA DEPO") != _m(fatura.depo or "ANA DEPO"):
            degisen.append("Depo")
        if _m(veriler.get("para_birimi") or "TRY") != _m(fatura.para_birimi or "TRY"):
            degisen.append("Para birimi")
        if (veriler.get("para_birimi") or "TRY").upper() != "TRY" and _d(veriler.get("kur", 1)) != _d(
            fatura.kur
        ):
            degisen.append("Kur")
        if _d(veriler.get("odeme_tutari")) != _d(fatura.odeme_tutari):
            degisen.append("Ödeme tutarı")
        for alan, etiket in (("odeme_sekli", "Ödeme şekli"), ("odeme_hesabi", "Ödeme hesabı")):
            if _m(veriler.get(alan)) != _m(getattr(fatura, alan, None)):
                degisen.append(etiket)
        eski = list(fatura.satirlar)
        if len(eski) != len(satir_verileri):
            degisen.append("Satır sayısı")
            return degisen
        for no, (s, v) in enumerate(zip(eski, satir_verileri), start=1):
            for etiket, farkli in (
                ("Ürün", _m(v.get("urun_kodu")) != _m(s.urun_kodu)),
                ("Miktar", _d(v.get("miktar")) != _d(s.miktar)),
                ("Birim", _m(v.get("birim") or "Adet") != _m(s.birim or "Adet")),
                ("Lot", _m(v.get("lot_no")) != _m(s.lot_no)),
            ):
                if farkli:
                    degisen.append(f"{no}. satır {etiket}")
        return degisen

    @staticmethod
    def _mali_degisiklikler(fatura, veriler, satir_verileri) -> list[str]:
        """Bağlı satış varken serbest mali alanlar: fiyat / iskonto / KDV (+ vade)."""
        _d = AlisFaturasiService._q4
        degisen = []
        if veriler.get("vade_tarihi") != fatura.vade_tarihi:
            degisen.append("Vade tarihi")
        eski = list(fatura.satirlar)
        if len(eski) != len(satir_verileri):
            return degisen
        doviz = (veriler.get("para_birimi") or fatura.para_birimi or "TRY").upper() != "TRY"
        for no, (s, v) in enumerate(zip(eski, satir_verileri), start=1):
            fiyat_yeni = v.get("birim_fiyat_doviz") or v.get("birim_fiyat") if doviz else v.get("birim_fiyat")
            fiyat_eski = s.birim_fiyat_doviz if doviz else s.birim_fiyat
            for etiket, farkli in (
                ("Birim fiyat", _d(fiyat_yeni) != _d(fiyat_eski)),
                ("İskonto", _d(v.get("iskonto_orani")) != _d(s.iskonto_orani)),
                ("İskonto 2", _d(v.get("iskonto_orani_2")) != _d(s.iskonto_orani_2)),
                ("İskonto 3", _d(v.get("iskonto_orani_3")) != _d(s.iskonto_orani_3)),
                ("KDV", _d(v.get("kdv_orani", 20)) != _d(s.kdv_orani)),
            ):
                if farkli:
                    degisen.append(f"{no}. satır {etiket}")
        return degisen

    @staticmethod
    def _stok_etkili_degisiklikler(fatura, veriler, satir_verileri) -> list[str]:
        """Geriye uyumluluk: fiziksel + mali farklar (eski testler)."""
        return AlisFaturasiService._fiziksel_degisiklikler(
            fatura, veriler, satir_verileri
        ) + AlisFaturasiService._mali_degisiklikler(fatura, veriler, satir_verileri)

    @staticmethod
    def _bagli_alis_mali_uygula(session, fatura, veriler, satir_verileri) -> int:
        """Bağlı satış varken fiyat/iskonto/KDV güncelle — stok miktarı/bağlantı korunur."""
        pb = (fatura.para_birimi or "TRY").upper()
        kur = fatura.kur or Decimal("1")
        eski_ozet = {
            "tl_genel_toplam": str(fatura.tl_genel_toplam),
            "tl_kdv": str(fatura.tl_kdv),
            "tl_matrah": str(fatura.tl_matrah),
        }
        degisen_alanlar = AlisFaturasiService._mali_degisiklikler(fatura, veriler, satir_verileri)

        if veriler.get("vade_tarihi") and veriler["vade_tarihi"] != fatura.vade_tarihi:
            fatura.vade_tarihi = veriler["vade_tarihi"]
            fatura.vade_gunu = (fatura.vade_tarihi - fatura.fatura_tarihi).days

        for s, v in zip(fatura.satirlar, satir_verileri):
            birim_fiyat_doviz = decimal(
                v.get("birim_fiyat_doviz") or v.get("birim_fiyat", 0) if pb != "TRY" else 0,
                "Birim fiyat döviz",
                Decimal("0"),
            )
            if pb != "TRY" and birim_fiyat_doviz > 0:
                birim_fiyat = DovizService.dovizden_tle(birim_fiyat_doviz, kur, Decimal("0.0001"))
            else:
                birim_fiyat = decimal(v.get("birim_fiyat", s.birim_fiyat), "Birim fiyat", Decimal("0"))
                birim_fiyat_doviz = Decimal("0")
            iskonto_orani = decimal(v.get("iskonto_orani", 0), "İskonto", Decimal("0"))
            iskonto_orani_2 = decimal(v.get("iskonto_orani_2", 0), "İskonto 2", Decimal("0"))
            iskonto_orani_3 = decimal(v.get("iskonto_orani_3", 0), "İskonto 3", Decimal("0"))
            kdv_orani = decimal(v.get("kdv_orani", 0), "KDV", Decimal("0"))
            carpan = decimal(getattr(s, "birim_carpani", None) or 1, "Çarpan", Decimal("1"))
            if carpan <= 0:
                carpan = Decimal("1")
            net_birim = AlisFaturasiService._net_birim_maliyet(
                birim_fiyat,
                iskonto_orani,
                iskonto_orani_2,
                iskonto_orani_3,
                kdv_orani,
                v.get("fiyat_kdv_dahil", getattr(s, "fiyat_kdv_dahil", False)),
            )
            temel_maliyet = (net_birim / carpan).quantize(Decimal("0.0001"))
            s.birim_fiyat = birim_fiyat
            s.birim_fiyat_doviz = birim_fiyat_doviz
            s.iskonto_orani = iskonto_orani
            s.iskonto_orani_2 = iskonto_orani_2
            s.iskonto_orani_3 = iskonto_orani_3
            s.kdv_orani = kdv_orani
            s.fiyat_kdv_dahil = bool(v.get("fiyat_kdv_dahil", getattr(s, "fiyat_kdv_dahil", False)))
            s.tl_birim_fiyat = net_birim
            s.tl_tutar = (s.miktar * net_birim).quantize(Decimal("0.01"))
            s.fifo_birim_maliyeti = temel_maliyet
            s.aciklama = v.get("aciklama") or s.aciklama
            StokService.alis_giris_maliyetini_guncelle(
                session, fatura.fatura_no, s.urun_kodu, temel_maliyet
            )
            if s.irsaliye_satiri_id and s.id:
                from database.models.stok import StokLotu

                lotlar = session.scalars(
                    select(StokLotu).where(StokLotu.maliyet_fatura_satiri_id == int(s.id))
                ).all()
                from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

                for lot in lotlar:
                    AlisIrsaliyeStokService._lot_maliyet_yaz(
                        session, lot, temel_maliyet, False, int(s.id)
                    )

        toplam_dict = AlisFaturasiService.toplam(fatura.satirlar)
        satir_genel = toplam_dict["genel_toplam"]
        fatura.tl_matrah = toplam_dict["ara_toplam"] - toplam_dict["iskonto"]
        fatura.tl_kdv = toplam_dict["kdv"]
        fatura.tl_brut_toplam = satir_genel
        fatura.tl_genel_toplam = satir_genel
        # Ödeme tutarı korunur; kalan yeniden hesaplanır — yeni finans hareketi yok
        odeme = abs(fatura.odeme_tutari or 0)
        if odeme > abs(satir_genel):
            raise ValueError(
                "Mevcut ödeme tutarı yeni fatura toplamından büyük; "
                "ödeme kaydını ayrı düzeltmeden mali değişiklik yapılamaz."
            )
        fatura.durum = "KAPALI" if odeme >= abs(satir_genel) else "AÇIK"

        ted_no = (veriler.get("tedarikci_fatura_no") or "").strip() or None
        AlisFaturasiService._mukerrer_engelle(
            session, fatura.cari_id, ted_no, fatura.id, (veriler.get("kaynak_kimlik") or "").strip() or None
        )
        fatura.tedarikci_fatura_no = ted_no
        fatura.aciklama = veriler.get("aciklama") if "aciklama" in veriler else fatura.aciklama
        if "dokuman_yolu" in veriler:
            fatura.dokuman_yolu = veriler.get("dokuman_yolu") or None

        # Cari açık kalem — ödeme hareketi üretmeden. Başka carinin aynı numarası ezilmez.
        hareket = AlisFaturasiService._cari_acik_kalem(session, fatura)
        hareket.satis_tarihi = fatura.fatura_tarihi
        hareket.satis_tutari = -abs(satir_genel)
        kalan = abs(satir_genel) - odeme
        hareket.kalan_acik_tutar = -kalan if kalan > 0 else (kalan if kalan < 0 else 0)
        hareket.para_birimi = pb
        hareket.kur = kur if pb != "TRY" else Decimal("1")
        from database.fatura_kart_odeme_service import bekleyenleri_bagla

        bekleyenleri_bagla(session, int(fatura.id), "ALIS")

        from database.alis_stok_fiyat_service import fatura_alis_fiyatlarini_uygula

        fatura_alis_fiyatlarini_uygula(session, fatura)
        fatura.row_version = int(getattr(fatura, "row_version", 1) or 1) + 1
        session.flush()
        from database.muhasebe_entegrasyon import muhasebe_hook

        muhasebe_hook("alis_faturasi_fisi", int(fatura.id), yeniden=True, session=session)
        try:
            from database.user_audit import audit_document

            audit_document(
                "ALIS_MALI_DUZELTME",
                modul="alis",
                kayit_id=str(fatura.id),
                belge_no=fatura.fatura_no,
                eski=eski_ozet,
                yeni={
                    "tl_genel_toplam": str(fatura.tl_genel_toplam),
                    "tl_kdv": str(fatura.tl_kdv),
                    "tl_matrah": str(fatura.tl_matrah),
                    "alanlar": degisen_alanlar[:40],
                },
            )
        except Exception:
            pass
        return int(fatura.id)

    @staticmethod
    def _bagli_alis_duzenleme(fatura_id: int, veriler, satir_verileri, beklenen_versiyon) -> int | None:
        """Lotundan çıkış yapılmış alış: fiziksel engel; mali düzeltme veya yalnız açıklama.

        Bağlı hareket yoksa None (normal kayıt akışı — stok geri alınıp yeniden yazılır).
        """
        with get_session() as session:
            fatura = session.scalar(
                select(AlisFaturasi)
                .options(selectinload(AlisFaturasi.satirlar))
                .where(AlisFaturasi.id == int(fatura_id))
            )
            if fatura is None or fatura.durum == "İPTAL" or getattr(fatura, "onaylandi", False):
                return None
            bagli = StokService.giris_lotu_bagli_hareketleri(session, fatura.fatura_no)
            if not bagli:
                return None
            mevcut_v = int(getattr(fatura, "row_version", 1) or 1)
            if beklenen_versiyon is not None and int(beklenen_versiyon) != mevcut_v:
                raise ValueError(
                    "Bu fatura başka bir kullanıcı tarafından değiştirilmiş. "
                    "Listeyi yenileyip tekrar açın."
                )
            fiziksel = AlisFaturasiService._fiziksel_degisiklikler(fatura, veriler, satir_verileri)
            if fiziksel:
                raise BagliAlisHatasi(
                    StokService.bagli_alis_mesaji(fatura.fatura_no, bagli, "değiştirilemez")
                    + "\n\nEngellenen alanlar: "
                    + ", ".join(fiziksel[:15]),
                    bagli,
                )
            mali = AlisFaturasiService._mali_degisiklikler(fatura, veriler, satir_verileri)
            if mali:
                return AlisFaturasiService._bagli_alis_mali_uygula(
                    session, fatura, veriler, satir_verileri
                )
            # Yalnız açıklama / belge yolu / tedarikçi fatura no
            ted_no = (veriler.get("tedarikci_fatura_no") or "").strip() or None
            AlisFaturasiService._mukerrer_engelle(
                session, fatura.cari_id, ted_no, fatura.id, (veriler.get("kaynak_kimlik") or "").strip() or None
            )
            fatura.tedarikci_fatura_no = ted_no
            fatura.aciklama = veriler.get("aciklama") or None
            fatura.dokuman_yolu = veriler.get("dokuman_yolu") or None
            if "gelis_tarihi" in veriler:
                gelis = veriler.get("gelis_tarihi")
                fatura.gelis_tarihi = gelis if isinstance(gelis, date) else None
            for s, v in zip(fatura.satirlar, satir_verileri):
                s.aciklama = v.get("aciklama") or None
            fatura.row_version = mevcut_v + 1
            session.flush()
            return int(fatura.id)

    @staticmethod
    def onayla(fatura_id, row_version=None):
        """Kaydedilmiş alış faturasını onaylar.

        Normal kayıtta stok/cari kaydet anında oluşur; onay belgeyi kilitler.
        Excel/PDF aktarım taslağında (hareket_yaz=False) stok/cari henüz yoksa
        onay sırasında oluşturulur. Zaten onaylı fatura için hata verir.
        """
        yazma_zorunlu("alis_fatura_duzenleme", "alis_duzenleme")
        with get_session() as session:
            fatura = session.scalar(
                select(AlisFaturasi)
                .options(selectinload(AlisFaturasi.satirlar), selectinload(AlisFaturasi.cari))
                .where(AlisFaturasi.id == int(fatura_id))
            )
            if not fatura:
                raise ValueError("Fatura bulunamadı.")
            if fatura.durum == "İPTAL":
                raise ValueError("İptal edilmiş fatura onaylanamaz.")
            if getattr(fatura, "onaylandi", False):
                raise ValueError("Bu fatura zaten onaylı.")
            mevcut_v = int(getattr(fatura, "row_version", 1) or 1)
            if row_version is not None and int(row_version) != mevcut_v:
                raise ValueError(
                    "Bu fatura başka bir kullanıcı tarafından değiştirilmiş. "
                    "Faturayı yeniden açıp tekrar deneyin."
                )
            hatalar = onay_hatalari(
                cari=fatura.cari,
                satirlar=list(fatura.satirlar),
                fatura_tarihi=fatura.fatura_tarihi,
                vade_tarihi=fatura.vade_tarihi,
                depo=fatura.depo,
                para_birimi=fatura.para_birimi,
                kur=fatura.kur,
            )
            if hatalar:
                raise ValueError("Fatura onaylanamadı:\n• " + "\n• ".join(hatalar))
            from database.alis_siparis_aktarim_service import onay_kontrolu

            onay_kontrolu(session, fatura)
            if not AlisFaturasiService._stok_etkisi_tamam_mi(session, fatura):
                AlisFaturasiService._aktarim_stok_ve_mali_yaz(session, fatura)
            else:
                from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

                AlisIrsaliyeStokService.fatura_satirlarini_kesinlestir(session, fatura)
                # Stok zaten kaydet anında yazıldıysa yine de en güncel alış fiyatını uygula
                from database.alis_stok_fiyat_service import fatura_alis_fiyatlarini_uygula

                fatura_alis_fiyatlarini_uygula(session, fatura)
            from database.konsinye_satis_service import fatura_baglarini_onayla

            fatura_baglarini_onayla(session, "ALIS", fatura)
            fatura.onaylandi = True
            fatura.onay_tarihi = datetime.now()
            fatura.row_version = mevcut_v + 1
            session.flush()
            from database.fatura_kart_odeme_service import bekleyenleri_bagla

            bekleyenleri_bagla(session, int(fatura.id), "ALIS")
            fid = int(fatura.id)
            fno = fatura.fatura_no
            urun_kodlari_hook = [
                (s.urun_kodu or "").strip()
                for s in fatura.satirlar
                if (s.urun_kodu or "").strip()
            ]
        try:
            from database.user_audit import audit_document

            audit_document("ALIS_FATURA_ONAY", modul="alis", kayit_id=str(fid), belge_no=fno)
        except Exception:
            pass
        AlisFaturasiService._sorulan_stok_hooklari(urun_kodlari_hook, f"ALIS_ONAY:{fno}")
        return AlisFaturasiService.getir(fid)

    @staticmethod
    def onay_kaldir(fatura_id):
        """Onayı kaldırır; belge yeniden düzenlenebilir olur. Hareketler kayıtla güncellenir."""
        yazma_zorunlu("alis_fatura_duzenleme", "alis_duzenleme", "iptal")
        from database.masraf_dagitim_service import MasrafDagitimService

        MasrafDagitimService.kilit_kontrol(alis_fatura_id=int(fatura_id))
        with get_session() as session:
            fatura = session.scalar(
                select(AlisFaturasi)
                .options(selectinload(AlisFaturasi.satirlar))
                .where(AlisFaturasi.id == int(fatura_id))
            )
            if not fatura:
                raise ValueError("Fatura bulunamadı.")
            if fatura.durum == "İPTAL":
                raise ValueError("İptal edilmiş faturanın onayı kaldırılamaz.")
            if not getattr(fatura, "onaylandi", False):
                raise ValueError("Bu fatura zaten onaysız.")
            from database.konsinye_satis_service import fatura_baglarini_taslaga_al

            fatura_baglarini_taslaga_al(session, "ALIS", int(fatura.id))
            fatura.onaylandi = False
            fatura.onay_tarihi = None
            fatura.row_version = int(getattr(fatura, "row_version", 1) or 1) + 1
            urun_kodlari = [
                (s.urun_kodu or "").strip()
                for s in (fatura.satirlar or [])
                if (s.urun_kodu or "").strip()
            ]
            # Onay kalkınca fiyatı kalan geçerli kaynaklardan yeniden kur
            from database.alis_stok_fiyat_service import stok_alis_fiyatini_yeniden_belirle

            for kod in sorted(set(urun_kodlari)):
                stok_alis_fiyatini_yeniden_belirle(session, kod)
            session.flush()
            fid = int(fatura.id)
            fno = fatura.fatura_no
        try:
            from database.user_audit import audit_document

            audit_document("ALIS_FATURA_ONAY_KALDIR", modul="alis", kayit_id=str(fid), belge_no=fno)
        except Exception:
            pass
        return AlisFaturasiService.getir(fid)

    @staticmethod
    def iptal_et(fatura_id):
        yazma_zorunlu("alis_fatura_duzenleme", "alis_duzenleme", "iptal")
        from database.masraf_dagitim_service import MasrafDagitimService

        MasrafDagitimService.kilit_kontrol(alis_fatura_id=int(fatura_id))
        with get_session() as session:
            fatura = session.scalar(
                select(AlisFaturasi)
                .options(selectinload(AlisFaturasi.satirlar))
                .where(AlisFaturasi.id == fatura_id)
            )
            if not fatura:
                raise ValueError("Fatura bulunamadı.")
            from database.alis_siparis_aktarim_service import kaynaklari_kilitle, satir_kaynaklari

            _ss, _iss = satir_kaynaklari(fatura.satirlar)
            if _ss or _iss:
                kaynaklari_kilitle(session, _ss, _iss)
                if session.get_bind().dialect.name == "postgresql":
                    session.refresh(fatura)
            if fatura.durum != "İPTAL":
                bagli = StokService.giris_lotu_bagli_hareketleri(session, fatura.fatura_no)
                if bagli:
                    raise BagliAlisHatasi(
                        StokService.bagli_alis_mesaji(fatura.fatura_no, bagli, "iptal edilemez"), bagli
                    )
                from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

                AlisIrsaliyeStokService.fatura_maliyetini_geri_al(session, fatura)
                AlisFaturasiService._baglantilari_geri_al(session, fatura.satirlar)
                StokService.fatura_girislerini_geri_al(session, fatura.fatura_no)
                FinansService.fatura_odemesini_geri_al(session, fatura.fatura_no)
                from database.acik_kalem_service import AcikKalemService

                AcikKalemService.belge_kalemlerini_sil(
                    session, fatura.fatura_no, fatura.cari_id, neden=f"Alış faturası iptal {fatura.fatura_no}"
                )
                MasrafDagitimService.bagli_taslaklari_iptal(
                    session, alis_fatura_id=int(fatura.id), neden=f"Alış faturası {fatura.fatura_no} iptal edildi."
                )
                fatura.durum = "İPTAL"
                AlisFaturasiService._durumlari_guncelle(session, fatura)
                urun_kodlari = [
                    (s.urun_kodu or "").strip()
                    for s in (fatura.satirlar or [])
                    if (s.urun_kodu or "").strip()
                ]
                from database.alis_stok_fiyat_service import stok_alis_fiyatini_yeniden_belirle

                for kod in sorted(set(urun_kodlari)):
                    stok_alis_fiyatini_yeniden_belirle(session, kod)
                fid = int(fatura.id)
                from database.muhasebe_entegrasyon import muhasebe_hook

                muhasebe_hook(
                    "alis_faturasi_iptal",
                    fid,
                    f"Alış faturası iptal {fatura.fatura_no}",
                    session=session,
                )
            else:
                return

        from database.deleted_record_service import ENTITY_ALIS_FATURA, safe_log_cancel

        safe_log_cancel(ENTITY_ALIS_FATURA, fatura_id, note="Alış faturası iptal")

    @staticmethod
    def _baglantilari_geri_al(session, satirlar):
        satirlar = list(satirlar)
        from database.alis_siparis_aktarim_service import kaynaklari_kilitle, satir_kaynaklari

        kaynaklari_kilitle(session, *satir_kaynaklari(satirlar))
        if any(getattr(s, "konsinye_teslim_satiri_id", None) for s in satirlar):
            from database.konsinye_satis_service import fatura_baglarini_coz

            fatura_baglarini_coz(session, "ALIS", int(satirlar[0].fatura_id))
        for satir in satirlar:
            if satir.irsaliye_satiri_id:
                kaynak = session.get(AlisIrsaliyesiSatiri, satir.irsaliye_satiri_id)
                if kaynak:
                    kaynak.faturalanan_miktar = max(Decimal("0"), kaynak.faturalanan_miktar - satir.miktar)
                    if kaynak.siparis_satiri_id:
                        siparis_satiri = session.get(AlisSiparisiSatiri, kaynak.siparis_satiri_id)
                        if siparis_satiri:
                            siparis_satiri.faturalanan_miktar = max(
                                Decimal("0"), siparis_satiri.faturalanan_miktar - satir.miktar
                            )
            elif satir.siparis_satiri_id:
                kaynak = session.get(AlisSiparisiSatiri, satir.siparis_satiri_id)
                if kaynak:
                    kaynak.faturalanan_miktar = max(Decimal("0"), kaynak.faturalanan_miktar - satir.miktar)

    @staticmethod
    def _durumlari_guncelle(session, fatura):
        from database.alis_siparis_aktarim_service import satir_kaynaklari

        ss, iss = satir_kaynaklari(fatura.satirlar)
        AlisFaturasiService._kaynak_durumlari(session, ss, iss, fatura.siparis_id, fatura.irsaliye_id)

    @staticmethod
    def _kaynak_durumlari(session, ss, iss, siparis_id=None, irsaliye_id=None):
        from database.alis_siparisi_service import AlisSiparisiService

        siparisler = {int(siparis_id)} if siparis_id else set()
        irsaliyeler = {int(irsaliye_id)} if irsaliye_id else set()
        for i in iss:
            s = session.get(AlisIrsaliyesiSatiri, int(i))
            if s is not None:
                irsaliyeler.add(int(s.irsaliye_id))
                if s.siparis_satiri_id:
                    ss = set(ss) | {int(s.siparis_satiri_id)}
        for i in ss:
            s = session.get(AlisSiparisiSatiri, int(i))
            if s is not None:
                siparisler.add(int(s.siparis_id))
        for iid in sorted(irsaliyeler):
            belge = session.scalar(
                select(AlisIrsaliyesi)
                .options(selectinload(AlisIrsaliyesi.satirlar))
                .where(AlisIrsaliyesi.id == iid)
            )
            if belge and belge.durum != "İPTAL":
                kalan = [s.miktar - s.faturalanan_miktar for s in belge.satirlar]
                belge.durum = (
                    "FATURALANDI" if kalan and all(x <= 0 for x in kalan)
                    else "KISMİ FATURALANDI" if any(s.faturalanan_miktar > 0 for s in belge.satirlar)
                    else "AÇIK"
                )
                if belge.siparis_id:
                    siparisler.add(int(belge.siparis_id))
        for sid in sorted(siparisler):
            AlisSiparisiService.durumu_guncelle(session, sid)

    @staticmethod
    def toplam(satirlar):
        from decimal import ROUND_HALF_UP

        from database.iskonto_hesap_service import satir_net_brut_indirim

        ara = iskonto = kdv = Decimal("0")
        kurus = Decimal("0.01")
        for satir in satirlar:
            get = satir.get if isinstance(satir, dict) else lambda a, d=0: getattr(satir, a, d)
            miktar = decimal(get("miktar"), "Miktar")
            fiyat = decimal(get("birim_fiyat", get("birim_alis_fiyati", 0)), "Birim fiyat")
            from database.fiyat_esas_service import fiyat_kdv_dahil_mi, haric_birim_fiyat

            fiyat = haric_birim_fiyat(fiyat, get("kdv_orani", 0), fiyat_kdv_dahil_mi(satir))
            brut, indirim, net = satir_net_brut_indirim(
                miktar,
                fiyat,
                get("iskonto_orani", 0),
                get("iskonto_orani_2", 0),
                get("iskonto_orani_3", 0),
            )
            net = net.quantize(kurus, rounding=ROUND_HALF_UP)
            satir_kdv = (net * decimal(get("kdv_orani", 0), "KDV") / Decimal("100")).quantize(
                kurus, rounding=ROUND_HALF_UP
            )
            ara += brut.quantize(kurus, rounding=ROUND_HALF_UP)
            iskonto += indirim.quantize(kurus, rounding=ROUND_HALF_UP)
            kdv += satir_kdv
        ara = ara.quantize(kurus, rounding=ROUND_HALF_UP)
        iskonto = iskonto.quantize(kurus, rounding=ROUND_HALF_UP)
        kdv = kdv.quantize(kurus, rounding=ROUND_HALF_UP)
        genel = (ara - iskonto + kdv).quantize(kurus, rounding=ROUND_HALF_UP)
        return {"ara_toplam": ara, "iskonto": iskonto, "kdv": kdv, "genel_toplam": genel}

    @staticmethod
    def bakiye_ozeti(cari_id, eklenecek=Decimal("0"), vade=None, haric_fatura_no=None):
        with get_session() as session:
            hs = session.scalars(
                select(SatisHareketi).where(
                    SatisHareketi.cari_id == cari_id,
                    SatisHareketi.kalan_acik_tutar != 0,
                )
            ).all()
            faturalar = session.scalars(
                select(AlisFaturasi)
                .where(AlisFaturasi.cari_id == cari_id, AlisFaturasi.durum != "İPTAL")
                .options(selectinload(AlisFaturasi.satirlar))
            ).all()
            fatura_nolari = {f.fatura_no for f in faturalar}
            bakiye = Decimal("0")
            agirlik = Decimal("0")
            for fatura in faturalar:
                if fatura.fatura_no == haric_fatura_no:
                    continue
                acik = AlisFaturasiService.toplam(fatura.satirlar)["genel_toplam"] - fatura.odeme_tutari
                if acik > 0:
                    bakiye += acik
                    agirlik += Decimal(fatura.vade_tarihi.toordinal()) * acik
            for h in hs:
                if h.belge_no in fatura_nolari or h.belge_no == haric_fatura_no:
                    continue
                if not str(h.belge_no).startswith(("AFAT-", "ARAY")):
                    continue
                kalan_abs = abs(h.kalan_acik_tutar or 0)
                bakiye += kalan_abs
                agirlik += Decimal(h.satis_tarihi.toordinal()) * kalan_abs
            bakiye += eklenecek
            if eklenecek > 0:
                agirlik += Decimal((vade or date.today()).toordinal()) * eklenecek
            return {"bakiye": bakiye, "ortalama_vade": date.fromordinal(int(agirlik / bakiye)) if bakiye > 0 else None}

    @staticmethod
    def otomatik_lot_no(firma_adi, tarih=None):
        onek = "".join(c for c in (firma_adi or "").upper() if c.isalnum())[:4] or "LOT"
        return f"{onek}-{(tarih or date.today()):%Y%m%d}"

    @staticmethod
    def fatura_no_ayir(session) -> str:
        """Ortak firma sayacından alış fatura numarası tahsis eder.

        İptal belgelerinin numarası da sayılır; silinen numara yeniden açılmaz.
        """
        from database.fatura_no_service import ayir

        return ayir(session, "alis")

    @staticmethod
    def fatura_no():
        """ARAY000001 formatında sonraki alış fatura numarası (tüketmeyen önizleme)."""
        from database.fatura_no_service import onizle

        return onizle("alis")
