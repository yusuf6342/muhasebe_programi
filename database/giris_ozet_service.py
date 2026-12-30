"""GİRİŞ ekranı özeti: satış, tahsilat, ödeme takvimi / borç bakiyesi, kasa ve mevduat, tedarikçi açık borcu.

Tek hesap sonucu ana kart, bölüm ve ayrıntı listesinde ortak kullanılır. Her bölüm değeriyle birlikte
durum taşır (hazır, boş, eksik kaynak, tarihsel hesap yok, hata, yetkisiz). Para Decimal; tarih aralıkları
başlangıç dahil, bitiş günü dahil (tarih alanları saat içermez).

Kaynaklar (yeni hesap motoru yazılmadı):
* Satış: onaylı, iptal / silinmiş olmayan satış faturaları — tutar ``SatisFaturasiService.net_toplam``;
  iade: iptal olmayan satış iade faturası, cari kaydındaki tutar (yoksa iade servis toplamı).
* Tahsilat: müşteri cari kartındaki "Tahsilat" kayıtları + fatura içi tahsilat (FATURA TAHSİLATI) +
  cariye bağlanmamış POS tahsilatı; yöntem aynı belgenin kasa / banka / POS hareketinden.
  Müşteriden tedarikçiye (cari virman makbuzu / KK çekimi) gerçek tahsilata bir kez dahil edilir.
* Kasa / banka: finans hareketleri (D dahil) + açılış bakiyesi.
* Cari bakiye: ``cari_bakiye_service`` formülü (CariIslem + çift kayıtsız SatisHareketi); cari listesiyle
  aynı. Fatura içi tahsilat / ödemenin cariye yansımayan tutarı yalnız "bilinen fark" notudur.
* Tedarikçi: rapor tarihinden bağımsız bugünün cari bakiyesi (cari listesiyle aynı formül).
  Açık alacak = firmamızın tedarikçilere borcu (net < 0); açık borç = ön/fazla ödemenin mahsup edilmemiş kısmı (net > 0).
  Ödeme yüküne eklenmez.
* Kredi: ``BankaKrediService`` taksit kalanı ve kalan anapara; kart: kart ödeme taksitleri ekstre dönemine göre.
* Stok: ``stok_rapor_service.degerleme`` (FIFO, D itibarıyla).
* Sabit gider: ``sabit_gider_service``.
"""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import event, func, or_, select
from sqlalchemy.orm import Session, selectinload

from database.access import yetki_var
from database.database import get_session
from database.session_manager import oturum
from database.sabit_gider_service import ay_basi, ay_ekle, ay_sonu

# Evo cari tahsilat EVB-TH-{mid}; kasa/banka EVB-KS/BN-{mid} veya açıklamada "EVB kasa/banka {mid}"
_EVO_MID_BELGE = re.compile(r"^EVB-(?:TH|KK|AH|OD|EX)-(\d+)$", re.IGNORECASE)
_EVO_MID_FH_BELGE = re.compile(r"^EVB-(?:KS|BN)-(\d+)$", re.IGNORECASE)
_EVO_MID_ACK = re.compile(r"EVB (?:kasa|banka) (\d+)\b", re.IGNORECASE)


def _evo_mid_from_belge(belge: str | None) -> str | None:
    m = _EVO_MID_BELGE.match((belge or "").strip())
    return m.group(1) if m else None


def _evo_mid_from_fh(belge: str | None, aciklama: str | None) -> str | None:
    m = _EVO_MID_FH_BELGE.match((belge or "").strip())
    if m:
        return m.group(1)
    m = _EVO_MID_ACK.search(aciklama or "")
    return m.group(1) if m else None

SIFIR = Decimal("0")
KURUS = Decimal("0.01")
TOLERANS = Decimal("0.05")

HAZIR = "hazir"
BOS = "bos"
EKSIK = "eksik_kaynak"
TARIHSEL_YOK = "tarihsel_yok"
HATA = "hata"
YETKISIZ = "yetkisiz"
DURUM_ADI = {
    HAZIR: "Hazır", BOS: "Boş", EKSIK: "Eksik kaynak", TARIHSEL_YOK: "Geçmiş bakiye hesaplanamıyor",
    HATA: "Hata", YETKISIZ: "Yetkisiz",
}
GECMIS_METNI = "Geçmiş bakiye hesaplanamıyor"

MUSTERI_TURLERI = ("Müşteri", "Musteri")
TEDARIKCI_TURLERI = ("Tedarikçi", "Tedarikci")

NAKIT, HAVALE, KART = "Nakit", "Alınan havale", "Kredi kartı"
GERCEK_YONTEMLER = (NAKIT, HAVALE, KART)
ODEME_NAKIT = "Nakit ödeme"
ODEME_HAVALE = "Gönderilen havale"
ODEME_KART = "Firma kredi kartıyla ödeme"
GERCEK_ODEME_YONTEMLER = (ODEME_NAKIT, ODEME_HAVALE, ODEME_KART)
VIRMAN, MUS_TED = "Cari virman aktarımı", "Müşteriden tedarikçiye"
TEDARIKCI_ACIK = "Tedarikçi açık borcu"
TEDARIKCI_ACIK_ALACAK = "Tedarikçi açık alacağı"
TEDARIKCI_ACIK_BORC = "Tedarikçi açık borcu"
MUSTERI_BORC = "Müşteri borçları"
MUSTERI_ALACAK = "Müşteri alacakları"
TEDARIKCI_ALACAK = "Tedarikçi alacakları"
TEDARIKCI_BORC = "Tedarikçi borçları"
CEK_ALINAN = "Alınan çek / senet"
BELIRSIZ = "Yöntemi belirlenemeyen"
# Satış ayrıntısındaki Yöntem sütunu. Tahsilat özeti adları (Alınan havale vb.) burada kullanılmaz.
SATIS_ACIK = "Açık Hesap"
SATIS_NAKIT = "Nakit"
SATIS_KART = "Kredi Kartı / POS"
SATIS_HAVALE = "Havale/EFT"
SATIS_DOGRULANAMADI = "Yöntem doğrulanamadı"
SATIS_AVANS = "Avans kullanımı"
SATIS_VIRMAN = "Cari virman"
SATIS_IADE_PAY = "İade mahsubu / Ürün değişimi"
SATIS_MAHSUP = "Mahsup"
_SATIS_YONTEM_SIRA = (
    SATIS_NAKIT, SATIS_KART, SATIS_HAVALE, SATIS_AVANS, SATIS_VIRMAN, SATIS_IADE_PAY, SATIS_MAHSUP,
    "Devir", SATIS_DOGRULANAMADI, SATIS_ACIK,
)

TAHSILAT_FH = ("TAHSİLAT MAKBUZU", "CARİ TAHSİLAT", "ALINAN HAVALE", "POS TAHSİLAT", "FATURA TAHSİLATI")
IADE_ODEME_FH = ("ÖDEME MAKBUZU", "CARİ ÖDEME", "GÖNDERİLEN HAVALE", "SATIŞ İADE ÖDEMESİ")
# Ticari karşı cari ödemesi. Ekstre kapama, kredi ve iç aktarım bu listeye girmez.
TICARI_ODEME_FH = ("ÖDEME MAKBUZU", "CARİ ÖDEME", "GÖNDERİLEN HAVALE", "FATURA ÖDEMESİ", "KK ÖDEME")

KREDI, KK, KMH, SABIT, DIGER = ("kredi", "kart", "kmh", "sabit", "diger")
TAKVIM_SATIRLARI = (
    (KREDI, "Kredi taksitleri"), (KK, "Kredi kartı ödemeleri"), (KMH, "KMH ödemesi"),
    (SABIT, "Sabit gider ödemeleri"), (DIGER, "Diğer kayıtlı ödemeler"),
)
TAKVIM_ADI = dict(TAKVIM_SATIRLARI)
AYLIK_SUTUNLAR = ("bugun", "ay1", "ay2", "ay3")
SUTUNLAR = AYLIK_SUTUNLAR + ("tamami",)
_AY_ADLARI = (
    "", "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
)

VERILEN_CEK_ACIK = ("PORTFOYDE", "TEDARIKCIYE_VERILDI", "KISMI_ODENDI", "VADESI_GECTI")
ALINAN_CEK_ELDE = ("PORTFOYDE", "BANKAYA_TAHSILE", "BANKAYA_TEMINATA", "KISMI_TAHSIL", "VADESI_GECTI")


def _d(v) -> Decimal:
    if v is None or v == "":
        return SIFIR
    return v if isinstance(v, Decimal) else Decimal(str(v))


def _q2(v) -> Decimal:
    return _d(v).quantize(KURUS, rounding=ROUND_HALF_UP)


def _tl(v) -> str:
    """Mesaj içi tutar: 1.234,56 TL."""
    return f"{_q2(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " TL"


# ----------------------------------------------------------------------------- değişiklik sayacı
_sayac_kilit = threading.Lock()
_degisim_sayaci = 0


@event.listens_for(Session, "after_flush")
def _yazma_sayaci(session, _ctx) -> None:
    global _degisim_sayaci
    if session.new or session.dirty or session.deleted:
        with _sayac_kilit:
            _degisim_sayaci += 1


def degisim_sayaci() -> int:
    return _degisim_sayaci


def kk_ekstre_odeme_imzasi() -> tuple:
    """Ekstre ödemesinin süreçler arası imzası. Başka penceredeki kayıt önbelleği bayat bırakmasın."""
    from sqlalchemy import case

    from database.models.finans import KrediKartiEkstreOdeme

    with get_session() as s:
        adet, son, iptal = s.execute(
            select(
                func.count(KrediKartiEkstreOdeme.id),
                func.coalesce(func.max(KrediKartiEkstreOdeme.id), 0),
                func.coalesce(
                    func.sum(case((KrediKartiEkstreOdeme.iptal.is_(True), 1), else_=0)),
                    0,
                ),
            )
        ).one()
    return (int(adet or 0), int(son or 0), int(iptal or 0))


def giris_degisim_imzasi() -> tuple:
    """Satış belgesi, sipariş/sevk ve kredi kartı ekstre ödemesi. Biri değişince açık giriş özeti yenilenir."""
    from database.bekleyen_satis_siparis_service import siparis_degisim_imzasi

    return (satis_degisim_imzasi(), kk_ekstre_odeme_imzasi(), siparis_degisim_imzasi(), tahsilat_saat_imzasi(),
            odeme_degisim_imzasi(), kredi_degisim_imzasi(), kmh_degisim_imzasi())


def kmh_degisim_imzasi() -> tuple:
    from database.kmh_ay_sonu_plan_service import degisim_imzasi

    return degisim_imzasi()


def kredi_degisim_imzasi() -> tuple:
    """Başka terminaldeki kredi taksit planı ve ödeme değişikliklerini algılar."""
    from database.models.finans import BankaKrediOdeme, BankaKrediTaksit

    try:
        with get_session() as s:
            t = s.execute(select(
                func.count(BankaKrediTaksit.id),
                func.coalesce(func.sum(BankaKrediTaksit.kayit_surum), 0),
                func.coalesce(func.sum(BankaKrediTaksit.odenen_tutar), 0),
            )).one()
            o = s.execute(select(
                func.count(BankaKrediOdeme.id),
                func.coalesce(func.max(BankaKrediOdeme.id), 0),
                func.coalesce(func.sum(BankaKrediOdeme.kayit_surum), 0),
                func.coalesce(func.sum(BankaKrediOdeme.toplam), 0),
            )).one()
        return tuple(str(x) for x in (*t, *o))
    except Exception:
        return ()


def odeme_degisim_imzasi() -> tuple:
    """Başka terminaldeki ödeme/kart değişikliklerini mevcut yoklamayla algılar."""
    from sqlalchemy import case
    from database.models.finans import KasaMakbuzu, KasaMakbuzSatiri, KrediKartiOdeme

    try:
        with get_session() as s:
            m = s.execute(select(
                func.count(KasaMakbuzu.id),
                func.coalesce(func.sum(KasaMakbuzu.tutar), 0),
                func.coalesce(func.sum(case((KasaMakbuzu.durum.in_(("IPTAL", "İPTAL")), 1), else_=0)), 0),
                func.coalesce(func.sum(KasaMakbuzu.cari_id), 0),
                func.coalesce(func.sum(KasaMakbuzu.sube_id), 0),
                func.max(KasaMakbuzu.updated_at),
            ).where(KasaMakbuzu.makbuz_turu == "ODEME")).one()
            k = s.execute(select(
                func.count(KrediKartiOdeme.id),
                func.coalesce(func.max(KrediKartiOdeme.id), 0),
                func.coalesce(func.sum(KrediKartiOdeme.tutar), 0),
                func.coalesce(func.sum(case((KrediKartiOdeme.durum.in_(("IPTAL", "İPTAL")), 1), else_=0)), 0),
                func.coalesce(func.sum(KrediKartiOdeme.cari_id), 0),
            )).one()
            l = s.execute(select(
                func.count(KasaMakbuzSatiri.id),
                func.coalesce(func.sum(KasaMakbuzSatiri.kk_odeme_id), 0),
                func.coalesce(func.sum(KasaMakbuzSatiri.finans_hesap_id), 0),
            )).one()
            return tuple(str(x) for x in (*m, *k, *l))
    except Exception:
        return ()


def tahsilat_saat_imzasi() -> tuple:
    """Tahsilat saati değişince açık giriş ayrıntısı yenilensin. Şema yazmaz."""
    from database.models.finans import KasaMakbuzu

    from database.models.cari import CariIslem
    from database.olay_zaman_service import _T as O, tablo_var

    try:
        with get_session() as s:
            imza = tuple(
                s.execute(
                    select(
                        func.count(KasaMakbuzu.id),
                        func.coalesce(func.max(KasaMakbuzu.id), 0),
                        func.coalesce(func.sum(func.length(KasaMakbuzu.islem_saati)), 0),
                        func.max(KasaMakbuzu.updated_at),
                        func.coalesce(func.sum(KasaMakbuzu.tutar), 0),
                    )
                ).one()
            )
            cari = s.execute(select(
                func.count(CariIslem.id), func.coalesce(func.max(CariIslem.id), 0),
                func.coalesce(func.sum(CariIslem.borc), 0), func.coalesce(func.sum(CariIslem.alacak), 0),
            )).one()
            conn = s.connection()
            olay = ()
            if tablo_var(conn):
                olay = tuple(conn.execute(select(
                    func.count(), func.max(O.c.kayit_zamani), func.max(O.c.guncelleme_zamani))).one())
            return tuple(str(x) for x in (*imza, *cari, *olay))
    except Exception:
        return (0, 0, 0)


def satis_degisim_imzasi() -> tuple:
    """Satış/iade belgelerinin süreçler arası hafif imzası (MAX/COUNT; şema değişikliği yok).

    Aynı süreçteki ``degisim_sayaci`` diğer terminal yazımlarını görmez; bu imza paylaşılan
    veritabanından okunur. GİRİŞ Satışlar kutusu ve Satış Faturaları listesi yoklamasında kullanılır.
    """
    from database.models.cari import CariKapatma
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi
    from sqlalchemy import case

    with get_session() as s:
        sf = s.execute(
            select(
                func.count(SatisFaturasi.id),
                func.coalesce(func.max(SatisFaturasi.id), 0),
                func.coalesce(func.sum(SatisFaturasi.row_version), 0),
                func.coalesce(
                    func.sum(case((SatisFaturasi.onaylandi.is_(True), 1), else_=0)), 0
                ),
                func.coalesce(
                    func.sum(case((SatisFaturasi.durum == "İPTAL", 1), else_=0)), 0
                ),
                func.coalesce(
                    func.sum(case((SatisFaturasi.is_deleted.is_(True), 1), else_=0)), 0
                ),
                func.coalesce(func.sum(SatisFaturasi.tahsilat_tutari), 0),
            )
        ).one()
        si = s.execute(
            select(
                func.count(SatisIadeFaturasi.id),
                func.coalesce(func.max(SatisIadeFaturasi.id), 0),
                func.coalesce(
                    func.sum(case((SatisIadeFaturasi.durum == "İPTAL", 1), else_=0)), 0
                ),
                func.coalesce(func.sum(SatisIadeFaturasi.iade_odeme_tutari), 0),
                func.coalesce(func.max(SatisIadeFaturasi.id), 0),
            )
        ).one()
        # İade mahsubu fatura/iade satırını değiştirmeyebilir; kapatma kaydı
        # değişince satış listesi ve giriş ayrıntısı aynı anda yenilensin.
        kap = s.execute(
            select(
                func.count(CariKapatma.id),
                func.coalesce(func.max(CariKapatma.id), 0),
                func.coalesce(
                    func.sum(case((CariKapatma.iptal.is_(True), 1), else_=0)),
                    0,
                ),
            )
        ).one()
    return (
        int(sf[0] or 0),
        int(sf[1] or 0),
        int(sf[2] or 0),
        int(sf[3] or 0),
        int(sf[4] or 0),
        int(sf[5] or 0),
        str(sf[6] or 0),
        int(si[0] or 0),
        int(si[1] or 0),
        int(si[2] or 0),
        str(si[3] or 0),
        int(si[4] or 0),
        int(kap[0] or 0),
        int(kap[1] or 0),
        int(kap[2] or 0),
        oturum.company_id,
        oturum.db_path,
    )


# ----------------------------------------------------------------------------- tarih ve oran
def onceki_ay_ayni_gun(d: date) -> date:
    """Önceki ayın aynı takvim günü; gün yoksa o ayın son günü (31 Mart → 28/29 Şubat)."""
    onceki = ay_ekle(ay_basi(d), -1)
    return date(onceki.year, onceki.month, min(d.day, ay_sonu(onceki).day))


def donemler(d: date) -> dict[str, tuple[date, date]]:
    p = onceki_ay_ayni_gun(d)
    return {"bugun": (d, d), "ay": (ay_basi(d), d), "onceki_gun": (p, p), "onceki_ay": (ay_basi(p), p)}


def kesimler(d: date) -> dict[str, date]:
    return {"bugun": d, "ay1": ay_sonu(d), "ay2": ay_sonu(ay_ekle(d, 1)), "ay3": ay_sonu(ay_ekle(d, 2))}


def ay_araliklari(d: date) -> dict[str, tuple[date, date]]:
    """Her ay kendi takvim aralığı. Bugün o ayın alt kümesidir; önceki ay eklenmez."""
    bas = ay_basi(d)
    return {
        "bugun": (d, d),
        "ay1": (bas, ay_sonu(bas)),
        "ay2": (ay_ekle(bas, 1), ay_sonu(ay_ekle(bas, 1))),
        "ay3": (ay_ekle(bas, 2), ay_sonu(ay_ekle(bas, 2))),
    }


def ay_etiket(d: date) -> str:
    return f"{_AY_ADLARI[d.month]} {d.year}"


def yuzde_degisim(simdi: Decimal, onceki: Decimal) -> tuple[Decimal | None, str]:
    simdi, onceki = _d(simdi), _d(onceki)
    if onceki == 0:
        return None, "Değişim yok" if simdi == 0 else "Önceki dönem tutarı yok"
    if onceki < 0:
        return None, "Negatif karşılaştırma tabanı"
    return _q2((simdi - onceki) / onceki * 100), ""


def tahsilat_orani(tahsilat: Decimal, net_satis: Decimal) -> tuple[Decimal | None, str]:
    if _d(net_satis) <= 0:
        return None, ("Net satış sıfır; oran hesaplanmadı." if _d(net_satis) == 0
                      else "Net satış negatif; oran hesaplanmadı.")
    return _q2(_d(tahsilat) / _d(net_satis) * 100), ""


def odeme_orani(odeme: Decimal, net_alis: Decimal) -> tuple[Decimal | None, str]:
    """Ödeme / net alış. Payda yoksa tanımsız; %100 üstü kırpılmaz."""
    if _d(net_alis) <= 0:
        return None, ("Net alış sıfır; oran hesaplanmadı." if _d(net_alis) == 0
                      else "Net alış negatif; oran hesaplanmadı.")
    return _q2(_d(odeme) / _d(net_alis) * 100), ""


def _icinde(t: date | None, aralik: tuple[date, date]) -> bool:
    return t is not None and aralik[0] <= t <= aralik[1]


def odeme_acik_tutari(x: dict) -> Decimal:
    """Kısmi ödemede yalnız açık kalan. Tamamen kapanmış veya ödenmiş satır 0."""
    if x.get("odenmis"):
        return SIFIR
    if x.get("acik_kalan_tutar") is not None:
        return _q2(x.get("acik_kalan_tutar"))
    if x.get("kalan") is not None:
        return _q2(x.get("kalan"))
    return _q2(x.get("tutar"))


def _odeme_kimlik(x: dict) -> tuple:
    return (
        x.get("satir"),
        x.get("taksit_id"),
        x.get("ekstre_id"),
        x.get("kart_id"),
        x.get("kesim"),
        x.get("hesap_id"),
        x.get("donem_id"),
        x.get("evrak_id"),
        x.get("belge_no") or "",
        x.get("vade"),
        x.get("cari") or "",
        x.get("kaynak") or "",
    )


def odeme_acik_kalemleri(kalemler: list[dict]) -> list[dict]:
    """Açık kalanı olan ödeme satırları. Aynı kimlik bir kez; tutar açık kalandır."""
    out: list[dict] = []
    gorulen: set[tuple] = set()
    for x in kalemler:
        tutar = odeme_acik_tutari(x)
        if tutar <= 0:
            continue
        kimlik = _odeme_kimlik(x)
        if kimlik in gorulen:
            continue
        gorulen.add(kimlik)
        if _q2(x.get("tutar")) != tutar or _q2(x.get("kalan")) != tutar:
            x = {**x, "tutar": tutar, "kalan": tutar, "acik_kalan_tutar": tutar}
        out.append(x)
    return out


def kova_toplamlari(kalemler: list[dict], d: date) -> dict[str, Decimal]:
    """Açık kalanlar. Gecikmiş = rapor tarihinden önce vadeli ve kapanmamış.

    Aylık sütunlar o ayın tüm açık vadelerini toplar; ay içindeki gecikmişler ayda kalır.
    Bugün sütunu bugün vadeli ile geçmiş vadeli açık ödemeleri birlikte gösterir.
    Bugün, ay toplamına ikinci kez eklenmez. Tamamı vadesizler dahil kayıtlı kapsamdır.
    """
    ar = ay_araliklari(d)
    out = {s: SIFIR for s in SUTUNLAR}
    out.update(vadesiz=SIFIR, gecikmis=SIFIR)
    for x in odeme_acik_kalemleri(kalemler):
        t = _d(x["tutar"])
        out["tamami"] += t
        v = x.get("vade")
        if v is None:
            out["vadesiz"] += t
            continue
        if v < d:
            out["gecikmis"] += t
            out["bugun"] += t
        elif v == d:
            out["bugun"] += t
        for s in ("ay1", "ay2", "ay3"):
            bas, bit = ar[s]
            if bas <= v <= bit:
                out[s] += t
    return {a: _q2(b) for a, b in out.items()}


def sutun_kalemleri(kalemler: list[dict], d: date, sutun: str, *, yalniz_acik: bool = True) -> list[dict]:
    """Ayrıntı listesi: ekrandaki sütun toplamıyla aynı kapsam.

    Ödenmiş görünüm ``yalniz_acik=False`` ile ay üyeliğini korur; açık toplama katılmaz.
    """
    if not yalniz_acik:
        if sutun == "tamami":
            return list(kalemler)
        if sutun == "vadesiz":
            return [x for x in kalemler if x.get("vade") is None]
        if sutun == "gecikmis":
            return [x for x in kalemler if x.get("vade") is not None and x["vade"] < d]
        if sutun == "bugun":
            return [x for x in kalemler if x.get("vade") == d]
        bas, bit = ay_araliklari(d)[sutun]
        return [x for x in kalemler if x.get("vade") is not None and bas <= x["vade"] <= bit]
    acik = odeme_acik_kalemleri(kalemler)
    if sutun == "tamami":
        return acik
    if sutun == "vadesiz":
        return [x for x in acik if x.get("vade") is None]
    if sutun == "gecikmis":
        return [x for x in acik if x.get("vade") is not None and x["vade"] < d]
    if sutun == "bugun":
        return [x for x in acik if x.get("vade") is not None and x["vade"] <= d]
    bas, bit = ay_araliklari(d)[sutun]
    return [x for x in acik if x.get("vade") is not None and bas <= x["vade"] <= bit]


def _bolum(durum: str = HAZIR, **veri) -> dict:
    veri.setdefault("uyarilar", [])
    veri.setdefault("notlar", [])
    veri["durum"] = durum
    return veri


def _islem_saati_normalize(ham) -> str | None:
    """Belgedeki gerçek işlem saatini ``HH:mm`` / ``HH:mm:ss`` olarak döndürür; yoksa None.

    Tahmini saat üretilmez; güncelleme / liste açılış zamanı kullanılmaz.
    """
    if ham is None:
        return None
    if isinstance(ham, datetime):
        return ham.strftime("%H:%M:%S")
    metin = str(ham).strip()
    if not metin:
        return None
    from database.islem_saati import ZAMAN_CELISKI

    if metin == ZAMAN_CELISKI:
        return metin
    for bicim in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(metin, bicim).strftime(bicim)
        except ValueError:
            continue
    return None


def _kalem(kaynak: str, tutar, *, belge_no: str = "", tarih=None, cari: str = "", vade=None, aciklama: str = "",
           yontem: str = "", tahmini: bool = False, gercek_borc: bool = True, islem_saati=None, **ek) -> dict:
    if "islem_saati" in ek:
        islem_saati = ek.pop("islem_saati")
    return {"kaynak": kaynak, "belge_no": belge_no, "tarih": tarih, "cari": cari, "vade": vade,
            "tutar": _q2(tutar), "kalan": _q2(tutar), "aciklama": aciklama, "yontem": yontem,
            "tahmini": tahmini, "gercek_borc": gercek_borc,
            "islem_saati": _islem_saati_normalize(islem_saati), **ek}


def _cari_olay_saatlerini_yaz(session, kalemler) -> None:
    from database.islem_saati import cari_belge_saatleri

    saatler = cari_belge_saatleri(session, [x.get("belge_no") for x in kalemler])
    for x in kalemler:
        no = (x.get("belge_no") or "").strip()
        if no and not x.get("islem_saati"):
            x["islem_saati"] = _islem_saati_normalize(saatler.get(no))


def _hareket_saatlerini_yaz(session, kalemler) -> None:
    """Finans hareketi kimliği taşıyan kalemlere kayıtlı işlem saatini ve zaman izini ekler."""
    from database.finans_zaman_service import hareket_zamanlari
    from database.models.finans import FinansHareketi

    hedefler = [x for x in kalemler if x.get("_fh_id")]
    if not hedefler:
        return
    ids = sorted({int(x["_fh_id"]) for x in hedefler})
    hareketler = []
    for i in range(0, len(ids), 800):
        hareketler.extend(session.execute(
            select(FinansHareketi.id, FinansHareketi.belge_no, FinansHareketi.hareket_turu,
                   FinansHareketi.tarih).where(FinansHareketi.id.in_(ids[i:i + 800]))
        ).all())
    zamanlar = hareket_zamanlari(session, hareketler)
    for x in hedefler:
        fh_id = int(x.pop("_fh_id"))
        x["sira_kimligi"] = ("finans_hareketleri", fh_id)
        z = zamanlar.get(fh_id) or {}
        if not x.get("islem_saati"):
            x["islem_saati"] = _islem_saati_normalize(z.get("islem_saati"))
        x["zaman_bilgisi"] = {**z, "islem_saati": x.get("islem_saati")}


def _sira_kimliklerini_tamamla(session, kalemler) -> None:
    """Kimliksiz cari kaynaklı kalemlere yalnız görünüm sırası için kayıt kimliği ekler."""
    from database.models.cari import CariIslem

    eksik = [x for x in kalemler if x.get("belge_no") and not (
        x.get("sira_kimligi") or x.get("odeme_kimligi") or x.get("belge_id"))]
    if not eksik:
        return
    nolar = sorted({x["belge_no"] for x in eksik})
    kimlikler: dict[tuple, list[int]] = {}
    for i in range(0, len(nolar), 800):
        for kid, no, t in session.execute(
            select(CariIslem.id, CariIslem.belge_no, CariIslem.tarih)
            .where(CariIslem.belge_no.in_(nolar[i:i + 800])).order_by(CariIslem.id.desc())
        ).all():
            kimlikler.setdefault((no, t), []).append(int(kid))
    for x in eksik:
        aday = kimlikler.get((x["belge_no"], x.get("tarih")))
        if aday:
            x["sira_kimligi"] = ("cari_islemleri", aday.pop(0) if len(aday) > 1 else aday[0])


def _zaman_izini_tamamla(session, kalemler) -> None:
    """Zaman izi olmayan kalemlere kaynak olayın kayıt bilgisini ekler."""
    from database.models.finans import KasaMakbuzu, KrediKartiOdeme
    from database.olay_zaman_service import _BAGIMSIZ_BACAK, belge_olay_saatleri, olay_zamanlari

    eksik = [x for x in kalemler if x.get("belge_no") and not x.get("zaman_bilgisi")]
    if not eksik:
        return
    nolar = sorted({x["belge_no"].strip() for x in eksik})
    izler: dict[tuple, dict] = {}
    for tablo, model in (("kredi_karti_odemeleri", KrediKartiOdeme), ("kasa_makbuzlari", KasaMakbuzu)):
        kayitlar = []
        for i in range(0, len(nolar), 800):
            kayitlar.extend(session.scalars(select(model).where(model.belge_no.in_(nolar[i:i + 800]))).all())
        zaman = olay_zamanlari(session, tablo, kayitlar)
        for k in kayitlar:
            izler[((k.belge_no or "").strip(), k.tarih)] = zaman[int(k.id)]
    olaylar = belge_olay_saatleri(session, nolar)
    for x in eksik:
        no = x["belge_no"].strip()
        z = izler.get((no, x.get("tarih")))
        if z is None:
            o = olaylar.get(no)
            if o is not None and o["tablo"] not in _BAGIMSIZ_BACAK:
                kayit = o.get("kayit_zamani")
                if kayit is not None and kayit.date() == x.get("tarih"):
                    z = {a: o.get(a) for a in ("islem_saati", "kayit_zamani", "guncelleme_zamani", "kaynak")}
        if z is None:
            continue
        if not x.get("islem_saati") and z.get("islem_saati"):
            x["islem_saati"] = _islem_saati_normalize(z["islem_saati"])
        x["zaman_bilgisi"] = {**z, "islem_saati": x.get("islem_saati")}


