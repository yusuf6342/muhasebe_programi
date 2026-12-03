"""Nihai valör günü: küsurat varsa bir kez yukarı tam sayı."""

from decimal import Decimal

from cari_borc_alacak_ozet import gun_goster
from database.cari_ortalama_valor_service import valor_gun_tavan


def test_ornekler():
    assert valor_gun_tavan(Decimal("33.43")) == 34
    assert valor_gun_tavan(Decimal("48.78")) == 49
    assert valor_gun_tavan(Decimal("33.00")) == 33
    assert valor_gun_tavan(Decimal("33")) == 33
    assert valor_gun_tavan(Decimal("33.01")) == 34
    assert valor_gun_tavan(Decimal("33.001")) == 34
    assert valor_gun_tavan(Decimal("0.01")) == 1
    assert valor_gun_tavan(Decimal("0")) == 0
    assert valor_gun_tavan(0) == 0
    assert valor_gun_tavan(34) == 34


def test_negatif_ve_bos():
    assert valor_gun_tavan(Decimal("-2.4")) == -2
    assert valor_gun_tavan(Decimal("-2")) == -2
    assert valor_gun_tavan(Decimal("-0.01")) == 0
    assert valor_gun_tavan(None) is None
    assert valor_gun_tavan("") is None
    assert valor_gun_tavan("  ") is None
    assert valor_gun_tavan("abc") is None


def test_durum_ayrik():
    from cari_borc_alacak_ozet import acik_valor_metni

    assert acik_valor_metni(
        {"bakiye_ortalama_valor_gun": 0, "ortalama_valor_sebep": None}, liste=True
    ) == "0"
    assert acik_valor_metni(
        {"bakiye_ortalama_valor_gun": None, "ortalama_valor_sebep": "Açık hareket yok"},
        liste=True,
    ) == "Açık hareket yok"
    assert acik_valor_metni(
        {"bakiye_ortalama_valor_gun": None, "ortalama_valor_sebep": "Tarih eksik"}
    ) == "Tarih eksik"
    assert acik_valor_metni(
        {"bakiye_ortalama_valor_gun": None, "ortalama_valor_sebep": "Oturum yok"},
        liste=True,
    ) == "Hesaplanamadı"
    assert acik_valor_metni(
        {
            "ortalama_valor_sebep": "İki yön açık",
            "bakiye_ortalama_valor_gun": None,
            "borc_acik_valor_gun": 30,
            "alacak_acik_valor_gun": 10,
        },
        liste=True,
    ) == "Borç 30 / Alacak 10"


def test_gosterim():
    assert gun_goster(Decimal("33.43")) == "34 GÜN"
    assert gun_goster(Decimal("48.78")) == "49 GÜN"
    assert gun_goster(Decimal("33")) == "33 GÜN"
    assert gun_goster(Decimal("0")) == "0 GÜN"
    assert gun_goster(Decimal("-2.4")) == "-2 GÜN"
    assert gun_goster(None) == "—"
    assert gun_goster("") == "—"
