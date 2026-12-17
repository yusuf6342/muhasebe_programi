"""Banka hareketleri birleşik okuma modeli — canlı firmaya yazmaz."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal as D

from sqlalchemy import func, select

from database.banka_hareketleri_service import (
    BankaHareketleriService as S,
    islem_turu_ayristir,
    kolon_filtre_uygun,
    sahiplik_etiket,
    sirala_satirlar,
    tamamen_sil_yolu,
)
from database.database import get_session
from database.finans_service import FinansService
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi
from liste_filtre_ui import OP_ARASINDA, OP_ICERIR, TIP_METIN, TIP_SAYI, TIP_TARIH
from tests.stok_test_ortami import StokOrtami


class TurEslemeTest(unittest.TestCase):
    def test_havale_ayri_kirilim(self):
        self.assertEqual(islem_turu_ayristir("ALINAN HAVALE")[1], "Alınan Havale")
        self.assertEqual(islem_turu_ayristir("GÖNDERİLEN HAVALE")[1], "Gönderilen Havale")

    def test_banka_giris_kanitsiz_eft_degil(self):
        g, a, k = islem_turu_ayristir("BANKA GİRİŞ")
        self.assertEqual(g, "Banka Giriş/Çıkış")
        self.assertEqual(a, "Tür ayrıntısı belirtilmemiş")
        self.assertEqual(k, "BANKA GİRİŞ")

    def test_giris_otomatik_gelir_degil(self):
        self.assertEqual(FinansService.hareket_isareti("ALINAN HAVALE"), 1)
        self.assertEqual(FinansService.hareket_isareti("KREDİ KULLANDIRIM"), 1)
        grup, ayri, _ = islem_turu_ayristir("KREDİ KULLANDIRIM")
        self.assertEqual(grup, "Banka Kredisi")
        self.assertNotEqual(ayri, "Gelir Fişi")


class FiltreSiralaTest(unittest.TestCase):
    def _satir(self, **kw):
        taban = {
            "id": 1,
            "tarih": date(2026, 11, 8),
            "giris": D("3124.50"),
            "cikis": D("0"),
            "tutar": D("3124.50"),
            "cari": "İnşaat Ltd",
            "belge_no": "AHV-1",
            "ayrintili_tur": "Alınan Havale",
            "islem_grubu": "Havale",
            "yon": "Giriş",
            "para_birimi": "TRY",
            "plan_ayrintisi": False,
            "hesap_aktif": True,
        }
        taban.update(kw)
        return taban

    def test_tutar_arasinda_sinir_dahil(self):
        s = self._satir()
        f = {"giris": {"op": OP_ARASINDA, "deger": "3.124,50", "deger2": "3.124,50", "tip": TIP_SAYI}}
        self.assertTrue(kolon_filtre_uygun(s, f))
        f2 = {"giris": {"op": OP_ARASINDA, "deger": "1.000,00", "deger2": "3.124,49", "tip": TIP_SAYI}}
        self.assertFalse(kolon_filtre_uygun(s, f2))

    def test_sifir_bos_degil(self):
        s = self._satir(giris=D("0"), cikis=D("0"), tutar=D("0"))
        self.assertTrue(
            kolon_filtre_uygun(s, {"giris": {"op": "esit", "deger": "0", "tip": TIP_SAYI}})
        )
        self.assertFalse(
            kolon_filtre_uygun(s, {"giris": {"op": "bos", "deger": "", "tip": TIP_SAYI}})
        )

    def test_tarih_arasinda(self):
        s = self._satir(tarih=date(2026, 11, 8))
        f = {"tarih": {"op": OP_ARASINDA, "deger": "08.11.2026", "deger2": "08.11.2026", "tip": TIP_TARIH}}
        self.assertTrue(kolon_filtre_uygun(s, f))

    def test_turkce_icerir(self):
        s = self._satir(cari="İSTANBUL TİCARET")
        f = {"cari": {"op": OP_ICERIR, "deger": "istanbul", "tip": TIP_METIN}}
        self.assertTrue(kolon_filtre_uygun(s, f))

    def test_sayisal_siralama_metin_degil(self):
        a = self._satir(id=1, giris=D("9.00"), tutar=D("9.00"))
        b = self._satir(id=2, giris=D("10.00"), tutar=D("10.00"))
        sirali = sirala_satirlar([a, b], "giris", azalan=True)
        self.assertEqual(sirali[0]["id"], 2)

    def test_virman_ekonomik_net_notr(self):
        satirlar = [
            {
                "giris": D("0"), "cikis": D("100"), "komisyon": D("0"),
                "para_birimi": "TRY", "transfer_id": "VRM-1",
                "islem_grubu": "Virman", "kaynak_hareket_turu": "BANKA VİRMAN ÇIKIŞ",
            },
            {
                "giris": D("100"), "cikis": D("0"), "komisyon": D("0"),
                "para_birimi": "TRY", "transfer_id": "VRM-1",
                "islem_grubu": "Virman", "kaynak_hareket_turu": "BANKA VİRMAN GİRİŞ",
            },
            {
                "giris": D("50"), "cikis": D("0"), "komisyon": D("0"),
                "para_birimi": "TRY", "transfer_id": None,
                "islem_grubu": "Havale", "kaynak_hareket_turu": "ALINAN HAVALE",
            },
        ]
        oz = S._ozet_hesapla(satirlar)
        self.assertEqual(oz["net_pb"]["TRY"], "50.00")
        self.assertEqual(oz["ekonomik_net_pb"]["TRY"], "50.00")
        self.assertEqual(oz["adet"], 3)


class ListeServisTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("bh_liste")
        with get_session() as s:
            b1 = BankaKarti(banka_adi="QNB", aktif=True)
            s.add(b1)
            s.flush()
            h1 = FinansHesabi(
                hesap_adi="QNB Mevduat", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=b1.id, acilis_bakiyesi=D("0"), aktif=True, para_birimi="TRY",
            )
            h2 = FinansHesabi(
                hesap_adi="QNB POS", hesap_turu="BANKA", alt_hesap_turu="POS",
                banka_karti_id=b1.id, acilis_bakiyesi=D("0"), aktif=True, para_birimi="TRY",
            )
            kasa = FinansHesabi(
                hesap_adi="Kasa", hesap_turu="KASA", acilis_bakiyesi=D("0"), aktif=True,
            )
            s.add_all([h1, h2, kasa])
            s.flush()
            self.h1 = int(h1.id)
            s.add_all([
                FinansHareketi(
                    hesap_id=h1.id, tarih=date(2026, 10, 5), hareket_turu="ALINAN HAVALE",
                    belge_no="AHV-T1", tutar=D("3124.50"), para_birimi="TRY", aciklama="gelen",
                ),
                FinansHareketi(
                    hesap_id=h1.id, tarih=date(2026, 10, 6), hareket_turu="GÖNDERİLEN HAVALE",
                    belge_no="GHV-T1", tutar=D("100.00"), para_birimi="TRY", aciklama="giden",
                ),
                FinansHareketi(
                    hesap_id=h1.id, tarih=date(2026, 10, 7), hareket_turu="BANKA GİRİŞ",
                    belge_no="EVB-BN-1", tutar=D("20.00"), para_birimi="TRY", aciklama="evo",
                ),
                FinansHareketi(
                    hesap_id=h1.id, tarih=date(2026, 10, 8), hareket_turu="BANKA VİRMAN ÇIKIŞ",
                    belge_no="VRM-T1", tutar=D("40.00"), para_birimi="TRY",
                ),
                FinansHareketi(
                    hesap_id=h2.id, tarih=date(2026, 10, 8), hareket_turu="BANKA VİRMAN GİRİŞ",
                    belge_no="VRM-T1", tutar=D("40.00"), para_birimi="TRY",
                ),
                FinansHareketi(
                    hesap_id=kasa.id, tarih=date(2026, 10, 8), hareket_turu="KASA GİRİŞ",
                    belge_no="KASA-1", tutar=D("999.00"), para_birimi="TRY",
                ),
            ])
            s.flush()

    def tearDown(self):
        self.ort.kapat()

    def test_kasa_gelmez_ve_turler(self):
        with get_session() as s:
            once = s.scalar(select(func.count()).select_from(FinansHareketi))
        sonuc = S.listele(limit=None, aktif_hesap=None, plan_ayrintisi_dahil=True)
        belgeler = {r["belge_no"] for r in sonuc["satirlar"]}
        self.assertIn("AHV-T1", belgeler)
        self.assertNotIn("KASA-1", belgeler)
        ahv = next(r for r in sonuc["satirlar"] if r["belge_no"] == "AHV-T1")
        self.assertEqual(ahv["ayrintili_tur"], "Alınan Havale")
        self.assertEqual(ahv["yon"], "Giriş")
        evo = next(r for r in sonuc["satirlar"] if r["belge_no"] == "EVB-BN-1")
        self.assertEqual(evo["ayrintili_tur"], "Tür ayrıntısı belirtilmemiş")
        virman = [r for r in sonuc["satirlar"] if r["belge_no"] == "VRM-T1"]
        self.assertEqual(len(virman), 2)
        self.assertTrue(all(r["transfer_id"] == "VRM-T1" for r in virman))
        with get_session() as s:
            sonra = s.scalar(select(func.count()).select_from(FinansHareketi))
        self.assertEqual(once, sonra)

    def test_tutar_filtresi_tum_kume(self):
        sonuc = S.listele(tutar_min=D("3000"), tutar_max=D("3200"), limit=None, aktif_hesap=None)
        self.assertEqual(sonuc["toplam_adet"], 1)
        self.assertEqual(sonuc["satirlar"][0]["belge_no"], "AHV-T1")

    def test_plan_mali_toplama_girmez_ve_bakiye(self):
        with get_session() as s:
            s.add(FinansHareketi(
                hesap_id=self.h1, tarih=date(2026, 10, 9), hareket_turu="KK TAKSİT",
                belge_no="KKT-PLAN", tutar=D("500.00"), para_birimi="TRY",
            ))
            s.flush()
        sonuc = S.listele(hesap_idler=[self.h1], limit=None, aktif_hesap=None, plan_ayrintisi_dahil=True)
        self.assertTrue(any(r["belge_no"] == "KKT-PLAN" and r["plan_ayrintisi"] for r in sonuc["satirlar"]))
        self.assertEqual(sonuc["ozet"]["giris_pb"].get("TRY"), "3144.50")
        self.assertGreaterEqual(sonuc["ozet"]["plan_adet"], 1)
        bak = S.hesap_yuruyen_bakiye(self.h1, bitis=date(2026, 10, 31))
        # 3124,50 giriş − 100 havale − 40 virman çıkış; nötr taksit bakiyeyi değiştirmez
        self.assertEqual(bak["kapanis"], D("3004.50"))

    def test_valor_islem_tarihine_kopyalanmaz(self):
        from database.models.finans import PosValorKaydi

        with get_session() as s:
            hesap = s.get(FinansHesabi, self.h1)
            s.add(FinansHareketi(
                hesap_id=self.h1, tarih=date(2026, 10, 10), hareket_turu="POS TAHSİLAT",
                belge_no="POS-T1", tutar=D("80.00"), para_birimi="TRY",
            ))
            s.add(PosValorKaydi(
                banka_karti_id=int(hesap.banka_karti_id),
                pos_hesap_id=self.h1,
                kmh_hesap_id=self.h1,
                belge_no="POS-T1",
                tahsilat_tarihi=date(2026, 10, 10),
                islem_saati="14:05",
                valor_tarihi=date(2026, 10, 12),
                valor_saati="",
                kart_tipi="BANKA_KARTI",
                brut_tutar=D("80.00"),
                komisyon_orani=D("0"),
                komisyon_tutari=D("0"),
                net_tutar=D("80.00"),
            ))
            s.flush()
        sonuc = S.listele(hesap_idler=[self.h1], limit=None, aktif_hesap=None)
        pos = next(r for r in sonuc["satirlar"] if r["belge_no"] == "POS-T1")
        havale = next(r for r in sonuc["satirlar"] if r["belge_no"] == "AHV-T1")
        self.assertEqual(pos["yansima_tarihi"], date(2026, 10, 12))
        self.assertEqual(pos["islem_saati"], "14:05")
        self.assertIsNone(havale["yansima_tarihi"])
        self.assertNotEqual(havale.get("yansima_tarihi"), havale["tarih"])
        vade = S.listele(
            hesap_idler=[self.h1], limit=None, aktif_hesap=None,
            tarih_alani="yansima", tarih_bas=date(2026, 10, 12), tarih_bit=date(2026, 10, 12),
        )
        self.assertEqual([r["belge_no"] for r in vade["satirlar"]], ["POS-T1"])

    def test_sahiplik_cari_ve_grup_filtresi(self):
        from database.models.finans import GelirFisi
        from database.models.hizmet import HizmetKarti

        with get_session() as s:
            s.get(FinansHesabi, self.h1).hesap_adi = "QNB Şirket Mevduat"
            hz = HizmetKarti(
                hizmet_kodu="GL-BH", hizmet_adi="Faiz", hizmet_turu="GELIR",
                rapor_ana_grup="FINANS", rapor_alt_grup="FAIZ",
            )
            s.add(hz)
            s.flush()
            s.add(GelirFisi(
                belge_no="GLF-T1", tarih=date(2026, 10, 11), islem_turu="FAIZ_GELIRI",
                tutar=D("15.00"), finans_hesap_id=self.h1, hizmet_id=int(hz.id),
                para_birimi="TRY", durum="AÇIK",
            ))
            s.add(FinansHareketi(
                hesap_id=self.h1, tarih=date(2026, 10, 11), hareket_turu="GELİR FİŞİ",
                belge_no="GLF-T1", tutar=D("15.00"), para_birimi="TRY",
            ))
            s.flush()
        self.assertEqual(sahiplik_etiket("QNB Şirket Mevduat"), "Şirket")
        self.assertEqual(sahiplik_etiket("Vakıf Şahsi Kart"), "Şahıs")
        self.assertEqual(sahiplik_etiket("QNB Mevduat"), "Belirtilmemiş")
        sirket = S.listele(
            hesap_idler=[self.h1], limit=None, aktif_hesap=None, sahiplikler=["Şirket"],
        )
        self.assertTrue(sirket["satirlar"])
        self.assertTrue(all(r["sahiplik"] == "Şirket" for r in sirket["satirlar"]))
        grup = S.listele(
            hesap_idler=[self.h1], limit=None, aktif_hesap=None,
            gelir_gruplari=["FINANS"], grupsuz_dahil=False,
        )
        self.assertEqual([r["belge_no"] for r in grup["satirlar"]], ["GLF-T1"])
        self.assertEqual(grup["satirlar"][0]["gelir_grup"], "FINANS")
        self.assertEqual(tamamen_sil_yolu("AHV-T1"), "banka_fis")
        self.assertEqual(tamamen_sil_yolu("EVB-BN-1"), "evb")
        self.assertEqual(tamamen_sil_yolu("RAY-1"), "yok")


if __name__ == "__main__":
    unittest.main()
