"""Stok grubu: Grup Kodu / Sıra No otomatik son numara — izole sqlite."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from database.database import Base, _aktif_engine_bagla, company_db, get_session
from database.models.donem import Donem
from database.models.firma import Firma
from database.models.stok import StokGrubu, StokGrubuSayaci, StokKarti
from database.session_manager import oturum
from database.stok_grup_service import (
    SEVIYE_ALT,
    SEVIYE_ANA,
    SEVIYE_TALI,
    StokGrupService,
    numara_goster,
)


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class _Taban(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "grup_no.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}", connect_args={"check_same_thread": False}
        )
        event.listen(eng, "connect", _pragma)
        import database.models.donem  # noqa: F401
        import database.models.firma  # noqa: F401
        import database.models.kart_turu  # noqa: F401
        import database.models.stok  # noqa: F401

        Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="GNO", unvan="Grup No", aktif=True)
            s.add(firma)
            s.flush()
            s.add(
                Donem(
                    firma_id=firma.id,
                    donem_adi="2026",
                    baslangic_tarihi=date(2026, 1, 1),
                    bitis_tarihi=date(2026, 12, 31),
                    aktif=True,
                    kapali=False,
                    varsayilan=True,
                )
            )
            s.commit()
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = sessionmaker(
            bind=eng, autoflush=False, autocommit=False, expire_on_commit=False
        )
        company_db._company_id = 78
        company_db._db_path = self.db_path
        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="admin",
            ad_soyad="Test",
            role_kod="YONETICI",
            role_ad="Yönetici",
            permissions=set(),
        )
        oturum.set_company(
            company_id=78, firma_kodu="GNO", firma_unvan="Grup No", firma_uid="gno",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)
        self._audit = patch("database.stok_grup_service.audit_document", return_value=None)
        self._audit.start()

    def tearDown(self):
        self._audit.stop()
        oturum.clear()
        try:
            company_db._engine.dispose()
        except Exception:
            pass
        self._tmpdir.cleanup()

    def _ana(self, ad, **kw):
        return StokGrupService.ekle(seviye=SEVIYE_ANA, ad=ad, **kw)

class GrupOtomatikNumaraTest(_Taban):
    def test_ilk_kayit_01_ve_art_arda(self):
        g1 = self._ana("A")
        self.assertEqual((g1["kod"], g1["sira_no"]), ("01", 1))
        g2 = self._ana("B")
        self.assertEqual((g2["kod"], g2["sira_no"]), ("02", 2))
        self.assertEqual(g2["sira_gosterim"], "02")

    def test_07den_sonra_08(self):
        self._ana("X", kod="07", sira_no=7)
        self.assertEqual(StokGrupService.oneri(SEVIYE_ANA)["kod"], "08")
        g = self._ana("Y")
        self.assertEqual((g["kod"], g["sira_no"]), ("08", 8))

    def test_01_02_04_sonra_05_bosluk_doldurulmaz(self):
        for k in ("01", "02", "04"):
            self._ana(f"G{k}", kod=k, sira_no=int(k))
        g = self._ana("Yeni")
        self.assertEqual((g["kod"], g["sira_no"]), ("05", 5))

    def test_geri_sarilmaz_silme_ve_pasif(self):
        self._ana("A")
        son = self._ana("B")
        self.assertEqual(son["kod"], "02")
        StokGrupService.sil(son["id"])
        self.assertEqual(self._ana("C")["kod"], "03")
        StokGrupService.guncelle(
            self._ana("D")["id"], kod="04", ad="D", aciklama="", sira_no=4, aktif=False
        )
        self.assertEqual(self._ana("E")["kod"], "05")

    def test_09_sonra_10_ve_99_sonra_100(self):
        self._ana("N9", kod="09", sira_no=9)
        g = self._ana("N10")
        self.assertEqual((g["kod"], g["sira_no"]), ("10", 10))
        self._ana("N99", kod="99", sira_no=99)
        g = self._ana("N100")
        self.assertEqual((g["kod"], g["sira_no"]), ("100", 100))
        self.assertEqual(g["sira_gosterim"], "100")
        # sayısal sıralama: 02 < 10 < 100
        sira = [x["sira_no"] for x in StokGrupService.listele(seviye=SEVIYE_ANA, aktif_only=False)]
        self.assertEqual(sira, sorted(sira))

    def test_kapsamlar_ayri_tali_alt(self):
        a = self._ana("A")
        b = self._ana("B")
        t1 = StokGrupService.ekle(seviye=SEVIYE_TALI, ad="T1", parent_id=a["id"])
        t2 = StokGrupService.ekle(seviye=SEVIYE_TALI, ad="T2", parent_id=a["id"])
        tb = StokGrupService.ekle(seviye=SEVIYE_TALI, ad="TB", parent_id=b["id"])
        self.assertEqual((t1["kod"], t2["kod"], tb["kod"]), ("01", "02", "01"))
        # ana grubun kodu (01) alt gruba kopyalanmaz; sıralar kardeş kapsamında
        self.assertEqual((t2["sira_no"], tb["sira_no"]), (2, 1))
        al = StokGrupService.ekle(seviye=SEVIYE_ALT, ad="AL", parent_id=t2["id"])
        self.assertEqual((al["kod"], al["sira_no"]), ("01", 1))

    def test_kod_ve_sira_ayri_sayilir(self):
        self._ana("A", kod="05", sira_no=2)
        g = self._ana("B")
        self.assertEqual((g["kod"], g["sira_no"]), ("06", 3))

    def test_harfli_eski_kod_degismez_sayim_sayisal_devam(self):
        self._ana("Eski", kod="MUTFAK", sira_no=0)
        self._ana("Eski2", kod="12", sira_no=3)
        g = self._ana("Yeni")
        self.assertEqual((g["kod"], g["sira_no"]), ("13", 4))
        with get_session() as s:
            self.assertEqual(
                s.scalar(select(StokGrubu.kod).where(StokGrubu.ad == "Eski")), "MUTFAK"
            )

    def test_oneri_kullanilmis_sayilmaz_iptal(self):
        self._ana("A")
        self.assertEqual(StokGrupService.oneri(SEVIYE_ANA)["kod"], "02")
        self.assertEqual(StokGrupService.oneri(SEVIYE_ANA)["kod"], "02")
        with get_session() as s:
            sayac = s.scalar(select(StokGrubuSayaci).where(StokGrubuSayaci.seviye == SEVIYE_ANA))
            self.assertEqual(sayac.son_kod, 1)

    def test_iki_terminal_ayni_oneriyi_gorse_de_cakismaz(self):
        t1 = StokGrupService.oneri(SEVIYE_ANA)
        t2 = StokGrupService.oneri(SEVIYE_ANA)
        self.assertEqual(t1["kod"], t2["kod"])
        a = self._ana("T1 grubu")
        b = self._ana("T2 grubu")
        self.assertNotEqual(a["kod"], b["kod"])
        self.assertNotEqual(a["sira_no"], b["sira_no"])

    def test_elle_deger_ezilmez_ve_sayaci_ilerletir(self):
        g = self._ana("A", kod="20", sira_no=20)
        self.assertEqual(g["kod"], "20")
        self.assertEqual(self._ana("B")["kod"], "21")

    def test_elle_mukerrer_ve_sayisal_esdeger_reddedilir(self):
        self._ana("A", kod="08")
        with self.assertRaises(ValueError):
            self._ana("B", kod="8")
        with self.assertRaises(ValueError):
            self._ana("B", kod="08")

    def test_hatali_kayit_sayaci_ilerletmez(self):
        self._ana("A")
        with self.assertRaises(ValueError):
            self._ana("A")  # aynı ad: mükerrer
        self.assertEqual(self._ana("B")["kod"], "02")
        with get_session() as s:
            self.assertEqual(len(list(s.scalars(select(StokGrubu)).all())), 2)

    def test_ust_grup_secilmeden_uyari(self):
        with self.assertRaisesRegex(ValueError, "Önce üst grubu seçin"):
            StokGrupService.oneri(SEVIYE_TALI, None)
        with self.assertRaisesRegex(ValueError, "Önce üst grubu seçin"):
            StokGrupService.ekle(seviye=SEVIYE_ALT, ad="X")

    def test_duzenleme_kod_sira_degistirmez(self):
        g = self._ana("A")
        s = StokGrupService.guncelle(g["id"], kod=g["kod"], ad="A2", aciklama="", sira_no=1, aktif=True)
        self.assertEqual((s["kod"], s["sira_no"]), ("01", 1))

    def test_seed_mevcut_kayitlardan_sayac_tablosu_bos(self):
        self._ana("A", kod="03", sira_no=3)
        with get_session() as s:
            for r in s.scalars(select(StokGrubuSayaci)).all():
                s.delete(r)
        self.assertEqual(StokGrupService.oneri(SEVIYE_ANA)["kod"], "04")
        self.assertEqual(self._ana("B")["kod"], "04")

    def test_gosterim(self):
        self.assertEqual(numara_goster("7"), "07")
        self.assertEqual(numara_goster(2), "02")
        self.assertEqual(numara_goster("100"), "100")
        self.assertEqual(numara_goster("MUTFAK"), "MUTFAK")
        g = self._ana("A", kod="7", sira_no=7)
        etiket = [x for x in StokGrupService.listele(seviye=SEVIYE_ANA, aktif_only=False)][0]["etiket"]
        self.assertTrue(etiket.startswith("07 —"), etiket)
        self.assertEqual(g["kod"], "7")  # veri dönüştürülmez


class PasifKaynakGrupTest(_Taban):
    """Toplu eşleştirme kaynak filtresi: ürünü kalan pasif gruplar geçici görünür."""

    def _kart(self, kod, *, ana=None, tali=None, alt=None, aktif=True, silindi=False):
        with get_session() as s:
            k = StokKarti(
                stok_kodu=kod, stok_adi=f"Ürün {kod}", birim="Adet", aktif=aktif,
                ana_grup_id=ana, tali_grup_id=tali, alt_grup_id=alt, is_deleted=silindi,
            )
            s.add(k)
            s.commit()
            return int(k.id)

    def _pasif(self, g):
        with get_session() as s:
            s.get(StokGrubu, g["id"]).aktif = False

    def _ids(self, seviye, parent_id=None):
        return {g["id"]: g for g in StokGrupService.kaynak_grup_listele(seviye=seviye, parent_id=parent_id)}

    def test_pasif_grup_urunu_varsa_gorunur_etiket_ve_adet(self):
        a = self._ana("ESKİ", kod="07")
        for i in range(3):
            self._kart(f"A{i}", ana=a["id"])
        self._pasif(a)
        g = self._ids(SEVIYE_ANA)[a["id"]]
        self.assertEqual(g["etiket"], "07 — ESKİ (Pasif · 3 ürün)")
        self.assertEqual(g["urun_adedi"], 3)

    def test_kademeli_aktarim_3_2_1_sonra_gizlenir(self):
        a = self._ana("ESKİ")
        k = [self._kart(f"A{i}", ana=a["id"]) for i in range(3)]
        self._pasif(a)
        self.assertEqual(self._ids(SEVIYE_ANA)[a["id"]]["urun_adedi"], 3)
        for kalan, tasi in ((2, k[0]), (1, k[1])):
            with get_session() as s:
                s.get(StokKarti, tasi).ana_grup_id = None
            self.assertEqual(self._ids(SEVIYE_ANA)[a["id"]]["urun_adedi"], kalan)
        with get_session() as s:
            s.get(StokKarti, k[2]).ana_grup_id = None
        self.assertNotIn(a["id"], self._ids(SEVIYE_ANA))
        # geri alma: ürün pasif gruba dönünce yeniden görünür
        with get_session() as s:
            s.get(StokKarti, k[2]).ana_grup_id = a["id"]
        self.assertIn(a["id"], self._ids(SEVIYE_ANA))

    def test_mevcudu_sifir_ve_pasif_kart_sayilir_silinmis_sayilmaz(self):
        a = self._ana("ESKİ")
        self._kart("P1", ana=a["id"], aktif=False)   # pasif kart (stok hareketi yok => mevcut 0)
        self._kart("S1", ana=a["id"], silindi=True)  # gerçekten silinmiş
        self._pasif(a)
        self.assertEqual(self._ids(SEVIYE_ANA)[a["id"]]["urun_adedi"], 1)

    def test_yalniz_silinmis_kart_varsa_gizli(self):
        a = self._ana("ESKİ")
        self._kart("S1", ana=a["id"], silindi=True)
        self._pasif(a)
        self.assertNotIn(a["id"], self._ids(SEVIYE_ANA))

    def test_urun_yalniz_alt_grupta_ust_pasif_gruplar_da_gorunur_mukerrer_yok(self):
        a = self._ana("ANA")
        t = StokGrupService.ekle(seviye=SEVIYE_TALI, ad="TALI", parent_id=a["id"])
        al = StokGrupService.ekle(seviye=SEVIYE_ALT, ad="ALT", parent_id=t["id"])
        self._kart("X1", ana=a["id"], tali=t["id"], alt=al["id"])
        self._kart("X2", ana=a["id"], tali=t["id"], alt=al["id"])
        for g in (a, t, al):
            self._pasif(g)
        self.assertEqual(self._ids(SEVIYE_ANA)[a["id"]]["urun_adedi"], 2)  # 2 kart, 6 değil
        self.assertEqual(self._ids(SEVIYE_TALI, a["id"])[t["id"]]["urun_adedi"], 2)
        self.assertEqual(self._ids(SEVIYE_ALT, t["id"])[al["id"]]["urun_adedi"], 2)

    def test_hiyerarsisi_eksik_kart_ust_zincirden_sayilir(self):
        a = self._ana("ANA")
        t = StokGrupService.ekle(seviye=SEVIYE_TALI, ad="TALI", parent_id=a["id"])
        self._kart("Y1", tali=t["id"])  # ana_grup_id boş
        self._pasif(a)
        self._pasif(t)
        self.assertEqual(self._ids(SEVIYE_ANA)[a["id"]]["urun_adedi"], 1)
        self.assertEqual(self._ids(SEVIYE_TALI, a["id"])[t["id"]]["urun_adedi"], 1)

    def test_aktif_gruplar_ayni_kalir_bos_aktif_grup_gorunur_bos_pasif_gizli(self):
        bos_aktif = self._ana("BOS AKTIF")
        bos_pasif = self._ana("BOS PASIF")
        self._pasif(bos_pasif)
        ids = self._ids(SEVIYE_ANA)
        self.assertIn(bos_aktif["id"], ids)
        self.assertNotIn(bos_pasif["id"], ids)
        self.assertNotIn("Pasif", ids[bos_aktif["id"]]["etiket"])

    def test_hedef_listesi_yayilmaz(self):
        a = self._ana("ESKİ")
        self._kart("H1", ana=a["id"])
        self._pasif(a)
        self.assertNotIn(a["id"], [g["id"] for g in StokGrupService.listele(seviye=SEVIYE_ANA, aktif_only=True)])

    def test_sayac_gerilemez_ve_kod_sira_degismez(self):
        a = self._ana("ESKİ")
        self._kart("Z1", ana=a["id"])
        self._pasif(a)
        StokGrupService.kaynak_grup_listele(seviye=SEVIYE_ANA)
        g = self._ana("YENİ")
        self.assertEqual((g["kod"], g["sira_no"]), ("02", 2))
        with get_session() as s:
            e = s.get(StokGrubu, a["id"])
            self.assertEqual((e.kod, e.sira_no, e.aktif), ("01", 1, False))


class _SahteApp:
    pass


class PasifKaynakEkranTest(PasifKaynakGrupTest):
    """Toplu eşleştirme ekranı: pasif kaynak grup görünür, aktarımla adet düşer, boşalınca anında kalkar."""

    # kalıtılan servis testlerini tekrar koşturma
    for _n in [n for n in dir(PasifKaynakGrupTest) if n.startswith("test_")]:
        locals()[_n] = None
    del _n

    def setUp(self):
        super().setUp()
        import tkinter as tk

        try:
            self.app = tk.Tk()
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"Tk yok: {exc}")
        self.app.withdraw()
        self.app.icerik = tk.Frame(self.app)
        self.app.icerik.pack(fill="both", expand=True)

        def _temizle():
            for w in self.app.icerik.winfo_children():
                w.destroy()

        self.app._icerigi_temizle = _temizle
        self.app.sayfa_goster = lambda *_a, **_k: None
        self.app.menu_dugmeleri = {}
        import stok_grup_toplu_ui as ui

        self.ui = ui
        self.mb = [
            patch.object(ui.messagebox, "showinfo", lambda *a, **k: None),
            patch.object(ui.messagebox, "showwarning", lambda *a, **k: None),
            patch.object(ui.messagebox, "showerror", lambda *a, **k: print("HATA:", a)),
            patch.object(ui.messagebox, "askyesno", lambda *a, **k: True),
        ]
        for m in self.mb:
            m.start()

    def tearDown(self):
        for m in reversed(self.mb):
            m.stop()
        try:
            self.app.destroy()
        except Exception:
            pass
        super().tearDown()

    def _bul(self, tur, kok=None, sonuc=None):
        kok = kok or self.app.icerik
        sonuc = [] if sonuc is None else sonuc
        for w in kok.winfo_children():
            if isinstance(w, tur):
                sonuc.append(w)
            self._bul(tur, w, sonuc)
        return sonuc

    def _dugme(self, metin):
        import tkinter as tk

        for b in self._bul(tk.Button):
            if b.cget("text") == metin:
                return b
        raise AssertionError(metin)

    def _acik(self):
        from tkinter import ttk

        self.ui.stok_grup_toplu_eslestirme_goster(self.app)
        self.app.update()
        cb = self._bul(ttk.Combobox)
        # sıra: arama olmayan comboboxlar; Ana/Tali/Alt filtre, aktiflik, grup durumu, stok durumu, hedef ana/tali/alt
        self.f_ana, self.f_tali, self.f_alt = cb[0], cb[1], cb[2]
        self.h_ana = next(c for c in cb if c.cget("width") == 36)
        self.aktiflik = cb[3 + 0] if False else None
        return cb

    def test_ekran_pasif_gorunur_aktarimla_azalir_ve_kalkar(self):
        a = self._ana("ESKİ", kod="07")
        hedef = self._ana("YENİ HEDEF", kod="08")
        k = [self._kart(f"E{i}", ana=a["id"]) for i in range(3)]
        self._pasif(a)
        self._acik()
        vals = list(self.f_ana.cget("values"))
        self.assertIn("07 — ESKİ (Pasif · 3 ürün)", vals)
        hv = list(self.h_ana.cget("values"))
        self.assertFalse([v for v in hv if "Pasif" in v or "ESKİ" in v])   # hedefe yayılmaz
        self.f_ana.set("07 — ESKİ (Pasif · 3 ürün)")
        self.f_ana.event_generate("<<ComboboxSelected>>")
        self.app.update()
        self.h_ana.set([v for v in hv if "YENİ HEDEF" in v][0])
        self.h_ana.event_generate("<<ComboboxSelected>>")
        self.app.update()
        from tkinter import ttk

        tablo = self._bul(ttk.Treeview)[0]
        self.assertEqual(len(tablo.get_children()), 3)
        self._dugme("Sayfayı Seç").invoke()
        rb = [r for r in self._bul(ttk.Radiobutton) if "değiştir" in str(r.cget("text")).lower()]
        rb[0].invoke()
        self._dugme("Ön İzle").invoke()
        self.app.update()
        self._dugme("Gruba Aktar").invoke()
        self.app.update()
        vals = list(self.f_ana.cget("values"))
        # üç ürünün hepsi tek sayfada seçilip aktarıldı → pasif grup anında kalktı
        self.assertFalse([v for v in vals if "ESKİ" in v], vals)
        self.assertEqual(self.f_ana.get(), "(Tümü)")
        with get_session() as s:
            self.assertEqual(
                {s.get(StokKarti, i).ana_grup_id for i in k}, {hedef["id"]}
            )
            e = s.get(StokGrubu, a["id"])
            self.assertEqual((e.kod, e.aktif), ("07", False))
        # geri alma: ürünler pasif gruba döner → grup yeniden görünür
        gecmis = [t for t in self._bul(ttk.Treeview) if t is not tablo and t.get_children()][0]
        gecmis.selection_set(gecmis.get_children()[0])
        self._dugme("Seçili İşlemi Geri Al").invoke()
        self.app.update()
        self.assertIn("07 — ESKİ (Pasif · 3 ürün)", list(self.f_ana.cget("values")))
        with get_session() as s:
            self.assertEqual({s.get(StokKarti, i).ana_grup_id for i in k}, {a["id"]})

    def test_ekran_pasif_tali_secimi_ust_secim_korunur(self):
        a = self._ana("ANA AKTIF", kod="01")
        t = StokGrupService.ekle(seviye=SEVIYE_TALI, ad="ESKİ TALİ", kod="05", parent_id=a["id"])
        self._kart("T1", ana=a["id"], tali=t["id"])
        self._pasif(t)
        self._acik()
        self.f_ana.set(self._etiket_bul(self.f_ana, "ANA AKTIF"))
        self.f_ana.event_generate("<<ComboboxSelected>>")
        self.app.update()
        self.assertIn("05 — ESKİ TALİ (Pasif · 1 ürün)", list(self.f_tali.cget("values")))

    def _etiket_bul(self, cb, parca):
        return [v for v in cb.cget("values") if parca in v][0]


class GrupFormTest(_Taban):
    """Tk formu (Yeni Grup): otomatik numara, üst seçimi, iptal."""

    def setUp(self):
        super().setUp()
        import tkinter as tk

        try:
            self.root = tk.Tk()
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"Tk yok: {exc}")
        self.root.withdraw()

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        super().tearDown()

    def _dlg(self, **kw):
        from stok_grup_ui import StokGrupDialog

        d = StokGrupDialog(self.root, **kw)
        d.update()
        return d

    def test_form_ana_otomatik_ve_kaydet(self):
        self._ana("A", kod="07", sira_no=7)
        d = self._dlg()
        self.assertEqual((d.kod.get(), d.sira.get()), ("08", "08"))
        d.ad.insert(0, "YENI")
        d._kaydet()
        self.assertEqual((d.result["kod"], d.result["sira_no"]), ("08", 8))

    def test_form_iptal_numarayi_kullanmaz(self):
        d = self._dlg()
        d.destroy()
        self.assertEqual(self._ana("A")["kod"], "01")

    def test_form_ust_secimi_ve_seviye_degisimi(self):
        a = self._ana("A")
        StokGrupService.ekle(seviye=SEVIYE_TALI, ad="T1", parent_id=a["id"])
        d = self._dlg(seviye=SEVIYE_TALI, parent_id=a["id"])
        self.assertEqual((d.kod.get(), d.sira.get()), ("02", "02"))
        # seviye ana'ya dönünce ana kapsamının numarası
        d.seviye_cb.set("Ana Grup")
        d.seviye_cb.event_generate("<<ComboboxSelected>>")
        d.update()
        self.assertEqual(d.kod.get(), "02")
        d.destroy()

    def test_form_ust_grup_secilmeden_uyari(self):
        d = self._dlg(seviye=SEVIYE_TALI, parent_id=None)  # hiç üst grup yok
        self.assertEqual((d.kod.get(), d.sira.get()), ("", ""))
        self.assertIn("Önce üst grubu seçin", d.numara_notu.cget("text"))
        d.destroy()

    def test_form_elle_deger_ezilmez(self):
        d = self._dlg()
        d.kod.delete(0, "end")
        d.kod.insert(0, "ABC")
        d._oneri_yenile()
        self.assertEqual(d.kod.get(), "ABC")
        d.destroy()

    def test_form_oneri_baska_terminalde_alindiysa_cakisma_yok(self):
        d = self._dlg()
        self.assertEqual(d.kod.get(), "01")
        self._ana("Baska terminal")  # 01 alındı
        d.ad.insert(0, "Benim")
        with patch("stok_grup_ui.messagebox.showinfo") as bilgi:
            d._kaydet()
        self.assertEqual(d.result["kod"], "02")
        self.assertTrue(bilgi.called)

    def test_form_duzenleme_degerleri_korur(self):
        g = self._ana("A")
        d = self._dlg(duzenle=StokGrupService.getir(g["id"]) if hasattr(StokGrupService, "getir") else g)
        self.assertEqual((d.kod.get(), d.sira.get()), ("01", "01"))
        d.ad.delete(0, "end")
        d.ad.insert(0, "A yeni")
        d._kaydet()
        self.assertEqual((d.result["kod"], d.result["sira_no"], d.result["ad"]), ("01", 1, "A yeni"))


if __name__ == "__main__":
    unittest.main()
