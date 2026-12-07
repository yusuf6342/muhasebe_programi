"""Cari açılış farkı ve borç/alacak dekontu — ortak cari defter yazımı.

Muhasebe fişi otomatik üretilmez (açılış ile aynı politika); cari hareket + açık kalem
tek transaction'da yazılır. Gelir/gider niteliği ``hesap_adi`` / işlem türü ile izlenir.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import func, or_, select

from database.access import yazma_zorunlu
from database.cari_acilis_anlam import CARI_ALACAKLI, CARI_BORCLU, acilis_anlami
from database.cari_service import CariService
from database.database import get_session
from database.models.cari import Cari, CariIslem

SIFIR = Decimal("0.00")
ACILIS_ONEK = ("EVB-ACL-", "EVB-AK-", "EVB-DEVIR", "CAB-")


def acilis_evragi_mi(islem_turu: str | None, belge_no: str | None) -> bool:
    """Açılış, cari devir ve açılış düzeltmesi satırı."""
    tur = (islem_turu or "").strip().casefold()
    no = (belge_no or "").strip().upper()
    if tur.startswith("açılış") or tur.startswith("acilis") or tur in {"devir", "cari devir"}:
        return True
    return no.startswith(ACILIS_ONEK)


def acilis_satiri_acilir(
    islem_turu: str | None, belge_no: str | None, kaynak: str | None = None
) -> bool:
    """Cari kartındaki açılış satırı. Kasa açılışı bu kapsama girmez."""
    no = (belge_no or "").strip().upper()
    tur = (islem_turu or "").strip().casefold()
    if no.startswith(ACILIS_ONEK):
        return True
    if tur in {"cari devir", "açılış düzeltmesi", "acilis duzeltmesi", "açılış iptali", "acilis iptali"}:
        return True
    if (kaynak or "") == "cari_islem" and (
        tur.startswith("açılış") or tur.startswith("acilis") or tur in {"devir", "cari devir"}
    ):
        return True
    return False


def kaynakli_devir_mi(islem_turu: str | None, belge_no: str | None) -> bool:
    """İçe aktarılmış veya devir kaynaklı satır: fiziksel silme yerine ters kayıt."""
    tur = (islem_turu or "").strip().casefold()
    no = (belge_no or "").strip().upper()
    if no.startswith(("EVB-ACL-", "EVB-AK-", "EVB-DEVIR")):
        return True
    return tur in {"devir", "cari devir"}
DEKONT_BORC = "BORC"
DEKONT_ALACAK = "ALACAK"
NITELIK_GELIR = "GELIR"
NITELIK_GIDER = "GIDER"
NITELIK_BILANCO = "BILANCO"
NITELIK_YOK = "YOK"


def _q(v) -> Decimal:
    try:
        return Decimal(str(v if v is not None else 0)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    except Exception:
        return SIFIR


class CariDekontService:
    @staticmethod
    def _belge_no(session, on_ek: str) -> str:
        yil = date.today().year
        like = f"{on_ek}-{yil}-%"
        mevcut = list(
            session.scalars(select(CariIslem.belge_no).where(CariIslem.belge_no.like(like))).all()
        )
        sira = 1
        for no in mevcut:
            try:
                sira = max(sira, int(str(no).rsplit("-", 1)[-1]) + 1)
            except ValueError:
                pass
        return f"{on_ek}-{yil}-{sira:04d}"

    @staticmethod
    def acilis_kayitlari(cari_id: int) -> list[dict[str, Any]]:
        """Cariye ait Açılış/devir hareketleri (kaynak belge no ile)."""
        with get_session() as session:
            satirlar = list(
                session.scalars(
                    select(CariIslem)
                    .where(
                        CariIslem.cari_id == int(cari_id),
                        or_(
                            CariIslem.islem_turu.in_(("Açılış", "Devir", "Açılış Düzeltmesi")),
                            CariIslem.belge_no.ilike("EVB-ACL-%"),
                            CariIslem.belge_no.ilike("EVB-AK-%"),
                            CariIslem.belge_no.ilike("EVB-DEVIR%"),
                            CariIslem.belge_no.ilike("CAB-%"),
                        ),
                    )
                    .order_by(CariIslem.tarih.asc(), CariIslem.id.asc())
                ).all()
            )
            out = []
            for s in satirlar:
                borc, alacak = _q(s.borc), _q(s.alacak)
                out.append(
                    {
                        "id": int(s.id),
                        "tarih": s.tarih,
                        "belge_no": s.belge_no or "",
                        "islem_turu": s.islem_turu or "Açılış",
                        "aciklama": s.aciklama or "",
                        "borc": borc,
                        "alacak": alacak,
                        "net": borc - alacak,
                    }
                )
            return out

    @staticmethod
    def acilis_net_ozet(cari_id: int) -> dict[str, Any]:
        kayitlar = CariDekontService.acilis_kayitlari(cari_id)
        borc = sum((k["borc"] for k in kayitlar), SIFIR)
        alacak = sum((k["alacak"] for k in kayitlar), SIFIR)
        net = (borc - alacak).quantize(Decimal("0.01"))
        return {
            "kayitlar": kayitlar,
            "toplam_borc": borc,
            "toplam_alacak": alacak,
            "net": net,
            "net_etiket": "B" if net > 0 else ("A" if net < 0 else "Kapalı"),
            "net_mutlak": abs(net),
        }

    @staticmethod
    def acilis_fark_hesapla(
        cari_id: int, *, hedef_tutar, yon: str
    ) -> dict[str, Any]:
        """Hedef açılış (B/A) − mevcut açılış neti → işlenecek fark."""
        hedef = _q(hedef_tutar)
        y = (yon or "").strip().upper()[:1]
        if hedef == 0 and y not in (CARI_BORCLU, CARI_ALACAKLI):
            y = CARI_BORCLU
        elif y not in (CARI_BORCLU, CARI_ALACAKLI):
            raise ValueError("Yön B (borç) veya A (alacak) olmalıdır.")
        if hedef < 0:
            raise ValueError("Hedef tutar negatif olamaz; yönü B/A ile seçin.")
        ozet = CariDekontService.acilis_net_ozet(cari_id)
        mevcut_net = ozet["net"]  # Borç − Alacak
        hedef_net = hedef if y == CARI_BORCLU else -hedef
        fark_net = (hedef_net - mevcut_net).quantize(Decimal("0.01"))
        if fark_net == 0:
            fark_yon = None
            fark_tutar = SIFIR
        elif fark_net > 0:
            fark_yon = CARI_BORCLU
            fark_tutar = fark_net
        else:
            fark_yon = CARI_ALACAKLI
            fark_tutar = abs(fark_net)
        with get_session() as session:
            cari = session.get(Cari, int(cari_id))
            if cari is None:
                raise ValueError("Cari bulunamadı.")
            tur = cari.cari_turu
        anlam = None
        if fark_yon:
            anlam = acilis_anlami(tur, fark_yon)
        return {
            **ozet,
            "hedef_tutar": hedef,
            "hedef_yon": y,
            "hedef_net": hedef_net,
            "fark_tutar": fark_tutar,
            "fark_yon": fark_yon,
            "fark_anlam": anlam.aciklama if anlam else "Fark yok — yeni hareket üretilmez",
            "muhasebe": anlam.muhasebe_metni if anlam else "—",
        }

    @staticmethod
    def acilis_hedef_uygula(
        cari_id: int,
        *,
        hedef_tutar,
        yon: str,
        tarih: date | None = None,
        aciklama: str | None = None,
        avans_onayli: bool = False,
        istek_anahtari: str | None = None,
    ) -> dict[str, Any]:
        """Hedef açılışa göre yalnız farkı yazar; sıfır farkta kayıt yok."""
        yazma_zorunlu("cari_duzenleme")
        plan = CariDekontService.acilis_fark_hesapla(cari_id, hedef_tutar=hedef_tutar, yon=yon)
        if not plan["fark_yon"] or plan["fark_tutar"] <= 0:
            return {"yazildi": False, "belge_no": None, "plan": plan, "mesaj": "İşlenecek fark yok."}
        tarih_t = tarih or date.today()
        anahtar = (istek_anahtari or "").strip()
        with get_session() as session:
            if anahtar:
                var = session.scalar(
                    select(CariIslem.id).where(
                        CariIslem.aciklama.isnot(None),
                        CariIslem.aciklama.like(f"%[IA:{anahtar}]%"),
                    )
                )
                if var is not None:
                    raise ValueError("Bu işlem anahtarıyla açılış zaten kaydedilmiş.")
                from database.evo_belge_engel_service import schema_hazirla
                from database.models.evo_belge_engel import EvoBelgeEngel

                schema_hazirla()

                silindi = session.scalar(
                    select(EvoBelgeEngel.id).where(
                        EvoBelgeEngel.kaynak_sistem == "CIN",
                        EvoBelgeEngel.kaynak_kimlik == anahtar[:80],
                    )
                )
                if silindi is not None:
                    raise ValueError(
                        "Bu açılış düzeltmesi kalıcı olarak silindi. "
                        "Aynı işlem anahtarıyla yeniden yazılmaz."
                    )
            belge = CariDekontService._belge_no(session, "CAB")
        metin = (aciklama or "Açılış Düzeltmesi").strip() or "Açılış Düzeltmesi"
        if anahtar:
            metin = f"{metin} [IA:{anahtar}]"
        plan = CariDekontService.acilis_fark_hesapla(cari_id, hedef_tutar=hedef_tutar, yon=yon)
        if not plan["fark_yon"] or plan["fark_tutar"] <= 0:
            return {
                "yazildi": False,
                "belge_no": None,
                "plan": plan,
                "mesaj": "Kapsam zaten hedefte. Yeni evrak üretilmedi.",
            }
        islem, anlam = CariService.acilis_bakiyesi_ekle(
            int(cari_id),
            tarih_t,
            tutar=plan["fark_tutar"],
            yon=plan["fark_yon"],
            belge_no=belge,
            aciklama=metin,
            avans_onayli=avans_onayli,
        )
        # Türü düzeltme olarak işaretle (ilk açılış değilse)
        try:
            with get_session() as session:
                kayit = session.get(CariIslem, int(islem.id))
                if kayit is not None and plan["kayitlar"]:
                    kayit.islem_turu = "Açılış Düzeltmesi"
                    session.flush()
        except Exception:
            pass
        return {
            "yazildi": True,
            "belge_no": belge,
            "islem_id": int(getattr(islem, "id", 0) or 0),
            "plan": plan,
            "anlam": anlam.aciklama,
            "muhasebe": anlam.muhasebe_metni,
        }

    @staticmethod
    def acilis_evragi_getir(islem_id: int) -> dict[str, Any]:
        kayit = CariService.acilis_fisi_getir(islem_id=int(islem_id))
        if kayit is None:
            raise ValueError("Açılış evrakı bulunamadı.")
        if not acilis_evragi_mi(kayit.get("islem_turu"), kayit.get("belge_no")):
            raise ValueError("Bu kayıt açılış, devir veya açılış düzeltmesi değil.")
        return kayit

    @staticmethod
    def acilis_evragi_guncelle(
        islem_id: int,
        *,
        tarih: date,
        borc,
        alacak,
        aciklama: str | None,
    ) -> dict[str, Any]:
        """Aynı tutar, yön, tarih ve açıklamada mali etki üretmez."""
        kayit = CariDekontService.acilis_evragi_getir(islem_id)
        borc_t, alacak_t = _q(borc), _q(alacak)
        ayni = (
            kayit["tarih"] == tarih
            and _q(kayit["borc"]) == borc_t
            and _q(kayit["alacak"]) == alacak_t
            and (kayit.get("aciklama") or "") == (aciklama or "")
        )
        if ayni:
            return {**kayit, "degisti": False}
        sonuc = CariService.acilis_fisi_guncelle(
            int(islem_id),
            tarih=tarih,
            borc=borc_t,
            alacak=alacak_t,
            aciklama=aciklama,
        )
        sonuc["degisti"] = True
        return sonuc

    @staticmethod
    def acilis_evragi_iptal(islem_id: int, *, neden: str) -> dict[str, Any]:
        return CariService.acilis_evragi_iptal(int(islem_id), neden=neden)

    @staticmethod
    def dekont_cari_tutarlari(cari_turu: str | None, dekont_tur: str, tutar: Decimal) -> tuple[Decimal, Decimal]:
        """Borç/Alacak dekontunun CariIslem borç/alacak sütunları (açılış anlamı ile uyumlu)."""
        tur = (dekont_tur or "").strip().upper()
        if tur not in (DEKONT_BORC, DEKONT_ALACAK):
            raise ValueError("Dekont türü BORC veya ALACAK olmalıdır.")
        yon = CARI_BORCLU if tur == DEKONT_BORC else CARI_ALACAKLI
        anlam = acilis_anlami(cari_turu, yon)
        t = _q(tutar)
        if t <= 0:
            raise ValueError("Dekont tutarı pozitif olmalıdır.")
        if anlam.kalem_borc:
            return t, SIFIR
        return SIFIR, t

    @staticmethod
    def dekont_kaydet(
        cari_id: int,
        *,
        dekont_tur: str,
        tutar,
        tarih: date | None = None,
        aciklama: str | None = None,
        karsi_nitelik: str = NITELIK_YOK,
        karsi_hesap: str | None = None,
        istek_anahtari: str | None = None,
        belge_no: str | None = None,
    ) -> dict[str, Any]:
        """Borç veya alacak dekontu — cari defter + açık kalem; nakit/stok üretmez."""
        yazma_zorunlu("cari_duzenleme")
        tarih_t = tarih or date.today()
        if tarih_t > date.today():
            raise ValueError("İşlem tarihi gelecek olamaz.")
        t = _q(tutar)
        if t <= 0:
            raise ValueError("Tutar pozitif olmalıdır.")
        nitelik = (karsi_nitelik or NITELIK_YOK).strip().upper()
        if nitelik not in (NITELIK_GELIR, NITELIK_GIDER, NITELIK_BILANCO, NITELIK_YOK):
            raise ValueError("Karşı nitelik GELIR, GIDER, BILANCO veya YOK olmalıdır.")
        anahtar = (istek_anahtari or "").strip()
        with get_session() as session:
            cari = session.get(Cari, int(cari_id))
            if cari is None:
                raise ValueError("Cari bulunamadı.")
            if anahtar:
                var = session.scalar(
                    select(CariIslem.id).where(
                        CariIslem.aciklama.isnot(None),
                        CariIslem.aciklama.like(f"%[IA:{anahtar}]%"),
                    )
                )
                if var is not None:
                    raise ValueError("Bu işlem anahtarıyla dekont zaten kaydedilmiş.")
            borc, alacak = CariDekontService.dekont_cari_tutarlari(
                cari.cari_turu, dekont_tur, t
            )
            on_ek = "CBD" if (dekont_tur or "").upper() == DEKONT_BORC else "CAD"
            belge = (belge_no or "").strip() or CariDekontService._belge_no(session, on_ek)
            if session.scalar(select(CariIslem.id).where(CariIslem.belge_no == belge)):
                raise ValueError(f"Belge no zaten var: {belge}")
            from database.acik_kalem_service import AcikKalemService

            if borc > 0:
                AcikKalemService.borc_etkisi(
                    session, int(cari_id), borc, belge_no=belge, tarih=tarih_t
                )
            else:
                AcikKalemService.alacak_etkisi(
                    session,
                    int(cari_id),
                    alacak,
                    belge_no=belge,
                    tarih=tarih_t,
                    kaynak_tur="DEKONT",
                )
            tur_etiket = (
                "Borç Dekontu"
                if (dekont_tur or "").upper() == DEKONT_BORC
                else "Alacak Dekontu"
            )
            if nitelik == NITELIK_GELIR:
                tur_etiket = f"{tur_etiket} / Gelir"
            elif nitelik == NITELIK_GIDER:
                tur_etiket = f"{tur_etiket} / Gider"
            elif nitelik == NITELIK_BILANCO:
                tur_etiket = f"{tur_etiket} / Bilanço"
            metin = (aciklama or tur_etiket).strip()
            if anahtar:
                metin = f"{metin} [IA:{anahtar}]"
            hesap = (karsi_hesap or "").strip() or None
            if nitelik != NITELIK_YOK and hesap:
                hesap = f"{nitelik}:{hesap}"[:120]
            elif nitelik != NITELIK_YOK:
                hesap = nitelik
            islem = CariIslem(
                cari_id=int(cari_id),
                tarih=tarih_t,
                islem_turu=tur_etiket[:40],
                belge_no=belge,
                aciklama=metin[:250] if metin else tur_etiket,
                borc=borc,
                alacak=alacak,
                hesap_adi=hesap,
            )
            session.add(islem)
            session.flush()
            islem_id = int(islem.id)
        return {
            "id": islem_id,
            "belge_no": belge,
            "islem_turu": tur_etiket,
            "borc": borc,
            "alacak": alacak,
            "tarih": tarih_t,
        }
