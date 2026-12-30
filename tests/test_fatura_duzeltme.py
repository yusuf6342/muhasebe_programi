"""Kayıtlı faturalarda satır kimliğine dayalı fark düzeltmesi kabul testleri."""

import sys
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stok_test_ortami import StokOrtami  # noqa: E402
from sqlalchemy import select  # noqa: E402

from database import fatura_duzeltme_service as fds  # noqa: E402
from database.acik_kalem_service import AcikKalemService  # noqa: E402
from database.alis_faturasi_service import AlisFaturasiService as A  # noqa: E402
from database.database import get_session  # noqa: E402
from database.models.cari import CariIslem, CariKapatma, SatisHareketi  # noqa: E402
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu  # noqa: E402
from database.satis_faturasi_service import SatisFaturasiService as S  # noqa: E402

G1, G2 = date(2026, 3, 1), date(2026, 3, 5)


def satir(kod="U001", m=10, f=100, **ek):
    return {"urun_kodu": kod, "urun_adi": kod, "miktar": D(str(m)), "birim": "Adet",
            "birim_fiyat": D(str(f)), "iskonto_orani": D(0), "kdv_orani": D(0), **ek}


def form(b):
    return [{"satir_id": s.id, "urun_kodu": s.urun_kodu, "miktar": s.miktar, "birim": s.birim,
             "birim_fiyat": s.birim_fiyat, "iskonto_orani": s.iskonto_orani, "kdv_orani": s.kdv_orani}
            for s in sorted(b.satirlar, key=lambda x: x.id)]


class DuzeltmeTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("duzeltme")
        self.u2 = self.o.urun_ekle("U002", "İkinci")

    def tearDown(self):
        self.o.kapat()

    def bas(self, cari, t=G1, **ek):
        return {"fatura_tarihi": t, "vade_tarihi": t, "cari_id": cari, "depo": "ANA DEPO", **ek}

    def alis(self, *satirlar, onay=False, t=G1):
        f = A.kaydet(self.bas(self.o.ted_id, t), list(satirlar))
        return A.onayla(f.id) if onay else f

    def satis(self, *satirlar, tahsilat=None):
        f = S.kaydet(self.bas(self.o.mus_id, G2), list(satirlar), tahsilat_verileri=tahsilat)
        return S.onayla(f.id)

    def duz(self, b, satirlar, **ek):
        srv = A if type(b).__name__ == "AlisFaturasi" else S
        v = self.bas(b.cari_id, b.fatura_tarihi, depo=b.depo, row_version=b.row_version)
        v.update({"silinen_satirlar": [], **ek})
        return srv.kaydet(v, satirlar, b.id)

    def ode(self, b, tutar, no="ODM-1"):
        with get_session() as s:
            alis = type(b).__name__ == "AlisFaturasi"
            s.add(CariIslem(cari_id=b.cari_id, tarih=G2, islem_turu="Ödeme" if alis else "Tahsilat",
                            belge_no=no, borc=D(tutar) if alis else D(0), alacak=D(0) if alis else D(tutar)))
            AcikKalemService.alacak_etkisi(s, b.cari_id, D(tutar), belge_no=no, tarih=G2,
                                           kaynak_tur="ODEME" if alis else "TAHSILAT")

    def kalem(self, no):
        with get_session() as s:
            h = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == no))
            return (abs(h.satis_tutari), h.kalan_acik_tutar) if h else None

    def hareketler(self, no):
        with get_session() as s:
            return [(h.id, h.lot_id, h.miktar, h.birim_maliyet) for h in s.scalars(
                select(StokHareketi).where(StokHareketi.belge_no == no).order_by(StokHareketi.id))]

    def test_1_tuketilmis_alisa_satir_ekle(self):
        f = self.alis(satir(m=300, f=240))
        self.ode(f, 72000)
        sat = self.satis(satir(m=160, f=300))
        f = A.getir(f.id)
        self.assertEqual(f.durum, "KAPALI")
        once, sonce = self.hareketler(f.fatura_no), self.hareketler(sat.fatura_no)
        g = self.duz(f, form(f) + [satir("U002", 36, 220, satir_uid="y1"), {"urun_kodu": "", "miktar": ""}])
        self.assertEqual(g.tl_genel_toplam, D(79920))
        self.assertEqual(self.kalem(f.fatura_no), (D(79920), D(-7920)))
        self.assertEqual(g.durum, "AÇIK")
        self.assertEqual(g.satirlar[0].id, f.satirlar[0].id)
        self.assertEqual(self.hareketler(f.fatura_no)[:1], once)
        self.assertEqual(self.hareketler(sat.fatura_no), sonce)
        self.assertEqual(self.o.lot_toplam(kod="U002"), D(36))

    def test_2_baska_onayli_alis_ayni_urun(self):
        f = self.alis(satir(), onay=True)
        self.satis(satir(m=10))
        g = self.duz(f, form(f) + [satir(m=5, f=120, satir_uid="a"), satir(m=5, f=120, satir_uid="b")])
        self.assertTrue(g.onaylandi)
        self.assertEqual(len({s.id for s in g.satirlar}), 3)
        self.assertEqual(self.o.lot_toplam(), D(10))
        # Gönderilmeyen satır ve alan korunur.
        h = S and A.kaydet(self.bas(g.cari_id, row_version=g.row_version),
                           [{"satir_id": g.satirlar[1].id, "miktar": D(6)}], g.id)
        self.assertEqual(len(h.satirlar), 3)
        self.assertEqual(self.o.lot_toplam(), D(11))

    def test_3_odenmis_satisa_satir_ekle(self):
        self.alis(satir(m=20))
        f = self.satis(satir(m=10, f=100))
        self.ode(f, 1000, "THS-1")
        f = S.getir(f.id)
        once = self.hareketler(f.fatura_no)
        g = self.duz(f, form(f) + [satir(m=2, f=150)])
        self.assertTrue(g.onaylandi)
        self.assertEqual(self.kalem(f.fatura_no), (D(1300), D(300)))
        self.assertEqual(self.hareketler(f.fatura_no)[:1], once)
        # Azaltma: fazla tahsilat avansa geçer, ödeme kaydı durur.
        r = form(g)
        r[0]["birim_fiyat"] = D(80)
        h = self.duz(g, r[:1], silinen_satirlar=[r[1]["satir_id"]])
        self.assertEqual(self.kalem(f.fatura_no), (D(800), D(0)))
        self.assertEqual(self.kalem("THS-1"), (D(0), D(-200)))
        self.assertEqual(self.o.lot_toplam(), D(10))
        r = form(h)
        r[0]["birim_fiyat"] = D(100)
        self.duz(h, r)
        self.assertEqual(self.kalem(f.fatura_no), (D(1000), D(0)))

    def test_3b_fatura_ici_tahsilat_korunur(self):
        from database.models.finans import FinansHareketi, FinansHesabi

        with get_session() as s:
            s.add(FinansHesabi(hesap_adi="TEST KASA", hesap_turu="KASA", aktif=True))
        self.alis(satir(m=20))
        f = self.satis(satir(), tahsilat=[{"tutar": D(1000), "odeme_sekli": "NAKİT / KASA", "hesap": "TEST KASA"}])
        with get_session() as s:
            fin = [(x.id, x.tutar) for x in s.scalars(select(FinansHareketi))]
        r = form(f)
        r[0]["birim_fiyat"] = D(90)
        self.duz(f, r)
        self.assertEqual(self.kalem(f.fatura_no), (D(900), D(-100)))
        with get_session() as s:
            self.assertEqual([(x.id, x.tutar) for x in s.scalars(select(FinansHareketi))], fin)

    def test_4_fiyat_iskonto_kdv(self):
        f = self.alis(satir(m=10, f=100))
        sat = self.satis(satir(m=4, f=200))
        self.ode(sat, 800, "THS-1")
        sat = S.getir(sat.id)
        once = self.hareketler(sat.fatura_no)
        r = form(sat)
        r[0].update(birim_fiyat=D(250), iskonto_orani=D(10), kdv_orani=D(20))
        self.duz(sat, r)
        self.assertEqual(self.hareketler(sat.fatura_no), once)
        self.assertEqual(self.kalem(sat.fatura_no), (D(1080), D(280)))
        with get_session() as s:
            self.assertEqual([k.tutar for k in s.scalars(select(CariKapatma))], [D(800)])
        r = form(f)
        r[0]["birim_fiyat"] = D(110)
        self.duz(f, r)
        self.assertEqual(S.getir(sat.id).satirlar[0].fifo_birim_maliyeti, D(110))
        self.assertEqual(self.hareketler(sat.fatura_no)[0][:3], once[0][:3])

    def test_5_tuketilmis_satir_degisikligi(self):
        f = self.alis(satir(m=10, f=100))
        sat = self.satis(satir(m=6, f=200))
        r = form(f)
        r[0]["miktar"] = D(8)
        f = self.duz(f, r)
        self.assertEqual(self.o.lot_toplam(), D(2))
        r = form(f)
        r[0]["miktar"] = D(4)
        with self.assertRaisesRegex(fds.DuzeltmeHatasi, "1. satır.*en az 6"):
            self.duz(f, r)
        with self.assertRaisesRegex(fds.DuzeltmeHatasi, "Depo"):
            self.duz(f, form(f), depo="DEPO 2")
        # Aynı depoda başka gerçek giriş varsa otomatik FIFO payı oraya aktarılır.
        self.alis(satir(m=10, f=120))
        f = self.duz(f, r)
        self.assertEqual(self.o.lot_toplam(), D(8))
        self.assertEqual(self.o.hareket_bakiye(), D(8))
        self.assertEqual(sum(h[2] for h in self.hareketler(sat.fatura_no)), D(6))
        r = form(f)
        r[0]["urun_kodu"] = "U002"
        f = self.duz(f, r)
        self.assertEqual(self.o.lot_toplam(), D(4))
        self.assertEqual(self.o.lot_toplam(kod="U002"), D(4))
        self.assertEqual(S.getir(sat.id).satirlar[0].fifo_birim_maliyeti, D(120))
        self.duz(f, form(f), depo="DEPO 2")
        self.assertEqual(self.o.lot_toplam("DEPO 2", "U002"), D(4))

    def test_6_irsaliye_kaynakli_satir(self):
        from database.alis_irsaliyesi_service import AlisIrsaliyesiService
        from database.models.alis_irsaliyesi import AlisIrsaliyesiSatiri

        AlisIrsaliyesiService.kaydet({"irsaliye_tarihi": G1, "cari_id": self.o.ted_id, "aciklama": None},
                                     [satir(m=10)])
        with get_session() as s:
            iid = s.scalar(select(AlisIrsaliyesiSatiri.id))
        f = self.alis(satir(m=6, irsaliye_satiri_id=iid))
        r = form(f)
        r[0]["miktar"] = D(8)
        g = self.duz(f, r + [satir("U002", 3)])
        self.assertEqual(self.o.lot_toplam(), D(10))
        self.assertEqual(self.o.hareket_sayisi("FATURA GİRİŞ"), 1)
        with get_session() as s:
            self.assertEqual(s.get(AlisIrsaliyesiSatiri, iid).faturalanan_miktar, D(8))
        r = form(g)
        r[0]["miktar"] = D(11)
        with self.assertRaisesRegex(fds.DuzeltmeHatasi, "irsaliye kalanını"):
            self.duz(g, r)

    def test_7_tekrar_ve_geri_alma(self):
        f = self.alis(satir())
        r = form(f) + [satir("U002", 2, satir_uid="x")]
        g = self.duz(f, r, _guncelleme_kimligi="istek-1")
        self.duz(f, r, _guncelleme_kimligi="istek-1")
        self.duz(f, r)
        h = self.duz(g, form(g))
        self.assertEqual(h.row_version, g.row_version)
        self.assertEqual(self.o.hareket_sayisi(), 2)
        with self.assertRaises(fds.DuzeltmeHatasi):
            self.duz(g, form(g) + [satir("U002", 1), satir("YOK", 1)])
        with patch.object(fds, "_muhasebe", side_effect=RuntimeError("kesinti")):
            with self.assertRaises(RuntimeError):
                self.duz(g, form(g) + [satir("U002", 1)])
        self.assertEqual(self.o.hareket_sayisi(), 2)
        self.assertEqual(self.kalem(f.fatura_no)[0], D(1200))

    def test_8_mobil_eszamanlilik_denetim(self):
        from mobil import ticari

        f = self.alis(satir(), onay=True)
        with get_session() as s:
            depo = s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO"))
            u1 = s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == "U001"))
        v = {"cari_id": f.cari_id, "depo_id": depo, "tarih": G1.isoformat(), "belge_id": f.id,
             "surum": ticari.belge_surumu(f), "silinen_satirlar": [], "onay_toplam": "1500",
             "satirlar": [{"id": f.satirlar[0].id, "stok_id": u1, "birim": "Adet", "miktar": "10"},
                          {"satir_uid": "m1", "stok_id": self.u2, "birim": "Adet", "miktar": "5",
                           "birim_fiyat": "100", "manuel_fiyat": True, "kdv_orani": "0"}]}
        ctx = {"servis_anahtari": "mobil-anahtar-0001", "kullanici": 1}
        sonuc = ticari.uygula(ticari.hazirla("alis_fatura", v, ctx), ctx)
        self.assertEqual(sonuc["tutar"], D(1500))
        self.assertTrue(sonuc["onaylandi"])
        with self.assertRaisesRegex(ValueError, "başka bir kullanıcı"):
            self.duz(f, form(f) + [satir("U002", 1)])
        k = fds.gecmis(fds.ALIS, f.id)
        self.assertEqual(len(k), 1)
        self.assertEqual((k[0]["once"]["toplam"], k[0]["sonra"]["toplam"]), ("1000.00", "1500.00"))
        self.assertEqual(k[0]["kullanici_id"], 1)

    def test_9_iade_ve_hizmet(self):
        from database.alis_iade_faturasi_service import AlisIadeFaturasiService as AI
        from database.models.hizmet import HizmetKarti
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService as SI

        with get_session() as s:
            hz = HizmetKarti(hizmet_kodu="HZ1", hizmet_adi="Nakliye", hizmet_turu="GIDER")
            s.add(hz)
            s.flush()
            hid = hz.id
        hizmet = satir("HZ1", 1, 50, hizmet_id=hid, hizmet_satiri=True)
        f = self.alis(satir(m=10), hizmet)
        f = self.duz(f, form(f) + [hizmet])
        self.assertEqual(f.tl_genel_toplam, D(1100))
        sat = self.satis(satir(m=5, f=200))
        sat = self.duz(sat, form(sat) + [hizmet])
        self.assertEqual(self.o.hareket_sayisi(), 2)

        v = {"iade_tarihi": G2, "cari_id": self.o.mus_id, "depo": "ANA DEPO", "kaynak_fatura_id": sat.id,
             "iade_odeme_tutari": D(0)}
        i = SI.kaydet(v, [satir(m=2, f=200, kaynak_fatura_satiri_id=sat.satirlar[0].id)])
        once = self.hareketler(i.iade_no)
        i = SI.kaydet({**v, "silinen_satirlar": [], "surum_imzasi": fds.surum_imzasi(i)},
                      form(i) + [satir("U002", 1, 50, fifo_birim_maliyeti=D(20))], i.id)
        self.assertEqual(self.hareketler(i.iade_no)[:1], once)
        with get_session() as s:
            self.assertEqual(s.scalar(select(CariIslem.alacak).where(CariIslem.belge_no == i.iade_no)), D(450))
        r = form(i)
        r[0]["miktar"] = D(1)
        i = SI.kaydet({**v, "silinen_satirlar": []}, r, i.id)
        self.assertEqual(self.o.lot_toplam(), D(6))
        with self.assertRaisesRegex(fds.DuzeltmeHatasi, "iade"):
            self.duz(sat, form(sat)[1:], silinen_satirlar=[sat.satirlar[0].id])

        v = {"iade_tarihi": G2, "cari_id": self.o.ted_id, "depo": "ANA DEPO", "kaynak_fatura_id": f.id}
        ai = AI.kaydet_ve_onayla(v, [satir(m=2, kaynak_fatura_satiri_id=f.satirlar[0].id)])
        once = self.hareketler(ai.iade_no)
        ai = AI.kaydet({**v, "row_version": ai.row_version, "silinen_satirlar": []},
                       form(ai) + [satir(m=1, kaynak_fatura_satiri_id=f.satirlar[0].id)], ai.id)
        self.assertEqual(self.hareketler(ai.iade_no)[:1], once)
        self.assertEqual(self.o.lot_toplam(), D(3))
        with get_session() as s:
            self.assertEqual(s.scalar(select(CariIslem.borc).where(CariIslem.belge_no == ai.iade_no)), D(300))


if __name__ == "__main__":
    unittest.main()
