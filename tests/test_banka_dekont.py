"""Banka borç/alacak dekontu — izole SQLite; canlı D2'ye yazılmaz."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from database.banka_dekont_service import BankaDekontService
from database.database import get_session
from database.finans_service import FinansService
from database.kredi_karti_ekstre_service import KrediKartiEkstreService
from database.models.finans import (
    BankaBorcAlacakDekont,
    BankaKarti,
    FinansHareketi,
    FinansHesabi,
    KrediKartiEkstre,
    KrediKartiOdeme,
    KrediKartiOdemeTaksit,
    KrediKartiTanimi,
)
from database.models.firma import Firma
from database.models.genel_muhasebe import HesapPlani, MuhasebeFisi
from database.models.hizmet import HizmetHareketi, HizmetKarti
from tests.stok_test_ortami import StokOrtami

GUN = date(2026, 12, 20)


class BankaDekontTest(unittest.TestCase):
    def setUp(self):
        self.ortam = StokOrtami("banka_dekont")
        BankaDekontService.ensure_schema()
        with get_session() as s:
            firma_id = s.scalar(select(Firma.id).order_by(Firma.id))
            self.banka_mh = self._hesap(s, firma_id, "102.01.0001", "Banka", "Aktif")
            self.kart_mh = self._hesap(s, firma_id, "309.01.0001", "Kart borcu", "Pasif")
            self.gider_mh = self._hesap(s, firma_id, "770.01.0001", "Gider", "Gider")
            self.gelir_mh = self._hesap(s, firma_id, "600.01.0001", "Gelir", "Gelir")
            banka = BankaKarti(banka_adi="Test Banka")
            s.add(banka)
            s.flush()
            mevduat = FinansHesabi(
                hesap_adi="Test Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=banka.id,
                para_birimi="TRY",
                muhasebe_hesap_id=self.banka_mh,
                aktif=True,
            )
            usd = FinansHesabi(
                hesap_adi="Test USD",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=banka.id,
                para_birimi="USD",
                muhasebe_hesap_id=self.banka_mh,
                aktif=True,
            )
            kart_hesap = FinansHesabi(
                hesap_adi="Test Kart",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=banka.id,
                para_birimi="TRY",
                muhasebe_hesap_id=self.kart_mh,
                aktif=True,
            )
            s.add_all([mevduat, usd, kart_hesap])
            s.flush()
            kk = KrediKartiTanimi(
                banka_karti_id=banka.id,
                kart_adi="Test Kart",
                bagli_hesap_id=kart_hesap.id,
                para_birimi="TRY",
                hesap_kesim_gunu=15,
                son_odeme_gunu=25,
            )
            s.add(kk)
            s.flush()
            ekstre = KrediKartiEkstre(
                kredi_karti_id=kk.id,
                kesim_tarihi=date(2026, 12, 15),
                donem_baslangic=date(2026, 11, 16),
                donem_bitis=date(2026, 12, 15),
                son_odeme_tarihi=date(2026, 12, 25),
                toplam_borc=Decimal("36.66"),
                odenen=Decimal("0"),
                kalan=Decimal("36.66"),
                para_birimi="TRY",
                kesin=True,
            )
            diger = KrediKartiEkstre(
                kredi_karti_id=kk.id,
                kesim_tarihi=date(2026, 11, 15),
                donem_baslangic=date(2026, 10, 16),
                donem_bitis=date(2026, 11, 15),
                son_odeme_tarihi=date(2026, 11, 25),
                toplam_borc=Decimal("10.00"),
                odenen=Decimal("0"),
                kalan=Decimal("10.00"),
                para_birimi="TRY",
                kesin=True,
            )
            s.add_all([ekstre, diger])
            for belge, tarih, tutar in (
                ("KKO-D1", date(2026, 12, 10), Decimal("36.66")),
                ("KKO-D2", date(2026, 11, 10), Decimal("10.00")),
            ):
                odeme = KrediKartiOdeme(
                    belge_no=belge,
                    tarih=tarih,
                    vade_tarihi=tarih,
                    banka_karti_id=banka.id,
                    kredi_karti_id=kk.id,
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
                        ekstre_kesim_tarihi=date(tarih.year, tarih.month, 15),
                    )
                )
            gider = HizmetKarti(
                hizmet_kodu="GDK1",
                hizmet_adi="Dekont gider",
                hizmet_turu="GIDER",
                gider_sinifi="FINANS_MALI",
                muhasebe_gider_kodu="770.01.0001",
                aktif=True,
            )
            gelir = HizmetKarti(
                hizmet_kodu="GLK1",
                hizmet_adi="Dekont gelir",
                hizmet_turu="GELIR",
                muhasebe_gelir_kodu="600.01.0001",
                aktif=True,
            )
            eslemesiz = HizmetKarti(
                hizmet_kodu="GDK2",
                hizmet_adi="Eşlemesiz",
                hizmet_turu="GIDER",
                aktif=True,
            )
            s.add_all([gider, gelir, eslemesiz])
            s.flush()
            self.mevduat_id = int(mevduat.id)
            self.usd_id = int(usd.id)
            self.kart_hesap_id = int(kart_hesap.id)
            self.kk_id = int(kk.id)
            self.ekstre_id = int(ekstre.id)
            self.diger_ekstre_id = int(diger.id)
            self.gider_id = int(gider.id)
            self.gelir_id = int(gelir.id)
            self.eslemesiz_id = int(eslemesiz.id)
        KrediKartiEkstreService.ekstreleri_hesapla(kredi_karti_id=self.kk_id, yaz=True)
        with get_session() as s:
            self.ekstre_id = int(
                s.scalar(
                    select(KrediKartiEkstre.id).where(
                        KrediKartiEkstre.kredi_karti_id == self.kk_id,
                        KrediKartiEkstre.kesim_tarihi == date(2026, 12, 15),
                    )
                )
            )
            self.diger_ekstre_id = int(
                s.scalar(
                    select(KrediKartiEkstre.id).where(
                        KrediKartiEkstre.kredi_karti_id == self.kk_id,
                        KrediKartiEkstre.kesim_tarihi == date(2026, 11, 15),
                    )
                )
            )

    def tearDown(self):
        self.ortam.kapat()

    @staticmethod
    def _hesap(session, firma_id, kod, ad, tur):
        h = HesapPlani(
            firma_id=firma_id,
            hesap_kodu=kod,
            hesap_adi=ad,
            hesap_turu=tur,
            hesap_seviyesi=3,
            aktif=True,
        )
        session.add(h)
        session.flush()
        return int(h.id)

    def _veri(self, **kw):
        veri = {
            "tur": "BORC",
            "finans_hesap_id": self.mevduat_id,
            "hizmet_id": self.gelir_id,
            "tarih": GUN,
            "tutar": Decimal("36.66"),
            "aciklama": "Test dekont",
            "istek_anahtari": kw.pop("istek_anahtari", "istek-1"),
        }
        veri.update(kw)
        return veri

    def test_gelir_hesabi_zorunlu_ve_eslemesiz_red(self):
        with self.assertRaises(ValueError):
            BankaDekontService.kaydet(self._veri(hizmet_id=self.eslemesiz_id))
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(BankaBorcAlacakDekont)), 0)

    def test_mevduat_borc_dekontu_geliri_artirir_ve_dengeli(self):
        sonuc = BankaDekontService.kaydet(self._veri())
        with get_session() as s:
            hesap = s.get(FinansHesabi, self.mevduat_id)
            hesap.hareketler  # yükle
            self.assertEqual(FinansService.bakiye(hesap), Decimal("36.66"))
            fis = s.get(MuhasebeFisi, s.get(BankaBorcAlacakDekont, sonuc["id"]).muhasebe_fis_id)
            self.assertEqual(fis.toplam_borc, fis.toplam_alacak)
            self.assertEqual(fis.toplam_borc, Decimal("36.66"))
        self.assertEqual(
            BankaDekontService.gelir_etkisi_tl(date(2026, 12, 1), date(2026, 12, 31)),
            Decimal("36.66"),
        )

    def test_kart_borc_dekontu_yalniz_secili_ekstreyi_kapatir(self):
        once = None
        with get_session() as s:
            hesap = s.get(FinansHesabi, self.kart_hesap_id)
            once = FinansService.bakiye(hesap)
        BankaDekontService.kaydet(
            self._veri(
                finans_hesap_id=self.kart_hesap_id,
                hizmet_id=self.gelir_id,
                ekstre_id=self.ekstre_id,
                istek_anahtari="kart-1",
            )
        )
        with get_session() as s:
            hesap = s.get(FinansHesabi, self.kart_hesap_id)
            self.assertEqual(
                FinansService.kart_borc_yonu("BANKA BORÇ DEKONTU", self.kart_hesap_id),
                -1,
            )
            self.assertEqual(abs(FinansService.bakiye(hesap) - once), Decimal("36.66"))
            self.assertEqual(s.get(KrediKartiEkstre, self.ekstre_id).kalan, Decimal("0.00"))
            self.assertEqual(s.get(KrediKartiEkstre, self.diger_ekstre_id).kalan, Decimal("10.00"))
            banka_hareket = s.scalar(
                select(func.count()).select_from(FinansHareketi).where(
                    FinansHareketi.hesap_id == self.mevduat_id
                )
            )
            self.assertEqual(banka_hareket, 0)

    def test_alacak_dekontu_gideri_artirir(self):
        BankaDekontService.kaydet(
            self._veri(tur="ALACAK", hizmet_id=self.gider_id, istek_anahtari="alacak-1")
        )
        with get_session() as s:
            hesap = s.get(FinansHesabi, self.mevduat_id)
            self.assertEqual(FinansService.bakiye(hesap), Decimal("-36.66"))
            hh = s.scalar(select(HizmetHareketi).where(HizmetHareketi.hizmet_id == self.gider_id))
            self.assertEqual(hh.isaret, 1)

    def test_ters_yon_ve_asim_kapatilamaz(self):
        with self.assertRaises(ValueError):
            BankaDekontService.kaydet(
                self._veri(
                    tur="ALACAK",
                    finans_hesap_id=self.kart_hesap_id,
                    hizmet_id=self.gider_id,
                    ekstre_id=self.ekstre_id,
                    istek_anahtari="ters",
                )
            )
        with self.assertRaises(ValueError):
            BankaDekontService.kaydet(
                self._veri(
                    finans_hesap_id=self.kart_hesap_id,
                    ekstre_id=self.ekstre_id,
                    tutar=Decimal("36.67"),
                    istek_anahtari="asim",
                )
            )

    def test_ayni_anahtar_tekrar_ve_farkli_icerik(self):
        ilk = BankaDekontService.kaydet(self._veri())
        tekrar = BankaDekontService.kaydet(self._veri())
        self.assertTrue(tekrar["mevcut"])
        self.assertEqual(ilk["id"], tekrar["id"])
        with self.assertRaises(ValueError):
            BankaDekontService.kaydet(self._veri(tutar=Decimal("10.00")))
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(BankaBorcAlacakDekont)), 1)

    def test_sonradan_eslestirme_ikinci_etki_uretmez(self):
        sonuc = BankaDekontService.kaydet(
            self._veri(
                finans_hesap_id=self.kart_hesap_id,
                tutar=Decimal("36.66"),
                istek_anahtari="genel",
            )
        )
        with get_session() as s:
            once = s.scalar(select(func.count()).select_from(FinansHareketi))
        BankaDekontService.eslestir(sonuc["id"], self.ekstre_id, Decimal("36.66"), surum=1)
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(FinansHareketi)), once)
            self.assertEqual(s.get(KrediKartiEkstre, self.ekstre_id).kalan, Decimal("0.00"))
        BankaDekontService.eslestirmeyi_kaldir(sonuc["id"], surum=2)
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(FinansHareketi)), once)
            self.assertGreater(s.get(KrediKartiEkstre, self.ekstre_id).kalan, Decimal("0"))

    def test_guncelle_iptal_ve_kalici_sil(self):
        sonuc = BankaDekontService.kaydet(self._veri(tutar=Decimal("10.00")))
        BankaDekontService.guncelle(
            sonuc["id"],
            self._veri(tutar=Decimal("12.00"), aciklama="Düzeltme"),
            surum=1,
        )
        with get_session() as s:
            hesap = s.get(FinansHesabi, self.mevduat_id)
            self.assertEqual(FinansService.bakiye(hesap), Decimal("12.00"))
            d = s.get(BankaBorcAlacakDekont, sonuc["id"])
            self.assertEqual(d.surum, 2)
        BankaDekontService.iptal(sonuc["id"], "vazgeçildi", surum=2)
        with get_session() as s:
            hesap = s.get(FinansHesabi, self.mevduat_id)
            self.assertEqual(FinansService.bakiye(hesap), Decimal("0.00"))
        BankaDekontService.iptal(sonuc["id"], "vazgeçildi", surum=3)
        BankaDekontService.kalici_sil(sonuc["id"], surum=3)
        with get_session() as s:
            self.assertIsNone(s.get(BankaBorcAlacakDekont, sonuc["id"]))
            self.assertIsNotNone(s.get(FinansHesabi, self.mevduat_id))
            self.assertIsNotNone(s.get(HizmetKarti, self.gelir_id))
            hesap = s.get(FinansHesabi, self.mevduat_id)
            self.assertEqual(FinansService.bakiye(hesap), Decimal("0.00"))
        with self.assertRaises(ValueError):
            BankaDekontService.kaydet(self._veri(tutar=Decimal("10.00")))

    def test_doviz_kursuz_tamamlanmaz(self):
        with self.assertRaises(ValueError):
            BankaDekontService.kaydet(
                self._veri(finans_hesap_id=self.usd_id, tutar=Decimal("5.00"), istek_anahtari="usd")
            )
        sonuc = BankaDekontService.kaydet(
            self._veri(
                finans_hesap_id=self.usd_id,
                tutar=Decimal("5.00"),
                kur=Decimal("40"),
                istek_anahtari="usd2",
            )
        )
        with get_session() as s:
            d = s.get(BankaBorcAlacakDekont, sonuc["id"])
            self.assertEqual(d.tl_karsiligi, Decimal("200.00"))
            fis = s.get(MuhasebeFisi, d.muhasebe_fis_id)
            self.assertEqual(fis.toplam_borc, Decimal("200.00"))

    def test_bir_kurus_kalan_kapanir(self):
        BankaDekontService.kaydet(
            self._veri(
                finans_hesap_id=self.kart_hesap_id,
                ekstre_id=self.ekstre_id,
                tutar=Decimal("36.65"),
                istek_anahtari="kismi",
            )
        )
        with get_session() as s:
            self.assertEqual(s.get(KrediKartiEkstre, self.ekstre_id).kalan, Decimal("0.01"))


if __name__ == "__main__":
    unittest.main()
