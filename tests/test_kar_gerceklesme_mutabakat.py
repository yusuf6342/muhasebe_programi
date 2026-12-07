"""Ürün kârı ile tahsilat gerçekleşmesinin aynı kapsamda ayrılması."""
from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from database.kar_gerceklesme_service import gerceklesme_derle, oran_hesapla
from database.satis_kar_analiz_service import (
    MISSING_COST,
    VERIFIED_ZERO,
    KarAnalizFiltre,
    SatirAnaliz,
    SatisKarAnalizService,
)


def _satir(**kw) -> SatirAnaliz:
    base = dict(
        belge_turu="SATIS",
        belge_id=1,
        belge_no="R1",
        tarih=date(2026, 10, 15),
        cari_id=1,
        cari_kodu="M1",
        cari_unvan="Müşteri",
        musteri_grubu="",
        urun_kodu="U1",
        urun_adi="Ürün",
        marka="",
        rapor_grubu="",
        birim="Adet",
        depo="ANA",
        miktar=Decimal("1"),
        brut_satis=Decimal("1000"),
        iskonto=Decimal("0"),
        net_satis=Decimal("1000"),
        birim_maliyet=Decimal("600"),
        toplam_maliyet=Decimal("600"),
        brut_kar=Decimal("400"),
        kar_marji=Decimal("40"),
        maliyet_uzeri_kar=None,
        maliyet_yontemi="FIFO",
        maliyet_kaynagi="t",
        maliyet_kodu=None,
        durum="karli",
        personel="",
        kapsam="urun",
    )
    base.update(kw)
    return SatirAnaliz(**base)


def _derle(satirlar, kapanma, gun=date(2026, 12, 4)):
    filtre = KarAnalizFiltre(baslangic=date(2026, 10, 1), bitis=date(2026, 10, 31))
    ozet = SatisKarAnalizService._derle(filtre, satirlar).ozet
    return gerceklesme_derle(satirlar, ozet, kapanma, rapor_tarihi=gun), ozet


