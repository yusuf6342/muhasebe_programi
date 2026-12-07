"""Kasa hareket listesi cari ünvanını kaynak belgeden okur; satır düşmez."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import text

from database.database import get_session
from database.kasa_hareket_cari import (
    CARI_BULUNAMADI,
    CARI_CELISKI,
    CARI_YOK,
    kasa_hareket_cari_adlari,
)
from database.models.cari import Cari, CariIslem
from database.models.finans import FinansHareketi, FinansHesabi, GiderFisi, KasaMakbuzu
from database.models.hizmet_faturasi import HizmetFaturasi
from database.models.satis_faturasi import SatisFaturasi
from database.models.satis_iade_faturasi import SatisIadeFaturasi
from tests.stok_test_ortami import StokOrtami


def _har(hid, tur, belge, aciklama=""):
    return SimpleNamespace(id=hid, hareket_turu=tur, belge_no=belge, aciklama=aciklama, tutar=Decimal("1"))


class KasaHareketCariTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kasa_hareket_cari")

    def tearDown(self):
        self.ort.kapat()

    def test_makbuz_fatura_iade_virman_ve_eksik_kart(self):
        with get_session() as s:
            yusuf = Cari(cari_kodu="P0159", unvan="YUSUF ÇİDEM", cari_turu="Personel", aktif=True)
            ketenci = Cari(cari_kodu="M0347", unvan="KETENCİ ORMAN ÜRÜNLERİ", cari_turu="Müşteri", aktif=True)
            emre = Cari(cari_kodu="M0190", unvan="EMRE KÜÇÜKDEMİRCİ", cari_turu="Müşteri", aktif=True)
            pesin = Cari(cari_kodu="P000", unvan="PEŞİN PERAKENDE SATIŞLAR", cari_turu="Müşteri", aktif=True)
            eski = Cari(cari_kodu="E1", unvan="ESKİ KART", cari_turu="Müşteri", aktif=False, is_deleted=True)
            hedef = Cari(cari_kodu="H1", unvan="ASİL KART", cari_turu="Müşteri", aktif=True)
            kasa = FinansHesabi(hesap_adi="YÇ KASA", hesap_turu="KASA", acilis_bakiyesi=Decimal("0"), aktif=True)
            s.add_all([yusuf, ketenci, emre, pesin, eski, hedef, kasa])
            s.flush()
            s.add(KasaMakbuzu(
                belge_no="OMK-2026-0141", tarih=date(2026, 12, 7), makbuz_turu="ODEME",
                tutar=Decimal("6000"), finans_hesap_id=kasa.id, cari_id=yusuf.id, durum="AÇIK",
            ))
            s.add(KasaMakbuzu(
                belge_no="TMK-2026-1172", tarih=date(2026, 12, 4), makbuz_turu="TAHSILAT",
                tutar=Decimal("20000"), finans_hesap_id=kasa.id, cari_id=emre.id, durum="AÇIK",
            ))
            s.add(KasaMakbuzu(
                belge_no="TMK-YOK-KART", tarih=date(2026, 12, 4), makbuz_turu="TAHSILAT",
                tutar=Decimal("10"), finans_hesap_id=kasa.id, cari_id=999999, durum="AÇIK",
            ))
            s.add(KasaMakbuzu(
                belge_no="TMK-BIRLES", tarih=date(2026, 12, 4), makbuz_turu="TAHSILAT",
                tutar=Decimal("10"), finans_hesap_id=kasa.id, cari_id=eski.id, durum="AÇIK",
            ))
            s.add(SatisFaturasi(
                fatura_no="RAY-00913", fatura_tarihi=date(2026, 12, 4), vade_tarihi=date(2026, 12, 4),
                cari_id=ketenci.id,
            ))
            s.add(HizmetFaturasi(
                fatura_no="RAY-00913", fatura_turu="GELIR", fatura_tarihi=date(2026, 12, 4),
                vade_tarihi=date(2026, 12, 4), cari_id=emre.id,
            ))
            s.add(SatisIadeFaturasi(
                iade_no="IAD-1", iade_tarihi=date(2026, 11, 28), cari_id=pesin.id,
            ))
            s.add(GiderFisi(
                belge_no="GDF-T", tarih=date(2026, 12, 1), gider_turu="HIZMET",
                tutar=Decimal("50"), finans_hesap_id=kasa.id, durum="AÇIK",
            ))
            s.add(CariIslem(
                cari_id=yusuf.id, tarih=date(2026, 12, 1), islem_turu="Gider",
                belge_no="GDF-T", borc=Decimal("0"), alacak=Decimal("50"),
            ))
            s.add(CariIslem(
                cari_id=emre.id, tarih=date(2026, 12, 1), islem_turu="Gider",
                belge_no="GDF-T", borc=Decimal("0"), alacak=Decimal("50"),
            ))
            s.execute(text(
                "create table cari_birlesim_yonlendirme ("
                "eski_cari_id integer primary key, eski_kod varchar(20), onceki_kod varchar(20), "
                "evo_id varchar(40), hedef_cari_id integer not null)"
            ))
            s.execute(
                text(
                    "insert into cari_birlesim_yonlendirme "
                    "(eski_cari_id, eski_kod, evo_id, hedef_cari_id) values (:e, 'E1', 'x', :h)"
                ),
                {"e": eski.id, "h": hedef.id},
            )
            s.flush()
            once = s.scalar(text("select count(*) from finans_hareketleri"))
            hareketler = [
                _har(1, "ÖDEME MAKBUZU", "OMK-2026-0141"),
                _har(2, "TAHSİLAT MAKBUZU", "TMK-2026-1172"),
                _har(3, "FATURA TAHSİLATI", "RAY-00913", "KETENCİ diye yazılmış açıklama"),
                _har(4, "KASA VİRMAN GİRİŞ", "KVR-2026-0026", "YUSUF ÇİDEM"),
                _har(5, "KASADAN BANKAYA (KASA)", "KBY-1"),
                _har(6, "TAHSİLAT MAKBUZU", "EVB-KS-12041", "mehmet can çidem şahsi"),
                _har(7, "TAHSİLAT MAKBUZU", "TMK-YOK-KART"),
                _har(8, "TAHSİLAT MAKBUZU", "TMK-BIRLES"),
                _har(9, "SATIŞ İADE ÖDEMESİ", "IAD-1"),
                _har(10, "GİDER FİŞİ", "GDF-T"),
                _har(11, "ÖDEME MAKBUZU", "RAY-00913"),
            ]
            ad = kasa_hareket_cari_adlari(s, hareketler)
            self.assertEqual(s.scalar(text("select count(*) from finans_hareketleri")), once)

        self.assertEqual(len(ad), len(hareketler))
        self.assertEqual(ad[1], "YUSUF ÇİDEM")
        self.assertEqual(ad[2], "EMRE KÜÇÜKDEMİRCİ")
        self.assertEqual(ad[3], CARI_CELISKI)
        self.assertEqual(ad[4], CARI_YOK)
        self.assertEqual(ad[5], CARI_YOK)
        self.assertEqual(ad[6], CARI_YOK)
        self.assertEqual(ad[7], CARI_BULUNAMADI)
        self.assertEqual(ad[8], "ASİL KART")
        self.assertEqual(ad[9], "PEŞİN PERAKENDE SATIŞLAR")
        self.assertEqual(ad[10], CARI_CELISKI)
        self.assertEqual(ad[11], CARI_YOK)
        self.assertEqual(hareketler[0].tutar, Decimal("1"))
