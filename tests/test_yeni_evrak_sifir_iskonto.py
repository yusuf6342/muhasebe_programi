"""Yeni evrak satırı sıfır iskonto ile başlar; manuel ve kayıtlı iskonto korunur.

Çalıştırma: .venv\\Scripts\\python.exe -m pytest tests/test_yeni_evrak_sifir_iskonto.py tests/test_fiyat_kaynagi.py -q
"""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.satis_faturasi_service import SatisFaturasiService
from fatura_urun_aktar_service import stoktan_satir_sablonu
from tests.test_fatura_miktar_birim import FaturaStokEntegrasyonTest

D = Decimal


def _dialog():
    d = MagicMock()
    d.satirlar = []
    d._fatura_kilitli = False
    d.depo.get.return_value = "ANA DEPO"
    d._doviz_para_birimi.get.return_value = "TRY"
    d._secili_musteri.return_value = None
    d._satir_listesini_yenile = MagicMock()
    d._toplamlari_guncelle = MagicMock()
    return d


class YeniSatirSifirIskontoTest(unittest.TestCase):
    def test_stok_karti_iskontosu_satis_satirina_yazilmaz(self):
        dialog = _dialog()
        stok = SimpleNamespace(
            id=7,
            stok_kodu="U1",
            stok_adi="Ürün 1",
            birim="Adet",
            barkod="123",
            barkodlar=[],
            kdv_orani=D("0"),
            iskonto_1=D("40"),
            iskonto_2=D("5"),
            iskonto_3=D("2"),
        )
        with patch("fatura_urun_aktar_service.stok_kartini_coz", return_value=stok), patch(
            "fatura_urun_aktar_service.birim_satis_fiyati", return_value=D("45")
        ), patch(
            "fatura_urun_aktar_service._musteri_fiyat", return_value=D("45")
        ), patch(
            "fatura_urun_aktar_service._kart_fiyatini_belge_pb_ye_cevir", side_effect=lambda *a, **k: a[3]
        ), patch(
            "database.fatura_kdv_service.satir_kdv_belirle", return_value=D("0")
        ), patch(
            "database.fiyat_kaynagi_service.satis_kdv_haric", return_value=(D("45"), None)
        ), patch(
            "fatura_urun_aktar_service.temel_miktar", return_value=D("1")
        ), patch(
            "fatura_urun_aktar_service.StokService.maliyetler",
            return_value={"fifo": 0, "son_alis": 0, "ortalama": 0, "agirlikli": 0},
        ):
            sablon = stoktan_satir_sablonu(dialog, urun_kodu="U1", urun_adi="Ürün 1")
        self.assertEqual(D(str(sablon["birim_satis_fiyati"])), D("45"))
        self.assertEqual(D(str(sablon["iskonto_orani"])), D("0"))
        self.assertEqual(D(str(sablon["iskonto_orani_2"])), D("0"))
        self.assertEqual(D(str(sablon["iskonto_orani_3"])), D("0"))
        brut, indirim, matrah = SatisFaturasiService._satir_net(
            D("1"), D(str(sablon["birim_satis_fiyati"])), sablon["iskonto_orani"], 0, 0
        )
        self.assertEqual(brut, D("45.00"))
        self.assertEqual(indirim, D("0"))
        self.assertEqual(matrah, D("45.00"))

    def test_barkod_satiri_kart_iskontosunu_almaz(self):
        from fatura_barkod_ui import _satira_uygula

        dialog = _dialog()
        dialog.satirlar = []
        stok = SimpleNamespace(stok_kodu="U1", iskonto_1=D("40"))
        with patch("fatura_barkod_ui._musteri_fiyat", return_value=D("45")), patch(
            "fatura_urun_aktar_service.urun_kartindan_tanimlayicilar",
            return_value=("123", "U1", "Ürün 1"),
        ), patch("fatura_barkod_ui.StokService.stoklari_ara", return_value=[stok]), patch(
            "fatura_barkod_ui.StokService.maliyetler", return_value={}
        ), patch("fatura_barkod_ui._satiri_vurgula"), patch(
            "fatura_satir_birim_service.temel_miktar", return_value=D("1")
        ), patch("satir_ici_urun_giris.ekleme_konumu", return_value=None):
            idx = _satira_uygula(
                dialog,
                {
                    "stok_kodu": "U1",
                    "stok_adi": "Ürün 1",
                    "birim": "Adet",
                    "birim_fiyat": D("45"),
                    "kdv_orani": D("0"),
                    "stok_id": 7,
                    "barkod": "123",
                },
                okutulan_barkod="123",
                birlestir=False,
            )
        self.assertEqual(idx, 0)
        satir = dialog.satirlar[0]
        self.assertEqual(D(str(satir["birim_satis_fiyati"])), D("45"))
        self.assertEqual(D(str(satir["iskonto_orani"])), D("0"))
        self.assertEqual(D(str(satir["iskonto_orani_2"])), D("0"))
        self.assertEqual(D(str(satir["iskonto_orani_3"])), D("0"))

    def test_siparis_irsaliye_alis_yeni_satir_sifir(self):
        from alis_ui import _AlisSatirGirisi
        from database.fiyat_kaynagi_service import FiyatSonucu
        from satis_irsaliyesi_ui import SatisIrsaliyesiDialog
        from satis_siparisi_ui import SatisSiparisiKarti

        siparis = SimpleNamespace(cari=None, _cari_fiyati=lambda kod, birim, ipucu: D("45"), _tl_fiyati_belge_parasina=lambda f: f)
        sip = SatisSiparisiKarti._degerlerden_satir(siparis, ("U1", "Ürün 1", "Adet", None, "45", "", "0"))
        self.assertEqual(D(str(sip["iskonto_orani"])), D("0"))
        self.assertEqual(D(str(sip["iskonto_orani_2"])), D("0"))
        self.assertEqual(D(str(sip["iskonto_orani_3"])), D("0"))
        self.assertEqual(D(str(sip["birim_fiyat"])), D("45"))

        irs = SimpleNamespace(_cari_fiyati=lambda kod, birim, ipucu: D("45"))
        ir = SatisIrsaliyesiDialog._degerlerden_satir(irs, ("U1", "Ürün 1", "Adet", None, "45", "", "0"))
        self.assertEqual(D(str(ir["iskonto_orani"])), D("0"))
        self.assertEqual(D(str(ir["birim_fiyat"])), D("45"))

        alis = SimpleNamespace(_fiyat_alani="birim_alis_fiyati")
        with patch(
            "fiyat_kaynagi_ui.alis_fiyati_coz",
            return_value=FiyatSonucu(D("100"), "SON_ALIS_TEDARIKCI", aciklama="test"),
        ):
            al = _AlisSatirGirisi._alis_satiri(alis, ("U1", "Ürün 1", "Adet", None, None, None, "20"))
        self.assertEqual(D(str(al["iskonto_orani"])), D("0"))
        self.assertEqual(D(str(al["iskonto_orani_2"])), D("0"))
        self.assertEqual(D(str(al["iskonto_orani_3"])), D("0"))
        self.assertEqual(D(str(al["birim_alis_fiyati"])), D("100"))

    def test_manuel_iskonto_yeniden_hesapta_kalir(self):
        brut, indirim, matrah = SatisFaturasiService._satir_net(D("1"), D("45"), D("10"), 0, 0)
        self.assertEqual(indirim, D("4.50"))
        self.assertEqual(matrah, D("40.50"))
        tekrar = SatisFaturasiService._satir_net(D("1"), D("45"), D("10"), 0, 0)
        self.assertEqual(tekrar, (brut, indirim, matrah))


