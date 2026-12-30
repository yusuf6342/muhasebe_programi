from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload, joinedload

from database.database import get_session
from database.access import yazma_zorunlu, yetki_zorunlu
from database.models.cari import Cari, SatisHareketi
from database.models.satis_faturasi import (
    SatisFaturasi,
    SatisFaturasiSatiri,
    SatisFaturasiTahsilati,
    SatisFaturaSevkiyati,
)
from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
from database.models.satis_siparisi import SatisSiparisi, SatisSiparisiSatiri
from database.satis_siparisi_service import decimal
from database.stok_service import StokService, birim_anahtari
from database.doviz_service import DovizService
from database.finans_service import FinansService

# Sipariş → fatura: kalan = sipariş miktarı − faturalanan_miktar (sevk zorunlu değil).
# İrsaliye → fatura: kalan = irsaliye satır miktarı − faturalanan_miktar; bağlı sipariş
# satırının faturalanan_miktar'ı da artar. Kaynak: FATURA_KAYNAK_KURALI.
# Evrak durumu: TASLAK (kaydedilmemiş) → (kaydet) AÇIK → İPTAL.
# kaydet: belge/satır/tahsilat kaydı (stok yok, onaylandi=False) — cari borç YAZMAZ.
# onayla: cari borç + finans senkron + stok çıkışı + onaylandi=True (+ fon).
# onay_kaldir: stok geri + cari/finans mali etkiyi kaldırır (yeniden onaysız = borç yok).
# Ödenme ayrı alanda (odeme_durumu).
# "KAPALI" yalnız eski kayıtlarda okunur; ekranda AÇIK gösterilir.
FATURA_DURUMLARI = ("TASLAK", "AÇIK", "İPTAL")
SATIS_FATURA_ONEKI = "RAY-"
TAHSILAT_SEKILLERI = ("NAKİT / KASA", "GELEN HAVALE", "KREDİ KARTIYLA TAHSİLAT")


# Üst liste grubu: görünen "AÇIK" eşlemesi KAPALI'yı açık sayar; öncelik ham evrak durumunu kullanır.
ACIK_ONAYSIZ_DURUMLARI = frozenset({"AÇIK", "Açık", "ACIK", "Acik"})


def acik_onaysiz_fatura_mi(durum: str | None, onaylandi: bool | None) -> bool:
    """Açık evrak ve onaysız onay. İptal, kapalı ve onaylı kayıtlar dışarıdadır.

    Ödeme durumu bu karara girmez. Silinmiş kayıt sorguda ayrıca elenir.
    """
    return (durum or "").strip() in ACIK_ONAYSIZ_DURUMLARI and not bool(onaylandi)


def _acik_onaysiz_kosulu():
    return and_(
        SatisFaturasi.onaylandi.is_(False),
        SatisFaturasi.durum.in_(tuple(ACIK_ONAYSIZ_DURUMLARI)),
    )


def evrak_durumu(durum: str | None, onaylandi: bool | None = None) -> str:
    """Ekranda gösterilecek evrak durumu (eski KAPALI kayıtları AÇIK)."""
    d = (durum or "").strip()
    if d == "KAPALI":
        return "AÇIK"
    return d


def odeme_durumu(toplam, kapanan) -> str:
    from database.acik_kalem_service import odeme_durumu as _od

    return _od(toplam, kapanan)


def _kanal_etiket(sekil: str | None) -> str:
    """Tahsilat ödeme şekli → listede gösterilecek kanal adı."""
    ham = (sekil or "").strip()
    if not ham:
        return ""
    s = ham.replace("İ", "I").replace("ı", "i").upper()
    if "NAKIT" in s or "KASA" in s:
        return "Nakit / Kasa"
    if "POS" in s or "KART" in s or "KREDI" in s:
        return "Kredi Kartı"
    if "HAVALE" in s or "EFT" in s or "FAST" in s:
        return "Havale / EFT / FAST"
    if "AVANS" in s or "MAHSUP" in s or "VIRMAN" in s or "VİRM" in ham.upper():
        return "Avans Mahsubu / Cari Mahsup"
    if "IADE" in s:
        return "İade / Mahsup"
    return ham


def kapanma_sekli_metni(
    *,
    genel,
    kapanan,
    acik,
    tahsilatlar: list | None = None,
    tahsilat_sekli: str | None = None,
    iptal: bool = False,
    ayrintili: bool = False,
    iade_mahsup=None,
) -> str:
    """Faturaya bağlı geçerli tahsilatlardan kapanma şekli (yapay kayıt üretmez).

    ``tahsilatlar``: ``{odeme_sekli, tutar}`` veya ORM satırları.
    ``iade_mahsup``: satış iadesinden mahsup edilen tutar (nakit değil; ayrı kanal).
    """
    from decimal import Decimal as _D

    if iptal:
        return "—"
    genel_d = _D(str(genel or 0))
    kapanan_d = _D(str(kapanan or 0))
    acik_d = _D(str(acik or 0))

    kanallar: dict[str, _D] = {}
    for t in tahsilatlar or []:
        if isinstance(t, dict):
            sekil = t.get("odeme_sekli")
            tutar = t.get("tutar")
        else:
            sekil = getattr(t, "odeme_sekli", None)
            tutar = getattr(t, "tutar", None)
        tut = _D(str(tutar or 0))
        if tut <= 0:
            continue
        etiket = _kanal_etiket(sekil) or "Ödeme"
        kanallar[etiket] = kanallar.get(etiket, _D("0")) + tut

    mahsup_d = _D(str(iade_mahsup or 0))
    if mahsup_d > 0:
        kanallar["İade Mahsubu"] = kanallar.get("İade Mahsubu", _D("0")) + mahsup_d

    if not kanallar and (tahsilat_sekli or "").strip() and kapanan_d > 0:
        etiket = _kanal_etiket(tahsilat_sekli) or (tahsilat_sekli or "").strip()
        kanallar[etiket] = kapanan_d

    if len(kanallar) > 1:
        sekil = "Karma"
        if ayrintili:
            parca = " · ".join(f"{k} {v:.2f}" for k, v in kanallar.items())
            sekil = f"Karma ({parca})"
    elif len(kanallar) == 1:
        k, v = next(iter(kanallar.items()))
        sekil = f"{k} {v:.2f}" if ayrintili else k
    elif kapanan_d > 0:
        sekil = "Kapalı; kapanış kaynağı doğrulanamadı"
    else:
        sekil = "Açık Hesap / Tahsilat Yok"

    if acik_d > _D("0.009") and kapanan_d > 0 and len(kanallar) >= 1:
        # Kısmi: kalan açık hesabı belirt
        if ayrintili:
            return f"{sekil} · Açık {acik_d:.2f}"
        return f"{sekil} + Açık Hesap"
    return sekil


from database.fatura_no_service import kayit_korumasi as _fatura_no_kayit_korumasi

