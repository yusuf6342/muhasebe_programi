"""Açık carinin ürün adayları ve ürün hareketleri — salt okunur sorgu.

Aday kümesi genel stok kataloğundan değil, carinin belge satırlarından kurulur.
Cari eşlemesi belge.cari_id iledir. Pasif stok kartı aday ve sonuçta yoktur.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select

from database.database import get_session
from database.iskonto_hesap_service import iskonto_carpani, satir_iskonto_hesapla
from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
from database.models.alis_iade_faturasi import AlisIadeFaturasi, AlisIadeFaturasiSatiri
from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
from database.models.cari import Cari
from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeFaturasiSatiri
from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
from database.models.stok import StokKarti
from database.models.sube import Sube
from database.session_manager import oturum
from database.turkce_normalize import turkce_normalize

SIFIR = Decimal("0")
IPTAL = frozenset({"İPTAL", "IPTAL"})
BEKLEYEN = frozenset({"TASLAK"})

TUR_ALIS = "Alış"
TUR_SATIS = "Satış"
TUR_ALIS_IADE = "Alış İade"
TUR_SATIS_IADE = "Satış İade"
TUR_ALIS_IRS = "Alış İrsaliye"
TUR_SATIS_IRS = "Satış İrsaliye"

BOS_SONUC = "Bu cariyle ilgili eşleşen ürün hareketi bulunamadı."
CARI_GEREKLI = "Önce cari seçin veya kaydedin."


def _d(deger) -> Decimal:
    if deger is None or deger == "":
        return SIFIR
    return Decimal(str(deger))


def _kelimeler(arama: str | None) -> list[str]:
    return [k for k in turkce_normalize(arama or "").split() if k]


def _eslesir(parcalar: list[str], kelimeler: list[str]) -> bool:
    if not kelimeler:
        return True
    havuz = " ".join(turkce_normalize(p) for p in parcalar if p)
    return all(k in havuz for k in kelimeler)


def _tarih(deger) -> date | None:
    if isinstance(deger, datetime):
        return deger.date()
    if isinstance(deger, date):
        return deger
    return None


def _saat(deger) -> str:
    if deger is None:
        return ""
    if hasattr(deger, "strftime"):
        return deger.strftime("%H:%M")
    return str(deger).strip()


def _hizmet_kart(kart: StokKarti) -> bool:
    return "hizmet" in (kart.kart_turu or "").casefold()


def _aktif_kart(kart: StokKarti | None) -> bool:
    if kart is None:
        return False
    if not bool(kart.aktif) or bool(getattr(kart, "is_deleted", False)):
        return False
    return not _hizmet_kart(kart)


def _satir_hesap(satir, miktar: Decimal, para_birimi: str) -> dict[str, Decimal | str]:
    """KDV hariç, iskonto sonrası tutar. Mevcut iskonto servisini kullanır."""
    pb = (para_birimi or "TRY").upper()
    doviz_fiyat = _d(getattr(satir, "birim_fiyat_doviz", 0))
    if pb != "TRY" and doviz_fiyat > 0:
        fiyat = doviz_fiyat
    else:
        fiyat = _d(getattr(satir, "birim_fiyat", 0))
        pb = "TRY" if pb == "TRY" else pb
    isk1 = getattr(satir, "iskonto_orani", 0) or 0
    isk2 = getattr(satir, "iskonto_orani_2", 0) or 0
    isk3 = getattr(satir, "iskonto_orani_3", 0) or 0
    kdv = _d(getattr(satir, "kdv_orani", 0))
    hesap = satir_iskonto_hesapla(
        miktar=miktar,
        brut_birim_fiyat=fiyat,
        iskonto1=isk1,
        iskonto2=isk2,
        iskonto3=isk3,
        kdv_orani=kdv,
        kdv_dahil=bool(getattr(satir, "fiyat_kdv_dahil", False)),
    )
    tam = _d(getattr(satir, "miktar", 0))
    kayitli = getattr(satir, "tl_tutar", None)
    if pb == "TRY" and kayitli is not None and _d(kayitli) != 0 and tam:
        net = _d(kayitli) if miktar == tam else (_d(kayitli) * miktar / tam).quantize(Decimal("0.01"))
    else:
        net = _d(hesap["iskonto_sonrasi_satir"])
    net_birim = (net / miktar) if miktar else _d(hesap["iskonto_sonrasi_birim_fiyat"])
    kdv_tutar = (net * kdv / Decimal("100")).quantize(Decimal("0.01"))
    return {
        "birim_fiyat": fiyat,
        "net_birim_fiyat": net_birim,
        "iskonto_tutari": _d(hesap["iskonto_tutari"]) if miktar == tam or not tam else (
            _d(hesap["iskonto_tutari"]) * miktar / tam
        ).quantize(Decimal("0.01")),
        "kdv_orani": kdv,
        "kdv_tutari": kdv_tutar,
        "satir_tutari": net,
        "para_birimi": pb if (pb == "TRY" or doviz_fiyat > 0) else "TRY",
        "iskonto_carpani": iskonto_carpani(isk1, isk2, isk3),
    }


class CariUrunHareketService:
    @staticmethod
    def firma_baglami() -> dict[str, Any]:
        return {
            "company_id": getattr(oturum, "company_id", None),
            "firma_kodu": getattr(oturum, "firma_kodu", None) or "",
            "firma_unvan": getattr(oturum, "firma_unvan", None) or "",
        }

    @staticmethod
    def cari_baslik(cari_id: int) -> dict[str, Any]:
        if not cari_id:
            raise ValueError(CARI_GEREKLI)
        with get_session() as s:
            cari = s.get(Cari, int(cari_id))
            if cari is None or getattr(cari, "is_deleted", False):
                raise ValueError("Cari kart bulunamadı.")
            return {
                "cari_id": int(cari.id),
                "cari_kodu": cari.cari_kodu or "",
                "unvan": cari.unvan or "",
                "cari_turu": cari.cari_turu or "",
                **CariUrunHareketService.firma_baglami(),
            }

    @staticmethod
    def urun_adaylari(cari_id: int, arama: str = "") -> list[dict[str, Any]]:
        """Yalnız bu carinin belge satırlarındaki aktif ürünler; aynı ürün bir kez."""
        if not cari_id:
            raise ValueError(CARI_GEREKLI)
        kelimeler = _kelimeler(arama)
        with get_session() as s:
            kod_metin = CariUrunHareketService._cari_urun_metinleri(s, int(cari_id))
            if not kod_metin:
                return []
            kartlar = list(
                s.scalars(
                    select(StokKarti).where(StokKarti.stok_kodu.in_(sorted(kod_metin)))
                ).all()
            )
        sonuc = []
        for kart in kartlar:
            if not _aktif_kart(kart):
                continue
            ek = kod_metin.get(kart.stok_kodu) or []
            if not _eslesir(
                [kart.stok_kodu or "", kart.stok_adi or "", kart.barkod or "", *ek],
                kelimeler,
            ):
                continue
            sonuc.append(
                {
                    "stok_id": int(kart.id),
                    "stok_kodu": kart.stok_kodu or "",
                    "stok_adi": kart.stok_adi or "",
                    "barkod": kart.barkod or "",
                    "birim": kart.birim or "",
                }
            )
        sonuc.sort(key=lambda x: (turkce_normalize(x["stok_adi"]), x["stok_kodu"]))
        return sonuc

    @staticmethod
    def urun_hareketleri(
        cari_id: int,
        stok_id: int,
        *,
        tur: str = "Tümü",
        tarih_bas: date | None = None,
        tarih_bit: date | None = None,
        depo: str | None = None,
        sube_id: int | None = None,
    ) -> dict[str, Any]:
        if not cari_id:
            raise ValueError(CARI_GEREKLI)
        if not stok_id:
            raise ValueError("Ürün seçin.")
        with get_session() as s:
            kart = s.get(StokKarti, int(stok_id))
            if not _aktif_kart(kart):
                return {
                    "satirlar": [],
                    "ozet": CariUrunHareketService.ozet([]),
                    "urun": None,
                    "bos_mesaj": BOS_SONUC,
                }
            kod = (kart.stok_kodu or "").strip()
            satirlar = CariUrunHareketService._hareket_satirlari(s, int(cari_id), kod, kart)
            sube_ad = CariUrunHareketService._sube_adlari(s, satirlar)
        tur = (tur or "Tümü").strip() or "Tümü"
        depo_f = (depo or "").strip()
        suzulmus = []
        for satir in satirlar:
            if tur != "Tümü" and satir["belge_turu"] != tur:
                continue
            gun = satir.get("tarih")
            if tarih_bas and (gun is None or gun < tarih_bas):
                continue
            if tarih_bit and (gun is None or gun > tarih_bit):
                continue
            if depo_f and (satir.get("depo") or "") != depo_f:
                continue
            if sube_id and int(satir.get("sube_id") or 0) != int(sube_id):
                continue
            satir["sube"] = sube_ad.get(satir.get("sube_id") or 0, "")
            suzulmus.append(satir)
        suzulmus.sort(
            key=lambda x: (
                x.get("tarih") or date.min,
                x.get("saat") or "",
                int(x.get("belge_id") or 0),
                int(x.get("satir_id") or 0),
            ),
            reverse=True,
        )
        return {
            "satirlar": suzulmus,
            "ozet": CariUrunHareketService.ozet(suzulmus),
            "urun": {
                "stok_id": int(kart.id),
                "stok_kodu": kart.stok_kodu or "",
                "stok_adi": kart.stok_adi or "",
                "barkod": kart.barkod or "",
            },
            "bos_mesaj": "" if suzulmus else BOS_SONUC,
        }

    @staticmethod
    def filtre_secenekleri(cari_id: int) -> dict[str, list]:
        if not cari_id:
            return {"depolar": [], "subeler": []}
        depolar: set[str] = set()
        sube_idler: set[int] = set()
        with get_session() as s:
            for model in (SatisFaturasi, AlisFaturasi, SatisIadeFaturasi, AlisIadeFaturasi, SatisIrsaliyesi):
                for depo, sube in s.execute(
                    select(model.depo, model.sube_id).where(model.cari_id == int(cari_id))
                ):
                    if depo:
                        depolar.add(str(depo))
                    if sube:
                        sube_idler.add(int(sube))
            for depo, sube in s.execute(
                select(AlisIrsaliyesi.giris_depo, AlisIrsaliyesi.sube_id).where(
                    AlisIrsaliyesi.cari_id == int(cari_id)
                )
            ):
                if depo:
                    depolar.add(str(depo))
                if sube:
                    sube_idler.add(int(sube))
            subeler = []
            if sube_idler:
                for sube in s.scalars(select(Sube).where(Sube.id.in_(sorted(sube_idler)))).all():
                    subeler.append(
                        {"id": int(sube.id), "ad": sube.sube_adi or sube.sube_kodu or str(sube.id)}
                    )
        return {"depolar": sorted(depolar), "subeler": subeler}

    @staticmethod
    def ozet(satirlar: list[dict[str, Any]]) -> dict[str, Any]:
        """Alış, satış ve iadeleri ayrı toplar. İrsaliye ve bekleyen fatura toplamına girmez."""
        kovalar = {
            TUR_ALIS: {"miktar": {}, "tutar": {}, "temel": SIFIR},
            TUR_SATIS: {"miktar": {}, "tutar": {}, "temel": SIFIR},
            TUR_ALIS_IADE: {"miktar": {}, "tutar": {}, "temel": SIFIR},
            TUR_SATIS_IADE: {"miktar": {}, "tutar": {}, "temel": SIFIR},
        }
        irsaliye_miktar: dict[str, Decimal] = {}
        bekleyen = 0
        for satir in satirlar:
            if satir.get("belge_turu") in (TUR_ALIS_IRS, TUR_SATIS_IRS):
                birim = satir.get("birim") or ""
                irsaliye_miktar[birim] = irsaliye_miktar.get(birim, SIFIR) + _d(satir.get("miktar"))
                continue
            if not satir.get("toplama_dahil"):
                bekleyen += 1
                continue
            kova = kovalar.get(satir.get("belge_turu"))
            if kova is None:
                continue
            birim = satir.get("birim") or ""
            pb = (satir.get("para_birimi") or "TRY").upper()
            kova["miktar"][birim] = kova["miktar"].get(birim, SIFIR) + _d(satir.get("miktar"))
            kova["tutar"][pb] = kova["tutar"].get(pb, SIFIR) + _d(satir.get("satir_tutari"))
            if satir.get("temel_miktar") is not None:
                kova["temel"] += _d(satir.get("temel_miktar"))

        def _net_tutar(arti: str, eksi: str) -> dict[str, Decimal]:
            net: dict[str, Decimal] = {}
            for pb, tutar in kovalar[arti]["tutar"].items():
                net[pb] = tutar - kovalar[eksi]["tutar"].get(pb, SIFIR)
            for pb, tutar in kovalar[eksi]["tutar"].items():
                net.setdefault(pb, SIFIR - tutar)
            return net

        def _net_miktar(arti: str, eksi: str) -> dict[str, Decimal]:
            net: dict[str, Decimal] = {}
            for birim, miktar in kovalar[arti]["miktar"].items():
                net[birim] = miktar - kovalar[eksi]["miktar"].get(birim, SIFIR)
            for birim, miktar in kovalar[eksi]["miktar"].items():
                net.setdefault(birim, SIFIR - miktar)
            return net

        return {
            "alis": kovalar[TUR_ALIS],
            "satis": kovalar[TUR_SATIS],
            "alis_iade": kovalar[TUR_ALIS_IADE],
            "satis_iade": kovalar[TUR_SATIS_IADE],
            "net_alis_tutar": _net_tutar(TUR_ALIS, TUR_ALIS_IADE),
            "net_satis_tutar": _net_tutar(TUR_SATIS, TUR_SATIS_IADE),
            "net_alis_miktar": _net_miktar(TUR_ALIS, TUR_ALIS_IADE),
            "net_satis_miktar": _net_miktar(TUR_SATIS, TUR_SATIS_IADE),
            "irsaliye_miktar": irsaliye_miktar,
            "bekleyen_satir": bekleyen,
            "satir_sayisi": len(satirlar),
        }

    @staticmethod
    def disa_aktarim_tablosu(
        baslik: dict[str, Any],
        urun: dict[str, Any] | None,
        satirlar: list[dict[str, Any]],
        ozet: dict[str, Any],
        filtre: dict[str, Any],
    ) -> dict[str, Any]:
        """Ekrandaki sorguyla aynı satır ve toplamlar."""
        kolonlar = [
            "Tarih", "Saat", "Belge türü", "Belge no", "Ürün kodu", "Barkod", "Ürün adı",
            "Miktar", "Birim", "Birim fiyat", "Net birim fiyat", "İskonto", "KDV %", "KDV",
            "Satır tutarı", "PB", "Durum", "Depo", "Şube", "Kaynak belge", "Toplama dahil",
        ]
        govde = []
        for s in satirlar:
            govde.append([
                s.get("tarih").strftime("%d.%m.%Y") if s.get("tarih") else "",
                s.get("saat") or "",
                s.get("belge_turu") or "",
                s.get("belge_no") or "",
                s.get("urun_kodu") or "",
                s.get("barkod") or "",
                s.get("urun_adi") or "",
                s.get("miktar"),
                s.get("birim") or "",
                s.get("birim_fiyat"),
                s.get("net_birim_fiyat"),
                s.get("iskonto_tutari"),
                s.get("kdv_orani"),
                s.get("kdv_tutari"),
                s.get("satir_tutari"),
                s.get("para_birimi") or "TRY",
                s.get("durum") or "",
                s.get("depo") or "",
                s.get("sube") or "",
                s.get("kaynak_belge") or "",
                "Evet" if s.get("toplama_dahil") else "Hayır",
            ])
        return {
            "cari": f"{baslik.get('cari_kodu') or ''} — {baslik.get('unvan') or ''}",
            "urun": f"{(urun or {}).get('stok_kodu') or ''} — {(urun or {}).get('stok_adi') or ''}",
            "filtre": filtre,
            "kolonlar": kolonlar,
            "satirlar": govde,
            "ozet": ozet,
            "tutar_notu": "Birim fiyat ve satır tutarı KDV hariç, iskonto sonrasıdır.",
        }

    @staticmethod
    def _sube_adlari(session, satirlar: list[dict[str, Any]]) -> dict[int, str]:
        idler = {int(s["sube_id"]) for s in satirlar if s.get("sube_id")}
        if not idler:
            return {}
        return {
            int(sube.id): (sube.sube_adi or sube.sube_kodu or "")
            for sube in session.scalars(select(Sube).where(Sube.id.in_(sorted(idler)))).all()
        }

    @staticmethod
    def _cari_urun_metinleri(session, cari_id: int) -> dict[str, list[str]]:
        metin: dict[str, list[str]] = {}

        def _ekle(kod, *parca):
            anahtar = (kod or "").strip()
            if not anahtar:
                return
            kova = metin.setdefault(anahtar, [])
            for p in parca:
                if p:
                    kova.append(str(p))

        for kod, ad, barkod in session.execute(
            select(SatisFaturasiSatiri.urun_kodu, SatisFaturasiSatiri.urun_adi, SatisFaturasiSatiri.barkod)
            .join(SatisFaturasi, SatisFaturasi.id == SatisFaturasiSatiri.fatura_id)
            .where(
                SatisFaturasi.cari_id == cari_id,
                SatisFaturasi.durum.notin_(tuple(IPTAL)),
                or_(SatisFaturasi.is_deleted.is_(False), SatisFaturasi.is_deleted.is_(None)),
                or_(SatisFaturasiSatiri.hizmet_satiri.is_(False), SatisFaturasiSatiri.hizmet_satiri.is_(None)),
            )
        ):
            _ekle(kod, ad, barkod)
        for kod, ad, barkod in session.execute(
            select(AlisFaturasiSatiri.urun_kodu, AlisFaturasiSatiri.urun_adi, AlisFaturasiSatiri.barkod)
            .join(AlisFaturasi, AlisFaturasi.id == AlisFaturasiSatiri.fatura_id)
            .where(
                AlisFaturasi.cari_id == cari_id,
                AlisFaturasi.durum.notin_(tuple(IPTAL)),
                or_(AlisFaturasiSatiri.hizmet_satiri.is_(False), AlisFaturasiSatiri.hizmet_satiri.is_(None)),
            )
        ):
            _ekle(kod, ad, barkod)
        for kod, ad in session.execute(
            select(SatisIadeFaturasiSatiri.urun_kodu, SatisIadeFaturasiSatiri.urun_adi)
            .join(SatisIadeFaturasi, SatisIadeFaturasi.id == SatisIadeFaturasiSatiri.iade_id)
            .where(
                SatisIadeFaturasi.cari_id == cari_id,
                SatisIadeFaturasi.durum.notin_(tuple(IPTAL)),
            )
        ):
            _ekle(kod, ad)
        for kod, ad, barkod in session.execute(
            select(AlisIadeFaturasiSatiri.urun_kodu, AlisIadeFaturasiSatiri.urun_adi, AlisIadeFaturasiSatiri.barkod)
            .join(AlisIadeFaturasi, AlisIadeFaturasi.id == AlisIadeFaturasiSatiri.iade_id)
            .where(
                AlisIadeFaturasi.cari_id == cari_id,
                AlisIadeFaturasi.durum.notin_(tuple(IPTAL)),
            )
        ):
            _ekle(kod, ad, barkod)
        for kod, ad in session.execute(
            select(SatisIrsaliyesiSatiri.urun_kodu, SatisIrsaliyesiSatiri.urun_adi)
            .join(SatisIrsaliyesi, SatisIrsaliyesi.id == SatisIrsaliyesiSatiri.irsaliye_id)
            .where(
                SatisIrsaliyesi.cari_id == cari_id,
                SatisIrsaliyesi.durum.notin_(tuple(IPTAL | BEKLEYEN)),
                SatisIrsaliyesi.stok_cikis_yapildi.is_(True),
            )
        ):
            _ekle(kod, ad)
        for kod, ad in session.execute(
            select(AlisIrsaliyesiSatiri.urun_kodu, AlisIrsaliyesiSatiri.urun_adi)
            .join(AlisIrsaliyesi, AlisIrsaliyesi.id == AlisIrsaliyesiSatiri.irsaliye_id)
            .where(
                AlisIrsaliyesi.cari_id == cari_id,
                AlisIrsaliyesi.durum.notin_(tuple(IPTAL | BEKLEYEN)),
            )
        ):
            _ekle(kod, ad)
        return metin

    @staticmethod
    def _hareket_satirlari(session, cari_id: int, kod: str, kart: StokKarti) -> list[dict[str, Any]]:
        onayli_irs = CariUrunHareketService._onayli_irsaliye_faturalari(session, cari_id, kod)
        satirlar: list[dict[str, Any]] = []
        satirlar.extend(CariUrunHareketService._satis_satirlari(session, cari_id, kod, kart))
        satirlar.extend(CariUrunHareketService._alis_satirlari(session, cari_id, kod, kart))
        satirlar.extend(CariUrunHareketService._satis_iade_satirlari(session, cari_id, kod, kart))
        satirlar.extend(CariUrunHareketService._alis_iade_satirlari(session, cari_id, kod, kart))
        satirlar.extend(
            CariUrunHareketService._satis_irsaliye_satirlari(session, cari_id, kod, kart, onayli_irs)
        )
        satirlar.extend(CariUrunHareketService._alis_irsaliye_satirlari(session, cari_id, kod, kart))
        return satirlar

    @staticmethod
    def _onayli_irsaliye_faturalari(session, cari_id: int, kod: str) -> dict[int, Decimal]:
        """Satış irsaliye satırının onaylı faturaya dönen miktarı. Onaysız fatura düşülmez."""
        toplam: dict[int, Decimal] = {}
        for sid, miktar in session.execute(
            select(SatisFaturasiSatiri.irsaliye_satiri_id, SatisFaturasiSatiri.miktar)
            .join(SatisFaturasi, SatisFaturasi.id == SatisFaturasiSatiri.fatura_id)
            .where(
                SatisFaturasi.cari_id == cari_id,
                SatisFaturasiSatiri.urun_kodu == kod,
                SatisFaturasiSatiri.irsaliye_satiri_id.is_not(None),
                SatisFaturasi.onaylandi.is_(True),
                SatisFaturasi.durum.notin_(tuple(IPTAL)),
                or_(SatisFaturasi.is_deleted.is_(False), SatisFaturasi.is_deleted.is_(None)),
            )
        ):
            if sid:
                toplam[int(sid)] = toplam.get(int(sid), SIFIR) + _d(miktar)
        return toplam

    @staticmethod
    def _temel(miktar: Decimal, satir) -> Decimal | None:
        carpan = getattr(satir, "birim_carpani", None)
        if carpan is None:
            return None
        return miktar * _d(carpan)

    @staticmethod
    def _ortak(
        kart, satir, miktar, *, belge_turu, belge_id, belge_no, tarih, saat, durum,
        depo, sube_id, para, toplama_dahil, kaynak_belge="", kaynak_id=None, kaynak_tur="",
    ) -> dict:
        hesap = _satir_hesap(satir, miktar, para or "TRY")
        return {
            "satir_id": int(satir.id),
            "belge_id": int(belge_id),
            "belge_turu": belge_turu,
            "belge_no": belge_no or "",
            "tarih": _tarih(tarih),
            "saat": _saat(saat),
            "urun_kodu": getattr(satir, "urun_kodu", None) or kart.stok_kodu or "",
            "barkod": getattr(satir, "barkod", None) or kart.barkod or "",
            "urun_adi": getattr(satir, "urun_adi", None) or kart.stok_adi or "",
            "miktar": miktar,
            "birim": getattr(satir, "birim", None) or "",
            "temel_miktar": CariUrunHareketService._temel(miktar, satir),
            "birim_fiyat": hesap["birim_fiyat"],
            "net_birim_fiyat": hesap["net_birim_fiyat"],
            "iskonto_tutari": hesap["iskonto_tutari"],
            "kdv_orani": hesap["kdv_orani"],
            "kdv_tutari": hesap["kdv_tutari"],
            "satir_tutari": hesap["satir_tutari"],
            "para_birimi": hesap["para_birimi"],
            "durum": durum or "",
            "depo": depo or "",
            "sube_id": int(sube_id) if sube_id else None,
            "sube": "",
            "toplama_dahil": bool(toplama_dahil),
            "kaynak_belge": kaynak_belge or "",
            "kaynak_id": int(kaynak_id) if kaynak_id else None,
            "kaynak_tur": kaynak_tur or "",
            "tutar_kapsami": "KDV hariç, iskonto sonrası satır tutarı",
        }

    @staticmethod
    def _irsaliye_no(session, model, satir_id) -> tuple[str, int | None]:
        if not satir_id:
            return "", None
        satir_model = SatisIrsaliyesiSatiri if model is SatisIrsaliyesi else AlisIrsaliyesiSatiri
        satir = session.get(satir_model, int(satir_id))
        if satir is None:
            return "", None
        belge = session.get(model, int(satir.irsaliye_id))
        if belge is None:
            return "", None
        return belge.irsaliye_no or "", int(belge.id)

    @staticmethod
    def _satis_satirlari(session, cari_id, kod, kart) -> list[dict]:
        rows = session.execute(
            select(SatisFaturasi, SatisFaturasiSatiri)
            .join(SatisFaturasiSatiri, SatisFaturasiSatiri.fatura_id == SatisFaturasi.id)
            .where(
                SatisFaturasi.cari_id == cari_id,
                SatisFaturasiSatiri.urun_kodu == kod,
                SatisFaturasi.durum.notin_(tuple(IPTAL)),
                or_(SatisFaturasi.is_deleted.is_(False), SatisFaturasi.is_deleted.is_(None)),
                or_(SatisFaturasiSatiri.hizmet_satiri.is_(False), SatisFaturasiSatiri.hizmet_satiri.is_(None)),
            )
        ).all()
        sonuc = []
        for fat, satir in rows:
            kaynak_no, kaynak_id = CariUrunHareketService._irsaliye_no(
                session, SatisIrsaliyesi, satir.irsaliye_satiri_id
            )
            onayli = bool(fat.onaylandi)
            durum = "Onaylı" if onayli else "Bekleyen / Onaysız — toplama dahil değil"
            sonuc.append(
                CariUrunHareketService._ortak(
                    kart, satir, _d(satir.miktar),
                    belge_turu=TUR_SATIS, belge_id=fat.id, belge_no=fat.fatura_no,
                    tarih=fat.fatura_tarihi, saat=fat.islem_saati, durum=durum,
                    depo=fat.depo, sube_id=fat.sube_id, para=fat.para_birimi,
                    toplama_dahil=onayli, kaynak_belge=kaynak_no, kaynak_id=kaynak_id,
                    kaynak_tur="satis_irsaliye" if kaynak_id else "",
                )
            )
        return sonuc

    @staticmethod
    def _alis_satirlari(session, cari_id, kod, kart) -> list[dict]:
        rows = session.execute(
            select(AlisFaturasi, AlisFaturasiSatiri)
            .join(AlisFaturasiSatiri, AlisFaturasiSatiri.fatura_id == AlisFaturasi.id)
            .where(
                AlisFaturasi.cari_id == cari_id,
                AlisFaturasiSatiri.urun_kodu == kod,
                AlisFaturasi.durum.notin_(tuple(IPTAL)),
                or_(AlisFaturasiSatiri.hizmet_satiri.is_(False), AlisFaturasiSatiri.hizmet_satiri.is_(None)),
            )
        ).all()
        sonuc = []
        for fat, satir in rows:
            kaynak_no, kaynak_id = CariUrunHareketService._irsaliye_no(
                session, AlisIrsaliyesi, satir.irsaliye_satiri_id
            )
            # Alış kaydı stok ve cariyi kayıtta yazar; onay belgeyi kilitler.
            durum = "Onaylı" if fat.onaylandi else "Kayıtlı / Onaysız"
            sonuc.append(
                CariUrunHareketService._ortak(
                    kart, satir, _d(satir.miktar),
                    belge_turu=TUR_ALIS, belge_id=fat.id, belge_no=fat.fatura_no,
                    tarih=fat.fatura_tarihi, saat=fat.islem_saati, durum=durum,
                    depo=fat.depo, sube_id=fat.sube_id, para=fat.para_birimi,
                    toplama_dahil=True, kaynak_belge=kaynak_no, kaynak_id=kaynak_id,
                    kaynak_tur="alis_irsaliye" if kaynak_id else "",
                )
            )
        return sonuc

    @staticmethod
    def _satis_iade_satirlari(session, cari_id, kod, kart) -> list[dict]:
        rows = session.execute(
            select(SatisIadeFaturasi, SatisIadeFaturasiSatiri)
            .join(SatisIadeFaturasiSatiri, SatisIadeFaturasiSatiri.iade_id == SatisIadeFaturasi.id)
            .where(
                SatisIadeFaturasi.cari_id == cari_id,
                SatisIadeFaturasiSatiri.urun_kodu == kod,
                SatisIadeFaturasi.durum.notin_(tuple(IPTAL)),
            )
        ).all()
        sonuc = []
        for iade, satir in rows:
            bekleyen = (iade.durum or "").strip().upper() in BEKLEYEN
            sonuc.append(
                CariUrunHareketService._ortak(
                    kart, satir, _d(satir.miktar),
                    belge_turu=TUR_SATIS_IADE, belge_id=iade.id, belge_no=iade.iade_no,
                    tarih=iade.iade_tarihi, saat=iade.islem_saati,
                    durum=("Bekleyen / Taslak — toplama dahil değil" if bekleyen else (iade.durum or "AÇIK")),
                    depo=iade.depo, sube_id=iade.sube_id, para=iade.para_birimi,
                    toplama_dahil=not bekleyen,
                )
            )
        return sonuc

    @staticmethod
    def _alis_iade_satirlari(session, cari_id, kod, kart) -> list[dict]:
        rows = session.execute(
            select(AlisIadeFaturasi, AlisIadeFaturasiSatiri)
            .join(AlisIadeFaturasiSatiri, AlisIadeFaturasiSatiri.iade_id == AlisIadeFaturasi.id)
            .where(
                AlisIadeFaturasi.cari_id == cari_id,
                AlisIadeFaturasiSatiri.urun_kodu == kod,
                AlisIadeFaturasi.durum.notin_(tuple(IPTAL)),
            )
        ).all()
        sonuc = []
        for iade, satir in rows:
            bekleyen = (iade.durum or "").strip().upper() in BEKLEYEN
            sonuc.append(
                CariUrunHareketService._ortak(
                    kart, satir, _d(satir.miktar),
                    belge_turu=TUR_ALIS_IADE, belge_id=iade.id, belge_no=iade.iade_no,
                    tarih=iade.iade_tarihi, saat="",
                    durum=("Bekleyen / Taslak — toplama dahil değil" if bekleyen else (iade.durum or "")),
                    depo=iade.depo, sube_id=iade.sube_id, para=iade.para_birimi,
                    toplama_dahil=not bekleyen,
                )
            )
        return sonuc

    @staticmethod
    def _satis_irsaliye_satirlari(session, cari_id, kod, kart, onayli_faturalanan) -> list[dict]:
        rows = session.execute(
            select(SatisIrsaliyesi, SatisIrsaliyesiSatiri)
            .join(SatisIrsaliyesiSatiri, SatisIrsaliyesiSatiri.irsaliye_id == SatisIrsaliyesi.id)
            .where(
                SatisIrsaliyesi.cari_id == cari_id,
                SatisIrsaliyesiSatiri.urun_kodu == kod,
                SatisIrsaliyesi.durum.notin_(tuple(IPTAL | BEKLEYEN)),
                SatisIrsaliyesi.stok_cikis_yapildi.is_(True),
            )
        ).all()
        sonuc = []
        for irs, satir in rows:
            faturalanan = onayli_faturalanan.get(int(satir.id), SIFIR)
            kalan = _d(satir.miktar) - faturalanan
            if kalan <= 0:
                continue
            durum = "Faturalanmadı" if faturalanan <= 0 else "Kısmen faturalandı"
            kayit = CariUrunHareketService._ortak(
                kart, satir, kalan,
                belge_turu=TUR_SATIS_IRS, belge_id=irs.id, belge_no=irs.irsaliye_no,
                tarih=irs.fiili_sevk_tarihi or irs.irsaliye_tarihi,
                saat=irs.fiili_sevk_saati, durum=f"{irs.durum} · {durum} — fatura toplamına dahil değil",
                depo=satir.depo or irs.depo, sube_id=irs.sube_id, para=irs.para_birimi or "TRY",
                toplama_dahil=False,
            )
            kayit["tutar_kapsami"] = "Faturalanmamış irsaliye satırı; fatura toplamına dahil değil"
            sonuc.append(kayit)
        return sonuc

    @staticmethod
    def _alis_irsaliye_satirlari(session, cari_id, kod, kart) -> list[dict]:
        rows = session.execute(
            select(AlisIrsaliyesi, AlisIrsaliyesiSatiri)
            .join(AlisIrsaliyesiSatiri, AlisIrsaliyesiSatiri.irsaliye_id == AlisIrsaliyesi.id)
            .where(
                AlisIrsaliyesi.cari_id == cari_id,
                AlisIrsaliyesiSatiri.urun_kodu == kod,
                AlisIrsaliyesi.durum.notin_(tuple(IPTAL | BEKLEYEN)),
            )
        ).all()
        sonuc = []
        for irs, satir in rows:
            kalan = _d(satir.miktar) - _d(satir.faturalanan_miktar)
            if kalan <= 0:
                continue
            durum = "Faturalanmadı" if _d(satir.faturalanan_miktar) <= 0 else "Kısmen faturalandı"
            kayit = CariUrunHareketService._ortak(
                kart, satir, kalan,
                belge_turu=TUR_ALIS_IRS, belge_id=irs.id, belge_no=irs.irsaliye_no,
                tarih=irs.irsaliye_tarihi, saat="",
                durum=f"{irs.durum} · {durum} — fatura toplamına dahil değil",
                depo=irs.giris_depo or "", sube_id=irs.sube_id, para="TRY",
                toplama_dahil=False,
            )
            kayit["tutar_kapsami"] = "Faturalanmamış irsaliye satırı; fatura toplamına dahil değil"
            sonuc.append(kayit)
        return sonuc
