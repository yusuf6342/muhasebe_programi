"""Kredi kartı ekstre ve kredi taksit ödeme raporları — salt okunur.

Mevcut ``donem_borclari`` ve kredi taksit/ödeme kayıtlarını okur.
Ekstre satırı yazmaz, şema onarmaz, kapama veya ödeme üretmez.
"""

from __future__ import annotations

import calendar
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterator

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.access import yetki_var
from database.banka_kredi_service import BILESEN_ALANLARI, BankaKrediService
from database.islem_saati import bugun_istanbul, simdi_istanbul
from database.kredi_karti_ekstre_service import KrediKartiEkstreService
from database.models.finans import (
    BankaKarti,
    BankaKrediOdeme,
    BankaKredisi,
    BankaKrediTaksit,
    FinansHesabi,
    KrediKartiEkstre,
    KrediKartiEkstreOdeme,
    KrediKartiTanimi,
)
from database.session_manager import oturum

SIFIR = Decimal("0.00")
KURUS = Decimal("0.01")
VERI_YOK = "— / Veri yok"

TARIH_VADE = "vade"
TARIH_ODEME = "odeme"
TARIH_KESIM = "kesim"

DURUM_ODENMEDI = "Ödenmedi"
DURUM_KISMEN = "Kısmen Ödendi"
DURUM_ODENDI = "Ödendi"
DURUM_KAPANDI_MAHSUP = "Kapandı (İade/Mahsup)"
DURUM_KAPANDI_ODEME_MAHSUP = "Kapandı (Ödeme/Mahsup)"
DURUM_BORC_YOK = "Borç Yok / Alacak Bakiyesi"
DURUM_KONTROL = "Kontrol Gerekli"

DURUM_SECENEKLERI = (
    "Tümü",
    DURUM_ODENMEDI,
    DURUM_KISMEN,
    DURUM_ODENDI,
    DURUM_KAPANDI_MAHSUP,
    DURUM_KAPANDI_ODEME_MAHSUP,
    DURUM_BORC_YOK,
    DURUM_KONTROL,
)

KAYNAK_KK = "KREDI_KARTI_EKSTRE"
KAYNAK_KREDI = "KREDI_TAKSIT"
KAYNAK_KK_ODEME = "KREDI_KARTI_EKSTRE_ODEME"
KAYNAK_KREDI_ODEME = "KREDI_TAKSIT_ODEME"
KAYNAK_DEKONT = "BANKA_BORC_ALACAK_DEKONT"

_VERGI = ("bsmv", "kkdf")
_MASRAF = ("komisyon", "sigorta", "dosya_masrafi", "diger_masraflar", "gecikme_faizi")


def _d(val) -> Decimal:
    if val is None:
        return SIFIR
    return Decimal(str(val)).quantize(KURUS, rounding=ROUND_HALF_UP)


def _d_veya_none(val) -> Decimal | None:
    if val is None:
        return None
    return _d(val)


def para_yazi(tutar) -> str:
    if tutar is None:
        return "—"
    return f"{_d(tutar):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def tarih_yazi(d) -> str:
    if not d:
        return ""
    if isinstance(d, datetime):
        d = d.date()
    if isinstance(d, date):
        return d.strftime("%d.%m.%Y")
    return str(d)


def ay_araligi(bugun: date | None = None) -> tuple[date, date]:
    gun = bugun or bugun_istanbul()
    son = calendar.monthrange(gun.year, gun.month)[1]
    return date(gun.year, gun.month, 1), date(gun.year, gun.month, son)


def tarih_oku(metin: str) -> date:
    ham = (metin or "").strip()
    if not ham:
        raise ValueError("Tarih boş olamaz.")
    try:
        return datetime.strptime(ham, "%d.%m.%Y").date()
    except ValueError as hata:
        raise ValueError("Tarih GG.AA.YYYY biçiminde olmalıdır.") from hata


def aralik_dogrula(bas: date, bit: date) -> None:
    if bas > bit:
        raise ValueError("Başlangıç tarihi bitiş tarihinden büyük olamaz.")


def yetki_kontrol() -> None:
    if not (
        yetki_var("odeme_durumu_goruntuleme")
        or yetki_var("finans_goruntuleme")
        or yetki_var("banka_kredi_rapor")
    ):
        raise PermissionError("Bu finans raporunu görüntüleme yetkiniz yok.")


@contextmanager
def _salt_okunur_session() -> Iterator[Any]:
    """Yazmadan okur; oturum her durumda geri alınır."""
    from database.company_database import company_db
    from database.database import SessionLocal

    if company_db is not None and getattr(company_db, "acik", False):
        session = company_db._session_factory()
    else:
        if SessionLocal is None:
            raise RuntimeError("Aktif firma veritabanı seçilmedi.")
        session = SessionLocal()
    try:
        yield session
    finally:
        try:
            session.rollback()
        except Exception:
            pass
        session.close()


def _firma_anahtar() -> str:
    return str(
        getattr(oturum, "company_id", None)
        or getattr(oturum, "firma_kodu", None)
        or ""
    )


