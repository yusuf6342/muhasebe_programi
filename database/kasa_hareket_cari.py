"""Kasa hareket listesinde cari ünvanı — salt okuma.

Satır düşmez, tutar/tarih/bakiye yazılmaz. Belge numarası tek başına ilişki
sayılmaz; hareket türüne uyan kaynak belgenin cari kimliği kullanılır.
Virman ve kasa-banka aktarımında cari yoktur. Kart bulunamazsa ünvan uydurulmaz.
"""

from __future__ import annotations

import re

from sqlalchemy import bindparam, inspect, select, text
from sqlalchemy.orm import Session

CARI_YOK = "—"
CARI_BULUNAMADI = "Cari bilgisi bulunamadı"
CARI_CELISKI = "Cari bağlantısı çelişkili"

# Hesaplar arası aktarım. Karşı kasa/banka adı cari sütununa yazılmaz.
_CARISIZ_TURLER = frozenset(
    {
        "AÇILIŞ",
        "KASA VİRMAN",
        "KASA VİRMAN GİRİŞ",
        "KASA VİRMAN ÇIKIŞ",
        "VIRMAN GİRİŞ",
        "VIRMAN ÇIKIŞ",
        "BANKA VİRMAN GİRİŞ",
        "BANKA VİRMAN ÇIKIŞ",
        "BANKA VİRMAN MASRAF",
        "KASADAN BANKAYA (KASA)",
        "KASADAN BANKAYA YATAN",
        "BANKADAN NAKİT (KASA)",
        "BANKADAN NAKİT ÇEKİLEN",
        "GELİR FİŞİ",
    }
)

_MAKBUZ_TURU = {
    "TAHSİLAT MAKBUZU": "TAHSILAT",
    "ÖDEME MAKBUZU": "ODEME",
}


def _carisiz_mi(tur: str) -> bool:
    if tur in _CARISIZ_TURLER:
        return True
    return "VİRMAN" in tur or "VIRMAN" in tur.upper()


def _temiz_idler(idler) -> set[int]:
    return {int(i) for i in idler if i}


def _modelleri_hazirla() -> None:
    import database.models.cari  # noqa: F401
    import database.models.hizmet  # noqa: F401
    import database.models.satis_irsaliyesi  # noqa: F401
    import database.models.satis_siparisi  # noqa: F401


def kasa_hareket_cari_adlari(session: Session, hareketler) -> dict[int, str]:
    """Görünen kasa satırları için hareket id → cari ünvanı.

    Her gelen hareket için bir değer döner. Kaynak yoksa «—», kimlik var ama
    kart yoksa «Cari bilgisi bulunamadı», birden fazla farklı cari varsa
    «Cari bağlantısı çelişkili».
    """
    if not hareketler:
        return {}
    _modelleri_hazirla()

    carisiz: set[int] = set()
    aday: dict[int, set[int]] = {}
    celiski: set[int] = set()
    gruplar: dict[str, list] = {}

    for har in hareketler:
        tur = (getattr(har, "hareket_turu", None) or "").strip()
        if _carisiz_mi(tur):
            carisiz.add(int(har.id))
            continue
        gruplar.setdefault(tur, []).append(har)

    def _kaydet(har_id: int, idler) -> None:
        temiz = _temiz_idler(idler)
        if len(temiz) > 1:
            celiski.add(int(har_id))
        else:
            aday[int(har_id)] = temiz

    _makbuz_carileri(session, gruplar, _kaydet)
    _fatura_carileri(session, gruplar, _kaydet)
    _iade_carileri(session, gruplar, _kaydet)
    _gider_carileri(session, gruplar, _kaydet)

    for tur, satirlar in gruplar.items():
        if tur in _MAKBUZ_TURU or tur in {
            "FATURA TAHSİLATI",
            "FATURA ÖDEMESİ",
            "SATIŞ İADE ÖDEMESİ",
            "GİDER FİŞİ",
        }:
            continue
        for har in satirlar:
            aday.setdefault(int(har.id), set())

    kimlikler = {i for kum in aday.values() for i in kum}
    etiket, yon_celiski = _unvan_haritasi(session, kimlikler)
    sonuc: dict[int, str] = {}
    for har in hareketler:
        hid = int(har.id)
        if hid in carisiz:
            sonuc[hid] = CARI_YOK
        elif hid in celiski:
            sonuc[hid] = CARI_CELISKI
        else:
            kum = aday.get(hid) or set()
            if not kum:
                sonuc[hid] = CARI_YOK
            else:
                cid = next(iter(kum))
                if cid in yon_celiski:
                    sonuc[hid] = CARI_CELISKI
                else:
                    sonuc[hid] = etiket.get(cid, CARI_BULUNAMADI)
    return sonuc


