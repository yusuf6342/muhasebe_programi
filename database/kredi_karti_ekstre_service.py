"""Kredi kartı ekstre hesaplama ve ödeme — Aylara Göre Ödeme Durumu kaynağı.

Her kart için hesap kesim gününe göre dönem belirlenir; harcamalar tek ekstre
borcuna toplanır ve son ödeme tarihinde tek satır olarak raporlanır.

``donem_borclari`` kart borcunun tek hesap kaynağıdır: ekstre ekranı, ödeme takvimi,
giriş özeti ve limit kontrolleri aynı sonucu kullanır.

* Toplam kart borcu = açık kart harcamaları (iade eksi) − geçerli ekstre ödemeleri.
* Kullanılan limit = toplam kart borcu (ödenmiş taksit düşülür, gelecek taksit dahil).
* Kullanılabilir limit = limit − kullanılan (kırpılmaz; aşımda eksi). Limit 0/boş → tanımsız.
* Kesim günü tanımsız kartın taksitleri dönemi belirsiz kalır ama borca ve limite girer.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.access import yazma_zorunlu, yetki_var
from database.database import get_session
from database.models.finans import (
    FinansHareketi,
    FinansHesabi,
    KrediKartiEkstre,
    KrediKartiEkstreOdeme,
    KrediKartiEkstreOdemeTaksit,
    KrediKartiOdeme,
    KrediKartiOdemeTaksit,
    KrediKartiTanimi,
)

SIFIR = Decimal("0.00")
KURUS = Decimal("0.01")
_SEMA_MOTOR = None

DURUM_KESILMEMIS = "KESILMEMIS"
DURUM_KESILMIS = "KESILMIS"
DURUM_KISMI = "KISMI"
DURUM_ODENDI = "ODENDI"
DURUM_GECIKMIS = "GECIKMIS"
DURUM_FAZLA = "FAZLA"
DURUM_EKSIK = "EKSIK_BILGI"

KAYNAK_KK_EKSTRE = "KREDI_KARTI_EKSTRE"
HAREKET_EKSTRE_ODEME = "KK EKSTRE ÖDEME"
HAREKET_EKSTRE_ODEME_IPTAL = "KK EKSTRE ÖDEME İPTAL"
ODEME_KAYNAKLARI = ("EKSTRE", "KASADAN_BANKAYA", "VIRMAN", "BANKAMATIK", "SERBEST")
# Serbest / FIFO dilim belge soneki: KKE-2026-0010-S2
_FIFO_DILIM_SONEK = "-S"


def _d(val, minimum=None) -> Decimal:
    try:
        t = Decimal(str(val if val is not None else 0)).quantize(KURUS, rounding=ROUND_HALF_UP)
    except Exception:
        t = SIFIR
    if minimum is not None and t < minimum:
        return Decimal(str(minimum)).quantize(KURUS, rounding=ROUND_HALF_UP)
    return t


def _kapama_belgesi_mi(anahtar: str, belge: str) -> bool:
    """Kapama belgesi, kendisi veya ``BELGE-S2`` / ``BELGE_S2`` dilimidir."""
    a = (anahtar or "").strip()
    b = (belge or "").strip()
    if not a or not b:
        return False
    return a == b or a.startswith(b + "-") or a.startswith(b + "_")


def ay_gunu(yil: int, ay: int, gun: int) -> date:
    """Ayda olmayan gün → ayın son günü (28/29/30/31)."""
    son = calendar.monthrange(int(yil), int(ay))[1]
    return date(int(yil), int(ay), min(max(int(gun), 1), son))


def _ay_kaydir(yil: int, ay: int, n: int) -> tuple[int, int]:
    idx = (yil * 12 + (ay - 1)) + n
    return idx // 12, idx % 12 + 1


def _alan(kart, ad):
    return kart.get(ad) if isinstance(kart, dict) else getattr(kart, ad, None)


def _gun(deger) -> int | None:
    try:
        g = int(deger)
    except (TypeError, ValueError):
        return None
    return max(1, min(31, g)) if g > 0 else None


class KesimGunuTanimsiz(ValueError):
    """Kartın hesap kesim günü girilmemiş; ekstre dönemi belirlenemez."""


def limit_tanimli(limit) -> bool:
    return _d(limit) > 0


def _giris_onbellegini_birak() -> None:
    """Ekstre ödemesi yazıldıktan sonra açık giriş özeti eski toplamı tutmasın."""
    try:
        from database.giris_ozet_service import onbellegi_temizle

        onbellegi_temizle()
    except Exception:
        return


class KrediKartiEkstreService:
    """Merkezi ekstre dönem / toplam / ödeme servisi."""

    @staticmethod
    def schema_hazirla() -> None:
        from sqlalchemy import inspect, text
        from sqlalchemy.exc import OperationalError
        from database.database import engine
        import database.models.finans  # noqa: F401

        if engine is None:
            return
        global _SEMA_MOTOR
        if _SEMA_MOTOR is engine:
            return
        from database.gider_kart_odeme_service import schema_hazirla as gider_kart_schema_hazirla
        from database.nakit_avans_service import schema_hazirla as nakit_avans_schema_hazirla

        try:
            gider_kart_schema_hazirla()
        except OperationalError:
            # SQLite: açık yazma oturumu varken ikinci bağlantı kilitlenebilir
            return
        try:
            nakit_avans_schema_hazirla(engine)
        except Exception:
            pass
        try:
            KrediKartiEkstre.__table__.create(engine, checkfirst=True)
            KrediKartiEkstreOdeme.__table__.create(engine, checkfirst=True)
        except OperationalError:
            return
        from database.kart_bakiye_gecis import schema_hazirla as kart_bakiye_schema_hazirla

        try:
            kart_bakiye_schema_hazirla()
        except OperationalError:
            return
        try:
            from database.kk_plan_service import schema_hazirla as kk_plan_schema

            kk_plan_schema()
        except Exception:
            pass
        # kk_plan_schema kolon eklediyse inspector önbelleği yenilensin
        insp = inspect(engine)
        try:
            insp.clear_cache()
        except Exception:
            insp = inspect(engine)
        if not insp.has_table("kredi_karti_tanimlari"):
            return
        mevcut = {c["name"] for c in insp.get_columns("kredi_karti_tanimlari")}
        ekstra = {
            "kesimden_sonra_odeme_gun": "INTEGER",
            "para_birimi": "VARCHAR(10)",
            "bagli_hesap_id": "INTEGER",
            "odeme_hesap_id": "INTEGER",
            "tatil_odeme_kurali": "VARCHAR(20)",
            "odeme_vade_yontemi": "VARCHAR(20)",
            "banka_urun_turu": "VARCHAR(20)",
            "asgari_oran_yuzde": "NUMERIC(8, 4)",
            "asgari_kaynak": "VARCHAR(120)",
            "asgari_gecerlilik": "DATE",
            "otomatik_faiz_tahakkuku": "BOOLEAN DEFAULT FALSE NOT NULL",
            "varsayilan_taksit_adet": "INTEGER",
        }
        eksik = {a: t for a, t in ekstra.items() if a not in mevcut}
        if eksik:
            with engine.begin() as conn:
                for alan, tip in eksik.items():
                    conn.execute(text(f'ALTER TABLE "kredi_karti_tanimlari" ADD COLUMN "{alan}" {tip}'))
        if insp.has_table("kredi_karti_ekstreleri"):
            ekstre_sutun = {c["name"] for c in insp.get_columns("kredi_karti_ekstreleri")}
            ekstre_ekstra = {
                "son_odeme_manuel": "BOOLEAN DEFAULT FALSE NOT NULL",
                "asgari_tutar": "NUMERIC(18, 2)",
                "asgari_odenen": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
                "banka_referans_borc": "NUMERIC(18, 2)",
                "banka_odeme_belgesi": "VARCHAR(50)",
            }
            eklenecek = {a: t for a, t in ekstre_ekstra.items() if a not in ekstre_sutun}
            if eklenecek:
                with engine.begin() as conn:
                    for alan, tip in eklenecek.items():
                        conn.execute(
                            text(f'ALTER TABLE "kredi_karti_ekstreleri" ADD COLUMN "{alan}" {tip}')
                        )
        if insp.has_table("kredi_karti_ekstre_odemeleri"):
            odeme_sutun = {c["name"] for c in insp.get_columns("kredi_karti_ekstre_odemeleri")}
            odeme_ekstra = {
                "odeme_yontemi": "VARCHAR(20)",
                "fazla_odeme": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
                "atm_bankasi": "VARCHAR(120)",
                "atm_referans": "VARCHAR(120)",
            }
            eklenecek_o = {a: t for a, t in odeme_ekstra.items() if a not in odeme_sutun}
            if eklenecek_o:
                with engine.begin() as conn:
                    for alan, tip in eklenecek_o.items():
                        conn.execute(
                            text(
                                f'ALTER TABLE "kredi_karti_ekstre_odemeleri" ADD COLUMN "{alan}" {tip}'
                            )
                        )
        _SEMA_MOTOR = engine

    # --- Dönem kuralları (gün tanımsızsa tahmin yapılmaz) ---

    @staticmethod
    def kesim_gunu(kart: KrediKartiTanimi | dict) -> int | None:
        return _gun(_alan(kart, "hesap_kesim_gunu"))

    @staticmethod
    def kart_gunleri(kart: KrediKartiTanimi | dict) -> tuple[int | None, int | None]:
        """(kesim günü, son ödeme günü); girilmemiş gün None döner."""
        return _gun(_alan(kart, "hesap_kesim_gunu")), _gun(_alan(kart, "son_odeme_gunu"))

    @staticmethod
    def _kesim_gunu_zorunlu(kart) -> int:
        g = KrediKartiEkstreService.kesim_gunu(kart)
        if g is None:
            raise KesimGunuTanimsiz(
                f"{_alan(kart, 'kart_adi') or 'Kart'} için hesap kesim günü tanımlı değil; ekstre dönemi belirlenemez."
            )
        return g

    @staticmethod
    def son_odeme_bilinir(kart: KrediKartiTanimi | dict) -> bool:
        sonra = _alan(kart, "kesimden_sonra_odeme_gun")
        if sonra is not None and str(sonra).strip() != "":
            try:
                int(sonra)
                return True
            except (TypeError, ValueError):
                pass
        return _gun(_alan(kart, "son_odeme_gunu")) is not None

    @staticmethod
    def son_odeme_dogrulanmis_mi(kesim_tarihi: date | None, son_odeme: date | None) -> bool:
        """Elle/bankadan kilitlenmiş son ödeme tarihi geçerli mi?

        Son ödeme her zaman kesim gününden SONRA gelir. Kesim gününe eşit veya daha
        önceki tarih, taksit vadesinin / kesim gününün son ödeme alanına sızmasıdır;
        kural tarihi (kesim + N gün / son ödeme günü) yerine geçemez.
        """
        if kesim_tarihi is None or son_odeme is None:
            return False
        return son_odeme > kesim_tarihi

    @staticmethod
    def son_odeme_hesapla(kesim_tarihi: date, kart: KrediKartiTanimi | dict) -> date | None:
        """Kartın kuralına göre son ödeme tarihi; son ödeme günü girilmemişse None (tahmin edilmez)."""
        sonra = _alan(kart, "kesimden_sonra_odeme_gun")
        if sonra is not None and str(sonra).strip() != "":
            try:
                return kesim_tarihi + timedelta(days=int(sonra))
            except (TypeError, ValueError):
                pass
        odeme_gunu = _gun(_alan(kart, "son_odeme_gunu"))
        if odeme_gunu is None:
            return None
        kesim_gunu = KrediKartiEkstreService.kesim_gunu(kart) or kesim_tarihi.day
        if odeme_gunu >= kesim_gunu:
            return ay_gunu(kesim_tarihi.year, kesim_tarihi.month, odeme_gunu)
        y, a = _ay_kaydir(kesim_tarihi.year, kesim_tarihi.month, 1)
        return ay_gunu(y, a, odeme_gunu)

    @staticmethod
    def _taksit_etiket(odeme: KrediKartiOdeme, taksit: KrediKartiOdemeTaksit) -> str:
        """Ekstre satırı taksit etiketi — nakit avans NAT satırları Tek çekim görünmesin."""
        import re

        tur = (odeme.cekim_turu or "").upper()
        if tur == "IADE":
            return "İade"
        if tur == "DUZELTME":
            return "Kayıt düzeltmesi"
        kaynak = (getattr(odeme, "kaynak_turu", None) or "").upper()
        ack = odeme.aciklama or ""
        if kaynak == "NAKIT_AVANS":
            m = re.search(r"taksit\s*(\d+)\s*/\s*(\d+)", ack, re.I)
            if m:
                return f"Taksit {m.group(1)}/{m.group(2)}"
            m2 = re.search(r"taksit\s*(\d+)\b", ack, re.I)
            sira = int(m2.group(1)) if m2 else int(taksit.taksit_no or 1)
            toplam = int(odeme.taksit_sayisi or 0)
            if toplam <= 1:
                toplam = max(sira, int(taksit.taksit_no or 1), 1)
            return f"Taksit {sira}/{toplam}"
        if tur == "TEK_CEKIM":
            return "Tek çekim"
        return f"Taksit {taksit.taksit_no}/{odeme.taksit_sayisi}"

    @staticmethod
    def _donem(kesim: date, kesim_gunu: int, kart) -> dict:
        """Kesim tarihine göre ekstre aralığı: önceki_kesim+1 .. kesim (kesim dahil)."""
        oy, oa = _ay_kaydir(kesim.year, kesim.month, -1)
        onceki = ay_gunu(oy, oa, kesim_gunu)
        return {
            "kesim_tarihi": kesim,
            "donem_baslangic": onceki + timedelta(days=1),
            "donem_bitis": kesim,
            "son_odeme_tarihi": KrediKartiEkstreService.son_odeme_hesapla(kesim, kart),
        }

    @staticmethod
    def donem_bilgisi(
        islem_tarihi: date,
        kart: KrediKartiTanimi | dict,
    ) -> dict[str, date]:
        """İşlem tarihinin dahil olduğu ekstre dönemi (kart kesim takviminden).

        Dönem: (önceki hesap kesimi + 1 gün) .. yeni hesap kesimi (kesim günü DAHİL).
        Örnek kesim günü 10: 11.10–10.11, 11.11–10.12, 11.12–10.01.
        Kesim günündeki hareket o gün kapanan ekstreye girer; ertesi gün sonraki ekstreye.
        Kesim günü yoksa KesimGunuTanimsiz.
        """
        kesim_gunu = KrediKartiEkstreService._kesim_gunu_zorunlu(kart)
        kesim = ay_gunu(islem_tarihi.year, islem_tarihi.month, kesim_gunu)
        # Kesim günü dahil → yalnızca kesimden SONRAKI gün sonraki döneme geçer
        if islem_tarihi > kesim:
            y, m = _ay_kaydir(islem_tarihi.year, islem_tarihi.month, 1)
            kesim = ay_gunu(y, m, kesim_gunu)
        return KrediKartiEkstreService._donem(kesim, kesim_gunu, kart)

    @staticmethod
    def taksit_donem_bilgisi(
        cekim_tarihi: date,
        taksit_no: int,
        kart: KrediKartiTanimi | dict,
    ) -> dict[str, date]:
        """Taksit n → çekim döneminden (n-1) ay sonraki ekstre."""
        base = KrediKartiEkstreService.donem_bilgisi(cekim_tarihi, kart)
        n = max(1, int(taksit_no or 1))
        if n == 1:
            return base
        kesim_gunu = KrediKartiEkstreService._kesim_gunu_zorunlu(kart)
        y, a = _ay_kaydir(base["kesim_tarihi"].year, base["kesim_tarihi"].month, n - 1)
        return KrediKartiEkstreService._donem(ay_gunu(y, a, kesim_gunu), kesim_gunu, kart)

    @staticmethod
    def kesim_donemi(kesim_tarihi: date, kart: KrediKartiTanimi | dict) -> dict[str, date]:
        """Verilen hesap kesim tarihinin ekstre dönemi (önceki kesim + 1 .. kesim) ve son ödeme tarihi."""
        kesim_gunu = KrediKartiEkstreService.kesim_gunu(kart) or kesim_tarihi.day
        return KrediKartiEkstreService._donem(kesim_tarihi, kesim_gunu, kart)

    @staticmethod
    def taksit_kesimi(odeme: KrediKartiOdeme, taksit: KrediKartiOdemeTaksit,
                      kart: KrediKartiTanimi | dict) -> dict[str, date] | None:
        """Taksitin ekstre dönemi — karta yansıma/işlenme tarihi esas.

        Dönemi ``taksit.vade_tarihi`` (yansıma) belirler; yoksa çekim+(n-1) ay
        takvimine düşülür. Son ödeme tarihi dönemi kaydırmaz.
        Kayıtlı ``ekstre_kesim_tarihi`` yalnızca bankanın takvime göre ertelediği
        (daha sonraki geçerli kesim) durumda kullanılır.

        Kesim günü yoksa kayıtlı kesim köprüdür; o da yoksa None (dönem belirsiz; borca girer).
        """
        kayitli = getattr(taksit, "ekstre_kesim_tarihi", None)
        if KrediKartiEkstreService.kesim_gunu(kart) is None:
            if kayitli is not None:
                return KrediKartiEkstreService.kesim_donemi(kayitli, kart)
            return None
        yansima = getattr(taksit, "vade_tarihi", None)
        if isinstance(yansima, date):
            calendar = KrediKartiEkstreService.donem_bilgisi(yansima, kart)
        else:
            calendar = KrediKartiEkstreService.taksit_donem_bilgisi(
                odeme.tarih, taksit.taksit_no, kart
            )
        # Banka ertelemesi: kayıtlı kesim takvimden sonra VE yansıma o ertelenmiş
        # dönemin içinde. Yansıma ertelenmiş dönemden önceyse (yanlış/eski kesim
        # damgası) takvim dönemi kullanılır — örn. 26.09 yansıma + kesim 10.11
        # damgası 11.10–10.11 ekstresine sızmasın.
        if (
            kayitli is not None
            and isinstance(yansima, date)
            and KrediKartiEkstreService.kesim_gecerli_mi(kayitli, kart)
            and kayitli > calendar["kesim_tarihi"]
        ):
            ertelenmis = KrediKartiEkstreService.kesim_donemi(kayitli, kart)
            bas = ertelenmis.get("donem_baslangic")
            if isinstance(bas, date) and bas <= yansima <= kayitli:
                return ertelenmis
        return calendar

    @staticmethod
    def sahte_kesimi_duzelt(sahte_kesim: date, kart: KrediKartiTanimi | dict) -> date:
        """Vade sızıntısı kesim tarihini kart takviminde en yakın son ödemeli döneme mapler."""
        kesim_gunu = KrediKartiEkstreService._kesim_gunu_zorunlu(kart)
        best = ay_gunu(sahte_kesim.year, sahte_kesim.month, kesim_gunu)
        best_dist: int | None = None
        for offset in range(-3, 4):
            y, a = _ay_kaydir(sahte_kesim.year, sahte_kesim.month, offset)
            kesim = ay_gunu(y, a, kesim_gunu)
            son = KrediKartiEkstreService.son_odeme_hesapla(kesim, kart) or kesim
            lo, hi = (kesim, son) if kesim <= son else (son, kesim)
            if lo <= sahte_kesim <= hi:
                return kesim
            dist = abs((son - sahte_kesim).days)
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best = kesim
        return best

    @staticmethod
    def kesim_gecerli_mi(kesim_tarihi: date, kart: KrediKartiTanimi | dict) -> bool:
        kesim_gunu = KrediKartiEkstreService.kesim_gunu(kart)
        if kesim_gunu is None:
            return False
        return kesim_tarihi == ay_gunu(kesim_tarihi.year, kesim_tarihi.month, kesim_gunu)

    @staticmethod
    def odeme_aninda_kesim(odeme_tarihi: date, kart: KrediKartiTanimi | dict) -> date:
        """Ödeme tarihinde kesilmiş en son ekstre (kesim ≤ ödeme tarihi).

        Harcama yansımasından farklıdır: kesim gününden sonraki ödeme,
        henüz kesilmemiş sonraki döneme yazılmaz.
        """
        kesim_gunu = KrediKartiEkstreService._kesim_gunu_zorunlu(kart)
        kesim = ay_gunu(odeme_tarihi.year, odeme_tarihi.month, kesim_gunu)
        if kesim > odeme_tarihi:
            y, a = _ay_kaydir(odeme_tarihi.year, odeme_tarihi.month, -1)
            kesim = ay_gunu(y, a, kesim_gunu)
        return kesim

    @staticmethod
    def kesim_ay_sonra(kesim_tarihi: date, n: int, kart: KrediKartiTanimi | dict) -> date:
        """Kartın kesim gününe göre n ay sonraki kesim (ayda olmayan gün → ay sonu)."""
        kesim_gunu = KrediKartiEkstreService.kesim_gunu(kart) or kesim_tarihi.day
        y, a = _ay_kaydir(kesim_tarihi.year, kesim_tarihi.month, n)
        return ay_gunu(y, a, kesim_gunu)

    @staticmethod
    def ilk_kesim_secenekleri(kart: KrediKartiTanimi | dict, islem_tarihi: date, adet: int = 4) -> list[date]:
        """İşlemin girdiği ekstre kesimi ve sonraki dönemler (banka ilk taksiti erteleyebilir).

        Kesim günü tanımsızsa boş liste.
        """
        if KrediKartiEkstreService.kesim_gunu(kart) is None:
            return []
        ilk = KrediKartiEkstreService.donem_bilgisi(islem_tarihi, kart)["kesim_tarihi"]
        return [KrediKartiEkstreService.kesim_ay_sonra(ilk, i, kart) for i in range(max(1, adet))]

    @staticmethod
    def kart_tarih_ozeti(kart: KrediKartiTanimi | dict, bugun: date | None = None) -> dict[str, Any]:
        """Liste/kart ekranı için GG.AA.YYYY tarihleri.

        Dönüş: son_kesim, sonraki_kesim (planlanan), son_odeme + etiket metinleri.
        Kesim günü yoksa tarihler None, etiketler «—».
        """
        bugun = bugun or date.today()
        bos = {
            "son_kesim": None,
            "sonraki_kesim": None,
            "son_odeme": None,
            "son_kesim_metin": "—",
            "sonraki_kesim_metin": "—",
            "son_odeme_metin": "—",
        }
        if KrediKartiEkstreService.kesim_gunu(kart) is None:
            return bos
        try:
            donem = KrediKartiEkstreService.donem_bilgisi(bugun, kart)
        except Exception:
            return bos
        bu_kesim = donem["kesim_tarihi"]
        if bu_kesim <= bugun:
            # Bugün kesim günü veya sonrası: bu kesim kesinleşmiş
            son_kesim = bu_kesim
            sonraki = KrediKartiEkstreService.kesim_ay_sonra(bu_kesim, 1, kart)
            son_odeme = donem.get("son_odeme_tarihi")
            if son_odeme and son_odeme < bugun:
                sonraki_donem = KrediKartiEkstreService.kesim_donemi(sonraki, kart)
                son_odeme = sonraki_donem.get("son_odeme_tarihi") or son_odeme
        else:
            # Henüz bu ayın kesimi gelmedi: son kesinleşmiş = önceki kesim
            son_kesim = KrediKartiEkstreService.kesim_ay_sonra(bu_kesim, -1, kart)
            sonraki = bu_kesim
            onceki = KrediKartiEkstreService.kesim_donemi(son_kesim, kart)
            son_odeme = onceki.get("son_odeme_tarihi")
            # Önceki dönemin son ödemesi geçtiyse yaklaşan ödeme = planlanan kesimin son ödemesi
            if son_odeme and son_odeme < bugun:
                son_odeme = donem.get("son_odeme_tarihi") or son_odeme

        def _fmt(t: date | None, *, planlanan: bool = False) -> str:
            if t is None:
                return "—"
            metin = t.strftime("%d.%m.%Y")
            return f"{metin} (Planlanan)" if planlanan else metin

        return {
            "son_kesim": son_kesim,
            "sonraki_kesim": sonraki,
            "son_odeme": son_odeme,
            "son_kesim_metin": _fmt(son_kesim),
            "sonraki_kesim_metin": _fmt(sonraki, planlanan=True),
            "son_odeme_metin": _fmt(son_odeme),
        }

    @staticmethod
    def kart_tarih_kurali_guncelle(
        kredi_karti_id: int,
        *,
        hesap_kesim_gunu=None,
        son_odeme_gunu=None,
        kesimden_sonra_odeme_gun=None,
        neden: str | None = None,
    ) -> dict:
        """Gelecek dönem kurallarını günceller; borç/muhasebe tutarına dokunmaz.

        Kesinleşmiş ekstre tutarları değişmez. Manuel son ödeme işaretli ekspres korunur.
        """
        yazma_zorunlu("finans_duzenleme")
        KrediKartiEkstreService.schema_hazirla()

        def _gun(ham, etiket):
            if ham in (None, ""):
                return None
            try:
                g = int(str(ham).strip())
            except ValueError as hata:
                raise ValueError(f"{etiket} 1-31 arasında olmalıdır.") from hata
            if g < 1 or g > 31:
                raise ValueError(f"{etiket} 1-31 arasında olmalıdır.")
            return g

        kesim = _gun(hesap_kesim_gunu, "Hesap kesim günü")
        son = _gun(son_odeme_gunu, "Son ödeme günü")
        sonra_val = None
        if kesimden_sonra_odeme_gun not in (None, ""):
            try:
                sonra_val = int(str(kesimden_sonra_odeme_gun).strip())
            except ValueError as hata:
                raise ValueError("Kesimden sonra ödeme günü sayı olmalıdır.") from hata
            if sonra_val < 0 or sonra_val > 45:
                raise ValueError("Kesimden sonra ödeme günü 0-45 arasında olmalıdır.")

        with get_session() as session:
            kart = session.get(KrediKartiTanimi, int(kredi_karti_id))
            if not kart:
                raise ValueError("Kredi kartı bulunamadı.")
            eski = {
                "hesap_kesim_gunu": kart.hesap_kesim_gunu,
                "son_odeme_gunu": kart.son_odeme_gunu,
                "kesimden_sonra_odeme_gun": getattr(kart, "kesimden_sonra_odeme_gun", None),
            }
            if hesap_kesim_gunu is not None:
                kart.hesap_kesim_gunu = kesim
            if son_odeme_gunu is not None:
                kart.son_odeme_gunu = son
            if kesimden_sonra_odeme_gun is not None:
                kart.kesimden_sonra_odeme_gun = sonra_val
            if neden:
                notu = (kart.aciklama or "").strip()
                ek = f"[Tarih kuralı {date.today().strftime('%d.%m.%Y')}] {neden.strip()}"
                kart.aciklama = f"{notu}\n{ek}".strip() if notu else ek
            session.flush()
            yeni_ozet = KrediKartiEkstreService.kart_tarih_ozeti(kart)
            return {
                "kart_id": int(kart.id),
                "eski": eski,
                "yeni": {
                    "hesap_kesim_gunu": kart.hesap_kesim_gunu,
                    "son_odeme_gunu": kart.son_odeme_gunu,
                    "kesimden_sonra_odeme_gun": getattr(kart, "kesimden_sonra_odeme_gun", None),
                },
                "tarih_ozeti": yeni_ozet,
            }

    @staticmethod
    def ekstre_son_odeme_duzelt(
        ekstre_id: int,
        yeni_son_odeme: date,
        *,
        neden: str | None = None,
    ) -> dict:
        """Açık/kesilmiş ekstrenin bankaca bildirilen son ödeme tarihini sabitler.

        Toplam borç ve ödemeler değişmez; yalnızca vade/ay gruplaması güncellenir.
        """
        yazma_zorunlu("finans_duzenleme")
        KrediKartiEkstreService.schema_hazirla()
        if not isinstance(yeni_son_odeme, date):
            raise ValueError("Yeni son ödeme tarihi geçersiz.")
        with get_session() as session:
            ekstre = session.get(KrediKartiEkstre, int(ekstre_id))
            if not ekstre:
                raise ValueError("Ekstre bulunamadı.")
            eski = ekstre.son_odeme_tarihi
            if not KrediKartiEkstreService.son_odeme_dogrulanmis_mi(
                ekstre.kesim_tarihi, yeni_son_odeme
            ):
                raise ValueError(
                    "Son ödeme tarihi kesim tarihinden sonra olmalıdır "
                    f"(kesim {ekstre.kesim_tarihi:%d.%m.%Y})."
                )
            ekstre.son_odeme_tarihi = yeni_son_odeme
            ekstre.son_odeme_manuel = True
            ekstre.guncelleme = datetime.now()
            # Durumu yeni vadeye göre yenile (tutar aynı)
            ekstre.durum = KrediKartiEkstreService._durum_hesapla(
                ekstre.toplam_borc,
                ekstre.odenen,
                yeni_son_odeme,
                kesin=bool(ekstre.kesin),
            )
            session.flush()
            return {
                "ekstre_id": int(ekstre.id),
                "kredi_karti_id": int(ekstre.kredi_karti_id),
                "kesim_tarihi": ekstre.kesim_tarihi,
                "eski_son_odeme": eski,
                "yeni_son_odeme": yeni_son_odeme,
                "neden": (neden or "").strip() or None,
                "kalan": ekstre.kalan,
            }

    @staticmethod
    def acik_ekstreler(kredi_karti_id: int) -> list[dict]:
        """Kartın kalanı olan ekspres (tarih düzeltme listesi)."""
        KrediKartiEkstreService.schema_hazirla()
        bugun = date.today()
        satirlar = KrediKartiEkstreService.ekstreleri_hesapla(
            bugun=bugun, kredi_karti_id=int(kredi_karti_id), odenenleri_dahil=False
        )
        return [
            {
                "ekstre_id": s["ekstre_id"],
                "kesim_tarihi": s["kesim_tarihi"],
                "son_odeme_tarihi": s["son_odeme_tarihi"],
                "kalan": s["kalan"],
                "aciklama": s["aciklama"],
            }
            for s in satirlar
            if s.get("ekstre_id") and _d(s.get("kalan")) > 0
        ]

    @staticmethod
    def obligation_key(kredi_karti_id: int, kesim_tarihi: date) -> str:
        return f"{KAYNAK_KK_EKSTRE}:{int(kredi_karti_id)}:{kesim_tarihi.isoformat()}"

    @staticmethod
    def _durum_hesapla(
        toplam: Decimal,
        odenen: Decimal,
        son_odeme: date | None,
        *,
        bugun: date | None = None,
        kesin: bool = True,
    ) -> str:
        bugun = bugun or date.today()
        kalan = (toplam - odenen).quantize(KURUS, rounding=ROUND_HALF_UP)
        if odenen > toplam and toplam >= 0:
            return DURUM_FAZLA
        if kalan <= 0 and odenen > 0:
            return DURUM_ODENDI
        if son_odeme is None:
            # Son ödeme günü bilinmeden gecikmiş / zamanında denemez
            return DURUM_EKSIK
        if odenen > 0 and kalan > 0:
            if kesin and son_odeme < bugun:
                return DURUM_GECIKMIS
            return DURUM_KISMI
        if not kesin:
            return DURUM_KESILMEMIS
        if son_odeme < bugun and kalan > 0:
            return DURUM_GECIKMIS
        return DURUM_KESILMIS

    @staticmethod
    def banka_ekstre_kapama(
        *,
        pc_harcama: Decimal,
        kesime_bagli_odeme: Decimal,
        banka_referans: Decimal | None = None,
        belge_odeme_toplam: Decimal | None = None,
    ) -> dict[str, Any]:
        """Banka ekstre borcu, PC harcaması ve ödeme payını ayırır.

        Ödeme yükü, banka referansı dolu ve kapama belgesi bu tutarı karşılıyorsa sıfırdır.
        PC harcaması düşükse fark «eşleştirmesi bekleyen pay»dır; alacak veya ikinci borç değildir.
        PC harcaması yüksekse fark ayrıca durur, ödeme yüküne yazılmaz.
        """
        pc = _d(pc_harcama)
        bagli = _d(kesime_bagli_odeme)
        ham = max(_d(pc - bagli), SIFIR)
        bekleyen = max(_d(bagli - pc), SIFIR)
        eslesen = min(bagli, max(pc, SIFIR))
        if banka_referans is None:
            return {
                "odeme_yuku": ham,
                "eslesen": eslesen,
                "eslesme_bekleyen": bekleyen,
                "banka_kapandi": False,
                "pc_fark": _d(pc - bagli),
                "banka_referans": None,
            }
        ref = _d(banka_referans)
        belge = _d(belge_odeme_toplam or 0)
        kapandi = belge + Decimal("0.005") >= ref
        yuk = SIFIR if kapandi else max(_d(ref - belge), SIFIR)
        return {
            "odeme_yuku": yuk,
            "eslesen": eslesen,
            "eslesme_bekleyen": bekleyen,
            "banka_kapandi": kapandi,
            "pc_fark": _d(pc - bagli),
            "banka_referans": ref,
        }

    # --- Ortak borç hesabı ---

    @staticmethod
    def taksit_mahsup_engeli(session, taksit_ids: list[int]) -> str | None:
        """Aktif ekstre mahsup payı olan taksit silinemez; bağ kopuk kalır."""
        ids = [int(x) for x in taksit_ids if x]
        if not ids:
            return None
        bag = session.scalar(
            select(KrediKartiEkstreOdemeTaksit.id).where(
                KrediKartiEkstreOdemeTaksit.taksit_id.in_(ids),
                KrediKartiEkstreOdemeTaksit.iptal.is_(False),
            ).limit(1)
        )
        if bag is None:
            return None
        return (
            "Bu taksite ekstre mahsup payı bağlı; kayıt silinemez veya planı "
            "yeniden yazılamaz. Önce mahsup bağlantısı çözülmelidir."
        )

    @staticmethod
    def _odeme_gecerli(o: KrediKartiEkstreOdeme, tarih: date | None) -> bool:
        """Ödeme ``tarih`` itibarıyla geçerli mi (iptal edilen ödeme iptal tarihine kadar geçerli)."""
        if tarih is None:
            return not o.iptal
        if o.tarih and o.tarih > tarih:
            return False
        if not o.iptal:
            return True
        iptal_gunu = o.iptal_islem_tarihi or (o.iptal_tarihi.date() if o.iptal_tarihi else None)
        return iptal_gunu is not None and iptal_gunu > tarih

    @staticmethod
    def donem_borclari(
        session,
        *,
        tarih: date | None = None,
        kart_ids: list[int] | None = None,
        sadece_aktif: bool = False,
        sema_hazirla: bool = True,
    ) -> dict[int, dict]:
        """Kart bazında dönem borçları (dönem hesabı; banka referans sütunu eksikse ekler).

        ``tarih`` verilirse o güne kadar kaydedilmiş harcama ve ödemeler; iptal edilmiş ekstre ödemesi
        ödeme tarihi ile iptal tarihi arasında geçerli sayılır. Nakit avansta esas tarih kart
        yansıması değil, avansın kullandırım tarihidir: avans bu günden önce gerçekleştiyse ileri
        taksit borcu durur. Henüz kullandırılmamış avansın kart belgesi bu güne girmez.
        ``sema_hazirla=False``: açık yazma oturumunda SQLite kilitini önlemek için (çağıran şemayı
        zaten hazırladıysa).
        Dönüş: {kart_id: {"kart", "donemler": {kesim: {...}}, "belirsiz": Decimal, "belirsiz_satirlar",
        "harcama", "odenen", "toplam_borc"}}
        """
        if sema_hazirla:
            KrediKartiEkstreService.schema_hazirla()
        q = select(KrediKartiTanimi)
        if kart_ids is not None:
            q = q.where(KrediKartiTanimi.id.in_([int(k) for k in kart_ids]))
        if sadece_aktif:
            q = q.where(KrediKartiTanimi.aktif.is_(True))
        kartlar = {int(k.id): k for k in session.scalars(q).all()}
        sonuc: dict[int, dict] = {
            kid: {"kart": k, "donemler": {}, "belirsiz": SIFIR, "belirsiz_satirlar": [],
                  "harcama": SIFIR, "odenen": SIFIR, "toplam_borc": SIFIR}
            for kid, k in kartlar.items()
        }
        if not kartlar:
            return sonuc

        def donem_al(kid: int, donem: dict) -> dict:
            g = sonuc[kid]["donemler"].get(donem["kesim_tarihi"])
            if g is None:
                g = {**donem, "kart_id": kid, "toplam": SIFIR, "odenen": SIFIR, "satirlar": [],
                     "ekstre_id": None, "odemeler": [], "mahsup_odemeleri": []}
                sonuc[kid]["donemler"][donem["kesim_tarihi"]] = g
            return g

        # Vade sızıntısı ekstre kesimi → gerçek dönem kesimi (tutar ağırlıklı)
        sahte_kesim_hedef: dict[tuple[int, date], dict[date, Decimal]] = {}

        q = (select(KrediKartiOdemeTaksit).join(KrediKartiOdeme)
             .where(KrediKartiOdeme.kredi_karti_id.in_(list(kartlar)), KrediKartiOdeme.durum == "AÇIK")
             .options(selectinload(KrediKartiOdemeTaksit.odeme))
             .order_by(KrediKartiOdemeTaksit.vade_tarihi, KrediKartiOdemeTaksit.id))
        if tarih is not None:
            from database.models.finans import NakitAvans, NakitAvansTaksit

            gerceklesmis_avans = (
                select(NakitAvansTaksit.id)
                .join(NakitAvans, NakitAvans.id == NakitAvansTaksit.avans_id)
                .where(
                    NakitAvans.islem_tarihi <= tarih,
                    NakitAvans.durum != "IPTAL",
                    NakitAvansTaksit.aktif.is_(True),
                    NakitAvansTaksit.durum != "IPTAL",
                )
            )
            q = q.where(
                or_(
                    KrediKartiOdeme.tarih <= tarih,
                    and_(
                        KrediKartiOdeme.kaynak_turu == "NAKIT_AVANS",
                        KrediKartiOdeme.nakit_avans_taksit_id.in_(gerceklesmis_avans),
                    ),
                )
            )
        taksit_donemleri: dict[int, tuple[int, dict, Decimal]] = {}
        kart_taksit_sirasi: dict[int, list[int]] = {}
        for t in session.scalars(q).all():
            # Eski plan sürümü satırları borca ikinci kez yazılmaz
            if getattr(t, "aktif", True) is False:
                continue
            if (t.durum or "").upper() == "PLAN_IPTAL":
                continue
            o = t.odeme
            kid = int(o.kredi_karti_id)
            kart = kartlar[kid]
            tutar = _d(t.tutar)
            from database.kk_taksit_islem_service import taksit_durum_etiket

            satir = {
                "taksit_id": t.id,
                "odeme_id": o.id,
                "belge_no": o.belge_no,
                "islem_tarihi": o.tarih,
                "taksit_vade_tarihi": t.vade_tarihi,
                "aciklama": o.aciklama or f"KK ödeme {o.belge_no}",
                "is_yeri": "",
                "islem_turu": o.cekim_turu,
                "tek_cekim_taksit": KrediKartiEkstreService._taksit_etiket(o, t),
                "taksit_no": t.taksit_no,
                "taksit_sayisi": o.taksit_sayisi,
                "tutar": tutar,
                "borc": tutar if tutar > 0 else SIFIR,
                "alacak": -tutar if tutar < 0 else SIFIR,
                "etki": tutar,
                "kaynak_evrak": o.belge_no,
                "taksit_durum": t.durum,
                "taksit_durum_etiket": taksit_durum_etiket(t.durum),
                "gider_kart_odeme_id": getattr(o, "gider_kart_odeme_id", None),
                "kaynak_gider": "",
                "cari_id": int(getattr(o, "cari_id", 0) or 0),
                "kaynak_turu": getattr(o, "kaynak_turu", None) or "CARI",
                "cari_kodu": "",
                "cari_adi": "",
                "cari_durum": "",
            }
            sonuc[kid]["harcama"] += tutar
            donem = KrediKartiEkstreService.taksit_kesimi(o, t, kart)
            if donem is not None:
                satir["ekstre_kesim_tarihi"] = donem.get("kesim_tarihi") or getattr(
                    t, "ekstre_kesim_tarihi", None
                )
                satir["son_odeme_tarihi"] = donem.get("son_odeme_tarihi") or getattr(
                    t, "banka_vade_tarihi", None
                )
            else:
                satir["ekstre_kesim_tarihi"] = getattr(t, "ekstre_kesim_tarihi", None)
                satir["son_odeme_tarihi"] = getattr(t, "banka_vade_tarihi", None)
            if donem is None:
                sonuc[kid]["belirsiz"] += tutar
                sonuc[kid]["belirsiz_satirlar"].append(satir)
                continue
            kayitli_kesim = getattr(t, "ekstre_kesim_tarihi", None)
            if (
                kayitli_kesim is not None
                and KrediKartiEkstreService.kesim_gunu(kart) is not None
                and not KrediKartiEkstreService.kesim_gecerli_mi(kayitli_kesim, kart)
            ):
                hedef_map = sahte_kesim_hedef.setdefault((kid, kayitli_kesim), {})
                hedef_map[donem["kesim_tarihi"]] = hedef_map.get(donem["kesim_tarihi"], SIFIR) + abs(tutar)
            g = donem_al(kid, donem)
            g["toplam"] += tutar
            g["satirlar"].append(satir)
            if tutar > SIFIR:
                taksit_donemleri[int(t.id)] = (kid, g, tutar)
                g.setdefault("taksit_ids", []).append(int(t.id))
                kart_taksit_sirasi.setdefault(kid, []).append(int(t.id))

        def _odeme_hedef_kesim(
            kid: int,
            ekstre_kesim: date,
            kart: KrediKartiTanimi,
            *,
            odeme_tarihi: date | None,
        ) -> date:
            """Geçersiz ekstreye bağlı ödemeyi gerçek aylık kesime mapler.

            Henüz kesilmemiş (ödeme tarihinden sonraki) döneme asla yazılmaz —
            aksi halde önceki ekstreyi kapatan köprü dilimi yeni dönemin
            «Ödenen»ine sızar (ör. 26.10 ödemesinin S16 dilimi → 16.11).
            """
            if (
                KrediKartiEkstreService.kesim_gunu(kart) is None
                or KrediKartiEkstreService.kesim_gecerli_mi(ekstre_kesim, kart)
            ):
                return ekstre_kesim
            adaylar = sahte_kesim_hedef.get((kid, ekstre_kesim)) or {}
            if odeme_tarihi is not None:
                adaylar = {k: v for k, v in adaylar.items() if k <= odeme_tarihi}
            if adaylar:
                return max(adaylar.items(), key=lambda kv: kv[1])[0]
            # Sahte günün içinde bulunduğu gerçek dönem (vade penceresi değil)
            duzelt = KrediKartiEkstreService.donem_bilgisi(ekstre_kesim, kart)[
                "kesim_tarihi"
            ]
            if odeme_tarihi is not None and duzelt > odeme_tarihi:
                # Ödeme gününde kesilmiş en son ekstre (kesim ≤ ödeme tarihi).
                # donem_bilgisi(ödeme) kullanılmaz: kesimden sonraki ödeme
                # günü yanlışlıkla henüz kesilmemiş sonraki döneme düşer.
                return KrediKartiEkstreService.odeme_aninda_kesim(odeme_tarihi, kart)
            return duzelt

        eq = (select(KrediKartiEkstre, KrediKartiEkstreOdeme)
              .join(KrediKartiEkstreOdeme, KrediKartiEkstreOdeme.ekstre_id == KrediKartiEkstre.id)
              .where(KrediKartiEkstre.kredi_karti_id.in_(list(kartlar)))
              .order_by(KrediKartiEkstreOdeme.tarih, KrediKartiEkstreOdeme.id))
        ekstre_odemeleri = session.execute(eq).all()
        odeme_hedef_kesim: dict[int, date] = {}
        # Tüm ödemelerin taksit payları — eski Evo / yeni serbest aynı filtreden geçer
        # (iptal pay + ödeme tarihinden sonraki kesime erken mahsup engeli).
        odeme_paylari: dict[int, list[KrediKartiEkstreOdemeTaksit]] = {}
        odeme_ids = [int(od.id) for _e, od in ekstre_odemeleri]
        for bas in range(0, len(odeme_ids), 500):
            for pay in session.scalars(select(KrediKartiEkstreOdemeTaksit).where(
                KrediKartiEkstreOdemeTaksit.ekstre_odeme_id.in_(odeme_ids[bas : bas + 500])
            ).order_by(KrediKartiEkstreOdemeTaksit.id)):
                odeme_paylari.setdefault(int(pay.ekstre_odeme_id), []).append(pay)
        taksit_odenen: dict[int, Decimal] = {}
        # Kabul edilen pay: bağlantı, dönem yazımı ve kullanılmamış kalan aynı tutardan türer.
        # Kayıtlı fazla_odeme tavan olarak kullanılmaz.
        odeme_uygulanan: dict[int, Decimal] = {}
        # Aynı ödeme günündeki geçerli bağlar önce uygulanır. Gelecek kesime
        # yanlış bağlanmış pay, günün bağları bittikten sonra o gün kesimi
        # gelmiş açık taksite mevcut sırayla yazılır. Uygun borç yoksa bekler.
        red_bekleyen: list[tuple[KrediKartiEkstreOdeme, int, Decimal]] = []
        aktif_gun: date | None = None

        def reddedilenleri_uygula() -> None:
            for red_od, red_kid, red_tutar in red_bekleyen:
                kalan_red = _d(red_tutar)
                if kalan_red <= SIFIR or red_od.tarih is None:
                    continue
                eklenen = SIFIR
                for tid in kart_taksit_sirasi.get(red_kid, []):
                    if kalan_red <= SIFIR:
                        break
                    bag = taksit_donemleri.get(int(tid))
                    if bag is None or bag[0] != red_kid:
                        continue
                    _, taksit_donemi, taksit_tutari = bag
                    taksit_kesim = taksit_donemi.get("kesim_tarihi")
                    if not isinstance(taksit_kesim, date) or taksit_kesim > red_od.tarih:
                        continue
                    donem_kalan = max(
                        SIFIR, _d(taksit_donemi["toplam"]) - _d(taksit_donemi["odenen"])
                    )
                    sayilan = min(
                        kalan_red,
                        max(SIFIR, taksit_tutari - taksit_odenen.get(int(tid), SIFIR)),
                        donem_kalan,
                    )
                    if sayilan <= SIFIR:
                        continue
                    taksit_odenen[int(tid)] = taksit_odenen.get(int(tid), SIFIR) + sayilan
                    taksit_donemi["odenen"] += sayilan
                    taksit_donemi["mahsup_odemeleri"].append((red_od, sayilan))
                    kalan_red -= sayilan
                    eklenen += sayilan
                if eklenen > SIFIR:
                    oid = int(red_od.id)
                    odeme_uygulanan[oid] = _d(odeme_uygulanan.get(oid, SIFIR) + eklenen)
            red_bekleyen.clear()

        for e, od in ekstre_odemeleri:
            if od.tarih is not None and aktif_gun is not None and od.tarih != aktif_gun:
                reddedilenleri_uygula()
            if od.tarih is not None:
                aktif_gun = od.tarih
            kid = int(e.kredi_karti_id)
            kart = kartlar[kid]
            gecerli = KrediKartiEkstreService._odeme_gecerli(od, tarih)
            if tarih is not None and od.tarih and od.tarih > tarih:
                continue
            hedef = _odeme_hedef_kesim(
                kid, e.kesim_tarihi, kart, odeme_tarihi=od.tarih
            )
            odeme_hedef_kesim[int(od.id)] = hedef
            g = sonuc[kid]["donemler"].get(hedef)
            if g is None:
                g = donem_al(kid, KrediKartiEkstreService.kesim_donemi(hedef, kart))
            g["odemeler"].append(od)
            if not gecerli:
                continue
            tutar = _d(od.tutar)
            sonuc[kid]["odenen"] += tutar
            paylar = odeme_paylari.get(int(od.id), [])
            # İptal paylar aktif dağıtıma girmez; hepsi iptalse payı yok say.
            aktif_paylar = [
                p for p in paylar
                if not (p.iptal and not od.iptal)
            ]
            # Geçerli ekstreye kayıtlı ödeme o ekstreyi kapatır. Paylar eski
            # dönem bağlantısı bozulduğunda kimliği kurtarmak için kullanılır.
            # Tahsissiz (fazla_odeme) pay dönem borcundan düşülmez — aksi halde
            # bekleyen kredi (ör. 968,59) yanlışlıkla yeni dönemi kapatır.
            def _odeme_donemine_yaz(hedef_kesim: date, miktar: Decimal) -> Decimal:
                """Bağsız kalanı uygun döneme, dönem kalanını aşmadan yazar.

                Kesimi ödeme tarihinden sonra olan ve bu yüzden reddedilen taksit
                payı buraya gelmez. Yazılmayan tutar kullanılmamış kalır.
                """
                miktar = _d(miktar)
                if miktar <= SIFIR:
                    return SIFIR
                yaz_kesim = hedef_kesim
                if od.tarih is not None and yaz_kesim > od.tarih:
                    # Kesimden önceki bağsız ödeme, önceki kesilmiş ekstrenin açık
                    # kalanı varsa o ekstreyi kapatır. Önceki dönem kapalıysa
                    # ödeme, kaydedildiği henüz kesilmemiş dönemi azaltır.
                    onceki = KrediKartiEkstreService.odeme_aninda_kesim(od.tarih, kart)
                    onceki_g = sonuc[kid]["donemler"].get(onceki)
                    onceki_kalan = SIFIR
                    if onceki_g is not None:
                        onceki_kalan = max(
                            SIFIR, _d(onceki_g["toplam"]) - _d(onceki_g["odenen"])
                        )
                    if onceki_kalan > SIFIR:
                        yaz_kesim = onceki
                gg = sonuc[kid]["donemler"].get(yaz_kesim)
                if gg is None:
                    gg = donem_al(
                        kid, KrediKartiEkstreService.kesim_donemi(yaz_kesim, kart)
                    )
                kalan_donem = max(SIFIR, _d(gg["toplam"]) - _d(gg["odenen"]))
                yazilan = min(miktar, kalan_donem)
                if yazilan <= SIFIR:
                    return SIFIR
                gg["odenen"] += yazilan
                gg["mahsup_odemeleri"].append((od, yazilan))
                # Dönem yazımı aynı dönem taksitlerinin kalanını da düşürür;
                # sonraki bağlantı aynı borcu ikinci kez kapatmaz.
                kalan_dagit = yazilan
                for tid in gg.get("taksit_ids") or []:
                    if kalan_dagit <= SIFIR:
                        break
                    bag = taksit_donemleri.get(int(tid))
                    if bag is None:
                        continue
                    taksit_tutari = bag[2]
                    acik = max(SIFIR, taksit_tutari - taksit_odenen.get(int(tid), SIFIR))
                    pay = min(kalan_dagit, acik)
                    if pay <= SIFIR:
                        continue
                    taksit_odenen[int(tid)] = taksit_odenen.get(int(tid), SIFIR) + pay
                    kalan_dagit -= pay
                return yazilan

            uygulanan = SIFIR
            if not aktif_paylar:
                # Bağsız ödeme: aynı ödemede daha önce kabul edilen pay yoktur.
                # Dönem sırası tarih + kimliktir; sonraki ödeme aynı kalanı ikinci kez kapatmaz.
                uygulanan = _odeme_donemine_yaz(hedef, tutar)
                odeme_uygulanan[int(od.id)] = uygulanan
                continue
            # Bir ödeme payı varsa eski ekstre tarihi değil, bağlı taksitin gerçek
            # dönemi belirleyicidir. Kayıtlı fazla_odeme geçerli bağı kesmez.
            # Ödeme tarihinden SONRA kesilen döneme erken mahsup yok.
            kalan_odeme = tutar
            reddedilen = SIFIR
            for pay in aktif_paylar:
                tid = int(pay.taksit_id)
                bag = taksit_donemleri.get(tid)
                if bag is None or bag[0] != kid:
                    continue
                _, taksit_donemi, taksit_tutari = bag
                taksit_kesim = taksit_donemi.get("kesim_tarihi")
                if (
                    od.tarih is not None
                    and isinstance(taksit_kesim, date)
                    and taksit_kesim > od.tarih
                ):
                    # Gelecek taksit kapanmaz. Pay, günün geçerli bağlarından
                    # sonra ödeme gününde kesimi gelmiş açık borca ayrılır.
                    red_pay = min(kalan_odeme, max(SIFIR, _d(pay.tutar)))
                    kalan_odeme -= red_pay
                    reddedilen += red_pay
                    continue
                donem_kalan = max(
                    SIFIR, _d(taksit_donemi["toplam"]) - _d(taksit_donemi["odenen"])
                )
                sayilan = min(
                    kalan_odeme,
                    max(SIFIR, _d(pay.tutar)),
                    max(SIFIR, taksit_tutari - taksit_odenen.get(tid, SIFIR)),
                    donem_kalan,
                )
                if sayilan > SIFIR:
                    taksit_odenen[tid] = taksit_odenen.get(tid, SIFIR) + sayilan
                    taksit_donemi["odenen"] += sayilan
                    taksit_donemi["mahsup_odemeleri"].append((od, sayilan))
                    kalan_odeme -= sayilan
                    uygulanan += sayilan
            # Yalnız bağlanmamış kalan, dönem borcunu aşmadan hedefe yazılır.
            uygulanan += _odeme_donemine_yaz(hedef, kalan_odeme)
            odeme_uygulanan[int(od.id)] = _d(uygulanan)
            if reddedilen > SIFIR:
                red_bekleyen.append((od, kid, reddedilen))
        reddedilenleri_uygula()
        for kid, kv in sonuc.items():
            kabul = {}
            for tid, odenen in taksit_odenen.items():
                bag = taksit_donemleri.get(int(tid))
                if bag is not None and bag[0] == kid:
                    kabul[int(tid)] = _d(odenen)
            kv["taksit_kabul"] = kabul
            kv["odeme_uygulanan"] = {
                oid: tut for oid, tut in odeme_uygulanan.items()
            }
        for e in session.scalars(select(KrediKartiEkstre)
                                 .where(KrediKartiEkstre.kredi_karti_id.in_(list(kartlar)))).all():
            kid = int(e.kredi_karti_id)
            kart = kartlar[kid]
            # Vade sızıntısı ekstre satırları dönem anahtarı / manuel son ödeme taşımaz
            if (
                KrediKartiEkstreService.kesim_gunu(kart) is not None
                and not KrediKartiEkstreService.kesim_gecerli_mi(e.kesim_tarihi, kart)
            ):
                continue
            g = sonuc[kid]["donemler"].get(e.kesim_tarihi)
            if g is not None:
                g["ekstre_id"] = e.id
                # Bankanın bildirdiği gerçek son ödeme — kural hesabını ezmez.
                # Kesim gününe eşit/öncesi düşen manuel tarih geçersiz (taksit vtarih / kesim
                # günü sızıntısı): son ödeme kesimden SONRA olmalı; yok say, kural uygulanır.
                if (
                    getattr(e, "son_odeme_manuel", False)
                    and KrediKartiEkstreService.son_odeme_dogrulanmis_mi(
                        e.kesim_tarihi, e.son_odeme_tarihi
                    )
                ):
                    g["son_odeme_tarihi"] = e.son_odeme_tarihi
                    g["son_odeme_manuel"] = True
                    # Özet / dönem dağılımı ile hareket satırları aynı son ödemeyi göstersin
                    for sat in g.get("satirlar") or []:
                        sat["son_odeme_tarihi"] = e.son_odeme_tarihi
                elif (
                    getattr(e, "son_odeme_manuel", False)
                    and e.son_odeme_tarihi is not None
                    and not KrediKartiEkstreService.son_odeme_dogrulanmis_mi(
                        e.kesim_tarihi, e.son_odeme_tarihi
                    )
                ):
                    g["son_odeme_manuel"] = False
                    # Dönem sözlüğündeki kural tarihi korunur; geçersiz manuel uygulanmaz
            if g is not None:
                g["banka_referans_borc"] = getattr(e, "banka_referans_borc", None)
                g["banka_odeme_belgesi"] = (getattr(e, "banka_odeme_belgesi", None) or "").strip()
        from database.kk_kesim_ayari_service import ayarlari_oku, son_odeme_katmani

        for kid, kv in sonuc.items():
            ayarlar = ayarlari_oku(session, int(kid))
            for kesim, g in kv["donemler"].items():
                ayar = ayarlar.get(kesim)
                if ayar is None:
                    continue
                if ayar.banka_kesim is not None:
                    g["banka_kesim_tarihi"] = ayar.banka_kesim
                    if ayar.banka_kesim != kesim:
                        g["donem_bitis"] = ayar.banka_kesim
                son = son_odeme_katmani(session, int(kid), kesim, g.get("son_odeme_tarihi"))
                if son is not None:
                    g["son_odeme_tarihi"] = son

        try:
            from database.banka_dekont_service import BankaDekontService

            for kid, _eid, dtutar, kesim, belge, dtarih, dekont_id in BankaDekontService.donem_tahsisleri(
                session, tarih=tarih
            ):
                if kid not in sonuc:
                    continue
                g = sonuc[kid]["donemler"].get(kesim)
                if g is None:
                    continue
                g["odenen"] = _d(g.get("odenen")) + dtutar
                g["dekontla_kapanan"] = _d(g.get("dekontla_kapanan") or 0) + dtutar
                sonuc[kid]["odenen"] = _d(sonuc[kid].get("odenen")) + dtutar
                g.setdefault("dekont_kapatmalari", []).append(
                    {
                        "dekont_id": dekont_id,
                        "belge_no": belge,
                        "tarih": dtarih,
                        "tutar": dtutar,
                        "kapatma_sebebi": "Dekont ile kapandı",
                    }
                )
        except Exception:
            pass

        tum_satirlar = [
            s
            for k in sonuc.values()
            for s in [x for g in k["donemler"].values() for x in g["satirlar"]]
            + k["belirsiz_satirlar"]
        ]
        gko_ids = {s["gider_kart_odeme_id"] for s in tum_satirlar if s["gider_kart_odeme_id"]}
        metin = {}
        if gko_ids:
            from database.gider_kart_odeme_service import kaynak_metinleri

            metin = kaynak_metinleri(session, gko_ids)
        from database.kk_cari_cozucu import satirlar_cari_coz

        satirlar_cari_coz(session, tum_satirlar)
        for k in sonuc.values():
            for g in k["donemler"].values():
                g["toplam"] = _d(g["toplam"])
                g["odenen"] = _d(g["odenen"])
                # ODENDI satır tutarı (görünüm/kapanan ayrımı için; brüt/kalan değişmez).
                # Dönem brütünden düşülmez — asof T'de taksit.durum tarihsel değil;
                # aksi halde 09.12'de bugün ODENDI olan borç yanlışlıkla sıfırlanır.
                kapali = SIFIR
                for sat in g.get("satirlar") or []:
                    if (sat.get("taksit_durum") or "").upper() != "ODENDI":
                        continue
                    kapali += max(SIFIR, _d(sat.get("tutar") or sat.get("etki") or 0))
                g["kapali_odendi_toplam"] = _d(kapali)
                g["net"] = _d(g["toplam"] - g["odenen"])
                g["kalan"] = max(g["net"], SIFIR)
                ref = g.get("banka_referans_borc")
                belge = (g.get("banka_odeme_belgesi") or "").strip()
                belge_top = SIFIR
                if belge:
                    for gg in k["donemler"].values():
                        for od in gg["odemeler"]:
                            if not KrediKartiEkstreService._odeme_gecerli(od, tarih):
                                continue
                            anahtar = (getattr(od, "finans_belge_no", None) or od.belge_no or "").strip()
                            if _kapama_belgesi_mi(anahtar, belge):
                                belge_top += _d(od.tutar)
                ayr = KrediKartiEkstreService.banka_ekstre_kapama(
                    pc_harcama=g["toplam"],
                    kesime_bagli_odeme=g["odenen"],
                    banka_referans=None if ref is None else _d(ref),
                    belge_odeme_toplam=belge_top,
                )
                g["eslesen_pay"] = ayr["eslesen"]
                if ref is not None:
                    g["kalan"] = ayr["odeme_yuku"]
                    g["eslesme_bekleyen"] = ayr["eslesme_bekleyen"]
                    g["banka_kapandi"] = ayr["banka_kapandi"]
                    g["pc_fark"] = ayr["pc_fark"]
                else:
                    g["eslesme_bekleyen"] = SIFIR
                    g["banka_kapandi"] = False
                    g["pc_fark"] = SIFIR
            # Kullanılmamış tutar, ödeme tutarı eksi bu hesapta kabul edilen paydır.
            # Kayıtlı fazla_odeme ayrı bir ikinci kapama veya tavan değildir.
            k["toplam_borc"] = _d(k["harcama"] - k["odenen"])
            kullanilmayan: dict[str, dict] = {}
            for g in k["donemler"].values():
                for od in g["odemeler"]:
                    if not KrediKartiEkstreService._odeme_gecerli(od, tarih):
                        continue
                    uygulanan = _d(odeme_uygulanan.get(int(od.id), SIFIR))
                    fazla = _d(_d(od.tutar) - uygulanan)
                    if fazla <= 0:
                        continue
                    anahtar = (getattr(od, "finans_belge_no", None) or od.belge_no or "").strip()
                    kayit = kullanilmayan.get(anahtar)
                    if kayit is None:
                        kayit = {
                            "belge_no": anahtar,
                            "tarih": od.tarih,
                            "tutar": SIFIR,
                            "kart_borcundan_dusulmez": True,
                        }
                        kullanilmayan[anahtar] = kayit
                    kayit["tutar"] = _d(kayit["tutar"] + fazla)
            k["kullanilmayan_odeme"] = list(kullanilmayan.values())
            k["kullanilmayan_odeme_toplam"] = _d(sum((x["tutar"] for x in k["kullanilmayan_odeme"]), SIFIR))
            for s in [x for g in k["donemler"].values() for x in g["satirlar"]] + k["belirsiz_satirlar"]:
                if s["gider_kart_odeme_id"]:
                    s["kaynak_gider"] = metin.get(int(s["gider_kart_odeme_id"]), "")
        return sonuc

    @staticmethod
    def borc_ozeti_hesapla(
        veri: dict,
        *,
        bugun: date | None = None,
        kesim: date | None = None,
        session=None,
        limit_oz: dict | None = None,
        limit_tarih: date | None = None,
    ) -> dict:
        """``donem_borclari`` kart kaydından ekranlarda gösterilen tutarlar ve limit bilgisi.

        Doc5: toplam borç, ekstre kalan (kesilmiş), gelecek taksit (kesilmemiş),
        gecikmiş (son ödeme geçmiş + kalan > 0), kullanılabilir limit.

        Kullanılan / kullanılabilir limit ``kk_limit_service`` tek kaynağından gelir
        (bağlı hesap ledger + plan-only; taksit çift sayılmaz).

        ``limit_tarih`` yalnız açık as-of sorgu için verilir; ``bugun`` (ekstre kesim
        ayrımı) limit hesabına taşınmaz — aksi halde güncel görünüm yanlışlıkla
        plan_asof'a düşüp ledger borcunu yok sayar.
        """
        bugun = bugun or date.today()
        kart = veri["kart"]
        kesilmis = sum((g["kalan"] for k, g in veri["donemler"].items() if k <= bugun), SIFIR)
        kesilmemis = sum((g["kalan"] for k, g in veri["donemler"].items() if k > bugun), SIFIR)
        gecikmis = SIFIR
        for _k, g in veri["donemler"].items():
            kalan = _d(g.get("kalan"))
            if kalan <= 0:
                continue
            son = g.get("son_odeme_tarihi")
            if son is not None and son < bugun:
                gecikmis += kalan
        ozet = {
            "kredi_karti_id": int(kart.id),
            "kart_adi": kart.kart_adi,
            "para_birimi": (getattr(kart, "para_birimi", None) or "TRY").upper(),
            "toplam_borc": _d(veri["toplam_borc"]),
            "kesilmis_kalan": _d(kesilmis),
            "bu_ekstrede_kalan": (veri["donemler"][kesim]["kalan"]
                                  if kesim is not None and kesim in veri["donemler"] else None),
            "kesilmemis": _d(kesilmemis),
            "gecikmis": _d(gecikmis),
            "belirsiz": _d(veri["belirsiz"]),
            "kesim_gunu_tanimli": KrediKartiEkstreService.kesim_gunu(kart) is not None,
            "son_odeme_tanimli": KrediKartiEkstreService.son_odeme_bilinir(kart),
            # Taksite bağlanmamış fazla. Kart bakiyesi ödemeyle zaten net; buradan tekrar düşülmez.
            "kullanilmayan_odeme": list(veri.get("kullanilmayan_odeme") or []),
            "kullanilmayan_odeme_toplam": _d(veri.get("kullanilmayan_odeme_toplam") or 0),
            "eslesme_bekleyen": _d(sum(
                (_d(g.get("eslesme_bekleyen")) for g in veri["donemler"].values()), SIFIR
            )),
        }
        from database.kk_limit_service import borc_ozetine_limit_kat, limit_kullanimi

        if limit_oz is None:
            if session is not None:
                limit_oz = limit_kullanimi(
                    int(kart.id), tarih=limit_tarih, session=session, plan_veri=veri
                )
            else:
                # Oturumsuz çağrı: yalnız plan (geriye uyum); kart_borc_ozeti session ile çağırır
                limit = _d(getattr(kart, "kart_limiti", None))
                tanimli = limit_tanimli(limit)
                kullanilan = max(SIFIR, _d(veri["toplam_borc"]))
                limit_oz = {
                    "kullanilan": kullanilan,
                    "kullanilabilir": _d(limit - kullanilan) if tanimli else None,
                    "limit": limit if tanimli else None,
                    "limit_tanimli": tanimli,
                    "limit_asimi": _d(kullanilan - limit) if tanimli and kullanilan > limit else SIFIR,
                    "fazla_odeme": SIFIR,
                    "kullanim_yuzde": None,
                    "hesaplanan_kullanilabilir": _d(limit - kullanilan) if tanimli else None,
                    "kaynak": "plan",
                    "uyari": None,
                    "plan_borc": kullanilan,
                    "hesap_borc": None,
                    "plan_only_borc": SIFIR,
                    "etiket_kullanilabilir": (
                        "Hesaplanan kullanılabilir limit" if tanimli else "Limit tanımlanmamış"
                    ),
                }
        return borc_ozetine_limit_kat(ozet, limit_oz)

    @staticmethod
    def kart_borc_ozeti(kredi_karti_id: int, *, tarih: date | None = None, kesim: date | None = None,
                        session=None) -> dict:
        """Tek kartın toplam borcu, kullanılan / kullanılabilir limiti (limit 0/boş → tanımsız)."""
        if session is None:
            KrediKartiEkstreService.schema_hazirla()
            with get_session() as s:
                return KrediKartiEkstreService.kart_borc_ozeti(kredi_karti_id, tarih=tarih, kesim=kesim, session=s)
        veri = KrediKartiEkstreService.donem_borclari(session, tarih=tarih, kart_ids=[int(kredi_karti_id)])
        if int(kredi_karti_id) not in veri:
            raise ValueError("Kredi kartı bulunamadı.")
        return KrediKartiEkstreService.borc_ozeti_hesapla(
            veri[int(kredi_karti_id)],
            bugun=tarih or date.today(),
            kesim=kesim,
            session=session,
            limit_tarih=tarih,
        )

    @staticmethod
    def kart_borc_ozetleri(kart_ids, *, tarih: date | None = None, session=None) -> dict[int, dict]:
        """Birden fazla kartın borç özetini tek dönem hesabıyla üretir."""
        ids = [int(k) for k in kart_ids]
        if not ids:
            return {}
        if session is None:
            KrediKartiEkstreService.schema_hazirla()
            with get_session() as s:
                return KrediKartiEkstreService.kart_borc_ozetleri(ids, tarih=tarih, session=s)
        veri = KrediKartiEkstreService.donem_borclari(
            session, tarih=tarih, kart_ids=ids, sema_hazirla=False
        )
        bugun = tarih or date.today()
        sonuc = {}
        for kid in ids:
            if kid not in veri:
                continue
            sonuc[kid] = KrediKartiEkstreService.borc_ozeti_hesapla(
                veri[kid],
                bugun=bugun,
                session=session,
                limit_tarih=tarih,
            )
        return sonuc

    @staticmethod
    def gelecek_donem_ozeti(
        kredi_karti_id: int,
        *,
        bugun: date | None = None,
        max_donem: int = 0,
    ) -> list[dict[str, Any]]:
        """Kalan planlı taksitleri ekstre dönemlerine dağıtır (salt okunur; evrak üretmez).

        ``max_donem`` 0 → son taksite kadar; >0 → en fazla N gelecek dönem (varsayılan UI: 12).
        Henüz oluşmamış faiz/masraf üretilmez. Dönem borcu / limit ayrı kavramlardır.
        """
        KrediKartiEkstreService.schema_hazirla()
        bugun = bugun or date.today()
        with get_session() as session:
            kart = session.get(KrediKartiTanimi, int(kredi_karti_id))
            if kart is None:
                raise ValueError("Kredi kartı bulunamadı.")
            veri = KrediKartiEkstreService.donem_borclari(
                session, kart_ids=[int(kredi_karti_id)]
            ).get(int(kredi_karti_id))
            if not veri:
                return []
            satirlar: list[dict[str, Any]] = []
            for kesim, g in sorted(veri["donemler"].items(), key=lambda x: x[0]):
                plan_satir = [
                    s
                    for s in (g.get("satirlar") or [])
                    if (s.get("taksit_durum") or "").upper()
                    in ("BEKLIYOR", "PLANLANDI", "KARTA_ISLENDI")
                ]
                # Yalnız henüz ödenmemiş / kalan plan
                kalan_satir = []
                for s in plan_satir:
                    if (s.get("taksit_durum") or "").upper() == "ODENDI":
                        continue
                    kalan_satir.append(s)
                if not kalan_satir and kesim < bugun:
                    continue
                # Gelecek veya henüz kesilmemiş dönemler (+ son kesilen açık dönem)
                toplam = sum((_d(s.get("tutar")) for s in kalan_satir), SIFIR)
                if toplam == 0 and kesim < bugun:
                    continue
                kesin = kesim <= bugun
                satirlar.append(
                    {
                        "kesim_tarihi": kesim,
                        "donem_baslangic": g.get("donem_baslangic"),
                        "donem_bitis": g.get("donem_bitis") or kesim,
                        "son_odeme_tarihi": g.get("son_odeme_tarihi"),
                        "taksit_sayisi": len(kalan_satir),
                        "planli_borc": toplam,
                        "kesin": kesin,
                        "etiket": (
                            "Kesilmiş dönem"
                            if kesin
                            else "Gelecek / kesilmemiş dönem"
                        ),
                    }
                )
            if max_donem and max_donem > 0:
                # İlk ekranda: bugünden önceki en son + sonraki (max_donem-1)
                gecmis = [s for s in satirlar if s["kesim_tarihi"] <= bugun]
                gelecek = [s for s in satirlar if s["kesim_tarihi"] > bugun]
                son_kesilen = gecmis[-1:] if gecmis else []
                satirlar = son_kesilen + gelecek[: max(0, int(max_donem) - len(son_kesilen))]
            return satirlar

    @staticmethod
    def limit_kontrol(
        session,
        kart: KrediKartiTanimi,
        ek_tutar,
        *,
        islem_tarihi: date | None = None,
    ) -> None:
        """Yeni harcama (``ek_tutar``, henüz kaydedilmemiş) limiti aşarsa hata; limit tanımsızsa kontrol yapılmaz.

        Geçmiş tarihli kayıt tamamlamada tahsissiz/bekleyen ödeme kredisi (``fazla_odeme`` /
        kullanilmayan) dikkate alınır: bankada olmuş harcamayı, FIFO henüz işlemeden
        anlık kullanılabilir yetersiz diye engelleme.
        """
        ek = _d(ek_tutar)
        if ek <= 0:
            return
        oz = KrediKartiEkstreService.kart_borc_ozeti(int(kart.id), session=session)
        if not oz["limit_tanimli"]:
            return
        kullanilan = _d(oz["kullanilan"])
        limit = _d(oz["limit"])
        net = kullanilan + ek
        # Geçmiş işlem: bekleyen ödeme kredisi FIFO ile kapanacak sayılır
        if islem_tarihi is not None and islem_tarihi < date.today():
            bekleyen = _d(oz.get("kullanilmayan_odeme_toplam") or 0)
            net = max(SIFIR, net - bekleyen)
        if net > limit + Decimal("0.001"):
            from database.finans_service import _fmt

            raise ValueError(
                f"Kart limiti yetersiz. Limit {_fmt(oz['limit'])}, kullanılan {_fmt(oz['kullanilan'])}, "
                f"kullanılabilir {_fmt(oz['kullanilabilir'])}, tutar {_fmt(ek)}."
            )

    @staticmethod
    def kart_hesabi(session, kart: KrediKartiTanimi) -> FinansHesabi | None:
        """Kartın kredi kartı finans hesabı (borç bakiyesi).

        Önce ``bagli_hesap_id`` (kartın kendi hesabı); yoksa aynı banka kartındaki
        ilk ``KREDI_KARTI`` alt hesabı (eski tek-hesap düzeni).
        """
        if getattr(kart, "bagli_hesap_id", None):
            bagli = session.get(FinansHesabi, int(kart.bagli_hesap_id))
            if bagli is not None and (bagli.alt_hesap_turu or "").upper() == "KREDI_KARTI":
                return bagli
        return session.scalar(select(FinansHesabi).where(
            FinansHesabi.banka_karti_id == kart.banka_karti_id,
            FinansHesabi.alt_hesap_turu == "KREDI_KARTI").order_by(FinansHesabi.id))

    # --- Ekstre satırları ---

    @staticmethod
    def ekstreleri_hesapla(
        *,
        bugun: date | None = None,
        kredi_karti_id: int | None = None,
        odenenleri_dahil: bool = True,
        yaz: bool = True,
    ) -> list[dict[str, Any]]:
        """Tüm (veya tek) kart için ekstre ana satırları — mükerrersiz.

        ``yaz=False`` rapor okumasıdır: harcama ve ödeme ``bugun`` itibarıyladır,
        ekstre satırı oluşturmaz veya tutarını güncellemez.
        """
        KrediKartiEkstreService.schema_hazirla()
        bugun = bugun or date.today()
        sonuc: list[dict[str, Any]] = []
        with get_session() as session:
            from database.models.finans import BankaKarti

            veri = KrediKartiEkstreService.donem_borclari(
                session,
                kart_ids=[int(kredi_karti_id)] if kredi_karti_id else None,
                sadece_aktif=True,
                tarih=None if yaz else bugun,
            )
            for kid, kv in veri.items():
                kart = kv["kart"]
                ozet = KrediKartiEkstreService.borc_ozeti_hesapla(
                    kv, bugun=bugun, session=session
                )
                bk = session.get(BankaKarti, kart.banka_karti_id) if kart.banka_karti_id else None
                banka_adi = getattr(kart, "kart_bankasi", None) or (bk.banka_adi if bk else "") or ""
                for kesim, g in sorted(kv["donemler"].items()):
                    toplam, odenen, kalan = g["toplam"], g["odenen"], g["kalan"]
                    son_odeme = g["son_odeme_tarihi"]
                    kesin = kesim <= bugun
                    ekstre = None
                    if yaz:
                        ekstre = session.get(KrediKartiEkstre, g["ekstre_id"]) if g["ekstre_id"] else None
                    if yaz and ekstre is None:
                        ekstre = KrediKartiEkstre(
                            kredi_karti_id=kid, kesim_tarihi=kesim, donem_baslangic=g["donem_baslangic"],
                            donem_bitis=g["donem_bitis"], son_odeme_tarihi=son_odeme,
                            para_birimi=getattr(kart, "para_birimi", None) or "TRY")
                        session.add(ekstre)
                        session.flush()
                    if yaz and ekstre is not None:
                        ekstre.donem_baslangic = g["donem_baslangic"]
                        ekstre.donem_bitis = g["donem_bitis"]
                    if yaz and ekstre is not None and getattr(ekstre, "son_odeme_manuel", False) and ekstre.son_odeme_tarihi is not None:
                        if KrediKartiEkstreService.son_odeme_dogrulanmis_mi(
                            kesim, ekstre.son_odeme_tarihi
                        ):
                            son_odeme = ekstre.son_odeme_tarihi
                        else:
                            # Taksit vtarih'inin ekstre son ödemesine yazılması — geçersiz
                            son_odeme = g.get("son_odeme_tarihi") or KrediKartiEkstreService.son_odeme_hesapla(
                                kesim, kart
                            )
                            ekstre.son_odeme_manuel = False
                            ekstre.son_odeme_tarihi = son_odeme
                    elif yaz and ekstre is not None:
                        ekstre.son_odeme_tarihi = son_odeme
                    if g.get("banka_kapandi") and kalan <= 0:
                        durum = DURUM_ODENDI
                    else:
                        durum = KrediKartiEkstreService._durum_hesapla(
                            toplam, odenen, son_odeme, bugun=bugun, kesin=kesin)
                    if yaz and ekstre is not None:
                        ekstre.toplam_borc = toplam
                        ekstre.odenen = odenen
                        ekstre.kalan = max(kalan, SIFIR)
                        ekstre.durum = durum
                        ekstre.kesin = kesin
                        ekstre.guncelleme = datetime.now()
                    if not odenenleri_dahil and (durum == DURUM_ODENDI or kalan <= 0):
                        continue
                    # Kesimden önceki son ödeme geçersizdir (rapor dışı).
                    # Son ödeme tanımsızsa ekstre yine listelenir (EKSIK_BILGI); vade takvimi
                    # tüketicileri son_odeme_bilinir / due_date=None ile kendileri eleyebilir.
                    if son_odeme is not None and son_odeme < kesim:
                        continue
                    vade = son_odeme
                    etiket = "Kredi Kartı Ekstresi" if kesin else "Bekleyen Ekstre"
                    sonuc.append({
                        "ekstre_id": ekstre.id if ekstre is not None else g.get("ekstre_id"),
                        "obligation_key": KrediKartiEkstreService.obligation_key(kid, kesim),
                        "source_type": KAYNAK_KK_EKSTRE,
                        "source_id": f"{kid}:{kesim.isoformat()}",
                        "kredi_karti_id": kid,
                        "due_date": vade,
                        "payment_month": (vade.year, vade.month) if vade else None,
                        "kesim_tarihi": kesim,
                        "banka_kesim_tarihi": g.get("banka_kesim_tarihi") or kesim,
                        "donem_baslangic": g["donem_baslangic"],
                        "donem_bitis": g["donem_bitis"],
                        "son_odeme_tarihi": son_odeme,
                        "son_odeme_bilinir": vade is not None,
                        "aciklama": (
                            f"{kart.kart_adi}"
                            f"{(' •••• ' + kart.son_dort_hane) if kart.son_dort_hane else ''} "
                            f"— {g['donem_baslangic'].strftime('%d.%m.%Y')}–"
                            f"{g['donem_bitis'].strftime('%d.%m.%Y')}"
                        ).strip(),
                        "kaynak_etiket": etiket,
                        "banka_adi": banka_adi,
                        "kart_adi": kart.kart_adi,
                        "son_dort_hane": kart.son_dort_hane or "",
                        "belge_no": f"EKSTRE-{kid}-{kesim.isoformat()}",
                        "kategori": "Kredi kartı ekstresi",
                        "para_birimi": getattr(kart, "para_birimi", None) or "TRY",
                        "orijinal_tutar": toplam,
                        "tl_tutar": toplam,
                        "odenen": odenen,
                        "dekontla_kapanan": _d(g.get("dekontla_kapanan") or 0),
                        "odemeyle_kapanan": _d(odenen) - _d(g.get("dekontla_kapanan") or 0),
                        "dekont_kapatmalari": list(g.get("dekont_kapatmalari") or []),
                        "kalan": max(kalan, SIFIR),
                        "asgari_tutar": (
                            None
                            if getattr(ekstre, "asgari_tutar", None) is None
                            else _d(ekstre.asgari_tutar)
                        ),
                        "asgari_odenen": _d(getattr(ekstre, "asgari_odenen", None) or 0),
                        "anapara": SIFIR,
                        "faiz": SIFIR,
                        "masraf": SIFIR,
                        "certainty": "KESIN" if kesin else "TAHMINI",
                        "oncelik": "YUKSEK",
                        "durum": (
                            "ODENDI" if durum == DURUM_ODENDI
                            else "KISMEN_ODENDI" if durum == DURUM_KISMI
                            else "GECIKMIS" if durum == DURUM_GECIKMIS
                            else DURUM_EKSIK if durum == DURUM_EKSIK
                            else "PLANLANDI"
                        ),
                        "ekstre_durum": durum,
                        "kesin": kesin,
                        "eslesen_pay": _d(g.get("eslesen_pay")),
                        "eslesme_bekleyen": _d(g.get("eslesme_bekleyen")),
                        "banka_kapandi": bool(g.get("banka_kapandi")),
                        "pc_fark": _d(g.get("pc_fark")),
                        "banka_referans_borc": (
                            None if g.get("banka_referans_borc") is None else _d(g.get("banka_referans_borc"))
                        ),
                        "banka_odeme_belgesi": (g.get("banka_odeme_belgesi") or "").strip(),
                        "detay_satirlari": list(g["satirlar"]),
                        "kart_limiti": _d(getattr(kart, "kart_limiti", 0) or 0),
                        "kart_ozeti": {**ozet, "bu_ekstrede_kalan": max(kalan, SIFIR)},
                        "odemeler": [KrediKartiEkstreService._odeme_sozlugu(o) for o in g["odemeler"]],
                        "mahsup_odemeleri": KrediKartiEkstreService._mahsup_odemeleri(g),
                    })
            if yaz:
                session.flush()
            else:
                session.rollback()
        # due_date None (son ödeme tanımsız kart) sıralamada en sonda
        sonuc.sort(
            key=lambda s: (
                s["due_date"] is None,
                s["due_date"] or date.min,
                s.get("kart_adi") or "",
            )
        )
        return sonuc

    @staticmethod
    def _mahsup_odemeleri(donem: dict) -> list[dict]:
        toplamlar = {}
        for od, pay in donem["mahsup_odemeleri"]:
            kayit = toplamlar.setdefault(od.id, {
                **KrediKartiEkstreService._odeme_sozlugu(od), "odeme_belge_tutari": _d(od.tutar),
                "tutar": SIFIR,
            })
            kayit["tutar"] += pay
        return list(toplamlar.values())

    @staticmethod
    def _odeme_sozlugu(o: KrediKartiEkstreOdeme) -> dict:
        return {
            "id": o.id, "belge_no": o.belge_no, "tarih": o.tarih, "tutar": _d(o.tutar),
            "finans_hesap_id": o.finans_hesap_id, "dekont_no": o.dekont_no, "aciklama": o.aciklama,
            "kaynak": o.kaynak or "EKSTRE", "iptal": bool(o.iptal),
            "iptal_tarihi": o.iptal_islem_tarihi, "iptal_nedeni": o.iptal_nedeni,
            "iptal_kullanici": o.iptal_kullanici,
            "finans_belge_no": getattr(o, "finans_belge_no", None) or "",
            "fazla_odeme": _d(getattr(o, "fazla_odeme", None) or 0),
            "odeme_yontemi": getattr(o, "odeme_yontemi", None) or "",
        }

    @staticmethod
    def ekstre_detay(ekstre_id: int | None = None, *, source_id: str | None = None) -> dict:
        KrediKartiEkstreService.schema_hazirla()
        with get_session() as session:
            ekstre = None
            if ekstre_id:
                ekstre = session.get(KrediKartiEkstre, int(ekstre_id))
            elif source_id and ":" in source_id:
                kid_s, kesim_s = source_id.split(":", 1)
                ekstre = session.scalar(
                    select(KrediKartiEkstre).where(
                        KrediKartiEkstre.kredi_karti_id == int(kid_s),
                        KrediKartiEkstre.kesim_tarihi == date.fromisoformat(kesim_s),
                    )
                )
            if not ekstre:
                raise ValueError("Ekstre bulunamadı.")
            kart_id, kesim = ekstre.kredi_karti_id, ekstre.kesim_tarihi
        for h in KrediKartiEkstreService.ekstreleri_hesapla(kredi_karti_id=kart_id, odenenleri_dahil=True):
            if h.get("kesim_tarihi") == kesim:
                return h
        raise ValueError("Ekstre detayı hesaplanamadı.")

    @staticmethod
    def acik_ekstreler(kredi_karti_id: int) -> list[dict]:
        """Ödeme yapılabilecek (kalanı olan) ekstreler; virman / kasadan yatırma seçim listesi için."""
        return [h for h in KrediKartiEkstreService.ekstreleri_hesapla(
            kredi_karti_id=int(kredi_karti_id), odenenleri_dahil=False) if h["kalan"] > 0]

    @staticmethod
    def kart_hesabindan_kart(session, finans_hesap_id: int) -> KrediKartiTanimi | None:
        """Kredi kartı finans hesabına bağlı (aynı bankadaki) ilk aktif kart."""
        fh = session.get(FinansHesabi, int(finans_hesap_id))
        if fh is None or (fh.alt_hesap_turu or "").upper() != "KREDI_KARTI" or not fh.banka_karti_id:
            return None
        return session.scalar(select(KrediKartiTanimi).where(
            KrediKartiTanimi.banka_karti_id == fh.banka_karti_id).order_by(
            KrediKartiTanimi.aktif.desc(), KrediKartiTanimi.id))

    # --- Ödeme / iptal ---

    @staticmethod
    def _taksit_durumlarini_esitle(session, ekstre: KrediKartiEkstre, kart: KrediKartiTanimi) -> None:
        """Ekstre dönemindeki taksitlerin ödenme durumunu geçerli ödemelerden yeniden kurar.

        İade (eksi) satırları dönem borcunu azaltır; ödemeler ve iade alacağı taksitlere sırayla dağıtılır,
        kısmi paylar bağlantı tablosunda tutulur. Taksit yalnız tamamı karşılanınca ÖDENDİ olur.
        """
        session.flush()
        q = (select(KrediKartiOdemeTaksit).join(KrediKartiOdeme)
             .where(KrediKartiOdeme.kredi_karti_id == int(kart.id), KrediKartiOdeme.durum == "AÇIK",
                    KrediKartiOdemeTaksit.durum.in_(("BEKLIYOR", "KARTA_ISLENDI", "ODENDI")))
             .options(selectinload(KrediKartiOdemeTaksit.odeme))
             .order_by(KrediKartiOdeme.tarih, KrediKartiOdeme.id, KrediKartiOdemeTaksit.taksit_no,
                       KrediKartiOdemeTaksit.id))
        taksitler, alacak = [], SIFIR
        for t in session.scalars(q).all():
            donem = KrediKartiEkstreService.taksit_kesimi(t.odeme, t, kart)
            if donem is None or donem["kesim_tarihi"] != ekstre.kesim_tarihi:
                continue
            if _d(t.tutar) < 0:
                alacak += -_d(t.tutar)
            else:
                taksitler.append(t)
        kalan = {t.id: _d(t.tutar) for t in taksitler}

        def dagit(tutar: Decimal, odeme_id: int | None) -> None:
            for t in taksitler:
                if tutar <= 0:
                    break
                pay = min(kalan[t.id], tutar)
                if pay <= 0:
                    continue
                kalan[t.id] -= pay
                tutar -= pay
                if odeme_id is not None:
                    session.add(KrediKartiEkstreOdemeTaksit(ekstre_odeme_id=odeme_id, taksit_id=t.id, tutar=pay))

        odemeler = list(session.scalars(select(KrediKartiEkstreOdeme).where(
            KrediKartiEkstreOdeme.ekstre_id == ekstre.id).order_by(
            KrediKartiEkstreOdeme.tarih, KrediKartiEkstreOdeme.id)).all())
        gecerli = [o for o in odemeler if not o.iptal]
        if gecerli:
            for bag in session.scalars(select(KrediKartiEkstreOdemeTaksit).where(
                    KrediKartiEkstreOdemeTaksit.ekstre_odeme_id.in_([o.id for o in gecerli]),
                    KrediKartiEkstreOdemeTaksit.iptal.is_(False))).all():
                session.delete(bag)
            session.flush()
        # Bu ekstre dışındaki kapamalar durur; aynı taksit tutarı yeniden dağıtılmaz.
        if taksitler:
            for tid, top in session.execute(
                select(
                    KrediKartiEkstreOdemeTaksit.taksit_id,
                    func.sum(KrediKartiEkstreOdemeTaksit.tutar),
                ).where(
                    KrediKartiEkstreOdemeTaksit.taksit_id.in_([t.id for t in taksitler]),
                    KrediKartiEkstreOdemeTaksit.iptal.is_(False),
                ).group_by(KrediKartiEkstreOdemeTaksit.taksit_id)
            ).all():
                if int(tid) in kalan:
                    kalan[int(tid)] = max(SIFIR, kalan[int(tid)] - _d(top))
        dagit(alacak, None)
        for o in gecerli:
            dagit(_d(o.tutar), o.id)
        # Hareket belgesi borcun deftere yazıldığı anlamına gelir; taksit ödenmiş değildir.
        # Kısmi ödeme ve henüz kapanmamış gelecek taksit BEKLIYOR kalır. KARTA_ISLENDI
        # yalnız ayrıca yansıtılmış ve bu ödemeyle kapanmamış satırda korunmaz: ekstre
        # ödemesi kapanış durumunu yeniden kurar.
        for t in taksitler:
            if _d(kalan[t.id]) <= SIFIR:
                t.durum = "ODENDI"
            else:
                t.durum = "BEKLIYOR"
        donem_ids = {int(t.id) for t in taksitler}
        for t in session.scalars(q).all():
            if int(t.id) in donem_ids:
                continue
            if (t.durum or "").upper() != "KARTA_ISLENDI":
                continue
            odenen = _d(getattr(t, "odenen_tutar", None) or 0)
            if _d(odenen) >= _d(t.tutar) and _d(t.tutar) > 0:
                continue
            t.durum = "BEKLIYOR"
        session.flush()
        # Nakit avans: kalan anapara yalnız gerçek ODENDI ile düşer; faiz yeniden giderleşmez
        try:
            from database.nakit_avans_service import NakitAvansService

            NakitAvansService.ekstre_odeme_sonrasi_guncelle(
                session, kredi_karti_id=int(kart.id) if kart else None
            )
        except Exception:
            pass

    @staticmethod
    def odeme_fifo_dagit(
        session,
        kart: KrediKartiTanimi,
        tarih: date,
        tutar: Decimal,
    ) -> list[tuple[KrediKartiEkstre, Decimal, Decimal]]:
        """Ödemeyi kesimi ≤ ödeme tarihi olan açık dönemlere eski→yeni (FIFO) dağıtır.

        Öncelik: son ödeme/vade, eşitlikte kesim, sonra ekstre id.
        Dönüş: [(ekstre, uygulanan, fazla)]. Açık dönem yoksa ödeme günü ekstrene
        fazla olarak bağlanır (yeni borç üretilmez; kabuk ekstre tutulur).
        Yeniden dağıtımda çağıran, ilgili ödemeleri geçici iptal edip bu fonksiyonu
        çağırmalıdır ki kalan borç doğru görünsün.
        """
        from database.kk_vade_aktarim_service import KkVadeAktarimService

        tutar = _d(tutar)
        if tutar <= 0:
            return []
        # Açık session içinde şema ALTER/CREATE ikinci bağlantı kilidi üretmesin
        veri = KrediKartiEkstreService.donem_borclari(
            session, kart_ids=[int(kart.id)], tarih=tarih, sema_hazirla=False
        ).get(int(kart.id))
        kalan_odeme = tutar
        dagilim: list[tuple[KrediKartiEkstre, Decimal, Decimal]] = []
        if veri:
            sirali = sorted(
                veri["donemler"].items(),
                key=lambda kv: (
                    kv[1].get("son_odeme_tarihi") or kv[0],
                    kv[0],
                    int(kv[1].get("ekstre_id") or 0),
                ),
            )
            for kesim, g in sirali:
                if kesim > tarih or kalan_odeme <= 0:
                    continue
                kalan = _d(g.get("kalan"))
                if kalan <= 0:
                    continue
                pay = min(kalan_odeme, kalan)
                son = g.get("son_odeme_tarihi") or kesim
                ekstre_id = g.get("ekstre_id")
                ekstre = (
                    session.get(KrediKartiEkstre, int(ekstre_id))
                    if ekstre_id
                    else None
                )
                if ekstre is None:
                    ekstre = KkVadeAktarimService._ekstre_garanti(
                        session, kart, kesim, son
                    )
                dagilim.append((ekstre, pay, SIFIR))
                kalan_odeme -= pay
        if not dagilim:
            if KrediKartiEkstreService.kesim_gunu(kart) is not None:
                try:
                    donem = KrediKartiEkstreService.donem_bilgisi(tarih, kart)
                    kesim = donem["kesim_tarihi"]
                    son = donem.get("son_odeme_tarihi") or tarih
                except Exception:
                    kesim, son = tarih, tarih
            else:
                mevcut = session.scalars(
                    select(KrediKartiEkstre)
                    .where(KrediKartiEkstre.kredi_karti_id == int(kart.id))
                    .order_by(KrediKartiEkstre.kesim_tarihi.desc())
                ).first()
                if mevcut is not None and mevcut.kesim_tarihi <= tarih:
                    kesim, son = mevcut.kesim_tarihi, mevcut.son_odeme_tarihi or tarih
                else:
                    kesim, son = tarih, tarih
            ekstre = KkVadeAktarimService._ekstre_garanti(session, kart, kesim, son)
            dagilim.append((ekstre, tutar, tutar))
            return dagilim
        if kalan_odeme > 0:
            e, p, _f = dagilim[-1]
            dagilim[-1] = (e, p + kalan_odeme, kalan_odeme)
        return dagilim

    @staticmethod
    def serbest_odeme_onizle(
        *,
        kredi_karti_id: int,
        tutar,
        tarih: date | None = None,
    ) -> dict:
        """Serbest ödeme FIFO önizlemesi — mali kayıt yazmaz."""
        tarih = tarih or date.today()
        tutar = _d(tutar, minimum=Decimal("0.01"))
        with get_session() as s:
            kart = s.get(KrediKartiTanimi, int(kredi_karti_id))
            if kart is None:
                raise ValueError("Kart bulunamadı.")
            dagilim = KrediKartiEkstreService.odeme_fifo_dagit(s, kart, tarih, tutar)
            dilimler = []
            tahsissiz = SIFIR
            for ekstre, pay, fazla in dagilim:
                tahsissiz += _d(fazla)
                dilimler.append(
                    {
                        "ekstre_id": int(ekstre.id),
                        "kesim_tarihi": ekstre.kesim_tarihi,
                        "son_odeme_tarihi": ekstre.son_odeme_tarihi,
                        "uygulanan": _d(pay) - _d(fazla),
                        "fazla": _d(fazla),
                        "pay": _d(pay),
                    }
                )
            return {
                "kredi_karti_id": int(kart.id),
                "kart_adi": kart.kart_adi,
                "tarih": tarih,
                "tutar": tutar,
                "dilimler": dilimler,
                "tahsissiz": tahsissiz,
                "baglanan": max(SIFIR, tutar - tahsissiz),
            }

    @staticmethod
    def serbest_odeme_yap(
        *,
        kredi_karti_id: int,
        tutar,
        tarih: date | None = None,
        hesap_adi: str | None = None,
        finans_hesap_id: int | None = None,
        dekont_no: str | None = None,
        aciklama: str | None = None,
        istek_anahtari: str | None = None,
        odeme_yontemi: str | None = None,
        atm_bankasi: str | None = None,
        atm_referans: str | None = None,
        bakiye_kontrol: bool = False,
        session=None,
        belge_no: str | None = None,
        kaynak_finans_belge_no: str | None = None,
        kaynak: str = "SERBEST",
    ) -> dict:
        """Karta serbest ödeme: açık ekstre zorunlu değil; FIFO ile eski borçlara dağıtır.

        Tek finans hareketi (kaynak çıkış + kart). Dilimler aynı ``finans_belge_no`` altında
        gruplanır; bağlanamayan pay ``fazla_odeme`` (tahsissiz) olarak kalır.
        ``kaynak_finans_belge_no`` verilirse yeni banka çıkışı yazılmaz (mevcut belgeye bağ).
        """
        yazma_zorunlu("finans_duzenleme")
        if not (
            yetki_var("finans_duzenleme")
            or yetki_var("odeme_durumu_goruntuleme")
            or yetki_var("finans_goruntuleme")
        ):
            raise PermissionError("Ekstre ödeme yetkiniz yok.")
        kaynak_deger = (kaynak or "SERBEST").strip().upper() or "SERBEST"
        if kaynak_deger not in ODEME_KAYNAKLARI:
            kaynak_deger = "SERBEST"
        if session is None:
            KrediKartiEkstreService.schema_hazirla()
        tarih = tarih or date.today()
        if tarih > date.today():
            raise ValueError("Ödeme tarihi gelecek olamaz.")
        if not finans_hesap_id and not (hesap_adi or "").strip() and not kaynak_finans_belge_no:
            raise ValueError("Ödemenin yapılacağı kasa veya banka hesabını seçin.")
        anahtar = (istek_anahtari or "").strip() or None
        odeme_tutari = _d(tutar, minimum=Decimal("0.01"))
        if odeme_tutari <= 0:
            raise ValueError("Ödeme tutarı sıfırdan büyük olmalıdır.")

        def yaz(s) -> dict:
            if anahtar:
                onceki = s.scalar(select(KrediKartiEkstreOdeme).where(
                    KrediKartiEkstreOdeme.istek_anahtari == anahtar))
                if onceki is not None:
                    return {
                        "belge_no": onceki.belge_no,
                        "tutar": _d(onceki.tutar),
                        "mevcut": True,
                        "odeme_id": onceki.id,
                        "finans_belge_no": onceki.finans_belge_no or onceki.belge_no,
                        "fazla_odeme": _d(getattr(onceki, "fazla_odeme", None) or 0),
                        "dilimler": [],
                    }
            kart = s.get(KrediKartiTanimi, int(kredi_karti_id))
            if not kart:
                raise ValueError("Kart bulunamadı.")
            hesap = None
            if finans_hesap_id:
                hesap = s.get(FinansHesabi, int(finans_hesap_id))
            elif (hesap_adi or "").strip():
                adaylar = list(s.scalars(select(FinansHesabi).where(
                    FinansHesabi.hesap_adi == hesap_adi.strip())).all())
                if len(adaylar) > 1:
                    raise ValueError("Aynı adda birden çok hesap var; hesabı listeden seçin.")
                hesap = adaylar[0] if adaylar else None
            if hesap is None and not kaynak_finans_belge_no:
                raise ValueError("Geçerli bir kasa veya banka hesabı seçin.")
            tur = (hesap.hesap_turu or "").upper() if hesap else "BANKA"
            alt = (hesap.alt_hesap_turu or "").upper() if hesap else "MEVDUAT"
            yontem = (odeme_yontemi or "").strip().upper()
            if not yontem:
                if tur == "KASA":
                    yontem = "BANKAMATIK"
                else:
                    yontem = "BANKA"
            if yontem == "BANKAMATIK" and hesap is not None and tur != "KASA":
                raise ValueError(
                    "Bankamatikten nakit yatırmada kaynak yalnız gerçek kasa / nakit hesabı olabilir."
                )
            if yontem == "BANKA" and hesap is not None:
                from database.models.finans import mevduat_kmh_turu_mu

                if not (mevduat_kmh_turu_mu(alt) or alt == "VADELI" or alt.startswith("VADELI")):
                    raise ValueError(
                        "Ekstre ödemesi yalnız kasa veya mevduat/KMH / vadeli banka hesabından yapılır."
                    )
            kart_hesap = KrediKartiEkstreService.kart_hesabi(s, kart)
            if kart_hesap is None:
                raise ValueError(f"{kart.kart_adi} bankasında kredi kartı hesabı bulunamadı.")
            if bakiye_kontrol and hesap is not None:
                from database.finans_service import FinansService

                FinansService.cikis_kontrol(hesap, odeme_tutari, hesap_etiket=hesap.hesap_adi)

            from database.finans_service import FinansService

            bno = belge_no or FinansService._finans_belge_no(s, "KKE")
            finans_bn = (kaynak_finans_belge_no or "").strip() or bno
            metin = (aciklama or "").strip() or f"{kart.kart_adi} serbest ödeme"
            if yontem == "BANKAMATIK":
                metin = (metin + " · ATM nakit").strip(" ·")
            # Tek mali hareket — mevcut kaynak belge varsa ikinci çıkış yok
            if not (kaynak_finans_belge_no or "").strip():
                for hid in (hesap.id, kart_hesap.id):
                    s.add(FinansHareketi(
                        hesap_id=hid, tarih=tarih, hareket_turu=HAREKET_EKSTRE_ODEME,
                        belge_no=bno, tutar=odeme_tutari, aciklama=metin,
                    ))
            else:
                # Eksik kart bacağı varsa tamamla
                mevcut_kart = s.scalar(select(FinansHareketi).where(
                    FinansHareketi.belge_no == finans_bn,
                    FinansHareketi.hesap_id == kart_hesap.id,
                    FinansHareketi.hareket_turu == HAREKET_EKSTRE_ODEME,
                ))
                if mevcut_kart is None:
                    s.add(FinansHareketi(
                        hesap_id=kart_hesap.id, tarih=tarih,
                        hareket_turu=HAREKET_EKSTRE_ODEME, belge_no=finans_bn,
                        tutar=odeme_tutari, aciklama=metin,
                    ))

            dagilim = KrediKartiEkstreService.odeme_fifo_dagit(
                s, kart, tarih, odeme_tutari
            )
            if not dagilim:
                raise ValueError("Ödeme dağıtımı üretilemedi.")
            dilim_ozet = []
            ana_id = None
            etkilenen: list[KrediKartiEkstre] = []
            for i, (ekstre, pay, fazla) in enumerate(dagilim):
                if i == 0:
                    dbno, ist = bno, anahtar
                else:
                    dbno = f"{bno}{_FIFO_DILIM_SONEK}{i + 1}"[:50]
                    ist = (f"{anahtar}{_FIFO_DILIM_SONEK}{i + 1}"[:64] if anahtar else None)
                    if ist and s.scalar(select(KrediKartiEkstreOdeme).where(
                            KrediKartiEkstreOdeme.istek_anahtari == ist)):
                        continue
                kayit = KrediKartiEkstreOdeme(
                    ekstre_id=ekstre.id,
                    belge_no=dbno,
                    tarih=tarih,
                    tutar=pay,
                    hesap_turu="KASA" if tur == "KASA" else (alt or "MEVDUAT"),
                    finans_hesap_id=int(hesap.id) if (hesap is not None and i == 0) else None,
                    kart_hesap_id=kart_hesap.id,
                    dekont_no=(dekont_no or "").strip() or None if i == 0 else None,
                    aciklama=(metin if i == 0 else f"{metin} · dilim {i + 1}")[:500],
                    finans_belge_no=finans_bn,
                    istek_anahtari=ist,
                    kaynak=kaynak_deger,
                    odeme_yontemi=yontem if i == 0 else None,
                    fazla_odeme=fazla,
                    atm_bankasi=(atm_bankasi or "").strip() or None if i == 0 else None,
                    atm_referans=(atm_referans or "").strip() or None if i == 0 else None,
                )
                s.add(kayit)
                s.flush()
                if i == 0:
                    ana_id = kayit.id
                dilim_ozet.append({
                    "belge_no": dbno,
                    "ekstre_id": int(ekstre.id),
                    "kesim_tarihi": ekstre.kesim_tarihi,
                    "tutar": _d(pay),
                    "fazla_odeme": _d(fazla),
                })
                etkilenen.append(ekstre)
            for ekstre in etkilenen:
                KrediKartiEkstreService._taksit_durumlarini_esitle(s, ekstre, kart)
            from database.muhasebe_entegrasyon import muhasebe_hook

            if ana_id is not None:
                muhasebe_hook("kk_ekstre_odeme_fisi", ana_id, session=s)
            tahsissiz = sum((_d(d["fazla_odeme"]) for d in dilim_ozet), SIFIR)
            return {
                "belge_no": bno,
                "tutar": odeme_tutari,
                "fazla_odeme": tahsissiz,
                "mevcut": False,
                "odeme_id": ana_id,
                "odeme_yontemi": yontem,
                "finans_belge_no": finans_bn,
                "dilimler": dilim_ozet,
                "kredi_karti_id": int(kart.id),
                "kaynak": kaynak_deger,
            }

        if session is not None:
            sonuc = yaz(session)
            _giris_onbellegini_birak()
            return sonuc
        try:
            with get_session() as s:
                sonuc = yaz(s)
        except IntegrityError:
            if not anahtar:
                raise
            with get_session() as s:
                onceki = s.scalar(select(KrediKartiEkstreOdeme).where(
                    KrediKartiEkstreOdeme.istek_anahtari == anahtar))
                if onceki is None:
                    raise
                sonuc = {
                    "belge_no": onceki.belge_no,
                    "tutar": _d(onceki.tutar),
                    "mevcut": True,
                    "odeme_id": onceki.id,
                    "finans_belge_no": onceki.finans_belge_no or onceki.belge_no,
                    "fazla_odeme": _d(getattr(onceki, "fazla_odeme", None) or 0),
                    "dilimler": [],
                }
        _giris_onbellegini_birak()
        return sonuc

    @staticmethod
    def fazla_fifo_uygula(
        *,
        kredi_karti_id: int,
        session=None,
    ) -> dict:
        """Tahsissiz ``fazla_odeme`` payını açık dönemlere FIFO ile bağlar; mali hareket yazmaz.

        Sonradan girilen geçmiş harcama açık kaldığında, aynı karttaki bekleyen ödeme
        kredisi en eski uygun borca dilim olarak bağlanır. Asıl ödeme toplamı ve
        FinansHareketi değişmez (dilim + ana tutar toplamı korunur).
        """
        yazma_zorunlu("finans_duzenleme")

        def calis(s) -> dict:
            kart = s.get(KrediKartiTanimi, int(kredi_karti_id))
            if kart is None:
                raise ValueError("Kart bulunamadı.")
            odemeler = list(s.scalars(
                select(KrediKartiEkstreOdeme)
                .join(KrediKartiEkstre, KrediKartiEkstreOdeme.ekstre_id == KrediKartiEkstre.id)
                .where(
                    KrediKartiEkstre.kredi_karti_id == int(kart.id),
                    KrediKartiEkstreOdeme.iptal.is_(False),
                    KrediKartiEkstreOdeme.fazla_odeme > 0,
                )
                .order_by(KrediKartiEkstreOdeme.tarih, KrediKartiEkstreOdeme.id)
            ).all())
            # Dilim satırlarını atla — yalnız ana / fazla taşıyan kayıtlar
            odemeler = [
                o for o in odemeler
                if _FIFO_DILIM_SONEK not in (o.belge_no or "")
            ]
            degisen = []
            for od in odemeler:
                fazla = _d(od.fazla_odeme or 0)
                if fazla <= 0:
                    continue
                # Bu ödemenin fazla payı yok sayılarak açık borçlara bak
                od.iptal = True
                s.flush()
                dagilim = KrediKartiEkstreService.odeme_fifo_dagit(
                    s, kart, od.tarih, fazla
                )
                od.iptal = False
                s.flush()
                uygulanan_dilimler = []
                kalan_fazla = fazla
                for ekstre, pay, f in dagilim:
                    baglanan = max(SIFIR, _d(pay) - _d(f))
                    if baglanan <= 0 or kalan_fazla <= 0:
                        continue
                    baglanan = min(baglanan, kalan_fazla)
                    # Aynı ekstreye bağlıysa yalnız fazla düş (paylar esitle ile büyür)
                    if int(ekstre.id) == int(od.ekstre_id):
                        od.fazla_odeme = _d(od.fazla_odeme) - baglanan
                        kalan_fazla -= baglanan
                        uygulanan_dilimler.append({
                            "ekstre_id": int(ekstre.id),
                            "kesim": str(ekstre.kesim_tarihi),
                            "tutar": str(baglanan),
                            "tur": "ayni_ekstre_fazla_dus",
                        })
                        continue
                    # Yeni dilim: ana tutardan ve fazladan düş
                    n = len(uygulanan_dilimler) + 2
                    dbno = f"{od.belge_no}{_FIFO_DILIM_SONEK}F{n}"[:50]
                    if s.scalar(select(KrediKartiEkstreOdeme).where(
                            KrediKartiEkstreOdeme.belge_no == dbno)):
                        dbno = f"{od.belge_no}{_FIFO_DILIM_SONEK}F{od.id}-{n}"[:50]
                    s.add(KrediKartiEkstreOdeme(
                        ekstre_id=ekstre.id,
                        belge_no=dbno,
                        tarih=od.tarih,
                        tutar=baglanan,
                        hesap_turu=od.hesap_turu,
                        finans_hesap_id=None,
                        kart_hesap_id=od.kart_hesap_id,
                        aciklama=f"{(od.aciklama or 'ödeme')[:460]} · fazla FIFO"[:500],
                        finans_belge_no=(od.finans_belge_no or od.belge_no),
                        istek_anahtari=None,
                        kaynak=od.kaynak or "EKSTRE",
                        fazla_odeme=SIFIR,
                    ))
                    od.tutar = _d(od.tutar) - baglanan
                    od.fazla_odeme = _d(od.fazla_odeme) - baglanan
                    kalan_fazla -= baglanan
                    uygulanan_dilimler.append({
                        "ekstre_id": int(ekstre.id),
                        "kesim": str(ekstre.kesim_tarihi),
                        "tutar": str(baglanan),
                        "belge": dbno,
                        "tur": "yeni_dilim",
                    })
                if not uygulanan_dilimler:
                    continue
                s.flush()
                # Etkilenen ekstrelerde taksit mahsuplarını yenile
                etkilenen_ids = {int(od.ekstre_id)} | {
                    int(d["ekstre_id"]) for d in uygulanan_dilimler
                }
                for eid in etkilenen_ids:
                    ek = s.get(KrediKartiEkstre, eid)
                    if ek is not None:
                        KrediKartiEkstreService._taksit_durumlarini_esitle(s, ek, kart)
                degisen.append({
                    "belge_no": od.belge_no,
                    "fazla_once": str(fazla),
                    "fazla_sonra": str(_d(od.fazla_odeme or 0)),
                    "tutar_sonra": str(_d(od.tutar)),
                    "dilimler": uygulanan_dilimler,
                })
            return {
                "kredi_karti_id": int(kart.id),
                "degisen_odeme": len(degisen),
                "detay": degisen,
            }

        if session is not None:
            sonuc = calis(session)
            _giris_onbellegini_birak()
            return sonuc
        with get_session() as s:
            sonuc = calis(s)
        _giris_onbellegini_birak()
        return sonuc

    @staticmethod
    def fifo_yeniden_dagit(
        *,
        kredi_karti_id: int,
        session=None,
        yalniz_serbest: bool = True,
    ) -> dict:
        """Karttaki otomatik FIFO (SERBEST) dilimlerini yeniden hesaplar; mali hareket yazmaz.

        Asıl ödeme tutarı/tarihi ve FinansHareketi korunur. Yalnız dilim ekstre bağları
        ve tutarları güncellenir. İki kez çalıştırmak mükerrer kayıt üretmez.
        """
        yazma_zorunlu("finans_duzenleme")

        def calis(s) -> dict:
            kart = s.get(KrediKartiTanimi, int(kredi_karti_id))
            if kart is None:
                raise ValueError("Kart bulunamadı.")
            odemeler = list(s.scalars(
                select(KrediKartiEkstreOdeme)
                .join(KrediKartiEkstre, KrediKartiEkstreOdeme.ekstre_id == KrediKartiEkstre.id)
                .where(
                    KrediKartiEkstre.kredi_karti_id == int(kart.id),
                    KrediKartiEkstreOdeme.iptal.is_(False),
                )
                .order_by(KrediKartiEkstreOdeme.tarih, KrediKartiEkstreOdeme.id)
            ).all())
            # finans_belge_no → grup (önce tüm geçerli ödemeler)
            gruplar: dict[str, list] = {}
            for o in odemeler:
                key = (o.finans_belge_no or o.belge_no or "").strip()
                if not key:
                    continue
                gruplar.setdefault(key, []).append(o)
            if yalniz_serbest:
                # Serbest motor + FIFO dilimli gruplar (kaynak EKSTRE/Evo köprüsü hariç tutulabilir)
                filt: dict[str, list] = {}
                for key, grp in gruplar.items():
                    kaynaklar = {(o.kaynak or "") for o in grp}
                    dilimli = any(_FIFO_DILIM_SONEK in (o.belge_no or "") for o in grp)
                    if "SERBEST" in kaynaklar or dilimli and kaynaklar & {
                        "SERBEST", "KASADAN_BANKAYA", "VIRMAN", "BANKAMATIK", ""
                    }:
                        filt[key] = grp
                    elif kaynaklar <= {"SERBEST", "KASADAN_BANKAYA", "VIRMAN", "BANKAMATIK"}:
                        # Tek dilim serbest/kasa/virman — yeniden dağıtıma aday
                        if "SERBEST" in kaynaklar or kaynaklar & {
                            "KASADAN_BANKAYA", "VIRMAN", "BANKAMATIK"
                        }:
                            # Yalnız SERBEST tek dilimleri otomatik yeniden dağıt
                            if "SERBEST" in kaynaklar:
                                filt[key] = grp
                gruplar = filt
            degisen = []
            for fb, grp in sorted(
                gruplar.items(),
                key=lambda kv: (min(o.tarih for o in kv[1]), min(int(o.id) for o in kv[1])),
            ):
                grp = sorted(grp, key=lambda o: (o.tarih, int(o.id)))
                tarih = grp[0].tarih
                toplam = sum((_d(o.tutar) for o in grp), SIFIR)
                if toplam <= 0:
                    continue
                eski_ozet = [
                    (int(o.ekstre_id), _d(o.tutar), _d(o.fazla_odeme or 0))
                    for o in grp
                ]
                # Geçici iptal → kalan borç bu grup olmadan hesaplanır
                for o in grp:
                    o.iptal = True
                s.flush()
                yeni = KrediKartiEkstreService.odeme_fifo_dagit(s, kart, tarih, toplam)
                for o in grp:
                    o.iptal = False
                s.flush()
                yeni_ozet = [
                    (int(e.id), _d(pay), _d(fazla)) for e, pay, fazla in yeni
                ]
                if eski_ozet == yeni_ozet:
                    continue
                ana = next(
                    (o for o in grp if _FIFO_DILIM_SONEK not in (o.belge_no or "")),
                    grp[0],
                )
                for o in grp:
                    if int(o.id) == int(ana.id):
                        continue
                    for bag in s.scalars(select(KrediKartiEkstreOdemeTaksit).where(
                            KrediKartiEkstreOdemeTaksit.ekstre_odeme_id == o.id)).all():
                        s.delete(bag)
                    s.delete(o)
                s.flush()
                etkilenen_ekstre = set()
                for i, (ekstre, pay, fazla) in enumerate(yeni):
                    if i == 0:
                        ana.ekstre_id = ekstre.id
                        ana.tutar = pay
                        ana.fazla_odeme = fazla
                        ana.tarih = tarih
                        etkilenen_ekstre.add(ekstre)
                        continue
                    dbno = f"{ana.belge_no}{_FIFO_DILIM_SONEK}{i + 1}"[:50]
                    ist = None
                    if ana.istek_anahtari:
                        ist = f"{ana.istek_anahtari}{_FIFO_DILIM_SONEK}{i + 1}"[:64]
                    s.add(KrediKartiEkstreOdeme(
                        ekstre_id=ekstre.id,
                        belge_no=dbno,
                        tarih=tarih,
                        tutar=pay,
                        hesap_turu=ana.hesap_turu,
                        finans_hesap_id=None,
                        kart_hesap_id=ana.kart_hesap_id,
                        aciklama=f"{(ana.aciklama or 'serbest ödeme')[:480]} · dilim {i + 1}",
                        finans_belge_no=fb,
                        istek_anahtari=ist,
                        kaynak="SERBEST",
                        fazla_odeme=fazla,
                    ))
                    etkilenen_ekstre.add(ekstre)
                s.flush()
                for ekstre in etkilenen_ekstre:
                    KrediKartiEkstreService._taksit_durumlarini_esitle(s, ekstre, kart)
                degisen.append({
                    "finans_belge_no": fb,
                    "tutar": str(toplam),
                    "eski": [(e, str(t), str(f)) for e, t, f in eski_ozet],
                    "yeni": [(e, str(t), str(f)) for e, t, f in yeni_ozet],
                })
            return {
                "kredi_karti_id": int(kart.id),
                "degisen_grup": len(degisen),
                "detay": degisen,
            }

        if session is not None:
            sonuc = calis(session)
            _giris_onbellegini_birak()
            return sonuc
        with get_session() as s:
            sonuc = calis(s)
        _giris_onbellegini_birak()
        return sonuc

    @staticmethod
    def odeme_yap(
        *,
        ekstre_id: int,
        tutar,
        tarih: date | None = None,
        hesap_adi: str | None = None,
        finans_hesap_id: int | None = None,
        dekont_no: str | None = None,
        aciklama: str | None = None,
        tamami: bool = False,
        istek_anahtari: str | None = None,
        kaynak: str = "EKSTRE",
        odeme_yontemi: str | None = None,
        atm_bankasi: str | None = None,
        atm_referans: str | None = None,
        bakiye_kontrol: bool = False,
        session=None,
        belge_no: str | None = None,
    ) -> dict:
        """Ekstre ödemesi: ödeme hesabından çıkış + kart hesabındaki borcu azaltan hareket (aynı belge),
        ekstre ödemesi kaydı, taksit eşleştirmesi ve muhasebe fişi tek işlemde.

        ``istek_anahtari`` ile tekrarlanan istek yeni kayıt üretmez. ``session`` verilirse (virman /
        kasadan yatırma) çağıranın işlemi içinde yazılır ve detay yeniden hesaplanmaz.
        """
        yazma_zorunlu("finans_duzenleme")
        if not (
            yetki_var("finans_duzenleme")
            or yetki_var("odeme_durumu_goruntuleme")
            or yetki_var("finans_goruntuleme")
        ):
            raise PermissionError("Ekstre ödeme yetkiniz yok.")
        if kaynak not in ODEME_KAYNAKLARI:
            raise ValueError("Geçersiz ödeme kaynağı.")
        if session is None:
            KrediKartiEkstreService.schema_hazirla()
        tarih = tarih or date.today()
        if tarih > date.today():
            raise ValueError("Ödeme tarihi gelecek olamaz.")
        if not finans_hesap_id and not (hesap_adi or "").strip():
            raise ValueError("Ödemenin yapılacağı kasa veya banka hesabını seçin.")
        anahtar = (istek_anahtari or "").strip() or None

        def yaz(s) -> dict:
            if anahtar:
                onceki = s.scalar(select(KrediKartiEkstreOdeme).where(
                    KrediKartiEkstreOdeme.istek_anahtari == anahtar))
                if onceki is not None:
                    return {"belge_no": onceki.belge_no, "tutar": _d(onceki.tutar), "mevcut": True,
                            "odeme_id": onceki.id}
            ekstre = s.get(KrediKartiEkstre, int(ekstre_id))
            if not ekstre:
                raise ValueError("Ekstre bulunamadı.")
            kart = s.get(KrediKartiTanimi, ekstre.kredi_karti_id)
            if not kart:
                raise ValueError("Kart bulunamadı.")
            if finans_hesap_id:
                hesap = s.get(FinansHesabi, int(finans_hesap_id))
            else:
                adaylar = list(s.scalars(select(FinansHesabi).where(
                    FinansHesabi.hesap_adi == hesap_adi.strip())).all())
                if len(adaylar) > 1:
                    raise ValueError("Aynı adda birden çok hesap var; hesabı listeden seçin.")
                hesap = adaylar[0] if adaylar else None
            if hesap is None:
                raise ValueError("Geçerli bir kasa veya banka hesabı seçin.")
            tur, alt = (hesap.hesap_turu or "").upper(), (hesap.alt_hesap_turu or "").upper()
            kaynak_deger = kaynak
            yontem = (odeme_yontemi or "").strip().upper()
            if not yontem:
                if kaynak_deger == "BANKAMATIK" or (
                    tur == "KASA" and kaynak_deger not in ("KASADAN_BANKAYA", "VIRMAN")
                ):
                    yontem = "BANKAMATIK"
                elif tur == "KASA":
                    yontem = "BANKAMATIK"  # kasa çıkışı; kaynak (KASADAN_BANKAYA) korunur
                else:
                    yontem = "BANKA"
            if yontem == "BANKAMATIK":
                if tur != "KASA":
                    raise ValueError(
                        "Bankamatikten nakit yatırmada kaynak yalnız gerçek kasa / nakit hesabı olabilir."
                    )
                # Kasadan yatırma / virman girişini koru; yalnız serbest ATM ödeme BANKAMATIK yazar
                if kaynak_deger in (None, "", "EKSTRE"):
                    kaynak_deger = "BANKAMATIK"
            elif yontem == "BANKA":
                from database.models.finans import mevduat_kmh_turu_mu

                if not (mevduat_kmh_turu_mu(alt) or alt == "VADELI" or alt.startswith("VADELI")):
                    raise ValueError(
                        "Ekstre ödemesi yalnız kasa veya mevduat/KMH / vadeli banka hesabından yapılır."
                    )
                if kaynak_deger == "BANKAMATIK":
                    kaynak_deger = "EKSTRE"
            else:
                from database.models.finans import mevduat_kmh_turu_mu

                if tur != "KASA" and not (
                    mevduat_kmh_turu_mu(alt) or alt == "VADELI" or alt.startswith("VADELI")
                ):
                    raise ValueError(
                        "Ekstre ödemesi yalnız kasa veya mevduat/KMH / vadeli banka hesabından yapılır."
                    )
            kart_hesap = KrediKartiEkstreService.kart_hesabi(s, kart)
            if kart_hesap is None:
                raise ValueError(f"{kart.kart_adi} bankasında kredi kartı hesabı bulunamadı.")

            veri = KrediKartiEkstreService.donem_borclari(s, kart_ids=[int(kart.id)])[int(kart.id)]
            g = veri["donemler"].get(ekstre.kesim_tarihi)
            kalan = g["kalan"] if g else SIFIR
            # V6: ödeme tutarı serbest; ekstre/asgari eşitliği zorunlu değil.
            # tamami=True yalnız yardımcı «ekstre kalanını getir» anlamına gelir.
            odeme_tutari = kalan if tamami else _d(tutar, minimum=Decimal("0.01"))
            if odeme_tutari <= 0:
                raise ValueError("Ödeme tutarı sıfırdan büyük olmalıdır.")
            if kalan <= 0 and odeme_tutari > 0:
                # Açık ekstre kalmamışsa bile fazla/alacak ödemesine izin (serbest tutar)
                pass
            fazla = max(odeme_tutari - max(kalan, SIFIR), SIFIR).quantize(KURUS)
            if bakiye_kontrol:
                from database.finans_service import FinansService

                FinansService.cikis_kontrol(hesap, odeme_tutari, hesap_etiket=hesap.hesap_adi)

            from database.finans_service import FinansService

            bno = belge_no or FinansService._finans_belge_no(s, "KKE")
            metin = (aciklama or "").strip() or (
                f"{kart.kart_adi} ekstre {ekstre.kesim_tarihi.strftime('%d.%m.%Y')}")
            if yontem == "BANKAMATIK":
                metin = (metin + " · ATM nakit").strip(" ·")
            for hid in (hesap.id, kart_hesap.id):
                s.add(FinansHareketi(hesap_id=hid, tarih=tarih, hareket_turu=HAREKET_EKSTRE_ODEME,
                                     belge_no=bno, tutar=odeme_tutari, aciklama=metin))
            kayit = KrediKartiEkstreOdeme(
                ekstre_id=ekstre.id,
                belge_no=bno,
                tarih=tarih,
                tutar=odeme_tutari,
                hesap_turu="KASA" if tur == "KASA" else (alt or "MEVDUAT"),
                finans_hesap_id=hesap.id,
                kart_hesap_id=kart_hesap.id,
                dekont_no=(dekont_no or "").strip() or None,
                aciklama=(aciklama or "").strip() or None,
                finans_belge_no=bno,
                istek_anahtari=anahtar,
                kaynak=kaynak_deger,
                odeme_yontemi=yontem,
                fazla_odeme=fazla,
                atm_bankasi=(atm_bankasi or "").strip() or None,
                atm_referans=(atm_referans or "").strip() or None,
            )
            s.add(kayit)
            s.flush()
            KrediKartiEkstreService._taksit_durumlarini_esitle(s, ekstre, kart)
            from database.muhasebe_entegrasyon import muhasebe_hook

            muhasebe_hook("kk_ekstre_odeme_fisi", kayit.id, session=s)
            return {
                "belge_no": bno,
                "tutar": odeme_tutari,
                "fazla_odeme": fazla,
                "mevcut": False,
                "odeme_id": kayit.id,
                "odeme_yontemi": yontem,
            }

        if session is not None:
            sonuc = yaz(session)
            _giris_onbellegini_birak()
            return sonuc
        try:
            with get_session() as s:
                sonuc = yaz(s)
        except IntegrityError:
            if not anahtar:
                raise
            with get_session() as s:
                onceki = s.scalar(select(KrediKartiEkstreOdeme).where(
                    KrediKartiEkstreOdeme.istek_anahtari == anahtar))
                if onceki is None:
                    raise
                sonuc = {"belge_no": onceki.belge_no, "tutar": _d(onceki.tutar), "mevcut": True,
                         "odeme_id": onceki.id}
        sonuc["ekstre"] = KrediKartiEkstreService.ekstre_detay(int(ekstre_id))
        _giris_onbellegini_birak()
        return sonuc

    @staticmethod
    def odeme_iptal(belge_no: str, neden: str | None = None, *, tarih: date | None = None) -> dict:
        """Ekstre ödemesini iptal eder: orijinal hareketler korunur, iptal tarihli ters hareketler eklenir
        (ödeme hesabına giriş, kart hesabına borç), taksit durumları ve muhasebe fişi geri alınır.

        Not: «Kalıcı Sil» için ``odeme_kalici_sil`` kullanın; bu yöntem ters hareket üretir.
        """
        yazma_zorunlu("finans_duzenleme")
        neden = (neden or "").strip()
        if not neden:
            raise ValueError("İptal nedeni yazın.")
        KrediKartiEkstreService.schema_hazirla()
        tarih = tarih or date.today()
        if tarih > date.today():
            raise ValueError("İptal tarihi gelecek olamaz.")
        with get_session() as session:
            kayit = session.scalar(
                select(KrediKartiEkstreOdeme).where(KrediKartiEkstreOdeme.belge_no == belge_no)
            )
            if not kayit:
                raise ValueError("Ödeme kaydı bulunamadı.")
            if kayit.iptal:
                raise ValueError("Bu ödeme zaten iptal edilmiş.")
            if tarih < kayit.tarih:
                raise ValueError("İptal tarihi ödeme tarihinden önce olamaz.")
            from database.session_manager import oturum

            kullanici = oturum.ad_soyad or oturum.kullanici_adi or ""
            orijinal = list(session.scalars(select(FinansHareketi).where(
                FinansHareketi.belge_no == (kayit.finans_belge_no or kayit.belge_no),
                FinansHareketi.hareket_turu == HAREKET_EKSTRE_ODEME)).all())
            for h in orijinal:
                session.add(FinansHareketi(
                    hesap_id=h.hesap_id, tarih=tarih, hareket_turu=HAREKET_EKSTRE_ODEME_IPTAL,
                    belge_no=h.belge_no, tutar=h.tutar,
                    aciklama=f"İptal: {h.aciklama or ''} — {neden}"[:500]))
            kayit.iptal = True
            kayit.iptal_tarihi = datetime.now()
            kayit.iptal_islem_tarihi = tarih
            kayit.iptal_nedeni = neden[:300]
            kayit.iptal_kullanici = kullanici[:120] or None
            for bag in session.scalars(select(KrediKartiEkstreOdemeTaksit).where(
                    KrediKartiEkstreOdemeTaksit.ekstre_odeme_id == kayit.id)).all():
                bag.iptal = True
            # SERBEST / FIFO dilim kardeslerini de iptal et (cift mahsup kalmasin)
            finans_bn = (kayit.finans_belge_no or kayit.belge_no or "").strip()
            kardesler = []
            if finans_bn and (
                (kayit.kaynak or "") == "SERBEST"
                or _FIFO_DILIM_SONEK in (kayit.belge_no or "")
            ):
                kardesler = [
                    o for o in session.scalars(
                        select(KrediKartiEkstreOdeme).where(
                            KrediKartiEkstreOdeme.finans_belge_no == finans_bn,
                            KrediKartiEkstreOdeme.iptal.is_(False),
                            KrediKartiEkstreOdeme.id != kayit.id,
                        )
                    ).all()
                ]
                for kardes in kardesler:
                    kardes.iptal = True
                    kardes.iptal_tarihi = kayit.iptal_tarihi
                    kardes.iptal_islem_tarihi = tarih
                    kardes.iptal_nedeni = (neden[:280] + " · dilim")[:300]
                    kardes.iptal_kullanici = kayit.iptal_kullanici
                    for bag in session.scalars(select(KrediKartiEkstreOdemeTaksit).where(
                            KrediKartiEkstreOdemeTaksit.ekstre_odeme_id == kardes.id)).all():
                        bag.iptal = True
            ekstre = session.get(KrediKartiEkstre, kayit.ekstre_id)
            kart = session.get(KrediKartiTanimi, ekstre.kredi_karti_id) if ekstre else None
            etkilenen = {ekstre} if ekstre else set()
            for kardes in kardesler:
                e2 = session.get(KrediKartiEkstre, kardes.ekstre_id)
                if e2 is not None:
                    etkilenen.add(e2)
            if kart:
                for e in etkilenen:
                    if e is not None:
                        KrediKartiEkstreService._taksit_durumlarini_esitle(session, e, kart)
            from database.muhasebe_entegrasyon import muhasebe_hook

            muhasebe_hook("kk_ekstre_odeme_iptal", kayit.id, neden, session=session)
            session.flush()
            sonuc = {"belge_no": kayit.belge_no, "tutar": _d(kayit.tutar), "iptal_tarihi": tarih}
        _giris_onbellegini_birak()
        return sonuc

    @staticmethod
    def odeme_kalici_sil(belge_no: str, neden: str | None = None) -> dict:
        """KK ekstre ödemesini ve kendisine ait mali hareketleri kalıcı siler.

        Ters hareket / IPTAL satırı üretmez. Daha önce iptal edilmiş ödemede asıl + iptal
        hareketlerinin tamamı kaldırılır. Belge no rezervlenir; audit log korunur.
        """
        from sqlalchemy import delete

        from database.deleted_record_service import safe_log_cancel_snapshot
        from database.gider_kart_odeme_service import _belge_no_rezerve_et
        from database.muhasebe_entegrasyon import muhasebe_hook

        yazma_zorunlu("finans_duzenleme", "iptal")
        neden = (neden or "").strip()
        if not neden:
            raise ValueError("Silme nedeni yazın.")
        KrediKartiEkstreService.schema_hazirla()
        with get_session() as session:
            kayit = session.scalar(
                select(KrediKartiEkstreOdeme).where(
                    KrediKartiEkstreOdeme.belge_no == (belge_no or "").strip()
                )
            )
            if not kayit:
                raise ValueError("Ödeme kaydı bulunamadı (zaten silinmiş olabilir).")
            odeme_id = int(kayit.id)
            bn = kayit.belge_no
            finans_bn = (kayit.finans_belge_no or kayit.belge_no or "").strip()
            tutar = _d(kayit.tutar)
            ekstre_id = int(kayit.ekstre_id)
            onceki = {
                "belge_no": bn,
                "finans_belge_no": finans_bn,
                "tutar": str(tutar),
                "tarih": str(kayit.tarih),
                "iptal": bool(kayit.iptal),
                "ekstre_id": ekstre_id,
                "hesap_turu": kayit.hesap_turu,
                "finans_hesap_id": kayit.finans_hesap_id,
                "aciklama": kayit.aciklama,
            }
            # Log önce — kayıt silindikten sonra entity yüklenemez
            try:
                safe_log_cancel_snapshot(
                    "kk_ekstre_odeme",
                    odeme_id,
                    note=f"Kalıcı silindi {bn}",
                    reason="Kalıcı silme",
                    snapshot=onceki,
                    record_code=bn,
                    record_title=f"KK ekstre ödemesi {bn}",
                    amount=tutar,
                    module="finans",
                )
            except Exception:
                pass
            belge_nolar = {bn}
            if finans_bn:
                belge_nolar.add(finans_bn)
            # Asıl ödeme + varsa önceki iptal ters hareketleri (aynı belge)
            session.execute(
                delete(FinansHareketi).where(
                    FinansHareketi.belge_no.in_(sorted(belge_nolar)),
                    FinansHareketi.hareket_turu.in_(
                        (HAREKET_EKSTRE_ODEME, HAREKET_EKSTRE_ODEME_IPTAL)
                    ),
                )
            )
            session.execute(
                delete(KrediKartiEkstreOdemeTaksit).where(
                    KrediKartiEkstreOdemeTaksit.ekstre_odeme_id == odeme_id
                )
            )
            try:
                muhasebe_hook(
                    "kk_ekstre_odeme_iptal",
                    odeme_id,
                    f"Kalıcı silindi {bn}",
                    session=session,
                )
            except Exception:
                pass
            session.delete(kayit)
            session.flush()
            _belge_no_rezerve_et(session, bn, evrak_turu="KKE", neden=neden)
            if finans_bn and finans_bn != bn:
                _belge_no_rezerve_et(session, finans_bn, evrak_turu="KKE", neden=neden)
            ekstre = session.get(KrediKartiEkstre, ekstre_id)
            kart = session.get(KrediKartiTanimi, ekstre.kredi_karti_id) if ekstre else None
            if ekstre and kart:
                KrediKartiEkstreService._taksit_durumlarini_esitle(session, ekstre, kart)
            session.flush()
            sonuc = {
                "belge_no": bn,
                "tutar": tutar,
                "kalici": True,
                "neden": neden[:300],
                "ekstre_id": ekstre_id,
            }
        _giris_onbellegini_birak()
        return sonuc
