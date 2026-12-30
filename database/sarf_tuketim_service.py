"""İşletme sarf tüketim fişi servisi.

Taslak stok ve muhasebe etkisi üretmez. Onay, ortak FIFO çıkışıyla SARF TÜKETİM ÇIKIŞ hareketlerini
ve muhasebe olayını tek işlemde yazar. Cari, satış, ödeme ve KDV kaydı oluşmaz.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import and_, func, inspect, or_, select, text, update
from sqlalchemy.orm import selectinload

from database import olay_zaman_service  # noqa: F401 — işlem saati izi
from database.access import AccessError, maliyet_izinli, yazma_zorunlu, yetki_zorunlu
from database.database import company_db, get_session
from database.models.sarf_tuketim import (
    DURUM_ETIKET,
    DURUM_IPTAL,
    DURUM_ONAYLI,
    DURUM_TASLAK,
    KULLANIM_YERLERI,
    SarfTuketimFisi,
    SarfTuketimHesapAyari,
    SarfTuketimKatmani,
    SarfTuketimSatiri,
)
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu
from database.satis_siparisi_service import decimal
from database.session_manager import oturum
from database.stok_service import SARF_TUKETIM_CIKIS, StokService
from database.turkce_normalize import turkce_normalize

EVRAK = "sarf_tuketim"
SEMA_SURUMU = 1
KART_TURU_KODU = "MALZEME"
AYAR_STOK = "stok"
AYAR_GIDER = "gider"
AYAR_YERI = "Stoklar → Sarf Tüketim Fişleri → Hesap Ayarları"

SIFIR = Decimal("0")
_KURUS = Decimal("0.01")
_DORT = Decimal("0.0001")
_MODELLER = (SarfTuketimFisi, SarfTuketimSatiri, SarfTuketimKatmani, SarfTuketimHesapAyari)
_HAZIR: set[tuple[int, str]] = set()


class SarfDurumHatasi(ValueError):
    """Fiş beklenen durumda değil (çift tıklama veya ikinci terminal)."""


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def _para(v) -> Decimal:
    return _d(v).quantize(_KURUS, rounding=ROUND_HALF_UP)


def _dort(v) -> Decimal:
    return _d(v).quantize(_DORT, rounding=ROUND_HALF_UP)


def _miktar_metni(v) -> str:
    s = f"{_dort(v):f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def _kullanici() -> str | None:
    return (oturum.ad_soyad or oturum.kullanici_adi) or None


def gider_anahtari(kullanim_yeri: str) -> str:
    return f"{AYAR_GIDER}:{kullanim_yeri}"


def tablo_var(session) -> bool:
    var = session.info.get("_sarf_tuketim_tablosu")
    if var is None:
        var = inspect(session.connection()).has_table(SarfTuketimFisi.__tablename__)
        session.info["_sarf_tuketim_tablosu"] = var
    return bool(var)


def sema_hazirla() -> None:
    from database.modul_sema import surum_uygula

    eng = company_db.engine
    if eng is None:
        return
    anahtar = (id(eng), str(eng.url))
    if anahtar in _HAZIR:
        return

    def _gecis(e):
        for m in _MODELLER:
            m.__table__.create(e, checkfirst=True)

    surum_uygula(eng, EVRAK, SEMA_SURUMU, _gecis)
    insp = inspect(eng)
    if not all(insp.has_table(m.__tablename__) for m in _MODELLER):
        _gecis(eng)
    _HAZIR.add(anahtar)


# ------------------------------------------------------------------ kart türü
def _eski_tur_adlari(session) -> list[str]:
    from database.kart_turu_service import _STOK_ESKI_ESLEME, _norm

    adlar = session.scalars(select(StokKarti.kart_turu).where(StokKarti.ana_kart_turu_id.is_(None)).distinct())
    return [a for a in adlar if _STOK_ESKI_ESLEME.get(_norm(a)) == KART_TURU_KODU]


def malzeme_kosulu(session):
    """Malzeme ana kart türü; tür kimliği olmayan eski kartlarda projenin tür eşleştirmesi."""
    from database.models.kart_turu import KAPSAM_STOK, KartAnaTuru

    turler = select(KartAnaTuru.id).where(KartAnaTuru.kapsam == KAPSAM_STOK, KartAnaTuru.kod == KART_TURU_KODU)
    kosul = StokKarti.ana_kart_turu_id.in_(turler)
    eski = _eski_tur_adlari(session)
    if eski:
        kosul = or_(kosul, and_(StokKarti.ana_kart_turu_id.is_(None), StokKarti.kart_turu.in_(eski)))
    return kosul


def secim_kosullari() -> tuple:
    with get_session() as s:
        return (malzeme_kosulu(s),)


def malzeme_mi(session, kart: StokKarti) -> bool:
    from database.kart_turu_service import _STOK_ESKI_ESLEME, _norm
    from database.models.kart_turu import KAPSAM_STOK, KartAnaTuru

    if kart.ana_kart_turu_id:
        tur = session.get(KartAnaTuru, int(kart.ana_kart_turu_id))
        return tur is not None and tur.kapsam == KAPSAM_STOK and tur.kod == KART_TURU_KODU
    return _STOK_ESKI_ESLEME.get(_norm(kart.kart_turu)) == KART_TURU_KODU


def malzeme_ara(metin: str, limit: int = 50) -> list[StokKarti]:
    from database.search_service import SearchService, tokenize_query

    if not tokenize_query(metin or ""):
        return []
    return list(SearchService.search_stocks(
        metin, limit=limit, kapsam="aktif", ek_kosullar=secim_kosullari()).get("urunler") or [])


# ------------------------------------------------------------------ doğrulama
def _goruntuleme() -> None:
    yetki_zorunlu("stok_goruntuleme", "goruntuleme", "stok_duzenleme")


def _depo(session, depo_id) -> Depo:
    from database.konsinye_service import KonsinyeService

    depo = session.get(Depo, int(depo_id)) if depo_id else None
    if depo is None:
        raise ValueError("Depo seçin.")
    if not depo.aktif:
        raise ValueError(f"{depo.ad} deposu pasif; aktif bir depo seçin.")
    if KonsinyeService.sanal_depo_mu(depo.ad):
        raise ValueError("Konsinye deposundan sarf tüketimi yapılamaz.")
    return depo


def _sube(session, sube_id=None) -> int:
    from database.donem_service import DonemService
    from database.models.sube import Sube
    from database.sube_service import SubeService

    istenen = sube_id or getattr(oturum, "sube_id", None)
    sid = SubeService.transaction_subesi(session, istenen)
    sube = session.get(Sube, sid)
    if sube is None or not sube.aktif or int(sube.firma_id) != int(DonemService._yerel_firma_id(session)):
        raise AccessError("Seçilen şube bu firmaya ait değil veya aktif değil.")
    return sid


def _kart(session, stok_id, sira: int) -> StokKarti:
    kart = session.get(StokKarti, int(stok_id)) if stok_id else None
    if kart is None or kart.is_deleted:
        raise ValueError(f"{sira}. satır: malzeme kartı bulunamadı.")
    if not kart.aktif:
        raise ValueError(f"{sira}. satır: {kart.stok_kodu} — {kart.stok_adi} pasif kart.")
    if not malzeme_mi(session, kart):
        raise ValueError(f"{sira}. satır: {kart.stok_kodu} — {kart.stok_adi} Sarf Malzeme / Malzeme türünde değil.")
    return kart


def _donem(session, tarih: date) -> None:
    from database.muhasebe_service import kapali_donem_zorunlu_degil

    kapali_donem_zorunlu_degil(session, tarih, "Sarf tüketim fişi")


# ------------------------------------------------------------------ stok / maliyet
def _lotlar(session, stok_id: int, depo_id: int, *, kilitle: bool = False) -> list[StokLotu]:
    from database.konsinye_satis_service import firma_lotu_kosulu

    q = select(StokLotu).where(
        StokLotu.stok_id == int(stok_id), StokLotu.depo_id == int(depo_id),
        StokLotu.kalan_miktar > 0, firma_lotu_kosulu(),
    ).order_by(StokLotu.giris_tarihi, StokLotu.id)
    if kilitle:
        q = q.with_for_update().execution_options(populate_existing=True)
    return list(session.scalars(q).all())


def _lot_maliyeti(lot: StokLotu) -> Decimal | None:
    if lot.maliyet_bekleniyor:
        return None
    m = _d(lot.birim_maliyet)
    return m if m > 0 else None


def _tahmin(session, depo_id: int, talepler: list[tuple[int, Decimal]]) -> list[dict[str, Any]]:
    """Satır sırasıyla FIFO önizlemesi. Aynı malzemenin önceki satırları katmandan düşülür."""
    katman: dict[int, list[list]] = {}
    mevcut: dict[int, Decimal] = {}
    out = []
    for stok_id, temel in talepler:
        if stok_id not in katman:
            lotlar = _lotlar(session, stok_id, depo_id)
            katman[stok_id] = [[_d(l.kalan_miktar), _lot_maliyeti(l)] for l in lotlar]
            mevcut[stok_id] = sum((k[0] for k in katman[stok_id]), SIFIR)
        kalan, tutar, bilinmiyor = temel, SIFIR, False
        for k in katman[stok_id]:
            if kalan <= 0:
                break
            al = min(kalan, k[0])
            if al <= 0:
                continue
            k[0] -= al
            kalan -= al
            if k[1] is None:
                bilinmiyor = True
            else:
                tutar += al * k[1]
        out.append({
            "mevcut": mevcut[stok_id],
            "tutar": None if bilinmiyor or kalan > 0 else _para(tutar),
            "eksik": kalan,
            "maliyet_yok": bilinmiyor,
        })
    return out


def _birimler(kart: StokKarti) -> list[str]:
    ana = (kart.birim or "Adet").strip() or "Adet"
    out = [ana]
    for b in kart.birimler or []:
        ad = (b.birim_adi or "").strip()
        if not ad or ad in out or getattr(b, "aktif", True) is False:
            continue
        try:
            StokService.birim_carpani_kesin(kart, ad)
        except ValueError:
            continue
        out.append(ad)
    return out


def malzeme_bilgisi(stok_id: int, depo_id: int, birim: str | None = None) -> dict[str, Any]:
    _goruntuleme()
    with get_session() as s:
        kart = _kart(s, stok_id, 1)
        depo = _depo(s, depo_id)
        birim = (birim or kart.birim or "Adet").strip()
        carpan = _d(StokService.birim_carpani_kesin(kart, birim))
        lotlar = _lotlar(s, kart.id, depo.id)
        mevcut = sum((_d(l.kalan_miktar) for l in lotlar), SIFIR)
        ilk = _lot_maliyeti(lotlar[0]) if lotlar else None
        return {
            "stok_id": int(kart.id), "stok_kodu": kart.stok_kodu, "stok_adi": kart.stok_adi,
            "birim": birim, "birimler": _birimler(kart), "carpan": carpan,
            "mevcut": _dort(mevcut / carpan),
            "birim_maliyet": _dort(ilk * carpan) if ilk is not None and maliyet_izinli() else None,
        }


def onizle(depo_id: int, satirlar: list[dict]) -> dict[str, Any]:
    """Form için tahmini FIFO maliyeti. Kayıt yazmaz."""
    _goruntuleme()
    izin = maliyet_izinli()
    with get_session() as s:
        depo = _depo(s, depo_id)
        hazir = []
        for i, v in enumerate(satirlar, 1):
            kart = _kart(s, v.get("stok_id"), i)
            carpan = _d(StokService.birim_carpani_kesin(kart, v.get("birim") or kart.birim))
            miktar = _dort(v.get("miktar"))
            hazir.append((kart, carpan, miktar, _dort(miktar * carpan)))
        tahmin = _tahmin(s, depo.id, [(k.id, t) for k, _c, _m, t in hazir])
        sonuc, toplam, eksik_maliyet = [], SIFIR, False
        for (kart, carpan, miktar, temel), t in zip(hazir, tahmin):
            tutar = t["tutar"] if temel > 0 else SIFIR
            if tutar is None:
                eksik_maliyet = True
            else:
                toplam += tutar
            sonuc.append({
                "mevcut": _dort(t["mevcut"] / carpan),
                "tutar": tutar if izin else None,
                "birim_maliyet": _dort(tutar / miktar) if izin and tutar is not None and miktar > 0 else None,
                "eksik": _dort(t["eksik"] / carpan) if t["eksik"] > 0 else SIFIR,
                "maliyet_yok": t["maliyet_yok"],
            })
        return {"satirlar": sonuc, "toplam": None if eksik_maliyet or not izin else _para(toplam),
                "eksik_maliyet": eksik_maliyet}


# ------------------------------------------------------------------ alışta giderleşmiş malzeme
def _gider_hesabi_mi(kod: str | None) -> bool:
    k = (kod or "").strip()
    return k[:1] == "7" or k[:2] in ("63", "65", "68")


def _kart_alista_gider(kart: StokKarti) -> bool:
    return _gider_hesabi_mi(kart.muhasebe_alis_kodu) or _gider_hesabi_mi(kart.muhasebe_stok_kodu)


def _lot_alista_gider(session, lot: StokLotu) -> bool:
    from database.models.genel_muhasebe import MuhasebeFisi, MuhasebeFisiSatiri

    if not inspect(session.connection()).has_table(MuhasebeFisi.__tablename__):
        return False
    from database.alis_fatura_kimlik import alis_tekil
    from database.models.alis_faturasi import AlisFaturasiSatiri
    from database.muhasebe_entegrasyon import KAYNAK_ALIS_FATURA, MuhasebeEntegrasyonService

    fatura_id = None
    if lot.maliyet_fatura_satiri_id:
        fatura_id = session.scalar(select(AlisFaturasiSatiri.fatura_id).where(
            AlisFaturasiSatiri.id == int(lot.maliyet_fatura_satiri_id)))
    if fatura_id is None:
        no = session.scalar(select(StokHareketi.belge_no).where(
            StokHareketi.lot_id == lot.id, StokHareketi.hareket_turu == "FATURA GİRİŞ").limit(1))
        f = alis_tekil(session, no) if no else None
        fatura_id = f.id if f is not None else None
    if fatura_id is None:
        return False
    fis_id = MuhasebeEntegrasyonService.mevcut_fis_id(KAYNAK_ALIS_FATURA, int(fatura_id), session=session)
    if not fis_id:
        return False
    borclar = [k for k, b in session.execute(select(MuhasebeFisiSatiri.hesap_kodu, MuhasebeFisiSatiri.borc).where(
        MuhasebeFisiSatiri.fis_id == int(fis_id))) if _d(b) > 0]
    return any(_gider_hesabi_mi(k) for k in borclar) and not any((k or "").startswith("15") for k in borclar)


# ------------------------------------------------------------------ hesap ayarları
def _ayarlar(session) -> dict[str, str]:
    from database.donem_service import DonemService

    firma_id = DonemService._yerel_firma_id(session)
    return {a.anahtar: a.hesap_kodu for a in session.scalars(
        select(SarfTuketimHesapAyari).where(SarfTuketimHesapAyari.firma_id == firma_id))}


def hesap_ayarlari() -> dict[str, str]:
    yetki_zorunlu("muhasebelestirme_ayar", "muhasebe_fis_duzenleme", "muhasebe_goruntuleme")
    sema_hazirla()
    with get_session() as s:
        return _ayarlar(s)


def hesap_ayarlari_kaydet(degerler: dict[str, str]) -> None:
    from database.donem_service import DonemService
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M

    yazma_zorunlu("muhasebelestirme_ayar", "muhasebe_fis_duzenleme",
                  mesaj="Sarf tüketim hesap ayarlarını değiştirme yetkiniz yok.")
    gecerli = {AYAR_STOK, AYAR_GIDER, *(gider_anahtari(y) for y in KULLANIM_YERLERI)}
    sema_hazirla()
    with get_session() as s:
        firma_id = DonemService._yerel_firma_id(s)
        mevcut = {a.anahtar: a for a in s.scalars(
            select(SarfTuketimHesapAyari).where(SarfTuketimHesapAyari.firma_id == firma_id))}
        for anahtar, kod in degerler.items():
            if anahtar not in gecerli:
                raise ValueError(f"Geçersiz hesap ayarı: {anahtar}")
            kod = (kod or "").strip()
            kayit = mevcut.get(anahtar)
            if not kod:
                if kayit is not None:
                    s.delete(kayit)
                continue
            h = M._hesap_kodla(kod, "Sarf tüketim hesabı", session=s)
            if anahtar == AYAR_STOK and _gider_hesabi_mi(h["kod"]):
                raise ValueError("Malzeme stok hesabı bir gider hesabı olamaz.")
            if kayit is None:
                kayit = SarfTuketimHesapAyari(firma_id=firma_id, anahtar=anahtar, hesap_kodu=h["kod"])
                s.add(kayit)
            kayit.hesap_kodu = h["kod"]
            kayit.guncelleyen = _kullanici()
            kayit.guncelleme_tarihi = datetime.now()


def muhasebe_satirlari(session, fis: SarfTuketimFisi) -> list[dict]:
    """Gider hesabı borç / malzeme stok hesabı alacak."""
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M

    ayar = _ayarlar(session)
    gider_kodu = ayar.get(gider_anahtari(fis.kullanim_yeri)) or ayar.get(AYAR_GIDER)
    if not gider_kodu:
        raise ValueError(f"Sarf tüketim gider hesabı eşleştirilmemiş — {AYAR_YERI}")
    gider = M._hesap_kodla(gider_kodu, f"Sarf tüketim gider hesabı ({AYAR_YERI})", session=session)
    alacaklar: dict[int, list] = {}
    toplam = SIFIR
    for satir in fis.satirlar:
        tutar = _para(_d(satir.tutar) - _d(satir.gider_disi_tutar))
        if tutar <= 0:
            continue
        kart = session.get(StokKarti, satir.stok_id)
        kart_kodu = (getattr(kart, "muhasebe_stok_kodu", None) or "").strip()
        hesap = None
        if kart_kodu:
            try:
                hesap = M._hesap_kodla(kart_kodu, f"{satir.stok_kodu} kartının muhasebe stok kodu", session=session)
            except ValueError:
                if not ayar.get(AYAR_STOK):
                    raise
        if hesap is None:
            if not ayar.get(AYAR_STOK):
                raise ValueError(f"Sarf malzeme stok hesabı eşleştirilmemiş — {AYAR_YERI}")
            hesap = M._hesap_kodla(ayar[AYAR_STOK], f"Sarf malzeme stok hesabı ({AYAR_YERI})", session=session)
        alacaklar.setdefault(hesap["id"], [hesap, SIFIR])[1] += tutar
        toplam += tutar
    if toplam <= 0:
        return []
    acik = f"Sarf tüketim {fis.fis_no} — {fis.kullanim_yeri}"
    return [M._satir(gider, borc=toplam, aciklama=acik),
            *(M._satir(h, alacak=t, aciklama=acik) for h, t in alacaklar.values())]


def muhasebe_disi_nedeni(session, fis_id: int) -> str | None:
    if not tablo_var(session):
        return None
    fis = session.get(SarfTuketimFisi, int(fis_id))
    if fis is None or fis.durum != DURUM_ONAYLI:
        return None
    if _d(fis.toplam_maliyet) > 0 and _d(fis.gider_tutari) <= 0:
        return "Malzeme alışta doğrudan giderleştirilmiş; tüketimde ikinci gider kaydı yazılmadı."
    return None


def _muhasebe_durumlari(session, idler: list[int]) -> dict[int, str]:
    from database.models.genel_muhasebe import MuhasebeBelgeDurumu, MuhasebelestirmeAyari

    if not idler:
        return {}
    insp = inspect(session.connection())
    if not insp.has_table(MuhasebeBelgeDurumu.__tablename__) or not insp.has_table(MuhasebelestirmeAyari.__tablename__):
        return {i: "Genel muhasebe kapalı" for i in idler}
    from database.models.firma import Firma
    from database.muhasebelestirme_service import YONTEM_KAPALI, MuhasebelestirmeService

    firma_id = session.scalar(select(Firma.id).order_by(Firma.id).limit(1))
    if firma_id is None:
        return {i: "Genel muhasebe kapalı" for i in idler}
    genel = MuhasebelestirmeService._genel_ayar(session, firma_id)
    yontem = MuhasebelestirmeService._yontem_cozucu(session, firma_id)(EVRAK) if genel else YONTEM_KAPALI
    varsayilan = "Genel muhasebe kapalı" if yontem == YONTEM_KAPALI else "Kayıt yok"
    out = {i: varsayilan for i in idler}
    for n in range(0, len(idler), 500):
        for kid, durum in session.execute(select(MuhasebeBelgeDurumu.kaynak_id, MuhasebeBelgeDurumu.durum).where(
                MuhasebeBelgeDurumu.firma_id == firma_id, MuhasebeBelgeDurumu.evrak_turu == EVRAK,
                MuhasebeBelgeDurumu.kaynak_id.in_(idler[n:n + 500]))):
            out[int(kid)] = durum
    return out


# ------------------------------------------------------------------ numara
def _fis_no(session, tarih: date, *, kilitle: bool = True) -> str:
    from database.belge_no_sql import max_sayisal_kuyruk

    onek = f"STF-{tarih.year}-"
    if kilitle and session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext('cin_sarf_tuketim_fis_no'))"))
    sira = max_sayisal_kuyruk(session, tablo=SarfTuketimFisi.__tablename__, kolon="fis_no", onek=onek) + 1
    return f"{onek}{sira:06d}"


def numara_onizleme(tarih: date | None = None) -> str:
    _goruntuleme()
    sema_hazirla()
    with get_session() as s:
        return _fis_no(s, tarih or date.today(), kilitle=False)


def _kilitle(session, fis_id: int, surum: int | None = None) -> SarfTuketimFisi:
    """Fişi kilitler ve sürümü artırır; eşzamanlı ikinci işlem bekler veya sürüm hatası alır."""
    q = update(SarfTuketimFisi).where(SarfTuketimFisi.id == int(fis_id))
    if surum is not None:
        q = q.where(SarfTuketimFisi.row_version == int(surum))
    sonuc = session.execute(q.values(row_version=SarfTuketimFisi.row_version + 1)
                            .execution_options(synchronize_session=False))
    fis = session.scalar(select(SarfTuketimFisi).where(SarfTuketimFisi.id == int(fis_id))
                         .execution_options(populate_existing=True))
    if fis is None:
        raise ValueError("Sarf tüketim fişi bulunamadı.")
    if sonuc.rowcount != 1:
        raise SarfDurumHatasi(f"{fis.fis_no} başka bir işlemle değişti. Fişi yeniden açın.")
    return fis


# ------------------------------------------------------------------ kayıt
def _taslak_yaz(session, veriler: dict, satirlar: list[dict], fis_id: int | None, surum: int | None) -> SarfTuketimFisi:
    tarih = veriler.get("fis_tarihi") or date.today()
    if isinstance(tarih, datetime):
        tarih = tarih.date()
    _donem(session, tarih)
    depo = _depo(session, veriler.get("depo_id"))
    yer = (veriler.get("kullanim_yeri") or "").strip()
    if yer not in KULLANIM_YERLERI:
        raise ValueError("Kullanım yeri seçin.")
    if not satirlar:
        raise ValueError("En az bir malzeme satırı ekleyin.")
    hazir = []
    for i, v in enumerate(satirlar, 1):
        kart = _kart(session, v.get("stok_id"), i)
        birim = (v.get("birim") or kart.birim or "Adet").strip()
        carpan = _d(StokService.birim_carpani_kesin(kart, birim))
        miktar = _dort(decimal(v.get("miktar"), f"{i}. satır tüketim miktarı"))
        temel = _dort(miktar * carpan)
        if miktar <= 0 or temel <= 0:
            raise ValueError(f"{i}. satır: {kart.stok_adi} için tüketim miktarı sıfırdan büyük olmalı.")
        hazir.append((kart, birim, carpan, miktar, temel, (v.get("aciklama") or "").strip()[:300] or None))

    if fis_id:
        fis = _kilitle(session, fis_id, surum)
        if fis.durum != DURUM_TASLAK:
            raise SarfDurumHatasi(f"{fis.fis_no} {DURUM_ETIKET.get(fis.durum, fis.durum)} durumunda; değiştirilemez.")
        _sube(session, fis.sube_id)
        fis.satirlar.clear()
        session.flush()
        fis.guncelleme_tarihi = datetime.now()
    else:
        anahtar = (veriler.get("istek_anahtari") or "").strip() or None
        no = _fis_no(session, tarih)
        if anahtar:
            onceki = session.scalar(select(SarfTuketimFisi).where(SarfTuketimFisi.istek_anahtari == anahtar))
            if onceki is not None:
                return _taslak_yaz(session, veriler, satirlar, int(onceki.id), None)
        fis = SarfTuketimFisi(fis_no=no, sube_id=_sube(session), durum=DURUM_TASLAK, olusturan=_kullanici(),
                              istek_anahtari=anahtar, row_version=1)
        session.add(fis)
    fis.fis_tarihi = tarih
    fis.depo_id = depo.id
    fis.kullanim_yeri = yer
    fis.aciklama = (veriler.get("aciklama") or "").strip() or None
    tahmin = _tahmin(session, depo.id, [(k.id, t) for k, _b, _c, _m, t, _a in hazir])
    toplam, bilinmiyor = SIFIR, False
    for i, ((kart, birim, carpan, miktar, temel, acik), t) in enumerate(zip(hazir, tahmin), 1):
        tutar = t["tutar"]
        if tutar is None:
            bilinmiyor = True
        else:
            toplam += tutar
        fis.satirlar.append(SarfTuketimSatiri(
            sira_no=i, stok_id=kart.id, stok_kodu=kart.stok_kodu, stok_adi=kart.stok_adi, birim=birim,
            birim_carpani=carpan, miktar=miktar, temel_miktar=temel, tutar=tutar,
            birim_maliyet=_dort(tutar / miktar) if tutar is not None else None, aciklama=acik,
            gider_disi_tutar=SIFIR))
    fis.toplam_maliyet = None if bilinmiyor else _para(toplam)
    fis.gider_tutari = None
    fis.maliyet_tahmini = True
    session.flush()
    return fis


def taslak_kaydet(veriler: dict, satirlar: list[dict], fis_id: int | None = None, *,
                  surum: int | None = None) -> int:
    yazma_zorunlu("stok_duzenleme", "yeni_kayit", mesaj="Sarf tüketim fişi kaydetme yetkiniz yok.")
    sema_hazirla()
    with get_session() as s:
        return int(_taslak_yaz(s, veriler, satirlar, fis_id, surum).id)


def _onayla(session, fis: SarfTuketimFisi) -> None:
    from database import muhasebe_entegrasyon

    if fis.durum != DURUM_TASLAK:
        raise SarfDurumHatasi(f"{fis.fis_no} zaten {DURUM_ETIKET.get(fis.durum, fis.durum).lower()} durumunda.")
    _donem(session, fis.fis_tarihi)
    depo = _depo(session, fis.depo_id)
    fis.sube_id = _sube(session, fis.sube_id)
    satirlar = list(fis.satirlar)
    if not satirlar:
        raise ValueError("Fişte malzeme satırı yok.")
    if session.scalar(select(func.count(StokHareketi.id)).where(
            StokHareketi.belge_no == fis.fis_no, StokHareketi.hareket_turu == SARF_TUKETIM_CIKIS)):
        raise SarfDurumHatasi(f"{fis.fis_no} için stok çıkışı zaten var.")

    kartlar: dict[int, StokKarti] = {}
    talep: dict[int, Decimal] = defaultdict(Decimal)
    siralar: dict[int, list[int]] = defaultdict(list)
    for st in satirlar:
        kart = _kart(session, st.stok_id, st.sira_no)
        carpan = _d(StokService.birim_carpani_kesin(kart, st.birim))
        temel = _dort(_d(st.miktar) * carpan)
        if _d(st.miktar) <= 0 or temel <= 0:
            raise ValueError(f"{st.sira_no}. satır: tüketim miktarı sıfırdan büyük olmalı.")
        st.birim_carpani, st.temel_miktar = carpan, temel
        kartlar[kart.id] = kart
        talep[kart.id] += temel
        siralar[kart.id].append(st.sira_no)
    session.flush()
    for sid in sorted(talep):
        kart = kartlar[sid]
        mevcut = sum((_d(l.kalan_miktar) for l in _lotlar(session, sid, depo.id, kilitle=True)), SIFIR)
        if mevcut < talep[sid]:
            yer = ", ".join(str(n) for n in siralar[sid])
            raise ValueError(
                f"Yetersiz stok — satır {yer}: {kart.stok_kodu} {kart.stok_adi}\n"
                f"Depo: {depo.ad}\nMevcut: {_miktar_metni(mevcut)} {kart.birim}\n"
                f"Gereken: {_miktar_metni(talep[sid])} {kart.birim}")

    toplam = gider = SIFIR
    alista: dict[int, bool] = {}
    for st in satirlar:
        kart = kartlar[st.stok_id]
        StokService.fatura_cikisi(session, fis.fis_no, fis.fis_tarihi, kart.stok_kodu, depo.ad,
                                  st.temel_miktar, hareket_turu=SARF_TUKETIM_CIKIS, sube_id=fis.sube_id)
        hareketler = [h for h in session.new if isinstance(h, StokHareketi)
                      and h.hareket_turu == SARF_TUKETIM_CIKIS and h.belge_no == fis.fis_no]
        session.flush()
        if sum((_d(h.miktar) for h in hareketler), SIFIR) != _d(st.temel_miktar):
            raise ValueError(f"{st.sira_no}. satır: stok çıkışı satır miktarıyla uyuşmuyor.")
        kart_gider = _kart_alista_gider(kart)
        tutar = disi = SIFIR
        for h in sorted(hareketler, key=lambda x: x.id):
            lot = session.get(StokLotu, h.lot_id)
            maliyet = _lot_maliyeti(lot)
            if maliyet is None:
                raise ValueError(
                    f"{st.sira_no}. satır: {kart.stok_kodu} {kart.stok_adi} için lot {lot.lot_no} maliyeti "
                    "bilinmiyor. Maliyet kesinleşmeden tüketim onaylanamaz.")
            if lot.id not in alista:
                alista[lot.id] = kart_gider or _lot_alista_gider(session, lot)
            pay = _d(h.miktar) * maliyet
            tutar += pay
            if alista[lot.id]:
                disi += pay
            st.katmanlar.append(SarfTuketimKatmani(
                fis_id=fis.id, lot_id=lot.id, lot_no=lot.lot_no, stok_hareket_id=h.id,
                miktar=h.miktar, birim_maliyet=maliyet, alista_gider=alista[lot.id]))
        st.tutar = _para(tutar)
        st.gider_disi_tutar = min(st.tutar, _para(disi))
        st.birim_maliyet = _dort(tutar / _d(st.miktar))
        toplam += st.tutar
        gider += st.tutar - st.gider_disi_tutar
    fis.toplam_maliyet = _para(toplam)
    fis.gider_tutari = _para(gider)
    fis.maliyet_tahmini = False
    fis.durum = DURUM_ONAYLI
    fis.onaylayan = _kullanici()
    fis.onay_zamani = datetime.now()
    session.flush()
    muhasebe_entegrasyon.muhasebe_hook("sarf_tuketim_fisi", int(fis.id), session=session)


def onayla(fis_id: int | None = None, *, veriler: dict | None = None, satirlar: list[dict] | None = None,
           surum: int | None = None) -> int:
    """Taslağı onaylar. Form verisi verilirse kayıt ve onay aynı işlemde yapılır."""
    yazma_zorunlu("stok_duzenleme", "onay", mesaj="Sarf tüketim fişi onaylama yetkiniz yok.")
    sema_hazirla()
    with get_session() as s:
        if veriler is not None:
            fis = _taslak_yaz(s, veriler, satirlar or [], fis_id, surum)
        elif fis_id:
            fis = _kilitle(s, fis_id, surum)
        else:
            raise ValueError("Onaylanacak fiş yok.")
        _onayla(s, fis)
        kimlik = int(fis.id)
    StokService.liste_surumunu_artir()
    return kimlik


def iptal(fis_id: int, neden: str, *, surum: int | None = None) -> bool:
    """Fişi iptal eder. Zaten iptal edilmişse False döner ve hiçbir şey değiştirmez."""
    from database import muhasebe_entegrasyon

    yazma_zorunlu("stok_duzenleme", "iptal", mesaj="Sarf tüketim fişi iptal yetkiniz yok.")
    neden = (neden or "").strip()
    if not neden:
        raise ValueError("İptal nedeni yazın.")
    sema_hazirla()
    with get_session() as s:
        mevcut = s.get(SarfTuketimFisi, int(fis_id))
        if mevcut is None:
            raise ValueError("Sarf tüketim fişi bulunamadı.")
        if mevcut.durum == DURUM_IPTAL:
            return False
        fis = _kilitle(s, fis_id, surum)
        if fis.durum == DURUM_IPTAL:
            return False
        _sube(s, fis.sube_id)
        if fis.durum == DURUM_ONAYLI:
            _donem(s, fis.fis_tarihi)
            hareketler = list(s.scalars(select(StokHareketi).where(
                StokHareketi.belge_no == fis.fis_no, StokHareketi.hareket_turu == SARF_TUKETIM_CIKIS)
                .order_by(StokHareketi.stok_id, StokHareketi.id).with_for_update()))
            if not hareketler:
                raise ValueError(f"{fis.fis_no} stok çıkışları bulunamadı; iptal yapılmadı.")
            for h in hareketler:
                lot = s.scalar(select(StokLotu).where(StokLotu.id == h.lot_id).with_for_update()
                               .execution_options(populate_existing=True)) if h.lot_id else None
                if lot is None:
                    raise ValueError(f"{fis.fis_no}: özgün stok katmanı bulunamadı; iptal yapılmadı.")
                lot.kalan_miktar = _d(lot.kalan_miktar) + _d(h.miktar)
                s.flush()
                s.delete(h)
            s.flush()
            muhasebe_entegrasyon.muhasebe_hook("sarf_tuketim_iptal", int(fis.id),
                                               f"Sarf tüketim fişi iptal: {neden}", session=s)
        fis.durum = DURUM_IPTAL
        fis.iptal_eden = _kullanici()
        fis.iptal_zamani = datetime.now()
        fis.iptal_nedeni = neden[:300]
        s.flush()
    StokService.liste_surumunu_artir()
    return True


# ------------------------------------------------------------------ okuma
def listele(*, bas: date | None = None, bit: date | None = None, depo_id: int | None = None,
            durum: str | None = None, metin: str = "") -> list[dict[str, Any]]:
    from database.olay_zaman_service import olay_zamanlari

    _goruntuleme()
    sema_hazirla()
    izin = maliyet_izinli()
    with get_session() as s:
        q = select(SarfTuketimFisi).options(selectinload(SarfTuketimFisi.depo)).order_by(
            SarfTuketimFisi.fis_tarihi.desc(), SarfTuketimFisi.id.desc())
        if bas:
            q = q.where(SarfTuketimFisi.fis_tarihi >= bas)
        if bit:
            q = q.where(SarfTuketimFisi.fis_tarihi <= bit)
        if depo_id:
            q = q.where(SarfTuketimFisi.depo_id == int(depo_id))
        if durum:
            q = q.where(SarfTuketimFisi.durum == durum)
        fisler = list(s.scalars(q))
        kelimeler = turkce_normalize(metin or "").split()
        if kelimeler:
            fisler = [f for f in fisler if all(k in turkce_normalize(" ".join((
                f.fis_no, f.depo.ad if f.depo else "", f.kullanim_yeri, f.aciklama or ""))) for k in kelimeler)]
        muh = _muhasebe_durumlari(s, [f.id for f in fisler if f.durum == DURUM_ONAYLI])
        zaman = olay_zamanlari(s, SarfTuketimFisi.__tablename__, fisler)
        return [{
            "id": int(f.id), "fis_no": f.fis_no, "tarih": f.fis_tarihi,
            "islem_saati": (zaman.get(f.id) or {}).get("islem_saati"),
            "depo": f.depo.ad if f.depo else "", "kullanim_yeri": f.kullanim_yeri,
            "toplam_maliyet": _para(f.toplam_maliyet) if izin and f.toplam_maliyet is not None else None,
            "tahmini": bool(f.maliyet_tahmini), "durum": f.durum,
            "durum_etiket": DURUM_ETIKET.get(f.durum, f.durum),
            "muhasebe": muh.get(f.id, "—"), "aciklama": f.aciklama or "",
        } for f in fisler]


def getir(fis_id: int) -> dict[str, Any]:
    from database.models.firma import Firma
    from database.models.sube import Sube

    _goruntuleme()
    sema_hazirla()
    izin = maliyet_izinli()
    with get_session() as s:
        f = s.scalar(select(SarfTuketimFisi).where(SarfTuketimFisi.id == int(fis_id)).options(
            selectinload(SarfTuketimFisi.satirlar).selectinload(SarfTuketimSatiri.stok),
            selectinload(SarfTuketimFisi.depo)))
        if f is None:
            raise ValueError("Sarf tüketim fişi bulunamadı.")
        firma = s.scalar(select(Firma).order_by(Firma.id).limit(1))
        sube = s.get(Sube, f.sube_id) if f.sube_id else None
        mevcutlar: dict[int, Decimal] = {}
        satirlar = []
        for st in f.satirlar:
            if st.stok_id not in mevcutlar:
                mevcutlar[st.stok_id] = sum((_d(l.kalan_miktar) for l in _lotlar(s, st.stok_id, f.depo_id)), SIFIR)
            carpan = _d(st.birim_carpani) or Decimal("1")
            birimler = _birimler(st.stok) if st.stok is not None else [st.birim]
            if st.birim not in birimler:
                birimler.append(st.birim)
            satirlar.append({
                "id": int(st.id), "sira_no": st.sira_no, "stok_id": int(st.stok_id), "stok_kodu": st.stok_kodu,
                "stok_adi": st.stok_adi, "birim": st.birim, "birimler": birimler, "carpan": carpan,
                "miktar": _d(st.miktar), "temel_miktar": _d(st.temel_miktar),
                "mevcut": _dort(mevcutlar[st.stok_id] / carpan),
                "birim_maliyet": _d(st.birim_maliyet) if izin and st.birim_maliyet is not None else None,
                "tutar": _para(st.tutar) if izin and st.tutar is not None else None,
                "aciklama": st.aciklama or "",
            })
        muh = _muhasebe_durumlari(s, [f.id]).get(f.id, "—") if f.durum == DURUM_ONAYLI else "—"
        return {
            "id": int(f.id), "fis_no": f.fis_no, "fis_tarihi": f.fis_tarihi, "depo_id": int(f.depo_id),
            "depo": f.depo.ad if f.depo else "", "kullanim_yeri": f.kullanim_yeri, "aciklama": f.aciklama or "",
            "durum": f.durum, "durum_etiket": DURUM_ETIKET.get(f.durum, f.durum), "surum": int(f.row_version),
            "toplam_maliyet": _para(f.toplam_maliyet) if izin and f.toplam_maliyet is not None else None,
            "tahmini": bool(f.maliyet_tahmini), "muhasebe": muh,
            "firma": oturum.firma_unvan or (firma.unvan if firma else ""),
            "sube": sube.sube_adi if sube else "", "olusturan": f.olusturan or "",
            "onaylayan": f.onaylayan or "", "onay_zamani": f.onay_zamani,
            "iptal_eden": f.iptal_eden or "", "iptal_zamani": f.iptal_zamani, "iptal_nedeni": f.iptal_nedeni or "",
            "satirlar": satirlar,
        }


def sarf_stok_degeri(depo_id: int | None = None) -> dict[str, Any]:
    """Kullanılmamış sarf malzemesinin firma mülkiyetindeki FIFO değeri."""
    from database.konsinye_satis_service import firma_lotu_kosulu

    _goruntuleme()
    with get_session() as s:
        q = (select(StokLotu.stok_id, StokLotu.kalan_miktar, StokLotu.birim_maliyet, StokLotu.maliyet_bekleniyor)
             .join(StokKarti, StokKarti.id == StokLotu.stok_id)
             .where(malzeme_kosulu(s), StokKarti.is_deleted.is_(False), StokLotu.kalan_miktar > 0,
                    firma_lotu_kosulu()))
        if depo_id:
            q = q.where(StokLotu.depo_id == int(depo_id))
        deger, kartlar, eksik = SIFIR, set(), 0
        for sid, m, c, bekliyor in s.execute(q):
            kartlar.add(sid)
            if bekliyor or _d(c) <= 0:
                eksik += 1
                continue
            deger += _d(m) * _d(c)
        return {"deger": _para(deger) if maliyet_izinli() else None, "kart": len(kartlar), "eksik": eksik}


def gider_kayitlari(session, baslangic: date, bitis: date) -> list[SarfTuketimFisi]:
    if not tablo_var(session):
        return []
    return list(session.scalars(select(SarfTuketimFisi).where(
        SarfTuketimFisi.durum == DURUM_ONAYLI, SarfTuketimFisi.fis_tarihi >= baslangic,
        SarfTuketimFisi.fis_tarihi <= bitis, SarfTuketimFisi.gider_tutari > 0)))
