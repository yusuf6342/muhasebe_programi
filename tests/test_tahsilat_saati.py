"""Tahsilat işlem saati — izole SQLite; canlı D2 yazılmaz."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import func, select

from tests.stok_test_ortami import StokOrtami

from database import giris_ozet_service as go
from database.cari_service import CariService
from database.database import get_session
from database.finans_service import FinansService
from database.islem_saati import ISTANBUL, saat_ayikla
from database.models.cari import CariIslem
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi, KasaMakbuzu, PosValorKaydi
from database.rapor_service import RaporService
from database.tahsilat_saati import belge_saatleri
from giris_paneli_ui import _islem_saati_goster
from tahsilat_evraklari_ui import tahsilat_evraklarini_oku

D = Decimal


class TahsilatSaatiTest(unittest.TestCase):
    def setUp(self):
        self._ayar = tempfile.TemporaryDirectory(prefix="tahsilat_saat_")
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        self.o = StokOrtami("tahsilat_saat")
        go.onbellegi_temizle()
        self.gun = date.today()
        with get_session() as s:
            kasa = FinansHesabi(hesap_adi="ANA KASA", hesap_turu="KASA", aktif=True)
            s.add(kasa)
            s.flush()
            self.kasa_id = int(kasa.id)
        self._yetki = patch("database.finans_service.yazma_zorunlu")
        self._yetki.start()

    def tearDown(self):
        self._yetki.stop()
        self.o.kapat()
        self._env.stop()
        self._ayar.cleanup()
        go.onbellegi_temizle()

    def _nakit(self, tutar, **ek):
        veri = {
            "tarih": self.gun,
            "cari_id": self.o.mus_id,
            "makbuz_no_otomatik": True,
            "satirlar": [
                {"odeme_sekli": "NAKİT / KASA", "finans_hesap_id": self.kasa_id, "tutar": tutar}
            ],
        }
        veri.update(ek)
        return FinansService.kasa_tahsilat_makbuzu_kaydet(veri)

    def test_yeni_tahsilat_saati_kaydedilir_ve_yeniden_acilir(self):
        m = self._nakit("100", islem_saati="13:27:35")
        self.assertEqual(m.islem_saati, "13:27:35")
        tekrar = FinansService.kasa_makbuz_getir(m.id)
        self.assertEqual(tekrar.islem_saati, "13:27:35")
        FinansService.kasa_makbuz_guncelle(
            m.id,
            {
                "tarih": self.gun,
                "cari_id": self.o.mus_id,
                "aciklama": "yalnız açıklama",
                "satirlar": [
                    {"odeme_sekli": "NAKİT / KASA", "finans_hesap_id": self.kasa_id, "tutar": "100"}
                ],
            },
        )
        sonra = FinansService.kasa_makbuz_getir(m.id)
        self.assertEqual(sonra.islem_saati, "13:27:35")
        self.assertEqual(sonra.tutar, D("100.00"))

    def test_bos_saat_bilinmiyor_kalir_ve_yetkili_tamamlar(self):
        m = self._nakit("50", tarih=self.gun - timedelta(days=2), islem_saati="")
        self.assertFalse(m.islem_saati)
        self.assertEqual(_islem_saati_goster(m.islem_saati), "Saati bilinmiyor")
        tamam = FinansService.kasa_makbuz_saat_tamamla(m.id, "09:15")
        self.assertEqual(tamam.islem_saati, "09:15")
        self.assertEqual(tamam.tutar, D("50.00"))
        self.assertEqual(tamam.tarih, self.gun - timedelta(days=2))
        tekrar = FinansService.kasa_makbuz_saat_tamamla(m.id, "09:15")
        self.assertEqual(tekrar.islem_saati, "09:15")

    def test_gece_yarisi_bilinmeyen_degildir(self):
        self.assertEqual(saat_ayikla("00:00"), "00:00")
        self.assertEqual(saat_ayikla("00:00:00"), "00:00:00")
        self.assertIsNone(saat_ayikla(""))
        m = self._nakit("10", islem_saati="00:00:00")
        self.assertEqual(m.islem_saati, "00:00:00")
        self.assertEqual(_islem_saati_goster(m.islem_saati), "00:00:00")

    def test_pos_bagli_saat_kaynaktan_gelir_import_saati_kullanilmaz(self):
        m = self._nakit("80", islem_saati="")
        with get_session() as s:
            makbuz = s.get(KasaMakbuzu, m.id)
            makbuz.islem_saati = None
            kart = BankaKarti(banka_adi="TEST", aktif=True)
            s.add(kart)
            s.flush()
            pos = PosValorKaydi(
                banka_karti_id=int(kart.id),
                pos_hesap_id=self.kasa_id,
                kmh_hesap_id=self.kasa_id,
                belge_no=m.belge_no,
                tahsilat_tarihi=self.gun,
                islem_saati="14:48:39",
                valor_tarihi=self.gun,
                kart_tipi="KREDI_KARTI",
                taksit_sayisi=1,
                brut_tutar=D("80"),
                komisyon_orani=D("0"),
                komisyon_tutari=D("0"),
                net_tutar=D("80"),
                cari_id=self.o.mus_id,
                durum="BEKLIYOR",
            )
            s.add(pos)
            s.flush()
            saat = belge_saatleri(s, [m.belge_no]).get(m.belge_no)
        self.assertEqual(saat, "14:48:39")

    def test_liste_rapor_csv_ayni_saat_ve_tutar_cogalmaz(self):
        m = self._nakit("240", islem_saati="11:02:03")
        with get_session() as s:
            saat = belge_saatleri(s, [m.belge_no]).get(m.belge_no)
            evrak = [x for x in tahsilat_evraklarini_oku(s) if x["belge"] == m.belge_no]
            adet = s.scalar(select(func.count(KasaMakbuzu.id)))
            tutar = s.scalar(select(func.coalesce(func.sum(KasaMakbuzu.tutar), 0)))
        self.assertEqual(saat, "11:02:03")
        self.assertEqual(len(evrak), 1)
        self.assertEqual(evrak[0]["saat"], "11:02:03")
        rapor = RaporService.tarih_aralikli_tahsilat_odeme(self.gun, self.gun, "tahsilat")
        satir = next(x for x in rapor["satirlar"] if x["belge_no"] == m.belge_no)
        self.assertEqual(satir["islem_saati"], "11:02:03")
        oz = go.ozet(self.gun, zorla=True)
        kalem = next(x for x in oz["tahsilat"]["gercek_toplam"] if x["belge_no"] == m.belge_no)
        self.assertEqual(kalem["islem_saati"], "11:02:03")
        self.assertEqual(_islem_saati_goster(kalem["islem_saati"]), "11:02:03")
        with get_session() as s:
            hareket = CariService._defter(s, self.o.mus_id)
        cari = next(x for x in hareket if x.get("belge_no") == m.belge_no)
        self.assertEqual(cari.get("islem_saati"), "11:02:03")
        ekstre = RaporService.musteri_ekstresi(self.o.mus_id)
        ekstre_satir = next(x for x in ekstre["satirlar"] if x.get("belge_no") == m.belge_no)
        self.assertEqual(ekstre_satir.get("islem_saati"), "11:02:03")
        self.assertEqual(adet, 1)
        self.assertEqual(D(str(tutar)), D("240"))
        nakit = FinansService.hareketler(hesap_id=self.kasa_id, limit=20)
        self.assertEqual(len([h for h in nakit if h.belge_no == m.belge_no]), 1)

    def test_bos_saat_aciklama_kaydinda_uydurulmaz(self):
        m = self._nakit("80", tarih=self.gun - timedelta(days=1), islem_saati="")
        FinansService.kasa_makbuz_guncelle(
            m.id,
            {
                "tarih": self.gun - timedelta(days=1),
                "cari_id": self.o.mus_id,
                "aciklama": "yalnız açıklama",
                "islem_saati": "",
                "satirlar": [
                    {"odeme_sekli": "NAKİT / KASA", "finans_hesap_id": self.kasa_id, "tutar": "80"}
                ],
            },
        )
        sonra = FinansService.kasa_makbuz_getir(m.id)
        self.assertFalse(sonra.islem_saati)
        self.assertEqual(sonra.tutar, D("80.00"))
        self.assertEqual(sonra.aciklama, "yalnız açıklama")
        ekstre = RaporService.musteri_ekstresi(self.o.mus_id)
        satir = next(x for x in ekstre["satirlar"] if x.get("belge_no") == m.belge_no)
        self.assertFalse(satir.get("islem_saati"))
        from database.islem_saati import saat_csv

        self.assertEqual(saat_csv("14:48:39"), "\t14:48:39")
        self.assertEqual(saat_csv("Saati bilinmiyor"), "Saati bilinmiyor")

    def test_saat_dilimi_gun_siniri(self):
        utc = datetime(2026, 12, 20, 21, 30, tzinfo=timezone.utc)
        ist = utc.astimezone(ISTANBUL)
        self.assertEqual(ist.date(), date(2026, 12, 21))
        self.assertEqual(ist.strftime("%H:%M"), "00:30")
        self.assertEqual(ist.utcoffset(), timedelta(hours=3))


if __name__ == "__main__":
    unittest.main()
