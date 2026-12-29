"""Aktivite hatırlatma notları — alıcı, tekrar ve gösterim zamanlaması.

Mevcut görev/sevkiyat kayıtlarını hatırlatmaya dönüştürmez. Saatler Europe/Istanbul
takvimine göre naif datetime olarak saklanır ve gösterilir.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select

from database.access import yazma_zorunlu, yetki_zorunlu
from database.aktivite_service import AktiviteService
from database.database import get_session, get_system_session
from database.islem_saati import simdi_istanbul
from database.models.aktivite import (
    HATIRLATMA_TUR_KOD,
    Aktivite,
    AktiviteHatirlatmaAlici,
    AktiviteHatirlatmaNotu,
    AktiviteHatirlatmaOturum,
    AktiviteTuru,
)
from database.session_manager import oturum

VARSAYILAN_TEKRAR_DK = 30
KUYRUK_ARA_SN = 60
OTURUM_KIRA_SN = 90
GORUNTULEME_YETKI = ("satis_goruntuleme", "goruntuleme")
YAZMA_YETKI = ("yeni_kayit", "satis_duzenleme")


def _simdi(simdi: datetime | None) -> datetime:
    if simdi is None:
        return simdi_istanbul()
    if simdi.tzinfo is not None:
        return simdi.replace(tzinfo=None)
    return simdi


def tekrar_dakika_dogrula(deger) -> int:
    try:
        dakika = int(deger)
    except (TypeError, ValueError) as exc:
        raise ValueError("Tekrar aralığı dakika olarak pozitif bir sayı olmalıdır.") from exc
    if dakika <= 0:
        raise ValueError("Tekrar aralığı sıfır veya negatif olamaz.")
    if dakika > 60 * 24 * 30:
        raise ValueError("Tekrar aralığı 30 günden uzun olamaz.")
    return dakika


def ilk_vade_birlestir(tarih, saat: str | None) -> tuple[datetime, bool]:
    """Saat boşsa seçilen günün 00:00'ı. İkinci değer saatin boş bırakıldığını söyler."""
    if isinstance(tarih, datetime):
        gun = tarih.date()
    else:
        gun = tarih
    ham = (saat or "").strip()
    bos = not ham
    if bos:
        saat_parca = (0, 0)
    else:
        parca = ham.replace(".", ":").split(":")
        if len(parca) < 2:
            raise ValueError("Saat SS:DD biçiminde olmalıdır.")
        try:
            saat_n, dakika_n = int(parca[0]), int(parca[1])
        except ValueError as exc:
            raise ValueError("Saat SS:DD biçiminde olmalıdır.") from exc
        if not (0 <= saat_n <= 23 and 0 <= dakika_n <= 59):
            raise ValueError("Saat SS:DD biçiminde olmalıdır.")
        saat_parca = (saat_n, dakika_n)
    return datetime(gun.year, gun.month, gun.day, saat_parca[0], saat_parca[1]), bos


