"""Alınan konsinye → satış → alış faturası bağlantısı."""

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from tests.stok_test_ortami import StokOrtami  # noqa: E402
from database.alis_faturasi_service import AlisFaturasiService  # noqa: E402
from database.database import get_session  # noqa: E402
from database import konsinye_satis_service as kss  # noqa: E402
from database.konsinye_service import YON_ALINAN, YON_VERILEN, KonsinyeService  # noqa: E402
from database.models.cari import Cari  # noqa: E402
from database.models.konsinye import KonsinyeFaturaBagi, KonsinyeSatisTahsisi, KonsinyeTeslimSatiri  # noqa: E402
from database.models.stok import Depo, StokBirim, StokHareketi, StokKarti, StokLotu  # noqa: E402
from database.satis_faturasi_service import SatisFaturasiService  # noqa: E402

D = Decimal
GUN = date(2026, 6, 1)


class KonsinyeSatisAlisTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("konsinye_satis")
        KonsinyeService._schema_hazir_engine_id = None
        KonsinyeService.ensure_schema()
        with get_session() as s:
            self.depo_id = s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO"))
            self.stok_id = s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == "U001"))
            c = Cari(cari_kodu="T002", unvan="İkinci Tedarikçi", cari_turu="Tedarikçi", aktif=True)
            s.add(c)
            s.flush()
            self.ted2 = c.id

    def tearDown(self):
        KonsinyeService._schema_hazir_engine_id = None
        self.o.kapat()

    def giris(self, miktar=100, fiyat=50, cari=None, birim="Adet", yon=YON_ALINAN, **ek):
        t = KonsinyeService.teslim_kaydet(
            yon=yon, cari_id=cari or self.o.ted_id, depo_id=self.depo_id, belge_tarihi=GUN,
            satirlar=[{"stok_kodu": "U001", "miktar": D(str(miktar)), "birim": birim,
                       "birim_fiyat": D(str(fiyat)), **ek}], onayla=True)
        return t["satirlar"][0]["id"]

    def tahsis(self, sid, miktar):
        k = next(k for k in kss.kaynaklar(self.stok_id, "ANA DEPO") if k["teslim_satiri_id"] == sid)
        return {"teslim_satiri_id": sid, "kaynak_lot_id": k["kaynak_lot_id"], "miktar": D(str(miktar))}

    def satis(self, miktar, tahsisler=(), fiyat=80, onayla=True, birim="Adet"):
        f = SatisFaturasiService.kaydet(
            {"fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
            [{"urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D(str(miktar)), "birim": birim,
              "birim_fiyat": D(str(fiyat)), "iskonto_orani": D(0), "kdv_orani": D(20),
              "konsinye_tahsisleri": list(tahsisler)}])
        if onayla:
            f = SatisFaturasiService.onayla(f.id)
        return f

    def alis(self, secim, fiyat=None):
        h = KonsinyeService.alis_faturasi_satirlari_hazirla(secim)
        satirlar = [dict(s) for s in h["satirlar"]]
        if fiyat is not None:
            for s in satirlar:
                s["birim_fiyat"] = D(str(fiyat))
        return AlisFaturasiService.kaydet(
            {"fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": h["cari_id"], "depo": h["depo"],
             "odeme_tutari": D(0)}, satirlar)

    def kaynak(self, sid):
        with get_session() as s:
            return KonsinyeService._satir_ozet(s.get(KonsinyeTeslimSatiri, sid), yon=YON_ALINAN)

    def dagilim(self):
        return kss.stok_dagilimi([self.stok_id], "ANA DEPO")[self.stok_id]

    def test_ana_akis(self):
        sid = self.giris()
        f = self.satis(30, [self.tahsis(sid, 30)])
        d = self.dagilim()
        self.assertEqual((d["toplam"], d["konsinye"], d["kendi"]), (D(70), D(70), D(0)))
        k = self.kaynak(sid)
        self.assertEqual((k["bildirilen_miktar"], k["fatura_bekleyen"]), (D(30), D(30)))
        self.assertEqual(D(str(f.satirlar[0].fifo_birim_maliyeti)), D(50))
        self.assertIsNone(f.satirlar[0].konsinye_teslim_satiri_id)
        h = KonsinyeService.alis_faturasi_satirlari_hazirla([(sid, D(30))])
        s = h["satirlar"][0]
        self.assertEqual(s["miktar"] * s["birim_fiyat"], D(1500))
        a = self.alis([(sid, D(30))])
        self.assertEqual(self.kaynak(sid)["taslak_ayrilan_miktar"], D(30))
        AlisFaturasiService.onayla(a.id)
        self.assertEqual(self.kaynak(sid)["faturalanan_miktar"], D(30))
        self.assertEqual(self.o.lot_toplam(), D(70))
        self.assertEqual(self.o.hareket_bakiye(), D(70))
        with get_session() as db:
            bag = db.scalar(select(KonsinyeFaturaBagi))
            self.assertEqual((bag.fatura_id, bag.fatura_satir_id), (a.id, a.satirlar[0].id))
            self.assertIsNotNone(bag.tahsis_id)

    def test_karma_kendi_ve_iki_tedarikci(self):
        self.o.alis(10, 40, GUN)
        a = self.giris(20, 50)
        b = self.giris(20, 60, cari=self.ted2)
        f = self.satis(30, [self.tahsis(a, 10), self.tahsis(b, 10)])
        d = self.dagilim()
        self.assertEqual((d["kendi"], d["konsinye"]), (D(0), D(20)))
        self.assertEqual(D(str(f.satirlar[0].fifo_birim_maliyeti)), D(50))
        self.assertEqual(self.o.hareket_sayisi("FATURA ÇIKIŞ"), 3)
        with self.assertRaises(ValueError):
            KonsinyeService.alis_faturasi_satirlari_hazirla([(a, D(10)), (b, D(10))])

    def test_taslak_ve_varsayilan_kendi_stok(self):
        sid = self.giris()
        once = self.o.hareket_sayisi()
        f = self.satis(10, [self.tahsis(sid, 10)], onayla=False)
        self.assertEqual(self.o.hareket_sayisi(), once)
        self.assertEqual(len(kss.satis_tahsisleri_oku(f.id)), 1)
        with self.assertRaises(ValueError):
            self.satis(5)
        self.assertEqual(self.dagilim()["konsinye"], D(100))

    def test_tekrar_ve_geri_alma(self):
        sid = self.giris()
        f = self.satis(30, [self.tahsis(sid, 30)])
        with self.assertRaises(ValueError):
            SatisFaturasiService.onayla(f.id)
        SatisFaturasiService.onay_kaldir(f.id)
        self.assertEqual(self.dagilim()["konsinye"], D(100))
        self.assertEqual(self.kaynak(sid)["bildirilen_miktar"], D(0))
        self.assertEqual(self.o.hareket_bakiye(), D(100))
        SatisFaturasiService.onayla(f.id)
        a = self.alis([(sid, D(30))])
        with self.assertRaises(ValueError):
            SatisFaturasiService.onay_kaldir(f.id)
        self.assertEqual(self.o.lot_toplam(), D(70))
        AlisFaturasiService.iptal_et(a.id)
        self.assertEqual(self.kaynak(sid)["fatura_bekleyen"], D(30))
        SatisFaturasiService.iptal_et(f.id, "test")
        self.assertEqual(self.dagilim()["konsinye"], D(100))

    def test_hata_tum_islemi_geri_alir(self):
        sid = self.giris()
        f = self.satis(30, [self.tahsis(sid, 30)], onayla=False)
        with patch("database.fon_service.FonService.satis_onaylandi", side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError):
                SatisFaturasiService.onayla(f.id)
        self.assertEqual(self.dagilim()["konsinye"], D(100))
        with get_session() as s:
            self.assertEqual(s.scalar(select(KonsinyeSatisTahsisi.durum)), kss.TASLAK)

    def test_iki_satis_ayni_kaynagi_asamaz(self):
        sid = self.giris(50)
        f1 = self.satis(40, [self.tahsis(sid, 40)], onayla=False)
        f2 = self.satis(40, [self.tahsis(sid, 40)], onayla=False)
        SatisFaturasiService.onayla(f1.id)
        with self.assertRaises(ValueError):
            SatisFaturasiService.onayla(f2.id)
        self.assertEqual(self.kaynak(sid)["kalan_miktar"], D(10))

    def test_birim_donusumu(self):
        with get_session() as s:
            s.add(StokBirim(stok_id=self.stok_id, birim_adi="Metre", carpan=D(1) / D("3.66"),
                            ifade_kaynak="Adet", ifade_hedef="Metre", ifade_carpan=D("3.66")))
        sid = self.giris("36.6", "112.5055", birim="Metre")
        k = self.kaynak(sid)
        self.assertEqual(k["temel_miktar"], D(10))
        self.assertAlmostEqual(float(k["fifo_birim_maliyet"]), 411.77, places=2)
        f = self.satis(2, [self.tahsis(sid, 2)])
        self.assertAlmostEqual(float(f.satirlar[0].fifo_birim_maliyeti), 411.77, places=2)
        h = KonsinyeService.alis_faturasi_satirlari_hazirla([(sid, D(2))])
        self.assertEqual((h["satirlar"][0]["miktar"], h["satirlar"][0]["birim"]), (D("7.32"), "Metre"))
        self.alis([(sid, D(2))])
        self.assertEqual(self.kaynak(sid)["fatura_bekleyen"], D(0))
        self.assertEqual(self.o.lot_toplam(), D(8))

    def test_kdv_iskonto_ve_fiyat_farki(self):
        sid = self.giris(10, 120, kdv_orani=20, fiyat_kdv_dahil=True, iskonto_orani=10)
        self.assertEqual(self.kaynak(sid)["fifo_birim_maliyet"], D(90))
        f = self.satis(5, [self.tahsis(sid, 5)])
        h = KonsinyeService.alis_faturasi_satirlari_hazirla([(sid, D(5))])["satirlar"][0]
        self.assertTrue(h["fiyat_kdv_dahil"])
        self.assertEqual(h["iskonto_orani"], D(10))
        a = self.alis([(sid, D(5))], fiyat=240)
        self.assertEqual(D(str(SatisFaturasiService.getir(f.id).satirlar[0].fifo_birim_maliyeti)), D(180))
        AlisFaturasiService.iptal_et(a.id)
        self.assertEqual(D(str(SatisFaturasiService.getir(f.id).satirlar[0].fifo_birim_maliyeti)), D(90))

    def test_iadeler(self):
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        sid = self.giris()
        f = self.satis(30, [self.tahsis(sid, 30)])
        SatisIadeFaturasiService.kaydet(
            {"iade_tarihi": GUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO", "kaynak_fatura_id": f.id,
             "iade_odeme_tutari": D(0)},
            [{"urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D(5), "birim": "Adet",
              "birim_fiyat": D(80), "iskonto_orani": D(0), "kdv_orani": D(20),
              "kaynak_fatura_satiri_id": f.satirlar[0].id}])
        d = self.dagilim()
        self.assertEqual((d["kendi"], d["konsinye"]), (D(5), D(70)))
        KonsinyeService.iade_al(teslim_satiri_id=sid, miktar=20)
        self.assertEqual(self.dagilim()["konsinye"], D(50))
        with self.assertRaises(ValueError):
            SatisFaturasiService.onay_kaldir(f.id)

    def test_mevcut_alis_ile_eslestirme(self):
        sid = self.giris()
        self.satis(30, [self.tahsis(sid, 30)])
        a = self.o.alis(30, 50, GUN)
        self.assertEqual(self.o.lot_toplam(), D(100))
        aday = kss.eslestirilebilir_faturalar(sid)[0]
        kss.mevcut_faturayla_eslestir(sid, aday["fatura_id"], aday["fatura_satir_id"])
        self.assertEqual(self.o.lot_toplam(), D(70))
        self.assertEqual(self.kaynak(sid)["taslak_ayrilan_miktar"], D(30))
        AlisFaturasiService.onayla(a.id)
        self.assertEqual(self.o.lot_toplam(), D(70))

    def test_hizli_satis(self):
        from database.hizli_satis_service import HizliSatisService
        from hizli_satis_sepet import HizliSatisSepet

        sid = self.giris()
        sepet = HizliSatisSepet()
        s = sepet.ekle(stok_id=self.stok_id, stok_kodu="U001", stok_adi="Test Ürün", miktar=4, birim_fiyat=80)
        s.konsinye_tahsisleri = [self.tahsis(sid, 4)]
        self.assertEqual(HizliSatisService.stok_yeterlilik_kontrol(sepet.satirlar, depo="ANA DEPO"), [])
        fid = HizliSatisService._kaydet_ve_onayla_tek_session(
            {"fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
            HizliSatisService._sepetten_satirlar(sepet), [])
        self.assertEqual(self.kaynak(sid)["bildirilen_miktar"], D(4))
        self.assertEqual(len(kss.satis_tahsisleri_oku(fid)), 1)

    def test_verilen_konsinye_faturasi(self):
        self.o.alis(20, 40, GUN)
        sid = self.giris(10, 80, cari=self.o.mus_id, yon=YON_VERILEN)
        self.assertEqual(self.dagilim()["toplam"], D(10))
        KonsinyeService.satis_bildir(teslim_satiri_id=sid, miktar=4)
        h = KonsinyeService.satis_faturasi_satirlari_hazirla([(sid, D(4))])
        f = SatisFaturasiService.kaydet(
            {"fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": h["cari_id"], "depo": h["depo"]},
            h["satirlar"])
        SatisFaturasiService.onayla(f.id)
        self.assertEqual(self.dagilim()["kendi"], D(10))
        self.assertEqual(self.o.hareket_sayisi("FATURA ÇIKIŞ"), 0)
        self.assertEqual(self.kaynak(sid)["faturalanan_miktar"], D(4))


    def test_editorler(self):
        import os
        import tempfile
        import tkinter as tk
        from tkinter import messagebox

        sid = self.giris()
        f = self.satis(30, [self.tahsis(sid, 30)], onayla=False)
        hatalar = []
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"LOCALAPPDATA": tmp}), \
                patch.object(messagebox, "showerror", lambda *a, **k: hatalar.append(a)), \
                patch.object(messagebox, "showwarning", lambda *a, **k: None), \
                patch.object(messagebox, "showinfo", lambda *a, **k: None), \
                patch.object(messagebox, "askyesno", lambda *a, **k: True):
            import konsinye_ui
            from app import SatisFaturasiDialog

            root = tk.Tk()
            root.withdraw()
            try:
                d = SatisFaturasiDialog(root, fatura=SatisFaturasiService.getir(f.id))
                d.update()
                self.assertTrue(d._kaynak_sec_btn.winfo_exists())
                self.assertTrue(str(d.satir_tablosu.set("0", "stok_kaynagi")).startswith("Konsinye"))
                veriler, satirlar = d._fatura_kayit_verilerini_topla()
                SatisFaturasiService.kaydet(veriler, satirlar, fatura_id=f.id)
                self.assertEqual(len(kss.satis_tahsisleri_oku(f.id)), 1)
                d.destroy()
                SatisFaturasiService.onayla(f.id)

                h = KonsinyeService.alis_faturasi_satirlari_hazirla([(sid, D(30))])
                a = konsinye_ui.alis_faturasi_editoru_ac(root, h)
                a.update()
                self.assertEqual(self.kaynak(sid)["taslak_ayrilan_miktar"], D(0))
                self.assertTrue(a._kaydet_kapatmadan(), hatalar)
                self.assertEqual(self.kaynak(sid)["taslak_ayrilan_miktar"], D(30))
                self.assertEqual(a.satirlar[0]["konsinye_teslim_satiri_id"], sid)
                self.assertTrue(a._kaydet_kapatmadan(), hatalar)
                self.assertEqual(self.o.lot_toplam(), D(70))
                a.destroy()

                self.o.alis(10, 40, GUN)
                v = self.giris(5, 80, cari=self.o.mus_id, yon=YON_VERILEN)
                KonsinyeService.satis_bildir(teslim_satiri_id=v, miktar=5)
                s = konsinye_ui.satis_faturasi_editoru_ac(
                    root, KonsinyeService.satis_faturasi_satirlari_hazirla([(v, D(5))]))
                s.update()
                from fatura_no_ui import kaydet

                veriler, satirlar = s._fatura_kayit_verilerini_topla()
                kaydet(s, "satis", SatisFaturasiService, veriler, satirlar)
                self.assertEqual(self.kaynak(v)["taslak_ayrilan_miktar"], D(5))
                s.destroy()
                self.assertEqual(hatalar, [])
            finally:
                root.destroy()


class KonsinyeCariAramaTest(unittest.TestCase):
    def test_iki_yon(self):
        import tkinter as tk

        o = StokOrtami("konsinye_ui")
        root = tk.Tk()
        root.withdraw()
        try:
            import konsinye_ui

            for yon, metin, beklenen in ((YON_VERILEN, "musteri", o.mus_id), (YON_ALINAN, "  tedarikçi ", o.ted_id)):
                dlg = konsinye_ui._TeslimDialog(root, yon=yon)
                dlg.update()
                alan = dlg._cari_arama
                alan.arka_plan = False
                self.assertEqual(dlg.cari_ara_btn.cget("text"), "Cari Ara/Seç")
                dlg.cari_ad.insert(0, metin)
                alan._tus()
                alan._iptal()
                alan.ara()
                self.assertTrue(alan.sonuclar)
                alan.sec(0)
                self.assertEqual(dlg.cari_id, beklenen)
                dlg.cari_ad.insert("end", "x")
                alan._tus()
                alan._iptal()
                self.assertIsNone(dlg.cari_id)
                dlg.destroy()
        finally:
            root.destroy()
            o.kapat()


if __name__ == "__main__":
    unittest.main()
