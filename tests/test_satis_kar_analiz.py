"""Satış kâr analizi formül testleri (talimat örnek A–D)."""

from __future__ import annotations

import unittest
from decimal import Decimal

from database.satis_kar_analiz_service import degisim_hesapla, satir_brut_iskonto_net


class SatisKarAnalizFormulTest(unittest.TestCase):
    def test_ornek_a_kar_marji_ve_markup(self):
        net = Decimal("100")
        maliyet = Decimal("80")
        kar = net - maliyet
        marj = kar / net * Decimal("100")
        markup = kar / maliyet * Decimal("100")
        self.assertEqual(kar, Decimal("20"))
        self.assertEqual(marj, Decimal("20"))
        self.assertEqual(markup, Decimal("25"))

    def test_ornek_b_zarar(self):
        net = Decimal("80")
        maliyet = Decimal("100")
        kar = net - maliyet
        marj = kar / net * Decimal("100")
        markup = kar / maliyet * Decimal("100")
        self.assertEqual(kar, Decimal("-20"))
        self.assertEqual(marj, Decimal("-25"))
        self.assertEqual(markup, Decimal("-20"))

    def test_ornek_c_donem_degisim(self):
        d = degisim_hesapla(Decimal("150000"), Decimal("100000"))
        self.assertEqual(d["fark"], Decimal("50000"))
        self.assertEqual(d["degisim_yuzde"], Decimal("50.00"))
        self.assertEqual(d["yon"], "artış")

    def test_ornek_d_baz_yok(self):
        d = degisim_hesapla(Decimal("100"), Decimal("0"))
        self.assertIsNone(d["degisim_yuzde"])
        self.assertEqual(d["etiket"], "Yeni / Baz yok")
        d0 = degisim_hesapla(Decimal("0"), Decimal("0"))
        self.assertEqual(d0["degisim_yuzde"], Decimal("0"))

    def test_uc_kademeli_iskonto(self):
        brut, isk, net = satir_brut_iskonto_net(Decimal("10"), Decimal("100"), 10, 5, 0)
        self.assertEqual(brut, Decimal("1000"))
        # 1000 * 0.9 * 0.95 = 855
        self.assertEqual(net, Decimal("855"))
        self.assertEqual(isk, Decimal("145"))

    def _satir(self, **kw):
        from datetime import date

        from database.satis_kar_analiz_service import SatirAnaliz

        base = dict(
            belge_turu="SATIS",
            belge_id=1,
            belge_no="R1",
            tarih=date(2026, 11, 12),
            cari_id=1,
            cari_kodu="M1",
            cari_unvan="A",
            musteri_grubu="",
            urun_kodu="U1",
            urun_adi="U1",
            marka="",
            rapor_grubu="",
            birim="Adet",
            depo="ANA",
            miktar=Decimal("1"),
            brut_satis=Decimal("100"),
            iskonto=Decimal("0"),
            net_satis=Decimal("100"),
            birim_maliyet=Decimal("60"),
            toplam_maliyet=Decimal("60"),
            brut_kar=Decimal("40"),
            kar_marji=Decimal("40"),
            maliyet_uzeri_kar=Decimal("66.67"),
            maliyet_yontemi="FIFO",
            maliyet_kaynagi="t",
            maliyet_kodu=None,
            durum="karli",
            personel="",
        )
        base.update(kw)
        return SatirAnaliz(**base)

    def test_ozet_bulunamayan_tam_kar_sayilmaz_dogrulanmis_sifir_dahil(self):
        """Bulunamayan hariç; doğrulanmış sıfır brüt kâra dahil (100−0=100)."""
        from datetime import date

        from database.satis_kar_analiz_service import (
            MISSING_COST,
            VERIFIED_ZERO,
            KarAnalizFiltre,
            SatisKarAnalizService,
        )

        filtre = KarAnalizFiltre(
            baslangic=date(2026, 11, 12),
            bitis=date(2026, 11, 12),
            maliyet_yontemi="FIFO",
        )
        bilinen = self._satir()
        bulunamayan = self._satir(
            belge_id=2,
            belge_no="R2",
            urun_kodu="U2",
            brut_satis=Decimal("140"),
            net_satis=Decimal("140"),
            birim_maliyet=None,
            toplam_maliyet=None,
            brut_kar=None,
            kar_marji=None,
            maliyet_uzeri_kar=None,
            maliyet_kodu=MISSING_COST,
            durum="maliyeti_belirsiz",
        )
        sifir = self._satir(
            belge_id=3,
            belge_no="R3",
            urun_kodu="U3",
            brut_satis=Decimal("50"),
            net_satis=Decimal("50"),
            birim_maliyet=Decimal("0"),
            toplam_maliyet=Decimal("0"),
            brut_kar=Decimal("50"),
            kar_marji=Decimal("100"),
            maliyet_uzeri_kar=None,
            maliyet_kodu=VERIFIED_ZERO,
            durum="karli",
        )
        sonuc = SatisKarAnalizService._derle(filtre, [bilinen, bulunamayan, sifir])
        self.assertEqual(sonuc.ozet["net_satis"], Decimal("290.00"))
        self.assertEqual(sonuc.ozet["maliyet"], Decimal("60.00"))
        self.assertEqual(sonuc.ozet["maliyetli_net"], Decimal("150.00"))  # 100+50
        self.assertEqual(sonuc.ozet["brut_kar"], Decimal("90.00"))  # 40+50
        self.assertEqual(sonuc.ozet["dogrulanmis_sifir_net"], Decimal("50.00"))
        self.assertEqual(sonuc.ozet["bulunamayan_net"], Decimal("140.00"))
        self.assertTrue(sonuc.ozet["kar_eksik"])

    def test_kismi_maliyet_satis_payi_ornek(self):
        """10 adet / 1000 TL net; 6 adet × 60 = 360 maliyet → kâr 240; 400 TL bilinmiyor."""
        from datetime import date

        from database.satis_kar_analiz_service import (
            PARTIAL_MISSING,
            KarAnalizFiltre,
            SatisKarAnalizService,
        )

        filtre = KarAnalizFiltre(
            baslangic=date(2026, 11, 12), bitis=date(2026, 11, 12), maliyet_yontemi="FIFO"
        )
        # _satir_analiz üzerinden kısmi
        class _S:
            miktar = Decimal("10")
            birim_fiyat = Decimal("100")
            iskonto_orani = 0
            iskonto_orani_2 = 0
            iskonto_orani_3 = 0
            urun_kodu = "U"
            urun_adi = "U"
            birim = "Adet"
            birim_carpani = Decimal("1")

        s = SatisKarAnalizService._satir_analiz(
            belge_turu="SATIS",
            belge_id=1,
            belge_no="T",
            tarih=date(2026, 11, 12),
            cari=None,
            satir=_S(),
            stok=None,
            depo="ANA",
            alan="fifo_birim_maliyeti",
            yontem="FIFO",
            dusuk_esik=Decimal("10"),
            personel="",
            isaret=1,
            maliyet=(None, "kısmi"),
            ek={
                "maliyet_sinif": PARTIAL_MISSING,
                "maliyet_bilinen_miktar": Decimal("6"),
                "maliyet_eksi_miktar": Decimal("4"),
                "maliyet_bilinen_toplam": Decimal("360"),
            },
        )
        self.assertEqual(s.maliyet_kodu, PARTIAL_MISSING)
        self.assertEqual(s.net_satis, Decimal("1000.00"))
        # kapsam net 600, maliyet 360, kâr 240
        self.assertEqual(s.toplam_maliyet, Decimal("360.00"))
        self.assertEqual(s.brut_kar, Decimal("240.00"))
        sonuc = SatisKarAnalizService._derle(filtre, [s])
        self.assertEqual(sonuc.ozet["brut_kar"], Decimal("240.00"))
        self.assertEqual(sonuc.ozet["maliyetli_net"], Decimal("600.00"))
        self.assertEqual(sonuc.ozet["bulunamayan_net"], Decimal("400.00"))

    def test_sifir_katman_evb_tek_basina_reddetmez(self):
        """EVB/aktarım belgesi tek başına sıfır maliyeti geçersiz kılmaz."""
        from database.satis_kar_analiz_service import SatisKarAnalizService

        ok, msg = SatisKarAnalizService._sifir_katman_kaynak_guvenilir(
            {
                "belge_no": "EVB-SG-1",
                "tur": "GİRİŞ",
                "tarih": None,
                "birim_maliyet": Decimal("0"),
                "evo_aktarim": True,
                "devir_giris": True,
            }
        )
        self.assertTrue(ok)
        self.assertIn("maliyet 0", msg)
        ok2, _ = SatisKarAnalizService._sifir_katman_kaynak_guvenilir(
            {
                "belge_no": "AF-100",
                "tur": "FATURA GİRİŞ",
                "tarih": None,
                "birim_maliyet": Decimal("0"),
                "evo_aktarim": False,
                "devir_giris": False,
            }
        )
        self.assertTrue(ok2)
        # Giriş yok veya maliyet ≠ 0 → güvenilir değil
        self.assertFalse(SatisKarAnalizService._sifir_katman_kaynak_guvenilir(None)[0])
        self.assertFalse(
            SatisKarAnalizService._sifir_katman_kaynak_guvenilir(
                {
                    "belge_no": "EVB-SG-2",
                    "tur": "GİRİŞ",
                    "tarih": None,
                    "birim_maliyet": Decimal("12.50"),
                    "evo_aktarim": True,
                    "devir_giris": True,
                }
            )[0]
        )

if __name__ == "__main__":
    unittest.main()
