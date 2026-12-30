import unittest
from unittest import mock

from sqlalchemy.exc import OperationalError, TimeoutError as HavuzZamanAsimi

from database.engine_factory import AgBaglantiHatasi
from mobil import baglanti, izleyici


class MobilBaglantiTest(unittest.TestCase):
    def test_veritabani_hatalari_ayrilir(self):
        op = OperationalError("SELECT 1", {}, Exception("kopuk"))
        self.assertTrue(baglanti.veritabani_hatasi_mi(op))
        self.assertTrue(baglanti.veritabani_hatasi_mi(HavuzZamanAsimi("havuz")))
        self.assertTrue(baglanti.veritabani_hatasi_mi(AgBaglantiHatasi("yok")))
        sarili = RuntimeError("x")
        sarili.__cause__ = op
        self.assertTrue(baglanti.veritabani_hatasi_mi(sarili))
        self.assertFalse(baglanti.veritabani_hatasi_mi(KeyError("x")))

    def test_hata_turleri(self):
        self.assertEqual(baglanti.hata_turu(401, "giris_hatali"), "dogrulama")
        self.assertEqual(baglanti.hata_turu(503, "veritabani"), "veritabani")
        self.assertEqual(baglanti.hata_turu(500, "sunucu"), "sunucu")
        self.assertEqual(baglanti.hata_turu(422, "dogrulama"), "istek")

    def test_izleyici_gecici_kesintide_vazgecmez(self):
        self.assertEqual(izleyici.bekleme_suresi(baglanti.GECICI_CIKIS, 500), 60)
        self.assertIsNone(izleyici.bekleme_suresi(1, 11))

    def test_tailscale_hazir_degilse_beklenir(self):
        ayar = {"host": "100.64.0.1", "tailscale_ad": "ana.ornek.ts.net"}
        with mock.patch.object(baglanti, "adres_hazir_mi", return_value=False), \
                mock.patch.object(baglanti.subprocess, "run", side_effect=OSError):
            self.assertIsNone(baglanti.dinleme_adresi(ayar))

    def test_tailscale_adresi_degisirse_ayni_makineye_baglanir(self):
        ayar = {"host": "100.64.0.1", "tailscale_ad": "ana.ornek.ts.net"}
        cikti = mock.Mock(stdout='{"BackendState":"Running","Self":{"DNSName":"ana.ornek.ts.net.",'
                                 '"TailscaleIPs":["100.64.0.2"]}}')
        with mock.patch.object(baglanti, "adres_hazir_mi", side_effect=lambda h: h == "100.64.0.2"), \
                mock.patch.object(baglanti.subprocess, "run", return_value=cikti):
            self.assertEqual(baglanti.dinleme_adresi(ayar), "100.64.0.2")


if __name__ == "__main__":
    unittest.main()
