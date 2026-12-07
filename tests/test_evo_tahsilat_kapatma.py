"""Evo tahsilatının yanlış faturadan doğru faturaya taşınması."""
from decimal import Decimal
import unittest

from database.evo_tahsilat_kapatma import Cift, Hareket, KapatmaPay, planla

D = Decimal


class EvoKapatmaPlanTest(unittest.TestCase):
    def test_yanlis_hedef_dogru_faturaya_tasinir_ikinci_kez_bos(self):
        hareket = {
            1: Hareket(1, "SAF05706", 7, D("120")),
            2: Hareket(2, "SAF06692", 7, D("120")),
        }
        pay = [KapatmaPay(10, "TMK-1", 1, "SAF05706", D("120"), 7)]
        cift = [Cift("TMK-1", "SAF06692", 2, D("120"), 7)]
        plan = planla(pay, hareket, cift)
        self.assertEqual(plan.tasi, [(10, 2, "SAF06692")])
        pay[0].hedef_hareket_id = 2
        pay[0].hedef_belge_no = "SAF06692"
        tekrar = planla(pay, hareket, cift)
        self.assertEqual(tekrar.tasi, [])
        self.assertEqual(tekrar.atlanan.get("zaten_dogru"), 1)

    def test_eski_hedef_zaten_asmis_olsa_da_dogru_fatura_bos_ise_tasinir(self):
        hareket = {
            1: Hareket(1, "ESKI", 7, D("50")),
            2: Hareket(2, "SAF06692", 7, D("120")),
        }
        pay = [
            KapatmaPay(1, "BASKA", 1, "ESKI", D("50"), 7),
            KapatmaPay(2, "BU", 1, "ESKI", D("120"), 7),
        ]
        plan = planla(pay, hareket, [Cift("BU", "SAF06692", 2, D("120"), 7)])
        self.assertEqual(plan.tasi, [(2, 2, "SAF06692")])

    def test_tutar_asimi_ve_baska_cari_tasinmaz(self):
        hareket = {
            1: Hareket(1, "ESKI", 7, D("120")),
            2: Hareket(2, "YENI", 7, D("120")),
            3: Hareket(3, "YENI", 9, D("120")),
        }
        dolu = [
            KapatmaPay(1, "BASKA", 2, "YENI", D("120"), 7),
            KapatmaPay(2, "BU", 1, "ESKI", D("120"), 7),
        ]
        plan = planla(dolu, hareket, [Cift("BU", "YENI", 2, D("120"), 7)])
        self.assertEqual(plan.tasi, [])
        self.assertEqual(plan.atlanan.get("hedef_baska_tahsilatla_dolu"), 1)
        baska = [KapatmaPay(3, "BU", 1, "ESKI", D("120"), 8)]
        plan2 = planla(baska, hareket, [Cift("BU", "YENI", 2, D("120"), 7)])
        self.assertEqual(plan2.tasi, [])
        self.assertEqual(plan2.atlanan.get("cari_farkli"), 1)

    def test_capraz_bagli_iki_odeme_birlikte_duzelir(self):
        hareket = {
            1: Hareket(1, "F1", 7, D("100")),
            2: Hareket(2, "F2", 7, D("80")),
        }
        pay = [
            KapatmaPay(11, "T1", 2, "F2", D("100"), 7),
            KapatmaPay(12, "T2", 1, "F1", D("80"), 7),
        ]
        cift = [
            Cift("T1", "F1", 1, D("100"), 7),
            Cift("T2", "F2", 2, D("80"), 7),
        ]
        plan = planla(pay, hareket, cift)
        self.assertCountEqual(plan.tasi, [(11, 1, "F1"), (12, 2, "F2")])
        self.assertEqual(plan.atlanan.get("hedef_odeme_yerinde_kaliyor", 0), 0)
        pay[0].hedef_hareket_id, pay[0].hedef_belge_no = 1, "F1"
        pay[1].hedef_hareket_id, pay[1].hedef_belge_no = 2, "F2"
        tekrar = planla(pay, hareket, cift)
        self.assertEqual(tekrar.tasi, [])
        self.assertEqual(tekrar.atlanan.get("zaten_dogru"), 2)

    def test_uc_halkali_zincir_birlikte_duzelir(self):
        hareket = {
            1: Hareket(1, "F1", 4, D("10")),
            2: Hareket(2, "F2", 4, D("20")),
            3: Hareket(3, "F3", 4, D("30")),
        }
        pay = [
            KapatmaPay(1, "T1", 2, "F2", D("10"), 4),
            KapatmaPay(2, "T2", 3, "F3", D("20"), 4),
            KapatmaPay(3, "T3", 1, "F1", D("30"), 4),
        ]
        cift = [
            Cift("T1", "F1", 1, D("10"), 4),
            Cift("T2", "F2", 2, D("20"), 4),
            Cift("T3", "F3", 3, D("30"), 4),
        ]
        plan = planla(pay, hareket, cift)
        self.assertEqual(len(plan.tasi), 3)
        self.assertEqual({(i, h, b) for i, h, b in plan.tasi}, {(1, 1, "F1"), (2, 2, "F2"), (3, 3, "F3")})

    def test_sigmayan_es_yanindakinin_bos_hedefini_tutmaz(self):
        hareket = {
            1: Hareket(1, "BOS", 7, D("100")),
            2: Hareket(2, "DOLU", 7, D("100")),
            3: Hareket(3, "ORTAK", 7, D("500")),
        }
        pay = [
            KapatmaPay(1, "T1", 3, "ORTAK", D("100"), 7),
            KapatmaPay(2, "T2", 3, "ORTAK", D("100"), 7),
            KapatmaPay(9, "BASKA", 2, "DOLU", D("100"), 7),
        ]
        plan = planla(
            pay,
            hareket,
            [Cift("T1", "BOS", 1, D("100"), 7), Cift("T2", "DOLU", 2, D("100"), 7)],
        )
        self.assertEqual(plan.tasi, [(1, 1, "BOS")])
        self.assertEqual(plan.atlanan.get("hedef_baska_tahsilatla_dolu"), 1)

    def test_dogru_odeme_yerinde_kalir_ikinci_tam_odeme_binmez(self):
        hareket = {1: Hareket(1, "F1", 7, D("100"))}
        pay = [
            KapatmaPay(1, "DOGRU", 1, "F1", D("100"), 7),
            KapatmaPay(2, "FAZLA", 9, "BASKA", D("100"), 7),
        ]
        hareket[9] = Hareket(9, "BASKA", 7, D("100"))
        plan = planla(
            pay,
            hareket,
            [Cift("DOGRU", "F1", 1, D("100"), 7), Cift("FAZLA", "F1", 1, D("100"), 7)],
        )
        self.assertEqual(plan.tasi, [])
        self.assertEqual(plan.atlanan.get("zaten_dogru"), 1)
        self.assertEqual(plan.atlanan.get("hedef_baska_tahsilatla_dolu"), 1)

    def test_sigan_kisim_uygulanir_artan_eski_yerde_kalir_ikinci_kez_yok(self):
        hareket = {
            1: Hareket(1, "ESKI", 7, D("100")),
            2: Hareket(2, "HEDEF", 7, D("100")),
        }
        pay = [
            KapatmaPay(1, "KORU", 2, "HEDEF", D("40"), 7),
            KapatmaPay(2, "BU", 1, "ESKI", D("100"), 7),
        ]
        plan = planla(pay, hareket, [Cift("BU", "HEDEF", 2, D("100"), 7)])
        self.assertEqual(plan.tasi, [])
        self.assertEqual(len(plan.kismi), 1)
        parca = plan.kismi[0]
        self.assertEqual(parca.kapatma_id, 2)
        self.assertEqual(parca.uygulanan, D("60"))
        self.assertEqual(parca.kalan, D("40"))
        self.assertEqual(parca.eski_hareket_id, 1)
        self.assertEqual(plan.atlanan.get("kismi_uygulanabilir"), 1)
        bolunmus = [
            KapatmaPay(1, "KORU", 2, "HEDEF", D("40"), 7),
            KapatmaPay(2, "BU", 2, "HEDEF", D("60"), 7),
            KapatmaPay(3, "BU", 1, "ESKI", D("40"), 7),
        ]
        tekrar = planla(bolunmus, hareket, [Cift("BU", "HEDEF", 2, D("100"), 7)])
        self.assertEqual(tekrar.tasi, [])
        self.assertEqual(tekrar.kismi, [])
        self.assertEqual(tekrar.atlanan.get("kismi_zaten"), 1)


if __name__ == "__main__":
    unittest.main()