def _belge_zaman_izi(session, tablo: str, belgeler, kalemler, belge_turu: str) -> None:
    from database.olay_zaman_service import olay_zamanlari

    zaman = olay_zamanlari(session, tablo, belgeler)
    for x in kalemler:
        if x.get("belge_turu") == belge_turu and x.get("belge_id") in zaman:
            x["zaman_bilgisi"] = {**zaman[x["belge_id"]], "islem_saati": x.get("islem_saati")}


HESAP_BILGISI_YOK = "Hesap bilgisi yok"
# Nakit / Alınan havale / Kredi kartı listelerinde tahsilatın işlendiği hesap; diğer kalemlerde boş.
_TAHSILAT_HESAP_YONTEMLERI = (NAKIT, HAVALE, KART)


def _hesap_etiketi(b: _Baglam, hesap_id, kayitli_ad: str = "") -> tuple[str, str]:
    """(hesap adı, hesap no). Hesap kartı pasif olsa da adı kullanılır.

    Kart yoksa cari satırındaki kayıtlı hesap adı yalnız mevcut bir hesap kartıyla birebir eşleşirse kabul
    edilir; açıklama veya belge numarasından tahmin yapılmaz.
    """
    hs = b.hesaplar().get(int(hesap_id)) if hesap_id is not None else None
    if hs is None and (kayitli_ad or "").strip():
        hs = b.hesap_adi_haritasi().get(kayitli_ad.strip().casefold())
    if hs is None:
        return HESAP_BILGISI_YOK, ""
    return (hs.hesap_adi or "").strip() or HESAP_BILGISI_YOK, (hs.hesap_no or "").strip()


def _tahsilat_hesabi_yaz(kalemler: list[dict]) -> None:
    """Her tahsilat satırına kendi hesaplarını yazar; satır düzeni, tutar ve adet değişmez.

    Aynı hesap bir satırda birden çok bacakla geçiyorsa tutarlar toplanır: ``{"id", "ad", "kod", "tutar"}``.
    """
    for x in kalemler:
        hesaplar = x.pop("_hesaplar", None)
        if x.get("yontem") not in _TAHSILAT_HESAP_YONTEMLERI or hesaplar is None:
            continue
        liste: list[dict] = []
        for hid, ad, kod, tutar in hesaplar:
            ayni = next((h for h in liste if h["id"] == hid and h["ad"] == ad), None)
            if ayni is None:
                liste.append({"id": hid, "ad": ad, "kod": kod, "tutar": _q2(tutar)})
            else:
                ayni["tutar"] = _q2(ayni["tutar"] + _d(tutar))
        x["tahsilat_hesaplari"] = liste


# ----------------------------------------------------------------------------- yetki
def yetkiler() -> dict[str, bool]:
    from database.stok_rapor_service import maliyet_gorunur

    finans = yetki_var("finans_goruntuleme", "finans_duzenleme", "goruntuleme")
    stok = yetki_var("stok_goruntuleme", "stok_duzenleme")
    return {
        "satis": yetki_var("satis_goruntuleme", "satis_duzenleme", "goruntuleme"),
        "alis": yetki_var("alis_goruntuleme", "alis_duzenleme", "goruntuleme"),
        "finans": finans,
        "cari": yetki_var("cari_goruntuleme", "cari_duzenleme", "goruntuleme") or finans,
        "stok": stok and maliyet_gorunur(),
    }


# ----------------------------------------------------------------------------- ortak yükleyiciler
class _Baglam:
    """Tek hesap turunda ortak kaynaklar (tek oturum; tekrar sorgu yok)."""

    def __init__(self, session, d: date, bugun: date, sube_id: int | None):
        from database.models.cari import Cari

        self.s = session
        self.d = d
        self.bugun = bugun
        self.sube_id = sube_id
        self.gecmis = d < bugun
        self.cariler = {}
        self.silinmis: set[int] = set()
        self.aktif_cariler: set[int] = set()
        for i, kod, unvan, tur, silindi, aktif in session.execute(
                select(Cari.id, Cari.cari_kodu, Cari.unvan, Cari.cari_turu, Cari.is_deleted, Cari.aktif)).all():
            self.cariler[int(i)] = (kod or "", unvan or "", tur or "")
            if silindi:
                self.silinmis.add(int(i))
            elif aktif:
                self.aktif_cariler.add(int(i))
        self._hesaplar = None
        self._bakiye = None
        self._evo_rapor = None
        self._satis_bolumu = None

    def evo_rapor(self):
        if self._evo_rapor is None:
            from database.evo_rapor_baglantilari import EvoRaporBaglantilari

            self._evo_rapor = EvoRaporBaglantilari(self.s, donemler(self.d)["onceki_ay"][0], self.d)
        return self._evo_rapor

    def cari_adi(self, cid) -> str:
        c = self.cariler.get(int(cid)) if cid is not None else None
        return c[1] if c else ""

    def cari_turu(self, cid) -> str:
        c = self.cariler.get(int(cid)) if cid is not None else None
        return c[2] if c else ""

    def musteri_mi(self, cid) -> bool:
        return self.cari_turu(cid) in MUSTERI_TURLERI

    def tedarikci_mi(self, cid) -> bool:
        return self.cari_turu(cid) in TEDARIKCI_TURLERI

    def hesaplar(self) -> dict[int, Any]:
        if self._hesaplar is None:
            from database.models.finans import FinansHesabi

            self._hesaplar = {
                int(h.id): h
                for h in self.s.scalars(
                    select(FinansHesabi).options(selectinload(FinansHesabi.banka_karti))
                ).all()
            }
        return self._hesaplar

    def hesap_adi_haritasi(self) -> dict[str, Any]:
        return {(h.hesap_adi or "").strip().casefold(): h for h in self.hesaplar().values()}

    def finans_bakiyeleri(self) -> dict[int, Decimal]:
        """Hesap bazında D sonu bakiyesi (açılış + işaretli hareketler)."""
        if self._bakiye is None:
            from database.finans_service import FinansService
            from database.models.finans import FinansHareketi

            bak = {hid: _d(h.acilis_bakiyesi) for hid, h in self.hesaplar().items()}
            isaret: dict[tuple, int] = {}
            # Satır satır Numeric(18,2) dönüşümü: Finans ekranı bakiyesiyle kuruşu kuruşuna aynı sonuç.
            # İşaret, Finans ekranıyla (FinansService.bakiye) aynı ``defter_isareti(tür, hesap)`` kuralıdır;
            # Evo eksi-açılışlı kart ayaklarında ekstre ödemesi borcu azaltır (hesaba özel).
            # Kart hesabında ledger yönü (Evo/native) hesap türü + hareket türlerinden çözülür.
            evo = FinansService.evo_yonlu_kart_hesap_idleri(session=self.s)
            for hid, tur, tutar in self.s.execute(
                    select(FinansHareketi.hesap_id, FinansHareketi.hareket_turu, FinansHareketi.tutar)
                    .where(FinansHareketi.tarih <= self.d)):
                anahtar = (int(hid), tur)
                if anahtar not in isaret:
                    isaret[anahtar] = FinansService.defter_isareti(
                        tur, int(hid), evo_yonlu=int(hid) in evo
                    )
                bak[int(hid)] = bak.get(int(hid), SIFIR) + _d(tutar) * isaret[anahtar]
            self._bakiye = {k: _q2(v) for k, v in bak.items()}
        return self._bakiye


def hesap_sinifi(h) -> str:
    """KASA | POS | BANKA | KMH | YATIRIM | BORC_HESABI | MUTABAKAT."""
    from database.kmh_ay_sonu_plan_service import kmh_nitelikli

    tur = (h.hesap_turu or "").upper()
    alt = (h.alt_hesap_turu or "").upper()
    if tur == "KASA":
        return "KASA"
    if alt == "POS" or (tur.startswith("KRED") and not alt):
        return "POS"
    if alt in ("KREDI_KARTI", "KREDILER"):
        return "BORC_HESABI"
    if alt == "YATIRIM" or alt.startswith("VADELI"):
        return "YATIRIM"
    if kmh_nitelikli(h):
        return "KMH"
    if tur == "MUTABAKAT" or alt == "MUTABAKAT":
        return "MUTABAKAT"
    return "BANKA"


def _hesap_yontemi(h) -> str | None:
    sinif = hesap_sinifi(h)
    alt = (getattr(h, "alt_hesap_turu", None) or "").upper()
    if alt == "KREDI_KARTI":
        return KART
    return {"KASA": NAKIT, "POS": KART, "BANKA": HAVALE, "KMH": HAVALE}.get(sinif)


def _hesap_adindan_yontem(b: _Baglam, ad: str | None) -> str | None:
    metin = (ad or "").strip()
    if not metin:
        return None
    h = b.hesap_adi_haritasi().get(metin.casefold())
    if h is not None:
        ym = _hesap_yontemi(h)
        if ym:
            return ym
    ust = metin.upper().replace("İ", "I")
    if "POS" in ust or "KART" in ust:
        return KART
    if "KASA" in ust or "NAKIT" in ust:
        return NAKIT
    if any(k in ust for k in ("KMH", "MEVDUAT", "BANKA", "HAVALE", "EFT", "A.S")):
        return HAVALE
    return None


def _satis_etiket_hesap(h) -> str | None:
    return {NAKIT: SATIS_NAKIT, HAVALE: SATIS_HAVALE, KART: SATIS_KART}.get(_hesap_yontemi(h) or "")


def _satis_etiket_metin(metin: str | None) -> str | None:
    u = (metin or "").upper().replace("İ", "I").replace("ı", "I")
    if "KART" in u or "POS" in u:
        return SATIS_KART
    if "HAVALE" in u or "EFT" in u or "MEVDUAT" in u:
        return SATIS_HAVALE
    if "NAKIT" in u or "KASA" in u:
        return SATIS_NAKIT
    return None


def satis_yontem_metni(kapanan, acik, kaynaklar: list[dict]) -> str:
    """Kapanan tutarla aynı kapsamdaki geçerli payların yöntemini birleştirir.

    ``kaynaklar``: ``{"etiket", "tutar", "aile"}``. aile ``tahsilat`` veya ``kapatma``.
    Kapanan sıfırsa açık hesaptır. Kaynaklar kapananı tutmuyorsa yöntem uydurulmaz.
    """
    kapanan_d = _q2(kapanan)
    acik_d = _q2(acik)
    if kapanan_d <= TOLERANS:
        return SATIS_ACIK
    tahsil = [k for k in kaynaklar if k.get("aile") == "tahsilat" and _d(k.get("tutar")) > TOLERANS]
    kap = [k for k in kaynaklar if k.get("aile") == "kapatma" and _d(k.get("tutar")) > TOLERANS]
    ts = _q2(sum((_d(k["tutar"]) for k in tahsil), SIFIR))
    ks = _q2(sum((_d(k["tutar"]) for k in kap), SIFIR))

    def etiketler(liste) -> list[str]:
        gorulen = []
        for k in liste:
            ad = (k.get("etiket") or "").strip()
            if ad and ad not in gorulen:
                gorulen.append(ad)
        sira = {ad: i for i, ad in enumerate(_SATIS_YONTEM_SIRA)}
        gorulen.sort(key=lambda ad: (sira.get(ad, 50), ad))
        return gorulen

    if abs(ts - kapanan_d) <= TOLERANS and ks <= TOLERANS:
        sec = etiketler(tahsil)
    elif abs(ks - kapanan_d) <= TOLERANS and ts <= TOLERANS:
        sec = etiketler(kap)
    elif ts > TOLERANS and ks > TOLERANS and abs(ts + ks - kapanan_d) <= TOLERANS:
        sec = etiketler(tahsil + kap)
    else:
        sec = [SATIS_DOGRULANAMADI]
    if not sec:
        sec = [SATIS_DOGRULANAMADI]
    if acik_d > TOLERANS and SATIS_ACIK not in sec:
        sec.append(SATIS_ACIK)
    return " + ".join(sec)


def _satis_odeme_kaynaklari(session, faturalar) -> dict[tuple[int, str], list[dict]]:
    """Fatura kimliği ve kaynak hareketiyle tahsilat / kapatma payı. Yazmaz.

    Peşin cari adı ödeme kanıtı sayılmaz. İptal pay ve komisyon satırı alınmaz.
    Aynı makbuzun kapatma kaydı ikinci kez eklenmez.
    """
    from database.models.cari import CariKapatma, SatisHareketi
    from database.models.finans import (
        FinansHareketi,
        FinansHesabi,
        KasaMakbuzu,
        PosValorKaydi,
        SatisFaturaMakbuzBagi,
    )
    from database.models.satis_faturasi import SatisFaturasiTahsilati

    belge = {}
    for f in faturalar:
        no = (f.fatura_no or "").strip()
        if f.cari_id is None or not no:
            continue
        belge[(int(f.cari_id), no)] = f
    if not belge:
        return {}
    nolar = list({no for _cid, no in belge})
    fid = {int(f.id): (int(f.cari_id), (f.fatura_no or "").strip()) for f in belge.values()}

    sh_hedef: dict[int, tuple[int, str]] = {}
    for hid, cid, bn in session.execute(
        select(SatisHareketi.id, SatisHareketi.cari_id, SatisHareketi.belge_no).where(
            SatisHareketi.belge_no.in_(nolar)
        )
    ).all():
        anahtar = (int(cid), (bn or "").strip())
        if anahtar in belge:
            sh_hedef[int(hid)] = anahtar

    finans: dict[str, list] = defaultdict(list)
    if nolar:
        for h, hesap in session.execute(
            select(FinansHareketi, FinansHesabi)
            .join(FinansHesabi, FinansHesabi.id == FinansHareketi.hesap_id)
            .where(
                FinansHareketi.belge_no.in_(nolar + [""]),
                FinansHareketi.hareket_turu.in_(("FATURA TAHSİLATI", "POS TAHSİLAT")),
            )
        ).all():
            finans[(h.belge_no or "").strip()].append((h, hesap))

    valor = set()
    for bn, cid, brut, durum in session.execute(
        select(
            PosValorKaydi.belge_no,
            PosValorKaydi.cari_id,
            PosValorKaydi.brut_tutar,
            PosValorKaydi.durum,
        ).where(PosValorKaydi.belge_no.in_(nolar or [""]))
    ).all():
        if (durum or "").upper() == "IPTAL":
            continue
        valor.add(((bn or "").strip(), int(cid) if cid is not None else None, _q2(brut)))

    sonuc: dict[tuple[int, str], list[dict]] = defaultdict(list)
    kullanilan_belge: dict[tuple[int, str], set[str]] = defaultdict(set)

    for th in session.scalars(
        select(SatisFaturasiTahsilati).where(SatisFaturasiTahsilati.fatura_id.in_(list(fid) or [0]))
    ).all():
        anahtar = fid.get(int(th.fatura_id))
        if anahtar is None:
            continue
        tutar = _q2(th.tutar)
        if tutar <= TOLERANS:
            continue
        no = anahtar[1]
        aday = None
        for h, hesap in finans.get(no, []):
            if abs(_q2(h.tutar) - tutar) > TOLERANS:
                continue
            etiket = _satis_etiket_hesap(hesap) or _satis_etiket_metin(th.odeme_sekli)
            if not etiket:
                continue
            if (h.hareket_turu or "") == "POS TAHSİLAT":
                if (no, anahtar[0], tutar) not in valor and (no, None, tutar) not in valor:
                    continue
            aday = (int(h.id), etiket)
            break
        if aday is None:
            continue
        sonuc[anahtar].append(
            {"etiket": aday[1], "tutar": tutar, "aile": "tahsilat", "kimlik": ("finans", aday[0])}
        )
        kullanilan_belge[anahtar].add(no)

    if sh_hedef:
        kapatmalar = list(
            session.scalars(
                select(CariKapatma).where(
                    CariKapatma.hedef_hareket_id.in_(list(sh_hedef)),
                    CariKapatma.iptal.is_(False),
                )
            ).all()
        )
    else:
        kapatmalar = []
    kaynak_nolar = list({(k.kaynak_belge_no or "").strip() for k in kapatmalar if k.kaynak_belge_no})
    kaynak_finans: dict[str, list] = defaultdict(list)
    if kaynak_nolar:
        for h, hesap in session.execute(
            select(FinansHareketi, FinansHesabi)
            .join(FinansHesabi, FinansHesabi.id == FinansHareketi.hesap_id)
            .where(
                FinansHareketi.belge_no.in_(kaynak_nolar),
                FinansHareketi.hareket_turu.in_(
                    ("TAHSİLAT MAKBUZU", "CARİ TAHSİLAT", "ALINAN HAVALE", "POS TAHSİLAT", "FATURA TAHSİLATI")
                ),
            )
        ).all():
            etiket = _satis_etiket_hesap(hesap)
            if etiket:
                kaynak_finans[(h.belge_no or "").strip()].append(etiket)
    # Etiket gerçek kaynaktan türer: kaynak belge bir satış iade faturasıysa
    # (teknik kapatma AVANS / IADE / FATURA_MAHSUP olsa da) «İade mahsubu / Ürün değişimi».
    satis_iade_nolari: set[str] = set()
    if kaynak_nolar:
        from database.models.satis_iade_faturasi import SatisIadeFaturasi

        satis_iade_nolari = {
            (n or "").strip()
            for n in session.scalars(
                select(SatisIadeFaturasi.iade_no).where(SatisIadeFaturasi.iade_no.in_(kaynak_nolar))
            ).all()
        }
    for k in kapatmalar:
        anahtar = sh_hedef.get(int(k.hedef_hareket_id))
        if anahtar is None:
            continue
        kaynak_no = (k.kaynak_belge_no or "").strip()
        if kaynak_no and kaynak_no == anahtar[1]:
            continue
        if kaynak_no and kaynak_no in kullanilan_belge[anahtar]:
            continue
        tutar = _q2(k.tutar)
        if tutar <= TOLERANS:
            continue
        tur = (k.kaynak_tur or "").upper()
        kaynak_etiketler = list(dict.fromkeys(kaynak_finans.get(kaynak_no, [])))
        kaynak_ym = kaynak_etiketler[0] if len(kaynak_etiketler) == 1 else None
        if kaynak_no in satis_iade_nolari and tur in ("AVANS", "IADE", "FATURA_MAHSUP"):
            etiket = SATIS_IADE_PAY
        elif tur == "AVANS":
            etiket = f"Avans ({kaynak_ym})" if kaynak_ym else SATIS_AVANS
        elif tur == "VIRMAN":
            etiket = SATIS_VIRMAN
        elif tur == "IADE":
            etiket = SATIS_IADE_PAY
        elif tur == "DEVIR":
            etiket = "Devir"
        elif tur in ("FATURA_MAHSUP", "GELIR_KAPAMA", "GIDER", "KK_CEKIMI"):
            etiket = SATIS_MAHSUP
        elif tur in ("TAHSILAT", "ODEME"):
            etiket = kaynak_ym or ""
        else:
            etiket = ""
        sonuc[anahtar].append(
            {"etiket": etiket, "tutar": tutar, "aile": "kapatma", "kimlik": ("kapatma", int(k.id))}
        )
        if kaynak_no:
            kullanilan_belge[anahtar].add(kaynak_no)

    for bag, makbuz, hesap in session.execute(
        select(SatisFaturaMakbuzBagi, KasaMakbuzu, FinansHesabi)
        .join(KasaMakbuzu, KasaMakbuzu.id == SatisFaturaMakbuzBagi.makbuz_id)
        .join(FinansHesabi, FinansHesabi.id == KasaMakbuzu.finans_hesap_id)
        .where(SatisFaturaMakbuzBagi.fatura_id.in_(list(fid) or [0]))
    ).all():
        if (makbuz.durum or "").upper() == "IPTAL":
            continue
        anahtar = fid.get(int(bag.fatura_id))
        if anahtar is None:
            continue
        kaynak_no = (makbuz.belge_no or "").strip()
        if kaynak_no and kaynak_no in kullanilan_belge[anahtar]:
            continue
        tutar = _q2(bag.fatura_kapanan)
        if tutar <= TOLERANS:
            continue
        etiket = _satis_etiket_hesap(hesap)
        if not etiket:
            continue
        sonuc[anahtar].append(
            {"etiket": etiket, "tutar": tutar, "aile": "tahsilat", "kimlik": ("makbuz", int(makbuz.id))}
        )
    return sonuc


# ----------------------------------------------------------------------------- satış
def satis_bolumu(b: _Baglam) -> dict:
    if b._satis_bolumu is not None:
        return b._satis_bolumu

    from database.belge_kdv import EKSIK as KDV_EKSIK
    from database.belge_kdv import belge_kdv, satis_faturasi_kdv
    from database.models.cari import CariIslem, SatisHareketi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi
    from database.satis_faturasi_service import SatisFaturasiService
    from database.satis_iade_faturasi_service import SatisIadeFaturasiService

    dn = donemler(b.d)
    bas, bit = dn["onceki_ay"][0], b.d
    uyarilar: list[str] = []
    haric = defaultdict(int)
    kalemler: list[dict] = []

    # Satırları peşinen yükleme — cari/başlık tutarı olan belgelerde gerekmez.
    faturalar = b.s.scalars(
        select(SatisFaturasi)
        .where(SatisFaturasi.fatura_tarihi >= bas, SatisFaturasi.fatura_tarihi <= bit)
    ).all()
    odeme_kaynaklari = _satis_odeme_kaynaklari(b.s, faturalar)
    # Cari tutar + açık kalan — aynı belge_no için birden fazla SH olabilir; SON satır
    # üzerine yazmak (örn. 3560 ardından 0) net satışı sıfırlayıp KDV hariç başlığı
    # bırakıyordu. Topla.
    kayitli: dict[str, Decimal] = defaultdict(lambda: SIFIR)
    acik_map: dict[tuple[int, str], Decimal] = defaultdict(lambda: SIFIR)
    sh_adet: dict[str, int] = defaultdict(int)
    for cid, bn, t, kalan in b.s.execute(
        select(
            SatisHareketi.cari_id,
            SatisHareketi.belge_no,
            SatisHareketi.satis_tutari,
            SatisHareketi.kalan_acik_tutar,
        ).where(SatisHareketi.satis_tarihi >= bas, SatisHareketi.satis_tarihi <= bit)
    ).all():
        bn_s = (bn or "").strip()
        if not bn_s:
            continue
        kayitli[bn_s] += _d(t)
        sh_adet[bn_s] += 1
        if cid is not None:
            acik_map[(int(cid), bn_s)] += _d(kalan)
    satir_yuklu = False

    def _kdv_haric_satis(f, tutar: Decimal, fon: Decimal) -> Decimal | None:
        """KDV hariç — seçilen KDV dahil ``tutar`` ile aynı belgeden; tutarsız matrahı körleme kullanma."""
        if tutar == 0:
            return SIFIR
        tl_baslik = _q2(_d(getattr(f, "tl_genel_toplam", 0)))
        tl_matrah = _d(getattr(f, "tl_matrah", 0))
        tl_kdv = _d(getattr(f, "tl_kdv", 0))
        kdv_alan = getattr(f, "tl_kdv", None)
        if tl_baslik > 0 and abs(tutar - tl_baslik) <= TOLERANS:
            # Matrah + KDV ≈ genel → matrah güvenilir
            if tl_matrah > 0 and abs(tl_matrah + tl_kdv - tl_baslik) <= TOLERANS:
                return _q2(tl_matrah + fon)
            if kdv_alan is not None:
                # KDV=0 ama matrah ≠ genel (bozuk başlık): %0 kabulüyle hariç = tutar
                if tl_kdv == 0 and tl_matrah > 0 and abs(tl_matrah - tl_baslik) > TOLERANS:
                    return _q2(tutar + fon)
                return _q2(tl_baslik - tl_kdv + fon)
            if tl_matrah > 0:
                return _q2(min(tl_matrah, tl_baslik) + fon)
            return None
        # Cari toplamı başlıktan farklıysa oransal matrah / (genel−kdv)
        if tl_baslik > 0 and tl_matrah > 0 and abs(tl_matrah + tl_kdv - tl_baslik) <= TOLERANS:
            return _q2(tutar * (tl_matrah + fon) / tl_baslik)
        if tl_baslik > 0 and kdv_alan is not None:
            return _q2(tutar * (tl_baslik - tl_kdv) / tl_baslik)
        return None

    for f in faturalar:
        if getattr(f, "is_deleted", False):
            haric["silinmiş"] += 1
            continue
        if (f.durum or "") == "İPTAL":
            haric["iptal"] += 1
            continue
        if not f.onaylandi:
            haric["taslak"] += 1
            continue
        if b.sube_id is not None and f.sube_id != b.sube_id:
            if f.sube_id is None:
                haric["şubesi boş"] += 1
            continue
        pb = (f.para_birimi or "TRY").upper()
        aciklama = f"{pb} fatura — kayıtlı TL karşılığı (kur {_d(f.kur):f})" if pb != "TRY" else ""
        fatura_no = (f.fatura_no or "").strip()
        tl_baslik = _q2(_d(getattr(f, "tl_genel_toplam", 0)))
        fon = _d(getattr(f, "fon_ek_bedel_tutari", 0))
        # Cari SH toplamı (çoklu satır toplanmış) / başlık / satır
        if fatura_no in kayitli:
            tutar = _q2(kayitli[fatura_no])
            if tl_baslik > 0 and abs(tutar - tl_baslik) > TOLERANS:
                uyarilar.append(
                    f"{f.fatura_no}: başlık tutarı {_tl(tl_baslik)}, cari kaydı {_tl(tutar)}"
                    + (f" ({sh_adet[fatura_no]} SH satırı)." if sh_adet[fatura_no] > 1 else ".")
                )
        elif tl_baslik > 0:
            tutar = tl_baslik
        else:
            if not satir_yuklu:
                b.s.scalars(
                    select(SatisFaturasi)
                    .options(selectinload(SatisFaturasi.satirlar))
                    .where(SatisFaturasi.id.in_([int(x.id) for x in faturalar]))
                ).all()
                satir_yuklu = True
            tutar = _q2(SatisFaturasiService.net_toplam(f))
        kdv_haric = _kdv_haric_satis(f, tutar, fon)
        if kdv_haric is None and fatura_no not in kayitli and tl_baslik <= 0:
            if not satir_yuklu:
                b.s.scalars(
                    select(SatisFaturasi)
                    .options(selectinload(SatisFaturasi.satirlar))
                    .where(SatisFaturasi.id.in_([int(x.id) for x in faturalar]))
                ).all()
                satir_yuklu = True
            kdv = satis_faturasi_kdv(f)
            kdv_haric = None if kdv["durum"] == KDV_EKSIK else _q2(kdv["matrah"] + fon)
        elif kdv_haric is None and (fatura_no in kayitli or tl_baslik > 0):
            # Başlıkta ayrım yok / tutarsız; satır yüklemeden bilinmiyor sayma — 0 KDV varsayma
            kdv_haric = None
        cid = int(f.cari_id) if f.cari_id is not None else None
        if cid is not None and fatura_no and (cid, fatura_no) in acik_map:
            acik_kalan = min(tutar, max(SIFIR, _q2(acik_map[(cid, fatura_no)])))
        else:
            # SH yoksa (nadir) kalan = tutar; peşin SH kalanı 0 olur
            acik_kalan = tutar
        kapanan = _q2(max(SIFIR, tutar - acik_kalan))
        acik_kalan = _q2(acik_kalan)
        yontem = satis_yontem_metni(
            kapanan, acik_kalan, odeme_kaynaklari.get((cid, fatura_no), []) if cid else []
        )
        kalemler.append(_kalem(
            "Satış faturası",
            tutar,
            belge_no=f.fatura_no,
            tarih=f.fatura_tarihi,
            cari=b.cari_adi(f.cari_id),
            aciklama=aciklama,
            tur="satis",
            belge_id=int(f.id),
            belge_turu="satis",
            cari_id=cid,
            kdv_haric=kdv_haric,
            gercek_borc=False,
            islem_saati=f.islem_saati,
            yontem=yontem,
            kapanan_tutar=kapanan,
            acik_kalan_tutar=acik_kalan,
        ))
    _belge_zaman_izi(b.s, "satis_faturalari", faturalar, kalemler, "satis")

    # Hizmet satış / hizmet iade faturaları giriş satış özetine katılmaz
    # (belge_turu=hizmet_gelir; GELIR ve GELIR_IADE birlikte dışlanır — iade ürün
    # satışından düşülmez). Kayıtlar silinmez; gelir tablosu / hizmet raporları ayrı.
    from database.models.hizmet_faturasi import HizmetFaturasi

    for hf in b.s.scalars(
        select(HizmetFaturasi).where(
            HizmetFaturasi.fatura_tarihi >= bas,
            HizmetFaturasi.fatura_tarihi <= bit,
            HizmetFaturasi.fatura_turu.in_(("GELIR", "GELIR_IADE")),
        )
    ).all():
        if (hf.durum or "") == "İPTAL":
            haric["iptal hizmet"] += 1
            continue
        haric["hizmet faturası (özet dışı)"] += 1

    iade_kayit = {(cid, tarih, bn): _d(a) for cid, tarih, bn, a in b.s.execute(
        select(CariIslem.cari_id, CariIslem.tarih, CariIslem.belge_no, func.sum(CariIslem.alacak)).where(
            CariIslem.islem_turu == "Satış İadesi", CariIslem.tarih >= bas, CariIslem.tarih <= bit)
        .group_by(CariIslem.cari_id, CariIslem.tarih, CariIslem.belge_no)).all()}
    iadeler = b.s.scalars(
        select(SatisIadeFaturasi).options(selectinload(SatisIadeFaturasi.satirlar))
        .where(SatisIadeFaturasi.iade_tarihi >= bas, SatisIadeFaturasi.iade_tarihi <= bit)).all()
    from database.olay_zaman_service import olay_zamanlari

    iade_zaman = olay_zamanlari(b.s, "satis_iade_faturalari", iadeler)
    for i in iadeler:
        if (i.durum or "") == "İPTAL" or getattr(i, "is_deleted", False):
            haric["iptal iade"] += 1
            continue
        if b.sube_id is not None and i.sube_id != b.sube_id:
            continue
        evo_iade = b.evo_rapor().iadeler.get(int(i.id))
        if evo_iade and not evo_iade["onay"]:
            haric["kaynakta onaysız/doğrulanamayan iade"] += 1
            if evo_iade["hata"]:
                uyarilar.append(f"{i.iade_no}: {evo_iade['hata']}; iade özete katılmadı.")
            continue
        hesap = _q2(SatisIadeFaturasiService.toplam(i.satirlar)["genel_toplam"]
                    + SatisIadeFaturasiService.ek_fon_bedeli_toplami(i))
        tutar = iade_kayit.get((i.cari_id, i.iade_tarihi, i.iade_no))
        if tutar is None and evo_iade:
            tutar = evo_iade["cari_tutar"]
        if tutar is None:
            tutar = hesap
            uyarilar.append(f"{i.iade_no}: iadenin cari kaydı yok; iade servis toplamı kullanıldı.")
        elif abs(_q2(tutar) - hesap) > TOLERANS:
            uyarilar.append(f"{i.iade_no}: iade toplamı {_tl(hesap)}, cari kaydı {_tl(tutar)} (kayıtlı tutar esas).")
        kdv = belge_kdv(i, SatisIadeFaturasiService.toplam)
        kdv_haric = None if kdv["durum"] == KDV_EKSIK else _q2(
            kdv["matrah"] + _d(getattr(i, "fon_ek_bedel_tutari", 0)))
        kalemler.append(_kalem(
            "Satış iadesi",
            -_d(tutar),
            belge_no=i.iade_no,
            tarih=i.iade_tarihi,
            cari=b.cari_adi(i.cari_id),
            tur="iade",
            belge_id=int(i.id),
            belge_turu="iade",
            kdv_haric=None if kdv_haric is None else -kdv_haric,
            gercek_borc=False,
            # Yalnız belgenin işlem saati; oluşturma anı kayıt saatidir.
            islem_saati=getattr(i, "islem_saati", None),
            zaman_bilgisi=iade_zaman.get(int(i.id)),
        ))

    def say(aralik):
        sec = [x for x in kalemler if _icinde(x["tarih"], aralik)]
        sat = [x for x in sec if x["tur"] == "satis"]
        ida = [x for x in sec if x["tur"] == "iade"]
        kdv_bilinmeyen = sum(1 for x in sec if x["kdv_haric"] is None)
        # Net KDV = (satış dahil − satış hariç) − (iade dahil − iade hariç); bilinmeyen hariç
        net_kdv = SIFIR
        for x in sec:
            kh = x.get("kdv_haric")
            if kh is None:
                continue
            net_kdv += _d(x["tutar"]) - _d(kh)
        return {
            "belge_adedi": len(sat), "satis_tutari": _q2(sum((x["tutar"] for x in sat), SIFIR)),
            "iade_adedi": len(ida), "iade_tutari": _q2(-sum((x["tutar"] for x in ida), SIFIR)),
            "net": _q2(sum((x["tutar"] for x in sec), SIFIR)),
            "kdv_haric_net": _q2(sum((x["kdv_haric"] for x in sec if x["kdv_haric"] is not None), SIFIR)),
            "net_kdv": _q2(net_kdv),
            "kdv_bilinmeyen": kdv_bilinmeyen,
        }

    satirlar = {}
    for ad, simdi, onceki in (("bugun", "bugun", "onceki_gun"), ("ay", "ay", "onceki_ay")):
        o, p = say(dn[simdi]), say(dn[onceki])
        yuzde, mesaj = yuzde_degisim(o["net"], p["net"])
        satirlar[ad] = {**o, "onceki_net": p["net"], "fark": _q2(o["net"] - p["net"]), "yuzde": yuzde,
                        "yuzde_mesaj": mesaj, "aralik": dn[simdi], "onceki_aralik": dn[onceki],
                        "onceki": p}
    notlar = [
        "Hizmet faturaları hariç.",
        f"Karşılaştırma: {dn['bugun'][0]:%d.%m.%Y} ↔ {dn['onceki_gun'][0]:%d.%m.%Y}; "
        f"{dn['ay'][0]:%d.%m.%Y}–{dn['ay'][1]:%d.%m.%Y} ↔ {dn['onceki_ay'][0]:%d.%m.%Y}–{dn['onceki_ay'][1]:%d.%m.%Y}.",
        "Net satış = satış − iade (KDV dahil, indirim sonrası). "
        "KDV hariç net = aynı belgelerin KDV hariç tutarları − iade KDV hariç. "
        "Net KDV = net − KDV hariç net. İade kendi tarihinde düşülür. "
        "Hizmet satış/iade belgeleri bu özete dahil edilmez.",
    ]
    if haric:
        notlar.append("Kapsam dışı: " + ", ".join(f"{v} {k}" for k, v in sorted(haric.items())) + " belge.")
    if b.sube_id is not None and haric.get("şubesi boş"):
        uyarilar.append(f"Şubesi boş {haric['şubesi boş']} satış belgesi seçili şubeye dahil edilmedi.")
    if any(satirlar[a]["kdv_bilinmeyen"] for a in satirlar):
        notlar.append("KDV'si belirlenemeyen belgeler KDV hariç net ciroya katılmadı (Bilinen tutarlar).")
    durum = HAZIR if kalemler else BOS
    sonuc = _bolum(durum, satirlar=satirlar, kalemler=kalemler, uyarilar=uyarilar, notlar=notlar,
                   gun_devam=b.d == b.bugun)
    b._satis_bolumu = sonuc
    return sonuc


