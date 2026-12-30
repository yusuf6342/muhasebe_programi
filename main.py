from database import database as db

from database.database import (
    Base,
    cari_kart_schemasini_guncelle,
    musteri_gruplarini_hazirla,
    sistem_altyapisini_baslat,
    tedarikci_odeme_polarity_duzelt,
)

# Modelleri sisteme tanıtıyoruz
from database.models.firma import Firma
from database.models.donem import Donem
from database.models.sube import Sube  # noqa: F401
from database.models.cari import Cari, CariIslem, CariYetkili, SatisHareketi  # noqa: F401
from database.models.kart_turu import KartAltTuru, KartAnaTuru  # noqa: F401 — create_all / sema_eksikleri
from database.models.satis_siparisi import SatisSiparisi, SatisSiparisiSatiri, SatisSiparisiTahsilati
from database.models.satis_teklifi import SatisTeklifi, SatisTeklifiSatiri  # noqa: F401
from database.models.satis_irsaliyesi import SatisIrsaliyesi, SatisIrsaliyesiSatiri
from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri, SatisFaturasiTahsilati
from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeFaturasiSatiri
from database.models.alis_siparisi import AlisSiparisi, AlisSiparisiSatiri, AlisSiparisiOdemesi
from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri
from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
from database.models.alis_iade_faturasi import AlisIadeFaturasi, AlisIadeFaturasiSatiri
from database.models.stok import (
    Depo,
    DepoTransferFisi,
    DepoTransferFisiSatiri,
    StokBarkod,
    StokBirim,
    StokFiyati,
    StokFiyatGecmisi,
    StokGrubu,
    StokGrupTopluIslem,
    StokGrupTopluIslemSatiri,
    StokHareketi,
    StokKarti,
    StokLotu,
    StokPaketBilesen,
    StokPaketUretim,
    StokResmi,
    StokSecenek,
)
from database.models.finans import (
    FinansHareketi,
    FinansHesabi,
    BankaKarti,
    BankAccountMatchRule,  # noqa: F401 — create_all
    PosValorKaydi,
    PosTaksitKomisyon,
    KrediKartiTanimi,
    KrediKartiOdeme,
    KrediKartiOdemeTaksit,
    KrediKartiEkstre,
    KrediKartiEkstreOdeme,
    BankaKredisi,
    BankaKrediTaksit,
    BankaKrediOdeme,
    BankaKrediIslemGunlugu,
    BankaKrediPlanVersiyon,
    GiderFisi,
    KasaMakbuzu,
    KasaMakbuzSatiri,
)
from database.models.hizmet import HizmetKarti, HizmetHareketi
from database.models.hizmet_faturasi import HizmetFaturasi, HizmetFaturasiSatiri
from database.models.kk_cekimi import KkCekimi
from database.models.cek_senet import CekSenetEvrak, CekSenetHareket
from database.models.deleted_record import DeletedRecordLog  # noqa: F401
from database.models.doviz import DovizKuru
from database.models.stok_uyari import StokIhtiyac, StokUyariAyari  # noqa: F401
from database.models.fon import (  # noqa: F401
    Fon,
    FonBelgeOrani,
    FonHareketi,
    FonOranGecmisi,
    FonParaHareketi,
    StokFonOrani,
)
from database.models.genel_muhasebe import (
    HesapPlani,
    MuhasebeFisi,
    MuhasebeFisiSatiri,
    MuhasebeHesapEsleme,
    MuhasebeIslemGecmisi,
)
from excel_aktarim.models import (  # noqa: F401
    ImportBatch,
    ImportChange,
    ImportMapping,
    ImportRow,
)

from database.stok_service import StokService
from database.finans_service import FinansService
from app import MuhasebeApp


_ORNEK_VERI_ISTENDI = False


def test_ilk_acilis_sor(parent) -> bool | None:
    """Test kurulumu ilk açılışı: True=örnek veri, False=boş firma, None=çık."""
    from tkinter import messagebox

    from branding import APP_NAME

    return messagebox.askyesnocancel(
        f"{APP_NAME} — Test Kurulumu",
        "Bu bilgisayarda ilk açılış: gerçek firma verisi yok ve yüklenmeyecek.\n\n"
        f"Boş bir «{db.TEST_FIRMA_UNVAN}» oluşturulacak.\n"
        f"Veri klasörü: {db.DB_DIR}\n\n"
        "Ekranları denemek için birkaç örnek müşteri ve ürün eklensin mi?\n"
        "(Hepsi adında «ÖRNEK VERİ» yazar, kodları ORN- ile başlar.)\n\n"
        "Evet = örnek verili test firması\n"
        "Hayır = tamamen boş test firması\n"
        "İptal = programdan çık",
        parent=parent,
    )


