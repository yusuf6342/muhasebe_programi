"""Satış faturasında lot seçimi ve çoklu lot dağılımı kabul testleri (izole SQLite)."""

import itertools
import os
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, func, select  # noqa: E402

from tests.stok_test_ortami import StokOrtami  # noqa: E402
from database import satis_lot_service as sls  # noqa: E402
from database.database import get_session  # noqa: E402
from database.konsinye_service import YON_ALINAN, KonsinyeService  # noqa: E402
from database.models.donem import Donem  # noqa: E402
from database.models.satis_faturasi import SatisFaturasi  # noqa: E402
from database.models.stok import Depo, StokBirim, StokHareketi, StokLotu  # noqa: E402
from database.satis_faturasi_service import SatisFaturasiService as S  # noqa: E402

D = Decimal
G1, G2, GUN, G4 = date(2026, 5, 1), date(2026, 5, 2), date(2026, 6, 1), date(2026, 6, 10)
_sayac = itertools.count(1)


def dec(v):
    return D(str(v))


class _Temel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.o = StokOrtami("satis_lot")
        KonsinyeService._schema_hazir_engine_id = None
        KonsinyeService.ensure_schema()
        sls.schema_hazirla(cls.o.engine)
        cls.izler = []
        cls._iz = patch("database.user_audit.audit_document",
                        lambda eylem, **k: cls.izler.append((eylem, k)))
        cls._iz.start()

    @classmethod
    def tearDownClass(cls):
        cls._iz.stop()
        KonsinyeService._schema_hazir_engine_id = None
        cls.o.kapat()

    def setUp(self):
        self.kod = f"L{next(_sayac):03d}"
        self.stok_id = self.o.urun_ekle(self.kod, "Test Ürün")

    # -- yardımcılar
    def lot(self, ad, miktar=10, fiyat=40, tarih=G1, depo="ANA DEPO", kod=None):
        self.o.alis(miktar, fiyat, tarih, lot=ad, depo=depo, kod=kod or self.kod)
        with get_session() as s:
            return s.scalar(select(func.max(StokLotu.id)))

    def ad(self, lid):
        with get_session() as s:
            return s.get(StokLotu, lid).lot_no

    def kalan(self, *idler):
        with get_session() as s:
            r = tuple(dec(s.get(StokLotu, i).kalan_miktar) for i in idler)
        return r[0] if len(r) == 1 else r

    def satir(self, miktar, *lotlar, birim="Adet", kod=None, **ek):
        v = {"urun_kodu": kod or self.kod, "urun_adi": "Test Ürün", "miktar": dec(miktar), "birim": birim,
             "birim_fiyat": D(100), "iskonto_orani": D(0), "kdv_orani": D(20)}
        if lotlar:
            v["lot_secim"] = sls.MANUEL
            v["lot_tahsisleri"] = [{"lot_id": l, "miktar": dec(m)} for l, m in lotlar]
        v.update(ek)
        return v

    def veri(self, tarih=GUN, **ek):
        return {"fatura_tarihi": tarih, "vade_tarihi": tarih, "cari_id": self.o.mus_id,
                "depo": "ANA DEPO", "sales_person_id": 1, **ek}

    def kaydet(self, *satirlar, fid=None, **ek):
        return S.kaydet(self.veri(**ek), list(satirlar), fid)

    def sat(self, *satirlar, **ek):
        return S.onayla(self.kaydet(*satirlar, **ek).id)

    def dagilim(self, f, i=0):
        f = S.getir(f.id)
        return {t["lot_id"]: t["miktar"] for t in sls.ozet_oku(f.id).get(f.satirlar[i].id, [])}

    def cikislar(self, f):
        with get_session() as s:
            return [(h.lot_id, dec(h.miktar)) for h in s.scalars(select(StokHareketi).where(
                StokHareketi.belge_no == f.fatura_no, StokHareketi.hareket_turu == "FATURA ÇIKIŞ"
            ).order_by(StokHareketi.id))]

    def iade(self, f, miktar, tarih=GUN):
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        return SatisIadeFaturasiService.kaydet(
            {"iade_tarihi": tarih, "cari_id": self.o.mus_id, "depo": "ANA DEPO", "kaynak_fatura_id": f.id,
             "iade_odeme_tutari": D(0)},
            [self.satir(miktar, kaynak_fatura_satiri_id=f.satirlar[0].id)])

    def birim(self, ad="Metre"):
        with get_session() as s:
            s.add(StokBirim(stok_id=self.stok_id, birim_adi=ad, carpan=D(1) / D("3.66"),
                            ifade_kaynak="Adet", ifade_hedef=ad, ifade_carpan=D("3.66")))


