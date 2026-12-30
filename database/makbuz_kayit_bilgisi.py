"""Makbuzun sisteme ilk kayıt / son değişiklik bilgisi ve değişiklik günlüğü.

Üç kavram ayrıdır: makbuz tarihi (kullanıcının beyanı), işlem saati (tahsilat saati) ve buradaki sistem
kayıt zamanı. Kayıt zamanı makbuz tarihinden veya işlem saatinden türetilmez, onlara da yazılmaz.
Zaman veritabanı sunucusundan alınır; saat dilimli saklanır, İstanbul saatiyle gösterilir.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, inspect, select, text

from database.islem_saati import ISTANBUL

BILINMIYOR = "Bilinmiyor / eski kayıtta bulunmuyor"
KAYDEDILMEDI = "Henüz kaydedilmedi"
DEGISMEDI = "Kayıttan sonra değiştirilmedi"
TUR_KASA = "belge:kasa_makbuzu"
TUR_VIRMAN = "belge:cari_virman_makbuzu"
ISLEM_ADLARI = {"kaydet": "İlk kayıt", "duzenle": "Düzenleme", "iptal": "İptal", "saat_tamamla": "İşlem saati"}


def schema_guncelle(motor) -> None:
    """Eksik sütunları boş ekler; eski satırlara zaman veya kullanıcı yazılmaz."""
    insp = inspect(motor)
    zaman = "TIMESTAMP WITH TIME ZONE" if motor.dialect.name == "postgresql" else "DATETIME"
    kolonlar = {
        "created_by_user_id": "INTEGER",
        "created_by_username": "VARCHAR(80)",
        "created_by_full_name": "VARCHAR(120)",
        "updated_by_user_id": "INTEGER",
        "updated_by_username": "VARCHAR(80)",
        "updated_by_full_name": "VARCHAR(120)",
        "updated_at": zaman,
    }
    for tablo, ek in (("kasa_makbuzlari", {"olusturma_tarihi": zaman}), ("cari_virman_makbuzlari", {})):
        if not insp.has_table(tablo):
            continue
        mevcut = {s["name"] for s in insp.get_columns(tablo)}
        eksik = {a: t for a, t in {**ek, **kolonlar}.items() if a not in mevcut}
        if not eksik:
            continue
        with motor.begin() as baglanti:
            for ad, tip in eksik.items():
                baglanti.execute(text(f'ALTER TABLE "{tablo}" ADD COLUMN "{ad}" {tip}'))


def sunucu_zamani(session) -> datetime:
    """Veritabanı sunucusunun saati (saat dilimli). SQLite'ta veritabanı bu bilgisayardadır."""
    if session.get_bind().dialect.name == "postgresql":
        return session.scalar(select(func.clock_timestamp()))
    return datetime.now(timezone.utc)


def _istanbul(zaman: datetime | None, *, dilimsiz=timezone.utc) -> datetime | None:
    if zaman is None:
        return None
    if zaman.tzinfo is None:
        zaman = zaman.replace(tzinfo=dilimsiz)
    return zaman.astimezone(ISTANBUL)


def _kullanici() -> dict[str, Any]:
    from database.session_manager import oturum

    ad = (oturum.kullanici_adi or "").strip() or None
    return {"user_id": oturum.user_id, "username": ad, "full_name": (oturum.ad_soyad or "").strip() or ad}


def kayit_durumu(makbuz) -> dict[str, str]:
    """Günlükte izlenen alanların yazılı hali; değişiklikten önce ve sonra alınıp karşılaştırılır."""
    def _t(d):
        return d.strftime("%d.%m.%Y") if d else "—"

    durum = {
        "Makbuz tarihi": _t(makbuz.tarih),
        "Tutar": f"{makbuz.tutar:.2f}",
        "Makbuz no": makbuz.makbuz_no or "—",
        "Açıklama": makbuz.aciklama or "—",
    }
    if getattr(makbuz, "virman", False):
        durum["Müşteri kaydı"] = f"#{makbuz.musteri_id}"
        durum["Tedarikçi kaydı"] = f"#{makbuz.tedarikci_id}"
    else:
        durum["Cari kaydı"] = f"#{makbuz.cari_id}"
        durum["İşlem saati"] = makbuz.islem_saati or "—"
        satirlar = sorted({s.tarih for s in makbuz.satirlar if s.tarih})
        durum["Satır tarihleri"] = ", ".join(_t(d) for d in satirlar) or _t(makbuz.tarih)
    return durum


