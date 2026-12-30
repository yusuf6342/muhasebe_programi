"""Fatura / evrak ödeme ve kapatma izleme — mevcut açık kalem altyapısının salt okunur görünümü.

Tek kaynak: ``cari_satis_hareketleri`` (açık kalem) + ``cari_kapatmalar`` (tahsis kayıtları).
Eski (kayıtsız) akışlardan kalan paylar tahmin edilmez: faturaya bağlı makbuz bağı ve fatura içi
tahsilat gibi kayıtlı ilişkiler gösterilir, açıklanamayan kısım "Tarihsel eşleştirme bilinmiyor"
olarak ayrı satırda kalır. Tutarsızlık sessizce düzeltilmez; uyarı ve tanı raporuna yazılır.
"""

from __future__ import annotations

import logging
import threading
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from database.acik_kalem_service import (
    GECIS_DEVIR_ONEKI,
    TOLERANS,
    AcikKalemService,
    _d,
    _kurus,
    odeme_durumu,
    para_anahtari,
)
from database.database import get_session
from database.models.cari import CariIslem, CariKapatma, SatisHareketi

log = logging.getLogger("muhasebe.kapatma_tani")

BILINMIYOR = "Tarihsel eşleştirme bilinmiyor"
MESAJ_TASLAK = "Henüz cari borç oluşmadı"
MESAJ_KAYIT_YOK = "Bu evraka bağlı kapatma kaydı yok"
MESAJ_AVANS = "Açık kaleme bağlanmadı / Avans"

KAYNAK_TUR_ADLARI = {
    "TAHSILAT": "Tahsilat",
    "ODEME": "Ödeme",
    "IADE": "İade",
    "VIRMAN": "Virman",
    "AVANS": "Avans kullanımı",
    "DEVIR": "Devir",
    "KK_CEKIMI": "KK çekimi (mahsup)",
    "GELIR_KAPAMA": "Dekont (mahsup)",
    "GIDER": "Dekont (mahsup)",
    "FATURA_MAHSUP": "Fatura ile kapat (mahsup)",
}


def _tur_adi(kayit: CariKapatma) -> str:
    if (kayit.kaynak_belge_no or "").strip().upper().startswith("IAD-") and (
        (kayit.kaynak_tur or "").upper() in ("AVANS", "IADE", "FATURA_MAHSUP")
    ):
        # Satış iadesinden doğan alacağın uygulanması (kaynak belge türünden türer).
        return "İade mahsubu / Ürün değişimi"
    if kayit.kaynak_hareket_id:
        return "Avans kullanımı"
    return KAYNAK_TUR_ADLARI.get((kayit.kaynak_tur or "").upper(), kayit.kaynak_tur or "")


def _yontem_adi(kayit: CariKapatma, kismi: bool) -> str:
    y = (kayit.yontem or "").upper()
    ad = {
        "MANUEL": "Manuel",
        "FIFO": "FIFO",
        "BAGLI": "Evraka bağlı",
        "SIPARIS": "Sipariş avansı",
    }.get(y, y.title())
    return f"{ad} (kısmi)" if kismi else ad


def _erken_gec_alani(odeme_tarih: date | None, esas_vade: date | None) -> dict[str, Any]:
    """Ödeme tarihi − esas vade: negatif = erken, pozitif = geç (talimat 08.11.2026)."""
    if not isinstance(odeme_tarih, date) or not isinstance(esas_vade, date):
        return {"erken_gec_gun": None, "erken_gec_etiket": ""}
    gun = (odeme_tarih - esas_vade).days
    if gun < 0:
        return {"erken_gec_gun": gun, "erken_gec_etiket": f"{-gun} gün erken"}
    if gun > 0:
        return {"erken_gec_gun": gun, "erken_gec_etiket": f"{gun} gün geç"}
    return {"erken_gec_gun": 0, "erken_gec_etiket": "vadede"}


def _bag_tablosu_var(session) -> bool:
    from database.finans_service import FinansService

    try:
        return FinansService._bag_tablosu_var(session)
    except Exception:
        return False


_ON_YUKLEME = "_kapatma_evrak_on_yukleme"


def _evraklari_on_yukle(session, cari_id: int, belge_nolar) -> None:
    """Çok sayıda kapatma kaynağını tablo başına tek sorguyla okur (yalnız bu çağrı süresince)."""
    from sqlalchemy.orm import selectinload

    from database.models.alis_iade_faturasi import AlisIadeFaturasi
    from database.models.finans import CariVirmanMakbuzu, KasaMakbuzu
    from database.models.satis_iade_faturasi import SatisIadeFaturasi

    nolar = list({n for n in belge_nolar if n})
    if len(nolar) < 2 or len(nolar) > 900:
        return
    on = {"cari_id": int(cari_id), "nolar": set(nolar), "makbuz": {}, "virman": {}, "iade": {},
          "aiade": {}, "islem": {}, "sonuc": {}}
    for m in session.scalars(
        select(KasaMakbuzu).where(KasaMakbuzu.belge_no.in_(nolar)).options(selectinload(KasaMakbuzu.finans_hesap))
    ):
        on["makbuz"].setdefault(m.belge_no, m)
    kalan = [n for n in nolar if n not in on["makbuz"]]
    if kalan:
        for v in session.scalars(select(CariVirmanMakbuzu).where(
            CariVirmanMakbuzu.tahsilat_belge_no.in_(kalan) | CariVirmanMakbuzu.odeme_belge_no.in_(kalan)
        )):
            on["virman"].setdefault(v.tahsilat_belge_no, v)
            on["virman"].setdefault(v.odeme_belge_no, v)
        kalan = [n for n in kalan if n not in on["virman"]]
    if kalan:
        for i in session.scalars(select(SatisIadeFaturasi).where(SatisIadeFaturasi.iade_no.in_(kalan))):
            on["iade"].setdefault(i.iade_no, i)
        kalan = [n for n in kalan if n not in on["iade"]]
    if kalan:
        for i in session.scalars(select(AlisIadeFaturasi).where(AlisIadeFaturasi.iade_no.in_(kalan))):
            on["aiade"].setdefault(i.iade_no, i)
    for i in session.scalars(
        select(CariIslem).where(CariIslem.belge_no.in_(nolar), CariIslem.cari_id == int(cari_id))
    ):
        on["islem"].setdefault(i.belge_no, []).append(i)
    session.info[_ON_YUKLEME] = on


