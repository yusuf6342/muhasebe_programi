"""Satış faturasının gerçek ödeme kaynağı — salt okunur.

Kaynak zinciri: satış faturası → açık kalem (``cari_satis_hareketleri``) → aktif kapatma kayıtları
(``cari_kapatmalar``) → makbuz satırı / havale / cari tahsilat / virman; ayrıca faturaya bağlı makbuz ve
fatura içi tahsilat satırı. Yöntem, paranın girdiği hesabın türünden okunur; müşteri adı, belge başlığı
veya «kapalı» etiketi yöntem kanıtı sayılmaz. Açıklanamayan kısım «Bilinmiyor» kalır.

Sorgular verilen fatura kimlikleriyle sınırlıdır.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import bindparam, inspect, select, text
from sqlalchemy.orm import selectinload

from database.acik_kalem_service import TOLERANS, AcikKalemService, _d, _kurus
from database.database import get_session

NAKIT, KART, HAVALE = "NAKIT", "KART", "HAVALE"
VIRMAN, DIGER, BILINMIYOR = "VIRMAN", "DIGER", "BILINMIYOR"
PARA_YONTEMLERI = (NAKIT, KART, HAVALE)
YONTEM_ADI = {
    NAKIT: "Nakit",
    KART: "Kredi Kartı (POS)",
    HAVALE: "Havale",
    VIRMAN: "Fatura Virman",
    DIGER: "Diğer mahsup",
    BILINMIYOR: "Bilinmiyor",
}
_KISA_ADI = {**YONTEM_ADI, KART: "Kredi Kartı"}
METIN_ODENMEDI = "Ödenmedi"
METIN_BILINMIYOR = "Bilinmiyor / ödeme bağlantısı bulunamadı"
FATURA_DUZEYI_NOTU = (
    "Ödeme eşleştirmesi fatura düzeyindedir; seçili ürünün hangi ödemeyle karşılandığı kayıtlarda ayrılmamıştır."
)

# Müşteriden giren parayı gösteren hareketler. POS komisyonu, valör aktarımı ve virman burada yoktur.
_PARA_GIRIS_TURLERI = (
    "FATURA TAHSİLATI", "CARİ TAHSİLAT", "TAHSİLAT MAKBUZU", "ALINAN HAVALE", "POS TAHSİLAT",
    "SİPARİŞ AVANSI", "KASA GİRİŞ", "BANKA GİRİŞ",
)
_DIGER_KAYNAK = {
    "KK_CEKIMI": "KK çekimi (mahsup)",
    "GELIR_KAPAMA": "Dekont (mahsup)",
    "GIDER": "Dekont (mahsup)",
}
_IPTAL = {"IPTAL", "İPTAL"}


def hesap_yontemi(hesap, odeme_sekli: str | None = None) -> str:
    """Hesap türü → NAKIT | KART | HAVALE. Alt türü olmayan eski banka hesabında kayıtlı şekil kullanılır."""
    from database.finans_service import FinansService
    from database.models.finans import mevduat_kmh_turu_mu

    if hesap is None:
        return BILINMIYOR
    alt = (getattr(hesap, "alt_hesap_turu", None) or "").upper()
    tur = (getattr(hesap, "hesap_turu", None) or "").upper()
    if alt in ("POS", "KREDI_KARTI"):
        return KART
    if tur == "KASA":
        return NAKIT
    if mevduat_kmh_turu_mu(alt):
        return HAVALE
    sekil = FinansService.odeme_sekil_turu(odeme_sekli, gelir_mi=True)
    if tur.startswith(("KREDİ", "KREDI")):
        return KART
    if sekil == "KART":
        return KART
    return HAVALE if tur == "BANKA" else BILINMIYOR


def _parcali(idler: Iterable, boy: int = 400):
    liste = list(idler)
    for i in range(0, len(liste), boy):
        yield liste[i:i + boy]


def _hepsi(session, sorgu_kur, degerler) -> list:
    sonuc: list = []
    for parca in _parcali(degerler):
        sonuc.extend(session.scalars(sorgu_kur(parca)).unique().all())
    return sonuc


def _iptal_mi(durum) -> bool:
    return (durum or "").strip().upper() in _IPTAL


class _Kaynaklar:
    """Bir fatura kümesinin ödeme belgeleri — toplu okunur, satır başına sorgu yapılmaz."""

    def __init__(self, session, faturalar):
        from database.models.cari import CariKapatma, SatisHareketi
        from database.models.finans import (
            CariVirmanMakbuzu, FinansHareketi, FinansHesabi, KasaMakbuzu, PosValorKaydi, SatisFaturaMakbuzBagi,
        )
        from database.models.satis_iade_faturasi import SatisIadeFaturasi

        self.session = session
        bag = session.connection()
        denetci = inspect(bag)
        no_id = {f.fatura_no: f for f in faturalar}
        self.kalemler: dict[int, list] = defaultdict(list)
        kalem_fatura: dict[int, int] = {}
        for h in _hepsi(session, lambda p: select(SatisHareketi).where(
                SatisHareketi.belge_no.in_(p), SatisHareketi.satis_tutari > 0), no_id):
            f = no_id.get(h.belge_no)
            if f is not None and int(f.cari_id) == int(h.cari_id):
                self.kalemler[int(f.id)].append(h)
                kalem_fatura[int(h.id)] = int(f.id)

        # (fatura, kaynak belge) → tutar + türler. Aynı belgenin parçaları tek ödemede toplanır.
        self.paylar: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
        if kalem_fatura and AcikKalemService._tablo_var(session):
            for k in _hepsi(session, lambda p: select(CariKapatma).where(
                    CariKapatma.hedef_hareket_id.in_(p), CariKapatma.iptal.is_(False)), kalem_fatura):
                self._pay_ekle(kalem_fatura[int(k.hedef_hareket_id)], k.kaynak_belge_no, _d(k.tutar),
                               (k.kaynak_tur or "").upper())

        idler = [int(f.id) for f in faturalar]
        makbuzlar: dict[str, Any] = {}
        yukle = selectinload(KasaMakbuzu.satirlar)
        if denetci.has_table(SatisFaturaMakbuzBagi.__tablename__):
            baglar = _hepsi(session, lambda p: select(SatisFaturaMakbuzBagi).where(
                SatisFaturaMakbuzBagi.fatura_id.in_(p)), idler)
            bagli = {int(m.id): m for m in _hepsi(session, lambda p: select(KasaMakbuzu).options(yukle).where(
                KasaMakbuzu.id.in_(p)), {int(b.makbuz_id) for b in baglar})}
            for b in baglar:
                m = bagli.get(int(b.makbuz_id))
                if m is None or _iptal_mi(m.durum):
                    continue
                makbuzlar[m.belge_no] = m
                onceki = self.paylar[int(b.fatura_id)].get(m.belge_no, {}).get("tutar", Decimal("0"))
                eski = _kurus(_d(b.fatura_kapanan) - onceki)
                if eski > TOLERANS:  # tahsis kaydı olmayan eski makbuz payı
                    self._pay_ekle(int(b.fatura_id), m.belge_no, eski, "TAHSILAT")

        nolar = {n for paylar in self.paylar.values() for n in paylar if n} | set(no_id)
        for m in _hepsi(session, lambda p: select(KasaMakbuzu).options(yukle).where(
                KasaMakbuzu.belge_no.in_(p)), nolar - set(makbuzlar)):
            makbuzlar[m.belge_no] = m
        self.makbuzlar = {n: m for n, m in makbuzlar.items()
                          if not _iptal_mi(m.durum) and m.makbuz_turu == "TAHSILAT"}

        self.virmanlar: dict[str, Any] = {}
        if denetci.has_table(CariVirmanMakbuzu.__tablename__):
            for alan in (CariVirmanMakbuzu.tahsilat_belge_no, CariVirmanMakbuzu.belge_no):
                for v in _hepsi(session, lambda p, a=alan: select(CariVirmanMakbuzu).where(a.in_(p)), nolar):
                    if not _iptal_mi(v.durum):
                        self.virmanlar[getattr(v, alan.key)] = v

        self.iadeler = {i.iade_no: i for i in _hepsi(session, lambda p: select(SatisIadeFaturasi).options(
            selectinload(SatisIadeFaturasi.satirlar)).where(SatisIadeFaturasi.iade_no.in_(p)), nolar)}

        self.hareketler: dict[str, list] = defaultdict(list)
        for h in _hepsi(session, lambda p: select(FinansHareketi).where(
                FinansHareketi.belge_no.in_(p), FinansHareketi.hareket_turu.in_(_PARA_GIRIS_TURLERI)), nolar):
            self.hareketler[h.belge_no].append(h)

        self.poslar: dict[str, list] = defaultdict(list)
        for pv in _hepsi(session, lambda p: select(PosValorKaydi).where(PosValorKaydi.belge_no.in_(p)), nolar):
            if not _iptal_mi(pv.durum):
                self.poslar[pv.belge_no].append(pv)

        # İçe aktarılmış (eski program) faturalar ve kayıtlı ödeme bağlantıları
        self.aktarilan: set[int] = set()
        self.eski_baglar: dict[int, list] = defaultdict(list)
        self.eski_hareketler: dict[int, Any] = {}
        if denetci.has_table("evo_import_records"):
            sorgu = text("SELECT target_id FROM evo_import_records WHERE target_table='satis_faturalari' "
                         "AND target_id IN :idler").bindparams(bindparam("idler", expanding=True))
            for parca in _parcali(idler):
                self.aktarilan |= {int(r[0]) for r in session.execute(sorgu, {"idler": parca}) if r[0] is not None}
        if denetci.has_table("evo_invoice_payment_links"):
            sorgu = text("SELECT invoice_id, finance_id, amount FROM evo_invoice_payment_links "
                         "WHERE invoice_id IN :idler").bindparams(bindparam("idler", expanding=True))
            for parca in _parcali(idler):
                for r in session.execute(sorgu, {"idler": parca}).mappings():
                    self.eski_baglar[int(r["invoice_id"])].append((int(r["finance_id"]), _kurus(_d(r["amount"]))))
            fidler = {fid for satirlar in self.eski_baglar.values() for fid, _t in satirlar}
            self.eski_hareketler = {int(h.id): h for h in _hepsi(
                session, lambda p: select(FinansHareketi).where(FinansHareketi.id.in_(p)), fidler)}

        hesap_idler = {int(h.hesap_id) for grup in self.hareketler.values() for h in grup}
        hesap_idler |= {int(h.hesap_id) for h in self.eski_hareketler.values()}
        for m in self.makbuzlar.values():
            hesap_idler |= {int(s.finans_hesap_id) for s in m.satirlar} or {int(m.finans_hesap_id)}
        self.hesaplar = {int(h.id): h for h in _hepsi(
            session, lambda p: select(FinansHesabi).where(FinansHesabi.id.in_(p)), hesap_idler)}

    def _pay_ekle(self, fatura_id: int, belge_no: str, tutar: Decimal, tur: str) -> None:
        kayit = self.paylar[fatura_id].setdefault(belge_no or "", {"tutar": Decimal("0"), "turler": set()})
        kayit["tutar"] += tutar
        kayit["turler"].add(tur)

    def _pos_ref(self, belge_no: str, hesap_id: int) -> str:
        parcalar = []
        for pv in self.poslar.get(belge_no, ()):
            if int(pv.pos_hesap_id) != int(hesap_id):
                continue
            taksit = int(pv.taksit_sayisi or 1)
            parcalar.append(f"POS işlem {pv.id}" + (f", {taksit} taksit" if taksit > 1 else ""))
        return "; ".join(parcalar)

    def _bacaklar(self, belge_no: str) -> list[dict[str, Any]]:
        """Belgenin para bacakları, hesap başına toplanmış."""
        m = self.makbuzlar.get(belge_no)
        if m is not None:
            goster = (m.makbuz_no or "").strip() or m.belge_no
            ham = [(int(s.finans_hesap_id), _d(s.tutar), s.odeme_sekli) for s in m.satirlar] or [
                (int(m.finans_hesap_id), _d(m.tutar), None)]
            onek, tarih = f"M{int(m.id)}", m.tarih
        else:
            hareketler = self.hareketler.get(belge_no, ())
            if not hareketler:
                return []
            goster, onek = belge_no, f"B{belge_no}"
            ham = [(int(h.hesap_id), _d(h.tutar), h.aciklama) for h in hareketler]
            tarih = min(h.tarih for h in hareketler)
        toplu: dict[int, list] = {}
        for hesap_id, tutar, sekil in ham:
            kayit = toplu.setdefault(hesap_id, [Decimal("0"), sekil])
            kayit[0] += tutar
        sonuc = []
        for hesap_id, (tutar, sekil) in toplu.items():
            hesap = self.hesaplar.get(hesap_id)
            pos = self._pos_ref(belge_no, hesap_id)
            sonuc.append({
                "anahtar": f"{onek}:H{hesap_id}", "yontem": hesap_yontemi(hesap, sekil), "hesap_id": hesap_id,
                "hesap": getattr(hesap, "hesap_adi", "") or "", "hesap_aktif": bool(getattr(hesap, "aktif", False)),
                "referans": f"{goster} ({pos})" if pos else goster, "tarih": tarih, "kaynak_toplam": _kurus(tutar),
            })
        return sonuc

    def odeme(self, fatura, belge_no: str, tutar: Decimal, turler: set[str]) -> dict[str, Any]:
        """Kaynak belgenin faturaya uygulanan kısmı → kanallar."""
        tutar = _kurus(tutar)
        sonuc = {"anahtar": belge_no or "?", "belge_no": belge_no, "tutar": tutar, "tarih": None, "tur": BILINMIYOR,
                 "aciklama": "", "kesin": False, "kanallar": [], "iade_edilen": Decimal("0"), "kalan": Decimal("0")}
        iade = self.iadeler.get(belge_no)
        if iade is not None:
            sonuc["tarih"] = iade.iade_tarihi
            if self._ayni_satisin_iadesi(iade, fatura):
                sonuc.update(tur="IADE_MAHSUBU", kesin=True, aciklama="Bu satışın kendi iadesiyle kapanan borç")
            else:
                sonuc.update(tur=VIRMAN, kesin=True, aciklama="Başka satışın iadesinden mahsup")
            return sonuc
        if belge_no in self.virmanlar:
            sonuc.update(tur=VIRMAN, kesin=True, tarih=self.virmanlar[belge_no].tarih, aciklama="Cari virman makbuzu")
            return sonuc
        bacaklar = self._bacaklar(belge_no)
        if bacaklar:
            toplam = sum((b["kaynak_toplam"] for b in bacaklar), Decimal("0"))
            tek = len(bacaklar) == 1
            tam = tutar >= toplam - TOLERANS
            for b in bacaklar:
                pay = min(b["kaynak_toplam"], tutar)
                # Kesin değilse pay yalnız üst sınırdır; belge bu faturaya kısmen uygulanmıştır
                b.update(tutar=pay, iade_edilen=Decimal("0"), kalan=Decimal("0"))
            sonuc.update(tur="PARA", kanallar=bacaklar, kesin=tek or tam, tarih=bacaklar[0]["tarih"])
            sonuc["fazla"] = max(Decimal("0"), _kurus(tutar - toplam))
            if not sonuc["kesin"]:
                sonuc["aciklama"] = "Çok yöntemli belge bu faturaya kısmen uygulanmış; yöntem payı kayıtlarda ayrılmamış"
            return sonuc
        if "VIRMAN" in turler or "FATURA_MAHSUP" in turler:
            sonuc.update(tur=VIRMAN, kesin=True, aciklama="Virman / fatura mahsubu")
            return sonuc
        for tur in turler:
            if tur in _DIGER_KAYNAK:
                sonuc.update(tur=DIGER, kesin=True, aciklama=_DIGER_KAYNAK[tur])
                return sonuc
        sonuc["aciklama"] = "Kaynak ödeme belgesi bulunamadı"
        return sonuc

    @staticmethod
    def _ayni_satisin_iadesi(iade, fatura) -> bool:
        if iade.kaynak_fatura_id and int(iade.kaynak_fatura_id) == int(fatura.id):
            return True
        satirlar = {int(s.id) for s in fatura.satirlar}
        return any(s.kaynak_fatura_satiri_id and int(s.kaynak_fatura_satiri_id) in satirlar for s in iade.satirlar)


def _ozet(k: _Kaynaklar, fatura) -> dict[str, Any]:
    fid = int(fatura.id)
    o: dict[str, Any] = {
        "fatura_id": fid, "fatura_no": fatura.fatura_no, "tarih": fatura.fatura_tarihi, "cari_id": int(fatura.cari_id),
        "para_birimi": "TRY", "toplam": None, "acik": None, "odenen": Decimal("0"), "bilinmeyen": Decimal("0"),
        "iade_mahsubu": Decimal("0"), "odemeler": [], "durum": BILINMIYOR, "yontemler": [],
        "metin": METIN_BILINMIYOR, "onceki_iadeler": [], "para_odenen": Decimal("0"), "para_iadesi": Decimal("0"),
        "kalan_para": Decimal("0"), "bilinmeyen_kalan": Decimal("0"), "aktarilan": fid in k.aktarilan, "notlar": [],
    }
    kalemler = k.kalemler.get(fid, [])
    paylar = dict(k.paylar.get(fid, {}))
    # Fatura içi tahsilat: tutar fatura kaydından, yöntem gerçek kasa/banka/POS hareketinden
    ici = _kurus(sum((_d(t.tutar) for t in fatura.tahsilatlar), Decimal("0")))
    kendi = paylar.pop(fatura.fatura_no, None)
    ici = max(ici, _kurus(kendi["tutar"]) if kendi else Decimal("0"))
    if ici > TOLERANS:
        o["odemeler"].append(k.odeme(fatura, fatura.fatura_no, ici, {"TAHSILAT"}))
    for belge_no, p in paylar.items():
        if _kurus(p["tutar"]) > 0:
            o["odemeler"].append(k.odeme(fatura, belge_no, p["tutar"], p["turler"]))

    if kalemler:
        o["toplam"] = _kurus(sum((_d(h.satis_tutari) for h in kalemler), Decimal("0")))
        o["acik"] = max(Decimal("0"), _kurus(sum((_d(h.kalan_acik_tutar) for h in kalemler), Decimal("0"))))
        o["para_birimi"] = (kalemler[0].para_birimi or "TRY").upper()

    # Eski programdan gelen kayıtlı bağlar; aynı belge yukarıda sayıldıysa ikinci kez eklenmez
    sayilan = {od["belge_no"] for od in o["odemeler"] if od["tur"] == "PARA"}
    for hareket_id, tutar in k.eski_baglar.get(fid, ()):
        h = k.eski_hareketler.get(hareket_id)
        if h is None or h.belge_no in sayilan or tutar <= 0:
            continue
        hesap = k.hesaplar.get(int(h.hesap_id))
        o["odemeler"].append({
            "anahtar": h.belge_no, "belge_no": h.belge_no, "tutar": tutar, "tarih": h.tarih, "tur": "PARA",
            "aciklama": "Eski programdan aktarılmış ödeme bağlantısı", "kesin": True, "iade_edilen": Decimal("0"),
            "kalan": Decimal("0"), "kanallar": [{
                "anahtar": f"E{hareket_id}", "yontem": hesap_yontemi(hesap, h.aciklama), "hesap_id": int(h.hesap_id),
                "hesap": getattr(hesap, "hesap_adi", "") or "", "hesap_aktif": bool(getattr(hesap, "aktif", False)),
                "referans": h.belge_no, "tarih": h.tarih, "kaynak_toplam": _kurus(_d(h.tutar)), "tutar": tutar,
                "iade_edilen": Decimal("0"), "kalan": Decimal("0")}],
        })

    yontemler: set[str] = set()
    for od in o["odemeler"]:
        if od["tur"] == "IADE_MAHSUBU":
            o["iade_mahsubu"] += od["tutar"]
        elif od["tur"] == BILINMIYOR:
            o["bilinmeyen"] += od["tutar"]
        elif od["tur"] == "PARA":
            fazla = od.pop("fazla", Decimal("0"))
            od["tutar"] -= fazla
            o["bilinmeyen"] += fazla
            o["odenen"] += od["tutar"]
            o["para_odenen"] += od["tutar"]
            for kn in od["kanallar"]:
                yontemler.add(kn["yontem"])
        else:
            o["odenen"] += od["tutar"]
            yontemler.add(od["tur"])
    if BILINMIYOR in yontemler:
        yontemler.discard(BILINMIYOR)
        belirsiz = True
    else:
        belirsiz = False
    if o["toplam"] is not None:
        aciklanan = o["odenen"] + o["bilinmeyen"] + o["iade_mahsubu"]
        eksik = _kurus(o["toplam"] - o["acik"] - aciklanan)
        if eksik > TOLERANS:
            o["bilinmeyen"] += eksik
            o["notlar"].append(f"{eksik} tutarındaki kapanışın ödeme belgesi kayıtlarda yok.")
    sira = (NAKIT, KART, HAVALE, VIRMAN, DIGER)
    o["yontemler"] = [y for y in sira if y in yontemler]
    _metin_yaz(o, belirsiz or o["bilinmeyen"] > TOLERANS)
    return o


def _metin_yaz(o: dict[str, Any], belirsiz: bool) -> None:
    kismi = o["acik"] is not None and o["acik"] > TOLERANS
    if not o["yontemler"]:
        if not belirsiz and o["toplam"] is not None and not o["aktarilan"]:
            o["durum"], o["metin"] = "ODENMEDI", METIN_ODENMEDI
        elif belirsiz and kismi and not o["aktarilan"]:
            o["metin"] = "Kısmi: Bilinmiyor"
        return
    adlar = [_KISA_ADI[y] for y in o["yontemler"]] + (["Bilinmiyor"] if belirsiz else [])
    if kismi:
        o["durum"], o["metin"] = "KISMI", "Kısmi: " + " + ".join(adlar)
    elif len(adlar) > 1:
        o["durum"], o["metin"] = "KARMA", "Karma: " + " + ".join(adlar)
    else:
        o["durum"], o["metin"] = "ODENDI", YONTEM_ADI[o["yontemler"][0]]


def _onceki_iadeleri_isle(session, ozetler: dict[int, dict[str, Any]], faturalar) -> None:
    """Kayıtlı para iadeleri kaynak kanaldan düşülür; eski (bağsız) iade ödemeleri güvenli yönde sayılır."""
    from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeFaturasiSatiri, SatisIadeOdemesi

    satir_fatura = {int(s.id): int(f.id) for f in faturalar for s in f.satirlar}
    kayit_var = inspect(session.connection()).has_table(SatisIadeOdemesi.__tablename__)
    kanal_toplam: dict[str, Decimal] = defaultdict(Decimal)
    if kayit_var:
        kayitlar = _hepsi(session, lambda p: select(SatisIadeOdemesi).where(
            SatisIadeOdemesi.kaynak_fatura_id.in_(p), SatisIadeOdemesi.iptal.is_(False)), ozetler)
        anahtarlar = {kn["anahtar"] for o in ozetler.values() for od in o["odemeler"] for kn in od["kanallar"]}
        for r in _hepsi(session, lambda p: select(SatisIadeOdemesi).where(
                SatisIadeOdemesi.kaynak_kanal_anahtari.in_(p), SatisIadeOdemesi.iptal.is_(False)), anahtarlar):
            kanal_toplam[r.kaynak_kanal_anahtari] += _d(r.tutar)
    else:
        kayitlar = []

    iadeler: dict[int, Any] = {}
    secenek = selectinload(SatisIadeFaturasi.satirlar)
    for i in _hepsi(session, lambda p: select(SatisIadeFaturasi).options(secenek).where(
            SatisIadeFaturasi.kaynak_fatura_id.in_(p), SatisIadeFaturasi.iade_odeme_tutari > 0), ozetler):
        iadeler[int(i.id)] = i
    for i in _hepsi(session, lambda p: select(SatisIadeFaturasi).options(secenek).where(
            SatisIadeFaturasi.id.in_(select(SatisIadeFaturasiSatiri.iade_id).where(
                SatisIadeFaturasiSatiri.kaynak_fatura_satiri_id.in_(p))),
            SatisIadeFaturasi.iade_odeme_tutari > 0), satir_fatura):
        iadeler[int(i.id)] = i
    satirli: dict[int, Decimal] = defaultdict(Decimal)
    if kayit_var and iadeler:
        for r in _hepsi(session, lambda p: select(SatisIadeOdemesi).where(
                SatisIadeOdemesi.iade_id.in_(p), SatisIadeOdemesi.iptal.is_(False)), iadeler):
            satirli[int(r.iade_id)] += _d(r.tutar)

    kanal_fatura: dict[tuple[int, str], Decimal] = defaultdict(Decimal)
    for r in kayitlar:
        o = ozetler[int(r.kaynak_fatura_id)]
        o["para_iadesi"] += _d(r.tutar)
        if r.kaynak_kanal_anahtari:
            kanal_fatura[(int(r.kaynak_fatura_id), r.kaynak_kanal_anahtari)] += _d(r.tutar)
        else:
            o["_kanalsiz"] = o.get("_kanalsiz", Decimal("0")) + _d(r.tutar)
        o["onceki_iadeler"].append({
            "iade_no": r.iade_no, "belge_no": r.belge_no, "tarih": r.tarih, "tutar": _kurus(_d(r.tutar)),
            "yontem": r.yontem, "hesap": r.hesap_adi, "kaynak_referans": r.kaynak_referans or ""})
    for i in iadeler.values():
        eski = _kurus(_d(i.iade_odeme_tutari) - satirli[int(i.id)])
        if _iptal_mi(i.durum) or eski <= TOLERANS:
            continue
        hedefler = {satir_fatura.get(int(s.kaynak_fatura_satiri_id or 0)) for s in i.satirlar} - {None}
        if i.kaynak_fatura_id in ozetler:
            hedefler.add(int(i.kaynak_fatura_id))
        for fid in hedefler:
            o = ozetler[fid]
            o["para_iadesi"] += eski
            esler = [kn for od in o["odemeler"] for kn in od["kanallar"]
                     if kn["hesap"] and kn["hesap"] == (i.iade_odeme_hesabi or "")]
            if len(esler) == 1:
                kanal_fatura[(fid, esler[0]["anahtar"])] += eski
            else:
                o["notlar"].append(f"{i.iade_no}: {eski} eski iade ödemesinin kaynak ödemesi kayıtlı değil; "
                                   "kalan tutardan düşüldü.")
            o["onceki_iadeler"].append({
                "iade_no": i.iade_no, "belge_no": i.iade_no, "tarih": i.iade_tarihi, "tutar": eski,
                "yontem": "", "hesap": i.iade_odeme_hesabi or "", "kaynak_referans": "kaynak ödeme kaydı yok"})

    for fid, o in ozetler.items():
        for od in o["odemeler"]:
            if od["tur"] != "PARA":
                continue
            for kn in od["kanallar"]:
                kn["iade_edilen"] = _kurus(kanal_fatura[(fid, kn["anahtar"])])
                od["iade_edilen"] += kn["iade_edilen"]
                # Aynı ödeme başka faturaları da kapatmışsa kanalın kendi toplamı da aşılmaz
                kn["kalan"] = max(Decimal("0"), _kurus(min(
                    kn["tutar"] - kn["iade_edilen"],
                    kn["kaynak_toplam"] - max(kanal_toplam[kn["anahtar"]], kn["iade_edilen"]))))
            od["kalan"] = max(Decimal("0"), _kurus(od["tutar"] - od["iade_edilen"]))
            for kn in od["kanallar"]:
                kn["kalan"] = min(kn["kalan"], od["kalan"])
        kanalsiz = o.pop("_kanalsiz", Decimal("0"))
        o["bilinmeyen_kalan"] = max(Decimal("0"), _kurus(o["bilinmeyen"] - kanalsiz))
        o["kalan_para"] = max(Decimal("0"), _kurus(
            o["para_odenen"] + o["bilinmeyen"] - o["para_iadesi"]))
        o["para_iadesi"] = _kurus(o["para_iadesi"])
        for alan in ("odenen", "bilinmeyen", "iade_mahsubu", "para_odenen"):
            o[alan] = _kurus(o[alan])


def odeme_kaynaklari_oturum(session, fatura_idler: Iterable[int]) -> dict[int, dict[str, Any]]:
    """Fatura kimliği → ödeme özeti: kanallar, açık kısım, önceki para iadeleri ve kalan."""
    from database.models.satis_faturasi import SatisFaturasi

    idler = sorted({int(i) for i in fatura_idler if i})
    if not idler:
        return {}
    session.flush()
    faturalar = _hepsi(session, lambda p: select(SatisFaturasi).options(
        selectinload(SatisFaturasi.satirlar), selectinload(SatisFaturasi.tahsilatlar)
    ).where(SatisFaturasi.id.in_(p)), idler)
    kaynaklar = _Kaynaklar(session, faturalar)
    ozetler = {int(f.id): _ozet(kaynaklar, f) for f in faturalar}
    _onceki_iadeleri_isle(session, ozetler, faturalar)
    return ozetler


def odeme_kaynaklari(fatura_idler: Iterable[int]) -> dict[int, dict[str, Any]]:
    with get_session() as session:
        return odeme_kaynaklari_oturum(session, fatura_idler)
