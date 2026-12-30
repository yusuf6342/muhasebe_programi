import logging
import os
import shutil
import sys
from pathlib import Path
from contextlib import contextmanager
from collections.abc import Generator

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from database import sqlite_funcs as _sqlite_funcs  # noqa: F401  — tr_norm() (tüm motorlar)


# Proje ana klasörü
BASE_DIR = Path(__file__).resolve().parent.parent

# Proje içi data (eski konum / resimler / ayarlar)
PROJE_DATA_DIR = BASE_DIR / "data"
try:
    PROJE_DATA_DIR.mkdir(exist_ok=True)
except OSError:
    # Program klasörü yazılamaz olabilir (ör. Program Files); veri ayrı klasörde tutulur
    pass


VERI_KONUMU_DOSYA_ADI = "veri_konumu.txt"


def program_klasoru() -> Path:
    """EXE ise EXE'nin bulunduğu klasör; kaynak koddan çalışıyorsa proje kökü."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return BASE_DIR


def _veri_konumu_dosyasi_oku() -> Path | None:
    """Program klasöründeki veri_konumu.txt → ilk dolu satır (%DEGISKEN% açılır)."""
    dosya = program_klasoru() / VERI_KONUMU_DOSYA_ADI
    if not dosya.is_file():
        return None
    try:
        satirlar = dosya.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    for satir in satirlar:
        satir = satir.strip()
        if not satir or satir.startswith("#"):
            continue
        return Path(os.path.expandvars(satir))
    return None


TEST_KURULUMU_ISARET_DOSYASI = "test_kurulumu.txt"


def _gercek_veri_klasoru() -> Path | None:
    local = (os.environ.get("LOCALAPPDATA") or "").strip()
    return Path(local) / "MuhasebeProgrami" / "data" if local else None


def _test_kurulumu_mu() -> bool:
    """Test kurulum paketiyle kurulan EXE: veri_konumu.txt silinse/bozulsa da
    gerçek veri klasörüne düşmemeli."""
    if not getattr(sys, "frozen", False):
        return False
    klasor = program_klasoru()
    if (klasor / TEST_KURULUMU_ISARET_DOSYASI).is_file():
        return True
    local = (os.environ.get("LOCALAPPDATA") or "").strip()
    if not local:
        return False
    kurulum = Path(local) / "Programs" / "CinMuhasebe"
    return os.path.normcase(str(klasor)) == os.path.normcase(str(kurulum.resolve()))


def _db_dir_sec() -> tuple[Path, str]:
    """SQLite veri klasörü ve nereden seçildiği.

    Sıra: MUHASEBE_DB_DIR > program klasöründeki veri_konumu.txt >
    (test kurulumu) %LOCALAPPDATA%\\CinMuhasebeTest\\data >
    %LOCALAPPDATA%\\MuhasebeProgrami\\data > proje data/.
    """
    env = (os.environ.get("MUHASEBE_DB_DIR") or "").strip()
    if env:
        yol = Path(env)
        yol.mkdir(parents=True, exist_ok=True)
        return yol, "MUHASEBE_DB_DIR"
    dosyadan = _veri_konumu_dosyasi_oku()
    if dosyadan is not None:
        dosyadan.mkdir(parents=True, exist_ok=True)
        return dosyadan, VERI_KONUMU_DOSYA_ADI
    local = (os.environ.get("LOCALAPPDATA") or "").strip()
    if local and _test_kurulumu_mu():
        yol = Path(local) / "CinMuhasebeTest" / "data"
        yol.mkdir(parents=True, exist_ok=True)
        return yol, "test_kurulumu"
    if local:
        yol = Path(local) / "MuhasebeProgrami" / "data"
        yol.mkdir(parents=True, exist_ok=True)
        return yol, "varsayilan"
    return PROJE_DATA_DIR, "proje"


def _eski_db_tasi(hedef_dir: Path) -> None:
    """İlk açılışta proje data/muhasebe.db → yeni konuma kopyala.

    Yalnızca kaynak koddan çalışırken ve varsayılan konuma; EXE veya özel
    konumda eski/bayat proje DB'si sessizce kopyalanmaz.
    """
    if getattr(sys, "frozen", False) or DB_DIR_KAYNAGI != "varsayilan":
        return
    hedef = hedef_dir / "muhasebe.db"
    if hedef.exists():
        return
    kaynak = PROJE_DATA_DIR / "muhasebe.db"
    if not kaynak.is_file():
        return
    shutil.copy2(kaynak, hedef)
    for ek in ("-wal", "-shm"):
        k = PROJE_DATA_DIR / f"muhasebe.db{ek}"
        if k.is_file():
            shutil.copy2(k, hedef_dir / f"muhasebe.db{ek}")


def _konum_dosyasi_yaz(db_yolu: Path) -> None:
    metin = (
        "Muhasebe veritabanı konumu (OneDrive senkronu SQLite kilidine yol açmasın diye):\n"
        f"Firma operasyon DB: {db_yolu}\n"
        f"Sistem DB: {DB_DIR / 'system.db'}\n"
        f"Firma DB klasörü: {DB_DIR / 'companies'}\n"
        "\nÖzel klasör için ortam değişkeni: MUHASEBE_DB_DIR\n"
    )
    try:
        (PROJE_DATA_DIR / "VERITABANI_KONUMU.txt").write_text(metin, encoding="utf-8")
    except OSError:
        pass


DB_DIR, DB_DIR_KAYNAGI = _db_dir_sec()
TEST_KURULUMU = _test_kurulumu_mu()
TEST_FIRMA_UNVAN = "TEST FİRMASI (Deneme)"
YENI_FIRMA_UNVAN = "YENİ FİRMA"
_eski_db_tasi(DB_DIR)
DB_PATH = (DB_DIR / "muhasebe.db").resolve()
SYSTEM_DB_PATH = (DB_DIR / "system.db").resolve()
COMPANIES_DIR = (DB_DIR / "companies").resolve()
# Başlangıç öncesi durum: bootstrap eksik dosyaları boş oluşturmadan önce uyarı için
SYSTEM_DB_ONCEDEN_VAR = SYSTEM_DB_PATH.is_file()
MUHASEBE_DB_ONCEDEN_VAR = DB_PATH.is_file()
COMPANIES_DIR.mkdir(parents=True, exist_ok=True)
_konum_dosyasi_yaz(DB_PATH)


def pg_firma_tanimi_mi(kayitli_yol: str | Path | None) -> bool:
    """PostgreSQL firma tanımlayıcısı mı? (pg:cin_firma_… — dosya yolu değil)."""
    ham = str(kayitli_yol or "").strip().lower()
    return ham.startswith("pg:") or ham.startswith("postgresql")


def firma_db_yolu_coz(kayitli_yol: str | Path | None) -> Path | None:
    """system.db'deki mutlak firma DB yolunu güncel veri klasörüne göre çözer.

    Aynı dosya adı güncel klasörde varsa o kullanılır: başka PC'den ya da başka
    veri klasöründen taşınan system.db, eski konumdaki (ör. geliştirme) DB'ye
    yazmasın. Yoksa kayıtlı yol döner; hiçbir dosya oluşturulmaz.

    ``pg:…`` tanımlayıcılarında None döner (yerel dosyaya eşleme yok).
    """
    if not kayitli_yol:
        return None
    if pg_firma_tanimi_mi(kayitli_yol):
        return None
    yol = Path(kayitli_yol)
    for aday in (COMPANIES_DIR / yol.name, DB_DIR / yol.name):
        if aday.is_file():
            return aday
    gercek = _gercek_veri_klasoru()
    if gercek is not None and not _klasor_altinda(DB_DIR, gercek) and _klasor_altinda(yol, gercek):
        # Başka veri klasörü (test) gerçek veriyi asla açmamalı: yerel (olmayan) yol döner
        return (COMPANIES_DIR if yol.parent.name.lower() == "companies" else DB_DIR) / yol.name
    return yol


def _klasor_altinda(yol: Path, klasor: Path) -> bool:
    a = os.path.normcase(os.path.abspath(str(yol)))
    k = os.path.normcase(os.path.abspath(str(klasor)))
    return a == k or a.startswith(k.rstrip("\\/") + os.sep)


def veri_konumu_ozeti() -> str:
    """Arayüzde gösterilecek kısa veri klasörü bilgisi."""
    etiket = {
        "MUHASEBE_DB_DIR": "ortam değişkeni",
        VERI_KONUMU_DOSYA_ADI: VERI_KONUMU_DOSYA_ADI,
        "varsayilan": "varsayılan",
        "test_kurulumu": "test kurulumu",
        "proje": "proje klasörü",
    }.get(DB_DIR_KAYNAGI, DB_DIR_KAYNAGI)
    return f"{DB_DIR} ({etiket})"


def baslangic_veri_uyarisi() -> str | None:
    """Veri klasöründe gerçek veri yoksa, boş DB oluşturulmadan önce gösterilecek metin."""
    try:
        from database.baglanti_modu import ayari_yukle

        if ayari_yukle().ag_mi:
            return None  # Yerel ağ/PG: veri sunucuda; boş yerel klasör uyarısı yok
    except Exception:
        pass
    if MUHASEBE_DB_ONCEDEN_VAR:
        return None
    if TEST_KURULUMU and not SYSTEM_DB_ONCEDEN_VAR:
        return None  # test kurulumu ilk açılışı main.test_ilk_acilis_sor ile sorulur
    if SYSTEM_DB_ONCEDEN_VAR:
        return (
            "DİKKAT: Bu veri klasöründe system.db var ama firma veritabanı "
            f"(muhasebe.db) YOK:\n{DB_PATH}\n\n"
            "Devam ederseniz Ray Mobilya için BOŞ bir veritabanı oluşturulur ve "
            "müşteri/stok/fatura listeleri boş görünür.\n\n"
            "Gerçek veriyi aktarmak için programı kapatıp veri paketini "
            "bu klasöre yükleyin (kurulumda: Başlat menüsü → Cin Muhasebe → "
            "«Veri Paketinden Yükle»; test kurulumunda: veri_geri_yukle.ps1).\n\n"
            "Yine de boş veritabanı ile devam edilsin mi?"
        )
    return (
        "Bu veri klasöründe henüz veri yok:\n"
        f"{DB_DIR}\n\n"
        "Devam ederseniz YENİ ve BOŞ bir veritabanı oluşturulur "
        "(firma adı görünür ama müşteri/stok/fatura boş olur).\n\n"
        "Mevcut bir firmanın verisini kullanmak için programı kapatıp veri paketini "
        "bu klasöre yükleyin (kurulumda: Başlat menüsü → Cin Muhasebe → "
        "«Veri Paketinden Yükle»; test kurulumunda: veri_geri_yukle.ps1).\n\n"
        "Boş veritabanı ile devam edilsin mi?"
    )

# Firma operasyon DB — varsayılan SQLite; LAN kipinde PostgreSQL (sessiz fallback yok)
DATABASE_URL = f"sqlite:///{DB_PATH.as_posix()}"


def _firma_engine_baslat():
    from database.baglanti_modu import ayari_yukle
    from database.engine_factory import firma_engine_olustur

    return firma_engine_olustur(ayari_yukle(), sqlite_path=DB_PATH)


# Veritabanı bağlantısı (arka plan thread + OneDrive kilidi için timeout)
engine = _firma_engine_baslat()


# Tüm firma (operasyon) modellerimizin temel sınıfı
class Base(DeclarativeBase):
    pass


# Veritabanı oturumu — aktif firma değişince yeniden bağlanır
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)

# Ortak sistem engine (system.db) — bootstrap sonrası doldurulur
system_engine = None
SystemSessionLocal = None

# Firma DB yöneticisi
from database.company_database import CompanyDatabase  # noqa: E402

company_db = CompanyDatabase(COMPANIES_DIR)


def _aktif_engine_bagla(yeni_engine) -> None:
    """Schema migration ve get_session geriye uyumlu kalsın diye global engine günceller."""
    global engine, SessionLocal
    if engine is not None and engine is not yeni_engine:
        try:
            engine.dispose()
        except Exception:
            pass
    engine = yeni_engine
    SessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


def firma_arama_indekslerini_hazirla() -> None:
    """Cari/stok arama indeksleri — IF NOT EXISTS, tekrar güvenli."""
    if engine is None:
        return
    from database.dialect_utils import postgres_mi

    sql_list = (
        "CREATE INDEX IF NOT EXISTS ix_cari_kartlar_unvan ON cari_kartlar(unvan)",
        "CREATE INDEX IF NOT EXISTS ix_cari_kartlar_aktif ON cari_kartlar(aktif)",
    )
    try:
        with engine.begin() as conn:
            for sql in sql_list:
                conn.execute(text(sql))
    except Exception:
        logging.getLogger(__name__).exception("firma_arama_indeksleri")
        if postgres_mi(engine):
            raise
    try:
        from database.cari_usd_karsilik_service import tablo_hazirla

        tablo_hazirla(engine)
    except Exception:
        logging.getLogger(__name__).exception("cari_usd_karsilik tablo_hazirla")
        if postgres_mi(engine):
            raise


def firma_db_ac(company_id: int, db_path: str | Path) -> None:
    """Aktif firma operasyon DB'sini açar (öncekini kapatır).

    Aynı dosya zaten açıksa engine nesnesini korur (import edenlerin
    `from database.database import engine` referansı bozulmasın).

    PostgreSQL: ``pg:cin_firma_…`` tanımlayıcısı Path'e çevrilmez.
    """
    from database.baglanti_modu import ayari_yukle

    ham = str(db_path or "").strip()
    if pg_firma_tanimi_mi(ham) or (
        ayari_yukle().ag_mi and not ham.lower().endswith(".db") and "\\" not in ham and "/" not in ham
    ):
        # LAN/PG: company_db.open pg: veya düz DB adını çözer
        yeni = company_db.open(company_id, ham)
        _aktif_engine_bagla(yeni)
        firma_arama_indekslerini_hazirla()
        try:
            finans_hesap_schemasini_guncelle(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("finans_hesap schema (firma_db_ac pg)")
        try:
            from database.satis_fiyat_listesi_service import SatisFiyatListesiService

            SatisFiyatListesiService._hazir_engine_id = None
            SatisFiyatListesiService.ensure_schema(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("satis_fiyat_listesi schema (firma_db_ac pg)")
        try:
            from database.konsinye_service import KonsinyeService

            KonsinyeService._schema_hazir_engine_id = None
            KonsinyeService.ensure_schema()
        except Exception:
            import logging

            logging.getLogger(__name__).exception("konsinye schema (firma_db_ac pg)")
        try:
            alis_siparis_schemasini_guncelle(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("alis_siparis schema (firma_db_ac pg)")
        try:
            from database.fatura_kart_odeme_service import schema_hazirla as _kk_fatura_sema

            _kk_fatura_sema(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("kredi karti fatura odeme schema (firma_db_ac pg)")
        return

    yol = Path(db_path).resolve()
    mevcut_yol: Path | None = None
    try:
        raw = getattr(engine.url, "database", None)
        if raw:
            mevcut_yol = Path(raw).resolve()
    except Exception:
        mevcut_yol = None

    if mevcut_yol == yol and engine is not None:
        company_db._engine = engine
        company_db._session_factory = SessionLocal
        company_db._company_id = company_id
        company_db._db_path = yol
        firma_arama_indekslerini_hazirla()
        try:
            finans_hesap_schemasini_guncelle(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("finans_hesap schema (firma_db_ac aynı yol)")
        # Aynı yolda bile fiyat kolonları eksik kalmış olabilir (eski sürüm / stale engine)
        try:
            from database.satis_fiyat_listesi_service import SatisFiyatListesiService

            SatisFiyatListesiService._hazir_engine_id = None
            SatisFiyatListesiService.ensure_schema(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "satis_fiyat_listesi schema (firma_db_ac aynı yol)"
            )
        try:
            from database.konsinye_service import KonsinyeService

            KonsinyeService._schema_hazir_engine_id = None
            KonsinyeService.ensure_schema()
        except Exception:
            import logging

            logging.getLogger(__name__).exception("konsinye schema (firma_db_ac aynı yol)")
        try:
            alis_siparis_schemasini_guncelle(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("alis_siparis/irsaliye schema (firma_db_ac aynı yol)")
        try:
            from database.fatura_kart_odeme_service import schema_hazirla as _kk_fatura_sema

            _kk_fatura_sema(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("kredi karti fatura odeme schema (firma_db_ac aynı yol)")
        return

    yeni = company_db.open(company_id, yol)
    _aktif_engine_bagla(yeni)
    firma_arama_indekslerini_hazirla()
    # Sorgular (Bankalar, likit varlıklar) öncesi kritik kolonlar — firma DB'ye özel
    try:
        finans_hesap_schemasini_guncelle(engine)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("finans_hesap schema (firma_db_ac)")
    try:
        from database.satis_fiyat_listesi_service import SatisFiyatListesiService

        # Güncel engine ile (stale import değil); ürün/fiyat sorgularından önce
        SatisFiyatListesiService._hazir_engine_id = None
        SatisFiyatListesiService.ensure_schema(engine)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("satis_fiyat_listesi schema (firma_db_ac)")
    try:
        from database.konsinye_service import KonsinyeService

        KonsinyeService._schema_hazir_engine_id = None
        KonsinyeService.ensure_schema()
    except Exception:
        import logging

        logging.getLogger(__name__).exception("konsinye schema (firma_db_ac)")
        try:
            from database.kart_turu_service import KartTuruService

            KartTuruService._schema_hazir = False
            KartTuruService.schema_ve_seed()
        except Exception:
            import logging

            logging.getLogger(__name__).exception("kart_turu schema (firma_db_ac)")
        try:
            alis_siparis_schemasini_guncelle(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("alis_siparis/irsaliye schema (firma_db_ac)")
        try:
            from database.fatura_kart_odeme_service import schema_hazirla as _kk_fatura_sema

            _kk_fatura_sema(engine)
        except Exception:
            import logging

            logging.getLogger(__name__).exception("kredi karti fatura odeme schema (firma_db_ac)")


def firma_db_kapat() -> None:
    company_db.close()


@contextmanager
def get_session() -> Generator:
    """Aktif firma operasyon oturumu. CompanyDatabase açıksa onu kullanır."""
    from database.session_manager import oturum

    if oturum.oturum_acik and not company_db.acik:
        raise RuntimeError(
            "Aktif firma veritabanı seçilmedi. Firmaya yeniden giriş yapın."
        )
    if company_db.acik:
        with company_db.get_session() as session:
            yield session
        return
    from database.havuz_koruma import checkout_izle

    with checkout_izle("SessionLocal"):
        session = SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


@contextmanager
def get_system_session() -> Generator:
    if SystemSessionLocal is None:
        raise RuntimeError("Sistem veritabanı henüz başlatılmadı.")
    session = SystemSessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def sistem_altyapisini_baslat() -> dict:
    """
    AŞAMA 2: system.db + roller/admin + Ray Mobilya → mevcut muhasebe.db.
    Operasyon verisine dokunmaz; yalnızca bağlar.
    """
    global system_engine, SystemSessionLocal

    from database.system.bootstrap import sistem_baslat, system_engine_olustur
    from database.session_manager import oturum

    yeni_test = TEST_KURULUMU and not SYSTEM_DB_ONCEDEN_VAR
    # Kurulum paketiyle tamamen boş klasörde ilk açılış: firma adı tarafsız ("boş firma")
    yeni_bos = (
        getattr(sys, "frozen", False)
        and not TEST_KURULUMU
        and not SYSTEM_DB_ONCEDEN_VAR
        and not MUHASEBE_DB_ONCEDEN_VAR
    )
    if yeni_test:
        yeni_firma_bilgisi = {
            "unvan": TEST_FIRMA_UNVAN,
            "kisa_ad": "Test Firması",
            "adres": "Örnek Mah. Deneme Cad. No:1",
            "il": "İstanbul",
            "telefon": "0000 000 00 00",
        }
    elif yeni_bos:
        yeni_firma_bilgisi = {"unvan": YENI_FIRMA_UNVAN, "kisa_ad": "Yeni Firma"}
    else:
        yeni_firma_bilgisi = None
    sonuc = sistem_baslat(
        system_db_path=SYSTEM_DB_PATH,
        muhasebe_db_path=DB_PATH,
        sifre_dosyasi=DB_DIR / "ILK_YONETICI_SIFRE.txt",
        yeni_firma_bilgisi=yeni_firma_bilgisi,
    )

    system_engine = system_engine_olustur(SYSTEM_DB_PATH)
    SystemSessionLocal = sessionmaker(
        bind=system_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    company_id = sonuc["company_id"]
    ham_db = str(sonuc.get("company_db") or "")
    if pg_firma_tanimi_mi(ham_db):
        company_path: str | Path = ham_db
        sonuc["company_db"] = ham_db
    else:
        company_path = firma_db_yolu_coz(ham_db) or Path(ham_db)
        sonuc["company_db"] = str(company_path)
    if company_id is not None:
        firma_db_ac(int(company_id), company_path)
        from database.system.models import Company

        with get_system_session() as session:
            firma = session.get(Company, int(company_id))
            if firma is not None:
                oturum.set_company(
                    company_id=firma.id,
                    firma_kodu=firma.firma_kodu,
                    firma_unvan=firma.unvan,
                    firma_uid=firma.firma_uid,
                    db_path=str(firma.db_path or company_path),
                )

    if not pg_firma_tanimi_mi(sonuc["company_db"]):
        _konum_dosyasi_yaz(Path(sonuc["company_db"]))
    return sonuc


def kasa_banka_istek_schemasini_hazirla(hedef_engine) -> None:
    """Kasa–banka istek anahtarı tablosu. Yalnız eksik tabloyu ekler; mali kayıt yazmaz."""
    from database.models.finans import KasaBankaIstek

    KasaBankaIstek.__table__.create(bind=hedef_engine, checkfirst=True)


def banka_dekont_schemasini_hazirla(hedef_engine) -> None:
    """Banka borç/alacak dekont tabloları. Yalnız eksik tabloyu ekler; geçmiş borç yazmaz."""
    from database.models.finans import BankaBorcAlacakDekont, BankaDekontIstek, BankaDekontTahsis

    BankaBorcAlacakDekont.__table__.create(bind=hedef_engine, checkfirst=True)
    BankaDekontTahsis.__table__.create(bind=hedef_engine, checkfirst=True)
    BankaDekontIstek.__table__.create(bind=hedef_engine, checkfirst=True)


def kasa_makbuz_schemasini_guncelle(hedef_engine) -> None:
    """Makbuz kart satırı sütunları ve makbuz no benzersizliği (yalnız ekleme; veri değişmez)."""
    from database.makbuz_kayit_bilgisi import schema_guncelle as kayit_bilgisi_semasi

    kayit_bilgisi_semasi(hedef_engine)
    insp = inspect(hedef_engine)
    if insp.has_table("kasa_makbuz_satirlari"):
        sutunlar = {s["name"] for s in insp.get_columns("kasa_makbuz_satirlari")}
        eklenecek = {
            "kart_tipi": "VARCHAR(20)",
            "taksit_sayisi": "INTEGER",
            "kredi_karti_id": "INTEGER",
            "pos_valor_id": "INTEGER",
            "kk_odeme_id": "INTEGER",
        }
        eksik = [(ad, tip) for ad, tip in eklenecek.items() if ad not in sutunlar]
        if eksik:
            with hedef_engine.begin() as connection:
                for ad, tip in eksik:
                    connection.execute(
                        text(f'ALTER TABLE "kasa_makbuz_satirlari" ADD COLUMN "{ad}" {tip}')
                    )
    if not insp.has_table("kasa_makbuzlari"):
        return
    makbuz_sutunlar = {s["name"] for s in insp.get_columns("kasa_makbuzlari")}
    if "islem_saati" not in makbuz_sutunlar:
        with hedef_engine.begin() as connection:
            connection.execute(
                text('ALTER TABLE "kasa_makbuzlari" ADD COLUMN "islem_saati" VARCHAR(8)')
            )
        makbuz_sutunlar.add("islem_saati")
    if insp.has_table("cari_islemleri"):
        cari_sutunlar = {s["name"] for s in insp.get_columns("cari_islemleri")}
        if "islem_saati" not in cari_sutunlar:
            with hedef_engine.begin() as connection:
                connection.execute(
                    text('ALTER TABLE "cari_islemleri" ADD COLUMN "islem_saati" VARCHAR(8)')
                )
    if "istek_anahtari" not in makbuz_sutunlar:
        with hedef_engine.begin() as connection:
            connection.execute(
                text('ALTER TABLE "kasa_makbuzlari" ADD COLUMN "istek_anahtari" VARCHAR(80)')
            )
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ux_kasa_makbuz_istek "
                    'ON "kasa_makbuzlari" ("istek_anahtari")'
                )
            )
    with hedef_engine.begin() as connection:
        from database.dialect_utils import postgres_mi, sqlite_mi

        if sqlite_mi(connection):
            var = connection.execute(
                text(
                    "SELECT 1 FROM sqlite_master WHERE type='index' AND name='ux_kasa_makbuz_no'"
                )
            ).first()
        else:
            var = connection.execute(
                text(
                    "SELECT 1 FROM pg_indexes WHERE schemaname='public' "
                    "AND indexname='ux_kasa_makbuz_no'"
                )
            ).first()
        if var:
            return
        mukerrer = connection.execute(
            text(
                "SELECT upper(trim(makbuz_no)) FROM kasa_makbuzlari "
                "WHERE makbuz_no IS NOT NULL AND trim(makbuz_no) <> '' "
                "GROUP BY 1 HAVING COUNT(*) > 1 LIMIT 1"
            )
        ).first()
        if mukerrer:
            # Eski mükerrer numaralar değiştirilmez; benzersizlik kayıt anında servisçe denetlenir.
            logging.getLogger(__name__).warning(
                "ux_kasa_makbuz_no oluşturulmadı: mükerrer makbuz numarası var (%s)", mukerrer[0]
            )
            return
        if postgres_mi(connection):
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ux_kasa_makbuz_no ON kasa_makbuzlari "
                    "(upper(btrim(makbuz_no))) WHERE makbuz_no IS NOT NULL AND btrim(makbuz_no) <> ''"
                )
            )
        else:
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ux_kasa_makbuz_no ON kasa_makbuzlari "
                    "(upper(trim(makbuz_no))) WHERE makbuz_no IS NOT NULL AND trim(makbuz_no) <> ''"
                )
            )


def _para_birimi_normalize(kod: str | None) -> str | None:
    """Kaynak kodunu ISO benzeri PB'ye çevir; bilinmeyen boş bırakılır (TRY zorlanmaz)."""
    import re

    ham = (kod or "").strip().upper().replace(" ", "")
    if not ham:
        return None
    if ham in {"TL", "TRY", "YTL"}:
        return "TRY"
    if ham in {"US$", "$", "USD", "DOLAR", "DOLLAR"}:
        return "USD"
    if ham in {"€", "EUR", "EURO"}:
        return "EUR"
    if ham in {"£", "GBP", "STERLIN"}:
        return "GBP"
    if re.fullmatch(r"[A-Z]{3}", ham):
        return ham
    return None


