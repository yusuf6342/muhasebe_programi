"""Geçmiş sayım faturalarının sayım fişine dönüşümü ve güvenli silme (izole SQLite)."""

from __future__ import annotations

import json
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import func, select

from database.alis_faturasi_service import AlisFaturasiService
from database.database import get_session
from database.models.alis_faturasi import AlisFaturasi
from database.models.cari import Cari, CariUsdKarsilik, SatisHareketi
from database.models.evo_belge_engel import EvoBelgeEngel
from database.models.satis_faturasi import SatisFaturasi
from database.models.stok import StokHareketi, StokLotu
from database.models.stok_sayim import StokSayimDonusum, StokSayimFisi
from database.satis_faturasi_service import SatisFaturasiService
from database import stok_sayim_donusum_service as ds
from tests.stok_test_ortami import StokOrtami

D = Decimal


class DonusumTabani(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("sayim_donusum")
        with get_session() as s:
            eksik = Cari(cari_kodu="M00141", unvan="STOK SAYIM EKSİĞİ HESABI", cari_turu="Düzenleyici Hesaplar", aktif=True)
            fazla = Cari(cari_kodu="M00327", unvan="STOK SAYIM FAZLASI HESABI", cari_turu="Düzenleyici Hesaplar", aktif=True)
            s.add_all([eksik, fazla])
            s.flush()
            self.eksik_id, self.fazla_id = int(eksik.id), int(fazla.id)
        ds._TABLO_ONBELLEK.clear()
        # gerçek alış (sayım değil): 20 adet @10
        self.gercek_alis = self.o.alis(20, 10, date(2026, 9, 1), lot="REAL-1")

    def tearDown(self):
        self.o.kapat()

    # —— yardımcılar ——
    def _sayim_alis(self, miktar, fiyat, tarih, kod="U001"):
        """Geçmiş sayım alışı (koruma yalnız YENİ kayıtları engeller; geçmişi taklit için kapatılır)."""
        eski = self.o.ted_id
        self.o.ted_id = self.fazla_id
        try:
            with patch("database.stok_sayim_donusum_service.sayim_cari_korumasi"):
                return self.o.alis(miktar, fiyat, tarih, lot=f"SAY-{tarih:%m%d}", kod=kod)
        finally:
            self.o.ted_id = eski

    def _sayim_satis(self, miktar, fiyat, tarih, kod="U001"):
        eski = self.o.mus_id
        self.o.mus_id = self.eksik_id
        try:
            with patch("database.stok_sayim_donusum_service.sayim_cari_korumasi"):
                return self.o.satis(miktar, fiyat, tarih, kod=kod)
        finally:
            self.o.mus_id = eski

    def _lotlar(self):
        with get_session() as s:
            return {
                int(l.id): (Decimal(str(l.kalan_miktar)), Decimal(str(l.birim_maliyet)))
                for l in s.scalars(select(StokLotu)).all()
            }

    def _hareketler(self):
        with get_session() as s:
            return [
                (int(h.id), h.hareket_turu, h.belge_no, int(h.stok_id), int(h.lot_id or 0), Decimal(str(h.miktar)),
                 Decimal(str(h.birim_maliyet)))
                for h in s.scalars(select(StokHareketi).order_by(StokHareketi.id)).all()
            ]

    def _sayi(self, model) -> int:
        with get_session() as s:
            return int(s.scalar(select(func.count()).select_from(model)) or 0)


class AvansIadeTest(DonusumTabani):
    def test_avansla_kapanmis_sayim_alisi_silinince_avans_geri_acilir(self):
        from database.acik_kalem_service import AcikKalemService
        from database.models.cari import CariKapatma

        f = self._sayim_alis(5, 20, date(2026, 10, 7))
        no = f.fatura_no
        with get_session() as s:
            AcikKalemService.avans_ekle(s, self.fazla_id, D("150"), belge_no="EVB-AK-1705-DEVIREN", tarih=date(2026, 8, 31))
            AcikKalemService.avanslari_uygula(s, self.fazla_id)
            aktif = s.scalars(select(CariKapatma).where(CariKapatma.hedef_belge_no == no, CariKapatma.iptal.is_(False))).all()
            self.assertTrue(aktif, "avans faturayı kapatmış olmalı")
            kapanan = sum(Decimal(str(k.tutar)) for k in aktif)

        ds.donustur_ve_sil(ds.TUR_ALIS, f.id, kullanici="test")

        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(CariKapatma).where(
                CariKapatma.hedef_belge_no == no, CariKapatma.iptal.is_(False))), 0)     # sarkan kapatma yok
            avans = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == "EVB-AK-1705-DEVIREN"))
            self.assertEqual(Decimal(str(avans.kalan_acik_tutar)), D("-150.00"))          # avans geri açıldı
            self.assertGreater(kapanan, 0)


