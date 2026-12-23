"""B / H / D fiyat kısayolları, satır fiyat esası ve Net Tutar.

Çalıştırma: .venv\\Scripts\\python.exe -m unittest tests.test_fiyat_esas_bhd -v
İzole SQLite; canlı firma verisine yazılmaz.
"""

from __future__ import annotations

import sys
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.alis_faturasi_service import AlisFaturasiService
from database.alis_irsaliyesi_service import AlisIrsaliyesiService
from database.alis_siparisi_service import AlisSiparisiService
from database.fiyat_esas_service import (
    b_miktara_bol,
    h_ciplak_fiyat,
    net_tutardan_birim_fiyat,
    sayi_coz,
)
from database.satis_faturasi_service import SatisFaturasiService
from database.satis_irsaliyesi_service import SatisIrsaliyesiService
from database.satis_siparisi_service import SatisSiparisiService, belge_toplamlari
from database.session_manager import oturum
from tests.stok_test_ortami import StokOrtami

D = Decimal
BUGUN = date.today()
KURUS = D("0.01")


def _k(deger) -> Decimal:
    return D(str(deger)).quantize(KURUS)


class HesapTest(unittest.TestCase):
    def test_h_ve_d_ayni_matrah(self):
        h = h_ciplak_fiyat("45", 20)
        self.assertEqual(h, D("37.5"))
        alis_h = AlisFaturasiService.toplam([{
            "miktar": 100, "birim_fiyat": h, "kdv_orani": 20, "fiyat_kdv_dahil": False,
        }])
        alis_d = AlisFaturasiService.toplam([{
            "miktar": 100, "birim_fiyat": 45, "kdv_orani": 20, "fiyat_kdv_dahil": True,
        }])
        for t in (alis_h, alis_d):
            self.assertEqual(_k(t["ara_toplam"] - t["iskonto"]), D("3750.00"))
            self.assertEqual(_k(t["kdv"]), D("750.00"))
            self.assertEqual(_k(t["genel_toplam"]), D("4500.00"))

    def test_kabul_ornekleri(self):
        self.assertEqual(h_ciplak_fiyat("54", 20), D("45"))
        d54 = SatisFaturasiService.toplam([{
            "miktar": 100, "birim_fiyat": 54, "birim_satis_fiyati": 54,
            "kdv_orani": 20, "fiyat_kdv_dahil": True,
        }])
        self.assertEqual((_k(d54["ara_toplam"]), _k(d54["kdv"]), _k(d54["genel_toplam"])),
                         (D("4500.00"), D("900.00"), D("5400.00")))
        b_haric = b_miktara_bol("6700", 100)
        self.assertEqual(b_haric, D("67"))
        t = AlisFaturasiService.toplam([{
            "miktar": 100, "birim_fiyat": b_haric, "kdv_orani": 20, "fiyat_kdv_dahil": False,
        }])
        self.assertEqual(_k(t["genel_toplam"]), D("8040.00"))
        t2 = AlisFaturasiService.toplam([{
            "miktar": 100, "birim_fiyat": 67, "kdv_orani": 20, "fiyat_kdv_dahil": True,
        }])
        self.assertEqual(_k(t2["genel_toplam"]), D("6700.00"))

    def test_oran_miktar_iskonto_net(self):
        self.assertEqual(h_ciplak_fiyat("11", 10), D("10"))
        self.assertEqual(h_ciplak_fiyat("101", 1), D("100"))
        self.assertEqual(h_ciplak_fiyat("45", 0), D("45"))
        with self.assertRaises(ValueError):
            h_ciplak_fiyat("45", 120)
        with self.assertRaises(ValueError):
            h_ciplak_fiyat("45", -1)
        with self.assertRaises(ValueError):
            b_miktara_bol("6700", 0)
        with self.assertRaises(ValueError):
            b_miktara_bol("6700", "")
        self.assertEqual(b_miktara_bol("1000", 2), D("500"))
        self.assertEqual(b_miktara_bol("1000", "2,5"), D("400"))
        self.assertEqual(sayi_coz("1.234,56"), D("1234.56"))
        t = AlisFaturasiService.toplam([{
            "miktar": 100, "birim_fiyat": 45, "kdv_orani": 20,
            "iskonto_orani": 10, "fiyat_kdv_dahil": True,
        }])
        self.assertEqual((_k(t["ara_toplam"] - t["iskonto"]), _k(t["kdv"]), _k(t["genel_toplam"])),
                         (D("3375.00"), D("675.00"), D("4050.00")))
        h_isk = AlisFaturasiService.toplam([{
            "miktar": 100, "birim_fiyat": h_ciplak_fiyat("45", 20), "kdv_orani": 20,
            "iskonto_orani": 10, "fiyat_kdv_dahil": False,
        }])
        self.assertEqual((_k(h_isk["ara_toplam"] - h_isk["iskonto"]), _k(h_isk["kdv"]), _k(h_isk["genel_toplam"])),
                         (D("3375.00"), D("675.00"), D("4050.00")))
        yarim = AlisFaturasiService.toplam([{
            "miktar": "2,5", "birim_fiyat": 45, "kdv_orani": 20, "fiyat_kdv_dahil": True,
        }])
        self.assertEqual(_k(yarim["genel_toplam"]), D("112.50"))
        iki_isk = net_tutardan_birim_fiyat(
            hedef="4050", miktar=100, iskonto1=10, iskonto2=0, kdv_orani=20, fiyat_kdv_dahil=True,
        )
        self.assertEqual(iki_isk, D("45"))
        ardisik = net_tutardan_birim_fiyat(
            hedef="4104", miktar=100, iskonto1=10, iskonto2=5, kdv_orani=20, fiyat_kdv_dahil=False,
        )
        self.assertEqual(ardisik, D("40"))
        geri = AlisFaturasiService.toplam([{
            "miktar": 100, "birim_fiyat": ardisik, "kdv_orani": 20,
            "iskonto_orani": 10, "iskonto_orani_2": 5, "fiyat_kdv_dahil": False,
        }])
        self.assertEqual(_k(geri["genel_toplam"]), D("4104.00"))
        self.assertEqual(
            net_tutardan_birim_fiyat(hedef="4500", miktar=100, kdv_orani=20, fiyat_kdv_dahil=False),
            D("37.5"),
        )
        self.assertEqual(
            net_tutardan_birim_fiyat(hedef="4500", miktar=100, kdv_orani=20, fiyat_kdv_dahil=True),
            D("45"),
        )
        fiyat = net_tutardan_birim_fiyat(
            hedef="4050", miktar=100, iskonto1=10, kdv_orani=20, fiyat_kdv_dahil=True,
        )
        self.assertEqual(fiyat, D("45"))
        uc = net_tutardan_birim_fiyat(hedef="100", miktar=3, kdv_orani=0, fiyat_kdv_dahil=False)
        geri = AlisFaturasiService.toplam([{
            "miktar": 3, "birim_fiyat": uc, "kdv_orani": 0, "fiyat_kdv_dahil": False,
        }])
        self.assertEqual(_k(geri["genel_toplam"]), D("100.00"))

    def test_karisik_satir_ve_siparis_motoru(self):
        t = SatisFaturasiService.toplam([
            {"miktar": 100, "birim_satis_fiyati": "37.5", "kdv_orani": 20, "fiyat_kdv_dahil": False},
            {"miktar": 100, "birim_satis_fiyati": 45, "kdv_orani": 20, "fiyat_kdv_dahil": True},
        ])
        self.assertEqual(_k(t["genel_toplam"]), D("9000.00"))
        s = belge_toplamlari([
            {"miktar": 100, "birim_satis_fiyati": 45, "kdv_orani": 20, "fiyat_kdv_dahil": True},
        ])
        self.assertEqual(_k(s["genel_toplam"]), D("4500.00"))
        self.assertEqual(_k(s["kdv"]), D("750.00"))


