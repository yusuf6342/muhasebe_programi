"""Mobil satış sonrası tahsilat, Açık Hesap ve kayıt kaynağı; yalnız sentetik test ortamı."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import traceback
import unittest
import uuid
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MobilSatisTahsilatTest(unittest.TestCase):
    def test_satis_tahsilat(self):
        with tempfile.TemporaryDirectory(prefix="cin_mobil_st_", ignore_cleanup_errors=True) as d:
            env = dict(os.environ)
            env.update(PYTHONIOENCODING="utf-8", MUHASEBE_BAGLANTI_KIPI="yerel_sqlite",
                       MUHASEBE_DB_DIR=str(Path(d) / "test" / "veri"))
            ayar = str(Path(d) / "test" / "ayar.json")
            for komut in (
                [sys.executable, "-m", "mobil", "test-hazirla", "--ayar", ayar],
                [sys.executable, str(Path(__file__).resolve()), "--calistir", ayar],
            ):
                r = subprocess.run(komut, cwd=ROOT, env=env, capture_output=True, text=True,
                                   encoding="utf-8", timeout=600)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            if os.environ.get("MOBIL_TEST_CIKTI"):
                print(r.stdout + r.stderr)


def calistir(ayar_yolu):
    sys.path.insert(0, str(ROOT))
    import logging
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch

    from mobil.__main__ import ayar_oku, ortam_hazirla, olustur

    a = ayar_oku(ayar_yolu)
    ortam_hazirla(a)
    app = olustur(a)
    t = Path(ayar_yolu).parent
    k = json.loads((t / "test_verileri.json").read_text(encoding="utf-8"))
    pw = json.loads((t / "test_giris.json").read_text(encoding="utf-8"))["parola"]

    from sqlalchemy import func, select
    from sqlalchemy.orm import Session
    from database import kayit_kaynagi
    from database.fatura_makbuz_listesi import fatura_makbuzlari
    from database.finans_service import FinansService
    from database.models.cari import Cari, CariIslem, CariKapatma, SatisHareketi
    from database.models.finans import FinansHareketi, KasaMakbuzu, SatisFaturaMakbuzBagi
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.stok import StokLotu
    from database.satis_faturasi_service import SatisFaturasiService
    from database.session_manager import oturum
    from database.system.models import Company, Permission, Role, RolePermission, User, UserCompany
    from mobil import islem, makbuz
    from mobil.ortak import bugun, json_metin

    logging.basicConfig(level=logging.ERROR)
    with app.Sistem() as ss:
        co = ss.get(Company, k["firma"])
        firma = {"id": co.id, "kod": co.firma_kodu, "ad": co.unvan, "uid": co.firma_uid, "db": co.db_path}
        ana = ss.get(User, k["kullanici_test"])
        yalniz = Role(kod="YALNIZ_SATIS", ad="Yalnız Satış")
        ss.add(yalniz)
        ss.flush()
        for kod in ("stok_goruntuleme", "cari_goruntuleme", "satis_goruntuleme", "satis_duzenleme",
                    "satis_fiyat_degistirme"):
            p = ss.scalar(select(Permission).where(Permission.kod == kod))
            if p is None:
                p = Permission(kod=kod, ad=kod, modul="test")
                ss.add(p)
                ss.flush()
            ss.add(RolePermission(role_id=yalniz.id, permission_id=p.id))
        kullanicilar = {}
        for i, (ad, soyad, rol) in enumerate((("melih", "Melih", ana.role_id), ("fuat", "Fuat", ana.role_id),
                                              ("yusuf", "Yusuf", ana.role_id), ("satici", "Satıcı", yalniz.id))):
            u = User(kullanici_kodu=f"M{i}", ad_soyad=soyad, kullanici_adi=ad, parola_hash=ana.parola_hash,
                     role_id=rol, aktif=True, sifre_degistirmeli=False)
            ss.add(u)
            ss.flush()
            ss.add(UserCompany(user_id=u.id, company_id=firma["id"]))
            kullanicilar[ad] = u.id
        ss.commit()
    eng = app.firma_ac(firma)
    H = k["hesaplar"]
    with Session(eng) as s:
        for lot in s.scalars(select(StokLotu)):
            lot.kalan_miktar = D("5000")
        s.commit()
    nesil = islem.nesil(eng)

    def giris(ad, cihaz=None):
        st, r = app.isle("POST", "/api/v1/giris", {}, {}, {
            "kullanici_adi": ad, "parola": pw, "cihaz_id": cihaz or "test-device-" + ad, "cihaz_ad": "Chrome"})
        assert st == 200, r
        return {"Authorization": "Bearer " + r["erisim"], "X-Firma-Id": str(k["firma"])}

    h = giris("test")

    def masaustu(ad="test", soyad="Test"):
        uid = kullanicilar.get(ad, k["kullanici_test"])
        oturum.set_user(user_id=uid, kullanici_adi=ad, ad_soyad=soyad,
                        role_kod="YONETICI", role_ad="Yönetici", permissions=[])
        oturum.set_company(company_id=firma["id"], firma_kodu=firma["kod"], firma_unvan=firma["ad"],
                           firma_uid=firma["uid"], db_path=firma["db"])
        app.firma_ac(firma)

    def raw(method, path, body=None, q=None, headers=None):
        st, r = app.isle(method, "/api/v1/" + path, q or {}, headers or h, body or {})
        if hasattr(r, "veri") and isinstance(r.veri, bytes):
            return st, r.veri
        r = json.loads(json_metin(r))
        return st, r.get("veri", r)

    def call(method, path, body=None, q=None, headers=None):
        st, r = raw(method, path, body, q, headers)
        assert st == 200, f"{method} {path}: {st} {r}"
        return r

    def istek(v, **ek):
        return {"anahtar": uuid.uuid4().hex, "veri": v, "nesil": nesil, **ek}

    def cari():
        n = uuid.uuid4().hex[:10]
        with Session(eng) as s:
            c = Cari(cari_kodu="S" + n, unvan=f"SATIŞ TEST {n}", cari_turu="Müşteri", aktif=True, adres="Test")
            s.add(c)
            s.commit()
            return c.id

    def sayim():
        with Session(eng) as s:
            return {m.__name__: s.scalar(select(func.count()).select_from(m)) for m in (
                SatisFaturasi, KasaMakbuzu, FinansHareketi, CariIslem, CariKapatma, SatisFaturaMakbuzBagi)}

    def fatura(cid, tutar="1000", tercih="sonra_tahsilat", **ek):
        v = {"cari_id": cid, "depo_id": k["depo"], "kayit": "kesin",
             "satirlar": [{"stok_id": k["urunler"][0], "birim": "Adet", "miktar": "1",
                           "giris_turu": "brut", "giris_tutari": str(tutar)}]}
        if tercih:
            v["tahsilat_tercihi"] = tercih
        v.update(ek)
        return v

    def hazir(tur, v, headers=None):
        v = json.loads(json.dumps(v))
        p = call("POST", f"alti/{tur}/onizleme", v, headers=headers)
        if tur == "tahsilat":
            v["beklenen"] = p["beklenen"]
        else:
            v["onay_toplam"] = str(p["toplamlar"]["genel_toplam"])
        return istek(v)

    def gonder(tur, req, headers=None):
        return call("POST", "islem/" + tur, req, headers=headers)

    def basarili(r):
        assert r.get("durum") == "kaydedildi", r
        return r["sonuc"]

    def red(r, kod=None):
        assert r.get("durum") == "reddedildi", r
        if kod:
            assert r["hata"]["kod"] == kod, r
        return r["hata"]

    def kaydet(tur, v, headers=None):
        return basarili(gonder(tur, hazir(tur, v, headers), headers))

    def detay(fid, headers=None):
        return call("GET", f"fatura/satis/{fid}", headers=headers)

    def odeme(tutar, yontem="nakit"):
        return {"yontem": yontem, "hesap_id": H[yontem], "tutar": str(tutar)}

    def bagli(fid, tutar, yontem="nakit", **ek):
        d = detay(fid)
        pay = min(D(str(tutar)), D(d["acik_tutar"]))
        v = {"cari_id": d["cari_id"], "para_birimi": "TRY", "tutar": str(tutar), "fatura_id": fid,
             "fatura_surum": d["surum"], "fatura_para_birimi": d["para_birimi"],
             "odemeler": [odeme(tutar, yontem)],
             "dagitim": [{"hareket_id": d["acik_kalemler"][0], "tutar": str(pay)}]}
        v.update(ek)
        return v

    def acik(fid):
        return D(detay(fid)["acik_tutar"])

    testler = []

    def test(fn):
        testler.append(fn)
        return fn

    @test
    def normal_satis_ve_sifir():
        c = cari()
        once = sayim()
        p = call("POST", "alti/satis_fatura/onizleme", fatura(c))
        assert p["tahsilat_tercihi"] == "sonra_tahsilat", p
        f = kaydet("satis_fatura", fatura(c))
        sonra = sayim()
        assert sonra["SatisFaturasi"] == once["SatisFaturasi"] + 1
        for m in ("KasaMakbuzu", "FinansHareketi", "CariKapatma", "SatisFaturaMakbuzBagi"):
            assert sonra[m] == once[m], m
        assert f["tahsilata_uygun"] and D(f["acik_tutar"]) == 1000 and f["makbuzlar"] == [], f
        d = detay(f["id"])
        assert d["odeme_durumu"] == "acik" and d["tahsilat_makbuzlari"] == [], d
        assert d["tahsilat_tercihi"] == "sonra_tahsilat"

        v = fatura(cari())
        v["satirlar"] = [{"stok_id": k["urunler"][0], "birim": "Adet", "miktar": "1",
                          "birim_fiyat": "100", "manuel_fiyat": True, "iskonto": "100"}]
        z = kaydet("satis_fatura", v)
        assert D(z["tutar"]) == 0 and not z["tahsilata_uygun"] and D(z["acik_tutar"]) == 0, z
        assert not detay(z["id"])["tahsilata_uygun"]
        assert sayim()["KasaMakbuzu"] == once["KasaMakbuzu"]

    @test
    def acik_hesap():
        c = cari()
        once = sayim()
        v = fatura(c, tercih="acik_hesap")
        req = hazir("satis_fatura", v)
        f = basarili(gonder("satis_fatura", req))
        tekrar = basarili(gonder("satis_fatura", req))
        assert tekrar["id"] == f["id"] and tekrar["tahsilat_tercihi"] == "acik_hesap"
        sorgu = call("GET", f"islem/satis_fatura/{req['anahtar']}")
        assert sorgu["sonuc"]["tahsilat_tercihi"] == "acik_hesap"
        sonra = sayim()
        for m in ("KasaMakbuzu", "FinansHareketi", "CariKapatma"):
            assert sonra[m] == once[m], m
        farkli = json.loads(json.dumps(req))
        farkli["veri"]["tahsilat_tercihi"] = "sonra_tahsilat"
        st, r = raw("POST", "islem/satis_fatura", farkli)
        assert st == 409 and r["hata"]["kod"] == "anahtar_cakismasi", r

        celiski = {**fatura(c, tercih="acik_hesap", odemeler=[odeme(100)]), "onay_toplam": "1000"}
        st, r = raw("POST", "alti/satis_fatura/onizleme", celiski)
        assert st == 422 and r["hata"]["kod"] == "acik_hesap_celiskisi", r
        kotu = istek(celiski)
        red(gonder("satis_fatura", kotu), "acik_hesap_celiskisi")
        red(gonder("satis_fatura", istek({**celiski, "tahsilat_tercihi": "sonra_tahsilat"})), "tahsilat_ayri")
        assert sayim() == sonra
        duzelt = hazir("satis_fatura", fatura(c, tercih="acik_hesap"))
        duzelt["onceki_anahtar"] = kotu["anahtar"]
        basarili(gonder("satis_fatura", duzelt))
        belirsiz = hazir("satis_fatura", fatura(c, tercih="acik_hesap"))
        belirsiz["onceki_anahtar"] = req["anahtar"]
        st, r = raw("POST", "islem/satis_fatura", belirsiz)
        assert st == 409 and r["hata"]["kod"] == "onceki_islem", r

        kaydet("tahsilat", bagli(f["id"], 1000))
        d = detay(f["id"])
        assert d["odeme_durumu"] == "kapali" and d["tahsilat_tercihi"] == "acik_hesap", d

    @test
    def kaynak_faturaya_kapama():
        c = cari()
        eski = kaydet("satis_fatura", fatura(c, 500, "acik_hesap"))
        f = kaydet("satis_fatura", fatura(c))
        once = sayim()
        m = kaydet("tahsilat", bagli(f["id"], 1000))
        sonra = sayim()
        assert sonra["KasaMakbuzu"] == once["KasaMakbuzu"] + 1
        assert sonra["FinansHareketi"] == once["FinansHareketi"] + 1
        assert D(m["fatura_kalan"]) == 0 and acik(f["id"]) == 0 and acik(eski["id"]) == 500
        md = call("GET", f"makbuz/tahsilat/{m['id']}")
        assert md["kaynak_fatura"]["id"] == f["id"], md
        assert call("GET", f"tahsilat/{m['id']}")["kaynak_fatura"]["id"] == f["id"]

        g = kaydet("satis_fatura", fatura(c))
        kaydet("tahsilat", bagli(g["id"], 400))
        assert acik(g["id"]) == 600 and acik(eski["id"]) == 500
        kaydet("tahsilat", bagli(g["id"], "100.25"))
        assert acik(g["id"]) == D("499.75")
        d = detay(g["id"])
        assert d["odeme_durumu"] == "kismi" and len(d["tahsilat_makbuzlari"]) == 2, d

        p1 = kaydet("satis_fatura", fatura(k["perakende"], 300, "acik_hesap"))
        p2 = kaydet("satis_fatura", fatura(k["perakende"], 300))
        kaydet("tahsilat", bagli(p2["id"], 300))
        assert acik(p1["id"]) == 300 and acik(p2["id"]) == 0

        # Bağımsız genel tahsilat FIFO davranışını korur.
        kaydet("tahsilat", {"cari_id": c, "para_birimi": "TRY", "odemeler": [odeme(200)]})
        assert acik(eski["id"]) == 300 and acik(g["id"]) == D("499.75")

    @test
    def hata_tekrar_ve_eszamanlilik():
        c = cari()
        f = kaydet("satis_fatura", fatura(c))
        once = sayim()
        gercek = makbuz.servise_yaz

        def hata(*args, **kw):
            gercek(*args, **kw)
            raise ValueError("Test hatası")

        with patch("mobil.makbuz.servise_yaz", side_effect=hata):
            red(gonder("tahsilat", hazir("tahsilat", bagli(f["id"], 400))))
        assert sayim() == once and acik(f["id"]) == 1000

        req = hazir("tahsilat", bagli(f["id"], 400))
        with ThreadPoolExecutor(max_workers=2) as ex:
            list(ex.map(lambda _: gonder("tahsilat", req), range(2)))
        m = basarili(gonder("tahsilat", req))
        assert sayim()["KasaMakbuzu"] == once["KasaMakbuzu"] + 1 and acik(f["id"]) == 600
        assert call("GET", f"islem/tahsilat/{req['anahtar']}")["sonuc"]["id"] == m["id"]
        farkli = json.loads(json.dumps(req))
        farkli["veri"]["odemeler"][0]["tutar"] = farkli["veri"]["tutar"] = "300"
        st, _ = raw("POST", "islem/tahsilat", farkli)
        assert st == 409

        r1 = hazir("tahsilat", bagli(f["id"], 600))
        r2 = hazir("tahsilat", bagli(f["id"], 600))
        with ThreadPoolExecutor(max_workers=2) as ex:
            rr = list(ex.map(lambda q: gonder("tahsilat", q), [r1, r2]))
        assert sorted(x["durum"] for x in rr) == ["kaydedildi", "reddedildi"], rr
        assert acik(f["id"]) == 0 and sayim()["KasaMakbuzu"] == once["KasaMakbuzu"] + 2

        g = kaydet("satis_fatura", fatura(c))
        v = bagli(g["id"], 100)
        once = sayim()
        for ek in ({"fatura_para_birimi": "USD"}, {"para_birimi": "USD"}, {"cari_id": cari()},
                   {"fatura_surum": "eski"}, {"odemeler": [{"yontem": "nakit", "tutar": "100"}]},
                   {"odemeler": [{"yontem": "nakit", "hesap_id": H["havale"], "tutar": "100"}]},
                   {"tutar": "0", "odemeler": [odeme(0)]}, {"tutar": "150"}):
            st, r = raw("POST", "alti/tahsilat/onizleme", {**v, **ek})
            assert st in (400, 404, 409, 422), (ek, st, r)
            red(gonder("tahsilat", istek({**v, **ek, "beklenen": {}})))
        assert sayim() == once

        # İptal yalnız o makbuzun payını geri açar.
        masaustu()
        FinansService.kasa_makbuz_iptal(m["id"])
        assert acik(f["id"]) == 400
        d = detay(f["id"])
        iptal = next(x for x in d["tahsilat_makbuzlari"] if x["makbuz_id"] == m["id"])
        assert D(iptal["fatura_kapanan"]) == 0, iptal
        assert sum(D(x["fatura_kapanan"]) for x in d["tahsilat_makbuzlari"]) == D(d["odenen"]) == 600

    @test
    def fazla_karma_pos_ve_coklu():
        c = cari()
        f = kaydet("satis_fatura", fatura(c))
        v = bagli(f["id"], 1200)
        st, r = raw("POST", "alti/tahsilat/onizleme", v)
        assert st == 422 and r["hata"]["kod"] == "fazla_tutar", r
        m = kaydet("tahsilat", {**v, "fazla_avans": True})
        assert D(m["kapanan"]) == 1000 and D(m["avans"]) == 200
        x = detay(f["id"])["tahsilat_makbuzlari"][0]
        assert D(x["tutar"]) == 1200 and D(x["fatura_kapanan"]) == 1000

        c = cari()
        f = kaydet("satis_fatura", fatura(c))
        m = kaydet("tahsilat", bagli(f["id"], 1000, "pos"))
        assert (D(m["pos"]["brut"]), D(m["pos"]["komisyon"]), D(m["pos"]["net"])) == (1000, 20, 980), m
        d = detay(f["id"])
        assert D(d["odenen"]) == 1000 and len(d["tahsilat_makbuzlari"]) == 1 and not d["diger_kapamalar"], d
        assert call("GET", f"pdf/tahsilat/{m['id']}").startswith(b"%PDF")

        f = kaydet("satis_fatura", fatura(c))
        v = bagli(f["id"], "1000.50")
        v["odemeler"] = [odeme("600.25"), odeme("400.25", "havale")]
        m = kaydet("tahsilat", {**v, "fazla_avans": True})
        d = detay(f["id"])
        assert len(d["tahsilat_makbuzlari"]) == 1 and D(d["tahsilat_makbuzlari"][0]["fatura_kapanan"]) == 1000

        c = cari()
        a1 = kaydet("satis_fatura", fatura(c, 300))
        a2 = kaydet("satis_fatura", fatura(c, 700))
        m = kaydet("tahsilat", {"cari_id": c, "para_birimi": "TRY", "odemeler": [odeme(1000)]})
        for ff, pay in ((a1, 300), (a2, 700)):
            d = detay(ff["id"])
            x = d["tahsilat_makbuzlari"][0]
            assert x["makbuz_id"] == m["id"] and D(x["tutar"]) == 1000 and D(x["fatura_kapanan"]) == pay, x
            masaustu()
            pc = fatura_makbuzlari(ff["id"])
            assert pc["kapanan"] == D(d["odenen"]) and pc["kalan"] == D(d["acik_tutar"])
            assert [y["makbuz_id"] for y in pc["makbuzlar"]] == [m["id"]]

    @test
    def kullanici_ve_cihaz():
        tel1, tel2 = "melih-telefon-1", "melih-telefon-2"
        hm = giris("melih", tel1)
        assert call("GET", "ben", headers=hm)["istemci"]["ad"].startswith("Mobil İstemci")
        assert "id" not in call("GET", "ben", headers=hm)["istemci"]
        call("POST", "istemci/ad", {"ad": "Melih Telefon 1"}, headers=hm)
        hm2 = giris("melih", tel2)
        st, _ = raw("POST", "istemci/ad", {"ad": "melih telefon 1"}, headers=hm2)
        assert st == 409
        call("POST", "istemci/ad", {"ad": "Melih Telefon 2"}, headers=hm2)
        hf = giris("fuat", tel1)
        hy = giris("yusuf")

        def satis(hd):
            return kaydet("satis_fatura", fatura(cari(), 100), hd)

        fm, fm2, ff, fy = satis(hm), satis(hm2), satis(hf), satis(hy)
        km, km2, kf, ky = (detay(x["id"])["kayit_kaynagi"] for x in (fm, fm2, ff, fy))
        assert (km["kullanici"], km["kaynak"], km["cihaz"]) == ("Melih", "Mobil", "Melih Telefon 1"), km
        assert (km2["kullanici"], km2["cihaz"]) == ("Melih", "Melih Telefon 2"), km2
        assert (kf["kullanici"], kf["cihaz"]) == ("Fuat", "Melih Telefon 1"), kf
        assert ky["kullanici"] == "Yusuf" and ky["cihaz"].startswith("Mobil İstemci"), ky
        assert "cihaz_id" not in km and "kullanici_id" not in km and km["kayit_zamani"]

        for alan in ("kullanici_id", "cihaz_id", "cihaz_adi", "kanal", "created_by_user_id"):
            st, r = raw("POST", "alti/satis_fatura/onizleme", fatura(cari(), **{alan: 1}), headers=hm)
            assert st == 400, (alan, st, r)
            red(gonder("satis_fatura", istek(fatura(cari(), **{alan: 1})), hm))

        liste = call("GET", "fatura/satis", q={"kaynak": "Fuat"})["kayitlar"]
        assert [x["id"] for x in liste] == [ff["id"]], liste
        liste = call("GET", "fatura/satis", q={"kaynak": "Melih Telefon 2"})["kayitlar"]
        assert [x["id"] for x in liste] == [fm2["id"]], liste

        call("POST", "istemci/ad", {"ad": "Yeni Ad"}, headers=hm)
        assert detay(fm["id"])["kayit_kaynagi"]["cihaz"] == "Melih Telefon 1"

        # PC'de başka kullanıcı düzenler ve tahsil eder.
        masaustu("yusuf", "Yusuf")
        taslak = kaydet("satis_fatura", fatura(cari(), 100, kayit="onaya_gonder"), hm)
        masaustu("yusuf", "Yusuf")
        b = SatisFaturasiService.getir(taslak["id"])
        SatisFaturasiService.kaydet(
            {"fatura_tarihi": b.fatura_tarihi, "vade_tarihi": b.vade_tarihi, "cari_id": b.cari_id,
             "depo": b.depo, "sube_id": b.sube_id, "aciklama": "PC düzeltmesi"},
            [{"urun_kodu": "U001", "urun_adi": "Test Menteşe", "miktar": D("1"), "birim": "Adet",
              "birim_fiyat": D("100"), "kdv_orani": D("20")}], taslak["id"])
        kt = detay(taslak["id"])["kayit_kaynagi"]
        assert kt["kullanici"] == "Melih" and kt["kaynak"] == "Mobil" and kt["son_duzenleyen"] == "Yusuf", kt

        masaustu("yusuf", "Yusuf")
        pm = FinansService.kasa_tahsilat_makbuzu_kaydet({
            "tarih": bugun(), "cari_id": fm["cari_id"], "fatura_id": fm["id"], "makbuz_no_otomatik": True,
            "satirlar": [{"odeme_sekli": "NAKİT / KASA", "finans_hesap_id": H["nakit"], "tutar": D("40")}]})
        d = detay(fm["id"])
        assert d["kayit_kaynagi"]["kullanici"] == "Melih"
        x = d["tahsilat_makbuzlari"][0]
        assert x["makbuz_id"] == pm.id and x["kullanici"] == "Yusuf" and x["kaynak"] == "PC", x
        assert D(x["fatura_kapanan"]) == 40

        mm = kaydet("tahsilat", bagli(fm["id"], 10), hf)
        mk = call("GET", f"makbuz/tahsilat/{mm['id']}")["kayit_kaynagi"]
        assert mk["kullanici"] == "Fuat" and mk["kaynak"] == "Mobil", mk

        masaustu()
        ozet = {o["id"]: o for o in SatisFaturasiService.listele_ozet()}
        o = ozet[fm["id"]]
        assert (o["satisi_giren"], o["kayit_kaynagi"], o["kayit_cihazi"]) == ("Melih", "Mobil", "Melih Telefon 1")
        eski = ozet[k["faturalar"][0]]
        assert eski["kayit_kaynagi"] == kayit_kaynagi.ESKI and eski["kayit_cihazi"] == kayit_kaynagi.ESKI
        with Session(eng) as s:
            assert s.scalar(select(func.count()).select_from(kayit_kaynagi.tablo).where(
                kayit_kaynagi.tablo.c.belge_turu == kayit_kaynagi.SATIS,
                kayit_kaynagi.tablo.c.belge_id.in_(k["faturalar"]))) == 0

        # Kayıt kaynağı yazılamazsa fatura da oluşmaz.
        once = sayim()
        req = hazir("satis_fatura", fatura(cari()), hm)
        with patch("database.kayit_kaynagi.damgala", lambda *a_, **k_: None):
            red(gonder("satis_fatura", req, hm))
        assert sayim() == once

    @test
    def yetki_sinirlari():
        hs = giris("satici")
        c = cari()
        st, r = raw("POST", "alti/satis_fatura/onizleme", fatura(c), headers=hs)
        assert st == 403 and r["hata"]["kod"] == "tahsilat_yetkisi", r
        red(gonder("satis_fatura", istek({**fatura(c), "onay_toplam": "1000"}), hs), "tahsilat_yetkisi")
        f = kaydet("satis_fatura", fatura(c, tercih="acik_hesap"), hs)
        m = kaydet("tahsilat", bagli(f["id"], 100))
        d = detay(f["id"], hs)
        assert d["tahsilat_makbuzlari"] == [] and d["gizli_makbuz_sayisi"] == 1 and not d["tahsilata_uygun"], d
        assert d["kayit_kaynagi"]["kullanici"] == "Satıcı"
        st, _ = raw("GET", f"makbuz/tahsilat/{m['id']}", headers=hs)
        assert st in (403, 404)
        h2 = giris("firma2")
        for yol in (f"fatura/satis/{f['id']}", f"makbuz/tahsilat/{m['id']}"):
            st, _ = raw("GET", yol, headers=h2)
            assert st == 403, (yol, st)

    hatalar = []
    secim = os.environ.get("MOBIL_TEST_SEC")
    for fn in testler:
        if secim and fn.__name__ not in secim.split(","):
            continue
        try:
            fn()
            print("OK", fn.__name__, flush=True)
        except Exception:
            hatalar.append(fn.__name__)
            print("HATA", fn.__name__, flush=True)
            traceback.print_exc()
    return 1 if hatalar else 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--calistir":
        sys.exit(calistir(sys.argv[2]))
    unittest.main()
