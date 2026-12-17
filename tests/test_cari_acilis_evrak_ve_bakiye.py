"""Açılış hedefi, evrak iptali ve fatura içi tahsilatın tek sayılması."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from database.cari_dekont_service import CariDekontService
from database.cari_service import CariService
from database.database import Base, _aktif_engine_bagla, company_db, get_session
from database.giris_ozet_service import _Baglam, cari_bakiyeleri
from database.models.cari import Cari, CariIslem, CariKapatma, SatisHareketi
from database.models.donem import Donem
from database.models.firma import Firma
from database.session_manager import oturum

GUN = date(2026, 12, 5)


def _pragma(dbapi_connection, _connection_record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class AcilisVeBakiyeTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "acilis.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        import database.models.alis_faturasi  # noqa: F401
        import database.models.alis_iade_faturasi  # noqa: F401
        import database.models.alis_irsaliyesi  # noqa: F401
        import database.models.alis_masraf  # noqa: F401
        import database.models.alis_siparisi  # noqa: F401
        import database.models.cari  # noqa: F401
        import database.models.donem  # noqa: F401
        import database.models.finans  # noqa: F401
        import database.models.firma  # noqa: F401
        import database.models.kart_turu  # noqa: F401
        import database.models.satis_faturasi  # noqa: F401
        import database.models.satis_iade_faturasi  # noqa: F401
        import database.models.satis_irsaliyesi  # noqa: F401
        import database.models.satis_siparisi  # noqa: F401
        import database.models.stok  # noqa: F401
        import database.models.sube  # noqa: F401

        Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="TST", unvan="Test", aktif=True)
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
            musteri = Cari(cari_kodu="M100", unvan="Musteri", cari_turu="Müşteri", aktif=True)
            personel = Cari(cari_kodu="P100", unvan="Personel", cari_turu="Personel", aktif=True)
            tedarikci = Cari(cari_kodu="T100", unvan="Selectron", cari_turu="Tedarikçi", aktif=True)
            s.add_all([musteri, personel, tedarikci])
            s.commit()
            self.musteri = int(musteri.id)
            self.personel = int(personel.id)
            self.tedarikci = int(tedarikci.id)
            d = s.scalar(select(Donem).limit(1))
            self.donem_id = int(d.id)
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 1
        company_db._db_path = self.db_path
        oturum.clear()
        oturum.set_user(
            user_id=1,
            kullanici_adi="admin",
            ad_soyad="Admin",
            role_kod="YONETICI",
            role_ad="Yönetici",
            permissions=set(),
        )
        oturum.set_company(
            company_id=1,
            firma_kodu="TST",
            firma_unvan="Test",
            firma_uid="tst",
            db_path=str(self.db_path),
        )
        oturum.set_period(self.donem_id, "2026")

    def tearDown(self):
        eng = company_db._engine
        if eng is not None:
            eng.dispose()
        self._tmpdir.cleanup()

    def _net(self, cari_id: int) -> Decimal:
        return CariDekontService.acilis_net_ozet(cari_id)["net"]

    def _say(self, cari_id: int) -> int:
        with get_session() as s:
            return int(
                s.scalar(
                    select(func.count(CariIslem.id)).where(CariIslem.cari_id == cari_id)
                )
                or 0
            )

    def test_hedef_sifir_ve_tekrar_yok(self):
        CariService.acilis_fisi_ekle(
            self.musteri, date(2026, 8, 31), borc=Decimal("240515.10"), alacak=0, belge_no="EVB-AK-1"
        )
        ilk = CariDekontService.acilis_hedef_uygula(
            self.musteri, hedef_tutar=0, yon="B", tarih=GUN, aciklama="Sıfırla"
        )
        self.assertTrue(ilk["yazildi"])
        self.assertEqual(ilk["plan"]["fark_tutar"], Decimal("240515.10"))
        self.assertEqual(ilk["plan"]["fark_yon"], "A")
        self.assertEqual(self._net(self.musteri), Decimal("0.00"))
        ikinci = CariDekontService.acilis_hedef_uygula(
            self.musteri, hedef_tutar=0, yon="", tarih=GUN
        )
        self.assertFalse(ikinci["yazildi"])
        self.assertEqual(self._say(self.musteri), 2)

    def test_karsi_yone_gecis_cift_fark(self):
        CariService.acilis_fisi_ekle(
            self.musteri, date(2026, 8, 31), borc=Decimal("240515.10"), alacak=0, belge_no="EVB-AK-2"
        )
        sonuc = CariDekontService.acilis_hedef_uygula(
            self.musteri, hedef_tutar=Decimal("240515.10"), yon="A", tarih=GUN
        )
        self.assertEqual(sonuc["plan"]["fark_tutar"], Decimal("481030.20"))
        self.assertEqual(sonuc["plan"]["fark_yon"], "A")

    def test_alacaktan_sifir_borc_farki(self):
        CariService.acilis_fisi_ekle(
            self.personel, date(2026, 8, 31), borc=0, alacak=Decimal("240515.10"), belge_no="CAB-P-1"
        )
        sonuc = CariDekontService.acilis_hedef_uygula(
            self.personel, hedef_tutar=0, yon="A", tarih=GUN
        )
        self.assertEqual(sonuc["plan"]["fark_yon"], "B")
        self.assertEqual(sonuc["plan"]["fark_tutar"], Decimal("240515.10"))

    def test_sifirdan_sifir_evrak_yok(self):
        sonuc = CariDekontService.acilis_hedef_uygula(self.musteri, hedef_tutar=0, yon="")
        self.assertFalse(sonuc["yazildi"])
        self.assertEqual(self._say(self.musteri), 0)

    def test_tedarikci_hedef_a_alacak_sutunu_yazar(self):
        """Tedarikçide A hedefi farkı Alacak sütununa yazılır (eski ters yön bug'ı yok)."""
        CariService.acilis_fisi_ekle(
            self.tedarikci,
            date(2026, 8, 31),
            borc=Decimal("42924.92"),
            alacak=0,
            belge_no="EVB-AK-T1",
        )
        CariService.acilis_fisi_ekle(
            self.tedarikci,
            date(2026, 8, 31),
            borc=0,
            alacak=Decimal("70626.17"),
            belge_no="EVB-AK-T1-DEV",
        )
        self.assertEqual(self._net(self.tedarikci), Decimal("-27701.25"))
        sonuc = CariDekontService.acilis_hedef_uygula(
            self.tedarikci,
            hedef_tutar=Decimal("34856.19"),
            yon="A",
            tarih=GUN,
            aciklama="SELECTRON test",
        )
        self.assertTrue(sonuc["yazildi"])
        self.assertEqual(sonuc["plan"]["fark_alacak"], Decimal("7154.94"))
        self.assertEqual(sonuc["plan"]["fark_borc"], Decimal("0.00"))
        self.assertEqual(self._net(self.tedarikci), Decimal("-34856.19"))
        with get_session() as s:
            fark = s.scalar(
                select(CariIslem).where(
                    CariIslem.cari_id == self.tedarikci,
                    CariIslem.belge_no == sonuc["belge_no"],
                )
            )
            self.assertIsNotNone(fark)
            self.assertEqual(Decimal(str(fark.borc or 0)), Decimal("0.00"))
            self.assertEqual(Decimal(str(fark.alacak or 0)), Decimal("7154.94"))
        # İkinci kayıt: fark sıfır
        ikinci = CariDekontService.acilis_hedef_uygula(
            self.tedarikci, hedef_tutar=Decimal("34856.19"), yon="A", tarih=GUN
        )
        self.assertFalse(ikinci["yazildi"])
        self.assertEqual(self._say(self.tedarikci), 3)

    def test_duzenleme_bir_kez_ve_ayni_kayit_etkisiz(self):
        islem = CariService.acilis_fisi_ekle(
            self.musteri, GUN, borc=Decimal("100"), alacak=0, belge_no="CAB-2026-0099"
        )
        ayni = CariDekontService.acilis_evragi_guncelle(
            int(islem.id), tarih=GUN, borc=Decimal("100"), alacak=0, aciklama=islem.aciklama or ""
        )
        self.assertFalse(ayni["degisti"])
        CariDekontService.acilis_evragi_guncelle(
            int(islem.id), tarih=GUN, borc=Decimal("40"), alacak=0, aciklama="düzeltildi"
        )
        self.assertEqual(self._net(self.musteri), Decimal("40.00"))
        self.assertEqual(self._say(self.musteri), 1)

    def test_bagimsiz_silinir_kaynakli_bir_kez_ters(self):
        bagimsiz = CariService.acilis_fisi_ekle(
            self.musteri, GUN, borc=Decimal("15"), alacak=0, belge_no="CAB-2026-0100"
        )
        sil = CariDekontService.acilis_evragi_iptal(int(bagimsiz.id), neden="test sil")
        self.assertEqual(sil["yontem"], "silindi")
        self.assertEqual(self._say(self.musteri), 0)
        devir = CariService.acilis_fisi_ekle(
            self.musteri,
            date(2026, 8, 31),
            borc=Decimal("80"),
            alacak=0,
            belge_no="CAB-DEVIR-1",
        )
        with get_session() as s:
            kayit = s.get(CariIslem, int(devir.id))
            kayit.islem_turu = "Cari Devir"
        ters = CariDekontService.acilis_evragi_iptal(int(devir.id), neden="test iptal")
        self.assertEqual(ters["yontem"], "ters_kayit")
        self.assertEqual(self._net(self.musteri), Decimal("0.00"))
        with self.assertRaises(ValueError):
            CariDekontService.acilis_evragi_iptal(int(devir.id), neden="ikinci")

    def test_acilis_gercek_tahsilat_sayilmaz(self):
        duzeltme = SimpleNamespace(islem_turu="Açılış Düzeltmesi", alacak=Decimal("100"), borc=0)
        tahsilat = SimpleNamespace(islem_turu="Tahsilat", alacak=Decimal("100"), borc=0)
        self.assertEqual(CariService._odeme_borc_dusurur_mu(duzeltme, False), Decimal("0"))
        self.assertEqual(CariService._odeme_borc_dusurur_mu(tahsilat, False), Decimal("100"))

    def test_fatura_ici_tahsilat_bir_kez(self):
        with get_session() as s:
            cari = s.get(Cari, self.musteri)
            sh = SatisHareketi(
                cari_id=cari.id,
                satis_tarihi=GUN,
                belge_no="RAY-1",
                satis_tutari=Decimal("1000.00"),
                kalan_acik_tutar=Decimal("0.00"),
            )
            s.add(sh)
            s.flush()
            bakiye = cari_bakiyeleri(_Baglam(s, GUN, GUN, None))[0].get(cari.id, Decimal("0"))
            self.assertEqual(bakiye, Decimal("0.00"))
            sh2 = SatisHareketi(
                cari_id=cari.id,
                satis_tarihi=GUN,
                belge_no="RAY-2",
                satis_tutari=Decimal("40000.00"),
                kalan_acik_tutar=Decimal("20000.00"),
            )
            s.add(sh2)
            s.flush()
            for no, tutar in (("TMK-1", Decimal("10000")), ("TMK-2", Decimal("10000"))):
                s.add(
                    CariIslem(
                        cari_id=cari.id,
                        tarih=GUN,
                        islem_turu="Tahsilat",
                        belge_no=no,
                        alacak=tutar,
                        borc=0,
                    )
                )
                s.add(
                    CariKapatma(
                        islem_kimligi=no,
                        cari_id=cari.id,
                        kaynak_belge_no=no,
                        kaynak_tur="TAHSILAT",
                        hedef_hareket_id=int(sh2.id),
                        hedef_belge_no="RAY-2",
                        tutar=tutar,
                        tarih=GUN,
                        yontem="EVRAK",
                        iptal=False,
                    )
                )
            s.flush()
            bakiye2 = cari_bakiyeleri(_Baglam(s, GUN, GUN, None))[0].get(cari.id, Decimal("0"))
            self.assertEqual(bakiye2, Decimal("20000.00"))

    def test_kalici_sil_paylasilan_kaynagin_diger_payini_korur(self):
        from database.cari_bakiye_service import net_bakiye

        anahtar = "244478e0-d854-40d1-adc1-f2b6ca2b7a66"
        with get_session() as s:
            evb = CariIslem(
                cari_id=self.musteri,
                tarih=date(2026, 8, 31),
                islem_turu="Açılış",
                belge_no="EVB-AK-1705-DEVIREN",
                aciklama="Bağımsız açılış",
                borc=0,
                alacak=Decimal("100.00"),
            )
            cab = CariIslem(
                cari_id=self.musteri,
                tarih=date(2026, 9, 1),
                islem_turu="Açılış Düzeltmesi",
                belge_no="CAB-TEST-0007",
                aciklama=f"Açılış / dönem devir [IA:{anahtar}]",
                borc=Decimal("40.00"),
                alacak=0,
            )
            fatura = SatisHareketi(
                cari_id=self.musteri,
                satis_tarihi=GUN,
                belge_no="FAT-PAYLAS",
                satis_tutari=Decimal("100.00"),
                kalan_acik_tutar=Decimal("40.00"),
            )
            s.add_all([evb, cab, fatura])
            s.flush()
            cab_sh = SatisHareketi(
                cari_id=self.musteri,
                satis_tarihi=date(2026, 9, 1),
                belge_no="CAB-TEST-0007",
                satis_tutari=Decimal("40.00"),
                kalan_acik_tutar=Decimal("0.00"),
            )
            s.add(cab_sh)
            s.flush()
            s.add(
                CariKapatma(
                    islem_kimligi="pay-fatura",
                    cari_id=self.musteri,
                    kaynak_belge_no="EVB-AK-1705-DEVIREN",
                    kaynak_tur="AVANS",
                    hedef_hareket_id=int(fatura.id),
                    hedef_belge_no="FAT-PAYLAS",
                    tutar=Decimal("60.00"),
                    tarih=GUN,
                    yontem="FIFO",
                    iptal=False,
                )
            )
            s.add(
                CariKapatma(
                    islem_kimligi="pay-cab",
                    cari_id=self.musteri,
                    kaynak_belge_no="EVB-AK-1705-DEVIREN",
                    kaynak_tur="AVANS",
                    hedef_hareket_id=int(cab_sh.id),
                    hedef_belge_no="CAB-TEST-0007",
                    tutar=Decimal("40.00"),
                    tarih=GUN,
                    yontem="FIFO",
                    iptal=False,
                )
            )
            cab_id = int(cab.id)
        once_kayit = net_bakiye(self.musteri)
        once = once_kayit["bakiye"]
        sonuc = CariService.acilis_fisi_kalici_sil(cab_id, neden="Test kalıcı silme")
        self.assertTrue(sonuc["silindi"])
        self.assertEqual(sonuc["borc"], Decimal("40.00"))
        tekrar = CariService.acilis_fisi_kalici_sil(cab_id, neden="Test kalıcı silme")
        self.assertFalse(tekrar["silindi"])
        with get_session() as s:
            self.assertIsNone(s.get(CariIslem, cab_id))
            self.assertIsNotNone(
                s.scalar(
                    select(CariIslem.id).where(CariIslem.belge_no == "EVB-AK-1705-DEVIREN")
                )
            )
            fatura_pay = s.scalar(
                select(CariKapatma.iptal).where(CariKapatma.hedef_belge_no == "FAT-PAYLAS")
            )
            cab_pay = s.scalar(
                select(CariKapatma.iptal).where(CariKapatma.hedef_belge_no == "CAB-TEST-0007")
            )
            self.assertFalse(fatura_pay)
            self.assertTrue(cab_pay)
            sonra_kayit = net_bakiye(self.musteri, session=s)
        self.assertEqual(sonra_kayit["toplam_borc"], once_kayit["toplam_borc"] - Decimal("40.00"))
        self.assertEqual(sonra_kayit["toplam_alacak"], once_kayit["toplam_alacak"])
        self.assertEqual(sonra_kayit["bakiye"], once - Decimal("40.00"))
        ikinci = net_bakiye(self.musteri)
        self.assertEqual(ikinci["bakiye"], sonra_kayit["bakiye"])
        with self.assertRaises(ValueError):
            CariDekontService.acilis_hedef_uygula(
                self.musteri,
                hedef_tutar=Decimal("50.00"),
                yon="B",
                tarih=GUN,
                istek_anahtari=anahtar,
            )
        with get_session() as s:
            kalan = s.scalar(
                select(func.count(CariIslem.id)).where(CariIslem.belge_no == "CAB-TEST-0007")
            )
        self.assertEqual(int(kalan or 0), 0)

    def test_kalici_sil_hata_olursa_geri_alinir(self):
        from unittest.mock import patch

        CariService.acilis_fisi_ekle(
            self.musteri,
            date(2026, 9, 1),
            borc=Decimal("15.00"),
            alacak=0,
            belge_no="CAB-HATA",
            aciklama="Açılış Düzeltmesi",
        )
        with get_session() as s:
            islem_id = int(
                s.scalar(select(CariIslem.id).where(CariIslem.belge_no == "CAB-HATA"))
            )
        with patch(
            "database.deleted_record_service.AuditDeleteService.log_cancel_snapshot",
            side_effect=RuntimeError("günlük yazılamadı"),
        ):
            with self.assertRaises(RuntimeError):
                CariService.acilis_fisi_kalici_sil(islem_id, neden="Test hata")
        with get_session() as s:
            kayit = s.get(CariIslem, islem_id)
            self.assertIsNotNone(kayit)
            self.assertEqual(Decimal(str(kayit.borc)), Decimal("15.00"))
