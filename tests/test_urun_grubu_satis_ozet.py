"""Ürün grubu satış özeti — yalnız geçici firma veritabanı."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from database import donen_sermaye_service as ds
from database import giris_ozet_service as go
from database.database import get_session
from database.models.stok import StokGrubu, StokKarti
from database.satis_faturasi_service import SatisFaturasiService
from database.satis_iade_faturasi_service import SatisIadeFaturasiService
from database.stok_grup_service import SEVIYE_ANA, SEVIYE_TALI
from database.stok_service import StokService
from tests.stok_test_ortami import StokOrtami


D = Decimal
GUN = date(2026, 10, 10)


def _satir(kod: str, miktar, fiyat) -> dict:
    return {
        "urun_kodu": kod,
        "urun_adi": kod,
        "miktar": D(str(miktar)),
        "birim": "Adet",
        "birim_fiyat": D(str(fiyat)),
        "iskonto_orani": D("0"),
        "kdv_orani": D("20"),
    }


class UrunGrubuSatisOzetTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("urun_grubu_satis_ozet")
        go.onbellegi_temizle()
        with get_session() as s:
            ana1 = StokGrubu(kod="A1", ad="Ana 1", seviye=SEVIYE_ANA, sira_no=10, aktif=True)
            ana2 = StokGrubu(kod="A2", ad="Ana 2", seviye=SEVIYE_ANA, sira_no=20, aktif=True)
            dem = StokGrubu(kod="12", ad="DEMİRBAŞLAR", seviye=SEVIYE_ANA, sira_no=90, aktif=True)
            dem2 = StokGrubu(kod="DMR", ad="Demirbaş", seviye=SEVIYE_ANA, sira_no=91, aktif=True)
            s.add_all([ana1, ana2, dem, dem2])
            s.flush()
            tali = StokGrubu(
                kod="T1", ad="Tali 1", seviye=SEVIYE_TALI,
                parent_id=ana1.id, sira_no=10, aktif=True,
            )
            s.add(tali)
            s.flush()
            u1 = s.scalar(s.query(StokKarti).filter(StokKarti.stok_kodu == "U001").statement)
            u1.ana_grup_id = ana1.id
            u2 = StokKarti(
                stok_kodu="U002", stok_adi="Ürün 2", birim="Adet",
                aktif=True, is_deleted=False, minimum_stok=D("0"),
                ana_grup_id=ana1.id, tali_grup_id=tali.id,
            )
            u3 = StokKarti(
                stok_kodu="U003", stok_adi="Demirbaş ürün", birim="Adet",
                aktif=True, is_deleted=False, minimum_stok=D("0"),
                ana_grup_id=dem.id,
            )
            u4 = StokKarti(
                stok_kodu="U004", stok_adi="İşaretli demirbaş", birim="Adet",
                aktif=True, is_deleted=False, minimum_stok=D("0"),
                ana_grup_id=dem2.id, kart_turu="Demirbaş",
            )
            s.add_all([u2, u3, u4])
            self.ana1_id = int(ana1.id)
            self.ana2_id = int(ana2.id)
            self.tali_id = int(tali.id)
            self.dem_id = int(dem.id)
            self.dem2_id = int(dem2.id)

        # Yalnız Demirbaş işaretli; DEMİRBAŞLAR ada göre panelden düşer
        ds.demirbas_gruplarini_kaydet({self.dem2_id})
        self.o.alis(10, 10, date(2026, 10, 1), kod="U001")
        self.o.alis(10, 10, date(2026, 10, 1), kod="U002")
        self.o.alis(5, 20, date(2026, 10, 1), kod="U003")
        self.o.alis(2, 50, date(2026, 10, 1), kod="U004")
        fatura = SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": GUN,
                "vade_tarihi": GUN,
                "cari_id": self.o.mus_id,
                "depo": "ANA DEPO",
                "odeme_tutari": D("0"),
                "sales_person_id": 1,
            },
            [_satir("U001", 1, 100), _satir("U002", 1, 200)],
        )
        SatisFaturasiService.onayla(fatura.id)
        SatisIadeFaturasiService.kaydet(
            {
                "iade_tarihi": GUN,
                "cari_id": self.o.mus_id,
                "depo": "ANA DEPO",
                "aciklama": None,
                "iade_odeme_tutari": D("0"),
            },
            [_satir("U002", 1, 50)],
        )

    def tearDown(self):
        self.o.kapat()
        go.onbellegi_temizle()

    def test_genel_net_satis_ve_drill_toplami(self):
        with (
            patch.object(go, "alis_bolumu") as alis,
            patch.object(go, "odeme_bolumu") as odeme,
        ):
            sonuc = go.hesapla(GUN, bugun=GUN, dahil={"satis", "urun_grup"})
        alis.assert_not_called()
        odeme.assert_not_called()
        self.assertTrue(sonuc["alis"]["yuklenmedi"])
        self.assertTrue(sonuc["odeme"]["yuklenmedi"])
        satis = sonuc["satis"]["satirlar"]
        kok = sonuc["urun_grup"]

        self.assertEqual(kok["genel"]["gunluk"], satis["bugun"]["net"])
        self.assertEqual(kok["genel"]["aylik"], satis["ay"]["net"])
        self.assertEqual(
            sum((x["gunluk_net"] for x in kok["satirlar"]), D("0")),
            kok["genel"]["gunluk"],
        )
        adlar = [x["ad"] for x in kok["satirlar"]]
        self.assertEqual(adlar[:2], ["Ana 1", "Ana 2"])
        self.assertNotIn("DEMİRBAŞLAR", adlar)
        self.assertNotIn("Demirbaş", adlar)
        self.assertTrue(
            all(x["id"] not in {self.dem_id, self.dem2_id} for x in kok["satirlar"] if x["tur"] == "grup")
        )
        self.assertEqual(
            sum((D(str(x["fifo_stok"])) for x in kok["satirlar"]), D("0")),
            kok["genel"]["fifo_stok"],
        )

        with get_session() as s:
            b = go._Baglam(s, GUN, GUN, None)
            drill = go.urun_grubu_satis_bolumu(b, parent_id=self.ana1_id)
            fifo_map = StokService.fifo_envanter_degerleri(s, GUN)
        by_tur = {x["tur"]: x for x in drill["satirlar"]}
        self.assertEqual(by_tur["grup"]["id"], self.tali_id)
        self.assertEqual(
            drill["secili_toplam"]["gunluk"],
            sum((x["gunluk_net"] for x in drill["satirlar"]), D("0")),
        )
        self.assertEqual(drill["secili_toplam"]["gunluk"], D("300.00"))
        self.assertEqual(by_tur["grup"]["gunluk_net"], D("180.00"))
        self.assertEqual(by_tur["dogrudan"]["gunluk_net"], D("120.00"))
        self.assertEqual(
            drill["secili_toplam"]["fifo_stok"],
            sum((D(str(x["fifo_stok"])) for x in drill["satirlar"]), D("0")),
        )
        # U001: 9×10, U002: 10×10 (satış+iade net 0), U003 demirbaş hariç
        self.assertEqual(kok["genel"]["fifo_stok"], D("190.00"))
        ana1 = next(x for x in kok["satirlar"] if x["id"] == self.ana1_id)
        self.assertEqual(ana1["fifo_stok"], D("190.00"))
        tum_fifo = sum(
            (
                D(str(v["deger"]))
                for _key, v in fifo_map.items()
                if D(str(v["miktar"])) > 0
            ),
            D("0"),
        )
        self.assertGreater(tum_fifo, kok["genel"]["fifo_stok"])

    def test_urun_detayi_toplami_tiklanan_tutara_esit(self):
        with (
            patch.object(go, "alis_bolumu"),
            patch.object(go, "odeme_bolumu"),
        ):
            kok = go.hesapla(GUN, bugun=GUN, dahil={"satis", "urun_grup"})["urun_grup"]
        ana1 = next(x for x in kok["satirlar"] if x["id"] == self.ana1_id)
        with get_session() as s:
            b = go._Baglam(s, GUN, GUN, None)
            gun = go.urun_grubu_urun_detayi(
                b,
                tur="grup",
                hedef_id=self.ana1_id,
                donem="gunluk",
                beklenen_net=ana1["gunluk_net"],
            )
            ay = go.urun_grubu_urun_detayi(
                b,
                tur="grup",
                hedef_id=self.ana1_id,
                donem="aylik",
                beklenen_net=ana1["aylik_net"],
            )
            dogrudan = go.urun_grubu_urun_detayi(
                b,
                tur="dogrudan",
                hedef_id=self.ana1_id,
                donem="gunluk",
                beklenen_net=D("120.00"),
            )
            genel = go.urun_grubu_urun_detayi(
                b,
                tur="genel",
                hedef_id=None,
                donem="gunluk",
                beklenen_net=kok["genel"]["gunluk"],
            )
        self.assertEqual(gun["net"], ana1["gunluk_net"])
        self.assertEqual(gun["beklenen"], ana1["gunluk_net"])
        self.assertEqual(ay["net"], ana1["aylik_net"])
        self.assertEqual(dogrudan["net"], D("120.00"))
        self.assertEqual(genel["net"], kok["genel"]["gunluk"])
        kodlar = {u["urun_kodu"] for u in gun["urunler"] if u.get("urun_kodu")}
        self.assertEqual(kodlar, {"U001", "U002"})
        dog_kod = {u["urun_kodu"] for u in dogrudan["urunler"] if u.get("urun_kodu")}
        self.assertEqual(dog_kod, {"U001"})


if __name__ == "__main__":
    unittest.main()