class GerceklesmeMutabakatTest(unittest.TestCase):
    def test_tahsilat_orani_toplam_karı_degistirmez(self):
        satir = [_satir()]
        ceyrek, ozet = _derle(satir, {("SATIS", 1): {"alacak": Decimal("1000"), "karsilanan": Decimal("250"), "hareket": True}})
        tam, _ = _derle(satir, {("SATIS", 1): {"alacak": Decimal("1000"), "karsilanan": Decimal("1000"), "hareket": True}})
        self.assertEqual(ozet["brut_kar"], Decimal("400.00"))
        self.assertEqual(ceyrek["ozet"]["toplam_brut_kar"], Decimal("400.00"))
        self.assertEqual(ceyrek["ozet"]["gerceklesen_brut_kar"], Decimal("100.00"))
        self.assertEqual(ceyrek["ozet"]["bekleyen_brut_kar"], Decimal("300.00"))
        self.assertEqual(ceyrek["ozet"]["bekleyen_tahsilat"], Decimal("750.00"))
        self.assertEqual(tam["ozet"]["gerceklesen_brut_kar"], Decimal("400.00"))
        self.assertEqual(tam["ozet"]["bekleyen_brut_kar"], Decimal("0.00"))

    def test_hizmet_urun_karinda_degil(self):
        satirlar = [
            _satir(),
            _satir(
                belge_id=1,
                urun_kodu="H1",
                net_satis=Decimal("200"),
                toplam_maliyet=Decimal("50"),
                brut_kar=Decimal("150"),
                kapsam="hizmet",
            ),
        ]
        paket, ozet = _derle(satirlar, {("SATIS", 1): {"alacak": Decimal("1200"), "karsilanan": Decimal("0"), "hareket": True}})
        self.assertEqual(ozet["brut_kar"], Decimal("400.00"))
        self.assertEqual(ozet["hizmet_katki"], Decimal("150.00"))
        self.assertEqual(paket["ozet"]["toplam_brut_kar"], Decimal("400.00"))
        self.assertEqual(paket["ozet"]["hizmet_katki"], Decimal("150.00"))
        self.assertEqual(Decimal("400") + Decimal("150") + Decimal("20"), Decimal("570"))

    def test_bilinen_satir_belgeyi_dusurmez_eksik_kar_sayilmaz(self):
        satirlar = [
            _satir(urun_kodu="A", net_satis=Decimal("100"), toplam_maliyet=Decimal("40"), brut_kar=Decimal("60")),
            _satir(
                urun_kodu="B",
                net_satis=Decimal("30"),
                toplam_maliyet=Decimal("0"),
                brut_kar=Decimal("30"),
                maliyet_kodu=VERIFIED_ZERO,
                durum="bedelsiz",
            ),
            _satir(
                urun_kodu="C",
                net_satis=Decimal("70"),
                toplam_maliyet=None,
                brut_kar=None,
                maliyet_kodu=MISSING_COST,
                durum="maliyeti_belirsiz",
            ),
        ]
        paket, ozet = _derle(satirlar, {("SATIS", 1): {"alacak": Decimal("200"), "karsilanan": Decimal("100"), "hareket": True}})
        self.assertEqual(ozet["brut_kar"], paket["ozet"]["toplam_brut_kar"])
        self.assertEqual(paket["ozet"]["hesap_disi"], 0)
        self.assertEqual(paket["satirlar"][0]["brut_kar"], Decimal("90.00"))
        self.assertGreater(ozet["bulunamayan_net"], 0)

    def test_iki_tahsilat_kari_cogaltmaz(self):
        paket, _ = _derle(
            [_satir()],
            {("SATIS", 1): {"alacak": Decimal("1000"), "karsilanan": Decimal("400"), "hareket": True}},
        )
        self.assertEqual(len(paket["satirlar"]), 1)
        self.assertEqual(paket["ozet"]["toplam_brut_kar"], Decimal("400.00"))
        self.assertEqual(paket["ozet"]["gerceklesen_brut_kar"], Decimal("160.00"))

    def test_degerlendirme_tarihi_yalniz_payi_degistirir(self):
        satir = [_satir()]
        erken, _ = _derle(satir, {("SATIS", 1): {"alacak": Decimal("1000"), "karsilanan": Decimal("0"), "hareket": True}})
        gec, _ = _derle(satir, {("SATIS", 1): {"alacak": Decimal("1000"), "karsilanan": Decimal("1000"), "hareket": True}})
        self.assertEqual(erken["ozet"]["toplam_brut_kar"], gec["ozet"]["toplam_brut_kar"])
        self.assertEqual(erken["ozet"]["gerceklesen_brut_kar"], Decimal("0.00"))
        self.assertEqual(gec["ozet"]["gerceklesen_brut_kar"], Decimal("400.00"))

    def test_negatif_kar_ayni_isaretle_bolunur(self):
        pay = oran_hesapla(Decimal("-200"), Decimal("100"), Decimal("50"))
        self.assertEqual(pay["gerceklesen"], Decimal("-100.00"))
        self.assertEqual(pay["bekleyen"], Decimal("-100.00"))
        self.assertEqual(pay["gerceklesen"] + pay["bekleyen"], Decimal("-200.00"))

    def test_sifir_alacak_ve_fazla_odeme(self):
        bos = oran_hesapla(Decimal("400"), Decimal("0"), Decimal("0"))
        self.assertIsNone(bos["oran"])
        self.assertEqual(bos["gerceklesen"], Decimal("0.00"))
        self.assertEqual(bos["bekleyen"], Decimal("400.00"))
        fazla = oran_hesapla(Decimal("400"), Decimal("100"), Decimal("180"))
        self.assertEqual(fazla["oran"], Decimal("1"))
        self.assertEqual(fazla["gerceklesen"], Decimal("400.00"))
        self.assertEqual(fazla["asan"], Decimal("80.00"))
        self.assertIn("avans", fazla["durum"])

    def test_fatura_tahsilati_kapatmayla_toplanmaz(self):
        from database.kar_gerceklesme_service import karsilama_birlestir

        self.assertEqual(karsilama_birlestir(Decimal("0"), Decimal("120"), Decimal("120")), Decimal("120.00"))
        self.assertEqual(karsilama_birlestir(Decimal("120"), Decimal("120"), Decimal("120")), Decimal("120.00"))
        self.assertEqual(karsilama_birlestir(Decimal("50"), Decimal("0"), Decimal("120")), Decimal("50.00"))
        self.assertEqual(karsilama_birlestir(Decimal("0"), Decimal("200"), Decimal("120")), Decimal("200.00"))

    def test_baslik_acik_kalemi_kapatmaz(self):
        from database.kar_gerceklesme_service import karsilanan_tutar

        self.assertEqual(
            karsilanan_tutar(Decimal("0"), Decimal("0"), Decimal("0"), Decimal("650")),
            Decimal("0.00"),
        )
        self.assertEqual(
            karsilanan_tutar(Decimal("0"), Decimal("650"), Decimal("0"), Decimal("650")),
            Decimal("650.00"),
        )
        self.assertEqual(
            karsilanan_tutar(Decimal("70"), Decimal("70"), Decimal("0"), Decimal("750")),
            Decimal("70.00"),
        )
        self.assertEqual(
            karsilanan_tutar(Decimal("120"), Decimal("100"), Decimal("0"), Decimal("100")),
            Decimal("120.00"),
        )
        self.assertEqual(
            karsilanan_tutar(Decimal("1000"), Decimal("1000"), Decimal("600"), Decimal("1000")),
            Decimal("1600.00"),
        )
        self.assertEqual(
            karsilanan_tutar(Decimal("400"), Decimal("400"), Decimal("600"), Decimal("1000")),
            Decimal("1000.00"),
        )
        self.assertEqual(
            karsilanan_tutar(Decimal("1000"), Decimal("1000"), Decimal("0"), Decimal("1000")),
            Decimal("1000.00"),
        )

    def test_pesin_adi_tahsilat_uretmez(self):
        paket, _ = _derle(
            [_satir(cari_unvan="PEŞİN PERAKENDE SATIŞLAR")],
            {},
        )
        satir = paket["satirlar"][0]
        self.assertEqual(satir["gerceklesen"], Decimal("0.00"))
        self.assertEqual(satir["bekleyen"], Decimal("400.00"))
        self.assertIn("isimden sayılmadı", satir["durum"])

    def test_satir_toplami_ozete_esit(self):
        satirlar = [
            _satir(belge_id=1, belge_no="A", brut_kar=Decimal("400.00")),
            _satir(belge_id=2, belge_no="B", net_satis=Decimal("80"), toplam_maliyet=Decimal("100"), brut_kar=Decimal("-20"), durum="zararina"),
        ]
        paket, ozet = _derle(
            satirlar,
            {
                ("SATIS", 1): {"alacak": Decimal("1000"), "karsilanan": Decimal("250"), "hareket": True},
                ("SATIS", 2): {"alacak": Decimal("80"), "karsilanan": Decimal("40"), "hareket": True},
            },
        )
        self.assertEqual(paket["ozet"]["toplam_brut_kar"], ozet["brut_kar"])
        toplam_r = sum((s["gerceklesen"] for s in paket["satirlar"]), Decimal("0"))
        toplam_b = sum((s["bekleyen"] for s in paket["satirlar"]), Decimal("0"))
        self.assertEqual(toplam_r + toplam_b, paket["ozet"]["toplam_brut_kar"])


if __name__ == "__main__":
    unittest.main()
