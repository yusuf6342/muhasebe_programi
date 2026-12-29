"""Kasa evrakları ve işlem saati. Yalnız geçici test veritabanı."""
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import delete, select

from database import finans_zaman_service as zaman
from database import kasa_evrak_service as ks
from database.alis_faturasi_service import AlisFaturasiService
from database.cari_service import CariService
from database.database import get_session
from database.finans_service import FinansService
from database.islem_saati import bugun_istanbul
from database.models.alis_faturasi import AlisFaturasi
from database.models.cari import CariIslem, SatisHareketi
from database.models.finans import FinansHareketi, FinansHesabi
from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiTahsilati
from database.satis_faturasi_service import SatisFaturasiService
from tests import test_uzlasma_net_cari as _uz

D = Decimal


class KasaEvraklariTest(unittest.TestCase):
    def setUp(self):
        _uz._kurulum(self)
        self.bugun = bugun_istanbul()
        self.dun = self.bugun - timedelta(days=1)
        with get_session() as s:
            k = FinansHesabi(hesap_adi="TEST KASA 2", hesap_turu="KASA", acilis_bakiyesi=D("0"))
            s.add(k)
            s.flush()
            self.kasa2 = k.id
            self.banka = s.scalar(select(FinansHesabi.id).where(FinansHesabi.hesap_adi == self.mevduat_adi))

    def tearDown(self):
        _uz._sokum(self)

    def ids(self, no):
        with get_session() as s:
            return list(s.scalars(select(FinansHareketi.id).where(
                FinansHareketi.belge_no == no).order_by(FinansHareketi.id)))

    def bak(self, hid):
        with get_session() as s:
            return ks._bakiyeler(s, [hid])[hid][0]

    def ekle(self, no, tur="KASA GİRİŞ", tutar="100", tarih=None):
        with get_session() as s:
            FinansService.hareket_ekle(s, no, tarih or self.bugun, D(tutar), tur, "TEST KASA", "test")
        return self.ids(no)[-1]

    def test_virman_guncelle_sil_ve_saat(self):
        no = FinansService.kasalar_arasi_virman(self.kasa_id, self.kasa2, self.bugun, D("6000"), "Açıklama")
        a, b = self.ids(no)
        da, db = ks.getir(a), ks.getir(b)
        self.assertEqual(da["tur"], "transfer")
        self.assertEqual(da["kaynak_id"], db["kaynak_id"])
        self.assertTrue(da["zaman"]["islem_saati"])
        self.assertEqual(da["zaman"]["islem_saati"], db["zaman"]["islem_saati"])
        self.assertFalse(ks.guncelle(da, {})["degisti"])
        self.assertEqual(ks.getir(a)["surum"], da["surum"])
        ks.guncelle(db, {"tutar": "6.500,00"})
        self.assertEqual(self.ids(no), [a, b])
        self.assertEqual(self.bak(self.kasa_id), D("43500"))
        self.assertEqual(self.bak(self.kasa2), D("6500"))
        sonra = ks.getir(a)
        self.assertEqual(sonra["zaman"]["islem_saati"], da["zaman"]["islem_saati"])
        self.assertIsNotNone(sonra["zaman"]["guncelleme_zamani"])
        with self.assertRaises(ValueError):
            ks.sil(da)
        with patch("database.kasa_evrak_service._muhasebe", side_effect=ValueError("orta hata")):
            with self.assertRaises(ValueError):
                ks.sil(sonra)
        self.assertEqual(self.ids(no), [a, b])
        ks.sil(sonra)
        self.assertEqual(self.ids(no), [])
        self.assertEqual(self.bak(self.kasa_id), D("50000"))
        self.assertEqual(self.bak(self.kasa2), D("0"))
        with self.assertRaises(ValueError):
            ks.sil(sonra)

    def test_kasa_banka_iki_yon(self):
        for no in (
            FinansService.kasadan_bankaya_yatan(self.kasa_id, self.banka, self.bugun, D("300")),
            FinansService.bankadan_nakit_cekilen(self.banka, self.kasa_id, self.bugun, D("200")),
        ):
            with self.subTest(no=no):
                if isinstance(no, dict):
                    no = no["belge_no"]
                ids = self.ids(no)
                self.assertEqual(len(ids), 2)
                d = ks.getir(ids[1])
                self.assertEqual(d["tur"], "transfer")
                ks.guncelle(d, {"tutar": D("150"), "tarih": self.dun})
                self.assertEqual({b["tarih"] for b in ks.getir(ids[0])["bacaklar"]}, {self.dun})
                ks.sil(ks.getir(ids[0]))
                self.assertEqual(self.ids(no), [])
        self.assertEqual(self.bak(self.kasa_id), D("50000"))
        self.assertEqual(self.bak(self.banka), D("10000"))

    def test_aktarim_bozuk_ve_firma(self):
        a = self.ekle("EVB-KS-1", "TAHSİLAT MAKBUZU")
        b = self.ekle("TMK-YOK", "TAHSİLAT MAKBUZU")
        da = ks.getir(a)
        self.assertEqual(da["tur"], "aktarim")
        self.assertIsNone(da["zaman"]["islem_saati"])
        self.assertIsNotNone(da["zaman"]["kayit_zamani"])
        self.assertEqual(ks.getir(b)["tur"], "eksik")
        with self.assertRaises(ValueError):
            ks.sil(ks.getir(b))
        with self.assertRaises(ValueError):
            ks.guncelle(dict(da, firma="baska"), {"tutar": "50"})
        ks.guncelle(da, {"tutar": "50"})
        self.assertEqual(ks.getir(a)["secili"]["tutar"], D("50"))
        ks.sil(ks.getir(a))
        self.assertEqual(self.ids("EVB-KS-1"), [])
        self.assertEqual(self.ids("TMK-YOK"), [b])

    def test_saat_eski_gece_yarisi_geri_tarih(self):
        eski = self.ekle("ESKI-1")
        with get_session() as s:
            s.execute(delete(zaman.FinansHareketZamani).where(zaman.FinansHareketZamani.finans_hareket_id == eski))
        gece = datetime.combine(self.bugun, datetime.min.time())
        with patch("database.finans_zaman_service.simdi", return_value=gece):
            yeni = self.ekle("YENI-1")
        geri = self.ekle("GERI-1", tarih=self.dun)
        for _ in range(2):
            zaman.FinansHareketZamani.__table__.create(self.eng, checkfirst=True)
        self.assertIsNone(ks.getir(eski)["zaman"]["islem_saati"])
        self.assertEqual(ks.getir(yeni)["zaman"]["islem_saati"], "00:00:00")
        self.assertIsNone(ks.getir(geri)["zaman"]["islem_saati"])
        ks.guncelle(ks.getir(eski), {"aciklama": "değişti"})
        self.assertIsNone(ks.getir(eski)["zaman"]["islem_saati"])

    def satis(self, tahsilatlar):
        satir = [{"urun_kodu": "U001", "urun_adi": "Masa", "miktar": D("1"), "birim": "Adet",
                  "birim_fiyat": D("1000"), "iskonto_orani": D("0"), "kdv_orani": D("0")}]
        f = SatisFaturasiService.kaydet(
            {"fatura_tarihi": self.dun, "vade_tarihi": self.dun, "cari_id": self.musteri_id,
             "depo": "ANA DEPO", "sales_person_id": 1},
            satir, tahsilat_verileri=tahsilatlar)
        SatisFaturasiService.onayla(f.id, eksi_izin=True)
        return SatisFaturasiService.getir(f.id)

    def acik(self, no):
        with get_session() as s:
            return D(str(s.scalar(select(SatisHareketi.kalan_acik_tutar).where(SatisHareketi.belge_no == no))))

    def test_satis_iki_tahsilattan_biri(self):
        f = self.satis([
            {"tahsilat_tarihi": self.bugun, "tutar": D("400"), "odeme_sekli": "NAKİT / KASA", "hesap": "TEST KASA"},
            {"tahsilat_tarihi": self.bugun, "tutar": D("600"), "odeme_sekli": "NAKİT / KASA", "hesap": "TEST KASA"},
        ])
        a, b = self.ids(f.fatura_no)
        d = ks.getir(a)
        self.assertEqual(d["tur"], "fatura", d["hata"])
        ks.guncelle(d, {"tutar": "300", "tarih": self.dun})
        self.assertEqual(self.acik(f.fatura_no), D("100"))
        ks.sil(ks.getir(a))
        self.assertEqual(self.ids(f.fatura_no), [b])
        self.assertEqual(self.acik(f.fatura_no), D("400"))
        with get_session() as s:
            self.assertEqual(s.get(SatisFaturasi, f.id).tahsilat_tutari, D("600"))
            self.assertEqual(len(list(s.scalars(select(SatisFaturasiTahsilati).where(
                SatisFaturasiTahsilati.fatura_id == f.id)))), 1)
        self.assertEqual(self.bak(self.kasa_id), D("50600"))
        ks.sil(ks.getir(b))
        self.assertEqual(self.acik(f.fatura_no), D("1000"))
        self.assertEqual(self.ids(f.fatura_no), [])

    def test_alis_odemesi(self):
        f = AlisFaturasiService.kaydet(
            {"fatura_tarihi": self.dun, "vade_tarihi": self.dun, "cari_id": self.tedarikci_id,
             "depo": "ANA DEPO", "odeme_tutari": D("500"), "odeme_sekli": "KASA ÖDEME",
             "odeme_hesabi": "TEST KASA"},
            [{"urun_kodu": "U001", "urun_adi": "Masa", "miktar": D("1"), "birim": "Adet",
              "birim_fiyat": D("1000"), "iskonto_orani": D("0"), "kdv_orani": D("0")}])
        with get_session() as s:
            fat = s.get(AlisFaturasi, f.id)
            onayli = fat.onaylandi
        if not onayli:
            AlisFaturasiService.onayla(f.id)
        (a,) = self.ids(f.fatura_no)
        d = ks.getir(a)
        self.assertEqual(d["tur"], "fatura", d["hata"])
        ks.guncelle(d, {"tutar": "300"})
        self.assertEqual(self.acik(f.fatura_no), D("-700"))
        ks.sil(ks.getir(a))
        self.assertEqual(self.acik(f.fatura_no), D("-1000"))
        self.assertEqual(self.ids(f.fatura_no), [])
        with get_session() as s:
            self.assertEqual(s.get(AlisFaturasi, f.id).odeme_tutari, D("0"))
            self.assertIsNone(s.scalar(select(CariIslem.id).where(CariIslem.belge_no == f"FZO-{f.fatura_no}")))

    def test_cari_tahsilat_ve_odeme(self):
        f = self.satis([])
        c = CariService.tahsilat_yap(self.musteri_id, self.bugun, D("200"), "NAKİT / KASA", "TEST KASA")
        (a,) = self.ids(c.belge_no)
        d = ks.getir(a)
        self.assertEqual(d["tur"], "cari", d["hata"])
        ks.guncelle(d, {"tutar": "150", "tarih": self.dun})
        self.assertEqual(ks.getir(a)["secili"]["tutar"], D("150"))
        ks.sil(ks.getir(a))
        self.assertEqual(self.ids(c.belge_no), [])
        self.assertEqual(self.acik(f.fatura_no), D("1000"))

        o = CariService.odeme_yap(self.tedarikci_id, self.bugun, D("200"), "KASA ÖDEME", "TEST KASA")
        (b,) = self.ids(o.belge_no)
        ks.guncelle(ks.getir(b), {"tutar": "250"})
        self.assertEqual(ks.getir(b)["secili"]["tutar"], D("250"))
        ks.sil(ks.getir(b))
        self.assertEqual(self.ids(o.belge_no), [])

    def test_gider_ve_makbuz(self):
        from database.gider_kart_odeme_service import gider_fisi_kalici_sil
        from database.models.hizmet import HizmetKarti

        with get_session() as s:
            h = HizmetKarti(hizmet_kodu="G001", hizmet_adi="Yakıt", hizmet_turu="GIDER", aktif=True)
            s.add(h)
            s.flush()
            hid = h.id
        veri = {"tarih": self.bugun, "tutar": D("200"), "hizmet_id": hid, "finans_hesap_id": self.kasa_id}
        g = FinansService.gider_fisi_kaydet(veri)
        (a,) = self.ids(g.belge_no)
        d = ks.getir(a)
        self.assertEqual(d["tur"], "gider")
        self.assertTrue(d["zaman"]["islem_saati"])
        FinansService.gider_fisi_guncelle(g.id, dict(veri, tutar=D("150")))
        (a2,) = self.ids(g.belge_no)
        self.assertEqual(ks.getir(a2)["zaman"]["islem_saati"], d["zaman"]["islem_saati"])
        self.assertEqual(self.bak(self.kasa_id), D("49850"))
        gider_fisi_kalici_sil(g.id, "test")
        self.assertEqual(self.bak(self.kasa_id), D("50000"))

        m = FinansService.kasa_tahsilat_makbuzu_kaydet({
            "tarih": self.bugun, "cari_id": self.musteri_id, "makbuz_no_otomatik": True,
            "satirlar": [{"odeme_sekli": "NAKİT / KASA", "finans_hesap_id": self.kasa_id, "tutar": "100"}],
        })
        (b,) = self.ids(m.belge_no)
        dm = ks.getir(b)
        self.assertEqual(dm["tur"], "makbuz")
        self.assertTrue(dm["zaman"]["islem_saati"])

    def test_ortak_form_duzenle_vazgec(self):
        import tkinter as tk
        from kasa_evrak_ui import KasaEvrakDialog

        no = FinansService.kasalar_arasi_virman(self.kasa_id, self.kasa2, self.bugun, D("100"))
        a, b = self.ids(no)
        try:
            root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(str(e))
        root.withdraw()
        try:
            for hid in (a, self.ekle("EVB-KS-9", "ÖDEME MAKBUZU"), self.ekle("GDF-YOK", "GİDER FİŞİ")):
                d = ks.getir(hid)
                dlg = KasaEvrakDialog(root, d)
                dlg.withdraw()
                dlg.update_idletasks()
                if d["tur"] == "eksik":
                    dlg.duzenle()
                    self.assertFalse(dlg.duzenleniyor)
                else:
                    self.assertEqual(str(dlg.alanlar["tutar"][1]["state"]), "disabled")
                    dlg.duzenle()
                    dlg.alanlar["tutar"][0].set("80,00")
                    dlg.vazgec()
                    self.assertEqual(ks.getir(hid)["surum"], d["surum"])
                    dlg.duzenle()
                    dlg.alanlar["tutar"][0].set("80,00")
                    with patch("kasa_evrak_ui.messagebox.showerror") as err:
                        dlg.kaydet()
                        err.assert_not_called()
                    self.assertEqual(ks.getir(hid)["secili"]["tutar"], D("80"))
                dlg.destroy_dialog()
        finally:
            root.destroy()


