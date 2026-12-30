from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.cari_service import CariService
from database.database import get_session
from database.access import kar_zorunlu
from database.models.cari import Cari, CariIslem, SatisHareketi
from database.models.satis_faturasi import SatisFaturasi
from database.models.satis_iade_faturasi import SatisIadeFaturasi
from database.models.alis_faturasi import AlisFaturasi
from database.models.alis_iade_faturasi import AlisIadeFaturasi
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu
from database.stok_service import CIKIS_HAREKETLERI, GIRIS_HAREKETLERI, StokService
from database.satis_faturasi_service import SatisFaturasiService
from database.satis_iade_faturasi_service import SatisIadeFaturasiService
from database.alis_faturasi_service import AlisFaturasiService
from database.alis_iade_faturasi_service import AlisIadeFaturasiService
from database.fiyat_esas_service import hesap_birim_fiyati
from database.turkce_normalize import turkce_normalize

MALIYET_YONTEMLERI_RAPOR = (
    "FIFO",
    "SON ALIŞ FİYATI",
    "ORTALAMA ALIŞ FİYATI",
    "AĞIRLIKLI ORTALAMA ALIŞ FİYATI",
)

_MALIYET_ALAN = {
    "FIFO": "fifo_birim_maliyeti",
    "SON ALIŞ FİYATI": "son_alis_birim_maliyeti",
    "ORTALAMA ALIŞ FİYATI": "ortalama_birim_maliyeti",
    "AĞIRLIKLI ORTALAMA ALIŞ FİYATI": "agirlikli_ortalama_birim_maliyeti",
}
_MALIYET_ANAHTAR = {
    "FIFO": "fifo",
    "SON ALIŞ FİYATI": "son_alis",
    "ORTALAMA ALIŞ FİYATI": "ortalama",
    "AĞIRLIKLI ORTALAMA ALIŞ FİYATI": "agirlikli",
}


