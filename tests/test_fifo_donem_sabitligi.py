"""FIFO dönem brüt kârı: çalıştırma gününden bağımsız tekrarlanabilirlik.

Senaryo (talimat §9):
  01.10.2026: 10 @ 100
  10.10.2026: 10 @ 200
  20.10.2026: 15 satış @ 300 net
  FIFO maliyet = 10×100 + 5×200 = 2000 → brüt kâr 2500

Kasım/Aralık hareketleri Ekim sonucunu değiştirmemeli.
"""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.database import get_session
from database.satis_kar_analiz_service import KarAnalizFiltre, SatisKarAnalizService
from database.stok_service import StokService
from tests.stok_test_ortami import StokOrtami

D = Decimal


class FifoDonemSabitlikTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("fifo_sabit")
        self.ort.urun_ekle("F2500", "FIFO Sabitlik Ürün")
        # Ekim stok + satış
        self.ort.alis(10, 100, date(2026, 10, 1), lot="L1", kod="F2500")
        self.ort.alis(10, 200, date(2026, 10, 10), lot="L2", kod="F2500")
        self.satis = self.ort.satis(15, 300, date(2026, 10, 20), kod="F2500", onayla=True)

    def tearDown(self):
        self.ort.kapat()

    def _ekim_ozet(self):
        filtre = KarAnalizFiltre(
            baslangic=date(2026, 10, 1),
            bitis=date(2026, 10, 31),
            maliyet_yontemi="FIFO",
            iadeleri_dahil=True,
        )
        return SatisKarAnalizService.analiz(filtre).ozet

    def test_beklenen_2500_brut_kar(self):
        o = self._ekim_ozet()
        self.assertEqual(o["net_satis"], D("4500.00"))
        self.assertEqual(o["maliyet"], D("2000.00"))
        self.assertEqual(o["brut_kar"], D("2500.00"))
        self.assertEqual(o.get("bulunamayan_net", D("0")), D("0.00"))

    def test_gelecek_alis_satislari_ekim_degistirmez(self):
        once = self._ekim_ozet()
        # Ekim sonrası hareketler (dönem bitişinden sonra; sistem «gelecek tarih»
        # kısıtı nedeniyle bugünden ileri yazılamayan Aralık yerine Kasım kullanılır).
        self.ort.alis(50, 999, date(2026, 11, 5), lot="L3", kod="F2500")
        self.ort.alis(20, 50, date(2026, 11, 10), lot="L4", kod="F2500")
        self.ort.satis(5, 400, date(2026, 11, 12), kod="F2500", onayla=True)
        self.ort.satis(3, 100, date(2026, 11, 18), kod="F2500", onayla=True)
        sonra = self._ekim_ozet()
        self.assertEqual(sonra["net_satis"], once["net_satis"])
        self.assertEqual(sonra["maliyet"], once["maliyet"])
        self.assertEqual(sonra["brut_kar"], once["brut_kar"])
        self.assertEqual(sonra["brut_kar"], D("2500.00"))

    def test_calistirma_gunu_bugun_degisse_de_ayni(self):
        """Rapor dönemi bitişine bağlı; date.today değişince Ekim sonucu sapmamalı."""
        import datetime as dt

        a = self._ekim_ozet()
        for fake_today in (
            date(2026, 11, 15),
            date(2026, 12, 5),
            date(2027, 1, 20),
        ):
            real_date = dt.date

            class _DateProxy:
                @staticmethod
                def today():
                    return fake_today

                def __new__(cls, *args, **kwargs):
                    return real_date(*args, **kwargs)

                def __getattr__(self, name):
                    return getattr(real_date, name)

            with patch("database.stok_service.date", _DateProxy):
                b = self._ekim_ozet()
            self.assertEqual(b["brut_kar"], a["brut_kar"], fake_today)
            self.assertEqual(b["maliyet"], a["maliyet"], fake_today)
            self.assertEqual(b["net_satis"], a["net_satis"], fake_today)

    def test_fifo_envanter_as_of_today_bagimsiz(self):
        """31.10 envanter değeri çalıştırma gününden bağımsız."""
        import datetime as dt

        with get_session() as s:
            v1 = StokService.fifo_envanter_degerleri(s, date(2026, 10, 31))

        real_date = dt.date
        fake_today = date(2027, 6, 1)

        class _DateProxy:
            @staticmethod
            def today():
                return fake_today

            def __new__(cls, *args, **kwargs):
                return real_date(*args, **kwargs)

        with patch("database.stok_service.date", _DateProxy):
            with get_session() as s:
                v2 = StokService.fifo_envanter_degerleri(s, date(2026, 10, 31))
        self.assertEqual(
            {k: (v["miktar"], v["deger"]) for k, v in v1.items()},
            {k: (v["miktar"], v["deger"]) for k, v in v2.items()},
        )
    def test_ekim_duzeltmesi_sonucu_degistirir(self):
        """Ekim'e etkili ek alış (geriye dönük stok) — yalnızca bu durumda gerekçeli değişim.

        Not: Mevcut motor satış anında dondurulmuş FIFO kullanır; geçmişe eklenen
        alış, onaylı satışın katmanını otomatik yeniden yazmaz. Bu test, Ekim
        içinde *yeni* bir satışın maliyetinin yeni katmanı kullandığını gösterir;
        eski satışın dondurulmuş maliyeti korunur (sessiz geçmiş rewrite yok).
        """
        once = self._ekim_ozet()
        self.assertEqual(once["brut_kar"], D("2500.00"))
        # 25.10 tarihli ucuz alış + 26.10 satış (Ekim içi)
        self.ort.alis(10, 10, date(2026, 10, 25), lot="L5", kod="F2500")
        self.ort.satis(2, 300, date(2026, 10, 26), kod="F2500", onayla=True)
        sonra = self._ekim_ozet()
        # Eski 15'lik satış maliyeti aynı kalmalı; yeni satış ek maliyet/kâr ekler
        self.assertEqual(sonra["net_satis"], D("5100.00"))  # 4500 + 600
        # Yeni 2 adet FIFO: kalan L2'den (200) → maliyet +400; kâr +200
        self.assertEqual(sonra["maliyet"], D("2400.00"))
        self.assertEqual(sonra["brut_kar"], D("2700.00"))


if __name__ == "__main__":
    unittest.main()
