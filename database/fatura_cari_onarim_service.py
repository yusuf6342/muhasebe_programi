"""Eski caride kalan, ödemesi daha önce iptal edilmiş artık alış faturası hareketini onarır.

Yalnız kimlikleri doğrulanmış tek bir kayıt üzerinde çalışır. Finans hareketi yazmaz.
Çağıran işlem commit/rollback sorumluluğunu taşır.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from sqlalchemy import or_, select

from database import fatura_cari_tasima_service as fc


def _kontrol(kosul, mesaj):
    if not kosul:
        raise ValueError(f"Onarım yapılmadı: {mesaj}")


def onar(session, p: dict) -> dict:
    """p içindeki kalıcı kimliklerle doğrulanmış artık cari hareketini kaldırır."""
    import importlib
    import pkgutil
    import database.models as modeller

    for modul in pkgutil.iter_modules(modeller.__path__):
        importlib.import_module(f"database.models.{modul.name}")
    import database.models.finans  # noqa: F401
    import database.models.haftalik_odeme  # noqa: F401
    from database.cari_bakiye_service import net_bakiye
    from database.finans_service import FinansService
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.cari import Cari, CariIslem, CariKapatma, CariUsdKarsilik, SatisHareketi
    from database.models.deleted_record import DeletedRecordLog
    from database.models.finans import FinansEvrakKimligi, FinansHareketi, FinansHesabi
    from database.models.haftalik_odeme import CariHaftalikOdemeTaksit

    eski, yeni = int(p["eski_cari_id"]), int(p["yeni_cari_id"])
    no, odeme_no = p["fatura_no"], p["odeme_no"]
    tutar = fc._d(p["tutar"])
    anahtar = p["istek_anahtari"]

    f = fc._kilit(session, AlisFaturasi, int(p["fatura_id"]))
    _kontrol(f is not None, "fatura bulunamadı")
    session.refresh(f)
    _kontrol(f.fatura_no == no and int(f.cari_id or 0) == yeni, "faturanın güncel carisi veya numarası farklı")
    _kontrol((f.durum or "") not in fc.IPTAL, "fatura iptal edilmiş")
    _kontrol(eski != yeni, "eski ve yeni cari aynı")

    cariler = {
        int(c.id): c for c in session.scalars(
            select(Cari).where(Cari.id.in_([eski, yeni])).order_by(Cari.id).with_for_update()
        ).all()
    }
    _kontrol(eski in cariler and yeni in cariler, "cari kartı bulunamadı")
    _kontrol(cariler[eski].cari_kodu == p["eski_cari_kodu"], "eski cari kodu uyuşmuyor")
    _kontrol(cariler[yeni].cari_kodu == p["yeni_cari_kodu"], "yeni cari kodu uyuşmuyor")

    fc.schema_hazirla(session)
    onceki = session.scalar(select(fc.FaturaCariDegisikligi).where(
        fc.FaturaCariDegisikligi.islem == "ONARIM",
        fc.FaturaCariDegisikligi.istek_anahtari == anahtar,
    ))
    hareketler = fc._liste(session, SatisHareketi, SatisHareketi.belge_no == no, kilit=True)
    eski_sh = [h for h in hareketler if int(h.cari_id) == eski]
    yeni_sh = [h for h in hareketler if int(h.cari_id) == yeni]
    eski_ci = fc._liste(
        session, CariIslem, CariIslem.cari_id == eski,
        or_(CariIslem.belge_no.in_([no, f"FZO-{no}", odeme_no]),
            CariIslem.aciklama == f"Alış fatura {no}"),
        kilit=True,
    )
    _kontrol(not eski_ci, "eski caride faturaya bağlı ödeme veya cari işlem var")

    _kontrol(len(yeni_sh) == 1, "yeni caride tek fatura hareketi bulunamadı")
    yh = yeni_sh[0]
    _kontrol(
        int(yh.id) == int(p["yeni_hareket_id"])
        and fc._d(yh.satis_tutari) == -tutar
        and fc._d(yh.kalan_acik_tutar) == 0,
        "yeni carideki fatura hareketi beklenen kapalı kayıt değil",
    )

    odemeler = fc._liste(session, CariIslem, CariIslem.belge_no == odeme_no, kilit=True)
    _kontrol(len(odemeler) == 1, "ödeme kaydı tek değil")
    od = odemeler[0]
    _kontrol(
        int(od.id) == int(p["odeme_id"]) and int(od.cari_id) == yeni
        and fc._d(od.borc) == tutar and fc._d(od.alacak) == 0,
        "korunacak ödeme yeni caride doğrulanamadı",
    )
    kimlik = session.get(FinansEvrakKimligi, int(p["finans_kimlik_id"]))
    _kontrol(
        kimlik is not None and kimlik.evrak_turu == "cari_odeme"
        and kimlik.belge_no == odeme_no and kimlik.cari_islem_id == od.id,
        "ödeme ile finans evrak kimliği uyuşmuyor",
    )
    finans = fc._liste(
        session, FinansHareketi,
        or_(FinansHareketi.belge_no.in_([no, f"FZO-{no}", odeme_no]),
            FinansHareketi.id == int(p["iptal_finans_id"])),
        kilit=True,
    )
    _kontrol(
        len(finans) == 1 and int(finans[0].id) == int(p["finans_id"])
        and finans[0].belge_no == odeme_no and fc._d(finans[0].tutar) == tutar,
        "finans hareketleri beklenen tek ödeme çıkışı değil",
    )
    kapamalar = fc._liste(
        session, CariKapatma,
        or_(
            CariKapatma.hedef_hareket_id.in_([int(p["eski_hareket_id"]), int(yh.id)]),
            CariKapatma.kaynak_hareket_id == int(p["eski_hareket_id"]),
        ),
        kilit=True,
    )
    aktif = [k for k in kapamalar if not k.iptal]
    _kontrol(
        len(aktif) == 1 and int(aktif[0].id) == int(p["kapama_id"])
        and int(aktif[0].cari_id) == yeni and int(aktif[0].hedef_hareket_id) == int(yh.id)
        and aktif[0].kaynak_belge_no == odeme_no and fc._d(aktif[0].tutar) == tutar,
        "aktif kapama doğrulanamadı",
    )
    iptal = [k for k in kapamalar if int(k.id) == int(p["iptal_kapama_id"])]
    _kontrol(
        len(iptal) == 1 and iptal[0].iptal and int(iptal[0].cari_id) == eski
        and int(iptal[0].hedef_hareket_id) == int(p["eski_hareket_id"])
        and iptal[0].kaynak_belge_no == odeme_no,
        "eski ödemenin iptal edilmiş kapaması doğrulanamadı",
    )
    silme = session.get(DeletedRecordLog, int(p["iptal_log_id"]))
    _kontrol(silme is not None and silme.record_code == odeme_no, "eski ödeme iptal günlüğü bulunamadı")
    snap = json.loads(silme.snapshot_json or "{}")
    ent = snap.get("entity") or {}
    _kontrol(
        int(ent.get("cari_id") or 0) == eski and fc._d(ent.get("borc")) == tutar
        and any(int(r.get("id") or 0) == int(p["iptal_finans_id"])
                for r in snap.get("related") or [] if r.get("type") == "finans_hareketi"),
        "eski ödeme iptal günlüğünün bağlantısı uyuşmuyor",
    )

    if onceki is not None:
        _kontrol(not eski_sh, "önceki onarımdan sonra eski caride yeniden hareket oluşmuş")
        return {"durum": "zaten_uygulanmis", "denetim_id": int(onceki.id)}

    _kontrol(len(eski_sh) == 1, "eski caride tek artık hareket bulunamadı")
    eh = eski_sh[0]
    _kontrol(
        int(eh.id) == int(p["eski_hareket_id"])
        and fc._d(eh.satis_tutari) == -tutar and fc._d(eh.kalan_acik_tutar) == -tutar,
        "eski cari hareketi beklenen artık kayıt değil",
    )
    _kontrol(len(hareketler) == 2, "aynı numaralı başka cari hareketi var")
    for dt, (dm, da) in fc._turler().items():
        if dt != "alis_faturasi" and fc._var(session, dm):
            _kontrol(
                session.scalar(select(dm.id).where(getattr(dm, da) == no).limit(1)) is None,
                "aynı numarayı kullanan başka belge türü var",
            )
    if fc._var(session, CariHaftalikOdemeTaksit):
        taksit = session.scalar(select(CariHaftalikOdemeTaksit.id).where(or_(
            CariHaftalikOdemeTaksit.fatura_hareket_id == int(eh.id),
            CariHaftalikOdemeTaksit.belge_anahtar == f"SH:{int(eh.id)}",
        )).limit(1))
        _kontrol(taksit is None, "eski harekete bağlı haftalık ödeme planı var")

    usd = fc._liste(session, CariUsdKarsilik,
                    CariUsdKarsilik.kaynak == "SATIS_HAREKETI",
                    CariUsdKarsilik.kaynak_id == int(eh.id), kilit=True)
    _kontrol(all(int(u.cari_id) == eski and u.belge_no == no for u in usd),
             "döviz karşılığı eski hareketle uyuşmuyor")

    def ozet():
        session.flush()
        cari = {}
        for cid in (eski, yeni):
            b = net_bakiye(cid, session=session)
            cari[str(cid)] = {k: str(b[k]) for k in ("toplam_borc", "toplam_alacak", "bakiye")}
        hesaplar = list(session.scalars(select(FinansHesabi).order_by(FinansHesabi.id)).all())
        tum = list(session.scalars(select(FinansHareketi).order_by(FinansHareketi.id)).all())
        grup = defaultdict(list)
        for h in tum:
            grup[int(h.hesap_id)].append(h)
        fin = {}
        for a in hesaplar:
            hs = grup[int(a.id)]
            evo = FinansService.evo_yonlu_kart_hesap_mi(
                a, hareket_turlari=[(h.hareket_turu or "").strip().upper() for h in hs])
            bakiye = Decimal(str(a.acilis_bakiyesi or 0))
            for h in hs:
                bakiye += Decimal(str(h.tutar or 0)) * FinansService.defter_isareti(
                    h.hareket_turu, int(a.id), evo_yonlu=evo)
            fin[str(a.id)] = {
                "ad": a.hesap_adi, "tur": a.hesap_turu, "para_birimi": a.para_birimi,
                "bakiye": str(fc._d(bakiye)), "hareket_sayisi": len(hs),
            }
        return {"cari": cari, "finans": fin}

    def korunan():
        session.flush()
        veri = {
            "fatura": [fc._satir(f)],
            "finans": [fc._satir(x) for x in session.scalars(
                select(FinansHareketi).order_by(FinansHareketi.id))],
            "cari_hareket": [fc._satir(x) for x in session.scalars(
                select(SatisHareketi).where(
                    SatisHareketi.cari_id.in_([eski, yeni]),
                    SatisHareketi.id != int(p["eski_hareket_id"])).order_by(SatisHareketi.id))],
            "cari_islem": [fc._satir(x) for x in session.scalars(
                select(CariIslem).where(or_(
                    CariIslem.cari_id.in_([eski, yeni]),
                    CariIslem.id.in_(p.get("korunan_cari_islem_idleri") or [-1]),
                )).order_by(CariIslem.id))],
            "kapama": [fc._satir(x) for x in session.scalars(
                select(CariKapatma).where(CariKapatma.cari_id.in_([eski, yeni]))
                .order_by(CariKapatma.id))],
        }
        return hashlib.sha256(fc._json(veri).encode("utf-8")).hexdigest()

    once = ozet()
    korunan_once = korunan()
    silinen = {"cari_satis_hareketleri": fc._satir(eh),
               "cari_usd_karsiliklari": [fc._satir(u) for u in usd]}
    for u in usd:
        session.delete(u)
    session.delete(eh)
    session.flush()

    sonra = ozet()
    _kontrol(korunan() == korunan_once, "korunacak kayıtlar değişti")
    _kontrol(once["finans"] == sonra["finans"], "finans bakiyeleri değişti")
    _kontrol(once["cari"][str(yeni)] == sonra["cari"][str(yeni)], "yeni cari bakiyesi değişti")
    fark = fc._d(sonra["cari"][str(eski)]["bakiye"]) - fc._d(once["cari"][str(eski)]["bakiye"])
    _kontrol(fark == tutar, "eski cari bakiyesi beklenen tutarda değişmedi")
    _kontrol(session.get(SatisHareketi, int(p["eski_hareket_id"])) is None, "artık hareket kaldırılamadı")

    detay = {
        "aciklama": "Cari değişikliğinden sonra eski caride kalan mükerrer fatura hareketi kaldırıldı. "
                    "Eski ödeme daha önce iptal edilmişti; yeni carideki tek ödeme ve kasa çıkışı korundu.",
        "silinen": silinen,
        "korunan": {
            "alis_faturasi": int(f.id), "cari_satis_hareketi": int(yh.id),
            "cari_islem": int(od.id), "finans_hareketi": int(p["finans_id"]),
            "cari_kapatma": int(p["kapama_id"]),
        },
        "once": once, "sonra": sonra,
    }
    log = fc.denetim_yaz(session, islem="ONARIM", tur="alis_faturasi", fatura_id=int(f.id),
                         belge_no=no, eski=eski, yeni=yeni, detay=detay, istek=anahtar)
    log.kullanici_adi = log.kullanici_adi or "kullanici_talimati_2026-12-26"
    session.info["_fatura_cari_yenile"] = True
    session.flush()
    return {"durum": "uygulandi", "denetim_id": int(log.id), "once": once, "sonra": sonra}
