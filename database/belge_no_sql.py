"""Belge numarası MAX kuyruk sorgusu — SQLite GLOB ve PostgreSQL ~ uyumlu."""

from __future__ import annotations

from sqlalchemy import text


def max_sayisal_kuyruk(session, *, tablo: str, kolon: str, onek: str) -> int:
    """onek + yalnız rakam kuyruklarından en büyük tamsayıyı döner (yoksa 0)."""
    ad = "".join(c for c in tablo if c.isalnum() or c == "_")
    kol = "".join(c for c in kolon if c.isalnum() or c == "_")
    if ad != tablo or kol != kolon:
        raise ValueError("Geçersiz tablo/kolon")
    bas = len(onek) + 1
    dialect = session.get_bind().dialect.name
    if dialect == "sqlite":
        sql = (
            f'SELECT MAX(CAST(SUBSTR("{kol}", :bas) AS INTEGER)) FROM "{ad}" '
            f'WHERE "{kol}" LIKE :patern AND SUBSTR("{kol}", :bas) GLOB \'[0-9]*\''
        )
    else:
        # PostgreSQL: SUBSTR 1-based; ~ '^[0-9]+$'
        sql = (
            f'SELECT MAX(CAST(SUBSTR("{kol}", :bas) AS INTEGER)) FROM "{ad}" '
            f'WHERE "{kol}" LIKE :patern AND SUBSTR("{kol}", :bas) ~ \'^[0-9]+$\''
        )
    val = session.execute(
        text(sql),
        {"bas": bas, "patern": f"{onek}%"},
    ).scalar()
    en_buyuk = int(val or 0)
    # Kalıcı silinen belge numaraları (finans_belge_no_rezerv) yeniden verilmez: kuyruğa dahil edilir.
    if _rezerv_tablosu_var(session):
        rezerv_sql = sql.replace(f'FROM "{ad}"', 'FROM "finans_belge_no_rezerv"').replace(
            f'"{kol}"', '"belge_no"'
        )
        rezerv = session.execute(text(rezerv_sql), {"bas": bas, "patern": f"{onek}%"}).scalar()
        en_buyuk = max(en_buyuk, int(rezerv or 0))
    return en_buyuk


def _rezerv_tablosu_var(session) -> bool:
    try:
        from sqlalchemy import inspect as sa_inspect

        return bool(sa_inspect(session.connection()).has_table("finans_belge_no_rezerv"))
    except Exception:  # noqa: BLE001
        return False
