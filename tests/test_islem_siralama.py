"""İşlem listelerinde en yeni tarih/saat üstte — izole kontroller."""
from __future__ import annotations

import csv
import os
import tempfile
import tkinter as tk
import unittest
from datetime import date, datetime, time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from database.islem_siralama import (
    kalemleri_sirala, kayitlari_sirala, saniye_coz, sinirli_liste, sonraki_siralama,
)

G = date(2026, 12, 29)


def k(i, tarih=G, saat=None, **ek):
    return {"id": i, "tarih": tarih, "islem_saati": saat, **ek}


def ids(liste):
    return [x["id"] for x in liste]


class OrtakSiraTest(unittest.TestCase):
    def test_gun_ay_yil_metin_degil(self):
        liste = [k(1, "28.12.2026", "23:00"), k(2, "29.12.2026", "09:00"), k(3, "31.01.2027", "08:00"),
                 k(4, "01.02.2027", "07:00"), k(5, "30.12.2025", "23:59")]
        self.assertEqual(ids(kayitlari_sirala(liste)), [4, 3, 2, 1, 5])
        self.assertEqual(ids(kayitlari_sirala([k(1, saat="9:30"), k(2, saat="10:00")])), [2, 1])

    def test_saniye_ve_yuksek_hassasiyet(self):
        self.assertEqual(ids(kayitlari_sirala([k(9, saat="10:00:05"), k(1, saat="10:00:40")])), [1, 9])
        self.assertEqual(ids(kayitlari_sirala([k(9, saat=time(10, 0, 0, 1)), k(1, saat=time(10, 0, 0, 2))])), [1, 9])
        self.assertEqual(saniye_coz("10:00"), saniye_coz("10:00:00"))

    def test_bilinmeyen_ve_gece_yarisi(self):
        liste = [k(1, saat=None), k(2, saat="00:00"), k(3, saat="bozuk"), k(4, None, "12:00"),
                 k(5, date(2026, 12, 28), "23:00"), k(6, None)]
        self.assertEqual(ids(kayitlari_sirala(liste)), [2, 3, 1, 5, 6, 4])
        self.assertEqual(ids(kayitlari_sirala(liste, azalan=False)), [5, 2, 3, 1, 6, 4])

    def test_esitlik_kararli_ve_kaynak_degismez(self):
        liste = [k(1, saat="10:00"), k(3, saat="10:00"), k(2, saat="10:00")]
        self.assertEqual(ids(kayitlari_sirala(liste)), [3, 2, 1])
        self.assertEqual(ids(kayitlari_sirala(reversed(liste))), [3, 2, 1])
        self.assertEqual(ids(liste), [1, 3, 2])

    def test_birlesik_kaynak_ve_alt_kimlik(self):
        liste = [k(5, saat="10:00", t="b"), k(1, saat="10:00", t="a"), k(2, saat="11:00", t="c"),
                 k(1, saat="10:00", t="a", alt=7)]
        sonuc = kayitlari_sirala(liste, kaynak="t", alt_kimlik="alt")
        self.assertEqual([(x["t"], x["id"], x.get("alt")) for x in sonuc],
                         [("c", 2, None), ("a", 1, 7), ("a", 1, None), ("b", 5, None)])

    def test_kayit_ani_kullanilmaz(self):
        liste = [k(1, saat="09:00", olusturma=datetime(2026, 12, 29, 18)), k(2, saat="10:00",
                                                                           olusturma=datetime(2026, 12, 29, 8))]
        self.assertEqual(ids(kayitlari_sirala(liste)), [2, 1])

    def test_ayni_tutar_farkli_yontem(self):
        liste = [{"belge_id": 1, "belge_turu": "t", "tarih": G, "islem_saati": "09:00", "yontem": "Nakit",
                  "tutar": Decimal("100")},
                 {"belge_id": 2, "belge_turu": "t", "tarih": G, "islem_saati": "11:00", "yontem": "Kart",
                  "tutar": Decimal("100")},
                 {"belge_id": 3, "belge_turu": "t", "tarih": G, "islem_saati": "10:00", "yontem": "Nakit",
                  "tutar": Decimal("100")}]
        self.assertEqual([x["belge_id"] for x in kalemleri_sirala(liste)], [2, 3, 1])

    def test_sinirli_liste_once_siralar(self):
        tum = [k(3, saat="08:00"), k(2, saat="12:00"), k(1, saat="15:00")]

        def yukle(gun):
            return tum[:2] if gun is None else [x for x in tum if x["tarih"] == gun]

        sonuc, _ = sinirli_liste(yukle, 2, lambda x: x["tarih"], lambda x: x["id"],
                                 lambda i: {x["id"]: x["islem_saati"] for x in tum})
        self.assertEqual(ids(sonuc), [1, 2])

    def test_baslik_gecisleri(self):
        z = ("tarih", "saat")
        s = sonraki_siralama(None, "tarih", z)
        self.assertEqual(s, ("tarih", False))
        s = sonraki_siralama(s, "saat", z)
        self.assertEqual(s, ("saat", True))
        s = sonraki_siralama(s, "tutar", z)
        self.assertEqual(s, ("tutar", False))
        self.assertEqual(sonraki_siralama(s, "saat", z), ("saat", True))

    def test_banka_sirasi_ve_bakiye(self):
        from database.banka_hareketleri_service import sirala_satirlar

        liste = [k(1, saat="15:00", bakiye=Decimal("10")), k(2, saat="09:00", bakiye=Decimal("30"))]
        sonuc = sirala_satirlar(liste, "tarih", azalan=True)
        self.assertEqual([(x["id"], x["bakiye"]) for x in sonuc], [(1, Decimal("10")), (2, Decimal("30"))])

    def test_satir_sirala(self):
        from islem_liste_sira_ui import satir_sirala

        liste = [{"id": 1, "tarih": G, "saat": "09:00", "values": ("29.12.2026", "09:00", "5,00")},
                 {"id": 2, "tarih": G, "saat": "10:00", "values": ("29.12.2026", "10:00", "50,00")},
                 {"id": 3, "tarih": G, "saat": "11:00", "values": ("29.12.2026", "11:00", "5,00")}]
        kol = ("tarih", "saat", "tutar")
        self.assertEqual(ids(satir_sirala(liste, kol)), [3, 2, 1])
        self.assertEqual(ids(satir_sirala(liste, kol, ("tutar", False), tipler={"tutar": "sayi"})), [3, 1, 2])


