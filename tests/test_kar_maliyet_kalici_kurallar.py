"""Kalıcı FIFO / kâr-zarar kuralları — dönem-genel otomatik testler.

Ekim yalnızca örnek tarihtir; aynı senaryo Kasım, Aralık ve yıl geçişinde de
geçerlidir. Ay/yıl/firma özel yama yoktur.
"""

from __future__ import annotations

import sys
import unittest
from calendar import monthrange
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.kar_maliyet_kurallari import (
    HESAPLAMA_SURUM,
    donem_brut_kar_ozeti,
    donem_kar_zarar_ozeti,
    ozet_karsilastir,
    ozet_kopyala,
    sabitlik_anahtari,
)
from database.rapor_service import RaporService
from tests.stok_test_ortami import StokOrtami

D = Decimal


def _ay_sonu(yil: int, ay: int) -> date:
    return date(yil, ay, monthrange(yil, ay)[1])


class KarMaliyetKaliciKurallarTest(unittest.TestCase):
    """10@100 + 10@200 → 15@300 = brüt 2500; sonraki dönem bozmaz.

    Belge tarihleri ``date.today()`` kısıtına takılmamak için yalnızca geçmiş
    (veya bugünden önce) günlere yazılır; ay seçimi örnek amaçlıdır.
    """

    def _kur(self, yil: int, ay: int) -> tuple[StokOrtami, date, date, dict]:
        ort = StokOrtami(f"kalici_{yil}_{ay}")
        kod = f"K{yil % 100}{ay:02d}"
        ort.urun_ekle(kod, f"Kalıcı FIFO {yil}-{ay}")
        son = _ay_sonu(yil, ay)
        # Satış günü: ayın 15'i veya bugünden en az 1 gün önce (gelecek tarih engeli)
        bugun = date.today()
        b1 = date(yil, ay, 1)
        b2 = date(yil, ay, min(10, son.day))
        b3 = date(yil, ay, min(15, son.day))
        if b3 >= bugun:
            # Ay henüz bitmemiş / gelecek: senaryoyu bir önceki aya kaydırma yerine
            # günleri bugünden geriye al (aynı ay içinde kal).
            b3 = bugun.fromordinal(bugun.toordinal() - 1)
            if b3.year != yil or b3.month != ay:
                ort.kapat()
                raise unittest.SkipTest(f"{yil}-{ay:02d} için geçmiş belge günü yok (bugün={bugun})")
            b2 = min(b2, date(yil, ay, max(1, b3.day - 5)))
            b1 = min(b1, date(yil, ay, max(1, b3.day - 10)))
        ort.alis(10, 100, b1, lot="A", kod=kod)
        ort.alis(10, 200, b2, lot="B", kod=kod)
        ort.satis(15, 300, b3, kod=kod, onayla=True)
        # Dönem sonu raporu: ay sonu (gelecek gün olsa bile salt okuma hesabı)
        rapor_bit = son if son <= bugun else b3
        ozet = donem_brut_kar_ozeti(b1.replace(day=1), rapor_bit, maliyet_yontemi="FIFO")
        return ort, date(yil, ay, 1), rapor_bit, {"kod": kod, "ozet": ozet, "satis_gun": b3}

    def test_coklu_ay_ayni_altin_2500(self):
        # Tamamlanmış geçmiş aylar + (mümkünse) içinde bulunulan ay
        for yil, ay in ((2026, 8), (2026, 9), (2026, 10)):
            with self.subTest(yil=yil, ay=ay):
                ort, bas, bit, meta = self._kur(yil, ay)
                try:
                    o = meta["ozet"]
                    self.assertEqual(o["net_satis"], D("4500.00"))
                    self.assertEqual(o["maliyet"], D("2000.00"))
                    self.assertEqual(o["brut_kar"], D("2500.00"))
                    self.assertEqual(o["hesaplama_surum"], HESAPLAMA_SURUM)
                    self.assertEqual(o.get("bulunamayan_net", D("0")), D("0.00"))
                finally:
                    ort.kapat()

    def test_yil_gecisi_aralik_sabit_kalir(self):
        """Aralık 2025 satışı; Ocak 2026 alış/satış eklenince Aralık brütü değişmez."""
        ort, bas, bit, meta = self._kur(2025, 12)
        try:
            once = ozet_kopyala(meta["ozet"])
            kod = meta["kod"]
            ort.alis(30, 50, date(2026, 1, 5), lot="C", kod=kod)
            ort.satis(4, 400, date(2026, 1, 15), kod=kod, onayla=True)
            sonra = donem_brut_kar_ozeti(bas, bit, maliyet_yontemi="FIFO")
            self.assertEqual(sonra["brut_kar"], once["brut_kar"])
            self.assertEqual(sonra["maliyet"], once["maliyet"])
            self.assertEqual(sonra["net_satis"], once["net_satis"])
            ocak = donem_brut_kar_ozeti(date(2026, 1, 1), date(2026, 1, 31), maliyet_yontemi="FIFO")
            self.assertEqual(ocak["net_satis"], D("1600.00"))  # 4×400
            self.assertEqual(ocak["maliyet"], D("800.00"))  # kalan 5×200
            self.assertEqual(ocak["brut_kar"], D("800.00"))
        finally:
            ort.kapat()

    def test_sonraki_donem_hareketi_onceki_donemi_bozmaz(self):
        ort, bas, bit, meta = self._kur(2026, 10)
        try:
            once = ozet_kopyala(meta["ozet"])
            kod = meta["kod"]
            ort.alis(50, 999, date(2026, 11, 5), lot="N1", kod=kod)
            ort.satis(5, 400, date(2026, 11, 12), kod=kod, onayla=True)
            ort.alis(20, 50, date(2026, 11, 18), lot="N2", kod=kod)
            sonra = donem_brut_kar_ozeti(bas, bit, maliyet_yontemi="FIFO")
            k = ozet_karsilastir(once, sonra)
            self.assertFalse(k["degisti"], k)
            self.assertEqual(sonra["brut_kar"], D("2500.00"))
        finally:
            ort.kapat()

    def test_calistirma_gunu_bugun_donem_sonundan_ayri(self):
        ort, bas, bit, meta = self._kur(2026, 10)
        try:
            once = meta["ozet"]["brut_kar"]
            import datetime as dt

            real = dt.date
            for fake in (date(2026, 11, 15), date(2026, 12, 5), date(2027, 1, 20)):

                class _Proxy:
                    @staticmethod
                    def today():
                        return fake

                    def __new__(cls, *a, **k):
                        return real(*a, **k)

                with patch("database.stok_service.date", _Proxy):
                    o = donem_brut_kar_ozeti(bas, bit, maliyet_yontemi="FIFO")
                self.assertEqual(o["brut_kar"], once, fake)
        finally:
            ort.kapat()

    def test_donem_ici_yeni_islem_gunceller(self):
        """İçinde bulunulan döneme ek satış — o dönem güncellenir (beklenen)."""
        ort, bas, bit, meta = self._kur(2026, 10)
        try:
            once = ozet_kopyala(meta["ozet"])
            kod = meta["kod"]
            ort.alis(10, 10, date(2026, 10, 25), lot="E", kod=kod)
            ort.satis(2, 300, date(2026, 10, 26), kod=kod, onayla=True)
            sonra = donem_brut_kar_ozeti(bas, bit, maliyet_yontemi="FIFO")
            k = ozet_karsilastir(once, sonra)
            self.assertTrue(k["degisti"])
            self.assertIn("brut_kar", k["farklar"])
            self.assertEqual(sonra["brut_kar"], D("2700.00"))
        finally:
            ort.kapat()

    def test_gelir_tablosu_ve_merkezi_ozet_ayni_brut(self):
        ort, bas, bit, meta = self._kur(2026, 9)
        try:
            ka = meta["ozet"]
            gt = RaporService.gelir_tablosu(bas, bit, maliyet_yontemi="FIFO")
            self.assertEqual(Decimal(str(gt["ozet"]["brut_kar"])), ka["brut_kar"])
            self.assertEqual(Decimal(str(gt["ozet"]["smm"])), ka["maliyet"])
            self.assertEqual(Decimal(str(gt["ozet"]["net_satislar"])), ka["net_satis"])
            self.assertEqual(gt["ozet"].get("hesaplama_surum"), HESAPLAMA_SURUM)
            kz = donem_kar_zarar_ozeti(bas, bit, maliyet_yontemi="FIFO")
            self.assertEqual(kz["brut_kar"], ka["brut_kar"])
            self.assertEqual(kz["hesaplama_surum"], HESAPLAMA_SURUM)
            # Gider yoksa faaliyet = brüt + hizmet
            self.assertEqual(kz["faaliyet_sonucu"], kz["brut_kar"] + kz["hizmet_gelir"] - kz["faaliyet_gider"])
            self.assertEqual(kz["net_kar_zarar"], kz["yonetim_sonucu"])
        finally:
            ort.kapat()

    def test_sabitlik_anahtari_bugun_icermez(self):
        a = sabitlik_anahtari(
            firma_kodu="X",
            baslangic=date(2026, 10, 1),
            bitis=date(2026, 10, 31),
            maliyet_yontemi="FIFO",
        )
        b = sabitlik_anahtari(
            firma_kodu="X",
            baslangic=date(2026, 10, 1),
            bitis=date(2026, 10, 31),
            maliyet_yontemi="FIFO",
        )
        self.assertEqual(a, b)
        self.assertEqual(a[0], HESAPLAMA_SURUM)
        self.assertNotIn(date.today().isoformat(), a)


if __name__ == "__main__":
    unittest.main()
