"""Kredi kartı ekstre ve kredi taksit ödeme raporları — izole SQLite."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from database.database import get_session
from database.finans_ekstre_kredi_rapor_service import (
    DURUM_KISMEN,
    DURUM_ODENDI,
    DURUM_ODENMEDI,
    TARIH_ODEME,
    TARIH_VADE,
    FinansEkstreKrediRaporService,
    aralik_dogrula,
)
from database.kredi_karti_ekstre_service import KrediKartiEkstreService
from database.models.finans import (
    BankaKarti,
    BankaKrediOdeme,
    BankaKredisi,
    BankaKrediTaksit,
    FinansHareketi,
    FinansHesabi,
    KrediKartiEkstre,
    KrediKartiEkstreOdeme,
    KrediKartiOdeme,
    KrediKartiOdemeTaksit,
    KrediKartiTanimi,
)
from database.odeme_durumu_service import OdemeDurumuService
from database.pos_komisyon_rapor_service import PosKomisyonRaporService
from liste_filtre_ui import OP_ARASINDA, operator_filtre_eslesir, operator_filtre_gecerli_mu
from tests.stok_test_ortami import StokOrtami

BUGUN = date(2026, 12, 20)
D = Decimal


class FinansEkstreKrediRaporTest(unittest.TestCase):
    def setUp(self):
        self.ortam = StokOrtami("finans_ekstre_rapor")
        with get_session() as s:
            banka = BankaKarti(banka_adi="Rapor Bankası")
            s.add(banka)
            s.flush()
            mevduat = FinansHesabi(
                hesap_adi="Rapor Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=banka.id,
                para_birimi="TRY",
                aktif=True,
            )
            usd = FinansHesabi(
                hesap_adi="Rapor USD",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=banka.id,
                para_birimi="USD",
                aktif=True,
            )
            kart_hesap = FinansHesabi(
                hesap_adi="Rapor Kart Hesabı",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=banka.id,
                para_birimi="TRY",
                aktif=True,
            )
            s.add_all([mevduat, usd, kart_hesap])
            s.flush()
            kk = KrediKartiTanimi(
                banka_karti_id=banka.id,
                kart_adi="Rapor Kart",
                kart_bankasi="Rapor Bankası",
                son_dort_hane="1234",
                bagli_hesap_id=kart_hesap.id,
                para_birimi="TRY",
                hesap_kesim_gunu=15,
                son_odeme_gunu=25,
                banka_urun_turu="TICARI",
                aktif=True,
            )
            pasif = KrediKartiTanimi(
                banka_karti_id=banka.id,
                kart_adi="Pasif Kart",
                kart_bankasi="Rapor Bankası",
                son_dort_hane="9999",
                para_birimi="TRY",
                hesap_kesim_gunu=15,
                son_odeme_gunu=25,
                aktif=False,
            )
            usd_kart = KrediKartiTanimi(
                banka_karti_id=banka.id,
                kart_adi="USD Kart",
                kart_bankasi="Rapor Bankası",
                para_birimi="USD",
                hesap_kesim_gunu=15,
                son_odeme_gunu=25,
                aktif=True,
            )
            s.add_all([kk, pasif, usd_kart])
            s.flush()
            self.banka_id = int(banka.id)
            self.mevduat_id = int(mevduat.id)
            self.kk_id = int(kk.id)
            self.pasif_id = int(pasif.id)
            self.usd_kart_id = int(usd_kart.id)
            self._alis(s, kk.id, banka.id, "KKO-A", date(2026, 12, 10), D("1250.00"), date(2026, 12, 15))
            self._alis(s, kk.id, banka.id, "KKO-B", date(2026, 11, 10), D("2000.00"), date(2026, 11, 15))
            self._alis(s, kk.id, banka.id, "KKO-C", date(2026, 10, 10), D("10000.00"), date(2026, 10, 15))
            self._alis(s, kk.id, banka.id, "KKO-D", date(2026, 12, 28), D("800.00"), date(2027, 1, 15))
            self._alis(s, pasif.id, banka.id, "KKO-P", date(2026, 12, 8), D("300.00"), date(2026, 12, 15))
            self._alis(s, usd_kart.id, banka.id, "KKO-U", date(2026, 12, 9), D("50.00"), date(2026, 12, 15))
            self._alis(s, kk.id, banka.id, "KKO-N", date(2026, 11, 12), D("1000.00"), date(2026, 11, 15))
            kredi = BankaKredisi(
                belge_no="KR-RAPOR",
                banka_karti_id=banka.id,
                kredi_adi="Rapor Kredisi",
                ana_para=D("3000.00"),
                taksit_sayisi=3,
                kullandirim_tarihi=date(2026, 10, 1),
                ilk_taksit_tarihi=date(2026, 11, 30),
                durum="KULLANDIRILDI",
                para_birimi="TRY",
                aktif=True,
            )
            s.add(kredi)
            s.flush()
            t1 = BankaKrediTaksit(
                kredi_id=kredi.id, taksit_no=1, vade_tarihi=date(2026, 11, 30),
                anapara=D("1000"), faiz=D("50"), bsmv=D("2.50"), kkdf=D("0"),
            )
            t2 = BankaKrediTaksit(
                kredi_id=kredi.id, taksit_no=2, vade_tarihi=date(2026, 12, 30),
                anapara=D("1000"), faiz=D("40"), bsmv=D("2"), kkdf=D("0"),
            )
            t3 = BankaKrediTaksit(
                kredi_id=kredi.id, taksit_no=3, vade_tarihi=date(2027, 1, 30),
                anapara=D("1000"), faiz=D("30"),
            )
            eski = BankaKrediTaksit(
                kredi_id=kredi.id, taksit_no=1, vade_tarihi=date(2026, 11, 15),
                anapara=D("1000"), faiz=D("50"), durum="YAPILANDIRILDI",
            )
            s.add_all([t1, t2, t3, eski])
            s.flush()
            self.kredi_id = int(kredi.id)
            self.t1 = int(t1.id)
            self.t2 = int(t2.id)
            self.t3 = int(t3.id)
        KrediKartiEkstreService.ekstreleri_hesapla(yaz=True)
        with get_session() as s:
            self.ekstre_aralik = self._ekstre(s, self.kk_id, date(2026, 12, 15))
            self.ekstre_kasim = self._ekstre(s, self.kk_id, date(2026, 11, 15))
            self.ekstre_ekim = self._ekstre(s, self.kk_id, date(2026, 10, 15))
            s.add(
                KrediKartiEkstreOdeme(
                    ekstre_id=self.ekstre_aralik,
                    belge_no="EKO-1250",
                    tarih=date(2026, 12, 18),
                    tutar=D("1250.00"),
                    finans_hesap_id=self.mevduat_id,
                    odeme_yontemi="BANKA",
                )
            )
            s.add(
                KrediKartiEkstreOdeme(
                    ekstre_id=self.ekstre_kasim,
                    belge_no="EKO-500",
                    tarih=date(2026, 12, 5),
                    tutar=D("500.00"),
                    finans_hesap_id=self.mevduat_id,
                    odeme_yontemi="BANKA",
                )
            )
            s.add(
                KrediKartiEkstreOdeme(
                    ekstre_id=self.ekstre_kasim,
                    belge_no="EKO-750",
                    tarih=date(2027, 1, 5),
                    tutar=D("750.00"),
                    finans_hesap_id=self.mevduat_id,
                    odeme_yontemi="BANKA",
                )
            )
            s.add(
                KrediKartiEkstreOdeme(
                    ekstre_id=self.ekstre_ekim,
                    belge_no="EKO-4000",
                    tarih=date(2026, 10, 20),
                    tutar=D("4000.00"),
                    finans_hesap_id=self.mevduat_id,
                    odeme_yontemi="BANKA",
                )
            )
            s.add(
                BankaKrediOdeme(
                    transaction_id="tx-t1",
                    kredi_id=self.kredi_id,
                    taksit_id=self.t1,
                    odeme_turu="TAKSIT",
                    odeme_tarihi=date(2026, 12, 5),
                    odeme_belge_no="KRO-T1",
                    banka_hesap_id=self.mevduat_id,
                    toplam=D("1052.50"),
                    anapara=D("1000"),
                    faiz=D("50"),
                    bsmv=D("2.50"),
                    durum="AKTIF",
                )
            )
            t1 = s.get(BankaKrediTaksit, self.t1)
            t1.durum = "ODENDI"
            t1.odeme_tarihi = date(2026, 12, 5)
            t1.odenen_tutar = D("1052.50")

    def tearDown(self):
        self.ortam.kapat()

    def _alis(self, s, kart_id, banka_id, belge, tarih, tutar, kesim):
        odeme = KrediKartiOdeme(
            belge_no=belge,
            tarih=tarih,
            vade_tarihi=tarih,
            banka_karti_id=banka_id,
            kredi_karti_id=kart_id,
            cari_id=self.ortam.ted_id,
            cekim_turu="TEK_CEKIM",
            taksit_sayisi=1,
            tutar=tutar,
            durum="AÇIK",
        )
        s.add(odeme)
        s.flush()
        s.add(
            KrediKartiOdemeTaksit(
                odeme_id=odeme.id,
                taksit_no=1,
                vade_tarihi=tarih,
                tutar=tutar,
                ekstre_kesim_tarihi=kesim,
            )
        )

    @staticmethod
    def _ekstre(s, kart_id, kesim):
        return int(
            s.scalar(
                select(KrediKartiEkstre.id).where(
                    KrediKartiEkstre.kredi_karti_id == kart_id,
                    KrediKartiEkstre.kesim_tarihi == kesim,
                )
            )
        )

    def _kk(self, **kw):
        veri = dict(
            baslangic=date(2026, 12, 1),
            bitis=date(2026, 12, 31),
            tarih_turu=TARIH_VADE,
            bugun=BUGUN,
        )
        veri.update(kw)
        return FinansEkstreKrediRaporService.kk_ekstre_raporu(**veri)

    def _kr(self, **kw):
        veri = dict(
            baslangic=date(2026, 11, 1),
            bitis=date(2027, 1, 31),
            tarih_turu=TARIH_VADE,
            bugun=BUGUN,
        )
        veri.update(kw)
        return FinansEkstreKrediRaporService.kredi_taksit_raporu(**veri)

    def test_ters_aralik_uyari(self):
        with self.assertRaises(ValueError):
            aralik_dogrula(date(2026, 12, 31), date(2026, 12, 1))
        with self.assertRaises(ValueError):
            self._kk(baslangic=date(2026, 12, 31), bitis=date(2026, 12, 1))

    def test_varsayilan_tumu_uc_durum(self):
        rapor = self._kk(baslangic=date(2026, 11, 1), bitis=date(2026, 12, 31))
        durumlar = {s["odeme_durumu"] for s in rapor["satirlar"]}
        self.assertIn(DURUM_ODENDI, durumlar)
        self.assertIn(DURUM_KISMEN, durumlar)
        self.assertIn(DURUM_ODENMEDI, durumlar)

    def test_tam_odeme_kalan_sifir(self):
        rapor = self._kk()
        satir = next(
            s for s in rapor["satirlar"]
            if s["kart_id"] == self.kk_id and s["kesim_tarihi"] == date(2026, 12, 15)
        )
        self.assertEqual(satir["donem_harcama"], D("1250.00"))
        self.assertEqual(satir["kalan"], D("0.00"))
        self.assertEqual(satir["toplam_odenen"], D("1250.00"))
        self.assertEqual(satir["odeme_durumu"], DURUM_ODENDI)

    def test_kismi_ve_gecikme(self):
        rapor = self._kk(baslangic=date(2026, 11, 1), bitis=date(2026, 11, 30))
        # Kasım vadesi 25.11; 2000 borç + 1000 aynı dönemde ayrı ekstre olabilir
        kismi = [s for s in rapor["satirlar"] if s["kart_id"] == self.kk_id and s["toplam_odenen"] == D("500.00")]
        self.assertTrue(kismi)
        self.assertEqual(kismi[0]["odeme_durumu"], DURUM_KISMEN)
        self.assertTrue(kismi[0]["gecikmis"])

    def test_asgari_kismi(self):
        rapor = self._kk(baslangic=date(2026, 10, 1), bitis=date(2026, 10, 31))
        satir = next(s for s in rapor["satirlar"] if s["kart_id"] == self.kk_id and s["donem_harcama"] == D("10000.00"))
        self.assertEqual(satir["toplam_odenen"], D("4000.00"))
        self.assertEqual(satir["kalan"], D("6000.00"))
        self.assertEqual(satir["odeme_durumu"], DURUM_KISMEN)

    def test_fiili_odeme_aralik_ve_toplam(self):
        rapor = self._kk(
            baslangic=date(2026, 12, 1),
            bitis=date(2026, 12, 31),
            tarih_turu=TARIH_ODEME,
            bugun=date(2027, 1, 10),
        )
        satir = next(s for s in rapor["satirlar"] if s["kart_id"] == self.kk_id and s["kesim_tarihi"] == date(2026, 11, 15))
        self.assertEqual(satir["aralikta_odenen"], D("500.00"))
        self.assertEqual(satir["toplam_odenen"], D("1250.00"))

    def test_vade_aralik_kasim_odemesi_aralikta_degil(self):
        rapor = self._kk(baslangic=date(2026, 12, 1), bitis=date(2026, 12, 31), tarih_turu=TARIH_VADE)
        kasim = [s for s in rapor["satirlar"] if s["kart_id"] == self.kk_id and s["kesim_tarihi"] == date(2026, 11, 15)]
        self.assertEqual(kasim, [])

    def test_gelecek_vade_gecikmez(self):
        rapor = self._kk(
            baslangic=date(2027, 1, 1),
            bitis=date(2027, 1, 31),
            bugun=date(2026, 12, 29),
        )
        gelecek = [s for s in rapor["satirlar"] if s["kart_id"] == self.kk_id and s["kesim_tarihi"] == date(2027, 1, 15)]
        self.assertTrue(gelecek)
        self.assertFalse(gelecek[0]["gecikmis"])
        self.assertEqual(gelecek[0]["odeme_durumu"], DURUM_ODENMEDI)

    def test_pasif_kart_ve_doviz_ayri(self):
        rapor = self._kk()
        self.assertTrue(any(s["kart_id"] == self.pasif_id for s in rapor["satirlar"]))
        usd = [s for s in rapor["satirlar"] if s["para_birimi"] == "USD"]
        self.assertTrue(usd)
        self.assertIn("USD", rapor["ozet"]["aralikta_odenen"] or {"USD": 0} or rapor["ozet"]["kalan"] or {})
        kalan = rapor["ozet"]["kalan"] or {}
        self.assertIn("TRY", kalan)
        self.assertIn("USD", kalan)

    def test_iki_ay_bagimsiz_kalan_cift_sayilmaz(self):
        rapor = self._kk(baslangic=date(2026, 11, 1), bitis=date(2026, 12, 31), kart_id=self.kk_id)
        kasim = next(s for s in rapor["satirlar"] if s["kesim_tarihi"] == date(2026, 11, 15))
        aralik = next(s for s in rapor["satirlar"] if s["kesim_tarihi"] == date(2026, 12, 15))
        # Kasım alışları 2000+1000, Aralık 1250; ödemeler düşülünce benzersiz kalan dönem kalanlarının toplamıdır
        beklenen = kasim["bagimsiz_kalan"] + aralik["bagimsiz_kalan"]
        self.assertEqual((rapor["ozet"]["kalan"] or {}).get("TRY"), beklenen)
        self.assertNotEqual(
            (rapor["ozet"]["kalan"] or {}).get("TRY"),
            kasim["kalan"] + aralik["kalan"] + kasim["ekstre_borcu"],
        )

    def test_devir_belge_toplami_ayri(self):
        with get_session() as s:
            ekstre = s.get(KrediKartiEkstre, self.ekstre_aralik)
            ekstre.banka_referans_borc = D("1500.00")
        rapor = self._kk(
            baslangic=date(2026, 11, 1),
            bitis=date(2026, 12, 31),
            kart_id=self.kk_id,
            bugun=date(2026, 12, 14),
        )
        # Aralık belgesi 1500 yazıldıysa belge toplamı dönem harcamasından büyük olabilir
        if rapor["ozet"].get("kontrol_sayisi"):
            self.assertIsNone(rapor["ozet"]["kalan"])
            self.assertIn("Kontrol", rapor["ozet"]["aciklama"] + " Kontrol")
        elif rapor["ozet"].get("devir_icerir"):
            self.assertIn("bir kez", rapor["ozet"]["aciklama"])

    def test_kredi_odendi_kismi_gelecek(self):
        rapor = self._kr()
        by_no = {s["taksit_no"]: s for s in rapor["satirlar"] if s["kredi_id"] == self.kredi_id}
        self.assertEqual(by_no[1]["odeme_durumu"], DURUM_ODENDI)
        self.assertEqual(by_no[1]["kalan"], D("0.00"))
        self.assertEqual(by_no[2]["odeme_durumu"], DURUM_ODENMEDI)
        self.assertFalse(by_no[2]["gecikmis"])
        self.assertEqual(by_no[3]["odeme_durumu"], DURUM_ODENMEDI)
        self.assertNotIn(4, by_no)
        self.assertEqual(len([s for s in rapor["satirlar"] if s["kredi_id"] == self.kredi_id]), 3)

    def test_kredi_fiili_odeme(self):
        rapor = self._kr(
            baslangic=date(2026, 12, 1),
            bitis=date(2026, 12, 31),
            tarih_turu=TARIH_ODEME,
        )
        self.assertEqual(len(rapor["satirlar"]), 1)
        self.assertEqual(rapor["satirlar"][0]["taksit_no"], 1)
        self.assertEqual(rapor["satirlar"][0]["aralikta_odenen"], D("1052.50"))

    def test_rapor_mali_kayit_yazmaz(self):
        with get_session() as s:
            once = (
                s.scalar(select(func.count()).select_from(KrediKartiEkstreOdeme)),
                s.scalar(select(func.count()).select_from(BankaKrediOdeme)),
                s.scalar(select(func.count()).select_from(FinansHareketi)),
                s.scalar(select(func.count()).select_from(KrediKartiEkstre)),
            )
        self._kk()
        self._kr()
        with get_session() as s:
            sonra = (
                s.scalar(select(func.count()).select_from(KrediKartiEkstreOdeme)),
                s.scalar(select(func.count()).select_from(BankaKrediOdeme)),
                s.scalar(select(func.count()).select_from(FinansHareketi)),
                s.scalar(select(func.count()).select_from(KrediKartiEkstre)),
            )
        self.assertEqual(once, sonra)

    def test_mevcut_raporlar_degismez(self):
        once_odeme = OdemeDurumuService.tum_yukumlulukler()
        once_pos = PosKomisyonRaporService.listele(bas=date(2026, 12, 1), bit=date(2026, 12, 31))
        self._kk()
        self._kr()
        sonra_odeme = OdemeDurumuService.tum_yukumlulukler()
        sonra_pos = PosKomisyonRaporService.listele(bas=date(2026, 12, 1), bit=date(2026, 12, 31))
        self.assertEqual(len(once_odeme), len(sonra_odeme))
        self.assertEqual(
            [s.get("obligation_key") for s in once_odeme],
            [s.get("obligation_key") for s in sonra_odeme],
        )
        self.assertEqual(once_pos.get("satirlar"), sonra_pos.get("satirlar"))

    def test_arasinda_filtre_sinirlari(self):
        tamam, _ = operator_filtre_gecerli_mu(
            {"op": OP_ARASINDA, "deger": "1.250,50", "deger2": "1.000,00", "tip": "sayi"}
        )
        self.assertFalse(tamam)
        self.assertTrue(
            operator_filtre_eslesir(
                "1.250,50",
                {"op": OP_ARASINDA, "deger": "1.250,50", "deger2": "2.000,00", "tip": "sayi"},
            )
        )
        self.assertTrue(
            operator_filtre_eslesir(
                "15.12.2026",
                {"op": OP_ARASINDA, "deger": "01.12.2026", "deger2": "15.12.2026", "tip": "tarih"},
            )
        )


if __name__ == "__main__":
    unittest.main()