class SatisFaturasiService:
    @staticmethod
    def _tahsilat_saati(tahsilat_tarihi, girilen, ayni_kayit_saati=None, mevcut=None, session=None,
                        guncelleme=False):
        """Tahsilat satırının kendi saati. Sonradan eklenen tahsilat fatura saatini almaz."""
        from database.islem_saati import OTOMATIK, kayit_ani, kayit_saati_belirle, otomatik_mi, saat_sec

        if otomatik_mi(girilen):
            girilen = None
        if girilen is None and mevcut:
            return saat_sec(mevcut)
        if girilen is None and guncelleme:
            return saat_sec(mevcut)
        if girilen is None and ayni_kayit_saati:
            return saat_sec(ayni_kayit_saati)
        yaz, deger = kayit_saati_belirle(
            tarih=tahsilat_tarihi,
            girilen=OTOMATIK if girilen is None else girilen,
            simdi=kayit_ani(session),
            guncelleme=mevcut is not None,
        )
        if not yaz:
            return saat_sec(mevcut)
        return deger

    @staticmethod
    def _miktar_metin(deger: Decimal) -> str:
        d = Decimal(str(deger or 0))
        if d == d.to_integral_value():
            return str(int(d))
        return f"{d:f}".rstrip("0").rstrip(".")

    @staticmethod
    def _satir_carpani_kesin(session, satir) -> Decimal:
        """Satır birimi → temel birim katsayısı; kartta tanımsız birimde hata (sessiz 1:1 yok)."""
        from sqlalchemy.orm import selectinload as _sil

        from database.models.stok import StokKarti

        kod = (satir.urun_kodu or "").strip()
        stok = session.scalar(
            select(StokKarti).where(StokKarti.stok_kodu == kod).options(_sil(StokKarti.birimler))
        )
        if stok is None:
            return Decimal("1")
        return StokService.birim_carpani_kesin(stok, getattr(satir, "birim", None) or stok.birim or "Adet")

    @staticmethod
    def _onay_oncesi_stok_yeterlilik(session, fatura) -> None:
        """Onay öncesi depo stokunu ürün bazında toplu kontrol et (çıkış yok).

        Her onay denemesinde canlı DB bakiyesi okunur (önbellek yok). Tercih lot
        yetersiz olsa bile diğer lotlardan FIFO tamamlanabildiği için toplam
        kullanılabilir stok ölçülür — ``fatura_cikisi`` ile aynı kural.
        """
        from sqlalchemy import func

        from database.models.stok import Depo, StokKarti, StokLotu
        from sqlalchemy.orm import selectinload

        from database.stok_service import StokService

        depo_adi = (fatura.depo or "").strip()
        if not depo_adi:
            raise ValueError("Fatura onaylanamadı. Depo seçilmemiş.")

        depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
        if not depo:
            raise ValueError(f"Fatura onaylanamadı. {depo_adi} deposu bulunamadı.")

        # Önce satırlardan kod/talep topla; kartları tek sorguda çek
        ham_satirlar: list[tuple[str, Any, Decimal]] = []
        for satir in fatura.satirlar:
            skip_stok = False
            if getattr(satir, "hizmet_satiri", False) or getattr(satir, "hizmet_id", None):
                continue
            if getattr(satir, "irsaliye_satiri_id", None):
                from database.satis_irsaliyesi_service import stok_cikis_gerekli

                ir = SatisFaturasiService._satir_irsaliyesi(session, fatura, satir)
                if ir is not None and not stok_cikis_gerekli(ir):
                    skip_stok = True
            if skip_stok:
                continue
            if getattr(satir, "konsinye_teslim_satiri_id", None):
                continue
            kod = (satir.urun_kodu or "").strip()
            if not kod:
                continue
            ham_satirlar.append((kod, satir, Decimal(str(satir.miktar))))

        if not ham_satirlar:
            return

        kodlar = sorted({k for k, _, _ in ham_satirlar})
        kartlar: dict[str, Any] = {
            k.stok_kodu: k
            for k in session.scalars(
                select(StokKarti)
                .where(StokKarti.stok_kodu.in_(kodlar))
                .options(selectinload(StokKarti.birimler))
            ).all()
        }

        from database.konsinye_satis_service import firma_lotu_kosulu, satis_tahsisleri

        tahsisler = satis_tahsisleri(session, fatura.id) if getattr(fatura, "id", None) else {}
        from database import satis_lot_service as sls

        lot_haritasi = sls.tahsisler(session, getattr(fatura, "id", None))
        talepler: dict[str, dict[str, Any]] = {}
        for kod, satir, miktar in ham_satirlar:
            kart = kartlar.get(kod)
            carpan = sls.kayitli_carpan(lot_haritasi.get(int(satir.id or 0))) or (
                StokService.birim_carpani_kesin(
                    kart, getattr(satir, "birim", None) or (kart.birim if kart else None) or "Adet"
                )
                if kart is not None
                else Decimal("1")
            )
            tm = miktar * carpan
            for t in tahsisler.get(int(satir.id or 0), ()):
                tm -= Decimal(str(t.miktar))
            tm = max(Decimal("0"), tm)
            if kod not in talepler:
                talepler[kod] = {
                    "talep": Decimal("0"),
                    "ad": (satir.urun_adi or kod).strip() or kod,
                }
            talepler[kod]["talep"] += Decimal(str(tm))

        stok_ids = [kartlar[k].id for k in talepler if k in kartlar]
        mevcut_map: dict[int, Decimal] = {}
        if stok_ids:
            for sid, top in session.execute(
                select(StokLotu.stok_id, func.coalesce(func.sum(StokLotu.kalan_miktar), 0))
                .where(
                    StokLotu.stok_id.in_(stok_ids),
                    StokLotu.depo_id == depo.id,
                    StokLotu.kalan_miktar > 0,
                    firma_lotu_kosulu(),
                )
                .group_by(StokLotu.stok_id)
            ).all():
                mevcut_map[int(sid)] = Decimal(str(top or 0))

        hatalar: list[str] = []
        for kod, bil in sorted(talepler.items(), key=lambda x: x[1]["ad"].casefold()):
            stok = kartlar.get(kod)
            if not stok:
                hatalar.append(
                    f"{bil['ad']}\n"
                    f"Kod: {kod}\n"
                    f"Stok kartı bulunamadı."
                )
                continue
            birim = (getattr(stok, "birim", None) or "Adet").strip() or "Adet"
            mevcut = mevcut_map.get(int(stok.id), Decimal("0"))
            talep = bil["talep"]
            if mevcut < talep:
                eksik = talep - mevcut
                hatalar.append(
                    f"{bil['ad']}\n"
                    f"Kod: {kod}\n"
                    f"Depo: {depo_adi}\n"
                    f"Mevcut: {SatisFaturasiService._miktar_metin(mevcut)} {birim}\n"
                    f"Gereken: {SatisFaturasiService._miktar_metin(talep)} {birim}\n"
                    f"Eksik: {SatisFaturasiService._miktar_metin(eksik)} {birim}"
                )
        if hatalar:
            raise ValueError(
                "Fatura onaylanamadı. Aşağıdaki ürünlerde stok yetersiz:\n\n"
                + "\n\n".join(hatalar)
            )

    @staticmethod
    def _doviz_alanlarini_yaz(fatura, veriler: dict, toplam: dict) -> None:
        pb = (veriler.get("para_birimi") or "TRY").upper()
        fatura.para_birimi = pb
        fatura.kur = decimal(veriler.get("kur", 1), "Kur", Decimal("0.000001"))
        fatura.kur_tarihi = veriler.get("kur_tarihi")
        fatura.kur_turu = veriler.get("kur_turu") or "forex_selling"
        fatura.kur_kaynagi = veriler.get("kur_kaynagi") or "TCMB"
        fatura.kur_sabitlendi = bool(veriler.get("kur_sabitlendi", pb != "TRY"))
        fatura.borc_esasi = veriler.get("borc_esasi") or "TL_SABIT"
        fatura.doviz_ara_toplam = decimal(veriler.get("doviz_ara_toplam", 0), "Döviz ara toplam", Decimal("0"))
        fatura.tl_matrah = toplam["ara_toplam"] - toplam["iskonto"]
        fatura.tl_kdv = toplam["kdv"]
        # Doğal satır toplamı = muhasebe genel toplamı (override/yuvarlama yok)
        from decimal import ROUND_HALF_UP as _RHU

        def _kurus(v):
            return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=_RHU)

        satir_net = _kurus(toplam["genel_toplam"])
        # Uzlaşılan tutar / genel işlem varsa onları kullan; yoksa satır toplamı
        brut = veriler.get("tl_brut_toplam")
        net = veriler.get("tl_genel_toplam")
        fatura.tl_brut_toplam = _kurus(brut if brut is not None else satir_net)
        fatura.tl_genel_toplam = _kurus(net if net is not None else satir_net)
        if hasattr(fatura, "genel_islem_turu"):
            tur = veriler.get("genel_islem_turu")
            fatura.genel_islem_turu = (str(tur).strip() or None) if tur else None
            fatura.genel_islem_orani = _kurus(veriler.get("genel_islem_orani", 0))
            fatura.genel_islem_tutari = _kurus(veriler.get("genel_islem_tutari", 0))
        if hasattr(fatura, "invoice_rounding_adjustment"):
            fatura.invoice_rounding_adjustment = _kurus(
                veriler.get("invoice_rounding_adjustment", 0)
            )
        if hasattr(fatura, "rounding_applied"):
            fatura.rounding_applied = bool(veriler.get("rounding_applied", False))
            hedef = veriler.get("rounding_target_total")
            fatura.rounding_target_total = _kurus(hedef) if hedef is not None else None
            if veriler.get("rounding_version") is not None:
                fatura.rounding_version = int(veriler.get("rounding_version") or 0)
            else:
                fatura.rounding_version = int(getattr(fatura, "rounding_version", 0) or 0)

    @staticmethod
    def _satir_doviz_alanlari(veri: dict, kur: Decimal, para_birimi: str) -> dict:
        pb = (para_birimi or "TRY").upper()
        miktar = decimal(veri["miktar"], "Miktar", Decimal("0.0001"))
        bf_doviz = decimal(veri.get("birim_fiyat_doviz", veri.get("birim_fiyat", 0)), "Birim fiyat", Decimal("0"))
        bf_tl = decimal(veri.get("birim_fiyat", veri.get("birim_satis_fiyati", 0)), "TL birim fiyat", Decimal("0"))
        tl_esas = bool(veri.get("tl_esas"))
        if pb != "TRY" and tl_esas and kur > 0:
            # Ekran TL birim fiyatla hesaplar; döviz fiyatı bilgi amaçlı TL'den türetilir
            bf_doviz = (bf_tl / kur).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        elif pb != "TRY" and bf_doviz > 0:
            bf_tl = DovizService.dovizden_tle(bf_doviz, kur, Decimal("0.0001"))
        _, _, net = SatisFaturasiService._satir_net(
            miktar,
            bf_tl,
            veri.get("iskonto_orani", 0),
            veri.get("iskonto_orani_2", 0),
            veri.get("iskonto_orani_3", 0),
        )
        return {
            "birim_fiyat_doviz": bf_doviz if pb != "TRY" else Decimal("0"),
            "tl_birim_fiyat": bf_tl,
            "tl_tutar": net.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        }

    @staticmethod
    def aktif_musterileri():
        with get_session() as session:
            return list(session.scalars(select(Cari).where(Cari.aktif.is_(True)).order_by(Cari.cari_kodu)).all())

    _konsinye_schema_hazir = False

    @staticmethod
    def _konsinye_schema_hazirla() -> None:
        try:
            from database.konsinye_service import KonsinyeService

            KonsinyeService.ensure_schema()
            SatisFaturasiService._konsinye_schema_hazir = True
        except Exception:
            pass

    @staticmethod
    def listele() -> list[dict[str, Any]]:
        """Tam fatura + satır yükler (ağır). Liste ekranı için listele_ozet() kullanın."""
        SatisFaturasiService._konsinye_schema_hazirla()
        with get_session() as session:
            faturalar = session.scalars(select(SatisFaturasi).options(
                selectinload(SatisFaturasi.cari), selectinload(SatisFaturasi.satirlar),
                selectinload(SatisFaturasi.siparis), selectinload(SatisFaturasi.irsaliye)
            ).where(
                or_(SatisFaturasi.is_deleted.is_(False), SatisFaturasi.is_deleted.is_(None))
            ).order_by(SatisFaturasi.id.desc())).all()
            return [{"fatura": f, **SatisFaturasiService.toplam(f.satirlar)} for f in faturalar]

    @staticmethod
    def listele_ozet(
        tarih_bas=None,
        tarih_bit=None,
        *,
        acik_onaysiz_ekle: bool = False,
        yalniz_acik_onaysiz: bool = False,
    ) -> list[dict[str, Any]]:
        """Liste ekranı için hızlı özet — satırları yüklemez, tl_genel_toplam kullanır.

        tarih_bas / tarih_bit: fatura_tarihi SQL filtresi (dahil).
        acik_onaysiz_ekle: tarih aralığına ek olarak tüm tarihlerdeki açık+onaysızlar.
        yalniz_acik_onaysiz: yalnız açık+onaysızlar (geçersiz tarih aralığında bekleyen grup).
        Varsayılan kapalıdır; giriş paneli ve diğer tarihli özetler genişlemez.
        """
        with get_session() as session:
            statement = (
                select(SatisFaturasi)
                .options(
                    # cari_kodu/vergi_no da yükle — aksi halde satır başına lazy SELECT (N+1)
                    joinedload(SatisFaturasi.cari).load_only(
                        Cari.id, Cari.unvan, Cari.cari_kodu, Cari.vergi_numarasi
                    ),
                    joinedload(SatisFaturasi.siparis).load_only(
                        SatisSiparisi.id, SatisSiparisi.siparis_no
                    ),
                    joinedload(SatisFaturasi.irsaliye).load_only(
                        SatisIrsaliyesi.id, SatisIrsaliyesi.irsaliye_no
                    ),
                )
                .where(
                    or_(SatisFaturasi.is_deleted.is_(False), SatisFaturasi.is_deleted.is_(None))
                )
                .order_by(SatisFaturasi.id.desc())
            )
            if yalniz_acik_onaysiz:
                statement = statement.where(_acik_onaysiz_kosulu())
            elif acik_onaysiz_ekle and (tarih_bas is not None or tarih_bit is not None):
                tarih_kosul = []
                if tarih_bas is not None:
                    tarih_kosul.append(SatisFaturasi.fatura_tarihi >= tarih_bas)
                if tarih_bit is not None:
                    tarih_kosul.append(SatisFaturasi.fatura_tarihi <= tarih_bit)
                statement = statement.where(or_(and_(*tarih_kosul), _acik_onaysiz_kosulu()))
            else:
                if tarih_bas is not None:
                    statement = statement.where(SatisFaturasi.fatura_tarihi >= tarih_bas)
                if tarih_bit is not None:
                    statement = statement.where(SatisFaturasi.fatura_tarihi <= tarih_bit)
            faturalar = list(session.scalars(statement).unique().all())
            # Eski kayıtlarda tl_genel_toplam boşsa yalnızca onlar için satır çek
            eksik_idler = [
                f.id
                for f in faturalar
                if Decimal(str(getattr(f, "tl_genel_toplam", 0) or 0)) <= 0
            ]
            toplam_map: dict[int, Decimal] = {}
            if eksik_idler:
                satirlar = session.scalars(
                    select(SatisFaturasiSatiri).where(
                        SatisFaturasiSatiri.fatura_id.in_(eksik_idler)
                    )
                ).all()
                by_fid: dict[int, list] = {}
                for satir in satirlar:
                    by_fid.setdefault(satir.fatura_id, []).append(satir)
                for fid, sliste in by_fid.items():
                    genel = SatisFaturasiService.toplam(sliste)["genel_toplam"]
                    toplam_map[fid] = genel
                # Sonraki açılışlar için kalıcı doldur
                for f in faturalar:
                    if f.id in toplam_map:
                        f.tl_genel_toplam = toplam_map[f.id]
                        f.tl_matrah = f.tl_matrah or Decimal("0")
                        f.tl_kdv = f.tl_kdv or Decimal("0")
                try:
                    session.flush()
                except Exception:
                    pass

            acik_map: dict[tuple[int, str], Decimal] = {}
            onayli_nolar = [f.fatura_no for f in faturalar if f.onaylandi and f.fatura_no]
            for i in range(0, len(onayli_nolar), 500):
                for cid, bno, kalan in session.execute(
                    select(
                        SatisHareketi.cari_id, SatisHareketi.belge_no, SatisHareketi.kalan_acik_tutar
                    ).where(
                        SatisHareketi.belge_no.in_(onayli_nolar[i:i + 500]),
                        SatisHareketi.satis_tutari > 0,
                    )
                ).all():
                    acik_map[(int(cid), bno)] = Decimal(str(kalan or 0))

            # Toplu tahsilat satırları → kapanma şekli (satır başına N+1 yok)
            tahsilat_map: dict[int, list[dict]] = {}
            idler = [int(f.id) for f in faturalar]
            for i in range(0, len(idler), 500):
                for tid, sekil, tutar in session.execute(
                    select(
                        SatisFaturasiTahsilati.fatura_id,
                        SatisFaturasiTahsilati.odeme_sekli,
                        SatisFaturasiTahsilati.tutar,
                    ).where(SatisFaturasiTahsilati.fatura_id.in_(idler[i:i + 500]))
                ).all():
                    tahsilat_map.setdefault(int(tid), []).append(
                        {"odeme_sekli": sekil or "", "tutar": Decimal(str(tutar or 0))}
                    )

            sonuc = []
            from database import kayit_kaynagi

            kaynaklar = kayit_kaynagi.toplu(session, kayit_kaynagi.SATIS, faturalar)
            for f in faturalar:
                kaynak = kaynaklar[int(f.id)]
                genel = Decimal(str(getattr(f, "tl_genel_toplam", 0) or 0))
                if genel <= 0:
                    genel = toplam_map.get(f.id, Decimal("0"))
                genel += sum(SatisFaturasiService.ek_fon_bedeli(f), Decimal("0"))
                tahsilat = Decimal(str(f.tahsilat_tutari or 0))
                iptal_mi = (f.durum or "") == "İPTAL"
                if iptal_mi:
                    acik = Decimal("0")
                elif f.onaylandi and (int(f.cari_id), f.fatura_no) in acik_map:
                    acik = max(Decimal("0"), acik_map[(int(f.cari_id), f.fatura_no)])
                else:
                    acik = max(Decimal("0"), genel - tahsilat)
                kapanan = max(Decimal("0"), genel - acik) if not iptal_mi else Decimal("0")
                kapanma = kapanma_sekli_metni(
                    genel=genel,
                    kapanan=kapanan,
                    acik=acik,
                    tahsilatlar=tahsilat_map.get(int(f.id)) or [],
                    tahsilat_sekli=getattr(f, "tahsilat_sekli", None),
                    iptal=iptal_mi,
                    ayrintili=False,
                )
                sonuc.append({
                    "kapanan_tutar": kapanan,
                    "acik_tutar": acik,
                    "odeme_durumu": (
                        odeme_durumu(genel, kapanan)
                        if f.onaylandi and not iptal_mi
                        else ""
                    ),
                    "kapanma_sekli": kapanma,
                    "evrak_durumu": evrak_durumu(f.durum, f.onaylandi),
                    "cari_id": f.cari_id,
                    "id": f.id,
                    "fatura_no": f.fatura_no or "",
                    "fatura_tarihi": f.fatura_tarihi,
                    "islem_saati": f.islem_saati or "",
                    "vade_tarihi": f.vade_tarihi,
                    "musteri": f.cari.unvan if f.cari else "",
                    "cari_kodu": (f.cari.cari_kodu if f.cari else "") or "",
                    "cari_ad": f.cari.unvan if f.cari else "",
                    "vergi_no": (
                        (getattr(f.cari, "vergi_numarasi", None) or getattr(f.cari, "vergi_no", None) or "")
                        if f.cari
                        else ""
                    ),
                    "siparis_no": f.siparis.siparis_no if f.siparis else "",
                    "irsaliye_no": f.irsaliye.irsaliye_no if f.irsaliye else "",
                    "depo": f.depo or "",
                    "genel_toplam": genel,
                    "matrah": Decimal(str(getattr(f, "tl_matrah", 0) or 0)),
                    "kdv": Decimal(str(getattr(f, "tl_kdv", 0) or 0)),
                    "tahsilat_tutari": tahsilat,
                    "durum": f.durum or "",
                    "para_birimi": (getattr(f, "para_birimi", None) or "TRY"),
                    "onaylandi": bool(getattr(f, "onaylandi", False)),
                    "oncelikli": acik_onaysiz_fatura_mi(f.durum, getattr(f, "onaylandi", False)),
                    "created_by_full_name": getattr(f, "created_by_full_name", None),
                    "created_by_user_id": getattr(f, "created_by_user_id", None),
                    "satisi_giren": kaynak["kullanici"],
                    "kayit_kaynagi": kaynak["kaynak"],
                    "kayit_cihazi": kaynak["cihaz"],
                    "approved_by_full_name": getattr(f, "approved_by_full_name", None),
                    "approved_by_user_id": getattr(f, "approved_by_user_id", None),
                    "aciklama": getattr(f, "aciklama", None),
                    "tahsilat_alan_full_name": getattr(f, "tahsilat_alan_full_name", None),
                    "kasa_terminal": getattr(f, "kasa_terminal", None),
                    "tahsilat_sekli": getattr(f, "tahsilat_sekli", None),
                    "sales_person_id": getattr(f, "sales_person_id", None),
                    "sales_person_full_name": getattr(f, "sales_person_full_name", None),
                    "olusturma_tarihi": getattr(f, "olusturma_tarihi", None),
                    "document_type": "SALES_INVOICE",
                })
            return sonuc

    @staticmethod
    def getir(fatura_id):
        SatisFaturasiService._konsinye_schema_hazirla()
        with get_session() as session:
            return session.scalar(select(SatisFaturasi).options(
                selectinload(SatisFaturasi.cari), selectinload(SatisFaturasi.siparis),
                selectinload(SatisFaturasi.irsaliye), selectinload(SatisFaturasi.satirlar),
                selectinload(SatisFaturasi.tahsilatlar),
            ).where(SatisFaturasi.id == fatura_id))

    @staticmethod
    def acik_siparisler(cari_id=None):
        with get_session() as session:
            statement = (
                select(SatisSiparisi)
                .where(
                    SatisSiparisi.durum.notin_(("İPTAL", "FATURALI")),
                )
                .options(
                    selectinload(SatisSiparisi.cari),
                    selectinload(SatisSiparisi.satirlar),
                )
                .order_by(SatisSiparisi.id.desc())
            )
            if cari_id is not None:
                statement = statement.where(SatisSiparisi.cari_id == int(cari_id))
            siparisler = list(session.scalars(statement).all())
            # Faturalanacak kalan miktarı olanlar
            return [
                s
                for s in siparisler
                if any(
                    (satir.miktar or 0) - (satir.faturalanan_miktar or 0) > 0
                    for satir in (s.satirlar or [])
                )
            ]

    @staticmethod
    def acik_irsaliyeler(cari_id=None, siparis_id=None):
        """Faturalanacak kalanı olan sevk edilmiş / kısmi faturalı irsaliyeler."""
        from database.satis_irsaliyesi_service import faturalanacak_kalan

        with get_session() as session:
            statement = (
                select(SatisIrsaliyesi)
                .where(
                    SatisIrsaliyesi.durum.in_(
                        (
                            "AÇIK",
                            "SEVK EDİLDİ",
                            "TESLİM EDİLDİ",
                            "KISMİ FATURALANDI",
                            "TASLAK",
                        )
                    )
                )
                .options(
                    selectinload(SatisIrsaliyesi.cari),
                    selectinload(SatisIrsaliyesi.siparis),
                    selectinload(SatisIrsaliyesi.satirlar),
                )
                .order_by(SatisIrsaliyesi.id.desc())
            )
            if cari_id is not None:
                statement = statement.where(SatisIrsaliyesi.cari_id == int(cari_id))
            if siparis_id is not None:
                statement = statement.where(SatisIrsaliyesi.siparis_id == int(siparis_id))
            irsaliyeler = list(session.scalars(statement).all())
            return [
                ir
                for ir in irsaliyeler
                if (ir.durum or "").upper() not in ("İPTAL", "FATURALANDI")
                and any(faturalanacak_kalan(s) > 0 for s in (ir.satirlar or []))
            ]

    @staticmethod
    def _cari_borc_ve_finans_senkron(session, fatura) -> None:
        """SatisHareketi borcunu upsert eder; FATURA TAHSİLATI finansını geri alıp yeniden yazar.

        Stok / onaylandi dokunulmaz. Kur farkı kayıtları senkron öncesi iptal edilir,
        ardından güncel tahsilat satırlarından (pozitif tutar) yeniden üretilir.
        """
        from database.acik_kalem_service import AcikKalemService
        from database.kur_farki_service import KurFarkiService

        tarih = fatura.fatura_tarihi
        toplam = SatisFaturasiService.net_toplam(fatura)
        tahsilat_toplam = Decimal(str(fatura.tahsilat_tutari or 0))
        if tahsilat_toplam > toplam:
            raise ValueError("Toplam tahsilat fatura tutarını aşamaz.")

        FinansService.fatura_tahsilatini_geri_al(session, fatura.fatura_no)
        # Kur farkı yalnız döviz-sabit faturalarda üretilir; TRY'de sorguya gerek yok
        _pb = (getattr(fatura, "para_birimi", "TRY") or "TRY").upper()
        _borc = getattr(fatura, "borc_esasi", "TL_SABIT") or "TL_SABIT"
        if getattr(fatura, "id", None) and _pb != "TRY" and _borc == "DOVIZ_SABIT":
            KurFarkiService.kaynak_iptal(
                session,
                "satis_faturasi",
                int(fatura.id),
                f"Fatura tahsilat senkron {fatura.fatura_no}",
            )
            DovizService.kur_farki_fislerini_sil(session, fatura.fatura_no)

        hareket = session.scalar(
            select(SatisHareketi).where(SatisHareketi.belge_no == fatura.fatura_no)
        )
        if not hareket:
            hareket = SatisHareketi(cari_id=fatura.cari_id, belge_no=fatura.fatura_no)
            session.add(hareket)
        # Aktif tahsilat makbuzu kapatması + fatura içi tahsilat aynı faturada
        # toplamı aşarsa bankaya çift düşer (M00876 / RAY-00839 + TMK-2026-1164).
        # Kısmi fatura tahsilatı + kalan için TMK (toplam ≤ fatura) serbesttir.
        aktif_kap_satir: list[tuple[str, Decimal]] = []
        if getattr(hareket, "id", None):
            from database.models.cari import CariKapatma
            from database.models.finans import KasaMakbuzu

            aktif_kap_satir = [
                (str(b), Decimal(str(t or 0)))
                for b, t in session.execute(
                    select(CariKapatma.kaynak_belge_no, CariKapatma.tutar)
                    .join(KasaMakbuzu, KasaMakbuzu.belge_no == CariKapatma.kaynak_belge_no)
                    .where(
                        CariKapatma.hedef_hareket_id == int(hareket.id),
                        CariKapatma.iptal.is_(False),
                        CariKapatma.kaynak_tur == "TAHSILAT",
                        KasaMakbuzu.makbuz_turu == "TAHSILAT",
                        KasaMakbuzu.durum != "IPTAL",
                    )
                ).all()
            ]
            aktif_tmk_kap = sum((t for _, t in aktif_kap_satir), Decimal("0"))
            if (
                tahsilat_toplam > 0
                and aktif_tmk_kap > 0
                and (tahsilat_toplam + aktif_tmk_kap) > (toplam + Decimal("0.01"))
            ):
                belgeler = ", ".join(sorted({b for b, _ in aktif_kap_satir if b}))
                raise ValueError(
                    f"{fatura.fatura_no}: açık tahsilat makbuzu kapatması ({belgeler}, "
                    f"{aktif_tmk_kap:.2f} TL) ile fatura tahsilatı ({tahsilat_toplam:.2f} TL) "
                    f"fatura tutarını ({toplam:.2f} TL) aşıyor. Önce ilgili makbuzu iptal edin "
                    "veya fatura tahsilatını buna göre düzeltin."
                )
        hareket.cari_id = fatura.cari_id
        hareket.satis_tarihi = tarih
        hareket.satis_tutari = toplam
        # Fatura içi tahsilat düşülür; mevcut aktif makbuz kapatmaları da korunur
        # (senkron kalanı sıfırdan yazarken TMK kapatmasını yok saymasın).
        _aktif_kap_dus = sum((t for _, t in aktif_kap_satir), Decimal("0"))
        hareket.kalan_acik_tutar = max(Decimal("0"), toplam - tahsilat_toplam - _aktif_kap_dus)
        hareket.para_birimi = getattr(fatura, "para_birimi", "TRY") or "TRY"
        hareket.kur = Decimal(str(getattr(fatura, "kur", 1) or 1))
        hareket.borc_esasi = getattr(fatura, "borc_esasi", "TL_SABIT") or "TL_SABIT"
        if hareket.borc_esasi == "DOVIZ_SABIT" and hareket.para_birimi != "TRY":
            hareket.doviz_tutari = Decimal(str(getattr(fatura, "doviz_ara_toplam", 0) or 0))
            ek, ek_kdv = SatisFaturasiService.ek_fon_bedeli(fatura)
            if ek + ek_kdv > 0:
                from database.fon_service import FonService

                FonService._kur_dogrula(fatura)
                hareket.doviz_tutari += ((ek + ek_kdv) / hareket.kur).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
        else:
            hareket.doviz_tutari = Decimal("0")

        for th in fatura.tahsilatlar:
            if Decimal(str(th.tutar or 0)) <= 0:
                continue
            if (
                getattr(fatura, "borc_esasi", "TL_SABIT") == "DOVIZ_SABIT"
                and getattr(fatura, "para_birimi", "TRY") != "TRY"
            ):
                from database.kur_farki_service import KurFarkiService as _Kf

                try:
                    odeme_kuru = DovizService.kur_degeri(
                        th.tahsilat_tarihi,
                        fatura.para_birimi,
                        getattr(fatura, "kur_turu", "forex_selling"),
                    )
                except ValueError:
                    odeme_kuru = None
                session.flush()
                kf = _Kf.satis_fatura_tahsilati(session, fatura, th, odeme_kuru)
                if odeme_kuru is not None and kf is not None and kf.durum == "HESAPLANDI":
                    th.odeme_kuru = odeme_kuru
                    th.kur_farki = Decimal(str(kf.kur_farki))
                    DovizService.kur_farki_fisi_olustur(
                        session,
                        cari_id=fatura.cari_id,
                        fatura_no=fatura.fatura_no,
                        tarih=th.tahsilat_tarihi,
                        kur_farki=th.kur_farki,
                        para_birimi=fatura.para_birimi,
                        fatura_kuru=Decimal(str(getattr(fatura, "kur", 1) or 1)),
                        odeme_kuru=odeme_kuru,
                        sira=int(getattr(th, "id", 0) or 0)
                        or (list(fatura.tahsilatlar).index(th) + 1),
                        finans_hesap_adi=th.hesap,
                    )
                else:
                    th.odeme_kuru = Decimal(str(odeme_kuru or 0))
                    th.kur_farki = Decimal("0")
            FinansService.fatura_tahsilati(
                session,
                fatura.fatura_no,
                th.tahsilat_tarihi,
                th.tutar,
                th.odeme_sekli,
                th.hesap,
                cari_id=fatura.cari_id,
                sube_id=getattr(fatura, "sube_id", None),
            )

        # Sipariş rezerv avansı bu faturaya bağlanır (ikinci kasa yok); serbest FIFO avans sonra.
        if session.info.get("_fatura_cari_avans_atla") != int(fatura.cari_id):
            AcikKalemService.siparis_avansini_faturaya_tasi(session, fatura)
            AcikKalemService.avanslari_uygula(session, fatura.cari_id)

    @staticmethod
    @_fatura_no_kayit_korumasi("satis")
    def kaydet(veriler, satir_verileri, fatura_id=None, tahsilat_verileri=None):
        """Faturayı onaysız/taslak kaydeder: satırlar + tahsilat satırları (aynı transaction).

        Cari borç, FATURA TAHSİLATI finansı ve satış muhasebe fişi yazılmaz — bunlar
        yalnızca onayla() ile oluşur (Evo onaysız aktarım kuralı ile aynı).
        Stok çıkışı / FIFO yapmaz; durum AÇIK, onaylandi=False. Onaylı fatura
        düzenlenemez; önce onay_kaldir() çağrılmalıdır.
        """
        yazma_zorunlu("satis_duzenleme", "yeni_kayit")
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            require_user_session,
            stamp_create,
            stamp_update,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc
        tarih, vade = veriler["fatura_tarihi"], veriler["vade_tarihi"]
        if tarih > date.today():
            raise ValueError("Fatura tarihi gelecek bir tarih olamaz.")
        if vade < tarih:
            raise ValueError("Vade tarihi fatura tarihinden önce olamaz.")
        if not satir_verileri:
            raise ValueError("En az bir fatura satırı ekleyin.")
        if not fatura_id and veriler.get("cari_id"):
            from database.stok_sayim_donusum_service import sayim_cari_korumasi

            with get_session() as _koruma:
                sayim_cari_korumasi(_koruma, veriler.get("cari_id"), islem="satış faturası")
        from database.satis_personeli import secimi_dogrula

        # UI satış personeli alanını kaldırdı; yeni faturalarda boş bırakılabilir.
        # Mevcut faturalardaki değer (pasif personel dahil) korunur.
        sp_raw = veriler.get("sales_person_id")
        if not sp_raw:
            sp_id, sp_ad = None, None
        else:
            try:
                sp_id, sp_ad = secimi_dogrula(sp_raw, zorunlu=False)
            except ValueError:
                sp_id = int(sp_raw)
                sp_ad = (veriler.get("sales_person_full_name") or "").strip() or None
        tahsilat_verildi = tahsilat_verileri is not None
        tahsilat_verileri = list(tahsilat_verileri or [])
        beklenen_versiyon = veriler.get("row_version")
        from database.alis_fatura_kimlik import (
            sistem_cakisan,
            sistem_cakisma_metni,
            sistem_indeks_dene,
            sistem_no_temizle,
        )
        from database.database import engine as _firma_engine

        sistem_indeks_dene(_firma_engine, "satis_faturalari")
        from database import konsinye_satis_service as kss

        kss.kayit_oncesi_sema(satir_verileri)
        from database import satis_lot_service as sls

        sls.on_hazirlik(veriler, satir_verileri)
        lot_onceki = None
        lot_kimlikli = bool(veriler.get("_lot_istemci"))
        g_istek = veriler.get("_guncelleme_kimligi") if fatura_id else None
        g_ozet = sls.istek_ozeti(veriler, satir_verileri, tahsilat_verileri) if g_istek else None
        istenen_no = sistem_no_temizle(veriler.get("fatura_no"))
        with get_session() as session:
            if istenen_no and fatura_id:
                cakisan = sistem_cakisan(
                    session, SatisFaturasi, istenen_no, haric_id=fatura_id
                )
                if cakisan is not None:
                    raise ValueError(sistem_cakisma_metni(session, cakisan, istenen_no))
            yeni = False
            eski_fatura_no = None
            if fatura_id:
                from database.ortak_islem import kaynak_kilitle as _kilitle

                fatura = _kilitle(session, SatisFaturasi, fatura_id)
                if not fatura:
                    raise ValueError("Fatura bulunamadı.")
                if g_istek and sls.istek_kontrol(session, fatura.id, g_istek, g_ozet):
                    session.rollback()
                    return SatisFaturasiService.getir(int(fatura_id))
                if fatura.durum == "İPTAL":
                    raise ValueError("İptal edilmiş fatura düzenlenemez.")
                if getattr(fatura, "onaylandi", False):
                    from database import fatura_duzeltme_service as fds

                    session.rollback()
                    return fds.satis_duzelt(int(fatura_id), veriler, satir_verileri,
                                            tahsilat_verileri if tahsilat_verildi else None)
                mevcut_v = int(getattr(fatura, "row_version", 1) or 1)
                if beklenen_versiyon is not None and int(beklenen_versiyon) != mevcut_v:
                    raise sls.cakisma(fatura)
                sls.istek_yaz(session, fatura.id, g_istek, g_ozet)
                lot_onceki = sls.anlik(session, fatura)
                from database.fatura_cari_tasima_service import kayit_oncesi

                kss.cari_degisikligi_denetle(session, "SATIS", fatura, veriler)
                if kayit_oncesi(
                    session, "satis_faturasi", fatura, veriler, satir_verileri,
                    tahsilat_verileri if tahsilat_verildi else None,
                ):
                    tasinan_id = int(fatura.id)
                    tasinan_no = fatura.fatura_no
                    ciftler = list(zip(fatura.satirlar, satir_verileri))
                    kss.satis_tahsislerini_yaz(session, fatura, ciftler)
                    lot_iz = sls.kaydet(session, fatura, ciftler, lot_onceki, kimlikli=lot_kimlikli)
                    if lot_iz and int(fatura.row_version or 1) == mevcut_v:
                        fatura.row_version = mevcut_v + 1
                        stamp_update(fatura)
                    session.commit()
                    sls.denetim_yaz(tasinan_id, tasinan_no, lot_iz)
                    return SatisFaturasiService.getir(tasinan_id)
                onceki_irsaliye_satirlari = [
                    int(s.irsaliye_satiri_id) for s in fatura.satirlar if s.irsaliye_satiri_id
                ]
                eski_fatura_no = fatura.fatura_no
                SatisFaturasiService._baglantilari_geri_al(session, fatura.satirlar)
                fatura.satirlar.clear()
                eski_tahsilat_saatleri = [
                    (t.tahsilat_tarihi, Decimal(str(t.tutar or 0)), t.hesap, t.islem_saati)
                    for t in fatura.tahsilatlar
                ]
                fatura.tahsilatlar.clear()
                fatura.row_version = mevcut_v + 1
                if istenen_no:
                    fatura.fatura_no = istenen_no
            else:
                onceki_irsaliye_satirlari = []
                yeni = True
                from database.fatura_no_service import yeni_numara_hazirla

                fatura = SatisFaturasi(
                    fatura_no=yeni_numara_hazirla(session, "satis", veriler),
                    row_version=1,
                )
                session.add(fatura)
            fatura.fatura_tarihi, fatura.vade_tarihi = tarih, vade
            fatura.vade_gunu = (vade - tarih).days
            from database.islem_saati import belgeye_saat_yaz

            fatura_guncelleme = fatura.id is not None
            if not fatura_guncelleme:
                eski_tahsilat_saatleri = []
            belgeye_saat_yaz(session, fatura, tarih=tarih, veriler=veriler)
            for alan in ("cari_id", "siparis_id", "irsaliye_id", "depo", "aciklama", "dokuman_yolu"):
                setattr(fatura, alan, veriler.get(alan) or (("ANA DEPO" if alan == "depo" else None)))
            fatura.cari_id = int(veriler["cari_id"])
            from database.sube_service import SubeService

            fatura.sube_id = SubeService.transaction_subesi(session, veriler.get("sube_id"))
            adres_no = veriler.get("adres_no")
            try:
                fatura.adres_no = int(adres_no) if adres_no not in (None, "") else None
            except (TypeError, ValueError):
                fatura.adres_no = None
            fatura.adres_tipi = (veriler.get("adres_tipi") or "").strip() or None
            fatura.adres_metni = (veriler.get("adres_metni") or "").strip() or None
            pb = (veriler.get("para_birimi") or "TRY").upper()
            kur = decimal(veriler.get("kur", 1), "Kur", Decimal("0.000001"))
            StokService.belge_birimlerini_dogrula(
                session, satir_verileri, "Satış faturası",
                mevcut=[{"urun_kodu": e["kod"], "birim": e["birim"]}
                        for sid, e in (lot_onceki or {}).get("satirlar", {}).items()
                        if sls.kayitli_carpan(lot_onceki["harita"].get(sid))])
            satir_ciftleri = []
            for veri in satir_verileri:
                miktar = decimal(veri["miktar"], "Miktar", Decimal("0.0001"))
                doviz_satir = SatisFaturasiService._satir_doviz_alanlari(veri, kur, pb)
                if pb != "TRY":
                    veri = dict(veri)
                    veri["birim_fiyat"] = doviz_satir["tl_birim_fiyat"]
                irs_id, sip_id = veri.get("irsaliye_satiri_id"), veri.get("siparis_satiri_id")
                bagli = (session.get(SatisIrsaliyesiSatiri, int(irs_id)) if irs_id
                         else session.get(SatisSiparisiSatiri, int(sip_id)) if sip_id else None)
                if bagli is not None:
                    kaynak_birim = (bagli.birim or "Adet").strip() or "Adet"
                    if birim_anahtari(veri.get("birim") or "Adet") != birim_anahtari(kaynak_birim):
                        kaynaktan, belge = ("irsaliyeden", "irsaliye") if irs_id else ("siparişten", "sipariş")
                        raise ValueError(
                            f"{veri.get('urun_kodu')}: {kaynaktan} aktarılan satırın birimi "
                            f"{belge} birimiyle aynı olmalıdır ({kaynak_birim})."
                        )
                if irs_id:
                    from database.ortak_islem import kaynak_kilitle
                    kaynak = kaynak_kilitle(session, SatisIrsaliyesiSatiri, int(irs_id))
                    if not kaynak or miktar > kaynak.miktar - kaynak.faturalanan_miktar:
                        raise ValueError("Fatura miktarı irsaliyenin kalan miktarından büyük olamaz.")
                    kaynak.faturalanan_miktar += miktar
                    kaynak.fatura_belge_baglantisi = fatura.fatura_no
                    if kaynak.siparis_satiri_id:
                        from database.ortak_islem import kaynak_kilitle
                        siparis_satiri = kaynak_kilitle(session, SatisSiparisiSatiri, kaynak.siparis_satiri_id)
                        if siparis_satiri:
                            if miktar > siparis_satiri.miktar - siparis_satiri.faturalanan_miktar:
                                raise ValueError("Fatura miktarı siparişin kalan miktarından büyük olamaz.")
                            siparis_satiri.faturalanan_miktar += miktar
                            siparis_satiri.fatura_belge_baglantisi = fatura.fatura_no
                        sip_id = kaynak.siparis_satiri_id
                elif sip_id:
                    from database.ortak_islem import kaynak_kilitle
                    kaynak = kaynak_kilitle(session, SatisSiparisiSatiri, int(sip_id))
                    if not kaynak or miktar > kaynak.miktar - kaynak.faturalanan_miktar:
                        raise ValueError("Fatura miktarı siparişin kalan miktarından büyük olamaz.")
                    kaynak.faturalanan_miktar += miktar
                    kaynak.fatura_belge_baglantisi = fatura.fatura_no
                konsinye_sid = veri.get("konsinye_teslim_satiri_id")
                fatura.satirlar.append(
                    SatisFaturasiSatiri(
                        siparis_satiri_id=sip_id,
                        irsaliye_satiri_id=irs_id,
                        konsinye_teslim_satiri_id=int(konsinye_sid) if konsinye_sid else None,
                        urun_kodu=veri["urun_kodu"].strip(),
                        urun_adi=veri["urun_adi"].strip(),
                        barkod=veri.get("barkod") or None,
                        aciklama=veri.get("aciklama") or None,
                        lot_no=veri.get("lot_no") or None,
                        lot_cikisi=veri.get("lot_cikisi") or (
                            "Konsinye stokundan" if konsinye_sid else None
                        ),
                        miktar=miktar,
                        birim=veri.get("birim") or "Adet",
                        birim_fiyat=decimal(veri["birim_fiyat"], "Birim fiyat", Decimal("0")),
                        iskonto_orani=decimal(veri.get("iskonto_orani", 0), "İskonto 1", Decimal("0")),
                        iskonto_orani_2=decimal(veri.get("iskonto_orani_2", 0), "İskonto 2", Decimal("0")),
                        iskonto_orani_3=decimal(veri.get("iskonto_orani_3", 0), "İskonto 3", Decimal("0")),
                        kdv_orani=decimal(veri.get("kdv_orani", 20), "KDV", Decimal("0")),
                        fiyat_kdv_dahil=bool(veri.get("fiyat_kdv_dahil")),
                        fifo_birim_maliyeti=decimal(
                            veri.get("fifo_birim_maliyeti", 0), "FIFO maliyet", Decimal("0")
                        ),
                        son_alis_birim_maliyeti=decimal(
                            veri.get("son_alis_birim_maliyeti", 0), "Son alış maliyeti", Decimal("0")
                        ),
                        ortalama_birim_maliyeti=decimal(
                            veri.get("ortalama_birim_maliyeti", 0), "Ortalama maliyet", Decimal("0")
                        ),
                        agirlikli_ortalama_birim_maliyeti=decimal(
                            veri.get("agirlikli_ortalama_birim_maliyeti", 0),
                            "Ağırlıklı maliyet",
                            Decimal("0"),
                        ),
                        birim_fiyat_doviz=doviz_satir["birim_fiyat_doviz"],
                        tl_birim_fiyat=doviz_satir["tl_birim_fiyat"],
                        tl_tutar=doviz_satir["tl_tutar"],
                        referans_birim_fiyat=(
                            None
                            if veri.get("referans_birim_fiyat") in (None, "")
                            else decimal(veri["referans_birim_fiyat"], "Referans fiyat", Decimal("0"))
                        ),
                        manuel_fiyat=bool(veri.get("manuel_fiyat")),
                        hizmet_id=(
                            int(veri["hizmet_id"])
                            if veri.get("hizmet_id") not in (None, "")
                            else None
                        ),
                        hizmet_satiri=bool(
                            veri.get("hizmet_satiri") or veri.get("hizmet_id")
                        ),
                        dagitima_kapali=bool(
                            veri.get("dagitima_kapali")
                            or veri.get("fiyat_kilitli")
                            or veri.get("distribution_locked")
                        ),
                    )
                )
                satir_ciftleri.append((fatura.satirlar[-1], veri))

            tahsilat_toplam = Decimal("0")

            def _satir_saati(t_tarih, t_tutar, t_hesap, girilen):
                if fatura_guncelleme:
                    for i, (et, etut, eh, es) in enumerate(eski_tahsilat_saatleri):
                        if et == t_tarih and etut == t_tutar and eh == t_hesap:
                            eski_tahsilat_saatleri.pop(i)
                            return SatisFaturasiService._tahsilat_saati(
                                t_tarih, girilen, mevcut=es, session=session, guncelleme=True)
                    return SatisFaturasiService._tahsilat_saati(t_tarih, girilen, session=session)
                return SatisFaturasiService._tahsilat_saati(
                    t_tarih, girilen,
                    getattr(fatura, "islem_saati", None) if t_tarih == tarih else None,
                    session=session)

            for veri in tahsilat_verileri:
                tutar = decimal(veri["tutar"], "Tahsilat tutarı", Decimal("0.01"))
                odeme_sekli = (veri.get("odeme_sekli") or "").strip()
                hesap = (veri.get("hesap") or "").strip()
                if not odeme_sekli:
                    raise ValueError("Tahsilat ödeme şekli zorunludur.")
                if not hesap:
                    raise ValueError("Tahsilat hesabı zorunludur.")
                tahsilat_tarihi = veri.get("tahsilat_tarihi") or tarih
                if not hasattr(tahsilat_tarihi, "strftime"):
                    tahsilat_tarihi = tarih
                tahsilat_toplam += tutar
                fatura.tahsilatlar.append(
                    SatisFaturasiTahsilati(
                        tahsilat_tarihi=tahsilat_tarihi,
                        tutar=tutar,
                        odeme_sekli=odeme_sekli,
                        hesap=hesap,
                        aciklama=(veri.get("aciklama") or None),
                        islem_saati=_satir_saati(tahsilat_tarihi, tutar, hesap, veri.get("islem_saati")),
                    )
                )

            if not tahsilat_verileri and veriler.get("tahsilat_tutari") is not None:
                tahsilat_toplam = decimal(veriler.get("tahsilat_tutari", 0), "Tahsilat", Decimal("0"))
                if tahsilat_toplam > 0:
                    sekil = (veriler.get("tahsilat_sekli") or TAHSILAT_SEKILLERI[0]).strip()
                    hesap = (veriler.get("tahsilat_hesabi") or "").strip()
                    if not hesap:
                        raise ValueError("Tahsilat hesabı zorunludur.")
                    fatura.tahsilatlar.append(
                        SatisFaturasiTahsilati(
                            tahsilat_tarihi=tarih,
                            tutar=tahsilat_toplam,
                            odeme_sekli=sekil,
                            hesap=hesap,
                            aciklama="Fatura tahsilatı",
                            islem_saati=_satir_saati(
                                tarih, tahsilat_toplam, hesap,
                                None if fatura_guncelleme else veriler.get("islem_saati"),
                            ),
                        )
                    )

            toplam_dict = SatisFaturasiService.toplam(fatura.satirlar)
            SatisFaturasiService._doviz_alanlarini_yaz(fatura, veriler, toplam_dict)
            from database.fon_service import FonService

            # Ek fon bedeli ürün Net'ine (tl_genel_toplam) eklenmez; ödenecek toplamı artırır
            ek_bedel = FonService.ek_bedel_uygula(session, fatura)
            toplam = (Decimal(str(fatura.tl_genel_toplam or 0)) + ek_bedel["tutar"] + ek_bedel["kdv"])
            if pb != "TRY" and fatura.doviz_ara_toplam <= 0:
                doviz_ara = Decimal("0")
                for satir in fatura.satirlar:
                    if satir.birim_fiyat_doviz > 0:
                        brut, _, _ = SatisFaturasiService._satir_net(
                            satir.miktar,
                            satir.birim_fiyat_doviz,
                            satir.iskonto_orani,
                            satir.iskonto_orani_2,
                            satir.iskonto_orani_3,
                        )
                        doviz_ara += brut
                fatura.doviz_ara_toplam = doviz_ara.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            makbuz_tahsilati = (
                Decimal("0") if yeni else FinansService.fatura_bagli_makbuz_toplami(session, fatura.id)
            )
            if tahsilat_toplam + makbuz_tahsilati > toplam:
                if makbuz_tahsilati > 0:
                    raise ValueError(
                        "Toplam tahsilat fatura tutarını aşamaz: faturaya bağlı tahsilat makbuzlarıyla "
                        f"{makbuz_tahsilati:.2f} TL tahsil edilmiş."
                    )
                raise ValueError("Toplam tahsilat fatura tutarını aşamaz.")
            fatura.tahsilat_tutari = tahsilat_toplam + makbuz_tahsilati
            ilk = fatura.tahsilatlar[0] if fatura.tahsilatlar else None
            fatura.tahsilat_sekli = ilk.odeme_sekli if ilk else None
            fatura.tahsilat_hesabi = ilk.hesap if ilk else None
            # Kayıtlı fatura AÇIK + cari/finans; stok yalnız onayla() ile
            fatura.onaylandi = False
            fatura.durum = "AÇIK"
            fatura.sales_person_id = sp_id
            fatura.sales_person_full_name = sp_ad
            if yeni:
                stamp_create(fatura)
            else:
                stamp_update(fatura)
            session.flush()
            if yeni:
                from database import kayit_kaynagi

                kayit_kaynagi.damgala(session, kayit_kaynagi.SATIS, fatura)
            kss.satis_tahsislerini_yaz(session, fatura, satir_ciftleri)
            kss.fatura_baglarini_yaz(session, "SATIS", fatura)
            lot_iz = sls.kaydet(session, fatura, satir_ciftleri, lot_onceki, kimlikli=lot_kimlikli)
            if (
                eski_fatura_no
                and eski_fatura_no != fatura.fatura_no
            ):
                from database.acik_kalem_service import AcikKalemService
                from database.kur_farki_service import KurFarkiService

                FinansService.fatura_tahsilatini_geri_al(session, eski_fatura_no)
                KurFarkiService.kaynak_iptal(
                    session,
                    "satis_faturasi",
                    int(fatura.id),
                    f"Fatura no değişti {eski_fatura_no}→{fatura.fatura_no}",
                )
                DovizService.kur_farki_fislerini_sil(session, eski_fatura_no)
                AcikKalemService.belge_kalemlerini_sil(
                    session,
                    eski_fatura_no,
                    fatura.cari_id,
                    neden=f"Fatura no değişti {eski_fatura_no}",
                )
            # Onaysız taslak: varsa eski yanlış cari borcu temizle (yeniden kaydet)
            from database.acik_kalem_service import AcikKalemService

            eski_sh = session.scalar(
                select(SatisHareketi.id).where(SatisHareketi.belge_no == fatura.fatura_no)
            )
            if eski_sh is not None:
                FinansService.fatura_tahsilatini_geri_al(session, fatura.fatura_no)
                AcikKalemService.belge_kalemlerini_sil(
                    session,
                    fatura.fatura_no,
                    fatura.cari_id,
                    neden=f"Onaysız kaydet — cari borç kaldırıldı {fatura.fatura_no}",
                )
            SatisFaturasiService._durumlari_guncelle(
                session, fatura, onceki_irsaliye_satirlari=onceki_irsaliye_satirlari
            )
            try:
                session.flush()
                FonService.ek_bedel_kaydet(session, fatura, ek_bedel)
                session.flush()
            except IntegrityError as hata:
                metin = str(getattr(hata, "orig", hata)).lower()
                if "fatura_no" in metin or "uq_satis_sistem" in metin:
                    raise ValueError(
                        f"{fatura.fatura_no} sistem numarası başka bir satış faturasında kayıtlı. "
                        "Kayıt durduruldu; cari hareketi ve stok yazılmadı."
                    ) from hata
                raise ValueError("Fatura kaydedilemedi.") from hata
            fid = int(fatura.id)
            fno = fatura.fatura_no
            eylem = "FATURA_OLUSTUR" if yeni else "FATURA_DUZENLE"
            # Muhasebe fişi onayla() aşamasında (cari borç ile birlikte)
        audit_document(
            eylem,
            modul="satis_faturasi",
            kayit_id=str(fid),
            belge_no=fno,
        )
        sls.denetim_yaz(fid, fno, lot_iz)
        return SatisFaturasiService.getir(fid) or fatura

    @staticmethod
    def satis_personeli_guncelle(fatura_id, sales_person_id):
        """Onaylı fatura dahil satış personelini günceller; değişiklik audit'e yazılır."""
        yazma_zorunlu("satis_duzenleme")
        from database.satis_personeli import secimi_dogrula
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            require_user_session,
            stamp_update,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc
        sp_id, sp_ad = secimi_dogrula(sales_person_id)
        with get_session() as session:
            fatura = session.get(SatisFaturasi, int(fatura_id))
            if not fatura:
                raise ValueError("Fatura bulunamadı.")
            if fatura.durum == "İPTAL":
                raise ValueError("İptal edilmiş faturada satış personeli değiştirilemez.")
            eski_id = getattr(fatura, "sales_person_id", None)
            eski_ad = getattr(fatura, "sales_person_full_name", None)
            if eski_id is not None and int(eski_id) == int(sp_id):
                fid = int(fatura.id)
            else:
                fatura.sales_person_id = sp_id
                fatura.sales_person_full_name = sp_ad
                stamp_update(fatura)
                session.flush()
                fid = int(fatura.id)
            fno = fatura.fatura_no
            onayli = bool(getattr(fatura, "onaylandi", False))
            degisti = not (eski_id is not None and int(eski_id) == int(sp_id))
        if not degisti:
            return SatisFaturasiService.getir(int(fatura_id))
        if onayli:
            audit_document(
                "SATIS_PERSONELI_DEGISTI",
                modul="satis_faturasi",
                kayit_id=str(fid),
                belge_no=fno,
                eski={
                    "sales_person_id": eski_id,
                    "sales_person_full_name": eski_ad,
                },
                yeni={
                    "sales_person_id": sp_id,
                    "sales_person_full_name": sp_ad,
                },
            )
        else:
            audit_document(
                "FATURA_DUZENLE",
                modul="satis_faturasi",
                kayit_id=str(fid),
                belge_no=fno,
            )
        return SatisFaturasiService.getir(fid)

    @staticmethod
    def onayla(fatura_id, *, eksi_izin: bool = False, beklenen_versiyon=None):
        """Kayıtlı faturayı onaylar: cari borç + finans + stok çıkışı + onaylandi=True + fon.

        Onaysız kaydet cari borç yazmaz; mali etki burada bir kez oluşur.
        ``eksi_izin=True`` (Devir): stok yetersizliği engel değildir; negatif LOT yazılır
        ve raporlanır. Hayali stok girişi oluşturulmaz.
        """
        yazma_zorunlu("satis_duzenleme")
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            require_user_session,
            stamp_approve,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc
        eksi_satirlar: list[dict] = []
        from database import satis_lot_service as sls

        sls.sema_dene()
        with get_session() as session:
            # Eşzamanlı onay: satır kilidi + onaylandi kontrolü (çift stok/cari engeli)
            fatura = session.scalar(
                select(SatisFaturasi)
                .where(SatisFaturasi.id == int(fatura_id))
                .options(
                    selectinload(SatisFaturasi.satirlar),
                    selectinload(SatisFaturasi.tahsilatlar),
                )
                .with_for_update()
            )
            if not fatura:
                raise ValueError("Fatura bulunamadı.")
            if fatura.durum == "İPTAL":
                raise ValueError("İptal edilmiş fatura onaylanamaz.")
            if getattr(fatura, "onaylandi", False):
                raise ValueError("Bu fatura zaten onaylanmış.")
            if not fatura.satirlar:
                raise ValueError("Onay için en az bir fatura satırı gerekli.")
            if beklenen_versiyon is not None and int(beklenen_versiyon) != int(fatura.row_version or 1):
                raise sls.cakisma(fatura)

            tarih = fatura.fatura_tarihi
            if tarih > date.today():
                raise ValueError("Fatura tarihi gelecek bir tarih olamaz.")

            # Stok canlı kontrolü cari yazmadan önce (başarısızsa borç/hareket bırakılmaz)
            if sls.manuel_var(session, fatura.id):
                from database.konsinye_satis_service import satis_tahsisleri as _k_tahsis

                try:
                    sls.onay_hazirla(session, fatura, _k_tahsis(session, fatura.id))
                except sls.LotHatasi as hata:
                    raise sls.LotHatasi(f"Fatura onaylanamadı.\n{hata}", hata.satir) from hata
            if not eksi_izin:
                SatisFaturasiService._onay_oncesi_stok_yeterlilik(session, fatura)

            # Atomik rezervasyon: SQLite'da FOR UPDATE yok; çift onay/stok çıkışını engeller.
            # Başarısız devamda session rollback onaylandi'yi geri alır.
            claim = session.execute(
                update(SatisFaturasi)
                .where(
                    SatisFaturasi.id == int(fatura_id),
                    SatisFaturasi.onaylandi.is_(False),
                )
                .values(onaylandi=True)
            )
            if claim.rowcount != 1:
                raise ValueError("Bu fatura zaten onaylanmış.")
            fatura.onaylandi = True
            session.flush()

            # Cari borç + finans: onay anında (tekrar onayda senkron tek kaynak)
            from database.fatura_cari_tasima_service import (
                _askidaki_tahsisler, satis_yeniden_onay_geri_bagla,
            )

            _aski, _ = _askidaki_tahsisler(session, "satis_faturasi", fatura, onay_sirasinda=True)
            if _aski is not None and _aski.islem == "ASKI_TASI":
                session.info["_fatura_cari_avans_atla"] = int(fatura.cari_id)
            try:
                SatisFaturasiService._cari_borc_ve_finans_senkron(session, fatura)
                satis_yeniden_onay_geri_bagla(session, fatura)
            finally:
                session.info.pop("_fatura_cari_avans_atla", None)

            from database import konsinye_satis_service as kss

            tahsisler = kss.satis_tahsisleri(session, fatura.id)
            kss.kaynaklari_kilitle(session, tahsisler)
            kss.fatura_baglarini_onayla(session, "SATIS", fatura)
            lot_haritasi = sls.onay_hazirla(session, fatura, tahsisler)
            # Manuel seçilen lotlar, aynı faturadaki otomatik satırlardan önce ayrılır.
            for satir in sorted(fatura.satirlar,
                                key=lambda x: 0 if sls.kesin_dagilim(lot_haritasi.get(int(x.id))) else 1):
                lot_listesi = lot_haritasi.get(int(satir.id))
                # İrsaliyeden stok çıkışı yapılmışsa fatura satırında tekrar çıkış yapma
                skip_stok = False
                if getattr(satir, "hizmet_satiri", False) or getattr(satir, "hizmet_id", None):
                    satir.fifo_birim_maliyeti = Decimal("0")
                    satir.lot_cikisi = satir.lot_cikisi or "Hizmet — stok yok"
                    continue
                if getattr(satir, "konsinye_teslim_satiri_id", None):
                    # Satış bildiriminde stok zaten çıktı; tekrar düşürme
                    skip_stok = True
                    satir.lot_cikisi = satir.lot_cikisi or "Konsinye stokundan"
                    from database.models.konsinye import KonsinyeTeslimSatiri as _KSat

                    ks = session.get(_KSat, int(satir.konsinye_teslim_satiri_id))
                    if ks is not None:
                        satir.fifo_birim_maliyeti = Decimal(
                            str(getattr(ks, "fifo_birim_maliyet", 0) or 0)
                        )
                if getattr(satir, "irsaliye_satiri_id", None):
                    from database.satis_irsaliyesi_service import stok_cikis_gerekli

                    ir = SatisFaturasiService._satir_irsaliyesi(session, fatura, satir)
                    if ir is not None and not stok_cikis_gerekli(ir):
                        skip_stok = True
                        satir.lot_cikisi = "İrsaliye stokundan"
                        satir.fifo_birim_maliyeti = (
                            SatisFaturasiService.irsaliye_birim_maliyeti(session, satir) or Decimal("0")
                        )
                        if not getattr(satir, "konsinye_teslim_satiri_id", None):
                            sls.irsaliye_bagla(session, fatura, satir, ir)
                if skip_stok:
                    continue
                try:
                    kesin = sls.kesin_dagilim(lot_listesi)
                    if kesin:
                        carpan = sls.kayitli_carpan(lot_listesi)
                        stok_miktar = sls.q(sls.q(satir.miktar) * carpan)
                    else:
                        carpan = SatisFaturasiService._satir_carpani_kesin(session, satir)
                        stok_miktar = (Decimal(str(satir.miktar)) * carpan).quantize(Decimal("0.000001"))
                    satir.birim_carpani = carpan
                    if tahsisler.get(int(satir.id)):
                        stok_cikisi = kss.satis_satirini_cikar(
                            session, fatura, satir, tahsisler[int(satir.id)], stok_miktar, eksi_izin,
                            **({"kesin_lotlar": kesin} if kesin else {}),
                        )
                        if kesin:
                            sls.cikisi_bagla(session, fatura, satir, lot_listesi, stok_cikisi, carpan)
                    else:
                        if not kesin and not eksi_izin:
                            kesin = sls.onceki_oto(session, fatura, satir, lot_listesi, stok_miktar, carpan)
                        stok_cikisi = StokService.fatura_cikisi(
                            session,
                            fatura.fatura_no,
                            tarih,
                            satir.urun_kodu.strip(),
                            fatura.depo,
                            stok_miktar,
                            satir.lot_no or "",
                            eksi_izin=eksi_izin,
                            **({"kesin_lotlar": kesin} if kesin else {}),
                        )
                        sls.cikisi_bagla(session, fatura, satir, lot_listesi, stok_cikisi, carpan)
                except ValueError as hata:
                    mesaj = str(hata)
                    if "stok yetersiz" in mesaj.casefold() or "yetersiz" in mesaj.casefold():
                        raise ValueError(
                            f"Fatura onaylanamadı — eksi stoka izin yok.\n{mesaj}"
                        ) from hata
                    raise ValueError(f"Fatura onaylanamadı.\n{mesaj}") from hata
                satir.lot_cikisi = stok_cikisi["lot_cikisi"]
                satir.fifo_birim_maliyeti = stok_cikisi["fifo_birim_maliyeti"]
                if stok_cikisi.get("maliyet_belirsiz") or Decimal(str(stok_cikisi.get("eksi_miktar") or 0)) > 0:
                    eksi_satirlar.append(
                        {
                            "urun_kodu": satir.urun_kodu,
                            "eksi_miktar": str(stok_cikisi.get("eksi_miktar")),
                            "bilinen_miktar": str(stok_cikisi.get("bilinen_miktar")),
                            "bilinen_maliyet_toplam": str(stok_cikisi.get("bilinen_maliyet_toplam")),
                            "maliyet_belirsiz": True,
                            "lot_cikisi": stok_cikisi.get("lot_cikisi"),
                        }
                    )

            # Evrak durumu onayla AÇIK olur; ödenme ayrı izlenir (tahsilat_tutari / açık kalem).
            fatura.durum = "AÇIK"
            fatura.onaylandi = True
            stamp_approve(fatura)
            SatisFaturasiService._durumlari_guncelle(session, fatura)
            try:
                session.flush()
                from database.fon_service import FonService

                FonService.satis_onaylandi(session, fatura)
                session.flush()
            except IntegrityError as hata:
                raise ValueError("Fatura onaylanamadı.") from hata
            fid = int(fatura.id)
            fno = fatura.fatura_no
            from database.muhasebe_entegrasyon import muhasebe_hook

            # FIFO maliyet satırları onayda yazıldığı için fişi yenile
            muhasebe_hook("satis_faturasi_fisi", fid, yeniden=True, session=session)
        audit_document(
            "FATURA_ONAY",
            modul="satis_faturasi",
            kayit_id=str(fid),
            belge_no=fno,
            yeni={"eksi_izin": eksi_izin, "eksi_satirlar": eksi_satirlar} if eksi_satirlar else None,
        )
        fatura_son = SatisFaturasiService.getir(fid)
        if eksi_satirlar and fatura_son is not None:
            try:
                setattr(fatura_son, "_eksi_satirlar", eksi_satirlar)
            except Exception:
                pass
        return fatura_son

    @staticmethod
    def onay_kaldir(fatura_id):
        """Onayı kaldırır: stok + cari borç/finans mali etkisini geri alır; belge taslak kalır."""
        yazma_zorunlu("satis_duzenleme", "iptal")
        with get_session() as session:
            fatura = session.scalar(
                select(SatisFaturasi)
                .where(SatisFaturasi.id == int(fatura_id))
                .options(
                    selectinload(SatisFaturasi.satirlar),
                    selectinload(SatisFaturasi.tahsilatlar),
                )
            )
            if not fatura:
                raise ValueError("Fatura bulunamadı.")
            if fatura.durum == "İPTAL":
                raise ValueError("İptal edilmiş faturanın onayı kaldırılamaz.")
            if not getattr(fatura, "onaylandi", False):
                raise ValueError("Bu fatura zaten onaysız (taslak).")

            from database import satis_lot_service as sls

            sls.geri_al(session, fatura)
            StokService.fatura_cikislarini_geri_al(session, fatura.fatura_no)
            from database.konsinye_satis_service import fatura_baglarini_taslaga_al

            fatura_baglarini_taslaga_al(session, "SATIS", int(fatura.id))
            neden = f"Fatura onayı kaldırıldı {fatura.fatura_no}"
            FinansService.fatura_tahsilatini_geri_al(session, fatura.fatura_no)
            from database.acik_kalem_service import AcikKalemService

            from database.fatura_cari_tasima_service import satis_onay_kaldirma_kaydet

            satis_onay_kaldirma_kaydet(session, fatura)
            AcikKalemService.belge_kalemlerini_sil(
                session,
                fatura.fatura_no,
                fatura.cari_id,
                neden=neden,
            )
            fatura.onaylandi = False
            fatura.durum = "AÇIK"
            if hasattr(fatura, "approved_at"):
                fatura.approved_at = None
            SatisFaturasiService._durumlari_guncelle(session, fatura)
            from database.fon_service import FonService

            FonService.satis_onayi_geri_alindi(session, fatura, neden)
            try:
                session.flush()
                from database.muhasebe_entegrasyon import muhasebe_hook

                muhasebe_hook(
                    "satis_faturasi_iptal",
                    int(fatura.id),
                    neden,
                    session=session,
                )
            except IntegrityError as hata:
                raise ValueError("Onay kaldırılamadı.") from hata
            fid = int(fatura.id)
        return SatisFaturasiService.getir(fid)

    @staticmethod
    def tahsilatlari_guncelle(fatura_id, tahsilat_verileri, *, beklenen_idler=None):
        """Kayıtlı (İPTAL değil) faturada tahsilat satırlarını günceller; stok/onay dokunulmaz.

        Veride ``id`` varsa mevcut satır güncellenir; aksi halde tahsilatlar temizlenip
        yeniden yazılır. Header tahsilat alanları ve cari/finans senkronlanır.
        """
        yazma_zorunlu("satis_duzenleme")
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            require_user_session,
            stamp_update,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc
        tahsilat_verileri = list(tahsilat_verileri or [])
        with get_session() as session:
            fatura = session.scalar(
                select(SatisFaturasi)
                .where(SatisFaturasi.id == int(fatura_id))
                .options(
                    selectinload(SatisFaturasi.satirlar),
                    selectinload(SatisFaturasi.tahsilatlar),
                )
                .with_for_update()
            )
            if not fatura:
                raise ValueError("Fatura bulunamadı.")
            if fatura.durum == "İPTAL":
                raise ValueError("İptal edilmiş faturada tahsilat güncellenemez.")

            mevcut_by_id = {int(t.id): t for t in list(fatura.tahsilatlar) if t.id}
            id_ile = any(veri.get("id") not in (None, "") for veri in tahsilat_verileri)
            if beklenen_idler is not None and (
                {int(i) for i in beklenen_idler} != set(mevcut_by_id)
                or any(v.get("id") not in (None, "") and int(v["id"]) not in mevcut_by_id
                       for v in tahsilat_verileri)
            ):
                raise ValueError(
                    "Bu faturanın tahsilatları başka bir ekranda silinmiş veya değiştirilmiş. "
                    "Kayıt yapılmadı; güncel tahsilatlar yüklendi."
                )

            tahsilat_toplam = Decimal("0")
            if id_ile:
                kullanilan: set[int] = set()
                for veri in tahsilat_verileri:
                    tutar = decimal(veri["tutar"], "Tahsilat tutarı", Decimal("0.01"))
                    odeme_sekli = (veri.get("odeme_sekli") or "").strip()
                    hesap = (veri.get("hesap") or "").strip()
                    if not odeme_sekli:
                        raise ValueError("Tahsilat ödeme şekli zorunludur.")
                    if not hesap:
                        raise ValueError("Tahsilat hesabı zorunludur.")
                    tahsilat_tarihi = veri.get("tahsilat_tarihi") or fatura.fatura_tarihi
                    if not hasattr(tahsilat_tarihi, "strftime"):
                        tahsilat_tarihi = fatura.fatura_tarihi
                    raw_id = veri.get("id")
                    th = None
                    if raw_id not in (None, ""):
                        try:
                            th = mevcut_by_id.get(int(raw_id))
                        except (TypeError, ValueError):
                            th = None
                    if th is None:
                        th = SatisFaturasiTahsilati(fatura_id=fatura.id)
                        fatura.tahsilatlar.append(th)
                    else:
                        kullanilan.add(int(th.id))
                    th.tahsilat_tarihi = tahsilat_tarihi
                    th.tutar = tutar
                    th.odeme_sekli = odeme_sekli
                    th.hesap = hesap
                    th.aciklama = (veri.get("aciklama") or None)
                    th.islem_saati = SatisFaturasiService._tahsilat_saati(
                        tahsilat_tarihi,
                        veri.get("islem_saati"),
                        mevcut=getattr(th, "islem_saati", None),
                        session=session,
                        guncelleme=True,
                    )
                    tahsilat_toplam += tutar
                for tid, th in list(mevcut_by_id.items()):
                    if tid not in kullanilan:
                        fatura.tahsilatlar.remove(th)
                        session.delete(th)
            else:
                fatura.tahsilatlar.clear()
                session.flush()
                for veri in tahsilat_verileri:
                    tutar = decimal(veri["tutar"], "Tahsilat tutarı", Decimal("0.01"))
                    odeme_sekli = (veri.get("odeme_sekli") or "").strip()
                    hesap = (veri.get("hesap") or "").strip()
                    if not odeme_sekli:
                        raise ValueError("Tahsilat ödeme şekli zorunludur.")
                    if not hesap:
                        raise ValueError("Tahsilat hesabı zorunludur.")
                    tahsilat_tarihi = veri.get("tahsilat_tarihi") or fatura.fatura_tarihi
                    if not hasattr(tahsilat_tarihi, "strftime"):
                        tahsilat_tarihi = fatura.fatura_tarihi
                    tahsilat_toplam += tutar
                    fatura.tahsilatlar.append(
                        SatisFaturasiTahsilati(
                            tahsilat_tarihi=tahsilat_tarihi,
                            tutar=tutar,
                            odeme_sekli=odeme_sekli,
                            hesap=hesap,
                            aciklama=(veri.get("aciklama") or None),
                            islem_saati=SatisFaturasiService._tahsilat_saati(
                                tahsilat_tarihi, veri.get("islem_saati"), session=session
                            ),
                        )
                    )

            toplam = SatisFaturasiService.net_toplam(fatura)
            makbuz_tahsilati = FinansService.fatura_bagli_makbuz_toplami(session, fatura.id)
            if tahsilat_toplam + makbuz_tahsilati > toplam:
                if makbuz_tahsilati > 0:
                    raise ValueError(
                        "Toplam tahsilat fatura tutarını aşamaz: faturaya bağlı tahsilat makbuzlarıyla "
                        f"{makbuz_tahsilati:.2f} TL tahsil edilmiş."
                    )
                raise ValueError("Toplam tahsilat fatura tutarını aşamaz.")
            fatura.tahsilat_tutari = tahsilat_toplam + makbuz_tahsilati
            ilk = fatura.tahsilatlar[0] if fatura.tahsilatlar else None
            fatura.tahsilat_sekli = ilk.odeme_sekli if ilk else None
            fatura.tahsilat_hesabi = ilk.hesap if ilk else None
            stamp_update(fatura)
            session.flush()
            # Onaysız taslakta cari/finans yazılmaz; onaylıysa senkron
            if getattr(fatura, "onaylandi", False):
                SatisFaturasiService._cari_borc_ve_finans_senkron(session, fatura)
                try:
                    session.flush()
                except IntegrityError as hata:
                    raise ValueError("Tahsilatlar güncellenemedi.") from hata
                from database.muhasebe_entegrasyon import muhasebe_hook

                muhasebe_hook(
                    "satis_faturasi_fisi", int(fatura.id), yeniden=True, session=session
                )
            fid = int(fatura.id)
            fno = fatura.fatura_no
        audit_document(
            "FATURA_TAHSILAT_GUNCELLE",
            modul="satis_faturasi",
            kayit_id=str(fid),
            belge_no=fno,
        )
        return SatisFaturasiService.getir(fid)

    @staticmethod
    def iptal_et(fatura_id, sebep: str | None = None):
        yazma_zorunlu("satis_duzenleme", "iptal")
        from database.user_audit import (
            OturumGerekli,
            audit_document,
            require_user_session,
            stamp_cancel,
        )

        try:
            require_user_session()
        except OturumGerekli as exc:
            raise ValueError(str(exc)) from exc
        neden = (sebep or "").strip()
        if not neden:
            raise ValueError("İptal nedeni zorunludur.")
        onayliydi = False
        with get_session() as session:
            fatura = session.scalar(
                select(SatisFaturasi)
                .options(selectinload(SatisFaturasi.satirlar))
                .where(SatisFaturasi.id == fatura_id)
            )
            if not fatura:
                raise ValueError("Fatura bulunamadı.")
            if getattr(fatura, "is_deleted", False):
                raise ValueError("Fatura zaten silinmiş.")
            if fatura.durum != "İPTAL":
                onayliydi = bool(getattr(fatura, "onaylandi", False))
                SatisFaturasiService._baglantilari_geri_al(session, fatura.satirlar)
                cari_var = session.scalar(
                    select(SatisHareketi.id).where(SatisHareketi.belge_no == fatura.fatura_no)
                ) is not None
                if onayliydi:
                    from database import satis_lot_service as sls

                    sls.geri_al(session, fatura)
                    StokService.fatura_cikislarini_geri_al(session, fatura.fatura_no)
                # V2: kaydet cari/finans yazdığı için onaysız kayıtta da mali geri al
                if onayliydi or cari_var:
                    FinansService.fatura_tahsilatini_geri_al(session, fatura.fatura_no)
                    from database.kur_farki_service import KurFarkiService

                    _pb = (getattr(fatura, "para_birimi", "TRY") or "TRY").upper()
                    _borc = getattr(fatura, "borc_esasi", "TL_SABIT") or "TL_SABIT"
                    if _pb != "TRY" and _borc == "DOVIZ_SABIT":
                        KurFarkiService.kaynak_iptal(
                            session,
                            "satis_faturasi",
                            int(fatura.id),
                            f"Fatura iptal {fatura.fatura_no}",
                        )
                        DovizService.kur_farki_fislerini_sil(session, fatura.fatura_no)
                    from database.acik_kalem_service import AcikKalemService

                    AcikKalemService.belge_kalemlerini_sil(
                        session,
                        fatura.fatura_no,
                        fatura.cari_id,
                        neden=f"Fatura iptal {fatura.fatura_no}",
                    )
                if onayliydi:
                    from database.fon_service import FonService

                    FonService.satis_onayi_geri_alindi(session, fatura, f"Fatura iptal: {neden}")
                fatura.onaylandi = False
                fatura.durum = "İPTAL"
                stamp_cancel(fatura, neden)
                SatisFaturasiService._durumlari_guncelle(session, fatura)
                fid = int(fatura.id)
                fno = fatura.fatura_no
                if onayliydi or cari_var:
                    from database.muhasebe_entegrasyon import muhasebe_hook

                    muhasebe_hook(
                        "satis_faturasi_iptal",
                        fid,
                        f"Fatura iptal: {neden}",
                        session=session,
                    )
            else:
                return

        audit_document(
            "FATURA_IPTAL",
            modul="satis_faturasi",
            kayit_id=str(fid),
            belge_no=fno,
            yeni={"cancellation_reason": neden},
        )
        from database.deleted_record_service import ENTITY_SATIS_FATURA, safe_log_cancel

        safe_log_cancel(ENTITY_SATIS_FATURA, fatura_id, note=f"Satış faturası iptal: {neden}")

    @staticmethod
    def taslak_sil(fatura_id, *, reason: str, note: str | None = None, critical_confirm: str | None = None):
        """Yalnızca TASLAK faturaları soft-delete + silme günlüğü."""
        from database.deleted_record_service import AuditDeleteService, ENTITY_SATIS_FATURA

        return AuditDeleteService.delete_record(
            ENTITY_SATIS_FATURA,
            fatura_id,
            reason=reason,
            note=note,
            deletion_type="soft",
            critical_confirm=critical_confirm,
        )

    @staticmethod
    def _baglantilari_geri_al(session, satirlar):
        satirlar = list(satirlar)
        if any(getattr(s, "konsinye_teslim_satiri_id", None) for s in satirlar):
            from database.konsinye_satis_service import fatura_baglarini_coz

            fatura_baglarini_coz(session, "SATIS", int(satirlar[0].fatura_id))
        for satir in satirlar:
            if satir.irsaliye_satiri_id:
                kaynak = session.get(SatisIrsaliyesiSatiri, satir.irsaliye_satiri_id)
                if kaynak:
                    kaynak.faturalanan_miktar = max(Decimal("0"), kaynak.faturalanan_miktar - satir.miktar)
                    if kaynak.siparis_satiri_id:
                        siparis_satiri = session.get(SatisSiparisiSatiri, kaynak.siparis_satiri_id)
                        if siparis_satiri:
                            siparis_satiri.faturalanan_miktar = max(
                                Decimal("0"), siparis_satiri.faturalanan_miktar - satir.miktar
                            )
            elif satir.siparis_satiri_id:
                kaynak = session.get(SatisSiparisiSatiri, satir.siparis_satiri_id)
                if kaynak:
                    kaynak.faturalanan_miktar = max(Decimal("0"), kaynak.faturalanan_miktar - satir.miktar)

    @staticmethod
    def _baglantilari_yeniden_uygula(session, satirlar):
        """Geri yüklenen taslak: faturalanan miktarları kalanı aşmadan yeniden ayırır."""
        satirlar = list(satirlar)
        if any(getattr(s, "konsinye_teslim_satiri_id", None) for s in satirlar):
            from database.konsinye_satis_service import fatura_baglarini_yaz

            fatura_baglarini_yaz(session, "SATIS", session.get(SatisFaturasi, int(satirlar[0].fatura_id)))
        for satir in satirlar:
            miktar = Decimal(str(satir.miktar or 0))
            if satir.irsaliye_satiri_id:
                from database.ortak_islem import kaynak_kilitle
                kaynak = kaynak_kilitle(session, SatisIrsaliyesiSatiri, satir.irsaliye_satiri_id)
                if kaynak is None or miktar > kaynak.miktar - kaynak.faturalanan_miktar:
                    raise ValueError(
                        f"{satir.urun_kodu}: irsaliyenin kalan miktarı başka faturaya aktarılmış; geri yüklenemez."
                    )
                kaynak.faturalanan_miktar += miktar
                if kaynak.siparis_satiri_id:
                    from database.ortak_islem import kaynak_kilitle
                    siparis_satiri = kaynak_kilitle(session, SatisSiparisiSatiri, kaynak.siparis_satiri_id)
                    if siparis_satiri is not None:
                        if miktar > siparis_satiri.miktar - siparis_satiri.faturalanan_miktar:
                            raise ValueError(
                                f"{satir.urun_kodu}: siparişin kalan miktarı başka faturaya aktarılmış; geri yüklenemez."
                            )
                        siparis_satiri.faturalanan_miktar += miktar
            elif satir.siparis_satiri_id:
                from database.ortak_islem import kaynak_kilitle
                kaynak = kaynak_kilitle(session, SatisSiparisiSatiri, satir.siparis_satiri_id)
                if kaynak is None or miktar > kaynak.miktar - kaynak.faturalanan_miktar:
                    raise ValueError(
                        f"{satir.urun_kodu}: siparişin kalan miktarı başka faturaya aktarılmış; geri yüklenemez."
                    )
                kaynak.faturalanan_miktar += miktar

    @staticmethod
    def _satir_irsaliyesi(session, fatura, satir):
        kaynak = session.get(SatisIrsaliyesiSatiri, int(satir.irsaliye_satiri_id))
        irsaliye_id = kaynak.irsaliye_id if kaynak is not None else fatura.irsaliye_id
        return session.get(SatisIrsaliyesi, irsaliye_id) if irsaliye_id else None

    @staticmethod
    def irsaliye_birim_maliyeti(session, satir) -> Decimal | None:
        """İrsaliyeden gelen fatura satırının temel birim başına maliyeti: irsaliyenin aynı ürüne ait
        İRSALİYE ÇIKIŞ hareketlerinin ağırlıklı ortalaması. Stok çıkışı bulunamazsa None (tahmin yok)."""
        from database.models.stok import StokHareketi, StokKarti

        if not getattr(satir, "irsaliye_satiri_id", None):
            return None
        fatura = getattr(satir, "fatura", None)
        ir = SatisFaturasiService._satir_irsaliyesi(session, fatura, satir) if fatura is not None else None
        if ir is None:
            kaynak = session.get(SatisIrsaliyesiSatiri, int(satir.irsaliye_satiri_id))
            ir = session.get(SatisIrsaliyesi, kaynak.irsaliye_id) if kaynak is not None else None
        if ir is None or not ir.irsaliye_no:
            return None
        stok_id = session.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == (satir.urun_kodu or "").strip()))
        if stok_id is None:
            return None
        hareketler = session.execute(
            select(StokHareketi.miktar, StokHareketi.birim_maliyet).where(
                StokHareketi.belge_no == ir.irsaliye_no,
                StokHareketi.hareket_turu == "İRSALİYE ÇIKIŞ",
                StokHareketi.stok_id == stok_id,
            )
        ).all()
        miktar = sum((Decimal(str(m or 0)) for m, _ in hareketler), Decimal("0"))
        if miktar <= 0:
            return None
        tutar = sum((Decimal(str(m or 0)) * Decimal(str(b or 0)) for m, b in hareketler), Decimal("0"))
        return (tutar / miktar).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    @staticmethod
    def satir_birim_maliyeti(session, satir) -> Decimal | None:
        """Satış satırında kaydedilen maliyet (temel birim başına). Stok çıkışı irsaliyede olduysa
        irsaliyenin çıkış maliyeti; maliyet bilinmiyorsa None."""
        mb = getattr(satir, "fifo_birim_maliyeti", None)
        if mb is not None and Decimal(str(mb)) > 0:
            return Decimal(str(mb))
        if getattr(satir, "irsaliye_satiri_id", None):
            return SatisFaturasiService.irsaliye_birim_maliyeti(session, satir)
        return Decimal(str(mb)) if mb is not None else None

    @staticmethod
    def _durumlari_guncelle(session, fatura, onceki_irsaliye_satirlari=()):
        from database.satis_siparisi_service import SatisSiparisiService
        from database.satis_irsaliyesi_service import fatura_sonrasi_durum

        siparis_id = fatura.siparis_id
        irsaliye_idleri = {int(fatura.irsaliye_id)} if fatura.irsaliye_id else set()
        satir_idleri = [
            int(s.irsaliye_satiri_id) for s in fatura.satirlar if getattr(s, "irsaliye_satiri_id", None)
        ] + [int(i) for i in onceki_irsaliye_satirlari or ()]
        if satir_idleri:
            irsaliye_idleri |= {
                int(i)
                for i in session.scalars(
                    select(SatisIrsaliyesiSatiri.irsaliye_id).where(
                        SatisIrsaliyesiSatiri.id.in_(satir_idleri)
                    )
                ).all()
            }
        for irsaliye_id in sorted(irsaliye_idleri):
            belge = session.scalar(select(SatisIrsaliyesi).options(selectinload(SatisIrsaliyesi.satirlar)).where(SatisIrsaliyesi.id == irsaliye_id))
            if belge is None or belge.durum == "İPTAL":
                continue
            kalan = [s.miktar - s.faturalanan_miktar for s in belge.satirlar]
            if kalan and all(x <= 0 for x in kalan):
                belge.durum = "FATURALANDI"
            elif any(s.faturalanan_miktar > 0 for s in belge.satirlar):
                belge.durum = "KISMİ FATURALANDI"
            elif belge.durum in ("FATURALANDI", "KISMİ FATURALANDI"):
                belge.durum = fatura_sonrasi_durum(belge)
            if not siparis_id:
                siparis_id = belge.siparis_id
        SatisSiparisiService.durumu_guncelle(session, siparis_id)

    @staticmethod
    def _satir_net(miktar, fiyat, iskonto1=0, iskonto2=0, iskonto3=0):
        """Üç kademeli iskonto sonrası KDV matrahı; kuruş hassasiyeti (0,01).

        Tam TL alta/üste yuvarlama yok — satır tutarı kuruşlu kalır.
        Birim fiyat / miktar hassasiyeti korunur; matrah kuruşa HALF_UP.
        """
        from database.iskonto_hesap_service import satir_net_brut_indirim, yuvarla_kurus

        brut, indirim, net = satir_net_brut_indirim(
            miktar, fiyat, iskonto1, iskonto2, iskonto3
        )
        net = yuvarla_kurus(net, "normal")
        if indirim == 0:
            brut = net
            indirim = Decimal("0")
        else:
            brut = yuvarla_kurus(brut, "normal")
            indirim = yuvarla_kurus(brut - net, "normal")
        return brut, indirim, net

    @staticmethod
    def urun_satis_hareketleri(urun_kodu: str, cari_id: int | None = None) -> list[dict[str, Any]]:
        """Ürün satış fatura satırları (yeniden eskiye). cari_id verilirse yalnızca o müşteri."""
        urun_kodu = (urun_kodu or "").strip()
        if not urun_kodu:
            return []
        with get_session() as session:
            statement = (
                select(SatisFaturasiSatiri)
                .join(SatisFaturasi)
                .where(
                    SatisFaturasi.durum != "İPTAL",
                    SatisFaturasiSatiri.urun_kodu == urun_kodu,
                )
                .options(
                    selectinload(SatisFaturasiSatiri.fatura).selectinload(SatisFaturasi.cari),
                )
                .order_by(SatisFaturasi.fatura_tarihi.desc(), SatisFaturasiSatiri.id.desc())
            )
            if cari_id is not None:
                statement = statement.where(SatisFaturasi.cari_id == int(cari_id))
            kayitlar = []
            for satir in session.scalars(statement).all():
                miktar = Decimal(str(satir.miktar or 0))
                fiyat = Decimal(str(satir.birim_fiyat or 0))
                _, _, net_toplam = SatisFaturasiService._satir_net(
                    miktar,
                    fiyat,
                    satir.iskonto_orani,
                    getattr(satir, "iskonto_orani_2", 0) or 0,
                    getattr(satir, "iskonto_orani_3", 0) or 0,
                )
                net_birim = (net_toplam / miktar) if miktar else Decimal("0")
                cari = satir.fatura.cari if satir.fatura else None
                kayitlar.append({
                    "tarih": satir.fatura.fatura_tarihi if satir.fatura else None,
                    "belge_no": satir.fatura.fatura_no if satir.fatura else "",
                    "islem_saati": satir.fatura.islem_saati if satir.fatura else None,
                    "fatura_id": satir.fatura.id if satir.fatura else None,
                    "satir_id": satir.id,
                    "musteri": f"{cari.cari_kodu} - {cari.unvan}" if cari else "",
                    "miktar": miktar,
                    "birim": satir.birim or "",
                    "net_fiyat": net_birim,
                })
            return kayitlar

    @staticmethod
    def urun_net_toplam(fatura) -> Decimal:
        """Ürünlerin uzlaşma/genel işlem sonrası Net'i (yoksa satır toplamı); ek fon bedeli hariç."""
        from database.fatura_genel_toplam_service import fatura_net_toplami

        return fatura_net_toplami(
            fatura, SatisFaturasiService.toplam(fatura.satirlar)["genel_toplam"]
        )

    @staticmethod
    def ek_fon_bedeli(fatura) -> tuple[Decimal, Decimal]:
        return (
            Decimal(str(getattr(fatura, "fon_ek_bedel_tutari", 0) or 0)),
            Decimal(str(getattr(fatura, "fon_ek_bedel_kdv", 0) or 0)),
        )

    @staticmethod
    def net_toplam(fatura) -> Decimal:
        """Cari borç ve tahsilat esası (ödenecek toplam): ürün Net'i + ek fon bedeli + KDV'si."""
        ek, ek_kdv = SatisFaturasiService.ek_fon_bedeli(fatura)
        return SatisFaturasiService.urun_net_toplam(fatura) + ek + ek_kdv

    @staticmethod
    def toplam(satirlar):
        ara = iskonto = kdv = Decimal("0")
        kurus = Decimal("0.01")
        for satir in satirlar:
            get = satir.get if isinstance(satir, dict) else lambda a, d=0: getattr(satir, a, d)
            miktar = decimal(get("miktar"), "Miktar")
            fiyat = decimal(get("birim_fiyat", get("birim_satis_fiyati", 0)), "Birim fiyat")
            from database.fiyat_esas_service import fiyat_kdv_dahil_mi, haric_birim_fiyat

            fiyat = haric_birim_fiyat(fiyat, get("kdv_orani", 0), fiyat_kdv_dahil_mi(satir))
            brut, indirim, net = SatisFaturasiService._satir_net(
                miktar,
                fiyat,
                get("iskonto_orani", 0),
                get("iskonto_orani_2", 0),
                get("iskonto_orani_3", 0),
            )
            net = net.quantize(kurus, rounding=ROUND_HALF_UP)
            satir_kdv = (net * decimal(get("kdv_orani", 0), "KDV") / Decimal("100")).quantize(
                kurus, rounding=ROUND_HALF_UP
            )
            ara += brut.quantize(kurus, rounding=ROUND_HALF_UP)
            iskonto += indirim.quantize(kurus, rounding=ROUND_HALF_UP)
            kdv += satir_kdv
        ara = ara.quantize(kurus, rounding=ROUND_HALF_UP)
        iskonto = iskonto.quantize(kurus, rounding=ROUND_HALF_UP)
        kdv = kdv.quantize(kurus, rounding=ROUND_HALF_UP)
        genel = (ara - iskonto + kdv).quantize(kurus, rounding=ROUND_HALF_UP)
        return {"ara_toplam": ara, "iskonto": iskonto, "kdv": kdv, "genel_toplam": genel}

    @staticmethod
    def bakiye_ozeti(cari_id, eklenecek=Decimal("0"), vade=None, haric_fatura_no=None):
        """Cari net bakiye + isteğe bağlı bu fatura açığı (müşteri listesi ile aynı kaynak).

        haric_fatura_no: düzenlenen fatura belge no (Eski Bakiye'de çift sayım yok).
        eklenecek: bu faturanın açık tutarı → Yeni Bakiye = Eski + eklenecek.
        """
        from database.cari_bakiye_service import fatura_eski_yeni_bakiye

        eklenecek = Decimal(str(eklenecek or 0))
        ozet = fatura_eski_yeni_bakiye(
            int(cari_id),
            exclude_belge_no=haric_fatura_no,
            belge_etkisi=eklenecek,
            tani_log=False,
        )
        # Ağırlıklı ortalama vade (UI): açık SatisHareketi + eklenecek
        ortalama = None
        with get_session() as session:
            hs = session.scalars(
                select(SatisHareketi).where(
                    SatisHareketi.cari_id == int(cari_id),
                    SatisHareketi.kalan_acik_tutar != 0,
                )
            ).all()
            agirlik = Decimal("0")
            agirlik_pay = Decimal("0")
            haric = (haric_fatura_no or "").strip()
            for h in hs:
                if haric and (h.belge_no or "") == haric:
                    continue
                kalan = Decimal(str(h.kalan_acik_tutar or 0))
                if kalan <= 0:
                    continue
                tarih = h.satis_tarihi or date.today()
                agirlik += Decimal(tarih.toordinal()) * kalan
                agirlik_pay += kalan
            if eklenecek > 0:
                agirlik += Decimal((vade or date.today()).toordinal()) * eklenecek
                agirlik_pay += eklenecek
            if agirlik_pay > 0:
                ortalama = date.fromordinal(int(agirlik / agirlik_pay))
        return {"bakiye": ozet["yeni_bakiye"], "ortalama_vade": ortalama, "eski_bakiye": ozet["eski_bakiye"]}

    @staticmethod
    def otomatik_lot_no(firma_adi, tarih=None):
        onek = "".join(c for c in (firma_adi or "").upper() if c.isalnum())[:4] or "LOT"
        return f"{onek}-{(tarih or date.today()):%Y%m%d}"

    @staticmethod
    def fatura_no_ayir(session) -> str:
        """Ortak firma sayacından satış fatura numarası tahsis eder."""
        from database.fatura_no_service import ayir

        return ayir(session, "satis")

    @staticmethod
    def fatura_no():
        """RAY-00001 formatında sonraki satış fatura numarası (tüketmeyen önizleme)."""
        from database.fatura_no_service import onizle

        return onizle("satis")

    # ── Sevkiyat / teslimat kopyaları (faturaya kalıcı, kaynak irsaliyeden bağımsız) ──

    _SEVKIYAT_ALANLAR = (
        "irsaliye_id",
        "irsaliye_no",
        "irsaliye_tarihi",
        "sevk_adresi",
        "sevk_il",
        "sevk_ilce",
        "planlanan_teslim",
        "teslim_kisi",
        "teslim_telefon",
        "sevkiyat_yontemi",
        "nakliyeci",
        "arac_plaka",
        "sofor_adi",
        "sofor_telefon",
        "takip_no",
        "sevk_notu",
        "fiili_sevk_tarihi",
    )

    _schema_sevkiyat_hazir = False

    @staticmethod
    def sevkiyat_schema_hazirla() -> None:
        if SatisFaturasiService._schema_sevkiyat_hazir:
            return
        from database.database import Base, engine

        if engine is None:
            return
        import database.models.satis_faturasi  # noqa: F401

        Base.metadata.create_all(bind=engine, tables=[SatisFaturaSevkiyati.__table__])
        SatisFaturasiService._schema_sevkiyat_hazir = True

    @staticmethod
    def sevkiyat_irsaliyeden(irsaliye) -> dict[str, Any]:
        """İrsaliye sevkiyat alanlarından fatura kopyası sözlüğü üretir."""
        if irsaliye is None:
            return {}
        veri: dict[str, Any] = {
            "irsaliye_id": getattr(irsaliye, "id", None),
            "irsaliye_no": getattr(irsaliye, "irsaliye_no", None) or None,
            "irsaliye_tarihi": getattr(irsaliye, "irsaliye_tarihi", None),
        }
        for alan in SatisFaturasiService._SEVKIYAT_ALANLAR:
            if alan in ("irsaliye_id", "irsaliye_no", "irsaliye_tarihi"):
                continue
            veri[alan] = getattr(irsaliye, alan, None)
        return veri

    @staticmethod
    def sevkiyat_blok_ekle(mevcut: list[dict] | None, yeni: dict) -> list[dict]:
        """Aynı irsaliye_id varsa günceller; yoksa ekler. Önceki blokları silmez."""
        liste = [dict(x) for x in (mevcut or [])]
        if not yeni:
            return liste
        kaynak_id = yeni.get("irsaliye_id")
        if kaynak_id is not None:
            for i, eski in enumerate(liste):
                if eski.get("irsaliye_id") == kaynak_id:
                    guncel = dict(eski)
                    guncel.update(yeni)
                    liste[i] = guncel
                    return liste
        liste.append(dict(yeni))
        return liste

    @staticmethod
    def _sevkiyat_satir_dict(kayit: SatisFaturaSevkiyati) -> dict[str, Any]:
        return {
            "id": kayit.id,
            "sira": kayit.sira,
            **{alan: getattr(kayit, alan, None) for alan in SatisFaturasiService._SEVKIYAT_ALANLAR},
        }

    @staticmethod
    def sevkiyat_listele(fatura_id: int) -> list[dict[str, Any]]:
        SatisFaturasiService.sevkiyat_schema_hazirla()
        with get_session() as session:
            kayitlar = session.scalars(
                select(SatisFaturaSevkiyati)
                .where(SatisFaturaSevkiyati.fatura_id == int(fatura_id))
                .order_by(SatisFaturaSevkiyati.sira, SatisFaturaSevkiyati.id)
            ).all()
            return [SatisFaturasiService._sevkiyat_satir_dict(k) for k in kayitlar]

    @staticmethod
    def sevkiyat_kaydet(fatura_id: int, bloklar: list[dict] | None) -> list[dict[str, Any]]:
        """Faturanın sevkiyat kopyalarını tamamen yeniler (taslak iptalinde çağrılmaz)."""
        SatisFaturasiService.sevkiyat_schema_hazirla()
        fid = int(fatura_id)
        with get_session() as session:
            fatura = session.get(SatisFaturasi, fid)
            if fatura is None:
                raise ValueError("Fatura bulunamadı.")
            session.execute(delete(SatisFaturaSevkiyati).where(SatisFaturaSevkiyati.fatura_id == fid))
            sonuc: list[dict[str, Any]] = []
            for sira, blok in enumerate(bloklar or []):
                kayit = SatisFaturaSevkiyati(fatura_id=fid, sira=sira)
                for alan in SatisFaturasiService._SEVKIYAT_ALANLAR:
                    deger = blok.get(alan)
                    if alan in ("irsaliye_id",) and deger not in (None, ""):
                        deger = int(deger)
                    elif alan in ("irsaliye_tarihi", "planlanan_teslim", "fiili_sevk_tarihi"):
                        if isinstance(deger, str) and deger.strip():
                            for bicim in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
                                try:
                                    deger = datetime.strptime(deger.strip(), bicim).date()
                                    break
                                except ValueError:
                                    continue
                            else:
                                deger = None
                        elif deger == "":
                            deger = None
                    elif isinstance(deger, str):
                        deger = deger.strip() or None
                    setattr(kayit, alan, deger)
                session.add(kayit)
                session.flush()
                sonuc.append(SatisFaturasiService._sevkiyat_satir_dict(kayit))
            return sonuc
