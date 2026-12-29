"""Kasa–banka aktarımında kalıcı istek anahtarı. Yalnız geçici test veritabanı."""

from __future__ import annotations

import threading
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import func, select

from database.database import get_session
from database.finans_service import FinansService
from database.models.finans import FinansHareketi, KasaBankaIstek
from tests import test_uzlasma_net_cari as _uz

D = Decimal


class KasaBankaIstekAnahtariTest(unittest.TestCase):
    def setUp(self):
        _uz._kurulum(self)
        self.bugun = date.today()
        with get_session() as s:
            from database.models.finans import FinansHesabi

            self.banka_id = s.scalar(
                select(FinansHesabi.id).where(FinansHesabi.hesap_adi == self.mevduat_adi)
            )

    def tearDown(self):
        _uz._sokum(self)

    def _bakiye(self, hesap_id):
        return FinansService.bakiye(FinansService.hesap_getir(hesap_id))

    def _hareket_sayisi(self, belge_no=None):
        with get_session() as s:
            q = select(func.count()).select_from(FinansHareketi)
            if belge_no:
                q = q.where(FinansHareketi.belge_no == belge_no)
            return int(s.scalar(q) or 0)

    def _istek(self, tur, anahtar):
        with get_session() as s:
            return s.scalar(
                select(KasaBankaIstek).where(
                    KasaBankaIstek.islem_turu == tur,
                    KasaBankaIstek.istek_anahtari == anahtar,
                )
            )

    def test_ayni_anahtar_ikinci_kby_uretmez_ve_yeniden_baglantida_doner(self):
        once_kasa = self._bakiye(self.kasa_id)
        once_banka = self._bakiye(self.banka_id)
        no = FinansService.kasadan_bankaya_yatan(
            self.kasa_id, self.banka_id, self.bugun, D("250"), istek_anahtari="kby-tekrar-1"
        )
        tekrar = FinansService.kasadan_bankaya_yatan(
            self.kasa_id, self.banka_id, self.bugun, D("250"), istek_anahtari="kby-tekrar-1"
        )
        self.assertEqual(tekrar, no)
        self.assertEqual(self._hareket_sayisi(no), 2)
        self.assertEqual(self._bakiye(self.kasa_id), once_kasa - D("250"))
        self.assertEqual(self._bakiye(self.banka_id), once_banka + D("250"))
        kayit = self._istek("KBY", "kby-tekrar-1")
        self.assertIsNotNone(kayit)
        self.assertEqual(kayit.belge_no, no)
        self.assertTrue(kayit.firma_id)

        # Servis yeniden başlamış gibi yeni oturum: anahtar veritabanından okunur.
        yeniden = FinansService.kasadan_bankaya_yatan(
            self.kasa_id, self.banka_id, self.bugun, D("250"), istek_anahtari="kby-tekrar-1"
        )
        self.assertEqual(yeniden, no)
        self.assertEqual(self._hareket_sayisi(), 2)

        diger = FinansService.kasadan_bankaya_yatan(
            self.kasa_id, self.banka_id, self.bugun, D("40"), istek_anahtari="kby-tekrar-2"
        )
        self.assertNotEqual(diger, no)
        self.assertEqual(self._hareket_sayisi(), 4)
        self.assertEqual(self._bakiye(self.kasa_id), once_kasa - D("290"))

    def test_ayni_anahtar_farkli_tutar_reddedilir(self):
        FinansService.kasadan_bankaya_yatan(
            self.kasa_id, self.banka_id, self.bugun, D("80"), istek_anahtari="kby-parmak"
        )
        once = self._hareket_sayisi()
        with self.assertRaises(ValueError):
            FinansService.kasadan_bankaya_yatan(
                self.kasa_id, self.banka_id, self.bugun, D("90"), istek_anahtari="kby-parmak"
            )
        self.assertEqual(self._hareket_sayisi(), once)

    def test_bnc_ayni_anahtar_ve_islem_kapsami(self):
        FinansService.kasadan_bankaya_yatan(
            self.kasa_id, self.banka_id, self.bugun, D("300"), istek_anahtari="ortak-anahtar"
        )
        once_kasa = self._bakiye(self.kasa_id)
        no = FinansService.bankadan_nakit_cekilen(
            self.banka_id, self.kasa_id, self.bugun, D("50"), istek_anahtari="ortak-anahtar"
        )
        tekrar = FinansService.bankadan_nakit_cekilen(
            self.banka_id, self.kasa_id, self.bugun, D("50"), istek_anahtari="ortak-anahtar"
        )
        self.assertEqual(tekrar, no)
        self.assertEqual(self._hareket_sayisi(no), 2)
        self.assertEqual(self._bakiye(self.kasa_id), once_kasa + D("50"))
        self.assertIsNotNone(self._istek("BNC", "ortak-anahtar"))
        self.assertIsNotNone(self._istek("KBY", "ortak-anahtar"))

    def test_hata_anahtar_ve_hareketi_birlikte_geri_alir(self):
        once = self._hareket_sayisi()
        with patch.object(FinansService, "_muhasebe_evrak", side_effect=RuntimeError("yazim kesildi")):
            with self.assertRaises(RuntimeError):
                FinansService.kasadan_bankaya_yatan(
                    self.kasa_id, self.banka_id, self.bugun, D("70"), istek_anahtari="kby-rollback"
                )
        self.assertEqual(self._hareket_sayisi(), once)
        self.assertIsNone(self._istek("KBY", "kby-rollback"))
        no = FinansService.kasadan_bankaya_yatan(
            self.kasa_id, self.banka_id, self.bugun, D("70"), istek_anahtari="kby-rollback"
        )
        self.assertEqual(self._hareket_sayisi(no), 2)
        self.assertIsNotNone(self._istek("KBY", "kby-rollback"))

    def test_eszamanli_ayni_anahtar_tek_transfer(self):
        sonuclar = []
        hatalar = []

        def calis():
            try:
                sonuclar.append(
                    FinansService.kasadan_bankaya_yatan(
                        self.kasa_id,
                        self.banka_id,
                        self.bugun,
                        D("60"),
                        istek_anahtari="kby-eszaman",
                    )
                )
            except Exception as exc:  # noqa: BLE001
                hatalar.append(exc)

        isler = [threading.Thread(target=calis) for _ in range(2)]
        for is_ in isler:
            is_.start()
        for is_ in isler:
            is_.join()
        self.assertEqual(hatalar, [])
        self.assertEqual(len(sonuclar), 2)
        self.assertEqual(sonuclar[0], sonuclar[1])
        self.assertEqual(self._hareket_sayisi(sonuclar[0]), 2)
        self.assertEqual(self._hareket_sayisi(), 2)

    def test_silinen_fis_anahtari_birakmaz(self):
        no = FinansService.kasadan_bankaya_yatan(
            self.kasa_id, self.banka_id, self.bugun, D("30"), istek_anahtari="kby-sil"
        )
        FinansService.banka_islem_fis_sil(no)
        self.assertIsNone(self._istek("KBY", "kby-sil"))
        self.assertEqual(self._hareket_sayisi(no), 0)


if __name__ == "__main__":
    unittest.main()
