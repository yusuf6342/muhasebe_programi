"""Belgeden fatura — izole sqlite. Canlı firmaya yazmaz."""

from __future__ import annotations

import importlib
import pkgutil
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import database.models

for _m in pkgutil.iter_modules(database.models.__path__):
    importlib.import_module(f"database.models.{_m.name}")

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from database.database import Base, _aktif_engine_bagla, company_db, get_session
from database.models.alis_faturasi import AlisFaturasi
from database.models.cari import Cari
from database.models.donem import Donem
from database.models.firma import Firma
from database.models.satis_faturasi import SatisFaturasi
from database.models.stok import Depo, StokHareketi, StokKarti
from database.session_manager import oturum
from fatura_belge_aktarim.document_service import InvoiceDocumentService, MukerrerBelge
from fatura_belge_aktarim.draft_service import InvoiceDraftService, InvoicePostingService
from fatura_belge_aktarim.models import InvoiceImportDraft


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


def _pdf(no: str, vkn: str) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (40, 48),
        "\n".join(
            [
                f"Fatura No: {no}",
                "Fatura Tarihi: 01.12.2026",
                f"VKN: {vkn}",
                "DENEME TICARET LTD.STI.",
                "Mal/Hizmet",
                "Silikon 10 Adet 100,00 20 1.000,00",
                "Genel Toplam 1.200,00",
            ]
        ),
        fontsize=12,
    )
    data = doc.tobytes()
    doc.close()
    return data


def _xml(no: str, satici: str, alici: str) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>{no}</cbc:ID>
  <cbc:IssueDate>2026-12-01</cbc:IssueDate>
  <cbc:InvoiceTypeCode>SATIS</cbc:InvoiceTypeCode>
  <cac:AccountingSupplierParty><cac:Party>
    <cac:PartyName><cbc:Name>Satici Ltd</cbc:Name></cac:PartyName>
    <cac:PartyTaxScheme><cbc:CompanyID>{satici}</cbc:CompanyID></cac:PartyTaxScheme>
  </cac:Party></cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty><cac:Party>
    <cac:PartyName><cbc:Name>Alici A.S.</cbc:Name></cac:PartyName>
    <cac:PartyTaxScheme><cbc:CompanyID>{alici}</cbc:CompanyID></cac:PartyTaxScheme>
  </cac:Party></cac:AccountingCustomerParty>
  <cac:InvoiceLine>
    <cbc:ID>1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="C62">2</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="TRY">200.00</cbc:LineExtensionAmount>
    <cac:Item><cbc:Name>Hizmet bedeli</cbc:Name></cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="TRY">100.00</cbc:PriceAmount></cac:Price>
    <cac:TaxTotal><cac:TaxSubtotal><cbc:Percent>20</cbc:Percent></cac:TaxSubtotal></cac:TaxTotal>
  </cac:InvoiceLine>
  <cac:LegalMonetaryTotal>
    <cbc:TaxInclusiveAmount currencyID="TRY">240.00</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="TRY">240.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</Invoice>