class SatisDonusumTest(DonusumTabani):
    def test_sayim_satisi_donusur_stok_ikinci_kez_dusmez_ve_fatura_silinir(self):
        f = self._sayim_satis(3, 100, date(2026, 10, 5))
        self.assertEqual(self.o.lot_toplam(), D("17"))
        lot_once = self._lotlar()
        hareket_adedi = self._sayi(StokHareketi)
        no = f.fatura_no

        r = ds.donustur_ve_sil(ds.TUR_SATIS, f.id, kullanici="test")

        self.assertEqual(r["durum"], ds.DURUM_SILINDI)
        self.assertEqual(self.o.lot_toplam(), D("17"))                 # ikinci kez düşmedi
        self.assertEqual(self._lotlar(), lot_once)                     # lot bazında aynı
        self.assertEqual(self._sayi(StokHareketi), hareket_adedi)      # yeni hareket yazılmadı
        with get_session() as s:
            self.assertIsNone(s.scalar(select(SatisFaturasi).where(SatisFaturasi.fatura_no == no)))
            self.assertEqual(s.scalar(select(func.count()).select_from(SatisHareketi).where(SatisHareketi.belge_no == no)), 0)
            fis = s.scalar(select(StokSayimFisi).where(StokSayimFisi.eski_belge_no == no))
            self.assertIsNotNone(fis)
            self.assertEqual(fis.eski_belge_tur, "SATIS")
            self.assertIn(no, fis.aciklama)
            h = s.scalars(select(StokHareketi).where(StokHareketi.belge_no == fis.fis_no)).all()
            self.assertEqual([x.hareket_turu for x in h], ["SAYIM ÇIKIŞ"])
            self.assertEqual(Decimal(str(h[0].miktar)), D("3"))
            self.assertEqual(Decimal(str(fis.satirlar[0].fark)), D("-3"))
            self.assertTrue(fis.satirlar[0].eski_fark)
            self.assertIsNone(fis.satirlar[0].sistem_miktar)           # bugünkü stoktan tahmin edilmedi
            kayit = s.scalar(select(StokSayimDonusum).where(StokSayimDonusum.kaynak_no == no))
            self.assertEqual(kayit.durum, ds.DURUM_SILINDI)
            arsiv = json.loads(kayit.arsiv_json)
            self.assertEqual(arsiv["belge"]["fatura_no"], no)          # özgün veri arşivde
            self.assertEqual(len(arsiv["satirlar"]), 1)
            self.assertEqual(len(arsiv["stok_hareketleri"]), 1)
            # numara rezerve + Evo yeniden aktarım engeli
            from database.models.finans import FinansBelgeNoRezerv

            self.assertIsNotNone(s.get(FinansBelgeNoRezerv, no))
            self.assertIsNotNone(s.scalar(select(EvoBelgeEngel).where(EvoBelgeEngel.kaynak_kimlik == no)))

    def test_yeniden_calistirma_ikinci_fis_veya_etki_uretmez(self):
        f = self._sayim_satis(2, 50, date(2026, 10, 6))
        ds.donustur_ve_sil(ds.TUR_SATIS, f.id)
        lot, har, fis = self._lotlar(), self._hareketler(), self._sayi(StokSayimFisi)
        r = ds.donustur_ve_sil(ds.TUR_SATIS, f.id)
        self.assertEqual(r["durum"], "ATLANDI")
        t = ds.toplu_donustur()
        self.assertEqual(t["sonuclar"], [])
        self.assertEqual((self._lotlar(), self._hareketler(), self._sayi(StokSayimFisi)), (lot, har, fis))

    def test_silinen_numara_yeniden_verilmez(self):
        f = self._sayim_satis(1, 10, date(2026, 10, 7))
        a = self._sayim_alis(2, 9, date(2026, 10, 8))
        silinen_alis_no = a.fatura_no
        self.assertEqual(AlisFaturasiService.fatura_no(), f"ARAY{int(silinen_alis_no[4:]) + 1:06d}")
        ds.donustur_ve_sil(ds.TUR_ALIS, a.id)
        self.assertEqual(AlisFaturasiService.fatura_no(), f"ARAY{int(silinen_alis_no[4:]) + 1:06d}")
        # silinen no ile yeni kayıt açılmaz: sonraki ardışık numara
        self.assertNotEqual(AlisFaturasiService.fatura_no(), silinen_alis_no)