def _evrak_bilgisi(session, cari_id: int | None, belge_no: str) -> dict[str, Any]:
    """Kaynak evrakın türü, toplamı, hesabı ve açma bilgisi (bulunamazsa boş alanlar)."""
    on = getattr(session, "info", {}).get(_ON_YUKLEME)
    if on is None or cari_id is None or int(cari_id) != on["cari_id"] or belge_no not in on["nolar"]:
        return _evrak_bilgisi_oku(session, cari_id, belge_no, None)
    if belge_no not in on["sonuc"]:
        on["sonuc"][belge_no] = _evrak_bilgisi_oku(session, cari_id, belge_no, on)
    return dict(on["sonuc"][belge_no])


def _evrak_bilgisi_oku(session, cari_id, belge_no, on) -> dict[str, Any]:
    from database.models.finans import CariVirmanMakbuzu, KasaMakbuzu

    bilgi: dict[str, Any] = {
        "evrak_turu": "",
        "toplam": None,
        "hesap": "",
        "para_birimi": "TRY",
        "tarih": None,
        "ac_tur": "",
        "makbuz_id": None,
        "cari_islem_id": None,
        "odeme_sekli": "",
        "aciklama": "",
        "durum": "",
    }
    if not belge_no:
        return bilgi
    makbuz = on["makbuz"].get(belge_no) if on else session.scalar(
        select(KasaMakbuzu).where(KasaMakbuzu.belge_no == belge_no))
    if makbuz is not None:
        bilgi.update(
            evrak_turu="Tahsilat Makbuzu" if makbuz.makbuz_turu == "TAHSILAT" else "Ödeme Makbuzu",
            toplam=_kurus(makbuz.tutar),
            tarih=makbuz.tarih,
            makbuz_id=int(makbuz.id),
            ac_tur="Tahsilat Makbuzu" if makbuz.makbuz_turu == "TAHSILAT" else "Ödeme Makbuzu",
            durum=makbuz.durum or "",
            evrak_no_goster=(makbuz.makbuz_no or "").strip() or belge_no,
        )
        try:
            bilgi["hesap"] = makbuz.finans_hesap.hesap_adi if makbuz.finans_hesap else ""
        except Exception:
            bilgi["hesap"] = ""
    else:
        virman = on["virman"].get(belge_no) if on else session.scalar(
            select(CariVirmanMakbuzu).where(
                (CariVirmanMakbuzu.tahsilat_belge_no == belge_no)
                | (CariVirmanMakbuzu.odeme_belge_no == belge_no)
            )
        )
        if virman is not None:
            bilgi.update(
                evrak_turu="Cari Virman Makbuzu",
                toplam=_kurus(virman.tutar),
                tarih=virman.tarih,
                ac_tur="Cari Virman",
                evrak_no_goster=(virman.makbuz_no or "").strip() or belge_no,
            )
    if not bilgi["evrak_turu"]:
        from database.models.alis_iade_faturasi import AlisIadeFaturasi
        from database.models.satis_iade_faturasi import SatisIadeFaturasi

        iade = on["iade"].get(belge_no) if on else session.scalar(
            select(SatisIadeFaturasi).where(SatisIadeFaturasi.iade_no == belge_no))
        if iade is not None:
            bilgi.update(evrak_turu="Satış İade Faturası", tarih=iade.iade_tarihi, ac_tur="Satış İadesi",
                         durum=iade.durum or "")
        else:
            aiade = on["aiade"].get(belge_no) if on else session.scalar(
                select(AlisIadeFaturasi).where(AlisIadeFaturasi.iade_no == belge_no))
            if aiade is not None:
                bilgi.update(evrak_turu="Alış İade Faturası", tarih=aiade.iade_tarihi, ac_tur="Alış İadesi",
                             durum=aiade.durum or "")
    sorgu = select(CariIslem).where(CariIslem.belge_no == belge_no)
    if cari_id is not None:
        sorgu = sorgu.where(CariIslem.cari_id == int(cari_id))
    islemler = list(on["islem"].get(belge_no, ())) if on else list(session.scalars(sorgu).all())
    if islemler:
        if bilgi["toplam"] is None:
            bilgi["toplam"] = _kurus(
                sum((_d(i.alacak) + _d(i.borc) for i in islemler), Decimal("0"))
            )
        if not bilgi["hesap"]:
            bilgi["hesap"] = next((i.hesap_adi for i in islemler if i.hesap_adi), "") or ""
        if bilgi["tarih"] is None:
            bilgi["tarih"] = islemler[0].tarih
        bilgi["para_birimi"] = (islemler[0].para_birimi or "TRY").upper()
        bilgi["cari_islem_id"] = int(islemler[0].id)
        bilgi["aciklama"] = (islemler[0].aciklama or "")[:200]
        bilgi["odeme_sekli"] = islemler[0].islem_turu or ""
        if not bilgi["evrak_turu"]:
            tur = islemler[0].islem_turu or ""
            bilgi["evrak_turu"] = "Devir" if tur == "Açılış" else tur
            bilgi["ac_tur"] = tur
        elif not bilgi.get("ac_tur"):
            bilgi["ac_tur"] = islemler[0].islem_turu or ""
        if not bilgi.get("durum"):
            bilgi["durum"] = "Geçerli"
    if not bilgi["evrak_turu"] and belge_no.startswith(GECIS_DEVIR_ONEKI):
        bilgi["evrak_turu"] = "Geçiş Devir Farkı"
        bilgi["hesap"] = "Gerçek fatura/tahsilat değildir"
    bilgi.setdefault("evrak_no_goster", belge_no)
    bilgi.setdefault("cari_islem_id", None)
    bilgi.setdefault("odeme_sekli", "")
    bilgi.setdefault("aciklama", "")
    return bilgi


def gecis_devir_aciklamasi(session, belge_no: str) -> str:
    """DVF- kalemi için geçişte yazılan açıklama (kayıt yoksa genel açıklama)."""
    genel = "Geçiş Devir Farkı: veri geçişinde eşleştirilemeyen net fark. Gerçek fatura veya tahsilat değildir."
    try:
        from sqlalchemy import inspect as sa_inspect

        from database.models.acik_kalem_gecis import AcikKalemGecisKaydi

        if not sa_inspect(session.connection()).has_table(AcikKalemGecisKaydi.__tablename__):
            return genel
        kayit = session.scalar(select(AcikKalemGecisKaydi).where(AcikKalemGecisKaydi.belge_no == belge_no))
    except Exception:
        return genel
    if kayit is None:
        return genel
    return f"Geçiş Devir Farkı ({kayit.tarih:%d.%m.%Y}): {kayit.aciklama}"


