"""Mobil API hata sınıflandırması ve veritabanı bağlantı dayanıklılığı."""
from __future__ import annotations

import ipaddress
import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

GECICI_CIKIS = 75
BAGLANTI_ZAMAN_ASIMI = 8


def veritabani_hatasi_mi(exc: BaseException | None) -> bool:
    from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
    from sqlalchemy.exc import TimeoutError as HavuzZamanAsimi
    from database.engine_factory import AgBaglantiHatasi

    gorulen = set()
    while exc is not None and id(exc) not in gorulen:
        gorulen.add(id(exc))
        if isinstance(exc, (OperationalError, InterfaceError, HavuzZamanAsimi, AgBaglantiHatasi)):
            return True
        if isinstance(exc, DBAPIError) and getattr(exc, "connection_invalidated", False):
            return True
        if type(exc).__module__.startswith("psycopg") and type(exc).__name__ in (
                "OperationalError", "InterfaceError", "ConnectionTimeout", "AdminShutdown"):
            return True
        exc = exc.__cause__
    return False


def hata_turu(durum: int, kod: str) -> str:
    if kod == "veritabani":
        return "veritabani"
    if kod == "bakim":
        return "bakim"
    if durum >= 500:
        return "sunucu"
    if durum in (401, 403, 429):
        return "dogrulama"
    return "istek"


def motoru_dayanikli_yap(engine) -> None:
    """Bağlantı denemesini sınırlar; kopan bağlantı sonraki istekte yeniden kurulur."""
    if engine is None or engine.dialect.name != "postgresql" or getattr(engine, "_mobil_dayanikli", False):
        return
    from sqlalchemy import event

    @event.listens_for(engine, "do_connect")
    def _baglan(_dialect, _kayit, _args, params):
        params.setdefault("connect_timeout", BAGLANTI_ZAMAN_ASIMI)
        params.setdefault("keepalives", 1)
        params.setdefault("keepalives_idle", 30)
        params.setdefault("keepalives_interval", 10)
        params.setdefault("keepalives_count", 3)
        params.setdefault("application_name", "CinMuhasebe_MobilAPI")

    engine._mobil_dayanikli = True


def havuzu_yenile(engine) -> None:
    try:
        if engine is not None:
            engine.dispose()
    except Exception:
        pass


def tailscale_exe() -> str:
    return shutil.which("tailscale") or str(
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe")


def adres_hazir_mi(host: str) -> bool:
    if host in ("0.0.0.0", "127.0.0.1", "localhost", ""):
        return True
    s = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, 0))
        return True
    except OSError:
        return False
    finally:
        s.close()


def dinleme_adresi(ayar: dict) -> str | None:
    """Dinlenecek adres. Tailscale henüz hazır değilse None döner."""
    host = ayar.get("host") or "127.0.0.1"
    if adres_hazir_mi(host):
        return host
    ad = (ayar.get("tailscale_ad") or "").strip().rstrip(".").lower()
    if not ad:
        return None
    try:
        r = subprocess.run([tailscale_exe(), "status", "--json"], capture_output=True, text=True,
                           timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        st = json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    ben = st.get("Self") or {}
    if st.get("BackendState") != "Running" or str(ben.get("DNSName") or "").rstrip(".").lower() != ad:
        return None
    for ip in ben.get("TailscaleIPs") or []:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10") and adres_hazir_mi(ip):
            return ip
    return None
