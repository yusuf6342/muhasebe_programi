"""Yalnız ana makinedeki mobil API için kaynak paketi hazırlar."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import zipfile
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
HARIC = {"__pycache__", ".git", ".venv", "tests", "node_modules", "dist", "build"}


def uygun(f: Path) -> bool:
    ad = f.name.lower()
    if ad.startswith(".env") or ".env" in ad or ".bak" in ad:
        return False
    if ad in {"baglanti_ayari.json", "test_giris.json", "credentials.json"}:
        return False
    # Aktarım günlükleri ve bakiye dökümleri pakete girmez.
    if f.suffix.lower() == ".txt" and ad.startswith("_"):
        return False
    return f.suffix.lower() not in {
        ".db", ".sqlite", ".sqlite3", ".key", ".jks", ".pem", ".pfx", ".p12",
        ".dump", ".log", ".pyc", ".parola",
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cikti", required=True)
    a = p.parse_args()
    hedef = Path(a.cikti).resolve()
    hedef.parent.mkdir(parents=True, exist_ok=True)
    dosyalar = set(KOK.glob("*.py"))
    for klasor in ("database", "mobil", "invoice_print", "assets", "entegrasyon", "excel_aktarim", "fatura_belge_aktarim"):
        d = KOK / klasor
        if d.is_dir():
            for f in d.rglob("*"):
                if f.is_file() and not (set(f.relative_to(KOK).parts) & HARIC):
                    if uygun(f):
                        dosyalar.add(f)
    # Kökteki diğer yerel Python paketleri.
    for init in KOK.glob("*/__init__.py"):
        d = init.parent
        if d.name in HARIC or d.name.startswith(".") or d.name in {"kurulum", "tests"}:
            continue
        for f in d.rglob("*.py"):
            if not (set(f.relative_to(KOK).parts) & HARIC):
                dosyalar.add(f)
    if (KOK / "requirements.txt").is_file():
        dosyalar.add(KOK / "requirements.txt")
    # Git dışında bırakılan yerel deneme betikleri ve dökümler pakete girmez.
    disarida = set(subprocess.run(["git", "-c", "core.quotepath=off", "ls-files", "--others", "-i", "--exclude-standard"],
                                  cwd=KOK, capture_output=True, text=True, encoding="utf-8").stdout.splitlines())
    dosyalar = {f for f in dosyalar if uygun(f) and f.relative_to(KOK).as_posix() not in disarida}
    ozet = {}
    with zipfile.ZipFile(hedef, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(dosyalar):
            ad = f.relative_to(KOK).as_posix()
            veri = f.read_bytes()
            z.writestr(ad, veri)
            ozet[ad] = hashlib.sha256(veri).hexdigest()
        rev = subprocess.run(["git", "rev-parse", "HEAD"], cwd=KOK, capture_output=True, text=True).stdout.strip()
        import sys

        if str(KOK) not in sys.path:
            sys.path.insert(0, str(KOK))
        from mobil import MIN_ISTEMCI, SURUM

        from branding import APP_VERSION

        kirli = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no", "--", "*.py", "mobil"],
                               cwd=KOK, capture_output=True, text=True).stdout.strip()
        z.writestr("MOBIL_PAKET.json", json.dumps({
            "git": rev, "yerel_degisiklikler": bool(kirli), "surum": SURUM, "uygulama_surumu": APP_VERSION,
            "min_istemci": MIN_ISTEMCI, "dosyalar": ozet,
        }, indent=2))
    print(hedef)
    print("Dosya:", len(dosyalar), "Bayt:", hedef.stat().st_size)
    print("SHA256:", hashlib.sha256(hedef.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