def _para_birimi_metinden(*metinler: str | None) -> str | None:
    """Açıklama / hesap adından döviz ipucu; yoksa None (TL varsayımı yok)."""
    import re

    for metin in metinler:
        if not metin:
            continue
        m = re.search(r"D[oö]viz\s*:\s*([A-Za-z€£$]{2,8})", metin, re.IGNORECASE)
        if m:
            pb = _para_birimi_normalize(m.group(1))
            if pb:
                return pb
        m = re.search(r"\b(USD|EUR|GBP|CHF|JPY|AUD|CAD|SEK|NOK|DKK|RUB|CNY)\b", metin, re.I)
        if m:
            return _para_birimi_normalize(m.group(1))
    return None


def finans_hesap_schemasini_guncelle(hedef_engine=None) -> None:
    """finans_hesaplari eksik kolonları + PB geri doldurma (veri silmeden, tekrar güvenli).

    para_birimi / acilis_tarihi yoksa ekler. PB yalnız kaynak ipucundan veya
    açıkça TRY bilinen kayıtlardan doldurulur; döviz hesapları topluca TL yapılmaz.
    """
    eng = hedef_engine if hedef_engine is not None else engine
    if eng is None:
        return
    finans_tablo = "finans_hesaplari"
    if not inspect(eng).has_table(finans_tablo):
        return
    # SQLite inspect önbelleği: her çağrıda taze oku
    insp = inspect(eng)
    finans_sutunlar = {sutun["name"] for sutun in insp.get_columns(finans_tablo)}
    finans_eklenecekler = {
        "banka_adi": "VARCHAR(100)",
        "sube": "VARCHAR(100)",
        "iban": "VARCHAR(34)",
        "aciklama": "VARCHAR(500)",
        "banka_karti_id": "INTEGER",
        "alt_hesap_turu": "VARCHAR(30)",
        "muhasebe_hesap_id": "INTEGER",
        "muhasebe_komisyon_hesap_id": "INTEGER",
        "para_birimi": "VARCHAR(10) DEFAULT 'TRY'",
        "acilis_tarihi": "DATE",
        "acilis_kuru": "NUMERIC(18, 6)",
        "acilis_tl_karsiligi": "NUMERIC(18, 2)",
        "sube_kodu": "VARCHAR(30)",
        "hesap_no": "VARCHAR(50)",
        "bloke_tutari": "NUMERIC(18, 2) DEFAULT 0",
        "varsayilan": "BOOLEAN DEFAULT 0",
    }
    with eng.begin() as connection:
        for alan, tip in finans_eklenecekler.items():
            if alan not in finans_sutunlar:
                connection.execute(text(f'ALTER TABLE "{finans_tablo}" ADD COLUMN "{alan}" {tip}'))

    # Kolon eklendikten sonra taze şema
    finans_sutunlar = {s["name"] for s in inspect(eng).get_columns(finans_tablo)}
    if "para_birimi" not in finans_sutunlar:
        return

    banka_var = inspect(eng).has_table("banka_kartlari")
    with eng.begin() as connection:
        # 1) Hesap / banka açıklama ve adından döviz ipucu
        if banka_var:
            satirlar = connection.execute(
                text(
                    "SELECT h.id, h.hesap_adi, h.aciklama AS h_aciklama, "
                    "b.banka_adi, b.aciklama AS b_aciklama "
                    "FROM finans_hesaplari h "
                    "LEFT JOIN banka_kartlari b ON b.id = h.banka_karti_id "
                    "WHERE h.para_birimi IS NULL OR trim(h.para_birimi) = ''"
                )
            ).mappings().all()
        else:
            satirlar = connection.execute(
                text(
                    "SELECT id, hesap_adi, aciklama AS h_aciklama, "
                    "NULL AS banka_adi, NULL AS b_aciklama "
                    "FROM finans_hesaplari "
                    "WHERE para_birimi IS NULL OR trim(para_birimi) = ''"
                )
            ).mappings().all()
        for s in satirlar:
            pb = _para_birimi_metinden(
                s.get("h_aciklama"),
                s.get("hesap_adi"),
                s.get("b_aciklama"),
                s.get("banka_adi"),
            )
            if pb:
                connection.execute(
                    text('UPDATE "finans_hesaplari" SET "para_birimi" = :pb WHERE "id" = :id'),
                    {"pb": pb, "id": int(s["id"])},
                )
        # 2) Hâlâ boş olanlar: kaynakta döviz yok → TRY (yalnız boş hücre; dolu FX dokunulmaz)
        connection.execute(
            text(
                "UPDATE \"finans_hesaplari\" SET \"para_birimi\" = 'TRY' "
                "WHERE para_birimi IS NULL OR trim(para_birimi) = ''"
            )
        )
        # 3) TRY açılış kur/TL geri doldurma (döviz açılışları elle/kur servisi ile kalır)
        if "acilis_kuru" in finans_sutunlar and "acilis_tl_karsiligi" in finans_sutunlar:
            connection.execute(
                text(
                    "UPDATE \"finans_hesaplari\" SET "
                    "\"acilis_kuru\" = 1, "
                    "\"acilis_tl_karsiligi\" = \"acilis_bakiyesi\" "
                    "WHERE upper(coalesce(para_birimi, 'TRY')) = 'TRY' "
                    "AND (acilis_kuru IS NULL OR acilis_tl_karsiligi IS NULL)"
                )
            )

    # finans_hareketleri: PB + kayıt kuru + TL karşılığı
    hareket_tablo = "finans_hareketleri"
    if inspect(eng).has_table(hareket_tablo):
        har_sutunlar = {s["name"] for s in inspect(eng).get_columns(hareket_tablo)}
        hareket_eklenecekler = {
            "para_birimi": "VARCHAR(10) DEFAULT 'TRY'",
            "kur": "NUMERIC(18, 6)",
            "kur_tarihi": "DATE",
            "tl_karsiligi": "NUMERIC(18, 2)",
        }
        with eng.begin() as connection:
            for alan, tip in hareket_eklenecekler.items():
                if alan not in har_sutunlar:
                    connection.execute(
                        text(f'ALTER TABLE "{hareket_tablo}" ADD COLUMN "{alan}" {tip}')
                    )
        har_sutunlar = {s["name"] for s in inspect(eng).get_columns(hareket_tablo)}
        if "para_birimi" in har_sutunlar and "tl_karsiligi" in har_sutunlar:
            with eng.begin() as connection:
                # Hesap PB'sinden doldur; TRY satırlarda kur=1, tl=tutar
                connection.execute(
                    text(
                        "UPDATE finans_hareketleri SET para_birimi = ("
                        "  SELECT coalesce(nullif(trim(h.para_birimi), ''), 'TRY') "
                        "  FROM finans_hesaplari h WHERE h.id = finans_hareketleri.hesap_id"
                        ") "
                        "WHERE para_birimi IS NULL OR trim(para_birimi) = ''"
                    )
                )
                connection.execute(
                    text(
                        "UPDATE finans_hareketleri SET "
                        "kur = 1, kur_tarihi = tarih, tl_karsiligi = tutar "
                        "WHERE upper(coalesce(para_birimi, 'TRY')) = 'TRY' "
                        "AND (kur IS NULL OR tl_karsiligi IS NULL)"
                    )
                )
                # TRY satırlarda tutar≠tl_karsiligi (ör. nakit avans 100000/900) — TL=tutar
                connection.execute(
                    text(
                        "UPDATE finans_hareketleri SET "
                        "kur = 1, "
                        "kur_tarihi = coalesce(kur_tarihi, tarih), "
                        "tl_karsiligi = tutar "
                        "WHERE upper(coalesce(para_birimi, 'TRY')) IN ('TRY', 'TL', 'YTL') "
                        "AND tl_karsiligi IS NOT NULL "
                        "AND abs(tutar - tl_karsiligi) > 0.001"
                    )
                )

    # Banka kartındaki IBAN/şube/hesap_no → boş mevduat alt hesaba taşı (Doc5)
    if inspect(eng).has_table("banka_kartlari") and "hesap_no" in {
        s["name"] for s in inspect(eng).get_columns(finans_tablo)
    }:
        with eng.begin() as connection:
            connection.execute(
                text(
                    "UPDATE finans_hesaplari SET "
                    "iban = coalesce(nullif(trim(iban), ''), "
                    "  (SELECT b.iban FROM banka_kartlari b WHERE b.id = finans_hesaplari.banka_karti_id)), "
                    "sube = coalesce(nullif(trim(sube), ''), "
                    "  (SELECT b.sube FROM banka_kartlari b WHERE b.id = finans_hesaplari.banka_karti_id)), "
                    "hesap_no = coalesce(nullif(trim(hesap_no), ''), "
                    "  (SELECT b.hesap_no FROM banka_kartlari b WHERE b.id = finans_hesaplari.banka_karti_id)) "
                    "WHERE upper(coalesce(alt_hesap_turu, '')) = 'MEVDUAT' "
                    "AND banka_karti_id IS NOT NULL"
                )
            )

    try:
        from database.kart_silme import schema_hazirla as _kart_silme_sema

        _kart_silme_sema(eng)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("banka kaynak engel şeması")

    pos_sozlesme_schemasini_guncelle(eng)


