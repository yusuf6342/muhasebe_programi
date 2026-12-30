"""Alış siparişi → irsaliye / fatura aktarımı kabul testleri (izole veritabanı)."""

from __future__ import annotations

import sys
import threading
import tkinter as tk
import unittest
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from sqlalchemy import func, select  # noqa: E402

from database import alis_siparis_aktarim_service as akt  # noqa: E402
from database.alis_faturasi_service import AlisFaturasiService as F, MukerrerTedarikciFaturaHatasi  # noqa: E402
from database.alis_irsaliyesi_service import AlisIrsaliyesiService as I  # noqa: E402
from database.alis_siparisi_service import AlisSiparisiService as S  # noqa: E402
from database.database import get_session  # noqa: E402
from database.models.alis_faturasi import AlisFaturasi  # noqa: E402
from database.models.cari import Cari  # noqa: E402
from stok_test_ortami import StokOrtami  # noqa: E402

GUN = date(2026, 12, 17)


def satir(miktar=10, fiyat=100, kod="U001", birim="Adet", kdv=0, **ek):
    return {"urun_kodu": kod, "urun_adi": "Test Ürün", "miktar": D(str(miktar)), "birim": birim,
            "birim_alis_fiyati": D(str(fiyat)), "kdv_orani": D(str(kdv)), **ek}


class AktarimTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("aktarim")
        self.addCleanup(self.o.kapat)

    def siparis(self, satirlar=None, odemeler=(), **ek):
        v = {"siparis_tarihi": GUN, "termin_tarihi": GUN + timedelta(days=5), "cari_id": self.o.ted_id, **ek}
        return S.getir(S.kaydet(v, satirlar or [satir()], list(odemeler)).id)

    def secim(self, sip, hedef, miktar=None, yol=None):
        adaylar = akt.aktarim_adaylari(sip.id, hedef)["adaylar"]
        if yol:
            adaylar = [a for a in adaylar if a["yol"] == yol]
        if miktar is not None:
            adaylar = [dict(a, bu_belge_miktar=D(str(miktar))) for a in adaylar]
        return akt.hedef_satirlari(adaylar, hedef)

    def irsaliye(self, sip, satirlar, **ek):
        return I.getir(I.kaydet({"irsaliye_tarihi": GUN, "cari_id": sip.cari_id, "siparis_id": sip.id,
                                 "giris_depo": "ANA DEPO", **ek}, satirlar).id)

    def fatura(self, sip, satirlar, fid=None, **ek):
        v = {"fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": sip.cari_id, "siparis_id": sip.id,
             "depo": "ANA DEPO", **ek}
        return F.getir(F.kaydet(v, satirlar, fid).id)

    def takip(self, sip, i=0):
        s = sorted(S.getir(sip.id).satirlar, key=lambda x: x.id)[i]
        return akt.siparis_takibi(sip.id)["satirlar"][s.id]

    def bakiye(self):
        from database.cari_service import CariService

        return D(str(CariService.musteri_bakiyeleri_toplu([self.o.ted_id]).get(self.o.ted_id, 0)))

    def fatura_sayisi(self):
        with get_session() as s:
            return s.scalar(select(func.count(AlisFaturasi.id)))

    def test_yedi_satir_tam_aktarim(self):
        ornek = [(50, "Metre", 19), (20, "Metre", 40), (100, "Metre", "20.5"), (10, "Adet", 40),
                 (10, "Adet", 35), (60, "Metre", 90), (60, "Adet", 200)]
        satirlar = []
        for n, (m, b, f) in enumerate(ornek):
            self.o.urun_ekle(f"K{n}", f"Kablo {n}", birim=b)
            satirlar.append(satir(m, f, f"K{n}", b))
        sip = self.siparis(satirlar)
        hedef = self.secim(sip, "fatura")
        self.assertEqual(len(hedef), 7)
        self.assertTrue(all(h["stok_id"] and h["kdv_orani"] == 0 for h in hedef))
        self.assertEqual(F.toplam(hedef)["genel_toplam"], D("21950.00"))
        self.assertEqual((self.fatura_sayisi(), self.o.hareket_sayisi(), self.bakiye()), (0, 0, 0))
        f = self.fatura(sip, hedef)
        self.assertEqual(F.toplam(f.satirlar)["genel_toplam"], D("21950.00"))
        self.assertEqual(f.odeme_tutari, 0)
        self.assertIsNone(f.tedarikci_fatura_no)
        self.assertNotEqual(f.fatura_no, sip.siparis_no)
        self.assertEqual({s.siparis_satiri_id for s in f.satirlar}, {s.id for s in sip.satirlar})
        F.onayla(f.id)
        self.assertEqual(abs(self.bakiye()), D("21950.00"))
        self.assertEqual(self.o.lot_toplam(kod="K0"), 50)
        self.assertEqual(self.o.lot_deger(kod="K0"), 950)
        t = akt.siparis_takibi(sip.id)
        self.assertEqual((t["teslim_durumu"], t["fatura_durumu"]), ("Tamamı Teslim Alındı", "Tamamı Faturalandı"))

    def test_on_birim_zinciri(self):
        sip = self.siparis()
        irs = self.irsaliye(sip, self.secim(sip, "irsaliye", 4))
        t = self.takip(sip)
        self.assertEqual((self.o.lot_toplam(), t["kalan_teslim"], t["kalan_fatura"]), (4, 6, 10))
        self.assertEqual(akt.siparis_takibi(sip.id)["fatura_durumu"], "Faturalanmadı")
        adaylar = akt.aktarim_adaylari(sip.id, "fatura")["adaylar"]
        self.assertEqual([(a["yol"], a["kalan_miktar"]) for a in adaylar], [("irsaliye", 4), ("dogrudan", 6)])
        with self.assertRaisesRegex(ValueError, "irsaliyede bekliyor"):
            self.fatura(sip, [dict(self.secim(sip, "fatura", yol="dogrudan")[0], miktar=D(7))])
        f1 = self.fatura(sip, self.secim(sip, "fatura", yol="irsaliye"))
        self.assertEqual(f1.satirlar[0].irsaliye_satiri_id, irs.satirlar[0].id)
        F.onayla(f1.id)
        t = self.takip(sip)
        self.assertEqual((self.o.lot_toplam(), t["teslim"], t["kalan_fatura"]), (4, 4, 6))
        f2 = self.fatura(sip, self.secim(sip, "fatura"))
        F.onayla(f2.id)
        t = self.takip(sip)
        self.assertEqual((self.o.lot_toplam(), t["faturalanan"], t["dogrudan"], t["kalan_teslim"], t["kalan_fatura"]),
                         (10, 10, 6, 0, 0))
        for h in ("irsaliye", "fatura"):
            self.assertEqual(akt.aktarim_adaylari(sip.id, h)["adaylar"], [])
        s = sip.satirlar[0]
        with self.assertRaises(ValueError):
            self.irsaliye(sip, [{"siparis_satiri_id": s.id, "urun_kodu": "U001", "urun_adi": "T", "miktar": 1,
                                 "birim": "Adet", "birim_fiyat": 100}])
        self.assertEqual([(b["tur"], b["id"]) for b in akt.bagli_belgeler(sip.id)],
                         [("irsaliye", irs.id), ("fatura", f1.id), ("fatura", f2.id)])
        self.assertEqual(akt.kaynak_siparisleri(f1.satirlar), [sip.id])
        with self.assertRaises(ValueError):
            I.iptal_et(irs.id)

    def test_rezervasyon_duzeltme_iptal_silme(self):
        from database.fatura_kalici_sil_service import kalici_sil

        sip = self.siparis()
        tam = self.secim(sip, "fatura")
        f = self.fatura(sip, tam, aktarim_istegi="istek-1", tedarikci_fatura_no="TF1")
        sonuc = akt.aktarim_adaylari(sip.id, "fatura")
        self.assertEqual(sonuc["adaylar"], [])
        self.assertIn("onaysız", sonuc["neden"])
        t = self.takip(sip)
        self.assertEqual((t["ayrilan"], t["faturalanan"], t["teslim"]), (10, 0, 0))
        with self.assertRaisesRegex(ValueError, "zaten kaydedildi"):
            self.fatura(sip, tam, aktarim_istegi="istek-1")
        f = self.fatura(sip, [dict(tam[0], miktar=D(6))], f.id, row_version=f.row_version, tedarikci_fatura_no="TF1")
        self.assertEqual(self.takip(sip)["fatura_aktarilabilir"], 4)
        kalan = self.secim(sip, "fatura")
        with self.assertRaises(MukerrerTedarikciFaturaHatasi):
            self.fatura(sip, kalan, tedarikci_fatura_no="TF1")
        f2 = self.fatura(sip, kalan, tedarikci_fatura_no="TF2")
        self.assertEqual(S.getir(sip.id).durum, "FATURALI")
        F.iptal_et(f2.id)
        self.assertEqual(self.takip(sip)["fatura_aktarilabilir"], 4)
        kalici_sil("ALIS", f.id, neden="test")
        self.assertEqual(self.takip(sip)["fatura_aktarilabilir"], 10)
        self.assertEqual(S.getir(sip.id).durum, "AÇIK")
        self.assertEqual(self.o.lot_toplam(), 0)

    def test_birim_iskonto_kdv_ve_ayni_urun(self):
        sip = self.siparis([
            satir(2, 120, birim="Koli", kdv=20, iskonto_orani=10, iskonto_orani_2=5, iskonto_orani_3=2,
                  fiyat_kdv_dahil=True),
            satir(5, 10),
        ])
        irs = self.irsaliye(sip, self.secim(sip, "irsaliye"))
        self.assertEqual(self.o.lot_toplam(), 29)
        hedef = self.secim(sip, "fatura")
        self.assertEqual(len({h["siparis_satiri_id"] for h in hedef}), 2)
        koli = next(h for h in hedef if h["birim"] == "Koli")
        self.assertEqual((koli["iskonto_orani_2"], koli["iskonto_orani_3"], koli["kdv_orani"], koli["fiyat_kdv_dahil"],
                          koli["birim_carpani"]), (5, 2, 20, True, 12))
        beklenen = S.siparis_toplami(sip.satirlar)["genel_toplam"]
        self.assertAlmostEqual(float(I.toplam(irs.satirlar)["genel_toplam"]), float(beklenen), delta=0.02)
        f = self.fatura(sip, hedef)
        self.assertAlmostEqual(float(F.toplam(f.satirlar)["genel_toplam"]), float(beklenen), delta=0.02)
        self.assertEqual(self.o.lot_toplam(), 29)
        from database.alis_faturasi_service import onay_hatalari

        self.assertTrue(onay_hatalari(cari=f.cari, satirlar=list(f.satirlar), fatura_tarihi=GUN, vade_tarihi=GUN,
                                      depo=""))

    def test_siparis_duzenleme_ve_secim_sinirlari(self):
        sip = self.siparis([satir(10), satir(3)])
        aday = akt.aktarim_adaylari(sip.id, "fatura")["adaylar"][0]
        for m in (0, -1, 11, "1.00001"):
            with self.assertRaises(ValueError):
                akt.secimi_dogrula([dict(aday, bu_belge_miktar=D(str(m)))])
        s1, s2 = sorted(sip.satirlar, key=lambda x: x.id)
        self.fatura(sip, [akt.hedef_satirlari([dict(aday, bu_belge_miktar=D(4))], "fatura")[0]])
        v = {"siparis_tarihi": GUN, "termin_tarihi": GUN, "cari_id": self.o.ted_id}
        with self.assertRaisesRegex(ValueError, "silinemez"):
            S.kaydet(v, [satir(3, satir_id=s2.id)], [], sip.id)
        with self.assertRaisesRegex(ValueError, "altına"):
            S.kaydet(v, [satir(3, satir_id=s1.id)], [], sip.id)
        S.kaydet(v, [satir(8, satir_id=s1.id), satir(2)], [], sip.id)
        g = S.getir(sip.id)
        k = next(x for x in g.satirlar if x.id == s1.id)
        self.assertEqual((k.miktar, k.faturalanan_miktar, len(g.satirlar)), (8, 4, 2))
        # irsaliye düzenlemesi satır kimliğini korur
        irs = self.irsaliye(g, [dict(self.secim(g, "irsaliye")[0], miktar=D(2))])
        iid = irs.satirlar[0].id
        I.kaydet({"irsaliye_tarihi": GUN, "cari_id": g.cari_id, "siparis_id": g.id, "giris_depo": "ANA DEPO"},
                 [{"satir_id": iid, "siparis_satiri_id": s1.id, "urun_kodu": "U001", "urun_adi": "T", "miktar": 3,
                   "birim": "Adet", "birim_fiyat": 100, "kdv_orani": 0}], irs.id)
        self.assertEqual(I.getir(irs.id).satirlar[0].id, iid)
        self.assertEqual(self.o.lot_toplam(), 7)
        self.assertEqual(self.takip(g)["teslim_aktarilabilir"], 1)
        I.iptal_et(irs.id)
        self.assertEqual((self.o.lot_toplam(), self.takip(g)["teslim_aktarilabilir"]), (4, 4))

    def _yaris(self, *isler):
        akt.sema_hazirla()
        F._schema_hazirla()
        engel = threading.Barrier(len(isler))
        sonuc = []

        def kos(fn):
            engel.wait()
            try:
                fn()
                sonuc.append(True)
            except Exception as hata:  # noqa: BLE001
                sonuc.append(hata)

        th = [threading.Thread(target=kos, args=(fn,)) for fn in isler]
        [t.start() for t in th]
        [t.join(60) for t in th]
        return sonuc

    def test_eszamanli_aktarim(self):
        sip = self.siparis()
        tam = self.secim(sip, "fatura")
        fv = {"fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": sip.cari_id, "siparis_id": sip.id, "depo": "ANA DEPO"}
        r = self._yaris(lambda: F.kaydet(dict(fv), tam), lambda: F.kaydet(dict(fv), tam))
        self.assertEqual(r.count(True), 1, r)
        self.assertEqual((self.fatura_sayisi(), self.o.lot_toplam()), (1, 10))
        sip2 = self.siparis()
        fv2 = dict(fv, siparis_id=sip2.id)
        iv = {"irsaliye_tarihi": GUN, "cari_id": sip2.cari_id, "siparis_id": sip2.id, "giris_depo": "ANA DEPO"}
        fs, iss = self.secim(sip2, "fatura"), self.secim(sip2, "irsaliye")
        r = self._yaris(lambda: F.kaydet(fv2, fs), lambda: I.kaydet(iv, iss))
        self.assertEqual(r.count(True), 1, r)
        self.assertEqual(self.o.lot_toplam(), 20)

    def test_ekran_akisi(self):
        import alis_siparis_aktarim_ui as ui
        import alis_ui

        sip = self.siparis(odemeler=[{"odeme_tarihi": GUN, "tutar": D(200), "odeme_sekli": "NAKİT / KASA",
                                      "hesap": "KASA"}], teslim_depo="DEPO 2", aciklama="Not", valor_gun=15)
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        acilan = []
        self._tek = False

        def bekle(parent, dlg):
            if isinstance(dlg, ui.AlisAktarimSecimDialog):
                k = next(iter(dlg._adaylar))
                m = str(int(min(D(4), dlg._adaylar[k]["kalan_miktar"])))
                dlg.miktar_ata(k, m)
                dlg.miktar_giris.delete(0, "end")
                dlg.miktar_giris.insert(0, m)
                if self._tek:
                    for diger in list(dlg._adaylar)[1:]:
                        dlg.degistir(diger)
                dlg.onayla()
            else:
                acilan.append(dlg)
                self._islem(dlg)
            return dlg

        with patch.object(ui, "_bekle", bekle), patch("alis_ui.messagebox.showerror") as hata:
            form = alis_ui.AlisSiparisiDialog(root, siparis=sip)
            form.geometry("980x580")
            form.update()
            for ad in ("irsaliye", "fatura", "bagli"):
                b = form.aktarim_btn[ad]
                self.assertTrue(b.winfo_ismapped())
                self.assertLessEqual(b.winfo_x() + b.winfo_width(), form.winfo_width())

            def incele(d):
                self.assertIsInstance(d, alis_ui.AlisFaturasiDialog)
                self.assertIsNone(d.fatura)
                self.assertEqual(d.satirlar[0]["miktar"], 4)
                self.assertEqual(d.depo.get(), "DEPO 2")
                self.assertEqual(d.girdiler["aciklama"].get(), "Not")
                self.assertEqual(d.girdiler["vade_gunu"].get(), "15")
                self.assertEqual(d.girdiler["tedarikci_fatura_no"].get(), "")
                self.assertEqual(d.girdiler["fatura_tarihi"].get(), date.today().strftime("%d.%m.%Y"))
                self.assertEqual(d.odemeler, [])
                d.destroy()

            self._islem = incele
            form.aktar("fatura")
            self.assertEqual((len(acilan), self.fatura_sayisi(), self.o.hareket_sayisi()), (1, 0, 0))

            def kaydet_irs(d):
                self.assertIsInstance(d, alis_ui.AlisIrsaliyesiDialog)
                self.assertIsNone(d.irsaliye)
                d.kaydet()

            self._islem = kaydet_irs
            form.aktar("irsaliye")
            self.assertEqual(self.o.lot_toplam("DEPO 2"), 4)
            self.assertIn("Kısmi Teslim Alındı", form._ilerleme_lbl.cget("text"))

            # kaydedilmemiş değişiklik: vazgeç
            form.girdiler["aciklama"].insert("end", "2")
            with patch("alis_ui.messagebox.askyesno", return_value=False):
                form.aktar("fatura")
            self.assertEqual(len(acilan), 2)
            form.girdiler["valor_gun"].delete(0, "end")
            form.girdiler["valor_gun"].insert(0, "x")
            with patch("alis_ui.messagebox.askyesno", return_value=True), patch("alis_ui.messagebox.showwarning"):
                form.aktar("fatura")
            self.assertEqual(len(acilan), 2)
            form.girdiler["valor_gun"].delete(0, "end")
            form.girdiler["valor_gun"].insert(0, "15")

            def kaydet_fat(d):
                self.assertTrue(d.satirlar[0]["irsaliye_satiri_id"])
                self.assertTrue(d.kaydet())
                d.destroy()

            self._islem = kaydet_fat
            self._tek = True
            with patch("alis_ui.messagebox.askyesno", return_value=True), \
                    patch("database.lot_barkod_service.LotBarkodService.alis_faturasi_sonrasi", return_value=None):
                form.aktar("fatura")
            self.assertEqual((self.fatura_sayisi(), self.o.lot_toplam("DEPO 2")), (1, 4))
            # tahmini bakiye: 400 gerçekleşen + 600 açık - 200 avans
            from alis_ui import para_goster

            self.assertEqual(abs(form.mevcut_borc), 400)
            self.assertEqual(form.girdiler["yeni_bakiye"].get(), para_goster(form.mevcut_borc + 400))
            self._tek = False
            form.destroy()

            # Alt+S ve Alt+I aynı kontrolleri kullanır
            with get_session() as s:
                cari = s.get(Cari, self.o.ted_id)
            fd = alis_ui.AlisFaturasiDialog(root, cari=cari)
            with patch("fatura_siparis_secim_ui.fatura_icin_siparis_sec", return_value=sip.id):
                fd._alis_siparisten_getir()
                self.assertEqual(sum(x["miktar"] for x in fd.satirlar), 4)
                fd._alis_siparisten_getir()
                self.assertEqual(sum(x["miktar"] for x in fd.satirlar), 6)
                with patch("alis_ui.messagebox.showinfo") as bilgi:
                    fd._alis_siparisten_getir()
                    bilgi.assert_called_once()
            self.assertEqual(sum(x["miktar"] for x in fd.satirlar), 6)
            fd.destroy()
            irs = I.getir(next(b["id"] for b in akt.bagli_belgeler(sip.id) if b["tur"] == "irsaliye"))
            fd = alis_ui.AlisFaturasiDialog(root, cari=cari)
            with patch("fatura_irsaliye_secim_ui.fatura_icin_irsaliye_sec", return_value=irs.id), \
                    patch("alis_ui.messagebox.showinfo") as bilgi:
                fd._alis_irsaliyeden_getir()
                bilgi.assert_called_once()
            self.assertEqual(fd.satirlar, [])
            fd.destroy()
            hata.assert_not_called()

    def test_liste_ve_secim_vazgecme(self):
        import alis_siparis_aktarim_ui as ui
        import app

        kaynak = Path(app.__file__).read_text(encoding="utf-8")
        self.assertIn('text="İrsaliyeye Aktar", command=lambda: aktar("irsaliye")', kaynak)
        self.assertIn('text="Faturaya Aktar", command=lambda: aktar("fatura")', kaynak)
        sip = self.siparis()
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        d = ui.AlisAktarimSecimDialog(root, baslik="x", aciklama="y",
                                      adaylar=akt.aktarim_adaylari(sip.id, "fatura")["adaylar"], hedef="fatura")
        k = next(iter(d._adaylar))
        for m in ("0", "-2", "11"):
            with self.assertRaises(ValueError):
                d.miktar_ata(k, m)
        d.secimi_kaldir()
        with patch.object(ui.messagebox, "showerror") as hata:
            d.onayla()
            hata.assert_called_once()
        d.vazgec()
        self.assertIsNone(d.result)
        self.assertEqual(self.takip(sip)["fatura_aktarilabilir"], 10)
        self.assertEqual(S.listele()[0]["fatura_durumu"], "Faturalanmadı")


if __name__ == "__main__":
    unittest.main()
