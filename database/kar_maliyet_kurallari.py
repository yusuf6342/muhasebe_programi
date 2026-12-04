"""Merkezi kâr / FIFO maliyet kuralları — bütün dönemler için kalıcı altyapı.

Bu modül ay, yıl, ürün veya firmaya özel yama içermez. Ekim 2026 yalnızca test
örneğidir; üretim hesabı her zaman kaynak kayıtlardan, seçilen dönem aralığına
göre yeniden üretilir.

Kurallar (özet)
---------------
1. Hesap sınırı = seçilen başlangıç/bitiş (belge işlem tarihi). Raporun
   oluşturulma günü (date.today / terminal) sonucu değiştirmez.
2. Satış FIFO maliyeti onay anında satırda dondurulur; sonraki alış/satış/
   fiyat/kur/güncel stok geçmiş dönemi sessizce yeniden yazmaz.
3. Gerçek sıfır (kaynak giriş maliyet 0) kâra dahil; -EKSI / bulunamayan
   kesin kâra dahil değil; kısmi = bilinen miktarın satış payı.
4. EVB/aktarım belgesi tek başına sıfır maliyeti geçersiz kılmaz.
5. Satış Kâr Analizi, Gelir Tablosu SMM/brüt ve bu modülün dönem özetleri
   aynı motoru kullanır (SatisKarAnalizService).
6. Faaliyet / finansman giderleri belge etkili tarihine göre dönem aralığında
   toplanır. Sınıf, karttaki güncel gider_sinifi alanıdır (İşletme, Personel,
   Finans ve mali, Araç); eski rapor grubu, kod öneki veya ad tahmini sınıfı
   ezmez. Finans sınıfı finansman (F), diğerleri faaliyet (O) yerindedir;
   kartta kayıtlı sonuc_yeri varsa o korunur. Sınıflandırılmamış satır düşmez.
   Ürün brüt kârı hizmeti içermez. Birleşik sonuç =
   ürün brüt + doğrulanmış hizmet katkısı − O − F.
7. Geçmişe etkili kayıt değişince sonuç kaynaklardan yeniden üretilir;
   ``ozet_karsilastir`` önceki/yeni farkı izlenebilir kılar. Hatalı rakam
   sabitlenmez.

HESAPLAMA_SURUM artırılınca rapor özetine yazılır; aynı sürüm + aynı kaynak
veri → aynı sonuç (önbellek / terminal / yeniden açılış bağımsız).
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

# Sürüm: maliyet sınıflama / dönem sabiti / GT köprüsü kurallarının kimliği
# 1.5: gider raporu karttaki güncel gider sınıfını kullanır; O+F toplamı aynı kalır
HESAPLAMA_SURUM = "1.5"

SIFIR = Decimal("0")
_K = Decimal("0.01")


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(_K, rounding=ROUND_HALF_UP)


def donem_araligi_gecerli(baslangic: date, bitis: date) -> None:
    if bitis < baslangic:
        raise ValueError("Bitiş tarihi başlangıçtan önce olamaz.")


def sabitlik_anahtari(
    *,
    firma_kodu: str | None,
    baslangic: date,
    bitis: date,
    maliyet_yontemi: str,
    depo: str | None = None,
    urun: str | None = None,
    iadeleri_dahil: bool = True,
) -> tuple:
    """Önbellek / tekrarlanabilirlik anahtarı — çalıştırma günü dahil edilmez."""
    return (
        HESAPLAMA_SURUM,
        (firma_kodu or "").strip().upper(),
        baslangic.isoformat(),
        bitis.isoformat(),
        maliyet_yontemi,
        (depo or "").strip(),
        (urun or "").strip(),
        bool(iadeleri_dahil),
    )


def donem_brut_kar_ozeti(
    baslangic: date,
    bitis: date,
    *,
    maliyet_yontemi: str = "FIFO",
    iadeleri_dahil: bool = True,
    depo: str | None = None,
    urun: str | None = None,
) -> dict[str, Any]:
    """Satış Kâr Analizi motorundan dönem brüt kâr özeti (bütün dönemler)."""
    from database.satis_kar_analiz_service import KarAnalizFiltre, SatisKarAnalizService

    donem_araligi_gecerli(baslangic, bitis)
    filtre = KarAnalizFiltre(
        baslangic=baslangic,
        bitis=bitis,
        maliyet_yontemi=maliyet_yontemi,
        iadeleri_dahil=iadeleri_dahil,
        depo=depo,
        urun=urun,
    )
    # Yetki kapısı olmadan aynı satır yolu (rapor / test / gider köprüsü)
    sonuc = SatisKarAnalizService._derle(
        filtre, SatisKarAnalizService._satirlari_yukle(filtre)
    )
    o = dict(sonuc.ozet)
    o["hesaplama_surum"] = HESAPLAMA_SURUM
    o["baslangic"] = baslangic
    o["bitis"] = bitis
    o["hesap_zamani"] = datetime.now()
    return o


def donem_kar_zarar_ozeti(
    baslangic: date,
    bitis: date,
    *,
    maliyet_yontemi: str = "FIFO",
) -> dict[str, Any]:
    """Brüt (KA) + faaliyet/finansman giderleri → faaliyet ve net kâr/zarar.

    Bütün dönemler için aynı yol. Giderler belge tarihine göre; SMM/brüt KA.
    """
    from database.gider_rapor_service import GiderRaporService

    donem_araligi_gecerli(baslangic, bitis)
    brut = donem_brut_kar_ozeti(baslangic, bitis, maliyet_yontemi=maliyet_yontemi)
    satirlar = GiderRaporService.kaynak_satirlari(baslangic, bitis)
    g = GiderRaporService._grupla(satirlar)
    # Hizmet ürün brütünün dışındadır; doğrulanmış katkısı birleşik sonuca bir kez girer.
    O = _q2(g.get("O"))
    F = _q2(g.get("F"))
    E = _q2(g.get("E"))
    B = _q2(brut.get("brut_kar"))
    I = _q2(brut.get("hizmet_net"))
    katki = _q2(brut.get("hizmet_katki"))
    faaliyet = _q2(B + katki - O)
    net = _q2(B + katki - O - F)
    return {
        "hesaplama_surum": HESAPLAMA_SURUM,
        "baslangic": baslangic,
        "bitis": bitis,
        "maliyet_yontemi": maliyet_yontemi,
        "net_satis": _q2(brut.get("net_satis")),
        "maliyetli_net": _q2(brut.get("maliyetli_net")),
        "bulunamayan_net": _q2(brut.get("bulunamayan_net")),
        "dogrulanmis_sifir_net": _q2(brut.get("dogrulanmis_sifir_net")),
        "maliyet": _q2(brut.get("maliyet")),
        "brut_kar": B,
        "kar_eksik": bool(brut.get("kar_eksik")),
        "hizmet_gelir": I,
        "faaliyet_gider": O,
        "finansman_gider": F,
        "toplam_gider_E": E,
        "faaliyet_sonucu": faaliyet,
        "net_kar_zarar": net,
        "yonetim_sonucu": net,  # GT adlandırma ile uyum
        "hesap_zamani": datetime.now(),
    }


def _hizmet_gelir_net(baslangic: date, bitis: date) -> Decimal:
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from database.database import get_session
    from database.hizmet_faturasi_service import HizmetFaturasiService
    from database.models.hizmet_faturasi import HizmetFaturasi

    top = SIFIR
    with get_session() as session:
        for fatura in session.scalars(
            select(HizmetFaturasi)
            .where(HizmetFaturasi.durum != "İPTAL")
            .options(selectinload(HizmetFaturasi.satirlar))
        ).all():
            if fatura.fatura_tarihi is None:
                continue
            if fatura.fatura_tarihi < baslangic or fatura.fatura_tarihi > bitis:
                continue
            t = HizmetFaturasiService.toplam(fatura.satirlar)
            net = _q2(t["ara_toplam"]) - _q2(t["iskonto"])
            tur = (fatura.fatura_turu or "").upper()
            if tur == "GELIR":
                top += net
            elif tur == "GELIR_IADE":
                top -= net
    return _q2(top)


def ozet_karsilastir(onceki: dict[str, Any], sonraki: dict[str, Any]) -> dict[str, Any]:
    """Geçmişe etkili değişiklik veya kural düzeltmesi sonrası izlenebilir fark.

    Sabitlenen hatalı rakamı korumaz; iki kaynak-üretim özetini karşılaştırır.
    """
    anahtarlar = (
        "net_satis",
        "maliyet",
        "brut_kar",
        "maliyetli_net",
        "bulunamayan_net",
        "dogrulanmis_sifir_net",
        "faaliyet_sonucu",
        "net_kar_zarar",
        "yonetim_sonucu",
        "faaliyet_gider",
        "finansman_gider",
        "hizmet_gelir",
    )
    farklar: dict[str, dict[str, Any]] = {}
    for k in anahtarlar:
        if k not in onceki and k not in sonraki:
            continue
        a = _q2(onceki.get(k))
        b = _q2(sonraki.get(k))
        if a != b:
            farklar[k] = {"onceki": a, "sonraki": b, "fark": _q2(b - a)}
    return {
        "hesaplama_surum_onceki": onceki.get("hesaplama_surum"),
        "hesaplama_surum_sonraki": sonraki.get("hesaplama_surum") or HESAPLAMA_SURUM,
        "degisti": bool(farklar),
        "farklar": farklar,
        "onceki_donem": (onceki.get("baslangic"), onceki.get("bitis")),
        "sonraki_donem": (sonraki.get("baslangic"), sonraki.get("bitis")),
    }


def ozet_kopyala(ozet: dict[str, Any]) -> dict[str, Any]:
    """İzleme için özet anlık kopyası (hesap_zamani hariç karşılaştırılabilir)."""
    k = deepcopy(ozet)
    k.pop("hesap_zamani", None)
    return k
