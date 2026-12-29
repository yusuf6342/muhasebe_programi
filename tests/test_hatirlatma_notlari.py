"""Hatırlatma notları — izole veritabanı, denetimli saat. Gerçek bekleme yok."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from database.database import _aktif_engine_bagla, company_db, get_session
from database.models.aktivite import Aktivite, AktiviteTuru
from database.session_manager import oturum


def _pragma(dbapi_connection, _rec):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


KULLANICILAR = [
    {"id": 1, "ad_soyad": "Ayşe", "kullanici_adi": "ayse", "etiket": "Ayşe (ayse)"},
    {"id": 2, "ad_soyad": "Burak", "kullanici_adi": "burak", "etiket": "Burak (burak)"},
    {"id": 3, "ad_soyad": "Cem", "kullanici_adi": "cem", "etiket": "Cem (cem)"},
]


class HatirlatmaNotuTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="hat_")
        cls.db_path = Path(cls._tmpdir.name) / "firma.db"
        eng = create_engine(
            f"sqlite:///{cls.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 88
        company_db._db_path = cls.db_path
        cls._engine = eng
        cls._donem = patch(
            "database.donem_service.DonemService.kayit_izinli_mi", return_value=True
        )
        cls._donem.start()

    @classmethod
    def tearDownClass(cls):
        cls._donem.stop()
        cls._engine.dispose()
        cls._tmpdir.cleanup()

    def setUp(self):
        oturum.clear()
        self._kullanici(1)
        oturum.set_company(
            company_id=88,
            firma_kodu="HAT",
            firma_unvan="Hatırlatma Test",
            firma_uid="hat-test",
            db_path=str(self.db_path),
        )
        from database.aktivite_service import AktiviteService
        from database.hatirlatma_notu_service import HatirlatmaNotuService

        AktiviteService._schema_hazir = False
        AktiviteService.ensure_schema(self._engine)
        from database.models.aktivite import (
            AktiviteHatirlatmaAlici,
            AktiviteHatirlatmaNotu,
            AktiviteHatirlatmaOturum,
        )

        with get_session() as s:
            s.query(AktiviteHatirlatmaAlici).delete()
            s.query(AktiviteHatirlatmaNotu).delete()
            s.query(AktiviteHatirlatmaOturum).delete()
            s.query(Aktivite).delete()
        self.svc = HatirlatmaNotuService
        self._izin = patch.object(
            HatirlatmaNotuService, "firma_kullanicilari", return_value=list(KULLANICILAR)
        )
        self._izin.start()
        self.t0 = datetime(2026, 12, 28, 10, 0, 0)

    def tearDown(self):
        self._izin.stop()

    def _kullanici(self, uid):
        oturum.set_user(
            user_id=uid,
            kullanici_adi=f"u{uid}",
            ad_soyad=f"U{uid}",
            role_kod="YONETICI",
            role_ad="Yönetici",
            permissions=set(),
        )

    def _not(self, baslik, *, alicilar, vade=None, tekrar=30):
        return self.svc.kaydet(
            {
                "baslik": baslik,
                "metin": f"{baslik} metni",
                "ilk_vade": vade or self.t0,
                "tekrar_dakika": tekrar,
                "alici_user_idleri": alicilar,
            },
            simdi=self.t0 - timedelta(hours=1),
        )

    def _goster(self, uid, an, anahtar="oturum-a"):
        aday = self.svc.siradaki(uid, anahtar, simdi=an)
        if aday is None:
            return None
        self.assertTrue(self.svc.gosterildi(aday["id"], uid, anahtar, simdi=an))
        return aday

    def test_gelecek_erken_acilmaz_ve_yalniz_secilen_alir(self):
        kayit = self._not("Tek alıcı", alicilar=[2])
        self.assertEqual(kayit["tekrar_dakika"], 30)
        self.assertIsNone(self.svc.siradaki(2, "b", simdi=self.t0 - timedelta(minutes=1)))
        self.assertIsNone(self.svc.siradaki(1, "a", simdi=self.t0))
        self.assertIsNone(self.svc.siradaki(3, "c", simdi=self.t0))
        aday = self.svc.siradaki(2, "b", simdi=self.t0)
        self.assertEqual(aday["id"], kayit["id"])
        self.assertEqual(aday["baslik"], "Tek alıcı")

    def test_tekrar_araligi_ve_gecersiz_sure(self):
        ozel = self._not("Özel", alicilar=[1], tekrar=45)
        self.assertEqual(ozel["tekrar_dakika"], 45)
        with self.assertRaises(ValueError):
            self._not("Sıfır", alicilar=[1], tekrar=0)
        with self.assertRaises(ValueError):
            self.svc.kaydet(
                {
                    "baslik": "Alıcısız",
                    "metin": "x",
                    "ilk_vade": self.t0,
                    "tekrar_dakika": 30,
                    "alici_user_idleri": [],
                },
                simdi=self.t0,
            )
        saat, bos = __import__(
            "database.hatirlatma_notu_service", fromlist=["ilk_vade_birlestir"]
        ).ilk_vade_birlestir(self.t0.date(), "")
        self.assertTrue(bos)
        self.assertEqual(saat.hour, 0)
        self.assertEqual(saat.minute, 0)

    def test_uc_not_birer_dakika_ve_sonraki_tur(self):
        a = self._not("A", alicilar=[1])
        b = self._not("B", alicilar=[1])
        c = self._not("C", alicilar=[1])
        self.assertEqual(self._goster(1, self.t0)["id"], a["id"])
        self.assertIsNone(self.svc.siradaki(1, "oturum-a", simdi=self.t0 + timedelta(seconds=30)))
        self.assertEqual(self._goster(1, self.t0 + timedelta(seconds=60))["id"], b["id"])
        self.assertEqual(self._goster(1, self.t0 + timedelta(seconds=120))["id"], c["id"])
        self.assertEqual(self._goster(1, self.t0 + timedelta(minutes=30))["id"], a["id"])
        self.assertEqual(self._goster(1, self.t0 + timedelta(minutes=31))["id"], b["id"])
        self.assertEqual(self._goster(1, self.t0 + timedelta(minutes=32))["id"], c["id"])
        farkli = self._not("D", alicilar=[1], tekrar=15)
        an = self.t0 + timedelta(minutes=33)
        self.assertEqual(self._goster(1, an)["id"], farkli["id"])
        self.assertEqual(
            self.svc.getir(farkli["id"])["alicilar"][0]["sonraki_vade"],
            an + timedelta(minutes=15),
        )

    def test_kuyruk_gecikmesi_sayaci_gostermeden_tuketmez(self):
        kayit = self._not("Geciken", alicilar=[1])
        aday = self.svc.siradaki(1, "oturum-a", simdi=self.t0 + timedelta(minutes=5))
        self.assertEqual(aday["id"], kayit["id"])
        self.assertEqual(self.svc.getir(kayit["id"])["alicilar"][0]["sonraki_vade"], self.t0)
        gosterim = self.t0 + timedelta(minutes=5)
        self.assertTrue(self.svc.gosterildi(kayit["id"], 1, "oturum-a", simdi=gosterim))
        self.assertEqual(
            self.svc.getir(kayit["id"])["alicilar"][0]["sonraki_vade"],
            gosterim + timedelta(minutes=30),
        )

    def test_kullanici_kuyruklari_bagimsiz(self):
        kayit = self._not("Ortak", alicilar=[1, 2])
        self.assertIsNotNone(self._goster(1, self.t0, "s1"))
        self.assertIsNotNone(self.svc.siradaki(2, "s2", simdi=self.t0))
        self._kullanici(3)
        self.assertEqual(self.svc.listele(filtre="acik"), [])
        with self.assertRaises(ValueError):
            self.svc.getir(kayit["id"])

    def test_kapat_tamamlamaz_tamamla_herkesi_durdurur(self):
        kayit = self._not("Kapat", alicilar=[1, 2])
        self._goster(1, self.t0, "s1")
        self.assertTrue(self.svc.acik_mi(kayit["id"]))
        self.assertEqual(
            self.svc.getir(kayit["id"])["alicilar"][0]["sonraki_vade"],
            self.t0 + timedelta(minutes=30),
        )
        self.svc.tamamla(kayit["id"], simdi=self.t0 + timedelta(minutes=1))
        self.assertFalse(self.svc.acik_mi(kayit["id"]))
        self.assertIsNone(self.svc.siradaki(1, "s1", simdi=self.t0 + timedelta(minutes=40)))
        self.assertIsNone(self.svc.siradaki(2, "s2", simdi=self.t0 + timedelta(minutes=40)))
        self.svc.kaydet(
            {
                "id": kayit["id"],
                "baslik": "Kapat",
                "metin": "yalnız metin",
                "ilk_vade": self.t0,
                "tekrar_dakika": 30,
                "alici_user_idleri": [1, 2],
            },
            simdi=self.t0 + timedelta(minutes=2),
        )
        self.assertEqual(self.svc.getir(kayit["id"])["durum"], "TAMAMLANDI")
        self.assertIsNone(self.svc.siradaki(1, "s1", simdi=self.t0 + timedelta(hours=2)))

    def test_kacan_tekrarlar_yigilmaz_ve_ikinci_oturum_cogaltmaz(self):
        kayit = self._not("Uyku", alicilar=[1])
        gec = self.t0 + timedelta(hours=3)
        self.assertEqual(self._goster(1, gec, "bir")["id"], kayit["id"])
        self.assertIsNone(self.svc.siradaki(1, "iki", simdi=gec + timedelta(seconds=10)))
        self.assertIsNone(self.svc.siradaki(1, "bir", simdi=gec + timedelta(minutes=1)))
        self.assertIsNotNone(self.svc.siradaki(1, "bir", simdi=gec + timedelta(minutes=30)))

    def test_alici_cikinca_bildirim_durur(self):
        kayit = self._not("Alıcı", alicilar=[1, 2])
        self.svc.kaydet(
            {
                "id": kayit["id"],
                "baslik": "Alıcı",
                "metin": "Alıcı metni",
                "ilk_vade": self.t0,
                "tekrar_dakika": 30,
                "alici_user_idleri": [2],
            },
            simdi=self.t0 - timedelta(minutes=10),
        )
        self.assertIsNone(self.svc.siradaki(1, "s1", simdi=self.t0))
        self.assertIsNotNone(self.svc.siradaki(2, "s2", simdi=self.t0))

    def test_aktivite_listesi_notlari_gorev_diye_gostermez(self):
        from database.aktivite_service import AktiviteService

        self._not("Gizli görev değil", alicilar=[1])
        konular = [a["konu"] for a in AktiviteService.listele(filtre="acik")]
        self.assertNotIn("Gizli görev değil", konular)
        with get_session() as s:
            tur = s.scalar(select(AktiviteTuru).where(AktiviteTuru.kod == "HATIRLATMA_NOTU"))
            self.assertIsNotNone(tur)
            adet = len(list(s.scalars(select(Aktivite.id))))
        self.assertGreaterEqual(adet, 1)

    def test_ses_hatasi_cokertmez(self):
        from hatirlatma_notu_ui import bildirim_sesi_cal

        with patch("winsound.PlaySound", side_effect=RuntimeError("sessiz")):
            self.assertFalse(bildirim_sesi_cal())


if __name__ == "__main__":
    unittest.main()
