"""EvoBulut banka hareketi (EVB-BN-*): önizleme, kalıcı silme, banka hesabı düzeltme.

Banka adına / belge önekine özel dar çözüm yok — hareket_id veya belge_no ile çalışır.
Silmede yeniden aktarım engeli yazılır; mükerrer ters kayıt üretilmez.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from database.access import yazma_zorunlu
from database.database import get_session
from database.evo_belge_engel_service import evo_belge_engel_yaz
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi

_EVB_BN_RE = re.compile(r"^EVB-BN-(\d+)$", re.I)
_MREF_RE = re.compile(r"\[EVB_MUDUL_REF=(\d+)\]")


def _aid(belge: str | None) -> str | None:
    m = _EVB_BN_RE.match((belge or "").strip())
    return m.group(1) if m else None


def evo_banka_hareket_onizleme(*, hareket_id: int | None = None, belge_no: str | None = None) -> dict[str, Any]:
    """Seçili banka hareketinin kimlik, hesap ve bağlı kayıt özeti."""
    with get_session() as session:
        h = None
        if hareket_id:
            h = session.get(FinansHareketi, int(hareket_id))
        elif belge_no:
            h = session.scalar(
                select(FinansHareketi).where(FinansHareketi.belge_no == (belge_no or "").strip())
            )
        if h is None:
            return {"bulundu": False}
        hesap = session.get(FinansHesabi, int(h.hesap_id))
        kart = session.get(BankaKarti, hesap.banka_karti_id) if hesap and hesap.banka_karti_id else None
        bagli: list[dict[str, Any]] = []
        belge = (h.belge_no or "").strip()
        aid = _aid(belge)
        # Eş cari BNC
        if aid:
            from database.models.cari import CariIslem

            bnc = f"EVB-BNC-{aid}"
            for ci in session.scalars(select(CariIslem).where(CariIslem.belge_no == bnc)).all():
                bagli.append(
                    {
                        "tur": "cari_islem",
                        "id": int(ci.id),
                        "belge_no": bnc,
                        "aciklama": f"{ci.islem_turu} cari_id={ci.cari_id}",
                    }
                )
            # Virman karşı bacak
            mref = _MREF_RE.search(h.aciklama or "")
            if mref:
                karsi_no = f"EVB-BN-{mref.group(1)}"
                kh = session.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == karsi_no))
                if kh and kh.id != h.id:
                    bagli.append(
                        {
                            "tur": "virman_karsi",
                            "id": int(kh.id),
                            "belge_no": karsi_no,
                            "hesap_id": int(kh.hesap_id),
                            "tutar": str(kh.tutar),
                        }
                    )
        return {
            "bulundu": True,
            "hareket": {
                "id": int(h.id),
                "belge_no": belge,
                "tarih": h.tarih,
                "hareket_turu": h.hareket_turu,
                "tutar": Decimal(str(h.tutar)),
                "aciklama": h.aciklama or "",
                "hesap_id": int(h.hesap_id),
                "hesap_adi": (hesap.hesap_adi if hesap else "") or "",
                "alt_hesap_turu": (hesap.alt_hesap_turu if hesap else "") or "",
                "banka_adi": (kart.banka_adi if kart else "") or "",
                "banka_karti_id": int(kart.id) if kart else None,
            },
            "bagli": bagli,
            "evo_aid": aid,
        }


def evo_banka_hareket_sil(
    *,
    hareket_id: int | None = None,
    belge_no: str | None = None,
    neden: str | None = None,
    virman_karsiyi_de_sil: bool = False,
) -> dict[str, Any]:
    """EVB banka hareketini kalıcı siler; yeniden aktarımı engeller.

    Varsayılan: yalnız seçilen bacak + eş EVB-BNC. Virman karşı bacak yalnızca
    açıkça istendiğinde silinir (yanlışlıkla çift silmeyi önlemek için).
    """
    yazma_zorunlu(
        "finans_duzenleme",
        "iptal",
        mesaj="Banka evrakı silmek için finans düzenleme / iptal yetkisi gerekir.",
    )
    from database.deleted_record_service import AuditDeleteService
    from database.muhasebe_service import kapali_donem_zorunlu_degil

    oniz = evo_banka_hareket_onizleme(hareket_id=hareket_id, belge_no=belge_no)
    if not oniz.get("bulundu"):
        raise ValueError("Hareket bulunamadı; zaten silinmiş olabilir.")
    har = oniz["hareket"]
    from database.kredi_erisim_service import hareketten_coz

    if hareketten_coz(int(har["id"])):
        raise ValueError("Krediye bağlı hareket tek başına silinemez. Bağlı kredi ödemesini iptal edin.")
    neden_t = (neden or "Evo banka hareketi silindi").strip() or "Evo banka hareketi silindi"
    AuditDeleteService.schema_hazirla()

    with get_session() as session:
        h = session.get(FinansHareketi, int(har["id"]))
        if h is None:
            raise ValueError("Hareket bulunamadı; zaten silinmiş olabilir.")
        kapali_donem_zorunlu_degil(session, h.tarih, h.hareket_turu or "Banka")
        belge = (h.belge_no or "").strip()
        aid = _aid(belge)
        snap: dict[str, Any] = {
            "entity": {
                "id": int(h.id),
                "belge_no": belge,
                "hesap_id": int(h.hesap_id),
                "tarih": str(h.tarih),
                "tutar": str(h.tutar),
                "hareket_turu": h.hareket_turu,
            },
            "related": [],
        }
        silinen_belgeler = [belge]

        # Eş cari BNC
        if aid:
            from database.models.cari import CariIslem
            from database.acik_kalem_service import AcikKalemService

            bnc = f"EVB-BNC-{aid}"
            for ci in list(session.scalars(select(CariIslem).where(CariIslem.belge_no == bnc)).all()):
                snap["related"].append({"type": "cari_islem", "id": int(ci.id), "belge_no": bnc})
                AcikKalemService.belge_kalemlerini_sil(
                    session, bnc, int(ci.cari_id), neden=neden_t
                )
                session.delete(ci)
                silinen_belgeler.append(bnc)
                evo_belge_engel_yaz(
                    session, belge_no=bnc, belge_turu="Tahsilat/Ödeme", neden=neden_t
                )

            if virman_karsiyi_de_sil:
                mref = _MREF_RE.search(h.aciklama or "")
                if mref:
                    karsi_no = f"EVB-BN-{mref.group(1)}"
                    kh = session.scalar(
                        select(FinansHareketi).where(FinansHareketi.belge_no == karsi_no)
                    )
                    if kh is not None and kh.id != h.id:
                        snap["related"].append(
                            {"type": "virman_karsi", "id": int(kh.id), "belge_no": karsi_no}
                        )
                        session.delete(kh)
                        silinen_belgeler.append(karsi_no)
                        evo_belge_engel_yaz(
                            session, belge_no=karsi_no, belge_turu="Banka", neden=neden_t
                        )

        session.delete(h)
        evo_belge_engel_yaz(session, belge_no=belge, belge_turu="Banka", neden=neden_t)
        session.flush()
        AuditDeleteService.log_cancel_snapshot(
            "evo_banka_hareket",
            belge,
            reason=neden_t,
            note="Evo banka hareketi silindi",
            snapshot=snap,
            record_code=belge,
            amount=Decimal(str(har["tutar"])),
            module="finans",
            session=session,
        )
    return {"silinen_belgeler": silinen_belgeler, "hareket_id": int(har["id"])}


def evo_banka_hareket_hesap_duzelt(
    *,
    hareket_id: int,
    yeni_hesap_id: int,
    gerekce: str | None = None,
) -> dict[str, Any]:
    """Yanlış banka hesabına yazılmış EVB hareketinin hesap_id'sini düzeltir (ikinci kayıt üretmez)."""
    yazma_zorunlu("finans_duzenleme", mesaj="Banka hareketi düzeltmek için finans yetkisi gerekir.")
    with get_session() as session:
        h = session.get(FinansHareketi, int(hareket_id))
        if h is None:
            raise ValueError("Hareket bulunamadı.")
        yeni = session.get(FinansHesabi, int(yeni_hesap_id))
        if yeni is None or not yeni.aktif:
            raise ValueError("Hedef hesap bulunamadı veya pasif.")
        eski_id = int(h.hesap_id)
        if eski_id == int(yeni_hesap_id):
            return {"degisti": False, "hesap_id": eski_id}
        tag = f"[BANKA_HESAP_DUZELT={eski_id}->{int(yeni_hesap_id)}]"
        ack = (h.aciklama or "").strip()
        if tag not in ack:
            notu = (gerekce or "").strip()
            ack = f"{ack} {tag}" + (f" {notu}" if notu else "")
        h.hesap_id = int(yeni_hesap_id)
        h.aciklama = ack[:500]
        session.flush()
        return {
            "degisti": True,
            "eski_hesap_id": eski_id,
            "yeni_hesap_id": int(yeni_hesap_id),
            "belge_no": h.belge_no,
            "tarih": str(h.tarih),
            "tutar": str(h.tutar),
        }


