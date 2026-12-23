"""Tahsilat işlem saati — belge kimliğiyle çözülür; tahmin ve fatura saati yerine geçmez."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from database.islem_saati import saat_ayikla, saat_sec

TAHSILAT_TURLERI = {"Tahsilat", "Ödeme", "Tahsilat iadesi"}
TAHSILAT_ONEK = ("TMK-", "OMK-", "THS-", "AHV-", "POS-", "EVB-TH-", "EVB-KK-")


def tahsilat_belgesi_mi(belge_no: str | None, tur: str | None = None) -> bool:
    no = (belge_no or "").strip().upper()
    if (tur or "").strip() in TAHSILAT_TURLERI:
        return True
    return no.startswith(TAHSILAT_ONEK)


def belge_saatleri(session, belge_nolari) -> dict[str, str | None]:
    """Belge no → kayıtlı tahsilat saati. Yoksa None. Fatura saatini bağımsız tahsilata yazmaz."""
    nolar = sorted({(n or "").strip() for n in belge_nolari if (n or "").strip()})
    sonuc = {n: None for n in nolar}
    if not nolar:
        return sonuc

    from database.models.cari import CariIslem
    from database.models.finans import KasaMakbuzu, KasaMakbuzSatiri, PosValorKaydi
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiTahsilati

    makbuzlar = list(
        session.scalars(select(KasaMakbuzu).where(KasaMakbuzu.belge_no.in_(nolar))).all()
    )
    makbuz_id = {}
    for m in makbuzlar:
        no = (m.belge_no or "").strip()
        makbuz_id[int(m.id)] = no
        sonuc[no] = saat_sec(getattr(m, "islem_saati", None))

    pos_idler = []
    if makbuz_id:
        for mid, pid in session.execute(
            select(KasaMakbuzSatiri.makbuz_id, KasaMakbuzSatiri.pos_valor_id).where(
                KasaMakbuzSatiri.makbuz_id.in_(list(makbuz_id)),
                KasaMakbuzSatiri.pos_valor_id.is_not(None),
            )
        ).all():
            if pid:
                pos_idler.append(int(pid))
    pos_by_id = {}
    if pos_idler:
        for p in session.scalars(select(PosValorKaydi).where(PosValorKaydi.id.in_(pos_idler))).all():
            pos_by_id[int(p.id)] = saat_sec(p.islem_saati)
    if makbuz_id:
        for mid, pid in session.execute(
            select(KasaMakbuzSatiri.makbuz_id, KasaMakbuzSatiri.pos_valor_id).where(
                KasaMakbuzSatiri.makbuz_id.in_(list(makbuz_id)),
                KasaMakbuzSatiri.pos_valor_id.is_not(None),
            )
        ).all():
            no = makbuz_id.get(int(mid))
            if no and not sonuc.get(no):
                sonuc[no] = pos_by_id.get(int(pid))

    eksik = [n for n, s in sonuc.items() if not s]
    if eksik:
        for p in session.scalars(select(PosValorKaydi).where(PosValorKaydi.belge_no.in_(eksik))).all():
            no = (p.belge_no or "").strip()
            if no in sonuc and not sonuc[no]:
                sonuc[no] = saat_sec(p.islem_saati)

    faturalar = {
        (f.fatura_no or "").strip(): f
        for f in session.scalars(select(SatisFaturasi).where(SatisFaturasi.fatura_no.in_(nolar))).all()
    }
    if faturalar:
        fid = {int(f.id): no for no, f in faturalar.items()}
        tahsilatlar = list(
            session.scalars(
                select(SatisFaturasiTahsilati).where(SatisFaturasiTahsilati.fatura_id.in_(list(fid)))
            ).all()
        )
        by_fatura: dict[int, list] = {}
        for t in tahsilatlar:
            by_fatura.setdefault(int(t.fatura_id), []).append(t)
        for no, f in faturalar.items():
            if sonuc.get(no):
                continue
            satirlar = by_fatura.get(int(f.id), [])
            kendi = None
            for t in satirlar:
                kendi = saat_sec(getattr(t, "islem_saati", None))
                if kendi:
                    break
            if kendi:
                sonuc[no] = kendi
                continue
            # Eski satırda tahsilat saati yoksa yalnız tahsilat tarihi fatura tarihiyle aynıysa
            # fatura saati gösterilir. Sonraki gün tahsilatında fatura saati kullanılmaz.
            if satirlar and all(
                (t.tahsilat_tarihi or f.fatura_tarihi) == f.fatura_tarihi for t in satirlar
            ):
                sonuc[no] = saat_sec(getattr(f, "islem_saati", None))
            elif not satirlar and getattr(f, "islem_saati", None):
                sonuc[no] = saat_sec(f.islem_saati)

    eksik = [n for n, s in sonuc.items() if not s]
    if eksik:
        for belge_no, saat in session.execute(
            select(CariIslem.belge_no, CariIslem.islem_saati).where(
                CariIslem.belge_no.in_(eksik),
                CariIslem.islem_turu.in_(("Tahsilat", "Ödeme", "Tahsilat iadesi")),
            )
        ).all():
            no = (belge_no or "").strip()
            if no in sonuc and not sonuc[no]:
                sonuc[no] = saat_sec(saat)
    return sonuc


def satirlara_saat_ekle(session, satirlar, *, belge_alan="belge_no") -> None:
    """Tahsilat satırlarına kayıtlı saati ekler. Diğer hareketlerde alanı boş bırakır."""
    from database.islem_saati import saat_sec

    saatler = belge_saatleri(session, [s.get(belge_alan) for s in satirlar])
    for satir in satirlar:
        no = (satir.get(belge_alan) or "").strip()
        tur = satir.get("tur") or satir.get("hareket_turu") or satir.get("ayrintili_tur")
        hareket = (satir.get("hareket_turu") or "").strip().upper()
        tahsilat = tahsilat_belgesi_mi(no, tur) or hareket in {
            "TAHSİLAT MAKBUZU", "CARİ TAHSİLAT", "ALINAN HAVALE", "POS TAHSİLAT", "FATURA TAHSİLATI",
        }
        if not tahsilat and not saatler.get(no):
            satir.setdefault("islem_saati", satir.get("islem_saati"))
            continue
        mevcut = saat_sec(satir.get("islem_saati"))
        satir["islem_saati"] = mevcut or saatler.get(no)


def saat_yaz(ham) -> str | None:
    try:
        return saat_ayikla(ham)
    except Exception:
        return None
