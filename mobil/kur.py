"""Ana makinede mobil servis yapılandırması. Parolaları kopyalamaz."""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import shutil
import socket
import subprocess
import uuid
from datetime import datetime
from pathlib import Path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--baglanti", required=True)
    p.add_argument("--durum", required=True)
    p.add_argument("--firma", required=True, help="Firma kodu")
    p.add_argument("--veritabani", required=True)
    p.add_argument("--adres", default="", help="Tailscale DNS adı veya yerel IP")
    p.add_argument("--tailscale", action="store_true")
    p.add_argument("--port", type=int, default=8443)
    p.add_argument("--yazma", action="store_true")
    a = p.parse_args()

    kok = Path(__file__).resolve().parents[1]
    bag = json.loads(Path(a.baglanti).read_text(encoding="utf-8-sig"))
    if bag.get("kipi") != "yerel_ag_postgres":
        raise SystemExit("Bağlantı PostgreSQL yerel ağ kipinde değil.")
    pg = bag["postgres"]
    if pg.get("firma_db") != a.veritabani:
        raise SystemExit("Bağlantıdaki firma veritabanı beklenen veritabanıyla eşleşmiyor.")
    host = pg["host"]
    yerel = {"127.0.0.1", "::1", "localhost"}
    for info in socket.getaddrinfo(socket.gethostname(), None):
        yerel.add(info[4][0])
    if os.name == "nt":
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-NetIPAddress | Select-Object -ExpandProperty IPAddress"],
            capture_output=True, text=True, check=True)
        yerel.update(x.strip() for x in r.stdout.splitlines() if x.strip())
    adresler = {x[4][0] for x in socket.getaddrinfo(host, int(pg.get("port") or 5432))}
    if not (adresler & yerel):
        raise SystemExit(f"Bu bilgisayar ({socket.gethostname()}) veritabanının bulunduğu ana makine değil: {host}")
    if pg.get("sslmode") != "verify-full":
        raise SystemExit("PostgreSQL bağlantısı verify-full olmalıdır.")

    durum = Path(a.durum).resolve()
    durum.mkdir(parents=True, exist_ok=True)
    hedef_bag = kok / "baglanti_ayari.json"
    if hedef_bag.exists():
        mevcut = json.loads(hedef_bag.read_text(encoding="utf-8-sig"))
        if mevcut.get("postgres", {}).get("firma_db") != a.veritabani:
            raise SystemExit("Servis klasöründeki mevcut bağlantı farklı bir veritabanına ait.")
    if Path(a.baglanti).resolve() != hedef_bag:
        shutil.copy2(a.baglanti, hedef_bag)

    from mobil.__main__ import olustur, sertifika_uret
    from sqlalchemy import select, text

    ayar_yolu = durum / "ayar.json"
    eski = json.loads(ayar_yolu.read_text(encoding="utf-8-sig")) if ayar_yolu.exists() else {}
    if eski:
        shutil.copy2(ayar_yolu, durum / f"ayar.onceki.{datetime.now():%Y%m%d_%H%M%S}.json")

    ad = a.adres.strip()
    if not ad:
        raise SystemExit("--adres gerekli.")
    tls = durum / "tls"
    tls.mkdir(exist_ok=True)
    if a.tailscale:
        ts = shutil.which("tailscale") or str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe")
        subprocess.run([ts, "cert", "--cert-file", str(tls / "sunucu.pem"),
                        "--key-file", str(tls / "sunucu.key"), ad], check=True)
    elif not (tls / "sunucu.pem").exists():
        sertifika_uret(tls, list(dict.fromkeys([ad, host, "localhost", "127.0.0.1"])))

    ayar = {
        **eski,
        "etkin": True, "ortam": "uretim",
        "ortam_kimligi": eski.get("ortam_kimligi") or "uretim-" + uuid.uuid4().hex,
        "durum_klasoru": str(durum),
        "yazma": bool(a.yazma),
        "host": "0.0.0.0" if not a.tailscale else ad,
        "port": a.port,
        "genel_adres": f"https://{ad}:{a.port}",
        "sertifika": str(tls / "sunucu.pem"),
        "ozel_anahtar": str(tls / "sunucu.key"),
        "firmalar": [a.firma],
        "beklenen_firma_db": a.veritabani,
        "izinli_veritabanlari": [a.veritabani],
        "vpn": "Tailscale" if a.tailscale else "",
        "tailscale_ad": ad if a.tailscale else "",
        "indir_klasoru": str(durum / "indir"),
    }
    if a.tailscale:
        ts = shutil.which("tailscale") or str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe")
        st = json.loads(subprocess.run([ts, "status", "--json"], capture_output=True, text=True, check=True).stdout)
        ipler = st.get("Self", {}).get("TailscaleIPs") or []
        ipv4 = [x for x in ipler if ipaddress.ip_address(x).version == 4]
        if not ipv4:
            raise SystemExit("Tailscale IPv4 adresi bulunamadı.")
        ayar["host"] = ipv4[0]

    import ssl
    from mobil.__main__ import canli_sertifika_dogrula

    tls_kontrol = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls_kontrol.minimum_version = ssl.TLSVersion.TLSv1_2
    tls_kontrol.load_cert_chain(ayar["sertifika"], ayar["ozel_anahtar"])
    try:
        canli_sertifika_dogrula(ayar, tls_kontrol)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc

    # Önce salt okunur doğrulama.
    kontrol = dict(ayar, yazma=False)
    app = olustur(kontrol)
    from database.system.models import Company
    with app.Sistem() as s:
        f = s.scalar(select(Company).where(Company.firma_kodu == a.firma, Company.aktif.is_(True)))
        if f is None:
            raise SystemExit("Aktif firma bulunamadı.")
        firma = {"id": f.id, "uid": f.firma_uid, "kod": f.firma_kodu, "ad": f.unvan, "db": f.db_path}
    eng = app.firma_ac(firma)
    with eng.connect() as c:
        ad_db = c.execute(text("SELECT current_database()")).scalar()
    if ad_db != a.veritabani:
        raise SystemExit("Firma kaydı beklenen veritabanına bağlı değil.")
    ayar["firmalar"] = [firma["uid"]]

    if a.yazma:
        # Her yazma etkinleştirmesinden önce yeni ve doğrulanmış yedek al.
        from database.baglanti_modu import postgres_parola_al

        adaylar = sorted(Path(os.environ.get("ProgramFiles", r"C:\Program Files")).glob("PostgreSQL/*/bin/pg_dump.exe"), reverse=True)
        dump = shutil.which("pg_dump") or (str(adaylar[0]) if adaylar else None)
        if not dump:
            raise SystemExit("pg_dump bulunamadı; yazma etkinleştirilmedi.")
        yedek = durum / "yedekler" / datetime.now().strftime("%Y%m%d_%H%M%S")
        yedek.mkdir(parents=True)
        env = dict(os.environ)
        env["PGPASSWORD"] = postgres_parola_al()
        env["PGSSLMODE"] = "verify-full"
        env["PGSSLROOTCERT"] = str(Path(os.environ["APPDATA"]) / "postgresql" / "root.crt")
        for dbname in (pg["sistem_db"], a.veritabani):
            dosya = yedek / f"{dbname}.dump"
            subprocess.run([dump, "-h", host, "-p", str(pg.get("port") or 5432), "-U", pg["kullanici"],
                            "-d", dbname, "-Fc", "-f", str(dosya)], env=env, check=True)
            restore = str(Path(dump).with_name("pg_restore.exe"))
            subprocess.run([restore, "--list", str(dosya)], stdout=subprocess.DEVNULL, check=True)
        yazan = olustur(ayar)
        from mobil import islem
        islem.gecis(yazan.firma_ac(firma))

    ayar_yolu.write_text(json.dumps(ayar, ensure_ascii=False, indent=2), encoding="utf-8")
    (durum / "indir").mkdir(exist_ok=True)
    print(json.dumps({"makine": socket.gethostname(), "firma": firma["kod"], "veritabani": a.veritabani,
                      "adres": ayar["genel_adres"], "yazma": ayar["yazma"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
