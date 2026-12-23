"""Cariye özel ürün arama ve ürün hareketleri (izole SQLite)."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from database.alis_faturasi_service import AlisFaturasiService
from database.alis_iade_faturasi_service import AlisIadeFaturasiService
from database.cari_urun_hareket_service import BOS_SONUC, CariUrunHareketService
from database.database import get_session
from database.models.cari import Cari
from database.models.stok import StokKarti
from database.satis_faturasi_service import SatisFaturasiService
from database.satis_iade_faturasi_service import SatisIadeFaturasiService
from database.satis_irsaliyesi_service import SatisIrsaliyesiService
from tests.stok_test_ortami import StokOrtami

D = Decimal
GUN = date(2026, 3, 10)
ESKI = date(2026, 1, 8)


class CariUrunHareketTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami(self._testMethodName[:18])
        self.u2 = self.o.urun_ekle("U002", "İkinci Ürün")
        with get_session() as s:
            self.u1 = int(s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == "U001")))
            s.add(Cari(cari_kodu="M002", unvan="İkinci Müşteri", cari_turu="Müşteri", aktif=True))
            s.flush()
            self.mus2 = int(s.scalar(select(Cari.id).where(Cari.cari_kodu == "M002")))

    def tearDown(self):
        self.o.kapat()

    def _stok(self):
        return self.u1

    def test_cari_kimligi_olmadan_arama_yok(self):
        with self.assertRaisesRegex(ValueError, "Önce cari seçin"):
            CariUrunHareketService.urun_adaylari(0, "ürün")

    def test_iki_cari_ortak_urun_ve_baska_urun(self):
        self.o.alis(20, 10, GUN)
        self.o.satis(3, 20, GUN)
        ikinci = SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": GUN,
                "vade_tarihi": GUN,
                "cari_id": self.mus2,
                "depo": "ANA DEPO",
                "sales_person_id": 1,
            },
            [{
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "miktar": D("5"),
                "birim": "Adet",
                "birim_fiyat": D("30"),
                "kdv_orani": D("20"),
            }],
        )
        SatisFaturasiService.onayla(ikinci.id)
        self.o.alis(4, 8, GUN, kod="U002")

        a_aday = {x["stok_kodu"] for x in CariUrunHareketService.urun_adaylari(self.o.mus_id)}
        b_aday = {x["stok_kodu"] for x in CariUrunHareketService.urun_adaylari(self.mus2)}
        t_aday = {x["stok_kodu"] for x in CariUrunHareketService.urun_adaylari(self.o.ted_id)}
        self.assertEqual(a_aday, {"U001"})
        self.assertEqual(b_aday, {"U001"})
        self.assertIn("U002", t_aday)
        self.assertNotIn("U002", a_aday)

        a = CariUrunHareketService.urun_hareketleri(self.o.mus_id, self._stok())
        b = CariUrunHareketService.urun_hareketleri(self.mus2, self._stok())
        self.assertEqual(len(a["satirlar"]), 1)
        self.assertEqual(a["satirlar"][0]["miktar"], D("3"))
        self.assertEqual(a["ozet"]["satis"]["miktar"]["Adet"], D("3"))
        self.assertEqual(len(b["satirlar"]), 1)
        self.assertEqual(b["satirlar"][0]["miktar"], D("5"))
        self.assertTrue(all(s["belge_id"] for s in a["satirlar"] + b["satirlar"]))

    def test_turkce_cok_kelime_ve_bos_sonuc(self):
        self.o.alis(5, 10, GUN, kod="U002")
        bulunan = CariUrunHareketService.urun_adaylari(self.o.ted_id, "  IKINCI   urun ")
        self.assertEqual([x["stok_kodu"] for x in bulunan], ["U002"])
        yok = CariUrunHareketService.urun_adaylari(self.o.mus_id, "ikinci")
        self.assertEqual(yok, [])
        hareket = CariUrunHareketService.urun_hareketleri(self.o.mus_id, self.u2)
        self.assertEqual(hareket["satirlar"], [])
        self.assertEqual(hareket["bos_mesaj"], BOS_SONUC)

    def test_iki_yon_eski_tarih_iade_ve_cift_satir(self):
        self.o.alis(30, 10, ESKI)
        alis_m = AlisFaturasiService.kaydet(
            {
                "fatura_tarihi": GUN,
                "vade_tarihi": GUN,
                "cari_id": self.o.mus_id,
                "depo": "ANA DEPO",
            },
            [{
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "miktar": D("2"),
                "birim": "Adet",
                "birim_fiyat": D("11"),
                "kdv_orani": D("0"),
            }],
        )
        self.assertTrue(alis_m.id)
        fatura = SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": GUN,
                "vade_tarihi": GUN,
                "cari_id": self.o.mus_id,
                "depo": "ANA DEPO",
                "sales_person_id": 1,
            },
            [
                {
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": D("2"),
                    "birim": "Adet",
                    "birim_fiyat": D("20"),
                    "kdv_orani": D("0"),
                },
                {
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": D("1"),
                    "birim": "Adet",
                    "birim_fiyat": D("25"),
                    "kdv_orani": D("0"),
                },
            ],
        )
        SatisFaturasiService.onayla(fatura.id)
        acik = SatisFaturasiService.getir(fatura.id)
        SatisIadeFaturasiService.kaydet(
            {
                "iade_tarihi": GUN,
                "cari_id": self.o.mus_id,
                "depo": "ANA DEPO",
                "kaynak_fatura_id": fatura.id,
            },
            [{
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "miktar": D("1"),
                "birim": "Adet",
                "birim_fiyat": D("20"),
                "kdv_orani": D("0"),
                "kaynak_fatura_satiri_id": acik.satirlar[0].id,
            }],
        )
        alis = AlisFaturasiService.getir(
            AlisFaturasiService.kaydet(
                {"fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": self.o.ted_id, "depo": "ANA DEPO"},
                [{
                    "urun_kodu": "U001",
                    "urun_adi": "Test Ürün",
                    "miktar": D("4"),
                    "birim": "Adet",
                    "birim_fiyat": D("10"),
                    "kdv_orani": D("0"),
                }],
            ).id
        )
        AlisIadeFaturasiService.kaydet_ve_onayla(
            {"iade_tarihi": GUN, "cari_id": self.o.ted_id, "depo": "ANA DEPO"},
            [{
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "miktar": D("1"),
                "birim": "Adet",
                "birim_fiyat": D("10"),
                "kdv_orani": D("0"),
                "kaynak_fatura_satiri_id": alis.satirlar[0].id,
            }],
            kaynaksiz_gerekce="Test kaynak bağlantısı",
        )

        musteri = CariUrunHareketService.urun_hareketleri(self.o.mus_id, self._stok())
        turler = [s["belge_turu"] for s in musteri["satirlar"]]
        self.assertEqual(turler.count("Satış"), 2)
        self.assertEqual(turler.count("Alış"), 1)
        self.assertEqual(turler.count("Satış İade"), 1)
        self.assertEqual(len({s["satir_id"] for s in musteri["satirlar"] if s["belge_turu"] == "Satış"}), 2)
        self.assertEqual(musteri["ozet"]["satis"]["miktar"]["Adet"], D("3"))
        self.assertEqual(musteri["ozet"]["satis_iade"]["miktar"]["Adet"], D("1"))
        self.assertEqual(musteri["ozet"]["net_satis_miktar"]["Adet"], D("2"))
        self.assertEqual(musteri["ozet"]["alis"]["miktar"]["Adet"], D("2"))

        eski = CariUrunHareketService.urun_hareketleri(
            self.o.ted_id, self._stok(), tarih_bas=ESKI, tarih_bit=ESKI
        )
        self.assertEqual(len(eski["satirlar"]), 1)
        self.assertEqual(eski["satirlar"][0]["tarih"], ESKI)

        ted = CariUrunHareketService.urun_hareketleri(self.o.ted_id, self._stok())
        self.assertEqual(ted["ozet"]["alis_iade"]["miktar"]["Adet"], D("1"))
        self.assertEqual(
            ted["ozet"]["net_alis_miktar"]["Adet"],
            ted["ozet"]["alis"]["miktar"]["Adet"] - D("1"),
        )

    def test_onaysiz_satis_toplama_girmez_irsaliye_cift_sayilmaz(self):
        self.o.alis(10, 10, GUN)
        bekleyen = self.o.satis(1, 20, GUN, onayla=False)
        irs = SatisIrsaliyesiService.kaydet(
            {"irsaliye_tarihi": GUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
            [{
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "miktar": D("2"),
                "birim": "Adet",
                "birim_fiyat": D("20"),
                "kdv_orani": D("0"),
            }],
        )
        SatisIrsaliyesiService.sevk_et(irs.id)
        acik = SatisIrsaliyesiService.getir(irs.id)
        fatura = SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": GUN,
                "vade_tarihi": GUN,
                "cari_id": self.o.mus_id,
                "depo": "ANA DEPO",
                "sales_person_id": 1,
            },
            [{
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "miktar": D("2"),
                "birim": "Adet",
                "birim_fiyat": D("20"),
                "kdv_orani": D("0"),
                "irsaliye_satiri_id": acik.satirlar[0].id,
            }],
        )
        SatisFaturasiService.onayla(fatura.id)
        sonuc = CariUrunHareketService.urun_hareketleri(self.o.mus_id, self._stok())
        turler = [s["belge_turu"] for s in sonuc["satirlar"]]
        self.assertNotIn("Satış İrsaliye", turler)
        satislar = [s for s in sonuc["satirlar"] if s["belge_turu"] == "Satış"]
        self.assertEqual(len(satislar), 2)
        onayli = [s for s in satislar if s["toplama_dahil"]]
        bekleyenler = [s for s in satislar if not s["toplama_dahil"]]
        self.assertEqual(len(onayli), 1)
        self.assertEqual(onayli[0]["kaynak_belge"], acik.irsaliye_no)
        self.assertEqual(len(bekleyenler), 1)
        self.assertEqual(bekleyenler[0]["belge_id"], bekleyen.id)
        self.assertIn("toplama dahil değil", bekleyenler[0]["durum"])
        self.assertEqual(sonuc["ozet"]["satis"]["miktar"]["Adet"], D("2"))
        self.assertEqual(sonuc["ozet"]["bekleyen_satir"], 1)

    def test_pasif_urun_iptal_ve_disa_aktarim(self):
        self.o.alis(6, 10, GUN)
        fatura = self.o.satis(2, 15, GUN)
        SatisFaturasiService.iptal_et(fatura.id, "test")
        sonuc = CariUrunHareketService.urun_hareketleri(self.o.mus_id, self._stok())
        self.assertEqual(sonuc["satirlar"], [])

        self.o.satis(2, 15, GUN)
        canli = CariUrunHareketService.urun_hareketleri(self.o.mus_id, self._stok())
        self.assertEqual(len(canli["satirlar"]), 1)
        paket = CariUrunHareketService.disa_aktarim_tablosu(
            CariUrunHareketService.cari_baslik(self.o.mus_id),
            canli["urun"],
            canli["satirlar"],
            canli["ozet"],
            {"tur": "Tümü", "tarih": "Tüm tarihler", "depo": "Tümü", "sube": "Tümü"},
        )
        self.assertEqual(len(paket["satirlar"]), len(canli["satirlar"]))
        self.assertIn("M001", paket["cari"])
        self.assertEqual(paket["ozet"]["satis"]["miktar"]["Adet"], canli["ozet"]["satis"]["miktar"]["Adet"])
        self.assertEqual(canli["satirlar"][0]["belge_id"], SatisFaturasiService.getir(
            canli["satirlar"][0]["belge_id"]
        ).id)

        with get_session() as s:
            kart = s.get(StokKarti, self._stok())
            kart.aktif = False
        self.assertEqual(CariUrunHareketService.urun_adaylari(self.o.mus_id), [])
        gizli = CariUrunHareketService.urun_hareketleri(self.o.mus_id, self._stok())
        self.assertEqual(gizli["satirlar"], [])

    def test_evrak_acma_kimlik_kullanir(self):
        import inspect

        from belge_onizleme_ui import belge_id_ile_ac
        from cari_urun_arama_ui import evrak_ac

        kaynak = inspect.getsource(evrak_ac)
        self.assertIn("belge_id_ile_ac", kaynak)
        self.assertIn("belge_id", kaynak)
        self.assertTrue(callable(belge_id_ile_ac))
        imza = inspect.signature(belge_id_ile_ac)
        self.assertIn("belge_id", imza.parameters)


if __name__ == "__main__":
    unittest.main()