from tests import test_satis_iade_odeme_kaynagi as _iade


class KasaIadeTest(_iade.OdemeKaynagiOrtami):
    def hareket(self, no):
        with get_session() as s:
            return s.scalar(select(FinansHareketi.id).where(
                FinansHareketi.belge_no == no,
                FinansHareketi.hareket_turu.in_(("SATIŞ İADE ÖDEMESİ", "ALIŞ İADE TAHSİLATI"))))

    def test_ayri_para_iadesi(self):
        from database.models.satis_iade_faturasi import SatisIadeFaturasi

        f = self.satis()
        self.makbuz(f, (_iade.NAKIT, "500"))
        i = self.iade((f, 1))
        r = self.ode(i, self.oneriler(_iade.iade_odeme_plani(i.id)))
        hid = self.hareket(r[0]["belge_no"])
        d = ks.getir(hid)
        self.assertEqual(d["tur"], "iade", d["hata"])
        ks.guncelle(d, {"tutar": "60"})
        self.assertEqual(self.net(), D("960"))
        ks.sil(ks.getir(hid))
        self.assertEqual(self.net(), D("900"))
        with get_session() as s:
            x = s.get(SatisIadeFaturasi, i.id)
            self.assertEqual(x.iade_odeme_tutari, D("0"))
            self.assertNotEqual(x.durum, "İPTAL")
        self.assertTrue(self.ode(i, self.oneriler(_iade.iade_odeme_plani(i.id))))

    def test_eski_tek_satirli_para_iadesi(self):
        f = self.satis()
        self.makbuz(f, (_iade.NAKIT, "500"))
        i = self.iade((f, 1), iade_odeme_tutari=D("100"), iade_odeme_sekli=_iade.NAKIT,
                      iade_odeme_hesabi="TEST KASA")
        hid = self.hareket(i.iade_no)
        self.assertIsNotNone(hid)
        ks.guncelle(ks.getir(hid), {"tutar": "70"})
        self.assertEqual(ks.getir(hid)["secili"]["tutar"], D("70"))
        ks.sil(ks.getir(hid))
        self.assertIsNone(self.hareket(i.iade_no))


if __name__ == "__main__":
    unittest.main()
