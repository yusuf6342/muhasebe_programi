"""Kartla ödeme raporu: makbuz ve bağlı kart hareketi tek ödeme. Yalnız geçici test veritabanı."""

from __future__ import annotations

import csv
import os
import tempfile
import unittest
import uuid
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

from tests.stok_test_ortami import StokOrtami

from database import giris_ozet_service as go
from database.database import get_session

GUN = date(2026, 10, 10)


class KartOdemesiRaporTest(unittest.TestCase):
    def setUp(self):
        from database.models.finans import BankaKarti, FinansHesabi, KrediKartiTanimi

        self._ayar = tempfile.TemporaryDirectory(prefix="kart_rapor_")
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        self.o = StokOrtami("kart_rapor")
        go.onbellegi_temizle()
        self.ted = self.o.ted_id
        with get_session() as s:
            bk = BankaKarti(banka_adi="TEST BANKASI")
            s.add(bk)
            s.flush()
            self.bk = bk.id
            self.h = {}
            for ad, tur, alt in (
                ("kasa", "KASA", None), ("banka", "BANKA", "MEVDUAT"),
                ("kart1", "KREDİ KARTI", "KREDI_KARTI"), ("kart2", "KREDİ KARTI", "KREDI_KARTI"),
            ):
                h = FinansHesabi(hesap_adi={"kasa": "ANA KASA", "banka": "MEVDUAT",
                                            "kart1": "KART BIR", "kart2": "KART IKI"}[ad],
                                 hesap_turu=tur, alt_hesap_turu=alt,
                                 banka_karti_id=None if tur == "KASA" else bk.id)
                s.add(h)
                s.flush()
                self.h[ad] = h.id
            self.kart = {}
            for ad in ("kart1", "kart2"):
                k = KrediKartiTanimi(banka_karti_id=bk.id, kart_adi=ad, bagli_hesap_id=self.h[ad])
                s.add(k)
                s.flush()
                self.kart[ad] = k.id
            from database.models.sube import Sube

            self.subeler = [x.id for x in s.query(Sube).order_by(Sube.id).all()]

    def tearDown(self):
        self.o.kapat()
        self._env.stop()
        self._ayar.cleanup()
        go.onbellegi_temizle()

    def kart_ekle(self, s, no, tutar, tarih=GUN, ad="kart1", cari=None, **ek):
        from database.models.finans import KrediKartiOdeme

        k = KrediKartiOdeme(
            belge_no=no, tarih=tarih, vade_tarihi=tarih, banka_karti_id=self.bk,
            kredi_karti_id=self.kart[ad], cari_id=self.ted if cari is None else cari,
            cekim_turu=ek.pop("cekim_turu", "TEK_CEKIM"), taksit_sayisi=1,
            tutar=D(str(tutar)), durum="AÇIK", **ek,
        )
        s.add(k)
        s.flush()
        return k

    def makbuz(self, no, parcalar, tarih=GUN, saat=None, sube=None):
        from database.models.cari import CariIslem
        from database.models.finans import FinansHareketi, FinansHesabi, KasaMakbuzu, KasaMakbuzSatiri

        with get_session() as s:
            m = KasaMakbuzu(
                belge_no=no, tarih=tarih, makbuz_turu="ODEME",
                tutar=sum((D(str(p[1])) for p in parcalar), D("0")),
                finans_hesap_id=self.h[parcalar[0][0]], cari_id=self.ted,
                durum="AÇIK", islem_saati=saat, sube_id=sube,
            )
            s.add(m)
            s.flush()
            for i, (ad, tutar) in enumerate(parcalar, 1):
                h = s.get(FinansHesabi, self.h[ad])
                r = KasaMakbuzSatiri(
                    makbuz_id=m.id, sira_no=i, tarih=tarih,
                    odeme_sekli={"kasa": "NAKİT ÖDEME — KASA",
                                 "banka": "BANKA HAVALESİ / EFT / FAST — GÖNDERİLEN"}.get(
                                     ad, "KREDİ KARTIYLA ÖDEME — FİRMA KARTI"),
                    finans_hesap_id=h.id, tutar=D(str(tutar)),
                )
                if ad.startswith("kart"):
                    # Bağ kimlikten kurulur; numara benzerliği gerekmez.
                    k = self.kart_ekle(s, f"BAGLI-{no}-{i}", tutar, tarih, ad)
                    r.kk_odeme_id = k.id
                    r.kredi_karti_id = self.kart[ad]
                else:
                    s.add(FinansHareketi(
                        hesap_id=h.id, tarih=tarih, hareket_turu="ÖDEME MAKBUZU",
                        belge_no=no, tutar=D(str(tutar)), sube_id=sube,
                    ))
                s.add(r)
                s.add(CariIslem(cari_id=self.ted, tarih=tarih, islem_turu="Ödeme", belge_no=no,
                                borc=D(str(tutar)), alacak=D("0"), hesap_adi=h.hesap_adi,
                                islem_saati=saat))
            return m.id

    def rapor(self, gun=GUN, sube=None):
        with get_session() as s:
            return go.odeme_bolumu(go._Baglam(s, gun, date(2026, 12, 28), sube), None)

    @staticmethod
    def tur(r, ad, donem="bugun"):
        for x in r["turler"]:
            if x["tur"] == ad:
                return x[donem]["adet"], x[donem]["tutar"]
        return 0, D("0")

    def durum(self):
        from database.models.cari import CariIslem
        from database.models.finans import FinansHareketi, KasaMakbuzu, KasaMakbuzSatiri, KrediKartiOdeme

        with get_session() as s:
            return tuple(
                tuple(tuple(str(getattr(x, c.name)) for c in model.__table__.columns)
                      for x in s.query(model).order_by(model.id).all())
                for model in (CariIslem, FinansHareketi, KasaMakbuzu, KasaMakbuzSatiri, KrediKartiOdeme)
            )

    def test_bagli_kart_tek_odeme_ve_bagimsiz_esit_odemeler(self):
        mid = self.makbuz("OD-1", [("kart1", 50000)], saat="14:01:27")
        once = self.durum()
        r = self.rapor()
        self.assertEqual(self.tur(r, go.ODEME_KART), (1, D("50000")))
        self.assertEqual((r["toplam"]["bugun"]["adet"], r["toplam"]["bugun"]["tutar"]), (1, D("50000")))
        x = r["kalemler"][0]
        self.assertEqual(x["belge_no"], "OD-1")
        self.assertEqual(x["odeme_kimligi"], ("kasa_makbuzlari", mid))
        self.assertEqual(x["islem_saati"], "14:01:27")
        self.assertEqual(x["bagli_kart_hareketleri"][0]["belge_no"], "BAGLI-OD-1-1")
        self.assertEqual(self.rapor()["kalemler"], r["kalemler"])
        self.assertEqual(self.durum(), once)

        self.makbuz("OD-2", [("kart1", 50000)], saat="14:01:27")
        r = self.rapor()
        self.assertEqual(self.tur(r, go.ODEME_KART), (2, D("100000")))

    def test_karma_ve_iki_kart(self):
        self.makbuz("KARMA", [("kasa", 30000), ("kart1", 20000)])
        self.makbuz("IKI", [("kart1", 700), ("kart2", 300)])
        self.makbuz("HAVALE", [("banka", 100)])
        r = self.rapor()
        self.assertEqual(self.tur(r, go.ODEME_NAKIT), (1, D("30000")))
        self.assertEqual(self.tur(r, go.ODEME_KART), (2, D("21000")))
        self.assertEqual(self.tur(r, go.ODEME_HAVALE), (1, D("100")))
        self.assertEqual((r["toplam"]["bugun"]["adet"], r["toplam"]["bugun"]["tutar"]), (3, D("51100")))

    def test_fatura_dagitimi_ve_kismi_odemeler(self):
        from database.models.cari import CariKapatma

        self.makbuz("UC", [("kart1", 50000)])
        self.makbuz("KISMI-1", [("kart1", 20000)])
        self.makbuz("KISMI-2", [("kasa", 10000)])
        with get_session() as s:
            for no, hedef, tutar in (
                ("UC", 1, 10000), ("UC", 2, 15000), ("UC", 3, 25000),
                ("KISMI-1", 4, 20000), ("KISMI-2", 4, 10000),
            ):
                s.add(CariKapatma(
                    islem_kimligi=str(uuid.uuid4()), cari_id=self.ted, kaynak_belge_no=no,
                    kaynak_tur="ODEME", hedef_hareket_id=hedef, hedef_belge_no=f"F-{hedef}",
                    tutar=D(tutar), para_birimi="TRY", tarih=GUN, yontem="FIFO",
                ))
        r = self.rapor()
        self.assertEqual((r["toplam"]["bugun"]["adet"], r["toplam"]["bugun"]["tutar"]), (3, D("80000")))

    def test_bagimsiz_eski_taksit_ekstre_iptal_iade(self):
        from database.models.cari import CariIslem
        from database.models.finans import FinansHareketi, KasaMakbuzu, KrediKartiOdeme, KrediKartiOdemeTaksit

        with get_session() as s:
            k = self.kart_ekle(s, "BAGIMSIZ", 400)
            for i in (1, 2):
                s.add(KrediKartiOdemeTaksit(
                    odeme_id=k.id, taksit_no=i, vade_tarihi=GUN + timedelta(days=30 * (i - 1)),
                    tutar=D("200"), durum="BEKLIYOR", kk_hareket_belge_no=f"BAGIMSIZ-T{i}",
                ))
            self.kart_ekle(s, "IADE-1", 400, cekim_turu="IADE")
            s.add(CariIslem(cari_id=self.ted, tarih=GUN, islem_turu="Ödeme", belge_no="ESKI",
                            borc=D("250"), alacak=D("0"), hesap_adi="KART BIR"))
            s.add(CariIslem(cari_id=self.ted, tarih=GUN, islem_turu="Ödeme", belge_no="BELIRSIZ",
                            borc=D("75"), alacak=D("0"), hesap_adi="XYZ"))
            s.add(FinansHareketi(hesap_id=self.h["banka"], tarih=GUN, hareket_turu="KK EKSTRE ÖDEME",
                                 belge_no="KKE-1", tutar=D("400")))
            # Aynı gün bağımsız komisyon/gider kartı ayrı kalır.
            self.kart_ekle(s, "KOMISYON", 20, cari=0, kaynak_turu="GIDER")
        mid = self.makbuz("IPTAL-1", [("kart1", 900)])
        with get_session() as s:
            s.get(KasaMakbuzu, mid).durum = "IPTAL"
            for c in s.query(CariIslem).filter(CariIslem.belge_no == "IPTAL-1").all():
                s.delete(c)
        r = self.rapor()
        self.assertEqual({x["belge_no"] for x in r["kalemler"]},
                         {"BAGIMSIZ", "ESKI", "BELIRSIZ", "KOMISYON"})
        self.assertEqual(self.tur(r, go.ODEME_KART), (3, D("670")))
        self.assertEqual(self.tur(r, go.BELIRSIZ), (1, D("75")))
        self.assertEqual(r["toplam"]["bugun"]["tutar"], D("745"))
        self.assertTrue(all(x["islem_saati"] is None for x in r["kalemler"]))
        self.assertTrue(any("IPTAL-1" in u for u in r["uyarilar"]))
        with get_session() as s:
            s.query(KrediKartiOdeme).filter_by(belge_no="BAGIMSIZ").one().durum = "İPTAL"
        self.assertEqual(self.rapor()["toplam"]["bugun"]["tutar"], D("345"))

    def test_farkli_tarih_ve_sube(self):
        from database.models.finans import KasaMakbuzu, KasaMakbuzSatiri, KrediKartiOdeme
        from database.models.sube import Sube

        with get_session() as s:
            mevcut = s.query(Sube).first()
            if mevcut is not None:
                a = mevcut.id
                yeni = Sube(firma_id=mevcut.firma_id, sube_kodu="TST2", sube_adi="TEST 2")
                s.add(yeni)
                s.flush()
                b = yeni.id
            else:
                a = b = None
        mid = self.makbuz("TARIH", [("kart1", 1000)], tarih=date(2026, 9, 30), sube=a)
        with get_session() as s:
            s.get(KasaMakbuzu, mid).tarih = GUN
            k = s.query(KrediKartiOdeme).filter_by(belge_no="BAGLI-TARIH-1").one()
            k.tarih = GUN
        self.assertEqual(self.rapor(date(2026, 9, 30))["toplam"]["bugun"]["tutar"], D("1000"))
        r = self.rapor(GUN)
        self.assertEqual(r["toplam"]["bugun"]["tutar"], D("0"))
        self.assertEqual(r["toplam"]["ay"]["tutar"], D("0"))
        if a is not None:
            self.assertEqual(self.rapor(date(2026, 9, 30), a)["toplam"]["bugun"]["tutar"], D("1000"))
            self.assertEqual(self.rapor(date(2026, 9, 30), b)["toplam"]["bugun"]["tutar"], D("0"))

    def test_tutarsizlik_ve_eksik_bag_gorunur(self):
        from database.models.finans import KrediKartiOdeme, KasaMakbuzu

        self.makbuz("FARK", [("kart1", 1000)])
        self.makbuz("CELISKI", [("kart1", 500)])
        self.makbuz("ESKI-UST", [("kart1", 300)])
        with get_session() as s:
            s.query(KrediKartiOdeme).filter_by(belge_no="BAGLI-FARK-1").one().tutar = D("990")
            s.query(KrediKartiOdeme).filter_by(belge_no="BAGLI-CELISKI-1").one().cari_id = self.o.mus_id
            self.kart_ekle(s, "ESKI-UST-K1", 300)
        r = self.rapor()
        fark = [x for x in r["kalemler"] if x["belge_no"] == "FARK"]
        self.assertEqual(sum(x["tutar"] for x in fark), D("1000"))
        self.assertTrue(fark[0]["inceleme"])
        self.assertTrue(any("CELISKI" in u for u in r["uyarilar"]))
        self.assertTrue(any("ESKI-UST-K1" in u for u in r["uyarilar"]))
        self.assertIn("ESKI-UST-K1", {x["belge_no"] for x in r["kalemler"]})

        with get_session() as s:
            s.query(KasaMakbuzu).filter_by(belge_no="FARK").one().tutar = D("1200")
        r = self.rapor()
        fark = [x for x in r["kalemler"] if x["belge_no"] == "FARK"]
        self.assertEqual([(x["yontem"], x["tutar"]) for x in fark], [(go.BELIRSIZ, D("1000"))])
        self.assertTrue(any("Dağıtım tutarsız" in u for u in r["uyarilar"]))

    def test_doviz_ve_duzenleme(self):
        from database.models.cari import CariIslem
        from database.models.finans import KasaMakbuzu, KasaMakbuzSatiri, KrediKartiOdeme

        mid = self.makbuz("DVZ", [("kart1", 4000)])
        with get_session() as s:
            c = s.query(CariIslem).filter_by(belge_no="DVZ").one()
            c.para_birimi = "USD"
            c.doviz_borc = D("100")
            c.kur = D("40")
        r = self.rapor()
        self.assertEqual(self.tur(r, go.ODEME_KART), (1, D("4000")))
        self.assertIn("USD", r["kalemler"][0]["aciklama"])

        with get_session() as s:
            s.get(KasaMakbuzu, mid).tutar = D("4500")
            s.query(KasaMakbuzSatiri).filter_by(makbuz_id=mid).one().tutar = D("4500")
            s.query(KrediKartiOdeme).filter_by(belge_no="BAGLI-DVZ-1").one().tutar = D("4500")
            s.query(CariIslem).filter_by(belge_no="DVZ").one().borc = D("4500")
        self.assertEqual(self.tur(self.rapor(), go.ODEME_KART), (1, D("4500")))

    def test_ayrinti_yenileme_ve_csv(self):
        import tkinter as tk
        import giris_paneli_ui as ui
        from database.session_manager import oturum

        self.makbuz("UI-1", [("kart1", 50000)])
        r = self.rapor()
        sonuc = {"tarih": GUN, "sube_id": None, "odeme": r}
        try:
            root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(str(e))
        root.withdraw()
        try:
            p = ui.AyrintiPenceresi(root, f"{go.ODEME_KART} — 10.10.2026–10.10.2026", r["gercek"])
            p._odeme_kapsami = {
                "tur": go.ODEME_KART, "aralik": "bugun", "tarih": GUN, "sube_id": None,
                "firma": (oturum.company_id, oturum.db_path),
            }
            panel = type("Panel", (), {})()
            panel._ayrinti_pencereleri = [p]
            for _ in range(3):
                ui.GirisPaneli._acik_ayrintilari_yenile(panel, sonuc)
            self.assertEqual(len(p.tablo.get_children()), 1)
            metin = p._ozet_lbl.cget("text")
            self.assertIn("1 satır · 1 belge · 1 ödeme/işlem", metin)
            self.assertIn("Ödeme toplamı 50.000,00 TL", metin)
            self.assertNotIn("Açık toplam", metin)

            yol = os.path.join(self._ayar.name, "rapor.csv")
            with patch.object(ui.filedialog, "asksaveasfilename", return_value=yol), \
                    patch.object(ui.messagebox, "showinfo"):
                p.csv_kaydet()
            with open(yol, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f, delimiter=";"))
            self.assertEqual(len(rows), 3)
            self.assertIn("UI-1", rows[1])

            self.makbuz("UI-2", [("kart1", 100)])
            ui.GirisPaneli._acik_ayrintilari_yenile(panel, {**sonuc, "odeme": self.rapor()})
            self.assertEqual(len(p.tablo.get_children()), 2)
            p._arama_metni = "UI-2"
            p._sirala_ve_doldur()
            self.assertEqual(len(p.tablo.get_children()), 1)
            self.assertIn("Genel liste", p._ozet_lbl.cget("text"))
            p.destroy()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
