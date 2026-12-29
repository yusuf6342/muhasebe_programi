"""Yönetici manuel şifre belirleme — izole sistem veritabanı."""

from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database.session_manager import oturum
from database.system.auth_service import AuthService
from database.system.models import AuditLog, Company, Role, SystemBase, User, UserCompany
from database.system.password import hash_parola, parola_dogrula
from database.system.user_service import UserService


class ManuelSifreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_engine(f"sqlite:///{(Path(self.tmp.name) / 'sistem.db').as_posix()}")
        SystemBase.metadata.create_all(self.engine)
        S = sessionmaker(bind=self.engine, expire_on_commit=False)

        @contextmanager
        def oturum_ac():
            s = S()
            try:
                yield s
                s.commit()
            except Exception:
                s.rollback()
                raise
            finally:
                s.close()

        self.db = oturum_ac
        self.yama = patch("database.system.user_service.get_system_session", oturum_ac)
        self.yama.start()
        with self.db() as s:
            yon = Role(kod="YONETICI", ad="Yönetici")
            sat = Role(kod="SATIS", ad="Satış")
            firma = Company(firma_uid="u1", firma_kodu="T1", unvan="Test", db_path="x")
            s.add_all([yon, sat, firma])
            s.flush()
            self.yon_rol, self.sat_rol, self.firma = yon.id, sat.id, firma.id
            a = User(kullanici_kodu="A1", ad_soyad="Test Yönetici", kullanici_adi="testadmin",
                     parola_hash=hash_parola("admin-123"), role_id=yon.id)
            h = User(kullanici_kodu="H1", ad_soyad="Hedef Kullanıcı", kullanici_adi="hedef",
                     parola_hash=hash_parola("eski-123"), role_id=sat.id, sifre_degistirmeli=True,
                     hizli_pin_hash=hash_parola("4321"), varsayilan_firma_id=firma.id)
            d = User(kullanici_kodu="D1", ad_soyad="Diğer", kullanici_adi="diger",
                     parola_hash=hash_parola("diger-123"), role_id=sat.id)
            s.add_all([a, h, d])
            s.flush()
            s.add(UserCompany(user_id=h.id, company_id=firma.id))
            self.admin, self.hedef, self.diger = a.id, h.id, d.id
            self.diger_hash, self.pin = d.parola_hash, h.hizli_pin_hash
        self._giris(self.admin, "YONETICI")

    def tearDown(self):
        self.yama.stop()
        oturum.clear()
        self.engine.dispose()
        self.tmp.cleanup()

    def _giris(self, uid, rol, izinler=()):
        oturum.clear()
        oturum.set_user(user_id=uid, kullanici_adi="t", ad_soyad="T", role_kod=rol,
                        role_ad=rol, permissions=set(izinler))

    def _u(self, uid):
        with self.db() as s:
            return s.get(User, uid)

    def test_kalici_sifre_ve_korunan_alanlar(self):
        UserService.manuel_sifre_belirle(self.hedef, "Yeni-Sifre1", "Yeni-Sifre1")
        u = self._u(self.hedef)
        self.assertFalse(u.sifre_degistirmeli)
        self.assertTrue(u.parola_hash.startswith("pbkdf2_sha256$120000$"))
        self.assertNotIn("Yeni-Sifre1", u.parola_hash)
        self.assertTrue(parola_dogrula("Yeni-Sifre1", u.parola_hash))
        self.assertEqual((u.role_id, u.hizli_pin_hash, u.varsayilan_firma_id), (self.sat_rol, self.pin, self.firma))
        self.assertEqual(self._u(self.diger).parola_hash, self.diger_hash)
        with self.db() as s:
            self.assertEqual([c.company_id for c in s.get(User, self.hedef).companies], [self.firma])
            kayitlar = s.scalars(select(AuditLog)).all()
            self.assertEqual([k.islem_turu for k in kayitlar], ["manuel_sifre_belirleme"])
            for k in kayitlar:
                self.assertNotIn("Yeni-Sifre1", repr(vars(k)))
            AuthService.giris(s, "hedef", "Yeni-Sifre1")
            self.assertFalse(oturum.sifre_degistirmeli)

    def test_uyumsuz_ve_kisa_sifre(self):
        once = self._u(self.hedef).parola_hash
        with self.assertRaises(ValueError):
            UserService.manuel_sifre_belirle(self.hedef, "Yeni-Sifre1", "Yeni-Sifre2")
        with self.assertRaises(ValueError):
            UserService.manuel_sifre_belirle(self.hedef, "12345", "12345")
        self.assertEqual(self._u(self.hedef).parola_hash, once)

    def test_yetki_islem_aninda_dogrulanir(self):
        once = self._u(self.hedef).parola_hash
        self._giris(self.diger, "SATIS", {"kullanici_yonetme"})
        self.assertFalse(UserService.manuel_sifre_yetkisi())
        with self.assertRaises(PermissionError):
            UserService.manuel_sifre_belirle(self.hedef, "Yeni-Sifre1", "Yeni-Sifre1")
        self._giris(self.admin, "YONETICI")
        with self.db() as s:
            s.get(User, self.admin).role_id = self.sat_rol
        with self.assertRaises(PermissionError):
            UserService.manuel_sifre_belirle(self.hedef, "Yeni-Sifre1", "Yeni-Sifre1")
        self.assertEqual(self._u(self.hedef).parola_hash, once)

    def test_gecici_ve_kendi_sifresi_korunur(self):
        gecici = UserService.sifre_sifirla(self.hedef)
        u = self._u(self.hedef)
        self.assertTrue(u.sifre_degistirmeli)
        self.assertTrue(parola_dogrula(gecici, u.parola_hash))
        with self.assertRaises(ValueError):
            with self.db() as s:
                AuthService.sifre_degistir(s, self.hedef, "yanlis", "Baska-123")

    def test_yeni_kullanici(self):
        temel = {"kullanici_kodu": "Y1", "ad_soyad": "Yeni", "kullanici_adi": "yeni", "role_id": self.sat_rol}
        with self.assertRaises(ValueError):
            UserService.ekle({**temel, "manuel_sifre": True, "parola": "abcdef", "parola_tekrar": "abcdeg"})
        uid, gecici = UserService.ekle({**temel, "manuel_sifre": True, "parola": "abcdef", "parola_tekrar": "abcdef"})
        self.assertIsNone(gecici)
        self.assertFalse(self._u(uid).sifre_degistirmeli)
        uid2, gecici2 = UserService.ekle({**temel, "kullanici_kodu": "Y2", "kullanici_adi": "yeni2"})
        self.assertTrue(gecici2)
        self.assertTrue(self._u(uid2).sifre_degistirmeli)

    def test_ekranlar(self):
        import sistem_ui

        kok = tk.Tk()
        kok.withdraw()
        try:
            k = UserService.getir(self.hedef)
            secim = sistem_ui.SifreSifirlaSecimDialog(kok, k)
            metinler = [w.cget("text") for w in secim.winfo_children()[0].winfo_children()
                        if w.winfo_class() == "TButton"]
            self.assertEqual(metinler, ["Manuel Şifre Belirle", "Otomatik Geçici Şifre Oluştur", "İptal"])
            secim.destroy()
            self.assertIsNone(secim.result)

            dlg = sistem_ui.ManuelSifreDialog(kok, k)
            etiketler = [w.cget("text") for w in dlg.winfo_children()[0].winfo_children()
                         if w.winfo_class() == "TLabel"]
            self.assertIn("Hedef Kullanıcı", etiketler)
            self.assertIn("H1", etiketler)
            dlg.alanlar.goster.set(True)
            dlg.alanlar.gorunum()
            self.assertEqual(dlg.alanlar.yeni.cget("show"), "")
            dlg.alanlar.yeni.insert(0, "Ekran-123")
            dlg.alanlar.tekrar.insert(0, "Ekran-124")
            with patch.object(sistem_ui.messagebox, "showerror") as hata:
                dlg._kaydet()
                hata.assert_called_once()
            self.assertFalse(dlg.result)
            dlg.alanlar.tekrar.delete(0, "end")
            dlg.alanlar.tekrar.insert(0, "Ekran-123")
            dlg._kaydet()
            self.assertTrue(dlg.result)
            self.assertTrue(parola_dogrula("Ekran-123", self._u(self.hedef).parola_hash))

            with patch.object(sistem_ui.CompanyMgmtService, "ozet_liste_herkese", return_value=[]):
                yeni = sistem_ui.KullaniciDialog(kok)
            for a, v in (("kullanici_kodu", "E1"), ("ad_soyad", "Ekran"), ("kullanici_adi", "ekran")):
                yeni.alanlar[a].insert(0, v)
            yeni.sifre_yontemi.set("MANUEL")
            yeni._sifre_yontemi_uygula()
            yeni.sifre_alanlari.yeni.insert(0, "Kart-123")
            yeni.sifre_alanlari.tekrar.insert(0, "Kart-123")
            yeni._kaydet()
            self.assertTrue(yeni.result)
            with self.db() as s:
                u = s.scalar(select(User).where(User.kullanici_adi == "ekran"))
                self.assertFalse(u.sifre_degistirmeli)
                self.assertTrue(parola_dogrula("Kart-123", u.parola_hash))
        finally:
            kok.destroy()


if __name__ == "__main__":
    unittest.main()
