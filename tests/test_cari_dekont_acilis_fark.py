"""Cari açılış farkı ve dekont yön birim testleri (DB yok)."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def _guncel_bakiye():
    with patch("database.cari_bakiye_service.net_bakiye", return_value={"bakiye": Decimal("0")}):
        yield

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
    # Defter sütunları cari türünden bağımsızdır; yalnız açık kalem yönü değişir.
    b, a = CariDekontService.dekont_cari_tutarlari("Tedarikçi", DEKONT_ALACAK, Decimal("100"))
    assert b == 0 and a == Decimal("100.00")
    b, a = CariDekontService.dekont_cari_tutarlari("Tedarikçi", DEKONT_BORC, Decimal("40"))
    assert b == Decimal("40.00") and a == 0


class _Sess:
    def get(self, *_a, **_k):
        return SimpleNamespace(cari_turu="Müşteri", cari_kodu="M1", unvan="Musteri")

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


class _SessTedarikci(_Sess):
    def get(self, *_a, **_k):
        return SimpleNamespace(cari_turu="Tedarikçi", cari_kodu="T00076", unvan="SELECTRON")


def test_selectron_ornek_alacak_sutunu():
    """Açılış -27.701,25 iken A 34.856,19 hedefi → Alacak 7.154,94 (Borç değil)."""
    ozet = {
        "kayitlar": [
            {"borc": Decimal("42924.92"), "alacak": Decimal("0")},
            {"borc": Decimal("0"), "alacak": Decimal("70626.17")},
        ],
        "toplam_borc": Decimal("42924.92"),
        "toplam_alacak": Decimal("70626.17"),
        "net": Decimal("-27701.25"),
        "net_etiket": "A",
        "net_mutlak": Decimal("27701.25"),
    }
    with patch.object(CariDekontService, "acilis_net_ozet", return_value=ozet):
        with patch("database.cari_dekont_service.get_session", return_value=_SessTedarikci()):
            plan = CariDekontService.acilis_fark_hesapla(
                297, hedef_tutar=Decimal("34856.19"), yon=CARI_ALACAKLI
            )
    assert plan["hedef_net"] == Decimal("-34856.19")
    assert plan["fark_net"] == Decimal("-7154.94")
    assert plan["fark_yon"] == CARI_ALACAKLI
    assert plan["fark_tutar"] == Decimal("7154.94")
    assert plan["fark_borc"] == Decimal("0.00")
    assert plan["fark_alacak"] == Decimal("7154.94")
    assert plan["fark_sutun"] == "Alacak"


def test_tedarikci_pozitif_fark_borc_sutunu():
    ozet = {
        "kayitlar": [{"borc": Decimal("0"), "alacak": Decimal("1000")}],
        "toplam_borc": Decimal("0"),
        "toplam_alacak": Decimal("1000"),
        "net": Decimal("-1000"),
        "net_etiket": "A",
        "net_mutlak": Decimal("1000"),
    }
    with patch.object(CariDekontService, "acilis_net_ozet", return_value=ozet):
        with patch("database.cari_dekont_service.get_session", return_value=_SessTedarikci()):
            plan = CariDekontService.acilis_fark_hesapla(
                2, hedef_tutar=Decimal("500"), yon=CARI_BORCLU
            )
    assert plan["fark_yon"] == CARI_BORCLU
    assert plan["fark_borc"] == Decimal("1500.00")
    assert plan["fark_alacak"] == Decimal("0.00")
    assert plan["fark_sutun"] == "Borç"


def test_tarihli_hedef_fatura_dahil():
    """09.09 gün sonu -30.690,15 → A 34.856,19 = Alacak 4.166,04 (açılış 7.154 değil)."""
    from datetime import date

    from database.cari_dekont_service import KAPSAM_TARIHLI

    ozet = {
        "kayitlar": [],
        "toplam_borc": Decimal("42924.92"),
        "toplam_alacak": Decimal("70626.17"),
        "net": Decimal("-27701.25"),
        "net_etiket": "A",
        "net_mutlak": Decimal("27701.25"),
    }
    nb = {
        "bakiye": Decimal("-30690.15"),
        "toplam_borc": Decimal("42924.92"),
        "toplam_alacak": Decimal("73615.07"),
        "as_of": date(2026, 9, 9),
        "hareket_sayisi": 10,
    }
    guncel = {"bakiye": Decimal("-25418.79")}
    with patch.object(CariDekontService, "acilis_net_ozet", return_value=ozet):
        with patch("database.cari_dekont_service.get_session", return_value=_SessTedarikci()):
            with patch("database.cari_bakiye_service.net_bakiye", side_effect=[nb, guncel]):
                plan = CariDekontService.acilis_fark_hesapla(
                    297,
                    hedef_tutar=Decimal("34856.19"),
                    yon=CARI_ALACAKLI,
                    kapsam=KAPSAM_TARIHLI,
                    as_of=date(2026, 9, 9),
                )
    assert plan["kapsam"] == KAPSAM_TARIHLI
    assert plan["mevcut_net"] == Decimal("-30690.15")
    assert plan["fark_alacak"] == Decimal("4166.04")
    assert plan["fark_borc"] == Decimal("0.00")
    assert plan["fark_sutun"] == "Alacak"
    assert plan["sonrasi_guncel_net"] == Decimal("-29584.83")
