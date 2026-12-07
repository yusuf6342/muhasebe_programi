"""Açık borç/alacak kapatma: FIFO, kısmi/tam, manuel seçim, pencere kapatılınca FIFO, aynı gün sırası,
fazla ödeme/avans, iptal (geri alma), eşzamanlı kapatma, devir, dekont, döviz ayrımı, mutabakat,
kasa makbuzu seçimi ve seçim penceresi.

Yalnız geçici test veritabanı kullanır (TahsilatMakbuzuTest kurulumu).
"""

from __future__ import annotations

import sys
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select, text

from database.acik_kalem_service import AcikKalemDegisti, AcikKalemService
from database.cari_service import CariService
from database.database import get_session
from database.finans_service import FinansService
from database.models.cari import Cari, CariIslem, CariKapatma, SatisHareketi
from tests import test_tahsilat_makbuzu as _servis_testi

D = Decimal


def _kalem(s, cari_id, belge, tarih, tutar, **ek):
    h = SatisHareketi(cari_id=cari_id, satis_tarihi=tarih, belge_no=belge,
                      satis_tutari=D(tutar), kalan_acik_tutar=D(tutar), **ek)
    s.add(h)
    s.flush()
    return h.id


def _kalan(hid):
    with get_session() as s:
        return D(str(s.get(SatisHareketi, hid).kalan_acik_tutar))


def _avans(cari_id):
    with get_session() as s:
        return sum(
            (-D(str(h.kalan_acik_tutar)) for h in s.scalars(
                select(SatisHareketi).where(SatisHareketi.cari_id == cari_id, SatisHareketi.kalan_acik_tutar < 0)
            ).all()),
            D("0"),
        )


def _kayitlar(belge_no):
    with get_session() as s:
        return list(s.scalars(select(CariKapatma).where(CariKapatma.kaynak_belge_no == belge_no)
                              .order_by(CariKapatma.id)).all())


def _mutabakat(cari_id):
    with get_session() as s:
        return AcikKalemService.mutabakat(s, cari_id)


class AcikKalemTemel(unittest.TestCase):
    def setUp(self):
        _servis_testi.TahsilatMakbuzuTest.setUp(self)
        with get_session() as s:
            AcikKalemService.schema_hazirla(s.get_bind())
            c = Cari(cari_kodu="M900", unvan="KAPATMA TEST MÜŞTERİ", cari_turu="Müşteri")
            s.add(c)
            s.flush()
            self.cid = c.id
            self.a = _kalem(s, c.id, "SF-A", date(2026, 1, 10), "100")
            self.b = _kalem(s, c.id, "SF-B", date(2026, 2, 10), "200")

    def tearDown(self):
        _servis_testi.TahsilatMakbuzuTest.tearDown(self)

    def _tahsilat(self, tutar, **ek):
        return CariService.tahsilat_yap(self.cid, date.today(), tutar, "NAKİT", "TEST KASA", None, **ek)


class FifoVeKismiTest(AcikKalemTemel):
    def test_kismi_tahsilat_fifo_en_eskiden(self):
        islem = self._tahsilat("150")
        self.assertEqual((_kalan(self.a), _kalan(self.b)), (D("0.00"), D("150.00")))
        kayit = _kayitlar(islem.belge_no)
        self.assertEqual([(k.hedef_hareket_id, D(str(k.tutar)), k.yontem) for k in kayit],
                         [(self.a, D("100.00"), "FIFO"), (self.b, D("50.00"), "FIFO")])
        self.assertEqual(len({k.islem_kimligi for k in kayit}), 1)
        self.assertTrue(all(k.kullanici_adi for k in kayit))
        self.assertTrue(_mutabakat(self.cid)["uyumlu"])

    def test_tam_tahsilat_ve_fazla_avans(self):
        self._tahsilat("400")
        self.assertEqual((_kalan(self.a), _kalan(self.b)), (D("0.00"), D("0.00")))
        self.assertEqual(_avans(self.cid), D("100.00"))
        m = _mutabakat(self.cid)
        self.assertEqual((m["bakiye"], m["acik_net"], m["uyumlu"]), (D("-100.00"), D("-100.00"), True))

    def test_avans_sonraki_borca_uygulanir(self):
        self._tahsilat("400")
        with get_session() as s:
            yeni = _kalem(s, self.cid, "SF-C", date(2026, 3, 1), "60")
            AcikKalemService.avanslari_uygula(s, self.cid)
        self.assertEqual((_kalan(yeni), _avans(self.cid)), (D("0.00"), D("40.00")))
        self.assertTrue(_mutabakat(self.cid)["uyumlu"])

    def test_ayni_gun_evrak_no_sonra_id(self):
        with get_session() as s:
            ikinci = _kalem(s, self.cid, "SF-Z2", date(2025, 12, 1), "10")
            birinci = _kalem(s, self.cid, "SF-Z1", date(2025, 12, 1), "10")
            ayni_no_ilk = _kalem(s, self.cid, "SF-Z3", date(2025, 12, 1), "10")
            ayni_no_son = _kalem(s, self.cid, "SF-Z3", date(2025, 12, 1), "10")
        self._tahsilat("25")
        self.assertEqual(
            [_kalan(h) for h in (birinci, ikinci, ayni_no_ilk, ayni_no_son)],
            [D("0.00"), D("0.00"), D("5.00"), D("10.00")],
        )


