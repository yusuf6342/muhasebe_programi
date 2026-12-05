"""58×30 medya / 54×26 içerik; çubuk %50; tek sayfa = tek etiket."""

from __future__ import annotations

import inspect
import re
import unittest

from lot_etiket_ui import lot_etiket_html
from stok_barkod_ui import (
    ETIKET_CUBUK_ESKI_MM,
    ETIKET_CUBUK_YENI_MM,
    ETIKET_MEDYA_BOY_MM,
    ETIKET_MEDYA_EN_MM,
    code128_bitleri,
    code128_svg,
    etiket_barkod_durumu,
    etiket_html,
    etiket_yerlesim,
    StokBarkodBasimSayfasi,
)
from stok_ui import StokKartiDialog


class EtiketBarkodYerlesimTest(unittest.TestCase):
    def test_yerlesim_58x30_icerik_54x26(self):
        y = etiket_yerlesim(ETIKET_MEDYA_EN_MM, ETIKET_MEDYA_BOY_MM)
        self.assertEqual(y["ic_en"], 54.0)
        self.assertEqual(y["ic_boy"], 26.0)
        self.assertEqual(y["kenar"], 2.0)
        self.assertEqual(y["cubuk_mm"], ETIKET_CUBUK_YENI_MM)
        self.assertEqual(y["cubuk_eski_mm"], ETIKET_CUBUK_ESKI_MM)
        self.assertAlmostEqual(y["cubuk_mm"], y["cubuk_eski_mm"] * 0.5, places=2)
        self.assertEqual(y["orta_eksen_mm"], 29.0)
        self.assertLessEqual(
            y["barkod_blok_mm"] + y["ad_mm"] + y["alt_mm"],
            y["ic_boy"] + 0.01,
        )

    def test_lot_urun_adi_tek_satir_ortali(self):
        html = lot_etiket_html(
            [
                {
                    "barkod": "L00000001",
                    "stok_adi": "Çok Uzun Türkçe Ürün Adı Şğüöçı İle Test",
                    "birim": "Adet",
                    "satis_fiyati": 12.5,
                    "etiket_adedi": 1,
                    "lot_no": "LOT-1",
                }
            ],
            lot_goster=True,
            genislik_mm=58,
            yukseklik_mm=30,
        )
        self.assertIn("white-space:nowrap", html.replace(" ", ""))
        self.assertIn("Çok Uzun Türkçe Ürün Adı", html)
        self.assertIn('class="metin"', html)
        self.assertIn('class="birim"', html)
        self.assertRegex(html, r"TRY\s*<span class=\"birim\">")
        self.assertNotIn("KDV dahil", html)
        self.assertIn("54mm", html.replace(" ", ""))
        self.assertIn("26mm", html.replace(" ", ""))
        # Çubuk SVG px: ~7 mm × 3.78 ≈ 26
        yukseklikler = re.findall(r'height="(\d+)" fill="#000"', html)
        self.assertTrue(yukseklikler)
        self.assertLessEqual(max(int(h) for h in yukseklikler), 30)

    def test_code128_svg_hedef_genislik_ortali(self):
        kod = "8690123456789"
        svg = code128_svg(kod, yukseklik=26, hedef_genislik_px=200)
        self.assertIn('width="100%"', svg)
        self.assertIn("preserveAspectRatio=\"xMidYMid meet\"", svg)
        self.assertIn('text-anchor="middle"', svg)
        bits = code128_bitleri(kod)
        quiet = 10
        vb = bits and (len(bits) + 2 * quiet)
        self.assertIn(f'viewBox="0 0 {vb} ', svg)
        xs = [int(m) for m in re.findall(r'<rect x="(\d+)"', svg)]
        self.assertTrue(xs)
        self.assertGreaterEqual(min(xs), quiet)

    def test_etiket_html_58x30_barkod_yayilir(self):
        html = etiket_html(
            [
                {
                    "barkod": "8690000000017",
                    "stok_kodu": "S1",
                    "stok_adi": "Kısa Ad",
                    "birim": "Adet",
                    "fiyat": 10,
                }
            ],
            kopya=1,
            genislik_mm=58,
            yukseklik_mm=30,
        )
        self.assertIn('width="100%"', html)
        self.assertIn(".barkod svg", html)
        self.assertIn("54mm", html.replace(" ", ""))
        self.assertIn("cin-etiket-sablon", html)
        self.assertIn("v2-58x30-icerik-54x26", html)

    def test_coklu_etiket_son_sayfa_bos_degil(self):
        """N kopya → N .etiket; son etiketten sonra boş sayfa (page-break) yok."""
        html = etiket_html(
            [
                {
                    "barkod": "8699996204893",
                    "stok_kodu": "S2",
                    "stok_adi": "ALÜMİNYUM KALIN L KULP 96 MM SİYAH",
                    "birim": "Adet",
                    "fiyat": 80,
                }
            ],
            kopya=3,
            genislik_mm=58,
            yukseklik_mm=30,
        )
        self.assertEqual(html.count('class="etiket"'), 3)
        self.assertIn(".etiket:last-of-type", html)
        self.assertRegex(html, r"\.etiket:last-of-type\s*\{[^}]*page-break-after:\s*auto")
        self.assertIn("document.fonts", html)
        self.assertIn('id="btn-yazdir"', html)
        self.assertIn("white-space: nowrap", html)
        lot = lot_etiket_html(
            [
                {
                    "barkod": "8699996204893",
                    "stok_adi": "ALÜMİNYUM KALIN L KULP 96 MM SİYAH",
                    "birim": "Adet",
                    "satis_fiyati": 80,
                    "etiket_adedi": 2,
                }
            ],
            genislik_mm=58,
            yukseklik_mm=30,
        )
        self.assertEqual(lot.count('class="etiket"'), 2)
        self.assertIn(".etiket:last-of-type", lot)

    def test_alt_tasar_barkod_satiri_yok_cubuk_alti_numara_var(self):
        """Çubuk altı barkod numarası SVG'de kalır; en alttaki ayrı .kod satırı yoktur."""
        barkod = "8699996204893"
        html = etiket_html(
            [{"barkod": barkod, "stok_kodu": barkod, "stok_adi": "Test", "birim": "Adet", "fiyat": 1}],
            kopya=1,
            genislik_mm=58,
            yukseklik_mm=30,
        )
        self.assertNotIn('class="kod"', html)
        self.assertIn('data-alan="cubuk-ve-numara"', html)
        self.assertIn(f">{barkod}</text>", html)
        self.assertIn("text-anchor=\"middle\"", html)
        yukseklikler = [int(h) for h in re.findall(r'height="(\d+)" fill="#000"', html)]
        self.assertTrue(yukseklikler)
        # ~7 mm × 3.78 ≈ 26 px; eski max 52'nin yarısından küçük olmalı
        self.assertLessEqual(max(yukseklikler), 30)
        self.assertIn("class=\"fiyat\"", html)

    def test_foto_urun_tek_satir_fiyat_ayni_etiket(self):
        """Fotoğraftaki uzun ad + fiyat aynı 54×26 kutuda; ikinci sayfa yok."""
        html = etiket_html(
            [
                {
                    "barkod": "2608111125537",
                    "stok_kodu": "R1",
                    "stok_adi": "RAYMENT 35X45 TELESKOPİK RAY",
                    "birim": "Adet",
                    "fiyat": 1750,
                }
            ],
            kopya=4,
            genislik_mm=58,
            yukseklik_mm=30,
        )
        self.assertEqual(html.count('class="etiket"'), 4)
        self.assertIn("RAYMENT 35X45 TELESKOPİK RAY", html)
        self.assertIn("1.750,00 TL", html)
        self.assertIn("white-space: nowrap", html)
        self.assertIn("overflow: hidden", html)
        self.assertIn("size: 58mm 30mm", html)

    def test_ornek_gecersiz_ean13_durumu(self):
        self.assertIsNone(etiket_barkod_durumu("2575765502612"))
        from stok_barkod_ui import etiket_barkod_aciklama

        self.assertIn("Code 128", etiket_barkod_aciklama("2573744083742"))

    def test_cift_tik_ve_yeniden_olustur_bagli(self):
        self.assertTrue(hasattr(StokBarkodBasimSayfasi, "_satir_cift_tik"))
        self.assertTrue(hasattr(StokKartiDialog, "barkodu_yeniden_olustur"))
        sig = inspect.signature(StokKartiDialog.__init__)
        self.assertIn("on_saved", sig.parameters)


if __name__ == "__main__":
    unittest.main()
