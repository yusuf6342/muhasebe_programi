"""Stok sayım farkı — KULLANICI ONAYLI muhasebe (mahsup taslağı, geçici 197/397, gerekçeli sonuçlandırma).

Kurallar
- Sayımı uygulamak, rapor açmak, Excel/PDF almak muhasebe kaydı ÜRETMEZ; kaynak sayımın muhasebe durumu «Bekliyor».
- «Muhasebe Fişi Hazırla» yalnız Taslak mahsup fişi açar; kesinleştirme ayrı kullanıcı işlemidir.
- İlk kayıt (nedeni belirsiz ticari mal farkı): fazla 153 B / 397 A, noksan 197 B / 153 A (brüt, ayrı kayıtlar;
  net sıfır olsa bile atlanmaz). Hesaplar firma hesap eşleştirmesinden gelir (uydurma hesap / sahte cari yok).
- Net fark yalnız bilgidir; otomatik gelir/gider üretilmez. Gelir/gider sonucu «Farkı Sonuçlandır» ile, neden,
  belge ve hesap seçilerek, ayrı önizleme/onayla oluşur.
- Stok miktarına / FIFO'ya ikinci giriş-çıkış YAZILMAZ; kasa/banka/cari etkisi oluşmaz.
- Her kaynak/tutar yalnız bir kez: ``uq_mh_kaynak`` (kaynak_turu + kaynak_id) + sayım fişi satır kilidi.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from database.database import Base, company_db, get_session
from database.models.genel_muhasebe import HesapPlani, MuhasebeFisi
from database.models.stok_sayim import (
    SONUC_FAZLA,
    SONUC_NOKSAN,
    UYGULANMIS_DURUMLAR,
    StokSayimFisi,
    StokSayimSonuc,
)

KAYNAK_ILK = "stok_sayim"
KAYNAK_SONUC = "stok_sayim_sonuc"

_SIFIR = Decimal("0.00")

DURUM_BEKLIYOR = "BEKLIYOR"
DURUM_TASLAK = "TASLAK"
DURUM_GECICI = "GECICI"
DURUM_KISMEN = "KISMEN"
DURUM_SONUCLANDI = "SONUCLANDI"
DURUM_DISARIDA = "DISARIDA"
DURUM_YOK = "YOK"
DURUM_ETIKET = {
    DURUM_BEKLIYOR: "Bekliyor",
    DURUM_TASLAK: "Mahsup taslağı hazır",
    DURUM_GECICI: "Geçici hesaplarda (197/397)",
    DURUM_KISMEN: "Kısmen sonuçlandırıldı",
    DURUM_SONUCLANDI: "Sonuçlandırıldı",
    DURUM_DISARIDA: "Dışarıda işlendi",
    DURUM_YOK: "—",
}

NEDEN_TURLERI = (
    ("GELIR_GIDER", "Gelir / gider olarak sonuçlandır"),
    ("PERSONEL", "Personel hesabına aktar (belgeli)"),
    ("DIGER", "Diğer belgeli işlem"),
)
# Kasa / banka / cari / geçici sayım hesapları sonuçlandırmada karşı hesap OLAMAZ
_YASAK_KARSI = ("100", "101", "102", "108", "120", "121", "320", "321", "153", "197", "397", "150", "157")

DEGERLEME_NOTU = (
    "Değerleme: fazla satırlar doğrulanmış giriş maliyetiyle, eksik satırlar tüketilen FIFO katmanlarının gerçek "
    "maliyetiyle (stok alt defteri hareketleri) muhasebeye aktarılır; bilinmeyen maliyet sıfır kabul edilmez."
)

_SEMA_HAZIR: set[int] = set()
_OKUMA_HAZIR: set[int] = set()


class SayimMuhasebeBagliHatasi(ValueError):
    """Sayımın bağlı muhasebe kaydı var; kullanıcı etkiyi görüp onaylamadan değişiklik yapılmaz."""

    def __init__(self, fis_no: str, baglar: list[dict[str, Any]]):
        self.fis_no = fis_no
        self.baglar = baglar
        satirlar = "; ".join(f"{b['tur']} {b['no']} ({b['durum']}, {b['tutar']} TL)" for b in baglar[:6])
        super().__init__(
            f"{fis_no} fişine bağlı muhasebe kaydı var: {satirlar}. Değişiklik bu kayıtları iptal edip (ters kayıt) "
            "muhasebe durumunu «Bekliyor»a döndürür; onayınız gerekir."
        )


class SayimMuhasebeEslemeHatasi(ValueError):
    def __init__(self, sorunlar: list[str]):
        self.sorunlar = sorunlar
        super().__init__("Hesap eşleştirmesi eksik:\n" + "\n".join(f"• {s}" for s in sorunlar))


def _q(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"))


def schema_hazirla() -> None:
    import database.models.stok_sayim  # noqa: F401
    from database.stok_sayim_service import StokSayimService

    StokSayimService.schema_hazirla()
    eng = company_db.engine
    if eng is None or id(eng) in _SEMA_HAZIR:
        return
    Base.metadata.create_all(eng)
    try:
        from database.muhasebe_service import MuhasebeService

        MuhasebeService.schema_hazirla()
    except Exception:  # noqa: BLE001 — genel muhasebe yoksa sayım yine çalışır
        pass
    _SEMA_HAZIR.add(id(eng))


def _okuma_hazirla() -> None:
    """Salt-okunur yollar (rapor/liste): tabloları garanti eder, hesap planına YAZMAZ."""
    import database.models.stok_sayim  # noqa: F401
    from database.stok_sayim_service import StokSayimService

    StokSayimService.schema_hazirla()
    eng = company_db.engine
    if eng is None or id(eng) in _OKUMA_HAZIR:
        return
    Base.metadata.create_all(eng)
    _OKUMA_HAZIR.add(id(eng))


def _kullanici() -> str | None:
    try:
        from database.session_manager import oturum

        return (oturum.ad_soyad or oturum.kullanici_adi) or None
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------------------------------- hesaplar
def _hesaplar(session) -> tuple[dict[str, dict], list[str]]:
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M

    sonuc: dict[str, dict] = {}
    sorunlar: list[str] = []
    for anahtar in ("ticari_mallar", "sayim_fazlasi_397", "sayim_noksani_197"):
        try:
            sonuc[anahtar] = M._hesap(anahtar, session=session)
        except ValueError as hata:
            sorunlar.append(str(hata))
    return sonuc, sorunlar


def hesap_esleme_durumu() -> dict[str, Any]:
    """Ekran için: üç eşleştirmenin durumu (uygunsa hesap, değilse neden)."""
    _okuma_hazirla()
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M

    out = {}
    with get_session() as session:
        for anahtar in ("ticari_mallar", "sayim_fazlasi_397", "sayim_noksani_197"):
            try:
                h = M._hesap(anahtar, session=session)
                out[anahtar] = {"hesap": f"{h['kod']} {h['ad']}", "sorun": None}
            except ValueError as hata:
                out[anahtar] = {"hesap": None, "sorun": str(hata)}
    return out


def hesap_esleme_kaydet(anahtar: str, hesap_kodu: str) -> None:
    """Kullanıcının seçtiği ALT hesabı eşleştirmeye yazar (yeni hesap uydurmaz)."""
    from database.access import yazma_zorunlu
    from database.models.genel_muhasebe import MuhasebeHesapEsleme
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M
    from database.muhasebe_service import MuhasebeService

    if anahtar not in ("ticari_mallar", "sayim_fazlasi_397", "sayim_noksani_197"):
        raise ValueError("Geçersiz eşleştirme anahtarı.")
    yazma_zorunlu("muhasebe_fis_duzenleme", "duzenleme")
    schema_hazirla()
    with get_session() as session:
        firma_id = MuhasebeService.yerel_firma_id(session)
        h = M._hesap_kodla(hesap_kodu, "Seçilen hesap", session=session)
        e = session.scalar(
            select(MuhasebeHesapEsleme).where(
                MuhasebeHesapEsleme.firma_id == firma_id, MuhasebeHesapEsleme.anahtar == anahtar)
        )
        if e is None:
            from database.models.genel_muhasebe import ESLEME_ANAHTARLARI

            e = MuhasebeHesapEsleme(firma_id=firma_id, anahtar=anahtar, aciklama=dict(ESLEME_ANAHTARLARI)[anahtar])
            session.add(e)
        e.hesap_id = h["id"]
        e.aktif = True


def alt_hesap_adaylari(onek: str, limit: int = 80) -> list[dict]:
    """Seçim listesi için: verilen önekle başlayan fiş yazılabilir alt hesaplar."""
    from database.tdhp_hesap_plani import fis_icin_alt_hesap_mi

    _okuma_hazirla()
    with get_session() as session:
        from database.muhasebe_service import MuhasebeService

        firma_id = MuhasebeService.yerel_firma_id(session)
        satirlar = session.scalars(
            select(HesapPlani).where(
                HesapPlani.firma_id == firma_id, HesapPlani.aktif.is_(True), HesapPlani.hesap_kodu.like(f"{onek}%")
            ).order_by(HesapPlani.hesap_kodu).limit(limit * 3)
        ).all()
        return [
            {"kod": h.hesap_kodu, "ad": h.hesap_adi}
            for h in satirlar if fis_icin_alt_hesap_mi(h.hesap_kodu)
        ][:limit]


# ---------------------------------------------------------------------------------------------------- tutarlar
def _fis_kilitle(session, fis_id: int) -> StokSayimFisi:
    fis = session.scalar(select(StokSayimFisi).where(StokSayimFisi.id == int(fis_id)).with_for_update())
    if fis is None:
        raise ValueError("Sayım fişi bulunamadı.")
    return fis


def _tutarlar(session, fis: StokSayimFisi) -> dict[str, Any]:
    from database.stok_sayim_service import StokSayimService

    o = StokSayimService._hareket_ozeti(session, [fis.fis_no]).get(fis.fis_no) or {}
    return {
        "fazla": _q(o.get("giris", 0)), "noksan": _q(o.get("cikis", 0)),
        "eksik_maliyet": int(o.get("eksik", 0)), "hareket": int(o.get("hareket_sayisi", 0)),
    }


def _ilk_satirlar(h: dict[str, dict], fazla: Decimal, noksan: Decimal, fis_no: str) -> list[dict]:
    satirlar: list[dict] = []
    if fazla > 0:
        satirlar.append({"hesap_id": h["ticari_mallar"]["id"], "borc": fazla, "alacak": _SIFIR,
                         "aciklama": f"Sayım fazlası stok girişi — {fis_no}"})
        satirlar.append({"hesap_id": h["sayim_fazlasi_397"]["id"], "borc": _SIFIR, "alacak": fazla,
                         "aciklama": f"Sayım ve tesellüm fazlası — {fis_no}"})
    if noksan > 0:
        satirlar.append({"hesap_id": h["sayim_noksani_197"]["id"], "borc": noksan, "alacak": _SIFIR,
                         "aciklama": f"Sayım ve tesellüm noksanı — {fis_no}"})
        satirlar.append({"hesap_id": h["ticari_mallar"]["id"], "borc": _SIFIR, "alacak": noksan,
                         "aciklama": f"Sayım noksanı stok çıkışı — {fis_no}"})
    return satirlar


def _mahsup(session, fis_id: int) -> MuhasebeFisi | None:
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M

    mid = M.mevcut_fis_id(KAYNAK_ILK, int(fis_id), session=session)
    return session.get(MuhasebeFisi, mid) if mid else None


def _mahsup_tutarlari(f: MuhasebeFisi | None) -> tuple[Decimal, Decimal]:
    if f is None:
        return _SIFIR, _SIFIR
    fazla = sum((Decimal(str(s.alacak)) for s in f.satirlar if s.hesap_kodu.startswith("397")), _SIFIR)
    noksan = sum((Decimal(str(s.borc)) for s in f.satirlar if s.hesap_kodu.startswith("197")), _SIFIR)
    return _q(fazla), _q(noksan)


# ---------------------------------------------------------------------------------------------------- durum
def durumlar(fis_idleri) -> dict[int, dict[str, Any]]:
    """Fiş başına muhasebe durumu (tek sorguyla; liste ve özetler için)."""
    _okuma_hazirla()
    idler = sorted({int(i) for i in fis_idleri})
    sonuc: dict[int, dict[str, Any]] = {}
    if not idler:
        return sonuc
    with get_session() as session:
        fisler = {f.id: f for f in session.scalars(select(StokSayimFisi).where(StokSayimFisi.id.in_(idler))).all()}
        mahsuplar: dict[int, MuhasebeFisi] = {}
        try:
            for f in session.scalars(
                select(MuhasebeFisi).where(MuhasebeFisi.kaynak_turu == KAYNAK_ILK, MuhasebeFisi.kaynak_id.in_(idler),
                                           MuhasebeFisi.durum != "İptal")
            ).all():
                _ = f.satirlar
                mahsuplar[int(f.kaynak_id)] = f
        except Exception:  # noqa: BLE001 — genel muhasebe tabloları yok
            session.rollback()
        sonuclar: dict[int, list[StokSayimSonuc]] = {}
        for r in session.scalars(
            select(StokSayimSonuc).where(StokSayimSonuc.sayim_fis_id.in_(idler), StokSayimSonuc.durum != "İptal")
        ).all():
            sonuclar.setdefault(int(r.sayim_fis_id), []).append(r)
        for fid in idler:
            fis = fisler.get(fid)
            d = {"kod": DURUM_YOK, "etiket": DURUM_ETIKET[DURUM_YOK], "mahsup_fis_id": None, "mahsup_no": "",
                 "mahsup_durum": "", "fazla": _SIFIR, "noksan": _SIFIR, "sonuc_fazla": _SIFIR, "sonuc_noksan": _SIFIR,
                 "kalan_fazla": _SIFIR, "kalan_noksan": _SIFIR, "taslak_sonuc": 0, "manuel": False}
            if fis is None or fis.durum not in UYGULANMIS_DURUMLAR:
                sonuc[fid] = d
                continue
            m = mahsuplar.get(fid)
            d["manuel"] = bool(fis.muhasebe_islendi)
            if m is not None:
                d.update(mahsup_fis_id=int(m.id), mahsup_no=m.fis_no, mahsup_durum=m.durum)
                if m.durum == "Kesinleşmiş":
                    d["fazla"], d["noksan"] = _mahsup_tutarlari(m)
            sf = sum((_q(r.tutar) for r in sonuclar.get(fid, []) if r.taraf == SONUC_FAZLA and r.durum == "Kesinleşmiş"), _SIFIR)
            sn = sum((_q(r.tutar) for r in sonuclar.get(fid, []) if r.taraf == SONUC_NOKSAN and r.durum == "Kesinleşmiş"), _SIFIR)
            d["sonuc_fazla"], d["sonuc_noksan"] = sf, sn
            d["taslak_sonuc"] = sum(1 for r in sonuclar.get(fid, []) if r.durum == "Taslak")
            d["kalan_fazla"], d["kalan_noksan"] = max(d["fazla"] - sf, _SIFIR), max(d["noksan"] - sn, _SIFIR)
            if m is None:
                kod = DURUM_DISARIDA if fis.muhasebe_islendi else DURUM_BEKLIYOR
            elif m.durum == "Taslak":
                kod = DURUM_TASLAK
            elif d["fazla"] + d["noksan"] > 0 and d["kalan_fazla"] + d["kalan_noksan"] == 0:
                kod = DURUM_SONUCLANDI
            elif sf + sn > 0:
                kod = DURUM_KISMEN
            else:
                kod = DURUM_GECICI
            d["kod"], d["etiket"] = kod, DURUM_ETIKET[kod]
            sonuc[fid] = d
    return sonuc


def durum(fis_id: int) -> dict[str, Any]:
    return durumlar([fis_id])[int(fis_id)]


# ---------------------------------------------------------------------------------------------------- önizleme
def onizleme(fis_id: int) -> dict[str, Any]:
    """«Muhasebe Fişi Hazırla» öncesi: kaynak satırlar, hesaplar, borç/alacak ve eksikler (kayıt YAZMAZ)."""
    _okuma_hazirla()
    from database.stok_sayim_service import StokSayimService

    fis_d = StokSayimService.getir(int(fis_id))
    with get_session() as session:
        fis = session.get(StokSayimFisi, int(fis_id))
        t = _tutarlar(session, fis)
        h, sorunlar = _hesaplar(session)
        mevcut = _mahsup(session, int(fis_id))
        satirlar = []
        if not sorunlar:
            for s in _ilk_satirlar(h, t["fazla"], t["noksan"], fis.fis_no):
                hp = session.get(HesapPlani, s["hesap_id"])
                satirlar.append({**s, "hesap_kodu": hp.hesap_kodu, "hesap_adi": hp.hesap_adi})
        engeller: list[str] = []
        if fis.durum not in UYGULANMIS_DURUMLAR:
            engeller.append("Yalnız uygulanmış sayım fişi muhasebeleştirilebilir.")
        if fis.muhasebe_islendi:
            engeller.append("Fiş «dışarıda işlendi» olarak işaretli; ikinci kez fişleşmez (önce işareti kaldırın).")
        if t["fazla"] + t["noksan"] <= 0:
            engeller.append("Muhasebeleştirilecek fark yok.")
        if t["eksik_maliyet"]:
            engeller.append(f"{t['eksik_maliyet']} hareketin maliyeti eksik/sıfır; önce maliyeti tamamlayın.")
        return {
            "fis_id": int(fis.id), "fis_no": fis.fis_no, "tarih": fis.fis_tarihi, "depo": fis_d["depo"],
            "fazla": t["fazla"], "noksan": t["noksan"], "net": t["fazla"] - t["noksan"],
            "satirlar": satirlar, "kaynak_satirlar": [
                {k: s[k] for k in ("urun_kodu", "urun_adi", "birim", "sistem_miktar", "sayilan_miktar", "fark",
                                   "yon", "birim_maliyet", "fark_tutari")} for s in fis_d["satirlar"] if s["fark"]],
            "hesap_sorunlari": sorunlar, "engeller": engeller, "degerleme_notu": DEGERLEME_NOTU,
            "mevcut_fis_id": int(mevcut.id) if mevcut else None, "mevcut_fis_no": mevcut.fis_no if mevcut else "",
            "mevcut_durum": mevcut.durum if mevcut else "",
            "hazirlanabilir": not sorunlar and not engeller,
            "toplam_borc": sum((s["borc"] for s in satirlar), _SIFIR), "toplam_alacak": sum((s["alacak"] for s in satirlar), _SIFIR),
        }


# ---------------------------------------------------------------------------------------------------- ilk mahsup
def _mahsup_veri(fis: StokSayimFisi, satirlar: list[dict], durum_: str) -> dict[str, Any]:
    return {
        "fis_tarihi": fis.fis_tarihi, "fis_turu": "Mahsup Fişi", "durum": durum_,
        "aciklama": f"Stok sayım farkı {fis.fis_no} (geçici 197/397)", "belge_no": fis.fis_no,
        "kaynak_turu": KAYNAK_ILK, "kaynak_id": int(fis.id), "sube_id": fis.sube_id, "satirlar": satirlar,
    }


def fisi_hazirla(fis_id: int, *, kesinlestir: bool = False) -> dict[str, Any]:
    """Mahsup TASLAĞI açar (varsa mevcut olanı döndürür — ikinci fiş üretmez). ``kesinlestir`` ayrı onaydır."""
    schema_hazirla()
    from database.muhasebe_service import MuhasebeFisService

    with get_session() as session:
        fis = _fis_kilitle(session, fis_id)
        mevcut = _mahsup(session, fis.id)
        if mevcut is not None:
            yeni = False
            mid = int(mevcut.id)
        else:
            if fis.durum not in UYGULANMIS_DURUMLAR:
                raise ValueError("Yalnız uygulanmış sayım fişi muhasebeleştirilebilir.")
            if fis.muhasebe_islendi:
                raise ValueError(f"{fis.fis_no} «dışarıda işlendi» olarak işaretli; ikinci kez fişleşmez.")
            t = _tutarlar(session, fis)
            if t["fazla"] + t["noksan"] <= 0:
                raise ValueError("Muhasebeleştirilecek fark yok.")
            if t["eksik_maliyet"]:
                raise ValueError("Maliyeti eksik hareket var; tutar uydurulmaz. Önce maliyeti tamamlayın.")
            h, sorunlar = _hesaplar(session)
            if sorunlar:
                raise SayimMuhasebeEslemeHatasi(sorunlar)
            mid = MuhasebeFisService.kaydet(
                _mahsup_veri(fis, _ilk_satirlar(h, t["fazla"], t["noksan"], fis.fis_no), "Taslak"), session=session)
            yeni = True
        mahsup_no = session.get(MuhasebeFisi, mid).fis_no
    if kesinlestir:
        return fisi_kesinlestir(fis_id) | {"yeni": yeni}
    return {"fis_id": int(fis_id), "mahsup_fis_id": mid, "mahsup_no": mahsup_no, "durum": "Taslak" if yeni else None,
            "yeni": yeni}


def fisi_kesinlestir(fis_id: int) -> dict[str, Any]:
    """Mahsup taslağını kullanıcı onayıyla kesinleştirir (tutarlar güncel hareketlerden yeniden okunur)."""
    schema_hazirla()
    from database.muhasebe_service import MuhasebeFisService

    with get_session() as session:
        fis = _fis_kilitle(session, fis_id)
        m = _mahsup(session, fis.id)
        if m is None:
            raise ValueError("Önce «Muhasebe Fişi Hazırla» ile mahsup taslağı açın.")
        if m.durum == "Kesinleşmiş":
            return {"fis_id": int(fis.id), "mahsup_fis_id": int(m.id), "mahsup_no": m.fis_no, "durum": "Kesinleşmiş",
                    "yeni": False}
        t = _tutarlar(session, fis)
        if t["eksik_maliyet"]:
            raise ValueError("Maliyeti eksik hareket var; kesinleştirilemez.")
        h, sorunlar = _hesaplar(session)
        if sorunlar:
            raise SayimMuhasebeEslemeHatasi(sorunlar)
        MuhasebeFisService.kaydet(
            _mahsup_veri(fis, _ilk_satirlar(h, t["fazla"], t["noksan"], fis.fis_no), "Kesinleşmiş"),
            fis_id=int(m.id), session=session)
        return {"fis_id": int(fis.id), "mahsup_fis_id": int(m.id), "mahsup_no": m.fis_no, "durum": "Kesinleşmiş",
                "yeni": False}


def taslagi_kaldir(fis_id: int) -> None:
    """Henüz kesinleşmemiş mahsup taslağını iptal eder (muhasebe durumu «Bekliyor»a döner)."""
    schema_hazirla()
    from database.muhasebe_service import MuhasebeFisService

    with get_session() as session:
        fis = _fis_kilitle(session, fis_id)
        m = _mahsup(session, fis.id)
        if m is None:
            return
        if m.durum != "Taslak":
            raise ValueError("Kesinleşmiş mahsup fişi bu yoldan kaldırılamaz; ters kayıt için iptal akışını kullanın.")
        _fis_iptal(session, int(m.id), "Sayım mahsup taslağı kaldırıldı")


# ---------------------------------------------------------------------------------------------------- sonuçlandırma
def sonuclar(fis_id: int) -> list[dict[str, Any]]:
    _okuma_hazirla()
    with get_session() as session:
        out = []
        for r in session.scalars(
            select(StokSayimSonuc).where(StokSayimSonuc.sayim_fis_id == int(fis_id)).order_by(StokSayimSonuc.id)
        ).all():
            mf = session.get(MuhasebeFisi, r.mahsup_fis_id) if r.mahsup_fis_id else None
            out.append({
                "id": int(r.id), "taraf": r.taraf, "tutar": _q(r.tutar), "neden_turu": r.neden_turu, "neden": r.neden,
                "belge_ref": r.belge_ref or "", "tarih": r.donem_tarihi, "karsi_hesap": r.karsi_hesap_kodu,
                "durum": r.durum, "mahsup_fis_id": r.mahsup_fis_id, "mahsup_no": mf.fis_no if mf else "",
                "kullanici": r.kullanici or "", "olusturma": r.olusturma,
            })
        return out


def _karsi_hesap_kontrol(taraf: str, neden_turu: str, kod: str, belge_ref: str) -> None:
    kod = (kod or "").strip()
    if not kod:
        raise ValueError("Karşı hesap seçin.")
    if kod.startswith(_YASAK_KARSI):
        raise ValueError(
            f"{kod} hesabına sonuçlandırma yapılamaz: kasa/banka/cari/stok veya geçici sayım hesapları karşı hesap "
            "olamaz. Tedarikçi/müşteri düzeltmesi için ilgili alış/cari düzeltme akışını kullanın.")
    if neden_turu == "PERSONEL":
        if not kod.startswith("135"):
            raise ValueError("Personele aktarım yalnız Personelden Alacaklar (135) alt hesabına yapılır.")
        if taraf != SONUC_NOKSAN:
            raise ValueError("Personele aktarım yalnız sayım noksanı için yapılır.")
        if not (belge_ref or "").strip():
            raise ValueError("Personele aktarım için belgelenmiş neden/belge referansı zorunludur.")
    elif neden_turu == "GELIR_GIDER":
        if taraf == SONUC_FAZLA and not kod.startswith(("6", "7")):
            raise ValueError("Sayım fazlası gelir hesabına (6xx) sonuçlandırılır.")
        if taraf == SONUC_NOKSAN and not kod.startswith(("6", "7")):
            raise ValueError("Sayım noksanı gider hesabına (6xx/7xx) sonuçlandırılır.")


def _sonuc_satirlari(h: dict, karsi: dict, taraf: str, tutar: Decimal, fis_no: str, neden: str) -> list[dict]:
    if taraf == SONUC_FAZLA:
        return [
            {"hesap_id": h["sayim_fazlasi_397"]["id"], "borc": tutar, "alacak": _SIFIR,
             "aciklama": f"397 fazla sonuçlandırma — {fis_no}: {neden}"[:400]},
            {"hesap_id": karsi["id"], "borc": _SIFIR, "alacak": tutar,
             "aciklama": f"Sayım fazlası sonucu — {fis_no}: {neden}"[:400]},
        ]
    return [
        {"hesap_id": karsi["id"], "borc": tutar, "alacak": _SIFIR,
         "aciklama": f"Sayım noksanı sonucu — {fis_no}: {neden}"[:400]},
        {"hesap_id": h["sayim_noksani_197"]["id"], "borc": _SIFIR, "alacak": tutar,
         "aciklama": f"197 noksan sonuçlandırma — {fis_no}: {neden}"[:400]},
    ]


def sonuclandir(
    fis_id: int, taraf: str, *, karsi_hesap_kodu: str, neden: str, neden_turu: str = "GELIR_GIDER",
    belge_ref: str = "", tutar=None, donem_tarihi: date | None = None, kesinlestir: bool = False,
) -> dict[str, Any]:
    """«Farkı Sonuçlandır»: 397/197'de bekleyen tutarı gerekçeyle gelir/gider (veya belgeli aktarım) yapar.

    Varsayılan olarak TASLAK mahsup açar; ``kesinlestir=True`` ayrı kullanıcı onayını temsil eder.
    """
    schema_hazirla()
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M
    from database.muhasebe_service import MuhasebeFisService

    if taraf not in (SONUC_FAZLA, SONUC_NOKSAN):
        raise ValueError("Taraf FAZLA veya NOKSAN olmalı.")
    neden = (neden or "").strip()
    if len(neden) < 5:
        raise ValueError("Sonuçlandırma nedenini açıkça yazın (en az 5 karakter).")
    if neden_turu not in dict(NEDEN_TURLERI):
        raise ValueError("Geçersiz neden türü.")
    _karsi_hesap_kontrol(taraf, neden_turu, karsi_hesap_kodu, belge_ref)
    with get_session() as session:
        fis = _fis_kilitle(session, fis_id)
        m = _mahsup(session, fis.id)
        if m is None or m.durum != "Kesinleşmiş":
            raise ValueError("Önce ilk mahsup fişi (197/397) kesinleşmiş olmalı.")
        fazla, noksan = _mahsup_tutarlari(m)
        ayrilan = sum(
            (_q(r.tutar) for r in session.scalars(
                select(StokSayimSonuc).where(StokSayimSonuc.sayim_fis_id == fis.id, StokSayimSonuc.taraf == taraf,
                                             StokSayimSonuc.durum != "İptal")).all()), _SIFIR)
        kalan = (fazla if taraf == SONUC_FAZLA else noksan) - ayrilan
        tutar_d = kalan if tutar in (None, "") else _q(tutar)
        if tutar_d <= 0:
            raise ValueError("Sonuçlandırılacak tutar yok (kalan 0).")
        if tutar_d > kalan:
            raise ValueError(f"Tutar kalan bakiyeyi aşıyor (kalan {kalan} TL; taslak sonuçlar dahil).")
        h, sorunlar = _hesaplar(session)
        if sorunlar:
            raise SayimMuhasebeEslemeHatasi(sorunlar)
        karsi = M._hesap_kodla(karsi_hesap_kodu, "Karşı hesap", session=session)
        tarih = donem_tarihi or date.today()
        kayit = StokSayimSonuc(
            sayim_fis_id=int(fis.id), taraf=taraf, tutar=tutar_d, neden_turu=neden_turu, neden=neden[:300],
            belge_ref=(belge_ref or "").strip()[:100] or None, donem_tarihi=tarih,
            karsi_hesap_kodu=karsi["kod"], durum="Taslak", kullanici=_kullanici(),
        )
        session.add(kayit)
        session.flush()
        mid = MuhasebeFisService.kaydet({
            "fis_tarihi": tarih, "fis_turu": "Mahsup Fişi", "durum": "Kesinleşmiş" if kesinlestir else "Taslak",
            "aciklama": f"Sayım farkı sonuçlandırma {fis.fis_no} ({'fazla' if taraf == SONUC_FAZLA else 'noksan'}): {neden}"[:480],
            "belge_no": (belge_ref or fis.fis_no)[:60], "kaynak_turu": KAYNAK_SONUC, "kaynak_id": int(kayit.id),
            "sube_id": fis.sube_id, "satirlar": _sonuc_satirlari(h, karsi, taraf, tutar_d, fis.fis_no, neden),
        }, session=session)
        kayit.mahsup_fis_id = int(mid)
        if kesinlestir:
            kayit.durum = "Kesinleşmiş"
        return {"sonuc_id": int(kayit.id), "mahsup_fis_id": int(mid), "tutar": tutar_d, "durum": kayit.durum,
                "kalan": kalan - tutar_d}


def sonuc_kesinlestir(sonuc_id: int) -> dict[str, Any]:
    schema_hazirla()
    from database.muhasebe_entegrasyon import MuhasebeEntegrasyonService as M
    from database.muhasebe_service import MuhasebeFisService

    with get_session() as session:
        r = session.scalar(select(StokSayimSonuc).where(StokSayimSonuc.id == int(sonuc_id)).with_for_update())
        if r is None:
            raise ValueError("Sonuçlandırma kaydı bulunamadı.")
        if r.durum == "Kesinleşmiş":
            return {"sonuc_id": int(r.id), "durum": r.durum, "yeni": False}
        if r.durum != "Taslak":
            raise ValueError("İptal edilmiş sonuçlandırma kesinleştirilemez.")
        fis = _fis_kilitle(session, r.sayim_fis_id)
        m = _mahsup(session, fis.id)
        if m is None or m.durum != "Kesinleşmiş":
            raise ValueError("İlk mahsup fişi kesinleşmiş olmalı.")
        h, sorunlar = _hesaplar(session)
        if sorunlar:
            raise SayimMuhasebeEslemeHatasi(sorunlar)
        karsi = M._hesap_kodla(r.karsi_hesap_kodu, "Karşı hesap", session=session)
        MuhasebeFisService.kaydet({
            "fis_tarihi": r.donem_tarihi, "fis_turu": "Mahsup Fişi", "durum": "Kesinleşmiş",
            "aciklama": f"Sayım farkı sonuçlandırma {fis.fis_no}: {r.neden}"[:480],
            "belge_no": (r.belge_ref or fis.fis_no)[:60], "kaynak_turu": KAYNAK_SONUC, "kaynak_id": int(r.id),
            "sube_id": fis.sube_id, "satirlar": _sonuc_satirlari(h, karsi, r.taraf, _q(r.tutar), fis.fis_no, r.neden),
        }, fis_id=int(r.mahsup_fis_id), session=session)
        r.durum = "Kesinleşmiş"
        return {"sonuc_id": int(r.id), "durum": r.durum, "yeni": True}


def sonuc_iptal(sonuc_id: int, neden: str) -> None:
    """Sonuçlandırmayı geri alır: taslaksa iptal, kesinleşmişse ters kayıt; gelir/gider etkisi kalkar."""
    schema_hazirla()
    from database.muhasebe_service import MuhasebeFisService

    neden = (neden or "").strip() or "Sonuçlandırma geri alındı"
    with get_session() as session:
        r = session.scalar(select(StokSayimSonuc).where(StokSayimSonuc.id == int(sonuc_id)).with_for_update())
        if r is None:
            raise ValueError("Sonuçlandırma kaydı bulunamadı.")
        if r.durum == "İptal":
            return
        _sonuc_iptal_ic(session, r, neden)


def _fis_iptal(session, fis_id: int, neden: str) -> None:
    """Muhasebe fişini aynı işlemde iptal eder (taslak: iptal, kesinleşmiş: ters kayıt). Yetki burada denetlenir;
    iptal günlüğü ayrı oturumda yazılmadığı için dış işlem kilitlenmez."""
    from database.access import yazma_zorunlu
    from database.muhasebe_service import MuhasebeFisService

    yazma_zorunlu("muhasebe_fis_iptal", "iptal")
    MuhasebeFisService.iptal(int(fis_id), neden, otomatik=True, session=session)


def _sonuc_iptal_ic(session, r: StokSayimSonuc, neden: str) -> None:
    from database.muhasebe_service import MuhasebeFisService

    if r.mahsup_fis_id:
        mf = session.get(MuhasebeFisi, int(r.mahsup_fis_id))
        if mf is not None and mf.durum != "İptal":
            _fis_iptal(session, int(mf.id), neden)
    r.durum = "İptal"
    r.iptal_zamani = datetime.now()
    r.iptal_nedeni = neden[:300]


# ---------------------------------------------------------------------------------------------------- bağımlılık
def bagimliliklar(session, fis: StokSayimFisi) -> list[dict[str, Any]]:
    """Düzeltme / silme / iptalden etkilenecek muhasebe kayıtları (iptal edilmemiş)."""
    baglar: list[dict[str, Any]] = []
    try:
        for r in session.scalars(
            select(StokSayimSonuc).where(StokSayimSonuc.sayim_fis_id == fis.id, StokSayimSonuc.durum != "İptal")
        ).all():
            mf = session.get(MuhasebeFisi, int(r.mahsup_fis_id)) if r.mahsup_fis_id else None
            baglar.append({"tur": "Sonuçlandırma", "id": int(r.id), "no": mf.fis_no if mf else f"#{r.id}",
                           "durum": r.durum, "tutar": _q(r.tutar)})
        m = _mahsup(session, fis.id)
        if m is not None:
            fz, nk = _mahsup_tutarlari(m)
            baglar.append({"tur": "Mahsup fişi", "id": int(m.id), "no": m.fis_no, "durum": m.durum,
                           "tutar": _q(m.toplam_borc)})
    except Exception:  # noqa: BLE001 — genel muhasebe tabloları yoksa bağ yok
        return []
    return baglar


def bagimliliklari_coz(session, fis: StokSayimFisi, neden: str) -> list[str]:
    """Bağlı sonuçlandırma + mahsup kayıtlarını ters kayıtla/iptalle çözer; durum «Bekliyor»a döner."""
    from database.muhasebe_service import MuhasebeFisService

    cozulen: list[str] = []
    for r in session.scalars(
        select(StokSayimSonuc).where(StokSayimSonuc.sayim_fis_id == fis.id, StokSayimSonuc.durum != "İptal")
    ).all():
        _sonuc_iptal_ic(session, r, neden)
        cozulen.append(f"Sonuçlandırma #{r.id}")
    m = _mahsup(session, fis.id)
    if m is not None:
        _fis_iptal(session, int(m.id), neden)
        cozulen.append(f"Mahsup {m.fis_no}")
    session.flush()
    return cozulen


def bagimliliklar_getir(fis_id: int) -> list[dict[str, Any]]:
    _okuma_hazirla()
    with get_session() as session:
        fis = session.get(StokSayimFisi, int(fis_id))
        return bagimliliklar(session, fis) if fis else []


# ---------------------------------------------------------------------------------------------------- bilgi kutusu
def bilgi_kutusu(bit: date | None = None, *, bas: date | None = None, depo_adi: str | None = None) -> dict[str, Any]:
    """Özet Bilanço / rapor bilgi kutusu — hesap toplamlarına EKLENMEZ.

    Fazlalık (+), noksanlık (−), net; muhasebe kaydı bekleyen; geçici 197/397'de duran; gelir/gider olarak
    sonuçlandırılan. Aynı ``ozet()`` kapsamı ve kaynağıdır (her fiş bir kez).
    """
    _okuma_hazirla()
    from database import stok_sayim_ozet_service as oz

    o = oz.ozet(bas=bas, bit=bit, depo_adi=depo_adi, ayrinti=False, kapsam=oz.TAM_KAPSAM)
    ids = [f["fis_id"] for f in o["fisler"]]
    dur = durumlar(ids)
    bek_f = bek_n = gec_f = gec_n = dis_f = dis_n = sonuc_f = sonuc_n = _SIFIR
    bek_fis = 0
    for f in o["fisler"]:
        d = dur.get(f["fis_id"]) or {}
        if d.get("kod") in (DURUM_BEKLIYOR, DURUM_TASLAK):
            bek_f += f["giris_tutari"]
            bek_n += f["cikis_tutari"]
            bek_fis += 1
        elif d.get("kod") == DURUM_DISARIDA:
            dis_f += f["giris_tutari"]
            dis_n += f["cikis_tutari"]
        else:
            gec_f += d.get("kalan_fazla", _SIFIR)
            gec_n += d.get("kalan_noksan", _SIFIR)
            sonuc_f += d.get("sonuc_fazla", _SIFIR)
            sonuc_n += d.get("sonuc_noksan", _SIFIR)
    return {
        "kapsam_bit": bit, "fis_sayisi": o["fis_sayisi"], "fazlalik": o["toplam_giris"], "noksanlik": o["toplam_cikis"],
        "net": o["net_fark"], "bekleyen_fazla": bek_f, "bekleyen_noksan": bek_n, "bekleyen_net": bek_f - bek_n,
        "bekleyen_fis": bek_fis, "gecici_fazla": gec_f, "gecici_noksan": gec_n,
        "disarida_fazla": dis_f, "disarida_noksan": dis_n,
        "sonuclanan_fazla": sonuc_f, "sonuclanan_noksan": sonuc_n, "sonuclanan_net": sonuc_f - sonuc_n,
        "maliyet_eksik_fis": o["maliyet_eksik_fis"], "tam": o["tam"], "uyarilar": o["uyarilar"],
        "aciklama": ("Net fark bilgi amaçlıdır; stok etkisi stok değerinde yer alır, bu kutu bilanço toplamına "
                     "ayrıca eklenmez."),
    }
