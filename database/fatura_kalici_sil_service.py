"""Fatura kalıcı silme — tüm fatura türleri için ortak servis.

IPTAL bırakmaz; başlık/satırlar operasyonel tablolardan silinir.
Bağımsız tahsilat/ödeme/makbuz kayıtları zincirleme silinmez.
Önce etki geri alınır, anlık görüntü/denetim yazılır, sonra DELETE.
"""

from __future__ import annotations

import logging
import threading
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import selectinload

from database.access import yazma_zorunlu
from database.database import get_session

log = logging.getLogger("muhasebe.fatura_kalici_sil")

TUR_SATIS = "SATIS"
TUR_SATIS_IADE = "SATIS_IADE"
TUR_ALIS = "ALIS"
TUR_ALIS_IADE = "ALIS_IADE"
TUR_HIZMET = "HIZMET"

TUR_ETIKET = {
    TUR_SATIS: "Satış Faturası",
    TUR_SATIS_IADE: "Satıştan İade Faturası",
    TUR_ALIS: "Alış Faturası",
    TUR_ALIS_IADE: "Alıştan İade Faturası",
    TUR_HIZMET: "Hizmet Faturası",
}

_D = Decimal
_aktif_istekler: set[str] = set()
_kilit = threading.Lock()


class FaturaKaliciSilHatasi(ValueError):
    """Silme engeli / iş kuralı."""


@contextmanager
def _oturum_ya_da_mevcut(session=None):
    """Verilen oturumu kullanır (çağıran commit/rollback eder); yoksa kendi işlemini açar."""
    if session is not None:
        yield session
        return
    with get_session() as yeni:
        yield yeni


