"""Fatura ekranı (gerçek Tk): ürün kartı yalnız çift tıkla açılır; yeni satır eski uzlaşmayı kaldırır.

.venv\\Scripts\\python.exe -m pytest -p no:cacheprovider -q tests/test_evrak_tiklama_uzlasma.py
"""

from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_satir_geri_donus import _FaturaTemel, _tikla  # noqa: E402


def _hucre_hedefi(dlg, iid: str, kolon: str):
    """Hücrenin üstündeki vurgulu etiket varsa o, yoksa tablo + hücre merkezi."""
    tablo = dlg.satir_tablosu
    tablo.see(iid)
    dlg.update()
    bb = tablo.bbox(iid, kolon)
    for w in getattr(dlg, "_vurgulu_overlayler", []) or []:
        try:
            bilgi = w.place_info()
            if w.winfo_ismapped() and int(bilgi["x"]) == bb[0] and int(bilgi["y"]) == bb[1]:
                return w, 3, 3
        except Exception:
            continue
    return tablo, bb[0] + bb[2] // 2, bb[1] + bb[3] // 2


class UrunKartiCiftTikTest(_FaturaTemel):
    def _kart_yamalari(self):
        """Gerçek `satir_stok_karti_ac` çalışır; yalnız stok servisi ve kart penceresi taklit."""
        from types import SimpleNamespace

        def _getir(pid, *a, **k):
            return SimpleNamespace(id=pid, stok_kodu=f"U{pid:03d}", stok_adi="Test")

        return (
            patch("database.stok_service.StokService.stok_getir", side_effect=_getir),
            patch("stok_ui.StokKartiDialog"),
        )

    def _cift(self, w, x, y):
        """Gerçek çift tık: aynı noktada, 100 ms içinde iki bas-bırak."""
        from tests.test_satir_geri_donus import _TIK

        _TIK[0] += 10_000
        t = _TIK[0]
        for dt in (0, 60):
            w.event_generate("<ButtonPress-1>", x=x, y=y, time=t + dt)
            w.event_generate("<ButtonRelease-1>", x=x, y=y, time=t + dt + 30)
        self._bekle(0.4)

    def test_tek_tik_kart_acmaz_cift_tik_dogru_satirin_kartini_bir_kez_acar(self):
        self._ikinci_satir()
        self.dlg.satirlar[0]["product_id"] = 1
        self.dlg.satirlar[1].update(product_id=2, urun_kodu="U002")
        y1, y2 = self._kart_yamalari()
        with y1, y2 as kart:
            for kolon in ("urun_adi", "urun_kodu"):
                w, x, y = _hucre_hedefi(self.dlg, "1", kolon)
                _tikla(w, x, y)
                self._bekle(0.45)
                self.assertEqual(kart.call_count, 0, f"{kolon}: tek tık kart açtı")
            w, x, y = _hucre_hedefi(self.dlg, "1", "urun_adi")
            self._cift(w, x, y)
            self.assertEqual(kart.call_count, 1, "çift tık kartı bir kez açmalı")
            self.assertEqual(kart.call_args.args[1].id, 2)  # görünür sıra değil, gerçek ürün

    def test_sayisal_hucre_tek_ve_cift_tik_kart_acmaz(self):
        self.dlg.satirlar[0]["product_id"] = 1
        y1, y2 = self._kart_yamalari()
        with y1, y2 as kart:
            for kolon in ("miktar", "fiyat"):
                w, x, y = _hucre_hedefi(self.dlg, "0", kolon)
                _tikla(w, x, y)
                self._bekle(0.45)
                self._cift(w, x, y)
            self.assertEqual(kart.call_count, 0)


class FaturaUzlasmaYeniSatirTest(_FaturaTemel):
    def test_yeni_satir_eski_uzlasmayi_kaldirir_net_satirlardan_gelir(self):
        dlg = self.dlg
        dlg._toplamlari_guncelle()
        net0 = dlg._hesaplanan_genel
        hedef = (net0 - Decimal("10.00")).quantize(Decimal("0.01"))
        dlg._uzlasilan_tutar = hedef
        dlg._toplamlari_guncelle()
        self.assertEqual(dlg._hesaplanan_genel, hedef)  # geçerli uzlaşma korunur
        dlg._toplamlari_guncelle()
        self.assertEqual(dlg._uzlasilan_tutar, hedef)   # yeniden hesap bozmaz

        yeni = dict(dlg.satirlar[0], miktar="3", satir_uid="yeni-uid")
        dlg.satirlar.append(yeni)
        dlg._satir_listesini_yenile()
        dlg._toplamlari_guncelle()
        self.assertIsNone(dlg._uzlasilan_tutar)
        self.assertEqual(dlg._indirim_tutari, Decimal("0.00"))
        self.assertEqual(dlg._masraf_tutari, Decimal("0.00"))
        self.assertEqual(dlg._hesaplanan_genel, dlg._fatura_satir_brut)
        self.assertGreater(dlg._hesaplanan_genel, hedef)
        dlg._toplamlari_guncelle()
        self.assertEqual(dlg._hesaplanan_genel, dlg._fatura_satir_brut)  # eski hedef dönmez

    def test_aciklama_yazmak_uzlasmayi_bozmaz(self):
        dlg = self.dlg
        dlg._toplamlari_guncelle()
        hedef = (dlg._hesaplanan_genel - Decimal("5.00")).quantize(Decimal("0.01"))
        dlg._uzlasilan_tutar = hedef
        dlg._toplamlari_guncelle()
        dlg.satirlar[0]["aciklama"] = "not"
        dlg._toplamlari_guncelle()
        self.assertEqual(dlg._uzlasilan_tutar, hedef)


if __name__ == "__main__":
    unittest.main()