class _Ekran(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("bhd")
        self.root = tk.Tk()
        self.root.withdraw()
        self._yamalar = [
            patch("tkinter.messagebox.showinfo", return_value=None),
            patch("tkinter.messagebox.showwarning", return_value=None),
            patch("tkinter.messagebox.showerror", return_value=None),
            patch("tkinter.messagebox.askyesno", return_value=True),
            patch("fatura_manuel_fiyat_ui.fiyat_degistirme_yetkisi", return_value=True),
            patch("fatura_manuel_fiyat_ui.maliyet_alti_kontrol", return_value=True),
            patch("satis_personeli_ui.aktif_satis_personelleri", return_value=[]),
            patch("fatura_acilis_cache.satis_personelleri", return_value=[]),
        ]
        for y in self._yamalar:
            y.start()

    def tearDown(self):
        for cocuk in list(self.root.winfo_children()):
            try:
                cocuk.destroy()
            except Exception:
                pass
        for y in self._yamalar:
            y.stop()
        try:
            self.root.destroy()
        except Exception:
            pass
        self.o.kapat()

    def _pompala(self, w, n=8):
        for _ in range(n):
            w.update_idletasks()
            w.update()

    def _goster(self, dlg):
        dlg.deiconify()
        dlg.geometry("1280x760+40+40")
        self._pompala(dlg)

    def _ortak_tus(self, dlg, metin, harf):
        dlg._hucre.duzenle(0, "fiyat")
        self._pompala(dlg)
        editor = dlg._hucre.editor
        self.assertIsNotNone(editor)
        editor.delete(0, "end")
        editor.insert(0, metin)
        editor.focus_force()
        self._pompala(dlg, 3)
        editor.event_generate(f"<KeyPress-{harf}>")
        self._pompala(dlg, 3)
        try:
            dlg.event_generate(f"<KeyRelease-{harf}>")
        except tk.TclError:
            pass
        if getattr(dlg, "_hucre", None) is not None:
            dlg._hucre._fiyat_komut_birak()
        self._pompala(dlg)

    def _ortak_net(self, dlg, kolon, metin):
        dlg._hucre.duzenle(0, kolon)
        self._pompala(dlg)
        editor = dlg._hucre.editor
        self.assertIsNotNone(editor)
        editor.delete(0, "end")
        editor.insert(0, metin)
        editor.focus_force()
        self._pompala(dlg, 3)
        editor.event_generate("<Return>")
        self._pompala(dlg)

    def _satis_fiyat_tus(self, dlg, metin, harf):
        from fatura_satir_hucre_edit import fiyat_hucre_duzenle

        fiyat_hucre_duzenle(dlg, idx=0)
        self._pompala(dlg)
        editor = dlg._satir_hucre_editor
        self.assertIsNotNone(editor)
        editor.delete(0, "end")
        editor.insert(0, metin)
        editor.focus_force()
        self._pompala(dlg, 3)
        editor.event_generate(f"<KeyPress-{harf}>")
        self._pompala(dlg, 3)
        try:
            dlg.event_generate(f"<KeyRelease-{harf}>")
        except tk.TclError:
            pass
        self._pompala(dlg)

    def _satis_net(self, dlg, metin):
        from fatura_satir_hucre_edit import toplam_hucre_duzenle

        toplam_hucre_duzenle(dlg, idx=0)
        self._pompala(dlg)
        editor = dlg._satir_hucre_editor
        editor.delete(0, "end")
        editor.insert(0, metin)
        editor.focus_force()
        self._pompala(dlg, 3)
        editor.event_generate("<Return>")
        self._pompala(dlg)

    def _fiyat(self, satir):
        for alan in ("birim_satis_fiyati", "birim_fiyat", "birim_alis_fiyati"):
            if satir.get(alan) not in (None, ""):
                return D(str(satir.get(alan)))
        return D("0")


class AltiEkranTest(_Ekran):
    def _alis_satir(self, fiyat_alan):
        return {
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D("100"), "birim": "Adet",
            fiyat_alan: D("10"), "iskonto_orani": D("0"), "iskonto_orani_2": D("0"),
            "iskonto_orani_3": D("0"), "kdv_orani": D("20"), "fiyat_kdv_dahil": False,
        }

    def _kontrol_h(self, dlg):
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("37.5"))
        self.assertFalse(bool(dlg.satirlar[0].get("fiyat_kdv_dahil")))

    def test_alis_faturasi_klavye_net_kayit(self):
        from alis_ui import AlisFaturasiDialog

        dlg = AlisFaturasiDialog(self.root)
        self._goster(dlg)
        dlg.satirlar = [self._alis_satir("birim_fiyat")]
        dlg._satir_listesini_yenile()
        self._pompala(dlg)
        self._ortak_tus(dlg, "45", "h")
        self._kontrol_h(dlg)
        self.assertIn("37,5", dlg.satir_tablosu.set("0", "fiyat").replace(".", ","))
        self._ortak_tus(dlg, "45", "d")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self._ortak_tus(dlg, "45", "d")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        self._ortak_tus(dlg, "45", "h")
        self._kontrol_h(dlg)
        self.assertEqual(_k(AlisFaturasiService.toplam(dlg.satirlar)["genel_toplam"]), D("4500.00"))
        self._ortak_tus(dlg, "45", "d")
        self._ortak_net(dlg, "toplam", "4500")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        self._ortak_tus(dlg, "6700", "b")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("67"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        kayit = AlisFaturasiService.kaydet(
            {"fatura_tarihi": BUGUN, "vade_tarihi": BUGUN, "cari_id": self.o.ted_id, "depo": "ANA DEPO"},
            [dict(dlg.satirlar[0], birim_fiyat=dlg.satirlar[0].get("birim_fiyat"))],
        )
        dlg.destroy()
        yeniden = AlisFaturasiService.getir(kayit.id)
        self.assertTrue(yeniden.satirlar[0].fiyat_kdv_dahil)
        self.assertEqual(D(str(yeniden.satirlar[0].birim_fiyat)), D("67"))
        acik = AlisFaturasiDialog(self.root, fatura=yeniden)
        self._goster(acik)
        self.assertTrue(acik.satirlar[0].get("fiyat_kdv_dahil"))
        self.assertEqual(_k(AlisFaturasiService.toplam(yeniden.satirlar)["genel_toplam"]), D("6700.00"))
        acik.destroy()

    def test_satis_faturasi_klavye_net_kayit(self):
        from app import SatisFaturasiDialog

        dlg = SatisFaturasiDialog(self.root)
        self._goster(dlg)
        dlg.satirlar = [{
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": "100", "birim": "Adet",
            "birim_satis_fiyati": "10", "kdv_orani": "20", "iskonto_orani": "0",
            "iskonto_orani_2": "0", "iskonto_orani_3": "0", "satir_para_birimi": "TRY", "kur": "1",
            "fiyat_kdv_dahil": False,
        }]
        dlg._satir_listesini_yenile()
        self._pompala(dlg)
        self._satis_fiyat_tus(dlg, "45", "h")
        self._kontrol_h(dlg)
        self._satis_fiyat_tus(dlg, "45", "d")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self._satis_net(dlg, "4500")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        _, _, net, kdv, _, _, _ = dlg._satir_hesapla(dlg.satirlar[0])
        self.assertEqual((_k(net), _k(kdv), _k(net + kdv)), (D("3750.00"), D("750.00"), D("4500.00")))
        self._satis_fiyat_tus(dlg, "6700", "b")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("67"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        kayit = SatisFaturasiService.kaydet(
            {"fatura_tarihi": BUGUN, "vade_tarihi": BUGUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
            [{
                "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": 100, "birim": "Adet",
                "birim_fiyat": dlg.satirlar[0]["birim_satis_fiyati"], "kdv_orani": 20,
                "fiyat_kdv_dahil": True,
            }],
        )
        dlg.destroy()
        yeniden = SatisFaturasiService.getir(kayit.id)
        self.assertTrue(yeniden.satirlar[0].fiyat_kdv_dahil)
        self.assertEqual(D(str(yeniden.satirlar[0].birim_fiyat)), D("67"))
        acik = SatisFaturasiDialog(self.root, fatura=yeniden)
        self._goster(acik)
        self.assertTrue(acik.satirlar[0].get("fiyat_kdv_dahil"))
        self.assertEqual(D(str(acik.satirlar[0]["birim_satis_fiyati"])), D("67"))
        acik.destroy()

    def test_alis_irsaliyesi_klavye_net_kayit(self):
        from alis_ui import AlisIrsaliyesiDialog

        dlg = AlisIrsaliyesiDialog(self.root)
        self._goster(dlg)
        dlg.satirlar = [self._alis_satir("birim_fiyat")]
        dlg._yenile()
        self._pompala(dlg)
        self._ortak_tus(dlg, "45", "H")
        self._kontrol_h(dlg)
        self._ortak_tus(dlg, "45", "d")
        self._ortak_net(dlg, "tutar", "4.500,00")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        self._ortak_tus(dlg, "6700", "b")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("67"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self._ortak_tus(dlg, "45", "d")
        self._ortak_net(dlg, "tutar", "4500")
        kayit = AlisIrsaliyesiService.kaydet(
            {"irsaliye_tarihi": BUGUN, "cari_id": self.o.ted_id},
            [dict(dlg.satirlar[0])],
        )
        dlg.destroy()
        yeniden = AlisIrsaliyesiService.getir(kayit.id)
        self.assertTrue(yeniden.satirlar[0].fiyat_kdv_dahil)
        acik = AlisIrsaliyesiDialog(self.root, irsaliye=yeniden)
        self._goster(acik)
        self.assertTrue(acik.satirlar[0].get("fiyat_kdv_dahil"))
        self.assertEqual(_k(AlisIrsaliyesiService.toplam(yeniden.satirlar)["genel_toplam"]), D("4500.00"))
        acik.destroy()

    def test_satis_irsaliyesi_klavye_net_kayit(self):
        from satis_irsaliyesi_ui import SatisIrsaliyesiDialog

        dlg = SatisIrsaliyesiDialog(self.root)
        self._goster(dlg)
        dlg.satirlar = [{
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D("100"), "birim": "Adet",
            "birim_fiyat": D("10"), "iskonto_orani": D("0"), "kdv_orani": D("20"),
            "fiyat_kdv_dahil": False,
        }]
        dlg.satir_listesini_yenile()
        self._pompala(dlg)
        self._ortak_tus(dlg, "45", "h")
        self._kontrol_h(dlg)
        self._ortak_tus(dlg, "6700", "b")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("67"))
        self.assertFalse(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self._ortak_tus(dlg, "45", "d")
        self._ortak_net(dlg, "toplam", "4500")
        kayit = SatisIrsaliyesiService.kaydet(
            {"irsaliye_tarihi": BUGUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
            [dict(dlg.satirlar[0])],
        )
        dlg.destroy()
        yeniden = SatisIrsaliyesiService.getir(kayit.id)
        self.assertTrue(yeniden.satirlar[0].fiyat_kdv_dahil)
        acik = SatisIrsaliyesiDialog(self.root, irsaliye=yeniden)
        self._goster(acik)
        self.assertEqual(D(str(acik.satirlar[0]["birim_fiyat"])), D("45"))
        self.assertEqual(_k(SatisIrsaliyesiService.toplam(yeniden.satirlar)["genel_toplam"]), D("4500.00"))
        acik.destroy()

    def test_alinan_siparis_klavye_net_kayit(self):
        from satis_siparisi_ui import SatisSiparisiKarti

        dlg = SatisSiparisiKarti(self.root)
        self._goster(dlg)
        dlg.satirlar = [{
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D("100"), "birim": "Adet",
            "birim_fiyat": D("10"), "iskonto_orani": D("0"), "iskonto_orani_2": D("0"),
            "iskonto_orani_3": D("0"), "kdv_orani": D("20"), "fiyat_kdv_dahil": False,
        }]
        dlg.satir_listesini_yenile()
        self._pompala(dlg)
        self._ortak_tus(dlg, "45", "h")
        self._kontrol_h(dlg)
        self._ortak_tus(dlg, "54", "d")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("54"))
        self._ortak_net(dlg, "toplam", "5400")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("54"))
        self._ortak_tus(dlg, "6700", "b")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("67"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self._ortak_tus(dlg, "54", "d")
        self._ortak_net(dlg, "toplam", "5400")
        kayit = SatisSiparisiService.kaydet(
            {"siparis_tarihi": BUGUN, "termin_tarihi": BUGUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO", "onayla": True},
            [{
                "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": 100, "birim": "Adet",
                "birim_satis_fiyati": dlg.satirlar[0]["birim_fiyat"], "kdv_orani": 20,
                "fiyat_kdv_dahil": True,
            }],
            None,
        )
        dlg.destroy()
        yeniden = SatisSiparisiService.getir(kayit.id)
        self.assertTrue(yeniden.satirlar[0].fiyat_kdv_dahil)
        acik = SatisSiparisiKarti(self.root, siparis=yeniden)
        self._goster(acik)
        self.assertTrue(acik.satirlar[0].get("fiyat_kdv_dahil"))
        self.assertEqual(_k(belge_toplamlari(yeniden.satirlar)["genel_toplam"]), D("5400.00"))
        acik.destroy()

    def test_verilen_siparis_klavye_net_kayit(self):
        from alis_ui import AlisSiparisiDialog

        dlg = AlisSiparisiDialog(self.root)
        self._goster(dlg)
        dlg.satirlar = [self._alis_satir("birim_alis_fiyati")]
        dlg._satir_listesini_yenile()
        self._pompala(dlg)
        self._ortak_tus(dlg, "45", "h")
        self._kontrol_h(dlg)
        self._ortak_net(dlg, "tutar", "4500")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("37.5"))
        self._ortak_tus(dlg, "6700", "b")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("67"))
        self.assertFalse(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self._ortak_tus(dlg, "67", "d")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("67"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self._ortak_tus(dlg, "6700", "b")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("67"))
        kayit = AlisSiparisiService.kaydet(
            {"siparis_tarihi": BUGUN, "termin_tarihi": BUGUN, "cari_id": self.o.ted_id},
            [dict(dlg.satirlar[0])],
            [],
        )
        dlg.destroy()
        yeniden = AlisSiparisiService.getir(kayit.id)
        self.assertTrue(yeniden.satirlar[0].fiyat_kdv_dahil)
        self.assertEqual(D(str(yeniden.satirlar[0].birim_alis_fiyati)), D("67"))
        acik = AlisSiparisiDialog(self.root, siparis=yeniden)
        self._goster(acik)
        self.assertTrue(acik.satirlar[0].get("fiyat_kdv_dahil"))
        self.assertEqual(D(str(acik.satirlar[0]["birim_alis_fiyati"])), D("67"))
        self.assertEqual(_k(AlisSiparisiService.siparis_toplami(yeniden.satirlar)["genel_toplam"]), D("6700.00"))
        acik.destroy()

    def test_aciklama_harfi_komut_degil(self):
        from alis_ui import AlisFaturasiDialog

        dlg = AlisFaturasiDialog(self.root)
        self._goster(dlg)
        dlg.satirlar = [self._alis_satir("birim_fiyat")]
        dlg.satirlar[0]["aciklama"] = ""
        dlg._satir_listesini_yenile()
        dlg._hucre.duzenle(0, "aciklama")
        self._pompala(dlg)
        editor = dlg._hucre.editor
        editor.insert(0, "")
        editor.event_generate("<KeyPress-h>")
        self._pompala(dlg, 2)
        self.assertEqual(editor.get(), "h")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("10"))
        dlg.destroy()


class AktarimCiktiTest(_Ekran):
    def test_satis_siparis_irsaliye_fatura_esas_korunur(self):
        from database.kalan_belge_service import (
            secimden_fatura_satirlari,
            secimden_irsaliye_satirlari,
            siparis_secim_satirlari,
        )
        from database.siparis_form_view import build_siparis_form_from_record
        from invoice_print.builder import build_invoice_print_model

        sip = SatisSiparisiService.kaydet(
            {"siparis_tarihi": BUGUN, "termin_tarihi": BUGUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO", "onayla": True},
            [
                {"urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": 100, "birim": "Adet",
                 "birim_satis_fiyati": 45, "kdv_orani": 20, "fiyat_kdv_dahil": True},
                {"urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": 100, "birim": "Adet",
                 "birim_satis_fiyati": "37.5", "kdv_orani": 20, "fiyat_kdv_dahil": False},
            ],
            None,
        )
        form = build_siparis_form_from_record(sip.id)
        self.assertIn("9.000,00", form.genel_goster.replace(" ", ""))
        sec = siparis_secim_satirlari(SatisSiparisiService.getir(sip.id), hedef="irsaliye")
        self.assertTrue(sec[0]["fiyat_kdv_dahil"])
        self.assertFalse(sec[1]["fiyat_kdv_dahil"])
        irs_satir = secimden_irsaliye_satirlari(sec)
        irs = SatisIrsaliyesiService.kaydet(
            {"irsaliye_tarihi": BUGUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO", "siparis_id": sip.id},
            irs_satir,
        )
        self.assertTrue(irs.satirlar[0].fiyat_kdv_dahil)
        self.assertEqual(_k(SatisIrsaliyesiService.toplam(irs.satirlar)["genel_toplam"]), D("9000.00"))
        from database.kalan_belge_service import irsaliye_secim_satirlari

        fat_sec = irsaliye_secim_satirlari(SatisIrsaliyesiService.getir(irs.id))
        fat_satir = secimden_fatura_satirlari(fat_sec, kaynak="irsaliye")
        self.assertTrue(fat_satir[0]["fiyat_kdv_dahil"])
        for satir in fat_satir:
            satir["birim_fiyat"] = satir.get("birim_satis_fiyati")
        fat = SatisFaturasiService.kaydet(
            {"fatura_tarihi": BUGUN, "vade_tarihi": BUGUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
            fat_satir,
        )
        toplam = SatisFaturasiService.toplam(fat.satirlar)
        self.assertEqual(_k(toplam["genel_toplam"]), D("9000.00"))
        self.assertEqual(_k(toplam["kdv"]), D("1500.00"))
        vm = build_invoice_print_model(fat.id)
        self.assertEqual(_k(vm.genel_toplam), D("9000.00"))
        self.assertEqual(_k(vm.kdv_toplam), D("1500.00"))

    def test_alis_siparis_irsaliye_fatura_ve_excel(self):
        from database.cari_fatura_detay_service import CariFaturaDetayService
        from database.cari_urun_hareket_service import CariUrunHareketService
        from database.models.stok import StokKarti
        from database.database import get_session
        from sqlalchemy import select

        sip = AlisSiparisiService.kaydet(
            {"siparis_tarihi": BUGUN, "termin_tarihi": BUGUN, "cari_id": self.o.ted_id},
            [{"urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": 100, "birim": "Adet",
              "birim_alis_fiyati": 45, "kdv_orani": 20, "fiyat_kdv_dahil": True}],
            [],
        )
        from alis_ui import AlisIrsaliyesiDialog

        irs_dlg = AlisIrsaliyesiDialog(self.root, siparis=AlisSiparisiService.getir(sip.id))
        self._goster(irs_dlg)
        self.assertTrue(irs_dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self.assertEqual(D(str(irs_dlg.satirlar[0]["birim_fiyat"])), D("45"))
        irs = AlisIrsaliyesiService.kaydet(
            {"irsaliye_tarihi": BUGUN, "cari_id": self.o.ted_id, "siparis_id": sip.id},
            [dict(irs_dlg.satirlar[0])],
        )
        irs_dlg.destroy()
        self.assertEqual(_k(AlisIrsaliyesiService.toplam(irs.satirlar)["genel_toplam"]), D("4500.00"))
        fat = AlisFaturasiService.kaydet(
            {"fatura_tarihi": BUGUN, "vade_tarihi": BUGUN, "cari_id": self.o.ted_id, "depo": "ANA DEPO",
             "irsaliye_id": irs.id},
            [{"urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": 100, "birim": "Adet",
              "birim_fiyat": irs.satirlar[0].birim_fiyat, "kdv_orani": 20,
              "fiyat_kdv_dahil": bool(irs.satirlar[0].fiyat_kdv_dahil),
              "irsaliye_satiri_id": irs.satirlar[0].id}],
        )
        self.assertEqual(_k(AlisFaturasiService.toplam(fat.satirlar)["genel_toplam"]), D("4500.00"))
        detay = CariFaturaDetayService.load_invoice_details(fat.id, "alis_faturasi", cari_id=self.o.ted_id)
        satirlar = detay.get("satirlar") or []
        self.assertTrue(satirlar)
        self.assertEqual(_k(satirlar[0]["brut_tutar"]), D("4500.00"))
        self.assertEqual(_k(satirlar[0]["net_tutar"]), D("3750.00"))
        self.assertEqual(_k(satirlar[0]["kdv_tutar"]), D("750.00"))
        with get_session() as s:
            stok_id = s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == "U001"))
        hareket = CariUrunHareketService.urun_hareketleri(self.o.ted_id, int(stok_id))
        paket = CariUrunHareketService.disa_aktarim_tablosu(
            hareket.get("baslik") or {}, None, hareket["satirlar"], hareket.get("ozet") or {}, {},
        )
        tutarlar = [D(str(satir[14])) for satir in paket.get("satirlar") or [] if satir]
        self.assertTrue(any(_k(t) == D("3750.00") for t in tutarlar), tutarlar)

    def test_alis_iade_satir_dialog_bhd(self):
        from alis_iade_ui import SatirDuzenleDialog

        satir = {
            "urun_kodu": "U001", "miktar": D("100"), "birim": "Adet", "birim_fiyat": D("10"),
            "iskonto_orani": D("0"), "iskonto_orani_2": D("0"), "iskonto_orani_3": D("0"),
            "kdv_orani": D("20"), "fiyat_kdv_dahil": False,
        }
        dlg = SatirDuzenleDialog(self.root, satir, ["Adet"])
        self._pompala(dlg)
        fiyat = dlg.alanlar["birim_fiyat"]
        fiyat.delete(0, "end")
        fiyat.insert(0, "45")
        fiyat.focus_force()
        self._pompala(dlg, 3)
        fiyat.event_generate("<KeyPress-d>")
        fiyat.event_generate("<KeyRelease-d>")
        self._pompala(dlg)
        self.assertEqual(fiyat.get().replace(",", "."), "45")
        self.assertTrue(dlg._fiyat_kdv_dahil)
        dlg.tamam()
        self.assertTrue(dlg.result["fiyat_kdv_dahil"])
        self.assertEqual(D(str(dlg.result["birim_fiyat"])), D("45"))

    def test_uc_adet_hedef_yuz_kayit_cikti(self):
        from invoice_print.builder import build_invoice_print_model

        fiyat = net_tutardan_birim_fiyat(hedef="100", miktar=3, kdv_orani=0, fiyat_kdv_dahil=False)
        fat = SatisFaturasiService.kaydet(
            {"fatura_tarihi": BUGUN, "vade_tarihi": BUGUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
            [{"urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": 3, "birim": "Adet",
              "birim_fiyat": fiyat, "kdv_orani": 0, "fiyat_kdv_dahil": False}],
        )
        self.assertEqual(_k(SatisFaturasiService.toplam(fat.satirlar)["genel_toplam"]), D("100.00"))
        yeniden = SatisFaturasiService.getir(fat.id)
        self.assertEqual(_k(SatisFaturasiService.toplam(yeniden.satirlar)["genel_toplam"]), D("100.00"))
        vm = build_invoice_print_model(fat.id)
        self.assertEqual(_k(vm.genel_toplam), D("100.00"))

    def test_alis_baski_dahil_fiyat_tekrar_kdv_eklemez(self):
        from invoice_print.builder import build_from_kart
        from alis_ui import AlisFaturasiDialog

        dlg = AlisFaturasiDialog(self.root)
        self._goster(dlg)
        for etiket, cari in dlg.tedarikci_map.items():
            if getattr(cari, "id", None) == self.o.ted_id:
                dlg.tedarikci.set(etiket)
                break
        dlg.satirlar = [self._alis_satir_baski()]
        dlg._satir_listesini_yenile()
        self._pompala(dlg)
        vm = build_from_kart(dlg)
        self.assertEqual(_k(vm.genel_toplam), D("4500.00"))
        self.assertEqual(_k(vm.kdv_toplam), D("750.00"))
        dlg.destroy()

    def _alis_satir_baski(self):
        return {
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D("100"), "birim": "Adet",
            "birim_fiyat": D("45"), "iskonto_orani": D("0"), "iskonto_orani_2": D("0"),
            "iskonto_orani_3": D("0"), "kdv_orani": D("20"), "fiyat_kdv_dahil": True,
        }

    def test_satis_iade_klavye_h_d(self):
        from app import SatisIadeFaturasiDialog

        dlg = SatisIadeFaturasiDialog(self.root)
        self._goster(dlg)
        dlg.satirlar = [{
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": "100", "birim": "Adet",
            "birim_satis_fiyati": "10", "kdv_orani": "20", "iskonto_orani": "0",
            "satir_para_birimi": "TRY", "kur": "1", "fiyat_kdv_dahil": False,
        }]
        dlg._satir_listesini_yenile()
        self._pompala(dlg)
        self._satis_fiyat_tus(dlg, "45", "h")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("37.5"))
        self.assertFalse(bool(dlg.satirlar[0].get("fiyat_kdv_dahil")))
        self._satis_fiyat_tus(dlg, "45", "d")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self._satis_fiyat_tus(dlg, "6700", "b")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("67"))
        self._satis_net(dlg, "4500")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        dlg.destroy()

    def test_basili_tus_ikinci_kez_uygulamaz(self):
        from alis_ui import AlisFaturasiDialog

        dlg = AlisFaturasiDialog(self.root)
        self._goster(dlg)
        dlg.satirlar = [{
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D("100"), "birim": "Adet",
            "birim_fiyat": D("10"), "iskonto_orani": D("0"), "iskonto_orani_2": D("0"),
            "iskonto_orani_3": D("0"), "kdv_orani": D("20"), "fiyat_kdv_dahil": False,
        }]
        dlg._satir_listesini_yenile()
        self._pompala(dlg)
        dlg._hucre.duzenle(0, "fiyat")
        self._pompala(dlg)
        editor = dlg._hucre.editor
        editor.delete(0, "end")
        editor.insert(0, "45")
        editor.event_generate("<KeyPress-d>")
        self._pompala(dlg)
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        dlg._hucre.duzenle(0, "fiyat")
        self._pompala(dlg)
        editor = dlg._hucre.editor
        self.assertIsNotNone(editor)
        editor.delete(0, "end")
        editor.insert(0, "45")
        editor.event_generate("<KeyPress-h>")
        self._pompala(dlg)
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        dlg._hucre._fiyat_komut_birak()
        dlg.destroy()

    def test_kilit_ve_kaydetmeden_vazgec(self):
        from alis_ui import AlisFaturasiDialog
        from fiyat_esas_ui import satir_fiyat_komutu

        kayit = AlisFaturasiService.kaydet(
            {"fatura_tarihi": BUGUN, "vade_tarihi": BUGUN, "cari_id": self.o.ted_id, "depo": "ANA DEPO"},
            [{"urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": 100, "birim": "Adet",
              "birim_fiyat": 10, "kdv_orani": 20, "fiyat_kdv_dahil": False}],
        )
        dlg = AlisFaturasiDialog(self.root, fatura=AlisFaturasiService.getir(kayit.id))
        self._goster(dlg)
        self._ortak_tus(dlg, "45", "h")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("37.5"))
        dlg.destroy()
        self.assertEqual(D(str(AlisFaturasiService.getir(kayit.id).satirlar[0].birim_fiyat)), D("10"))
        kilitli = AlisFaturasiDialog(self.root, fatura=AlisFaturasiService.getir(kayit.id))
        self._goster(kilitli)
        kilitli.fatura.onaylandi = True
        with self.assertRaises(ValueError):
            satir_fiyat_komutu(kilitli, 0, "h", "45")
        self.assertEqual(self._fiyat(kilitli.satirlar[0]), D("10"))
        kilitli.destroy()

    def test_sifir_miktar_satiri_korur(self):
        from alis_ui import AlisFaturasiDialog

        dlg = AlisFaturasiDialog(self.root)
        self._goster(dlg)
        dlg.satirlar = [{
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D("0"), "birim": "Adet",
            "birim_fiyat": D("10"), "iskonto_orani": D("0"), "kdv_orani": D("20"),
            "fiyat_kdv_dahil": False,
        }]
        dlg._satir_listesini_yenile()
        self._pompala(dlg)
        self._ortak_tus(dlg, "6700", "b")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("10"))
        dlg.destroy()

    def test_alis_doviz_net_tutar_tl(self):
        from alis_ui import AlisFaturasiDialog

        dlg = AlisFaturasiDialog(self.root)
        self._goster(dlg)
        if not hasattr(dlg, "_doviz_para_birimi"):
            dlg.destroy()
            self.skipTest("Alış faturasında döviz alanı yok")
        dlg._doviz_para_birimi.set("USD")
        dlg._doviz_kur.set("2")
        dlg.satirlar = [{
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D("100"), "birim": "Adet",
            "birim_fiyat": D("20"), "birim_fiyat_doviz": D("10"), "iskonto_orani": D("0"),
            "iskonto_orani_2": D("0"), "iskonto_orani_3": D("0"), "kdv_orani": D("20"),
            "fiyat_kdv_dahil": False,
        }]
        dlg._satir_listesini_yenile()
        self._pompala(dlg)
        self._ortak_tus(dlg, "45", "d")
        self.assertEqual(D(str(dlg.satirlar[0]["birim_fiyat_doviz"])), D("45"))
        self.assertEqual(D(str(dlg.satirlar[0]["birim_fiyat"])), D("90"))
        self.assertTrue(dlg.satirlar[0].get("fiyat_kdv_dahil"))
        self._ortak_net(dlg, "toplam", "9000")
        self.assertEqual(D(str(dlg.satirlar[0]["birim_fiyat"])), D("90"))
        self.assertEqual(_k(AlisFaturasiService.toplam(dlg.satirlar)["genel_toplam"]), D("9000.00"))
        dlg.destroy()


class EkranKaydetTest(_Ekran):
    """Ekranın kendi Kaydet işlemi: 45+H, 45+D, 54+D satırları → yeniden aç."""

    def _satirlar(self, alan):
        return [{
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D("100"), "birim": "Adet",
            alan: D("10"), "iskonto_orani": D("0"), "iskonto_orani_2": D("0"),
            "iskonto_orani_3": D("0"), "kdv_orani": D("20"), "fiyat_kdv_dahil": False,
        } for _ in range(3)]

    def _tus(self, dlg, idx, metin, harf, satis=False):
        if satis:
            from fatura_satir_hucre_edit import fiyat_hucre_duzenle

            fiyat_hucre_duzenle(dlg, idx=idx)
        else:
            dlg._hucre.duzenle(idx, "fiyat")
        self._pompala(dlg)
        editor = dlg._satir_hucre_editor if satis else dlg._hucre.editor
        self.assertIsNotNone(editor)
        editor.delete(0, "end")
        editor.insert(0, metin)
        editor.focus_force()
        self._pompala(dlg, 3)
        editor.event_generate(f"<KeyPress-{harf}>")
        self._pompala(dlg, 3)
        dlg.event_generate(f"<KeyRelease-{harf}>")
        self._pompala(dlg)

    def _akis(self, sinif, servis, model, alan, anahtar, cari_sec, yenile, toplam, satis=False, **yama):
        from sqlalchemy import func, select

        from database.database import get_session

        dlg = sinif(self.root)
        self._goster(dlg)
        cari_sec(dlg)
        dlg.satirlar = self._satirlar(alan)
        getattr(dlg, yenile)()
        self._pompala(dlg)
        for idx, (metin, harf) in enumerate((("45", "h"), ("45", "d"), ("54", "d"))):
            self._tus(dlg, idx, metin, harf, satis)
        for ad, deger in yama.items():
            setattr(dlg, ad, deger)
        dlg.kaydet()
        with get_session() as s:
            kimlik = s.scalar(select(func.max(model.id)))
        self.assertIsNotNone(kimlik, "Ekranın Kaydet işlemi kayıt oluşturmadı")
        if dlg.winfo_exists():
            dlg.destroy()
        kayit = servis.getir(kimlik)
        beklenen = [(D("37.5"), False), (D("45"), True), (D("54"), True)]
        self.assertEqual(
            [(D(str(getattr(s, alan))), bool(s.fiyat_kdv_dahil)) for s in kayit.satirlar], beklenen,
        )
        for satir, (net, kdv, genel) in zip(
            kayit.satirlar, (("3750", "750", "4500"), ("3750", "750", "4500"), ("4500", "900", "5400")),
        ):
            t = toplam([satir])
            self.assertEqual(_k(t["genel_toplam"]), _k(genel))
            self.assertEqual(_k(t["kdv"]), _k(kdv))
            self.assertEqual(_k(t["genel_toplam"] - t["kdv"]), _k(net))
        acik = sinif(self.root, **{anahtar: kayit})
        self._goster(acik)
        self.assertEqual(
            [(self._fiyat(s), bool(s.get("fiyat_kdv_dahil"))) for s in acik.satirlar], beklenen,
        )
        acik.destroy()

    def _ted(self, dlg):
        for etiket, cari in dlg.tedarikci_map.items():
            if getattr(cari, "id", None) == self.o.ted_id:
                dlg.tedarikci.set(etiket)
                return
        self.fail("Tedarikçi listede yok")

    def _mus(self):
        from database.cari_service import CariService

        return CariService.getir(self.o.mus_id)

    def test_alis_faturasi(self):
        from alis_ui import AlisFaturasiDialog
        from database.models.alis_faturasi import AlisFaturasi

        self._akis(AlisFaturasiDialog, AlisFaturasiService, AlisFaturasi, "birim_fiyat", "fatura",
                   self._ted, "_satir_listesini_yenile", AlisFaturasiService.toplam)

    def test_alis_irsaliyesi(self):
        from alis_ui import AlisIrsaliyesiDialog
        from database.models.alis_irsaliyesi import AlisIrsaliyesi

        self._akis(AlisIrsaliyesiDialog, AlisIrsaliyesiService, AlisIrsaliyesi, "birim_fiyat", "irsaliye",
                   self._ted, "_yenile", AlisIrsaliyesiService.toplam)

    def test_verilen_siparis(self):
        from alis_ui import AlisSiparisiDialog
        from database.models.alis_siparisi import AlisSiparisi

        self._akis(AlisSiparisiDialog, AlisSiparisiService, AlisSiparisi, "birim_alis_fiyati", "siparis",
                   self._ted, "_satir_listesini_yenile", AlisSiparisiService.siparis_toplami)

    def test_satis_faturasi(self):
        from app import SatisFaturasiDialog
        from database.models.satis_faturasi import SatisFaturasi

        def toplam(satirlar):
            return SatisFaturasiService.toplam(satirlar)

        gercek = self._satirlar

        def satirlar(_alan):
            return [
                dict(s, birim_satis_fiyati="10", miktar="100", kdv_orani="20", satir_para_birimi="TRY", kur="1")
                for s in gercek("birim_satis_fiyati")
            ]

        self._satirlar = satirlar
        self._akis(SatisFaturasiDialog, SatisFaturasiService, SatisFaturasi, "birim_fiyat", "fatura",
                   lambda d: d._musteri_secildi_callback(self._mus()), "_satir_listesini_yenile", toplam,
                   satis=True, _ilk_kayit_tahsilat_makbuzu=lambda *a, **k: True)

    def test_satis_irsaliyesi(self):
        from database.models.satis_irsaliyesi import SatisIrsaliyesi
        from satis_irsaliyesi_ui import SatisIrsaliyesiDialog

        self._akis(SatisIrsaliyesiDialog, SatisIrsaliyesiService, SatisIrsaliyesi, "birim_fiyat", "irsaliye",
                   lambda d: d._musteri_ata(self._mus()), "satir_listesini_yenile", SatisIrsaliyesiService.toplam)

    def test_alinan_siparis(self):
        from database.models.satis_siparisi import SatisSiparisi
        from satis_siparisi_ui import SatisSiparisiKarti

        gercek = self._satirlar
        self._satirlar = lambda _alan: gercek("birim_fiyat")
        self._akis(SatisSiparisiKarti, SatisSiparisiService, SatisSiparisi, "birim_satis_fiyati", "siparis",
                   lambda d: d._musteri_ata(self._mus()), "satir_listesini_yenile", belge_toplamlari)

    def _satis_dlg(self, **ek):
        from app import SatisFaturasiDialog

        dlg = SatisFaturasiDialog(self.root)
        self._goster(dlg)
        satir = dict(self._satirlar("birim_satis_fiyati")[0], birim_satis_fiyati="10", miktar="100",
                     kdv_orani="20", satir_para_birimi="TRY", kur="1")
        satir.update(ek)
        dlg.satirlar = [satir]
        dlg._satir_listesini_yenile()
        self._pompala(dlg)
        return dlg

    def _bas(self, dlg, metin, harf):
        """Yalnız basış; tuş bırakılmaz."""
        from fatura_satir_hucre_edit import fiyat_hucre_duzenle

        fiyat_hucre_duzenle(dlg, idx=0)
        self._pompala(dlg)
        editor = dlg._satir_hucre_editor
        editor.delete(0, "end")
        editor.insert(0, metin)
        editor.focus_force()
        self._pompala(dlg, 3)
        editor.event_generate(f"<KeyPress-{harf}>")
        self._pompala(dlg)

    def test_satis_faturasi_basili_tus_tek_islem(self):
        dlg = self._satis_dlg()
        self._bas(dlg, "45", "d")
        self.assertEqual((self._fiyat(dlg.satirlar[0]), dlg.satirlar[0]["fiyat_kdv_dahil"]), (D("45"), True))
        self._bas(dlg, "45", "h")  # tuş hâlâ basılı: yeni editörde de uygulanmaz
        self.assertEqual((self._fiyat(dlg.satirlar[0]), dlg.satirlar[0]["fiyat_kdv_dahil"]), (D("45"), True))
        dlg.focus_force()
        dlg.event_generate("<KeyRelease-h>")
        self._pompala(dlg)
        self._bas(dlg, "45", "h")
        self.assertEqual((self._fiyat(dlg.satirlar[0]), dlg.satirlar[0]["fiyat_kdv_dahil"]), (D("37.5"), False))
        dlg.destroy()

    def test_uyaridan_sonra_ilk_basis_yutulmaz(self):
        dlg = self._satis_dlg(miktar="0")
        self._bas(dlg, "6700", "b")  # miktar 0: uyarı; bırakma olayı kutuya gider
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("10"))
        self._bas(dlg, "45", "d")
        self.assertEqual(self._fiyat(dlg.satirlar[0]), D("45"))
        dlg.destroy()

    def test_satis_doviz_satiri(self):
        dlg = self._satis_dlg(satir_para_birimi="USD", kur="2", birim_satis_fiyati="20", birim_fiyat_doviz="10")
        self._satis_fiyat_tus(dlg, "45", "d")
        satir = dlg.satirlar[0]
        self.assertEqual((D(satir["birim_fiyat_doviz"]), D(satir["birim_satis_fiyati"])), (D("45"), D("90")))
        self._satis_net(dlg, "5400")
        satir = dlg.satirlar[0]
        self.assertEqual((D(satir["birim_fiyat_doviz"]), D(satir["birim_satis_fiyati"])), (D("27"), D("54")))
        self.assertTrue(satir["fiyat_kdv_dahil"])
        self._satis_fiyat_tus(dlg, "45", "h")
        self.assertEqual(D(dlg.satirlar[0]["birim_satis_fiyati"]), D("75"))
        self.assertFalse(dlg.satirlar[0]["fiyat_kdv_dahil"])
        dlg.destroy()

    def test_birim_degisimi_esas_ve_toplami_korur(self):
        from fatura_satir_birim_service import alis_satir_birim_degistir, birim_degistir

        for fonk, alan in ((alis_satir_birim_degistir, "birim_fiyat"), (birim_degistir, "birim_satis_fiyati")):
            with self.subTest(fonk=fonk.__name__):
                satir = dict(self._satirlar(alan)[0], miktar=D("120"), fiyat_kdv_dahil=True)
                satir[alan] = D("45")
                yeni = fonk(satir, "Koli")
                self.assertEqual(D(str(yeni["miktar"])), D("10"))
                self.assertEqual(D(str(yeni[alan])), D("540"))
                self.assertTrue(yeni["fiyat_kdv_dahil"])
                t = AlisFaturasiService.toplam([dict(yeni, birim_fiyat=yeni[alan])])
                self.assertEqual(_k(t["genel_toplam"]), D("5400.00"))
                self.assertEqual(b_miktara_bol("5400", yeni["miktar"]), D("540"))


if __name__ == "__main__":
    unittest.main()
