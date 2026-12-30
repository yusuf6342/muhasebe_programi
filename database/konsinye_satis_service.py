"""Alınan konsinyenin satışta kesin alıma dönüşmesi ve konsinye–fatura bağları.

Tahsisler satış satırından ayrı tutulur. ``konsinye_teslim_satiri_id`` alanı yalnız
verilen konsinyenin faturalanmasında kullanılır ve burada yazılmaz.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import func, inspect, or_, select, text

from database.database import get_session
from database.models.cari import Cari
from database.models.konsinye import (
    KonsinyeBekleyenTahsisi,
    KonsinyeFaturaBagi,
    KonsinyeHareket,
    KonsinyeSatisTahsisi,
    KonsinyeTeslim,
    KonsinyeTeslimSatiri,
)
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu
from database.ortak_islem import kaynak_kilitle

log = logging.getLogger(__name__)

SIFIR = Decimal("0")
TOLERANS = Decimal("0.0001")
TASLAK = "TASLAK"
UYGULANDI = "UYGULANDI"
ONAYLI = "ONAYLI"
SEMA_SURUMU = 1


def _d(v) -> Decimal:
    return Decimal(str(v if v is not None else 0))


def _q(v) -> Decimal:
    return _d(v).quantize(Decimal("0.0001"))


# ------------------------------------------------------------------ şema
def _yedek_al(eng) -> Path | None:
    """Geçişten önce konsinye tablolarının doğrulanmış kopyası."""
    insp = inspect(eng)
    tablolar = [t for t in ("konsinye_teslimler", "konsinye_teslim_satirlari", "konsinye_hareketler")
                if insp.has_table(t)]
    if not tablolar:
        return None
    veri: dict[str, list[dict]] = {}
    with eng.connect() as c:
        for t in tablolar:
            veri[t] = [dict(r._mapping) for r in c.execute(text(f'SELECT * FROM "{t}"'))]
    if not any(veri.values()):
        return None
    if eng.dialect.name == "sqlite":
        yol = eng.url.database
        if not yol or yol == ":memory:":
            return None
        klasor = Path(yol).resolve().parent / "yedekler"
        ad = Path(yol).stem
    else:
        from database.database import DB_DIR

        klasor = Path(DB_DIR) / "yedekler"
        ad = eng.url.database or "firma"
    klasor.mkdir(parents=True, exist_ok=True)
    hedef = klasor / f"{ad}_konsinye_sema{SEMA_SURUMU}_{datetime.now():%Y%m%d_%H%M%S}.json"
    icerik = json.dumps(veri, ensure_ascii=False, default=str, indent=1)
    hedef.write_text(icerik, encoding="utf-8")
    geri = json.loads(hedef.read_text(encoding="utf-8"))
    if {k: len(v) for k, v in geri.items()} != {k: len(v) for k, v in veri.items()}:
        raise RuntimeError("Konsinye yedeği doğrulanamadı; şema geçişi yapılmadı.")
    return hedef


def sema_gecisi(eng) -> None:
    from database.modul_sema import eksik_kolonlari_ekle, surum_uygula

    def _gecis(e):
        _yedek_al(e)
        eksik_kolonlari_ekle(e, "konsinye_teslimler", {
            "para_birimi": "VARCHAR(3) NOT NULL DEFAULT 'TRY'",
            "kur": "NUMERIC(18,6) NOT NULL DEFAULT 1",
        })
        eksik_kolonlari_ekle(e, "konsinye_teslim_satirlari", {
            "kdv_orani": "NUMERIC(7,2)",
            "iskonto_orani": "NUMERIC(7,2) NOT NULL DEFAULT 0",
            "iskonto_orani_2": "NUMERIC(7,2) NOT NULL DEFAULT 0",
            "iskonto_orani_3": "NUMERIC(7,2) NOT NULL DEFAULT 0",
            "fiyat_kdv_dahil": "BOOLEAN NOT NULL DEFAULT FALSE",
        })
        KonsinyeSatisTahsisi.__table__.create(e, checkfirst=True)
        KonsinyeFaturaBagi.__table__.create(e, checkfirst=True)
        KonsinyeBekleyenTahsisi.__table__.create(e, checkfirst=True)

    surum_uygula(eng, "konsinye_satis", SEMA_SURUMU, _gecis)
    insp = inspect(eng)
    if not insp.has_table("konsinye_satis_tahsisleri") or not insp.has_table("konsinye_fatura_baglari"):
        _gecis(eng)


def sema_hazirla() -> None:
    from database.konsinye_service import KonsinyeService

    KonsinyeService.ensure_schema()


def _tablo_var(session) -> bool:
    onbellek = session.info.get("_konsinye_bag_tablosu")
    if onbellek is None:
        onbellek = inspect(session.connection()).has_table("konsinye_satis_tahsisleri")
        session.info["_konsinye_bag_tablosu"] = onbellek
    return bool(onbellek)


# ------------------------------------------------------------------ stok görünümü
def firma_lotu_kosulu():
    """Normal satışın kullanabileceği firma mülkiyetli lotlar."""
    return or_(StokLotu.sahip_turu.is_(None), func.upper(StokLotu.sahip_turu) != "TEDARIKCI")


def _depo_bul(session, depo_adi: str | None) -> Depo | None:
    ad = (depo_adi or "").strip()
    if not ad:
        return None
    depo = session.scalar(select(Depo).where(Depo.ad == ad))
    if depo is None:
        depo = session.scalar(select(Depo).where(func.upper(Depo.ad) == ad.upper()))
    return depo


def stok_dagilimi(stok_idler, depo_adi: str | None) -> dict[int, dict[str, Any]]:
    """Seçili depoda kendi stok, alınan konsinye ve toplam fiziksel (temel birim)."""
    from database.konsinye_service import KonsinyeService

    idler = sorted({int(i) for i in stok_idler if i})
    if not idler:
        return {}
    with get_session() as session:
        depo = _depo_bul(session, depo_adi)
        sonuc = {i: {"kendi": SIFIR, "konsinye": SIFIR, "toplam": SIFIR, "birim": ""} for i in idler}
        for sid, birim in session.execute(select(StokKarti.id, StokKarti.birim).where(StokKarti.id.in_(idler))):
            sonuc[int(sid)]["birim"] = birim or ""
        if depo is None or KonsinyeService.sanal_depo_mu(depo.ad):
            return sonuc
        rows = session.execute(
            select(StokLotu.stok_id, StokLotu.sahip_turu, func.coalesce(func.sum(StokLotu.kalan_miktar), 0))
            .where(StokLotu.stok_id.in_(idler), StokLotu.depo_id == depo.id, StokLotu.kalan_miktar > 0)
            .group_by(StokLotu.stok_id, StokLotu.sahip_turu)
        ).all()
        for sid, sahip, miktar in rows:
            r = sonuc[int(sid)]
            anahtar = "konsinye" if (sahip or "").upper() == "TEDARIKCI" else "kendi"
            r[anahtar] += _d(miktar)
            r["toplam"] += _d(miktar)
        return sonuc


def dagilim_metni(r: dict[str, Any] | None) -> str:
    if not r:
        return ""
    b = r.get("birim") or ""

    def m(v):
        return f"{_d(v).normalize():f}".replace(".", ",")

    return (f"Kendi Stokumuz: {m(r['kendi'])} {b}   |   Alınan Konsinye: {m(r['konsinye'])} {b}"
            f"   |   Toplam Fiziksel: {m(r['toplam'])} {b}")


def kaynaklar(stok_id: int, depo_adi: str | None) -> list[dict[str, Any]]:
    """Seçili depodaki satılabilir alınan konsinye kaynakları."""
    from database.konsinye_service import DURUM_ONAYLI, YON_ALINAN, KonsinyeService

    sema_hazirla()
    with get_session() as session:
        depo = _depo_bul(session, depo_adi)
        if depo is None or KonsinyeService.sanal_depo_mu(depo.ad):
            return []
        rows = session.execute(
            select(KonsinyeTeslimSatiri, KonsinyeTeslim, StokLotu, Cari)
            .join(KonsinyeTeslim, KonsinyeTeslim.id == KonsinyeTeslimSatiri.teslim_id)
            .join(StokLotu, StokLotu.id == KonsinyeTeslimSatiri.lot_id)
            .join(Cari, Cari.id == KonsinyeTeslim.cari_id)
            .where(
                KonsinyeTeslimSatiri.stok_id == int(stok_id),
                KonsinyeTeslim.yon == YON_ALINAN,
                KonsinyeTeslim.durum == DURUM_ONAYLI,
                KonsinyeTeslim.depo_id == depo.id,
                KonsinyeTeslimSatiri.kalan_miktar > 0,
                StokLotu.kalan_miktar > 0,
                StokLotu.depo_id == depo.id,
                func.upper(StokLotu.sahip_turu) == "TEDARIKCI",
            )
            .order_by(KonsinyeTeslim.belge_tarihi, KonsinyeTeslim.id, KonsinyeTeslimSatiri.id)
        ).all()
        stok = session.get(StokKarti, int(stok_id))
        sonuc = []
        for s, t, lot, cari in rows:
            if int(lot.sahip_cari_id or 0) != int(t.cari_id):
                continue
            sonuc.append({
                "teslim_satiri_id": int(s.id),
                "kaynak_lot_id": int(lot.id),
                "lot_no": lot.lot_no,
                "belge_no": t.belge_no,
                "belge_tarihi": t.belge_tarihi,
                "sahip_cari_id": int(cari.id),
                "tedarikci": cari.unvan,
                "kullanilabilir": min(_d(s.kalan_miktar), _d(lot.kalan_miktar)),
                "birim": stok.birim if stok else s.birim,
                "birim_maliyet": KonsinyeService.temel_anlasma_maliyeti(session, s, t),
            })
        return sonuc


def kaynak_etiketi(tahsisler, temel_miktar=None) -> str:
    tahsisler = [t for t in (tahsisler or []) if _d(t.get("miktar")) > 0]
    if not tahsisler:
        return "Kendi Malımız"
    toplam = sum((_d(t["miktar"]) for t in tahsisler), SIFIR)
    tedarikciler = {t.get("sahip_cari_id") or t.get("tedarikci") for t in tahsisler}
    if len(tedarikciler) > 1:
        return "Karma"
    if temel_miktar is not None and toplam + TOLERANS < _d(temel_miktar):
        return "Karma"
    return f"Konsinye — {tahsisler[0].get('tedarikci') or 'Tedarikçi'}"


# ------------------------------------------------------------------ satış tahsisi
def _satir_temel(session, satir) -> Decimal:
    from database.stok_service import StokService

    stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == (satir.urun_kodu or "").strip()))
    if stok is not None:
        carpan = _d(StokService.birim_carpani_kesin(stok, satir.birim or stok.birim or "Adet"))
    else:
        carpan = _d(getattr(satir, "birim_carpani", None) or 1)
    return _q(_d(satir.miktar) * (carpan or Decimal("1")))


def satis_tahsislerini_yaz(session, fatura, satir_ciftleri, satir_bazli=False) -> None:
    """Taslak satış satırlarının kaynak seçimini kaydeder; stok hareketi üretmez."""
    from database.konsinye_service import DURUM_ONAYLI, YON_ALINAN

    istenen = [(s, v.get("konsinye_tahsisleri")) for s, v in satir_ciftleri if v.get("konsinye_tahsisleri")]
    if not _tablo_var(session):
        if istenen:
            raise ValueError("Konsinye şeması hazır değil. Programı yeniden açın.")
        return
    for eski in session.scalars(
        select(KonsinyeSatisTahsisi).where(KonsinyeSatisTahsisi.satis_fatura_id == int(fatura.id))
    ).all():
        if satir_bazli and int(eski.satis_satir_id) not in {int(s.id) for s, _ in satir_ciftleri}:
            continue
        if eski.durum == UYGULANDI:
            raise ValueError("Uygulanmış konsinye tahsisi değiştirilemez. Önce onayı kaldırın.")
        session.delete(eski)
    session.flush()
    if not istenen:
        return
    depo = _depo_bul(session, fatura.depo or "ANA DEPO")
    if depo is None:
        raise ValueError(f"Depo bulunamadı: {fatura.depo}")
    talep: dict[int, Decimal] = {}
    for satir, tahsisler in istenen:
        if getattr(satir, "konsinye_teslim_satiri_id", None) or getattr(satir, "irsaliye_satiri_id", None):
            raise ValueError(f"{satir.urun_kodu}: bağlı belge satırına alınan konsinye kaynağı seçilemez.")
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == satir.urun_kodu))
        if stok is None:
            raise ValueError(f"{satir.urun_kodu}: stok kartı bulunamadı.")
        toplam = SIFIR
        for t in tahsisler:
            miktar = _q(t.get("miktar"))
            if miktar <= 0:
                continue
            kaynak = session.get(KonsinyeTeslimSatiri, int(t["teslim_satiri_id"]))
            teslim = session.get(KonsinyeTeslim, kaynak.teslim_id) if kaynak else None
            if kaynak is None or teslim is None or teslim.yon != YON_ALINAN or teslim.durum != DURUM_ONAYLI:
                raise ValueError(f"{satir.urun_kodu}: seçilen konsinye kaynağı artık kullanılamıyor.")
            if int(kaynak.stok_id) != int(stok.id):
                raise ValueError(f"{satir.urun_kodu}: seçilen konsinye kaynağı başka bir ürüne ait.")
            if int(teslim.depo_id) != int(depo.id):
                raise ValueError(f"{satir.urun_kodu}: seçilen konsinye kaynağı {depo.ad} deposunda değil.")
            lot_id = int(t.get("kaynak_lot_id") or kaynak.lot_id or 0)
            lot = session.get(StokLotu, lot_id) if lot_id else None
            if (lot is None or lot_id != int(kaynak.lot_id or 0)
                    or (lot.sahip_turu or "").upper() != "TEDARIKCI"
                    or int(lot.sahip_cari_id or 0) != int(teslim.cari_id)):
                raise ValueError(f"{satir.urun_kodu}: konsinye lotu kaynakla eşleşmiyor.")
            talep[kaynak.id] = talep.get(kaynak.id, SIFIR) + miktar
            if talep[kaynak.id] > _d(kaynak.kalan_miktar):
                raise ValueError(
                    f"{satir.urun_kodu}: {teslim.belge_no} konsinye kalanı {_d(kaynak.kalan_miktar)}, "
                    f"seçilen {talep[kaynak.id]}."
                )
            toplam += miktar
            session.add(KonsinyeSatisTahsisi(
                satis_fatura_id=int(fatura.id), satis_satir_id=int(satir.id),
                teslim_satiri_id=int(kaynak.id), kaynak_lot_id=lot_id, stok_id=int(stok.id),
                depo_id=int(depo.id), sahip_cari_id=int(teslim.cari_id), miktar=miktar, durum=TASLAK,
            ))
        temel = _satir_temel(session, satir)
        if toplam > temel + TOLERANS:
            raise ValueError(f"{satir.urun_kodu}: konsinye tahsisi ({toplam}) satır miktarını ({temel}) aşıyor.")
    session.flush()


def satis_tahsisleri(session, fatura_id: int) -> dict[int, list[KonsinyeSatisTahsisi]]:
    if not _tablo_var(session):
        return {}
    sonuc: dict[int, list[KonsinyeSatisTahsisi]] = {}
    for t in session.scalars(
        select(KonsinyeSatisTahsisi).where(KonsinyeSatisTahsisi.satis_fatura_id == int(fatura_id))
        .order_by(KonsinyeSatisTahsisi.id)
    ).all():
        sonuc.setdefault(int(t.satis_satir_id), []).append(t)
    return sonuc


def satis_tahsisleri_oku(fatura_id: int, lot_ozeti: dict | None = None) -> dict[int, list[dict[str, Any]]]:
    with get_session() as session:
        if lot_ozeti is not None:
            from database.satis_lot_service import ozet

            lot_ozeti.update(ozet(session, fatura_id))
        harita = satis_tahsisleri(session, fatura_id)
        sonuc = {}
        for sid, liste in harita.items():
            for t in liste:
                cari = session.get(Cari, t.sahip_cari_id)
                sonuc.setdefault(sid, []).append({
                    "teslim_satiri_id": t.teslim_satiri_id,
                    "kaynak_lot_id": t.kaynak_lot_id,
                    "sahip_cari_id": t.sahip_cari_id,
                    "tedarikci": cari.unvan if cari else "",
                    "miktar": _d(t.miktar),
                })
        return sonuc


def kaynaklari_kilitle(session, harita) -> None:
    idler = sorted({int(t.teslim_satiri_id) for liste in harita.values() for t in liste})
    for i in idler:
        kaynak_kilitle(session, KonsinyeTeslimSatiri, i)


def satis_satirini_cikar(session, fatura, satir, tahsisler, stok_miktar=None, eksi_izin=False,
                         kesin_lotlar=None) -> dict[str, Any]:
    """Onayda: seçilen konsinye payını kesin alır ve satırın tek satış çıkışını yapar."""
    from database.konsinye_service import KonsinyeService
    from database.stok_service import StokService

    depo = _depo_bul(session, fatura.depo or "ANA DEPO")
    if depo is None:
        raise ValueError(f"Depo bulunamadı: {fatura.depo}")
    stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == satir.urun_kodu))
    temel = _d(stok_miktar) if stok_miktar is not None else _satir_temel(session, satir)
    konsinye_top = sum((_d(t.miktar) for t in tahsisler), SIFIR)
    if konsinye_top > temel + TOLERANS:
        raise ValueError(f"{satir.urun_kodu}: konsinye tahsisi satır miktarını aşıyor.")
    cikislar: list[str] = []
    maliyet_top = SIFIR
    bilinen = SIFIR
    eksi = SIFIR
    belirsiz = False
    for t in sorted(tahsisler, key=lambda x: (int(x.teslim_satiri_id), int(x.id))):
        anahtar = f"SKA:{satir.id}:{t.id}:KESIN_AL"
        if t.durum == UYGULANDI or t.islem_anahtari == anahtar:
            raise ValueError(f"{satir.urun_kodu}: konsinye tahsisi zaten uygulanmış.")
        if stok is None or int(t.stok_id) != int(stok.id) or int(t.depo_id) != int(depo.id):
            raise ValueError(f"{satir.urun_kodu}: konsinye kaynağı ürün veya depoyla eşleşmiyor.")
        kaynak = kaynak_kilitle(session, KonsinyeTeslimSatiri, int(t.teslim_satiri_id))
        teslim = session.get(KonsinyeTeslim, kaynak.teslim_id) if kaynak else None
        if teslim is None or int(teslim.cari_id) != int(t.sahip_cari_id):
            raise ValueError(f"{satir.urun_kodu}: konsinye tedarikçisi eşleşmiyor.")
        miktar = _d(t.miktar)
        sonuc = KonsinyeService._kesin_al(
            session,
            teslim_satiri_id=int(t.teslim_satiri_id),
            miktar=miktar,
            kaynak_lot_id=int(t.kaynak_lot_id),
            firma_lot_no=f"KS{t.id}",
            belge_no=f"{fatura.fatura_no}-KS{t.id}"[:50],
            tarih=fatura.fatura_tarihi,
            islem_anahtari=anahtar,
            belge_id=int(fatura.id),
            fatura_satir_id=int(satir.id),
            aciklama=f"Satış {fatura.fatura_no} ile kesin alım",
        )
        lot = sonuc["firma_lot"]
        if _d(lot.kalan_miktar) != miktar:
            raise ValueError(f"{satir.urun_kodu}: kesin alım lotu başka bir kayıtla çakışıyor.")
        maliyet = _d(sonuc["maliyet"])
        lot.gecici_birim_maliyet = maliyet
        lot.kalan_miktar = _d(lot.kalan_miktar) - miktar
        session.add(StokHareketi(
            tarih=fatura.fatura_tarihi, hareket_turu="FATURA ÇIKIŞ", belge_no=fatura.fatura_no,
            stok_id=stok.id, depo_id=depo.id, lot_id=lot.id, miktar=miktar, birim_maliyet=maliyet,
        ))
        t.durum = UYGULANDI
        t.islem_anahtari = anahtar
        t.firma_lot_id = int(lot.id)
        t.kesin_al_hareket_id = int(sonuc["hareket"].id)
        t.birim_maliyet = maliyet
        cikislar.append(f"{lot.lot_no}:{miktar.normalize():f}")
        maliyet_top += miktar * maliyet
        bilinen += miktar
    session.flush()
    kalan = temel - konsinye_top
    parcalar = []
    if kesin_lotlar or kalan > TOLERANS:
        ek = {"kesin_lotlar": kesin_lotlar} if kesin_lotlar else {}
        kendi = StokService.fatura_cikisi(
            session, fatura.fatura_no, fatura.fatura_tarihi, satir.urun_kodu, fatura.depo,
            kalan, satir.lot_no or "", eksi_izin=eksi_izin, **ek,
        )
        parcalar = kendi.get("parcalar") or []
        if kendi.get("lot_cikisi"):
            cikislar.append(str(kendi["lot_cikisi"]))
        maliyet_top += _d(kendi.get("bilinen_maliyet_toplam"))
        bilinen += _d(kendi.get("bilinen_miktar"))
        eksi += _d(kendi.get("eksi_miktar"))
        belirsiz = bool(kendi.get("maliyet_belirsiz"))
    lot_cikisi = ", ".join(cikislar)
    if len(lot_cikisi) > 100:
        raise ValueError(f"{satir.urun_kodu}: çok fazla kaynak seçildi. Satırı bölerek kaydedin.")
    return {
        "lot_cikisi": lot_cikisi,
        "parcalar": parcalar,
        "fifo_birim_maliyeti": (maliyet_top / temel) if temel > 0 else SIFIR,
        "bilinen_miktar": bilinen,
        "bilinen_maliyet_toplam": maliyet_top,
        "eksi_miktar": eksi,
        "maliyet_belirsiz": belirsiz,
    }


def satis_tahsislerini_geri_al(session, fatura_id: int, satir_id=None) -> None:
    """Satış çıkışı geri alındıktan sonra kesin alımı tersine çevirir."""
    from database.konsinye_service import KonsinyeService

    harita = satis_tahsisleri(session, fatura_id)
    if satir_id is not None:
        harita = {k: v for k, v in harita.items() if int(k) == int(satir_id)}
    uygulanan = [t for liste in harita.values() for t in liste if t.durum == UYGULANDI]
    if not uygulanan:
        return
    kaynaklari_kilitle(session, harita)
    session.flush()
    for t in uygulanan:
        bag = session.scalar(select(KonsinyeFaturaBagi).where(KonsinyeFaturaBagi.tahsis_id == t.id).limit(1))
        if bag is not None:
            from database.models.alis_faturasi import AlisFaturasi

            af = session.get(AlisFaturasi, bag.fatura_id)
            no = af.fatura_no if af else str(bag.fatura_id)
            raise ValueError(
                f"Bu satıştaki konsinye mal {no} numaralı alış faturasına bağlı. "
                "Önce alış faturasını iptal edin veya bağı kaldırın."
            )
        lot = kaynak_kilitle(session, StokLotu, int(t.firma_lot_id))
        hareket = session.get(KonsinyeHareket, int(t.kesin_al_hareket_id))
        if lot is None or hareket is None:
            raise ValueError("Konsinye kesin alım kaydı bulunamadı; geri alma durduruldu.")
        bno = f"{hareket.belge_no}"
        miktar = _d(t.miktar)
        lot_hareketleri = session.scalars(select(StokHareketi).where(StokHareketi.lot_id == lot.id)).all()
        if len(lot_hareketleri) != 1 or _d(lot.kalan_miktar) != miktar:
            raise ValueError(
                "Konsinyeden alınan mal başka bir stok hareketinde kullanılmış; satış geri alınamaz."
            )
        giris = lot_hareketleri[0]
        cikis = session.scalar(select(StokHareketi).where(
            StokHareketi.lot_id == t.kaynak_lot_id,
            StokHareketi.belge_no == giris.belge_no,
            StokHareketi.hareket_turu == "TRANSFER ÇIKIŞ",
        ))
        kaynak_lot = kaynak_kilitle(session, StokLotu, int(t.kaynak_lot_id))
        if cikis is None or kaynak_lot is None:
            raise ValueError(f"Konsinye aktarım hareketi bulunamadı ({bno}); geri alma durduruldu.")
        kaynak_lot.kalan_miktar = _d(kaynak_lot.kalan_miktar) + _d(cikis.miktar)
        session.delete(cikis)
        session.delete(giris)
        session.flush()
        t.firma_lot_id = None
        session.flush()
        session.delete(lot)
        kaynak = session.get(KonsinyeTeslimSatiri, int(t.teslim_satiri_id))
        kaynak.kalan_miktar = _d(kaynak.kalan_miktar) + miktar
        kaynak.bildirilen_miktar = max(SIFIR, _d(kaynak.bildirilen_miktar) - miktar)
        hareket.iptal = True
        hareket.islem_anahtari = None
        t.durum = TASLAK
        t.islem_anahtari = None
        t.kesin_al_hareket_id = None
        t.birim_maliyet = SIFIR
        session.flush()
        KonsinyeService._teslim_durum_guncelle(session, session.get(KonsinyeTeslim, kaynak.teslim_id))


# ------------------------------------------------------------------ fatura bağları
def _baglar(session, tur: str, fatura_id: int) -> list[KonsinyeFaturaBagi]:
    if not _tablo_var(session):
        return []
    return list(session.scalars(select(KonsinyeFaturaBagi).where(
        KonsinyeFaturaBagi.fatura_turu == tur, KonsinyeFaturaBagi.fatura_id == int(fatura_id)
    ).order_by(KonsinyeFaturaBagi.id)).all())


def bagli_mi(session, tur: str, fatura_id: int) -> bool:
    return bool(_baglar(session, tur, fatura_id))


def _bagi_coz(session, bag: KonsinyeFaturaBagi) -> None:
    from database.konsinye_service import KonsinyeService

    kaynak = kaynak_kilitle(session, KonsinyeTeslimSatiri, int(bag.teslim_satiri_id))
    if kaynak is not None:
        alan = "faturalanan_miktar" if bag.durum == ONAYLI else "taslak_ayrilan_miktar"
        setattr(kaynak, alan, max(SIFIR, _d(getattr(kaynak, alan)) - _d(bag.miktar)))
    if bag.hareket_id:
        h = session.get(KonsinyeHareket, int(bag.hareket_id))
        if h is not None:
            h.iptal = True
            h.islem_anahtari = None
    if bag.fatura_turu == "ALIS" and bag.firma_lot_id:
        lot = session.get(StokLotu, int(bag.firma_lot_id))
        if lot is not None and lot.maliyet_fatura_satiri_id == bag.fatura_satir_id:
            from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

            if lot.gecici_birim_maliyet is not None and _d(lot.birim_maliyet) != _d(lot.gecici_birim_maliyet):
                AlisIrsaliyeStokService._lot_maliyet_yaz(session, lot, _d(lot.gecici_birim_maliyet), False, None)
            lot.maliyet_fatura_satiri_id = None
    session.delete(bag)
    session.flush()
    if kaynak is not None:
        KonsinyeService._teslim_durum_guncelle(session, session.get(KonsinyeTeslim, kaynak.teslim_id))


def fatura_baglarini_coz(session, tur: str, fatura_id: int) -> None:
    baglar = _baglar(session, tur, fatura_id)
    for i in sorted({int(b.teslim_satiri_id) for b in baglar}):
        kaynak_kilitle(session, KonsinyeTeslimSatiri, i)
    for b in baglar:
        _bagi_coz(session, b)


def _kesin_alim_paylari(session, kaynak: KonsinyeTeslimSatiri) -> list[tuple[int | None, int | None, Decimal]]:
    """Kaynağın henüz faturaya bağlanmamış kesin alım payları: (tahsis_id, firma_lot_id, miktar)."""
    kullanilan: dict[tuple, Decimal] = {}
    for b in session.scalars(select(KonsinyeFaturaBagi).where(
        KonsinyeFaturaBagi.teslim_satiri_id == kaynak.id, KonsinyeFaturaBagi.fatura_turu == "ALIS"
    )).all():
        k = (b.tahsis_id, b.firma_lot_id)
        kullanilan[k] = kullanilan.get(k, SIFIR) + _d(b.miktar)
    tahsisler = session.scalars(select(KonsinyeSatisTahsisi).where(
        KonsinyeSatisTahsisi.teslim_satiri_id == kaynak.id, KonsinyeSatisTahsisi.durum == UYGULANDI
    ).order_by(KonsinyeSatisTahsisi.id)).all()
    paylar = []
    satis_top = SIFIR
    for t in tahsisler:
        satis_top += _d(t.miktar)
        kalan = _d(t.miktar) - kullanilan.get((t.id, t.firma_lot_id), SIFIR)
        if kalan > 0:
            paylar.append((int(t.id), int(t.firma_lot_id), kalan))
    teslim = session.get(KonsinyeTeslim, kaynak.teslim_id)
    elle_lot = session.scalar(select(StokLotu).where(
        StokLotu.stok_id == kaynak.stok_id, StokLotu.depo_id == teslim.depo_id,
        StokLotu.lot_no == f"KA-{teslim.belge_no}-{kaynak.id}",
    ))
    elle_id = int(elle_lot.id) if elle_lot is not None else None
    eski_bag = max(SIFIR, _d(kaynak.faturalanan_miktar) + _d(kaynak.taslak_ayrilan_miktar)
                   - sum(kullanilan.values(), SIFIR))
    elle = _d(kaynak.bildirilen_miktar) - satis_top - kullanilan.get((None, elle_id), SIFIR) - eski_bag
    if elle > 0:
        paylar.insert(0, (None, elle_id, elle))
    return paylar


def _bag_ekle(session, tur: str, fatura, satir, kaynak, teslim, miktar: Decimal, maliyet: Decimal) -> None:
    from database.konsinye_service import H_FATURA_TASLAK, KonsinyeService, _kullanici

    ozet = KonsinyeService._satir_ozet(kaynak, yon=teslim.yon)
    if miktar > ozet["fatura_bekleyen"]:
        raise ValueError(
            f"{kaynak.stok_kodu}: konsinye faturalanabilir miktar {ozet['fatura_bekleyen']}, istenen {miktar}."
        )
    if tur == "ALIS":
        paylar = _kesin_alim_paylari(session, kaynak)
    else:
        paylar = [(None, None, miktar)]
    kalan = miktar
    for sira, (tid, lid, pay) in enumerate(paylar):
        if kalan <= 0:
            break
        al = min(kalan, pay)
        kalan -= al
        anahtar = f"FB:{tur}:{satir.id}:{kaynak.id}:{sira}"
        h = KonsinyeHareket(
            teslim_satiri_id=kaynak.id, hareket_turu=H_FATURA_TASLAK, miktar=al,
            gercek_tarih=fatura.fatura_tarihi, belge_no=str(fatura.fatura_no)[:40],
            belge_id=int(fatura.id), fatura_turu=tur, fatura_satir_id=int(satir.id),
            aciklama="Fatura bağı", olusturan=_kullanici(), islem_anahtari=anahtar,
        )
        session.add(h)
        session.flush()
        session.add(KonsinyeFaturaBagi(
            teslim_satiri_id=int(kaynak.id), fatura_turu=tur, fatura_id=int(fatura.id),
            fatura_satir_id=int(satir.id), tahsis_id=tid, firma_lot_id=lid, miktar=al,
            birim_maliyet=maliyet, durum=TASLAK, islem_anahtari=anahtar, hareket_id=int(h.id),
        ))
    if kalan > TOLERANS:
        raise ValueError(f"{kaynak.stok_kodu}: kesin alım payları fatura miktarını karşılamıyor.")
    kaynak.taslak_ayrilan_miktar = _d(kaynak.taslak_ayrilan_miktar) + miktar
    session.flush()


def _kaynak_dogrula(session, tur: str, fatura, satir, kaynak_id: int):
    from database.konsinye_service import DURUM_KAPALI, DURUM_ONAYLI, YON_ALINAN, YON_VERILEN

    kaynak = kaynak_kilitle(session, KonsinyeTeslimSatiri, int(kaynak_id))
    teslim = session.get(KonsinyeTeslim, kaynak.teslim_id) if kaynak else None
    beklenen = YON_ALINAN if tur == "ALIS" else YON_VERILEN
    if kaynak is None or teslim is None or teslim.yon != beklenen:
        raise ValueError(f"{satir.urun_kodu}: konsinye kaynağı bu fatura türüne uygun değil.")
    if teslim.durum not in (DURUM_ONAYLI, DURUM_KAPALI):
        raise ValueError(f"{teslim.belge_no}: konsinye belgesi onaylı değil.")
    if int(teslim.cari_id) != int(fatura.cari_id):
        raise ValueError(f"{satir.urun_kodu}: fatura carisi konsinye belgesinin carisiyle aynı olmalı.")
    stok = session.get(StokKarti, int(kaynak.stok_id))
    if stok is None or stok.stok_kodu != satir.urun_kodu:
        raise ValueError(f"{satir.urun_kodu}: ürün konsinye kaynağıyla eşleşmiyor.")
    pb_k = (teslim.para_birimi or "TRY").upper()
    pb_f = (getattr(fatura, "para_birimi", None) or "TRY").upper()
    pb_f = "TRY" if pb_f == "TL" else pb_f
    if tur == "ALIS" and pb_k != pb_f:
        raise ValueError(f"{satir.urun_kodu}: fatura para birimi ({pb_f}) konsinye ile ({pb_k}) aynı olmalı.")
    if tur == "ALIS":
        depo = _depo_bul(session, getattr(fatura, "depo", None))
        if depo is not None and int(depo.id) != int(teslim.depo_id):
            raise ValueError(f"{satir.urun_kodu}: fatura deposu konsinye deposuyla aynı olmalı.")
    return kaynak, teslim


def _fatura_temel(session, satir, kaynak) -> Decimal:
    from database.konsinye_service import KonsinyeService

    if (satir.birim or "").strip().casefold() == (kaynak.birim or "").strip().casefold():
        carpan = KonsinyeService.satir_carpani(session, kaynak)
        return _q(_d(satir.miktar) * carpan)
    return _satir_temel(session, satir)


def _alis_maliyeti(fatura, satir) -> Decimal:
    return _q(satir.fifo_birim_maliyeti)


def fatura_baglarini_yaz(session, tur: str, fatura) -> None:
    """Kayıtta konsinye satırlarını ayırır; eski bağlar yeniden kurulur."""
    satirlar = [s for s in fatura.satirlar if getattr(s, "konsinye_teslim_satiri_id", None)]
    if not _tablo_var(session):
        if satirlar:
            raise ValueError("Konsinye şeması hazır değil. Programı yeniden açın.")
        return
    fatura_baglarini_coz(session, tur, int(fatura.id))
    if not satirlar:
        return
    for i in sorted({int(s.konsinye_teslim_satiri_id) for s in satirlar}):
        kaynak_kilitle(session, KonsinyeTeslimSatiri, i)
    for s in satirlar:
        kaynak, teslim = _kaynak_dogrula(session, tur, fatura, s, s.konsinye_teslim_satiri_id)
        miktar = _fatura_temel(session, s, kaynak)
        from database.konsinye_service import KonsinyeService

        bekleyen = KonsinyeService._satir_ozet(kaynak, yon=teslim.yon)["fatura_bekleyen"]
        if miktar != bekleyen and abs(miktar - bekleyen) <= Decimal("0.001") and _d(kaynak.birim_carpani) != 1:
            miktar = bekleyen
        maliyet = _alis_maliyeti(fatura, s) if tur == "ALIS" else SIFIR
        _bag_ekle(session, tur, fatura, s, kaynak, teslim, miktar, maliyet)
    if tur == "ALIS":
        for b in _baglar(session, tur, int(fatura.id)):
            _maliyet_uygula(session, b)


def _maliyet_uygula(session, b) -> None:
    """Alış fiyatı anlaşmadan farklıysa mevcut FIFO maliyet düzeltmesini uygular."""
    if not b.firma_lot_id or _d(b.birim_maliyet) <= 0:
        return
    lot = session.get(StokLotu, int(b.firma_lot_id))
    if lot is None:
        return
    from database.alis_irsaliye_stok_service import AlisIrsaliyeStokService

    if lot.gecici_birim_maliyet is None:
        lot.gecici_birim_maliyet = lot.birim_maliyet
    if _d(lot.birim_maliyet) != _d(b.birim_maliyet):
        AlisIrsaliyeStokService._lot_maliyet_yaz(session, lot, _d(b.birim_maliyet), False, int(b.fatura_satir_id))


def fatura_baglarini_onayla(session, tur: str, fatura) -> None:
    from database.konsinye_service import H_FATURA_ONAY, KonsinyeService

    baglar = _baglar(session, tur, int(fatura.id))
    if not baglar:
        if any(getattr(s, "konsinye_teslim_satiri_id", None) for s in fatura.satirlar):
            fatura_baglarini_yaz(session, tur, fatura)
            baglar = _baglar(session, tur, int(fatura.id))
        else:
            return
    for i in sorted({int(b.teslim_satiri_id) for b in baglar}):
        kaynak_kilitle(session, KonsinyeTeslimSatiri, i)
    for b in baglar:
        if b.durum == ONAYLI:
            continue
        kaynak = session.get(KonsinyeTeslimSatiri, int(b.teslim_satiri_id))
        kaynak.taslak_ayrilan_miktar = max(SIFIR, _d(kaynak.taslak_ayrilan_miktar) - _d(b.miktar))
        kaynak.faturalanan_miktar = _d(kaynak.faturalanan_miktar) + _d(b.miktar)
        b.durum = ONAYLI
        h = session.get(KonsinyeHareket, int(b.hareket_id)) if b.hareket_id else None
        if h is not None:
            h.hareket_turu = H_FATURA_ONAY
        if tur == "ALIS":
            _maliyet_uygula(session, b)
        session.flush()
        KonsinyeService._teslim_durum_guncelle(session, session.get(KonsinyeTeslim, kaynak.teslim_id))


def fatura_baglarini_taslaga_al(session, tur: str, fatura_id: int) -> None:
    from database.konsinye_service import H_FATURA_TASLAK, KonsinyeService

    baglar = _baglar(session, tur, fatura_id)
    for i in sorted({int(b.teslim_satiri_id) for b in baglar}):
        kaynak_kilitle(session, KonsinyeTeslimSatiri, i)
    for b in baglar:
        if b.durum != ONAYLI:
            continue
        kaynak = session.get(KonsinyeTeslimSatiri, int(b.teslim_satiri_id))
        kaynak.faturalanan_miktar = max(SIFIR, _d(kaynak.faturalanan_miktar) - _d(b.miktar))
        kaynak.taslak_ayrilan_miktar = _d(kaynak.taslak_ayrilan_miktar) + _d(b.miktar)
        b.durum = TASLAK
        h = session.get(KonsinyeHareket, int(b.hareket_id)) if b.hareket_id else None
        if h is not None:
            h.hareket_turu = H_FATURA_TASLAK
        session.flush()
        KonsinyeService._teslim_durum_guncelle(session, session.get(KonsinyeTeslim, kaynak.teslim_id))


def eslestirilebilir_faturalar(teslim_satiri_id: int) -> list[dict[str, Any]]:
    from database.konsinye_service import YON_ALINAN
    from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri

    sema_hazirla()
    with get_session() as session:
        kaynak = session.get(KonsinyeTeslimSatiri, int(teslim_satiri_id))
        if kaynak is None:
            return []
        teslim = session.get(KonsinyeTeslim, kaynak.teslim_id)
        F, S = (AlisFaturasi, AlisFaturasiSatiri) if teslim.yon == YON_ALINAN else (SatisFaturasi, SatisFaturasiSatiri)
        rows = session.execute(
            select(F, S).join(S, S.fatura_id == F.id).where(
                F.cari_id == teslim.cari_id, S.urun_kodu == kaynak.stok_kodu,
                S.konsinye_teslim_satiri_id.is_(None),
                F.durum.notin_(("İPTAL", "IPTAL")),
            ).order_by(F.fatura_tarihi.desc(), F.id.desc()).limit(100)
        ).all()
        return [{
            "fatura_id": int(f.id), "fatura_satir_id": int(s.id), "fatura_no": f.fatura_no,
            "tarih": f.fatura_tarihi, "miktar": _d(s.miktar), "birim": s.birim,
            "onaylandi": bool(f.onaylandi),
        } for f, s in rows]


def mevcut_faturayla_eslestir(teslim_satiri_id: int, fatura_id: int, fatura_satir_id: int) -> None:
    """Mevcut fatura satırını konsinye kaynağına bağlar; çift stok hareketi bırakmaz."""
    from database.konsinye_service import YON_ALINAN
    from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri

    sema_hazirla()
    with get_session() as session:
        kaynak = session.get(KonsinyeTeslimSatiri, int(teslim_satiri_id))
        if kaynak is None:
            raise ValueError("Konsinye satırı bulunamadı.")
        teslim = session.get(KonsinyeTeslim, kaynak.teslim_id)
        tur = "ALIS" if teslim.yon == YON_ALINAN else "SATIS"
        F, S = (AlisFaturasi, AlisFaturasiSatiri) if tur == "ALIS" else (SatisFaturasi, SatisFaturasiSatiri)
        fatura = kaynak_kilitle(session, F, int(fatura_id))
        satir = session.get(S, int(fatura_satir_id))
        if fatura is None or satir is None or int(satir.fatura_id) != int(fatura.id):
            raise ValueError("Fatura satırı bulunamadı.")
        if (fatura.durum or "") in ("İPTAL", "IPTAL"):
            raise ValueError("İptal edilmiş fatura eşleştirilemez.")
        if satir.konsinye_teslim_satiri_id:
            raise ValueError("Bu fatura satırı zaten bir konsinye kaynağına bağlı.")
        if getattr(satir, "irsaliye_satiri_id", None):
            raise ValueError("İrsaliyeye bağlı fatura satırı konsinyeyle eşleştirilemez.")
        kaynak, teslim = _kaynak_dogrula(session, tur, fatura, satir, teslim_satiri_id)
        miktar = _fatura_temel(session, satir, kaynak)
        hareket_turu = "FATURA GİRİŞ" if tur == "ALIS" else "FATURA ÇIKIŞ"
        hareketler = session.scalars(select(StokHareketi).where(
            StokHareketi.belge_no == fatura.fatura_no, StokHareketi.stok_id == kaynak.stok_id,
            StokHareketi.hareket_turu == hareket_turu,
        )).all()
        if hareketler:
            ayni_urun = [s for s in fatura.satirlar if s.urun_kodu == satir.urun_kodu]
            if len(ayni_urun) > 1:
                raise ValueError("Faturada aynı üründen birden fazla satır var; stok hareketi ayrılamıyor.")
            if abs(sum((_d(h.miktar) for h in hareketler), SIFIR) - miktar) > TOLERANS:
                raise ValueError("Fatura satırının stok hareketi miktarla eşleşmiyor.")
            if tur == "SATIS" and satis_tahsisleri(session, fatura.id).get(int(satir.id)):
                raise ValueError("Alınan konsinye kaynağı seçilmiş satış satırı eşleştirilemez.")
            for h in hareketler:
                lot = kaynak_kilitle(session, StokLotu, int(h.lot_id)) if h.lot_id else None
                if lot is None:
                    raise ValueError("Stok lotu bulunamadı.")
                if tur == "ALIS":
                    diger = session.scalar(select(func.count(StokHareketi.id)).where(
                        StokHareketi.lot_id == lot.id, StokHareketi.id != h.id))
                    if diger or _d(lot.kalan_miktar) != _d(h.miktar):
                        raise ValueError(
                            "Bu alış faturasının stok girişi kullanılmış; konsinyeyle eşleştirilemez."
                        )
                    session.delete(h)
                    session.flush()
                    session.delete(lot)
                else:
                    lot.kalan_miktar = _d(lot.kalan_miktar) + _d(h.miktar)
                    session.delete(h)
            session.flush()
        satir.konsinye_teslim_satiri_id = int(kaynak.id)
        if tur == "SATIS":
            satir.fifo_birim_maliyeti = _d(kaynak.fifo_birim_maliyet)
            satir.lot_cikisi = kaynak.lot_no
        else:
            satir.lot_girisi = "Konsinye kesin alım"
        maliyet = _alis_maliyeti(fatura, satir) if tur == "ALIS" else SIFIR
        _bag_ekle(session, tur, fatura, satir, kaynak, teslim, miktar, maliyet)
        if tur == "ALIS":
            for b in _baglar(session, tur, int(fatura.id)):
                if int(b.fatura_satir_id) == int(satir.id):
                    _maliyet_uygula(session, b)
        if fatura.onaylandi:
            fatura_baglarini_onayla(session, tur, fatura)


def kayit_oncesi_sema(satir_verileri) -> None:
    if any(isinstance(v, dict) and (v.get("konsinye_tahsisleri") or v.get("konsinye_teslim_satiri_id"))
           for v in (satir_verileri or [])):
        sema_hazirla()


def cari_degisikligi_denetle(session, tur: str, fatura, veriler) -> None:
    yeni = veriler.get("cari_id")
    if fatura is None or not yeni or int(yeni) == int(fatura.cari_id or 0):
        return
    if bagli_mi(session, tur, int(fatura.id)):
        raise ValueError("Konsinye belgesine bağlı faturanın carisi değiştirilemez.")


def satis_tahsislerini_sil(session, fatura_id: int) -> None:
    for liste in satis_tahsisleri(session, fatura_id).values():
        for t in liste:
            if t.durum == UYGULANDI:
                raise ValueError("Uygulanmış konsinye tahsisi geri alınmadan fatura silinemez.")
            session.delete(t)


def bekleyen_tahsisi_yaz(session, bekleyen_satir_id: int, tahsisler) -> None:
    if not _tablo_var(session):
        return
    eski = session.scalar(select(KonsinyeBekleyenTahsisi).where(
        KonsinyeBekleyenTahsisi.bekleyen_satir_id == int(bekleyen_satir_id)))
    if eski is not None:
        session.delete(eski)
        session.flush()
    if tahsisler:
        session.add(KonsinyeBekleyenTahsisi(
            bekleyen_satir_id=int(bekleyen_satir_id),
            veri=json.dumps(list(tahsisler), ensure_ascii=False, default=str)))


def bekleyen_tahsisleri_oku(session, satir_idler) -> dict[int, list[dict]]:
    idler = [int(i) for i in satir_idler]
    if not idler or not _tablo_var(session):
        return {}
    sonuc = {}
    for b in session.scalars(select(KonsinyeBekleyenTahsisi).where(
            KonsinyeBekleyenTahsisi.bekleyen_satir_id.in_(idler))).all():
        liste = json.loads(b.veri)
        for t in liste:
            t["miktar"] = _d(t.get("miktar"))
        sonuc[int(b.bekleyen_satir_id)] = liste
    return sonuc


def degisim_imzasi():
    """Konsinye listesinin değişip değişmediğini anlamak için hafif imza."""
    with get_session() as session:
        s = KonsinyeTeslimSatiri
        satir = session.execute(select(
            func.count(s.id), func.coalesce(func.sum(s.kalan_miktar), 0),
            func.coalesce(func.sum(s.bildirilen_miktar), 0), func.coalesce(func.sum(s.faturalanan_miktar), 0),
            func.coalesce(func.sum(s.taslak_ayrilan_miktar), 0),
        )).one()
        durumlar = session.execute(select(KonsinyeTeslim.durum, func.count(KonsinyeTeslim.id),
                                          func.max(KonsinyeTeslim.id)).group_by(KonsinyeTeslim.durum)).all()
        return tuple(str(x) for x in satir) + tuple(sorted(tuple(str(v) for v in d) for d in durumlar))
