"""Satıştan iade: kaynak ödeme şekli ve müşteriye para iadesi (izole SQLite; canlı veri yok)."""

from __future__ import annotations

import threading
import unittest
import uuid
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select, text, update

from database.database import get_session
from database.finans_service import FinansService
from database.models.cari import CariIslem, CariKapatma, SatisHareketi
from database.models.finans import FinansHareketi, FinansHesabi
from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeOdemesi
from database.models.stok import Depo, StokHareketi, StokKarti
from database.satis_faturasi_service import SatisFaturasiService
from database.satis_iade_faturasi_service import SatisIadeFaturasiService
from database.satis_iade_odeme_service import iade_odeme_kaydet, iade_odeme_plani
from database.satis_odeme_kaynak_service import METIN_BILINMIYOR, odeme_kaynaklari
from tests import test_tahsilat_makbuzu as _taban

D = Decimal
BUGUN = date.today()
NAKIT, KART, HAVALE = "NAKİT / KASA", "KREDİ KARTIYLA TAHSİLAT", "ALINAN HAVALE / EFT"


class OdemeKaynagiOrtami(unittest.TestCase):
    def setUp(self):
        _taban.TahsilatMakbuzuTest.setUp(self)
        with get_session() as s:
            s.add(Depo(ad="ANA DEPO", aktif=True, varsayilan=True))
            for kod in ("U001", "U002"):
                s.add(StokKarti(stok_kodu=kod, stok_adi=f"Ürün {kod}", birim="Adet", aktif=True, is_deleted=False))
            self.mevduat_id = s.scalar(select(FinansHesabi.id).where(FinansHesabi.hesap_adi == self.mevduat_adi))
        self._yamalar = [
            patch("database.muhasebe_entegrasyon.muhasebe_hook", lambda *_a, **_k: None),
            patch("database.satis_personeli.secimi_dogrula", return_value=(1, "Test Admin")),
        ]
        for y in self._yamalar:
            y.start()
        from database.alis_faturasi_service import AlisFaturasiService

        AlisFaturasiService.kaydet(
            {"fatura_tarihi": date(2026, 1, 5), "vade_tarihi": date(2026, 1, 5), "cari_id": self.tedarikci_id,
             "depo": "ANA DEPO", "odeme_tutari": D("0")},
            [{"urun_kodu": k, "urun_adi": k, "miktar": D("500"), "birim": "Adet", "birim_fiyat": D("10"),
              "iskonto_orani": D("0"), "kdv_orani": D("0"), "lot_no": f"L{k}"} for k in ("U001", "U002")])

    def tearDown(self):
        for y in reversed(self._yamalar):
            y.stop()
        _taban.TahsilatMakbuzuTest.tearDown(self)

    # KDV 0: tutarlar doğrudan okunur (birim fiyat 100)
    def satis(self, adet=5, ici=(), tarih=BUGUN, urunler=("U001",), cari_id=None):
        f = SatisFaturasiService.kaydet(
            {"fatura_tarihi": tarih, "vade_tarihi": tarih, "cari_id": cari_id or self.musteri_id,
             "depo": "ANA DEPO", "sales_person_id": 1},
            [{"urun_kodu": k, "urun_adi": k, "miktar": D(adet), "birim": "Adet", "birim_fiyat": D("100"),
              "iskonto_orani": D("0"), "kdv_orani": D("0")} for k in urunler],
            tahsilat_verileri=[{"tutar": D(t), "odeme_sekli": s, "hesap": h, "tahsilat_tarihi": tarih}
                               for s, h, t in ici])
        SatisFaturasiService.onayla(f.id)
        return SatisFaturasiService.getir(f.id)

    def makbuz(self, fatura, *satirlar):
        hesap = {NAKIT: self.kasa_id, KART: self.pos_id, HAVALE: self.mevduat_id}
        return FinansService.kasa_tahsilat_makbuzu_kaydet({
            "tarih": BUGUN, "cari_id": fatura.cari_id, "makbuz_no_otomatik": True, "fatura_id": fatura.id,
            "satirlar": [{"odeme_sekli": s, "finans_hesap_id": hesap[s], "tutar": t,
                          **({"kart_tipi": "KREDI_KARTI", "taksit_sayisi": 1} if s == KART else {})}
                         for s, t in satirlar]})

    def iade(self, *parcalar, iade_id=None, **ek):
        """parcalar: (fatura | None, adet[, satır sırası])"""
        satirlar = []
        for p in parcalar:
            f, adet, sira = (*p, 0)[:3]
            s = f.satirlar[sira] if f else None
            satirlar.append({"urun_kodu": s.urun_kodu if s else "U001", "urun_adi": "x", "miktar": D(adet),
                             "birim": "Adet", "birim_fiyat": D("100"), "iskonto_orani": D("0"), "kdv_orani": D("0"),
                             "kaynak_fatura_satiri_id": s.id if s else None,
                             "fifo_birim_maliyeti": D("10"), "kaynak_yok_onay": s is None})
        ilk = next((p[0] for p in parcalar if p[0]), None)
        return SatisIadeFaturasiService.kaydet(
            {"iade_tarihi": BUGUN, "cari_id": self.musteri_id, "kaynak_fatura_id": ilk.id if ilk else None,
             "depo": "ANA DEPO", "iade_odeme_tutari": D("0"), **ek}, satirlar, iade_id=iade_id)

    def metin(self, f):
        return odeme_kaynaklari([f.id])[f.id]["metin"]

    @staticmethod
    def oneriler(plan):
        return [{"fatura_id": k["fatura_id"], "kanal": kn["anahtar"], "yontem": kn["yontem"],
                 "hesap_id": kn["hesap_id"], "tutar": kn["oneri"]}
                for k in plan["kaynaklar"] for kn in k["kanallar"] if kn["oneri"] > 0]

    def ode(self, iade, kalemler, kimlik=None):
        return iade_odeme_kaydet(iade.id, kalemler, tarih=BUGUN, islem_kimligi=kimlik or str(uuid.uuid4()))

    def bakiye(self, hesap_id):
        with get_session() as s:
            ad = s.get(FinansHesabi, hesap_id).hesap_adi
            return sum((D(str(h.tutar)) * FinansService.hareket_isareti(h.hareket_turu)
                        for h in s.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == hesap_id))), D("0")
                       ) if ad else D("0")

    def net(self):
        return FinansService.cari_bakiye_ozeti(self.musteri_id)["bakiye"]

    def sayilar(self):
        with get_session() as s:
            return tuple(len(s.scalars(select(m.id)).all())
                         for m in (CariIslem, FinansHareketi, SatisHareketi, StokHareketi, CariKapatma, SatisIadeOdemesi))