def _hesap_adi(session, hesap_id) -> str:
    if not hesap_id:
        return ""
    hesap = session.get(FinansHesabi, int(hesap_id))
    return (hesap.hesap_adi if hesap else "") or ""


def _gecikmis(kalan: Decimal | None, vade: date | None, bugun: date) -> bool:
    if kalan is None or vade is None:
        return False
    return kalan > 0 and vade < bugun


def _durum_kk(
    *,
    toplam: Decimal | None,
    nakit: Decimal,
    mahsup: Decimal,
    kalan: Decimal | None,
    alacak: Decimal,
    hesaplanamadi: bool,
) -> str:
    if hesaplanamadi or toplam is None or kalan is None:
        return DURUM_KONTROL
    if toplam <= 0 and kalan <= 0 and nakit <= 0 and mahsup <= 0:
        return DURUM_BORC_YOK
    if alacak > 0 and kalan <= 0:
        return DURUM_BORC_YOK
    if kalan > 0:
        if nakit > 0 or mahsup > 0:
            return DURUM_KISMEN
        return DURUM_ODENMEDI
    if nakit > 0 and mahsup > 0:
        return DURUM_KAPANDI_ODEME_MAHSUP
    if mahsup > 0 and nakit <= 0:
        return DURUM_KAPANDI_MAHSUP
    if nakit > 0:
        return DURUM_ODENDI
    return DURUM_KONTROL


def _durum_kredi(
    *,
    plan: Decimal | None,
    nakit: Decimal,
    mahsup: Decimal,
    kalan: Decimal | None,
    hesaplanamadi: bool,
) -> str:
    if hesaplanamadi or plan is None or kalan is None:
        return DURUM_KONTROL
    if plan <= 0 and kalan <= 0 and nakit <= 0:
        return DURUM_BORC_YOK
    if kalan > 0:
        if nakit > 0 or mahsup > 0:
            return DURUM_KISMEN
        return DURUM_ODENMEDI
    if nakit > 0 and mahsup > 0:
        return DURUM_KAPANDI_ODEME_MAHSUP
    if mahsup > 0 and nakit <= 0:
        return DURUM_KAPANDI_MAHSUP
    if nakit > 0:
        return DURUM_ODENDI
    return DURUM_KONTROL


def _odeme_aralikta(tarih, bas: date, bit: date) -> bool:
    if tarih is None:
        return False
    if isinstance(tarih, datetime):
        gun = tarih.date()
    else:
        gun = tarih
    return bas <= gun <= bit


def _coklu_veya(degerler: list[str]) -> str:
    temiz = [d for d in degerler if d]
    if not temiz:
        return ""
    tekil = []
    for d in temiz:
        if d not in tekil:
            tekil.append(d)
    if len(tekil) == 1:
        return tekil[0]
    return "Birden fazla"


def _kart_maske(kart) -> str:
    ad = getattr(kart, "kart_adi", None) or ""
    son4 = (getattr(kart, "son_dort_hane", None) or "").strip()
    if not son4 and getattr(kart, "kart_numarasi", None):
        no = "".join(ch for ch in str(kart.kart_numarasi) if ch.isdigit())
        son4 = no[-4:] if len(no) >= 4 else ""
    if son4:
        return f"{ad} •••• {son4}".strip()
    return ad


def _sirket_sahis(kart) -> str:
    tur = (getattr(kart, "banka_urun_turu", None) or "").strip().upper()
    if tur in ("TICARI", "KURUMSAL"):
        return "Şirket"
    if tur == "BIREYSEL":
        return "Şahıs"
    return ""


def _kk_odeme_gecerli(o: dict, bugun: date) -> bool:
    tarih = o.get("tarih")
    if tarih is not None and tarih > bugun:
        return False
    if not o.get("iptal"):
        return True
    iptal = o.get("iptal_tarihi")
    return iptal is not None and iptal > bugun