def _hedef_esas(session, hareket: SatisHareketi, aktif_toplam: Decimal) -> Decimal:
    """Satış (+)/alış-hizmet gider (−) belge tutarı; avans kalemi (tutar=0) için pay+kalan."""
    esas = _kurus(hareket.satis_tutari)
    if esas > 0:
        return esas
    if esas < 0:
        return abs(esas)
    # Tutar 0 (avans/mahsup kaynağı): kalan + aktif pay
    kalan = _d(hareket.kalan_acik_tutar)
    return _kurus(abs(kalan) + aktif_toplam)


def _hedef_kalan(hareket: SatisHareketi) -> Decimal:
    """Açık kalan — tedarikçi/alış (kalan<0) mutlak değerle gösterilir."""
    kalan = _kurus(hareket.kalan_acik_tutar)
    if _d(hareket.satis_tutari) < 0 or kalan < 0:
        return abs(kalan) if kalan < 0 else Decimal("0")
    return max(kalan, Decimal("0"))


def _aktif_kayitlar(session, hedef_id: int) -> list[CariKapatma]:
    if not AcikKalemService._tablo_var(session):
        return []
    return list(
        session.scalars(
            select(CariKapatma)
            .where(CariKapatma.hedef_hareket_id == int(hedef_id), CariKapatma.iptal.is_(False))
            .order_by(CariKapatma.tarih, CariKapatma.id)
        ).all()
    )


def _iptal_satiri(kayit: CariKapatma, *, evrak_no: str, evrak_turu: str) -> dict[str, Any]:
    return {
        "kayit_id": int(kayit.id),
        "islem_tarihi": kayit.tarih,
        "iptal_zamani": kayit.iptal_zamani,
        "kullanici": kayit.iptal_kullanici or "",
        "neden": kayit.iptal_nedeni or "",
        "evrak_no": evrak_no,
        "evrak_turu": evrak_turu,
        "tutar": _kurus(kayit.tutar),
        "para_birimi": kayit.para_birimi or "TRY",
        "tur": _tur_adi(kayit),
    }


def _fatura_bul(session, cari_id: int | None, belge_no: str):
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.satis_faturasi import SatisFaturasi

    sorgu = select(SatisFaturasi).where(SatisFaturasi.fatura_no == belge_no)
    if cari_id is not None:
        sorgu = sorgu.where(SatisFaturasi.cari_id == int(cari_id))
    satis = session.scalar(sorgu)
    if satis is not None:
        return "SATIS", satis
    sorgu = select(AlisFaturasi).where(AlisFaturasi.fatura_no == belge_no)
    if cari_id is not None:
        sorgu = sorgu.where(AlisFaturasi.cari_id == int(cari_id))
    alislar = list(session.scalars(sorgu).all())
    if len(alislar) == 1:
        return "ALIS", alislar[0]
    if len(alislar) > 1:
        _tani_yaz(
            belge_no,
            "birden fazla alış faturası, ilk kayıt seçilmedi: "
            + ", ".join(str(a.id) for a in alislar),
        )
    sorgu = select(HizmetFaturasi).where(HizmetFaturasi.fatura_no == belge_no)
    if cari_id is not None:
        sorgu = sorgu.where(HizmetFaturasi.cari_id == int(cari_id))
    hizmet = session.scalar(sorgu)
    if hizmet is not None:
        tur = (hizmet.fatura_turu or "GIDER").upper()
        return f"HIZMET_{tur}", hizmet
    return None, None


def _tani_yaz(belge_no: str, mesaj: str) -> None:
    log.warning("Kapatma tutarsızlığı %s: %s", belge_no, mesaj)


def evrak_kapatma_detayi_oturum(session, belge_no: str, cari_id: int | None = None) -> dict[str, Any]:
    """Borç (veya alacak) doğuran evrakın ödeme / kapatma ayrıntısı ve kaynak olarak kapattıkları."""
    try:
        return _evrak_kapatma_detayi(session, belge_no, cari_id, ozet=False)
    finally:
        getattr(session, "info", {}).pop(_ON_YUKLEME, None)


