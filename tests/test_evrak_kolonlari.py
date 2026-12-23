"""Evrak satır kolonları ve Kolon Ayarları (altı ekran + iki iade ekranı).

Çalıştırma: .venv\\Scripts\\python.exe -m unittest tests.test_evrak_kolonlari -v
İzole SQLite ve geçici ayar klasörü; canlı veriye ve gerçek kolon tercihlerine yazılmaz.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import tempfile
import time
from decimal import Decimal
from unittest.mock import patch

import fatura_satir_kolon_prefs as kp
from tests.test_fiyat_esas_bhd import AlisFaturasiService, D, _Ekran
from tests.test_fiyat_komut_klavye import FiyatKomutKlavyeTest


def _sayi(metin) -> Decimal:
    m = re.search(r"-?[\d.]+(?:,\d+)?", str(metin))
    return D(m.group().replace(".", "").replace(",", "."))


# mantıksal alan -> ekranın kendi kolon kimliği
ORTAK = {"isk_h": "iskonto_tutar", "isk_d": "iskonto_tutar_dahil", "matrah": "matrah", "kdv": "kdv_tutar",
         "net_h": "net_birim_haric", "net_d": "net_birim", "toplam": "toplam"}


class _Kolon(_Ekran):
    _bekle = FiyatKomutKlavyeTest._bekle
    _ileti = FiyatKomutKlavyeTest._ileti
    _tus = FiyatKomutKlavyeTest._tus
    _birak = FiyatKomutKlavyeTest._birak

    _durum = FiyatKomutKlavyeTest._durum

    def setUp(self):
        super().setUp()
        self.u = ctypes.windll.user32
        self._durum(numlock=True)
        self._ayar = tempfile.TemporaryDirectory()
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()

    def tearDown(self):
        self._durum(numlock=False)
        super().tearDown()
        self._env.stop()
        self._ayar.cleanup()

    def ekranlar(self):
        from alis_iade_ui import AlisIadeFaturasiPenceresi
        from alis_ui import AlisFaturasiDialog, AlisIrsaliyesiDialog, AlisSiparisiDialog
        from app import SatisFaturasiDialog, SatisIadeFaturasiDialog
        from satis_irsaliyesi_ui import SatisIrsaliyesiDialog
        from satis_siparisi_ui import SatisSiparisiKarti

        return (
            (AlisFaturasiDialog, "birim_fiyat", "_satir_listesini_yenile", ORTAK, "_alis_kolon_ayarlari_ac"),
            (AlisIrsaliyesiDialog, "birim_fiyat", "_yenile", {**ORTAK, "toplam": "tutar"}, "kolon_ayarlari_ac"),
            (AlisSiparisiDialog, "birim_alis_fiyati", "_satir_listesini_yenile", {**ORTAK, "toplam": "tutar"},
             "kolon_ayarlari_ac"),
            (SatisFaturasiDialog, "birim_satis_fiyati", "_satir_listesini_yenile", ORTAK, "_fatura_kolon_ayarlari_ac"),
            (SatisIrsaliyesiDialog, "birim_fiyat", "satir_listesini_yenile", ORTAK, "kolon_ayarlari_ac"),
            (SatisSiparisiKarti, "birim_fiyat", "satir_listesini_yenile", {**ORTAK, "matrah": "net"},
             "kolon_ayarlari_ac"),
            (SatisIadeFaturasiDialog, "birim_satis_fiyati", "_satir_listesini_yenile", ORTAK,
             "_fatura_kolon_ayarlari_ac"),
            (AlisIadeFaturasiPenceresi, "birim_fiyat", "_satirlari_ciz",
             {**ORTAK, "matrah": "net_tutar", "net_h": "net_fiyat"}, "kolon_ayarlari_ac"),
        )

    def satir(self, alan, fiyat="45", dahil=True, isk="0", miktar="10"):
        return {
            "urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D(miktar), "birim": "Adet", alan: D(fiyat),
            "iskonto_orani": D(isk), "iskonto_orani_2": D("0"), "iskonto_orani_3": D("0"), "kdv_orani": D("20"),
            "satir_para_birimi": "TRY", "kur": "1", "fiyat_kdv_dahil": dahil,
        }

    def tablo(self, d):
        return getattr(d, "satir_tablosu", None) or d.tablo

    def ac(self, sinif, alan, yenile, **kw):
        d = sinif(self.root)
        self._goster(d)
        d.satirlar = [self.satir(alan, **kw)]
        getattr(d, yenile)()
        self._pompala(d)
        return d

    def kodu(self, d):
        for e in kp.MALI_EKRANLAR:
            if tuple(self.tablo(d)["columns"]) == tuple(k for k, *_ in kp.FATURA_SATIR_KOLON_TANIM[e]):
                if e not in (kp.EKRAN_ALIS_IADE,):
                    return e
        return kp.EKRAN_ALIS_IADE


class EvrakKolonTest(_Kolon):
    def test_kolonlar_ayarda_ve_hesap_ornekleri(self):
        """Her görünen kolon ayar listesinde; A, B ve 45+H örnekleri aynı sonuçta."""
        ornekler = (
            (dict(), ("0", "0", "375", "75", "37.5", "45", "450")),
            (dict(isk="10"), ("37.5", "45", "337.5", "67.5", "33.75", "40.5", "405")),
            (dict(fiyat="37.5", dahil=False), ("0", "0", "375", "75", "37.5", "45", "450")),
            (dict(fiyat="37.5", dahil=False, isk="10"), ("37.5", "45", "337.5", "67.5", "33.75", "40.5", "405")),
        )
        for sinif, alan, yenile, harita, ayar_ac in self.ekranlar():
            with self.subTest(ekran=sinif.__name__):
                d = self.ac(sinif, alan, yenile)
                t = self.tablo(d)
                pencere = getattr(d, ayar_ac)()
                self.assertEqual(set(pencere._satirlar), set(t["columns"]))
                basliklar = [t.heading(k, "text") for k in t["columns"] if k != "sec"]
                self.assertEqual(len(basliklar), len(set(basliklar)), "Aynı başlık iki kolonda")
                pencere.destroy()
                gorunen = set(t["displaycolumns"])
                self.assertTrue({harita["isk_h"], harita["matrah"], harita["kdv"]} <= gorunen)
                self.assertFalse({"iskonto_tutar_dahil", "fiyat_esasi"} & gorunen)
                for ek, beklenen in ornekler:
                    d.satirlar = [self.satir(alan, **ek)]
                    getattr(d, yenile)()
                    okunan = tuple(_sayi(t.set("0", harita[k])) for k in
                                   ("isk_h", "isk_d", "matrah", "kdv", "net_h", "net_d", "toplam"))
                    self.assertEqual(okunan, tuple(D(b) for b in beklenen), ek)
                    self.assertEqual("dahil" in t.set("0", "fiyat_esasi").lower(), ek.get("dahil", True))
                d.destroy()

    def test_gizle_tasi_genislik_kalici_ve_vazgec(self):
        for sinif, alan, yenile, harita, ayar_ac in self.ekranlar():
            with self.subTest(ekran=sinif.__name__):
                d = self.ac(sinif, alan, yenile, isk="10")
                t = self.tablo(d)
                onceki = (tuple(t["displaycolumns"]), tuple(t.item("0", "values")))
                veri = [dict(s) for s in d.satirlar]
                p = getattr(d, ayar_ac)()  # Vazgeç: hiçbir şey değişmez
                p._satirlar[harita["kdv"]][0].set(False)
                p._tasi("fiyat", -1)
                p.destroy()
                self.assertEqual(tuple(t["displaycolumns"]), onceki[0])

                p = getattr(d, ayar_ac)()
                p._satirlar[harita["matrah"]][0].set(False)
                p._satirlar["iskonto_tutar_dahil"][0].set(True)
                p._satirlar["fiyat"][1].set(173)
                yer = p._sira.index("fiyat")
                for _ in range(yer - 2):
                    p._tasi("fiyat", -1)
                p._uygula_kaydet()
                self._pompala(d)
                self.assertNotIn(harita["matrah"], t["displaycolumns"])
                self.assertEqual(int(t.column("fiyat", "width")), 173)
                self.assertEqual(tuple(t.item("0", "values")), onceki[1], "Görünüm değişikliği hücre değerini bozdu")
                self.assertEqual(d.satirlar, veri)
                duzen = tuple(t["displaycolumns"])
                d.destroy()

                d = self.ac(sinif, alan, yenile, isk="10")
                t = self.tablo(d)
                self.assertEqual(tuple(t["displaycolumns"]), duzen)
                self.assertEqual(int(t.column("fiyat", "width")), 173)
                p = getattr(d, ayar_ac)()
                p._varsayilan()
                p._uygula_kaydet()
                self._pompala(d)
                self.assertEqual(tuple(t["displaycolumns"]), onceki[0])
                d.destroy()

    def test_eski_tercih_korunur_yeni_alanlar_bir_kez_gelir(self):
        eski = ["kod", "ad", "miktar", "toplam", "fiyat", "iskonto", "kdv", "net_birim", "barkod"]
        yol = kp.ayar_dosyasi(kp.EKRAN_ALIS)
        yol.parent.mkdir(parents=True, exist_ok=True)
        yol.write_text(json.dumps({
            "sira": eski,
            "kolonlar": {k: {"genislik": 141, "gorunur": k not in ("barkod", "net_birim")} for k in eski},
        }), encoding="utf-8")
        a = kp.ayarlari_yukle(kp.EKRAN_ALIS)
        self.assertEqual([k for k in a["sira"] if k in eski], eski)
        self.assertFalse(a["kolonlar"]["barkod"]["gorunur"])
        self.assertFalse(a["kolonlar"]["net_birim"]["gorunur"])
        self.assertEqual(a["kolonlar"]["toplam"]["genislik"], 141)
        for k in ("iskonto_tutar", "matrah", "kdv_tutar"):
            self.assertTrue(a["kolonlar"][k]["gorunur"], k)
        for k in ("iskonto_tutar_dahil", "fiyat_esasi", "net_birim_haric", "para_birimi", "kur"):
            self.assertFalse(a["kolonlar"][k]["gorunur"], k)
        a["kolonlar"]["matrah"]["gorunur"] = False
        kp.ayarlari_kaydet(kp.EKRAN_ALIS, a)
        self.assertFalse(kp.ayarlari_yukle(kp.EKRAN_ALIS)["kolonlar"]["matrah"]["gorunur"])

    def test_surukleme_genisligi_kaydedilir(self):
        from alis_ui import AlisIrsaliyesiDialog

        d = self.ac(AlisIrsaliyesiDialog, "birim_fiyat", "_yenile")
        t = d.satir_tablosu
        t.xview_moveto(0)
        self._pompala(d)
        x = int(t.column("kod", "width"))
        y = next(y for y in range(2, 40) if t.identify_region(x, y) == "separator")
        t.event_generate("<ButtonPress-1>", x=x, y=y)
        t.event_generate("<B1-Motion>", x=x + 40, y=y)
        t.event_generate("<ButtonRelease-1>", x=x + 40, y=y)
        self._bekle(d, 0.6)
        self.assertGreater(kp.ayarlari_yukle(kp.EKRAN_ALIS_IRSALIYE)["kolonlar"]["kod"]["genislik"], x + 20)
        d.destroy()

    def test_maliyet_yetkisizde_listede_yok(self):
        from alis_iade_ui import AlisIadeFaturasiPenceresi

        with patch("alis_iade_ui.maliyet_izinli", return_value=False):
            d = AlisIadeFaturasiPenceresi(self.root)
        p = d.kolon_ayarlari_ac()
        self.assertNotIn("maliyet", p._satirlar)
        p.destroy()
        d.destroy()


class DuzenDegisinceDuzenlemeTest(_Kolon):
    """Fiyat kolonu sona taşınmış ve ekran dışındayken gerçek editör."""

    def _duzen(self, kod, toplam):
        a = kp.varsayilan_ayarlar(kod)
        a["sira"] = [k for k in a["sira"] if k not in ("fiyat", toplam)] + [toplam, "fiyat"]
        a["kolonlar"]["fiyat"]["genislik"] = 160
        for k in ("miktar", "matrah", "net"):
            if k in a["kolonlar"]:
                a["kolonlar"][k]["gorunur"] = False
        kp.ayarlari_kaydet(kod, a)

    def test_bhd_ve_satir_toplami_alti_ekran(self):
        from fatura_satir_hucre_edit import fiyat_hucre_duzenle

        kodlar = (kp.EKRAN_ALIS, kp.EKRAN_ALIS_IRSALIYE, kp.EKRAN_ALIS_SIPARIS, kp.EKRAN_SATIS,
                  kp.EKRAN_SATIS_IRSALIYE, kp.EKRAN_SATIS_SIPARIS)
        for (sinif, alan, yenile, harita, _ac), kod in zip(self.ekranlar(), kodlar):
            with self.subTest(ekran=sinif.__name__):
                self._duzen(kod, harita["toplam"])
                d = self.ac(sinif, alan, yenile, fiyat="10", dahil=False)
                satis = kod == kp.EKRAN_SATIS
                editor = (lambda: d._satir_hucre_editor) if satis else (lambda: d._hucre.editor)
                fiyat_hucre_duzenle(d, idx=0) if satis else d._hucre.duzenle(0, "fiyat")
                self._bekle(d)
                self.assertIsNotNone(editor(), "Taşınan fiyat hücresinde editör açılmadı")
                editor().focus_force()
                self._bekle(d, 0.05)
                for yaz, fiyat, dahil in (("45h", "37.5", False), ("45d", "45", True), ("90b", "9", True)):
                    self._tus(d, yaz)
                    s = d.satirlar[0]
                    self.assertEqual(self._fiyat(s), D(fiyat), yaz)
                    self.assertEqual(bool(s["fiyat_kdv_dahil"]), dahil, yaz)
                    self.assertEqual(D(str(s["miktar"])), D("10"))
                    self.assertEqual(D(str(s["iskonto_orani"])), D("0"))
                if satis:
                    self._satis_net(d, "450")
                else:
                    self._ortak_net(d, harita["toplam"], "450")
                self.assertEqual(self._fiyat(d.satirlar[0]), D("45"))
                self.assertEqual(_sayi(self.tablo(d).set("0", harita["toplam"])), D("450"))
                d.destroy()

    def test_gizli_kolon_belge_toplamini_degistirmez_kaydet_ac(self):
        from sqlalchemy import func, select

        from alis_ui import AlisFaturasiDialog
        from database.database import get_session
        from database.models.alis_faturasi import AlisFaturasi

        self._duzen(kp.EKRAN_ALIS, "toplam")
        d = self.ac(AlisFaturasiDialog, "birim_fiyat", "_satir_listesini_yenile", isk="10")
        self.assertEqual(d._alis_net_toplam, D("405.00"))
        p = d._alis_kolon_ayarlari_ac()
        for k in ("iskonto", "iskonto_tutar", "kdv", "kdv_tutar", "toplam"):
            p._satirlar[k][0].set(False)
        p._uygula_kaydet()
        self._pompala(d)
        d._toplamlari_guncelle()
        self.assertEqual(d._alis_net_toplam, D("405.00"))
        for etiket, cari in d.tedarikci_map.items():
            if getattr(cari, "id", None) == self.o.ted_id:
                d.tedarikci.set(etiket)
        self.assertTrue(d._kaydet_kapatmadan())
        with get_session() as s:
            kimlik = s.scalar(select(func.max(AlisFaturasi.id)))
        d.destroy()
        f = AlisFaturasiService.getir(kimlik)
        self.assertEqual(AlisFaturasiService.toplam(f.satirlar)["genel_toplam"], D("405.00"))
        acik = AlisFaturasiDialog(self.root, fatura=f)
        self._goster(acik)
        self.assertEqual(_sayi(acik.satir_tablosu.set("0", "matrah")), D("337.5"))
        self.assertNotIn("toplam", acik.satir_tablosu["displaycolumns"])
        acik.destroy()


del FiyatKomutKlavyeTest

if __name__ == "__main__":
    import unittest

    unittest.main()
