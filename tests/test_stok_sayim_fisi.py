"""Stok sayım fişi servisi: taslak / uygula / iptal, boş≠0, çift uygulama, birim, çakışma, maliyet (izole SQLite)."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from database.database import get_session
from database.models.alis_faturasi import AlisFaturasi
from database.models.cari import SatisHareketi
from database.models.satis_faturasi import SatisFaturasi
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu
from database.models.stok_sayim import (
    DURUM_FARK_VAR, DURUM_IPTAL, DURUM_TAMAM, DURUM_TASLAK, StokSayimFisi,
)
from database.stok_sayim_service import SayimUygulanmisHatasi, StokSayimService
from tests.stok_test_ortami import StokOrtami

D = Decimal
BUGUN = date(2026, 9, 10)


class SayimFisiTabani(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("sayim_fisi")
        self.o.alis(20, 10, date(2026, 9, 1), lot="L1")          # 20 adet @10
        with get_session() as s:
            self.stok_id = int(s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == "U001")))
            self.depo_id = int(s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO")))
            self.depo2_id = int(s.scalar(select(Depo.id).where(Depo.ad == "DEPO 2")))

    def tearDown(self):
        self.o.kapat()

    def _satir(self, sayilan, **ek):
        return {"stok_id": self.stok_id, "sayilan_miktar": sayilan, **ek}

    def _taslak(self, sayilan, **ek):
        return StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [self._satir(sayilan, **ek)])

    def _sayim_sayisi(self, tur):
        return self.o.hareket_sayisi(tur)

    def _fis(self, fis_id):
        with get_session() as s:
            f = s.get(StokSayimFisi, fis_id)
            return f.durum, [(Decimal(str(x.sistem_miktar)) if x.sistem_miktar is not None else None,
                              Decimal(str(x.sayilan_miktar)) if x.sayilan_miktar is not None else None,
                              Decimal(str(x.fark))) for x in f.satirlar]


class TaslakVeUygulaTest(SayimFisiTabani):
    def test_taslak_stogu_degistirmez(self):
        fis_id = self._taslak(15)
        durum, satirlar = self._fis(fis_id)
        self.assertEqual(durum, DURUM_TASLAK)
        self.assertEqual(satirlar[0], (D("20"), D("15"), D("-5")))
        self.assertEqual(self.o.lot_toplam(), D("20"))
        self.assertEqual(self._sayim_sayisi("SAYIM ÇIKIŞ"), 0)

    def test_eksik_fifo_cikis(self):
        fis_id = self._taslak(15)
        sonuc = StokSayimService.uygula(fis_id)
        self.assertEqual(sonuc["durum"], DURUM_FARK_VAR)
        self.assertEqual(self.o.lot_toplam(), D("15"))
        self.assertEqual(self.o.hareket_bakiye(), D("15"))
        self.assertEqual(self._sayim_sayisi("SAYIM ÇIKIŞ"), 1)

    def test_fazla_lot_acar_maliyet_oneriden(self):
        fis_id = self._taslak(25)
        StokSayimService.uygula(fis_id)
        self.assertEqual(self.o.lot_toplam(), D("25"))
        self.assertEqual(self.o.lot_deger(), D("250"))     # 5 adet 10 TL'den (son lot maliyeti)
        self.assertEqual(self._sayim_sayisi("SAYIM GİRİŞ"), 1)
        with get_session() as s:
            lot = s.scalar(select(StokLotu).where(StokLotu.tedarikci == "SAYIM"))
            self.assertEqual(Decimal(str(lot.kalan_miktar)), D("5"))
            self.assertEqual(Decimal(str(lot.birim_maliyet)), D("10"))

    def test_esit_sayim_hareket_uretmez(self):
        fis_id = self._taslak(20)
        sonuc = StokSayimService.uygula(fis_id)
        self.assertEqual(sonuc["durum"], DURUM_TAMAM)
        self.assertEqual(self._sayim_sayisi("SAYIM ÇIKIŞ") + self._sayim_sayisi("SAYIM GİRİŞ"), 0)
        self.assertEqual(self.o.lot_toplam(), D("20"))

    def test_bos_sayilan_sayilmadi_sifir_ise_sifir_sayildi(self):
        bos = self._taslak("")
        with self.assertRaises(ValueError):
            StokSayimService.uygula(bos)      # hiç sayılmış satır yok
        self.assertEqual(self.o.lot_toplam(), D("20"))
        sifir = self._taslak(0)
        StokSayimService.uygula(sifir)
        self.assertEqual(self.o.lot_toplam(), D("0"))
        self.assertEqual(self.o.hareket_bakiye(), D("0"))

    def test_cift_uygulama_ikinci_hareket_uretmez(self):
        fis_id = self._taslak(15)
        StokSayimService.uygula(fis_id)
        with self.assertRaises(SayimUygulanmisHatasi):
            StokSayimService.uygula(fis_id)
        self.assertEqual(self.o.lot_toplam(), D("15"))
        self.assertEqual(self._sayim_sayisi("SAYIM ÇIKIŞ"), 1)

    def test_ayni_urun_iki_satir_reddedilir(self):
        with self.assertRaises(ValueError):
            StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [self._satir(5), self._satir(6)])

    def test_birim_cevirisi_koli(self):
        fis_id = self._taslak(1, birim="Koli")           # 1 koli = 12 adet → fark -8
        StokSayimService.uygula(fis_id)
        self.assertEqual(self.o.lot_toplam(), D("12"))

    def test_tanimsiz_birim_reddedilir(self):
        with self.assertRaises(ValueError):
            self._taslak(1, birim="Palet")

    def test_negatif_sayilan_reddedilir(self):
        with self.assertRaises(ValueError):
            self._taslak(-1)

    def test_taslak_guncellenir_uygulanmis_degismez(self):
        fis_id = self._taslak(15)
        StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [self._satir(18)], fis_id=fis_id)
        self.assertEqual(self._fis(fis_id)[1][0][1], D("18"))
        StokSayimService.uygula(fis_id)
        with self.assertRaises(SayimUygulanmisHatasi):
            StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [self._satir(1)], fis_id=fis_id)

    def test_fazla_maliyet_yoksa_reddedilir_ve_sifir_maliyet_reddedilir(self):
        yeni = self.o.urun_ekle("U002", "Maliyetsiz Ürün")
        fis_id = StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [{"stok_id": yeni, "sayilan_miktar": 3}])
        with self.assertRaises(ValueError):
            StokSayimService.uygula(fis_id)           # lot/alış yok → maliyet uydurulmaz
        sifir = StokSayimService.taslak_kaydet(
            self.depo_id, BUGUN, [{"stok_id": yeni, "sayilan_miktar": 3, "birim_maliyet": 0}])
        # maliyet yalnız fazla satırda taslağa yazılır; 0 verilirse uygulamada öneri yok → hata
        with self.assertRaises(ValueError):
            StokSayimService.uygula(sifir)
        ok = StokSayimService.taslak_kaydet(
            self.depo_id, BUGUN, [{"stok_id": yeni, "sayilan_miktar": 3, "birim_maliyet": "12.5"}])
        StokSayimService.uygula(ok)
        self.assertEqual(self.o.lot_toplam(kod="U002"), D("3"))
        self.assertEqual(self.o.lot_deger(kod="U002"), D("37.5"))

    def test_depo_bazli_sistem_miktari(self):
        fis_id = StokSayimService.taslak_kaydet(self.depo2_id, BUGUN, [self._satir(0)])
        self.assertEqual(self._fis(fis_id)[1][0][0], D("0"))
        StokSayimService.uygula(fis_id)
        self.assertEqual(self.o.lot_toplam(depo="ANA DEPO"), D("20"))

    def test_cari_ve_fatura_etkisi_yok(self):
        def say():
            with get_session() as s:
                return tuple(int(s.scalar(select(func.count()).select_from(m))) for m in (AlisFaturasi, SatisFaturasi, SatisHareketi))

        once = say()
        StokSayimService.uygula(self._taslak(15))
        StokSayimService.uygula(self._taslak(30))
        self.assertEqual(say(), once)     # fatura / cari hareketi üretilmez


class CakismaVeIptalTest(SayimFisiTabani):
    def test_sayimdan_sonra_hareket_eski_farki_sessizce_uygulamaz(self):
        from database.stok_sayim_service import SayimReferansDegistiHatasi

        fis_id = StokSayimService.taslak_kaydet(
            self.depo_id, BUGUN, [self._satir(18)], sayim_zamani=datetime.now())
        self.o.satis(5, 20, BUGUN)                        # sayımdan sonra gerçek satış: 20→15
        self.assertEqual(self.o.lot_toplam(), D("15"))
        with self.assertRaises(SayimReferansDegistiHatasi) as e:
            StokSayimService.uygula(fis_id)
        r = e.exception.satirlar[0]
        self.assertEqual((r["referans_miktar"], r["guncel_miktar"], r["sonraki_hareket"]), (D("20"), D("15"), 1))
        self.assertEqual(self.o.lot_toplam(), D("15"))     # stok değişmedi
        self.assertEqual(self._fis(fis_id)[0], DURUM_TASLAK)
        # Yeniden doğrulama: referans güncel miktara alınır, sayılan korunur
        StokSayimService.referansi_yenile(fis_id)
        self.assertEqual(self._fis(fis_id)[1][0], (D("15"), D("18"), D("3")))
        StokSayimService.uygula(fis_id)
        self.assertEqual(self.o.lot_toplam(), D("18"))

    def test_taslak_iptal_stok_degistirmez(self):
        fis_id = self._taslak(15)
        r = StokSayimService.iptal(fis_id, "Yanlış sayım")
        self.assertFalse(r["stok_geri_alindi"])
        self.assertEqual(self._fis(fis_id)[0], DURUM_IPTAL)
        with self.assertRaises(SayimUygulanmisHatasi):
            StokSayimService.uygula(fis_id)
        self.assertEqual(self.o.lot_toplam(), D("20"))

    def test_uygulanmis_eksik_iptal_stogu_geri_getirir(self):
        fis_id = self._taslak(15)
        StokSayimService.uygula(fis_id)
        r = StokSayimService.iptal(fis_id, "Hatalı sayım")
        self.assertTrue(r["stok_geri_alindi"])
        self.assertEqual(self.o.lot_toplam(), D("20"))
        self.assertEqual(self._sayim_sayisi("SAYIM ÇIKIŞ"), 0)
        self.assertEqual(self._fis(fis_id)[0], DURUM_IPTAL)

    def test_uygulanmis_fazla_iptal_lotu_siler_satis_varsa_reddeder(self):
        fis_id = self._taslak(25)
        StokSayimService.uygula(fis_id)
        StokSayimService.iptal(fis_id, "Hatalı")
        self.assertEqual(self.o.lot_toplam(), D("20"))
        fis2 = self._taslak(25)
        StokSayimService.uygula(fis2)
        self.o.satis(24, 30, BUGUN)                       # FIFO: ilk lot (20) + sayım lotundan 4
        with self.assertRaises(ValueError):
            StokSayimService.iptal(fis2, "Geç kalındı")
        self.assertEqual(self.o.lot_toplam(), D("1"))

    def test_iptal_nedeni_zorunlu(self):
        fis_id = self._taslak(15)
        with self.assertRaises(ValueError):
            StokSayimService.iptal(fis_id, "  ")

    def test_kaydet_ve_onayla_tek_adim_eski_api(self):
        fis_id = StokSayimService.kaydet_ve_onayla(
            self.depo_id, BUGUN, [{**self._satir(19), "sistem_miktar": 20}])
        self.assertEqual(self._fis(fis_id)[0], DURUM_FARK_VAR)
        self.assertEqual(self.o.lot_toplam(), D("19"))


class RaporTest(SayimFisiTabani):
    def test_sayim_farklari_taslak_ve_iptal_disarida_uygulanan_bir_kez(self):
        from database import stok_rapor_service as srv

        taslak = self._taslak(10)
        uygulanan = self._taslak(15)
        StokSayimService.uygula(uygulanan)
        iptal = self._taslak(12)
        StokSayimService.iptal(iptal, "Hatalı")
        r = srv.sayim_farklari()
        self.assertEqual(len(r["satirlar"]), 1)
        satir = r["satirlar"][0]
        self.assertEqual(satir["fis_id"], uygulanan)
        self.assertEqual((satir["sistem"], satir["sayilan"], satir["fark"]), (D("20"), D("15"), D("-5")))
        self.assertEqual(satir["maliyet_farki"], D("-50.00"))
        self.assertNotEqual(satir["fis_id"], taslak)

    def test_donusturulmus_satir_gecmisten_gelen_fark_olarak_gorunur(self):
        from database import stok_rapor_service as srv

        with get_session() as s:
            fis = StokSayimFisi(fis_no="SYM900002", fis_tarihi=date(2026, 9, 5), depo_id=self.depo_id,
                                durum=DURUM_FARK_VAR, eski_belge_tur="ALIS", eski_belge_no="MCC-7",
                                uygulayan="Dönüşüm")
            s.add(fis)
            s.flush()
            from database.models.stok_sayim import StokSayimSatiri
            fis.satirlar.append(StokSayimSatiri(stok_id=self.stok_id, sistem_miktar=None, sayilan_miktar=None,
                                                fark=D("3"), birim_maliyet=D("10"), eski_fark=True))
            s.add(StokHareketi(tarih=date(2026, 9, 5), hareket_turu="SAYIM GİRİŞ", belge_no="SYM900002",
                               stok_id=self.stok_id, depo_id=self.depo_id, miktar=D("3"), birim_maliyet=D("10")))
        r = srv.sayim_farklari()
        satir = next(x for x in r["satirlar"] if x["fis_no"] == "SYM900002")
        self.assertIsNone(satir["sistem"])
        self.assertIsNone(satir["sayilan"])
        self.assertEqual(satir["fark"], D("3"))
        self.assertEqual(satir["maliyet_farki"], D("30.00"))
        self.assertIn("MCC-7", satir["neden"])
        self.assertEqual(satir["sonraki"], "")

    def test_sayim_stok_hareketi_satis_ve_alis_ciro_raporunu_etkilemez(self):
        from database.models.stok import StokHareketi as H

        StokSayimService.uygula(self._taslak(25))
        with get_session() as s:
            turler = {t for (t,) in s.execute(select(H.hareket_turu).where(H.belge_no.like("SYM%"))).all()}
        self.assertEqual(turler, {"SAYIM GİRİŞ"})        # satış/alış faturası hareket türü değil


class Arama_ve_ListeTest(SayimFisiTabani):
    def test_urun_bul_kod_barkod_ve_depo_miktari(self):
        with get_session() as s:
            s.get(StokKarti, self.stok_id).barkod = "8690000000011"
        r = StokSayimService.urun_bul("U001", self.depo_id)
        self.assertEqual(r["stok_id"], self.stok_id)
        r2 = StokSayimService.urun_bul("8690000000011", self.depo_id)
        self.assertEqual(r2["stok_id"], self.stok_id)
        self.assertIsNone(StokSayimService.urun_bul("YOK-123", self.depo_id))

    def test_listele_durum_ve_getir(self):
        a = self._taslak(15)
        b = self._taslak(20)
        StokSayimService.uygula(b)
        hepsi = StokSayimService.listele()
        self.assertEqual({r["id"] for r in hepsi}, {a, b})
        tamam = StokSayimService.listele(durum=DURUM_TAMAM)
        self.assertEqual([r["id"] for r in tamam], [b])
        ayrinti = StokSayimService.getir(a)
        self.assertEqual(ayrinti["durum"], DURUM_TASLAK)

    def test_fis_numaralari_tekil_ve_artan(self):
        a = self._taslak(15)
        b = self._taslak(16)
        with get_session() as s:
            nolar = [s.get(StokSayimFisi, i).fis_no for i in (a, b)]
        self.assertEqual(len(set(nolar)), 2)
        self.assertTrue(nolar[0] < nolar[1])

    def test_tuketilmis_fazla_uygun_lota_baglaninca_geri_alinir(self):
        fis_id = self._taslak(25)
        StokSayimService.uygula(fis_id)
        self.o.alis(10, 10, BUGUN, lot="L2")
        fatura = self.o.satis(22, 30, BUGUN)
        # FIFO: önceki alış 20 biter, sayım lotundan 2 çıkar; L2 aynı gün sonra girdiği için satış kaynağı olmaz mı?
        # L2 satıştan önce girildi; satış 22 = 20 + 2. Sayım lotu tüketildi, L2 duruyor.
        StokSayimService.iptal(fis_id, "Tüketim uygun lota bağlandı")
        self.assertEqual(self._fis(fis_id)[0], DURUM_IPTAL)
        self.assertEqual(self.o.lot_toplam(), D("8"))
        with get_session() as s:
            satis_hareket = list(
                s.scalars(select(StokHareketi).where(StokHareketi.belge_no == fatura.fatura_no)).all()
            )
            self.assertEqual(sum((Decimal(str(h.miktar)) for h in satis_hareket), D("0")), D("22"))
            self.assertFalse(any((h.hareket_turu or "").startswith("SAYIM") for h in satis_hareket))
        with self.assertRaises(SayimUygulanmisHatasi):
            StokSayimService.iptal(fis_id, "Tekrar")
        self.assertEqual(self.o.lot_toplam(), D("8"))


if __name__ == "__main__":
    unittest.main()