def baslatma_adimlari(progress) -> None:
    """Veritabanı ve servis hazırlığı — splash ilerleme geri çağrısı ile."""
    from database.acil_asama_log import asama, oturum_baslat

    oturum_baslat()
    asama("baslatma_adimlari: sistem altyapısı")
    progress(5, "Sistem altyapısı başlatılıyor...")
    print("Sistem altyapısı başlatılıyor (system.db)...")
    sistem_bilgi = sistem_altyapisini_baslat()
    asama(f"sistem_altyapisi bitti company={sistem_bilgi.get('company_db')}")
    print(f"Sistem DB: {sistem_bilgi.get('system_db')}")
    print(f"Aktif firma DB: {sistem_bilgi.get('company_db')}")

    gecis = sistem_bilgi.get("gecis") or {}
    if gecis.get("yedek_alindi"):
        print("Geçiş yedeği:", gecis.get("yedek_yolu"))
    for m in gecis.get("mesajlar") or []:
        print("Geçiş:", m)

    if sistem_bilgi.get("admin_olusturuldu"):
        print(
            "İlk yönetici oluşturuldu. Parola dosyası:",
            sistem_bilgi.get("ilk_parola_dosyasi"),
        )

    progress(20, "Veritabanı güncellemesi denetleniyor...")
    from database.baglanti_modu import ayari_yukle
    from database.gecis_guvenligi import guvenli_gecis, sema_eksikleri
    from database.muhasebelestirme_service import MuhasebelestirmeService

    db_yolu = MuhasebelestirmeService._db_yolu()
    asama("sema_eksikleri denetimi")
    eksikler = sema_eksikleri(db.engine, Base.metadata)
    ag_mi = ayari_yukle().ag_mi
    # gecis_gerekli_mi sqlite_master kullanır — PG'de patlar
    gerekli = bool(eksikler) or (
        False if ag_mi else MuhasebelestirmeService.gecis_gerekli_mi()
    )
    asama(f"gecis gerekli={gerekli} eksik={len(eksikler)} ornek={eksikler[:5]}")
    yedek = None
    if ag_mi:
        # PG/LAN: SQLite dosya yedeği geçersiz (pg: yolunu ezmez / asılı kalmaz)
        if gerekli:
            print("Açılış geçişi (PG, yedeksiz şema):", ", ".join(eksikler[:10]) or "ayar")
            progress(22, "PostgreSQL şema güncellemesi...")
            asama("guvenli_gecis PG sema (sqlite yedek atlandi)")
            _sema_adimlari(progress)
        asama("guvenli_gecis bitti")
    else:
        if gerekli:
            print("Açılış geçişi gerekli:", ", ".join(eksikler[:10]) or "muhasebeleştirme ayarları")
            progress(22, "Güncelleme öncesi veritabanı yedeği alınıyor...")
            asama("guvenli_gecis yedek+sema basliyor")
        _, yedek = guvenli_gecis(
            db_yolu,
            lambda: _sema_adimlari(progress),
            gerekli=gerekli,
            etiket="acilis_gecisi",
            baglantilari_kapat=MuhasebelestirmeService._baglantilari_kapat,
        )
        asama("guvenli_gecis bitti")
    if yedek:
        print("Açılış geçişi öncesi doğrulanmış yedek:", yedek.yol)

    # Ayrı MetaData tabloları sema_eksikleri ile görülmez; tam geçiş atlanınca da eklenir.
    try:
        from database.modul_sema import ek_tablolari_hazirla

        asama(f"ek tablolar={ek_tablolari_hazirla(db.engine)}")
    except Exception as e:
        print("Ek tablo şema uyarısı:", e)
        asama(f"ek tablolar hata={type(e).__name__}")

    # Tam geçiş atlanmış olsa bile kart türü/grup tabloları firma DB'de oluşsun
    try:
        from database.kart_turu_service import KartTuruService

        asama("KartTuruService.schema_ve_seed")
        KartTuruService.schema_ve_seed()
    except Exception as e:
        print("Kart türü şema uyarısı:", e)

    kalan = sema_eksikleri(db.engine, Base.metadata)
    asama(f"sema sonrasi kalan_eksik={len(kalan)} {kalan[:5]}")
    progress(90, "Arayüz hazırlanıyor...")
    print("Tablolar başarıyla oluşturuldu!")
    print(f"Veritabanı: {db.engine.url}")
    asama("baslatma_adimlari TAMAM")


