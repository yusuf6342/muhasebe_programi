"""POS hesabı satır renkleri — hesap kimliğine sabit atanır (filtre/sıra/terminal değiştirmez)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from database.session_manager import oturum

EKRAN = "pos_islemleri_renkleri"

# Talimat paleti (ilk atama sırası)
POS_RENK_PALETI = (
    {"ad": "Mavi", "zemin": "#DBEAFE", "serit": "#1D4ED8"},
    {"ad": "Yeşil", "zemin": "#DCFCE7", "serit": "#15803D"},
    {"ad": "Mor", "zemin": "#F3E8FF", "serit": "#7E22CE"},
    {"ad": "Turuncu", "zemin": "#FFEDD5", "serit": "#C2410C"},
    {"ad": "Turkuaz", "zemin": "#CCFBF1", "serit": "#0F766E"},
    {"ad": "Pembe", "zemin": "#FCE7F3", "serit": "#BE185D"},
    {"ad": "Sarı", "zemin": "#FEF9C3", "serit": "#A16207"},
    {"ad": "İndigo", "zemin": "#E0E7FF", "serit": "#4338CA"},
)

_EK_PALET = (
    {"ad": "Gri", "zemin": "#F3F4F6", "serit": "#374151"},
    {"ad": "Kiremit", "zemin": "#FEE2E2", "serit": "#B91C1C"},
    {"ad": "Zeytin", "zemin": "#ECFCCB", "serit": "#4D7C0F"},
    {"ad": "Lacivert", "zemin": "#E0F2FE", "serit": "#0369A1"},
)


def _kimlik() -> tuple[str, str]:
    firma = (getattr(oturum, "firma_kodu", None) or "varsayilan").strip() or "varsayilan"
    kullanici = (getattr(oturum, "kullanici_adi", None) or "ortak").strip() or "ortak"
    return firma, kullanici


def _dosya() -> Path:
    firma, _kul = _kimlik()
    # Renk firma bazında ortak (terminaller arası aynı); kullanıcı ayırımı yok
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MuhasebeProgrami" / "ayarlar"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"pos_renk_{firma}.json"


def renkleri_yukle() -> dict:
    """{pos_hesap_id_str: {ad, zemin, serit, sira}}"""
    p = _dosya()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def renkleri_kaydet(ayarlar: dict) -> None:
    p = _dosya()
    p.write_text(json.dumps(ayarlar, ensure_ascii=False, indent=2), encoding="utf-8")


def pos_rengi(pos_hesap_id: int, *, kaydet: bool = True) -> dict:
    """Hesap için sabit renk; yoksa sıradaki paletten ata ve sakla."""
    hid = str(int(pos_hesap_id))
    ayar = renkleri_yukle()
    if hid in ayar and isinstance(ayar[hid], dict) and ayar[hid].get("zemin"):
        return ayar[hid]
    kullanilan = len(ayar)
    palet = POS_RENK_PALETI + _EK_PALET
    sec = palet[kullanilan % len(palet)]
    kayit = {
        "ad": sec["ad"],
        "zemin": sec["zemin"],
        "serit": sec["serit"],
        "sira": kullanilan + 1,
    }
    ayar[hid] = kayit
    if kaydet:
        renkleri_kaydet(ayar)
    return kayit


def legend_satirlari(pos_hesap_idler_adlar: list[tuple[int, str]]) -> list[dict]:
    sonuc = []
    for hid, ad in pos_hesap_idler_adlar:
        r = pos_rengi(hid)
        sonuc.append({"pos_hesap_id": hid, "pos_hesap": ad, **r})
    sonuc.sort(key=lambda x: int(x.get("sira") or 0))
    return sonuc