def _evrak_kapatma_detayi(session, belge_no: str, cari_id: int | None, *, ozet: bool) -> dict[str, Any]:
    belge_no = (belge_no or "").strip()
    sonuc: dict[str, Any] = {
        "belge_no": belge_no,
        "cari_id": cari_id,
        "evrak_turu": "",
        "mesaj": None,
        "taslak": False,
        "iptal": False,
        "esas_tutar": Decimal("0"),
        "kapanan": Decimal("0"),
        "kalan": Decimal("0"),
        "para_birimi": "TRY",
        "odeme_durumu": "",
        "kapatanlar": [],
        "iptaller": [],
        "tutarli": True,
        "uyari": None,
        "kaynak": None,
    }
    if not belge_no:
        sonuc["mesaj"] = MESAJ_KAYIT_YOK
        return sonuc

    tur, fatura = _fatura_bul(session, cari_id, belge_no)
    if fatura is not None:
        cari_id = int(fatura.cari_id)
        sonuc["cari_id"] = cari_id
        if tur == "SATIS":
            sonuc["evrak_turu"] = "Satış Faturası"
        elif tur == "ALIS":
            sonuc["evrak_turu"] = "Alış Faturası"
        elif tur and tur.startswith("HIZMET_"):
            ht = tur.replace("HIZMET_", "")
            sonuc["evrak_turu"] = {
                "GIDER": "Hizmet Alış (Gider) Faturası",
                "GELIR": "Hizmet Satış (Gelir) Faturası",
                "GIDER_IADE": "Hizmet Alış İade Faturası",
                "GELIR_IADE": "Hizmet Satış İade Faturası",
            }.get(ht, "Hizmet Faturası")
        else:
            sonuc["evrak_turu"] = "Fatura"
        if (fatura.durum or "") in ("İPTAL", "IPTAL"):
            sonuc["iptal"] = True
        elif tur == "SATIS" and not getattr(fatura, "onaylandi", False):
            sonuc["taslak"] = True
            sonuc["mesaj"] = MESAJ_TASLAK

    # Satış (+), alış/hizmet gider (−) belge kalemleri; tutar=0 avans hariç tutulur
    from sqlalchemy import or_

    sorgu = select(SatisHareketi).where(
        SatisHareketi.belge_no == belge_no,
        or_(SatisHareketi.satis_tutari > 0, SatisHareketi.satis_tutari < 0),
    )
    if cari_id is not None:
        sorgu = sorgu.where(SatisHareketi.cari_id == int(cari_id))
    hareket = session.scalar(sorgu.order_by(SatisHareketi.id))
    if hareket is None and belge_no.startswith(GECIS_DEVIR_ONEKI):
        sorgu = select(SatisHareketi).where(SatisHareketi.belge_no == belge_no)
        if cari_id is not None:
            sorgu = sorgu.where(SatisHareketi.cari_id == int(cari_id))
        hareket = session.scalar(
            sorgu.where(
                or_(
                    SatisHareketi.kalan_acik_tutar > 0,
                    SatisHareketi.kalan_acik_tutar < 0,
                )
            )
        )

    if hareket is not None and not sonuc["taslak"]:
        cari_id = int(hareket.cari_id)
        sonuc["cari_id"] = cari_id
        if not sonuc["evrak_turu"]:
            sonuc["evrak_turu"] = AcikKalemService._evrak_turu(session, hareket)
        aktif = _aktif_kayitlar(session, int(hareket.id))
        aktif_toplam = sum((_d(k.tutar) for k in aktif), Decimal("0"))
        esas = _hedef_esas(session, hareket, aktif_toplam)
        kalan = _hedef_kalan(hareket)
        kapanan = _kurus(esas - kalan)
        sonuc.update(
            esas_tutar=esas,
            kalan=kalan,
            kapanan=kapanan,
            para_birimi=para_anahtari(hareket),
            odeme_durumu=odeme_durumu(esas, kapanan),
        )
        kapatanlar = []
        belge_payi: dict[str, Decimal] = {}
        iptal_kayitlar = []
        if not ozet and AcikKalemService._tablo_var(session):
            iptal_kayitlar = list(session.scalars(
                select(CariKapatma)
                .where(CariKapatma.hedef_hareket_id == int(hareket.id), CariKapatma.iptal.is_(True))
                .order_by(CariKapatma.iptal_zamani, CariKapatma.id)
            ).all())
        _evraklari_on_yukle(
            session, cari_id, [k.kaynak_belge_no for k in (*aktif, *iptal_kayitlar)] + ([] if ozet else [belge_no])
        )
        for k in aktif:
            bilgi = _evrak_bilgisi(session, cari_id, k.kaynak_belge_no)
            belge_payi[k.kaynak_belge_no] = belge_payi.get(k.kaynak_belge_no, Decimal("0")) + _d(k.tutar)
            kapatanlar.append(
                {
                    "kaynak": "KAYIT",
                    "kayit_id": int(k.id),
                    "islem_kimligi": k.islem_kimligi or "",
                    "tarih": k.tarih,
                    "evrak_turu": bilgi["evrak_turu"] or _tur_adi(k),
                    "evrak_no": bilgi.get("evrak_no_goster") or k.kaynak_belge_no,
                    "belge_no": k.kaynak_belge_no,
                    "pay": _kurus(k.tutar),
                    "evrak_toplami": bilgi["toplam"],
                    "para_birimi": k.para_birimi or "TRY",
                    "hesap": bilgi["hesap"],
                    "odeme_sekli": bilgi.get("odeme_sekli") or "",
                    "aciklama": bilgi.get("aciklama") or "",
                    "tur": _tur_adi(k),
                    "kaynak_tur": (k.kaynak_tur or "").upper(),
                    "kaynak_hareket_id": int(k.kaynak_hareket_id)
                    if k.kaynak_hareket_id
                    else None,
                    "yontem": _yontem_adi(
                        k,
                        bilgi["toplam"] is not None
                        and _d(k.tutar) < _d(bilgi["toplam"]) - TOLERANS,
                    ),
                    "kullanici": k.kullanici_adi or "",
                    "ac_tur": bilgi["ac_tur"] or (k.kaynak_tur or ""),
                    "makbuz_id": bilgi["makbuz_id"],
                    "cari_islem_id": bilgi.get("cari_islem_id"),
                    "durum": bilgi.get("durum") or "Geçerli",
                }
            )
        if tur == "SATIS" and fatura is not None:
            kapatanlar.extend(_fatura_eski_paylari(session, fatura, belge_payi))
        # Hizmet fatura: fatura kaydıyla birlikte yazılan FATURA ÖDEMESİ / TAHSİLATI hareketleri.
        # FZO CariKapatma zaten açıkladıysa aynı tutarı ikinci kez ekleme.
        if tur and str(tur).startswith("HIZMET_") and fatura is not None:
            aciklanan_once = sum((r["pay"] for r in kapatanlar), Decimal("0"))
            kalan_acikla = _kurus(kapanan - aciklanan_once)
            if kalan_acikla > TOLERANS:
                for sat in _hizmet_fatura_ici_odemeleri(session, fatura):
                    if kalan_acikla <= TOLERANS:
                        break
                    pay = _kurus(sat.get("pay") or 0)
                    if pay <= TOLERANS:
                        continue
                    kullan = min(pay, kalan_acikla)
                    if kullan + TOLERANS < pay:
                        sat = dict(sat)
                        sat["pay"] = kullan
                    kapatanlar.append(sat)
                    kalan_acikla = _kurus(kalan_acikla - kullan)
        aciklanan = sum((r["pay"] for r in kapatanlar), Decimal("0"))
        bilinmeyen = _kurus(kapanan - aciklanan)
        if bilinmeyen > TOLERANS:
            kapatanlar.append(
                {
                    "kaynak": "BILINMIYOR",
                    "kayit_id": None,
                    "tarih": None,
                    "evrak_turu": BILINMIYOR,
                    "evrak_no": "",
                    "belge_no": "",
                    "pay": bilinmeyen,
                    "evrak_toplami": None,
                    "para_birimi": sonuc["para_birimi"],
                    "hesap": "",
                    "odeme_sekli": "",
                    "aciklama": "Kaynak ödeme belgesi doğrulanamadı",
                    "tur": BILINMIYOR,
                    "yontem": "",
                    "kullanici": "",
                    "ac_tur": "",
                    "makbuz_id": None,
                    "durum": "Kaynak ödeme belgesi doğrulanamadı",
                }
            )
        elif bilinmeyen < -TOLERANS:
            sonuc["tutarli"] = False
            sonuc["uyari"] = (
                f"Kapatma payları toplamı ({_kurus(aciklanan)}) + kalan ({kalan}) evrak tutarını "
                f"({esas}) aşıyor. Kayıtlar otomatik düzeltilmedi; tanı raporuna yazıldı."
            )
            _tani_yaz(belge_no, sonuc["uyari"])
        sonuc["kapatanlar"] = kapatanlar
        if belge_no.startswith(GECIS_DEVIR_ONEKI):
            sonuc["mesaj"] = gecis_devir_aciklamasi(session, belge_no)
        if not kapatanlar and not sonuc["mesaj"]:
            sonuc["mesaj"] = MESAJ_KAYIT_YOK
        if iptal_kayitlar:
            for k in iptal_kayitlar:
                bilgi = _evrak_bilgisi(session, cari_id, k.kaynak_belge_no)
                sonuc["iptaller"].append(
                    _iptal_satiri(
                        k,
                        evrak_no=bilgi.get("evrak_no_goster") or k.kaynak_belge_no,
                        evrak_turu=bilgi["evrak_turu"] or _tur_adi(k),
                    )
                )
    elif not sonuc["taslak"] and not sonuc["mesaj"]:
        sonuc["mesaj"] = MESAJ_KAYIT_YOK if not sonuc["iptal"] else "Evrak iptal edildi; cari borç yok."

    if sonuc["taslak"] and fatura is not None:
        from database.satis_faturasi_service import SatisFaturasiService

        try:
            sonuc["esas_tutar"] = _kurus(SatisFaturasiService.net_toplam(fatura))
        except Exception:
            sonuc["esas_tutar"] = Decimal("0")
        sonuc["kalan"] = sonuc["esas_tutar"]

    # Özette kaynak dağılımı yalnız mesajı etkileyebiliyorsa okunur
    if cari_id is not None and (not ozet or (sonuc["mesaj"] == MESAJ_KAYIT_YOK and hareket is None)):
        kaynak = kaynak_dagitim_detayi_oturum(session, belge_no, cari_id)
        if kaynak["satirlar"] or kaynak["avans_kalan"] > 0 or kaynak["iptaller"]:
            sonuc["kaynak"] = kaynak
            if sonuc["mesaj"] == MESAJ_KAYIT_YOK and hareket is None:
                sonuc["mesaj"] = None
    if belge_no.startswith(GECIS_DEVIR_ONEKI):
        sonuc["mesaj"] = gecis_devir_aciklamasi(session, belge_no)
    return sonuc