class FinansEkstreKrediRaporService:
    """İki finans raporunun ortak salt okunur veri kümesi."""

    @staticmethod
    def kk_ekstre_raporu(
        *,
        baslangic: date,
        bitis: date,
        tarih_turu: str = TARIH_VADE,
        banka: str = "",
        kart_id: int | None = None,
        odeme_durumu: str = "Tümü",
        gecikme: str = "Tümü",
        bugun: date | None = None,
    ) -> dict[str, Any]:
        yetki_kontrol()
        aralik_dogrula(baslangic, bitis)
        is_gunu = bugun or bugun_istanbul()
        yenileme = simdi_istanbul()
        satirlar: list[dict[str, Any]] = []
        bilgi: list[dict[str, Any]] = []
        eslesmeyen: list[dict[str, Any]] = []

        with _salt_okunur_session() as session:
            veri = KrediKartiEkstreService.donem_borclari(
                session,
                tarih=is_gunu,
                sadece_aktif=False,
                sema_hazirla=False,
            )
            hesap_map = {
                int(h.id): h
                for h in session.scalars(select(FinansHesabi)).all()
            }
            for kid, kv in veri.items():
                kart = kv["kart"]
                bk = session.get(BankaKarti, kart.banka_karti_id) if kart.banka_karti_id else None
                banka_adi = getattr(kart, "kart_bankasi", None) or (bk.banka_adi if bk else "") or ""
                pb = (getattr(kart, "para_birimi", None) or "TRY").upper()
                donem_ozet = []
                for kesim, g in kv["donemler"].items():
                    donem_ozet.append({
                        "kesim_tarihi": kesim,
                        "tl_tutar": g.get("toplam"),
                        "toplam_borc": g.get("toplam"),
                        "banka_referans_borc": g.get("banka_referans_borc"),
                        "banka_odeme_belgesi": g.get("banka_odeme_belgesi") or "",
                        "mahsup_odemeleri": [
                            {
                                "tarih": getattr(od, "tarih", None),
                                "tutar": pay,
                                "iptal": bool(getattr(od, "iptal", False)),
                                "iptal_tarihi": getattr(od, "iptal_islem_tarihi", None),
                            }
                            for od, pay in (g.get("mahsup_odemeleri") or [])
                        ],
                        "odemeler": [
                            KrediKartiEkstreService._odeme_sozlugu(od)
                            for od in (g.get("odemeler") or [])
                        ],
                    })
                for kesim, g in sorted(kv["donemler"].items()):
                    satir, neden = FinansEkstreKrediRaporService._kk_satir(
                        session,
                        kart=kart,
                        kid=int(kid),
                        kesim=kesim,
                        g=g,
                        banka_adi=banka_adi,
                        pb=pb,
                        hesap_map=hesap_map,
                        is_gunu=is_gunu,
                        baslangic=baslangic,
                        bitis=bitis,
                        tarih_turu=tarih_turu,
                        donem_ozet=donem_ozet,
                    )
                    if neden:
                        bilgi.append(neden)
                        continue
                    if satir is None:
                        continue
                    satirlar.append(satir)
                for kayit in kv.get("kullanilmayan_odeme") or []:
                    eslesmeyen.append({
                        "kaynak_turu": KAYNAK_KK_ODEME,
                        "kaynak_id": kayit.get("belge_no") or "",
                        "kart": _kart_maske(kart),
                        "banka": banka_adi,
                        "tarih": kayit.get("tarih"),
                        "tutar": _d(kayit.get("tutar")),
                        "para_birimi": pb,
                        "neden": "Ödeme ekstreyi kapatacak paya bağlanamadı",
                    })
                for belirsiz in kv.get("belirsiz_satirlar") or []:
                    bilgi.append({
                        "tur": "tarihsiz",
                        "kaynak": f"kart:{kid}",
                        "neden": "Kesim dönemi belirsiz harcama; ekstre satırına yerleştirilemedi",
                        "tutar": _d(belirsiz.get("tutar") or belirsiz.get("etki") or 0),
                    })

            # Ekstre kaydı olup dönem hesabında görünmeyen ödemeler
            bagli_odeme_idler = {
                int(o["id"])
                for s in satirlar
                for o in s.get("odemeler") or []
                if o.get("id")
            }
            for od in session.scalars(select(KrediKartiEkstreOdeme)).all():
                if int(od.id) in bagli_odeme_idler:
                    continue
                if od.iptal:
                    continue
                ekstre = session.get(KrediKartiEkstre, od.ekstre_id) if od.ekstre_id else None
                if ekstre is None:
                    eslesmeyen.append({
                        "kaynak_turu": KAYNAK_KK_ODEME,
                        "kaynak_id": od.id,
                        "belge_no": od.belge_no,
                        "tarih": od.tarih,
                        "tutar": _d(od.tutar),
                        "neden": "Ödeme bir ekstre kaydına bağlı değil",
                    })

        uygulanan = FinansEkstreKrediRaporService._ust_filtre(
            satirlar,
            banka=banka,
            kart_id=kart_id,
            kredi_id=None,
            odeme_durumu=odeme_durumu,
            gecikme=gecikme,
        )
        ozet = FinansEkstreKrediRaporService._kk_ozet(uygulanan)
        return {
            "rapor": "kk",
            "firma": _firma_anahtar(),
            "firma_unvan": getattr(oturum, "firma_unvan", "") or "",
            "baslangic": baslangic,
            "bitis": bitis,
            "tarih_turu": tarih_turu,
            "bakiye_tarihi": is_gunu,
            "yenileme": yenileme,
            "satirlar": uygulanan,
            "tum_satirlar": satirlar,
            "ozet": ozet,
            "bilgi": bilgi,
            "eslesmeyen": eslesmeyen,
            "bankalar": sorted({s.get("banka") or "" for s in satirlar if s.get("banka")}),
            "kartlar": sorted(
                {(s.get("kart_id"), s.get("kart")) for s in satirlar},
                key=lambda x: str(x[1] or ""),
            ),
        }

    @staticmethod
    def _kk_satir(
        session,
        *,
        kart,
        kid: int,
        kesim: date,
        g: dict,
        banka_adi: str,
        pb: str,
        hesap_map: dict,
        is_gunu: date,
        baslangic: date,
        bitis: date,
        tarih_turu: str,
        donem_ozet: list[dict],
    ) -> tuple[dict | None, dict | None]:
        son_odeme = g.get("son_odeme_tarihi")
        if son_odeme is not None and son_odeme < kesim:
            return None, {
                "tur": "gecersiz_vade",
                "kaynak": f"{kid}:{kesim.isoformat()}",
                "neden": "Son ödeme tarihi kesimden önce; ana listeye alınmadı",
                "kesim": kesim,
            }
        toplam = _d_veya_none(g.get("toplam"))
        odenen_ham = _d(g.get("odenen") or 0)
        dekont = _d(g.get("dekontla_kapanan") or 0)
        nakit = _d(odenen_ham - dekont)
        if nakit < 0:
            nakit = SIFIR
        net = _d(g.get("net") if g.get("net") is not None else (toplam or SIFIR) - odenen_ham)
        alacak = max(SIFIR, _d(-net)) if net < 0 else SIFIR
        bagimsiz_kalan = max(SIFIR, net)
        servis_kalan = _d_veya_none(g.get("kalan"))
        hesaplanamadi = toplam is None or servis_kalan is None
        ref = g.get("banka_referans_borc")
        belge_tutar = _d(ref) if ref is not None else toplam
        from database.kk_ekstre_rapor_service import _onceki_devir

        onceki, _det = _onceki_devir(donem_ozet, kesim=kesim, as_of=is_gunu)
        devir_ayrildi = True
        if ref is not None and toplam is not None:
            beklenen = _d(onceki + toplam)
            if abs(_d(ref) - beklenen) > KURUS and abs(_d(ref) - toplam) > KURUS:
                if onceki > 0:
                    devir_ayrildi = False
        kalan = bagimsiz_kalan if (ref is None or devir_ayrildi) else servis_kalan
        if not devir_ayrildi:
            hesaplanamadi = True

        mahsuplar = []
        for od, pay in g.get("mahsup_odemeleri") or []:
            soz = KrediKartiEkstreService._odeme_sozlugu(od)
            soz["pay"] = _d(pay)
            soz["tur"] = "odeme"
            if _kk_odeme_gecerli(soz, is_gunu):
                mahsuplar.append(soz)
        # Aynı ödeme kimliği bir kez
        gorulen = set()
        odemeler = []
        for o in mahsuplar:
            anahtar = (KAYNAK_KK_ODEME, int(o.get("id") or 0), kesim.isoformat())
            if anahtar in gorulen:
                continue
            gorulen.add(anahtar)
            hesap = hesap_map.get(int(o["finans_hesap_id"])) if o.get("finans_hesap_id") else None
            o["hesap_adi"] = hesap.hesap_adi if hesap else _hesap_adi(session, o.get("finans_hesap_id"))
            o["para_birimi"] = pb
            odemeler.append(o)
        dekontlar = []
        for dkt in g.get("dekont_kapatmalari") or []:
            dekontlar.append({
                "tur": "mahsup",
                "kaynak_turu": KAYNAK_DEKONT,
                "id": dkt.get("dekont_id"),
                "belge_no": dkt.get("belge_no") or "",
                "tarih": dkt.get("tarih"),
                "tutar": _d(dkt.get("tutar")),
                "para_birimi": pb,
                "hesap_adi": "",
                "odeme_yontemi": "Dekont",
                "dekont_no": dkt.get("belge_no") or "",
            })

        nakit_toplam = _d(sum((o.get("pay") or o.get("tutar") or 0) for o in odemeler))
        if nakit_toplam <= 0:
            nakit_toplam = nakit
        aralik_odenen = _d(sum(
            (o.get("pay") or 0) for o in odemeler if _odeme_aralikta(o.get("tarih"), baslangic, bitis)
        ))
        son_odeme_fiili = None
        for o in odemeler:
            t = o.get("tarih")
            if t and (son_odeme_fiili is None or t > son_odeme_fiili):
                son_odeme_fiili = t

        if tarih_turu == TARIH_ODEME:
            if not any(_odeme_aralikta(o.get("tarih"), baslangic, bitis) for o in odemeler):
                tarihsiz = [o for o in odemeler if o.get("tarih") is None]
                if tarihsiz:
                    return None, {
                        "tur": "tarihsiz_odeme",
                        "kaynak": f"{kid}:{kesim.isoformat()}",
                        "neden": "Ödeme tarihi bilinmiyor; fiili ödeme aralığına yerleştirilemedi",
                    }
                return None, None
        elif tarih_turu == TARIH_KESIM:
            if not (baslangic <= kesim <= bitis):
                return None, None
        else:
            if son_odeme is None:
                return None, {
                    "tur": "tarihsiz",
                    "kaynak": f"{kid}:{kesim.isoformat()}",
                    "neden": "Son ödeme tarihi bilinmiyor; vade aralığına yerleştirilemedi",
                    "kesim": kesim,
                    "kart": _kart_maske(kart),
                }
            if not (baslangic <= son_odeme <= bitis):
                return None, None

        durum = _durum_kk(
            toplam=toplam,
            nakit=nakit_toplam,
            mahsup=dekont,
            kalan=kalan,
            alacak=alacak,
            hesaplanamadi=hesaplanamadi,
        )
        ekstre_id = g.get("ekstre_id")
        satir = {
            "kaynak_turu": KAYNAK_KK,
            "kaynak_id": f"{kid}:{kesim.isoformat()}",
            "ekstre_id": ekstre_id,
            "kart_id": kid,
            "kesim_tarihi": kesim,
            "banka_kesim_tarihi": g.get("banka_kesim_tarihi") or kesim,
            "donem": (
                f"{tarih_yazi(g.get('donem_baslangic'))}–{tarih_yazi(g.get('donem_bitis'))}"
            ),
            "donem_baslangic": g.get("donem_baslangic"),
            "donem_bitis": g.get("donem_bitis"),
            "son_odeme_tarihi": son_odeme,
            "banka": banka_adi,
            "kart": _kart_maske(kart),
            "sirket_sahis": _sirket_sahis(kart),
            "kart_aktif": bool(getattr(kart, "aktif", True)),
            "para_birimi": pb,
            "ekstre_borcu": belge_tutar,
            "donem_harcama": toplam,
            "toplam_odenen": nakit_toplam,
            "aralikta_odenen": aralik_odenen,
            "mahsup": dekont,
            "kalan": kalan,
            "alacak": alacak,
            "bagimsiz_kalan": bagimsiz_kalan,
            "servis_kalan": servis_kalan,
            "devir": onceki,
            "devir_ayrildi": devir_ayrildi,
            "banka_referans_borc": None if ref is None else _d(ref),
            "odeme_durumu": durum,
            "gecikmis": _gecikmis(kalan, son_odeme, is_gunu),
            "gecikme": "Gecikmiş" if _gecikmis(kalan, son_odeme, is_gunu) else "Hayır",
            "son_fiili_odeme": son_odeme_fiili,
            "odeme_hesabi": _coklu_veya([o.get("hesap_adi") or "" for o in odemeler]),
            "odeme_yontemi": _coklu_veya([o.get("odeme_yontemi") or o.get("kaynak") or "" for o in odemeler]),
            "belge": _coklu_veya([
                (o.get("finans_belge_no") or o.get("belge_no") or "") for o in odemeler
            ] + [d.get("belge_no") or "" for d in dekontlar]),
            "asgari_tutar": None,
            "odemeler": odemeler,
            "mahsuplar": dekontlar,
            "kontrol": hesaplanamadi,
        }
        if ekstre_id:
            ekstre = session.get(KrediKartiEkstre, int(ekstre_id))
            if ekstre is not None and ekstre.asgari_tutar is not None:
                satir["asgari_tutar"] = _d(ekstre.asgari_tutar)
        elif g.get("ekstre_id") is None:
            mevcut = session.scalar(
                select(KrediKartiEkstre).where(
                    KrediKartiEkstre.kredi_karti_id == kid,
                    KrediKartiEkstre.kesim_tarihi == kesim,
                )
            )
            if mevcut is not None:
                satir["ekstre_id"] = mevcut.id
                if mevcut.asgari_tutar is not None:
                    satir["asgari_tutar"] = _d(mevcut.asgari_tutar)
        return satir, None

    @staticmethod
    def kredi_taksit_raporu(
        *,
        baslangic: date,
        bitis: date,
        tarih_turu: str = TARIH_VADE,
        banka: str = "",
        kredi_id: int | None = None,
        odeme_durumu: str = "Tümü",
        gecikme: str = "Tümü",
        bugun: date | None = None,
    ) -> dict[str, Any]:
        yetki_kontrol()
        aralik_dogrula(baslangic, bitis)
        if tarih_turu == TARIH_KESIM:
            tarih_turu = TARIH_VADE
        is_gunu = bugun or bugun_istanbul()
        yenileme = simdi_istanbul()
        satirlar: list[dict[str, Any]] = []
        bilgi: list[dict[str, Any]] = []
        eslesmeyen: list[dict[str, Any]] = []

        with _salt_okunur_session() as session:
            krediler = list(
                session.scalars(
                    select(BankaKredisi).options(selectinload(BankaKredisi.taksitler))
                ).all()
            )
            odemeler = list(session.scalars(select(BankaKrediOdeme)).all())
            odeme_map: dict[int, list[BankaKrediOdeme]] = {}
            for od in odemeler:
                if (od.durum or "").upper() != "AKTIF":
                    continue
                if od.odeme_tarihi and od.odeme_tarihi > is_gunu:
                    continue
                if od.taksit_id is None:
                    kredi = session.get(BankaKredisi, od.kredi_id)
                    banka_adi = ""
                    if kredi is not None:
                        bk = session.get(BankaKarti, kredi.banka_karti_id)
                        banka_adi = bk.banka_adi if bk else ""
                    eslesmeyen.append({
                        "kaynak_turu": KAYNAK_KREDI_ODEME,
                        "kaynak_id": od.id,
                        "belge_no": od.odeme_belge_no,
                        "kredi": kredi.kredi_adi if kredi else "",
                        "banka": banka_adi,
                        "tarih": od.odeme_tarihi,
                        "tutar": _d(od.toplam),
                        "para_birimi": (od.para_birimi or "TRY").upper(),
                        "neden": "Ödeme bir taksite bağlı değil",
                    })
                    continue
                odeme_map.setdefault(int(od.taksit_id), []).append(od)

            for kredi in krediler:
                if (kredi.durum or "").upper() == "IPTAL":
                    continue
                bk = session.get(BankaKarti, kredi.banka_karti_id)
                banka_adi = bk.banka_adi if bk else ""
                hesap = session.get(FinansHesabi, kredi.bagli_hesap_id) if kredi.bagli_hesap_id else None
                pb = (kredi.para_birimi or "TRY").upper()
                for t in kredi.taksitler or []:
                    durum_kod = (t.durum or "").upper()
                    if durum_kod in ("IPTAL", "YAPILANDIRILDI"):
                        bilgi.append({
                            "tur": "eski_plan",
                            "kaynak": t.id,
                            "neden": "İptal veya yapılandırılmış eski plan taksiti; çift sayılmaması için ana listede yok",
                        })
                        continue
                    satir, neden = FinansEkstreKrediRaporService._kredi_satir(
                        session,
                        kredi=kredi,
                        taksit=t,
                        banka_adi=banka_adi,
                        hesap_adi=hesap.hesap_adi if hesap else "",
                        pb=pb,
                        odemeler=odeme_map.get(int(t.id), []),
                        is_gunu=is_gunu,
                        baslangic=baslangic,
                        bitis=bitis,
                        tarih_turu=tarih_turu,
                    )
                    if neden:
                        bilgi.append(neden)
                        continue
                    if satir is None:
                        continue
                    satirlar.append(satir)

        uygulanan = FinansEkstreKrediRaporService._ust_filtre(
            satirlar,
            banka=banka,
            kart_id=None,
            kredi_id=kredi_id,
            odeme_durumu=odeme_durumu,
            gecikme=gecikme,
        )
        ozet = FinansEkstreKrediRaporService._kredi_ozet(uygulanan)
        return {
            "rapor": "kredi",
            "firma": _firma_anahtar(),
            "firma_unvan": getattr(oturum, "firma_unvan", "") or "",
            "baslangic": baslangic,
            "bitis": bitis,
            "tarih_turu": tarih_turu,
            "bakiye_tarihi": is_gunu,
            "yenileme": yenileme,
            "satirlar": uygulanan,
            "tum_satirlar": satirlar,
            "ozet": ozet,
            "bilgi": bilgi,
            "eslesmeyen": eslesmeyen,
            "bankalar": sorted({s.get("banka") or "" for s in satirlar if s.get("banka")}),
            "krediler": sorted(
                {(s.get("kredi_id"), s.get("kredi")) for s in satirlar},
                key=lambda x: str(x[1] or ""),
            ),
        }

    @staticmethod
    def _bilesen(taksit, alan: str):
        ham = getattr(taksit, alan, None)
        if ham is None and alan in ("bsmv", "kkdf", "komisyon", "sigorta", "dosya_masrafi",
                                    "diger_masraflar", "gecikme_faizi"):
            return None
        if ham is None:
            return None
        return _d(ham)

    @staticmethod
    def _kredi_satir(
        session,
        *,
        kredi,
        taksit,
        banka_adi: str,
        hesap_adi: str,
        pb: str,
        odemeler: list,
        is_gunu: date,
        baslangic: date,
        bitis: date,
        tarih_turu: str,
    ) -> tuple[dict | None, dict | None]:
        vade = taksit.vade_tarihi
        plan_bilesen = BankaKrediService.taksit_bilesenleri(taksit)
        plan = _d(plan_bilesen.get("toplam"))
        anapara = FinansEkstreKrediRaporService._bilesen(taksit, "anapara")
        faiz = FinansEkstreKrediRaporService._bilesen(taksit, "faiz")
        vergi_parca = [
            FinansEkstreKrediRaporService._bilesen(taksit, a) for a in _VERGI
        ]
        masraf_parca = [
            FinansEkstreKrediRaporService._bilesen(taksit, a) for a in _MASRAF
        ]
        vergi = None if any(v is None for v in vergi_parca) else _d(sum(vergi_parca, SIFIR))
        masraf = None if any(v is None for v in masraf_parca) else _d(sum(masraf_parca, SIFIR))
        # Eski tek masraf alanı yeni kırılım boşsa kullanılır; tahmin üretilmez
        if masraf == SIFIR:
            legacy = getattr(taksit, "masraf", None)
            if legacy is not None and _d(legacy) > 0 and all(
                getattr(taksit, a, None) in (None, 0, Decimal("0"), Decimal("0.00"))
                for a in _MASRAF
            ):
                masraf = _d(legacy)

        odeme_satirlari = []
        nakit = SIFIR
        gorulen = set()
        for od in odemeler:
            if int(od.id) in gorulen:
                continue
            gorulen.add(int(od.id))
            tutar = _d(od.toplam)
            nakit += tutar
            hesap = session.get(FinansHesabi, od.banka_hesap_id) if od.banka_hesap_id else None
            odeme_satirlari.append({
                "tur": "odeme",
                "kaynak_turu": KAYNAK_KREDI_ODEME,
                "id": od.id,
                "tarih": od.odeme_tarihi,
                "tutar": tutar,
                "pay": tutar,
                "para_birimi": (od.para_birimi or pb).upper(),
                "hesap_adi": hesap.hesap_adi if hesap else "",
                "odeme_yontemi": od.odeme_turu or "TAKSIT",
                "belge_no": od.odeme_belge_no or "",
                "dekont_no": od.banka_dekont_no or "",
                "finans_belge_no": od.odeme_belge_no or "",
            })
        if nakit <= 0:
            nakit = BankaKrediService._taksit_odenen_asof(session, taksit, is_gunu)
        kalan = BankaKrediService.taksit_kalan_asof(session, taksit, is_gunu)
        hesaplanamadi = plan is None
        mahsup = SIFIR
        if (taksit.durum or "").upper() == "ERKEN_KAPATILDI" and nakit < plan and kalan <= 0:
            mahsup = _d(plan - nakit)

        aralik_odenen = _d(sum(
            (o["tutar"] for o in odeme_satirlari if _odeme_aralikta(o.get("tarih"), baslangic, bitis)),
            SIFIR,
        ))
        son_fiili = None
        for o in odeme_satirlari:
            t = o.get("tarih")
            if t and (son_fiili is None or t > son_fiili):
                son_fiili = t
        if son_fiili is None and taksit.odeme_tarihi and nakit > 0:
            son_fiili = taksit.odeme_tarihi

        if tarih_turu == TARIH_ODEME:
            if not any(_odeme_aralikta(o.get("tarih"), baslangic, bitis) for o in odeme_satirlari):
                if nakit > 0 and not odeme_satirlari and taksit.odeme_tarihi is None:
                    return None, {
                        "tur": "tarihsiz_odeme",
                        "kaynak": taksit.id,
                        "neden": "Ödeme tarihi bilinmiyor; fiili ödeme aralığına yerleştirilemedi",
                    }
                if nakit > 0 and taksit.odeme_tarihi and _odeme_aralikta(taksit.odeme_tarihi, baslangic, bitis):
                    pass
                else:
                    return None, None
        else:
            if vade is None:
                return None, {
                    "tur": "tarihsiz",
                    "kaynak": taksit.id,
                    "neden": "Vade tarihi bilinmiyor; vade aralığına yerleştirilemedi",
                }
            if not (baslangic <= vade <= bitis):
                return None, None

        durum = _durum_kredi(
            plan=plan,
            nakit=nakit,
            mahsup=mahsup,
            kalan=kalan,
            hesaplanamadi=hesaplanamadi,
        )
        kredi_no = kredi.kredi_kodu or kredi.belge_no or str(kredi.id)
        return {
            "kaynak_turu": KAYNAK_KREDI,
            "kaynak_id": int(taksit.id),
            "kredi_id": int(kredi.id),
            "taksit_id": int(taksit.id),
            "banka": banka_adi,
            "kredi": f"{kredi.kredi_adi} ({kredi_no})",
            "hesap": hesap_adi,
            "taksit_no": int(taksit.taksit_no or 0),
            "vade_tarihi": vade,
            "para_birimi": pb,
            "plan_tutar": plan,
            "anapara": anapara,
            "faiz": faiz,
            "vergi": vergi,
            "masraf": masraf,
            "toplam_odenen": nakit,
            "aralikta_odenen": aralik_odenen,
            "mahsup": mahsup,
            "kalan": kalan,
            "odeme_durumu": durum,
            "gecikmis": _gecikmis(kalan, vade, is_gunu),
            "gecikme": "Gecikmiş" if _gecikmis(kalan, vade, is_gunu) else "Hayır",
            "son_fiili_odeme": son_fiili,
            "odeme_hesabi": _coklu_veya([o.get("hesap_adi") or "" for o in odeme_satirlari]),
            "odeme_yontemi": _coklu_veya([o.get("odeme_yontemi") or "" for o in odeme_satirlari]),
            "belge": _coklu_veya([o.get("belge_no") or "" for o in odeme_satirlari]),
            "odemeler": odeme_satirlari,
            "mahsuplar": [],
            "kredi_aktif": bool(getattr(kredi, "aktif", True)),
            "kontrol": hesaplanamadi,
        }, None

    @staticmethod
    def _ust_filtre(
        satirlar: list[dict],
        *,
        banka: str,
        kart_id: int | None,
        kredi_id: int | None,
        odeme_durumu: str,
        gecikme: str,
    ) -> list[dict]:
        sonuc = []
        banka = (banka or "").strip()
        for s in satirlar:
            if banka and banka != "Tümü" and (s.get("banka") or "") != banka:
                continue
            if kart_id and int(s.get("kart_id") or 0) != int(kart_id):
                continue
            if kredi_id and int(s.get("kredi_id") or 0) != int(kredi_id):
                continue
            if odeme_durumu and odeme_durumu != "Tümü" and s.get("odeme_durumu") != odeme_durumu:
                continue
            if gecikme == "Gecikmiş" and not s.get("gecikmis"):
                continue
            if gecikme == "Gecikmemiş" and s.get("gecikmis"):
                continue
            sonuc.append(s)
        return sonuc

    @staticmethod
    def _pb_topla(satirlar: list[dict], alan: str) -> dict[str, Decimal]:
        toplam: dict[str, Decimal] = {}
        for s in satirlar:
            if s.get(alan) is None:
                continue
            pb = (s.get("para_birimi") or "TRY").upper()
            toplam[pb] = _d(toplam.get(pb, SIFIR) + _d(s.get(alan)))
        return toplam

    @staticmethod
    def _kk_ozet(satirlar: list[dict]) -> dict[str, Any]:
        belge_toplam = FinansEkstreKrediRaporService._pb_topla(satirlar, "ekstre_borcu")
        nakit = FinansEkstreKrediRaporService._pb_topla(satirlar, "toplam_odenen")
        aralik = FinansEkstreKrediRaporService._pb_topla(satirlar, "aralikta_odenen")
        mahsup = FinansEkstreKrediRaporService._pb_topla(satirlar, "mahsup")
        alacak = FinansEkstreKrediRaporService._pb_topla(satirlar, "alacak")
        kontrol = [s for s in satirlar if s.get("kontrol") or not s.get("devir_ayrildi", True)]
        # Kart bazında benzersiz kalan: bağımsız dönem kalanları
        kart_kalan: dict[tuple, Decimal] = {}
        kart_gecikmis: dict[tuple, Decimal] = {}
        for s in satirlar:
            if s.get("kontrol"):
                continue
            pb = (s.get("para_birimi") or "TRY").upper()
            anahtar = (s.get("kart_id"), pb)
            kart_kalan[anahtar] = _d(kart_kalan.get(anahtar, SIFIR) + _d(s.get("bagimsiz_kalan") or 0))
            if s.get("gecikmis"):
                kart_gecikmis[anahtar] = _d(
                    kart_gecikmis.get(anahtar, SIFIR) + _d(s.get("bagimsiz_kalan") or 0)
                )
        kalan_pb: dict[str, Decimal] = {}
        gec_pb: dict[str, Decimal] = {}
        for (_kid, pb), tutar in kart_kalan.items():
            kalan_pb[pb] = _d(kalan_pb.get(pb, SIFIR) + tutar)
        for (_kid, pb), tutar in kart_gecikmis.items():
            gec_pb[pb] = _d(gec_pb.get(pb, SIFIR) + tutar)
        devir_var = any(_d(s.get("devir") or 0) > 0 or (
            s.get("banka_referans_borc") is not None
            and s.get("donem_harcama") is not None
            and _d(s.get("banka_referans_borc")) > _d(s.get("donem_harcama")) + KURUS
        ) for s in satirlar)
        return {
            "kayit": len(satirlar),
            "aralikta_odenen": aralik,
            "toplam_odenen": nakit,
            "mahsup": mahsup,
            "kalan": None if kontrol else kalan_pb,
            "gecikmis_kalan": None if kontrol else gec_pb,
            "alacak": alacak,
            "belge_toplam": belge_toplam,
            "devir_icerir": devir_var,
            "kontrol_sayisi": len(kontrol),
            "aciklama": (
                "Net kalan borç, seçili ekstrelerin birbirinden bağımsız dönem kalanlarından hesaplanır; "
                "önceki dönem borcu sonraki belgede tekrar görünse bile bir kez sayılır."
                if not kontrol
                else "Bazı ekstrelerde devir güvenilir ayrılamadı; benzersiz net borç toplamı üretilmedi."
            ),
        }

    @staticmethod
    def _kredi_ozet(satirlar: list[dict]) -> dict[str, Any]:
        kontrol = [s for s in satirlar if s.get("kontrol")]
        kalan = FinansEkstreKrediRaporService._pb_topla(satirlar, "kalan")
        gec = {}
        for s in satirlar:
            if not s.get("gecikmis") or s.get("kalan") is None:
                continue
            pb = (s.get("para_birimi") or "TRY").upper()
            gec[pb] = _d(gec.get(pb, SIFIR) + _d(s.get("kalan")))
        return {
            "kayit": len(satirlar),
            "aralikta_odenen": FinansEkstreKrediRaporService._pb_topla(satirlar, "aralikta_odenen"),
            "toplam_odenen": FinansEkstreKrediRaporService._pb_topla(satirlar, "toplam_odenen"),
            "mahsup": FinansEkstreKrediRaporService._pb_topla(satirlar, "mahsup"),
            "kalan": None if kontrol else kalan,
            "gecikmis_kalan": None if kontrol else gec,
            "plan": FinansEkstreKrediRaporService._pb_topla(satirlar, "plan_tutar"),
            "kontrol_sayisi": len(kontrol),
            "aciklama": "Kalan borç taksit satırlarından bir kez toplanır; kredi kullandırım tutarı tekrar eklenmez.",
        }

    @staticmethod
    def pb_ozet_yazi(toplam: dict | None) -> str:
        if toplam is None:
            return "Kontrol Gerekli"
        if not toplam:
            return "0,00"
        return " · ".join(f"{pb} {para_yazi(t)}" for pb, t in sorted(toplam.items()))