class ManuelSecimTest(AcikKalemTemel):
    def test_manuel_secim_yalniz_secilen_kalan_avans(self):
        islem = self._tahsilat("80", dagitim=[(self.b, D("50"))], fazla="AVANS")
        self.assertEqual((_kalan(self.a), _kalan(self.b), _avans(self.cid)), (D("100.00"), D("150.00"), D("30.00")))
        kayit = _kayitlar(islem.belge_no)
        self.assertEqual([(k.hedef_hareket_id, k.yontem) for k in kayit], [(self.b, "MANUEL")])

    def test_manuel_secim_kalan_fifo(self):
        self._tahsilat("80", dagitim=[(self.b, D("50"))], fazla="FIFO")
        self.assertEqual((_kalan(self.a), _kalan(self.b), _avans(self.cid)), (D("70.00"), D("150.00"), D("0")))

    def test_pencere_kapatilinca_fifo(self):
        self._tahsilat("80")
        self.assertEqual((_kalan(self.a), _kalan(self.b)), (D("20.00"), D("200.00")))

    def test_fazla_tahsis_reddedilir(self):
        with self.assertRaises(ValueError):
            self._tahsilat("80", dagitim=[(self.b, D("90"))])
        with self.assertRaises(ValueError):
            self._tahsilat("300", dagitim=[(self.a, D("150"))])
        self.assertEqual((_kalan(self.a), _kalan(self.b)), (D("100.00"), D("200.00")))

    def test_baska_carinin_kalemi_secilemez(self):
        with get_session() as s:
            yabanci = _kalem(s, self.musteri_id, "SF-X", date(2026, 1, 1), "50")
        with self.assertRaises(ValueError):
            self._tahsilat("50", dagitim=[(yabanci, D("50"))])
        self.assertEqual(_kalan(yabanci), D("50.00"))


