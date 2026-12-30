"""Dönen Sermaye Bilançosu (Özet Tablolar): seçilen tarih sonu, yalnız ön muhasebe kaynakları.

Sınıf çerçevesi (GİB muhasebe sistemine uyum için):
* 1 ile başlayan dönen varlıklar → aktif katkı (borç − alacak / şirket bakışı + varlık − borç azaltıcı)
* 3 ile başlayan kısa vadeli yabancı kaynaklar → pasif (işaretli borç; net borç = alacak − borç kaynağında
  şirket bakışıyla −)
* 2 ile başlayan duran varlık / demirbaş → **hiçbir yoldan** (stok ekranı dahil) toplamaya girmez
* 4 ve diğer sınıflar → doğrudan toplama alınmaz (uzun vadeli kredi payı not ile ayrılır)

Ön muhasebe kaynakları (kasa, banka, POS, cari, stok maliyeti, kredi planı, çek/senet) bu 1/3 çerçevesine
eşlenir. Muhasebe fişi giriş şartı değildir; mizan ile eşitlik iddia edilmez. Stok kartında
``muhasebe_stok_kodu`` 2… ise demirbaş/duran sayılır ve hariç tutulur.

    Dönen sermaye = işaretli aktif genel toplamı + işaretli pasif genel toplamı

İşaret şirketin bakış açısındadır: alacak / varlık pozitif, borç negatif. Taraf sabittir:
* Kasa, mevduat, vadeli, KMH ve POS her durumda aktifte; hesap kimliği başına ayrı satır, eksi bakiye eksi.
* Kredi ana parası ve kredi kartı her durumda pasifte; olağan borç eksi, gerçek ters bakiye artı.
* Müşteri bakiyeleri aktifte iki ayrı satır (alacaklar + / borçlar −); tedarikçiler pasifte iki ayrı satır
  (borçlar − / alacaklar +); personel borcu pasifte, personel avansı aktifte. İsimler ana özette listelenmez.
* Kredi: yalnız rapor tarihinde ödenmemiş ve vadesi 12 ay içinde olan ana para; faiz ve masraf eklenmez.
  KAPALI / iptal krediler borç üretmez.
* Nakit avans: bankaya giren ana para karşılığı; karta henüz yansımayan (rapor tarihinden sonraki
  yansıma) taksit ana parası pasifte ayrı satır. Karta işlenmiş taksit kart borcunda kalır (çift sayılmaz).
  Faiz/masraf/vergi bu satıra eklenmez.
* Stok: tarih itibarıyla maliyet; demirbaş kart türü, işaretli demirbaş grupları ve muhasebe 2… kodu hariç.

Kaynak işaretleri (``giris_ozet_service.cari_bakiyeleri``, türden bağımsız):
net > 0 → cari bize borçlu (şirket alacağı +); net < 0 → cari alacaklı (şirket borcu −).
Rapor bu bakiyeyi müşteri / tedarikçi / personelde yeniden işaret çevirmeden kullanır.
Kredi kartı: ledger bakiyesi ``FinansService.varlik_bakiyesi`` ile işletme yönüne alınır
(Evo'da borç zaten −; native Cin'de borç + → −). Körleme ikinci −1 uygulanmaz.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.orm import Session, selectinload

from database.database import get_session

SIFIR = Decimal("0")
KURUS = Decimal("0.01")
TOLERANS = Decimal("0.05")

AKTIF, PASIF = "aktif", "pasif"
BASLIK, ALT_BASLIK, KALEM, ALT_TOPLAM, ARA_TOPLAM = "baslik", "alt_baslik", "kalem", "alt_toplam", "ara_toplam"

MUSTERI_TURLERI = ("müşteri", "musteri")
TEDARIKCI_TURLERI = ("tedarikçi", "tedarikci")
PERSONEL_TURLERI = ("personel",)
GIDER_TARAFI_TURLERI = ("banka",)

ALINAN_ELDE = ("PORTFOYDE", "BANKAYA_TAHSILE", "BANKAYA_TEMINATA", "KISMI_TAHSIL", "VADESI_GECTI")
VERILEN_ACIK = ("PORTFOYDE", "TEDARIKCIYE_VERILDI", "KISMI_ODENDI", "VADESI_GECTI")
# Kalan tutarı azaltan evrak hareketleri → tam kapanış durumu
ODEME_KAPANIS = {"ODEME": "ODENDI", "KISMI_ODEME": "ODENDI", "TAHSIL": "TAHSIL_EDILDI", "KISMI_TAHSIL": "TAHSIL_EDILDI"}
KISMI_ADI = {"ODENDI": "KISMI_ODENDI", "TAHSIL_EDILDI": "KISMI_TAHSIL"}

KAPALI_KREDI_TAKSITI = ("IPTAL", "YAPILANDIRILDI")
KISA_VADE_AY = 12


def _d(v) -> Decimal:
    if v is None or v == "":
        return SIFIR
    return v if isinstance(v, Decimal) else Decimal(str(v))


def _q2(v) -> Decimal:
    q = _d(v).quantize(KURUS, rounding=ROUND_HALF_UP)
    return q if q != 0 else SIFIR.quantize(KURUS)


def tutar_metni(v, *, arti: bool = False) -> str:
    """1.234,56 / -1.234,56 (eksi işareti açık; -0,00 üretmez)."""
    q = _q2(v)
    metin = f"{abs(q):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if q < 0:
        return "-" + metin
    return ("+" + metin) if arti and q > 0 else metin


def _tur(cari_turu: str | None) -> str:
    return (cari_turu or "").strip().casefold()


# ----------------------------------------------------------------------------- kesinleşmiş değişiklik sayacı
_kilit = threading.Lock()
_sayac = 0
_ISARET = "_donen_sermaye_degisti"


@event.listens_for(Session, "after_flush")
def _flush_isaretle(session, _ctx) -> None:
    if session.new or session.dirty or session.deleted:
        session.info[_ISARET] = True


@event.listens_for(Session, "after_commit")
def _commit_say(session) -> None:
    global _sayac
    if session.info.pop(_ISARET, False):
        with _kilit:
            _sayac += 1


@event.listens_for(Session, "after_rollback")
def _geri_al(session) -> None:
    session.info.pop(_ISARET, None)


def degisim_sayaci() -> int:
    """Yalnız başarıyla commit edilmiş yazmalarda artar; geri alınan işlem sayılmaz."""
    return _sayac


# ----------------------------------------------------------------------------- demirbaş grupları
def _demirbas_tablosu(session) -> None:
    from database.models.demirbas_grup import DemirbasStokGrubu

    DemirbasStokGrubu.__table__.create(session.connection(), checkfirst=True)


def demirbas_grup_idleri(session=None) -> set[int]:
    from database.models.demirbas_grup import DemirbasStokGrubu

    def oku(s):
        _demirbas_tablosu(s)
        return {int(g) for g in s.scalars(select(DemirbasStokGrubu.grup_id)).all()}

    if session is not None:
        return oku(session)
    with get_session() as s:
        sonuc = oku(s)
        s.commit()
        return sonuc


def demirbas_gruplarini_kaydet(grup_idleri) -> None:
    """İşaretli demirbaş gruplarını kaydeder (yalnız rapor sınıflaması; stok kayıtları değişmez)."""
    from database.access import yetki_var
    from database.models.demirbas_grup import DemirbasStokGrubu
    from database.models.stok import StokGrubu
    from database.session_manager import oturum

    if not yetki_var("stok_duzenleme"):
        raise PermissionError("Demirbaş grup sınıflamasını değiştirmek için stok düzenleme yetkisi gerekir.")
    yeni = {int(g) for g in grup_idleri}
    with get_session() as s:
        _demirbas_tablosu(s)
        gecerli = {int(g) for g in s.scalars(select(StokGrubu.id)).all()}
        bilinmeyen = yeni - gecerli
        if bilinmeyen:
            raise ValueError(f"Stok grubu bulunamadı: {', '.join(map(str, sorted(bilinmeyen)))}")
        mevcut = {int(r.grup_id): r for r in s.scalars(select(DemirbasStokGrubu)).all()}
        for gid, r in mevcut.items():
            if gid not in yeni:
                s.delete(r)
        kullanici = getattr(oturum, "kullanici_adi", None) or getattr(oturum, "ad_soyad", None)
        for gid in sorted(yeni - set(mevcut)):
            s.add(DemirbasStokGrubu(grup_id=gid, kullanici=kullanici))
        s.commit()


def stok_gruplari() -> list[dict]:
    """Demirbaş seçim penceresi için grup ağacı (id, kod, ad, seviye, parent_id, kart sayısı, işaret)."""
    from database.models.stok import StokGrubu, StokKarti

    with get_session() as s:
        isaretli = demirbas_grup_idleri(s)
        s.commit()
        sayi: dict[int, int] = defaultdict(int)
        for a, t, al in s.execute(select(StokKarti.ana_grup_id, StokKarti.tali_grup_id,
                                         StokKarti.alt_grup_id)).all():
            for g in {a, t, al} - {None}:
                sayi[int(g)] += 1
        return [{"id": int(g.id), "kod": g.kod or "", "ad": g.ad or "", "seviye": int(g.seviye or 1),
                 "parent_id": g.parent_id, "kart": sayi.get(int(g.id), 0), "demirbas": int(g.id) in isaretli}
                for g in s.scalars(select(StokGrubu).order_by(StokGrubu.seviye, StokGrubu.sira_no,
                                                              StokGrubu.ad, StokGrubu.id)).all()]


# ----------------------------------------------------------------------------- satır ve toplam üretimi
def grup(anahtar: str, baslik: str, ara_toplam: str, satirlar: list[dict] | None = None,
         alt_gruplar: list[dict] | None = None) -> dict:
    return {"anahtar": anahtar, "baslik": baslik, "ara_toplam": ara_toplam,
            "satirlar": satirlar or [], "alt_gruplar": alt_gruplar or []}


def satir(etiket: str, tutar, *, ayrinti: list | None = None, not_: str = "") -> dict:
    return {"etiket": etiket, "tutar": _d(tutar), "ayrinti": ayrinti or [], "not": not_}


def _grup_toplami(g: dict) -> Decimal:
    toplam = sum((_d(s["tutar"]) for s in g["satirlar"]), SIFIR)
    for ag in g["alt_gruplar"]:
        toplam += sum((_d(s["tutar"]) for s in ag["satirlar"]), SIFIR)
    return toplam


def _gorunur(satirlar: list[dict]) -> list[dict]:
    return [s for s in satirlar if _q2(s["tutar"]) != 0]


def taraf_satirlari(gruplar: list[dict]) -> tuple[list[dict], Decimal]:
    """Ekran / dışa aktarma satırları ve taraf genel toplamı.

    Genel toplam çakışmayan grup ara toplamlarından üretilir; görünür alt satırlar yeniden eklenmez.
    Sıfır satırlar gizlenir; hiç bakiyeli satırı olmayan grup gizlenir, net sıfır grup 0,00 ara toplamıyla
    görünür.
    """
    out: list[dict] = []
    genel = SIFIR
    for g in gruplar:
        toplam = _grup_toplami(g)
        genel += toplam
        dogrudan = _gorunur(g["satirlar"])
        altlar = [(ag, _gorunur(ag["satirlar"])) for ag in g["alt_gruplar"]]
        if not dogrudan and not any(v for _ag, v in altlar):
            continue
        out.append({"seviye": BASLIK, "etiket": g["baslik"], "tutar": None, "grup": g["anahtar"]})
        for s in dogrudan:
            out.append({"seviye": KALEM, "etiket": s["etiket"], "tutar": _q2(s["tutar"]), "grup": g["anahtar"],
                        "ayrinti": s["ayrinti"], "not": s["not"]})
        for ag, gorunur in altlar:
            if not gorunur:
                continue
            out.append({"seviye": ALT_BASLIK, "etiket": ag["baslik"], "tutar": None, "grup": g["anahtar"]})
            for s in gorunur:
                out.append({"seviye": KALEM, "etiket": s["etiket"], "tutar": _q2(s["tutar"]),
                            "grup": g["anahtar"], "ayrinti": s["ayrinti"], "not": s["not"]})
            out.append({"seviye": ALT_TOPLAM, "etiket": ag["ara_toplam"],
                        "tutar": _q2(sum((_d(s["tutar"]) for s in ag["satirlar"]), SIFIR)), "grup": g["anahtar"]})
        out.append({"seviye": ARA_TOPLAM, "etiket": g["ara_toplam"], "tutar": _q2(toplam), "grup": g["anahtar"]})
    return out, _q2(genel)


def rapor_olustur(aktif_gruplar: list[dict], pasif_gruplar: list[dict]) -> dict:
    aktif, aktif_toplam = taraf_satirlari(aktif_gruplar)
    pasif, pasif_toplam = taraf_satirlari(pasif_gruplar)
    return {"aktif": aktif, "pasif": pasif, "aktif_toplam": aktif_toplam, "pasif_toplam": pasif_toplam,
            "donen_sermaye": _q2(aktif_toplam + pasif_toplam)}


def cari_ozet_satirlari(bakiyeler: list[tuple[str, Decimal]], arti_etiket: str, eksi_etiket: str,
                        *, once_arti: bool = True) -> list[dict]:
    """Şirket işaretli cari bakiyelerinden ayrı + ve − toplam satırları (farklı cariler netleşmez)."""
    arti = [(ad, _q2(t)) for ad, t in bakiyeler if _q2(t) > 0]
    eksi = [(ad, _q2(t)) for ad, t in bakiyeler if _q2(t) < 0]
    s_arti = satir(arti_etiket, sum((t for _a, t in arti), SIFIR), ayrinti=sorted(arti, key=lambda x: -x[1]))
    s_eksi = satir(eksi_etiket, sum((t for _a, t in eksi), SIFIR), ayrinti=sorted(eksi, key=lambda x: x[1]))
    return [s_arti, s_eksi] if once_arti else [s_eksi, s_arti]


# ----------------------------------------------------------------------------- finans hesapları
def hesap_turu(h) -> str:
    """KASA | MEVDUAT | VADELI | KMH | POS | KREDI_KARTI | KREDILER."""
    from database.kmh_ay_sonu_plan_service import kmh_nitelikli

    tur = (h.hesap_turu or "").upper()
    alt = (h.alt_hesap_turu or "").upper()
    if tur == "KASA":
        return "KASA"
    if alt == "POS" or (tur.startswith("KRED") and not alt):
        return "POS"
    if alt in ("KREDI_KARTI", "KREDILER"):
        return alt
    if kmh_nitelikli(h):
        return "KMH"
    if alt.startswith("VADELI"):
        return "VADELI"
    return "MEVDUAT"


BANKA_SIRASI = {"MEVDUAT": 0, "VADELI": 1, "KMH": 2, "POS": 3}


def _finans(b) -> tuple[dict, list[str], list[str]]:
    """Kasa / banka varlık satırları, kredi kartı satırları ve krediler defteri bakiyesi."""
    from database.turkce_normalize import turkce_normalize

    bak = b.finans_bakiyeleri()
    hesaplar = b.hesaplar()
    kasalar, bankalar, kartlar = [], [], []
    krediler_defteri = SIFIR
    notlar: list[str] = []
    supheli, eksi_banka = [], []
    kredi_izi = turkce_normalize("kredi")
    for hid, h in sorted(hesaplar.items(), key=lambda x: ((x[1].banka_karti_id or 0), x[0])):
        tur = hesap_turu(h)
        v = _d(bak.get(hid))
        ad = (h.hesap_adi or f"Hesap #{hid}").strip()
        if tur == "KASA":
            kasalar.append((hid, satir(ad, v)))
            if _q2(v) < 0:
                notlar.append(f"{ad} (hesap #{hid}) eksi bakiyede ({tutar_metni(v)} TL); kasa aktifte eksi "
                              "gösterildi, kayıtların incelenmesi önerilir.")
        elif tur in BANKA_SIRASI:
            bankalar.append((BANKA_SIRASI[tur], h.banka_karti_id or 0, hid, satir(ad, v)))
            if tur in ("MEVDUAT", "VADELI") and _q2(v) < 0:
                if kredi_izi in turkce_normalize(ad).replace(turkce_normalize("Yapı Kredi"), ""):
                    supheli.append(f"#{hid} {ad} ({tutar_metni(v)})")
                else:
                    eksi_banka.append(f"#{hid} {ad} ({tutar_metni(v)})")
        elif tur == "KREDI_KARTI":
            # D sonu ledger → işletme yönü (borç − / fazla ödeme +); kör -v yok
            from database.finans_service import FinansService

            isletme = FinansService.varlik_bakiyesi(v, alt_tur="KREDI_KARTI", hesap=h)
            kartlar.append((hid, satir(f"Kredi Kartı — {ad}", isletme)))
        elif tur == "KREDILER":
            krediler_defteri += v
    bankalar.sort(key=lambda x: x[:3])
    eksikler = []
    if supheli:
        eksikler.append(f"Hesap türü eşlemesi incelenmeli: adı kredi / kredi kartı olan {len(supheli)} hesap ön "
                        "muhasebede MEVDUAT alt hesabı olarak kayıtlı ve eksi bakiyede. Sabit taraf kuralı gereği "
                        "aktifte eksi gösterildi (dönen sermaye sonucu değişmez; yalnız aktif / pasif dağılımı "
                        "etkilenir). Hesap türü Finans'ta düzeltilirse pasife geçer: " + "; ".join(supheli))
    if eksi_banka:
        notlar.append(f"{len(eksi_banka)} mevduat / vadeli hesap eksi bakiyede; aktifte eksi gösterildi, kayıtların "
                      "incelenmesi önerilir: " + "; ".join(eksi_banka))
    return ({"kasalar": [s for _i, s in kasalar], "bankalar": [x[3] for x in bankalar],
             "kartlar": [s for _i, s in kartlar], "krediler_defteri": _q2(krediler_defteri)}, notlar, eksikler)


# ----------------------------------------------------------------------------- cari
def _cari(b) -> tuple[dict, list[str], list[str]]:
    from database import giris_ozet_service as go

    bakiyeler, notlar = go.cari_bakiyeleri(b)
    musteri, tedarikci, personel_borc, personel_alacak, diger = [], [], [], [], []
    silinmis_adet, silinmis_tutar = 0, SIFIR
    for cid, v in bakiyeler.items():
        v = _q2(v)
        if v == 0:
            continue
        if cid in b.silinmis:
            silinmis_adet += 1
            silinmis_tutar += v
            continue
        kod, unvan, tur = b.cariler.get(int(cid), ("", f"Cari #{cid}", ""))
        ad = f"{unvan} ({kod})" if kod else unvan
        t = _tur(tur)
        if t.startswith(MUSTERI_TURLERI):
            musteri.append((ad, v))
        elif t.startswith(TEDARIKCI_TURLERI):
            # cari_bakiyeleri zaten şirket bakışı: + alacak / − borç (ikinci çeviri yok)
            tedarikci.append((ad, v))
        elif t.startswith(PERSONEL_TURLERI):
            # + personelden alacak (avans vb.) aktifte; − personele borç pasifte
            if v > 0:
                personel_alacak.append((ad, v))
            else:
                personel_borc.append((ad, v))
        elif t.startswith(GIDER_TARAFI_TURLERI):
            # Diğer cari (banka türü) — doğrulanmış kalem; işaret korunur
            diger.append((ad, -v))
        else:
            diger.append((ad, v))
    if silinmis_adet:
        notlar.append(f"Silinmiş {silinmis_adet} cari kartın bakiyesi ({tutar_metni(silinmis_tutar)} TL, kaynak "
                      "işaretiyle) rapora alınmadı.")
    if diger:
        notlar.append(f"Türü müşteri / tedarikçi / personel olmayan {len(diger)} cari, 'Diğer' satırlarında "
                      "gösterildi.")
    return ({"musteri": musteri, "tedarikci": tedarikci, "personel_borc": personel_borc,
             "personel_alacak": personel_alacak, "diger": diger}, notlar, [])


# ----------------------------------------------------------------------------- kredi
def _yil_sonra(d: date) -> date:
    try:
        return d.replace(year=d.year + KISA_VADE_AY // 12)
    except ValueError:
        return d.replace(year=d.year + KISA_VADE_AY // 12, day=28)


def kredi_kalanlari(taksitler: list[dict], odemeler: list[dict], d: date) -> dict[int, Decimal]:
    """Taksit başına D sonu kalan ana para.

    ``taksitler``: id, vade, anapara, durum, odenen_anapara, odeme_tarihi.
    ``odemeler``: taksit_id (None olabilir), tarih, anapara — yalnız geçerli (AKTİF) ödemeler.
    Taksite bağlı ödeme kaydı olmayan eski kayıtlarda taksit üzerindeki ödenen ana para ve ödeme tarihi
    kullanılır. Taksite bağlanmamış ara / erken ödeme ana parası en son vadeden geriye doğru düşülür.
    """
    bagli: dict[int, Decimal] = defaultdict(lambda: SIFIR)
    bagli_var: set[int] = set()
    serbest = SIFIR
    for o in odemeler:
        if o["taksit_id"] is not None:
            bagli_var.add(int(o["taksit_id"]))
        if o["tarih"] > d:
            continue
        if o["taksit_id"] is None:
            serbest += _d(o["anapara"])
        else:
            bagli[int(o["taksit_id"])] += _d(o["anapara"])
    kalan: dict[int, Decimal] = {}
    for t in taksitler:
        tid = int(t["id"])
        if t["durum"] in KAPALI_KREDI_TAKSITI:
            continue
        ana = _d(t["anapara"])
        if tid in bagli_var:
            odenen = bagli[tid]
        else:
            odenen = _d(t.get("odenen_anapara"))
            if odenen == 0 and t["durum"] in ("ODENDI", "ERKEN_KAPATILDI"):
                odenen = ana
            ot = t.get("odeme_tarihi")
            if odenen and ot is not None and ot > d:
                odenen = SIFIR
        kalan[tid] = max(SIFIR, ana - odenen)
    for t in sorted(taksitler, key=lambda x: (x["vade"], x["id"]), reverse=True):
        if serbest <= 0:
            break
        tid = int(t["id"])
        if tid not in kalan:
            continue
        pay = min(serbest, kalan[tid])
        kalan[tid] -= pay
        serbest -= pay
    return kalan


def _kredi(b) -> tuple[dict, list[str], list[str]]:
    from database.models.finans import BankaKredisi, BankaKrediOdeme

    d = b.d
    kisa_sinir = _yil_sonra(d)
    odemeler: dict[int, list[dict]] = defaultdict(list)
    for o in b.s.scalars(select(BankaKrediOdeme).where(BankaKrediOdeme.durum == "AKTIF")).all():
        odemeler[int(o.kredi_id)].append({"taksit_id": o.taksit_id, "tarih": o.odeme_tarihi,
                                          "anapara": _d(o.anapara)})
    bankalar: dict[int, dict] = {}
    notlar, eksikler = [], []
    uzun_toplam = SIFIR
    toplam_kalan = SIFIR
    for k in b.s.scalars(select(BankaKredisi).options(selectinload(BankaKredisi.taksitler),
                                                      selectinload(BankaKredisi.banka_karti))
                         .where(BankaKredisi.kullandirim_tarihi <= d)).all():
        durum_u = (k.durum or "").upper()
        kimlik = f"{k.belge_no} (kredi #{k.id})"
        # IPTAL: hiç borç yok. KAPALI: yalnız rapor tarihinde veya öncesinde kapanmışsa atlanır;
        # bitiş tarihi rapordan sonra ise o gün açık sayılır (güncel durum alanı geçmişi silmez).
        if durum_u == "IPTAL":
            continue
        if durum_u == "KAPALI":
            kap = k.bitis_tarihi
            if kap is not None and kap > d:
                notlar.append(
                    f"{kimlik}: bugün KAPALI; kapanış {kap:%d.%m.%Y} rapor tarihinden sonra — "
                    "rapor günündeki kalan ana para korunur."
                )
            else:
                # Kapanış ≤ rapor veya bilinmiyor + güncel KAPALI → borç yok / plansız uyarı yok
                # (ör. EVB-KR-H152: ana_para 0, taksit yok, bitiş boş).
                continue
        if k.aktif is False and not (k.taksitler or []) and _d(k.ana_para) == 0:
            continue
        pb = (k.para_birimi or "TRY").upper()
        kur = Decimal("1")
        if pb not in ("TRY", "TL"):
            kur = _d(k.kur)
            if kur <= 0:
                eksikler.append(f"{kimlik}: {pb} kredi için kur kaydı yok; kredi tutarı hesaplanamadı.")
                continue
            notlar.append(f"{kimlik}: {pb} kredi kayıtlı kullandırım kuruyla TL'ye çevrildi.")
        taksitler = [{"id": t.id, "vade": t.vade_tarihi, "anapara": _d(t.anapara), "durum": (t.durum or "").upper(),
                      "odenen_anapara": _d(t.odenen_anapara), "odeme_tarihi": t.odeme_tarihi}
                     for t in (k.taksitler or [])]
        if not taksitler:
            eksikler.append(f"{kimlik}: taksit planı yok; kalan ana para ve vade ayrımı hesaplanamadı. "
                            "Taksit planına ana para tutarları girilmelidir.")
            continue
        plan = sum((t["anapara"] for t in taksitler if t["durum"] not in ("IPTAL",)), SIFIR)
        if plan <= 0 or abs(plan - _d(k.ana_para)) > TOLERANS:
            eksikler.append(f"{kimlik}: taksit planındaki ana para toplamı {tutar_metni(plan)} TL, kredi ana parası "
                            f"{tutar_metni(k.ana_para)} TL. Ana para ayrımı eksik / tutarsız; taksit ana para "
                            "alanları düzeltilmeden bu kredinin tutarı tamamlanmış sayılmaz.")
        kalanlar = kredi_kalanlari(taksitler, odemeler.get(int(k.id), []), d)
        vade = {int(t["id"]): t["vade"] for t in taksitler}
        kisa = sum((v for tid, v in kalanlar.items() if vade[tid] <= kisa_sinir), SIFIR) * kur
        uzun = sum((v for tid, v in kalanlar.items() if vade[tid] > kisa_sinir), SIFIR) * kur
        uzun_toplam += uzun
        toplam_kalan += kisa + uzun
        if _q2(kisa) == 0:
            continue
        bk = k.banka_karti
        anahtar = int(k.banka_karti_id)
        g = bankalar.setdefault(anahtar, {"ad": (bk.banka_adi if bk else "") or f"Banka #{anahtar}",
                                          "tutar": SIFIR, "ayrinti": []})
        g["tutar"] -= kisa
        g["ayrinti"].append((f"{k.kredi_adi} — {k.belge_no}", -_q2(kisa)))
    if _q2(uzun_toplam):
        notlar.append(f"Kredilerin {KISA_VADE_AY} aydan sonra vadesi gelen ana parası ({tutar_metni(uzun_toplam)} TL) "
                      "uzun vadeli (4 grubu) sayıldı ve rapora alınmadı.")
    adlar = defaultdict(int)
    for g in bankalar.values():
        adlar[g["ad"]] += 1
    satirlar = [satir(f"Kredi Ana Para — {g['ad']}" + (f" (banka #{bid})" if adlar[g["ad"]] > 1 else ""),
                      g["tutar"], ayrinti=g["ayrinti"]) for bid, g in sorted(bankalar.items())]
    return {"satirlar": satirlar, "toplam_kalan": _q2(toplam_kalan)}, notlar, eksikler


def _nakit_avans(b) -> tuple[dict, list[str], list[str]]:
    """Karta henüz yansımayan nakit avans ana parası (3 sınıfı kısa vadeli borç).

    Banka +NAV girişi aktifte varken yalnız ilk taksit kartta ise kalan ana para yapay sermaye artışı
    üretmesin diye buraya alınır. ``yansima_tarihi <= rapor`` ve KARTA_ISLENDI olanlar kart borcundadır.
    """
    from database.models.finans import KrediKartiTanimi, NakitAvans

    d = b.d
    kisa_sinir = _yil_sonra(d)
    notlar, eksikler = [], []
    kartlar: dict[int, dict] = {}
    uzun_toplam = SIFIR
    for a in b.s.scalars(
        select(NakitAvans).options(selectinload(NakitAvans.taksitler))
        .where(NakitAvans.islem_tarihi <= d)
    ).all():
        durum_u = (a.durum or "").upper()
        if durum_u == "IPTAL":
            continue
        if durum_u == "KAPALI" and _d(a.kalan_anapara) == 0:
            continue
        kimlik = f"{a.belge_no} (nakit avans #{a.id})"
        taksitler = list(a.taksitler or [])
        if not taksitler:
            if _d(a.kalan_anapara) > 0:
                eksikler.append(
                    f"{kimlik}: taksit planı yok; kalan ana para ({tutar_metni(a.kalan_anapara)} TL) "
                    "rapora alınamadı."
                )
            continue
        karta_girmemis = SIFIR
        uzun = SIFIR
        for t in taksitler:
            if t.aktif is False or (t.durum or "").upper() == "IPTAL":
                continue
            ana = _d(t.anapara)
            if ana <= 0:
                continue
            yansima = t.yansima_tarihi or t.islem_tarihi
            # Rapor tarihinde karta işlemiş → kart bakiyesinde; burada tekrar sayma
            if yansima is not None and yansima <= d and (t.durum or "").upper() == "KARTA_ISLENDI":
                continue
            if yansima is not None and yansima > kisa_sinir:
                uzun += ana
            else:
                karta_girmemis += ana
        uzun_toplam += uzun
        if _q2(karta_girmemis) == 0:
            continue
        kid = int(a.kredi_karti_id)
        kt = b.s.get(KrediKartiTanimi, kid)
        ad = (kt.kart_adi if kt else None) or f"Kart #{kid}"
        g = kartlar.setdefault(kid, {"ad": ad, "tutar": SIFIR, "ayrinti": []})
        g["tutar"] -= karta_girmemis
        g["ayrinti"].append((
            f"{a.belge_no} — karta yansımayan ana para (ödeme değil; kalan_anapara ödeme ile düşer)",
            -_q2(karta_girmemis),
        ))
    if _q2(uzun_toplam):
        notlar.append(
            f"Nakit avansların {KISA_VADE_AY} aydan sonra yansıyan ana parası "
            f"({tutar_metni(uzun_toplam)} TL) uzun vadeli sayıldı ve rapora alınmadı."
        )
    if kartlar:
        notlar.append(
            "Nakit avans: ayrım seçili rapor tarihine göredir. Bu tarihte karta henüz "
            "yansımayan taksit ana parası pasifte ayrı satırdadır. Yansıma tarihi rapor "
            "gününden sonra olan ana para, durumu işlenmiş olsa da kart borcuna girmez. "
            "Yansıma tarihi rapor gününde veya öncesinde olan işlenmiş taksit kart "
            "borcundadır (aynı anapara iki kez sayılmaz). "
            "Karta yansıma ≠ ödeme; taksit planı tek başına ödenmiş sayılmaz. "
            "Faiz/masraf/ücret bu satıra girmez."
        )
    adlar = defaultdict(int)
    for g in kartlar.values():
        adlar[g["ad"]] += 1
    satirlar = [
        satir(
            f"Nakit Avans Ana Para — {g['ad']}"
            + (f" (kart #{kid})" if adlar[g["ad"]] > 1 else ""),
            g["tutar"],
            ayrinti=g["ayrinti"],
        )
        for kid, g in sorted(kartlar.items())
    ]
    return {"satirlar": satirlar}, notlar, eksikler


# ----------------------------------------------------------------------------- çek / senet
def _evrak_durumu(e, d: date, bugun: date, odeme_gunu: dict | None = None,
                  iptal_gunu: dict | None = None) -> tuple[str, Decimal]:
    """Evrakın D sonundaki durumu ve kalan TL tutarı (durum geçmişinden).

    Ödeme / tahsilat, kasa-banka hareketinin tarihinden (odeme_gunu) itibaren sayılır; iptal edilmişse iptal
    gününden (iptal_gunu) itibaren sayılmaz. ODEME_IPTAL satırının kendi etkisi yoktur (çift sayım olmasın).
    """
    odeme_gunu, iptal_gunu = odeme_gunu or {}, iptal_gunu or {}

    def odeme_mi(h) -> bool:
        return (h.islem_turu or "").upper() in ODEME_KAPANIS

    def gun(h) -> date:
        return (odeme_gunu.get(h.id) or h.tarih.date()) if odeme_mi(h) else h.tarih.date()

    hareketler = sorted(e.hareketler or [], key=lambda h: (gun(h), h.tarih, h.id))
    sonra_degisen = any(gun(h) > d or (iptal_gunu.get(h.id) or date.min) > d for h in hareketler)
    if not sonra_degisen or d >= bugun:
        return (e.durum or "").upper(), _d(e.kalan_tutar)
    gecerli = [h for h in hareketler
               if (h.islem_turu or "").upper() != "ODEME_IPTAL" and gun(h) <= d
               and not (h.id in iptal_gunu and iptal_gunu[h.id] <= d)]
    odenen = sum((_d(h.tutar) for h in gecerli if odeme_mi(h)), SIFIR)
    kalan = max(SIFIR, _d(e.tl_tutari) - odenen)
    if gecerli and odeme_mi(gecerli[-1]):
        kapanis = ODEME_KAPANIS[(gecerli[-1].islem_turu or "").upper()]
        durum = kapanis if kalan <= 0 else KISMI_ADI[kapanis]
    elif gecerli:
        durum = gecerli[-1].yeni_durum
    elif hareketler:
        ilk = hareketler[0]
        durum = (ilk.onceki_durum or ilk.yeni_durum) if odeme_mi(ilk) else ilk.yeni_durum
    else:
        durum = e.durum
    return (durum or "").upper(), kalan


def _odeme_iptal_gunleri(s) -> tuple[dict, dict]:
    """Ödeme/tahsilat hareketi → kasa-banka tarihi; iptal edilmiş ödeme hareketi → iptal günü."""
    from sqlalchemy import inspect

    from database.models.cek_senet import CekSenetHareket
    from database.models.finans import FinansHareketi

    odeme_gunu = dict(s.execute(
        select(CekSenetHareket.id, FinansHareketi.tarih)
        .join(FinansHareketi, FinansHareketi.id == CekSenetHareket.finans_hareket_id)
        .where(CekSenetHareket.islem_turu.in_(tuple(ODEME_KAPANIS)))).all())
    kolonlar = {k["name"] for k in inspect(s.connection()).get_columns(CekSenetHareket.__tablename__)}
    iptal_gunu = {}
    if {"iptal", "iptal_tarihi"} <= kolonlar:
        for hid, zaman in s.execute(select(CekSenetHareket.id, CekSenetHareket.iptal_tarihi)
                                    .where(CekSenetHareket.iptal.is_(True))).all():
            iptal_gunu[hid] = zaman.date() if zaman else date.min
    return odeme_gunu, iptal_gunu


def _cek_senet(b) -> tuple[dict, list[str], list[str]]:
    from database.models.cek_senet import CekSenetEvrak

    from sqlalchemy import inspect

    toplam = {"alinan_cek": [], "alinan_senet": [], "firma_cek": [], "firma_senet": []}
    notlar = []
    tanimsiz = 0
    if not inspect(b.s.connection()).has_table(CekSenetEvrak.__tablename__):
        return toplam, ["Çek / senet modülü bu firmada kullanılmamış; çek senet kalemi yok."], []
    odeme_gunu, iptal_gunu = _odeme_iptal_gunleri(b.s)
    for e in b.s.scalars(select(CekSenetEvrak).options(selectinload(CekSenetEvrak.hareketler))
                         .where(CekSenetEvrak.duzenleme_tarihi <= b.d)).all():
        if e.aktif is False:
            continue
        durum, kalan = _evrak_durumu(e, b.d, b.bugun, odeme_gunu, iptal_gunu)
        if kalan <= 0:
            continue
        tur, yon = (e.evrak_turu or "").upper(), (e.islem_yonu or "").upper()
        etiket = f"{e.portfoy_no} — vade {e.vade_tarihi:%d.%m.%Y}"
        if yon == "ALINAN" and tur.startswith("MUSTERI") and durum in ALINAN_ELDE:
            toplam["alinan_cek" if tur.endswith("CEKI") else "alinan_senet"].append((etiket, _q2(kalan)))
        elif yon == "VERILEN" and tur.startswith("FIRMA") and durum in VERILEN_ACIK:
            toplam["firma_cek" if tur.endswith("CEKI") else "firma_senet"].append((etiket, -_q2(kalan)))
        elif yon == "ALINAN" and tur.startswith("FIRMA") and durum in ALINAN_ELDE:
            tanimsiz += 1
    if tanimsiz:
        notlar.append(f"Alınan firma çeki / senedi olarak kayıtlı {tanimsiz} açık evrak sınıflandırılamadı; "
                      "rapora alınmadı.")
    return toplam, notlar, []


# ----------------------------------------------------------------------------- stok
def stok_kok_grubu(kart: dict, gruplar: dict[int, dict]) -> tuple[int | None, bool]:
    """Kartın gösterim grubu (en üst ana grup) ve eşleme tutarlılığı."""
    def kok(gid):
        gorulen = set()
        while gid is not None and gid in gruplar and gid not in gorulen:
            gorulen.add(gid)
            p = gruplar[gid].get("parent_id")
            if p is None:
                return gid
            gid = int(p)
        return gid

    kokler = {kok(int(g)) for g in (kart.get("ana_grup_id"), kart.get("tali_grup_id"), kart.get("alt_grup_id"))
              if g is not None}
    if not kokler:
        return None, True
    ana = kart.get("ana_grup_id")
    secilen = kok(int(ana)) if ana is not None else sorted(kokler)[0]
    return secilen, len(kokler) == 1


def _muhasebe_sinif(kod: str | None) -> str | None:
    """Muhasebe hesap kodunun ilk rakamı (1/2/3/4…); boş veya rakamsız → None."""
    t = (kod or "").strip()
    if not t:
        return None
    # Noktalı alt hesap: 25.01 → 2
    for ch in t:
        if ch.isdigit():
            return ch
        if ch in ".-_/ ":
            continue
        break
    return None


def demirbas_mi(kart: dict, gruplar: dict[int, dict], isaretli: set[int]) -> bool:
    """2 sınıfı / demirbaş: muhasebe stok kodu 2…, kart türü Demirbaş veya işaretli grup/üst grup.

    Stok ekranında görünmek tek başına sınıf vermez. Stok kodu/barkodun 2 ile başlaması muhasebe
    sınıfı sayılmaz; yalnız ``muhasebe_stok_kodu`` (ve yoksa maliyet kodu) kullanılır.
    """
    from database.turkce_normalize import turkce_normalize

    for alan in ("muhasebe_stok_kodu", "muhasebe_maliyet_kodu"):
        if _muhasebe_sinif(kart.get(alan)) == "2":
            return True
    if turkce_normalize((kart.get("kart_turu") or "").strip()) == turkce_normalize("Demirbaş"):
        return True
    for g in (kart.get("ana_grup_id"), kart.get("tali_grup_id"), kart.get("alt_grup_id")):
        gid = int(g) if g is not None else None
        gorulen = set()
        while gid is not None and gid not in gorulen:
            if gid in isaretli:
                return True
            gorulen.add(gid)
            p = gruplar.get(gid, {}).get("parent_id")
            gid = int(p) if p is not None else None
    return False


def _stok(b, yontem: str) -> tuple[dict, list[str], list[str]]:
    from database import stok_rapor_service as sr
    from database.models.stok import StokGrubu, StokKarti
    from database.turkce_normalize import turkce_normalize

    notlar, eksikler = [], []
    if not sr.maliyet_gorunur():
        return {"satirlar": []}, [], ["Stok maliyetlerini görme yetkiniz olmadığından stok değeri hesaplanamadı; "
                                      "aktif toplamı stoksuz gösterilir."]
    try:
        deg = sr.degerleme(tarih=b.d, yontem=yontem, kapsam="tumu")
    except PermissionError as hata:
        return {"satirlar": []}, [], [f"Stok değeri hesaplanamadı: {hata}"]
    gruplar = {int(g.id): {"kod": g.kod or "", "ad": g.ad or "", "parent_id": g.parent_id}
               for g in b.s.scalars(select(StokGrubu)).all()}
    kartlar = {
        int(k.id): {
            "ana_grup_id": k.ana_grup_id,
            "tali_grup_id": k.tali_grup_id,
            "alt_grup_id": k.alt_grup_id,
            "kart_turu": k.kart_turu,
            "kod": k.stok_kodu,
            "muhasebe_stok_kodu": getattr(k, "muhasebe_stok_kodu", None),
            "muhasebe_maliyet_kodu": getattr(k, "muhasebe_maliyet_kodu", None),
        }
        for k in b.s.scalars(select(StokKarti)).all()
    }
    isaretli = demirbas_grup_idleri(b.s)
    deger: dict[int | None, Decimal] = defaultdict(lambda: SIFIR)
    adet: dict[int | None, set] = defaultdict(set)
    demirbas_tutar, demirbas_kart = SIFIR, set()
    demirbas_neden: dict[str, int] = defaultdict(int)
    eksik_maliyet, negatif, eslesmeyen = set(), set(), set()
    muhasebe_bos = 0
    for r in deg["satirlar"]:
        sid = int(r["stok_id"])
        kart = kartlar.get(sid)
        if kart is None:
            continue
        if not (kart.get("muhasebe_stok_kodu") or "").strip():
            muhasebe_bos += 1
        tutar = _d(r["toplam_maliyet"])
        if demirbas_mi(kart, gruplar, isaretli):
            demirbas_tutar += tutar
            demirbas_kart.add(sid)
            if _muhasebe_sinif(kart.get("muhasebe_stok_kodu")) == "2" or _muhasebe_sinif(
                kart.get("muhasebe_maliyet_kodu")
            ) == "2":
                demirbas_neden["muhasebe_2"] += 1
            elif turkce_normalize((kart.get("kart_turu") or "").strip()) == turkce_normalize("Demirbaş"):
                demirbas_neden["kart_turu"] += 1
            else:
                demirbas_neden["grup"] += 1
            continue
        if r["durum"].startswith(("Eksik", "Kısmi")):
            eksik_maliyet.add(r["urun_kodu"])
        elif r["durum"] == "Negatif stok":
            negatif.add(r["urun_kodu"])
        kok, tutarli = stok_kok_grubu(kart, gruplar)
        if not tutarli:
            eslesmeyen.add(r["urun_kodu"])
        deger[kok] += tutar
        adet[kok].add(sid)
    ad_say = defaultdict(int)
    for gid in deger:
        if gid is not None:
            ad_say[gruplar.get(gid, {}).get("ad", "")] += 1
    satirlar = []
    for gid in sorted(deger, key=lambda g: (g is None, gruplar.get(g, {}).get("ad", "").casefold() if g else "",
                                            g or 0)):
        if gid is None:
            etiket = "Grupsuz stoklar"
        else:
            gg = gruplar.get(gid, {"ad": f"Grup #{gid}", "kod": ""})
            etiket = gg["ad"] + (f" [{gg['kod'] or gid}]" if ad_say[gg["ad"]] > 1 else "")
        satirlar.append(satir(etiket, deger[gid], ayrinti=[(f"{len(adet[gid])} stok kartı", _q2(deger[gid]))]))
    if demirbas_kart:
        neden_ozet = ", ".join(f"{k}={v}" for k, v in sorted(demirbas_neden.items()))
        notlar.append(
            f"2 sınıfı / demirbaş olarak hariç tutulan {len(demirbas_kart)} kartın stok değeri "
            f"({tutar_metni(demirbas_tutar)} TL) stok toplamına girmedi"
            + (f" ({neden_ozet})" if neden_ozet else "")
            + "."
        )
    elif muhasebe_bos and not isaretli:
        notlar.append(
            f"Demirbaş / 2 sınıfı hariç tutulan kart yok: demirbaş grup işareti boş, kart türü Demirbaş yok, "
            f"değerlenen {muhasebe_bos} kartta muhasebe_stok_kodu boş. 2 sınıfı demirbaş sızıntısı bu eşleme "
            "tamamlanana kadar hesap koduyla kanıtlanamaz; stok toplamı ticari mal varsayımıyla hesaplandı."
        )
    hedef = turkce_normalize("demirbaş")
    for gid, g in gruplar.items():
        if gid not in isaretli and (hedef in turkce_normalize(g["ad"]) or hedef in turkce_normalize(g["kod"])):
            notlar.append(f"'{g['ad']}' adlı stok grubu (grup #{gid}) demirbaş olarak işaretli değil; ad tahmini "
                          "yapılmadı. Hariç tutulacaksa 'Demirbaş grupları' ile işaretleyin veya "
                          "muhasebe_stok_kodu 2… girin.")
    if eksik_maliyet:
        ornek = ", ".join(sorted(eksik_maliyet)[:8])
        eksikler.append(
            f"{len(eksik_maliyet)} stok kartında maliyet eksik / kısmi; bilinmeyen miktar stok toplamına "
            f"katılmadı (ör. {ornek}). Stok Raporları → Değerleme'de tam liste."
        )
    if adet.get(None):
        notlar.append(
            f"{len(adet[None])} stok kartının stok grubu eşlemesi yok; 'Grupsuz stoklar' satırında toplandı "
            f"({tutar_metni(deger.get(None, SIFIR))} TL). Demirbaş (kart türü / işaretli grup / muhasebe 2…) "
            "bu satıra girmez."
        )
    if negatif:
        ornek = ", ".join(f"{k}" for k in sorted(negatif)[:8])
        notlar.append(
            f"{len(negatif)} stok kartı rapor tarihinde negatif miktarda; negatif stok değerlenmez "
            f"(ör. {ornek}). Mutlak değere çevrilmedi."
        )
    if eslesmeyen:
        eksikler.append(f"{len(eslesmeyen)} stok kartının ana / tali / alt grup eşlemesi farklı üst gruplara "
                        f"işaret ediyor; ana grup esas alındı (ör. {', '.join(sorted(eslesmeyen)[:5])}).")
    if deg.get("notlar"):
        notlar.append(deg["notlar"][0])
    return {"satirlar": satirlar}, notlar, eksikler


# ----------------------------------------------------------------------------- ana hesap
def hesapla(tarih: date | None = None, yontem: str | None = None, *, bugun: date | None = None) -> dict:
    """Seçilen tarih sonu dönen sermaye bilançosu (önbelleksiz; her çağrı güncel kaynaktan okur)."""
    from database import giris_ozet_service as go
    from database import stok_rapor_service as sr

    bas = time.perf_counter()
    bugun = bugun or date.today()
    d = tarih or bugun
    yontem = yontem or sr.FIFO
    sayac = degisim_sayaci()
    notlar: list[str] = []
    eksikler: list[str] = []
    with get_session() as s:
        b = go._Baglam(s, d, bugun, None)

        def topla(sonuc):
            veri, n, e = sonuc
            notlar.extend(n)
            eksikler.extend(e)
            return veri

        fin = topla(_finans(b))
        cari = topla(_cari(b))
        kredi = topla(_kredi(b))
        nakit_avans = topla(_nakit_avans(b))
        cek = topla(_cek_senet(b))
        stok = topla(_stok(b, yontem))
    if abs(_d(kredi["toplam_kalan"]) - _d(fin["krediler_defteri"])) > TOLERANS:
        notlar.append(f"Kredi planından bulunan toplam kalan ana para ({tutar_metni(kredi['toplam_kalan'])} TL) "
                      f"Krediler hesabı bakiyesinden ({tutar_metni(fin['krediler_defteri'])} TL) farklı; rapor "
                      "taksit planındaki ana parayı kullandı.")

    aktif_gruplar = [
        grup("kasalar", "KASALAR", "Kasalar ara toplam", fin["kasalar"]),
        grup("banka_varlik", "BANKA LİKİT VARLIKLARI", "Banka varlıkları ara toplam", fin["bankalar"]),
        grup("alinan_cek", "ALINAN ÇEK VE SENETLER", "Alınan çek senet ara toplam", [
            satir("Alınan Müşteri Çekleri", sum((t for _a, t in cek["alinan_cek"]), SIFIR), ayrinti=cek["alinan_cek"]),
            satir("Alınan Müşteri Senetleri", sum((t for _a, t in cek["alinan_senet"]), SIFIR),
                  ayrinti=cek["alinan_senet"])]),
        grup("musteriler", "MÜŞTERİLER", "Müşteriler ara toplam",
             cari_ozet_satirlari(cari["musteri"], "Müşterilerden Alacaklar", "Müşterilere Borçlar")),
        grup("diger_alacak", "DİĞER KISA VADELİ ALACAKLAR", "Diğer alacaklar ara toplam", [
            satir("Personelden Alacaklar (avans)", sum((t for _a, t in cari["personel_alacak"]), SIFIR),
                  ayrinti=cari["personel_alacak"]),
            satir("Diğer Cari Alacaklar", sum((t for _a, t in cari["diger"] if t > 0), SIFIR),
                  ayrinti=[x for x in cari["diger"] if x[1] > 0])]),
        grup("stoklar", "DEMİRBAŞ DIŞI STOKLAR", "Stoklar ara toplam", stok["satirlar"]),
    ]
    pasif_gruplar = [
        grup("banka_borc", "BANKA LİKİT BORÇLARI", "Banka borçları ara toplam", alt_gruplar=[
            grup("kredi", "Kredi Borçları Ana Para", "Kredi ana para toplamı", kredi["satirlar"]),
            grup("nakit_avans", "Nakit Avans Ana Para", "Nakit avans toplamı", nakit_avans["satirlar"]),
            grup("kredi_karti", "Kredi Kartı Borçları", "Kredi kartı toplamı", fin["kartlar"])]),
        grup("tedarikciler", "TEDARİKÇİLER", "Tedarikçiler ara toplam",
             cari_ozet_satirlari(cari["tedarikci"], "Tedarikçilerden Alacaklar", "Tedarikçilere Borçlar",
                                 once_arti=False)),
        grup("firma_cek", "FİRMA ÇEK VE SENETLERİ", "Çek senet ara toplam", [
            satir("Firma Çek Borçları", sum((t for _a, t in cek["firma_cek"]), SIFIR), ayrinti=cek["firma_cek"]),
            satir("Firma Senet Borçları", sum((t for _a, t in cek["firma_senet"]), SIFIR),
                  ayrinti=cek["firma_senet"])]),
        grup("personel", "PERSONEL BORÇLARI", "Personel ara toplam", [
            satir("Personele Borçlar", sum((t for _a, t in cari["personel_borc"]), SIFIR),
                  ayrinti=cari["personel_borc"])]),
        grup("diger_borc", "DİĞER KISA VADELİ BORÇLAR", "Diğer borçlar ara toplam", [
            satir("Diğer Cari Borçlar", sum((t for _a, t in cari["diger"] if t < 0), SIFIR),
                  ayrinti=[x for x in cari["diger"] if x[1] < 0])]),
    ]
    sonuc = rapor_olustur(aktif_gruplar, pasif_gruplar)
    notlar.append("Kapsam dışı: KDV / vergi / SGK alacak-borçları ve sipariş avansları için ön muhasebede rapor "
                  "grubu eşlemesi yok; bu kalemler rapora alınmadı (sıfır sayılmadı).")
    notlar.append(
        "Kaynak: ön muhasebe (kasa/banka/POS/cari/stok/kredi planı/nakit avans/çek). "
        "Sınıf çerçevesi 1 (aktif) / 3 (pasif); 2 demirbaş stoktan hariç; 4 uzun vadeli kredi/avans payı "
        "not ile ayrılır. Muhasebe fişleri kaynak değildir; mizan eşitliği iddia edilmez. "
        "Rapor firma genelidir; şube filtresi yok."
    )
    # Net Stok Sayım Farkı: yalnız bilgi / izleme. Stok değeri sayım hareketlerini zaten içerdiğinden aktif/pasif
    # veya dönen sermaye toplamına EKLENMEZ (çift sayım yok).
    try:
        from database.stok_sayim_ozet_service import bilanco_ozeti

        sonuc["sayim_farki"] = bilanco_ozeti(d)
    except Exception as hata:  # noqa: BLE001 — sayım özeti bilançoyu bozmasın
        sonuc["sayim_farki"] = None
        notlar.append(f"Net Stok Sayım Farkı hesaplanamadı: {hata}")
    sonuc.update(tarih=d, yontem=yontem, notlar=notlar, eksikler=eksikler, sayac=sayac,
                 zaman=datetime.now(), sure_ms=int((time.perf_counter() - bas) * 1000))
    return sonuc


def disa_aktarim_satirlari(sonuc: dict) -> list[list[str]]:
    """Ekranla aynı sıra, ara toplamlar ve genel toplamlar (CSV / yazdırma)."""
    out = [["Dönen Sermaye Bilançosu", f"{sonuc['tarih']:%d.%m.%Y}", "", ""], ["Taraf", "Seviye", "Kalem", "Tutar TL"]]
    for taraf, ad, toplam_ad, toplam in ((AKTIF, "AKTİF", "AKTİF GENEL TOPLAMI", sonuc["aktif_toplam"]),
                                         (PASIF, "PASİF", "PASİF GENEL TOPLAMI", sonuc["pasif_toplam"])):
        for r in sonuc[taraf]:
            out.append([ad, r["seviye"], r["etiket"], "" if r["tutar"] is None else tutar_metni(r["tutar"])])
        out.append([ad, "genel_toplam", toplam_ad, tutar_metni(toplam)])
    sf = sonuc.get("sayim_farki")
    if sf:   # bilgi satırları sonuç satırından ÖNCE: son satır her zaman DÖNEN SERMAYE
        out.append(["", "bilgi", "Net Stok Sayım Farkı (toplama dahil DEĞİL — bilgi)", tutar_metni(sf["net_fark"], arti=True)])
        out.append(["", "bilgi", "  Fazla giriş toplamı", tutar_metni(sf["toplam_giris"])])
        out.append(["", "bilgi", "  Eksik çıkış toplamı", tutar_metni(sf["toplam_cikis"])])
        out.append(["", "bilgi", "  Manuel işlenmeyi bekleyen net", tutar_metni(sf["bekleyen_net"], arti=True)])
        m = sf.get("muhasebe")
        if m:
            out.append(["", "bilgi", "  Muhasebe Kaydı Bekleyen (net)", tutar_metni(m["bekleyen_net"], arti=True)])
            out.append(["", "bilgi", "  Gelir/Gider Olarak Sonuçlandırılan (net)",
                        tutar_metni(m["sonuclanan_net"], arti=True)])
            out.append(["", "bilgi", "  " + m["aciklama"], ""])
    out.append(["", "sonuc", "DÖNEN SERMAYE", tutar_metni(sonuc["donen_sermaye"])])
    return out