def _kurus(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"))


def _tarih_yazi(d) -> str:
    if isinstance(d, datetime):
        return d.strftime("%d.%m.%Y")
    if isinstance(d, date):
        return d.strftime("%d.%m.%Y")
    return str(d or "—")


def _cari_adi(session, cari_id) -> str:
    from database.models.cari import Cari

    c = session.get(Cari, int(cari_id)) if cari_id else None
    if c is None:
        return "—"
    return f"{(c.cari_kodu or '').strip()} {(c.unvan or '').strip()}".strip() or "—"


def normal_tur(tur: str) -> str:
    t = (tur or "").strip().upper()
    alias = {
        "SATIS_FATURA": TUR_SATIS,
        "SATIS_FATURASI": TUR_SATIS,
        "SATISFATURA": TUR_SATIS,
        "IADE": TUR_SATIS_IADE,
        "SATIS_IADE_FATURA": TUR_SATIS_IADE,
        "ALIS_FATURA": TUR_ALIS,
        "ALIS_FATURASI": TUR_ALIS,
        "ALIS_IADE_FATURA": TUR_ALIS_IADE,
        "HIZMET_FATURA": TUR_HIZMET,
        "HIZMET_GELIR": TUR_HIZMET,
        "HIZMET_GIDER": TUR_HIZMET,
        "GELIR": TUR_HIZMET,
        "GIDER": TUR_HIZMET,
        "GELIR_IADE": TUR_HIZMET,
        "GIDER_IADE": TUR_HIZMET,
    }
    return alias.get(t, t)


def _muhasebe_uyari(session, kaynak_tur: str, kaynak_id: int) -> str | None:
    """Genel muhasebe fişi varsa otomatik silinmez; kullanıcıya bildirilir."""
    try:
        from database.models.muhasebe import MuhasebeFis

        n = session.scalar(
            select(func.count())
            .select_from(MuhasebeFis)
            .where(
                MuhasebeFis.kaynak_turu == kaynak_tur,
                MuhasebeFis.kaynak_id == int(kaynak_id),
            )
        )
        if n and int(n) > 0:
            return (
                f"Bu belgeye bağlı {int(n)} genel muhasebe fişi var; "
                "fişler otomatik silinmez/değiştirilmez. Gerekirse muhasebede manuel kontrol edin."
            )
    except Exception:
        return None
    return None


def silme_ozeti(tur: str, fatura_id: int) -> dict[str, Any]:
    """Onay penceresi için salt okunur özet."""
    tur = normal_tur(tur)
    with get_session() as session:
        if tur == TUR_SATIS:
            return _ozet_satis(session, int(fatura_id))
        if tur == TUR_SATIS_IADE:
            return _ozet_satis_iade(session, int(fatura_id))
        if tur == TUR_ALIS:
            return _ozet_alis(session, int(fatura_id))
        if tur == TUR_ALIS_IADE:
            return _ozet_alis_iade(session, int(fatura_id))
        if tur == TUR_HIZMET:
            return _ozet_hizmet(session, int(fatura_id))
        raise FaturaKaliciSilHatasi(f"Desteklenmeyen fatura türü: {tur}")


def _ozet_satis(session, fid: int) -> dict[str, Any]:
    from database.finans_service import FinansService
    from database.models.cari import CariKapatma, SatisHareketi
    from database.models.satis_faturasi import SatisFaturasi
    from database.satis_faturasi_service import SatisFaturasiService

    f = session.scalar(
        select(SatisFaturasi)
        .options(selectinload(SatisFaturasi.satirlar))
        .where(SatisFaturasi.id == fid)
    )
    if f is None or getattr(f, "is_deleted", False):
        raise FaturaKaliciSilHatasi("Satış faturası bulunamadı.")
    toplam = SatisFaturasiService.toplam(f.satirlar)["genel_toplam"]
    etkilenecek = [
        f"{len(list(f.satirlar or []))} ürün satırı silinecek",
        "Stok çıkışları (onaylıysa) geri alınacak",
        "Cari borç / açık kalem kaldırılacak",
    ]
    korunacak = []
    try:
        FinansService.fatura_makbuz_bag_tablosu_hazirla()
        from database.models.finans import SatisFaturaMakbuzBagi

        baglar = list(
            session.scalars(
                select(SatisFaturaMakbuzBagi).where(SatisFaturaMakbuzBagi.fatura_id == fid)
            )
        )
        if baglar:
            etkilenecek.append(
                f"{len(baglar)} tahsilat makbuzu bağlantısı kaldırılacak (makbuzlar silinmez)"
            )
            korunacak.append("Bağımsız tahsilat makbuzları korunur")
    except Exception:
        pass
    mahsup = session.scalar(
        select(func.count())
        .select_from(CariKapatma)
        .where(
            CariKapatma.hedef_belge_no == f.fatura_no,
            CariKapatma.iptal.is_(False),
            CariKapatma.kaynak_tur == "FATURA_MAHSUP",
        )
    )
    if mahsup and int(mahsup) > 0:
        etkilenecek.append(
            f"{int(mahsup)} fatura mahsup kaydı geri alınacak (karşı açık tutar güncellenir)"
        )
    muh = _muhasebe_uyari(session, "satis_faturasi", fid)
    if muh:
        korunacak.append(muh)
    return {
        "tur": TUR_SATIS,
        "tur_etiket": TUR_ETIKET[TUR_SATIS],
        "fatura_id": fid,
        "belge_no": f.fatura_no,
        "tarih": f.fatura_tarihi,
        "cari_id": int(f.cari_id),
        "cari_adi": _cari_adi(session, f.cari_id),
        "toplam": _kurus(toplam),
        "para_birimi": (getattr(f, "para_birimi", None) or "TRY"),
        "durum": f.durum or "",
        "onayli": bool(getattr(f, "onaylandi", False)),
        "etkilenecek": etkilenecek,
        "korunacak": korunacak,
        "uyari": muh,
    }


def _ozet_satis_iade(session, fid: int) -> dict[str, Any]:
    from database.models.cari import CariKapatma
    from database.models.satis_iade_faturasi import SatisIadeFaturasi
    from database.satis_iade_faturasi_service import SatisIadeFaturasiService

    f = session.scalar(
        select(SatisIadeFaturasi)
        .options(selectinload(SatisIadeFaturasi.satirlar))
        .where(SatisIadeFaturasi.id == fid)
    )
    if f is None:
        raise FaturaKaliciSilHatasi("Satıştan iade faturası bulunamadı.")
    toplam = SatisIadeFaturasiService.toplam(f.satirlar)["genel_toplam"]
    toplam += SatisIadeFaturasiService.ek_fon_bedeli_toplami(f)
    etkilenecek = [
        f"{len(list(f.satirlar or []))} iade satırı silinecek",
        "Stok girişleri geri alınacak",
        "Cari alacak / mahsup etkileri geri alınacak",
    ]
    korunacak = ["Ürün satırındaki kaynak satış bağlantısı yalnızca bu iade kaydından kalkar"]
    n = session.scalar(
        select(func.count())
        .select_from(CariKapatma)
        .where(
            CariKapatma.kaynak_belge_no == f.iade_no,
            CariKapatma.iptal.is_(False),
        )
    )
    if n and int(n) > 0:
        etkilenecek.append(f"{int(n)} kapatma/mahsup kaydı geri alınacak")
    muh = _muhasebe_uyari(session, "satis_iade", fid)
    if muh:
        korunacak.append(muh)
    return {
        "tur": TUR_SATIS_IADE,
        "tur_etiket": TUR_ETIKET[TUR_SATIS_IADE],
        "fatura_id": fid,
        "belge_no": f.iade_no,
        "tarih": f.iade_tarihi,
        "cari_id": int(f.cari_id),
        "cari_adi": _cari_adi(session, f.cari_id),
        "toplam": _kurus(toplam),
        "para_birimi": (getattr(f, "para_birimi", None) or "TRY"),
        "durum": f.durum or "",
        "onayli": (f.durum or "") not in ("TASLAK", "İPTAL", ""),
        "etkilenecek": etkilenecek,
        "korunacak": korunacak,
        "uyari": muh,
    }


def _ozet_alis(session, fid: int) -> dict[str, Any]:
    from database.alis_faturasi_service import AlisFaturasiService
    from database.models.alis_faturasi import AlisFaturasi
    from database.stok_service import StokService

    f = session.scalar(
        select(AlisFaturasi)
        .options(selectinload(AlisFaturasi.satirlar))
        .where(AlisFaturasi.id == fid)
    )
    if f is None:
        raise FaturaKaliciSilHatasi("Alış faturası bulunamadı.")
    toplam = AlisFaturasiService.toplam(f.satirlar)["genel_toplam"]
    etkilenecek = [
        f"{len(list(f.satirlar or []))} ürün satırı silinecek",
        "Stok girişleri geri alınacak",
        "Cari borç / açık kalem kaldırılacak",
    ]
    korunacak = ["Bağımsız ödeme makbuzları korunur"]
    bagli = StokService.giris_lotu_bagli_hareketleri(session, f.fatura_no)
    if bagli:
        raise FaturaKaliciSilHatasi(
            StokService.bagli_alis_mesaji(f.fatura_no, bagli, "kalıcı silinemez")
        )
    muh = _muhasebe_uyari(session, "alis_faturasi", fid)
    if muh:
        korunacak.append(muh)
    return {
        "tur": TUR_ALIS,
        "tur_etiket": TUR_ETIKET[TUR_ALIS],
        "fatura_id": fid,
        "belge_no": f.fatura_no,
        "tarih": f.fatura_tarihi,
        "cari_id": int(f.cari_id),
        "cari_adi": _cari_adi(session, f.cari_id),
        "toplam": _kurus(toplam),
        "para_birimi": (getattr(f, "para_birimi", None) or "TRY"),
        "durum": f.durum or "",
        "onayli": (f.durum or "") not in ("TASLAK", "İPTAL", "YENİ", ""),
        "etkilenecek": etkilenecek,
        "korunacak": korunacak,
        "uyari": muh,
    }


def _ozet_alis_iade(session, fid: int) -> dict[str, Any]:
    from database.alis_iade_faturasi_service import AlisIadeFaturasiService
    from database.models.alis_iade_faturasi import AlisIadeFaturasi

    f = session.scalar(
        select(AlisIadeFaturasi)
        .options(selectinload(AlisIadeFaturasi.satirlar))
        .where(AlisIadeFaturasi.id == fid)
    )
    if f is None:
        raise FaturaKaliciSilHatasi("Alıştan iade faturası bulunamadı.")
    toplam = AlisIadeFaturasiService.toplam(f.satirlar)["genel_toplam"]
    etkilenecek = [
        f"{len(list(f.satirlar or []))} iade satırı silinecek",
        "Stok çıkışları geri alınacak",
        "Cari / mahsup etkileri geri alınacak",
    ]
    korunacak = ["Kaynak alış faturaları silinmez"]
    muh = _muhasebe_uyari(session, "alis_iade", fid)
    if muh:
        korunacak.append(muh)
    return {
        "tur": TUR_ALIS_IADE,
        "tur_etiket": TUR_ETIKET[TUR_ALIS_IADE],
        "fatura_id": fid,
        "belge_no": f.iade_no,
        "tarih": f.iade_tarihi,
        "cari_id": int(f.cari_id),
        "cari_adi": _cari_adi(session, f.cari_id),
        "toplam": _kurus(toplam),
        "para_birimi": (getattr(f, "para_birimi", None) or "TRY"),
        "durum": f.durum or "",
        "onayli": (f.durum or "") not in ("TASLAK", "İPTAL", ""),
        "etkilenecek": etkilenecek,
        "korunacak": korunacak,
        "uyari": muh,
    }


def _ozet_hizmet(session, fid: int) -> dict[str, Any]:
    from database.hizmet_faturasi_service import HizmetFaturasiService
    from database.models.hizmet_faturasi import HizmetFaturasi

    f = session.scalar(
        select(HizmetFaturasi)
        .options(selectinload(HizmetFaturasi.satirlar))
        .where(HizmetFaturasi.id == fid)
    )
    if f is None:
        raise FaturaKaliciSilHatasi("Hizmet faturası bulunamadı.")
    toplam = HizmetFaturasiService.toplam(f.satirlar)["genel_toplam"]
    etiket = TUR_ETIKET[TUR_HIZMET]
    tur_u = (f.fatura_turu or "").upper()
    if "GELIR" in tur_u:
        etiket = "Hizmet Satış Faturası"
    elif "GIDER" in tur_u:
        etiket = "Hizmet Alış Faturası"
    return {
        "tur": TUR_HIZMET,
        "tur_etiket": etiket,
        "fatura_id": fid,
        "belge_no": f.fatura_no,
        "tarih": f.fatura_tarihi,
        "cari_id": int(f.cari_id),
        "cari_adi": _cari_adi(session, f.cari_id),
        "toplam": _kurus(toplam),
        "para_birimi": (getattr(f, "para_birimi", None) or "TRY"),
        "durum": f.durum or "",
        "onayli": (f.durum or "") not in ("TASLAK", "İPTAL", ""),
        "etkilenecek": [
            f"{len(list(f.satirlar or []))} satır silinecek",
            "Faturaya ait mali hareketler kaldırılacak",
            "Harici ödeme/tahsilat belgeleri korunacak",
        ],
        "korunacak": ["Bağımsız ödeme / tahsilat makbuzları"],
        "uyari": _muhasebe_uyari(session, "hizmet_faturasi", fid),
    }


def kalici_sil(
    tur: str,
    fatura_id: int,
    *,
    neden: str,
    istek_kimligi: str | None = None,
    session=None,
    denetim: bool = True,
) -> dict[str, Any]:
    """Kalıcı sil. ``istek_kimligi`` ile çift tıklama mükerrerini engeller.

    ``session`` verilirse (yalnız SATIS / ALIS) silme çağıranın işleminde yapılır; commit/rollback
    çağırana aittir (dönüşüm gibi atomik akışlar için). ``denetim=False`` ayrı oturumda silinen-kayıt
    anlık görüntüsü yazmaz (çağıran kendi arşivini aynı işlemde tutar)."""
    tur = normal_tur(tur)
    neden = (neden or "").strip()
    if not neden:
        raise FaturaKaliciSilHatasi("Silme nedeni yazın.")
    kimlik = (istek_kimligi or "").strip() or str(uuid.uuid4())

    with _kilit:
        if kimlik in _aktif_istekler:
            raise FaturaKaliciSilHatasi("Silme zaten sürüyor; bekleyin.")
        _aktif_istekler.add(kimlik)
    try:
        if session is not None and tur not in (TUR_SATIS, TUR_ALIS):
            raise FaturaKaliciSilHatasi("Harici oturumla silme yalnız satış/alış faturaları için desteklenir.")
        if tur == TUR_SATIS:
            return _sil_satis(int(fatura_id), neden, kimlik, session=session, denetim=denetim)
        if tur == TUR_SATIS_IADE:
            return _sil_satis_iade(int(fatura_id), neden, kimlik)
        if tur == TUR_ALIS:
            return _sil_alis(int(fatura_id), neden, kimlik, session=session, denetim=denetim)
        if tur == TUR_ALIS_IADE:
            return _sil_alis_iade(int(fatura_id), neden, kimlik)
        if tur == TUR_HIZMET:
            from database.hizmet_faturasi_service import HizmetFaturasiService

            yazma_zorunlu("finans_duzenleme", "iptal")
            return HizmetFaturasiService.kalici_sil(int(fatura_id), neden)
        raise FaturaKaliciSilHatasi(f"Desteklenmeyen fatura türü: {tur}")
    finally:
        with _kilit:
            _aktif_istekler.discard(kimlik)


def _snapshot_log(entity, fid, *, no, title, amount, note, snapshot):
    try:
        from database.deleted_record_service import safe_log_cancel_snapshot

        safe_log_cancel_snapshot(
            entity,
            fid,
            note=note,
            reason="Kalıcı silme",
            snapshot=snapshot,
            record_code=no,
            record_title=title,
            amount=_kurus(amount),
            module="fatura",
        )
    except Exception:
        log.exception("silme anlık görüntü yazılamadı %s %s", entity, no)


def _sil_satis(fid: int, neden: str, kimlik: str, *, session=None, denetim: bool = True) -> dict[str, Any]:
    yazma_zorunlu("satis_duzenleme", "iptal")
    from database.acik_kalem_service import AcikKalemService
    from database.deleted_record_service import ENTITY_SATIS_FATURA
    from database.finans_service import FinansService
    from database.models.cari import CariIslem, SatisHareketi
    from database.models.satis_faturasi import SatisFaturasi
    from database.satis_faturasi_service import SatisFaturasiService
    from database.stok_service import StokService

    with _oturum_ya_da_mevcut(session) as session:
        f = session.scalar(
            select(SatisFaturasi)
            .options(selectinload(SatisFaturasi.satirlar))
            .where(SatisFaturasi.id == fid)
        )
        if f is None or getattr(f, "is_deleted", False):
            raise FaturaKaliciSilHatasi("Satış faturası bulunamadı (zaten silinmiş olabilir).")
        no = f.fatura_no
        toplam = SatisFaturasiService.toplam(f.satirlar)["genel_toplam"]
        snap = {
            "fatura_no": no,
            "durum": f.durum,
            "onaylandi": bool(getattr(f, "onaylandi", False)),
            "cari_id": int(f.cari_id),
            "tarih": str(f.fatura_tarihi),
            "toplam": str(toplam),
            "satir_sayisi": len(list(f.satirlar or [])),
            "istek_kimligi": kimlik,
            "neden": neden[:300],
        }
        if denetim:
            _snapshot_log(
                ENTITY_SATIS_FATURA,
                fid,
                no=no,
                title=f"Satış faturası {no}",
                amount=toplam,
                note=f"Kalıcı silindi {no}",
                snapshot=snap,
            )
        onayli = bool(getattr(f, "onaylandi", False))
        cari_var = (
            session.scalar(select(SatisHareketi.id).where(SatisHareketi.belge_no == no))
            is not None
        )
        SatisFaturasiService._baglantilari_geri_al(session, f.satirlar)
        from database import satis_lot_service as sls

        sls.geri_al(session, f)
        sls.sil(session, int(fid))
        if onayli:
            StokService.fatura_cikislarini_geri_al(session, no)
        from database.konsinye_satis_service import satis_tahsislerini_sil

        satis_tahsislerini_sil(session, int(fid))
        if onayli or cari_var:
            # Bağlı makbuz paylarını ayır (makbuz silinmez)
            try:
                FinansService.bagli_makbuz_paylarini_faturada_tut(
                    session, f, neden=f"Fatura kalıcı silindi {no}"
                )
            except Exception:
                log.exception("makbuz pay ayırma %s", no)
            try:
                FinansService.fatura_makbuz_bag_tablosu_hazirla()
                from database.models.finans import SatisFaturaMakbuzBagi

                session.execute(
                    delete(SatisFaturaMakbuzBagi).where(SatisFaturaMakbuzBagi.fatura_id == fid)
                )
            except Exception:
                log.exception("makbuz bağ silme %s", no)
            FinansService.fatura_tahsilatini_geri_al(session, no)
            AcikKalemService.belge_kalemlerini_sil(
                session, no, f.cari_id, neden=f"Fatura kalıcı silindi {no}"
            )
            if onayli:
                try:
                    from database.fon_service import FonService

                    FonService.satis_onayi_geri_alindi(session, f, f"Kalıcı silme: {neden}")
                except Exception:
                    pass
            try:
                from database.muhasebe_entegrasyon import muhasebe_hook

                muhasebe_hook(
                    "satis_faturasi_iptal",
                    fid,
                    f"Fatura kalıcı silindi: {neden}",
                    session=session,
                )
            except Exception:
                pass
        session.execute(delete(CariIslem).where(CariIslem.belge_no == no))
        session.execute(delete(SatisHareketi).where(SatisHareketi.belge_no == no))
        session.delete(f)
        session.flush()
        try:
            from database.gider_kart_odeme_service import _belge_no_rezerve_et

            _belge_no_rezerve_et(session, no, evrak_turu="SAT", neden=neden)
        except Exception:
            pass
        session.flush()
    log.info("kalici_sil SATIS id=%s no=%s kimlik=%s", fid, no, kimlik)
    return {"tur": TUR_SATIS, "fatura_id": fid, "belge_no": no, "kalici": True, "neden": neden[:300]}


def _sil_satis_iade(fid: int, neden: str, kimlik: str) -> dict[str, Any]:
    yazma_zorunlu("satis_duzenleme", "iptal")
    from database.acik_kalem_service import AcikKalemService
    from database.cari_service import CariService
    from database.deleted_record_service import ENTITY_SATIS_IADE
    from database.models.cari import CariIslem, SatisHareketi
    from database.models.finans import FinansHareketi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi
    from database.satis_iade_faturasi_service import SatisIadeFaturasiService

    with get_session() as session:
        f = session.scalar(
            select(SatisIadeFaturasi)
            .options(selectinload(SatisIadeFaturasi.satirlar))
            .where(SatisIadeFaturasi.id == fid)
        )
        if f is None:
            raise FaturaKaliciSilHatasi("İade faturası bulunamadı (zaten silinmiş olabilir).")
        no = f.iade_no
        if (f.durum or "") == "İPTAL":
            # IPTAL kaydı da kalıcı silinebilir
            pass
        toplam = SatisIadeFaturasiService.toplam(f.satirlar)["genel_toplam"]
        toplam += SatisIadeFaturasiService.ek_fon_bedeli_toplami(f)
        _snapshot_log(
            ENTITY_SATIS_IADE,
            fid,
            no=no,
            title=f"Satış iade {no}",
            amount=toplam,
            note=f"Kalıcı silindi {no}",
            snapshot={
                "iade_no": no,
                "durum": f.durum,
                "cari_id": int(f.cari_id),
                "toplam": str(toplam),
                "istek_kimligi": kimlik,
                "neden": neden[:300],
            },
        )
        if (f.durum or "") != "İPTAL":
            from database.satis_iade_odeme_service import iade_iptalinde_kaldir

            iade_iptalinde_kaldir(session, f, f"İade kalıcı silindi {no}")
            CariService._aciklara_geri_al(session, f.cari_id, toplam, no)
            SatisIadeFaturasiService._iade_girislerini_geri_al(session, no)
            session.execute(delete(FinansHareketi).where(FinansHareketi.belge_no == no))
            session.execute(delete(CariIslem).where(CariIslem.belge_no == no))
            AcikKalemService.belge_kalemlerini_sil(
                session, no, f.cari_id, neden=f"İade kalıcı silindi {no}"
            )
            try:
                from database.muhasebe_entegrasyon import muhasebe_hook

                muhasebe_hook("satis_iade_fisi", fid, yeniden=True, session=session)
            except Exception:
                pass
        session.execute(delete(SatisHareketi).where(SatisHareketi.belge_no == no))
        session.delete(f)
        session.flush()
    return {"tur": TUR_SATIS_IADE, "fatura_id": fid, "belge_no": no, "kalici": True, "neden": neden[:300]}


def _sil_alis(fid: int, neden: str, kimlik: str, *, session=None, denetim: bool = True) -> dict[str, Any]:
    yazma_zorunlu("alis_fatura_duzenleme", "alis_duzenleme", "iptal")
    from database.acik_kalem_service import AcikKalemService
    from database.alis_faturasi_service import AlisFaturasiService
    from database.deleted_record_service import ENTITY_ALIS_FATURA
    from database.finans_service import FinansService
    from database.masraf_dagitim_service import MasrafDagitimService
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.cari import CariIslem, SatisHareketi
    from database.stok_service import StokService

    MasrafDagitimService.kilit_kontrol(alis_fatura_id=int(fid))
    with _oturum_ya_da_mevcut(session) as session:
        f = session.scalar(
            select(AlisFaturasi)
            .options(selectinload(AlisFaturasi.satirlar))
            .where(AlisFaturasi.id == fid)
        )
        if f is None:
            raise FaturaKaliciSilHatasi("Alış faturası bulunamadı.")
        no = f.fatura_no
        bagli = StokService.giris_lotu_bagli_hareketleri(session, no)
        if bagli:
            raise FaturaKaliciSilHatasi(
                StokService.bagli_alis_mesaji(no, bagli, "kalıcı silinemez")
            )
        toplam = AlisFaturasiService.toplam(f.satirlar)["genel_toplam"]
        if denetim:
            _snapshot_log(
                ENTITY_ALIS_FATURA,
                fid,
                no=no,
                title=f"Alış faturası {no}",
                amount=toplam,
                note=f"Kalıcı silindi {no}",
                snapshot={
                    "fatura_no": no,
                    "durum": f.durum,
                    "cari_id": int(f.cari_id),
                    "toplam": str(toplam),
                    "istek_kimligi": kimlik,
                    "neden": neden[:300],
                },
            )
        if (f.durum or "") != "İPTAL":
            AlisFaturasiService._baglantilari_geri_al(session, f.satirlar)
            AlisFaturasiService._durumlari_guncelle(session, f)
            StokService.fatura_girislerini_geri_al(session, no)
            FinansService.fatura_odemesini_geri_al(session, no)
            AcikKalemService.belge_kalemlerini_sil(
                session, no, f.cari_id, neden=f"Alış kalıcı silindi {no}"
            )
            MasrafDagitimService.bagli_taslaklari_iptal(
                session, alis_fatura_id=fid, neden=f"Alış {no} kalıcı silindi."
            )
            try:
                from database.muhasebe_entegrasyon import muhasebe_hook

                muhasebe_hook(
                    "alis_faturasi_iptal", fid, f"Alış kalıcı silindi {no}", session=session
                )
            except Exception:
                pass
        session.execute(delete(CariIslem).where(CariIslem.belge_no == no))
        session.execute(delete(SatisHareketi).where(SatisHareketi.belge_no == no))
        urun_kodlari = [
            (s.urun_kodu or "").strip()
            for s in (f.satirlar or [])
            if (s.urun_kodu or "").strip()
        ]
        session.delete(f)
        session.flush()
        try:
            from database.gider_kart_odeme_service import _belge_no_rezerve_et

            _belge_no_rezerve_et(session, no, evrak_turu="ALS", neden=neden)
            session.flush()
        except Exception:
            log.exception("alış belge no rezerve edilemedi %s", no)
        try:
            from database.alis_stok_fiyat_service import stok_alis_fiyatini_yeniden_belirle

            for kod in sorted(set(urun_kodlari)):
                stok_alis_fiyatini_yeniden_belirle(session, kod)
        except Exception:
            pass
    return {"tur": TUR_ALIS, "fatura_id": fid, "belge_no": no, "kalici": True, "neden": neden[:300]}


def _sil_alis_iade(fid: int, neden: str, kimlik: str) -> dict[str, Any]:
    yazma_zorunlu("alis_fatura_duzenleme", "alis_duzenleme", "iptal")
    from database.alis_iade_faturasi_service import AlisIadeFaturasiService
    from database.deleted_record_service import ENTITY_ALIS_IADE
    from database.models.alis_iade_faturasi import AlisIadeFaturasi

    # Önce iptal etkisini uygula (mevcut kurallar), sonra kalıcı DELETE
    with get_session() as session:
        f = session.get(AlisIadeFaturasi, fid)
        if f is None:
            raise FaturaKaliciSilHatasi("Alış iade bulunamadı.")
        no = f.iade_no
        durum = f.durum or ""

    if durum != "İPTAL":
        try:
            AlisIadeFaturasiService.iptal_et(fid, neden=neden)
        except Exception as exc:
            raise FaturaKaliciSilHatasi(str(exc)) from exc

    with get_session() as session:
        f = session.scalar(
            select(AlisIadeFaturasi)
            .options(selectinload(AlisIadeFaturasi.satirlar))
            .where(AlisIadeFaturasi.id == fid)
        )
        if f is None:
            return {"tur": TUR_ALIS_IADE, "fatura_id": fid, "belge_no": no, "kalici": True}
        toplam = AlisIadeFaturasiService.toplam(f.satirlar)["genel_toplam"]
        _snapshot_log(
            ENTITY_ALIS_IADE,
            fid,
            no=no,
            title=f"Alış iade {no}",
            amount=toplam,
            note=f"Kalıcı silindi {no}",
            snapshot={
                "iade_no": no,
                "durum": f.durum,
                "istek_kimligi": kimlik,
                "neden": neden[:300],
            },
        )
        from database.models.cari import CariIslem, SatisHareketi

        session.execute(delete(CariIslem).where(CariIslem.belge_no == no))
        session.execute(delete(SatisHareketi).where(SatisHareketi.belge_no == no))
        session.delete(f)
        session.flush()
    return {"tur": TUR_ALIS_IADE, "fatura_id": fid, "belge_no": no, "kalici": True, "neden": neden[:300]}