class SatisLotTest(_Temel):
    def test_01_tek_lot_kalici(self):
        a, b = self.lot("A"), self.lot("B", fiyat=60, tarih=G2)
        f = self.kaydet(self.satir(6, (b, 6)))
        self.assertEqual(self.kalan(a, b), (10, 10))  # taslak stok düşmez
        self.assertEqual(self.dagilim(f), {b: 6})
        tid = sls.ozet_oku(f.id)[f.satirlar[0].id][0]["tahsis_id"]
        f = self.kaydet(self.satir(6, (b, 6), lot_satir_id=f.satirlar[0].id), fid=f.id, _lot_istemci=True)
        self.assertEqual(sls.ozet_oku(f.id)[f.satirlar[0].id][0]["tahsis_id"], tid)
        f = S.onayla(f.id)
        self.assertEqual(self.kalan(a, b), (10, 4))
        self.assertEqual(self.cikislar(f), [(b, 6)])
        self.assertEqual(dec(f.satirlar[0].fifo_birim_maliyeti), 60)
        with get_session() as s:
            t = sls.tahsisler(s, f.id)[f.satirlar[0].id][0]
            self.assertEqual(t["durum"], sls.UYGULANDI)
            self.assertEqual(s.get(StokHareketi, t["hareket_id"]).lot_id, b)

    def test_02_coklu_lot(self):
        a, b = self.lot("A"), self.lot("B", fiyat=64, tarih=G2)
        f = self.sat(self.satir(12, (a, 5), (b, 7)))
        self.assertEqual(self.kalan(a, b), (5, 3))
        self.assertEqual(len(f.satirlar), 1)
        self.assertEqual(dec(f.tl_genel_toplam), 1440)
        self.assertEqual(dec(f.satirlar[0].fifo_birim_maliyeti), 54)
        self.assertEqual(f.satirlar[0].lot_no, sls.COKLU)
        self.assertEqual(self.o.hareket_bakiye(kod=self.kod), 8)

    def test_03_toplam_talep_ve_yabanci_lot(self):
        a = self.lot("A")
        b = self.lot("B", tarih=G2)
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(self.satir(6, (a, 6)), self.satir(5, (a, 5)))
        f = self.sat(self.satir(3, (a, 3)), self.satir(4, (a, 4)))
        self.assertEqual((self.dagilim(f, 0), self.dagilim(f, 1)), ({a: 3}, {a: 4}))
        # otomatik satır önde olsa da manuel satır kendi lotunu alır
        f = self.sat(self.satir(5), self.satir(3, (a, 3)))
        self.assertEqual(self.dagilim(f, 1), {a: 3})
        self.assertEqual(self.kalan(a, b), (0, 5))
        diger = self.lot("C", depo="DEPO 2")
        self.o.urun_ekle(self.kod + "X", "Başka")
        yabanci = self.lot("X", kod=self.kod + "X")
        for lid in (diger, yabanci, 999999):
            with self.assertRaises(sls.LotHatasi):
                self.kaydet(self.satir(1, (lid, 1)))
        v = self.satir(1, (b, 1))
        v["lot_tahsisleri"][0]["firma_id"] = 12345
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(v)

    def test_04_birim_donusumu(self):
        self.birim()
        a, b = self.lot("A"), self.lot("B", tarih=G2)
        v = self.satir("3.66", (b, "3.66"), birim="Metre")
        v["lot_tahsisleri"][0]["birim"] = "Metre"
        f = self.sat(v)
        self.assertEqual(self.kalan(a, b), (10, 9))
        v = self.satir(10, (a, 3), (b, 7), birim="Metre")
        for t in v["lot_tahsisleri"]:
            t["birim"] = "Metre"
        f = self.sat(v)
        self.assertEqual(sum(m for _, m in self.cikislar(f)), D("2.7322"))
        v = self.satir(1, (a, 1))
        v["lot_tahsisleri"][0]["birim"] = "Yokbirim"
        with self.assertRaises(ValueError):
            self.kaydet(v)
        with self.assertRaises(ValueError):
            self.kaydet(self.satir(1, (a, 1), birim="Yokbirim"))

    def test_05_duzeltme_ve_iptal(self):
        a, b = self.lot("A"), self.lot("B", tarih=G2)
        f = self.sat(self.satir(6, (b, 6)))
        S.onay_kaldir(f.id)
        self.assertEqual(self.kalan(b), 10)
        sid = f.satirlar[0].id
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(self.satir(8, lot_satir_id=sid), fid=f.id, _lot_istemci=True)
        self.kaydet(self.satir(8, (b, 8), lot_satir_id=sid), fid=f.id, _lot_istemci=True)
        S.onayla(f.id)
        self.assertEqual(self.kalan(a, b), (10, 2))
        S.iptal_et(f.id, "test")
        self.assertEqual(self.kalan(a, b), (10, 10))
        self.assertEqual(self.o.hareket_bakiye(kod=self.kod), 20)

    def test_06_iade(self):
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        a, b = self.lot("A"), self.lot("B", tarih=G2)
        f = self.sat(self.satir(6, (b, 6)))
        r = self.iade(f, 2)
        self.assertEqual(self.kalan(a, b), (10, 6))
        with self.assertRaises(ValueError):
            self.iade(f, 5)
        with self.assertRaises(ValueError):
            S.onay_kaldir(f.id)
        self.assertEqual(self.kalan(b), 6)
        SatisIadeFaturasiService.iptal_et(r.id)
        self.assertEqual(self.kalan(b), 4)
        S.onay_kaldir(f.id)
        self.assertEqual(self.kalan(b), 10)

    def test_07_irsaliye_ve_siparis(self):
        from database.satis_irsaliyesi_service import SatisIrsaliyesiService as IS
        from database.satis_siparisi_service import SatisSiparisiService

        a, b = self.lot("A", 5), self.lot("B", 5, tarih=G2)
        ir = IS.kaydet({"irsaliye_tarihi": GUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
                       [self.satir(10)])
        IS.sevk_et(ir.id)
        self.assertEqual(self.kalan(a, b), (0, 0))
        iid = ir.satirlar[0].id
        once = self.o.hareket_sayisi()
        on = sls.irsaliye_onizleme(iid, self.kod, D(7), "Adet")
        self.assertEqual({l["lot_id"]: l["ayrilan"] for l in on["lotlar"]}, {a: 5, b: 2})
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(self.satir(7, (a, 7), irsaliye_satiri_id=iid), irsaliye_id=ir.id)
        f1 = self.sat(self.satir(7, irsaliye_satiri_id=iid), irsaliye_id=ir.id)
        f2 = self.sat(self.satir(3, irsaliye_satiri_id=iid), irsaliye_id=ir.id)
        self.assertEqual(self.dagilim(f1), {a: 5, b: 2})
        self.assertEqual(self.dagilim(f2), {b: 3})
        self.assertEqual(self.o.hareket_sayisi(), once)
        # fatura iptali irsaliye çıkışını geri almaz; pay yeniden faturalanabilir
        S.iptal_et(f2.id, "test")
        self.assertEqual(self.kalan(a, b), (0, 0))
        f2 = self.sat(self.satir(3, irsaliye_satiri_id=iid), irsaliye_id=ir.id)
        self.assertEqual(self.dagilim(f2), {b: 3})
        self.assertEqual(self.o.hareket_sayisi(), once)
        self.iade(f2, 1)
        self.assertEqual(self.kalan(a, b), (0, 1))

        c = self.lot("C", 10, tarih=G2)
        sip = SatisSiparisiService.kaydet(
            {"siparis_tarihi": GUN, "termin_tarihi": G4, "cari_id": self.o.mus_id, "onayla": True},
            [{"urun_kodu": self.kod, "urun_adi": "Test Ürün", "miktar": D(4), "birim": "Adet",
              "birim_satis_fiyati": D(100), "kdv_orani": D(20)}], [])
        self.sat(self.satir(4, (c, 4), siparis_satiri_id=sip.satirlar[0].id), siparis_id=sip.id)
        self.assertEqual(self.kalan(b, c), (1, 6))

    def test_08_eszamanlilik_geri_alma_tekrar(self):
        a = self.lot("A", 5)
        self.lot("B", 20, tarih=G2)
        f1, f2 = self.kaydet(self.satir(3, (a, 3))), self.kaydet(self.satir(3, (a, 3)))
        with patch("database.fon_service.FonService.satis_onaylandi", side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError):
                S.onayla(f1.id)
        self.assertEqual(self.kalan(a), 5)
        self.assertEqual(sls.ozet_oku(f1.id)[f1.satirlar[0].id][0]["durum"], sls.TASLAK)

        sonuc, kapi = [], threading.Barrier(2)

        def calis(fid):
            kapi.wait()
            try:
                S.onayla(fid)
                sonuc.append(fid)
            except Exception as exc:  # noqa: BLE001
                sonuc.append(exc)

        th = [threading.Thread(target=calis, args=(f.id,)) for f in (f1, f2)]
        [t.start() for t in th]
        [t.join(60) for t in th]
        kazanan = [x for x in sonuc if isinstance(x, int)]
        self.assertEqual(len(kazanan), 1, sonuc)
        self.assertEqual(self.kalan(a), 2)
        kaybeden = f2.id if kazanan[0] == f1.id else f1.id
        with self.assertRaises(sls.LotHatasi):
            S.onayla(kaybeden)
        with self.assertRaises(ValueError):
            S.onayla(kazanan[0])
        self.assertEqual(self.kalan(a), 2)

    def test_09_tukenen_lot_ve_tarih(self):
        a = self.lot("A", 5)
        b = self.lot("B", 5, tarih=G4)
        f = self.sat(self.satir(5, (a, 5)))
        d = sls.ayrinti(f.id, f.satirlar[0].id)
        self.assertEqual((d["lotlar"][0]["lot_id"], d["lotlar"][0]["ayrilan"], d["lotlar"][0]["fiziksel"]),
                         (a, 5, 0))
        sec = {l["lot_id"]: l for l in sls.secenekler(self.kod, "Adet", "ANA DEPO", GUN)["lotlar"]}
        self.assertNotIn(a, sec)
        self.assertEqual(sec[b]["kullanilabilir"], 0)
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(self.satir(1, (b, 1)))
        # sonraki çıkış + iade: geçmiş tarihte kullanılabilir miktar sınırlı
        g = self.sat(self.satir(5, (b, 5)), tarih=date(2026, 6, 12))
        self.iade(g, 5, tarih=date(2026, 6, 20))
        self.assertEqual(self.kalan(b), 5)
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(self.satir(1, (b, 1)), tarih=date(2026, 6, 11))
        self.sat(self.satir(5, (b, 5)), tarih=date(2026, 6, 21))

    def test_10_konsinye_fifo_maliyet_mobil(self):
        from database import konsinye_satis_service as kss
        from database.hizli_satis_service import HizliSatisService
        from hizli_satis_sepet import HizliSatisSepet
        from mobil import ticari

        a, b = self.lot("A"), self.lot("B", fiyat=60, tarih=G2)
        with get_session() as s:
            depo_id = s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO"))
        sid = KonsinyeService.teslim_kaydet(
            yon=YON_ALINAN, cari_id=self.o.ted_id, depo_id=depo_id, belge_tarihi=G1,
            satirlar=[{"stok_kodu": self.kod, "miktar": D(10), "birim": "Adet", "birim_fiyat": D(50)}],
            onayla=True)["satirlar"][0]["id"]
        k = next(k for k in kss.kaynaklar(self.stok_id, "ANA DEPO") if k["teslim_satiri_id"] == sid)
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(self.satir(1, (k["kaynak_lot_id"], 1)))
        self.assertEqual({l["lot_id"] for l in sls.secenekler(self.kod, "Adet", "ANA DEPO", GUN)["lotlar"]},
                         {a, b})
        kt = [{"teslim_satiri_id": sid, "kaynak_lot_id": k["kaynak_lot_id"], "miktar": D(4)}]
        f = self.sat(self.satir(6, (b, 2), konsinye_tahsisleri=kt))
        self.assertEqual(self.kalan(a, b), (10, 8))
        self.assertEqual(sls.ayrinti(f.id, f.satirlar[0].id)["belirsiz"], 0)

        f = self.sat(self.satir(3))
        self.assertEqual(self.cikislar(f), [(a, 3)])
        self.assertEqual(sls.ayrinti(f.id, f.satirlar[0].id)["tur"], sls.OTO)
        with patch("database.access.maliyet_izinli", return_value=False):
            self.assertIsNone(sls.ayrinti(f.id, f.satirlar[0].id)["lotlar"][0]["maliyet"])
            self.assertIsNone(sls.secenekler(self.kod, "Adet", "ANA DEPO", GUN)["lotlar"][0]["maliyet"])

        oto = self.kaydet(self.satir(1))
        man = self.kaydet(self.satir(1, (b, 1)))
        self.assertTrue(ticari.duzenlenebilir("satis_fatura", S.getir(oto.id)))
        self.assertFalse(ticari.duzenlenebilir("satis_fatura", S.getir(man.id)))

        sepet = HizliSatisSepet()
        sepet.ekle(stok_id=self.stok_id, stok_kodu=self.kod, stok_adi="Test Ürün", miktar=2,
                   birim_fiyat=80, lot_id=b)
        HizliSatisService._kaydet_ve_onayla_tek_session(
            {"fatura_tarihi": GUN, "vade_tarihi": GUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO"},
            HizliSatisService._sepetten_satirlar(sepet), [])
        self.assertEqual(self.kalan(a, b), (7, 6))

    def test_11_koruma_otomatik_hizmet(self):
        a, b = self.lot("A"), self.lot("B", tarih=G2)
        f = self.kaydet(self.satir(4, (b, 4)))
        # eski istemci alanı hiç göndermez
        f = self.kaydet(self.satir(4), fid=f.id, aciklama="not")
        self.assertEqual(self.dagilim(f), {b: 4})
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(self.satir(5), fid=f.id)
        f = self.kaydet(self.satir(4, lot_satir_id=f.satirlar[0].id, aciklama="satır"), fid=f.id,
                        _lot_istemci=True)
        self.assertEqual(self.dagilim(f), {b: 4})
        f = self.kaydet(self.satir(4, lot_satir_id=f.satirlar[0].id, lot_secim=sls.OTO, lot_tahsisleri=[]),
                        fid=f.id, _lot_istemci=True)
        self.assertEqual(self.dagilim(f), {})
        S.onayla(f.id)
        self.assertEqual(self.kalan(a, b), (6, 10))
        with self.assertRaises(ValueError):
            self.kaydet(self.satir(1, (a, 1), hizmet_satiri=True))
        g = self.sat(self.satir(1, hizmet_satiri=True), self.satir(1, (b, 1)))
        self.assertEqual(self.dagilim(g, 0), {})
        self.assertEqual(self.kalan(a, b), (6, 9))

    def test_13_tekrar_istek(self):
        a, b = self.lot("A"), self.lot("B", tarih=G2)
        k = uuid.uuid4().hex
        ek = {"_numara_modu": "otomatik", "_olusturma_kimligi": k}
        f = self.kaydet(self.satir(2, (b, 2)), **ek)
        self.assertEqual(self.kaydet(self.satir(2, (b, 2)), **ek).id, f.id)
        with self.assertRaises(sls.FaturaCakismasi):
            self.kaydet(self.satir(2, (a, 2)), **ek)
        ek = {"fid": f.id, "row_version": f.row_version, "_guncelleme_kimligi": uuid.uuid4().hex}
        g = self.kaydet(self.satir(3, (b, 3)), **ek)
        self.assertEqual(self.kaydet(self.satir(3, (b, 3)), **ek).row_version, g.row_version)
        with self.assertRaises(sls.FaturaCakismasi):
            self.kaydet(self.satir(4, (b, 4)), **ek)
        self.assertEqual(self.dagilim(f), {b: 3})

    def test_14_surum_ve_degisen_durum(self):
        a, b = self.lot("A"), self.lot("B", tarih=G2)
        f = self.kaydet(self.satir(6, (b, 6)))
        g = self.kaydet(self.satir(7, (b, 7)), fid=f.id, row_version=f.row_version)
        with self.assertRaises(sls.FaturaCakismasi):
            self.kaydet(self.satir(1, (a, 1)), fid=f.id, row_version=f.row_version)
        with self.assertRaises(sls.FaturaCakismasi):
            S.onayla(f.id, beklenen_versiyon=f.row_version)
        self.sat(self.satir(5, (b, 5)))
        with self.assertRaises(sls.LotHatasi) as h:
            S.onayla(f.id, beklenen_versiyon=g.row_version)
        self.assertEqual(h.exception.satir, 0)
        self.assertEqual(self.kalan(a, b), (10, 5))
        from database.access import AccessError

        with patch("database.access.yetki_zorunlu", side_effect=AccessError("yok")):
            with self.assertRaises(AccessError):
                sls.secenekler(self.kod, "Adet", "ANA DEPO", GUN)
        c = self.lot("C", depo="DEPO 2")
        h2 = self.kaydet(self.satir(1, (c, 1)), depo="DEPO 2")
        with get_session() as s:
            s.scalar(select(Depo).where(Depo.ad == "DEPO 2")).aktif = False
        try:
            with self.assertRaises(ValueError):
                S.onayla(h2.id)
        finally:
            with get_session() as s:
                s.scalar(select(Depo).where(Depo.ad == "DEPO 2")).aktif = True

    def test_15_sayilar_kimlik_carpan(self):
        a, b = self.lot("A", 30), self.lot("B", tarih=G2)
        for kotu in ("abc", "NaN", "Infinity", "-1", "0", "", None, "1.00001", True):
            v = self.satir(1, (a, 1))
            v["lot_tahsisleri"][0]["miktar"] = kotu
            with self.assertRaises(sls.LotHatasi, msg=str(kotu)):
                self.kaydet(v)
        for v in (self.satir(2, (a, 1), (a, 1)), self.satir(2, (a, 1)),
                  self.satir(1, lot_secim=sls.MANUEL), self.satir(1, lot_secim="X"),
                  self.satir(1, lot_tahsisleri=[{"lot_id": a, "miktar": 1}])):
            with self.assertRaises(sls.LotHatasi):
                self.kaydet(v)
        self.sat(self.satir("1.2345", (a, "0.2345"), (b, 1)))
        self.assertEqual(self.kalan(a, b), (D("29.7655"), 9))
        g = self.kaydet(self.satir(1, (b, 1)))
        yabanci = sls.ozet_oku(g.id)[g.satirlar[0].id][0]["tahsis_id"]
        v = self.satir(1, (b, 1))
        v["lot_tahsisleri"][0]["tahsis_id"] = yabanci
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(v)
        with self.assertRaises(sls.LotHatasi):
            self.kaydet(self.satir(1, (b, 1), lot_satir_id=g.satirlar[0].id))
        with get_session() as s:
            s.add(StokBirim(stok_id=self.stok_id, birim_adi="Koli", carpan=D(10)))
        h = self.kaydet(self.satir(1, (a, 10), birim="Koli"))
        with get_session() as s:
            s.scalar(select(StokBirim).where(StokBirim.stok_id == self.stok_id)).carpan = D(12)
        h = self.kaydet(self.satir(1, birim="Koli", lot_satir_id=h.satirlar[0].id), fid=h.id,
                        _lot_istemci=True)
        h = S.onayla(h.id)
        self.assertEqual(self.cikislar(h), [(a, 10)])

    def test_17_donem_eski_kayit_denetim(self):
        a, b = self.lot("A"), self.lot("B", tarih=G2)
        self.izler.clear()
        f = self.kaydet(self.satir(2, (b, 2)))
        f = self.kaydet(self.satir(2, (a, 2)), fid=f.id)
        izler = [k for e, k in self.izler if e == "FATURA_LOT_DEGISTI"]
        self.assertEqual(len(izler), 2)
        self.assertEqual(izler[1]["eski"]["satirlar"][0]["lotlar"][0]["lot_id"], b)
        self.assertEqual(izler[1]["yeni"]["satirlar"][0]["lotlar"][0]["lot_id"], a)
        with get_session() as s:
            s.scalar(select(Donem)).kapali = True
        try:
            with self.assertRaises(ValueError):
                self.kaydet(self.satir(1, (a, 1)))
            with self.assertRaises(ValueError):
                S.onayla(f.id)
        finally:
            with get_session() as s:
                s.scalar(select(Donem)).kapali = False
        g = self.sat(self.satir(3))
        with get_session() as s:
            s.execute(delete(sls.T).where(sls.T.c.fatura_id == g.id))
        once = self.o.hareket_sayisi()
        d = sls.ayrinti(g.id, g.satirlar[0].id)
        self.assertEqual((d["tur"], d["lotlar"][0]["lot_id"], d["lotlar"][0]["ayrilan"]), ("ESKI", a, 3))
        self.assertEqual(sls.ozet_oku(g.id), {})
        self.assertEqual(self.o.hareket_sayisi(), once)


class SatisLotEkranTest(_Temel):
    def test_12_13_ekran_akisi(self):
        import tkinter as tk
        from tkinter import messagebox

        a, b = self.lot("A"), self.lot("B", tarih=G2)
        f = self.kaydet(self.satir(6), self.satir(2))
        mesajlar = []
        kayit = lambda *x, **k: mesajlar.append(x)  # noqa: E731
        cevap = {"v": True}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"LOCALAPPDATA": tmp}), \
                patch.object(messagebox, "showerror", kayit), patch.object(messagebox, "showwarning", kayit), \
                patch.object(messagebox, "showinfo", lambda *x, **k: None), \
                patch.object(messagebox, "askyesno", lambda *x, **k: (mesajlar.append(x), cevap["v"])[1]):
            import fatura_satir_araclar as arac
            import satis_lot_ui as ui
            from app import SatisFaturasiDialog

            root = tk.Tk()
            root.withdraw()

            def bekle(fn):
                def _b(_p, dlg):
                    son = time.time() + 20
                    while isinstance(dlg, ui.LotSecDialog) and dlg.bilgi is None and time.time() < son:
                        root.update()
                        time.sleep(0.05)
                    fn(dlg)
                    if dlg.winfo_exists():
                        dlg.destroy()
                return patch.object(ui, "_bekle", _b)

            def sec(dlg, lid, m=None):
                dlg.tablo.selection_set(str(lid))
                dlg.update()
                dlg._secildi()
                if m is not None:
                    dlg.girdi.set(str(m))
                    self.assertTrue(dlg.ayir())

            try:
                d = SatisFaturasiDialog(root, fatura=S.getir(f.id))
                d.update()
                hucre = lambda i: str(d.satir_tablosu.set(str(i), "lot_secimi"))  # noqa: E731
                self.assertTrue(d._lot_sec_btn.winfo_exists())
                self.assertEqual(hucre(0), "Otomatik")
                # vazgeç
                with bekle(lambda dlg: sec(dlg, b, 6)):
                    ui.lot_sec(d, 0)
                self.assertFalse(ui.manuel_mi(d.satirlar[0]))

                def tek(dlg):
                    dlg.arama.set(self.ad(b))
                    self.assertIn(str(b), dlg.tablo.get_children())
                    dlg.arama.set("")
                    sec(dlg, b)
                    dlg.uygula()
                with bekle(tek):
                    ui.lot_sec(d, 0)
                self.assertEqual(hucre(0), self.ad(b))

                def coklu(dlg):
                    self.assertEqual(dlg.lotlar[b]["kullanilabilir"], 4)
                    sec(dlg, a, 1)
                    dlg.uygula()
                    self.assertIsNone(dlg.result)
                    sec(dlg, b)
                    dlg.kalani_al()
                    dlg.uygula()
                with bekle(coklu):
                    ui.lot_sec(d, 1)
                self.assertEqual(hucre(1), sls.COKLU)

                # kopyala, taşı, sil
                d.satir_tablosu.selection_set("0")
                arac.satir_cogalt(d)
                self.assertEqual(len(d.satirlar), 3, mesajlar)
                self.assertFalse(any(k in d.satirlar[1] for k in ui.ALANLAR))
                d.satir_tablosu.selection_set("2")
                arac.satir_uste_tasi(d)
                self.assertEqual(hucre(1), sls.COKLU)
                # satır değişirse geç gelen sonuç uygulanmaz
                uid = ui._uid(d.satirlar[2])
                bag = ui._baglam(d, d.satirlar[2])
                del d.satirlar[2]
                d._satir_listesini_yenile()
                self.assertFalse(ui.uygula_sonuc(d, uid, bag, (sls.OTO, [], {})))
                mesajlar.clear()

                self.assertTrue(d._kaydet_kapatmadan(), mesajlar)
                self.assertEqual(self.dagilim(f, 0), {b: 6})
                self.assertEqual(self.dagilim(f, 1), {a: 1, b: 1})
                d.destroy()
                d = SatisFaturasiDialog(root, fatura=S.getir(f.id))
                d.update()
                self.assertEqual((hucre(0), hucre(1)), (self.ad(b), sls.COKLU))
                self.assertTrue(d._kaydet_kapatmadan(), mesajlar)
                self.assertEqual(self.dagilim(f, 1), {a: 1, b: 1})

                # yanıt kaybı
                gercek = S.kaydet

                def kayip(*x, **k):
                    gercek(*x, **k)
                    raise ConnectionError("koptu")
                with patch.object(S, "kaydet", staticmethod(kayip)):
                    self.assertTrue(d._kaydet_kapatmadan(), mesajlar)
                # yenileme hatası
                with patch.object(d, "_faturayi_doldur", side_effect=RuntimeError("x")):
                    self.assertTrue(d._kaydet_kapatmadan())
                self.assertTrue(d._gorunum_eski)
                self.assertIn("yenilenemedi", mesajlar[-1][1])
                v = S.getir(f.id).row_version
                self.assertFalse(d._kaydet_kapatmadan())
                self.assertEqual(S.getir(f.id).row_version, v)
                self.assertFalse(d._gorunum_eski)
                mesajlar.clear()

                # çakışma: ikinci deneme de ezmez
                g = S.getir(f.id)
                self.kaydet(self.satir(6, lot_satir_id=g.satirlar[0].id),
                            self.satir(2, lot_satir_id=g.satirlar[1].id), fid=f.id, _lot_istemci=True,
                            aciklama="başkası")
                v = S.getir(f.id).row_version
                cevap["v"] = False
                with patch.object(d, "_risk_limiti_onayi", return_value=(True, None)):
                    for _ in range(2):
                        with patch.object(ui.messagebox, "askyesno",
                                          lambda *x, **k: (mesajlar.append(x), x[0] == "Faturayı onayla")[1]):
                            d.onayla()
                        self.assertIn("değiştirilmiş", mesajlar[-1][1])
                self.assertEqual(S.getir(f.id).row_version, v)
                cevap["v"] = True
                d.destroy()
                mesajlar.clear()

                d = SatisFaturasiDialog(root, fatura=S.getir(f.id))
                d.update()
                with patch.object(d, "_risk_limiti_onayi", return_value=(True, None)):
                    d.onayla()
                self.assertTrue(S.getir(f.id).onaylandi, mesajlar)
                self.assertEqual(self.kalan(a, b), (9, 3))
                gorulen = []
                with bekle(lambda dlg: gorulen.append((type(dlg).__name__, len(dlg.tablo.get_children())))):
                    ui.lot_sec(d, 1)
                self.assertEqual(gorulen, [("LotDetayDialog", 2)])
                with patch("tkinter.simpledialog.askstring", return_value="test"):
                    d.onay_kaldir()
                self.assertEqual(self.kalan(a, b), (10, 10), mesajlar)
                with bekle(lambda dlg: dlg.otomatik()):
                    ui.lot_sec(d, 0)
                self.assertTrue(d._kaydet_kapatmadan(), mesajlar)
                self.assertEqual(self.dagilim(f, 0), {})
                self.assertEqual(self.dagilim(f, 1), {a: 1, b: 1})
                d.destroy()
                with get_session() as s:
                    self.assertEqual(s.scalar(select(func.count(SatisFaturasi.id))), 1)
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
