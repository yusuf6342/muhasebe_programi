"""B/H/D: açık fiyat editöründe Windows tuş iletileriyle (WM_KEYDOWN/WM_KEYUP) çalışma.

event_generate NumLock gibi durum bitlerini taşımaz; bu testler Tk'nin gerçek Windows
klavye yolunu kullanır. İletiler yalnız bu sürecin test penceresine gönderilir.
İzole SQLite; canlı firma verisine yazılmaz.

Çalıştırma: .venv\\Scripts\\python.exe -m unittest tests.test_fiyat_komut_klavye -v
"""

from __future__ import annotations

import ctypes
import sys
import time
import unittest
from decimal import Decimal

from tests.test_fiyat_esas_bhd import (
    D,
    AlisFaturasiService,
    _Ekran,
    _k,
)

WM_KEYDOWN, WM_KEYUP = 0x0100, 0x0101
VK_SHIFT, VK_NUMLOCK = 0x10, 0x90


@unittest.skipUnless(sys.platform == "win32", "Windows tuş iletileri gerekir")
class FiyatKomutKlavyeTest(_Ekran):
    def setUp(self):
        super().setUp()
        self.u = ctypes.windll.user32
        self._durum(numlock=True)

    def tearDown(self):
        self._durum(numlock=False)
        super().tearDown()

    def _durum(self, *, numlock: bool, shift: bool = False):
        """Yalnız bu iş parçacığının klavye durumu; sistemin NumLock'u değişmez."""
        dizi = (ctypes.c_ubyte * 256)()
        dizi[VK_NUMLOCK] = 1 if numlock else 0
        dizi[VK_SHIFT] = 0x80 if shift else 0
        self.u.SetKeyboardState(ctypes.byref(dizi))

    def _bekle(self, w, sure=0.15):
        bitis = time.time() + sure
        while time.time() < bitis:
            w.update()
            time.sleep(0.005)

    def _ileti(self, w, vk, msg, tekrar=False):
        lp = 1 | (self.u.MapVirtualKeyW(vk, 0) << 16)
        if msg == WM_KEYUP:
            lp |= 0xC0000000
        elif tekrar:
            lp |= 0x40000000
        self.u.PostMessageW(ctypes.c_void_p(w.winfo_id()), msg, vk, ctypes.c_long(lp - (1 << 32) if lp >> 31 else lp))

    def _tus(self, dlg, metin, *, birak=True):
        for ch in metin:
            odak = dlg.focus_get()
            self.assertIsNotNone(odak, "Klavye odağı yok")
            self._ileti(odak, ord(ch.upper()), WM_KEYDOWN)
            self._bekle(dlg, 0.05)
            if birak:
                self._birak(dlg, ch)

    def _birak(self, dlg, ch):
        self._ileti(dlg.focus_get() or dlg, ord(ch.upper()), WM_KEYUP)
        self._bekle(dlg, 0.05)

    def _alis(self, fiyat="10", miktar="2"):
        from alis_ui import AlisFaturasiDialog

        dlg = AlisFaturasiDialog(self.root)
        self._goster(dlg)
        for etiket, cari in dlg.tedarikci_map.items():
            if getattr(cari, "id", None) == self.o.ted_id:
                dlg.tedarikci.set(etiket)
        dlg.satirlar = [{
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D(miktar), "birim": "Adet",
            "birim_fiyat": D(fiyat), "iskonto_orani": D("0"), "iskonto_orani_2": D("0"),
            "iskonto_orani_3": D("0"), "kdv_orani": D("20"), "fiyat_kdv_dahil": False,
        }]
        dlg._satir_listesini_yenile()
        self._bekle(dlg)
        return dlg

    def _tikla(self, dlg, kolon="fiyat"):
        """Hücreye fareyle tıklanır; editörü programın kendi bağı açar."""
        t = dlg.satir_tablosu
        x, y, w, h = t.bbox(t.get_children()[0], kolon)
        t.event_generate("<ButtonPress-1>", x=x + w // 2, y=y + h // 2)
        t.event_generate("<ButtonRelease-1>", x=x + w // 2, y=y + h // 2)
        self._bekle(dlg, 0.35)
        self.assertIsNotNone(dlg._hucre.editor, "Tıklama fiyat editörünü açmadı")
        dlg._hucre.editor.focus_force()
        self._bekle(dlg, 0.05)

    def _kontrol(self, dlg, metin, dahil, net=None, kdv=None, genel=None):
        editor = dlg._hucre.editor
        self.assertIsNotNone(editor, "Komuttan sonra fiyat editörü açık kalmadı")
        self.assertEqual(dlg._hucre._konum, (0, "fiyat"))
        self.assertIs(dlg.focus_get(), editor)
        self.assertEqual(Decimal(editor.get().replace(",", ".")), D(metin))
        self.assertEqual(bool(dlg.satirlar[0]["fiyat_kdv_dahil"]), dahil)
        if genel:
            t = AlisFaturasiService.toplam(dlg.satirlar)
            self.assertEqual(
                (_k(t["genel_toplam"] - t["kdv"]), _k(t["kdv"]), _k(t["genel_toplam"])),
                (_k(net), _k(kdv), _k(genel)),
            )

    def test_alis_faturasi_h_d_b(self):
        dlg = self._alis()
        self._tikla(dlg)
        self._tus(dlg, "45")  # açılışta seçili eski fiyatın yerine yazılır
        self.assertEqual(dlg._hucre.editor.get(), "45")
        self._tus(dlg, "h")
        self._kontrol(dlg, "37.5", False, "75", "15", "90")
        self._tus(dlg, "45d")
        self._kontrol(dlg, "45", True, "75", "15", "90")
        self._tus(dlg, "d")  # sayı seçiliyken: fiyat artmaz, harf yazılmaz
        self._kontrol(dlg, "45", True, "75", "15", "90")
        self._tus(dlg, "90b")  # dahil esas korunur
        self._kontrol(dlg, "45", True, "75", "15", "90")
        self._tus(dlg, "h")
        self._tus(dlg, "90b")  # hariç esas korunur
        self._kontrol(dlg, "45", False, "90", "18", "108")
        dlg.destroy()

    def test_buyuk_harf_numlock_kapali_ve_basili_tutma(self):
        dlg = self._alis()
        self._tikla(dlg)
        self._tus(dlg, "45")
        self._durum(numlock=True, shift=True)
        self._tus(dlg, "h")
        self._kontrol(dlg, "37.5", False)
        self._durum(numlock=False)
        self._tus(dlg, "45")
        self._tus(dlg, "h", birak=False)
        for _ in range(6):  # basılı tutma: tekrar iletileri yeni editöre gelir
            self._ileti(dlg.focus_get(), ord("H"), WM_KEYDOWN, tekrar=True)
            self._bekle(dlg, 0.04)
        self._kontrol(dlg, "37.5", False, "75", "15", "90")
        self.assertFalse(dlg._satir_ici_giris.acik_mi(), "Odak ürün giriş satırına kaydı")
        self._birak(dlg, "h")
        self._bekle(dlg, 0.3)
        self._kontrol(dlg, "37.5", False)
        dlg.destroy()

    def test_aciklamada_harf_yazilir(self):
        dlg = self._alis()
        dlg._hucre.duzenle(0, "aciklama")
        dlg._hucre.editor.focus_force()
        self._bekle(dlg)
        self._tus(dlg, "bhd")
        self.assertEqual(dlg._hucre.editor.get(), "bhd")
        self.assertEqual(D(str(dlg.satirlar[0]["birim_fiyat"])), D("10"))
        dlg.destroy()

    def test_kaydet_dugmesi_ve_yeniden_acma(self):
        from sqlalchemy import func, select

        from alis_ui import AlisFaturasiDialog
        from database.database import get_session
        from database.models.alis_faturasi import AlisFaturasi

        dlg = self._alis()
        self._tikla(dlg)
        self._tus(dlg, "45d")
        b = dlg.kaydet_btn._canvas  # oval düğme tıklamayı çizim alanından alır
        self._bekle(dlg)
        for olay in ("<Enter>", "<ButtonPress-1>", "<ButtonRelease-1>"):  # fiyat editörü açıkken
            b.event_generate(olay, x=b.winfo_width() // 2, y=b.winfo_height() // 2)
        self._bekle(dlg, 0.5)
        with get_session() as s:
            kimlik = s.scalar(select(func.max(AlisFaturasi.id)))
        self.assertIsNotNone(kimlik, "Kaydet düğmesi kayıt oluşturmadı")
        dlg.destroy()
        acik = AlisFaturasiDialog(self.root, fatura=AlisFaturasiService.getir(kimlik))
        self._goster(acik)
        self._bekle(acik)
        self._tikla(acik)
        self._kontrol(acik, "45", True, "75", "15", "90")
        acik.destroy()

    def _baglanti(self, dlg, editor_al, ac):
        """Diğer ekranlar: yalnız klavye bağlantısı (45+H, 45+D, 90+B)."""
        self._goster(dlg)
        ac()
        self._bekle(dlg)
        editor_al().focus_force()
        self._bekle(dlg, 0.05)
        for yaz, fiyat, dahil in (("45h", "37.5", False), ("45d", "45", True), ("90b", "45", True)):
            self._tus(dlg, yaz)
            self.assertEqual(self._fiyat(dlg.satirlar[0]), D(fiyat))
            self.assertEqual(bool(dlg.satirlar[0]["fiyat_kdv_dahil"]), dahil)
            self.assertEqual(Decimal(editor_al().get().replace(",", ".")), D(fiyat))
            self.assertIs(dlg.focus_get(), editor_al())
        dlg.destroy()

    def _satir(self, alan):
        return {
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": "2", "birim": "Adet", alan: "10",
            "iskonto_orani": "0", "iskonto_orani_2": "0", "iskonto_orani_3": "0", "kdv_orani": "20",
            "satir_para_birimi": "TRY", "kur": "1", "fiyat_kdv_dahil": False,
        }

    def test_diger_bes_ekran(self):
        from alis_ui import AlisIrsaliyesiDialog, AlisSiparisiDialog
        from app import SatisFaturasiDialog
        from fatura_satir_hucre_edit import fiyat_hucre_duzenle
        from satis_irsaliyesi_ui import SatisIrsaliyesiDialog
        from satis_siparisi_ui import SatisSiparisiKarti

        for sinif, alan, yenile in (
            (AlisIrsaliyesiDialog, "birim_fiyat", "_yenile"),
            (AlisSiparisiDialog, "birim_alis_fiyati", "_satir_listesini_yenile"),
            (SatisIrsaliyesiDialog, "birim_fiyat", "satir_listesini_yenile"),
            (SatisSiparisiKarti, "birim_fiyat", "satir_listesini_yenile"),
            (SatisFaturasiDialog, "birim_satis_fiyati", "_satir_listesini_yenile"),
        ):
            with self.subTest(ekran=sinif.__name__):
                dlg = sinif(self.root)
                self._goster(dlg)
                dlg.satirlar = [self._satir(alan)]
                getattr(dlg, yenile)()
                if sinif is SatisFaturasiDialog:
                    self._baglanti(dlg, lambda: dlg._satir_hucre_editor, lambda: fiyat_hucre_duzenle(dlg, idx=0))
                else:
                    self._baglanti(dlg, lambda: dlg._hucre.editor, lambda: dlg._hucre.duzenle(0, "fiyat"))


if __name__ == "__main__":
    unittest.main()