def _makbuz_carileri(session: Session, gruplar: dict, kaydet) -> None:
    from database.models.finans import KasaMakbuzu

    for tur, beklenen in _MAKBUZ_TURU.items():
        satirlar = gruplar.get(tur) or []
        if not satirlar:
            continue
        belgeler = {(getattr(h, "belge_no", None) or "").strip() for h in satirlar}
        belgeler.discard("")
        bulunan: dict[str, list[tuple[int | None, str]]] = {}
        if belgeler:
            for belge, cid, mtur in session.execute(
                select(KasaMakbuzu.belge_no, KasaMakbuzu.cari_id, KasaMakbuzu.makbuz_turu).where(
                    KasaMakbuzu.belge_no.in_(belgeler)
                )
            ):
                bulunan.setdefault(belge, []).append((cid, mtur))
        for har in satirlar:
            belge = (getattr(har, "belge_no", None) or "").strip()
            eslesen = [cid for cid, mtur in bulunan.get(belge, []) if mtur == beklenen]
            kaydet(har.id, eslesen)


def _fatura_carileri(session: Session, gruplar: dict, kaydet) -> None:
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.satis_faturasi import SatisFaturasi

    tahsilat = gruplar.get("FATURA TAHSİLATI") or []
    odeme = gruplar.get("FATURA ÖDEMESİ") or []
    if tahsilat:
        belgeler = {(getattr(h, "belge_no", None) or "").strip() for h in tahsilat}
        belgeler.discard("")
        satis = _no_cari(session, SatisFaturasi.fatura_no, SatisFaturasi.cari_id, belgeler)
        hizmet = _no_cari(
            session,
            HizmetFaturasi.fatura_no,
            HizmetFaturasi.cari_id,
            belgeler,
            HizmetFaturasi.fatura_turu == "GELIR",
        )
        for har in tahsilat:
            belge = (getattr(har, "belge_no", None) or "").strip()
            kaydet(har.id, satis.get(belge, set()) | hizmet.get(belge, set()))
    if odeme:
        belgeler = {(getattr(h, "belge_no", None) or "").strip() for h in odeme}
        belgeler.discard("")
        alis = _no_cari(session, AlisFaturasi.fatura_no, AlisFaturasi.cari_id, belgeler)
        hizmet = _no_cari(
            session,
            HizmetFaturasi.fatura_no,
            HizmetFaturasi.cari_id,
            belgeler,
            HizmetFaturasi.fatura_turu == "GIDER",
        )
        for har in odeme:
            belge = (getattr(har, "belge_no", None) or "").strip()
            kaydet(har.id, alis.get(belge, set()) | hizmet.get(belge, set()))


def _iade_carileri(session: Session, gruplar: dict, kaydet) -> None:
    from database.models.satis_iade_faturasi import SatisIadeFaturasi

    satirlar = gruplar.get("SATIŞ İADE ÖDEMESİ") or []
    if not satirlar:
        return
    belgeler = {(getattr(h, "belge_no", None) or "").strip() for h in satirlar}
    belgeler.discard("")
    # Ayrı iade ödeme belgesi: «iade no-O1» → iade no
    ana = {b: re.sub(r"-O\d+$", "", b) for b in belgeler}
    iade = _no_cari(session, SatisIadeFaturasi.iade_no, SatisIadeFaturasi.cari_id, belgeler | set(ana.values()))
    for har in satirlar:
        belge = (getattr(har, "belge_no", None) or "").strip()
        kaydet(har.id, iade.get(belge) or iade.get(ana.get(belge, ""), set()))


def _gider_carileri(session: Session, gruplar: dict, kaydet) -> None:
    satirlar = gruplar.get("GİDER FİŞİ") or []
    if not satirlar:
        return
    belgeler = {(getattr(h, "belge_no", None) or "").strip() for h in satirlar}
    belgeler.discard("")
    kumeler = _gider_belge_carileri(session, belgeler) if belgeler else {}
    for har in satirlar:
        belge = (getattr(har, "belge_no", None) or "").strip()
        kaydet(har.id, kumeler.get(belge, set()))


def _no_cari(session: Session, no_kolon, cari_kolon, belgeler: set[str], *ek) -> dict[str, set[int]]:
    sonuc: dict[str, set[int]] = {}
    if not belgeler:
        return sonuc
    sorgu = select(no_kolon, cari_kolon).where(no_kolon.in_(belgeler))
    for kosul in ek:
        sorgu = sorgu.where(kosul)
    for no, cid in session.execute(sorgu):
        if cid:
            sonuc.setdefault(no, set()).add(int(cid))
    return sonuc


