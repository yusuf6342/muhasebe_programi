"""Windows görev zamanlayıcısı altında sınırlı yeniden başlatma ve sertifika yenileme."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def sertifika_yenile(ayar):
    ad = ayar.get("tailscale_ad")
    if not ad:
        return
    ts = shutil.which("tailscale") or str(
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe")
    cert = Path(ayar["sertifika"])
    key = Path(ayar["ozel_anahtar"])
    gecici_cert = cert.with_name("yenileme.pem")
    gecici_key = key.with_name("yenileme.key")
    r = subprocess.run([ts, "cert", "--cert-file", str(gecici_cert), "--key-file", str(gecici_key), ad],
                       capture_output=True, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode == 0 and gecici_cert.exists() and gecici_key.exists():
        os.replace(gecici_key, key)
        os.replace(gecici_cert, cert)


GECICI_CIKIS = 75


def gunluk(durum: Path, mesaj: str) -> None:
    yol = durum / "izleyici.log"
    try:
        if yol.exists() and yol.stat().st_size > 512 * 1024:
            os.replace(yol, yol.with_suffix(".log.1"))
        with yol.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {mesaj}\n")
    except OSError:
        pass


def bekleme_suresi(kod: int, hatalar: int) -> int | None:
    """Yeniden deneme beklemesi. Geçici ağ/veritabanı kesintisinde vazgeçilmez."""
    if kod == GECICI_CIKIS:
        return min(60, 5 * hatalar)
    if hatalar > 10:
        return None
    return min(60, 5 * hatalar)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ayar", required=True)
    a = p.parse_args()
    kok = Path(__file__).resolve().parents[1]
    ayar = json.loads(Path(a.ayar).read_text(encoding="utf-8-sig"))
    durum = Path(ayar["durum_klasoru"])
    dur = durum / "izleyici_durdur"
    dur.unlink(missing_ok=True)
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        exe = exe.with_name("python.exe")
    hatalar = 0
    gunluk(durum, "İzleyici başladı.")
    while not dur.exists():
        bas = time.time()
        proc = subprocess.Popen(
            [str(exe), "-m", "mobil", "baslat", "--ayar", a.ayar], cwd=kok,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        son_yenileme = time.time()
        while proc.poll() is None:
            if dur.exists():
                (durum / "durdur").write_text("1", encoding="ascii")
                proc.wait()  # Kabul edilmiş işlem zorla kesilmez.
                break
            if time.time() - son_yenileme > 24 * 3600:
                son_yenileme = time.time()
                try:
                    sertifika_yenile(ayar)
                except Exception:
                    pass
            time.sleep(1)
        if dur.exists() or proc.returncode == 0:
            gunluk(durum, "Mobil servis durduruldu.")
            break
        if time.time() - bas > 300:
            hatalar = 0
        hatalar += 1
        bekle = bekleme_suresi(proc.returncode, hatalar)
        if bekle is None:
            gunluk(durum, f"Mobil servis tekrar tekrar kapandı (kod {proc.returncode}); izleyici durdu.")
            break
        gunluk(durum, f"Mobil servis kapandı (kod {proc.returncode}); {bekle} sn sonra yeniden denenecek.")
        for _ in range(bekle):
            if dur.exists():
                break
            time.sleep(1)
    dur.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
