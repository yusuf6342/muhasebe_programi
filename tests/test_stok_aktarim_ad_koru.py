"""Evo aktarımı mevcut kartın düzeltilmiş adını geri yazmaz."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class StokAktarimAdKoruTest(unittest.TestCase):
    def test_guncellemede_yerel_ad_kalir(self):
        from entegrasyon import stok_import

        mevcut = SimpleNamespace(id=7, stok_adi="DÜZELTİLMİŞ AD", barkod=None, birim="Adet", fiyatlar=[])
        yakalanan = {}

        def _kayit(veri, *_a, **_k):
            yakalanan.update(veri)
            return SimpleNamespace(id=7)

        with (
            patch.object(stok_import, "_mevcut_stok", return_value=mevcut),
            patch.object(stok_import, "_mevcut_barkod_listesi", return_value=[]),
            patch.object(stok_import, "sync_primary_barcode_from_stock_code", return_value={"barkodlar": []}),
            patch.object(stok_import, "StokService") as servis,
            patch.object(stok_import, "_aktif_guncelle"),
        ):
            servis.stok_kaydi.side_effect = _kayit
            durum = stok_import.kaydet_veya_guncelle(
                {"stok_kodu": "K1", "stok_adi": "ESKİ KAYNAK ADI", "birim": "Adet"}
            )
        self.assertEqual(durum, "guncellendi")
        self.assertEqual(yakalanan["stok_adi"], "DÜZELTİLMİŞ AD")


if __name__ == "__main__":
    unittest.main()
