"""Mevduat / KMH hesap ekstresi servisi + banka_hareket_araclar_ui Excel yardımcıları (DB yok)."""

from datetime import date
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from database.banka_hesap_ekstre_service import (
    dosya_kok,
    excel_kaydet,
    rapor_hesapla,
)

HESAP = {
    "id": 7,
    "hesap_adi": "Enpara Vadesiz TL",
    "banka_adi": "Enpara",
    "alt_hesap_turu": "MEVDUAT",
    "para_birimi": "TRY",
    "iban": "TR00 0000",
    "acilis_bakiyesi": Decimal("1000.00"),
}


def _h(id_, tarih, tur, giris=0, cikis=0, belge="B", cari="", aciklama=""):
    return {
        "id": id_,
        "tarih": tarih,
        "hareket_turu": tur,
        "belge_no": belge,
        "cari": cari,
        "giris": Decimal(str(giris)),
        "cikis": Decimal(str(cikis)),
        "aciklama": aciklama,
    }


HAREKETLER = [
    # dönem öncesi
    _h(1, date(2025, 12, 20), "ALINAN HAVALE", giris=500),
    _h(2, date(2025, 12, 31), "GÖNDERİLEN HAVALE", cikis=200),
    # dönem içi (sıra karışık verilir)
    _h(5, date(2026, 1, 20), "BANKADAN NAKİT ÇEKİLEN", cikis=100.50, belge="BNC-1"),
    _h(3, date(2026, 1, 1), "ALINAN HAVALE", giris=1000, belge="AHV-1", cari="C1 - Ali"),
    _h(4, date(2026, 1, 31), "ALINAN HAVALE", giris=0.01, belge="AHV-2"),
    # dönem sonrası
    _h(6, date(2026, 2, 1), "ALINAN HAVALE", giris=999),
]


def test_acilis_donem_kapanis():
    r = rapor_hesapla(HESAP, HAREKETLER, date(2026, 1, 1), date(2026, 1, 31))
    # açılış = 1000 + 500 - 200
    assert r["acilis"] == Decimal("1300.00")
    assert r["toplam_giris"] == Decimal("1000.01")
    assert r["toplam_cikis"] == Decimal("100.50")
    assert r["kapanis"] == r["acilis"] + r["toplam_giris"] - r["toplam_cikis"]
    assert r["kapanis"] == Decimal("2199.51")
    assert r["hareket_sayisi"] == 3
    # tarih + id sırası; sınır günleri dahil
    assert [h["id"] for h in r["hareketler"]] == [3, 5, 4]
    assert [h["tarih"] for h in r["hareketler"]] == sorted(h["tarih"] for h in r["hareketler"])
    # yürüyen bakiye son satır = kapanış
    assert r["hareketler"][-1]["bakiye"] == r["kapanis"]


def test_bos_donem_acilis_kapanis_esit():
    r = rapor_hesapla(HESAP, HAREKETLER, date(2026, 3, 1), date(2026, 3, 31))
    # dönem öncesi tüm hareketler (şubat dahil) açılışa girer
    assert r["hareketler"] == []
    assert r["toplam_giris"] == Decimal("0.00")
    assert r["kapanis"] == r["acilis"]
    assert r["acilis"] == Decimal("1000") + 500 - 200 + 1000 + Decimal("0.01") - Decimal("100.50") + 999


def test_sifir_acilis_ve_sifir_tutar_korunur():
    hesap = dict(HESAP, acilis_bakiyesi=Decimal("0"))
    r = rapor_hesapla(hesap, [_h(1, date(2026, 1, 5), "ALINAN HAVALE", giris=0)], date(2026, 1, 1), date(2026, 1, 31))
    assert r["acilis"] == Decimal("0.00")
    assert r["kapanis"] == Decimal("0.00")
    assert r["hareket_sayisi"] == 1
    assert r["hareketler"][0]["giris"] == Decimal("0.00")


def test_tarih_kontrol():
    with pytest.raises(ValueError):
        rapor_hesapla(HESAP, [], date(2026, 2, 1), date(2026, 1, 1))
    with pytest.raises(ValueError):
        rapor_hesapla(HESAP, [], None, date(2026, 1, 1))


def test_kmh_eksi_bakiye():
    hesap = dict(HESAP, alt_hesap_turu="KMH", acilis_bakiyesi=Decimal("-500"))
    r = rapor_hesapla(hesap, [_h(1, date(2026, 1, 3), "GÖNDERİLEN HAVALE", cikis=250)], date(2026, 1, 1), date(2026, 1, 31))
    assert r["acilis"] == Decimal("-500.00")
    assert r["kapanis"] == Decimal("-750.00")
    assert r["hesap_turu_etiket"] == "KMH"


