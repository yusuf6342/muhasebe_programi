"""Kredi taksit masraf planı, ödeme düzeltmesi ve bağlı gider izi.

Gelecek gider yalnız plandır. Gerçekleşen gider, mevcut kredi ödeme servisinde
ödeme kaydı sırasında oluşur. Bu servis planı günceller; banka çıkışı üretmez.
Ödenmiş gider düzeltmesi aynı ödeme, banka hareketi ve gider fişini birlikte
günceller. Anapara payı bu yoldan değişmez.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from sqlalchemy import inspect, select, text

from database.banka_kredi_service import (
    ALAN_ETIKET,
    BILESEN_ALANLARI,
    GIDER_ALANLARI,
    GIDER_TURU_ESLEME,
    KURUS,
    SIFIR,
    BankaKrediService,
)
from database.database import get_session
from database.models.finans import (
    BankaKrediMasrafDuzeltme,
    BankaKrediOdeme,
    BankaKredisi,
    BankaKrediTaksit,
    BankaKrediTaksitMasrafSatir,
    FinansHareketi,
    FinansHesabi,
    GiderFisi,
)
from database.session_manager import oturum

DURUM_TAHMINI = "TAHMINI"
DURUM_BEKLIYOR = "TUTAR_BEKLENIYOR"
DURUM_KESIN = "KESIN"
TEYIT_BEKLIYOR = "TUTAR_BEKLENIYOR"

TUR_ALAN = {
    "FAIZ": "faiz",
    "BSMV": "bsmv",
    "KKDF": "kkdf",
    "KOMISYON": "komisyon",
    "SIGORTA": "sigorta",
    "DOSYA": "dosya_masrafi",
    "DIGER": "diger_masraflar",
    "GECIKME": "gecikme_faizi",
    "BIRLESIK": "diger_masraflar",
}
ALAN_TUR = {alan: tur for tur, alan in TUR_ALAN.items() if tur != "BIRLESIK"}
GECERLI_TURLER = frozenset(TUR_ALAN)
GECERLI_DURUM = frozenset({DURUM_TAHMINI, DURUM_BEKLIYOR, DURUM_KESIN})
BIRLESIK_ETIKET = "Birleşik gider — alt dağılım kayıtlı değil"
DUZELTME_TURLERI = frozenset({"INDIRIM", "IADE", "DUZELTME"})


def _d(val, alan="Tutar", min=None) -> Decimal:
    return BankaKrediService._d(val, alan, min)


def _kullanici() -> str:
    return (oturum.kullanici_adi or oturum.ad_soyad or "sistem")[:80]


class KrediTaksitMasrafService:
    @staticmethod
    def schema_hazirla(hedef_engine=None) -> None:
        from database.database import engine

        eng = hedef_engine or engine
        if eng is None:
            return
        import database.models.finans  # noqa: F401

        BankaKrediTaksitMasrafSatir.__table__.create(eng, checkfirst=True)
        BankaKrediMasrafDuzeltme.__table__.create(eng, checkfirst=True)
        insp = inspect(eng)
        eklenecek = {
            "banka_kredi_taksitleri": {
                "kayit_surum": "INTEGER DEFAULT 1",
                "masraf_teyit": "VARCHAR(24)",
            },
            "banka_kredi_odemeleri": {"kayit_surum": "INTEGER DEFAULT 1"},
            "banka_kredi_taksit_masraf_satirlari": {"tahakkuk_fis_id": "INTEGER"},
        }
        for tablo, kolonlar in eklenecek.items():
            if not insp.has_table(tablo):
                continue
            mevcut = {c["name"] for c in insp.get_columns(tablo)}
            eksik = {a: t for a, t in kolonlar.items() if a not in mevcut}
            if not eksik:
                continue
            with eng.begin() as bag:
                for alan, tip in eksik.items():
                    bag.execute(text(f'ALTER TABLE "{tablo}" ADD COLUMN "{alan}" {tip}'))

    @staticmethod
    def ozet(taksit_id: int) -> dict:
        """Salt okunur masraf özeti. Kayıt oluşturmaz."""
        with get_session() as session:
            taksit, kredi = KrediTaksitMasrafService._taksit_kredi(session, taksit_id)
            satirlar = KrediTaksitMasrafService._satirlar_oku(session, taksit, kredi, kaydetme=False)
            return KrediTaksitMasrafService._ozet_sozluk(session, taksit, kredi, satirlar)

    @staticmethod
    def plan_kaydet(
        taksit_id: int,
        satirlar: list[dict],
        *,
        beklenen_surum=None,
        gerekce: str | None = None,
    ) -> dict:
        """Yalnız seçili taksidin masraf planını günceller. Mali kayıt üretmez."""
        BankaKrediService._izin("banka_kredi_duzenleme", "finans_duzenleme", "banka_kredi_odeme")
        from database.kredi_erisim_service import baglam_firmasi_kontrol, kayit_dogrula, kilitle

        baglam_firmasi_kontrol()
        KrediTaksitMasrafService.schema_hazirla()
        with get_session() as session:
            kilitle(session, BankaKrediTaksit, taksit_id)
            taksit, kredi = KrediTaksitMasrafService._taksit_kredi(session, taksit_id)
            kayit_dogrula(session, taksit=taksit, kredi=kredi)
            KrediTaksitMasrafService._surum_kontrol(taksit, beklenen_surum)
            if (kredi.durum or "") != "KULLANDIRILDI":
                raise ValueError("Kredi aktif değil; masraf planı değiştirilemez.")
            onceki = KrediTaksitMasrafService._ozet_sozluk(
                session,
                taksit,
                kredi,
                KrediTaksitMasrafService._satirlar_oku(session, taksit, kredi, kaydetme=False),
            )
            KrediTaksitMasrafService.plan_uygula_oturum(
                session, taksit, satirlar, kaynak="PLAN", gerekce=gerekce
            )
            session.flush()
            yeni_satir = KrediTaksitMasrafService._satirlar_oku(
                session, taksit, kredi, kaydetme=False
            )
            sonuc = KrediTaksitMasrafService._ozet_sozluk(session, taksit, kredi, yeni_satir)
            sonuc["onceki_planlanan_gider"] = onceki["planlanan_gider"]
            sonuc["onceki_planlanan_toplam"] = onceki["planlanan_toplam"]
            sonuc["fark"] = (sonuc["planlanan_gider"] or SIFIR) - (
                onceki["planlanan_gider"] or SIFIR
            )
            return sonuc

    @staticmethod
    def plan_uygula_oturum(session, taksit, satirlar, *, kaynak="PLAN", gerekce=None) -> None:
        """Açık oturumda plan yazar. Çağıran transaction'ı yönetir."""
        if not isinstance(satirlar, list):
            raise ValueError("Masraf satırları liste olmalıdır.")
        kredi = session.get(BankaKredisi, taksit.kredi_id)
        if kredi is None:
            raise ValueError("Kredi bulunamadı.")
        if (taksit.durum or "").upper() in ("IPTAL", "YAPILANDIRILDI", "ERKEN_KAPATILDI"):
            raise ValueError("Kapalı taksidin masraf planı değiştirilemez.")
        mevcut = {
            s.id: s
            for s in session.scalars(
                select(BankaKrediTaksitMasrafSatir).where(
                    BankaKrediTaksitMasrafSatir.taksit_id == taksit.id
                )
            ).all()
        }
        kullanilan = set()
        bilinen = {alan: SIFIR for alan in GIDER_ALANLARI}
        bekleyen = False
        birlesik_aktif = False
        alt_dagilim = SIFIR
        pb = (kredi.para_birimi or "TRY").strip().upper()
        for ham in satirlar:
            if not isinstance(ham, dict):
                raise ValueError("Masraf satırı geçersiz.")
            if ham.get("sil") or ham.get("aktif") is False:
                sid = ham.get("id")
                if sid and int(sid) in mevcut:
                    eski = mevcut[int(sid)]
                    if eski.odeme_id:
                        raise ValueError("Gerçekleşmiş masraf satırı plandan kaldırılamaz.")
                    eski.aktif = False
                    eski.updated_at = datetime.now()
                continue
            tur = str(ham.get("tur") or "").strip().upper()
            if tur not in GECERLI_TURLER:
                raise ValueError("Masraf türü geçersiz.")
            durum = str(ham.get("durum") or DURUM_TAHMINI).strip().upper()
            if durum not in GECERLI_DURUM:
                raise ValueError("Masraf durumu geçersiz.")
            satir_pb = str(ham.get("para_birimi") or pb).strip().upper()
            if satir_pb != pb:
                raise ValueError("Masraf para birimi kredi para biriminden farklı olamaz.")
            aciklama = (ham.get("aciklama") or "").strip()[:300] or None
            hesap = (ham.get("muhasebe_hesap_kodu") or "").strip()[:40] or None
            tutar = None
            if durum == DURUM_BEKLIYOR and (
                ham.get("tutar") is None or str(ham.get("tutar")).strip() == ""
            ):
                bekleyen = True
            else:
                if ham.get("tutar") is None or str(ham.get("tutar")).strip() == "":
                    raise ValueError("Masraf tutarı boş bırakılamaz; bilinmiyorsa durum Tutar bekleniyor olmalıdır.")
                tutar = _d(ham.get("tutar"), "Masraf tutarı")
                duzeltme = str(ham.get("duzeltme_turu") or "").strip().upper()
                if tutar < 0 and duzeltme not in DUZELTME_TURLERI:
                    raise ValueError("Yeni normal masraf negatif olamaz.")
                if tutar < 0:
                    raise ValueError("Negatif masraf bu plan kaydında işlenmez; düzeltme türü ayrı kullanılır.")
            sid = ham.get("id")
            if sid and int(sid) in mevcut:
                satir = mevcut[int(sid)]
                if satir.taksit_id != taksit.id or satir.kredi_id != kredi.id:
                    raise ValueError("Masraf satırı bu takside ait değil.")
                kullanilan.add(satir.id)
            else:
                satir = BankaKrediTaksitMasrafSatir(
                    kredi_id=kredi.id,
                    taksit_id=taksit.id,
                    created_at=datetime.now(),
                )
                session.add(satir)
            satir.tur = tur
            satir.aciklama = aciklama or (BIRLESIK_ETIKET if tur == "BIRLESIK" else ALAN_ETIKET[TUR_ALAN[tur]])
            satir.tutar = tutar
            satir.para_birimi = satir_pb
            satir.durum = durum
            satir.muhasebe_hesap_kodu = hesap
            satir.aktif = True
            satir.updated_at = datetime.now()
            if ham.get("tahakkuk_fis_id"):
                satir.tahakkuk_fis_id = int(ham["tahakkuk_fis_id"])
            if durum == DURUM_BEKLIYOR:
                bekleyen = True
                continue
            alan = TUR_ALAN[tur]
            bilinen[alan] += tutar or SIFIR
            if tur == "BIRLESIK":
                birlesik_aktif = True
            elif tur != "FAIZ":
                alt_dagilim += tutar or SIFIR

        for sid, eski in mevcut.items():
            if sid in kullanilan or not eski.aktif:
                continue
            # Formda görünmeyen gerçekleşmiş satır korunur; ödenmemiş eski satır kapanır.
            if eski.odeme_id:
                alan = TUR_ALAN.get(eski.tur, "diger_masraflar")
                if eski.durum != DURUM_BEKLIYOR and eski.tutar is not None:
                    bilinen[alan] += _d(eski.tutar, "Masraf")
                continue
            eski.aktif = False
            eski.updated_at = datetime.now()

        if birlesik_aktif and alt_dagilim > 0:
            # Birleşik tutar alt satırlarla birlikte toplanmaz; ayrıştırılmamış kalan izlenir.
            birlesik = bilinen["diger_masraflar"]
            if alt_dagilim > birlesik:
                raise ValueError(
                    "Alt dağılım birleşik gideri aşıyor. Toplam, birleşik tutar ile alt satırların toplamı değildir."
                )
            bilinen["diger_masraflar"] = birlesik - alt_dagilim

        onceki_plan = BankaKrediService.taksit_bilesenleri(taksit)
        odenmis = BankaKrediService._odenen_bilesenler(session, taksit.id)
        for alan in GIDER_ALANLARI:
            if odenmis[alan] > bilinen[alan] and bilinen[alan] < onceki_plan[alan]:
                raise ValueError(
                    f"{ALAN_ETIKET[alan]} planı gerçekleşen {odenmis[alan]:.2f} tutarının altına indirilemez. "
                    "Gerçekleşen gider için bağlı ödeme düzeltmesini kullanın."
                )
        taksit.faiz = bilinen["faiz"]
        taksit.bsmv = bilinen["bsmv"]
        taksit.kkdf = bilinen["kkdf"]
        taksit.komisyon = bilinen["komisyon"]
        taksit.sigorta = bilinen["sigorta"]
        taksit.dosya_masrafi = bilinen["dosya_masrafi"]
        taksit.diger_masraflar = bilinen["diger_masraflar"]
        taksit.gecikme_faizi = bilinen["gecikme_faizi"]
        taksit.masraf = sum((bilinen[a] for a in GIDER_ALANLARI if a != "faiz"), SIFIR)
        taksit.masraf_teyit = TEYIT_BEKLIYOR if bekleyen else None
        taksit.kayit_surum = int(getattr(taksit, "kayit_surum", None) or 1) + 1
        yeni_plan = BankaKrediService.taksit_bilesenleri(taksit)
        if yeni_plan["anapara"] != onceki_plan["anapara"]:
            raise ValueError("Masraf düzenlemesi anaparayı değiştiremez.")
        BankaKrediService._gunluk(
            session,
            "MASRAF_PLAN",
            kredi_id=kredi.id,
            taksit_id=taksit.id,
            detay=json.dumps(
                {
                    "kaynak": kaynak,
                    "gerekce": (gerekce or "")[:300],
                    "onceki_gider": str(onceki_plan["toplam"] - onceki_plan["anapara"]),
                    "yeni_gider": str(yeni_plan["toplam"] - yeni_plan["anapara"]),
                    "kullanici": _kullanici(),
                },
                ensure_ascii=False,
            ),
        )
        KrediTaksitMasrafService._taksit_durum_yenile(session, taksit)

    @staticmethod
    def odeme_duzelt(
        odeme_id: int,
        satirlar: list[dict],
        *,
        gerekce: str,
        beklenen_surum=None,
        gercek_cikan=None,
        yalniz_aciklama: bool = False,
        yeni_aciklama: str | None = None,
    ) -> dict:
        """Aynı ödemenin gider dağılımı veya tutarını bağlı fişle birlikte düzeltir."""
        BankaKrediService._izin("banka_kredi_odeme", "finans_duzenleme")
        from database.kredi_erisim_service import (
            baglam_firmasi_kontrol, duzeltme_engeli, kayit_dogrula, kilitle,
            odeme_bacaklari, paylasilan_odemeler,
        )

        baglam_firmasi_kontrol()
        KrediTaksitMasrafService.schema_hazirla()
        neden = (gerekce or "").strip()
        if not neden and not yalniz_aciklama:
            raise ValueError("Düzeltme gerekçesi zorunludur.")
        with get_session() as session:
            odeme = kilitle(session, BankaKrediOdeme, odeme_id)
            if odeme is None or (odeme.durum or "") != "AKTIF":
                raise ValueError("Aktif kredi ödemesi bulunamadı.")
            if not odeme.taksit_id:
                raise ValueError("Bu ödeme belirli bir takside bağlı değil.")
            kilitle(session, BankaKrediTaksit, odeme.taksit_id)
            taksit, kredi = KrediTaksitMasrafService._taksit_kredi(session, odeme.taksit_id)
            if int(odeme.kredi_id) != int(kredi.id):
                raise ValueError("Ödeme bu krediye ait değil.")
            kayit_dogrula(session, taksit=taksit, odeme=odeme, kredi=kredi)
            if beklenen_surum is not None and int(beklenen_surum) != int(
                getattr(odeme, "kayit_surum", None) or 1
            ):
                raise ValueError("Ödeme başka bir işlemle değişti. Güncel tutarları yenileyin.")
            KrediTaksitMasrafService._kapali_donem(session, odeme.odeme_tarihi)
            fisler = KrediTaksitMasrafService._bagli_fisler(session, odeme)
            onceki = KrediTaksitMasrafService._odeme_dagilim(odeme)

            if yalniz_aciklama:
                eski_aciklama = odeme.aciklama or ""
                if yeni_aciklama is not None:
                    odeme.aciklama = (yeni_aciklama or "")[:500]
                odeme.kayit_surum = int(getattr(odeme, "kayit_surum", None) or 1) + 1
                BankaKrediService._gunluk(
                    session, "ODEME_ACIKLAMA", kredi_id=kredi.id, taksit_id=taksit.id, odeme_id=odeme.id,
                    detay=json.dumps({"onceki": eski_aciklama, "yeni": odeme.aciklama or ""}, ensure_ascii=False),
                )
                return {
                    "odeme_id": odeme.id,
                    "yalniz_aciklama": True,
                    "toplam": odeme.toplam,
                    "anapara": odeme.anapara,
                    "banka_hareket_id": odeme.banka_hareket_id,
                }

            if not fisler and _d(odeme.toplam - odeme.anapara, "Gider") > 0:
                raise ValueError("Bağlantı doğrulanamadı — kontrol gerekli")
            engel = duzeltme_engeli(session, odeme)
            if engel:
                raise ValueError(f"Bağlantı doğrulanamadı — kontrol gerekli. {engel}")
            tahakkuk_ids = {
                int(i) for i in session.scalars(
                    select(BankaKrediTaksitMasrafSatir.tahakkuk_fis_id).where(
                        BankaKrediTaksitMasrafSatir.taksit_id == taksit.id,
                        BankaKrediTaksitMasrafSatir.tahakkuk_fis_id.is_not(None),
                    )
                ).all()
            }
            if any(int(f.id) in tahakkuk_ids for f in fisler):
                raise ValueError("Bu ödeme önceden oluşmuş tahakkuk fişine bağlı; gider tutarı buradan değiştirilemez.")

            yeni = {alan: _d((satirlar_alan(satirlar).get(alan) or 0), ALAN_ETIKET[alan], SIFIR) for alan in GIDER_ALANLARI}
            # anapara değişmez
            yeni_anapara = _d(odeme.anapara, "Anapara")
            yeni_gider = sum((yeni[a] for a in GIDER_ALANLARI), SIFIR)
            yeni_toplam = yeni_anapara + yeni_gider
            eski_toplam = _d(odeme.toplam, "Toplam")
            if gercek_cikan is not None:
                cikan = _d(gercek_cikan, "Gerçek çıkan tutar", SIFIR)
                if cikan != yeni_toplam:
                    raise ValueError(
                        "Dağılım çelişkisi: gerçek banka çıkışı sabitken gider toplamı anaparayı sessizce değiştiremez."
                    )
                if cikan == eski_toplam and yeni_toplam != eski_toplam:
                    raise ValueError(
                        "Dağılım çelişkisi: kayıtlı gerçek çıkış bu düzeltmeyle kendiliğinden değişmez."
                    )

            # Plan yükümlülüğü: bu ödemenin yeni gideri, diğer geçerli paylarla birlikte
            diger = BankaKrediService._odenen_bilesenler(session, taksit.id)
            for alan in GIDER_ALANLARI:
                diger[alan] -= _d(getattr(odeme, alan, 0) or 0, ALAN_ETIKET[alan])
            ortak = len(paylasilan_odemeler(session, odeme)) > 1 or len(odeme_bacaklari(session, odeme)) > 1
            if ortak and yeni_toplam != eski_toplam:
                raise ValueError(
                    "Bu ödeme paylaşımlı veya birden fazla hesap bacaklı. Yalnız aynı toplam içinde "
                    "gider dağılımı değiştirilebilir; diğer paylar ve çıkış korunur."
                )
            plan = BankaKrediService.taksit_bilesenleri(taksit)
            yeni_plan = {}
            for alan in GIDER_ALANLARI:
                # Düzeltme farkı kadar yükümlülük güncellenir; kalan pay ve anapara korunur.
                eski_alan = _d(getattr(odeme, alan, 0) or 0, ALAN_ETIKET[alan])
                yeni_plan[alan] = max(diger[alan] + yeni[alan], plan[alan] + yeni[alan] - eski_alan, SIFIR)
                setattr(taksit, alan, yeni_plan[alan])
            taksit.masraf = sum((yeni_plan[a] for a in GIDER_ALANLARI if a != "faiz"), SIFIR)
            taksit.kayit_surum = int(getattr(taksit, "kayit_surum", None) or 1) + 1
            KrediTaksitMasrafService._plan_satirlarini_esitle(session, taksit, kredi, yeni_plan)

            for alan in GIDER_ALANLARI:
                setattr(odeme, alan, yeni[alan])
            odeme.toplam = yeni_toplam
            odeme.kayit_surum = int(getattr(odeme, "kayit_surum", None) or 1) + 1
            if yeni_aciklama is not None:
                odeme.aciklama = (yeni_aciklama or "")[:500]

            if yeni_toplam != eski_toplam:
                har = session.get(FinansHareketi, int(odeme.banka_hareket_id))
                if har is None or har.belge_no != odeme.odeme_belge_no or _d(har.tutar) != eski_toplam:
                    raise ValueError("Bağlantı doğrulanamadı — kontrol gerekli")
                har.tutar = yeni_toplam
            if odeme.tl_karsiligi is not None and odeme.kur:
                odeme.tl_karsiligi = (yeni_toplam * Decimal(str(odeme.kur))).quantize(KURUS, rounding=ROUND_HALF_UP)
            # Anapara hareketi aynı kalır.

            KrediTaksitMasrafService._fisleri_guncelle(session, odeme, kredi, yeni, fisler)
            KrediTaksitMasrafService._odenen_taksite_yaz(session, taksit)
            fark = yeni_toplam - eski_toplam
            session.add(
                BankaKrediMasrafDuzeltme(
                    kredi_id=kredi.id,
                    taksit_id=taksit.id,
                    odeme_id=odeme.id,
                    onceki_json=json.dumps(onceki, ensure_ascii=False, default=str),
                    yeni_json=json.dumps(
                        KrediTaksitMasrafService._odeme_dagilim(odeme),
                        ensure_ascii=False,
                        default=str,
                    ),
                    fark=fark,
                    gerekce=neden[:500],
                    kullanici=_kullanici(),
                    created_at=datetime.now(),
                )
            )
            session.flush()
            from database.muhasebe_entegrasyon import muhasebe_hook

            muhasebe_hook(
                "banka_kredi_odeme_fisi", int(odeme.id), yeniden=True, session=session
            )
            return {
                "odeme_id": odeme.id,
                "odeme_belge_no": odeme.odeme_belge_no,
                "onceki_toplam": eski_toplam,
                "yeni_toplam": yeni_toplam,
                "anapara": yeni_anapara,
                "onceki_gider": eski_toplam - yeni_anapara,
                "yeni_gider": yeni_gider,
                "fark": fark,
                "gerekce": neden,
                "kullanici": _kullanici(),
                "banka_hareket_id": odeme.banka_hareket_id,
                "ikinci_banka_hareketi": False,
            }

    @staticmethod
    def ek_masraf_tahsil(
        taksit_id: int,
        satirlar: list[dict],
        *,
        odeme_tarihi=None,
        banka_hesap_id=None,
        transaction_id=None,
        gercek_cikan=None,
        beklenen_surum=None,
        aciklama=None,
    ) -> dict:
        """Sonraki gerçek ek kesinti. Önceki doğru ödemeyi değiştirmez."""
        BankaKrediService._izin("banka_kredi_odeme", "finans_duzenleme")
        from database.kredi_erisim_service import baglam_firmasi_kontrol

        baglam_firmasi_kontrol()
        KrediTaksitMasrafService.schema_hazirla()
        tx = (transaction_id or "").strip() or None
        with get_session() as session:
            if tx:
                mevcut = session.scalar(
                    select(BankaKrediOdeme).where(BankaKrediOdeme.transaction_id == tx)
                )
                if mevcut is not None:
                    if int(mevcut.taksit_id or 0) != int(taksit_id):
                        raise ValueError("İşlem kimliği başka bir takside ait.")
                    return BankaKrediService._odeme_sonuc(session, mevcut)
            taksit, kredi = KrediTaksitMasrafService._taksit_kredi(session, taksit_id)
            KrediTaksitMasrafService._surum_kontrol(taksit, beklenen_surum)
            if beklenen_surum is None:
                beklenen_surum = int(getattr(taksit, "kayit_surum", None) or 1)
            mevcut_satir = KrediTaksitMasrafService._satirlar_oku(
                session, taksit, kredi, kaydetme=False
            )
            birlesik = [dict(s) for s in mevcut_satir]
            ek = {alan: SIFIR for alan in BILESEN_ALANLARI}
            for s in satirlar:
                kopya = dict(s)
                kopya.pop("id", None)
                kopya.pop("tahakkuk_fis_id", None)
                tur = str(kopya.get("tur") or "").upper()
                if tur not in TUR_ALAN:
                    raise ValueError("Masraf türü geçersiz.")
                if tur == "BIRLESIK":
                    tur = kopya["tur"] = "DIGER"
                tutar = _d(kopya.get("tutar"), "Ek masraf", KURUS)
                kopya["durum"] = DURUM_KESIN
                kopya["para_birimi"] = kopya.get("para_birimi") or kredi.para_birimi or "TRY"
                ek[TUR_ALAN[tur]] += tutar
                birlesik.append(kopya)
            if not satirlar:
                raise ValueError("Ek masraf girilmelidir.")
            # Mevcut birleşik satır ek masrafı yutmasın: ayrıştırılmamış kalan ayrı tutulur.
            mevcut_k = birlesik[:len(mevcut_satir)]
            birlesikler = [s for s in mevcut_k if str(s.get("tur") or "").upper() == "BIRLESIK"]
            if birlesikler:
                digerler = [s for s in mevcut_k if str(s.get("tur") or "").upper() in ("BIRLESIK", "DIGER")]
                for s in digerler:
                    s["sil"] = True
                birlesik.append({
                    "tur": "DIGER", "aciklama": birlesikler[0].get("aciklama") or BIRLESIK_ETIKET,
                    "tutar": BankaKrediService.taksit_bilesenleri(taksit)["diger_masraflar"],
                    "durum": birlesikler[0].get("durum") or DURUM_TAHMINI,
                    "para_birimi": kredi.para_birimi or "TRY",
                })
        # Plan ve ödeme tek transaction: taksit_ode kendi oturumunda plan_satirlari uygular.
        return BankaKrediService.taksit_ode(
            taksit_id=int(taksit_id),
            odeme_tarihi=odeme_tarihi,
            banka_hesap_id=banka_hesap_id,
            aciklama=aciklama or "Kredi taksit ek masraf tahsilatı",
            odeme_turu="EK_MASRAF",
            transaction_id=tx,
            beklenen_surum=beklenen_surum,
            gercek_cikan=gercek_cikan,
            plan_satirlari=birlesik,
            bilesenler=ek,
        )

    @staticmethod
    def bagli_odeme(fis_id=None, gider_belge_no=None, odeme_belge_no=None) -> dict:
        """Gider fişinin gerçek taksit ödemesini kimlikle bulur. Tutarla eşleştirmez."""
        with get_session() as session:
            fis = None
            if fis_id:
                fis = session.get(GiderFisi, int(fis_id))
            elif gider_belge_no:
                fis = session.scalar(
                    select(GiderFisi).where(GiderFisi.belge_no == str(gider_belge_no).strip())
                )
            odeme = None
            if odeme_belge_no:
                odeme = session.scalar(
                    select(BankaKrediOdeme).where(
                        BankaKrediOdeme.odeme_belge_no == str(odeme_belge_no).strip()
                    )
                )
            elif fis is not None and fis.bagli_belge_no:
                odeme = session.scalar(
                    select(BankaKrediOdeme).where(
                        BankaKrediOdeme.odeme_belge_no == fis.bagli_belge_no
                    )
                )
            if odeme is None or not odeme.taksit_id:
                return {
                    "baglanti": False,
                    "mesaj": "Bağlantı doğrulanamadı — kontrol gerekli",
                }
            if fis is not None:
                if (fis.bagli_belge_no or "") != odeme.odeme_belge_no:
                    return {
                        "baglanti": False,
                        "mesaj": "Bağlantı doğrulanamadı — kontrol gerekli",
                    }
                if fis.kaynak_kredi_id and int(fis.kaynak_kredi_id) != int(odeme.kredi_id):
                    return {
                        "baglanti": False,
                        "mesaj": "Bağlantı doğrulanamadı — kontrol gerekli",
                    }
            return {
                "baglanti": True,
                "odeme_id": odeme.id,
                "odeme_belge_no": odeme.odeme_belge_no,
                "taksit_id": odeme.taksit_id,
                "kredi_id": odeme.kredi_id,
                "kayit_surum": int(getattr(odeme, "kayit_surum", None) or 1),
                "dagilim": KrediTaksitMasrafService._odeme_dagilim(odeme),
            }

    @staticmethod
    def tahakkuk_odeme_payi(session, taksit_id, hedef, odeme_belge) -> dict:
        """Önceden bu takside kimlikle bağlanmış gider için ödeme payı. İkinci fiş yok."""
        sonuc = {alan: SIFIR for alan in GIDER_ALANLARI}
        fis_ids = []
        if not _tablo_var(session):
            return sonuc
        satirlar = session.scalars(
            select(BankaKrediTaksitMasrafSatir).where(
                BankaKrediTaksitMasrafSatir.taksit_id == int(taksit_id),
                BankaKrediTaksitMasrafSatir.aktif.is_(True),
                BankaKrediTaksitMasrafSatir.tahakkuk_fis_id.is_not(None),
            )
        ).all()
        for satir in satirlar:
            fis = session.get(GiderFisi, int(satir.tahakkuk_fis_id))
            if fis is None or (fis.durum or "").upper() == "IPTAL":
                continue
            if fis.kaynak_kredi_id and int(fis.kaynak_kredi_id) != int(satir.kredi_id):
                continue
            if fis.id in fis_ids:
                continue
            if fis.bagli_belge_no and fis.bagli_belge_no != odeme_belge and session.scalar(
                select(BankaKrediOdeme.id).where(
                    BankaKrediOdeme.odeme_belge_no == fis.bagli_belge_no, BankaKrediOdeme.durum == "AKTIF",
                )
            ):
                continue
            alan = TUR_ALAN.get(satir.tur, "diger_masraflar")
            tutar = _d(fis.tutar or 0, "Tahakkuk")
            odenecek = hedef.get(alan, SIFIR)
            pay = min(tutar, odenecek - sonuc[alan]) if odenecek > sonuc[alan] else SIFIR
            if pay <= 0:
                continue
            sonuc[alan] += pay
            fis.bagli_belge_no = odeme_belge
            satir.odeme_id = satir.odeme_id
            fis_ids.append(fis.id)
        if fis_ids:
            sonuc["_fis_ids"] = fis_ids
        return sonuc

    # --- iç ---

    @staticmethod
    def _plan_satirlarini_esitle(session, taksit, kredi, yeni_plan) -> None:
        """Kayıtlı plan satırlarını düzeltilmiş yükümlülükle aynı tutar."""
        kayitlar = list(session.scalars(
            select(BankaKrediTaksitMasrafSatir).where(
                BankaKrediTaksitMasrafSatir.taksit_id == taksit.id,
                BankaKrediTaksitMasrafSatir.aktif.is_(True),
            ).order_by(BankaKrediTaksitMasrafSatir.id)
        ).all())
        if not kayitlar:
            return
        bilinen = [s for s in kayitlar if s.durum != DURUM_BEKLIYOR]
        mevcut = satirlar_alan([KrediTaksitMasrafService._satir_sozluk(s) for s in bilinen])
        if all(_d(mevcut[a]) == yeni_plan[a] for a in GIDER_ALANLARI):
            return
        if any(s.tur == "BIRLESIK" for s in bilinen):
            for s in bilinen:
                if s.tur == "BIRLESIK":
                    s.tur = "DIGER"
                    s.tutar = _d(mevcut["diger_masraflar"])
                    for x in bilinen:
                        if x is not s and TUR_ALAN.get(x.tur) == "diger_masraflar":
                            x.aktif = False
                    bilinen = [x for x in bilinen if x.aktif]
                    break
        for alan in GIDER_ALANLARI:
            grup = [s for s in bilinen if TUR_ALAN.get(s.tur) == alan]
            toplam = sum((_d(s.tutar or 0) for s in grup), SIFIR)
            fark = yeni_plan[alan] - toplam
            if fark == 0:
                continue
            if not grup:
                session.add(BankaKrediTaksitMasrafSatir(
                    kredi_id=kredi.id, taksit_id=taksit.id, tur=ALAN_TUR[alan],
                    aciklama=ALAN_ETIKET[alan], tutar=fark, para_birimi=kredi.para_birimi or "TRY",
                    durum=DURUM_KESIN, aktif=True, created_at=datetime.now(), updated_at=datetime.now(),
                ))
                continue
            if fark > 0:
                grup[-1].tutar = _d(grup[-1].tutar or 0) + fark
                grup[-1].updated_at = datetime.now()
                continue
            kalan = -fark
            for s in reversed(grup):
                dus = min(kalan, _d(s.tutar or 0))
                s.tutar = _d(s.tutar or 0) - dus
                s.updated_at = datetime.now()
                kalan -= dus
                if kalan <= 0:
                    break

    @staticmethod
    def _taksit_kredi(session, taksit_id):
        taksit = session.get(BankaKrediTaksit, int(taksit_id))
        if taksit is None:
            raise ValueError("Taksit bulunamadı.")
        kredi = session.get(BankaKredisi, taksit.kredi_id)
        if kredi is None:
            raise ValueError("Kredi bulunamadı.")
        return taksit, kredi

    @staticmethod
    def _surum_kontrol(taksit, beklenen_surum) -> None:
        if beklenen_surum is None:
            return
        mevcut = int(getattr(taksit, "kayit_surum", None) or 1)
        if int(beklenen_surum) != mevcut:
            raise ValueError(
                "Taksit başka bir işlemle değişti. Güncel masraf ve kalan tutarı yenileyin."
            )

    @staticmethod
    def _kapali_donem(session, tarih) -> None:
        from database.muhasebe_service import kapali_donem_mi

        if tarih and kapali_donem_mi(session, tarih):
            raise ValueError(
                "Ödeme tarihi kapalı dönemdedir. Doğrudan düzenleme yapılmaz; izli düzeltme gerekir."
            )

    @staticmethod
    def _bagli_fisler(session, odeme) -> list:
        if not odeme.odeme_belge_no:
            return []
        return [
            f
            for f in session.scalars(
                select(GiderFisi).where(GiderFisi.bagli_belge_no == odeme.odeme_belge_no)
            ).all()
            if (f.durum or "").upper() != "IPTAL"
        ]

    @staticmethod
    def _odeme_dagilim(odeme) -> dict:
        veri = {alan: str(_d(getattr(odeme, alan, 0) or 0, alan)) for alan in BILESEN_ALANLARI}
        veri["toplam"] = str(_d(odeme.toplam or 0, "Toplam"))
        veri["odeme_belge_no"] = odeme.odeme_belge_no
        return veri

    @staticmethod
    def _fisleri_guncelle(session, odeme, kredi, yeni, fisler) -> None:
        from database.kredi_gider_fisi_service import KrediGiderFisiService

        by_tur = {}
        for fis in fisler:
            by_tur.setdefault((fis.gider_turu or "").upper(), []).append(fis)
        kullanilan = set()
        govde = odeme.gider_belge_no or BankaKrediService._gider_belge_no(session)
        for alan in GIDER_ALANLARI:
            gider_turu, gider_acik, ek = GIDER_TURU_ESLEME[alan]
            tutar = yeni[alan]
            adaylar = by_tur.get(gider_turu, [])
            if tutar <= 0:
                for fis in adaylar:
                    fis.durum = "IPTAL"
                    kullanilan.add(fis.id)
                continue
            if adaylar:
                fis = adaylar[0]
                fis.tutar = tutar
                fis.durum = "AÇIK"
                kullanilan.add(fis.id)
                for fazla in adaylar[1:]:
                    fazla.durum = "IPTAL"
                    kullanilan.add(fazla.id)
            else:
                no = f"{govde}-{ek}"
                sira = 2
                while session.scalar(select(GiderFisi.id).where(GiderFisi.belge_no == no)):
                    no = f"{govde}-{ek}{sira}"
                    sira += 1
                fis = GiderFisi(
                    belge_no=no,
                    tarih=odeme.odeme_tarihi,
                    gider_turu=gider_turu,
                    tutar=tutar,
                    finans_hesap_id=odeme.banka_hesap_id,
                    bagli_belge_no=odeme.odeme_belge_no,
                    aciklama=f"{gider_acik} | {odeme.aciklama or ''}"[:500],
                    durum="AÇIK",
                    kaynak_kredi_id=kredi.id,
                )
                session.add(fis)
                session.flush()
                KrediGiderFisiService.damgala(session, fis, kredi=kredi)
                kullanilan.add(fis.id)
        for fis in fisler:
            if fis.id not in kullanilan and (fis.gider_turu or "").upper().startswith("KREDI_"):
                fis.durum = "IPTAL"
        odeme.gider_belge_no = govde if any(yeni[a] > 0 for a in GIDER_ALANLARI) else odeme.gider_belge_no

    @staticmethod
    def _odenen_taksite_yaz(session, taksit) -> None:
        odenmis = BankaKrediService._odenen_bilesenler(session, taksit.id)
        taksit.odenen_anapara = odenmis["anapara"]
        taksit.odenen_faiz = odenmis["faiz"]
        taksit.odenen_masraf = sum((odenmis[a] for a in GIDER_ALANLARI if a != "faiz"), SIFIR)
        taksit.odenen_tutar = BankaKrediService.taksit_toplam(odenmis)
        KrediTaksitMasrafService._taksit_durum_yenile(session, taksit)

    @staticmethod
    def _taksit_durum_yenile(session, taksit) -> None:
        plan = BankaKrediService.taksit_bilesenleri(taksit)
        odenen = _d(taksit.odenen_tutar or 0, "Ödenen")
        taksit.durum = BankaKrediService.taksit_durum_hesapla(
            taksit.vade_tarihi, odenen, plan["toplam"], None
        )
        if (getattr(taksit, "masraf_teyit", None) or "") == TEYIT_BEKLIYOR and taksit.durum == "ODENDI":
            taksit.durum = "KISMEN_ODENDI"
        kalan_anapara = plan["anapara"] - _d(taksit.odenen_anapara or 0, "Anapara")
        gider_plan = plan["toplam"] - plan["anapara"]
        gider_odenen = odenen - _d(taksit.odenen_anapara or 0, "Anapara")
        if kalan_anapara <= 0 and gider_plan - gider_odenen > 0 and taksit.durum == "ODENDI":
            taksit.durum = "KISMEN_ODENDI"

    @staticmethod
    def _satirlar_oku(session, taksit, kredi, *, kaydetme: bool) -> list[dict]:
        kayitlar = []
        if kaydetme or _tablo_var(session):
            kayitlar = list(
                session.scalars(
                    select(BankaKrediTaksitMasrafSatir).where(
                        BankaKrediTaksitMasrafSatir.taksit_id == taksit.id,
                        BankaKrediTaksitMasrafSatir.aktif.is_(True),
                    ).order_by(BankaKrediTaksitMasrafSatir.id)
                ).all()
            )
        if kayitlar:
            return [KrediTaksitMasrafService._satir_sozluk(s) for s in kayitlar]
        return KrediTaksitMasrafService._eski_plandan_satir(taksit, kredi)

    @staticmethod
    def _eski_plandan_satir(taksit, kredi) -> list[dict]:
        """Kayıt yazmadan mevcut alanlardan görünüm üretir. Birleşik tutarı bölmez."""
        pb = (kredi.para_birimi or "TRY")
        plan = BankaKrediService.taksit_bilesenleri(taksit)
        satirlar = []
        ham_bilesen = {
            alan: _d(getattr(taksit, alan, 0) or 0, ALAN_ETIKET[alan])
            for alan in GIDER_ALANLARI
            if alan != "faiz"
        }
        bilesen_masraf = sum(ham_bilesen.values(), SIFIR)
        legacy = _d(getattr(taksit, "masraf", 0) or 0, "Masraf")
        if plan["faiz"] > 0:
            satirlar.append(_gorunum_satir("FAIZ", plan["faiz"], pb, DURUM_TAHMINI, "Faiz"))
        if bilesen_masraf > 0:
            for alan, tutar in ham_bilesen.items():
                if tutar > 0:
                    satirlar.append(
                        _gorunum_satir(ALAN_TUR[alan], tutar, pb, DURUM_TAHMINI, ALAN_ETIKET[alan])
                    )
            if legacy > bilesen_masraf:
                satirlar.append(
                    _gorunum_satir(
                        "BIRLESIK",
                        legacy - bilesen_masraf,
                        pb,
                        DURUM_TAHMINI,
                        BIRLESIK_ETIKET,
                    )
                )
        elif legacy > 0:
            satirlar.append(
                _gorunum_satir("BIRLESIK", legacy, pb, DURUM_TAHMINI, BIRLESIK_ETIKET)
            )
        return satirlar

    @staticmethod
    def _satir_sozluk(s) -> dict:
        return {
            "id": s.id,
            "tur": s.tur,
            "aciklama": s.aciklama,
            "tutar": s.tutar,
            "para_birimi": s.para_birimi,
            "durum": s.durum,
            "muhasebe_hesap_kodu": s.muhasebe_hesap_kodu,
            "odeme_id": s.odeme_id,
            "tahakkuk_fis_id": getattr(s, "tahakkuk_fis_id", None),
            "aktif": bool(s.aktif),
        }

    @staticmethod
    def _ozet_sozluk(session, taksit, kredi, satirlar) -> dict:
        plan = BankaKrediService.taksit_bilesenleri(taksit)
        odenmis = BankaKrediService._odenen_bilesenler(session, taksit.id)
        bekleyen = any((s.get("durum") == DURUM_BEKLIYOR) for s in satirlar) or (
            (getattr(taksit, "masraf_teyit", None) or "") == TEYIT_BEKLIYOR
        )
        plan_gider = plan["toplam"] - plan["anapara"]
        odenen_gider = BankaKrediService.taksit_toplam(odenmis) - odenmis["anapara"]
        anapara_kalan = max(SIFIR, plan["anapara"] - odenmis["anapara"])
        gider_kalan = max(SIFIR, plan_gider - odenen_gider)
        etiket = taksit.durum
        if anapara_kalan <= 0 and gider_kalan > 0:
            etiket = "Anapara kapalı — masraf kalanı var"
        if bekleyen:
            etiket = "Tutar teyidi bekleniyor"
        return {
            "taksit_id": taksit.id,
            "kredi_id": kredi.id,
            "kredi_adi": kredi.kredi_adi,
            "taksit_no": taksit.taksit_no,
            "vade_tarihi": taksit.vade_tarihi,
            "para_birimi": kredi.para_birimi or "TRY",
            "anapara": plan["anapara"],
            "planlanan_gider": None if bekleyen and plan_gider == 0 else plan_gider,
            "planlanan_gider_bilinen": plan_gider,
            "planlanan_toplam": plan["toplam"],
            "gercek_odenen": BankaKrediService.taksit_toplam(odenmis),
            "odenen_anapara": odenmis["anapara"],
            "odenen_gider": odenen_gider,
            "anapara_kalan": anapara_kalan,
            "gider_kalan": None if bekleyen else gider_kalan,
            "gider_kalan_bilinen": gider_kalan,
            "guncel_kalan": None if bekleyen else anapara_kalan + gider_kalan,
            "guncel_kalan_bilinen": anapara_kalan + gider_kalan,
            "kalan_etiket": "Planlanan kalan" if any(
                (s.get("durum") == DURUM_TAHMINI) for s in satirlar
            ) else "Güncel kalan",
            "masraf_teyit": getattr(taksit, "masraf_teyit", None),
            "kayit_surum": int(getattr(taksit, "kayit_surum", None) or 1),
            "durum": taksit.durum,
            "durum_etiket": etiket,
            "satirlar": satirlar,
            "kur": kredi.kur,
            "kur_tarihi": kredi.kur_tarihi,
        }