""".encode()


class BelgedenFaturaUctanUcaTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "belge.db"
        eng = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        Base.metadata.create_all(eng)
        Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with Session() as s:
            firma = Firma(firma_kodu="BFT", unvan="Belge Test", aktif=True)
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
            s.add(Depo(ad="ANA DEPO", aktif=True))
            s.add(
                StokKarti(
                    stok_kodu="U001",
                    stok_adi="Silikon",
                    birim="Adet",
                    kdv_orani=Decimal("20"),
                    aktif=True,
                    is_deleted=False,
                )
            )
            s.add(
                Cari(
                    cari_kodu="T001",
                    unvan="Deneme Ticaret",
                    cari_turu="Tedarikçi",
                    vergi_numarasi="1111111111",
                    aktif=True,
                )
            )
            s.add(
                Cari(
                    cari_kodu="M001",
                    unvan="Deneme Musteri",
                    cari_turu="Müşteri",
                    vergi_numarasi="2222222222",
                    aktif=True,
                )
            )
            s.commit()
        _aktif_engine_bagla(eng)
        company_db._engine = eng
        company_db._session_factory = Session
        company_db._company_id = 41
        company_db._db_path = self.db_path
        oturum.set_user(
            user_id=1,
            kullanici_adi="k1",
            ad_soyad="Kullanıcı",
            role_kod="YONETICI",
            role_ad="YONETICI",
            permissions=set(),
        )
        oturum.set_company(
            company_id=41,
            firma_kodu="BFT",
            firma_unvan="Belge Test",
            firma_uid="bft",
            db_path=str(self.db_path),
        )
        with get_session() as s:
            d = s.scalar(select(Donem).limit(1))
            oturum.set_period(d.id, d.donem_adi)
            self.tedarikci = s.scalar(select(Cari).where(Cari.cari_kodu == "T001")).id
            self.musteri = s.scalar(select(Cari).where(Cari.cari_kodu == "M001")).id
            self.stok = s.scalar(select(StokKarti).where(StokKarti.stok_kodu == "U001"))
        self._p = patch("database.muhasebe_entegrasyon.muhasebe_hook", lambda *_a, **_k: None)
        self._p.start()
        InvoiceDraftService._schema_hazir = False

    def tearDown(self):
        self._p.stop()
        try:
            company_db.close()
        except Exception:
            pass
        company_db._engine = None
        company_db._session_factory = None
        oturum.clear()
        InvoiceDraftService._schema_hazir = False
        self._tmpdir.cleanup()

    def _yaz(self, ad: str, data: bytes) -> Path:
        yol = Path(self._tmpdir.name) / ad
        yol.write_bytes(data)
        return yol

    def _hazirla(self, draft, *, cari_id: int, mal: str | None):
        InvoiceDraftService.cari_ata(draft.id, cari_id)
        data = InvoiceDraftService.getir(draft.id)
        self.assertGreaterEqual(len(data["satirlar"]), 1, "belgeden satır okunamadı")
        for line in data["satirlar"]:
            InvoiceDraftService.satir_stok_ata(line.id, self.stok.id, self.stok.stok_kodu)
        if mal:
            InvoiceDraftService.mal_kabul_ata(draft.id, mal)
        dog = InvoiceDraftService.dogrula(draft.id)
        self.assertTrue(dog["ok"], dog["hatalar"])
        return dog

    def test_numpy_ve_opencv_yuklenir(self):
        import cv2
        import numpy

        self.assertGreaterEqual(tuple(int(x) for x in numpy.__version__.split(".")[:3]), (2, 5, 5))
        self.assertTrue(cv2.__version__)

    def test_metin_pdf_alis_okuma_ve_kayit_stok_yazmaz(self):
        yol = self._yaz("alis.pdf", _pdf("AL2026000001", "1111111111"))
        draft = InvoiceDocumentService.yukleme(yol, menu_yon="ALIS")
        self.assertEqual(draft.belge_no, "AL2026000001")
        self.assertEqual(draft.yon, "ALIS")
        self._hazirla(draft, cari_id=self.tedarikci, mal="mal_bekleniyor")
        sonuc = InvoicePostingService.kesinlestir(draft.id)
        self.assertEqual(sonuc["tur"], "ALIS")
        self.assertFalse(sonuc["hareket_yaz"])
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(AlisFaturasi)), 1)
            self.assertEqual(s.scalar(select(func.count()).select_from(StokHareketi)), 0)
        tekrar = InvoicePostingService.kesinlestir(draft.id)
        self.assertTrue(tekrar["tekrar"])
        self.assertEqual(tekrar["fatura_id"], sonuc["fatura_id"])
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(AlisFaturasi)), 1)

    def test_ayni_dosya_ikinci_taslak_acmaz(self):
        yol = self._yaz("cift.pdf", _pdf("AL2026000002", "1111111111"))
        birinci = InvoiceDocumentService.yukleme(yol, menu_yon="ALIS")
        with self.assertRaises(MukerrerBelge) as ctx:
            InvoiceDocumentService.yukleme(yol, menu_yon="ALIS")
        self.assertEqual(ctx.exception.draft_id, birinci.id)
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(InvoiceImportDraft)), 1)

    def test_satis_menusu_yonu_alis_olmaz_ve_eski_alis_ikinci_satis_acmaz(self):
        from fatura_belge_aktarim.document_service import determine_direction
        from fatura_belge_aktarim.ubl_extractor import extract_from_zip_or_xml

        xml = _xml("ST2026000099", "3333333333", "2222222222")
        extracted = extract_from_zip_or_xml(xml, "satis.xml")
        with patch("fatura_belge_aktarim.document_service._firma_vkn", return_value="2222222222"):
            yon, _u = determine_direction(extracted, "SATIS")
            self.assertEqual(yon, "SATIS")
            yon_alis, _u2 = determine_direction(extracted, "ALIS")
            self.assertEqual(yon_alis, "ALIS")

        yol = self._yaz("satis-menu.pdf", _pdf("AL2026000099", "1111111111"))
        alis = InvoiceDocumentService.yukleme(yol, menu_yon="ALIS")
        self.assertEqual(alis.yon, "ALIS")
        with self.assertRaises(MukerrerBelge) as ctx:
            InvoiceDocumentService.yukleme(yol, menu_yon="SATIS")
        self.assertTrue(ctx.exception.alis_kaydi)
        self.assertIn("Alış olarak kaydedilmiş", str(ctx.exception))
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(InvoiceImportDraft)), 1)
            self.assertEqual(s.scalar(select(func.count()).select_from(SatisFaturasi)), 0)
            self.assertEqual(s.scalar(select(func.count()).select_from(AlisFaturasi)), 0)

    def test_iptal_alis_taslagi_satisi_engellemez_ve_ikinci_geri_alma_yok(self):
        yol = self._yaz("rose.pdf", _pdf("CDM2026000000074", "7351693147"))
        alis = InvoiceDocumentService.yukleme(yol, menu_yon="ALIS")
        with get_session() as s:
            d = s.get(InvoiceImportDraft, alis.id)
            d.durum = "fatura_olusturuldu"
            d.linked_invoice_id = 999999
            d.linked_invoice_tur = "ALIS"
        birinci = InvoiceDraftService.alis_kaydini_geri_al(alis.id)
        self.assertFalse(birinci["fatura_vardi"])
        self.assertFalse(birinci["stok_geri_alindi"])
        ikinci = InvoiceDraftService.alis_kaydini_geri_al(alis.id)
        self.assertTrue(ikinci["zaten"])
        satis = InvoiceDocumentService.yukleme(yol, menu_yon="SATIS")
        self.assertEqual(satis.yon, "SATIS")
        self.assertEqual(satis.alici_vkn, "7351693147")
        self.assertNotEqual(satis.id, alis.id)
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(AlisFaturasi)), 0)
            self.assertEqual(s.scalar(select(func.count()).select_from(SatisFaturasi)), 0)
            self.assertEqual(s.scalar(select(func.count()).select_from(StokHareketi)), 0)

    def test_xml_satis_okuma_ve_kayit_stok_ve_efatura_yok(self):
        yol = self._yaz("satis.xml", _xml("ST2026000001", "3333333333", "2222222222"))
        draft = InvoiceDocumentService.yukleme(yol, menu_yon="SATIS")
        self.assertEqual(draft.yon, "SATIS")
        self.assertEqual(draft.belge_no, "ST2026000001")
        satir = InvoiceDraftService.getir(draft.id)["satirlar"][0]
        self.assertEqual(satir.miktar, Decimal("2"))
        self.assertEqual(satir.kdv_orani, Decimal("20"))
        self._hazirla(draft, cari_id=self.musteri, mal=None)
        sonuc = InvoicePostingService.kesinlestir(draft.id)
        self.assertEqual(sonuc["tur"], "SATIS")
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(SatisFaturasi)), 1)
            self.assertEqual(s.scalar(select(func.count()).select_from(StokHareketi)), 0)
        tekrar = InvoicePostingService.kesinlestir(draft.id)
        self.assertEqual(tekrar["fatura_id"], sonuc["fatura_id"])
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(SatisFaturasi)), 1)

    def test_elle_duzeltme_yeniden_okumada_kalir(self):
        yol = self._yaz("duzelt.pdf", _pdf("AL2026000003", "1111111111"))
        draft = InvoiceDocumentService.yukleme(yol, menu_yon="ALIS")
        line = InvoiceDraftService.getir(draft.id)["satirlar"][0]
        InvoiceDraftService.satir_guncelle(
            line.id,
            {
                "aciklama": line.aciklama,
                "miktar": "10",
                "birim": "ADET",
                "birim_fiyat": "80",
                "kdv_orani": "20",
                "satir_toplam": "800",
            },
        )
        InvoiceDocumentService.satirlarini_yeniden_oku(draft.id, manuel_koru=True)
        kalan = InvoiceDraftService.getir(draft.id)["satirlar"]
        fiyatlar = [s.birim_fiyat for s in kalan]
        self.assertIn(Decimal("80"), fiyatlar)

    def test_mal_geldi_stok_bir_kez_baglanti_kopsa_ikinci_yok(self):
        from database.alis_faturasi_service import AlisFaturasiService

        yol = self._yaz("mal.pdf", _pdf("AL2026000004", "1111111111"))
        draft = InvoiceDocumentService.yukleme(yol, menu_yon="ALIS")
        self._hazirla(draft, cari_id=self.tedarikci, mal="mal_geldi")
        gercek = AlisFaturasiService.kaydet

        def kopar(*a, **k):
            fatura = gercek(*a, **k)
            raise ConnectionError("baglanti koptu")

        with patch.object(AlisFaturasiService, "kaydet", kopar):
            sonuc = InvoicePostingService.kesinlestir(draft.id)
        self.assertTrue(sonuc["tekrar"])
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(AlisFaturasi)), 1)
            hareket = s.scalar(select(func.count()).select_from(StokHareketi))
        self.assertEqual(hareket, 1)
        tekrar = InvoicePostingService.kesinlestir(draft.id)
        self.assertEqual(tekrar["fatura_id"], sonuc["fatura_id"])
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(AlisFaturasi)), 1)
            self.assertEqual(s.scalar(select(func.count()).select_from(StokHareketi)), 1)

    def test_kayit_yazilmadan_hata_stok_yok(self):
        from database.alis_faturasi_service import AlisFaturasiService

        yol = self._yaz("yok.pdf", _pdf("AL2026000005", "1111111111"))
        draft = InvoiceDocumentService.yukleme(yol, menu_yon="ALIS")
        self._hazirla(draft, cari_id=self.tedarikci, mal="mal_geldi")

        def yazma(*_a, **_k):
            raise ConnectionError("sunucuya ulasilamadi")

        with patch.object(AlisFaturasiService, "kaydet", yazma):
            with self.assertRaises(ValueError):
                InvoicePostingService.kesinlestir(draft.id)
        with get_session() as s:
            self.assertEqual(s.scalar(select(func.count()).select_from(AlisFaturasi)), 0)
            self.assertEqual(s.scalar(select(func.count()).select_from(StokHareketi)), 0)

    def test_fotograf_ocr(self):
        from PIL import Image, ImageDraw

        from fatura_belge_aktarim.ocr_config import find_tesseract

        if not find_tesseract():
            self.fail("Tesseract kurulu değil; fotoğraf okuma testi çalıştırılamadı")
        img = Image.new("RGB", (900, 400), "white")
        ciz = ImageDraw.Draw(img)
        ciz.text(
            (20, 20),
            "Fatura No: GF2026000001\nFatura Tarihi: 01.12.2026\nVKN: 1111111111\n"
            "Mal/Hizmet\nSilikon 10 Adet 100,00 20 1.000,00\nGenel Toplam 1.200,00",
            fill="black",
        )
        buf = BytesIO()
        img.save(buf, format="PNG")
        yol = self._yaz("foto.png", buf.getvalue())
        draft = InvoiceDocumentService.yukleme(yol, menu_yon="ALIS")
        self.assertIn(draft.kaynak_turu, {"image", "image_ocr", "pdf_ocr", "ocr", "tesseract_ocr"})
        satirlar = InvoiceDraftService.getir(draft.id)["satirlar"]
        if not satirlar:
            self.fail(
                "Fotoğraf OCR satır çıkaramadı. Taslak duruyor; fatura yazılmadı. "
                f"Kaynak={draft.kaynak_turu}"
            )

    def test_taranmis_pdf_ocr(self):
        import pymupdf
        from PIL import Image, ImageDraw

        from fatura_belge_aktarim.ocr_config import find_tesseract

        if not find_tesseract():
            self.fail("Tesseract kurulu değil; taranmış PDF testi çalıştırılamadı")
        img = Image.new("RGB", (900, 400), "white")
        ImageDraw.Draw(img).text(
            (20, 20),
            "Fatura No: TR2026000001\nMal/Hizmet\nSilikon 10 Adet 100,00 20 1.000,00\nGenel Toplam 1.200,00",
            fill="black",
        )
        png = BytesIO()
        img.save(png, format="PNG")
        doc = pymupdf.open()
        page = doc.new_page(width=900, height=400)
        page.insert_image(page.rect, stream=png.getvalue())
        yol = self._yaz("tarama.pdf", doc.tobytes())
        doc.close()
        draft = InvoiceDocumentService.yukleme(yol, menu_yon="SATIS")
        self.assertTrue(draft.kaynak_turu)
        if not InvoiceDraftService.getir(draft.id)["satirlar"]:
            self.fail(
                "Taranmış PDF satır çıkaramadı. Taslak duruyor; satış faturası yazılmadı. "
                f"Kaynak={draft.kaynak_turu} uyarı={draft.uyari_json}"
            )
