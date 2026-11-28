"""Fatura kalıcı silme — test kopyası (canlı DNM_D2'ye yazmaz).

Vazgeç / Onayla / rollback / çift tıklama / bağlantı tutarlılığı.
"""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from database.database import get_session
from database.fatura_kalici_sil_service import (
    FaturaKaliciSilHatasi,
    _aktif_istekler,
    kalici_sil,
    silme_ozeti,
)
from database.models.satis_faturasi import SatisFaturasi
from database.satis_faturasi_service import SatisFaturasiService
from tests.stok_test_ortami import StokOrtami


class FaturaKaliciSilTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("kalici_sil")
        self._audit = patch(
            "database.deleted_record_service.safe_log_cancel_snapshot", return_value=None
        )
        self._audit.start()
        # StokOrtami zaten U001 oluşturur
        self.o.alis(10, "100", date(2026, 3, 1), lot="L1")

    def tearDown(self):
        self._audit.stop()
        _aktif_istekler.clear()
        self.o.kapat()

    def _satis_onayli(self, miktar="2", fiyat="100"):
        return self.o.satis(miktar, fiyat, date(2026, 3, 5), onayla=True)

    def test_ozet_satis(self):
        f = self._satis_onayli()
        ozet = silme_ozeti("SATIS", f.id)
        self.assertEqual(ozet["tur"], "SATIS")
        self.assertEqual(ozet["belge_no"], f.fatura_no)
        self.assertIn("cari_adi", ozet)
        self.assertTrue(ozet["etkilenecek"])

    def test_vazgec_kayit_degismez(self):
        """UI Vazgeç = kalici_sil çağrılmaz; belge aynı kalır."""
        f = self._satis_onayli()
        fid = f.id
        no = f.fatura_no
        with get_session() as s:
            once = s.get(SatisFaturasi, fid)
            self.assertIsNotNone(once)
            self.assertEqual(once.fatura_no, no)
        # Vazgeç senaryosu: servis hiç çağrılmaz
        with get_session() as s:
            sonra = s.get(SatisFaturasi, fid)
            self.assertIsNotNone(sonra)
            self.assertEqual(sonra.fatura_no, no)

    def test_onayla_yalniz_secilen_faturayi_siler(self):
        f1 = self._satis_onayli("1", "50")
        f2 = self._satis_onayli("1", "80")
        id1, id2 = f1.id, f2.id
        no2 = f2.fatura_no
        kalici_sil("SATIS", id1, neden="Test kalıcı sil")
        with get_session() as s:
            self.assertIsNone(s.get(SatisFaturasi, id1))
            kalan = s.get(SatisFaturasi, id2)
            self.assertIsNotNone(kalan)
            self.assertEqual(kalan.fatura_no, no2)

    def test_onayli_stok_cari_geri_alinir(self):
        once_stok = self.o.lot_toplam()
        f = self._satis_onayli("3", "100")
        self.assertLess(self.o.lot_toplam(), once_stok)
        kalici_sil("SATIS", f.id, neden="Stok geri al testi")
        self.assertEqual(self.o.lot_toplam(), once_stok)
        with get_session() as s:
            from database.models.cari import SatisHareketi

            n = s.scalar(
                select(func.count()).select_from(SatisHareketi).where(
                    SatisHareketi.belge_no == f.fatura_no
                )
            )
            self.assertEqual(int(n or 0), 0)

    def test_cift_tiklama_engeli(self):
        f = self._satis_onayli()
        kimlik = "test-cift-tik-1"
        _aktif_istekler.add(kimlik)
        try:
            with self.assertRaises(FaturaKaliciSilHatasi) as ctx:
                kalici_sil("SATIS", f.id, neden="çift", istek_kimligi=kimlik)
            self.assertIn("sürüyor", str(ctx.exception).lower())
        finally:
            _aktif_istekler.discard(kimlik)
        # Asıl silme hâlâ mümkün
        kalici_sil("SATIS", f.id, neden="tek silme", istek_kimligi="test-cift-tik-2")
        with get_session() as s:
            self.assertIsNone(s.get(SatisFaturasi, f.id))

    def test_hata_rollback(self):
        f = self._satis_onayli()
        fid = f.id
        no = f.fatura_no

        def _patlat(*_a, **_k):
            raise RuntimeError("simüle hata")

        with patch(
            "database.satis_faturasi_service.SatisFaturasiService._baglantilari_geri_al",
            side_effect=_patlat,
        ):
            with self.assertRaises(RuntimeError):
                kalici_sil("SATIS", fid, neden="rollback testi")
        with get_session() as s:
            kalan = s.get(SatisFaturasi, fid)
            self.assertIsNotNone(kalan, "yarım silme olmamalı")
            self.assertEqual(kalan.fatura_no, no)

    def test_neden_zorunlu(self):
        f = self._satis_onayli()
        with self.assertRaises(FaturaKaliciSilHatasi):
            kalici_sil("SATIS", f.id, neden="  ")

    def test_ui_onay_penceresi_kaynak(self):
        """Onay penceresi: Onayla/Vazgeç, varsayılan odak Vazgeç, mesaj metni."""
        src = (ROOT / "fatura_kalici_sil_ui.py").read_text(encoding="utf-8")
        self.assertIn("Bu faturayı kalıcı olarak silmek istiyor musunuz?", src)
        self.assertIn('text="Onayla"', src)
        self.assertIn('text="Vazgeç"', src)
        self.assertIn("vazgec_btn.focus_set()", src)
        self.assertIn('bind("<Escape>"', src)
        self.assertIn("WM_DELETE_WINDOW", src)

    def test_ui_baglantilar_ekranlarda(self):
        """Kaynak: toolbar / liste düğmeleri ortak servise bağlı."""
        import inspect

        import alis_iade_ui
        import alis_ui
        import app as app_mod
        import gelir_gider_ui
        import hizmet_fatura_ui

        self.assertIn("fatura_kalici_sil_ac", inspect.getsource(app_mod.SatisFaturasiDialog._fatura_kalici_sil_ac))
        self.assertIn("fatura_kalici_sil_ac", inspect.getsource(alis_ui.AlisFaturasiDialog._fatura_kalici_sil_ac))
        self.assertIn(
            "fatura_kalici_sil_ac",
            inspect.getsource(alis_iade_ui.AlisIadeFaturasiPenceresi._fatura_kalici_sil_ac),
        )
        self.assertIn("fatura_kalici_sil_ac", inspect.getsource(hizmet_fatura_ui.HizmetFaturaDialog.kalici_sil))
        src = Path(gelir_gider_ui.__file__).read_text(encoding="utf-8")
        self.assertIn("Faturayı Kalıcı Sil", src)
        self.assertIn("fatura_kalici_sil_ac", src)
        app_src = Path(app_mod.__file__).read_text(encoding="utf-8")
        self.assertIn("fatura_kalici_sil_listeden", app_src)
        self.assertIn("iade_kalici_sil_listeden", app_src)
        self.assertIn("Faturayı Kalıcı Sil", app_src)


if __name__ == "__main__":
    unittest.main()