def evo_banka_tahsilat_fatura_yeniden_bagla(
    *,
    banka_belge_no: str,
    hedef_fatura_no: str,
    yeni_hesap_id: int | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Yanlış bankaya/FIFO'ya düşmüş EVB tahsilatı: hesap düzelt + kapatmayı hedef faturaya taşı.

    Yeni banka/cari satırı üretmez; mevcut EVB-BN / EVB-BNC kimlikleri korunur.
    """
    yazma_zorunlu(
        "finans_duzenleme",
        mesaj="Tahsilat-fatura yeniden bağlama için finans düzenleme yetkisi gerekir.",
    )
    from database.acik_kalem_service import AcikKalemService
    from database.models.cari import CariIslem, SatisHareketi
    from database.models.satis_faturasi import SatisFaturasi

    bn = (banka_belge_no or "").strip()
    fat_no = (hedef_fatura_no or "").strip()
    if not bn or not fat_no:
        raise ValueError("Banka belge no ve hedef fatura no zorunlu.")
    aid = _aid(bn)
    bnc = f"EVB-BNC-{aid}" if aid else None
    ozet: dict[str, Any] = {
        "dry_run": dry_run,
        "banka_belge": bn,
        "bnc_belge": bnc,
        "hedef_fatura": fat_no,
        "hesap_duzelt": None,
        "geri_alinan": "0",
        "kapanan": "0",
        "eski_kapatmalar": [],
    }
    with get_session() as session:
        h = session.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == bn))
        if h is None:
            raise ValueError(f"{bn} banka hareketi bulunamadı.")
        fatura = session.scalar(select(SatisFaturasi).where(SatisFaturasi.fatura_no == fat_no))
        if fatura is None:
            raise ValueError(f"{fat_no} satış faturası bulunamadı.")
        hedef_sh = session.scalar(
            select(SatisHareketi).where(
                SatisHareketi.belge_no == fat_no,
                SatisHareketi.cari_id == int(fatura.cari_id),
            )
        )
        if hedef_sh is None:
            raise ValueError(f"{fat_no} için açık kalem / satış hareketi yok.")
        ci = None
        if bnc:
            ci = session.scalar(select(CariIslem).where(CariIslem.belge_no == bnc))
        if ci is None:
            raise ValueError(f"{bnc or 'EVB-BNC'} cari tahsilat satırı bulunamadı.")
        if int(ci.cari_id) != int(fatura.cari_id):
            raise ValueError(
                f"Cari uyuşmazlığı: tahsilat cari={ci.cari_id}, fatura cari={fatura.cari_id}."
            )
        from database.models.cari import CariKapatma

        eski = list(
            session.scalars(
                select(CariKapatma).where(
                    CariKapatma.kaynak_belge_no == bnc,
                    CariKapatma.iptal.is_(False),
                )
            ).all()
        )
        ozet["eski_kapatmalar"] = [
            {
                "hedef": k.hedef_belge_no,
                "tutar": str(k.tutar),
                "id": int(k.id),
            }
            for k in eski
        ]
        tutar = Decimal(str(ci.alacak or 0)) + Decimal(str(ci.borc or 0))
        if tutar <= 0:
            tutar = Decimal(str(h.tutar or 0))
        if yeni_hesap_id is not None and int(h.hesap_id) != int(yeni_hesap_id):
            yeni = session.get(FinansHesabi, int(yeni_hesap_id))
            if yeni is None or not yeni.aktif:
                raise ValueError("Hedef banka hesabı bulunamadı veya pasif.")
            ozet["hesap_duzelt"] = {
                "eski": int(h.hesap_id),
                "yeni": int(yeni_hesap_id),
                "hesap_adi": yeni.hesap_adi,
            }
            if not dry_run:
                tag = f"[BANKA_HESAP_DUZELT={int(h.hesap_id)}->{int(yeni_hesap_id)}]"
                ack = (h.aciklama or "").strip()
                if tag not in ack:
                    h.aciklama = f"{ack} {tag} {fat_no}"[:500]
                h.hesap_id = int(yeni_hesap_id)
        if dry_run:
            ozet["plan"] = (
                f"{bnc} kapatmalarını geri al → {fat_no} (SH#{hedef_sh.id}) "
                f"{tutar} TL bağla; banka hareketi çoğaltılmaz."
            )
            return ozet
        geri = AcikKalemService.belge_geri_al(
            session, int(ci.cari_id), bnc, neden="Ayman Hallak tahsilat fatura yeniden bağlama"
        )
        ozet["geri_alinan"] = str(geri)
        sonuc = AcikKalemService.kapat(
            session,
            int(ci.cari_id),
            tutar,
            belge_no=bnc,
            kaynak_tur="TAHSILAT",
            tarih=ci.tarih or h.tarih,
            dagitim=[(int(hedef_sh.id), tutar)],
            fifo=False,
            kaynak_hareket_id=None,
            dagitim_yontem="BAGLI",
        )
        ozet["kapanan"] = str(sonuc.kapanan)
        ozet["kapatma_kalan"] = str(sonuc.kalan)
        session.flush()
        session.refresh(hedef_sh)
        session.refresh(fatura)
        hesap = session.get(FinansHesabi, int(h.hesap_id))
        if hesap is not None:
            fatura.tahsilat_hesabi = hesap.hesap_adi
            if ci is not None:
                ci.hesap_adi = hesap.hesap_adi
        fatura.tahsilat_sekli = fatura.tahsilat_sekli or "HAVALE"
        session.flush()
        ozet["fatura_tahsilat"] = str(fatura.tahsilat_tutari)
        ozet["fatura_kalan_sh"] = str(hedef_sh.kalan_acik_tutar)
        ozet["tahsilat_hesabi"] = fatura.tahsilat_hesabi
    return ozet
