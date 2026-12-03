"""Evrak açılışında satır kimliği.

Firma oturumundaki kaynak türü ve kayıt numarası esas alınır. Görünen satır
sırası, açıklama veya belge numarası benzerliği başka kaydı seçemez.
"""

from __future__ import annotations

from sqlalchemy import select

from database.database import get_session


class EvrakKimlikHatasi(ValueError):
    """Seçilen satır ile bulunan kayıt aynı evrak değil."""


def kimlik_uyusmazligi(
    istenen_belge: str,
    bulunan_belge: str,
    *,
    kaynak: str,
    kayit_id: int,
) -> None:
    istenen = (istenen_belge or "").strip()
    bulunan = (bulunan_belge or "").strip()
    if istenen and bulunan and istenen != bulunan:
        raise EvrakKimlikHatasi(
            f"Seçilen evrak {istenen} ile {kaynak} kaydı {kayit_id} "
            f"({bulunan}) aynı belge değil. Başka evrak açılmadı."
        )


def cari_islem_dogrula(kayit_id: int, belge_no: str, tur: str = "") -> None:
    from database.models.cari import CariIslem

    with get_session() as session:
        kayit = session.get(CariIslem, int(kayit_id))
        if kayit is None:
            raise EvrakKimlikHatasi(
                f"Cari hareket kaydı {kayit_id} bulunamadı. Başka evrak açılmadı."
            )
        kimlik_uyusmazligi(
            belge_no, kayit.belge_no or "", kaynak="cari hareket", kayit_id=int(kayit.id)
        )
        istenen_tur = (tur or "").strip()
        bulunan_tur = (kayit.islem_turu or "").strip()
        if istenen_tur and bulunan_tur and istenen_tur.casefold() != bulunan_tur.casefold():
            raise EvrakKimlikHatasi(
                f"Seçilen tür {istenen_tur}, kayıt türü {bulunan_tur}. Başka evrak açılmadı."
            )


def satis_hareketi_dogrula(kayit_id: int, belge_no: str) -> None:
    from database.models.cari import SatisHareketi

    with get_session() as session:
        kayit = session.get(SatisHareketi, int(kayit_id))
        if kayit is None:
            raise EvrakKimlikHatasi(
                f"Satış hareketi kaydı {kayit_id} bulunamadı. Başka evrak açılmadı."
            )
        kimlik_uyusmazligi(
            belge_no, kayit.belge_no or "", kaynak="satış hareketi", kayit_id=int(kayit.id)
        )


def finans_hareketi_dogrula(kayit_id: int, belge_no: str) -> None:
    from database.models.finans import FinansHareketi

    with get_session() as session:
        kayit = session.get(FinansHareketi, int(kayit_id))
        if kayit is None:
            raise EvrakKimlikHatasi(
                f"Finans hareketi kaydı {kayit_id} bulunamadı. Başka evrak açılmadı."
            )
        kimlik_uyusmazligi(
            belge_no, kayit.belge_no or "", kaynak="finans hareketi", kayit_id=int(kayit.id)
        )


def gider_fisi_id_ile(fis_id: int, belge_no: str = ""):
    """Gider fişini kayıt numarasından okur. Belge no verilmişse birebir eşit olmalıdır."""
    from database.finans_service import FinansService

    fis = FinansService.gider_fisi_getir(int(fis_id))
    if fis is None:
        raise EvrakKimlikHatasi(
            f"Gider fişi kaydı {fis_id} bulunamadı. Başka evrak açılmadı."
        )
    if (belge_no or "").strip():
        kimlik_uyusmazligi(
            belge_no, fis.belge_no or "", kaynak="gider fişi", kayit_id=int(fis.id)
        )
    return fis


def gider_fisi_birebir(belge_no: str):
    """Yalnız belge numarası birebir eşit olan gider fişi. Benzer numara seçilmez."""
    from database.models.finans import GiderFisi

    no = (belge_no or "").strip()
    if not no:
        return None
    with get_session() as session:
        fisler = list(
            session.scalars(select(GiderFisi).where(GiderFisi.belge_no == no)).all()
        )
        if len(fisler) > 1:
            raise EvrakKimlikHatasi(
                f"{no} için birden fazla gider fişi var. Başka evrak açılmadı."
            )
        if not fisler:
            return None
        return int(fisler[0].id)