def _sema_adimlari(progress) -> None:
    """Firma veritabanı şema/geçiş adımları (yedek güvencesi ``baslatma_adimlari``nda)."""
    progress(25, "Veritabanı tabloları oluşturuluyor...")
    print("Veritabanı tabloları oluşturuluyor...")
    Base.metadata.create_all(db.engine)

    progress(40, "Şemalar güncelleniyor...")
    # Eski firma DB'lerinde is_deleted kolonları yok; perakende cari hazırlığı bu kolonları sorgular
    try:
        from database.deleted_record_service import AuditDeleteService

        AuditDeleteService.schema_hazirla()
    except Exception as e:
        print("Silinen kayıtlar şema uyarısı:", e)
    cari_kart_schemasini_guncelle()
    musteri_gruplarini_hazirla()
    try:
        from database.satis_fiyat_listesi_service import SatisFiyatListesiService

        SatisFiyatListesiService.ensure_schema()
    except Exception as e:
        print("Satış fiyat listesi şema uyarısı:", e)

    progress(55, "Stok ve finans hazırlanıyor...")
    StokService.varsayilanlari_hazirla()
    FinansService.varsayilanlari_hazirla()

    if _ORNEK_VERI_ISTENDI:
        progress(62, "Örnek veri ekleniyor...")
        try:
            from database.ornek_veri import ornek_veri_ekle

            print("Örnek veri:", ornek_veri_ekle())
        except Exception as e:
            print("Örnek veri eklenemedi:", e)

    progress(70, "Genel muhasebe kontrol ediliyor...")
    try:
        from database.muhasebe_service import MuhasebeService

        MuhasebeService.schema_hazirla()
    except Exception as e:
        print("Genel muhasebe şema uyarısı:", e)
    from database.muhasebelestirme_service import MuhasebelestirmeService

    MuhasebelestirmeService.schema_hazirla()
    from database.gider_kart_odeme_service import schema_hazirla as gider_kart_schema_hazirla

    gider_kart_schema_hazirla(db.engine)

    try:
        from database.kredi_karti_ekstre_service import KrediKartiEkstreService

        KrediKartiEkstreService.schema_hazirla()
    except Exception as e:
        print("Kredi kartı ekstre şema uyarısı:", e)

    # create_all mevcut tablolara kolon eklemez; eksik soft-ALTER (her açılışta tam yedek döngüsünü keser)
    try:
        from sqlalchemy import inspect, text

        insp = inspect(db.engine)
        if insp.has_table("personel_calisma_donemleri"):
            mevcut = {c["name"] for c in insp.get_columns("personel_calisma_donemleri")}
            eklenecek = {
                "gorev_id": "INTEGER",
                "sube_id": "INTEGER",
            }
            eksik = {a: t for a, t in eklenecek.items() if a not in mevcut}
            if eksik:
                with db.engine.begin() as conn:
                    for alan, tip in eksik.items():
                        conn.execute(
                            text(
                                f'ALTER TABLE "personel_calisma_donemleri" '
                                f'ADD COLUMN "{alan}" {tip}'
                            )
                        )
    except Exception as e:
        print("Personel çalışma dönemi şema uyarısı:", e)

    progress(80, "Çek/senet ve denetim hazırlanıyor...")
    try:
        from database.cek_senet_service import CekSenetService

        CekSenetService.schema_hazirla()
    except Exception as e:
        print("Çek/Senet şema uyarısı:", e)

    try:
        from database.deleted_record_service import AuditDeleteService

        AuditDeleteService.schema_hazirla()
    except Exception as e:
        print("Silinen kayıtlar şema uyarısı:", e)

    try:
        from database.servis_sistem.error_log_service import ErrorLogService

        ErrorLogService.schema_hazirla()
    except Exception as e:
        print("Servis sistem şema uyarısı:", e)

    try:
        from database.hizli_satis_service import HizliSatisService

        HizliSatisService.schema_hazirla()
    except Exception as e:
        print("Hızlı Satış bekleyen şema uyarısı:", e)

    try:
        from database.banka_kredi_service import BankaKrediService

        BankaKrediService.schema_hazirla()
    except Exception as e:
        print("Banka kredileri şema uyarısı:", e)