def pos_sozlesme_schemasini_guncelle(hedef_engine=None) -> None:
    """POS hedef hesap / iş günü valör / otomatik mahsup kolonları (tekrar güvenli)."""
    eng = hedef_engine if hedef_engine is not None else engine
    if eng is None:
        return
    banka_tablo = "banka_kartlari"
    if inspect(eng).has_table(banka_tablo):
        banka_sutunlar = {s["name"] for s in inspect(eng).get_columns(banka_tablo)}
        # PG: BOOLEAN DEFAULT FALSE/TRUE; SQLite da kabul eder
        banka_eklenecekler = {
            "pos_hedef_hesap_turu": "VARCHAR(20) DEFAULT 'MEVDUAT'",
            "pos_aktarim_hesap_id": "INTEGER",
            "pos_valor_is_gunu": "BOOLEAN DEFAULT TRUE",
            "pos_otomatik_mahsup": "BOOLEAN DEFAULT FALSE",
            "pos_aktarim_yontemi": "VARCHAR(20) DEFAULT 'MANUEL'",
            "pos_otomatik_baslangic": "DATE",
        }
        for alan, tip in banka_eklenecekler.items():
            if alan not in banka_sutunlar:
                with eng.begin() as connection:
                    connection.execute(text(f'ALTER TABLE "{banka_tablo}" ADD COLUMN "{alan}" {tip}'))

    valor_tablo = "pos_valor_kayitlari"
    if not inspect(eng).has_table(valor_tablo):
        return
    valor_sutunlar = {s["name"] for s in inspect(eng).get_columns(valor_tablo)}
    valor_eklenecekler = {
        "hedef_hesap_id": "INTEGER",
        "gercek_yatis_tarihi": "DATE",
        "gercek_yatis_tutari": "NUMERIC(18, 2)",
        "aktarim_belge_no": "VARCHAR(120)",
        "valor_gun": "INTEGER",
        "diger_kesinti": "NUMERIC(18, 2) DEFAULT 0",
        "aktarim_yontemi": "VARCHAR(20)",
        "otomatik_aktarim_engel": "BOOLEAN DEFAULT FALSE",
        "banka_teyidi": "BOOLEAN DEFAULT FALSE",
        "banka_teyidi_tarihi": "DATE",
        "banka_teyidi_notu": "VARCHAR(500)",
        "banka_teyidi_kullanici": "VARCHAR(120)",
        "kapanis_turu": "VARCHAR(40)",
        "kapanis_dayanak": "VARCHAR(500)",
        "kapanis_zaman": "TIMESTAMP",
        "kapanis_kullanici": "VARCHAR(120)",
        "eslesen_banka_hareket_idler": "VARCHAR(250)",
    }
    for alan, tip in valor_eklenecekler.items():
        if alan not in valor_sutunlar:
            with eng.begin() as connection:
                connection.execute(text(f'ALTER TABLE "{valor_tablo}" ADD COLUMN "{alan}" {tip}'))
    valor_sutunlar = {s["name"] for s in inspect(eng).get_columns(valor_tablo)}
    if "hedef_hesap_id" in valor_sutunlar:
        with eng.begin() as connection:
            connection.execute(
                text(
                    f'UPDATE "{valor_tablo}" SET "hedef_hesap_id" = "kmh_hesap_id" '
                    'WHERE "hedef_hesap_id" IS NULL'
                )
            )
    # Değişiklik geçmişi tablosu
    if not inspect(eng).has_table("pos_valor_degisiklikleri"):
        from database.models.finans import PosValorDegisiklik

        PosValorDegisiklik.__table__.create(bind=eng, checkfirst=True)


