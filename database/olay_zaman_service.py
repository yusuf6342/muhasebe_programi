"""Mali olayların işlem saati, merkezi kayıt zamanı ve değişiklik zamanı.

Kendi saat sütunu olmayan mali kayıtlar bu yan tabloda tutulur. Saat sütunu olan
belgelerde belge sütunu esastır; yan tablo kaynak, hassasiyet ve zaman izini saklar.
"""

from __future__ import annotations

import re
import weakref
from datetime import date, datetime, time

from sqlalchemy import DateTime, Index, Integer, String, event, inspect, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from database.database import Base
from database.islem_saati import aktarim_mi, saat_hassasiyeti, saat_sec

# tablo: (belge alanı, tarih alanı, kendi saat alanı)
OLAYLAR: dict[str, tuple[str, str, str | None]] = {
    "kasa_makbuzlari": ("belge_no", "tarih", "islem_saati"),
    "satis_faturalari": ("fatura_no", "fatura_tarihi", "islem_saati"),
    "alis_faturalari": ("fatura_no", "fatura_tarihi", "islem_saati"),
    "hizmet_faturalari": ("fatura_no", "fatura_tarihi", "islem_saati"),
    "satis_iade_faturalari": ("iade_no", "iade_tarihi", "islem_saati"),
    "alis_iade_faturalari": ("iade_no", "iade_tarihi", None),
    "pos_valor_kayitlari": ("belge_no", "tahsilat_tarihi", "islem_saati"),
    "satis_faturasi_tahsilatlari": ("", "tahsilat_tarihi", "islem_saati"),
    "cari_islemleri": ("belge_no", "tarih", "islem_saati"),
    "kredi_karti_odemeleri": ("belge_no", "tarih", None),
    "kredi_karti_ekstre_odemeleri": ("belge_no", "tarih", None),
    "nakit_avanslari": ("belge_no", "islem_tarihi", None),
    "banka_borc_alacak_dekontlari": ("belge_no", "tarih", None),
    "banka_kredileri": ("belge_no", "kullandirim_tarihi", None),
    "banka_kredi_odemeleri": ("odeme_belge_no", "odeme_tarihi", None),
    "gider_fisleri": ("belge_no", "tarih", None),
    "gelir_fisleri": ("belge_no", "tarih", None),
    "cek_senet_evraklari": ("portfoy_no", "duzenleme_tarihi", None),
    "cek_senet_hareketleri": ("", "tarih", None),
    "kk_cekimleri": ("belge_no", "tarih", None),
    "cari_virman_makbuzlari": ("belge_no", "tarih", None),
    "satis_iade_odemeleri": ("belge_no", "tarih", None),
    "satis_siparisleri": ("siparis_no", "siparis_tarihi", "siparis_saati"),
    "alis_siparisleri": ("siparis_no", "siparis_tarihi", None),
    "satis_irsaliyeleri": ("irsaliye_no", "irsaliye_tarihi", None),
    "alis_irsaliyeleri": ("irsaliye_no", "irsaliye_tarihi", None),
    "satis_siparisi_tahsilatlari": ("", "tahsilat_tarihi", None),
    "alis_siparisi_odemeleri": ("", "odeme_tarihi", None),
    "gunluk_faiz_kayitlari": ("gider_belge_no", "gun", None),
    "sarf_tuketim_fisleri": ("fis_no", "fis_tarihi", None),
}

KAYNAK_ETIKETI = {
    "islem": "Programdaki işlem anı",
    "kullanici": "Kullanıcının girdiği saat",
    "kaynak_belge": "Kaynak belgenin saati",
    "aktarim": "Dış aktarım",
    "geri_tarih": "Geriye tarihli kayıt; saat bilinmiyor",
    "ileri_tarih": "İleri tarihli kayıt; gerçekleşmiş sayılmadı",
    "bilinmiyor": "Saat bilinmiyor",
    "eski": "Eski kayıt",
}

_KART_BAG = re.compile(r"^(.+)-K\d+$")
_TAKSIT_BAG = re.compile(r"^(.+)-T\d+$")


