"""Kartlı cari dekont ↔ bakiye ↔ Kâr/Zarar ve kronolojik yürüyen bakiye (izole veritabanı)."""
import threading
import unittest
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import func, select

from database import cari_dekont_kart as dk
from database import cari_yuruyen_bakiye as yb
from database.cari_bakiye_service import net_bakiye
from database.cari_dekont_service import CariDekontService as S
from database.cari_service import CariService
from database.database import get_session
from database.gelir_gider_kaynak import gelir_gider_ozeti
from database.models.cari import CariIslem, SatisHareketi
from database.models.finans import FinansHareketi, GiderFisi
from database.models.hizmet import HizmetHareketi, HizmetKarti
from database.muhasebe_entegrasyon import muhasebe_hook as GERCEK_HOOK
from tests.stok_test_ortami import StokOrtami

GUN = date(2026, 6, 15)


class Temel(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("dekont")
        self.addCleanup(self.o.kapat)
        self.assertEqual(self.o.engine.dialect.name, "sqlite")

    def hareket(self, cari, no, borc=0, alacak=0, gun=GUN, saat=None, tur="Açılış"):
        with get_session() as s:
            i = CariIslem(cari_id=cari, tarih=gun, islem_turu=tur, belge_no=no, aciklama=no,
                          borc=D(str(borc)), alacak=D(str(alacak)), islem_saati=saat)
            s.add(i)
            s.flush()
            return i.id

    def net(self, cari):
        return D(str(net_bakiye(cari)["bakiye"]))

    def say(self, model):
        with get_session() as s:
            return s.scalar(select(func.count()).select_from(model))


class DekontKartTest(Temel):
    def setUp(self):
        super().setUp()
        with get_session() as s:
            k = [HizmetKarti(hizmet_kodu="G1", hizmet_adi="Diğer gelir", hizmet_turu="GELIR"),
                 HizmetKarti(hizmet_kodu="D1", hizmet_adi="Yuvarlama", hizmet_turu="GIDER", gider_sinifi="ISLETME"),
                 HizmetKarti(hizmet_kodu="D2", hizmet_adi="Finans", hizmet_turu="GIDER", gider_sinifi="FINANS_MALI"),
                 HizmetKarti(hizmet_kodu="D3", hizmet_adi="Pasif", hizmet_turu="GIDER", gider_sinifi="ISLETME",
                             aktif=False),
                 HizmetKarti(hizmet_kodu="D4", hizmet_adi="Sınıfsız", hizmet_turu="GIDER")]
            s.add_all(k)
            s.flush()
            self.g1, self.d1, self.d2, self.pasif, self.sinifsiz = [x.id for x in k]

    def alacak(self, tutar="444.55", cari=None, **kw):
        kw.setdefault("hizmet_id", self.d1)
        kw.setdefault("tarih", GUN)
        return S.dekont_kaydet(cari or self.o.ted_id, dekont_tur="ALACAK", tutar=D(tutar), **kw)

    def borc(self, tutar="1000", **kw):
        kw.setdefault("hizmet_id", self.g1)
        return S.dekont_kaydet(self.o.mus_id, dekont_tur="BORC", tutar=D(tutar), tarih=GUN, **kw)

    def oz(self):
        return gelir_gider_ozeti(date(2026, 6, 1), date(2026, 6, 30))

    def test_gecersiz_kart_yazmaz(self):
        for kw in ({"hizmet_id": None}, {"hizmet_id": "fiyat"}, {"hizmet_id": self.g1},
                   {"hizmet_id": self.pasif}, {"hizmet_id": self.sinifsiz}, {"hizmet_id": 9999},
                   {"firma": "baska-firma"}, {"karsi_nitelik": "GELIR"}, {"karsi_nitelik": "BILANCO"},
                   {"tutar": "-5"}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.alacak(**kw)
        self.assertEqual((self.say(CariIslem), self.say(HizmetHareketi), self.say(SatisHareketi)), (0, 0, 0))

    def test_onizleme_yazmaz(self):
        self.assertEqual(S.dekont_kart_onizle(self.d1, "ALACAK")["gider_sinifi"], "ISLETME")
        self.assertEqual(self.say(HizmetHareketi), 0)

    def test_alacak_dekontu_bakiye_ve_kar_zarar(self):
        from database import kar_zarar_tablo_service as kz

        self.hareket(self.o.ted_id, "ACL1", borc="444.55", gun=date(2026, 6, 1))
        r = self.alacak(islem_saati="10:20:30")
        self.assertEqual((r["borc"], r["alacak"]), (D("0"), D("444.55")))
        self.assertEqual(self.net(self.o.ted_id), D("0"))
        with get_session() as s:
            defter = CariService._defter(s, self.o.ted_id)
        self.assertEqual((defter[0]["hareket_id"], defter[0]["kalan"]), (r["id"], D("0")))
        self.assertEqual(self.say(FinansHareketi), 0)
        self.assertEqual(self.o.hareket_sayisi(), 0)
        self.borc()
        self.assertEqual(self.net(self.o.mus_id), D("1000"))
        t = kz.donem_kaynagi(GUN, GUN)["satir"]
        self.assertEqual((t["diger_gelir"], t["toplam_gider"], t["sonuc"]),
                         (D("1000"), D("444.55"), D("555.45")))
        from database.gelir_tablosu_detay import _gider_kaydi

        detay = _gider_kaydi(self.oz()["gider_kayitlari"][0])
        self.assertEqual(detay["ac"]["id"], r["id"])
        self.assertEqual(kz.ayrinti_saatleri([detay]), {0: "10:20:30"})

    def test_tekrar_duzeltme_silme(self):
        r = self.alacak(istek_anahtari="anahtar-1")
        self.assertEqual(self.alacak(istek_anahtari="anahtar-1")["id"], r["id"])
        with self.assertRaisesRegex(ValueError, "farklı içerik"):
            self.alacak("10", istek_anahtari="anahtar-1")
        k = S.dekont_getir(r["id"])
        self.assertEqual(k["hizmet_id"], self.d1)
        ayni = S.dekont_guncelle(r["id"], tarih=GUN, tutar=k["tutar"], aciklama=k["aciklama"],
                                 hizmet_id=self.d1, surum=k["surum"])
        self.assertFalse(ayni["degisti"])
        S.dekont_guncelle(r["id"], tarih=GUN, tutar=D("500"), hizmet_id=self.d2, surum=k["surum"])
        with self.assertRaisesRegex(ValueError, "başka bir kullanıcı"):
            S.dekont_guncelle(r["id"], tarih=GUN, tutar=D("600"), hizmet_id=self.d1, surum=k["surum"])
        o = self.oz()
        self.assertEqual((o["O"], o["F"]), (D("0"), D("500")))
        self.assertEqual((self.say(CariIslem), self.say(HizmetHareketi)), (1, 1))
        with get_session() as s:
            kart = s.get(HizmetKarti, self.d2)
            kart.gider_sinifi, kart.hizmet_adi = "ARAC", "Yeni ad"
        self.assertEqual(self.oz()["F"], D("500"))
        self.assertEqual(S.dekont_getir(r["id"])["hizmet_adi"], "Finans")
        self.assertTrue(S.dekont_kalici_sil(r["id"], neden="test")["silindi"])
        self.assertFalse(S.dekont_kalici_sil(r["id"], neden="test")["silindi"])
        self.assertEqual((self.oz()["E"], self.net(self.o.ted_id), self.say(HizmetHareketi)), (D("0"), D("0"), 0))
        with get_session() as s:
            izler = s.execute(select(dk.G.c.islem, dk.G.c.kullanici).order_by(dk.G.c.id)).all()
        self.assertEqual([tuple(i) for i in izler],
                         [(x, "Test Admin") for x in ("KAYIT", "GUNCELLE", "SIL")])

    def test_eszamanli_ayni_anahtar(self):
        sonuc = []
        isler = [threading.Thread(target=lambda: sonuc.append(self.borc(istek_anahtari="es-1")["id"]))
                 for _ in range(3)]
        [i.start() for i in isler]
        [i.join() for i in isler]
        self.assertEqual((len(sonuc), len(set(sonuc)), self.say(CariIslem)), (3, 1, 1))

    def test_hata_tamamini_geri_alir(self):
        with patch.object(dk, "_muhasebe", side_effect=ValueError("muhasebe")):
            with self.assertRaises(ValueError):
                self.borc(istek_anahtari="hata-1")
        self.assertEqual((self.say(CariIslem), self.say(SatisHareketi), self.say(HizmetHareketi)), (0, 0, 0))
        self.assertFalse(self.borc("900", istek_anahtari="hata-1")["tekrar"])

    def test_eski_kartsiz_dekont(self):
        i = self.hareket(self.o.mus_id, "CAD-2026-0001", alacak=100, tur="Alacak Dekontu")
        self.assertIsNone(S.dekont_getir(i)["hizmet_id"])
        with self.assertRaises(ValueError):
            S.dekont_guncelle(i, tarih=GUN, tutar=D("100"))
        for _ in range(2):
            S.dekont_guncelle(i, tarih=GUN, tutar=D("100"), hizmet_id=self.d1)
        self.assertEqual((self.net(self.o.mus_id), self.say(CariIslem), self.oz()["E"]), (D("-100"), 1, D("100")))

    def test_ayri_fisteki_tutar_ikinci_kez_sayilmaz(self):
        i = self.hareket(self.o.mus_id, "CAD-2026-0001", alacak=100, tur="Alacak Dekontu")
        with get_session() as s:
            s.add(GiderFisi(belge_no="GF-1", tarih=GUN, gider_turu="HIZMET", tutar=D("100"), hizmet_id=self.d1,
                            bagli_belge_no="CAD-2026-0001", durum="AÇIK"))
        once = self.oz()["E"]
        self.assertEqual(once, D("100"))
        r = S.dekont_guncelle(i, tarih=GUN, tutar=D("100"), hizmet_id=self.d1)
        self.assertEqual(r["mevcut_kaynak_no"], "GF-1")
        self.assertEqual(self.oz()["E"], once)

    def test_fatura_tahsilati_sayilmaz(self):
        from database.satis_faturasi_service import SatisFaturasiService

        self.o.alis(5, 10, date(2026, 6, 1))
        f = self.o.satis(1, 100, date(2026, 6, 2))
        self.alacak("50", cari=self.o.mus_id)
        self.assertEqual(D(str(SatisFaturasiService.getir(f.id).tahsilat_tutari or 0)), D("0"))

    def test_muhasebe(self):
        from database.models.firma import Firma
        from database.models.genel_muhasebe import HesapPlani, MuhasebeFisi, MuhasebeHesapEsleme
        from database.muhasebelestirme_service import MuhasebelestirmeService as M

        p = patch("database.muhasebe_entegrasyon.muhasebe_hook", GERCEK_HOOK)
        p.start()
        self.addCleanup(p.stop)
        M.ayar_kaydet(gm_kullan=True, varsayilan="sonradan", turler={"cari_dekont": "otomatik"})
        with get_session() as s:
            firma = s.scalar(select(Firma.id))
            for anahtar, kod, tur in (("musteriler", "120.01.0009", "Aktif"), ("tedarikciler", "320.01.0009", "Pasif"),
                                      ("yurtici_satislar", "600.01.0009", "Gelir"),
                                      ("giderler", "770.01.0009", "Gider")):
                h = HesapPlani(firma_id=firma, hesap_kodu=kod, hesap_adi=anahtar, hesap_seviyesi=3, hesap_turu=tur,
                               borc_toplam=0, alacak_toplam=0, aktif=True)
                s.add(h)
                s.flush()
                e = s.scalar(select(MuhasebeHesapEsleme).where(MuhasebeHesapEsleme.anahtar == anahtar))
                if e is None:
                    s.add(MuhasebeHesapEsleme(firma_id=firma, anahtar=anahtar, aciklama=anahtar, hesap_id=h.id,
                                              aktif=True))
                else:
                    e.hesap_id, e.aktif = h.id, True
            s.get(HizmetKarti, self.d2).muhasebe_gider_kodu = "999.99.9999"
        with self.assertRaisesRegex(ValueError, "muhasebe gider kodu"):
            self.alacak(hizmet_id=self.d2)
        r = self.alacak()
        self.borc()
        with get_session() as s:
            fisler = {f.belge_no: {(x.hesap_kodu, D(str(x.borc)), D(str(x.alacak))) for x in f.satirlar}
                      for f in s.scalars(select(MuhasebeFisi).where(MuhasebeFisi.kaynak_turu == "cari_dekont"))}
        self.assertEqual(len(fisler), 2)
        self.assertEqual(fisler[r["belge_no"]], {("770.01.0009", D("444.55"), D("0")),
                                                 ("320.01.0009", D("0"), D("444.55"))})
        S.dekont_guncelle(r["id"], tarih=GUN, tutar=D("400"), hizmet_id=self.d1)
        S.dekont_kalici_sil(r["id"], neden="test")
        self.assertEqual(self.net(self.o.ted_id), D("0"))


def _k(i, no, borc=0, alacak=0, saat=None, gun=GUN, kaynak="cari_islem"):
    return {"hareket_id": i, "hareket_kaynak": kaynak, "belge_no": no, "tarih": gun, "islem_saati": saat,
            "borc": D(str(borc)), "alacak": D(str(alacak)), "tur": no}


class BakiyeSiraTest(unittest.TestCase):
    def seri(self, alis, odeme):
        return [_k(1, "DEVIR", alacak="55530.39", gun=date(2026, 6, 1)),
                _k(2, "ARAY000184", alacak="7756.22", saat=alis),
                _k(3, "OMK-2026-0179", borc="63731.16", saat=odeme)]

    def gorunum(self, liste):
        return [(k["belge_no"], k["kalan"]) for k in yb.sirala(yb.hesapla(liste))[:2]]

    def test_iki_sira(self):
        self.assertEqual(self.gorunum(self.seri("10:00", "11:00")),
                         [("OMK-2026-0179", D("444.55")), ("ARAY000184", D("-63286.61"))])
        self.assertEqual(self.gorunum(self.seri("12:30", "11:24:07")),
                         [("ARAY000184", D("444.55")), ("OMK-2026-0179", D("8200.77"))])

    def test_esit_ve_bilinmeyen_saat(self):
        liste = [_k(5, "A", 1, saat="09:00"), _k(4, "B", 1, saat="09:00"), _k(9, "C", 1),
                 _k(8, "D", 1, saat="00:00"), _k(7, "E", 1, saat="09:00", kaynak="satis_hareketi")]
        artan = [k["belge_no"] for k in yb.hesapla(liste)]
        self.assertEqual(artan, ["C", "D", "E", "B", "A"])
        self.assertEqual([k["belge_no"] for k in yb.sirala(liste)], artan[::-1])

    def test_kart_filtresi_deviri_korur(self):
        from cari_kart_ui import CariDialog

        liste = yb.hesapla(self.seri("10:00", "11:00"))
        alan = lambda v: SimpleNamespace(get=lambda: v)
        sahte = SimpleNamespace(_hareketler_cache=liste, hareket_tur_filtre=alan("Tümü"), hareket_arama=alan(""),
                                _hareket_tarih_araligi=lambda: (GUN, GUN, True),
                                _hareket_tarih_gun=CariDialog._hareket_tarih_gun)
        _, goster, _, _, meta = CariDialog._hareket_filtreli_satirlar(sahte)
        self.assertEqual([g["kalan"] for g in goster], [D("444.55"), D("-63286.61")])
        self.assertEqual(meta["devir"], D("-55530.39"))
        sahte.hareket_tur_filtre = alan("OMK-2026-0179")
        self.assertEqual(CariDialog._hareket_filtreli_satirlar(sahte)[1][0]["kalan"], D("444.55"))
        sahte.hareket_tur_filtre, sahte.hareket_arama = alan("Tümü"), alan("aray")
        self.assertEqual(CariDialog._hareket_filtreli_satirlar(sahte)[1][0]["kalan"], D("-63286.61"))


class EkstreOrtakTest(Temel):
    def test_defter_ekstre_mobil_ayni(self):
        from database.rapor_service import RaporService
        from mobil import okuma

        f = self.o.alis(10, 100, GUN)
        with get_session() as s:
            from database.models.alis_faturasi import AlisFaturasi
            s.get(AlisFaturasi, f.id).islem_saati = "12:00:00"
        self.hareket(self.o.ted_id, "ZZZ-1", borc=5000, saat="09:00:00", tur="Ödeme")
        self.hareket(self.o.ted_id, "AAA-1", borc=100, saat="15:00:00", tur="Ödeme")
        with get_session() as s:
            defter = CariService._defter(s, self.o.ted_id)
        beklenen = [(h["belge_no"], D(str(h["kalan"]))) for h in defter]
        self.assertEqual(beklenen, [("AAA-1", D("3900")), (f.fatura_no, D("3800")), ("ZZZ-1", D("5000"))])
        self.assertEqual(beklenen[0][1], self.net(self.o.ted_id))
        e = RaporService.musteri_ekstresi(self.o.ted_id)
        self.assertEqual([(h["belge_no"], h["bakiye"]) for h in e["satirlar"]], beklenen)
        d = RaporService.stok_detayli_ekstre(self.o.ted_id)
        self.assertEqual([(h["belge_no"], h["bakiye"]) for h in d["belgeler"]], beklenen)
        self.assertEqual(d["belgeler"][1]["tur"], "Alış Faturası")
        self.assertEqual(len(d["belgeler"][1]["stok_satirlari"]), 1)
        with patch.object(okuma, "gerekli", lambda *a: None):
            m = okuma.cari_hareketleri(self.o.ted_id, {}, tum=True)
            self.assertEqual([(h["belge_no"], h["bakiye"]) for h in m], beklenen)
            ikinci = okuma.cari_hareketleri(self.o.ted_id, {"sayfa": "2", "adet": "1"})["kayitlar"]
            self.assertEqual(ikinci[0]["bakiye"], D("3800"))
            self.assertEqual(okuma.cari_hareketleri(self.o.ted_id, {"q": "AAA"}, tum=True)[0]["bakiye"], D("3900"))