class AlisDonusumTest(DonusumTabani):
    def test_sayim_alisi_donusur_stok_ikinci_kez_eklenmez(self):
        a = self._sayim_alis(5, 8, date(2026, 10, 1))
        self.assertEqual(self.o.lot_toplam(), D("25"))
        lot_once, hareket_adedi = self._lotlar(), self._sayi(StokHareketi)
        r = ds.donustur_ve_sil(ds.TUR_ALIS, a.id)
        self.assertEqual(r["durum"], ds.DURUM_SILINDI)
        self.assertEqual(self.o.lot_toplam(), D("25"))
        self.assertEqual(self._lotlar(), lot_once)
        self.assertEqual(self._sayi(StokHareketi), hareket_adedi)
        with get_session() as s:
            self.assertIsNone(s.scalar(select(AlisFaturasi).where(AlisFaturasi.id == a.id)))
            fis = s.scalar(select(StokSayimFisi).where(StokSayimFisi.eski_belge_no == a.fatura_no))
            tur = [h.hareket_turu for h in s.scalars(select(StokHareketi).where(StokHareketi.belge_no == fis.fis_no))]
            self.assertEqual(tur, ["SAYIM GİRİŞ"])
            self.assertEqual(Decimal(str(fis.satirlar[0].birim_maliyet)), D("8.0000"))
            self.assertEqual(fis.satirlar[0].maliyet_kaynagi, "Eski belge maliyeti")
            # sayım lotu artık fiyat/tedarikçi önerisi kaynağı sayılmaz
            lot = s.scalar(select(StokLotu).where(StokLotu.lot_no.like("SAY-%")))
            self.assertEqual(lot.tedarikci, "SAYIM")

    def test_tuketilmis_sayim_lotu_sonraki_satis_fifo_baglantisi_korunur(self):
        a = self._sayim_alis(5, 8, date(2026, 10, 1))          # FIFO: önce 20@10 (09-01), sonra 5@8
        self.o.satis(23, 100, date(2026, 10, 10))              # 20 gerçek lot + 3 sayım lotu
        satis_hareket_once = [h for h in self._hareketler() if h[1] == "FATURA ÇIKIŞ"]
        lot_once = self._lotlar()
        self.assertEqual(self.o.lot_toplam(), D("2"))
        # Standart silme bağlı satış yüzünden reddederdi — dönüşüm lotu devrederek geçer
        from database.fatura_kalici_sil_service import FaturaKaliciSilHatasi, kalici_sil

        with self.assertRaises(FaturaKaliciSilHatasi):
            kalici_sil("ALIS", a.id, neden="deneme")
        r = ds.donustur_ve_sil(ds.TUR_ALIS, a.id)
        self.assertEqual(r["durum"], ds.DURUM_SILINDI)
        self.assertEqual([h for h in self._hareketler() if h[1] == "FATURA ÇIKIŞ"], satis_hareket_once)
        self.assertEqual(self._lotlar(), lot_once)
        self.assertEqual(self.o.lot_toplam(), D("2"))
        self.assertEqual(self.o.lot_deger(), D("16"))          # kalan 2 × 8 (sayım lotu maliyeti)