def alis_siparis_schemasini_guncelle(hedef_engine=None) -> None:
    """Alış siparişi kolonları — aktif firma (şirket) DB motorunda, tekrar güvenli.

    Splash bootstrap çoğu zaman varsayılan muhasebe.db üzerinde koşar; firma seçiminden
    sonra ``firma_db_ac`` ile şirket DB'sine geçilir. Bu yüzden ``valor_gun`` vb. kolonlar
    şirket DB'sinde ayrıca uygulanmalıdır.
    """
    hedef = hedef_engine if hedef_engine is not None else engine
    if inspect(hedef).has_table("alis_siparisleri"):
        sutunlar = {sutun["name"] for sutun in inspect(hedef).get_columns("alis_siparisleri")}
        if "teslim_depo" not in sutunlar:
            with hedef.begin() as connection:
                connection.execute(text('ALTER TABLE "alis_siparisleri" ADD COLUMN "teslim_depo" VARCHAR(100)'))
        if "valor_gun" not in sutunlar:
            with hedef.begin() as connection:
                connection.execute(text('ALTER TABLE "alis_siparisleri" ADD COLUMN "valor_gun" INTEGER'))

    if inspect(hedef).has_table("alis_siparisi_satirlari"):
        as_sutunlar = {s["name"] for s in inspect(hedef).get_columns("alis_siparisi_satirlari")}
        for alan in ("iskonto_orani_2", "iskonto_orani_3"):
            if alan not in as_sutunlar:
                with hedef.begin() as connection:
                    connection.execute(
                        text(
                            f'ALTER TABLE "alis_siparisi_satirlari" '
                            f'ADD COLUMN "{alan}" NUMERIC(7, 2) DEFAULT 0 NOT NULL'
                        )
                    )
    alis_irsaliye_schemasini_guncelle(hedef)


def alis_irsaliye_schemasini_guncelle(hedef_engine=None) -> None:
    """Alış irsaliyesi eksik kolonları — veri kaybetmeden, tekrar güvenli ALTER."""
    hedef = hedef_engine if hedef_engine is not None else getattr(company_db, "_engine", None) or engine
    if hedef is None or not inspect(hedef).has_table("alis_irsaliyeleri"):
        return
    ai_sutunlar = {s["name"] for s in inspect(hedef).get_columns("alis_irsaliyeleri")}
    ai_eklenecekler = {
        "giris_depo": "VARCHAR(100)",
        "harici_irsaliye_no": "VARCHAR(50)",
        "harici_irsaliye_tarihi": "DATE",
        "teslim_adresi": "VARCHAR(500)",
        "teslim_il": "VARCHAR(50)",
        "teslim_ilce": "VARCHAR(50)",
        "planlanan_teslim": "DATE",
        "teslim_kisi": "VARCHAR(100)",
        "teslim_telefon": "VARCHAR(30)",
        "sevkiyat_yontemi": "VARCHAR(50)",
        "nakliyeci": "VARCHAR(100)",
        "arac_plaka": "VARCHAR(20)",
        "sofor_adi": "VARCHAR(100)",
        "sofor_telefon": "VARCHAR(30)",
        "takip_no": "VARCHAR(50)",
    }
    eksik_ai = {a: t for a, t in ai_eklenecekler.items() if a not in ai_sutunlar}
    if eksik_ai:
        with hedef.begin() as connection:
            for alan, tip in eksik_ai.items():
                connection.execute(text(f'ALTER TABLE "alis_irsaliyeleri" ADD COLUMN "{alan}" {tip}'))
    from database.modul_sema import eksik_kolonlari_ekle

    eksik_kolonlari_ekle(
        hedef,
        "alis_irsaliyesi_satirlari",
        {
            "fiyat_bekleniyor": "BOOLEAN DEFAULT FALSE NOT NULL",
            "stok_girildi": "BOOLEAN DEFAULT FALSE NOT NULL",
            "lot_girisi": "VARCHAR(100)",
            "maliyet_kesin": "BOOLEAN DEFAULT FALSE NOT NULL",
            "iskonto_orani_2": "NUMERIC(7, 2) DEFAULT 0 NOT NULL",
            "iskonto_orani_3": "NUMERIC(7, 2) DEFAULT 0 NOT NULL",
        },
    )
    eksik_kolonlari_ekle(
        hedef,
        "stok_lotlari",
        {
            "maliyet_bekleniyor": "BOOLEAN DEFAULT FALSE NOT NULL",
            "gecici_birim_maliyet": "NUMERIC(18, 4) DEFAULT 0 NOT NULL",
            "irsaliye_satiri_id": "INTEGER",
            "maliyet_fatura_satiri_id": "INTEGER",
        },
    )


