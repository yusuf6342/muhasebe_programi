"""Kâr/zarar kaynaklarının süreçler arası değişiklik imzası. Salt okunur."""

from __future__ import annotations

from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, String, func, inspect, select


def _modeller():
    from database.models.finans import BankaBorcAlacakDekont, GelirFisi, GiderFisi
    from database.models.genel_muhasebe import KurFarkiKaydi
    from database.models.hizmet import HizmetHareketi, HizmetKarti
    from database.models.hizmet_faturasi import HizmetFaturasi, HizmetFaturasiSatiri
    from database.models.masraf_dagitim import MasrafDagitim
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
    from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeFaturasiSatiri
    from database.models.sarf_tuketim import SarfTuketimFisi
    from database.models.stok import StokHareketi, StokKarti, StokLotu

    satis = (SatisFaturasi, SatisFaturasiSatiri, SatisIadeFaturasi, SatisIadeFaturasiSatiri,
             HizmetFaturasi, HizmetFaturasiSatiri, StokHareketi, StokLotu, StokKarti)
    diger = (GiderFisi, GelirFisi, BankaBorcAlacakDekont, HizmetKarti, HizmetHareketi,
             MasrafDagitim, KurFarkiKaydi, SarfTuketimFisi)
    return [m.__table__ for m in satis], [m.__table__ for m in diger]


_METIN_ALANLARI = {"durum", "hizmet_turu", "gider_sinifi", "sonuc_yeri", "islem_turu", "fatura_turu",
                   "hareket_turu", "gider_turu", "tur", "urun_kodu"}


def _ifadeler(t):
    from sqlalchemy import case

    out = [func.count()]
    for c in t.columns:
        tip = c.type
        if isinstance(tip, Boolean):
            out.append(func.sum(case((c.is_(True), 1), else_=0)))
        elif isinstance(tip, (Integer, Numeric)):
            out.append(func.sum(c))
        elif isinstance(tip, (Date, DateTime)):
            out.append(func.max(c))
            out.append(func.min(c))
        elif isinstance(tip, String) and c.name in _METIN_ALANLARI:
            out.append(func.sum(func.length(c)))
            out.append(func.max(c))
    return out


def kar_zarar_imzasi() -> tuple[tuple, tuple]:
    """(satış/maliyet imzası, gelir/gider imzası)."""
    from sqlalchemy import text

    from database.database import get_session

    satis, diger = _modeller()
    with get_session() as s:
        conn = s.connection()
        pg = conn.dialect.name == "postgresql"
        if pg:
            mevcut = set(conn.execute(text(
                "select tablename from pg_tables where schemaname = current_schema()")).scalars())
        else:
            mevcut = set(inspect(conn).get_table_names())

        def imza(tablolar):
            parcalar = []
            for t in tablolar:
                if t.name not in mevcut:
                    continue
                if pg:
                    r = conn.execute(text(
                        f'select count(*), coalesce(sum(xmin::text::bigint), 0) from "{t.name}"')).one()
                else:
                    r = conn.execute(select(*_ifadeler(t)).select_from(t)).one()
                parcalar.append((t.name, tuple(str(x) for x in r)))
            return tuple(parcalar)

        return imza(satis), imza(diger)
