"""Mevduat/KMH gelir fişi.

Banka hesabına tek net giriş yazar. Faiz geliri gelir kartına, komisyon iadesi ve
komisyon düzeltmesi ilgili gider kartını azaltacak şekilde işlenir. Cari hareket
üretilmez. Komisyon düzeltmesi bağlı evrakın banka tutarını değiştirmez; önceki
düzeltmeler tavanı aşamaz. Önceden hesaplanmış bir fark kendiliğinden kaydedilmez;
tutar çağıranın verdiği değerdir.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import delete, func, select
from sqlalchemy.orm import selectinload

from database.access import yazma_zorunlu
from database.database import Base, get_session
from database.finans_service import FinansService
from database.models.cari import CariIslem
from database.models.finans import (
    FinansBelgeNoRezerv,
    FinansHareketi,
    FinansHesabi,
    GelirFisi,
    GelirFisiGecmisi,
    GiderFisi,
)
from database.models.hizmet import HizmetHareketi, HizmetKarti

HAREKET_TURU = "GELİR FİŞİ"
BELGE_ONEK = "GLF"

FAIZ_GELIRI = "FAIZ_GELIRI"
KOMISYON_IADE = "KOMISYON_IADE"
KOMISYON_DUZELTME = "KOMISYON_DUZELTME"
DIGER_BANKA_GELIRI = "DIGER_BANKA_GELIRI"

ISLEM_TURLERI = (FAIZ_GELIRI, KOMISYON_IADE, KOMISYON_DUZELTME, DIGER_BANKA_GELIRI)
GELIR_TURLERI = (FAIZ_GELIRI, DIGER_BANKA_GELIRI)
KOMISYON_TURLERI = (KOMISYON_IADE, KOMISYON_DUZELTME)

ISLEM_ETIKETLERI = {
    FAIZ_GELIRI: "Faiz Geliri",
    KOMISYON_IADE: "Komisyon İadesi",
    KOMISYON_DUZELTME: "Komisyon Düzeltmesi",
    DIGER_BANKA_GELIRI: "Diğer Banka Geliri",
}

# Otomatik tutar yok. Kullanıcı doğrulanmış tutarı girer.
VARSAYILAN_TUTAR = None

YAZMA = ("finans_duzenleme",)
_KURUS = Decimal("0.01")
_KOMISYON_HAREKETLERI = ("POS KOMİSYON", "GİDER FİŞİ", "POS KOMISYON GIDER")


def _q(tutar) -> Decimal:
    return Decimal(str(tutar or 0)).quantize(_KURUS, rounding=ROUND_HALF_UP)


def _kullanici() -> str:
    from database.session_manager import oturum

    return (
        getattr(oturum, "ad_soyad", None)
        or getattr(oturum, "kullanici_adi", None)
        or ""
    )[:80]


def sema_hazirla(bind=None) -> None:
    if bind is None:
        from database.database import company_db

        bind = getattr(company_db, "engine", None) or getattr(company_db, "_engine", None)
    if bind is None:
        return
    Base.metadata.create_all(
        bind=bind,
        tables=[GelirFisi.__table__, GelirFisiGecmisi.__table__],
    )


def etiket(kod: str | None) -> str:
    return ISLEM_ETIKETLERI.get((kod or "").upper(), kod or "—")


class GelirFisiService:
    VARSAYILAN_TUTAR = VARSAYILAN_TUTAR

    @staticmethod
    def mevduat_hesaplari():
        """Aktif mevduat/KMH alt hesapları (TL ve döviz, bütün bankalar)."""
        from database.models.finans import mevduat_kmh_turu_mu

        hesaplar = FinansService.alt_hesaplar_listele(aktif_only=True)
        sonuc = []
        for h in hesaplar:
            if (h.hesap_turu or "").upper() != "BANKA" or not mevduat_kmh_turu_mu(h.alt_hesap_turu):
                continue
            try:
                from sqlalchemy import inspect as sa_inspect

                if "banka_karti" not in sa_inspect(h).unloaded:
                    kart = h.banka_karti
                    h.banka_adi_gorunen = (kart.banka_adi if kart else "") or ""
            except Exception:
                pass
            sonuc.append(h)
        return sonuc

    @staticmethod
    def bakiye_onizleme(finans_hesap_id: int, net_tutar) -> dict:
        """Kayıt yazmadan mevcut bakiye → işlem sonrası bakiye. KMH limiti değişmez."""
        net = _q(net_tutar)
        if net <= 0:
            raise ValueError("Tutar sıfırdan büyük olmalıdır.")
        with get_session() as session:
            hesap = session.get(FinansHesabi, int(finans_hesap_id))
            if hesap is None:
                raise ValueError("Banka hesabı bulunamadı.")
            mevcut = FinansService.isletme_bakiyesi(hesap)
            limit = FinansService.kmh_limiti(hesap)
            pb = FinansService.hesap_pb(hesap)
        sonraki = _q(mevcut + net)
        from database.kmh_ay_sonu_plan_service import acik_kmh_borcu as kullanilan

        return {
            "mevcut": mevcut,
            "sonraki": sonraki,
            "limit": limit,
            "kullanilan_once": kullanilan(mevcut),
            "kullanilan_sonra": kullanilan(sonraki),
            "para_birimi": pb,
        }

    @staticmethod
    def kaydet(veriler: dict) -> GelirFisi:
        yazma_zorunlu(*YAZMA)
        sema_hazirla()
        with get_session() as session:
            fis = GelirFisiService._kaydet_yaz(session, veriler)
            fis_id = int(fis.id)
        return GelirFisiService.getir(fis_id)

    @staticmethod
    def guncelle(fisi_id: int, veriler: dict) -> GelirFisi:
        yazma_zorunlu(*YAZMA)
        sema_hazirla()
        with get_session() as session:
            fis = session.get(GelirFisi, int(fisi_id))
            if fis is None:
                raise ValueError("Gelir fişi bulunamadı.")
            if (fis.durum or "") == "IPTAL":
                raise ValueError("İptal edilmiş gelir fişi düzenlenemez.")
            belge = fis.belge_no
            once = GelirFisiService._ozet_metni(fis)
            GelirFisiService._etkileri_sil(session, belge)
            hesap, hizmet, kesinti_hizmet, net, brut, kesinti, kur, tl, kesinti_tl, pb, bagli = (
                GelirFisiService._dogrula(session, veriler, haric_fis_id=int(fis.id))
            )
            GelirFisiService._fis_doldur(
                fis,
                veriler,
                hesap=hesap,
                hizmet=hizmet,
                kesinti_hizmet=kesinti_hizmet,
                net=net,
                brut=brut,
                kesinti=kesinti,
                kur=kur,
                tl=tl,
                kesinti_tl=kesinti_tl,
                pb=pb,
                bagli=bagli,
            )
            fis.updated_by = _kullanici() or None
            fis.updated_at = datetime.now()
            GelirFisiService._etkileri_yaz(
                session,
                fis,
                hesap=hesap,
                hizmet=hizmet,
                kesinti_hizmet=kesinti_hizmet,
                net=net,
                brut=brut,
                kesinti=kesinti,
                kur=kur,
                tl=tl,
            )
            GelirFisiService._gecmis(session, fis, "GUNCELLE", f"{once} → {GelirFisiService._ozet_metni(fis)}")
            session.flush()
            fis_id = int(fis.id)
        return GelirFisiService.getir(fis_id)

    @staticmethod
    def kalici_sil(fisi_id: int, neden: str) -> dict:
        yazma_zorunlu(*YAZMA)
        sema_hazirla()
        neden = (neden or "").strip()
        if not neden:
            raise ValueError("Silme nedeni yazın.")
        with get_session() as session:
            fis = session.get(GelirFisi, int(fisi_id))
            if fis is None:
                raise ValueError("Gelir fişi bulunamadı.")
            belge = fis.belge_no
            hesap_id = int(fis.finans_hesap_id)
            GelirFisiService._gecmis(
                session,
                fis,
                "SIL",
                f"{GelirFisiService._ozet_metni(fis)} | neden: {neden[:240]}",
            )
            GelirFisiService._etkileri_sil(session, belge)
            if session.get(FinansBelgeNoRezerv, belge) is None:
                session.add(
                    FinansBelgeNoRezerv(
                        belge_no=belge,
                        evrak_turu="GELIR_FISI",
                        silme_zamani=datetime.now(),
                        neden=neden[:300],
                        kullanici=_kullanici() or None,
                    )
                )
            session.delete(fis)
            session.flush()
            kalan_har = session.scalar(
                select(func.count())
                .select_from(FinansHareketi)
                .where(FinansHareketi.belge_no == belge, FinansHareketi.hareket_turu == HAREKET_TURU)
            )
            kalan_hiz = session.scalar(
                select(func.count())
                .select_from(HizmetHareketi)
                .where(HizmetHareketi.belge_no == belge, HizmetHareketi.hareket_turu == HAREKET_TURU)
            )
            if int(kalan_har or 0) or int(kalan_hiz or 0):
                raise ValueError("Gelir fişine ait hareketler silinemedi. Kayıt geri alındı.")
        return {"belge_no": belge, "finans_hesap_id": hesap_id}

    @staticmethod
    def getir(fisi_id: int) -> GelirFisi | None:
        sema_hazirla()
        with get_session() as session:
            fis = session.scalar(
                select(GelirFisi)
                .where(GelirFisi.id == int(fisi_id))
            )
            if fis is None:
                return None
            hesap = session.scalar(
                select(FinansHesabi)
                .where(FinansHesabi.id == int(fis.finans_hesap_id))
                .options(
                    selectinload(FinansHesabi.banka_karti),
                    selectinload(FinansHesabi.hareketler),
                )
            )
            hizmet = session.get(HizmetKarti, int(fis.hizmet_id)) if fis.hizmet_id else None
            if hesap is not None:
                kart = hesap.banka_karti
                hesap.banka_adi_gorunen = (kart.banka_adi if kart else "") or ""
                list(hesap.hareketler or [])
            fis.finans_hesap = hesap
            fis.hizmet = hizmet
            return fis

    @staticmethod
    def belge_no_ile(belge_no: str) -> GelirFisi | None:
        """Yalnız belge numarası birebir eşleşen fiş. Önek veya ek aramaz."""
        no = (belge_no or "").strip()
        if not no:
            return None
        sema_hazirla()
        with get_session() as session:
            fis = session.scalar(select(GelirFisi).where(GelirFisi.belge_no == no))
            if fis is None:
                return None
            return GelirFisiService.getir(int(fis.id))

    @staticmethod
    def birebir_id(belge_no: str) -> int | None:
        no = (belge_no or "").strip()
        if not no:
            return None
        sema_hazirla()
        with get_session() as session:
            bulunan = list(
                session.scalars(select(GelirFisi.id).where(GelirFisi.belge_no == no)).all()
            )
        if len(bulunan) > 1:
            raise ValueError(
                f"{no} birden fazla gelir fişinde geçiyor. Başka evrak açılmadı."
            )
        return int(bulunan[0]) if bulunan else None

    @staticmethod
    def onceki_duzeltme_toplami(session, *, bagli_belge_no: str | None, bagli_hareket_id: int | None, haric_fis_id: int | None = None) -> Decimal:
        kosul = []
        if bagli_belge_no:
            kosul.append(GelirFisi.bagli_belge_no == bagli_belge_no)
        if bagli_hareket_id:
            kosul.append(GelirFisi.bagli_hareket_id == int(bagli_hareket_id))
        if not kosul:
            return Decimal("0")
        from sqlalchemy import or_

        q = select(GelirFisi).where(
            GelirFisi.durum != "IPTAL",
            GelirFisi.islem_turu.in_(KOMISYON_TURLERI),
            or_(*kosul),
        )
        toplam = Decimal("0")
        for fis in session.scalars(q).all():
            if haric_fis_id and int(fis.id) == int(haric_fis_id):
                continue
            toplam += _q(fis.tutar)
        return toplam

    @staticmethod
    def _faiz_pb_ve_tl(fis) -> tuple[Decimal, Decimal, str]:
        pb = (fis.para_birimi or "TRY").upper()
        if fis.brut_tutar is not None:
            pb_tutar = _q(fis.brut_tutar)
        else:
            pb_tutar = _q(fis.tutar)
        if pb == "TRY":
            tl = pb_tutar
        elif fis.brut_tutar is None:
            tl = _q(fis.tl_karsiligi)
        else:
            tl = _q(pb_tutar * Decimal(str(fis.kur or 0)))
        return pb_tutar, tl, pb

    @staticmethod
    def faiz_geliri_kayitlari(baslangic: date, bitis: date) -> list[dict]:
        """Faiz / diğer banka geliri fişleri. Tutar, faiz_geliri_tl ile aynıdır."""
        sema_hazirla()
        with get_session() as session:
            fisler = list(
                session.scalars(
                    select(GelirFisi)
                    .where(
                        GelirFisi.durum != "IPTAL",
                        GelirFisi.islem_turu.not_in(KOMISYON_TURLERI),
                        GelirFisi.tarih >= baslangic,
                        GelirFisi.tarih <= bitis,
                    )
                    .options(selectinload(GelirFisi.finans_hesap).selectinload(FinansHesabi.banka_karti))
                ).all()
            )
            kart_ids = {int(f.hizmet_id) for f in fisler if f.hizmet_id}
            kartlar = {
                int(k.id): k
                for k in session.scalars(select(HizmetKarti).where(HizmetKarti.id.in_(kart_ids or [-1]))).all()
            }
            kayitlar = []
            for fis in fisler:
                pb_tutar, tl, pb = GelirFisiService._faiz_pb_ve_tl(fis)
                hesap = fis.finans_hesap
                kart = hesap.banka_karti if hesap is not None else None
                banka = (kart.banka_adi if kart else "") or ""
                hesap_ad = (hesap.hesap_adi if hesap else "") or ""
                hizmet = kartlar.get(int(fis.hizmet_id)) if fis.hizmet_id else None
                # Yeni gelir türü, bağlı gelir hesabıyla doğrulanır.
                if fis.islem_turu not in GELIR_TURLERI and (
                    hizmet is None or (hizmet.hizmet_turu or "").upper() != "GELIR"
                ):
                    continue
                hesap_etiket = " — ".join(p for p in (banka, hesap_ad) if p) or "—"
                kart_etiket = (
                    f"{hizmet.hizmet_kodu} — {hizmet.hizmet_adi}" if hizmet else etiket(fis.islem_turu)
                )
                kayitlar.append(
                    {
                        "tarih": fis.tarih,
                        "evrak_turu": "Gelir fişi",
                        "belge_no": fis.belge_no or "",
                        "cari_banka": hesap_etiket,
                        "hesap": kart_etiket,
                        "aciklama": fis.aciklama or etiket(fis.islem_turu),
                        "belge_tutar": pb_tutar,
                        "katki": tl,
                        "pb": pb,
                        "tl": tl,
                        "sube_id": fis.sube_id,
                        "gelir_turu": etiket(fis.islem_turu),
                        "ac": {
                            "modul": "gelir_fis",
                            "id": int(fis.id),
                            "belge_no": fis.belge_no or "",
                        },
                    }
                )
        kayitlar.sort(key=lambda r: (r["tarih"] or date.min, r["belge_no"], r["ac"]["id"]))
        return kayitlar

    @staticmethod
    def faiz_geliri_tl(baslangic: date, bitis: date) -> Decimal:
        """Faiz ve diğer banka geliri — net satışa eklenmez, TL karşılığı."""
        toplam = Decimal("0")
        for kayit in GelirFisiService.faiz_geliri_kayitlari(baslangic, bitis):
            toplam += kayit["tl"]
        return _q(toplam)

    @staticmethod
    def gider_rapor_satirlari(baslangic: date, bitis: date, session=None) -> list[dict]:
        """Komisyon düzeltmesi gideri azaltır; kesinti gideri artırır. Faiz burada yoktur."""
        if session is not None:
            return GelirFisiService._gider_rapor_satirlari(baslangic, bitis, session)
        sema_hazirla()
        with get_session() as session:
            return GelirFisiService._gider_rapor_satirlari(baslangic, bitis, session)

    @staticmethod
    def _gider_rapor_satirlari(baslangic: date, bitis: date, session) -> list[dict]:
        from database.gider_rapor_service import GiderRaporService

        satirlar = []
        fisler = list(
            session.scalars(
                select(GelirFisi).where(
                    GelirFisi.durum != "IPTAL",
                    GelirFisi.tarih >= baslangic,
                    GelirFisi.tarih <= bitis,
                )
            ).all()
        )
        kart_ids = set()
        for fis in fisler:
            if fis.hizmet_id:
                kart_ids.add(int(fis.hizmet_id))
            if fis.kesinti_hizmet_id:
                kart_ids.add(int(fis.kesinti_hizmet_id))
        kartlar = {
            int(k.id): k
            for k in session.scalars(
                select(HizmetKarti).where(HizmetKarti.id.in_(kart_ids or [-1]))
            ).all()
        }
        for fis in fisler:
                tur = (fis.islem_turu or "").upper()
                if tur in KOMISYON_TURLERI:
                    kart = kartlar.get(int(fis.hizmet_id))
                    sinif = GiderRaporService.kart_siniflandirma(kart) if kart else GiderRaporService.kart_siniflandirma(None)
                    net = -_q(fis.tl_karsiligi if (fis.para_birimi or "TRY").upper() != "TRY" else fis.tutar)
                    satirlar.append(
                        {
                            "kaynak": "gelir_fis_komisyon",
                            "sube_id": fis.sube_id,
                            "kaynak_id": fis.id,
                            "satir_id": fis.id,
                            "belge_no": fis.belge_no,
                            "tarih": fis.tarih,
                            "vade": fis.tarih,
                            "cari_id": None,
                            "cari_ad": fis.aciklama or etiket(tur),
                            "net": net,
                            "vergi": Decimal("0"),
                            "brut": net,
                            "iade": True,
                            "muhasebe_durum": "",
                            "gider_turu": tur,
                            "bagli_belge_no": fis.bagli_belge_no or "",
                            **sinif,
                        }
                    )
                kesinti = _q(fis.kesinti_tutar)
                if kesinti > 0 and fis.kesinti_hizmet_id:
                    kart = kartlar.get(int(fis.kesinti_hizmet_id))
                    sinif = GiderRaporService.kart_siniflandirma(kart) if kart else GiderRaporService.kart_siniflandirma(None)
                    if (fis.para_birimi or "TRY").upper() == "TRY":
                        net = kesinti
                    else:
                        net = _q(fis.kesinti_tl or kesinti * Decimal(str(fis.kur or 0)))
                    satirlar.append(
                        {
                            "kaynak": "gelir_fis_kesinti",
                            "sube_id": fis.sube_id,
                            "kaynak_id": fis.id,
                            "satir_id": fis.id,
                            "belge_no": fis.belge_no,
                            "tarih": fis.tarih,
                            "vade": fis.tarih,
                            "cari_id": None,
                            "cari_ad": "Faiz kesintisi",
                            "net": net,
                            "vergi": Decimal("0"),
                            "brut": net,
                            "iade": False,
                            "muhasebe_durum": "",
                            "gider_turu": "FAIZ_KESINTI",
                            "bagli_belge_no": fis.belge_no,
                            **sinif,
                        }
                    )
        return satirlar

    @staticmethod
    def _kaydet_yaz(session, veriler: dict) -> GelirFisi:
        anahtar = (veriler.get("istek_anahtari") or "").strip()[:64] or None
        if anahtar:
            onceki = session.scalar(select(GelirFisi).where(GelirFisi.istek_anahtari == anahtar))
            if onceki is not None:
                return onceki
        hesap, hizmet, kesinti_hizmet, net, brut, kesinti, kur, tl, kesinti_tl, pb, bagli = (
            GelirFisiService._dogrula(session, veriler)
        )
        from database.sube_service import SubeService

        belge_no = (veriler.get("belge_no") or "").strip() or FinansService._finans_belge_no(session, BELGE_ONEK)
        if session.scalar(select(GelirFisi.id).where(GelirFisi.belge_no == belge_no)):
            raise ValueError(f"{belge_no} zaten kullanılıyor.")
        sube_id = SubeService.transaction_subesi(session, veriler.get("sube_id"))
        fis = GelirFisi(
            belge_no=belge_no,
            sube_id=sube_id,
            durum="AÇIK",
            istek_anahtari=anahtar,
            created_by=_kullanici() or None,
            created_at=datetime.now(),
        )
        GelirFisiService._fis_doldur(
            fis,
            veriler,
            hesap=hesap,
            hizmet=hizmet,
            kesinti_hizmet=kesinti_hizmet,
            net=net,
            brut=brut,
            kesinti=kesinti,
            kur=kur,
            tl=tl,
            kesinti_tl=kesinti_tl,
            pb=pb,
            bagli=bagli,
        )
        session.add(fis)
        GelirFisiService._etkileri_yaz(
            session,
            fis,
            hesap=hesap,
            hizmet=hizmet,
            kesinti_hizmet=kesinti_hizmet,
            net=net,
            brut=brut,
            kesinti=kesinti,
            kur=kur,
            tl=tl,
        )
        if session.scalar(
            select(func.count()).select_from(CariIslem).where(CariIslem.belge_no == fis.belge_no)
        ):
            raise ValueError("Gelir fişi cari hareketi oluşturamaz.")
        hareket_n = session.scalar(
            select(func.count())
            .select_from(FinansHareketi)
            .where(FinansHareketi.belge_no == fis.belge_no, FinansHareketi.hareket_turu == HAREKET_TURU)
        )
        if int(hareket_n or 0) != 1:
            raise ValueError("Gelir fişi banka hesabına tek giriş yazmalıdır.")
        GelirFisiService._gecmis(session, fis, "OLUSTUR", GelirFisiService._ozet_metni(fis))
        session.flush()
        return fis

    @staticmethod
    def _dogrula(session, veriler: dict, *, haric_fis_id: int | None = None):
        from database.models.finans import mevduat_kmh_turu_mu

        tarih = veriler.get("tarih")
        if not isinstance(tarih, date) or isinstance(tarih, datetime):
            raise ValueError("Tarih geçersiz.")
        if tarih > date.today():
            raise ValueError("Tarih gelecek olamaz.")
        tur = (veriler.get("islem_turu") or "").strip().upper()
        if tur not in ISLEM_TURLERI:
            raise ValueError("İşlem türü seçin.")
        if veriler.get("tutar") is None or str(veriler.get("tutar")).strip() == "":
            raise ValueError("Tutar girin.")
        net = _q(veriler.get("tutar"))
        if net <= 0:
            raise ValueError("Tutar sıfırdan büyük olmalıdır.")
        brut_ham = veriler.get("brut_tutar")
        kesinti_ham = veriler.get("kesinti_tutar")
        brut = _q(brut_ham) if brut_ham not in (None, "") else net
        kesinti = _q(kesinti_ham) if kesinti_ham not in (None, "") else Decimal("0")
        if kesinti < 0 or brut <= 0:
            raise ValueError("Brüt ve kesinti sıfırdan küçük olamaz.")
        if _q(brut - kesinti) != net:
            raise ValueError("Net banka girişi brüt tutardan kesinti düşülerek bulunmalıdır.")
        if kesinti > 0 and tur not in GELIR_TURLERI:
            raise ValueError("Kesinti yalnız faiz ve diğer banka gelirinde kullanılır.")
        hesap = session.scalar(
            select(FinansHesabi)
            .where(FinansHesabi.id == int(veriler["finans_hesap_id"]))
        )
        if hesap is None or not hesap.aktif:
            raise ValueError("Banka hesabı bulunamadı.")
        if (hesap.hesap_turu or "").upper() != "BANKA" or not mevduat_kmh_turu_mu(hesap.alt_hesap_turu):
            raise ValueError("Gelir fişi yalnız mevduat/KMH hesabına kaydedilir.")
        hizmet = session.get(HizmetKarti, int(veriler["hizmet_id"]))
        if hizmet is None or not hizmet.aktif:
            raise ValueError("Gelir veya gider kartı seçin.")
        hizmet_turu = (hizmet.hizmet_turu or "").upper()
        if tur in GELIR_TURLERI and hizmet_turu != "GELIR":
            raise ValueError("Faiz ve diğer banka geliri bir gelir kartına işlenir.")
        if tur in KOMISYON_TURLERI and hizmet_turu != "GIDER":
            raise ValueError("Komisyon iadesi ve düzeltmesi gider kartını azaltır; faiz geliri sayılmaz.")
        kesinti_hizmet = None
        if kesinti > 0:
            if not veriler.get("kesinti_hizmet_id"):
                raise ValueError("Kesinti için gider kartı seçin. Vergi oranı sabit uygulanmaz.")
            kesinti_hizmet = session.get(HizmetKarti, int(veriler["kesinti_hizmet_id"]))
            if kesinti_hizmet is None or not kesinti_hizmet.aktif:
                raise ValueError("Kesinti gider kartı seçin.")
            if (kesinti_hizmet.hizmet_turu or "").upper() != "GIDER":
                raise ValueError("Kesinti bir gider kartına yazılır.")
        pb = FinansService.hesap_pb(hesap)
        if pb == "TRY":
            kur = Decimal("1")
            tl = net
            kesinti_tl = kesinti
        else:
            if veriler.get("kur") in (None, ""):
                raise ValueError("Döviz hesabında kur girin.")
            kur = Decimal(str(veriler.get("kur"))).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
            if kur <= 0:
                raise ValueError("Kur sıfırdan büyük olmalıdır.")
            tl = _q(net * kur)
            kesinti_tl = _q(kesinti * kur)
        bagli_belge = (veriler.get("bagli_belge_no") or "").strip() or None
        bagli_hareket_id = veriler.get("bagli_hareket_id")
        bagli_hareket_id = int(bagli_hareket_id) if bagli_hareket_id else None
        if tur == KOMISYON_DUZELTME and not bagli_belge and not bagli_hareket_id:
            raise ValueError("Komisyon düzeltmesi için ilgili eski evrakı seçin.")
        if bagli_hareket_id or bagli_belge:
            bagli_belge, tavan = GelirFisiService._bagli_coz(
                session,
                hesap_id=int(hesap.id),
                bagli_belge_no=bagli_belge,
                bagli_hareket_id=bagli_hareket_id,
            )
        else:
            tavan = None
        if tur in KOMISYON_TURLERI and (bagli_belge or bagli_hareket_id):
            onceki = GelirFisiService.onceki_duzeltme_toplami(
                session,
                bagli_belge_no=bagli_belge,
                bagli_hareket_id=bagli_hareket_id,
                haric_fis_id=haric_fis_id,
            )
            if tavan is not None and _q(onceki + net) > tavan:
                raise ValueError(
                    f"Bu evraka bağlı önceki düzeltmeler ({onceki}) ile yeni tutar, "
                    f"bağlı komisyon tutarını ({tavan}) aşıyor. Aynı fark iki kez yazılmaz."
                )
            if tavan is None:
                ayni = session.scalar(
                    select(GelirFisi).where(
                        GelirFisi.durum != "IPTAL",
                        GelirFisi.islem_turu == tur,
                        GelirFisi.tutar == net,
                        GelirFisi.bagli_belge_no == bagli_belge,
                        GelirFisi.id != int(haric_fis_id or 0),
                    )
                )
                if ayni is not None and bagli_belge:
                    raise ValueError(
                        f"{bagli_belge} için {net} tutarında açık bir düzeltme zaten var ({ayni.belge_no})."
                    )
        return (
            hesap,
            hizmet,
            kesinti_hizmet,
            net,
            brut,
            kesinti,
            kur,
            tl,
            kesinti_tl,
            pb,
            {"belge_no": bagli_belge, "hareket_id": bagli_hareket_id},
        )

    @staticmethod
    def _bagli_coz(session, *, hesap_id: int, bagli_belge_no: str | None, bagli_hareket_id: int | None):
        tavan = None
        if bagli_hareket_id:
            har = session.get(FinansHareketi, int(bagli_hareket_id))
            if har is None or int(har.hesap_id) != int(hesap_id):
                raise ValueError("Bağlı banka hareketi bu hesapta bulunamadı.")
            if (har.hareket_turu or "") == HAREKET_TURU:
                raise ValueError("Düzeltme başka bir gelir fişinin hareketine bağlanamaz.")
            bagli_belge_no = (har.belge_no or bagli_belge_no or "").strip() or None
            if (har.hareket_turu or "") in _KOMISYON_HAREKETLERI:
                tavan = _q(har.tutar)
        if bagli_belge_no:
            gider = session.scalar(
                select(GiderFisi).where(
                    GiderFisi.belge_no == bagli_belge_no,
                    GiderFisi.durum != "IPTAL",
                )
            )
            if gider is not None:
                tavan = _q(gider.tutar)
            elif tavan is None:
                har = session.scalar(
                    select(FinansHareketi).where(
                        FinansHareketi.belge_no == bagli_belge_no,
                        FinansHareketi.hesap_id == int(hesap_id),
                        FinansHareketi.hareket_turu.in_(_KOMISYON_HAREKETLERI),
                    )
                )
                if har is not None:
                    tavan = _q(har.tutar)
        return bagli_belge_no, tavan

    @staticmethod
    def _fis_doldur(fis, veriler, *, hesap, hizmet, kesinti_hizmet, net, brut, kesinti, kur, tl, kesinti_tl, pb, bagli):
        fis.tarih = veriler["tarih"]
        fis.islem_turu = (veriler.get("islem_turu") or "").strip().upper()
        fis.tutar = net
        fis.brut_tutar = brut
        fis.kesinti_tutar = kesinti
        fis.finans_hesap_id = int(hesap.id)
        fis.hizmet_id = int(hizmet.id)
        fis.kesinti_hizmet_id = int(kesinti_hizmet.id) if kesinti_hizmet is not None else None
        fis.bagli_belge_no = bagli.get("belge_no")
        fis.bagli_hareket_id = bagli.get("hareket_id")
        fis.aciklama = (veriler.get("aciklama") or "").strip() or None
        fis.para_birimi = pb
        fis.kur = kur
        fis.tl_karsiligi = tl
        fis.kesinti_tl = kesinti_tl
        if not fis.sube_id and veriler.get("sube_id"):
            fis.sube_id = int(veriler["sube_id"])

    @staticmethod
    def _etkileri_yaz(session, fis, *, hesap, hizmet, kesinti_hizmet, net, brut, kesinti, kur, tl):
        """Tek banka girişi. Bağlı evrakın tutarı değiştirilmez."""
        bagli_once = None
        if fis.bagli_hareket_id:
            bagli = session.get(FinansHareketi, int(fis.bagli_hareket_id))
            bagli_once = _q(bagli.tutar) if bagli is not None else None
        elif fis.bagli_belge_no:
            bagli = session.scalar(
                select(FinansHareketi).where(
                    FinansHareketi.belge_no == fis.bagli_belge_no,
                    FinansHareketi.hesap_id == int(hesap.id),
                    FinansHareketi.hareket_turu != HAREKET_TURU,
                )
            )
            bagli_once = _q(bagli.tutar) if bagli is not None else None
        acik = fis.aciklama or f"{etiket(fis.islem_turu)} — {hizmet.hizmet_kodu} {hizmet.hizmet_adi}"
        session.add(
            FinansHareketi(
                hesap_id=int(hesap.id),
                tarih=fis.tarih,
                hareket_turu=HAREKET_TURU,
                belge_no=fis.belge_no,
                tutar=net,
                aciklama=acik[:500],
                kur=kur,
                kur_tarihi=fis.tarih,
                tl_karsiligi=tl,
            )
        )
        gelir_tutar = brut if (fis.islem_turu or "") in GELIR_TURLERI else net
        isaret = 1 if (fis.islem_turu or "") in GELIR_TURLERI or (fis.islem_turu or "") in KOMISYON_TURLERI else 1
        # Komisyonda +1, gider kartındaki gideri azaltan iade yönüdür (yeni satış değildir).
        session.add(
            HizmetHareketi(
                hizmet_id=int(hizmet.id),
                tarih=fis.tarih,
                hareket_turu=HAREKET_TURU,
                belge_no=fis.belge_no,
                miktar=Decimal("1"),
                birim_fiyat=gelir_tutar,
                kdv_orani=Decimal("0"),
                tutar=gelir_tutar,
                isaret=isaret,
                cari_id=None,
                aciklama=acik[:500],
            )
        )
        if kesinti_hizmet is not None and kesinti > 0:
            session.add(
                HizmetHareketi(
                    hizmet_id=int(kesinti_hizmet.id),
                    tarih=fis.tarih,
                    hareket_turu=HAREKET_TURU,
                    belge_no=fis.belge_no,
                    miktar=Decimal("1"),
                    birim_fiyat=kesinti,
                    kdv_orani=Decimal("0"),
                    tutar=kesinti,
                    isaret=-1,
                    cari_id=None,
                    aciklama=f"Kesinti — {fis.belge_no}",
                )
            )
        session.flush()
        if bagli_once is not None:
            if fis.bagli_hareket_id:
                bagli = session.get(FinansHareketi, int(fis.bagli_hareket_id))
            else:
                bagli = session.scalar(
                    select(FinansHareketi).where(
                        FinansHareketi.belge_no == fis.bagli_belge_no,
                        FinansHareketi.hesap_id == int(hesap.id),
                        FinansHareketi.hareket_turu != HAREKET_TURU,
                    )
                )
            if bagli is not None and _q(bagli.tutar) != bagli_once:
                raise ValueError("Bağlı evrakın banka tutarı değiştirilemez. Kayıt geri alındı.")

    @staticmethod
    def _etkileri_sil(session, belge_no: str) -> None:
        session.execute(
            delete(FinansHareketi).where(
                FinansHareketi.belge_no == belge_no,
                FinansHareketi.hareket_turu == HAREKET_TURU,
            )
        )
        session.execute(
            delete(HizmetHareketi).where(
                HizmetHareketi.belge_no == belge_no,
                HizmetHareketi.hareket_turu == HAREKET_TURU,
            )
        )
        session.flush()

    @staticmethod
    def _gecmis(session, fis: GelirFisi, islem: str, ozet: str) -> None:
        session.add(
            GelirFisiGecmisi(
                gelir_fisi_id=int(fis.id) if fis.id else None,
                belge_no=fis.belge_no,
                islem=islem,
                kullanici=_kullanici() or None,
                zaman=datetime.now(),
                ozet=(ozet or "")[:2000],
            )
        )

    @staticmethod
    def _ozet_metni(fis: GelirFisi) -> str:
        return (
            f"{fis.belge_no} {etiket(fis.islem_turu)} {fis.tarih} "
            f"net={fis.tutar} {fis.para_birimi} hesap={fis.finans_hesap_id}"
        )
