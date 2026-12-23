"""Giriş net satış ayrıntısı — iade mahsubu kapananı. İzole SQLite; canlı D2 yok."""

from __future__ import annotations

import os
import tempfile
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select

from tests.stok_test_ortami import StokOrtami

import giris_paneli_ui as gp
from database import fatura_mahsup_service as fm
from database import giris_ozet_service as go
from database.database import get_session
from database.models.cari import CariKapatma, SatisHareketi
from database.models.finans import FinansHareketi, FinansHesabi
from database.satis_faturasi_service import SatisFaturasiService
from database.satis_iade_faturasi_service import SatisIadeFaturasiService

D = Decimal


def _satir(tutar, miktar="1"):
    return {
        "urun_kodu": "U001",
        "urun_adi": "Test Ürün",
        "miktar": D(str(miktar)),
        "birim": "Adet",
        "birim_fiyat": D(str(tutar)),
        "iskonto_orani": D("0"),
        "kdv_orani": D("0"),
    }


def _senkron(widget, is_fn, on_ok=None, on_err=None):
    try:
        sonuc = is_fn()
    except Exception as hata:  # noqa: BLE001
        if on_err:
            on_err(hata)
        return
    if on_ok:
        on_ok(sonuc)


class GirisIadeMahsupTest(unittest.TestCase):
    def setUp(self):
        self._ayar = tempfile.TemporaryDirectory(prefix="giris_iade_")
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        self.o = StokOrtami("giris_iade")
        go.onbellegi_temizle()
        self.gun = date.today()
        with get_session() as s:
            s.add(FinansHesabi(hesap_adi="ANA KASA", hesap_turu="KASA", aktif=True))
        self.o.alis(40, 1, self.gun)

    def tearDown(self):
        self.o.kapat()
        self._env.stop()
        self._ayar.cleanup()
        go.onbellegi_temizle()

    def _satis(self, satirlar, nakit=None):
        f = SatisFaturasiService.kaydet(
            {
                "fatura_tarihi": self.gun,
                "vade_tarihi": self.gun,
                "cari_id": self.o.mus_id,
                "depo": "ANA DEPO",
                "sales_person_id": 1,
            },
            satirlar,
        )
        SatisFaturasiService.onayla(f.id)
        if nakit is not None:
            SatisFaturasiService.tahsilatlari_guncelle(
                f.id,
                [{
                    "tahsilat_tarihi": self.gun,
                    "tutar": D(str(nakit)),
                    "odeme_sekli": "NAKİT / KASA",
                    "hesap": "ANA KASA",
                }],
            )
        return SatisFaturasiService.getir(f.id) if hasattr(SatisFaturasiService, "getir") else f

    def _iade(self, satirlar):
        return SatisIadeFaturasiService.kaydet(
            {"iade_tarihi": self.gun, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
            satirlar,
        )

    def _mahsup(self, iade_no, fatura_no, tutar):
        return fm.uygula(
            self.o.mus_id,
            iade_no,
            "SATIS_IADE",
            [{"belge_no": fatura_no, "tutar": D(str(tutar))}],
            tarih=self.gun,
        )

    def _kalem(self, belge_no):
        go.onbellegi_temizle()
        bolum = go.hesapla(self.gun, bugun=self.gun, dahil={"satis", "tahsilat"})
        kalem = next(k for k in bolum["satis"]["kalemler"] if k.get("belge_no") == belge_no)
        return bolum, kalem

    def _liste(self, fatura_no):
        satirlar = SatisFaturasiService.listele_ozet(self.gun, self.gun)
        return next(x for x in satirlar if x["fatura_no"] == fatura_no)

    def _kalan(self, belge_no):
        with get_session() as s:
            return D(str(s.scalar(
                select(SatisHareketi.kalan_acik_tutar).where(SatisHareketi.belge_no == belge_no)
            )))

    def test_bagli_iade_satisi_kapatir_nakit_ayri_kalir(self):
        satis = self._satis([_satir(200), _satir(145)], nakit="35")
        iade = self._iade([_satir(200), _satir(110)])
        once_imza = go.satis_degisim_imzasi()
        self._mahsup(iade.iade_no, satis.fatura_no, "310")
        self.assertNotEqual(once_imza, go.satis_degisim_imzasi())

        bolum, kalem = self._kalem(satis.fatura_no)
        liste = self._liste(satis.fatura_no)
        self.assertEqual(kalem["tutar"], D("345.00"))
        self.assertEqual(kalem["kapanan_tutar"], D("345.00"))
        self.assertEqual(kalem["acik_kalan_tutar"], D("0.00"))
        self.assertEqual(kalem["yontem"], "Nakit + İade mahsubu / Ürün değişimi")
        self.assertEqual(liste["kapanan_tutar"], kalem["kapanan_tutar"])
        self.assertEqual(liste["acik_tutar"], kalem["acik_kalan_tutar"])
        self.assertEqual(liste["tahsilat_tutari"], D("35.00"))
        self.assertEqual(self._kalan(satis.fatura_no), D("0.00"))
        self.assertEqual(bolum["satis"]["satirlar"]["bugun"]["net"], D("35.00"))
        nakit = next(r for r in bolum["tahsilat"]["turler"] if r["tur"] == go.NAKIT)
        self.assertEqual(nakit["bugun"]["tutar"], D("35.00"))
        iade_satir = next(k for k in bolum["satis"]["kalemler"] if k.get("belge_no") == iade.iade_no)
        self.assertEqual(iade_satir["tutar"], D("-310.00"))

        with get_session() as s:
            finans = s.scalar(select(FinansHareketi.tutar).where(
                FinansHareketi.belge_no == satis.fatura_no,
                FinansHareketi.hareket_turu == "FATURA TAHSİLATI",
            ))
            kap = s.scalars(select(CariKapatma).where(
                CariKapatma.hedef_belge_no == satis.fatura_no,
                CariKapatma.iptal.is_(False),
            )).all()
        self.assertEqual(D(str(finans)), D("35.00"))
        self.assertEqual(sum((D(str(k.tutar)) for k in kap), D("0")), D("310.00"))

        # Yeniden okuma aynı sonucu verir.
        _, tekrar = self._kalem(satis.fatura_no)
        self.assertEqual(tekrar["kapanan_tutar"], D("345.00"))
        self.assertEqual(tekrar["acik_kalan_tutar"], D("0.00"))

    def test_kismi_iade_yalniz_uygulanan_tutari_kapatir(self):
        satis = self._satis([_satir(345)], nakit="35")
        iade = self._iade([_satir(100)])
        self._mahsup(iade.iade_no, satis.fatura_no, "100")
        _, kalem = self._kalem(satis.fatura_no)
        liste = self._liste(satis.fatura_no)
        self.assertEqual(kalem["kapanan_tutar"], D("135.00"))
        self.assertEqual(kalem["acik_kalan_tutar"], D("210.00"))
        self.assertEqual(liste["kapanan_tutar"], D("135.00"))
        self.assertEqual(liste["acik_tutar"], D("210.00"))
        self.assertIn("Açık Hesap", kalem["yontem"])

    def test_iptal_mahsubu_kaldirir_ilgisiz_satis_etkilenmez(self):
        satis = self._satis([_satir(345)], nakit="35")
        diger = self._satis([_satir(345)], nakit="35")
        iade = self._iade([_satir(310)])
        sonuc = self._mahsup(iade.iade_no, satis.fatura_no, "310")
        fm.islem_geri_al(sonuc["islem_kimligi"], neden="Test mahsup iptal")
        _, kalem = self._kalem(satis.fatura_no)
        _, diger_kalem = self._kalem(diger.fatura_no)
        self.assertEqual(kalem["kapanan_tutar"], D("35.00"))
        self.assertEqual(kalem["acik_kalan_tutar"], D("310.00"))
        self.assertEqual(diger_kalem["kapanan_tutar"], D("35.00"))
        self.assertEqual(diger_kalem["acik_kalan_tutar"], D("310.00"))
        self.assertEqual(self._liste(satis.fatura_no)["acik_tutar"], D("310.00"))

        satis2 = self._satis([_satir(345)], nakit="35")
        iade2 = self._iade([_satir(310)])
        self._mahsup(iade2.iade_no, satis2.fatura_no, "310")
        SatisIadeFaturasiService.iptal_et(iade2.id)
        _, kalem2 = self._kalem(satis2.fatura_no)
        self.assertEqual(kalem2["kapanan_tutar"], D("35.00"))
        self.assertEqual(kalem2["acik_kalan_tutar"], D("310.00"))
        self.assertEqual(self._liste(satis2.fatura_no)["acik_tutar"], D("310.00"))
        _, diger_sonra = self._kalem(diger.fatura_no)
        self.assertEqual(diger_sonra["acik_kalan_tutar"], D("310.00"))

    def test_baglantisiz_iade_ayni_cari_ve_tutarda_kapatmaz(self):
        satis = self._satis([_satir(345)], nakit="35")
        diger = self._satis([_satir(960)])
        iade = self._iade([_satir(310)])
        benzer = self._iade([_satir(960)])
        _, kalem = self._kalem(satis.fatura_no)
        _, diger_kalem = self._kalem(diger.fatura_no)
        self.assertEqual(kalem["kapanan_tutar"], D("35.00"))
        self.assertEqual(kalem["acik_kalan_tutar"], D("310.00"))
        self.assertEqual(diger_kalem["kapanan_tutar"], D("0.00"))
        self.assertEqual(diger_kalem["acik_kalan_tutar"], D("960.00"))
        self.assertEqual(self._kalan(iade.iade_no), D("-310.00"))
        self.assertEqual(self._kalan(benzer.iade_no), D("-960.00"))

    def test_acik_ayrinti_mahsup_sonrasi_yenilenir(self):
        try:
            kok = tk.Tk()
        except tk.TclError as hata:
            self.skipTest(f"Tk yok: {hata}")
        kok.withdraw()
        kok.icerik = tk.Frame(kok)
        kok.icerik.pack(fill="both", expand=True)
        kok._menu_islemi = lambda k: None
        bg = patch("ui_bg.arka_planda", _senkron)
        bg.start()
        try:
            satis = self._satis([_satir(345)], nakit="35")
            iade = self._iade([_satir(310)])
            with patch.object(gp.GirisPaneli, "winfo_ismapped", return_value=True):
                panel = gp.GirisPaneli(kok.icerik, kok)
                panel.pack(fill="both", expand=True)
                panel.yenile(zorla=True)
                kok.update()
                panel.kartlar[0]["cmd"]()
                kok.update()
                pencere = panel._ayrinti_pencereleri[-1]
                once = next(k for k in pencere._kalemler if k.get("belge_no") == satis.fatura_no)
                self.assertEqual(once["acik_kalan_tutar"], D("310.00"))
                self._mahsup(iade.iade_no, satis.fatura_no, "310")
                panel._yokla()
                kok.update()
                if next(k for k in pencere._kalemler if k.get("belge_no") == satis.fatura_no)["acik_kalan_tutar"] != D("0.00"):
                    panel._imza_geldi(go.giris_degisim_imzasi())
                    kok.update()
                sonra = next(k for k in pencere._kalemler if k.get("belge_no") == satis.fatura_no)
                self.assertEqual(sonra["kapanan_tutar"], D("345.00"))
                self.assertEqual(sonra["acik_kalan_tutar"], D("0.00"))
                self.assertIn("Toplam Açık Kalan", pencere._ozet_lbl.cget("text"))
                self.assertIn("0,00", pencere._ozet_lbl.cget("text"))
        finally:
            bg.stop()
            try:
                kok.destroy()
            except Exception:
                pass
