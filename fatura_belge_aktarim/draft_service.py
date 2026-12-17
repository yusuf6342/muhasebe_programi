"""Taslak yönetimi, doğrulama ve kesin kayıt."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select

from database.access import yazma_zorunlu
from database.alis_faturasi_service import AlisFaturasiService
from database.cari_service import CariService
from database.database import get_session
from database.fatura_kdv_service import kdv_deger
from database.satis_faturasi_service import SatisFaturasiService
from database.session_manager import oturum
from fatura_belge_aktarim.json_codec import dumps_accounting, to_decimal
from fatura_belge_aktarim.matching import PartyMatchingService, ProductMatchingService
from fatura_belge_aktarim.models import (
    InvoiceImportAudit,
    InvoiceImportDraft,
    InvoiceImportFile,
    InvoiceImportLine,
    PartyMatchRule,
    ProductMatchRule,
)
from fatura_belge_aktarim.normalize import tarih_tr

MAL_KABUL_DURUMLARI = ("mal_geldi", "mal_bekleniyor", "irsaliyeden")
SATIS_TESLIM_DURUMLARI = ("teslim_edildi", "teslim_bekleniyor", "irsaliye_sevk")

_BELGE_BIRIM = {
    "ADET": "Adet",
    "AD": "Adet",
    "ADT": "Adet",
    "AD.": "Adet",
    "PCS": "Adet",
    "PIECE": "Adet",
    "C62": "Adet",
    "KG": "Kg",
    "KGM": "Kg",
    "KILOGRAM": "Kg",
    "M": "Metre",
    "MTR": "Metre",
    "MT": "Metre",
    "METRE": "Metre",
    "KOLİ": "Koli",
    "KOLI": "Koli",
    "PAKET": "Paket",
    "PKT": "Paket",
    "TORBA": "Torba",
    "BOY": "Boy",
    "TOP": "Top",
}


def belge_birim_adi(ham: str | None) -> str:
    """Belge birimini kart birim adına çevirir; tanınmayan adı olduğu gibi bırakır."""
    raw = " ".join(str(ham or "").split())
    if not raw:
        return ""
    return _BELGE_BIRIM.get(raw.upper(), raw)


def aktarim_satir_miktar_fiyat(satir, stok) -> tuple[Decimal, str, Decimal]:
    """Dosyadan gelen miktar, birim ve birim fiyatı belge satırına bir kez taşır.

    Kartta tanımlı birim korunur; stok miktarı kayıtta kart katsayısıyla bir kez çevrilir.
    Eşleşme katsayısı kart katsayısıyla çelişirse veya birim kartta yoksa ve katsayı
    dönüşümü yoksa kayıt durur. Katsayı 1, karttaki farklı katsayının yerine geçmez.
    """
    from database.stok_service import StokService, birim_anahtari

    miktar = Decimal(str(getattr(satir, "miktar", None) or 0))
    fiyat = Decimal(str(getattr(satir, "birim_fiyat", None) or 0))
    birim = belge_birim_adi(getattr(satir, "birim", None))
    ham_carpan = getattr(satir, "birim_carpan", None)
    eslesme = Decimal("1") if ham_carpan in (None, "") else Decimal(str(ham_carpan))
    if eslesme <= 0:
        raise ValueError(
            f"Satır {getattr(satir, 'sira', '')}: birim katsayısı sıfır veya negatif; kayıt yapılmadı."
        )
    if getattr(satir, "match_status", "") == "hizmet" or stok is None:
        return miktar, birim or "Adet", fiyat

    ana = (getattr(stok, "birim", None) or "Adet").strip() or "Adet"
    if not birim:
        birim = ana
    kart_birim = None
    if birim_anahtari(birim) == birim_anahtari(ana):
        kart_birim = ana
    else:
        for kayit in getattr(stok, "birimler", None) or []:
            if birim_anahtari(getattr(kayit, "birim_adi", None)) == birim_anahtari(birim):
                if getattr(kayit, "aktif", True) is False:
                    continue
                kart_birim = getattr(kayit, "birim_adi", birim)
                break
    if kart_birim is not None:
        kart_carpan = StokService.birim_carpani_bul(stok, kart_birim, ana) or Decimal("1")
        if eslesme != 1 and eslesme != kart_carpan:
            raise ValueError(
                f"Satır {getattr(satir, 'sira', '')}: eşleşme katsayısı {eslesme} "
                f"kart katsayısı {kart_carpan} ile uyuşmuyor. Katsayı iki kez uygulanmadı."
            )
        return miktar, kart_birim, fiyat
    if eslesme == 1:
        raise ValueError(
            f"Satır {getattr(satir, 'sira', '')}: «{birim}» birimi stok kartında tanımlı değil "
            f"ve dönüşüm katsayısı yok. Katsayı 1 kabul edilmedi."
        )
    # Kartta olmayan satıcı birimi: eşleşme katsayısı ana birime bir kez çevrilir, fiyat ters yönde.
    return miktar * eslesme, ana, fiyat / eslesme


def _q2(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def satir_tutar_hatalari(
    sira: int,
    miktar: Decimal | None,
    birim_fiyat: Decimal | None,
    iskonto_orani: Decimal | None,
    kdv_orani: Decimal | None,
    satir_toplam: Decimal | None,
) -> list[str]:
    """Satırın kendi tutarı. Genel toplamın tutması bu hataları kapatmaz."""
    hatalar: list[str] = []
    if kdv_orani is None:
        hatalar.append(
            f"Satır {sira}: KDV oranı okunamadı. Belgedeki KDV oranını bu satıra yazın. "
            "Boş oran %0 kabul edilmez ve tutarı tutturmak için oran üretilmez."
        )
    if (
        miktar is not None
        and miktar > 0
        and birim_fiyat is not None
        and satir_toplam is not None
    ):
        isk = (iskonto_orani or Decimal("0")) / Decimal("100")
        net = _q2(miktar * birim_fiyat * (Decimal("1") - isk))
        belge_net = _q2(satir_toplam)
        if abs(net - belge_net) > Decimal("0.05"):
            hatalar.append(
                f"Satır {sira}: KDV hariç birim fiyat ile satır tutarı uyuşmuyor. "
                f"Miktar {miktar} × fiyat {birim_fiyat} = {net}; belgedeki satır tutarı {belge_net}. "
                "Birim fiyat KDV dahil yazılmış olabilir. KDV hariç fiyatı belgedeki satırdan kontrol edin. "
                "Genel toplam tutsa da bu satır kayda hazır sayılmaz."
            )
    return hatalar


class InvoiceDraftService:
    _schema_hazir = False

    @classmethod
    def ensure_schema(cls, eng=None) -> None:
        """create_all + eski DB için mal_kabul_durumu kolonu."""
        if cls._schema_hazir and eng is None:
            return
        from database.database import Base, engine as default_engine
        from sqlalchemy import text

        bag = eng if eng is not None else default_engine
        if bag is None:
            return
        Base.metadata.create_all(
            bind=bag,
            tables=[
                InvoiceImportDraft.__table__,
                InvoiceImportFile.__table__,
                InvoiceImportLine.__table__,
                InvoiceImportAudit.__table__,
                PartyMatchRule.__table__,
                ProductMatchRule.__table__,
            ],
        )
        alterler = (
            'ALTER TABLE "invoice_import_drafts" ADD COLUMN "mal_kabul_durumu" VARCHAR(40)',
            'ALTER TABLE "invoice_import_drafts" ADD COLUMN "linked_irsaliye_id" INTEGER',
            'ALTER TABLE "invoice_import_lines" ADD COLUMN "teslim_miktar" NUMERIC(18, 4)',
            'ALTER TABLE "invoice_import_lines" ADD COLUMN "irsaliye_satiri_id" INTEGER',
        )
        try:
            with bag.begin() as conn:
                for sql in alterler:
                    try:
                        conn.execute(text(sql))
                    except Exception:
                        pass
        except Exception:
            pass
        if eng is None:
            cls._schema_hazir = True

    @staticmethod
    def listele(*, yon: str | None = None, durum: str | None = None, limit: int = 100) -> list[InvoiceImportDraft]:
        InvoiceDraftService.ensure_schema()
        with get_session() as session:
            q = select(InvoiceImportDraft).where(InvoiceImportDraft.is_deleted.is_(False))
            if yon:
                q = q.where(InvoiceImportDraft.yon == yon.upper())
            if durum:
                q = q.where(InvoiceImportDraft.durum == durum)
            q = q.order_by(InvoiceImportDraft.id.desc()).limit(limit)
            return list(session.scalars(q))

    @staticmethod
    def mal_kabul_ata(draft_id: int, durum: str) -> None:
        drm = (durum or "").strip().lower()
        if drm not in MAL_KABUL_DURUMLARI:
            raise ValueError(
                "Mal kabul durumu Mal Geldi, Mal Bekleniyor veya İrsaliyeden Alındı olmalı."
            )
        with get_session() as session:
            d = session.get(InvoiceImportDraft, draft_id)
            if not d or d.is_deleted:
                raise ValueError("Taslak bulunamadı.")
            if d.durum == "fatura_olusturuldu":
                raise ValueError("Kesinleşmiş taslakta mal kabul değiştirilemez.")
            d.mal_kabul_durumu = drm
            d.updated_at = datetime.now()
            session.add(
                InvoiceImportAudit(
                    draft_id=draft_id,
                    kullanici=oturum.kullanici_adi,
                    aksiyon="mal_kabul",
                    sonraki_json=dumps_accounting({"mal_kabul_durumu": drm}),
                )
            )
            session.flush()

    @staticmethod
    def satir_teslim_ata(line_id: int, teslim_miktar: Decimal | None) -> None:
        """Kısmi mal kabul: satır teslim miktarı (None = tam belge miktarı)."""
        InvoiceDraftService.ensure_schema()
        with get_session() as session:
            line = session.get(InvoiceImportLine, line_id)
            if not line:
                raise ValueError("Satır bulunamadı.")
            belge = line.miktar or Decimal("0")
            if teslim_miktar is not None:
                t = Decimal(str(teslim_miktar))
                if t < 0:
                    raise ValueError("Teslim miktarı negatif olamaz.")
                if t > belge:
                    raise ValueError(
                        f"Teslim miktarı ({t}) belge miktarını ({belge}) aşamaz."
                    )
                line.teslim_miktar = t
            else:
                line.teslim_miktar = None
            session.flush()

    @staticmethod
    def irsaliye_bagla(draft_id: int, irsaliye_id: int | None) -> dict[str, Any]:
        """ALIS taslağına açık alış irsaliyesi bağla; satırları stok koduyla eşleştir."""
        InvoiceDraftService.ensure_schema()
        data = InvoiceDraftService.getir(draft_id)
        draft: InvoiceImportDraft = data["draft"]
        if draft.yon != "ALIS":
            raise ValueError("İrsaliye bağlantısı yalnız alış taslaklarında.")
        if draft.durum == "fatura_olusturuldu":
            raise ValueError("Kesinleşmiş taslakta irsaliye değiştirilemez.")

        eslesen = 0
        with get_session() as session:
            d = session.get(InvoiceImportDraft, draft_id)
            if not d:
                raise ValueError("Taslak bulunamadı.")
            d.linked_irsaliye_id = int(irsaliye_id) if irsaliye_id else None
            d.updated_at = datetime.now()
            satirlar = list(
                session.scalars(
                    select(InvoiceImportLine).where(InvoiceImportLine.draft_id == draft_id)
                )
            )
            for line in satirlar:
                line.irsaliye_satiri_id = None

            if irsaliye_id:
                from database.models.alis_irsaliyesi import AlisIrsaliyesi, AlisIrsaliyesiSatiri

                irs = session.get(AlisIrsaliyesi, int(irsaliye_id))
                if not irs:
                    raise ValueError("İrsaliye bulunamadı.")
                if draft.cari_id and irs.cari_id and int(irs.cari_id) != int(draft.cari_id):
                    raise ValueError("İrsaliye carisi taslak carisiyle uyuşmuyor.")
                irs_satirlar = list(
                    session.scalars(
                        select(AlisIrsaliyesiSatiri).where(
                            AlisIrsaliyesiSatiri.irsaliye_id == int(irsaliye_id)
                        )
                    )
                )
                # stok_kodu → kalan miktarı olan ilk satır
                havuz: dict[str, list] = {}
                for is_ in irs_satirlar:
                    kod = (is_.urun_kodu or "").strip()
                    if not kod:
                        continue
                    kalan = (is_.miktar or Decimal("0")) - (is_.faturalanan_miktar or Decimal("0"))
                    if kalan <= 0:
                        continue
                    havuz.setdefault(kod, []).append(is_)
                for line in satirlar:
                    if line.match_status == "haric":
                        continue
                    kod = (line.stok_kodu or "").strip()
                    if not kod or kod not in havuz or not havuz[kod]:
                        continue
                    is_ = havuz[kod].pop(0)
                    line.irsaliye_satiri_id = int(is_.id)
                    eslesen += 1

            session.add(
                InvoiceImportAudit(
                    draft_id=draft_id,
                    kullanici=oturum.kullanici_adi,
                    aksiyon="irsaliye_bagla",
                    sonraki_json=dumps_accounting(
                        {"irsaliye_id": irsaliye_id, "eslesen_satir": eslesen}
                    ),
                )
            )
            session.flush()
        return {"irsaliye_id": irsaliye_id, "eslesen_satir": eslesen}

    @staticmethod
    def acik_irsaliyeler_cari(cari_id: int | None) -> list[dict[str, Any]]:
        """Cariye ait faturalanabilir alış irsaliyeleri (önizleme listesi)."""
        from database.alis_faturasi_service import AlisFaturasiService

        out = []
        for irs in AlisFaturasiService.acik_irsaliyeler():
            if cari_id and getattr(irs, "cari_id", None) and int(irs.cari_id) != int(cari_id):
                continue
            kalan_satir = 0
            for s in getattr(irs, "satirlar", None) or []:
                kalan = (s.miktar or Decimal("0")) - (s.faturalanan_miktar or Decimal("0"))
                if kalan > 0:
                    kalan_satir += 1
            if kalan_satir <= 0:
                continue
            out.append(
                {
                    "id": int(irs.id),
                    "irsaliye_no": irs.irsaliye_no,
                    "tarih": str(getattr(irs, "irsaliye_tarihi", "") or ""),
                    "cari_id": getattr(irs, "cari_id", None),
                    "durum": irs.durum,
                    "kalan_satir": kalan_satir,
                }
            )
        return out

    @staticmethod
    def getir(draft_id: int) -> dict[str, Any]:
        InvoiceDraftService.ensure_schema()
        with get_session() as session:
            draft = session.get(InvoiceImportDraft, draft_id)
            if not draft or draft.is_deleted:
                raise ValueError("Taslak bulunamadı.")
            satirlar = list(
                session.scalars(
                    select(InvoiceImportLine)
                    .where(InvoiceImportLine.draft_id == draft_id)
                    .order_by(InvoiceImportLine.sira)
                )
            )
            return {"draft": draft, "satirlar": satirlar}

    @staticmethod
    def otomatik_eslestir(draft_id: int) -> dict[str, Any]:
        data = InvoiceDraftService.getir(draft_id)
        draft: InvoiceImportDraft = data["draft"]
        cari_turu = "Tedarikçi" if draft.yon == "ALIS" else "Müşteri"
        vkn = draft.satici_vkn if draft.yon == "ALIS" else draft.alici_vkn
        unvan = draft.satici_unvan if draft.yon == "ALIS" else draft.alici_unvan
        parti = PartyMatchingService.eslestir(vkn, unvan, cari_turu=cari_turu)

        with get_session() as session:
            d = session.get(InvoiceImportDraft, draft_id)
            if d is None:
                raise ValueError("Taslak bulunamadı.")
            if parti.get("cari_id"):
                d.cari_id = int(parti["cari_id"])
                d.cari_eslesme_modu = "mevcut"
            elif parti.get("modu") == "bulunamadi":
                d.cari_eslesme_modu = "yeni_taslak"
                d.yeni_cari_json = dumps_accounting(
                    {
                        "unvan": unvan,
                        "vergi_numarasi": vkn if vkn and len(vkn) == 10 else None,
                        "tc_kimlik": vkn if vkn and len(vkn) == 11 else None,
                        "cari_turu": cari_turu,
                    }
                )
            d.updated_at = datetime.now()
            satirlar = list(
                session.scalars(select(InvoiceImportLine).where(InvoiceImportLine.draft_id == draft_id))
            )
            _ESLESME_TAMAM = {"eslesti", "yeni_stok", "hizmet", "gider", "haric"}
            for line in satirlar:
                # Kullanıcı eşleştirmesini / yeni kart bağını otomatik ezme
                if line.match_status in _ESLESME_TAMAM:
                    continue
                sonuc = ProductMatchingService.satir_eslestir(line, tedarikci_cari_id=d.cari_id)
                if sonuc.get("status") == "eslesti":
                    line.match_status = "eslesti"
                    line.stok_id = sonuc["stok_id"]
                    line.stok_kodu = sonuc["stok_kodu"]
                    line.birim_carpan = sonuc.get("birim_carpan") or Decimal("1")
                    line.guven = sonuc.get("guven")
                elif sonuc.get("status") == "secim_gerekli":
                    line.match_status = "secim_gerekli"
                    line.guven = sonuc.get("guven")
                else:
                    line.match_status = "bulunamadi"
            if d.cari_id and all(s.match_status in _ESLESME_TAMAM for s in satirlar):
                d.durum = "kontrol_bekliyor"
            else:
                d.durum = "eslestirme_bekliyor"
            session.flush()
        return {"parti": parti, "draft_id": draft_id}

    @staticmethod
    def cari_ata(draft_id: int, cari_id: int) -> None:
        with get_session() as session:
            d = session.get(InvoiceImportDraft, draft_id)
            if not d:
                raise ValueError("Taslak bulunamadı.")
            d.cari_id = int(cari_id)
            d.cari_eslesme_modu = "mevcut"
            d.updated_at = datetime.now()
            session.flush()
        vkn = None
        data = InvoiceDraftService.getir(draft_id)
        draft = data["draft"]
        vkn = draft.satici_vkn if draft.yon == "ALIS" else draft.alici_vkn
        if vkn:
            PartyMatchingService.hafizaya_yaz(vkn, cari_id, draft.satici_unvan or draft.alici_unvan)

    @staticmethod
    def satir_stok_ata(
        line_id: int,
        stok_id: int,
        stok_kodu: str,
        *,
        carpan: Decimal = Decimal("1"),
        match_status: str = "eslesti",
    ) -> None:
        durum = (match_status or "eslesti").strip() or "eslesti"
        if durum not in {"eslesti", "yeni_stok"}:
            durum = "eslesti"
        with get_session() as session:
            line = session.get(InvoiceImportLine, line_id)
            if not line:
                raise ValueError("Satır bulunamadı.")
            line.stok_id = int(stok_id)
            line.stok_kodu = stok_kodu
            line.birim_carpan = carpan
            line.match_status = durum
            line.guven = Decimal("100")
            draft = session.get(InvoiceImportDraft, line.draft_id)
            tedarikci = draft.cari_id if draft else None
            session.flush()
        ProductMatchingService.hafizaya_yaz(
            tedarikci_cari_id=tedarikci,
            satici_urun_kodu=None,
            barkod=None,
            stok_id=stok_id,
            birim_carpan=carpan,
        )
        # satıcı kodunu da yaz
        with get_session() as session:
            line = session.get(InvoiceImportLine, line_id)
            if line and line.satici_urun_kodu:
                ProductMatchingService.hafizaya_yaz(
                    tedarikci_cari_id=tedarikci,
                    satici_urun_kodu=line.satici_urun_kodu,
                    barkod=line.barkod,
                    stok_id=stok_id,
                    birim_carpan=carpan,
                )

    @staticmethod
    def dogrula(draft_id: int) -> dict[str, Any]:
        data = InvoiceDraftService.getir(draft_id)
        draft: InvoiceImportDraft = data["draft"]
        satirlar: list[InvoiceImportLine] = data["satirlar"]
        hatalar: list[str] = []
        uyarilar: list[str] = []
        sorunlar: list[dict[str, Any]] = []

        def sorun(metin: str, alan: str, yapilacak: str, *, sira: int | None = None, line_id: int | None = None) -> None:
            hatalar.append(metin)
            sorunlar.append(
                {
                    "metin": metin,
                    "alan": alan,
                    "neden": metin,
                    "yapilacak": yapilacak,
                    "sira": sira,
                    "line_id": line_id,
                }
            )

        tip = (draft.fatura_tipi or "").upper().replace("İ", "I")
        if "TEVKIFAT" in tip or "ISTISNA" in tip:
            sorun(
                "Belge tevkifat veya istisna içeriyor. Normal KDV faturasına çevrilmedi.",
                "fatura_tipi",
                "Bu belgeyi belgeden fatura ile kaydetmeyin; muhasebe kaydını ayrıca girin.",
            )
        if not draft.belge_no:
            sorun("Fatura numarası okunamadı.", "belge_no", "Belgedeki fatura numarasını yazın.")
        if not draft.belge_tarihi or not tarih_tr(draft.belge_tarihi):
            sorun("Fatura tarihi okunamadı veya geçersiz.", "belge_tarihi", "Belgedeki tarihi gün.ay.yıl olarak yazın.")
        if draft.yon not in {"ALIS", "SATIS"}:
            sorun("Alış/satış yönü belirsiz.", "yon", "Belgeyi alış veya satış listesindeki Belgeden Fatura ile açın.")
        if not draft.cari_id and draft.cari_eslesme_modu != "yeni_taslak":
            sorun(
                "Cari seçilmedi. Vergi kimliği eşleşmezse ünvan benzerliği kart seçmez.",
                "cari",
                "Cari Seç ile kartı siz seçin ya da Yeni Cari Kartı Aç ile kart açın.",
            )
        if draft.cari_eslesme_modu == "yeni_taslak":
            try:
                jc = json.loads(draft.yeni_cari_json or "{}")
            except json.JSONDecodeError:
                jc = {}
            if not (jc.get("unvan") or "").strip():
                hatalar.append("Yeni cari taslağında ünvan zorunlu.")
            # VKN/TCKN zorunlu değil; boş kimlik ile gerçek kart açılabilir.

        if not satirlar:
            hatalar.append(
                "Fatura satırı yok. Satırlar okunmadan veya manuel eklenmeden kesin fatura oluşturulamaz."
            )
            if draft.genel_toplam:
                hatalar.append(
                    "Genel toplam okunmuş olsa da satır bulunamadığı için okuma başarılı sayılmaz."
                )

        for s in satirlar:
            if s.match_status not in {"eslesti", "yeni_stok", "hizmet", "gider", "haric"}:
                sorun(
                    f"Satır {s.sira}: stok/hizmet eşleşmesi tamamlanmadı.",
                    "stok",
                    "Ürün Seç ile kartı siz seçin. Açıklama benzerliği tek başına ürün atamaz.",
                    sira=s.sira,
                    line_id=s.id,
                )
            if s.match_status == "haric":
                continue
            if s.match_status in {"eslesti", "yeni_stok"} and not s.stok_id:
                hatalar.append(f"Satır {s.sira}: stok eşleşmesi var ama stok kimliği eksik.")
            if s.miktar is None or s.miktar <= 0:
                hatalar.append(f"Satır {s.sira}: miktar geçersiz.")
            fiyat_ok = s.birim_fiyat is not None and s.birim_fiyat >= 0
            toplam_ok = s.satir_toplam is not None and s.satir_toplam >= 0
            if not fiyat_ok and not toplam_ok:
                hatalar.append(f"Satır {s.sira}: birim fiyat ve satır toplamı birlikte boş.")
            for metin in satir_tutar_hatalari(
                s.sira,
                s.miktar,
                s.birim_fiyat,
                s.iskonto_orani,
                s.kdv_orani,
                s.satir_toplam,
            ):
                alan = "kdv" if "KDV" in metin else "birim_fiyat"
                sorun(
                    metin,
                    alan,
                    "Satırı açıp KDV hariç birim fiyatı ve KDV oranını belgeden yazın.",
                    sira=s.sira,
                    line_id=s.id,
                )
            # Birim dönüşümü: fatura birimi ile stok bağında çarpan yoksa uyarı
            if s.match_status in {"eslesti", "yeni_stok"} and s.birim_carpan is None:
                uyarilar.append(
                    f"Satır {s.sira}: birim çarpanı boş; 1 kabul edilecek. "
                    "Koli/paket için dönüşümü kontrol edin."
                )

        hesaplanan = Decimal("0")
        kdv_eksik = False
        for s in satirlar:
            if s.match_status == "haric":
                continue
            if s.kdv_orani is None:
                kdv_eksik = True
                continue
            if s.satir_toplam is not None:
                net = s.satir_toplam
            elif s.miktar is not None and s.birim_fiyat is not None:
                isk = (s.iskonto_orani or Decimal("0")) / Decimal("100")
                net = s.miktar * s.birim_fiyat * (Decimal("1") - isk)
            else:
                continue
            kdv = s.kdv_orani / Decimal("100")
            hesaplanan += net * (Decimal("1") + kdv)
        hesaplanan = _q2(hesaplanan)
        belge_toplam = _q2(draft.genel_toplam or Decimal("0"))
        fark = None
        if kdv_eksik:
            sorun(
                "KDV oranı okunmayan satır olduğu için genel toplam doğrulanamadı. "
                "Toplamların eşit görünmesi satırı doğru yapmaz.",
                "kdv",
                "KDV oranı okunamadı yazan satırı açıp oranı yazın.",
            )
        else:
            fark = abs(hesaplanan - belge_toplam) if belge_toplam else Decimal("0")
            tolerans = Decimal("0.05")
            if satirlar and belge_toplam and fark > tolerans:
                hatalar.append(
                    f"Belgedeki genel toplam ({belge_toplam}) ile satırlardan hesaplanan ({hesaplanan}) "
                    f"arasında {fark} TL fark var."
                )
            elif satirlar and belge_toplam and fark > 0:
                uyarilar.append(f"Kuruş farkı: {fark} TL (tolerans içinde).")

        # Mükerrer ETTN kesin fatura
        if draft.ettn:
            uyarilar.append(f"ETTN: {draft.ettn}")

        return {
            "ok": not hatalar,
            "hatalar": hatalar,
            "uyarilar": uyarilar,
            "hesaplanan_toplam": hesaplanan,
            "belge_toplam": belge_toplam,
            "fark": fark,
            "satir_sayisi": len(satirlar),
            "sorunlar": sorunlar,
        }

    @staticmethod
    def satir_ekle(draft_id: int, veri: dict[str, Any]) -> int:
        with get_session() as session:
            draft = session.get(InvoiceImportDraft, draft_id)
            if not draft or draft.is_deleted:
                raise ValueError("Taslak bulunamadı.")
            max_sira = session.scalar(
                select(InvoiceImportLine.sira)
                .where(InvoiceImportLine.draft_id == draft_id)
                .order_by(InvoiceImportLine.sira.desc())
                .limit(1)
            ) or 0
            miktar = to_decimal(veri.get("miktar"), "0")
            fiyat = to_decimal(veri.get("birim_fiyat"), "0")
            toplam = veri.get("satir_toplam")
            toplam_d = to_decimal(toplam, "0") if toplam not in (None, "") else miktar * fiyat
            line = InvoiceImportLine(
                draft_id=draft_id,
                sira=max_sira + 1,
                aciklama=(veri.get("aciklama") or "").strip() or None,
                satici_urun_kodu=veri.get("satici_urun_kodu"),
                miktar=miktar,
                birim=veri.get("birim") or "ADET",
                birim_fiyat=fiyat,
                iskonto_orani=to_decimal(veri.get("iskonto_orani"), "0"),
                kdv_orani=to_decimal(veri.get("kdv_orani"), "20"),
                satir_toplam=toplam_d,
                match_status="bekliyor",
                guven=Decimal("100"),
                raw_json=dumps_accounting({**veri, "source_method": "manual", "kaynak": "manual"}),
            )
            session.add(line)
            session.add(
                InvoiceImportAudit(
                    draft_id=draft_id,
                    kullanici=oturum.kullanici_adi,
                    aksiyon="manuel_satir_ekle",
                    sonraki_json=dumps_accounting({"aciklama": line.aciklama, "miktar": miktar}),
                )
            )
            session.flush()
            return int(line.id)

    @staticmethod
    def satir_guncelle(line_id: int, veri: dict[str, Any]) -> None:
        with get_session() as session:
            line = session.get(InvoiceImportLine, line_id)
            if not line:
                raise ValueError("Satır bulunamadı.")
            onceki = {
                "aciklama": line.aciklama,
                "miktar": line.miktar,
                "birim_fiyat": line.birim_fiyat,
                "satir_toplam": line.satir_toplam,
            }
            if "aciklama" in veri:
                line.aciklama = (veri.get("aciklama") or "").strip() or None
            if "miktar" in veri:
                line.miktar = to_decimal(veri.get("miktar"), "0")
            if "birim" in veri:
                line.birim = veri.get("birim") or line.birim
            if "birim_fiyat" in veri:
                line.birim_fiyat = to_decimal(veri.get("birim_fiyat"), "0")
            if "kdv_orani" in veri:
                line.kdv_orani = to_decimal(veri.get("kdv_orani"), "20")
            if "iskonto_orani" in veri:
                line.iskonto_orani = to_decimal(veri.get("iskonto_orani"), "0")
            if "kdv_orani" in veri and veri.get("kdv_orani") in (None, ""):
                line.kdv_orani = None
            if "satir_toplam" in veri:
                line.satir_toplam = to_decimal(veri.get("satir_toplam"), "0")
            elif line.miktar is not None and line.birim_fiyat is not None:
                line.satir_toplam = line.miktar * line.birim_fiyat
            try:
                ham = json.loads(line.raw_json or "{}")
            except json.JSONDecodeError:
                ham = {}
            if not isinstance(ham, dict):
                ham = {}
            ham["kullanici_duzenledi"] = True
            line.raw_json = dumps_accounting(ham)
            session.add(
                InvoiceImportAudit(
                    draft_id=line.draft_id,
                    kullanici=oturum.kullanici_adi,
                    aksiyon="manuel_satir_duzenle",
                    onceki_json=dumps_accounting(onceki),
                    sonraki_json=dumps_accounting(veri),
                )
            )
            session.flush()

    @staticmethod
    def satir_sil(line_id: int) -> None:
        with get_session() as session:
            line = session.get(InvoiceImportLine, line_id)
            if not line:
                raise ValueError("Satır bulunamadı.")
            draft_id = line.draft_id
            session.delete(line)
            session.add(
                InvoiceImportAudit(
                    draft_id=draft_id,
                    kullanici=oturum.kullanici_adi,
                    aksiyon="manuel_satir_sil",
                    onceki_json=dumps_accounting({"line_id": line_id}),
                )
            )
            session.flush()

    @staticmethod
    def taslak_iptal(draft_id: int) -> None:
        with get_session() as session:
            draft = session.get(InvoiceImportDraft, draft_id)
            if not draft:
                raise ValueError("Taslak bulunamadı.")
            if draft.durum == "fatura_olusturuldu":
                raise ValueError("Kesinleşmiş fatura iptal edilemez.")
            draft.durum = "iptal_edildi"
            draft.updated_at = datetime.now()
            session.add(
                InvoiceImportAudit(
                    draft_id=draft_id,
                    kullanici=oturum.kullanici_adi,
                    aksiyon="taslak_iptal",
                )
            )
            session.flush()

    @staticmethod
    def alis_kaydini_geri_al(draft_id: int) -> dict[str, Any]:
        """Yanlış alış taslağını ve varsa bağlı alış faturasını mevcut iptalle kapatır.

        İkinci çağrı yeni ters kayıt üretmez. Fatura satırı yoksa stok hareketi uydurmaz.
        """
        from database.models.alis_faturasi import AlisFaturasi

        with get_session() as session:
            draft = session.get(InvoiceImportDraft, int(draft_id))
            if draft is None or draft.is_deleted:
                raise ValueError("Taslak bulunamadı.")
            if draft.yon != "ALIS":
                raise ValueError("Bu işlem yalnız alış olarak kaydedilmiş belge içindir.")
            if draft.durum == "iptal_edildi":
                return {
                    "taslak_id": int(draft.id),
                    "fatura_id": draft.linked_invoice_id,
                    "zaten": True,
                    "fatura_vardi": False,
                    "stok_geri_alindi": False,
                }
            fatura_id = draft.linked_invoice_id
            fatura_var = False
            if fatura_id:
                fatura = session.get(AlisFaturasi, int(fatura_id))
                fatura_var = fatura is not None and getattr(fatura, "durum", "") != "İPTAL"
            belge_no = draft.belge_no

        stok_geri = False
        if fatura_var:
            from database.alis_faturasi_service import AlisFaturasiService

            AlisFaturasiService.iptal_et(int(fatura_id))
            stok_geri = True

        with get_session() as session:
            draft = session.get(InvoiceImportDraft, int(draft_id))
            if draft is None:
                raise ValueError("Taslak bulunamadı.")
            if draft.durum == "iptal_edildi":
                return {
                    "taslak_id": int(draft.id),
                    "fatura_id": fatura_id,
                    "zaten": True,
                    "fatura_vardi": fatura_var,
                    "stok_geri_alindi": False,
                }
            onceki = draft.durum
            draft.durum = "iptal_edildi"
            draft.hata_mesaji = (
                "Alış kaydı geri alındı. Belgeyi satış ekranında yeniden kontrol edebilirsiniz."
            )
            draft.updated_at = datetime.now()
            session.add(
                InvoiceImportAudit(
                    draft_id=int(draft.id),
                    kullanici=oturum.kullanici_adi,
                    aksiyon="alis_geri_al",
                    onceki_json=dumps_accounting(
                        {"durum": onceki, "linked_invoice_id": fatura_id, "belge_no": belge_no}
                    ),
                    sonraki_json=dumps_accounting(
                        {
                            "durum": "iptal_edildi",
                            "fatura_iptal": fatura_var,
                            "stok_geri_alindi": stok_geri,
                        }
                    ),
                )
            )
            session.flush()
        return {
            "taslak_id": int(draft_id),
            "fatura_id": fatura_id,
            "belge_no": belge_no,
            "zaten": False,
            "fatura_vardi": fatura_var,
            "stok_geri_alindi": stok_geri,
        }

    @staticmethod
    def teslim_ata(draft_id: int, durum: str) -> None:
        """Satış taslağının teslim seçimi. Alış mal kabul değerlerini yazmaz."""
        drm = (durum or "").strip().lower()
        if drm not in SATIS_TESLIM_DURUMLARI:
            raise ValueError(
                "Teslim durumu Teslim edildi, Teslim bekleniyor veya "
                "İrsaliyeyle daha önce sevk edildi olmalı."
            )
        with get_session() as session:
            d = session.get(InvoiceImportDraft, draft_id)
            if not d or d.is_deleted:
                raise ValueError("Taslak bulunamadı.")
            if d.yon != "SATIS":
                raise ValueError("Teslim seçimi yalnız satış taslağında kullanılır.")
            if d.durum == "fatura_olusturuldu":
                raise ValueError("Kesinleşmiş taslakta teslim durumu değiştirilemez.")
            d.mal_kabul_durumu = drm
            d.updated_at = datetime.now()
            session.flush()


class KayitSonucuBilinmiyor(RuntimeError):
    """Bağlantı koptu; fatura oluştu mu okunamadı."""


class InvoicePostingService:
    @staticmethod
    def _mevcut_fatura(session, draft: InvoiceImportDraft) -> tuple[int, str] | None:
        no = (draft.belge_no or "").strip()
        if not no:
            return None
        if draft.yon == "ALIS":
            from database.alis_fatura_kimlik import alis_tekil
            from database.alis_faturasi_service import AlisFaturasiService

            row = alis_tekil(session, no, int(draft.cari_id) if draft.cari_id else None)
            if row is None and draft.cari_id:
                row = AlisFaturasiService.mukerrer_tedarikci_faturasi(
                    session,
                    int(draft.cari_id),
                    no,
                    kaynak_kimlik=(getattr(draft, "ettn", None) or "").strip() or None,
                )
            elif row is None and (getattr(draft, "ettn", None) or "").strip():
                row = AlisFaturasiService.mukerrer_tedarikci_faturasi(
                    session, None, None, kaynak_kimlik=draft.ettn.strip()
                )
            if row is not None:
                return int(row.id), "ALIS"
            return None
        from database.models.satis_faturasi import SatisFaturasi

        row = session.scalar(
            select(SatisFaturasi).where(SatisFaturasi.fatura_no == no).limit(1)
        )
        if row is not None and getattr(row, "durum", "") != "İPTAL":
            return int(row.id), "SATIS"
        return None

    @staticmethod
    def _bagla(draft_id: int, fatura_id: int, tur: str, mal_kabul: str | None) -> None:
        with get_session() as session:
            d = session.get(InvoiceImportDraft, draft_id)
            if d is None:
                return
            d.durum = "fatura_olusturuldu"
            d.linked_invoice_id = int(fatura_id)
            d.linked_invoice_tur = tur
            if mal_kabul and d.yon == "ALIS":
                d.mal_kabul_durumu = mal_kabul
            d.hata_mesaji = None
            d.updated_at = datetime.now()
            session.flush()

    @staticmethod
    def kesinlestir(draft_id: int) -> dict[str, Any]:
        yazma_zorunlu("alis_duzenleme", "satis_duzenleme", "yeni_kayit")
        dog = InvoiceDraftService.dogrula(draft_id)
        if not dog["ok"]:
            raise ValueError("Kesin kayıt engellendi:\n- " + "\n- ".join(dog["hatalar"]))

        data = InvoiceDraftService.getir(draft_id)
        draft: InvoiceImportDraft = data["draft"]
        satirlar: list[InvoiceImportLine] = data["satirlar"]

        # Optimistic lock
        with get_session() as session:
            d = session.get(InvoiceImportDraft, draft_id)
            if d is None:
                raise ValueError("Taslak bulunamadı.")
            if d.durum == "iptal_edildi":
                raise ValueError("İptal edilmiş taslak kesinleştirilemez.")
            if d.linked_invoice_id and d.durum == "fatura_olusturuldu":
                return {
                    "fatura_id": d.linked_invoice_id,
                    "tur": d.linked_invoice_tur or d.yon,
                    "belge_no": d.belge_no,
                    "tekrar": True,
                    "mal_kabul_durumu": d.mal_kabul_durumu,
                    "hareket_yaz": False,
                }
            bulunan = InvoicePostingService._mevcut_fatura(session, d)
            if bulunan and d.durum in {"fatura_olusturuldu", "isleniyor", "hatali"}:
                InvoicePostingService._bagla(draft_id, bulunan[0], bulunan[1], d.mal_kabul_durumu)
                return {
                    "fatura_id": bulunan[0],
                    "tur": bulunan[1],
                    "belge_no": d.belge_no,
                    "tekrar": True,
                    "mal_kabul_durumu": d.mal_kabul_durumu,
                    "hareket_yaz": False,
                }
            d.version = int(d.version or 1) + 1
            d.durum = "isleniyor"
            session.flush()

        try:
            cari_id = draft.cari_id
            if not cari_id and draft.cari_eslesme_modu == "yeni_taslak":
                jc = json.loads(draft.yeni_cari_json or "{}")
                cari = CariService.ekle(
                    {
                        "unvan": jc.get("unvan"),
                        "cari_turu": jc.get("cari_turu") or ("Tedarikçi" if draft.yon == "ALIS" else "Müşteri"),
                        "vergi_numarasi": jc.get("vergi_numarasi"),
                        "tc_kimlik": jc.get("tc_kimlik"),
                        "aktif": True,
                    }
                )
                cari_id = cari.id
                if draft.satici_vkn or draft.alici_vkn:
                    PartyMatchingService.hafizaya_yaz(
                        draft.satici_vkn or draft.alici_vkn or "",
                        cari_id,
                        draft.satici_unvan or draft.alici_unvan,
                    )

            tarih = tarih_tr(draft.belge_tarihi) or date.today()
            vade = tarih + timedelta(days=0)
            aktif_satirlar = [s for s in satirlar if s.match_status != "haric"]
            satir_verileri = []
            kismi_teslim = False
            stoklar = {}
            if aktif_satirlar:
                from database.models.stok import StokKarti
                from sqlalchemy.orm import selectinload

                kodlar = sorted({(s.stok_kodu or "").strip() for s in aktif_satirlar if (s.stok_kodu or "").strip()})
                if kodlar:
                    with get_session() as session:
                        for kart in session.scalars(
                            select(StokKarti)
                            .where(StokKarti.stok_kodu.in_(kodlar))
                            .options(selectinload(StokKarti.birimler))
                        ):
                            stoklar[kart.stok_kodu] = kart
            for s in aktif_satirlar:
                belge_mik = s.miktar or Decimal("0")
                if s.teslim_miktar is not None and s.teslim_miktar < belge_mik:
                    kismi_teslim = True
                miktar, birim, birim_fiyat = aktarim_satir_miktar_fiyat(
                    s, stoklar.get((s.stok_kodu or "").strip())
                )
                row = {
                    "urun_kodu": s.stok_kodu,
                    "urun_adi": s.aciklama or s.stok_kodu,
                    "miktar": miktar,
                    "birim": birim,
                    "birim_fiyat": birim_fiyat,
                    "iskonto_orani": s.iskonto_orani or Decimal("0"),
                    "kdv_orani": kdv_deger(s.kdv_orani),
                    "barkod": s.barkod,
                }
                if s.match_status == "hizmet":
                    row["hizmet_satiri"] = True
                if getattr(s, "irsaliye_satiri_id", None):
                    row["irsaliye_satiri_id"] = int(s.irsaliye_satiri_id)
                satir_verileri.append(row)

            mal_kabul = (getattr(draft, "mal_kabul_durumu", None) or "mal_bekleniyor").strip().lower()
            if mal_kabul not in MAL_KABUL_DURUMLARI:
                mal_kabul = "mal_bekleniyor"
            if mal_kabul == "irsaliyeden" and not getattr(draft, "linked_irsaliye_id", None):
                bagli = any(getattr(s, "irsaliye_satiri_id", None) for s in aktif_satirlar)
                if not bagli:
                    raise ValueError(
                        "İrsaliyeden Alındı seçildi fakat irsaliye bağlanmadı. "
                        "Önce açık irsaliyeyi seçin."
                    )
            # Mal Geldi + tam teslim → stok şimdi. Kısmi teslim / bekleniyor / irsaliye → stok yazma
            # (kısmi: fatura mali kaydı oluşur; kalan fiziksel kabul sonra bağlanır).
            hareket_yaz = (
                draft.yon == "ALIS"
                and mal_kabul == "mal_geldi"
                and not kismi_teslim
            )

            from fatura_belge_aktarim.document_service import InvoiceDocumentService

            dosya = InvoiceDocumentService.dosya_yolu(draft_id)
            dosya_yol = str(dosya) if dosya and dosya.is_file() else None
            if draft.yon == "ALIS":
                acik = f"e-Fatura aktarım ETTN={draft.ettn or '-'} | mal_kabul={mal_kabul}"
                if kismi_teslim:
                    acik += " | kismi_teslim"
                kayit = {
                    "fatura_no": draft.belge_no,
                    "tedarikci_fatura_no": draft.belge_no,
                    "fatura_tarihi": tarih,
                    "vade_tarihi": vade,
                    "cari_id": cari_id,
                    "depo": "ANA DEPO",
                    "para_birimi": draft.para_birimi or "TRY",
                    "kur": draft.kur or Decimal("1"),
                    "aciklama": acik,
                    "hareket_yaz": hareket_yaz,
                    "dokuman_yolu": dosya_yol,
                }
                if getattr(draft, "linked_irsaliye_id", None):
                    kayit["irsaliye_id"] = int(draft.linked_irsaliye_id)
                fatura = AlisFaturasiService.kaydet(kayit, satir_verileri)
                fatura_id = fatura.id if hasattr(fatura, "id") else getattr(fatura, "fatura_id", None)
                tur = "ALIS"
            elif draft.yon == "SATIS":
                teslim = (getattr(draft, "mal_kabul_durumu", None) or "teslim_bekleniyor").strip().lower()
                if teslim not in SATIS_TESLIM_DURUMLARI:
                    teslim = "teslim_bekleniyor"
                if teslim == "irsaliye_sevk" and not any(
                    r.get("irsaliye_satiri_id") for r in satir_verileri
                ) and not getattr(draft, "linked_irsaliye_id", None):
                    raise ValueError(
                        "İrsaliyeyle daha önce sevk edildi seçildi fakat irsaliye bağlanmadı. "
                        "Önce sevk irsaliyesini seçin. İkinci stok çıkışı yazılmadı."
                    )
                fatura = SatisFaturasiService.kaydet(
                    {
                        "fatura_no": draft.belge_no,
                        "fatura_tarihi": tarih,
                        "vade_tarihi": vade,
                        "cari_id": cari_id,
                        "depo": "ANA DEPO",
                        "para_birimi": draft.para_birimi or "TRY",
                        "kur": draft.kur or Decimal("1"),
                        "aciklama": f"Belgeden satış ETTN={draft.ettn or '-'} | teslim={teslim}",
                        "dokuman_yolu": dosya_yol,
                    },
                    satir_verileri,
                )
                fatura_id = fatura.id if hasattr(fatura, "id") else None
                tur = "SATIS"
                if teslim in {"teslim_edildi", "irsaliye_sevk"} and fatura_id:
                    try:
                        SatisFaturasiService.onayla(int(fatura_id))
                        hareket_yaz = teslim == "teslim_edildi"
                    except Exception as exc:
                        try:
                            SatisFaturasiService.iptal_et(
                                int(fatura_id),
                                "Belgeden satış onayı tamamlanmadı",
                            )
                        except Exception:
                            pass
                        raise ValueError(
                            "Satış faturası onaylanamadı. Yarım kayıt bırakılmadı.\n" + str(exc)
                        ) from exc
            else:
                raise ValueError(
                    "Alış/satış yönü belirsiz. Kayıt yapılmadı; alış kaydına düşülmedi."
                )

            with get_session() as session:
                d = session.get(InvoiceImportDraft, draft_id)
                if d is None:
                    raise ValueError("Taslak kayboldu.")
                d.durum = "fatura_olusturuldu"
                d.linked_invoice_id = fatura_id
                d.linked_invoice_tur = tur
                d.cari_id = cari_id
                if draft.yon == "ALIS":
                    d.mal_kabul_durumu = mal_kabul
                d.updated_at = datetime.now()
                session.add(
                    InvoiceImportAudit(
                        draft_id=draft_id,
                        kullanici=oturum.kullanici_adi,
                        aksiyon="kesin_kayit",
                        sonraki_json=dumps_accounting(
                            {
                                "fatura_id": fatura_id,
                                "tur": tur,
                                "mal_kabul_durumu": mal_kabul if draft.yon == "ALIS" else None,
                                "hareket_yaz": hareket_yaz,
                                "kismi_teslim": kismi_teslim,
                                "irsaliye_id": getattr(draft, "linked_irsaliye_id", None),
                            },
                        ),
                    )
                )
                session.flush()

            return {
                "fatura_id": fatura_id,
                "tur": tur,
                "belge_no": draft.belge_no,
                "mal_kabul_durumu": mal_kabul if draft.yon == "ALIS" else None,
                "hareket_yaz": hareket_yaz,
                "kismi_teslim": kismi_teslim,
                "irsaliye_id": getattr(draft, "linked_irsaliye_id", None),
            }
        except Exception as exc:
            try:
                with get_session() as session:
                    d = session.get(InvoiceImportDraft, draft_id)
                    bulunan = InvoicePostingService._mevcut_fatura(session, d) if d else None
                    if d and bulunan:
                        d.durum = "fatura_olusturuldu"
                        d.linked_invoice_id = bulunan[0]
                        d.linked_invoice_tur = bulunan[1]
                        d.hata_mesaji = None
                        session.flush()
                        return {
                            "fatura_id": bulunan[0],
                            "tur": bulunan[1],
                            "belge_no": draft.belge_no,
                            "tekrar": True,
                            "mal_kabul_durumu": d.mal_kabul_durumu,
                            "hareket_yaz": False,
                        }
                    if d and d.durum == "isleniyor":
                        d.durum = "hatali"
                        d.hata_mesaji = (
                            "Kayıt tamamlanmadı. Fatura ve stok hareketi yazılmadı. "
                            "Aynı belgeyle yeniden deneyebilirsiniz."
                        )
                        session.flush()
            except Exception as sorgu_exc:
                raise KayitSonucuBilinmiyor(
                    "Bağlantı kesildi. Faturanın kaydolup kaydolmadığı bilinmiyor. "
                    "Tekrar kaydetmeyin. Fatura listesinde bu belge numarasını arayın."
                ) from sorgu_exc
            raise ValueError(
                "Kayıt tamamlanmadı. Fatura ve stok hareketi yazılmadı. "
                "Aynı belgeyle yeniden deneyebilirsiniz.\n" + str(exc)
            ) from exc
