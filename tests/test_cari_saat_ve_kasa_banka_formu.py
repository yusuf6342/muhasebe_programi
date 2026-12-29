"""Cari virman / KKC işlem saati ve kasa-banka fiş formu. Yalnız geçici test veritabanı."""

from __future__ import annotations

import tkinter as tk
import unittest
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select

from database import giris_ozet_service as go
from database.cari_service import CariService
from database.database import get_session
from database.finans_service import FinansService
from database.islem_saati import BILINMIYOR, ZAMAN_CELISKI, bugun_istanbul, saat_metni
from database.kk_cekimi_service import KkCekimiService
from database.models.cari import Cari, CariIslem
from database.models.finans import FinansHareketi, FinansHesabi
from tests import test_uzlasma_net_cari as _uz

D = Decimal


class CariSaatVeKasaBankaFormTest(unittest.TestCase):
    def setUp(self):
        _uz._kurulum(self)
        self.bugun = bugun_istanbul()
        self.dun = self.bugun - timedelta(days=1)
        with get_session() as s:
            m2 = Cari(cari_kodu="M002", unvan="İKİNCİ MÜŞTERİ", cari_turu="Müşteri")
            s.add(m2)
            s.flush()
            self.musteri2_id = m2.id
            self.banka_hesap_id = s.scalar(
                select(FinansHesabi.id).where(FinansHesabi.hesap_adi == self.mevduat_adi)
            )

    def tearDown(self):
        _uz._sokum(self)

    def _bacak_saatleri(self, belge_no, tur):
        with get_session() as s:
            return list(
                s.scalars(
                    select(CariIslem.islem_saati).where(
                        CariIslem.belge_no == belge_no,
                        CariIslem.islem_turu == tur,
                    )
                )
            )

    def _bakiye(self, hesap_id):
        h = FinansService.hesap_getir(hesap_id)
        return FinansService.bakiye(h)

    def test_yeni_virman_ve_kkc_ayni_saati_yazar(self):
        kaynak, hedef = CariService.virman_yap(
            self.musteri_id, self.musteri2_id, self.bugun, D("250"), "saat"
        )
        self.assertTrue(kaynak.islem_saati)
        self.assertEqual(kaynak.islem_saati, hedef.islem_saati)
        self.assertEqual(len(kaynak.islem_saati), 8)
        liste = CariService.virman_listele()
        self.assertEqual(liste[0]["islem_saati"], kaynak.islem_saati)
        self.assertEqual(CariService.virman_getir(kaynak.belge_no)["islem_saati"], kaynak.islem_saati)

        fis = KkCekimiService.kaydet(
            self.musteri_id, self.tedarikci_id, self.bugun, D("12600"), "İŞBANK", 1, "çekim"
        )
        saatler = self._bacak_saatleri(fis["belge_no"], "KK Çekimi")
        self.assertEqual(len(saatler), 2)
        self.assertTrue(saatler[0])
        self.assertEqual(saatler[0], saatler[1])
        self.assertEqual(KkCekimiService.getir(fis["belge_no"])["islem_saati"], saatler[0])
        with get_session() as s:
            finans = list(s.scalars(select(FinansHareketi.id)))
        self.assertEqual(finans, [])

    def test_duzenleme_ilk_saati_korur_gecmis_bos_kalir(self):
        kaynak, _hedef = CariService.virman_yap(
            self.musteri_id, self.musteri2_id, self.bugun, D("80"), "ilk"
        )
        ilk = kaynak.islem_saati
        CariService.virman_guncelle(
            kaynak.belge_no, self.musteri_id, self.musteri2_id, self.bugun, D("80"), "sonra"
        )
        self.assertEqual(self._bacak_saatleri(kaynak.belge_no, "Cari Virman"), [ilk, ilk])

        fis = KkCekimiService.kaydet(
            self.musteri_id, self.tedarikci_id, self.bugun, D("40"), "BANKA", 1, "ilk"
        )
        ilk_kk = KkCekimiService.getir(fis["belge_no"])["islem_saati"]
        KkCekimiService.kaydet(
            self.musteri_id, self.tedarikci_id, self.bugun, D("40"), "BANKA", 1, "açıklama",
            belge_no=fis["belge_no"],
        )
        self.assertEqual(self._bacak_saatleri(fis["belge_no"], "KK Çekimi"), [ilk_kk, ilk_kk])
        KkCekimiService.kaydet(
            self.musteri_id, self.tedarikci_id, self.bugun, D("55"), "BANKA", 1, "tutar",
            belge_no=fis["belge_no"],
        )
        self.assertEqual(self._bacak_saatleri(fis["belge_no"], "KK Çekimi"), [ilk_kk, ilk_kk])

        eski, _ = CariService.virman_yap(
            self.musteri_id, self.musteri2_id, self.dun, D("10"), "eski"
        )
        self.assertIsNone(eski.islem_saati)
        eski_kk = KkCekimiService.kaydet(
            self.musteri_id, self.tedarikci_id, self.dun, D("12"), "BANKA", 1, "eski"
        )
        self.assertEqual(self._bacak_saatleri(eski_kk["belge_no"], "KK Çekimi"), [None, None])

    def test_aktarim_ve_celiski_saat_uydurmaz(self):
        kaynak, _ = CariService.virman_yap(
            self.musteri_id,
            self.musteri2_id,
            self.bugun,
            D("15"),
            "aktar",
            belge_no="VRM-AKTAR-SAAT",
            islem_saati=None,
        )
        self.assertIsNone(kaynak.islem_saati)
        with get_session() as s:
            bacaklar = list(
                s.scalars(
                    select(CariIslem).where(
                        CariIslem.belge_no == kaynak.belge_no,
                        CariIslem.islem_turu == "Cari Virman",
                    )
                )
            )
            bacaklar[0].islem_saati = "09:10:11"
            bacaklar[1].islem_saati = "09:10:12"
        self.assertEqual(CariService.virman_getir(kaynak.belge_no)["islem_saati"], ZAMAN_CELISKI)
        self.assertEqual(saat_metni(ZAMAN_CELISKI), ZAMAN_CELISKI)
        self.assertEqual(saat_metni(None), BILINMIYOR)
        self.assertEqual(saat_metni("00:00:00"), "00:00:00")

    def test_rapor_yeni_saati_ve_bilinmeyeni_ayirir(self):
        kaynak, _ = CariService.virman_yap(
            self.musteri_id, self.musteri2_id, self.bugun, D("70"), "rapor"
        )
        fis = KkCekimiService.kaydet(
            self.musteri_id, self.tedarikci_id, self.bugun, D("12600"), "İŞBANK", 1, "rapor"
        )
        with get_session() as s:
            for islem in s.scalars(
                select(CariIslem).where(CariIslem.belge_no == fis["belge_no"])
            ):
                islem.islem_saati = None
        go.onbellegi_temizle()
        with get_session() as s:
            bolum = go.tahsilat_bolumu(go._Baglam(s, self.bugun, self.bugun, None), None)
        virman = next(x for x in bolum["virmanlar"] if x["belge_no"] == kaynak.belge_no)
        mus = next(x for x in bolum["mus_ted"] if x["belge_no"] == fis["belge_no"])
        self.assertEqual(virman["islem_saati"], kaynak.islem_saati)
        self.assertIsNone(mus["islem_saati"])
        self.assertEqual(mus["tutar"], D("12600.00"))
        self.assertTrue(mus.get("belge_id"))
        toplam = bolum["toplam"]["bugun"]["tutar"]
        self.assertEqual(toplam, D("12600.00"))
        self.assertEqual(virman["tutar"], D("70.00"))

    def test_kasa_banka_formlari_tam_acilir_ve_bakiye(self):
        from finans_ui import (
            BankadanCekilenDialog,
            KasadanBankayaYatirDialog,
            KasalarArasiVirmanDialog,
        )

        try:
            root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(str(e))
        root.withdraw()
        try:
            for olcek in (1.0, 1.25):
                root.tk.call("tk", "scaling", olcek)
                dlg = KasadanBankayaYatirDialog(root)
                dlg.update_idletasks()
                self.assertTrue(dlg.winfo_exists())
                for ad in ("tarih", "kasa", "banka", "hesap", "tutar"):
                    self.assertTrue(hasattr(dlg, ad), ad)
                dugmeler = [
                    w.cget("text")
                    for w in dlg.winfo_children()
                    if w.winfo_class() == "TFrame"
                    for w in w.winfo_children()
                    if w.winfo_class() == "TButton"
                ]
                self.assertIn("Kaydet", dugmeler)
                self.assertIn("İptal", dugmeler)
                dlg.destroy()
            bnc = BankadanCekilenDialog(root)
            self.assertTrue(hasattr(bnc, "banka") and hasattr(bnc, "kasa") and hasattr(bnc, "tutar"))
            bnc.destroy()
            kvr = KasalarArasiVirmanDialog(root, kaynak_kasa_id=self.kasa_id)
            self.assertTrue(hasattr(kvr, "kaynak") and hasattr(kvr, "hedef") and hasattr(kvr, "tutar"))
            kvr.destroy()

            once_kasa = self._bakiye(self.kasa_id)
            once_banka = self._bakiye(self.banka_hesap_id)
            no = FinansService.kasadan_bankaya_yatan(
                self.kasa_id, self.banka_hesap_id, self.bugun, D("1000"), istek_anahtari="kby-saat-1"
            )
            self.assertEqual(self._bakiye(self.kasa_id), once_kasa - D("1000"))
            self.assertEqual(self._bakiye(self.banka_hesap_id), once_banka + D("1000"))
            self.assertEqual(self._bakiye(self.kasa_id) + self._bakiye(self.banka_hesap_id), once_kasa + once_banka)

            mevcut = KasadanBankayaYatirDialog(root, belge_no=no)
            self.assertTrue(mevcut.winfo_exists())
            self.assertEqual(mevcut.tutar.get(), "1000.00")
            self.assertEqual(mevcut._kasa_map.get(mevcut.kasa.get()), self.kasa_id)
            self.assertEqual(mevcut._hesap_map.get(mevcut.hesap.get()), self.banka_hesap_id)
            mevcut.destroy()

            FinansService.kasadan_bankaya_yatan(
                self.kasa_id, self.banka_hesap_id, self.bugun, D("1200"), belge_no=no
            )
            self.assertEqual(self._bakiye(self.kasa_id), once_kasa - D("1200"))
            self.assertEqual(self._bakiye(self.banka_hesap_id), once_banka + D("1200"))
            with get_session() as s:
                adet = len(list(s.scalars(select(FinansHareketi.id).where(FinansHareketi.belge_no == no))))
            self.assertEqual(adet, 2)

            with get_session() as s:
                kasa = s.get(FinansHesabi, self.kasa_id)
                kasa.aktif = False
            pasif = KasadanBankayaYatirDialog(root, belge_no=no)
            self.assertEqual(pasif._kasa_map.get(pasif.kasa.get()), self.kasa_id)
            self.assertIn("pasif", pasif.kasa.get())
            pasif.destroy()
            with get_session() as s:
                s.get(FinansHesabi, self.kasa_id).aktif = True

            once_kasa2 = self._bakiye(self.kasa_id)
            bnc_no = FinansService.bankadan_nakit_cekilen(
                self.banka_hesap_id, self.kasa_id, self.bugun, D("100")
            )
            self.assertTrue(bnc_no)
            self.assertEqual(self._bakiye(self.kasa_id), once_kasa2 + D("100"))
            with get_session() as s:
                k2 = FinansHesabi(hesap_adi="TEST KASA 2", hesap_turu="KASA", acilis_bakiyesi=D("0"))
                s.add(k2)
                s.flush()
                k2_id = k2.id
            kasa_toplam = self._bakiye(self.kasa_id) + self._bakiye(k2_id)
            FinansService.kasalar_arasi_virman(self.kasa_id, k2_id, self.bugun, D("50"))
            self.assertEqual(self._bakiye(self.kasa_id) + self._bakiye(k2_id), kasa_toplam)
        finally:
            root.destroy()

    def test_form_kurulum_hatasi_yarim_pencere_birakmaz(self):
        from finans_ui import KasadanBankayaYatirDialog

        try:
            root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(str(e))
        root.withdraw()
        once = 0
        with get_session() as s:
            once = len(list(s.scalars(select(FinansHareketi.id))))
        try:
            with patch("finans_ui.FinansService.hesaplar", side_effect=RuntimeError("kurulum denemesi")):
                with patch("finans_ui.messagebox.showerror") as err:
                    dlg = KasadanBankayaYatirDialog(root)
                    err.assert_called()
            self.assertFalse(dlg.winfo_exists())
            self.assertIsNone(root.grab_current())
            with get_session() as s:
                self.assertEqual(len(list(s.scalars(select(FinansHareketi.id)))), once)
            yeniden = KasadanBankayaYatirDialog(root)
            self.assertTrue(yeniden.winfo_exists())
            self.assertTrue(hasattr(yeniden, "tutar"))
            yeniden.destroy()
        finally:
            root.destroy()

    def test_yetkisiz_kayit_reddedilir(self):
        from database.access import AccessError
        from database.session_manager import oturum

        with self.assertRaises(ValueError):
            FinansService.kasadan_bankaya_yatan(
                self.kasa_id, self.banka_hesap_id, self.bugun, D("0")
            )
        oturum.set_user(
            user_id=2,
            kullanici_adi="satis",
            ad_soyad="Satış",
            role_kod="SATIS",
            role_ad="Satış",
            permissions=set(),
        )
        with self.assertRaises(AccessError):
            FinansService.kasadan_bankaya_yatan(
                self.kasa_id, self.banka_hesap_id, self.bugun, D("10")
            )


if __name__ == "__main__":
    unittest.main()
