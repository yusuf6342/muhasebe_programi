"""Ana panel bekleyen satış siparişi — geçici test veritabanı."""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from decimal import Decimal

from tests.stok_test_ortami import StokOrtami

from database import giris_ozet_service as go
from database.bekleyen_satis_siparis_service import bekleyen_satis_siparis_ozeti
from database.database import get_session
from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
from database.models.satis_siparisi import SatisSiparisiSatiri
from database.satis_siparisi_service import SatisSiparisiService

D = Decimal


class BekleyenSatisSiparisTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("bekleyen_sip")
        go.onbellegi_temizle()

    def tearDown(self):
        self.o.kapat()
        go.onbellegi_temizle()

    def _siparis(self, *, tarih=None, onayla=True, miktar="2", fiyat="100", saat="10:00", ek=None, satirlar=None):
        tarih = tarih or date.today()
        veri = {
            "siparis_tarihi": tarih,
            "termin_tarihi": tarih + timedelta(days=7),
            "cari_id": self.o.mus_id,
            "siparis_saati": saat,
            "onayla": onayla,
        }
        if ek:
            veri.update(ek)
        satirlar = satirlar or [{
            "urun_kodu": "U001",
            "urun_adi": "Test Ürün",
            "miktar": D(str(miktar)),
            "birim": "Adet",
            "birim_satis_fiyati": D(str(fiyat)),
            "kdv_orani": D("20"),
        }]
        return SatisSiparisiService.kaydet(veri, satirlar, [])

    def test_acik_siparis_bir_kez_taslak_ve_iptal_yok(self):
        acik = self._siparis(saat="11:00")
        self._siparis(onayla=False, saat="12:00")
        iptal = self._siparis(saat="09:00")
        SatisSiparisiService.iptal_et(iptal.id, "test")
        ozet = bekleyen_satis_siparis_ozeti(date.today())
        self.assertEqual(ozet["adet"], 1)
        self.assertEqual(ozet["kayitlar"][0]["siparis_id"], acik.id)
        self.assertEqual(ozet["bekleyen_tutar"], D("240.00"))
        self.assertEqual(
            sum((k["bekleyen_tl"] for k in ozet["kayitlar"]), D("0")),
            ozet["bekleyen_tutar"],
        )

    def test_kismi_fatura_yalniz_kalan_ve_tamamlanan_cikar(self):
        sip = self._siparis(miktar="10", fiyat="100")
        satir_id = sip.satirlar[0].id
        with get_session() as s:
            satir = s.get(SatisSiparisiSatiri, satir_id)
            satir.faturalanan_miktar = D("4")
            satir.irsaliyelenen_miktar = D("4")
            s.commit()
        ozet = bekleyen_satis_siparis_ozeti(date.today())
        self.assertEqual(ozet["adet"], 1)
        self.assertEqual(ozet["kayitlar"][0]["bekleyen_tutar"], D("720.00"))
        self.assertEqual(ozet["kayitlar"][0]["siparis_toplam"], D("1200.00"))
        self.assertTrue(ozet["kayitlar"][0]["kismen"])
        with get_session() as s:
            satir = s.get(SatisSiparisiSatiri, satir_id)
            satir.faturalanan_miktar = D("10")
            satir.irsaliyelenen_miktar = D("0")
            s.commit()
        ozet = bekleyen_satis_siparis_ozeti(date.today())
        self.assertEqual(ozet["adet"], 0)
        self.assertEqual(ozet["bekleyen_tutar"], D("0.00"))

    def test_bagli_irsaliye_ve_fatura_iki_kez_dusmez(self):
        sip = self._siparis(miktar="10", fiyat="100")
        satir = sip.satirlar[0]
        with get_session() as s:
            irs = SatisIrsaliyesi(
                irsaliye_no="IRS-T1",
                irsaliye_tarihi=date.today(),
                cari_id=self.o.mus_id,
                siparis_id=sip.id,
                durum="SEVK EDİLDİ",
            )
            s.add(irs)
            s.flush()
            s.add(SatisIrsaliyesiSatiri(
                irsaliye_id=irs.id,
                siparis_satiri_id=satir.id,
                urun_kodu="U001",
                urun_adi="Test Ürün",
                miktar=D("4"),
                birim="Adet",
                birim_fiyat=D("100"),
                kdv_orani=D("20"),
            ))
            fat = SatisFaturasi(
                fatura_no="SF-T1",
                fatura_tarihi=date.today(),
                vade_tarihi=date.today(),
                cari_id=self.o.mus_id,
                siparis_id=sip.id,
                irsaliye_id=irs.id,
                durum="TASLAK",
            )
            s.add(fat)
            s.flush()
            s.add(SatisFaturasiSatiri(
                fatura_id=fat.id,
                siparis_satiri_id=satir.id,
                urun_kodu="U001",
                urun_adi="Test Ürün",
                miktar=D("4"),
                birim="Adet",
                birim_fiyat=D("100"),
                kdv_orani=D("20"),
            ))
            db_satir = s.get(SatisSiparisiSatiri, satir.id)
            db_satir.irsaliyelenen_miktar = D("4")
            db_satir.faturalanan_miktar = D("4")
            s.commit()
        ozet = bekleyen_satis_siparis_ozeti(date.today())
        self.assertEqual(ozet["kayitlar"][0]["kalan_miktar"], D("6"))
        self.assertEqual(ozet["bekleyen_tutar"], D("720.00"))

        gecmis = date.today() - timedelta(days=1)
        with get_session() as s:
            db_satir = s.get(SatisSiparisiSatiri, satir.id)
            # Bugünkü sayaç geçmiş rapora uygulanmaz; belge tarihi bugün.
            db_satir.faturalanan_miktar = D("4")
            s.commit()
        eski = bekleyen_satis_siparis_ozeti(gecmis, bugun=date.today())
        # Sipariş bugün tarihli; geçmiş rapor tarihinden sonra olduğu için kapsam dışı.
        self.assertEqual(eski["adet"], 0)

    def test_eski_acik_siparis_kalir_ve_yeni_ustte(self):
        eski = self._siparis(tarih=date.today() - timedelta(days=40), saat="08:00")
        yeni = self._siparis(tarih=date.today(), saat="15:30")
        ayni = self._siparis(tarih=date.today(), saat="09:10")
        gelecek_degil = self._siparis(tarih=date.today(), saat="16:00")
        ozet = bekleyen_satis_siparis_ozeti(date.today())
        idler = [k["siparis_id"] for k in ozet["kayitlar"]]
        self.assertIn(eski.id, idler)
        self.assertEqual(idler[0], gelecek_degil.id)
        self.assertEqual(idler[1], yeni.id)
        self.assertEqual(idler[2], ayni.id)
        dun = bekleyen_satis_siparis_ozeti(date.today() - timedelta(days=1), bugun=date.today())
        self.assertEqual([k["siparis_id"] for k in dun["kayitlar"]], [eski.id])

    def test_siparis_satis_toplamini_artirmaz(self):
        once = go.hesapla(date.today(), dahil={"satis", "tahsilat", "urun_grup", "bekleyen_siparis"})
        self._siparis(miktar="3", fiyat="200")
        sonra = go.hesapla(date.today(), dahil={"satis", "tahsilat", "urun_grup", "bekleyen_siparis"})
        self.assertEqual(once["satis"]["satirlar"]["bugun"]["net"], sonra["satis"]["satirlar"]["bugun"]["net"])
        self.assertEqual(once["satis"]["satirlar"]["ay"]["net"], sonra["satis"]["satirlar"]["ay"]["net"])
        self.assertEqual(once["tahsilat"]["toplam"]["bugun"]["tutar"], sonra["tahsilat"]["toplam"]["bugun"]["tutar"])
        self.assertEqual(sonra["bekleyen_siparis"]["adet"], 1)
        self.assertGreater(sonra["bekleyen_siparis"]["bekleyen_tutar"], D("0"))

    def test_doviz_kur_ile_tl_ve_belge_indirimi_tutar_payi(self):
        sip = self._siparis(
            miktar="1",
            fiyat="10",
            ek={"para_birimi": "USD", "kur": D("30"), "genel_toplam": D("24.00")},
            satirlar=[
                {"urun_kodu": "U001", "urun_adi": "Ucuz", "miktar": D("1"), "birim": "Adet",
                 "birim_satis_fiyati": D("10"), "kdv_orani": D("0")},
                {"urun_kodu": "U001", "urun_adi": "Pahalı", "miktar": D("1"), "birim": "Adet",
                 "birim_satis_fiyati": D("30"), "kdv_orani": D("0")},
            ],
        )
        with get_session() as s:
            from database.models.satis_siparisi import SatisSiparisi

            satirlar = list(s.get(SatisSiparisi, sip.id).satirlar)
            satirlar.sort(key=lambda x: x.id)
            satirlar[0].faturalanan_miktar = D("1")
            s.commit()
        ozet = bekleyen_satis_siparis_ozeti(date.today())
        kayit = ozet["kayitlar"][0]
        # Satır toplamı 40, belge 24; kalan pahalı satır 30 → 18. Miktar oranı 20 üretirdi.
        self.assertEqual(kayit["bekleyen_tutar"], D("18.00"))
        self.assertEqual(kayit["bekleyen_tl"], D("540.00"))
        self.assertEqual(ozet["bekleyen_tutar"], D("540.00"))
        self.assertEqual(kayit["para_birimi"], "USD")
