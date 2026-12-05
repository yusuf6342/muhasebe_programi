"""Gider raporu ödemeyi ikinci gider saymaz; cari türü gideri düşürmez."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from database.database import get_session
from database.gider_evrak_tamamla import eksik_gider_faturasi_tamamla
from database.gider_rapor_service import GiderRaporService
from database.models.cari import Cari, CariIslem
from database.models.finans import FinansHareketi, FinansHesabi, GiderFisi
from database.models.hizmet import HizmetKarti
from database.models.hizmet_faturasi import HizmetFaturasi
from tests.stok_test_ortami import StokOrtami


def _satir(net, kaynak_id, *, yer="F", kod="FINANS_MALI"):
    return {
        "kaynak": "gider_fis",
        "kaynak_id": kaynak_id,
        "ana_grup_kod": kod,
        "ana_grup_ad": kod,
        "alt_grup_kod": "1",
        "alt_grup_ad": "alt",
        "sonuc_yeri": yer,
        "net": Decimal(str(net)),
        "hizmet_id": 1,
        "hizmet_adi": "Vergi",
        "siniflandirilmamis": False,
    }


class GiderRaporBagTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("gider_rapor_bag")

    def tearDown(self):
        self.ort.kapat()

    def test_iki_gider_odeme_ayaklari_toplami_cogaltmaz(self):
        satirlar = [_satir("7560.45", 1), _satir("16436.34", 2)]
        ozet = GiderRaporService._grupla(satirlar)
        self.assertEqual(ozet["E"], Decimal("23996.79"))
        self.assertEqual(ozet["adet"], 2)

    def test_ayri_giderler_ayri_kalir_cok_satir_odeme_tek(self):
        ayni_gun = [_satir("100", 1, yer="O", kod="ISLETME"), _satir("100", 2, yer="O", kod="ISLETME")]
        self.assertEqual(GiderRaporService._grupla(ayni_gun)["adet"], 2)
        self.assertEqual(GiderRaporService._grupla(ayni_gun)["E"], Decimal("200.00"))
        tek = [_satir("791", 9)]
        self.assertEqual(GiderRaporService._grupla(tek)["E"], Decimal("791.00"))

    def test_cari_turu_ve_fis_cari_rapora_girer_odeme_girmez(self):
        with get_session() as s:
            resmi = Cari(cari_kodu="R1", unvan="Vergi", cari_turu="Resmi Kurumlar", aktif=True)
            personel = Cari(cari_kodu="P1", unvan="Personel", cari_turu="Personel", aktif=True)
            tedarik = Cari(cari_kodu="T1", unvan="Tedarik", cari_turu="Tedarikçi", aktif=True)
            kasa = FinansHesabi(hesap_adi="Kasa", hesap_turu="KASA", acilis_bakiyesi=Decimal("10000"), aktif=True)
            vergi = HizmetKarti(
                hizmet_kodu="VG", hizmet_adi="Vergi", hizmet_turu="GIDER",
                gider_sinifi="FINANS_MALI", aktif=True,
            )
            maas = HizmetKarti(
                hizmet_kodu="MA", hizmet_adi="Maaş", hizmet_turu="GIDER",
                gider_sinifi="PERSONEL", aktif=True,
            )
            s.add_all([resmi, personel, tedarik, kasa, vergi, maas])
            s.flush()
            s.add(GiderFisi(
                belge_no="GDF-T-1", tarih=date(2026, 11, 28), gider_turu="HIZMET",
                tutar=Decimal("7560.45"), hizmet_id=vergi.id, durum="AÇIK",
            ))
            s.add(CariIslem(
                cari_id=resmi.id, tarih=date(2026, 11, 28), islem_turu="Gider",
                belge_no="GDF-T-1", alacak=Decimal("7560.45"), borc=Decimal("0"),
            ))
            s.add(CariIslem(
                cari_id=resmi.id, tarih=date(2026, 12, 5), islem_turu="Ödeme",
                belge_no="KKO-T-1", borc=Decimal("7560.45"), alacak=Decimal("0"),
            ))
            s.add(FinansHareketi(
                hesap_id=kasa.id, tarih=date(2026, 12, 5), hareket_turu="KASA ÇIKIŞ",
                belge_no="KKO-T-1", tutar=Decimal("7560.45"),
            ))
            s.flush()
            pid, mid, rid = int(personel.id), int(maas.id), int(resmi.id)
            once_ci = s.scalar(select(func.count(CariIslem.id)))
            once_fh = s.scalar(select(func.count(FinansHareketi.id)))
        kasim = GiderRaporService.kaynak_satirlari(date(2026, 11, 1), date(2026, 11, 30))
        gdf = [r for r in kasim if r["belge_no"] == "GDF-T-1"]
        self.assertEqual(len(gdf), 1)
        self.assertEqual(gdf[0]["net"], Decimal("7560.45"))
        self.assertEqual(gdf[0]["cari_id"], rid)
        self.assertIn("Vergi", gdf[0]["cari_ad"])
        aralik = GiderRaporService.kaynak_satirlari(date(2026, 12, 1), date(2026, 12, 31))
        self.assertFalse(any(r["belge_no"] == "GDF-T-1" for r in aralik))
        self.assertEqual(eksik_gider_faturasi_tamamla(
            belge_no="EVB-GD-T", fatura_tarihi=date(2026, 10, 31), cari_id=pid,
            tutar=Decimal("20000"), hizmet_id=mid, aciklama="maaş",
        ), "yazildi")
        self.assertEqual(eksik_gider_faturasi_tamamla(
            belge_no="EVB-GD-T", fatura_tarihi=date(2026, 10, 31), cari_id=pid,
            tutar=Decimal("20000"), hizmet_id=mid, aciklama="maaş",
        ), "var")
        ekim = GiderRaporService.kaynak_satirlari(date(2026, 10, 1), date(2026, 10, 31))
        gd = [r for r in ekim if r["belge_no"] == "EVB-GD-T"]
        self.assertEqual(len(gd), 1)
        self.assertEqual(gd[0]["net"], Decimal("20000.00"))
        self.assertEqual(gd[0]["cari_id"], pid)
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count(HizmetFaturasi.id)).where(
                HizmetFaturasi.fatura_no == "EVB-GD-T"
            )), 1)
            self.assertEqual(s.scalar(select(func.count(CariIslem.id))), once_ci)
            self.assertEqual(s.scalar(select(func.count(FinansHareketi.id))), once_fh)
            bos = HizmetKarti(
                hizmet_kodu="BOS", hizmet_adi="Belirsiz", hizmet_turu="GIDER",
                gider_sinifi="", aktif=True,
            )
            s.add(bos)
            s.flush()
            bos_id = int(bos.id)
        with self.assertRaises(ValueError):
            eksik_gider_faturasi_tamamla(
                belge_no="EVB-GD-BOS", fatura_tarihi=date(2026, 10, 31), cari_id=pid,
                tutar=Decimal("10"), hizmet_id=bos_id,
            )


if __name__ == "__main__":
    unittest.main()