def main():
    import sys
    import threading
    import traceback
    from tkinter import messagebox

    from branding import (
        APP_NAME,
        install_toplevel_icon_hook,
        set_windows_app_user_model_id,
        setup_branding_logging,
    )

    setup_branding_logging()
    set_windows_app_user_model_id()
    install_toplevel_icon_hook()

    print(f"Veri klasörü: {db.veri_konumu_ozeti()}")
    global _ORNEK_VERI_ISTENDI
    ilk_test_acilisi = (
        db.TEST_KURULUMU and not db.SYSTEM_DB_ONCEDEN_VAR and not db.MUHASEBE_DB_ONCEDEN_VAR
    )
    if "--gunluk-faiz" in sys.argv:
        from database.gunluk_faiz_service import GunlukFaizService

        def _cli_progress(pct, msg):
            print(f"[{pct:.0f}%] {msg}", flush=True)

        baslatma_adimlari(_cli_progress)
        sonuc = GunlukFaizService.otomatik_acilis_calistir(sessiz=False)
        print("Günlük faiz:", sonuc, flush=True)
        sys.exit(0 if sonuc.get("yapildi") or sonuc.get("adet", 0) >= 0 else 1)
    if "--sync-tcmb-rates" in sys.argv:
        from datetime import date, datetime

        from database.doviz_service import DovizService

        def _arg_tarih(bayrak: str, varsayilan: date) -> date:
            if bayrak not in sys.argv:
                return varsayilan
            i = sys.argv.index(bayrak)
            if i + 1 >= len(sys.argv):
                raise SystemExit(f"{bayrak} için YYYY-MM-DD gerekli")
            return datetime.strptime(sys.argv[i + 1], "%Y-%m-%d").date()

        bas = _arg_tarih("--from", date(2025, 1, 1))
        bit = _arg_tarih("--to", date.today())

        def _ilerleme(sira, toplam, mesaj):
            print(f"[{sira}/{toplam}] {mesaj}", flush=True)

        print(f"TCMB aralık: {bas} → {bit} (yalnız eksik)")
        sonuc = DovizService.eksik_gunleri_tamamla(bas, bit, ilerleme_cb=_ilerleme)
        print(
            f"Tamam: başarı={sonuc['basari']} atlandı={sonuc['atlandi']} hata={sonuc['hata']}",
            flush=True,
        )
        sys.exit(1 if sonuc["hata"] and not sonuc["basari"] else 0)
    if "--ekran-testi" in sys.argv:
        from ekran_testi import calistir

        i = sys.argv.index("--ekran-testi")
        rapor = sys.argv[i + 1] if len(sys.argv) > i + 1 else "ekran_testi_raporu.txt"
        _ORNEK_VERI_ISTENDI = ilk_test_acilisi
        sys.exit(calistir(rapor, baslatma_adimlari, kayit_dene="--kayit-dene" in sys.argv))
    if ilk_test_acilisi:
        import tkinter as tk

        gecici = tk.Tk()
        gecici.withdraw()
        try:
            secim = test_ilk_acilis_sor(gecici)
        except tk.TclError:
            secim = None
        finally:
            try:
                gecici.destroy()
            except tk.TclError:
                pass
        if secim is None:
            return
        _ORNEK_VERI_ISTENDI = bool(secim)
    veri_uyarisi = db.baslangic_veri_uyarisi()
    if veri_uyarisi:
        import tkinter as tk

        gecici = tk.Tk()
        gecici.withdraw()
        try:
            devam = messagebox.askyesno(APP_NAME, veri_uyarisi, icon="warning", parent=gecici)
        except tk.TclError:
            devam = False
        finally:
            try:
                gecici.destroy()
            except tk.TclError:
                pass
        if not devam:
            return

    from database.engine_factory import AgBaglantiHatasi
    from database.gecis_guvenligi import GecisHatasi, GecisYedekHatasi

    while True:
        try:
            app = MuhasebeApp(startup_bootstrap=baslatma_adimlari)
            break
        except (GecisYedekHatasi, GecisHatasi) as exc:
            traceback.print_exc()
            if isinstance(exc, GecisHatasi) and not exc.geri_yuklendi:
                messagebox.showerror(APP_NAME, str(exc))
                return
            if not messagebox.askretrycancel(APP_NAME, str(exc), icon="error"):
                return
        except AgBaglantiHatasi as exc:
            traceback.print_exc()
            if not _ag_baglanti_hatasinda_ayarla(exc):
                return
        except Exception as exc:
            traceback.print_exc()
            try:
                messagebox.showerror(
                    APP_NAME,
                    f"Program başlatılırken bir hata oluştu:\n\n{exc}",
                )
            except Exception:
                print("Başlatma hatası:", exc)
            return

    if not getattr(app, "_cin_basarili", False):
        return

    def _arka_plan_bakim():
        try:
            tedarikci_odeme_polarity_duzelt()
        except Exception:
            pass
        try:
            from database.doviz_service import DovizService

            DovizService.otomatik_gunluk_cek(sessiz=True)
        except Exception:
            pass
        try:
            from database.gunluk_faiz_service import GunlukFaizService

            GunlukFaizService.otomatik_acilis_calistir(sessiz=True)
        except Exception:
            pass
        # Açılışta vadesi gelen taksit işleme yapılmaz (mali evrak çoğalmaz).
        # Planlı taksitler KK hareket/ekstre görünümünde salt okunur birleşir.

    threading.Thread(target=_arka_plan_bakim, daemon=True).start()

    try:
        from database.database import DB_PATH, db_konum_uyari_metni

        uyari = db_konum_uyari_metni()
        if uyari:
            messagebox.showwarning(APP_NAME, uyari)
        else:
            # Bilgi amaçlı: konum LOCALAPPDATA ise sessiz; aksi halde log
            print(f"Veritabanı konumu: {DB_PATH}")
    except Exception:
        pass

    app.mainloop()


