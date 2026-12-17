"""İzole: fatura kart ödemesi hedef faturayı kapatır, tekrar ikinci etki üretmez, yetim kaldırma idempotent."""

from __future__ import annotations

import threading
import unittest
from datetime import date
from decimal import Decimal as D

from sqlalchemy import func, select

from database.database import get_session
from database.fatura_kart_odeme_service import (
    aray_mukerrer_onar,
    fatura_odemelerini_listele,
    schema_hazirla,
    yetim_odeme_kaldir,
)
from database.finans_service import FinansService
from database.kapatma_izleme_service import fatura_odeme_ozeti
from database.models.cari import CariIslem, CariKapatma, SatisHareketi
from database.models.finans import (
    BankaKarti,
    FinansHareketi,
    FinansHesabi,
    KrediKartiOdeme,
    KrediKartiTanimi,
)
from tests.stok_test_ortami import StokOrtami

BUGUN = date(2026, 12, 17)


class AlisFaturaKartOdemeTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("alis_kart_odeme")
        schema_hazirla()
        with get_session() as s:
            banka = BankaKarti(banka_adi="Test Banka", aktif=True)
            s.add(banka)
            s.flush()
            kk = FinansHesabi(
                hesap_adi="Test Kart Hesabı",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=banka.id,
                acilis_bakiyesi=D("0"),
                aktif=True,
            )
            s.add(kk)
            s.flush()
            kart = KrediKartiTanimi(
                banka_karti_id=banka.id,
                kart_adi="Test Kart",
                hesap_kesim_gunu=8,
                son_odeme_gunu=18,
                kart_limiti=D("100000"),
                bagli_hesap_id=kk.id,
                aktif=True,
            )
            s.add(kart)
            s.flush()
            self.banka_id = int(banka.id)
            self.kart_id = int(kart.id)
        self.eski = self.ort.alis(1, "1000", date(2026, 11, 6), lot="ESKI")
        self.yeni = self.ort.alis(1, "2146.40", BUGUN, lot="YENI")

    def tearDown(self):
        self.ort.kapat()

    def _kalan(self, fatura) -> D:
        with get_session() as s:
            h = s.scalar(
                select(SatisHareketi).where(
                    SatisHareketi.belge_no == fatura.fatura_no,
                    SatisHareketi.cari_id == int(fatura.cari_id),
                )
            )
            return abs(D(str(h.kalan_acik_tutar)))

    def test_kart_odeme_hedef_faturayi_kapatir_eskiyi_birakir(self):
        eski_once = self._kalan(self.eski)
        sonuc = FinansService.kredi_karti_odeme(
            self.banka_id,
            self.kart_id,
            self.ort.ted_id,
            BUGUN,
            self.yeni.tl_genel_toplam,
            kaynak_fatura_turu="ALIS_FATURA",
            kaynak_fatura_id=int(self.yeni.id),
            istek_anahtari="istek-hedef-1",
        )
        self.assertEqual(self._kalan(self.yeni), D("0.00"))
        self.assertEqual(self._kalan(self.eski), eski_once)
        ozet = fatura_odeme_ozeti(int(self.yeni.id), "ALIS")
        self.assertEqual(D(str(ozet["kapanan"])), D(str(self.yeni.tl_genel_toplam)))
        self.assertEqual(D(str(ozet["kalan"])), D("0.00"))
        liste = fatura_odemelerini_listele(int(self.yeni.id))
        self.assertEqual(len(liste), 1)
        self.assertEqual(liste[0]["belge_no"], sonuc["belge_no"])
        self.assertEqual(D(str(liste[0]["tutar"])), D(str(self.yeni.tl_genel_toplam)))

    def test_ayni_istek_ikinci_odeme_uretmez_kismi_calisir(self):
        ilk = FinansService.kredi_karti_odeme(
            self.banka_id,
            self.kart_id,
            self.ort.ted_id,
            BUGUN,
            "1000",
            kaynak_fatura_turu="ALIS",
            kaynak_fatura_id=int(self.yeni.id),
            istek_anahtari="istek-kismi",
        )
        tekrar = FinansService.kredi_karti_odeme(
            self.banka_id,
            self.kart_id,
            self.ort.ted_id,
            BUGUN,
            "1000",
            kaynak_fatura_turu="ALIS",
            kaynak_fatura_id=int(self.yeni.id),
            istek_anahtari="istek-kismi",
        )
        self.assertEqual(tekrar["belge_no"], ilk["belge_no"])
        hatalar = []

        def _dene():
            try:
                FinansService.kredi_karti_odeme(
                    self.banka_id,
                    self.kart_id,
                    self.ort.ted_id,
                    BUGUN,
                    "1000",
                    kaynak_fatura_turu="ALIS",
                    kaynak_fatura_id=int(self.yeni.id),
                    istek_anahtari="istek-kismi",
                )
            except Exception as hata:  # noqa: BLE001
                hatalar.append(hata)

        isler = [threading.Thread(target=_dene) for _ in range(2)]
        for i in isler:
            i.start()
        for i in isler:
            i.join()
        with get_session() as s:
            adet = s.scalar(
                select(func.count()).select_from(KrediKartiOdeme).where(
                    KrediKartiOdeme.istek_anahtari == "istek-kismi"
                )
            )
        self.assertEqual(int(adet or 0), 1)
        ikinci = FinansService.kredi_karti_odeme(
            self.banka_id,
            self.kart_id,
            self.ort.ted_id,
            BUGUN,
            str(self._kalan(self.yeni)),
            kaynak_fatura_turu="ALIS",
            kaynak_fatura_id=int(self.yeni.id),
            istek_anahtari="istek-kismi-2",
        )
        self.assertNotEqual(ikinci["belge_no"], ilk["belge_no"])
        self.assertEqual(self._kalan(self.yeni), D("0.00"))
        with self.assertRaises(ValueError):
            FinansService.kredi_karti_odeme(
                self.banka_id,
                self.kart_id,
                self.ort.ted_id,
                BUGUN,
                "1",
                kaynak_fatura_turu="ALIS",
                kaynak_fatura_id=int(self.yeni.id),
                istek_anahtari="istek-kapali",
            )

    def test_yetim_kaldirma_bakiyeyi_birlikte_duzeltir_tekrar_degistirmez(self):
        with get_session() as s:
            hedef = s.scalar(
                select(SatisHareketi).where(SatisHareketi.belge_no == self.eski.fatura_no)
            )
            hedef_id = int(hedef.id)
            hedef_kalan = D(str(hedef.kalan_acik_tutar))
        FinansService.kredi_karti_odeme(
            self.banka_id,
            self.kart_id,
            self.ort.ted_id,
            BUGUN,
            "100",
            aciklama="yetim deneme",
        )
        with get_session() as s:
            odeme = s.scalar(select(KrediKartiOdeme).order_by(KrediKartiOdeme.id.desc()))
            belge = odeme.belge_no
            cari = s.scalar(select(CariIslem).where(CariIslem.belge_no == belge))
            cari_id = int(cari.id)
            s.delete(odeme)
            finans = list(s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no.like(f"{belge}%"))).all())
            for h in finans:
                s.delete(h)
        yetim_odeme_kaldir(belge, "izole yetim test")
        with get_session() as s:
            self.assertIsNone(s.get(CariIslem, cari_id))
            aktif = s.scalar(
                select(func.count()).select_from(CariKapatma).where(
                    CariKapatma.kaynak_belge_no == belge,
                    CariKapatma.iptal.is_(False),
                )
            )
            hedef = s.get(SatisHareketi, hedef_id)
            self.assertEqual(int(aktif or 0), 0)
            self.assertEqual(D(str(hedef.kalan_acik_tutar)), hedef_kalan)
        with self.assertRaises(ValueError):
            yetim_odeme_kaldir(belge, "izole yetim test tekrar")
        # Canlı kimlik onarımı bu izole veride çalışmamalı.
        with self.assertRaises(ValueError):
            aray_mukerrer_onar(uygula=False)
