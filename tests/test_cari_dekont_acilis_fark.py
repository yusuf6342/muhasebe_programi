"""Cari açılış farkı ve dekont yön birim testleri (DB yok)."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from database.cari_acilis_anlam import CARI_ALACAKLI, CARI_BORCLU
from database.cari_dekont_service import (
    DEKONT_ALACAK,
    DEKONT_BORC,
    CariDekontService,
)


def test_net_tutar_dict_ve_sayi():
    from cari_dekont_ui import _net_tutar

    with patch("cari_dekont_ui.net_bakiye", return_value={"bakiye": Decimal("12.50")}):
        assert _net_tutar(1) == Decimal("12.50")
    with patch("cari_dekont_ui.net_bakiye", return_value=Decimal("-3")):
        assert _net_tutar(1) == Decimal("-3")
    with patch("cari_dekont_ui.net_bakiye", side_effect=RuntimeError("db")):
        assert _net_tutar(1) == Decimal("0")



def test_dekont_musteri_yonleri():
    b, a = CariDekontService.dekont_cari_tutarlari("Müşteri", DEKONT_BORC, Decimal("100"))
    assert b == Decimal("100.00") and a == 0
    b, a = CariDekontService.dekont_cari_tutarlari("Müşteri", DEKONT_ALACAK, Decimal("50"))
    assert b == 0 and a == Decimal("50.00")


def test_dekont_tedarikci_yonleri():
    # Tedarikçi: A = borcumuz (kalem borç), B = avans/alacak tarafı
    b, a = CariDekontService.dekont_cari_tutarlari("Tedarikçi", DEKONT_ALACAK, Decimal("100"))
    assert b == Decimal("100.00") and a == 0
    b, a = CariDekontService.dekont_cari_tutarlari("Tedarikçi", DEKONT_BORC, Decimal("40"))
    assert b == 0 and a == Decimal("40.00")


class _Sess:
    def get(self, *_a, **_k):
        return SimpleNamespace(cari_turu="Müşteri")

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def test_acilis_fark_hesabi():
    ozet = {
        "kayitlar": [{"borc": Decimal("8000"), "alacak": Decimal("0")}],
        "toplam_borc": Decimal("8000"),
        "toplam_alacak": Decimal("0"),
        "net": Decimal("8000"),
        "net_etiket": "B",
        "net_mutlak": Decimal("8000"),
    }
    with patch.object(CariDekontService, "acilis_net_ozet", return_value=ozet):
        with patch("database.cari_dekont_service.get_session", return_value=_Sess()):
            plan = CariDekontService.acilis_fark_hesapla(
                1, hedef_tutar=Decimal("10000"), yon=CARI_BORCLU
            )
    assert plan["fark_yon"] == CARI_BORCLU
    assert plan["fark_tutar"] == Decimal("2000.00")


def test_acilis_fark_sifir():
    ozet = {
        "kayitlar": [],
        "toplam_borc": Decimal("0"),
        "toplam_alacak": Decimal("0"),
        "net": Decimal("0"),
        "net_etiket": "Kapalı",
        "net_mutlak": Decimal("0"),
    }
    with patch.object(CariDekontService, "acilis_net_ozet", return_value=ozet):
        with patch("database.cari_dekont_service.get_session", return_value=_Sess()):
            plan = CariDekontService.acilis_fark_hesapla(
                1, hedef_tutar=Decimal("0"), yon=CARI_BORCLU
            )
    assert plan["fark_yon"] is None
    assert plan["fark_tutar"] == Decimal("0.00")
