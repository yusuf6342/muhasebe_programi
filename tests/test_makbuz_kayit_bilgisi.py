"""Makbuz tarihi → satır tarihi eşitlemesi ve Kayıt Bilgisi (talimat 2026-12-23, A–H).

Yalnız geçici SQLite veritabanı kullanır.
"""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import create_engine, inspect, select, text

from database.database import get_session
from database.finans_service import FinansService
from database.makbuz_kayit_bilgisi import (
    BILINMIYOR, DEGISMEDI, KAYDEDILMEDI, _istanbul, kayit_bilgisi, schema_guncelle,
)
from database.models.finans import (
    CariVirmanMakbuzu, FinansHareketi, KasaMakbuzSatiri, KasaMakbuzu, KrediKartiOdemeTaksit,
)
from database.models.genel_muhasebe import MuhasebeIslemGecmisi
from kasa_makbuz_ui import SIRKET_KARTI_SEKLI
from tests.test_tahsilat_makbuzu_ui import TahsilatMakbuzuEkranTest as _Ekran

T15, T10 = date(2026, 12, 15), date(2026, 12, 10)


class MakbuzKayitBilgisiTest(unittest.TestCase):
    setUp = _Ekran.setUp

    def tearDown(self):
        # Kök, açık alt pencereler varken yok edilirse Windows Tk süreci düşürebilir
        for w in list(self.root.winfo_children()):
            w.destroy()
        self.root.update()
        _Ekran.tearDown(self)

    _dialog, _cari_sec, _satir = _Ekran._dialog, _Ekran._cari_sec, _Ekran._satir
    _makbuz_sayisi, _hareket_sayilari = _Ekran._makbuz_sayisi, _Ekran._hareket_sayilari

    def _kayitli(self, tarih="15.12.2026"):
        d = self._dialog()
        self._cari_sec(d, "çelik")
        d.tarih_var.set(tarih)
        self._satir(d, "100", "NAKİT / KASA", "TEST KASA")
        self.assertTrue(d.kaydet(), self.mesajlar)
        return d, d.result.id

    def _gecmis(self, makbuz_id):
        with get_session() as s:
            return [(g.islem, g.detay) for g in s.scalars(
                select(MuhasebeIslemGecmisi)
                .where(MuhasebeIslemGecmisi.kayit_turu == "belge:kasa_makbuzu",
                       MuhasebeIslemGecmisi.kayit_id == makbuz_id)
                .order_by(MuhasebeIslemGecmisi.id))]

    def test_a_ust_tarih_butun_satirlari_esitler(self):
        d = self._dialog()
        self._cari_sec(d, "çelik")
        d.tarih_var.set("15.12.2026")
        self.assertEqual(d.satir_tarih_var.get(), "15.12.2026")
        self._satir(d, "100", "NAKİT / KASA", "TEST KASA")
        self._satir(d, "200", "GELEN HAVALE", self.mevduat_adi)
        self._satir(d, "300", "KREDİ KARTIYLA TAHSİLAT")
        self.assertEqual({s["tarih"] for s in d.satirlar}, {T15})
        d.tarih_var.set("10.12.2026")
        self.assertEqual({s["tarih"] for s in d.satirlar}, {T10})
        self.assertEqual(d.satir_tarih_var.get(), "10.12.2026")
        self.assertEqual(str(d.satir_tarih_entry.cget("state")), "readonly")
        self.assertTrue(d.kaydet(), self.mesajlar)
        with get_session() as s:
            self.assertEqual(set(s.scalars(select(KasaMakbuzSatiri.tarih))), {T10})
            self.assertEqual(set(s.scalars(select(FinansHareketi.tarih))), {T10})
        d.kapat()

    def test_b_temizle_yontem_ve_yeni_satir_bugune_dondurmez(self):
        d = self._dialog()
        d.tarih_var.set("15.12.2026")
        d._satir_alanlarini_temizle()
        self.assertEqual(d.satir_tarih_var.get(), "15.12.2026")
        for sekil in ("GELEN HAVALE", "KREDİ KARTIYLA TAHSİLAT", "NAKİT / KASA"):
            d.sekil_var.set(sekil)
            d._sekil_degisti()
            self.assertEqual(d.satir_tarih_var.get(), "15.12.2026")
        self._satir(d, "10")
        self.assertEqual(d.satir_tarih_var.get(), "15.12.2026")

    def test_c_gecersiz_tarih_uygulanmaz_eski_veri_korunur(self):
        d, mid = self._kayitli()
        with get_session() as s:  # satır tarihi makbuzdan farklı eski kayıt
            s.scalar(select(KasaMakbuzSatiri).where(KasaMakbuzSatiri.makbuz_id == mid)).tarih = T10
            s.commit()
        d.kapat()
        once = (self._hareket_sayilari(), self._gecmis(mid), kayit_bilgisi(mid))
        g = self._dialog(makbuz_id=mid)
        self.assertEqual(g.satirlar[0]["tarih"], T10)
        g.duzenlemeye_gec()
        g._tarih_onaylandi()
        self.assertEqual(g.satirlar[0]["tarih"], T10)
        self.assertFalse(g._kirli)
        for metin in ("1", "15.1", "31.02.2026", ""):
            g.tarih_var.set(metin)
            g._tarih_onaylandi()
            g._satir_alanlarini_temizle()
            self.assertEqual(g.satirlar[0]["tarih"], T10)
            self.assertEqual(g.satir_tarih_var.get(), "15.12.2026")
        self.assertFalse(g.kaydet())
        with patch("kasa_makbuz_ui.messagebox.askyesno", return_value=True):
            g._vazgec()
        self.assertEqual((g.tarih_var.get(), g.satirlar[0]["tarih"]), ("15.12.2026", T10))
        g.kapat()
        self.assertEqual((self._hareket_sayilari(), self._gecmis(mid), kayit_bilgisi(mid)), once)
        with get_session() as s:
            self.assertEqual(s.scalar(select(KasaMakbuzSatiri.tarih)), T10)

    def test_d_kayittan_once_kayit_bilgisi(self):
        d = self._dialog()
        once = self._hareket_sayilari()
        p = d.kayit_bilgisi_ac()
        self.assertEqual(p.degerler, {"Durum": KAYDEDILMEDI})
        p.destroy()
        self.assertEqual(self._hareket_sayilari(), once)
        self.assertEqual([m for m in self.mesajlar if m[0] == "showerror"], [])
        d.kapat()

    def test_e_gecmis_tarihli_ilk_kayit_gercek_an(self):
        bas = datetime.now(timezone.utc) - timedelta(seconds=2)
        d, mid = self._kayitli()
        self.assertEqual(kayit_bilgisi(mid)["makbuz_tarihi"], "15.12.2026")
        d.kapat()
        g = self._dialog(makbuz_id=mid)
        p = g.kayit_bilgisi_ac()
        with get_session() as s:
            m = s.get(KasaMakbuzu, mid)
            an = _istanbul(m.olusturma_tarihi)
            self.assertEqual((m.tarih, m.satirlar[0].tarih, m.updated_at), (T15, T15, None))
        self.assertTrue(bas <= an <= datetime.now(timezone.utc) + timedelta(seconds=1))
        self.assertEqual(p.degerler["Sisteme İlk Kayıt"], an.strftime("%d.%m.%Y %H:%M:%S"))
        self.assertEqual(p.degerler["Kaydeden Kullanıcı"], "Test Admin (admin)")
        self.assertEqual(p.degerler["Son Değişiklik"], DEGISMEDI)
        self.assertEqual([i for i, _ in self._gecmis(mid)], ["kaydet"])
        p.destroy()
        g.kapat()

    def test_f_duzenlemede_ilk_kayit_sabit_tarih_degisimi_gunlukte(self):
        d, mid = self._kayitli()
        ilk = kayit_bilgisi(mid)
        d.duzenlemeye_gec()
        d.aciklama_var.set("not")
        d.tarih_var.set("10.12.2026")
        self.assertEqual(d.satirlar[0]["tarih"], T10)
        # Başarısız kayıt damga ve günlük bırakmaz
        with patch("database.muhasebe_entegrasyon.muhasebe_hook", side_effect=ValueError("deneme")):
            self.assertFalse(d.kaydet())
        self.assertEqual(kayit_bilgisi(mid), ilk)
        self.assertTrue(d.kaydet(), self.mesajlar)
        son = kayit_bilgisi(mid)
        self.assertEqual((son["ilk_kayit"], son["kaydeden"]), (ilk["ilk_kayit"], ilk["kaydeden"]))
        self.assertRegex(son["son_degisiklik"], r"^\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}$")
        self.assertEqual(son["degistiren"], "Test Admin (admin)")
        self.assertIn("Makbuz tarihi: 15.12.2026 → 10.12.2026", son["gecmis"][0]["detay"])
        self.assertIn("Açıklama: — → not", son["gecmis"][0]["detay"])
        self.assertEqual(son["gecmis"][0]["kullanici"], "admin")
        d.kapat()

    def test_g_eski_kayit_bilinmiyor_toplu_doldurma_yok(self):
        d, mid = self._kayitli()
        d.kapat()
        alanlar = ("olusturma_tarihi", "created_by_user_id", "created_by_username", "created_by_full_name")
        with get_session() as s:
            m = s.get(KasaMakbuzu, mid)
            for a in (*alanlar, "islem_saati"):
                setattr(m, a, None)
            for g in s.scalars(select(MuhasebeIslemGecmisi)):
                s.delete(g)
            s.commit()
        schema_guncelle(self.eng)
        g = self._dialog(makbuz_id=mid)
        p = g.kayit_bilgisi_ac()
        for alan in ("Sisteme İlk Kayıt", "Kaydeden Kullanıcı", "Son Değişiklik", "Son Değiştiren"):
            self.assertEqual(p.degerler[alan], BILINMIYOR)
        self.assertNotRegex(g.saat_var.get(), r"\d{2}:\d{2}")
        p.destroy()
        g.kapat()
        with get_session() as s:
            m = s.get(KasaMakbuzu, mid)
            self.assertEqual([getattr(m, a) for a in (*alanlar, "islem_saati")], [None] * 5)

    def test_g_eski_tabloya_sutun_bos_eklenir(self):
        eng = create_engine("sqlite://")
        with eng.begin() as b:
            b.execute(text("CREATE TABLE kasa_makbuzlari (id INTEGER PRIMARY KEY, tarih DATE)"))
            b.execute(text("INSERT INTO kasa_makbuzlari VALUES (1, '2026-01-05')"))
        schema_guncelle(eng)
        schema_guncelle(eng)
        self.assertIn("olusturma_tarihi", {s["name"] for s in inspect(eng).get_columns("kasa_makbuzlari")})
        with eng.connect() as b:
            satir = b.execute(text(
                "SELECT olusturma_tarihi, created_by_username, updated_at FROM kasa_makbuzlari")).one()
        self.assertEqual(tuple(satir), (None, None, None))
        eng.dispose()

    def test_h_cari_kasa_ve_dar_pencerede_dugme_tam(self):
        for ek in ({"cari_id": self.musteri_id}, {"finans_hesap_id": self.kasa_id}):
            for gen in (1100, 780):
                d = self._dialog(**ek)
                d.geometry(f"{gen}x700")
                d.update()
                b = d.btn_kayit_bilgisi
                self.assertTrue(b.winfo_ismapped() and d.btn_kaydet.winfo_ismapped())
                self.assertGreaterEqual(b.winfo_width(), b.winfo_reqwidth())
                # Dar pencerede form yatay kaydırılır; düğme kaydırılan içeriğin içinde kalmalı
                alan = d if gen == 1100 else d._ic
                self.assertLessEqual(b.winfo_rootx() + b.winfo_width(), alan.winfo_rootx() + alan.winfo_width(), (ek, gen))
                self.assertLessEqual(d.saat_entry.winfo_rootx() + d.saat_entry.winfo_width(), b.winfo_rootx())
                d.kapat()

    def test_h_fatura_acilisi(self):
        from tests.test_fatura_tahsilat_makbuzu import _fatura_ekle

        with get_session() as s:
            f = _fatura_ekle(s, self.musteri_id, "SF-KB-1", date(2026, 12, 1), "500")
            s.flush()
            fid = f if isinstance(f, int) else f.id
            s.commit()
        d = self._dialog(fatura_id=fid)
        self.assertTrue(d.btn_kayit_bilgisi.winfo_ismapped())
        p = d.kayit_bilgisi_ac()
        self.assertEqual(p.degerler, {"Durum": KAYDEDILMEDI})
        p.destroy()
        d.tarih_var.set("15.12.2026")
        self.assertEqual(d.satir_tarih_var.get(), "15.12.2026")
        d.kapat()

    def test_ilk_taksit_tarihi_esitlemede_degismez(self):
        d = self._dialog("ODEME")
        self._cari_sec(d, "yıldız")
        d.tarih_var.set("15.12.2026")
        d.sekil_var.set(SIRKET_KARTI_SEKLI)
        d._sekil_degisti()
        d.cekim_turu_var.set("Taksitli")
        d._kart_alanlarini_ayarla()
        d.taksit_var.set("3")
        d.ilk_vade_var.set("20.01.2027")
        d.tutar_var.set("300")
        self.assertTrue(d.satir_ekle(), self.mesajlar)
        d.tarih_var.set("10.12.2026")
        with patch.object(d, "_kapatma_secimi_ekle", return_value=True):
            self.assertTrue(d.kaydet(), self.mesajlar)

        def vadeler():
            with get_session() as s:
                return list(s.scalars(select(KrediKartiOdemeTaksit.vade_tarihi)
                                      .where(KrediKartiOdemeTaksit.aktif.is_(True))
                                      .order_by(KrediKartiOdemeTaksit.vade_tarihi)))

        beklenen = [date(2027, 1, 20), date(2027, 2, 20), date(2027, 3, 20)]
        self.assertEqual(vadeler(), beklenen)
        d.duzenlemeye_gec()
        d.tarih_var.set("12.12.2026")
        with patch.object(d, "_kapatma_secimi_ekle", return_value=True):
            self.assertTrue(d.kaydet(), self.mesajlar)
        self.assertEqual(vadeler(), beklenen)
        d.kapat()

    def test_saat_tamamla_iptal_ve_virman_damgasi(self):
        from database.cari_virman_makbuz_service import CariVirmanMakbuzService as V

        d, mid = self._kayitli()
        d.kapat()
        FinansService.kasa_makbuz_saat_tamamla(mid, "09:30")
        FinansService.kasa_makbuz_iptal(mid)
        self.assertEqual([i for i, _ in self._gecmis(mid)], ["kaydet", "saat_tamamla", "iptal"])
        veri = {"tarih": T15, "musteri_id": self.musteri_id, "tedarikci_id": self.tedarikci_id,
                "tutar": Decimal("50"), "makbuz_no": "V-1"}
        v = V.kaydet(veri)
        ilk = kayit_bilgisi(v.id, virman=True)
        self.assertEqual((ilk["son_degisiklik"], ilk["kaydeden"]), (DEGISMEDI, "Test Admin (admin)"))
        V.guncelle(v.id, {**veri, "tarih": T10})
        son = kayit_bilgisi(v.id, virman=True)
        self.assertEqual(son["ilk_kayit"], ilk["ilk_kayit"])
        self.assertIn("Makbuz tarihi: 15.12.2026 → 10.12.2026", son["gecmis"][0]["detay"])
        with get_session() as s:
            an = s.get(CariVirmanMakbuzu, v.id).olusturma_tarihi
        self.assertLess(abs(_istanbul(datetime.now(timezone.utc)).replace(tzinfo=None) - an), timedelta(minutes=1))


if __name__ == "__main__":
    unittest.main()
