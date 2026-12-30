"""Mobil API başlatma ve yönetim komutları."""
from __future__ import annotations

import argparse
import json
import logging
import os
import ssl
import sys
import threading
import time
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
if str(KOK) not in sys.path:
    sys.path.insert(0, str(KOK))


def ayar_oku(yol):
    return json.loads(Path(yol).read_text(encoding="utf-8-sig"))


def ortam_hazirla(ayar):
    if ayar.get("ortam") == "test":
        os.environ["MUHASEBE_BAGLANTI_KIPI"] = "yerel_sqlite"
        os.environ["MUHASEBE_DB_DIR"] = str(Path(ayar["durum_klasoru"]) / "veri")
    elif ayar.get("veri_klasoru"):
        os.environ["MUHASEBE_DB_DIR"] = str(ayar["veri_klasoru"])


def sertifika_uret(klasor: Path, adlar: list[str]):
    import datetime
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

    klasor.mkdir(parents=True, exist_ok=True)
    if (klasor / "sunucu.pem").exists():
        raise SystemExit("Sertifika zaten var; mevcut sertifika korunuyor.")
    simdi = datetime.datetime.now(datetime.timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_ad = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Cin Muhasebe Mobil Yerel CA")])
    ca = (
        x509.CertificateBuilder().subject_name(ca_ad).issuer_name(ca_ad)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(simdi - datetime.timedelta(minutes=5))
        .not_valid_after(simdi + datetime.timedelta(days=1825))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                     content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False,
                                     encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    san = []
    for a in dict.fromkeys(adlar):
        try:
            san.append(x509.IPAddress(ipaddress.ip_address(a)))
        except ValueError:
            san.append(x509.DNSName(a))
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, adlar[0])]))
        .issuer_name(ca_ad).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(simdi - datetime.timedelta(minutes=5))
        .not_valid_after(simdi + datetime.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    (klasor / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (klasor / "sunucu.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (klasor / "sunucu.key").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    # CA özel anahtarı saklanmaz; yeni sertifika gerektiğinde yeni CA üretilir.


def canli_sertifika_dogrula(ayar, sunucu_tls):
    """Canlı sertifikayı güven deposu ve sunucu adıyla doğrular."""
    if ayar.get("ortam") == "test":
        return
    from urllib.parse import urlsplit

    u = urlsplit(ayar.get("genel_adres") or "")
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        raise RuntimeError("Canlı mobil servis için geçerli HTTPS adresi gerekli.")
    istemci_tls = ssl.create_default_context()
    istemci_tls.minimum_version = ssl.TLSVersion.TLSv1_2
    ci, co = ssl.MemoryBIO(), ssl.MemoryBIO()
    si, so = ssl.MemoryBIO(), ssl.MemoryBIO()
    istemci = istemci_tls.wrap_bio(ci, co, server_hostname=u.hostname)
    sunucu = sunucu_tls.wrap_bio(si, so, server_side=True)
    bitti = [False, False]
    try:
        for _ in range(100):
            for i, nesne in enumerate((istemci, sunucu)):
                if not bitti[i]:
                    try:
                        nesne.do_handshake()
                        bitti[i] = True
                    except ssl.SSLWantReadError:
                        pass
            veri = co.read()
            if veri:
                si.write(veri)
            veri = so.read()
            if veri:
                ci.write(veri)
            if all(bitti):
                return
        raise RuntimeError("Canlı HTTPS sertifikası doğrulanamadı.")
    except ssl.SSLError as exc:
        neden = getattr(exc, "verify_message", None) or type(exc).__name__
        raise RuntimeError(
            f"Canlı HTTPS sertifikası doğrulanamadı ({u.hostname}): {neden}. "
            "Güvenilir ve sunucu adına uygun bir sertifika yükleyin."
        ) from exc


def olustur(ayar):
    from sqlalchemy import create_engine
    from database import database as db
    from database.baglanti_modu import ayari_yukle
    from database.engine_factory import firma_engine_olustur, sistem_engine_olustur
    from mobil.sunucu import Uygulama, salt_okunur_yap

    test = ayar.get("ortam") == "test"
    bag = ayari_yukle()
    if test:
        if bag.ag_mi:
            raise RuntimeError("Test ortamı PostgreSQL kullanamaz.")
        isaret = Path(ayar["durum_klasoru"]) / "TEST_ORTAMI"
        if not isaret.is_file():
            raise RuntimeError("Test ortamı işareti yok.")
    else:
        if not ayar.get("firmalar"):
            raise RuntimeError("Canlı serviste izin verilen firmalar belirtilmelidir.")
        beklenen = ayar.get("beklenen_firma_db")
        if bag.ag_mi and beklenen and bag.postgres.firma_db != beklenen:
            raise RuntimeError("Bağlantı ayarı beklenen firma veritabanıyla eşleşmiyor.")

    if bag.ag_mi:
        from mobil.baglanti import BAGLANTI_ZAMAN_ASIMI

        # İlk şema kontrolü de süresiz beklemesin.
        os.environ.setdefault("PGCONNECT_TIMEOUT", str(BAGLANTI_ZAMAN_ASIMI))
        sistem = sistem_engine_olustur(bag, sqlite_path=db.SYSTEM_DB_PATH)
    else:
        p = Path(ayar.get("sistem_db") or db.SYSTEM_DB_PATH)
        if not p.is_file():
            raise RuntimeError("Sistem veritabanı bulunamadı.")
        sistem = create_engine(f"sqlite:///{p.as_posix()}", connect_args={"check_same_thread": False, "timeout": 30})

    def firma_ac(f):
        ham = str(f["db"] or "")
        if bag.ag_mi:
            from database.company_database import _pg_db_adi_coz

            if not (ham.startswith("pg:") or ham.startswith("postgresql")):
                raise RuntimeError("Firma PostgreSQL veritabanı tanımlı değil.")
            ad = _pg_db_adi_coz(ham, None)
            izinli_db = ayar.get("izinli_veritabanlari")
            if not izinli_db or ad not in izinli_db:
                raise RuntimeError("Firma veritabanı mobil servis için izinli değil.")
            eng = firma_engine_olustur(bag, firma_db=ad)
        else:
            p = db.firma_db_yolu_coz(ham)
            if p is None or not Path(p).is_file():
                raise RuntimeError("Firma veritabanı bulunamadı.")
            if test:
                kok = Path(ayar["durum_klasoru"]).resolve()
                if kok not in Path(p).resolve().parents:
                    raise RuntimeError("Test veritabanı test klasörünün dışında.")
            eng = create_engine(f"sqlite:///{Path(p).as_posix()}",
                                connect_args={"check_same_thread": False, "timeout": 30})
            from sqlalchemy import event

            @event.listens_for(eng, "connect")
            def _pragma(c, _):
                cur = c.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.execute("PRAGMA busy_timeout=30000")
                cur.close()
        if not ayar.get("yazma", False):
            salt_okunur_yap(eng)
        return eng

    if not test:
        # Sistem kullanıcı veritabanına mobil servis yazmaz.
        salt_okunur_yap(sistem)
    return Uygulama(ayar, sistem, firma_ac)


def _firma_motorlari(app):
    from sqlalchemy import select
    from database.system.models import Company

    with app.Sistem() as s:
        izinli = {str(x) for x in (app.ayar.get("firmalar") or [])}
        firmalar = [
            {"id": f.id, "uid": f.firma_uid, "kod": f.firma_kodu, "ad": f.unvan, "db": f.db_path}
            for f in s.scalars(select(Company).where(Company.aktif.is_(True)))
            if not izinli or str(f.firma_uid) in izinli or str(f.firma_kodu) in izinli
        ]
    for f in firmalar:
        yield f, app.firma_ac(f)


def main():
    p = argparse.ArgumentParser(description="Cin Muhasebe mobil API")
    p.add_argument("komut", choices=["test-hazirla", "baslat", "durdur", "bakim", "devam",
                                     "sema", "nesil-yenile", "eslestirme", "mfa", "cihaz-engeli-kaldir", "sertifika"])
    p.add_argument("--ayar", required=True)
    p.add_argument("--kullanici", type=int)
    p.add_argument("--cihaz")
    p.add_argument("--ad", action="append")
    p.add_argument("--onay", default="")
    a = p.parse_args()

    if a.komut == "test-hazirla":
        from mobil.demo import hazirla
        hazirla(Path(a.ayar))
        return

    ayar = ayar_oku(a.ayar)
    durum = Path(ayar["durum_klasoru"])
    durum.mkdir(parents=True, exist_ok=True)
    if a.komut in ("durdur", "bakim", "devam"):
        if a.komut == "durdur":
            (durum / "durdur").write_text("1", encoding="ascii")
        elif a.komut == "bakim":
            (durum / "bakim").write_text("1", encoding="ascii")
        else:
            (durum / "bakim").unlink(missing_ok=True)
        print("Komut iletildi:", a.komut)
        return
    if a.komut == "sertifika":
        sertifika_uret(durum / "tls", a.ad or ["localhost", "127.0.0.1"])
        print("Sertifika oluşturuldu:", durum / "tls")
        return

    ortam_hazirla(ayar)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[logging.FileHandler(durum / "mobil.log", encoding="utf-8")]
        + ([logging.StreamHandler()] if sys.stderr is not None else []),
    )
    if not ayar.get("etkin", False):
        raise SystemExit("Mobil servis yapılandırmada kapalı.")

    from sqlalchemy import text

    app = None
    for deneme in range(6):
        try:
            app = olustur(ayar)
            with app.sistem.connect() as c:
                c.execute(text("SELECT 1"))
            break
        except Exception as exc:
            logging.getLogger("mobil").warning("Başlangıç denemesi %s başarısız: %s", deneme + 1, type(exc).__name__)
            if a.komut != "baslat":
                raise
            if deneme == 5:
                from mobil.baglanti import GECICI_CIKIS, veritabani_hatasi_mi

                if veritabani_hatasi_mi(exc):
                    logging.getLogger("mobil").error("Veritabanı hazır değil; mobil servis yeniden denenecek.")
                    raise SystemExit(GECICI_CIKIS)
                raise
            time.sleep(min(30, 2 ** deneme))

    from mobil import islem

    if a.komut == "sema":
        if not app.yazma:
            raise SystemExit("Şema hazırlığı için yazma açık olmalıdır.")
        for f, eng in _firma_motorlari(app):
            islem.gecis(eng)
            print("Mobil şema hazır:", f["kod"])
        return
    if a.komut == "nesil-yenile":
        if a.onay != "GERI-YUKLEME":
            raise SystemExit("Geri yükleme sonrası --onay GERI-YUKLEME gerekir.")
        for f, eng in _firma_motorlari(app):
            islem.nesil_yenile(eng)
            print("Veri nesli yenilendi:", f["kod"])
        with app._db() as c:
            c.execute("UPDATE oturumlar SET iptal=1")
        return
    if a.komut == "eslestirme":
        kod = app.eslestirme_olustur()
        adres = (ayar.get("genel_adres") or "").rstrip("/")
        if not adres.startswith("https://"):
            raise SystemExit("HTTPS genel_adres gerekli.")
        from urllib.parse import quote
        baglanti = f"{adres}/#eslestir={quote(kod)}"
        from reportlab.graphics.barcode.qr import QrCodeWidget
        from reportlab.graphics.shapes import Drawing
        from reportlab.graphics import renderSVG

        qr = QrCodeWidget(baglanti)
        x1, y1, x2, y2 = qr.getBounds()
        d = Drawing(240, 240, transform=[240 / (x2 - x1), 0, 0, 240 / (y2 - y1), 0, 0])
        d.add(qr)
        hedef = durum / "eslestirme.svg"
        renderSVG.drawToFile(d, str(hedef))
        print("5 dakika geçerli eşleştirme QR kodu:", hedef)
        return
    if a.komut == "mfa":
        if not a.kullanici:
            raise SystemExit("--kullanici gerekli.")
        gizli = app.mfa_ekle(a.kullanici)
        hedef = durum / f"mfa-kurulum-{a.kullanici}.txt"
        hedef.write_text(f"otpauth://totp/CinMuhasebe:{a.kullanici}?secret={gizli}&issuer=CinMuhasebe\n", encoding="utf-8")
        print("Doğrulama uygulamasına eklenecek dosya:", hedef)
        print("Kurulumdan sonra bu dosyayı silin.")
        return
    if a.komut == "cihaz-engeli-kaldir":
        with app._db() as c:
            c.execute("DELETE FROM engelli_cihazlar WHERE cihaz_id=?", (a.cihaz or "",))
        print("Cihaz engeli kaldırıldı.")
        return

    from mobil.baglanti import GECICI_CIKIS, dinleme_adresi
    from mobil.sunucu import Sunucu

    host = dinleme_adresi(ayar)
    if host is None:
        logging.getLogger("mobil").error(
            "Dinleme adresi %s hazır değil (%s). Bağlantı gelince yeniden denenecek.",
            ayar.get("host"), ayar.get("vpn") or "yerel ağ")
        raise SystemExit(GECICI_CIKIS)
    port = int(ayar.get("port") or 8443)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        tls.load_cert_chain(ayar["sertifika"], ayar["ozel_anahtar"])
        canli_sertifika_dogrula(ayar, tls)
    except Exception as exc:
        logging.getLogger("mobil").error("TLS sertifikası yüklenemedi: %s", exc)
        raise
    son_sertifika = [Path(ayar["sertifika"]).stat().st_mtime_ns]

    def sertifika_yenile():
        try:
            zaman = Path(ayar["sertifika"]).stat().st_mtime_ns
            if zaman != son_sertifika[0]:
                yeni = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                yeni.minimum_version = ssl.TLSVersion.TLSv1_2
                yeni.load_cert_chain(ayar["sertifika"], ayar["ozel_anahtar"])
                canli_sertifika_dogrula(ayar, yeni)
                from cryptography import x509 as _x
                c = _x.load_pem_x509_certificate(Path(ayar["sertifika"]).read_bytes())
                ayar["_sertifika_son"] = c.not_valid_after_utc.isoformat()
                sunucu_ref[0].tls = yeni
                son_sertifika[0] = zaman
        except Exception:
            logging.getLogger("mobil").error("Yenilenen TLS sertifikası yüklenemedi.")

    sunucu_ref = [None]
    from cryptography import x509
    cert = x509.load_pem_x509_certificate(Path(ayar["sertifika"]).read_bytes())
    ayar["_sertifika_son"] = cert.not_valid_after_utc.isoformat()

    (durum / "durdur").unlink(missing_ok=True)
    try:
        sunucu = Sunucu((host, port), app, tls)
    except OSError as exc:
        logging.getLogger("mobil").error("%s:%s dinlenemedi: %s", host, port, exc)
        raise SystemExit(GECICI_CIKIS)
    sunucu_ref[0] = sunucu
    sunucu.tls_kontrol = sertifika_yenile
    (durum / "servis.pid").write_text(str(os.getpid()), encoding="ascii")

    def izle():
        while True:
            if (durum / "durdur").exists():
                sunucu.shutdown()
                return
            time.sleep(0.5)

    threading.Thread(target=izle, daemon=True).start()
    logging.getLogger("mobil").info("Mobil API başladı: https://%s:%s", host, port)
    try:
        sunucu.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        with app.kilit:
            sunucu.server_close()
        (durum / "servis.pid").unlink(missing_ok=True)
        (durum / "durdur").unlink(missing_ok=True)
        logging.getLogger("mobil").info("Mobil API durdu.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logging.getLogger("mobil").error("Mobil servis beklenmedik şekilde kapandı: %s", type(exc).__name__)
        raise
