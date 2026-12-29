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


def finans_hareketi_coz(kayit_id: int, belge_no: str = "", tur: str = "") -> dict:
    """Finans hareketinin kalıcı kimliğinden belgeyi ve türü çözer; mali kayıt üretmez."""
    from database.models.finans import FinansHareketi

    with get_session() as session:
        kayit = session.get(FinansHareketi, int(kayit_id))
        if kayit is None:
            raise EvrakKimlikHatasi(
                f"Finans hareketi kaydı {kayit_id} bulunamadı. Başka evrak açılmadı."
            )
        gercek = (kayit.belge_no or "").strip()
        gercek_tur = (kayit.hareket_turu or "").strip()
        secilen = (belge_no or "").strip()
        if secilen in ("—", "-", "None"):
            secilen = ""
        if secilen and secilen != gercek:
            raise EvrakKimlikHatasi(
                f"Seçilen evrak {secilen} ile finans hareketi kaydı {kayit_id} "
                f"({gercek or 'belge numarası yok'}) aynı belge değil. Başka evrak açılmadı."
            )
        secilen_tur = (tur or "").strip()
        if (
            secilen_tur
            and secilen_tur not in ("—", "-", "FİNANS")
            and gercek_tur
            and secilen_tur.casefold() != gercek_tur.casefold()
        ):
            raise EvrakKimlikHatasi(
                f"Seçilen tür {secilen_tur}, finans hareketi kaydı {kayit_id} türü "
                f"{gercek_tur}. Başka evrak açılmadı."
            )
        if not gercek:
            raise EvrakKimlikHatasi(
                f"Finans hareketi kaydı {kayit_id} için kaynak belge bulunamadı. "
                "Başka evrak açılmadı."
            )
        return {
            "id": int(kayit.id),
            "belge_no": gercek,
            "hareket_turu": gercek_tur,
            "hesap_id": kayit.hesap_id,
        }


def cari_hareket_sahibini_dogrula(kaynak: str, kayit_id: int, belge_no: str, cari_id: int | None) -> None:
    """Seçilen cari hareket hâlâ aynı belgeye ve aynı cari karta ait olmalı."""
    from database.models.cari import CariIslem, SatisHareketi

    model = {"cari_islem": CariIslem, "satis_hareketi": SatisHareketi}.get((kaynak or "").strip())
    if model is None:
        return
    with get_session() as session:
        kayit = session.get(model, int(kayit_id))
        if kayit is None:
            raise EvrakKimlikHatasi(
                f"Cari hareket kaydı {kayit_id} bulunamadı. Başka evrak açılmadı."
            )
        gercek = (kayit.belge_no or "").strip()
        secilen = (belge_no or "").strip()
        if secilen != gercek:
            raise EvrakKimlikHatasi(
                f"Seçilen evrak {secilen} ile cari hareket kaydı {kayit_id} "
                f"({gercek}) aynı belge değil. Başka evrak açılmadı."
            )
        if cari_id is not None:
            sahipler = {int(kayit.cari_id)} if kayit.cari_id is not None else set()
            karsi = getattr(kayit, "karsi_cari_id", None)
            if karsi:
                sahipler.add(int(karsi))
            if int(cari_id) not in sahipler:
                raise EvrakKimlikHatasi(
                    f"{gercek} belgesinin cari bağlantısı değişmiş. Cari kartı yenileyin. "
                    "Başka evrak açılmadı."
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


def hizmet_fatura_kaynak_id(belge_no: str, cari_id: int | None = None) -> int | None:
    """Belge numarası birebir hizmet faturası. Cari verilmişse başka carinin faturası seçilmez."""
    from database.models.hizmet_faturasi import HizmetFaturasi

    no = (belge_no or "").strip()
    if not no:
        return None
    with get_session() as session:
        faturalar = list(
            session.scalars(select(HizmetFaturasi).where(HizmetFaturasi.fatura_no == no)).all()
        )
        if cari_id is not None:
            faturalar = [f for f in faturalar if int(f.cari_id) == int(cari_id)]
        if len(faturalar) > 1:
            raise EvrakKimlikHatasi(
                f"{no} için birden fazla hizmet faturası var. Başka evrak açılmadı."
            )
        if not faturalar:
            if cari_id is not None:
                baska = session.scalar(
                    select(HizmetFaturasi.id).where(HizmetFaturasi.fatura_no == no)
                )
                if baska is not None:
                    raise EvrakKimlikHatasi(
                        f"{no} bu cariye ait hizmet faturası değil. Başka evrak açılmadı."
                    )
            return None
        return int(faturalar[0].id)


def cari_islem_kaynak_id(
    belge_no: str,
    *,
    cari_id: int | None = None,
    kayit_id: int | None = None,
    kaynak: str | None = None,
) -> int | None:
    """Cari hareket kimliği. Satış hareketi kimliği cari işlem sanılmaz."""
    from database.models.cari import CariIslem

    belge = (belge_no or "").strip()
    kaynak_ad = (kaynak or "").strip()
    if kayit_id and kaynak_ad == "cari_islem":
        cari_islem_dogrula(int(kayit_id), belge)
        return int(kayit_id)
    if kaynak_ad == "satis_hareketi":
        return None
    if not belge:
        return None
    with get_session() as session:
        sorgu = select(CariIslem).where(CariIslem.belge_no == belge)
        if cari_id is not None:
            sorgu = sorgu.where(CariIslem.cari_id == int(cari_id))
        aday = list(session.scalars(sorgu).all())
        if len(aday) > 1:
            raise EvrakKimlikHatasi(
                f"{belge} için tek cari hareket bulunamadı. Başka evrak açılmadı."
            )
        if not aday:
            return None
        return int(aday[0].id)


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
