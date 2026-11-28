"""Fatura ile Kapat / Mahsup kabul senaryoları — geçici test DB."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from database.acik_kalem_service import AcikKalemService
from database.database import get_session
from database.fatura_mahsup_service import islem_geri_al, karsi_belgeler, uygula
from database.models.cari import Cari, CariKapatma, SatisHareketi
from tests import test_tahsilat_makbuzu as _servis_testi

D = Decimal


def _borc(s, cari_id, belge, tutar, tarih=date(2026, 1, 10)):
    h = SatisHareketi(
        cari_id=cari_id,
        satis_tarihi=tarih,
        belge_no=belge,
        satis_tutari=D(tutar),
        kalan_acik_tutar=D(tutar),
    )
    s.add(h)
    s.flush()
    return h.id


def _avans(s, cari_id, belge, tutar, tarih=date(2026, 2, 1)):
    h = SatisHareketi(
        cari_id=cari_id,
        satis_tarihi=tarih,
        belge_no=belge,
        satis_tutari=D("0"),
        kalan_acik_tutar=-D(tutar),
    )
    s.add(h)
    s.flush()
    return h.id


def _kalan(hid):
    with get_session() as s:
        return D(str(s.get(SatisHareketi, hid).kalan_acik_tutar))


def _avans_kalan(cari_id, belge):
    with get_session() as s:
        h = s.scalar(
            select(SatisHareketi).where(
                SatisHareketi.cari_id == cari_id,
                SatisHareketi.belge_no == belge,
                SatisHareketi.satis_tutari == 0,
            )
        )
        return D("0") if h is None else -D(str(h.kalan_acik_tutar))


class FaturaMahsupTest(unittest.TestCase):
    def setUp(self):
        _servis_testi.TahsilatMakbuzuTest.setUp(self)
        with get_session() as s:
            AcikKalemService.schema_hazirla(s.get_bind())
            c = Cari(cari_kodu="M940", unvan="MAHSUP TEST", cari_turu="Müşteri")
            s.add(c)
            s.flush()
            self.cid = c.id

    def tearDown(self):
        _servis_testi.TahsilatMakbuzuTest.tearDown(self)

    def test_01_640_iade_640_satis_ikisi_kapanir(self):
        with get_session() as s:
            sid = _borc(s, self.cid, "SF-640", "640")
            aid = _avans(s, self.cid, "IAD-640", "640")
        r = uygula(
            self.cid,
            "IAD-640",
            "SATIS_IADE",
            [{"hareket_id": sid, "tutar": "640"}],
        )
        self.assertEqual(r["kapanan"], D("640.00"))
        self.assertEqual(_kalan(sid), D("0.00"))
        self.assertEqual(_avans_kalan(self.cid, "IAD-640"), D("0.00"))

    def test_02_640_iade_1000_satis_360_kalir(self):
        with get_session() as s:
            sid = _borc(s, self.cid, "SF-1000", "1000")
            _avans(s, self.cid, "IAD-640b", "640")
        uygula(
            self.cid,
            "IAD-640b",
            "SATIS_IADE",
            [{"hareket_id": sid, "tutar": "640"}],
        )
        self.assertEqual(_kalan(sid), D("360.00"))
        self.assertEqual(_avans_kalan(self.cid, "IAD-640b"), D("0.00"))

    def test_03_640_iade_500_satis_140_kalan_sonra_odeme(self):
        with get_session() as s:
            sid = _borc(s, self.cid, "SF-500", "500")
            _avans(s, self.cid, "IAD-640c", "640")
        uygula(
            self.cid,
            "IAD-640c",
            "SATIS_IADE",
            [{"hareket_id": sid, "tutar": "500"}],
        )
        self.assertEqual(_kalan(sid), D("0.00"))
        self.assertEqual(_avans_kalan(self.cid, "IAD-640c"), D("140.00"))
        # Kalan 140 gerçek iade ödemesi (alacak etkisi) ile kapanır
        with get_session() as s:
            AcikKalemService.alacak_etkisi(
                s,
                self.cid,
                D("140"),
                belge_no="ODM-TEST-140",
                tarih=date.today(),
                kaynak_tur="ODEME",
                fazla="AVANS",
            )
        # Ödeme avansı ayrı; iade avansı hâlâ 140 — kullanıcı iade avansını
        # ayrıca mahsup/ödeme ile düşer. Burada iade avansını doğrudan düşelim:
        with get_session() as s:
            av = s.scalar(
                select(SatisHareketi).where(
                    SatisHareketi.belge_no == "IAD-640c",
                    SatisHareketi.satis_tutari == 0,
                )
            )
            AcikKalemService._ekle(s, av, D("140"))
        self.assertEqual(_avans_kalan(self.cid, "IAD-640c"), D("0.00"))

    def test_04_640_iade_iki_satisa_dagilir(self):
        with get_session() as s:
            a = _borc(s, self.cid, "SF-400", "400", date(2026, 1, 1))
            b = _borc(s, self.cid, "SF-240", "240", date(2026, 1, 2))
            _avans(s, self.cid, "IAD-640d", "640")
        uygula(
            self.cid,
            "IAD-640d",
            "SATIS_IADE",
            [
                {"hareket_id": a, "tutar": "400"},
                {"hareket_id": b, "tutar": "240"},
            ],
        )
        self.assertEqual(_kalan(a), D("0.00"))
        self.assertEqual(_kalan(b), D("0.00"))
        self.assertEqual(_avans_kalan(self.cid, "IAD-640d"), D("0.00"))

    def test_05_onceki_tahsilat_tekrar_sayilmaz(self):
        with get_session() as s:
            sid = _borc(s, self.cid, "SF-1000b", "1000")
            _avans(s, self.cid, "IAD-640e", "640")
        # 300 tahsilat
        with get_session() as s:
            AcikKalemService.kapat(
                s,
                self.cid,
                D("300"),
                belge_no="THS-300",
                kaynak_tur="TAHSILAT",
                dagitim=[(sid, D("300"))],
                fifo=False,
            )
        self.assertEqual(_kalan(sid), D("700.00"))
        uygula(
            self.cid,
            "IAD-640e",
            "SATIS_IADE",
            [{"hareket_id": sid, "tutar": "640"}],
        )
        self.assertEqual(_kalan(sid), D("60.00"))

    def test_06_alis_1500_iade_400(self):
        with get_session() as s:
            # Tedarikçi borç: negatif tutar/kalan
            h = SatisHareketi(
                cari_id=self.cid,
                satis_tarihi=date(2026, 1, 5),
                belge_no="AF-1500",
                satis_tutari=D("-1500"),
                kalan_acik_tutar=D("-1500"),
            )
            s.add(h)
            s.flush()
            sid = h.id
            _avans(s, self.cid, "AIAD-400", "400")
        uygula(
            self.cid,
            "AIAD-400",
            "ALIS_IADE",
            [{"hareket_id": sid, "tutar": "400"}],
        )
        self.assertEqual(_kalan(sid), D("-1100.00"))
        self.assertEqual(_avans_kalan(self.cid, "AIAD-400"), D("0.00"))

    def test_satis_ve_iadeden_ayni_sonuc(self):
        with get_session() as s:
            sid = _borc(s, self.cid, "SF-X", "500")
            aid = _avans(s, self.cid, "IAD-X", "500")
        # Satıştan başlat
        r1 = uygula(
            self.cid,
            "SF-X",
            "SATIS",
            [{"hareket_id": aid, "tutar": "200"}],
            islem_kimligi="kimlik-a",
        )
        self.assertEqual(r1["kapanan"], D("200.00"))
        self.assertEqual(_kalan(sid), D("300.00"))
        self.assertEqual(_avans_kalan(self.cid, "IAD-X"), D("300.00"))
        # İadeden devam
        r2 = uygula(
            self.cid,
            "IAD-X",
            "SATIS_IADE",
            [{"hareket_id": sid, "tutar": "300"}],
            islem_kimligi="kimlik-b",
        )
        self.assertEqual(r2["kapanan"], D("300.00"))
        self.assertEqual(_kalan(sid), D("0.00"))
        self.assertEqual(_avans_kalan(self.cid, "IAD-X"), D("0.00"))

    def test_cift_tiklama_mukerrer_yok(self):
        with get_session() as s:
            sid = _borc(s, self.cid, "SF-Y", "100")
            _avans(s, self.cid, "IAD-Y", "100")
        kimlik = "aynı-kimlik-1"
        r1 = uygula(
            self.cid,
            "IAD-Y",
            "SATIS_IADE",
            [{"hareket_id": sid, "tutar": "100"}],
            islem_kimligi=kimlik,
        )
        r2 = uygula(
            self.cid,
            "IAD-Y",
            "SATIS_IADE",
            [{"hareket_id": sid, "tutar": "100"}],
            islem_kimligi=kimlik,
        )
        self.assertTrue(r2.get("tekrar"))
        self.assertEqual(r1["kapanan"], r2["kapanan"])
        with get_session() as s:
            n = s.scalar(
                select(CariKapatma)
                .where(CariKapatma.islem_kimligi == kimlik, CariKapatma.iptal.is_(False))
            )
            adet = len(
                list(
                    s.scalars(
                        select(CariKapatma).where(
                            CariKapatma.islem_kimligi == kimlik,
                            CariKapatma.iptal.is_(False),
                        )
                    )
                )
            )
        self.assertEqual(adet, 1)

    def test_geri_al_iki_taraf(self):
        with get_session() as s:
            sid = _borc(s, self.cid, "SF-Z", "250")
            _avans(s, self.cid, "IAD-Z", "250")
        r = uygula(
            self.cid,
            "IAD-Z",
            "SATIS_IADE",
            [{"hareket_id": sid, "tutar": "250"}],
        )
        g = islem_geri_al(r["islem_kimligi"])
        self.assertEqual(g["geri_alinan"], D("250.00"))
        self.assertEqual(_kalan(sid), D("250.00"))
        self.assertEqual(_avans_kalan(self.cid, "IAD-Z"), D("250.00"))
        with self.assertRaises(ValueError):
            islem_geri_al(r["islem_kimligi"])

    def test_farkli_cari_engellenir(self):
        with get_session() as s:
            c2 = Cari(cari_kodu="M941", unvan="BAŞKA", cari_turu="Müşteri")
            s.add(c2)
            s.flush()
            cid2 = c2.id
            sid = _borc(s, cid2, "SF-DIGER", "100")
            _avans(s, self.cid, "IAD-KENDI", "100")
        with self.assertRaises(Exception):
            uygula(
                self.cid,
                "IAD-KENDI",
                "SATIS_IADE",
                [{"hareket_id": sid, "tutar": "100"}],
            )

    def test_otomatik_secim_yok_liste_bos_degil_ama_kapatilacak_sifir(self):
        with get_session() as s:
            _borc(s, self.cid, "SF-LIST", "100")
            _avans(s, self.cid, "IAD-LIST", "100")
        liste = karsi_belgeler(self.cid, "IAD-LIST", "SATIS_IADE")
        self.assertTrue(any(x["belge_no"] == "SF-LIST" for x in liste))
        self.assertTrue(all(D(str(x.get("kapatilacak") or 0)) == 0 for x in liste))


if __name__ == "__main__":
    unittest.main()