_UG_NEDEN_ETIKET = {
    "KART_YOK": "Belge satırındaki ürün kodu stok kartında bulunamadı",
    "GRUP_KAYDI_YOK": "Kartın grup kimliği stok grupları tablosunda yok",
    "GRUP_SEVIYE": "Kartın ana grubu ana grup seviyesinde değil",
    "GRUP_ZINCIR": "Kartın ana/tali/alt grup zinciri tutarsız",
    "BELGE_SATIRI_YOK": "Belgenin ürün satırı bulunamadı",
}


class _UrunGrupDagitimi:
    """Ürün grubu özeti ve ürün ayrıntısının ORTAK dağıtımı (tek hesap kaynağı).

    Her onaylı satış / geçerli iade belgesi, ürün satırlarına KDV dahil satır tutarı ağırlığıyla
    dağıtılır (kalan kuruş en büyük satıra). Her satır yalnız bir kez ve yalnız bir sınıfa düşer:
    ``grup`` (tutarlı grup zinciri; pasif gruplar dahil), ``grupsuz`` (kartta grup yok),
    ``belirsiz`` (kart / grup bağlantısı çözülemedi — nedeni kayıtlı) veya ``demirbas``.
    Özet ile ayrıntı farklı sınıflama yapamaz; fark kapatmak için yapay satır üretilmez.
    """

    def __init__(self, b: _Baglam, satis: dict, bas: date, bit: date):
        from database.donen_sermaye_service import demirbas_grup_idleri, demirbas_mi
        from database.models.satis_faturasi import SatisFaturasiSatiri
        from database.models.satis_iade_faturasi import SatisIadeFaturasiSatiri
        from database.models.stok import StokGrubu, StokKarti
        from database.stok_grup_service import SEVIYE_ALT, SEVIYE_ANA, SEVIYE_TALI

        self.b = b
        self.bas, self.bit = bas, bit
        self._demirbas_mi = demirbas_mi
        self._SEV = (SEVIYE_ANA, SEVIYE_TALI, SEVIYE_ALT)
        self.gruplar = list(b.s.scalars(select(StokGrubu).order_by(StokGrubu.sira_no, StokGrubu.ad)).all())
        self.grup_by_id = {int(g.id): g for g in self.gruplar}
        self.gruplar_meta = {
            int(g.id): {"kod": g.kod or "", "ad": g.ad or "", "parent_id": g.parent_id} for g in self.gruplar
        }
        self.isaretli = demirbas_grup_idleri(b.s)
        self.by_parent: dict[int | None, list[Any]] = defaultdict(list)
        for g in self.gruplar:
            self.by_parent[int(g.parent_id) if g.parent_id is not None else None].append(g)

        self.belgeler = [
            x for x in satis.get("kalemler", [])
            if x.get("belge_turu") in ("satis", "iade") and _icinde(x.get("tarih"), (bas, bit))
        ]
        satis_idler = sorted({int(x["belge_id"]) for x in self.belgeler if x["belge_turu"] == "satis"})
        iade_idler = sorted({int(x["belge_id"]) for x in self.belgeler if x["belge_turu"] == "iade"})
        satis_satirlari = list(b.s.scalars(
            select(SatisFaturasiSatiri).where(SatisFaturasiSatiri.fatura_id.in_(satis_idler or [-1]))
            .order_by(SatisFaturasiSatiri.fatura_id, SatisFaturasiSatiri.id)).all())
        iade_satirlari = list(b.s.scalars(
            select(SatisIadeFaturasiSatiri).where(SatisIadeFaturasiSatiri.iade_id.in_(iade_idler or [-1]))
            .order_by(SatisIadeFaturasiSatiri.iade_id, SatisIadeFaturasiSatiri.id)).all())
        kodlar = sorted({
            (s.urun_kodu or "").strip() for s in [*satis_satirlari, *iade_satirlari] if (s.urun_kodu or "").strip()
        })
        self.stoklar = {
            (k.stok_kodu or "").strip(): k
            for k in b.s.scalars(select(StokKarti).where(StokKarti.stok_kodu.in_(kodlar or [""]))).all()
        }
        self._satir_by_belge: dict[tuple[str, int], list[Any]] = defaultdict(list)
        for s in satis_satirlari:
            self._satir_by_belge[("satis", int(s.fatura_id))].append(s)
        for s in iade_satirlari:
            self._satir_by_belge[("iade", int(s.iade_id))].append(s)
        self._fifo_onbellek: list[dict] | None = None
        self.fifo_uyari: str | None = None
        self.kalemler = self._belge_dagitimi()

    # —— demirbaş / grup yardımcıları ——
    @staticmethod
    def _ad_demirbas_mi(ad: str | None) -> bool:
        from database.turkce_normalize import turkce_normalize

        n = turkce_normalize((ad or "").strip())
        return n in {"demirbas", "demirbaslar"} or n.startswith("demirbas ")

    def demirbas_agacinda(self, gid: int | None) -> bool:
        if gid is None:
            return False
        cur = int(gid)
        gorulen: set[int] = set()
        while cur not in gorulen:
            if cur in self.isaretli:
                return True
            g = self.grup_by_id.get(cur)
            if g is not None and self._ad_demirbas_mi(g.ad or ""):
                return True
            gorulen.add(cur)
            if g is None or g.parent_id is None:
                break
            cur = int(g.parent_id)
        return False

    def yol_idleri(self, gid: int) -> list[int]:
        """Yapraktan köke grup kimlikleri (döngü korumalı)."""
        sonuc: list[int] = []
        cur = self.grup_by_id.get(int(gid))
        while cur is not None and int(cur.id) not in sonuc:
            sonuc.append(int(cur.id))
            cur = self.grup_by_id.get(int(cur.parent_id)) if cur.parent_id is not None else None
        return sonuc

    def yol_adi(self, gid: int) -> str:
        return " > ".join(self.grup_by_id[i].ad or "" for i in reversed(self.yol_idleri(gid)))

    def agacta_mi(self, leaf_gid: int | None, hedef_gid: int | None) -> bool:
        if leaf_gid is None or hedef_gid is None:
            return False
        return int(hedef_gid) in self.yol_idleri(int(leaf_gid))

    # —— sınıflama (özet, ayrıntı ve FIFO için tek kaynak) ——
    def kart_siniflandir(self, stok) -> dict:
        SEVIYE_ANA, SEVIYE_TALI, SEVIYE_ALT = self._SEV
        if stok is None:
            return {"tur": "belirsiz", "gid": None, "neden": "KART_YOK",
                    "aciklama": _UG_NEDEN_ETIKET["KART_YOK"], "grup": ""}
        kart = {
            "ana_grup_id": stok.ana_grup_id,
            "tali_grup_id": stok.tali_grup_id,
            "alt_grup_id": stok.alt_grup_id,
            "kart_turu": getattr(stok, "kart_turu", None),
            "muhasebe_stok_kodu": getattr(stok, "muhasebe_stok_kodu", None),
            "muhasebe_maliyet_kodu": getattr(stok, "muhasebe_maliyet_kodu", None),
        }
        if self._demirbas_mi(kart, self.gruplar_meta, self.isaretli):
            return {"tur": "demirbas", "gid": None, "neden": "", "aciklama": "Demirbaş", "grup": ""}
        ana = int(stok.ana_grup_id) if stok.ana_grup_id else None
        tali = int(stok.tali_grup_id) if stok.tali_grup_id else None
        alt = int(stok.alt_grup_id) if stok.alt_grup_id else None
        if ana is None and tali is None and alt is None:
            return {"tur": "grupsuz", "gid": None, "neden": "GRUPSUZ",
                    "aciklama": "Kartta ana/tali/alt grup atanmamış", "grup": ""}

        def belirsiz(neden: str, detay: str) -> dict:
            return {"tur": "belirsiz", "gid": None, "neden": neden,
                    "aciklama": f"{_UG_NEDEN_ETIKET[neden]} ({detay})", "grup": ""}

        ga, gt, gl = self.grup_by_id.get(ana), self.grup_by_id.get(tali), self.grup_by_id.get(alt)
        for etiket, gid, kayit in (("ana", ana, ga), ("tali", tali, gt), ("alt", alt, gl)):
            if gid is not None and kayit is None:
                return belirsiz("GRUP_KAYDI_YOK", f"{etiket}_grup_id={gid}")
        if ga is None or int(ga.seviye) != SEVIYE_ANA or ga.parent_id is not None:
            return belirsiz("GRUP_SEVIYE", f"ana_grup_id={ana}")
        if tali is not None and not (
            gt is not None and int(gt.seviye) == SEVIYE_TALI and int(gt.parent_id or 0) == ana
        ):
            return belirsiz("GRUP_ZINCIR", f"tali {tali} ana {ana} altında değil")
        if alt is not None and not (
            tali is not None and gl is not None and int(gl.seviye) == SEVIYE_ALT and int(gl.parent_id or 0) == tali
        ):
            return belirsiz("GRUP_ZINCIR", f"alt {alt} tali {tali} altında değil")
        leaf = alt or tali or ana
        if self.demirbas_agacinda(leaf):
            return {"tur": "demirbas", "gid": None, "neden": "", "aciklama": "Demirbaş", "grup": ""}
        pasif = [self.grup_by_id[i].ad or "" for i in self.yol_idleri(leaf) if not self.grup_by_id[i].aktif]
        aciklama = self.yol_adi(leaf) + (f" — pasif grup: {', '.join(pasif)}" if pasif else "")
        return {"tur": "grup", "gid": leaf, "neden": "PASIF_GRUP" if pasif else "", "aciklama": aciklama,
                "grup": self.yol_adi(leaf)}

    # —— belge → satır dağıtımı ——
    def _satir_tutari(self, satir, belge_tur: str) -> Decimal:
        from database.satis_faturasi_service import SatisFaturasiService
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        if belge_tur == "satis":
            return _q2(SatisFaturasiService.toplam([satir])["genel_toplam"])
        return _q2(SatisIadeFaturasiService.toplam([satir])["genel_toplam"])

    def _dagit(self, hedef: Decimal, satirlar: list[Any], belge_tur: str) -> list[tuple[Any | None, Decimal]]:
        hedef = _q2(hedef)
        if not satirlar:
            return [(None, hedef)] if hedef else []
        agirliklar = [max(SIFIR, self._satir_tutari(s, belge_tur)) for s in satirlar]
        toplam = sum(agirliklar, SIFIR)
        if toplam == 0:
            return [(satirlar[0], hedef)] + [(s, SIFIR) for s in satirlar[1:]]
        paylar = [_q2(hedef * a / toplam) for a in agirliklar]
        fark = _q2(hedef - sum(paylar, SIFIR))
        if fark:
            # Eşit ağırlıkta küçük satır id'si; kuruş farkı belge bazında, her çalışmada aynı sonuç.
            hedef_i = min(range(len(satirlar)), key=lambda i: (-agirliklar[i], int(satirlar[i].id)))
            paylar[hedef_i] = _q2(paylar[hedef_i] + fark)
        return list(zip(satirlar, paylar))

    def _belge_dagitimi(self) -> list[dict]:
        sonuc: list[dict] = []
        for belge in self.belgeler:
            tur = belge["belge_turu"]
            satirlar = self._satir_by_belge.get((tur, int(belge["belge_id"])), [])
            for satir, pay in self._dagit(_d(belge["tutar"]), satirlar, tur):
                if satir is None:
                    sinif = {"tur": "belirsiz", "gid": None, "neden": "BELGE_SATIRI_YOK",
                             "aciklama": _UG_NEDEN_ETIKET["BELGE_SATIRI_YOK"], "grup": ""}
                else:
                    sinif = self.kart_siniflandir(self.stoklar.get((satir.urun_kodu or "").strip()))
                sonuc.append({
                    "belge_turu": tur,
                    "belge_id": int(belge["belge_id"]),
                    "belge_no": belge.get("belge_no") or "",
                    "tarih": belge.get("tarih"),
                    "satir": satir,
                    "pay": pay,
                    **sinif,
                })
        return sonuc

    # —— FIFO stok (rapor tarihi) ——
    def fifo_kalemleri(self) -> list[dict]:
        """Stok×depo FIFO katman değeri + aynı sınıflama. Yetki yoksa boş + ``fifo_uyari``."""
        if self._fifo_onbellek is not None:
            return self._fifo_onbellek
        from database.models.stok import Depo, StokKarti
        from database.stok_rapor_service import maliyet_gorunur
        from database.stok_service import StokService

        sonuc: list[dict] = []
        if not maliyet_gorunur():
            self.fifo_uyari = "Stok maliyetlerini görme yetkiniz yok; FIFO stok envanter değeri gösterilemedi."
            self._fifo_onbellek = sonuc
            return sonuc
        try:
            fifo_map = StokService.fifo_envanter_degerleri(self.b.s, self.b.d)
        except PermissionError as hata:
            self.fifo_uyari = f"FIFO stok değeri hesaplanamadı: {hata}"
            self._fifo_onbellek = sonuc
            return sonuc
        stok_idler = {int(sid) for (sid, _did) in fifo_map}
        kartlar = {
            int(k.id): k for k in self.b.s.scalars(select(StokKarti).where(StokKarti.id.in_(stok_idler or [-1]))).all()
        }
        depolar = {int(i): ad for i, ad in self.b.s.execute(select(Depo.id, Depo.ad)).all()}
        for (sid, did), v in fifo_map.items():
            miktar = _d(v.get("miktar"))
            deger = _q2(v.get("deger"))
            if miktar <= 0 or deger == 0:
                continue
            kart = kartlar.get(int(sid))
            sinif = self.kart_siniflandir(kart)
            if sinif["tur"] == "demirbas":
                continue
            sonuc.append({
                "stok_id": int(sid),
                "depo_id": int(did),
                "depo": depolar.get(int(did), ""),
                "stok_kodu": getattr(kart, "stok_kodu", "") or "",
                "stok_adi": getattr(kart, "stok_adi", "") or "",
                "birim": getattr(kart, "birim", "") or "",
                "miktar": miktar,
                "deger": deger,
                "birim_maliyet": _q2(deger / miktar) if miktar else SIFIR,
                **sinif,
            })
        sonuc.sort(key=lambda x: (x["stok_adi"].casefold(), x["depo"], x["stok_kodu"]))
        self._fifo_onbellek = sonuc
        return sonuc


def urun_grubu_satis_bolumu(b: _Baglam, *, parent_id: int | None = None) -> dict:
    """Ürün grubu bazında günlük/aylık net satış + FIFO stok envanter değeri.

    Satış özetiyle aynı belge kapsamını kullanır. Belge neti, ürün satırlarının KDV dahil
    tutarlarına oransal dağıtılır. Demirbaş (işaretli grup / kart türü / muhasebe sınıfı 2)
    ticari emtia olmadığı için listeden ve panel toplamlarından çıkarılır; FIFO değeri
    ``StokService.fifo_envanter_degerleri`` ile rapor tarihi itibarıyladır.

    Gruplar gerçek stok kartı grup kayıtlarına göre gösterilir; PASİF bir grup altındaki satışlar
    kaybolmaz / Belirsiz'e taşınmaz, grup «(pasif)» etiketiyle ayrı satır olur. Belirsiz yalnız
    çözülemeyen kart/grup bağlantılarıdır (nedenleri notlarda). Özet-ayrıntı farkı hiçbir satıra
    sessizce eklenmez; varsa ``aciklanamayan_fark`` alanında ve uyarıda ayrıca gösterilir.
    """
    from database.models.stok import StokKarti
    from database.stok_grup_service import SEVIYE_ANA

    satis = satis_bolumu(b)
    if satis.get("durum") not in (HAZIR, BOS):
        return _bolum(
            HATA,
            satirlar=[],
            yol=[],
            parent_id=parent_id,
            genel={"gunluk": SIFIR, "aylik": SIFIR, "fifo_stok": SIFIR},
            secili_toplam=None,
            mesaj="Satış özeti hesaplanamadığı için ürün grupları hazırlanamadı.",
        )

    satis_genel = {
        "gunluk": _q2(satis["satirlar"]["bugun"]["net"]),
        "aylik": _q2(satis["satirlar"]["ay"]["net"]),
    }
    ay_bas = donemler(b.d)["ay"][0]
    dag = _UrunGrupDagitimi(b, satis, ay_bas, b.d)
    grup_by_id = dag.grup_by_id

    parent = None
    if parent_id is not None:
        parent_id = int(parent_id)
        parent = grup_by_id.get(parent_id)
        if parent is None:
            raise ValueError("Ürün grubu bulunamadı.")
        if dag.demirbas_agacinda(parent_id):
            raise ValueError("Demirbaş grubu bu panelde gösterilmez.")

    def yeni() -> dict[str, Decimal]:
        return {"gunluk": SIFIR, "aylik": SIFIR, "fifo_stok": SIFIR}

    agac: dict[int, dict[str, Decimal]] = defaultdict(yeni)       # grup + tüm alt grupları
    dogrudan: dict[int, dict[str, Decimal]] = defaultdict(yeni)   # yaprak = bu grup
    ozel = {"grupsuz": yeni(), "belirsiz": yeni()}
    belirsiz_neden: dict[str, dict] = defaultdict(lambda: {**yeni(), "adet": 0})
    demirbas_satis = {"gunluk": SIFIR, "aylik": SIFIR}
    dagitilan = {"gunluk": SIFIR, "aylik": SIFIR}

    def yaz(k: dict, alan: str, tutar: Decimal) -> None:
        if k["tur"] == "grup":
            dogrudan[k["gid"]][alan] += tutar
            for g in dag.yol_idleri(k["gid"]):
                agac[g][alan] += tutar
        else:
            ozel[k["tur"]][alan] += tutar
            if k["tur"] == "belirsiz":
                belirsiz_neden[k["neden"]][alan] += tutar

    for k in dag.kalemler:
        gunluk_mu = k.get("tarih") == b.d
        if k["tur"] == "demirbas":
            demirbas_satis["aylik"] += k["pay"]
            if gunluk_mu:
                demirbas_satis["gunluk"] += k["pay"]
            continue
        yaz(k, "aylik", k["pay"])
        dagitilan["aylik"] += k["pay"]
        if gunluk_mu:
            yaz(k, "gunluk", k["pay"])
            dagitilan["gunluk"] += k["pay"]
        if k["tur"] == "belirsiz":
            belirsiz_neden[k["neden"]]["adet"] += 1
            belirsiz_neden[k["neden"]]["aciklama"] = _UG_NEDEN_ETIKET.get(k["neden"], k["neden"])

    genel = {
        "gunluk": _q2(satis_genel["gunluk"] - demirbas_satis["gunluk"]),
        "aylik": _q2(satis_genel["aylik"] - demirbas_satis["aylik"]),
        "fifo_stok": SIFIR,
    }

    uyarilar: list[str] = []
    fifo_genel = SIFIR
    for k in dag.fifo_kalemleri():
        fifo_genel += k["deger"]
        yaz(k, "fifo_stok", k["deger"])
    if dag.fifo_uyari:
        uyarilar.append(dag.fifo_uyari)
    genel["fifo_stok"] = _q2(fifo_genel)

    def deger(v: dict[str, Decimal]) -> dict[str, Decimal]:
        return {
            "gunluk_net": _q2(v["gunluk"]),
            "aylik_net": _q2(v["aylik"]),
            "fifo_stok": _q2(v["fifo_stok"]),
        }

    def sifir_mi(v: dict[str, Decimal]) -> bool:
        return not (_q2(v["gunluk"]) or _q2(v["aylik"]) or _q2(v["fifo_stok"]))

    from database.stok_grup_service import otomatik_kabuk_mu

    kartli_gruplar = {
        int(i) for i in b.s.scalars(
            select(StokKarti.ana_grup_id).where(StokKarti.ana_grup_id.is_not(None)).distinct()
        ).all()
    }

    def gosterilir(g) -> bool:
        """Aktif grup her zaman; pasif grup yalnız altında gerçek satış/FIFO değeri varsa.

        Kullanıcının sildiği, açılış dönüştürmesinin addan yeniden ürettiği boş kabuk (hiç kartı ve
        alt grubu yok) gösterilmez. Ölçüt tutar değildir: elle açılmış boş grup görünür kalır;
        üzerinde değer olan grup ise toplamlar satırlardan izlenebilsin diye hiçbir zaman gizlenmez.
        """
        gid = int(g.id)
        if dag.demirbas_agacinda(gid):
            return False
        if not sifir_mi(agac[gid]):
            return True
        if gid not in kartli_gruplar and not dag.by_parent.get(gid) and otomatik_kabuk_mu(g):
            return False
        return bool(g.aktif)

    def grup_satiri(g) -> dict:
        gid = int(g.id)
        ad = g.ad or ""
        return {
            "id": gid,
            "ad": ad if g.aktif else f"{ad} (pasif)",
            **deger(agac[gid]),
            "cocuk_var": any(gosterilir(c) for c in dag.by_parent.get(gid, [])),
            "tur": "grup",
            "pasif": not bool(g.aktif),
        }

    satirlar: list[dict] = []
    if parent_id is None:
        for g in dag.gruplar:
            if int(g.seviye) == SEVIYE_ANA and g.parent_id is None and gosterilir(g):
                satirlar.append(grup_satiri(g))
        for tur, ad in (("grupsuz", "Grupsuz"), ("belirsiz", "Belirsiz")):
            satirlar.append({
                "id": tur, "ad": ad, **deger(ozel[tur]), "cocuk_var": False, "tur": tur,
            })
        secili_toplam = None
        yol = []
    else:
        for g in dag.by_parent.get(parent_id, []):
            if gosterilir(g):
                satirlar.append(grup_satiri(g))
        satirlar.append({
            "id": f"dogrudan:{parent_id}",
            "ad": "Doğrudan bu gruba bağlı ürünler",
            **deger(dogrudan[parent_id]),
            "cocuk_var": False,
            "tur": "dogrudan",
        })
        secili_toplam = {
            "gunluk": _q2(sum((_d(x["gunluk_net"]) for x in satirlar), SIFIR)),
            "aylik": _q2(sum((_d(x["aylik_net"]) for x in satirlar), SIFIR)),
            "fifo_stok": _q2(sum((_d(x["fifo_stok"]) for x in satirlar), SIFIR)),
        }
        yol = [{"id": i, "ad": grup_by_id[i].ad or ""} for i in reversed(dag.yol_idleri(parent_id))]

    # Özet ↔ dağıtım kontrolü: fark gizlenmez, hiçbir satıra eklenmez.
    aciklanamayan = {
        alan: _q2(genel[alan] - dagitilan[alan]) for alan in ("gunluk", "aylik")
    }
    if parent_id is None:
        for alan in ("gunluk", "aylik"):
            if aciklanamayan[alan]:
                uyarilar.append(
                    f"AÇIKLANAMAYAN FARK ({alan}): net satış özeti {_tl(genel[alan])}, ürün dağıtımı "
                    f"{_tl(dagitilan[alan])} → {_tl(aciklanamayan[alan])}. Hiçbir satıra eklenmedi."
                )
    nedenler = []
    for neden, v in sorted(belirsiz_neden.items()):
        etiket = _UG_NEDEN_ETIKET.get(neden, neden)
        nedenler.append({
            "neden": neden,
            "aciklama": etiket,
            "gunluk": _q2(v["gunluk"]),
            "aylik": _q2(v["aylik"]),
            "fifo_stok": _q2(v["fifo_stok"]),
            "satir_adedi": int(v["adet"]),
        })

    notlar = [
        "Net satış = onaylı satış faturaları − satış iadeleri (KDV dahil, indirim sonrası).",
        "İade kendi belge tarihinde düşülür; hizmet faturaları ve ayrıca Hızlı Satış fişleri dahil edilmez.",
        "Belge neti ile ürün satırları farklıysa belge neti satırlara oransal dağıtılır.",
        "Gruplar stok kartındaki gerçek grup kayıtlarına göre gösterilir; pasif gruplar «(pasif)» etiketiyle ayrı satırdır.",
        "Belirsiz: kart/grup bağlantısı çözülemeyen belge satırları ve FIFO stokları (ayrıntıda nedeni görünür). "
        "Grupsuz: kartında grup atanmamış gerçek ürünler.",
        "Demirbaş grupları ve demirbaş ürünleri ticari emtia olmadığı için bu panelde yok.",
        f"FIFO stok = rapor tarihi ({b.d.strftime('%d.%m.%Y')}) itibarıyla açık FIFO katman değeri (demirbaş hariç).",
    ]
    for n in nedenler:
        parca = []
        if n["aylik"] or n["gunluk"]:
            parca.append(f"satış aylık {_tl(n['aylik'])} ({n['satir_adedi']} satır)")
        if n["fifo_stok"]:
            parca.append(f"FIFO {_tl(n['fifo_stok'])}")
        notlar.append(f"Belirsiz nedeni — {n['aciklama']}: " + ", ".join(parca))
    if any(demirbas_satis[a] for a in ("gunluk", "aylik")):
        notlar.insert(
            0,
            "GENEL TOPLAM = Satışlar net − demirbaş ürün satışları "
            f"(günlük {_tl(genel['gunluk'])}, aylık {_tl(genel['aylik'])}).",
        )
    durum = HAZIR if dag.belgeler or fifo_genel else BOS
    return _bolum(
        durum,
        satirlar=satirlar,
        yol=yol,
        parent_id=parent_id,
        genel=genel,
        secili_toplam=secili_toplam,
        satis_genel=satis_genel,
        demirbas_satis={k: _q2(v) for k, v in demirbas_satis.items()},
        aciklanamayan_fark=aciklanamayan,
        belirsiz_nedenleri=nedenler,
        notlar=notlar,
        uyarilar=uyarilar,
    )


