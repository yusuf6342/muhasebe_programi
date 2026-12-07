from decimal import Decimal

from database.cin_eksik_evrak import sinif_belirle


def test_ayni_numara_eslesir_eksik_sayilmaz():
    aday = [{"ayni_numara": True, "iptal": False, "tutar": Decimal("10")}]
    assert sinif_belirle(True, aday, Decimal("10")) is None


def test_farkli_numara_c_grubudur():
    aday = [{"ayni_numara": False, "iptal": True, "tutar": Decimal("10"), "no": "IPT-SAF1"}]
    assert sinif_belirle(True, aday, Decimal("10")) == "C"


def test_tutar_farki_e_grubudur():
    aday = [{"ayni_numara": True, "iptal": False, "tutar": Decimal("10.29")}]
    assert sinif_belirle(True, aday, Decimal("10")) == "E"


def test_kimlik_yoksa_d():
    assert sinif_belirle(False, [], None) == "D"


def test_aday_yoksa_cagiran_a_veya_b_der():
    assert sinif_belirle(True, [], Decimal("10")) is None