class RaporService:
    @staticmethod
    def musteri_bakiye_durum(cari_turu: str | None = None) -> list[dict[str, Any]]:
        """Cari bakiye durumu. cari_turu verilirse sadece o tür (Müşteri/Tedarikçi)."""
        bugun = date.today()
        sonuc = []
        for ozet in CariService.listele(cari_turu=cari_turu, hizli=True):
            cari = ozet["cari"]
            if (cari.cari_turu or "") == "Tedarikçi":
                vade_ozet = AlisFaturasiService.bakiye_ozeti(cari.id)
            else:
                vade_ozet = SatisFaturasiService.bakiye_ozeti(cari.id)
            ortalama_vade = vade_ozet.get("ortalama_vade")
            if ortalama_vade and ortalama_vade < bugun and (ozet["bakiye"] or 0) > 0:
                geciken_gun = (bugun - ortalama_vade).days
            else:
                geciken_gun = 0
            sonuc.append({
                "cari_id": cari.id,
                "cari_kodu": cari.cari_kodu,
                "unvan": cari.unvan,
                "cari_turu": cari.cari_turu,
                "aktif": cari.aktif,
                "bakiye": ozet["bakiye"],
                "ortalama_gun": ozet["ortalama_gun"],
                "agirlikli_ortalama_gun": ozet["agirlikli_ortalama_gun"],
                "ortalama_valor_tarihi": ozet.get("ortalama_valor_tarihi"),
                "bakiye_yonu": ozet.get("bakiye_yonu"),
                "valor_turu": ozet.get("valor_turu"),
                "ortalama_vade": ortalama_vade,
                "vade_bakiyesi": vade_ozet.get("bakiye") or Decimal("0"),
                "geciken_gun": geciken_gun,
            })
        sonuc.sort(key=lambda x: x["bakiye"], reverse=True)
        return sonuc

    @staticmethod
    def musteri_ekstresi(cari_id: int) -> dict[str, Any]:
        """Müşteri ekstresi: hareketler + çalışan bakiye + ağırlıklı valör."""
        detay = CariService.detay(cari_id)
        if not detay:
            raise ValueError("Cari bulunamadı.")
        cari = detay["cari"]
        ozet = next((o for o in CariService.listele(hizli=True) if o["cari"].id == cari_id), None)
        vade_ozet = SatisFaturasiService.bakiye_ozeti(cari_id)

        # Kronolojik sırada çalışan bakiye
        hareketler = sorted(detay["hareketler"], key=lambda h: (h["tarih"], h["belge_no"]))
        calisan = Decimal("0")
        satirlar = []
        for h in hareketler:
            borc = h["borc"] or Decimal("0")
            alacak = h["alacak"] or Decimal("0")
            calisan += borc - alacak
            gun = (date.today() - h["tarih"]).days
            satirlar.append({
                "tarih": h["tarih"],
                "tur": h["tur"],
                "belge_no": h["belge_no"],
                "islem_saati": h.get("islem_saati"),
                "aciklama": h.get("aciklama") or "",
                "borc": borc,
                "alacak": alacak,
                "bakiye": calisan,
                "gun": gun,
                "kalan": h.get("kalan"),
                "para_birimi": h.get("para_birimi") or "TRY",
                "doviz_tutari": h.get("doviz_tutari") or Decimal("0"),
                "kur": h.get("kur") or Decimal("1"),
                "taksit_sayisi": h.get("taksit_sayisi"),
                "taksit_etiket": h.get("taksit_etiket") or "",
                "kk_odeme_id": h.get("kk_odeme_id"),
                "taksit_satirlari": h.get("taksit_satirlari") or [],
                "genisletilebilir": bool(h.get("genisletilebilir")),
                "belge_tipi": h.get("belge_tipi"),
            })
        return {
            "cari": cari,
            "bakiye": ozet["bakiye"] if ozet else calisan,
            "ortalama_gun": ozet["ortalama_gun"] if ozet else 0,
            "agirlikli_ortalama_gun": ozet["agirlikli_ortalama_gun"] if ozet else 0,
            "ortalama_valor_tarihi": (ozet or {}).get("ortalama_valor_tarihi"),
            "bakiye_yonu": (ozet or {}).get("bakiye_yonu"),
            "valor_turu": (ozet or {}).get("valor_turu"),
            "ortalama_vade": vade_ozet.get("ortalama_vade"),
            "satirlar": list(reversed(satirlar)),  # yeni üstte
        }

    @staticmethod
    def stok_detayli_ekstre(cari_id: int) -> dict[str, Any]:
        """Fatura bazlı toplam + stok satır ayrıntısı + cari işlemler; çalışan bakiye."""
        with get_session() as session:
            cari = session.get(Cari, cari_id)
            if cari is None:
                raise ValueError("Cari bulunamadı.")

            belgeler: list[dict[str, Any]] = []

            faturalar = session.scalars(
                select(SatisFaturasi)
                .where(SatisFaturasi.cari_id == cari_id, SatisFaturasi.durum != "İPTAL")
                .options(selectinload(SatisFaturasi.satirlar))
                .order_by(SatisFaturasi.fatura_tarihi, SatisFaturasi.id)
            ).all()
            for fatura in faturalar:
                stok_satirlari = []
                for satir in fatura.satirlar:
                    net = satir.miktar * hesap_birim_fiyati(satir, satir.birim_fiyat, satir.kdv_orani) * (
                        Decimal("1") - (satir.iskonto_orani or 0) / Decimal("100")
                    )
                    kdv = net * (satir.kdv_orani or 0) / Decimal("100")
                    genel = net + kdv
                    stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == satir.urun_kodu))
                    lot_ozet = satir.lot_cikisi or ""
                    if not lot_ozet and stok:
                        hareketler = session.scalars(
                            select(StokHareketi).where(
                                StokHareketi.belge_no == fatura.fatura_no,
                                StokHareketi.stok_id == stok.id,
                                StokHareketi.hareket_turu == "FATURA ÇIKIŞ",
                            )
                        ).all()
                        parcalar = []
                        for hrk in hareketler:
                            lot = session.get(StokLotu, hrk.lot_id) if hrk.lot_id else None
                            if lot:
                                parcalar.append(f"{lot.lot_no}:{hrk.miktar}")
                        lot_ozet = ", ".join(parcalar)
                    stok_satirlari.append({
                        "urun_kodu": satir.urun_kodu,
                        "urun_adi": satir.urun_adi,
                        "miktar": satir.miktar,
                        "birim": satir.birim,
                        "birim_fiyat": satir.birim_fiyat,
                        "iskonto_orani": satir.iskonto_orani or Decimal("0"),
                        "kdv_orani": satir.kdv_orani or Decimal("0"),
                        "net": net,
                        "kdv": kdv,
                        "genel": genel,
                        "fifo_birim_maliyeti": satir.fifo_birim_maliyeti or Decimal("0"),
                        "lot_cikisi": lot_ozet,
                        "depo": fatura.depo,
                    })
                belgeler.append({
                    "tarih": fatura.fatura_tarihi,
                    "tur": "Satış Faturası",
                    "belge_no": fatura.fatura_no,
                    "aciklama": fatura.aciklama or f"Vade: {fatura.vade_tarihi:%d.%m.%Y}",
                    "borc": SatisFaturasiService.net_toplam(fatura),
                    "alacak": Decimal("0"),
                    "stok_satirlari": stok_satirlari,
                    "sira": fatura.id,
                })

            iade_belge_nolari: set[str] = set()
            iadeler = session.scalars(
                select(SatisIadeFaturasi)
                .where(SatisIadeFaturasi.cari_id == cari_id, SatisIadeFaturasi.durum != "İPTAL")
                .options(selectinload(SatisIadeFaturasi.satirlar))
                .order_by(SatisIadeFaturasi.iade_tarihi, SatisIadeFaturasi.id)
            ).all()
            for iade in iadeler:
                iade_belge_nolari.add(iade.iade_no)
                toplam = SatisIadeFaturasiService.toplam(iade.satirlar)
                stok_satirlari = []
                for satir in iade.satirlar:
                    net = satir.miktar * hesap_birim_fiyati(satir, satir.birim_fiyat, satir.kdv_orani) * (
                        Decimal("1") - (satir.iskonto_orani or 0) / Decimal("100")
                    )
                    kdv = net * (satir.kdv_orani or 0) / Decimal("100")
                    genel = net + kdv
                    stok_satirlari.append({
                        "urun_kodu": satir.urun_kodu,
                        "urun_adi": satir.urun_adi,
                        "miktar": satir.miktar,
                        "birim": satir.birim,
                        "birim_fiyat": satir.birim_fiyat,
                        "iskonto_orani": satir.iskonto_orani or Decimal("0"),
                        "kdv_orani": satir.kdv_orani or Decimal("0"),
                        "net": net,
                        "kdv": kdv,
                        "genel": genel,
                        "fifo_birim_maliyeti": satir.fifo_birim_maliyeti or Decimal("0"),
                        "lot_cikisi": satir.lot_no or "",
                        "depo": iade.depo,
                    })
                belgeler.append({
                    "tarih": iade.iade_tarihi,
                    "tur": "Satış İadesi",
                    "belge_no": iade.iade_no,
                    "aciklama": iade.aciklama or "Satış iade faturası",
                    "borc": Decimal("0"),
                    "alacak": toplam["genel_toplam"],
                    "stok_satirlari": stok_satirlari,
                    "sira": iade.id,
                })

            # Alış faturaları (stok girişi)
            alis_faturalar = session.scalars(
                select(AlisFaturasi)
                .where(AlisFaturasi.cari_id == cari_id, AlisFaturasi.durum != "İPTAL")
                .options(selectinload(AlisFaturasi.satirlar))
                .order_by(AlisFaturasi.fatura_tarihi, AlisFaturasi.id)
            ).all()
            for fatura in alis_faturalar:
                toplam = AlisFaturasiService.toplam(fatura.satirlar)
                stok_satirlari = []
                for satir in fatura.satirlar:
                    net = satir.miktar * hesap_birim_fiyati(satir, satir.birim_fiyat, satir.kdv_orani) * (
                        Decimal("1") - (satir.iskonto_orani or 0) / Decimal("100")
                    )
                    kdv = net * (satir.kdv_orani or 0) / Decimal("100")
                    genel = net + kdv
                    stok_satirlari.append({
                        "urun_kodu": satir.urun_kodu,
                        "urun_adi": satir.urun_adi,
                        "miktar": satir.miktar,
                        "birim": satir.birim,
                        "birim_fiyat": satir.birim_fiyat,
                        "iskonto_orani": satir.iskonto_orani or Decimal("0"),
                        "kdv_orani": satir.kdv_orani or Decimal("0"),
                        "net": net,
                        "kdv": kdv,
                        "genel": genel,
                        "fifo_birim_maliyeti": satir.fifo_birim_maliyeti or Decimal("0"),
                        "lot_cikisi": satir.lot_girisi or "",
                        "depo": fatura.depo,
                    })
                belgeler.append({
                    "tarih": fatura.fatura_tarihi,
                    "tur": "Alış Faturası",
                    "belge_no": fatura.fatura_no,
                    "aciklama": fatura.aciklama or f"Vade: {fatura.vade_tarihi:%d.%m.%Y}",
                    "borc": toplam["genel_toplam"],
                    "alacak": Decimal("0"),
                    "stok_satirlari": stok_satirlari,
                    "sira": fatura.id,
                })

            alis_iade_nolari: set[str] = set()
            alis_iadeler = session.scalars(
                select(AlisIadeFaturasi)
                .where(AlisIadeFaturasi.cari_id == cari_id, AlisIadeFaturasi.durum.not_in(("İPTAL", "TASLAK")))
                .options(selectinload(AlisIadeFaturasi.satirlar))
                .order_by(AlisIadeFaturasi.iade_tarihi, AlisIadeFaturasi.id)
            ).all()
            for iade in alis_iadeler:
                alis_iade_nolari.add(iade.iade_no)
                toplam = AlisIadeFaturasiService.toplam(iade.satirlar)
                stok_satirlari = []
                for satir in iade.satirlar:
                    net = satir.miktar * hesap_birim_fiyati(satir, satir.birim_fiyat, satir.kdv_orani) * (
                        Decimal("1") - (satir.iskonto_orani or 0) / Decimal("100")
                    )
                    kdv = net * (satir.kdv_orani or 0) / Decimal("100")
                    genel = net + kdv
                    stok_satirlari.append({
                        "urun_kodu": satir.urun_kodu,
                        "urun_adi": satir.urun_adi,
                        "miktar": satir.miktar,
                        "birim": satir.birim,
                        "birim_fiyat": satir.birim_fiyat,
                        "iskonto_orani": satir.iskonto_orani or Decimal("0"),
                        "kdv_orani": satir.kdv_orani or Decimal("0"),
                        "net": net,
                        "kdv": kdv,
                        "genel": genel,
                        "fifo_birim_maliyeti": satir.fifo_birim_maliyeti or Decimal("0"),
                        "lot_cikisi": satir.lot_cikisi or satir.lot_no or "",
                        "depo": iade.depo,
                    })
                belgeler.append({
                    "tarih": iade.iade_tarihi,
                    "tur": "Alış İadesi",
                    "belge_no": iade.iade_no,
                    "aciklama": iade.aciklama or "Satın alma iade faturası",
                    "borc": Decimal("0"),
                    "alacak": toplam["genel_toplam"],
                    "stok_satirlari": stok_satirlari,
                    "sira": iade.id,
                })

            # Ortak mali kaynak: SatisHareketi borç + sessiz/defter alacak (net_bakiye / cari defter)
            from database.cari_bakiye_service import (
                _defterde_kapanan_toplamlari,
                _fatura_ici_ci_maskesi,
                _satis_hareketi_borc_alacak,
            )

            sh_list = list(
                session.scalars(
                    select(SatisHareketi).where(SatisHareketi.cari_id == cari_id)
                ).all()
            )
            islemler = list(
                session.scalars(
                    select(CariIslem)
                    .where(CariIslem.cari_id == cari_id)
                    .order_by(CariIslem.tarih, CariIslem.id)
                ).all()
            )
            islem_belgeleri = {(i.belge_no or "") for i in islemler}
            sh_belgeleri = {(h.belge_no or "") for h in sh_list}
            fatura_ci_mask = _fatura_ici_ci_maskesi(
                session, islem_belgeleri=islem_belgeleri, sh_belgeleri=sh_belgeleri
            )
            defterde = _defterde_kapanan_toplamlari(
                session,
                [int(h.id) for h in sh_list if getattr(h, "id", None)],
                islem_belgeleri,
            )
            sh_map = {(h.belge_no or "").strip(): h for h in sh_list}
            for belge in belgeler:
                if belge.get("tur") != "Satış Faturası":
                    continue
                h = sh_map.get((belge.get("belge_no") or "").strip())
                if h is None:
                    continue
                borc, alacak = _satis_hareketi_borc_alacak(
                    h.satis_tutari,
                    getattr(h, "kalan_acik_tutar", None),
                    defterde_kapanan=defterde.get(int(h.id), Decimal("0")),
                )
                belge["borc"] = borc
                belge["alacak"] = alacak

            for islem in islemler:
                # İade faturaları stok satırlarıyla eklendi; CariIslem çift sayılmasın.
                if islem.islem_turu == "Satış İadesi" and islem.belge_no in iade_belge_nolari:
                    continue
                if islem.islem_turu == "Alış İadesi" and islem.belge_no in alis_iade_nolari:
                    continue
                # Fatura içi peşin/POS CI (aynı fatura_no) — tutarlar fatura başlığında
                if (islem.belge_no or "") in fatura_ci_mask:
                    continue
                belgeler.append({
                    "tarih": islem.tarih,
                    "tur": islem.islem_turu,
                    "belge_no": islem.belge_no,
                    "aciklama": islem.aciklama or "",
                    "borc": islem.borc or Decimal("0"),
                    "alacak": islem.alacak or Decimal("0"),
                    "stok_satirlari": [],
                    "sira": islem.id,
                })

            def _sira_tur(tur: str) -> int:
                if tur in ("Satış Faturası", "Alış Faturası"):
                    return 0
                if tur in ("Satış İadesi", "Alış İadesi"):
                    return 1
                return 2

            from database.tahsilat_saati import belge_saatleri, tahsilat_belgesi_mi

            saatler = belge_saatleri(
                session,
                [b.get("belge_no") for b in belgeler if tahsilat_belgesi_mi(b.get("belge_no"), b.get("tur"))],
            )
            for belge in belgeler:
                if tahsilat_belgesi_mi(belge.get("belge_no"), belge.get("tur")):
                    belge["islem_saati"] = saatler.get((belge.get("belge_no") or "").strip())
            from database.olay_zaman_service import defter_saatlerini_ekle

            defter_saatlerini_ekle(session, belgeler)

            belgeler.sort(key=lambda b: (b["tarih"], _sira_tur(b["tur"]), b["sira"]))
            calisan = Decimal("0")
            for belge in belgeler:
                calisan += (belge["borc"] or Decimal("0")) - (belge["alacak"] or Decimal("0"))
                belge["bakiye"] = calisan

            ozet = next((o for o in CariService.listele(hizli=True) if o["cari"].id == cari_id), None)
            return {
                "cari": cari,
                "bakiye": ozet["bakiye"] if ozet else calisan,
                "belgeler": list(reversed(belgeler)),
                "fatura_sayisi": sum(1 for b in belgeler if b["tur"] in ("Satış Faturası", "Alış Faturası")),
                "iade_sayisi": sum(1 for b in belgeler if b["tur"] in ("Satış İadesi", "Alış İadesi")),
                "belge_sayisi": len(belgeler),
                "belge_turleri": sorted({b["tur"] for b in belgeler}),
            }


    @staticmethod
    def tarih_aralikli_tahsilat_odeme(
        baslangic: date | None = None,
        bitis: date | None = None,
        tur: str = "hepsi",
    ) -> dict[str, Any]:
        """Tarih aralıklı tahsilat / ödeme (cari hareketler). tur: tahsilat|odeme|hepsi."""
        with get_session() as session:
            islemler = session.scalars(
                select(CariIslem).order_by(CariIslem.tarih.desc(), CariIslem.id.desc())
            ).all()
            satirlar = []
            toplam_tahsilat = Decimal("0")
            toplam_odeme = Decimal("0")
            for islem in islemler:
                if baslangic and islem.tarih < baslangic:
                    continue
                if bitis and islem.tarih > bitis:
                    continue
                alacak = islem.alacak or Decimal("0")
                borc = islem.borc or Decimal("0")
                if tur == "tahsilat" and alacak <= 0:
                    continue
                if tur == "odeme" and borc <= 0:
                    continue
                if tur == "hepsi" and alacak <= 0 and borc <= 0:
                    continue
                cari = session.get(Cari, islem.cari_id)
                karsi = session.get(Cari, islem.karsi_cari_id) if islem.karsi_cari_id else None
                kayit = {
                    "id": int(islem.id),
                    "cari_id": int(islem.cari_id) if islem.cari_id is not None else None,
                    "tarih": islem.tarih,
                    "tur": islem.islem_turu,
                    "belge_no": islem.belge_no,
                    "islem_saati": getattr(islem, "islem_saati", None),
                    "cari_kodu": cari.cari_kodu if cari else "",
                    "cari_unvan": cari.unvan if cari else "",
                    "karsi_kodu": karsi.cari_kodu if karsi else "",
                    "karsi_unvan": karsi.unvan if karsi else "",
                    "hesap": islem.hesap_adi or "",
                    "aciklama": islem.aciklama or "",
                    "borc": borc,
                    "alacak": alacak,
                }
                if alacak > 0:
                    toplam_tahsilat += alacak
                if borc > 0:
                    toplam_odeme += borc
                if tur == "tahsilat" and alacak > 0:
                    satirlar.append(kayit)
                elif tur == "odeme" and borc > 0:
                    satirlar.append(kayit)
                elif tur == "hepsi":
                    satirlar.append(kayit)
            from database.tahsilat_saati import belge_saatleri, tahsilat_belgesi_mi
            from database.islem_saati import cari_belge_saatleri, cari_olay_turu_mu

            saatler = belge_saatleri(
                session,
                [s["belge_no"] for s in satirlar if tahsilat_belgesi_mi(s.get("belge_no"), s.get("tur"))],
            )
            olay_saatleri = cari_belge_saatleri(
                session,
                [s["belge_no"] for s in satirlar if cari_olay_turu_mu(s.get("tur"))],
            )
            for s in satirlar:
                if tahsilat_belgesi_mi(s.get("belge_no"), s.get("tur")):
                    s["islem_saati"] = saatler.get((s.get("belge_no") or "").strip())
                elif cari_olay_turu_mu(s.get("tur")):
                    s["islem_saati"] = olay_saatleri.get((s.get("belge_no") or "").strip())
            from database.islem_saati import saat_sira
            from database.olay_zaman_service import defter_saatlerini_ekle

            defter_saatlerini_ekle(session, satirlar)
            # Yeniden eskiye; aynı günde saati bilinmeyenler sonda.
            satirlar.sort(key=lambda s: (saat_sira(s.get("islem_saati"))[1], int(s.get("id") or 0)),
                          reverse=True)
            satirlar.sort(key=lambda s: saat_sira(s.get("islem_saati"))[0])
            satirlar.sort(key=lambda s: s["tarih"] or date.min, reverse=True)
            return {
                "satirlar": satirlar,
                "toplam_tahsilat": toplam_tahsilat,
                "toplam_odeme": toplam_odeme,
                "baslangic": baslangic,
                "bitis": bitis,
            }

    @staticmethod
    def musteri_kar_zarar(
        cari_id: int,
        baslangic: date | None = None,
        bitis: date | None = None,
        stok: str | None = None,
    ) -> dict[str, Any]:
        """Müşteri bazlı kar/zarar (FIFO maliyet). Tarih ve stok (kod/ad) filtresi destekler."""
        kar_zorunlu()
        stok_filtre = turkce_normalize((stok or "").strip())
        with get_session() as session:
            cari = session.get(Cari, cari_id)
            if cari is None:
                raise ValueError("Cari bulunamadı.")
            faturalar = session.scalars(
                select(SatisFaturasi)
                .where(
                    SatisFaturasi.cari_id == cari_id,
                    SatisFaturasi.durum != "İPTAL",
                    SatisFaturasi.onaylandi.is_(True),
                )
                .options(selectinload(SatisFaturasi.satirlar))
                .order_by(SatisFaturasi.fatura_tarihi.desc())
            ).all()
            satirlar = []
            carpan_cache: dict = {}
            toplam_satis = Decimal("0")
            toplam_maliyet = Decimal("0")
            for fatura in faturalar:
                if baslangic and fatura.fatura_tarihi < baslangic:
                    continue
                if bitis and fatura.fatura_tarihi > bitis:
                    continue
                for satir in fatura.satirlar:
                    if stok_filtre and (
                        stok_filtre not in turkce_normalize(satir.urun_kodu or "")
                        and stok_filtre not in turkce_normalize(satir.urun_adi or "")
                    ):
                        continue
                    net = SatisFaturasiService._satir_net(
                        satir.miktar, satir.birim_fiyat, satir.iskonto_orani,
                        satir.iskonto_orani_2, satir.iskonto_orani_3,
                    )[2]
                    birim_maliyet = SatisFaturasiService.satir_birim_maliyeti(session, satir) or Decimal("0")
                    ck = (satir.urun_kodu, (satir.birim or "").casefold(), getattr(satir, "birim_carpani", None))
                    if ck not in carpan_cache:
                        carpan_cache[ck] = StokService.satir_birim_carpani(session, satir)
                    maliyet = satir.miktar * carpan_cache[ck] * birim_maliyet
                    kar = net - maliyet
                    marj = (kar / net * Decimal("100")) if net else Decimal("0")
                    toplam_satis += net
                    toplam_maliyet += maliyet
                    satirlar.append({
                        "fatura_id": fatura.id,
                        "satir_id": satir.id,
                        "islem_saati": fatura.islem_saati,
                        "fatura_no": fatura.fatura_no,
                        "tarih": fatura.fatura_tarihi,
                        "urun_kodu": satir.urun_kodu,
                        "urun_adi": satir.urun_adi,
                        "miktar": satir.miktar,
                        "birim_fiyat": satir.birim_fiyat,
                        "net_satis": net,
                        "fifo_birim_maliyeti": birim_maliyet,
                        "toplam_maliyet": maliyet,
                        "kar": kar,
                        "marj": marj,
                    })
            toplam_kar = toplam_satis - toplam_maliyet
            toplam_marj = (toplam_kar / toplam_satis * Decimal("100")) if toplam_satis else Decimal("0")
            return {
                "cari": cari,
                "satirlar": satirlar,
                "toplam_satis": toplam_satis,
                "toplam_maliyet": toplam_maliyet,
                "toplam_kar": toplam_kar,
                "toplam_marj": toplam_marj,
            }

    # --- Stok raporları ---

    @staticmethod
    def stok_rapor_filtre_secenekleri(stok_kodu: str | None = None) -> dict[str, list[str]]:
        """Kar/zarar vb. raporlar için lot ve tedarikçi seçim listeleri."""
        stok_kodu = (stok_kodu or "").strip()
        with get_session() as session:
            q = select(StokLotu).order_by(StokLotu.lot_no)
            if stok_kodu:
                stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
                if stok:
                    q = q.where(StokLotu.stok_id == stok.id)
            lotlar = list(session.scalars(q).all())
            lot_nos = sorted({(l.lot_no or "").strip() for l in lotlar if (l.lot_no or "").strip()})
            tedarikciler = sorted(
                {(l.tedarikci or "").strip() for l in lotlar if (l.tedarikci or "").strip()},
                key=str.casefold,
            )
            # Cari kartındaki tedarikçileri de ekle
            for ozet in CariService.listele(cari_turu="Tedarikçi", hizli=True):
                ad = (ozet["cari"].unvan or "").strip()
                if ad and ad not in tedarikciler:
                    tedarikciler.append(ad)
            tedarikciler = sorted(set(tedarikciler), key=str.casefold)
            return {"lotlar": lot_nos, "tedarikciler": tedarikciler}

    @staticmethod
    def _alis_iade_belge_nolari(session) -> set[str]:
        """Alış iadesi çıkışları da FATURA ÇIKIŞ türüyle yazılır; satış sayılmaması için belge no kümesi."""
        try:
            return {n for n in session.scalars(select(AlisIadeFaturasi.iade_no)).all() if n}
        except Exception:  # noqa: BLE001
            return set()

    @staticmethod
    def _depo_adi(session, depo_id):
        depo = session.get(Depo, depo_id)
        return depo.ad if depo else ""

    @staticmethod
    def stok_envanter(
        tarih: date | None = None,
        maliyet_yontemi: str = "FIFO",
        depo_adi: str | None = None,
        stok_filtre: str | None = None,
        sadece_pozitif: bool = True,
    ) -> dict[str, Any]:
        """
        Belirli tarihteki stok envanteri.
        Miktar: hareket bakiyesi (tarih ≤ seçilen gün).
        FIFO değer: o tarihte açık kalan FIFO katmanlarının miktar × maliyet toplamı
        (``StokService.fifo_envanter_degerleri``; sonraki alış/masraf geçmişi değiştirmez).
        Diğer yöntemler: miktar × güncel lot/kart birim maliyeti.
        """
        as_of = tarih or date.today()
        yontem = maliyet_yontemi if maliyet_yontemi in _MALIYET_ANAHTAR else "FIFO"
        anahtar = _MALIYET_ANAHTAR[yontem]
        filtre = turkce_normalize((stok_filtre or "").strip())
        depo_filtre = (depo_adi or "").strip()

        with get_session() as session:
            depolar = {d.id: d.ad for d in session.scalars(select(Depo)).all()}
            stoklar = list(
                session.scalars(
                    select(StokKarti).where(StokKarti.aktif.is_(True)).order_by(StokKarti.stok_kodu)
                ).all()
            )
            fifo = StokService.fifo_envanter_degerleri(session, as_of if tarih else None)
            bakiye: dict[tuple[int, int], Decimal] = {k: v["miktar"] for k, v in fifo.items()}

            satirlar = []
            toplam_miktar = Decimal("0")
            toplam_tutar = Decimal("0")
            for stok in stoklar:
                if filtre and (
                    filtre not in turkce_normalize(stok.stok_kodu or "")
                    and filtre not in turkce_normalize(stok.stok_adi or "")
                ):
                    continue
                for depo_id, ad in depolar.items():
                    if depo_filtre and ad != depo_filtre:
                        continue
                    miktar = bakiye.get((stok.id, depo_id), Decimal("0"))
                    if sadece_pozitif and miktar <= 0:
                        continue
                    if miktar == 0 and not sadece_pozitif:
                        continue
                    if yontem == "FIFO":
                        tutar = fifo[(stok.id, depo_id)]["deger"]
                        birim = (tutar / miktar).quantize(Decimal("0.0001")) if miktar else Decimal("0")
                    else:
                        maliyetler = StokService.maliyetler(stok.stok_kodu, ad)
                        birim = Decimal(str(maliyetler.get(anahtar) or 0))
                        tutar = miktar * birim
                    toplam_miktar += miktar
                    toplam_tutar += tutar
                    satirlar.append({
                        "stok_kodu": stok.stok_kodu,
                        "stok_adi": stok.stok_adi,
                        "kart_turu": stok.kart_turu or "",
                        "birim": stok.birim or "Adet",
                        "depo": ad,
                        "miktar": miktar,
                        "birim_maliyet": birim,
                        "tutar": tutar,
                        "maliyet_yontemi": yontem,
                    })
            satirlar.sort(key=lambda s: (s["stok_kodu"], s["depo"]))
            return {
                "tarih": as_of,
                "maliyet_yontemi": yontem,
                "satirlar": satirlar,
                "toplam_miktar": toplam_miktar,
                "toplam_tutar": toplam_tutar,
            }

    @staticmethod
    def stok_kar_zarar(
        baslangic: date | None = None,
        bitis: date | None = None,
        stok: str | None = None,
        cari_id: int | None = None,
        lot: str | None = None,
        tedarikci: str | None = None,
        maliyet_yontemi: str = "FIFO",
        kapsam: str | None = "aktif",
    ) -> dict[str, Any]:
        """Satış faturalarından stok kar/zarar; çoklu filtre."""
        from database.stok_kapsam import kapsam_coz, kart_durumu, satir_kapsamda_mi

        kapsam = kapsam_coz(kapsam)
        stok_f = turkce_normalize((stok or "").strip())
        lot_f = turkce_normalize((lot or "").strip())
        tedarikci_f = turkce_normalize((tedarikci or "").strip())
        alan = _MALIYET_ALAN.get(maliyet_yontemi, "fifo_birim_maliyeti")

        with get_session() as session:
            q = (
                select(SatisFaturasi)
                .where(SatisFaturasi.durum != "İPTAL", SatisFaturasi.onaylandi.is_(True))
                .options(
                    selectinload(SatisFaturasi.satirlar),
                    selectinload(SatisFaturasi.cari),
                )
                .order_by(SatisFaturasi.fatura_tarihi.desc())
            )
            if cari_id:
                q = q.where(SatisFaturasi.cari_id == int(cari_id))
            faturalar = list(session.scalars(q).all())

            # Lot → tedarikçi eşlemesi
            lot_tedarikci = {}
            if tedarikci_f:
                for l in session.scalars(select(StokLotu)).all():
                    lot_tedarikci[(l.stok_id, turkce_normalize(l.lot_no or ""))] = turkce_normalize(l.tedarikci or "")

            kart_by_kod = {k.stok_kodu: k for k in session.scalars(select(StokKarti)).all()}
            satirlar = []
            carpan_cache: dict = {}
            toplam_satis = toplam_maliyet = Decimal("0")
            for fatura in faturalar:
                if baslangic and fatura.fatura_tarihi < baslangic:
                    continue
                if bitis and fatura.fatura_tarihi > bitis:
                    continue
                cari = fatura.cari
                for satir in fatura.satirlar:
                    kapsam_karti = kart_by_kod.get(satir.urun_kodu)
                    if not satir_kapsamda_mi(kapsam_karti, kapsam):
                        continue
                    if stok_f and (
                        stok_f not in turkce_normalize(satir.urun_kodu or "")
                        and stok_f not in turkce_normalize(satir.urun_adi or "")
                    ):
                        continue
                    lot_metin = turkce_normalize(f"{satir.lot_no or ''} {satir.lot_cikisi or ''}")
                    if lot_f and lot_f not in lot_metin:
                        continue
                    if tedarikci_f:
                        stok_kart = session.scalar(
                            select(StokKarti).where(StokKarti.stok_kodu == satir.urun_kodu)
                        )
                        ok = False
                        if stok_kart:
                            for parca in (satir.lot_cikisi or satir.lot_no or "").split(","):
                                lot_no = turkce_normalize(parca.split(":")[0].strip())
                                if lot_tedarikci.get((stok_kart.id, lot_no), "").find(tedarikci_f) >= 0:
                                    ok = True
                                    break
                                if tedarikci_f in lot_tedarikci.get((stok_kart.id, lot_no), ""):
                                    ok = True
                                    break
                        if not ok:
                            # lot'ta tedarikçi yoksa satırı atla
                            continue

                    net = SatisFaturasiService._satir_net(
                        satir.miktar, satir.birim_fiyat, satir.iskonto_orani,
                        satir.iskonto_orani_2, satir.iskonto_orani_3,
                    )[2]
                    birim_maliyet = getattr(satir, alan, None) or satir.fifo_birim_maliyeti or Decimal("0")
                    maliyet_bekleniyor = False
                    if maliyet_yontemi == "FIFO":
                        for parca in (satir.lot_cikisi or satir.lot_no or "").split(","):
                            lot_no = parca.split(":")[0].strip()
                            if not lot_no:
                                continue
                            bekleyen = session.scalar(
                                select(StokLotu.id).where(
                                    StokLotu.lot_no == lot_no,
                                    StokLotu.maliyet_bekleniyor.is_(True),
                                )
                            )
                            if bekleyen is not None:
                                maliyet_bekleniyor = True
                                break
                    # Satır maliyeti temel birim başınadır; belge birimi Koli vb. ise katsayıyla çarp
                    ck = (satir.urun_kodu, (satir.birim or "").casefold(), getattr(satir, "birim_carpani", None))
                    if ck not in carpan_cache:
                        carpan_cache[ck] = StokService.satir_birim_carpani(session, satir)
                    maliyet = satir.miktar * carpan_cache[ck] * birim_maliyet
                    kar = net - maliyet
                    marj = (kar / net * Decimal("100")) if net else Decimal("0")
                    if maliyet_bekleniyor:
                        kar = None
                        marj = None
                    else:
                        toplam_satis += net
                        toplam_maliyet += maliyet
                    satirlar.append({
                        "fatura_no": fatura.fatura_no,
                        "tarih": fatura.fatura_tarihi,
                        "cari_kodu": cari.cari_kodu if cari else "",
                        "cari_unvan": cari.unvan if cari else "",
                        "urun_kodu": satir.urun_kodu,
                        "urun_adi": satir.urun_adi,
                        "stok_id": kapsam_karti.id if kapsam_karti is not None else None,
                        "stok_durumu": kart_durumu(kapsam_karti),
                        "lot": satir.lot_cikisi or satir.lot_no or "",
                        "miktar": satir.miktar,
                        "birim_fiyat": satir.birim_fiyat,
                        "net_satis": net,
                        "birim_maliyet": birim_maliyet,
                        "toplam_maliyet": maliyet,
                        "kar": kar,
                        "marj": marj,
                        "maliyet_bekleniyor": maliyet_bekleniyor,
                        "depo": fatura.depo,
                    })
            toplam_kar = toplam_satis - toplam_maliyet
            return {
                "satirlar": satirlar,
                "toplam_satis": toplam_satis,
                "toplam_maliyet": toplam_maliyet,
                "toplam_kar": toplam_kar,
                "toplam_marj": (toplam_kar / toplam_satis * 100) if toplam_satis else Decimal("0"),
                "maliyet_yontemi": maliyet_yontemi,
            }

    @staticmethod
    def satilmayan_urunler(min_gun: int = 30, stok_filtre: str | None = None) -> dict[str, Any]:
        """Son satış (FATURA ÇIKIŞ) üzerinden X gündür satılmayan ürünler."""
        bugun = date.today()
        min_gun = max(0, int(min_gun))
        filtre = turkce_normalize((stok_filtre or "").strip())
        with get_session() as session:
            stoklar = list(
                session.scalars(
                    select(StokKarti)
                    .where(StokKarti.aktif.is_(True))
                    .options(selectinload(StokKarti.lotlar))
                    .order_by(StokKarti.stok_adi)
                ).all()
            )
            son_satis: dict[int, date] = {}
            iade_nolari = RaporService._alis_iade_belge_nolari(session)
            for h in session.scalars(
                select(StokHareketi).where(StokHareketi.hareket_turu == "FATURA ÇIKIŞ")
            ).all():
                if h.belge_no in iade_nolari:
                    continue
                onceki = son_satis.get(h.stok_id)
                if onceki is None or h.tarih > onceki:
                    son_satis[h.stok_id] = h.tarih

            satirlar = []
            for stok in stoklar:
                if filtre and (
                    filtre not in turkce_normalize(stok.stok_kodu or "")
                    and filtre not in turkce_normalize(stok.stok_adi or "")
                ):
                    continue
                mevcut = sum((lot.kalan_miktar for lot in stok.lotlar), Decimal("0"))
                son = son_satis.get(stok.id)
                if son is None:
                    # Hiç satılmamış — kart oluşturma yerine en eski lot / bugün
                    gun = 9999
                    son_metin = None
                else:
                    gun = (bugun - son).days
                    son_metin = son
                if gun < min_gun:
                    continue
                satirlar.append({
                    "stok_kodu": stok.stok_kodu,
                    "stok_adi": stok.stok_adi,
                    "birim": stok.birim,
                    "mevcut": mevcut,
                    "son_satis": son_metin,
                    "gun": gun if gun < 9999 else None,
                    "hic_satilmadi": son is None,
                })
            satirlar.sort(key=lambda s: (-(s["gun"] or 9999), s["stok_adi"]))
            return {"min_gun": min_gun, "satirlar": satirlar, "tarih": bugun}

    @staticmethod
    def stok_devir_hizi(
        baslangic: date,
        bitis: date,
        stok_filtre: str | None = None,
        maliyet_yontemi: str = "FIFO",
    ) -> dict[str, Any]:
        """
        Stok devir hızı (ürün bazlı):
          Devir Hızı = Dönem Satış Maliyeti (COGS) / Ortalama Stok Değeri
          Ortalama Stok = (Dönem Başı Envanter + Dönem Sonu Envanter) / 2
          Stokta Kalma Süresi (gün) = Dönem Gün Sayısı / Devir Hızı
        """
        if bitis < baslangic:
            raise ValueError("Bitiş, başlangıçtan önce olamaz.")
        gun_sayisi = (bitis - baslangic).days + 1
        onceki_gun = date.fromordinal(baslangic.toordinal() - 1)

        bas_env = RaporService.stok_envanter(
            tarih=onceki_gun, maliyet_yontemi=maliyet_yontemi,
            stok_filtre=stok_filtre, sadece_pozitif=False,
        )
        son_env = RaporService.stok_envanter(
            tarih=bitis, maliyet_yontemi=maliyet_yontemi,
            stok_filtre=stok_filtre, sadece_pozitif=False,
        )

        def _topla(envanter):
            mp: dict[str, dict] = {}
            for s in envanter["satirlar"]:
                kod = s["stok_kodu"]
                if kod not in mp:
                    mp[kod] = {
                        "stok_kodu": kod,
                        "stok_adi": s["stok_adi"],
                        "birim": s["birim"],
                        "miktar": Decimal("0"),
                        "tutar": Decimal("0"),
                    }
                mp[kod]["miktar"] += s["miktar"]
                mp[kod]["tutar"] += s["tutar"]
            return mp

        bas_map = _topla(bas_env)
        son_map = _topla(son_env)
        kodlar = set(bas_map) | set(son_map)

        # Dönem COGS: FATURA ÇIKIŞ maliyetleri
        filtre = turkce_normalize((stok_filtre or "").strip())
        cogs: dict[str, Decimal] = {}
        cogs_miktar: dict[str, Decimal] = {}
        with get_session() as session:
            stok_by_id = {s.id: s for s in session.scalars(select(StokKarti)).all()}
            iade_nolari = RaporService._alis_iade_belge_nolari(session)
            for h in session.scalars(
                select(StokHareketi).where(
                    StokHareketi.hareket_turu == "FATURA ÇIKIŞ",
                    StokHareketi.tarih >= baslangic,
                    StokHareketi.tarih <= bitis,
                )
            ).all():
                if h.belge_no in iade_nolari:
                    continue
                stok = stok_by_id.get(h.stok_id)
                if not stok:
                    continue
                if filtre and (
                    filtre not in turkce_normalize(stok.stok_kodu or "")
                    and filtre not in turkce_normalize(stok.stok_adi or "")
                ):
                    continue
                kod = stok.stok_kodu
                cogs[kod] = cogs.get(kod, Decimal("0")) + (h.miktar or 0) * (h.birim_maliyet or 0)
                cogs_miktar[kod] = cogs_miktar.get(kod, Decimal("0")) + (h.miktar or 0)
                kodlar.add(kod)

        satirlar = []
        for kod in sorted(kodlar):
            b = bas_map.get(kod, {"miktar": Decimal("0"), "tutar": Decimal("0"), "stok_adi": "", "birim": "Adet"})
            s = son_map.get(kod, {"miktar": Decimal("0"), "tutar": Decimal("0"), "stok_adi": "", "birim": "Adet"})
            adi = s.get("stok_adi") or b.get("stok_adi") or kod
            birim = s.get("birim") or b.get("birim") or "Adet"
            ort_miktar = (b["miktar"] + s["miktar"]) / Decimal("2")
            ort_deger = (b["tutar"] + s["tutar"]) / Decimal("2")
            satis_mal = cogs.get(kod, Decimal("0"))
            satis_mik = cogs_miktar.get(kod, Decimal("0"))
            # Devir hızı (değer): COGS / ortalama stok değeri
            if ort_deger > 0:
                devir = satis_mal / ort_deger
            elif ort_miktar > 0 and satis_mik > 0:
                devir = satis_mik / ort_miktar
            else:
                devir = Decimal("0")
            gun_stokta = (Decimal(gun_sayisi) / devir) if devir > 0 else None
            satirlar.append({
                "stok_kodu": kod,
                "stok_adi": adi,
                "birim": birim,
                "bas_miktar": b["miktar"],
                "son_miktar": s["miktar"],
                "ort_miktar": ort_miktar,
                "bas_deger": b["tutar"],
                "son_deger": s["tutar"],
                "ort_deger": ort_deger,
                "cogs": satis_mal,
                "satis_miktar": satis_mik,
                "devir_hizi": devir,
                "gun_stokta": gun_stokta,
            })
        satirlar.sort(key=lambda x: x["devir_hizi"], reverse=True)
        return {
            "baslangic": baslangic,
            "bitis": bitis,
            "gun_sayisi": gun_sayisi,
            "maliyet_yontemi": maliyet_yontemi,
            "satirlar": satirlar,
            "formul": (
                "Devir Hızı = Dönem Satış Maliyeti (COGS) / Ortalama Stok Değeri; "
                "Ortalama Stok = (Dönem Başı + Dönem Sonu) / 2; "
                "Stokta Kalma (gün) = Dönem Gün / Devir Hızı"
            ),
        }

    @staticmethod
    def stok_hareket_raporu(
        baslangic: date | None = None,
        bitis: date | None = None,
        stok: str | None = None,
        depo_adi: str | None = None,
        hareket_turu: str | None = None,
        belge_no: str | None = None,
        lot: str | None = None,
        kapsam: str | None = "aktif",
    ) -> dict[str, Any]:
        """Stok hareketleri — çoklu filtre."""
        from database.stok_kapsam import kapsam_coz, kapsam_idleri, kapsam_kosullari, kart_durumu

        kapsam = kapsam_coz(kapsam)
        stok_f = turkce_normalize((stok or "").strip())
        depo_f = (depo_adi or "").strip()
        tur_f = (hareket_turu or "").strip()
        belge_f = turkce_normalize((belge_no or "").strip())
        lot_f = turkce_normalize((lot or "").strip())

        with get_session() as session:
            depolar = {d.id: d.ad for d in session.scalars(select(Depo)).all()}
            stoklar = {s.id: s for s in session.scalars(select(StokKarti).where(*kapsam_kosullari(kapsam))).all()}
            lotlar = {l.id: l for l in session.scalars(select(StokLotu)).all()}
            q = select(StokHareketi).where(StokHareketi.stok_id.in_(kapsam_idleri(kapsam))).order_by(
                StokHareketi.tarih.desc(), StokHareketi.id.desc())
            if baslangic:
                q = q.where(StokHareketi.tarih >= baslangic)
            if bitis:
                q = q.where(StokHareketi.tarih <= bitis)
            if tur_f:
                q = q.where(StokHareketi.hareket_turu == tur_f)
            hareketler = list(session.scalars(q).all())

            satirlar = []
            for h in hareketler:
                stok_k = stoklar.get(h.stok_id)
                if not stok_k:
                    continue
                if stok_f and (
                    stok_f not in turkce_normalize(stok_k.stok_kodu or "")
                    and stok_f not in turkce_normalize(stok_k.stok_adi or "")
                ):
                    continue
                depo = depolar.get(h.depo_id, "")
                if depo_f and depo != depo_f:
                    continue
                if belge_f and belge_f not in turkce_normalize(h.belge_no or ""):
                    continue
                lot_obj = lotlar.get(h.lot_id) if h.lot_id else None
                lot_no = lot_obj.lot_no if lot_obj else ""
                if lot_f and lot_f not in turkce_normalize(lot_no):
                    continue
                yon = "+" if h.hareket_turu in GIRIS_HAREKETLERI else "−"
                satirlar.append({
                    "tarih": h.tarih,
                    "hareket_turu": h.hareket_turu,
                    "belge_no": h.belge_no,
                    "stok_kodu": stok_k.stok_kodu,
                    "stok_adi": stok_k.stok_adi,
                    "stok_id": stok_k.id,
                    "stok_durumu": kart_durumu(stok_k),
                    "depo": depo,
                    "lot_no": lot_no,
                    "yon": yon,
                    "miktar": h.miktar,
                    "birim_maliyet": h.birim_maliyet,
                    "tutar": (h.miktar or 0) * (h.birim_maliyet or 0),
                })
            return {"satirlar": satirlar}

    @staticmethod
    def bilanco_ozeti(maliyet_yontemi: str = "FIFO") -> dict[str, Any]:
        """
        Bilanço benzeri özet tablo verisi (canlı bakiyeler).

        Aktif: kasa, mevduat, POS, pozitif KMH, cari alacaklar, stok.
        Pasif: negatif KMH (kullanım), krediler, kredi kartı, tedarikçi/müşteri borçları.
        Özkaynak (hesaplanan) = Toplam Aktif − Toplam Borçlar (iki taraf dengelenir).
        """
        from database.finans_service import FinansService
        from database.kmh_ay_sonu_plan_service import kart_kmh_ozeti

        yontem = maliyet_yontemi if maliyet_yontemi in _MALIYET_ANAHTAR else "FIFO"
        sifir = Decimal("0")

        def _satir(etiket: str, tutar, *, seviye: str = "kalem", kaynak: str = "") -> dict[str, Any]:
            return {
                "etiket": etiket,
                "tutar": Decimal(str(tutar or 0)),
                "seviye": seviye,  # baslik | kalem | ara_toplam | toplam
                "kaynak": kaynak,
            }

        # --- Kasa ---
        kasa_kalemleri = []
        kasa_toplam = sifir
        for hesap in FinansService.kasa_hesaplari(aktif_only=True):
            bak = FinansService.bakiye(hesap)
            kasa_kalemleri.append(_satir(hesap.hesap_adi, bak, kaynak="kasa"))
            kasa_toplam += bak

        # --- Banka alt hesapları ---
        mevduat_kalemleri = []
        pos_kalemleri = []
        kmh_varlik = []
        kmh_borc = []
        kredi_kalemleri = []
        kk_kalemleri = []
        mevduat_toplam = sifir
        pos_toplam = sifir
        kmh_varlik_toplam = sifir
        kmh_borc_toplam = sifir
        kredi_toplam = sifir
        kk_toplam = sifir

        for kart in FinansService.banka_kartlari(aktif_only=True):
            banka = (kart.banka_adi or "Banka").strip()
            # POS dahil varlık görünümü: operasyonel açık alacak (ledger toplamı değil)
            bak = FinansService.banka_bakiyeler_varlik(kart)
            kmh_ozet = kart_kmh_ozeti(kart)

            # Birleşik toplamdan KMH alt hesapları ayrılır; aynı tutar iki kez sayılmaz
            mev = (bak.get("MEVDUAT") or sifir) - kmh_ozet["varlik"] + kmh_ozet["borc"]
            if mev != 0:
                mevduat_kalemleri.append(_satir(f"{banka} — Mevduat", mev, kaynak="mevduat"))
                mevduat_toplam += mev

            pos = bak.get("POS") or sifir
            if pos != 0:
                pos_kalemleri.append(
                    _satir(f"{banka} — POS (bekleyen)", pos, kaynak="pos")
                )
                pos_toplam += pos

            kmh = kmh_ozet["varlik"]
            if kmh > 0:
                kmh_varlik.append(_satir(f"{banka} — KMH", kmh, kaynak="kmh"))
                kmh_varlik_toplam += kmh
            if kmh_ozet["borc"] > 0:
                # Kullanılan KMH → pasif (pozitif borç tutarı)
                tutar = kmh_ozet["borc"]
                kmh_borc.append(_satir(f"{banka} — KMH kullanımı", tutar, kaynak="kmh"))
                kmh_borc_toplam += tutar

            kred = bak.get("KREDILER") or sifir
            if kred < 0:
                tutar = abs(kred)
                kredi_kalemleri.append(_satir(f"{banka} — Kredi", tutar, kaynak="kredi"))
                kredi_toplam += tutar
            elif kred > 0:
                # Fazla ödeme / alacak bakiyesi — varlık
                mevduat_kalemleri.append(
                    _satir(f"{banka} — Kredi (alacak)", kred, kaynak="kredi_alacak")
                )
                mevduat_toplam += kred

            kk = bak.get("KREDI_KARTI") or sifir
            if kk < 0:
                tutar = abs(kk)
                kk_kalemleri.append(_satir(f"{banka} — Kredi kartı", tutar, kaynak="kk"))
                kk_toplam += tutar
            elif kk > 0:
                mevduat_kalemleri.append(
                    _satir(f"{banka} — Kredi kartı (alacak)", kk, kaynak="kk_alacak")
                )
                mevduat_toplam += kk

        # --- Cari ---
        cari_alacak_kalemleri = []
        cari_borc_kalemleri = []
        cari_alacak_toplam = sifir
        cari_borc_toplam = sifir
        for ozet in CariService.listele(hizli=True):
            cari = ozet["cari"]
            if not getattr(cari, "aktif", True):
                continue
            bak = Decimal(str(ozet.get("bakiye") or 0))
            if bak == 0:
                continue
            etiket = f"{cari.cari_kodu} — {cari.unvan}"
            # bakiye > 0 → Borçlu (bize borçlu) = alacak / varlık
            # bakiye < 0 → Alacaklı (biz borçluyuz) = borç / pasif
            if bak > 0:
                cari_alacak_kalemleri.append(_satir(etiket, bak, kaynak="cari_alacak"))
                cari_alacak_toplam += bak
            else:
                cari_borc_kalemleri.append(_satir(etiket, abs(bak), kaynak="cari_borc"))
                cari_borc_toplam += abs(bak)

        cari_alacak_kalemleri.sort(key=lambda s: s["tutar"], reverse=True)
        cari_borc_kalemleri.sort(key=lambda s: s["tutar"], reverse=True)

        # --- Stok ---
        envanter = RaporService.stok_envanter(maliyet_yontemi=yontem, sadece_pozitif=True)
        stok_toplam = Decimal(str(envanter.get("toplam_tutar") or 0))
        stok_kalemleri = [
            _satir(f"Stoklar ({yontem})", stok_toplam, kaynak="stok"),
        ]

        # --- Aktif ağacı ---
        aktif: list[dict[str, Any]] = []
        aktif.append(_satir("DÖNEN VARLIKLAR", sifir, seviye="baslik"))

        def _bolum(hedef, baslik, toplam, kalemler, kaynak):
            if toplam == 0 and not kalemler:
                return
            hedef.append(_satir(baslik, toplam, seviye="ara_toplam", kaynak=kaynak))
            hedef.extend(kalemler)

        _bolum(aktif, "Kasa yekünü", kasa_toplam, kasa_kalemleri, "kasa")
        _bolum(aktif, "Banka mevduat yekünü", mevduat_toplam, mevduat_kalemleri, "mevduat")
        _bolum(aktif, "POS bakiyeleri", pos_toplam, pos_kalemleri, "pos")
        _bolum(aktif, "KMH (pozitif bakiye)", kmh_varlik_toplam, kmh_varlik, "kmh")

        _bolum(aktif, "Cari alacaklar toplamı", cari_alacak_toplam, [], "cari_alacak")
        for s in cari_alacak_kalemleri[:15]:
            aktif.append(s)
        if len(cari_alacak_kalemleri) > 15:
            kalan = sum((s["tutar"] for s in cari_alacak_kalemleri[15:]), sifir)
            aktif.append(
                _satir(f"… ve {len(cari_alacak_kalemleri) - 15} cari daha", kalan, kaynak="cari_alacak")
            )

        _bolum(aktif, "Stoklar toplamı", stok_toplam, stok_kalemleri, "stok")

        toplam_aktif = (
            kasa_toplam
            + mevduat_toplam
            + pos_toplam
            + kmh_varlik_toplam
            + cari_alacak_toplam
            + stok_toplam
        )
        aktif.append(_satir("TOPLAM VARLIKLAR (AKTİF)", toplam_aktif, seviye="toplam"))

        # --- Pasif ağacı ---
        pasif: list[dict[str, Any]] = []
        pasif.append(_satir("KISA / UZUN VADELİ BORÇLAR", sifir, seviye="baslik"))

        _bolum(pasif, "Toplam KMH kullanımı", kmh_borc_toplam, kmh_borc, "kmh")
        _bolum(pasif, "Toplam kredi borcu", kredi_toplam, kredi_kalemleri, "kredi")
        _bolum(pasif, "Toplam kredi kartı borcu", kk_toplam, kk_kalemleri, "kk")

        _bolum(pasif, "Cari borçlar toplamı", cari_borc_toplam, [], "cari_borc")
        for s in cari_borc_kalemleri[:15]:
            pasif.append(s)
        if len(cari_borc_kalemleri) > 15:
            kalan = sum((s["tutar"] for s in cari_borc_kalemleri[15:]), sifir)
            pasif.append(
                _satir(f"… ve {len(cari_borc_kalemleri) - 15} cari daha", kalan, kaynak="cari_borc")
            )

        toplam_borclar = kmh_borc_toplam + kredi_toplam + kk_toplam + cari_borc_toplam
        ozkaynak = toplam_aktif - toplam_borclar

        pasif.append(_satir("TOPLAM BORÇLAR", toplam_borclar, seviye="ara_toplam"))
        pasif.append(
            _satir(
                "Özkaynak / net varlık (hesaplanan)",
                ozkaynak,
                seviye="ara_toplam",
                kaynak="ozkaynak",
            )
        )
        toplam_pasif = toplam_borclar + ozkaynak  # = toplam_aktif
        pasif.append(_satir("TOPLAM KAYNAKLAR (PASİF)", toplam_pasif, seviye="toplam"))

        return {
            "tarih": date.today(),
            "maliyet_yontemi": yontem,
            "aktif": aktif,
            "pasif": pasif,
            "ozet": {
                "kasa": kasa_toplam,
                "mevduat": mevduat_toplam,
                "pos": pos_toplam,
                "kmh_varlik": kmh_varlik_toplam,
                "cari_alacak": cari_alacak_toplam,
                "stok": stok_toplam,
                "toplam_aktif": toplam_aktif,
                "kmh_borc": kmh_borc_toplam,
                "kredi": kredi_toplam,
                "kk": kk_toplam,
                "cari_borc": cari_borc_toplam,
                "toplam_borclar": toplam_borclar,
                "ozkaynak": ozkaynak,
                "toplam_pasif": toplam_pasif,
                "denge": toplam_aktif - toplam_pasif,
            },
        }

    @staticmethod
    def gelir_tablosu(
        baslangic: date,
        bitis: date,
        maliyet_yontemi: str = "FIFO",
        karsilastirma_baslangic: date | None = None,
        karsilastirma_bitis: date | None = None,
    ) -> dict[str, Any]:
        """
        Klasik gelir tablosu (P&L) — tarih aralığı.

        Giderler belge türüne göre değil, gider grubu (kart sınıflandırması) altında bir kez
        toplanır. Varsayılan son satır «Vergi öncesi yönetim sonucu»dır.
        """
        from datetime import datetime as _dt

        from database.gelir_gider_kaynak import gelir_gider_ozeti

        if bitis < baslangic:
            raise ValueError("Bitiş, başlangıçtan önce olamaz.")

        yontem = maliyet_yontemi if maliyet_yontemi in _MALIYET_ANAHTAR else "FIFO"
        sifir = Decimal("0")

        def _satir(
            etiket: str,
            tutar,
            *,
            seviye: str = "kalem",
            kaynak: str = "",
            tutar_b=None,
            detay: str = "yok",
            bilesen=None,
        ) -> dict[str, Any]:
            satir = {
                "etiket": etiket,
                "tutar": Decimal(str(tutar or 0)),
                "tutar_b": None if tutar_b is None else Decimal(str(tutar_b)),
                "seviye": seviye,
                "kaynak": kaynak,
                "detay": detay,
            }
            if bilesen is not None:
                satir["bilesen"] = bilesen
            return satir

        def _tek_donem(b0: date, e0: date) -> dict[str, Any]:
            onceki_gun = date.fromordinal(b0.toordinal() - 1)
            bas_env = RaporService.stok_envanter(
                tarih=onceki_gun, maliyet_yontemi=yontem, sadece_pozitif=True
            )
            son_env = RaporService.stok_envanter(
                tarih=e0, maliyet_yontemi=yontem, sadece_pozitif=True
            )
            donem_basi_emtia = Decimal(str(bas_env.get("toplam_tutar") or 0))
            donem_sonu_emtia = Decimal(str(son_env.get("toplam_tutar") or 0))

            brut_satis = satis_iskonto = sifir
            satis_iade_brut = satis_iade_iskonto = sifir
            alis_brut = alis_iskonto = sifir
            alis_iade_brut = alis_iade_iskonto = sifir
            hizmet_gelir = sifir

            with get_session() as session:
                # Satış Kâr Analizi ile aynı kapsam: onaylı, silinmemiş, iptal değil
                from sqlalchemy import or_

                for fatura in session.scalars(
                    select(SatisFaturasi)
                    .where(
                        SatisFaturasi.durum != "İPTAL",
                        SatisFaturasi.onaylandi.is_(True),
                        or_(SatisFaturasi.is_deleted.is_(False), SatisFaturasi.is_deleted.is_(None)),
                        SatisFaturasi.fatura_tarihi >= b0,
                        SatisFaturasi.fatura_tarihi <= e0,
                    )
                    .options(selectinload(SatisFaturasi.satirlar))
                ).all():
                    if fatura.fatura_tarihi < b0 or fatura.fatura_tarihi > e0:
                        continue
                    t = SatisFaturasiService.toplam(fatura.satirlar)
                    brut_satis += Decimal(str(t["ara_toplam"]))
                    satis_iskonto += Decimal(str(t["iskonto"]))

                for iade in session.scalars(
                    select(SatisIadeFaturasi)
                    .where(SatisIadeFaturasi.durum != "İPTAL", SatisIadeFaturasi.iade_tarihi >= b0,
                           SatisIadeFaturasi.iade_tarihi <= e0)
                    .options(selectinload(SatisIadeFaturasi.satirlar))
                ).all():
                    if iade.iade_tarihi < b0 or iade.iade_tarihi > e0:
                        continue
                    t = SatisIadeFaturasiService.toplam(iade.satirlar)
                    satis_iade_brut += Decimal(str(t["ara_toplam"]))
                    satis_iade_iskonto += Decimal(str(t["iskonto"]))

                for fatura in session.scalars(
                    select(AlisFaturasi)
                    .where(AlisFaturasi.durum != "İPTAL", AlisFaturasi.fatura_tarihi >= b0,
                           AlisFaturasi.fatura_tarihi <= e0)
                    .options(selectinload(AlisFaturasi.satirlar))
                ).all():
                    if fatura.fatura_tarihi < b0 or fatura.fatura_tarihi > e0:
                        continue
                    t = AlisFaturasiService.toplam(fatura.satirlar)
                    alis_brut += Decimal(str(t["ara_toplam"]))
                    alis_iskonto += Decimal(str(t["iskonto"]))

                for iade in session.scalars(
                    select(AlisIadeFaturasi)
                    .where(AlisIadeFaturasi.durum.not_in(("İPTAL", "TASLAK")), AlisIadeFaturasi.iade_tarihi >= b0,
                           AlisIadeFaturasi.iade_tarihi <= e0)
                    .options(selectinload(AlisIadeFaturasi.satirlar))
                ).all():
                    if iade.iade_tarihi < b0 or iade.iade_tarihi > e0:
                        continue
                    t = AlisIadeFaturasiService.toplam(iade.satirlar)
                    alis_iade_brut += Decimal(str(t["ara_toplam"]))
                    alis_iade_iskonto += Decimal(str(t["iskonto"]))

            gg = gelir_gider_ozeti(b0, e0)
            maliyete_aktarilan = gg["maliyete_aktarilan"]
            satis_iade_net = satis_iade_brut - satis_iade_iskonto
            # Satır toplamı (ara − iskonto − iade). Belge geneli indirim/masraf/yuvarlama yok.
            net_satir_bazli = brut_satis - satis_iskonto - satis_iade_net
            alis_iade_net = alis_iade_brut - alis_iade_iskonto
            net_alislar = alis_brut - alis_iskonto - alis_iade_net + maliyete_aktarilan
            # Klasik stok denklemi (bilgi/mutabakat): dönem başı + net alış − dönem sonu.
            # Net satış + SMM + brüt kâr: Satış Kâr Analizi ile aynı motor (belge_duzeltme dahil).
            smm_stok_denklemi = donem_basi_emtia + net_alislar - donem_sonu_emtia
            from database.satis_kar_analiz_service import KarAnalizFiltre, SatisKarAnalizService

            # Yetki kapısı olmadan aynı satır motoru (analiz() maliyet_zorunlu ister;
            # gelir tablosu zaten rapor ekranından açılır).
            _ka_filtre = KarAnalizFiltre(
                baslangic=b0,
                bitis=e0,
                maliyet_yontemi=yontem,
                iadeleri_dahil=True,
            )
            _ka = SatisKarAnalizService._derle(
                _ka_filtre, SatisKarAnalizService._satirlari_yukle(_ka_filtre)
            )
            smm = Decimal(str(_ka.ozet.get("maliyet") or 0))
            smm_mutabakat = smm_stok_denklemi - smm
            # Ürün neti hizmeti içermez. Düzeltme satırı, hizmet ayrımından önceki köprüyü korur.
            hizmet_gelir = Decimal(str(_ka.ozet.get("hizmet_net") or 0))
            hizmet_maliyet = Decimal(str(_ka.ozet.get("hizmet_maliyet") or 0))
            hizmet_katki = Decimal(str(_ka.ozet.get("hizmet_katki") or 0))
            hizmet_eksik = Decimal(str(_ka.ozet.get("hizmet_bulunamayan") or 0))
            net_satislar = Decimal(str(_ka.ozet.get("net_satis") or 0))
            maliyetli_net = Decimal(str(_ka.ozet.get("maliyetli_net") or 0))
            # Yalnız «maliyet bulunamadı» (gerçek sıfır kâra dahil; burada yok)
            sifir_eksik_satis = Decimal(
                str(_ka.ozet.get("bulunamayan_net") or _ka.ozet.get("sifir_satis") or 0)
            )
            dogrulanmis_sifir_net = Decimal(str(_ka.ozet.get("dogrulanmis_sifir_net") or 0))
            satis_belge_duzeltme = (net_satislar + hizmet_gelir) - net_satir_bazli
            # Brüt kâr = (bilinen + gerçek sıfır) net − SMM; bulunamayan kesin kâr sayılmaz.
            brut_kar = Decimal(str(_ka.ozet.get("brut_kar") or (maliyetli_net - smm)))
            kar_eksik = bool(_ka.ozet.get("kar_eksik"))
            from database.kar_maliyet_kurallari import HESAPLAMA_SURUM

            hesaplama_surum = str(_ka.ozet.get("hesaplama_surum") or HESAPLAMA_SURUM)

            banka_faiz_geliri = gg["banka_gelir"]
            diger_gelir = gg["diger_gelir"]
            from database.gelir_tablosu_detay import toplam_brut_kar_hesapla

            gider_ozet = gg
            # Maliyete aktarılan pay bağlı gider sınıfından düşülmüştür.
            O, F, E = gg["O"], gg["F"], gg["E"]
            # Hizmet geliri KA net satış / brüt kâra dahil (1.3+); ikinci kez ekleme.
            # Banka faiz geliri satış kârında yoktur; toplam brüt kâra bir kez girer.
            # Komisyon düzeltmesi E içinde eksidir, burada tekrar gelir sayılmaz.
            kar_toplam = toplam_brut_kar_hesapla(
                brut_kar=brut_kar,
                hizmet_katki=hizmet_katki,
                banka_faiz=banka_faiz_geliri,
                faaliyet=O,
                finansman=F,
                diger_gelir=diger_gelir,
            )
            toplam_brut_kar = kar_toplam["toplam_brut_kar"]
            yonetim = kar_toplam["yonetim_sonucu"]

            return {
                "baslangic": b0,
                "bitis": e0,
                "onceki_gun": onceki_gun,
                "hesaplama_surum": hesaplama_surum,
                "brut_satis": brut_satis,
                "satis_iskonto": satis_iskonto,
                "satis_iade_net": satis_iade_net,
                "net_satir_bazli": net_satir_bazli,
                "satis_belge_duzeltme": satis_belge_duzeltme,
                "net_satislar": net_satislar,
                "maliyetli_net": maliyetli_net,
                "sifir_eksik_satis": sifir_eksik_satis,
                "dogrulanmis_sifir_net": dogrulanmis_sifir_net,
                "kar_eksik": kar_eksik,
                "donem_basi_emtia": donem_basi_emtia,
                "alis_net_gosterim": alis_brut - alis_iskonto,
                "alis_iade_net": alis_iade_net,
                "maliyete_aktarilan": maliyete_aktarilan,
                "net_alislar": net_alislar,
                "donem_sonu_emtia": donem_sonu_emtia,
                "smm_stok_denklemi": smm_stok_denklemi,
                "smm_mutabakat": smm_mutabakat,
                "smm": smm,
                "brut_kar": brut_kar,
                "toplam_brut_kar": toplam_brut_kar,
                "ek_gelir": kar_toplam["ek_gelir"],
                "hizmet_gelir": hizmet_gelir,
                "hizmet_maliyet": hizmet_maliyet,
                "hizmet_katki": hizmet_katki,
                "hizmet_eksik": hizmet_eksik,
                "banka_faiz_geliri": banka_faiz_geliri,
                "diger_gelir": diger_gelir,
                "belirsiz": gg["belirsiz"],
                "O": O,
                "F": F,
                "E": E,
                "yonetim_sonucu": yonetim,
                "gruplar": gider_ozet["gruplar"],
                "siniflandirilmamis": gider_ozet["siniflandirilmamis"],
            }

        a = _tek_donem(baslangic, bitis)
        b = None
        if karsilastirma_baslangic is not None and karsilastirma_bitis is not None:
            if karsilastirma_bitis < karsilastirma_baslangic:
                raise ValueError("Karşılaştırma bitişi başlangıçtan önce olamaz.")
            b = _tek_donem(karsilastirma_baslangic, karsilastirma_bitis)

        def _b(alan: str):
            return None if b is None else b.get(alan)

        satirlar: list[dict[str, Any]] = []
        satirlar.append(_satir("SATIŞLAR", sifir, seviye="baslik"))
        satirlar.append(_satir("Brüt satışlar", a["brut_satis"], tutar_b=_b("brut_satis"), kaynak="brut_satis"))
        if a["satis_iskonto"] or (b and b["satis_iskonto"]):
            satirlar.append(
                _satir(
                    "Satış iskontoları (−)",
                    -a["satis_iskonto"],
                    tutar_b=None if b is None else -b["satis_iskonto"],
                    kaynak="satis_iskonto",
                )
            )
        satirlar.append(
            _satir(
                "Satıştan iadeler (−)",
                -a["satis_iade_net"],
                tutar_b=None if b is None else -b["satis_iade_net"],
                kaynak="satis_iade",
            )
        )
        if a.get("satis_belge_duzeltme") or (b and b.get("satis_belge_duzeltme")):
            satirlar.append(
                _satir(
                    "Belge geneli indirim/masraf/yuvarlama",
                    a["satis_belge_duzeltme"],
                    tutar_b=_b("satis_belge_duzeltme"),
                    kaynak="satis_belge_duzeltme",
                )
            )
        if a.get("hizmet_gelir") or (b and b.get("hizmet_gelir")):
            satirlar.append(
                _satir(
                    "Hizmet gelirleri (ürün netinden çıkarıldı) (−)",
                    -(a.get("hizmet_gelir") or sifir),
                    tutar_b=None if b is None else -(b.get("hizmet_gelir") or sifir),
                    kaynak="hizmet_gelir_cikarim",
                )
            )
        satirlar.append(
            _satir(
                "Ürün net satışları",
                a["net_satislar"],
                tutar_b=_b("net_satislar"),
                seviye="ara_toplam",
                kaynak="net_satis",
                detay="belge",
            )
        )
        if a.get("dogrulanmis_sifir_net"):
            satirlar.append(
                _satir(
                    "Gerçek sıfır maliyetli satış (kâra dahil)",
                    a.get("dogrulanmis_sifir_net") or sifir,
                    tutar_b=_b("dogrulanmis_sifir_net"),
                    kaynak="dogrulanmis_sifir_net",
                )
            )
        if a.get("kar_eksik") or a.get("sifir_eksik_satis"):
            satirlar.append(
                _satir(
                    "Maliyet bulunamadı (−, kesin kâra dahil değil)",
                    -a.get("sifir_eksik_satis") or sifir,
                    tutar_b=None if b is None else -(b.get("sifir_eksik_satis") or sifir),
                    kaynak="sifir_eksik_satis",
                )
            )
            satirlar.append(
                _satir(
                    "Net satışlar (maliyeti bilinen + gerçek sıfır)",
                    a.get("maliyetli_net") or sifir,
                    tutar_b=_b("maliyetli_net"),
                    seviye="ara_toplam",
                    kaynak="maliyetli_net",
                )
            )

        satirlar.append(_satir("SATILAN MALIN MALİYETİ (SMM)", sifir, seviye="baslik"))
        satirlar.append(
            _satir("Dönem başı emtia", a["donem_basi_emtia"], tutar_b=_b("donem_basi_emtia"), kaynak="donem_basi")
        )
        satirlar.append(
            _satir("Dönem içi alışlar", a["alis_net_gosterim"], tutar_b=_b("alis_net_gosterim"), kaynak="alis")
        )
        if a["alis_iade_net"] or (b and b["alis_iade_net"]):
            satirlar.append(
                _satir(
                    "Satınalma iadeleri (−)",
                    -a["alis_iade_net"],
                    tutar_b=None if b is None else -b["alis_iade_net"],
                    kaynak="alis_iade",
                )
            )
        if a["maliyete_aktarilan"] or (b and b["maliyete_aktarilan"]):
            satirlar.append(
                _satir(
                    "Maliyete aktarılan masraflar",
                    a["maliyete_aktarilan"],
                    tutar_b=_b("maliyete_aktarilan"),
                    kaynak="masraf_dagitimi",
                )
            )
        satirlar.append(
            _satir("Net alışlar", a["net_alislar"], tutar_b=_b("net_alislar"), seviye="ara_toplam", kaynak="net_alis")
        )
        satirlar.append(
            _satir(
                "Dönem sonu emtia (−)",
                -a["donem_sonu_emtia"],
                tutar_b=None if b is None else -b["donem_sonu_emtia"],
                kaynak="donem_sonu",
            )
        )
        satirlar.append(
            _satir(
                "Stok denklemi SMM",
                a["smm_stok_denklemi"],
                tutar_b=_b("smm_stok_denklemi"),
                seviye="ara_toplam",
                kaynak="smm_stok_denklemi",
            )
        )
        if a["smm_mutabakat"] or (b and b.get("smm_mutabakat")):
            satirlar.append(
                _satir(
                    "Stok mutabakat (satış FIFO − denklem) (−)",
                    -a["smm_mutabakat"],
                    tutar_b=None if b is None else -b.get("smm_mutabakat"),
                    kaynak="smm_mutabakat",
                )
            )
        satirlar.append(
            _satir(
                "Ürün satılan malın maliyeti",
                a["smm"],
                tutar_b=_b("smm"),
                seviye="ara_toplam",
                kaynak="smm",
                detay="belge",
            )
        )
        satirlar.append(
            _satir(
                "Doğrulanmış ürün brüt kârı (maliyeti bilinen kapsam)",
                a["brut_kar"],
                tutar_b=_b("brut_kar"),
                seviye="toplam",
                kaynak="brut_kar",
            )
        )

        if a["hizmet_gelir"] or (b and b.get("hizmet_gelir")):
            satirlar.append(
                _satir(
                    "Hizmet gelirleri (ürün satışına dahil değil)",
                    a["hizmet_gelir"],
                    tutar_b=_b("hizmet_gelir"),
                    seviye="kalem",
                    kaynak="hizmet_gelir",
                    detay="belge",
                )
            )
        if a.get("hizmet_maliyet") or (b and b.get("hizmet_maliyet")):
            satirlar.append(
                _satir(
                    "Hizmet doğrudan maliyeti (−)",
                    -(a.get("hizmet_maliyet") or sifir),
                    tutar_b=None if b is None else -(b.get("hizmet_maliyet") or sifir),
                    kaynak="hizmet_maliyet",
                    detay="belge",
                )
            )
        if (a.get("hizmet_katki") or sifir) != (a.get("hizmet_gelir") or sifir) or (
            b and (b.get("hizmet_katki") or sifir) != (b.get("hizmet_gelir") or sifir)
        ):
            satirlar.append(
                _satir(
                    "Hizmet katkısı (doğrulanmış)",
                    a.get("hizmet_katki") or sifir,
                    tutar_b=_b("hizmet_katki"),
                    seviye="ara_toplam",
                    kaynak="hizmet_katki",
                )
            )
        if a.get("banka_faiz_geliri") or (b and b.get("banka_faiz_geliri")):
            satirlar.append(
                _satir(
                    "Banka faiz ve diğer banka gelirleri (ürün kârında yok)",
                    a.get("banka_faiz_geliri") or sifir,
                    tutar_b=_b("banka_faiz_geliri"),
                    kaynak="banka_faiz_geliri",
                    detay="belge",
                )
            )
        if a.get("diger_gelir") or (b and b.get("diger_gelir")):
            satirlar.append(
                _satir(
                    "Diğer ticari gelirler (ürün kârında yok)",
                    a.get("diger_gelir") or sifir,
                    tutar_b=_b("diger_gelir"),
                    kaynak="diger_gelir",
                    detay="belge",
                )
            )

        toplam_bilesen = [
            {
                "ad": "Doğrulanmış ürün brüt kârı",
                "tutar": a["brut_kar"],
                "tutar_b": _b("brut_kar"),
                "eklenen": True,
            },
            {
                "ad": "Hizmet katkısı",
                "tutar": a.get("hizmet_katki") or sifir,
                "tutar_b": _b("hizmet_katki"),
                "eklenen": True,
            },
            {
                "ad": "Banka faiz ve diğer banka gelirleri",
                "tutar": a.get("banka_faiz_geliri") or sifir,
                "tutar_b": _b("banka_faiz_geliri"),
                "eklenen": True,
            },
        ]
        if a.get("diger_gelir") or (b and b.get("diger_gelir")):
            toplam_bilesen.append({
                "ad": "Diğer ticari gelirler",
                "tutar": a.get("diger_gelir") or sifir,
                "tutar_b": _b("diger_gelir"),
                "eklenen": True,
            })
        if a.get("hizmet_eksik"):
            toplam_bilesen.append(
                {
                    "ad": "Maliyeti bulunamayan hizmet geliri",
                    "tutar": a.get("hizmet_eksik") or sifir,
                    "tutar_b": _b("hizmet_eksik"),
                    "eklenen": False,
                    "neden": "Doğrulanmış hizmet katkısına alınmadı",
                }
            )
        if a.get("kar_eksik") or a.get("sifir_eksik_satis"):
            toplam_bilesen.append(
                {
                    "ad": "Maliyeti bulunamayan net satış",
                    "tutar": a.get("sifir_eksik_satis") or sifir,
                    "tutar_b": _b("sifir_eksik_satis"),
                    "eklenen": False,
                    "neden": "Kesin kâra dahil değil; bu toplam tam dönem kârı değildir",
                }
            )
        satirlar.append(
            _satir(
                "Toplam brüt kâr (ürün + hizmet katkısı + diğer gelirler)",
                a["toplam_brut_kar"],
                tutar_b=_b("toplam_brut_kar"),
                seviye="toplam",
                kaynak="toplam_brut_kar",
                detay="bilesen",
                bilesen=toplam_bilesen,
            )
        )

        # Faaliyet giderleri — grup ağacı (belge türü değil)
        satirlar.append(_satir("FAALİYET GİDERLERİ (O)", sifir, seviye="baslik"))
        sinif_sira = {"ISLETME": 0, "PERSONEL": 1, "ARAC": 2, "SINIFSIZ": 3}
        a_grup = {k: v for k, v in a["gruplar"].items() if v.get("sonuc_yeri") != "F"}
        b_grup = {k: v for k, v in (b["gruplar"] if b else {}).items() if v.get("sonuc_yeri") != "F"}
        def _sinif_anahtar(k: str) -> tuple:
            kod = (a_grup.get(k) or b_grup.get(k) or {}).get("kod") or k
            return (sinif_sira.get(kod, 9), kod)

        for kod in sorted(set(a_grup) | set(b_grup), key=_sinif_anahtar):
            ga = a_grup.get(kod, {"ad": (b_grup.get(kod) or {}).get("ad", kod), "kod": kod, "net": sifir, "alt": {}})
            gb = b_grup.get(kod)
            sinif_kod = ga.get("kod") or kod
            satirlar.append(
                _satir(
                    ga.get("ad") or kod,
                    ga.get("net") or sifir,
                    tutar_b=None if gb is None else gb.get("net"),
                    seviye="grup",
                    kaynak=f"grup:{sinif_kod}",
                )
            )
            alt_kodlar = set(ga.get("alt") or {}) | set((gb or {}).get("alt") or {})
            for ak in sorted(alt_kodlar):
                aa = (ga.get("alt") or {}).get(ak, {"ad": ak, "net": sifir})
                bb = ((gb or {}).get("alt") or {}).get(ak)
                satirlar.append(
                    _satir(
                        "  " + (aa.get("ad") or ak),
                        aa.get("net") or sifir,
                        tutar_b=None if bb is None else bb.get("net"),
                        seviye="alt",
                        kaynak=f"alt:{sinif_kod}:{ak}",
                    )
                )
        if a["maliyete_aktarilan"]:
            satirlar.append(
                _satir(
                    "Maliyete aktarılan masraflar (−)",
                    -a["maliyete_aktarilan"],
                    tutar_b=None if b is None else -b["maliyete_aktarilan"],
                    kaynak="masraf_dagitimi",
                )
            )
        satirlar.append(
            _satir("Faaliyet giderleri toplamı", a["O"], tutar_b=_b("O"), seviye="ara_toplam", kaynak="O")
        )

        satirlar.append(_satir("FİNANSMAN GİDERLERİ (F)", sifir, seviye="baslik"))
        a_f = {k: v for k, v in a["gruplar"].items() if v.get("sonuc_yeri") == "F"}
        b_f = {k: v for k, v in (b["gruplar"] if b else {}).items() if v.get("sonuc_yeri") == "F"}
        for kod in sorted(set(a_f) | set(b_f), key=lambda k: -(a_f.get(k, {}).get("net") or sifir)):
            ga = a_f.get(kod, {"ad": kod, "kod": kod, "net": sifir})
            gb = b_f.get(kod)
            sinif_kod = ga.get("kod") or kod
            satirlar.append(
                _satir(
                    ga.get("ad") or sinif_kod,
                    ga.get("net") or sifir,
                    tutar_b=None if gb is None else gb.get("net"),
                    seviye="grup",
                    kaynak=f"finans:{sinif_kod}",
                )
            )
            alt_kodlar = set((ga.get("alt") or {})) | set(((gb or {}).get("alt") or {}))
            for ak in sorted(alt_kodlar):
                aa = (ga.get("alt") or {}).get(ak, {"ad": ak, "net": sifir})
                bb = ((gb or {}).get("alt") or {}).get(ak)
                satirlar.append(
                    _satir(
                        "  " + (aa.get("ad") or ak),
                        aa.get("net") or sifir,
                        tutar_b=None if bb is None else bb.get("net"),
                        seviye="alt",
                        kaynak=f"alt:{sinif_kod}:{ak}",
                    )
                )
        satirlar.append(
            _satir("Finansman giderleri toplamı", a["F"], tutar_b=_b("F"), seviye="ara_toplam", kaynak="F")
        )
        satirlar.append(
            _satir("Toplam giderler (E = O + F)", a["E"], tutar_b=_b("E"), seviye="ara_toplam", kaynak="E")
        )
        yonetim_bilesen = [
            {
                "ad": "Toplam brüt kâr (ürün + hizmet katkısı + diğer gelirler)",
                "tutar": a["toplam_brut_kar"],
                "tutar_b": _b("toplam_brut_kar"),
                "eklenen": True,
            },
            {
                "ad": "Faaliyet giderleri (−)",
                "tutar": -a["O"],
                "tutar_b": None if b is None else -b["O"],
                "eklenen": True,
            },
            {
                "ad": "Finansman giderleri (−)",
                "tutar": -a["F"],
                "tutar_b": None if b is None else -b["F"],
                "eklenen": True,
            },
        ]
        satirlar.append(
            _satir(
                "Vergi öncesi yönetim sonucu",
                a["yonetim_sonucu"],
                tutar_b=_b("yonetim_sonucu"),
                seviye="toplam",
                kaynak="yonetim_sonucu",
                detay="bilesen",
                bilesen=yonetim_bilesen,
            )
        )

        for s in satirlar:
            k = s.get("kaynak") or ""
            if s.get("detay") == "yok" and (
                k in ("O", "F", "E", "masraf_dagitimi")
                or k.startswith(("grup:", "alt:", "finans:"))
            ):
                s["detay"] = "belge"

        def _bilesen_bagla(kaynak: str, bilesen: list) -> None:
            for s in satirlar:
                if s.get("kaynak") == kaynak and "bilesen" not in s:
                    s["bilesen"] = bilesen
                    s["detay"] = "bilesen"
                    return

        _bilesen_bagla(
            "brut_kar",
            [
                {
                    "ad": "Net satış (maliyeti bilinen + gerçek sıfır)",
                    "tutar": a.get("maliyetli_net") or sifir,
                    "tutar_b": _b("maliyetli_net"),
                    "eklenen": True,
                },
                {
                    "ad": "Satılan malın maliyeti (−)",
                    "tutar": -a["smm"],
                    "tutar_b": None if b is None else -b["smm"],
                    "eklenen": True,
                },
                {
                    "ad": "Maliyeti bulunamayan net satış",
                    "tutar": a.get("sifir_eksik_satis") or sifir,
                    "tutar_b": _b("sifir_eksik_satis"),
                    "eklenen": False,
                    "neden": "Kesin brüt kâra dahil edilmedi",
                },
            ],
        )

        sonuc = {
            "baslangic": baslangic,
            "bitis": bitis,
            "maliyet_yontemi": yontem,
            "donem_basi_tarih": a["onceki_gun"],
            "donem_sonu_tarih": bitis,
            "satirlar": satirlar,
            "hesap_zamani": _dt.now(),
            "ozet": {
                "hesaplama_surum": a.get("hesaplama_surum"),
                "brut_satislar": a["brut_satis"],
                "satis_iskonto": a["satis_iskonto"],
                "satis_iadeleri": a["satis_iade_net"],
                "satis_belge_duzeltme": a["satis_belge_duzeltme"],
                "net_satislar": a["net_satislar"],
                "maliyetli_net": a.get("maliyetli_net"),
                "sifir_eksik_satis": a.get("sifir_eksik_satis"),
                "dogrulanmis_sifir_net": a.get("dogrulanmis_sifir_net"),
                "kar_eksik": a.get("kar_eksik"),
                "donem_basi_emtia": a["donem_basi_emtia"],
                "donem_ici_alislar": a["alis_net_gosterim"],
                "alis_iadeleri": a["alis_iade_net"],
                "maliyete_aktarilan_masraf": a["maliyete_aktarilan"],
                "net_alislar": a["net_alislar"],
                "donem_sonu_emtia": a["donem_sonu_emtia"],
                "smm_stok_denklemi": a["smm_stok_denklemi"],
                "smm_mutabakat": a["smm_mutabakat"],
                "smm": a["smm"],
                "brut_kar": a["brut_kar"],
                "toplam_brut_kar": a["toplam_brut_kar"],
                "ek_gelir": a.get("ek_gelir"),
                "hizmet_gelir": a["hizmet_gelir"],
                "hizmet_maliyet": a.get("hizmet_maliyet"),
                "hizmet_katki": a.get("hizmet_katki"),
                "hizmet_eksik": a.get("hizmet_eksik"),
                "banka_faiz_geliri": a.get("banka_faiz_geliri"),
                "diger_gelir": a.get("diger_gelir"),
                "belirsiz_adet": len(a.get("belirsiz") or []),
                "toplam_giderler": a["E"],
                "faaliyet_gider": a["O"],
                "finansman_gider": a["F"],
                "siniflandirilmamis": a.get("siniflandirilmamis"),
                "yonetim_sonucu": a["yonetim_sonucu"],
                "net_kar": a["yonetim_sonucu"],  # geriye uyum
            },
            "notlar": (
                "Tutarlar KDV hariçtir. Gider sınıfı karttaki güncel gider sınıfıdır; "
                "eski hareketin eski grup adı sınıfı değiştirmez. Dört sınıf ve "
                "sınıflandırılmamış satırlar bir kez toplanır. Son satır vergi öncesi yönetim sonucudur (tahminî vergi üretilmez). "
                f"Dönem başı emtia {a['onceki_gun'].strftime('%d.%m.%Y')}; dönem sonu bitiş günü. "
                "Net satış ve SMM, Satış Kâr Analizi ile aynı motordan gelir (belge geneli "
                "indirim/masraf/yuvarlama net satışa dahildir). Brüt kâr = (maliyeti bilinen + "
                "gerçek sıfır maliyetli) net − SMM. «Maliyet bulunamadı» kesin kâra dahil edilmez; "
                "kayıtlı 0 tek başına gerçek sıfır değildir. Stok denklemi ile satış FIFO farkı "
                "mutabakatta gösterilir; mutabakat farkı kaynaksız açılış yazılmaz. "
                "Ürün net satışı ve ürün brüt kârı hizmeti içermez. "
                "Toplam brüt kâr = ürün brüt kârı + doğrulanmış hizmet katkısı + banka geliri. "
                "Maliyeti bulunamayan satış ve maliyeti bulunamayan hizmet kesin kâra dahil değildir. "
                f"Hesaplama sürümü: {a.get('hesaplama_surum')}."
            ),
        }
        if a.get("belirsiz"):
            sonuc["notlar"] = (
                f"İnceleme gerekiyor: {len(a['belirsiz'])} hareketin gelir/gider niteliği veya tutarı "
                "doğrulanamadı; sonuca katılmadı. " + sonuc["notlar"]
            )
        if b is not None:
            sonuc["karsilastirma"] = {
                "baslangic": b["baslangic"],
                "bitis": b["bitis"],
                "ozet": {
                    "net_satislar": b["net_satislar"],
                    "smm": b["smm"],
                    "brut_kar": b["brut_kar"],
                    "toplam_brut_kar": b["toplam_brut_kar"],
                    "toplam_giderler": b["E"],
                    "yonetim_sonucu": b["yonetim_sonucu"],
                },
            }
        return sonuc
