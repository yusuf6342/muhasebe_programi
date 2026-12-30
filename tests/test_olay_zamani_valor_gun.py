"""İşlem saati, liste türleri ve Valör Gün — izole test veritabanı."""

from __future__ import annotations

import csv
import json
import os
import tempfile
import tkinter as tk
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import func, select

from tests.stok_test_ortami import StokOrtami

import giris_paneli_ui as gp
from database import giris_ozet_service as go
from database import valor_gun_service as vg
from database.cari_bakiye_service import liste_bakiyeleri
from database.cari_ortalama_valor_service import calculate_account_average_value_date
from database.database import get_session
from database.finans_service import FinansService
from database.finans_zaman_service import hareket_zamanlari
from database.islem_saati import OTOMATIK_METIN, aktarim_kapsami, bugun_istanbul, form_saati, saat_sira
from database.models.cari import CariIslem, CariKapatma
from database.models.finans import FinansHareketi, FinansHesabi, KasaMakbuzu
from database.olay_zaman_service import olay_zamanlari, zaman_aciklamasi
from database.tahsilat_saati import kart_hareketlerine_saat_ekle

D = Decimal


def _senkron(_w, is_fn, on_ok=None, on_err=None, **_kw):
    try:
        sonuc = is_fn()
    except Exception as hata:  # noqa: BLE001
        if on_err:
            on_err(hata)
        return
    if on_ok:
        on_ok(sonuc)


