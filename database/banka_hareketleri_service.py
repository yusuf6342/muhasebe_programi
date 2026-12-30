"""Tüm banka hesap hareketleri — salt okunur birleşik sorgu.

Kaynak: ``finans_hareketleri`` + ``finans_hesaplari`` (+ banka kartı / cari).
Yeni mali kayıt üretmez; mevcut ``FinansService.hareket_isareti`` ve virman
eşlemesini kullanır.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable, Sequence

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import selectinload

from database.access import aktif_firma_zorunlu
from database.database import get_session
from database.finans_service import FinansService
from database.models.finans import (
    MEVDUAT_KMH_ALT_TURLER,
    BankaKarti,
    FinansHareketi,
    FinansHesabi,
    GelirFisi,
    GiderFisi,
    GiderKartOdeme,
    KrediKartiOdeme,
    KrediKartiOdemeTaksit,
    KrediKartiTanimi,
    PosValorKaydi,
    mevduat_kmh_turu_mu,
)
from database.models.hizmet import HizmetKarti
from database.turkce_normalize import turkce_normalize
from liste_filtre_ui import (
    TIP_METIN,
    TIP_SAYI,
    TIP_TARIH,
    operator_filtre_eslesir,
    operator_filtre_gecerli_mu,
)

KURUS = Decimal("0.01")
SIFIR = Decimal("0.00")

# Banka ekranına dahil alt hesap türleri
BANKA_HAREKET_ALT_TURLER = frozenset(
    set(MEVDUAT_KMH_ALT_TURLER)
    | {"POS", "KREDI_KARTI", "KREDILER", "VADELI"}
)

# Üst işlem grubu + ayrıntılı tür (kaynak tür kanıtsız genişletilmez)
_TUR_ESLEME: dict[str, tuple[str, str]] = {
    "ALINAN HAVALE": ("Havale", "Alınan Havale"),
    "GÖNDERİLEN HAVALE": ("Havale", "Gönderilen Havale"),
    "BANKA VİRMAN GİRİŞ": ("Virman", "Banka Virman Giriş"),
    "BANKA VİRMAN ÇIKIŞ": ("Virman", "Banka Virman Çıkış"),
    "BANKA VİRMAN MASRAF": ("Virman", "Banka Virman Masraf"),
    "KASADAN BANKAYA YATAN": ("Nakit", "Bankaya Nakit Yatırma"),
    "BANKADAN NAKİT ÇEKİLEN": ("Nakit", "Bankadan Nakit Çekme"),
    "BANKADAN NAKİT (KASA)": ("Nakit", "Bankadan Nakit (Kasa)"),
    "POS TAHSİLAT": ("POS", "POS Tahsilat"),
    "POS KOMİSYON": ("POS", "POS Komisyon"),
    "POS VALÖR AKTARIM (POS)": ("POS", "POS Valör Aktarım (POS)"),
    "POS VALÖR AKTARIM (HEDEF)": ("POS", "POS Valör Aktarım (Hedef)"),
    "KK ÖDEME": ("Kart Ödeme", "Kartla Ödeme/Harcama"),
    "KK TAKSİT": ("Kart Ödeme", "Kart Taksit"),
    "KK EKSTRE ÖDEME": ("Kart Ödeme", "Kart Ekstre/Serbest Ödeme"),
    "KK EKSTRE ÖDEME İPTAL": ("Kart Ödeme", "Kart Ekstre Ödeme İptal"),
    "KK ÖDEME İPTAL": ("Kart Ödeme", "Kart Ödeme İptal"),
    "KK NAKİT AVANS": ("Kart Ödeme", "Kart Nakit Avans"),
    "KK NAKİT AVANS KULLANDIRIM ÜCRETİ": ("Kart Ödeme", "Kart Nakit Avans Ücreti"),
    "KK İADE": ("Kart Ödeme", "Kart İade"),
    "NAKİT AVANS GİRİŞ": ("Kart Ödeme", "Nakit Avans Giriş"),
    "KREDİ KULLANDIRIM": ("Banka Kredisi", "Kredi Kullandırım"),
    "KREDİ KULLANDIRIM (MEVDUAT)": ("Banka Kredisi", "Kredi Kullandırım (Mevduat)"),
    "KREDİ ANAPARA ÖDEME": ("Banka Kredisi", "Kredi Anapara Ödeme"),
    "KREDİ TAKSİT ÖDEME": ("Banka Kredisi", "Kredi Taksit Ödeme"),
    "KREDİ FAİZ GİDERİ": ("Banka Kredisi", "Kredi Faiz"),
    "KREDİ MASRAF GİDERİ": ("Banka Kredisi", "Kredi Masraf"),
    "KREDİ ANAPARA İPTAL GİRİŞ": ("Banka Kredisi", "Kredi Anapara İptal"),
    "KREDİ ÖDEME İPTAL GİRİŞ": ("Banka Kredisi", "Kredi Ödeme İptal"),
    "FATURA TAHSİLATI": ("Tahsilat/Ödeme", "Fatura Tahsilatı"),
    "FATURA ÖDEMESİ": ("Tahsilat/Ödeme", "Fatura Ödemesi"),
    "TAHSİLAT MAKBUZU": ("Tahsilat/Ödeme", "Tahsilat Makbuzu"),
    "ÖDEME MAKBUZU": ("Tahsilat/Ödeme", "Ödeme Makbuzu"),
    "SATIŞ İADE ÖDEMESİ": ("Tahsilat/Ödeme", "Satış İade Ödemesi"),
    "GELİR FİŞİ": ("Gelir/Gider", "Gelir Fişi"),
    "GİDER FİŞİ": ("Gelir/Gider", "Gider Fişi"),
    "AÇILIŞ": ("Açılış/Devir", "Açılış"),
    "BANKA GİRİŞ": ("Banka Giriş/Çıkış", "Tür ayrıntısı belirtilmemiş"),
    "BANKA ÇIKIŞ": ("Banka Giriş/Çıkış", "Tür ayrıntısı belirtilmemiş"),
}

_HESAP_TUR_ETIKET = {
    "MEVDUAT_KMH": "Mevduat/KMH",
    "MEVDUAT": "Mevduat",
    "KMH": "KMH",
    "POS": "POS",
    "KREDI_KARTI": "Kredi Kartı",
    "KREDILER": "Banka Kredisi",
    "VADELI": "Vadeli",
}


def _d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(KURUS, ROUND_HALF_UP)


def islem_turu_ayristir(hareket_turu: str | None) -> tuple[str, str, str]:
    """(işlem_grubu, ayrıntılı_tür, kaynak_tür)."""
    ham = (hareket_turu or "").strip()
    if not ham:
        return ("Diğer", "Belirtilmemiş", "")
    ust = ham.upper()
    if ust in _TUR_ESLEME:
        g, a = _TUR_ESLEME[ust]
        return (g, a, ham)
    # Bilinen kalıplar
    if "EFT" in ust and "ALIN" in ust:
        return ("EFT", "Alınan EFT", ham)
    if "EFT" in ust and ("GÖNDER" in ust or "GONDER" in ust):
        return ("EFT", "Gönderilen EFT", ham)
    if "FAST" in ust and "ALIN" in ust:
        return ("FAST", "Alınan FAST", ham)
    if "FAST" in ust and ("GÖNDER" in ust or "GONDER" in ust):
        return ("FAST", "Gönderilen FAST", ham)
    if "VİRMAN" in ust or "VIRMAN" in ust:
        return ("Virman", ham, ham)
    if ust.startswith("KK ") or "KREDİ KART" in ust:
        return ("Kart Ödeme", ham, ham)
    if ust.startswith("POS "):
        return ("POS", ham, ham)
    if "KREDİ" in ust or "KREDI" in ust:
        return ("Banka Kredisi", ham, ham)
    if "HAVALE" in ust:
        if "ALIN" in ust:
            return ("Havale", "Alınan Havale", ham)
        if "GÖNDER" in ust or "GONDER" in ust:
            return ("Havale", "Gönderilen Havale", ham)
        return ("Havale", ham, ham)
    return ("Diğer", ham, ham)


def sahiplik_etiket(*adlar: str | None) -> str:
    """Şirket/şahıs yalnız hesap veya kart adındaki açık ifadeden. Yoksa belirtilmez."""
    metin = " ".join(turkce_normalize(a or "") for a in adlar)
    if "sahsi" in metin or "sahis" in metin:
        return "Şahıs"
    if "sirket" in metin:
        return "Şirket"
    return "Belirtilmemiş"


def tamamen_sil_yolu(belge_no: str | None) -> str:
    """Tamamen Sil için kaynak yol. Bilinmeyen belge tek finans satırı olarak silinmez."""
    bn = (belge_no or "").strip().upper()
    if bn.startswith("EVB-BN-"):
        return "evb"
    if bn.startswith("GLF-"):
        return "glf"
    if bn.startswith("GDF-"):
        return "gdf"
    if bn.startswith(("AHV-", "GHV-", "BVR-", "KBY-", "BNC-", "KVR-")):
        return "banka_fis"
    if bn.startswith("KKE-"):
        return "kke"
    if bn.startswith("KKO-"):
        return "kko"
    if bn.startswith("POS-"):
        return "pos"
    if bn.startswith("VRM-"):
        return "cari_virman"
    return "yok"


def hesap_turu_etiket(alt: str | None) -> str:
    a = (alt or "").strip().upper()
    if mevduat_kmh_turu_mu(a):
        return "Mevduat/KMH"
    return _HESAP_TUR_ETIKET.get(a, a or "—")


def yon_etiket(isaret: int) -> str:
    if isaret > 0:
        return "Giriş"
    if isaret < 0:
        return "Çıkış"
    return "Nötr"


def banka_hesap_filtre_kosulu():
    """SQLAlchemy WHERE parçası: banka ile ilişkili alt hesaplar."""
    alts = sorted(BANKA_HAREKET_ALT_TURLER)
    return and_(
        FinansHesabi.hesap_turu == "BANKA",
        func.upper(func.coalesce(FinansHesabi.alt_hesap_turu, "")).in_(alts),
    )


class BankaHareketleriService:
    """Salt okunur birleşik banka hareket listesi."""

    @staticmethod
    def islem_gruplari() -> list[str]:
        return sorted({g for g, _a in _TUR_ESLEME.values()} | {"EFT", "FAST", "Diğer"})

    @staticmethod
    def ayristirilmis_turler() -> list[str]:
        return sorted({a for _g, a in _TUR_ESLEME.values()})

    @staticmethod
    def hesap_secenekleri(*, aktif_only: bool | None = None) -> list[dict]:
        """Filtre paneli için banka/hesap listesi."""
        aktif_firma_zorunlu()
        with get_session() as s:
            q = (
                select(FinansHesabi)
                .options(selectinload(FinansHesabi.banka_karti))
                .where(banka_hesap_filtre_kosulu())
                .order_by(FinansHesabi.hesap_adi)
            )
            if aktif_only is True:
                q = q.where(FinansHesabi.aktif.is_(True))
            elif aktif_only is False:
                q = q.where(FinansHesabi.aktif.is_(False))
            out = []
            for h in s.scalars(q).all():
                banka = getattr(h.banka_karti, "banka_adi", None) or h.banka_adi or "—"
                out.append({
                    "hesap_id": int(h.id),
                    "hesap_adi": h.hesap_adi,
                    "banka_adi": banka,
                    "alt_hesap_turu": (h.alt_hesap_turu or "").upper(),
                    "hesap_turu_etiket": hesap_turu_etiket(h.alt_hesap_turu),
                    "para_birimi": (h.para_birimi or "TRY").upper(),
                    "aktif": bool(h.aktif),
                })
            return out

    @staticmethod
    def banka_secenekleri() -> list[str]:
        aktif_firma_zorunlu()
        with get_session() as s:
            adlar = set()
            for h in s.scalars(
                select(FinansHesabi)
                .options(selectinload(FinansHesabi.banka_karti))
                .where(banka_hesap_filtre_kosulu())
            ).all():
                ad = getattr(h.banka_karti, "banka_adi", None) or h.banka_adi
                if ad:
                    adlar.add(str(ad).strip())
            return sorted(adlar)

    @staticmethod
    def listele(
        *,
        tarih_bas: date | None = None,
        tarih_bit: date | None = None,
        hesap_idler: Sequence[int] | None = None,
        banka_adlari: Sequence[str] | None = None,
        alt_hesap_turleri: Sequence[str] | None = None,
        hareket_turleri: Sequence[str] | None = None,
        islem_gruplari: Sequence[str] | None = None,
        ayri_turler: Sequence[str] | None = None,
        yon: str | None = None,  # GIRIS | CIKIS | None
        para_birimi: str | None = None,
        aktif_hesap: bool | None = True,
        genel_arama: str | None = None,
        tutar_min: Decimal | None = None,
        tutar_max: Decimal | None = None,
        kolon_filtreleri: dict | None = None,
        limit: int | None = None,
        offset: int = 0,
        siralama: str = "tarih",
        siralama_desc: bool = True,
        plan_ayrintisi_dahil: bool = True,
        tarih_alani: str = "tarih",
        cariler: Sequence[str] | None = None,
        sahiplikler: Sequence[str] | None = None,
        gelir_gruplari: Sequence[str] | None = None,
        grupsuz_dahil: bool = True,
    ) -> dict[str, Any]:
        """Sayfalanmış hareket listesi + özet. Yazma yok."""
        aktif_firma_zorunlu()
        with get_session() as s:
            return BankaHareketleriService._listele_session(
                s,
                tarih_bas=tarih_bas,
                tarih_bit=tarih_bit,
                hesap_idler=hesap_idler,
                banka_adlari=banka_adlari,
                alt_hesap_turleri=alt_hesap_turleri,
                hareket_turleri=hareket_turleri,
                islem_gruplari=islem_gruplari,
                ayri_turler=ayri_turler,
                yon=yon,
                para_birimi=para_birimi,
                aktif_hesap=aktif_hesap,
                genel_arama=genel_arama,
                tutar_min=tutar_min,
                tutar_max=tutar_max,
                kolon_filtreleri=kolon_filtreleri,
                limit=limit,
                offset=offset,
                siralama=siralama,
                siralama_desc=siralama_desc,
                plan_ayrintisi_dahil=plan_ayrintisi_dahil,
                tarih_alani=tarih_alani,
                cariler=cariler,
                sahiplikler=sahiplikler,
                gelir_gruplari=gelir_gruplari,
                grupsuz_dahil=grupsuz_dahil,
            )

    @staticmethod
    def _listele_session(session, **kw) -> dict[str, Any]:
        from database.models.cari import Cari, CariIslem

        tarih_bas = kw.get("tarih_bas")
        tarih_bit = kw.get("tarih_bit")
        hesap_idler = [int(i) for i in (kw.get("hesap_idler") or ()) if i]
        banka_adlari = [str(a).strip() for a in (kw.get("banka_adlari") or ()) if a]
        alt_turler = [
            str(a).strip().upper()
            for a in (kw.get("alt_hesap_turleri") or ())
            if a
        ]
        hareket_turleri = [str(t).strip() for t in (kw.get("hareket_turleri") or ()) if t]
        islem_gruplari = [str(t).strip() for t in (kw.get("islem_gruplari") or ()) if t]
        ayri_turler = [str(t).strip() for t in (kw.get("ayri_turler") or ()) if t]
        yon = (kw.get("yon") or "").strip().upper() or None
        para_birimi = (kw.get("para_birimi") or "").strip().upper() or None
        aktif_hesap = kw.get("aktif_hesap")
        genel_arama = (kw.get("genel_arama") or "").strip()
        tutar_min = kw.get("tutar_min")
        tutar_max = kw.get("tutar_max")
        limit = kw.get("limit")
        offset = int(kw.get("offset") or 0)
        siralama = kw.get("siralama") or "tarih"
        siralama_desc = bool(kw.get("siralama_desc", True))
        plan_ayrintisi_dahil = bool(kw.get("plan_ayrintisi_dahil", True))
        tarih_alani = (kw.get("tarih_alani") or "tarih").strip() or "tarih"
        if tarih_alani not in ("tarih", "yansima", "vade", "kesim", "son_odeme"):
            tarih_alani = "tarih"
        cariler = [str(c).strip() for c in (kw.get("cariler") or ()) if str(c).strip()]
        sahiplikler = [str(c).strip() for c in (kw.get("sahiplikler") or ()) if str(c).strip()]
        gelir_gruplari = [str(c).strip() for c in (kw.get("gelir_gruplari") or ()) if str(c).strip()]
        grupsuz_dahil = bool(kw.get("grupsuz_dahil", True))

        kosullar = [banka_hesap_filtre_kosulu()]
        # Yansıma/vade işlem tarihinden ayrıdır; o alanlar kaynak bağından sonra süzülür.
        if tarih_alani == "tarih":
            if tarih_bas is not None:
                kosullar.append(FinansHareketi.tarih >= tarih_bas)
            if tarih_bit is not None:
                kosullar.append(FinansHareketi.tarih <= tarih_bit)
        if hesap_idler:
            kosullar.append(FinansHareketi.hesap_id.in_(hesap_idler))
        if alt_turler:
            kosullar.append(
                func.upper(func.coalesce(FinansHesabi.alt_hesap_turu, "")).in_(alt_turler)
            )
        if hareket_turleri:
            kosullar.append(FinansHareketi.hareket_turu.in_(hareket_turleri))
        if para_birimi:
            kosullar.append(
                func.upper(func.coalesce(FinansHareketi.para_birimi, "TRY")) == para_birimi
            )
        if aktif_hesap is True:
            kosullar.append(FinansHesabi.aktif.is_(True))
        elif aktif_hesap is False:
            kosullar.append(FinansHesabi.aktif.is_(False))
        if tutar_min is not None:
            kosullar.append(FinansHareketi.tutar >= _d(tutar_min))
        if tutar_max is not None:
            kosullar.append(FinansHareketi.tutar <= _d(tutar_max))

        q = (
            select(FinansHareketi, FinansHesabi)
            .join(FinansHesabi, FinansHesabi.id == FinansHareketi.hesap_id)
            .options(selectinload(FinansHesabi.banka_karti))
            .where(and_(*kosullar))
        )
        if banka_adlari:
            # Banka adı kart veya hesap üzerinde
            q = q.outerjoin(BankaKarti, BankaKarti.id == FinansHesabi.banka_karti_id)
            q = q.where(
                or_(
                    BankaKarti.banka_adi.in_(banka_adlari),
                    FinansHesabi.banka_adi.in_(banka_adlari),
                )
            )

        # Sıralama + kararlı id
        col_map = {
            "tarih": FinansHareketi.tarih,
            "tutar": FinansHareketi.tutar,
            "belge_no": FinansHareketi.belge_no,
            "hareket_turu": FinansHareketi.hareket_turu,
            "hesap": FinansHesabi.hesap_adi,
            "id": FinansHareketi.id,
        }
        col = col_map.get(siralama, FinansHareketi.tarih)
        if siralama_desc:
            q = q.order_by(col.desc(), FinansHareketi.id.desc())
        else:
            q = q.order_by(col.asc(), FinansHareketi.id.asc())

        # Önce tüm eşleşen satırları al (tür/yön sonrası filtre + özet için)
        # ~6k satır firma ölçeğinde kabul edilebilir; limit sayfalama UI içindir.
        ham_rows = list(session.execute(q).all())

        belge_nolar = [h.belge_no for h, _a in ham_rows if h.belge_no]
        cari_map: dict[str, str] = {}
        cari_kod_map: dict[str, str] = {}
        for bas in range(0, len(belge_nolar), 500):
            parca = belge_nolar[bas : bas + 500]
            if not parca:
                continue
            for belge_no, kod, unvan in session.execute(
                select(CariIslem.belge_no, Cari.cari_kodu, Cari.unvan)
                .join(Cari, Cari.id == CariIslem.cari_id)
                .where(CariIslem.belge_no.in_(parca))
                .order_by(CariIslem.id.desc())
            ).all():
                if belge_no not in cari_map:
                    cari_map[belge_no] = f"{kod} - {unvan}"
                    cari_kod_map[belge_no] = str(kod or "")

        virman_belgeler = {
            h.belge_no
            for h, _a in ham_rows
            if h.belge_no
            and (h.hareket_turu or "") in FinansService._BANKA_VIRMAN_HAREKET_TURLERI
        }
        virman_esleme = FinansService._virman_karsi_hesap_idleri(session, virman_belgeler)
        karsi_idler: set[int] = set()
        for es in virman_esleme.values():
            if es.get("cikis_id"):
                karsi_idler.add(int(es["cikis_id"]))
            if es.get("giris_id"):
                karsi_idler.add(int(es["giris_id"]))
        hesap_map: dict[int, FinansHesabi] = {}
        if karsi_idler:
            for hh in session.scalars(
                select(FinansHesabi)
                .where(FinansHesabi.id.in_(karsi_idler))
                .options(selectinload(FinansHesabi.banka_karti))
            ).all():
                hesap_map[int(hh.id)] = hh

        # KK TAKSİT gibi plan ayrıntısı satırları (isteğe bağlı hariç)
        plan_turleri = frozenset({"KK TAKSİT"})

        satirlar: list[dict] = []
        for har, hesap in ham_rows:
            tur = har.hareket_turu or ""
            if not plan_ayrintisi_dahil and tur.upper() in plan_turleri:
                continue
            grup, ayri, kaynak = islem_turu_ayristir(tur)
            if islem_gruplari and grup not in islem_gruplari:
                continue
            if ayri_turler and ayri not in ayri_turler:
                continue
            isaret = FinansService.hareket_isareti(tur)
            if yon == "GIRIS" and isaret <= 0:
                continue
            if yon == "CIKIS" and isaret >= 0:
                continue
            tutar = _d(har.tutar)
            giris = tutar if isaret > 0 else SIFIR
            cikis = tutar if isaret < 0 else SIFIR
            banka = (
                getattr(hesap.banka_karti, "banka_adi", None)
                or hesap.banka_adi
                or "—"
            )
            iban_ham = (hesap.iban or "").strip() or (
                getattr(getattr(hesap, "banka_karti", None), "iban", None) or ""
            ).strip()
            try:
                from database.personel_service import maskele_iban

                iban = maskele_iban(iban_ham) if iban_ham else "—"
            except Exception:
                iban = "—"
            cari_metin = cari_map.get(har.belge_no, "")
            cari_kod = cari_kod_map.get(har.belge_no, "")
            transfer_id = None
            if tur in FinansService._BANKA_VIRMAN_HAREKET_TURLERI:
                transfer_id = har.belge_no
                karsi_id = FinansService._virman_satir_karsi_hesap_id(
                    tur, int(hesap.id), virman_esleme.get(har.belge_no)
                )
                if karsi_id and int(karsi_id) in hesap_map:
                    cari_metin = FinansService.banka_hesap_cari_banka_metni(
                        hesap_map[int(karsi_id)]
                    )
                else:
                    cari_metin = FinansService._KARSI_HESAP_EKSIK

            pb = (har.para_birimi or hesap.para_birimi or "TRY").upper()
            tl = har.tl_karsiligi
            if tl is None and pb == "TRY":
                tl = tutar
            elif tl is None and har.kur:
                tl = _d(tutar * _d(har.kur))
            else:
                tl = _d(tl) if tl is not None else None

            kayit_kaynak = "Evo" if (har.belge_no or "").startswith("EVB-") else "CİN"
            if (har.belge_no or "").startswith(("KKE-", "KKO-", "KKT-")):
                kayit_kaynak = "CİN"
            if tur.upper() == "AÇILIŞ":
                kayit_kaynak = "Açılış/Devir"

            satirlar.append({
                "id": int(har.id),
                "kaynak_tur": "finans_hareketi",
                "hesap_id": int(hesap.id),
                "tarih": har.tarih,
                "islem_saati": None,  # tahsilat saati belge kimliğiyle sonra doldurulur
                "yansima_tarihi": None,
                "vade_tarihi": None,
                "islem_grubu": grup,
                "ayrintili_tur": ayri,
                "kaynak_hareket_turu": kaynak,
                "banka_adi": banka,
                "hesap_adi": hesap.hesap_adi,
                "hesap_kodu": hesap.hesap_no or "",
                "hesap_turu": hesap_turu_etiket(hesap.alt_hesap_turu),
                "alt_hesap_turu": (hesap.alt_hesap_turu or "").upper(),
                "hesap_aktif": bool(hesap.aktif),
                "iban": iban,
                "yon": yon_etiket(isaret),
                "yon_isaret": isaret,
                "cari_kodu": cari_kod or "—",
                "cari": cari_metin or "—",
                "karsi_taraf": cari_metin or "—",
                "aciklama": har.aciklama or "",
                "belge_no": har.belge_no or "",
                "banka_referans": "",
                "giris": giris,
                "cikis": cikis,
                "tutar": tutar,
                "para_birimi": pb,
                "kur": _d(har.kur) if har.kur is not None else None,
                "tl_karsiligi": tl,
                "komisyon": tutar if "KOMİSYON" in tur.upper() else SIFIR,
                "masraf": tutar if "MASRAF" in tur.upper() else SIFIR,
                "transfer_id": transfer_id,
                "kayit_kaynak": kayit_kaynak,
                "plan_ayrintisi": tur.upper() in plan_turleri,
                "yansima_tarihi": None,
                "vade_tarihi": None,
                "kesim_tarihi": None,
                "son_odeme_tarihi": None,
                "kart_adi": "",
                "sahiplik": sahiplik_etiket(hesap.hesap_adi, banka),
                "gelir_gider": "",
                "gelir_grup": "",
                "gelir_alt_grup": "",
                "grup_var": False,
            })

        _kaynak_bagla(session, satirlar)

        if tarih_alani != "tarih" and (tarih_bas is not None or tarih_bit is not None):
            alan = {
                "yansima": "yansima_tarihi",
                "vade": "vade_tarihi",
                "kesim": "kesim_tarihi",
                "son_odeme": "son_odeme_tarihi",
            }[tarih_alani]
            suzulmus = []
            for r in satirlar:
                t = r.get(alan)
                if not isinstance(t, date):
                    continue
                if tarih_bas is not None and t < tarih_bas:
                    continue
                if tarih_bit is not None and t > tarih_bit:
                    continue
                suzulmus.append(r)
            satirlar = suzulmus

        if cariler:
            sec = set(cariler)
            satirlar = [
                r for r in satirlar
                if (r.get("cari") or "") in sec or (r.get("cari_kodu") or "") in sec
            ]
        if sahiplikler:
            sec_s = set(sahiplikler)
            satirlar = [r for r in satirlar if (r.get("sahiplik") or "") in sec_s]
        if gelir_gruplari or not grupsuz_dahil:
            sec_g = set(gelir_gruplari)
            satirlar = [
                r for r in satirlar
            if (
                (r.get("grup_var") and (not sec_g or (r.get("gelir_grup") or "") in sec_g))
                or ((not r.get("grup_var")) and grupsuz_dahil)
            )
            ]

        # Genel arama: Türkçe İ/ı — SQL ilike'ye güvenme
        if genel_arama:
            qn = turkce_normalize(genel_arama)
            satirlar = [
                r
                for r in satirlar
                if any(
                    qn in turkce_normalize(str(r.get(k) or ""))
                    for k in (
                        "cari", "cari_kodu", "belge_no", "aciklama",
                        "hesap_adi", "banka_adi", "kaynak_hareket_turu",
                        "ayrintili_tur", "karsi_taraf",
                    )
                )
            ]

        kolon_filtreleri = kw.get("kolon_filtreleri") or {}
        if kolon_filtreleri:
            satirlar = [
                r for r in satirlar
                if kolon_filtre_uygun(r, kolon_filtreleri)
            ]

        toplam_adet = len(satirlar)
        ozet = BankaHareketleriService._ozet_hesapla(satirlar)
        tur_ozet = BankaHareketleriService._tur_ozet(satirlar)

        if offset:
            satirlar = satirlar[offset:]
        if limit is not None:
            satirlar = satirlar[: int(limit)]

        return {
            "satirlar": satirlar,
            "toplam_adet": toplam_adet,
            "offset": offset,
            "limit": limit,
            "ozet": ozet,
            "tur_ozet": tur_ozet,
            "filtre_tarih_bas": tarih_bas,
            "filtre_tarih_bit": tarih_bit,
        }

    @staticmethod
    def _ozet_hesapla(satirlar: Iterable[dict]) -> dict:
        """PB bazında giriş/çıkış; virman iç transfer ekonomik nette nötr (çift bacak)."""
        pb_giris: dict[str, Decimal] = {}
        pb_cikis: dict[str, Decimal] = {}
        pb_komisyon: dict[str, Decimal] = {}
        ekonom_giris: dict[str, Decimal] = {}
        ekonom_cikis: dict[str, Decimal] = {}
        adet = 0
        plan_adet = 0
        for r in satirlar:
            adet += 1
            if r.get("plan_ayrintisi"):
                plan_adet += 1
                continue
            pb = r.get("para_birimi") or "TRY"
            g, c = _d(r.get("giris")), _d(r.get("cikis"))
            pb_giris[pb] = pb_giris.get(pb, SIFIR) + g
            pb_cikis[pb] = pb_cikis.get(pb, SIFIR) + c
            if _d(r.get("komisyon")):
                pb_komisyon[pb] = pb_komisyon.get(pb, SIFIR) + _d(r.get("komisyon"))
            # Virman bacakları ekonomik nette sayılmaz (komisyon hariç)
            if r.get("transfer_id") and r.get("islem_grubu") == "Virman":
                if "MASRAF" in (r.get("kaynak_hareket_turu") or "").upper():
                    ekonom_cikis[pb] = ekonom_cikis.get(pb, SIFIR) + c
                continue
            ekonom_giris[pb] = ekonom_giris.get(pb, SIFIR) + g
            ekonom_cikis[pb] = ekonom_cikis.get(pb, SIFIR) + c
        return {
            "adet": adet,
            "plan_adet": plan_adet,
            "giris_pb": {k: str(v) for k, v in sorted(pb_giris.items())},
            "cikis_pb": {k: str(v) for k, v in sorted(pb_cikis.items())},
            "net_pb": {
                k: str(pb_giris.get(k, SIFIR) - pb_cikis.get(k, SIFIR))
                for k in sorted(set(pb_giris) | set(pb_cikis))
            },
            "ekonomik_giris_pb": {k: str(v) for k, v in sorted(ekonom_giris.items())},
            "ekonomik_cikis_pb": {k: str(v) for k, v in sorted(ekonom_cikis.items())},
            "ekonomik_net_pb": {
                k: str(ekonom_giris.get(k, SIFIR) - ekonom_cikis.get(k, SIFIR))
                for k in sorted(set(ekonom_giris) | set(ekonom_cikis))
            },
            "komisyon_pb": {k: str(v) for k, v in sorted(pb_komisyon.items())},
        }

    @staticmethod
    def _tur_ozet(satirlar: Iterable[dict]) -> list[dict]:
        bucket: dict[tuple[str, str], dict] = {}
        for r in satirlar:
            key = (r.get("islem_grubu") or "Diğer", r.get("ayrintili_tur") or "—")
            b = bucket.setdefault(
                key,
                {
                    "islem_grubu": key[0],
                    "ayrintili_tur": key[1],
                    "adet": 0,
                    "giris": SIFIR,
                    "cikis": SIFIR,
                    "komisyon": SIFIR,
                    "para_birimi": r.get("para_birimi") or "TRY",
                },
            )
            b["adet"] += 1
            b["giris"] += _d(r.get("giris"))
            b["cikis"] += _d(r.get("cikis"))
            b["komisyon"] += _d(r.get("komisyon"))
        out = []
        for b in sorted(bucket.values(), key=lambda x: (-x["adet"], x["islem_grubu"], x["ayrintili_tur"])):
            out.append({
                "islem_grubu": b["islem_grubu"],
                "ayrintili_tur": b["ayrintili_tur"],
                "adet": b["adet"],
                "giris": str(b["giris"]),
                "cikis": str(b["cikis"]),
                "komisyon": str(b["komisyon"]),
            })
        return out

    @staticmethod
    def grup_ozet(satirlar: Iterable[dict], alan: str) -> list[dict]:
        """Banka / hesap / cari / işlem grubu özeti — aynı satır kümesi."""
        bucket: dict[str, dict] = {}
        for r in satirlar:
            key = str(r.get(alan) or "—")
            b = bucket.setdefault(
                key,
                {"anahtar": key, "adet": 0, "giris": SIFIR, "cikis": SIFIR, "komisyon": SIFIR},
            )
            b["adet"] += 1
            b["giris"] += _d(r.get("giris"))
            b["cikis"] += _d(r.get("cikis"))
            b["komisyon"] += _d(r.get("komisyon"))
        out = []
        for b in sorted(bucket.values(), key=lambda x: (-x["adet"], x["anahtar"])):
            out.append({
                "anahtar": b["anahtar"],
                "adet": b["adet"],
                "giris": str(b["giris"]),
                "cikis": str(b["cikis"]),
                "net": str(b["giris"] - b["cikis"]),
                "komisyon": str(b["komisyon"]),
            })
        return out

    @staticmethod
    def ay_ozet(satirlar: Iterable[dict], tarih_alani: str = "tarih") -> list[dict]:
        """Ay kırılımı. Varsayılan işlem tarihi; vade/kesim ayrı alan seçilebilir."""
        bucket: dict[str, dict] = {}
        for r in satirlar:
            t = r.get(tarih_alani)
            if t is None:
                ay = "Tarih yok"
            elif isinstance(t, date):
                ay = f"{t.year:04d}-{t.month:02d}"
            else:
                ay = str(t)[:7]
            b = bucket.setdefault(
                ay,
                {"ay": ay, "adet": 0, "giris": SIFIR, "cikis": SIFIR},
            )
            b["adet"] += 1
            b["giris"] += _d(r.get("giris"))
            b["cikis"] += _d(r.get("cikis"))
        return [
            {
                "ay": b["ay"],
                "adet": b["adet"],
                "giris": str(b["giris"]),
                "cikis": str(b["cikis"]),
                "net": str(b["giris"] - b["cikis"]),
            }
            for b in sorted(bucket.values(), key=lambda x: x["ay"])
        ]


    @staticmethod
    def hesap_yuruyen_bakiye(hesap_id: int, *, bitis: date | None = None) -> dict:
        """Tek hesabın kronolojik kapanış bakiyesi. Filtre/sıra değiştirmez. Yazma yok."""
        aktif_firma_zorunlu()
        bitis = bitis or date.today()
        with get_session() as s:
            hesap = s.get(FinansHesabi, int(hesap_id))
            if hesap is None:
                raise ValueError("Hesap bulunamadı.")
            evo = FinansService.evo_yonlu_kart_hesap_idleri(session=s)
            hid = int(hesap.id)
            bak = _d(hesap.acilis_bakiyesi)
            giris = SIFIR
            cikis = SIFIR
            for tur, tutar, tarih in s.execute(
                select(FinansHareketi.hareket_turu, FinansHareketi.tutar, FinansHareketi.tarih)
                .where(FinansHareketi.hesap_id == hid, FinansHareketi.tarih <= bitis)
                .order_by(FinansHareketi.tarih, FinansHareketi.id)
            ):
                isaret = FinansService.defter_isareti(tur, hid, evo_yonlu=hid in evo)
                tut = _d(tutar)
                if isaret > 0:
                    giris += tut
                    bak += tut
                elif isaret < 0:
                    cikis += tut
                    bak -= tut
            return {
                "hesap_id": hid,
                "hesap_adi": hesap.hesap_adi,
                "para_birimi": (hesap.para_birimi or "TRY").upper(),
                "bitis": bitis,
                "acilis": _d(hesap.acilis_bakiyesi),
                "giris": _d(giris),
                "cikis": _d(cikis),
                "kapanis": _d(bak),
            }


def _kaynak_bagla(session, satirlar: list[dict]) -> None:
    """Yansıma, vade, kesim, kart ve gelir/gider grubunu kaynak kayıttan doldurur.

    İşlem tarihi bu alanlara kopyalanmaz. Bağ yoksa alan boş kalır.
    """
    if not satirlar:
        return
    belgeler = [r.get("belge_no") for r in satirlar if r.get("belge_no")]
    valor: dict[str, PosValorKaydi] = {}
    taksit: dict[str, KrediKartiOdemeTaksit] = {}
    for bas in range(0, len(belgeler), 500):
        parca = belgeler[bas : bas + 500]
        if not parca:
            continue
        for pv in session.scalars(select(PosValorKaydi).where(PosValorKaydi.belge_no.in_(parca))).all():
            valor.setdefault(pv.belge_no, pv)
        for tk in session.scalars(
            select(KrediKartiOdemeTaksit).where(KrediKartiOdemeTaksit.kk_hareket_belge_no.in_(parca))
        ).all():
            if tk.kk_hareket_belge_no:
                taksit.setdefault(tk.kk_hareket_belge_no, tk)

    kartlar = list(session.scalars(select(KrediKartiTanimi)).all())
    kart_hesap = {
        int(k.bagli_hesap_id): k
        for k in kartlar
        if getattr(k, "bagli_hesap_id", None)
    }

    fis_grup: dict[str, tuple[str, str, str]] = {}
    hizmetler = {
        int(h.id): h
        for h in session.scalars(select(HizmetKarti)).all()
    }

    def _grup_yaz(belge: str | None, hizmet_id, yon: str) -> None:
        bn = (belge or "").strip()
        if not bn or bn in fis_grup or not hizmet_id:
            return
        hz = hizmetler.get(int(hizmet_id))
        if hz is None:
            return
        fis_grup[bn] = (
            yon,
            (hz.rapor_ana_grup or "").strip() or "Sınıflandırılmamış",
            (hz.rapor_alt_grup or "").strip(),
        )

    for fis in session.scalars(select(GelirFisi)).all():
        _grup_yaz(fis.belge_no, fis.hizmet_id, "Gelir")
        _grup_yaz(fis.bagli_belge_no, fis.hizmet_id, "Gelir")
    gider_by_id = {}
    for fis in session.scalars(select(GiderFisi)).all():
        gider_by_id[int(fis.id)] = fis
        _grup_yaz(fis.belge_no, fis.hizmet_id, "Gider")
        _grup_yaz(fis.bagli_belge_no, fis.hizmet_id, "Gider")

    odeme_gider: dict[str, int] = {}
    for gko in session.scalars(select(GiderKartOdeme)).all():
        ko = session.get(KrediKartiOdeme, int(gko.kk_odeme_id)) if gko.kk_odeme_id else None
        if ko is not None and gko.gider_fisi_id:
            odeme_gider[ko.belge_no] = int(gko.gider_fisi_id)

    for r in satirlar:
        bn = r.get("belge_no") or ""
        pv = valor.get(bn)
        if pv is not None:
            r["yansima_tarihi"] = pv.valor_tarihi
            if pv.islem_saati:
                r["islem_saati"] = pv.islem_saati
        tk = taksit.get(bn)
        if tk is not None:
            r["vade_tarihi"] = tk.vade_tarihi
            r["kesim_tarihi"] = tk.ekstre_kesim_tarihi
            r["son_odeme_tarihi"] = tk.banka_vade_tarihi
        kart = kart_hesap.get(int(r.get("hesap_id") or 0))
        if kart is not None:
            r["kart_adi"] = kart.kart_adi or ""
            r["sahiplik"] = sahiplik_etiket(r.get("hesap_adi"), kart.kart_adi)
        grup = fis_grup.get(bn)
        if grup is None:
            kok = bn
            if tk is not None and tk.odeme_id:
                ko = session.get(KrediKartiOdeme, int(tk.odeme_id))
                if ko is not None:
                    kok = ko.belge_no
            gid = odeme_gider.get(kok)
            fis = gider_by_id.get(gid) if gid else None
            if fis is not None:
                grup = fis_grup.get(fis.belge_no)
        if grup is not None:
            r["gelir_gider"] = grup[0]
            r["gelir_grup"] = grup[1]
            r["gelir_alt_grup"] = grup[2]
            r["grup_var"] = True

    from database.tahsilat_saati import hareketlere_saat_ekle

    hareketlere_saat_ekle(session, satirlar)


# Sütun kimliği → satır alanı (UI filtreleri bu eşlemeyi kullanır)
KOLON_ALAN = {
    "tarih": "tarih",
    "saat": "islem_saati",
    "grup": "islem_grubu",
    "ayri": "ayrintili_tur",
    "kaynak_tur": "kaynak_hareket_turu",
    "banka": "banka_adi",
    "hesap": "hesap_adi",
    "hesap_kodu": "hesap_kodu",
    "hesap_turu": "hesap_turu",
    "iban": "iban",
    "yon": "yon",
    "cari": "cari",
    "cari_kodu": "cari_kodu",
    "karsi": "karsi_taraf",
    "aciklama": "aciklama",
    "belge": "belge_no",
    "referans": "banka_referans",
    "giris": "giris",
    "cikis": "cikis",
    "tutar": "tutar",
    "pb": "para_birimi",
    "kur": "kur",
    "tl": "tl_karsiligi",
    "komisyon": "komisyon",
    "masraf": "masraf",
    "kaynak": "kayit_kaynak",
    "transfer": "transfer_id",
    "plan": "plan_ayrintisi",
    "aktif": "hesap_aktif",
    "yansima": "yansima_tarihi",
    "vade": "vade_tarihi",
    "kesim": "kesim_tarihi",
    "son_odeme": "son_odeme_tarihi",
    "sahiplik": "sahiplik",
    "kart": "kart_adi",
    "gg": "gelir_gider",
    "gelir_grup": "gelir_grup",
    "gelir_alt": "gelir_alt_grup",
}

SAYI_ALANLAR = frozenset({
    "giris", "cikis", "tutar", "kur", "tl", "komisyon", "masraf",
})
TARIH_ALANLAR = frozenset({"tarih", "yansima", "vade", "kesim", "son_odeme"})


def _filtre_hucre(satir: dict, kolon: str):
    alan = KOLON_ALAN.get(kolon, kolon)
    deger = satir.get(alan)
    if kolon in SAYI_ALANLAR:
        return deger
    if kolon == "tarih" or kolon in TARIH_ALANLAR:
        return deger
    if kolon == "plan":
        return "Evet" if deger else "Hayır"
    if kolon == "aktif":
        return "Aktif" if deger else "Pasif"
    if deger is None:
        return ""
    return deger


def kolon_filtre_uygun(satir: dict, filtreler: dict) -> bool:
    """Tüm sütun filtreleri VE; aynı sütundaki çoklu seçim VEYA (set)."""
    for kolon, f in (filtreler or {}).items():
        if not f:
            continue
        hucre = _filtre_hucre(satir, kolon)
        if isinstance(f, (set, list, tuple)):
            sec = {str(x) for x in f}
            if not sec:
                continue
            metin = "" if hucre is None else str(hucre)
            if metin not in sec:
                return False
            continue
        if not isinstance(f, dict) or not f.get("op"):
            continue
        ok, _hata = operator_filtre_gecerli_mu(f)
        if not ok:
            continue
        tip = f.get("tip") or (
            TIP_SAYI if kolon in SAYI_ALANLAR
            else TIP_TARIH if kolon in TARIH_ALANLAR or kolon == "tarih"
            else TIP_METIN
        )
        ff = dict(f)
        ff["tip"] = tip
        if not operator_filtre_eslesir(hucre, ff):
            return False
    return True


def sirala_satirlar(
    satirlar: list[dict],
    kolon: str,
    *,
    azalan: bool = False,
) -> list[dict]:
    """Sayı/tarih native karşılaştırma; eşitlikte id ile kararlı sıra."""
    from database.islem_siralama import kayitlari_sirala

    if kolon in ("tarih", "saat", "islem_saati"):
        return kayitlari_sirala(satirlar, azalan=bool(azalan))

    def anahtar(r):
        alan = KOLON_ALAN.get(kolon, kolon)
        d = r.get(alan)
        hid = int(r.get("id") or 0)
        if kolon in SAYI_ALANLAR or alan in ("giris", "cikis", "tutar"):
            return (d is None, _d(d) if d is not None else SIFIR, hid)
        if kolon in TARIH_ALANLAR or kolon == "tarih":
            return (d is None, d or date.min, hid)
        return (d in (None, "", "—"), turkce_normalize(str(d or "")), hid)

    return sorted(satirlar, key=anahtar, reverse=bool(azalan))
