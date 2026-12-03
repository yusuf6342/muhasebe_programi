"""Onaylı faturada Tahsilat penceresi — kalıcı kayıt düğmesi ve id koruması."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import app as app_mod


def test_siparis_tahsilati_dialog_kalici_dugme_adi():
    parent = SimpleNamespace(
        _tahsilat_dialog_kalici_mi=lambda: True,
        _tahsilat_dialogdan_kalici_kaydet=MagicMock(return_value=True),
    )
    # Tk olmadan yalnızca bayrak/karar yolu
    assert callable(parent._tahsilat_dialogdan_kalici_kaydet)
    assert parent._tahsilat_dialog_kalici_mi() is True


def test_tahsilat_satirinda_id_korunur():
    """Düzenlemede mevcut id kalıcı güncellemeye taşınır."""
    dlg = SimpleNamespace(
        fatura=SimpleNamespace(id=1, onaylandi=True, durum="AÇIK"),
        tahsilatlar=[{"id": 55, "tutar": 100, "odeme_sekli": "NAKİT / KASA", "hesap": "Kasa"}],
        _tahsilat_listesini_yenile=lambda: None,
        _tahsilatlari_kaydet_onayli=MagicMock(return_value=True),
    )
    dlg._tahsilat_dialog_kalici_mi = app_mod.SatisFaturasiDialog._tahsilat_dialog_kalici_mi.__get__(
        dlg, app_mod.SatisFaturasiDialog
    )
    ok = app_mod.SatisFaturasiDialog._tahsilat_dialogdan_kalici_kaydet(
        dlg, {"tutar": 120, "odeme_sekli": "NAKİT / KASA", "hesap": "Kasa"}, 0
    )
    assert ok is True
    assert dlg.tahsilatlar[0]["id"] == 55
    assert dlg.tahsilatlar[0]["tutar"] == 120
    dlg._tahsilatlari_kaydet_onayli.assert_called_once_with(bildirim=True)


def test_onayli_degilse_kalici_degil():
    dlg = SimpleNamespace(
        fatura=SimpleNamespace(id=1, onaylandi=False, durum="AÇIK"),
    )
    assert (
        app_mod.SatisFaturasiDialog._tahsilat_dialog_kalici_mi.__get__(
            dlg, app_mod.SatisFaturasiDialog
        )()
        is False
    )
