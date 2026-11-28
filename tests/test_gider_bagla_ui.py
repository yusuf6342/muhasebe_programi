"""Gider Bağla UI — form açma / butonlar (yazımsız) + izole kayıt/liste/sil özeti.

DNM_D2 canlıya yazmaz.
"""
from __future__ import annotations

import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal as D

from sqlalchemy import select

from tests.stok_test_ortami import StokOrtami
from database.database import get_session
from database.models.finans import BankaKarti, FinansHesabi, GiderFisi, KrediKartiTanimi
from database.models.hizmet import HizmetKarti
from database import gider_kart_odeme_service as gk
from database.finans_service import FinansService
from database.gider_kart_odeme_service import gider_fisi_silme_ozeti


ISLEM = date(2026, 10, 31)
K1 = date(2026, 11, 5)


class GiderBaglaUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.root.destroy()
        except tk.TclError:
            pass

    def setUp(self):
        self.ort = StokOrtami("gider_bagla_ui")
        with get_session() as s:
            banka = BankaKarti(banka_adi="TestBanka", sube="Merkez", aktif=True)
            s.add(banka)
            s.flush()
            mev = FinansHesabi(
                hesap_adi="Mevduat", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                banka_karti_id=banka.id, acilis_bakiyesi=D("100000"), aktif=True,
            )
            kk = FinansHesabi(
                hesap_adi="KK", hesap_turu="BANKA", alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=banka.id, acilis_bakiyesi=D("0"), aktif=True,
            )
            s.add_all([mev, kk])
            s.flush()
            kart = KrediKartiTanimi(
                banka_karti_id=banka.id, kart_adi="Test Kart",
                hesap_kesim_gunu=5, son_odeme_gunu=15, aktif=True,
            )
            h = HizmetKarti(
                hizmet_kodu="G1", hizmet_adi="Test Gider", hizmet_turu="GIDER", aktif=True
            )
            s.add_all([kart, h])
            s.flush()
            self.banka_id = banka.id
            self.kart_id = kart.id
            self.hizmet_id = h.id

    def tearDown(self):
        self.ort.kapat()

    def test_form_gider_butonlari_gorunur_yazimsiz(self):
        from finans_ui import KrediKartiOdemeDialog

        dlg = KrediKartiOdemeDialog(self.root, self.banka_id, kredi_karti_id=self.kart_id)
        self.root.update_idletasks()
        self.assertTrue(dlg.winfo_exists())
        self.assertEqual(dlg._gider_modu, "YOK")
        self.assertEqual(str(dlg._btn_gider_olustur.cget("text")), "Gider Oluştur")
        self.assertEqual(str(dlg._btn_gider_bagla.cget("text")), "Mevcut Gidere Bağla")
        dlg._gider_modu = "OLUSTUR"
        dlg._gider_taslak = {"hizmet_id": self.hizmet_id}
        self.assertEqual(dlg._gider_modu, "OLUSTUR")
        dlg.destroy()

    def test_taksit_satirindan_duzenleme_formu_gider_olustur_acik(self):
        """KKO-…-T1 → ana ödeme; gider yokken düzenleme formu + Gider Oluştur (yazımsız)."""
        from database.models.finans import FinansHareketi, KrediKartiOdeme, KrediKartiOdemeTaksit
        from finans_ui import KrediKartiOdemeDialog

        with get_session() as s:
            kk = s.scalar(
                select(FinansHesabi).where(
                    FinansHesabi.banka_karti_id == self.banka_id,
                    FinansHesabi.alt_hesap_turu == "KREDI_KARTI",
                )
            )
            ko = KrediKartiOdeme(
                belge_no="KKO-UI-0009",
                tarih=date(2026, 10, 26),
                vade_tarihi=date(2026, 10, 26),
                banka_karti_id=self.banka_id,
                kredi_karti_id=self.kart_id,
                cari_id=0,
                cekim_turu="TEK_CEKIM",
                taksit_sayisi=1,
                tutar=D("299.85"),
                aciklama="sgk işlem ücreti",
                durum="AÇIK",
                kaynak_turu="CARI",
            )
            s.add(ko)
            s.flush()
            s.add(
                KrediKartiOdemeTaksit(
                    odeme_id=ko.id,
                    taksit_no=1,
                    tutar=D("299.85"),
                    durum="KARTA_ISLENDI",
                    vade_tarihi=date(2026, 10, 26),
                    kk_hareket_belge_no="KKO-UI-0009-T1",
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=kk.id,
                    tarih=date(2026, 10, 26),
                    hareket_turu="KK ÖDEME",
                    belge_no="KKO-UI-0009-T1",
                    tutar=D("299.85"),
                    aciklama="sgk",
                )
            )

        dlg = KrediKartiOdemeDialog(self.root, odeme_belge_no="KKO-UI-0009-T1")
        self.root.update_idletasks()
        self.assertTrue(dlg.winfo_exists())
        self.assertEqual(dlg._odeme_belge_no, "KKO-UI-0009")
        self.assertEqual(dlg._gider_modu, "YOK")
        self.assertEqual(str(dlg._btn_gider_olustur.cget("state")), "normal")
        self.assertIn("299", (dlg.tutar.get() or "").replace(",", "."))
        self.assertEqual(dlg.tarih.get(), "26.10.2026")
        self.assertIn("sgk", (dlg.aciklama.get() or "").lower())
        dlg.destroy()

    def test_kayit_liste_sil_ozeti_vazgec(self):
        sonuc = gk.kart_ile_ode(
            istek_anahtari="ui-test-bagla-1",
            kredi_karti_id=self.kart_id,
            islem_tarihi=ISLEM,
            gider_tutari=D("5000"),
            plan=gk.esit_taslak(self.kart_id, K1, 1, "5000"),
            faiz_durumu=gk.FAIZSIZ,
            hizmet_id=self.hizmet_id,
            kaynak={"tur": gk.KAYNAK_GIDER_FISI},
            aciklama="UI test",
        )
        liste = FinansService.gider_evraklari_listele()
        self.assertTrue(any(s["belge_no"] == sonuc["gider_fisi"] for s in liste))
        with get_session() as s:
            fis = s.scalar(select(GiderFisi).where(GiderFisi.belge_no == sonuc["gider_fisi"]))
            fis_id = int(fis.id)
        ozet = gider_fisi_silme_ozeti(fis_id)
        self.assertEqual(ozet["bagli_odeme"], sonuc["kart_odeme"])
        # Vazgeç: silme çağrılmadı
        with get_session() as s:
            self.assertNotEqual(s.get(GiderFisi, fis_id).durum, "IPTAL")


if __name__ == "__main__":
    unittest.main()
