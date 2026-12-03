"""POS hesabının banka virman fişinde seçilmesi ve tek belgede aktarılması."""

from __future__ import annotations

import importlib
import pkgutil
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.database import Base, _aktif_engine_bagla, company_db, finans_hesap_schemasini_guncelle, get_session
from database.finans_service import FinansService
from database.models.cari import CariIslem
from database.models.donem import Donem
from database.models.finans import BankaKarti, FinansHareketi, FinansHesabi, PosValorKaydi
from database.models.firma import Firma
from database.models.sube import Sube
from database.session_manager import oturum


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class PosBankaVirmanTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "pos_virman.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        import database.models as modeller

        for bilgi in pkgutil.iter_modules(modeller.__path__):
            importlib.import_module(f"database.models.{bilgi.name}")
        Base.metadata.create_all(eng)
        finans_hesap_schemasini_guncelle(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="PV", unvan="PV Test", aktif=True)
            s.add(firma)
            s.flush()
            s.add(Sube(firma_id=firma.id, sube_kodu="MERKEZ", sube_adi="Merkez", merkez=True, aktif=True))
            s.add(
                Donem(
                    firma_id=firma.id,
                    donem_adi="2026",
                    baslangic_tarihi=date(2000, 1, 1),
                    bitis_tarihi=date(2099, 12, 31),
                    aktif=True,
                    kapali=False,
                    varsayilan=True,
                )
            )
            yk = BankaKarti(banka_adi="Yapı Kredi", aktif=True)
            diger = BankaKarti(banka_adi="Enpara", aktif=True)
            s.add_all([yk, diger])
            s.flush()
            self.yk_id = yk.id
            pos = FinansHesabi(
                hesap_adi="Yapı Kredi POS",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=yk.id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("110.00"),
            )
            pos0 = FinansHesabi(
                hesap_adi="Yapı Kredi POS Boş",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=yk.id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("5.00"),
            )
            mev = FinansHesabi(
                hesap_adi="Yapı Kredi Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=yk.id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("0"),
            )
            kk = FinansHesabi(
                hesap_adi="Yapı Kredi Kart",
                hesap_turu="BANKA",
                alt_hesap_turu="KREDI_KARTI",
                banka_karti_id=yk.id,
                aktif=True,
                para_birimi="TRY",
            )
            kapali = FinansHesabi(
                hesap_adi="Yapı Kredi POS Kapalı",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=yk.id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("40.00"),
            )
            diger_pos = FinansHesabi(
                hesap_adi="Enpara POS",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=diger.id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("0"),
            )
            diger_mev = FinansHesabi(
                hesap_adi="Enpara Mevduat",
                hesap_turu="BANKA",
                alt_hesap_turu="MEVDUAT_KMH",
                banka_karti_id=diger.id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("20"),
            )
            paytr = FinansHesabi(
                hesap_adi="PayTR",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=yk.id,
                banka_adi="Yapı Kredi",
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("25.00"),
            )
            paytr_pasif = FinansHesabi(
                hesap_adi="PayTR Pasif Kabuk",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=yk.id,
                aktif=False,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("0"),
            )
            s.add_all([pos, pos0, mev, kk, kapali, diger_pos, diger_mev, paytr, paytr_pasif])
            s.flush()
            self.pos_id = pos.id
            self.pos0_id = pos0.id
            self.mev_id = mev.id
            self.kk_id = kk.id
            self.kapali_id = kapali.id
            self.diger_pos_id = diger_pos.id
            self.diger_mev_id = diger_mev.id
            self.paytr_id = paytr.id
            self.paytr_pasif_id = paytr_pasif.id
            s.add(
                PosValorKaydi(
                    banka_karti_id=yk.id,
                    pos_hesap_id=pos.id,
                    kmh_hesap_id=mev.id,
                    belge_no="POS-60",
                    tahsilat_tarihi=date(2026, 11, 1),
                    valor_tarihi=date(2026, 11, 2),
                    valor_saati="",
                    kart_tipi="KREDI_KARTI",
                    taksit_sayisi=1,
                    brut_tutar=Decimal("70.00"),
                    komisyon_orani=Decimal("14.2857"),
                    komisyon_tutari=Decimal("10.00"),
                    net_tutar=Decimal("60.00"),
                    durum="BEKLIYOR",
                )
            )
            s.add(
                PosValorKaydi(
                    banka_karti_id=yk.id,
                    pos_hesap_id=pos.id,
                    kmh_hesap_id=mev.id,
                    belge_no="POS-50",
                    tahsilat_tarihi=date(2026, 11, 3),
                    valor_tarihi=date(2026, 11, 4),
                    valor_saati="",
                    kart_tipi="KREDI_KARTI",
                    taksit_sayisi=1,
                    brut_tutar=Decimal("55.00"),
                    komisyon_orani=Decimal("9.0909"),
                    komisyon_tutari=Decimal("5.00"),
                    net_tutar=Decimal("50.00"),
                    durum="BEKLIYOR",
                )
            )
            s.add(
                PosValorKaydi(
                    banka_karti_id=yk.id,
                    pos_hesap_id=kapali.id,
                    kmh_hesap_id=mev.id,
                    belge_no="POS-AKTARILDI",
                    tahsilat_tarihi=date(2026, 10, 1),
                    valor_tarihi=date(2026, 10, 2),
                    valor_saati="",
                    kart_tipi="KREDI_KARTI",
                    taksit_sayisi=1,
                    brut_tutar=Decimal("40.00"),
                    komisyon_orani=Decimal("0"),
                    komisyon_tutari=Decimal("0"),
                    net_tutar=Decimal("40.00"),
                    durum="AKTARILDI",
                    gercek_yatis_tutari=Decimal("40.00"),
                    gercek_yatis_tarihi=date(2026, 10, 3),
                    aktarim_belge_no="PVA-2026-0001",
                    aktarim_yontemi="MANUEL",
                )
            )
            s.add(
                PosValorKaydi(
                    banka_karti_id=yk.id,
                    pos_hesap_id=paytr.id,
                    kmh_hesap_id=mev.id,
                    belge_no="PAYTR-25",
                    tahsilat_tarihi=date(2026, 11, 5),
                    valor_tarihi=date(2026, 11, 6),
                    valor_saati="",
                    kart_tipi="KREDI_KARTI",
                    taksit_sayisi=1,
                    brut_tutar=Decimal("29.00"),
                    komisyon_orani=Decimal("13.7931"),
                    komisyon_tutari=Decimal("4.00"),
                    net_tutar=Decimal("25.00"),
                    durum="BEKLIYOR",
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=diger_mev.id,
                    tarih=date(2026, 11, 15),
                    hareket_turu="BANKA VİRMAN ÇIKIŞ",
                    belge_no="BVR-ESKI",
                    tutar=Decimal("20.00"),
                    aciklama="eski virman",
                )
            )
            s.add(
                FinansHareketi(
                    hesap_id=mev.id,
                    tarih=date(2026, 11, 15),
                    hareket_turu="BANKA VİRMAN GİRİŞ",
                    belge_no="BVR-ESKI",
                    tutar=Decimal("20.00"),
                    aciklama="eski virman",
                )
            )
            s.commit()
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 1
        company_db._db_path = self.db_path
        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="t",
            ad_soyad="t",
            role_kod="YONETICI",
            role_ad="Y",
            permissions={"finans_duzenleme", "finans_goruntuleme", "goruntuleme", "kaydet"},
            sifre_degistirmeli=False,
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="PV",
            firma_unvan="PV Test",
            firma_uid="pv",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)
        self.tarih = date(2026, 12, 1)

    def tearDown(self):
        try:
            company_db.close()
        except Exception:
            pass
        oturum.clear()
        try:
            self._tmpdir.cleanup()
        except Exception:
            pass

    def test_pos_listede_ayni_banka_kalir_yalniz_secili_hesap_elenir(self):
        liste = FinansService.banka_transfer_hesaplari(banka_karti_id=self.yk_id)
        idler = {int(h.id) for h in liste}
        self.assertIn(self.pos_id, idler)
        self.assertIn(self.pos0_id, idler)
        self.assertIn(self.mev_id, idler)
        self.assertNotIn(self.kk_id, idler)
        self.assertNotIn(self.diger_pos_id, idler)
        haric = FinansService.banka_transfer_hesaplari(
            banka_karti_id=self.yk_id, haric_hesap_id=self.mev_id
        )
        haric_idler = {int(h.id) for h in haric}
        self.assertNotIn(self.mev_id, haric_idler)
        self.assertIn(self.pos_id, haric_idler)
        tum = FinansService.banka_transfer_hesaplari()
        tum_idler = {int(h.id) for h in tum}
        self.assertIn(self.diger_pos_id, tum_idler)
        self.assertIn(self.pos_id, tum_idler)
        pos = next(h for h in liste if int(h.id) == self.pos_id)
        etiket = FinansService.transfer_hesap_etiketi(pos)
        self.assertIn("Yapı Kredi", etiket)
        self.assertIn("Yapı Kredi POS", etiket)
        self.assertIn("POS", etiket)
        self.assertIn("TRY", etiket)
        bos = next(h for h in liste if int(h.id) == self.pos0_id)
        self.assertIn("0", FinansService.transfer_hesap_etiketi(bos))
        self.assertIn(self.paytr_id, idler)
        self.assertNotIn(self.paytr_pasif_id, idler)
        paytr = next(h for h in haric if int(h.id) == self.paytr_id)
        self.assertIn("PayTR", FinansService.transfer_hesap_etiketi(paytr))

    def test_paytr_pos_mevduata_tek_belge_komisyonu_yeniden_kesmez(self):
        belge = FinansService.banka_hesaplari_arasi_virman(
            self.paytr_id, self.mev_id, self.tarih, "25", belge_turu="VIRMAN"
        )
        self.assertTrue(belge.startswith("BVR-"))
        with get_session() as s:
            hareket = list(s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == belge)).all())
            self.assertEqual(
                {h.hareket_turu for h in hareket},
                {"BANKA VİRMAN ÇIKIŞ", "BANKA VİRMAN GİRİŞ"},
            )
            cikis = next(h for h in hareket if h.hareket_turu == "BANKA VİRMAN ÇIKIŞ")
            giris = next(h for h in hareket if h.hareket_turu == "BANKA VİRMAN GİRİŞ")
            self.assertEqual(int(cikis.hesap_id), self.paytr_id)
            self.assertEqual(int(giris.hesap_id), self.mev_id)
            self.assertEqual(Decimal(str(cikis.tutar)), Decimal("25.00"))
            self.assertEqual(Decimal(str(giris.tutar)), Decimal("25.00"))
            kayit = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == "PAYTR-25"))
            self.assertEqual(kayit.durum, "AKTARILDI")
            self.assertEqual(kayit.aktarim_belge_no, belge)
            self.assertEqual(Decimal(str(kayit.komisyon_tutari)), Decimal("4.00"))
            self.assertEqual(
                int(s.scalar(select(func.count()).select_from(CariIslem).where(CariIslem.belge_no == belge)) or 0),
                0,
            )
            self.assertEqual(
                int(
                    s.scalar(
                        select(func.count())
                        .select_from(FinansHareketi)
                        .where(FinansHareketi.belge_no == belge, FinansHareketi.hareket_turu == "POS KOMİSYON")
                    )
                    or 0
                ),
                0,
            )

    def test_yalniz_iptal_valor_defter_virmanini_engellemez(self):
        with get_session() as s:
            hesap = FinansHesabi(
                hesap_adi="PayTR İptal",
                hesap_turu="BANKA",
                alt_hesap_turu="POS",
                banka_karti_id=self.yk_id,
                aktif=True,
                para_birimi="TRY",
                acilis_bakiyesi=Decimal("30.00"),
            )
            s.add(hesap)
            s.flush()
            s.add(
                PosValorKaydi(
                    banka_karti_id=self.yk_id,
                    pos_hesap_id=hesap.id,
                    kmh_hesap_id=self.mev_id,
                    belge_no="PAYTR-IPTAL",
                    tahsilat_tarihi=date(2026, 10, 1),
                    valor_tarihi=date(2026, 10, 2),
                    valor_saati="",
                    kart_tipi="KREDI_KARTI",
                    taksit_sayisi=1,
                    brut_tutar=Decimal("500.00"),
                    komisyon_orani=Decimal("0"),
                    komisyon_tutari=Decimal("0"),
                    net_tutar=Decimal("500.00"),
                    durum="IPTAL",
                )
            )
            iptal_id = int(hesap.id)
            s.commit()
        belge = FinansService.banka_hesaplari_arasi_virman(
            iptal_id, self.mev_id, self.tarih, "10", belge_turu="VIRMAN"
        )
        with get_session() as s:
            kayit = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == "PAYTR-IPTAL"))
            self.assertEqual(kayit.durum, "IPTAL")
            self.assertFalse((kayit.aktarim_belge_no or "").strip())
            hareket = list(s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == belge)).all())
            self.assertEqual(
                {h.hareket_turu for h in hareket},
                {"BANKA VİRMAN ÇIKIŞ", "BANKA VİRMAN GİRİŞ"},
            )

    def test_pos_mevduata_tek_belge_bekleyeni_dusurur_ikinci_kez_yazmaz(self):
        belge = FinansService.banka_hesaplari_arasi_virman(
            self.pos_id, self.mev_id, self.tarih, "80", belge_turu="VIRMAN"
        )
        with get_session() as s:
            hareket = list(s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == belge)).all())
            self.assertEqual(
                {h.hareket_turu for h in hareket},
                {"BANKA VİRMAN ÇIKIŞ", "BANKA VİRMAN GİRİŞ"},
            )
            cikis = next(h for h in hareket if h.hareket_turu == "BANKA VİRMAN ÇIKIŞ")
            giris = next(h for h in hareket if h.hareket_turu == "BANKA VİRMAN GİRİŞ")
            self.assertEqual(int(cikis.hesap_id), self.pos_id)
            self.assertEqual(int(giris.hesap_id), self.mev_id)
            self.assertEqual(Decimal(str(cikis.tutar)), Decimal("80.00"))
            self.assertEqual(Decimal(str(giris.tutar)), Decimal("80.00"))
            ilk = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == "POS-60"))
            ikinci = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == "POS-50"))
            self.assertEqual(ilk.durum, "AKTARILDI")
            self.assertEqual(Decimal(str(ilk.gercek_yatis_tutari)), Decimal("60.00"))
            self.assertEqual(ilk.aktarim_belge_no, belge)
            self.assertEqual(Decimal(str(ilk.komisyon_tutari)), Decimal("10.00"))
            self.assertEqual(ikinci.durum, "KISMEN")
            self.assertEqual(Decimal(str(ikinci.gercek_yatis_tutari)), Decimal("20.00"))
            self.assertEqual(ikinci.aktarim_belge_no, belge)
            cari = s.scalar(select(func.count()).select_from(CariIslem).where(CariIslem.belge_no == belge))
            self.assertEqual(int(cari or 0), 0)
            komisyon = s.scalar(
                select(func.count())
                .select_from(FinansHareketi)
                .where(FinansHareketi.belge_no == belge, FinansHareketi.hareket_turu == "POS KOMİSYON")
            )
            self.assertEqual(int(komisyon or 0), 0)
            eski = s.scalar(select(FinansHareketi).where(FinansHareketi.belge_no == "BVR-ESKI", FinansHareketi.hareket_turu == "BANKA VİRMAN ÇIKIŞ"))
            self.assertEqual(Decimal(str(eski.tutar)), Decimal("20.00"))
        with self.assertRaises(ValueError):
            FinansService.banka_hesaplari_arasi_virman(
                self.pos_id, self.mev_id, self.tarih, "40", belge_turu="VIRMAN"
            )
        with self.assertRaises(ValueError):
            FinansService.banka_hesaplari_arasi_virman(
                self.kapali_id, self.mev_id, self.tarih, "10", belge_turu="VIRMAN"
            )
        with get_session() as s:
            kapali = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == "POS-AKTARILDI"))
            self.assertEqual(kapali.aktarim_belge_no, "PVA-2026-0001")
            self.assertEqual(Decimal(str(kapali.gercek_yatis_tutari)), Decimal("40.00"))

    def test_duzenleme_ve_silme_iki_hesabi_birlikte_geri_alir(self):
        belge = FinansService.banka_hesaplari_arasi_virman(
            self.pos_id, self.mev_id, self.tarih, "80", belge_turu="VIRMAN"
        )
        ayni = FinansService.banka_hesaplari_arasi_virman(
            self.pos_id, self.mev_id, self.tarih, "40", belge_turu="VIRMAN", belge_no=belge
        )
        self.assertEqual(ayni, belge)
        with get_session() as s:
            hareket = list(s.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == belge)).all())
            self.assertEqual(len(hareket), 2)
            self.assertTrue(all(Decimal(str(h.tutar)) == Decimal("40.00") for h in hareket))
            ilk = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == "POS-60"))
            ikinci = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == "POS-50"))
            self.assertEqual(ilk.durum, "KISMEN")
            self.assertEqual(Decimal(str(ilk.gercek_yatis_tutari)), Decimal("40.00"))
            self.assertEqual(ikinci.durum, "BEKLIYOR")
            self.assertEqual(Decimal(str(ikinci.gercek_yatis_tutari or 0)), Decimal("0"))
        FinansService.banka_islem_fis_sil(belge)
        with get_session() as s:
            kalan = s.scalar(select(func.count()).select_from(FinansHareketi).where(FinansHareketi.belge_no == belge))
            self.assertEqual(int(kalan or 0), 0)
            ilk = s.scalar(select(PosValorKaydi).where(PosValorKaydi.belge_no == "POS-60"))
            self.assertEqual(ilk.durum, "BEKLIYOR")
            self.assertFalse((ilk.aktarim_belge_no or "").strip())
            self.assertEqual(FinansService.pos_aktarim_kalan_net(ilk), Decimal("60.00"))

    def test_pos_hedef_ve_masraf_yeni_tahsilat_veya_komisyon_yazmaz(self):
        with self.assertRaises(ValueError):
            FinansService.banka_hesaplari_arasi_virman(
                self.mev_id, self.pos_id, self.tarih, "10", belge_turu="VIRMAN"
            )
        with self.assertRaises(ValueError):
            FinansService.banka_hesaplari_arasi_virman(
                self.pos_id,
                self.mev_id,
                self.tarih,
                "10",
                belge_turu="VIRMAN",
                masraf_tutar="1",
            )
        belge = FinansService.banka_hesaplari_arasi_virman(
            self.pos0_id, self.diger_mev_id, self.tarih, "1", belge_turu="VIRMAN"
        )
        self.assertTrue(belge.startswith("BVR-"))
        with get_session() as s:
            self.assertEqual(
                int(s.scalar(select(func.count()).select_from(PosValorKaydi).where(PosValorKaydi.pos_hesap_id == self.pos0_id)) or 0),
                0,
            )


if __name__ == "__main__":
    unittest.main()