class OlayZamaniValorGunTest(unittest.TestCase):
    def setUp(self):
        self._ayar = tempfile.TemporaryDirectory(prefix="olay_zaman_")
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        self.o = StokOrtami("olay_zaman")
        go.onbellegi_temizle()
        vg.onbellegi_temizle()
        self.gun = bugun_istanbul()
        with get_session() as s:
            kasa = FinansHesabi(hesap_adi="ANA KASA", hesap_turu="KASA", aktif=True)
            banka = FinansHesabi(hesap_adi="TEST BANKA", hesap_turu="BANKA", aktif=True)
            s.add_all([kasa, banka])
            s.flush()
            self.kasa_id, self.banka_id = int(kasa.id), int(banka.id)
        self._yetki = patch("database.finans_service.yazma_zorunlu")
        self._yetki.start()

    def tearDown(self):
        self._yetki.stop()
        self.o.kapat()
        self._env.stop()
        self._ayar.cleanup()
        go.onbellegi_temizle()
        vg.onbellegi_temizle()

    def _veri(self, tutar, cari=None, **ek):
        v = {"tarih": self.gun, "cari_id": cari or self.o.mus_id, "makbuz_no_otomatik": True,
             "satirlar": [{"odeme_sekli": "NAKİT / KASA", "finans_hesap_id": self.kasa_id, "tutar": tutar}]}
        v.update(ek)
        return v

    def _iz(self, mid):
        with get_session() as s:
            return olay_zamanlari(s, "kasa_makbuzlari", [s.get(KasaMakbuzu, mid)])[mid]

    def _bacak(self, no):
        with get_session() as s:
            hs = s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == no)).all()
            return [z.get("islem_saati") for z in hareket_zamanlari(s, hs).values()]

    def test_uzun_acik_form_kayit_anini_kullanir(self):
        an = datetime.combine(self.gun, datetime.min.time()).replace(hour=16, minute=5, second=9)
        saat = form_saati("09:00:00", "09:00:00", yeni=True)
        self.assertEqual(saat, OTOMATIK_METIN)
        with patch("database.finans_zaman_service.simdi", return_value=an):
            m = FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("100", islem_saati=saat))
        self.assertEqual(m.islem_saati, "16:05:09")
        iz = self._iz(m.id)
        self.assertEqual(iz["kaynak"], "islem")
        self.assertEqual(iz["kayit_zamani"], an)
        self.assertEqual(iz["hassasiyet"], "saniye")
        self.assertEqual(self._bacak(m.belge_no), ["16:05:09"])
        self.assertIn("Kayıt Saati", zaman_aciklamasi(iz))

    def test_odeme_ve_havale_ayni_saatle_gorunur(self):
        FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("500", islem_saati="08:00"))
        o = FinansService.kasa_odeme_makbuzu_kaydet(self._veri("120", self.o.ted_id, islem_saati="10:20"))
        self.assertEqual(self._iz(o.id)["hassasiyet"], "dakika")
        self.assertEqual(self._bacak(o.belge_no), ["10:20"])
        no = FinansService.alinan_havale(self.banka_id, self.gun, "75", cari_id=self.o.mus_id,
                                         islem_saati="11:11:11")
        self.assertEqual(self._bacak(no), ["11:11:11"])
        oz = go.ozet(self.gun, zorla=True)
        odeme = next(x for x in oz["odeme"]["kalemler"] if x["belge_no"] == o.belge_no)
        self.assertEqual(odeme["islem_saati"], "10:20")
        self.assertIsNotNone(odeme.get("zaman_bilgisi"))
        havale = [x for x in oz["tahsilat"]["kalemler"] if x["belge_no"] == no]
        self.assertEqual(len(havale), 1)
        self.assertEqual(havale[0]["islem_saati"], "11:11:11")
        FinansService.alinan_havale(self.banka_id, self.gun, "80", cari_id=self.o.mus_id, belge_no=no)
        self.assertEqual(self._bacak(no), ["11:11:11"])

    def test_geri_tarih_aktarim_ve_gecersiz_saat(self):
        dun = self.gun - timedelta(days=1)
        m = FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("10", tarih=dun, islem_saati=OTOMATIK_METIN))
        self.assertIsNone(m.islem_saati)
        self.assertEqual(self._iz(m.id)["kaynak"], "geri_tarih")
        with aktarim_kapsami():
            a = FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("11"))
            b = FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("12", islem_saati="07:30"))
        self.assertIsNone(a.islem_saati)
        self.assertEqual(b.islem_saati, "07:30")
        self.assertEqual(self._iz(b.id)["kaynak"], "aktarim")
        with self.assertRaises(ValueError):
            FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("13", islem_saati="24:00"))
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count(KasaMakbuzu.id))), 3)

    def test_duzeltme_kayit_zamanini_korur_ve_eszamanliyi_reddeder(self):
        m = FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("40", islem_saati="09:00:00"))
        once = self._iz(m.id)
        with self.assertRaises(ValueError):
            FinansService.kasa_makbuz_saat_tamamla(m.id, "09:30", neden=" ")
        FinansService.kasa_makbuz_saat_tamamla(m.id, "09:30", neden="Dekont kontrolü",
                                               beklenen="09:00:00", beklenen_kontrol=True)
        sonra = self._iz(m.id)
        self.assertEqual(sonra["kayit_zamani"], once["kayit_zamani"])
        self.assertIsNotNone(sonra["guncelleme_zamani"])
        self.assertEqual(self._bacak(m.belge_no), ["09:30"])
        with self.assertRaises(ValueError):
            FinansService.kasa_makbuz_saat_tamamla(m.id, "10:00", neden="x", beklenen="09:00:00",
                                                   beklenen_kontrol=True)
        FinansService.kasa_makbuz_guncelle(m.id, self._veri("45"))
        self.assertEqual(FinansService.kasa_makbuz_getir(m.id).islem_saati, "09:30")
        self.assertEqual(self._iz(m.id)["kayit_zamani"], once["kayit_zamani"])
        self.assertEqual(self._bacak(m.belge_no), ["09:30"])
        FinansService.kasa_makbuz_iptal(m.id)
        self.assertEqual(self._iz(m.id)["islem_saati"], "09:30")

    def test_tekrar_gonderim_ikinci_kayit_uretmez(self):
        a = FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("20", istek_anahtari="olay-1"))
        try:
            FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("20", istek_anahtari="olay-1"))
        except ValueError:
            pass
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count(KasaMakbuzu.id))), 1)
        self.assertEqual(self._iz(a.id)["islem_saati"], a.islem_saati)

    def test_kart_satiri_kaynak_saati_plan_saatsiz(self):
        FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("500"))
        o = FinansService.kasa_odeme_makbuzu_kaydet(self._veri("60", self.o.ted_id, islem_saati="13:00:00"))
        satirlar = [
            {"id": None, "belge_no": f"{o.belge_no}-K1-T2", "islem_tarihi": self.gun,
             "tarih": self.gun + timedelta(days=30)},
            {"id": None, "belge_no": o.belge_no, "islem_tarihi": None, "tarih": self.gun},
        ]
        with get_session() as s:
            kart_hareketlerine_saat_ekle(s, satirlar)
        self.assertEqual(satirlar[0]["islem_saati"], "13:00:00")
        self.assertNotIn("islem_saati", satirlar[1])
        self.assertEqual(sorted(["", "10:00", "09:59:59"], key=saat_sira), ["09:59:59", "10:00", ""])

    def test_valor_kartla_ayni_ve_salt_okunur(self):
        self.o.alis(10, 10, self.gun - timedelta(days=20))
        f = self.o.satis(1, 100, self.gun - timedelta(days=10))
        self.o.satis(1, 300, self.gun)
        from database.models.satis_faturasi import SatisFaturasi

        with get_session() as s:
            kayit = s.get(SatisFaturasi, f.id)
            kayit.approved_at = datetime.combine(kayit.fatura_tarihi, datetime.min.time())
        bak = liste_bakiyeleri([self.o.mus_id, self.o.ted_id])

        def sayim():
            with get_session() as s:
                return (s.scalar(select(func.count(CariIslem.id))), s.scalar(select(func.count(CariKapatma.id))))

        once = sayim()
        sonuc = vg.toplu_valor_gun(bak, rapor_tarihi=self.gun)
        self.assertEqual(sayim(), once)
        self.assertEqual(liste_bakiyeleri([self.o.mus_id, self.o.ted_id]), bak)
        for cid in (self.o.mus_id, self.o.ted_id):
            kart = calculate_account_average_value_date(cid, rapor_tarihi=self.gun)
            self.assertEqual(sonuc[cid]["gun"], kart["ortalama_valor_gun"])
            self.assertTrue(sonuc[cid]["kalemler"])
        self.assertEqual(sonuc[self.o.mus_id]["gun"], 3)  # 10*120/480 = 2.5 → 3
        self.assertEqual(sonuc[self.o.ted_id]["gun"], 20)
        gecmis = self.gun - timedelta(days=5)
        g = vg.toplu_valor_gun({self.o.mus_id: D("120")}, rapor_tarihi=gecmis)[self.o.mus_id]
        self.assertEqual(g["gun"], 5, g)
        self.assertEqual(len(g["kalemler"]), 1)

    def test_valor_sunum_durumlari(self):
        sifir = vg.sunum(None, 0, self.gun)
        self.assertEqual((sifir["metin"], sifir["sebep"]), ("—", vg.ACIK_YOK))
        self.assertEqual(vg.sunum(None, 10, self.gun)["metin"], vg.HESAPLANAMADI)
        temel = {"valor_turu": "BORC", "valor_dahil_tutar": D("10"), "ortalama_valor_gun": 0}
        self.assertEqual(vg.sunum(temel, 10, self.gun)["metin"], "0")
        self.assertEqual(vg.sunum({**temel, "ortalama_valor_gun": -2}, 10, self.gun)["metin"], "-2")
        self.assertIn("kısmi", vg.sunum({**temel, "valor_haric_tutar": D("5")}, 15, self.gun)["metin"])
        self.assertEqual(vg.sunum(temel, -10, self.gun)["metin"], vg.HESAPLANAMADI)
        liste = [{"gun": None}, {"gun": 2}, {"gun": 10}]
        self.assertEqual([x["gun"] for x in vg.sirala(liste, lambda x: x, azalan=True)], [10, 2, None])
        self.assertEqual([x["gun"] for x in vg.sirala(liste, lambda x: x)], [2, 10, None])

    def test_liste_turleri_ve_eski_profil(self):
        for tur in (gp.LISTE_OZET, gp.LISTE_PLAN, gp.LISTE_CARI_BAKIYE):
            yol = gp.ayrinti_ayar_dosyasi("deneme")
            eski = gp.ayrinti_varsayilan_ayarlari(gp.LISTE_ISLEM)
            eski["kolonlar"]["cari"]["genislik"] = 222
            yol.write_text(json.dumps(eski), encoding="utf-8")
            ayar = gp.ayrinti_ayarlari_yukle("deneme", tur)
            self.assertNotIn("islem_saati", ayar["sira"])
            self.assertEqual(ayar["kolonlar"]["cari"]["genislik"], 222)
            self.assertEqual("valor_gun" in ayar["sira"], tur == gp.LISTE_CARI_BAKIYE)
        self.assertIn("islem_saati", gp.ayrinti_varsayilan_ayarlari(gp.LISTE_ISLEM)["sira"])

    def test_cari_bakiye_penceresi_valor_csv_ve_yenileme(self):
        self.o.alis(10, 10, self.gun - timedelta(days=7))
        self.o.satis(1, 100, self.gun - timedelta(days=4))
        try:
            kok = tk.Tk()
        except tk.TclError as hata:
            self.skipTest(str(hata))
        kok.withdraw()
        try:
            with patch("ui_bg.arka_planda", _senkron):
                oz = go.ozet(self.gun, zorla=True)
                kalemler = oz["tedarikci_acik"]["musteri_borc"]["kalemler"]
                p = gp.AyrintiPenceresi(kok, "Müşteri borçları", kalemler, liste_turu=gp.LISTE_CARI_BAKIYE)
                gorunen = list(p.tablo["displaycolumns"])
                self.assertNotIn("islem_saati", gorunen)
                self.assertEqual(gorunen[gorunen.index("acik_kalan_tutar") + 1], "valor_gun")
                iid = p.tablo.get_children()[0]
                self.assertEqual(p.tablo.set(iid, "valor_gun"), "4")
                yol = os.path.join(self._ayar.name, "v.csv")
                with patch("giris_paneli_ui.filedialog.asksaveasfilename", return_value=yol), \
                        patch("giris_paneli_ui.messagebox.showinfo"):
                    p.csv_kaydet()
                with open(yol, encoding="utf-8-sig") as f:
                    satir, toplam = csv.DictReader(f, delimiter=";")
                self.assertNotIn("İşlem Saati", satir)
                self.assertEqual(satir["Valör Gün"], "4")
                self.assertEqual(toplam["Valör Gün"], "—")
                p._varsayilana_don()
                self.assertNotIn("islem_saati", list(p.tablo["displaycolumns"]))

                likit = gp.AyrintiPenceresi(kok, "Likit varlıklar", oz["likit"].get("kalemler") or [],
                                            liste_turu=gp.LISTE_OZET)
                self.assertNotIn("islem_saati", list(likit.tablo["displaycolumns"]))
                self.assertNotIn("islem_saati", likit._csv_sira())

                yk = gp.yenileme_kapsami(None, "tahsilat", "Gerçek tahsilat", "bugun", self.gun)
                t = gp.AyrintiPenceresi(kok, "Gerçek tahsilat — deneme", [], liste_turu=gp.LISTE_ISLEM,
                                        yenileme_kapsami=yk)
                m = FinansService.kasa_tahsilat_makbuzu_kaydet(self._veri("30", islem_saati="12:00:00"))
                paket = t._kalemleri_sonuctan(go.ozet(self.gun, zorla=True))
                t.kalemleri_yenile(paket[0], hata=paket[1])
                self.assertEqual([k["belge_no"] for k in t._kalemler], [m.belge_no])
                self.assertEqual(t.tablo.set(t.tablo.get_children()[0], "islem_saati"), "12:00:00")
        finally:
            kok.destroy()

    def test_kart_ve_kredi_sutun_tanimlari_uyumlu(self):
        import finans_ui as fu
        from fatura_satir_kolon_prefs import EKRAN_KK_HAREKET, EKRAN_KREDI_HAREKET, ayarlari_yukle

        self.assertEqual(list(fu._KK_HAR_BASLIK)[fu._KK_TUTAR_RAW_IDX], "tutar")
        self.assertEqual(len(fu._KK_HAR_EXCEL_SUTUN), len(fu._KK_HAR_BASLIK))
        self.assertEqual(fu._KK_HAR_EXCEL_SUTUN[fu._KK_TUTAR_RAW_IDX][0], "Tutar")
        for ekran in (EKRAN_KK_HAREKET, EKRAN_KREDI_HAREKET):
            self.assertIn("saat", json.dumps(ayarlari_yukle(ekran)))

    def test_kart_kredi_ve_bakiye_ekranlari_acilir(self):
        import finans_ui as fu
        import satin_alma_ui as su
        from database.models.finans import BankaKarti

        self.o.alis(10, 10, self.gun - timedelta(days=6))
        with get_session() as s:
            kart = BankaKarti(banka_adi="Test Bank", aktif=True)
            s.add(kart)
            s.flush()
            kk = FinansHesabi(hesap_adi="Test KK", hesap_turu="BANKA", banka_karti_id=kart.id,
                              alt_hesap_turu="KREDI_KARTI", para_birimi="TRY", aktif=True)
            kr = FinansHesabi(hesap_adi="Test Kredi", hesap_turu="BANKA", banka_karti_id=kart.id,
                              alt_hesap_turu="KREDILER", para_birimi="TRY", aktif=True)
            s.add_all([kk, kr])
            s.flush()
            s.add(FinansHareketi(hesap_id=kk.id, tarih=self.gun, hareket_turu="KK ÖDEME",
                                 belge_no="KKT-1", tutar=D("25")))
            s.add(FinansHareketi(hesap_id=kr.id, tarih=self.gun, hareket_turu="KREDİ KULLANDIRIM",
                                 belge_no="KRT-1", tutar=D("50")))
            kart_id = kart.id
        try:
            kok = tk.Tk()
        except tk.TclError as hata:
            self.skipTest(str(hata))
        kok.withdraw()
        kok.icerik = tk.Frame(kok)
        kok.icerik.pack(fill="both", expand=True)
        kok._icerigi_temizle = lambda: [w.destroy() for w in kok.icerik.winfo_children()]
        kok.alis_raporlari_goster = lambda: None
        try:
            with patch("ui_bg.arka_planda", _senkron), patch("tkinter.messagebox.showerror"), \
                    patch("tkinter.messagebox.showinfo"), patch("tkinter.messagebox.showwarning"):
                banka = FinansService.banka_karti_getir(kart_id)
                d = fu.KrediKartiIslemleriDialog(kok, banka)
                d._secim = "ESLEMESIZ"
                d._detay_yenile()
                self.assertEqual(list(d.tablo["columns"]), list(fu._KK_HAR_BASLIK))
                self.assertTrue(d._hareket_ham)
                for h in d._hareket_ham:
                    self.assertEqual(len(h["values"]), len(fu._KK_HAR_BASLIK))
                    self.assertEqual(len(h["raw"]), len(fu._KK_HAR_BASLIK))
                    self.assertEqual(D(str(h["raw"][fu._KK_TUTAR_RAW_IDX])), D("25"))
                    self.assertRegex(h["values"][1], r"^\d{2}:\d{2}:\d{2}$")
                d.destroy()

                k = fu.KredilerIslemleriDialog(kok, banka)
                k._eslesmesiz_var.set(True)
                k._secili_kredi_id = 1
                with patch.object(FinansService, "banka_kredi_getir", return_value={"banka_karti_id": kart_id}), \
                        patch.object(FinansService, "banka_kredi_taksitleri", return_value=[]):
                    k._detaylari_yenile()
                self.assertEqual(list(k.tablo["columns"]), list(fu._KRE_HAR_BASLIK))
                self.assertTrue(k._hareket_ham)
                for h in k._hareket_ham:
                    self.assertEqual(len(h["values"]), len(fu._KRE_HAR_BASLIK))
                    self.assertEqual(len(h["raw"]), len(fu._KRE_HAR_BASLIK))
                k.destroy()

                with patch.object(su, "_menu_isaretle"):
                    su.tedarikci_bakiye_durum_goster(kok)
                self.assertEqual(kok._tedarikci_bakiye_tablo.set(str(self.o.ted_id), "valor_gun"), "6")
        finally:
            kok.destroy()


if __name__ == "__main__":
    unittest.main()
