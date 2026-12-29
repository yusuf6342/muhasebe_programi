"""Fatura carisi değişince bağlı mali etkilerin birlikte taşınması. Yalnız geçici test DB."""
from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select

from database.alis_faturasi_service import AlisFaturasiService
from database.database import get_session
from database.finans_service import FinansService
from database.models.alis_faturasi import AlisFaturasi
from database.models.cari import Cari, CariIslem, CariKapatma, SatisHareketi
from database.models.finans import FinansHareketi, KasaMakbuzu
from database.models.satis_faturasi import SatisFaturasi
from database.satis_faturasi_service import SatisFaturasiService
from tests import test_uzlasma_net_cari as _uz

D = Decimal
T = date(2026, 9, 10)


class FaturaCariTasimaTest(unittest.TestCase):
    def setUp(self):
        _uz._kurulum(self)
        with get_session() as s:
            a = Cari(cari_kodu="TA", unvan="ÖRNEK CARİ A", cari_turu="Tedarikçi")
            b = Cari(cari_kodu="TB", unvan="ÖRNEK CARİ B", cari_turu="Tedarikçi")
            m = Cari(cari_kodu="MB", unvan="ÖRNEK MÜŞTERİ B", cari_turu="Müşteri")
            s.add_all([a, b, m])
            s.flush()
            self.a, self.b, self.mb = a.id, b.id, m.id

    def tearDown(self):
        _uz._sokum(self)

    def satir(self, fiyat="1250"):
        return [{"urun_kodu": "U001", "urun_adi": "Masa", "miktar": D("1"), "birim": "Adet",
                 "barkod": None, "birim_fiyat": D(fiyat), "iskonto_orani": D("0"), "kdv_orani": D("0")}]

    def alis_veri(self, cari, odeme="1250", sekil="KASA ÖDEME", hesap="TEST KASA", **ek):
        v = {"fatura_tarihi": T, "vade_tarihi": T, "cari_id": cari, "depo": "ANA DEPO",
             "odeme_tutari": D(odeme), "odeme_sekli": sekil if D(odeme) else None,
             "odeme_hesabi": hesap if D(odeme) else None}
        v.update(ek)
        return v

    def alis(self, odeme="1250", **kw):
        return AlisFaturasiService.kaydet(self.alis_veri(self.a, odeme, **kw), self.satir())

    def durum(self, nolar):
        with get_session() as s:
            sh = [(h.id, h.cari_id, h.belge_no, D(str(h.satis_tutari)), D(str(h.kalan_acik_tutar)))
                  for h in s.scalars(select(SatisHareketi).where(SatisHareketi.belge_no.in_(nolar))
                                     .order_by(SatisHareketi.id))]
            ci = [(c.id, c.cari_id, c.belge_no, D(str(c.borc or 0)), D(str(c.alacak or 0)))
                  for c in s.scalars(select(CariIslem).where(CariIslem.belge_no.in_(nolar))
                                     .order_by(CariIslem.id))]
            kap = [(k.id, k.cari_id, k.kaynak_belge_no, k.hedef_belge_no, D(str(k.tutar)))
                   for k in s.scalars(select(CariKapatma).where(
                       CariKapatma.iptal.is_(False),
                       (CariKapatma.kaynak_belge_no.in_(nolar)) | (CariKapatma.hedef_belge_no.in_(nolar)))
                       .order_by(CariKapatma.id))]
            return sh, ci, kap

    def finans(self):
        with get_session() as s:
            return [(f.id, f.hesap_id, f.belge_no, D(str(f.tutar)), f.hareket_turu, f.tarih)
                    for f in s.scalars(select(FinansHareketi).order_by(FinansHareketi.id))]

    def assert_hepsi(self, nolar, cari):
        for grup in self.durum(nolar):
            for r in grup:
                self.assertEqual(r[1], cari, (r, self.durum(nolar)))

    def test_pesin_alis_aba_ve_tekrar_kayit(self):
        f = self.alis()
        diger = self.alis(odeme="0")
        nolar = [f.fatura_no, f"FZO-{f.fatura_no}"]
        once = self.durum(nolar)
        diger_once = self.durum([diger.fatura_no])
        fin = self.finans()
        self.assertEqual([(r[1], r[3], r[4]) for r in once[0]], [(self.a, D("-1250"), D("0"))])
        self.assertEqual([(r[1], r[3]) for r in once[1]], [(self.a, D("1250"))])

        AlisFaturasiService.kaydet(self.alis_veri(self.b), self.satir(), fatura_id=f.id)
        self.assert_hepsi(nolar, self.b)
        sonra = self.durum(nolar)
        self.assertEqual(len(sonra[0]), 1)
        self.assertEqual(len(sonra[1]), 1)
        self.assertEqual(sonra[0][0][3:], (D("-1250"), D("0")))
        self.assertEqual(len(sonra[2]), 1)
        self.assertEqual(self.finans(), fin)
        self.assertEqual(self.durum([diger.fatura_no]), diger_once)

        def mali(d):
            return tuple([r[1:] for r in grup] for grup in d)

        AlisFaturasiService.kaydet(self.alis_veri(self.b), self.satir(), fatura_id=f.id)
        self.assertEqual(mali(self.durum(nolar)), mali(sonra))

        AlisFaturasiService.kaydet(self.alis_veri(self.a), self.satir(), fatura_id=f.id)
        self.assertEqual(mali(self.durum(nolar)), mali(once))
        self.assertEqual([r[1:] for r in self.finans()], [r[1:] for r in fin])

    def test_kismi_ve_farkli_odeme_yontemleri(self):
        for odeme, sekil, hesap in (
            ("500", "KASA ÖDEME", "TEST KASA"),
            ("1250", "GÖNDERİLEN HAVALE", self.mevduat_adi),
            ("0", "KASA ÖDEME", "TEST KASA"),
        ):
            with self.subTest(odeme=odeme, sekil=sekil):
                f = self.alis(odeme=odeme, sekil=sekil, hesap=hesap)
                nolar = [f.fatura_no, f"FZO-{f.fatura_no}"]
                fin = self.finans()
                AlisFaturasiService.kaydet(
                    self.alis_veri(self.b, odeme, sekil, hesap), self.satir(), fatura_id=f.id)
                self.assert_hepsi(nolar, self.b)
                sh = self.durum(nolar)[0]
                self.assertEqual(sh[0][4], -(D("1250") - D(odeme)))
                self.assertEqual(self.finans(), fin)

    def test_hata_ve_eszamanli_duzenleme(self):
        f = self.alis()
        nolar = [f.fatura_no, f"FZO-{f.fatura_no}"]
        once, fin = self.durum(nolar), self.finans()
        with patch("database.fatura_cari_tasima_service.dogrula", side_effect=ValueError("test hatası")):
            with self.assertRaises(ValueError):
                AlisFaturasiService.kaydet(self.alis_veri(self.b), self.satir(), fatura_id=f.id)
        self.assertEqual(self.durum(nolar), once)
        self.assertEqual(self.finans(), fin)
        with get_session() as s:
            kayit = s.get(AlisFaturasi, f.id)
            self.assertEqual(kayit.cari_id, self.a)
            surum = kayit.row_version

        AlisFaturasiService.kaydet(
            self.alis_veri(self.b, row_version=surum), self.satir(), fatura_id=f.id)
        with self.assertRaises(ValueError):
            AlisFaturasiService.kaydet(
                self.alis_veri(self.a, row_version=surum), self.satir(), fatura_id=f.id)
        self.assert_hepsi(nolar, self.b)

    def odeme_makbuzu(self, cari, tutar, **ek):
        v = {"tarih": T, "cari_id": cari, "makbuz_no_otomatik": True,
             "satirlar": [{"odeme_sekli": "NAKİT / KASA", "finans_hesap_id": self.kasa_id, "tutar": str(tutar)}]}
        v.update(ek)
        return FinansService.kasa_odeme_makbuzu_kaydet(v)

    def test_bagimsiz_ve_paylastirilmis_makbuz(self):
        f1 = self.alis(odeme="0")
        f2 = self.alis(odeme="0")
        mk = self.odeme_makbuzu(self.a, "2000")
        with get_session() as s:
            kap = list(s.scalars(select(CariKapatma).where(
                CariKapatma.kaynak_belge_no == mk.belge_no, CariKapatma.iptal.is_(False))))
            dagilim = {k.hedef_belge_no: D(str(k.tutar)) for k in kap}
        self.assertIn(f1.fatura_no, dagilim, dagilim)
        self.assertIn(f2.fatura_no, dagilim, dagilim)
        fin = self.finans()
        AlisFaturasiService.kaydet(self.alis_veri(self.b, "0"), self.satir(), fatura_id=f2.id)
        with get_session() as s:
            ci = list(s.scalars(select(CariIslem).where(CariIslem.belge_no == mk.belge_no)))
            pay = {c.cari_id: D(str(c.borc or 0)) for c in ci}
            self.assertEqual(pay.get(self.b), dagilim[f2.fatura_no])
            self.assertEqual(sum(pay.values(), D("0")), D("2000"))
            self.assertEqual(pay.get(self.a), D("2000") - dagilim[f2.fatura_no])
        self.assert_hepsi([f2.fatura_no], self.b)
        self.assertEqual(self.finans(), fin)

        AlisFaturasiService.kaydet(self.alis_veri(self.a, "0"), self.satir(), fatura_id=f2.id)
        with get_session() as s:
            ci = list(s.scalars(select(CariIslem).where(CariIslem.belge_no == mk.belge_no)))
            self.assertEqual([(c.cari_id, D(str(c.borc or 0))) for c in ci], [(self.a, D("2000"))])
        self.assertEqual(self.finans(), fin)

    def test_tek_faturayi_kapatan_makbuz(self):
        f = self.alis(odeme="0")
        mk = self.odeme_makbuzu(self.a, "1250")
        fin = self.finans()
        AlisFaturasiService.kaydet(self.alis_veri(self.b, "0"), self.satir(), fatura_id=f.id)
        self.assert_hepsi([f.fatura_no, mk.belge_no], self.b)
        with get_session() as s:
            self.assertEqual(s.get(KasaMakbuzu, mk.id).cari_id, self.b)
        self.assertEqual(self.finans(), fin)

    def satis_veri(self, cari, **ek):
        v = {"fatura_tarihi": T, "vade_tarihi": T, "cari_id": cari, "depo": "ANA DEPO",
             "sales_person_id": 1}
        v.update(ek)
        return v

    def test_satis_pesin_onay_kaldir_tasi(self):
        tah = [{"tahsilat_tarihi": T, "tutar": D("1250"), "odeme_sekli": "NAKİT / KASA",
                "hesap": "TEST KASA"}]
        f = SatisFaturasiService.kaydet(self.satis_veri(self.musteri_id), self.satir(), tahsilat_verileri=tah)
        SatisFaturasiService.onayla(f.id, eksi_izin=True)
        fin = self.finans()
        SatisFaturasiService.onay_kaldir(f.id)
        AlisYok = None
        SatisFaturasiService.kaydet(self.satis_veri(self.mb), self.satir(), fatura_id=f.id,
                                    tahsilat_verileri=tah)
        SatisFaturasiService.onayla(f.id, eksi_izin=True)
        sh, ci, kap = self.durum([f.fatura_no])
        self.assertEqual([(r[1], r[3], r[4]) for r in sh], [(self.mb, D("1250"), D("0"))])
        yeni_fin = self.finans()
        self.assertEqual(sum((x[3] for x in yeni_fin), D(0)), sum((x[3] for x in fin), D(0)))

    def test_satis_makbuz_tahsilati_tasinir(self):
        f = SatisFaturasiService.kaydet(self.satis_veri(self.musteri_id), self.satir())
        SatisFaturasiService.onayla(f.id, eksi_izin=True)
        mk = _uz._makbuz(self, f.id, "1250")
        fin = self.finans()
        SatisFaturasiService.onay_kaldir(f.id)
        SatisFaturasiService.kaydet(self.satis_veri(self.mb), self.satir(), fatura_id=f.id)
        SatisFaturasiService.onayla(f.id, eksi_izin=True)
        sh, ci, kap = self.durum([f.fatura_no, mk.belge_no])
        fatura_sh = [r for r in sh if r[2] == f.fatura_no]
        self.assertEqual([(r[1], r[3], r[4]) for r in fatura_sh], [(self.mb, D("1250"), D("0"))],
                         (sh, ci, kap))
        self.assert_hepsi([f.fatura_no, mk.belge_no], self.mb)
        self.assertEqual(self.finans(), fin)

    def test_dovizli_alis(self):
        v = self.alis_veri(self.a, "0", para_birimi="USD", kur=D("40"), kur_tarihi=T)
        satir = self.satir("25")
        satir[0]["birim_fiyat_doviz"] = D("25")
        f = AlisFaturasiService.kaydet(v, satir)
        with get_session() as s:
            h = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == f.fatura_no))
            once = (h.satis_tutari, h.para_birimi, h.kur, h.doviz_tutari)
        v2 = dict(v, cari_id=self.b)
        AlisFaturasiService.kaydet(v2, satir, fatura_id=f.id)
        with get_session() as s:
            rows = list(s.scalars(select(SatisHareketi).where(SatisHareketi.belge_no == f.fatura_no)))
            self.assertEqual(len(rows), 1)
            h = rows[0]
            self.assertEqual(h.cari_id, self.b)
            self.assertEqual((h.satis_tutari, h.para_birimi, h.kur, h.doviz_tutari), once)

    def test_ayni_numara_farkli_belge_turu(self):
        f = self.alis()
        with get_session() as s:
            s.add(SatisHareketi(cari_id=self.musteri_id, satis_tarihi=T, belge_no=f.fatura_no,
                                satis_tutari=D("77"), kalan_acik_tutar=D("77")))
        AlisFaturasiService.kaydet(self.alis_veri(self.b), self.satir(), fatura_id=f.id)
        with get_session() as s:
            h = s.scalar(select(SatisHareketi).where(
                SatisHareketi.belge_no == f.fatura_no, SatisHareketi.cari_id == self.musteri_id))
            self.assertEqual(D(str(h.satis_tutari)), D("77"))

        f2 = self.alis()
        with get_session() as s:
            sf = SatisFaturasi(fatura_no=f2.fatura_no, fatura_tarihi=T, vade_tarihi=T, cari_id=self.b)
            s.add(sf)
        with self.assertRaisesRegex(ValueError, "başka bir belge türünde"):
            AlisFaturasiService.kaydet(self.alis_veri(self.b), self.satir(), fatura_id=f2.id)

    def test_unvan_degisikligi_tasimaz(self):
        f = self.alis()
        nolar = [f.fatura_no, f"FZO-{f.fatura_no}"]
        once = self.durum(nolar)
        with get_session() as s:
            s.get(Cari, self.a).unvan = "ÖRNEK CARİ A YENİ AD"
        AlisFaturasiService.kaydet(self.alis_veri(self.a), self.satir(), fatura_id=f.id)
        self.assert_hepsi(nolar, self.a)
        self.assertEqual(len(self.durum(nolar)[1]), len(once[1]))


    def test_hizmet_faturalari_yonu_korur(self):
        from database.hizmet_faturasi_service import HizmetFaturasiService
        from database.hizmet_service import HizmetService

        HizmetService._schema_hazir = False
        HizmetService.ensure_schema()
        for kod, tur in (("HZM-G", "GIDER"), ("HZM-S", "GELIR")):
            HizmetService.kaydet({
                "hizmet_kodu": kod, "hizmet_adi": "Örnek hizmet", "hizmet_turu": tur,
                "gider_sinifi": "ISLETME" if tur == "GIDER" else None,
                "birim": "Adet", "alis_fiyati": D("100"), "satis_fiyati": D("100"),
                "kdv_orani": 0, "aktif": True,
            })
        for kod, tur, ilk, son, isaret in (
            ("HZM-G", "GIDER", self.a, self.b, -1),
            ("HZM-S", "GELIR", self.musteri_id, self.mb, 1),
        ):
            with self.subTest(tur=tur):
                v = {"fatura_turu": tur, "fatura_tarihi": T, "vade_tarihi": T,
                     "cari_id": ilk, "odeme_tutari": D("0")}
                satir = [{"hizmet_kodu": kod, "hizmet_adi": "Örnek hizmet", "miktar": D("1"),
                          "birim": "Adet", "birim_fiyat": D("390"), "iskonto_orani": D("0"),
                          "kdv_orani": D("0")}]
                f = HizmetFaturasiService.kaydet(v, satir)
                fin = self.finans()
                HizmetFaturasiService.kaydet(dict(v, cari_id=son), satir, fatura_id=f.id)
                sh = self.durum([f.fatura_no])[0]
                self.assertEqual([(r[1], r[3]) for r in sh], [(son, D(390 * isaret))])
                self.assertEqual(self.finans(), fin)

    def test_bagimsiz_iadeler_tasinir(self):
        from database.alis_iade_faturasi_service import AlisIadeFaturasiService
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        for servis, ilk, son in (
            (SatisIadeFaturasiService, self.musteri_id, self.mb),
            (AlisIadeFaturasiService, self.a, self.b),
        ):
            with self.subTest(servis=servis.__name__):
                v = {"iade_tarihi": T, "cari_id": ilk, "depo": "ANA DEPO",
                     "iade_odeme_tutari": D("0")}
                i = servis.kaydet(v, self.satir("100"))
                once = self.durum([i.iade_no])
                fin = self.finans()
                servis.kaydet(dict(v, cari_id=son), self.satir("100"), iade_id=i.id)
                sonra = self.durum([i.iade_no])
                self.assert_hepsi([i.iade_no], son)
                self.assertEqual([r[3:] for r in sonra[0]], [r[3:] for r in once[0]])
                self.assertEqual(self.finans(), fin)
                with get_session() as s:
                    model = type(i)
                    self.assertEqual(s.get(model, i.id).cari_id, son)

    def test_dogrudan_degisiklik_ve_eski_cariye_yazma_engellenir(self):
        f = self.alis()
        with self.assertRaises(ValueError):
            with get_session() as s:
                obj = s.get(AlisFaturasi, f.id)
                obj.cari_id = self.b
                obj.cari = s.get(Cari, self.b)
        with get_session() as s:
            self.assertEqual(s.get(AlisFaturasi, f.id).cari_id, self.a)

        AlisFaturasiService.kaydet(self.alis_veri(self.b), self.satir(), fatura_id=f.id)
        with self.assertRaises(ValueError):
            with get_session() as s:
                s.add(SatisHareketi(cari_id=self.a, satis_tarihi=T, belge_no=f.fatura_no,
                                    satis_tutari=D("-1250"), kalan_acik_tutar=D("-1250")))
        self.assert_hepsi([f.fatura_no, f"FZO-{f.fatura_no}"], self.b)

    def test_evrak_kimlikle_acilir(self):
        import tkinter as tk
        from tkinter import ttk
        from database.evrak_kimlik import cari_hareket_sahibini_dogrula, finans_hareketi_coz

        f = self.alis()
        with get_session() as s:
            h = s.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == f"FZO-{f.fatura_no}"))
            if h is None:
                h = s.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == f.fatura_no))
            hid, no, tur = h.id, h.belge_no, h.hareket_turu
        root = tk.Tk()
        root.withdraw()
        try:
            from finans_ui import _tablo_gorunen_kolon, _tablo_satir_alanlari

            tablo = ttk.Treeview(root, columns=("tarih", "saat", "tur", "belge"), show="headings")
            tablo.insert("", "end", iid=str(hid), values=("10.09.2026", "12:00:00", tur, no))
            tablo.configure(displaycolumns=("belge", "tur", "tarih"))
            alan = _tablo_satir_alanlari(tablo, str(hid))
            self.assertEqual(_tablo_gorunen_kolon(tablo, "#1"), "belge")
            self.assertEqual(finans_hareketi_coz(hid, alan["belge"], alan["tur"])["belge_no"], no)
        finally:
            root.destroy()
        with self.assertRaisesRegex(ValueError, "Başka evrak açılmadı"):
            finans_hareketi_coz(hid, tur, tur)
        with self.assertRaisesRegex(ValueError, "Başka evrak açılmadı"):
            finans_hareketi_coz(99999999, no, tur)

        sh = self.durum([f.fatura_no])[0][0]
        AlisFaturasiService.kaydet(self.alis_veri(self.b), self.satir(), fatura_id=f.id)
        with self.assertRaisesRegex(ValueError, "Başka evrak açılmadı"):
            cari_hareket_sahibini_dogrula("satis_hareketi", sh[0], f.fatura_no, self.a)
        cari_hareket_sahibini_dogrula("satis_hareketi", sh[0], f.fatura_no, self.b)

    def test_ayni_numara_ayri_firma_veritabani(self):
        import sqlite3
        import tempfile
        from pathlib import Path
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from database import fatura_cari_tasima_service as fc

        f = self.alis()
        with tempfile.TemporaryDirectory() as tmp:
            yol = Path(tmp) / "diger_firma.db"
            with get_session() as s:
                ham = s.connection().connection.driver_connection
                hedef = sqlite3.connect(str(yol))
                try:
                    ham.backup(hedef)
                finally:
                    hedef.close()
            motor = create_engine(f"sqlite:///{yol.as_posix()}")
            try:
                with Session(motor) as s:
                    diger = s.get(AlisFaturasi, f.id)
                    self.assertEqual(diger.fatura_no, f.fatura_no)
                    fc.tasi(s, "alis_faturasi", diger, self.b, surum_artir=True)
                    s.commit()
                with Session(motor) as s:
                    self.assertEqual(s.get(AlisFaturasi, f.id).cari_id, self.b)
                self.assert_hepsi([f.fatura_no, f"FZO-{f.fatura_no}"], self.a)
                with get_session() as s:
                    self.assertEqual(s.get(AlisFaturasi, f.id).cari_id, self.a)
            finally:
                motor.dispose()


if __name__ == "__main__":
    unittest.main()
