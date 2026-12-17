"""Stok sayımı: isimden arama, PC/sayılan/fark kuralı, parasal özet, biriken özet, bilanço, manuel takip."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select

from database.database import get_session
from database.models.finans import FinansHareketi
from database.models.genel_muhasebe import MuhasebeFisi
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu
from database.models.stok_sayim import DURUM_FARK_VAR, DURUM_TASLAK, StokSayimFisi
from database import stok_sayim_ozet_service as oz
from database.stok_sayim_service import SayimUygulanmisHatasi, StokSayimService
from tests.stok_test_ortami import StokOrtami

D = Decimal
BUGUN = date(2026, 9, 10)


class Taban(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("sayim_gelistirme")
        with get_session() as s:
            self.depo_id = int(s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO")))
            self.depo2_id = int(s.scalar(select(Depo.id).where(Depo.ad == "DEPO 2")))

    def tearDown(self):
        self.o.kapat()

    def sid(self, kod):
        with get_session() as s:
            return int(s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == kod)))

    def urun(self, kod, ad, pc=None, maliyet=10, depo="ANA DEPO"):
        self.o.urun_ekle(kod, ad)
        if pc:
            self.o.alis(pc, maliyet, date(2026, 9, 1), lot=f"L-{kod}", kod=kod, depo=depo)
        return self.sid(kod)

    def stok(self, kod, depo="ANA DEPO"):
        return self.o.lot_toplam(depo=depo, kod=kod)

    def hareketler(self, kod, tur=None):
        with get_session() as s:
            q = select(StokHareketi).where(StokHareketi.stok_id == self.sid(kod))
            if tur:
                q = q.where(StokHareketi.hareket_turu == tur)
            return [(h.hareket_turu, D(str(h.miktar)), D(str(h.birim_maliyet or 0)), h.belge_no)
                    for h in s.scalars(q).all()]

    def muhasebe_izi(self):
        with get_session() as s:
            return (s.scalar(select(func.count(FinansHareketi.id))), s.scalar(select(func.count(MuhasebeFisi.id))))


class AramaTest(Taban):
    def test_isimden_kismi_turkce_sifir_stok_ve_depo(self):
        a = self.urun("A1", "ÇELİK RAF AYAĞI", pc=5)
        b = self.urun("A2", "Çelik Raf Ayağı Uzun", pc=7, depo="DEPO 2")
        c = self.urun("A3", "Çelik raf bağlantısı")            # sıfır stok kartı
        r = StokSayimService.urun_ara("celik raf", self.depo_id)
        self.assertEqual({x["stok_id"] for x in r}, {a, b, c})
        miktar = {x["stok_id"]: x["sistem_miktar"] for x in r}
        self.assertEqual((miktar[a], miktar[b], miktar[c]), (D("5"), D("0"), D("0")))   # yalnız seçili depo
        self.assertEqual(len({x["stok_id"] for x in r}), 3)                              # kimlikle ayrık
        r2 = StokSayimService.urun_ara("AYAĞI", self.depo2_id)
        self.assertEqual({x["urun_kodu"]: x["sistem_miktar"] for x in r2}, {"A1": D("0"), "A2": D("7")})
        self.assertEqual(StokSayimService.urun_ara("zzzyok", self.depo_id), [])
        r3 = StokSayimService.urun_ara("bağlan", self.depo_id)
        self.assertEqual([x["urun_kodu"] for x in r3], ["A3"])
        for alan in ("urun_kodu", "barkod", "urun_adi", "birim", "sistem_miktar"):
            self.assertIn(alan, r3[0])

    def test_arama_taslak_satiri_tekrarlanmaz(self):
        a = self.urun("A1", "Vida Seti", pc=5)
        fis = StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [{"stok_id": a, "sayilan_miktar": 4}])
        with self.assertRaises(ValueError):
            StokSayimService.taslak_kaydet(
                self.depo_id, BUGUN,
                [{"stok_id": a, "sayilan_miktar": 4}, {"stok_id": a, "sayilan_miktar": 6}], fis_id=fis)
        self.assertEqual(len(StokSayimService.getir(fis)["satirlar"]), 1)


class FarkKuraliTest(Taban):
    def test_alti_ornek_ve_bos_satir_ayni_fiste(self):
        k = {
            "K1": (20, 30), "K2": (20, 16), "K3": (0, 7), "K4": (12, 0), "K5": (8, 8), "K6": (12, None),
        }
        ids = {}
        for kod, (pc, _sayilan) in k.items():
            ids[kod] = self.urun(kod, f"Ürün {kod}", pc=pc or None)
        # K3 (PC 0): son alış maliyeti bulunabilsin diye geçmiş alışı sıfırlanmış lot bırak
        self.o.alis(1, 9, date(2026, 8, 1), lot="K3-ESKI", kod="K3")
        self.o.satis(1, 20, date(2026, 8, 2), kod="K3")
        satirlar = [{"stok_id": ids[kod], "sayilan_miktar": s if s is not None else ""} for kod, (_p, s) in k.items()]
        fis = StokSayimService.taslak_kaydet(self.depo_id, BUGUN, satirlar)
        for kod, (pc, _s) in k.items():
            self.assertEqual(self.stok(kod), D(str(pc)))                # taslak stoğu değiştirmez
        on = StokSayimService.onizleme(fis)
        self.assertEqual(on["sayilan_satir"], 5)
        self.assertEqual(on["sayilmayan_satir"], 1)
        yon = {r["urun_kodu"]: r["yon"] for r in on["satirlar"]}
        self.assertEqual(yon["K1"], "SAYIM GİRİŞ")
        self.assertEqual(yon["K2"], "SAYIM ÇIKIŞ")
        self.assertEqual(yon["K5"], "Hareket yok")
        self.assertNotIn("K6", yon)
        StokSayimService.uygula(fis)
        self.assertEqual([self.stok(x) for x in k], [D("30"), D("16"), D("7"), D("0"), D("8"), D("12")])
        self.assertEqual([m[:2] for m in self.hareketler("K1", "SAYIM GİRİŞ")], [("SAYIM GİRİŞ", D("10"))])
        self.assertEqual([m[:2] for m in self.hareketler("K2", "SAYIM ÇIKIŞ")], [("SAYIM ÇIKIŞ", D("4"))])
        self.assertEqual([m[:2] for m in self.hareketler("K3", "SAYIM GİRİŞ")], [("SAYIM GİRİŞ", D("7"))])
        self.assertEqual([m[:2] for m in self.hareketler("K4", "SAYIM ÇIKIŞ")], [("SAYIM ÇIKIŞ", D("12"))])
        for kod in ("K5", "K6"):
            self.assertEqual(self.hareketler(kod, "SAYIM GİRİŞ") + self.hareketler(kod, "SAYIM ÇIKIŞ"), [])
        # hareketten fişe, fişten harekete
        fis_no = StokSayimService.getir(fis)["fis_no"]
        self.assertTrue(all(m[3] == fis_no for kod in ("K1", "K2", "K3", "K4") for m in self.hareketler(kod)[-1:]))
        satir = {s["urun_kodu"]: s for s in StokSayimService.getir(fis)["satirlar"]}
        self.assertTrue(satir["K1"]["hareket_idleri"] and not satir["K5"]["hareket_idleri"])

    def test_negatif_pc_ve_ondalik_ve_negatif_sayilan(self):
        a = self.urun("N1", "Kumaş", pc=None)
        with self.assertRaises(ValueError):
            StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [{"stok_id": a, "sayilan_miktar": "-1"}])
        self.o.alis(10, 4, date(2026, 9, 1), lot="N", kod="N1")
        fis = StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [{"stok_id": a, "sayilan_miktar": "12,5"}])
        StokSayimService.uygula(fis)
        self.assertEqual(self.stok("N1"), D("12.5"))

    def test_hata_halinde_yarim_uygulama_kalmaz(self):
        a = self.urun("H1", "Hata Bir", pc=5)
        b = self.urun("H2", "Hata İki")                      # lot/alış yok → fazla için maliyet bulunamaz
        fis = StokSayimService.taslak_kaydet(
            self.depo_id, BUGUN, [{"stok_id": a, "sayilan_miktar": 9}, {"stok_id": b, "sayilan_miktar": 3}])
        on = StokSayimService.onizleme(fis)
        self.assertFalse(on["uygulanabilir"])
        self.assertEqual(on["maliyet_eksik_satir"], 1)
        with self.assertRaises(ValueError):
            StokSayimService.uygula(fis)
        self.assertEqual(self.stok("H1"), D("5"))
        self.assertEqual(self.hareketler("H1", "SAYIM GİRİŞ"), [])
        self.assertEqual(StokSayimService.getir(fis)["durum"], DURUM_TASLAK)
        # kullanıcı maliyeti girince uygulanır
        StokSayimService.taslak_kaydet(
            self.depo_id, BUGUN,
            [{"stok_id": a, "sayilan_miktar": 9},
             {"stok_id": b, "sayilan_miktar": 3, "birim_maliyet": "7", "maliyet_kaynagi": "Kullanıcı"}], fis_id=fis)
        StokSayimService.uygula(fis)
        self.assertEqual((self.stok("H1"), self.stok("H2")), (D("9"), D("3")))

    def test_depo_karismaz(self):
        a = self.urun("D1", "Depo Ürünü", pc=10)
        self.o.alis(4, 10, date(2026, 9, 1), lot="L-D2", kod="D1", depo="DEPO 2")
        fis = StokSayimService.taslak_kaydet(self.depo2_id, BUGUN, [{"stok_id": a, "sayilan_miktar": 4}])
        self.assertEqual(StokSayimService.onizleme(fis)["hareketli_satir"], 0)
        StokSayimService.uygula(fis)
        self.assertEqual((self.stok("D1"), self.stok("D1", "DEPO 2")), (D("10"), D("4")))

    def test_taslak_acilinca_kayitli_pc_korunur_canli_stok_degisse_de(self):
        a = self.urun("R1", "Referans", pc=20)
        fis = StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [{"stok_id": a, "sayilan_miktar": 18}])
        self.o.satis(5, 20, BUGUN, kod="R1")
        satir = StokSayimService.getir(fis)["satirlar"][0]
        self.assertEqual(satir["sistem_miktar"], D("20"))       # fişte saklanan referans
        self.assertEqual(self.stok("R1"), D("15"))


class ParasalOrnekTest(Taban):
    def kur(self):
        a = self.urun("P1", "Fazla Ürün", pc=10, maliyet=50)       # 10 @50
        b = self.urun("P2", "Eksik Ürün", pc=10, maliyet=50)       # 10 @50 (FIFO 50)
        fis = StokSayimService.taslak_kaydet(
            self.depo_id, BUGUN, [{"stok_id": a, "sayilan_miktar": 20}, {"stok_id": b, "sayilan_miktar": 6}])
        return a, b, fis

    def test_500_giris_200_cikis_net_300_ekran_liste_ozet_bilanco(self):
        _a, _b, fis = self.kur()
        on = StokSayimService.onizleme(fis)
        self.assertEqual((on["giris_tutari"], on["cikis_tutari"], on["net_fark"]), (D("500.00"), D("200.00"), D("300.00")))
        taslak = StokSayimService.getir(fis)
        self.assertEqual(taslak["net_fark"], D("300.00"))
        self.assertFalse(taslak["tutar_kesin"])
        once = self.muhasebe_izi()
        StokSayimService.uygula(fis)
        self.assertEqual(self.muhasebe_izi(), once)                  # muhasebe / gelir-gider / kasa kaydı yok
        f = StokSayimService.getir(fis)
        self.assertTrue(f["tutar_kesin"])
        self.assertEqual((f["giris_tutari"], f["cikis_tutari"], f["net_fark"]), (D("500.00"), D("200.00"), D("300.00")))
        tutar = {s["urun_kodu"]: s["fark_tutari"] for s in f["satirlar"]}
        self.assertEqual(tutar, {"P1": D("500.00"), "P2": D("-200.00")})
        liste = StokSayimService.listele()[0]
        self.assertEqual((liste["giris_tutari"], liste["cikis_tutari"], liste["net_fark"]),
                         (D("500.00"), D("200.00"), D("300.00")))
        o = oz.ozet()
        self.assertEqual((o["toplam_giris"], o["toplam_cikis"], o["net_fark"], o["bekleyen_net"]),
                         (D("500.00"), D("200.00"), D("300.00"), D("300.00")))
        self.assertTrue(o["tam"])
        self.assertEqual(len(o["fisler"]), 1)
        self.assertEqual({s["urun_kodu"]: s["net_fark"] for s in o["satirlar"]}, {"P1": D("500.00"), "P2": D("-200.00")})
        b = oz.bilanco_ozeti(BUGUN)
        self.assertEqual((b["net_fark"], b["bekleyen_net"], b["toplam_giris"], b["toplam_cikis"]),
                         (D("300.00"), D("300.00"), D("500.00"), D("200.00")))
        self.assertEqual(self.muhasebe_izi(), once)

    def test_biriken_ozet_bir_kez_taslak_iptal_ve_kapsam(self):
        _a, _b, fis = self.kur()
        # taslak kesin toplama girmez
        self.assertEqual(oz.ozet()["net_fark"], D("0"))
        StokSayimService.uygula(fis)
        for _ in range(3):
            self.assertEqual(oz.ozet()["net_fark"], D("300.00"))      # aynı fiş bir kez
        self.assertEqual(oz.ozet(bit=date(2026, 9, 9))["net_fark"], D("0"))
        self.assertEqual(oz.ozet(depo_id=self.depo2_id)["net_fark"], D("0"))
        self.assertEqual(oz.ozet(depo_id=self.depo_id)["net_fark"], D("300.00"))
        self.assertEqual(oz.ozet(bas=BUGUN, bit=BUGUN)["fis_sayisi"], 1)
        # iptal: kesin toplamdan çıkar
        StokSayimService.iptal(fis, "yanlış sayım")
        self.assertEqual(oz.ozet()["net_fark"], D("0"))

    def test_fiyat_degisikligi_eski_fis_tutarini_degistirmez(self):
        a, _b, fis = self.kur()
        StokSayimService.uygula(fis)
        self.o.alis(5, 80, date(2026, 9, 20), lot="YENI", kod="P1")        # sonradan fiyat değişti
        self.assertEqual(StokSayimService.getir(fis)["net_fark"], D("300.00"))
        self.assertEqual(oz.ozet()["net_fark"], D("300.00"))

    def test_maliyeti_eksik_tamamlanmis_gosterilmez(self):
        a = self.urun("E1", "Eksik Maliyet")
        fis = StokSayimService.taslak_kaydet(
            self.depo_id, BUGUN, [{"stok_id": a, "sayilan_miktar": 3, "birim_maliyet": "5", "maliyet_kaynagi": "Kullanıcı"}])
        StokSayimService.uygula(fis)
        with get_session() as s:                                             # eski kayıt: maliyeti yok
            h = s.scalar(select(StokHareketi).where(StokHareketi.belge_no == StokSayimService.getir(fis)["fis_no"]))
            h.birim_maliyet = D("0")
        o = oz.ozet()
        self.assertFalse(o["tam"])
        self.assertEqual(o["maliyet_eksik_fis"], 1)
        self.assertEqual(o["fisler"][0]["maliyet"], "Maliyeti eksik")
        self.assertTrue(any("eksik" in n for n in o["notlar"]))

    def test_manuel_islendi_takip_bekleyen_ve_iptal_uyarisi(self):
        _a, _b, fis = self.kur()
        sonuc_taslak = StokSayimService.manuel_isle([fis], "X")
        self.assertEqual(sonuc_taslak["uygun_degil"], [StokSayimService.getir(fis)["fis_no"]])   # taslak işaretlenmez
        StokSayimService.uygula(fis)
        stok_once = (self.stok("P1"), self.stok("P2"))
        izi = self.muhasebe_izi()
        hareket_say = self.o.hareket_sayisi()
        r = StokSayimService.manuel_isle([fis], "MUH-2026/45", date(2026, 9, 12))
        self.assertEqual(len(r["islenen"]), 1)
        self.assertEqual(StokSayimService.manuel_isle([fis])["zaten_islenmis"], r["islenen"])    # ikinci kez yok
        o = oz.ozet()
        self.assertEqual((o["net_fark"], o["islenen_net"], o["bekleyen_net"]), (D("300.00"), D("300.00"), D("0.00")))
        self.assertEqual(o["fisler"][0]["belge_ref"], "MUH-2026/45")
        self.assertEqual(o["fisler"][0]["islem_tarihi"].date(), date(2026, 9, 12))
        self.assertEqual(len(oz.ozet(manuel=oz.MANUEL_ISLENMEMIS)["fisler"]), 0)
        self.assertEqual(len(oz.ozet(manuel=oz.MANUEL_ISLENMIS)["fisler"]), 1)
        self.assertEqual(oz.bilanco_ozeti(BUGUN)["bekleyen_net"], D("0.00"))
        self.assertEqual(oz.bilanco_ozeti(BUGUN)["net_fark"], D("300.00"))                      # geçmiş kaybolmaz
        self.assertEqual(((self.stok("P1"), self.stok("P2")), self.muhasebe_izi(), self.o.hareket_sayisi()),
                         (stok_once, izi, hareket_say))
        # işareti kaldır → bekleyen geri gelir
        StokSayimService.manuel_isaret_kaldir([fis])
        self.assertEqual(oz.ozet()["bekleyen_net"], D("300.00"))
        StokSayimService.manuel_isle([fis], "TEKRAR")
        # işlendikten sonra iptal → görünür uyarı, kaynak izi
        sonuc = StokSayimService.iptal(fis, "düzeltme")
        self.assertTrue(sonuc["manuel_islenmis"])
        self.assertIn("Manuel İşlendi", sonuc["uyari"])
        o2 = oz.ozet()
        self.assertEqual(o2["net_fark"], D("0"))
        self.assertEqual(len(o2["uyarilar"]), 1)
        self.assertEqual(o2["uyarilar"][0]["islenen_net"], D("300.00"))

    def test_ikinci_terminal_ve_tekrar_uygulama_stogu_ikinci_kez_degistirmez(self):
        _a, _b, fis = self.kur()
        StokSayimService.uygula(fis)
        once = (self.stok("P1"), self.stok("P2"), self.o.hareket_sayisi())
        with self.assertRaises(SayimUygulanmisHatasi):
            StokSayimService.uygula(fis)
        with get_session() as s:                              # ikinci terminal: eski kopya taslak sanıp dener
            with self.assertRaises(SayimUygulanmisHatasi):
                StokSayimService._uygula(s, fis)
        self.assertEqual((self.stok("P1"), self.stok("P2"), self.o.hareket_sayisi()), once)
        self.assertEqual(oz.ozet()["net_fark"], D("300.00"))


class DurumTest(Taban):
    def test_eski_durum_ve_ozet_bilanco_toplamina_eklenmez(self):
        from database import donen_sermaye_service as ds

        a = self.urun("B1", "Bilanço Ürün", pc=10, maliyet=50)
        s0 = ds.hesapla(BUGUN)
        fis = StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [{"stok_id": a, "sayilan_miktar": 20}])
        StokSayimService.uygula(fis)
        s1 = ds.hesapla(BUGUN)
        self.assertEqual(s1["sayim_farki"]["net_fark"], D("500.00"))
        self.assertEqual(s0["sayim_farki"]["net_fark"], D("0"))
        # stok değeri hareketten geldi (500 TL); net fark ayrıca eklenmedi
        stok_artis = s1["aktif_toplam"] - s0["aktif_toplam"]
        self.assertEqual(stok_artis, D("500.00"))
        self.assertTrue(any("Net Stok Sayım Farkı" in r[2] for r in ds.disa_aktarim_satirlari(s1)))


if __name__ == "__main__":
    unittest.main()
