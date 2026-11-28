"""Hesap listesi: sınıf A–Z, sonra ad A–Z (Türkçe + doğal sayı)."""

from __future__ import annotations

from types import SimpleNamespace

from database.hesap_siralama import (
    etiket_listesini_sirala,
    hesap_sinif_gorunen_adi,
    hesaplari_sirala,
    sinif_ciftlerini_sirala,
)


def test_sinif_sonra_ad_sirasi():
    hesaplar = [
        SimpleNamespace(id=3, hesap_adi="10 Nolu", alt_hesap_turu="POS", hesap_turu="BANKA", hesap_no=""),
        SimpleNamespace(id=1, hesap_adi="2 Nolu", alt_hesap_turu="MEVDUAT", hesap_turu="BANKA", hesap_no=""),
        SimpleNamespace(id=2, hesap_adi="Şube Hesabı", alt_hesap_turu="KMH", hesap_turu="BANKA", hesap_no=""),
        SimpleNamespace(id=4, hesap_adi="347", alt_hesap_turu="POS", hesap_turu="BANKA", hesap_no=""),
        SimpleNamespace(id=5, hesap_adi="Ana", alt_hesap_turu="KASA", hesap_turu="KASA", hesap_no=""),
    ]
    sirali = hesaplari_sirala(hesaplar)
    siniflar = [hesap_sinif_gorunen_adi(h) for h in sirali]
    # Kasa < KMH < Mevduat < POS (Türkçe etiket)
    assert siniflar == [
        "Kasa",
        "KMH Hesabı",
        "Mevduat Hesabı",
        "POS Hesabı",
        "POS Hesabı",
    ]
    poslar = [h.hesap_adi for h in sirali if (h.alt_hesap_turu or "") == "POS"]
    # Doğal: 10 < 347
    assert poslar == ["10 Nolu", "347"]


def test_dogal_sayi_hesap_adi():
    hesaplar = [
        SimpleNamespace(id=1, hesap_adi="10 Nolu Hesap", alt_hesap_turu="MEVDUAT", hesap_turu="BANKA"),
        SimpleNamespace(id=2, hesap_adi="2 Nolu Hesap", alt_hesap_turu="MEVDUAT", hesap_turu="BANKA"),
        SimpleNamespace(id=3, hesap_adi="347", alt_hesap_turu="MEVDUAT", hesap_turu="BANKA"),
    ]
    adlar = [h.hesap_adi for h in hesaplari_sirala(hesaplar)]
    assert adlar == ["2 Nolu Hesap", "10 Nolu Hesap", "347"]


def test_etiket_ozeller_bastan():
    assert etiket_listesini_sirala(["Ziraat", "Tümü", "Akbank", "Seçiniz"])[:2] == [
        "Tümü",
        "Seçiniz",
    ]
    assert etiket_listesini_sirala(["Ziraat", "Tümü", "Akbank", "Seçiniz"])[2:] == [
        "Akbank",
        "Ziraat",
    ]


def test_sinif_ciftleri_alfabetik():
    ogeler = [
        ("MEVDUAT", "Mevduat Hesabı"),
        ("KMH", "KMH Hesabı"),
        ("POS", "POS Hesabı"),
        ("KREDILER", "Krediler Hesabı"),
        ("KREDI_KARTI", "Kredi Kartı Hesabı"),
    ]
    assert [k for k, _ in sinif_ciftlerini_sirala(ogeler)] == [
        "KMH",
        "KREDI_KARTI",
        "KREDILER",
        "MEVDUAT",
        "POS",
    ]