class IslemOlayZamani(Base):
    __tablename__ = "islem_olay_zamanlari"
    __table_args__ = (Index("ix_islem_olay_zaman_belge", "belge_no"),)

    tablo: Mapped[str] = mapped_column(String(40), primary_key=True)
    kayit_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    belge_no: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    islem_saati: Mapped[str | None] = mapped_column(String(8), nullable=True)
    kayit_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    guncelleme_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    kaynak: Mapped[str] = mapped_column(String(20), nullable=False, default="islem")
    hassasiyet: Mapped[str | None] = mapped_column(String(8), nullable=True)


_T = IslemOlayZamani.__table__
_VAR = weakref.WeakKeyDictionary()
# Fatura tahsilatı/ödemesi bağımsız olaydır; faturanın saati bacağa taşınmaz.
_BAGIMSIZ_BACAK = {
    "satis_faturalari", "alis_faturalari", "hizmet_faturalari",
    "satis_iade_faturalari", "alis_iade_faturalari", "banka_kredileri",
    "satis_siparisleri", "alis_siparisleri", "satis_irsaliyeleri", "alis_irsaliyeleri",
    "cek_senet_evraklari",
}


def tablo_var(conn, *, olustur: bool = False) -> bool:
    motor = getattr(conn, "engine", conn)
    if _VAR.get(motor):
        return True
    var = inspect(conn).has_table(_T.name)
    if not var and olustur:
        _T.create(conn, checkfirst=True)
        var = True
    if var:
        _VAR[motor] = True
    return var


@event.listens_for(Session, "after_soft_rollback")
def _geri_alindi(session, _transaction):
    try:
        bind = session.get_bind()
        _VAR.pop(getattr(bind, "engine", bind), None)
    except Exception:
        pass


def _gun(deger) -> date | None:
    if isinstance(deger, datetime):
        return deger.date()
    return deger if isinstance(deger, date) else None


def _saat(deger) -> str | None:
    if isinstance(deger, time):
        return deger.strftime("%H:%M:%S")
    return saat_sec(deger)


def _ana_belge(tablo: str, no: str) -> str:
    if tablo == "kredi_karti_odemeleri":
        m = _KART_BAG.match(no)
        if m:
            return m.group(1)
    return no


def kaynak_bildir(session, tablo: str, belge_no: str, kaynak: str) -> None:
    from database.finans_zaman_service import _durum

    _durum(session).setdefault("olay_kaynak", {})[(tablo, (belge_no or "").strip())] = kaynak


def _yeni_kayit(session, d, tablo, obj, an) -> dict:
    no_alan, tarih_alan, saat_alan = OLAYLAR[tablo]
    no = str(getattr(obj, no_alan, "") or "").strip() if no_alan else ""
    ana = _ana_belge(tablo, no)
    tarih = _gun(getattr(obj, tarih_alan, None))
    bildirilen = d.get("olay_kaynak", {}).get((tablo, no))
    aktarim = aktarim_mi(session) or no.upper().startswith("EVB-")
    if saat_alan:
        saat = _saat(getattr(obj, saat_alan, None))
        if bildirilen:
            kaynak = bildirilen
        elif aktarim:
            kaynak = "aktarim"
        elif saat:
            kaynak = "islem" if saat in (an.strftime("%H:%M:%S"), an.strftime("%H:%M")) else "kullanici"
        elif tarih and tarih > an.date():
            kaynak = "ileri_tarih"
        elif tarih and tarih < an.date():
            kaynak = "geri_tarih"
        else:
            kaynak = "bilinmiyor"
    elif ana and ana in d["olay"] and d["olay"][ana][2] in (None, tarih):
        saat, kaynak = d["olay"][ana][:2]
        if bildirilen:
            kaynak = bildirilen
    elif aktarim:
        saat, kaynak = None, "aktarim"
    elif tarih == an.date():
        saat, kaynak = an.strftime("%H:%M:%S"), "islem"
    else:
        saat = None
        kaynak = "ileri_tarih" if tarih and tarih > an.date() else "geri_tarih"
    if tablo in ("cari_islemleri", "pos_valor_kayitlari") and not saat and not bildirilen:
        pass
    elif no and tablo not in _BAGIMSIZ_BACAK and no not in d["olay"]:
        bacak = kaynak if kaynak == "islem" or not saat else "kaynak_belge"
        d["olay"][no] = (saat, bacak, tarih)
    return {
        "tablo": tablo, "kayit_id": int(obj.id), "belge_no": no[:80], "islem_saati": saat,
        "kayit_zamani": an, "guncelleme_zamani": None, "kaynak": kaynak,
        "hassasiyet": saat_hassasiyeti(saat),
    }