class HatirlatmaNotuService:
    @staticmethod
    def firma_kullanicilari() -> list[dict[str, Any]]:
        """Aktif firmayı kullanabilen aktif uygulama kullanıcıları. Personel kimliği kullanılmaz."""
        from database.system.models import User, UserCompany

        cid = oturum.company_id
        if not cid:
            raise ValueError("Firma seçilmedi.")
        with get_system_session() as session:
            rows = session.scalars(
                select(User)
                .join(UserCompany, UserCompany.user_id == User.id)
                .where(UserCompany.company_id == int(cid), User.aktif.is_(True))
                .order_by(User.ad_soyad, User.kullanici_adi)
            ).unique().all()
            return [
                {
                    "id": int(u.id),
                    "ad_soyad": u.ad_soyad,
                    "kullanici_adi": u.kullanici_adi,
                    "etiket": f"{u.ad_soyad} ({u.kullanici_adi})",
                }
                for u in rows
            ]

    @staticmethod
    def _izinli_idler() -> set[int]:
        return {int(k["id"]) for k in HatirlatmaNotuService.firma_kullanicilari()}

    @staticmethod
    def _alicilari_dogrula(alici_idler) -> list[int]:
        temiz = []
        for ham in alici_idler or []:
            uid = int(ham)
            if uid not in temiz:
                temiz.append(uid)
        if not temiz:
            raise ValueError("Hatırlatma için en az bir alıcı seçin.")
        izinli = HatirlatmaNotuService._izinli_idler()
        yabanci = [uid for uid in temiz if uid not in izinli]
        if yabanci:
            raise ValueError("Seçilen kullanıcı bu firmada aktif değil veya yetkisiz.")
        return temiz

    @staticmethod
    def _tur_id(session) -> int:
        tur = session.scalar(select(AktiviteTuru).where(AktiviteTuru.kod == HATIRLATMA_TUR_KOD))
        if tur is None:
            raise ValueError("Hatırlatma notu türü hazır değil.")
        return int(tur.id)

    @staticmethod
    def _gorebilir(session, notu: AktiviteHatirlatmaNotu, user_id: int) -> bool:
        if int(notu.olusturan_user_id) == int(user_id):
            return True
        alici = session.scalar(
            select(AktiviteHatirlatmaAlici.id).where(
                AktiviteHatirlatmaAlici.not_id == int(notu.id),
                AktiviteHatirlatmaAlici.user_id == int(user_id),
                AktiviteHatirlatmaAlici.aktif.is_(True),
            )
        )
        return alici is not None

    @classmethod
    def kaydet(cls, veriler: dict[str, Any], *, simdi: datetime | None = None) -> dict[str, Any]:
        yazma_zorunlu(*YAZMA_YETKI)
        AktiviteService.ensure_schema()
        an = _simdi(simdi)
        baslik = (veriler.get("baslik") or "").strip()
        if not baslik:
            raise ValueError("Başlık zorunludur.")
        metin = (veriler.get("metin") or "").strip()
        tekrar = tekrar_dakika_dogrula(veriler.get("tekrar_dakika", VARSAYILAN_TEKRAR_DK))
        if veriler.get("ilk_vade") is not None:
            ilk = veriler["ilk_vade"]
            if isinstance(ilk, str):
                raise ValueError("İlk hatırlatma zamanı geçersiz.")
            saat_bos = bool(veriler.get("saat_bos"))
        else:
            ilk, saat_bos = ilk_vade_birlestir(veriler.get("tarih"), veriler.get("saat"))
        alicilar = cls._alicilari_dogrula(veriler.get("alici_user_idleri"))
        uid = int(oturum.user_id or 0)
        if uid <= 0:
            raise ValueError("Oturum kullanıcısı yok.")

        with get_session() as session:
            not_id = veriler.get("id")
            if not_id:
                notu = session.get(AktiviteHatirlatmaNotu, int(not_id))
                if notu is None:
                    raise ValueError("Hatırlatma notu bulunamadı.")
                if not cls._gorebilir(session, notu, uid):
                    raise ValueError("Bu notu düzenleme yetkiniz yok.")
                if notu.durum != "ACIK":
                    # Tamamlanmış not metin düzeltmesiyle yeniden açılmaz.
                    notu.baslik = baslik
                    notu.metin = metin
                    notu.updated_at = an
                    aktivite = session.get(Aktivite, int(notu.aktivite_id))
                    if aktivite is not None:
                        aktivite.konu = baslik
                        aktivite.aciklama = metin
                        aktivite.updated_at = an
                    session.flush()
                    return cls._ozet(session, notu)
                zaman_degisti = (
                    notu.ilk_vade != ilk or int(notu.tekrar_dakika) != tekrar
                )
            else:
                aktivite = Aktivite(
                    konu=baslik,
                    tur_id=cls._tur_id(session),
                    durum="ACIK",
                    plan_tarih=ilk.date(),
                    plan_saat=ilk.strftime("%H:%M"),
                    aciklama=metin,
                )
                session.add(aktivite)
                session.flush()
                notu = AktiviteHatirlatmaNotu(
                    aktivite_id=int(aktivite.id),
                    baslik=baslik,
                    metin=metin,
                    ilk_vade=ilk,
                    tekrar_dakika=tekrar,
                    olusturan_user_id=uid,
                    durum="ACIK",
                    created_at=an,
                )
                session.add(notu)
                session.flush()
                zaman_degisti = True

            notu.baslik = baslik
            notu.metin = metin
            notu.ilk_vade = ilk
            notu.tekrar_dakika = tekrar
            notu.updated_at = an
            aktivite = session.get(Aktivite, int(notu.aktivite_id))
            if aktivite is not None:
                aktivite.konu = baslik
                aktivite.aciklama = metin
                aktivite.plan_tarih = ilk.date()
                aktivite.plan_saat = ilk.strftime("%H:%M")
                aktivite.updated_at = an

            mevcut = {
                int(a.user_id): a
                for a in session.scalars(
                    select(AktiviteHatirlatmaAlici).where(
                        AktiviteHatirlatmaAlici.not_id == int(notu.id)
                    )
                ).all()
            }
            istenen = set(alicilar)
            ilk_sonraki = ilk if ilk > an else an
            for user_id, satir in mevcut.items():
                if user_id not in istenen:
                    satir.aktif = False
            for user_id in alicilar:
                satir = mevcut.get(user_id)
                if satir is None:
                    session.add(
                        AktiviteHatirlatmaAlici(
                            not_id=int(notu.id),
                            user_id=user_id,
                            aktif=True,
                            sonraki_vade=ilk_sonraki,
                        )
                    )
                else:
                    yeni_mi = not satir.aktif
                    satir.aktif = True
                    if zaman_degisti or yeni_mi:
                        satir.sonraki_vade = ilk_sonraki
                        satir.son_gosterim = None
            session.flush()
            sonuc = cls._ozet(session, notu)
            sonuc["saat_bos"] = saat_bos
            return sonuc

    @classmethod
    def getir(cls, not_id: int) -> dict[str, Any]:
        yetki_zorunlu(*GORUNTULEME_YETKI)
        AktiviteService.ensure_schema()
        uid = int(oturum.user_id or 0)
        with get_session() as session:
            notu = session.get(AktiviteHatirlatmaNotu, int(not_id))
            if notu is None or not cls._gorebilir(session, notu, uid):
                raise ValueError("Hatırlatma notu bulunamadı.")
            return cls._ozet(session, notu)

    @classmethod
    def listele(cls, *, filtre: str = "acik", arama: str = "", simdi: datetime | None = None) -> list[dict[str, Any]]:
        yetki_zorunlu(*GORUNTULEME_YETKI)
        AktiviteService.ensure_schema()
        uid = int(oturum.user_id or 0)
        an = _simdi(simdi)
        aranan = (arama or "").strip().casefold()
        with get_session() as session:
            alici_notlar = select(AktiviteHatirlatmaAlici.not_id).where(
                AktiviteHatirlatmaAlici.user_id == uid,
                AktiviteHatirlatmaAlici.aktif.is_(True),
            )
            q = select(AktiviteHatirlatmaNotu).where(
                or_(
                    AktiviteHatirlatmaNotu.olusturan_user_id == uid,
                    AktiviteHatirlatmaNotu.id.in_(alici_notlar),
                )
            )
            if filtre == "tamamlanan":
                q = q.where(AktiviteHatirlatmaNotu.durum == "TAMAMLANDI")
            elif filtre == "zamani_gelen":
                gelen = select(AktiviteHatirlatmaAlici.not_id).where(
                    AktiviteHatirlatmaAlici.aktif.is_(True),
                    AktiviteHatirlatmaAlici.sonraki_vade <= an,
                )
                q = q.where(
                    AktiviteHatirlatmaNotu.durum == "ACIK",
                    AktiviteHatirlatmaNotu.id.in_(gelen),
                )
            else:
                q = q.where(AktiviteHatirlatmaNotu.durum == "ACIK")
            q = q.order_by(AktiviteHatirlatmaNotu.ilk_vade.asc(), AktiviteHatirlatmaNotu.id.asc())
            sonuc = []
            for notu in session.scalars(q).all():
                if aranan:
                    havuz = f"{notu.baslik} {notu.metin}".casefold()
                    if aranan not in havuz:
                        continue
                sonuc.append(cls._ozet(session, notu))
            return sonuc

    @classmethod
    def tamamla(cls, not_id: int, *, simdi: datetime | None = None) -> dict[str, Any]:
        yazma_zorunlu(*YAZMA_YETKI)
        AktiviteService.ensure_schema()
        uid = int(oturum.user_id or 0)
        an = _simdi(simdi)
        with get_session() as session:
            notu = session.scalar(
                select(AktiviteHatirlatmaNotu)
                .where(AktiviteHatirlatmaNotu.id == int(not_id))
                .with_for_update()
            )
            if notu is None:
                raise ValueError("Hatırlatma notu bulunamadı.")
            alici = session.scalar(
                select(AktiviteHatirlatmaAlici.id).where(
                    AktiviteHatirlatmaAlici.not_id == int(notu.id),
                    AktiviteHatirlatmaAlici.user_id == uid,
                    AktiviteHatirlatmaAlici.aktif.is_(True),
                )
            )
            if int(notu.olusturan_user_id) != uid and alici is None:
                raise ValueError("Bu notu tamamlama yetkiniz yok.")
            if notu.durum == "TAMAMLANDI":
                return cls._ozet(session, notu)
            if notu.durum != "ACIK":
                raise ValueError("Bu not tamamlanamaz.")
            notu.durum = "TAMAMLANDI"
            notu.tamamlayan_user_id = uid
            notu.tamamlanma_tarihi = an
            notu.updated_at = an
            aktivite = session.get(Aktivite, int(notu.aktivite_id))
            if aktivite is not None and aktivite.durum not in ("TAMAMLANDI", "IPTAL"):
                aktivite.durum = "TAMAMLANDI"
                aktivite.tamamlanma_tarihi = an
                aktivite.sonuc_kod = "HATIRLATMA"
                aktivite.updated_at = an
            session.flush()
            return cls._ozet(session, notu)

    @classmethod
    def oturum_nabzi(cls, user_id: int, oturum_anahtari: str, *, simdi: datetime | None = None) -> bool:
        """Bu oturum gösterim hakkını alabiliyorsa True. Başka canlı oturum varsa False."""
        AktiviteService.ensure_schema()
        an = _simdi(simdi)
        anahtar = (oturum_anahtari or "").strip()
        if not anahtar:
            return False
        with get_session() as session:
            kayit = session.get(AktiviteHatirlatmaOturum, int(user_id))
            if kayit is None:
                session.add(
                    AktiviteHatirlatmaOturum(
                        user_id=int(user_id),
                        oturum_anahtari=anahtar,
                        son_nabiz=an,
                    )
                )
                session.flush()
                return True
            yas = (an - kayit.son_nabiz).total_seconds()
            if kayit.oturum_anahtari == anahtar or yas >= OTURUM_KIRA_SN:
                kayit.oturum_anahtari = anahtar
                kayit.son_nabiz = an
                session.flush()
                return True
            return False

    @classmethod
    def siradaki(cls, user_id: int, oturum_anahtari: str, *, simdi: datetime | None = None) -> dict[str, Any] | None:
        """Vadesi gelen tek notu döndürür; göstermeden tekrar sayacını ilerletmez."""
        an = _simdi(simdi)
        if not cls.oturum_nabzi(user_id, oturum_anahtari, simdi=an):
            return None
        AktiviteService.ensure_schema()
        with get_session() as session:
            son = session.scalar(
                select(func.max(AktiviteHatirlatmaAlici.son_gosterim)).where(
                    AktiviteHatirlatmaAlici.user_id == int(user_id)
                )
            )
            if son is not None and (an - son).total_seconds() < KUYRUK_ARA_SN:
                return None
            satir = session.execute(
                select(AktiviteHatirlatmaAlici, AktiviteHatirlatmaNotu)
                .join(
                    AktiviteHatirlatmaNotu,
                    AktiviteHatirlatmaNotu.id == AktiviteHatirlatmaAlici.not_id,
                )
                .where(
                    AktiviteHatirlatmaAlici.user_id == int(user_id),
                    AktiviteHatirlatmaAlici.aktif.is_(True),
                    AktiviteHatirlatmaAlici.sonraki_vade <= an,
                    AktiviteHatirlatmaNotu.durum == "ACIK",
                )
                .order_by(
                    AktiviteHatirlatmaAlici.sonraki_vade.asc(),
                    AktiviteHatirlatmaNotu.id.asc(),
                )
                .limit(1)
            ).first()
            if satir is None:
                return None
            alici, notu = satir
            ozet = cls._ozet(session, notu)
            ozet["alici_user_id"] = int(alici.user_id)
            ozet["sonraki_vade"] = alici.sonraki_vade
            return ozet

    @classmethod
    def gosterildi(
        cls,
        not_id: int,
        user_id: int,
        oturum_anahtari: str,
        *,
        simdi: datetime | None = None,
    ) -> bool:
        """Gerçek gösterimden sonra bu alıcının sonraki vadesini kurar."""
        an = _simdi(simdi)
        if not cls.oturum_nabzi(user_id, oturum_anahtari, simdi=an):
            return False
        with get_session() as session:
            notu = session.get(AktiviteHatirlatmaNotu, int(not_id))
            if notu is None or notu.durum != "ACIK":
                return False
            alici = session.scalar(
                select(AktiviteHatirlatmaAlici)
                .where(
                    AktiviteHatirlatmaAlici.not_id == int(not_id),
                    AktiviteHatirlatmaAlici.user_id == int(user_id),
                    AktiviteHatirlatmaAlici.aktif.is_(True),
                )
                .with_for_update()
            )
            if alici is None or alici.sonraki_vade > an:
                return False
            son = session.scalar(
                select(func.max(AktiviteHatirlatmaAlici.son_gosterim)).where(
                    AktiviteHatirlatmaAlici.user_id == int(user_id),
                    AktiviteHatirlatmaAlici.not_id != int(not_id),
                )
            )
            if son is not None and (an - son).total_seconds() < KUYRUK_ARA_SN:
                return False
            alici.son_gosterim = an
            alici.sonraki_vade = an + timedelta(minutes=int(notu.tekrar_dakika))
            session.flush()
            return True

    @classmethod
    def acik_mi(cls, not_id: int) -> bool:
        AktiviteService.ensure_schema()
        with get_session() as session:
            notu = session.get(AktiviteHatirlatmaNotu, int(not_id))
            return bool(notu is not None and notu.durum == "ACIK")

    @staticmethod
    def _ozet(session, notu: AktiviteHatirlatmaNotu) -> dict[str, Any]:
        alicilar = list(
            session.scalars(
                select(AktiviteHatirlatmaAlici)
                .where(
                    AktiviteHatirlatmaAlici.not_id == int(notu.id),
                    AktiviteHatirlatmaAlici.aktif.is_(True),
                )
                .order_by(AktiviteHatirlatmaAlici.user_id)
            ).all()
        )
        sonraki = min((a.sonraki_vade for a in alicilar), default=None)
        return {
            "id": int(notu.id),
            "aktivite_id": int(notu.aktivite_id),
            "baslik": notu.baslik,
            "metin": notu.metin or "",
            "ilk_vade": notu.ilk_vade,
            "tekrar_dakika": int(notu.tekrar_dakika),
            "olusturan_user_id": int(notu.olusturan_user_id),
            "durum": notu.durum,
            "tamamlayan_user_id": notu.tamamlayan_user_id,
            "tamamlanma_tarihi": notu.tamamlanma_tarihi,
            "alici_user_idleri": [int(a.user_id) for a in alicilar],
            "sonraki_vade": sonraki,
            "alicilar": [
                {
                    "user_id": int(a.user_id),
                    "son_gosterim": a.son_gosterim,
                    "sonraki_vade": a.sonraki_vade,
                }
                for a in alicilar
            ],
        }
