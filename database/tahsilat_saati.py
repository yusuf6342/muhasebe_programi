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


def hareketlere_saat_ekle(session, satirlar, *, id_alan="id") -> None:
    """Finans hareketi satırlarına hareket kimliğiyle kayıtlı işlem saatini ekler."""
    from database.finans_zaman_service import hareket_zamanlari
    from database.models.finans import FinansHareketi

    satirlar = list(satirlar)
    satirlara_saat_ekle(session, satirlar)
    hedefler = [
        s for s in satirlar
        if s.get(id_alan) is not None and s.get("kaynak_tur", "finans_hareketi") == "finans_hareketi"
    ]
    if not hedefler:
        return
    ids = sorted({int(s[id_alan]) for s in hedefler})
    hareketler = []
    for i in range(0, len(ids), 800):
        hareketler.extend(session.execute(
            select(FinansHareketi.id, FinansHareketi.belge_no, FinansHareketi.hareket_turu,
                   FinansHareketi.tarih).where(FinansHareketi.id.in_(ids[i:i + 800]))
        ).all())
    zamanlar = hareket_zamanlari(session, hareketler)
    for s in hedefler:
        z = zamanlar.get(int(s[id_alan])) or {}
        s["islem_saati"] = saat_sec(s.get("islem_saati")) or z.get("islem_saati")
        s["zaman_bilgisi"] = {**z, "islem_saati": s["islem_saati"]}


def kart_hareketlerine_saat_ekle(session, satirlar) -> None:
    """Kart hareketlerine asıl işlem günündeki saati ekler. Plan satırları saatsiz kalır."""
    from database.finans_zaman_service import hareket_zamanlari
    from database.models.cari import CariIslem
    from database.models.finans import FinansHareketi, KasaMakbuzu, KrediKartiOdeme
    from database.olay_zaman_service import _KART_BAG, kart_ana_belgesi, olay_zamanlari

    satirlar = [s for s in satirlar if s.get("islem_tarihi")]
    if not satirlar:
        return
    odeme_ids = sorted({int(s["odeme_id"]) for s in satirlar if s.get("odeme_id")})
    odemeler = []
    for i in range(0, len(odeme_ids), 800):
        odemeler.extend(session.scalars(
            select(KrediKartiOdeme).where(KrediKartiOdeme.id.in_(odeme_ids[i:i + 800]))).all())
    odeme_no = {int(o.id): (o.belge_no or "").strip() for o in odemeler}
    kokler = {}
    for s in satirlar:
        kok = odeme_no.get(int(s["odeme_id"])) if s.get("odeme_id") else None
        kokler[id(s)] = kok or kart_ana_belgesi(s.get("belge_no") or "")
    ust = {}
    for kok in set(kokler.values()):
        m = _KART_BAG.match(kok)
        if m:
            ust[kok] = m.group(1)
    nolar = sorted({n for n in (*kokler.values(), *ust.values()) if n})
    kartlar, makbuzlar, cariler = [], [], []
    for i in range(0, len(nolar), 800):
        p = nolar[i:i + 800]
        kartlar.extend(session.scalars(select(KrediKartiOdeme).where(KrediKartiOdeme.belge_no.in_(p))).all())
        makbuzlar.extend(session.scalars(select(KasaMakbuzu).where(KasaMakbuzu.belge_no.in_(p))).all())
        cariler.extend(session.scalars(select(CariIslem).where(
            CariIslem.belge_no.in_(p), CariIslem.islem_saati.is_not(None))).all())
    izler: dict[tuple, dict] = {}
    for tablo, kayitlar in (("cari_islemleri", cariler), ("kredi_karti_odemeleri", kartlar),
                            ("kasa_makbuzlari", makbuzlar)):
        zaman = olay_zamanlari(session, tablo, kayitlar)
        for k in kayitlar:
            anahtar = ((k.belge_no or "").strip(), k.tarih)
            z = zaman[int(k.id)]
            onceki = izler.get(anahtar)
            if onceki and onceki.get("islem_saati") and not z.get("islem_saati"):
                z = {**z, "islem_saati": onceki["islem_saati"]}
            izler[anahtar] = z
    fh_ids = sorted({int(s["id"]) for s in satirlar if s.get("id")})
    hareketler = []
    for i in range(0, len(fh_ids), 800):
        hareketler.extend(session.execute(
            select(FinansHareketi.id, FinansHareketi.belge_no, FinansHareketi.hareket_turu,
                   FinansHareketi.tarih).where(FinansHareketi.id.in_(fh_ids[i:i + 800]))).all())
    fh = hareket_zamanlari(session, hareketler)
    for s in satirlar:
        kok, gun = kokler[id(s)], s["islem_tarihi"]
        z = izler.get((ust.get(kok, kok), gun)) or izler.get((kok, gun))
        h = fh.get(int(s["id"])) if s.get("id") and s.get("tarih") == gun else None
        if h and (not z or not z.get("islem_saati")):
            z = {**h, "kayit_zamani": h.get("kayit_zamani") or (z or {}).get("kayit_zamani")}
        z = z or {}
        s["islem_saati"] = z.get("islem_saati")
        s["zaman_bilgisi"] = dict(z)


def saat_yaz(ham) -> str | None:
    try:
        return saat_ayikla(ham)
    except Exception:
        return None
