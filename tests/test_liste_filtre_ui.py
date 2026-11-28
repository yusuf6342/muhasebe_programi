"""liste_filtre_ui ortak yardımcılar."""

from decimal import Decimal
import inspect

from liste_filtre_ui import (
    baslik_filtre_metni,
    filtre_ozet_metni,
    sayfa_bilgi_metni,
    sayfa_dilim,
    satir_kolon_filtre_uygun,
    treeview_filtre_bagla,
    tutar_aralik_uygun,
    tutar_oku,
)


def test_tutar_oku_tr():
    assert tutar_oku("1.250,75") == Decimal("1250.75")
    assert tutar_oku("") is None
    assert tutar_oku(None) is None


def test_tutar_aralik():
    assert tutar_aralik_uygun(100, Decimal("50"), Decimal("150"))
    assert not tutar_aralik_uygun(40, Decimal("50"), None)
    assert not tutar_aralik_uygun(200, None, Decimal("150"))


def test_satir_kolon_filtre():
    kolonlar = ("a", "b")
    values = ("x", "y")
    assert satir_kolon_filtre_uygun(values, kolonlar, {})
    assert satir_kolon_filtre_uygun(values, kolonlar, {"a": {"x"}})
    assert not satir_kolon_filtre_uygun(values, kolonlar, {"a": {"z"}})


def test_baslik_ve_sayfa():
    assert "▾" in baslik_filtre_metni("Müşteri")
    assert "▼" in baslik_filtre_metni("Müşteri", filtre_aktif=True)
    assert "↑" in baslik_filtre_metni("Müşteri", siralama=("a", False), kolon="a")
    assert sayfa_bilgi_metni(0, 0, 100) == "0 kayıt"
    assert "1/3" in sayfa_bilgi_metni(250, 0, 100)
    assert len(sayfa_dilim(list(range(25)), 1, 10)) == 10


def test_filtre_ozet():
    assert "Toplam: 5" in filtre_ozet_metni(gorunen=5, toplam=5)
    assert "Gösterilen: 2 / 5" in filtre_ozet_metni(gorunen=2, toplam=5, aktif_filtre=1)


def test_treeview_filtre_bagla_imza():
    """DOC5 yardımcısı geriye uyumlu konumsal imza ile import edilir."""
    sig = inspect.signature(treeview_filtre_bagla)
    params = list(sig.parameters)
    assert params[:6] == [
        "tablo",
        "basliklar",
        "get_filtre_dict",
        "set_filtre_dict",
        "yenile_cb",
        "deger_listesi_cb",
    ]
    assert "haric_kolonlar" in sig.parameters
    assert "sag_tik_filtre" in sig.parameters


def test_rapor_modulleri_import():
    """DOC5 rapor UI modülleri kırılmadan yüklenir."""
    import cari_ekstre_ui  # noqa: F401
    import cari_usd_rapor_ui  # noqa: F401
    import doviz_kur_ui  # noqa: F401
    import doviz_rapor_ui  # noqa: F401
    import fon_ui  # noqa: F401
    import gider_rapor_ui  # noqa: F401
    import kk_ekstre_ui  # noqa: F401
    import satin_alma_rapor_ui  # noqa: F401
    import stok_rapor_ui  # noqa: F401
    from satin_alma_rapor_ui import RaporEkrani

    assert hasattr(RaporEkrani, "_filtre_bagla")
    assert hasattr(stok_rapor_ui, "_tablo_filtreli_doldur")
    assert callable(treeview_filtre_bagla)