def cari_kart_schemasini_guncelle() -> None:
    """Eksik cari alanlarını mevcut SQLite tablosuna veri kaybetmeden ekler."""
    from database.models.firma import Firma
    from database.models.sube import Sube
    from database.sube_service import SubeService

    Sube.__table__.create(bind=engine, checkfirst=True)
    with get_session() as session:
        firma_ids = [int(firma_id) for firma_id in session.scalars(select(Firma.id))]
    if len(firma_ids) > 1:
        raise RuntimeError(
            "Şube migrationı durduruldu: aynı operasyon veritabanında birden fazla firma var; "
            "eski evrakların hangi firmaya ait olduğu güvenle belirlenemiyor."
        )
    merkez_id = None
    if firma_ids:
        merkez_id = int(SubeService.merkez_hazirla(firma_ids[0]).id)
    evrak_tablolari = (
        "satis_teklifleri", "satis_siparisleri", "alis_siparisleri",
        "satis_irsaliyeleri", "alis_irsaliyeleri", "satis_faturalari",
        "alis_faturalari", "satis_iade_faturalari", "alis_iade_faturalari",
        "finans_hareketleri", "gider_fisleri", "kasa_makbuzlari",
        "muhasebe_fisleri", "stok_hareketleri", "depo_transfer_fisleri",
        "stok_sayim_fisleri",
    )
    for tablo in evrak_tablolari:
        if not inspect(engine).has_table(tablo):
            continue
        sutunlar = {s["name"] for s in inspect(engine).get_columns(tablo)}
        with engine.begin() as connection:
            if "sube_id" not in sutunlar:
                connection.execute(text(f'ALTER TABLE "{tablo}" ADD COLUMN "sube_id" INTEGER'))
            if merkez_id is not None:
                connection.execute(
                    text(f'UPDATE "{tablo}" SET "sube_id" = :merkez WHERE "sube_id" IS NULL'),
                    {"merkez": merkez_id},
                )

    if inspect(engine).has_table("depo_transfer_fisleri"):
        sutunlar = {s["name"] for s in inspect(engine).get_columns("depo_transfer_fisleri")}
        if "giris_sube_id" not in sutunlar:
            with engine.begin() as connection:
                connection.execute(
                    text('ALTER TABLE "depo_transfer_fisleri" ADD COLUMN "giris_sube_id" INTEGER')
                )
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_depo_transfer_fisleri_giris_sube_id "
                        "ON depo_transfer_fisleri (giris_sube_id)"
                    )
                )

    kasa_makbuz_schemasini_guncelle(engine)
    kasa_banka_istek_schemasini_hazirla(engine)
    try:
        from database.kayit_kaynagi import schema_hazirla as _kaynak_sema

        _kaynak_sema(engine)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("kayit kaynagi schema")
    try:
        from database.satis_lot_service import schema_hazirla as _lot_sema

        _lot_sema(engine)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("satis lot schema")
    banka_dekont_schemasini_hazirla(engine)
    try:
        from database.fatura_kart_odeme_service import schema_hazirla as _kk_fatura_sema

        _kk_fatura_sema(engine)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("kredi karti fatura odeme schema")

    tablo = "cari_kartlar"
    mevcut_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(tablo)}
    eklenecekler = {
        "vergi_dairesi": "VARCHAR(100)",
        "vergi_numarasi": "VARCHAR(20)",
        "tc_kimlik": "VARCHAR(11)",
        "musteri_grubu": "VARCHAR(100)",
        "ozel_notlar": "VARCHAR(1000)",
        "uyari_notu": "VARCHAR(1000)",
        "il": "VARCHAR(50)",
        "ilce": "VARCHAR(50)",
        "telefon2": "VARCHAR(30)",
        "telefon3": "VARCHAR(30)",
        "whatsapp": "VARCHAR(30)",
        "adres_tipi": "VARCHAR(40)",
        "adres2": "VARCHAR(500)",
        "il2": "VARCHAR(50)",
        "ilce2": "VARCHAR(50)",
        "adres_tipi2": "VARCHAR(40)",
        "adres3": "VARCHAR(500)",
        "il3": "VARCHAR(50)",
        "ilce3": "VARCHAR(50)",
        "adres_tipi3": "VARCHAR(40)",
        "satis_fiyat_listesi": "VARCHAR(100)",
        "alis_fiyat_listesi": "VARCHAR(100)",
        "acik_hesap_risk_limiti": "NUMERIC(18, 2)",
        "cek_risk_limiti": "NUMERIC(18, 2)",
        "senet_risk_limiti": "NUMERIC(18, 2)",
        "satis_vade_gunu": "INTEGER",
        "alis_vade_gunu": "INTEGER",
        "muhasebe_borclu_kodu": "VARCHAR(50)",
        "muhasebe_alacakli_kodu": "VARCHAR(50)",
        "muhasebe_satis_kodu": "VARCHAR(50)",
        "muhasebe_alis_kodu": "VARCHAR(50)",
        "muhasebe_kdv_satis_kodu": "VARCHAR(50)",
        "muhasebe_kdv_alis_kodu": "VARCHAR(50)",
        # Nullable; eski satırlar boş kalır (DEFAULT yok → backfill yok)
        "olusturma_tarihi": "TIMESTAMP",
        "kart_acilis_tarihi": "TIMESTAMP",
        "kart_acilis_dayanak": "VARCHAR(20)",
    }
    eksikler = {
        alan: tip for alan, tip in eklenecekler.items() if alan not in mevcut_sutunlar
    }
    if not eksikler:
        pass
    else:
        with engine.begin() as connection:
            for alan, tip in eksikler.items():
                connection.execute(text(f'ALTER TABLE "{tablo}" ADD COLUMN "{alan}" {tip}'))

    from database.cari_risk_service import schema_hazirla as cari_risk_schema_hazirla

    cari_risk_schema_hazirla(engine)

    from database.cari_kart_sema import schema_hazirla as cari_kart_schema_hazirla

    cari_kart_schema_hazirla(engine)
    try:
        from database.cari_silme_service import schema_hazirla as cari_silme_schema_hazirla

        cari_silme_schema_hazirla(engine)
    except Exception:
        logging.getLogger(__name__).exception("cari_kaynak_engelleri schema")

    try:
        from database.personel_sema import schema_hazirla as personel_schema_hazirla

        personel_schema_hazirla(engine)
    except Exception:
        logging.getLogger(__name__).exception("personel schema")
    try:
        from database.personel_performans_sema import schema_hazirla as personel_perf_schema

        personel_perf_schema(engine)
    except Exception:
        logging.getLogger(__name__).exception("personel_performans schema")

    # İade satırına FIFO maliyet kolonu
    iade_tablo = "satis_iade_faturasi_satirlari"
    if inspect(engine).has_table(iade_tablo):
        iade_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(iade_tablo)}
        if "fifo_birim_maliyeti" not in iade_sutunlar:
            with engine.begin() as connection:
                connection.execute(
                    text(f'ALTER TABLE "{iade_tablo}" ADD COLUMN "fifo_birim_maliyeti" NUMERIC(18, 4) DEFAULT 0 NOT NULL')
                )
        kaynak_yok_kolonlari = {
            "kaynak_yok_onay": "BOOLEAN",
            "kaynak_yok_gerekce": "VARCHAR(300)",
            "kaynak_yok_kullanici": "VARCHAR(120)",
            "kaynak_yok_tarih": "DATETIME",
        }
        eksik_iade = {a: t for a, t in kaynak_yok_kolonlari.items() if a not in iade_sutunlar}
        if eksik_iade:
            with engine.begin() as connection:
                for alan, tip in eksik_iade.items():
                    connection.execute(text(f'ALTER TABLE "{iade_tablo}" ADD COLUMN "{alan}" {tip}'))

    # Açık kalem kapatma (tahsis) kayıtları — yalnız CREATE TABLE
    from database.acik_kalem_service import AcikKalemService

    AcikKalemService.schema_hazirla(engine)

    stok_tablo = "stok_kartlari"
    if inspect(engine).has_table(stok_tablo):
        stok_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(stok_tablo)}
        stok_eklenecekler = {
            "kart_turu": "VARCHAR(50) DEFAULT 'Ticari Mal' NOT NULL",
            "aciklama": "TEXT",
            "muhasebe_stok_kodu": "VARCHAR(50)",
            "muhasebe_alis_kodu": "VARCHAR(50)",
            "muhasebe_satis_kodu": "VARCHAR(50)",
            "muhasebe_maliyet_kodu": "VARCHAR(50)",
            "muhasebe_kdv_alis_kodu": "VARCHAR(50)",
            "muhasebe_kdv_satis_kodu": "VARCHAR(50)",
            "kdv_orani": "NUMERIC(7, 2) DEFAULT 20 NOT NULL",
            "iskonto_1": "NUMERIC(8, 4) DEFAULT 0 NOT NULL",
            "iskonto_2": "NUMERIC(8, 4) DEFAULT 0 NOT NULL",
            "iskonto_3": "NUMERIC(8, 4) DEFAULT 0 NOT NULL",
            "marka": "VARCHAR(100)",
            "model": "VARCHAR(100)",
            "fonksiyon1": "VARCHAR(100)",
            "fonksiyon2": "VARCHAR(100)",
            "renk": "VARCHAR(50)",
            "agirlik": "VARCHAR(50)",
            "birim1": "VARCHAR(30)",
            "birim2": "VARCHAR(30)",
            "birim3": "VARCHAR(30)",
            "rapor_grubu": "VARCHAR(100)",
            "raf_yeri": "VARCHAR(100)",
            "raf_omru": "DATE",
            "varsayilan_goruntuleme_birim": "VARCHAR(30)",
            "varsayilan_alis_birim": "VARCHAR(30)",
            "varsayilan_satis_birim": "VARCHAR(30)",
            "birlestirildi_hedef_id": "INTEGER",
            "minimum_stok": "NUMERIC(18, 4) DEFAULT 0 NOT NULL",
            "ana_grup_id": "INTEGER",
            "tali_grup_id": "INTEGER",
            "alt_grup_id": "INTEGER",
            # Nullable; eski satırlar boş kalır (DEFAULT yok → backfill yok)
            "olusturma_tarihi": "TIMESTAMP",
            "kart_acilis_tarihi": "TIMESTAMP",
            "kart_acilis_dayanak": "VARCHAR(20)",
        }
        with engine.begin() as connection:
            for alan, tip in stok_eklenecekler.items():
                if alan not in stok_sutunlar:
                    connection.execute(text(f'ALTER TABLE "{stok_tablo}" ADD COLUMN "{alan}" {tip}'))

    # Üç seviyeli stok grupları tablosu + eski rapor_grubu → Ana Grup migration
    try:
        from database.models.stok import StokGrubu  # noqa: F401

        if not inspect(engine).has_table("stok_gruplari"):
            StokGrubu.__table__.create(bind=engine, checkfirst=True)
        from database.stok_grup_service import StokGrupService

        StokGrupService.migration_rapor_grubundan()
    except Exception:
        import logging

        logging.getLogger(__name__).exception("stok_gruplari schema/migration")

    # Toplu stok grubu eşleştirme işlem tabloları
    try:
        from database.models.stok import StokGrupTopluIslem, StokGrupTopluIslemSatiri

        if not inspect(engine).has_table("stok_grup_toplu_islemler"):
            StokGrupTopluIslem.__table__.create(bind=engine, checkfirst=True)
        if not inspect(engine).has_table("stok_grup_toplu_islem_satirlari"):
            StokGrupTopluIslemSatiri.__table__.create(bind=engine, checkfirst=True)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("stok_grup_toplu schema")

    if inspect(engine).has_table("depolar"):
        depo_sutunlar = {s["name"] for s in inspect(engine).get_columns("depolar")}
        depo_eklenecekler = {
            "kod": "VARCHAR(50)",
            "aciklama": "TEXT",
            "varsayilan": "BOOLEAN DEFAULT 0 NOT NULL",
        }
        with engine.begin() as connection:
            for alan, tip in depo_eklenecekler.items():
                if alan not in depo_sutunlar:
                    connection.execute(text(f'ALTER TABLE "depolar" ADD COLUMN "{alan}" {tip}'))
            # Eski kayıtlarda kod boşsa ad ile doldur; ANA DEPO varsayılan
            connection.execute(
                text(
                    'UPDATE "depolar" SET "kod" = upper("ad") '
                    'WHERE "kod" IS NULL OR trim("kod") = \'\''
                )
            )
            # PG boolean ≠ integer; SQLite True→1. IS TRUE her iki diyalektte güvenli.
            connection.execute(
                text(
                    'UPDATE "depolar" SET "varsayilan" = :v '
                    'WHERE upper("ad") = \'ANA DEPO\' AND NOT EXISTS ('
                    'SELECT 1 FROM "depolar" d2 WHERE d2."varsayilan" IS TRUE)'
                ),
                {"v": True},
            )

    for alis_tablo in ("alis_siparisleri", "alis_irsaliyeleri", "alis_faturalari"):
        if inspect(engine).has_table(alis_tablo):
            alis_sutunlar = {s["name"] for s in inspect(engine).get_columns(alis_tablo)}
            if "row_version" not in alis_sutunlar:
                with engine.begin() as connection:
                    connection.execute(
                        text(
                            f'ALTER TABLE "{alis_tablo}" '
                            f'ADD COLUMN "row_version" INTEGER DEFAULT 1 NOT NULL'
                        )
                    )

    birim_tablo = "stok_birimleri"
    if inspect(engine).has_table(birim_tablo):
        birim_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(birim_tablo)}
        birim_eklenecekler = {
            "referans_birim": "VARCHAR(30)",
            "referans_carpan": "NUMERIC(18, 6)",
            "fiyat_modu": "VARCHAR(20) DEFAULT 'manuel' NOT NULL",
            "alis_fiyati": "NUMERIC(18, 4)",
            "satis_1": "NUMERIC(18, 4)",
            "satis_2": "NUMERIC(18, 4)",
            "satis_3": "NUMERIC(18, 4)",
            "satis_4": "NUMERIC(18, 4)",
            "satis_5": "NUMERIC(18, 4)",
            "satis_6": "NUMERIC(18, 4)",
            "satis_7": "NUMERIC(18, 4)",
            "satis_8": "NUMERIC(18, 4)",
            "satis_9": "NUMERIC(18, 4)",
            "satis_10": "NUMERIC(18, 4)",
            "alis_kullanilabilir": "BOOLEAN DEFAULT 1 NOT NULL",
            "satis_kullanilabilir": "BOOLEAN DEFAULT 1 NOT NULL",
            "varsayilan_goruntuleme": "BOOLEAN DEFAULT 0 NOT NULL",
            "varsayilan_alis": "BOOLEAN DEFAULT 0 NOT NULL",
            "varsayilan_satis": "BOOLEAN DEFAULT 0 NOT NULL",
            "birim_barkod": "VARCHAR(100)",
            "ondalik": "INTEGER DEFAULT 0 NOT NULL",
            "aktif": "BOOLEAN DEFAULT 1 NOT NULL",
            "ifade_kaynak": "VARCHAR(30)",
            "ifade_hedef": "VARCHAR(30)",
            "ifade_carpan": "NUMERIC(18, 6)",
        }
        with engine.begin() as connection:
            for alan, tip in birim_eklenecekler.items():
                if alan not in birim_sutunlar:
                    connection.execute(text(f'ALTER TABLE "{birim_tablo}" ADD COLUMN "{alan}" {tip}'))

    barkod_tablo = "stok_barkodlari"
    if inspect(engine).has_table(barkod_tablo):
        barkod_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(barkod_tablo)}
        if "fiyat_adi" not in barkod_sutunlar:
            with engine.begin() as connection:
                connection.execute(
                    text(f'ALTER TABLE "{barkod_tablo}" ADD COLUMN "fiyat_adi" VARCHAR(100)')
                )

    for fatura_tablo in ("alis_faturalari", "satis_faturalari", "satis_iade_faturalari"):
        if inspect(engine).has_table(fatura_tablo):
            sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(fatura_tablo)}
            if "islem_saati" not in sutunlar:
                with engine.begin() as connection:
                    connection.execute(
                        text(f'ALTER TABLE "{fatura_tablo}" ADD COLUMN "islem_saati" VARCHAR(8)')
                    )

    if inspect(engine).has_table("alis_faturalari"):
        alis_f_sutunlar = {s["name"] for s in inspect(engine).get_columns("alis_faturalari")}
        if "tedarikci_fatura_no" not in alis_f_sutunlar:
            with engine.begin() as connection:
                connection.execute(
                    text('ALTER TABLE "alis_faturalari" ADD COLUMN "tedarikci_fatura_no" VARCHAR(50)')
                )
                connection.execute(
                    text(
                        'CREATE INDEX IF NOT EXISTS "ix_alis_faturalari_tedarikci_fatura_no" '
                        'ON "alis_faturalari" ("tedarikci_fatura_no")'
                    )
                )
        # Mevcut alış faturaları onaysız kalır (DEFAULT 0); hareketleri kayıtta oluşmuştur.
        for alan, tip in (
            ("onaylandi", "BOOLEAN DEFAULT 0 NOT NULL"),
            ("onay_tarihi", "DATETIME"),
            ("gelis_tarihi", "DATE"),
        ):
            if alan not in alis_f_sutunlar:
                with engine.begin() as connection:
                    connection.execute(
                        text(f'ALTER TABLE "alis_faturalari" ADD COLUMN "{alan}" {tip}')
                    )
                alis_f_sutunlar.add(alan)
        if "gelis_tarihi" in alis_f_sutunlar:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        'CREATE INDEX IF NOT EXISTS "ix_alis_faturalari_gelis_tarihi" '
                        'ON "alis_faturalari" ("gelis_tarihi")'
                    )
                )

    # Mevcut satış faturaları zaten hareket üretmiş sayılır (DEFAULT 1).
    if inspect(engine).has_table("satis_faturalari"):
        satis_sutunlar = {s["name"] for s in inspect(engine).get_columns("satis_faturalari")}
        if "onaylandi" not in satis_sutunlar:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        'ALTER TABLE "satis_faturalari" '
                        'ADD COLUMN "onaylandi" BOOLEAN DEFAULT 1 NOT NULL'
                    )
                )

    satis_satir_tablo = "satis_faturasi_satirlari"
    if inspect(engine).has_table(satis_satir_tablo):
        satir_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(satis_satir_tablo)}
        for alan in ("iskonto_orani_2", "iskonto_orani_3"):
            if alan not in satir_sutunlar:
                with engine.begin() as connection:
                    connection.execute(
                        text(
                            f'ALTER TABLE "{satis_satir_tablo}" '
                            f'ADD COLUMN "{alan}" NUMERIC(7, 2) DEFAULT 0 NOT NULL'
                        )
                    )

    alis_satir_tablo = "alis_faturasi_satirlari"
    if inspect(engine).has_table(alis_satir_tablo):
        alis_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(alis_satir_tablo)}
        for alan in ("iskonto_orani_2", "iskonto_orani_3"):
            if alan not in alis_sutunlar:
                with engine.begin() as connection:
                    connection.execute(
                        text(
                            f'ALTER TABLE "{alis_satir_tablo}" '
                            f'ADD COLUMN "{alan}" NUMERIC(7, 2) DEFAULT 0 NOT NULL'
                        )
                    )

    # Belge satırında kullanılan birim katsayısı (eski satırlar NULL kalır, değiştirilmez)
    for satir_tablo in (
        "alis_faturasi_satirlari",
        "satis_faturasi_satirlari",
        "alis_iade_faturasi_satirlari",
        "satis_iade_faturasi_satirlari",
    ):
        if inspect(engine).has_table(satir_tablo):
            sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(satir_tablo)}
            if "birim_carpani" not in sutunlar:
                with engine.begin() as connection:
                    connection.execute(
                        text(f'ALTER TABLE "{satir_tablo}" ADD COLUMN "birim_carpani" NUMERIC(18, 6)')
                    )

    # Alış iadesi: taslak/onay/iptal izi, kaynak doğrulama ve maliyet alanları (eski satırlar NULL kalır)
    alis_iade_kolonlari = {
        "alis_iade_faturalari": {
            "iade_nedeni": "VARCHAR(200)",
            "mahsup_modu": "VARCHAR(20)",
            "olusturan": "VARCHAR(120)",
            "onaylayan": "VARCHAR(120)",
            "onay_tarihi": "DATETIME",
            "iptal_eden": "VARCHAR(120)",
            "iptal_tarihi": "DATETIME",
            "iptal_nedeni": "TEXT",
            "row_version": "INTEGER DEFAULT 1",
            "kdv_kur_yontemi": "VARCHAR(20)",
            "kdv_tl_toplam": "NUMERIC(18, 2)",
        },
        "alis_iade_faturasi_satirlari": {
            "barkod": "VARCHAR(50)",
            "iskonto_orani_2": "NUMERIC(7, 2) DEFAULT 0 NOT NULL",
            "iskonto_orani_3": "NUMERIC(7, 2) DEFAULT 0 NOT NULL",
            "temel_miktar": "NUMERIC(18, 4)",
            "kaynak_durumu": "VARCHAR(20)",
            "kaynak_lot_id": "INTEGER REFERENCES stok_lotlari(id)",
            "kaynak_gerekce": "TEXT",
            "kaynak_onaylayan": "VARCHAR(120)",
            "kaynak_onay_tarihi": "DATETIME",
            "kaynak_onay_imza": "VARCHAR(200)",
            "kaynak_birim_fiyat": "NUMERIC(18, 4)",
            "kaynak_kur": "NUMERIC(18, 6)",
            "kaynak_para_birimi": "VARCHAR(3)",
            "kaynak_kur_tarihi": "DATE",
            "iade_kuru": "NUMERIC(18, 6)",
            "kur_farki_tl": "NUMERIC(18, 2)",
            "stok_maliyet_toplam": "NUMERIC(18, 2)",
            "kdv_kuru": "NUMERIC(18, 6)",
            "kdv_tl": "NUMERIC(18, 2)",
        },
    }
    for tablo, kolonlar in alis_iade_kolonlari.items():
        if not inspect(engine).has_table(tablo):
            continue
        mevcut = {sutun["name"] for sutun in inspect(engine).get_columns(tablo)}
        eksik = {a: t for a, t in kolonlar.items() if a not in mevcut}
        if eksik:
            with engine.begin() as connection:
                for alan, tip in eksik.items():
                    connection.execute(text(f'ALTER TABLE "{tablo}" ADD COLUMN "{alan}" {tip}'))
    if inspect(engine).has_table("alis_iade_kaynak_dagilimlari") is False:
        from database.models.alis_iade_faturasi import AlisIadeKaynakDagilimi

        AlisIadeKaynakDagilimi.__table__.create(engine, checkfirst=True)
    alis_iade_indeksleri = (
        ("alis_iade_faturalari", "iade_tarihi"),
        ("alis_iade_faturalari", "cari_id"),
        ("alis_iade_faturasi_satirlari", "iade_id"),
        ("alis_iade_faturasi_satirlari", "urun_kodu"),
        ("alis_iade_faturasi_satirlari", "kaynak_fatura_satiri_id"),
    )
    for tablo, alan in alis_iade_indeksleri:
        if inspect(engine).has_table(tablo):
            with engine.begin() as connection:
                connection.execute(text(f'CREATE INDEX IF NOT EXISTS "ix_{tablo}_{alan}" ON "{tablo}" ("{alan}")'))

    alis_siparis_schemasini_guncelle(engine)
    # alis_irsaliye kolonları alis_siparis_schemasini_guncelle içinde de uygulanır

    finans_hesap_schemasini_guncelle(engine)

    banka_tablo = "banka_kartlari"
    if inspect(engine).has_table(banka_tablo):
        banka_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(banka_tablo)}
        banka_eklenecekler = {
            "kk_komisyon_orani": "NUMERIC(8, 4) DEFAULT 0 NOT NULL",
            "banka_karti_komisyon_orani": "NUMERIC(8, 4) DEFAULT 0 NOT NULL",
            "pos_valor_gun": "INTEGER DEFAULT 1 NOT NULL",
            "pos_hedef_hesap_turu": "VARCHAR(20) DEFAULT 'MEVDUAT'",
            "pos_aktarim_hesap_id": "INTEGER",
            "pos_valor_is_gunu": "BOOLEAN DEFAULT TRUE",
            "pos_otomatik_mahsup": "BOOLEAN DEFAULT FALSE",
            "pos_aktarim_yontemi": "VARCHAR(20) DEFAULT 'MANUEL'",
            "pos_otomatik_baslangic": "DATE",
            "kmh_limiti": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
        }
        for alan, tip in banka_eklenecekler.items():
            if alan not in banka_sutunlar:
                with engine.begin() as connection:
                    connection.execute(text(f'ALTER TABLE "{banka_tablo}" ADD COLUMN "{alan}" {tip}'))

    valor_tablo = "pos_valor_kayitlari"
    if inspect(engine).has_table(valor_tablo):
        valor_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(valor_tablo)}
        valor_eklenecekler = {
            "taksit_sayisi": "INTEGER DEFAULT 1 NOT NULL",
            "hedef_hesap_id": "INTEGER",
            "gercek_yatis_tarihi": "DATE",
            "gercek_yatis_tutari": "NUMERIC(18, 2)",
            "aktarim_belge_no": "VARCHAR(120)",
            "valor_gun": "INTEGER",
            "diger_kesinti": "NUMERIC(18, 2) DEFAULT 0",
            "aktarim_yontemi": "VARCHAR(20)",
            "otomatik_aktarim_engel": "BOOLEAN DEFAULT FALSE",
            "banka_teyidi": "BOOLEAN DEFAULT FALSE",
            "banka_teyidi_tarihi": "DATE",
            "banka_teyidi_notu": "VARCHAR(500)",
            "banka_teyidi_kullanici": "VARCHAR(120)",
            "kapanis_turu": "VARCHAR(40)",
            "kapanis_dayanak": "VARCHAR(500)",
            "kapanis_zaman": "TIMESTAMP",
            "kapanis_kullanici": "VARCHAR(120)",
            "eslesen_banka_hareket_idler": "VARCHAR(250)",
        }
        for alan, tip in valor_eklenecekler.items():
            if alan not in valor_sutunlar:
                with engine.begin() as connection:
                    connection.execute(
                        text(f'ALTER TABLE "{valor_tablo}" ADD COLUMN "{alan}" {tip}')
                    )
        if not inspect(engine).has_table("pos_valor_degisiklikleri"):
            from database.models.finans import PosValorDegisiklik

            PosValorDegisiklik.__table__.create(bind=engine, checkfirst=True)
        valor_sutunlar = {s["name"] for s in inspect(engine).get_columns(valor_tablo)}
        if "hedef_hesap_id" in valor_sutunlar:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        f'UPDATE "{valor_tablo}" SET "hedef_hesap_id" = "kmh_hesap_id" '
                        'WHERE "hedef_hesap_id" IS NULL'
                    )
                )

    kk_tablo = "kredi_karti_tanimlari"
    if inspect(engine).has_table(kk_tablo):
        kk_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(kk_tablo)}
        kk_eklenecekler = {
            "kart_bankasi": "VARCHAR(100)",
            "kart_sahibi": "VARCHAR(100)",
            "kart_markasi": "VARCHAR(30)",
            "kart_numarasi": "VARCHAR(32)",
            "son_kullanim": "VARCHAR(7)",
            "guvenlik_kodu": "VARCHAR(4)",
            "kesimden_sonra_odeme_gun": "INTEGER",
            "para_birimi": "VARCHAR(10)",
            "bagli_hesap_id": "INTEGER",
            "odeme_hesap_id": "INTEGER",
            "tatil_odeme_kurali": "VARCHAR(20)",
        }
        with engine.begin() as connection:
            for alan, tip in kk_eklenecekler.items():
                if alan not in kk_sutunlar:
                    connection.execute(text(f'ALTER TABLE "{kk_tablo}" ADD COLUMN "{alan}" {tip}'))

    hizmet_tablo = "hizmet_kartlari"
    if inspect(engine).has_table(hizmet_tablo):
        hizmet_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(hizmet_tablo)}
        if "gider_sinifi" not in hizmet_sutunlar:
            with engine.begin() as connection:
                connection.execute(
                    text(f'ALTER TABLE "{hizmet_tablo}" ADD COLUMN "gider_sinifi" VARCHAR(20)')
                )
        hizmet_rapor_alanlari = {
            "rapor_ana_grup": "VARCHAR(40)",
            "rapor_alt_grup": "VARCHAR(40)",
            "sonuc_yeri": "VARCHAR(5)",
            "maliyet_davranisi": "VARCHAR(20)",
            "duzenlilik": "VARCHAR(20)",
            "dagitim_anahtar_kod": "VARCHAR(40)",
            "kaynak_sistem": "VARCHAR(40)",
            "kaynak_kimlik": "VARCHAR(80)",
            "kullanici_duzenledi": "BOOLEAN DEFAULT 0",
        }
        with engine.begin() as connection:
            for alan, tip in hizmet_rapor_alanlari.items():
                if alan not in hizmet_sutunlar:
                    connection.execute(
                        text(f'ALTER TABLE "{hizmet_tablo}" ADD COLUMN "{alan}" {tip}')
                    )
        try:
            from database.hizmet_service import HizmetService

            HizmetService.ensure_schema(engine)
        except Exception:
            pass
    try:
        from database.gider_rapor_service import GiderRaporService

        GiderRaporService.ensure_schema()
    except Exception:
        pass
    try:
        from database.butce_service import ButceService

        ButceService.ensure_schema()
    except Exception:
        pass
    try:
        from database.devir_service import DevirService

        DevirService.ensure_schema()
    except Exception:
        pass
    try:
        from database.proje_service import ProjeService

        ProjeService.ensure_schema()
    except Exception:
        pass
    try:
        from database.stok_service import StokService

        StokService.stok_hareket_indeksleri_hazirla(engine)
    except Exception:
        pass

    gider_fisi_tablo = "gider_fisleri"
    if inspect(engine).has_table(gider_fisi_tablo):
        gider_sutunlar = {sutun["name"] for sutun in inspect(engine).get_columns(gider_fisi_tablo)}
        if "hizmet_id" not in gider_sutunlar:
            with engine.begin() as connection:
                connection.execute(
                    text(f'ALTER TABLE "{gider_fisi_tablo}" ADD COLUMN "hizmet_id" INTEGER')
                )
        try:
            from database.kredi_gider_fisi_service import KrediGiderFisiService

            KrediGiderFisiService.schema_hazirla()
        except Exception:
            pass
        try:
            from database.pos_komisyon_gider_service import PosKomisyonGiderService

            PosKomisyonGiderService.schema_hazirla(engine)
        except Exception:
            pass

    doviz_schema_guncelle()
    donem_schemasini_guncelle()
    hizli_satis_schema_hazirla()
    try:
        from sqlalchemy import inspect as sa_inspect

        from database.user_audit import belge_kullanici_schema_guncelle
        from database.yuvarlama_db_yedek import yuvarlama_oncesi_db_yedekle

        # Yalnız yuvarlama kolonları eksikse migration öncesi yedek al
        try:
            eng = engine
            if eng is not None and sa_inspect(eng).has_table("satis_faturalari"):
                sutunlar = {s["name"] for s in sa_inspect(eng).get_columns("satis_faturalari")}
                if "rounding_applied" not in sutunlar or "row_version" not in sutunlar:
                    yuvarlama_oncesi_db_yedekle()
        except Exception:
            pass
        belge_kullanici_schema_guncelle()
    except Exception:
        pass
    try:
        from database.barkod_okut_service import barkod_indeksleri_guncelle

        barkod_indeksleri_guncelle()
    except Exception:
        pass
    try:
        from database.fiyat_esas_service import semayi_hazirla

        semayi_hazirla(engine)
    except Exception:
        logging.getLogger(__name__).exception("fiyat_kdv_dahil schema")
    try:
        from database.satis_iade_odeme_service import semayi_hazirla as iade_odeme_semasi

        iade_odeme_semasi(engine)
    except Exception:
        logging.getLogger(__name__).exception("satis_iade_odemeleri schema")
    try:
        from database.lot_barkod_service import LotBarkodService

        LotBarkodService.ensure_schema()
    except Exception:
        pass
    try:
        from database.uretim_service import UretimService

        UretimService.ensure_schema()
    except Exception:
        pass
    try:
        from database.aktivite_service import AktiviteService

        AktiviteService.ensure_schema()
    except Exception:
        pass
    try:
        from database.sorulan_urun_service import SorulanUrunService

        SorulanUrunService.ensure_schema()
    except Exception:
        import logging

        logging.getLogger(__name__).exception("sorulan_urun schema")
    try:
        from database.teklif_service import QuoteService

        QuoteService.schema_hazirla()
    except Exception:
        pass
    try:
        from database.satis_irsaliyesi_service import SatisIrsaliyesiService

        SatisIrsaliyesiService.schema_hazirla()
    except Exception:
        pass
    try:
        from database.satis_faturasi_service import SatisFaturasiService

        SatisFaturasiService.sevkiyat_schema_hazirla()
    except Exception:
        pass
    try:
        from database.konsinye_service import KonsinyeService

        KonsinyeService.ensure_schema()
    except Exception:
        import logging

        logging.getLogger(__name__).exception("konsinye schema (migrate)")
    try:
        from database.cari_yetkili_service import CariYetkiliService

        CariYetkiliService.schema_hazirla()
    except Exception:
        pass
    try:
        from database.invoice_scan_message_service import schema_hazirla as _scan_msg_schema

        _scan_msg_schema()
    except Exception:
        pass
    try:
        from database.odeme_sozu_service import OdemeSozuService

        OdemeSozuService.schema_hazirla(engine)
    except Exception:
        pass
    try:
        from database.haftalik_odeme_service import HaftalikOdemeService

        HaftalikOdemeService.schema_hazirla(engine)
    except Exception:
        pass
    try:
        from database.nakit_avans_service import schema_hazirla as nakit_avans_schema_hazirla

        nakit_avans_schema_hazirla(engine)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("nakit_avans schema")
    try:
        from database.kart_turu_service import KartTuruService

        KartTuruService.schema_ve_seed()
    except Exception:
        import logging

        logging.getLogger(__name__).exception("kart_turu schema/seed")
    performans_indekslerini_hazirla()