class KayitliIskontoTest(unittest.TestCase):
    setUp = FaturaStokEntegrasyonTest.setUp
    tearDown = FaturaStokEntegrasyonTest.tearDown

    def test_manuel_iskonto_kayit_ve_yeniden_acilis(self):
        from database.satis_irsaliyesi_service import SatisIrsaliyesiService
        from database.satis_siparisi_service import SatisSiparisiService

        tarih = date(2026, 3, 1)
        fatura = SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": tarih,
                "vade_tarihi": tarih,
                "cari_id": self.cari_id,
                "depo": "ANA DEPO",
                "odeme_tutari": D("0"),
                "sales_person_id": 1,
            },
            [{
                "urun_kodu": "MB001",
                "urun_adi": "Birim Ürün",
                "miktar": D("1"),
                "birim": "Adet",
                "birim_fiyat": D("45"),
                "iskonto_orani": D("10"),
                "kdv_orani": D("0"),
            }],
        )
        acilan = SatisFaturasiService.getir(fatura.id)
        self.assertEqual(D(str(acilan.satirlar[0].iskonto_orani)), D("10"))
        self.assertEqual(D(str(acilan.satirlar[0].birim_fiyat)), D("45"))

        eski = SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": tarih,
                "vade_tarihi": tarih,
                "cari_id": self.cari_id,
                "depo": "ANA DEPO",
                "odeme_tutari": D("0"),
                "sales_person_id": 1,
            },
            [{
                "urun_kodu": "MB001",
                "urun_adi": "Birim Ürün",
                "miktar": D("1"),
                "birim": "Adet",
                "birim_fiyat": D("45"),
                "iskonto_orani": D("40"),
                "kdv_orani": D("0"),
            }],
        )
        eski_ac = SatisFaturasiService.getir(eski.id)
        self.assertEqual(D(str(eski_ac.satirlar[0].iskonto_orani)), D("40"))
        self.assertEqual(D(str(eski_ac.satirlar[0].birim_fiyat)), D("45"))

        siparis = SatisSiparisiService.kaydet(
            {
                "siparis_tarihi": tarih,
                "termin_tarihi": date(2026, 3, 20),
                "cari_id": self.cari_id,
                "depo": "ANA DEPO",
            },
            [{
                "urun_kodu": "MB001",
                "urun_adi": "Birim Ürün",
                "miktar": D("1"),
                "birim": "Adet",
                "birim_satis_fiyati": D("45"),
                "iskonto_orani": D("10"),
                "kdv_orani": D("0"),
            }],
            None,
        )
        sip_ac = SatisSiparisiService.getir(siparis.id)
        self.assertEqual(D(str(sip_ac.satirlar[0].iskonto_orani)), D("10"))

        irsaliye = SatisIrsaliyesiService.kaydet(
            {"irsaliye_tarihi": tarih, "cari_id": self.cari_id, "depo": "ANA DEPO"},
            [{
                "urun_kodu": "MB001",
                "urun_adi": "Birim Ürün",
                "miktar": D("1"),
                "birim": "Adet",
                "birim_fiyat": D("45"),
                "iskonto_orani": D("10"),
                "kdv_orani": D("0"),
            }],
        )
        ir_ac = SatisIrsaliyesiService.getir(irsaliye.id)
        self.assertEqual(D(str(ir_ac.satirlar[0].iskonto_orani)), D("10"))


if __name__ == "__main__":
    unittest.main()
