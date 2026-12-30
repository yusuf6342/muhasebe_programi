"""Cari bakiye özetlerindeki Valör Gün sütunu.

Cari kartındaki Açık Valör Gün ile aynı ortak hesabı salt okunur kullanır.
"""

from __future__ import annotations

import threading
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from database.database import get_session

BASLIK = "Valör Gün"
ACIKLAMA = (
    "Valör Gün: cari kartındaki Açık Valör Gün ile aynı hesap. "
    "Açık kalan her parçanın yaşı (rapor tarihi − işlem tarihi) kalan tutarla ağırlıklandırılır "
    "ve bir kez yukarı tam güne yuvarlanır."
)
YOK = "—"
HESAPLANAMADI = "— / Hesaplanamadı"
ACIK_YOK = "Valöre esas açık bakiye yok"

_kilit = threading.Lock()
_onbellek: dict[tuple, dict] = {}


def _d(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(Decimal("0.01"))


def onbellegi_temizle() -> None:
    with _kilit:
        _onbellek.clear()


def _firma() -> str:
    from database.session_manager import oturum

    from database.database import company_db

    motor = getattr(company_db, "engine", None)
    return f"{getattr(oturum, 'company_id', None)}:{getattr(oturum, 'firma_uid', None)}:{id(motor)}"


def _surum():
    try:
        from database.giris_ozet_service import degisim_sayaci

        return degisim_sayaci()
    except Exception:
        return 0


def sunum(sonuc: dict | None, bakiye, rapor_tarihi: date) -> dict:
    """Ortak hesap sonucunu sütun değerine çevirir."""
    from database.cari_ortalama_valor_service import valor_gun_tavan

    bakiye = _d(bakiye)
    temel = {"gun": None, "metin": YOK, "sebep": "", "rapor_tarihi": rapor_tarihi, "bakiye": bakiye,
             "esas_tutar": Decimal("0.00"), "haric_tutar": Decimal("0.00"), "uyari": "", "kalemler": [],
             "yon": "", "kismi": False}
    if bakiye == 0:
        temel["sebep"] = ACIK_YOK
        if sonuc and sonuc.get("acik_kalemler"):
            temel["uyari"] = sonuc.get("uyari") or "Net bakiye sıfır; açık parçalar ayrıntıda."
            temel["kalemler"] = _kalemler(sonuc, rapor_tarihi)
        return temel
    if not sonuc:
        temel.update(metin=HESAPLANAMADI, sebep="Valör hesabı yapılamadı.")
        return temel
    esas = _d(sonuc.get("valor_dahil_tutar"))
    haric = _d(sonuc.get("valor_haric_tutar"))
    temel.update(esas_tutar=esas, haric_tutar=haric, uyari=sonuc.get("uyari") or "",
                 yon=sonuc.get("valor_turu_etiket") or "", kalemler=_kalemler(sonuc, rapor_tarihi))
    beklenen = "BORC" if bakiye > 0 else "ALACAK"
    if sonuc.get("valor_turu") not in (None, beklenen):
        temel.update(metin=HESAPLANAMADI, sebep="Valör yönü bakiye yönüyle uyuşmuyor.")
        return temel
    gun = valor_gun_tavan(sonuc.get("ortalama_valor_gun"))
    if gun is None or esas <= 0:
        sebep = sonuc.get("hesaplama_sebep") or "Açık kalem bulunamadı"
        temel.update(metin=HESAPLANAMADI, sebep=temel["uyari"] or sebep)
        return temel
    temel["gun"] = gun
    temel["kismi"] = haric > 0
    temel["metin"] = f"{gun} (kısmi)" if haric > 0 else str(gun)
    return temel


def _kalemler(sonuc: dict, rapor_tarihi: date) -> list[dict]:
    from database.cari_ortalama_valor_service import _islem_tarihi

    out = []
    for k in sonuc.get("acik_kalemler") or []:
        tarih = _islem_tarihi(k)
        no = k.get("borc_belge_no") or k.get("alacak_belge_no") or k.get("belge_no") or ""
        out.append({
            "belge_no": no,
            "kalan": _d(k.get("tutar")),
            "esas_tarih": tarih,
            "gun": (rapor_tarihi - tarih).days if tarih else None,
            "tur": k.get("kalem_turu") or "",
        })
    return out


def toplu_valor_gun(bakiyeler: dict[int, Decimal], *, rapor_tarihi: date | None = None,
                    session=None, onbellek: bool = True) -> dict[int, dict]:
    """cari_id → Valör Gün sunumu. bakiyeler işaretli (borç +, alacak −)."""
    from database.cari_ortalama_valor_service import calculate_accounts_average_value_date_bulk
    from database.models.cari import Cari

    referans = rapor_tarihi or date.today()
    firma, surum = _firma(), _surum()
    sonuc: dict[int, dict] = {}
    eksik: dict[int, Decimal] = {}
    for cid, bak in bakiyeler.items():
        cid, bak = int(cid), _d(bak)
        anahtar = (firma, referans, surum, cid, bak)
        with _kilit:
            hazir = _onbellek.get(anahtar) if onbellek else None
        if hazir is not None:
            sonuc[cid] = hazir
        else:
            eksik[cid] = bak
    if not eksik:
        return sonuc

    def _hesapla(s):
        ids = list(eksik)
        cariler = []
        for i in range(0, len(ids), 800):
            cariler.extend(s.scalars(select(Cari).where(Cari.id.in_(ids[i:i + 800]))).all())
        with s.no_autoflush:
            ham = calculate_accounts_average_value_date_bulk(
                cariler, s, rapor_tarihi=referans, bakiyeler=eksik)
        return ham

    if session is None:
        with get_session() as s:
            ham = _hesapla(s)
            s.rollback()
    else:
        ham = _hesapla(session)
    yeni = {cid: sunum(ham.get(cid), bak, referans) for cid, bak in eksik.items()}
    if onbellek:
        with _kilit:
            if len(_onbellek) > 5000:
                _onbellek.clear()
            for cid, v in yeni.items():
                _onbellek[(firma, referans, surum, cid, eksik[cid])] = v
    sonuc.update(yeni)
    return sonuc


def sira_anahtari(v: dict | None) -> tuple[int, int]:
    gun = (v or {}).get("gun")
    return (1, 0) if gun is None else (0, int(gun))


def sirala(satirlar, al, *, azalan: bool = False):
    """Sayısal sıralama; hesaplanamayanlar her iki yönde sonda."""
    bilinen = [s for s in satirlar if (al(s) or {}).get("gun") is not None]
    bilinmeyen = [s for s in satirlar if (al(s) or {}).get("gun") is None]
    bilinen.sort(key=lambda s: int(al(s)["gun"]), reverse=azalan)
    return bilinen + bilinmeyen


def ayrinti_metni(v: dict | None) -> str:
    if not v:
        return "Valör Gün hesaplanıyor…"
    satirlar = [f"Valör Gün: {v['metin']}"]
    if v.get("sebep"):
        satirlar.append(v["sebep"])
    if v.get("yon"):
        satirlar.append(f"Yön: {v['yon']}")
    satirlar.append(f"Rapor tarihi: {v['rapor_tarihi']:%d.%m.%Y}")
    bak = v.get("bakiye") or Decimal("0")
    satirlar.append(f"Satır bakiyesi: {abs(bak):,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")
                    + (" (B)" if bak > 0 else " (A)" if bak < 0 else ""))
    satirlar.append(f"Valöre esas açık tutar: {v['esas_tutar']:,.2f} TL".replace(",", "X").replace(".", ",").replace("X", "."))
    if v.get("haric_tutar"):
        satirlar.append(f"Hesaba alınmayan tutar: {v['haric_tutar']:,.2f} TL".replace(",", "X").replace(".", ",").replace("X", "."))
    if v.get("uyari") and v["uyari"] != v.get("sebep"):
        satirlar.append(v["uyari"])
    return "\n".join(satirlar)
