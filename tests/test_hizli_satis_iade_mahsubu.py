"""Hızlı Satış — "İade mahsubu / Ürün değişimi" ödeme karşılığı.

Mevcut ``fatura_mahsup_service`` (Fatura ile Kapat) kullanılır; ikinci hesaplama yoktur.
Kurallar: tam / eksik (fark tahsilat veya açık hesap) / fazla iade, nakit oluşmaz,
tek işlem (atomik), çift gönderim ve başka müşteri / kullanılmış iade engeli,
ortak PEŞİN PERAKENDE alacağı otomatik uygulanmaz, iptalde iade alacağı geri döner.
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.database import get_session  # noqa: E402
from database.hizli_satis_service import HizliSatisService  # noqa: E402
from database.models.cari import Cari, CariKapatma, SatisHareketi  # noqa: E402
from database.models.finans import FinansHareketi  # noqa: E402
from database.models.satis_faturasi import SatisFaturasi  # noqa: E402
from database.models.satis_iade_faturasi import SatisIadeFaturasi  # noqa: E402
from database.models.stok import StokHareketi  # noqa: E402
from tests.test_hizli_satis_tum_tahsilat_yontemleri import (  # noqa: E402
    HizliSatisTumTahsilatYontemleriTest as _Kaynak,
)

D = Decimal


class _Taban(unittest.TestCase):
    setUp = _Kaynak.setUp
    tearDown = _Kaynak.tearDown
    _sepet = _Kaynak._sepet


del _Kaynak  # kaynak sınıfın testleri bu modülde yeniden toplanmasın


class HizliSatisIadeMahsubuTest(_Taban):
    # —— yardımcılar ——
    def _cari_ekle(self, kod: str, unvan: str) -> int:
        with get_session() as s:
            c = Cari(
                cari_kodu=kod,
                unvan=unvan,
                cari_turu="MÜŞTERİ",
                aktif=True,
                acik_hesap_risk_limiti=D("100000"),
                acik_hesap_limit_uygula=True,
            )
            s.add(c)
            s.flush()
            return int(c.id)

    def _iade_olustur(self, cari_id: int, miktar="1", fiyat="100") -> str:
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        iade = SatisIadeFaturasiService.kaydet(
            {"iade_tarihi": date.today(), "cari_id": cari_id, "depo": "ANA DEPO"},
            [
                {
                    "urun_kodu": "HS001",
                    "urun_adi": "Test Ürün",
                    "miktar": D(str(miktar)),
                    "birim": "Adet",
                    "birim_fiyat": D(str(fiyat)),
                    "iskonto_orani": D("0"),
                    "kdv_orani": D("20"),
                }
            ],
        )
        return iade.iade_no

    def _satis(self, cari_id, *, iade=None, tahsilat=None, miktar="1", fiyat="100", token=None):
        return HizliSatisService.satisi_tamamla(
            sepet=self._sepet(miktar, fiyat),
            cari_id=cari_id,
            tahsilatlar=tahsilat or [],
            iade_mahsuplari=iade,
            idempotency_token=token or HizliSatisService.yeni_idempotency_token(),
            musteri_bakiye=0,
            risk_limiti=None,
        )

    def _iade_kalan(self, cari_id: int, iade_no: str) -> D:
        from database import fatura_mahsup_service as fm

        with get_session() as s:
            av = fm._avans_hareket(s, cari_id, iade_no)
            return fm._kalem_acik(av) if av else D("0")

    def _kapatmalar(self, iade_no: str):
        with get_session() as s:
            return list(
                s.scalars(
                    select(CariKapatma).where(
                        CariKapatma.kaynak_belge_no == iade_no,
                        CariKapatma.iptal.is_(False),
                    )
                ).all()
            )

    def _borc_kalan(self, fatura_no: str) -> D:
        with get_session() as s:
            h = s.scalar(
                select(SatisHareketi).where(
                    SatisHareketi.belge_no == fatura_no, SatisHareketi.satis_tutari != 0
                )
            )
            return D(str(h.kalan_acik_tutar))

    def _finans_say(self, fatura_no: str) -> int:
        with get_session() as s:
            return int(
                s.scalar(
                    select(func.count()).select_from(FinansHareketi).where(
                        FinansHareketi.belge_no == fatura_no
                    )
                )
                or 0
            )

    # —— senaryolar ——
    def test_01_tam_iade_mahsubu_nakit_olusmaz(self):
        iade_no = self._iade_olustur(self.cari_id)  # 120 TL
        self.assertEqual(self._iade_kalan(self.cari_id, iade_no), D("120.00"))
        sonuc = self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("120")}])
        self.assertEqual(sonuc["iade_mahsup_tutari"], D("120.00"))
        self.assertEqual(sonuc["kalan"], D("0.00"))
        self.assertEqual(sonuc["tahsilat_tutari"], D("0.00"))
        no = sonuc["fatura_no"]
        self.assertEqual(self._finans_say(no), 0, "Saf mahsupta kasa/banka hareketi olmamalı")
        kap = self._kapatmalar(iade_no)
        self.assertEqual(len(kap), 1)
        self.assertEqual(kap[0].kaynak_tur, "FATURA_MAHSUP")
        self.assertEqual(kap[0].hedef_belge_no, no)
        self.assertEqual(D(str(kap[0].tutar)), D("120.00"))
        self.assertEqual(self._iade_kalan(self.cari_id, iade_no), D("0.00"))
        self.assertEqual(self._borc_kalan(no), D("0.00"))
        with get_session() as s:
            f = s.get(SatisFaturasi, sonuc["fatura_id"])
            self.assertTrue(f.onaylandi)
            self.assertEqual(D(str(f.tahsilat_tutari or 0)), D("0.00"))
            si = s.scalar(select(SatisIadeFaturasi).where(SatisIadeFaturasi.iade_no == iade_no))
            self.assertEqual(si.durum, "KAPALI")
            stok = s.scalar(
                select(func.count()).select_from(StokHareketi).where(StokHareketi.belge_no == no)
            )
            self.assertGreaterEqual(stok, 1)

    def test_02_eksik_iade_fark_nakit(self):
        iade_no = self._iade_olustur(self.cari_id)  # 120
        sonuc = self._satis(
            self.cari_id,
            miktar="2",  # 240
            iade=[{"iade_no": iade_no, "tutar": D("120")}],
            tahsilat=[{"odeme_sekli": "NAKİT / KASA", "hesap": "ANA KASA", "tutar": D("120")}],
        )
        self.assertEqual(sonuc["iade_mahsup_tutari"], D("120.00"))
        self.assertEqual(sonuc["tahsilat_tutari"], D("120.00"))
        self.assertEqual(sonuc["kalan"], D("0.00"))
        self.assertEqual(self._finans_say(sonuc["fatura_no"]), 1)
        self.assertEqual(self._borc_kalan(sonuc["fatura_no"]), D("0.00"))

    def test_03_eksik_iade_fark_acik_hesap(self):
        iade_no = self._iade_olustur(self.cari_id)
        sonuc = self._satis(
            self.cari_id, miktar="2", iade=[{"iade_no": iade_no, "tutar": D("120")}]
        )
        self.assertEqual(sonuc["iade_mahsup_tutari"], D("120.00"))
        self.assertEqual(sonuc["kalan"], D("120.00"))
        self.assertEqual(self._borc_kalan(sonuc["fatura_no"]), D("120.00"))
        self.assertEqual(self._finans_say(sonuc["fatura_no"]), 0)

    def test_04_fazla_iade_yalniz_satis_kadar_uygulanir(self):
        iade_no = self._iade_olustur(self.cari_id, miktar="2.5")  # 300
        self.assertEqual(self._iade_kalan(self.cari_id, iade_no), D("300.00"))
        sonuc = self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("300")}])
        self.assertEqual(sonuc["iade_mahsup_tutari"], D("120.00"))
        self.assertEqual(sonuc["kalan"], D("0.00"))
        self.assertEqual(self._iade_kalan(self.cari_id, iade_no), D("180.00"))
        with get_session() as s:
            si = s.scalar(select(SatisIadeFaturasi).where(SatisIadeFaturasi.iade_no == iade_no))
            self.assertEqual(si.durum, "AÇIK")

    def test_05_kullanilmis_iade_ikinci_kez_kullanilamaz_ve_satis_olusmaz(self):
        iade_no = self._iade_olustur(self.cari_id)
        self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("120")}])
        with get_session() as s:
            onceki = s.scalar(select(func.count()).select_from(SatisFaturasi))
        with self.assertRaises(ValueError):
            self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("120")}])
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(SatisFaturasi)), onceki)
        self.assertEqual(len(self._kapatmalar(iade_no)), 1)

    def test_06_baska_musterinin_iadesi_kullanilamaz(self):
        diger = self._cari_ekle("DGR001", "DİĞER MÜŞTERİ")
        iade_no = self._iade_olustur(diger)
        with self.assertRaises(ValueError):
            self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("120")}])
        self.assertEqual(self._iade_kalan(diger, iade_no), D("120.00"))
        self.assertEqual(self._kapatmalar(iade_no), [])

    def test_07_cift_gonderim_ayni_token_mukerrer_yazmaz(self):
        iade_no = self._iade_olustur(self.cari_id)
        token = HizliSatisService.yeni_idempotency_token()
        self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("120")}], token=token)
        with self.assertRaises(ValueError):
            self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("120")}], token=token)
        self.assertEqual(len(self._kapatmalar(iade_no)), 1)
        self.assertEqual(self._iade_kalan(self.cari_id, iade_no), D("0.00"))

    def test_08_hata_olursa_hicbir_sey_yazilmaz(self):
        """İkinci iade geçersizse ilk iade mahsubu da dahil tüm satış geri alınır."""
        iade_no = self._iade_olustur(self.cari_id)
        with get_session() as s:
            onceki = s.scalar(select(func.count()).select_from(SatisFaturasi))
        with self.assertRaises(ValueError):
            self._satis(
                self.cari_id,
                miktar="2",
                iade=[
                    {"iade_no": iade_no, "tutar": D("120")},
                    {"iade_no": "IAD-YOK-0001", "tutar": D("50")},
                ],
            )
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(SatisFaturasi)), onceki)
        self.assertEqual(self._kapatmalar(iade_no), [])
        self.assertEqual(self._iade_kalan(self.cari_id, iade_no), D("120.00"))

    def test_09_iptalde_iade_alacagi_geri_doner(self):
        iade_no = self._iade_olustur(self.cari_id)
        sonuc = self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("120")}])
        self.assertEqual(self._iade_kalan(self.cari_id, iade_no), D("0.00"))
        HizliSatisService.satisi_iptal(sonuc["fatura_id"], neden="Test iptal")
        self.assertEqual(self._kapatmalar(iade_no), [], "İptalde mahsup kapatması geri alınmalı")
        self.assertEqual(self._iade_kalan(self.cari_id, iade_no), D("120.00"))
        # Yeniden deneme: aynı iade yeni satışta kullanılabilir
        s2 = self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("120")}])
        self.assertEqual(s2["iade_mahsup_tutari"], D("120.00"))

    def test_10_liste_kullanilabilir_iadeleri_gosterir(self):
        iade_no = self._iade_olustur(self.cari_id, miktar="2.5")  # 300
        self._satis(self.cari_id, iade=[{"iade_no": iade_no, "tutar": D("120")}])
        liste = HizliSatisService.iade_alacaklari(self.cari_id)
        satir = next(x for x in liste if x["iade_no"] == iade_no)
        self.assertEqual(satir["toplam"], D("300.00"))
        self.assertEqual(satir["kullanilan"], D("120.00"))
        self.assertEqual(satir["kalan"], D("180.00"))
        # tamamen kullanılan listede görünmez
        iade2 = self._iade_olustur(self.cari_id)
        self._satis(self.cari_id, iade=[{"iade_no": iade2, "tutar": D("120")}])
        self.assertNotIn(iade2, [x["iade_no"] for x in HizliSatisService.iade_alacaklari(self.cari_id)])

    def test_11_ortak_cari_iade_yalniz_secilince_uygulanir(self):
        ortak = self._cari_ekle("PRK-ORTAK", "PEŞİN PERAKENDE SATIŞLAR")
        iade_no = self._iade_olustur(ortak)  # 120
        # Seçim yok → otomatik mahsup yok
        s1 = self._satis(ortak, tahsilat=[{"odeme_sekli": "NAKİT / KASA", "hesap": "ANA KASA", "tutar": D("120")}])
        self.assertEqual(s1["iade_mahsup_tutari"], D("0.00"))
        self.assertEqual(self._kapatmalar(iade_no), [])
        self.assertEqual(self._iade_kalan(ortak, iade_no), D("120.00"))
        s_acik = self._satis(ortak)  # açık hesap, otomatik FIFO yok
        self.assertEqual(self._kapatmalar(iade_no), [])
        self.assertEqual(self._borc_kalan(s_acik["fatura_no"]), D("120.00"))
        # Seçim var → yalnız seçilen satışa
        s2 = self._satis(
            ortak, iade=[{"iade_no": iade_no, "tutar": D("120")}]
        )
        self.assertEqual(s2["iade_mahsup_tutari"], D("120.00"))
        kap = self._kapatmalar(iade_no)
        self.assertEqual([k.hedef_belge_no for k in kap], [s2["fatura_no"]])
        self.assertEqual(self._borc_kalan(s_acik["fatura_no"]), D("120.00"))

    def test_13_gun_sonu_iade_mahsubunu_acik_hesap_saymaz(self):
        iade_no = self._iade_olustur(self.cari_id)
        sonuc = self._satis(self.cari_id, miktar="2", iade=[{"iade_no": iade_no, "tutar": D("120")}])
        paket = HizliSatisService.gun_sonu_faturalari(date.today())
        satir = next(f for f in paket["faturalar"] if f["fatura_no"] == sonuc["fatura_no"])
        self.assertIn("İade Mahsubu", satir["kapanma_sekli"])
        self.assertEqual(satir["iade_mahsup_tutari"], D("120.00"))
        self.assertEqual(satir["acik_tutar"], D("120.00"))
        ozet = paket["ozet"]
        self.assertEqual(ozet["iade_mahsup_toplami"], D("120.00"))
        self.assertEqual(ozet["acik_hesap"], D("120.00"))
        self.assertEqual(ozet["tahsilat_toplami"], D("0.00"))

    def test_12_gunluk_bakim_ve_yeniden_acilis_mahsubu_bozmaz(self):
        from database.gunluk_faiz_service import GunlukFaizService

        ortak = self._cari_ekle("PRK-ORTAK", "PEŞİN PERAKENDE SATIŞLAR")
        iade_no = self._iade_olustur(ortak)
        s_acik = self._satis(ortak)
        for _ in range(2):
            try:
                GunlukFaizService.otomatik_acilis_calistir(sessiz=True)
            except Exception:
                pass
        self.assertEqual(self._kapatmalar(iade_no), [])
        self.assertEqual(self._borc_kalan(s_acik["fatura_no"]), D("120.00"))
        s2 = self._satis(ortak, iade=[{"iade_no": iade_no, "tutar": D("120")}])
        for _ in range(2):
            try:
                GunlukFaizService.otomatik_acilis_calistir(sessiz=True)
            except Exception:
                pass
        self.assertEqual(len(self._kapatmalar(iade_no)), 1)
        self.assertEqual(self._borc_kalan(s2["fatura_no"]), D("0.00"))
        self.assertEqual(self._borc_kalan(s_acik["fatura_no"]), D("120.00"))


if __name__ == "__main__":
    unittest.main()