def performans_indekslerini_hazirla() -> None:
    """Listeleme/FIFO için eksik bileşik indeksler (IF NOT EXISTS; veri kaybı yok)."""
    indeksler = (
        (
            "ix_cari_islem_cari_tarih",
            "cari_islemleri",
            'CREATE INDEX IF NOT EXISTS "ix_cari_islem_cari_tarih" '
            'ON "cari_islemleri" ("cari_id", "tarih")',
        ),
        (
            "ix_satis_hareket_cari_tarih",
            "cari_satis_hareketleri",
            'CREATE INDEX IF NOT EXISTS "ix_satis_hareket_cari_tarih" '
            'ON "cari_satis_hareketleri" ("cari_id", "satis_tarihi")',
        ),
        (
            "ix_stok_hareket_stok_tarih_id",
            "stok_hareketleri",
            'CREATE INDEX IF NOT EXISTS "ix_stok_hareket_stok_tarih_id" '
            'ON "stok_hareketleri" ("stok_id", "tarih", "id")',
        ),
        (
            "ix_cari_islem_karsi_cari",
            "cari_islemleri",
            'CREATE INDEX IF NOT EXISTS "ix_cari_islem_karsi_cari" '
            'ON "cari_islemleri" ("karsi_cari_id")',
        ),
    )
    try:
        insp = inspect(engine)
    except Exception:
        return
    for _ad, tablo, sql in indeksler:
        try:
            if not insp.has_table(tablo):
                continue
            with engine.begin() as connection:
                connection.execute(text(sql))
        except Exception:
            # İndeks oluşturma başarısızsa program çalışmaya devam etsin
            pass