class MakbuzBirlesimTest(unittest.TestCase):
    def test_coklu_kaynak_sayfa_siniri(self):
        from tests.stok_test_ortami import StokOrtami

        o = StokOrtami("islem_sira")
        try:
            from kasa_makbuz_ui import makbuzlari_birlestir

            a = [SimpleNamespace(id=2, tarih=G, belge_no="A2", islem_saati="08:00"),
                 SimpleNamespace(id=1, tarih=G, belge_no="A1", islem_saati="16:00"),
                 SimpleNamespace(id=0, tarih=date(2026, 12, 28), belge_no="A0", islem_saati="23:00")]
            b = [SimpleNamespace(id=1, tarih=G, belge_no="B1", virman=True)]

            def kaynak(liste):
                return lambda gun: liste[:2] if gun is None else [x for x in liste if x.tarih == gun]

            with patch("database.islem_saati.cari_belge_saatleri", return_value={"B1": "12:00"}):
                sonuc = makbuzlari_birlestir([kaynak(a), kaynak(b)], limit=2)
            self.assertEqual([m.belge_no for m in sonuc], ["A1", "B1"])
        finally:
            o.kapat()


class AyrintiPenceresiSiraTest(unittest.TestCase):
    def setUp(self):
        self._ayar = tempfile.TemporaryDirectory(prefix="islem_sira_ui_")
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

    def kalem(self, i, saat, tutar="100", cari="Müşteri"):
        return {"kaynak": "Tahsilat", "belge_no": f"T-{i}", "tarih": G, "islem_saati": saat, "cari": cari,
                "tutar": Decimal(tutar), "yontem": "Nakit", "aciklama": "", "belge_turu": "tahsilat",
                "sira_kimligi": ("finans_hareketleri", i)}

    def test_varsayilan_yenileme_elle_sira_arama_acma_csv(self):
        import giris_paneli_ui as gp

        kalemler = [self.kalem(1, "09:00", "300"), self.kalem(2, "15:00", "100"), self.kalem(3, None, "200"),
                    self.kalem(4, "12:00", "100", "Aranan")]
        p = gp.AyrintiPenceresi(self.kok, "Net satış — bugün", kalemler, liste_turu=gp.LISTE_ISLEM)
        no = lambda: [x["belge_no"] for x in p._kalemler]  # noqa: E731
        self.assertEqual(no(), ["T-2", "T-4", "T-1", "T-3"])
        self.assertIn("▼", p.tablo.heading("tarih", "text"))
        self.assertIn("▼", p.tablo.heading("islem_saati", "text"))
        self.assertEqual([x["belge_no"] for x in kalemler], ["T-1", "T-2", "T-3", "T-4"])

        iid = p.tablo.get_children()[2]
        p.tablo.selection_set(iid)
        yeni = [*kalemler, self.kalem(5, "16:00")]
        p.kalemleri_yenile(yeni)
        self.assertEqual(no()[0], "T-5")
        self.assertEqual(p._iid_kalem[p.tablo.selection()[0]]["belge_no"], "T-1")
        acilan = []
        with patch("belge_onizleme_ui.hareket_belgeyi_ac", side_effect=lambda *a, **_k: acilan.append(a) or True):
            p._secili_belgeyi_ac()
        self.assertEqual(acilan[0][2], "T-1")

        p._arama.insert(0, "aranan")
        p._arama_uygula()
        self.assertEqual(no(), ["T-4"])
        p._arama.delete(0, "end")
        p._arama_uygula()

        p._tutar_sirala()
        elle = no()
        self.assertNotIn("▼", p.tablo.heading("tarih", "text"))
        p.kalemleri_yenile(yeni)
        self.assertEqual(no(), elle)
        p._zaman_sirala()
        self.assertEqual(no(), ["T-5", "T-2", "T-4", "T-1", "T-3"])

        yol = os.path.join(self._ayar.name, "a.csv")
        with patch("giris_paneli_ui.filedialog.asksaveasfilename", return_value=yol), \
                patch("giris_paneli_ui.messagebox.showinfo"):
            p.csv_kaydet()
        with open(yol, encoding="utf-8-sig") as f:
            satirlar = list(csv.reader(f, delimiter=";"))
        ix = satirlar[1].index("T-5")
        self.assertEqual([s[ix] for s in satirlar[1:6]], no())
        p.destroy()

    def test_plan_listesi_vade_sirasinda_kalir(self):
        import giris_paneli_ui as gp

        p = gp.AyrintiPenceresi(self.kok, "Bu ay ödenecek", [self.kalem(1, "09:00")], liste_turu=gp.LISTE_PLAN)
        self.assertFalse(p._zaman_listesi)
        p.destroy()


