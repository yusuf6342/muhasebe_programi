"""Birim değişiminde miktar, fiyat ve ticari satır tutarı korunur.

Çalıştırma: .venv\\Scripts\\python.exe -m pytest tests/test_birim_esdeger_koruma.py -q
"""

from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.stok_service import BirimDonusumHatasi
from fatura_satir_birim_service import alis_satir_birim_degistir, birim_degistir, satir_hesap_ozeti


def _stok(ana, birimler):
    return SimpleNamespace(
        stok_kodu="T001",
        birim=ana,
        birimler=[SimpleNamespace(**b) for b in birimler],
        fiyatlar=[],
    )


def _satir(miktar, birim, fiyat, **ek):
    veri = {
        "urun_kodu": "T001",
        "miktar": str(miktar),
        "birim": birim,
        "birim_satis_fiyati": str(fiyat),
        "birim_fiyat": str(fiyat),
        "iskonto_orani": "0",
        "iskonto_orani_2": "0",
        "iskonto_orani_3": "0",
        "kdv_orani": "0",
        "manuel_fiyat": True,
        "fiyat_elle": True,
        "fiyat_kaynagi": "Elle girilen fiyat",
    }
    veri.update(ek)
    return veri


class BirimEsdegerKorumaTest(unittest.TestCase):
    def _ile(self, stok):
        return patch("fatura_satir_birim_service._stok_yukle", return_value=stok)

    def test_adet_metre_gidis_donus_toplam_korunur(self):
        # Test kartı: 1 Metre = 1/3,66 Adet → 1 Adet = 3,66 Metre
        stok = _stok("Adet", [{
            "birim_adi": "Metre",
            "carpan": Decimal("1") / Decimal("3.66"),
            "aktif": True,
            "fiyat_modu": "manuel",
        }])
        satir = _satir("10", "Adet", "411.77")
        with self._ile(stok):
            metre = birim_degistir(satir, "Metre")
            self.assertEqual(Decimal(metre["miktar"]), Decimal("36.600000"))
            self.assertEqual(
                Decimal(metre["birim_satis_fiyati"]),
                Decimal("411.77") / Decimal("3.66"),
            )
            self.assertEqual(satir_hesap_ozeti(metre, kdv_dahil=False)["brut"].quantize(Decimal("0.01")), Decimal("4117.70"))
            self.assertTrue(metre["manuel_fiyat"])
            self.assertEqual(metre["fiyat_kaynagi"], "Elle girilen fiyat")
            geri = birim_degistir(metre, "Adet")
            self.assertEqual(Decimal(geri["miktar"]), Decimal("10.000000"))
            self.assertEqual(Decimal(geri["birim_satis_fiyati"]).quantize(Decimal("0.0001")), Decimal("411.7700"))
            self.assertEqual(satir_hesap_ozeti(geri, kdv_dahil=False)["brut"].quantize(Decimal("0.01")), Decimal("4117.70"))
            bir = birim_degistir(_satir("1", "Adet", "411.77"), "Metre")
            self.assertEqual(Decimal(bir["miktar"]), Decimal("3.660000"))
            self.assertEqual(satir_hesap_ozeti(bir, kdv_dahil=False)["brut"].quantize(Decimal("0.01")), Decimal("411.77"))

    def test_koli_ve_kilogram_gram(self):
        koli = _stok("Adet", [{
            "birim_adi": "Koli", "carpan": Decimal("20"), "aktif": True, "fiyat_modu": "manuel",
        }])
        with self._ile(koli):
            adet = birim_degistir(_satir("2", "Koli", "750"), "Adet")
            self.assertEqual(Decimal(adet["miktar"]), Decimal("40.000000"))
            self.assertEqual(Decimal(adet["birim_satis_fiyati"]), Decimal("37.50"))
            self.assertEqual(satir_hesap_ozeti(adet, kdv_dahil=False)["brut"], Decimal("1500.00"))
        gram = _stok("Kg", [{
            "birim_adi": "Gram", "carpan": Decimal("0.001"), "aktif": True, "fiyat_modu": "manuel",
        }])
        with self._ile(gram):
            g = birim_degistir(_satir("5", "Kg", "100"), "Gram")
            self.assertEqual(Decimal(g["miktar"]), Decimal("5000.000000"))
            self.assertEqual(Decimal(g["birim_satis_fiyati"]), Decimal("0.10"))
            self.assertEqual(satir_hesap_ozeti(g, kdv_dahil=False)["brut"], Decimal("500.00"))

    def test_eksik_katsayi_donusumu_durdurur(self):
        stok = _stok("Adet", [])
        with self._ile(stok):
            with self.assertRaises(BirimDonusumHatasi):
                birim_degistir(_satir("10", "Adet", "411.77"), "Metre")

    def test_alis_satiri_kaynak_ve_iskonto_korunur(self):
        stok = _stok("Adet", [{
            "birim_adi": "Metre",
            "carpan": Decimal("1") / Decimal("3.66"),
            "aktif": True,
            "fiyat_modu": "manuel",
        }])
        satir = {
            "urun_kodu": "T001",
            "miktar": Decimal("10"),
            "birim": "Adet",
            "birim_fiyat": Decimal("411.77"),
            "birim_alis_fiyati": Decimal("411.77"),
            "iskonto_orani": Decimal("5"),
            "kdv_orani": Decimal("20"),
            "fiyat_elle": True,
            "fiyat_kaynagi": "Elle girilen fiyat",
        }
        with self._ile(stok):
            yeni = alis_satir_birim_degistir(satir, "Metre")
        self.assertEqual(yeni["miktar"], Decimal("36.600000"))
        self.assertEqual(yeni["birim"], "Metre")
        self.assertTrue(yeni["fiyat_elle"])
        self.assertEqual(yeni["fiyat_kaynagi"], "Elle girilen fiyat")
        self.assertEqual(yeni["iskonto_orani"], Decimal("5"))
        self.assertEqual(yeni["kdv_orani"], Decimal("20"))
        tutar = (Decimal(yeni["miktar"]) * Decimal(yeni["birim_fiyat"])).quantize(Decimal("0.01"))
        self.assertEqual(tutar, Decimal("4117.70"))
        # Kayıt yeniden açılmış gibi aynı değerlerle geri dönüş
        with self._ile(stok):
            geri = alis_satir_birim_degistir(yeni, "Adet")
        self.assertEqual(geri["miktar"], Decimal("10.000000"))
        self.assertEqual(Decimal(geri["birim_fiyat"]).quantize(Decimal("0.0001")), Decimal("411.7700"))

    def test_zincir_koli_paket_adet_ayni_sonuc(self):
        stok = _stok("Adet", [
            {"birim_adi": "Paket", "carpan": Decimal("20"), "aktif": True, "fiyat_modu": "manuel"},
            {"birim_adi": "Koli", "carpan": Decimal("40"), "aktif": True, "fiyat_modu": "manuel"},
        ])
        with self._ile(stok):
            dogrudan = birim_degistir(_satir("2", "Koli", "750"), "Adet")
            paket = birim_degistir(_satir("2", "Koli", "750"), "Paket")
            zincir = birim_degistir(paket, "Adet")
        self.assertEqual(Decimal(dogrudan["miktar"]), Decimal(zincir["miktar"]))
        self.assertEqual(
            satir_hesap_ozeti(dogrudan, kdv_dahil=False)["brut"].quantize(Decimal("0.01")),
            Decimal("1500.00"),
        )
        self.assertEqual(
            satir_hesap_ozeti(zincir, kdv_dahil=False)["brut"].quantize(Decimal("0.01")),
            Decimal("1500.00"),
        )

    def test_aktarim_kaynak_birim_ve_fiyat_korunur(self):
        from types import SimpleNamespace
        from fatura_belge_aktarim.draft_service import aktarim_satir_miktar_fiyat

        stok = _stok("Adet", [{
            "birim_adi": "Metre",
            "carpan": Decimal("1") / Decimal("3.66"),
            "aktif": True,
        }])
        satir = SimpleNamespace(
            sira=1, miktar=Decimal("36.60"), birim="MTR", birim_fiyat=Decimal("112.50546448"),
            birim_carpan=Decimal("1"), match_status="eslesti",
        )
        miktar, birim, fiyat = aktarim_satir_miktar_fiyat(satir, stok)
        self.assertEqual(birim, "Metre")
        self.assertEqual(miktar, Decimal("36.60"))
        self.assertEqual(fiyat, Decimal("112.50546448"))
        self.assertEqual((miktar * fiyat).quantize(Decimal("0.01")), Decimal("4117.70"))
        celiski = SimpleNamespace(
            sira=1, miktar=Decimal("2"), birim="Koli", birim_fiyat=Decimal("750"),
            birim_carpan=Decimal("10"), match_status="eslesti",
        )
        koli = _stok("Adet", [{"birim_adi": "Koli", "carpan": Decimal("20"), "aktif": True}])
        with self.assertRaises(ValueError):
            aktarim_satir_miktar_fiyat(celiski, koli)


