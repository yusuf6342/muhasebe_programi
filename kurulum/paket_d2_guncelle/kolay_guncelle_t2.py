# -*- coding: utf-8 -*-
import os
import subprocess
import sys
from pathlib import Path

ROL = "TERMINAL2"


def main() -> int:
    if getattr(sys, "frozen", False):
        kok = Path(sys.executable).resolve().parent
    else:
        kok = Path(__file__).resolve().parent
    adaylar = [kok / "SonGuncelleme" / "paket", kok, kok / "paket"]
    paket = None
    for p in adaylar:
        if (p / "kurulum" / "00_D2_GUNCELLE.ps1").is_file() and (
            p / "CinMuhasebe" / "CinMuhasebe.exe"
        ).is_file():
            paket = p
            break
    if paket is None:
        print("HATA: Guncelleme paketi bulunamadi.")
        print(f"Kok: {kok}")
        input("Enter...")
        return 1
    ps1 = paket / "kurulum" / "00_D2_GUNCELLE.ps1"
    print(f"Terminal 2 guncelleme\nPaket={paket}")
    print("Uygulama aciksa kaydedip normal kapatin.")
    r = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ps1),
            "-PaketKok",
            str(paket),
            "-Rol",
            ROL,
        ],
        cwd=str(paket),
    )
    if r.returncode:
        print(f"Hata: {r.returncode}")
        print(
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "CinMuhasebe"
            / "DNM_D2"
            / "GUNCELLEME_LOG.txt"
        )
    input("Enter...")
    return int(r.returncode or 0)


if __name__ == "__main__":
    raise SystemExit(main())