def _hizmet_fatura_ici_odemeleri(session, fatura) -> list[dict[str, Any]]:
    """Hizmet faturası kaydıyla yazılan FATURA ÖDEMESİ / FATURA TAHSİLATI hareketleri.

    CariKapatma üretmeyen fatura-içi ödeme yolunu doğrulanabilir satır olarak gösterir;
    yeni mali kayıt oluşturmaz.
    """
    from database.models.finans import FinansHareketi, FinansHesabi

    satirlar: list[dict[str, Any]] = []
    no = (getattr(fatura, "fatura_no", None) or "").strip()
    if not no:
        return satirlar
    hareketler = list(
        session.scalars(
            select(FinansHareketi)
            .where(
                FinansHareketi.belge_no == no,
                FinansHareketi.hareket_turu.in_(("FATURA ÖDEMESİ", "FATURA TAHSİLATI")),
            )
            .order_by(FinansHareketi.tarih, FinansHareketi.id)
        ).all()
    )
    for h in hareketler:
        tutar = _kurus(h.tutar)
        if tutar <= TOLERANS:
            continue
        hesap = ""
        try:
            hesap_obj = session.get(FinansHesabi, int(h.hesap_id)) if h.hesap_id else None
            hesap = (hesap_obj.hesap_adi if hesap_obj else "") or ""
        except Exception:
            hesap = ""
        if not hesap:
            hesap = (getattr(fatura, "odeme_hesabi", None) or "").strip()
        odeme_sekli = (h.aciklama or "").strip() or (getattr(fatura, "odeme_sekli", None) or "").strip()
        odeme_mi = (h.hareket_turu or "") == "FATURA ÖDEMESİ"
        etiket = "ödeme" if odeme_mi else "tahsilat"
        tur_metin = f"Fatura içi {etiket}"
        if odeme_sekli:
            tur_metin = f"{tur_metin} ({odeme_sekli})"
        satirlar.append(
            {
                "kaynak": "FATURA_ICI",
                "kayit_id": int(h.id),
                "tarih": h.tarih,
                "evrak_turu": tur_metin,
                "evrak_no": no,
                "belge_no": no,
                "pay": tutar,
                "evrak_toplami": tutar,
                "para_birimi": "TRY",
                "hesap": hesap,
                "odeme_sekli": odeme_sekli,
                "aciklama": h.aciklama or "",
                "tur": "Ödeme" if odeme_mi else "Tahsilat",
                "yontem": "Fatura içi",
                "kullanici": "",
                "ac_tur": "Hizmet Faturası",
                "makbuz_id": None,
                "finans_hareket_id": int(h.id),
                "durum": "Geçerli",
            }
        )
    return satirlar


def _fatura_eski_paylari(session, fatura, belge_payi: dict[str, Decimal]) -> list[dict[str, Any]]:
    """Kayıtlı ilişkiler: faturaya bağlı makbuzun kayıtsız payı ve fatura içi tahsilatlar."""
    satirlar: list[dict[str, Any]] = []
    if _bag_tablosu_var(session):
        from database.models.finans import KasaMakbuzu, SatisFaturaMakbuzBagi

        for bag in session.scalars(
            select(SatisFaturaMakbuzBagi)
            .where(SatisFaturaMakbuzBagi.fatura_id == fatura.id)
            .order_by(SatisFaturaMakbuzBagi.id)
        ).all():
            makbuz = session.get(KasaMakbuzu, int(bag.makbuz_id))
            if makbuz is None or (makbuz.durum or "") == "IPTAL":
                continue
            eski = _kurus(_d(bag.fatura_kapanan) - belge_payi.get(makbuz.belge_no, Decimal("0")))
            if eski <= TOLERANS:
                continue
            hesap = ""
            try:
                hesap = makbuz.finans_hesap.hesap_adi if makbuz.finans_hesap else ""
            except Exception:
                pass
            satirlar.append(
                {
                    "kaynak": "BAGLI_MAKBUZ",
                    "kayit_id": None,
                    "tarih": makbuz.tarih,
                    "evrak_turu": "Tahsilat Makbuzu (faturaya bağlı)",
                    "evrak_no": (makbuz.makbuz_no or "").strip() or makbuz.belge_no,
                    "belge_no": makbuz.belge_no,
                    "pay": eski,
                    "evrak_toplami": _kurus(makbuz.tutar),
                    "para_birimi": "TRY",
                    "hesap": hesap,
                    "tur": "Tahsilat",
                    "yontem": "Evraka bağlı",
                    "kullanici": "",
                    "ac_tur": "Tahsilat Makbuzu",
                    "makbuz_id": int(makbuz.id),
                    "durum": "",
                }
            )
    for th in getattr(fatura, "tahsilatlar", None) or []:
        tutar = _kurus(th.tutar)
        if tutar <= 0:
            continue
        satirlar.append(
            {
                "kaynak": "FATURA_ICI",
                "kayit_id": None,
                "tarih": th.tahsilat_tarihi,
                "evrak_turu": f"Fatura içi tahsilat ({th.odeme_sekli})",
                "evrak_no": fatura.fatura_no,
                "belge_no": fatura.fatura_no,
                "pay": tutar,
                "evrak_toplami": tutar,
                "para_birimi": "TRY",
                "hesap": th.hesap or "",
                "tur": "Tahsilat",
                "yontem": "Fatura içi",
                "kullanici": "",
                "ac_tur": "",
                "makbuz_id": None,
                "durum": "",
            }
        )
    return satirlar


