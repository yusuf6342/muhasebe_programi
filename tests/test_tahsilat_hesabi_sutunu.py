"""Tahsilat ayrıntısında Tahsilat hesabı sütunu — geçici test veritabanı, gerçek firma verisi yok."""

from __future__ import annotations

import csv
import json
import os
import tempfile
import tkinter as tk
import unittest
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from tests.stok_test_ortami import StokOrtami

import giris_paneli_ui as gp
from database import giris_ozet_service as go
from database.database import get_session

D = Decimal
BUGUN = date(2026, 12, 24)
DUN = BUGUN - timedelta(days=1)
AY_BAS = date(2026, 12, 1)


class TahsilatHesabiTest(unittest.TestCase):
    def setUp(self):
        from database.models.finans import BankaKarti, FinansHesabi

        self._ayar = tempfile.TemporaryDirectory(prefix="tahsilat_hesap_")
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        self.o = StokOrtami("tahsilat_hesap")
        go.onbellegi_temizle()
        with get_session() as s:
            bk = BankaKarti(banka_adi="TEST BANKASI")
            s.add(bk)
            s.flush()
            hesaplar = {
                "kasa1": FinansHesabi(hesap_adi="MERKEZ KASA", hesap_turu="KASA"),
                "kasa2": FinansHesabi(hesap_adi="ŞUBE KASA", hesap_turu="KASA", hesap_no="K-02"),
                "banka1": FinansHesabi(hesap_adi="TEST BANKASI TL", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                                       banka_karti_id=bk.id, hesap_no="111"),
                "banka2": FinansHesabi(hesap_adi="TEST BANKASI USD", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                                       banka_karti_id=bk.id, hesap_no="222"),
                "pos_a": FinansHesabi(hesap_adi="POS A", hesap_turu="BANKA", alt_hesap_turu="POS",
                                      banka_karti_id=bk.id),
                "pos_b": FinansHesabi(hesap_adi="POS B", hesap_turu="BANKA", alt_hesap_turu="POS",
                                      banka_karti_id=bk.id, aktif=False),
            }
            s.add_all(hesaplar.values())
            s.flush()
            self.h = {k: v.id for k, v in hesaplar.items()}

    def tearDown(self):
        self.o.kapat()
        self._env.stop()
        self._ayar.cleanup()
        go.onbellegi_temizle()

    def fh(self, hesap, tur, tutar, belge, tarih=BUGUN):
        from database.models.finans import FinansHareketi

        with get_session() as s:
            s.add(FinansHareketi(hesap_id=self.h[hesap], tarih=tarih, hareket_turu=tur, belge_no=belge,
                                 tutar=D(str(tutar))))

    def ci(self, tur, belge, tutar, tarih=BUGUN, hesap_adi=None):
        from database.models.cari import CariIslem

        with get_session() as s:
            s.add(CariIslem(cari_id=self.o.mus_id, tarih=tarih, islem_turu=tur, belge_no=belge,
                            borc=D("0"), alacak=D(str(tutar)), hesap_adi=hesap_adi))

    def veri(self):
        # Karma makbuz: nakit iki ayrı kasaya, kart iki POS'a (biri pasif), havale bir bankaya
        self.ci("Tahsilat", "TMK-K", 1150)
        self.fh("kasa1", "TAHSİLAT MAKBUZU", 100, "TMK-K")
        self.fh("kasa2", "TAHSİLAT MAKBUZU", 50, "TMK-K")
        self.fh("pos_a", "POS TAHSİLAT", 600, "TMK-K")
        self.fh("pos_b", "POS TAHSİLAT", 400, "TMK-K")
        self.ci("Tahsilat", "HVL-1", 1900)
        self.fh("banka2", "ALINAN HAVALE", 1900, "HVL-1")
        # POS tutarı ertesi gün bankaya aktarılmış; kart satırı yine POS hesabını göstermeli
        self.fh("pos_a", "VİRMAN ÇIKIŞ", 600, "PVR-1", DUN)
        self.fh("banka1", "VİRMAN GİRİŞ", 600, "PVR-1")
        self.ci("Tahsilat", "POS-D", 275, DUN)
        self.fh("pos_a", "POS TAHSİLAT", 275, "POS-D", DUN)
        # Kasa hareketi yok; kayıtlı hesap adı kartla eşleşiyor / eşleşmiyor
        self.ci("Tahsilat", "THS-E", 325, hesap_adi="MERKEZ KASA")
        self.fh("kasa1", "CARİ TAHSİLAT", 325, "THS-E")
        self.ci("Tahsilat", "THS-Y", 5, hesap_adi="BİLİNMEYEN KASA")
        # Cari satırındaki ad kasayı göstermez; hesabı hareketin kimliği belirler
        self.ci("Tahsilat", "THS-A", 450, hesap_adi="MERKEZ KASA")
        self.fh("kasa2", "CARİ TAHSİLAT", 450, "THS-A")
        # Fatura içi peşin tahsilat: cari satırı yok, hesap fatura tahsilat hareketinden
        self.fh("kasa1", "FATURA TAHSİLATI", 80, "RAY-T1")
        go.onbellegi_temizle()

    def satirlar(self, yontem, tarih=BUGUN):
        t = go.hesapla(tarih, bugun=BUGUN)["tahsilat"]
        return [x for x in t["gercek"] if x["yontem"] == yontem and x["tarih"] == tarih]

    def test_hesap_gercek_hareketten_okunur_ve_toplamlar_degismez(self):
        self.veri()
        nakit = self.satirlar(go.NAKIT)
        kart = self.satirlar(go.KART)
        havale = self.satirlar(go.HAVALE)
        # Aynı belge + yöntemdeki iki kasa bacağı mevcut düzende ayrı satır; her satır kendi kasasını gösterir
        self.assertEqual(sorted((x["belge_no"], gp.tahsilat_hesabi_metni(x), x["tutar"]) for x in nakit), [
            ("RAY-T1", "MERKEZ KASA", D("80.00")),
            ("THS-A", "ŞUBE KASA", D("450.00")),
            ("THS-E", "MERKEZ KASA", D("325.00")),
            ("THS-Y", "Hesap bilgisi yok", D("5.00")),
            ("TMK-K", "MERKEZ KASA", D("100.00")),
            ("TMK-K", "ŞUBE KASA", D("50.00")),
        ])
        self.assertEqual(sorted((x["belge_no"], gp.tahsilat_hesabi_metni(x)) for x in kart),
                         [("TMK-K", "POS A"), ("TMK-K", "POS B")])
        self.assertEqual([gp.tahsilat_hesabi_metni(x) for x in havale], ["TEST BANKASI USD"])
        self.assertEqual(sum((x["tutar"] for x in kart), D("0")), D("1000.00"))
        self.assertEqual(sum((x["tutar"] for x in nakit), D("0")), D("1010.00"))
        # Aylık kapsamda dünkü kart tahsilatı da var; bankaya aktarım kart hesabını değiştirmez
        t = go.hesapla(BUGUN, bugun=BUGUN, dahil={"tahsilat"})["tahsilat"]
        ay_kart = [x for x in t["gercek"] if x["yontem"] == go.KART and AY_BAS <= x["tarih"] <= BUGUN]
        self.assertEqual(sorted(gp.tahsilat_hesabi_metni(x) for x in ay_kart), ["POS A", "POS A", "POS B"])
        self.assertEqual({x["belge_no"] for x in ay_kart}, {"TMK-K", "POS-D"})
        turler = {r["tur"]: r for r in t["turler"]}
        self.assertEqual(turler[go.KART]["bugun"], {"adet": 1, "tutar": D("1000.00")})
        self.assertEqual(turler[go.KART]["ay"]["tutar"], D("1275.00"))
        self.assertEqual(turler[go.NAKIT]["bugun"], {"adet": 5, "tutar": D("1010.00")})
        self.assertEqual(turler[go.HAVALE]["bugun"], {"adet": 1, "tutar": D("1900.00")})
        # Aynı belge iki yöntemde; her liste yalnız kendi hesabını taşır
        karma_nakit = [gp.tahsilat_hesabi_metni(x) for x in nakit if x["belge_no"] == "TMK-K"]
        karma_kart = [gp.tahsilat_hesabi_metni(x) for x in kart if x["belge_no"] == "TMK-K"]
        self.assertEqual(sorted(karma_nakit), ["MERKEZ KASA", "ŞUBE KASA"])
        self.assertEqual(sorted(karma_kart), ["POS A", "POS B"])

    def test_ayni_satirda_birden_cok_hesap_tutariyla_yazilir(self):
        kalem = go._kalem("Tahsilat", 1000, belge_no="X", yontem=go.KART)
        kalem["_hesaplar"] = [(1, "POS A", "", D("600")), (2, "POS B", "", D("300")), (1, "POS A", "", D("100"))]
        liste = [kalem]
        go._tahsilat_hesabi_yaz(liste)
        self.assertEqual(gp.tahsilat_hesabi_metni(kalem), "POS A: 700,00; POS B: 300,00")
        self.assertEqual(kalem["tutar"], D("1000.00"))
        self.assertEqual(len(liste), 1)

    def test_hareketsiz_kayitli_ad(self):
        self.ci("Tahsilat", "THS-B", 40, hesap_adi="MERKEZ KASA")
        self.ci("Tahsilat", "THS-C", 60, hesap_adi="Müşterinin bankası")
        go.onbellegi_temizle()
        sonuc = {x["belge_no"]: gp.tahsilat_hesabi_metni(x) for x in self.satirlar(go.NAKIT)}
        # "MERKEZ KASA" adı kasa hesabıdır; yöntem addan çözülür
        self.assertEqual(sonuc.get("THS-B"), "MERKEZ KASA")
        # Ad hiçbir hesap kartıyla eşleşmiyorsa yöntem metinden gelse de hesap uydurulmaz
        havale = {x["belge_no"]: gp.tahsilat_hesabi_metni(x) for x in self.satirlar(go.HAVALE)}
        self.assertEqual(havale.get("THS-C"), "Hesap bilgisi yok")


