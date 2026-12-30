"""Finans menüsü, ortak makbuz listesi ve kalıcı silme. Yalnız geçici test veritabanı."""
import tkinter as tk
import unittest
import uuid
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sqlalchemy import func, select

from database import kasa_evrak_service as ks
from database import ortak_makbuz_service as om
from database.alis_faturasi_service import AlisFaturasiService
from database.cari_service import CariService
from database.database import get_session
from database.fatura_kart_odeme_service import fatura_odemelerini_listele
from database.fatura_makbuz_listesi import fatura_makbuzlari
from database.finans_service import FinansService
from database.islem_saati import bugun_istanbul
from database.models.alis_faturasi import AlisFaturasi
from database.models.cari import Cari, CariIslem, CariKapatma, SatisHareketi
from database.models.finans import FinansHareketi, FinansHesabi, KasaMakbuzu, KasaMakbuzSatiri
from database.satis_faturasi_service import SatisFaturasiService
from tests import test_uzlasma_net_cari as _uz


def _hemen(_w, is_, bitti, hata=None):
    bitti(is_())


class OrtakMakbuzTest(unittest.TestCase):
    def setUp(self):
        _uz._kurulum(self)
        self.bugun = bugun_istanbul()
        self.dun = self.bugun - timedelta(days=1)
        with get_session() as s:
            self.banka = s.scalar(select(FinansHesabi.id).where(FinansHesabi.hesap_adi == self.mevduat_adi))
            b = Cari(cari_kodu="TB", unvan="İKİNCİ TEDARİKÇİ", cari_turu="Tedarikçi")
            s.add(b)
            s.flush()
            self.b = b.id

    def tearDown(self):
        _uz._sokum(self)

    def satir(self, fiyat="1250"):
        return [{"urun_kodu": "U001", "urun_adi": "Masa", "miktar": D("1"), "birim": "Adet",
                 "birim_fiyat": D(fiyat), "iskonto_orani": D("0"), "kdv_orani": D("0")}]

    def alis_veri(self, cari=None, odeme="0", **ek):
        v = {"fatura_tarihi": self.dun, "vade_tarihi": self.dun, "cari_id": cari or self.tedarikci_id,
             "depo": "ANA DEPO", "odeme_tutari": D(odeme), "odeme_sekli": "KASA ÖDEME" if D(odeme) else None,
             "odeme_hesabi": "TEST KASA" if D(odeme) else None}
        v.update(ek)
        return v

    def alis(self, odeme="0"):
        f = AlisFaturasiService.kaydet(self.alis_veri(odeme=odeme), self.satir())
        if not AlisFaturasiService.getir(f.id).onaylandi:
            AlisFaturasiService.onayla(f.id)
        return f

    def satis(self, tah=None):
        f = SatisFaturasiService.kaydet(
            {"fatura_tarihi": self.dun, "vade_tarihi": self.dun, "cari_id": self.musteri_id,
             "depo": "ANA DEPO", "sales_person_id": 1}, self.satir(), tahsilat_verileri=tah or [])
        SatisFaturasiService.onayla(f.id, eksi_izin=True)
        return SatisFaturasiService.getir(f.id)

    def ode(self, tur, f, tutar="1250", anahtar=None, **ek):
        v = dict(tarih=self.bugun, tutar=D(tutar), odeme_sekli="NAKİT / KASA", hesap="TEST KASA",
                 istek_anahtari=anahtar or uuid.uuid4().hex)
        v.update(ek)
        return om.faturadan_kaydet(tur, f.id, **v)

    def menu_makbuz(self, tur, cari, tutar, **ek):
        v = {"tarih": self.bugun, "cari_id": cari, "makbuz_no_otomatik": True,
             "satirlar": [{"odeme_sekli": om.YONTEMLER[tur]["KASA"], "finans_hesap_id": self.kasa_id,
                           "tutar": str(tutar)}]}
        v.update(ek)
        fn = FinansService.kasa_tahsilat_makbuzu_kaydet if tur == "TAHSILAT" else FinansService.kasa_odeme_makbuzu_kaydet
        return fn(v)

    def kalem(self, no):
        with get_session() as s:
            h = s.scalar(select(SatisHareketi).where(SatisHareketi.belge_no == no))
            return h.id, abs(D(str(h.kalan_acik_tutar)))

    def kalan(self, no):
        return self.kalem(no)[1]

    def kasa(self):
        with get_session() as s:
            return ks._bakiyeler(s, [self.kasa_id])[self.kasa_id][0]

    def say(self, no):
        with get_session() as s:
            return tuple(s.scalar(select(func.count()).select_from(m).where(k == no, *e)) for m, k, e in (
                (KasaMakbuzu, KasaMakbuzu.belge_no, ()), (FinansHareketi, FinansHareketi.belge_no, ()),
                (CariIslem, CariIslem.belge_no, ()),
                (CariKapatma, CariKapatma.kaynak_belge_no, (CariKapatma.iptal.is_(False),))))

    def sil(self, m, **ek):
        return om.kalici_sil(om.silme_ozeti(om.bul("makbuz", m.id)), **ek)

    def kok(self):
        root = tk.Tk()
        root.withdraw()
        root.icerik = tk.Frame(root)
        root.icerik.pack()
        root.menu_dugmeleri = {}
        root._icerigi_temizle = lambda: [w.destroy() for w in root.icerik.winfo_children()]
        self.addCleanup(root.destroy)
        return root

    def test_1_menu_yonlendirme(self):
        import ana_panel_ui
        import finans_ui
        from tkinter import ttk

        ogeler = ana_panel_ui.MENU_ALT_OGELERI["finans"]
        self.assertEqual([o[0] for o in ogeler[:5]],
                         ["Kasalar", "Tahsilat Makbuzları", "Ödeme Makbuzları", "Bankalar", "Banka Hareketleri"])
        kabuk = SimpleNamespace(app=object(), _alt_oge_isaretle=MagicMock())
        with patch("finans_ui.kasalar_sayfasi_goster") as k, patch("kasa_makbuz_ui.kasa_makbuzlari_sayfasi") as m:
            for _e, a, _y in ogeler[:3]:
                ana_panel_ui.AnaPanelKabuk.alt_menu_ac(kabuk, a)
            k.assert_called_once_with(kabuk.app)
            self.assertEqual([c.kwargs["makbuz_turu"] for c in m.call_args_list], ["TAHSILAT", "ODEME"])
        root = self.kok()
        finans_ui.finans_menusu_goster(root)
        cerceve = [w for w in root.icerik.winfo_children() if isinstance(w, ttk.Frame)][0]
        self.assertEqual([b.cget("text") for b in cerceve.winfo_children()[:3]],
                         ["KASALAR", "TAHSİLAT MAKBUZLARI", "ÖDEME MAKBUZLARI"])

    def test_2_faturadan_ve_menuden_tek_etki(self):
        f, g = self.alis(), self.alis()
        m = self.ode("alis", g, anahtar="a1", tarih=self.dun, islem_saati="10:15")
        self.assertEqual(self.ode("alis", g, anahtar="a1").id, m.id)
        self.assertEqual(self.say(m.belge_no), (1, 1, 1, 1))
        self.assertEqual((self.kalan(f.fatura_no), self.kalan(g.fatura_no)), (D("1250"), D("0")))
        (r,) = om.listele("ODEME")["satirlar"]
        self.assertEqual((r["kaynak"], r["id"], r["tarih"]), ("makbuz", m.id, self.dun))
        self.assertTrue(r["saat"].startswith("10:15"))
        self.assertEqual(r["faturalar"], [("alis", g.id, g.fatura_no)])
        (o,) = fatura_odemelerini_listele(g.id)
        self.assertEqual(om.fatura_odemesini_bul(o["cari_islem_id"], g.id)["id"], m.id)
        with self.assertRaises(ValueError):
            self.ode("alis", g, "1")
        self.menu_makbuz("ODEME", self.tedarikci_id, "1250",
                         kapatma_dagitimi=[{"hareket_id": self.kalem(f.fatura_no)[0], "tutar": "1250"}])
        self.assertEqual(self.kalan(f.fatura_no), D("0"))
        self.assertEqual(len(fatura_odemelerini_listele(f.id)), 1)

        s = self.satis()
        t = self.ode("satis", s, "1000")
        self.assertTrue(t.islem_saati)
        self.menu_makbuz("TAHSILAT", self.musteri_id, "250", fatura_id=s.id)
        self.assertEqual(self.say(t.belge_no), (1, 1, 1, 1))
        self.assertEqual(self.say(s.fatura_no)[1], 0)
        self.assertEqual(fatura_makbuzlari(s.id)["kalan"], D("0"))
        self.assertEqual(om.listele("TAHSILAT")["adet"], 2)

        p = self.satis()
        with get_session() as ss:
            pos = ss.get(FinansHesabi, self.pos_id).hesap_adi
        self.assertTrue(om.faturadan_kaydedilebilir("satis", p.id, "KREDİ KARTI", pos))
        self.ode("satis", p, "250", odeme_sekli="KREDİ KARTI", hesap=pos)
        self.assertEqual(self.kalan(p.fatura_no), D("1000"))
        self.assertEqual(om.listele("TAHSILAT")["adet"], 3)

    def test_3_karma_ve_coklu_fatura(self):
        f, g = self.alis(), self.alis(odeme="250")
        self.ode("alis", f, "200")
        m = self.menu_makbuz("ODEME", self.tedarikci_id, "0", satirlar=[
            {"odeme_sekli": om.YONTEMLER["ODEME"]["KASA"], "finans_hesap_id": self.kasa_id, "tutar": "600"},
            {"odeme_sekli": om.YONTEMLER["ODEME"]["HAVALE"], "finans_hesap_id": self.banka, "tutar": "900"}],
            kapatma_dagitimi=[{"hareket_id": self.kalem(f.fatura_no)[0], "tutar": "1000"},
                              {"hareket_id": self.kalem(g.fatura_no)[0], "tutar": "500"}])
        self.assertEqual((self.kalan(f.fatura_no), self.kalan(g.fatura_no)), (D("50"), D("500")))
        s = om.listele("ODEME", limit=1)
        self.assertEqual((s["adet"], len(s["satirlar"]), s["toplamlar"]["TRY"]), (3, 1, D("1950")))
        (r,) = om.listele("ODEME", hesap=self.mevduat_adi)["satirlar"]
        self.assertEqual((r["id"], len(r["satirlar"]), len(r["faturalar"])), (m.id, 2, 2))

    def test_4_duzenleme_ve_cari_degisikligi(self):
        f, diger = self.alis(), self.alis()
        d = self.ode("alis", diger, "100")
        m = self.ode("alis", f, "500")
        FinansService.kasa_makbuz_guncelle(m.id, {
            "tarih": self.bugun, "cari_id": self.tedarikci_id, "makbuz_no": m.makbuz_no,
            "satirlar": [{"odeme_sekli": om.YONTEMLER["ODEME"]["KASA"], "finans_hesap_id": self.kasa_id, "tutar": "700"}],
            "kapatma_dagitimi": [{"hareket_id": self.kalem(f.fatura_no)[0], "tutar": "700"}]})
        self.assertEqual(self.kalan(f.fatura_no), D("550"))
        self.assertEqual(om.bul("makbuz", m.id)["tutar"], D("700"))
        AlisFaturasiService.onay_kaldir(f.id)
        AlisFaturasiService.kaydet(self.alis_veri(self.b), self.satir(), fatura_id=f.id)
        if not AlisFaturasiService.getir(f.id).onaylandi:
            AlisFaturasiService.onayla(f.id)
        r = om.bul("makbuz", m.id)
        self.assertEqual((r["cari_id"], r["faturalar"][0][1]), (self.b, f.id))
        self.assertEqual(om.bul("makbuz", d.id)["cari_id"], self.tedarikci_id)
        self.sil(m)
        self.assertEqual((self.kalan(f.fatura_no), self.kalan(diger.fatura_no)), (D("1250"), D("1150")))

    def test_5_aktif_kalici_silme(self):
        once = self.kasa()
        s = self.satis()
        a, b = self.ode("satis", s, "500"), self.ode("satis", s, "300")
        self.sil(a)
        self.assertEqual(self.say(a.belge_no), (0, 0, 0, 0))
        with get_session() as ss:
            self.assertIsNone(ss.scalar(select(KasaMakbuzSatiri.id).where(KasaMakbuzSatiri.makbuz_id == a.id)))
        self.assertEqual(self.kalan(s.fatura_no), D("950"))
        self.assertEqual(self.kasa(), once + 300)
        self.assertEqual([r["id"] for r in om.listele("TAHSILAT")["satirlar"]], [b.id])
        self.assertNotEqual(self.ode("satis", s, "100").makbuz_no, a.makbuz_no)

    def test_6_iptal_edilmis_ikinci_etki_yok(self):
        f = self.alis()
        m = self.ode("alis", f, "500")
        self.ode("alis", f, "200")
        FinansService.kasa_makbuz_iptal(m.id)
        once = (self.kasa(), self.kalan(f.fatura_no))
        with patch.object(FinansService, "_makbuz_etkilerini_geri_al", side_effect=AssertionError):
            self.sil(m)
        self.assertEqual((self.kasa(), self.kalan(f.fatura_no)), once)
        self.assertEqual(self.say(m.belge_no)[0], 0)

    def test_7_geri_gelmez_hata_ve_tekrar(self):
        f = self.alis()
        m = self.ode("alis", f, "500")
        ozet = om.silme_ozeti(om.bul("makbuz", m.id))
        once = (self.kasa(), self.say(m.belge_no))
        with patch("database.gider_kart_odeme_service._belge_no_rezerve_et", side_effect=RuntimeError("orta hata")):
            with self.assertRaises(RuntimeError):
                om.kalici_sil(ozet)
        self.assertEqual((self.kasa(), self.say(m.belge_no)), once)
        with self.assertRaises(ValueError):
            om.kalici_sil({**ozet, "surum": "eski"})
        self.assertFalse(om.kalici_sil(ozet, istek_anahtari="x")["tekrar"])
        sonra = self.kasa()
        self.assertTrue(om.kalici_sil(ozet, istek_anahtari="x")["tekrar"])
        with self.assertRaises(ValueError):
            om.kalici_sil(ozet, istek_anahtari="y")
        AlisFaturasiService.onay_kaldir(f.id)
        AlisFaturasiService.kaydet(self.alis_veri(), self.satir(), fatura_id=f.id)
        if not AlisFaturasiService.getir(f.id).onaylandi:
            AlisFaturasiService.onayla(f.id)
        self.assertEqual((self.kasa(), self.kalan(f.fatura_no)), (sonra, D("1250")))

        tah = {"tahsilat_tarihi": self.bugun, "tutar": D("400"), "odeme_sekli": "NAKİT / KASA", "hesap": "TEST KASA"}
        s = self.satis([tah])
        tid = s.tahsilatlar[0].id
        (r,) = om.listele("TAHSILAT")["satirlar"]
        om.kalici_sil(om.silme_ozeti(r))
        with self.assertRaises(ValueError):
            SatisFaturasiService.tahsilatlari_guncelle(s.id, [{**tah, "id": tid}], beklenen_idler=[tid])
        self.assertEqual(self.kalan(s.fatura_no), D("1250"))

        g = self.alis(odeme="300")
        with get_session() as ss:
            surum = ss.get(AlisFaturasi, g.id).row_version
        (r,) = om.listele("ODEME")["satirlar"]
        om.kalici_sil(om.silme_ozeti(r))
        self.assertEqual(self.kalan(g.fatura_no), D("1250"))
        with self.assertRaises(ValueError):
            AlisFaturasiService.kaydet(self.alis_veri(odeme="300", row_version=surum), self.satir(), fatura_id=g.id)
        AlisFaturasiService.onay_kaldir(g.id)
        with self.assertRaises(ValueError):
            AlisFaturasiService.kaydet(self.alis_veri(odeme="300", row_version=surum), self.satir(), fatura_id=g.id)

    def test_8_eski_odm_ve_liste_kimligi(self):
        import kasa_makbuz_ui

        m = self.menu_makbuz("ODEME", self.tedarikci_id, "900")
        c = CariService.odeme_yap(self.b, self.dun, D("1250"), "KASA ÖDEME", "TEST KASA", "eski ödeme")
        FinansService.kasadan_bankaya_yatan(self.kasa_id, self.banka, self.bugun, D("50"))
        self.assertEqual(om.listele("ODEME")["adet"], 2)
        self.assertEqual(om.listele("ODEME", arama="ikinci tedarikci")["adet"], 1)
        root = self.kok()
        with patch("ui_bg.arka_planda", _hemen):
            ui = kasa_makbuz_ui.kasa_makbuzlari_sayfasi(root, makbuz_turu="ODEME")
            tablo = ui["tablo"]
            tablo.configure(displaycolumns=("tutar", "cari", "saat", "belge"))
            ui["sirala"]("tutar")
            iid = tablo.get_children()[0]
            self.assertEqual(tablo.set(iid, "belge"), c.belge_no)
            tablo.selection_set(iid)
            dugmeler = {}

            def tara(w):
                for x in w.winfo_children():
                    if isinstance(x, tk.Button):
                        dugmeler[x.cget("text")] = x
                    tara(x)
            tara(root.icerik)
            with patch("kasa_evrak_ui.KasaEvrakDialog") as dlg:
                dlg.return_value.winfo_exists.return_value = False
                dlg.return_value.degisti = False
                dugmeler["Görüntüle"].invoke()
                self.assertEqual(dlg.call_args.args[1]["belge_no"], c.belge_no)
            with patch("ortak_makbuz_ui.messagebox.askyesno", return_value=True) as onay:
                dugmeler["Kalıcı Sil"].invoke()
            metin = onay.call_args.args[1]
            for parca in (c.belge_no, "İKİNCİ TEDARİKÇİ", "1.250,00"):
                self.assertIn(parca, metin)
            self.assertEqual(self.say(c.belge_no), (0, 0, 0, 0))
            self.assertEqual(list(tablo.get_children()), [str(m.id)])