def _bacaklari_esitle(conn, d, no: str, saat, kaynak: str, tarih=None) -> None:
    """Aynı işlemde yazılmış yeni finans bacakları kaynak olayın saatini taşır."""
    from database.finans_zaman_service import _T as F

    ids = [hid for hid, (bno, t) in d["yeni"].items() if bno == no and (tarih is None or t == tarih)]
    if not ids:
        return
    conn.execute(
        F.update().where(F.c.finans_hareket_id.in_(ids), F.c.guncelleme_zamani.is_(None))
        .values(islem_saati=saat, kaynak=kaynak)
    )


@event.listens_for(Session, "after_flush")
def _olaylari_yaz(session, _ctx) -> None:
    yeniler = [o for o in session.new if getattr(o, "__tablename__", None) in OLAYLAR]
    degisen = [o for o in session.dirty if getattr(o, "__tablename__", None) in OLAYLAR]
    silinen = [o for o in session.deleted if getattr(o, "__tablename__", None) in OLAYLAR]
    if not (yeniler or degisen or silinen):
        return
    from database.finans_zaman_service import _durum, oturum_ani

    conn = session.connection()
    d = _durum(session)
    if silinen and tablo_var(conn):
        for o in silinen:
            kosul = (_T.c.tablo == o.__tablename__) & (_T.c.kayit_id == int(o.id))
            satir = conn.execute(select(_T).where(kosul)).mappings().first()
            if satir is not None:
                d.setdefault("olay_onceki", {}).setdefault(
                    (o.__tablename__, satir["belge_no"]), []).append(dict(satir))
                conn.execute(_T.delete().where(kosul))
    if yeniler:
        tablo_var(conn, olustur=True)
        an = oturum_ani(session)
        sira = list(OLAYLAR)
        for o in sorted(yeniler, key=lambda x: sira.index(x.__tablename__)):
            tablo = o.__tablename__
            if getattr(o, "id", None) is None:
                continue
            veri = _yeni_kayit(session, d, tablo, o, an)
            onceki = d.get("olay_onceki", {}).get((tablo, veri["belge_no"]))
            if onceki and veri["belge_no"]:
                eski = onceki.pop(0)
                veri["kayit_zamani"] = eski["kayit_zamani"]
                veri["guncelleme_zamani"] = an
                if not OLAYLAR[tablo][2]:
                    veri.update(islem_saati=eski["islem_saati"], kaynak=eski["kaynak"],
                                hassasiyet=eski["hassasiyet"])
            kosul = (_T.c.tablo == tablo) & (_T.c.kayit_id == veri["kayit_id"])
            conn.execute(_T.delete().where(kosul))
            conn.execute(_T.insert().values(**veri))
            if veri["guncelleme_zamani"] is None:
                d.setdefault("olay_yeni", set()).add((tablo, veri["kayit_id"]))
            no = veri["belge_no"]
            if no and no in d["olay"] and tablo not in _BAGIMSIZ_BACAK:
                _bacaklari_esitle(conn, d, no, *d["olay"][no])
    if degisen:
        var = tablo_var(conn)
        for o in degisen:
            if not session.is_modified(o, include_collections=False):
                continue
            tablo = o.__tablename__
            no_alan, tarih_alan, saat_alan = OLAYLAR[tablo]
            no = str(getattr(o, no_alan, "") or "").strip() if no_alan else ""
            kosul = (_T.c.tablo == tablo) & (_T.c.kayit_id == int(o.id))
            satir = conn.execute(select(_T).where(kosul)).mappings().first() if var else None
            saat_degisti = bool(saat_alan) and inspect(o).attrs[saat_alan].history.has_changes()
            if satir is None and not saat_degisti:
                continue
            if not saat_degisti and (tablo, int(o.id)) in d.get("olay_yeni", ()):
                if satir is not None and satir["belge_no"] != no[:80]:
                    conn.execute(_T.update().where(kosul).values(belge_no=no[:80]))
                continue
            an = oturum_ani(session)
            deger = {"guncelleme_zamani": an, "belge_no": no[:80]}
            if saat_degisti:
                saat = _saat(getattr(o, saat_alan, None))
                bu_islemde = (tablo, int(o.id)) in d.get("olay_yeni", ())
                kaynak = d.get("olay_kaynak", {}).get((tablo, no))
                if not kaynak:
                    if bu_islemde and no in d["olay"] and d["olay"][no][0] == saat:
                        kaynak = d["olay"][no][1]
                    elif bu_islemde and saat in (an.strftime("%H:%M:%S"), an.strftime("%H:%M")):
                        kaynak = "islem"
                    else:
                        kaynak = "kullanici" if saat else "bilinmiyor"
                deger.update(islem_saati=saat, kaynak=kaynak, hassasiyet=saat_hassasiyeti(saat))
                if bu_islemde:
                    deger["guncelleme_zamani"] = None
                if no and tablo not in _BAGIMSIZ_BACAK and (tablo != "cari_islemleri" or no not in d["olay"]):
                    bacak = kaynak if kaynak == "islem" or not saat else "kaynak_belge"
                    d["olay"][no] = (saat, bacak, _gun(getattr(o, tarih_alan, None)))
                    _bacaklari_esitle(conn, d, no, *d["olay"][no])
            if satir is not None:
                conn.execute(_T.update().where(kosul).values(**deger))
            else:
                tablo_var(conn, olustur=True)
                var = True
                conn.execute(_T.insert().values(
                    tablo=tablo, kayit_id=int(o.id), kayit_zamani=None, **deger))


