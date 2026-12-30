"""Sarf tüketim fişi kabul testleri (izole veritabanı)."""

from __future__ import annotations

import sys
import tempfile
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from sqlalchemy import func, select  # noqa: E402

from database import muhasebe_entegrasyon as me  # noqa: E402
from database import sarf_tuketim_service as srv  # noqa: E402
from database.database import get_session  # noqa: E402
from database.models.sarf_tuketim import DURUM_IPTAL, DURUM_ONAYLI, DURUM_TASLAK, SarfTuketimKatmani  # noqa: E402
from database.models.stok import Depo, StokBirim, StokHareketi, StokKarti, StokLotu  # noqa: E402
from database.stok_service import SARF_TUKETIM_CIKIS, StokService  # noqa: E402
from stok_test_ortami import StokOrtami  # noqa: E402

GERCEK_HOOK = me.muhasebe_hook
ALIS = date(2026, 3, 1)
GUN = date(2026, 3, 10)


class SarfTuketimTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("sarf")
        self.addCleanup(self.o.kapat)
        self.sid = self.o.urun_ekle("S001", "Koli Bandı", kart_turu="Sarf Malzeme", barkod="8690000000017")
        with get_session() as s:
            self.depo = s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO"))
            self.ticari = s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == "U001"))
            s.add(StokBirim(stok_id=self.sid, birim_adi="Koli", carpan=D("12")))

    def veri(self, **ek):
        return {"fis_tarihi": GUN, "depo_id": self.depo, "kullanim_yeri": "Sevkiyat/Paketleme", **ek}

    def satir(self, miktar, birim="Adet", sid=None):
        return {"stok_id": sid or self.sid, "birim": birim, "miktar": D(str(miktar))}

    def gider(self):
        from database.gelir_gider_kaynak import gelir_gider_ozeti

        o = gelir_gider_ozeti(date(2026, 3, 1), date(2026, 3, 31))
        return o, [g for g in o["gider_kayitlari"] if g["kaynak"] == "sarf_tuketim"]

    def sayac(self):
        from database.models.cari import CariIslem
        from database.models.finans import FinansHareketi
        from database.models.satis_faturasi import SatisFaturasi

        with get_session() as s:
            return tuple(s.scalar(select(func.count()).select_from(m)) for m in (CariIslem, FinansHareketi, SatisFaturasi))

    def test_akis_fifo_ve_iptal(self):
        self.o.alis(10, 5, ALIS, kod="S001")
        self.o.alis(90, 8, date(2026, 3, 2), kod="S001")
        once = self.sayac()
        hareket = self.o.hareket_sayisi()
        deger = self.o.lot_deger(kod="S001")

        fid = srv.taslak_kaydet(self.veri(), [self.satir(20)])
        f = srv.getir(fid)
        self.assertEqual(f["fis_no"], "STF-2026-000001")
        self.assertEqual(f["durum"], DURUM_TASLAK)
        self.assertTrue(f["tahmini"])
        self.assertEqual(f["toplam_maliyet"], D("130.00"))
        self.assertEqual(self.o.hareket_sayisi(), hareket)
        self.assertEqual(self.gider()[1], [])

        srv.onayla(fid, surum=f["surum"])
        f = srv.getir(fid)
        self.assertEqual(f["durum"], DURUM_ONAYLI)
        self.assertEqual(f["toplam_maliyet"], D("130.00"))
        self.assertEqual(self.o.lot_toplam(kod="S001"), D("80"))
        self.assertEqual(self.o.hareket_bakiye(kod="S001"), D("80"))
        self.assertEqual(self.o.hareket_sayisi(SARF_TUKETIM_CIKIS), 2)
        self.assertEqual(self.sayac(), once)
        with self.assertRaises(srv.SarfDurumHatasi):
            srv.onayla(fid)
        with self.assertRaises(srv.SarfDurumHatasi):
            srv.taslak_kaydet(self.veri(), [self.satir(1)], fid)
        self.assertEqual(self.o.hareket_sayisi(SARF_TUKETIM_CIKIS), 2)

        ozet, g = self.gider()
        self.assertEqual([x["net"] for x in g], [D("130.00")])
        self.assertEqual(ozet["O"], D("130.00"))
        self.assertEqual(srv.sarf_stok_degeri()["deger"], D("640.00"))

        from database import stok_rapor_service as rs

        with get_session() as s:
            env = StokService.fifo_envanter_degerleri(s, GUN)[(self.sid, self.depo)]
            hid = s.scalar(select(StokHareketi.id).where(StokHareketi.hareket_turu == SARF_TUKETIM_CIKIS))
            self.assertEqual(s.scalar(select(func.count(SarfTuketimKatmani.id))), 2)
        self.assertEqual((env["miktar"], env["deger"]), (D("80"), D("640")))
        self.assertEqual(rs.degerleme(tarih=GUN)["toplam_maliyet"], D("640.00"))
        self.assertFalse([r for r in rs.tutarlilik_kontrolu()["satirlar"] if "STF-" in str(r)])
        self.assertEqual(rs.satis_ozeti(date(2026, 3, 1), date(2026, 3, 31)), {})
        self.assertEqual(StokService.belge_bul(f["fis_no"], SARF_TUKETIM_CIKIS), ("sarf_tuketim", fid))
        import stok_evrak_ac

        with patch("sarf_tuketim_ui.sarf_fisi_ac", return_value=True) as ac:
            self.assertTrue(stok_evrak_ac.ac_stok_hareket_evragi(None, hid))
            ac.assert_called_once_with(None, fid, belge_no=f["fis_no"])

        with self.assertRaises(ValueError):
            srv.iptal(fid, " ")
        self.assertTrue(srv.iptal(fid, "Yanlış miktar"))
        self.assertFalse(srv.iptal(fid, "Tekrar"))
        self.assertEqual(self.o.lot_toplam(kod="S001"), D("100"))
        self.assertEqual(self.o.lot_deger(kod="S001"), deger)
        self.assertEqual(self.o.hareket_sayisi(), hareket)
        self.assertEqual(srv.getir(fid)["durum"], DURUM_IPTAL)
        self.assertEqual(srv.getir(fid)["iptal_nedeni"], "Yanlış miktar")
        self.assertEqual(self.gider()[1], [])

    def test_dogrulamalar_ve_birim(self):
        self.o.alis(100, 2, ALIS, kod="S001")
        self.assertEqual([k.id for k in srv.malzeme_ara("8690000000017")], [self.sid])
        self.assertEqual(srv.malzeme_ara("Test Ürün"), [])
        with self.assertRaisesRegex(ValueError, "Malzeme türünde değil"):
            srv.taslak_kaydet(self.veri(), [self.satir(1, sid=self.ticari)])
        with self.assertRaises(ValueError):
            srv.taslak_kaydet(self.veri(), [self.satir(0)])

        fid = srv.taslak_kaydet(self.veri(), [self.satir(60), self.satir(4, "Koli")])
        with self.assertRaisesRegex(ValueError, "satır 1, 2"):
            srv.onayla(fid)
        self.assertEqual(self.o.hareket_sayisi(SARF_TUKETIM_CIKIS), 0)
        self.assertEqual(srv.getir(fid)["durum"], DURUM_TASLAK)

        srv.onayla(fid, veriler=self.veri(), satirlar=[self.satir(2, "Koli"), self.satir(6)])
        f = srv.getir(fid)
        self.assertEqual(f["satirlar"][0]["temel_miktar"], D("24"))
        self.assertEqual(f["satirlar"][0]["birim_maliyet"], D("24"))
        self.assertEqual(f["toplam_maliyet"], D("60.00"))
        self.assertEqual(self.o.lot_toplam(kod="S001"), D("70"))

        v = self.veri(istek_anahtari="abc")
        a = srv.onayla(veriler=v, satirlar=[self.satir(1)])
        with self.assertRaises(srv.SarfDurumHatasi):
            srv.onayla(veriler=v, satirlar=[self.satir(1)])
        self.assertEqual(srv.getir(a)["fis_no"], "STF-2026-000002")
        self.assertEqual(self.o.lot_toplam(kod="S001"), D("69"))

        with get_session() as s:
            s.get(StokKarti, self.sid).aktif = False
        with self.assertRaisesRegex(ValueError, "pasif"):
            srv.taslak_kaydet(self.veri(), [self.satir(1)])
        with get_session() as s:
            s.get(StokKarti, self.sid).aktif = True
            for lot in s.scalars(select(StokLotu).where(StokLotu.stok_id == self.sid)):
                lot.birim_maliyet = 0
        fid2 = srv.taslak_kaydet(self.veri(), [self.satir(1)])
        self.assertIsNone(srv.getir(fid2)["toplam_maliyet"])
        with self.assertRaisesRegex(ValueError, "maliyeti bilinmiyor"):
            srv.onayla(fid2)
        self.assertEqual(self.o.lot_toplam(kod="S001"), D("69"))

    def _muhasebe(self, yontem):
        from database.models.firma import Firma
        from database.models.genel_muhasebe import HesapPlani
        from database.muhasebelestirme_service import MuhasebelestirmeService as M

        p = patch("database.muhasebe_entegrasyon.muhasebe_hook", GERCEK_HOOK)
        p.start()
        self.addCleanup(p.stop)
        with get_session() as s:
            firma = s.scalar(select(Firma.id))
            for kod, ad, tur in (("150.01.0001", "Malzeme", "Aktif"), ("770.01.0001", "Genel Yönetim", "Gider")):
                s.add(HesapPlani(firma_id=firma, hesap_kodu=kod, hesap_adi=ad, hesap_seviyesi=3, hesap_turu=tur,
                                 borc_toplam=0, alacak_toplam=0, aktif=True))
        M.ayar_kaydet(gm_kullan=True, varsayilan="sonradan", turler={"sarf_tuketim": yontem})
        return M

    def _fisler(self, fid):
        from database.models.genel_muhasebe import MuhasebeFisi

        with get_session() as s:
            return [[(x.hesap_kodu, D(str(x.borc)), D(str(x.alacak))) for x in f.satirlar]
                    for f in s.scalars(select(MuhasebeFisi).where(
                        MuhasebeFisi.kaynak_turu == "sarf_tuketim", MuhasebeFisi.kaynak_id == fid))]

    def test_otomatik_muhasebe(self):
        self.o.alis(100, 3, ALIS, kod="S001")
        self._muhasebe("otomatik")
        fid = srv.taslak_kaydet(self.veri(), [self.satir(20)])
        with self.assertRaisesRegex(ValueError, "Hesap Ayarları"):
            srv.onayla(fid)
        self.assertEqual(self.o.lot_toplam(kod="S001"), D("100"))
        self.assertEqual(srv.getir(fid)["durum"], DURUM_TASLAK)
        srv.hesap_ayarlari_kaydet({"stok": "150.01.0001", "gider": "770.01.0001"})
        srv.onayla(fid)
        self.assertEqual(self._fisler(fid), [[("770.01.0001", D("60"), D("0")), ("150.01.0001", D("0"), D("60"))]])
        self.assertEqual(srv.getir(fid)["muhasebe"], "Muhasebeleştirildi")
        srv.iptal(fid, "Düzeltme")
        self.assertEqual(self._fisler(fid), [])
        self.assertEqual(self.o.lot_toplam(kod="S001"), D("100"))

        with get_session() as s:
            s.get(StokKarti, self.sid).muhasebe_alis_kodu = "770.01.0001"
        f2 = srv.onayla(veriler=self.veri(), satirlar=[self.satir(5)])
        self.assertEqual(self._fisler(f2), [])
        self.assertEqual(srv.getir(f2)["muhasebe"], "Muhasebe dışı")
        self.assertEqual(self.gider()[1], [])

    def test_sonradan_muhasebe(self):
        from database.models.genel_muhasebe import MuhasebeBelgeDurumu

        self.o.alis(100, 3, ALIS, kod="S001")
        M = self._muhasebe("sonradan")
        fid = srv.onayla(veriler=self.veri(), satirlar=[self.satir(20)])
        self.assertEqual(srv.getir(fid)["muhasebe"], "Bekliyor")
        self.assertEqual(self._fisler(fid), [])
        srv.hesap_ayarlari_kaydet({"stok": "150.01.0001", "gider": "770.01.0001"})
        with get_session() as s:
            did = s.scalar(select(MuhasebeBelgeDurumu.id).where(
                MuhasebeBelgeDurumu.evrak_turu == "sarf_tuketim", MuhasebeBelgeDurumu.kaynak_id == fid))
        self.assertEqual(M.muhasebelestir([did])["basarili"], 1)
        M.muhasebelestir([did])
        self.assertEqual(len(self._fisler(fid)), 1)
        self.assertEqual(self.o.hareket_sayisi(SARF_TUKETIM_CIKIS), 1)

    def test_form_ve_cikti(self):
        import sarf_tuketim_cikti as cikti
        import sarf_tuketim_ui as ui

        self.o.alis(100, 3, ALIS, kod="S001")
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        w = ui.SarfFisiPenceresi(root)
        ui._yaz(w.tarih_e, "10.03.2026")
        w._malzeme_bagla(self.sid)
        ui._yaz(w.miktar_e, "20")
        w._giris_enter()
        self.assertEqual(len(w.satirlar), 1)
        self.assertEqual(w.toplam_lbl.cget("text"), "60,00")
        w.kaydet()
        fid = w.fis["id"]
        self.assertEqual(w.fis["durum"], DURUM_TASLAK)
        with tempfile.TemporaryDirectory() as t:
            import fitz

            pdf = cikti.pdf_olustur(srv.getir(fid), Path(t) / "a.pdf")
            with fitz.open(pdf) as d:
                metin = d[0].get_text()
            for parca in ("SARF TÜKETİM FİŞİ", "TASLAK", "STF-2026-000001", "Düzenleyen", "Teslim Alan", "60,00"):
                self.assertIn(parca, metin)
            uzun = srv.getir(fid)
            uzun["satirlar"] = uzun["satirlar"] * 120
            pdf = cikti.pdf_olustur(uzun, Path(t) / "b.pdf")
            with fitz.open(pdf) as d:
                self.assertGreater(len(d), 1)
                self.assertIn("Malzeme Adı", d[1].get_text())
        with patch("sarf_tuketim_ui.messagebox.askyesno", return_value=True) as sor:
            w.onayla()
            self.assertEqual(sor.call_count, 1)
        self.assertEqual(w.fis["durum"], DURUM_ONAYLI)
        self.assertEqual(str(w.dugmeler["onayla"].cget("state")), "disabled")
        self.assertEqual(str(w.tarih_e.cget("state")), "disabled")
        self.assertEqual(self.o.lot_toplam(kod="S001"), D("80"))
        w.kapat()


if __name__ == "__main__":
    unittest.main()
