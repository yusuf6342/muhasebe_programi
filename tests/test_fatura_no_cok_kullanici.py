"""Ortak fatura numarası: rezervasyon, çakışma, tekil kayıt ve düzeltme."""
from __future__ import annotations

import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from database import fatura_no_service as n
from database import fatura_no_duzeltme_service as dz
from database.alis_faturasi_service import AlisFaturasiService as Alis
from database.database import get_session
from database.models.alis_faturasi import AlisFaturasi
from database.models.finans import FinansHareketi
from database.models.satis_faturasi import SatisFaturasi
from database.models.stok import StokHareketi
from database.satis_faturasi_service import SatisFaturasiService as Satis
from tests import test_uzlasma_net_cari as temel


def _id():
    return uuid.uuid4().hex


class FaturaNoTest(unittest.TestCase):
    def setUp(self):
        temel._kurulum(self)

    def tearDown(self):
        temel._sokum(self)

    def alis_veri(self, no=None, mod="otomatik", oturum=None, **ek):
        v = {
            "fatura_tarihi": date(2026, 1, 6), "vade_tarihi": date(2026, 1, 6),
            "cari_id": self.tedarikci_id, "depo": "ANA DEPO",
            "odeme_tutari": Decimal("0"), "fatura_no": no,
            "_numara_modu": mod, "_olusturma_kimligi": oturum or _id(),
        }
        v.update(ek)
        return v

    def satir(self):
        return [{"urun_kodu": "U001", "urun_adi": "Masa", "miktar": Decimal("2"), "birim": "Adet",
                 "birim_fiyat": Decimal("100"), "iskonto_orani": Decimal("0"),
                 "kdv_orani": Decimal("20"), "lot_no": "LOT-N"}]

    def say(self, m):
        with get_session() as s:
            return int(s.scalar(select(func.count()).select_from(m)) or 0)

    def test_eszamanli_rezervasyon_ve_ayri_firma(self):
        ayni = _id()
        ilk = n.rezerv("alis", ayni)
        self.assertEqual(ilk, "ARAY000002")
        self.assertEqual(n.rezerv("alis", ayni), ilk)
        with ThreadPoolExecutor(max_workers=5) as ex:
            nolar = list(ex.map(lambda _: n.rezerv("alis", _id()), range(5)))
        self.assertEqual(len(set(nolar + [ilk])), 6)

        from database.database import Base
        with tempfile.TemporaryDirectory() as tmp:
            eng = create_engine(f"sqlite:///{(Path(tmp) / 'diger.db').as_posix()}")
            try:
                Base.metadata.create_all(eng)
                with Session(eng) as s:
                    self.assertEqual(n.ayir(s, "alis"), "ARAY000001")
                    s.commit()
            finally:
                eng.dispose()

    def test_eski_aday_cakismasi_otomatik_cozulur(self):
        ilk = Alis.kaydet(self.alis_veri("ARAY000002"), self.satir())
        ikinci = Alis.kaydet(self.alis_veri("ARAY000002"), self.satir())
        self.assertNotEqual(ilk.id, ikinci.id)
        self.assertNotEqual(ilk.fatura_no, ikinci.fatura_no)
        self.assertEqual(Decimal(str(ikinci.satirlar[0].miktar)), Decimal("2"))
        self.assertEqual(Alis.getir(ilk.id).fatura_no, "ARAY000002")

        o1, o2 = _id(), _id()
        s1 = n.rezerv("satis", o1)
        v1 = temel._veriler(self, net=temel.BRUT)
        v1.update(fatura_no=s1, _numara_modu="otomatik", _olusturma_kimligi=o1)
        f1 = Satis.kaydet(v1, temel.SATIR)
        v2 = dict(v1, _olusturma_kimligi=o2)
        f2 = Satis.kaydet(v2, temel.SATIR)
        self.assertNotEqual(f1.fatura_no, f2.fatura_no)

    def test_elle_numara_ve_sayac(self):
        for no in ("", "X" * 31, "AB\nCD"):
            with self.assertRaises(ValueError):
                Alis.kaydet(self.alis_veri(no, "elle"), self.satir())
        with self.assertRaises(n.NumaraCakismasi):
            Alis.kaydet(self.alis_veri(" aray000001 ", "elle"), self.satir())

        o = _id()
        ayrilan = n.rezerv("alis", o)
        with self.assertRaises(n.NumaraCakismasi):
            Alis.kaydet(self.alis_veri(ayrilan, "elle"), self.satir())
        yeni = n.rezerv("alis", o, yeniden=True)
        self.assertNotEqual(ayrilan, yeni)

        f = Alis.kaydet(self.alis_veri("ARAY000500", "elle"), self.satir())
        self.assertEqual(f.fatura_no, "ARAY000500")
        Alis.kaydet(self.alis_veri("OZEL-001", "elle"), self.satir())
        self.assertEqual(n.rezerv("alis", _id()), "ARAY000501")
        n.birak("alis", o)
        self.assertEqual(n.rezerv("alis", _id()), "ARAY000502")

    def test_tedarikci_mukerreri_yeniden_denenmez(self):
        Alis.kaydet(self.alis_veri(tedarikci_fatura_no="TED-1"), self.satir())
        once = self.say(AlisFaturasi)
        with self.assertRaises(ValueError) as h:
            Alis.kaydet(self.alis_veri("ARAY000001", tedarikci_fatura_no="TED-1"), self.satir())
        self.assertNotIsInstance(h.exception, n.NumaraCakismasi)
        self.assertEqual(self.say(AlisFaturasi), once)
        Alis.kaydet(self.alis_veri(tedarikci_fatura_no=""), self.satir())
        Alis.kaydet(self.alis_veri(tedarikci_fatura_no=None), self.satir())

    def test_yanit_kaybi_ve_mevcut_fatura(self):
        o = _id()
        no = n.rezerv("alis", o)
        v = self.alis_veri(no, oturum=o)
        f = Alis.kaydet(v, self.satir())
        once = (self.say(AlisFaturasi), self.say(StokHareketi))
        tekrar = Alis.kaydet(v, self.satir())
        self.assertEqual(tekrar.id, f.id)
        self.assertEqual((self.say(AlisFaturasi), self.say(StokHareketi)), once)

        g = Alis.getir(f.id)
        u = self.alis_veri(g.fatura_no, oturum=o, row_version=g.row_version)
        Alis.kaydet(u, self.satir(), f.id)
        with self.assertRaises(ValueError):
            Alis.kaydet(u, self.satir(), f.id)
        self.assertEqual(self.say(AlisFaturasi), once[0])
        self.assertEqual(Alis.getir(f.id).fatura_no, no)

    def test_sinirli_deneme_ve_baglanti_hatasi(self):
        cagri = []

        @n.kayit_korumasi("alis")
        def hep_cakis(veriler, satirlar, fatura_id=None):
            cagri.append(1)
            raise n.NumaraCakismasi("çakışma")

        with self.assertRaises(n.NumaraCakismasi):
            hep_cakis(self.alis_veri("ARAY000001"), self.satir())
        self.assertEqual(len(cagri), 3)

        cagri.clear()

        @n.kayit_korumasi("alis")
        def baglanti(veriler, satirlar, fatura_id=None):
            cagri.append(1)
            raise OperationalError("select", {}, Exception("bağlantı yok"))

        with self.assertRaises(OperationalError):
            baglanti(self.alis_veri("ARAY000001"), self.satir())
        self.assertEqual(len(cagri), 1)

    def test_islem_ortasi_hata_geri_alinir(self):
        o = _id()
        no = n.rezerv("alis", o)
        v = self.alis_veri(no, oturum=o)
        once = (self.say(AlisFaturasi), self.say(StokHareketi))
        with patch.object(Alis, "_cari_finans_yaz", side_effect=ValueError("ara hata")):
            with self.assertRaises(ValueError):
                Alis.kaydet(v, self.satir())
        self.assertEqual((self.say(AlisFaturasi), self.say(StokHareketi)), once)
        f = Alis.kaydet(v, self.satir())
        self.assertEqual(f.fatura_no, no)

    def test_kayitli_numara_duzeltmesi_mali_hareketi_korur(self):
        v = self.alis_veri(odeme_tutari=Decimal("50"), odeme_hesabi="TEST KASA", odeme_sekli="NAKİT / KASA")
        f = Alis.kaydet(v, self.satir())
        eski = f.fatura_no

        def durum():
            with get_session() as s:
                st = [(h.id, h.belge_no) for h in s.scalars(select(StokHareketi).order_by(StokHareketi.id))]
                fi = [(h.id, h.belge_no, str(h.tutar)) for h in s.scalars(select(FinansHareketi).order_by(FinansHareketi.id))]
                return st, fi

        once = durum()
        with self.assertRaises(ValueError):
            dz.duzelt("alis", f.id, "ARAY000900", "", beklenen_versiyon=f.row_version)
        g = dz.duzelt("alis", f.id, "ARAY000900", "Yanlış numara", beklenen_versiyon=f.row_version)
        sonra = durum()
        self.assertEqual(g.id, f.id)
        self.assertEqual(g.fatura_no, "ARAY000900")
        self.assertEqual([x[0] for x in once[0]], [x[0] for x in sonra[0]])
        self.assertEqual([(x[0], x[2]) for x in once[1]], [(x[0], x[2]) for x in sonra[1]])
        self.assertTrue(any(x[1] == "ARAY000900" for x in sonra[0]))
        self.assertFalse(any(eski in (x[1] or "") for x in sonra[0] + sonra[1]))
        with get_session() as s:
            iz = s.execute(select(n._D).where(n._D.c.fatura_id == f.id)).mappings().all()
            self.assertEqual(len(iz), 1)
            self.assertEqual(iz[0]["eski_no"], eski)
        self.assertEqual(n.rezerv("alis", _id()), "ARAY000901")

        with get_session() as s:
            s.execute(update(AlisFaturasi).where(AlisFaturasi.id == f.id).values(onaylandi=True))
        with self.assertRaises(ValueError):
            dz.duzelt("alis", f.id, "ARAY000950", "Onaylı deneme")


if __name__ == "__main__":
    unittest.main()