def damgala(session, makbuz, islem: str, *, eski: dict[str, str] | None = None,
            yeni: dict[str, str] | None = None, detay: str | None = None) -> None:
    """Başarılı kaydın işlemi içinde çağrılır; işlem geri alınırsa damga ve günlük de oluşmaz."""
    from database.models.genel_muhasebe import MuhasebeIslemGecmisi
    from database.muhasebe_service import MuhasebeService

    zaman = sunucu_zamani(session)
    k = _kullanici()
    virman = bool(getattr(makbuz, "virman", False))
    if islem == "kaydet":
        # Virman tablosundaki mevcut alan saat dilimsizdir; İstanbul saatiyle yazılır.
        makbuz.olusturma_tarihi = _istanbul(zaman).replace(tzinfo=None) if virman else zaman
        makbuz.created_by_user_id, makbuz.created_by_username = k["user_id"], k["username"]
        makbuz.created_by_full_name = k["full_name"]
    else:
        makbuz.updated_at = zaman
        makbuz.updated_by_user_id, makbuz.updated_by_username = k["user_id"], k["username"]
        makbuz.updated_by_full_name = k["full_name"]
    if detay is None:
        if islem == "kaydet":
            detay = f"Makbuz tarihi: {makbuz.tarih:%d.%m.%Y}; Tutar: {makbuz.tutar:.2f}"
        elif eski is not None and yeni is not None:
            fark = [f"{a}: {eski.get(a, '—')} → {y}" for a, y in yeni.items() if eski.get(a) != y]
            detay = "; ".join(fark) or "İzlenen alanlarda değişiklik yok"
    session.add(MuhasebeIslemGecmisi(
        firma_id=MuhasebeService.yerel_firma_id(session),
        kayit_turu=TUR_VIRMAN if virman else TUR_KASA,
        kayit_id=int(makbuz.id),
        islem=islem,
        detay=f"no={makbuz.belge_no}; {detay or ''}".strip(),
        kullanici_id=k["user_id"],
        kullanici_adi=k["username"] or k["full_name"],
        tarih=_istanbul(zaman).replace(tzinfo=None),
    ))
    session.flush()
    if islem == "kaydet" and not virman:
        from database import kayit_kaynagi

        kayit_kaynagi.damgala(session, kayit_kaynagi.MAKBUZ, makbuz)


def _zaman_metni(zaman: datetime | None) -> str:
    return zaman.strftime("%d.%m.%Y %H:%M:%S") if zaman else BILINMIYOR


def _kullanici_metni(ad: str | None, hesap: str | None) -> str:
    if ad and hesap and ad != hesap:
        return f"{ad} ({hesap})"
    return ad or hesap or BILINMIYOR


def kayit_bilgisi(makbuz_id, *, virman: bool = False) -> dict[str, Any]:
    """Yalnız okur. Bilinmeyen zaman/kullanıcı için tahmin üretmez."""
    if not makbuz_id:
        return {"kayitli": False}
    from database.database import get_session
    from database.models.finans import CariVirmanMakbuzu, KasaMakbuzu
    from database.models.genel_muhasebe import MuhasebeIslemGecmisi

    with get_session() as session:
        m = session.get(CariVirmanMakbuzu if virman else KasaMakbuzu, int(makbuz_id))
        if m is None:
            return {"kayitli": False}
        ilk = _istanbul(m.olusturma_tarihi, dilimsiz=ISTANBUL if virman else timezone.utc)
        son = _istanbul(m.updated_at)
        # İlk kaydı bu bilgilerle tutulmuş makbuzda boş değişiklik zamanı "değiştirilmedi" demektir;
        # eski kayıtta ise bilinmez.
        izlenen = ilk is not None and bool(m.created_by_username or not virman)
        on_ek = f"no={m.belge_no};"
        gecmis = [
            {
                "zaman": g.tarih.strftime("%d.%m.%Y %H:%M:%S"),
                "islem": ISLEM_ADLARI.get(g.islem, g.islem),
                "kullanici": g.kullanici_adi or BILINMIYOR,
                "detay": (g.detay or "")[len(on_ek):].strip(),
            }
            for g in session.scalars(
                select(MuhasebeIslemGecmisi)
                .where(MuhasebeIslemGecmisi.kayit_turu == (TUR_VIRMAN if virman else TUR_KASA),
                       MuhasebeIslemGecmisi.kayit_id == int(m.id),
                       MuhasebeIslemGecmisi.islem.in_(tuple(ISLEM_ADLARI)))
                .order_by(MuhasebeIslemGecmisi.id.desc())
            ).all()
            if (g.detay or "").startswith(on_ek)
        ]
        return {
            "kayitli": True,
            "makbuz_no": m.makbuz_no or m.belge_no,
            "makbuz_tarihi": m.tarih.strftime("%d.%m.%Y"),
            "ilk_kayit": _zaman_metni(ilk),
            "kaydeden": _kullanici_metni(m.created_by_full_name, m.created_by_username),
            "son_degisiklik": _zaman_metni(son) if son or not izlenen else DEGISMEDI,
            "degistiren": _kullanici_metni(m.updated_by_full_name, m.updated_by_username)
            if son or not izlenen else "—",
            "gecmis": gecmis,
        }
