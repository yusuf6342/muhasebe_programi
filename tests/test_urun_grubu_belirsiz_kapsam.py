"""Ürün grubu özeti — Belirsiz / Grupsuz / pasif grup ve özet↔ayrıntı tutarlılığı.

Kök neden (DNM_D2): pasif ana grubu olan kartların satışı özette «Belirsiz»e yazılıyor,
ayrıntıda ise yalnız gerçek «belirsiz» sınıfı arandığı için boş kalıp tüm tutar tek
«Yuvarlama / özet dağıtım farkı» satırıyla gösteriliyordu. Artık tek ortak dağıtım var.
"""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from database import giris_ozet_service as go
from database.database import get_session
from database.models.satis_faturasi import SatisFaturasiSatiri
from database.models.stok import StokGrubu, StokKarti
from database.satis_faturasi_service import SatisFaturasiService
from database.satis_iade_faturasi_service import SatisIadeFaturasiService
from database.stok_grup_service import SEVIYE_ALT, SEVIYE_ANA, SEVIYE_TALI
from tests.stok_test_ortami import StokOrtami

D = Decimal
GUN = date(2026, 10, 10)
ONCEKI_AY = date(2026, 9, 5)


def _satir(kod: str, miktar, fiyat, iskonto=0, kdv=20) -> dict:
    return {
        "urun_kodu": kod, "urun_adi": kod, "miktar": D(str(miktar)), "birim": "Adet",
        "birim_fiyat": D(str(fiyat)), "iskonto_orani": D(str(iskonto)), "kdv_orani": D(str(kdv)),
    }


class UrunGrubuBelirsizKapsamTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("ug_belirsiz")
        go.onbellegi_temizle()
        with get_session() as s:
            aktif = StokGrubu(kod="A1", ad="Aktif Ana", seviye=SEVIYE_ANA, sira_no=10, aktif=True)
            pasif = StokGrubu(kod="P1", ad="Pasif Ana", seviye=SEVIYE_ANA, sira_no=20, aktif=False)
            s.add_all([aktif, pasif])
            s.flush()
            pasif_tali = StokGrubu(kod="PT", ad="Pasif Tali", seviye=SEVIYE_TALI, parent_id=pasif.id,
                                   sira_no=1, aktif=True)
            aktif_tali = StokGrubu(kod="AT", ad="Aktif Tali", seviye=SEVIYE_TALI, parent_id=aktif.id,
                                   sira_no=1, aktif=True)
            s.add_all([pasif_tali, aktif_tali])
            s.flush()
            self.aktif_id, self.pasif_id = int(aktif.id), int(pasif.id)
            self.pasif_tali_id, self.aktif_tali_id = int(pasif_tali.id), int(aktif_tali.id)
            u1 = s.scalar(s.query(StokKarti).filter(StokKarti.stok_kodu == "U001").statement)
            u1.ana_grup_id = aktif.id                                    # aktif ana grup
            s.add_all([
                StokKarti(stok_kodu="U002", stok_adi="Pasif gruplu", birim="Adet", aktif=True, is_deleted=False,
                          minimum_stok=D("0"), ana_grup_id=pasif.id),
                StokKarti(stok_kodu="U003", stok_adi="Pasif tali", birim="Adet", aktif=True, is_deleted=False,
                          minimum_stok=D("0"), ana_grup_id=pasif.id, tali_grup_id=pasif_tali.id),
                StokKarti(stok_kodu="U004", stok_adi="Grupsuz ürün", birim="Adet", aktif=True, is_deleted=False,
                          minimum_stok=D("0")),
                StokKarti(stok_kodu="U005", stok_adi="Kopuk grup", birim="Adet", aktif=True, is_deleted=False,
                          minimum_stok=D("0"), ana_grup_id=aktif.id, tali_grup_id=pasif_tali.id),  # tali başka ana altında
                StokKarti(stok_kodu="U006", stok_adi="Pasif kart", birim="Adet", aktif=False, is_deleted=False,
                          minimum_stok=D("0"), ana_grup_id=aktif.id, tali_grup_id=aktif_tali.id),
            ])
        for kod in ("U001", "U002", "U003", "U004", "U005", "U006"):
            self.o.alis(20, 10, date(2026, 9, 1), kod=kod)

    def tearDown(self):
        self.o.kapat()
        go.onbellegi_temizle()

    # —— yardımcılar ——
    def _satis(self, tarih, satirlar, **baslik):
        f = SatisFaturasiService.kaydet(
            {"fatura_tarihi": tarih, "vade_tarihi": tarih, "cari_id": self.o.mus_id, "depo": "ANA DEPO",
             "odeme_tutari": D("0"), "sales_person_id": 1, **baslik},
            satirlar,
        )
        SatisFaturasiService.onayla(f.id)
        return f

    def _iade(self, tarih, satirlar):
        return SatisIadeFaturasiService.kaydet(
            {"iade_tarihi": tarih, "cari_id": self.o.mus_id, "depo": "ANA DEPO", "aciklama": None,
             "iade_odeme_tutari": D("0")},
            satirlar,
        )

    def _kok(self):
        with get_session() as s:
            return go.urun_grubu_satis_bolumu(go._Baglam(s, GUN, GUN, None))

    def _detay(self, tur, hedef_id=None, donem="aylik", **kw):
        with get_session() as s:
            b = go._Baglam(s, GUN, GUN, None)
            return go.urun_grubu_urun_detayi(b, tur=tur, hedef_id=hedef_id, donem=donem, **kw)

    def _yapay_satir_yok(self, sonuc):
        for u in sonuc["urunler"]:
            self.assertNotIn("Yuvarlama", u["urun_adi"])
            self.assertNotIn("özet dağıtım farkı", u["urun_adi"])

    # —— testler ——
    def test_silinen_grup_acilista_dirilmez_ve_panelde_gorunmez(self):
        """09.12'de silinen gruplar 21.12 açılışında seçenek adından yeniden oluşmuştu."""
        from datetime import datetime

        from database.models.stok import StokSecenek
        from database.stok_grup_service import StokGrupService

        silinecek = StokGrupService.ekle(seviye=SEVIYE_ANA, ad="VİDA VE UÇ GRUBU")
        elle = StokGrupService.ekle(seviye=SEVIYE_ANA, ad="YENİ BOŞ GRUP")
        StokGrupService.sil(silinecek["id"])
        with get_session() as s:
            self.assertIn("VİDA VE UÇ GRUBU", list(s.scalars(StokSecenek.__table__.select().with_only_columns(
                StokSecenek.ad))))
        self.assertEqual(StokGrupService.migration_rapor_grubundan()["olusan_ana_grup"], 0)
        # Eski sürümün canlıda bıraktığı kabuk
        with get_session() as s:
            kabuk = StokGrubu(kod="VİDAVEUÇGRUBU", ad="VİDA VE UÇ GRUBU", seviye=SEVIYE_ANA, sira_no=0,
                              aktif=True, olusturma_tarihi=datetime.now())
            s.add(kabuk)
            s.flush()
            kabuk_id = int(kabuk.id)
        self._satis(GUN, [_satir("U001", 1, 100)])
        ilk = self._kok()
        go.onbellegi_temizle()
        for kok in (ilk, self._kok()):
            idler = [x["id"] for x in kok["satirlar"]]
            self.assertNotIn(kabuk_id, idler)
            self.assertIn(elle["id"], idler)  # tutarı sıfır diye elle açılmış grup gizlenmez
            self.assertEqual(sum((x["aylik_net"] for x in kok["satirlar"]), D("0")), kok["genel"]["aylik"])
        with get_session() as s:
            self.assertTrue(s.get(StokGrubu, kabuk_id).aktif)  # kayıt silinmez, pasife alınmaz
            s.scalar(StokKarti.__table__.select().with_only_columns(StokKarti.id))
            k = s.get(StokKarti, s.scalar(StokKarti.__table__.select().with_only_columns(StokKarti.id).where(
                StokKarti.stok_kodu == "U004")))
            k.ana_grup_id = kabuk_id
        go.onbellegi_temizle()
        self.assertIn(kabuk_id, [x["id"] for x in self._kok()["satirlar"]])  # kart bağlanırsa kullanımdadır

    def test_pasif_grup_belirsize_dusmez_gercek_grup_satiri_olur(self):
        self._satis(GUN, [_satir("U001", 1, 100), _satir("U002", 2, 100), _satir("U003", 1, 50)])
        kok = self._kok()
        satirlar = {x["id"]: x for x in kok["satirlar"]}
        self.assertEqual(satirlar["belirsiz"]["aylik_net"], D("0.00"))
        pasif = satirlar[self.pasif_id]
        self.assertTrue(pasif["pasif"])
        self.assertIn("(pasif)", pasif["ad"])
        self.assertEqual(pasif["aylik_net"], D("300.00"))          # (2×100 + 1×50) × 1,2 KDV dahil
        self.assertEqual(satirlar[self.aktif_id]["aylik_net"], D("120.00"))
        toplam = sum((x["aylik_net"] for x in kok["satirlar"]), D("0"))
        self.assertEqual(toplam, kok["genel"]["aylik"])
        self.assertEqual(kok["aciklanamayan_fark"], {"gunluk": D("0.00"), "aylik": D("0.00")})
        # Ayrıntı: pasif grup gerçek ürünleri listeler, toplam tıklanan tutara eşit, yapay satır yok
        det = self._detay("grup", self.pasif_id, beklenen_net=pasif["aylik_net"])
        self._yapay_satir_yok(det)
        self.assertEqual(det["net"], pasif["aylik_net"])
        self.assertEqual(det["aciklanamayan_fark"], D("0.00"))
        self.assertEqual({u["urun_kodu"] for u in det["urunler"]}, {"U002", "U003"})
        self.assertTrue(all("pasif grup" in u["grup_durumu"] for u in det["urunler"]))
        # Belirsiz ayrıntısı boş ve yapay satır içermez
        bel = self._detay("belirsiz", beklenen_net=D("0"))
        self.assertEqual(bel["urunler"], [])
        self.assertEqual(bel["net"], D("0.00"))

    def test_belirsiz_yalniz_cozulemeyen_baglanti_ve_nedeni_gorunur(self):
        self._satis(GUN, [_satir("U005", 1, 100), _satir("U004", 1, 100)])
        kok = self._kok()
        satirlar = {x["id"]: x for x in kok["satirlar"]}
        self.assertEqual(satirlar["belirsiz"]["aylik_net"], D("120.00"))
        self.assertEqual(satirlar["grupsuz"]["aylik_net"], D("120.00"))
        self.assertEqual(sum((x["aylik_net"] for x in kok["satirlar"]), D("0")), kok["genel"]["aylik"])
        neden = {n["neden"]: n for n in kok["belirsiz_nedenleri"]}
        self.assertIn("GRUP_ZINCIR", neden)
        self.assertEqual(neden["GRUP_ZINCIR"]["aylik"], D("120.00"))
        det = self._detay("belirsiz", beklenen_net=satirlar["belirsiz"]["aylik_net"])
        self._yapay_satir_yok(det)
        self.assertEqual([u["urun_kodu"] for u in det["urunler"]], ["U005"])
        self.assertIn("Belirsiz", det["urunler"][0]["grup_durumu"])
        self.assertEqual(det["net"], D("120.00"))
        self.assertEqual(len(det["kaynak_satirlari"]), 1)
        ks = det["kaynak_satirlari"][0]
        self.assertTrue(ks["belge_no"] and ks["satir_id"] and ks["belge_id"])
        # Grupsuz gerçek ürün adı/miktarıyla
        gs = self._detay("grupsuz", beklenen_net=satirlar["grupsuz"]["aylik_net"])
        self.assertEqual([(u["urun_kodu"], u["net_miktar"]) for u in gs["urunler"]], [("U004", D("1.00"))])

    def test_kart_bulunamayan_satir_kaybolmaz(self):
        f = self._satis(GUN, [_satir("U004", 1, 100)])
        with get_session() as s:
            satir = s.query(SatisFaturasiSatiri).filter_by(fatura_id=f.id).one()
            satir.urun_kodu = "YOK-KART-1"
        go.onbellegi_temizle()
        kok = self._kok()
        satirlar = {x["id"]: x for x in kok["satirlar"]}
        self.assertEqual(satirlar["belirsiz"]["aylik_net"], D("120.00"))
        det = self._detay("belirsiz", beklenen_net=D("120.00"))
        self.assertEqual(det["urunler"][0]["urun_kodu"], "YOK-KART-1")
        self.assertIn("stok kartında bulunamadı", det["urunler"][0]["grup_durumu"])
        self.assertEqual(det["aciklanamayan_fark"], D("0.00"))

    def test_fark_varsa_yapay_satir_eklenmez_aciklanamayan_gosterilir(self):
        self._satis(GUN, [_satir("U001", 1, 100)])
        det = self._detay("grup", self.aktif_id, beklenen_net=D("999.00"))   # eski/yanlış veri anı
        self._yapay_satir_yok(det)
        self.assertEqual(det["net"], D("120.00"))
        self.assertEqual(det["beklenen"], D("999.00"))
        self.assertEqual(det["aciklanamayan_fark"], D("879.00"))
        self.assertTrue(any("AÇIKLANAMAYAN" in u for u in det["uyarilar"]))

    def test_iskonto_kdv_ve_donem_disi_satis_donem_ici_iade(self):
        # farklı KDV + satır iskontosu; dönem dışı satış + dönem içi iade (iade kendi tarihinde negatif)
        self._satis(GUN, [_satir("U001", 3, 100, iskonto=10, kdv=20), _satir("U002", 1, 99.99, kdv=10)])
        self._satis(ONCEKI_AY, [_satir("U003", 2, 50)])
        self._iade(GUN, [_satir("U003", 1, 50)])
        kok = self._kok()
        self.assertEqual(sum((x["aylik_net"] for x in kok["satirlar"]), D("0")), kok["genel"]["aylik"])
        self.assertEqual(sum((x["gunluk_net"] for x in kok["satirlar"]), D("0")), kok["genel"]["gunluk"])
        genel = self._detay("genel", beklenen_net=kok["genel"]["aylik"])
        self.assertEqual(genel["net"], kok["genel"]["aylik"])
        self.assertEqual(genel["aciklanamayan_fark"], D("0.00"))
        u3 = next(u for u in genel["urunler"] if u["urun_kodu"] == "U003")
        self.assertEqual(u3["iade_miktar"], D("1.00"))
        self.assertEqual(u3["net_tutar"], D("-60.00"))                 # dönem dışı satış ayda yok; yalnız iade
        gunluk = self._detay("genel", donem="gunluk", beklenen_net=kok["genel"]["gunluk"])
        self.assertEqual(gunluk["net"], kok["genel"]["gunluk"])
        # Her grup özeti = kendi ürün ayrıntısı toplamı
        for x in kok["satirlar"]:
            if x["tur"] == "grup":
                d = self._detay("grup", x["id"], beklenen_net=x["aylik_net"])
                self.assertEqual(d["net"], x["aylik_net"])

    def test_pasif_urun_karti_ve_tali_toplamlari_tek_sayilir(self):
        self._satis(GUN, [_satir("U006", 1, 100), _satir("U001", 1, 100)])
        kok = self._kok()
        self.assertEqual(next(x for x in kok["satirlar"] if x["id"] == self.aktif_id)["aylik_net"], D("240.00"))
        with get_session() as s:
            alt = go.urun_grubu_satis_bolumu(go._Baglam(s, GUN, GUN, None), parent_id=self.aktif_id)
        by = {x["id"]: x for x in alt["satirlar"]}
        self.assertEqual(by[self.aktif_tali_id]["aylik_net"], D("120.00"))
        self.assertEqual(by[f"dogrudan:{self.aktif_id}"]["aylik_net"], D("120.00"))
        self.assertEqual(alt["secili_toplam"]["aylik"], D("240.00"))

    def test_fifo_ozet_ve_bilesenler_esit_pasif_grup_dahil(self):
        kok = self._kok()
        fifo_satir_toplam = sum((x["fifo_stok"] for x in kok["satirlar"]), D("0"))
        self.assertEqual(fifo_satir_toplam, kok["genel"]["fifo_stok"])
        pasif = next(x for x in kok["satirlar"] if x["id"] == self.pasif_id)
        self.assertGreater(pasif["fifo_stok"], D("0"))                  # 2 kart × 20 × 10
        self.assertEqual(next(x for x in kok["satirlar"] if x["id"] == "belirsiz")["fifo_stok"] >= D("0"), True)
        det = self._detay("grup", self.pasif_id, fifo_dahil=True, beklenen_fifo=pasif["fifo_stok"])
        self.assertEqual(det["fifo_toplam"], pasif["fifo_stok"])
        self.assertEqual({x["stok_kodu"] for x in det["fifo_kalemleri"]}, {"U002", "U003"})
        self.assertTrue(all(x["depo"] for x in det["fifo_kalemleri"]))
        self.assertFalse(any("AÇIKLANAMAYAN" in u for u in det["uyarilar"]))
        genel = self._detay("genel", fifo_dahil=True, beklenen_fifo=kok["genel"]["fifo_stok"])
        self.assertEqual(genel["fifo_toplam"], kok["genel"]["fifo_stok"])

    def test_rapor_yazma_uretmez(self):
        from sqlalchemy import func, select

        from database.models.cari import SatisHareketi
        from database.models.finans import FinansHareketi
        from database.models.stok import StokHareketi

        self._satis(GUN, [_satir("U002", 1, 100)])

        def sayac():
            with get_session() as s:
                return tuple(
                    int(s.scalar(select(func.count()).select_from(m)) or 0)
                    for m in (SatisHareketi, FinansHareketi, StokHareketi)
                )

        once = sayac()
        kok = self._kok()
        self._detay("grup", self.pasif_id, fifo_dahil=True, beklenen_fifo=kok["genel"]["fifo_stok"])
        self._detay("belirsiz")
        self.assertEqual(sayac(), once)


if __name__ == "__main__":
    unittest.main()