class KaynakliSiraTest(unittest.TestCase):
    def test_ayrinti_kaynak_saatiyle_siralanir(self):
        from database.islem_siralama import kaynakli_sirala

        liste = [{"tarih": G, "ac": {"modul": "gider_fis", "id": 1}},
                 {"tarih": G, "ac": {"modul": "satis_fatura", "id": 1}},
                 {"tarih": G, "ac": None, "belge_no": "X"}]
        sonuc = kaynakli_sirala(liste, lambda s: s["ac"], saatler={0: "08:00", 1: "11:30"})
        self.assertEqual(sonuc, [liste[1], liste[0], liste[2]])
        self.assertEqual(liste[0]["ac"]["modul"], "gider_fis")


class CariKartSiraTest(unittest.TestCase):
    def test_bakiye_satirda_kalir(self):
        from cari_kart_ui import CariDialog

        sahte = SimpleNamespace(_hareket_siralama_kolon=None, _hareket_siralama_azalan=False,
                                _hareket_kolon_basliklari={"tarih": "Tarih", "saat": "Saat", "borc": "Borç"},
                                _hareket_siralama_anahtar=CariDialog._hareket_siralama_anahtar,
                                _hareket_ikincil_anahtar=CariDialog._hareket_ikincil_anahtar)
        liste = [{"tarih": G, "islem_saati": "09:00", "hareket_id": 1, "hareket_kaynak": "cari_islem",
                  "kalan": Decimal("50"), "borc": Decimal("50")},
                 {"tarih": G, "islem_saati": "14:00", "hareket_id": 1, "hareket_kaynak": "satis_hareketi",
                  "kalan": Decimal("20"), "borc": Decimal("20")}]
        sonuc = CariDialog._hareket_listeyi_sirala(sahte, liste)
        self.assertEqual([(x["hareket_kaynak"], x["kalan"]) for x in sonuc],
                         [("satis_hareketi", Decimal("20")), ("cari_islem", Decimal("50"))])
        sahte._hareket_siralama_kolon = "borc"
        self.assertEqual(CariDialog._hareket_listeyi_sirala(sahte, liste)[0]["borc"], Decimal("20"))


if __name__ == "__main__":
    unittest.main()