def satirlar_alan(satirlar) -> dict:
    """Düzeltme satırlarını gider alanlarına çevirir. Birleşik + alt satır toplanmaz."""
    if isinstance(satirlar, dict):
        return {alan: satirlar.get(alan) or 0 for alan in GIDER_ALANLARI}
    toplam = {alan: SIFIR for alan in GIDER_ALANLARI}
    birlesik = SIFIR
    alt = SIFIR
    for ham in satirlar or []:
        if ham.get("sil") or ham.get("aktif") is False:
            continue
        tur = str(ham.get("tur") or "").upper()
        if tur not in TUR_ALAN:
            raise ValueError("Masraf türü geçersiz.")
        if str(ham.get("durum") or "").upper() == DURUM_BEKLIYOR and ham.get("tutar") in (None, ""):
            continue
        tutar = _d(ham.get("tutar") or 0, "Masraf", SIFIR)
        if tur == "BIRLESIK":
            birlesik += tutar
        else:
            toplam[TUR_ALAN[tur]] += tutar
            if tur != "FAIZ":
                alt += tutar
    if birlesik and alt:
        if alt > birlesik:
            raise ValueError("Alt dağılım birleşik gideri aşıyor.")
        toplam["diger_masraflar"] += birlesik - alt
    elif birlesik:
        toplam["diger_masraflar"] += birlesik
    return toplam


def _gorunum_satir(tur, tutar, pb, durum, aciklama) -> dict:
    return {
        "id": None,
        "tur": tur,
        "aciklama": aciklama,
        "tutar": tutar,
        "para_birimi": pb,
        "durum": durum,
        "muhasebe_hesap_kodu": None,
        "odeme_id": None,
        "tahakkuk_fis_id": None,
        "aktif": True,
    }


def tahakkuk_fis_idleri(session, taksit_id) -> set[int]:
    if not taksit_id or not _tablo_var(session):
        return set()
    return {int(i) for i in session.scalars(
        select(BankaKrediTaksitMasrafSatir.tahakkuk_fis_id).where(
            BankaKrediTaksitMasrafSatir.taksit_id == int(taksit_id),
            BankaKrediTaksitMasrafSatir.tahakkuk_fis_id.is_not(None),
        )
    ).all()}


def _tablo_var(session) -> bool:
    return inspect(session.connection()).has_table("banka_kredi_taksit_masraf_satirlari")