class BirimKayitYenidenAcTest(unittest.TestCase):
    def setUp(self):
        from datetime import date
        from tests.stok_test_ortami import StokOrtami

        self.ortam = StokOrtami("birim_kayit")
        self.tarih = date(2026, 12, 17)
        self.metre_id = self.ortam.urun_ekle("B3362", "Test Baza", birim="Adet", kdv_orani=Decimal("0"))
        self.ikinci_id = self.ortam.urun_ekle("B2831", "Test Metre", birim="Metre", kdv_orani=Decimal("0"))
        from database.database import get_session
        from database.models.stok import StokBirim

        with get_session() as s:
            s.add(StokBirim(
                stok_id=self.metre_id,
                birim_adi="Metre",
                carpan=Decimal("1") / Decimal("3.66"),
                aktif=True,
            ))
            s.commit()

    def tearDown(self):
        self.ortam.kapat()

    def test_kaydet_kapat_yeniden_ac_toplam_korunur(self):
        from database.alis_faturasi_service import AlisFaturasiService
        from database.database import get_session
        from database.models.stok import StokHareketi
        from fatura_satir_birim_service import alis_satir_birim_degistir
        from sqlalchemy import select

        adet = {
            "urun_kodu": "B3362",
            "miktar": Decimal("10"),
            "birim": "Adet",
            "birim_fiyat": Decimal("411.77"),
            "birim_alis_fiyati": Decimal("411.77"),
            "iskonto_orani": Decimal("0"),
            "kdv_orani": Decimal("0"),
            "fiyat_elle": True,
            "fiyat_kaynagi": "Elle girilen fiyat",
        }
        metre = alis_satir_birim_degistir(adet, "Metre")
        self.assertEqual(
            (Decimal(str(metre["miktar"])) * Decimal(str(metre["birim_fiyat"]))).quantize(Decimal("0.01")),
            Decimal("4117.70"),
        )
        fatura = AlisFaturasiService.kaydet(
            {
                "fatura_tarihi": self.tarih,
                "vade_tarihi": self.tarih,
                "cari_id": self.ortam.ted_id,
                "depo": "ANA DEPO",
                "odeme_tutari": Decimal("0"),
            },
            [
                {
                    "urun_kodu": "B3362",
                    "urun_adi": "Test Baza",
                    "miktar": metre["miktar"],
                    "birim": metre["birim"],
                    "birim_fiyat": metre["birim_fiyat"],
                    "iskonto_orani": Decimal("0"),
                    "kdv_orani": Decimal("0"),
                },
                {
                    "urun_kodu": "B2831",
                    "urun_adi": "Test Metre",
                    "miktar": Decimal("60"),
                    "birim": "Metre",
                    "birim_fiyat": Decimal("60"),
                    "iskonto_orani": Decimal("0"),
                    "kdv_orani": Decimal("0"),
                },
            ],
        )
        yeniden = AlisFaturasiService.getir(fatura.id)
        satirlar = sorted(yeniden.satirlar, key=lambda s: s.id)
        ilk = next(s for s in satirlar if s.urun_kodu == "B3362")
        ikinci = next(s for s in satirlar if s.urun_kodu == "B2831")
        self.assertEqual(ilk.birim, "Metre")
        self.assertEqual(Decimal(str(ilk.tl_tutar)), Decimal("4117.70"))
        self.assertEqual(Decimal(str(ikinci.miktar)), Decimal("60"))
        self.assertEqual(Decimal(str(ikinci.birim_fiyat)), Decimal("60"))
        self.assertEqual(Decimal(str(ikinci.tl_tutar)), Decimal("3600.00"))
        self.assertEqual(Decimal(str(yeniden.tl_brut_toplam)), Decimal("7717.70"))
        with get_session() as s:
            hareket = s.scalar(
                select(StokHareketi).where(
                    StokHareketi.belge_no == yeniden.fatura_no,
                    StokHareketi.stok_id == self.metre_id,
                )
            )
        self.assertEqual(Decimal(str(hareket.miktar)).quantize(Decimal("0.0001")), Decimal("10.0000"))
        tekrar = AlisFaturasiService.getir(fatura.id)
        tekrar_ilk = next(s for s in tekrar.satirlar if s.urun_kodu == "B3362")
        self.assertEqual(tekrar_ilk.birim, ilk.birim)
        self.assertEqual(Decimal(str(tekrar_ilk.miktar)), Decimal(str(ilk.miktar)))
        self.assertEqual(Decimal(str(tekrar_ilk.birim_fiyat)), Decimal(str(ilk.birim_fiyat)))
        self.assertEqual(Decimal(str(tekrar.tl_brut_toplam)), Decimal("7717.70"))

    def test_secim_birim_degisince_fiyat_ters_cevrilir(self):
        from database.kalan_belge_service import secimden_fatura_satirlari

        satirlar = secimden_fatura_satirlari(
            [{
                "bu_belge_miktar": Decimal("2"),
                "kalan_miktar": Decimal("2"),
                "birim": "Koli",
                "hedef_birim": "Adet",
                "urun_kodu": "U001",
                "urun_adi": "Test Ürün",
                "birim_satis_fiyati": Decimal("750"),
                "iskonto_orani": Decimal("0"),
                "kdv_orani": Decimal("0"),
            }],
            kaynak="siparis",
        )
        self.assertEqual(len(satirlar), 1)
        self.assertEqual(satirlar[0]["birim"], "Adet")
        self.assertEqual(Decimal(str(satirlar[0]["miktar"])), Decimal("24"))
        self.assertEqual(Decimal(str(satirlar[0]["birim_satis_fiyati"])), Decimal("62.5"))
        self.assertEqual(
            (Decimal(str(satirlar[0]["miktar"])) * Decimal(str(satirlar[0]["birim_satis_fiyati"]))).quantize(Decimal("0.01")),
            Decimal("1500.00"),
        )