def olay_zamanlari(session, tablo: str, kayitlar) -> dict[int, dict]:
    """Kayıt kimliği → zaman bilgisi. Salt okunur."""
    kayitlar = [k for k in kayitlar if k is not None and getattr(k, "id", None) is not None]
    if not kayitlar:
        return {}
    ids = [int(k.id) for k in kayitlar]
    conn = session.connection()
    kayitli: dict[int, dict] = {}
    if tablo_var(conn):
        for i in range(0, len(ids), 800):
            for r in conn.execute(select(_T).where(_T.c.tablo == tablo, _T.c.kayit_id.in_(ids[i:i + 800]))).mappings():
                kayitli[int(r["kayit_id"])] = dict(r)
    saat_alan = OLAYLAR.get(tablo, ("", "", None))[2]
    sonuc = {}
    for k in kayitlar:
        r = kayitli.get(int(k.id), {})
        saat = _saat(getattr(k, saat_alan, None)) if saat_alan else _saat(r.get("islem_saati"))
        kayit = r.get("kayit_zamani")
        if kayit is None:
            ham = getattr(k, "olusturma_tarihi", None)
            if isinstance(ham, datetime):
                from database.islem_saati import ISTANBUL

                kayit = ham.astimezone(ISTANBUL).replace(tzinfo=None) if ham.tzinfo else ham
        sonuc[int(k.id)] = {
            "islem_saati": saat,
            "kayit_zamani": kayit,
            "guncelleme_zamani": r.get("guncelleme_zamani"),
            "kaynak": r.get("kaynak") or "eski",
            "hassasiyet": saat_hassasiyeti(saat),
        }
    return sonuc