def _ag_baglanti_hatasinda_ayarla(exc: BaseException) -> bool:
    """LAN/PG bağlantı veya parola hatasında yerel bağlantı ekranını aç; True=yeniden dene."""
    import tkinter as tk
    from tkinter import messagebox

    from baglanti_ayari_ui import baglanti_ayari_ac
    from branding import APP_NAME
    from database.baglanti_modu import postgres_parola_durum

    durum = postgres_parola_durum()
    parola_eksik = "parola" in str(exc).lower() and not durum.get("ok")
    mesaj = (
        f"{exc}\n\n"
        f"Parola kaynağı: env={durum.get('env_var')} keyring={durum.get('keyring_var')} "
        f"backend={durum.get('keyring_backend') or '-'}"
    )
    if durum.get("keyring_hata"):
        mesaj += f"\nKeyring okuma: {durum['keyring_hata']}"
    mesaj += (
        "\n\nBağlantı ayarlarından sunucu bilgisi ve PostgreSQL parolasını girin.\n"
        "Parola değeri günlüğe yazılmaz; Windows güvenli deposuna kaydedilir."
        if parola_eksik
        else "\n\nBağlantı ayarlarını kontrol edin (sunucu / parola)."
    )
    gecici = tk.Tk()
    gecici.withdraw()
    try:
        messagebox.showerror(APP_NAME, mesaj, parent=gecici)
        sonuc = baglanti_ayari_ac(gecici)
    except tk.TclError:
        return False
    finally:
        try:
            gecici.destroy()
        except tk.TclError:
            pass
    return sonuc is not None


def _self_test_tz() -> int:
    """Frozen/onedir: ZoneInfo('Europe/Istanbul') + tzdata dosya varlığı (geliştirme Python'sız)."""
    import sys
    from datetime import datetime
    from pathlib import Path
    from zoneinfo import ZoneInfo

    z = ZoneInfo("Europe/Istanbul")
    now = datetime.now(z)
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            base = Path(meipass)
        else:
            base = Path(sys.executable).resolve().parent / "_internal"
        istanbul = base / "tzdata" / "zoneinfo" / "Europe" / "Istanbul"
        if not istanbul.is_file():
            print(f"FAIL missing tzdata file: {istanbul}")
            return 2
        print(f"OK file={istanbul}")
    print(f"OK Europe/Istanbul utcoffset={now.utcoffset()} now={now.isoformat()}")
    return 0


def _self_test_keyring() -> int:
    """Frozen/onedir: keyring backend + parola varlığı (değer yazılmaz)."""
    from database.baglanti_modu import ayar_dosya_yolu, ayari_yukle, postgres_parola_durum

    ayar = ayari_yukle()
    yol = ayar_dosya_yolu()
    durum = postgres_parola_durum()
    print(f"baglanti_dosya={yol} exists={yol.is_file()}")
    print(f"kipi={ayar.kipi} host={ayar.postgres.host} firma={ayar.postgres.firma_db}")
    print(
        f"parola_env={durum['env_var']} parola_keyring={durum['keyring_var']} "
        f"backend={durum['keyring_backend'] or '-'} ok={durum['ok']}"
    )
    if durum.get("keyring_hata"):
        print(f"keyring_hata={durum['keyring_hata']}")
        return 2
    if ayar.ag_mi and not durum["ok"]:
        print("FAIL: yerel ağ kipinde parola yok")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    import sys

    if "--self-test-tz" in sys.argv:
        raise SystemExit(_self_test_tz())
    if "--self-test-keyring" in sys.argv:
        raise SystemExit(_self_test_keyring())
    main()