class BirimIliskiAnlamiTest(unittest.TestCase):
    def test_ifade_ters_iliskiyi_tam_cozer(self):
        from database.stok_service import StokService, birim_esitlik_metni, birim_temel_carpan_haritasi

        birimler = [{
            "birim_adi": "Metre",
            "carpan": "0.273224",
            "aktif": True,
            "ifade_kaynak": "Adet",
            "ifade_hedef": "Metre",
            "ifade_carpan": "3.66",
        }]
        harita = birim_temel_carpan_haritasi(birimler, "Adet")
        self.assertEqual(harita["Metre"], Decimal("1") / Decimal("3.66"))
        self.assertEqual(StokService.birim_carpani_bul(birimler, "Metre", "Adet"), Decimal("1") / Decimal("3.66"))
        self.assertEqual(birim_esitlik_metni(birimler[0], "Adet"), "1 Adet = 3.66 Metre")
        stok = _stok("Adet", birimler)
        with patch("fatura_satir_birim_service._stok_yukle", return_value=stok):
            adet = birim_degistir(_satir("1", "Metre", "112.362"), "Adet")
            self.assertEqual(Decimal(adet["miktar"]), Decimal("1") / Decimal("3.66"))
            self.assertEqual(Decimal(adet["birim_satis_fiyati"]), Decimal("112.362") * Decimal("3.66"))
            self.assertEqual(
                (Decimal(adet["miktar"]) * Decimal(adet["birim_satis_fiyati"])).quantize(Decimal("0.01")),
                Decimal("112.36"),
            )
            metre = birim_degistir(_satir("36.60", "Metre", "112.362"), "Adet")
            self.assertEqual(Decimal(metre["miktar"]), Decimal("10"))
            geri = birim_degistir(metre, "Metre")
            self.assertEqual(Decimal(geri["miktar"]), Decimal("36.60"))

    def test_zincir_metre_top_koli(self):
        from database.stok_service import birim_temel_carpan_haritasi

        birimler = [
            {
                "birim_adi": "Top", "aktif": True, "carpan": "50",
                "ifade_kaynak": "Top", "ifade_hedef": "Metre", "ifade_carpan": "50",
            },
            {
                "birim_adi": "Koli", "aktif": True, "carpan": "200",
                "ifade_kaynak": "Koli", "ifade_hedef": "Top", "ifade_carpan": "4",
            },
        ]
        harita = birim_temel_carpan_haritasi(birimler, "Metre")
        self.assertEqual(harita["Top"], Decimal("50"))
        self.assertEqual(harita["Koli"], Decimal("200"))
        stok = _stok("Metre", birimler)
        with patch("fatura_satir_birim_service._stok_yukle", return_value=stok):
            top = birim_degistir(_satir("2", "Top", "500"), "Metre")
            self.assertEqual(Decimal(top["miktar"]), Decimal("100"))
            koli = birim_degistir(_satir("1", "Koli", "2000"), "Metre")
            self.assertEqual(Decimal(koli["miktar"]), Decimal("200"))
            self.assertEqual(Decimal(koli["birim_satis_fiyati"]), Decimal("10"))
            self.assertEqual(
                (Decimal(koli["miktar"]) * Decimal(koli["birim_satis_fiyati"])).quantize(Decimal("0.01")),
                Decimal("2000.00"),
            )

    def test_kayit_iliskiyi_ve_kimligi_korur(self):
        from database.database import get_session
        from database.models.stok import StokBirim, StokKarti
        from database.stok_service import StokService
        from sqlalchemy import select
        from tests.stok_test_ortami import StokOrtami

        ortam = StokOrtami("birim_iliski")
        try:
            stok_id = ortam.urun_ekle("BREL1", "İlişki Test", birim="Adet", kdv_orani=Decimal("0"))
            paket = StokService.stok_birimleri_kaydet(
                stok_id,
                [{
                    "birim_adi": "Metre",
                    "carpan": "0.273224",
                    "referans_birim": "Adet",
                    "referans_carpan": "0.273224",
                    "ifade_kaynak": "Adet",
                    "ifade_hedef": "Metre",
                    "ifade_carpan": "3.66",
                    "fiyat_modu": "manuel",
                    "alis_fiyati": "411.24492",
                    "aktif": True,
                }],
                varsayilan_goruntuleme_birim="Adet",
                varsayilan_alis_birim="Metre",
                varsayilan_satis_birim="Adet",
                ana_birim="Adet",
            )
            ilk_id = paket["birimler"][0]["id"]
            self.assertEqual(paket["birimler"][0]["ifade_kaynak"], "Adet")
            self.assertEqual(paket["birimler"][0]["ifade_carpan"], "3.66")
            self.assertEqual(paket["varsayilan_alis_birim"], "Metre")
            self.assertEqual(paket["varsayilan_satis_birim"], "Adet")
            tekrar = StokService.stok_birimleri_kaydet(
                stok_id,
                paket["birimler"],
                varsayilan_goruntuleme_birim="Adet",
                varsayilan_alis_birim="Metre",
                varsayilan_satis_birim="Adet",
                ana_birim="Adet",
            )
            self.assertEqual(tekrar["birimler"][0]["id"], ilk_id)
            with get_session() as s:
                b = s.scalar(select(StokBirim).where(StokBirim.stok_id == stok_id))
                stok = s.get(StokKarti, stok_id)
                self.assertEqual(b.id, ilk_id)
                self.assertEqual(b.ifade_kaynak, "Adet")
                self.assertEqual(Decimal(str(b.ifade_carpan)), Decimal("3.66"))
                self.assertEqual(stok.birim, "Adet")
                self.assertEqual(
                    StokService.birim_carpani_kesin(stok, "Metre"),
                    Decimal("1") / Decimal("3.66"),
                )
        finally:
            ortam.kapat()


