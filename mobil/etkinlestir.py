"""Mevcut mobil bağlantıyı koruyarak yedek alır ve seçilen yazma türlerini açar."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
from datetime import datetime
from pathlib import Path

TURLER = ("siparis", "satis_fatura", "alis_fatura", "alis_siparis", "tahsilat", "odeme")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ayar", required=True)
    p.add_argument("--turler", default=",".join(TURLER))
    a = p.parse_args()
    turler = [x.strip() for x in a.turler.split(",") if x.strip()]
    if not turler or any(x not in TURLER for x in turler):
        raise SystemExit("Etkinleştirilecek işlem türleri geçersiz.")
    turler = [x for x in TURLER if x in turler]

    yol = Path(a.ayar).resolve()
    ayar = json.loads(yol.read_text(encoding="utf-8-sig"))
    if not ayar.get("etkin") or ayar.get("ortam") != "uretim":
        raise SystemExit("Etkin canlı mobil servis ayarı bulunamadı.")
    beklenen = "cin_firma_dnm_d2_20260901"
    if ayar.get("beklenen_firma_db") != beklenen or ayar.get("izinli_veritabanlari") != [beklenen]:
        raise SystemExit("Mobil servis beklenen D2 veritabanına bağlı değil.")

    from mobil.__main__ import _firma_motorlari, olustur, ortam_hazirla

    ortam_hazirla(ayar)
    from sqlalchemy import text
    from database.baglanti_modu import ayari_yukle, postgres_parola_al

    bag = ayari_yukle()
    if not bag.ag_mi or bag.postgres.firma_db != beklenen:
        raise SystemExit("PostgreSQL bağlantısı beklenen firmayla eşleşmiyor.")
    kok = Path(__file__).resolve().parents[1]
    b = json.loads((kok / "baglanti_ayari.json").read_text(encoding="utf-8-sig"))["postgres"]
    if b.get("sslmode") != "verify-full":
        raise SystemExit("PostgreSQL bağlantısı verify-full olmalıdır.")
    host = b["host"]
    yerel = {"127.0.0.1", "::1", "localhost"}
    r = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-NetIPAddress | Select-Object -ExpandProperty IPAddress"],
        capture_output=True, text=True, check=True)
    yerel.update(x.strip() for x in r.stdout.splitlines())
    if not ({x[4][0] for x in socket.getaddrinfo(host, int(b.get("port") or 5432))} & yerel):
        raise SystemExit("Bu bilgisayar ana makine değil.")

    kontrol = olustur(dict(ayar, yazma=False))
    firmalar = list(_firma_motorlari(kontrol))
    if len(firmalar) != 1 or firmalar[0][0]["kod"] != "DNM_D2":
        raise SystemExit("Mobil serviste yalnız DNM_D2 firması etkin olmalıdır.")
    f, eng = firmalar[0]
    with eng.connect() as c:
        if c.execute(text("SELECT current_database()")).scalar() != beklenen:
            raise SystemExit("Firma veritabanı doğrulanamadı.")

    adaylar = sorted(Path(os.environ.get("ProgramFiles", r"C:\Program Files")).glob(
        "PostgreSQL/*/bin/pg_dump.exe"), reverse=True)
    dump = shutil.which("pg_dump") or (str(adaylar[0]) if adaylar else None)
    if not dump:
        raise SystemExit("pg_dump bulunamadı; yazma etkinleştirilmedi.")
    durum = Path(ayar["durum_klasoru"])
    yedek = durum / "yedekler" / ("alti_islem_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    yedek.mkdir(parents=True)
    shutil.copy2(yol, yedek / "ayar.json")
    env = dict(os.environ)
    env["PGPASSWORD"] = postgres_parola_al()
    env["PGSSLMODE"] = "verify-full"
    env["PGSSLROOTCERT"] = str(Path(os.environ["APPDATA"]) / "postgresql" / "root.crt")
    for dbname in (b["sistem_db"], beklenen):
        dosya = yedek / f"{dbname}.dump"
        subprocess.run([dump, "-h", host, "-p", str(b.get("port") or 5432), "-U", b["kullanici"],
                        "-d", dbname, "-Fc", "-f", str(dosya)], env=env, check=True)
        restore = str(Path(dump).with_name("pg_restore.exe"))
        subprocess.run([restore, "--list", str(dosya)], stdout=subprocess.DEVNULL, check=True)

    yeni = dict(ayar, yazma=True, yazma_turleri=turler)
    yazan = olustur(yeni)
    from mobil import islem

    islem.gecis(yazan.firma_ac(f))
    gecici = yol.with_name(yol.name + ".yeni")
    gecici.write_text(json.dumps(yeni, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(gecici, yol)
    print(json.dumps({"firma": f["kod"], "veritabani": beklenen, "yazma_turleri": turler,
                      "yedek": str(yedek)}, ensure_ascii=True))


if __name__ == "__main__":
    main()
