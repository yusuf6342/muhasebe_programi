"""Gider fişi liste sütunları / filtre birim testleri (DB yok)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from liste_filtre_ui import (
    OP_ARASINDA,
    OP_BOS,
    OP_BOS_DEGIL,
    OP_ICERIR,
    operator_filtre_eslesir,
    sayi_oku_tr,
    satir_kolon_filtre_uygun,
)


def test_tutar_tr_ve_sifir_negatif():
    assert sayi_oku_tr("1.234,56") == Decimal("1234.56")
    assert sayi_oku_tr("0") == Decimal("0")
    assert sayi_oku_tr("0,00") == Decimal("0")
    assert sayi_oku_tr("-12,50") == Decimal("-12.50")
    assert sayi_oku_tr("—") is None


def test_tutar_arasinda_sinir_dahil():
    f = {"op": OP_ARASINDA, "deger": "1.000,00", "deger2": "5.000,00", "tip": "sayi"}
    assert operator_filtre_eslesir("1.000,00", f)
    assert operator_filtre_eslesir("5.000,00", f)
    assert operator_filtre_eslesir("2.500,50", f)
    assert not operator_filtre_eslesir("999,99", f)
    assert not operator_filtre_eslesir("5.000,01", f)


def test_tarih_arasinda_sinir_dahil():
    f = {
        "op": OP_ARASINDA,
        "deger": "20.11.2026",
        "deger2": "23.11.2026",
        "tip": "tarih",
    }
    assert operator_filtre_eslesir("20.11.2026", f)
    assert operator_filtre_eslesir("23.11.2026", f)
    assert operator_filtre_eslesir("21.11.2026", f)
    assert not operator_filtre_eslesir("19.11.2026", f)
    assert not operator_filtre_eslesir("24.11.2026", f)


def test_coklu_sutun_and():
    kolonlar = ("tarih", "tutar", "hizmet", "pb")
    values = ("15.11.2026", "250,00", "POS komisyon", "TL")
    filtre = {
        "tarih": {
            "op": OP_ARASINDA,
            "deger": "01.11.2026",
            "deger2": "23.11.2026",
            "tip": "tarih",
        },
        "tutar": {
            "op": OP_ARASINDA,
            "deger": "100,00",
            "deger2": "1.000,00",
            "tip": "sayi",
        },
        "hizmet": {"op": OP_ICERIR, "deger": "komisyon", "tip": "metin"},
        "pb": {"op": "esit", "deger": "TL", "tip": "metin"},
    }
    assert satir_kolon_filtre_uygun(values, kolonlar, filtre)
    filtre2 = dict(filtre)
    filtre2["pb"] = {"op": "esit", "deger": "USD", "tip": "metin"}
    assert not satir_kolon_filtre_uygun(values, kolonlar, filtre2)


def test_cari_bos_dash():
    assert operator_filtre_eslesir("—", {"op": OP_BOS, "tip": "metin"})
    assert not operator_filtre_eslesir("—", {"op": OP_BOS_DEGIL, "tip": "metin"})
    assert operator_filtre_eslesir("C001 — Firma", {"op": OP_BOS_DEGIL, "tip": "metin"})


def test_gider_fisi_ui_kolon_sirasi():
    from pathlib import Path

    src = Path("gider_fisi_ui.py").read_text(encoding="utf-8")
    assert "TreeviewSutunAltiFiltre" in src
    assert "gider_fisi_liste_satirlari" in src
    # Beklenen sıra: Belge, Tarih, Cari, Hesap, Hizmet, Tutar, PB, ...
    i_belge = src.index('"belge"')
    i_tarih = src.index('"tarih"', i_belge)
    i_cari = src.index('"cari"', i_tarih)
    i_hesap = src.index('"hesap"', i_cari)
    i_hizmet = src.index('"hizmet"', i_hesap)
    i_tutar = src.index('"tutar"', i_hizmet)
    i_pb = src.index('"pb"', i_tutar)
    assert i_belge < i_tarih < i_cari < i_hesap < i_hizmet < i_tutar < i_pb