class TahsilatHesabiUITest(unittest.TestCase):
    def setUp(self):
        self._ayar = tempfile.TemporaryDirectory(prefix="tahsilat_hesap_ui_")
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        try:
            self.kok = tk.Tk()
        except tk.TclError as hata:
            self._env.stop()
            self.skipTest(f"Tk yok: {hata}")
        self.kok.withdraw()

    def tearDown(self):
        self.kok.destroy()
        self._env.stop()
        self._ayar.cleanup()

    def kalem(self, belge, tutar, hesap, kod=""):
        return {"kaynak": "Tahsilat", "belge_no": belge, "tarih": BUGUN, "cari": "Müşteri", "tutar": D(tutar),
                "yontem": go.KART, "aciklama": hesap, "belge_turu": "tahsilat",
                "tahsilat_hesaplari": [{"id": 1, "ad": hesap, "kod": kod, "tutar": D(tutar)}]}

    def eski_kayit(self, baslik):
        anahtar = gp._ayrinti_tablo_anahtari(baslik)
        yol = gp.ayrinti_ayar_dosyasi(anahtar)
        yol.write_text(json.dumps({
            "sira": ["kaynak", "belge_no", "tarih", "islem_saati", "cari", "tutar", "kapanan_tutar",
                     "acik_kalan_tutar", "vade", "yontem", "aciklama"],
            "kolonlar": {"aciklama": {"genislik": 140, "gorunur": False}, "cari": {"genislik": 200, "gorunur": True}},
        }), encoding="utf-8")

    def test_sutun_yeri_eski_ayar_arama_siralama_csv(self):
        baslik = f"{go.KART} — {BUGUN:%d.%m.%Y}–{BUGUN:%d.%m.%Y}"
        self.eski_kayit(baslik)
        kalemler = [self.kalem("P-1", "275", "POS B"), self.kalem("P-2", "1150", "Yapı Kredi POS", "YK-9"),
                    self.kalem("P-3", "10", "POS A")]
        p = gp.AyrintiPenceresi(self.kok, baslik, kalemler)
        gorunen = list(p.tablo["displaycolumns"])
        self.assertEqual(gorunen[gorunen.index("cari") + 1], "tahsilat_hesabi")
        self.assertEqual(gorunen[gorunen.index("tahsilat_hesabi") + 1], "tutar")
        self.assertEqual(p.tablo.heading("tahsilat_hesabi", "text"), "Tahsilat hesabı")
        # Eski kişisel ayar korunur
        self.assertNotIn("aciklama", gorunen)
        self.assertEqual(int(p.tablo.column("cari", "width")), 200)
        # Hesap adıyla ve hesap koduyla arama
        p._arama.insert(0, "yapı kredi")
        p._arama_uygula()
        self.assertEqual([k["belge_no"] for k in p._kalemler], ["P-2"])
        p._arama.delete(0, "end")
        p._arama.insert(0, "yk-9")
        p._arama_uygula()
        self.assertEqual([k["belge_no"] for k in p._kalemler], ["P-2"])
        p._arama.delete(0, "end")
        p._arama_uygula()
        p._hesap_sirala()
        self.assertEqual([gp.tahsilat_hesabi_metni(k) for k in p._kalemler], ["POS A", "POS B", "Yapı Kredi POS"])
        self.assertIn("▲", p.tablo.heading("tahsilat_hesabi", "text"))
        # Satır kimliği sütun sırasından bağımsız
        self.assertEqual(p._iid_kalem[p.tablo.get_children()[0]]["belge_no"], "P-3")
        iid = p.tablo.get_children()[0]
        p.tablo.selection_set(iid)
        acilan = []
        with patch("belge_onizleme_ui.hareket_belgeyi_ac", side_effect=lambda *_a, **_k: acilan.append(_a) or True):
            p._secili_belgeyi_ac()
        self.assertEqual(acilan[0][1:], ("Tahsilat", "P-3"))
        # Aylık başlık aynı sütunu kullanır
        ay = gp.AyrintiPenceresi(self.kok, f"{go.KART} — 01.12.2026–24.12.2026", kalemler)
        self.assertIn("tahsilat_hesabi", list(ay.tablo["displaycolumns"]))
        ay.destroy()
        yol = os.path.join(self._ayar.name, "kart.csv")
        with patch("giris_paneli_ui.filedialog.asksaveasfilename", return_value=yol), \
                patch("giris_paneli_ui.messagebox.showinfo"):
            p.csv_kaydet()
        with open(yol, encoding="utf-8-sig") as f:
            satirlar = list(csv.reader(f, delimiter=";"))
        ix = satirlar[0].index("Tahsilat hesabı")
        self.assertEqual(satirlar[0][ix - 1], "Cari / banka")
        self.assertEqual([s[ix] for s in satirlar[1:4]], ["POS A", "POS B", "Yapı Kredi POS"])
        # Kullanıcı sütunu gizlerse kayıt korunur; yeniden açılışta geri gelmez
        ayar = p._ayar
        ayar["kolonlar"]["tahsilat_hesabi"]["gorunur"] = False
        p._ayar_uygula(ayar)
        p.destroy()
        yeniden = gp.AyrintiPenceresi(self.kok, baslik, kalemler)
        self.assertNotIn("tahsilat_hesabi", list(yeniden.tablo["displaycolumns"]))
        yeniden.destroy()

    def test_diger_listelerde_sutun_yok(self):
        p = gp.AyrintiPenceresi(self.kok, "Net satış — bugün", [])
        self.assertNotIn("tahsilat_hesabi", list(p.tablo["displaycolumns"]))
        self.assertNotIn("tahsilat_hesabi", p._csv_sira())
        p.destroy()
        self.assertFalse(gp.tahsilat_hesabi_listesi_mi(f"{go.ODEME_KART} — bugün"))
        self.assertTrue(gp.tahsilat_hesabi_listesi_mi(f"{go.NAKIT} — 01.12.2026–24.12.2026"))
        self.assertTrue(gp.tahsilat_hesabi_listesi_mi(f"{go.HAVALE} — 24.12.2026–24.12.2026"))


if __name__ == "__main__":
    unittest.main()
