"""Alış faturası kimliği.

Üç ayrı kavram:
- id: veritabanı kimliği
- fatura_no: programın iç kayıt numarası (alış serisinde tek; farklı cari aynı numarayı alamaz)
- tedarikci_fatura_no: tedarikçinin kendi belge numarası (farklı tedarikçilerde tekrar edebilir)

Aynı yasal tedarikçinin aynı belgesi ikinci kez yazılmaz. Farklı tedarikçilerin
aynı numaralı faturaları ayrı kayıttır.
"""
from __future__ import annotations

import logging
import re
import unicodedata

from sqlalchemy import select, text

log = logging.getLogger(__name__)

INDEKS_CARI = "uq_alis_cari_tedarikci_no"
INDEKS_KAYNAK = "uq_alis_kaynak_kimlik"
_GORUNMEZ = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u00a0]")


def sistem_no_temizle(deger) -> str:
    """İç kayıt numarası: baş/son boşluk ve görünmez karakter düşer.

    Harf büyüklüğü karşılaştırmada yok sayılır. Baştaki sıfır, tire ve seri korunur.
    """
    s = _GORUNMEZ.sub("", str(deger or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Cf")
    return s.strip()


def sistem_no_anahtar(deger) -> str:
    return sistem_no_temizle(deger).casefold()


def sistem_cakisan(session, model, fatura_no, haric_id=None):
    """Aynı iç numarayı taşıyan başka fatura. İptal dahil; numara yeniden açılmaz."""
    from sqlalchemy import func

    anahtar = sistem_no_anahtar(fatura_no)
    if not anahtar:
        return None
    kilit(session, "sistem-no", model.__tablename__, anahtar)
    sorgu = select(model).where(func.lower(func.trim(model.fatura_no)) == anahtar)
    if haric_id:
        sorgu = sorgu.where(model.id != int(haric_id))
    return session.scalar(sorgu.limit(1))


def sistem_cakisma_metni(session, fatura, girilen_no: str) -> str:
    from database.models.cari import Cari

    cari = session.get(Cari, int(fatura.cari_id)) if getattr(fatura, "cari_id", None) else None
    kod = (getattr(cari, "cari_kodu", None) or "").strip()
    unvan = (getattr(cari, "unvan", None) or "").strip()
    tarih = getattr(fatura, "fatura_tarihi", None)
    tarih_metin = tarih.strftime("%d.%m.%Y") if hasattr(tarih, "strftime") else str(tarih or "")
    return (
        f"{girilen_no} sistem numarası başka bir faturada kayıtlı.\n"
        f"Mevcut belge: {fatura.fatura_no} — {tarih_metin} — {kod} {unvan}\n"
        "Kayıt durduruldu. Cari hareketi, stok ve ödeme yazılmadı. "
        "Mevcut belgeyi listeden açabilirsiniz."
    )


def norm_tedarikci_no(deger) -> str:
    """Boşluk ve görünmez kopya karakteri düşer; harf büyüklüğü yok sayılır.

    Baştaki sıfır ve seri ayraçları durur. ``AB-1`` ile ``AB1`` aynı belge değildir.
    """
    s = _GORUNMEZ.sub("", str(deger or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Cf")
    return s.strip().casefold()


def norm_vergi(deger) -> str:
    return re.sub(r"\D", "", str(deger or ""))


def kilit(session, *parcalar: str) -> None:
    """Aynı anahtarı yazan iki terminalden biri bekler. Kilit işlem bitince kalkar."""
    anahtar = "|".join(p for p in parcalar if p)
    if not anahtar:
        return
    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": "alis-fatura|" + anahtar})


def cari_kapsami(session, cari_id: int) -> tuple[set[int], str]:
    """Vergi/TCKN varsa aynı yasal tedarikçinin kartları. Ada göre birleştirme yok."""
    from database.models.cari import Cari

    kendi = int(cari_id)
    cari = session.get(Cari, kendi)
    if cari is None:
        return {kendi}, f"cari:{kendi}"
    vergi = norm_vergi(getattr(cari, "vergi_numarasi", None))
    tc = norm_vergi(getattr(cari, "tc_kimlik", None))
    if len(vergi) >= 10:
        anahtar = f"vkn:{vergi}"
        ham = vergi
        alan = "vergi_numarasi"
    elif len(tc) == 11:
        anahtar = f"tckn:{tc}"
        ham = tc
        alan = "tc_kimlik"
    else:
        return {kendi}, f"cari:{kendi}"
    ids = {kendi}
    for c in session.scalars(select(Cari).where(getattr(Cari, alan).is_not(None))).all():
        if norm_vergi(getattr(c, alan)) == ham:
            ids.add(int(c.id))
    return ids, anahtar


def bul(session, cari_id, tedarikci_fatura_no, haric_id=None, kaynak_kimlik=None):
    """İptal olmayan çakışan alış faturası. Yoksa None."""
    from database.models.alis_faturasi import AlisFaturasi

    if cari_id and norm_tedarikci_no(tedarikci_fatura_no):
        ids, kapsam = cari_kapsami(session, int(cari_id))
        kilit(session, kapsam, norm_tedarikci_no(tedarikci_fatura_no))
        hedef = norm_tedarikci_no(tedarikci_fatura_no)
        sorgu = select(AlisFaturasi).where(
            AlisFaturasi.cari_id.in_(ids),
            AlisFaturasi.durum != "İPTAL",
            AlisFaturasi.tedarikci_fatura_no.is_not(None),
        )
        if haric_id:
            sorgu = sorgu.where(AlisFaturasi.id != int(haric_id))
        for fatura in session.scalars(sorgu).all():
            if norm_tedarikci_no(fatura.tedarikci_fatura_no) == hedef:
                return fatura
    kaynak = (kaynak_kimlik or "").strip()
    if kaynak:
        kilit(session, "kaynak", kaynak)
        sorgu = select(AlisFaturasi).where(
            AlisFaturasi.kaynak_kimlik == kaynak[:80],
            AlisFaturasi.durum != "İPTAL",
        )
        if haric_id:
            sorgu = sorgu.where(AlisFaturasi.id != int(haric_id))
        return session.scalar(sorgu.limit(1))
    return None


def hata(fatura):
    from database.alis_faturasi_service import MukerrerTedarikciFaturaHatasi

    cari = ""
    try:
        cari = (fatura.cari.unvan or "") if fatura.cari is not None else ""
    except Exception:
        cari = ""
    if not cari and fatura.cari_id:
        from database.models.cari import Cari

        kart = fatura.cari_id and getattr(fatura, "cari", None)
        if kart is not None:
            cari = kart.unvan or ""
    no = fatura.tedarikci_fatura_no or fatura.fatura_no
    mesaj = (
        "Bu tedarikçi için bu numaralı fatura zaten kayıtlı. Yeni kayıt oluşturulmadı.\n"
        f"Cari: {cari or fatura.cari_id}\n"
        f"Fatura numarası: {no}\n"
        f"Tarih: {fatura.fatura_tarihi}\n"
        f"Tutar: {fatura.tl_genel_toplam}\n"
        f"Durum: {fatura.durum}\n"
        f"Kayıt no: {fatura.fatura_no} (kimlik {fatura.id})"
    )
    return MukerrerTedarikciFaturaHatasi(mesaj, int(fatura.id), fatura.fatura_no)


def alis_tekil(session, fatura_no: str, cari_id: int | None = None):
    """İç numaradan tek fatura. Birden fazla aday varsa ilki seçilmez."""
    from database.models.alis_faturasi import AlisFaturasi

    no = (fatura_no or "").strip()
    if not no:
        return None
    sorgu = select(AlisFaturasi).where(AlisFaturasi.fatura_no == no)
    if cari_id is not None:
        sorgu = sorgu.where(AlisFaturasi.cari_id == int(cari_id))
    kayitlar = list(session.scalars(sorgu).all())
    if len(kayitlar) == 1:
        return kayitlar[0]
    if len(kayitlar) > 1:
        log.warning(
            "Alış iç numarası birden fazla fatura: %s kimlikler=%s",
            no,
            [int(k.id) for k in kayitlar],
        )
    return None


def sistem_indeks_dene(engine, tablo: str) -> bool:
    """İç fatura numarasına benzersiz indeks. Çakışma varsa kurmaz ve kayıt silmez."""
    from sqlalchemy import inspect

    adlar = {
        "alis_faturalari": "uq_alis_sistem_fatura_no",
        "satis_faturalari": "uq_satis_sistem_fatura_no",
    }
    indeks = adlar.get(tablo)
    if engine is None or not indeks or not tablo.replace("_", "").isalnum():
        return False
    try:
        var = {i.get("name") for i in inspect(engine).get_indexes(tablo)}
    except Exception:
        return False
    if indeks in var:
        return True
    diyalekt = engine.dialect.name
    if diyalekt == "sqlite":
        say_sql = (
            f'SELECT COUNT(*) FROM (SELECT lower(trim(fatura_no)) n FROM "{tablo}" '
            "GROUP BY lower(trim(fatura_no)) HAVING COUNT(*) > 1)"
        )
        olustur = (
            f'CREATE UNIQUE INDEX IF NOT EXISTS {indeks} ON "{tablo}" (fatura_no)'
        )
    else:
        say_sql = (
            f'SELECT COUNT(*) FROM (SELECT lower(btrim(fatura_no)) n FROM "{tablo}" '
            "GROUP BY lower(btrim(fatura_no)) HAVING COUNT(*) > 1) t"
        )
        olustur = (
            f"CREATE UNIQUE INDEX IF NOT EXISTS {indeks} "
            f'ON "{tablo}" (lower(btrim(fatura_no)))'
        )
    with engine.connect() as conn:
        try:
            cakisma = int(conn.execute(text(say_sql)).scalar() or 0)
        except Exception:
            log.exception("sistem no cakisma sayilamadi: %s", tablo)
            return False
        if cakisma:
            log.warning("sistem no indeksi kurulmadi %s cakisma=%s", tablo, cakisma)
            return False
        conn.execute(text(olustur))
        conn.commit()
    return True


def indeks_dene(engine) -> dict:
    """Çakışma yoksa benzersiz indeks kurar. Varsa indeksi kurmaz, kayıt silmez."""
    from sqlalchemy import inspect

    from database.models.alis_faturasi import AlisFaturasi

    sonuc = {"cari": False, "kaynak": False, "cari_cakisma": 0, "kaynak_cakisma": 0}
    if engine is None:
        return sonuc
    try:
        var = {i.get("name") for i in inspect(engine).get_indexes("alis_faturalari")}
    except Exception:
        return sonuc
    diyalekt = engine.dialect.name
    with engine.connect() as conn:
        if INDEKS_CARI not in var:
            cakisma = _cari_cakisma(conn, diyalekt)
            sonuc["cari_cakisma"] = cakisma
            if cakisma == 0:
                conn.execute(text(_cari_indeks_sql(diyalekt)))
                conn.commit()
                sonuc["cari"] = True
        else:
            sonuc["cari"] = True
        if INDEKS_KAYNAK not in var and hasattr(AlisFaturasi, "kaynak_kimlik"):
            cakisma = _kaynak_cakisma(conn, diyalekt)
            sonuc["kaynak_cakisma"] = cakisma
            if cakisma == 0:
                conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_alis_kaynak_kimlik "
                    "ON alis_faturalari (kaynak_kimlik) "
                    "WHERE kaynak_kimlik IS NOT NULL AND kaynak_kimlik <> '' "
                    "AND durum IS NOT 'İPTAL'"
                    if diyalekt == "sqlite" else
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_alis_kaynak_kimlik "
                    "ON alis_faturalari (kaynak_kimlik) "
                    "WHERE kaynak_kimlik IS NOT NULL AND btrim(kaynak_kimlik) <> '' "
                    "AND durum IS DISTINCT FROM 'İPTAL'"
                ))
                conn.commit()
                sonuc["kaynak"] = True
        else:
            sonuc["kaynak"] = INDEKS_KAYNAK in var or not hasattr(AlisFaturasi, "kaynak_kimlik")
    return sonuc


def _cari_indeks_sql(diyalekt: str) -> str:
    if diyalekt == "sqlite":
        return (
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_alis_cari_tedarikci_no "
            "ON alis_faturalari (cari_id, tedarikci_fatura_no) "
            "WHERE tedarikci_fatura_no IS NOT NULL AND tedarikci_fatura_no <> '' "
            "AND durum IS NOT 'İPTAL'"
        )
    return (
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_alis_cari_tedarikci_no "
        "ON alis_faturalari (cari_id, upper(btrim(tedarikci_fatura_no))) "
        "WHERE tedarikci_fatura_no IS NOT NULL AND btrim(tedarikci_fatura_no) <> '' "
        "AND durum IS DISTINCT FROM 'İPTAL'"
    )


def _cari_cakisma(conn, diyalekt: str) -> int:
    if diyalekt == "sqlite":
        sql = (
            "SELECT COUNT(*) FROM ("
            " SELECT cari_id, tedarikci_fatura_no FROM alis_faturalari"
            " WHERE tedarikci_fatura_no IS NOT NULL AND tedarikci_fatura_no <> ''"
            " AND durum IS NOT 'İPTAL'"
            " GROUP BY cari_id, tedarikci_fatura_no HAVING COUNT(*) > 1)"
        )
    else:
        sql = (
            "SELECT COUNT(*) FROM ("
            " SELECT cari_id, upper(btrim(tedarikci_fatura_no)) n FROM alis_faturalari"
            " WHERE tedarikci_fatura_no IS NOT NULL AND btrim(tedarikci_fatura_no) <> ''"
            " AND durum IS DISTINCT FROM 'İPTAL'"
            " GROUP BY cari_id, upper(btrim(tedarikci_fatura_no)) HAVING COUNT(*) > 1) t"
        )
    return int(conn.execute(text(sql)).scalar() or 0)


def _kaynak_cakisma(conn, diyalekt: str) -> int:
    if diyalekt == "sqlite":
        sql = (
            "SELECT COUNT(*) FROM ("
            " SELECT kaynak_kimlik FROM alis_faturalari"
            " WHERE kaynak_kimlik IS NOT NULL AND trim(kaynak_kimlik) <> ''"
            " AND durum IS NOT 'İPTAL'"
            " GROUP BY kaynak_kimlik HAVING COUNT(*) > 1)"
        )
    else:
        sql = (
            "SELECT COUNT(*) FROM ("
            " SELECT kaynak_kimlik FROM alis_faturalari"
            " WHERE kaynak_kimlik IS NOT NULL AND btrim(kaynak_kimlik) <> ''"
            " AND durum IS DISTINCT FROM 'İPTAL'"
            " GROUP BY kaynak_kimlik HAVING COUNT(*) > 1) t"
        )
    try:
        return int(conn.execute(text(sql)).scalar() or 0)
    except Exception:
        return 0
