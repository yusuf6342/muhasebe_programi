"""Gradle gerektirmeden imzalı Android APK üretir. İmza anahtarı depo dışında saklanır."""
from __future__ import annotations

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

BURASI = Path(__file__).resolve().parent
sys.path.insert(0, str(BURASI.parents[1]))
from mobil import SURUM


def calistir(args, env=None):
    subprocess.run([str(x) for x in args], check=True, env=env)


def main():
    p = argparse.ArgumentParser()
    arac = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CinMuhasebe" / "MobilAraclar"
    p.add_argument("--sdk", default=os.environ.get("ANDROID_HOME") or str(arac / "android"))
    p.add_argument("--java", default=os.environ.get("JAVA_HOME") or "")
    p.add_argument("--adres", default="", help="Ana makinenin HTTPS adresi")
    p.add_argument("--cikti", default=str(Path(os.environ.get("LOCALAPPDATA", ".")) / "CinMuhasebe" / "MobilSurum"))
    a = p.parse_args()
    if a.adres:
        u = urlsplit(a.adres)
        if u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise SystemExit("Adres yalnız HTTPS sunucu adresi olmalıdır.")
    sdk = Path(a.sdk)
    java = Path(a.java) if a.java else next(iter(sorted((arac / "jdk").glob("*"))), Path(""))
    bt = sdk / "build-tools" / "35.0.0"
    android = sdk / "platforms" / "android-35" / "android.jar"
    win = os.name == "nt"
    ext = ".exe" if win else ""
    env = dict(os.environ)
    if str(java) not in ("", "."):
        env["JAVA_HOME"] = str(java)
        env["PATH"] = str(java / "bin") + os.pathsep + env.get("PATH", "")

    cikti = Path(a.cikti)
    cikti.mkdir(parents=True, exist_ok=True)
    imza = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CinMuhasebe" / "MobilImza"
    imza.mkdir(parents=True, exist_ok=True)
    keystore = imza / "cinmuhasebe-release.jks"
    parola = imza / "imza.parola"
    if keystore.exists() != parola.exists():
        raise SystemExit("İmza anahtarı veya parolası eksik; mevcut anahtar değiştirilmedi.")
    if not keystore.exists():
        parola.write_text(secrets.token_urlsafe(32), encoding="ascii")
    env["CIN_IMZA_PAROLA"] = parola.read_text(encoding="ascii").strip()
    keytool = java / "bin" / ("keytool" + ext)
    if not keystore.exists():
        calistir([keytool, "-genkeypair", "-keystore", keystore, "-alias", "cinmuhasebe",
                  "-keyalg", "RSA", "-keysize", "3072", "-validity", "10000",
                  "-storepass:env", "CIN_IMZA_PAROLA", "-keypass:env", "CIN_IMZA_PAROLA",
                  "-dname", "CN=Cin Muhasebe"], env)

    with tempfile.TemporaryDirectory(prefix="cin_android_") as tmp:
        t = Path(tmp)
        for d in ("res/drawable", "assets", "classes", "gen", "dex"):
            (t / d).mkdir(parents=True)
        shutil.copy2(BURASI.parent / "web" / "icon-512.png", t / "res" / "drawable" / "icon.png")
        (t / "assets" / "adres.txt").write_text(a.adres, encoding="utf-8")
        aapt = bt / ("aapt2" + ext)
        calistir([aapt, "compile", "--dir", t / "res", "-o", t / "res.zip"], env)
        calistir([aapt, "link", "-o", t / "temel.apk", "-I", android,
                  "--manifest", BURASI / "AndroidManifest.xml", "-A", t / "assets",
                  "--java", t / "gen", t / "res.zip"], env)
        kaynaklar = list(BURASI.glob("*.java")) + list((t / "gen").rglob("*.java"))
        calistir([java / "bin" / ("javac" + ext), "-encoding", "UTF-8", "-source", "8", "-target", "8",
                  "-bootclasspath", str(android) + os.pathsep + str(bt / "core-lambda-stubs.jar"),
                  "-d", t / "classes", *kaynaklar], env)
        classes = list((t / "classes").rglob("*.class"))
        d8 = [java / "bin" / ("java" + ext), "-cp", bt / "lib" / "d8.jar", "com.android.tools.r8.D8"]
        calistir([*d8, "--release", "--min-api", "26", "--lib", android, "--output", t / "dex", *classes], env)
        with zipfile.ZipFile(t / "temel.apk", "a", zipfile.ZIP_DEFLATED) as z:
            for f in (t / "dex").glob("*.dex"):
                z.write(f, f.name)
        calistir([bt / ("zipalign" + ext), "-f", "4", t / "temel.apk", t / "hizali.apk"], env)
        hedef = cikti / f"CinMuhasebe-{SURUM}.apk"
        signer = [java / "bin" / ("java" + ext), "-cp", bt / "lib" / "apksigner.jar",
                  "com.android.apksigner.ApkSignerTool"]
        calistir([*signer, "sign", "--ks", keystore, "--ks-key-alias", "cinmuhasebe",
                  "--ks-pass", "env:CIN_IMZA_PAROLA", "--key-pass", "env:CIN_IMZA_PAROLA",
                  "--out", hedef, t / "hizali.apk"], env)
        calistir([*signer, "verify", "--verbose", hedef], env)
        print("APK:", hedef)

        if a.adres:
            from reportlab.graphics.barcode import qr
            from reportlab.graphics.shapes import Drawing
            from reportlab.graphics import renderSVG

            link = a.adres.rstrip("/") + "/indir/" + hedef.name
            w = qr.QrCodeWidget(link)
            x1, y1, x2, y2 = w.getBounds()
            d = Drawing(240, 240, transform=[240 / (x2-x1), 0, 0, 240 / (y2-y1), 0, 0])
            d.add(w)
            renderSVG.drawToFile(d, str(cikti / f"CinMuhasebe-{SURUM}-QR.svg"))
            print("İndirme:", link)


if __name__ == "__main__":
    main()
