"""Stok arama, pasif stok filtresi ve Stok Durumu kolonu kabul testleri (izole veritabanı)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select

from tests.stok_test_ortami import StokOrtami
from database.database import get_session
from database.models.stok import StokBarkod, StokHareketi, StokKarti, StokLotu
from database.search_service import SearchService
from database.stok_kapsam import AKTIF, PASIF, TUMU, durum_metni, kapsam_coz
from database.stok_service import StokService

GUN = date(2026, 3, 1)


def _kodlar(urunler) -> set[str]:
    return {u.stok_kodu if hasattr(u, "stok_kodu") else (u.get("stok_kodu") or u.get("urun_kodu") or u.get("kod")) for u in urunler}


class StokKapsamTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("kapsam")
        self._ayar = tempfile.TemporaryDirectory()
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name, "APPDATA": self._ayar.name})
        self._env.start()
        self.aktif = self.o.urun_ekle("8699996204855", "ZARA DÜĞME KULP ANTİK SARI", barkod="8699996204848")
        self.diger = self.o.urun_ekle("8699996204862", "ARİON ARYA KULP FÜME", barkod="8699996204855")
        self.pasif = self.o.urun_ekle("P001", "PASİF KULP", barkod="1111")
        self.silik = self.o.urun_ekle("S001", "SİLİNMİŞ KULP")
        self.o.alis(10, 100, GUN, kod="8699996204855")
        self.o.alis(4, 50, GUN, kod="P001")
        self.o.satis(2, 150, date(2026, 3, 5), kod="8699996204855")
        self.o.satis(1, 80, date(2026, 3, 5), kod="P001")
        with get_session() as s:
            s.get(StokKarti, self.pasif).aktif = False
            s.get(StokKarti, self.silik).is_deleted = True

    def tearDown(self):
        self._env.stop()
        self._ayar.cleanup()
        self.o.kapat()

    def _durumlar(self):
        with get_session() as s:
            kartlar = sorted((k.id, k.aktif, k.is_deleted) for k in s.scalars(select(StokKarti)))
            hareket = sorted((h.id, str(h.miktar), str(h.birim_maliyet)) for h in s.scalars(select(StokHareketi)))
            lot = sorted((l.id, str(l.kalan_miktar), str(l.birim_maliyet)) for l in s.scalars(select(StokLotu)))
        return kartlar, hareket, lot

    # ------------------------------------------------------------------ arama
    def test_kod_baska_kartin_barkoduyla_cakisinca_iki_kart_da_bulunur(self):
        r = SearchService.search_stocks("8699996204855")
        self.assertEqual(_kodlar(r["urunler"]), {"8699996204855", "8699996204862"})
        self.assertTrue(r.get("tam_cakisma"))
        self.assertFalse(r.get("barkod_tam"))
        self.assertIn("8699996204855", _kodlar(StokService.stoklari_ara("8699996204855")))
        liste = StokService.stoklari_liste_filtreli(hizli_arama="8699996204855")
        self.assertIn("8699996204855", {x["values"]["kod"] for x in liste["satirlar"]})
        self.assertEqual(StokService.stok_kodla_getir("8699996204855", kapsam=AKTIF).id, self.aktif)

    def test_tekil_barkod_kisayolu_korunur(self):
        r = SearchService.search_stocks("8699996204848")
        self.assertEqual(_kodlar(r["urunler"]), {"8699996204855"})
        self.assertTrue(r["barkod_tam"])

    def test_liste_aramasi_yuz_kayitla_sinirlanmaz(self):
        with get_session() as s:
            s.add_all([StokKarti(stok_kodu=f"K{i:04d}", stok_adi=f"TOPLU KULP {i}", birim="Adet", aktif=True,
                                 is_deleted=False, minimum_stok=Decimal("0")) for i in range(130)])
        r = StokService.stoklari_liste_filtreli(hizli_arama="toplu kulp", limit=50)
        self.assertEqual(r["toplam"], 130)
        sayfalar = []
        for ofs in (0, 50, 100):
            sayfalar += [x["values"]["kod"] for x in
                         StokService.stoklari_liste_filtreli(hizli_arama="toplu kulp", limit=50, offset=ofs)["satirlar"]]
        self.assertEqual(len(sayfalar), 130)
        self.assertEqual(len(set(sayfalar)), 130)

    def test_turkce_cok_kelime_bosluk_ve_bastaki_sifir(self):
        self.o.urun_ekle("00123", "IŞIKLI İPEK ŞERİT")
        for q in ("işikli", "ipek", "  şerit   ışık ", "00123"):
            self.assertIn("00123", _kodlar(SearchService.search_stocks(q)["urunler"]), q)
        self.assertEqual(_kodlar(StokService.stoklari_ayrintili_ara(["şerit", "ipek"])), {"00123"})

    def test_ek_barkod_ve_tekrarsiz_sonuc(self):
        with get_session() as s:
            s.add(StokBarkod(stok_id=self.aktif, barkod="EK-777"))
        self.assertEqual(_kodlar(SearchService.search_stocks("EK-777")["urunler"]), {"8699996204855"})
        urunler = SearchService.search_stocks("kulp")["urunler"]
        self.assertEqual(len(urunler), len({u.id for u in urunler}))

    def test_yeni_evrak_secimi_yalniz_aktif_gecmis_kimlikle_okunur(self):
        self.assertEqual(_kodlar(SearchService.search_stocks("kulp")["urunler"]),
                         {"8699996204855", "8699996204862"})
        self.assertEqual(StokService.stok_kodla_getir("P001").id, self.pasif)
        self.assertIsNone(StokService.stok_kodla_getir("P001", kapsam=AKTIF))
        self.assertNotIn("P001", {k for _i, k, _a in StokService.stok_secim_listesi()})

    def test_yeni_aktif_kart_yeniden_baslatmadan_bulunur(self):
        self.assertEqual(StokService.teklif_urun_ara("YENİKART")["urunler"], [])
        self.o.urun_ekle("Y001", "YENİKART ÜRÜN")
        self.assertIn("Y001", _kodlar(StokService.teklif_urun_ara("YENİKART")["urunler"]))
        self.assertIn("Y001", _kodlar(SearchService.search_stocks("yenikart")["urunler"]))

    # ------------------------------------------------------------------ kapsam
    def test_kapsam_esleme_ve_durum_metni(self):
        for bos in (None, "", "bilinmeyen"):
            self.assertEqual(kapsam_coz(bos), AKTIF)
        self.assertEqual((durum_metni(True), durum_metni(False), durum_metni(None)), ("Aktif", "Pasif", "—"))

    def test_stok_listesi_uc_gorunum(self):
        def liste(kapsam):
            r = StokService.stoklari_liste_filtreli(filtre={"aktiflik": kapsam} if kapsam else {})
            return {x["values"]["kod"]: x["values"]["aktif"] for x in r["satirlar"]}

        aktif, pasif, tumu = liste(None), liste(PASIF), liste(TUMU)
        self.assertEqual(set(aktif.values()), {"Aktif"})
        self.assertEqual(pasif, {"P001": "Pasif"})
        self.assertEqual(tumu, {**aktif, **pasif})
        self.assertNotIn("S001", tumu)

    def test_raporlarda_aktif_arti_pasif_tumu(self):
        from database import stok_rapor_service as sr
        from database import stok_sayim_ozet_service as oz
        from database.rapor_service import RaporService
        from database.satin_alma_rapor_service import yeniden_siparis_onerisi
        from database.stok_demirbas_rapor_service import rapor as demirbas

        once = self._durumlar()
        bas, bit = date(2026, 1, 1), date(2026, 12, 31)
        raporlar = {
            "durum": (lambda k: sr.stok_durumu(kapsam=k, sifir_dahil=True), "satirlar"),
            "degerleme": (lambda k: sr.degerleme(tarih=bit, kapsam=k), "satirlar"),
            "degerleme_urun": (lambda k: sr.degerleme(tarih=bit, kapsam=k), "urunler"),
            "kritik": (lambda k: sr.kritik_tukenen(kapsam=k, bugun=bit), "satirlar"),
            "minimumsuz": (lambda k: sr.kritik_tukenen(kapsam=k, bugun=bit), "minimumsuz"),
            "yavas": (lambda k: sr.yavas_satilmayan(bas=bas, bit=bit, esik_gun=0, kapsam=k, bugun=bit), "satirlar"),
            "yaslandirma": (lambda k: sr.yaslandirma(tarih=bit, kapsam=k), "satirlar"),
            "devir": (lambda k: sr.devir_yeterlilik(bas=bas, bit=bit, kapsam=k, bugun=bit), "satirlar"),
            "verimlilik": (lambda k: sr.yatirim_verimliligi(bas=bas, bit=bit, kapsam=k, bugun=bit), "urunler"),
            "sayim": (lambda k: sr.sayim_farklari(kapsam=k), "satirlar"),
            "sayim_ozet": (lambda k: oz.ozet(kapsam=k), "satirlar"),
            "transfer": (lambda k: sr.transfer_takibi(kapsam=k), "satirlar"),
            "tutarlilik": (lambda k: sr.tutarlilik_kontrolu(kapsam=k), "satirlar"),
            "kar": (lambda k: RaporService.stok_kar_zarar(kapsam=k), "satirlar"),
            "hareket": (lambda k: RaporService.stok_hareket_raporu(kapsam=k), "satirlar"),
            "siparis": (lambda k: yeniden_siparis_onerisi(kapsam=k), "satirlar"),
        }
        for ad, (fn, tablo) in raporlar.items():
            sonuc = {k: [r for r in fn(k).get(tablo, []) if not r.get("_sabit")] for k in (AKTIF, PASIF, TUMU)}
            self.assertEqual(len(sonuc[AKTIF]) + len(sonuc[PASIF]), len(sonuc[TUMU]), ad)
            self.assertFalse(any(r.get("stok_durumu") == "Pasif" for r in sonuc[AKTIF]), ad)
            self.assertTrue(all(r.get("stok_durumu") == "Pasif" for r in sonuc[PASIF]), ad)
            self.assertTrue(all("stok_durumu" in r for r in sonuc[TUMU]), ad)
        for ad in ("durum", "degerleme", "yaslandirma", "verimlilik", "kar", "hareket"):
            fn, tablo = raporlar[ad]
            self.assertTrue([r for r in fn(PASIF)[tablo] if not r.get("_sabit")], ad)
        d = {k: sr.degerleme(tarih=bit, kapsam=k)["toplam_maliyet"] for k in (AKTIF, PASIF, TUMU)}
        self.assertEqual(d[AKTIF] + d[PASIF], d[TUMU])
        k = {x: RaporService.stok_kar_zarar(kapsam=x)["toplam_satis"] for x in (AKTIF, PASIF, TUMU)}
        self.assertEqual(k[AKTIF] + k[PASIF], k[TUMU])
        dm = {x: demirbas(kapsam="tumu", durum=x)["satirlar"] for x in (AKTIF, PASIF, TUMU)}
        self.assertEqual(len(dm[AKTIF]) + len(dm[PASIF]), len(dm[TUMU]))
        self.assertEqual({r["durum"] for r in dm[PASIF]}, {"Pasif"})
        self.assertEqual(self._durumlar(), once)

    def test_rapor_aramasi_ve_kapsam_birlikte(self):
        from database import stok_rapor_service as sr

        r = sr.stok_durumu(arama="pasif kulp", kapsam=PASIF, sifir_dahil=True)
        self.assertEqual({x["urun_kodu"] for x in r["satirlar"]}, {"P001"})
        self.assertEqual(sr.stok_durumu(arama="pasif kulp", kapsam=AKTIF, sifir_dahil=True)["satirlar"], [])

    def test_eski_liste_profili_durum_kolonunu_gizlemez(self):
        import stok_liste_ui as sl

        yol = Path(self._ayar.name) / "liste.json"
        with patch.object(sl, "stok_liste_ayar_dosyasi", return_value=yol):
            yol.write_text(json.dumps({"sira": ["kod"], "kolonlar": {"aktif": {"gorunur": False}}}), encoding="utf-8")
            ayar = sl.stok_liste_ayarlari_yukle()
            self.assertTrue(ayar["kolonlar"]["aktif"]["gorunur"])
            self.assertEqual(ayar["kolonlar"]["aktif"]["baslik"], "Stok Durumu")
            ayar["kolonlar"]["aktif"]["gorunur"] = False
            sl.stok_liste_ayarlari_kaydet(ayar)
            self.assertFalse(sl.stok_liste_ayarlari_yukle()["kolonlar"]["aktif"]["gorunur"])

    # ------------------------------------------------------------------ arayüz
    def _kok(self):
        import tkinter as tk

        try:
            kok = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk yok")
        kok.withdraw()
        kok.icerik = tk.Frame(kok)
        kok.icerik.pack()
        kok._icerigi_temizle = lambda: [w.destroy() for w in kok.icerik.winfo_children()]
        kok.menu_dugmeleri = {}
        self.addCleanup(kok.destroy)
        return kok

    def test_secici_davranisi_ve_yalitim(self):
        from stok_kapsam_ui import SECENEKLER, StokKapsamSecici

        kok = self._kok()
        olay = []
        a, b = StokKapsamSecici(kok, on_change=olay.append), StokKapsamSecici(kok)
        self.assertEqual(a.kapsam(), AKTIF)
        self.assertEqual(str(a.secici.cget("state")), "disabled")
        a.kutu.invoke()
        self.assertEqual(a.kapsam(), PASIF)
        a._secim.set(SECENEKLER[1])
        a._degisti()
        self.assertEqual(olay, [PASIF, TUMU])
        self.assertEqual(b.kapsam(), AKTIF)
        a.sifirla()
        self.assertEqual((a.kapsam(), a._secim.get()), (AKTIF, SECENEKLER[0]))

    def test_rapor_ekrani_kolon_ve_cikti_tutarliligi(self):
        from openpyxl import load_workbook

        import satin_alma_rapor_ui as cer
        import stok_raporlari_ui as ui

        kok = self._kok()
        hafiza = Path(self._ayar.name) / "rapor.json"
        hafiza.write_text(json.dumps({"_gizli_kolonlar": {"satirlar": ["pasif", "stok_durumu"]}}), encoding="utf-8")
        with patch.object(cer.RaporEkrani, "_hafiza_yolu", lambda self: hafiza):
            ekran = ui.degerleme_goster(kok, otomatik=False)
            t = ekran.tablolar_tanim[0]
            self.assertIn("stok_durumu", [k.anahtar for k in ekran.gorunen_kolonlar(t)])
            self.assertNotIn("pasif", [k.anahtar for k in t.kolonlar])
            grup = next(x for x in ekran.tablolar_tanim if x.anahtar == "gruplar")
            self.assertNotIn("stok_durumu", [k.anahtar for k in grup.kolonlar])

            gercek = ekran.raporla
            ekran.raporla = lambda senkron=False: gercek(senkron=True)
            ekran.stok_kapsam_secici.kutu.invoke()
            satirlar = [r for r in ekran._satirlar["satirlar"] if not r.get("_sabit")]
            self.assertEqual({r["stok_durumu"] for r in satirlar}, {"Pasif"})
            self.assertIn("Sadece pasif stoklar", ekran.filtre_ozeti())
            html = ekran.html_metni(otomatik_yazdir=False)
            self.assertIn("Stok Durumu", html)
            self.assertIn("Sadece pasif stoklar", html)
            xlsx = Path(self._ayar.name) / "r.xlsx"
            ekran.excel_yaz(str(xlsx))
            ws = load_workbook(xlsx).worksheets[1]
            self.assertIn("Stok Durumu", [c.value for c in ws[4]])

            ekran.kolonlari_gizle("satirlar", ["stok_durumu"])
            self.assertNotIn("<th>Stok Durumu</th>", ekran.html_metni(otomatik_yazdir=False).split("</table>")[0])
            ekran2 = ui.degerleme_goster(kok, otomatik=False)
            self.assertNotIn("stok_durumu", [k.anahtar for k in ekran2.gorunen_kolonlar(ekran2.tablolar_tanim[0])])
            self.assertEqual(ekran2.stok_kapsam_secici.kapsam(), AKTIF)

            ekran2.raporla = (lambda g: (lambda senkron=False: g(senkron=True)))(ekran2.raporla)
            ekran2.stok_kapsam_secici.ayarla(TUMU, bildir=True)
            ekran2.filtreleri_temizle()
            self.assertEqual(ekran2.stok_kapsam_secici.kapsam(), AKTIF)

    def test_diger_stok_rapor_ekranlari(self):
        import time

        import fiyatli_stok_ekstresi_ui as fe
        import stok_demirbas_rapor_ui as dm
        import stok_rapor_ui as eski
        from openpyxl import load_workbook

        kok = self._kok()

        def bekle(kosul):
            son = time.monotonic() + 30
            while time.monotonic() < son:
                kok.update()
                if kosul():
                    return
                time.sleep(0.02)
            self.fail("Rapor yüklenmedi")

        def tablolar(w):
            from tkinter import ttk

            for c in w.winfo_children():
                if isinstance(c, ttk.Treeview):
                    yield c
                yield from tablolar(c)

        for fn in (eski.rapor_hareket, eski.rapor_kar_zarar):
            fn(kok)
            tablo = next(tablolar(kok.icerik))
            self.assertIn("stok_durumu", tablo["columns"])
            for c in kok.icerik.winfo_children():
                for g in c.winfo_children():
                    for e in g.winfo_children():
                        if e.winfo_class() == "TEntry" and e.get().count(".") == 2:
                            ilk = e.get() == date.today().replace(day=1).strftime("%d.%m.%Y")
                            e.delete(0, "end")
                            e.insert(0, "01.01.2026" if ilk else "31.12.2026")
            kok.stok_rapor_kapsam_secici.ayarla(PASIF, bildir=True)
            bekle(lambda: tablo.get_children())
            self.assertEqual({tablo.set(i, "stok_durumu") for i in tablo.get_children()}, {"Pasif"})

        dm.stok_demirbas_raporu_goster(kok)
        self.assertEqual(kok.stok_demirbas_kapsam_secici.kapsam(), AKTIF)
        from database.stok_demirbas_rapor_service import rapor

        yol = Path(self._ayar.name) / "d.xlsx"
        dm._excel(str(yol), rapor(kapsam="tumu")["satirlar"], kolonlar=["kod", "durum"], kapsam="Yalnızca aktif stoklar")
        ws = load_workbook(yol).active
        self.assertIn("Yalnızca aktif stoklar", ws["A1"].value)
        self.assertEqual([c.value for c in ws[2]], ["Kaynak kart id", "Kart Kodu", "Stok Durumu"])

        dlg = fe.FiyatliStokEkstreDialog(kok, stok_id=self.pasif)
        p = dlg.panel
        self.assertEqual(p.kapsam_secici.kapsam(), PASIF)
        p.baslangic.delete(0, "end")
        p.baslangic.insert(0, "01.01.2026")
        p.bitis.delete(0, "end")
        p.bitis.insert(0, "31.12.2026")
        p.yenile()
        durumlar = {p.tablo.set(i, "stok_durumu") for i in p.tablo.get_children()}
        self.assertIn("Pasif", durumlar)
        self.assertTrue(durumlar <= {"Pasif", "—"})
        veri = p._aktarim_verisi()
        self.assertTrue(veri["stok_durumu_kolonu"])
        fe.FiyatliStokEkstreService.excel_aktar(veri, str(yol))
        hucreler = [c.value for satir in load_workbook(yol).active.iter_rows() for c in satir]
        self.assertIn("Stok Durumu", hucreler)
        fe.FiyatliStokEkstreService.pdf_aktar(veri, str(Path(self._ayar.name) / "e.pdf"))
        p.tablo.configure(displaycolumns=[k for k in fe._KOLONLAR if k != "stok_durumu"])
        self.assertFalse(p._aktarim_verisi()["stok_durumu_kolonu"])
        p.kapsam_secici.ayarla(AKTIF, bildir=True)
        self.assertIsNone(p._sonuc)
        self.assertEqual(p.tablo.get_children(), ())


if __name__ == "__main__":
    unittest.main()
