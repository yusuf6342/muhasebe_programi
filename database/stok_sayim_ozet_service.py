"""Biriken Sayım Farkları Özeti — uygulanmış sayım fişlerinin parasal toplamı (bilgilendirme / izleme).

* Tutarlar fişin oluşturduğu SAYIM GİRİŞ / SAYIM ÇIKIŞ stok hareketlerinden gelir (kesinleşmiş; sonraki fiyat
  değişikliğinden etkilenmez). Paralel stok hesabı yoktur.
* Her fiş yalnız bir kez sayılır; taslak ve iptal fişler kesin toplama girmez.
* Bu modül muhasebe / gelir-gider / kasa / banka kaydı ÜRETMEZ. «Manuel İşlendi» yalnız takip işaretidir.
* Maliyeti eksik hareket varsa sonuç ``tam=False`` döner; belirsiz tutar sıfır sayılarak tamamlanmış gösterilmez.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from database.database import get_session
from database.models.stok import Depo, StokHareketi, StokKarti
from database.models.stok_sayim import DURUM_IPTAL, UYGULANMIS_DURUMLAR, StokSayimFisi
from database.stok_kapsam import AKTIF, PASIF, kapsam_coz, kapsam_idleri, kapsam_kosullari, kart_durumu
from database.stok_sayim_service import HAREKET_CIKIS, HAREKET_GIRIS, StokSayimService

SIFIR = Decimal("0")
# Bilanço ve muhasebe çağrıları kart durumundan bağımsız tam fiş tutarını kullanır.
TAM_KAPSAM = object()
MANUEL_HEPSI = "hepsi"
MANUEL_ISLENMEMIS = "islenmemis"
MANUEL_ISLENMIS = "islenmis"
MANUEL_SECENEKLERI = [
    (MANUEL_HEPSI, "(Tümü)"),
    (MANUEL_ISLENMEMIS, "Manuel işlenmemiş"),
    (MANUEL_ISLENMIS, "Manuel işlenmiş"),
]


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"))


def _bos_ozet() -> dict[str, Any]:
    return {
        "fisler": [], "satirlar": [], "uyarilar": [],
        "toplam_giris": SIFIR, "toplam_cikis": SIFIR, "net_fark": SIFIR,
        "islenen_giris": SIFIR, "islenen_cikis": SIFIR, "islenen_net": SIFIR,
        "bekleyen_giris": SIFIR, "bekleyen_cikis": SIFIR, "bekleyen_net": SIFIR,
        "fis_sayisi": 0, "islenen_fis": 0, "bekleyen_fis": 0, "maliyet_eksik_fis": 0, "tam": True,
        "notlar": [],
    }


def ozet(
    *,
    bas: date | None = None,
    bit: date | None = None,
    depo_id: int | None = None,
    depo_adi: str | None = None,
    manuel: str = MANUEL_HEPSI,
    ayrinti: bool = True,
    kapsam: Any = AKTIF,
) -> dict[str, Any]:
    """Seçilen kapsamdaki (tarih aralığı, depo) uygulanmış sayım fişlerinin birikmiş parasal özeti.

    Üst toplamlar (``toplam_*``, ``islenen_*``, ``bekleyen_*``) her zaman kapsamın TAMAMINI gösterir;
    ``manuel`` filtresi yalnız ``fisler`` / ``satirlar`` listesini daraltır.
    """
    StokSayimService.schema_hazirla()
    sonuc = _bos_ozet()
    with get_session() as s:
        q = (
            select(StokSayimFisi, Depo.ad)
            .join(Depo, Depo.id == StokSayimFisi.depo_id)
            .order_by(StokSayimFisi.fis_tarihi, StokSayimFisi.id)
        )
        if bas:
            q = q.where(StokSayimFisi.fis_tarihi >= bas)
        if bit:
            q = q.where(StokSayimFisi.fis_tarihi <= bit)
        if depo_id:
            q = q.where(StokSayimFisi.depo_id == int(depo_id))
        elif depo_adi:
            q = q.where(Depo.ad == depo_adi)
        kayitlar = s.execute(q).all()
        uygulanan = [(f, d) for f, d in kayitlar if f.durum in UYGULANMIS_DURUMLAR]
        nolar = [f.fis_no for f, _d in uygulanan]
        if kapsam is TAM_KAPSAM:
            ozet_map = StokSayimService._hareket_ozeti(s, nolar)
        else:
            kapsam = kapsam_coz(kapsam)
            ozet_map = StokSayimService._hareket_ozeti(s, nolar, StokHareketi.stok_id.in_(kapsam_idleri(kapsam)))
            tam_map = StokSayimService._hareket_ozeti(s, nolar)
            # Hareketi olup kapsamda ürünü kalmayan fiş listelenmez; hareketsiz fiş varsayılan görünümde kalır.
            uygulanan = [
                (f, d) for f, d in uygulanan
                if (ozet_map.get(f.fis_no) or {}).get("hareket_sayisi")
                or (kapsam != PASIF and not (tam_map.get(f.fis_no) or {}).get("hareket_sayisi"))
            ]
        for f, depo in uygulanan:
            o = ozet_map.get(f.fis_no) or {"giris": SIFIR, "cikis": SIFIR, "eksik": 0}
            giris, cikis = _q2(o["giris"]), _q2(o["cikis"])
            net = giris - cikis
            sonuc["fis_sayisi"] += 1
            sonuc["toplam_giris"] += giris
            sonuc["toplam_cikis"] += cikis
            if f.muhasebe_islendi:
                sonuc["islenen_fis"] += 1
                sonuc["islenen_giris"] += giris
                sonuc["islenen_cikis"] += cikis
            else:
                sonuc["bekleyen_fis"] += 1
                sonuc["bekleyen_giris"] += giris
                sonuc["bekleyen_cikis"] += cikis
            eksik = bool(o["eksik"])
            if eksik:
                sonuc["maliyet_eksik_fis"] += 1
            if manuel == MANUEL_ISLENMEMIS and f.muhasebe_islendi:
                continue
            if manuel == MANUEL_ISLENMIS and not f.muhasebe_islendi:
                continue
            sonuc["fisler"].append({
                "fis_id": int(f.id), "tarih": f.fis_tarihi, "fis_no": f.fis_no, "depo": depo,
                "durum": StokSayimService.durum_etiketi(f.durum),
                "giris_tutari": giris, "cikis_tutari": cikis, "net_fark": net,
                "maliyet": "Maliyeti eksik" if eksik else "Tamam",
                "manuel": "Manuel işlendi" if f.muhasebe_islendi else "İşlenmedi",
                "islem_tarihi": f.muhasebe_islem_tarihi, "belge_ref": f.muhasebe_belge_ref or "",
                "islem_kullanici": f.muhasebe_islem_kullanici or "",
                "islenen_net": _q2(Decimal(str(f.muhasebe_islenen_giris or 0))
                                   - Decimal(str(f.muhasebe_islenen_cikis or 0))) if f.muhasebe_islendi else None,
                "kaynak": f"Geçmiş kayıt: {f.eski_belge_no}" if f.eski_belge_no else "",
            })
        # Manuel işlendikten sonra iptal edilenler: önceki özet değişti
        for f, depo in kayitlar:
            if f.durum == DURUM_IPTAL and f.muhasebe_islendi:
                net_once = _q2(Decimal(str(f.muhasebe_islenen_giris or 0)) - Decimal(str(f.muhasebe_islenen_cikis or 0)))
                sonuc["uyarilar"].append({
                    "fis_id": int(f.id), "fis_no": f.fis_no, "depo": depo, "tarih": f.fis_tarihi,
                    "islenen_net": net_once,
                    "mesaj": f"{f.fis_no} manuel işlendikten sonra İPTAL edildi; önceden işlenen net {net_once} TL artık "
                             "bu özette yok — muhasebe kaydınızı düzeltin.",
                })
        if ayrinti and sonuc["fisler"]:
            sonuc["satirlar"] = _satir_ayrintisi(s, sonuc["fisler"], kapsam)
    try:   # muhasebe durumu (kullanıcı onaylı 197/397); genel muhasebe yoksa boş
        from database.stok_sayim_muhasebe_service import durumlar as _muh_durumlar

        _d = _muh_durumlar([f["fis_id"] for f in sonuc["fisler"]])
    except Exception:  # noqa: BLE001
        _d = {}
    for f in sonuc["fisler"]:
        f["muhasebe"] = (_d.get(f["fis_id"]) or {}).get("etiket", "")
    sonuc["net_fark"] = sonuc["toplam_giris"] - sonuc["toplam_cikis"]
    sonuc["islenen_net"] = sonuc["islenen_giris"] - sonuc["islenen_cikis"]
    sonuc["bekleyen_net"] = sonuc["bekleyen_giris"] - sonuc["bekleyen_cikis"]
    sonuc["tam"] = sonuc["maliyet_eksik_fis"] == 0
    notlar = [
        "Tutarlar, uygulanmış sayım fişlerinin oluşturduğu SAYIM GİRİŞ / SAYIM ÇIKIŞ stok hareketlerinin kesinleşmiş "
        "maliyetidir; taslak ve iptal fişler dahil değildir, her fiş bir kez sayılır.",
        "Bu özet yalnız bilgilendirme / izleme içindir; genel muhasebe, gelir-gider, kasa veya banka kaydı oluşturmaz. "
        "«Manuel İşlendi» yalnız takip işaretidir.",
    ]
    if not sonuc["tam"]:
        notlar.append(
            f"{sonuc['maliyet_eksik_fis']} fişte maliyeti eksik / sıfır hareket var; bu tutarlar tamamlanmış sayılmamalıdır."
        )
    if sonuc["uyarilar"]:
        notlar.extend(u["mesaj"] for u in sonuc["uyarilar"])
    sonuc["notlar"] = notlar
    return sonuc


def _satir_ayrintisi(s, fisler: list[dict[str, Any]], kapsam: Any = TAM_KAPSAM) -> list[dict[str, Any]]:
    """Fiş/ürün satırı ayrıntısı (hareketlerden): giriş tutarı, çıkış tutarı, net."""
    harita = {f["fis_no"]: f for f in fisler}
    satirlar: dict[tuple[str, int], dict[str, Any]] = {}
    nolar = sorted(harita)
    for i in range(0, len(nolar), 500):
        sorgu = (
            select(StokHareketi, StokKarti)
            .join(StokKarti, StokKarti.id == StokHareketi.stok_id)
            .where(
                StokHareketi.belge_no.in_(nolar[i:i + 500]),
                StokHareketi.hareket_turu.in_((HAREKET_GIRIS, HAREKET_CIKIS)),
                *(() if kapsam is TAM_KAPSAM else kapsam_kosullari(kapsam)),
            )
            .order_by(StokHareketi.id)
        )
        for h, k in s.execute(sorgu).all():
            f = harita[h.belge_no]
            d = satirlar.setdefault((h.belge_no, int(h.stok_id)), {
                "fis_id": f["fis_id"], "tarih": f["tarih"], "fis_no": h.belge_no, "depo": f["depo"],
                "urun_kodu": k.stok_kodu, "urun_adi": k.stok_adi, "birim": k.birim or "Adet", "stok_id": int(k.id), "stok_durumu": kart_durumu(k),
                "miktar": SIFIR, "giris_tutari": SIFIR, "cikis_tutari": SIFIR, "net_fark": SIFIR,
                "manuel": f["manuel"], "eksik": False,
            })
            m = Decimal(str(h.miktar or 0))
            maliyet = Decimal(str(h.birim_maliyet or 0))
            if maliyet <= 0:
                d["eksik"] = True
            if h.hareket_turu == HAREKET_GIRIS:
                d["miktar"] += m
                d["giris_tutari"] += m * maliyet
            else:
                d["miktar"] -= m
                d["cikis_tutari"] += m * maliyet
    sonuc = []
    for d in satirlar.values():
        d["brut_giris"], d["brut_cikis"] = _q2(d["giris_tutari"]), _q2(d["cikis_tutari"])
        net = d["giris_tutari"] - d["cikis_tutari"]          # düzeltmeli satırda ürünün NET etkisi
        d["giris_tutari"], d["cikis_tutari"] = _q2(max(net, SIFIR)), _q2(max(-net, SIFIR))
        d["net_fark"] = d["giris_tutari"] - d["cikis_tutari"]
        d["yon"] = "Fazla (giriş)" if d["miktar"] > 0 else ("Eksik (çıkış)" if d["miktar"] < 0 else "Eşit")
        d["maliyet"] = "Maliyeti eksik" if d.pop("eksik") else "Tamam"
        sonuc.append(d)
    sonuc.sort(key=lambda x: (x["tarih"], x["fis_no"], x["urun_kodu"]))
    return sonuc


def bilanco_ozeti(bit: date | None = None) -> dict[str, Any]:
    """Özet Bilanço: aynı kaynaktan (firma geneli, ``bit`` tarihine kadar) net sayım farkı. Toplamlara EKLENMEZ."""
    o = ozet(bit=bit, ayrinti=False, kapsam=TAM_KAPSAM)
    try:   # kullanıcı onaylı muhasebe durumu (197/397); genel muhasebe yoksa yalnız stok özeti
        from database.stok_sayim_muhasebe_service import bilgi_kutusu

        muhasebe = bilgi_kutusu(bit)
    except Exception:  # noqa: BLE001
        muhasebe = None
    return {
        "muhasebe": muhasebe,
        "kapsam_bit": bit,
        "fis_sayisi": o["fis_sayisi"],
        "toplam_giris": o["toplam_giris"],
        "toplam_cikis": o["toplam_cikis"],
        "net_fark": o["net_fark"],
        "islenen_net": o["islenen_net"],
        "bekleyen_giris": o["bekleyen_giris"],
        "bekleyen_cikis": o["bekleyen_cikis"],
        "bekleyen_net": o["bekleyen_net"],
        "bekleyen_fis": o["bekleyen_fis"],
        "maliyet_eksik_fis": o["maliyet_eksik_fis"],
        "tam": o["tam"],
        "uyarilar": o["uyarilar"],
        "zaman": datetime.now(),
    }