def db_konum_uyari_metni() -> str | None:
    """DB OneDrive/ağ/HDD riskindeyse kullanıcıya gösterilecek kısa uyarı."""
    try:
        yol = Path(DB_PATH).resolve()
    except Exception:
        return None
    metin = str(yol).lower()
    riskler = []
    if "onedrive" in metin or "dropbox" in metin or "google drive" in metin:
        riskler.append("bulut senkron klasörü (OneDrive/Dropbox vb.)")
    if metin.startswith("\\\\") or ":\\users\\public" in metin:
        riskler.append("ağ paylaşımı")
    if riskler:
        return (
            "Uyarı: Veritabanı dosyası "
            + " / ".join(riskler)
            + f" üzerinde görünüyor:\n{yol}\n\n"
            "SQLite WAL kilidi ve veri bozulması riski vardır. "
            "Tercihen yerel SSD'de %LOCALAPPDATA%\\MuhasebeProgrami\\data kullanın "
            "veya MUHASEBE_DB_DIR ortam değişkenini ayarlayın."
        )
    return None


def donem_schemasini_guncelle() -> None:
    """donemler tablosuna kapali/varsayilan kolonları (veri kaybetmeden)."""
    if not inspect(engine).has_table("donemler"):
        return
    sutunlar = {s["name"] for s in inspect(engine).get_columns("donemler")}
    eklenecekler = {
        "kapali": "BOOLEAN DEFAULT 0 NOT NULL",
        "varsayilan": "BOOLEAN DEFAULT 0 NOT NULL",
    }
    with engine.begin() as connection:
        for alan, tip in eklenecekler.items():
            if alan not in sutunlar:
                connection.execute(text(f'ALTER TABLE "donemler" ADD COLUMN "{alan}" {tip}'))


