"""Faturadan başlatılan kart ödemesinin hedef faturaya bağlanması ve yetim ödeme kaldırma."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import inspect, select, text

from database.database import get_session
from database.models.alis_faturasi import AlisFaturasi
from database.models.cari import CariIslem, CariKapatma, SatisHareketi
from database.models.finans import FinansHareketi, KrediKartiOdeme

KURUS = Decimal("0.01")


def _d(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(KURUS)


def _indeks_var(insp, tablo: str, ad: str) -> bool:
    try:
        return any((ix.get("name") or "") == ad for ix in insp.get_indexes(tablo))
    except Exception:
        return False


_SEMA_HAZIR_BAG = None


def schema_hazirla(hedef_engine=None, connection=None) -> None:
    global _SEMA_HAZIR_BAG
    if hedef_engine is None and connection is not None:
        hedef_engine = connection.engine
    if hedef_engine is None:
        import database.database as veritabani

        hedef_engine = veritabani.engine
    hedef = hedef_engine
    if hedef is not None and _SEMA_HAZIR_BAG is hedef:
        return
    insp = inspect(connection if connection is not None else hedef)
    degisti = False

    def calistir(sql: str) -> None:
        # Açık fatura oturumu varken ikinci bağlantı SQLite yazma kilidine takılır.
        nonlocal degisti
        degisti = True
        if connection is not None:
            connection.execute(text(sql))
            return
        with hedef.begin() as bag:
            bag.execute(text(sql))

    if insp.has_table("cari_islemleri"):
        cari_sutun = {s["name"] for s in insp.get_columns("cari_islemleri")}
        if "istek_anahtari" not in cari_sutun:
            calistir('ALTER TABLE "cari_islemleri" ADD COLUMN "istek_anahtari" VARCHAR(80)')
        if not _indeks_var(insp, "cari_islemleri", "ux_cari_islem_istek"):
            calistir(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_cari_islem_istek "
                'ON "cari_islemleri" ("istek_anahtari")'
            )
    if not insp.has_table("kredi_karti_odemeleri"):
        return
    sutunlar = {s["name"] for s in insp.get_columns("kredi_karti_odemeleri")}
    eklenecek = {
        "kaynak_fatura_turu": "VARCHAR(30)",
        "kaynak_fatura_id": "INTEGER",
        "istek_anahtari": "VARCHAR(80)",
    }
    eksik = [(ad, tip) for ad, tip in eklenecek.items() if ad not in sutunlar]
    for ad, tip in eksik:
        calistir(f'ALTER TABLE "kredi_karti_odemeleri" ADD COLUMN "{ad}" {tip}')
    if eksik or not _indeks_var(insp, "kredi_karti_odemeleri", "ux_kko_istek_anahtari"):
        calistir(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_kko_istek_anahtari "
            'ON "kredi_karti_odemeleri" ("istek_anahtari")'
        )
    if not degisti and getattr(getattr(hedef, "dialect", None), "name", "") == "postgresql":
        _SEMA_HAZIR_BAG = hedef


def _fatura_yukle(session, fatura_id: int, tur: str):
    tur_u = (tur or "ALIS").upper()
    if tur_u in ("HIZMET", "HIZMET_FATURA", "GIDER", "GELIR"):
        from database.models.hizmet_faturasi import HizmetFaturasi

        fatura = session.get(HizmetFaturasi, int(fatura_id))
        if fatura is None:
            raise ValueError("Hizmet faturası bulunamadı.")
        return fatura, "HIZMET"
    fatura = session.get(AlisFaturasi, int(fatura_id))
    if fatura is None:
        raise ValueError("Alış faturası bulunamadı.")
    return fatura, "ALIS"


def fatura_kalan(session, fatura_id: int, *, cari_id: int | None = None, tur: str = "ALIS") -> dict[str, Any]:
    fatura, tur_u = _fatura_yukle(session, int(fatura_id), tur)
    if cari_id is not None and int(fatura.cari_id) != int(cari_id):
        raise ValueError("Ödeme bu faturanın carisine ait değil.")
    if (fatura.durum or "") == "İPTAL":
        raise ValueError("İptal faturaya ödeme bağlanamaz.")
    hareket = session.scalar(
        select(SatisHareketi).where(
            SatisHareketi.belge_no == fatura.fatura_no,
            SatisHareketi.cari_id == int(fatura.cari_id),
        )
    )
    kalan = abs(_d(hareket.kalan_acik_tutar)) if hareket is not None else abs(_d(fatura.tl_genel_toplam))
    return {
        "fatura": fatura,
        "tur": tur_u,
        "hareket": hareket,
        "kalan": kalan,
        "toplam": abs(_d(fatura.tl_genel_toplam)),
    }


def faturaya_tahsis_et(session, odeme: KrediKartiOdeme) -> Decimal:
    """Kaynak faturası belli ödemeyi yalnız o faturanın açığına uygular. FIFO yapmaz."""
    if not odeme.kaynak_fatura_id:
        return Decimal("0")
    tur = (odeme.kaynak_fatura_turu or "").upper()
    if tur not in ("ALIS", "HIZMET", "HIZMET_FATURA"):
        return Decimal("0")
    bilgi = fatura_kalan(
        session,
        int(odeme.kaynak_fatura_id),
        cari_id=int(odeme.cari_id),
        tur=odeme.kaynak_fatura_turu or "ALIS",
    )
    hareket = bilgi["hareket"]
    if hareket is None or bilgi["kalan"] <= 0:
        return Decimal("0")
    mevcut = session.scalar(
        select(CariKapatma.id).where(
            CariKapatma.kaynak_belge_no == odeme.belge_no,
            CariKapatma.hedef_hareket_id == int(hareket.id),
            CariKapatma.iptal.is_(False),
        )
    )
    if mevcut is not None:
        return Decimal("0")
    pay = min(_d(odeme.tutar), bilgi["kalan"])
    if pay <= 0:
        return Decimal("0")
    from database.acik_kalem_service import AcikKalemService

    sonuc = AcikKalemService.kapat(
        session,
        int(odeme.cari_id),
        pay,
        belge_no=odeme.belge_no,
        kaynak_tur="ODEME",
        tarih=odeme.tarih or date.today(),
        dagitim=[(int(hareket.id), pay)],
        fifo=False,
        dagitim_yontem="BAGLI",
    )
    return _d(sonuc.kapanan)


def fatura_odemelerini_listele(fatura_id: int) -> list[dict[str, Any]]:
    from database.kapatma_izleme_service import fatura_odeme_ozeti

    schema_hazirla()
    ozet = fatura_odeme_ozeti(int(fatura_id), "ALIS")
    satirlar = []
    gorulen: set[str] = set()
    for k in ozet.get("kapatanlar") or []:
        belge = str(k.get("belge_no") or "")
        anahtar = f"{belge}|{k.get('kayit_id')}"
        if anahtar in gorulen:
            continue
        gorulen.add(anahtar)
        satirlar.append(
            {
                "kayitli": True,
                "kayit_id": k.get("kayit_id"),
                "odeme_tarihi": k.get("tarih"),
                "tutar": _d(k.get("pay")),
                "odeme_sekli": k.get("odeme_sekli") or k.get("evrak_turu") or "",
                "hesap": k.get("hesap") or "",
                "belge_no": belge,
                "durum": k.get("durum") or "Geçerli",
                "aciklama": k.get("aciklama") or "",
                "cari_islem_id": k.get("cari_islem_id"),
            }
        )
    return satirlar


def yetim_odeme_ozeti(belge_no: str) -> dict[str, Any]:
    bn = (belge_no or "").strip()
    if not bn:
        raise ValueError("Belge no gerekli.")
    with get_session() as session:
        kko = session.scalar(select(KrediKartiOdeme).where(KrediKartiOdeme.belge_no == bn))
        if kko is not None:
            raise ValueError("Bu belgenin kart ödeme kaydı var; yetim kaldırma kullanılmaz.")
        finans = session.scalar(
            select(FinansHareketi.id).where(
                (FinansHareketi.belge_no == bn) | (FinansHareketi.belge_no.like(f"{bn}-T%"))
            )
        )
        if finans is not None:
            raise ValueError("Bu belgenin finans hareketi var; yetim kaldırma kullanılmaz.")
        islemler = list(session.scalars(select(CariIslem).where(CariIslem.belge_no == bn)).all())
        if not islemler:
            raise ValueError("Yetim ödeme hareketi bulunamadı.")
        kapatmalar = list(
            session.scalars(
                select(CariKapatma).where(
                    CariKapatma.kaynak_belge_no == bn,
                    CariKapatma.iptal.is_(False),
                )
            ).all()
        )
        return {
            "belge_no": bn,
            "cari_islem_ids": [int(i.id) for i in islemler],
            "cari_id": int(islemler[0].cari_id),
            "tutar": sum((_d(i.borc) + _d(i.alacak) for i in islemler), Decimal("0")),
            "hesap": islemler[0].hesap_adi or "",
            "kapatmalar": [
                {
                    "id": int(k.id),
                    "hedef_belge_no": k.hedef_belge_no,
                    "tutar": str(_d(k.tutar)),
                }
                for k in kapatmalar
            ],
            "kart_borcu": "0.00",
            "finans_hareketi": False,
        }


def yetim_odeme_kaldir(belge_no: str, neden: str, *, istek_anahtari: str | None = None) -> dict[str, Any]:
    from database.access import yazma_zorunlu
    from database.acik_kalem_service import AcikKalemService
    from database.gider_kart_odeme_service import _belge_no_rezerve_et
    from database.user_audit import audit_document

    yazma_zorunlu("finans_duzenleme")
    neden = (neden or "").strip()
    if not neden:
        raise ValueError("Kaldırma nedeni yazın.")
    ozet = yetim_odeme_ozeti(belge_no)
    with get_session() as session:
        if session.scalar(select(KrediKartiOdeme.id).where(KrediKartiOdeme.belge_no == ozet["belge_no"])):
            raise ValueError("Kart ödeme kaydı oluşmuş; yetim kaldırma durdu.")
        AcikKalemService.belge_geri_al(
            session, int(ozet["cari_id"]), ozet["belge_no"], neden=neden
        )
        for islem_id in ozet["cari_islem_ids"]:
            islem = session.get(CariIslem, int(islem_id))
            if islem is not None and islem.belge_no == ozet["belge_no"]:
                session.delete(islem)
        _belge_no_rezerve_et(session, ozet["belge_no"], evrak_turu="KKO", neden=neden)
        session.flush()
    try:
        audit_document(
            "YETIM_ODEME_KALDIR",
            modul="finans",
            kayit_id=",".join(str(i) for i in ozet["cari_islem_ids"]),
            belge_no=ozet["belge_no"],
            eski=ozet,
            aciklama=neden,
        )
    except Exception:
        pass
    ozet["kaldirildi"] = True
    ozet["istek_anahtari"] = istek_anahtari
    return ozet


def bekleyenleri_bagla(session, fatura_id: int, tur: str = "ALIS") -> None:
    """Açık kalem oluştuktan sonra, bu faturaya bağlı ve henüz tahsis edilmemiş kart ödemelerini uygular."""
    tur_u = "HIZMET" if (tur or "").upper() in ("HIZMET", "HIZMET_FATURA", "GIDER", "GELIR") else "ALIS"
    schema_hazirla(connection=session.connection())
    odemeler = list(
        session.scalars(
            select(KrediKartiOdeme).where(
                KrediKartiOdeme.kaynak_fatura_id == int(fatura_id),
                KrediKartiOdeme.durum == "AÇIK",
            )
        ).all()
    )
    for odeme in odemeler:
        kayitli_tur = (odeme.kaynak_fatura_turu or "").upper()
        if tur_u == "ALIS" and kayitli_tur not in ("", "ALIS"):
            continue
        if tur_u == "HIZMET" and kayitli_tur not in ("HIZMET", "HIZMET_FATURA"):
            continue
        mevcut = session.scalar(
            select(CariKapatma.id).where(
                CariKapatma.kaynak_belge_no == odeme.belge_no,
                CariKapatma.iptal.is_(False),
            )
        )
        if mevcut is not None:
            continue
        faturaya_tahsis_et(session, odeme)


def fatura_odeme_kaldir(belge_no: str, neden: str) -> dict[str, Any]:
    """Kayıtlı kart ödemesini veya kanıtlanmış yetim satırı gerçek servisle kaldırır."""
    bn = (belge_no or "").strip()
    neden = (neden or "").strip()
    if not bn or not neden:
        raise ValueError("Belge ve kaldırma nedeni gerekli.")
    with get_session() as session:
        kko = session.scalar(select(KrediKartiOdeme).where(KrediKartiOdeme.belge_no == bn))
    if kko is not None:
        from database.gider_kart_odeme_service import kk_odeme_kalici_sil

        return kk_odeme_kalici_sil(kk_odeme_belge_no=bn, neden=neden)
    return yetim_odeme_kaldir(bn, neden)


def istek_ile_odeme(istek_anahtari: str | None) -> dict[str, Any] | None:
    anahtar = (istek_anahtari or "").strip()
    if not anahtar:
        return None
    schema_hazirla()
    with get_session() as session:
        odeme = session.scalar(select(KrediKartiOdeme).where(KrediKartiOdeme.istek_anahtari == anahtar))
        if odeme is None:
            return None
        return {
            "belge_no": odeme.belge_no,
            "tutar": _d(odeme.tutar),
            "odeme_id": int(odeme.id),
            "tekrar": True,
        }


def aray_mukerrer_onar(*, uygula: bool = False) -> dict[str, Any]:
    """ARAY000154 için kanıtlanmış zinciri bir kez düzeltir. Tekrarında bakiye değişmez."""
    from database.access import yazma_zorunlu
    from database.acik_kalem_service import AcikKalemService
    from database.gider_kart_odeme_service import _belge_no_rezerve_et
    from database.user_audit import audit_document

    if uygula:
        yazma_zorunlu("finans_duzenleme")
    schema_hazirla()
    with get_session() as session:
        fatura = session.scalar(select(AlisFaturasi).where(AlisFaturasi.fatura_no == "ARAY000154"))
        if fatura is None or int(fatura.id) != 744 or int(fatura.cari_id) != 356:
            raise ValueError("ARAY000154 kimliği beklenen kayıtla eşleşmiyor.")
        if _d(fatura.tl_genel_toplam) != Decimal("2146.40") or not fatura.onaylandi:
            raise ValueError("ARAY000154 tutarı veya onay durumu değişmiş; düzeltme durdu.")
        gercek = session.get(CariIslem, 4562)
        yetim = session.get(CariIslem, 4563)
        kko = session.get(KrediKartiOdeme, 674)
        kalem = session.scalar(
            select(SatisHareketi).where(
                SatisHareketi.belge_no == "ARAY000154",
                SatisHareketi.cari_id == 356,
            )
        )
        eski = session.get(SatisHareketi, 1401)
        kap_gercek = session.get(CariKapatma, 8539)
        kap_yetim = session.get(CariKapatma, 8540)
        if (
            kko is None
            or kko.belge_no != "KKO-2026-0083"
            or gercek is None
            or gercek.belge_no != "KKO-2026-0083"
            or kalem is None
            or eski is None
            or eski.belge_no != "EVB-AF-15215"
        ):
            raise ValueError("Gerçek ödeme zinciri beklenen kimliklerle eşleşmiyor.")
        aktif_hedef = session.scalar(
            select(CariKapatma).where(
                CariKapatma.cari_id == 356,
                CariKapatma.kaynak_belge_no == "KKO-2026-0083",
                CariKapatma.hedef_belge_no == "ARAY000154",
                CariKapatma.iptal.is_(False),
            )
        )
        aktif_yetim = session.scalar(
            select(CariKapatma.id).where(
                CariKapatma.kaynak_belge_no == "KKO-2026-0084",
                CariKapatma.iptal.is_(False),
            )
        )
        zaten = (
            yetim is None
            and aktif_yetim is None
            and aktif_hedef is not None
            and _d(aktif_hedef.tutar) == Decimal("2146.40")
            and abs(_d(kalem.kalan_acik_tutar)) == Decimal("0.00")
            and int(kko.kaynak_fatura_id or 0) == 744
        )
        rapor = {
            "zaten_uygulanmis": bool(zaten),
            "korunan": "KKO-2026-0083",
            "korunan_kko_id": 674,
            "korunan_cari_islem_id": 4562,
            "kaldirilan": "KKO-2026-0084",
            "kaldirilan_cari_islem_id": 4563,
            "fatura_kalan_once": str(abs(_d(kalem.kalan_acik_tutar))),
            "eski_fatura_kalan_once": str(_d(eski.kalan_acik_tutar)),
        }
        if zaten or not uygula:
            rapor["uygulandi"] = False
            return rapor
        if yetim is None or yetim.belge_no != "KKO-2026-0084":
            raise ValueError("Yetim ödeme satırı beklenen kimlikle eşleşmiyor.")
        if kap_gercek is None or kap_gercek.kaynak_belge_no != "KKO-2026-0083" or kap_gercek.iptal:
            raise ValueError("Gerçek ödemenin tahsisi beklenen kayıt değil.")
        if kap_yetim is None or kap_yetim.kaynak_belge_no != "KKO-2026-0084" or kap_yetim.iptal:
            raise ValueError("Yetim ödemenin tahsisi beklenen kayıt değil.")
        if session.scalar(select(KrediKartiOdeme.id).where(KrediKartiOdeme.belge_no == "KKO-2026-0084")):
            raise ValueError("KKO-2026-0084 ana kaydı oluşmuş; yetim kaldırma durdu.")

        AcikKalemService.belge_geri_al(
            session, 356, "KKO-2026-0084", neden="ARAY000154 mükerrer yetim ödeme"
        )
        session.delete(yetim)
        _belge_no_rezerve_et(
            session, "KKO-2026-0084", evrak_turu="KKO", neden="ARAY000154 mükerrer yetim ödeme"
        )
        AcikKalemService.belge_geri_al(
            session, 356, "KKO-2026-0083", neden="ARAY000154 yanlış eski fatura tahsisi"
        )
        session.flush()
        kko.kaynak_fatura_turu = "ALIS"
        kko.kaynak_fatura_id = 744
        kapanan = faturaya_tahsis_et(session, kko)
        if kapanan != Decimal("2146.40"):
            raise ValueError(f"ARAY000154 tahsisi beklenen tutarda değil: {kapanan}")
        session.flush()
        rapor["uygulandi"] = True
        rapor["fatura_kalan_sonra"] = str(abs(_d(kalem.kalan_acik_tutar)))
        rapor["eski_fatura_kalan_sonra"] = str(_d(eski.kalan_acik_tutar))
    if rapor.get("uygulandi"):
        audit_document(
            "ARAY000154_MUKERRER_ONAR",
            modul="finans",
            kayit_id="744",
            belge_no="ARAY000154",
            yeni=rapor,
            aciklama="KKO-2026-0083 korundu, yetim KKO-2026-0084 kaldırıldı, tahsis ARAY000154'e taşındı.",
        )
    return rapor
