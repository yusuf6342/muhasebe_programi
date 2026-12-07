"""Cari kapatma ve valör bakımı.

Evrak/manuel/doğrulanmış bağ önce kalır. Serbest pay aynı cari, para birimi ve
yönde belge tarihine göre FIFO dağıtılır. Valör bu paylardan bir kez tavanlanır.
Ekran açmak veya kontrol etmek kayıt yazmaz.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Iterable

from database.cari_ortalama_valor_service import valor_gun_tavan

KURAL_SURUM = "kapatma-valor-1"
KORUNAN = frozenset({"EVRAK", "MANUEL", "EVO", "BAGLI"})
SIFIR = Decimal("0")
KURUS = Decimal("0.01")


def _d(deger) -> Decimal:
    if isinstance(deger, Decimal):
        return deger
    return Decimal(str(deger or 0))


def _kurus(deger) -> Decimal:
    return _d(deger).quantize(KURUS)


@dataclass
class Belge:
    kimlik: int
    cari_id: int
    para: str
    yon: str
    tarih: date | None
    tutar: Decimal
    belge_no: str = ""
    iptal: bool = False
    pasif_cari: bool = False


@dataclass
class Odeme:
    kimlik: int
    cari_id: int
    para: str
    yon: str
    tarih: date | None
    tutar: Decimal
    belge_no: str = ""
    evrak_hedef: int | None = None
    kural: str = "SERBEST"
    iptal: bool = False
    temsil: int | None = None
    kullanilmis: Decimal = SIFIR
    artan_serbest: bool = False


@dataclass(frozen=True)
class Pay:
    odeme: int
    belge: int
    tutar: Decimal
    kural: str

    def anahtar(self) -> tuple:
        return (self.odeme, self.belge, _kurus(self.tutar), self.kural)


@dataclass
class Fark:
    grup: str
    neden: str
    duzeltilebilir: bool
    cari_id: int
    para: str
    yon: str
    belge_id: int | None
    odeme_id: int | None
    mevcut: str
    beklenen: str
    tutar: Decimal


@dataclass
class Valor:
    ham: Decimal | None
    gun: int | None
    tutar: Decimal
    eksik_tutar: Decimal
    sebep: str | None


@dataclass
class Plan:
    t_tarih: date
    paylar: list[Pay] = field(default_factory=list)
    farklar: list[Fark] = field(default_factory=list)
    acik: dict[str, Valor] = field(default_factory=dict)
    kapanan: dict[str, Valor] = field(default_factory=dict)
    parmak_izi: str = ""
    ozet: dict = field(default_factory=dict)


def _grup(cari_id: int, para: str, yon: str) -> str:
    return f"{int(cari_id)}|{(para or 'TRY').upper()}|{yon}"


def _gun(bitis: date | None, bas: date | None) -> int | None:
    if bitis is None or bas is None:
        return None
    return (bitis - bas).days


def _valor(parcalar: list[tuple[Decimal, int | None]]) -> Valor:
    toplam = SIFIR
    pay = SIFIR
    eksik = SIFIR
    for tutar, gun in parcalar:
        tutar = _kurus(tutar)
        if tutar <= 0:
            continue
        if gun is None:
            eksik += tutar
            continue
        toplam += tutar
        pay += tutar * Decimal(gun)
    if toplam <= 0 and eksik > 0:
        return Valor(None, None, SIFIR, eksik, "TARIH_EKSIK")
    if toplam <= 0:
        return Valor(None, None, SIFIR, eksik, "YOK")
    ham = pay / toplam
    sebep = "TARIH_EKSIK" if eksik > 0 else None
    return Valor(ham, valor_gun_tavan(ham), toplam, eksik, sebep)


def _parmak(mevcut: Iterable[Pay]) -> str:
    satir = sorted(p.anahtar() for p in mevcut)
    return json.dumps(satir, default=str, ensure_ascii=False)


def planla(
    belgeler: Iterable[Belge],
    odemeler: Iterable[Odeme],
    mevcut: Iterable[Pay] | None = None,
    t_tarih: date | None = None,
) -> Plan:
    """Salt okunur beklenen kapatma ve valör. Kayıt yazmaz."""
    t_tarih = t_tarih or date.today()
    mevcut_liste = list(mevcut or [])
    belgeler = [b for b in belgeler if not b.iptal]
    odemeler = [o for o in odemeler if not o.iptal and o.temsil is None]
    havuz: dict[str, dict] = {}

    def kutu(cari, para, yon):
        anahtar = _grup(cari, para, yon)
        return havuz.setdefault(anahtar, {"belge": {}, "odeme": [], "cari": cari, "para": para, "yon": yon})

    for b in belgeler:
        if b.tarih is not None and b.tarih > t_tarih:
            continue
        if _kurus(b.tutar) <= 0:
            continue
        kutu(b.cari_id, b.para, b.yon)["belge"][b.kimlik] = b
    for o in odemeler:
        if o.tarih is not None and o.tarih > t_tarih:
            continue
        if _kurus(o.tutar) <= 0:
            continue
        kutu(o.cari_id, o.para, o.yon)["odeme"].append(o)

    paylar: list[Pay] = []
    farklar: list[Fark] = []
    acik: dict[str, Valor] = {}
    kapanan: dict[str, Valor] = {}

    for anahtar, k in havuz.items():
        belgeler_g = k["belge"]
        kapasite = {i: _kurus(b.tutar) for i, b in belgeler_g.items()}
        korunan_var = False
        catisma = False
        for o in sorted(k["odeme"], key=lambda x: (x.tarih or date.min, x.kimlik)):
            if (o.kural or "").upper() not in KORUNAN and o.evrak_hedef is None:
                continue
            korunan_var = True
            hedef = o.evrak_hedef
            belge = belgeler_g.get(hedef) if hedef is not None else None
            if belge is None and hedef is not None:
                ileride = next((b for b in belgeler if b.kimlik == hedef), None)
                if ileride is not None and ileride.tarih is not None and ileride.tarih > t_tarih:
                    farklar.append(Fark(
                        anahtar, "AVANS", False, k["cari"], k["para"], k["yon"],
                        None, o.kimlik, "", "belge henuz dogmadi", _kurus(o.tutar),
                    ))
                    continue
            if belge is None or belge.para.upper() != (o.para or "").upper():
                catisma = True
                farklar.append(Fark(
                    anahtar, "KAYNAK_CATISMASI", False, k["cari"], k["para"], k["yon"],
                    hedef, o.kimlik, "", o.belge_no, _kurus(o.tutar),
                ))
                continue
            if o.tarih is None or belge.tarih is None:
                farklar.append(Fark(
                    anahtar, "KAYNAK_EKSIK", False, k["cari"], k["para"], k["yon"],
                    belge.kimlik, o.kimlik, "", "tarih yok", _kurus(o.tutar),
                ))
                continue
            elde = _kurus(o.tutar) - _kurus(o.kullanilmis)
            if elde <= 0:
                continue
            pay = min(elde, kapasite[belge.kimlik])
            if pay <= 0:
                farklar.append(Fark(
                    anahtar, "KISITLI_ARTAN", False, k["cari"], k["para"], k["yon"],
                    belge.kimlik, o.kimlik, "hedef dolu", o.belge_no, elde,
                ))
                continue
            kapasite[belge.kimlik] -= pay
            paylar.append(Pay(o.kimlik, belge.kimlik, pay, (o.kural or "EVRAK").upper()))
            artan = elde - pay
            if artan > 0 and not o.artan_serbest:
                farklar.append(Fark(
                    anahtar, "KISITLI_ARTAN", False, k["cari"], k["para"], k["yon"],
                    belge.kimlik, o.kimlik, f"{belge.kimlik}:{pay}", "bekliyor", artan,
                ))

        if not catisma:
            sirali = sorted(belgeler_g.values(), key=lambda b: (b.tarih or date.max, b.kimlik))
            serbest_ek: list[Odeme] = []
            for o in list(k["odeme"]):
                if not o.artan_serbest or o.evrak_hedef not in belgeler_g:
                    continue
                belge = belgeler_g[o.evrak_hedef]
                ayrilan = sum(
                    (p.tutar for p in paylar if p.odeme == o.kimlik and p.belge == belge.kimlik),
                    SIFIR,
                )
                elde = _kurus(o.tutar) - _kurus(o.kullanilmis)
                artan = elde - _kurus(ayrilan)
                if artan > 0:
                    serbest_ek.append(Odeme(
                        o.kimlik, o.cari_id, o.para, o.yon, o.tarih, artan, o.belge_no,
                        None, "SERBEST",
                    ))
            for o in sorted([*k["odeme"], *serbest_ek], key=lambda x: (x.tarih or date.max, x.kimlik)):
                if (o.kural or "").upper() in KORUNAN or o.evrak_hedef is not None:
                    if (
                        (o.kural or "").upper() == "DEVIR"
                        and o.evrak_hedef in belgeler_g
                        and (o.tarih is None or belgeler_g[o.evrak_hedef].tarih is None)
                    ):
                        belge = belgeler_g[o.evrak_hedef]
                        pay = min(_kurus(o.tutar), kapasite.get(belge.kimlik, SIFIR))
                        if pay > 0:
                            kapasite[belge.kimlik] -= pay
                            paylar.append(Pay(o.kimlik, belge.kimlik, pay, "DEVIR"))
                        if o.tarih is None or belge.tarih is None:
                            farklar.append(Fark(
                                anahtar, "KAYNAK_EKSIK", False, k["cari"], k["para"], k["yon"],
                                belge.kimlik, o.kimlik, "", "devir odeme tarihi yok", pay,
                            ))
                    continue
                if o.tarih is None:
                    farklar.append(Fark(
                        anahtar, "KAYNAK_EKSIK", False, k["cari"], k["para"], k["yon"],
                        None, o.kimlik, "", "odeme tarihi yok", _kurus(o.tutar),
                    ))
                    continue
                kalan = _kurus(o.tutar)
                for b in sirali:
                    if b.tarih is None:
                        farklar.append(Fark(
                            anahtar, "KAYNAK_EKSIK", False, k["cari"], k["para"], k["yon"],
                            b.kimlik, o.kimlik, "", "belge tarihi yok", kapasite.get(b.kimlik, SIFIR),
                        ))
                        continue
                    if kalan <= 0:
                        break
                    acik_tutar = kapasite.get(b.kimlik, SIFIR)
                    if acik_tutar <= 0:
                        continue
                    pay = min(kalan, acik_tutar)
                    kapasite[b.kimlik] = acik_tutar - pay
                    kalan -= pay
                    paylar.append(Pay(o.kimlik, b.kimlik, pay, "FIFO"))
                if kalan > 0:
                    farklar.append(Fark(
                        anahtar, "AVANS", False, k["cari"], k["para"], k["yon"],
                        None, o.kimlik, "", "acik avans", kalan,
                    ))

        acik_parca = []
        for i, b in belgeler_g.items():
            kalan = kapasite.get(i, SIFIR)
            if kalan <= 0:
                continue
            acik_parca.append((kalan, _gun(t_tarih, b.tarih) if b.tarih else None))
        kap_parca = []
        for p in paylar:
            if _grup(k["cari"], k["para"], k["yon"]) != anahtar:
                continue
            b = belgeler_g.get(p.belge)
            if b is None:
                continue
            o = next((x for x in k["odeme"] if x.kimlik == p.odeme), None)
            if o is None or (o.kural or "").upper() == "DEVIR":
                kap_parca.append((p.tutar, None))
                continue
            kap_parca.append((p.tutar, _gun(o.tarih, b.tarih)))
        acik[anahtar] = _valor(acik_parca)
        kapanan[anahtar] = _valor(kap_parca)
        if korunan_var and catisma:
            continue

    beklenen = {(p.odeme, p.belge): p for p in paylar}
    simdiki = {(p.odeme, p.belge): p for p in mevcut_liste}
    for anahtar_pay, p in beklenen.items():
        eski = simdiki.get(anahtar_pay)
        if eski is not None and _kurus(eski.tutar) == _kurus(p.tutar):
            continue
        belge = next((b for b in belgeler if b.kimlik == p.belge), None)
        if belge is None:
            continue
        grup = _grup(belge.cari_id, belge.para, belge.yon)
        neden = "FIFO_SIRA" if p.kural == "FIFO" else "EVRAK_ONCELIK"
        if any(f.grup == grup and not f.duzeltilebilir and f.neden == "KAYNAK_CATISMASI" for f in farklar):
            continue
        if any(f.grup == grup and f.neden == "KAYNAK_EKSIK" for f in farklar):
            continue
        farklar.append(Fark(
            grup, neden, True, belge.cari_id, belge.para, belge.yon,
            p.belge, p.odeme,
            "" if eski is None else f"{eski.belge}:{eski.tutar}",
            f"{p.belge}:{p.tutar}",
            p.tutar,
        ))
    for anahtar_pay, eski in simdiki.items():
        if anahtar_pay in beklenen:
            continue
        belge = next((b for b in belgeler if b.kimlik == eski.belge), None)
        if belge is None:
            continue
        grup = _grup(belge.cari_id, belge.para, belge.yon)
        if any(f.grup == grup and f.neden in {"KAYNAK_CATISMASI", "KAYNAK_EKSIK"} for f in farklar):
            continue
        farklar.append(Fark(
            grup, "FIFO_SIRA" if eski.kural == "FIFO" else "EVRAK_ONCELIK", True,
            belge.cari_id, belge.para, belge.yon, eski.belge, eski.odeme,
            f"{eski.belge}:{eski.tutar}", "kaldir", eski.tutar,
        ))

    duzeltilebilir = {f.grup for f in farklar if f.duzeltilebilir}
    belirsiz = {
        f.grup for f in farklar
        if f.neden in {"KAYNAK_CATISMASI", "KAYNAK_EKSIK"}
    }
    duzeltilebilir -= belirsiz
    for f in farklar:
        if f.grup in belirsiz:
            f.duzeltilebilir = False
    ozet = {
        "taranan_belge": len(belgeler),
        "dogru": len(belgeler) - len({f.belge_id for f in farklar if f.belge_id}),
        "fark": len(farklar),
        "duzeltilebilir_grup": len(duzeltilebilir),
        "kaynak_bekleyen": len(belirsiz),
    }
    return Plan(t_tarih, paylar, farklar, acik, kapanan, _parmak(mevcut_liste), ozet)


def gruplar(plan: Plan) -> list[str]:
    return sorted({f.grup for f in plan.farklar if f.duzeltilebilir})


def secim_uygula(plan: Plan, secilen: Iterable[str], parmak_izi: str, mevcut: Iterable[Pay]) -> dict:
    """Seçilen grupların beklenen payını döndürür. Yarım grup ve eski parmak izi uygulanmaz."""
    if parmak_izi != plan.parmak_izi:
        return {"uygulandi": [], "catisma": sorted(set(secilen)), "paylar": list(mevcut)}
    istenen = set(secilen)
    tam = set(gruplar(plan))
    yarim = [g for g in istenen if g not in tam]
    if yarim:
        return {"uygulandi": [], "catisma": yarim, "paylar": list(mevcut)}
    kalan = [p for p in mevcut]
    uygulanan = []
    for g in sorted(istenen):
        belge_ids = {f.belge_id for f in plan.farklar if f.grup == g}
        odeme_ids = {f.odeme_id for f in plan.farklar if f.grup == g}
        kalan = [p for p in kalan if p.belge not in belge_ids and p.odeme not in odeme_ids]
        kalan.extend(p for p in plan.paylar if p.belge in belge_ids or p.odeme in odeme_ids)
        uygulanan.append(g)
    return {"uygulandi": uygulanan, "catisma": [], "paylar": kalan}


def valor_t_artisi(plan: Plan, yeni_t: date) -> dict[str, tuple[Valor, Valor]]:
    """T ilerleyince açık ham valör artar, kapanan ham valör sabit kalır."""
    gun = (yeni_t - plan.t_tarih).days
    sonuc = {}
    for anahtar, acik in plan.acik.items():
        kap = plan.kapanan.get(anahtar) or Valor(None, None, SIFIR, SIFIR, "YOK")
        if acik.ham is None:
            yeni_acik = acik
        else:
            ham = acik.ham + Decimal(gun)
            yeni_acik = Valor(ham, valor_gun_tavan(ham), acik.tutar, acik.eksik_tutar, acik.sebep)
        sonuc[anahtar] = (yeni_acik, kap)
    return sonuc


def kayit_satiri(*, kullanici: str, firma: str, plan: Plan, eylem: str, grup: str, onceki, yeni) -> dict:
    acik = plan.acik.get(grup)
    kap = plan.kapanan.get(grup)
    return {
        "zaman": datetime.now().isoformat(timespec="seconds"),
        "kullanici": kullanici,
        "firma": firma,
        "t": plan.t_tarih.isoformat(),
        "kural": KURAL_SURUM,
        "eylem": eylem,
        "grup": grup,
        "onceki": onceki,
        "yeni": yeni,
        "ham_acik": None if acik is None or acik.ham is None else str(acik.ham),
        "son_acik": None if acik is None else acik.gun,
        "ham_kapanan": None if kap is None or kap.ham is None else str(kap.ham),
        "son_kapanan": None if kap is None else kap.gun,
    }


def t_sonrasi_mi(gun: date | None, t_tarih: date) -> bool:
    return gun is not None and gun > t_tarih


def ertesi(t_tarih: date) -> date:
    return t_tarih + timedelta(days=1)


def _yon(tutar: Decimal) -> str | None:
    if tutar > 0:
        return "BORC"
    if tutar < 0:
        return "ALACAK"
    return None


def canli_oku(t_tarih: date, cari_id: int | None = None, dur=None, ilerleme=None) -> tuple[Plan, list[Pay]]:
    """Firma verisini salt okur. Kapatma ve bakiye yazmaz."""
    from sqlalchemy import select, text

    from database.database import get_session
    from database.models.cari import CariKapatma, SatisHareketi

    belgeler: list[Belge] = []
    odemeler: list[Odeme] = []
    mevcut: list[Pay] = []
    with get_session() as session:
        try:
            session.execute(text("SET TRANSACTION READ ONLY"))
        except Exception:
            session.rollback()
        sorgu = select(SatisHareketi)
        if cari_id:
            sorgu = sorgu.where(SatisHareketi.cari_id == int(cari_id))
        hareket = {
            int(h.id): h
            for h in session.scalars(sorgu).all()
            if h.satis_tarihi is None or h.satis_tarihi <= t_tarih
        }
        for h in hareket.values():
            yon = _yon(_d(h.satis_tutari))
            if yon is None:
                continue
            belgeler.append(Belge(
                int(h.id), int(h.cari_id), (h.para_birimi or "TRY").upper(), yon,
                h.satis_tarihi, abs(_kurus(h.satis_tutari)), h.belge_no or "",
            ))
        ksorgu = select(CariKapatma).where(CariKapatma.iptal.is_(False))
        if cari_id:
            ksorgu = ksorgu.where(CariKapatma.cari_id == int(cari_id))
        kapatmalar = list(session.scalars(ksorgu).all())
        if ilerleme:
            ilerleme(len(hareket), len(kapatmalar))
        if dur and dur():
            return planla([], [], [], t_tarih), []
        for k in kapatmalar:
            hedef = hareket.get(int(k.hedef_hareket_id))
            if hedef is None:
                continue
            yon = _yon(_d(hedef.satis_tutari))
            if yon is None:
                continue
            kural = (k.yontem or "FIFO").upper()
            korunan = kural in KORUNAN
            odemeler.append(Odeme(
                int(k.id), int(k.cari_id), (k.para_birimi or "TRY").upper(), yon,
                k.tarih, _kurus(k.tutar), k.kaynak_belge_no or "",
                int(k.hedef_hareket_id) if korunan else None,
                kural if korunan else "SERBEST",
            ))
            mevcut.append(Pay(int(k.id), int(k.hedef_hareket_id), _kurus(k.tutar), kural if korunan else "FIFO"))
    return planla(belgeler, odemeler, mevcut, t_tarih), mevcut


def _gecmis_tablo(session) -> None:
    from sqlalchemy import text

    session.execute(text(
        """
        CREATE TABLE IF NOT EXISTS cari_kapatma_bakim_gunluk (
            id BIGSERIAL PRIMARY KEY,
            zaman TIMESTAMP NOT NULL,
            kullanici VARCHAR(120),
            firma VARCHAR(40),
            t_tarih DATE,
            kural VARCHAR(40),
            eylem VARCHAR(20),
            grup VARCHAR(80),
            onceki TEXT,
            yeni TEXT,
            ham_acik VARCHAR(40),
            son_acik INTEGER,
            ham_kapanan VARCHAR(40),
            son_kapanan INTEGER
        )
        """
    ))


def _gecmis_ekle(session, satir: dict) -> None:
    from sqlalchemy import text

    _gecmis_tablo(session)
    session.execute(text(
        """
        INSERT INTO cari_kapatma_bakim_gunluk
        (zaman, kullanici, firma, t_tarih, kural, eylem, grup, onceki, yeni,
         ham_acik, son_acik, ham_kapanan, son_kapanan)
        VALUES
        (:zaman, :kullanici, :firma, :t, :kural, :eylem, :grup, :onceki, :yeni,
         :ham_acik, :son_acik, :ham_kapanan, :son_kapanan)
        """
    ), {
        **satir,
        "onceki": json.dumps(satir.get("onceki"), default=str, ensure_ascii=False),
        "yeni": json.dumps(satir.get("yeni"), default=str, ensure_ascii=False),
    })


def gecmis_yaz(satir: dict) -> None:
    from database.database import get_session

    with get_session() as session:
        _gecmis_ekle(session, satir)


def geri_al_son(kullanici: str, firma: str) -> str:
    """Son uygulamanın kapatma hedefini, sonraki iş yoksa eski yerine alır."""
    from sqlalchemy import text

    from database.database import get_session
    from database.models.cari import CariKapatma, SatisHareketi

    with get_session() as session:
        _gecmis_tablo(session)
        row = session.execute(text(
            """
            SELECT id, eylem, onceki, yeni FROM cari_kapatma_bakim_gunluk
            ORDER BY id DESC LIMIT 1
            """
        )).mappings().first()
        if row is None or row["eylem"] != "UYGULA":
            return "Geri alınacak uygulama yok."
        onceki = json.loads(row["onceki"] or "[]")
        yeni = json.loads(row["yeni"] or "[]")
        yeni_hedef = {int(p[0]): int(p[1]) for p in yeni}
        for odeme, belge, _tutar, _kural in onceki:
            kapatma = session.get(CariKapatma, int(odeme))
            if kapatma is None or kapatma.iptal:
                raise RuntimeError("kayıt değişmiş")
            if int(kapatma.hedef_hareket_id) != yeni_hedef.get(int(odeme), int(kapatma.hedef_hareket_id)):
                raise RuntimeError("sonraki kapama var")
            if int(kapatma.hedef_hareket_id) == int(belge):
                continue
            eski = session.get(SatisHareketi, int(kapatma.hedef_hareket_id))
            hedef = session.get(SatisHareketi, int(belge))
            if eski is None or hedef is None:
                raise RuntimeError("hareket yok")
            eski.kalan_acik_tutar = _kurus(_d(eski.kalan_acik_tutar) + _d(kapatma.tutar))
            hedef.kalan_acik_tutar = _kurus(_d(hedef.kalan_acik_tutar) - _d(kapatma.tutar))
            kapatma.hedef_hareket_id = int(belge)
            kapatma.hedef_belge_no = hedef.belge_no or kapatma.hedef_belge_no
        _gecmis_ekle(session, {
            "zaman": datetime.now().isoformat(timespec="seconds"),
            "kullanici": kullanici,
            "firma": firma,
            "t": date.today().isoformat(),
            "kural": KURAL_SURUM,
            "eylem": "GERI_AL",
            "grup": "",
            "onceki": yeni,
            "yeni": onceki,
            "ham_acik": None,
            "son_acik": None,
            "ham_kapanan": None,
            "son_kapanan": None,
        })
    return "Son uygulama geri alındı."


def gecmis_liste(limit: int = 80) -> list[dict]:
    from sqlalchemy import text

    from database.database import get_session

    with get_session() as session:
        _gecmis_tablo(session)
        rows = session.execute(text(
            """
            SELECT id, zaman, kullanici, eylem, grup, son_acik, son_kapanan, onceki, yeni
            FROM cari_kapatma_bakim_gunluk
            ORDER BY id DESC
            LIMIT :n
            """
        ), {"n": int(limit)}).mappings().all()
        return [dict(r) for r in rows]


def canli_uygula(plan: Plan, secilen: list[str], mevcut: list[Pay], kullanici: str, firma: str) -> dict:
    """Seçilen grubun kapatma hedefini günceller. Tutar ve kasa hareketi yazmaz."""
    from database.database import get_session
    from database.models.cari import CariKapatma, SatisHareketi

    karar = secim_uygula(plan, secilen, plan.parmak_izi, mevcut)
    if karar["catisma"] or not karar["uygulandi"]:
        return karar
    with get_session() as session:
        for grup in karar["uygulandi"]:
            onceki = [p for p in mevcut if _grup_pay(p, session) == grup]
            for p in karar["paylar"]:
                if p.kural not in {"FIFO", "EVRAK", "MANUEL", "EVO", "BAGLI"}:
                    continue
                row = session.get(CariKapatma, int(p.odeme))
                if row is None or row.iptal:
                    raise RuntimeError(f"kapatma degismis: {p.odeme}")
                if _kurus(row.tutar) != _kurus(p.tutar):
                    raise RuntimeError(f"tutar degismis: {p.odeme}")
                if int(row.hedef_hareket_id) == int(p.belge):
                    continue
                eski = session.get(SatisHareketi, int(row.hedef_hareket_id))
                yeni = session.get(SatisHareketi, int(p.belge))
                if eski is None or yeni is None:
                    raise RuntimeError("hedef hareket yok")
                if _d(eski.satis_tutari) <= 0 or _d(yeni.satis_tutari) <= 0:
                    raise RuntimeError("yalniz pozitif belge payi tasinir")
                if int(eski.cari_id) != int(yeni.cari_id) or int(row.cari_id) != int(yeni.cari_id):
                    raise RuntimeError("cari degisti")
                eski.kalan_acik_tutar = _kurus(_d(eski.kalan_acik_tutar) + _d(row.tutar))
                yeni.kalan_acik_tutar = _kurus(_d(yeni.kalan_acik_tutar) - _d(row.tutar))
                if _d(yeni.kalan_acik_tutar) < 0 or _d(eski.kalan_acik_tutar) > _d(eski.satis_tutari):
                    raise RuntimeError("kalan sigmiyor")
                row.hedef_hareket_id = int(yeni.id)
                row.hedef_belge_no = yeni.belge_no or row.hedef_belge_no
            _gecmis_ekle(session, kayit_satiri(
                kullanici=kullanici, firma=firma, plan=plan, eylem="UYGULA", grup=grup,
                onceki=[p.anahtar() for p in onceki],
                yeni=[p.anahtar() for p in karar["paylar"] if p.odeme in {x.odeme for x in onceki}],
            ))
    return karar


def _grup_pay(p: Pay, session) -> str:
    from database.models.cari import SatisHareketi

    h = session.get(SatisHareketi, int(p.belge))
    if h is None:
        return ""
    return _grup(int(h.cari_id), h.para_birimi or "TRY", _yon(_d(h.satis_tutari)) or "")