def urun_grubu_urun_detayi(
    b: _Baglam,
    *,
    tur: str,
    hedef_id: int | str | None = None,
    donem: str = "gunluk",
    beklenen_net: Decimal | None = None,
    fifo_dahil: bool = False,
    beklenen_fifo: Decimal | None = None,
) -> dict:
    """Tıklanan grup tutarının ürün kırılımı — ``urun_grubu_satis_bolumu`` ile AYNI dağıtım.

    ``tur``: grup | dogrudan | grupsuz | belirsiz | genel
    ``donem``: gunluk | aylik
    ``fifo_dahil``: aynı kapsamın FIFO stok bileşenleri de (``fifo_kalemleri``) döner.

    Dönüş ayrıca: ``kaynak_satirlari`` (belge/satır kimlikleriyle), ``aciklanamayan_fark``
    (beklenen − ayrıntı toplamı; yapay ürün satırı eklenmez).
    """
    tur = (tur or "").strip().lower()
    donem = "gunluk" if (donem or "").strip().lower() == "gunluk" else "aylik"
    if tur not in ("grup", "dogrudan", "grupsuz", "belirsiz", "genel"):
        raise ValueError("Geçersiz ürün grubu kapsamı.")

    satis = satis_bolumu(b)
    if satis.get("durum") not in (HAZIR, BOS):
        return _bolum(
            HATA,
            urunler=[],
            net=SIFIR,
            beklenen=SIFIR,
            mesaj="Satış özeti hazır değil; ürün listesi açılamadı.",
            donem=donem,
            tur=tur,
            hedef_id=hedef_id,
        )

    genel = {
        "gunluk": _q2(satis["satirlar"]["bugun"]["net"]),
        "aylik": _q2(satis["satirlar"]["ay"]["net"]),
    }
    ay_bas = donemler(b.d)["ay"][0]
    bas, bit = (b.d, b.d) if donem == "gunluk" else (ay_bas, b.d)
    dag = _UrunGrupDagitimi(b, satis, bas, bit)
    grup_by_id = dag.grup_by_id

    hedef_gid: int | None = None
    if tur in ("grup", "dogrudan") and hedef_id is not None and str(hedef_id).isdigit():
        hedef_gid = int(hedef_id)
        if hedef_gid not in grup_by_id:
            raise ValueError("Ürün grubu bulunamadı.")
        if dag.demirbas_agacinda(hedef_gid):
            raise ValueError("Demirbaş grubu bu panelde gösterilmez.")

    def kapsamda_mi(k: dict) -> bool:
        if k["tur"] == "demirbas":
            return False
        if tur == "genel":
            return True
        if tur in ("grupsuz", "belirsiz"):
            return k["tur"] == tur
        if k["tur"] != "grup" or k["gid"] is None or hedef_gid is None:
            return False
        if tur == "dogrudan":
            return int(k["gid"]) == hedef_gid
        return dag.agacta_mi(k["gid"], hedef_gid)

    def grup_durumu(k: dict) -> str:
        if k["tur"] == "grup":
            return k["aciklama"]
        if k["tur"] == "grupsuz":
            return "Grupsuz — " + k["aciklama"]
        return "Belirsiz — " + k["aciklama"]

    urun_map: dict[tuple[str, str], dict] = {}
    kaynak_satirlari: list[dict] = []
    belgesiz_net = SIFIR
    belgesiz_belgeler: list[str] = []

    for k in dag.kalemler:
        if not kapsamda_mi(k):
            continue
        satir, pay = k["satir"], k["pay"]
        belge_etiket = "Satış faturası" if k["belge_turu"] == "satis" else "Satış iadesi"
        if satir is None:
            belgesiz_net = _q2(belgesiz_net + pay)
            if k["belge_no"] and k["belge_no"] not in belgesiz_belgeler:
                belgesiz_belgeler.append(k["belge_no"])
            kaynak_satirlari.append({
                "belge_turu": belge_etiket, "belge_no": k["belge_no"], "belge_id": k["belge_id"],
                "tarih": k["tarih"], "satir_id": None, "urun_kodu": "", "urun_adi": "(belge satırı yok)",
                "barkod": "", "miktar": SIFIR, "birim": "", "tutar": pay,
                "grup_durumu": grup_durumu(k), "neden": k["neden"],
            })
            continue
        kod = (satir.urun_kodu or "").strip() or "?"
        birim = (satir.birim or "").strip() or ""
        ad = (satir.urun_adi or "").strip() or kod
        barkod = (getattr(satir, "barkod", None) or "").strip()
        miktar = _d(getattr(satir, "miktar", 0))
        kayit = urun_map.get((kod, birim))
        if kayit is None:
            kayit = {
                "urun_kodu": kod, "urun_adi": ad, "birim": birim, "barkod": barkod,
                "satis_miktar": SIFIR, "iade_miktar": SIFIR,
                "satis_tutar": SIFIR, "iade_tutar": SIFIR, "net_tutar": SIFIR,
                "grup_durumu": grup_durumu(k), "belgeler": [], "satir_sayisi": 0,
            }
            urun_map[(kod, birim)] = kayit
        elif not kayit["barkod"] and barkod:
            kayit["barkod"] = barkod
        if k["belge_no"] and k["belge_no"] not in kayit["belgeler"]:
            kayit["belgeler"].append(k["belge_no"])
        kayit["satir_sayisi"] += 1
        if k["belge_turu"] == "iade":
            kayit["iade_miktar"] = _q2(kayit["iade_miktar"] + miktar)
            kayit["iade_tutar"] = _q2(kayit["iade_tutar"] + abs(pay))
        else:
            kayit["satis_miktar"] = _q2(kayit["satis_miktar"] + miktar)
            kayit["satis_tutar"] = _q2(kayit["satis_tutar"] + pay)
        kayit["net_tutar"] = _q2(kayit["net_tutar"] + pay)
        kaynak_satirlari.append({
            "belge_turu": belge_etiket, "belge_no": k["belge_no"], "belge_id": k["belge_id"],
            "tarih": k["tarih"], "satir_id": int(satir.id), "urun_kodu": kod, "urun_adi": ad,
            "barkod": barkod, "miktar": miktar if k["belge_turu"] == "satis" else -miktar,
            "birim": birim, "tutar": pay, "grup_durumu": grup_durumu(k), "neden": k["neden"],
        })

    urunler = sorted(
        urun_map.values(),
        key=lambda x: ((x["urun_adi"] or "").casefold(), x["urun_kodu"], x["birim"]),
    )
    for u in urunler:
        u["net_miktar"] = _q2(_d(u["satis_miktar"]) - _d(u["iade_miktar"]))
    if belgesiz_net:
        urunler.append({
            "urun_kodu": "",
            "urun_adi": "(Belge satırı yok — belge tutarı)",
            "birim": "", "barkod": "",
            "satis_miktar": SIFIR, "iade_miktar": SIFIR, "net_miktar": SIFIR,
            "satis_tutar": belgesiz_net if belgesiz_net > 0 else SIFIR,
            "iade_tutar": abs(belgesiz_net) if belgesiz_net < 0 else SIFIR,
            "net_tutar": belgesiz_net,
            "grup_durumu": "Belirsiz — " + _UG_NEDEN_ETIKET["BELGE_SATIRI_YOK"],
            "belgeler": belgesiz_belgeler, "satir_sayisi": 0,
        })

    net = _q2(sum((_d(u["net_tutar"]) for u in urunler), SIFIR))
    beklenen = _q2(beklenen_net) if beklenen_net is not None else (genel[donem] if tur == "genel" else net)
    uyarilar: list[str] = []
    fark = _q2(beklenen - net)
    if fark:
        # Gerçek ürün/belge toplamı ile beklenen özet farklıdır: yapay satır EKLENMEZ, fark ayrı gösterilir.
        uyarilar.append(
            f"AÇIKLANAMAYAN FARK: özet {_tl(beklenen)}, gerçek belge satırları toplamı {_tl(net)} → "
            f"{_tl(fark)}. Bu fark ürün satırı olarak gösterilmedi (veri anı değişmiş olabilir; "
            "paneli yenileyin)."
        )

    yol_ad = ""
    if tur == "grup" and hedef_gid is not None:
        yol_ad = grup_by_id[hedef_gid].ad or ""
    elif tur == "dogrudan" and hedef_gid is not None:
        yol_ad = f"Doğrudan — {grup_by_id[hedef_gid].ad or ''}"
    elif tur == "grupsuz":
        yol_ad = "Grupsuz"
    elif tur == "belirsiz":
        yol_ad = "Belirsiz"
    elif tur == "genel":
        yol_ad = "GENEL TOPLAM"

    notlar = [
        f"Dönem: {_tl_tarih(bas)}–{_tl_tarih(bit)}" if bas != bit else f"Gün: {_tl_tarih(bas)}",
        "Net satış = satış − iade (KDV dahil); özet paneliyle aynı belge kapsamı ve aynı dağıtım.",
    ]
    if not urunler and net == 0 and beklenen == 0:
        notlar.append("Seçili kapsamda satış/iade hareketi yok.")

    fifo_kalemleri: list[dict] = []
    fifo_toplam = SIFIR
    beklenen_f = _q2(beklenen_fifo) if beklenen_fifo is not None else None
    if fifo_dahil:
        for f in dag.fifo_kalemleri():
            if kapsamda_mi(f):
                fifo_kalemleri.append({**f, "grup_durumu": grup_durumu(f)})
                fifo_toplam += f["deger"]
        fifo_toplam = _q2(fifo_toplam)
        if dag.fifo_uyari:
            uyarilar.append(dag.fifo_uyari)
        if beklenen_f is not None and _q2(beklenen_f - fifo_toplam):
            uyarilar.append(
                f"AÇIKLANAMAYAN FIFO FARKI: özet {_tl(beklenen_f)}, stok bileşenleri toplamı {_tl(fifo_toplam)}."
            )
        notlar.append(
            f"FIFO stok {b.d.strftime('%d.%m.%Y')} itibarıyla; miktar × açık FIFO katman maliyeti (stok × depo)."
        )

    durum = HAZIR if urunler or net or beklenen or fifo_kalemleri else BOS
    return _bolum(
        durum,
        urunler=urunler,
        net=net,
        beklenen=beklenen,
        aciklanamayan_fark=fark,
        kaynak_satirlari=kaynak_satirlari,
        fifo_kalemleri=fifo_kalemleri,
        fifo_toplam=fifo_toplam,
        beklenen_fifo=beklenen_f,
        donem=donem,
        tur=tur,
        hedef_id=hedef_id,
        bas=bas,
        bit=bit,
        yol_ad=yol_ad,
        genel=genel,
        notlar=notlar,
        uyarilar=uyarilar,
    )


def _tl_tarih(d: date) -> str:
    return d.strftime("%d.%m.%Y")


# ----------------------------------------------------------------------------- tahsilat
def tahsilat_bolumu(b: _Baglam, net_satis: dict[str, Decimal] | None) -> dict:
    from database.models.cari import CariIslem
    from database.models.finans import CariVirmanMakbuzu, FinansHareketi, KasaMakbuzu
    from database.models.kk_cekimi import KkCekimi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_iade_faturasi import SatisIadeFaturasi

    dn = donemler(b.d)
    bas, bit = dn["onceki_ay"][0], b.d
    uyarilar: list[str] = []
    notlar: list[str] = []
    hesaplar = b.hesaplar()

    islemler = b.s.execute(
        select(CariIslem.belge_no, CariIslem.cari_id, CariIslem.tarih, CariIslem.islem_turu, CariIslem.borc,
               CariIslem.alacak, CariIslem.hesap_adi)
        .where(CariIslem.tarih >= bas, CariIslem.tarih <= bit)).all()
    tum_cari_belge = {bn for bn, *_ in islemler}
    evo = b.evo_rapor()
    hareketler = b.s.execute(
        select(FinansHareketi.id, FinansHareketi.belge_no, FinansHareketi.hesap_id, FinansHareketi.tarih,
               FinansHareketi.hareket_turu, FinansHareketi.tutar, FinansHareketi.sube_id, FinansHareketi.aciklama)
        .where(FinansHareketi.tarih >= bas, FinansHareketi.tarih <= bit,
               or_(FinansHareketi.hareket_turu.in_(TAHSILAT_FH + IADE_ODEME_FH),
                   FinansHareketi.id.in_(list(evo.finans) or [-1])))).all()
    fh_by = defaultdict(list)
    fh_mid: dict[str, list] = defaultdict(list)
    for h in hareketler:
        fh_by[h.belge_no].append(h)
        mid = _evo_mid_from_fh(h.belge_no, h.aciklama)
        if mid:
            fh_mid[mid].append(h)
    makbuz_sube = {bn: sid for bn, sid in b.s.execute(
        select(KasaMakbuzu.belge_no, KasaMakbuzu.sube_id).where(KasaMakbuzu.tarih >= bas,
                                                                KasaMakbuzu.tarih <= bit)).all()}
    fatura_bilgi = {no: (cid, sid) for no, cid, sid in b.s.execute(
        select(SatisFaturasi.fatura_no, SatisFaturasi.cari_id, SatisFaturasi.sube_id)
        .where(SatisFaturasi.fatura_no.in_([h.belge_no for h in hareketler
                                            if h.hareket_turu == "FATURA TAHSİLATI"] or [""]))).all()}
    iade_bilgi = {no: (cid, sid) for no, cid, sid in b.s.execute(
        select(SatisIadeFaturasi.iade_no, SatisIadeFaturasi.cari_id, SatisIadeFaturasi.sube_id)
        .where(SatisIadeFaturasi.iade_no.in_([h.belge_no for h in hareketler
                                               if h.hareket_turu == "SATIŞ İADE ÖDEMESİ"] or [""]))).all()}
    # POS satırı cari defterde yoksa: önce POS valör kaydının kendi cari id'si,
    # yoksa aynı belge numarasındaki satış veya hizmet faturası. Ekranda yazılmaz.
    pos_aday = sorted({
        h.belge_no for h in hareketler
        if h.hareket_turu == "POS TAHSİLAT" and h.belge_no
        and h.belge_no not in makbuz_sube and h.belge_no not in tum_cari_belge
    })
    pos_cari: dict[str, int] = {}
    pos_saat: dict[str, str] = {}
    fatura_saat: dict[str, str] = {}
    fat_nolar = [h.belge_no for h in hareketler if h.hareket_turu == "FATURA TAHSİLATI"] or [""]
    for no, saat in b.s.execute(
        select(SatisFaturasi.fatura_no, SatisFaturasi.islem_saati).where(
            SatisFaturasi.fatura_no.in_(fat_nolar)
        )
    ):
        if saat and no not in fatura_saat:
            fatura_saat[no] = saat
    if pos_aday:
        from database.kasa_hareket_cari import _modelleri_hazirla
        from database.models.finans import PosValorKaydi
        from database.models.hizmet_faturasi import HizmetFaturasi

        _modelleri_hazirla()

        for no, cid, saat in b.s.execute(
            select(PosValorKaydi.belge_no, PosValorKaydi.cari_id, PosValorKaydi.islem_saati).where(
                PosValorKaydi.belge_no.in_(pos_aday)
            )
        ):
            if cid and no not in pos_cari:
                pos_cari[no] = int(cid)
            if saat and no not in pos_saat:
                pos_saat[no] = saat
        for no, cid, saat in b.s.execute(
            select(SatisFaturasi.fatura_no, SatisFaturasi.cari_id, SatisFaturasi.islem_saati).where(
                SatisFaturasi.fatura_no.in_(pos_aday)
            )
        ):
            if cid and no not in pos_cari:
                pos_cari[no] = int(cid)
            if saat and no not in pos_saat:
                pos_saat[no] = saat
        for no, cid, saat in b.s.execute(
            select(HizmetFaturasi.fatura_no, HizmetFaturasi.cari_id, HizmetFaturasi.islem_saati).where(
                HizmetFaturasi.fatura_no.in_(pos_aday)
            )
        ):
            if cid and no not in pos_cari:
                pos_cari[no] = int(cid)
            if saat and no not in pos_saat:
                pos_saat[no] = saat

    # (belge, tarih, cari, yöntem, tutar, kaynak, şube)
    satirlar: list[dict] = []

    def hesapli(kalem: dict, *bacaklar) -> dict:
        """Kaleme tahsilat bacaklarını (hareket, kayıtlı hesap adı) ekler; yalnız gruplama okur."""
        kalem["_hesaplar"] = [
            (int(h.hesap_id) if h is not None and h.hesap_id is not None else None,
             *_hesap_etiketi(b, h.hesap_id if h is not None else None, ad), _d(h.tutar) if h is not None else _d(0))
            for h, ad in bacaklar
        ]
        return kalem
    subesi_belirsiz = 0

    def sube_uygun(sid) -> bool:
        nonlocal subesi_belirsiz
        if b.sube_id is None:
            return True
        if sid is None:
            subesi_belirsiz += 1
            return False
        return int(sid) == int(b.sube_id)

    def fh_bacaklari(belge: str) -> list:
        legs = list(fh_by.get(belge) or [])
        if legs:
            return legs
        mid = _evo_mid_from_belge(belge)
        return list(fh_mid.get(mid) or []) if mid else []

    def bacaklardan(belge, tarih, cari_id, toplam, hesap_adi, isaret, kaynak, sube):
        legs = fh_bacaklari(belge)
        legs = [h for h in legs if (
            (h.hareket_turu in TAHSILAT_FH if isaret > 0 else h.hareket_turu in IADE_ODEME_FH)
            or evo.cari_bacagi(h, cari_id, toplam, isaret))]
        if any(int(h.id) in evo.finans for h in legs) and _q2(sum((_d(h.tutar) for h in legs), SIFIR)) != _q2(toplam):
            legs = []
        if legs:
            for h in legs:
                hs = hesaplar.get(int(h.hesap_id))
                bag = evo.cari_bacagi(h, cari_id, toplam, isaret)
                yontem = bag["yontem"] if bag else (
                    KART if h.hareket_turu == "POS TAHSİLAT" else (_hesap_yontemi(hs) if hs else None))
                satirlar.append(_kalem(kaynak, isaret * _d(h.tutar), belge_no=belge, tarih=h.tarih,
                                       cari=b.cari_adi(cari_id), yontem=yontem or BELIRSIZ,
                                       aciklama=getattr(hs, "hesap_adi", "") or "",
                                       eksik_alan=("hesap türü" if not yontem else ""),
                                       gercek_borc=False, _fh_id=int(h.id)))
                if isaret > 0:
                    hesapli(satirlar[-1], (h, ""))
            fark = _q2(_d(toplam) - sum((_d(h.tutar) for h in legs), SIFIR))
            if toplam is not None and abs(fark) > TOLERANS:
                uyarilar.append(f"{belge}: cari tutarı ile kasa / banka hareketleri arasında {_tl(fark)} fark.")
            return
        yontem = _hesap_adindan_yontem(b, hesap_adi)
        if yontem:
            eksik = ""
            acik = hesap_adi or ""
        elif (hesap_adi or "").strip():
            eksik, acik = "hesap eşlemesi", hesap_adi
        else:
            eksik, acik = "hesap_adi ve kasa/banka hareketi", "Kasa / banka hareketi yok"
        satirlar.append(_kalem(kaynak, isaret * _d(toplam), belge_no=belge, tarih=tarih, cari=b.cari_adi(cari_id),
                               yontem=yontem or BELIRSIZ, aciklama=acik, eksik_alan=eksik,
                               gercek_borc=False))
        if isaret > 0:
            # Kasa / banka hareketi yok: yalnız cari satırındaki kayıtlı hesap adı, kartıyla eşleşirse
            satirlar[-1]["_hesaplar"] = [(None, *_hesap_etiketi(b, None, hesap_adi), _d(toplam))]

    # 1) Müşteri cari tahsilatları (makbuz, havale, POS, Evo aktarımı) ve tahsilat iadeleri
    belge_top: dict[tuple[str, str], list] = {}
    for bn, cid, tarih, tur, borc, alacak, hesap_adi in islemler:
        if not b.musteri_mi(cid):
            continue
        if tur == "Tahsilat" and _d(alacak) > 0:
            anahtar = ("T", bn)
        elif tur == "Ödeme" and _d(borc) > 0:
            anahtar = ("I", bn)
        else:
            continue
        kay = belge_top.setdefault(anahtar, [tarih, cid, SIFIR, hesap_adi])
        kay[2] += _d(alacak) if anahtar[0] == "T" else _d(borc)
    cek_alinan = []
    for (tip, bn), (tarih, cid, toplam, hesap_adi) in sorted(belge_top.items(), key=lambda x: (x[1][0], x[0][1])):
        sube = makbuz_sube.get(bn)
        if sube is None:
            legs = fh_bacaklari(bn)
            sube = next((h.sube_id for h in legs if h.sube_id is not None), None)
        if not sube_uygun(sube):
            continue
        if tip == "T" and bn.startswith("ACS-"):
            cek_alinan.append(_kalem(CEK_ALINAN, toplam, belge_no=bn, tarih=tarih, cari=b.cari_adi(cid),
                                     yontem=CEK_ALINAN, gercek_borc=False))
            continue
        if tip == "T":
            bacaklardan(bn, tarih, cid, toplam, hesap_adi, 1, "Tahsilat", sube)
        else:
            bacaklardan(bn, tarih, cid, toplam, hesap_adi, -1, "Tahsilat iadesi", sube)

    # 2) Fatura içi tahsilat, iade ödemesi ve cariye bağlanmamış POS tahsilatı
    for bn, legs in fh_by.items():
        if bn in tum_cari_belge:
            continue
        for h in legs:
            hs = hesaplar.get(int(h.hesap_id))
            if h.hareket_turu == "FATURA TAHSİLATI":
                cid, sid = fatura_bilgi.get(bn, (None, h.sube_id))
                if not sube_uygun(sid if sid is not None else h.sube_id):
                    continue
                ym = (_hesap_yontemi(hs) if hs else None) or BELIRSIZ
                satirlar.append(_kalem("Fatura tahsilatı", h.tutar, belge_no=bn, tarih=h.tarih,
                                       cari=b.cari_adi(cid), yontem=ym,
                                       islem_saati=None, _fh_id=int(h.id),
                                       aciklama=getattr(hs, "hesap_adi", "") or "",
                                       eksik_alan=("hesap türü" if ym == BELIRSIZ else ""),
                                       gercek_borc=False))
                hesapli(satirlar[-1], (h, ""))
            elif h.hareket_turu == "SATIŞ İADE ÖDEMESİ":
                cid, sid = iade_bilgi.get(bn, (None, h.sube_id))
                if not sube_uygun(sid if sid is not None else h.sube_id):
                    continue
                ym = (_hesap_yontemi(hs) if hs else None) or BELIRSIZ
                satirlar.append(_kalem("Tahsilat iadesi", -_d(h.tutar), belge_no=bn, tarih=h.tarih,
                                       cari=b.cari_adi(cid), yontem=ym,
                                       aciklama="Satış iadesi ödemesi", _fh_id=int(h.id),
                                       eksik_alan=("hesap türü" if ym == BELIRSIZ else ""),
                                       gercek_borc=False))
            elif h.hareket_turu == "POS TAHSİLAT" and bn not in makbuz_sube:
                if not sube_uygun(h.sube_id):
                    continue
                cid = pos_cari.get(bn)
                cari_ad = b.cari_adi(cid) if cid else ""
                satirlar.append(_kalem(
                    "POS tahsilatı", h.tutar, belge_no=bn, tarih=h.tarih, yontem=KART,
                    cari=cari_ad,
                    aciklama="" if cari_ad else "Cari bağlantısı yok",
                    islem_saati=pos_saat.get(bn),
                    gercek_borc=False, _fh_id=int(h.id),
                ))
                hesapli(satirlar[-1], (h, ""))

    # 3) Cari virman (müşteriler arası; tek bacak) ve müşteriden tedarikçiye doğrudan ödeme
    virmanlar = []
    for bn, cid, tarih, tur, borc, alacak, _h in islemler:
        if tur == "Cari Virman" and _d(alacak) > 0 and b.musteri_mi(cid) and b.sube_id is None:
            virmanlar.append(_kalem(VIRMAN, alacak, belge_no=bn, tarih=tarih, cari=b.cari_adi(cid), yontem=VIRMAN,
                                    gercek_borc=False))
    mus_ted = []
    mus_ted_belge: set[str] = set()
    for m in b.s.scalars(select(CariVirmanMakbuzu).where(
            CariVirmanMakbuzu.tarih >= bas, CariVirmanMakbuzu.tarih <= bit)).all():
        if (m.durum or "").upper() == "IPTAL" or not sube_uygun(m.sube_id):
            continue
        bn = (m.makbuz_no or m.belge_no or "").strip()
        # Aynı ekonomik işlem hem makbuz hem tahsilat/ödeme belgesiyle izlenebilir — tek kez say
        bagli = {(m.tahsilat_belge_no or "").strip(), (m.odeme_belge_no or "").strip(), bn} - {""}
        if bagli & mus_ted_belge:
            continue
        mus_ted_belge |= bagli
        mus_ted.append(_kalem(MUS_TED, m.tutar, belge_no=bn or (m.tahsilat_belge_no or ""),
                              tarih=m.tarih, cari=b.cari_adi(m.musteri_id), yontem="Cari virman makbuzu",
                              aciklama=f"Tedarikçi: {b.cari_adi(m.tedarikci_id)}", gercek_borc=False,
                              sira_kimligi=("cari_virman_makbuzlari", int(m.id))))
    if b.sube_id is None:
        from sqlalchemy import inspect as sa_inspect

        if sa_inspect(b.s.bind).has_table(KkCekimi.__tablename__):
            for k in b.s.scalars(select(KkCekimi).where(KkCekimi.tarih >= bas, KkCekimi.tarih <= bit)).all():
                if (k.durum or "") == "İPTAL":
                    continue
                bn = (k.belge_no or "").strip()
                if not bn or bn in mus_ted_belge:
                    continue
                mus_ted_belge.add(bn)
                mus_ted.append(_kalem(MUS_TED, k.tutar, belge_no=bn, tarih=k.tarih,
                                      cari=b.cari_adi(k.musteri_id), yontem="Müşteri kartıyla tedarikçiye çekim",
                                      aciklama=f"Tedarikçi: {b.cari_adi(k.tedarikci_id)}", gercek_borc=False,
                                      belge_id=int(k.id), belge_turu="kk_cekimi"))
    _cari_olay_saatlerini_yaz(b.s, virmanlar)
    _cari_olay_saatlerini_yaz(b.s, mus_ted)

    def say(aralik, liste, yontem=None):
        sec = [x for x in liste if _icinde(x["tarih"], aralik) and (yontem is None or x["yontem"] == yontem)]
        belgeler = {x["belge_no"] for x in sec if x["tutar"] > 0}
        return {"adet": len(belgeler), "tutar": _q2(sum((x["tutar"] for x in sec), SIFIR))}

    from database.tahsilat_saati import belge_saatleri

    saatler = belge_saatleri(b.s, [x.get("belge_no") for x in satirlar])
    for x in satirlar:
        bn = (x.get("belge_no") or "").strip()
        if bn and not x.get("islem_saati"):
            x["islem_saati"] = _islem_saati_normalize(saatler.get(bn))
        elif bn and saatler.get(bn):
            x["islem_saati"] = _islem_saati_normalize(saatler.get(bn))
    _hareket_saatlerini_yaz(b.s, satirlar)
    _zaman_izini_tamamla(b.s, satirlar)
    _sira_kimliklerini_tamamla(b.s, [*satirlar, *virmanlar, *cek_alinan])

    _tahsilat_hesabi_yaz(satirlar)
    gercek = [x for x in satirlar if x["yontem"] in GERCEK_YONTEMLER]
    # Müşteriden tedarikçiye gerçek tahsilattır; nakit/havale/kart satırında aynı belge varsa çift sayma
    gercek_belgeler = {x["belge_no"] for x in gercek if x.get("belge_no")}
    mus_ted_gercek = [x for x in mus_ted if x.get("belge_no") not in gercek_belgeler]
    gercek_toplam_liste = gercek + mus_ted_gercek
    tur_satirlari = []
    for ad, liste, yontem in ((NAKIT, gercek, NAKIT), (HAVALE, gercek, HAVALE), (KART, gercek, KART),
                              (VIRMAN, virmanlar, None), (MUS_TED, mus_ted, None)):
        tur_satirlari.append({"tur": ad, "bugun": say(dn["bugun"], liste, yontem),
                              "ay": say(dn["ay"], liste, yontem)})
    toplam = {}
    for ad, simdi, onceki in (("bugun", "bugun", "onceki_gun"), ("ay", "ay", "onceki_ay")):
        o, p = say(dn[simdi], gercek_toplam_liste), say(dn[onceki], gercek_toplam_liste)
        yuzde, mesaj = yuzde_degisim(o["tutar"], p["tutar"])
        oran, oran_mesaj = (tahsilat_orani(o["tutar"], net_satis[ad]) if net_satis is not None
                            else (None, "Satış özeti görüntülenemiyor."))
        toplam[ad] = {**o, "onceki_adet": p["adet"], "onceki_tutar": p["tutar"], "fark": _q2(o["tutar"] - p["tutar"]),
                      "yuzde": yuzde, "yuzde_mesaj": mesaj, "oran": oran, "oran_mesaj": oran_mesaj}
    belirsiz = [x for x in satirlar if x["yontem"] == BELIRSIZ and _icinde(x["tarih"], dn["ay"])]
    if belirsiz:
        belgeler = {}
        for x in belirsiz:
            bn = x["belge_no"]
            if bn not in belgeler:
                belgeler[bn] = {"tutar": SIFIR, "eksik": (x.get("eksik_alan") or "").strip() or "ödeme yöntemi"}
            belgeler[bn]["tutar"] += _d(x["tutar"])
            if not belgeler[bn]["eksik"] and x.get("eksik_alan"):
                belgeler[bn]["eksik"] = str(x["eksik_alan"]).strip()
        detay = "; ".join(
            f"{bn} {_tl(v['tutar'])} (eksik: {v['eksik']})" for bn, v in sorted(belgeler.items())
        )
        uyarilar.append(
            f"Yöntemi belirlenemeyen {len(belgeler)} belge "
            f"({_tl(sum((v['tutar'] for v in belgeler.values()), SIFIR))}) gerçek tahsilata katılmadı: {detay}."
        )
    cek_ay = [x for x in cek_alinan if _icinde(x["tarih"], dn["ay"])]
    if cek_ay:
        notlar.append(f"Alınan çek / senet ({len(cek_ay)} belge, {_tl(sum((x['tutar'] for x in cek_ay), SIFIR))}) "
                      "para girişi değildir; tahsil edildiğinde kasa / bankaya girer.")
    if subesi_belirsiz:
        uyarilar.append(f"Şubesi belirlenemeyen {subesi_belirsiz} tahsilat hareketi seçili şubeye dahil edilmedi "
                        "(cari tahsilat ve Evo aktarımı kayıtlarında şube alanı yok).")
    if b.sube_id is not None:
        notlar.append("Cari virman ve kartla tedarikçiye çekim kayıtlarında şube alanı olmadığından şube filtresinde "
                      "gösterilmez.")
    notlar.append(
        "Müşteriden tedarikçiye (cari virman / müşteri kartıyla çekim) gerçek tahsilata dahildir; aynı belge "
        "nakit/havale/kart satırında da varsa toplamda bir kez sayılır. Bir makbuz birden çok yöntemle "
        "ödenmişse her yöntem satırında görünür; Gerçek tahsilat adedi tekil belge sayısıdır. "
        "İç cari virman aktarımı, kredi kullanımı, POS'tan bankaya aktarım ve tedarikçi iadesi dahil edilmez. "
        "Tahsilat / net satış oranı, hizmet faturaları hariç net satışa göre hesaplanır; "
        "gerçek tahsilat tutarları bu kapsam nedeniyle azaltılmaz. "
        "Oran önceki borçlara gelen tahsilatlar nedeniyle %100'ü aşabilir."
    )
    tum = gercek + [x for x in satirlar if x["yontem"] not in GERCEK_YONTEMLER] + cek_alinan + virmanlar + mus_ted
    durum = HAZIR if tum else BOS
    return _bolum(durum, turler=tur_satirlari, toplam=toplam, kalemler=satirlar, gercek=gercek,
                  gercek_toplam=gercek_toplam_liste, virmanlar=virmanlar, mus_ted=mus_ted,
                  cek_alinan=cek_alinan, uyarilar=uyarilar, notlar=notlar)


