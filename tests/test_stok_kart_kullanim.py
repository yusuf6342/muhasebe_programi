"""Hareketsiz stok kartında ana birim değişikliği ve kalıcı silme (izole veritabanı)."""
from __future__ import annotations

import sys
import threading
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402

from database import stok_kart_kilit as kilit  # noqa: E402
from database import stok_kart_kullanim_service as kul  # noqa: E402
from database.access import AccessError  # noqa: E402
from database.database import get_session  # noqa: E402
from database.models.deleted_record import DeletedRecordLog  # noqa: E402
from database.models.stok import Depo, StokBarkod, StokBirim, StokFiyati, StokHareketi, StokKarti, StokSecenek  # noqa: E402
from database.session_manager import oturum  # noqa: E402
from database.stok_service import StokService  # noqa: E402
from stok_test_ortami import StokOrtami  # noqa: E402

GUN = date(2026, 3, 10)


def kaydet(sid, kod, ad="Kart", birim="Adet", fiyatlar=(), birimler=None, barkodlar=None, **ek):
    v = {"stok_id": sid, "stok_kodu": kod, "stok_adi": ad, "birim": birim, "kdv_orani": "20", **ek}
    return StokService.stok_kaydi(v, list(fiyatlar), birimler=birimler, barkodlar=barkodlar)


def say(model, **kosul):
    with get_session() as s:
        q = select(func.count()).select_from(model)
        for k, v in kosul.items():
            q = q.where(getattr(model, k) == v)
        return s.scalar(q)


def hareket(sid, tur="GİRİŞ", miktar=10, tarih=GUN, depo="ANA DEPO", no="H1"):
    with get_session() as s:
        did = s.scalar(select(Depo.id).where(Depo.ad == depo))
        s.add(StokHareketi(tarih=tarih, hareket_turu=tur, belge_no=no, stok_id=sid, depo_id=did,
                           miktar=D(miktar), birim_maliyet=D(0)))


class KullanimTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("kullanim")
        self.addCleanup(self.o.kapat)
        p = patch("database.user_audit.audit_document")
        self.audit = p.start()
        self.addCleanup(p.stop)

    def test_hareketsiz_kart_guncellenir_ve_silinir(self):
        sid = self.o.urun_ekle("B1", "Boş Kart")
        d = kul.kart_durumu(sid)
        self.assertTrue(d["birim_degisebilir"] and d["silinebilir"])
        kaydet(sid, "B2", "Yeni Ad", "Metre", marka="X", _kart_surumu=d["surum"])
        k = StokService.stok_getir(sid)
        self.assertEqual((k.stok_kodu, k.stok_adi, k.birim, k.marka), ("B2", "Yeni Ad", "Metre", "X"))
        self.assertEqual(StokService.stok_kodla_getir("U001").birim, "Adet")
        self.assertEqual(self.o.hareket_sayisi(), 0)
        with self.assertRaisesRegex(ValueError, "değiştirildi"):
            kaydet(sid, "B2", "Eski", "Metre", _kart_surumu=d["surum"])
        kul.kalici_sil(sid, surum=kul.kart_durumu(sid)["surum"])
        self.assertIsNone(StokService.stok_getir(sid))
        self.assertFalse([x for x in StokService.stoklari_ara("B2", kapsam="tumu")])
        with self.assertRaises(kul.StokKartiSilinmis):
            kaydet(sid, "B2", "Geri")
        self.assertEqual(say(StokKarti, stok_kodu="B2"), 0)
        with get_session() as s:
            log = s.scalar(select(DeletedRecordLog).where(DeletedRecordLog.record_id == str(sid)))
            self.assertEqual((log.deletion_type, log.can_restore, log.record_code, log.company_id),
                             ("hard", False, "B2", 97))
            self.assertEqual(log.deleted_by_username, "admin")
        self.assertTrue(any(c.args[0] == "stok_kalici_sil" for c in self.audit.call_args_list))

    def test_tanimli_kart_onayla_degisir_ve_alt_kayitlarla_silinir(self):
        from database.models.tedarikci_fiyat import TedarikciFiyat

        sid = self.o.urun_ekle("T1", "Tanımlı")
        bk = [{"barkod": "111222", "birim": "Adet", "fiyat": "0"}]
        bir = [{"birim_adi": "Koli", "carpan": "10"}]
        kaydet(sid, "T1", "Tanımlı", fiyatlar=[("SATIŞ FİYATI 1", "5")], birimler=bir, barkodlar=bk)
        with get_session() as s:
            s.add(TedarikciFiyat(cari_id=self.o.ted_id, urun_kodu="T1", urun_adi="Tanımlı", birim="Adet",
                                 birim_fiyat=D(3), gecerlilik_baslangic=GUN))
        with self.assertRaises(kul.BirimOnayGerekli):
            kaydet(sid, "T1", "Tanımlı", "Koli", fiyatlar=[("SATIŞ FİYATI 1", "5")], birimler=bir, barkodlar=bk)
        k = StokService.stok_getir(sid)
        plan = kul.birim_plani("Adet", "Koli", StokService.birimleri_dict_listesi(k), bk, {"SATIŞ FİYATI 1": D(5)})
        self.assertEqual(plan["oran"], D(10))
        r = kul.plani_uygula(plan, bk, fiyat_modu="donustur")
        self.assertEqual(r["fiyatlar"]["SATIŞ FİYATI 1"], D(50))
        kaydet(sid, "T1", "Tanımlı", "Koli", fiyatlar=r["fiyatlar"].items(), birimler=r["birimler"],
               barkodlar=r["barkodlar"], _birim_onayi=r["onay"])
        k = StokService.stok_getir(sid)
        self.assertEqual(k.birim, "Koli")
        self.assertEqual([(b.birim_adi, D(b.carpan)) for b in k.birimler], [("Adet", D("0.1"))])
        # Bilinmeyen dönüşüm tahmin edilmez.
        plan2 = kul.birim_plani("Koli", "Metre", StokService.birimleri_dict_listesi(k), bk, {})
        with self.assertRaises(ValueError):
            kul.plani_uygula(plan2, bk)
        with self.assertRaises(ValueError):
            kaydet(sid, "T1", "Tanımlı", "Metre", birimler=StokService.birimleri_dict_listesi(k),
                   _birim_onayi={"eski": "Koli", "yeni": "Metre"})
        self.assertEqual(StokService.stok_getir(sid).birim, "Koli")
        with self.assertRaisesRegex(ValueError, "barkodu"):
            kul.plani_uygula(plan2, bk, katsayilar={"Adet": None})
        r2 = kul.plani_uygula(plan2, [dict(bk[0], birim="Koli")], katsayilar={"Adet": None})
        kaydet(sid, "T9", "Tanımlı", "Metre", fiyatlar=[("SATIŞ FİYATI 1", "50")], birimler=r2["birimler"],
               barkodlar=r2["barkodlar"], _birim_onayi=r2["onay"])
        k = StokService.stok_getir(sid)
        self.assertEqual((k.birim, len(k.birimler), k.barkodlar[0].birim), ("Metre", 0, "Metre"))
        with get_session() as s:
            tf = s.scalar(select(TedarikciFiyat))
            self.assertEqual((tf.urun_kodu, tf.birim), ("T9", "Metre"))
        secenek = say(StokSecenek)
        kul.kalici_sil(sid)
        for m in (StokBarkod, StokBirim, StokFiyati):
            self.assertEqual(say(m, stok_id=sid), 0)
        self.assertEqual(say(TedarikciFiyat), 0)
        self.assertEqual(say(StokSecenek), secenek)
        self.assertEqual(say(StokBirim), 1)

    def test_kullanilan_kart_engellenir(self):
        from database.alis_siparisi_service import AlisSiparisiService
        from database.models.devir import DevirEslesme, DevirIs
        from database.models.hizli_satis import HizliSatisBekleyen, HizliSatisBekleyenSatiri

        eski = self.o.urun_ekle("E1", "Eski")
        hareket(eski, tarih=date(2020, 1, 1), depo="DEPO 2", no="ESKI-1")
        hareket(eski, "FATURA ÇIKIŞ", tarih=date(2020, 1, 2), depo="DEPO 2", no="ESKI-2")
        d = kul.kart_durumu(eski)
        self.assertFalse(d["silinebilir"] or d["birim_degisebilir"])
        self.assertIn("ESKI-1", [e["no"] for e in d["hareketler"]])
        with self.assertRaises(kul.StokEngelHatasi):
            kaydet(eski, "E1", "Eski", "Kg")
        with self.assertRaises(kul.StokEngelHatasi):
            kul.kalici_sil(eski)
        kaydet(eski, "E1", "Eski Yeni Ad", "Adet", aciklama="not")
        self.assertEqual(StokService.stok_getir(eski).stok_adi, "Eski Yeni Ad")

        dv = self.o.urun_ekle("D1", "Devirli")
        with get_session() as s:
            i = DevirIs(is_no="DEV-1", firma_id=1, kaynak_donem_id=1, hedef_donem_id=1, kesim_tarihi=GUN,
                        acilis_tarihi=GUN)
            s.add(i)
            s.flush()
            s.add(DevirEslesme(is_id=i.id, firma_id=1, modul="STOK", kaynak_tip="stok_depo",
                               kaynak_id=f"{dv}:1", benzersizlik_anahtar="x", miktar=D(0)))
        self.assertEqual(kul.kart_durumu(dv)["hareketler"][0]["no"], "DEV-1")

        sp = self.o.urun_ekle("S1", "Siparişli")
        sip = AlisSiparisiService.kaydet({"siparis_tarihi": GUN, "termin_tarihi": GUN, "cari_id": self.o.ted_id},
                                         [{"urun_kodu": "S1", "urun_adi": "Siparişli", "miktar": D(2), "birim": "Adet",
                                           "birim_alis_fiyati": D(1), "kdv_orani": D(0)}], [])
        d = kul.kart_durumu(sp)
        self.assertFalse(d["hareketler"])
        e = d["baglar"][0]
        self.assertEqual((e["ac"], e["kimlik"], e["tarih"]), ("alis_siparis", sip.id, GUN))
        AlisSiparisiService.iptal_et(sip.id)
        self.assertFalse(kul.kart_durumu(sp)["silinebilir"])

        bk = self.o.urun_ekle("W1", "Bekleyen")
        with get_session() as s:
            h = HizliSatisBekleyen(etiket="Sepet 1")
            s.add(h)
            s.flush()
            s.add(HizliSatisBekleyenSatiri(bekleyen_id=h.id, stok_id=bk, stok_kodu="W1", stok_adi="Bekleyen",
                                           miktar=D(1)))
        self.assertEqual(kul.kart_durumu(bk)["baglar"][0]["no"], "Sepet 1")

    def test_hata_ve_eszamanlilik(self):
        sid = self.o.urun_ekle("C1", "Eşzaman")
        kaydet(sid, "C1", "Eşzaman", fiyatlar=[("SATIŞ FİYATI 1", "4")])
        with self.assertRaises(ValueError):
            kaydet(sid, "C1", "Bozuk", kdv_orani="150")
        self.assertEqual(StokService.stok_getir(sid).stok_adi, "Eşzaman")
        with patch.object(kul, "_kullanilan_resimler", side_effect=OperationalError("x", {}, Exception("x"))):
            with self.assertRaises(ValueError):
                kul.kalici_sil(sid)
        self.assertEqual(say(StokFiyati, stok_id=sid), 1)
        self.assertEqual(say(DeletedRecordLog), 0)
        with patch.object(kul, "_sema", side_effect=OperationalError("x", {}, Exception("x"))):
            with self.assertRaises(kul.StokKullanimHatasi):
                kul.kart_durumu(sid)
        oturum.set_user(user_id=2, kullanici_adi="u", ad_soyad="U", role_kod="KULLANICI", role_ad="K",
                        permissions={"stok_duzenleme"})
        with self.assertRaises(AccessError):
            kul.kalici_sil(sid)
        oturum.set_user(user_id=1, kullanici_adi="admin", ad_soyad="Test Admin", role_kod="YONETICI",
                        role_ad="Yönetici", permissions=set())
        with self.assertRaisesRegex(ValueError, "başka bir firma"):
            kul.kalici_sil(sid, kapsam=(1, "baska"))

        # Başka kullanıcı hareket yazarken silme bekler ve engellenir.
        basladi = threading.Event()

        def yazar():
            with get_session() as s:
                did = s.scalar(select(Depo.id).where(Depo.ad == "ANA DEPO"))
                s.add(StokHareketi(tarih=GUN, hareket_turu="GİRİŞ", belge_no="Y1", stok_id=sid, depo_id=did,
                                   miktar=D(1), birim_maliyet=D(0)))
                s.flush()
                basladi.set()
                threading.Event().wait(0.5)

        t = threading.Thread(target=yazar)
        t.start()
        basladi.wait(10)
        with self.assertRaises(kul.StokEngelHatasi):
            kul.kalici_sil(sid)
        t.join()
        self.assertIsNotNone(StokService.stok_getir(sid))

    def test_eski_birim_ve_silinen_kartla_belge_reddedilir(self):
        from database.models.alis_siparisi import AlisSiparisi, AlisSiparisiSatiri

        sid = self.o.urun_ekle("Z1", "Z")
        kaydet(sid, "Z1", "Z", "Metre")
        with self.assertRaises(ValueError):
            self.o.alis(1, 1, GUN, kod="Z1", birim="Adet")

        def ham(kod, birim):
            with get_session() as s:
                sp = AlisSiparisi(siparis_no=f"H-{kod}-{birim}", siparis_tarihi=GUN, termin_tarihi=GUN,
                                  cari_id=self.o.ted_id)
                sp.satirlar.append(AlisSiparisiSatiri(urun_kodu=kod, urun_adi="Z", miktar=D(1), birim=birim,
                                                      birim_alis_fiyati=D(1)))
                s.add(sp)

        with self.assertRaises(kilit.StokKartDegisti):
            ham("Z1", "Adet")
        kul.kalici_sil(sid)
        with self.assertRaises(kilit.StokKartDegisti):
            ham("Z1", "Metre")
        self.assertEqual(say(AlisSiparisi), 0)
        yeni = self.o.urun_ekle("Z1", "Yeniden", birim="Metre")
        ham("Z1", "Metre")
        self.assertFalse(kul.kart_durumu(yeni)["silinebilir"])