def kaynak_dagitim_detayi_oturum(session, belge_no: str, cari_id: int) -> dict[str, Any]:
    """Tahsilat / ödeme / iade / virman evrakının kapattığı borç-alacaklar ve kullanılmamış avansı."""
    bilgi = _evrak_bilgisi(session, cari_id, belge_no)
    satirlar: list[dict[str, Any]] = []
    iptaller: list[dict[str, Any]] = []
    if AcikKalemService._tablo_var(session):
        kayitlar = list(
            session.scalars(
                select(CariKapatma)
                .where(CariKapatma.cari_id == int(cari_id), CariKapatma.kaynak_belge_no == belge_no)
                .order_by(CariKapatma.id)
            ).all()
        )
    else:
        kayitlar = []
    hedef_cache: dict[int, dict[str, Any]] = {}
    for k in kayitlar:
        if k.iptal:
            iptaller.append(_iptal_satiri(k, evrak_no=k.hedef_belge_no, evrak_turu=""))
            continue
        hid = int(k.hedef_hareket_id)
        if hid not in hedef_cache:
            h = session.get(SatisHareketi, hid)
            if h is None:
                hedef_cache[hid] = {"hareket": None, "esas": None, "eski": Decimal("0"), "tur": "Kaldırılmış kalem",
                                    "tarih": None}
            else:
                aktif = _aktif_kayitlar(session, hid)
                aktif_toplam = sum((_d(x.tutar) for x in aktif), Decimal("0"))
                esas = _hedef_esas(session, h, aktif_toplam)
                eski = max(
                    _kurus(esas - max(_d(h.kalan_acik_tutar), Decimal("0")) - aktif_toplam), Decimal("0")
                )
                hedef_cache[hid] = {
                    "hareket": h,
                    "esas": esas,
                    "eski": eski,
                    "tur": AcikKalemService._evrak_turu(session, h),
                    "tarih": h.satis_tarihi,
                    "aktif": aktif,
                }
        hc = hedef_cache[hid]
        sonrasi = None
        if hc["esas"] is not None:
            kumulatif = sum(
                (_d(x.tutar) for x in hc.get("aktif", []) if int(x.id) <= int(k.id)), Decimal("0")
            )
            sonrasi = max(_kurus(hc["esas"] - hc["eski"] - kumulatif), Decimal("0"))
        vade_alan = _esas_vade_alani(session, k.hedef_belge_no, hc["tarih"])
        erken = _erken_gec_alani(k.tarih, vade_alan["esas_vade"])
        satirlar.append(
            {
                "kaynak": "KAYIT",
                "kayit_id": int(k.id),
                "tarih": k.tarih,
                "evrak_turu": hc["tur"],
                "evrak_no": k.hedef_belge_no,
                "evrak_tarihi": hc["tarih"],
                "esas_vade": vade_alan["esas_vade"],
                "vade_kaynak": vade_alan["vade_kaynak"],
                "vade_etiket": vade_alan["vade_etiket"],
                "erken_gec_gun": erken["erken_gec_gun"],
                "erken_gec_etiket": erken["erken_gec_etiket"],
                "ilk_tutar": hc["esas"],
                "kapatilan": _kurus(k.tutar),
                "sonrasi_kalan": sonrasi,
                "para_birimi": k.para_birimi or "TRY",
                "tur": _tur_adi(k),
                "yontem": _yontem_adi(k, False),
                "ac_tur": _ac_tur(hc["tur"]),
            }
        )
    if bilgi["makbuz_id"] and _bag_tablosu_var(session):
        from database.models.finans import SatisFaturaMakbuzBagi
        from database.models.satis_faturasi import SatisFaturasi

        bag = session.scalar(
            select(SatisFaturaMakbuzBagi).where(SatisFaturaMakbuzBagi.makbuz_id == int(bilgi["makbuz_id"]))
        )
        if bag is not None:
            fatura = session.get(SatisFaturasi, int(bag.fatura_id))
            kayitli = sum(
                (r["kapatilan"] for r in satirlar if r["evrak_no"] == bag.fatura_no), Decimal("0")
            )
            eski = _kurus(_d(bag.fatura_kapanan) - kayitli)
            if eski > TOLERANS:
                fatura_tarih = getattr(fatura, "fatura_tarihi", None) if fatura else None
                vade_alan = _esas_vade_alani(session, bag.fatura_no, fatura_tarih)
                erken = _erken_gec_alani(bilgi["tarih"], vade_alan["esas_vade"])
                satirlar.insert(
                    0,
                    {
                        "kaynak": "BAGLI_MAKBUZ",
                        "kayit_id": None,
                        "tarih": bilgi["tarih"],
                        "evrak_turu": "Satış Faturası (bağlı)",
                        "evrak_no": bag.fatura_no,
                        "evrak_tarihi": fatura_tarih,
                        "esas_vade": vade_alan["esas_vade"],
                        "vade_kaynak": vade_alan["vade_kaynak"],
                        "vade_etiket": vade_alan["vade_etiket"],
                        "erken_gec_gun": erken["erken_gec_gun"],
                        "erken_gec_etiket": erken["erken_gec_etiket"],
                        "ilk_tutar": None,
                        "kapatilan": eski,
                        "sonrasi_kalan": None,
                        "para_birimi": "TRY",
                        "tur": "Tahsilat",
                        "yontem": "Evraka bağlı",
                        "ac_tur": "Satış",
                    },
                )
    avans_kalan = Decimal("0")
    for h in session.scalars(
        select(SatisHareketi).where(
            SatisHareketi.cari_id == int(cari_id),
            SatisHareketi.belge_no == belge_no,
            SatisHareketi.satis_tutari == 0,
            SatisHareketi.kalan_acik_tutar < 0,
        )
    ).all():
        avans_kalan += -_d(h.kalan_acik_tutar)
    avans_kalan = _kurus(avans_kalan)
    dagitilan = _kurus(sum((r["kapatilan"] for r in satirlar), Decimal("0")))
    toplam = bilgi["toplam"]
    if toplam is None:
        toplam = _kurus(dagitilan + avans_kalan)
    bilinmeyen = _kurus(toplam - dagitilan - avans_kalan)
    tutarli = True
    uyari = None
    if bilinmeyen > TOLERANS and (satirlar or avans_kalan > 0 or bilgi["evrak_turu"]):
        satirlar.append(
            {
                "kaynak": "BILINMIYOR",
                "kayit_id": None,
                "tarih": None,
                "evrak_turu": BILINMIYOR,
                "evrak_no": "",
                "evrak_tarihi": None,
                "ilk_tutar": None,
                "kapatilan": bilinmeyen,
                "sonrasi_kalan": None,
                "para_birimi": bilgi["para_birimi"],
                "tur": BILINMIYOR,
                "yontem": "",
                "ac_tur": "",
            }
        )
    elif bilinmeyen < -TOLERANS:
        tutarli = False
        uyari = (
            f"Dağıtılan ({dagitilan}) + kullanılmamış avans ({avans_kalan}) evrak toplamını ({toplam}) aşıyor. "
            "Kayıtlar otomatik düzeltilmedi; tanı raporuna yazıldı."
        )
        _tani_yaz(belge_no, uyari)
    mesaj = None
    if not any(r["kaynak"] in ("KAYIT", "BAGLI_MAKBUZ") for r in satirlar):
        mesaj = MESAJ_AVANS if avans_kalan > 0 else None
    tahsilat_sorgu = select(CariIslem).where(
        CariIslem.belge_no == belge_no,
        CariIslem.islem_turu == "Tahsilat",
        CariIslem.alacak > 0,
    )
    if cari_id is not None:
        tahsilat_sorgu = tahsilat_sorgu.where(CariIslem.cari_id == int(cari_id))
    tahsilat_odemeleri = list(session.scalars(tahsilat_sorgu).all())
    tahsilat = bool(tahsilat_odemeleri) or bilgi.get("evrak_turu") == "Tahsilat Makbuzu"
    odeme_tutari = bilgi["toplam"] if tahsilat else None
    if tahsilat and odeme_tutari is None:
        odeme_tutari = _kurus(sum((_d(i.alacak) for i in tahsilat_odemeleri), Decimal("0")))
    kullanilan = dagitilan
    kalan_avans = _kurus((odeme_tutari or Decimal("0")) - kullanilan) if tahsilat else None
    return {
        "belge_no": belge_no,
        "evrak_turu": bilgi["evrak_turu"],
        "evrak_no": bilgi.get("evrak_no_goster") or belge_no,
        "tarih": bilgi["tarih"],
        "toplam": toplam,
        "dagitilan": dagitilan,
        "avans_kalan": avans_kalan,
        "bilinmeyen": max(bilinmeyen, Decimal("0")),
        "satirlar": satirlar,
        "iptaller": iptaller,
        "mesaj": mesaj,
        "tutarli": tutarli,
        "uyari": uyari,
        "hesap": bilgi["hesap"],
        "makbuz_id": bilgi["makbuz_id"],
        "ac_tur": bilgi["ac_tur"],
        "para_birimi": bilgi.get("para_birimi") or "TRY",
        "tahsilat": tahsilat,
        "odeme_idler": [int(i.id) for i in tahsilat_odemeleri],
        "odeme_tutari": odeme_tutari,
        "kullanilan_pay": kullanilan if tahsilat else None,
        "kalan_avans": kalan_avans,
    }


