"""Satıştan iade ekranı: Ödeme Şekli kolonu, detay, bağlama ve «Müşteriye İade Ödemesi» düğmesi (izole veri)."""

from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select

import fatura_satir_kolon_prefs as kp
from database.database import get_session
from database.models.finans import FinansHesabi
from database.finans_service import FinansService
from database.satis_iade_faturasi_service import SatisIadeFaturasiService
from database.satis_iade_odeme_service import iade_odeme_plani
from tests import test_alis_iade_faturasi as _alis_iade
from tests.test_satis_iade_odeme_kaynagi import BUGUN, HAVALE, KART, NAKIT, OdemeKaynagiOrtami

D = Decimal


class IadeOdemeEkranTest(OdemeKaynagiOrtami):
    def setUp(self):
        super().setUp()
        with get_session() as s:
            self.pos_adi = s.get(FinansHesabi, self.pos_id).hesap_adi
        self._tmp_ayar = tempfile.TemporaryDirectory()
        kok = Path(self._tmp_ayar.name)
        self._ekran_yamalari = [
            patch("fatura_satir_kolon_prefs.ayar_dosyasi", lambda ekran: kok / f"{ekran}.json"),
            patch("satis_personeli_ui.aktif_satis_personelleri", return_value=[]),
            patch("satis_personeli_ui.satis_personeli_degistirme_yetkisi", return_value=True),
            patch("fatura_acilis_cache.satis_personelleri", return_value=[]),
            patch("fatura_manuel_fiyat_ui.fiyat_degistirme_yetkisi", return_value=True),
            patch("fatura_manuel_fiyat_ui.maliyet_alti_kontrol", return_value=True),
            patch("tkinter.messagebox.askyesno", return_value=True),
            patch("tkinter.messagebox.showinfo"),
            patch("tkinter.messagebox.showwarning"),
            patch("tkinter.messagebox.showerror"),
        ]
        self.soru, self.bilgi, self.uyari, self.hata = [y.start() for y in self._ekran_yamalari][-4:]
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()
        for y in reversed(self._ekran_yamalari):
            y.stop()
        self._tmp_ayar.cleanup()
        super().tearDown()

    def ac(self, iade=None, **ek):
        import app

        d = app.SatisIadeFaturasiDialog(self.root, **({"iade": iade} if iade else {"cari": self.musteri_id}), **ek)
        self.pompala(d)
        return d

    @staticmethod
    def pompala(d):
        for _ in range(8):
            d.update_idletasks()
            d.update()

    def hucre(self, d, satir, kolon):
        return d.gecmis_tablo.set(d.gecmis_tablo.get_children()[satir], kolon)

    def satir_ekle(self, d, kod="U001", adet=1, **ek):
        d.satirlar.append({
            "urun_kodu": kod, "urun_adi": kod, "barkod": "", "aciklama": "", "miktar": D(adet), "birim": "Adet",
            "birim_satis_fiyati": D("100"), "iskonto_orani": 0, "iskonto_orani_2": 0, "iskonto_orani_3": 0,
            "kdv_orani": 0, "depo": "ANA DEPO", "satir_para_birimi": "TRY", "para_birimi": "TRY", "kur": "1",
            "manuel_fiyat": False, "fifo_birim_maliyeti": D("10"), **ek})
        d._satir_listesini_yenile()

    def bagla(self, d, idx, fatura):
        """Tablodan iade satırını, geçmişten satışı seçip gerçek komutla bağlar."""
        d.satir_tablosu.selection_set(str(idx))
        self.pompala(d)
        d.urun_gecmisini_goster(kod=d.satirlar[idx]["urun_kodu"])
        sira = next(i for i, g in enumerate(d._gecmis_kayitlari) if g["fatura_id"] == fatura.id)
        d.gecmis_tablo.selection_set(d.gecmis_tablo.get_children()[sira])
        self.pompala(d)
        d.gecmis_satira_bagla()

    def odeme_penceresi(self, d, islem):
        """Düğmenin komutunu çalıştırır; açılan onay penceresinde `islem` yapılır."""
        import iade_odeme_ui

        gorulen, hatalar = [], []

        def _bekle():
            w = next((c for c in d.winfo_children() if isinstance(c, iade_odeme_ui.IadeOdemeOnayDialog)), None)
            if w is None:
                d.after(50, _bekle)
                return
            gorulen.append(w)
            w.update()
            try:
                islem(w)
            except Exception as exc:  # noqa: BLE001
                hatalar.append(exc)
            finally:
                if w.winfo_exists():
                    w.destroy()

        is_no = d.after(50, _bekle)
        d._iade_odeme_mb._komut()
        if not gorulen:
            d.after_cancel(is_no)
        if hatalar:
            raise hatalar[0]
        return gorulen

    # H
    def test_h_bagla_kaydet_yeniden_ac_vazgec_onayla(self):
        f1, f2 = self.satis(tarih=date(2026, 3, 1)), self.satis(tarih=date(2026, 4, 1))
        self.makbuz(f1, (KART, "500"))
        self.makbuz(f2, (NAKIT, "500"))
        once = self.sayilar()
        d = self.ac()
        self.satir_ekle(d, adet=2)
        d.urun_gecmisini_goster(kod="U001")
        self.assertEqual([self.hucre(d, i, "odeme") for i in (0, 1)], ["Nakit", "Kredi Kartı (POS)"])
        # Yalnız seçmek ve gezmek bağ kurmaz
        d.gecmis_tablo.selection_set(d.gecmis_tablo.get_children()[1])
        self.pompala(d)
        self.assertIn("Kredi Kartı (POS)", d.gecmis_odeme_etiket.cget("text"))
        self.assertIsNone(d.satirlar[0].get("kaynak_fatura_satiri_id"))
        self.bagla(d, 0, f1)
        self.assertEqual(d.satirlar[0]["kaynak_fatura_satiri_id"], f1.satirlar[0].id)
        self.assertEqual(self.sayilar(), once)  # görüntüleme/bağlama hareket üretmez
        self.assertTrue(d._iade_kaydet_isle(), self.hata.call_args)
        iade_id = d.iade.id
        d.destroy()

        d = self.ac(SatisIadeFaturasiService.getir(iade_id))
        self.assertEqual(d.satirlar[0]["kaynak_fatura_satiri_id"], f1.satirlar[0].id)
        self.assertFalse(d._iade_kayittan_farkli_mi())
        d.gecmis_tablo.selection_set(d.gecmis_tablo.get_children()[0]) if d.gecmis_tablo.get_children() else None
        kayitli = self.sayilar()
        self.assertTrue(self.odeme_penceresi(d, lambda w: w.destroy()))
        self.assertEqual(self.sayilar(), kayitli)  # vazgeç

        pos, kasa = self.bakiye(self.pos_id), self.bakiye(self.kasa_id)

        def onayla(w):
            s = w.satirlar[0]
            self.assertEqual((s["yontem"].get(), s["hesap"].get(), s["tutar"].get()),
                             ("Kredi Kartı (POS)", self.pos_adi, "200,00"))
            w.kaydet_btn.invoke() if hasattr(w.kaydet_btn, "invoke") else w.kaydet()

        self.odeme_penceresi(d, onayla)
        self.assertEqual(self.hata.call_args, None)
        self.assertEqual((self.bakiye(self.pos_id), self.bakiye(self.kasa_id)), (pos - 200, kasa))
        self.assertIn("ayrıca yapılmalıdır", self.bilgi.call_args.args[1])
        self.assertEqual(iade_odeme_plani(iade_id)["kalan"], D("0"))
        d.destroy()
        d = self.ac(SatisIadeFaturasiService.getir(iade_id))
        d.urun_gecmisini_goster(kod="U001", zorla=True)
        self.assertEqual(d._gecmis_kayitlari[1]["odeme"]["para_iadesi"], D("200"))
        d.destroy()

    def test_h_farkli_yontem_ve_hesap_farki_gorunur(self):
        f = self.satis()
        self.makbuz(f, (NAKIT, "200"), (HAVALE, "300"))
        i = SatisIadeFaturasiService.getir(self.iade((f, 1)).id)
        d = self.ac(i)

        def islem(w):
            self.assertEqual([s["tutar"].get() for s in w.satirlar], ["", ""])  # karma: kendiliğinden bölünmez
            self.assertEqual(str(w.kaydet_btn.cget("state")), "disabled")
            s = next(x for x in w.satirlar if x["yontem"].get() == "Havale")
            s["yontem"].set("Nakit")
            s["yontem"].event_generate("<<ComboboxSelected>>")
            w.update()
            self.assertEqual(s["hesap"].get(), "")  # hesap sessizce seçilmez
            self.assertIn("asıl ödeme Havale", s["fark"].cget("text"))
            s["tutar"].insert(0, "999")
            w._ozet_yenile()
            self.assertEqual(str(w.kaydet_btn.cget("state")), "disabled")

        once = self.sayilar()
        self.assertTrue(self.odeme_penceresi(d, islem))
        self.assertEqual(self.sayilar(), once)
        d.destroy()

    def test_h_bagsiz_satirda_secim_istenir(self):
        self.satis()
        d = self.ac()
        self.satir_ekle(d)
        self.soru.return_value = False
        once = self.sayilar()
        d.musteriye_iade_odemesi_ac()
        self.assertIn("Seçili Satışa Bağla", self.soru.call_args.args[1])
        self.assertEqual((self.sayilar(), d.iade), (once, None))
        d.destroy()

    # I
    def test_i_coklu_kaynak_kaynak_degisimi_bhd(self):
        f1, f2 = self.satis(), self.satis(urunler=("U002",))
        f3 = self.satis()
        self.makbuz(f1, (NAKIT, "500"))
        self.makbuz(f2, (KART, "500"))
        self.makbuz(f3, (HAVALE, "500"))
        d = self.ac()
        self.satir_ekle(d)
        self.satir_ekle(d, "U002")
        self.bagla(d, 0, f1)
        self.bagla(d, 1, f2)
        self.assertEqual([s["kaynak_fatura_satiri_id"] for s in d.satirlar], [f1.satirlar[0].id, f2.satirlar[0].id])
        self.bagla(d, 0, f3)  # kaynak değişimi yalnız o satırı etkiler
        self.assertEqual([s["kaynak_fatura_satiri_id"] for s in d.satirlar], [f3.satirlar[0].id, f2.satirlar[0].id])
        d.satirlar[0]["fiyat_kdv_dahil"] = True  # D esası bağ ve ödemeyi bozmaz
        d._satir_listesini_yenile()
        self.assertTrue(d._iade_kaydet_isle(), self.hata.call_args)
        self.assertTrue(d.satirlar[0]["fiyat_kdv_dahil"])

        def islem(w):
            self.assertEqual({(s["yontem"].get(), s["tutar"].get()) for s in w.satirlar},
                             {("Havale", "100,00"), ("Kredi Kartı (POS)", "100,00")})

        self.assertTrue(self.odeme_penceresi(d, islem))
        # Müşteri/ürün temizliği eski özeti bırakmaz
        d._gecmis_temizle()
        self.assertEqual(d.gecmis_odeme_etiket.cget("text"), "")
        d.destroy()

    def test_i_kolon_ayari_ayri_ve_kalici_detay_acilir(self):
        f = self.satis()
        self.makbuz(f, (NAKIT, "200"), (KART, "100"))
        d = self.ac()
        self.satir_ekle(d)
        ana = tuple(d.satir_tablosu["displaycolumns"])
        d.urun_gecmisini_goster(kod="U001")
        gorunen = list(d.gecmis_tablo["displaycolumns"])
        self.assertEqual(gorunen[gorunen.index("fatura") + 1], "odeme")
        self.assertEqual(self.hucre(d, 0, "odeme"), "Kısmi: Nakit + Kredi Kartı")
        dlg = d.gecmis_kolon_ayarlari_ac()
        dlg._satirlar["odeme"][0].set(False)
        dlg._uygula_kaydet()
        self.assertNotIn("odeme", d.gecmis_tablo["displaycolumns"])
        self.assertEqual(tuple(d.satir_tablosu["displaycolumns"]), ana)
        d.gecmis_tablo.selection_set(d.gecmis_tablo.get_children()[0])
        detay = d.odeme_detayi_ac()
        metin = detay.metin.get("1.0", "end")
        for beklenen in ("TEST KASA", self.pos_adi, "MKB-", "fatura düzeyinde", "Ödenmemiş kısım"):
            self.assertIn(beklenen, metin)
        detay.destroy()
        d.destroy()
        d = self.ac()
        self.assertNotIn("odeme", d.gecmis_tablo["displaycolumns"])
        d.destroy()


