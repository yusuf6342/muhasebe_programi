"""Ortak PEŞİN PERAKENDE carisi: açık avans/iade kredisi başka müşterinin satışına kendiliğinden
uygulanmaz (onay, kapatma, günlük bakım/faiz, yeniden açılış). Yalnız açık seçim ve kaynaklı mahsup yazılır.

Geçici test veritabanı kullanır (AcikKalemTemel kurulumu); canlı veriye dokunmaz.
"""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from database.acik_kalem_service import AcikKalemService
from database.database import get_session
from database.models.cari import Cari, CariKapatma, SatisHareketi
from tests.test_acik_kalem_kapatma import AcikKalemTemel, _kalan, _kalem

D = Decimal


def _kalan_s(s, hid: int) -> Decimal:
    return D(str(s.get(SatisHareketi, hid).kalan_acik_tutar))


def _aktif_kapatma_sayisi(cari_id: int) -> int:
    with get_session() as s:
        return int(
            s.scalar(
                select(func.count()).select_from(CariKapatma).where(
                    CariKapatma.cari_id == cari_id, CariKapatma.iptal.is_(False)
                )
            )
            or 0
        )


class PesinPerakendeAvansKorumaTest(AcikKalemTemel):
    def setUp(self):
        super().setUp()
        with get_session() as s:
            c = Cari(cari_kodu="M0488T", unvan="PEŞİN PERAKENDE SATIŞLAR", cari_turu="Müşteri")
            s.add(c)
            s.flush()
            self.pid = c.id
            # Ortak kartta ilgisiz açık kredi (Evo devir avansı) ve açık satış
            self.avans = AcikKalemService.avans_ekle(
                s, c.id, D("100"), belge_no="EVB-BNC-T1", tarih=date(2026, 10, 16)
            ).id
            self.satis = _kalem(s, c.id, "RAY-T1", date(2026, 12, 11), "80")
            self.assertEqual(_kalan_s(s, self.avans), D("-100.00"))

    def test_avanslari_uygula_ortak_kartta_yazmaz(self):
        with get_session() as s:
            top = AcikKalemService.avanslari_uygula(s, self.pid)
        self.assertEqual(top, D("0"))
        self.assertEqual(_kalan(self.satis), D("80.00"))
        self.assertEqual(_aktif_kapatma_sayisi(self.pid), 0)

    def test_kapat_avans_otomatik_fifo_ortak_kartta_yazmaz(self):
        # Eski çağrı biçimi: kaynak_tur=AVANS + fifo → artık ortak kartta kapatma üretmez
        with get_session() as s:
            sonuc = AcikKalemService.kapat(
                s, self.pid, D("100"), belge_no="EVB-BNC-T1", kaynak_tur="AVANS",
                kaynak_hareket_id=self.avans, haric_ids=[self.avans],
            )
        self.assertEqual(sonuc.kapanan, D("0"))
        self.assertEqual(_kalan(self.satis), D("80.00"))
        self.assertEqual(_aktif_kapatma_sayisi(self.pid), 0)

    def test_acik_secimli_mahsup_ortak_kartta_calisir(self):
        # Kullanıcı kaynağı ve satırı kendisi seçerse (dagitim) yazılır; engel yalnız otomatik FIFO'dadır
        with get_session() as s:
            sonuc = AcikKalemService.kapat(
                s, self.pid, D("80"), belge_no="EVB-BNC-T1", kaynak_tur="AVANS",
                dagitim=[(self.satis, D("80"))], kaynak_hareket_id=self.avans, fifo=False,
            )
        self.assertEqual(sonuc.kapanan, D("80.00"))
        self.assertEqual(_kalan(self.satis), D("0.00"))

    def test_normal_musteri_avansi_hala_uygulanir(self):
        # Gerçek (ortak olmayan) müşteri avansı korunur: onayda borca otomatik uygulanır
        with get_session() as s:
            c = Cari(cari_kodu="M900G", unvan="GERÇEK MÜŞTERİ LTD", cari_turu="Müşteri")
            s.add(c)
            s.flush()
            av = AcikKalemService.avans_ekle(
                s, c.id, D("50"), belge_no="AV-G1", tarih=date(2026, 11, 1)
            ).id
            sat = _kalem(s, c.id, "SF-G1", date(2026, 12, 1), "30")
            cid = c.id
        with get_session() as s:
            top = AcikKalemService.avanslari_uygula(s, cid)
        self.assertEqual(top, D("30.00"))
        self.assertEqual(_kalan(sat), D("0.00"))
        self.assertEqual(_kalan(av), D("-20.00"))

    def test_gunluk_bakim_ve_yeniden_acilis_kapatma_uretmez(self):
        from database.gunluk_faiz_service import GunlukFaizService

        once = _aktif_kapatma_sayisi(self.pid)
        for _ in range(2):  # günlük bakım + yeniden açılış (idempotent)
            try:
                GunlukFaizService.otomatik_acilis_calistir(sessiz=True)
            except Exception:  # faiz tanımı olmayabilir; amaç kapatma yazılmadığını göstermek
                pass
        self.assertEqual(_aktif_kapatma_sayisi(self.pid), once)
        self.assertEqual(_kalan(self.satis), D("80.00"))


if __name__ == "__main__":
    unittest.main()