def belge_olay_saatleri(session, nolar) -> dict[str, dict]:
    """Belge numarası → yan tablodaki zaman. Çelişen saatler tek değere indirilmez."""
    nolar = sorted({(n or "").strip() for n in nolar if (n or "").strip()})
    if not nolar:
        return {}
    conn = session.connection()
    if not tablo_var(conn):
        return {}
    gruplar: dict[str, list[dict]] = {}
    for i in range(0, len(nolar), 800):
        for r in conn.execute(select(_T).where(_T.c.belge_no.in_(nolar[i:i + 800]))).mappings():
            gruplar.setdefault(r["belge_no"], []).append(dict(r))
    sira = {t: i for i, t in enumerate(OLAYLAR)}
    sonuc = {}
    for no, satirlar in gruplar.items():
        satirlar.sort(key=lambda r: (sira.get(r["tablo"], 99), r["kayit_id"]))
        ilk = satirlar[0]
        saatler = {r["islem_saati"] for r in satirlar if r["islem_saati"] and r["tablo"] == ilk["tablo"]}
        if len(saatler) > 1:
            continue
        sonuc[no] = ilk
    return sonuc


def defter_saatlerini_ekle(session, kayitlar) -> None:
    """Cari defter satırlarına kaynak belgenin aynı günkü işlem saatini ekler. Salt okunur."""
    from database.islem_saati import ZAMAN_CELISKI
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi
    from database.tahsilat_saati import tahsilat_belgesi_mi

    eksik = [k for k in kayitlar if k.get("belge_no") and not k.get("islem_saati")]
    if not eksik:
        return
    nolar = sorted({(k["belge_no"] or "").strip() for k in eksik})
    belgeler: dict[tuple, set] = {}
    kaynaklar = (
        (SatisFaturasi.fatura_no, SatisFaturasi.fatura_tarihi, SatisFaturasi.islem_saati),
        (AlisFaturasi.fatura_no, AlisFaturasi.fatura_tarihi, AlisFaturasi.islem_saati),
        (HizmetFaturasi.fatura_no, HizmetFaturasi.fatura_tarihi, HizmetFaturasi.islem_saati),
        (SatisIadeFaturasi.iade_no, SatisIadeFaturasi.iade_tarihi, SatisIadeFaturasi.islem_saati),
    )
    for i in range(0, len(nolar), 800):
        parca = nolar[i:i + 800]
        for no_c, tarih_c, saat_c in kaynaklar:
            for no, tarih, saat in session.execute(
                select(no_c, tarih_c, saat_c).where(no_c.in_(parca), saat_c.is_not(None))
            ):
                s = saat_sec(saat)
                if s:
                    belgeler.setdefault(((no or "").strip(), tarih), set()).add(s)
    olaylar = belge_olay_saatleri(session, nolar)
    for k in eksik:
        no = (k["belge_no"] or "").strip()
        tarih = _gun(k.get("tarih"))
        tahsilat = tahsilat_belgesi_mi(no, k.get("tur"))
        adaylar = belgeler.get((no, tarih))
        if adaylar and not tahsilat:
            k["islem_saati"] = next(iter(adaylar)) if len(adaylar) == 1 else ZAMAN_CELISKI
            continue
        o = olaylar.get(no)
        if o is None or not o.get("islem_saati") or o["tablo"] == "cari_islemleri":
            continue
        if tahsilat and o["tablo"] in _BAGIMSIZ_BACAK:
            continue
        kayit = o.get("kayit_zamani")
        if kayit is not None and kayit.date() == tarih:
            k["islem_saati"] = saat_sec(o["islem_saati"])


def zaman_aciklamasi(z: dict | None) -> str:
    """Ayrıntı/ipucu: işlem saati kaynağı, kayıt ve değişiklik zamanı."""
    from database.islem_saati import saat_metni

    z = z or {}
    satirlar = [f"İşlem Saati: {saat_metni(z.get('islem_saati'))}"]
    kaynak = KAYNAK_ETIKETI.get(z.get("kaynak") or "")
    if kaynak:
        satirlar.append(f"Saat kaynağı: {kaynak}")
    if z.get("kayit_zamani"):
        satirlar.append(f"Kayıt Saati: {z['kayit_zamani']:%d.%m.%Y %H:%M:%S}")
    if z.get("guncelleme_zamani"):
        satirlar.append(f"Son değişiklik: {z['guncelleme_zamani']:%d.%m.%Y %H:%M:%S}")
    return "\n".join(satirlar)


def kart_ana_belgesi(no: str) -> str:
    m = _TAKSIT_BAG.match((no or "").strip())
    return m.group(1) if m else (no or "").strip()

