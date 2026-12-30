"""Satıştan iadede müşteriye para iadesi: öneri planı ve atomik kayıt.

Her ödeme satırı ayrı belgedir (``{iade no}-O1`` …): seçilen hesaptan bir çıkış hareketi, müşteriye bir
borç kaydı ve iade alacağının (avans) aynı tutarda kullanımı. Böylece para olarak iade edilen alacak
ayrıca borç mahsubunda kullanılamaz. Kalan tutar kayıt anında, iade ve kaynak satış satırları kilitlenip
aynı işlem içinde yeniden hesaplanır.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import selectinload

from database.access import yazma_zorunlu
from database.acik_kalem_service import TOLERANS, AcikKalemDegisti, AcikKalemService, _d, _kurus
from database.database import get_session
from database.models.cari import CariIslem, CariKapatma, SatisHareketi
from database.models.finans import FinansHareketi, FinansHesabi
from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeOdemesi
from database.satis_odeme_kaynak_service import (
    BILINMIYOR, DIGER, HAVALE, KART, NAKIT, PARA_YONTEMLERI, VIRMAN, YONTEM_ADI,
    hesap_yontemi, odeme_kaynaklari_oturum,
)

SIFIR = Decimal("0")
HAREKET_TURU = "SATIŞ İADE ÖDEMESİ"
# Şekil metni mevcut iade ödeme alanındaki seçeneklerle aynıdır
YONTEM_SEKLI = {NAKIT: "NAKİT / KASA", KART: "KREDİ KARTINA İADE (POS)", HAVALE: "GÖNDERİLEN HAVALE / EFT"}
BANKA_TEYIT = "BANKADA TEYİT BEKLİYOR"


def semayi_hazirla(hedef_engine=None) -> None:
    from database.database import engine as varsayilan

    motor = hedef_engine or varsayilan
    if motor is not None:
        SatisIadeOdemesi.__table__.create(bind=motor, checkfirst=True)


def odemeler_oturum(session, iade_id: int) -> list[SatisIadeOdemesi]:
    return list(session.scalars(select(SatisIadeOdemesi).where(
        SatisIadeOdemesi.iade_id == int(iade_id), SatisIadeOdemesi.iptal.is_(False)
    ).order_by(SatisIadeOdemesi.id)).all())


def _iade_getir(session, iade_id: int) -> SatisIadeFaturasi:
    iade = session.scalar(select(SatisIadeFaturasi).options(selectinload(SatisIadeFaturasi.satirlar))
                          .where(SatisIadeFaturasi.id == int(iade_id)))
    if iade is None:
        raise ValueError("İade faturası bulunamadı.")
    return iade


def _avans(session, iade) -> SatisHareketi | None:
    return session.scalar(select(SatisHareketi).where(
        SatisHareketi.cari_id == int(iade.cari_id), SatisHareketi.belge_no == iade.iade_no,
        SatisHareketi.satis_tutari == 0, SatisHareketi.kalan_acik_tutar < 0))


def _iade_toplami(iade) -> Decimal:
    from database.satis_iade_faturasi_service import SatisIadeFaturasiService as S

    return _kurus(S.toplam(iade.satirlar)["genel_toplam"] + S.ek_fon_bedeli_toplami(iade))


def _kaynak_gruplari(session, iade) -> dict[int | None, dict[str, Any]]:
    """Kaynak satış → iade satırları ve KDV dahil iade tutarı. Bağsız satırlar None altındadır."""
    from database.satis_iade_faturasi_service import SatisIadeFaturasiService as S

    kaynak_idler = {int(s.kaynak_fatura_satiri_id) for s in iade.satirlar if s.kaynak_fatura_satiri_id}
    satir_fatura = dict(session.execute(select(SatisFaturasiSatiri.id, SatisFaturasiSatiri.fatura_id).where(
        SatisFaturasiSatiri.id.in_(kaynak_idler))).all()) if kaynak_idler else {}
    gruplar: dict[int | None, dict[str, Any]] = {}
    for s in iade.satirlar:
        fid = satir_fatura.get(int(s.kaynak_fatura_satiri_id)) if s.kaynak_fatura_satiri_id else None
        g = gruplar.setdefault(int(fid) if fid else None, {"satirlar": [], "kaynak_satirlar": [], "tutar": SIFIR})
        tutar = _kurus(S.toplam([s])["genel_toplam"])
        g["satirlar"].append({"urun_kodu": s.urun_kodu, "urun_adi": s.urun_adi, "miktar": s.miktar,
                              "birim": s.birim, "tutar": tutar})
        if fid:
            g["kaynak_satirlar"].append(int(s.kaynak_fatura_satiri_id))
        g["tutar"] += tutar
    # Kuruş yuvarlaması ve iade edilen ek fon bedeli belge düzeyindedir
    fark = _iade_toplami(iade) - sum((g["tutar"] for g in gruplar.values()), SIFIR)
    if fark and gruplar:
        max(gruplar.values(), key=lambda g: g["tutar"])["tutar"] += fark
    return gruplar


def iade_odeme_plani_oturum(session, iade_id: int) -> dict[str, Any]:
    """Önizleme: kaynak satışlar, kanallar, önerilen dağılım ve sınırlar. Kayıt üretmez."""
    iade = _iade_getir(session, iade_id)
    toplam = _iade_toplami(iade)
    kayitlar = odemeler_oturum(session, iade.id)
    satirli = _kurus(sum((_d(r.tutar) for r in kayitlar), SIFIR))
    odenen = _kurus(_d(iade.iade_odeme_tutari))
    eski = max(SIFIR, odenen - satirli)  # kaynak bağı olmayan eski tek satırlı iade ödemesi
    avans = _avans(session, iade)
    alacak = -_kurus(avans.kalan_acik_tutar) if avans is not None else SIFIR
    plan: dict[str, Any] = {
        "iade_id": int(iade.id), "iade_no": iade.iade_no, "iade_tarihi": iade.iade_tarihi, "durum": iade.durum,
        "cari_id": int(iade.cari_id), "toplam": toplam, "odenen": odenen, "acik_alacak": alacak,
        "mahsup": max(SIFIR, _kurus(toplam - alacak - satirli)),
        "kalan": max(SIFIR, _kurus(min(alacak - eski, toplam - odenen))),
        "odemeler": [{"belge_no": r.belge_no, "yontem": r.yontem, "hesap": r.hesap_adi, "tutar": _kurus(_d(r.tutar)),
                      "tarih": r.tarih, "banka_durumu": r.banka_durumu or ""} for r in kayitlar],
        "kaynaklar": [], "notlar": [],
    }
    gruplar = _kaynak_gruplari(session, iade)
    ozetler = odeme_kaynaklari_oturum(session, [f for f in gruplar if f])
    mahsuplar: dict[str, Decimal] = defaultdict(Decimal)
    for no, tutar in session.execute(select(CariKapatma.hedef_belge_no, CariKapatma.tutar).where(
            CariKapatma.cari_id == int(iade.cari_id), CariKapatma.kaynak_belge_no == iade.iade_no,
            CariKapatma.iptal.is_(False))).all():
        mahsuplar[no] += _d(tutar)
    grup_odenen: dict[int | None, Decimal] = defaultdict(Decimal)
    for r in kayitlar:
        grup_odenen[r.kaynak_fatura_id] += _d(r.tutar)
    for fid, g in gruplar.items():
        ozet = ozetler.get(fid) if fid else None
        borc = _kurus(mahsuplar.get(ozet["fatura_no"], SIFIR)) if ozet else SIFIR
        k = {
            "fatura_id": fid, "fatura_no": ozet["fatura_no"] if ozet else "", "ozet": ozet,
            "satirlar": g["satirlar"], "kaynak_satirlar": g["kaynak_satirlar"], "tutar": _kurus(g["tutar"]),
            "borc_mahsubu": borc, "kanallar": [], "elle_sinir": SIFIR, "notlar": [],
            "net": max(SIFIR, min(plan["kalan"], _kurus(g["tutar"] - borc - grup_odenen[fid]))),
        }
        _kaynak_onerisi(session, k)
        plan["kaynaklar"].append(k)
    oneriler = [kn for k in plan["kaynaklar"] for kn in k["kanallar"] if kn["oneri"] > 0]
    if sum((kn["oneri"] for kn in oneriler), SIFIR) > plan["kalan"] + TOLERANS:
        for kn in oneriler:
            kn["oneri"] = SIFIR
        plan["notlar"].append("İade alacağının bir kısmı mahsup edilmiş veya ödenmiş. Kalan tutarı kaynaklara "
                              "siz dağıtın; otomatik pay verilmedi.")
    if len([f for f in gruplar if f]) > 1:
        plan["notlar"].append("İadede birden fazla kaynak satış var; her satış kendi ödemesiyle ayrı gösterilir.")
    if iade.para_birimi and iade.para_birimi != "TRY":
        plan["notlar"].append("Dövizli iade: tutarlar cari kayıttaki TL karşılığıdır.")
    if eski > 0:
        plan["notlar"].append(f"Daha önce kaynak ödeme bağı olmadan {eski} iade ödemesi yapılmış; kalandan düşüldü.")
    return plan


def _kaynak_onerisi(session, k: dict[str, Any]) -> None:
    ozet = k["ozet"]
    if ozet is None:
        k["elle_sinir"] = k["net"]
        k["notlar"].append("Bu satırlar bir satışa bağlı değil. Geçmişten satışı seçip «Seçili Satışa Bağla» ile "
                           "bağlayın; bağlanmazsa yöntem önerilmez, hesabı siz seçersiniz.")
        return
    if ozet["para_birimi"] != "TRY":
        k["notlar"].append("Kaynak satışın cari kaydı döviz cinsinden; otomatik öneri yapılmadı.")
        k["elle_sinir"] = k["net"]
        return
    net = min(k["net"], ozet["kalan_para"]) if ozet["toplam"] is not None else k["net"]
    for od in ozet["odemeler"]:
        for kn in od["kanallar"]:
            if kn["yontem"] not in PARA_YONTEMLERI:
                continue
            hesap = session.get(FinansHesabi, int(kn["hesap_id"])) if kn["hesap_id"] else None
            kullanilir = bool(hesap is not None and hesap.aktif and (hesap.para_birimi or "TRY").upper() == "TRY"
                              and hesap_yontemi(hesap) == kn["yontem"])
            k["kanallar"].append({**kn, "odeme_anahtari": od["anahtar"], "odeme_kalan": od["kalan"],
                                  "kesin": od["kesin"], "kullanilir": kullanilir, "oneri": SIFIR})
            if not kullanilir:
                k["notlar"].append(f"{kn['hesap'] or 'Kaynak hesap'} kullanılamıyor; iade hesabını siz seçin.")
    acik_kanallar = [kn for kn in k["kanallar"] if kn["kalan"] > 0]
    baska = ozet["bilinmeyen"] > TOLERANS or any(y in (VIRMAN, DIGER) for y in ozet["yontemler"])
    if ozet["toplam"] is None:
        k["elle_sinir"] = net
    else:
        k["elle_sinir"] = min(net, ozet["bilinmeyen_kalan"])
    if ozet["durum"] == "ODENMEDI":
        k["notlar"].append("Bu satış için para tahsil edilmemiş; para iadesi önerilmez, iade alacağı borca sayılır.")
    elif ozet["durum"] == BILINMIYOR:
        k["notlar"].append("Ödeme bağlantısı bulunamadı; yöntem önerilmedi. Bildiğiniz ödemeye göre siz seçin.")
    if VIRMAN in ozet["yontemler"]:
        k["notlar"].append("Fatura Virman ile kapanan kısım için kasa/banka çıkışı yapılmaz; «Fatura ile Kapat» "
                           "mahsup ekranını kullanın.")
    if DIGER in ozet["yontemler"]:
        k["notlar"].append("Dekont / KK çekimi mahsubuyla kapanan kısım için otomatik para iadesi önerilmez.")
    if net <= 0 or not acik_kanallar:
        return
    if len(acik_kanallar) == 1 and not baska and len(k["kanallar"]) == 1:
        acik_kanallar[0]["oneri"] = min(net, acik_kanallar[0]["kalan"])
    elif not baska and all(kn["kesin"] for kn in acik_kanallar) and \
            abs(sum((kn["kalan"] for kn in acik_kanallar), SIFIR) - net) <= TOLERANS:
        for kn in acik_kanallar:  # kalan paranın tamamı dönüyor: her kanal kendi kalanı kadar
            kn["oneri"] = kn["kalan"]
    else:
        k["notlar"].append("Ödeme eşleştirmesi fatura düzeyinde ve birden fazla kaynak var; ürünün hangi ödemeyle "
                           "karşılandığı bilinmiyor. Tutarı kanallara siz dağıtın.")


def iade_odeme_plani(iade_id: int) -> dict[str, Any]:
    with get_session() as session:
        return iade_odeme_plani_oturum(session, iade_id)


def _kilitle(session, iade_id: int, fatura_idler) -> None:
    """Satır kilidi: SQLite'ta yazma kilidi, PostgreSQL'de ilgili satır kilitleri. Değer değiştirmez."""
    session.execute(update(SatisIadeFaturasi).where(SatisIadeFaturasi.id == int(iade_id))
                    .values(durum=SatisIadeFaturasi.durum).execution_options(synchronize_session=False))
    for fid in sorted({int(f) for f in fatura_idler if f}):
        session.execute(update(SatisFaturasi).where(SatisFaturasi.id == fid)
                        .values(durum=SatisFaturasi.durum, updated_at=SatisFaturasi.updated_at)
                        .execution_options(synchronize_session=False))


def _avanstan_dus(session, iade, belge_no: str, tutar: Decimal, tarih: date) -> None:
    """İade alacağını bu ödemeyle kapatır: açık borç kalemi + iade avansından açık (FIFO'suz) tahsis."""
    avans = _avans(session, iade)
    mevcut = -AcikKalemService._guncel_kalan(session, avans) if avans is not None else SIFIR
    if avans is None or mevcut + TOLERANS < tutar:
        raise AcikKalemDegisti(f"İade alacağı bu ödeme için yeterli değil (kalan {mevcut}, ödeme {tutar}). "
                               "Bilgileri yenileyin.")
    kalem = SatisHareketi(cari_id=int(iade.cari_id), satis_tarihi=tarih, belge_no=belge_no, satis_tutari=tutar,
                          kalan_acik_tutar=tutar, para_birimi=(avans.para_birimi or "TRY").upper(), kur=Decimal("1"),
                          borc_esasi=avans.borc_esasi or "TL_SABIT")
    session.add(kalem)
    session.flush()
    sonuc = AcikKalemService.kapat(
        session, int(iade.cari_id), tutar, belge_no=iade.iade_no, kaynak_tur="AVANS", tarih=tarih,
        dagitim=[(int(kalem.id), tutar)], fifo=False, kaynak_hareket_id=int(avans.id),
        dagitim_yontem="BAGLI", para_birimi=kalem.para_birimi)
    if sonuc.kapanan != tutar:
        raise AcikKalemDegisti("İade alacağı ödemeye bağlanamadı; işlem kaydedilmedi.")
    AcikKalemService._ekle(session, avans, sonuc.kapanan)


def _durum_yenile(session, iade) -> None:
    from database.fatura_mahsup_service import _iade_durum_senkron

    _iade_durum_senkron(session, iade.iade_no, int(iade.cari_id))


def _sinirlari_dogrula(plan: dict[str, Any], kalemler: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gönderilen dağılımı güncel plana göre doğrular; kaynak bilgisi eklenmiş kopyasını döner."""
    kaynaklar = {k["fatura_id"]: k for k in plan["kaynaklar"]}
    grup, kanal_t, odeme_t, elle = (defaultdict(Decimal) for _ in range(4))
    sonuc = []
    for v in kalemler:
        tutar = _kurus(_d(v.get("tutar")))
        if tutar <= 0:
            continue
        k = kaynaklar.get(v.get("fatura_id"))
        if k is None:
            raise AcikKalemDegisti("Kaynak satış bu iadeye bağlı değil; bilgileri yenileyin.")
        fid, kn = k["fatura_id"], None
        ad = k["fatura_no"] or "bağsız satırlar"
        if v.get("kanal"):
            kn = next((x for x in k["kanallar"] if x["anahtar"] == v["kanal"]), None)
            if kn is None:
                raise AcikKalemDegisti(f"{ad}: kaynak ödeme değişmiş; bilgileri yenileyin.")
            kanal_t[(fid, kn["anahtar"])] += tutar
            odeme_t[(fid, kn["odeme_anahtari"])] += tutar
            if kanal_t[(fid, kn["anahtar"])] > kn["kalan"]:
                raise ValueError(f"{ad} — {kn['referans']}: bu ödemeden kalan iade edilebilir tutar {kn['kalan']}.")
            if odeme_t[(fid, kn["odeme_anahtari"])] > kn["odeme_kalan"]:
                raise ValueError(f"{ad} — {kn['referans']}: ödemenin bu satışa uygulanan kısmından kalan "
                                 f"{kn['odeme_kalan']}.")
        else:
            elle[fid] += tutar
            if elle[fid] > k["elle_sinir"]:
                raise ValueError(f"{ad}: kaynak ödemesi belirtilmeden en çok {k['elle_sinir']} iade edilebilir.")
        grup[fid] += tutar
        if grup[fid] > k["net"]:
            raise ValueError(f"{ad}: bu satışın iadesinden kalan tutar {k['net']}.")
        sonuc.append({**v, "tutar": tutar, "_kaynak": k, "_kanal": kn})
    if not sonuc:
        raise ValueError("İade edilecek tutar girin.")
    toplam = sum((s["tutar"] for s in sonuc), SIFIR)
    if toplam > plan["kalan"]:
        raise ValueError(f"İade ödemesi kalan iade alacağını aşıyor (kalan {plan['kalan']}, girilen {toplam}).")
    return sonuc


def iade_odeme_kaydet(iade_id: int, kalemler: list[dict[str, Any]], *, tarih: date, islem_kimligi: str,
                      aciklama: str | None = None) -> list[dict[str, Any]]:
    """Onaylanan dağılımı tek işlemde yazar. Aynı ``islem_kimligi`` ikinci kez kayıt üretmez.

    kalem: {fatura_id, kanal, yontem, hesap_id, tutar}
    """
    yazma_zorunlu("satis_duzenleme", "yeni_kayit")
    from database.islem_saati import bugun_istanbul, simdi_istanbul
    from database.muhasebe_service import kapali_donem_zorunlu_degil

    kimlik = (islem_kimligi or "").strip()
    if not kimlik:
        raise ValueError("İşlem kimliği eksik.")
    if tarih > bugun_istanbul():
        raise ValueError("İade ödeme tarihi gelecek bir tarih olamaz.")
    with get_session() as session:
        _kilitle(session, iade_id, [v.get("fatura_id") for v in kalemler])
        onceki = session.scalars(select(SatisIadeOdemesi).where(
            SatisIadeOdemesi.islem_kimligi == kimlik).order_by(SatisIadeOdemesi.sira)).all()
        if onceki:
            return [_kayit_ozeti(r) for r in onceki]
        plan = iade_odeme_plani_oturum(session, iade_id)
        iade = _iade_getir(session, iade_id)
        if (iade.durum or "") == "İPTAL":
            raise ValueError("İptal edilmiş iade için ödeme yapılamaz.")
        if tarih < iade.iade_tarihi:
            raise ValueError("İade ödeme tarihi iade tarihinden önce olamaz.")
        kapali_donem_zorunlu_degil(session, tarih, "İade ödemesi")
        satirlar = _sinirlari_dogrula(plan, kalemler)
        eski = max(SIFIR, plan["odenen"] - sum((o["tutar"] for o in plan["odemeler"]), SIFIR))
        onceki_siralar = list(session.scalars(select(SatisIadeOdemesi.sira).where(
            SatisIadeOdemesi.iade_id == int(iade.id))).all())
        sira_no = max([len(onceki_siralar)] + [int(x or 0) for x in onceki_siralar])
        from database.finans_service import FinansService
        from database.session_manager import oturum

        kullanici = getattr(oturum, "ad_soyad", None) or getattr(oturum, "kullanici_adi", None)
        from database.islem_saati import yeni_olay_saati

        simdi = simdi_istanbul()
        olay_saati = yeni_olay_saati(tarih, session)
        yeni = []
        for sira, v in enumerate(satirlar, 1):
            hesap = session.get(FinansHesabi, int(v.get("hesap_id") or 0))
            yontem = v.get("yontem")
            if yontem not in PARA_YONTEMLERI:
                raise ValueError("Nakit, kart veya havale yöntemi seçin.")
            if hesap is None or not hesap.aktif:
                raise ValueError(f"{YONTEM_ADI[yontem]} için kullanılabilir bir hesap seçin.")
            if (hesap.para_birimi or "TRY").upper() != "TRY":
                raise ValueError(f"{hesap.hesap_adi} TL hesabı değil.")
            if hesap_yontemi(hesap) != yontem:
                raise ValueError(f"{hesap.hesap_adi} hesabı {YONTEM_ADI[yontem]} yöntemine uygun değil.")
            belge_no = f"{iade.iade_no}-O{sira_no + sira}"
            k, kn = v["_kaynak"], v["_kanal"]
            not_metni = f"{iade.iade_no} müşteriye iade ({YONTEM_ADI[yontem]})"
            if kn is not None:
                not_metni += f" — kaynak {k['fatura_no']} / {kn['referans']}"
                if kn["yontem"] != yontem or kn["hesap_id"] != int(hesap.id):
                    not_metni += f"; asıl ödeme {YONTEM_ADI[kn['yontem']]} {kn['hesap']}"
            if aciklama:
                not_metni += f" — {aciklama.strip()}"
            not_metni = not_metni[:500]
            FinansService.hareket_ekle(session, belge_no, tarih, v["tutar"], HAREKET_TURU, hesap.hesap_adi, not_metni)
            session.add(CariIslem(
                cari_id=int(iade.cari_id), tarih=tarih, islem_turu="Ödeme", belge_no=belge_no, aciklama=not_metni,
                borc=v["tutar"], alacak=SIFIR, hesap_adi=hesap.hesap_adi,
                islem_saati=olay_saati))
            session.flush()
            for h in session.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == belge_no)).all():
                h.sube_id = iade.sube_id
            _avanstan_dus(session, iade, belge_no, v["tutar"], tarih)
            r = SatisIadeOdemesi(
                islem_kimligi=kimlik, sira=sira, iade_id=int(iade.id), iade_no=iade.iade_no, belge_no=belge_no,
                kaynak_fatura_id=k["fatura_id"],
                kaynak_satir_idleri=",".join(map(str, sorted(set(k["kaynak_satirlar"]))))[:500] or None,
                kaynak_odeme_anahtari=kn["odeme_anahtari"] if kn else None,
                kaynak_kanal_anahtari=kn["anahtar"] if kn else None,
                kaynak_referans=(kn["referans"][:200] if kn else None),
                kaynak_yontem=kn["yontem"] if kn else None, kaynak_hesap_id=kn["hesap_id"] if kn else None,
                yontem=yontem, hesap_id=int(hesap.id), hesap_adi=hesap.hesap_adi, tutar=v["tutar"], tarih=tarih,
                aciklama=(aciklama or "").strip()[:500] or None,
                banka_durumu=None if yontem == NAKIT else BANKA_TEYIT, kullanici_adi=kullanici, olusturma=simdi)
            session.add(r)
            yeni.append(r)
        iade.iade_odeme_tutari = _kurus(_d(iade.iade_odeme_tutari) + sum((r.tutar for r in yeni), SIFIR))
        if eski <= 0:  # eski tek satırlı ödemenin şekil/hesabı düzenlemede yeniden yazılır; ezilmez
            hepsi = odemeler_oturum(session, iade.id) + [r for r in yeni if r.id is None]
            iade.iade_odeme_sekli = _ortak([YONTEM_SEKLI[r.yontem] for r in hepsi], "KARMA")
            iade.iade_odeme_hesabi = _ortak([r.hesap_adi for r in hepsi], None)
        session.flush()
        _durum_yenile(session, iade)
        from database.muhasebe_entegrasyon import muhasebe_hook

        muhasebe_hook("satis_iade_fisi", int(iade.id), yeniden=False, session=session)
        session.flush()
        return [_kayit_ozeti(r) for r in yeni]


def _ortak(degerler: list, coklu):
    return degerler[0] if degerler and len(set(degerler)) == 1 else coklu


def _kayit_ozeti(r: SatisIadeOdemesi) -> dict[str, Any]:
    return {"id": int(r.id), "belge_no": r.belge_no, "yontem": r.yontem, "hesap": r.hesap_adi,
            "tutar": _kurus(_d(r.tutar)), "kaynak_referans": r.kaynak_referans or "",
            "banka_durumu": r.banka_durumu or ""}


# --- İade düzenleme / iptal -------------------------------------------------

def _kalemleri_kaldir(session, kayitlar, neden: str) -> None:
    """Ödeme kalemlerini siler; kullandıkları iade alacağı avansa döner."""
    for r in kayitlar:
        for h in session.scalars(select(SatisHareketi).where(
                SatisHareketi.belge_no == r.belge_no, SatisHareketi.satis_tutari > 0)).all():
            AcikKalemService.kalem_kaldir(session, h, neden=neden)
            session.delete(h)
    session.flush()


def duzenleme_oncesi(session, iade, veriler, satir_verileri) -> list[SatisIadeOdemesi]:
    """İade yeniden yazılmadan önce: yapılmış para iadelerini korur, alacak bağını geçici çözer."""
    kayitlar = odemeler_oturum(session, iade.id)
    if not kayitlar:
        return []
    if int(veriler["cari_id"]) != int(iade.cari_id):
        raise ValueError("Bu iade için müşteriye ödeme yapılmış; müşteri değiştirilemez.")
    kaynaklar = {int(v["kaynak_fatura_satiri_id"]) for v in satir_verileri if v.get("kaynak_fatura_satiri_id")}
    for r in kayitlar:
        gerekli = {int(x) for x in (r.kaynak_satir_idleri or "").split(",") if x}
        if gerekli and not gerekli & kaynaklar:
            raise ValueError(f"{r.belge_no} ile para iadesi yapılmış satışın satırı iadeden çıkarılamaz.")
    _kalemleri_kaldir(session, kayitlar, f"İade düzeltme {iade.iade_no}")
    return kayitlar


def duzenleme_sonrasi(session, iade, kayitlar) -> None:
    if not kayitlar:
        return
    session.flush()
    session.expire(iade, ["satirlar"])
    gruplar = _kaynak_gruplari(session, iade)
    grup_odenen: dict[int | None, Decimal] = defaultdict(Decimal)
    for r in kayitlar:
        grup_odenen[r.kaynak_fatura_id] += _d(r.tutar)
    for fid, tutar in grup_odenen.items():
        if tutar > _kurus(gruplar.get(fid, {}).get("tutar", SIFIR)) + TOLERANS:
            raise ValueError(f"Yeni iade tutarı, bu kaynak için müşteriye ödenmiş {_kurus(tutar)} tutarının altında.")
    for r in kayitlar:
        _avanstan_dus(session, iade, r.belge_no, _kurus(_d(r.tutar)), r.tarih)
    _durum_yenile(session, iade)


def iade_iptalinde_kaldir(session, iade, neden: str) -> None:
    """İade iptal/silinirken ödeme belgelerinin kasa, cari ve alacak etkisi birlikte geri alınır."""
    from database.islem_saati import simdi_istanbul

    kayitlar = odemeler_oturum(session, iade.id)
    if not kayitlar:
        return
    _kalemleri_kaldir(session, kayitlar, neden)
    nolar = [r.belge_no for r in kayitlar]
    session.execute(delete(FinansHareketi).where(
        FinansHareketi.belge_no.in_(nolar), FinansHareketi.hareket_turu == HAREKET_TURU))
    session.execute(delete(CariIslem).where(CariIslem.belge_no.in_(nolar)))
    for r in kayitlar:
        r.iptal, r.iptal_zamani, r.iptal_nedeni = True, simdi_istanbul(), (neden or "")[:300]
    session.flush()
