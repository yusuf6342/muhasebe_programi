"""Tahsilat ve ödeme makbuzlarının ortak okuma, kayıt ve kalıcı silme katmanı.

Liste salt okunurdur. Makbuzlar, eski cari tahsilat/ödemeleri, fatura içi ödemeler,
havaleler, POS ve firma kartı ödemeleri kendi kaynak tablolarından okunur; her gerçek
ödeme bir kez yer alır. Kimlik firma + kaynak türü + kaynak kimliğidir.
Yeni kayıt mevcut makbuz servisiyle, silme her kaynağın kendi servisiyle yapılır.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import inspect, select

from database import kasa_evrak_service as ks
from database.database import get_session
from database.models.cari import Cari, CariIslem, CariKapatma, SatisHareketi
from database.models.finans import (
    CariVirmanMakbuzu, FinansHareketi, FinansHesabi, KasaMakbuzu, KasaMakbuzSatiri,
    KrediKartiOdeme, KrediKartiTanimi, PosValorKaydi, SatisFaturaMakbuzBagi,
)

D, K = ks.D, ks.K
SIFIR = Decimal("0")
SAYFA = 300

YONTEMLER = {
    "TAHSILAT": {"KASA": "NAKİT / KASA", "HAVALE": "GELEN HAVALE", "KART": "KREDİ KARTIYLA TAHSİLAT"},
    "ODEME": {"KASA": "NAKİT ÖDEME — KASA", "HAVALE": "BANKA HAVALESİ / EFT / FAST — GÖNDERİLEN",
              "KART": "KREDİ KARTIYLA ÖDEME — FİRMA KARTI"},
}
VIRMAN_YONTEMI = "CARİ VİRMAN"
KK_CEKIM_YONTEMI = "MÜŞTERİDEN TEDARİKÇİYE KREDİ KARTI İLE ÖDEME"

FINANS_TURLERI = {
    "TAHSILAT": ("TAHSİLAT MAKBUZU", "CARİ TAHSİLAT", "FATURA TAHSİLATI", "ALIŞ İADE TAHSİLATI",
                 "ALINAN HAVALE", "POS TAHSİLAT"),
    "ODEME": ("ÖDEME MAKBUZU", "CARİ ÖDEME", "FATURA ÖDEMESİ", "SATIŞ İADE ÖDEMESİ", "GÖNDERİLEN HAVALE"),
}
HAVALE_TURLERI = ("ALINAN HAVALE", "GÖNDERİLEN HAVALE")
CARI_TURLERI = {
    "TAHSILAT": ("Tahsilat", "Alınan Havale", "Kredi Kartı Tahsilat", "Kredi Kartı ile Tahsilat"),
    "ODEME": ("Ödeme", "Gönderilen Havale", "Kredi Kartı ile Ödeme"),
}
KAYNAK_ADLARI = {
    "makbuz": "Makbuz", "virman": "Cari virman makbuzu", "kk_cekimi": "KK çekim fişi",
    "kk_odeme": "Firma kartı ödemesi", "pos": "POS tahsilatı", "finans": "Kasa/banka hareketi",
    "cari": "Cari hareket",
}
ONEK = {"makbuz": "", "virman": "V", "kk_odeme": "O:", "pos": "P:", "finans": "F:", "cari": "C:"}

_kilit = threading.RLock()
_silinenler: dict[str, dict] = {}


def _iptal(durum) -> bool:
    return (durum or "").strip().upper() in ("IPTAL", "İPTAL")


def _parca(degerler, n=800):
    degerler = list(degerler)
    for i in range(0, len(degerler), n):
        yield degerler[i:i + n]


def _tarih_kosulu(q, kolon, bas, bit):
    if bas:
        q = q.where(kolon >= bas)
    if bit:
        q = q.where(kolon <= bit)
    return q


def _motor():
    with get_session() as s:
        return s.get_bind()


def _hesap_turu(h) -> str:
    if h is None:
        return ""
    alt = (h.alt_hesap_turu or "").upper()
    tur = (h.hesap_turu or "").upper()
    if alt in ("POS", "KREDI_KARTI") or tur == "KREDİ KARTI":
        return "KART"
    return "KASA" if tur == "KASA" else "HAVALE"


def _yontem(tur, h, metin="") -> str:
    from database.finans_service import _makbuz_sekil_turu

    return YONTEMLER[tur].get(_hesap_turu(h) or _makbuz_sekil_turu(metin) or "", metin or "—")


def _cari_yazi(c) -> str:
    return f"{c.cari_kodu} - {c.unvan}" if c is not None else "—"


def _ozet_hesap(adlar) -> str:
    adlar = [a for a in adlar if a]
    tekil = list(dict.fromkeys(adlar))
    if not tekil:
        return "—"
    if len(adlar) > 1:
        return f"{tekil[0]} (+{len(adlar) - 1})" if len(tekil) == 1 else f"Çoklu ({len(adlar)})"
    return tekil[0]


class _Faturalar:
    """Belge no + cari → (tür, kimlik, no). Yalnız istenen numaralar okunur."""

    def __init__(self, s, tablolar):
        self.s, self.tablolar = s, tablolar
        self.harita: dict[tuple, list] = defaultdict(list)
        self.kimlik: dict[tuple, tuple] = {}
        self.okunan: set[str] = set()

    def _modeller(self):
        for kt in ("satis", "alis", "hizmet", "satis_iade", "alis_iade"):
            m = ks._fatura_model(kt)
            if m.__tablename__ in self.tablolar:
                yield kt, m, (m.iade_no if kt.endswith("iade") else m.fatura_no)

    def _ekle(self, kt, fid, no, cid):
        kayit = (kt, int(fid), no)
        if kayit not in self.harita[(no, cid)]:
            self.harita[(no, cid)].append(kayit)
        self.kimlik[(kt, int(fid))] = (kayit, cid)

    def yukle(self, nolar):
        yeni = {n for n in nolar if n and n not in self.okunan}
        self.okunan |= yeni
        if not yeni:
            return
        for kt, m, kol in self._modeller():
            for p in _parca(sorted(yeni)):
                q = select(m.id, kol, m.cari_id).where(kol.in_(p))
                if hasattr(m, "is_deleted"):
                    q = q.where(m.is_deleted.is_(False))
                for fid, no, cid in self.s.execute(q):
                    self._ekle(kt, fid, no, cid)

    def kimlikle(self, kt, fid):
        anahtar = (kt, int(fid))
        if anahtar not in self.kimlik:
            m = ks._fatura_model(kt)
            if m.__tablename__ not in self.tablolar:
                return None
            kol = m.iade_no if kt.endswith("iade") else m.fatura_no
            q = select(m.id, kol, m.cari_id).where(m.id == int(fid))
            if hasattr(m, "is_deleted"):
                q = q.where(m.is_deleted.is_(False))
            r = self.s.execute(q).first()
            if r is None:
                return None
            self._ekle(kt, *r)
        return self.kimlik[anahtar][0]

    def bul(self, no, cid=None, turler=None):
        if cid is not None:
            adaylar = list(self.harita.get((no, cid), []))
        else:
            adaylar = self._no_ile(no)
        if turler:
            adaylar = [k for k in adaylar if k[0] in turler]
        return adaylar[0] if len(adaylar) == 1 else None

    def _no_ile(self, no):
        if getattr(self, "_dizin_boyu", -1) != len(self.kimlik):
            self._dizin = defaultdict(list)
            for k, cid in self.kimlik.values():
                self._dizin[k[2]].append(k)
            self._dizin_boyu = len(self.kimlik)
        return list(self._dizin.get(no, []))

    def cari(self, kayit):
        return self.kimlik[(kayit[0], kayit[1])][1]


def _kayit(kaynak, kid, tur, no, tarih, tutar, **ek) -> dict:
    r = {
        "kaynak": kaynak, "id": int(kid), "tur": tur, "belge_no": no or "", "makbuz_no": "",
        "tarih": tarih, "saat": None, "tutar": D(tutar), "para_birimi": "TRY", "kur": Decimal("1"),
        "tl": D(tutar), "iptal": False, "cari_id": None, "cari": "—", "yontem": "—", "yontemler": (),
        "hesap": "—", "hesaplar": (), "sube_id": None, "aciklama": "", "faturalar": [],
        "kapama_nolar": (no,), "arama_ek": "", "hareket_id": None, "finans_turu": "",
        "satirlar": [], "bag_hatasi": "",
    }
    r.update(ek)
    r["iid"] = f"K{no}" if kaynak == "kk_cekimi" else f"{ONEK[kaynak]}{int(kid)}"
    return r


def _finans_tutar(h):
    pb = ks._pb(h)
    tutar = D(h.tutar)
    if pb == "TRY":
        return {"para_birimi": "TRY", "kur": Decimal("1"), "tl": tutar}
    kur = D(h.kur) if h.kur else None
    tl = D(h.tl_karsiligi) if h.tl_karsiligi else (K(tutar * kur) if kur else None)
    return {"para_birimi": pb, "kur": kur, "tl": tl}


def _fatura_adaylari(no, ftur):
    if ftur == "FATURA TAHSİLATI" or ftur == "POS TAHSİLAT":
        return [no], ("satis", "hizmet")
    if ftur == "FATURA ÖDEMESİ":
        if no.startswith("FZO-"):
            return list(dict.fromkeys((no[4:], re.sub(r"-\d+$", "", no[4:])))), ("hizmet", "alis")
        return [no], ("alis", "hizmet")
    if ftur == "SATIŞ İADE ÖDEMESİ":
        return [no], ("satis_iade",)
    if ftur == "ALIŞ İADE TAHSİLATI":
        return [re.sub(r"-T\d+$", "", no)], ("alis_iade",)
    return [], ()


_EVO_CARI = re.compile(r"^EVB-(BNC|TH|THS|ODM|KK|AH|OD|EX)-(\d+)$", re.IGNORECASE)


def _evo_esleri(no) -> tuple:
    """Aktarımda aynı kaynak kimliğiyle yazılmış kasa/banka belgesi adayları."""
    m = _EVO_CARI.match((no or "").strip())
    if not m:
        return ()
    return (f"EVB-BN-{m[2]}",) if m[1].upper() == "BNC" else (f"EVB-KS-{m[2]}", f"EVB-BN-{m[2]}")


def _evo_es(c, adaylar):
    tutar = K(D(c.borc) + D(c.alacak))
    uyan = [h for h in adaylar if K(h.tutar) == tutar and h.tarih == c.tarih]
    return uyan[0] if len(uyan) == 1 else None


def _topla(s, turler, bas=None, bit=None) -> list[dict]:
    from database.models.kk_cekimi import KkCekimi
    from database.models.satis_iade_faturasi import SatisIadeOdemesi

    tablolar = set(inspect(s.connection()).get_table_names())
    hesaplar = {h.id: h for h in s.scalars(select(FinansHesabi))}
    hesap_ad = {h.hesap_adi: h for h in hesaplar.values()}
    fat = _Faturalar(s, tablolar)
    kayitlar: list[dict] = []

    def had(i):
        h = hesaplar.get(i)
        return h.hesap_adi if h is not None else ""

    # --- Makbuzlar
    makbuzlar = list(s.scalars(_tarih_kosulu(
        select(KasaMakbuzu).where(KasaMakbuzu.makbuz_turu.in_(turler)), KasaMakbuzu.tarih, bas, bit)))
    satirlar = defaultdict(list)
    for p in _parca([m.id for m in makbuzlar]):
        for x in s.scalars(select(KasaMakbuzSatiri).where(KasaMakbuzSatiri.makbuz_id.in_(p))
                           .order_by(KasaMakbuzSatiri.sira_no, KasaMakbuzSatiri.id)):
            satirlar[x.makbuz_id].append(x)
    baglar = {}
    if SatisFaturaMakbuzBagi.__tablename__ in tablolar:
        for p in _parca([m.id for m in makbuzlar]):
            for b in s.scalars(select(SatisFaturaMakbuzBagi).where(SatisFaturaMakbuzBagi.makbuz_id.in_(p))):
                baglar[b.makbuz_id] = b
    fat.yukle({b.fatura_no for b in baglar.values()})
    for m in makbuzlar:
        xs = satirlar.get(m.id, [])
        yontemler = tuple(dict.fromkeys((x.odeme_sekli or "").strip() for x in xs if (x.odeme_sekli or "").strip()))
        adlar = [had(x.finans_hesap_id) for x in xs] or [had(m.finans_hesap_id)]
        r = _kayit("makbuz", m.id, m.makbuz_turu, m.belge_no, m.tarih, m.tutar,
                   makbuz_no=m.makbuz_no or "", saat=m.islem_saati, iptal=_iptal(m.durum), cari_id=m.cari_id,
                   yontem=", ".join(yontemler) or "—", yontemler=yontemler, hesap=_ozet_hesap(adlar),
                   hesaplar=tuple(dict.fromkeys(a for a in adlar if a)), sube_id=m.sube_id,
                   aciklama=m.aciklama or "",
                   satirlar=[{"yontem": x.odeme_sekli, "hesap": had(x.finans_hesap_id), "tutar": D(x.tutar),
                              "tarih": x.tarih or m.tarih} for x in xs])
        b = baglar.get(m.id)
        if b is not None:
            f = fat.kimlikle("satis", b.fatura_id)
            if f is None:
                r["bag_hatasi"] = f"Bağlı satış faturası {b.fatura_no} (kimlik {b.fatura_id}) bulunamadı."
            else:
                r["faturalar"].append(f)
        kayitlar.append(r)

    # Sahipli belge numaraları (tarih filtresinden bağımsız: yansıma ikinci kez listelenmesin)
    sahip = set(s.scalars(select(KasaMakbuzu.belge_no)))
    bagli_pos, bagli_kk = set(), set()
    for pid, kid in s.execute(select(KasaMakbuzSatiri.pos_valor_id, KasaMakbuzSatiri.kk_odeme_id)):
        if pid:
            bagli_pos.add(int(pid))
        if kid:
            bagli_kk.add(int(kid))

    # --- Cari virman ve KK çekimi (mevcut kural: tahsilat listesinde)
    if CariVirmanMakbuzu.__tablename__ in tablolar:
        for a, b, c in s.execute(select(CariVirmanMakbuzu.belge_no, CariVirmanMakbuzu.tahsilat_belge_no,
                                        CariVirmanMakbuzu.odeme_belge_no)):
            sahip.update((a, b, c))
        if "TAHSILAT" in turler:
            for v in s.scalars(_tarih_kosulu(select(CariVirmanMakbuzu), CariVirmanMakbuzu.tarih, bas, bit)):
                kayitlar.append(_kayit(
                    "virman", v.id, "TAHSILAT", v.belge_no, v.tarih, v.tutar, makbuz_no=v.makbuz_no or "",
                    iptal=_iptal(v.durum), cari_id=v.musteri_id, hedef_id=v.tedarikci_id,
                    yontem=VIRMAN_YONTEMI, yontemler=(VIRMAN_YONTEMI,), sube_id=v.sube_id,
                    aciklama=v.aciklama or "", kapama_nolar=(v.tahsilat_belge_no, v.odeme_belge_no),
                    arama_ek=f"{v.tahsilat_belge_no} {v.odeme_belge_no} cari virman"))
    if KkCekimi.__tablename__ in tablolar:
        sahip.update(s.scalars(select(KkCekimi.belge_no)))
        if "TAHSILAT" in turler:
            for k in s.scalars(_tarih_kosulu(select(KkCekimi), KkCekimi.tarih, bas, bit)):
                taksit = int(k.taksit_sayisi or 1)
                kayitlar.append(_kayit(
                    "kk_cekimi", k.id, "TAHSILAT", k.belge_no, k.tarih, k.tutar, iptal=_iptal(k.durum),
                    cari_id=k.musteri_id, hedef_id=k.tedarikci_id, yontem=KK_CEKIM_YONTEMI,
                    yontemler=(KK_CEKIM_YONTEMI,), aciklama=k.aciklama or "", arama_ek=KK_CEKIM_YONTEMI,
                    ek_hesap=f" · {k.banka} / {'tek çekim' if taksit == 1 else f'{taksit} taksit'}"))

    # --- Firma kartı ödemeleri
    kart_sahip = set()
    if KrediKartiOdeme.__tablename__ in tablolar:
        kartlar = {i: a for i, a in s.execute(select(KrediKartiTanimi.id, KrediKartiTanimi.kart_adi))}
        for ko in s.scalars(select(KrediKartiOdeme)):
            kaynak = (ko.kaynak_turu or "CARI").upper()
            if ko.id in bagli_kk or ko.belge_no in sahip:
                kart_sahip.add(ko.belge_no)
                continue
            if kaynak == "GIDER":
                kart_sahip.add(ko.belge_no)  # Gider fişine bağlı kart ödemesi gider ekranında izlenir.
            if kaynak != "CARI" or (ko.cekim_turu or "").upper() == "IADE":
                continue
            kart_sahip.add(ko.belge_no)
            if "ODEME" not in turler or (bas and ko.tarih < bas) or (bit and ko.tarih > bit):
                continue
            y = YONTEMLER["ODEME"]["KART"]
            ad = kartlar.get(ko.kredi_karti_id, "")
            r = _kayit("kk_odeme", ko.id, "ODEME", ko.belge_no, ko.tarih, ko.tutar, iptal=_iptal(ko.durum),
                       cari_id=ko.cari_id, yontem=y, yontemler=(y,), hesap=ad or "—",
                       hesaplar=(ad,) if ad else (), aciklama=ko.aciklama or "")
            if ko.kaynak_fatura_id:
                kt = "hizmet" if (ko.kaynak_fatura_turu or "").upper().startswith(("HIZMET", "GIDER", "GELIR")) else "alis"
                f = fat.kimlikle(kt, ko.kaynak_fatura_id)
                if f is None:
                    r["bag_hatasi"] = f"Bağlı fatura (kimlik {ko.kaynak_fatura_id}) bulunamadı."
                else:
                    r["faturalar"].append(f)
            kayitlar.append(r)

    # --- POS tahsilatları
    pos_sahip = set()
    poslar = []
    for pv in s.scalars(select(PosValorKaydi)):
        if pv.id in bagli_pos or pv.belge_no in sahip:
            pos_sahip.add(pv.belge_no)
            continue
        if (pv.durum or "").upper() == "GECMIS_KAPANDI":
            continue
        pos_sahip.add(pv.belge_no)
        if "TAHSILAT" in turler and not ((bas and pv.tahsilat_tarihi < bas) or (bit and pv.tahsilat_tarihi > bit)):
            poslar.append(pv)
    fat.yukle({p.belge_no for p in poslar})
    for pv in poslar:
        y = YONTEMLER["TAHSILAT"]["KART"]
        ad = had(pv.pos_hesap_id)
        f = fat.bul(pv.belge_no, pv.cari_id, ("satis", "hizmet"))
        kayitlar.append(_kayit(
            "pos", pv.id, "TAHSILAT", pv.belge_no, pv.tahsilat_tarihi, pv.brut_tutar, saat=pv.islem_saati,
            iptal=_iptal(pv.durum), cari_id=pv.cari_id, yontem=y, yontemler=(y,), hesap=ad or "—",
            hesaplar=(ad,) if ad else (), faturalar=[f] if f else [],
            kapama_nolar=() if f else (pv.belge_no,)))

    sahip |= kart_sahip

    # --- Finans hareketleri ve cari hareketler
    for tur in turler:
        hareketler = [h for h in s.scalars(_tarih_kosulu(
            select(FinansHareketi).where(FinansHareketi.hareket_turu.in_(FINANS_TURLERI[tur])),
            FinansHareketi.tarih, bas, bit))
            if h.belge_no not in sahip and not (h.hareket_turu == "POS TAHSİLAT" and h.belge_no in pos_sahip)]
        cari_liste = [c for c in s.scalars(_tarih_kosulu(
            select(CariIslem).where(CariIslem.islem_turu.in_(CARI_TURLERI[tur])), CariIslem.tarih, bas, bit))
            if c.belge_no not in sahip and c.belge_no not in pos_sahip]
        cari_no = defaultdict(list)
        for c in cari_liste:
            cari_no[c.belge_no].append(c)
        eksik = {h.belge_no for h in hareketler if h.belge_no not in cari_no}
        for p in _parca(sorted(eksik)):
            for c in s.scalars(select(CariIslem).where(CariIslem.belge_no.in_(p))):
                cari_no[c.belge_no].append(c)

        iade_odeme = {}
        if tur == "ODEME" and SatisIadeOdemesi.__tablename__ in tablolar:
            iade_odeme = dict(s.execute(select(SatisIadeOdemesi.belge_no, SatisIadeOdemesi.iade_id)).all())
        fat.yukle({a for h in hareketler for a in _fatura_adaylari(h.belge_no or "", h.hareket_turu)[0]})

        evo_es = {}
        evo_aday = defaultdict(list)
        for p in _parca(sorted({e for c in cari_liste for e in _evo_esleri(c.belge_no)})):
            for h in s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no.in_(p))):
                evo_aday[h.belge_no].append(h)
        for c in cari_liste:
            es = _evo_es(c, [h for e in _evo_esleri(c.belge_no) for h in evo_aday.get(e, ())])
            if es is not None:
                evo_es[c.id] = es
        es_idler = {h.id for h in evo_es.values()}
        hareketler = [h for h in hareketler if h.id not in es_idler]

        for h in hareketler:
            no, ftur = h.belge_no or "", h.hareket_turu
            cs = cari_no.get(no, [])
            hesap = hesaplar.get(h.hesap_id)
            y = _yontem(tur, hesap, h.aciklama or "")
            ad = had(h.hesap_id)
            r = _kayit("finans", h.id, tur, no, h.tarih, h.tutar, yontem=y, yontemler=(y,), hesap=ad or "—",
                       hesaplar=(ad,) if ad else (), sube_id=h.sube_id, aciklama=h.aciklama or "",
                       hareket_id=int(h.id), finans_turu=ftur, **_finans_tutar(h))
            adaylar, fturler = _fatura_adaylari(no, ftur)
            if adaylar:
                f = fat.kimlikle("satis_iade", iade_odeme[no]) if no in iade_odeme else None
                for a in adaylar:
                    if f is None:
                        f = fat.bul(a, None, fturler)
                r["kapama_nolar"] = ()
                if f is None:
                    r["bag_hatasi"] = f"{no} için tek bir kaynak fatura doğrulanamadı."
                else:
                    r["faturalar"] = [f]
                    r["cari_id"] = fat.cari(f)
            elif cs:
                c = cs[0]
                r.update(cari_id=c.cari_id, saat=c.islem_saati, aciklama=c.aciklama or h.aciklama or "")
                if len(cs) > 1:
                    r["bag_hatasi"] = f"{no} için birden fazla cari hareket var."
            elif ftur in HAVALE_TURLERI:
                continue  # Carisiz havale tahsilat/ödeme makbuzu değildir.
            kayitlar.append(r)

        # Finans hareketi olmayan veya genel banka hareketiyle eşleşen cari ödemeler
        listelenen = {h.belge_no for h in hareketler}
        kalan = [c for c in cari_liste if c.belge_no not in listelenen]
        diger = defaultdict(list)
        for p in _parca(sorted({c.belge_no for c in kalan})):
            for h in s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no.in_(p))):
                diger[h.belge_no].append(h)
        fzo = [c for c in kalan if (c.belge_no or "").startswith("FZO-")]
        if fzo:
            fat.yukle({a for c in fzo for a in _fatura_adaylari(c.belge_no, "FATURA ÖDEMESİ")[0]})
            ana = {}
            for c in fzo:
                for a in _fatura_adaylari(c.belge_no, "FATURA ÖDEMESİ")[0]:
                    f = fat.bul(a, c.cari_id, ("alis", "hizmet"))
                    if f:
                        ana[c.belge_no] = f
                        break
            var = set()
            for p in _parca(sorted({f[2] for f in ana.values()})):
                var.update(s.scalars(select(FinansHareketi.belge_no).where(
                    FinansHareketi.belge_no.in_(p), FinansHareketi.hareket_turu == "FATURA ÖDEMESİ")))
            kalan = [c for c in kalan if not (c.belge_no in ana and ana[c.belge_no][2] in var)]
        for c in kalan:
            tl = D(c.borc) + D(c.alacak)
            if tl <= 0:
                continue
            hs = diger.get(c.belge_no, [])
            es = evo_es.get(c.id)
            if es is not None and not hs:
                hs = [es]
            elif any(h.hareket_turu in FINANS_TURLERI[tur] or h.hareket_turu in ks.TRANSFER_TURU for h in hs):
                continue
            h = hs[0] if len(hs) == 1 else None
            hesap = hesaplar.get(h.hesap_id) if h is not None else hesap_ad.get(c.hesap_adi or "")
            y = _yontem(tur, hesap, c.islem_turu if c.islem_turu not in ("Tahsilat", "Ödeme")
                        else (c.hesap_adi or ""))
            ad = (had(h.hesap_id) if h is not None else c.hesap_adi) or ""
            pb = ks._pb(c)
            doviz = D(c.doviz_borc) + D(c.doviz_alacak)
            para = {"para_birimi": "TRY", "kur": Decimal("1"), "tl": tl}
            tutar = tl
            if pb != "TRY" and doviz > 0:
                tutar, para = doviz, {"para_birimi": pb, "kur": D(c.kur) or None, "tl": tl}
            kayitlar.append(_kayit(
                "cari", c.id, tur, c.belge_no, c.tarih, tutar, saat=c.islem_saati, cari_id=c.cari_id,
                yontem=y, yontemler=(y,), hesap=ad or "—", hesaplar=(ad,) if ad else (),
                sube_id=h.sube_id if h is not None else None, aciklama=c.aciklama or "",
                hareket_id=int(h.id) if h is not None else None,
                finans_turu=h.hareket_turu if h is not None else "",
                evo_es=es.belge_no if es is not None else "",
                arama_ek=es.belge_no if es is not None else "", **para))

    # --- Kapama paylarından bağlı faturalar
    kapamalar = defaultdict(list)
    if CariKapatma.__tablename__ in tablolar:
        nolar = sorted({n for r in kayitlar if not r["iptal"] for n in r["kapama_nolar"] if n})
        for p in _parca(nolar):
            for kaynak, hedef, cid in s.execute(select(
                    CariKapatma.kaynak_belge_no, CariKapatma.hedef_belge_no, CariKapatma.cari_id).where(
                    CariKapatma.kaynak_belge_no.in_(p), CariKapatma.iptal.is_(False)).order_by(CariKapatma.id)):
                kapamalar[kaynak].append((hedef, cid))
        fat.yukle({h for v in kapamalar.values() for h, _ in v})
    for r in kayitlar:
        for n in r["kapama_nolar"]:
            for hedef, cid in kapamalar.get(n, ()):
                if cid not in (r["cari_id"], r.get("hedef_id")):
                    continue
                f = fat.bul(hedef, cid)
                if f and f not in r["faturalar"]:
                    r["faturalar"].append(f)

    # --- Cariler
    idler = {r["cari_id"] for r in kayitlar if r["cari_id"]} | {r["hedef_id"] for r in kayitlar if r.get("hedef_id")}
    cariler = {}
    for p in _parca(sorted(idler)):
        for c in s.execute(select(Cari.id, Cari.cari_kodu, Cari.unvan).where(Cari.id.in_(p))):
            cariler[c.id] = c
    for r in kayitlar:
        r["cari"] = _cari_yazi(cariler.get(r["cari_id"]))
        if "hedef_id" in r:
            r["hesap"] = f"→ {_cari_yazi(cariler.get(r['hedef_id']))}{r.get('ek_hesap', '')}"
            r["arama_ek"] += " " + r["hesap"]
        r["fatura_yazi"] = ", ".join(f[2] for f in r["faturalar"]) or ("Bağ doğrulanamadı" if r["bag_hatasi"] else "")
    return kayitlar


def _saatleri_doldur(s, kayitlar):
    from database.finans_zaman_service import hareket_zamanlari
    from database.islem_saati import cari_belge_saatleri, saat_sec
    from database.tahsilat_saati import belge_saatleri

    normal = [r for r in kayitlar if r["kaynak"] in ("makbuz", "kk_odeme", "cari", "pos") and not r["saat"]]
    ozel = [r for r in kayitlar if r["kaynak"] in ("virman", "kk_cekimi")]
    for grup, fn in ((normal, belge_saatleri), (ozel, cari_belge_saatleri)):
        for p in _parca(grup, 500):
            saat = fn(s, [r["belge_no"] for r in p])
            for r in p:
                r["saat"] = saat.get(r["belge_no"].strip())
    fin = [r for r in kayitlar if r["hareket_id"] and r["kaynak"] in ("finans", "cari")]
    for p in _parca(fin, 500):
        hs = list(s.scalars(select(FinansHareketi).where(FinansHareketi.id.in_([r["hareket_id"] for r in p]))))
        z = hareket_zamanlari(s, hs)
        for r in p:
            r["saat"] = (z.get(r["hareket_id"]) or {}).get("islem_saati") or r["saat"]
    for r in kayitlar:
        if r["kaynak"] == "makbuz":
            r["saat"] = saat_sec(r["saat"])


def _yontem_uyar(r, yontem) -> bool:
    from database.finans_service import _makbuz_sekil_turu

    if yontem in r["yontemler"]:
        return True
    if r["kaynak"] in ("virman", "kk_cekimi") or yontem in (VIRMAN_YONTEMI, KK_CEKIM_YONTEMI):
        return False
    hedef = _makbuz_sekil_turu(yontem)
    return bool(hedef) and any(_makbuz_sekil_turu(y) == hedef for y in r["yontemler"])


def listele(tur=None, *, arama=None, baslangic=None, bitis=None, durum=None, yontem=None,
            cari=None, hesap=None, sube_id=None, limit=SAYFA, siralama=None) -> dict:
    """Tüm eşleşen kayıtları süzer; toplamlar bütün eşleşmelerden, satırlar sayfadan gelir."""
    from database.islem_siralama import zaman_sirala
    from database.models.sube import Sube
    from database.turkce_normalize import turkce_normalize

    turler = (tur,) if tur else ("TAHSILAT", "ODEME")
    with get_session() as s:
        firma = ks.firma_kimligi(s)
        hepsi = _topla(s, turler, baslangic, bitis)
        subeler = {}
        if ks._var(s, Sube):
            subeler = dict(s.execute(select(Sube.id, Sube.sube_adi)).all())
        secenek = {
            "hesaplar": sorted({a for r in hepsi for a in r["hesaplar"]}),
            "cariler": sorted({r["cari"] for r in hepsi if r["cari_id"]}),
            "subeler": subeler,
        }
        aranan = turkce_normalize(arama or "").strip()
        cari_n = turkce_normalize(cari or "").strip()
        sonuc = []
        for r in hepsi:
            if durum and r["iptal"] != (durum == "IPTAL"):
                continue
            if yontem and not _yontem_uyar(r, yontem):
                continue
            if hesap and hesap not in r["hesaplar"]:
                continue
            if sube_id and r["sube_id"] != int(sube_id):
                continue
            if cari_n and cari_n not in turkce_normalize(r["cari"] + " " + (r["hesap"] if "hedef_id" in r else "")):
                continue
            if aranan and aranan not in turkce_normalize(" ".join(
                    (r["makbuz_no"], r["belge_no"], r["cari"], r["aciklama"], r["fatura_yazi"], r["arama_ek"]))):
                continue
            r["firma"] = firma
            sonuc.append(r)

        toplamlar: dict[str, Decimal] = {}
        tl, tl_eksik = SIFIR, 0
        for r in sonuc:
            if r["iptal"]:
                continue
            toplamlar[r["para_birimi"]] = toplamlar.get(r["para_birimi"], SIFIR) + r["tutar"]
            if r["tl"] is None:
                tl_eksik += 1
            else:
                tl += r["tl"]

        def zamana(liste, azalan=True):
            return zaman_sirala(liste, lambda r: r["tarih"], lambda r: r["saat"], lambda r: r["id"],
                                kaynak=lambda r: r["kaynak"], azalan=azalan)

        kolon, azalan = siralama or (None, True)
        if kolon and kolon not in ("tarih", "saat"):
            def anahtar(r):
                v = r.get(kolon)
                if kolon in ("tutar", "kur", "tl"):
                    return D(v) if v is not None else Decimal("-1")
                return turkce_normalize(str(v or ""))
            sonuc.sort(key=anahtar, reverse=azalan)
            sayfa = sonuc[:limit] if limit else sonuc
            _saatleri_doldur(s, sayfa)
        else:
            sonuc.sort(key=lambda r: r["tarih"], reverse=azalan)
            if limit and len(sonuc) > limit:
                sinir = sonuc[limit - 1]["tarih"]
                n = limit
                while n < len(sonuc) and sonuc[n]["tarih"] == sinir:
                    n += 1
                sayfa = sonuc[:n]
            else:
                sayfa = sonuc
            _saatleri_doldur(s, sayfa)
            sayfa = zamana(sayfa, azalan)
            if limit:
                sayfa = sayfa[:limit]
        return {"satirlar": sayfa, "adet": len(sonuc), "toplamlar": toplamlar, "tl_toplam": tl,
                "tl_eksik": tl_eksik, "secenekler": secenek, "firma": firma}


# ---------------------------------------------------------------- kimlik ve sürüm

def _model(kaynak):
    from database.models.kk_cekimi import KkCekimi

    try:
        return {"makbuz": KasaMakbuzu, "virman": CariVirmanMakbuzu, "kk_cekimi": KkCekimi,
                "kk_odeme": KrediKartiOdeme, "pos": PosValorKaydi, "finans": FinansHareketi,
                "cari": CariIslem}[kaynak]
    except KeyError:
        raise ValueError(f"Bilinmeyen kayıt kaynağı: {kaynak}. Başka evrak açılmadı.") from None


def _firma_dogrula(s, kayit):
    if kayit.get("firma") != ks.firma_kimligi(s):
        raise ValueError("Aktif firma değişti. Listeyi yenileyin.")


def _nesne(s, kayit, kilitle=False):
    m = _model(kayit["kaynak"])
    q = select(m).where(m.id == int(kayit["id"]))
    if kilitle:
        q = q.with_for_update().execution_options(populate_existing=True)
    o = s.scalar(q)
    if o is None:
        raise ValueError(f"{kayit['belge_no']} bulunamadı; silinmiş olabilir. Listeyi yenileyin.")
    if (o.belge_no or "") != kayit["belge_no"]:
        raise ValueError(f"{kayit['belge_no']} kimliği değişmiş. Başka evrak açılmadı; listeyi yenileyin.")
    return o


def _surum(s, kayit, o) -> str:
    veri = {"o": ks._satir(o)}
    no = o.belge_no
    if kayit["kaynak"] == "makbuz":
        veri["s"] = [ks._satir(x) for x in s.scalars(select(KasaMakbuzSatiri).where(
            KasaMakbuzSatiri.makbuz_id == o.id).order_by(KasaMakbuzSatiri.id))]
    veri["f"] = [ks._satir(x) for x in s.scalars(select(FinansHareketi).where(
        FinansHareketi.belge_no.in_((no, *_evo_esleri(no)))).order_by(FinansHareketi.id))]
    veri["c"] = [ks._satir(x) for x in s.scalars(select(CariIslem).where(
        CariIslem.belge_no == no).order_by(CariIslem.id))]
    if ks._var(s, CariKapatma):
        veri["k"] = [(k.id, k.tutar) for k in s.scalars(select(CariKapatma).where(
            CariKapatma.kaynak_belge_no == no, CariKapatma.iptal.is_(False)).order_by(CariKapatma.id))]
    return hashlib.sha256(json.dumps(veri, sort_keys=True, default=str).encode()).hexdigest()


def dogrula(kayit: dict) -> dict:
    """Seçili satırın hâlâ aynı firmadaki aynı kayıt olduğunu doğrular."""
    with get_session() as s:
        _firma_dogrula(s, kayit)
        _nesne(s, kayit)
    return kayit


def bul(kaynak: str, kid: int) -> dict:
    with get_session() as s:
        o = s.get(_model(kaynak), int(kid))
        if o is None:
            raise ValueError(f"{KAYNAK_ADLARI.get(kaynak, kaynak)} kaydı {kid} bulunamadı.")
        tarih = o.tahsilat_tarihi if kaynak == "pos" else o.tarih
        turler = (o.makbuz_turu,) if kaynak == "makbuz" else ("TAHSILAT", "ODEME")
        for r in _topla(s, turler, tarih, tarih):
            if r["kaynak"] == kaynak and r["id"] == int(kid):
                r["firma"] = ks.firma_kimligi(s)
                return r
    raise ValueError("Bu kayıt ortak makbuz listesinde yer almıyor; kendi evrakından açın.")


def fatura_odemesini_bul(cari_islem_id, fatura_id) -> dict | None:
    """Alış faturasındaki kapama satırının gerçek ödeme kaydı (cari hareket kimliğiyle)."""
    from database.models.alis_faturasi import AlisFaturasi

    if not cari_islem_id:
        return None
    with get_session() as s:
        c = s.get(CariIslem, int(cari_islem_id))
        f = s.get(AlisFaturasi, int(fatura_id))
        if c is None or f is None or c.cari_id != f.cari_id:
            return None
        no = c.belge_no or ""
        mid = s.scalar(select(KasaMakbuzu.id).where(KasaMakbuzu.belge_no == no, KasaMakbuzu.cari_id == c.cari_id))
        if mid:
            hedef = ("makbuz", mid)
        elif s.scalar(select(KrediKartiOdeme.id).where(KrediKartiOdeme.belge_no == no)):
            return None
        elif no.startswith("FZO-"):
            ids = list(s.scalars(select(FinansHareketi.id).where(
                FinansHareketi.belge_no.in_((no, f.fatura_no)), FinansHareketi.hareket_turu == "FATURA ÖDEMESİ")))
            if len(ids) != 1:
                return None
            hedef = ("finans", ids[0])
        else:
            ids = list(s.scalars(select(FinansHareketi.id).where(
                FinansHareketi.belge_no == no, FinansHareketi.hareket_turu.in_(FINANS_TURLERI["ODEME"]))))
            if len(ids) > 1:
                return None
            hedef = ("finans", ids[0]) if ids else ("cari", c.id)
    try:
        return bul(*hedef)
    except ValueError:
        return None


# ---------------------------------------------------------------- kalıcı silme

def silme_yetkisi():
    from database.access import yazma_zorunlu

    yazma_zorunlu("finans_duzenleme", mesaj="Kalıcı silme için finans düzenleme yetkisi gerekir.")
    yazma_zorunlu("iptal", "silme", mesaj="Kalıcı silme için silme/iptal yetkisi gerekir.")


def _yol(s, kayit, o) -> dict:
    """Silme yolunu ve engeli belirler."""
    from database.finans_service import FinansService

    k, no = kayit["kaynak"], kayit["belge_no"]
    if k == "makbuz":
        pos, kk = FinansService._makbuz_bagli_kayitlar(s, o)
        for ko in kk:
            if any((t.durum or "") == "ODENDI" for t in (ko.taksitler or [])):
                raise ValueError(f"{ko.belge_no} kart taksiti ekstrede ödendi; makbuz kalıcı silinemez.")
        akt = sum(1 for p in pos if (p.durum or "").upper() == "AKTARILDI" or D(p.gercek_yatis_tutari) > 0)
        return {"yol": "makbuz", "etki": f"{akt} POS valör aktarımında yalnız bu makbuzun payı geri alınır." if akt else ""}
    if k in ("virman", "kk_cekimi"):
        return {"yol": k, "etki": "Müşteri ve tedarikçi cari hareketleri birlikte kaldırılır."}
    if k == "kk_odeme":
        if s.scalar(select(KasaMakbuzSatiri.id).where(KasaMakbuzSatiri.kk_odeme_id == o.id)):
            raise ValueError(f"{no} bir ödeme makbuzuna bağlı; makbuz üzerinden silin.")
        if any((t.durum or "") == "ODENDI" for t in (o.taksitler or [])):
            raise ValueError(f"{no} kart taksiti ekstrede ödendi; kalıcı silinemez.")
        return {"yol": k, "etki": ""}
    if k == "pos":
        if kayit["faturalar"]:
            raise ValueError(f"{no} POS tahsilatı kaynak faturaya bağlı. Kaynak Faturayı Aç ile faturadan kaldırın.")
        return {"yol": k, "etki": ""}
    if kayit.get("bag_hatasi"):
        raise ValueError(kayit["bag_hatasi"] + " İşlem yapılmadı.")
    hid = kayit.get("hareket_id")
    if k == "cari" and no.upper().startswith("EVB-BNC-"):
        es = list(s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no.in_(_evo_esleri(no)))))
        if len(es) > 1 or (es and _evo_es(o, es) is None) or len(list(s.scalars(
                select(CariIslem.id).where(CariIslem.belge_no == no)))) != 1:
            raise ValueError(f"{no} ile eş banka hareketinin tarih/tutarı uyuşmuyor; Banka Hareketleri ekranından inceleyin.")
        return {"yol": "evo", "etki": "Aktarım kaydı ve eş banka hareketi birlikte kaldırılır; yeniden aktarılmaz."}
    if k == "cari" and kayit.get("evo_es"):
        raise ValueError(f"{no} aktarım kaydı {kayit['evo_es']} kasa/banka hareketiyle eşleşiyor. "
                         "İki bacağı birlikte silen doğrulanmış bir yol olmadığı için silinmedi.")
    if k == "finans" and o.hareket_turu in HAVALE_TURLERI and not no.upper().startswith("EVB-"):
        if len(list(s.scalars(select(FinansHareketi.id).where(FinansHareketi.belge_no == no)))) != 1:
            raise ValueError(f"{no} havalesi birden fazla banka hareketi içeriyor; banka evrakından silin.")
        return {"yol": "havale", "etki": ""}
    if hid:
        d = ks.coz(s, int(hid))
        if d["tur"] == "eksik":
            raise ValueError(d["hata"])
        if d["tur"] not in ("fatura", "iade", "cari", "aktarim"):
            raise ValueError(f"{no} ({d['hareket_turu']}) kaydının kaynağı bu listeden doğrulanamadı; "
                             "kaynak evrakından silin.")
        if k == "cari" and (d["tur"] != "cari" or d["kaynak_id"] != int(o.id)):
            raise ValueError(f"{no} cari hareketi ile banka hareketi eşleşmiyor; işlem yapılmadı.")
        if k == "finans" and d["tur"] in ("fatura", "iade"):
            if [(f[0], f[1]) for f in kayit["faturalar"]] != [(d["kaynak_tur"], d["kaynak_id"])]:
                raise ValueError(f"{no} kaynak faturası değişmiş; listeyi yenileyin.")
        ks._kilitler(s, d)
        return {"yol": "evrak", "evrak": d, "etki": ""}
    from database.finans_evrak_kimligi import EVRAK_CARI_ODEME, EVRAK_CARI_TAHSILAT, cari_islem_kimligi

    if any(cari_islem_kimligi(s, e, o.id) is not None for e in (EVRAK_CARI_TAHSILAT, EVRAK_CARI_ODEME)):
        return {"yol": "cari", "etki": "Bu kaydın kasa/banka hareketi yok; yalnız cari etkisi kaldırılır."}
    raise ValueError(f"{no} kaydına bağlı doğrulanmış kasa/banka hareketi veya evrak kimliği yok "
                     "(aktarım ya da eski kayıt). Kaynak belirsiz olduğu için silinmedi.")


def silme_ozeti(kayit: dict) -> dict:
    silme_yetkisi()
    with get_session() as s:
        _firma_dogrula(s, kayit)
        o = _nesne(s, kayit)
        yol = _yol(s, kayit, o)
        surum = _surum(s, kayit, o)
    return {**kayit, **yol, "surum": surum}


def _iz(s, kayit, o, neden):
    from database.deleted_record_service import AuditDeleteService

    AuditDeleteService.log_cancel_snapshot(
        f"ortak_makbuz_{kayit['kaynak']}", str(kayit["id"]), reason=neden,
        note=f"{KAYNAK_ADLARI[kayit['kaynak']]} kalıcı silindi",
        snapshot={"entity": json.loads(json.dumps(ks._satir(o), default=str)), "related": []},
        record_code=kayit["belge_no"], amount=kayit["tutar"], module="finans", session=s)


def _kalinti_yok(s, nolar):
    for no in nolar:
        if s.scalar(select(CariIslem.id).where(CariIslem.belge_no == no).limit(1)) or \
                s.scalar(select(FinansHareketi.id).where(FinansHareketi.belge_no == no).limit(1)):
            raise ValueError(f"{no} iptal görünüyor ancak bağlı cari/finans hareketi duruyor. "
                             "İkinci kez etki oluşmaması için silinmedi.")


def rezerve_nolar(s, desen) -> list[str]:
    """Kalıcı silinmiş belgelerin numaraları; yeniden tahsis edilmez."""
    from database.models.finans import FinansBelgeNoRezerv

    if not ks._var(s, FinansBelgeNoRezerv):
        return []
    return list(s.scalars(select(FinansBelgeNoRezerv.belge_no).where(FinansBelgeNoRezerv.belge_no.like(desen))))


def _rezerve(s, nolar, tur, neden):
    from database.gider_kart_odeme_service import _belge_no_rezerve_et

    for no in nolar:
        if no:
            _belge_no_rezerve_et(s, no, evrak_turu=tur, neden=neden)


def _sil_uygula(ozet, neden):
    from database.finans_service import FinansService
    from database.muhasebe_service import kapali_donem_zorunlu_degil

    yol, kid, no = ozet["yol"], int(ozet["id"]), ozet["belge_no"]
    with get_session() as s:
        _firma_dogrula(s, ozet)
        o = _nesne(s, ozet, kilitle=True)
        if _surum(s, ozet, o) != ozet["surum"]:
            raise ValueError(f"{no} onay penceresi açıldıktan sonra değiştirilmiş. İşlem yapılmadı; listeyi yenileyin.")
        iptal = _iptal(getattr(o, "durum", ""))
        if not iptal:
            kapali_donem_zorunlu_degil(s, ozet["tarih"], no)
        if yol not in ("evrak", "cari", "evo"):
            _iz(s, ozet, o, neden)
        if yol == "virman":
            nolar, mno = (o.tahsilat_belge_no, o.odeme_belge_no), o.makbuz_no

    if yol == "makbuz":
        FinansService.kasa_makbuz_kalici_sil(kid, neden=neden)
    elif yol == "virman":
        from database.cari_virman_makbuz_service import CariVirmanMakbuzService

        if not iptal:
            CariVirmanMakbuzService.iptal(kid)
        with get_session() as s:
            _kalinti_yok(s, nolar)
            s.delete(s.get(CariVirmanMakbuzu, kid))
            _rezerve(s, (no, *nolar, mno), "CVR", neden)
    elif yol == "kk_cekimi":
        from database.kk_cekimi_service import KkCekimiService
        from database.models.kk_cekimi import KkCekimi

        if not iptal:
            KkCekimiService.kalici_sil(no, neden)
        with get_session() as s:
            if iptal:
                _kalinti_yok(s, (no,))
                s.delete(s.get(KkCekimi, kid))
            _rezerve(s, (no,), "KKC", neden)
    elif yol == "kk_odeme":
        from database.gider_kart_odeme_service import kk_odeme_kalici_sil
        from database.muhasebe_entegrasyon import muhasebe_hook

        with get_session() as s:
            if iptal:
                _kalinti_yok(s, (no,))
            else:
                muhasebe_hook("kart_odeme_iptal", kid, f"Kalıcı silindi {no}", session=s)
        kk_odeme_kalici_sil(kk_odeme_id=kid, neden=neden)
    elif yol == "pos":
        FinansService.pos_tamamen_sil(kid, neden=neden)
    elif yol == "havale":
        with get_session() as s:
            h = s.get(FinansHareketi, kid)
            once = ks._bakiyeler(s, [h.hesap_id])
        FinansService.banka_islem_fis_sil(no)
        with get_session() as s:
            ks._bakiye_dogrula(s, once)
            _rezerve(s, (no,), "HAVALE", neden)
    elif yol == "evrak":
        ks.sil(ozet["evrak"], neden=neden)
    elif yol == "evo":
        from database.cari_service import CariService
        from database.evo_banka_hareket_service import evo_banka_hareket_sil

        if ozet.get("hareket_id") and ozet.get("evo_es"):
            evo_banka_hareket_sil(hareket_id=int(ozet["hareket_id"]), neden=neden)
        else:
            CariService.evo_cari_hareket_sil(kid, neden=neden)
    elif yol == "cari":
        from database.cari_service import CariService

        CariService.tahsilat_odeme_iptal(kid, neden)
        with get_session() as s:
            _rezerve(s, (no,), "CARI", neden)
    else:
        raise ValueError("Silme yolu belirlenemedi.")
    with get_session() as s:
        if s.get(_model(ozet["kaynak"]), kid) is not None:
            raise ValueError(f"{no} kaldırılamadı; işlem geri alındı.")


def kalici_sil(ozet: dict, *, neden="Makbuz listesinden kalıcı silindi", istek_anahtari=None) -> dict:
    """Tek kaydı bütün etkileriyle tek işlemde siler. Aynı istek ikinci etki üretmez."""
    from database.deleted_record_service import AuditDeleteService
    from database.finans_service import FinansService
    from database.ortak_islem import birlesik_islem

    silme_yetkisi()
    neden = (neden or "").strip()
    if not neden:
        raise ValueError("Silme nedeni yazın.")
    anahtar = f"{ozet.get('firma')}|{ozet['kaynak']}|{ozet['id']}|{istek_anahtari}" if istek_anahtari else None
    with _kilit:
        if anahtar and anahtar in _silinenler:
            return {**_silinenler[anahtar], "tekrar": True}
        AuditDeleteService.schema_hazirla()
        FinansService.fatura_makbuz_bag_tablosu_hazirla()
        _sema_hazirla(ozet["yol"])
        with birlesik_islem(_motor()):
            _sil_uygula(ozet, neden)
        sonuc = {"silindi": True, "belge_no": ozet["belge_no"], "tekrar": False}
        if anahtar:
            _silinenler[anahtar] = sonuc
    try:
        from database.giris_ozet_service import onbellegi_temizle

        onbellegi_temizle()
    except Exception:
        pass
    return sonuc


def _sema_hazirla(yol):
    from database.models.finans import FinansBelgeNoRezerv

    FinansBelgeNoRezerv.__table__.create(bind=_motor(), checkfirst=True)
    if yol == "kk_odeme":
        from database.gider_kart_odeme_service import schema_hazirla

        schema_hazirla()
    elif yol in ("pos", "evo"):
        from database.evo_belge_engel_service import schema_hazirla

        schema_hazirla()


# ---------------------------------------------------------------- faturadan kayıt

def faturadan_kaydedilebilir(kaynak_tur, fatura_id, odeme_sekli, hesap_adi) -> bool:
    """Makbuz servisinin desteklediği durumlar: TL fatura, TL hesap ve finans yazma yetkisi."""
    from database.access import yetki_var
    from database.finans_service import _makbuz_sekil_turu
    from database.pos_hesap_adi import pos_hesap_adi_coz

    if not yetki_var("finans_duzenleme"):
        return False
    with get_session() as s:
        f = s.get(ks._fatura_model(kaynak_tur), int(fatura_id))
        h = s.scalar(select(FinansHesabi).where(FinansHesabi.hesap_adi == pos_hesap_adi_coz(hesap_adi or "")))
        if f is None or h is None or ks._pb(f) != "TRY" or ks._pb(h) != "TRY":
            return False
        tur = _hesap_turu(h)
        if (_makbuz_sekil_turu(odeme_sekli) or tur) != tur:
            return False
        if kaynak_tur == "satis":
            from database.finans_service import FinansService

            return FinansService._fatura_acik_tutari(s, f)[1] is not None
        # Makbuz düzenlemesi tedarikçi kapatmasını yalnız Tedarikçi türünde korur.
        c = s.get(Cari, f.cari_id)
        return tur != "KART" and c is not None and (c.cari_turu or "") == "Tedarikçi"


def faturadan_kaydet(kaynak_tur, fatura_id, *, tarih, tutar, odeme_sekli, hesap, istek_anahtari,
                     aciklama="", islem_saati=None, cari_id=None):
    """Faturadan girilen ödemeyi/tahsilatı yalnız o faturayı kapatan tek makbuz olarak yazar."""
    from database.access import yazma_zorunlu
    from database.finans_service import FinansService, _makbuz_sekil_turu
    from database.pos_hesap_adi import pos_hesap_adi_coz

    yazma_zorunlu("finans_duzenleme")
    if not (istek_anahtari or "").strip():
        raise ValueError("İşlem anahtarı eksik.")
    tutar = ks.tutar_ayikla(tutar)
    tarih = ks.tarih_ayikla(tarih or date.today())
    with get_session() as s:
        eski = s.scalar(select(KasaMakbuzu.id).where(
            KasaMakbuzu.istek_anahtari == istek_anahtari, KasaMakbuzu.durum != "IPTAL"))
    if eski:
        return FinansService.kasa_makbuz_getir(eski)
    with get_session() as s:
        f = s.get(ks._fatura_model(kaynak_tur), int(fatura_id))
        if f is None or getattr(f, "is_deleted", False):
            raise ValueError("Fatura bulunamadı.")
        if _iptal(f.durum):
            raise ValueError("İptal edilmiş faturaya makbuz bağlanamaz.")
        if cari_id is not None and int(cari_id) != int(f.cari_id):
            raise ValueError("Faturanın carisi değişmiş. Faturayı yeniden açın.")
        h = s.scalar(select(FinansHesabi).where(FinansHesabi.hesap_adi == pos_hesap_adi_coz(hesap or "")))
        if h is None:
            raise ValueError("Geçerli bir kasa/banka hesabı seçin.")
        if ks._pb(f) != "TRY" or ks._pb(h) != "TRY":
            raise ValueError("Dövizli fatura ödemesi bu yoldan makbuza yazılamaz.")
        tur = "TAHSILAT" if kaynak_tur == "satis" else "ODEME"
        sekil = YONTEMLER[tur][_makbuz_sekil_turu(odeme_sekli) or _hesap_turu(h)]
        veri = {
            "tarih": tarih, "cari_id": int(f.cari_id), "makbuz_no_otomatik": True,
            "istek_anahtari": istek_anahtari, "islem_saati": islem_saati or None,
            "aciklama": (aciklama or "").strip() or f"{'Satış' if tur == 'TAHSILAT' else 'Alış'} fatura {f.fatura_no}",
            "satirlar": [{"tarih": tarih, "odeme_sekli": sekil, "finans_hesap_id": int(h.id), "tutar": tutar}],
            "yalniz_hedef_fatura": True,
        }
        if getattr(f, "sube_id", None):
            veri["sube_id"] = f.sube_id
        if tur == "TAHSILAT":
            veri["fatura_id"] = int(f.id)
        else:
            if kaynak_tur == "alis" and not f.onaylandi:
                raise ValueError("Ödeme makbuzu onaylı alış faturasına bağlanır.")
            sh = ks._acik_kalem(s, f)
            if sh is None:
                raise ValueError("Bu faturanın açık kalemi bulunamadı.")
            veri["hedef_hareket_id"] = int(sh.id)
    kaydet = FinansService.kasa_tahsilat_makbuzu_kaydet if tur == "TAHSILAT" else FinansService.kasa_odeme_makbuzu_kaydet
    return kaydet(veri)