class EkranTest(unittest.TestCase):
    def setUp(self):
        self.o = StokOrtami("kullanimui")
        self.addCleanup(self.o.kapat)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        for p in (patch("database.user_audit.audit_document"),
                  patch("stok_ui.StokKartiDialog._pencere_boyutunu_ayarla", lambda s: None),
                  patch("stok_ui.StokKartiDialog._pencere_boyut_kaydet", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        m1, m2 = patch("stok_ui.messagebox"), patch("stok_kart_islem_ui.messagebox")
        self.mb, self.mb2 = m1.start(), m2.start()
        self.addCleanup(m1.stop)
        self.addCleanup(m2.stop)
        self.mb.askyesno.return_value = True
        from database.kart_turu_service import KartTuruService
        import stok_ui

        KartTuruService.schema_ve_seed()
        stok_ui._STOK_KART_LISTE_CACHE.clear()
        self.addCleanup(stok_ui._STOK_KART_LISTE_CACHE.clear)

    def ac(self, sid):
        from stok_ui import StokKartiDialog

        dlg = StokKartiDialog(self.root, StokService.stok_getir(sid))
        self.root.update()
        kayit = dlg.kaydet

        def kaydet():
            if not dlg._stok_tur_secili_idler()[0]:
                dlg._stok_tur_listelerini_yukle()
                if not dlg.alanlar["ana_kart_turu"].get():
                    dlg.alanlar["ana_kart_turu"].set(next(iter(dlg._stok_ana_tur_map)))
            return kayit()

        dlg.kaydet = kaydet
        return dlg

    def test_form_akisi(self):
        import stok_kart_islem_ui as ui

        sid = self.o.urun_ekle("F1", "Form")
        dlg = self.ac(sid)
        dlg._ana_birim_odak()
        self.assertIn("Metre", dlg.alanlar["birim"].cget("values"))
        dlg.alanlar["birim"].set("Metre")
        dlg.alanlar["stok_adi"].set("Form 2")
        dlg.alanlar["stok_kodu"].set("F2")
        with patch.object(ui, "birim_degisimi_sor") as sor:
            self.assertTrue(dlg.kaydet(), self.mb.showerror.call_args or self.mb.showwarning.call_args)
            sor.assert_not_called()
        self.assertIn("F2", dlg._baslik["alt"].cget("text"))
        dlg.destroy()
        dlg = self.ac(sid)
        self.assertEqual((dlg.alanlar["birim"].get(), dlg.alanlar["stok_adi"].get()), ("Metre", "Form 2"))
        self.mb2.askyesno.return_value = False
        dlg.kalici_sil()
        self.assertIsNotNone(StokService.stok_getir(sid))
        diger = self.ac(sid)
        self.mb2.askyesno.return_value = True
        dlg.kalici_sil()
        self.assertIsNone(StokService.stok_getir(sid))
        self.assertTrue(diger._kart_silindi)
        self.assertFalse(diger.kaydet())
        diger.destroy()

        uid = StokService.stok_kodla_getir("U001").id
        dlg = self.ac(uid)

        def onayla(parent, plan, bk):
            p = ui.BirimDegisimDialog(parent, plan, bk)
            p.uygula()
            return p.result

        dlg.alanlar["birim"].set("Koli")
        with patch.object(ui, "birim_degisimi_sor", onayla):
            self.assertTrue(dlg.kaydet(), self.mb.showerror.call_args or self.mb.showwarning.call_args)
        k = StokService.stok_getir(uid)
        self.assertEqual(k.birim, "Koli")
        self.assertEqual([b.birim_adi for b in k.birimler], ["Adet"])
        dlg.destroy()

        hareket(uid)
        dlg = self.ac(uid)
        dlg.alanlar["stok_adi"].set("Hareketli")
        self.assertTrue(dlg.kaydet(), self.mb.showerror.call_args or self.mb.showwarning.call_args)
        dlg.alanlar["birim"].set("Kg")
        with patch.object(ui, "engelleri_goster") as g:
            self.assertFalse(dlg.kaydet())
            g.assert_called_once()
        self.assertEqual(StokService.stok_getir(uid).birim, "Koli")
        dlg.destroy()

    def test_liste_secili_kimlik(self):
        from app import MuhasebeApp

        a = self.o.urun_ekle("L1", "A")
        b = self.o.urun_ekle("L2", "B")

        class Sahte:
            pass

        app = Sahte()
        from tkinter import ttk

        app.stok_tablosu = ttk_tablo = ttk.Treeview(self.root)
        for i in (b, a):
            ttk_tablo.insert("", "end", iid=str(i))
        ttk_tablo.selection_set(str(a))
        app._secili_stok_id = lambda: MuhasebeApp._secili_stok_id(app)
        app._stok_listesi_aciksa_yenile = lambda *_: None
        self.mb2.askyesno.return_value = True
        MuhasebeApp.stok_kalici_sil(app)
        self.assertIsNone(StokService.stok_getir(a))
        self.assertIsNotNone(StokService.stok_getir(b))


if __name__ == "__main__":
    unittest.main()