def test_filtreli_etiket_ve_dosya_adi():
    r = rapor_hesapla(HESAP, HAREKETLER, date(2026, 1, 1), date(2026, 1, 31), filtre_aciklamasi="Tür: İçerir «havale»")
    assert r["filtreli"] is True
    assert r["dosya_kok"].endswith("_FILTRELI")
    r2 = rapor_hesapla(HESAP, HAREKETLER, date(2026, 1, 1), date(2026, 1, 31))
    assert r2["filtreli"] is False
    assert "FILTRELI" not in r2["dosya_kok"]
    assert dosya_kok("A/B c", date(2026, 1, 1), date(2026, 1, 31)).startswith("Hesap_Ekstresi_A_B_c_20260101_20260131")


def test_excel_kaydet_gercek_xlsx(tmp_path):
    r = rapor_hesapla(HESAP, HAREKETLER, date(2026, 1, 1), date(2026, 1, 31))
    yol = excel_kaydet(r, tmp_path / "ekstre.xlsx")
    assert yol.exists()
    ws = load_workbook(yol).active
    satirlar = list(ws.iter_rows(values_only=True))
    baslik_idx = next(i for i, s in enumerate(satirlar) if s and s[0] == "Tarih")
    veri = satirlar[baslik_idx + 1:]
    # açılış + 3 hareket + kapanış
    assert len(veri) == 5
    ilk_hareket = veri[1]
    assert isinstance(ilk_hareket[0], (date,)) or hasattr(ilk_hareket[0], "year")  # tarih hücresi
    assert ilk_hareket[4] == 1000 and isinstance(ilk_hareket[4], (int, float))
    assert veri[-1][6] == pytest.approx(2199.51)
    # özet blokları sayısal
    ozet = {s[0]: s[1] for s in satirlar[:baslik_idx] if s and s[0]}
    assert ozet["Açılış bakiyesi"] == pytest.approx(1300.0)
    assert ozet["Kapanış bakiyesi"] == pytest.approx(2199.51)


def test_excel_kaydet_filtreli_basligi(tmp_path):
    r = rapor_hesapla(HESAP, HAREKETLER, date(2026, 1, 1), date(2026, 1, 31), filtre_aciklamasi="x")
    ws = load_workbook(excel_kaydet(r, tmp_path / "f.xlsx")).active
    assert "FİLTRELİ LİSTE" in str(ws["A1"].value)


def test_excel_e_gonder_bos_sonuc_basliklari_yazar(tmp_path):
    from banka_hareket_araclar_ui import excel_e_gonder

    yol = excel_e_gonder(
        None,
        "Boş Liste",
        [("Hesap", "X")],
        [("Tarih", "tarih"), ("Giriş", "sayi"), "Açıklama"],
        [],
        yol=tmp_path / "bos.xlsx",
        sessiz=True,
    )
    assert yol is not None and yol.exists()
    ws = load_workbook(yol).active
    satirlar = list(ws.iter_rows(values_only=True))
    assert ("Tarih", "Giriş", "Açıklama") in [tuple(s) for s in satirlar]
    assert ws["A1"].value == "Boş Liste"


def test_excel_e_gonder_sayi_ve_tarih_hucreleri(tmp_path):
    from banka_hareket_araclar_ui import excel_e_gonder

    yol = excel_e_gonder(
        None,
        "Hareketler",
        None,
        [("Tarih", "tarih"), ("Tür", "metin"), ("Tutar", "sayi")],
        [
            ("05.03.2026", "Havale", "1.250,75 TL"),
            (date(2026, 3, 6), "Sıfır", Decimal("0")),
            ("—", "Boş", ""),
        ],
        yol=tmp_path / "h.xlsx",
        sessiz=True,
    )
    ws = load_workbook(yol).active
    satirlar = list(ws.iter_rows(values_only=True))
    bas = next(i for i, s in enumerate(satirlar) if s[0] == "Tarih")
    v1, v2, v3 = satirlar[bas + 1: bas + 4]
    assert v1[0].date() == date(2026, 3, 5) if hasattr(v1[0], "date") else v1[0] == date(2026, 3, 5)
    assert v1[2] == pytest.approx(1250.75)
    assert v2[2] == 0.0 and v2[2] is not None  # 0 boş değildir
    assert v3[0] is None and v3[2] is None


