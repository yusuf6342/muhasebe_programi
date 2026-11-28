"""Evo sütun-altı filtre: metin/Türkçe, arasında, saat, boş/sıfır."""
from __future__ import annotations

from liste_filtre_ui import (
    OP_ARASINDA,
    OP_BOS,
    OP_BOS_DEGIL,
    OP_ICERIR,
    TIP_METIN,
    TIP_SAAT,
    TIP_SAYI,
    TIP_TARIH,
    operator_filtre_eslesir,
    operator_filtre_gecerli_mu,
    operator_filtre_olustur,
    operator_listesi,
    saat_oku_tr,
    satir_kolon_filtre_uygun,
)
from sutun_alti_filtre_ui import arasinda_etiketleri, kolon_tipi_varsayilan


def test_metin_turkce_tek_karakter():
    f = {"op": OP_ICERIR, "deger": "ş", "tip": TIP_METIN}
    assert operator_filtre_eslesir("Şişli", f)
    assert operator_filtre_eslesir("AŞ", f)
    assert not operator_filtre_eslesir("Adana", f)


def test_metin_arasında_yok():
    ops = [kod for kod, _ in operator_listesi(TIP_METIN)]
    assert OP_ARASINDA not in ops


def test_tarih_arasında_dahil_ve_gecersiz():
    f = operator_filtre_olustur(OP_ARASINDA, "01.11.2026", "25.11.2026", TIP_TARIH)
    assert operator_filtre_gecerli_mu(f)[0]
    assert operator_filtre_eslesir("01.11.2026", f)
    assert operator_filtre_eslesir("25.11.2026", f)
    assert operator_filtre_eslesir("15.11.2026", f)
    assert not operator_filtre_eslesir("26.11.2026", f)
    bad = operator_filtre_olustur(OP_ARASINDA, "25.11.2026", "01.11.2026", TIP_TARIH)
    ok, msg = operator_filtre_gecerli_mu(bad)
    assert not ok and "büyük" in msg.lower()


def test_tutar_arasında_negatif_ondalik():
    f = operator_filtre_olustur(OP_ARASINDA, "-10,50", "1.000,00", TIP_SAYI)
    assert operator_filtre_eslesir("-10,50", f)
    assert operator_filtre_eslesir("0", f)
    assert operator_filtre_eslesir("1.000,00", f)
    assert not operator_filtre_eslesir("-10,51", f)


def test_bos_ve_sifir_ayri():
    assert operator_filtre_eslesir("", {"op": OP_BOS, "tip": TIP_SAYI})
    assert operator_filtre_eslesir("—", {"op": OP_BOS, "tip": TIP_SAYI})
    assert not operator_filtre_eslesir("0", {"op": OP_BOS, "tip": TIP_SAYI})
    assert operator_filtre_eslesir("0", {"op": OP_BOS_DEGIL, "tip": TIP_SAYI})
    assert operator_filtre_eslesir("0,00", {"op": OP_BOS_DEGIL, "tip": TIP_SAYI})


def test_saat_arasında():
    assert saat_oku_tr("09:30") == (9, 30, 0)
    assert saat_oku_tr("17:44:54") == (17, 44, 54)
    f = operator_filtre_olustur(OP_ARASINDA, "09:00", "17:00", TIP_SAAT)
    assert operator_filtre_eslesir("09:00", f)
    assert operator_filtre_eslesir("12:30", f)
    assert operator_filtre_eslesir("17:00", f)
    assert not operator_filtre_eslesir("17:01", f)


def test_coklu_and_sifir_sonuc():
    kolonlar = ("kod", "unvan", "bakiye")
    values = ("M001", "ŞİRİN MOBİLYA", "0,00")
    filtre = {
        "unvan": {"op": OP_ICERIR, "deger": "şirin", "tip": TIP_METIN},
        "bakiye": {
            "op": OP_ARASINDA,
            "deger": "100,00",
            "deger2": "500,00",
            "tip": TIP_SAYI,
        },
    }
    assert not satir_kolon_filtre_uygun(values, kolonlar, filtre)


def test_kimlik_alanlari_metin():
    assert kolon_tipi_varsayilan("kod") == TIP_METIN
    assert kolon_tipi_varsayilan("gsm") == TIP_METIN
    assert kolon_tipi_varsayilan("vergi_no") == TIP_METIN
    assert kolon_tipi_varsayilan("bakiye") == TIP_SAYI
    assert kolon_tipi_varsayilan("tarih") == TIP_TARIH
    assert kolon_tipi_varsayilan("saat") == TIP_SAAT


def test_arasinda_etiket_tutar_miktar():
    a, b, _ = arasinda_etiketleri(TIP_SAYI, "toplam")
    assert "tutar" in a.lower()
    a2, b2, _ = arasinda_etiketleri(TIP_SAYI, "miktar")
    assert "miktar" in a2.lower()
    a3, b3, _ = arasinda_etiketleri(TIP_TARIH, "tarih")
    assert "tarih" in a3.lower()


def test_cari_ve_fatura_ui_evo_bagli():
    from pathlib import Path

    app = Path("app.py").read_text(encoding="utf-8")
    assert "TreeviewSutunAltiFiltre" in app
    assert "_cari_sutun_filtre" in app
    assert "_fatura_sutun_filtre" in app
    assert "_iade_sutun_filtre" in app
    assert "_alis_fat_sutun_filtre" in app
    ali = Path("alis_iade_ui.py").read_text(encoding="utf-8")
    assert "TreeviewSutunAltiFiltre" in ali
