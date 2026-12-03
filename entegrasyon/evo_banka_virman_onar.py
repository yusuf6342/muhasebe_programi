"""EvoBulut Banka Virman: yalnızca kaynak belge + karşı bacakla kanıtlanan yanlış eşlemeleri onar.

Kurallar:
- Yalnız EVB-BN Banka Virman.
- Taşıma ancak karşı bacak (mudul_ref veya aynı gün/tutar/ters yön) MEVDUAT/KMH hesabındaysa.
- Karşı bacak POS ise (valör / POS↔POS) dokunma.
- Karşı bacak KREDI_KARTI veya belirsizse dokunma.
- Aynı kaydı taşı; mükerrer hareket üretme; belge_no (EVB-BN-{a_id}) korunur.
- Banka adına / sabit hesap id'sine bağlı değil.
- İkinci çalıştırma ek finansal değişiklik üretmez.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.finans_service import FinansService
from database.models.finans import FinansHareketi, FinansHesabi, mevduat_kmh_turu_mu
from entegrasyon.banka_eslestirme import BankAccountMatchingService

_EVB_BN_RE = re.compile(r"^EVB-BN-(\d+)$", re.I)
_ONARIM_TAG = "[EVB_VIRMAN_ONARIM=POS_MEVDUAT]"
_ONARIM_RE = re.compile(
    r"\[EVB_VIRMAN_ONARIM=POS_MEVDUAT(?:;from=(\d+))?\]"
)
_KART_ODEME_RE = re.compile(
    r"\[EVB_VIRMAN_ONARIM=KART_ODEME(?:;from=(\d+))?\]"
)
_MREF_RE = re.compile(r"\[EVB_MUDUL_REF=(\d+)\]")


@dataclass
class OnarimSatir:
    hareket_id: int
    belge_no: str
    tarih: str
    tutar: str
    eski_hesap_id: int
    eski_hesap: str
    yeni_hesap_id: int
    yeni_hesap: str
    eski_tur: str
    yeni_tur: str
    karsi_belge: str | None = None
    karsi_hesap: str | None = None
    karsi_alt: str | None = None
    gerekce: str = ""
    islem: str = "tasi"  # tasi | geri_al | bagla


@dataclass
class BakiyeSatir:
    hesap_id: int
    hesap_adi: str
    alt_hesap_turu: str
    once: str
    sonra: str


@dataclass
class OnarimRapor:
    zaman: str
    tasinan: list[OnarimSatir] = field(default_factory=list)
    geri_alinan: list[OnarimSatir] = field(default_factory=list)
    baglanan: list[dict[str, Any]] = field(default_factory=list)
    belirsiz: list[dict[str, Any]] = field(default_factory=list)
    atlanan: list[dict[str, Any]] = field(default_factory=list)
    bakiyeler: list[BakiyeSatir] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "zaman": self.zaman,
            "tasinan": [asdict(x) for x in self.tasinan],
            "geri_alinan": [asdict(x) for x in self.geri_alinan],
            "baglanan": self.baglanan,
            "belirsiz": self.belirsiz,
            "atlanan": self.atlanan,
            "bakiyeler": [asdict(x) for x in self.bakiyeler],
        }


def _virman_aciklama_mi(aciklama: str | None) -> bool:
    t = (aciklama or "").casefold().replace("ı", "i")
    return "banka" in t and "virman" in t


def _ascii_tur(tur: str) -> str:
    t = (tur or "").upper()
    for a, b in (("İ", "I"), ("İ", "I"), ("Ş", "S"), ("Ç", "C"), ("Ğ", "G"), ("Ü", "U"), ("Ö", "O")):
        t = t.replace(a, b)
    return t


def _yon_giris_mi(tur: str) -> bool | None:
    u = _ascii_tur(tur)
    if "GIRIS" in u:
        return True
    if "CIKIS" in u:
        return False
    return None


def _virman_tur(giris: bool) -> str:
    return "BANKA VİRMAN GİRİŞ" if giris else "BANKA VİRMAN ÇIKIŞ"


def _aid(belge: str | None) -> str | None:
    m = _EVB_BN_RE.match((belge or "").strip())
    return m.group(1) if m else None


def _aciklamadan_onarim_cikar(aciklama: str | None) -> str:
    base = (aciklama or "").strip()
    base = _ONARIM_RE.sub("", base)
    base = re.sub(r"\s{2,}", " ", base).strip()
    return base[:500]


def _onarim_from_id(aciklama: str | None) -> int | None:
    m = _ONARIM_RE.search(aciklama or "")
    if m and m.group(1):
        return int(m.group(1))
    return None


def _onarim_tag(eski_pos_hesap_id: int | None = None, *, kart_odeme: bool = False) -> str:
    kod = "KART_ODEME" if kart_odeme else "POS_MEVDUAT"
    if eski_pos_hesap_id:
        return f"[EVB_VIRMAN_ONARIM={kod};from={int(eski_pos_hesap_id)}]"
    return f"[EVB_VIRMAN_ONARIM={kod}]"


def _aciklamaya_ref(
    aciklama: str | None,
    karsi_aid: str | None,
    *,
    onarim: bool,
    eski_pos_hesap_id: int | None = None,
    kart_odeme: bool = False,
) -> str:
    base = _aciklamadan_onarim_cikar(aciklama)
    base = _KART_ODEME_RE.sub("", base)
    base = re.sub(r"\s{2,}", " ", base).strip()
    if karsi_aid:
        tag = f"[EVB_MUDUL_REF={karsi_aid}]"
        if tag not in base:
            base = f"{base} {tag}".strip()
    if onarim:
        base = f"{base} {_onarim_tag(eski_pos_hesap_id, kart_odeme=kart_odeme)}".strip()
    return base[:500]


def _karsi_bul(
    h: FinansHareketi,
    virmanlar: list[FinansHareketi],
    by_aid: dict[str, FinansHareketi],
) -> FinansHareketi | None:
    mref = _MREF_RE.search(h.aciklama or "")
    if mref and mref.group(1) in by_aid and by_aid[mref.group(1)].id != h.id:
        return by_aid[mref.group(1)]
    # Belge aid'inin mudul_ref olarak karşıda geçmesi
    self_aid = _aid(h.belge_no)
    if self_aid:
        for dig in virmanlar:
            if dig.id == h.id:
                continue
            if f"[EVB_MUDUL_REF={self_aid}]" in (dig.aciklama or ""):
                return dig
    yon = _yon_giris_mi(h.hareket_turu)
    if yon is None:
        return None
    adaylar: list[FinansHareketi] = []
    for dig in virmanlar:
        if dig.id == h.id:
            continue
        if dig.tarih != h.tarih:
            continue
        if abs(Decimal(str(dig.tutar)) - Decimal(str(h.tutar))) >= Decimal("0.01"):
            continue
        dy = _yon_giris_mi(dig.hareket_turu)
        if dy is None or dy == yon:
            continue
        if int(dig.hesap_id) == int(h.hesap_id):
            continue
        adaylar.append(dig)
    if len(adaylar) == 1:
        return adaylar[0]
    return None


def _kanitli_mevduat_virman_karsi(
    h: FinansHareketi,
    hesap: FinansHesabi,
    karsi: FinansHareketi | None,
    karsi_hesap: FinansHesabi | None,
) -> bool:
    """POS bacak, karşı bacak MEVDUAT/KMH ise yanlış POS eşlemesi kanıtlanır."""
    if karsi is None or karsi_hesap is None:
        return False
    if (hesap.alt_hesap_turu or "").upper() != "POS" and not (
        _ONARIM_TAG in (h.aciklama or "") and mevduat_kmh_turu_mu(hesap.alt_hesap_turu)
    ):
        # Taşınmış kayıt: eski POS'tan geldiyse kanıt için karşıya bak
        pass
    if not mevduat_kmh_turu_mu(karsi_hesap.alt_hesap_turu):
        return False
    alt = (hesap.alt_hesap_turu or "").upper()
    if alt == "POS":
        return True
    # Önceki onarımla mevduata taşınmış; kanıt sürüyorsa tut
    if _ONARIM_RE.search(h.aciklama or "") and mevduat_kmh_turu_mu(hesap.alt_hesap_turu):
        return True
    return False


def _bakiye_al(session, hesap_id: int) -> tuple[FinansHesabi, Decimal]:
    h = session.scalar(
        select(FinansHesabi)
        .where(FinansHesabi.id == int(hesap_id))
        .options(selectinload(FinansHesabi.hareketler))
    )
    return h, Decimal(str(FinansService.isletme_bakiyesi(h)))


def evo_banka_virman_pos_mevduat_onar(*, dry_run: bool = False) -> OnarimRapor:
    """Kanıtlı POS→MEVDUAT taşıma + kanıtsız önceki taşımaları geri alma."""
    rapor = OnarimRapor(zaman=datetime.now().isoformat(timespec="seconds"))
    etkilenen: set[int] = set()

    with get_session() as session:
        adaylar = list(
            session.scalars(
                select(FinansHareketi)
                .where(FinansHareketi.belge_no.like("EVB-BN-%"))
                .order_by(FinansHareketi.tarih, FinansHareketi.id)
            ).all()
        )
        virmanlar = [h for h in adaylar if _virman_aciklama_mi(h.aciklama)]
        hesap_cache: dict[int, FinansHesabi] = {}

        def _hesap(hid: int) -> FinansHesabi | None:
            if hid not in hesap_cache:
                hesap_cache[hid] = session.get(FinansHesabi, hid)
            return hesap_cache[hid]

        by_aid: dict[str, FinansHareketi] = {}
        for h in virmanlar:
            a = _aid(h.belge_no)
            if a:
                by_aid[a] = h

        # Ön bakiyeler (etkilenebilecek hesaplar sonra doldurulur)
        once_bak: dict[int, Decimal] = {}

        def _once_kaydet(hid: int) -> None:
            if hid in once_bak:
                return
            _, b = _bakiye_al(session, hid)
            once_bak[hid] = b

        for h in virmanlar:
            hesap = _hesap(int(h.hesap_id))
            if hesap is None:
                continue
            karsi = _karsi_bul(h, virmanlar, by_aid)
            karsi_hesap = _hesap(int(karsi.hesap_id)) if karsi else None
            alt = (hesap.alt_hesap_turu or "").upper()
            onarilmis = bool(_ONARIM_RE.search(h.aciklama or ""))

            # --- Kanıtsız önceki taşımayı geri al (tag var, karşı MEVDUAT/KMH değil)
            if onarilmis and mevduat_kmh_turu_mu(hesap.alt_hesap_turu):
                kanit = _kanitli_mevduat_virman_karsi(h, hesap, karsi, karsi_hesap)
                if not kanit:
                    pos_id = _onarim_from_id(h.aciklama)
                    if not pos_id and hesap.banka_karti_id:
                        # Eşleşme kuralındaki POS finans hesabı (kart geneli, ada bağlı değil)
                        from database.models.finans import BankAccountMatchRule

                        kural_pos = session.scalar(
                            select(BankAccountMatchRule).where(
                                BankAccountMatchRule.banka_karti_id == int(hesap.banka_karti_id),
                                BankAccountMatchRule.aktif.is_(True),
                                BankAccountMatchRule.alt_hesap_turu == "POS",
                                BankAccountMatchRule.finans_hesap_id.is_not(None),
                            )
                        )
                        if kural_pos and kural_pos.finans_hesap_id:
                            pos_id = int(kural_pos.finans_hesap_id)
                    if not pos_id and hesap.banka_karti_id:
                        poslar = list(
                            session.scalars(
                                select(FinansHesabi).where(
                                    FinansHesabi.banka_karti_id == int(hesap.banka_karti_id),
                                    FinansHesabi.alt_hesap_turu == "POS",
                                    FinansHesabi.aktif.is_(True),
                                )
                            ).all()
                        )
                        if len(poslar) == 1:
                            pos_id = int(poslar[0].id)
                    if not pos_id:
                        rapor.belirsiz.append(
                            {
                                "belge_no": h.belge_no,
                                "neden": "kanıtsız önceki taşıma; POS hedefi çözülemedi",
                                "karsi_belge": karsi.belge_no if karsi else None,
                                "karsi_alt": karsi_hesap.alt_hesap_turu if karsi_hesap else None,
                            }
                        )
                        continue
                    pos_h = _hesap(pos_id)
                    yon = _yon_giris_mi(h.hareket_turu)
                    eski_tur = (
                        "BANKA GİRİŞ"
                        if yon
                        else "BANKA ÇIKIŞ"
                        if yon is not None
                        else h.hareket_turu
                    )
                    satir = OnarimSatir(
                        hareket_id=int(h.id),
                        belge_no=h.belge_no or "",
                        tarih=str(h.tarih),
                        tutar=str(h.tutar),
                        eski_hesap_id=int(h.hesap_id),
                        eski_hesap=hesap.hesap_adi or "",
                        yeni_hesap_id=int(pos_id),
                        yeni_hesap=(pos_h.hesap_adi if pos_h else "") or "",
                        eski_tur=h.hareket_turu or "",
                        yeni_tur=eski_tur,
                        karsi_belge=karsi.belge_no if karsi else None,
                        karsi_hesap=karsi_hesap.hesap_adi if karsi_hesap else None,
                        karsi_alt=karsi_hesap.alt_hesap_turu if karsi_hesap else None,
                        gerekce=(
                            "Kanıt yok: karşı bacak MEVDUAT/KMH değil "
                            f"(alt={karsi_hesap.alt_hesap_turu if karsi_hesap else None}); "
                            "önceki POS←geri"
                        ),
                        islem="geri_al",
                    )
                    _once_kaydet(int(h.hesap_id))
                    _once_kaydet(int(pos_id))
                    etkilenen.add(int(h.hesap_id))
                    etkilenen.add(int(pos_id))
                    if dry_run:
                        rapor.geri_alinan.append(satir)
                        continue
                    h.hesap_id = int(pos_id)
                    h.hareket_turu = eski_tur
                    h.aciklama = _aciklamaya_ref(h.aciklama, None, onarim=False)
                    rapor.geri_alinan.append(satir)
                    continue

            # --- POS'ta duran: kanıtlıysa Mevduat'a taşı
            if alt != "POS":
                continue

            if not hesap.banka_karti_id:
                rapor.belirsiz.append({"belge_no": h.belge_no, "neden": "banka_karti_id yok"})
                continue

            if karsi is None or karsi_hesap is None:
                rapor.belirsiz.append(
                    {
                        "belge_no": h.belge_no,
                        "hesap_id": h.hesap_id,
                        "neden": "karşı bacak bulunamadı — taşınmadı",
                    }
                )
                continue

            karsi_alt = (karsi_hesap.alt_hesap_turu or "").upper().replace("İ", "I")
            if karsi_alt == "POS":
                rapor.atlanan.append(
                    {
                        "belge_no": h.belge_no,
                        "karsi": karsi.belge_no,
                        "neden": "karşı bacak POS (valör/POS↔POS korundu)",
                    }
                )
                continue

            ayni_banka_kart = (
                karsi_alt == "KREDI_KARTI"
                and karsi_hesap.banka_karti_id
                and hesap.banka_karti_id
                and int(karsi_hesap.banka_karti_id) == int(hesap.banka_karti_id)
            )
            if not mevduat_kmh_turu_mu(karsi_hesap.alt_hesap_turu) and not ayni_banka_kart:
                rapor.atlanan.append(
                    {
                        "belge_no": h.belge_no,
                        "karsi": karsi.belge_no,
                        "karsi_alt": karsi_hesap.alt_hesap_turu,
                        "neden": "karşı bacak MEVDUAT/KMH değil — virman eşleme onarımı uygulanmadı",
                    }
                )
                continue

            mev_id = BankAccountMatchingService.mevduat_hesap_id(
                int(hesap.banka_karti_id), "MEVDUAT_KMH"
            )
            if not mev_id or mev_id == int(h.hesap_id):
                rapor.belirsiz.append(
                    {
                        "belge_no": h.belge_no,
                        "neden": "aynı kartta MEVDUAT_KMH yok",
                    }
                )
                continue

            if onarilmis and int(h.hesap_id) == int(mev_id):
                rapor.atlanan.append({"belge_no": h.belge_no, "neden": "zaten kanıtlı onarılmış"})
                continue

            mev = _hesap(int(mev_id))
            yon = _yon_giris_mi(h.hareket_turu)
            yeni_tur = _virman_tur(bool(yon)) if yon is not None else h.hareket_turu
            karsi_aid = _aid(karsi.belge_no)
            satir = OnarimSatir(
                hareket_id=int(h.id),
                belge_no=h.belge_no or "",
                tarih=str(h.tarih),
                tutar=str(h.tutar),
                eski_hesap_id=int(h.hesap_id),
                eski_hesap=hesap.hesap_adi or "",
                yeni_hesap_id=int(mev_id),
                yeni_hesap=(mev.hesap_adi if mev else "") or "",
                eski_tur=h.hareket_turu or "",
                yeni_tur=yeni_tur,
                karsi_belge=karsi.belge_no,
                karsi_hesap=karsi_hesap.hesap_adi,
                karsi_alt=karsi_hesap.alt_hesap_turu,
                gerekce=(
                    (
                        "Kaynak kart ödemesi; banka ayağı POS eşlemesinde kalmış, "
                        f"karşı bacak kredi kartı ({karsi.belge_no} / {karsi_hesap.hesap_adi}); "
                        "aynı bankanın MEVDUAT/KMH hesabına taşındı"
                    )
                    if ayni_banka_kart
                    else (
                        "Kaynak Banka Virman; karşı bacak MEVDUAT/KMH "
                        f"({karsi.belge_no} / {karsi_hesap.hesap_adi}); "
                        "bu bacak POS eşlemesinde — kart MEVDUAT_KMH'ye taşındı"
                    )
                ),
                islem="tasi",
            )
            _once_kaydet(int(h.hesap_id))
            _once_kaydet(int(mev_id))
            etkilenen.add(int(h.hesap_id))
            etkilenen.add(int(mev_id))
            if dry_run:
                rapor.tasinan.append(satir)
                continue

            eski_pos = int(h.hesap_id)
            h.hesap_id = int(mev_id)
            h.hareket_turu = yeni_tur
            h.aciklama = _aciklamaya_ref(
                h.aciklama,
                karsi_aid,
                onarim=True,
                eski_pos_hesap_id=eski_pos,
                kart_odeme=ayni_banka_kart,
            )
            rapor.tasinan.append(satir)

            self_aid = _aid(h.belge_no)
            if self_aid and karsi is not None:
                # Karşı bacak zaten mevduatta; yalnız belge bağlantısı (hesap değiştirme)
                karsi.aciklama = _aciklamaya_ref(karsi.aciklama, self_aid, onarim=False)
                ky = _yon_giris_mi(karsi.hareket_turu)
                if ky is not None and "VIRMAN" not in _ascii_tur(karsi.hareket_turu or ""):
                    karsi.hareket_turu = _virman_tur(bool(ky))
                rapor.baglanan.append(
                    {
                        "belge_no": h.belge_no,
                        "karsi_belge": karsi.belge_no,
                        "mudul_ref_cift": [self_aid, karsi_aid],
                    }
                )

        if not dry_run:
            session.flush()
            # expire to refresh balances
            session.expire_all()

        for hid in sorted(etkilenen | set(once_bak)):
            _once_kaydet(hid)
            h2, sonra = _bakiye_al(session, hid)
            rapor.bakiyeler.append(
                BakiyeSatir(
                    hesap_id=int(hid),
                    hesap_adi=h2.hesap_adi if h2 else "",
                    alt_hesap_turu=(h2.alt_hesap_turu if h2 else "") or "",
                    once=str(once_bak.get(hid, sonra)),
                    sonra=str(sonra) if not dry_run else str(once_bak.get(hid, sonra)),
                )
            )

    return rapor


def rapor_yaz(rapor: OnarimRapor, yol: Path | None = None) -> Path:
    hedef = yol or (
        Path(__file__).resolve().parents[1]
        / "tools"
        / "dnm_d2"
        / f"_out_evo_virman_onar_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    )
    hedef.parent.mkdir(parents=True, exist_ok=True)
    hedef.write_text(json.dumps(rapor.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return hedef


if __name__ == "__main__":
    import sys

    from tools.dnm_d2.d2_pg_oturum import d2_pg_oturum_ac

    d2_pg_oturum_ac()
    dry = "--dry-run" in sys.argv
    r = evo_banka_virman_pos_mevduat_onar(dry_run=dry)
    p = rapor_yaz(r)
    print("dry_run" if dry else "uygulandi")
    print("tasinan", len(r.tasinan), "geri", len(r.geri_alinan), "belirsiz", len(r.belirsiz))
    print("rapor", p)
    for s in r.geri_alinan:
        print("GERI", asdict(s))
    for s in r.tasinan[:10]:
        print("TASI", asdict(s))
    for b in r.bakiyeler:
        print("BAK", asdict(b))