class IptalVeEszamanlilikTest(AcikKalemTemel):
    def test_iptal_kapatmalari_geri_alir_iz_kalir(self):
        islem = self._tahsilat("400")
        with get_session() as s:
            AcikKalemService.belge_geri_al(s, self.cid, islem.belge_no, neden="test iptal")
        self.assertEqual((_kalan(self.a), _kalan(self.b), _avans(self.cid)), (D("100.00"), D("200.00"), D("0")))
        kayit = _kayitlar(islem.belge_no)
        self.assertEqual(len(kayit), 2)
        self.assertTrue(all(k.iptal and k.iptal_nedeni == "test iptal" and k.iptal_zamani for k in kayit))

    def test_eszamanli_degisiklik_manuel_secimi_durdurur(self):
        with get_session() as s:
            eski = s.get(SatisHareketi, self.b)
            self.assertEqual(D(str(eski.kalan_acik_tutar)), D("200.00"))
            with self.eng.begin() as baglanti:
                baglanti.execute(text("UPDATE cari_satis_hareketleri SET kalan_acik_tutar = 20 WHERE id = :i"),
                                 {"i": self.b})
            with self.assertRaises(AcikKalemDegisti):
                AcikKalemService.kapat(s, self.cid, D("100"), belge_no="THS-EZ", kaynak_tur="TAHSILAT",
                                       tarih=date.today(), dagitim=[(self.b, D("100"))], fifo=False)
            s.rollback()
        self.assertEqual(_kalan(self.b), D("20.00"))

    def test_eszamanli_degisiklik_fifo_guncel_degerle(self):
        with get_session() as s:
            s.get(SatisHareketi, self.a)
            with self.eng.begin() as baglanti:
                baglanti.execute(text("UPDATE cari_satis_hareketleri SET kalan_acik_tutar = 30 WHERE id = :i"),
                                 {"i": self.a})
            sonuc = AcikKalemService.kapat(s, self.cid, D("50"), belge_no="THS-EZ2", kaynak_tur="TAHSILAT",
                                           tarih=date.today())
            self.assertEqual(sonuc.kapanan, D("50.00"))
        self.assertEqual((_kalan(self.a), _kalan(self.b)), (D("0.00"), D("180.00")))

    def test_bagli_faturanin_cift_tahsisi_ikinci_kez_yazilmaz(self):
        from database.models.finans import FinansHesabi, KasaMakbuzu, SatisFaturaMakbuzBagi
        from database.models.satis_faturasi import SatisFaturasi

        with get_session() as s:
            s.get(SatisHareketi, self.a).kalan_acik_tutar = D("0")
            AcikKalemService.kapat(
                s, self.cid, D("50"), belge_no="TMK-CIFT", kaynak_tur="TAHSILAT",
                tarih=date(2026, 11, 11), dagitim=[(self.b, D("50"))], fifo=False,
            )
            hesap = s.scalar(select(FinansHesabi).where(FinansHesabi.hesap_adi == "TEST KASA"))
            fatura = SatisFaturasi(
                fatura_no="RAY-CIFT", fatura_tarihi=date(2026, 11, 11),
                vade_tarihi=date(2026, 11, 11), cari_id=self.cid,
                tahsilat_tutari=D("50"), tl_genel_toplam=D("50"), onaylandi=True, durum="AÇIK",
            )
            s.add(fatura)
            s.flush()
            makbuz = KasaMakbuzu(
                belge_no="TMK-CIFT", tarih=date(2026, 11, 11), makbuz_turu="TAHSILAT",
                tutar=D("50"), finans_hesap_id=hesap.id, cari_id=self.cid,
            )
            s.add(makbuz)
            s.flush()
            s.add(SatisFaturaMakbuzBagi(
                makbuz_id=makbuz.id, fatura_id=fatura.id, fatura_no="RAY-CIFT", fatura_kapanan=D("50"),
            ))
            s.add(CariIslem(
                cari_id=self.cid, tarih=date(2026, 11, 11), islem_turu="Tahsilat",
                belge_no="TMK-CIFT", alacak=D("50"), borc=D("0"),
            ))
            ilk = AcikKalemService.bagli_faturanin_cift_tahsisini_geri_al(s, self.cid)
            ikinci = AcikKalemService.bagli_faturanin_cift_tahsisini_geri_al(s, self.cid)
        self.assertEqual(ilk, ["TMK-CIFT"])
        self.assertEqual(ikinci, [])
        self.assertEqual(_kalan(self.b), D("200.00"))
        self.assertEqual(_kalan(self.a), D("0.00"))
        kayit = _kayitlar("TMK-CIFT")
        self.assertEqual(len(kayit), 1)
        self.assertTrue(kayit[0].iptal)
        with get_session() as s:
            self.assertEqual(D(str(s.scalar(select(CariIslem.alacak).where(CariIslem.belge_no == "TMK-CIFT")))), D("50.00"))
            self.assertEqual(
                D(str(s.scalar(select(SatisFaturasi.tahsilat_tutari).where(SatisFaturasi.fatura_no == "RAY-CIFT")))),
                D("50.00"),
            )

    def test_ayni_makbuz_butcesi_ikinci_kapatmayi_yazmaz(self):
        from database.models.finans import FinansHesabi, KasaMakbuzu

        with get_session() as s:
            hesap = s.scalar(select(FinansHesabi).where(FinansHesabi.hesap_adi == "TEST KASA"))
            s.add(KasaMakbuzu(
                belge_no="TMK-BUTCE", tarih=date(2026, 11, 12), makbuz_turu="TAHSILAT",
                tutar=D("50"), finans_hesap_id=hesap.id, cari_id=self.cid,
            ))
            s.add(CariIslem(
                cari_id=self.cid, tarih=date(2026, 11, 12), islem_turu="Tahsilat",
                belge_no="TMK-BUTCE", alacak=D("50"), borc=D("0"),
            ))
            s.flush()
            ilk = AcikKalemService.kapat(
                s, self.cid, D("50"), belge_no="TMK-BUTCE", kaynak_tur="TAHSILAT",
                tarih=date(2026, 11, 12), dagitim=[(self.a, D("50"))], fifo=False,
            )
            ikinci = AcikKalemService.kapat(
                s, self.cid, D("50"), belge_no="TMK-BUTCE", kaynak_tur="TAHSILAT",
                tarih=date(2026, 11, 12), dagitim=[(self.b, D("50"))], fifo=False,
            )
        self.assertEqual(ilk.kapanan, D("50.00"))
        self.assertEqual(ikinci.kapanan, D("0.00"))
        self.assertEqual(_kalan(self.b), D("200.00"))
        aktif = [k for k in _kayitlar("TMK-BUTCE") if not k.iptal]
        self.assertEqual(len(aktif), 1)
        self.assertEqual(aktif[0].hedef_belge_no, "SF-A")

    def test_esit_tutarli_iki_makbuz_ayri_kalir(self):
        from database.models.finans import FinansHesabi, KasaMakbuzu

        with get_session() as s:
            hesap = s.scalar(select(FinansHesabi).where(FinansHesabi.hesap_adi == "TEST KASA"))
            for no, hedef in (("TMK-BAGIMSIZ-1", self.a), ("TMK-BAGIMSIZ-2", self.b)):
                s.add(KasaMakbuzu(
                    belge_no=no, tarih=date(2026, 11, 13), makbuz_turu="TAHSILAT",
                    tutar=D("40"), finans_hesap_id=hesap.id, cari_id=self.cid,
                ))
                s.add(CariIslem(
                    cari_id=self.cid, tarih=date(2026, 11, 13), islem_turu="Tahsilat",
                    belge_no=no, alacak=D("40"), borc=D("0"),
                ))
            s.flush()
            bir = AcikKalemService.kapat(
                s, self.cid, D("40"), belge_no="TMK-BAGIMSIZ-1", kaynak_tur="TAHSILAT",
                tarih=date(2026, 11, 13), dagitim=[(self.a, D("40"))], fifo=False,
            )
            iki = AcikKalemService.kapat(
                s, self.cid, D("40"), belge_no="TMK-BAGIMSIZ-2", kaynak_tur="TAHSILAT",
                tarih=date(2026, 11, 13), dagitim=[(self.b, D("40"))], fifo=False,
            )
        self.assertEqual((bir.kapanan, iki.kapanan), (D("40.00"), D("40.00")))
        self.assertEqual(len([k for k in _kayitlar("TMK-BAGIMSIZ-1") if not k.iptal]), 1)
        self.assertEqual(len([k for k in _kayitlar("TMK-BAGIMSIZ-2") if not k.iptal]), 1)

    def test_borcu_asan_satir_kaynakta_kalir_diger_paya_dokunmaz(self):
        with get_session() as s:
            hedef = s.get(SatisHareketi, self.a)
            hedef.kalan_acik_tutar = D("0")
            kaynak = SatisHareketi(
                cari_id=self.cid, satis_tarihi=date(2026, 3, 1), belge_no="TMK-ASIRI",
                satis_tutari=D("0"), kalan_acik_tutar=D("0"),
            )
            s.add(kaynak)
            s.flush()
            s.add(CariKapatma(
                islem_kimligi="asiri-1", cari_id=self.cid, kaynak_belge_no="TMK-ASIRI",
                kaynak_tur="TAHSILAT", kaynak_hareket_id=kaynak.id,
                hedef_hareket_id=self.a, hedef_belge_no="SF-A", tutar=D("120"),
                para_birimi="TRY", tarih=date(2026, 3, 1), yontem="FIFO",
            ))
            s.add(CariKapatma(
                islem_kimligi="diger-1", cari_id=self.cid, kaynak_belge_no="EVB-DIGER",
                kaynak_tur="AVANS", hedef_hareket_id=self.a, hedef_belge_no="SF-A",
                tutar=D("40"), para_birimi="TRY", tarih=date(2026, 3, 2), yontem="FIFO",
            ))
            s.flush()
            ilk = AcikKalemService.hedefi_asan_payi_kaynakta_birak(s, self.cid)
            ikinci = AcikKalemService.hedefi_asan_payi_kaynakta_birak(s, self.cid)
            kalan = D(str(s.get(SatisHareketi, self.a).kalan_acik_tutar))
            kredi = D(str(s.get(SatisHareketi, kaynak.id).kalan_acik_tutar))
        self.assertEqual(len(ilk), 1)
        self.assertEqual(ilk[0]["fazla"], D("20.00"))
        self.assertEqual(ikinci, [])
        self.assertEqual(kalan, D("0.00"))
        self.assertEqual(kredi, D("-20.00"))
        aktif = [k for k in _kayitlar("TMK-ASIRI") if not k.iptal]
        self.assertEqual([D(str(k.tutar)) for k in aktif], [D("100.00")])
        diger = [k for k in _kayitlar("EVB-DIGER") if not k.iptal]
        self.assertEqual([D(str(k.tutar)) for k in diger], [D("40.00")])

    def test_dagitim_sirasi_borcu_doldurur_tasani_kaynakta_birakir(self):
        with get_session() as s:
            hedef = s.get(SatisHareketi, self.a)
            hedef.kalan_acik_tutar = D("0")
            b_kalan_once = D(str(s.get(SatisHareketi, self.b).kalan_acik_tutar))
            s.add(CariKapatma(
                islem_kimligi="sira-1", cari_id=self.cid, kaynak_belge_no="TMK-SIRA-1",
                kaynak_tur="TAHSILAT", hedef_hareket_id=self.a, hedef_belge_no="SF-A",
                tutar=D("70"), para_birimi="TRY", tarih=date(2026, 3, 1), yontem="FIFO",
            ))
            s.add(CariKapatma(
                islem_kimligi="sira-2", cari_id=self.cid, kaynak_belge_no="TMK-SIRA-2",
                kaynak_tur="TAHSILAT", hedef_hareket_id=self.a, hedef_belge_no="SF-A",
                tutar=D("50"), para_birimi="TRY", tarih=date(2026, 3, 2), yontem="FIFO",
            ))
            s.add(CariKapatma(
                islem_kimligi="sira-b", cari_id=self.cid, kaynak_belge_no="TMK-SIRA-2",
                kaynak_tur="TAHSILAT", hedef_hareket_id=self.b, hedef_belge_no="SF-B",
                tutar=D("40"), para_birimi="TRY", tarih=date(2026, 3, 2), yontem="FIFO",
            ))
            s.flush()
            ilk = AcikKalemService.borcu_asan_dagitimi_kaynakta_birak(s, self.cid)
            ikinci = AcikKalemService.borcu_asan_dagitimi_kaynakta_birak(s, self.cid)
            kalan = D(str(s.get(SatisHareketi, self.a).kalan_acik_tutar))
        self.assertEqual(len(ilk), 1)
        self.assertEqual(ilk[0]["kaynak_belge_no"], "TMK-SIRA-2")
        self.assertEqual(ilk[0]["fazla"], D("20.00"))
        self.assertEqual(ikinci, [])
        self.assertEqual(kalan, D("0.00"))
        self.assertEqual(_kalan(self.b), b_kalan_once)
        self.assertEqual(
            [D(str(k.tutar)) for k in _kayitlar("TMK-SIRA-1") if not k.iptal],
            [D("70.00")],
        )
        self.assertEqual(
            sorted(D(str(k.tutar)) for k in _kayitlar("TMK-SIRA-2") if not k.iptal),
            [D("30.00"), D("40.00")],
        )

    def test_kaynak_fazlasi_avans_olur_ikinci_kez_yazilmaz(self):
        with get_session() as s:
            s.add(CariIslem(
                cari_id=self.cid, tarih=date(2026, 4, 1), islem_turu="Tahsilat",
                belge_no="TMK-AVANS", alacak=D("100"), borc=D("0"),
            ))
            s.add(CariKapatma(
                islem_kimligi="av-1", cari_id=self.cid, kaynak_belge_no="TMK-AVANS",
                kaynak_tur="TAHSILAT", hedef_hareket_id=self.a, hedef_belge_no="SF-A",
                tutar=D("60"), para_birimi="TRY", tarih=date(2026, 4, 1), yontem="FIFO",
            ))
            s.flush()
            ilk = AcikKalemService.kaynak_fazlasini_avans_yaz(
                s, self.cid, [("TMK-AVANS", D("40"), date(2026, 4, 1))]
            )
            ikinci = AcikKalemService.kaynak_fazlasini_avans_yaz(
                s, self.cid, [("TMK-AVANS", D("40"), date(2026, 4, 1))]
            )
        self.assertEqual(ilk[0]["yazilan"], D("40.00"))
        self.assertEqual(ikinci, [])
        self.assertEqual(_avans(self.cid), D("40.00"))
        self.assertEqual(
            [D(str(k.tutar)) for k in _kayitlar("TMK-AVANS") if not k.iptal],
            [D("60.00")],
        )

    def test_iade_alacagi_avansa_donusmez(self):
        with get_session() as s:
            s.add(CariIslem(
                cari_id=self.cid, tarih=date(2026, 4, 2), islem_turu="Satış İadesi",
                belge_no="IAD-AVANS", alacak=D("80"), borc=D("0"),
            ))
            s.flush()
            ilk = AcikKalemService.kaynak_fazlasini_avans_yaz(
                s, self.cid, [("IAD-AVANS", D("80"), date(2026, 4, 2))]
            )
            tahsilat = s.scalar(
                select(func.count()).select_from(CariIslem).where(
                    CariIslem.cari_id == self.cid, CariIslem.islem_turu == "Tahsilat"
                )
            )
        self.assertEqual(ilk, [])
        self.assertEqual(_avans(self.cid), D("0"))
        self.assertEqual(tahsilat, 0)


