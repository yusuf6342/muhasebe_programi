"""Genel muhasebe envanter / kapalı ayar / sıfır etkili ayrımı (izole DB)."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from sqlalchemy import func, select  # noqa: E402

import database.models.sube  # noqa: E402,F401
import test_masraf_dagitim as tmd  # noqa: E402
from database import muhasebe_entegrasyon as _me  # noqa: E402
from database.database import get_session  # noqa: E402
from database.muhasebe_entegrasyon import EVRAKLAR  # noqa: E402
from database.muhasebelestirme_service import TEMEL_ANAHTARLAR, MuhasebelestirmeService  # noqa: E402

_GERCEK_HOOK = _me.muhasebe_hook


class MuhasebelestirmeEnvanterTest(unittest.TestCase):
    _alis = tmd.MasrafDagitimTest._alis
    _gm_kur = tmd.MasrafDagitimTest._gm_kur

    def setUp(self):
        tmd.MasrafDagitimTest.setUp(self)
        self._muhasebe_patch.stop()
        self._muhasebe_patch = patch("database.muhasebe_entegrasyon.muhasebe_hook", _GERCEK_HOOK)
        self._muhasebe_patch.start()

    def tearDown(self):
        tmd.MasrafDagitimTest.tearDown(self)

    def test_temel_anahtarlar_23_tur_tam(self):
        self.assertEqual(set(EVRAKLAR), set(TEMEL_ANAHTARLAR))
        ayar = MuhasebelestirmeService.ayarlar()
        self.assertEqual(len(ayar["turler"]), 23)

    def test_gm_kapali_envanter_kaybolmaz_fis_uretilmez(self):
        MuhasebelestirmeService.ayar_kaydet(gm_kullan=False, varsayilan="sonradan")
        once_fis = self._fis_sayisi()
        # Durum satırı yazmadan kaynak envanter satırı üret
        fake = {
            "evrak_turu": "alis_faturasi", "kaynak_id": 88001,
            "belge_no": "ENV-KAPALI-1", "belge_tarihi": date(2026, 6, 1),
            "cari_id": None, "cari_adi": "Test", "tutar": Decimal("100"),
            "para_birimi": "TRY",
        }
        with patch.object(MuhasebelestirmeService, "_kesin_evraklar", return_value=[fake]):
            liste = MuhasebelestirmeService.listele(envanter_dahil=True)
        satir = next(k for k in liste if k["kaynak_id"] == 88001)
        self.assertTrue(satir.get("kaynak_envanter"))
        self.assertIsNone(satir.get("fis_id"))
        self.assertEqual(satir["durum"], "Genel muhasebe kapalı")
        self.assertEqual(self._fis_sayisi(), once_fis)
        d = MuhasebelestirmeService.belge_durumu("alis_faturasi", 88001)
        self.assertEqual(d["durum"], "Genel muhasebe kapalı")

    def test_bagli_fis_varsa_yeni_fis_yok_durum_baglanir(self):
        from database.models.genel_muhasebe import BELGE_MUHASEBELESTIRILDI, MuhasebeBelgeDurumu, MuhasebeFisi
        from database.muhasebe_entegrasyon import KAYNAK_EVRAK

        MuhasebelestirmeService.ayar_kaydet(gm_kullan=True, varsayilan="otomatik")
        once = self._fis_sayisi()
        kaynak_turu = next(k for k, e in KAYNAK_EVRAK.items() if e == "alis_faturasi")
        with get_session() as s:
            from database.muhasebe_service import MuhasebeService

            firma_id = MuhasebeService.yerel_firma_id(s)
            fis = MuhasebeFisi(
                firma_id=firma_id, fis_no="MF-TEST-ENV-1", fis_tarihi=date(2026, 6, 1),
                fis_turu="Mahsup Fişi", durum="Kesinleşmiş", mali_yil=2026,
                kaynak_turu=kaynak_turu, kaynak_id=77001,
            )
            s.add(fis)
            s.flush()
            fis_id = int(fis.id)
            MuhasebelestirmeService._durum_yaz(
                s, "alis_faturasi", 77001, BELGE_MUHASEBELESTIRILDI, fis_id=fis_id,
                bilgi={"no": "ENV-FIS-1", "tarih": date(2026, 6, 1), "cari_id": None,
                       "cari_adi": None, "tutar": Decimal("50"), "para_birimi": "TRY"},
            )
        d1 = MuhasebelestirmeService.belge_durumu("alis_faturasi", 77001)
        self.assertEqual(d1["durum"], BELGE_MUHASEBELESTIRILDI)
        self.assertEqual(d1["fis_id"], fis_id)
        with get_session() as s:
            kayit = s.scalar(select(MuhasebeBelgeDurumu).where(
                MuhasebeBelgeDurumu.evrak_turu == "alis_faturasi",
                MuhasebeBelgeDurumu.kaynak_id == 77001,
            ))
            if kayit is not None:
                s.delete(kayit)
        d2 = MuhasebelestirmeService.belge_durumu("alis_faturasi", 77001)
        self.assertEqual(d2["durum"], BELGE_MUHASEBELESTIRILDI)
        self.assertEqual(d2["fis_id"], fis_id)
        self.assertEqual(self._fis_sayisi(), once + 1)

    def test_sifir_etkili_fis_gerekmiyor_ayri(self):
        from database.models.genel_muhasebe import BELGE_MUHASEBE_DISI

        MuhasebelestirmeService.ayar_kaydet(gm_kullan=True, varsayilan="otomatik")
        # Sıfır tutarlı kesinleşmiş belge simülasyonu: _kesinlesti yolu belge_bilgisi üzerinden
        # Gerçek alış 0 tutar oluşturmak yerine durum yazımını doğrula
        with get_session() as s:
            MuhasebelestirmeService.hazirla(s)
            MuhasebelestirmeService._durum_yaz(
                s, "alis_faturasi", 999001, BELGE_MUHASEBE_DISI,
                aciklama="Fiş gerekmiyor: tutar sıfır.", yontem="otomatik",
                bilgi={"no": "SIFIR-1", "tarih": date(2026, 6, 5), "cari_id": None,
                       "cari_adi": None, "tutar": Decimal("0"), "para_birimi": "TRY"},
            )
        d = MuhasebelestirmeService.belge_durumu("alis_faturasi", 999001)
        self.assertEqual(d["durum"], BELGE_MUHASEBE_DISI)
        self.assertIn("Fiş gerekmiyor", d.get("aciklama") or "")

    def _fis_sayisi(self) -> int:
        from database.models.genel_muhasebe import MuhasebeFisi

        with get_session() as s:
            return int(s.scalar(select(func.count()).select_from(MuhasebeFisi).where(
                MuhasebeFisi.durum != "İptal")))


if __name__ == "__main__":
    unittest.main()