def test_hareket_tablosuna_filtre_bagla_excel_filtreli(tmp_path):
    import tkinter as tk
    from tkinter import ttk

    from banka_hareket_araclar_ui import hareket_tablosuna_filtre_bagla
    from liste_filtre_ui import operator_filtre_olustur

    try:
        kok = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk ekranı yok")
    try:
        kok.withdraw()
        tablo = ttk.Treeview(kok, columns=("tarih", "tur", "giris"), show="headings")
        ham = [
            {"values": ("01.01.2026", "Alınan Havale", "100,00 TL"), "raw": (date(2026, 1, 1), "Alınan Havale", Decimal("100"))},
            {"values": ("02.01.2026", "Gönderilen Havale", ""), "raw": (date(2026, 1, 2), "Gönderilen Havale", Decimal("0"))},
            {"values": ("03.01.2026", "Virman", "5,00 TL"), "raw": (date(2026, 1, 3), "Virman", Decimal("5"))},
        ]
        ctrl = hareket_tablosuna_filtre_bagla(
            kok, tablo,
            {"tarih": "Tarih", "tur": "Tür", "giris": "Giriş"},
            lambda: ham, lambda: None,
            kolon_tipleri={"tarih": "tarih", "giris": "sayi"},
        )
        sutunlar = (("Tarih", "tarih"), ("Tür", "metin"), ("Giriş", "sayi"))
        # filtre yok → tüm satırlar
        yol1 = ctrl["excel_gonder"]("L", sutunlar, yol=tmp_path / "tum.xlsx", sessiz=True)
        ws = load_workbook(yol1).active
        assert "FİLTRELİ" not in str(ws["A1"].value)
        # operatör filtresi
        ctrl["api"]["kosul_uygula"]("tur", operator_filtre_olustur("icerir", "havale"))
        assert len(ctrl["filtrele"](ham)) == 2
        yol2 = ctrl["excel_gonder"]("L", sutunlar, yol=tmp_path / "f.xlsx", sessiz=True)
        ws2 = load_workbook(yol2).active
        assert "FİLTRELİ LİSTE" in str(ws2["A1"].value)
        satirlar = list(ws2.iter_rows(values_only=True))
        bas = next(i for i, s in enumerate(satirlar) if s[0] == "Tarih")
        veri = [s for s in satirlar[bas + 1:] if s[0] is not None]
        assert len(veri) == 2
        assert veri[1][2] == 0.0  # sıfır tutar korunur
        # Filtreleri Temizle
        ctrl["temizle_hepsi"]()
        assert ctrl["aktif_adet"]() == 0
        assert len(ctrl["filtrele"](ham)) == 3
        # filtre sonucu boş olsa da başlıklar yazılır
        ctrl["api"]["kosul_uygula"]("tur", operator_filtre_olustur("esit", "yok"))
        yol3 = ctrl["excel_gonder"]("L", sutunlar, yol=tmp_path / "bos.xlsx", sessiz=True)
        satirlar3 = list(load_workbook(yol3).active.iter_rows(values_only=True))
        assert ("Tarih", "Tür", "Giriş") in [tuple(s) for s in satirlar3]
    finally:
        kok.destroy()


def test_finans_ui_mevduat_hareket_yardimcilari_tk(tmp_path):
    """MevduatIslemleriDialog yardımcıları: ham satır → filtre → çizim → Excel (DB yok)."""
    import tkinter as tk
    from tkinter import ttk

    import finans_ui

    try:
        kok = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk ekranı yok")
    try:
        kok.withdraw()
        dlg = tk.Toplevel(kok)
        dlg.tablo = ttk.Treeview(
            dlg, columns=tuple(finans_ui._MEV_BASLIK), show="headings"
        )
        dlg.tablo.pack()
        dlg.ozet = ttk.Label(dlg)
        dlg.ozet.pack()
        finans_ui._mevduat_hareket_araclari_kur(dlg, lambda: None, "Mevduat", "MEVDUAT")
        har = [
            {"id": 2, "tarih": date(2026, 1, 2), "hareket_turu": "GÖNDERİLEN HAVALE", "belge_no": "G1",
             "cari": "", "giris": Decimal("0"), "cikis": Decimal("40"), "bakiye": Decimal("60"), "aciklama": "a"},
            {"id": 1, "tarih": date(2026, 1, 1), "hareket_turu": "ALINAN HAVALE", "belge_no": "A1",
             "cari": "C - X", "giris": Decimal("100"), "cikis": Decimal("0"), "bakiye": Decimal("100"), "aciklama": "b"},
        ]
        dlg._hareket_ham = [finans_ui._mevduat_ham_satir(h) for h in har]
        finans_ui._mevduat_hareket_tabloyu_ciz(dlg)
        assert len(dlg.tablo.get_children()) == 2
        # operatör: Giriş > 0 (sayı) → yalnız alınan havale
        from liste_filtre_ui import operator_filtre_olustur

        dlg._hareket_ctrl["api"]["kosul_uygula"](
            "giris", operator_filtre_olustur("buyuk", "0", tip="sayi")
        )
        assert len(dlg.tablo.get_children()) == 1
        assert "Gösterilen: 1 / 2" in dlg.ozet.cget("text")
        yol = dlg._hareket_ctrl["excel_gonder"](
            "Hareketler", finans_ui._MEV_EXCEL_SUTUN, yol=tmp_path / "m.xlsx", sessiz=True
        )
        ws = load_workbook(yol).active
        assert "FİLTRELİ LİSTE" in str(ws["A1"].value)
        satirlar = list(ws.iter_rows(values_only=True))
        bas = next(i for i, s in enumerate(satirlar) if s[0] == "Tarih")
        veri = [s for s in satirlar[bas + 1:] if s[0] is not None]
        assert len(veri) == 1 and veri[0][2] == "A1" and veri[0][4] == 100
        dlg._hareket_ctrl["temizle_hepsi"]()
        assert len(dlg.tablo.get_children()) == 2
    finally:
        kok.destroy()
