"""Stok sayımı: kullanıcı onaylı muhasebe (197/397), sonuçlandırma, düzeltme, kalıcı silme, bilanço tutarlılığı.

İzole test veritabanında çalışır; gerçek firmaya sahte sayım yazılmaz.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select

from database.database import get_session
from database.models.cari import CariIslem, SatisHareketi
from database.models.finans import FinansHareketi
from database.models.genel_muhasebe import (
    HesapPlani,
    MuhasebeFisi,
    MuhasebeFisiSatiri,
    MuhasebeHesapEsleme,
)
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu
from database.models.stok_sayim import StokSayimFisi, StokSayimSatiri
from database import stok_sayim_muhasebe_service as ms
from database.muhasebe_service import defterde_kalan_fis, MuhasebeFisService, MuhasebeRaporService, MuhasebeService
from database.stok_sayim_service import StokSayimService
from tests.stok_test_ortami import StokOrtami

D = Decimal
BUGUN = date(2026, 9, 10)

HESAPLAR = (
    ("153.01.0001", "Ticari Mallar", "Aktif", "ticari_mallar"),
    ("197.01.0001", "Sayım ve Tesellüm Noksanları", "Aktif", "sayim_noksani_197"),
    ("397.01.0001", "Sayım ve Tesellüm Fazlaları", "Pasif", "sayim_fazlasi_397"),
    ("500.01.0001", "Sermaye", "Pasif", None),
    ("679.01.0001", "Diğer Olağandışı Gelirler", "Gelir", None),
    ("689.01.0001", "Diğer Olağandışı Giderler", "Gider", None),
    ("100.01.0001", "Kasa", "Aktif", None),
)


class Taban(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("sayim_muhasebe")
        with get_session() as s:
            self.depo_id = int(s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO")))
            firma_id = MuhasebeService.yerel_firma_id(s)
            for kod, ad, tur, anahtar in HESAPLAR:
                h = HesapPlani(firma_id=firma_id, hesap_kodu=kod, hesap_adi=ad, hesap_seviyesi=3, hesap_turu=tur,
                               borc_toplam=0, alacak_toplam=0, aktif=True)
                s.add(h)
                s.flush()
                if anahtar:
                    s.add(MuhasebeHesapEsleme(firma_id=firma_id, anahtar=anahtar, aciklama=anahtar,
                                              hesap_id=h.id, aktif=True))
        self._yedek = tempfile.TemporaryDirectory(prefix="sayim_yedek_")

    def tearDown(self):
        self._yedek.cleanup()
        self.o.kapat()

    # -- yardımcılar
    def sid(self, kod):
        with get_session() as s:
            return int(s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == kod)))

    def urun(self, kod, ad, pc, maliyet=10):
        self.o.urun_ekle(kod, ad)
        if pc:
            self.o.alis(pc, maliyet, date(2026, 9, 1), lot=f"L-{kod}", kod=kod)
        return self.sid(kod)

    def stok(self, kod):
        return self.o.lot_toplam(depo="ANA DEPO", kod=kod)

    def sayim(self, ornekler: dict[str, int]):
        """ornekler: kod -> sayılan. Taslak kaydedip uygular."""
        satirlar = [{"stok_id": self.sid(k), "sayilan_miktar": v} for k, v in ornekler.items()]
        fis = StokSayimService.taslak_kaydet(self.depo_id, BUGUN, satirlar)
        StokSayimService.uygula(fis)
        return fis

    def sayim_500_200(self):
        """Fazla 500 TL (A: PC10→60 @10), eksik 200 TL (B: PC30→10 @10). Net +300."""
        self.urun("A", "Ürün A", 10)
        self.urun("B", "Ürün B", 30)
        return self.sayim({"A": 60, "B": 10})

    def izler(self):
        with get_session() as s:
            return {
                "finans": s.scalar(select(func.count(FinansHareketi.id))),
                "cari": (s.scalar(select(func.count(CariIslem.id))), s.scalar(select(func.count(SatisHareketi.id)))),
                "mahsup": s.scalar(select(func.count(MuhasebeFisi.id)).where(MuhasebeFisi.kaynak_turu.like("stok_sayim%"))),
            }

    def bakiye(self, onek):
        """Defterde kalan (iptal olmayan) kesinleşmiş fişlerden borç-alacak."""
        with get_session() as s:
            b = s.scalar(
                select(func.coalesce(func.sum(MuhasebeFisiSatiri.borc - MuhasebeFisiSatiri.alacak), 0))
                .join(MuhasebeFisi, MuhasebeFisi.id == MuhasebeFisiSatiri.fis_id)
                .where(MuhasebeFisiSatiri.hesap_kodu.like(f"{onek}%"), defterde_kalan_fis())
            )
            return D(str(b or 0))


class OnayVeTaslakTest(Taban):
    def test_cari_gerekmez_onay_yalniz_stok_etkisi(self):
        self.urun("A", "Ürün A", 10)
        self.urun("B", "Ürün B", 30)
        once = self.izler()                                          # alış faturaları sonrası
        fis = self.sayim({"A": 60, "B": 10})
        self.assertEqual((self.stok("A"), self.stok("B")), (D("60"), D("10")))
        self.assertEqual(self.izler(), once)                       # cari/finans/muhasebe yok
        d = ms.durum(fis)
        self.assertEqual(d["kod"], ms.DURUM_BEKLIYOR)
        o = ms.onizleme(fis)
        self.assertEqual((o["fazla"], o["noksan"], o["net"]), (D("500.00"), D("200.00"), D("300.00")))
        self.assertTrue(o["hazirlanabilir"])
        self.assertEqual(self.izler(), once)                       # önizleme de kayıt üretmez

    def test_fisi_hazirla_yalniz_taslak_ve_tekrar_yok(self):
        fis = self.sayim_500_200()
        r = ms.fisi_hazirla(fis)
        self.assertTrue(r["yeni"])
        with get_session() as s:
            m = s.get(MuhasebeFisi, r["mahsup_fis_id"])
            self.assertEqual((m.durum, m.kaynak_turu, m.kaynak_id), ("Taslak", "stok_sayim", fis))
        self.assertEqual(self.bakiye("153"), D("0"))               # taslak defteri etkilemez
        r2 = ms.fisi_hazirla(fis)
        self.assertFalse(r2["yeni"])
        self.assertEqual(r2["mahsup_fis_id"], r["mahsup_fis_id"])
        self.assertEqual(self.izler()["mahsup"], 1)
        self.assertEqual(ms.durum(fis)["kod"], ms.DURUM_TASLAK)
        self.assertEqual((self.stok("A"), self.stok("B")), (D("60"), D("10")))   # stok ikinci kez etkilenmedi
        ms.taslagi_kaldir(fis)
        self.assertEqual(ms.durum(fis)["kod"], ms.DURUM_BEKLIYOR)

    def test_kesinlestirme_brut_197_397_gelir_gider_yok(self):
        fis = self.sayim_500_200()
        once = self.izler()
        ms.fisi_hazirla(fis, kesinlestir=True)
        ms.fisi_kesinlestir(fis)                                    # ikinci çağrı yeni fiş üretmez
        self.assertEqual(self.bakiye("397"), D("-500.00"))          # alacak 500
        self.assertEqual(self.bakiye("197"), D("200.00"))           # borç 200
        self.assertEqual(self.bakiye("153"), D("300.00"))           # +500 -200
        self.assertEqual((self.bakiye("6"), self.bakiye("7")), (D("0"), D("0")))
        self.assertEqual(self.izler()["finans"], once["finans"])
        self.assertEqual(self.izler()["cari"], once["cari"])
        self.assertEqual(self.izler()["mahsup"], 1)
        d = ms.durum(fis)
        self.assertEqual((d["kod"], d["fazla"], d["noksan"]), (ms.DURUM_GECICI, D("500.00"), D("200.00")))
        gt = MuhasebeRaporService.gelir_tablosu(date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual(sum(D(str(k[1])) for k in gt["kalemler"] if k[2] in ("gelir", "gider")), D("0"))

    def test_net_sifir_brut_ayri_kayit(self):
        self.urun("A", "A", 10)
        self.urun("B", "B", 10)
        fis = self.sayim({"A": 30, "B": 0})                         # +200 / -100? A:+20*10, B:-10*10
        o = ms.onizleme(fis)
        self.assertEqual((o["fazla"], o["noksan"]), (D("200.00"), D("100.00")))
        # net sıfır senaryosu: B 30 eksik de ekle
        self.urun("C", "C", 20)
        fis2 = self.sayim({"C": 0, "A": 50})                        # A +20 (200), C -20 (200)
        o2 = ms.onizleme(fis2)
        self.assertEqual((o2["fazla"], o2["noksan"], o2["net"]), (D("200.00"), D("200.00"), D("0.00")))
        ms.fisi_hazirla(fis2, kesinlestir=True)
        self.assertEqual((self.bakiye("397"), self.bakiye("197")), (D("-200.00"), D("200.00")))

    def test_eksik_esleme_uydurma_hesap_yok(self):
        fis = self.sayim_500_200()
        with get_session() as s:
            e = s.scalar(select(MuhasebeHesapEsleme).where(MuhasebeHesapEsleme.anahtar == "sayim_noksani_197"))
            e.aktif = False
        o = ms.onizleme(fis)
        self.assertFalse(o["hazirlanabilir"])
        self.assertTrue(o["hesap_sorunlari"])
        with self.assertRaises(ms.SayimMuhasebeEslemeHatasi):
            ms.fisi_hazirla(fis)
        self.assertEqual(self.izler()["mahsup"], 0)


class SonuclandirmaTest(Taban):
    def hazir(self):
        fis = self.sayim_500_200()
        ms.fisi_hazirla(fis, kesinlestir=True)
        return fis

    def test_sonuclandirma_tek_kez_ve_rapora_yansir(self):
        fis = self.hazir()
        r = ms.sonuclandir(fis, "FAZLA", karsi_hesap_kodu="679.01.0001", neden="Sayım fazlası tespit edildi",
                           kesinlestir=True)
        self.assertEqual((r["tutar"], r["kalan"]), (D("500.00"), D("0.00")))
        with self.assertRaises(ValueError):
            ms.sonuclandir(fis, "FAZLA", karsi_hesap_kodu="679.01.0001", neden="Sayım fazlası tekrar")
        self.assertEqual(self.bakiye("397"), D("0"))
        self.assertEqual(self.bakiye("679"), D("-500.00"))
        ms.sonuclandir(fis, "NOKSAN", karsi_hesap_kodu="689.01.0001", neden="Sayım noksanı gider", kesinlestir=True)
        self.assertEqual((self.bakiye("197"), self.bakiye("689")), (D("0"), D("200.00")))
        d = ms.durum(fis)
        self.assertEqual(d["kod"], ms.DURUM_SONUCLANDI)
        bk = ms.bilgi_kutusu(date(2026, 12, 31))
        self.assertEqual((bk["sonuclanan_fazla"], bk["sonuclanan_noksan"], bk["sonuclanan_net"]),
                         (D("500.00"), D("200.00"), D("300.00")))
        self.assertEqual(bk["bekleyen_net"], D("0.00"))

    def test_kismi_taslak_kalan_ve_geri_alma(self):
        fis = self.hazir()
        r = ms.sonuclandir(fis, "FAZLA", karsi_hesap_kodu="679.01.0001", tutar="200",
                           neden="Kısmi sonuçlandırma deneme")
        self.assertEqual(r["kalan"], D("300.00"))
        with self.assertRaises(ValueError):                         # taslak da ayrılmış sayılır
            ms.sonuclandir(fis, "FAZLA", karsi_hesap_kodu="679.01.0001", tutar="400", neden="Fazla tutar deneme")
        self.assertEqual(self.bakiye("679"), D("0"))                # taslak defteri etkilemez
        ms.sonuc_kesinlestir(r["sonuc_id"])
        self.assertEqual(ms.durum(fis)["kod"], ms.DURUM_KISMEN)
        ms.sonuc_iptal(r["sonuc_id"], "Yanlış hesap")
        self.assertEqual((self.bakiye("679"), self.bakiye("397")), (D("0"), D("-500.00")))

    def test_yasak_karsi_hesap_ve_personel_belge(self):
        fis = self.hazir()
        for kod in ("100.01.0001", "153.01.0001", "197.01.0001"):
            with self.assertRaises(ValueError):
                ms.sonuclandir(fis, "NOKSAN", karsi_hesap_kodu=kod, neden="Yasak hesaba deneme")
        with self.assertRaises(ValueError):                         # belgesiz personel
            ms.sonuclandir(fis, "NOKSAN", karsi_hesap_kodu="135.01.0001", neden="Personel kaynaklı", neden_turu="PERSONEL")
        with self.assertRaises(ValueError):                         # neden kısa
            ms.sonuclandir(fis, "NOKSAN", karsi_hesap_kodu="689.01.0001", neden="x")
        self.assertEqual(self.bakiye("689"), D("0"))


class DuzeltSilTest(Taban):
    def test_pc20_sayilan30_sonra_25_net_arti_5(self):
        self.urun("P", "Ürün P", 20)
        fis = self.sayim({"P": 30})
        self.assertEqual(self.stok("P"), D("30"))
        r = StokSayimService.duzelt(fis, [{"stok_id": self.sid("P"), "sayilan_miktar": 25}], "Yanlış sayıldı")
        self.assertEqual(r["degisen_satir"], 1)
        self.assertEqual(r["satirlar"][0]["delta"], D("-5"))
        self.assertEqual(self.stok("P"), D("25"))
        g = StokSayimService.getir(fis)
        satir = g["satirlar"][0]
        self.assertEqual((satir["sistem_miktar"], satir["sayilan_miktar"], satir["fark"]), (D("20"), D("25"), D("5")))
        of = StokSayimService.olusan_fisler(fis)
        self.assertEqual(sum((x["miktar"] for x in of["giris"]), D("0")) - sum((x["miktar"] for x in of["cikis"]), D("0")), D("5"))
        r2 = StokSayimService.duzelt(fis, [{"stok_id": self.sid("P"), "sayilan_miktar": 25}], "Aynı değer")
        self.assertEqual(r2["degisen_satir"], 0)                    # tekrar değişiklik yazmaz
        self.assertEqual(self.stok("P"), D("25"))

    def test_duzelt_bagli_muhasebe_onay_ister_ve_cozer(self):
        fis = self.sayim_500_200()
        ms.fisi_hazirla(fis, kesinlestir=True)
        with self.assertRaises(ms.SayimMuhasebeBagliHatasi):
            StokSayimService.duzelt(fis, [{"stok_id": self.sid("A"), "sayilan_miktar": 40}], "Düzeltme")
        self.assertEqual(self.stok("A"), D("60"))                   # hiçbir şey yazılmadı
        StokSayimService.duzelt(fis, [{"stok_id": self.sid("A"), "sayilan_miktar": 40}], "Düzeltme", muhasebe_coz=True)
        self.assertEqual(self.stok("A"), D("40"))
        self.assertEqual(ms.durum(fis)["kod"], ms.DURUM_BEKLIYOR)   # ters kayıt, yeniden hazırlanır
        self.assertEqual((self.bakiye("397"), self.bakiye("197")), (D("0"), D("0")))
        ms.fisi_hazirla(fis, kesinlestir=True)
        self.assertEqual((self.bakiye("397"), self.bakiye("197")), (D("-300.00"), D("200.00")))

    def test_kalici_sil_yedek_ve_yalniz_kendi_etkisi(self):
        self.urun("A", "Ürün A", 10)
        self.urun("B", "Ürün B", 30)
        fis = self.sayim({"A": 60, "B": 10})
        ozet = StokSayimService.silme_ozeti(fis)
        self.assertTrue(ozet["silinebilir"])
        self.assertEqual(ozet["hareket"], 2)
        r = StokSayimService.kalici_sil(fis, "Deneme sayımı", yedek_klasoru=self._yedek.name)
        self.assertTrue(Path(r["yedek"]).exists())
        veri = json.loads(Path(r["yedek"]).read_text(encoding="utf-8"))
        self.assertEqual(veri["fis"]["fis_no"], r["fis_no"])
        self.assertEqual((self.stok("A"), self.stok("B")), (D("10"), D("30")))
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count(StokSayimFisi.id))), 0)
            self.assertEqual(s.scalar(select(func.count(StokSayimSatiri.id))), 0)
            self.assertEqual(s.scalar(select(func.count(StokHareketi.id)).where(
                StokHareketi.hareket_turu.in_(("SAYIM GİRİŞ", "SAYIM ÇIKIŞ")))), 0)
        with self.assertRaises(ValueError):                         # silinmiş kayıt tekrar silinmez
            StokSayimService.kalici_sil(fis, "Tekrar", yedek_klasoru=self._yedek.name)

    def test_kalici_sil_sonraki_gercek_satis_varsa_reddeder(self):
        self.urun("A", "Ürün A", 10)
        fis = self.sayim({"A": 60})
        self.o.satis(55, 20, date(2026, 9, 11), kod="A")            # sayım fazlası kullanıldı
        ozet = StokSayimService.silme_ozeti(fis)
        self.assertFalse(ozet["silinebilir"])
        with self.assertRaises(ValueError) as ctx:
            StokSayimService.kalici_sil(fis, "Silmek istiyorum", yedek_klasoru=self._yedek.name)
        self.assertIn("satış", str(ctx.exception).lower())
        with self.assertRaises(ValueError):
            StokSayimService.iptal(fis, "İptal")
        self.assertEqual(self.stok("A"), D("5"))                    # gerçek satış korundu
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count(StokSayimFisi.id))), 1)

    def test_kalici_sil_bagli_muhasebe_onay_ve_ters_kayit(self):
        fis = self.sayim_500_200()
        ms.fisi_hazirla(fis, kesinlestir=True)
        ms.sonuclandir(fis, "FAZLA", karsi_hesap_kodu="679.01.0001", neden="Sayım fazlası sonucu", kesinlestir=True)
        with self.assertRaises(ms.SayimMuhasebeBagliHatasi):
            StokSayimService.kalici_sil(fis, "Sil", yedek_klasoru=self._yedek.name)
        r = StokSayimService.kalici_sil(fis, "Sil", muhasebe_coz=True, yedek_klasoru=self._yedek.name)
        self.assertEqual(len(r["muhasebe_cozulen"]), 2)
        for onek in ("153", "197", "397", "679"):
            self.assertEqual(self.bakiye(onek), D("0"))
        self.assertEqual((self.stok("A"), self.stok("B")), (D("10"), D("30")))

    def test_taslak_kalici_sil_stoga_dokunmaz(self):
        self.urun("A", "A", 10)
        fis = StokSayimService.taslak_kaydet(self.depo_id, BUGUN, [{"stok_id": self.sid("A"), "sayilan_miktar": 3}])
        StokSayimService.kalici_sil(fis, "Taslak temizliği", yedek_klasoru=self._yedek.name)
        self.assertEqual(self.stok("A"), D("10"))


class BilancoTutarlilikTest(Taban):
    def test_genel_bilanco_100000_to_100300_ve_bilgi_kutusu(self):
        with get_session() as s:
            firma_id = MuhasebeService.yerel_firma_id(s)
            hid = {h.hesap_kodu: h.id for h in s.scalars(select(HesapPlani).where(HesapPlani.firma_id == firma_id))}
        MuhasebeFisService.kaydet({
            "fis_tarihi": date(2026, 9, 1), "fis_turu": "Mahsup Fişi", "durum": "Kesinleşmiş", "aciklama": "Açılış",
            "satirlar": [
                {"hesap_id": hid["153.01.0001"], "borc": D("100000"), "alacak": D("0"), "aciklama": "stok"},
                {"hesap_id": hid["500.01.0001"], "borc": D("0"), "alacak": D("100000"), "aciklama": "sermaye"},
            ]})
        b0 = MuhasebeRaporService.bilanco(date(2026, 12, 31))
        self.assertEqual((b0["aktif_toplam"], b0["pasif_toplam"]), (D("100000"), D("100000")))
        fis = self.sayim_500_200()
        bk0 = ms.bilgi_kutusu(date(2026, 12, 31))
        self.assertEqual((bk0["fazlalik"], bk0["noksanlik"], bk0["net"]), (D("500.00"), D("200.00"), D("300.00")))
        self.assertEqual(bk0["bekleyen_net"], D("300.00"))
        # bilgi kutusu bilanço toplamını DEĞİŞTİRMEZ (kesinleşmiş kayıt yok)
        b1 = MuhasebeRaporService.bilanco(date(2026, 12, 31))
        self.assertEqual((b1["aktif_toplam"], b1["pasif_toplam"]), (D("100000"), D("100000")))
        ms.fisi_hazirla(fis, kesinlestir=True)
        b2 = MuhasebeRaporService.bilanco(date(2026, 12, 31))
        kalem = {h["hesap_kodu"]: h["bakiye"] for g in b2["aktif"] + b2["pasif"] for h in g["hesaplar"]}
        self.assertEqual(kalem["153.01.0001"], D("100300.00"))
        self.assertEqual(kalem["197.01.0001"], D("200.00"))
        self.assertEqual(kalem["397.01.0001"], D("500.00"))
        self.assertEqual((b2["aktif_toplam"], b2["pasif_toplam"]), (D("100500.00"), D("100500.00")))
        self.assertTrue(b2["dengeli"])
        grup = {g["kod"]: g["toplam"] for g in b2["pasif"]}
        self.assertEqual((grup["3"], grup["5"]), (D("500.00"), D("100000")))
        bk = ms.bilgi_kutusu(date(2026, 12, 31))
        self.assertEqual((bk["net"], bk["bekleyen_net"], bk["gecici_fazla"], bk["gecici_noksan"]),
                         (D("300.00"), D("0.00"), D("500.00"), D("200.00")))
        gt = MuhasebeRaporService.gelir_tablosu(date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual(D(str(gt["kalemler"][-1][1])), D("0"))   # net kâr/zarar: gelir/gider oluşmadı


if __name__ == "__main__":
    unittest.main()

