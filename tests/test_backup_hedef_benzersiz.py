"""Yedek hedef: aynı yol / benzersiz klasör / mevcut yedeği koruma."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.servis_sistem import backup_service as bs
from database.servis_sistem.backup_service import BackupService


class BackupHedefBenzersizTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_benzersiz_mevcut_yedegi_korur(self):
        ust = self.root / "yedekler"
        onceki = ust / "YEDEK_20261210_120000"
        onceki.mkdir(parents=True)
        (onceki / "YEDEK_BILGI.json").write_text("{}", encoding="utf-8")
        yeni = BackupService._benzersiz_yedek_klasoru(ust, "20261210_120000")
        self.assertNotEqual(yeni.resolve(), onceki.resolve())
        self.assertTrue(onceki.exists())
        self.assertFalse(yeni.exists())
        self.assertTrue(str(yeni.name).startswith("YEDEK_20261210_120000"))

    def test_hedef_mevcut_yedek_klasoru_secilince_uzerine_yazmaz(self):
        mevcut = self.root / "YEDEK_ESKI"
        mevcut.mkdir()
        (mevcut / "dosya.txt").write_text("eski", encoding="utf-8")
        hedef = BackupService._hedef_kok_coz(
            bs.HEDEF_BU_BILGISAYAR,
            hedef_klasor=mevcut,
            damga="20261210_180000",
        )
        self.assertNotEqual(hedef.resolve(), mevcut.resolve())
        self.assertTrue(mevcut.exists())
        self.assertEqual((mevcut / "dosya.txt").read_text(encoding="utf-8"), "eski")

    def test_ayni_yol_kopyalama_yapmaz(self):
        src = self.root / "YEDEK_A"
        src.mkdir()
        (src / "a.txt").write_text("x", encoding="utf-8")
        logs: list[str] = []

        def _p(m, _pct=None):
            logs.append(m)

        out = BackupService._klasor_kopyala(src, src, _p)
        self.assertEqual(out.resolve(), src.resolve())
        self.assertTrue(any("aynı" in m.lower() or "ayni" in m.lower() for m in logs))

    def test_klasor_kopyala_dolu_hedefte_benzersiz_yazar(self):
        src = self.root / "YEDEK_SRC"
        dst = self.root / "YEDEK_20261210_190000"
        src.mkdir()
        dst.mkdir()
        (src / "yeni.txt").write_text("yeni", encoding="utf-8")
        (dst / "eski.txt").write_text("eski", encoding="utf-8")
        fiili = BackupService._klasor_kopyala(src, dst, lambda *_: None)
        self.assertNotEqual(fiili.resolve(), dst.resolve())
        self.assertTrue((dst / "eski.txt").is_file())
        self.assertTrue((fiili / "yeni.txt").is_file())
        BackupService._kopya_dogrula(src, fiili)

    def test_yerel_butunluk_pg_ve_bos(self):
        bos = self.root / "bos"
        bos.mkdir()
        self.assertFalse(BackupService._yerel_yedek_butunluk(bos)["ok"])
        iyi = self.root / "iyi"
        db = iyi / "01_veritabani"
        db.mkdir(parents=True)
        (db / "firma.dump").write_bytes(b"DUMPDATA")
        (iyi / "YEDEK_BILGI.json").write_text(
            json.dumps({"format": "cin-yedek-pg-v1"}), encoding="utf-8"
        )
        self.assertTrue(BackupService._yerel_yedek_butunluk(iyi)["ok"])


if __name__ == "__main__":
    unittest.main()
