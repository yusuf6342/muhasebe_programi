"""POS Komisyon Giderleri raporu — gerçek GiderFisi + PosValorKaydi (kopya üretmez)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select

from database.database import get_session
from database.models.finans import (
    BankaKarti,
    FinansHesabi,
    GiderFisi,
    PosValorKaydi,
)
from database.models.hizmet import HizmetKarti
from database.pos_komisyon_gider_service import (
    GIDER_TURU_KESINTI,
    GIDER_TURU_KOMISYON,
    POS_GIDER_TURLERI,
    PosKomisyonGiderService,
)

SIFIR = Decimal("0.00")
_IKI = Decimal("0.01")
_YUZ = Decimal("100")


def _q(v) -> Decimal:
    try:
        return Decimal(str(v or 0)).quantize(_IKI, rounding=ROUND_HALF_UP)
    except Exception:
        return SIFIR


class PosKomisyonRaporService:
    @staticmethod
    def baglanti_kontrol(
        session,
        fis: GiderFisi,
        pv: PosValorKaydi | None,
        *,
        muhasebe_fis_var: bool | None = None,
    ) -> str:
        """Kart / kaynak / muhasebe durumunu ayırır.

        ``HAZIR`` = hesap hazır ama fişe aktarılmamış → MUHASEBE_BEKLIYOR.
        Gerçek aktarım ``muhasebe_fis_var`` veya durum AKTARILDI + fiş ile doğrulanır.
        """
        if (fis.durum or "").upper() == "IPTAL":
            return "IPTAL"
        if pv is None and getattr(fis, "kaynak_pos_valor_id", None):
            return "EKSIK_KAYNAK"
        if not fis.hizmet_id:
            return "EKSIK_KART"
        hedef = PosKomisyonGiderService.hizmet_karti_coz(session, fis.gider_turu or "")
        if hedef is not None and int(fis.hizmet_id) != int(hedef.id):
            return "YANLIS_KART"
        md = (getattr(fis, "muhasebe_durum", None) or "").upper()
        # Aktarım: önce gerçek fiş; yoksa yalnız AKTARILDI + fiş bilinmiyorsa temkinli bekle
        if muhasebe_fis_var is True:
            return "UYUMLU"
        if muhasebe_fis_var is False:
            return "MUHASEBE_BEKLIYOR"
        if md == "AKTARILDI":
            return "UYUMLU"
        # BEKLIYOR / HAZIR / boş → bekleyen (HAZIR muhasebeleşmiş sayılmaz)
        return "MUHASEBE_BEKLIYOR"

    @staticmethod
    def listele(
        *,
        tarih_esasi: str = "gider",
        bas: date | None = None,
        bit: date | None = None,
        pos_hesap_id: int | None = None,
        banka_karti_id: int | None = None,
        cari_id: int | None = None,
        hizmet_id: int | None = None,
        gider_durum: str | None = None,
        muhasebe_durum: str | None = None,
        baglanti: str | None = None,
        ara: str | None = None,
        kesin: bool | None = None,
        iptal_dahil: bool = False,
        limit: int = 5000,
    ) -> dict[str, Any]:
        """POS komisyon/kesinti gider satırları + özet.

        tarih_esasi: pos_islem | gider | aktarim | muhasebe
        Brüt toplamda aynı pos_valor_id bir kez sayılır.
        """
        PosKomisyonGiderService.schema_hazirla()
        esasi = (tarih_esasi or "gider").strip().lower()
        if bas is None and bit is None:
            dun = date.today() - timedelta(days=1)
            bas = bit = dun
        with get_session() as session:
            q = select(GiderFisi).where(GiderFisi.gider_turu.in_(tuple(POS_GIDER_TURLERI)))
            if not iptal_dahil:
                q = q.where(GiderFisi.durum != "IPTAL")
            if gider_durum:
                q = q.where(GiderFisi.durum == str(gider_durum).strip().upper())
            if muhasebe_durum:
                q = q.where(GiderFisi.muhasebe_durum == str(muhasebe_durum).strip().upper())
            if hizmet_id:
                q = q.where(GiderFisi.hizmet_id == int(hizmet_id))
            if kesin is True:
                q = q.where(GiderFisi.pos_gider_kesin == 1)
            elif kesin is False:
                q = q.where(
                    (GiderFisi.pos_gider_kesin.is_(None)) | (GiderFisi.pos_gider_kesin == 0)
                )
            fisler = list(session.scalars(q.order_by(GiderFisi.tarih.desc(), GiderFisi.id.desc()).limit(int(limit) * 3)).all())
            pv_ids = {int(f.kaynak_pos_valor_id) for f in fisler if f.kaynak_pos_valor_id}
            pv_map: dict[int, PosValorKaydi] = {}
            if pv_ids:
                for pv in session.scalars(select(PosValorKaydi).where(PosValorKaydi.id.in_(pv_ids))).all():
                    pv_map[int(pv.id)] = pv
            # Filtre: pos hesap / banka / cari (valor üzerinden)
            if pos_hesap_id or banka_karti_id or cari_id:
                filt_fis = []
                for f in fisler:
                    pv = pv_map.get(int(f.kaynak_pos_valor_id or 0))
                    if pos_hesap_id and (pv is None or int(pv.pos_hesap_id) != int(pos_hesap_id)):
                        continue
                    if banka_karti_id and (pv is None or int(pv.banka_karti_id) != int(banka_karti_id)):
                        continue
                    if cari_id and (pv is None or int(pv.cari_id or 0) != int(cari_id)):
                        continue
                    filt_fis.append(f)
                fisler = filt_fis

            # Tarih filtresi
            def _satir_tarih(f: GiderFisi, pv: PosValorKaydi | None) -> date | None:
                if esasi == "pos_islem":
                    return pv.tahsilat_tarihi if pv else None
                if esasi == "aktarim":
                    return getattr(pv, "gercek_yatis_tarihi", None) if pv else None
                if esasi == "muhasebe":
                    # Gider tarihi yedek; muhasebe fiş tarihi ayrı çözülebilir
                    return f.tarih
                return f.tarih

            if bas or bit:
                tarihli = []
                for f in fisler:
                    pv = pv_map.get(int(f.kaynak_pos_valor_id or 0))
                    t = _satir_tarih(f, pv)
                    if t is None:
                        continue
                    if bas and t < bas:
                        continue
                    if bit and t > bit:
                        continue
                    tarihli.append(f)
                fisler = tarihli

            # Referans haritalar
            hesap_ids = set()
            banka_ids = set()
            cari_ids = set()
            for pv in pv_map.values():
                hesap_ids.add(int(pv.pos_hesap_id))
                banka_ids.add(int(pv.banka_karti_id))
                if pv.cari_id:
                    cari_ids.add(int(pv.cari_id))
            hesap_map = {
                int(h.id): h.hesap_adi
                for h in session.scalars(select(FinansHesabi).where(FinansHesabi.id.in_(hesap_ids or [-1]))).all()
            }
            banka_map = {
                int(b.id): b.banka_adi
                for b in session.scalars(select(BankaKarti).where(BankaKarti.id.in_(banka_ids or [-1]))).all()
            }
            cari_map: dict[int, str] = {}
            if cari_ids:
                from database.models.cari import Cari

                for c in session.scalars(select(Cari).where(Cari.id.in_(cari_ids))).all():
                    cari_map[int(c.id)] = f"{c.cari_kodu} — {c.unvan}"
            hizmet_ids = {int(f.hizmet_id) for f in fisler if f.hizmet_id}
            hizmet_map = {
                int(h.id): h
                for h in session.scalars(select(HizmetKarti).where(HizmetKarti.id.in_(hizmet_ids or [-1]))).all()
            }

            # Muhasebe fiş no (pos_tahsilat kaynağı) — iptal fişleri hariç
            muh_map: dict[int, dict] = {}
            try:
                from database.models.genel_muhasebe import MuhasebeFisi
                from database.muhasebe_entegrasyon import KAYNAK_POS_TAHSILAT

                if pv_ids:
                    for mf in session.scalars(
                        select(MuhasebeFisi).where(
                            MuhasebeFisi.kaynak_turu == KAYNAK_POS_TAHSILAT,
                            MuhasebeFisi.kaynak_id.in_(pv_ids),
                        )
                    ).all():
                        durum_mf = (getattr(mf, "durum", None) or "").upper()
                        if durum_mf in ("IPTAL", "İPTAL"):
                            continue
                        muh_map[int(mf.kaynak_id)] = {
                            "fis_no": getattr(mf, "fis_no", None) or getattr(mf, "belge_no", None) or "",
                            "tarih": getattr(mf, "fis_tarihi", None) or getattr(mf, "tarih", None),
                            "id": int(mf.id),
                        }
            except Exception:
                muh_map = {}

            ara_q = (ara or "").strip().casefold()
            satirlar: list[dict[str, Any]] = []
            brut_sayilan: set[int] = set()
            tot_brut = tot_tah = tot_kes = tot_net = tot_bek = tot_akt = SIFIR
            adet_bek = adet_akt = 0
            for f in fisler[: int(limit)]:
                pv = pv_map.get(int(f.kaynak_pos_valor_id or 0))
                hk = hizmet_map.get(int(f.hizmet_id)) if f.hizmet_id else None
                muh = muh_map.get(int(pv.id)) if pv else None
                muh_var = bool(muh) if pv else False
                kontrol = PosKomisyonRaporService.baglanti_kontrol(
                    session, f, pv, muhasebe_fis_var=muh_var
                )
                if baglanti and kontrol != str(baglanti).strip().upper():
                    continue
                brut = _q(pv.brut_tutar) if pv else SIFIR
                oran = _q(pv.komisyon_orani) if pv else SIFIR
                kom_pv = _q(pv.komisyon_tutari) if pv else SIFIR
                kesin_mi = bool(getattr(f, "pos_gider_kesin", 0) or 0) or (
                    pv is not None
                    and (
                        (getattr(pv, "aktarim_belge_no", None) or "").strip()
                        or _q(getattr(pv, "gercek_yatis_tutari", 0)) > SIFIR
                    )
                )
                tutar = _q(f.tutar)
                if (f.durum or "").upper() == "IPTAL":
                    net = -abs(tutar)
                    iade = -abs(tutar)
                else:
                    net = tutar
                    iade = SIFIR
                tahmini = kom_pv if not kesin_mi else SIFIR
                kesin_t = kom_pv if kesin_mi else SIFIR
                # Kesinti satırında tahmini/kesin komisyon ayrı
                if (f.gider_turu or "").upper() == GIDER_TURU_KESINTI:
                    tahmini = SIFIR
                    kesin_t = SIFIR
                fark = (kesin_t - tahmini) if (kesin_t or tahmini) else SIFIR
                satir = {
                    "gider_fisi_id": int(f.id),
                    "pos_valor_id": int(pv.id) if pv else None,
                    "pos_tarih": pv.tahsilat_tarihi if pv else None,
                    "gider_tarih": f.tarih,
                    "aktarim_tarih": getattr(pv, "gercek_yatis_tarihi", None) if pv else None,
                    "muhasebe_tarih": (muh or {}).get("tarih"),
                    "banka": banka_map.get(int(pv.banka_karti_id), "") if pv else "",
                    "banka_karti_id": int(pv.banka_karti_id) if pv else None,
                    "pos_hesap": hesap_map.get(int(pv.pos_hesap_id), "") if pv else "",
                    "pos_hesap_id": int(pv.pos_hesap_id) if pv else None,
                    "belge_no": (pv.belge_no if pv else f.bagli_belge_no) or "",
                    "cari": cari_map.get(int(pv.cari_id), "—") if pv and pv.cari_id else "—",
                    "cari_id": int(pv.cari_id) if pv and pv.cari_id else None,
                    "hizmet_id": int(f.hizmet_id) if f.hizmet_id else None,
                    "hizmet_kod": (hk.hizmet_kodu if hk else "") or "",
                    "hizmet_ad": (hk.hizmet_adi if hk else "") or "",
                    "brut": brut,
                    "oran": oran,
                    "tahmini_komisyon": tahmini if (f.gider_turu or "").upper() == GIDER_TURU_KOMISYON else SIFIR,
                    "kesin_komisyon": kesin_t if (f.gider_turu or "").upper() == GIDER_TURU_KOMISYON else SIFIR,
                    "komisyon_fark": fark if (f.gider_turu or "").upper() == GIDER_TURU_KOMISYON else SIFIR,
                    "diger_kesinti": tutar if (f.gider_turu or "").upper() == GIDER_TURU_KESINTI else _q(getattr(pv, "diger_kesinti", 0) if pv else 0),
                    "iade_duzeltme": iade,
                    "net_gider": net,
                    "para_birimi": "TRY",
                    "gider_belge_no": f.belge_no or "",
                    "muhasebe_fis_no": (muh or {}).get("fis_no") or "",
                    "muhasebe_fis_id": (muh or {}).get("id"),
                    "gider_durum": f.durum or "",
                    "muhasebe_durum": getattr(f, "muhasebe_durum", None) or "",
                    "baglanti_kontrol": kontrol,
                    "muhasebe_aktarildi": muh_var,
                    "pos_gider_kesin": kesin_mi,
                    "gider_turu": f.gider_turu or "",
                    "aktarim_belge_no": (getattr(pv, "aktarim_belge_no", None) or "") if pv else "",
                }
                if ara_q:
                    havuz = " ".join(
                        str(satir.get(k) or "")
                        for k in (
                            "belge_no",
                            "gider_belge_no",
                            "muhasebe_fis_no",
                            "cari",
                            "banka",
                            "pos_hesap",
                            "hizmet_kod",
                            "hizmet_ad",
                        )
                    ).casefold()
                    if ara_q not in havuz:
                        continue
                satirlar.append(satir)
                # Toplamlar — bekleyen: gerçek muhasebe fişi yok (HAZIR dahil)
                tot_net += net
                if (f.durum or "").upper() != "IPTAL":
                    if muh_var:
                        tot_akt += abs(net)
                        adet_akt += 1
                    else:
                        tot_bek += abs(net)
                        adet_bek += 1
                if (f.gider_turu or "").upper() == GIDER_TURU_KOMISYON:
                    tot_tah += satir["tahmini_komisyon"]
                    tot_kes += satir["kesin_komisyon"]
                if pv and int(pv.id) not in brut_sayilan and (f.durum or "").upper() != "IPTAL":
                    brut_sayilan.add(int(pv.id))
                    tot_brut += brut

            efektif = _q(tot_net * _YUZ / tot_brut) if tot_brut > 0 else None
            return {
                "tarih_esasi": esasi,
                "bas": bas,
                "bit": bit,
                "adet": len(satirlar),
                "satirlar": satirlar,
                "toplam": {
                    "adet": len(satirlar),
                    "brut": tot_brut,
                    "tahmini_komisyon": tot_tah,
                    "kesin_komisyon": tot_kes,
                    "net_gider": tot_net,
                    "muhasebe_bekleyen": tot_bek,
                    "muhasebe_aktarilan": tot_akt,
                    "muhasebe_bekleyen_adet": adet_bek,
                    "muhasebe_aktarilan_adet": adet_akt,
                    "efektif_oran": efektif,
                },
            }

    @staticmethod
    def ozet_grupla(satirlar: list[dict], anahtar: str) -> list[dict]:
        gruplar: dict[str, dict] = {}
        for s in satirlar:
            key = str(s.get(anahtar) or "—")
            g = gruplar.get(key)
            if g is None:
                g = {
                    "grup": key,
                    "adet": 0,
                    "brut": SIFIR,
                    "net_gider": SIFIR,
                    "tahmini_komisyon": SIFIR,
                    "kesin_komisyon": SIFIR,
                    "_brut_ids": set(),
                }
                gruplar[key] = g
            g["adet"] += 1
            g["net_gider"] += _q(s.get("net_gider"))
            g["tahmini_komisyon"] += _q(s.get("tahmini_komisyon"))
            g["kesin_komisyon"] += _q(s.get("kesin_komisyon"))
            pvid = s.get("pos_valor_id")
            if pvid and pvid not in g["_brut_ids"]:
                g["_brut_ids"].add(pvid)
                g["brut"] += _q(s.get("brut"))
        sonuc = []
        for g in gruplar.values():
            g.pop("_brut_ids", None)
            g["net_gider"] = _q(g["net_gider"])
            g["brut"] = _q(g["brut"])
            g["tahmini_komisyon"] = _q(g["tahmini_komisyon"])
            g["kesin_komisyon"] = _q(g["kesin_komisyon"])
            sonuc.append(g)
        sonuc.sort(key=lambda x: x["grup"])
        return sonuc
