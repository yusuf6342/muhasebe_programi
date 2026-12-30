from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.cari_service import CariService
from database.database import get_session
from database.access import yazma_zorunlu
from database.models.cari import Cari, CariIslem, SatisHareketi
from database.models.kk_cekimi import KkCekimi
from database.turkce_normalize import tr_iceriyor

KK_ODEME_ADI = "MÜŞTERİDEN TEDARİKÇİYE KREDİ KARTI İLE ÖDEME"


class KkCekimiService:
    @staticmethod
    def listele(arama: str = "") -> list[dict[str, Any]]:
        arama = arama.strip()
        with get_session() as session:
            kayitlar = session.scalars(
                select(KkCekimi)
                .options(selectinload(KkCekimi.musteri), selectinload(KkCekimi.tedarikci))
                .order_by(KkCekimi.tarih.desc(), KkCekimi.id.desc())
            ).all()
            sonuc = []
            from database.islem_saati import cari_belge_saatleri

            saatler = cari_belge_saatleri(session, [f.belge_no for f in kayitlar])
            for fis in kayitlar:
                if fis.durum == "İPTAL":
                    continue
                kayit = {
                    "id": fis.id,
                    "belge_no": fis.belge_no,
                    "tarih": fis.tarih,
                    "islem_saati": saatler.get((fis.belge_no or "").strip()),
                    "tutar": fis.tutar,
                    "banka": fis.banka,
                    "cekim_turu": fis.cekim_turu,
                    "taksit_sayisi": fis.taksit_sayisi,
                    "aciklama": fis.aciklama or "",
                    "musteri_id": fis.musteri_id,
                    "tedarikci_id": fis.tedarikci_id,
                    "musteri_kodu": fis.musteri.cari_kodu if fis.musteri else "",
                    "musteri_unvan": fis.musteri.unvan if fis.musteri else "",
                    "tedarikci_kodu": fis.tedarikci.cari_kodu if fis.tedarikci else "",
                    "tedarikci_unvan": fis.tedarikci.unvan if fis.tedarikci else "",
                }
                if arama and not tr_iceriyor(
                    arama,
                    kayit["belge_no"], kayit["musteri_kodu"], kayit["musteri_unvan"],
                    kayit["tedarikci_kodu"], kayit["tedarikci_unvan"], kayit["banka"],
                    kayit["cekim_turu"], kayit["aciklama"],
                ):
                    continue
                sonuc.append(kayit)
            return sonuc

    @staticmethod
    def makbuz_listesi(
        limit: int = 500,
        *,
        arama: str | None = None,
        baslangic: date | None = None,
        bitis: date | None = None,
        durum: str | None = None,
    ) -> list[SimpleNamespace]:
        """Tahsilat makbuzları listesi için KK çekim fişleri (iptaller dahil).

        durum: kasa makbuzu filtre değerleri — "AÇIK" veya "IPTAL".
        """
        with get_session() as session:
            q = (
                select(KkCekimi)
                .options(selectinload(KkCekimi.musteri), selectinload(KkCekimi.tedarikci))
                .order_by(KkCekimi.tarih.desc(), KkCekimi.id.desc())
            )
            if baslangic:
                q = q.where(KkCekimi.tarih >= baslangic)
            if bitis:
                q = q.where(KkCekimi.tarih <= bitis)
            if durum:
                q = q.where(KkCekimi.durum == ("İPTAL" if durum == "IPTAL" else "AÇIK"))
            aranan = (arama or "").strip()
            if not aranan:
                q = q.limit(limit)
            sonuc = []
            for fis in session.scalars(q).all():
                m, t = fis.musteri, fis.tedarikci
                if aranan and not tr_iceriyor(
                    aranan, fis.belge_no, fis.banka, fis.aciklama or "", KK_ODEME_ADI,
                    getattr(m, "cari_kodu", ""), getattr(m, "unvan", ""),
                    getattr(t, "cari_kodu", ""), getattr(t, "unvan", ""),
                ):
                    continue
                sonuc.append(
                    SimpleNamespace(
                        kk_cekimi=True,
                        id=fis.id,
                        belge_no=fis.belge_no,
                        makbuz_no=None,
                        tarih=fis.tarih,
                        tutar=Decimal(str(fis.tutar)),
                        durum="IPTAL" if fis.durum == "İPTAL" else "AÇIK",
                        aciklama=fis.aciklama or "",
                        banka=fis.banka,
                        taksit_sayisi=int(fis.taksit_sayisi or 1),
                        musteri=SimpleNamespace(cari_kodu=m.cari_kodu, unvan=m.unvan) if m else None,
                        tedarikci=SimpleNamespace(cari_kodu=t.cari_kodu, unvan=t.unvan) if t else None,
                    )
                )
                if len(sonuc) >= limit:
                    break
            return sonuc

    @staticmethod
    def getir(belge_no: str) -> dict[str, Any]:
        belge_no = (belge_no or "").strip()
        with get_session() as session:
            fis = session.scalar(
                select(KkCekimi)
                .where(KkCekimi.belge_no == belge_no)
                .options(selectinload(KkCekimi.musteri), selectinload(KkCekimi.tedarikci))
            )
            if not fis:
                raise ValueError("KK çekim fişi bulunamadı.")
            if fis.durum == "İPTAL":
                raise ValueError("İptal edilmiş fiş güncellenemez.")
            from database.islem_saati import cari_belge_saatleri

            saat = cari_belge_saatleri(session, [fis.belge_no]).get(fis.belge_no)
            musteri = fis.musteri
            tedarikci = fis.tedarikci
            return {
                "belge_no": fis.belge_no,
                "tarih": fis.tarih,
                "tutar": Decimal(str(fis.tutar)),
                "banka": fis.banka,
                "cekim_turu": fis.cekim_turu,
                "taksit_sayisi": int(fis.taksit_sayisi or 1),
                "aciklama": fis.aciklama or "",
                "musteri_id": fis.musteri_id,
                "tedarikci_id": fis.tedarikci_id,
                "musteri_etiket": (
                    f"{musteri.cari_kodu} - {musteri.unvan}" if musteri else ""
                ),
                "tedarikci_etiket": (
                    f"{tedarikci.cari_kodu} - {tedarikci.unvan}" if tedarikci else ""
                ),
                "durum": fis.durum,
                "islem_saati": saat,
            }

    @staticmethod
    def _belge_no(session) -> str:
        """KKC belge no — iptal edilmiş fişler de sayılır (unique çakışmasın)."""
        yil = date.today().year
        like = f"KKC-{yil}-%"
        mevcut = set(
            session.scalars(select(CariIslem.belge_no).where(CariIslem.belge_no.like(like))).all()
        )
        mevcut.update(
            session.scalars(select(KkCekimi.belge_no).where(KkCekimi.belge_no.like(like))).all()
        )
        from database.ortak_makbuz_service import rezerve_nolar

        mevcut.update(rezerve_nolar(session, like))
        sira = 1
        for no in mevcut:
            try:
                sira = max(sira, int(str(no).rsplit("-", 1)[-1]) + 1)
            except ValueError:
                pass
        return f"KKC-{yil}-{sira:04d}"

    @staticmethod
    def _musteri_kredi_satiri(session, musteri_id: int, belge_no: str):
        """Müşteri tarafındaki KKC alacak (negatif kalan) SatisHareketi satırı."""
        return session.scalar(
            select(SatisHareketi).where(
                SatisHareketi.belge_no == belge_no,
                SatisHareketi.cari_id == int(musteri_id),
            )
        )

    @staticmethod
    def _etkileri_geri_al(session, belge_no: str) -> None:
        """Açık fişin cari/satış etkilerini geri alır; KkCekimi kaydını siler."""
        fis = session.scalar(select(KkCekimi).where(KkCekimi.belge_no == belge_no))
        if not fis:
            raise ValueError("KK çekim fişi bulunamadı.")
        if fis.durum == "İPTAL":
            raise ValueError("İptal edilmiş fiş güncellenemez.")

        islemler = list(
            session.scalars(
                select(CariIslem).where(
                    CariIslem.belge_no == belge_no,
                    CariIslem.islem_turu == "KK Çekimi",
                )
            ).all()
        )
        musteri_islem = next((i for i in islemler if i.alacak > 0), None)
        tedarikci_islem = next((i for i in islemler if i.borc > 0), None)
        if musteri_islem is None or tedarikci_islem is None:
            raise ValueError("KK çekim fişi eksik cari kayıtlı; işlem geri alınamaz.")

        tutar = Decimal(str(musteri_islem.alacak))
        tedarikci_hareket = session.scalar(
            select(SatisHareketi).where(
                SatisHareketi.belge_no == belge_no,
                SatisHareketi.cari_id == tedarikci_islem.cari_id,
            )
        )
        from database.acik_kalem_service import AcikKalemService

        if tedarikci_hareket is not None:
            AcikKalemService.kalem_kaldir(session, tedarikci_hareket, neden=f"KK çekimi geri alındı {belge_no}")
            if tedarikci_hareket.kalan_acik_tutar < tedarikci_hareket.satis_tutari:
                raise ValueError(
                    "Tedarikçi bakiyesinde bu çekimin bir kısmı kapanmış; güncellenemez/iptal edilemez."
                )
            session.delete(tedarikci_hareket)
            session.flush()

        # Müşteri: tahsisler + kalan alacak (avans) satırı merkezde; eski fişlerde LIFO
        CariService._aciklara_geri_al(session, musteri_islem.cari_id, tutar, belge_no)

        for islem in islemler:
            session.delete(islem)

        from database.models.finans import FinansHareketi

        for hareket in session.scalars(
            select(FinansHareketi).where(FinansHareketi.belge_no == belge_no)
        ).all():
            session.delete(hareket)

        session.delete(fis)
        session.flush()

    @staticmethod
    def _aciklama_metinleri(
        *,
        musteri_unvan: str,
        tedarikci_unvan: str,
        banka: str,
        taksit_sayisi: int,
        aciklama: str | None,
    ) -> tuple[str, str, str]:
        """(tam_aciklama, musteri_islem_aciklama, tedarikci_islem_aciklama)."""
        taksit_metin = "Tek çekim" if taksit_sayisi == 1 else f"{taksit_sayisi} taksit"
        detay = f"{banka} / {taksit_metin}"
        kullanici = (aciklama or "").strip()
        tam = f"{kullanici} ({detay})" if kullanici else detay
        return (
            tam,
            f"Alacak → {tedarikci_unvan} | {tam}",
            f"Borç ← {musteri_unvan} | {tam}",
        )

    @staticmethod
    def kaydet(
        musteri_id: int,
        tedarikci_id: int,
        tarih: date,
        tutar,
        banka: str,
        taksit_sayisi: int | str = 1,
        aciklama: str | None = None,
        belge_no: str | None = None,
    ) -> dict[str, Any]:
        yazma_zorunlu("finans_duzenleme", "yeni_kayit")
        tutar = CariService._tutar(tutar)
        banka = (banka or "").strip()
        try:
            taksit_sayisi = int(str(taksit_sayisi).strip() or "1")
        except ValueError as hata:
            raise ValueError("Taksit sayısı geçerli bir tam sayı olmalıdır.") from hata

        if tutar <= 0:
            raise ValueError("Çekim tutarı pozitif olmalıdır.")
        if musteri_id == tedarikci_id:
            raise ValueError("Müşteri ve tedarikçi aynı olamaz.")
        if tarih > date.today():
            raise ValueError("İşlem tarihi gelecek bir tarih olamaz.")
        if not banka:
            raise ValueError("Kartın ait olduğu banka adı yazılmalıdır.")
        if taksit_sayisi < 1:
            raise ValueError("Taksit sayısı en az 1 olmalıdır.")
        if taksit_sayisi > 60:
            raise ValueError("Taksit sayısı 60'dan fazla olamaz.")

        cekim_turu = "TEK ÇEKİM" if taksit_sayisi == 1 else "TAKSİTLİ ÇEKİM"
        guncelleme = bool((belge_no or "").strip())
        aciklama_temiz = aciklama.strip() if aciklama else None

        with get_session() as session:
            musteri = session.get(Cari, musteri_id)
            tedarikci = session.get(Cari, tedarikci_id)
            if musteri is None or tedarikci is None:
                raise ValueError("Müşteri veya tedarikçi bulunamadı.")

            korunan_saatler = None
            if guncelleme:
                belge_no = belge_no.strip()
                fis = session.scalar(select(KkCekimi).where(KkCekimi.belge_no == belge_no))
                if fis is None:
                    raise ValueError("KK çekim fişi bulunamadı.")
                if fis.durum == "İPTAL":
                    raise ValueError("İptal edilmiş fiş güncellenemez.")
                korunan_saatler = [
                    (int(i.cari_id), i.islem_saati)
                    for i in session.scalars(
                        select(CariIslem).where(
                            CariIslem.belge_no == belge_no,
                            CariIslem.islem_turu == "KK Çekimi",
                        )
                    ).all()
                ]
                ayni_tutar_taraf = (
                    int(fis.musteri_id) == int(musteri_id)
                    and int(fis.tedarikci_id) == int(tedarikci_id)
                    and fis.tarih == tarih
                    and Decimal(str(fis.tutar)) == tutar
                )
                if ayni_tutar_taraf:
                    # K08: yalnız banka/taksit/açıklama → cari tutarları yeniden üretme
                    _tam, m_ack, t_ack = KkCekimiService._aciklama_metinleri(
                        musteri_unvan=musteri.unvan,
                        tedarikci_unvan=tedarikci.unvan,
                        banka=banka,
                        taksit_sayisi=taksit_sayisi,
                        aciklama=aciklama_temiz,
                    )
                    fis.banka = banka
                    fis.cekim_turu = cekim_turu
                    fis.taksit_sayisi = taksit_sayisi
                    fis.aciklama = aciklama_temiz
                    for islem in session.scalars(
                        select(CariIslem).where(
                            CariIslem.belge_no == belge_no,
                            CariIslem.islem_turu == "KK Çekimi",
                        )
                    ).all():
                        if Decimal(str(islem.alacak or 0)) > 0:
                            islem.aciklama = m_ack
                        elif Decimal(str(islem.borc or 0)) > 0:
                            islem.aciklama = t_ack
                    session.flush()
                    return {
                        "belge_no": belge_no,
                        "tutar": tutar,
                        "taksit_sayisi": taksit_sayisi,
                        "cekim_turu": cekim_turu,
                        "kalan_alacak": Decimal("0"),
                    }

                from database.odeme_sozu_service import OdemeSozuService

                OdemeSozuService.evrak_tutari_kontrol(session, belge_no, tutar)
                KkCekimiService._etkileri_geri_al(session, belge_no)
            else:
                belge_no = KkCekimiService._belge_no(session)

            _tam, m_ack, t_ack = KkCekimiService._aciklama_metinleri(
                musteri_unvan=musteri.unvan,
                tedarikci_unvan=tedarikci.unvan,
                banka=banka,
                taksit_sayisi=taksit_sayisi,
                aciklama=aciklama_temiz,
            )

            # Açık borçlara FIFO; kalan müşteri alacağı SatisHareketi'nde (negatif) tutulur → listede bakiye görünür.
            from database.acik_kalem_service import AcikKalemService

            kalan = CariService._alacak_uygula(
                session, musteri_id, tutar, belge_no, tarih, kaynak_tur="KK_CEKIMI"
            )["avans"]
            AcikKalemService.borc_etkisi(session, tedarikci_id, tutar, belge_no=belge_no, tarih=tarih)
            from database.islem_saati import yeni_olay_saati, ortak_bacak_saati

            if korunan_saatler is None:
                saat = yeni_olay_saati(tarih, session)
                musteri_saat = tedarikci_saat = saat
            else:
                from database.islem_saati import ZAMAN_CELISKI

                ortak = ortak_bacak_saati(s for _cid, s in korunan_saatler)
                if ortak and ortak != ZAMAN_CELISKI:
                    musteri_saat = tedarikci_saat = ortak
                elif ortak == ZAMAN_CELISKI:
                    musteri_saat = next((s for cid, s in korunan_saatler if cid == int(musteri_id)), None)
                    tedarikci_saat = next((s for cid, s in korunan_saatler if cid == int(tedarikci_id)), None)
                else:
                    musteri_saat = tedarikci_saat = None
            session.add(
                CariIslem(
                    cari_id=musteri_id,
                    tarih=tarih,
                    islem_turu="KK Çekimi",
                    belge_no=belge_no,
                    aciklama=m_ack,
                    borc=Decimal("0"),
                    alacak=tutar,
                    hesap_adi=None,
                    karsi_cari_id=tedarikci_id,
                    islem_saati=musteri_saat,
                )
            )
            session.add(
                CariIslem(
                    cari_id=tedarikci_id,
                    tarih=tarih,
                    islem_turu="KK Çekimi",
                    belge_no=belge_no,
                    aciklama=t_ack,
                    borc=tutar,
                    alacak=Decimal("0"),
                    hesap_adi=None,
                    karsi_cari_id=musteri_id,
                    islem_saati=tedarikci_saat,
                )
            )

            session.add(
                KkCekimi(
                    belge_no=belge_no,
                    tarih=tarih,
                    musteri_id=musteri_id,
                    tedarikci_id=tedarikci_id,
                    tutar=tutar,
                    banka=banka,
                    cekim_turu=cekim_turu,
                    taksit_sayisi=taksit_sayisi,
                    aciklama=aciklama_temiz,
                    durum="AÇIK",
                )
            )
            session.flush()
            return {
                "belge_no": belge_no,
                "tutar": tutar,
                "taksit_sayisi": taksit_sayisi,
                "cekim_turu": cekim_turu,
                "kalan_alacak": kalan,
            }

    @staticmethod
    def kalici_sil(belge_no: str, neden: str | None = None) -> dict[str, Any]:
        """Ana fiş + iki cari hareketini veritabanından siler; IPTAL/ters kayıt üretmez."""
        yazma_zorunlu("finans_duzenleme", "iptal")
        belge_no = (belge_no or "").strip()
        if not belge_no.startswith("KKC-"):
            raise ValueError("Geçersiz KK çekim belge numarası.")
        neden = (neden or "").strip() or "KK çekimi kalıcı silindi"
        with get_session() as session:
            fis = session.scalar(
                select(KkCekimi)
                .where(KkCekimi.belge_no == belge_no)
                .options(selectinload(KkCekimi.musteri), selectinload(KkCekimi.tedarikci))
            )
            if fis is None:
                raise ValueError("KK çekim fişi bulunamadı.")
            if fis.durum == "İPTAL":
                raise ValueError("İptal edilmiş fiş kalıcı silinemez; listeden zaten etkisiz.")
            from database.muhasebe_service import kapali_donem_zorunlu_degil
            from database.odeme_sozu_service import OdemeSozuService

            kapali_donem_zorunlu_degil(session, fis.tarih, "KK çekimi")
            snap = {
                "entity": {
                    "belge_no": belge_no,
                    "tutar": str(fis.tutar),
                    "musteri_id": fis.musteri_id,
                    "tedarikci_id": fis.tedarikci_id,
                    "tarih": str(fis.tarih),
                    "banka": fis.banka,
                    "taksit_sayisi": int(fis.taksit_sayisi or 1),
                },
                "related": [],
            }
            tutar = Decimal(str(fis.tutar))
            musteri_kod = fis.musteri.cari_kodu if fis.musteri else ""
            tedarikci_kod = fis.tedarikci.cari_kodu if fis.tedarikci else ""
            OdemeSozuService.evrak_baglantilarini_iptal(
                session, belge_no, neden=neden
            )
            KkCekimiService._etkileri_geri_al(session, belge_no)
            session.flush()

        from database.deleted_record_service import ENTITY_KK_CEKIMI, safe_log_cancel_snapshot

        safe_log_cancel_snapshot(
            ENTITY_KK_CEKIMI,
            belge_no,
            note=neden,
            snapshot=snap,
            record_code=belge_no,
            record_title=f"KK çekimi {belge_no}",
            amount=tutar,
            module="finans",
        )
        return {
            "belge_no": belge_no,
            "tutar": tutar,
            "musteri_kodu": musteri_kod,
            "tedarikci_kodu": tedarikci_kod,
        }

    @staticmethod
    def iptal_et(belge_no: str) -> None:
        yazma_zorunlu("finans_duzenleme", "iptal")
        belge_no = (belge_no or "").strip()
        if not belge_no.startswith("KKC-"):
            raise ValueError("Geçersiz KK çekim belge numarası.")
        with get_session() as session:
            fis = session.scalar(select(KkCekimi).where(KkCekimi.belge_no == belge_no))
            if fis is None:
                raise ValueError("KK çekim fişi bulunamadı.")
            if fis.durum == "İPTAL":
                raise ValueError("Fiş zaten iptal edilmiş.")

            # Soft-iptal: etkileri geri al, fişi İPTAL olarak yeniden yaz (belge no korunur)
            musteri_id = fis.musteri_id
            tedarikci_id = fis.tedarikci_id
            tarih = fis.tarih
            tutar = Decimal(str(fis.tutar))
            banka = fis.banka
            cekim_turu = fis.cekim_turu
            taksit_sayisi = fis.taksit_sayisi
            aciklama = fis.aciklama

            KkCekimiService._etkileri_geri_al(session, belge_no)
            session.add(
                KkCekimi(
                    belge_no=belge_no,
                    tarih=tarih,
                    musteri_id=musteri_id,
                    tedarikci_id=tedarikci_id,
                    tutar=tutar,
                    banka=banka,
                    cekim_turu=cekim_turu,
                    taksit_sayisi=taksit_sayisi,
                    aciklama=aciklama,
                    durum="İPTAL",
                )
            )
            from database.odeme_sozu_service import OdemeSozuService

            OdemeSozuService.evrak_baglantilarini_iptal(session, belge_no, neden="KK çekimi iptal")
            session.flush()

        from database.deleted_record_service import ENTITY_KK_CEKIMI, safe_log_cancel

        safe_log_cancel(ENTITY_KK_CEKIMI, belge_no, note="KK çekimi iptal")

    @staticmethod
    def eksik_alacaklari_onar() -> int:
        """
        Eski AÇIK fişlerde müşteri alacak SatisHareketi yoksa ekler.
        (Açık borçlara uygulanmış kısım zaten düşülmüş; kalan alacak = tam tutar varsayımı
        yalnızca müşteri satırı yokken ve açık borç kalmamışsa güvenli değil —
        bu yüzden: mevcut açık borçlara dokunmadan, fiş tutarının tamamını alacak satırı
        olarak yazmayız; bunun yerine fiş tutarı − o anda uygulanmış gibi davranırız.

        Pratik: müşteri KKC satırı yoksa, fiş tutarının tamamını negatif kalan olarak ekle.
        (Önceki sürüm fazla tutarı hiç yazmıyordu; açık borçlar zaten FIFO ile kapanmışsa
        tamamı alacak kalmalı.)
        """
        adet = 0
        with get_session() as session:
            fisler = session.scalars(
                select(KkCekimi)
                .where(KkCekimi.durum == "AÇIK")
                .order_by(KkCekimi.tarih, KkCekimi.id)
            ).all()
            for fis in fisler:
                mevcut = KkCekimiService._musteri_kredi_satiri(
                    session, fis.musteri_id, fis.belge_no
                )
                if mevcut is not None:
                    continue
                tutar = Decimal(str(fis.tutar))
                # Fiş kaydı sırasında FIFO uygulanmış olabilir; kalan alacak bilinmiyor.
                # Müşterinin hâlâ pozitif açık borcu varsa bu fiş için alacak satırı ekleme
                # (borç zaten düşülmüş demektir, fazla yok veya belirsiz).
                acik = sum(
                    (
                        Decimal(str(h.kalan_acik_tutar))
                        for h in session.scalars(
                            select(SatisHareketi).where(
                                SatisHareketi.cari_id == fis.musteri_id,
                                SatisHareketi.kalan_acik_tutar > 0,
                            )
                        ).all()
                    ),
                    Decimal("0"),
                )
                # Alacak fişlerinin toplamı (bu müşteri, AÇIK, henüz satırı olmayanlar dahil)
                # En güvenlisi: müşteri açık borç 0 ise tüm eksik KKC tutarlarını alacak yaz.
                if acik > 0:
                    continue
                session.add(
                    SatisHareketi(
                        cari_id=fis.musteri_id,
                        satis_tarihi=fis.tarih,
                        belge_no=fis.belge_no,
                        satis_tutari=Decimal("0"),
                        kalan_acik_tutar=-tutar,
                    )
                )
                adet += 1
            session.flush()
        return adet
