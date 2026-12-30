"""Dövizli iade ve iadede cari değişikliği fark düzeltmesiyle uygulanır (izole veritabanı)."""
import unittest
from datetime import date
from decimal import Decimal as D
from unittest.mock import patch

from sqlalchemy import select

from database import fatura_duzeltme_service as fds
from database.alis_faturasi_service import AlisFaturasiService as A
from database.alis_iade_faturasi_service import AlisIadeFaturasiService as AI
from database.database import get_session
from database.models.cari import Cari, CariIslem
from database.models.finans import FinansHareketi, FinansHesabi
from database.models.stok import StokHareketi
from database.satis_iade_faturasi_service import SatisIadeFaturasiService as SI
from tests.stok_test_ortami import StokOrtami

G1, G2 = date(2026, 3, 1), date(2026, 3, 5)
USD = {"para_birimi": "USD", "kur": D(40), "kur_tarihi": G2}


def satir(kod="U001", m=2, f=400, **ek):
    return {"urun_kodu": kod, "urun_adi": kod, "miktar": D(m), "birim": "Adet", "birim_fiyat": D(f),
            "iskonto_orani": D(0), "kdv_orani": D(0), **ek}


def form(b):
    return [{"satir_id": s.id, "urun_kodu": s.urun_kodu, "miktar": s.miktar, "birim": s.birim,
             "birim_fiyat": s.birim_fiyat, "birim_fiyat_doviz": s.birim_fiyat_doviz, "tl_esas": True,
             "iskonto_orani": s.iskonto_orani, "kdv_orani": s.kdv_orani}
            for s in sorted(b.satirlar, key=lambda x: x.id)]


class IadeDuzeltmeTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("iadeduz")
        self.addCleanup(self.o.kapat)
        self.o.urun_ekle("U002", "İkinci")
        with get_session() as s:
            m = Cari(cari_kodu="M9", unvan="İkinci Müşteri", cari_turu="Müşteri", aktif=True)
            t = Cari(cari_kodu="T9", unvan="İkinci Tedarikçi", cari_turu="Tedarikçi", aktif=True)
            s.add_all([m, t, FinansHesabi(hesap_adi="TEST KASA", hesap_turu="KASA", aktif=True)])
            s.flush()
            self.m2, self.t2 = m.id, t.id

    def hareket(self, no):
        with get_session() as s:
            return [(h.id, h.lot_id, h.miktar) for h in s.scalars(
                select(StokHareketi).where(StokHareketi.belge_no == no).order_by(StokHareketi.id))]

    def cari(self, no):
        with get_session() as s:
            return [(c.cari_id, c.borc, c.alacak, c.doviz_alacak) for c in s.scalars(
                select(CariIslem).where(CariIslem.belge_no == no))]

    def bas(self, cari, **ek):
        return {"iade_tarihi": G2, "cari_id": cari, "depo": "ANA DEPO", "silinen_satirlar": [], **ek}

    def test_dovizli_satis_iadesi(self):
        v = self.bas(self.o.mus_id, **USD)
        i = SI.kaydet(v, [satir(tl_esas=True, fifo_birim_maliyeti=D(100))])
        once = self.hareket(i.iade_no)
        SI.kaydet(v, form(i), i.id)
        self.assertEqual(self.hareket(i.iade_no), once)
        i = SI.kaydet(v, form(i) + [satir("U002", 1, 200, tl_esas=True, fifo_birim_maliyeti=D(50))], i.id)
        self.assertEqual(self.hareket(i.iade_no)[:1], once)
        self.assertEqual((i.para_birimi, i.doviz_ara_toplam), ("USD", D(25)))
        self.assertEqual(self.cari(i.iade_no), [(self.o.mus_id, D(0), D(1000), D(25))])

    def test_satis_iadesi_cari_ve_satir_birlikte(self):
        i = SI.kaydet(self.bas(self.o.mus_id), [satir(fifo_birim_maliyeti=D(100))])
        once = self.hareket(i.iade_no)
        v = self.bas(self.m2, surum_imzasi=fds.surum_imzasi(i))
        i = SI.kaydet(v, form(i) + [satir("U002", 1, 200, fifo_birim_maliyeti=D(50))], i.id)
        self.assertEqual(self.hareket(i.iade_no)[:1], once)
        self.assertEqual(self.cari(i.iade_no), [(self.m2, D(0), D(1000), D(0))])

    def test_dovizli_alis_iadesi(self):
        f = A.kaydet({"fatura_tarihi": G1, "vade_tarihi": G1, "cari_id": self.o.ted_id, "depo": "ANA DEPO",
                      "odeme_tutari": D(0), "para_birimi": "USD", "kur": D(30), "kur_tarihi": G1},
                     [satir(m=20, f=0, birim_fiyat_doviz=D(10), kdv_orani=D(20))])
        if not A.getir(f.id).onaylandi:
            A.onayla(f.id)
        ks = A.getir(f.id).satirlar[0].id
        r = satir(f=0, birim_fiyat_doviz=D(10), kdv_orani=D(20), kaynak_fatura_satiri_id=ks)
        v = self.bas(self.o.ted_id, **USD)
        with patch.object(AI, "_firma_kdv_kur_yontemi", return_value="kaynak_kuru"):
            i = AI.kaydet_ve_onayla(v, [r])
        self.assertTrue(fds.iade_uygun(i, {}))
        once = self.hareket(i.iade_no)
        self.assertEqual(self.cari(i.iade_no)[0][1], D(920))  # 800 + 60×2
        i = AI.kaydet({**v, "row_version": i.row_version},
                      form(i) + [satir(m=1, f=400, tl_esas=True, kdv_orani=D(20), kaynak_fatura_satiri_id=ks)], i.id)
        self.assertEqual(self.hareket(i.iade_no)[:1], once)
        self.assertEqual((i.kdv_kur_yontemi, i.kdv_tl_toplam, i.doviz_ara_toplam), ("kaynak_kuru", D(180), D(30)))
        self.assertEqual(self.cari(i.iade_no)[0][1], D(1380))
        etkin = [k for k in AI.kur_farki_kayitlari(i.id) if k["durum"] not in ("IPTAL", "İPTAL", "iptal")]
        self.assertEqual(sum(k["doviz_tutar"] for k in etkin), D(30))

    def test_alis_iadesi_cari_ve_tahsilat(self):
        from database.acik_kalem_service import AcikKalemService

        self.o.alis(10, 100, G1)
        with get_session() as s:  # Alış borcu kapalı; iade açık alacak olarak kalır.
            s.add(CariIslem(cari_id=self.o.ted_id, tarih=G1, islem_turu="Ödeme", belge_no="ODM-1",
                            borc=D(1200), alacak=D(0)))
            AcikKalemService.alacak_etkisi(s, self.o.ted_id, D(1200), belge_no="ODM-1", tarih=G1,
                                           kaynak_tur="ODEME")
        i = AI.kaydet_ve_onayla(self.bas(self.o.ted_id, mahsup_modu="AVANS"), [satir(f=100)],
                                kaynaksiz_gerekce="test")
        tno = AI.iade_tahsilati(i.id, D(50), G2, "TEST KASA")
        i = AI.getir(i.id)
        once = self.hareket(i.iade_no)
        with get_session() as s:
            fin = [(h.id, h.tutar) for h in s.scalars(select(FinansHareketi))]
        i = AI.kaydet(self.bas(self.t2, row_version=i.row_version, iade_odeme_tutari=D(50)), form(i), i.id)
        self.assertEqual(i.cari_id, self.t2)
        self.assertEqual(self.hareket(i.iade_no), once)
        self.assertEqual([c[0] for c in self.cari(i.iade_no) + self.cari(tno)], [self.t2, self.t2])
        with get_session() as s:
            self.assertEqual([(h.id, h.tutar) for h in s.scalars(select(FinansHareketi))], fin)
