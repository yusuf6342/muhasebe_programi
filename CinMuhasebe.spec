# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec — Cin Muhasebe (CinMuhasebe.exe).

Canlı:  dist/CinMuhasebe
TEST:   CIN_TEST_BUILD=1 → dist/CinMuhasebe_TEST  (canlı klasörüne yazmaz)
"""

import os
import re
import sys
from pathlib import Path

block_cipher = None
ROOT = Path(SPECPATH).resolve()
BRANDING = ROOT / "assets" / "branding"
# TEST derlemesi ayrı COLLECT klasörü kullanır
COLLECT_NAME = "CinMuhasebe_TEST" if os.environ.get("CIN_TEST_BUILD", "").strip() in ("1", "true", "True", "yes") else "CinMuhasebe"
# EXE icon alanı yalnızca .ico kabul eder — PNG kullanma.
# Öncelik: CinLogo.ico (önerilen), yoksa eski cin_muhasebe.ico
ICO = BRANDING / "CinLogo.ico"
if not ICO.is_file():
    ICO = BRANDING / "cin_muhasebe.ico"

datas = []
if BRANDING.is_dir():
    # CinLogo.png dahil tüm branding dosyaları pakete girer
    datas.append((str(BRANDING), "assets/branding"))
BANK_LOGOS = ROOT / "assets" / "bank_logos"
if BANK_LOGOS.is_dir():
    datas.append((str(BANK_LOGOS), "assets/bank_logos"))

# Europe/Istanbul — Windows'ta ZoneInfo tzdata paket dosyalarına ihtiyaç duyar.
# hook-tzdata çoğu derlemede ekler; yarım güncellemede eksik kalmasın diye
# kaynak ağacı da açıkça datas'a alınır (Istanbul dosyası zorunlu kontrol).
def _tzdata_zoneinfo_kok() -> Path:
    import importlib.util

    spec = importlib.util.find_spec("tzdata")
    if spec is None or not spec.origin:
        raise SystemExit(
            "tzdata paketi yok. Kurun: .venv\\Scripts\\python.exe -m pip install tzdata"
        )
    kok = Path(spec.origin).resolve().parent / "zoneinfo"
    istanbul = kok / "Europe" / "Istanbul"
    if not istanbul.is_file():
        raise SystemExit(f"tzdata Europe/Istanbul eksik: {istanbul}")
    return kok


_TZDATA_ZONEINFO = _tzdata_zoneinfo_kok()
datas.append((str(_TZDATA_ZONEINFO), "tzdata/zoneinfo"))

a = Analysis(
    ["main.py"],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "auth_ui",
        "firma_secim_theme",
        "branding",
        "bank_logo",
        "tzdata",
        "tzdata.zoneinfo",
        "zoneinfo",
        "nakit_avans_ui",
        "kredi_gider_fisi_ui",
        "fiyat_gorunum_ui",
        "database.kredi_gider_fisi_service",
        "database.hesap_siralama",
        "database.fiyat_gorunum_service",
        "database.alis_stok_fiyat_service",
        "database.alis_irsaliye_stok_service",
        "stok_evrak_ac",
        "database.kart_acilis",
        "sistem_ui",
        "silinen_kayitlar_ui",
        "servis_sistem_ui",
        "baglanti_ayari_ui",
        "database.baglanti_modu",
        "database.engine_factory",
        "database.dialect_utils",
        "database.pg_helpers",
        "database.schema_surum",
        "database.belge_no_sql",
        "database.acil_asama_log",
        "keyring",
        "keyring.backends",
        "keyring.backends.Windows",
        "psycopg",
        "database",
        "database.database",
        "database.system.bootstrap",
        "database.system.auth_service",
        "database.servis_sistem",
        "database.servis_sistem.system_health_service",
        "database.servis_sistem.database_integrity_service",
        "database.servis_sistem.error_log_service",
        "database.servis_sistem.module_diagnostic_service",
        "database.servis_sistem.backup_service",
        "database.servis_sistem.models",
        "hizli_satis_ui",
        "hizli_satis_gun_sonu_ui",
        "hizli_satis_urun_panel_ui",
        "hizli_satis_urun_ekle_ui",
        "database.hizli_satis_service",
        "database.models.hizli_satis",
        "database.pos_hesap_adi",
        "database.banka_pos_birlestir",
        "database.mevduat_kmh_birlestir_service",
        "satis_fatura_sevkiyat_ui",
        "konsinye_ui",
        "database.konsinye_service",
        "database.models.konsinye",
        "lot_etiket_ui",
        "database.lot_barkod_service",
        "stok_toplu_fiyat_ui",
        "teklif_ui",
        "satin_alma_ui",
        "alis_liste_ui",
        "stoklar_ui",
        "fiyatli_stok_ekstresi_ui",
        "database.fiyatli_stok_ekstresi_service",
        "database.stok_hub_service",
        "database.stok_sayim_service",
        "database.models.stok_sayim",
        "database.teklif_service",
        "database.teklif_odeme",
        "database.satin_alma_hub_service",
        "database.satin_alma_talep_service",
        "database.tedarikci_teklif_service",
        "database.tedarikci_fiyat_service",
        "database.alis_masraf_service",
        "database.models.satin_alma_talep",
        "database.models.tedarikci_teklif",
        "database.models.tedarikci_fiyat",
        "database.models.alis_masraf",
        "database.teklif_pricing_service",
        "database.teklif_conversion_service",
        "database.models.satis_teklifi",
        "database.teklif_customer_view",
        "teklif_print",
        "teklif_customer_html",
        "teklif_docx",
        "docx",
        "database.kredi_karti_ekstre_service",
        "kk_ekstre_ui",
        "excel_aktarim",
        "excel_aktarim_ui",
        "excel_aktarim.models",
        "excel_aktarim.reader",
        "excel_aktarim.template",
        "excel_aktarim.mapping",
        "excel_aktarim.importers.cari_kart",
        "excel_aktarim.importers.stok_karti",
        "excel_aktarim.importers.cari_virman",
        "openpyxl",
        "ui_tema",
        "tema_ayar_ui",
        "sorulan_urun_ui",
        "database.sorulan_urun_service",
        "database.models.sorulan_urun",
        "aktivite_ui",
        "database.aktivite_service",
        "database.models.aktivite",
        "uretim_ui",
        "database.uretim_service",
        "database.models.uretim",
        "satis_kar_analiz_ui",
        "database.satis_kar_analiz_service",
        "fatura_belge_aktarim",
        "fatura_belge_aktarim_ui",
        "fatura_belge_aktarim.models",
        "fatura_belge_aktarim.json_codec",
        "fatura_belge_aktarim.ubl_extractor",
        "fatura_belge_aktarim.document_service",
        "fatura_belge_aktarim.pdf_extractor",
        "fatura_belge_aktarim.pdf_lines",
        "fatura_belge_aktarim.pdf_embedded_xml",
        "fatura_belge_aktarim.ocr_config",
        "fatura_belge_aktarim.ocr_preprocess",
        "fatura_belge_aktarim.ocr_engine",
        "entegrasyon.banka_kart_import",
        "entegrasyon.banka_acilis_import",
        "entegrasyon.banka_eslestirme",
        "evobulut_banka_ui",
        "evobulut_login_ui",
        "pdfplumber",
        "pypdf",
        "pytesseract",
        "cv2",
        "numpy",
        "fitz",
        "pymupdf",
        "makbuz_cikti",
        "makbuz_cikti_ui",
        "database.cari_virman_makbuz_service",
        "satis_irsaliyesi_ui",
        "irsaliye_cikti_ui",
        "invoice_print.irsaliye_cikti",
        "invoice_print.irsaliye_docx",
        "satis_siparisi_ui",
        "satir_ici_urun_giris",
        "siparis_cikti_ui",
        "invoice_print.siparis_cikti",
        "invoice_print.siparis_docx",
        "database.siparis_form_view",
        "satin_alma_talep_ui",
        "tedarikci_evrak_ui",
        "talep_cikti_ui",
        "invoice_print.talep_cikti",
        "invoice_print.talep_docx",
        "database.talep_form_view",
        "masraf_dagitim_ui",
        "database.masraf_dagitim_service",
        "database.models.masraf_dagitim",
        "database.modul_sema",
        "database.alis_faturasi_service",
        "database.alis_siparisi_service",
        "database.hizmet_faturasi_service",
        "database.rapor_service",
        "invoice_print.yazici",
        "uygulama_log",
        "kismi_belge_secim_ui",
        "database.kalan_belge_service",
        "database.irsaliye_customer_view",
        "database.satis_irsaliyesi_service",
        "cari_kart_ui",
        "cari_urun_arama_ui",
        "database.cari_urun_hareket_service",
        "haftalik_odeme_ui",
        "database.haftalik_odeme_service",
        "database.models.haftalik_odeme",
        "personel_ui",
        "personel_kart_ui",
        "personel_performans_ui",
        "database.personel_service",
        "database.personel_sema",
        "database.personel_arsiv",
        "database.personel_belge_service",
        "database.personel_finans_service",
        "database.personel_foto_service",
        "database.personel_puantaj_service",
        "database.personel_sgk_service",
        "database.personel_performans_service",
        "database.personel_performans_sema",
        "database.personel_prim_motoru",
        "database.models.personel",
        "database.models.personel_performans",
        "cari_bekleyen_siparis_ui",
        "database.cari_bekleyen_siparis_service",
        "database.cari_fatura_detay_service",
        "cari_kart_tema",
        "ui_tablo_siralama",
        "ui_takvim",
        "stok_kart_tema",
        "stok_ui",
        "stok_liste_ui",
        "stok_grup_ui",
        "stok_grup_toplu_ui",
        "database.stok_grup_service",
        "database.stok_grup_toplu_service",
        "database.search_service",
        "database.turkce_normalize",
        "database.iskonto_hesap_service",
        "fatura_iskonto_ui",
        "siparis_tema",
        "fatura_tema",
        "fatura_onizleme",
        "invoice_print",
        "invoice_print.service",
        "invoice_print.preview_ui",
        "invoice_print.html_renderer",
        "invoice_print.pdf_service",
        "invoice_print.builder",
        "fatura_liste_pencere",
        "belge_onizleme_ui",
        "database.hizli_satis_service",
        "database.models.hizli_satis",
        "database.pos_hesap_adi",
        "database.banka_pos_birlestir",
        "database.user_switch",
        "database.user_audit",
        "kullanici_degistir_ui",
        "belge_kullanici_ui",
        "fatura_barkod_ui",
        "fatura_mesaj_paneli",
        "hizli_stok_karti_ui",
        "database.invoice_scan_message_service",
        "database.models.invoice_scan_message",
        "fatura_manuel_fiyat_ui",
        "fatura_satir_birim_service",
        "fatura_satir_hucre_edit",
        "fatura_urun_aktar_service",
        "fatura_satir_araclar",
        "fatura_satir_kolon_prefs",
        "fatura_tema",
        "fatura_acilis_cache",
        "ekran_testi",
        "database.ornek_veri",
        "alis_iade_ui",
        "invoice_print.alis_iade_cikti",
        "stok_uyari_ui",
        "stok_rapor_ui",
        "muhasebe_durum_ui",
        "finans_muhasebe_hesap_ui",
        "muhasebelestirme_ui",
        "cari_arama_alani",
        "database.alis_iade_faturasi_service",
        "database.models.alis_iade_faturasi",
        "database.models.stok_uyari",
        "database.stok_uyari_service",
        "database.muhasebe_finans_ayarlari",
        "database.gecis_guvenligi",
        "database.finans_evrak_kimligi",
        "database.muhasebelestirme_gecmis_finans",
        "database.muhasebelestirme_service",
        "database.kur_farki_service",
        "kdv_raporu_ui",
        "kdv_raporu_islem_ui",
        "database.kdv_rapor_service",
        "database.belge_kdv",
        "database.kdv_belge_bilgi_service",
        "database.kdv_fis_duzeltme_service",
        "database.models.kdv_devreden",
        "database.models.kdv_belge_bilgisi",
        "stok_raporlari_ui",
        "database.stok_rapor_service",
        "satin_alma_rapor_ui",
        "database.satin_alma_rapor_service",
        "satis_yonetici_rapor_ui",
        "database.satis_yonetici_rapor_service",
        "fon_ui",
        "fon_rapor_cikti",
        "database.fon_service",
        "database.models.fon",
        "giris_paneli_ui",
        "sabit_gider_ui",
        "database.giris_ozet_service",
        "database.sabit_gider_service",
        "database.models.sabit_gider",
        "odeme_takvimi_ui",
        "database.odeme_takvimi_service",
        "gider_kart_odeme_ui",
        "database.gider_kart_odeme_service",
        "database.kart_bakiye_gecis",
        "database.kart_bakiye_onarim",
        "kredi_erisim_ui",
        "kredi_taksit_masraf_ui",
        "database.kredi_erisim_service",
        "database.kredi_taksit_masraf_service",
        "finans_ekstre_kredi_rapor_ui",
        "database.finans_ekstre_kredi_rapor_service",
        "banka_dekont_ui",
        "database.banka_dekont_service",
        "kar_zarar_tablo_ui",
        "database.kar_zarar_tablo_service",
        "hatirlatma_notu_ui",
        "database.hatirlatma_notu_service",
        "kasa_evrak_ui",
        "database.kasa_evrak_service",
        "fatura_no_ui",
        "database.fatura_no_service",
        "database.fatura_no_duzeltme_service",
        "database.fatura_cari_tasima_service",
        "database.fatura_cari_onarim_service",
        "database.finans_zaman_service",
        "database.ortak_islem",
        "database.rapor_donem",
        "mobil_durum_ui",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# onedir: python314.dll ve bağımlılıklar EXE yanında (_internal).
# onefile + UPX, bootloader'da "Failed to load Python DLL ... Belirtilen modül
# bulunamadı" hatasına yol açıyordu (kısayol açılamıyordu).
exe_kwargs = dict(
    name="CinMuhasebe",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    exclude_binaries=True,
)

def _app_version() -> str:
    metin = (ROOT / "branding.py").read_text(encoding="utf-8")
    eslesen = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', metin)
    return eslesen.group(1) if eslesen else "0.0.0"


def _surum_dosyasi(surum: str) -> str:
    parcalar = [int(p) if p.isdigit() else 0 for p in surum.split(".")]
    while len(parcalar) < 4:
        parcalar.append(0)
    a, b, c, d = parcalar[:4]
    dosya = ROOT / "build" / "file_version_info.txt"
    dosya.parent.mkdir(parents=True, exist_ok=True)
    dosya.write_text(
        "\n".join(
            [
                "VSVersionInfo(",
                "  ffi=FixedFileInfo(",
                f"    filevers=({a}, {b}, {c}, {d}),",
                f"    prodvers=({a}, {b}, {c}, {d}),",
                "    mask=0x3f,",
                "    flags=0x0,",
                "    OS=0x40004,",
                "    fileType=0x1,",
                "    subtype=0x0,",
                "    date=(0, 0)",
                "  ),",
                "  kids=[",
                "    StringFileInfo([",
                "      StringTable(",
                "        '000004b0',",
                "        [",
                "          StringStruct('CompanyName', 'Cin Muhasebe'),",
                "          StringStruct('FileDescription', 'Cin Muhasebe'),",
                f"          StringStruct('FileVersion', '{surum}'),",
                f"          StringStruct('ProductVersion', '{surum}'),",
                "          StringStruct('ProductName', 'Cin Muhasebe'),",
                "          StringStruct('LegalCopyright', 'Cin Muhasebe')",
                "        ]",
                "      )",
                "    ]),",
                "    VarFileInfo([VarStruct('Translation', [0, 1200])])",
                "  ]",
                ")",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return str(dosya)


exe_kwargs["version"] = _surum_dosyasi(_app_version())

if ICO.is_file():
    exe_kwargs["icon"] = str(ICO)

exe = EXE(
    pyz,
    a.scripts,
    [],
    **exe_kwargs,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name=COLLECT_NAME,
    strip=False,
    upx=False,
    upx_exclude=[],
)