class DevirDekontDovizTest(AcikKalemTemel):
    def test_devir_borc_acik_kalem_ve_alacak_devri_avans(self):
        with get_session() as s:
            c = Cari(cari_kodu="M901", unvan="DEVİR MÜŞTERİ", cari_turu="Müşteri")
            s.add(c)
            s.flush()
            cid = c.id
        CariService.acilis_fisi_ekle(cid, date(2026, 1, 1), borc="500", belge_no="DVR-1")
        CariService.tahsilat_yap(cid, date.today(), "200", "NAKİT", "TEST KASA")
        with get_session() as s:
            acik = AcikKalemService.acik_kalemler(s, cid)
            self.assertEqual([(h.belge_no, D(str(h.kalan_acik_tutar))) for h in acik], [("DVR-1", D("300.00"))])
        CariService.acilis_fisi_ekle(cid, date(2026, 1, 2), alacak="400", belge_no="DVR-2")
        self.assertEqual(_avans(cid), D("100.00"))
        self.assertTrue(_mutabakat(cid)["uyumlu"])

    def test_alinan_havale_dekontu_kapatir_ve_duzenlemede_geri_alir(self):
        belge = FinansService.alinan_havale(self.kmh_id, date.today(), D("120"), cari_id=self.cid,
                                            dekont_no="DK-1")
        self.assertEqual((_kalan(self.a), _kalan(self.b)), (D("0.00"), D("180.00")))
        FinansService.alinan_havale(self.kmh_id, date.today(), D("50"), cari_id=self.cid, belge_no=belge)
        self.assertEqual((_kalan(self.a), _kalan(self.b)), (D("50.00"), D("200.00")))
        self.assertTrue(_mutabakat(self.cid)["uyumlu"])

    def test_doviz_kalemi_tl_tahsilatla_kapanmaz(self):
        with get_session() as s:
            usd = _kalem(s, self.cid, "SF-USD", date(2025, 1, 1), "1000", para_birimi="USD",
                         doviz_tutari=D("30"), kur=D("33.33"), borc_esasi="DOVIZ_SABIT")
        self._tahsilat("350")
        self.assertEqual(_kalan(usd), D("1000.00"))
        self.assertEqual((_kalan(self.a), _kalan(self.b), _avans(self.cid)), (D("0.00"), D("0.00"), D("50.00")))