def _ac_tur(evrak_turu: str) -> str:
    return {
        "Satış Faturası": "Satış",
        "Alış Faturası": "Alış",
    }.get(evrak_turu or "", evrak_turu or "")


def _esas_vade_alani(session, belge_no: str | None, belge_tarih: date | None) -> dict[str, Any]:
    """Özgün vade varsa onu; yoksa belge tarihi esas (talimat 08.11.2026)."""
    from database.cari_service import CariService

    no = (belge_no or "").strip()
    vade = None
    if no:
        harita = CariService._borc_vade_haritasi(session, [no])
        vade = harita.get(no)
    if isinstance(vade, date):
        return {
            "esas_vade": vade,
            "vade_kaynak": "VADE",
            "vade_etiket": vade.strftime("%d.%m.%Y"),
        }
    if isinstance(belge_tarih, date):
        return {
            "esas_vade": belge_tarih,
            "vade_kaynak": "BELGE_TARIHI",
            "vade_etiket": f"{belge_tarih.strftime('%d.%m.%Y')} (belge)",
        }
    return {"esas_vade": None, "vade_kaynak": None, "vade_etiket": ""}


def evrak_kapatma_detayi(belge_no: str, cari_id: int | None = None) -> dict[str, Any]:
    with get_session() as session:
        return evrak_kapatma_detayi_oturum(session, belge_no, cari_id)


def kaynak_dagitim_detayi(belge_no: str, cari_id: int) -> dict[str, Any]:
    with get_session() as session:
        return kaynak_dagitim_detayi_oturum(session, belge_no, int(cari_id))


_OZET_KAPSAMI = threading.local()


class tek_okuma_kapsami:
    """Aynı ekran doldurma işleminde fatura ödeme özeti bir kez okunur."""

    def __enter__(self):
        self._dis = getattr(_OZET_KAPSAMI, "kayit", None)
        if self._dis is None:
            _OZET_KAPSAMI.kayit = {}
        return self

    def __exit__(self, *_a):
        if self._dis is None:
            _OZET_KAPSAMI.kayit = None
        return False


def fatura_odeme_ozeti(fatura_id: int, tur: str = "SATIS") -> dict[str, Any]:
    """Fatura ekranı alt satırı: toplam, kapanan, kalan ve ödeme durumu."""
    kayit = getattr(_OZET_KAPSAMI, "kayit", None)
    if kayit is None:
        return _fatura_odeme_ozeti(fatura_id, tur)
    anahtar = (int(fatura_id), (tur or "SATIS").upper())
    if anahtar not in kayit:
        kayit[anahtar] = _fatura_odeme_ozeti(fatura_id, tur)
    return dict(kayit[anahtar])


