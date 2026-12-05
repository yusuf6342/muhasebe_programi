"""58×30 sade etiket: sayfa ölçüsü, adet ve barkod metni."""

from pathlib import Path

import fitz

from database.etiket_tasarim import HAZIR_ID, hazir_sablon, mm_pt, pdf_sayfalari, pdf_yaz


def test_hazir_sablonda_yalniz_ad_ve_barkod():
    sablon = hazir_sablon()
    assert sablon.kimlik == HAZIR_ID
    assert sablon.en_mm == 58 and sablon.boy_mm == 30
    assert [a.tur for a in sablon.alanlar] == ["urun_adi", "barkod"]


def test_pdf_olcusu_ve_adet(tmp_path: Path):
    sablon = hazir_sablon()
    kayit = {"stok_adi": "Çelik Menteşe Şğü", "barkod": "0123"}
    sayfalar, atlanan = pdf_sayfalari(sablon, [kayit], [2])
    assert atlanan == []
    assert len(sayfalar) == 2
    yol = tmp_path / "iki.pdf"
    pdf_yaz(yol, sablon, sayfalar)
    doc = fitz.open(yol)
    assert doc.page_count == 2
    kutu = doc[0].rect
    assert abs(kutu.width - mm_pt(58)) < 0.2
    assert abs(kutu.height - mm_pt(30)) < 0.2
    assert "0123" in doc[0].get_text()
    assert "Çelik" in doc[0].get_text()
    assert "TL" not in doc[0].get_text()
    doc.close()


def test_iki_urun_adet_toplami(tmp_path: Path):
    sablon = hazir_sablon()
    kayitlar = [
        {"stok_adi": "A ürün", "barkod": "AAA1"},
        {"stok_adi": "B ürün", "barkod": "BBB2"},
    ]
    sayfalar, _ = pdf_sayfalari(sablon, kayitlar, [2, 3])
    assert len(sayfalar) == 5
    yol = tmp_path / "bes.pdf"
    pdf_yaz(yol, sablon, sayfalar)
    assert fitz.open(yol).page_count == 5


def test_ean_kontrolu_numarayi_degistirmeden_basilir(tmp_path: Path):
    from stok_barkod_ui import code128_bitleri, etiket_barkod_durumu

    kod = "2573744083742"
    assert etiket_barkod_durumu(kod) is None
    assert code128_bitleri(kod)
    sablon = hazir_sablon()
    sayfalar, atlanan = pdf_sayfalari(sablon, [{"stok_adi": "Ray", "barkod": kod}], [1])
    assert atlanan == []
    yol = tmp_path / "code128.pdf"
    pdf_yaz(yol, sablon, sayfalar)
    assert kod in fitz.open(yol)[0].get_text()


def test_kayip_sablon_baska_etikete_donmez():
    from etiket_tasarimci_ui import sablon_pdf_ac

    yol, notlar, sablon = sablon_pdf_ac("yok-kimlik", [{"stok_adi": "A", "barkod": "1"}])
    assert yol is None and sablon is None
    assert notlar


def test_dinamik_alan_ornek_metni_kaydetmez():
    from database.etiket_tasarim import Alan, alan_degeri

    alan = Alan("1", "urun_adi", 0, 0, 10, 5, metin="ÖRNEK", kaynak="dinamik")
    assert alan_degeri(alan, {"stok_adi": "Gerçek Ürün"}) == "Gerçek Ürün"
    sabit = Alan("2", "metin", 0, 0, 10, 5, metin="RAY", kaynak="sabit")
    assert alan_degeri(sabit, {"stok_adi": "Gerçek Ürün"}) == "RAY"


def test_gecersiz_barkod_basilmaz():
    sablon = hazir_sablon()
    _sayfa, atlanan = pdf_sayfalari(sablon, [{"stok_adi": "X", "barkod": ""}], [1])
    assert atlanan
    assert _sayfa == []


def test_olcu_degisince_sayfa_degisir(tmp_path: Path):
    sablon = hazir_sablon()
    sablon.en_mm, sablon.boy_mm = 50, 25
    yol = tmp_path / "kucuk.pdf"
    pdf_yaz(yol, sablon, [{"stok_adi": "A", "barkod": "0123"}])
    kutu = fitz.open(yol)[0].rect
    assert abs(kutu.width - mm_pt(50)) < 0.2
    assert abs(kutu.height - mm_pt(25)) < 0.2