class KaynakVeOdemeTest(OdemeKaynagiOrtami):
    # A
    def _tam(self, sekil, hesap_id, metin, yontem):
        f = self.satis()
        self.makbuz(f, (sekil, "500"))
        self.assertEqual(self.metin(f), metin)
        i = self.iade((f, 1))
        plan = iade_odeme_plani(i.id)
        on = self.oneriler(plan)
        self.assertEqual([(o["yontem"], o["hesap_id"], o["tutar"]) for o in on], [(yontem, hesap_id, D("100"))])
        once_bakiye, once_net = self.bakiye(hesap_id), self.net()
        self.assertEqual(once_net, D("900"))  # açılış 1000 + satış 500 − tahsilat 500 − iade 100
        r = self.ode(i, on)
        self.assertEqual(self.bakiye(hesap_id), once_bakiye - 100)
        self.assertEqual(self.net(), D("1000"))
        self.assertEqual(iade_odeme_plani(i.id)["kalan"], D("0"))
        self.assertEqual(odeme_kaynaklari([f.id])[f.id]["kalan_para"], D("400"))
        return f, i, r

    def test_a_nakit(self):
        self._tam(NAKIT, self.kasa_id, "Nakit", "NAKIT")

    def test_a_kart_dogru_pos_referansi(self):
        f, i, r = self._tam(KART, self.pos_id, "Kredi Kartı (POS)", "KART")
        self.assertIn("POS işlem", r[0]["kaynak_referans"])
        self.assertIn("MKB-", r[0]["kaynak_referans"])
        self.assertEqual(r[0]["banka_durumu"], "BANKADA TEYİT BEKLİYOR")

    def test_a_havale(self):
        self._tam(HAVALE, self.mevduat_id, "Havale", "HAVALE")

    def test_a_fatura_ici_tahsilat(self):
        f = self.satis(ici=[(NAKIT, "TEST KASA", "500")])
        self.assertEqual(self.metin(f), "Nakit")
        o = odeme_kaynaklari([f.id])[f.id]
        self.assertEqual((o["para_odenen"], o["bilinmeyen"], len(o["odemeler"])), (D("500"), D("0"), 1))

    # B
    def test_b_karma_tek_yontem_uydurmaz(self):
        f = self.satis()
        self.makbuz(f, (NAKIT, "200"), (KART, "300"))
        self.assertEqual(self.metin(f), "Karma: Nakit + Kredi Kartı")
        i = self.iade((f, 1))
        plan = iade_odeme_plani(i.id)
        k = plan["kaynaklar"][0]
        self.assertEqual(self.oneriler(plan), [])
        self.assertEqual({x["yontem"]: x["kalan"] for x in k["kanallar"]}, {"NAKIT": D("200"), "KART": D("300")})
        self.assertTrue(any("fatura düzeyinde" in n for n in k["notlar"]))
        nakit = next(x for x in k["kanallar"] if x["yontem"] == "NAKIT")
        kart = next(x for x in k["kanallar"] if x["yontem"] == "KART")
        self.ode(i, [{"fatura_id": f.id, "kanal": nakit["anahtar"], "yontem": "NAKIT", "hesap_id": self.kasa_id,
                      "tutar": "60"},
                     {"fatura_id": f.id, "kanal": kart["anahtar"], "yontem": "KART", "hesap_id": self.pos_id,
                      "tutar": "40"}])
        o = odeme_kaynaklari([f.id])[f.id]
        self.assertEqual({x["yontem"]: x["kalan"] for x in o["odemeler"][0]["kanallar"]},
                         {"NAKIT": D("140"), "KART": D("260")})
        # Kalan 4 adet: kalan paranın tamamı döndüğü için her kanal kendi kalanıyla önerilir
        i2 = self.iade((f, 4))
        self.assertEqual({x["yontem"]: x["tutar"] for x in self.oneriler(iade_odeme_plani(i2.id))},
                         {"NAKIT": D("140"), "KART": D("260")})

    # C
    def test_c_kismi_once_borca_sonra_para(self):
        f = self.satis()
        self.makbuz(f, (HAVALE, "300"))
        self.assertEqual(self.metin(f), "Kısmi: Havale")
        i = self.iade((f, 3))  # 300 iade: 200 açık borca, 100 para
        plan = iade_odeme_plani(i.id)
        self.assertEqual((plan["mahsup"], plan["kalan"]), (D("200"), D("100")))
        self.assertEqual([o["tutar"] for o in self.oneriler(plan)], [D("100")])

    def test_c_odenmemis_satista_para_onerilmez(self):
        f = self.satis()
        self.assertEqual(self.metin(f), "Ödenmedi")
        i = self.iade((f, 2))
        plan = iade_odeme_plani(i.id)
        self.assertEqual((plan["kalan"], self.oneriler(plan)), (D("0"), []))
        with self.assertRaises(ValueError):
            self.ode(i, [{"fatura_id": f.id, "kanal": None, "yontem": "NAKIT", "hesap_id": self.kasa_id,
                          "tutar": "10"}])

    # D
    def test_d_virman_havale_sayilmaz(self):
        from database.cari_virman_makbuz_service import CariVirmanMakbuzService

        f = self.satis()
        with get_session() as s:
            acik = sum((D(str(x)) for x in s.scalars(select(SatisHareketi.kalan_acik_tutar).where(
                SatisHareketi.cari_id == self.musteri_id))), D("0"))
        CariVirmanMakbuzService.kaydet({
            "tarih": BUGUN, "musteri_id": self.musteri_id, "tedarikci_id": self.tedarikci_id,
            "tutar": acik, "aciklama": "test", "makbuz_no_otomatik": True})
        o = odeme_kaynaklari([f.id])[f.id]
        self.assertEqual((o["metin"], o["para_odenen"]), ("Fatura Virman", D("0")))
        i = self.iade((f, 1))
        k = iade_odeme_plani(i.id)["kaynaklar"][0]
        self.assertEqual((k["kanallar"], k["elle_sinir"]), ([], D("0")))
        with self.assertRaises(ValueError):
            self.ode(i, [{"fatura_id": f.id, "kanal": None, "yontem": "NAKIT", "hesap_id": self.kasa_id,
                          "tutar": "10"}])

    # E
    def test_e_ayni_cari_ayni_urun_faturalar_karismaz(self):
        f1 = self.satis(tarih=date(2026, 3, 1))
        f2 = self.satis(tarih=date(2026, 4, 1))
        f3 = self.satis(tarih=date(2026, 5, 1))
        self.makbuz(f1, (KART, "500"))
        self.makbuz(f2, (NAKIT, "500"))
        o = odeme_kaynaklari([f1.id, f2.id, f3.id])
        self.assertEqual([o[f.id]["metin"] for f in (f1, f2, f3)], ["Kredi Kartı (POS)", "Nakit", "Ödenmedi"])

    # F
    def test_f_onceki_iade_cift_tik_ve_iki_terminal(self):
        f = self.satis()
        self.makbuz(f, (KART, "500"))
        i = self.iade((f, 2))
        on = self.oneriler(iade_odeme_plani(i.id))
        kismi = [{**on[0], "tutar": "50"}]
        kimlik = str(uuid.uuid4())
        self.ode(i, kismi, kimlik)
        sayi = self.sayilar()
        self.ode(i, kismi, kimlik)  # çift tık / yeniden gönderim
        self.assertEqual(self.sayilar(), sayi)
        self.assertEqual(iade_odeme_plani(i.id)["kalan"], D("150"))
        with self.assertRaises(ValueError):
            self.ode(i, [{**on[0], "tutar": "200"}])
        self.assertEqual(self.sayilar(), sayi)

        sonuc, hata, bariyer = [], [], threading.Barrier(2)

        def terminal():
            bariyer.wait()
            try:
                sonuc.append(self.ode(i, [{**on[0], "tutar": "150"}]))
            except Exception as exc:  # noqa: BLE001
                hata.append(exc)

        isler = [threading.Thread(target=terminal) for _ in range(2)]
        [t.start() for t in isler]
        [t.join() for t in isler]
        self.assertEqual((len(sonuc), len(hata)), (1, 1), hata)
        self.assertEqual(iade_odeme_plani(i.id)["odenen"], D("200"))

    def test_f_para_iadesi_ayrica_mahsup_edilemez(self):
        f = self.satis()
        self.makbuz(f, (NAKIT, "500"))
        i = self.iade((f, 1))
        self.ode(i, self.oneriler(iade_odeme_plani(i.id)))
        with get_session() as s:
            avans = s.scalar(select(SatisHareketi).where(
                SatisHareketi.belge_no == i.iade_no, SatisHareketi.satis_tutari == 0))
            self.assertEqual(D(str(avans.kalan_acik_tutar)) if avans else D("0"), D("0"))

    # G
    def test_g_iptal_makbuz_odenmedi(self):
        f = self.satis()
        m = self.makbuz(f, (NAKIT, "500"))
        FinansService.kasa_makbuz_iptal(m.id)
        self.assertEqual(self.metin(f), "Ödenmedi")

    def test_g_eski_baglantisiz_kayit_bilinmiyor(self):
        f = self.satis()
        with get_session() as s:  # kapatma belgesi olmayan eski kapanış
            s.execute(update(SatisHareketi).where(SatisHareketi.belge_no == f.fatura_no).values(kalan_acik_tutar=0))
        self.assertEqual(self.metin(f), METIN_BILINMIYOR)
        i = self.iade((f, 1))
        plan = iade_odeme_plani(i.id)
        self.assertEqual((self.oneriler(plan), plan["kaynaklar"][0]["elle_sinir"]), ([], D("100")))

    def test_g_aktarilan_acik_fatura_kesin_odenmedi_denmez(self):
        f = self.satis()
        with get_session() as s:
            s.execute(text("CREATE TABLE evo_import_records(entity TEXT, source_id TEXT, target_id INTEGER, "
                           "status TEXT, target_table TEXT, source_json TEXT)"))
            s.execute(text("INSERT INTO evo_import_records VALUES('31','9',:i,'imported','satis_faturalari','{}')"),
                      {"i": f.id})
        self.assertEqual(self.metin(f), METIN_BILINMIYOR)

    def test_g_komisyon_ve_valor_aktarimi_havale_yapmaz(self):
        f = self.satis()
        self.makbuz(f, (KART, "500"))
        FinansService.pos_valor_vadesi_gelenleri_aktar(zorla=True)
        o = odeme_kaynaklari([f.id])[f.id]
        self.assertEqual((o["metin"], o["para_odenen"]), ("Kredi Kartı (POS)", D("500")))

    # H (servis)
    def test_h_kaydet_yeniden_ac_duzenle_iptal(self):
        f = self.satis()
        self.makbuz(f, (NAKIT, "500"))
        i = self.iade((f, 2))
        self.ode(i, self.oneriler(iade_odeme_plani(i.id)))
        tekrar = SatisIadeFaturasiService.getir(i.id)
        self.assertEqual(tekrar.satirlar[0].kaynak_fatura_satiri_id, f.satirlar[0].id)
        kasa, net = self.bakiye(self.kasa_id), self.net()
        # Miktar artışı: ödenen 200 korunur, yeni 100 açılır; ekrandan gelen 0 ödemeyi ezmez
        self.iade((f, 3), iade_id=i.id)
        plan = iade_odeme_plani(i.id)
        self.assertEqual((plan["odenen"], plan["kalan"]), (D("200"), D("100")))
        self.assertEqual((self.bakiye(self.kasa_id), self.net()), (kasa, net - 100))
        with self.assertRaises(ValueError):
            self.iade((f, 1), iade_id=i.id)
        self.assertEqual(iade_odeme_plani(i.id)["kalan"], D("100"))
        SatisIadeFaturasiService.iptal_et(i.id)
        self.assertEqual((self.bakiye(self.kasa_id), self.net()), (kasa + 200, D("1000")))
        with get_session() as s:
            self.assertTrue(all(r.iptal for r in s.scalars(select(SatisIadeOdemesi))))
        self.assertEqual(odeme_kaynaklari([f.id])[f.id]["kalan_para"], D("500"))

    def test_h_plan_ve_goruntuleme_hareket_uretmez(self):
        f = self.satis()
        self.makbuz(f, (NAKIT, "500"))
        i = self.iade((f, 1))
        once = self.sayilar()
        iade_odeme_plani(i.id)
        odeme_kaynaklari([f.id])
        self.assertEqual(self.sayilar(), once)

    # I
    def test_i_birden_fazla_kaynak_satir_bazinda(self):
        f1, f2 = self.satis(), self.satis(urunler=("U002",))
        self.makbuz(f1, (NAKIT, "500"))
        self.makbuz(f2, (KART, "500"))
        i = self.iade((f1, 1), (f2, 2))
        on = {o["fatura_id"]: (o["yontem"], o["tutar"]) for o in self.oneriler(iade_odeme_plani(i.id))}
        self.assertEqual(on, {f1.id: ("NAKIT", D("100")), f2.id: ("KART", D("200"))})

    def test_i_kapali_hesap_sessizce_degismez(self):
        f = self.satis()
        self.makbuz(f, (NAKIT, "500"))
        i = self.iade((f, 1))
        with get_session() as s:
            s.get(FinansHesabi, self.kasa_id).aktif = False
        plan = iade_odeme_plani(i.id)
        self.assertFalse(plan["kaynaklar"][0]["kanallar"][0]["kullanilir"])
        with self.assertRaises(ValueError):
            self.ode(i, self.oneriler(plan))

    def test_i_bagsiz_iade_yontem_onermez(self):
        i = self.iade((None, 1))
        plan = iade_odeme_plani(i.id)
        self.assertEqual((self.oneriler(plan), plan["kaynaklar"][0]["elle_sinir"]), ([], D("100")))

    def test_i_eski_tek_satirli_odeme_kalandan_duser(self):
        f = self.satis()
        self.makbuz(f, (NAKIT, "500"))
        i = self.iade((f, 2), iade_odeme_tutari=D("50"), iade_odeme_sekli=NAKIT, iade_odeme_hesabi="TEST KASA")
        plan = iade_odeme_plani(i.id)
        self.assertEqual(plan["kalan"], D("150"))
        self.assertEqual(odeme_kaynaklari([f.id])[f.id]["kalan_para"], D("450"))
        self.ode(i, self.oneriler(plan))
        kasa = self.bakiye(self.kasa_id)
        self.iade((f, 2), iade_id=i.id)  # düzenleme eski 50 + yeni 150'yi aynen korur
        self.assertEqual(self.bakiye(self.kasa_id), kasa)
        with get_session() as s:
            self.assertEqual(D(str(s.get(SatisIadeFaturasi, i.id).iade_odeme_tutari)), D("200"))


if __name__ == "__main__":
    unittest.main()
