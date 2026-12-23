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
KAPSAM_ACILIS = "acilis"
KAPSAM_TARIHLI = "tarihli"
KAPSAM_GUNCEL = "guncel"
KAPSAM_ETIKET = {
    KAPSAM_ACILIS: "Açılış kapsamı (yalnız açılış / devir / açılış düzeltmesi)",
    KAPSAM_TARIHLI: "Tarihli hedef (seçilen gün dahil toplam cari bakiye)",
    KAPSAM_GUNCEL: "Güncel hedef (tüm hareketlerin toplam bakiyesi)",
}


def acilis_evragi_mi(islem_turu: str | None, belge_no: str | None) -> bool:
    """Açılış, cari devir, açılış/bakiye düzeltmesi satırı."""
    tur = (islem_turu or "").strip().casefold()
    no = (belge_no or "").strip().upper()
    if tur.startswith("açılış") or tur.startswith("acilis") or tur in {
        "devir",
        "cari devir",
        "bakiye düzeltmesi",
        "bakiye duzeltmesi",
    }:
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
    if tur in {
        "cari devir",
        "açılış düzeltmesi",
        "acilis duzeltmesi",
        "açılış iptali",
        "acilis iptali",
        "bakiye düzeltmesi",
        "bakiye duzeltmesi",
    }:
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


def dekont_turu(islem_turu: str | None) -> str | None:
    """Borç veya alacak dekontu. Açılış / fatura / tahsilat bu kapsama girmez."""
    tur = (islem_turu or "").strip().casefold()
    if "alacak dekont" in tur:
        return DEKONT_ALACAK
    if "borç dekont" in tur or "borc dekont" in tur:
        return DEKONT_BORC
    return None


def dekont_mi(islem_turu: str | None, belge_no: str | None = None) -> bool:
    return dekont_turu(islem_turu) is not None


def _nitelik_ayir(hesap_adi: str | None) -> tuple[str, str]:
    ham = (hesap_adi or "").strip()
    ust = ham.upper()
    for kod in (NITELIK_GELIR, NITELIK_GIDER, NITELIK_BILANCO):
        if ust == kod:
            return kod, ""
        if ust.startswith(kod + ":"):
            return kod, ham.split(":", 1)[1].strip()
    return NITELIK_YOK, ham