def gunluk_tahsilat(session, gun: date, *, sube_id: int | None = None) -> dict:
    """Masaüstü ve mobil özetin ortak günlük gerçek tahsilat hesabı."""
    b = _Baglam(session, gun, gun, sube_id)
    bolum = tahsilat_bolumu(b, None)
    kalemler = [x for x in bolum["gercek_toplam"] if x["tarih"] == gun]
    toplam = bolum["toplam"]["bugun"]
    return {"tarih": gun, "tutar": toplam["tutar"], "adet": toplam["adet"], "kalemler": kalemler}


def _kdv_haric_baslik(f, tutar: Decimal, fon: Decimal) -> Decimal | None:
    """KDV hariç — seçilen KDV dahil tutarla aynı başlıktan. Satış ve alış özeti ortak."""
    if tutar == 0:
        return SIFIR
    tl_baslik = _q2(_d(getattr(f, "tl_genel_toplam", 0)))
    tl_matrah = _d(getattr(f, "tl_matrah", 0))
    tl_kdv = _d(getattr(f, "tl_kdv", 0))
    kdv_alan = getattr(f, "tl_kdv", None)
    if tl_baslik > 0 and abs(tutar - tl_baslik) <= TOLERANS:
        if tl_matrah > 0 and abs(tl_matrah + tl_kdv - tl_baslik) <= TOLERANS:
            return _q2(tl_matrah + fon)
        if kdv_alan is not None:
            if tl_kdv == 0 and tl_matrah > 0 and abs(tl_matrah - tl_baslik) > TOLERANS:
                return _q2(tutar + fon)
            return _q2(tl_baslik - tl_kdv + fon)
        if tl_matrah > 0:
            return _q2(min(tl_matrah, tl_baslik) + fon)
        return None
    if tl_baslik > 0 and tl_matrah > 0 and abs(tl_matrah + tl_kdv - tl_baslik) <= TOLERANS:
        return _q2(tutar * (tl_matrah + fon) / tl_baslik)
    if tl_baslik > 0 and kdv_alan is not None:
        return _q2(tutar * (tl_baslik - tl_kdv) / tl_baslik)
    return None


def _odeme_yontemi_hesap(h) -> str | None:
    if h is None:
        return None
    sinif = hesap_sinifi(h)
    alt = (getattr(h, "alt_hesap_turu", None) or "").upper()
    if sinif == "KASA":
        return ODEME_NAKIT
    if sinif in ("BANKA", "KMH"):
        return ODEME_HAVALE
    if alt == "KREDI_KARTI" or sinif == "BORC_HESABI" and alt == "KREDI_KARTI":
        return ODEME_KART
    return None


def _odeme_yontemi_ad(b: _Baglam, ad: str | None, hareket_turu: str | None = None) -> str | None:
    tur = (hareket_turu or "").upper()
    if tur == "KK ÖDEME":
        return ODEME_KART
    if tur == "GÖNDERİLEN HAVALE":
        return ODEME_HAVALE
    ham = _hesap_adindan_yontem(b, ad)
    return {NAKIT: ODEME_NAKIT, HAVALE: ODEME_HAVALE, KART: ODEME_KART}.get(ham or "")


# ----------------------------------------------------------------------------- alış (ürün faturası; hizmet/gider faturası dışarıda)
def alis_bolumu(b: _Baglam) -> dict:
    from database.alis_faturasi_service import AlisFaturasiService
    from database.alis_iade_faturasi_service import ONAYLI_DURUMLAR, AlisIadeFaturasiService
    from database.belge_kdv import EKSIK as KDV_EKSIK
    from database.belge_kdv import alis_faturasi_kdv, belge_kdv
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.alis_iade_faturasi import AlisIadeFaturasi
    from database.models.cari import CariIslem, SatisHareketi
    from database.models.hizmet_faturasi import HizmetFaturasi

    dn = donemler(b.d)
    bas, bit = dn["onceki_ay"][0], b.d
    uyarilar: list[str] = []
    haric = defaultdict(int)
    kalemler: list[dict] = []

    faturalar = b.s.scalars(
        select(AlisFaturasi).where(AlisFaturasi.fatura_tarihi >= bas, AlisFaturasi.fatura_tarihi <= bit)
    ).all()
    nolari = [(f.fatura_no or "").strip() for f in faturalar if (f.fatura_no or "").strip()]
    # Aynı belge no iki faturada olabilir. Hareket yalnız kendi carisine yazılır.
    kayitli: dict[tuple[int, str], Decimal] = defaultdict(lambda: SIFIR)
    if nolari:
        for cid, bn, t in b.s.execute(
            select(SatisHareketi.cari_id, SatisHareketi.belge_no, SatisHareketi.satis_tutari).where(
                SatisHareketi.belge_no.in_(nolari)
            )
        ).all():
            bn_s = (bn or "").strip()
            if not bn_s or cid is None:
                continue
            kayitli[(int(cid), bn_s)] += _d(t)

    for f in faturalar:
        if getattr(f, "is_deleted", False):
            haric["silinmiş"] += 1
            continue
        if (f.durum or "") == "İPTAL":
            haric["iptal"] += 1
            continue
        if not f.onaylandi:
            haric["taslak"] += 1
            continue
        if b.sube_id is not None and f.sube_id != b.sube_id:
            if f.sube_id is None:
                haric["şubesi boş"] += 1
            continue
        pb = (f.para_birimi or "TRY").upper()
        aciklama = f"{pb} fatura — kayıtlı TL karşılığı (kur {_d(f.kur):f})" if pb != "TRY" else ""
        fatura_no = (f.fatura_no or "").strip()
        tl_baslik = _q2(_d(getattr(f, "tl_genel_toplam", 0)))
        fon = _d(getattr(f, "fon_ek_bedel_tutari", 0))
        anahtar = (int(f.cari_id), fatura_no) if f.cari_id else None
        kendi = kayitli.get(anahtar) if anahtar else None
        if kendi is not None and kendi != 0:
            tutar_sh = _q2(abs(kendi))
            if tl_baslik > 0 and abs(tutar_sh - tl_baslik) > TOLERANS:
                uyarilar.append(
                    f"{f.fatura_no}: başlık tutarı {_tl(tl_baslik)}, bu carinin kaydı {_tl(tutar_sh)}. "
                    "Özette fatura başlığı kullanıldı."
                )
                tutar = tl_baslik
            else:
                tutar = tl_baslik if tl_baslik > 0 else tutar_sh
        elif tl_baslik > 0:
            tutar = tl_baslik
            if any(no == fatura_no and cid != int(f.cari_id) for (cid, no) in kayitli):
                uyarilar.append(
                    f"{f.fatura_no}: bu cariye ait hareket yok; başlık {_tl(tl_baslik)} yazıldı. "
                    "Aynı numaralı başka carinin kaydı bu belgeye eklenmedi."
                )
        else:
            tutar = _q2(AlisFaturasiService.toplam(f.satirlar)["genel_toplam"])
        kdv_haric = _kdv_haric_baslik(f, tutar, fon)
        if kdv_haric is None and tl_baslik <= 0 and (anahtar is None or anahtar not in kayitli):
            kdv = alis_faturasi_kdv(f)
            kdv_haric = None if kdv["durum"] == KDV_EKSIK else _q2(kdv["matrah"] + fon)
        kalemler.append(_kalem(
            "Alış faturası", tutar, belge_no=fatura_no, tarih=f.fatura_tarihi,
            cari=b.cari_adi(f.cari_id), aciklama=aciklama, tur="alis",
            belge_id=int(f.id), belge_turu="alis", cari_id=int(f.cari_id) if f.cari_id else None,
            kdv_haric=kdv_haric, gercek_borc=False, islem_saati=f.islem_saati,
        ))
    _belge_zaman_izi(b.s, "alis_faturalari", faturalar, kalemler, "alis")

    for hf in b.s.scalars(
        select(HizmetFaturasi).where(
            HizmetFaturasi.fatura_tarihi >= bas,
            HizmetFaturasi.fatura_tarihi <= bit,
            HizmetFaturasi.fatura_turu.in_(("GIDER", "GIDER_IADE")),
        )
    ).all():
        if (hf.durum or "") == "İPTAL":
            haric["iptal hizmet"] += 1
            continue
        haric["hizmet alış faturası (özet dışı)"] += 1

    iade_kayit = {
        (cid, tarih, bn): _d(borc)
        for cid, tarih, bn, borc in b.s.execute(
            select(CariIslem.cari_id, CariIslem.tarih, CariIslem.belge_no, func.sum(CariIslem.borc)).where(
                CariIslem.islem_turu == "Alış İadesi", CariIslem.tarih >= bas, CariIslem.tarih <= bit,
            ).group_by(CariIslem.cari_id, CariIslem.tarih, CariIslem.belge_no)
        ).all()
    }
    iadeler = b.s.scalars(
        select(AlisIadeFaturasi).options(selectinload(AlisIadeFaturasi.satirlar))
        .where(AlisIadeFaturasi.iade_tarihi >= bas, AlisIadeFaturasi.iade_tarihi <= bit)
    ).all()
    from database.olay_zaman_service import olay_zamanlari

    iade_zaman = olay_zamanlari(b.s, "alis_iade_faturalari", iadeler)
    for i in iadeler:
        durum = i.durum or ""
        if durum == "İPTAL":
            haric["iptal iade"] += 1
            continue
        if durum not in ONAYLI_DURUMLAR:
            haric["taslak iade"] += 1
            continue
        if b.sube_id is not None and i.sube_id != b.sube_id:
            continue
        hesap = _q2(AlisIadeFaturasiService.toplam(i.satirlar)["genel_toplam"])
        tutar = iade_kayit.get((i.cari_id, i.iade_tarihi, i.iade_no))
        if tutar is None or tutar == 0:
            baslik = _q2(_d(i.tl_genel_toplam))
            tutar = baslik if baslik > 0 else hesap
            if tutar == hesap and hesap <= 0:
                uyarilar.append(f"{i.iade_no}: iadenin cari kaydı yok; iade servis toplamı kullanıldı.")
        elif hesap > 0 and abs(_q2(tutar) - hesap) > TOLERANS:
            uyarilar.append(
                f"{i.iade_no}: iade toplamı {_tl(hesap)}, cari kaydı {_tl(tutar)} (kayıtlı tutar esas)."
            )
        kdv = belge_kdv(i, AlisIadeFaturasiService.toplam)
        kdv_haric = None if kdv["durum"] == KDV_EKSIK else _q2(kdv["matrah"])
        kalemler.append(_kalem(
            "Alış iadesi", -_d(tutar), belge_no=i.iade_no, tarih=i.iade_tarihi,
            cari=b.cari_adi(i.cari_id), tur="iade", belge_id=int(i.id), belge_turu="alis_iade",
            kdv_haric=None if kdv_haric is None else -kdv_haric, gercek_borc=False,
            islem_saati=(iade_zaman.get(int(i.id)) or {}).get("islem_saati"),
            zaman_bilgisi=iade_zaman.get(int(i.id)),
        ))

    def say(aralik):
        sec = [x for x in kalemler if _icinde(x["tarih"], aralik)]
        al = [x for x in sec if x["tur"] == "alis"]
        ida = [x for x in sec if x["tur"] == "iade"]
        kdv_bilinmeyen = sum(1 for x in sec if x["kdv_haric"] is None)
        net_kdv = SIFIR
        for x in sec:
            kh = x.get("kdv_haric")
            if kh is None:
                continue
            net_kdv += _d(x["tutar"]) - _d(kh)
        return {
            "belge_adedi": len(al), "satis_tutari": _q2(sum((x["tutar"] for x in al), SIFIR)),
            "iade_adedi": len(ida), "iade_tutari": _q2(-sum((x["tutar"] for x in ida), SIFIR)),
            "net": _q2(sum((x["tutar"] for x in sec), SIFIR)),
            "kdv_haric_net": _q2(sum((x["kdv_haric"] for x in sec if x["kdv_haric"] is not None), SIFIR)),
            "net_kdv": _q2(net_kdv),
            "kdv_bilinmeyen": kdv_bilinmeyen,
        }

    satirlar = {}
    for ad, simdi, onceki in (("bugun", "bugun", "onceki_gun"), ("ay", "ay", "onceki_ay")):
        o, p = say(dn[simdi]), say(dn[onceki])
        yuzde, mesaj = yuzde_degisim(o["net"], p["net"])
        satirlar[ad] = {
            **o, "onceki_net": p["net"], "fark": _q2(o["net"] - p["net"]), "yuzde": yuzde,
            "yuzde_mesaj": mesaj, "aralik": dn[simdi], "onceki_aralik": dn[onceki], "onceki": p,
        }
    notlar = [
        "Hizmet alış ve gider faturaları hariç. Ürün/mal alış faturaları ve alış iadeleri.",
        f"Karşılaştırma: {dn['bugun'][0]:%d.%m.%Y} ↔ {dn['onceki_gun'][0]:%d.%m.%Y}; "
        f"{dn['ay'][0]:%d.%m.%Y}–{dn['ay'][1]:%d.%m.%Y} ↔ {dn['onceki_ay'][0]:%d.%m.%Y}–{dn['onceki_ay'][1]:%d.%m.%Y}.",
        "Net alış = alış − alış iadesi (KDV dahil, indirim sonrası). "
        "KDV hariç net = aynı belgelerin KDV hariç tutarları − iade KDV hariç. "
        "Net alış KDV'si = net − KDV hariç net. İade kendi tarihinde düşülür.",
    ]
    if haric:
        notlar.append("Kapsam dışı: " + ", ".join(f"{v} {k}" for k, v in sorted(haric.items())) + " belge.")
    if b.sube_id is not None and haric.get("şubesi boş"):
        uyarilar.append(f"Şubesi boş {haric['şubesi boş']} alış belgesi seçili şubeye dahil edilmedi.")
    if any(satirlar[a]["kdv_bilinmeyen"] for a in satirlar):
        notlar.append("KDV'si belirlenemeyen belgeler KDV hariç net alışa katılmadı.")
    durum = HAZIR if kalemler else BOS
    return _bolum(durum, satirlar=satirlar, kalemler=kalemler, uyarilar=uyarilar, notlar=notlar,
                  gun_devam=b.d == b.bugun)


def _mus_ted_kalemleri(b: _Baglam, bas: date, bit: date, sube_uygun) -> list[dict]:
    """Müşteriden tedarikçiye kapanış — tahsilat ve ödeme panelleri aynı belgeleri görür."""
    from database.models.finans import CariVirmanMakbuzu
    from database.models.kk_cekimi import KkCekimi

    mus_ted: list[dict] = []
    mus_ted_belge: set[str] = set()
    for m in b.s.scalars(select(CariVirmanMakbuzu).where(
            CariVirmanMakbuzu.tarih >= bas, CariVirmanMakbuzu.tarih <= bit)).all():
        if (m.durum or "").upper() == "IPTAL" or not sube_uygun(m.sube_id):
            continue
        bn = (m.makbuz_no or m.belge_no or "").strip()
        bagli = {(m.tahsilat_belge_no or "").strip(), (m.odeme_belge_no or "").strip(), bn} - {""}
        if bagli & mus_ted_belge:
            continue
        mus_ted_belge |= bagli
        mus_ted.append(_kalem(
            MUS_TED, m.tutar, belge_no=bn or (m.tahsilat_belge_no or ""),
            tarih=m.tarih, cari=b.cari_adi(m.tedarikci_id), yontem="Cari virman makbuzu",
            aciklama=f"Müşteri: {b.cari_adi(m.musteri_id)}", gercek_borc=False,
            bagli_belgeler=tuple(sorted(bagli)),
            sira_kimligi=("cari_virman_makbuzlari", int(m.id)),
        ))
    if b.sube_id is None:
        from sqlalchemy import inspect as sa_inspect

        if sa_inspect(b.s.bind).has_table(KkCekimi.__tablename__):
            for k in b.s.scalars(select(KkCekimi).where(KkCekimi.tarih >= bas, KkCekimi.tarih <= bit)).all():
                if (k.durum or "") == "İPTAL":
                    continue
                bn = (k.belge_no or "").strip()
                if not bn or bn in mus_ted_belge:
                    continue
                mus_ted_belge.add(bn)
                mus_ted.append(_kalem(
                    MUS_TED, k.tutar, belge_no=bn, tarih=k.tarih, cari=b.cari_adi(k.tedarikci_id),
                    yontem="Müşteri kartıyla tedarikçiye çekim",
                    aciklama=f"Müşteri: {b.cari_adi(k.musteri_id)}", gercek_borc=False,
                    bagli_belgeler=(bn,), belge_id=int(k.id), belge_turu="kk_cekimi",
                ))
    _cari_olay_saatlerini_yaz(b.s, mus_ted)
    return mus_ted


def _odeme_iptal_mi(durum) -> bool:
    return (durum or "").strip().upper().replace("İ", "I") in ("IPTAL", "SILINDI", "SİLİNDİ")


def _kartli_odeme_baglari(b: _Baglam) -> dict:
    """Ödeme makbuzu satırı -> kart ödemesi kalıcı kimlikleri. Tarih/şube filtresinden önce çözülür."""
    from sqlalchemy import inspect as sa_inspect
    from database.models.cari import CariIslem
    from database.models.finans import KasaMakbuzu, KasaMakbuzSatiri, KrediKartiOdeme

    bos = {"makbuzlar": {}, "kartlar": {}, "makbuz_nolari": set()}
    insp = sa_inspect(b.s.connection())
    if not all(insp.has_table(t.__tablename__) for t in (KasaMakbuzu, KasaMakbuzSatiri, KrediKartiOdeme)):
        return bos
    bagli_idler = select(KasaMakbuzSatiri.makbuz_id).where(KasaMakbuzSatiri.kk_odeme_id.is_not(None))
    rows = b.s.execute(
        select(
            KasaMakbuzu.id.label("mid"), KasaMakbuzu.belge_no.label("mno"),
            KasaMakbuzu.makbuz_turu, KasaMakbuzu.tarih.label("mtarih"),
            KasaMakbuzu.tutar.label("mtutar"), KasaMakbuzu.cari_id.label("mcari"),
            KasaMakbuzu.durum.label("mdurum"), KasaMakbuzu.sube_id, KasaMakbuzu.islem_saati,
            KasaMakbuzSatiri.id.label("sid"), KasaMakbuzSatiri.tarih.label("starih"),
            KasaMakbuzSatiri.odeme_sekli, KasaMakbuzSatiri.finans_hesap_id,
            KasaMakbuzSatiri.tutar.label("stutar"), KasaMakbuzSatiri.kk_odeme_id,
            KasaMakbuzSatiri.kredi_karti_id.label("skart"),
        )
        .join(KasaMakbuzSatiri, KasaMakbuzSatiri.makbuz_id == KasaMakbuzu.id)
        .where(KasaMakbuzu.id.in_(bagli_idler))
        .order_by(KasaMakbuzu.id, KasaMakbuzSatiri.sira_no, KasaMakbuzSatiri.id)
    ).all()
    if not rows:
        return bos
    kart_idler = {int(r.kk_odeme_id) for r in rows if r.kk_odeme_id is not None}
    kart_kayit = {
        int(k.id): k for k in b.s.execute(
            select(
                KrediKartiOdeme.id, KrediKartiOdeme.belge_no, KrediKartiOdeme.tarih,
                KrediKartiOdeme.tutar, KrediKartiOdeme.cari_id, KrediKartiOdeme.durum,
                KrediKartiOdeme.kredi_karti_id, KrediKartiOdeme.cekim_turu,
            ).where(KrediKartiOdeme.id.in_(kart_idler))
        ).all()
    }
    makbuzlar: dict[int, dict] = {}
    kartlar: dict[int, list] = defaultdict(list)
    for r in rows:
        m = makbuzlar.setdefault(int(r.mid), {"m": r, "satirlar": [], "cari": []})
        m["satirlar"].append(r)
        if r.kk_odeme_id is not None:
            kartlar[int(r.kk_odeme_id)].append((m, r))
    nolar = {v["m"].mno for v in makbuzlar.values()}
    cari_by = defaultdict(list)
    for c in b.s.execute(
        select(CariIslem.id, CariIslem.belge_no, CariIslem.cari_id, CariIslem.tarih,
               CariIslem.borc, CariIslem.islem_saati, CariIslem.hesap_adi,
               CariIslem.para_birimi, CariIslem.doviz_borc, CariIslem.kur)
        .where(CariIslem.belge_no.in_(nolar), CariIslem.islem_turu == "Ödeme")
        .order_by(CariIslem.id)
    ).all():
        if _d(c.borc) > 0:
            cari_by[c.belge_no].append(c)
    for v in makbuzlar.values():
        v["cari"] = cari_by.get(v["m"].mno, [])

    sonuc_kart = {}
    for kid, baglar in kartlar.items():
        k = kart_kayit.get(kid)
        m, r = baglar[0]
        baslik = m["m"]
        sorun = ""
        if len(baglar) != 1:
            sorun = "kart hareketi birden fazla makbuz satırına bağlı"
        elif baslik.makbuz_turu != "ODEME":
            sorun = "bağlı makbuz ödeme makbuzu değil"
        elif k is not None and (k.cari_id or None) != (baslik.mcari or None):
            sorun = "makbuz ve kart hareketinin carisi farklı"
        elif k is not None and r.skart is not None and int(r.skart) != int(k.kredi_karti_id):
            sorun = "makbuz satırı ve kart hareketinin kartı farklı"
        elif k is not None and (k.cekim_turu or "").upper() == "IADE":
            sorun = "bağlı kart kaydı iade türünde"
        sonuc_kart[kid] = {"makbuz": m, "satir": r, "kart": k, "sorun": sorun}
    return {
        "makbuzlar": {v["m"].mno: v for v in makbuzlar.values() if v["m"].makbuz_turu == "ODEME"},
        "kartlar": sonuc_kart,
        "makbuz_nolari": nolar,
    }


