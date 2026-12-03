"""Mevduat hareketleri Cari / Banka — virman karşı hesabı (DB yok, saf yardımcılar)."""

from types import SimpleNamespace

from database.finans_service import FinansService


def test_banka_hesap_cari_banka_metni_ornek_bicim():
    hesap = SimpleNamespace(
        hesap_adi="Enpara Mehmet Can — KMH/MEVDUAT",
        alt_hesap_turu="MEVDUAT_KMH",
        para_birimi="TRY",
        banka_karti=SimpleNamespace(banka_adi="Enpara Mehmet Can"),
    )
    assert FinansService.banka_hesap_cari_banka_metni(hesap) == (
        "Enpara Mehmet Can — KMH/MEVDUAT — TRY"
    )


def test_banka_hesap_cari_banka_metni_alt_etiket_yedek():
    hesap = SimpleNamespace(
        hesap_adi="Akbank USD",
        alt_hesap_turu="MEVDUAT",
        para_birimi="USD",
        banka_karti=SimpleNamespace(banka_adi="Akbank"),
    )
    assert FinansService.banka_hesap_cari_banka_metni(hesap) == "Akbank — Mevduat — USD"


def test_virman_satir_karsi_yonleri():
    esleme = {"cikis_id": 10, "giris_id": 20, "masraf_idler": [10]}
    assert (
        FinansService._virman_satir_karsi_hesap_id("BANKA VİRMAN ÇIKIŞ", 10, esleme)
        == 20
    )
    assert (
        FinansService._virman_satir_karsi_hesap_id("BANKA VİRMAN GİRİŞ", 20, esleme)
        == 10
    )
    assert (
        FinansService._virman_satir_karsi_hesap_id("BANKA VİRMAN MASRAF", 10, esleme)
        == 20
    )
    assert (
        FinansService._virman_satir_karsi_hesap_id("BANKA VİRMAN ÇIKIŞ", 10, None)
        is None
    )


def test_ekstre_sutun_adi_cari_banka():
    from database.banka_hesap_ekstre_service import SUTUNLAR

    assert SUTUNLAR[3] == "Cari / Banka"
    assert "Cari" not in SUTUNLAR