def hizli_satis_schema_hazirla() -> None:
    """Hızlı Satış bekleyen sepet tabloları (checkfirst; stok rezervasyonu yok)."""
    try:
        from database.hizli_satis_service import HizliSatisService

        HizliSatisService.schema_hazirla()
    except Exception:
        # Firma DB henüz bağlı değilse / model import gecikmesi — main.py ayrıca çağırır
        pass


def doviz_schema_guncelle() -> None:
    """Dövizli muhasebe tabloları ve kolonları (mevcut veriyi koruyarak)."""
    insp = inspect(engine)

    if not insp.has_table("doviz_kurlari"):
        from database.models.doviz import DovizKuru  # noqa: F401

        DovizKuru.__table__.create(engine, checkfirst=True)

    def _ekle(tablo: str, kolonlar: dict[str, str]) -> None:
        if not insp.has_table(tablo):
            return
        mevcut = {s["name"] for s in insp.get_columns(tablo)}
        eksik = {a: t for a, t in kolonlar.items() if a not in mevcut}
        if not eksik:
            return
        with engine.begin() as connection:
            for alan, tip in eksik.items():
                connection.execute(text(f'ALTER TABLE "{tablo}" ADD COLUMN "{alan}" {tip}'))

    fatura_doviz = {
        "para_birimi": "VARCHAR(3) DEFAULT 'TRY' NOT NULL",
        "kur": "NUMERIC(18, 6) DEFAULT 1 NOT NULL",
        "kur_tarihi": "DATE",
        "kur_turu": "VARCHAR(30) DEFAULT 'forex_selling' NOT NULL",
        "kur_kaynagi": "VARCHAR(20) DEFAULT 'TCMB' NOT NULL",
        "kur_sabitlendi": "BOOLEAN DEFAULT 0 NOT NULL",
        "borc_esasi": "VARCHAR(20) DEFAULT 'TL_SABIT' NOT NULL",
        "doviz_ara_toplam": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
        "tl_matrah": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
        "tl_kdv": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
        "tl_genel_toplam": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
        "adres_no": "INTEGER",
        "adres_tipi": "VARCHAR(40)",
        "adres_metni": "VARCHAR(500)",
    }
    _ekle("satis_faturalari", fatura_doviz)
    _ekle(
        "alis_faturalari",
        {
            k: v
            for k, v in fatura_doviz.items()
            if k not in ("borc_esasi", "adres_no", "adres_tipi", "adres_metni")
        },
    )

    satir_doviz = {
        "birim_fiyat_doviz": "NUMERIC(18, 4) DEFAULT 0 NOT NULL",
        "tl_birim_fiyat": "NUMERIC(18, 4) DEFAULT 0 NOT NULL",
        "tl_tutar": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
        "manuel_fiyat": "BOOLEAN DEFAULT 0 NOT NULL",
        "dagitima_kapali": "BOOLEAN DEFAULT 0 NOT NULL",
    }
    fon_ek_bedel = {
        "fon_ek_bedel_tutari": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
        "fon_ek_bedel_kdv": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
    }
    _ekle("satis_faturalari", fon_ek_bedel)
    _ekle("satis_iade_faturalari", fon_ek_bedel)
    _ekle("satis_faturasi_satirlari", satir_doviz)
    _ekle("satis_faturasi_satirlari", {"referans_birim_fiyat": "NUMERIC(18, 4)"})
    # HizmetKarti satırı — stok hareketi yok; maliyet aranmaz
    # PG: boolean default FALSE (0 integer mismatch)
    _hizmet_satir = {
        "hizmet_id": "INTEGER",
        "hizmet_satiri": "BOOLEAN DEFAULT FALSE NOT NULL",
    }
    _ekle("satis_faturasi_satirlari", _hizmet_satir)
    _ekle("alis_faturasi_satirlari", _hizmet_satir)
    _ekle("satis_irsaliyesi_satirlari", _hizmet_satir)
    _ekle("alis_irsaliyesi_satirlari", _hizmet_satir)
    _ekle("satis_siparisi_satirlari", {"hizmet_id": "INTEGER"})
    _ekle("alis_siparisi_satirlari", {**_hizmet_satir, "line_type": "VARCHAR(30) DEFAULT 'STOCK_PRODUCT' NOT NULL"})
    _ekle(
        "stok_fiyatlari",
        {
            "kdv_durumu": "VARCHAR(10)",
            "hesaplama_modu": "VARCHAR(20) DEFAULT 'MANUEL' NOT NULL",
            "satis_iskonto": "NUMERIC(8, 4) DEFAULT 0 NOT NULL",
        },
    )
    try:
        from database.satis_fiyat_listesi_service import SatisFiyatListesiService

        SatisFiyatListesiService._hazir_engine_id = None
        SatisFiyatListesiService.ensure_schema(engine)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("satis_fiyat_listesi schema (doviz_schema_guncelle)")
    _ekle("alis_faturasi_satirlari", {
        k: v for k, v in satir_doviz.items() if k not in ("manuel_fiyat", "dagitima_kapali")
    })
    # Alış satırında da dağıtım kilidi (varsa tablo)
    _ekle("alis_faturasi_satirlari", {"dagitima_kapali": "BOOLEAN DEFAULT 0 NOT NULL"})

    _ekle(
        "satis_faturasi_tahsilatlari",
        {
            "kur_farki": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
            "odeme_kuru": "NUMERIC(18, 6) DEFAULT 0 NOT NULL",
            "islem_saati": "VARCHAR(8)",
        },
    )
    _ekle(
        "cari_satis_hareketleri",
        {
            "para_birimi": "VARCHAR(3) DEFAULT 'TRY' NOT NULL",
            "doviz_tutari": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
            "kur": "NUMERIC(18, 6) DEFAULT 1 NOT NULL",
            "borc_esasi": "VARCHAR(20) DEFAULT 'TL_SABIT' NOT NULL",
        },
    )
    _ekle(
        "cari_islemleri",
        {
            "para_birimi": "VARCHAR(3) DEFAULT 'TRY' NOT NULL",
            "doviz_borc": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
            "doviz_alacak": "NUMERIC(18, 2) DEFAULT 0 NOT NULL",
            "kur": "NUMERIC(18, 6) DEFAULT 1 NOT NULL",
            "borc_esasi": "VARCHAR(20) DEFAULT 'TL_SABIT' NOT NULL",
            "islem_saati": "VARCHAR(8)",
        },
    )

    _ekle("hizmet_faturalari", fatura_doviz)
    _ekle("hizmet_faturasi_satirlari", satir_doviz)
    _ekle("hizmet_faturasi_satirlari", {"aciklama": "VARCHAR(500)"})
    _ekle("satis_iade_faturalari", fatura_doviz)
    _ekle("alis_iade_faturalari", {k: v for k, v in fatura_doviz.items() if k != "borc_esasi"})
    _ekle(
        "satis_iade_faturasi_satirlari",
        {"birim_fiyat_doviz": "NUMERIC(18, 4) DEFAULT 0 NOT NULL"},
    )
    _ekle(
        "alis_iade_faturasi_satirlari",
        {"birim_fiyat_doviz": "NUMERIC(18, 4) DEFAULT 0 NOT NULL"},
    )


def musteri_gruplarini_hazirla() -> None:
    from database.models.cari import MusteriGrubu

    baslangic_gruplari = (
        "PERAKENDE MÜŞTERİ",
        "ADAY MÜŞTERİ",
        "MOBİLYA ATÖLYELERİ",
        "ÜRETİCİ FABRİKALAR",
        "NALBUR",
        "TESİSATÇILAR",
        "DİĞER",
    )
    # Varsayılanlar yalnız ilk kurulumda eklenir; kullanıcının sildiği grup açılışta geri gelmez.
    with get_session() as session:
        if session.scalar(select(MusteriGrubu.id).limit(1)) is None:
            for grup_adi in baslangic_gruplari:
                session.add(MusteriGrubu(ad=grup_adi))
    perakende_cari_hazirla()


def perakende_cari_hazirla() -> None:
    """Hızlı Satış varsayılanı: PERAKENDE MÜŞTERİ cari kartı (yoksa oluşturur).

    Müşteri grubu zaten seed edilir; POS için gerçek bir cari_id gerekir.
    Yetki kontrolü yok — kurulum/seed yolu (musteri_gruplarini_hazirla ile aynı).
    """
    from database.models.cari import Cari
    from hizli_satis_musteri import (
        PERAKENDE_MUSTERI_KOD,
        PERAKENDE_MUSTERI_UNVAN,
        VARSAYILAN_FIYAT_LISTESI,
        varsayilan_cari_bul,
    )

    from database.cari_service import CariService
    from database.models.cari import MusteriGrubu

    with get_session() as session:
        if varsayilan_cari_bul(session) is not None:
            return
        grup = CariService.rol_grubu("PERAKENDE_MUSTERI", session)
        if CariService._grup_bul(session, grup) is None:
            session.add(MusteriGrubu(ad=grup))
        # Kod çakışırsa sıradaki PRK00n dene
        kod = PERAKENDE_MUSTERI_KOD
        for i in range(1, 100):
            aday = f"PRK{i:03d}"
            var = session.scalar(select(Cari).where(Cari.cari_kodu == aday))
            if var is None:
                kod = aday
                break
        else:
            return
        session.add(
            Cari(
                cari_kodu=kod,
                unvan=PERAKENDE_MUSTERI_UNVAN,
                cari_turu="Müşteri",
                musteri_grubu=grup,
                satis_fiyat_listesi=VARSAYILAN_FIYAT_LISTESI,
                aktif=True,
                is_deleted=False,
            )
        )


def tedarikci_odeme_polarity_duzelt() -> None:
    """Tedarikçi Ödeme satırlarını BORÇ polaritesine çeker (Evo BNC ile uyumlu).

    Yanlış native yol ödemeyi alacak yazıyordu; bakiyeyi şişiriyordu.
    Idempotent: borc>0 ve alacak=0 olan doğru satırlara dokunmaz.
    FZO uydurmaz; yalnız kesin polarite düzeltmesi yapar.
    Tahsilat satırlarına dokunmaz (tedarikçi kartındaki gerçek tahsilatlar korunur).
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE cari_islemleri
                SET borc = alacak, alacak = 0
                WHERE islem_turu = 'Ödeme'
                  AND alacak > 0
                  AND COALESCE(borc, 0) = 0
                  AND cari_id IN (
                      SELECT id FROM cari_kartlar WHERE cari_turu = 'Tedarikçi'
                  )
                """
            )
        )
