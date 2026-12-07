"""Evo satış belgesine bağlı tahsilatın kapatmasını doğru faturaya taşır.

Yeni tahsilat fişi yazmaz. Tahsilat tutarı, tarihi ve hesabı değişmez.
Aynı para ikinci kez eklenmez. İkinci çalıştırma yeni satır üretmez.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

KURUS = Decimal("0.01")
SIFIR = Decimal("0")


def _q(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(KURUS)


@dataclass
class KapatmaPay:
    id: int
    kaynak_belge_no: str
    hedef_hareket_id: int
    hedef_belge_no: str
    tutar: Decimal
    cari_id: int


@dataclass
class Hareket:
    id: int
    belge_no: str
    cari_id: int
    satis_tutari: Decimal


@dataclass
class Cift:
    kaynak_belge_no: str
    hedef_belge_no: str
    hedef_hareket_id: int
    tutar: Decimal
    cari_id: int


@dataclass
class Kismi:
    """Aynı kapatma satırının sığan parçası. Kalan parça eski hedefte kalır."""

    kapatma_id: int
    yeni_hareket_id: int
    yeni_belge_no: str
    uygulanan: Decimal
    kalan: Decimal
    eski_hareket_id: int
    eski_belge_no: str


@dataclass
class Plan:
    tasi: list[tuple[int, int, str]] = field(default_factory=list)
    """(kapatma_id, yeni_hareket_id, yeni_belge_no)"""
    kismi: list[Kismi] = field(default_factory=list)
    ek_yuk: dict[int, Decimal] = field(default_factory=dict)
    atlanan: dict[str, int] = field(default_factory=dict)
    ornekler: list[dict] = field(default_factory=list)

    def atla(self, neden: str) -> None:
        self.atlanan[neden] = self.atlanan.get(neden, 0) + 1


def _bekleyeni_yaz(plan, c, idler, deneme, hareketler, tutar, atama) -> None:
    kapasite = _q(abs(hareketler[c.hedef_hareket_id].satis_tutari))
    kendi = _q(sum((tutar[i] for i in idler), SIFIR))
    baskalar = _q(sum(
        (tutar[i] for i, (h, _b) in atama.items() if h == c.hedef_hareket_id and i not in set(idler)),
        SIFIR,
    ))
    zaten = _q(sum((tutar[i] for i in idler if atama[i][0] == c.hedef_hareket_id), SIFIR))
    yer = _q(kapasite - baskalar - zaten - plan.ek_yuk.get(c.hedef_hareket_id, SIFIR))
    if yer <= 0 and zaten > 0 and zaten < kendi:
        plan.atla("kismi_zaten")
    elif baskalar >= kapasite or yer <= 0:
        plan.atla("hedef_baska_tahsilatla_dolu")
    else:
        kalan_yer = yer
        for i in sorted(idler):
            if atama[i][0] == c.hedef_hareket_id or kalan_yer <= 0:
                continue
            parca = min(_q(tutar[i]), kalan_yer)
            if parca <= 0:
                continue
            plan.kismi.append(Kismi(
                i, c.hedef_hareket_id, c.hedef_belge_no, parca, _q(tutar[i] - parca),
                atama[i][0], atama[i][1],
            ))
            plan.ek_yuk[c.hedef_hareket_id] = _q(plan.ek_yuk.get(c.hedef_hareket_id, SIFIR) + parca)
            kalan_yer -= parca
        plan.atla("kismi_uygulanabilir")
    if len(plan.ornekler) < 8:
        plan.ornekler.append({
            "kaynak": c.kaynak_belge_no,
            "istenen": c.hedef_belge_no,
            "simdiki": sorted({atama[i][1] for i in idler}),
            "tutar": str(kendi),
            "kapasite": str(kapasite),
            "uygulanabilir": str(max(yer, SIFIR)),
            "engellenen": str(max(kendi - zaten - max(yer, SIFIR), SIFIR)),
            "hedefte_baska_pay": str(baskalar),
        })


def _yuk(hid: int, tablo: dict[int, tuple[int, str]], tutar: dict[int, Decimal]) -> Decimal:
    return _q(sum((tutar[i] for i, (h, _b) in tablo.items() if h == hid), SIFIR))


def planla(paylar: list[KapatmaPay], hareketler: dict[int, Hareket], ciftler: list[Cift]) -> Plan:
    """Kaynak tahsilatın bütün payını doğru faturaya alır.

    Çapraz ve daha uzun zincirler aynı anda kurulur. Bir faturadaki ödeme
    gerçekten oraya aitse yerinden çekilmez. Hedefin geçici doluluğu,
    birlikte taşınacak yanlış pay yüzünden kalıcı engel olmaz.
    """
    plan = Plan()
    belge_h: dict[tuple[int, str], list[Hareket]] = {}
    for h in hareketler.values():
        belge_h.setdefault((h.cari_id, h.belge_no), []).append(h)
    atama = {p.id: (p.hedef_hareket_id, p.hedef_belge_no) for p in paylar}
    tutar = {p.id: p.tutar for p in paylar}
    cari = {p.id: p.cari_id for p in paylar}
    kaynakta: dict[str, list[int]] = {}
    for p in paylar:
        kaynakta.setdefault(p.kaynak_belge_no, []).append(p.id)

    hazir: list[tuple[Cift, list[int]]] = []
    for c in ciftler:
        idler = kaynakta.get(c.kaynak_belge_no) or []
        if not idler:
            plan.atla("kaynak_kapatma_yok")
            continue
        if any(cari[i] != c.cari_id for i in idler):
            plan.atla("cari_farkli")
            continue
        if _q(sum((tutar[i] for i in idler), SIFIR)) != _q(c.tutar):
            plan.atla("tutar_farkli")
            continue
        hs = belge_h.get((c.cari_id, c.hedef_belge_no)) or []
        if len(hs) != 1 or hs[0].id != c.hedef_hareket_id:
            plan.atla("hedef_hareket_belirsiz")
            continue
        hedef = hs[0]
        if _q(abs(hedef.satis_tutari)) < _q(c.tutar):
            plan.atla("fatura_tutarindan_buyuk")
            continue
        if all(atama[i] == (c.hedef_hareket_id, c.hedef_belge_no) for i in idler):
            plan.atla("zaten_dogru")
            continue
        hazir.append((c, idler))

    parent: dict[int, int] = {}

    def bul(n: int) -> int:
        parent.setdefault(n, n)
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    def birlestir(a: int, b: int) -> None:
        ra, rb = bul(a), bul(b)
        if ra != rb:
            parent[rb] = ra

    for c, idler in hazir:
        kok = c.hedef_hareket_id
        for i in idler:
            birlestir(kok, atama[i][0])

    gruplar: dict[int, list[tuple[Cift, list[int]]]] = {}
    for c, idler in hazir:
        gruplar.setdefault(bul(c.hedef_hareket_id), []).append((c, idler))

    for grup in gruplar.values():
        kalan = list(grup)
        while kalan:
            deneme = dict(atama)
            for c, idler in kalan:
                for i in idler:
                    deneme[i] = (c.hedef_hareket_id, c.hedef_belge_no)
            dokunulan: set[int] = set()
            for c, idler in kalan:
                dokunulan.add(c.hedef_hareket_id)
                dokunulan.update(atama[i][0] for i in idler)
            kotu: set[int] = set()
            for hid in dokunulan:
                h = hareketler.get(hid)
                yeni = _yuk(hid, deneme, tutar)
                eski = _yuk(hid, atama, tutar)
                if h is None or (yeni > _q(abs(h.satis_tutari)) and yeni > eski):
                    kotu.add(hid)
            if not kotu:
                for c, idler in kalan:
                    for i in idler:
                        yeni_yer = (c.hedef_hareket_id, c.hedef_belge_no)
                        if atama[i] != yeni_yer:
                            plan.tasi.append((i, c.hedef_hareket_id, c.hedef_belge_no))
                        atama[i] = yeni_yer
                break
            sigan = [(c, idler) for c, idler in kalan if c.hedef_hareket_id not in kotu]
            if len(sigan) == len(kalan):
                sigan = []
            if sigan:
                for c, idler in kalan:
                    if c.hedef_hareket_id in kotu:
                        _bekleyeni_yaz(plan, c, idler, deneme, hareketler, tutar, atama)
                kalan = sigan
                continue
            for c, idler in kalan:
                _bekleyeni_yaz(plan, c, idler, deneme, hareketler, tutar, atama)
            break
    return plan
