"""Arızalı ürün / servis takibi kabul testleri (izole veritabanı)."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from sqlalchemy import func, select, text, update  # noqa: E402

import database.models.personel  # noqa: E402,F401
from database import servis_takip_service as srv  # noqa: E402
from database.access import AccessError  # noqa: E402
from database.database import Base, get_session  # noqa: E402
from database.models.cari import Cari  # noqa: E402
from database.models.personel import Personel  # noqa: E402
from database.session_manager import oturum  # noqa: E402
from stok_test_ortami import StokOrtami  # noqa: E402


def A():
    return uuid.uuid4().hex


def G(n):
    return date(2026, 3, n).isoformat()


def resim():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(b, "PNG")
    return b.getvalue()


def pdf_metin(veri):
    import fitz
    with fitz.open(stream=veri, filetype="pdf") as d:
        return " ".join(" ".join(p.get_text().split()) for p in d)


class ServisTakipTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("servis")
        self.addCleanup(self.o.kapat)
        y = patch("database.user_audit.audit_document")
        self.denetim = y.start()
        self.addCleanup(y.stop)
        with get_session() as s:
            ps = [Personel(kod=f"P{i}", ad=a, soyad=b) for i, (a, b) in
                  enumerate((("Ali", "Kabul"), ("Veli", "Sorumlu"), ("Ayşe", "Teslim")))]
            s.add_all(ps)
            s.flush()
            self.p1, self.p2, self.p3 = [p.id for p in ps]

    def kabul(self, satirlar=None, **ek):
        v = {"sahip_ad": "Mehmet Yılmaz", "telefon": "05321112233", "getiren": "Kurye Can", "tarih": G(1),
             "saat": "10:00", "teslim_alan_id": self.p1, "sorumlu_id": self.p2,
             "satirlar": satirlar or [self.urun()], **ek}
        return srv.kabul_et(v, A())

    def urun(self, **ek):
        return {"urun_adi": "Matkap", "marka": "Bosch", "miktar": "1", "birim": "Adet", "ariza": "Çalışmıyor", **ek}

    def k(self, r):
        return srv.getir(r["id"])

    def konum(self, r, tur, i=0):
        return next(a["konum"] for a in self.k(r)["satirlar"][i]["ozet"]["konumlar"] if a["tur"] == tur)

    def govde(self, r, tur, kaynak, gun, miktar=1, i=0, aks=None, varlik="A", **ek):
        k = self.k(r)
        v = {"id": k["id"], "surum": k["surum"], "tur": tur, "tarih": G(gun),
             "kalemler": [{"satir_id": k["satirlar"][i]["id"], "kaynak": kaynak, "miktar": str(miktar),
                           "varlik": varlik, "aksesuarlar": aks or {}}]}
        if tur in srv._PERSONEL_ROL:
            v["personel_id"] = self.p3
        if tur in ("TESLIM", "DOGRUDAN"):
            v.update(karsi_kisi=k["sahip_ad"], sahip_surum=k["sahip_surum"])
        if tur in ("GONDER", "YONLENDIR"):
            v["servis_ad"] = "Teknik Servis"
        v.update(ek)
        return v

    def h(self, *a, **kw):
        return srv.hareket(self.govde(*a, **kw), A())

    def g(self, r, tur, **ek):
        k = self.k(r)
        return srv.guncelle({"id": k["id"], "surum": k["surum"], "tur": tur, **ek}, A())

    def dagilim(self, r, i=0):
        d = {}
        for a in self.k(r)["satirlar"][i]["ozet"]["konumlar"]:
            d[a["tur"]] = d.get(a["tur"], 0) + int(D(a["miktar"]))
        return d

    def sayim(self):
        with get_session() as s:
            adlar = s.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).scalars().all()
            return {a: s.execute(text(f'SELECT count(*) FROM "{a}"')).scalar() for a in adlar
                    if not a.startswith(("servis_", "aktivite", "fatura_no_sayac", "sqlite_"))}

    def kullanici(self, *izinler):
        oturum.set_user(user_id=5, kullanici_adi="u5", ad_soyad="Kısıtlı", role_kod="SATIS", role_ad="S",
                        permissions=set(izinler))

    # 1
    def test_01_kabul_personel(self):
        with self.assertRaisesRegex(ValueError, "teslim alan"):
            self.kabul(teslim_alan_id=None)
        with self.assertRaises(ValueError):
            self.kabul(kullanici="Sahte")
        with self.assertRaises(ValueError):
            self.kabul(teslim_alan_id=999)
        t = srv.taslak_kaydet({"sahip_ad": "Taslak"}, A())
        self.assertIsNone(t["takip_no"])
        self.assertEqual(srv.listele()["toplam"], 0)
        r = self.kabul(taslak_id=t["id"], surum=t["surum"])
        k = self.k(r)
        self.assertEqual(k["takip_no"], "SRV-2026-0001")
        self.assertEqual((k["teslim_alan_ad"], k["sorumlu_ad"], k["kullanici"], k["kanal"]),
                         ("Ali Kabul", "Veli Sorumlu", "Test Admin", "pc"))
        self.assertGreater(k["kayit_zamani"].date(), k["kabul_tarihi"])
        self.assertEqual(self.kabul(teslim_alan_id=self.p3)["takip_no"], "SRV-2026-0002")
        with self.assertRaises(ValueError):
            srv.taslak_sil(k["id"], k["surum"], A())

    # 2
    def test_02_zincir(self):
        r = self.kabul()
        self.g(r, "PLAN", plan_tur="GONDER", plan_tarih="2030-01-01")
        self.assertEqual(self.dagilim(r), {"M": 1})
        with self.assertRaisesRegex(ValueError, "gelecekte"):
            self.h(r, "GONDER", "M", 2, tarih="2099-01-01")
        self.h(r, "GONDER", "M", 2, kargo=True, kargo_firma="Hızlı", kargo_no="K1",
               plan_id=self.k(r)["veri"]["planlar"][0]["id"])
        self.assertEqual(self.dagilim(r), {"Y": 1})
        self.h(r, "SERVIS_ALDI", self.konum(r, "Y"), 4, karsi_kisi="Servisçi")
        self.h(r, "DONUS", self.konum(r, "S"), 8, karsi_kisi="Usta", sonuc="ONARILDI")
        k = self.k(r)
        self.assertIsNone(k["satirlar"][0]["g"]["teslim"])
        self.assertEqual(k["durum"], "ACIK")
        self.h(r, "KONTROL", "MD", 9, aciklama="Çalışıyor")
        self.h(r, "TESLIM", "MH", 10)
        k = self.k(r)
        self.assertEqual(k["durum"], "KAPALI")
        o = [x for x in k["olaylar"] if x["fiziksel"]]
        self.assertEqual([x["tarih"].day for x in o], [1, 2, 4, 8, 9, 10])
        self.assertEqual([x["personel_ad"] for x in o][:4], ["Ali Kabul", "Ayşe Teslim", None, "Ayşe Teslim"])
        self.assertEqual(o[3]["karsi_kisi"], "Usta")

    # 3
    def test_03_kismi(self):
        import servis_takip_cikti as ck
        r = self.kabul([self.urun(miktar="3", aksesuarlar=[{"ad": "Çanta", "miktar": 2}]), self.urun(urun_adi="Testere")])
        for q in ("0", "-1", "4"):
            with self.assertRaises(ValueError):
                self.h(r, "GONDER", "M", 2, q)
        self.h(r, "GONDER", "M", 2, 2, aks={"1": 1})
        self.h(r, "DONUS", self.konum(r, "S"), 3, 1, aks={"1": 1})
        t = self.h(r, "TESLIM", "MD", 4, 1, aks={"1": 1})
        self.assertEqual(self.dagilim(r), {"M": 1, "S": 1, "C": 1})
        self.assertEqual(self.dagilim(r, 1), {"M": 1})
        f = ck.form_verisi(r["id"], "teslim", t["grup"])
        self.assertEqual([(x["urun"], x["miktar"], x["aksesuar"]) for x in f["kalemler"]], [("Matkap", "1 Adet", "Çanta × 1")])
        self.assertIn("Kısmen", self.k(r)["durum_metni"])
        self.h(r, "TESLIM", "M", 5, 1)
        self.h(r, "DONUS", self.konum(r, "S"), 6, 1)
        with self.assertRaisesRegex(ValueError, "aksesuar"):
            self.h(r, "TESLIM", "MD", 7, 1)
        t = self.h(r, "TESLIM", "MD", 7, 1, eksik_gerekce="Çanta sonra alınacak", eksik_teyit="Müşteri onayladı")
        self.assertIn("EKSİK AKSESUAR", ck.form_verisi(r["id"], "teslim", t["grup"])["kalemler"][0]["detay"])
        self.assertEqual(self.k(r)["durum"], "ACIK")

    # 4
    def test_04_tekrar_degisim(self):
        import servis_takip_cikti as ck
        r = self.kabul([self.urun(), self.urun(), self.urun(seri_no="ESKI1")])
        self.assertEqual(len(self.k(r)["satirlar"]), 3)
        with self.assertRaises(srv.ServisHatasi) as e:
            self.kabul([self.urun(seri_no="ESKI1")])
        self.assertEqual(e.exception.kod, "benzer_kayit")
        self.h(r, "GONDER", "M", 2, i=2)
        d = self.h(r, "DEGISIM", self.konum(r, "S", 2), 3, i=2, saglayan="SERVIS", yeni_konum="MAGAZA",
                   yeni_urun="Matkap", yeni_seri="YENI2", referans="DG-1", personel_id=self.p3)
        self.h(r, "TESLIM", "MD", 4, i=2, varlik=f"D{d['olay_idler'][0]}")
        x = self.k(r)["satirlar"][2]
        self.assertEqual(x["g"]["durum"], "Değişimle Teslim Edildi")
        self.assertEqual({(a["seri_no"], a["tur"]) for a in x["ozet"]["konumlar"]}, {("ESKI1", "K"), ("YENI2", "C")})
        self.assertEqual(ck.form_verisi(r["id"], "teslim")["kalemler"][0]["seri"], "YENI2")
        self.assertEqual(srv.ozetler()["miktar"], {"Adet": D(3)})
        self.h(r, "GONDER", "M", 2)
        self.h(r, "DOGRUDAN", self.konum(r, "S"), 5, teyit="Telefonla teyit")
        x = self.k(r)["satirlar"][0]
        self.assertIsNone(x["g"]["donus"])
        y = self.kabul([self.urun(onceki_satir_id=x["id"])], tarih=G(20))
        self.assertEqual(self.k(y)["satirlar"][0]["onceki"]["id"], r["id"])
        self.assertTrue(self.k(r)["satirlar"][0]["ozet"]["tamam"])

    # 5
    def test_05_vazgecme_duzeltme(self):
        r = self.kabul()
        sid = r["satir_idler"][0]
        self.g(r, "SONUC", satir_id=sid, sonuc="VAZGECTI")
        self.assertEqual(self.k(r)["durum"], "ACIK")
        self.assertIn("teslim bekliyor", self.k(r)["durum_metni"])
        a = self.h(r, "GONDER", "M", 5)["olay_idler"][0]
        self.h(r, "DONUS", self.konum(r, "S"), 8, sonuc="ONARILMADAN")
        self.assertEqual(self.k(r)["durum"], "ACIK")

        def dz(**ek):
            return srv.duzelt({"id": r["id"], "surum": self.k(r)["surum"], "olay_id": a, "gerekce": "Yanlış", **ek}, A())
        with self.assertRaises(ValueError):
            dz(tarih=G(9))
        with self.assertRaises(ValueError):
            dz(iptal=True)
        dz(tarih=G(6), personel_id=self.p2)
        o = self.k(r)["olaylar"][-1]
        self.assertEqual((o["tur"], o["veri"]["eski"]["personel_ad"], o["veri"]["yeni"]["personel_ad"]),
                         ("DUZELTME", "Ayşe Teslim", "Veli Sorumlu"))
        self.assertEqual(self.denetim.call_args[0][0], "servis_duzeltme")

    # 6
    def test_06_mali_etki_yok(self):
        from database.models.finans import FinansHesabi, KasaMakbuzu
        self.o.alis(5, 10, date(2026, 2, 1))
        f = self.o.satis(1, 100, date(2026, 2, 2))
        with get_session() as s:
            hs = FinansHesabi(hesap_adi="KASA", hesap_turu="KASA", aktif=True)
            s.add(hs)
            s.flush()
            m = KasaMakbuzu(belge_no="TMK-1", tarih=date(2026, 3, 1), makbuz_turu="TAHSILAT", tutar=D("50"),
                            finans_hesap_id=hs.id, cari_id=self.o.mus_id)
            s.add(m)
            s.flush()
            mid = m.id
        from database import kar_zarar_tablo_service as kz
        from database.models.stok import StokKarti

        def kar():
            kz.onbellegi_temizle()
            r = dict(kz.donem_kaynagi(date(2026, 2, 1), date(2026, 3, 31)))
            r.pop("sure", None)
            return repr(r)
        kar0 = kar()
        once, lot = self.sayim(), self.o.lot_toplam()
        with get_session() as s:
            stok = s.scalar(select(StokKarti.id))
        r = self.kabul([self.urun(stok_id=stok, garanti="BELGE")], cari_id=self.o.mus_id, sahip_ad="")
        self.g(r, "UCRET", ucret="UCRETSIZ")
        self.g(r, "TEKLIF", tutar="120")
        self.g(r, "TEKLIF_KARAR", teklif_surum=1, karar="ONAY", kisi="X", tarih=G(2), personel_id=self.p1)
        self.g(r, "DOGRUDAN_ODEME", tutar="10", tarih=G(2))
        self.g(r, "MALI_BAG", belge_tur="makbuz", belge_id=mid)
        self.g(r, "MALI_BAG", belge_tur="satis_fatura", belge_id=f.id)
        with self.assertRaises(ValueError):
            self.g(r, "MALI_BAG", belge_tur="makbuz", belge_id=mid)
        with self.assertRaises(ValueError):
            self.h(r, "DEGISIM", "M", 3, saglayan="STOK", yeni_konum="MUSTERI", yeni_urun="Y", referans="x",
                   personel_id=self.p1, karsi_kisi="Test Müşteri", sahip_surum=1)
        self.h(r, "TESLIM", "M", 3)
        m = self.k(r)["mali"]
        self.assertEqual((m["onayli"], m["tahsil"]), (D(120), D(50)))
        self.assertGreater(m["fatura_kalan"], 0)
        self.assertEqual((self.sayim(), self.o.lot_toplam(), kar()), (once, lot, kar0))
        bos = self.o.urun_ekle("U9", "Boş")
        self.kabul([self.urun(stok_id=bos)])
        from database import stok_kart_kullanim_service as kul
        with get_session() as s:
            u = kul.kullanim(s, s.get(StokKarti, bos))
        self.assertFalse(u["silinebilir"])
        self.assertFalse(u["birim_degisebilir"])

    # 7
    def test_07_eszamanlilik_yetki(self):
        r = self.kabul()
        v, a = self.govde(r, "GONDER", "M", 2), A()
        s1 = srv.hareket(v, a)
        self.assertEqual(srv.hareket(v, a)["olay_idler"], s1["olay_idler"])
        self.assertEqual(srv.istek_sonucu(a)["id"], r["id"])
        src = self.konum(r, "S")
        govdeler = [self.govde(r, "DONUS", src, 3), self.govde(r, "YONLENDIR", src, 3, servis_ad="Diğer")]
        sonuc = []

        def kos(g):
            try:
                sonuc.append(srv.hareket(g, A()))
            except srv.ServisHatasi as e:
                sonuc.append(e.kod)
        ts = [threading.Thread(target=kos, args=(g,)) for g in govdeler]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sum(isinstance(x, dict) for x in sonuc), 1)
        self.assertIn("surum_cakismasi", sonuc)
        r2 = self.kabul(sahip_ad="Ahmet")
        l = srv.listele(sirala=("sahip_ad", False))["kayitlar"]
        self.assertEqual(srv.getir(l[0]["id"])["id"], r2["id"])
        with self.assertRaises(ValueError):
            srv.hareket({**self.govde(r2, "GONDER", "M", 2), "kalemler": [
                {"satir_id": r["satir_idler"][0], "kaynak": "M", "miktar": "1"}]}, A())
        g = self.govde(r2, "GONDER", "M", 2)
        self.kullanici("satis_goruntuleme")
        with self.assertRaises(AccessError):
            srv.hareket(g, A())
        self.kullanici()
        with self.assertRaises(AccessError):
            srv.getir(r2["id"])

    # 8
    def test_08_cikti_ek_mesaj(self):
        import servis_takip_cikti as ck
        r = self.kabul([self.urun(seri_no="SN77")])
        r2 = self.kabul()
        self.h(r, "GONDER", "M", 2, dis_fis_no="FIS-555")
        self.h(r, "DONUS", self.konum(r, "S"), 3)
        self.h(r, "TESLIM", "MD", 4)
        for form, beklenen in (("kabul", ("Ali Kabul", "01.03.2026")), ("gonderim", ("Ayşe Teslim", "FIS-555")),
                               ("teslim", ("Ayşe Teslim", "04.03.2026"))):
            m = pdf_metin(ck.pdf_uret(r["id"], form))
            for b in (r["takip_no"], "Matkap", "SN77", *beklenen):
                self.assertIn(b, m)
        self.assertTrue(ck.etiket_uret(r["id"]).startswith(b"%PDF"))
        e = srv.ek_ekle({"id": r["id"], "satir_id": r["satir_idler"][0], "tur": "KABUL_FOTO", "dosya_adi": "a.png"}, resim(), A())
        srv.ek_ekle({"id": r["id"], "tur": "SERVIS_FISI", "dosya_adi": "f.pdf"}, b"%PDF-1.4 x", A())
        self.assertEqual(len(self.k(r)["ekler"]), 2)
        with self.assertRaises(ValueError):
            srv.ek_getir(r2["id"], e["ek_id"])
        n = len(self.k(r2)["olaylar"])
        m = srv.mesaj_hazirla(r2["id"], "kabul")
        self.assertTrue(srv.whatsapp_adresi(m["telefon"], m["metin"]).startswith("https://wa.me/905321112233"))
        self.assertEqual(len(self.k(r2)["olaylar"]), n)

    # 9
    def test_09_ozet_hatirlatma(self):
        from database.hatirlatma_notu_service import HatirlatmaNotuService as H
        r = self.kabul([self.urun(miktar="2")], takip_tarihi=G(5))
        with patch.object(H, "firma_kullanicilari", return_value=[{"id": 1}, {"id": 7}]):
            srv.personel_esle(7, self.p2)
            self.g(r, "HATIRLATMA", bitiren="GONDER")
            self.g(r, "HATIRLATMA", bitiren="GONDER")
            self.g(r, "HATIRLATMA")
        hs = self.k(r)["veri"]["hatirlatmalar"]
        self.assertEqual(len(hs), 2)
        an = datetime(2026, 3, 10, 12)
        self.assertEqual(srv.listele({"gorunum": "geciken"}, an=an)["toplam"], 1)
        self.h(r, "GONDER", "M", 2, 2)
        self.h(r, "DONUS", self.konum(r, "S"), 3, 2)
        self.h(r, "GONDER", "MD", 4, 1)
        self.g(r, "NOT", aciklama="not")
        self.assertFalse(H.acik_mi(hs[0]["not_id"]))
        self.assertTrue(H.acik_mi(hs[1]["not_id"]))
        self.assertEqual(srv.listele(an=an)["kayitlar"][0]["bekleme"], 7)
        o = srv.ozetler(an)
        self.assertEqual((o["kabul_sayisi"], o["miktar"], o["tur_sayisi"], o["magaza"]), (1, {"Adet": D(2)}, 2, {"Adet": D(1)}))

    # 10
    def test_10_ortak_cari_pasif_personel(self):
        with get_session() as s:
            c = Cari(cari_kodu="P1", unvan="PEŞİN PERAKENDE", cari_turu="Müşteri", aktif=True, telefon="05000000000")
            s.add(c)
            s.flush()
            cid = c.id
        with self.assertRaises(ValueError):
            self.kabul(cari_id=cid, sahip_ad="")
        a = self.kabul(cari_id=cid, sahip_ad="Birinci Kişi", telefon="05320000001")
        b = self.kabul(cari_id=cid, sahip_ad="İkinci Kişi", telefon="")
        self.assertEqual(srv.mesaj_hazirla(a["id"], "kabul")["telefon"], "05320000001")
        self.assertEqual(srv.mesaj_hazirla(b["id"], "kabul")["telefon"], "")
        with self.assertRaises(ValueError):
            self.h(b, "TESLIM", "M", 2, karsi_kisi="Birinci Kişi")
        with self.assertRaises(ValueError):
            self.h(b, "TESLIM", "M", 2, karsi_kisi="PEŞİN PERAKENDE", yetki_teyit="x")
        with get_session() as s:
            p = s.get(Personel, self.p1)
            p.calisma_durumu, p.ad = "PASIF", "Değişti"
        self.assertEqual(self.k(a)["teslim_alan_ad"], "Ali Kabul")
        with get_session() as s:
            s.execute(update(srv.K).where(srv.K.c.id == b["id"]).values(teslim_alan_id=None, teslim_alan_ad=None))
            s.execute(update(srv.O).where(srv.O.c.kabul_id == b["id"]).values(personel_id=None, personel_ad=None))
        k = self.k(b)
        self.assertIn("Bilinmiyor", k["satirlar"][0]["g"]["teslim_alan"])
        srv.duzelt({"id": b["id"], "surum": k["surum"], "olay_id": k["olaylar"][0]["id"], "gerekce": "Fişten",
                    "personel_id": self.p3}, A())
        self.assertEqual(self.k(b)["teslim_alan_ad"], "Ayşe Teslim")

    # 11
    def test_11_tekrar_gonderim(self):
        r = self.kabul([self.urun(miktar="2")])
        a = A()
        with self.assertRaises(ValueError):
            srv.hareket(self.govde(r, "GONDER", "M", 2, 5), a)
        self.assertIsNone(srv.istek_sonucu(a))
        v = self.govde(r, "GONDER", "M", 2, 1)
        srv.hareket(v, a)
        self.assertTrue(srv.hareket(v, a)["tekrar"])
        with self.assertRaises(srv.ServisHatasi) as e:
            srv.hareket({**v, "servis_ad": "Başka"}, a)
        self.assertEqual(e.exception.kod, "anahtar_cakismasi")
        ek, ea = {"id": r["id"], "satir_id": r["satir_idler"][0], "dosya_adi": "x.jpg"}, A()
        with self.assertRaises(ValueError):
            srv.ek_ekle(ek, b"bozuk", ea)
        self.assertEqual(self.k(r)["ekler"], [])
        srv.ek_ekle(ek, resim(), ea)
        srv.ek_ekle(ek, resim(), ea)
        k = self.k(r)
        self.assertEqual((len(k["ekler"]), len(k["olaylar"])), (1, 2))

    # 12
    def test_12_durum_hedef_teklif_etiket(self):
        a = self.kabul()
        b = self.kabul(takip_tarihi=G(10))
        c = self.kabul(takip_tarihi=G(9))
        d = self.kabul(takip_tarihi=G(10), takip_saati="09:00")
        an = datetime(2026, 3, 10, 12)
        bul = lambda g: {x["id"] for x in srv.listele({"gorunum": g}, an=an)["kayitlar"]}  # noqa: E731
        self.assertEqual(bul("hedefsiz"), {a["id"]})
        self.assertEqual(bul("geciken"), {c["id"], d["id"]})
        self.g(a, "DURUM", satir_id=a["satir_idler"][0], islem_durumu="PARCA")
        self.assertEqual(self.dagilim(a), {"M": 1})
        self.g(b, "TEKLIF", tutar="100")
        self.g(b, "TEKLIF_KARAR", teklif_surum=1, karar="ONAY", kisi="X", tarih=G(2), personel_id=self.p1)
        self.g(b, "TEKLIF", tutar="150")
        m = self.k(b)["mali"]
        self.assertIsNone(m["onayli"])
        self.assertEqual(m["teklifler"][0]["durum"], "ONAY")
        with self.assertRaises(ValueError):
            self.g(b, "TEKLIF_KARAR", teklif_surum=1, karar="ONAY", kisi="X", tarih=G(2), personel_id=self.p1)
        once = self.sayim()
        kod = srv.etiket_kodu(b["id"], b["satir_idler"][0])
        self.assertEqual(srv.etiket_coz(kod), (b["id"], b["satir_idler"][0]))
        with self.assertRaises(ValueError):
            srv.etiket_coz(kod.replace(kod.split(":")[1], "00000000"))
        self.assertEqual(self.sayim(), once)


class ServisMobilTest(unittest.TestCase):
    def test_mobil(self):
        with tempfile.TemporaryDirectory(prefix="cin_mobil_srv_", ignore_cleanup_errors=True) as d:
            env = dict(os.environ, PYTHONIOENCODING="utf-8", MUHASEBE_BAGLANTI_KIPI="yerel_sqlite",
                       MUHASEBE_DB_DIR=str(Path(d) / "test" / "veri"))
            ayar = str(Path(d) / "test" / "ayar.json")
            for komut in ([sys.executable, "-m", "mobil", "test-hazirla", "--ayar", ayar],
                          [sys.executable, str(Path(__file__).resolve()), "--calistir", ayar]):
                r = subprocess.run(komut, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=600)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


def mobil_calistir(ayar_yolu):
    import base64
    import logging
    from mobil.__main__ import ayar_oku, ortam_hazirla, olustur
    a = ayar_oku(ayar_yolu)
    ortam_hazirla(a)
    app = olustur(a)
    logging.basicConfig(level=logging.ERROR)
    t = Path(ayar_yolu).parent
    k = json.loads((t / "test_verileri.json").read_text(encoding="utf-8"))
    pw = json.loads((t / "test_giris.json").read_text(encoding="utf-8"))["parola"]
    from sqlalchemy.orm import Session
    from database.system.models import Company
    from mobil import islem
    from mobil.ortak import json_metin
    with app.Sistem() as ss:
        co = ss.get(Company, k["firma"])
        f = {"id": co.id, "kod": co.firma_kodu, "ad": co.unvan, "uid": co.firma_uid, "db": co.db_path}
    eng = app.firma_ac(f)
    Personel.__table__.create(eng, checkfirst=True)
    with Session(eng) as s:
        p = Personel(kod="PX", ad="Mobil", soyad="Personel")
        s.add(p)
        s.commit()
        pid = p.id

    def giris(ad, firma=k["firma"]):
        st, r = app.isle("POST", "/api/v1/giris", {}, {}, {"kullanici_adi": ad, "parola": pw,
                                                           "cihaz_id": "test-device-" + ad, "cihaz_ad": "T"})
        assert st == 200, r
        return {"Authorization": "Bearer " + r["erisim"], "X-Firma-Id": str(firma)}

    h, hs = giris("test"), giris("sinirli")
    nesil = islem.nesil(eng)

    def raw(m, yol, body=None, hd=None, q=None):
        st, r = app.isle(m, "/api/v1/" + yol, q or {}, hd or h, body or {})
        if hasattr(r, "veri"):
            return st, r.veri
        r = json.loads(json_metin(r))
        return st, r.get("veri", r)

    def ok(*a, **kw):
        st, r = raw(*a, **kw)
        assert st == 200, (a, st, r)
        return r

    def yaz(tur, v, key=None, **ek):
        return ok("POST", "islem/" + tur, {"anahtar": key or A(), "veri": v, "nesil": nesil, **ek})

    assert ok("GET", "ben")["servis"]["kabul"]
    sec = ok("GET", "servis/secenekler")
    v = {"sahip_ad": "Mobil Müşteri", "tarih": sec["bugun"], "satirlar": [{"urun_adi": "Ütü", "miktar": "1", "birim": "Adet"}]}
    red = A()
    assert yaz("servis_kabul", v, red)["durum"] == "reddedildi"
    v["teslim_alan_id"] = pid
    key = A()
    r = yaz("servis_kabul", v, key, onceki_anahtar=red)
    assert r["durum"] == "kaydedildi", r
    assert ok("GET", f"islem/servis_kabul/{key}")["sonuc"]["id"] == r["sonuc"]["id"]
    assert yaz("servis_kabul", v, key)["sonuc"]["id"] == r["sonuc"]["id"]
    assert raw("POST", "islem/servis_kabul", {"anahtar": key, "veri": {**v, "sahip_ad": "Z"}, "nesil": nesil})[0] == 409
    kid, sid = r["sonuc"]["id"], r["sonuc"]["satir_idler"][0]
    assert raw("POST", "islem/servis_kabul", {"anahtar": A(), "veri": v, "nesil": nesil}, hs)[0] == 403
    assert ok("GET", f"servis/{kid}", hd=hs)["kanal"] == "mobil"
    ek = {"id": kid, "satir_id": sid, "tur": "KABUL_FOTO", "dosya_adi": "a.png", "icerik": base64.b64encode(b"\xff\xd8\xffbozuk").decode()}
    assert yaz("servis_ek", ek)["durum"] == "reddedildi"
    e = yaz("servis_ek", {**ek, "icerik": base64.b64encode(resim()).decode()})
    assert e["durum"] == "kaydedildi", e
    yol = f"servis/{kid}/ek/{e['sonuc']['ek_id']}"
    assert ok("GET", yol)[:2] == b"\xff\xd8"
    assert raw("GET", yol, hd={**giris("firma2", k["firma2"]), "X-Firma-Id": str(k["firma"])})[0] == 403
    assert raw("GET", yol, hd=giris("firma2", k["firma2"]))[0] == 404
    kart = ok("GET", f"servis/{kid}")
    r = yaz("servis_hareket", {"id": kid, "surum": kart["surum"], "tur": "TESLIM", "tarih": sec["bugun"],
                               "personel_id": pid, "karsi_kisi": "Mobil Müşteri", "sahip_surum": kart["sahip_surum"],
                               "kalemler": [{"satir_id": sid, "kaynak": "M", "miktar": "1"}]})
    assert r["durum"] == "kaydedildi", r
    oturum.set_user(user_id=k["kullanici_test"], kullanici_adi="test", ad_soyad="Test", role_kod="YONETICI",
                    role_ad="Y", permissions=[])
    oturum.set_company(company_id=f["id"], firma_kodu=f["kod"], firma_unvan=f["ad"], firma_uid=f["uid"], db_path=f["db"])
    app.firma_ac(f)
    m = srv.getir(kid)
    assert m["durum"] == "KAPALI" and m["teslim_alan_ad"] == "Mobil Personel"
    kod = srv.etiket_kodu(kid, sid)
    assert ok("GET", "servis/etiket", q={"kod": kod})["satir_id"] == sid
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--calistir":
        sys.exit(mobil_calistir(sys.argv[2]))
    unittest.main()
