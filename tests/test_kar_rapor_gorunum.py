"""Kâr raporu filtre, sıra ve Excel eşleşmesi. Mali kayıt yazmaz."""
from __future__ import annotations

import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from database.liste_filtre import FiltreHatasi
from kar_rapor_gorunum import excel_yaz, filtrele, ham_deger, sirala, toplamlar


def _satir(**kw):
    taban = {
        "belge_turu": "SATIS",
        "fatura_id": 1,
        "fatura_no": "RAY-1",
        "tarih": date(2026, 9, 1),
        "musteri": "FUAT YILMAZ",
        "net_satis": Decimal("1000.00"),
        "brut_kar": Decimal("100.00"),
        "alacak_f": Decimal("1000.00"),
        "karsilanan_s": Decimal("1000.00"),
        "oran": Decimal("1"),
        "gerceklesen": Decimal("100.00"),
        "bekleyen": Decimal("0.00"),
        "durum": "Tam gerçekleşti",
    }
    taban.update(kw)
    return taban


class KarRaporGorunumTest(unittest.TestCase):
    def setUp(self):
        self.satirlar = [
            _satir(),
            _satir(
                fatura_id=2, fatura_no="RAY-2", tarih=date(2026, 9, 30),
                musteri="IŞIK FUAT", net_satis=Decimal("5000"), brut_kar=Decimal("250"),
                alacak_f=Decimal("5000"), karsilanan_s=Decimal("2500"), oran=Decimal("0.5"),
                gerceklesen=Decimal("125"), bekleyen=Decimal("125"), durum="Kısmen gerçekleşti",
            ),
            _satir(
                fatura_id=3, fatura_no="RAY-3", tarih=date(2026, 10, 1),
                musteri="AYŞE", net_satis=Decimal("0"), brut_kar=None,
                alacak_f=Decimal("0"), karsilanan_s=Decimal("0"), oran=None,
                gerceklesen=None, bekleyen=None, durum="Kâr hesaplanamıyor",
            ),
            _satir(
                fatura_id=4, fatura_no="RAY-4", tarih=date(2026, 8, 31),
                musteri="FUATHAN", net_satis=Decimal("999.99"),
                gerceklesen=Decimal("99.99"), bekleyen=Decimal("0.01"),
                durum="Gerçekleşmedi",
            ),
        ]

    def test_metin_tarih_tutar_yuzde_ve_coklu_durum(self):
        metin = filtrele(self.satirlar, [{"alan": "musteri", "tur": "metin", "kosul": "icerir", "deger": "IŞIK", "deger2": None}])
        self.assertEqual([s["fatura_id"] for s in metin], [2])
        fuat = filtrele(self.satirlar, [{"alan": "musteri", "tur": "metin", "kosul": "icerir", "deger": "fuat", "deger2": None}])
        self.assertEqual({s["fatura_id"] for s in fuat}, {1, 2, 4})
        tarih = filtrele(
            self.satirlar,
            [{"alan": "tarih", "tur": "tarih", "kosul": "arasinda", "deger": "01.09.2026", "deger2": "30.09.2026"}],
        )
        self.assertEqual({s["fatura_id"] for s in tarih}, {1, 2})
        tutar = filtrele(
            self.satirlar,
            [{"alan": "net", "tur": "sayi", "kosul": "arasinda", "deger": "1.000,00", "deger2": "5.000,00"}],
        )
        self.assertEqual({s["fatura_id"] for s in tutar}, {1, 2})
        yuzde = filtrele(self.satirlar, [{"alan": "oran", "tur": "yuzde", "kosul": "esit", "deger": "50", "deger2": None}])
        self.assertEqual([s["fatura_id"] for s in yuzde], [2])
        self.assertEqual(ham_deger(self.satirlar[1], "oran"), Decimal("50.0"))
        buyuk = filtrele(self.satirlar, [{"alan": "gerceklesen", "tur": "sayi", "kosul": "buyuk_esit", "deger": "100,00", "deger2": None}])
        self.assertEqual({s["fatura_id"] for s in buyuk}, {1, 2})
        coklu = filtrele(
            self.satirlar,
            [{"alan": "durum", "tur": "secim", "kosul": "secim", "deger": ["Tam gerçekleşti", "Gerçekleşmedi"], "deger2": None}],
        )
        self.assertEqual({s["fatura_id"] for s in coklu}, {1, 4})
        birlesik = filtrele(
            self.satirlar,
            [
                {"alan": "tarih", "tur": "tarih", "kosul": "arasinda", "deger": "01.09.2026", "deger2": "30.09.2026"},
                {"alan": "musteri", "tur": "metin", "kosul": "icerir", "deger": "FUAT", "deger2": None},
                {"alan": "gerceklesen", "tur": "sayi", "kosul": "buyuk_esit", "deger": "100,00", "deger2": None},
            ],
            arama="RAY-2",
        )
        self.assertEqual([s["fatura_id"] for s in birlesik], [2])

    def test_sifir_bos_ve_gecersiz_aralik(self):
        sifir = filtrele(self.satirlar, [{"alan": "net", "tur": "sayi", "kosul": "esit", "deger": "0", "deger2": None}])
        self.assertEqual([s["fatura_id"] for s in sifir], [3])
        bos = filtrele(self.satirlar, [{"alan": "kar", "tur": "sayi", "kosul": "bos", "deger": "", "deger2": None}])
        self.assertEqual([s["fatura_id"] for s in bos], [3])
        dolu_sifir = filtrele(self.satirlar, [{"alan": "bekleyen", "tur": "sayi", "kosul": "esit", "deger": "0", "deger2": None}])
        self.assertIn(1, [s["fatura_id"] for s in dolu_sifir])
        self.assertNotIn(3, [s["fatura_id"] for s in dolu_sifir])
        with self.assertRaises(FiltreHatasi):
            filtrele(self.satirlar, [{"alan": "net", "tur": "sayi", "kosul": "arasinda", "deger": "5.000,00", "deger2": "1.000,00"}])
        top = toplamlar([self.satirlar[2]])
        self.assertEqual(top["net"], Decimal("0"))
        self.assertEqual(top["kar"], Decimal("0"))
        self.assertEqual(top["sayildi"]["kar"], 0)

    def test_sira_boslari_sona_alir(self):
        sirali = sirala(self.satirlar, "gerceklesen", "azalan")
        self.assertEqual(sirali[-1]["fatura_id"], 3)
        self.assertEqual(sirali[0]["fatura_id"], 2)

    def test_excel_hucre_turleri_ve_tum_kayitlar(self):
        with tempfile.TemporaryDirectory() as klasor:
            yol = Path(klasor) / "rapor.xlsx"
            secilen = filtrele(
                self.satirlar,
                [{"alan": "tarih", "tur": "tarih", "kosul": "arasinda", "deger": "01.09.2026", "deger2": "30.09.2026"}],
            )
            secilen = sirala(secilen, "tarih", "artan")
            excel_yaz(
                yol,
                firma="DNM",
                donem_bas=date(2026, 9, 1),
                donem_bit=date(2026, 9, 30),
                degerlendirme=date(2026, 12, 7),
                filtre_ozeti="Tarih: 01.09.2026–30.09.2026",
                gorunen=["tarih", "belge", "musteri", "net", "oran", "gerceklesen", "durum"],
                satirlar=secilen,
                donem_ozet={"toplam_brut_kar": Decimal("10"), "gerceklesen_brut_kar": Decimal("4"), "bekleyen_brut_kar": Decimal("6"), "hesap_disi": 1},
                aciklama="dönem geneli",
            )
            wb = load_workbook(yol)
            self.assertEqual(wb.sheetnames, ["Rapor", "Özet"])
            ws = wb["Rapor"]
            self.assertEqual(ws["B1"].value, "DNM")
            self.assertIn("Filtrelenen", ws["B7"].value)
            baslik = 9
            self.assertEqual(ws.cell(baslik, 1).value, "Tarih")
            self.assertEqual(ws.cell(baslik, 2).value, "Fatura")
            hucre_tarih = ws.cell(baslik + 1, 1).value
            self.assertEqual(getattr(hucre_tarih, "date", lambda: hucre_tarih)(), date(2026, 9, 1))
            self.assertEqual(ws.cell(baslik + 1, 1).number_format, "DD.MM.YYYY")
            self.assertIsInstance(ws.cell(baslik + 1, 4).value, (int, float))
            self.assertEqual(ws.cell(baslik + 1, 4).number_format, "#,##0.00")
            self.assertAlmostEqual(ws.cell(baslik + 2, 5).value, 0.5)
            self.assertEqual(ws.cell(baslik + 2, 5).number_format, "0.00%")
            self.assertEqual(ws.cell(baslik + 1, 2).value, "RAY-1")
            self.assertEqual(ws.cell(baslik + 2, 2).value, "RAY-2")
            self.assertEqual(ws.freeze_panes, "A10")
            self.assertIn("A9:", ws.auto_filter.ref)
            ozet = wb["Özet"]
            self.assertEqual(ozet["B1"].value, "Satış dönemi geneli")
            self.assertEqual(ozet["A9"].value, "Bekleyen tahsilat")
            self.assertIn("F", ozet["C9"].value)
            self.assertEqual(ozet["B11"].value, 1)


if __name__ == "__main__":
    unittest.main()
