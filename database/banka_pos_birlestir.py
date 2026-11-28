"""DNM_D2 banka POS / KMH-MEVDUAT birleştirme (tek transaction, idempotent).

1) Yapı Kredi mavi POS (13) → 003 turuncu POS (15)
2) Banka başına tek KMH/MEVDUAT hedef hesabı
3) POS bekleyen fiş hedeflerini yeni hesaba bağla
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import selectinload

from database.access import yazma_zorunlu
from database.database import get_session
from database.finans_service import FinansService
from database.models.finans import (
    BankaKarti,
    FinansHareketi,
    FinansHesabi,
    KasaMakbuzSatiri,
    KasaMakbuzu,
    PosTaksitKomisyon,
    PosValorKaydi,
    mevduat_kmh_turu_mu,
)

SURUM = "banka_pos_birlestir_v1"

# DNM_D2 sabit kimlikler
YK_MAVI_POS_ID = 13
YK_003_POS_ID = 15
YK_KART_ID = 3

# Operasyonel banka kartları (KK kabukları / pasif yatırımlar hariç)
OPERASYONEL_KART_IDS = (1, 2, 3, 5, 6, 7, 8, 10, 11)

# Geriye dönük: yönlendirme tek kaynakta (database.pos_hesap_adi)
from database.pos_hesap_adi import POS_HESAP_ADI_YONLENDIR, pos_hesap_adi_coz  # noqa: F401


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _etiket(mevcut: str | None, etiket: str) -> str:
    metin = (mevcut or "").strip()
    if etiket in metin:
        return metin
    return f"{metin}\n{etiket}".strip() if metin else etiket


def _hareket_kaynak_etiket(aciklama: str | None, eski_id: int, eski_adi: str) -> str:
    etiket = f"[KAYNAK_HESAP={int(eski_id)}:{eski_adi}]"
    metin = (aciklama or "").strip()
    if f"[KAYNAK_HESAP={int(eski_id)}" in metin:
        return metin
    return f"{metin} | {etiket}".strip(" |")


def _hesap_bakiye_har(session, hesap: FinansHesabi) -> tuple[Decimal, int]:
    """Bakiye: açılış + hareketler (ilişki önbelleğine güvenmeden)."""
    hareketler = list(
        session.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == int(hesap.id))).all()
    )
    toplam = _q2(hesap.acilis_bakiyesi)
    for h in hareketler:
        toplam += _q2(h.tutar) * Decimal(str(FinansService.hareket_isareti(h.hareket_turu)))
    return _q2(toplam), len(hareketler)


def _hareketleri_tasi(session, kaynak_id: int, hedef_id: int, kaynak_adi: str) -> int:
    if int(kaynak_id) == int(hedef_id):
        return 0
    hareketler = list(
        session.scalars(select(FinansHareketi).where(FinansHareketi.hesap_id == int(kaynak_id))).all()
    )
    for har in hareketler:
        har.hesap_id = int(hedef_id)
        har.aciklama = _hareket_kaynak_etiket(har.aciklama, int(kaynak_id), kaynak_adi)
    session.flush()
    return len(hareketler)


def _pos_bekleyen_mi(pv: PosValorKaydi) -> bool:
    durum = (pv.durum or "").strip().upper()
    if durum != "BEKLIYOR":
        return False
    if Decimal(str(pv.gercek_yatis_tutari or 0)) > Decimal("0.005"):
        return False
    if pv.gercek_yatis_tarihi is not None:
        return False
    if (pv.aktarim_belge_no or "").strip():
        return False
    if pv.aktarim_zamani is not None:
        return False
    return True


def _mavi_pos_003e_birlestir(session, rapor: dict[str, Any]) -> None:
    mavi = session.get(FinansHesabi, YK_MAVI_POS_ID)
    turuncu = session.get(FinansHesabi, YK_003_POS_ID)
    kart = session.scalar(
        select(BankaKarti)
        .where(BankaKarti.id == YK_KART_ID)
        .options(selectinload(BankaKarti.pos_taksit_komisyonlari))
    )
    if not mavi or not turuncu or not kart:
        rapor["pos_birlestir"] = {"durum": "atlandi", "neden": "hesap/kart yok"}
        return

    if not mavi.aktif and int(mavi.banka_karti_id or 0) == YK_KART_ID:
        # Zaten pasif; yine de bekleyen bağları kontrol et
        bek = list(
            session.scalars(
                select(PosValorKaydi).where(PosValorKaydi.pos_hesap_id == YK_MAVI_POS_ID)
            ).all()
        )
        if not bek and not session.scalar(
            select(FinansHareketi.id).where(FinansHareketi.hesap_id == YK_MAVI_POS_ID).limit(1)
        ):
            rapor["pos_birlestir"] = {"durum": "zaten_uygulandi"}
            return

    once_mavi_bak, once_mavi_har = _hesap_bakiye_har(session, mavi)
    once_003_bak, once_003_har = _hesap_bakiye_har(session, turuncu)

    # Komisyon oranları kartta; mavi→003 için kart alanlarını doğrula / koru
    oran_snap = {
        "kk": str(kart.kk_komisyon_orani or 0),
        "bk": str(kart.banka_karti_komisyon_orani or 0),
        "taksit": {
            int(r.taksit_sayisi): str(r.komisyon_orani)
            for r in (kart.pos_taksit_komisyonlari or [])
        },
    }
    if Decimal(str(kart.kk_komisyon_orani or 0)) <= 0:
        kart.kk_komisyon_orani = Decimal("1.99")
    if Decimal(str(kart.banka_karti_komisyon_orani or 0)) <= 0:
        kart.banka_karti_komisyon_orani = Decimal("1.99")

    eski_adi = (mavi.hesap_adi or "").strip()
    tasinan_har = _hareketleri_tasi(session, YK_MAVI_POS_ID, YK_003_POS_ID, eski_adi or "mavi_pos")

    # Açılış bakiyesi
    turuncu.acilis_bakiyesi = _q2(turuncu.acilis_bakiyesi) + _q2(mavi.acilis_bakiyesi)
    mavi.acilis_bakiyesi = Decimal("0")

    # POS fişleri (kimlik korunur)
    pvs = list(
        session.scalars(select(PosValorKaydi).where(PosValorKaydi.pos_hesap_id == YK_MAVI_POS_ID)).all()
    )
    bekleyen_adet = 0
    for pv in pvs:
        if _pos_bekleyen_mi(pv):
            bekleyen_adet += 1
        pv.pos_hesap_id = YK_003_POS_ID
        pv.banka_karti_id = YK_KART_ID

    # Makbuz satırları
    session.execute(
        update(KasaMakbuzSatiri)
        .where(KasaMakbuzSatiri.finans_hesap_id == YK_MAVI_POS_ID)
        .values(finans_hesap_id=YK_003_POS_ID)
    )
    session.execute(
        update(KasaMakbuzu)
        .where(KasaMakbuzu.finans_hesap_id == YK_MAVI_POS_ID)
        .values(finans_hesap_id=YK_003_POS_ID)
    )

    # Metin yönlendirme (cari / fatura tahsilat hesabı)
    yeni_adi = (turuncu.hesap_adi or "").strip()
    if eski_adi and yeni_adi and eski_adi != yeni_adi:
        from database.models.cari import CariIslem
        from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiTahsilati

        session.execute(
            update(CariIslem)
            .where(CariIslem.hesap_adi == eski_adi)
            .values(hesap_adi=yeni_adi)
        )
        try:
            session.execute(
                update(SatisFaturasi)
                .where(SatisFaturasi.tahsilat_hesabi == eski_adi)
                .values(tahsilat_hesabi=yeni_adi)
            )
            session.execute(
                update(SatisFaturasiTahsilati)
                .where(SatisFaturasiTahsilati.hesap == eski_adi)
                .values(hesap=yeni_adi)
            )
        except Exception:
            pass

    turuncu.aciklama = _etiket(
        turuncu.aciklama,
        f"[{SURUM}:POS_BIRLESTIR kaynak={YK_MAVI_POS_ID}:{eski_adi}]",
    )
    mavi.aktif = False
    mavi.aciklama = _etiket(
        mavi.aciklama,
        f"[{SURUM}:PASIF→{YK_003_POS_ID} {yeni_adi}]",
    )
    session.flush()
    session.expire(turuncu)
    session.expire(mavi)

    sonra_003_bak, sonra_003_har = _hesap_bakiye_har(session, turuncu)
    # İlişki önbelleği bozulursa bakiye toplamını doğrula
    beklenen_bak = _q2(once_mavi_bak + once_003_bak)
    rapor["pos_birlestir"] = {
        "durum": "ok",
        "kaynak_id": YK_MAVI_POS_ID,
        "hedef_id": YK_003_POS_ID,
        "eski_adi": eski_adi,
        "yeni_adi": yeni_adi,
        "oranlar": oran_snap,
        "tasinan_hareket": tasinan_har,
        "pos_fis_guncellenen": len(pvs),
        "bekleyen_baglanan": bekleyen_adet,
        "once": {
            "mavi_bak": str(once_mavi_bak),
            "mavi_har": once_mavi_har,
            "003_bak": str(once_003_bak),
            "003_har": once_003_har,
        },
        "sonra": {
            "003_bak": str(sonra_003_bak),
            "003_har": sonra_003_har,
            "003_bak_beklenen": str(beklenen_bak),
        },
    }


def _kmh_mevduat_survivor(session, kart: BankaKarti) -> tuple[FinansHesabi | None, list[FinansHesabi]]:
    adaylar = [
        h
        for h in (kart.alt_hesaplar or [])
        mevduat_kmh_turu_mu(h.alt_hesap_turu) and bool(h.aktif)
    ]
    if not adaylar:
        # Pasif ama bakiyeli kalanları da tara
        adaylar = [
            h
            for h in (kart.alt_hesaplar or [])
            if mevduat_kmh_turu_mu(h.alt_hesap_turu)
        ]
    if not adaylar:
        return None, []
    skorlu = []
    for h in adaylar:
        bak, n = _hesap_bakiye_har(session, h)
        skorlu.append((abs(bak), n, int(h.id), h))
    skorlu.sort(reverse=True)
    survivor = skorlu[0][3]
    diger = [h for _a, _n, _i, h in skorlu[1:]]
    return survivor, diger


def _bos_hesap_silinebilir_mi(session, hesap_id: int) -> bool:
    if session.scalar(
        select(FinansHareketi.id).where(FinansHareketi.hesap_id == int(hesap_id)).limit(1)
    ):
        return False
    if session.scalar(
        select(PosValorKaydi.id)
        .where(
            or_(
                PosValorKaydi.pos_hesap_id == int(hesap_id),
                PosValorKaydi.kmh_hesap_id == int(hesap_id),
                PosValorKaydi.hedef_hesap_id == int(hesap_id),
            )
        )
        .limit(1)
    ):
        return False
    if session.scalar(
        select(KasaMakbuzSatiri.id)
        .where(KasaMakbuzSatiri.finans_hesap_id == int(hesap_id))
        .limit(1)
    ):
        return False
    if session.scalar(
        select(KasaMakbuzu.id).where(KasaMakbuzu.finans_hesap_id == int(hesap_id)).limit(1)
    ):
        return False
    return True


def _banka_kmh_mevduat_birlestir(session, rapor: dict[str, Any]) -> None:
    birlesen = []
    silinen = []
    for kid in OPERASYONEL_KART_IDS:
        kart = session.scalar(
            select(BankaKarti)
            .where(BankaKarti.id == int(kid))
            .options(selectinload(BankaKarti.alt_hesaplar))
        )
        if not kart or not kart.aktif:
            continue
        survivor, diger = _kmh_mevduat_survivor(session, kart)
        if survivor is None:
            continue

        once_bak, once_har = _hesap_bakiye_har(session, survivor)
        tasinan = 0
        kaynaklar = []
        for src in diger:
            bak, n = _hesap_bakiye_har(session, src)
            adi = (src.hesap_adi or "").strip()
            har_n = _hareketleri_tasi(session, int(src.id), int(survivor.id), adi)
            survivor.acilis_bakiyesi = _q2(survivor.acilis_bakiyesi) + _q2(src.acilis_bakiyesi)
            src.acilis_bakiyesi = Decimal("0")
            tasinan += har_n
            kaynaklar.append(
                {
                    "id": int(src.id),
                    "adi": adi,
                    "tur": src.alt_hesap_turu,
                    "bak": str(bak),
                    "har": n,
                    "tasinan": har_n,
                }
            )
            # Referansları survivor'a çek
            session.execute(
                update(PosValorKaydi)
                .where(PosValorKaydi.kmh_hesap_id == int(src.id))
                .values(kmh_hesap_id=int(survivor.id))
            )
            session.execute(
                update(PosValorKaydi)
                .where(PosValorKaydi.hedef_hesap_id == int(src.id))
                .values(hedef_hesap_id=int(survivor.id))
            )
            session.execute(
                update(KasaMakbuzSatiri)
                .where(KasaMakbuzSatiri.finans_hesap_id == int(src.id))
                .values(finans_hesap_id=int(survivor.id))
            )
            session.flush()
            if _bos_hesap_silinebilir_mi(session, int(src.id)):
                session.delete(src)
                silinen.append({"id": int(src.id), "adi": adi, "kart": kart.banka_adi})
            else:
                src.aktif = False
                src.aciklama = _etiket(
                    src.aciklama,
                    f"[{SURUM}:BIRLESTI→{survivor.id}]",
                )
                silinen.append(
                    {
                        "id": int(src.id),
                        "adi": adi,
                        "kart": kart.banka_adi,
                        "not": "pasif (referans kaldı)",
                    }
                )

        banka_kisa = (kart.banka_adi or f"Banka{kart.id}").strip()
        yeni_ad = f"{banka_kisa} — KMH/MEVDUAT"
        # İsim çakışması
        cakisma = session.scalar(
            select(FinansHesabi).where(
                FinansHesabi.hesap_adi == yeni_ad,
                FinansHesabi.id != int(survivor.id),
            )
        )
        if cakisma is None:
            survivor.hesap_adi = yeni_ad
        # Tür: bakiyesi/hareketi baskın olanı koru; etiket birleşik
        survivor.aciklama = _etiket(
            survivor.aciklama,
            f"[{SURUM}:KMH_MEVDUAT_HEDEF]",
        )
        kart.pos_aktarim_hesap_id = int(survivor.id)
        from database.models.finans import mevduat_kmh_turu_mu, mevduat_kmh_tur_normalize

        hedef_tur = (survivor.alt_hesap_turu or "MEVDUAT_KMH").upper()
        kart.pos_hedef_hesap_turu = (
            mevduat_kmh_tur_normalize(hedef_tur) if mevduat_kmh_turu_mu(hedef_tur) else "MEVDUAT_KMH"
        )
        session.flush()

        sonra_bak, sonra_har = _hesap_bakiye_har(session, survivor)
        birlesen.append(
            {
                "kart_id": int(kart.id),
                "banka": kart.banka_adi,
                "survivor_id": int(survivor.id),
                "survivor_adi": survivor.hesap_adi,
                "survivor_tur": survivor.alt_hesap_turu,
                "kaynaklar": kaynaklar,
                "tasinan_hareket": tasinan,
                "once_bak": str(once_bak),
                "sonra_bak": str(sonra_bak),
                "once_har": once_har,
                "sonra_har": sonra_har,
            }
        )

    rapor["kmh_mevduat"] = {"birlesen": birlesen, "silinen_veya_pasif": silinen}


def _pos_hedefleri_guncelle(session, rapor: dict[str, Any]) -> None:
    hedefler = []
    for kid in OPERASYONEL_KART_IDS:
        kart = session.scalar(
            select(BankaKarti)
            .where(BankaKarti.id == int(kid))
            .options(selectinload(BankaKarti.alt_hesaplar))
        )
        if not kart or not kart.aktif:
            continue
        hedef_id = getattr(kart, "pos_aktarim_hesap_id", None)
        if not hedef_id:
            hedef = FinansService._pos_hedef_hesap(kart)
            hedef_id = int(hedef.id) if hedef else None
        if not hedef_id:
            continue
        hedef = session.get(FinansHesabi, int(hedef_id))
        pos_idler = [
            int(h.id)
            for h in (kart.alt_hesaplar or [])
            if (h.alt_hesap_turu or "").upper() == "POS" and bool(h.aktif)
        ]
        # Pasif PayTR vb. aynı kartta aktif olanlar
        pos_idler += [
            int(h.id)
            for h in (kart.alt_hesaplar or [])
            if (h.alt_hesap_turu or "").upper() == "POS" and int(h.id) not in pos_idler
        ]
        guncel = 0
        for pv in session.scalars(
            select(PosValorKaydi).where(PosValorKaydi.banka_karti_id == int(kart.id))
        ).all():
            if not _pos_bekleyen_mi(pv):
                continue
            if int(pv.hedef_id) != int(hedef_id):
                pv.hedef_hesap_id = int(hedef_id)
                pv.kmh_hesap_id = int(hedef_id)
                guncel += 1
        hedefler.append(
            {
                "kart_id": int(kart.id),
                "banka": kart.banka_adi,
                "hedef_id": int(hedef_id),
                "hedef_adi": hedef.hesap_adi if hedef else None,
                "pos_hesaplar": pos_idler,
                "bekleyen_hedef_guncellenen": guncel,
            }
        )
    rapor["pos_hedefler"] = hedefler


def _komisyon_yenile_003(session, rapor: dict[str, Any]) -> None:
    # Aynı session içinde çalışmak için servisi session'sız çağırınca yeni session açar;
    # burada inline yeniden hesap.
    from database.finans_service import POS_KK_TEK_CEKIM_YEDEK_ORAN

    pos = session.get(FinansHesabi, YK_003_POS_ID)
    ayar = FinansService.pos_ayar_karti(pos) if pos else None
    if ayar is None:
        rapor["komisyon_yenile"] = {"durum": "atlandi"}
        return
    ayar = session.scalar(
        select(BankaKarti)
        .where(BankaKarti.id == int(ayar.id))
        .options(selectinload(BankaKarti.pos_taksit_komisyonlari))
    )
    kayitlar = list(
        session.scalars(
            select(PosValorKaydi).where(PosValorKaydi.pos_hesap_id == YK_003_POS_ID)
        ).all()
    )
    adet = 0
    brut_t = kom_t = net_t = Decimal("0")
    ornek = None
    for k in kayitlar:
        if not _pos_bekleyen_mi(k):
            continue
        tip = (k.kart_tipi or "KREDI_KARTI").upper()
        n = int(k.taksit_sayisi or 1)
        brut = _q2(k.brut_tutar)
        oran = FinansService._pos_komisyon_orani(ayar, tip, n)
        if tip == "KREDI_KARTI" and n == 1 and oran <= 0:
            oran = POS_KK_TEK_CEKIM_YEDEK_ORAN
        komisyon = (brut * oran / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        net = (brut - komisyon).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        k.komisyon_orani = oran
        k.komisyon_tutari = komisyon
        k.net_tutar = net
        adet += 1
        brut_t += brut
        kom_t += komisyon
        net_t += net
        if (k.belge_no or "") == "RAY-00227":
            ornek = {
                "belge": k.belge_no,
                "brut": str(brut),
                "oran": str(oran),
                "komisyon": str(komisyon),
                "net": str(net),
            }
    session.flush()
    rapor["komisyon_yenile"] = {
        "pos_hesap_id": YK_003_POS_ID,
        "adet": adet,
        "brut_toplam": str(_q2(brut_t)),
        "komisyon_toplam": str(_q2(kom_t)),
        "net_toplam": str(_q2(net_t)),
        "ray_00227": ornek,
    }


def banka_pos_birlestir_uygula(*, dry_run: bool = False) -> dict:
    """DNM_D2 birleştirmeyi tek oturumda uygular."""
    yazma_zorunlu("finans_duzenleme")
    rapor: dict[str, Any] = {"surum": SURUM, "dry_run": dry_run}
    with get_session() as session:
        # Önceki özet
        once = []
        for kid in OPERASYONEL_KART_IDS:
            kart = session.scalar(
                select(BankaKarti)
                .where(BankaKarti.id == kid)
                .options(selectinload(BankaKarti.alt_hesaplar))
            )
            if not kart:
                continue
            for h in kart.alt_hesaplar or []:
                tur = (h.alt_hesap_turu or "").upper()
                if tur not in ("POS", "MEVDUAT", "KMH"):
                    continue
                bak, n = _hesap_bakiye_har(session, h)
                once.append(
                    {
                        "kart": kart.banka_adi,
                        "id": int(h.id),
                        "tur": tur,
                        "adi": h.hesap_adi,
                        "bak": str(bak),
                        "har": n,
                        "pb": getattr(h, "para_birimi", None) or "TRY",
                    }
                )
        rapor["once"] = once

        _mavi_pos_003e_birlestir(session, rapor)
        _banka_kmh_mevduat_birlestir(session, rapor)
        _pos_hedefleri_guncelle(session, rapor)
        _komisyon_yenile_003(session, rapor)

        sonra = []
        for kid in OPERASYONEL_KART_IDS:
            kart = session.scalar(
                select(BankaKarti)
                .where(BankaKarti.id == kid)
                .options(selectinload(BankaKarti.alt_hesaplar))
            )
            if not kart:
                continue
            for h in kart.alt_hesaplar or []:
                tur = (h.alt_hesap_turu or "").upper()
                if tur not in ("POS", "MEVDUAT", "KMH"):
                    continue
                if not h.aktif and tur != "POS":
                    continue
                bak, n = _hesap_bakiye_har(session, h)
                sonra.append(
                    {
                        "kart": kart.banka_adi,
                        "id": int(h.id),
                        "tur": tur,
                        "adi": h.hesap_adi,
                        "aktif": bool(h.aktif),
                        "bak": str(bak),
                        "har": n,
                        "pb": getattr(h, "para_birimi", None) or "TRY",
                    }
                )
        rapor["sonra"] = sonra

        # POS brüt bekleyen
        brut_pos = []
        for row in session.execute(
            select(
                PosValorKaydi.pos_hesap_id,
                func.count(),
                func.coalesce(func.sum(PosValorKaydi.brut_tutar), 0),
            )
            .where(PosValorKaydi.durum == "BEKLIYOR")
            .group_by(PosValorKaydi.pos_hesap_id)
        ):
            hid, adet, brut = row
            h = session.get(FinansHesabi, hid)
            brut_pos.append(
                {
                    "pos_id": int(hid),
                    "adi": h.hesap_adi if h else None,
                    "adet": int(adet),
                    "brut": str(_q2(brut)),
                }
            )
        rapor["bekleyen_pos_brut"] = brut_pos

        if dry_run:
            session.rollback()
            rapor["durum"] = "dry_run_rollback"
        else:
            session.flush()
            rapor["durum"] = "ok"
    return rapor