def _hesap_yaz(nitelik: str, karsi_hesap: str | None) -> str | None:
    hesap = (karsi_hesap or "").strip() or None
    if nitelik != NITELIK_YOK and hesap:
        return f"{nitelik}:{hesap}"[:120]
    if nitelik != NITELIK_YOK:
        return nitelik
    return hesap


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
        from database.models.finans import FinansBelgeNoRezerv

        try:
            rezerve = list(
                session.scalars(
                    select(FinansBelgeNoRezerv.belge_no).where(FinansBelgeNoRezerv.belge_no.like(like))
                ).all()
            )
        except Exception:
            rezerve = []
        sira = 1
        for no in list(mevcut) + list(rezerve):
            try:
                sira = max(sira, int(str(no).rsplit("-", 1)[-1]) + 1)
            except ValueError:
                pass
        return f"{on_ek}-{yil}-{sira:04d}"

    @staticmethod
    def acilis_kayitlari(cari_id: int) -> list[dict[str, Any]]:
        """Cariye ait Açılış/devir hareketleri (kaynak belge no ile).

        ``Bakiye Düzeltmesi`` (tarihli/güncel hedef) açılış kapsamına girmez.
        """
        with get_session() as session:
            satirlar = list(
                session.scalars(
                    select(CariIslem)
                    .where(
                        CariIslem.cari_id == int(cari_id),
                        or_(
                            CariIslem.islem_turu.in_(("Açılış", "Devir", "Açılış Düzeltmesi", "AÇILIŞ")),
                            CariIslem.belge_no.ilike("EVB-ACL-%"),
                            CariIslem.belge_no.ilike("EVB-AK-%"),
                            CariIslem.belge_no.ilike("EVB-DEVIR%"),
                            CariIslem.belge_no.ilike("CAB-%"),
                        ),
                    )
                    .order_by(CariIslem.tarih.asc(), CariIslem.id.asc())
                ).all()
            )
            satirlar = [
                s
                for s in satirlar
                if (s.islem_turu or "").strip().casefold()
                not in {"bakiye düzeltmesi", "bakiye duzeltmesi"}
            ]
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
    def _mevcut_net(
        cari_id: int,
        *,
        kapsam: str,
        as_of: date | None = None,
        exclude_belge_no: str | None = None,
    ) -> dict[str, Any]:
        """Kapsama göre mevcut net (Borç − Alacak)."""
        k = (kapsam or KAPSAM_ACILIS).strip().lower()
        if k not in KAPSAM_ETIKET:
            raise ValueError("Kapsam açılış, tarihli veya güncel olmalıdır.")
        ozet = CariDekontService.acilis_net_ozet(cari_id)
        if k == KAPSAM_ACILIS:
            return {
                "mevcut_net": ozet["net"],
                "mevcut_etiket": ozet["net_etiket"],
                "mevcut_mutlak": ozet["net_mutlak"],
                "as_of": None,
                "acilis_ozet": ozet,
            }
        from database.cari_bakiye_service import net_bakiye

        if k == KAPSAM_TARIHLI:
            if as_of is None:
                raise ValueError("Tarihli hedef için tarih zorunludur.")
            nb = net_bakiye(
                int(cari_id),
                as_of_datetime=as_of,
                strict_before=False,
                exclude_belge_no=exclude_belge_no,
            )
        else:
            nb = net_bakiye(
                int(cari_id),
                as_of_datetime=None,
                exclude_belge_no=exclude_belge_no,
            )
        mevcut = _q(nb.get("bakiye"))
        return {
            "mevcut_net": mevcut,
            "mevcut_etiket": "B" if mevcut > 0 else ("A" if mevcut < 0 else "Kapalı"),
            "mevcut_mutlak": abs(mevcut),
            "as_of": nb.get("as_of"),
            "acilis_ozet": ozet,
            "toplam_borc": _q(nb.get("toplam_borc")),
            "toplam_alacak": _q(nb.get("toplam_alacak")),
            "hareket_sayisi": nb.get("hareket_sayisi"),
        }

    @staticmethod
    def acilis_fark_hesapla(
        cari_id: int,
        *,
        hedef_tutar,
        yon: str,
        kapsam: str = KAPSAM_ACILIS,
        as_of: date | None = None,
        exclude_belge_no: str | None = None,
    ) -> dict[str, Any]:
        """Hedef (B/A) − seçili kapsam neti → işlenecek fark.

        Net = Borç − Alacak. İşaretli hedef = +tutar (B) veya −tutar (A).
        Fark = işaretli hedef − mevcut net.
        Pozitif fark → Borç sütunu; negatif fark → Alacak sütunu.
        ``fark_yon`` sütun kodudur (B/A); cari türüne göre ters çevrilmez.
        """
        from database.cari_acilis_anlam import kayitli_acilis_anlami

        k = (kapsam or KAPSAM_ACILIS).strip().lower()
        if k not in KAPSAM_ETIKET:
            raise ValueError("Kapsam açılış, tarihli veya güncel olmalıdır.")
        hedef = _q(hedef_tutar)
        y = (yon or "").strip().upper()[:1]
        if hedef == 0 and y not in (CARI_BORCLU, CARI_ALACAKLI):
            y = CARI_BORCLU
        elif y not in (CARI_BORCLU, CARI_ALACAKLI):
            raise ValueError("Yön B (borç) veya A (alacak) olmalıdır.")
        if hedef < 0:
            raise ValueError("Hedef tutar negatif olamaz; yönü B/A ile seçin.")
        mevcut_bilgi = CariDekontService._mevcut_net(
            int(cari_id), kapsam=k, as_of=as_of, exclude_belge_no=exclude_belge_no
        )
        ozet = mevcut_bilgi["acilis_ozet"]
        mevcut_net = mevcut_bilgi["mevcut_net"]
        hedef_net = hedef if y == CARI_BORCLU else -hedef
        fark_net = (hedef_net - mevcut_net).quantize(Decimal("0.01"))
        if fark_net == 0:
            fark_yon = None
            fark_tutar = SIFIR
            fark_borc = SIFIR
            fark_alacak = SIFIR
        elif fark_net > 0:
            fark_yon = CARI_BORCLU
            fark_tutar = fark_net
            fark_borc = fark_tutar
            fark_alacak = SIFIR
        else:
            fark_yon = CARI_ALACAKLI
            fark_tutar = abs(fark_net)
            fark_borc = SIFIR
            fark_alacak = fark_tutar
        with get_session() as session:
            cari = session.get(Cari, int(cari_id))
            if cari is None:
                raise ValueError("Cari bulunamadı.")
            tur = cari.cari_turu
            cari_kodu = getattr(cari, "cari_kodu", None) or ""
            cari_unvan = getattr(cari, "unvan", None) or ""
        anlam = None
        if fark_yon:
            anlam = kayitli_acilis_anlami(tur, fark_borc, fark_alacak)
        # Güncel beklenen: tarihli düzeltme bugünkü bakiyeyi de aynı tutarda kaydırır
        from database.cari_bakiye_service import net_bakiye

        guncel_nb = net_bakiye(int(cari_id), exclude_belge_no=exclude_belge_no)
        guncel_net = _q(guncel_nb.get("bakiye"))
        sonrasi_guncel = (guncel_net + fark_net).quantize(Decimal("0.01"))
        return {
            **ozet,
            "cari_id": int(cari_id),
            "cari_kodu": cari_kodu,
            "cari_unvan": cari_unvan,
            "cari_turu": tur,
            "kapsam": k,
            "kapsam_etiket": KAPSAM_ETIKET[k],
            "as_of": mevcut_bilgi.get("as_of"),
            "mevcut_net": mevcut_net,
            "net": mevcut_net,
            "net_etiket": mevcut_bilgi["mevcut_etiket"],
            "net_mutlak": mevcut_bilgi["mevcut_mutlak"],
            "hedef_tutar": hedef,
            "hedef_yon": y,
            "hedef_net": hedef_net,
            "fark_net": fark_net,
            "fark_tutar": fark_tutar,
            "fark_yon": fark_yon,
            "fark_borc": fark_borc,
            "fark_alacak": fark_alacak,
            "fark_sutun": (
                "Borç" if fark_borc > 0 else ("Alacak" if fark_alacak > 0 else None)
            ),
            "fark_anlam": anlam.aciklama if anlam else "Fark yok — yeni hareket üretilmez",
            "muhasebe": anlam.muhasebe_metni if anlam else "—",
            "sonrasi_net": hedef_net,
            "guncel_net": guncel_net,
            "sonrasi_guncel_net": sonrasi_guncel,
            "hareket_sayisi": mevcut_bilgi.get("hareket_sayisi"),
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
        kapsam: str = KAPSAM_ACILIS,
        as_of: date | None = None,
        exclude_belge_no: str | None = None,
    ) -> dict[str, Any]:
        """Hedefe göre yalnız farkı yazar; sıfır farkta kayıt yok.

        ``kapsam``: acilis | tarihli | guncel.
        Tarihli/güncelde mali etki ``tarih`` (yoksa as_of / bugün) üzerinedir.
        Fark Borç/Alacak sütununa net formülle yazılır.
        """
        from database.cari_acilis_anlam import kayitli_acilis_anlami

        yazma_zorunlu("cari_duzenleme")
        k = (kapsam or KAPSAM_ACILIS).strip().lower()
        if k == KAPSAM_TARIHLI:
            as_of_t = as_of or tarih
            if as_of_t is None:
                raise ValueError("Tarihli hedef için tarih zorunludur.")
        else:
            as_of_t = as_of
        plan_kw = dict(
            hedef_tutar=hedef_tutar,
            yon=yon,
            kapsam=k,
            as_of=as_of_t if k == KAPSAM_TARIHLI else None,
            exclude_belge_no=exclude_belge_no,
        )
        plan = CariDekontService.acilis_fark_hesapla(cari_id, **plan_kw)
        if not plan["fark_yon"] or plan["fark_tutar"] <= 0:
            return {"yazildi": False, "belge_no": None, "plan": plan, "mesaj": "İşlenecek fark yok."}
        if k == KAPSAM_TARIHLI:
            tarih_t = tarih or as_of_t
        elif k == KAPSAM_GUNCEL:
            tarih_t = tarih or date.today()
        else:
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
        if k == KAPSAM_ACILIS:
            varsayilan_ack = "Açılış Düzeltmesi"
            tur_etiket = "Açılış Düzeltmesi"
        else:
            varsayilan_ack = "Bakiye Düzeltmesi"
            tur_etiket = "Bakiye Düzeltmesi"
        metin = (aciklama or varsayilan_ack).strip() or varsayilan_ack
        if anahtar:
            metin = f"{metin} [IA:{anahtar}]"
        # Kaydetmeden hemen önce güncel bakiyeyi yeniden doğrula
        plan = CariDekontService.acilis_fark_hesapla(cari_id, **plan_kw)
        if not plan["fark_yon"] or plan["fark_tutar"] <= 0:
            return {
                "yazildi": False,
                "belge_no": None,
                "plan": plan,
                "mesaj": "Kapsam zaten hedefte. Yeni evrak üretilmedi.",
            }
        borc = _q(plan.get("fark_borc"))
        alacak = _q(plan.get("fark_alacak"))
        if borc > 0 and alacak > 0:
            raise ValueError("Açılış farkında borç ve alacak birlikte olamaz.")
        if borc <= 0 and alacak <= 0:
            return {
                "yazildi": False,
                "belge_no": None,
                "plan": plan,
                "mesaj": "İşlenecek fark yok.",
            }
        if avans_onayli and alacak > 0:
            from database.cari_acilis_anlam import AVANS_ETIKETI

            if AVANS_ETIKETI not in metin:
                metin = f"{metin} {AVANS_ETIKETI}"
        islem = CariService.acilis_fisi_ekle(
            int(cari_id),
            tarih_t,
            borc=borc,
            alacak=alacak,
            belge_no=belge,
            aciklama=metin,
        )
        try:
            with get_session() as session:
                kayit = session.get(CariIslem, int(islem.id))
                if kayit is not None:
                    if k == KAPSAM_ACILIS and plan.get("kayitlar"):
                        kayit.islem_turu = tur_etiket
                    elif k != KAPSAM_ACILIS:
                        kayit.islem_turu = tur_etiket
                    session.flush()
        except Exception:
            pass
        anlam = kayitli_acilis_anlami(plan.get("cari_turu"), borc, alacak, metin)
        return {
            "yazildi": True,
            "belge_no": belge,
            "islem_id": int(getattr(islem, "id", 0) or 0),
            "plan": plan,
            "anlam": anlam.aciklama,
            "muhasebe": anlam.muhasebe_metni,
            "mali_tarih": tarih_t,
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
            from database.gider_kart_odeme_service import _rezerv_sema
            from database.models.finans import FinansBelgeNoRezerv

            _rezerv_sema(session)
            if session.get(FinansBelgeNoRezerv, belge) is not None:
                raise ValueError(f"Belge no kalıcı silinmiş ve yeniden kullanılamaz: {belge}")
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
            hesap = _hesap_yaz(nitelik, karsi_hesap)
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

    @staticmethod
    def _dekont_kaydi(session, islem_id: int):
        islem = session.get(CariIslem, int(islem_id))
        if islem is None:
            raise ValueError("Dekont bulunamadı.")
        if not dekont_mi(islem.islem_turu, islem.belge_no):
            raise ValueError(
                f"Seçilen kayıt dekont değil: {islem.islem_turu or '—'} {islem.belge_no or '—'}"
            )
        return islem

    @staticmethod
    def _dekont_sozluk(session, islem) -> dict[str, Any]:
        cari = session.get(Cari, int(islem.cari_id))
        nitelik, karsi = _nitelik_ayir(islem.hesap_adi)
        borc, alacak = _q(islem.borc), _q(islem.alacak)
        return {
            "id": int(islem.id),
            "cari_id": int(islem.cari_id),
            "cari_kodu": getattr(cari, "cari_kodu", "") or "",
            "cari_unvan": getattr(cari, "unvan", "") or "",
            "cari_turu": getattr(cari, "cari_turu", "") or "",
            "tarih": islem.tarih,
            "islem_turu": islem.islem_turu or "",
            "dekont_tur": dekont_turu(islem.islem_turu),
            "belge_no": islem.belge_no or "",
            "aciklama": islem.aciklama or "",
            "borc": borc,
            "alacak": alacak,
            "tutar": borc if borc > 0 else alacak,
            "hesap_adi": islem.hesap_adi or "",
            "karsi_nitelik": nitelik,
            "karsi_hesap": karsi,
            "para_birimi": (islem.para_birimi or "TRY").upper(),
            "kur": islem.kur,
            "doviz_borc": _q(islem.doviz_borc),
            "doviz_alacak": _q(islem.doviz_alacak),
            "karsi_cari_id": islem.karsi_cari_id,
        }

    @staticmethod
    def dekont_getir(islem_id: int) -> dict[str, Any]:
        with get_session() as session:
            return CariDekontService._dekont_sozluk(
                session, CariDekontService._dekont_kaydi(session, islem_id)
            )

    @staticmethod
    def dekont_id_bul(
        *, belge_no: str, cari_id: int | None = None, islem_turu: str | None = None
    ) -> int:
        belge = (belge_no or "").strip()
        if not belge:
            raise ValueError("Belge numarası yok.")
        with get_session() as session:
            sorgu = select(CariIslem).where(CariIslem.belge_no == belge)
            if cari_id is not None:
                sorgu = sorgu.where(CariIslem.cari_id == int(cari_id))
            aday = [k for k in session.scalars(sorgu).all() if dekont_mi(k.islem_turu)]
            istenen = dekont_turu(islem_turu)
            if istenen:
                aday = [k for k in aday if dekont_turu(k.islem_turu) == istenen]
            if len(aday) != 1:
                raise ValueError(
                    f"{belge} için tek dekont bulunamadı. Başka belge açılmadı."
                )
            return int(aday[0].id)

    @staticmethod
    def dekont_guncelle(
        islem_id: int,
        *,
        tarih: date,
        tutar,
        aciklama: str | None = None,
        karsi_nitelik: str = NITELIK_YOK,
        karsi_hesap: str | None = None,
        cari_id: int | None = None,
    ) -> dict[str, Any]:
        """Aynı dekontu günceller. Yeni belge veya ikinci hareket üretmez."""
        yazma_zorunlu("cari_duzenleme", mesaj="Dekont düzenlemek için cari düzenleme yetkisi gerekir.")
        from database.acik_kalem_service import AcikKalemService
        from database.muhasebe_service import kapali_donem_zorunlu_degil

        if tarih > date.today():
            raise ValueError("İşlem tarihi gelecek olamaz.")
        t = _q(tutar)
        if t <= 0:
            raise ValueError("Tutar pozitif olmalıdır.")
        nitelik = (karsi_nitelik or NITELIK_YOK).strip().upper()
        if nitelik not in (NITELIK_GELIR, NITELIK_GIDER, NITELIK_BILANCO, NITELIK_YOK):
            raise ValueError("Karşı nitelik GELIR, GIDER, BILANCO veya YOK olmalıdır.")
        with get_session() as session:
            islem = CariDekontService._dekont_kaydi(session, islem_id)
            para = (islem.para_birimi or "TRY").upper()
            eski_cari = int(islem.cari_id)
            yeni_cari = int(cari_id) if cari_id is not None else eski_cari
            mevcut_tutar = _q(islem.borc) if _q(islem.borc) > 0 else _q(islem.alacak)
            if para != "TRY" and (
                t != mevcut_tutar or tarih != islem.tarih or yeni_cari != eski_cari
            ):
                raise ValueError(
                    "Dövizli dekontun tutarı, tarihi veya carisi bu ekrandan değiştirilmez. "
                    "Para birimi ve kur korundu."
                )
            kapali_donem_zorunlu_degil(session, islem.tarih, "Dekont")
            kapali_donem_zorunlu_degil(session, tarih, "Dekont")
            cari = session.get(Cari, yeni_cari)
            if cari is None:
                raise ValueError("Cari bulunamadı.")
            belge = (islem.belge_no or "").strip()
            paylasan = session.scalar(
                select(CariIslem.id).where(
                    CariIslem.id != int(islem.id),
                    CariIslem.belge_no == belge,
                )
            )
            if paylasan is not None:
                raise ValueError(f"{belge} başka bir hareketle paylaşılıyor. Güncellenmedi.")
            borc, alacak = CariDekontService.dekont_cari_tutarlari(
                cari.cari_turu, dekont_turu(islem.islem_turu), t
            )
            tur_etiket = (
                "Borç Dekontu" if dekont_turu(islem.islem_turu) == DEKONT_BORC else "Alacak Dekontu"
            )
            if nitelik == NITELIK_GELIR:
                tur_etiket = f"{tur_etiket} / Gelir"
            elif nitelik == NITELIK_GIDER:
                tur_etiket = f"{tur_etiket} / Gider"
            elif nitelik == NITELIK_BILANCO:
                tur_etiket = f"{tur_etiket} / Bilanço"
            import re

            metin = ((aciklama if aciklama is not None else islem.aciklama) or tur_etiket).strip()
            ia = re.search(r"\[IA:([0-9a-fA-F-]{8,64})\]", islem.aciklama or "")
            if ia and f"[IA:{ia.group(1)}]" not in metin:
                metin = f"{metin} [IA:{ia.group(1)}]"
            hesap = _hesap_yaz(nitelik, karsi_hesap)
            ayni = (
                eski_cari == yeni_cari
                and islem.tarih == tarih
                and _q(islem.borc) == borc
                and _q(islem.alacak) == alacak
                and (islem.aciklama or "") == metin
                and (islem.hesap_adi or None) == hesap
                and (islem.islem_turu or "") == tur_etiket[:40]
            )
            if ayni:
                sonuc = CariDekontService._dekont_sozluk(session, islem)
                sonuc["degisti"] = False
                return sonuc
            mali = (
                eski_cari != yeni_cari
                or islem.tarih != tarih
                or _q(islem.borc) != borc
                or _q(islem.alacak) != alacak
            )
            if mali:
                AcikKalemService.belge_kalemlerini_sil(
                    session, belge, eski_cari, neden=f"Dekont güncelleme {belge}"
                )
                if yeni_cari != eski_cari:
                    AcikKalemService.belge_kalemlerini_sil(
                        session, belge, yeni_cari, neden=f"Dekont güncelleme {belge}"
                    )
            islem.cari_id = yeni_cari
            islem.tarih = tarih
            islem.borc = borc
            islem.alacak = alacak
            islem.aciklama = metin[:500]
            islem.hesap_adi = hesap
            islem.islem_turu = tur_etiket[:40]
            session.flush()
            if mali:
                if borc > 0:
                    AcikKalemService.borc_etkisi(
                        session, yeni_cari, borc, belge_no=belge, tarih=tarih
                    )
                else:
                    AcikKalemService.alacak_etkisi(
                        session,
                        yeni_cari,
                        alacak,
                        belge_no=belge,
                        tarih=tarih,
                        kaynak_tur="DEKONT",
                    )
                session.flush()
            sonuc = CariDekontService._dekont_sozluk(session, islem)
            sonuc["degisti"] = True
            return sonuc

    @staticmethod
    def dekont_silme_ozeti(islem_id: int) -> dict[str, Any]:
        from database.models.cari import CariKapatma, SatisHareketi
        from database.models.finans import FinansHareketi

        with get_session() as session:
            islem = CariDekontService._dekont_kaydi(session, islem_id)
            kayit = CariDekontService._dekont_sozluk(session, islem)
            belge = kayit["belge_no"]
            cari_id = kayit["cari_id"]
            kalemler = list(
                session.scalars(
                    select(SatisHareketi).where(
                        SatisHareketi.cari_id == cari_id,
                        SatisHareketi.belge_no == belge,
                    )
                ).all()
            )
            kapatma = list(
                session.scalars(
                    select(CariKapatma).where(
                        CariKapatma.cari_id == cari_id,
                        CariKapatma.iptal.is_(False),
                        or_(
                            CariKapatma.kaynak_belge_no == belge,
                            CariKapatma.hedef_hareket_id.in_([int(k.id) for k in kalemler] or [-1]),
                        ),
                    )
                ).all()
            )
            finans = list(
                session.scalars(select(FinansHareketi).where(FinansHareketi.belge_no == belge)).all()
            )
            kayit["kalem_sayisi"] = len(kalemler)
            kayit["kapatma_sayisi"] = len(kapatma)
            kayit["finans_sayisi"] = len(finans)
            kayit["kalan_acik"] = sum((_q(k.kalan_acik_tutar) for k in kalemler), SIFIR)
            return kayit

    @staticmethod
    def dekont_kalici_sil(islem_id: int, *, neden: str) -> dict[str, Any]:
        """Yalnız seçilen dekontu ve ona ait açık kalem etkisini kaldırır."""
        yazma_zorunlu(
            "cari_duzenleme",
            "iptal",
            mesaj="Dekont silmek için cari düzenleme ve iptal yetkisi gerekir.",
        )
        neden_t = (neden or "").strip()
        if not neden_t:
            raise ValueError("Silme nedeni yazın.")
        from database.acik_kalem_service import AcikKalemService
        from database.deleted_record_service import AuditDeleteService
        from database.gider_kart_odeme_service import _belge_no_rezerve_et
        from database.models.cari import SatisHareketi
        from database.models.finans import FinansHareketi
        from database.muhasebe_service import kapali_donem_zorunlu_degil

        AuditDeleteService.schema_hazirla()
        with get_session() as session:
            islem = session.get(CariIslem, int(islem_id))
            if islem is None:
                return {"silindi": False, "durum": "yok", "islem_id": int(islem_id)}
            if not dekont_mi(islem.islem_turu, islem.belge_no):
                raise ValueError(
                    f"Kalıcı silme bu kayıt için dekont servisini kullanmaz: "
                    f"{islem.islem_turu or '—'} {islem.belge_no or '—'}"
                )
            kapali_donem_zorunlu_degil(session, islem.tarih, "Dekont")
            belge = (islem.belge_no or "").strip()
            cari_id = int(islem.cari_id)
            paylasan = session.scalar(
                select(CariIslem.id).where(
                    CariIslem.id != int(islem.id),
                    CariIslem.belge_no == belge,
                )
            )
            if paylasan is not None:
                raise ValueError(f"{belge} başka bir hareketle paylaşılıyor. Silinmedi.")
            finans_var = session.scalar(
                select(FinansHareketi.id).where(FinansHareketi.belge_no == belge)
            )
            if finans_var is not None:
                raise ValueError(
                    f"{belge} için finans hareketi var. Dekont silmesi bu hareketi kaldırmaz; işlem durdu."
                )
            kalemler = [
                {
                    "id": int(k.id),
                    "satis_tutari": str(k.satis_tutari or 0),
                    "kalan_acik_tutar": str(k.kalan_acik_tutar or 0),
                }
                for k in session.scalars(
                    select(SatisHareketi).where(
                        SatisHareketi.cari_id == cari_id,
                        SatisHareketi.belge_no == belge,
                    )
                ).all()
            ]
            tutar = _q(islem.borc) + _q(islem.alacak)
            AuditDeleteService.log_cancel_snapshot(
                "cari_dekont",
                int(islem.id),
                reason=neden_t[:100],
                note="Dekont kalıcı silindi",
                snapshot={
                    "entity": {
                        "islem_id": int(islem.id),
                        "belge_no": belge,
                        "cari_id": cari_id,
                        "islem_turu": islem.islem_turu,
                        "tarih": str(islem.tarih),
                        "borc": str(islem.borc or 0),
                        "alacak": str(islem.alacak or 0),
                        "aciklama": islem.aciklama,
                        "hesap_adi": islem.hesap_adi,
                        "para_birimi": islem.para_birimi,
                        "kur": str(islem.kur or 1),
                    },
                    "kalemler": kalemler,
                },
                record_code=belge,
                amount=tutar,
                module="cari",
                session=session,
            )
            AcikKalemService.belge_kalemlerini_sil(
                session, belge, cari_id, neden=neden_t
            )
            _belge_no_rezerve_et(session, belge, evrak_turu="CARI_DEKONT", neden=neden_t)
            sonuc = {
                "silindi": True,
                "islem_id": int(islem.id),
                "belge_no": belge,
                "cari_id": cari_id,
                "tutar": tutar,
            }
            session.delete(islem)
            session.flush()
            return sonuc