def _fatura_odeme_ozeti(fatura_id: int, tur: str = "SATIS") -> dict[str, Any]:
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.hizmet_faturasi import HizmetFaturasi
    from database.models.satis_faturasi import SatisFaturasi

    tur_u = (tur or "SATIS").upper()
    with get_session() as session:
        if tur_u == "SATIS":
            fatura = session.get(SatisFaturasi, int(fatura_id))
        elif tur_u == "ALIS":
            fatura = session.get(AlisFaturasi, int(fatura_id))
        elif tur_u in ("HIZMET", "GIDER", "GELIR", "GIDER_IADE", "GELIR_IADE"):
            fatura = session.get(HizmetFaturasi, int(fatura_id))
        else:
            fatura = session.get(AlisFaturasi, int(fatura_id))
        if fatura is None:
            raise ValueError("Fatura bulunamadı.")
        detay = _evrak_kapatma_detayi(session, fatura.fatura_no, int(fatura.cari_id), ozet=True)
        session.info.pop(_ON_YUKLEME, None)
        return {
            "belge_no": fatura.fatura_no,
            "cari_id": int(fatura.cari_id),
            "toplam": detay["esas_tutar"],
            "kapanan": detay["kapanan"],
            "kalan": detay["kalan"],
            "durum": detay["odeme_durumu"] or (detay["mesaj"] or ""),
            "mesaj": detay["mesaj"],
            "taslak": detay["taslak"],
            "iptal": detay["iptal"],
            "tutarli": detay["tutarli"],
            "kapatanlar": detay.get("kapatanlar") or [],
        }


def tutarsizlik_raporu(cari_id: int | None = None) -> list[dict[str, Any]]:
    """Tanı raporu (salt okunur): kalem pay tutarsızlığı + bakiye/açık kalem mutabakat belgeleri.

    Dönüş satırları ``tur`` ile ayrılır:
      * ``KALEM_PAY`` — Σ aktif pay + kalan ≠ evrak tutarı
      * ``TAHSIS_EKSIK`` — defter alacağı/ödemesi açık kaleme bağlanmamış
      * ``KALEMSIZ_BORC`` — defter borcu karşılıksız (SH yok)
      * ``MUTABAKAT`` — açıklanamayan kalan bakiye farkı
    """
    sonuc: list[dict[str, Any]] = []
    with get_session() as session:
        sorgu = select(SatisHareketi).where(SatisHareketi.satis_tutari > 0)
        if cari_id is not None:
            sorgu = sorgu.where(SatisHareketi.cari_id == int(cari_id))
        for h in session.scalars(sorgu).all():
            aktif_toplam = _kurus(
                session.scalar(
                    select(func.coalesce(func.sum(CariKapatma.tutar), 0)).where(
                        CariKapatma.hedef_hareket_id == int(h.id), CariKapatma.iptal.is_(False)
                    )
                )
                if AcikKalemService._tablo_var(session)
                else 0
            )
            esas = _kurus(h.satis_tutari)
            kalan = _kurus(h.kalan_acik_tutar)
            if aktif_toplam + max(kalan, Decimal("0")) > esas + TOLERANS or kalan < -TOLERANS:
                sonuc.append(
                    {
                        "cari_id": int(h.cari_id),
                        "belge_no": h.belge_no or "",
                        "esas": esas,
                        "aktif_pay": aktif_toplam,
                        "kalan": kalan,
                        "fark": _kurus(aktif_toplam + kalan - esas),
                        "tur": "KALEM_PAY",
                        "aciklama": (
                            f"pay {_kurus(aktif_toplam)} + kalan {_kurus(kalan)} ≠ tutar {_kurus(esas)}"
                        ),
                    }
                )

        cari_idler: list[int]
        if cari_id is not None:
            cari_idler = [int(cari_id)]
        else:
            from database.models.cari import Cari

            cari_idler = [
                int(r)
                for r in session.scalars(select(Cari.id).where(Cari.aktif.is_(True))).all()
            ]
        for cid in cari_idler:
            detay = AcikKalemService.mutabakat_detay(session, cid)
            if detay["uyumlu"] and not detay["belgeler"]:
                continue
            for b in detay["belgeler"]:
                if b["tahsis_acik"] > TOLERANS:
                    sonuc.append(
                        {
                            "cari_id": cid,
                            "belge_no": b["belge_no"],
                            "esas": b["kapatacak"],
                            "aktif_pay": b["tahsisli"],
                            "kalan": b["tahsis_acik"],
                            "fark": b["tahsis_acik"],
                            "tur": "TAHSIS_EKSIK",
                            "aciklama": (
                                f"{b['islem_turu'] or 'Hareket'}: deftere "
                                f"{_kurus(b['kapatacak'])} yansıdı, açık kaleme "
                                f"{_kurus(b['tahsisli'])} bağlandı; eksik {_kurus(b['tahsis_acik'])}"
                            ),
                        }
                    )
                if b["kalemsiz_borc"] > TOLERANS:
                    sonuc.append(
                        {
                            "cari_id": cid,
                            "belge_no": b["belge_no"],
                            "esas": b["kalemsiz_borc"],
                            "aktif_pay": Decimal("0"),
                            "kalan": b["kalemsiz_borc"],
                            "fark": b["kalemsiz_borc"],
                            "tur": "KALEMSIZ_BORC",
                            "aciklama": (
                                f"{b['islem_turu'] or 'Hareket'}: defter borcu/alacağı "
                                f"{_kurus(b['kalemsiz_borc'])} için açık kalem yok"
                            ),
                        }
                    )
            if abs(detay["kalan_fark"]) > TOLERANS:
                sonuc.append(
                    {
                        "cari_id": cid,
                        "belge_no": "",
                        "esas": detay["bakiye"],
                        "aktif_pay": detay["acik_net"],
                        "kalan": detay["kalan_fark"],
                        "fark": detay["kalan_fark"],
                        "tur": "MUTABAKAT",
                        "aciklama": (
                            f"Bakiye {_kurus(detay['bakiye'])} − açık net "
                            f"{_kurus(detay['acik_net'])} = fark {_kurus(detay['fark'])}; "
                            f"belgelerle açıklanan {_kurus(detay['aciklanan_fark'])}, "
                            f"kalan {_kurus(detay['kalan_fark'])}"
                        ),
                    }
                )
    for s in sonuc:
        _tani_yaz(s.get("belge_no") or f"cari:{s.get('cari_id')}", s.get("aciklama") or s.get("tur") or "")
    return sonuc


def acik_kalemler_listesi(cari_id: int, *, sadece_vadesi_gecen: bool = False,
                          bugun: date | None = None) -> list[dict[str, Any]]:
    """Cari kart "Açık Kalemler" görünümü (Açık Borçlar raporu ile aynı kaynak)."""
    with get_session() as session:
        satirlar = AcikKalemService.acik_kalem_raporu(session, int(cari_id), bugun=bugun)
    if sadece_vadesi_gecen:
        satirlar = [s for s in satirlar if s["acik"] > 0 and s["gecikme_gunu"] > 0]
    return satirlar
