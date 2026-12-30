import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

_LOG = logging.getLogger(__name__)

from database.cari_service import CariService
from database.database import get_session
from database.access import yazma_zorunlu
from database.finans_service import FinansService
from database.models.cari import Cari, CariIslem, SatisHareketi
from database.models.finans import FinansHareketi
from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
from database.models.satis_iade_faturasi import SatisIadeFaturasi, SatisIadeFaturasiSatiri
from database.models.stok import Depo, StokHareketi, StokKarti, StokLotu
from database.satis_faturasi_service import SatisFaturasiService
from database.satis_siparisi_service import decimal
from database.stok_service import birim_anahtari


class SatisIadeFaturasiService:
    @staticmethod
    def aktif_musterileri():
        with get_session() as session:
            return list(session.scalars(select(Cari).where(Cari.aktif.is_(True)).order_by(Cari.cari_kodu)).all())

    @staticmethod
    def iade_no() -> str:
        return f"IAD-{datetime.now():%Y%m%d%H%M%S%f}"

    @staticmethod
    def listele(cari_id: int | None = None) -> list[dict[str, Any]]:
        """cari_id verilirse yalnız o müşterinin iadeleri."""
        with get_session() as session:
            sorgu = (
                select(SatisIadeFaturasi)
                .options(
                    selectinload(SatisIadeFaturasi.cari),
                    selectinload(SatisIadeFaturasi.kaynak_fatura),
                    selectinload(SatisIadeFaturasi.satirlar),
                )
                .order_by(SatisIadeFaturasi.iade_tarihi.desc(), SatisIadeFaturasi.id.desc())
            )
            if cari_id is not None:
                sorgu = sorgu.where(SatisIadeFaturasi.cari_id == int(cari_id))
            kayitlar = session.scalars(sorgu).all()
            return [{"iade": i, **SatisIadeFaturasiService.toplam(i.satirlar)} for i in kayitlar]

    @staticmethod
    def getir(iade_id: int) -> SatisIadeFaturasi | None:
        with get_session() as session:
            return session.scalar(
                select(SatisIadeFaturasi)
                .options(
                    selectinload(SatisIadeFaturasi.cari),
                    selectinload(SatisIadeFaturasi.kaynak_fatura),
                    selectinload(SatisIadeFaturasi.satirlar),
                )
                .where(SatisIadeFaturasi.id == iade_id)
            )

    @staticmethod
    def _temel(miktar, birim, urun_kodu) -> Decimal:
        try:
            from fatura_satir_birim_service import temel_miktar

            return Decimal(str(temel_miktar(miktar, birim or "Adet", urun_kodu)))
        except Exception:
            return Decimal(str(miktar or 0))

    @staticmethod
    def _kayitli_carpan(satir) -> Decimal | None:
        try:
            c = Decimal(str(getattr(satir, "birim_carpani", None) or 0))
        except Exception:
            return None
        return c if c > 0 else None

    @staticmethod
    def _satir_temel(satir) -> Decimal:
        """Kaydedilmiş satırın temel miktarı: satırda saklanan katsayı (kart sonradan değişmiş olabilir)."""
        c = SatisIadeFaturasiService._kayitli_carpan(satir)
        if c is not None:
            return Decimal(str(satir.miktar or 0)) * c
        return SatisIadeFaturasiService._temel(satir.miktar, satir.birim, satir.urun_kodu)

    @staticmethod
    def _onceki_iadeler(session, satir_idleri: list[int], haric_iade_id=None) -> dict[int, list[dict]]:
        """Satış satırı → bu satıra bağlı (iptal olmayan) iade satırları."""
        if not satir_idleri:
            return {}
        sorgu = (
            select(SatisIadeFaturasiSatiri, SatisIadeFaturasi)
            .join(SatisIadeFaturasi, SatisIadeFaturasiSatiri.iade_id == SatisIadeFaturasi.id)
            .where(
                SatisIadeFaturasiSatiri.kaynak_fatura_satiri_id.in_(satir_idleri),
                SatisIadeFaturasi.durum != "İPTAL",
            )
        )
        if haric_iade_id:
            sorgu = sorgu.where(SatisIadeFaturasi.id != int(haric_iade_id))
        sonuc: dict[int, list[dict]] = {}
        for satir, iade in session.execute(sorgu).all():
            sonuc.setdefault(int(satir.kaynak_fatura_satiri_id), []).append({
                "iade_no": iade.iade_no,
                "tarih": iade.iade_tarihi,
                "miktar": Decimal(str(satir.miktar or 0)),
                "birim": satir.birim,
                "temel_miktar": SatisIadeFaturasiService._satir_temel(satir),
            })
        return sonuc

    @staticmethod
    def musteri_urun_gecmisi(cari_id: int, urun_kodu: str, *, haric_iade_id=None) -> dict[str, Any]:
        """Aynı müşterinin bu ürüne ait ONAYLI satış satırları (yeniden eskiye) ve iade durumu.

        Tutarlar: net birim fiyat / net satır tutarı iskonto sonrası ve KDV HARİÇ;
        satir_kdv_dahil ayrıca verilir. Kalan iade edilebilir miktar stok temel biriminde hesaplanır.
        Başka carinin satışları hiçbir koşulda dönmez.
        """
        from database.satis_faturasi_service import SatisFaturasiService

        urun_kodu = (urun_kodu or "").strip()
        if not cari_id or not urun_kodu:
            return {"aldi": False, "adet": 0, "son_fiyat": None, "ortalama_fiyat": None, "gecmis": []}
        with get_session() as session:
            satirlar = session.scalars(
                select(SatisFaturasiSatiri)
                .join(SatisFaturasi)
                .where(
                    SatisFaturasi.cari_id == int(cari_id),
                    SatisFaturasi.onaylandi.is_(True),
                    SatisFaturasi.durum != "İPTAL",
                    SatisFaturasi.is_deleted.is_not(True),
                    SatisFaturasiSatiri.urun_kodu == urun_kodu,
                )
                .options(selectinload(SatisFaturasiSatiri.fatura))
                .order_by(
                    SatisFaturasi.fatura_tarihi.desc(),
                    SatisFaturasi.id.desc(),
                    SatisFaturasiSatiri.id.desc(),
                )
            ).all()
            iadeler = SatisIadeFaturasiService._onceki_iadeler(
                session, [int(s.id) for s in satirlar], haric_iade_id
            )
            gecmis = []
            for satir in satirlar:
                miktar = Decimal(str(satir.miktar or 0))
                fiyat = Decimal(str(satir.birim_fiyat or 0))
                from database.fiyat_esas_service import haric_birim_fiyat

                fiyat = haric_birim_fiyat(
                    fiyat, satir.kdv_orani, bool(getattr(satir, "fiyat_kdv_dahil", False))
                )
                _, _, net_toplam = SatisFaturasiService._satir_net(
                    miktar,
                    fiyat,
                    satir.iskonto_orani,
                    getattr(satir, "iskonto_orani_2", 0) or 0,
                    getattr(satir, "iskonto_orani_3", 0) or 0,
                )
                kdv = Decimal(str(satir.kdv_orani or 0))
                net_fiyat = (net_toplam / miktar) if miktar else Decimal("0")
                satilan_temel = SatisIadeFaturasiService._satir_temel(satir)
                onceki = iadeler.get(int(satir.id), [])
                iade_temel = sum((i["temel_miktar"] for i in onceki), Decimal("0"))
                kalan_temel = max(Decimal("0"), satilan_temel - iade_temel)
                oran = (miktar / satilan_temel) if satilan_temel else Decimal("1")
                gecmis.append({
                    "fatura_no": satir.fatura.fatura_no,
                    "fatura_id": satir.fatura_id,
                    "tarih": satir.fatura.fatura_tarihi,
                    "miktar": miktar,
                    "birim": satir.birim,
                    "birim_fiyat": satir.birim_fiyat,
                    "iskonto_orani": satir.iskonto_orani,
                    "iskonto_orani_2": getattr(satir, "iskonto_orani_2", 0) or 0,
                    "iskonto_orani_3": getattr(satir, "iskonto_orani_3", 0) or 0,
                    "kdv_orani": kdv,
                    "net_fiyat": net_fiyat,
                    "net_satir_tutari": net_toplam,
                    "satir_kdv_dahil": (net_toplam * (Decimal("1") + kdv / Decimal("100"))).quantize(
                        Decimal("0.01")
                    ),
                    "fifo_birim_maliyeti": satir.fifo_birim_maliyeti,
                    "satir_id": satir.id,
                    "birim_carpani": SatisIadeFaturasiService._kayitli_carpan(satir),
                    "satilan_temel": satilan_temel,
                    "iade_edilen_temel": iade_temel,
                    "kalan_iade_temel": kalan_temel,
                    "kalan_iade_miktar": (kalan_temel * oran).quantize(Decimal("0.0001")),
                    "onceki_iadeler": onceki,
                    "tamamen_iade": kalan_temel <= 0,
                })
            aldi = bool(gecmis)
            son_fiyat = gecmis[0]["net_fiyat"] if gecmis else None
            ortalama = (
                sum((g["net_fiyat"] for g in gecmis), Decimal("0")) / Decimal(len(gecmis))
                if gecmis else None
            )
            return {
                "aldi": aldi,
                "adet": len(gecmis),
                "son_fiyat": son_fiyat,
                "ortalama_fiyat": ortalama,
                "gecmis": gecmis,
            }

    @staticmethod
    def iade_satiri_uyarilari(cari_id: int, satir: dict, *, haric_iade_id=None, diger_satirlar=()) -> list[str]:
        """Kaynak satış satırına bağlı iade satırı için miktar aşımı / birim farkı uyarıları."""
        kaynak_id = satir.get("kaynak_fatura_satiri_id")
        if not kaynak_id:
            return []
        kod = (satir.get("urun_kodu") or "").strip()
        gecmis = SatisIadeFaturasiService.musteri_urun_gecmisi(cari_id, kod, haric_iade_id=haric_iade_id)
        kaynak = next((g for g in gecmis["gecmis"] if int(g["satir_id"]) == int(kaynak_id)), None)
        if kaynak is None:
            return ["Seçilen kaynak satış satırı bu müşteriye ait onaylı bir satış değil."]
        uyarilar = []
        birim = satir.get("birim") or "Adet"
        if (kaynak["birim"] or "Adet") != birim:
            uyarilar.append(
                f"Birim farkı: satış {kaynak['birim']} ile yapılmış, iade {birim} olarak giriliyor "
                "(miktar stok temel birimine çevrilerek karşılaştırıldı)."
            )
        def _istenen(d: dict) -> Decimal:
            b = d.get("birim") or "Adet"
            if kaynak.get("birim_carpani") and birim_anahtari(b) == birim_anahtari(kaynak["birim"] or "Adet"):
                return Decimal(str(d.get("miktar") or 0)) * kaynak["birim_carpani"]
            return SatisIadeFaturasiService._temel(d.get("miktar") or 0, b, kod)

        istenen = _istenen(satir)
        ayni_kaynak = sum(
            (
                _istenen(d)
                for d in diger_satirlar
                if d is not satir and d.get("kaynak_fatura_satiri_id")
                and int(d["kaynak_fatura_satiri_id"]) == int(kaynak_id)
            ),
            Decimal("0"),
        )
        if istenen + ayni_kaynak > kaynak["kalan_iade_temel"]:
            uyarilar.append(
                f"Miktar aşımı: {kaynak['fatura_no']} satışından kalan iade edilebilir miktar "
                f"{kaynak['kalan_iade_temel']:f} (temel birim); bu iadede toplam "
                f"{(istenen + ayni_kaynak):f} isteniyor."
            )
        return uyarilar

    @staticmethod
    def musteri_satislari(cari_id: int) -> list[SatisFaturasi]:
        with get_session() as session:
            return list(
                session.scalars(
                    select(SatisFaturasi)
                    .where(
                        SatisFaturasi.cari_id == cari_id,
                        SatisFaturasi.durum != "İPTAL",
                        SatisFaturasi.onaylandi.is_(True),
                        SatisFaturasi.is_deleted.is_not(True),
                    )
                    .options(selectinload(SatisFaturasi.satirlar), selectinload(SatisFaturasi.cari))
                    .order_by(SatisFaturasi.fatura_tarihi.desc(), SatisFaturasi.id.desc())
                ).all()
            )

    @staticmethod
    def _fifo_maliyet_coz(session, veri, depo_adi: str) -> tuple[Decimal, SatisFaturasiSatiri | None]:
        """İade stoğuna yazılacak FIFO birim maliyeti.
        Öncelik: satırda verilen → kaynak fatura satırı → güncel depo FIFO.
        """
        kaynak = None
        kaynak_id = veri.get("kaynak_fatura_satiri_id")
        if kaynak_id:
            kaynak = session.get(SatisFaturasiSatiri, int(kaynak_id))
        verilen = veri.get("fifo_birim_maliyeti")
        if verilen not in (None, "", 0, "0"):
            return decimal(verilen, "FIFO maliyet", Decimal("0")), kaynak
        if kaynak is not None:
            satis_maliyeti = SatisFaturasiService.satir_birim_maliyeti(session, kaynak)
            if satis_maliyeti is not None:
                return Decimal(satis_maliyeti), kaynak
        from database.stok_service import StokService
        maliyetler = StokService.maliyetler(veri["urun_kodu"].strip(), depo_adi)
        return Decimal(maliyetler.get("fifo") or 0), kaynak

    @staticmethod
    def _iade_girisi(session, belge_no, tarih, stok_kodu, depo_adi, miktar, birim_maliyet, lot_no="", kaynak_satiri=None):
        """FIFO iade girişi:
        1) Kaynak faturadaki lot çıkışları varsa aynı lotlara geri yazılır (asıl FIFO tersine çevirme).
        2) Kalan miktar, satıştaki FIFO birim maliyetiyle yeni iade lotuna girer.
        """
        stok = session.scalar(select(StokKarti).where(StokKarti.stok_kodu == stok_kodu))
        depo = session.scalar(select(Depo).where(Depo.ad == depo_adi))
        if not stok:
            raise ValueError(f"{stok_kodu} kodlu ürünün stok kartı yok.")
        if not depo:
            raise ValueError(f"{depo_adi} deposu bulunamadı.")
        miktar = decimal(miktar, "İade miktarı", Decimal("0.0001"))
        maliyet = decimal(birim_maliyet, "FIFO birim maliyet", Decimal("0"))
        if kaynak_satiri is not None:
            satis_maliyeti = SatisFaturasiService.satir_birim_maliyeti(session, kaynak_satiri)
            if satis_maliyeti is not None:
                maliyet = Decimal(satis_maliyeti)

        kalan = miktar
        kullanilan = []
        from database import satis_lot_service as sls

        plan = sls.iade_plani(session, kaynak_satiri, stok, miktar, lot_no)
        diger_depo = []
        for t, pay in plan or ():
            lot = session.get(StokLotu, int(t["lot_id"]))
            if (lot is None or lot.depo_id != depo.id or lot.stok_id != stok.id
                    or (getattr(lot, "sahip_turu", None) or "BIZE").upper() == "TEDARIKCI"):
                diger_depo.append((t, pay))
                continue
            lot.kalan_miktar += pay
            session.add(StokHareketi(
                tarih=tarih, hareket_turu="İADE GİRİŞ", belge_no=belge_no,
                stok_id=stok.id, depo_id=depo.id, lot_id=lot.id,
                miktar=pay, birim_maliyet=lot.birim_maliyet,
            ))
            sls.iade_yaz(session, belge_no, t, lot.id, pay)
            kullanilan.append(f"{lot.lot_no}:{pay.normalize():f}")
            kalan -= pay

        # 1) Orijinal satış lotlarına geri koy (lot_cikisi: "LOT-A:2, LOT-B:1")
        if plan is None and kaynak_satiri and kaynak_satiri.lot_cikisi:
            for parca in kaynak_satiri.lot_cikisi.split(","):
                if kalan <= 0:
                    break
                parca = parca.strip()
                if ":" not in parca:
                    continue
                lot_adi, mik_str = parca.rsplit(":", 1)
                try:
                    orijinal_cikan = Decimal(str(mik_str).strip())
                except Exception:
                    continue
                if orijinal_cikan <= 0:
                    continue
                eklenecek = min(kalan, orijinal_cikan)
                lot = session.scalar(
                    select(StokLotu).where(
                        StokLotu.stok_id == stok.id,
                        StokLotu.depo_id == depo.id,
                        StokLotu.lot_no == lot_adi.strip(),
                    )
                )
                if not lot or (getattr(lot, "sahip_turu", None) or "BIZE").upper() == "TEDARIKCI":
                    continue
                lot.kalan_miktar += eklenecek
                session.add(StokHareketi(
                    tarih=tarih, hareket_turu="İADE GİRİŞ", belge_no=belge_no,
                    stok_id=stok.id, depo_id=depo.id, lot_id=lot.id,
                    miktar=eklenecek, birim_maliyet=lot.birim_maliyet,
                ))
                kullanilan.append(f"{lot.lot_no}:{eklenecek}")
                kalan -= eklenecek

        # 2) Kalanı FIFO maliyetli yeni iade lotuna yaz
        if kalan > 0:
            temel = (lot_no or "").strip() or f"IADE-{tarih:%Y%m%d}"
            lot_adi, sira = temel, 1
            while session.scalar(
                select(StokLotu).where(
                    StokLotu.stok_id == stok.id, StokLotu.depo_id == depo.id, StokLotu.lot_no == lot_adi
                )
            ):
                sira += 1
                lot_adi = f"{temel}-{sira}"
            lot = StokLotu(
                stok_id=stok.id, depo_id=depo.id, lot_no=lot_adi, tedarikci="SATIŞ İADESİ",
                giris_tarihi=tarih, kalan_miktar=kalan, birim_maliyet=maliyet,
            )
            session.add(lot)
            session.flush()
            session.add(StokHareketi(
                tarih=tarih, hareket_turu="İADE GİRİŞ", belge_no=belge_no,
                stok_id=stok.id, depo_id=depo.id, lot_id=lot.id, miktar=kalan, birim_maliyet=maliyet,
            ))
            kullanilan.append(f"{lot_adi}:{kalan}")
            for t, pay in diger_depo:
                sls.iade_yaz(session, belge_no, t, lot.id, pay)

        giris_metni = ", ".join(kullanilan)
        if plan is not None and len(giris_metni) > 100:
            giris_metni = f"{sls.COKLU} ({len(kullanilan)} lot)"
        return {"lot_girisi": giris_metni, "fifo_birim_maliyeti": maliyet}

    @staticmethod
    def _iade_girislerini_geri_al(session, belge_no):
        from database import satis_lot_service as sls

        sls.iade_geri_al(session, belge_no)
        hareketler = session.scalars(
            select(StokHareketi).where(
                StokHareketi.belge_no == belge_no, StokHareketi.hareket_turu == "İADE GİRİŞ"
            )
        ).all()
        for hareket in hareketler:
            if hareket.lot_id:
                lot = session.get(StokLotu, hareket.lot_id)
                if lot:
                    lot.kalan_miktar = max(Decimal("0"), lot.kalan_miktar - hareket.miktar)
                    # Bu iade için açılmış yeni lot boşaldıysa sil
                    if ((lot.tedarikci or "") == "SATIŞ İADESİ" and lot.kalan_miktar <= 0
                            and sls.lot_silinebilir(session, lot.id)):
                        session.delete(lot)
            session.delete(hareket)

    @staticmethod
    def kaydet(veriler, satir_verileri, iade_id=None):
        yazma_zorunlu("satis_duzenleme", "yeni_kayit")
        tarih = veriler["iade_tarihi"]
        if tarih > date.today():
            raise ValueError("İade tarihi gelecek bir tarih olamaz.")
        if not satir_verileri:
            raise ValueError("En az bir iade satırı ekleyin.")
        from database import satis_iade_odeme_service as odeme_servisi

        with get_session() as session:
            iade_odemeleri = []
            if iade_id:
                iade = session.get(SatisIadeFaturasi, iade_id)
                if not iade:
                    raise ValueError("İade faturası bulunamadı.")
                if iade.durum == "İPTAL":
                    raise ValueError("İptal edilmiş iade düzenlenemez.")
                from database.fatura_cari_tasima_service import kayit_oncesi

                tasima_verileri = veriler
                if odeme_servisi.odemeler_oturum(session, iade.id):
                    tasima_verileri = {
                        **veriler, "iade_odeme_tutari": iade.iade_odeme_tutari,
                        "iade_odeme_sekli": iade.iade_odeme_sekli,
                        "iade_odeme_hesabi": iade.iade_odeme_hesabi,
                    }
                from database import fatura_duzeltme_service as fds

                # Fark düzeltmesi cari taşımasını da sürüm denetiminden sonra aynı işlemde yapar.
                fark_yolu = fds.iade_uygun(iade, tasima_verileri)
                if not fark_yolu and kayit_oncesi(session, "satis_iade", iade, tasima_verileri, satir_verileri):
                    tasinan_id = int(iade.id)
                    session.commit()
                    return SatisIadeFaturasiService.getir(tasinan_id)
                if fark_yolu:
                    fds._belge_kilitle(session, SatisIadeFaturasi, iade.id)
                    detay = fds.satis_iade_duzelt(session, iade, tasima_verileri, satir_verileri)
                    ino = iade.iade_no
                    session.commit()
                    fds._dis_denetim(fds.SATIS_IADE, int(iade_id), ino, detay)
                    return fds._sonuc(SatisIadeFaturasiService.getir(int(iade_id)), detay)
                iade_odemeleri = odeme_servisi.duzenleme_oncesi(session, iade, veriler, satir_verileri)
                if iade_odemeleri:
                    # Kaydedilmiş para iadeleri ekrandaki eski değerle ezilmez
                    veriler = {**veriler, "iade_odeme_tutari": iade.iade_odeme_tutari,
                               "iade_odeme_sekli": iade.iade_odeme_sekli,
                               "iade_odeme_hesabi": iade.iade_odeme_hesabi}
                SatisIadeFaturasiService._iade_girislerini_geri_al(session, iade.iade_no)
                session.execute(delete(FinansHareketi).where(FinansHareketi.belge_no == iade.iade_no))
                eski_alacak = sum(
                    (
                        Decimal(str(i.alacak or 0))
                        for i in session.scalars(
                            select(CariIslem).where(CariIslem.belge_no == iade.iade_no)
                        ).all()
                    ),
                    Decimal("0"),
                )
                if eski_alacak > 0:
                    # Önce eski iadenin kapattığı açık kalemler geri açılır (çift mahsup olmasın)
                    CariService._aciklara_geri_al(session, iade.cari_id, eski_alacak, iade.iade_no)
                session.execute(delete(CariIslem).where(CariIslem.belge_no == iade.iade_no))
                from database.acik_kalem_service import AcikKalemService

                AcikKalemService.belge_kalemlerini_sil(session, iade.iade_no, iade.cari_id,
                                                      neden=f"İade düzeltme {iade.iade_no}")
                iade.satirlar.clear()
            else:
                ozel_no = (veriler.get("iade_no") or "").strip()
                iade = SatisIadeFaturasi(
                    iade_no=ozel_no or SatisIadeFaturasiService.iade_no()
                )
                session.add(iade)

            iade.iade_tarihi = tarih
            iade.cari_id = int(veriler["cari_id"])
            from database.sube_service import SubeService

            iade.sube_id = SubeService.transaction_subesi(session, veriler.get("sube_id"))
            iade.kaynak_fatura_id = veriler.get("kaynak_fatura_id")
            iade.depo = veriler.get("depo") or "ANA DEPO"
            iade.aciklama = veriler.get("aciklama")
            # İşlem saati: açıkça verilirse güncellenir; güncellemede mevcut korunur
            from database.islem_saati import belgeye_saat_yaz

            belgeye_saat_yaz(session, iade, tarih=tarih, veriler=veriler, bicim="%H:%M:%S")
            iade.iade_odeme_tutari = decimal(veriler.get("iade_odeme_tutari", 0), "İade ödeme", Decimal("0"))
            iade.iade_odeme_sekli = veriler.get("iade_odeme_sekli")
            iade.iade_odeme_hesabi = veriler.get("iade_odeme_hesabi")
            pb = (veriler.get("para_birimi") or "TRY").upper()
            kur = decimal(veriler.get("kur", 1), "Kur", Decimal("0.000001"))
            iade.para_birimi = pb
            iade.kur = kur
            iade.kur_tarihi = veriler.get("kur_tarihi")
            iade.kur_turu = veriler.get("kur_turu") or "forex_selling"
            iade.kur_kaynagi = veriler.get("kur_kaynagi") or "TCMB"
            iade.kur_sabitlendi = bool(veriler.get("kur_sabitlendi", pb != "TRY"))
            iade.borc_esasi = veriler.get("borc_esasi") or "TL_SABIT"
            doviz_ara = Decimal("0")

            for veri in satir_verileri:
                miktar = decimal(veri["miktar"], "Miktar", Decimal("0.0001"))
                birim_fiyat_doviz = decimal(
                    veri.get("birim_fiyat_doviz", veri.get("birim_fiyat", 0)),
                    "Birim fiyat",
                    Decimal("0"),
                )
                if pb != "TRY" and veri.get("tl_esas") and kur > 0:
                    # Ekran TL birim fiyatla hesaplar; döviz fiyatı bilgi amaçlı TL'den türetilir
                    birim_fiyat = decimal(veri["birim_fiyat"], "Birim fiyat", Decimal("0"))
                    birim_fiyat_doviz = (birim_fiyat / kur).quantize(Decimal("0.0001"))
                    doviz_ara += miktar * birim_fiyat_doviz
                elif pb != "TRY" and birim_fiyat_doviz > 0:
                    from database.doviz_service import DovizService

                    birim_fiyat = DovizService.dovizden_tle(birim_fiyat_doviz, kur, Decimal("0.0001"))
                    doviz_ara += miktar * birim_fiyat_doviz
                else:
                    birim_fiyat = decimal(veri["birim_fiyat"], "Birim fiyat", Decimal("0"))
                    birim_fiyat_doviz = Decimal("0")
                onceki = veri.get("onceki_alis_fiyati")
                if veri.get("kaynak_fatura_satiri_id"):
                    kaynak_kontrol = session.get(SatisFaturasiSatiri, int(veri["kaynak_fatura_satiri_id"]))
                    kf = kaynak_kontrol.fatura if kaynak_kontrol is not None else None
                    if (
                        kf is None
                        or int(kf.cari_id) != int(iade.cari_id)
                        or not kf.onaylandi
                        or (kf.durum or "") == "İPTAL"
                    ):
                        raise ValueError(
                            f"{veri.get('urun_kodu')}: kaynak satış satırı bu müşterinin onaylı bir satışı değil."
                        )
                fifo_maliyet, kaynak_satiri = SatisIadeFaturasiService._fifo_maliyet_coz(
                    session, veri, iade.depo
                )
                from sqlalchemy.orm import selectinload as _sil

                from database.stok_service import StokService

                kart = session.scalar(
                    select(StokKarti)
                    .where(StokKarti.stok_kodu == veri["urun_kodu"].strip())
                    .options(_sil(StokKarti.birimler))
                )
                iade_birim = veri.get("birim") or (kart.birim if kart is not None else None) or "Adet"
                kaynak_carpan = (
                    SatisIadeFaturasiService._kayitli_carpan(kaynak_satiri)
                    if kaynak_satiri is not None
                    and birim_anahtari(kaynak_satiri.birim or "Adet") == birim_anahtari(iade_birim)
                    else None
                )
                if kaynak_carpan is not None:
                    from database import satis_lot_service as sls

                    kaynak_carpan = sls.kayitli_carpan(
                        sls.tahsisler(session, kaynak_satiri.fatura_id).get(int(kaynak_satiri.id))
                    ) or kaynak_carpan
                    carpan = kaynak_carpan
                elif kart is not None:
                    carpan = StokService.birim_carpani_kesin(kart, iade_birim)
                else:
                    carpan = Decimal("1")
                stok_sonuc = SatisIadeFaturasiService._iade_girisi(
                    session, iade.iade_no, tarih, veri["urun_kodu"].strip(), iade.depo,
                    (miktar * carpan).quantize(Decimal("0.0001")), fifo_maliyet,
                    veri.get("lot_no") or "", kaynak_satiri,
                )
                iade.satirlar.append(SatisIadeFaturasiSatiri(
                    kaynak_fatura_satiri_id=veri.get("kaynak_fatura_satiri_id") or (
                        kaynak_satiri.id if kaynak_satiri else None
                    ),
                    urun_kodu=veri["urun_kodu"].strip(),
                    urun_adi=veri["urun_adi"].strip(),
                    miktar=miktar,
                    birim=veri.get("birim") or "Adet",
                    birim_fiyat=birim_fiyat,
                    iskonto_orani=decimal(veri.get("iskonto_orani", 0), "İskonto", Decimal("0")),
                    kdv_orani=decimal(veri.get("kdv_orani", 20), "KDV", Decimal("0")),
                    fiyat_kdv_dahil=bool(veri.get("fiyat_kdv_dahil")),
                    onceki_alis_fiyati=decimal(onceki, "Önceki alış", Decimal("0")) if onceki not in (None, "") else None,
                    onceki_fatura_no=veri.get("onceki_fatura_no") or None,
                    fifo_birim_maliyeti=stok_sonuc["fifo_birim_maliyeti"],
                    birim_carpani=carpan,
                    lot_no=stok_sonuc["lot_girisi"],
                    birim_fiyat_doviz=birim_fiyat_doviz,
                    kaynak_yok_onay=bool(veri.get("kaynak_yok_onay")) or None,
                    kaynak_yok_gerekce=(veri.get("kaynak_yok_gerekce") or None),
                    kaynak_yok_kullanici=(veri.get("kaynak_yok_kullanici") or None),
                    kaynak_yok_tarih=veri.get("kaynak_yok_tarih"),
                ))

            iade.doviz_ara_toplam = doviz_ara.quantize(Decimal("0.01")) if pb != "TRY" else Decimal("0")
            # tl_* PG'de NOT NULL; INSERT öncesi satır toplamlarından yazılmalı (KDV %0 → matrah yine tutar)
            toplam_dict = SatisIadeFaturasiService.toplam(iade.satirlar)
            iade.tl_matrah = (toplam_dict["ara_toplam"] - toplam_dict["iskonto"]).quantize(Decimal("0.01"))
            iade.tl_kdv = toplam_dict["kdv"].quantize(Decimal("0.01"))
            iade.tl_genel_toplam = toplam_dict["genel_toplam"].quantize(Decimal("0.01"))
            if veriler.get("adres_no") is not None:
                iade.adres_no = int(veriler["adres_no"]) if veriler.get("adres_no") not in ("", None) else None
            if "adres_tipi" in veriler:
                iade.adres_tipi = (veriler.get("adres_tipi") or None)
            if "adres_metni" in veriler:
                iade.adres_metni = (veriler.get("adres_metni") or None)
            try:
                session.flush()
                from database.fon_service import FonService

                # Fon iadesi cari alacaktan önce: iade edilen ek fon bedeli (kaynak oranıyla) toplama girer
                FonService.iade_kaydedildi(session, iade)
                session.flush()
            except IntegrityError as hata:
                _LOG.exception("satis_iade kaydet IntegrityError iade_no=%s", getattr(iade, "iade_no", None))
                raise ValueError(
                    "İade faturası kaydedilemedi. Belge numarası çakışıyor olabilir veya "
                    "zorunlu tutar alanları yazılamadı. Ekrandaki bilgiler korunur; tekrar deneyin."
                ) from hata
            ek_iade = SatisIadeFaturasiService.ek_fon_bedeli_toplami(iade)
            toplam = SatisIadeFaturasiService.toplam(iade.satirlar)["genel_toplam"] + ek_iade
            if iade.iade_odeme_tutari > toplam:
                raise ValueError("İade ödeme tutarı iade toplamından büyük olamaz.")
            iade.durum = "KAPALI" if iade.iade_odeme_tutari >= toplam else "AÇIK"
            doviz_alacak = iade.doviz_ara_toplam if pb != "TRY" else Decimal("0")
            if pb != "TRY" and ek_iade > 0 and kur > 0:
                doviz_alacak += (ek_iade / kur).quantize(Decimal("0.01"))

            # Cari: iade müşteri borcunu azaltır (alacak + açık bakiyeden düşüş)
            session.add(CariIslem(
                cari_id=iade.cari_id, tarih=tarih, islem_turu="Satış İadesi",
                belge_no=iade.iade_no, aciklama=iade.aciklama or "Satış iade faturası",
                borc=Decimal("0"), alacak=toplam, hesap_adi=iade.iade_odeme_hesabi,
                para_birimi=pb,
                doviz_alacak=doviz_alacak,
                kur=kur if pb != "TRY" else Decimal("1"),
                borc_esasi=iade.borc_esasi or "TL_SABIT",
            ))
            # Mahsup: ikinci cari/stok doğurmaz; açık kalem kapatma kaydı yazar.
            # Kaynak satış faturası varsa önce ona, kalan FIFO (alış iade KAYNAK ile aynı mantık).
            dagitim, fazla = SatisIadeFaturasiService._iade_kapatma_dagitim(
                session, iade, toplam
            )
            CariService._alacak_uygula(
                session,
                iade.cari_id,
                toplam,
                iade.iade_no,
                tarih,
                kaynak_tur="IADE",
                dagitim=dagitim,
                fazla=fazla,
            )
            odeme_servisi.duzenleme_sonrasi(session, iade, iade_odemeleri)
            # Ayrı belgesi olan para iadeleri yeniden yazılmaz; yalnız bağsız (tek satırlı) kısım yazılır
            tek_satirli = iade.iade_odeme_tutari - sum(
                (Decimal(str(o.tutar)) for o in iade_odemeleri), Decimal("0"))
            if tek_satirli > 0:
                FinansService.hareket_ekle(
                    session, iade.iade_no, tarih, tek_satirli,
                    "SATIŞ İADE ÖDEMESİ", iade.iade_odeme_hesabi, iade.iade_odeme_sekli,
                )
            session.flush()
            iid = int(iade.id)
            from database.muhasebe_entegrasyon import muhasebe_hook

            muhasebe_hook("satis_iade_fisi", iid, yeniden=True, session=session)
        return SatisIadeFaturasiService.getir(iid)

    @staticmethod
    def iptal_et(iade_id: int) -> None:
        yazma_zorunlu("satis_duzenleme", "iptal")
        with get_session() as session:
            iade = session.scalar(
                select(SatisIadeFaturasi)
                .options(selectinload(SatisIadeFaturasi.satirlar))
                .where(SatisIadeFaturasi.id == iade_id)
            )
            if not iade:
                raise ValueError("İade faturası bulunamadı.")
            if iade.durum == "İPTAL":
                return
            toplam = (SatisIadeFaturasiService.toplam(iade.satirlar)["genel_toplam"]
                      + SatisIadeFaturasiService.ek_fon_bedeli_toplami(iade))
            from database.satis_iade_odeme_service import iade_iptalinde_kaldir

            iade_iptalinde_kaldir(session, iade, f"İade iptal {iade.iade_no}")
            CariService._aciklara_geri_al(session, iade.cari_id, toplam, iade.iade_no)
            SatisIadeFaturasiService._iade_girislerini_geri_al(session, iade.iade_no)
            session.execute(delete(FinansHareketi).where(FinansHareketi.belge_no == iade.iade_no))
            session.execute(delete(CariIslem).where(CariIslem.belge_no == iade.iade_no))
            from database.acik_kalem_service import AcikKalemService

            AcikKalemService.belge_kalemlerini_sil(session, iade.iade_no, iade.cari_id,
                                                  neden=f"İade iptal {iade.iade_no}")
            iade.durum = "İPTAL"
            from database.fon_service import FonService

            FonService.iade_iptal_edildi(session, iade, "Satış iade iptal")
            from database.muhasebe_entegrasyon import muhasebe_hook

            muhasebe_hook("iptal_kaynak", "satis_iade", int(iade_id), "Satış iade iptal", session=session)

        from database.deleted_record_service import ENTITY_SATIS_IADE, safe_log_cancel

        safe_log_cancel(ENTITY_SATIS_IADE, iade_id, note="Satış iade faturası iptal")

    @staticmethod
    def _iade_kapatma_dagitim(session, iade, toplam) -> tuple[list[tuple[int, Decimal]] | None, str]:
        """Kaynak satış faturası açık borçlarına öncelik; kalan FIFO.

        Dönüş: (dagitim veya None, fazla modu). Yeni cari hareket üretmez.
        """
        from database.acik_kalem_service import AcikKalemService
        from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri

        kaynak_nolari: set[str] = set()
        if getattr(iade, "kaynak_fatura_id", None):
            kf = session.get(SatisFaturasi, int(iade.kaynak_fatura_id))
            if kf is not None and (kf.fatura_no or "").strip():
                kaynak_nolari.add(kf.fatura_no.strip())
        for satir in getattr(iade, "satirlar", None) or []:
            kid = getattr(satir, "kaynak_fatura_satiri_id", None)
            if not kid:
                continue
            ks = session.get(SatisFaturasiSatiri, int(kid))
            if ks is None:
                continue
            fat = getattr(ks, "fatura", None)
            if fat is None and getattr(ks, "fatura_id", None):
                fat = session.get(SatisFaturasi, int(ks.fatura_id))
            if fat is not None and (fat.fatura_no or "").strip():
                kaynak_nolari.add(fat.fatura_no.strip())
        # Kaynak satış yoksa otomatik FIFO ile toplu kapatma yok — alacak avansta kalır;
        # kullanıcı «Fatura ile Kapat» ile seçerek mahsup eder (ortak perakende cariler dahil).
        if not kaynak_nolari:
            return None, "AVANS"

        kalan = Decimal(str(toplam))
        dagitim: list[tuple[int, Decimal]] = []
        hareketler = session.scalars(
            select(SatisHareketi)
            .where(
                SatisHareketi.cari_id == int(iade.cari_id),
                SatisHareketi.belge_no.in_(sorted(kaynak_nolari)),
                SatisHareketi.satis_tutari > 0,
            )
            .order_by(SatisHareketi.satis_tarihi, SatisHareketi.id)
        ).all()
        for h in hareketler:
            if kalan <= 0:
                break
            acik = AcikKalemService._guncel_kalan(session, h)
            if acik <= 0:
                continue
            pay = min(acik, kalan)
            dagitim.append((int(h.id), pay))
            kalan -= pay
        # Kaynak satıra öncelik; kalan kullanıcı mahsupu için avansta (otomatik FIFO yok)
        return (dagitim or None), "AVANS"

    @staticmethod
    def ek_fon_bedeli_toplami(iade) -> Decimal:
        """İade edilen ek fon bedeli + KDV'si (cari alacağa ve ödeme üst sınırına dahil)."""
        return (Decimal(str(getattr(iade, "fon_ek_bedel_tutari", 0) or 0))
                + Decimal(str(getattr(iade, "fon_ek_bedel_kdv", 0) or 0)))

    @staticmethod
    def toplam(satirlar) -> dict[str, Decimal]:
        return SatisFaturasiService.toplam(
            [
                {
                    "miktar": getattr(s, "miktar", s.get("miktar") if isinstance(s, dict) else 0),
                    "birim_fiyat": getattr(s, "birim_fiyat", s.get("birim_fiyat") if isinstance(s, dict) else 0),
                    "iskonto_orani": getattr(s, "iskonto_orani", s.get("iskonto_orani", 0) if isinstance(s, dict) else 0),
                    "kdv_orani": getattr(s, "kdv_orani", s.get("kdv_orani", 20) if isinstance(s, dict) else 20),
                    "fiyat_kdv_dahil": getattr(
                        s, "fiyat_kdv_dahil", s.get("fiyat_kdv_dahil", False) if isinstance(s, dict) else False
                    ),
                }
                for s in satirlar
            ]
        )