class GuvenlikTest(DonusumTabani):
    def test_belge_ortasinda_hata_butun_islemi_geri_alir(self):
        a = self._sayim_alis(4, 7, date(2026, 10, 2))
        f = self._sayim_satis(2, 70, date(2026, 10, 3))
        for nokta in ("fis_sonrasi", "devir_sonrasi", "silme_sonrasi"):
            for tur, belge in ((ds.TUR_ALIS, a), (ds.TUR_SATIS, f)):
                lot, har = self._lotlar(), self._hareketler()
                fis, kayit = self._sayi(StokSayimFisi), self._sayi(StokSayimDonusum)
                with self.assertRaises(RuntimeError):
                    ds.donustur_ve_sil(tur, belge.id, ariza_noktasi=nokta)
                self.assertEqual(self._lotlar(), lot, nokta)
                self.assertEqual(self._hareketler(), har, nokta)          # hareket türü/belge no eski hâlinde
                self.assertEqual(self._sayi(StokSayimFisi), fis, nokta)
                self.assertEqual(self._sayi(StokSayimDonusum), kayit, nokta)
                with get_session() as s:
                    self.assertIsNotNone(s.get(AlisFaturasi if tur == ds.TUR_ALIS else SatisFaturasi, belge.id), nokta)
                    self.assertEqual(
                        s.scalar(select(func.count()).select_from(SatisHareketi).where(SatisHareketi.belge_no == belge.fatura_no)), 1, nokta
                    )
        # arızasız çalışınca ikisi de dönüşür
        self.assertEqual(ds.donustur_ve_sil(ds.TUR_ALIS, a.id)["durum"], ds.DURUM_SILINDI)
        self.assertEqual(ds.donustur_ve_sil(ds.TUR_SATIS, f.id)["durum"], ds.DURUM_SILINDI)

    def test_gercek_tahsilatli_sayim_satisi_istisna_olur_ve_degismez(self):
        f = self._sayim_satis(1, 100, date(2026, 10, 4))
        with get_session() as s:
            fat = s.get(SatisFaturasi, f.id)
            fat.tahsilat_tutari = D("50")
        lot, har = self._lotlar(), self._hareketler()
        r = ds.donustur_ve_sil(ds.TUR_SATIS, f.id)
        self.assertEqual(r["durum"], ds.DURUM_ISTISNA)
        self.assertIn("tahsilat", r["neden"].lower())
        self.assertEqual((self._lotlar(), self._hareketler()), (lot, har))
        with get_session() as s:
            self.assertIsNotNone(s.get(SatisFaturasi, f.id))
            self.assertEqual(s.scalar(select(StokSayimDonusum.durum).where(StokSayimDonusum.kaynak_no == f.fatura_no)), ds.DURUM_ISTISNA)

    def test_sayim_disi_gercek_belgeler_dokunulmaz(self):
        gercek_satis = self.o.satis(2, 100, date(2026, 10, 9))
        a = self._sayim_alis(3, 9, date(2026, 10, 1))
        ds.donustur_ve_sil(ds.TUR_ALIS, a.id)
        with get_session() as s:
            self.assertIsNotNone(s.get(SatisFaturasi, gercek_satis.id))
            self.assertIsNotNone(s.get(AlisFaturasi, self.gercek_alis.id))
        # Sayım carisinde gerçek olmayan başka cari seçilmez; toplu liste yalnız sayım carileri
        with get_session() as s:
            ids = ds.sayim_carileri(s)
            self.assertEqual(set(ids), {self.eksik_id, self.fazla_id})

    def test_sayim_carisine_yeni_fatura_girilemez(self):
        eski_t, eski_m = self.o.ted_id, self.o.mus_id
        self.o.ted_id, self.o.mus_id = self.fazla_id, self.eksik_id
        try:
            with self.assertRaisesRegex(ValueError, "Stok Sayımı"):
                self.o.alis(1, 5, date(2026, 10, 1))
            with self.assertRaisesRegex(ValueError, "Stok Sayımı"):
                self.o.satis(1, 5, date(2026, 10, 1), onayla=False)
        finally:
            self.o.ted_id, self.o.mus_id = eski_t, eski_m
        self.assertEqual(self.o.lot_toplam(), D("20"))


if __name__ == "__main__":
    unittest.main()
