"""Banka döviz alt hesap işlemleri: aynı PB virman TL taşıma, alım/satım, değerleme.

FinansHesabi.para_birimi + FinansHareketi.tl_karsiligi altyapısını kullanır.
Kart bakiyelerinde karışık PB toplanmaz; TL defter değeri ayrı tutulur.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.database import get_session
from database.finans_service import FinansService, _decimal, yazma_zorunlu
from database.models.finans import FinansHareketi, FinansHesabi

KURUS = Decimal("0.01")
KUR_HASSASIYET = Decimal("0.000001")


def _q(tutar) -> Decimal:
    return Decimal(str(tutar or 0)).quantize(KURUS, rounding=ROUND_HALF_UP)


def _qk(kur) -> Decimal:
    return Decimal(str(kur)).quantize(KUR_HASSASIYET, rounding=ROUND_HALF_UP)


class BankaDovizService:
    """Banka alt hesaplarında döviz / TL defter tutarlılığı."""

    @staticmethod
    def tasinan_tl_maliyet(hesap, doviz_tutar: Decimal) -> tuple[Decimal, Decimal]:
        """Çıkış miktarı için orantılı TL defter maliyeti ve birim kur.

        Dönüş: (tl_maliyet, birim_kur). Bakiye sıfırsa ValueError.
        """
        bak = FinansService.bakiye(hesap)
        if bak == 0:
            raise ValueError("Hesap bakiyesi sıfır; TL maliyet hesaplanamaz.")
        miktar = _q(doviz_tutar)
        if miktar <= 0:
            raise ValueError("Tutar pozitif olmalıdır.")
        if abs(miktar) - abs(bak) > Decimal("0.005"):
            # KMH eksi bakiyeden çıkış (borç artışı) için ayrı yol; mevduatta yetersizlik
            pass
        tl_toplam = FinansService.tl_kayit_bakiyesi(hesap)
        # Oran: çıkış / mevcut bakiye (işaret aynı yönde)
        if bak > 0:
            if miktar > bak + Decimal("0.005"):
                raise ValueError(
                    f"Yetersiz bakiye. Bakiye {bak}, istenen {miktar}."
                )
            oran = miktar / bak
        else:
            # Borç bakiyesi (−): çıkış borç artırır; maliyet negatif TL büyütür
            oran = miktar / abs(bak) if bak != 0 else Decimal("0")
        tl = _q(tl_toplam * oran) if bak > 0 else _q(abs(tl_toplam) * oran)
        if miktar == 0:
            raise ValueError("Tutar sıfır olamaz.")
        birim = _qk(tl / miktar) if miktar else _qk(0)
        return tl, birim

    @staticmethod
    def doviz_alim_satim(
        *,
        kaynak_hesap_id,
        hedef_hesap_id,
        tarih,
        kaynak_tutar,
        hedef_tutar,
        gerceklesen_kur=None,
        aciklama=None,
        belge_no=None,
        masraf_tutar=None,
        masraf_hesap_id=None,
    ) -> dict:
        """Farklı PB hesapları arasında döviz alım/satım veya çapraz dönüşüm.

        Kaynak çıkış + hedef giriş + isteğe bağlı masraf + kur farkı (kaynak TL maliyet
        ↔ hedef TL / gerçekleşen) tek belge altında. Aynı PB için banka_hesaplari_arasi_virman kullanın.
        """
        yazma_zorunlu("finans_duzenleme")
        kaynak_tutar = _decimal(kaynak_tutar, "Çıkan tutar", Decimal("0.01"))
        hedef_tutar = _decimal(hedef_tutar, "Giren tutar", Decimal("0.01"))
        masraf = _decimal(masraf_tutar or 0, "Masraf", Decimal("0"))
        if masraf < 0:
            raise ValueError("Masraf tutarı negatif olamaz.")
        if int(kaynak_hesap_id) == int(hedef_hesap_id):
            raise ValueError("Kaynak ve hedef hesap aynı olamaz.")
        if isinstance(tarih, str):
            raise ValueError("Tarih date olmalıdır.")
        if tarih > date.today():
            raise ValueError("İşlem tarihi gelecek olamaz.")

        with get_session() as session:
            if belge_no:
                mevcut = session.scalars(
                    select(FinansHareketi).where(FinansHareketi.belge_no == belge_no)
                ).first()
                if not mevcut:
                    raise ValueError("Güncellenecek fiş bulunamadı.")
                FinansService._finans_hareketlerini_sil(session, belge_no)
                session.flush()

            kaynak = session.scalar(
                select(FinansHesabi)
                .where(FinansHesabi.id == int(kaynak_hesap_id))
                .options(
                    selectinload(FinansHesabi.hareketler),
                    selectinload(FinansHesabi.banka_karti),
                )
            )
            hedef = session.scalar(
                select(FinansHesabi)
                .where(FinansHesabi.id == int(hedef_hesap_id))
                .options(selectinload(FinansHesabi.hareketler))
            )
            if not kaynak or not kaynak.aktif:
                raise ValueError("Kaynak hesap bulunamadı veya pasif.")
            if not hedef or not hedef.aktif:
                raise ValueError("Hedef hesap bulunamadı veya pasif.")
            if not FinansService._virman_hesap_uygun_mu(kaynak):
                raise ValueError("Kaynak yalnız mevduat / KMH olabilir.")
            if not FinansService._virman_hesap_uygun_mu(hedef):
                raise ValueError("Hedef yalnız mevduat / KMH olabilir.")

            k_pb = FinansService.hesap_pb(kaynak)
            h_pb = FinansService.hesap_pb(hedef)
            if k_pb == h_pb:
                raise ValueError(
                    "Aynı para birimli transfer için Banka Transfer / Virman kullanın."
                )

            FinansService.cikis_kontrol(
                kaynak, kaynak_tutar, kart=kaynak.banka_karti, hesap_etiket="Kaynak hesap"
            )

            # Kaynak TL defter maliyeti (çıkış)
            if k_pb == "TRY":
                kaynak_tl = _q(kaynak_tutar)
                kaynak_kur = Decimal("1")
            else:
                kaynak_tl, kaynak_kur = BankaDovizService.tasinan_tl_maliyet(
                    kaynak, kaynak_tutar
                )

            # Hedef TL (gerçekleşen)
            if h_pb == "TRY":
                hedef_tl = _q(hedef_tutar)
                hedef_kur = Decimal("1")
            elif gerceklesen_kur is not None and str(gerceklesen_kur).strip() != "":
                hedef_kur = _qk(_decimal(gerceklesen_kur, "Gerçekleşen kur"))
                if hedef_kur <= 0:
                    raise ValueError("Kur sıfır veya negatif olamaz.")
                hedef_tl = _q(hedef_tutar * hedef_kur)
            else:
                hedef_kur, _kt = FinansService._kayit_kuru_coz(h_pb, tarih)
                hedef_tl = _q(hedef_tutar * hedef_kur)

            # Kur farkı (rapor/P&L): hedef TL − kaynak TL defter. Banka bacaklarına
            # ikinci kez yazılmaz; net nakit TL etkisi zaten iki bacaktan doğar.
            kur_farki = _q(hedef_tl - kaynak_tl)

            belgeno = belge_no or FinansService._finans_belge_no(session, "BDX")
            acik = aciklama or (
                f"DÖVİZ DÖNÜŞÜM: {kaynak.hesap_adi} ({kaynak_tutar} {k_pb}) → "
                f"{hedef.hesap_adi} ({hedef_tutar} {h_pb})"
            )

            session.add(
                FinansHareketi(
                    hesap_id=kaynak.id,
                    tarih=tarih,
                    hareket_turu="BANKA DÖVİZ ÇIKIŞ",
                    belge_no=belgeno,
                    tutar=kaynak_tutar,
                    para_birimi=k_pb,
                    kur=kaynak_kur,
                    kur_tarihi=tarih,
                    tl_karsiligi=kaynak_tl,
                    aciklama=acik,
                )
            )
            session.add(
                FinansHareketi(
                    hesap_id=hedef.id,
                    tarih=tarih,
                    hareket_turu="BANKA DÖVİZ GİRİŞ",
                    belge_no=belgeno,
                    tutar=hedef_tutar,
                    para_birimi=h_pb,
                    kur=hedef_kur,
                    kur_tarihi=tarih,
                    tl_karsiligi=hedef_tl,
                    aciklama=acik,
                )
            )

            if masraf > 0:
                mid = int(masraf_hesap_id) if masraf_hesap_id else int(kaynak.id)
                masraf_hesap = kaynak if mid == int(kaynak.id) else session.scalar(
                    select(FinansHesabi)
                    .where(FinansHesabi.id == mid)
                    .options(selectinload(FinansHesabi.hareketler))
                )
                if not masraf_hesap or not masraf_hesap.aktif:
                    raise ValueError("Masraf hesabı bulunamadı veya pasif.")
                m_pb = FinansService.hesap_pb(masraf_hesap)
                if m_pb != "TRY":
                    m_kur, _ = FinansService._kayit_kuru_coz(m_pb, tarih)
                    m_tl = _q(masraf * m_kur)
                else:
                    m_kur, m_tl = Decimal("1"), _q(masraf)
                session.add(
                    FinansHareketi(
                        hesap_id=masraf_hesap.id,
                        tarih=tarih,
                        hareket_turu="BANKA DÖVİZ MASRAF",
                        belge_no=belgeno,
                        tutar=masraf,
                        para_birimi=m_pb,
                        kur=m_kur,
                        kur_tarihi=tarih,
                        tl_karsiligi=m_tl,
                        aciklama=f"MASRAF | {acik}",
                    )
                )

            session.flush()
            FinansService._muhasebe_evrak(
                session, "kasa_banka_virman", belgeno, "kasa_banka_virman_fisi", bool(belge_no)
            )
            return {
                "belge_no": belgeno,
                "kaynak_tl": kaynak_tl,
                "hedef_tl": hedef_tl,
                "kur_farki": kur_farki,
                "kaynak_pb": k_pb,
                "hedef_pb": h_pb,
            }

    @staticmethod
    def degerleme_onizleme(
        *,
        hesap_id,
        rapor_tarihi: date,
        kur=None,
        kur_turu: str = "forex_selling",
    ) -> dict:
        """Değerleme önizlemesi — fiş üretmez."""
        hesap = FinansService.hesap_getir(hesap_id)
        if not hesap:
            raise ValueError("Hesap bulunamadı.")
        pb = FinansService.hesap_pb(hesap)
        doviz_bak = FinansService.bakiye(hesap)
        tl_defter = FinansService.tl_kayit_bakiyesi(hesap)
        if pb == "TRY":
            return {
                "hesap_id": int(hesap.id),
                "hesap_adi": hesap.hesap_adi,
                "para_birimi": pb,
                "doviz_bakiye": doviz_bak,
                "tl_defter": tl_defter,
                "kur": Decimal("1"),
                "kur_tarihi": rapor_tarihi,
                "hedef_tl": tl_defter,
                "fark": Decimal("0"),
                "eksik_kur": False,
            }
        eksik = False
        kur_tarihi = rapor_tarihi
        if kur is not None and str(kur).strip() != "":
            k = _qk(_decimal(kur, "Kur"))
            if k <= 0:
                raise ValueError("Kur sıfır veya negatif olamaz.")
        else:
            try:
                from database.doviz_service import DovizService

                k = _qk(DovizService.kur_degeri(rapor_tarihi, pb, kur_turu=kur_turu))
                kur_tarihi = DovizService.en_yakin_kur_tarihi(pb, rapor_tarihi) or rapor_tarihi
            except ValueError:
                eksik = True
                k = None
        if eksik or k is None:
            return {
                "hesap_id": int(hesap.id),
                "hesap_adi": hesap.hesap_adi,
                "para_birimi": pb,
                "doviz_bakiye": doviz_bak,
                "tl_defter": tl_defter,
                "kur": None,
                "kur_tarihi": None,
                "hedef_tl": None,
                "fark": None,
                "eksik_kur": True,
            }
        hedef_tl = _q(doviz_bak * k)
        fark = _q(hedef_tl - tl_defter)
        return {
            "hesap_id": int(hesap.id),
            "hesap_adi": hesap.hesap_adi,
            "para_birimi": pb,
            "doviz_bakiye": doviz_bak,
            "tl_defter": tl_defter,
            "kur": k,
            "kur_tarihi": kur_tarihi,
            "hedef_tl": hedef_tl,
            "fark": fark,
            "eksik_kur": False,
        }

    @staticmethod
    def degerleme_kesinlestir(
        *,
        hesap_id,
        rapor_tarihi: date,
        kur=None,
        kur_turu: str = "forex_selling",
        aciklama=None,
    ) -> dict:
        """TL defter değerini rapor kuruna çeker; döviz miktarı değişmez.

        Aynı hesap+tarih için mevcut değerleme varsa fark yeniden hesaplanır
        (önceki hedef ile yeni hedef arasındaki ek fark yazılır).
        """
        yazma_zorunlu("finans_duzenleme")
        oniz = BankaDovizService.degerleme_onizleme(
            hesap_id=hesap_id,
            rapor_tarihi=rapor_tarihi,
            kur=kur,
            kur_turu=kur_turu,
        )
        if oniz.get("eksik_kur"):
            raise ValueError(
                f"Kur bulunamadı ({oniz['para_birimi']}, {rapor_tarihi}). "
                "Manuel kur girin veya TCMB kurlarını güncelleyin."
            )
        fark = _q(oniz["fark"] or 0)
        if abs(fark) <= Decimal("0.005"):
            return {**oniz, "belge_no": None, "kesin": False, "mesaj": "Fark yok; kayıt yapılmadı."}

        with get_session() as session:
            hesap = session.scalar(
                select(FinansHesabi).where(FinansHesabi.id == int(hesap_id))
            )
            if not hesap:
                raise ValueError("Hesap bulunamadı.")
            pb = FinansService.hesap_pb(hesap)
            belgeno = FinansService._finans_belge_no(session, "BDG")
            acik = aciklama or (
                f"DEĞERLEME {rapor_tarihi.strftime('%d.%m.%Y')} "
                f"kur={oniz['kur']} {pb}→TRY fark={fark}"
            )
            # Pozitif fark (varlık): defter artışı = kur farkı geliri (+)
            # Negatif fark: defter azalışı = kur farkı gideri (çıkış işareti)
            if fark > 0:
                tur = "BANKA DEĞERLEME GİRİŞ"
                tl_satir = fark
            else:
                tur = "BANKA DEĞERLEME ÇIKIŞ"
                tl_satir = abs(fark)
            session.add(
                FinansHareketi(
                    hesap_id=hesap.id,
                    tarih=rapor_tarihi,
                    hareket_turu=tur,
                    belge_no=belgeno,
                    tutar=Decimal("0"),
                    para_birimi=pb,
                    kur=oniz["kur"],
                    kur_tarihi=oniz["kur_tarihi"] or rapor_tarihi,
                    tl_karsiligi=tl_satir,
                    aciklama=acik,
                )
            )
            session.flush()
        # Tekrar okuma
        son = BankaDovizService.degerleme_onizleme(
            hesap_id=hesap_id, rapor_tarihi=rapor_tarihi, kur=oniz["kur"]
        )
        return {**son, "belge_no": belgeno, "kesin": True, "onceki_fark": fark}