# ----------------------------------------------------------------------------- ticari ödemeler
def odeme_bolumu(b: _Baglam, net_alis: dict[str, Decimal] | None) -> dict:
    """Gerçekleşmiş karşı cari ödemesi. Ekstre kapama, taksit satırı ve iç aktarım şişirmez."""
    from database.models.cari import CariIslem
    from database.models.finans import FinansHareketi, KasaMakbuzu, KrediKartiOdeme

    dn = donemler(b.d)
    bas, bit = dn["onceki_ay"][0], b.d
    uyarilar: list[str] = []
    notlar: list[str] = []
    hesaplar = b.hesaplar()
    islemler = b.s.execute(
        select(CariIslem.belge_no, CariIslem.cari_id, CariIslem.tarih, CariIslem.islem_turu, CariIslem.borc,
               CariIslem.alacak, CariIslem.hesap_adi)
        .where(CariIslem.tarih >= bas, CariIslem.tarih <= bit)
    ).all()
    hareketler = b.s.execute(
        select(FinansHareketi.id, FinansHareketi.belge_no, FinansHareketi.hesap_id, FinansHareketi.tarih,
               FinansHareketi.hareket_turu, FinansHareketi.tutar, FinansHareketi.sube_id, FinansHareketi.aciklama)
        .where(
            FinansHareketi.tarih >= bas, FinansHareketi.tarih <= bit,
            FinansHareketi.hareket_turu.in_(TICARI_ODEME_FH + ("KK EKSTRE ÖDEME",)),
        )
    ).all()
    fh_by = defaultdict(list)
    for h in hareketler:
        if (h.hareket_turu or "") == "KK EKSTRE ÖDEME":
            continue
        if (h.belge_no or "").upper().startswith("KKE-"):
            continue
        if "KK_ODEME_KOPRU" in (h.aciklama or ""):
            continue
        fh_by[h.belge_no].append(h)
    makbuz_sube = {
        bn: sid for bn, sid in b.s.execute(
            select(KasaMakbuzu.belge_no, KasaMakbuzu.sube_id).where(
                KasaMakbuzu.tarih >= bas, KasaMakbuzu.tarih <= bit, KasaMakbuzu.makbuz_turu == "ODEME",
            )
        ).all()
    }
    satirlar: list[dict] = []
    subesi_belirsiz = 0
    musteri_iade_adet = 0

    def sube_uygun(sid) -> bool:
        nonlocal subesi_belirsiz
        if b.sube_id is None:
            return True
        if sid is None:
            subesi_belirsiz += 1
            return False
        return int(sid) == int(b.sube_id)

    def ekle(kaynak, tutar, belge, tarih, cari_id, yontem, *, aciklama="", belge_id=None, belge_turu="", **ek):
        satirlar.append(_kalem(
            kaynak, tutar, belge_no=belge, tarih=tarih, cari=b.cari_adi(cari_id) if cari_id else "",
            yontem=yontem or BELIRSIZ, aciklama=aciklama, gercek_borc=False,
            belge_id=belge_id, belge_turu=belge_turu or "odeme",
            eksik_alan=("hesap türü" if not yontem else ""), **ek,
        ))

    def uyar(mesaj):
        if mesaj not in uyarilar:
            uyarilar.append(mesaj)

    kart_baglari = _kartli_odeme_baglari(b)
    kartli_makbuzlar = kart_baglari["makbuzlar"]

    def kartli_makbuz_yaz(bn, bag) -> None:
        m = bag["m"]
        cari_rows = bag["cari"]
        if _odeme_iptal_mi(m.mdurum):
            uyar(f"{bn}: iptal edilmiş ödeme makbuzunun cari hareketi bulundu; rapora alınmadı. İnceleyin.")
            return
        sube = m.sube_id
        if sube is None:
            sube = next((h.sube_id for h in fh_by.get(bn, []) if h.sube_id is not None), None)
        if not sube_uygun(sube):
            return
        kimlik = ("kasa_makbuzlari", int(m.mid))
        sorunlar: dict[int, str] = {}
        for r in bag["satirlar"]:
            if r.kk_odeme_id is None:
                continue
            kbag = kart_baglari["kartlar"].get(int(r.kk_odeme_id)) or {}
            k = kbag.get("kart")
            sorun = kbag.get("sorun") or ""
            if not sorun and k is None:
                sorun = "bağlı kart kaydı bulunamadı"
            elif not sorun and k is not None:
                if _odeme_iptal_mi(k.durum):
                    sorun = "makbuz etkin, bağlı kart kaydı iptal"
                elif _q2(k.tutar) != _q2(r.stutar):
                    sorun = f"makbuz satırı {_tl(r.stutar)}, bağlı kart kaydı {_tl(k.tutar)}"
            if sorun:
                sorunlar[int(r.sid)] = sorun
                uyar(f"{bn}: {sorun}. İnceleyin; rapor makbuzun cari ödemesini esas alır.")

        cari_toplam = _q2(sum((_d(c.borc) for c in cari_rows), SIFIR))
        dagitim = _q2(sum((_d(r.stutar) for r in bag["satirlar"]), SIFIR))
        cari_uyumlu = all(int(c.cari_id) == int(m.mcari) for c in cari_rows)
        uyumlu = (
            cari_uyumlu and dagitim == cari_toplam and _q2(m.mtutar) == cari_toplam
            and all(_d(r.stutar) >= 0 for r in bag["satirlar"])
        )

        def saat(tarih):
            if m.islem_saati:
                return m.islem_saati
            saatler = {c.islem_saati for c in cari_rows if c.tarih == tarih}
            if len(saatler) == 1:
                return next(iter(saatler))
            return None

        if uyumlu:
            for r in bag["satirlar"]:
                t = r.starih or m.mtarih
                if not (bas <= t <= bit) or _d(r.stutar) == 0:
                    continue
                hs = hesaplar.get(int(r.finans_hesap_id)) if r.finans_hesap_id is not None else None
                ad = getattr(hs, "hesap_adi", "") or ""
                bagli_kart = []
                if r.kk_odeme_id is not None:
                    yontem = ODEME_KART
                    kbag = kart_baglari["kartlar"].get(int(r.kk_odeme_id)) or {}
                    k = kbag.get("kart")
                    if k is not None and not kbag.get("sorun"):
                        bagli_kart.append({
                            "kaynak": "kredi_karti_odemeleri", "id": int(k.id),
                            "belge_no": k.belge_no, "tutar": _q2(k.tutar),
                        })
                else:
                    sekil = (r.odeme_sekli or "").replace("İ", "I").replace("ı", "i").upper()
                    if "NAK" in sekil and "KASA" in sekil:
                        yontem = ODEME_NAKIT
                    elif "HAVALE" in sekil or "EFT" in sekil:
                        yontem = ODEME_HAVALE
                    elif "KART" in sekil:
                        yontem = ODEME_KART if _odeme_yontemi_hesap(hs) == ODEME_KART else None
                    elif "MAHSUP" in sekil or "CEK" in sekil or "SENET" in sekil:
                        yontem = None
                    else:
                        yontem = _odeme_yontemi_hesap(hs)
                aciklama = ad
                if bagli_kart:
                    aciklama = f"{ad} · Bağlı kart hareketi: {bagli_kart[0]['belge_no']} (toplama ayrıca eklenmez)".strip(" ·")
                if int(r.sid) in sorunlar:
                    aciklama = f"{aciklama} · İnceleme: {sorunlar[int(r.sid)]}".strip(" ·")
                doviz = [
                    c for c in cari_rows
                    if (c.para_birimi or "TRY").upper() not in ("TRY", "TL")
                ]
                if doviz and len(bag["satirlar"]) == 1 and len(doviz) == 1:
                    c = doviz[0]
                    aciklama += f" · {c.para_birimi} {_d(c.doviz_borc):f} · kur {_d(c.kur):f}"
                ekle(
                    "Ödeme", _d(r.stutar), bn, t, m.mcari, yontem, aciklama=aciklama,
                    islem_saati=saat(t), odeme_kimligi=kimlik,
                    odeme_dagitim_kimligi=("kasa_makbuz_satirlari", int(r.sid)),
                    odeme_hesap_id=r.finans_hesap_id, sube_id=sube,
                    bagli_kart_hareketleri=tuple(bagli_kart),
                    inceleme=sorunlar.get(int(r.sid), ""),
                )
            return

        mesaj = (
            f"{bn}: makbuz {_tl(m.mtutar)}, cari ödeme {_tl(cari_toplam)}, "
            f"ödeme yöntemi dağılımı {_tl(dagitim)}"
            + ("" if cari_uyumlu else ", cari bilgisi uyuşmuyor")
            + ". Dağıtım tutarsız; cari ödeme tutarı yöntemi belirlenemeyen olarak bir kez alındı."
        )
        uyar(mesaj)
        for c in cari_rows:
            if bas <= c.tarih <= bit and not b.musteri_mi(c.cari_id):
                ekle(
                    "Ödeme", _d(c.borc), bn, c.tarih, c.cari_id, None,
                    aciklama=f"İnceleme: {mesaj}", islem_saati=c.islem_saati or None,
                    odeme_kimligi=kimlik,
                    odeme_dagitim_kimligi=("cari_islemleri", int(c.id)),
                    sube_id=sube, inceleme=mesaj,
                )

    belge_top: dict[str, list] = {}
    for bn, cid, tarih, tur, borc, alacak, hesap_adi in islemler:
        if tur == "Ödeme" and _d(borc) > 0 and b.musteri_mi(cid):
            if _icinde(tarih, dn["ay"]):
                musteri_iade_adet += 1
            continue
        if tur != "Ödeme" or _d(borc) <= 0:
            continue
        if (bn or "").upper().startswith("KKE-"):
            continue
        kay = belge_top.setdefault(bn, [tarih, cid, SIFIR, hesap_adi])
        kay[2] += _d(borc)
    # Satır tarihi cari tarihten farklı olsa da bağlı makbuz kendi satır tarihinde değerlendirilir.
    for bn, bag in kartli_makbuzlar.items():
        m = bag["m"]
        if bn not in belge_top and bag["cari"] and not b.musteri_mi(m.mcari):
            if any(bas <= (r.starih or m.mtarih) <= bit for r in bag["satirlar"]):
                c = bag["cari"][0]
                belge_top[bn] = [c.tarih, c.cari_id, SIFIR, c.hesap_adi]

    gorulen: set[str] = set()
    for bn, (tarih, cid, toplam, hesap_adi) in sorted(belge_top.items(), key=lambda x: (x[1][0], x[0] or "")):
        if bn in kartli_makbuzlar:
            kartli_makbuz_yaz(bn, kartli_makbuzlar[bn])
            gorulen.add(bn)
            continue
        sube = makbuz_sube.get(bn)
        if sube is None:
            sube = next((h.sube_id for h in fh_by.get(bn, []) if h.sube_id is not None), None)
        if not sube_uygun(sube):
            continue
        legs = [h for h in fh_by.get(bn, []) if h.hareket_turu in TICARI_ODEME_FH]
        leg_sum = _q2(sum((_d(h.tutar) for h in legs), SIFIR))
        if legs and abs(leg_sum - _q2(toplam)) <= TOLERANS:
            for h in legs:
                hs = hesaplar.get(int(h.hesap_id)) if h.hesap_id is not None else None
                yontem = _odeme_yontemi_ad(b, getattr(hs, "hesap_adi", None), h.hareket_turu) or _odeme_yontemi_hesap(hs)
                ekle("Ödeme", _d(h.tutar), bn, h.tarih, cid, yontem, aciklama=getattr(hs, "hesap_adi", "") or "",
                     _fh_id=int(h.id))
        else:
            if legs and abs(leg_sum - _q2(toplam)) > TOLERANS:
                uyarilar.append(
                    f"{bn}: cari ödeme {_tl(toplam)}; bağlı hareketler {_tl(leg_sum)}. "
                    "Taksit ve mahsup payı ayrıca sayılmadı; belge tutarı bir kez alındı."
                )
            yontem = _odeme_yontemi_ad(b, hesap_adi)
            ekle("Ödeme", toplam, bn, tarih, cid, yontem, aciklama=hesap_adi or "")
        gorulen.add(bn)
        if bn.startswith("FZO-"):
            gorulen.add(bn[4:])

    fatura_grup: dict[str, list] = defaultdict(list)
    for h in hareketler:
        if h.hareket_turu != "FATURA ÖDEMESİ":
            continue
        if h.belge_no in gorulen or f"FZO-{h.belge_no}" in gorulen:
            continue
        if (h.belge_no or "").upper().startswith("KKE-"):
            continue
        fatura_grup[h.belge_no].append(h)
    for bn, legs in fatura_grup.items():
        if not sube_uygun(next((h.sube_id for h in legs if h.sube_id is not None), None)):
            continue
        for h in legs:
            hs = hesaplar.get(int(h.hesap_id)) if h.hesap_id is not None else None
            yontem = _odeme_yontemi_ad(b, getattr(hs, "hesap_adi", None), h.hareket_turu) or _odeme_yontemi_hesap(hs)
            ekle("Fatura ödemesi", h.tutar, bn, h.tarih, None, yontem, aciklama=getattr(hs, "hesap_adi", "") or "",
                 _fh_id=int(h.id))
        gorulen.add(bn)

    from sqlalchemy import inspect as sa_inspect

    kk_odemeler = []
    if sa_inspect(b.s.bind).has_table(KrediKartiOdeme.__tablename__):
        kk_odemeler = b.s.scalars(
            select(KrediKartiOdeme).where(KrediKartiOdeme.tarih >= bas, KrediKartiOdeme.tarih <= bit)
        ).all()
    # Bağı eksik eski kart kayıtlarını yalnız inceleme için işaretle; numaraya göre birleştirme.
    olasi_ustler: dict[str, str] = {}
    for o in kk_odemeler:
        if int(o.id) not in kart_baglari["kartlar"]:
            aday = re.fullmatch(r"(.+)-K\d+", (o.belge_no or "").strip())
            if aday:
                olasi_ustler[(o.belge_no or "").strip()] = aday.group(1)
    mevcut_ustler: set[str] = set()
    if olasi_ustler:
        mevcut_ustler = set(b.s.scalars(
            select(KasaMakbuzu.belge_no).where(
                KasaMakbuzu.belge_no.in_(set(olasi_ustler.values())),
                KasaMakbuzu.makbuz_turu == "ODEME",
            )
        ).all())

    for o in kk_odemeler:
        if _odeme_iptal_mi(o.durum):
            continue
        if (o.cekim_turu or "").upper() == "IADE":
            continue
        if (o.kaynak_turu or "CARI").upper() == "NAKIT_AVANS":
            continue
        bn = (o.belge_no or "").strip()
        if not bn or bn in gorulen or bn.upper().startswith("KKE-"):
            continue
        inceleme = ""
        kbag = kart_baglari["kartlar"].get(int(o.id))
        if kbag is not None:
            ust = kbag["makbuz"]
            m = ust["m"]
            if kbag["sorun"]:
                inceleme = kbag["sorun"]
            elif _odeme_iptal_mi(m.mdurum):
                uyar(f"{bn}: bağlı olduğu {m.mno} ödeme makbuzu iptal; kart hareketi aktif ödeme sayılmadı.")
                continue
            elif ust["cari"]:
                # Aynı ödemenin karşı gösterimi. Tarih, yöntem ve şube filtresi üst ödemeye uygulanır.
                continue
            else:
                inceleme = f"bağlı {m.mno} ödeme makbuzunun cari hareketi bulunamadı"
        elif olasi_ustler.get(bn) in mevcut_ustler:
            inceleme = f"{olasi_ustler[bn]} ödeme makbuzuyla kayıtlı bağlantı bulunamadı"
        if inceleme:
            uyar(f"{bn}: {inceleme}. Kart kaydı birleştirilmedi; ayrı kart ödemesi olarak gösterildi. İnceleyin.")
        if b.sube_id is not None:
            subesi_belirsiz += 1
            continue
        ekle(
            "Kartla ödeme", o.tutar, bn, o.tarih, o.cari_id or None, ODEME_KART,
            aciklama=("Taksit planı ayrı ödeme sayılmaz" + (f" · İnceleme: {inceleme}" if inceleme else "")),
            belge_id=int(o.id), belge_turu="kk_odeme",
            odeme_kimligi=("kredi_karti_odemeleri", int(o.id)), inceleme=inceleme,
        )
        gorulen.add(bn)

    # Kaydedilmiş işlem saatini taşı; saat kaydı satır eklemez veya çıkarmaz.
    saatsiz = {x["belge_no"] for x in satirlar if x.get("belge_no") and not x.get("islem_saati")}
    if saatsiz:
        saatler: dict[tuple, set] = defaultdict(set)
        for no, cid, t, saat_ in b.s.execute(
            select(CariIslem.belge_no, CariIslem.cari_id, CariIslem.tarih, CariIslem.islem_saati)
            .where(CariIslem.belge_no.in_(saatsiz), CariIslem.islem_turu == "Ödeme",
                   CariIslem.tarih >= bas, CariIslem.tarih <= bit)
        ).all():
            saatler[(no, t)].add((_islem_saati_normalize(saat_), cid))
        for x in satirlar:
            if x.get("islem_saati") or x.get("odeme_kimligi") and x["odeme_kimligi"][0] == "kasa_makbuzlari":
                continue
            aday = saatler.get((x.get("belge_no"), x.get("tarih")))
            if aday:
                degerler = {a[0] for a in aday}
                if len(degerler) == 1:
                    x["islem_saati"] = next(iter(degerler))
                elif len({d for d in degerler if d}) > 1:
                    from database.islem_saati import ZAMAN_CELISKI

                    x["islem_saati"] = ZAMAN_CELISKI
        makbuz_saati = {
            (no, t): _islem_saati_normalize(s_)
            for no, t, s_ in b.s.execute(
                select(KasaMakbuzu.belge_no, KasaMakbuzu.tarih, KasaMakbuzu.islem_saati).where(
                    KasaMakbuzu.belge_no.in_(saatsiz), KasaMakbuzu.makbuz_turu == "ODEME",
                    KasaMakbuzu.islem_saati.is_not(None))
            ).all()
        }
        for x in satirlar:
            if not x.get("islem_saati") and not x.get("odeme_kimligi"):
                x["islem_saati"] = makbuz_saati.get((x.get("belge_no"), x.get("tarih")))
    _hareket_saatlerini_yaz(b.s, satirlar)
    if kk_odemeler:
        from database.olay_zaman_service import olay_zamanlari

        kart_zaman = olay_zamanlari(b.s, "kredi_karti_odemeleri", kk_odemeler)
        for x in satirlar:
            if x.get("belge_turu") == "kk_odeme":
                z = kart_zaman.get(int(x["belge_id"])) or {}
                if not x.get("islem_saati"):
                    x["islem_saati"] = _islem_saati_normalize(z.get("islem_saati"))
                x["zaman_bilgisi"] = {**z, "islem_saati": x.get("islem_saati")}
    _zaman_izini_tamamla(b.s, satirlar)

    virmanlar = []
    for bn, cid, tarih, tur, borc, _alacak, _h in islemler:
        if tur == "Cari Virman" and _d(borc) > 0 and b.sube_id is None:
            virmanlar.append(_kalem(
                VIRMAN, borc, belge_no=bn, tarih=tarih, cari=b.cari_adi(cid), yontem=VIRMAN, gercek_borc=False,
            ))
    _cari_olay_saatlerini_yaz(b.s, virmanlar)
    _sira_kimliklerini_tamamla(b.s, [*satirlar, *virmanlar])

    mus_ted = _mus_ted_kalemleri(b, bas, bit, sube_uygun)

    def say(aralik, liste, yontem=None):
        sec = [x for x in liste if _icinde(x["tarih"], aralik) and (yontem is None or x["yontem"] == yontem)]
        belgeler = {x["belge_no"] for x in sec if x["tutar"] > 0}
        return {"adet": len(belgeler), "tutar": _q2(sum((x["tutar"] for x in sec), SIFIR))}

    gercek = [x for x in satirlar if x["yontem"] in GERCEK_ODEME_YONTEMLER]
    gercek_belgeler = {x["belge_no"] for x in gercek if x.get("belge_no")}
    mus_ted_gercek = []
    for x in mus_ted:
        bagli = {x.get("belge_no")} | set(x.get("bagli_belgeler") or ())
        bagli.discard("")
        bagli.discard(None)
        if bagli & gercek_belgeler:
            continue
        mus_ted_gercek.append(x)
    belirsiz_kalemler = [x for x in satirlar if x["yontem"] == BELIRSIZ]
    gercek_toplam_liste = gercek + mus_ted_gercek + belirsiz_kalemler
    tur_satirlari = []
    for ad, liste, yontem in (
        (ODEME_NAKIT, gercek, ODEME_NAKIT),
        (ODEME_HAVALE, gercek, ODEME_HAVALE),
        (ODEME_KART, gercek, ODEME_KART),
        (VIRMAN, virmanlar, None),
        (MUS_TED, mus_ted, None),
    ):
        tur_satirlari.append({
            "tur": ad, "bugun": say(dn["bugun"], liste, yontem), "ay": say(dn["ay"], liste, yontem),
        })
    if belirsiz_kalemler:
        b_bugun, b_ay = say(dn["bugun"], belirsiz_kalemler), say(dn["ay"], belirsiz_kalemler)
        if b_bugun["tutar"] or b_ay["tutar"] or b_bugun["adet"] or b_ay["adet"]:
            tur_satirlari.append({"tur": BELIRSIZ, "bugun": b_bugun, "ay": b_ay})
    toplam = {}
    for ad, simdi, onceki in (("bugun", "bugun", "onceki_gun"), ("ay", "ay", "onceki_ay")):
        o, p = say(dn[simdi], gercek_toplam_liste), say(dn[onceki], gercek_toplam_liste)
        yuzde, mesaj = yuzde_degisim(o["tutar"], p["tutar"])
        oran, oran_mesaj = (
            odeme_orani(o["tutar"], net_alis[ad]) if net_alis is not None
            else (None, "Alış özeti görüntülenemiyor.")
        )
        toplam[ad] = {
            **o, "onceki_adet": p["adet"], "onceki_tutar": p["tutar"], "fark": _q2(o["tutar"] - p["tutar"]),
            "yuzde": yuzde, "yuzde_mesaj": mesaj, "oran": oran, "oran_mesaj": oran_mesaj,
        }
    belirsiz = [x for x in satirlar if x["yontem"] == BELIRSIZ and _icinde(x["tarih"], dn["ay"])]
    if belirsiz:
        belgeler = {}
        for x in belirsiz:
            bn = x["belge_no"]
            belgeler.setdefault(bn, SIFIR)
            belgeler[bn] += _d(x["tutar"])
        uyarilar.append(
            f"Yöntemi belirlenemeyen {len(belgeler)} ödeme belgesi "
            f"({_tl(sum(belgeler.values(), SIFIR))}) hesap türünden çözülemedi. "
            "Tutar genel toplama bir kez eklendi; nakit, havale veya kart diye yazılmadı."
        )
    if musteri_iade_adet:
        notlar.append(
            f"Müşteriye iade ödemesi ({musteri_iade_adet} cari satırı) ticari ödeme toplamına dahil edilmez."
        )
    if subesi_belirsiz:
        uyarilar.append(
            f"Şubesi belirlenemeyen {subesi_belirsiz} ödeme hareketi seçili şubeye dahil edilmedi."
        )
    notlar.append(
        "Gerçek ödeme = nakit, gönderilen havale ve firma kartıyla karşı cariye yapılan ödeme. "
        "Bir belge birden çok yöntemle ödendiyse yöntem satırlarında payı görünür; "
        "genel adet tekil belgeyi, genel tutar payları bir kez sayar. "
        "Taksit planı, ekstre kapama, mahsup dilimi, kredi ödemesi, iç virman ve POS'tan bankaya geçiş "
        "bu toplamı şişirmez. Gider fişi ödeme yapılmadan nakit sayılmaz. "
        "Müşteriden tedarikçiye kapanış bu panelde bir kez durur; aynı belge nakit/havale/kartta da varsa "
        "toplamda ikinci kez eklenmez. Cari virman bilgi satırıdır, gerçek ödeme değildir. "
        "Ödeme / net alış oranı aynı gün veya ayın ürün alış netine göredir; %100'ü aşabilir."
    )
    tum = gercek + virmanlar + mus_ted + [x for x in satirlar if x["yontem"] not in GERCEK_ODEME_YONTEMLER]
    durum = HAZIR if tum else BOS
    return _bolum(
        durum, turler=tur_satirlari, toplam=toplam, kalemler=satirlar, gercek=gercek,
        gercek_toplam=gercek_toplam_liste, virmanlar=virmanlar, mus_ted=mus_ted,
        uyarilar=uyarilar, notlar=notlar,
    )


# ----------------------------------------------------------------------------- cari bakiyeleri
def cari_bakiyeleri(b: _Baglam) -> tuple[dict[int, Decimal], list[str]]:
    """D sonu cari net bakiye (borç − alacak; türden bağımsız).

    net > 0 → cari borçlu (bize borçlu) · net < 0 → cari alacaklı (biz borçluyuz).
    Cari listesiyle aynı kaynak: CariIslem + çift kayıtsız SatisHareketi.
    Fatura içi tahsilat kalanı düşmüşse sessiz alacak bir kez sayılır; aynı paranın
    ayrı makbuzdaki CariIslem'i ikinci kez düşülmez.
    """
    from database.cari_bakiye_service import (
        _defterde_kapanan_toplamlari,
        _satis_fatura_belge_seti,
        _satis_hareketi_borc_alacak,
        _sh_defterden_atla,
    )
    from database.models.cari import CariIslem, SatisHareketi

    d = b.d
    bak: dict[int, Decimal] = defaultdict(lambda: SIFIR)
    islem_belge: dict[int, set[str]] = defaultdict(set)
    sh_belge: dict[int, set[str]] = defaultdict(set)
    ci_satirlar = list(
        b.s.execute(
            select(
                CariIslem.cari_id,
                CariIslem.belge_no,
                CariIslem.tarih,
                CariIslem.borc,
                CariIslem.alacak,
            )
        ).all()
    )
    sh_satirlar = list(
        b.s.execute(
            select(
                SatisHareketi.id,
                SatisHareketi.cari_id,
                SatisHareketi.belge_no,
                SatisHareketi.satis_tarihi,
                SatisHareketi.satis_tutari,
                SatisHareketi.kalan_acik_tutar,
                SatisHareketi.para_birimi,
            )
        ).all()
    )
    for cid, bn, _tarih, _borc, _alacak in ci_satirlar:
        islem_belge[int(cid)].add(bn or "")
    for _hid, cid, bn, _tarih, _tutar, _kalan, _pb in sh_satirlar:
        sh_belge[int(cid)].add(bn or "")
    ortak: set[str] = set()
    for cid, nolar in islem_belge.items():
        ortak |= {n for n in nolar if n and n in sh_belge.get(cid, set())}
    fatura_mask = _satis_fatura_belge_seti(b.s, ortak)
    sh_idler: dict[int, list[int]] = defaultdict(list)
    for hid, cid, _bn, _tarih, _tutar, _kalan, _pb in sh_satirlar:
        sh_idler[int(cid)].append(int(hid))
    defterde: dict[int, Decimal] = {}
    for cid, idler in sh_idler.items():
        defterde.update(
            _defterde_kapanan_toplamlari(b.s, idler, islem_belge.get(cid, set()))
        )
    for cid, bn, tarih, borc, alacak in ci_satirlar:
        if tarih is not None and tarih > d:
            continue
        bn = bn or ""
        if bn in fatura_mask and bn in sh_belge.get(int(cid), set()):
            continue
        bak[int(cid)] += _d(borc) - _d(alacak)
    doviz = 0
    for hid, cid, bn, tarih, tutar, kalan, pb in sh_satirlar:
        bn = bn or ""
        if tarih is None or tarih > d:
            continue
        if _sh_defterden_atla(bn, islem_belge.get(int(cid), set()), fatura_mask):
            continue
        if (pb or "TRY").upper() != "TRY":
            doviz += 1
        borc_ek, alacak_ek = _satis_hareketi_borc_alacak(
            tutar, kalan, defterde_kapanan=defterde.get(int(hid), SIFIR)
        )
        bak[int(cid)] += borc_ek - alacak_ek
    notlar = [
        "Fatura içi tahsilat, faturanın kapanan tutarında bir kez sayılır. "
        "Aynı ödemenin ayrı makbuzu ikinci kez düşülmez."
    ]
    if doviz:
        notlar.append(f"{doviz} dövizli cari hareket kayıtlı TL tutarıyla alındı (D tarihli kur değerlemesi yok).")
    return {k: _q2(v) for k, v in bak.items()}, notlar


# ----------------------------------------------------------------------------- ödeme takvimi ve borçlar
def _kredi_kalemleri(b: _Baglam) -> tuple[list[dict], Decimal, list[str], list[dict]]:
    """Açık kredi taksitleri + rapor ayındaki T itibarıyla ödenmiş taksitler.

    Üst borç = ortak ``kredi_kalan_anapara`` + vadesi gelmiş tahakkuk (Bankalar
    Krediler kolonu ile aynı anapara kaynağı). Dördüncü liste yalnızca
    «Ödenmişleri göster» görünümü içindir; açık borç toplamına katılmaz.
    """
    from database.banka_kredi_service import BankaKrediService
    from database.borc_bakiye_service import (
        kredi_kalan_anapara,
        kredi_vadesi_gelmis_tahakkuk,
        plan_ana_para_sapmasi,
    )
    from database.models.finans import BankaKredisi

    kalemler, odenmisler, borc, uyarilar = [], [], SIFIR, []
    ay_bas, ay_bit = ay_araliklari(b.d)["ay1"]
    for k in b.s.scalars(select(BankaKredisi).options(selectinload(BankaKredisi.taksitler))
                         .where(BankaKredisi.durum == "KULLANDIRILDI")).all():
        pb = (k.para_birimi or "TRY").upper()
        kur = SIFIR if pb != "TRY" else Decimal("1")
        if pb != "TRY":
            kur = _d(k.kur)
            if kur <= 0:
                uyarilar.append(f"{k.belge_no}: {pb} kredi için kur kaydı yok; hesaba katılmadı.")
                continue
            uyarilar.append(f"{k.belge_no}: {pb} kredi kayıtlı kullandırım kuruyla TL'ye çevrildi.")
        sapma = plan_ana_para_sapmasi(b.s, k)
        if abs(_d(sapma["fark"])) >= Decimal("0.01"):
            uyarilar.append(
                f"{k.belge_no}: plan anapara toplamı ({_tl(sapma['plan_anapara_toplam'])}) "
                f"kredi ana parasından ({_tl(sapma['ana_para'])}) "
                f"{_tl(sapma['fark'])} sapıyor; kalan anapara ana para − ödemelerdir."
            )
        tahakkuk = kredi_vadesi_gelmis_tahakkuk(b.s, k, b.d)
        plan_n = int(getattr(k, "taksit_sayisi", 0) or 0)
        vadeler = sorted(
            {x.vade_tarihi for x in (k.taksitler or []) if x.vade_tarihi is not None}
        )
        for t in k.taksitler or []:
            # Ortak kaynak: seçilen rapor tarihi T itibarıyla ödeme/kapama
            kalan = _d(BankaKrediService.taksit_kalan_asof(b.s, t, b.d))
            bil = BankaKrediService.taksit_bilesenleri(t)
            plan_top = _d(bil.get("toplam"))
            odenen = _d(BankaKrediService._taksit_odenen_asof(b.s, t, b.d))
            odenen_ana = _d(BankaKrediService._taksit_anapara_odenen_asof(b.s, t, b.d))
            vade = t.vade_tarihi
            tn = int(getattr(t, "taksit_no", 0) or 0)
            # Plan no (ör. 13) ile kalan sıra (1/24) birlikte — H132 ekranı
            if vade in vadeler:
                kalan_sira = vadeler.index(vade) + 1
                n_goster = plan_n or len(vadeler)
                aciklama_taban = f"Taksit {kalan_sira}/{n_goster} (plan no {tn})"
            else:
                aciklama_taban = f"Taksit {tn}"
            if kalan > 0:
                kalemler.append(_kalem(
                    TAKVIM_ADI[KREDI], kalan * kur,
                    belge_no=k.belge_no, vade=vade,
                    cari=k.kredi_adi, aciklama=aciklama_taban, tarih=vade,
                    kapanan_tutar=_q2(odenen * kur) if odenen > 0 else _q2(SIFIR),
                    acik_kalan_tutar=_q2(kalan * kur),
                    plan_toplam=_q2(plan_top * kur) if plan_top > 0 else None,
                    odenmis=False,
                    taksit_id=int(t.id) if getattr(t, "id", None) else None,
                    kredi_id=int(k.id),
                ))
                continue
            # Tam ödenmiş: yalnız rapor ayı vadeli taksitler (ör. H132 11.12)
            if (
                vade is None
                or not (ay_bas <= vade <= ay_bit)
                or odenen <= 0
                or plan_top <= 0
            ):
                continue
            odeme_belge = (getattr(t, "odeme_belge_no", None) or "").strip()
            odeme_tarih = getattr(t, "odeme_tarihi", None)
            # Asof T'den sonra ödenen taksit bu günün ödenmiş listesine girmez
            if odeme_tarih is not None and odeme_tarih > b.d:
                continue
            aciklama = f"{aciklama_taban} · ÖDENDİ"
            if odeme_belge:
                aciklama += f" · {odeme_belge}"
            if odeme_tarih is not None:
                aciklama += f" · {odeme_tarih.strftime('%d.%m.%Y')}"
            # Tutar = brüt plan (görünüm); odenmis bayrağı açık toplama katılmayı engeller
            odenmisler.append(_kalem(
                TAKVIM_ADI[KREDI], plan_top * kur,
                belge_no=k.belge_no, vade=vade,
                cari=k.kredi_adi, aciklama=aciklama, tarih=odeme_tarih or vade,
                kapanan_tutar=_q2(odenen * kur),
                acik_kalan_tutar=_q2(SIFIR),
                plan_toplam=_q2(plan_top * kur),
                yontem="Ödenmiş kredi taksiti",
                odenmis=True,
                gercek_borc=False,
                odeme_belge_no=odeme_belge or None,
                odeme_tarihi=odeme_tarih,
                taksit_id=int(t.id) if getattr(t, "id", None) else None,
                kredi_id=int(k.id),
            ))
        borc += (kredi_kalan_anapara(b.s, k, b.d) + tahakkuk) * kur
    return kalemler, _q2(borc), uyarilar, odenmisler


