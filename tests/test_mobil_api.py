"""Mobil API entegrasyon testleri. Her çalıştırma ayrı geçici SQLite ortamı oluşturur."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MobilApiTest(unittest.TestCase):
    def test_ayri_ortamda_mobil_akislar(self):
        with tempfile.TemporaryDirectory(prefix="cin_mobil_") as d:
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            env["MUHASEBE_BAGLANTI_KIPI"] = "yerel_sqlite"
            env["MUHASEBE_DB_DIR"] = str(Path(d) / "test" / "veri")
            ayar = str(Path(d) / "test" / "ayar.json")
            r = subprocess.run([sys.executable, "-m", "mobil", "test-hazirla", "--ayar", ayar],
                               cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=180)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--calistir", ayar],
                               cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=180)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


def calistir(ayar_yolu):
    sys.path.insert(0, str(ROOT))
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch

    from mobil.__main__ import ayar_oku, ortam_hazirla, olustur

    a = ayar_oku(ayar_yolu)
    ortam_hazirla(a)
    app = olustur(a)
    t = Path(ayar_yolu).parent
    k = json.loads((t / "test_verileri.json").read_text(encoding="utf-8"))
    pw = json.loads((t / "test_giris.json").read_text(encoding="utf-8"))["parola"]
    from mobil.ortak import json_metin
    from mobil import islem

    class Akis(unittest.TestCase):
        def giris(self, ad):
            st, r = app.isle("POST", "/api/v1/giris", {}, {}, {
                "kullanici_adi": ad, "parola": pw, "cihaz_id": "test-device-" + ad, "cihaz_ad": "Test"})
            self.assertEqual(st, 200, r)
            return r

        def test_akis(self):
            oturum = self.giris("test")
            h = {"Authorization": "Bearer " + oturum["erisim"], "X-Firma-Id": str(k["firma"])}

            def call(method, path, body=None, q=None, headers=None, beklenen=200):
                st, r = app.isle(method, "/api/v1/" + path, q or {}, headers or h, body or {})
                self.assertEqual(st, beklenen, f"{method} {path}: {r}")
                if hasattr(r, "veri") and isinstance(r.veri, bytes):
                    return r.veri
                r = json.loads(json_metin(r))
                return r.get("veri", r)

            nesil = app.isle("GET", "/api/v1/ben", {}, h, {})[1]["meta"]["nesil"]

            def istek(tur, veri):
                return {"anahtar": uuid.uuid4().hex, "veri": veri, "nesil": nesil}

            # Barkod ve yetkiler
            b = call("GET", "barkod", q={"kod": "0123456789012"})
            self.assertEqual(b["barkod"], "0123456789012")
            self.assertEqual(b["urunler"][0]["id"], k["urunler"][0])
            b = call("GET", "barkod", q={"kod": "000KOLI-1"})
            self.assertEqual(b["urunler"][0]["okunan_birim"], "Koli")
            self.assertEqual(Decimal(str(b["urunler"][0]["okunan_carpan"])), Decimal("12"))
            self.assertEqual(call("GET", "barkod", q={"kod": "YOK-123"})["urunler"], [])

            sinirli = self.giris("sinirli")
            hs = {"Authorization": "Bearer " + sinirli["erisim"], "X-Firma-Id": str(k["firma"])}
            u = call("GET", f"stok/{k['urunler'][0]}", headers=hs)
            self.assertNotIn("maliyet", u)
            call("GET", "finans", headers=hs, beklenen=403)
            call("GET", "fatura/alis", headers=hs, beklenen=403)
            call("GET", "pdf/satis/1", headers=hs, beklenen=403)
            call("GET", "ben", headers={**hs, "X-Firma-Id": str(k["firma2"])}, beklenen=403)
            call("GET", "stok", headers={"X-Firma-Id": str(k["firma"])}, beklenen=401)

            # Sipariş, düzenleme ve sürüm çakışması
            o = {"cari_id": k["cariler"][0], "depo_id": k["depo"],
                 "satirlar": [{"stok_id": k["urunler"][0], "birim": "Koli", "miktar": "1.5",
                               "birim_fiyat": "1200", "iskonto": "10"}]}
            p = call("POST", "siparis/onizleme", o)
            o["onay_toplam"] = str(p["toplamlar"]["genel_toplam"])
            req = istek("siparis", o)
            s = call("POST", "islem/siparis", req)
            self.assertEqual(s["durum"], "kaydedildi", s)
            self.assertEqual(call("POST", "islem/siparis", req)["sonuc"]["id"], s["sonuc"]["id"])
            farkli = json.loads(json.dumps(req))
            farkli["veri"]["aciklama"] = "değişti"
            call("POST", "islem/siparis", farkli, beklenen=409)

            sid = s["sonuc"]["id"]
            det = call("GET", f"siparis/{sid}")
            e = json.loads(json.dumps(o))
            e.update(siparis_id=sid, surum=det["surum"], aciklama="Düzenlendi")
            e["satirlar"][0]["id"] = det["satirlar"][0]["id"]
            ed = call("POST", "islem/siparis_duzenle", istek("siparis_duzenle", e))
            self.assertEqual(ed["durum"], "kaydedildi", ed)
            eski = call("POST", "islem/siparis_duzenle", istek("siparis_duzenle", e))
            self.assertEqual(eski["durum"], "reddedildi", eski)
            self.assertEqual(eski["hata"]["kod"], "surum_cakismasi")

            def yeni_siparis(_):
                return call("POST", "islem/siparis", istek("siparis", o))

            with ThreadPoolExecutor(max_workers=2) as ex:
                sonuclar = list(ex.map(yeni_siparis, range(2)))
            self.assertTrue(all(x["durum"] == "kaydedildi" for x in sonuclar), sonuclar)
            self.assertEqual(len({x["sonuc"]["belge_no"] for x in sonuclar}), 2)

            # Tahsilat senaryoları
            def tahsilat(cid, tutar, sec=None, yontem="nakit"):
                ac = call("GET", f"cari/{cid}/acik-kalemler")
                d = {"cari_id": cid, "tutar": tutar, "para_birimi": "TRY", "yontem": yontem,
                     "hesap_id": k["hesaplar"][yontem]}
                if sec is not None:
                    x = ac["kalemler"][sec]
                    d["dagitim"] = [{"hareket_id": x["hareket_id"],
                                     "tutar": str(min(Decimal(tutar), Decimal(x["kalan"])))}]
                p = call("POST", "tahsilat/onizleme", d)
                d["beklenen"] = p["beklenen"]
                return istek("tahsilat", d)

            def kalan(cid):
                return [Decimal(x["kalan"]) for x in call("GET", f"cari/{cid}/acik-kalemler")["kalemler"]]

            c = k["cariler"]
            r = call("POST", "islem/tahsilat", tahsilat(c[0], "1500", 1))
            self.assertEqual(r["durum"], "kaydedildi", r)
            self.assertEqual(kalan(c[0]), [Decimal("1000"), Decimal("500")])

            r = call("POST", "islem/tahsilat", tahsilat(c[1], "1500", yontem="havale"))
            self.assertEqual(r["durum"], "kaydedildi", r)
            self.assertEqual(kalan(c[1]), [Decimal("1500")])

            r = call("POST", "islem/tahsilat", tahsilat(c[2], "1250", 0))
            self.assertEqual(Decimal(r["sonuc"]["avans"]), Decimal("250"))
            self.assertEqual(kalan(c[2]), [Decimal("2000")])

            r = call("POST", "islem/tahsilat", tahsilat(c[3], "1000", 0, "pos"))
            self.assertEqual(Decimal(r["sonuc"]["pos"]["komisyon"]), Decimal("20"))
            self.assertEqual(Decimal(r["sonuc"]["pos"]["net"]), Decimal("980"))

            req1 = tahsilat(c[4], "1000", 0)
            req2 = json.loads(json.dumps(req1))
            req2["anahtar"] = uuid.uuid4().hex
            with ThreadPoolExecutor(max_workers=2) as ex:
                rr = list(ex.map(lambda q: call("POST", "islem/tahsilat", q), [req1, req2]))
            self.assertEqual(sorted(x["durum"] for x in rr), ["kaydedildi", "reddedildi"])
            self.assertEqual(kalan(c[4]), [Decimal("2000")])

            req = tahsilat(c[5], "100", 0)
            with ThreadPoolExecutor(max_workers=2) as ex:
                rr = list(ex.map(lambda _: call("POST", "islem/tahsilat", req), range(2)))
            self.assertEqual(rr[0]["sonuc"]["id"], rr[1]["sonuc"]["id"])
            self.assertEqual(kalan(c[5]), [Decimal("900"), Decimal("2000")])
            mid = rr[0]["sonuc"]["id"]
            with patch("mobil.pdf.uret", side_effect=RuntimeError("test")):
                st, _ = app.isle("GET", f"/api/v1/pdf/tahsilat/{mid}", {}, h, {})
                self.assertEqual(st, 500)
            self.assertTrue(call("GET", f"pdf/tahsilat/{mid}").startswith(b"%PDF"))
            self.assertEqual(call("GET", f"islem/tahsilat/{req['anahtar']}")["durum"], "kaydedildi")
            self.assertEqual(call("GET", "islem/tahsilat/" + uuid.uuid4().hex)["durum"], "bilinmiyor")

            perakende = {"cari_id": k["perakende"], "tutar": "10", "yontem": "nakit",
                         "hesap_id": k["hesaplar"]["nakit"]}
            call("POST", "tahsilat/onizleme", perakende, beklenen=422)

            # Günlük tahsilat: masaüstü ve mobil ortak hesabı
            from sqlalchemy import select, func
            from sqlalchemy.orm import Session
            from database.models.finans import FinansHareketi, BankaKarti, KasaMakbuzu
            from database.models.satis_siparisi import SatisSiparisi
            from database.models.donem import Donem
            from database.giris_ozet_service import gunluk_tahsilat
            from mobil.ortak import bugun

            eng = app.motorlar[k["firma"]]
            g = bugun().isoformat()
            once = call("GET", "ozet", q={"tarih": g})["tahsilat"]
            beklenen_makbuz = Decimal("1500") + Decimal("1500") + Decimal("1250") + Decimal("1000") + Decimal("1000") + Decimal("100")
            self.assertEqual(Decimal(str(once["tutar"])), beklenen_makbuz)
            rev_once = call("GET", "revizyon")["revizyon"]
            with Session(eng) as ss:
                for tur, tutar, hesap, no in (
                    ("FATURA TAHSİLATI", "300", "nakit", "TEST-GUNLUK-FATURA"),
                    ("POS TAHSİLAT", "400", "pos", "TEST-GUNLUK-POS"),
                    ("POS KOMİSYON", "8", "pos", "TEST-GUNLUK-POS"),
                    ("VİRMAN", "392", "havale", "TEST-AKTARIM"),
                ):
                    ss.add(FinansHareketi(hesap_id=k["hesaplar"][hesap], tarih=bugun(),
                                          hareket_turu=tur, belge_no=no, tutar=Decimal(tutar)))
                ss.commit()
            sonra = call("GET", "ozet", q={"tarih": g})["tahsilat"]
            self.assertEqual(Decimal(str(sonra["tutar"])), beklenen_makbuz + Decimal("700"))
            app.revizyonlar.pop(("rev", k["firma"]), None)
            self.assertNotEqual(call("GET", "revizyon")["revizyon"], rev_once)
            detay = call("GET", "gunluk-tahsilat", q={"bas": g, "son": g, "adet": "100"})
            self.assertEqual(Decimal(str(detay["ozet"]["tutar"])), Decimal(str(sonra["tutar"])))
            self.assertEqual(sum(Decimal(str(x["tutar"])) for x in detay["kayitlar"]), Decimal(str(sonra["tutar"])))
            self.assertEqual(len({x["satir_kimligi"] for x in detay["kayitlar"]}), len(detay["kayitlar"]))
            with Session(eng) as ss:
                masaustu = gunluk_tahsilat(ss, bugun())
                self.assertEqual(masaustu["tutar"], Decimal(str(sonra["tutar"])))
                self.assertEqual(masaustu["adet"], sonra["adet"])
            call("GET", "gunluk-tahsilat", headers=hs, beklenen=403)
            call("GET", "gunluk-tahsilat", headers={**hs, "X-Firma-Id": str(k["firma2"])}, beklenen=403)
            ikinci = call("GET", "gunluk-tahsilat", headers={**h, "X-Firma-Id": str(k["firma2"])},
                          q={"bas": g, "son": g})
            self.assertEqual(ikinci["kayitlar"], [])
            self.assertEqual(Decimal(str(ikinci["ozet"]["tutar"])), Decimal("0"))

            # Çoklu evrak ve kaynak fatura
            perakende_acik = call("GET", f"cari/{k['perakende']}/acik-kalemler")["kalemler"]
            coklu = {
                "cari_id": k["perakende"], "tutar": "500", "yontem": "nakit",
                "hesap_id": k["hesaplar"]["nakit"], "fatura_id": k["faturalar"][-2],
                "dagitim": [
                    {"hareket_id": perakende_acik[0]["hareket_id"], "tutar": "200"},
                    {"hareket_id": perakende_acik[1]["hareket_id"], "tutar": "250"},
                ],
            }
            p = call("POST", "tahsilat/onizleme", coklu)
            r = call("POST", "islem/tahsilat", istek("tahsilat", {**coklu, "beklenen": p["beklenen"]}))
            self.assertEqual(r["durum"], "kaydedildi", r)
            self.assertEqual(Decimal(str(r["sonuc"]["avans"])), Decimal("50"))
            self.assertEqual(kalan(k["perakende"]), [Decimal("800"), Decimal("1750")])
            call("POST", "tahsilat/onizleme", {**coklu, "dagitim": []}, beklenen=422)
            call("POST", "tahsilat/onizleme", {**coklu, "cari_id": c[0]}, beklenen=422)

            # POS komisyonu ön izlemeden sonra değişirse yeniden onay
            pos_istek = tahsilat(c[3], "100", 0, "pos")
            pos_istek["veri"]["pos_onay"] = {"komisyon": "2.00", "valor_tarihi": ""}
            p = call("POST", "tahsilat/onizleme", {a_: b_ for a_, b_ in pos_istek["veri"].items() if a_ != "pos_onay"})
            pos_istek["veri"]["pos_onay"] = {
                "komisyon": str(p["pos"]["komisyon"]), "valor_tarihi": p["pos"]["valor_tarihi"]}
            with Session(eng) as ss:
                banka = ss.scalar(select(BankaKarti))
                banka.kk_komisyon_orani = Decimal("3")
                ss.commit()
                makbuz_sayisi = ss.scalar(select(func.count()).select_from(KasaMakbuzu))
            r = call("POST", "islem/tahsilat", pos_istek)
            self.assertEqual(r["durum"], "reddedildi", r)
            self.assertEqual(r["hata"]["kod"], "pos_degisti")
            with Session(eng) as ss:
                self.assertEqual(ss.scalar(select(func.count()).select_from(KasaMakbuzu)), makbuz_sayisi)
                banka = ss.scalar(select(BankaKarti))
                banka.kk_komisyon_orani = Decimal("2")
                ss.commit()

            # Teslim edilmiş sipariş ve kapalı dönem
            from mobil.okuma import siparis_surumu
            with Session(eng) as ss:
                sip = ss.get(SatisSiparisi, sid)
                sip.satirlar[0].irsaliyelenen_miktar = Decimal("0.5")
                ss.commit()
                teslim_surum = siparis_surumu(sip)
            r = call("POST", "islem/siparis_duzenle", istek("siparis_duzenle", {**e, "surum": teslim_surum}))
            self.assertEqual(r["durum"], "reddedildi", r)
            self.assertEqual(r["hata"]["kod"], "teslim_edilmis")

            kapali_istek = tahsilat(c[5], "10", 0)
            with Session(eng) as ss:
                donem = ss.scalar(select(Donem))
                donem.kapali = True
                ss.commit()
            r = call("POST", "islem/tahsilat", kapali_istek)
            self.assertEqual(r["durum"], "reddedildi", r)
            self.assertEqual(r["hata"]["kod"], "donem_kapali")
            r = call("POST", "islem/siparis", istek("siparis", o))
            self.assertEqual(r["durum"], "reddedildi", r)
            self.assertEqual(r["hata"]["kod"], "donem_kapali")
            with Session(eng) as ss:
                donem = ss.scalar(select(Donem))
                donem.kapali = False
                ss.commit()

            # Yalnız merkez dışındaki şubeye yetkili kullanıcı
            from database.models.sube import Sube
            with Session(eng) as ss:
                merkez = ss.scalar(select(Sube).where(Sube.merkez.is_(True)))
                diger = Sube(firma_id=merkez.firma_id, sube_kodu="SUBE2", sube_adi="Şube 2",
                             merkez=False, aktif=True)
                ss.add(diger)
                ss.commit()
                diger_id = diger.id
            kapsamlar = app.ayar.setdefault("kapsamlar", {})
            firma_kapsam = kapsamlar.setdefault(str(k["firma"]), {})
            kullanici_anahtar = str(k["kullanici_test"])
            firma_kapsam[kullanici_anahtar] = {"subeler": [diger_id]}
            try:
                call("GET", "ozet", q={"tarih": g})
                p = call("POST", "siparis/onizleme", o)
                self.assertEqual(Decimal(str(p["toplamlar"]["genel_toplam"])), Decimal(o["onay_toplam"]))
                r = call("POST", "islem/siparis", istek("siparis", o))
                self.assertEqual(r["durum"], "kaydedildi", r)
                with Session(eng) as ss:
                    self.assertEqual(ss.get(SatisSiparisi, r["sonuc"]["id"]).sube_id, diger_id)
                call("POST", "siparis/onizleme", {**o, "sube_id": 999999}, beklenen=422)
            finally:
                firma_kapsam.pop(kullanici_anahtar, None)

            # Bakım ve geri yükleme
            bakim = Path(a["durum_klasoru"]) / "bakim"
            bekleyen = tahsilat(c[5], "10", 0)
            bakim.write_text("1")
            call("POST", "islem/tahsilat", bekleyen, beklenen=503)
            bakim.unlink()
            eng = app.motorlar[k["firma"]]
            islem.nesil_yenile(eng)
            call("POST", "islem/tahsilat", bekleyen, beklenen=409)

            # Yenileme ve cihaz iptali
            st, yeni = app.isle("POST", "/api/v1/yenile", {}, {}, {"yenileme": oturum["yenileme"]})
            self.assertEqual(st, 200)
            h["Authorization"] = "Bearer " + yeni["erisim"]
            cihazlar = call("GET", "cihazlar", q={"tumu": "1"})["kayitlar"]
            hedef = next(x for x in cihazlar if x["cihaz_id"] == "test-device-sinirli")
            call("POST", f"cihazlar/{hedef['id']}/iptal", {"engelle": True})
            call("GET", "ben", headers=hs, beklenen=401)

            from database.system.models import User
            with app.Sistem() as ss:
                user = ss.get(User, k["kullanici_test"])
                user.aktif = False
                ss.commit()
            call("GET", "ben", beklenen=401)

    sonuc = unittest.TextTestRunner(verbosity=2).run(Akis("test_akis"))
    return 0 if sonuc.wasSuccessful() else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--calistir":
        sys.exit(calistir(sys.argv[2]))
    unittest.main()