class RaporVeMakbuzTest(AcikKalemTemel):
    def test_acik_kalem_raporu_alanlari(self):
        self._tahsilat("30")
        with get_session() as s:
            rapor = AcikKalemService.acik_kalem_raporu(s, self.cid, bugun=date(2026, 3, 1))
        satir = next(r for r in rapor if r["evrak_no"] == "SF-A")
        for alan in ("cari_id", "evrak_turu", "evrak_no", "evrak_tarihi", "vade", "orijinal", "kapanan",
                     "acik", "para_birimi", "tahsisler", "gecikme_gunu"):
            self.assertIn(alan, satir)
        self.assertEqual((satir["orijinal"], satir["kapanan"], satir["acik"]), (D("100.00"), D("30.00"), D("70.00")))
        self.assertEqual(satir["gecikme_gunu"], 50)
        self.assertEqual(len(satir["tahsisler"]), 1)

    def test_kasa_makbuzu_secili_kalem(self):
        m = FinansService.kasa_tahsilat_makbuzu_kaydet({
            "tarih": date.today(), "cari_id": self.cid, "makbuz_no_otomatik": True,
            "satirlar": [{"odeme_sekli": "NAKİT / KASA", "finans_hesap_id": self.kasa_id, "tutar": "40"},
                         {"odeme_sekli": "NAKİT / KASA", "finans_hesap_id": self.kasa_id, "tutar": "30"}],
            "kapatma_dagitimi": [{"hareket_id": self.b, "tutar": "60"}],
            "kapatma_fazla": "AVANS",
        })
        self.assertTrue(m.makbuz_no)
        self.assertEqual((_kalan(self.a), _kalan(self.b), _avans(self.cid)), (D("100.00"), D("140.00"), D("10.00")))
        self.assertTrue(_mutabakat(self.cid)["uyumlu"])

    def test_gecis_kuru_calisma_ve_devir_farki(self):
        """Defterde borç var, açık kalemde yok → DEVIR_FARKI (sessiz kalan=0 artık bakiye ile uyumlu)."""
        from database.acik_kalem_gecis import gecis_kuru_calisma, gecis_uygula

        with get_session() as s:
            # SH'siz CariIslem borcu: net_bakiye artar, acik_net değişmez → fark
            s.add(CariIslem(
                cari_id=self.cid, tarih=date(2026, 1, 5), islem_turu="Açılış",
                belge_no="ESK-DEFTER-100", borc=D("100"), alacak=D("0"),
            ))
        with get_session() as s:
            rapor = gecis_kuru_calisma(s)
            satir = next(c for c in rapor["cariler"] if c["cari_id"] == self.cid)
            self.assertEqual((satir["fark"], satir["oneri"]["islem"]), (D("100.00"), "DEVIR_FARKI"))
            uygulanan = gecis_uygula(s, rapor)
            self.assertTrue(any(u["cari_id"] == self.cid for u in uygulanan))
        self.assertTrue(_mutabakat(self.cid)["uyumlu"])

    def _fatura_ici_tahsilatli_cari(self):
        from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiTahsilati

        with get_session() as s:
            c = Cari(cari_kodu="PRK900", unvan="PERAKENDE TEST", cari_turu="Müşteri")
            s.add(c)
            s.flush()
            f = SatisFaturasi(fatura_no="SF-FIC-1", fatura_tarihi=date(2026, 3, 1), vade_tarihi=date(2026, 3, 1),
                              cari_id=c.id, durum="KAPALI", onaylandi=True, depo="ANA DEPO",
                              tahsilat_tutari=D("60"), tl_genel_toplam=D("60"), tl_brut_toplam=D("60"),
                              row_version=1)
            f.tahsilatlar.append(SatisFaturasiTahsilati(tahsilat_tarihi=date(2026, 3, 1), tutar=D("60"),
                                                        odeme_sekli="KREDİ KARTI", hesap="POS"))
            s.add(f)
            s.add(SatisHareketi(cari_id=c.id, satis_tarihi=date(2026, 3, 1), belge_no="SF-FIC-1",
                                satis_tutari=D("60"), kalan_acik_tutar=D("0")))
            _kalem(s, c.id, "SF-FIC-2", date(2026, 3, 2), "40")
            return c.id

    def test_gecis_fatura_ici_tahsilat_manuel_inceleme_ve_tekrar_calistirma(self):
        from database.acik_kalem_gecis import (
            DEVIR, bakiye_anlik, bakiye_karsilastir, gecis_kuru_calisma, gecis_uygula,
        )
        from database.kapatma_izleme_service import evrak_kapatma_detayi
        from database.models.acik_kalem_gecis import AcikKalemGecisKaydi

        prk = self._fatura_ici_tahsilatli_cari()
        with get_session() as s:
            # 100: defter borcu (SH yok). 30: THS- öneki bakiyeden atlanır, avans acik_net'te kalır.
            s.add(CariIslem(
                cari_id=self.cid, tarih=date(2026, 1, 4), islem_turu="Açılış",
                belge_no="ESK-DEFTER-100", borc=D("100"), alacak=D("0"),
            ))
            s.add(SatisHareketi(cari_id=self.cid, satis_tarihi=date(2026, 1, 5), belge_no="THS-ESKI",
                                satis_tutari=D("0"), kalan_acik_tutar=D("-30")))
        with get_session() as s:
            once = bakiye_anlik(s)
            rapor = gecis_kuru_calisma(s)
            m = next(c for c in rapor["cariler"] if c["cari_id"] == self.cid)
            p = next(c for c in rapor["cariler"] if c["cari_id"] == prk)
            self.assertEqual((m["fark"], m["oneri"]["islem"], m["oneri"]["tutar"]), (D("130.00"), DEVIR, D("130.00")))
            # Sessiz alacak: kapanmış SH bakiyeyi dengeler; fatura-içi tahsilat raporlanır, otomatik devir yok.
            self.assertEqual((p["fark"], p["fatura_ici_tahsilat"], p["uyumlu"]), (D("0.00"), D("60.00"), True))
            self.assertIsNone(p["oneri"])
            self.assertEqual(p["fatura_ici_belgeler"], [("SF-FIC-1", D("60.00"))])
            uygulanan = gecis_uygula(s, rapor)
        self.assertIn(self.cid, [u["cari_id"] for u in uygulanan])
        self.assertNotIn(prk, [u["cari_id"] for u in uygulanan])
        with get_session() as s:
            self.assertEqual(bakiye_karsilastir(once, bakiye_anlik(s))["farkli"], [])
            self.assertTrue(AcikKalemService.mutabakat(s, self.cid)["uyumlu"])
            self.assertTrue(AcikKalemService.mutabakat(s, prk)["uyumlu"])
            dvf = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no.like("DVF-%"),
                                                       SatisHareketi.cari_id == self.cid))
            self.assertEqual((D(str(dvf.satis_tutari)), D(str(dvf.kalan_acik_tutar))), (D("0"), D("130.00")))
            self.assertEqual(s.scalar(select(CariKapatma.id).where(CariKapatma.hedef_hareket_id == dvf.id)), None)
            self.assertEqual(D(str(s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == "THS-ESKI")).kalan_acik_tutar)), D("-30.00"))
            kayit = s.scalar(select(AcikKalemGecisKaydi).where(AcikKalemGecisKaydi.cari_id == self.cid))
            self.assertIn("Gerçek fatura veya tahsilat değildir", kayit.aciklama)
            self.assertEqual(s.scalar(select(AcikKalemGecisKaydi).where(AcikKalemGecisKaydi.cari_id == prk)), None)
            dvf_no = dvf.belge_no
        with get_session() as s:
            ikinci = gecis_uygula(s, gecis_kuru_calisma(s))
            self.assertEqual(ikinci, [])
        with get_session() as s:
            self.assertEqual(len(s.scalars(select(SatisHareketi).where(SatisHareketi.belge_no.like("DVF-%"))).all()),
                             len(uygulanan))
        from database.cari_bakiye_service import _kayitlari_topla

        with get_session() as s:
            belgeler = [k[1] for k in _kayitlari_topla(s, self.cid, as_of=None, strict_before=False,
                                                       exclude_belge_no=None, currency=None)]
        self.assertNotIn(dvf_no, belgeler)
        d = evrak_kapatma_detayi(dvf_no)
        self.assertIn("Gerçek fatura veya tahsilat değildir", d["mesaj"])
        self.assertEqual(d["evrak_turu"], "Geçiş Devir Farkı")

    def test_gecis_yedek_dogrulama(self):
        import tempfile

        from database.acik_kalem_gecis import gecis_kuru_calisma, salt_okunur_oturum, yedek_dogrula, yedekle

        with tempfile.TemporaryDirectory() as d:
            s, m = salt_okunur_oturum(self.db_path)
            try:
                rapor = gecis_kuru_calisma(s)
            finally:
                s.close()
                m.dispose()
            yedek = yedekle(self.db_path, d)
            sonuc = yedek_dogrula(self.db_path, yedek, rapor)
            self.assertTrue(sonuc["gecerli"], sonuc)
            self.assertEqual(sonuc["butunluk"], "ok")


