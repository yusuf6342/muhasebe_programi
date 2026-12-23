"""GİRİŞ özeti kabul örnekleri — yalnız geçici test veritabanı (StokOrtami); gerçek firma verisine dokunmaz."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from tests.stok_test_ortami import StokOrtami

from database import giris_ozet_service as go
from database.database import get_session
from database.session_manager import oturum

D = Decimal
GUN = date(2026, 10, 10)


def gp_toplam(kalemler) -> Decimal:
    return sum((k["tutar"] for k in kalemler), D("0"))


class TarihVeOranTest(unittest.TestCase):
    def test_onceki_ay_ayni_gun_ve_yil_gecisi(self):
        self.assertEqual(go.onceki_ay_ayni_gun(date(2026, 3, 31)), date(2026, 2, 28))
        self.assertEqual(go.onceki_ay_ayni_gun(date(2024, 3, 31)), date(2024, 2, 29))
        self.assertEqual(go.onceki_ay_ayni_gun(date(2026, 1, 15)), date(2025, 12, 15))
        dn = go.donemler(date(2026, 3, 31))
        self.assertEqual(dn["onceki_ay"], (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(go.kesimler(GUN), {"bugun": GUN, "ay1": date(2026, 10, 31), "ay2": date(2026, 11, 30),
                                            "ay3": date(2026, 12, 31)})
        self.assertEqual(go.kesimler(date(2026, 12, 5))["ay3"], date(2027, 2, 28))

    def test_yuzde_ve_oran_kurallari(self):
        self.assertEqual(go.yuzde_degisim(D("0"), D("0")), (None, "Değişim yok"))
        self.assertEqual(go.yuzde_degisim(D("10"), D("0")), (None, "Önceki dönem tutarı yok"))
        self.assertEqual(go.yuzde_degisim(D("10"), D("-5")), (None, "Negatif karşılaştırma tabanı"))
        self.assertEqual(go.yuzde_degisim(D("150"), D("100")), (D("50.00"), ""))
        self.assertEqual(go.tahsilat_orani(D("6000"), D("7580")), (D("79.16"), ""))
        self.assertIsNone(go.tahsilat_orani(D("6000"), D("0"))[0])
        self.assertIsNone(go.tahsilat_orani(D("6000"), D("-10"))[0])
        self.assertEqual(go.tahsilat_orani(D("9000"), D("6000"))[0], D("150.00"))

    def test_satis_yontem_metni_acik_kismi_coklu_ve_celiski(self):
        m = go.satis_yontem_metni
        self.assertEqual(m(D("0"), D("1800"), []), go.SATIS_ACIK)
        self.assertEqual(m(D("1200"), D("0"), []), go.SATIS_DOGRULANAMADI)
        self.assertEqual(
            m(D("750"), D("450"), [{"etiket": go.SATIS_NAKIT, "tutar": D("750"), "aile": "tahsilat"}]),
            "Nakit + Açık Hesap",
        )
        self.assertEqual(
            m(D("800"), D("0"), [
                {"etiket": go.SATIS_NAKIT, "tutar": D("400"), "aile": "tahsilat"},
                {"etiket": go.SATIS_KART, "tutar": D("400"), "aile": "tahsilat"},
            ]),
            "Nakit + Kredi Kartı / POS",
        )
        self.assertEqual(
            m(D("800"), D("0"), [{"etiket": "Avans (Nakit)", "tutar": D("800"), "aile": "kapatma"}]),
            "Avans (Nakit)",
        )
        self.assertEqual(
            m(D("800"), D("0"), [
                {"etiket": go.SATIS_KART, "tutar": D("800"), "aile": "tahsilat"},
                {"etiket": go.SATIS_AVANS, "tutar": D("1600"), "aile": "kapatma"},
            ]),
            go.SATIS_DOGRULANAMADI,
        )

    def test_aylik_vade_sutunlari(self):
        kalemler = [go._kalem("x", "10000", vade=date(2026, 11, 5)), go._kalem("x", "500", vade=None),
                    go._kalem("x", "300", vade=date(2026, 10, 1)),
                    go._kalem("x", "70", vade=date(2026, 9, 15)),
                    go._kalem("x", "40", vade=GUN)]
        k = go.kova_toplamlari(kalemler, GUN)
        self.assertEqual((k["bugun"], k["ay1"], k["ay2"], k["ay3"], k["tamami"]),
                         (D("410.00"), D("340.00"), D("10000.00"), D("0.00"), D("10910.00")))
        self.assertEqual((k["vadesiz"], k["gecikmis"]), (D("500.00"), D("370.00")))
        self.assertEqual(sum(x["tutar"] for x in go.sutun_kalemleri(kalemler, GUN, "ay1")), k["ay1"])
        self.assertEqual(sum(x["tutar"] for x in go.sutun_kalemleri(kalemler, GUN, "bugun")), k["bugun"])
        self.assertEqual(sum(x["tutar"] for x in go.sutun_kalemleri(kalemler, GUN, "gecikmis")), k["gecikmis"])
        self.assertIn(date(2026, 10, 1), [x["vade"] for x in go.sutun_kalemleri(kalemler, GUN, "ay1")])
        self.assertIn(date(2026, 10, 1), [x["vade"] for x in go.sutun_kalemleri(kalemler, GUN, "bugun")])
        self.assertNotIn(date(2026, 9, 15), [x["vade"] for x in go.sutun_kalemleri(kalemler, GUN, "ay1")])
        self.assertNotIn(GUN, [x["vade"] for x in go.sutun_kalemleri(kalemler, GUN, "gecikmis")])

    def test_gecikmis_acik_kalan_bugun_ayri_ve_odenmis_yok(self):
        kismi = go._kalem("kredi", "1000", vade=date(2026, 10, 1), acik_kalan_tutar=D("250"),
                          kapanan_tutar=D("750"), satir=go.KREDI, taksit_id=1, belge_no="KR-1")
        kismi["tutar"] = D("1000")
        kismi["kalan"] = D("250")
        odenmis = go._kalem("kredi", "800", vade=date(2026, 10, 2), acik_kalan_tutar=D("0"),
                            odenmis=True, satir=go.KREDI, taksit_id=2, belge_no="KR-2")
        bugun = go._kalem("kart", "90", vade=GUN, acik_kalan_tutar=D("90"), satir=go.KK,
                          ekstre_id=3, belge_no="KK-1")
        tekrar = dict(kismi)
        kalemler = [kismi, odenmis, bugun, tekrar]
        k = go.kova_toplamlari(kalemler, GUN)
        self.assertEqual((k["gecikmis"], k["bugun"], k["ay1"], k["tamami"]),
                         (D("250.00"), D("340.00"), D("340.00"), D("340.00")))
        gec = go.sutun_kalemleri(kalemler, GUN, "gecikmis")
        bug = go.sutun_kalemleri(kalemler, GUN, "bugun")
        self.assertEqual([x["tutar"] for x in gec], [D("250.00")])
        self.assertEqual(sum(x["tutar"] for x in gec), k["gecikmis"])
        self.assertEqual(sum(x["tutar"] for x in bug), k["bugun"])
        self.assertEqual(len(gec), 1)
        self.assertEqual(sorted(x["tutar"] for x in bug), [D("90.00"), D("250.00")])

    def test_butunlesik_finansal_durum(self):
        varlik = {"toplam": D("100000"), "likit": D("20000"), "bilinen": D("100000"), "eksik": [], "durum": go.HAZIR}
        borc = {"gercek_borc": D("40000"), "toplam": {"ay3": D("60000"), "vadesiz": D("0")}, "eksik": [],
                "kalemler": [], "durum": go.HAZIR, "bilinen_borc": D("40000")}
        f = go.finansal_durum(varlik, borc)
        self.assertEqual((f["net_varlik"], f["uc_ay_fark"], f["likit_fark"]), (D("60000.00"), D("40000.00"),
                                                                                D("-40000.00")))
        self.assertEqual(f["likit_etiket"], "Kasa ve mevduat karşılama farkı")
        borc["toplam"]["vadesiz"] = D("1")
        self.assertIn("Vade eksik", go.finansal_durum(varlik, borc)["etiketler"])


def _satir(miktar, fiyat):
    return {"urun_kodu": "U001", "urun_adi": "Test Ürün", "miktar": D(str(miktar)), "birim": "Adet",
            "birim_fiyat": D(str(fiyat)), "iskonto_orani": D("0"), "kdv_orani": D("20")}


class GirisOzetTest(unittest.TestCase):
    def setUp(self):
        from database.models.finans import BankaKarti, FinansHesabi

        self._ayar = tempfile.TemporaryDirectory(prefix="giris_ayar_")
        self._env = patch.dict(os.environ, {"LOCALAPPDATA": self._ayar.name})
        self._env.start()
        self.o = StokOrtami("giris_ozet")
        go.onbellegi_temizle()
        with get_session() as s:
            bk = BankaKarti(banka_adi="TEST BANKASI")
            s.add(bk)
            s.flush()
            self.bk = bk.id
            for ad, tur, alt in (("ANA KASA", "KASA", None), ("MEVDUAT", "BANKA", "MEVDUAT"),
                                 ("KMH", "BANKA", "KMH"), ("POS", "BANKA", "POS")):
                h = FinansHesabi(hesap_adi=ad, hesap_turu=tur, alt_hesap_turu=alt, banka_karti_id=None if
                                 tur == "KASA" else bk.id)
                s.add(h)
                s.flush()
                setattr(self, "h_" + ad.split()[-1].lower(), h.id)

    def tearDown(self):
        self.o.kapat()
        self._env.stop()
        self._ayar.cleanup()
        go.onbellegi_temizle()

    # --- yardımcılar ---
    def fh(self, hesap, tur, tutar, belge, tarih=GUN, aciklama=None):
        from database.models.finans import FinansHareketi

        with get_session() as s:
            s.add(FinansHareketi(hesap_id=hesap, tarih=tarih, hareket_turu=tur, belge_no=belge,
                                 tutar=D(str(tutar)), aciklama=aciklama))

    def ci(self, cari, tur, belge, borc=0, alacak=0, tarih=GUN, hesap_adi=None):
        from database.models.cari import CariIslem

        with get_session() as s:
            s.add(CariIslem(cari_id=cari, tarih=tarih, islem_turu=tur, belge_no=belge, borc=D(str(borc)),
                            alacak=D(str(alacak)), hesap_adi=hesap_adi))

    def fatura(self, tarih, satirlar, onayla=True):
        from database.satis_faturasi_service import SatisFaturasiService

        f = SatisFaturasiService.kaydet({"fatura_tarihi": tarih, "vade_tarihi": tarih, "cari_id": self.o.mus_id,
                                         "depo": "ANA DEPO", "odeme_tutari": D("0"), "sales_person_id": 1}, satirlar)
        if onayla:
            SatisFaturasiService.onayla(f.id)
        return f

    def ozet(self, tarih=GUN, **kw):
        return go.hesapla(tarih, bugun=GUN, **kw)

    # --- satış ---
    def test_satis_net_iade_taslak_ve_karsilastirma(self):
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        self.o.alis(100, 10, date(2026, 9, 1))
        self.fatura(GUN, [_satir(5, 1000)])
        usd = self.fatura(GUN, [_satir(1, 1000)])
        from database.models.satis_faturasi import SatisFaturasi

        with get_session() as s:
            # Dövizli faturada satır tutarları TL'dir; kur ile ikinci kez çarpılmamalı
            f = s.get(SatisFaturasi, usd.id)
            f.para_birimi, f.kur, f.borc_esasi = "USD", D("40"), "TL_SABIT"
        self.fatura(GUN, [_satir(1, 500)], onayla=False)
        self.fatura(date(2026, 9, 10), [_satir(1, 500)])
        self.fatura(date(2026, 9, 20), [_satir(1, 100)])
        SatisIadeFaturasiService.kaydet({"iade_tarihi": GUN, "cari_id": self.o.mus_id, "depo": "ANA DEPO",
                                         "aciklama": None, "iade_odeme_tutari": 0}, [_satir(1, 500)])
        sat = self.ozet()["satis"]
        b, a = sat["satirlar"]["bugun"], sat["satirlar"]["ay"]
        self.assertEqual((b["belge_adedi"], b["satis_tutari"], b["iade_adedi"], b["iade_tutari"], b["net"]),
                         (2, D("7200.00"), 1, D("600.00"), D("6600.00")))
        self.assertEqual(b["kdv_haric_net"], D("5500.00"))
        self.assertEqual((b["onceki_net"], b["fark"], b["yuzde"]), (D("600.00"), D("6000.00"), D("1000.00")))
        # Ay: 1-10 Ekim ↔ 1-10 Eylül (20 Eylül faturası karşılaştırmaya girmez)
        self.assertEqual((a["net"], a["onceki_net"]), (D("6600.00"), D("600.00")))
        self.assertTrue(sat["gun_devam"])
        self.assertEqual(sum((x["tutar"] for x in sat["kalemler"] if go._icinde(x["tarih"], (GUN, GUN))), D("0")),
                         b["net"])

    def test_coklu_sh_satiri_net_ve_kdv_haric_tutarli(self):
        """Aynı belge_no için 2. SH=0 yazılınca net 0 / KDV hariç başlık kalmamalı (RAY-00086 tipi)."""
        from database.models.cari import SatisHareketi

        self.o.alis(100, 10, date(2026, 9, 1))
        f = self.fatura(GUN, [_satir(1, 1000)])  # 1.200 TL KDV dahil, matrah 1.000
        with get_session() as s:
            sh = s.query(SatisHareketi).filter_by(belge_no=f.fatura_no).all()
            self.assertGreaterEqual(len(sh), 1)
            # İkinci satır: tutar 0 (eski hatalı üzerine-yazma senaryosu)
            s.add(SatisHareketi(
                cari_id=self.o.mus_id,
                satis_tarihi=GUN,
                belge_no=f.fatura_no,
                satis_tutari=D("0"),
                kalan_acik_tutar=D("0"),
            ))
        go.onbellegi_temizle()
        sat = self.ozet()["satis"]
        b = sat["satirlar"]["bugun"]
        self.assertEqual(b["satis_tutari"], D("1200.00"))
        self.assertEqual(b["net"], D("1200.00"))
        self.assertEqual(b["kdv_haric_net"], D("1000.00"))
        self.assertEqual(b["net_kdv"], D("200.00"))
        self.assertEqual(b["kdv_haric_net"] + b["net_kdv"], b["net"])
        kal = [x for x in sat["kalemler"] if x.get("belge_no") == f.fatura_no]
        self.assertEqual(len(kal), 1)
        self.assertEqual(kal[0]["tutar"], D("1200.00"))
        self.assertEqual(kal[0]["kdv_haric"], D("1000.00"))

    def test_net_satis_kapanan_ve_acik_kalan(self):
        """Tam / kısmi / açık fatura — Kapanan Tutar ve Açık Kalan Tutar (Kapatma Detayı ile uyumlu)."""
        from sqlalchemy import select

        from database.kapatma_izleme_service import fatura_odeme_ozeti
        from database.models.cari import SatisHareketi

        self.o.alis(100, 10, date(2026, 9, 1))
        f_acik = self.fatura(GUN, [_satir(1, 1000)])   # 1.200 TL, açık
        f_kismi = self.fatura(GUN, [_satir(1, 1000)])  # 1.200 → 750 kapanan / 450 açık (örnek oran)
        f_ornek = self.fatura(GUN, [_satir(1, 1000)])  # SH tutarını 2.000 yapıp 750/1.250
        f_kapali = self.fatura(GUN, [_satir(1, 1000)])  # tamamen kapanmış

        with get_session() as s:
            def _h(f):
                return s.scalar(
                    select(SatisHareketi).where(
                        SatisHareketi.belge_no == f.fatura_no,
                        SatisHareketi.cari_id == self.o.mus_id,
                    )
                )

            h_acik = _h(f_acik)
            h_acik.kalan_acik_tutar = h_acik.satis_tutari
            h_kismi = _h(f_kismi)
            h_kismi.kalan_acik_tutar = D("450.00")  # kapanan 750
            h_ornek = _h(f_ornek)
            h_ornek.satis_tutari = D("2000.00")
            h_ornek.kalan_acik_tutar = D("1250.00")  # kapanan 750
            h_kapali = _h(f_kapali)
            h_kapali.kalan_acik_tutar = D("0.00")

        sat = self.ozet()["satis"]
        by_no = {k["belge_no"]: k for k in sat["kalemler"] if k.get("tur") == "satis"}

        acik = by_no[f_acik.fatura_no]
        self.assertEqual(acik["tutar"], D("1200.00"))
        self.assertEqual(acik["acik_kalan_tutar"], D("1200.00"))
        self.assertEqual(acik["kapanan_tutar"], D("0.00"))
        self.assertEqual(acik["yontem"], go.SATIS_ACIK)
        self.assertEqual(by_no[f_kapali.fatura_no]["yontem"], go.SATIS_DOGRULANAMADI)

        kismi = by_no[f_kismi.fatura_no]
        self.assertEqual(kismi["kapanan_tutar"], D("750.00"))
        self.assertEqual(kismi["acik_kalan_tutar"], D("450.00"))

        ornek = by_no[f_ornek.fatura_no]
        self.assertEqual(ornek["tutar"], D("2000.00"))
        self.assertEqual(ornek["kapanan_tutar"], D("750.00"))
        self.assertEqual(ornek["acik_kalan_tutar"], D("1250.00"))

        kapali = by_no[f_kapali.fatura_no]
        self.assertEqual(kapali["kapanan_tutar"], D("1200.00"))
        self.assertEqual(kapali["acik_kalan_tutar"], D("0.00"))

        for belge_id, kalem in (
            (f_acik.id, acik),
            (f_kismi.id, kismi),
            (f_ornek.id, ornek),
            (f_kapali.id, kapali),
        ):
            oz = fatura_odeme_ozeti(int(belge_id))
            self.assertEqual(D(str(oz["kalan"])), kalem["acik_kalan_tutar"], msg=kalem["belge_no"])
            self.assertEqual(D(str(oz["kapanan"])), kalem["kapanan_tutar"], msg=kalem["belge_no"])

    def test_satis_yontemi_fatura_tahsilati_ve_avans(self):
        """Nakit, faturanın kendi finans hareketinden; avans nakit diye yazılmaz. Özet kayıt yazmaz."""
        from sqlalchemy import func, select

        from database.models.cari import CariKapatma, SatisHareketi
        from database.models.finans import FinansHareketi
        from database.models.satis_faturasi import SatisFaturasiTahsilati

        self.o.alis(100, 10, date(2026, 9, 1))
        nakit = self.fatura(GUN, [_satir(1, 1000)])
        avans = self.fatura(GUN, [_satir(1, 1000)])
        with get_session() as s:
            def hareket(f):
                return s.scalar(select(SatisHareketi).where(
                    SatisHareketi.belge_no == f.fatura_no, SatisHareketi.cari_id == self.o.mus_id,
                ))

            hareket(nakit).kalan_acik_tutar = D("0")
            s.add(SatisFaturasiTahsilati(
                fatura_id=nakit.id, tahsilat_tarihi=GUN, tutar=D("1200.00"),
                odeme_sekli="NAKİT / KASA", hesap="ANA KASA",
            ))
            s.add(FinansHareketi(
                hesap_id=self.h_kasa, tarih=GUN, hareket_turu="FATURA TAHSİLATI",
                belge_no=nakit.fatura_no, tutar=D("1200.00"), aciklama="NAKİT / KASA",
            ))
            h_avans = hareket(avans)
            h_avans.kalan_acik_tutar = D("0")
            s.add(FinansHareketi(
                hesap_id=self.h_kasa, tarih=GUN, hareket_turu="TAHSİLAT MAKBUZU",
                belge_no="TMK-AVANS", tutar=D("1200.00"),
            ))
            s.add(CariKapatma(
                islem_kimligi="t", cari_id=self.o.mus_id, kaynak_belge_no="TMK-AVANS",
                kaynak_tur="AVANS", hedef_hareket_id=h_avans.id, hedef_belge_no=avans.fatura_no,
                tutar=D("1200.00"), tarih=GUN,
            ))
        with get_session() as s:
            once = s.scalar(select(func.count(FinansHareketi.id)))
            kart_once = s.scalar(select(func.count(SatisHareketi.id)))
        by_no = {k["belge_no"]: k for k in self.ozet()["satis"]["kalemler"] if k.get("tur") == "satis"}
        self.assertEqual(by_no[nakit.fatura_no]["yontem"], go.SATIS_NAKIT)
        self.assertEqual(by_no[nakit.fatura_no]["kapanan_tutar"], D("1200.00"))
        self.assertEqual(by_no[avans.fatura_no]["yontem"], "Avans (Nakit)")
        self.assertNotEqual(by_no[avans.fatura_no]["yontem"], go.SATIS_NAKIT)
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count(FinansHareketi.id))), once)
            self.assertEqual(s.scalar(select(func.count(SatisHareketi.id))), kart_once)

    # --- tahsilat ---
    def test_tahsilat_tekil_belge_yontem_iade_pos_ve_dogrudan_odeme(self):
        from database.models.finans import CariVirmanMakbuzu

        m = self.o.mus_id
        self.ci(m, "Tahsilat", "TMK-1", alacak=5000)
        self.fh(self.h_kasa, "TAHSİLAT MAKBUZU", 2000, "TMK-1")
        self.fh(self.h_mevduat, "TAHSİLAT MAKBUZU", 3000, "TMK-1")
        self.ci(m, "Tahsilat", "POS-1", alacak=1000)
        self.fh(self.h_pos, "POS TAHSİLAT", 1000, "POS-1")
        self.fh(self.h_pos, "POS KOMİSYON", 20, "POS-1")
        self.fh(self.h_kasa, "VIRMAN ÇIKIŞ", 700, "VRM-1")
        self.fh(self.h_mevduat, "VIRMAN GİRİŞ", 700, "VRM-1")
        self.ci(m, "Ödeme", "ODM-1", borc=500)
        self.fh(self.h_kasa, "ÖDEME MAKBUZU", 500, "ODM-1")
        self.ci(m, "Virman Tahsilat", "CVT-1", alacak=4000)
        self.ci(self.o.ted_id, "Virman Ödeme", "CVO-1", alacak=4000)
        with get_session() as s:
            s.add(CariVirmanMakbuzu(belge_no="CVM-1", tahsilat_belge_no="CVT-1", odeme_belge_no="CVO-1",
                                    tarih=GUN, tutar=D("4000"), musteri_id=m, tedarikci_id=self.o.ted_id))
        oz = self.ozet()
        t = oz["tahsilat"]
        turler = {r["tur"]: r["bugun"] for r in t["turler"]}
        self.assertEqual(turler[go.NAKIT], {"adet": 1, "tutar": D("1500.00")})
        self.assertEqual(turler[go.HAVALE], {"adet": 1, "tutar": D("3000.00")})
        self.assertEqual(turler[go.KART], {"adet": 1, "tutar": D("1000.00")})
        self.assertEqual(turler[go.MUS_TED], {"adet": 1, "tutar": D("4000.00")})
        # Gerçek tahsilat = nakit+havale+kart (5500) + müşteriden tedarikçiye (4000); tekil belge
        self.assertEqual((t["toplam"]["bugun"]["adet"], t["toplam"]["bugun"]["tutar"]), (3, D("9500.00")))
        self.assertEqual(len({x["belge_no"] for x in t["gercek_toplam"] if x["tutar"] > 0}), 3)
        self.assertEqual(t["toplam"]["bugun"]["oran_mesaj"], "Net satış sıfır; oran hesaplanmadı.")
        # Kasa 2000-700-500, mevduat 3000+700. POS hareketi açık alacak değilse likide katılmaz.
        self.assertEqual(oz["likit"]["likit"], D("4500.00"))
        pos_satir = [k for k in oz["likit"]["kalemler"] if k["kaynak"] == "POS"]
        self.assertTrue(pos_satir)
        self.assertEqual(sum((k["tutar"] for k in pos_satir), D("0")), D("0.00"))

    def test_likit_yatirim_acik_pos_ve_pasif_mevduat(self):
        from types import SimpleNamespace

        from database.models.finans import FinansHesabi

        self.assertEqual(
            go.hesap_sinifi(SimpleNamespace(hesap_turu="BANKA", alt_hesap_turu="VADELI")),
            "YATIRIM",
        )
        self.assertEqual(
            go.hesap_sinifi(SimpleNamespace(hesap_turu="KREDİ KARTI", alt_hesap_turu="KREDI_KARTI")),
            "BORC_HESABI",
        )
        with get_session() as s:
            s.add(FinansHesabi(
                hesap_adi="RÖNESANS TEST", hesap_turu="BANKA", alt_hesap_turu="VADELI",
                banka_karti_id=self.bk, banka_adi="Yapı Kredi", hesap_no="HISSE-T",
                acilis_bakiyesi=D("668.00"), para_birimi="TRY", aktif=True,
            ))
            s.add(FinansHesabi(
                hesap_adi="PASİF KART MEVDUAT", hesap_turu="BANKA", alt_hesap_turu="MEVDUAT",
                acilis_bakiyesi=D("1500.00"), para_birimi="TRY", aktif=False,
            ))
        self.fh(self.h_pos, "BANKA GİRİŞ", 500, "POS-LEDGER")
        with patch(
            "database.finans_service.FinansService.pos_aktif_alacak_haritalari",
            return_value={"by_pos_hesap": {self.h_pos: {"net": D("90.00")}}},
        ):
            oz = self.ozet()
        kal = oz["likit"]["kalemler"]
        self.assertNotIn("PASİF KART MEVDUAT", [k["belge_no"] for k in kal])
        yatirim = [k for k in kal if k["kaynak"] == "Yatırım"]
        self.assertEqual([k["tutar"] for k in yatirim], [D("668.00")])
        self.assertIn("yatırım hesapları", yatirim[0]["aciklama"])
        pos = [k for k in kal if k.get("hesap_id") == self.h_pos]
        self.assertEqual(pos[0]["tutar"], D("90.00"))
        self.assertEqual(pos[0]["hesap_bakiye"], D("500.00"))
        self.assertEqual(oz["likit"]["likit"], D("758.00"))
        self.assertEqual(kal[0]["kaynak"], "POS")

    def test_evo_th_mid_ile_kasa_bacagi_yontem(self):
        """EVB-TH cari belgesi, EVB-KS veya açıklamadaki EVB kasa mid ile nakit yönteme bağlanır."""
        m = self.o.mus_id
        self.ci(m, "Tahsilat", "EVB-TH-12010", alacak=1800, hesap_adi="")
        self.fh(self.h_kasa, "TAHSİLAT MAKBUZU", 1800, "TMK-2026-1010",
                aciklama="NAKİT / KASA | EVB kasa 12010 Tahsilat")
        self.ci(m, "Tahsilat", "EVB-TH-12041", alacak=400, hesap_adi="")
        self.fh(self.h_kasa, "TAHSİLAT MAKBUZU", 400, "EVB-KS-12041",
                aciklama="EVB kasa 12041 Tahsilat")
        self.ci(m, "Tahsilat", "EVB-TH-99999", alacak=250, hesap_adi="")
        t = self.ozet()["tahsilat"]
        turler = {r["tur"]: r["bugun"] for r in t["turler"]}
        self.assertEqual(turler[go.NAKIT], {"adet": 2, "tutar": D("2200.00")})
        self.assertEqual(t["toplam"]["bugun"]["tutar"], D("2200.00"))
        self.assertEqual(t["toplam"]["bugun"]["adet"], 2)
        belirsiz = [x for x in t["kalemler"] if x["yontem"] == go.BELIRSIZ]
        self.assertEqual([x["belge_no"] for x in belirsiz], ["EVB-TH-99999"])
        self.assertTrue(any("EVB-TH-99999" in u and "eksik:" in u for u in t["uyarilar"]))

    def test_kk_cekimi_gercek_tahsilat_ve_tedarikci_odeme(self):
        """10.000 TL müşteri kartıyla tedarikçiye: gerçek tahsilat + gerçekleşen ödeme + çift sayım yok."""
        from sqlalchemy import select

        from database.haftalik_odeme_service import HaftalikOdemeService
        from database.models.cari import CariIslem
        from database.models.kk_cekimi import KkCekimi

        with get_session() as s:
            s.add(KkCekimi(
                belge_no="KKC-T-1", tarih=GUN, musteri_id=self.o.mus_id, tedarikci_id=self.o.ted_id,
                tutar=D("10000"), banka="Test", cekim_turu="TEK ÇEKİM", taksit_sayisi=1, durum="AÇIK",
            ))
            s.add(CariIslem(cari_id=self.o.mus_id, tarih=GUN, islem_turu="KK Çekimi", belge_no="KKC-T-1",
                            borc=D("0"), alacak=D("10000"), karsi_cari_id=self.o.ted_id))
            s.add(CariIslem(cari_id=self.o.ted_id, tarih=GUN, islem_turu="KK Çekimi", belge_no="KKC-T-1",
                            borc=D("10000"), alacak=D("0"), karsi_cari_id=self.o.mus_id))

        t = self.ozet()["tahsilat"]
        turler = {r["tur"]: r["bugun"] for r in t["turler"]}
        self.assertEqual(turler[go.MUS_TED], {"adet": 1, "tutar": D("10000.00")})
        self.assertEqual(t["toplam"]["bugun"]["tutar"], D("10000.00"))
        self.assertEqual(t["toplam"]["bugun"]["adet"], 1)
        # Yenilemede çift sayım yok
        t2 = self.ozet()["tahsilat"]
        self.assertEqual(t2["toplam"]["bugun"]["tutar"], D("10000.00"))
        with get_session() as s:
            od = HaftalikOdemeService._tedarikci_odemeler(s, self.o.ted_id)
        self.assertEqual(sum((o["tutar"] for o in od if o["belge_no"] == "KKC-T-1"), D("0")), D("10000.00"))
        # İptal sonrası düşer
        with get_session() as s:
            fis = s.scalar(select(KkCekimi).where(KkCekimi.belge_no == "KKC-T-1"))
            fis.durum = "İPTAL"
        self.assertEqual(self.ozet()["tahsilat"]["toplam"]["bugun"]["tutar"], D("0.00"))

    # --- borç, ödeme takvimi, varlık ---
    def _borc_verisi(self):
        from database import sabit_gider_service as sg
        from database.models.cari import Cari, SatisHareketi
        from database.models.finans import (
            BankaKredisi,
            BankaKrediTaksit,
            KrediKartiEkstre,
            KrediKartiEkstreOdeme,
            KrediKartiOdeme,
            KrediKartiOdemeTaksit,
            KrediKartiTanimi,
        )

        self.o.alis(10, 50, date(2026, 9, 1))  # tedarikçi faturası 600 TL, vade = fatura tarihi (gecikmiş)
        self.o.alis(5, 70, date(2026, 9, 2))   # 420 TL
        with get_session() as s:
            k1 = BankaKredisi(belge_no="KR-1", banka_karti_id=self.bk, kredi_adi="İşletme", ana_para=D("100000"),
                              taksit_sayisi=3, kullandirim_tarihi=date(2026, 9, 1), ilk_taksit_tarihi=date(2026, 10, 5))
            k1.taksitler = [
                BankaKrediTaksit(taksit_no=1, vade_tarihi=date(2026, 10, 5), anapara=D("0"), faiz=D("2000")),
                BankaKrediTaksit(taksit_no=2, vade_tarihi=date(2026, 11, 5), anapara=D("50000"), faiz=D("4000")),
                BankaKrediTaksit(taksit_no=3, vade_tarihi=date(2026, 12, 5), anapara=D("50000"), faiz=D("4000")),
            ]
            k2 = BankaKredisi(belge_no="KR-2", banka_karti_id=self.bk, kredi_adi="Kısa", ana_para=D("10000"),
                              taksit_sayisi=1, kullandirim_tarihi=date(2026, 9, 1), ilk_taksit_tarihi=date(2026, 11, 5))
            k2.taksitler = [BankaKrediTaksit(taksit_no=1, vade_tarihi=date(2026, 11, 5), anapara=D("10000"),
                                             faiz=D("0"), odenen_tutar=D("4000"), odenen_anapara=D("4000"),
                                             odeme_tarihi=date(2026, 10, 1),
                                             durum="KISMEN_ODENDI")]
            s.add_all([k1, k2])
            kart = KrediKartiTanimi(banka_karti_id=self.bk, kart_adi="Firma Kartı", hesap_kesim_gunu=15,
                                    son_odeme_gunu=25)
            s.add(kart)
            s.flush()
            od = KrediKartiOdeme(belge_no="KKO-1", tarih=date(2026, 10, 1), vade_tarihi=date(2026, 10, 1),
                                 banka_karti_id=self.bk, kredi_karti_id=kart.id, cari_id=self.o.ted_id,
                                 cekim_turu="TAKSITLI", taksit_sayisi=3, tutar=D("3000"))
            od.taksitler = [KrediKartiOdemeTaksit(taksit_no=i, vade_tarihi=date(2026, 9 + i, 1), tutar=D("1000"))
                            for i in (1, 2, 3)]
            s.add(od)
            ek = KrediKartiEkstre(kredi_karti_id=kart.id, kesim_tarihi=date(2026, 10, 15),
                                  donem_baslangic=date(2026, 9, 16), donem_bitis=date(2026, 10, 15),
                                  son_odeme_tarihi=date(2026, 10, 25))
            s.add(ek)
            s.flush()
            s.add(KrediKartiEkstreOdeme(ekstre_id=ek.id, belge_no="KKE-1", tarih=date(2026, 10, 8), tutar=D("400")))
            # Tedarikçi açık kalemi: SatisHareketi negatif (alacak yönü)
            s.add(SatisHareketi(cari_id=self.o.ted_id, belge_no="DVR-1", satis_tarihi=date(2026, 1, 1),
                                satis_tutari=D("-3000"), kalan_acik_tutar=D("-3000")))
            t2 = Cari(cari_kodu="T002", unvan="Avans Tedarikçi", cari_turu="Tedarikçi", aktif=True)
            s.add(t2)
            s.flush()
            self.t2 = t2.id
        # Avans: tedarikçi bize borçlu → net > 0 (borç satırı)
        self.ci(self.t2, "Ödeme", "ODM-AV", borc=8000, tarih=date(2026, 10, 1))
        self.fh(self.h_mevduat, "BANKA GİRİŞ", 38000, "BG-1", tarih=date(2026, 9, 1))
        self.fh(self.h_mevduat, "GÖNDERİLEN HAVALE", 8000, "ODM-AV", tarih=date(2026, 10, 1))
        self.fh(self.h_kmh, "BANKA ÇIKIŞ", 50000, "BC-1", tarih=date(2026, 9, 1))
        pid = sg.plan_kaydet({"kategori": "KIRA", "ad": "Kira", "odeme_gunu": 31, "tutar": "20000",
                              "baslangic_ay": "01.2026"})
        sg.donemleri_uret(GUN)
        self.fh(self.h_kasa, "KASA GİRİŞ", 5000, "KG-1", tarih=date(2026, 10, 1))
        self.fh(self.h_kasa, "GİDER FİŞİ", 5000, "GF-1", tarih=date(2026, 10, 9))
        donem = next(x for x in sg.plan_donemleri(pid, GUN) if x["ay"] == 10)
        sg.baglanti_ekle(donem["donem_id"], "GF-1", "5000")

    def test_odeme_takvimi_borc_bakiyesi_ve_finansal_durum(self):
        self._borc_verisi()
        oz = self.ozet()
        b = oz["borc"]
        self.assertEqual(b["durum"], go.HAZIR, b["uyarilar"])
        sat = {r["kod"]: r for r in b["satirlar"]}
        kr = sat[go.KREDI]
        # Kredi: takvim kalan taksitler 110.000 + kısmi ödenmiş 6.000; gerçek borç 100.000 + 2.000 faiz + 6.000
        self.assertEqual((kr["bugun"], kr["ay1"], kr["ay2"], kr["ay3"], kr["tamami"]),
                         (D("2000.00"), D("2000.00"), D("60000.00"), D("54000.00"), D("116000.00")))
        self.assertEqual(kr["gecikmis"], D("2000.00"))
        self.assertEqual(
            sum(x["tutar"] for x in go.sutun_kalemleri(b["kalemler"], GUN, "gecikmis") if x.get("satir") == go.KREDI),
            kr["gecikmis"],
        )
        borc = dict(b["borc_satirlari"])
        self.assertEqual(borc["Kredi borcu (kalan anapara + vadesi gelmiş faiz)"], D("108000.00"))
        # Kart: ekstre 1000-400 ödendi = 600 (25 Ekim), sonraki taksitler kesime girmedi
        kk = sat[go.KK]
        self.assertEqual((kk["ay1"], kk["ay2"], kk["ay3"]), (D("600.00"), D("1000.00"), D("1000.00")))
        self.assertEqual(borc["Kredi kartı borcu"], D("2600.00"))
        self.assertEqual((sat[go.KMH]["bugun"], sat[go.KMH]["ay1"]), (D("0.00"), D("50000.00")))
        # Tedarikçi açık cari borcu ödeme takviminde ve borç bakiyelerinde yer almaz
        self.assertEqual({r["kod"] for r in b["satirlar"]}, {go.KREDI, go.KK, go.KMH, go.SABIT, go.DIGER})
        self.assertFalse(any("Tedarikçi" in ad for ad, _v in b["borc_satirlari"]))
        self.assertNotIn("plan_satirlari", b)
        # Sabit gider: 20.000 - 5.000 + 20.000 + 20.000 = 55.000; gerçek borca girmez
        sab = sat[go.SABIT]
        self.assertEqual((sab["ay1"], sab["ay2"], sab["ay3"], sab["tamami"]),
                         (D("15000.00"), D("20000.00"), D("20000.00"), D("55000.00")))
        self.assertEqual(b["planlanan_ek"]["tamami"], D("55000.00"))
        self.assertEqual(b["gercek_borc"], D("108000.00") + D("2600.00") + D("50000.00"))
        self.assertEqual(b["toplam"]["tamami"], sum((sat[k]["tamami"] for k, _ in go.TAKVIM_SATIRLARI), D("0")))
        self.assertEqual(b["toplam"]["ay1"], kr["ay1"] + kk["ay1"] + sat[go.KMH]["ay1"] + sab["ay1"]
                         + sat[go.DIGER]["ay1"])
        # Ayrı başlık: 600 + 420 + 3.000 devir; 8.000 avanslı tedarikçi toplam borcu düşürmez
        ted = oz["tedarikci_acik"]
        self.assertEqual((ted["durum"], ted["tarih"], ted["toplam"], ted["adet"]),
                         (go.HAZIR, GUN, D("4020.00"), 1))
        self.assertEqual(gp_toplam(ted["kalemler"]), ted["toplam"])
        # Mevduat 38.000 - 8.000 = 30.000; KMH -50.000 borçta; kasa 0
        self.assertEqual(oz["likit"]["likit"], D("30000.00"))
        for kaldirilan in ("beklenen", "varlik", "finansal"):
            self.assertNotIn(kaldirilan, oz)

    def test_ust_ozet_tedarikci_borcundan_etkilenmez(self):
        """Talimat örneği: diğer yük 180.000 TL; açık cari borç 70.000 → 60.000 iken üst özet 180.000 TL kalır."""
        from database.models.cari import SatisHareketi
        from database.models.finans import BankaKredisi, BankaKrediTaksit

        with get_session() as s:
            k = BankaKredisi(belge_no="KR-9", banka_karti_id=self.bk, kredi_adi="Yük", ana_para=D("180000"),
                             taksit_sayisi=1, kullandirim_tarihi=date(2026, 9, 1), ilk_taksit_tarihi=date(2026, 10, 20))
            k.taksitler = [BankaKrediTaksit(taksit_no=1, vade_tarihi=date(2026, 10, 20), anapara=D("180000"),
                                            faiz=D("0"))]
            s.add(k)
            s.add(SatisHareketi(cari_id=self.o.ted_id, belge_no="DVR-70", satis_tarihi=date(2026, 9, 1),
                                satis_tutari=D("-70000"), kalan_acik_tutar=D("-70000")))
        oz = self.ozet()
        self.assertEqual((oz["borc"]["toplam"]["ay1"], oz["tedarikci_acik"]["toplam"]),
                         (D("180000.00"), D("70000.00")))
        # Tedarikçi ödemesi borcu azaltır (borç satırı → net daha az negatif)
        self.ci(self.o.ted_id, "Ödeme", "ODM-10", borc=10000)
        go.onbellegi_temizle()
        oz = self.ozet()
        self.assertEqual((oz["borc"]["toplam"]["ay1"], oz["tedarikci_acik"]["toplam"]),
                         (D("180000.00"), D("60000.00")))

    def test_tedarikci_acik_borcu_kapsami(self):
        """Kapanmış/silinmiş/pasif katılmaz; iki yön de cari bakiye özetidir."""
        from database.models.cari import Cari, SatisHareketi

        with get_session() as s:
            kapali = Cari(cari_kodu="T010", unvan="Kapanmış Tedarikçi", cari_turu="Tedarikçi", aktif=True)
            silinen = Cari(cari_kodu="T011", unvan="Silinmiş Tedarikçi", cari_turu="Tedarikçi", aktif=True,
                           is_deleted=True)
            avans = Cari(cari_kodu="T012", unvan="Avans Tedarikçi", cari_turu="Tedarikçi", aktif=True)
            pasif = Cari(cari_kodu="EVB6126", unvan="Eski personel kartı", cari_turu="Tedarikçi", aktif=False)
            s.add_all([kapali, silinen, avans, pasif])
            s.flush()
            ids = (kapali.id, silinen.id, avans.id)
            for cid, belge in ((self.o.ted_id, "A-1"), (kapali.id, "A-2"), (silinen.id, "A-3"),
                               (pasif.id, "A-4")):
                s.add(SatisHareketi(cari_id=cid, belge_no=belge, satis_tarihi=date(2026, 9, 1),
                                    satis_tutari=D("-2500"), kalan_acik_tutar=D("-2500")))
        self.ci(ids[0], "Ödeme", "ODM-K", borc=2500)  # kapanmış: net 0
        self.ci(ids[2], "Ödeme", "ODM-A", borc=900)   # avans: net > 0 → açık borç
        self.ci(self.o.mus_id, "Satış", "MS-1", borc=4000)
        ted = self.ozet()["tedarikci_acik"]
        self.assertEqual((ted["toplam"], ted["adet"]), (D("2500.00"), 1))
        self.assertEqual([k["cari_id"] for k in ted["kalemler"]], [self.o.ted_id])
        self.assertEqual(ted["acik_alacak"]["toplam"], D("2500.00"))
        self.assertEqual(ted["acik_borc"]["toplam"], D("900.00"))
        self.assertEqual([k["cari_id"] for k in ted["acik_borc"]["kalemler"]], [ids[2]])
        for yon in ("acik_alacak", "acik_borc"):
            kalem = ted[yon]["kalemler"][0]
            self.assertEqual(kalem["fis_tur"], "cari_bakiye")
            self.assertEqual(kalem["cari_kodu"], kalem["belge_no"])
            self.assertIsNone(kalem.get("kapanan_tutar"))
        self.assertIsNone(ted["acik_borc"]["fis_kalemler"][0]["acik_kalan_tutar"])

    def test_odeme_sozleri_giris_ozetine_katilmaz(self):
        from database.models.cari import SatisHareketi
        from database.odeme_sozu_service import OdemeSozuService

        with get_session() as s:
            s.add(SatisHareketi(cari_id=self.o.ted_id, belge_no="DVR-9", satis_tarihi=date(2026, 1, 1),
                                satis_tutari=D("-3000"), kalan_acik_tutar=D("-3000")))
        OdemeSozuService.olustur({"yon": "VERILEN", "cari_id": self.o.ted_id, "soz_tarihi": GUN,
                                  "vade_tarihi": date(2026, 11, 20), "tutar": "2000", "yontem": "Nakit"},
                                 [("DVR-9", "2000")])
        OdemeSozuService.olustur({"yon": "ALINAN", "cari_id": self.o.mus_id, "soz_tarihi": date(2026, 10, 2),
                                  "vade_tarihi": GUN, "tutar": "700", "yontem": "Nakit"})
        oz = self.ozet()
        self.assertEqual(oz["borc"]["toplam"]["tamami"], D("0.00"))
        self.assertEqual(oz["tedarikci_acik"]["toplam"], D("3000.00"))
        self.assertNotIn("Müşteri ödeme sözü", [r["tur"] for r in oz["tahsilat"]["turler"]])
        self.assertNotIn("sozler", oz["tahsilat"])
        self.assertEqual(len(OdemeSozuService.liste()), 2, "Söz kayıtları silinmemeli")

    def test_mutabakat_banka_ve_kmh_toplamina_girmez(self):
        from database.models.finans import FinansHesabi

        with get_session() as s:
            h = FinansHesabi(
                hesap_adi="PayTR kaynak eşleştirmesi bekleyen",
                hesap_turu="MUTABAKAT",
                alt_hesap_turu="MUTABAKAT",
                acilis_bakiyesi=D("0"),
                aktif=True,
            )
            s.add(h)
            s.flush()
            hid = h.id
        self.fh(self.h_mevduat, "BANKA GİRİŞ", "18884.91", "YKB-1", tarih=date(2026, 9, 9))
        self.fh(hid, "MUTABAKAT ÇIKIŞ", "18884.91", "YKB-1", tarih=date(2026, 9, 9))
        oz = self.ozet()
        self.assertEqual(oz["likit"]["likit"], D("18884.91"))
        self.assertEqual(
            [k["belge_no"] for k in oz["likit"]["kalemler"]],
            ["MEVDUAT"],
        )
        borc = dict(oz["borc"]["borc_satirlari"])
        self.assertEqual(borc["KMH kullanılan tutar"], D("0.00"))
        self.assertEqual(borc["Diğer banka borçları"], D("0.00"))
        self.assertFalse(any(k.get("hesap_id") == hid for k in oz["borc"]["kalemler"]))
        m = oz["mutabakat"]
        self.assertEqual(m["toplam"], D("18884.91"))
        self.assertEqual(m["kalemler"][0]["belge_no"], "PayTR kaynak eşleştirmesi bekleyen")
        self.assertEqual(m["kalemler"][0]["bakiye"], D("-18884.91"))
        self.assertEqual(m["kalemler"][0]["hesap_id"], hid)
        self.assertTrue(m["kalemler"][0]["gercek_borc"] is False)

    def test_gecmis_tarih_guncel_kaynaklari_katmaz(self):
        self._borc_verisi()
        oz = self.ozet(date(2026, 10, 1))
        b = oz["borc"]
        # Kredi + kart + sabit T asof hesaplanır; verilen çek asof yok → kısmi EKSIK
        self.assertEqual(b["durum"], go.EKSIK)
        self.assertIn("Diğer kayıtlı ödemeler", b["eksik"])
        self.assertIsNone(b["gercek_borc"])
        sat = {r["kod"]: r for r in b["satirlar"]}
        self.assertEqual(sat[go.KREDI]["durum"], go.HAZIR)
        self.assertEqual(sat[go.KK]["durum"], go.HAZIR)
        # 1 Ekim: Ekim vadeli faiz 2000 ay1'de; kart ekstre son ödeme 25.10 ay1'de
        self.assertEqual(sat[go.KREDI]["ay1"], D("2000.00"))
        self.assertGreater(sat[go.KK]["ay1"], D("0"))
        # Kasa / banka D itibarıyla: 9 Ekim gider fişi henüz yok
        self.assertEqual(oz["likit"]["likit"], D("35000.00"))
        # Tedarikçi açık borcu rapor tarihinden bağımsız, bugünün bakiyesi
        ted = oz["tedarikci_acik"]
        self.assertEqual((ted["tarih"], ted["toplam"]), (GUN, D("4020.00")))
        with self.assertRaises(ValueError):
            go.hesapla(date(2026, 10, 11), bugun=GUN)

    def test_gecmis_tarih_ay_ici_ileri_vade_kredi_ay1de(self):
        """T ay ortasında; aynı ayın T sonrası vadeli açık taksiti aylık toplama girer."""
        from database.models.finans import BankaKredisi, BankaKrediTaksit

        with get_session() as s:
            k = BankaKredisi(
                belge_no="KR-AYICI",
                banka_karti_id=self.bk,
                kredi_adi="Ay içi",
                ana_para=D("28010.56"),
                taksit_sayisi=1,
                kullandirim_tarihi=date(2026, 9, 1),
                ilk_taksit_tarihi=date(2026, 10, 11),
                durum="KULLANDIRILDI",
            )
            k.taksitler = [
                BankaKrediTaksit(
                    taksit_no=1,
                    vade_tarihi=date(2026, 10, 11),
                    anapara=D("16638.88"),
                    faiz=D("11371.68"),
                    durum="BEKLIYOR",
                )
            ]
            s.add(k)
        oz = self.ozet(date(2026, 10, 8))
        sat = {r["kod"]: r for r in oz["borc"]["satirlar"]}
        self.assertEqual(sat[go.KREDI]["ay1"], D("28010.56"))
        self.assertIn(
            oz["borc"]["durum"],
            (go.HAZIR, go.EKSIK, go.TARIHSEL_YOK),
        )

    def test_yetkisiz_kullanici_tutar_gormez(self):
        oturum.set_user(user_id=2, kullanici_adi="satis", ad_soyad="Satış", role_kod="SATIS", role_ad="Satış",
                        permissions={"satis_goruntuleme"})
        oz = self.ozet()
        for bolum in ("tahsilat", "odeme", "alis", "borc", "likit", "mutabakat", "tedarikci_acik"):
            self.assertEqual(oz[bolum]["durum"], go.YETKISIZ)
            self.assertNotIn("toplam", oz[bolum])
            self.assertNotIn("kalemler", oz[bolum])
        self.assertIn(oz["satis"]["durum"], (go.HAZIR, go.BOS))

    def test_onbellek_ve_yazma_sonrasi_yenileme(self):
        ilk = go.ozet(GUN, bugun=GUN)
        self.assertFalse(ilk.get("onbellek"))
        self.assertTrue(go.ozet(GUN, bugun=GUN).get("onbellek"))
        self.fh(self.h_kasa, "KASA GİRİŞ", 100, "KG-9")
        son = go.ozet(GUN, bugun=GUN)
        self.assertFalse(son.get("onbellek"))
        self.assertEqual(son["likit"]["likit"], D("100.00"))

    def test_alis_net_ve_hizmet_haric(self):
        from database.alis_faturasi_service import AlisFaturasiService
        from database.models.hizmet_faturasi import HizmetFaturasi

        fatura = self.o.alis(1, 500, GUN)
        AlisFaturasiService.onayla(fatura.id)
        self.o.alis(1, 100, GUN)
        with get_session() as s:
            s.add(HizmetFaturasi(
                fatura_no="HAG-TEST-1", fatura_turu="GIDER", fatura_tarihi=GUN, vade_gunu=0,
                vade_tarihi=GUN, cari_id=self.o.ted_id, durum="AÇIK", tl_genel_toplam=D("999.00"),
                tl_matrah=D("832.50"), tl_kdv=D("166.50"),
            ))
        oz = self.ozet()["alis"]
        b = oz["satirlar"]["bugun"]
        self.assertEqual(b["belge_adedi"], 1)
        self.assertEqual(b["satis_tutari"], D("600.00"))
        self.assertEqual(b["net"], D("600.00"))
        self.assertEqual(b["iade_tutari"], D("0.00"))
        from database.models.alis_iade_faturasi import AlisIadeFaturasi
        from database.models.cari import CariIslem

        with get_session() as s:
            s.add(AlisIadeFaturasi(
                iade_no="AIAD-T1", iade_tarihi=GUN, cari_id=self.o.ted_id, durum="AÇIK",
                tl_genel_toplam=D("50.00"), tl_matrah=D("50.00"), tl_kdv=D("0.00"),
            ))
            s.add(CariIslem(
                cari_id=self.o.ted_id, tarih=GUN, islem_turu="Alış İadesi", belge_no="AIAD-T1",
                borc=D("50.00"), alacak=D("0"),
            ))
        b = self.ozet()["alis"]["satirlar"]["bugun"]
        self.assertEqual((b["iade_adedi"], b["iade_tutari"], b["net"]), (1, D("50.00"), D("550.00")))
        self.assertEqual(b["kdv_haric_net"], D("500.00"))
        self.assertEqual(b["net_kdv"], D("100.00"))
        self.assertNotIn("999", str(b["net"]))
        notlar = " ".join(oz["notlar"])
        self.assertIn("hizmet alış", notlar.casefold())

    def test_ayni_belge_no_baska_cari_alis_toplamini_sisirmez(self):
        from database.alis_faturasi_service import AlisFaturasiService
        from database.models.cari import SatisHareketi

        fatura = self.o.alis(1, 500, GUN)
        AlisFaturasiService.onayla(fatura.id)
        with get_session() as s:
            no = s.get(type(fatura), fatura.id).fatura_no
            s.add(SatisHareketi(
                cari_id=self.o.mus_id, belge_no=no, satis_tarihi=GUN,
                satis_tutari=D("-99373.73"), kalan_acik_tutar=D("-99373.73"),
            ))
        b = self.ozet()["alis"]["satirlar"]["bugun"]
        self.assertEqual(b["net"], D("600.00"))
        self.assertEqual(b["belge_adedi"], 1)

    def test_kart_hesabi_odemesi_toplama_bir_kez_girer(self):
        from database.models.finans import FinansHesabi

        with get_session() as s:
            s.add(FinansHesabi(
                hesap_adi="Vakıfbank World Şahsi Kredi Kartı", hesap_turu="KREDİ KARTI",
                alt_hesap_turu="KREDI_KARTI", banka_karti_id=self.bk,
            ))
        self.ci(
            self.o.ted_id, "Ödeme", "KKO-2026-0043", borc=7370,
            hesap_adi="Vakıfbank World Şahsi Kredi Kartı",
        )
        self.ci(self.o.ted_id, "Ödeme", "ODM-BELIRSIZ", borc=100, hesap_adi="BELIRSIZ KAYNAK XYZ")
        od = self.ozet()["odeme"]
        tur = {r["tur"]: r["bugun"] for r in od["turler"]}
        self.assertEqual(tur[go.ODEME_KART], {"adet": 1, "tutar": D("7370.00")})
        self.assertEqual(tur[go.BELIRSIZ], {"adet": 1, "tutar": D("100.00")})
        self.assertEqual(od["toplam"]["bugun"]["tutar"], D("7470.00"))
        self.assertEqual(od["toplam"]["bugun"]["adet"], 2)
        uyari = " ".join(od["uyarilar"])
        self.assertIn("bir kez", uyari)
        self.assertNotIn("katılmadı", uyari)

    def test_odeme_tek_belge_taksit_ekstre_ve_iade_disi(self):
        from database.models.finans import CariVirmanMakbuzu

        ted, mus = self.o.ted_id, self.o.mus_id
        self.ci(ted, "Ödeme", "ODM-T", borc=1000, hesap_adi="ANA KASA")
        self.fh(self.h_kasa, "ÖDEME MAKBUZU", 400, "ODM-T")
        self.fh(self.h_mevduat, "GÖNDERİLEN HAVALE", 600, "ODM-T")
        self.ci(mus, "Ödeme", "ODM-MUS", borc=500)
        self.fh(self.h_kasa, "ÖDEME MAKBUZU", 500, "ODM-MUS")
        self.fh(self.h_mevduat, "KK EKSTRE ÖDEME", 87670, "KKE-2026-0014")
        self.ci(ted, "Ödeme", "KKO-1", borc=300, hesap_adi="KART")
        self.fh(self.h_mevduat, "KK ÖDEME", 100, "KKO-1-T1")
        self.fh(self.h_mevduat, "KK ÖDEME", 100, "KKO-1-T2")
        self.fh(self.h_mevduat, "KK ÖDEME", 100, "KKO-1-T3")
        self.ci(ted, "Gider", "GDF-1", alacak=300)
        self.ci(ted, "Cari Virman", "CV-1", borc=200)
        with get_session() as s:
            s.add(CariVirmanMakbuzu(
                belge_no="CVM-1", tahsilat_belge_no="CVT-1", odeme_belge_no="CVO-1",
                tarih=GUN, tutar=D("4000"), musteri_id=mus, tedarikci_id=ted,
            ))
        od = self.ozet()["odeme"]
        turler = {r["tur"]: r["bugun"] for r in od["turler"]}
        self.assertEqual(turler[go.ODEME_NAKIT], {"adet": 1, "tutar": D("400.00")})
        self.assertEqual(turler[go.ODEME_HAVALE], {"adet": 1, "tutar": D("600.00")})
        self.assertEqual(turler[go.ODEME_KART], {"adet": 1, "tutar": D("300.00")})
        self.assertEqual(turler[go.VIRMAN]["tutar"], D("200.00"))
        self.assertEqual(turler[go.MUS_TED], {"adet": 1, "tutar": D("4000.00")})
        # 1000 + 300 + müşteriden tedarikçiye 4000; virman, ekstre, taksit dilimi ve müşteri iadesi yok
        self.assertEqual((od["toplam"]["bugun"]["adet"], od["toplam"]["bugun"]["tutar"]), (3, D("5300.00")))
        self.assertGreater(od["toplam"]["bugun"]["tutar"], D("1000"))
        self.assertIsNone(od["toplam"]["bugun"]["oran"])
        self.assertIn("Net alış", od["toplam"]["bugun"]["oran_mesaj"])
        belgeler = {x["belge_no"] for x in od["gercek_toplam"]}
        self.assertNotIn("KKE-2026-0014", belgeler)
        self.assertNotIn("ODM-MUS", belgeler)
        self.assertNotIn("KKO-1-T1", belgeler)
        self.assertNotIn("GDF-1", belgeler)


if __name__ == "__main__":
    unittest.main()
