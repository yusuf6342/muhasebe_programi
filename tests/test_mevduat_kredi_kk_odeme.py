"""Mevduat/KMH Evraklar — Kredi Ödemesi / Kredi Kartı Ödemesi (UI bağlama + önseçim).

Gerçek firmaya yazmaz; izole StokOrtami. Yeni ödeme motoru yok — mevcut
``taksit_ode`` / ``KkEkstreOdemeDialog`` yeniden kullanılır.
"""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import MagicMock, patch

from database.banka_kredi_service import BankaKrediService
from database.database import get_session
from database.finans_service import FinansService
from database.kredi_karti_ekstre_service import KrediKartiEkstreService as E
from database.models.finans import (
    BankaKarti,
    BankaKredisi,
    BankaKrediTaksit,
    FinansHesabi,
    KrediKartiTanimi,
)
from kk_ekstre_ui import KkEkstreOdemeDialog
from tests.stok_test_ortami import StokOrtami
from tests.test_gider_kart_odeme import bugun

BUGUN = date(2026, 10, 12)
K1 = date(2026, 10, 7)


class MevduatKrediKkOdemeTest(unittest.TestCase):
    def setUp(self):
        self.ort = StokOrtami("mev_kredi_kk")
        with get_session() as s:
            b1 = BankaKarti(banka_adi="Akbank", sube="Merkez", aktif=True)
            b2 = BankaKarti(banka_adi="Enpara", sube="Online", aktif=True)
            s.add_all([b1, b2])
            s.flush()
            mev1 = FinansHesabi(
                hesap_adi="Akbank Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT",
                banka_karti_id=b1.id,
                acilis_bakiyesi=D("1000000"),
                aktif=True,
            )
            kred1 = FinansHesabi(
                hesap_adi="Akbank Krediler",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDILER",
                banka_karti_id=b1.id,
                acilis_bakiyesi=D("0"),
                aktif=True,
            )
            mev2 = FinansHesabi(
                hesap_adi="Enpara Vadesiz",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT",
                banka_karti_id=b2.id,
                acilis_bakiyesi=D("500000"),
                aktif=True,
            )
            kk_h = FinansHesabi(
                hesap_adi="Akbank KK",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=b1.id,
                acilis_bakiyesi=D("0"),
                aktif=True,
            )
            kk2_h = FinansHesabi(
                hesap_adi="Enpara KK",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=b2.id,
                acilis_bakiyesi=D("0"),
                aktif=True,
            )
            s.add_all([mev1, kred1, mev2, kk_h, kk2_h])
            s.flush()
            kart1 = KrediKartiTanimi(
                banka_karti_id=b1.id,
                kart_adi="AXESS",
                son_dort_hane="1111",
                hesap_kesim_gunu=7,
                son_odeme_gunu=12,
                kart_limiti=D("50000"),
                aktif=True,
            )
            kart2 = KrediKartiTanimi(
                banka_karti_id=b2.id,
                kart_adi="Maximum",
                son_dort_hane="2222",
                hesap_kesim_gunu=7,
                son_odeme_gunu=12,
                kart_limiti=D("30000"),
                aktif=True,
            )
            s.add_all([kart1, kart2])
            s.flush()
            kredi = BankaKredisi(
                banka_karti_id=b1.id,
                bagli_hesap_id=kred1.id,
                belge_no="KR-TEST-001",
                kredi_adi="İşletme Kredisi",
                kredi_turu="ISLETME",
                ana_para=D("12000"),
                toplam_faiz=D("600"),
                toplam_masraf=D("0"),
                taksit_sayisi=2,
                kullandirim_tarihi=BUGUN - timedelta(days=30),
                ilk_taksit_tarihi=BUGUN,
                odeme_hesap_turu="MEVDUAT",
                durum="KULLANDIRILDI",
                aktif=True,
            )
            s.add(kredi)
            s.flush()
            t1 = BankaKrediTaksit(
                kredi_id=kredi.id,
                taksit_no=1,
                vade_tarihi=BUGUN,
                anapara=D("6000"),
                faiz=D("300"),
                masraf=D("0"),
                durum="BEKLIYOR",
            )
            t2 = BankaKrediTaksit(
                kredi_id=kredi.id,
                taksit_no=2,
                vade_tarihi=BUGUN + timedelta(days=30),
                anapara=D("6000"),
                faiz=D("300"),
                masraf=D("0"),
                durum="BEKLIYOR",
            )
            s.add_all([t1, t2])
            s.flush()
            self.banka1_id = int(b1.id)
            self.banka2_id = int(b2.id)
            self.mev1_id = int(mev1.id)
            self.mev2_id = int(mev2.id)
            self.kredi_id = int(kredi.id)
            self.taksit1_id = int(t1.id)
            self.kart1_id = int(kart1.id)
            self.kart2_id = int(kart2.id)
            self.ted_id = self.ort.ted_id

    def tearDown(self):
        self.ort.kapat()

    def test_evraklar_dugme_metinleri(self):
        """MevduatIslemleriDialog Evraklar listesinde iki yeni düğme kodu vardır."""
        import finans_ui as fu

        # Kaynak kodda düğme metinleri sabit
        from pathlib import Path

        src = Path(fu.__file__).read_text(encoding="utf-8")
        self.assertIn('"Kredi Ödemesi"', src)
        self.assertIn('"Kredi Kartı Ödemesi"', src)
        self.assertIn("def _kredi_odeme_ac", src)
        self.assertIn("def _kk_odeme_ac", src)

    def test_ayni_banka_kredi_taksit_ode_mevduattan(self):
        """Aynı banka kredisi — seçili mevduattan taksit_ode çıkış yazar."""
        BankaKrediService.schema_hazirla()
        once = FinansService.isletme_bakiyesi(FinansService.hesap_getir(self.mev1_id))
        sonuc = BankaKrediService.taksit_ode(
            taksit_id=self.taksit1_id,
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev1_id,
            transaction_id="tx-mev-kredi-1",
        )
        self.assertTrue(sonuc.get("odeme_belge_no"))
        sonra = FinansService.isletme_bakiyesi(FinansService.hesap_getir(self.mev1_id))
        self.assertEqual(D(str(once)) - D(str(sonuc["toplam"])), D(str(sonra)))
        # Mükerrer aynı transaction_id
        tekrar = BankaKrediService.taksit_ode(
            taksit_id=self.taksit1_id,
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev1_id,
            transaction_id="tx-mev-kredi-1",
        )
        self.assertEqual(tekrar.get("odeme_belge_no"), sonuc.get("odeme_belge_no"))

    def test_kismi_odeme_sonra_iptal_borc_acar(self):
        BankaKrediService.schema_hazirla()
        BankaKrediService.taksit_ode(
            taksit_id=self.taksit1_id,
            odeme_tarihi=BUGUN,
            banka_hesap_id=self.mev1_id,
            toplam_odeme=D("1000"),
            odeme_turu="KISMI",
            transaction_id="tx-mev-kismi",
        )
        odemeler = BankaKrediService.odeme_listesi(taksit_id=self.taksit1_id)
        aktif = [o for o in odemeler if (o.get("durum") or "") == "AKTIF"]
        self.assertTrue(aktif)
        BankaKrediService.odeme_iptal(odeme_id=aktif[0]["id"], neden="test iptal")
        det = FinansService.banka_kredi_taksit_detay(self.taksit1_id)
        self.assertIn(
            (det.get("durum") or "").upper(),
            {"BEKLIYOR", "KISMEN_ODENDI", "YAKLASIYOR", "VADESI_GECTI"},
        )
        self.assertGreater(D(str(det.get("kalan") or 0)), D("0"))

    def test_kk_dialog_finans_hesap_id_onsecimi(self):
        """Mevduat ekranından gelen finans_hesap_id combobox'ta seçili olmalı."""
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka1_id,
                self.kart1_id,
                self.ted_id,
                date(2026, 9, 20),
                D("10000"),
                cekim_turu="TEK_CEKIM",
                taksit_sayisi=1,
            )
            ekstre = next(
                h
                for h in E.ekstreleri_hesapla(bugun=BUGUN, kredi_karti_id=self.kart1_id)
                if h["kesim_tarihi"] == K1
            )
            detay = E.ekstre_detay(int(ekstre["ekstre_id"]))

        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        try:
            with patch("database.access.yetki_var", return_value=True):
                dlg = KkEkstreOdemeDialog(
                    root, detay, yenile_cb=None, finans_hesap_id=self.mev1_id
                )
            try:
                self.assertEqual(dlg._yontem.get(), "BANKA")
                self.assertGreaterEqual(dlg.hesap.current(), 0)
                self.assertEqual(dlg._hesaplar[dlg.hesap.current()][0], self.mev1_id)
                # Çapraz: Enpara mevduatı önseçili
                dlg.destroy()
                dlg = KkEkstreOdemeDialog(
                    root, detay, yenile_cb=None, finans_hesap_id=self.mev2_id
                )
                self.assertEqual(dlg._hesaplar[dlg.hesap.current()][0], self.mev2_id)
            finally:
                try:
                    dlg.destroy()
                except Exception:
                    pass
        finally:
            root.destroy()

    def test_kk_capraz_banka_odeme_kaynak_mevduat(self):
        """Çapraz banka kartı — çıkış seçili mevduattan; sahte virman yok."""
        with bugun(BUGUN):
            FinansService.kredi_karti_odeme(
                self.banka2_id,
                self.kart2_id,
                self.ted_id,
                date(2026, 9, 20),
                D("5000"),
                cekim_turu="TEK_CEKIM",
                taksit_sayisi=1,
            )
            ekstre = next(
                h
                for h in E.ekstreleri_hesapla(bugun=BUGUN, kredi_karti_id=self.kart2_id)
                if h["kesim_tarihi"] == K1
            )
            once_mev1 = FinansService.isletme_bakiyesi(
                FinansService.hesap_getir(self.mev1_id)
            )
            once_mev2 = FinansService.isletme_bakiyesi(
                FinansService.hesap_getir(self.mev2_id)
            )
            sonuc = E.odeme_yap(
                ekstre_id=int(ekstre["ekstre_id"]),
                tutar=D("1000"),
                tarih=BUGUN,
                finans_hesap_id=self.mev1_id,
                istek_anahtari="istek-capraz-1",
                odeme_yontemi="BANKA",
            )
            self.assertFalse(sonuc.get("mevcut"))
            sonra_mev1 = FinansService.isletme_bakiyesi(
                FinansService.hesap_getir(self.mev1_id)
            )
            sonra_mev2 = FinansService.isletme_bakiyesi(
                FinansService.hesap_getir(self.mev2_id)
            )
            self.assertEqual(D(str(once_mev1)) - D("1000"), D(str(sonra_mev1)))
            # Hedef banka mevduatına sahte giriş yok
            self.assertEqual(D(str(once_mev2)), D(str(sonra_mev2)))

    def test_kredi_odeme_ac_kredi_taksit_penceresine_banka_hesap_id(self):
        """_kredi_odeme_ac seçili hesabı KrediTaksitOdemePenceresi'ne iletir."""
        import tkinter as tk

        import finans_ui as fu

        root = tk.Tk()
        root.withdraw()
        kart = FinansService.banka_karti_getir(self.banka1_id)
        try:
            dlg = fu.MevduatIslemleriDialog(root, kart, hesap_id=self.mev1_id)
            try:
                with patch.object(
                    dlg,
                    "_mevduat_liste_sec",
                    side_effect=[self.kredi_id, self.taksit1_id],
                ), patch("banka_kredi_ui.KrediTaksitOdemePenceresi") as mock_pen:
                    mock_pen.return_value = MagicMock()
                    dlg.wait_window = MagicMock()
                    dlg._kredi_odeme_ac()
                    mock_pen.assert_called_once()
                    kwargs = mock_pen.call_args.kwargs
                    self.assertEqual(kwargs.get("banka_hesap_id"), self.mev1_id)
                    self.assertEqual(mock_pen.call_args.args[1], self.taksit1_id)
            finally:
                dlg.destroy()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