class TahsilatGirEkranTest(AcikKalemTemel):
    def setUp(self):
        super().setUp()
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()
        super().tearDown()

    def _dialog(self, tutar):
        import app

        cari = CariService.getir(self.cid)
        d = app.CariTahsilatOdemeDialog(self.root, cari, "tahsilat")
        d.girdiler["tutar"].delete(0, "end")
        d.girdiler["tutar"].insert(0, tutar)
        d.girdiler["hesap"].set("TEST KASA")
        return d

    def test_manuel_secim_ekrandan_servise(self):
        d = self._dialog("80")
        with patch("acik_kalem_secim_ui.kapatma_plani_sor",
                   return_value=(True, {"dagitim": [(self.b, D("50"))], "fazla": "AVANS"})):
            d.kaydet()
        self.assertEqual((_kalan(self.a), _kalan(self.b), _avans(self.cid)), (D("100.00"), D("150.00"), D("30.00")))

    def test_pencere_kapatilinca_ekrandan_fifo(self):
        d = self._dialog("80")
        with patch("acik_kalem_secim_ui.kapatma_plani_sor", return_value=(True, None)):
            d.kaydet()
        self.assertEqual((_kalan(self.a), _kalan(self.b)), (D("20.00"), D("200.00")))

    def test_tutar_degisirse_pencere_yeniden_sorulur(self):
        d = self._dialog("80")
        with patch("acik_kalem_secim_ui.kapatma_plani_sor", return_value=(True, None)) as sor:
            d._plani_sor()
            d._plani_sor()
            self.assertEqual(sor.call_count, 1)
            d.girdiler["tutar"].delete(0, "end")
            d.girdiler["tutar"].insert(0, "90")
            d.kaydet()
            self.assertEqual(sor.call_count, 2)


class SecimPenceresiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def _pencere(self, tutar="150"):
        from acik_kalem_secim_ui import AcikKalemSecimDialog

        kalemler = [
            {"hareket_id": 1, "tarih": date(2026, 1, 1), "tur": "Satış Faturası", "evrak_no": "SF-1",
             "ilk_tutar": D("100"), "kapanan": D("0"), "kalan": D("100"), "vade": date(2026, 1, 31)},
            {"hareket_id": 2, "tarih": date(2026, 2, 1), "tur": "Satış Faturası", "evrak_no": "SF-2",
             "ilk_tutar": D("200"), "kapanan": D("50"), "kalan": D("150"), "vade": None},
        ]
        return AcikKalemSecimDialog(self.root, 9, D(tutar), kalemler=kalemler)

    def test_kolonlar_ve_seçimsiz_kapatma_fifo(self):
        p = self._pencere()
        for kolon in ("sec", "evrak", "tur", "tarih", "vade", "ilk", "kapanan", "kalan", "dagit", "sonra", "pb"):
            self.assertIn(kolon, p.KOLONLAR)
        self.assertEqual(p.onizleme["mod"], "Otomatik FIFO")
        self.assertEqual(p.tablo.set("1", "dagit"), "100,00")
        self.assertEqual(p.tablo.set("2", "sonra"), "100,00")
        p.kapat()
        self.assertIsNone(p.sonuc)

    def test_coklu_secim_fifo_sirasi_ve_artan_avans(self):
        p = self._pencere("300")
        p.secimi_degistir(2)
        p.secimi_degistir(1)
        self.assertEqual(p.tablo.set("1", "sec"), "☑ Seçili")
        self.assertIn("secili", p.tablo.item("1", "tags"))
        self.assertEqual(p.onizleme["mod"], "Seçilen Belgeler")
        self.assertEqual(p.onizleme["artan"], D("50.00"))
        p.uygula()
        self.assertEqual(p.sonuc["dagitim"], [(1, D("100.00")), (2, D("150.00"))])
        self.assertEqual(p.sonuc["fazla"], "AVANS")
        self.assertEqual(p.sonuc["beklenen"], {1: D("100"), 2: D("150")})

    def test_secim_geri_alinir_ve_vazgec(self):
        from acik_kalem_secim_ui import VAZGEC

        p = self._pencere("50")
        p.secimi_degistir(2)
        p.secimi_degistir(2)
        self.assertEqual(p.tablo.set("2", "sec"), "☐")
        self.assertNotIn("secili", p.tablo.item("2", "tags"))
        p.tumunu_sec()
        self.assertEqual(p.secili, {1, 2})
        p.temizle()
        self.assertEqual(p.secili, set())
        p.vazgec()
        self.assertEqual(p.sonuc, VAZGEC)