def _gider_belge_carileri(session: Session, belgeler: set[str]) -> dict[str, set[int]]:
    from database.masraf_dagitim_service import KAYNAK_GIDER_FISI
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.cari import CariIslem
    from database.models.finans import GiderFisi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.masraf_dagitim import MasrafDagitim, MasrafDagitimSatiri

    fisler = list(session.scalars(select(GiderFisi).where(GiderFisi.belge_no.in_(belgeler))))
    out: dict[str, set[int]] = {f.belge_no: set() for f in fisler}
    if not fisler:
        return out
    by_id = {int(f.id): f for f in fisler}
    dagitimlar = list(
        session.execute(
            select(MasrafDagitim.id, MasrafDagitim.kaynak_id, MasrafDagitim.kaynak_cari_id).where(
                MasrafDagitim.kaynak_turu == KAYNAK_GIDER_FISI,
                MasrafDagitim.kaynak_id.in_(list(by_id)),
            )
        )
    )
    dag_belge: dict[int, str] = {}
    for did, kid, kcid in dagitimlar:
        fis = by_id.get(int(kid))
        if fis is None:
            continue
        dag_belge[int(did)] = fis.belge_no
        if kcid:
            out[fis.belge_no].add(int(kcid))
    if dag_belge:
        for did, cid in session.execute(
            select(MasrafDagitimSatiri.dagitim_id, AlisFaturasi.cari_id)
            .join(AlisFaturasi, AlisFaturasi.id == MasrafDagitimSatiri.alis_fatura_id)
            .where(MasrafDagitimSatiri.dagitim_id.in_(list(dag_belge)))
        ):
            belge = dag_belge.get(int(did))
            if belge and cid:
                out[belge].add(int(cid))

    bagli = [
        (f, (f.bagli_belge_no or "").strip())
        for f in fisler
        if not out[f.belge_no] and (f.bagli_belge_no or "").strip()
    ]
    if bagli:
        nolar = {b for _, b in bagli}
        alis = _no_cari(session, AlisFaturasi.fatura_no, AlisFaturasi.cari_id, nolar)
        hizmet = _no_cari(
            session,
            HizmetFaturasi.fatura_no,
            HizmetFaturasi.cari_id,
            nolar,
            HizmetFaturasi.fatura_turu == "GIDER",
        )
        for fis, belge in bagli:
            bulunan = alis.get(belge) or hizmet.get(belge) or set()
            if alis.get(belge) and hizmet.get(belge) and alis[belge] != hizmet[belge]:
                out[fis.belge_no] |= alis[belge] | hizmet[belge]
            else:
                out[fis.belge_no] |= bulunan

    kalan = [
        f.belge_no
        for f in fisler
        if not out[f.belge_no] and (f.gider_turu or "").upper() not in ("POS_KOMISYON", "POS_KESINTI")
    ]
    if kalan:
        for belge, cid in session.execute(
            select(CariIslem.belge_no, CariIslem.cari_id).where(
                CariIslem.belge_no.in_(kalan),
                CariIslem.islem_turu == "Gider",
            )
        ):
            if cid:
                out[belge].add(int(cid))
    return out


def _unvan_haritasi(session: Session, idler: set[int]) -> tuple[dict[int, str], set[int]]:
    from database.models.cari import Cari

    if not idler:
        return {}, set()
    aktif: dict[int, str] = {}
    for cid, unvan, silindi in session.execute(
        select(Cari.id, Cari.unvan, Cari.is_deleted).where(Cari.id.in_(idler))
    ):
        ad = (unvan or "").strip()
        if silindi or not ad:
            continue
        aktif[int(cid)] = ad
    eksik = idler - set(aktif)
    if not eksik:
        return aktif, set()
    yonlenen, coklu = _birlesim_hedefleri(session, eksik)
    if yonlenen:
        for cid, unvan, silindi in session.execute(
            select(Cari.id, Cari.unvan, Cari.is_deleted).where(Cari.id.in_(set(yonlenen.values())))
        ):
            ad = (unvan or "").strip()
            if not silindi and ad:
                aktif[int(cid)] = ad
        for eski, hedef in yonlenen.items():
            if hedef in aktif:
                aktif[eski] = aktif[hedef]
    return aktif, coklu


def _birlesim_hedefleri(session: Session, eski_idler: set[int]) -> tuple[dict[int, int], set[int]]:
    if not eski_idler or not inspect(session.connection()).has_table("cari_birlesim_yonlendirme"):
        return {}, set()
    sorgu = text(
        "select eski_cari_id, hedef_cari_id from cari_birlesim_yonlendirme "
        "where eski_cari_id in :idler"
    ).bindparams(bindparam("idler", expanding=True))
    grup: dict[int, set[int]] = {}
    for eski, hedef in session.execute(sorgu, {"idler": list(eski_idler)}):
        if hedef:
            grup.setdefault(int(eski), set()).add(int(hedef))
    tek = {eski: next(iter(hedefler)) for eski, hedefler in grup.items() if len(hedefler) == 1}
    coklu = {eski for eski, hedefler in grup.items() if len(hedefler) > 1}
    return tek, coklu
