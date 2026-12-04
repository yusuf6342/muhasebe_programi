"""Tedarikçi/Kurum arama kapsamı ve KK taksit planı alanları."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from database.cari_service import CariService
from database.database import get_session
from database.finans_service import FinansService
from database.models.cari import Cari
from tests.stok_test_ortami import StokOrtami


class TedarikciKurumAramaTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("kk_ted_kurum")
        with get_session() as s:
            s.add(
                Cari(
                    cari_kodu="TED-KK1",
                    unvan="Test Tedarikci KK",
                    cari_turu="Tedarikçi",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="SGK-KK1",
                    unvan="Sosyal Guvenlik Kurumu Test",
                    cari_turu="Resmi Kurumlar",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="VD-KK1",
                    unvan="Buyukcekmece Vergi Dairesi",
                    cari_turu="Resmi Kurumlar",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="MUS-KK1",
                    unvan="Mehmet Musteri",
                    cari_turu="Müşteri",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="PER-KK1",
                    unvan="Mehmet Personel",
                    cari_turu="Personel",
                    aktif=True,
                )
            )
            s.flush()
            self.musteri_id = s.scalar(select(Cari.id).where(Cari.cari_kodu == "MUS-KK1"))
            s.commit()

    def tearDown(self):
        self.ort.kapat()

    def test_filtre_tedarikci_ve_kurum_dahil_musteri_haric(self):
        kayitlar = CariService.aktif_cariler(cari_turu="Tedarikçi/Kurum")
        kodlar = {c.cari_kodu for c in kayitlar}
        self.assertIn("TED-KK1", kodlar)
        self.assertIn("SGK-KK1", kodlar)
        self.assertIn("VD-KK1", kodlar)
        self.assertNotIn("MUS-KK1", kodlar)

    def test_arama_ascii_buyukcekmece_ve_sgk(self):
        from cari_arama_alani import cari_ara

        vd = cari_ara("buyukcekmece", "Tedarikçi/Kurum", min_harf=1)
        self.assertTrue(any("VD-KK1" == (c.cari_kodu or "") for c in vd), vd)
        sgk = cari_ara("SGK", "Tedarikçi/Kurum", min_harf=1)
        self.assertTrue(any("SGK-KK1" == (c.cari_kodu or "") for c in sgk), sgk)
        sgk2 = cari_ara("Sosyal Guvenlik", "Tedarikçi/Kurum", min_harf=1)
        self.assertTrue(any("SGK-KK1" == (c.cari_kodu or "") for c in sgk2), sgk2)

    def test_evrak_aramasi_tum_turleri_bulur(self):
        from cari_arama_alani import cari_ara

        kodlar = {c.cari_kodu for c in cari_ara("mehmet", "EVRAK", min_harf=1)}
        self.assertIn("MUS-KK1", kodlar)
        self.assertIn("PER-KK1", kodlar)
        self.assertNotIn("MUS-KK1", {c.cari_kodu for c in cari_ara("mehmet", "Tedarikçi/Kurum", min_harf=1)})
        kurum = {c.cari_kodu for c in cari_ara("sgk", "EVRAK", min_harf=1)}
        self.assertIn("SGK-KK1", kurum)

    def test_musteriye_kk_odeme_borc_yonu_ve_tek_hareket(self):
        from database.models.cari import CariIslem
        from database.models.finans import BankaKarti, FinansHesabi, KrediKartiTanimi

        with get_session() as s:
            banka = BankaKarti(banka_adi="Deniz", aktif=True)
            s.add(banka)
            s.flush()
            hesap = FinansHesabi(
                hesap_adi="Deniz KK", hesap_turu="BANKA", alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=banka.id, aktif=True,
            )
            s.add(hesap)
            s.flush()
            kart = KrediKartiTanimi(
                banka_karti_id=banka.id, kart_adi="Şahsi", hesap_kesim_gunu=1,
                son_odeme_gunu=10, kart_limiti=Decimal("50000"), aktif=True, bagli_hesap_id=hesap.id,
            )
            s.add(kart)
            s.commit()
            banka_id, kart_id = banka.id, kart.id
        ilk = FinansService.kredi_karti_odeme(
            banka_id, kart_id, self.musteri_id, date(2026, 10, 18), "6972",
            cekim_turu="TAKSITLI", taksit_sayisi=4,
        )
        self.assertEqual(len(ilk["plan"]), 4)
        self.assertEqual(sum(p["anapara"] for p in ilk["plan"]), Decimal("6972.00"))
        with get_session() as s:
            satirlar = list(s.scalars(select(CariIslem).where(CariIslem.belge_no == ilk["belge_no"])).all())
        self.assertEqual(len(satirlar), 1)
        self.assertEqual(satirlar[0].cari_id, self.musteri_id)
        self.assertEqual(satirlar[0].borc, Decimal("6972.00"))
        self.assertEqual(satirlar[0].alacak, Decimal("0"))
        ted_id = None
        with get_session() as s:
            ted_id = s.scalar(select(Cari.id).where(Cari.cari_kodu == "TED-KK1"))
        FinansService.kredi_karti_odeme(
            banka_id, kart_id, ted_id, date(2026, 10, 18), "6972",
            cekim_turu="TAKSITLI", taksit_sayisi=4, belge_no=ilk["belge_no"],
        )
        with get_session() as s:
            satirlar = list(s.scalars(select(CariIslem).where(CariIslem.belge_no == ilk["belge_no"])).all())
        self.assertEqual(len(satirlar), 1)
        self.assertEqual(satirlar[0].cari_id, ted_id)

    def test_taksit_plani_alanlari(self):
        plan = FinansService.kk_taksit_plani(
            date(2026, 9, 1), 3, Decimal("100.00")
        )
        self.assertEqual(len(plan), 3)
        self.assertEqual(sum(p["tutar"] for p in plan), Decimal("100.00"))
        for p in plan:
            self.assertIn("yansima_tarihi", p)
            self.assertIn("anapara", p)
            self.assertIn("faiz_ucret", p)
            self.assertEqual(p["faiz_ucret"], Decimal("0.00"))


if __name__ == "__main__":
    unittest.main()
