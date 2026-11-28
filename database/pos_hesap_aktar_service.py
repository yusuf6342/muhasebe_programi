"""POS hesabı hareket aktarımı — mevcut kayıt kimliklerini korur (kopyalamaz).

Muhasebe fişi / yeni tahsilat / komisyon yeniden hesap üretmez.
Gerçek banka yatış hedefi (hedef_hesap_id / kmh_hesap_id) değiştirilmez.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, update

from database.access import yazma_zorunlu
from database.database import get_session
from database.models.finans import (
    FinansHareketi,
    FinansHesabi,
    GiderFisi,
    KasaMakbuzSatiri,
    KasaMakbuzu,
    PosValorKaydi,
)

SURUM = "pos_hesap_aktar_v1"
TZ = ZoneInfo("Europe/Istanbul")

# DNM_D2 — kimlikler adla değil; araç doğruladıktan sonra kullanır
KAYNAK_POS_ID_DNM_D2 = 30
HEDEF_POS_ID_DNM_D2 = 10
KAYNAK_ADI_BEKLENEN = "01 ENPARA MEHMET CAN — POS Hesabı"
HEDEF_ADI_BEKLENEN = "002  ENPARA ŞİRKET POS BAĞLI — POS Hesabı"


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _etiket(mevcut: str | None, ek: str) -> str:
    metin = (mevcut or "").strip()
    if ek in metin:
        return metin
    return f"{metin}\n{ek}".strip() if metin else ek


def _hareket_kaynak_etiket(aciklama: str | None, eski_id: int, eski_adi: str) -> str:
    etiket = f"[KAYNAK_POS={int(eski_id)}:{eski_adi}]"
    metin = (aciklama or "").strip()
    if f"[KAYNAK_POS={int(eski_id)}" in metin:
        return metin
    return f"{metin} | {etiket}".strip(" |")


def _pos_ozet(session, pos_id: int) -> dict[str, Any]:
    h = session.get(FinansHesabi, int(pos_id))
    pv_rows = list(
        session.scalars(select(PosValorKaydi).where(PosValorKaydi.pos_hesap_id == int(pos_id))).all()
    )
    fh_rows = list(
        session.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == int(pos_id))).all()
    )
    gf_n = int(
        session.scalar(select(func.count()).where(GiderFisi.finans_hesap_id == int(pos_id))) or 0
    )
    tur_fh: dict[str, dict[str, Any]] = {}
    for har in fh_rows:
        t = (har.hareket_turu or "").strip() or "?"
        slot = tur_fh.setdefault(t, {"adet": 0, "tutar": Decimal("0")})
        slot["adet"] += 1
        slot["tutar"] += _q2(har.tutar)
    pb_grp: dict[str, dict[str, Any]] = {}
    for pv in pv_rows:
        # PosValor'da PB yok; hesap PB'si
        pb = (getattr(h, "para_birimi", None) or "TRY") if h else "TRY"
        slot = pb_grp.setdefault(
            pb,
            {
                "adet": 0,
                "brut": Decimal("0"),
                "komisyon": Decimal("0"),
                "net": Decimal("0"),
                "aktarilan": Decimal("0"),
                "kalan": Decimal("0"),
            },
        )
        slot["adet"] += 1
        slot["brut"] += _q2(pv.brut_tutar)
        slot["komisyon"] += _q2(pv.komisyon_tutari)
        slot["net"] += _q2(pv.net_tutar)
        slot["aktarilan"] += _q2(getattr(pv, "gercek_yatis_tutari", None) or 0)
        slot["kalan"] += _q2(getattr(pv, "kalan_tutar", None) or 0) if hasattr(pv, "kalan_tutar") else Decimal("0")
    # kalan yoksa net - aktarılan yaklaşık
    for slot in pb_grp.values():
        if slot["kalan"] == 0 and slot["adet"]:
            slot["kalan"] = _q2(slot["net"] - slot["aktarilan"])
    return {
        "id": int(pos_id),
        "adi": (h.hesap_adi if h else None),
        "aktif": bool(h.aktif) if h else None,
        "banka_karti_id": int(h.banka_karti_id) if h and h.banka_karti_id else None,
        "pb": (getattr(h, "para_birimi", None) or "TRY") if h else None,
        "acilis": str(_q2(h.acilis_bakiyesi)) if h else None,
        "pos_valor_adet": len(pv_rows),
        "pos_valor_idler": [int(p.id) for p in pv_rows],
        "brut": str(_q2(sum((_q2(p.brut_tutar) for p in pv_rows), Decimal("0")))),
        "komisyon": str(_q2(sum((_q2(p.komisyon_tutari) for p in pv_rows), Decimal("0")))),
        "net": str(_q2(sum((_q2(p.net_tutar) for p in pv_rows), Decimal("0")))),
        "finans_hareket_adet": len(fh_rows),
        "finans_hareket_idler": [int(x.id) for x in fh_rows],
        "finans_tur": {
            k: {"adet": v["adet"], "tutar": str(_q2(v["tutar"]))} for k, v in sorted(tur_fh.items())
        },
        "gider_adet": gf_n,
        "pb_grup": {
            k: {kk: (str(_q2(vv)) if isinstance(vv, Decimal) else vv) for kk, vv in v.items()}
            for k, v in pb_grp.items()
        },
    }


def _bos_mu(session, hesap_id: int) -> bool:
    if session.scalar(
        select(FinansHareketi.id).where(FinansHareketi.hesap_id == int(hesap_id)).limit(1)
    ):
        return False
    if session.scalar(
        select(PosValorKaydi.id)
        .where(
            or_(
                PosValorKaydi.pos_hesap_id == int(hesap_id),
                PosValorKaydi.kmh_hesap_id == int(hesap_id),
                PosValorKaydi.hedef_hesap_id == int(hesap_id),
            )
        )
        .limit(1)
    ):
        return False
    if session.scalar(
        select(KasaMakbuzSatiri.id)
        .where(KasaMakbuzSatiri.finans_hesap_id == int(hesap_id))
        .limit(1)
    ):
        return False
    if session.scalar(
        select(KasaMakbuzu.id).where(KasaMakbuzu.finans_hesap_id == int(hesap_id)).limit(1)
    ):
        return False
    if session.scalar(
        select(GiderFisi.id).where(GiderFisi.finans_hesap_id == int(hesap_id)).limit(1)
    ):
        return False
    return True


def hesaplari_dogrula(
    session,
    *,
    kaynak_id: int,
    hedef_id: int,
    kaynak_adi: str | None = None,
    hedef_adi: str | None = None,
) -> tuple[FinansHesabi, FinansHesabi]:
    kaynak = session.get(FinansHesabi, int(kaynak_id))
    hedef = session.get(FinansHesabi, int(hedef_id))
    if kaynak is None:
        raise ValueError(f"Kaynak POS hesabı yok (id={kaynak_id})")
    if hedef is None:
        raise ValueError(f"Hedef POS hesabı yok (id={hedef_id})")
    if (kaynak.alt_hesap_turu or "").upper() != "POS":
        raise ValueError(f"Kaynak POS değil: {kaynak.hesap_adi!r} alt={kaynak.alt_hesap_turu}")
    if (hedef.alt_hesap_turu or "").upper() != "POS":
        raise ValueError(f"Hedef POS değil: {hedef.hesap_adi!r} alt={hedef.alt_hesap_turu}")
    if not hedef.aktif:
        raise ValueError(f"Hedef pasif: {hedef.hesap_adi!r}")
    if kaynak_adi and (kaynak.hesap_adi or "").strip() != kaynak_adi.strip():
        raise ValueError(
            f"Kaynak ad uyuşmazlığı: beklenen={kaynak_adi!r} gerçek={kaynak.hesap_adi!r}"
        )
    if hedef_adi and (hedef.hesap_adi or "").strip() != hedef_adi.strip():
        raise ValueError(
            f"Hedef ad uyuşmazlığı: beklenen={hedef_adi!r} gerçek={hedef.hesap_adi!r}"
        )
    if int(kaynak.id) == int(hedef.id):
        raise ValueError("Kaynak ve hedef aynı hesap")
    return kaynak, hedef


def pos_hesap_aktar_uygula(
    *,
    kaynak_id: int = KAYNAK_POS_ID_DNM_D2,
    hedef_id: int = HEDEF_POS_ID_DNM_D2,
    kaynak_adi: str | None = KAYNAK_ADI_BEKLENEN,
    hedef_adi: str | None = HEDEF_ADI_BEKLENEN,
    dry_run: bool = False,
    hesap_kaldir: bool = True,
) -> dict[str, Any]:
    """Kaynak POS → hedef POS; idempotent; tek transaction."""
    yazma_zorunlu("finans_duzenleme")
    zaman = datetime.now(TZ).isoformat(timespec="seconds")
    rapor: dict[str, Any] = {
        "surum": SURUM,
        "zaman": zaman,
        "dry_run": dry_run,
        "kaynak_id": int(kaynak_id),
        "hedef_id": int(hedef_id),
    }

    with get_session() as session:
        try:
            kaynak, hedef = hesaplari_dogrula(
                session,
                kaynak_id=kaynak_id,
                hedef_id=hedef_id,
                kaynak_adi=kaynak_adi,
                hedef_adi=hedef_adi,
            )
        except ValueError as e:
            # Kaynak yoksa: menü zaten temizlenmiş olabilir
            rapor["durum"] = "atlandi"
            rapor["neden"] = str(e)
            session.rollback()
            return rapor

        eski_adi = (kaynak.hesap_adi or "").strip()
        yeni_adi = (hedef.hesap_adi or "").strip()
        hedef_kart_id = int(hedef.banka_karti_id) if hedef.banka_karti_id else None

        once_k = _pos_ozet(session, int(kaynak.id))
        once_h = _pos_ozet(session, int(hedef.id))
        rapor["once"] = {"kaynak": once_k, "hedef": once_h}

        # Idempotent: kaynakta taşınabilir POS/hareket yoksa
        if once_k["pos_valor_adet"] == 0 and once_k["finans_hareket_adet"] == 0 and once_k["gider_adet"] == 0:
            if not kaynak.aktif:
                rapor["durum"] = "zaten_uygulandi"
                rapor["hesap_durum"] = "pasif"
                session.rollback()
                return rapor

        # --- Taşımalar (kimlik korunur) ---
        pvs = list(
            session.scalars(
                select(PosValorKaydi).where(PosValorKaydi.pos_hesap_id == int(kaynak.id))
            ).all()
        )
        # Komisyon / tutar / tarih alanlarına dokunma; yalnız POS hesap (+ kart) referansı
        hedef_hesap_oncesi = {
            int(p.id): {
                "hedef_hesap_id": p.hedef_hesap_id,
                "kmh_hesap_id": p.kmh_hesap_id,
                "brut": str(_q2(p.brut_tutar)),
                "komisyon_orani": str(p.komisyon_orani),
                "komisyon_tutari": str(_q2(p.komisyon_tutari)),
                "net": str(_q2(p.net_tutar)),
                "durum": p.durum,
                "belge_no": p.belge_no,
            }
            for p in pvs
        }
        for pv in pvs:
            pv.pos_hesap_id = int(hedef.id)
            if hedef_kart_id:
                pv.banka_karti_id = hedef_kart_id
            # hedef_hesap_id / kmh_hesap_id bilinçli korunur

        hareketler = list(
            session.scalars(
                select(FinansHareketi).where(FinansHareketi.hesap_id == int(kaynak.id))
            ).all()
        )
        for har in hareketler:
            har.hesap_id = int(hedef.id)
            har.aciklama = _hareket_kaynak_etiket(har.aciklama, int(kaynak.id), eski_adi)

        giderler = list(
            session.scalars(select(GiderFisi).where(GiderFisi.finans_hesap_id == int(kaynak.id))).all()
        )
        for g in giderler:
            g.finans_hesap_id = int(hedef.id)

        session.execute(
            update(KasaMakbuzSatiri)
            .where(KasaMakbuzSatiri.finans_hesap_id == int(kaynak.id))
            .values(finans_hesap_id=int(hedef.id))
        )
        session.execute(
            update(KasaMakbuzu)
            .where(KasaMakbuzu.finans_hesap_id == int(kaynak.id))
            .values(finans_hesap_id=int(hedef.id))
        )

        # Metin hesap adı (fatura/cari) — yeni tahsilat üretmez
        metin_guncelle = {"satis_fatura": 0, "satis_tahsilat": 0, "cari_islem": 0}
        if eski_adi and yeni_adi and eski_adi != yeni_adi:
            from database.models.cari import CariIslem
            from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiTahsilati

            r1 = session.execute(
                update(SatisFaturasi)
                .where(SatisFaturasi.tahsilat_hesabi == eski_adi)
                .values(tahsilat_hesabi=yeni_adi)
            )
            metin_guncelle["satis_fatura"] = int(r1.rowcount or 0)
            r2 = session.execute(
                update(SatisFaturasiTahsilati)
                .where(SatisFaturasiTahsilati.hesap == eski_adi)
                .values(hesap=yeni_adi)
            )
            metin_guncelle["satis_tahsilat"] = int(r2.rowcount or 0)
            r3 = session.execute(
                update(CariIslem).where(CariIslem.hesap_adi == eski_adi).values(hesap_adi=yeni_adi)
            )
            metin_guncelle["cari_islem"] = int(r3.rowcount or 0)

        # Açılış bakiyesi birleştir
        hedef.acilis_bakiyesi = _q2(hedef.acilis_bakiyesi) + _q2(kaynak.acilis_bakiyesi)
        kaynak.acilis_bakiyesi = Decimal("0")

        hedef.aciklama = _etiket(
            hedef.aciklama,
            f"[{SURUM}:{zaman} kaynak={int(kaynak.id)}:{eski_adi}]",
        )

        session.flush()

        # Doğrulama: hedef yatış hesapları değişmedi
        for pv in pvs:
            once = hedef_hesap_oncesi[int(pv.id)]
            if pv.hedef_hesap_id != once["hedef_hesap_id"] or int(pv.kmh_hesap_id) != int(
                once["kmh_hesap_id"]
            ):
                raise RuntimeError(f"Yatış hedefi değişti: pos_valor id={pv.id}")
            if str(_q2(pv.brut_tutar)) != once["brut"] or str(_q2(pv.komisyon_tutari)) != once[
                "komisyon_tutari"
            ]:
                raise RuntimeError(f"Tutar değişti: pos_valor id={pv.id}")
            if str(pv.komisyon_orani) != once["komisyon_orani"]:
                raise RuntimeError(f"Komisyon oranı değişti: pos_valor id={pv.id}")

        sonra_k = _pos_ozet(session, int(kaynak.id))
        sonra_h = _pos_ozet(session, int(hedef.id))

        # Mutabakat: hedef sonra = hedef önce + kaynak önce (POS valor / tutarlar)
        bek_brut = _q2(once_h["brut"]) + _q2(once_k["brut"])
        bek_kom = _q2(once_h["komisyon"]) + _q2(once_k["komisyon"])
        bek_net = _q2(once_h["net"]) + _q2(once_k["net"])
        bek_pv = once_h["pos_valor_adet"] + once_k["pos_valor_adet"]
        bek_fh = once_h["finans_hareket_adet"] + once_k["finans_hareket_adet"]
        if (
            sonra_h["pos_valor_adet"] != bek_pv
            or _q2(sonra_h["brut"]) != bek_brut
            or _q2(sonra_h["komisyon"]) != bek_kom
            or _q2(sonra_h["net"]) != bek_net
            or sonra_h["finans_hareket_adet"] != bek_fh
        ):
            raise RuntimeError(
                "Mutabakat başarısız: "
                f"pv {sonra_h['pos_valor_adet']}/{bek_pv} "
                f"brut {sonra_h['brut']}/{bek_brut} "
                f"fh {sonra_h['finans_hareket_adet']}/{bek_fh}"
            )
        if sonra_k["pos_valor_adet"] != 0 or sonra_k["finans_hareket_adet"] != 0:
            raise RuntimeError("Kaynakta taşınabilir hareket kaldı")

        hesap_sonuc = {"islem": "yok"}
        if hesap_kaldir:
            if _bos_mu(session, int(kaynak.id)):
                kid, kadi = int(kaynak.id), eski_adi
                session.delete(kaynak)
                session.flush()
                hesap_sonuc = {"islem": "silindi", "id": kid, "adi": kadi}
            else:
                kaynak.aktif = False
                kaynak.aciklama = _etiket(
                    kaynak.aciklama,
                    f"[{SURUM}:PASIF→{int(hedef.id)} {yeni_adi} @ {zaman}]",
                )
                session.flush()
                # Bağımlılık özeti
                bag = {
                    "finans_hareket": sonra_k["finans_hareket_adet"],
                    "pos_valor": sonra_k["pos_valor_adet"],
                    "gider": sonra_k["gider_adet"],
                    "makbuz_satir": int(
                        session.scalar(
                            select(func.count()).where(
                                KasaMakbuzSatiri.finans_hesap_id == int(kaynak.id)
                            )
                        )
                        or 0
                    ),
                    "hedef_veya_kmh_ref": int(
                        session.scalar(
                            select(func.count()).select_from(PosValorKaydi).where(
                                or_(
                                    PosValorKaydi.hedef_hesap_id == int(kaynak.id),
                                    PosValorKaydi.kmh_hesap_id == int(kaynak.id),
                                )
                            )
                        )
                        or 0
                    ),
                }
                hesap_sonuc = {
                    "islem": "pasif",
                    "id": int(kaynak.id),
                    "adi": eski_adi,
                    "neden": "zorunlu referans kaldı; fiziksel silinmedi",
                    "bagimlilik": bag,
                }

        rapor.update(
            {
                "durum": "ok" if not dry_run else "dry_run",
                "eski_adi": eski_adi,
                "yeni_adi": yeni_adi,
                "tasinan_pos_valor": len(pvs),
                "tasinan_finans_hareket": len(hareketler),
                "tasinan_gider": len(giderler),
                "metin_guncelle": metin_guncelle,
                "pos_valor_korunan_yatıs": hedef_hesap_oncesi,
                "sonra": {"kaynak": sonra_k if hesap_sonuc.get("islem") != "silindi" else None, "hedef": sonra_h},
                "hesap": hesap_sonuc,
                "mutabakat": {
                    "brut_beklenen": str(bek_brut),
                    "brut_hedef": sonra_h["brut"],
                    "komisyon_beklenen": str(bek_kom),
                    "komisyon_hedef": sonra_h["komisyon"],
                    "net_beklenen": str(bek_net),
                    "net_hedef": sonra_h["net"],
                    "pv_beklenen": bek_pv,
                    "pv_hedef": sonra_h["pos_valor_adet"],
                    "fh_beklenen": bek_fh,
                    "fh_hedef": sonra_h["finans_hareket_adet"],
                    "ok": True,
                },
            }
        )

        if dry_run:
            session.rollback()
            rapor["durum"] = "dry_run_rollback"
        else:
            session.flush()
            # commit get_session context ile
    return rapor


def pos_renk_ve_filtre_temizle(kaynak_id: int, hedef_id: int) -> dict[str, Any]:
    """Kayıtlı renk / tercih dosyalarında eski id → hedefe yönlendir."""
    import os

    out: dict[str, Any] = {"renk": None, "filtre": []}
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MuhasebeProgrami" / "ayarlar"
    renk = base / "pos_renk_DNM_D2.json"
    if renk.is_file():
        try:
            data = json.loads(renk.read_text(encoding="utf-8"))
            sk, hk = str(int(kaynak_id)), str(int(hedef_id))
            degisti = False
            if sk in data:
                # Hedefte renk yoksa kaynağın rengini taşı; kaynak kaydını sil
                if hk not in data:
                    data[hk] = data[sk]
                del data[sk]
                degisti = True
            if degisti:
                renk.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            out["renk"] = {"dosya": str(renk), "degisti": degisti}
        except Exception as e:
            out["renk"] = {"hata": str(e)}
    return out