class EksikTahsisOnarTest(AcikKalemTemel):
    def test_deftere_yazilan_tahsilat_fifo_onarilir(self):
        """CI alacağı var ama CariKapatma yoksa mutabakat bozulur; onarım FIFO bağlar."""
        with get_session() as s:
            # Defter borcu = açık kalem (mutabakat önce uyumlu)
            for belge, tutar, tar in (
                ("SF-A", "100", date(2026, 1, 10)),
                ("SF-B", "200", date(2026, 2, 10)),
            ):
                s.add(
                    CariIslem(
                        cari_id=self.cid,
                        tarih=tar,
                        islem_turu="Satış Faturası",
                        belge_no=belge,
                        borc=D(tutar),
                        alacak=D("0"),
                    )
                )
            # Tahsilat deftere yazıldı, açık kaleme bağlanmadı
            s.add(
                CariIslem(
                    cari_id=self.cid,
                    tarih=date(2026, 3, 1),
                    islem_turu="Tahsilat",
                    belge_no="EVB-BNC-TEST-1",
                    borc=D("0"),
                    alacak=D("150"),
                    hesap_adi="TEST",
                )
            )
            s.flush()
            once = AcikKalemService.mutabakat_detay(s, self.cid)
            self.assertFalse(once["uyumlu"])
            self.assertEqual(once["fark"], D("-150.00"))
            belgeler = {b["belge_no"]: b for b in once["belgeler"]}
            self.assertEqual(belgeler["EVB-BNC-TEST-1"]["tahsis_acik"], D("150.00"))
            sonuc = AcikKalemService.eksik_tahsisleri_onar(s, self.cid, dry_run=False)
            self.assertEqual(len(sonuc["uygulanan"]), 1)
            self.assertTrue(sonuc["sonra"]["uyumlu"])
            self.assertEqual(sonuc["sonra"]["fark"], D("0.00"))
            self.assertEqual(
                (
                    D(str(s.get(SatisHareketi, self.a).kalan_acik_tutar)),
                    D(str(s.get(SatisHareketi, self.b).kalan_acik_tutar)),
                ),
                (D("0.00"), D("150.00")),
            )


if __name__ == "__main__":
    unittest.main()
