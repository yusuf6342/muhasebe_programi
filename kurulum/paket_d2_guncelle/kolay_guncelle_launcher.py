# -*- coding: utf-8 -*-
"""USB / paket kökünden çift tıklanan kolay güncelleme başlatıcı (Python hedefte gerekmez)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _kok() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _paket_bul(kok: Path) -> Path | None:
    adaylar = [
        kok / "SonGuncelleme" / "paket",
        kok,
        kok / "paket",
    ]
    for p in adaylar:
        ps1 = p / "kurulum" / "00_D2_GUNCELLE.ps1"
        exe = p / "CinMuhasebe" / "CinMuhasebe.exe"
        if ps1.is_file() and exe.is_file():
            return p
    return None


def main() -> int:
    rol = "AUTO"
    if len(sys.argv) > 1:
        rol = sys.argv[1].strip().upper() or "AUTO"
    if rol not in ("AUTO", "ANA", "TERMINAL1", "TERMINAL2"):
        print(f"Gecersiz rol: {rol}")
        input("Enter...")
        return 1

    kok = _kok()
    paket = _paket_bul(kok)
    if paket is None:
        print("HATA: Guncelleme paketi bulunamadi.")
        print(f"Aranan kok: {kok}")
        print("Beklenen: SonGuncelleme\\paket veya bu klasorde kurulum\\00_D2_GUNCELLE.ps1")
        input("Enter...")
        return 1

    ps1 = paket / "kurulum" / "00_D2_GUNCELLE.ps1"
    print(f"Rol={rol}")
    print(f"Paket={paket}")
    print("Uygulama aciksa kaydedip normal kapatin.")
    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(ps1),
        "-PaketKok",
        str(paket),
        "-Rol",
        rol,
    ]
    r = subprocess.run(cmd, cwd=str(paket))
    if r.returncode != 0:
        print(f"Hata kodu: {r.returncode}")
        log = Path(os.environ.get("LOCALAPPDATA", "")) / "CinMuhasebe" / "DNM_D2" / "GUNCELLEME_LOG.txt"
        print(f"Log: {log}")
    input("Enter...")
    return int(r.returncode or 0)


if __name__ == "__main__":
    raise SystemExit(main())