class BirimDonusturucuEkranTest(unittest.TestCase):
    def test_ekle_kaydet_varsayilan_pasif_vazgec(self):
        import tkinter as tk
        from database.database import get_session
        from database.models.stok import StokBirim
        from sqlalchemy import select
        from stok_ui import StokBirimlerDialog
        from tests.stok_test_ortami import StokOrtami

        ortam = StokOrtami("birim_ekran")
        root = None
        yama = patch.multiple(
            "stok_ui.messagebox",
            showinfo=lambda *a, **k: None,
            showwarning=lambda *a, **k: None,
            showerror=lambda *a, **k: None,
            askyesnocancel=lambda *a, **k: False,
        )
        yama.start()
        try:
            stok_id = ortam.urun_ekle("BEKR1", "Ekran Test", birim="Metre", kdv_orani=Decimal("0"))
            root = tk.Tk()
            root.withdraw()
            dlg = StokBirimlerDialog(
                root, "Metre", [], stok_id=stok_id, urun_kodu="BEKR1", urun_adi="Ekran Test"
            )
            dlg.birim.set("Top")
            dlg.carpan.insert(0, "50")
            dlg.hedef.set("Metre")
            dlg.ekle()
            dlg.birim.set("Koli")
            dlg.carpan.insert(0, "4")
            dlg.hedef.set("Top")
            dlg.ekle()
            self.assertEqual(len(dlg.tablo.get_children()), 2)
            esitlikler = [dlg.tablo.item(i, "values")[1] for i in dlg.tablo.get_children()]
            self.assertIn("1 Top = 50 Metre", esitlikler)
            self.assertIn("1 Koli = 4 Top", esitlikler)
            dlg.v_alis.set("Top")
            dlg.v_satis.set("Metre")
            dlg.v_goruntu.set("Koli")
            self.assertTrue(dlg.kaydet(kapat=False))
            self.assertEqual(dlg.v_alis.get(), "Top")
            self.assertEqual(dlg.v_satis.get(), "Metre")
            self.assertEqual(dlg.v_goruntu.get(), "Koli")
            dlg.v_goruntu.set("Metre")
            koli_iid = next(
                i for i in dlg.tablo.get_children() if dlg.tablo.item(i, "values")[0] == "Koli"
            )
            dlg.tablo.selection_set(koli_iid)
            dlg.pasife_al()
            self.assertTrue(dlg.kaydet(kapat=True))
            with get_session() as s:
                satirlar = list(s.scalars(select(StokBirim).where(StokBirim.stok_id == stok_id)))
            adlar = {b.birim_adi: b for b in satirlar}
            self.assertIn("Top", adlar)
            self.assertIn("Koli", adlar)
            self.assertEqual(adlar["Koli"].ifade_kaynak, "Koli")
            self.assertEqual(Decimal(str(adlar["Koli"].ifade_carpan)), Decimal("4"))
            self.assertFalse(adlar["Koli"].aktif)
            self.assertTrue(adlar["Top"].aktif)

            iptal = StokBirimlerDialog(root, "Metre", [], stok_id=stok_id)
            iptal.birim.set("Paket")
            iptal.carpan.insert(0, "10")
            iptal.hedef.set("Metre")
            iptal.ekle()
            iptal.result = None
            iptal.destroy()
            with get_session() as s:
                adlar2 = {
                    b.birim_adi
                    for b in s.scalars(select(StokBirim).where(StokBirim.stok_id == stok_id))
                }
            self.assertNotIn("Paket", adlar2)
        finally:
            yama.stop()
            if root is not None:
                root.destroy()
            ortam.kapat()

    def test_adet_metre_girisi_ters_anlamda_saklanir(self):
        import tkinter as tk
        from database.database import get_session
        from database.models.stok import StokBirim, StokKarti
        from sqlalchemy import select
        from stok_ui import StokBirimlerDialog
        from tests.stok_test_ortami import StokOrtami

        ortam = StokOrtami("birim_adet_metre")
        root = None
        yama = patch.multiple(
            "stok_ui.messagebox",
            showinfo=lambda *a, **k: None,
            showwarning=lambda *a, **k: None,
            showerror=lambda *a, **k: None,
        )
        yama.start()
        try:
            stok_id = ortam.urun_ekle("BADM1", "Baza Test", birim="Adet", kdv_orani=Decimal("0"))
            root = tk.Tk()
            root.withdraw()
            dlg = StokBirimlerDialog(root, "Adet", [], stok_id=stok_id, urun_kodu="BADM1", urun_adi="Baza Test")
            dlg.birim.set("Adet")
            dlg.carpan.insert(0, "3,66")
            dlg.hedef.set("Metre")
            dlg.ekle()
            self.assertEqual(dlg.tablo.item(dlg.tablo.get_children()[0], "values")[1], "1 Adet = 3.66 Metre")
            self.assertTrue(dlg.kaydet(kapat=True))
            with get_session() as s:
                b = s.scalar(select(StokBirim).where(StokBirim.stok_id == stok_id))
                stok = s.get(StokKarti, stok_id)
                self.assertEqual(b.birim_adi, "Metre")
                self.assertEqual(b.ifade_kaynak, "Adet")
                self.assertEqual(b.ifade_hedef, "Metre")
                self.assertEqual(Decimal(str(b.ifade_carpan)), Decimal("3.66"))
                from database.stok_service import StokService

                self.assertEqual(StokService.birim_carpani_kesin(stok, "Metre"), Decimal("1") / Decimal("3.66"))
        finally:
            yama.stop()
            if root is not None:
                root.destroy()
            ortam.kapat()