def _kart_kalemleri(b: _Baglam) -> tuple[list[dict], Decimal, list[str]]:
    from database.borc_bakiye_service import kart_donem_borclari
    from database.kredi_karti_ekstre_service import KrediKartiEkstreService

    satirlar = []
    notlar: list[str] = []
    # Toplam Bankalar Kredi Kartı kolonu ile aynı ortak dönem kaynağından.
    ortak_kart = kart_donem_borclari(b.d, session=b.s)
    for kv in KrediKartiEkstreService.donem_borclari(b.s, tarih=b.d).values():
        kart = kv["kart"]
        # Yalnız bu kartın doğrulanan kullanılmayan ödemesi. Diğer kartların fazla_odeme
        # alanı kendi kart ekranında kalır; firma ödeme yükü toplamı değişmez.
        if int(getattr(kart, "bagli_hesap_id", 0) or 0) == 71:
            for kal in kv.get("kullanilmayan_odeme") or []:
                notlar.append(
                    f"{kart.kart_adi}: {kal['belge_no']} kullanılmayan ödeme {_tl(kal['tutar'])} "
                    "mahsup olarak ödeme belgesinde duruyor. Açık taksit tutarından ve kart "
                    "borcundan tekrar düşülmez."
                )
        for kesim, g in kv["donemler"].items():
            if g["kalan"] > 0:
                satirlar.append((g["son_odeme_tarihi"] or kesim, kesim, kart, g))
        if kv["belirsiz"] > 0:
            satirlar.append((date.max, None, kart, {"kalan": kv["belirsiz"], "son_odeme_tarihi": None,
                                                    "satirlar": kv["belirsiz_satirlar"]}))
    kalemler, borc = [], SIFIR
    for _sira, kesim, kart, g in sorted(satirlar, key=lambda x: (x[0], x[2].kart_adi)):
        kalan = g["kalan"]
        pb = (getattr(kart, "para_birimi", None) or "TRY").upper()
        if pb not in ("TRY", "TL"):
            kesim_metin = f"{kesim:%d.%m.%Y}" if kesim is not None else "dönemi belirsiz"
            notlar.append(
                f"{kart.kart_adi} ekstre {kesim_metin}: {pb} kart ekstresi için kur kaydı yok; "
                f"{_tl(kalan)} {pb} TL toplamına katılmadı."
            )
            continue
        from database.kk_kesim_ayari_service import son_odeme_katmani

        son_katman = son_odeme_katmani(b.s, int(kart.id), kesim, g.get("son_odeme_tarihi"))
        g = {**g, "son_odeme_tarihi": son_katman}
        belge_nolari = tuple(sorted({r["belge_no"] for r in g["satirlar"] if r.get("belge_no")}))
        belgeler = ", ".join(belge_nolari) or (
            f"EKSTRE-{kart.id}-{kesim.isoformat()}" if kesim is not None else ""
        )
        son = g.get("son_odeme_tarihi")
        if kesim is None:
            aciklama = "Ekstre dönemi belirsiz (kartın kesim günü tanımsız)"
            vade = None
        else:
            aciklama = f"Kesim {kesim:%d.%m.%Y} ({'kesime girmedi' if kesim > b.d else 'ekstre'})"
            if son is None:
                aciklama += " · son ödeme günü yok; aya yazılmadı"
                vade = None
            else:
                sonra = getattr(kart, "kesimden_sonra_odeme_gun", None)
                kaynak_yok = "son ödeme kaynakta yok" in (getattr(kart, "aciklama", None) or "")
                if (
                    sonra not in (None, "")
                    and getattr(kart, "son_odeme_gunu", None) is None
                    and kaynak_yok
                    and son == kesim + timedelta(days=int(sonra))
                ):
                    aciklama += (
                        f" · son ödeme kesim+{int(sonra)} gün kart parametresi; "
                        "kaynak ekstre yok, bankayla kesinleşmedi"
                    )
                vade = son
        # Tutar/açık = kalan (net açık borç). Kapanan = yalnız açık kaleme
        # yazılan ödeme: ODENDI satırları + önceki dönem pay tahsisi «kapanan»
        # gibi görünmesin (QNB 12.892,80 / KKE-0010→T3).
        odenen_ekstre = _d(g.get("odenen") or 0)
        kapali_odendi = _d(g.get("kapali_odendi_toplam") or 0)
        brut = _d(g.get("toplam") or (kalan + odenen_ekstre))
        acik_brut = max(SIFIR, brut - kapali_odendi)
        kapanan_acik = max(SIFIR, acik_brut - kalan)
        if kapanan_acik > odenen_ekstre:
            kapanan_acik = odenen_ekstre
        kalemler.append(_kalem(
            TAKVIM_ADI[KK], kalan, belge_no=belgeler, vade=vade, tarih=kesim,
            cari=kart.kart_adi, aciklama=aciklama,
            tahmini=kesim is not None and kesim > b.d,
            ekstre_id=g.get("ekstre_id"), kesim=kesim, kart_id=int(kart.id),
            belge_nolari=belge_nolari,
            kapanan_tutar=_q2(kapanan_acik) if kapanan_acik > 0 else _q2(SIFIR),
            acik_kalan_tutar=_q2(kalan),
        ))
    # Üst satır toplamı ortak kart dönem haritasından (Bankalar ile kuruş eşleşmesi).
    borc = _q2(sum((_d(v.get("kalan")) for v in ortak_kart.values()), SIFIR))
    return kalemler, borc, notlar


def _tedarikci_liste_bakiyeleri(b: _Baglam) -> dict[int, Decimal]:
    """Cari listesiyle aynı net bakiye (yalnız aktif tedarikçiler)."""
    from database.cari_bakiye_service import liste_bakiyeleri

    ids = [
        cid
        for cid in sorted(b.aktif_cariler)
        if b.tedarikci_mi(cid)
    ]
    if not ids:
        return {}
    return liste_bakiyeleri(ids)


def _musteri_liste_bakiyeleri(b: _Baglam) -> dict[int, Decimal]:
    """Cari listesiyle aynı net bakiye (yalnız aktif müşteriler)."""
    from database.cari_bakiye_service import liste_bakiyeleri

    ids = [
        cid
        for cid in sorted(b.aktif_cariler)
        if b.musteri_mi(cid)
    ]
    if not ids:
        return {}
    return liste_bakiyeleri(ids)


def _tedarikci_fis_dokumu(
    b: _Baglam, cari_idler: set[int], *, yon: str
) -> list[dict]:
    """Tedarikçi dökümü: ödeme/avans veya açık fatura fişi + mahsup + açık kalan.

    yon='alacak' → firmamız borçlu (açık negatif kalan / net alacak).
    yon='borc' → ön/fazla ödeme (açık pozitif kalan).
    Her fiş kimliği (belge_no + hareket id) bir kez.
    """
    from database.models.cari import CariIslem, CariKapatma, SatisHareketi

    if not cari_idler:
        return []
    ids = list(cari_idler)
    # Fiş bazlı açık kalan: SatisHareketi.kalan_acik_tutar
    hareketler = list(
        b.s.execute(
            select(
                SatisHareketi.id,
                SatisHareketi.cari_id,
                SatisHareketi.belge_no,
                SatisHareketi.satis_tarihi,
                SatisHareketi.satis_tutari,
                SatisHareketi.kalan_acik_tutar,
            ).where(SatisHareketi.cari_id.in_(ids))
        ).all()
    )
    hidler = [int(r[0]) for r in hareketler]
    mahsup: dict[int, Decimal] = defaultdict(lambda: SIFIR)
    if hidler:
        for hid, top in b.s.execute(
            select(CariKapatma.hedef_hareket_id, func.sum(CariKapatma.tutar))
            .where(
                CariKapatma.hedef_hareket_id.in_(hidler),
                CariKapatma.iptal.is_(False),
            )
            .group_by(CariKapatma.hedef_hareket_id)
        ).all():
            mahsup[int(hid)] = _d(top)
        for hid, top in b.s.execute(
            select(CariKapatma.kaynak_hareket_id, func.sum(CariKapatma.tutar))
            .where(
                CariKapatma.kaynak_hareket_id.in_(hidler),
                CariKapatma.iptal.is_(False),
            )
            .group_by(CariKapatma.kaynak_hareket_id)
        ).all():
            if hid is not None:
                mahsup[int(hid)] += _d(top)

    # CariIslem ödeme/tahsilat — SH ile aynı belge varsa atla (çift sayım yok)
    sh_belge = {(int(r[1]), (r[2] or "").strip()) for r in hareketler}
    islemler = list(
        b.s.execute(
            select(
                CariIslem.id,
                CariIslem.cari_id,
                CariIslem.belge_no,
                CariIslem.tarih,
                CariIslem.islem_turu,
                CariIslem.borc,
                CariIslem.alacak,
                CariIslem.aciklama,
            ).where(CariIslem.cari_id.in_(ids))
        ).all()
    )

    kalemler: list[dict] = []

    for hid, cid, bn, tarih, tutar, kalan in hareketler:
        cid = int(cid)
        bn = (bn or "").strip()
        kalan_d = _d(kalan)
        tutar_d = _d(tutar)
        if yon == "alacak":
            if kalan_d >= 0:
                continue
            acik = -kalan_d
            brut = abs(tutar_d) if tutar_d != 0 else acik
        else:
            if kalan_d <= 0:
                continue
            acik = kalan_d
            brut = abs(tutar_d) if tutar_d != 0 else acik
        kapanan = max(SIFIR, brut - acik)
        if mahsup.get(int(hid), SIFIR) > 0:
            kapanan = max(kapanan, mahsup[int(hid)])
        kod, ad, _tur = b.cariler.get(cid, ("", "", ""))
        kaynak = TEDARIKCI_ACIK_ALACAK if yon == "alacak" else TEDARIKCI_ACIK_BORC
        kalemler.append(
            _kalem(
                kaynak,
                acik,
                belge_no=bn or kod,
                tarih=tarih or b.d,
                cari=ad,
                cari_id=cid,
                aciklama=(
                    "Firmamızın tedarikçilere olan açık borcu"
                    if yon == "alacak"
                    else "Ön ödeme / fazla ödeme — mahsup edilmemiş kalan"
                ),
                kapanan_tutar=_q2(kapanan),
                acik_kalan_tutar=_q2(acik),
                fis_id=int(hid),
                fis_tur="satis_hareketi",
            )
        )

    for iid, cid, bn, tarih, islem_turu, borc, alacak, aciklama in islemler:
        cid = int(cid)
        bn = (bn or "").strip()
        if bn and (cid, bn) in sh_belge:
            continue
        borc_d, alacak_d = _d(borc), _d(alacak)
        # Ödeme / avans: tedarikçide borc yazılır → bize alacak (açık borç yönü)
        if yon == "borc":
            net = borc_d - alacak_d
            if net <= 0:
                continue
            acik = net
        else:
            net = alacak_d - borc_d
            if net <= 0:
                continue
            acik = net
        kod, ad, _tur = b.cariler.get(cid, ("", "", ""))
        kaynak = TEDARIKCI_ACIK_ALACAK if yon == "alacak" else TEDARIKCI_ACIK_BORC
        kalemler.append(
            _kalem(
                kaynak,
                acik,
                belge_no=bn or kod,
                tarih=tarih or b.d,
                cari=ad,
                cari_id=cid,
                yontem=(islem_turu or "").strip(),
                aciklama=(aciklama or "").strip()
                or (
                    "Firmamızın tedarikçilere olan açık borcu"
                    if yon == "alacak"
                    else "Ön ödeme / fazla ödeme — mahsup edilmemiş kalan"
                ),
                kapanan_tutar=None,
                acik_kalan_tutar=None,
                fis_id=int(iid),
                fis_tur="cari_islem",
            )
        )

    kalemler.sort(key=lambda x: (-x["tutar"], x.get("cari") or "", x.get("belge_no") or ""))
    return kalemler


def tedarikci_acik_bolumu(b: _Baglam, bakiyeler: dict[int, Decimal] | None, cari_notlari: list[str]) -> dict:
    """Cari özet: müşteri borçları (B) + tedarikçi alacakları (A); ön/fazla ödeme ayrı tutulur.

    Toplamlar cari listesi ``liste_bakiyeleri`` ile aynıdır.
    Müşteri alacak / tedarikçi ön ödeme bu iki ana toplama mahsup edilmez.
    Döküm fiş kimliğiyle bir kez; mahsup edilen ve açık kalan ayrı sütunlarda.
    """
    _ = bakiyeler  # ödeme yükü için hesaplanmış olabilir; cari listesini kullanır
    try:
        ted_liste = _tedarikci_liste_bakiyeleri(b)
        mus_liste = _musteri_liste_bakiyeleri(b)
    except Exception as hata:  # noqa: BLE001
        return _bolum(
            HATA,
            mesaj=f"Cari bakiyeleri hesaplanamadı: {hata}",
            tarih=b.d,
            notlar=list(cari_notlari),
        )

    alacak_cids = {cid for cid, bak in ted_liste.items() if bak < 0}
    borc_cids = {cid for cid, bak in ted_liste.items() if bak > 0}
    musteri_borc_cids = {cid for cid, bak in mus_liste.items() if bak > 0}
    musteri_alacak_cids = {cid for cid, bak in mus_liste.items() if bak < 0}

    # Cari bazlı özet (liste toplamı); dökümde fiş ayrıntısı
    alacak_ozet = []
    for cid in alacak_cids:
        bak = ted_liste[cid]
        kod, ad, _tur = b.cariler[cid]
        alacak_ozet.append(
            _kalem(
                TEDARIKCI_ACIK_ALACAK,
                -bak,
                belge_no=kod,
                tarih=b.bugun,
                cari=ad,
                cari_id=cid,
                cari_kodu=kod,
                fis_tur="cari_bakiye",
                yontem="A",
                aciklama="Tedarikçi alacağı (A) — firmamızın tedarikçiye borcu",
                acik_kalan_tutar=_q2(-bak),
            )
        )
    alacak_ozet.sort(key=lambda x: -x["tutar"])

    borc_ozet = []
    for cid in borc_cids:
        bak = ted_liste[cid]
        kod, ad, _tur = b.cariler[cid]
        borc_ozet.append(
            _kalem(
                TEDARIKCI_ACIK_BORC,
                bak,
                belge_no=kod,
                tarih=b.bugun,
                cari=ad,
                cari_id=cid,
                cari_kodu=kod,
                fis_tur="cari_bakiye",
                yontem="B",
                aciklama="Tedarikçi borcu (B) — ön / fazla ödeme",
                acik_kalan_tutar=_q2(bak),
            )
        )
    borc_ozet.sort(key=lambda x: -x["tutar"])

    musteri_ozet = []
    for cid in musteri_borc_cids:
        bak = mus_liste[cid]
        kod, ad, _tur = b.cariler[cid]
        musteri_ozet.append(
            _kalem(
                MUSTERI_BORC,
                bak,
                belge_no=kod,
                tarih=b.bugun,
                cari=ad,
                cari_id=cid,
                cari_kodu=kod,
                fis_tur="cari_bakiye",
                yontem="B",
                aciklama="Müşteri borcu (B) — müşterinin firmamıza borcu",
                acik_kalan_tutar=_q2(bak),
            )
        )
    musteri_ozet.sort(key=lambda x: -x["tutar"])

    musteri_alacak_ozet = []
    for cid in musteri_alacak_cids:
        bak = mus_liste[cid]
        kod, ad, _tur = b.cariler[cid]
        musteri_alacak_ozet.append(
            _kalem(
                MUSTERI_ALACAK,
                -bak,
                belge_no=kod,
                tarih=b.bugun,
                cari=ad,
                cari_id=cid,
                cari_kodu=kod,
                fis_tur="cari_bakiye",
                yontem="A",
                aciklama="Müşteri alacağı (A) — firmamızın müşteriye borcu / avans",
                acik_kalan_tutar=_q2(-bak),
            )
        )
    musteri_alacak_ozet.sort(key=lambda x: -x["tutar"])

    alacak_fis = _tedarikci_fis_dokumu(b, alacak_cids, yon="alacak")
    borc_fis = _tedarikci_fis_dokumu(b, borc_cids, yon="borc")

    toplam_alacak = _q2(sum((x["tutar"] for x in alacak_ozet), SIFIR))
    toplam_borc = _q2(sum((x["tutar"] for x in borc_ozet), SIFIR))
    toplam_musteri = _q2(sum((x["tutar"] for x in musteri_ozet), SIFIR))
    toplam_musteri_alacak = _q2(sum((x["tutar"] for x in musteri_alacak_ozet), SIFIR))

    kapsam = "Aktif cariler · bugünün cari listesi bakiyesi"
    if b.sube_id is not None:
        kapsam += " · şube filtresi uygulanmaz (cari kayıtlarında şube yok)"

    notlar = [
        "Rapor tarihinden bağımsız, bugünün cari listesi bakiyesidir; ödeme yüküne eklenmez.",
        "Müşteri borçları (B) / alacakları (A) ve tedarikçi alacakları (A) / borçları (B) ayrı satırlardır; birbirinden düşülmez.",
        "Cari bakiye özeti, tek tek faturaların kapanma durumunu göstermez.",
        kapsam,
    ] + list(cari_notlari)

    durum = HAZIR if (alacak_ozet or borc_ozet or musteri_ozet or musteri_alacak_ozet) else BOS
    return _bolum(
        durum,
        tarih=b.bugun,
        # Geriye dönük: eski tek toplam = açık alacak (firmamızın borcu)
        toplam=toplam_alacak,
        adet=len(alacak_ozet),
        kalemler=alacak_ozet,
        kapsam=kapsam,
        musteri_borc={
            "toplam": toplam_musteri,
            "adet": len(musteri_ozet),
            "kalemler": musteri_ozet,
            "aciklama": "Müşterilerin firmamıza olan borcu",
            "yon": "B",
        },
        musteri_alacak={
            "toplam": toplam_musteri_alacak,
            "adet": len(musteri_alacak_ozet),
            "kalemler": musteri_alacak_ozet,
            "aciklama": "Firmamızın müşterilere olan borcu / avans",
            "yon": "A",
        },
        tedarikci_alacak={
            "toplam": toplam_alacak,
            "adet": len(alacak_ozet),
            "kalemler": alacak_ozet,
            "fis_kalemler": alacak_fis,
            "aciklama": "Firmamızın tedarikçilere olan borcu",
            "yon": "A",
        },
        tedarikci_borc={
            "toplam": toplam_borc,
            "adet": len(borc_ozet),
            "kalemler": borc_ozet,
            "fis_kalemler": borc_fis,
            "aciklama": "Tedarikçiye ön / fazla ödeme",
            "yon": "B",
        },
        acik_alacak={
            "toplam": toplam_alacak,
            "adet": len(alacak_ozet),
            "kalemler": alacak_ozet,
            "fis_kalemler": alacak_fis,
            "aciklama": "Firmamızın tedarikçilere olan açık borcu",
        },
        acik_borc={
            "toplam": toplam_borc,
            "adet": len(borc_ozet),
            "kalemler": borc_ozet,
            "fis_kalemler": borc_fis,
            "aciklama": "Ön ödeme / fazla ödemenin mahsup edilmemiş kısmı",
        },
        notlar=notlar,
    )


def borc_bolumu(b: _Baglam, bakiyeler: dict[int, Decimal] | None, cari_notlari: list[str]) -> dict:
    from database.models.cek_senet import CekSenetEvrak

    uyarilar: list[str] = []
    notlar: list[str] = list(cari_notlari)
    eksik: list[str] = []
    kalemler: list[dict] = []
    satir_durum: dict[str, str] = {}
    borc: dict[str, Decimal | None] = {}

    # Kasa / banka kaynaklı borçlar (D itibarıyla; tarihsel hesaplanabilir)
    from database.kmh_ay_sonu_plan_service import planlari_hesapla, tl_mi

    hesaplar = b.hesaplar()
    kmh_plan = planlari_hesapla(
        b.d, session=b.s, bakiyeler=b.finans_bakiyeleri(), hesaplar=hesaplar
    )
    kmh_ids = {int(r["hesap_id"]) for r in kmh_plan["satirlar"]}
    for r in kmh_plan["satirlar"]:
        if not tl_mi(r):
            uyarilar.append(
                f"{r['hesap_adi']}: {r['para_birimi']} KMH borcu TL ödeme yüküne katılmadı."
            )
            continue
        kalemler.append(_kalem(
            TAKVIM_ADI[KMH], r["acik_borc"], belge_no=r["hesap_adi"], vade=r["plan_tarihi"],
            cari=r["banka_adi"] or "",
            aciklama=(
                f"{r['etiket']} · {r['durum']} · "
                f"banka vadesi yok (plan tarihi hukuki vade değildir)"
            ),
            satir=KMH, hesap_id=r["hesap_id"], gercek_borc=True, kmh_anahtar=r["anahtar"],
        ))
    for hid, bakiye in b.finans_bakiyeleri().items():
        h = hesaplar[hid]
        sinif = hesap_sinifi(h)
        if bakiye >= 0 or sinif in ("KASA", "POS", "YATIRIM", "BORC_HESABI", "MUTABAKAT"):
            continue
        if hid in kmh_ids or sinif == "KMH":
            continue
        kalemler.append(_kalem("Diğer banka borçları", -bakiye, belge_no=h.hesap_adi, vade=None,
                               cari=h.banka_adi or "", aciklama="Eksi mevduat bakiyesi; KMH kaynağı yok",
                               satir=DIGER))
    satir_durum[KMH] = HAZIR
    borc["kmh"] = _q2(sum((k["tutar"] for k in kalemler if k.get("satir") == KMH), SIFIR))
    borc["diger_banka"] = _q2(sum((k["tutar"] for k in kalemler if k.get("satir") == DIGER), SIFIR))
    borc["kmh_plan"] = kmh_plan
    eksi_mevduat = sum(1 for k in kalemler if k.get("satir") == DIGER)
    if eksi_mevduat:
        uyarilar.append(f"Doğrulanamayan kaynak: {eksi_mevduat} banka hesabı eksi bakiyede "
                        f"(toplam {_tl(borc['diger_banka'])}). Finans ekranındaki bakiyeyle aynıdır; KMH / kredi "
                        f"kaynağı bulunamadığı için vadesiz 'Diğer banka borçları' olarak gösterildi. Açılış "
                        f"bakiyeleri ve aktarılan hareketler kontrol edilmeli.")
    if any(k.get("satir") == KMH for k in kalemler):
        notlar.append("KMH: kullanılan tutar bu ay sonuna planlandı (yalnız gösterim tarihi); kayıtlı KMH faizi "
                      "kaynağı yok, kullanılmamış limit varlık sayılmaz.")

    def kaynak(ad, fn, *, tarihsel_izin: bool = False):
        if b.gecmis and not tarihsel_izin:
            satir_durum[ad] = TARIHSEL_YOK
            eksik.append(TAKVIM_ADI[ad])
            return None
        try:
            return fn()
        except Exception as hata:  # noqa: BLE001
            satir_durum[ad] = HATA
            eksik.append(TAKVIM_ADI[ad])
            uyarilar.append(f"{TAKVIM_ADI[ad]}: {hata}")
            return None

    # Kredi / KK / sabit: T itibarıyla ödeme-kapama — geçmiş raporda da hesaplanır.
    # Verilen çek: kalan_tutar güncel damga; T asof geçmişi yok → geçmişte eksik bırakılır.
    r = kaynak(KREDI, lambda: _kredi_kalemleri(b), tarihsel_izin=True)
    if r is not None:
        kalemler += [{**k, "satir": KREDI} for k in r[0]]
        borc["kredi"] = r[1]
        uyarilar += r[2]
        borc["odenmis_kredi_kalemleri"] = [
            {**k, "satir": KREDI} for k in (r[3] if len(r) > 3 else [])
        ]
        satir_durum[KREDI] = HAZIR
    else:
        borc["kredi"] = None
        borc["odenmis_kredi_kalemleri"] = []
    r = kaynak(KK, lambda: _kart_kalemleri(b), tarihsel_izin=True)
    if r is not None:
        kalemler += [{**k, "satir": KK} for k in r[0]]
        borc["kart"] = r[1]
        notlar += r[2]
        satir_durum[KK] = HAZIR
    else:
        borc["kart"] = None

    if bakiyeler is None:
        borc["musteri_avans"] = None
        eksik.append("Müşteri avansları")
    else:
        borc["musteri_avans"] = _q2(-sum((v for c, v in bakiyeler.items() if v < 0 and b.musteri_mi(c)), SIFIR))

    def sabit():
        from database import sabit_gider_service as sg

        if not sg.okuma_izni():
            satir_durum[SABIT] = YETKISIZ
            return []
        return [x for x in sg.takvim_kalemleri(b.s, b.d)]

    sabit_donemler = kaynak(SABIT, sabit, tarihsel_izin=True) or []
    if satir_durum.get(SABIT) is None:
        satir_durum[SABIT] = HAZIR
    sabit_bagli = []
    for x in sabit_donemler:
        if x["kalan"] > 0:
            kalemler.append(_kalem(TAKVIM_ADI[SABIT], x["kalan"], belge_no=f"{x['yil']}-{x['ay']:02d}",
                                   vade=x["vade"], cari=x["plan_adi"], tahmini=x["tahmini"], gercek_borc=False,
                                   aciklama=f"{x['kategori_adi']} · dönem {x['ay']:02d}.{x['yil']}"
                                            + (" · tahmini" if x["tahmini"] else ""),
                                   satir=SABIT, kategori=x["kategori_adi"], donem_id=x["donem_id"]))
        if x["faturaya_bagli"] > 0:
            sabit_bagli.append(x)

    def cekler():
        out = []
        for e in b.s.scalars(select(CekSenetEvrak).where(CekSenetEvrak.islem_yonu == "VERILEN",
                                                         CekSenetEvrak.durum.in_(VERILEN_CEK_ACIK))).all():
            if _d(e.kalan_tutar) > 0:
                out.append(_kalem("Verilen çek / senet", e.kalan_tutar, belge_no=e.portfoy_no, vade=e.vade_tarihi,
                                  tarih=e.duzenleme_tarihi, cari=b.cari_adi(e.cari_id), satir=DIGER,
                                  aciklama=f"{e.evrak_no} · {e.durum}"))
        return out

    # Çek: T günü asof kalan geçmişi yok; bugün dışı raporda güncel kalan yanıltır
    cek = kaynak(DIGER, cekler, tarihsel_izin=False)
    if cek is not None:
        kalemler += cek
        satir_durum.setdefault(DIGER, HAZIR)
        borc["cek"] = _q2(sum((k["tutar"] for k in cek), SIFIR))
    else:
        borc["cek"] = None

    d = b.d
    # Tüm belge türleri birlikte gerçek ödeme/vade tarihine göre artan sıra
    def _odeme_sira_anahtar(k: dict):
        v = k.get("vade")
        if v is None:
            return (1, date.max, "", (k.get("cari") or "").casefold(), k.get("belge_no") or "")
        return (0, v, k.get("islem_saati") or "", (k.get("cari") or "").casefold(), k.get("belge_no") or "")

    kalemler.sort(key=_odeme_sira_anahtar)
    kalemler = odeme_acik_kalemleri(kalemler)
    satirlar = []
    for kod, ad in TAKVIM_SATIRLARI:
        sec = [k for k in kalemler if k.get("satir") == kod]
        satirlar.append({"kod": kod, "ad": ad, "durum": satir_durum.get(kod, HAZIR),
                         **kova_toplamlari(sec, d), "adet": len(sec)})
    toplam = kova_toplamlari(kalemler, d)
    planlanan_ek = kova_toplamlari([k for k in kalemler if not k["gercek_borc"]], d)

    borc_satirlari = [
        ("Kredi borcu (kalan anapara + vadesi gelmiş faiz)", borc.get("kredi")),
        ("Kredi kartı borcu", borc.get("kart")),
        ("KMH kullanılan tutar", borc.get("kmh")),
        ("Müşteri avansları", borc.get("musteri_avans")),
        ("Verilen çek / senet", borc.get("cek")),
        ("Diğer banka borçları", borc.get("diger_banka")),
    ]
    gercek_borc = None if any(v is None for _a, v in borc_satirlari) else _q2(
        sum((v for _a, v in borc_satirlari), SIFIR))
    bilinen_borc = _q2(sum((v for _a, v in borc_satirlari if v is not None), SIFIR))

    notlar.append(
        "Aylık sütunlar o ayın tüm açık vadelerini toplar. "
        "Bugün sütunu bugün vadeli ve geçmiş vadeli açık ödemeleri gösterir; ay toplamına ikinci kez eklenmez. "
        "Rapor ayından önceki vadeler ile vadesiz kayıtlar aylık sütunlarda değildir."
    )
    if toplam["vadesiz"] > 0:
        uyarilar.append(
            f"Vadesiz tutar {_tl(toplam['vadesiz'])} aylara dağıtılmadı; Tamamı kayıtlı kapsamda durur."
        )
    if toplam["gecikmis"] > 0:
        notlar.append(
            f"Vadesi geçmiş açık ödemeler {_tl(toplam['gecikmis'])} Bugün sütununda Gecikmiş olarak durur; "
            "ay toplamına ikinci kez eklenmez."
        )
    if any(k["tahmini"] for k in kalemler):
        notlar.append("Ödeme yükü, henüz kesinleşmemiş ekstre veya sabit gider tahmini içerebilir.")
    if sabit_donemler and not b.gecmis:
        aylar = sorted({(x["yil"], x["ay"]) for x in sabit_donemler})
        notlar.append("Sabit gider planlanan aylar: " + ", ".join(f"{a:02d}.{y}" for y, a in aylar)
                      + ". Üçüncü aydan sonrası üretilmez; Tamamı kayıtlı kapsamdır.")
    if sabit_bagli:
        notlar.append("Faturası oluşmuş sabit gider dönemleri bu tabloda değil, tedarikçi açık borcunda izlenir: "
                      + ", ".join(f"{x['plan_adi']} {x['ay']:02d}.{x['yil']} ({_tl(x['faturaya_bagli'])})"
                                  for x in sabit_bagli[:5]))
    notlar.append("Tedarikçi açık cari borcu bu tabloya ve ödeme yükü toplamlarına eklenmez; ayrı başlıkta "
                  "gösterilir. Tedarikçiye verilen çek / senet 'Diğer kayıtlı ödemeler'de kalır.")
    notlar.append("Müşteriden alınıp ciro edilen çeklerin şarta bağlı riski borca eklenmez.")
    notlar.append(
        "Kredi taksitleri ve kredi kartı ekstreleri seçilen rapor tarihi (T) sonuna kadar geçerli "
        "ödemelerle hesaplanır; T sonrası kapama o günün borcunu kapatmış sayılmaz. "
        "Aynı ay içinde T sonrası vadeli mevcut borçlar aylık toplamda yer alır."
    )
    if b.gecmis:
        if "Diğer kayıtlı ödemeler" in eksik or TAKVIM_ADI.get(DIGER) in eksik:
            notlar.append(
                "Geçmiş görünümde verilen çek/senet T itibarıyla asof kalan geçmişi olmadığı için "
                "eksik bırakıldı; kredi ve kart T günü ödemeleriyle hesaplandı."
            )
        elif eksik:
            notlar.append(
                "Geçmiş görünümde bazı ödeme kaynakları henüz T itibarıyla hesaplanamadı: "
                + ", ".join(eksik)
            )
    # Ana kaynaklar (kredi/kart) T asof hazırsa kısmi eksik = EKSIK; hepsi tarihsel yoksa TARIHSEL_YOK
    if not eksik:
        durum = HAZIR
    elif satir_durum.get(KREDI) == HAZIR or satir_durum.get(KK) == HAZIR:
        durum = EKSIK
    elif any(st == TARIHSEL_YOK for st in satir_durum.values()):
        durum = TARIHSEL_YOK
    else:
        durum = EKSIK
    return _bolum(durum, satirlar=satirlar, toplam=toplam, planlanan_ek=planlanan_ek, kalemler=kalemler,
                  borc_satirlari=borc_satirlari, kmh=borc.get("kmh"), kmh_plan=borc.get("kmh_plan"),
                  gercek_borc=gercek_borc, bilinen_borc=bilinen_borc, eksik=eksik, uyarilar=uyarilar,
                  notlar=notlar, sabit_donemler=sabit_donemler)


