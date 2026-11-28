"""Müşteri listesi — Valör gün görüntüsü (ceil tam sayı; boş/sıfır ayrımı)."""

from cari_liste_ui import gecen_gun_goster, gecen_gun_gosterim_sayi, gecen_gun_sayi


def test_gecen_gun_tam_sayi():
    assert gecen_gun_goster(38) == "38"
    assert gecen_gun_goster(0) == "0"
    assert gecen_gun_goster(-5) == "-5"


def test_gecen_gun_ceil_ondalik():
    """Küsurat yukarı yuvarlanır; hücrede «gün» yok."""
    assert gecen_gun_goster(38.2) == "39"
    assert gecen_gun_goster(33.49) == "34"
    assert gecen_gun_goster("9,0") == "9"
    assert gecen_gun_goster("18,70") == "19"
    assert gecen_gun_goster(13.3) == "14"
    assert gecen_gun_gosterim_sayi(9.0) == 9
    assert gecen_gun_gosterim_sayi(9.01) == 10


def test_gecen_gun_bos_null():
    """Hesaplanamayan / boş → sahte 0 üretilmez."""
    assert gecen_gun_goster(None) == ""
    assert gecen_gun_goster("") == ""
    assert gecen_gun_goster("  ") == ""
    assert gecen_gun_sayi(None) is None
    assert gecen_gun_gosterim_sayi(None) is None


def test_gecen_gun_ham_deger_korunur():
    """Kaynak hassasiyet korunur; ekran/filtre ceil tam gün kullanır."""
    assert gecen_gun_sayi(33.49) == 33.49
    assert gecen_gun_sayi("33,50") == 33.5
    assert gecen_gun_sayi("38 gün") == 38.0
    assert gecen_gun_sayi("9,0 gün") == 9.0
    assert "gün" not in gecen_gun_goster(33.49)
    assert gecen_gun_gosterim_sayi(33.49) == 34
