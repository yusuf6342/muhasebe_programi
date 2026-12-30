"""Altı mobil kayıt türü; yalnız geçici ve sentetik SQLite ortamında çalışır."""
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


class MobilAltiTest(unittest.TestCase):
    def test_alti_islem(self):
        with tempfile.TemporaryDirectory(prefix="cin_mobil_alti_", ignore_cleanup_errors=True) as d:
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
    from database.models.alis_faturasi import AlisFaturasi
    from database.models.alis_siparisi import AlisSiparisi
    from database.models.cari import Cari, CariIslem, SatisHareketi
    from database.models.doviz import DovizKuru
    from database.models.finans import FinansHareketi, FinansHesabi, GiderFisi, KasaMakbuzu, KrediKartiTanimi
    from database.models.hizmet import HizmetKarti
    from database.models.satis_faturasi import SatisFaturasi
    from database.models.satis_siparisi import SatisSiparisi
    from database.models.stok import StokLotu
    from database.session_manager import oturum
    from database.system.models import Company
    from mobil import islem, makbuz
    from mobil.ortak import bugun, json_metin

    logging.basicConfig(level=logging.ERROR)
    with app.Sistem() as ss:
        co = ss.get(Company, k["firma"])
        eng = app.firma_ac({"id": co.id, "kod": co.firma_kodu, "ad": co.unvan,
                            "uid": co.firma_uid, "db": co.db_path})
    H = k["hesaplar"]
    with Session(eng) as s:
        s.get(FinansHesabi, H["havale"]).acilis_bakiyesi = D("100000")
        s.get(FinansHesabi, H["nakit"]).acilis_bakiyesi = D("100000")
        g = HizmetKarti(hizmet_kodu="GBANKA", hizmet_adi="Test Banka Masrafı", hizmet_turu="GIDER",
                        aktif=True, kdv_orani=D("0"))
        s.add(g)
        s.commit()
        gider = g.id
        kart = s.scalar(select(KrediKartiTanimi.id))

    def giris(ad):
        st, r = app.isle("POST", "/api/v1/giris", {}, {}, {
            "kullanici_adi": ad, "parola": pw, "cihaz_id": "test-device-" + ad, "cihaz_ad": "Test"})
        assert st == 200, r
        return {"Authorization": "Bearer " + r["erisim"], "X-Firma-Id": str(k["firma"])}

    h = giris("test")
    hs = giris("sinirli")
    nesil = islem.nesil(eng)

    def masaustu():
        with app.Sistem() as ss:
            co = ss.get(Company, k["firma"])
            f = {"id": co.id, "kod": co.firma_kodu, "ad": co.unvan, "uid": co.firma_uid, "db": co.db_path}
        oturum.set_user(user_id=k["kullanici_test"], kullanici_adi="test", ad_soyad="Test",
                        role_kod="YONETICI", role_ad="Yönetici", permissions=[])
        oturum.set_company(company_id=f["id"], firma_kodu=f["kod"], firma_unvan=f["ad"],
                           firma_uid=f["uid"], db_path=f["db"])
        app.firma_ac(f)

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

    def istek(v):
        return {"anahtar": uuid.uuid4().hex, "veri": v, "nesil": nesil}

    sayac = [0]

    def no():
        sayac[0] += 1
        return f"T6-{sayac[0]:04d}"

    def cari(tur="Müşteri"):
        n = no()
        with Session(eng) as s:
            c = Cari(cari_kodu=n, unvan=f"ALTİ TEST {n} {uuid.uuid4().hex[:8]}", cari_turu=tur,
                     aktif=True, adres="Test adresi")
            s.add(c)
            s.commit()
            return c.id

    def stok():
        with Session(eng) as s:
            return D(s.scalar(select(func.coalesce(func.sum(StokLotu.kalan_miktar), 0))))

    def durum():
        with Session(eng) as s:
            r = {}
            for m in (SatisFaturasi, AlisFaturasi, SatisSiparisi, AlisSiparisi, KasaMakbuzu,
                      FinansHareketi, CariIslem, GiderFisi):
                r[m.__name__] = s.scalar(select(func.count()).select_from(m))
            r["acik"] = [(x.id, str(D(x.kalan_acik_tutar).normalize()))
                         for x in s.scalars(select(SatisHareketi).order_by(SatisHareketi.id))]
        r["stok"] = str(stok())
        return r

    def satir(miktar="1", fiyat="100", **ek):
        r = {"stok_id": k["urunler"][0], "birim": "Adet", "miktar": str(miktar)}
        if fiyat is not None:
            r.update(birim_fiyat=str(fiyat), manuel_fiyat=True)
        r.update(ek)
        return r

    def belge(tur, cid=None, satirlar=None, **ek):
        alis = tur.startswith("alis")
        v = {"cari_id": cid or (k["tedarikci"] if alis else k["cariler"][0]), "depo_id": k["depo"],
             "kayit": "kesin", "satirlar": satirlar or [satir(fiyat="50" if alis else "100")]}
        if tur == "alis_fatura":
            v["tedarikci_fatura_no"] = no()
        v.update(ek)
        return v

    def hazir(tur, v):
        v = json.loads(json.dumps(v))
        p = call("POST", f"alti/{tur.replace('_duzenle', '')}/onizleme", v)
        if tur in ("tahsilat", "odeme"):
            v["beklenen"] = p["beklenen"]
        else:
            v["onay_toplam"] = str(p["toplamlar"]["genel_toplam"])
        return istek(v)

    def gonder(tur, req):
        return call("POST", "islem/" + tur, req)

    def basarili(r):
        assert r.get("durum") == "kaydedildi", r
        return r["sonuc"]

    def kaydet(tur, v):
        return basarili(gonder(tur, hazir(tur, v)))

    def odeme(yontem, tutar):
        return {"yontem": yontem, "hesap_id": kart if yontem == "kart" else H[yontem], "tutar": str(tutar)}

    def mak(cid, tutar, yontem="nakit", **ek):
        v = {"cari_id": cid, "para_birimi": "TRY", "odemeler": [odeme(yontem, tutar)]}
        v.update(ek)
        return v

    def acik(tur, cid):
        return call("GET", f"makbuz/{tur}/cari/{cid}")["kalemler"]

    def kalanlar(tur, cid):
        return [D(x["kalan"]) for x in acik(tur, cid)]

    def kaynak_belge(kt, bid, miktar):
        z = call("GET", f"kaynak/{kt}/{bid}")
        x = z["satirlar"][0]
        r = {"stok_id": x["stok_id"], "birim": x["birim"], "miktar": str(miktar),
             "kaynak_satir_id": x["id"]}
        tur = "alis_fatura" if kt.startswith("alis") else "satis_fatura"
        return tur, belge(tur, z["cari_id"], [r], kaynak={"tur": kt, "id": bid, "surum": z["surum"]})

    testler = []

    def test(fn):
        testler.append(fn)
        return fn

    @test
    def alti_tur_ve_pdf():
        from database.alis_faturasi_service import AlisFaturasiService
        from database.alis_siparisi_service import AlisSiparisiService
        from database.satis_faturasi_service import SatisFaturasiService
        from database.satis_siparisi_service import SatisSiparisiService

        m, ted = cari(), cari("Tedarikçi")
        once = durum()
        ss = kaydet("siparis", belge("siparis", m))
        asp = kaydet("alis_siparis", belge("alis_siparis", ted))
        sonra = durum()
        for a_ in ("stok", "SatisFaturasi", "AlisFaturasi", "KasaMakbuzu", "FinansHareketi", "CariIslem"):
            assert once[a_] == sonra[a_], (a_, once[a_], sonra[a_])
        s0 = stok()
        af = kaydet("alis_fatura", belge("alis_fatura", ted, [satir(2, 50)]))
        assert stok() == s0 + 2, (s0, stok())
        sf = kaydet("satis_fatura", belge("satis_fatura", m, [satir(1, 100)]))
        assert stok() == s0 + 1, (s0, stok())
        assert durum()["FinansHareketi"] == once["FinansHareketi"]
        th = kaydet("tahsilat", mak(m, 50))
        od = kaydet("odeme", mak(ted, 50))
        masaustu()
        for servis, sonuc in ((SatisSiparisiService, ss), (AlisSiparisiService, asp),
                              (SatisFaturasiService, sf), (AlisFaturasiService, af)):
            liste = servis.listele()
            eslesen = []
            for x in liste:
                nesne = next((x[a_] for a_ in ("siparis", "fatura") if a_ in x), None)
                xid = nesne.id if nesne is not None else x.get("id")
                if xid is not None and int(xid) == sonuc["id"]:
                    eslesen.append(x)
            assert len(eslesen) == 1, (servis.__name__, sonuc, len(eslesen),
                                       [list(x.keys()) for x in liste[:1]])
        with Session(eng) as s:
            for sonuc, tur in ((th, "TAHSILAT"), (od, "ODEME")):
                mm = s.get(KasaMakbuzu, sonuc["id"])
                assert mm.makbuz_turu == tur and mm.tutar == D("50")
        for tur, sonuc in (("siparis", ss), ("alis_siparis", asp), ("satis", sf), ("alis", af),
                           ("tahsilat", th), ("odeme", od)):
            p = call("GET", f"pdf/{tur}/{sonuc['id']}")
            assert p.startswith(b"%PDF"), tur
        for tur, sonuc in (("satis", sf), ("alis", af)):
            d = call("GET", f"fatura/{tur}/{sonuc['id']}")
            assert D(d["odenen"]) == 50, d
            assert d["kapamalar"], d
        for tur in ("siparis", "satis_fatura", "alis_fatura", "alis_siparis", "tahsilat", "odeme"):
            st, r = raw("POST", "islem/" + tur, istek({"kayit": "kesin", "odemeler": []}), headers=hs)
            assert st == 403, (tur, st, r)
            st, r = raw("POST", f"alti/{tur}/onizleme", {}, headers=hs)
            assert st == 403, (tur, st, r)
        assert not any(call("GET", "ben", headers=hs)["islemler"].values())
        st, _ = raw("GET", "ben", headers={**hs, "X-Firma-Id": str(k["firma2"])})
        assert st == 403

    @test
    def siparisten_kismi_ve_eszamanli():
        for alis in (False, True):
            cid = cari("Tedarikçi" if alis else "Müşteri")
            kt = "alis_siparis" if alis else "siparis"
            sp = kaydet(kt, belge(kt, cid, [satir(10, 50 if alis else 100)]))
            tur, v = kaynak_belge(kt, sp["id"], 4)
            kaydet(tur, v)
            z = call("GET", f"kaynak/{kt}/{sp['id']}")
            assert D(z["satirlar"][0]["kalan"]) == 6, z
            tur, v = kaynak_belge(kt, sp["id"], 6)
            r1, r2 = hazir(tur, v), hazir(tur, v)
            if alis:
                r2["veri"]["tedarikci_fatura_no"] = no()
            with ThreadPoolExecutor(max_workers=2) as ex:
                rr = list(ex.map(lambda q: gonder(tur, q), [r1, r2]))
            assert sorted(x["durum"] for x in rr) == ["kaydedildi", "reddedildi"], rr
            z = call("GET", f"kaynak/{kt}/{sp['id']}")
            assert D(z["satirlar"][0]["faturalanan"]) == 10, z

    @test
    def irsaliyeden_fatura():
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService
        from database.satis_irsaliyesi_service import SatisIrsaliyesiService

        for alis in (False, True):
            cid = cari("Tedarikçi" if alis else "Müşteri")
            kt = "alis_siparis" if alis else "siparis"
            fiyat = D("50") if alis else D("100")
            sp = kaydet(kt, belge(kt, cid, [satir(5, fiyat)]))
            lid = call("GET", f"kaynak/{kt}/{sp['id']}")["satirlar"][0]["id"]
            masaustu()
            v = {"irsaliye_tarihi": bugun(), "cari_id": cid, "depo": "ANA DEPO", "siparis_id": sp["id"]}
            r = {"siparis_satiri_id": lid, "urun_kodu": "U001", "urun_adi": "Test Menteşe",
                 "miktar": D("3"), "birim": "Adet", "birim_fiyat": fiyat, "kdv_orani": D("20")}
            if alis:
                iid = int(AlisIrsaliyesiService.kaydet(v, [r]).id)
                ik = "alis_irsaliye"
            else:
                iid = int(SatisIrsaliyesiService.kaydet(v, [r]).id)
                SatisIrsaliyesiService.sevk_et(iid)
                ik = "satis_irsaliye"
            s0 = stok()
            z = call("GET", f"kaynak/{kt}/{sp['id']}")
            assert D(z["satirlar"][0]["kalan"]) == 2, z
            tur, f = kaynak_belge(ik, iid, 3)
            sonuc = kaydet(tur, f)
            assert stok() == s0, (ik, s0, stok())
            d = call("GET", f"fatura/{'alis' if alis else 'satis'}/{sonuc['id']}")
            assert d["satirlar"][0]["siparis_satiri_id"] == lid, d

    @test
    def fiyatsiz_alis_irsaliyesi():
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService

        cid = cari("Tedarikçi")
        masaustu()
        iid = int(AlisIrsaliyesiService.kaydet(
            {"irsaliye_tarihi": bugun(), "cari_id": cid, "giris_depo": "ANA DEPO"},
            [{"urun_kodu": "U001", "urun_adi": "Test Menteşe", "miktar": D("2"), "birim": "Adet",
              "birim_fiyat": D("0"), "fiyat_bekleniyor": True, "kdv_orani": D("20")}]).id)
        s0 = stok()
        tur, f = kaynak_belge("alis_irsaliye", iid, 2)
        f["satirlar"][0].update(birim_fiyat="60", manuel_fiyat=True)
        sonuc = kaydet(tur, f)
        assert D(sonuc["tutar"]) == 144, sonuc
        assert stok() == s0

    @test
    def birlesik_geri_alma_ve_tekrar():
        # Satış faturası kaydı tahsilat oluşturmaz; birleşik ödeme yalnız alış faturasında kalır.
        for tur in ("alis_fatura",):
            cid = cari("Tedarikçi")
            v = belge(tur, cid, [satir(2, 100)], odemeler=[odeme("nakit", 50), odeme("havale", 70)])
            req = hazir(tur, v)
            once = durum()
            gercek = makbuz.servise_yaz

            def hata(*args, **kw):
                gercek(*args, **kw)
                raise ValueError("Test: makbuz sonrası hata")

            with patch("mobil.makbuz.servise_yaz", side_effect=hata):
                r = gonder(tur, req)
            assert r["durum"] == "reddedildi", r
            assert durum() == once, (once, durum())

            req = hazir(tur, v)
            with ThreadPoolExecutor(max_workers=2) as ex:
                rr = list(ex.map(lambda _: gonder(tur, req), range(2)))
            kayit = basarili(gonder(tur, req))
            assert any(x["durum"] == "kaydedildi" for x in rr), rr
            assert D(kayit["makbuzlar"][0]["tutar"]) == 120, kayit
            assert call("GET", f"islem/{tur}/{req['anahtar']}")["sonuc"]["id"] == kayit["id"]
            farkli = json.loads(json.dumps(req))
            farkli["veri"]["aciklama"] = "farklı"
            st, _ = raw("POST", "islem/" + tur, farkli)
            assert st == 409, st
            if tur == "alis_fatura":
                st, r = raw("POST", "alti/alis_fatura/onizleme", {**v, "odemeler": []})
                assert st == 409, (st, r)
            mt = "odeme" if tur == "alis_fatura" else "tahsilat"
            once = durum()
            with patch("mobil.makbuz.servise_yaz", side_effect=hata):
                r = gonder(mt, hazir(mt, mak(cid, 10)))
            assert r["durum"] == "reddedildi", r
            assert durum() == once

    @test
    def secim_fifo_avans():
        for tur in ("tahsilat", "odeme"):
            ft = "alis_fatura" if tur == "odeme" else "satis_fatura"
            ct = "Tedarikçi" if tur == "odeme" else "Müşteri"

            def kur():
                c = cari(ct)
                for tutar in ("1000", "2000"):
                    kaydet(ft, belge(ft, c, [satir(1, None, giris_turu="brut", giris_tutari=tutar)]))
                    # Net/brüt girişte fiyat alanı gönderilmez.
                return c

            c = kur()
            a = acik(tur, c)
            assert [D(x["kalan"]) for x in a] == [D(1000), D(2000)], a
            kaydet(tur, mak(c, 1500, dagitim=[{"hareket_id": a[1]["hareket_id"], "tutar": "1500"}]))
            assert kalanlar(tur, c) == [D(1000), D(500)], kalanlar(tur, c)

            c = kur()
            kaydet(tur, mak(c, 1500))
            assert kalanlar(tur, c) == [D(1500)], kalanlar(tur, c)

            c = kur()
            a = acik(tur, c)
            r = kaydet(tur, mak(c, 1250, dagitim=[{"hareket_id": a[0]["hareket_id"], "tutar": "1000"}]))
            assert D(r["avans"]) == 250, r
            assert kalanlar(tur, c) == [D(2000)]

            c = cari(ct)
            r = kaydet(tur, mak(c, 1500))
            assert D(r["avans"]) == 1500, r
            f = kaydet(ft, belge(ft, c, [satir(1, 100)]))
            ac = call("GET", f"makbuz/{tur}/cari/{c}")
            if ac["kalemler"] and ac["avanslar"]:
                once = durum()["FinansHareketi"]
                basarili(gonder("avans_mahsup", istek({
                    "tur": tur, "cari_id": c, "avans_id": ac["avanslar"][0]["hareket_id"],
                    "hareket_id": ac["kalemler"][0]["hareket_id"], "tutar": "100"})))
                assert durum()["FinansHareketi"] == once
            assert f["id"]

    @test
    def pos_banka_kart_karma():
        c = cari("Müşteri/Tedarikçi")
        kaydet("satis_fatura", belge("satis_fatura", c, [satir(10, 100)]))
        kaydet("alis_fatura", belge("alis_fatura", c, [satir(10, 100)]))
        r = kaydet("tahsilat", mak(c, 1000, "pos"))
        assert (D(r["pos"]["brut"]), D(r["pos"]["komisyon"]), D(r["pos"]["net"])) == (1000, 20, 980), r
        assert kalanlar("odeme", c) == [D(1200)]
        r = kaydet("odeme", mak(c, 1000, "havale", masraf={"tutar": "10", "hizmet_id": gider}))
        assert D(r["masraf"]["tutar"]) == 10, r
        assert kalanlar("odeme", c) == [D(200)]
        d = call("GET", f"makbuz/odeme/{r['id']}")
        assert d["masraflar"], d
        r = kaydet("odeme", mak(c, 100, "kart"))
        assert kalanlar("odeme", c) == [D(100)]
        call("GET", f"pdf/odeme/{r['id']}")
        r = kaydet("odeme", {"cari_id": c, "odemeler": [odeme("nakit", 40), odeme("havale", "59.99")]})
        assert D(r["tutar"]) == D("99.99"), r
        assert kalanlar("odeme", c) == [D("0.01")], kalanlar("odeme", c)
        assert kalanlar("tahsilat", c) == [D(200)]

        perakende = k["perakende"]
        st, r = raw("POST", "alti/tahsilat/onizleme", mak(perakende, 10))
        assert st == 422, (st, r)
        st, r = raw("POST", "alti/odeme/onizleme", mak(k["cariler"][0], 10))
        assert st == 422, (st, r)
        st, r = raw("POST", "alti/tahsilat/onizleme", mak(c, 10, para_birimi="USD"))
        assert st == 422, (st, r)

    @test
    def fiyat_kdv_doviz():
        c = cari()
        v = belge("satis_fatura", c, [
            satir("3.66", None),
            satir(2, None, giris_turu="net", giris_tutari="200"),
            satir(2, None, giris_turu="brut", giris_tutari="240"),
            satir("0.5", None, birim="Koli"),
        ])
        p = call("POST", "alti/satis_fatura/onizleme", v)
        assert all(D(x["iskonto"]) == 0 for x in p["satirlar"]), p
        assert D(p["satirlar"][1]["toplam"]) == D(p["satirlar"][2]["toplam"]) == 240, p
        r = kaydet("satis_fatura", v)
        assert D(r["tutar"]) == D(p["toplamlar"]["genel_toplam"])

        for tur in ("satis_fatura", "alis_fatura", "siparis"):
            cid = cari("Tedarikçi") if tur == "alis_fatura" else c
            v = belge(tur, cid, [satir(2, 10)], para_birimi="USD")
            with Session(eng) as s:
                for x in s.scalars(select(DovizKuru)):
                    s.delete(x)
                s.commit()
            st, r = raw("POST", f"alti/{tur}/onizleme", v)
            assert st == 422, (tur, st, r)
            with Session(eng) as s:
                s.add(DovizKuru(rate_date=bugun(), currency_code="USD", forex_buying=D(40),
                                forex_selling=D(40), effective_buying=D(40), effective_selling=D(40),
                                source="MANUEL"))
                s.commit()
            r = kaydet(tur, v)
            if tur != "siparis":
                assert D(r["tutar"]) == 960, r
                call("GET", f"pdf/{'alis' if tur == 'alis_fatura' else 'satis'}/{r['id']}")
        once = durum()
        st, r = raw("POST", "alti/satis_fatura/onizleme", belge("satis_fatura", c, [satir(0)]))
        assert st == 400, (st, r)
        assert durum() == once

    @test
    def onay_ve_duzenleme():
        c = cari()
        s0 = stok()
        for tur in ("siparis", "satis_fatura", "alis_fatura", "alis_siparis"):
            cid = cari("Tedarikçi") if tur.startswith("alis") else c
            r = kaydet(tur, belge(tur, cid, kayit="onaya_gonder"))
            assert stok() == s0 or tur == "alis_fatura", (tur, s0, stok())
            if tur == "alis_fatura":
                assert stok() == s0, (tur, s0, stok())
            if tur in ("siparis", "satis_fatura", "alis_siparis"):
                v = belge(tur, cid, [satir(2, 50 if tur.startswith("alis") else 100)], kayit="onaya_gonder")
                v["siparis_id" if tur == "siparis" else "belge_id"] = r["id"]
                v["surum"] = r["surum"]
                r = kaydet(tur + "_duzenle", v)
            onay = basarili(gonder(tur + "_onay", istek({"belge_id": r["id"], "surum": r["surum"]})))
            assert onay["belge_durumu"] != "TASLAK", onay
            s0 = stok()

    @test
    def yeni_cari_ve_tur_bazli_etkinlik():
        once = durum()
        v = {"unvan": "Zümrüt Deneme Mobilya", "cari_turu": "Müşteri/Tedarikçi"}
        r = basarili(gonder("cari_yeni", istek(v)))
        assert r["id"]
        r2 = gonder("cari_yeni", istek(v))
        assert r2["durum"] == "reddedildi", r2
        assert durum() == once
        app.ayar["yazma_turleri"] = ["siparis"]
        try:
            st, r = raw("POST", "islem/satis_fatura", istek(belge("satis_fatura")))
            assert st == 403, (st, r)
            assert call("GET", "ben")["islemler"]["siparis"] is True
        finally:
            app.ayar.pop("yazma_turleri", None)
        once = durum()
        islem.gecis(eng)
        islem.gecis(eng)
        assert islem.nesil(eng) == nesil
        assert durum() == once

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