def mutabakat_bolumu(b: _Baglam) -> dict:
    """Kaynak eşleştirmesi bekleyen hesaplar. Banka, KMH ve likit toplamlara girmez."""
    kalemler = []
    for hid, bakiye in b.finans_bakiyeleri().items():
        h = b.hesaplar()[hid]
        if hesap_sinifi(h) != "MUTABAKAT" or bakiye == 0:
            continue
        yon = "alacak" if bakiye < 0 else "borç"
        kalemler.append(_kalem(
            "Mutabakat bekleyen",
            abs(bakiye),
            belge_no=(h.hesap_adi or "").strip(),
            aciklama=(
                f"Hesap bakiyesi {_tl(bakiye)} ({yon}). "
                "Banka/KMH borcuna ve kullanılabilir banka bakiyesine eklenmez."
            ),
            gercek_borc=False,
            hesap_id=int(hid),
            belge_turu="finans_hesap",
            bakiye=bakiye,
        ))
    toplam = _q2(sum((k["tutar"] for k in kalemler), SIFIR))
    return _bolum(
        HAZIR if kalemler else BOS,
        toplam=toplam,
        kalemler=kalemler,
        notlar=[
            "Bu tutarlar banka, KMH ve kullanılabilir bakiye toplamlarının dışındadır. "
            "Kaynak bulunduğunda yalnız bu hesap kapatılır; banka girişi ikinci kez yazılmaz.",
        ],
    )


# ----------------------------------------------------------------------------- varlıklar
LIKIT_KAYNAKLAR = frozenset({"Kasa", "Banka mevduatı", "KMH", "POS", "Yatırım"})
_LIKIT_SIRA = {"Kasa": 0, "Banka mevduatı": 1, "KMH": 1, "POS": 2, "Yatırım": 3}


def _likit_hesap_kalemi(
    kaynak: str,
    tutar,
    h,
    hid: int,
    *,
    yontem: str,
    para_birimi: str = "TRY",
    doviz_bakiye=None,
) -> dict:
    """Likit ayrıntı satırı: tür, hesap adı/no, banka, TL tutar; hesap_id ile hareket açılır."""
    hesap_no = (getattr(h, "hesap_no", None) or "").strip()
    hesap_adi = (getattr(h, "hesap_adi", None) or "").strip()
    # 99999 / 999999 kaynakta yer tutucu; hesap kimliği değildir.
    yer_tutucu = hesap_no in {"99999", "999999", "0"}
    belge = hesap_adi if (not hesap_no or yer_tutucu) else hesap_no
    aciklama_parca = []
    if hesap_no and not yer_tutucu and hesap_adi and hesap_no != hesap_adi:
        aciklama_parca.append(hesap_adi)
    pb = (para_birimi or "TRY").upper()
    if pb != "TRY" and doviz_bakiye is not None:
        aciklama_parca.append(f"{pb} {_d(doviz_bakiye):,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
    elif pb != "TRY":
        aciklama_parca.append(pb)
    kalem = _kalem(
        kaynak,
        tutar,
        belge_no=belge,
        cari=(getattr(h, "banka_adi", None) or "") if kaynak != "Kasa" else (hesap_adi if hesap_no else ""),
        yontem=yontem,
        aciklama=" · ".join(aciklama_parca),
        gercek_borc=False,
        hesap_id=int(hid),
        para_birimi=pb,
        belge_turu="finans_hesap",
    )
    kalem["hesap_bakiye"] = _q2(tutar)
    kalem["likit_katki"] = _q2(tutar)
    return kalem


def _hesap_varliklari(b: _Baglam) -> tuple[Decimal, Decimal, list[dict], list[str]]:
    """Likit katkı, kalemler ve uyarılar (D sonu bakiyeleri).

    Katkı: kasa, pozitif mevduat/KMH ve yatırım ile bankaya henüz geçmemiş net POS
    alacağı. POS hareket bakiyesi ve pasif hesaplar toplama girmez. Kredi kartı
    borcu / limiti bu fonksiyonda varlık sayılmaz.
    """
    from database.finans_service import FinansService
    from database.hesap_siralama import dogal_belge_anahtar

    uyarilar = []
    kalemler = []
    hesaplar = b.hesaplar()
    kasa_banka = SIFIR
    # Tek sorgu: tüm POS açık alacakları (hesap başına N+1 yok)
    pos_by_hesap = FinansService.pos_aktif_alacak_haritalari().get("by_pos_hesap") or {}
    for hid, bakiye in b.finans_bakiyeleri().items():
        h = hesaplar[hid]
        if getattr(h, "aktif", True) is False:
            continue
        sinif = hesap_sinifi(h)
        pb = (getattr(h, "para_birimi", None) or "TRY").strip().upper() or "TRY"
        if sinif == "KASA":
            if bakiye < 0:
                uyarilar.append(f"{h.hesap_adi}: kasa bakiyesi eksi ({_tl(bakiye)}) — kayıt hatası; varlığa katılmadı.")
                continue
            if bakiye == 0:
                continue
            if pb != "TRY":
                # Farklı PB tutarları TL özetine eklenmez (birleşik TL hesabıyla ikinci kez sayılmaz)
                tl_kayit = FinansService.tl_kayit_bakiyesi(h)
                uyarilar.append(
                    f"{h.hesap_adi}: {pb} {bakiye:,.2f} (TL kayıt {tl_kayit:,.2f}); "
                    "likit TRY toplamına katılmadı."
                )
                continue
            kasa_banka += bakiye
            kalemler.append(_likit_hesap_kalemi(
                "Kasa", bakiye, h, hid, yontem="Kasa", para_birimi=pb, doviz_bakiye=None,
            ))
        elif sinif in ("BANKA", "KMH") and bakiye > 0:
            if pb != "TRY":
                tl_kayit = FinansService.tl_kayit_bakiyesi(h)
                uyarilar.append(
                    f"{h.hesap_adi}: {pb} {bakiye:,.2f} (TL kayıt {tl_kayit:,.2f}); "
                    "likit TRY toplamına katılmadı."
                )
                continue
            kaynak = "KMH" if sinif == "KMH" else "Banka mevduatı"
            kasa_banka += bakiye
            kalemler.append(_likit_hesap_kalemi(
                kaynak, bakiye, h, hid, yontem=sinif, para_birimi=pb, doviz_bakiye=None,
            ))
        elif sinif == "YATIRIM":
            if bakiye == 0:
                continue
            if pb != "TRY":
                tl_kayit = FinansService.tl_kayit_bakiyesi(h)
                uyarilar.append(
                    f"{h.hesap_adi}: {pb} {bakiye:,.2f} (TL kayıt {tl_kayit:,.2f}); "
                    "yatırım likit TRY toplamına katılmadı."
                )
                continue
            katki = bakiye if bakiye > 0 else SIFIR
            kasa_banka += katki
            banka = (getattr(h, "banka_adi", None) or "").strip()
            ad = (h.hesap_adi or "").strip()
            kalem = _likit_hesap_kalemi(
                "Yatırım", katki, h, hid, yontem="Yatırım", para_birimi=pb, doviz_bakiye=None,
            )
            kalem["hesap_bakiye"] = _q2(bakiye)
            kalem["likit_katki"] = _q2(katki)
            iliski = f"{banka} yatırım hesapları / {ad}" if banka else ad
            kalem["aciklama"] = " · ".join(
                p for p in (iliski, "mevduat değil", kalem.get("aciklama") or "") if p
            )
            kalemler.append(kalem)
        elif sinif == "POS":
            # Açık net alacak (PosValor). Hareket bakiyesi bankaya geçmiş parayı tekrar saymaz.
            acik = _q2((pos_by_hesap.get(int(hid)) or {}).get("net") or 0)
            ledger = _q2(bakiye)
            if ledger == 0 and acik == 0:
                continue
            katki = acik if acik > 0 and pb == "TRY" else SIFIR
            if pb != "TRY":
                uyarilar.append(f"{h.hesap_adi}: {pb} POS bakiyesi likit TRY toplamına katılmadı.")
            kasa_banka += katki
            if acik > 0 and abs(ledger - acik) > Decimal("0.01"):
                fark_not = f"fark {_tl(ledger - acik)} tarihî/kapanmış — likit katkı yalnız açık net"
            elif acik == 0:
                fark_not = "açık net POS alacağı 0 — hareket bakiyesi likide katılmaz"
            elif acik < 0:
                fark_not = "açık net eksi — likide katılmaz"
            else:
                fark_not = "açık net ile hareket bakiyesi aynı"
            kalem = _kalem(
                "POS",
                katki,
                belge_no=(h.hesap_adi or "").strip(),
                cari=(h.banka_adi or ""),
                yontem="POS",
                aciklama=(
                    f"Hesap bakiyesi {_tl(ledger)} · açık net POS alacağı {_tl(acik)} · "
                    f"likit katkı {_tl(katki)} · {fark_not}"
                ),
                gercek_borc=False,
                hesap_id=int(hid),
                belge_turu="finans_hesap",
                para_birimi=pb,
            )
            kalem["hesap_bakiye"] = ledger
            kalem["likit_katki"] = katki
            kalem["acik_pos"] = acik
            kalemler.append(kalem)
    kalemler.sort(
        key=lambda k: (
            _LIKIT_SIRA.get(k.get("kaynak") or "", 9),
            dogal_belge_anahtar(k.get("belge_no") or "") or (),
            int(k.get("hesap_id") or 0),
        )
    )
    return _q2(kasa_banka), SIFIR, kalemler, uyarilar


def likit_bolumu(b: _Baglam) -> dict:
    """Üst özetteki likit varlık: kasa, mevduat/KMH, açık net POS ve yatırım."""
    kasa_banka, _pos, kalemler, uyarilar = _hesap_varliklari(b)
    kalemler = [x for x in kalemler if x["kaynak"] in LIKIT_KAYNAKLAR]
    # Kart tutarı ile ayrıntı satır toplamı aynı kaynaktan; sapma varsa uyarı (hesap hatası değil).
    satir_toplam = _q2(sum((x["tutar"] for x in kalemler), SIFIR))
    if satir_toplam != kasa_banka:
        uyarilar.append(
            f"Likit satır toplamı {_tl(satir_toplam)} kart tutarı {_tl(kasa_banka)} ile uyuşmuyor."
        )
    grup: dict[str, Decimal] = {}
    for x in kalemler:
        grup[x["kaynak"]] = _q2(grup.get(x["kaynak"], SIFIR) + _d(x["tutar"]))
    return _bolum(
        HAZIR if kalemler else BOS,
        likit=kasa_banka,
        kasa_banka=kasa_banka,
        kalemler=kalemler,
        grup_katki=grup,
        uyarilar=uyarilar,
        notlar=[
            "Likit varlığa dahil toplam: kasa, mevduat/KMH, bankaya geçmemiş açık net POS alacağı ve yatırım. "
            "POS hareket bakiyesi, kredi kartı borcu ve limiti dahil değildir. Blokaj bilgisi yok.",
        ],
    )


def varlik_bolumu(b: _Baglam, bakiyeler: dict[int, Decimal] | None, stok_izni: bool) -> dict:
    """Varlıklar ve finansal durum yeniden tasarlanana kadar GİRİŞ ekranında gösterilmez."""
    from database.models.cek_senet import CekSenetEvrak

    notlar, eksik = [], []
    kasa_banka, diger, kalemler, uyarilar = _hesap_varliklari(b)

    stok = None
    stok_durum = HAZIR
    stok_notlari = []
    if not stok_izni:
        stok_durum = YETKISIZ
        eksik.append("Toplam stok maliyeti")
    else:
        try:
            from database.stok_rapor_service import degerleme

            dg = degerleme(tarih=b.d, kapsam="tumu")
            stok = dg["toplam_maliyet"]
            if dg["eksik_satir"] or dg["negatif_satir"]:
                stok_notlari.append(f"Stok: {dg['eksik_satir']} eksik maliyetli, {dg['negatif_satir']} negatif "
                                    "satır değere katılmadı.")
            stok_notlari.append(f"Stok değeri {dg['yontem']} ile, KDV eklenmeden.")
            if stok is None:
                stok_durum = YETKISIZ
                eksik.append("Toplam stok maliyeti")
        except Exception as hata:  # noqa: BLE001
            stok_durum = HATA
            eksik.append("Toplam stok maliyeti")
            uyarilar.append(f"Stok değerlemesi: {hata}")
    notlar += stok_notlari

    if bakiyeler is None:
        alacak = None
        eksik.append("Müşteri alacakları")
    else:
        alacak = _q2(sum((v for c, v in bakiyeler.items() if v > 0 and b.musteri_mi(c)), SIFIR))
        # Tedarikçi avansı: net > 0 (tedarikçi bize borçlu / peşin ödeme)
        ted_avans = _q2(sum((v for c, v in bakiyeler.items() if v > 0 and b.tedarikci_mi(c)), SIFIR))
        if ted_avans:
            diger += ted_avans
            kalemler.append(_kalem("Tedarikçi avansları", ted_avans, yontem="Diğer varlık", gercek_borc=False))
    cek_durum = HAZIR
    if b.gecmis:
        cek_durum = TARIHSEL_YOK
        notlar.append("Portföydeki alınan çek / senet geçmiş tarih için hesaplanmaz; diğer varlıklara katılmadı.")
    else:
        cek = SIFIR
        for e in b.s.scalars(select(CekSenetEvrak).where(CekSenetEvrak.islem_yonu == "ALINAN",
                                                         CekSenetEvrak.durum.in_(ALINAN_CEK_ELDE))).all():
            if _d(e.kalan_tutar) > 0:
                cek += _d(e.kalan_tutar)
                kalemler.append(_kalem("Portföydeki alınan çek / senet", e.kalan_tutar, belge_no=e.portfoy_no,
                                       vade=e.vade_tarihi, cari=b.cari_adi(e.cari_id), yontem="Diğer varlık",
                                       gercek_borc=False))
        diger += cek
    diger = _q2(diger)

    parcalar = {"kasa_banka": kasa_banka, "stok": stok, "alacak": alacak, "diger": diger}
    toplam = None if any(v is None for v in parcalar.values()) else _q2(sum(parcalar.values(), SIFIR))
    bilinen = _q2(sum((v for v in parcalar.values() if v is not None), SIFIR))
    notlar.append("Blokaj bilgisi kaynağı yok: likit tutar kasa, mevduat/KMH, açık net POS ve yatırımdır; kesin "
                  "kullanılabilir para değildir. Kredi kartı ve krediler defter hesapları varlığa katılmaz.")
    notlar.append("Duran varlık, vergi ve diğer bilanço hesapları izlenen varlık kapsamı dışındadır.")
    durum = HAZIR if not eksik else EKSIK
    if cek_durum == TARIHSEL_YOK:
        durum = TARIHSEL_YOK if durum == HAZIR else durum
    return _bolum(durum, kasa_banka=kasa_banka, likit=kasa_banka, likit_etiket="Likit varlığa dahil toplam",
                  stok=stok, stok_durum=stok_durum, alacak=alacak, diger=diger, toplam=toplam, bilinen=bilinen,
                  kalemler=kalemler, eksik=eksik, uyarilar=uyarilar, notlar=notlar, cek_durum=cek_durum)


def karsilama_orani(likit, odeme, *, likit_durum: str | None = None, odeme_durum: str | None = None) -> dict:
    """Likit varlıklar / bu ay ödenecek toplam × 100. Tutarlar önce yuvarlanmaz.

    Yüzde, gösterimde iki ondalıktır. %40 değeri 0,40'ın ikinci kez 100 ile çarpımı değildir.
    Eksik/kısmi ödeme kapsamındayken ana karşılama oranı kesinmiş gibi sunulmaz.
    """
    if likit_durum in (YETKISIZ, HATA) or odeme_durum in (YETKISIZ, HATA):
        return {
            "durum": "hesaplanamadi",
            "yuzde": None,
            "satir": "Bu ayki ödemeleri karşılama: Hesaplanamadı",
            "formul": "Likit varlıklar veya bu ay ödenecek toplam yüklenemedi.",
        }
    if likit is None or odeme is None:
        return {
            "durum": "yukleniyor",
            "yuzde": None,
            "satir": "Bu ayki ödemeleri karşılama: Veriler yükleniyor",
            "formul": "",
        }
    likit_d = _d(likit)
    odeme_d = _d(odeme)
    if odeme_durum in (EKSIK, TARIHSEL_YOK):
        return {
            "durum": "eksik_kapsam",
            "yuzde": None,
            "likit": _q2(likit_d),
            "odeme": _q2(odeme_d),
            "satir": "Bu ayki ödemeleri karşılama: Bilinen ödemeler — eksik kapsam",
            "formul": (
                f"Likit {_tl(likit_d)} / bilinen ödeme {_tl(odeme_d)} "
                "(eksik kaynak varken kesin karşılama oranı değildir)"
            ),
        }
    if odeme_d < 0:
        return {
            "durum": "odeme_negatif",
            "yuzde": None,
            "likit": likit_d,
            "odeme": odeme_d,
            "satir": "Bu ayki ödemeleri karşılama: Ödeme toplamını kontrol edin",
            "formul": f"{_tl(likit_d)} / {_tl(odeme_d)}",
        }
    if odeme_d == 0:
        return {
            "durum": "odeme_yok",
            "yuzde": None,
            "likit": likit_d,
            "odeme": odeme_d,
            "satir": "Bu ayki ödemeleri karşılama: Bu ay ödeme yok",
            "formul": f"{_tl(likit_d)} / {_tl(odeme_d)}",
        }
    ham = (likit_d / odeme_d) * Decimal("100")
    yuzde = ham.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    metin = f"%{yuzde:.2f}".replace(".", ",")
    return {
        "durum": "hazir",
        "yuzde": yuzde,
        "likit": _q2(likit_d),
        "odeme": _q2(odeme_d),
        "satir": f"Bu ayki ödemeleri karşılama: {metin}",
        "formul": f"{_tl(likit_d)} / {_tl(odeme_d)} × 100 = {metin}",
    }


def finansal_durum(varlik: dict, borc: dict) -> dict:
    etiketler = []
    toplam_varlik = varlik.get("toplam")
    gercek_borc = borc.get("gercek_borc")
    top = borc.get("toplam") or {}
    if borc.get("durum") in (TARIHSEL_YOK, YETKISIZ, HATA):
        yuk = None
    elif all(k in top for k in ("ay1", "ay2", "ay3")):
        yuk = _q2(sum((_d(top[k]) for k in ("ay1", "ay2", "ay3")), SIFIR))
    else:
        yuk = top.get("ay3")
    if borc.get("eksik"):
        yuk = None
    likit = varlik.get("likit")
    if borc.get("toplam", {}).get("vadesiz", SIFIR) > 0:
        etiketler.append("Vade eksik")
    if varlik.get("eksik") or borc.get("eksik"):
        etiketler.append("Eksik veri")
    if any(k.get("tahmini") for k in borc.get("kalemler", [])):
        etiketler.append("Tahmin içerir")

    def fark(a, c):
        return None if a is None or c is None else _q2(a - c)

    net = fark(toplam_varlik, gercek_borc)
    sonuc = {
        "net_varlik": net,
        "uc_ay_fark": fark(toplam_varlik, yuk),
        "likit_fark": fark(likit, yuk),
        "likit_etiket": "Kasa ve mevduat karşılama farkı",
        "toplam_varlik": toplam_varlik, "gercek_borc": gercek_borc, "uc_ay_yuk": yuk, "likit": likit,
        "bilinen_varlik": varlik.get("bilinen"), "bilinen_borc": borc.get("bilinen_borc"),
        "etiketler": etiketler,
    }
    durum = HAZIR if None not in (net, sonuc["uc_ay_fark"], sonuc["likit_fark"]) else EKSIK
    if TARIHSEL_YOK in (varlik.get("durum"), borc.get("durum")):
        durum = TARIHSEL_YOK
    notlar = ["İzlenen net varlık resmî özkaynak veya net kâr değildir; ödeme takviminin faizli taksit toplamı "
              "kullanılmaz.", "Stok ve müşteri alacağı bugün harcanabilir para değildir."]
    if durum != HAZIR:
        notlar.append("Kaynağı eksik veya geçmiş tarihte hesaplanamayan kalemler nedeniyle kesin sonuç üretilmedi; "
                      "bilinen tutarlar gösterilir.")
    return _bolum(durum, **sonuc, notlar=notlar)


# ----------------------------------------------------------------------------- ana giriş
def _sabit_donem_uret(d: date, bugun: date) -> None:
    if d != bugun:
        return
    try:
        from database import sabit_gider_service as sg

        sg.donemleri_uret(bugun)
    except Exception:  # noqa: BLE001
        pass


def _kullanici_hata_mesaji(hata: BaseException) -> str:
    """Kart / durum satırı için kısa mesaj; SQL ve traceback kullanıcıya basılmaz."""
    metin = (str(hata) or hata.__class__.__name__).strip()
    dusuk = metin.lower()
    if "no such column" in dusuk or "no such table" in dusuk:
        return "Veritabanı güncellemesi gerekli"
    if "operationalerror" in hata.__class__.__name__.lower() or "operationalerror" in dusuk:
        return "Veri yüklenemedi"
    if "SQL:" in metin or "SELECT " in metin.upper() or len(metin) > 100:
        return "Veri yüklenemedi"
    return metin[:80]


def _guvenli(ad: str, fn, sureler: dict, *, yetki: bool = True):
    if not yetki:
        return _bolum(YETKISIZ, mesaj="Bu bölümü görüntüleme yetkiniz yok.")
    t0 = time.perf_counter()
    try:
        return fn()
    except Exception as hata:  # noqa: BLE001
        import logging

        logging.getLogger("giris_ozet").exception("%s hesaplanamadı", ad)
        return _bolum(HATA, mesaj=_kullanici_hata_mesaji(hata))
    finally:
        sureler[ad] = round((time.perf_counter() - t0) * 1000)


_TUM_BOLUMLER = {
    "satis", "tahsilat", "urun_grup", "alis", "odeme",
    "borc", "likit", "mutabakat", "tedarikci_acik", "bekleyen_siparis",
}


def _odeme_tutarli(b: _Baglam, net_alis: dict[str, Decimal] | None) -> dict:
    """PostgreSQL'de ödeme özeti ve ayrıntısını tek, kilitsiz okuma anından üret."""
    from sqlalchemy.engine import Engine
    from database import ortak_islem

    bind = b.s.get_bind()
    if (
        bind.dialect.name != "postgresql"
        or not isinstance(bind, Engine)
        or ortak_islem.aktif.get() is not None
        or b.s.new or b.s.dirty or b.s.deleted
    ):
        return odeme_bolumu(b, net_alis)
    with bind.connect().execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True) as conn:
        with Session(bind=conn, autoflush=False) as s:
            try:
                return odeme_bolumu(_Baglam(s, b.d, b.bugun, b.sube_id), net_alis)
            finally:
                s.rollback()


def hesapla(
    tarih: date | None = None,
    sube_id: int | None = None,
    *,
    bugun: date | None = None,
    dahil: set[str] | None = None,
) -> dict:
    """Seçilen bölümleri hesapla; ``dahil=None`` tüm bölümleri yükler."""
    bugun = bugun or date.today()
    d = tarih or bugun
    if d > bugun:
        raise ValueError("Rapor tarihi gelecekte olamaz.")
    secilen = set(_TUM_BOLUMLER if dahil is None else dahil)
    gecersiz = secilen - _TUM_BOLUMLER
    if gecersiz:
        raise ValueError("Bilinmeyen giriş özeti bölümü: " + ", ".join(sorted(gecersiz)))
    # Satış satırı ORM yüklemesinden önce konsinye kolonu hazır olsun
    if {"satis", "urun_grup"} & secilen:
        try:
            from database.konsinye_service import KonsinyeService

            KonsinyeService.ensure_schema()
        except Exception:
            import logging

            logging.getLogger("giris_ozet").exception("konsinye şema (giriş özeti öncesi)")
    if "borc" in secilen:
        _sabit_donem_uret(d, bugun)
    y = yetkiler()
    sureler: dict[str, int] = {}
    t0 = time.perf_counter()

    def yuklenmedi():
        return _bolum(BOS, yuklenmedi=True)

    with get_session() as session:
        b = _Baglam(session, d, bugun, sube_id)
        satis = (
            _guvenli("satis", lambda: satis_bolumu(b), sureler, yetki=y["satis"])
            if "satis" in secilen else yuklenmedi()
        )
        bekleyen_siparis = (
            _guvenli(
                "bekleyen_siparis",
                lambda: _bekleyen_siparis_bolumu(d, bugun, sube_id),
                sureler,
                yetki=y["satis"],
            )
            if "bekleyen_siparis" in secilen else yuklenmedi()
        )
        net = ({k: satis["satirlar"][k]["net"] for k in ("bugun", "ay")}
               if satis["durum"] in (HAZIR, BOS) and not satis.get("yuklenmedi") else None)
        tahsilat = (
            _guvenli("tahsilat", lambda: tahsilat_bolumu(b, net), sureler, yetki=y["finans"])
            if "tahsilat" in secilen else yuklenmedi()
        )
        urun_grup = (
            _guvenli("urun_grup", lambda: urun_grubu_satis_bolumu(b), sureler, yetki=y["satis"])
            if "urun_grup" in secilen else yuklenmedi()
        )
        alis = (
            _guvenli("alis", lambda: alis_bolumu(b), sureler, yetki=y["alis"])
            if "alis" in secilen else yuklenmedi()
        )
        net_alis = ({k: alis["satirlar"][k]["net"] for k in ("bugun", "ay")}
                    if alis["durum"] in (HAZIR, BOS) and not alis.get("yuklenmedi") else None)
        odeme = (
            _guvenli("odeme", lambda: _odeme_tutarli(b, net_alis), sureler, yetki=y["finans"])
            if "odeme" in secilen else yuklenmedi()
        )
        bakiyeler, cari_notlari = None, []
        if y["finans"] and {"borc", "tedarikci_acik"} & secilen:
            t1 = time.perf_counter()
            try:
                bakiyeler, cari_notlari = cari_bakiyeleri(b)
            except Exception as hata:  # noqa: BLE001
                cari_notlari = [f"Cari bakiyeleri hesaplanamadı: {hata}"]
            sureler["cari_bakiye"] = round((time.perf_counter() - t1) * 1000)
        borc = (
            _guvenli("borc", lambda: borc_bolumu(b, bakiyeler, cari_notlari), sureler, yetki=y["finans"])
            if "borc" in secilen else yuklenmedi()
        )
        likit = (
            _guvenli("likit", lambda: likit_bolumu(b), sureler, yetki=y["finans"])
            if "likit" in secilen else yuklenmedi()
        )
        mutabakat = (
            _guvenli("mutabakat", lambda: mutabakat_bolumu(b), sureler, yetki=y["finans"])
            if "mutabakat" in secilen else yuklenmedi()
        )

        def tedarikci():
            if d == bugun:
                return tedarikci_acik_bolumu(b, bakiyeler, cari_notlari)
            bb = _Baglam(session, bugun, bugun, sube_id)
            try:
                bak, notlar = cari_bakiyeleri(bb)
            except Exception as hata:  # noqa: BLE001
                bak, notlar = None, [f"Cari bakiyeleri hesaplanamadı: {hata}"]
            return tedarikci_acik_bolumu(bb, bak, notlar)

        ted = (
            _guvenli("tedarikci_acik", tedarikci, sureler, yetki=y["finans"])
            if "tedarikci_acik" in secilen else yuklenmedi()
        )
    sureler["toplam"] = round((time.perf_counter() - t0) * 1000)
    likit_tutar = likit.get("likit") if isinstance(likit, dict) else None
    odeme_tutar = ((borc.get("toplam") or {}).get("ay1") if isinstance(borc, dict) else None)
    karsilama = karsilama_orani(
        likit_tutar,
        odeme_tutar,
        likit_durum=(likit or {}).get("durum") if isinstance(likit, dict) else HATA,
        odeme_durum=(borc or {}).get("durum") if isinstance(borc, dict) else HATA,
    )
    return {"tarih": d, "bugun": bugun, "sube_id": sube_id, "zaman": datetime.now(), "yetki": y,
            "satis": satis, "tahsilat": tahsilat, "urun_grup": urun_grup, "alis": alis, "odeme": odeme,
            "borc": borc, "likit": likit,
            "karsilama": karsilama,
            "mutabakat": mutabakat, "tedarikci_acik": ted,
            "bekleyen_siparis": bekleyen_siparis,
            "sureler": sureler}


def _bekleyen_siparis_bolumu(tarih: date, bugun: date, sube_id: int | None) -> dict:
    from database.bekleyen_satis_siparis_service import bekleyen_satis_siparis_ozeti

    ozet = dict(bekleyen_satis_siparis_ozeti(tarih, sube_id, bugun=bugun))
    ozet.pop("durum", None)
    return _bolum(HAZIR, **ozet)


_onbellek: dict[tuple, tuple[int, dict]] = {}
_onbellek_kilit = threading.Lock()


def _anahtar(tarih: date, sube_id, dahil: set[str] | None = None) -> tuple:
    from branding import APP_VERSION

    return (oturum.company_id, oturum.db_path, tarih, sube_id, oturum.user_id, oturum.role_kod,
            frozenset(oturum.permissions or ()), APP_VERSION, "urun-grup-v1",
            None if dahil is None else frozenset(dahil), "bekleyen-siparis-v1")


def ozet(tarih: date | None = None, sube_id: int | None = None, *, zorla: bool = False,
         bugun: date | None = None, dahil: set[str] | None = None) -> dict:
    """Önbellekli hesap: firma / şube / tarih / kullanıcı yetkisi anahtarlı; araya yazma girerse yeniden okunur."""
    bugun = bugun or date.today()
    d = tarih or bugun
    anahtar = _anahtar(d, sube_id, dahil)
    with _onbellek_kilit:
        kayit = _onbellek.get(anahtar)
    if kayit is not None and not zorla and kayit[0] == degisim_sayaci():
        return {**kayit[1], "onbellek": True}
    sonuc = None
    for _deneme in range(2):
        once = degisim_sayaci()
        sonuc = hesapla(d, sube_id, bugun=bugun, dahil=dahil)
        if degisim_sayaci() == once:
            break
    sonuc["veri_degisti"] = degisim_sayaci() != once
    with _onbellek_kilit:
        _onbellek[anahtar] = (degisim_sayaci(), sonuc)
    return sonuc


def onbellegi_temizle() -> None:
    with _onbellek_kilit:
        _onbellek.clear()


def subeler() -> list[tuple[int, str]]:
    from database.models.sube import Sube

    with get_session() as s:
        return [(int(i), ad) for i, ad, aktif in s.execute(
            select(Sube.id, Sube.sube_adi, Sube.aktif).order_by(Sube.id)).all() if aktif]
