"""K05/K06 kapıları — mali yazım öncesi zorunlu kanıt."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tools.dnm_d1.donem_sabitleri import CALISMA_KOK
from tools.dnm_d1.kaynak_kapisi import mali_yazim_izinli_mi

KOK = Path(__file__).resolve().parents[2]


class DnmD1KapıHatasi(RuntimeError):
    """Önkoşul sağlanmadan yazım denemesi."""


def manifest() -> dict[str, Any]:
    yol = KOK / CALISMA_KOK / "CALISMA_MANIFESTI.json"
    return json.loads(yol.read_text(encoding="utf-8"))


def yazim_engelleri() -> list[str]:
    ok, engeller = mali_yazim_izinli_mi()
    if ok:
        return []
    return engeller


def yazima_izin_ver_veya_dur() -> None:
    engeller = yazim_engelleri()
    if engeller:
        raise DnmD1KapıHatasi(
            "DNM D1 mali yazım engelli:\n- " + "\n- ".join(engeller)
        )


def evo_devir_kullanma() -> None:
    raise DnmD1KapıHatasi(
        "evo_devir.aktarim yalnız bakiye/devir motorudur; "
        "DNM D1 tam birinci dönem geçmişi için kullanılamaz."
    )
