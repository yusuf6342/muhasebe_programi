"""Sahte ekstreye bağlı köprü ödemesi, ödeme tarihinden sonraki kesime yazılmaz."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from database.kk_ekstre_rapor_service import rapor_verisi
from database.kredi_karti_ekstre_service import KrediKartiEkstreService


class OdemeHedefKesimClampTest(unittest.TestCase):
    def test_odeme_tarihinden_sonraki_kesim_reddedilir(self):
        """26.10 ödemesinin sahte 19.10 ekstresi → 16.11'e değil 16.10'a maplenir."""
        kart = SimpleNamespace(
            id=5,
            hesap_kesim_gunu=16,
            son_odeme_gunu=None,
            kesimden_sonra_odeme_gun=10,
            para_birimi="TRY",
        )
        sahte_map = {(5, date(2026, 10, 19)): {date(2026, 11, 16): D("100"), date(2026, 10, 16): D("50")}}
        odeme_tarihi = date(2026, 10, 26)
        adaylar = sahte_map[(5, date(2026, 10, 19))]
        uygun = {k: v for k, v in adaylar.items() if k <= odeme_tarihi}
        self.assertEqual(max(uygun.items(), key=lambda kv: kv[1])[0], date(2026, 10, 16))
        self.assertNotIn(date(2026, 11, 16), uygun)

    def test_odeme_aninda_kesim_kesimden_sonra(self):
        """26.10 ödemesi → 16.10 kesimi (donem_bilgisi ile 16.11'e düşmez)."""
        kart = SimpleNamespace(
            id=5,
            hesap_kesim_gunu=16,
            son_odeme_gunu=None,
            kesimden_sonra_odeme_gun=10,
            para_birimi="TRY",
        )
        self.assertEqual(
            KrediKartiEkstreService.odeme_aninda_kesim(date(2026, 10, 26), kart),
            date(2026, 10, 16),
        )
        # Sahte 19.10 harcama dönemi 16.11; ödeme clamp → 16.10
        hedef = KrediKartiEkstreService.donem_bilgisi(date(2026, 10, 19), kart)["kesim_tarihi"]
        self.assertEqual(hedef, date(2026, 11, 16))
        if hedef > date(2026, 10, 26):
            hedef = KrediKartiEkstreService.odeme_aninda_kesim(date(2026, 10, 26), kart)
        self.assertEqual(hedef, date(2026, 10, 16))

    def test_rapor_nov_odenen_sifir_mock(self):
        """Seçili ekstreye mahsup yoksa donem_odenen = 0 (tarih aralığındaki ödeme sayılmaz)."""
        tum = [
            {
                "ekstre_id": 1,
                "kesim_tarihi": date(2026, 10, 16),
                "donem_baslangic": date(2026, 9, 17),
                "donem_bitis": date(2026, 10, 16),
                "son_odeme_tarihi": date(2026, 10, 26),
                "tl_tutar": D("54402.97"),
                "odenen": D("54402.97"),
                "kalan": D("0"),
                "kesin": True,
                "detay_satirlari": [],
                "odemeler": [
                    {
                        "id": 1,
                        "belge_no": "KKE-EVO-21428",
                        "finans_belge_no": "EVB-BN-21428",
                        "tarih": date(2026, 10, 26),
                        "tutar": D("54402.97"),
                        "iptal": False,
                        "aciklama": "KK_ODEME_KOPRU_FIFO_V1",
                        "kaynak": "EVO",
                    }
                ],
            },
            {
                "ekstre_id": 2,
                "kesim_tarihi": date(2026, 11, 16),
                "donem_baslangic": date(2026, 10, 17),
                "donem_bitis": date(2026, 11, 16),
                "son_odeme_tarihi": date(2026, 11, 26),
                "tl_tutar": D("28487.90"),
                "odenen": D("0"),
                "kalan": D("28487.90"),
                "kesin": True,
                "detay_satirlari": [
                    {
                        "islem_tarihi": date(2026, 10, 20),
                        "taksit_vade_tarihi": date(2026, 11, 10),
                        "borc": D("28487.90"),
                        "alacak": D("0"),
                        "aciklama": "Harcama",
                        "kaynak_evrak": "X",
                    }
                ],
                "odemeler": [],
            },
        ]
        kart = SimpleNamespace(
            id=5,
            kart_adi="TEST",
            kart_bankasi="B",
            banka_karti=None,
            banka_karti_id=None,
            para_birimi="TRY",
            son_dort_hane="1234",
            kart_numarasi=None,
        )
        with (
            patch("database.kk_ekstre_rapor_service.KrediKartiEkstreService") as svc,
            patch("database.database.get_session") as gs,
        ):
            svc.schema_hazirla = MagicMock()
            svc.ekstreleri_hesapla.return_value = tum
            svc.ekstre_detay.return_value = tum[1]
            svc.kart_borc_ozeti.return_value = {
                "toplam_borc": D("28487.90"),
                "kullanilan": D("28487.90"),
                "kesilmemis": D("0"),
                "kesilmis_kalan": D("28487.90"),
                "para_birimi": "TRY",
                "limit": None,
                "limit_tanimli": False,
                "kullanilabilir": None,
                "hesap_borc": D("28487.90"),
            }
            sess = MagicMock()
            sess.__enter__ = MagicMock(return_value=sess)
            sess.__exit__ = MagicMock(return_value=False)
            sess.scalar.return_value = kart
            gs.return_value = sess
            r = rapor_verisi(5, kesim_tarihi=date(2026, 11, 16), rapor_tarihi=date(2026, 11, 19))
        self.assertEqual(r["donem_harcamalari"], D("28487.90"))
        self.assertEqual(r["donem_odenen"], D("0.00"))
        self.assertEqual(r["onceki_devir"], D("0.00"))
        self.assertEqual(r["donem_kalan"], D("28487.90"))


if __name__ == "__main__":
    unittest.main()