def test_app_rapor_tablo_filtre_imza():
    """app.py gömülü rapor yardımcısı DOC5 haric_kolonlar / ham doldur içerir (canlı DB yok)."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[1].joinpath("app.py").read_text(encoding="utf-8")
    assert "def _rapor_tablo(" in src
    assert "haric_kolonlar" in src
    assert "def _rapor_tablo_ham_doldur(" in src
    assert "def _treeview_filtre_bagla_hizli(" in src
    assert 'haric_kolonlar=("bakiye",)' in src


# ---------------------------------------------------------------------------
# Operatörlü kolon filtresi (geriye uyumlu)
# ---------------------------------------------------------------------------

from datetime import date  # noqa: E402

from liste_filtre_ui import (  # noqa: E402
    filtre_ozet_aciklama,
    kolon_tipi_tahmin,
    operator_filtre_eslesir,
    operator_filtre_gecerli_mu,
    operator_filtre_olustur,
    sayi_oku_tr,
    tarih_oku_tr,
)


def _op(op, deger="", deger2="", tip="metin"):
    return operator_filtre_olustur(op, deger, deger2, tip)


def test_imza_operatorlu_geriye_uyumlu():
    sig = inspect.signature(treeview_filtre_bagla)
    params = list(sig.parameters)
    assert params[:6] == [
        "tablo", "basliklar", "get_filtre_dict", "set_filtre_dict", "yenile_cb", "deger_listesi_cb",
    ]
    assert sig.parameters["operatorlu"].default is False
    assert sig.parameters["operatorlu"].kind is inspect.Parameter.KEYWORD_ONLY


def test_legacy_set_filtre_degismedi():
    kolonlar = ("a", "b")
    assert satir_kolon_filtre_uygun(("x", "y"), kolonlar, {"a": {"x"}, "b": {"y"}})
    assert not satir_kolon_filtre_uygun(("x", "y"), kolonlar, {"a": {"x"}, "b": {"z"}})
    # boş küme = hiçbir değer seçili değil
    assert not satir_kolon_filtre_uygun(("x", "y"), kolonlar, {"a": set()})
    # None hücre → "" ile eşleşir (eski davranış)
    assert satir_kolon_filtre_uygun((None, "y"), kolonlar, {"a": {""}})


def test_metin_operatorleri_turkce_normalize():
    assert operator_filtre_eslesir("İstanbul Şubesi", _op("baslar", "istanbul"))
    assert operator_filtre_eslesir("İstanbul Şubesi", _op("biter", "SUBESI"))
    assert operator_filtre_eslesir("Alınan Havale", _op("icerir", "ALINAN"))
    assert not operator_filtre_eslesir("Alınan Havale", _op("icermez", "havale"))
    assert operator_filtre_eslesir("Alınan Havale", _op("icermez", "virman"))
    assert operator_filtre_eslesir("ISPARTA", _op("esit", "ısparta"))
    assert operator_filtre_eslesir("ISPARTA", _op("esit_degil", "izmir"))
    assert not operator_filtre_eslesir("ISPARTA", _op("esit_degil", "ısparta"))


def test_bos_ve_bos_degil_sifir_bos_degildir():
    assert operator_filtre_eslesir(None, _op("bos"))
    assert operator_filtre_eslesir("", _op("bos"))
    assert operator_filtre_eslesir("—", _op("bos"))
    assert not operator_filtre_eslesir("0", _op("bos"))
    assert not operator_filtre_eslesir("0,00 TL", _op("bos", tip="sayi"))
    assert not operator_filtre_eslesir(0, _op("bos", tip="sayi"))
    assert operator_filtre_eslesir(0, _op("bos_degil", tip="sayi"))
    assert operator_filtre_eslesir("abc", _op("bos_degil"))


def test_sayi_oku_tr():
    assert sayi_oku_tr("1.250,75") == Decimal("1250.75")
    assert sayi_oku_tr("-1.250,75 TL") == Decimal("-1250.75")
    assert sayi_oku_tr("1250.75") == Decimal("1250.75")
    assert sayi_oku_tr("1.250") == Decimal("1250")
    assert sayi_oku_tr("0") == Decimal("0")
    assert sayi_oku_tr("0,00 TL") == Decimal("0.00")
    assert sayi_oku_tr(0) == Decimal("0")
    assert sayi_oku_tr("") is None
    assert sayi_oku_tr(None) is None
    assert sayi_oku_tr("—") is None
    assert sayi_oku_tr("abc") is None


def test_sayi_operatorleri():
    f = lambda op, d, d2="": _op(op, d, d2, "sayi")  # noqa: E731
    assert operator_filtre_eslesir("1.250,00 TL", f("buyuk", "1000"))
    assert operator_filtre_eslesir("1.250,00 TL", f("buyuk_esit", "1.250,00"))
    assert not operator_filtre_eslesir("1.250,00 TL", f("kucuk", "1250"))
    assert operator_filtre_eslesir("-50,00 TL", f("kucuk", "0"))
    assert operator_filtre_eslesir("500", f("arasinda", "100", "1.000"))
    assert operator_filtre_eslesir("500", f("arasinda", "1000", "100"))  # ters sıra
    assert not operator_filtre_eslesir("5.000", f("arasinda", "100", "1000"))
    # 0 NULL gibi davranmaz
    assert operator_filtre_eslesir("0,00 TL", f("esit", "0"))
    assert operator_filtre_eslesir("0", f("kucuk_esit", "0"))
    assert not operator_filtre_eslesir("0", f("buyuk", "0"))
    # boş hücre sayısal karşılaştırmaya girmez; eşit değil'e girer
    assert not operator_filtre_eslesir("", f("kucuk", "10"))
    assert operator_filtre_eslesir("", f("esit_degil", "10"))
    # sayı kolonunda metin operatörü ekran metnine uygulanır
    assert operator_filtre_eslesir("1.250,00 TL", f("baslar", "1.25"))


def test_tarih_operatorleri():
    f = lambda op, d, d2="": _op(op, d, d2, "tarih")  # noqa: E731
    assert tarih_oku_tr("05.03.2026") == date(2026, 3, 5)
    assert tarih_oku_tr(date(2026, 3, 5)) == date(2026, 3, 5)
    assert tarih_oku_tr("—") is None
    assert operator_filtre_eslesir("05.03.2026", f("esit", "05.03.2026"))
    assert operator_filtre_eslesir("05.03.2026", f("buyuk", "01.03.2026"))
    assert operator_filtre_eslesir("05.03.2026", f("kucuk_esit", "05.03.2026"))
    assert not operator_filtre_eslesir("05.03.2026", f("kucuk", "05.03.2026"))
    assert operator_filtre_eslesir("05.03.2026", f("arasinda", "01.03.2026", "31.03.2026"))
    assert not operator_filtre_eslesir("05.04.2026", f("arasinda", "01.03.2026", "31.03.2026"))
    assert operator_filtre_eslesir("—", f("bos", ""))


def test_satir_kolon_filtre_operator_ve_legacy_karisik():
    kolonlar = ("tarih", "tur", "giris")
    satir = ("05.03.2026", "Alınan Havale", "1.250,00 TL")
    filtre = {
        "tur": _op("icerir", "havale"),
        "giris": _op("buyuk", "1000", tip="sayi"),
        "tarih": {"05.03.2026", "06.03.2026"},  # legacy set aynı sözlükte
    }
    assert satir_kolon_filtre_uygun(satir, kolonlar, filtre)
    filtre["giris"] = _op("buyuk", "2000", tip="sayi")
    assert not satir_kolon_filtre_uygun(satir, kolonlar, filtre)
    # operatör filtresi olmayan dict (op yok) legacy gibi: değer in sözlük anahtarları
    assert satir_kolon_filtre_uygun(satir, kolonlar, {"tur": {"Alınan Havale": 1}})


def test_kolon_tipi_tahmin_ve_gecerlilik():
    assert kolon_tipi_tahmin(["01.01.2026", "02.01.2026", ""]) == "tarih"
    assert kolon_tipi_tahmin(["1.250,00 TL", "0,00 TL", "-5,00 TL"]) == "sayi"
    assert kolon_tipi_tahmin(["Havale", "1.250,00"]) == "metin"
    assert kolon_tipi_tahmin([]) == "metin"
    assert operator_filtre_gecerli_mu(_op("bos", tip="sayi"))[0]
    assert not operator_filtre_gecerli_mu(_op("buyuk", "abc", tip="sayi"))[0]
    assert not operator_filtre_gecerli_mu(_op("arasinda", "1", "", tip="sayi"))[0]
    assert operator_filtre_gecerli_mu(_op("arasinda", "1", "2", tip="sayi"))[0]
    assert not operator_filtre_gecerli_mu(_op("icerir", "", tip="metin"))[0]
    assert operator_filtre_gecerli_mu(_op("esit", "", tip="metin"))[0]


def test_filtre_ozet_aciklama():
    metin = filtre_ozet_aciklama(
        {"tur": _op("icerir", "havale"), "giris": {"1", "2"}, "bakiye": _op("bos", tip="sayi")},
        {"tur": "Hareket", "giris": "Giriş", "bakiye": "Bakiye"},
    )
    assert "Hareket: İçerir «havale»" in metin
    assert "Giriş: 2 değer seçili" in metin
    assert "Bakiye: Boş" in metin
    assert filtre_ozet_aciklama({}) == ""


def test_kayitli_gorunum_operator_filtre_korunur():
    from liste_filtre_ui import _filtre_set_geri

    f = {"tur": _op("icerir", "havale"), "a": ["x", "y"]}
    geri = _filtre_set_geri(f)
    assert geri["tur"]["op"] == "icerir"
    assert geri["a"] == {"x", "y"}


def test_tk_filtre_baglama_operatorlu():
    import tkinter as tk
    from tkinter import ttk

    import pytest

    try:
        kok = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk ekranı yok")
    try:
        kok.withdraw()
        tablo = ttk.Treeview(kok, columns=("a", "b"), show="headings")
        ham = [("Havale", "100,00 TL"), ("Virman", "0,00 TL"), ("Havale iade", "-5,00 TL")]
        sayac = []
        filtre = {}
        api = treeview_filtre_bagla(
            tablo,
            {"a": "Tür", "b": "Tutar"},
            lambda: filtre,
            None,
            lambda: sayac.append(1),
            lambda: ham,
            kolonlar=("a", "b"),
            operatorlu=True,
        )
        assert "kosul_uygula" in api
        api["kosul_uygula"]("a", _op("baslar", "havale"))
        assert filtre["a"]["op"] == "baslar" and sayac
        gorunen = [r for r in ham if satir_kolon_filtre_uygun(r, ("a", "b"), filtre)]
        assert [r[0] for r in gorunen] == ["Havale", "Havale iade"]
        api["guncelle_basliklar"]()
        assert "▼" in tablo.heading("a", "text")
        api["temizle_hepsi"]()
        assert not filtre
    finally:
        kok.destroy()