class IadeOdemeFisiTest(_alis_iade._MuhasebeTaban):
    def test_odeme_fisi_bir_kez_ve_iptalde_kapanir(self):
        from database.models.finans import FinansHareketi
        from database.satis_faturasi_service import SatisFaturasiService
        from database.satis_iade_odeme_service import iade_odeme_kaydet

        self._ayar("otomatik")
        self._alis(miktar="100", fiyat="100")
        fid = self._taslak_satis()
        SatisFaturasiService.onayla(fid)
        f = SatisFaturasiService.getir(fid)
        kasa_id = self._kasa()
        FinansService.kasa_tahsilat_makbuzu_kaydet({
            "tarih": BUGUN, "cari_id": self.musteri_id, "makbuz_no_otomatik": True, "fatura_id": fid,
            "satirlar": [{"odeme_sekli": NAKIT, "finans_hesap_id": kasa_id, "tutar": "2400"}]})
        s = f.satirlar[0]
        iade = SatisIadeFaturasiService.kaydet(
            {"iade_tarihi": BUGUN, "cari_id": self.musteri_id, "depo": "ANA DEPO", "iade_odeme_tutari": D("0")},
            [{"urun_kodu": "U001", "urun_adi": "U001", "miktar": D("1"), "birim": "Adet", "birim_fiyat": D("200"),
              "iskonto_orani": D("0"), "kdv_orani": D("20"), "kaynak_fatura_satiri_id": s.id,
              "fifo_birim_maliyeti": s.fifo_birim_maliyeti}])
        self.assertEqual(self._fis_sayisi("satis_iade"), 1)
        once = self._tutarli()
        kn = iade_odeme_plani(iade.id)["kaynaklar"][0]["kanallar"][0]
        kalem = [{"fatura_id": fid, "kanal": kn["anahtar"], "yontem": "NAKIT", "hesap_id": kasa_id, "tutar": "240"}]
        for _ in range(2):  # yeniden gönderim ikinci fiş üretmez
            iade_odeme_kaydet(iade.id, kalem, tarih=BUGUN, islem_kimligi="ayni-islem")
        self.assertEqual((self._fis_sayisi("satis_iade"), self._fis_sayisi("satis_iade_odeme")), (1, 1))
        kalemler = self._kalemler("satis_iade_odeme", iade.id)
        self.assertEqual(sorted(kalemler.values()), [(D("0"), D("240")), (D("240"), D("0"))])
        with get_session() as o:
            self.assertEqual(len(o.scalars(select(FinansHareketi).where(
                FinansHareketi.belge_no == f"{iade.iade_no}-O1")).all()), 1)
        sonra = self._tutarli()
        self.assertEqual({k: sonra.get(k, D("0")) - once.get(k, D("0")) for k in {*once, *sonra}
                          if sonra.get(k) != once.get(k)}, {k: b - a for k, (b, a) in kalemler.items()})
        SatisIadeFaturasiService.iptal_et(iade.id)
        self._tutarli()
        self.assertEqual(self._kalemler("satis_iade_odeme", iade.id), {})

    _taslak_satis = _alis_iade.tma.MuhasebelestirmeAyarlariTest._taslak_satis


del OdemeKaynagiOrtami

if __name__ == "__main__":
    unittest.main()
