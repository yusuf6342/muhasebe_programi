"""Stok kartı kullanım kontrolü, hareketsiz kartta ana birim değişikliği ve kalıcı silme."""
from __future__ import annotations

import copy
import hashlib
import json
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import delete, select, text
from sqlalchemy.exc import SQLAlchemyError

from database.access import yazma_zorunlu, yetki_zorunlu
from database.database import company_db, get_session
from database.models.stok import StokKarti
from database.session_manager import oturum
from database import stok_kart_kilit as kilit

LOG = logging.getLogger(__name__)

HAREKET = "hareket"
BAG = "bag"

# tablo: (etiket, tür, kimlik kolonları, kod kolonları, başlık bağlantısı)
# başlık: (satırdaki fk, başlık tablosu, no kolonu, tarih kolonu, açma türü)
KAYNAKLAR = {
    "stok_hareketleri": ("Stok hareketi", HAREKET, ("stok_id",), (), None),
    "stok_lotlari": ("FIFO / lot kaydı", HAREKET, ("stok_id",), (), None),
    "alis_faturasi_satirlari": ("Alış faturası", BAG, (), ("urun_kodu",),
                                ("fatura_id", "alis_faturalari", "fatura_no", "fatura_tarihi", "alis_fatura")),
    "alis_iade_faturasi_satirlari": ("Alış iade faturası", BAG, (), ("urun_kodu",),
                                     ("iade_id", "alis_iade_faturalari", "iade_no", "iade_tarihi", "alis_iade")),
    "alis_irsaliyesi_satirlari": ("Alış irsaliyesi", BAG, (), ("urun_kodu",),
                                  ("irsaliye_id", "alis_irsaliyeleri", "irsaliye_no", "irsaliye_tarihi", "alis_irsaliye")),
    "alis_siparisi_satirlari": ("Alış siparişi", BAG, (), ("urun_kodu",),
                                ("siparis_id", "alis_siparisleri", "siparis_no", "siparis_tarihi", "alis_siparis")),
    "satis_faturasi_satirlari": ("Satış faturası", BAG, (), ("urun_kodu",),
                                 ("fatura_id", "satis_faturalari", "fatura_no", "fatura_tarihi", "satis_fatura")),
    "satis_iade_faturasi_satirlari": ("Satış iade faturası", BAG, (), ("urun_kodu",),
                                      ("iade_id", "satis_iade_faturalari", "iade_no", "iade_tarihi", "satis_iade")),
    "satis_irsaliyesi_satirlari": ("Satış irsaliyesi", BAG, (), ("urun_kodu",),
                                   ("irsaliye_id", "satis_irsaliyeleri", "irsaliye_no", "irsaliye_tarihi", "satis_irsaliye")),
    "satis_siparisi_satirlari": ("Satış siparişi", BAG, ("product_id",), ("urun_kodu",),
                                 ("siparis_id", "satis_siparisleri", "siparis_no", "siparis_tarihi", "satis_siparis")),
    "satis_teklifi_satirlari": ("Satış teklifi", BAG, ("product_id", "converted_product_id"), ("urun_kodu",),
                                ("teklif_id", "satis_teklifleri", "teklif_no", "teklif_tarihi", "teklif")),
    "satin_alma_talep_satirlari": ("Satın alma talebi", BAG, ("stok_id",), ("urun_kodu",),
                                   ("talep_id", "satin_alma_talepleri", "talep_no", "talep_tarihi", "talep")),
    "tedarikci_teklif_satirlari": ("Tedarikçi teklifi", BAG, (), ("urun_kodu",),
                                   ("teklif_id", "tedarikci_teklifleri", "teklif_no", "teklif_tarihi", None)),
    "depo_transfer_fisi_satirlari": ("Depo transfer fişi", HAREKET, (), ("urun_kodu",),
                                     ("fis_id", "depo_transfer_fisleri", "fis_no", "fis_tarihi", None)),
    "stok_sayim_satirlari": ("Stok sayım fişi", BAG, ("stok_id",), (),
                             ("fis_id", "stok_sayim_fisleri", "fis_no", "fis_tarihi", "stok_sayim")),
    "konsinye_teslim_satirlari": ("Konsinye belgesi", BAG, ("stok_id",), ("stok_kodu",),
                                  ("teslim_id", "konsinye_teslimler", "belge_no", "belge_tarihi", None)),
    "konsinye_satis_tahsisleri": ("Konsinye satış tahsisi", BAG, ("stok_id",), (),
                                  ("satis_fatura_id", "satis_faturalari", "fatura_no", "fatura_tarihi", "satis_fatura")),
    "satis_lot_tahsisleri": ("Satış lot tahsisi", BAG, ("stok_id",), (),
                             ("fatura_id", "satis_faturalari", "fatura_no", "fatura_tarihi", "satis_fatura")),
    "sarf_tuketim_satirlari": ("Sarf tüketim fişi", BAG, ("stok_id",), ("stok_kodu",),
                               ("fis_id", "sarf_tuketim_fisleri", "fis_no", "fis_tarihi", "sarf_tuketim")),
    "stok_paket_bilesenleri": ("Paket tanımı", BAG, ("paket_stok_id", "bilesen_stok_id"), (),
                               ("paket_stok_id", "stok_kartlari", "stok_kodu", "olusturma_tarihi", None)),
    "stok_paket_uretimleri": ("Paket üretimi", HAREKET, ("paket_stok_id",), (), None),
    "uretim_receteler": ("Üretim reçetesi", BAG, ("mamul_stok_id",), ("mamul_stok_kodu",), None),
    "uretim_recete_satirlari": ("Üretim reçetesi malzemesi", BAG, ("malzeme_stok_id",), ("malzeme_stok_kodu",),
                                ("recete_id", "uretim_receteler", "recete_kodu", "created_at", None)),
    "uretim_emirleri": ("Üretim emri", BAG, ("mamul_stok_id",), ("mamul_stok_kodu",), None),
    "uretim_emri_plan_satirlari": ("Üretim emri planı", BAG, ("malzeme_stok_id",), ("malzeme_stok_kodu",),
                                   ("emir_id", "uretim_emirleri", "emir_no", "tarih", None)),
    "uretim_rezervasyonlar": ("Üretim rezervasyonu", BAG, (), ("malzeme_stok_kodu",),
                              ("emir_id", "uretim_emirleri", "emir_no", "tarih", None)),
    "uretim_sarf_satirlari": ("Üretim sarf fişi", HAREKET, ("malzeme_stok_id",), ("malzeme_stok_kodu",),
                              ("fis_id", "uretim_sarf_fisleri", "fis_no", "tarih", None)),
    "uretim_mamul_girisleri": ("Mamul girişi", HAREKET, ("mamul_stok_id",), ("mamul_stok_kodu",), None),
    "hizli_satis_bekleyen_satirlari": ("Bekleyen hızlı satış", BAG, ("stok_id",), ("stok_kodu",),
                                       ("bekleyen_id", "hizli_satis_bekleyenler", "etiket", "olusturma_tarihi", None)),
    "masraf_dagitim_satirlari": ("Masraf dağıtımı", HAREKET, (), ("urun_kodu",),
                                 ("dagitim_id", "masraf_dagitimlari", "dagitim_no", "dagitim_tarihi", None)),
    "fon_hareketleri": ("Fon hareketi", HAREKET, ("stok_id",), ("urun_kodu",), None),
    "fon_belge_oranlari": ("Belge fon oranı", BAG, ("stok_id",), (), None),
    "stok_lot_barkodlari": ("Lot barkodu", HAREKET, ("stok_id",), (), None),
    "stok_etiket_is_satirlari": ("Etiket baskı işi", BAG, ("stok_id",), (),
                                 ("is_id", "stok_etiket_isleri", "kaynak_belge_no", "olusturma_tarihi", None)),
    "invoice_import_lines": ("Fatura aktarım taslağı", BAG, ("stok_id",), ("stok_kodu",),
                             ("draft_id", "invoice_import_drafts", "belge_no", "belge_tarihi", None)),
    "sorulan_urun_adaylari": ("Sorulan ürün kaydı", BAG, ("stok_id",), (), None),
    # Kod yalnız kabul anı görüntüsüdür; bağ stok kimliğiyle kurulur.
    "servis_satirlari": ("Servis takibi", BAG, ("stok_id",), (),
                         ("kabul_id", "servis_kabulleri", "takip_no", "kabul_tarihi", "servis_takip")),
}

# Miktar anlamını değiştirmeyen, yalnız kalıcı silmeyi engelleyen bağlar.
YALNIZ_SILME = {"sorulan_urun_adaylari"}

# Yalnız bu karta ait teknik alt kayıtlar; silme sırası.
ALT_KAYITLAR = (
    ("stok_barkodlari", "stok_id", "Barkod"),
    ("stok_birimleri", "stok_id", "Alternatif birim"),
    ("stok_fiyatlari", "stok_id", "Fiyat"),
    ("stok_fiyat_gecmisi", "stok_id", "Fiyat geçmişi"),
    ("stok_resimleri", "stok_id", "Resim bağlantısı"),
    ("stok_fon_oranlari", "stok_id", "Fon oranı"),
    ("fon_oran_gecmisi", "stok_id", "Fon oranı geçmişi"),
    ("stok_standart_maliyetleri", "stok_id", "Standart maliyet"),
    ("stok_uyari_ayarlari", "stok_id", "Stok uyarı ayarı"),
    ("stok_uyari_bekleyenler", "stok_id", "Uyarı değerlendirme kuyruğu"),
    ("stok_ihtiyaclari", "stok_id", "İhtiyaç özeti"),
    ("hizli_satis_hizli_urunler", "stok_id", "Hızlı satış kısayolu"),
    ("stok_grup_toplu_islem_satirlari", "stok_id", "Toplu grup işlemi günlüğü"),
    ("product_match_rules", "stok_id", "Aktarım eşleştirme kuralı"),
    ("tedarikci_fiyatlari", "urun_kodu", "Tedarikçi fiyatı"),
)
_YOKSAY = {"stok_kartlari", "stok_kart_islemleri", "invoice_scan_messages", "kabul_yazma_test"}
_ALT = {t for t, _, _ in ALT_KAYITLAR}


class StokKartiSilinmis(ValueError):
    pass


class StokKullanimHatasi(ValueError):
    pass


class StokEngelHatasi(ValueError):
    def __init__(self, mesaj: str, engeller: list[dict]):
        super().__init__(mesaj)
        self.engeller = engeller


class BirimOnayGerekli(ValueError):
    pass


def _anahtar(b) -> str:
    return kilit._anahtar(b)


def _d(v, varsayilan=None):
    if v in (None, ""):
        return varsayilan
    if isinstance(v, Decimal):
        return v
    try:
        return Decimal(str(v).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return varsayilan


def _m(v: Decimal) -> str:
    s = format(v, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _q(ad: str) -> str:
    return '"' + ad.replace('"', '""') + '"'


def firma_kapsami() -> tuple:
    eng = company_db.engine
    url = eng.url.render_as_string(hide_password=True) if eng is not None else ""
    return (oturum.company_id, url)


def kapsam_dogrula(kapsam) -> None:
    if kapsam is not None and tuple(kapsam) != firma_kapsami():
        raise ValueError("Bu stok kartı başka bir firma oturumunda açılmış. Kartı güncel firmada yeniden açın.")


def kart_surumu(stok) -> str:
    """Kartın ve alt kayıtlarının sürüm izi."""
    def satir(o, haric=()):
        out = []
        for c in o.__table__.columns:
            if c.name in haric:
                continue
            v = getattr(o, c.name, None)
            if isinstance(v, Decimal):
                v = _m(v)
            out.append((c.name, None if v is None else str(v)))
        return out

    veri = [satir(stok)]
    for iliski in ("fiyatlar", "birimler", "barkodlar"):
        kayitlar = getattr(stok, iliski, None) or []
        if iliski == "fiyatlar":
            # Alış fiyatı belgelerden hesaplanır ve kart kaydında güncel değer korunur.
            kayitlar = [x for x in kayitlar if x.fiyat_adi != "ALIŞ FİYATI"]
        parca = sorted((satir(x, ("id",)) for x in kayitlar), key=repr)
        veri.append(parca)
    return hashlib.sha256(repr(veri).encode("utf-8")).hexdigest()


def surum_dogrula(stok, beklenen) -> None:
    if beklenen and kart_surumu(stok) != beklenen:
        raise ValueError("Stok kartı başka bir kullanıcı veya pencere tarafından değiştirildi. "
                         "Değişiklik kaydedilmedi; kartı kapatıp yeniden açın.")


def _sema(session) -> dict[str, set[str]]:
    conn = session.connection()
    sema: dict[str, set[str]] = {}
    if conn.dialect.name == "postgresql":
        rows = conn.execute(text(
            "SELECT c.relname, string_agg(a.attname, chr(31)) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
            "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') GROUP BY c.relname"))
        for t, c in rows:
            sema[t] = set(c.split("\x1f"))
    else:
        rows = conn.execute(text(
            "SELECT m.name, p.name FROM sqlite_master m JOIN pragma_table_info(m.name) p "
            "WHERE m.type='table' AND m.name NOT LIKE 'sqlite_%'"))
        for t, c in rows:
            sema.setdefault(t, set()).add(c)
    return sema


def _tarih(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str) and v:
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return v
    return None


def _kosul(kolonlar, ids, kods, sid, kod):
    parca, p = [], {}
    for i, c in enumerate(ids):
        if c in kolonlar:
            parca.append(f"s.{_q(c)} = :sid")
            p["sid"] = sid
    for c in kods:
        if c in kolonlar and kod:
            parca.append(f"s.{_q(c)} = :kod")
            p["kod"] = kod
    return " OR ".join(parca), p


def _kaynak_tara(session, sema, tablo, tanim, sid, kod, limit=5) -> list[dict]:
    etiket, tur, ids, kods, bas = tanim
    kol = sema[tablo]
    kosul, p = _kosul(kol, ids, kods, sid, kod)
    if not kosul:
        return []
    adet = session.execute(text(f"SELECT COUNT(*) FROM {_q(tablo)} s WHERE {kosul}"), p).scalar() or 0
    if not adet:
        return []
    sonuc = []
    if bas and bas[0] in kol and bas[1] in sema:
        fk, bt, no, tr, ac = bas
        bk = sema[bt]
        alan = lambda c: f"b.{_q(c)}" if c in bk else "NULL"
        rows = session.execute(text(
            f"SELECT DISTINCT b.id, {alan(no)}, {alan(tr)}, {alan('durum')} FROM {_q(tablo)} s "
            f"LEFT JOIN {_q(bt)} b ON b.id = s.{_q(fk)} WHERE {kosul} ORDER BY b.id DESC LIMIT {limit}"), p).all()
        for bid, bno, btr, durum in rows:
            sonuc.append({"tablo": tablo, "tur": tur, "etiket": etiket, "no": str(bno or (f"#{bid}" if bid else "")),
                          "tarih": _tarih(btr), "durum": str(durum or ""), "ac": ac if bid else None,
                          "kimlik": bid, "adet": int(adet)})
        return sonuc
    no_k = next((c for c in ("belge_no", "fis_no", "emir_no", "recete_kodu", "lot_no", "barkod", "urun_adi",
                             "belge_id") if c in kol), None)
    tr_k = next((c for c in ("tarih", "giris_tarihi", "uretim_tarihi", "olusturma_tarihi", "created_at", "zaman")
                 if c in kol), None)
    ek = "hareket_turu" if "hareket_turu" in kol else ("durum" if "durum" in kol else None)
    sec = ", ".join(f"s.{_q(c)}" if c else "NULL" for c in ("id" if "id" in kol else None, no_k, tr_k, ek))
    sira = " ORDER BY s.id DESC" if "id" in kol else ""
    for rid, rno, rtr, rek in session.execute(
            text(f"SELECT {sec} FROM {_q(tablo)} s WHERE {kosul}{sira} LIMIT {limit}"), p).all():
        e = etiket
        durum = str(rek or "")
        ac = None
        if tablo == "stok_hareketleri":
            e = f"Stok hareketi ({rek})" if rek else etiket
            durum = ""
            ac = "hareket"
        sonuc.append({"tablo": tablo, "tur": tur, "etiket": e, "no": str(rno or (f"#{rid}" if rid else "")),
                      "tarih": _tarih(rtr), "durum": durum, "ac": ac, "kimlik": rid, "adet": int(adet)})
    return sonuc


def _bilinmeyenler(sema):
    for t, kol in sema.items():
        if t in KAYNAKLAR or t in _ALT or t in _YOKSAY:
            continue
        ids = tuple(c for c in kol if c in ("stok_id", "stok_karti_id", "stok_kart_id") or c.endswith("_stok_id"))
        kods = tuple(c for c in kol if c in ("urun_kodu", "stok_kodu"))
        if ids or kods:
            yield t, (f"Bağlı kayıt ({t})", BAG, ids, kods, None)


def kullanim(session, stok) -> dict:
    """Kartın bütün geçmişteki kullanımını tarih/depo/şube filtresi olmadan tarar."""
    sid, kod = int(stok.id), (stok.stok_kodu or "").strip()
    try:
        sema = _sema(session)
        engeller: list[dict] = []
        kaynaklar = [(t, tanim) for t, tanim in list(KAYNAKLAR.items()) + list(_bilinmeyenler(sema)) if t in sema]
        parcalar, p = [], {"sid": sid, "kod": kod}
        for i, (t, tanim) in enumerate(kaynaklar):
            kosul, _p = _kosul(sema[t], tanim[2], tanim[3], sid, kod)
            if kosul:
                parcalar.append(f"SELECT {i} WHERE EXISTS (SELECT 1 FROM {_q(t)} s WHERE {kosul})")
        dolu = set(session.execute(text(" UNION ALL ".join(parcalar)), p).scalars()) if parcalar else set()
        for i, (t, tanim) in enumerate(kaynaklar):
            if i in dolu:
                engeller.extend(_kaynak_tara(session, sema, t, tanim, sid, kod))
        if "devir_eslesmeler" in sema:
            rows = session.execute(text(
                "SELECT e.id, e.kaynak_id, d.is_no, d.acilis_tarihi, e.durum FROM devir_eslesmeler e "
                "LEFT JOIN devir_isleri d ON d.id = e.is_id "
                "WHERE (e.kaynak_tip LIKE 'stok%' AND (e.kaynak_id = :s OR e.kaynak_id LIKE :p)) "
                "OR (e.hedef_tip = 'ayni_envanter' AND e.hedef_id LIKE :p) LIMIT 5"),
                {"s": str(sid), "p": f"{sid}:%"}).all()
            for rid, _, no, tr, durum in rows:
                engeller.append({"tablo": "devir_eslesmeler", "tur": HAREKET, "etiket": "Devir kaydı",
                                 "no": str(no or f"#{rid}"), "tarih": _tarih(tr), "durum": str(durum or ""),
                                 "ac": None, "kimlik": rid, "adet": len(rows)})
        if "muhasebe_fisleri" in sema:
            rows = session.execute(text(
                "SELECT id, fis_no, fis_tarihi, durum FROM muhasebe_fisleri "
                "WHERE kaynak_turu IN ('stok_karti', 'stok_kartlari') AND kaynak_id = :sid LIMIT 5"),
                {"sid": sid}).all()
            for rid, no, tr, durum in rows:
                engeller.append({"tablo": "muhasebe_fisleri", "tur": HAREKET, "etiket": "Muhasebe fişi",
                                 "no": str(no), "tarih": _tarih(tr), "durum": str(durum or ""),
                                 "ac": None, "kimlik": rid, "adet": len(rows)})
        if {"stok_ihtiyaclari", "stok_ihtiyac_siparis_baglari"} <= set(sema):
            rows = session.execute(text(
                "SELECT b.siparis_id, b.olusturma_tarihi FROM stok_ihtiyac_siparis_baglari b "
                "JOIN stok_ihtiyaclari i ON i.id = b.ihtiyac_id WHERE i.stok_id = :sid LIMIT 5"), {"sid": sid}).all()
            for spid, tr in rows:
                engeller.append({"tablo": "stok_ihtiyac_siparis_baglari", "tur": BAG,
                                 "etiket": "İhtiyaç – alış siparişi bağı", "no": f"#{spid}", "tarih": _tarih(tr),
                                 "durum": "", "ac": "alis_siparis", "kimlik": spid, "adet": len(rows)})
        K = StokKarti.__table__
        for rid, rkod in session.execute(select(K.c.id, K.c.stok_kodu).where(K.c.birlestirildi_hedef_id == sid).limit(5)):
            engeller.append({"tablo": "stok_kartlari", "tur": BAG, "etiket": "Birleştirilmiş stok kartı",
                             "no": rkod, "tarih": None, "durum": "", "ac": None, "kimlik": rid, "adet": 1})
        if stok.birlestirildi_hedef_id:
            engeller.append({"tablo": "stok_kartlari", "tur": BAG, "etiket": "Stok birleştirme kaydı",
                             "no": f"#{stok.birlestirildi_hedef_id}", "tarih": None, "durum": "", "ac": None,
                             "kimlik": stok.birlestirildi_hedef_id, "adet": 1})
        alt = {}
        altlar = [(t, c, e) for t, c, e in ALT_KAYITLAR if t in sema and c in sema[t]]
        if altlar:
            sorgu = " UNION ALL ".join(
                f"SELECT {i}, COUNT(*) FROM {_q(t)} WHERE {_q(c)} = {':sid' if c == 'stok_id' else ':kod'}"
                for i, (t, c, _e) in enumerate(altlar))
            sayim = dict(session.execute(text(sorgu), {"sid": sid, "kod": kod}).all())
            for i, (_t, _c, etiket) in enumerate(altlar):
                if sayim.get(i):
                    alt[etiket] = int(sayim[i])
    except SQLAlchemyError as hata:
        LOG.exception("Stok kullanım kontrolü")
        raise StokKullanimHatasi("Stok kartının kullanım geçmişi okunamadı. İşlem yapılmadı.") from hata
    birim_engel = [e for e in engeller if e["tablo"] not in YALNIZ_SILME]
    return {
        "stok_id": sid, "stok_kodu": kod, "stok_adi": stok.stok_adi, "birim": stok.birim,
        "aktif": bool(stok.aktif),
        "hareketler": [e for e in engeller if e["tur"] == HAREKET],
        "baglar": [e for e in engeller if e["tur"] == BAG],
        "alt_kayitlar": alt,
        "birim_engelleri": birim_engel,
        "silme_engelleri": engeller,
        "birim_degisebilir": not birim_engel,
        "silinebilir": not engeller,
    }


def engel_metni(e: dict) -> str:
    tr = e.get("tarih")
    tr = tr.strftime("%d.%m.%Y") if isinstance(tr, date) else (tr or "")
    parca = [e["etiket"], e.get("no") or "", tr]
    s = " · ".join(p for p in parca if p)
    return f"{s} ({e['durum']})" if e.get("durum") else s


def _engel_hatasi(baslik: str, engeller: list[dict]) -> StokEngelHatasi:
    satirlar = [f"• {engel_metni(e)}" for e in engeller[:8]]
    if len(engeller) > 8:
        satirlar.append(f"… ve {len(engeller) - 8} kayıt daha")
    return StokEngelHatasi(baslik + "\n" + "\n".join(satirlar), engeller)


def kart_durumu(stok_id: int) -> dict:
    from database.stok_service import StokService

    yetki_zorunlu("stok_goruntuleme", "goruntuleme", "stok_duzenleme", "silme")
    with get_session() as s:
        stok = StokService._stok_yukle(s, stok_id=int(stok_id), kart_acilis=True)
        if stok is None or stok.is_deleted:
            raise StokKartiSilinmis("Bu stok kartı silinmiş.")
        sonuc = kullanim(s, stok)
        sonuc["surum"] = kart_surumu(stok)
        sonuc["ekler"] = _ek_tanimlar(s, stok)
        return sonuc


def kart_var_mi(stok_id: int) -> bool:
    with get_session() as s:
        return s.scalar(select(StokKarti.id).where(StokKarti.id == int(stok_id))) is not None


# ----------------------------------------------------------------------------- ana birim
def _ek_tanimlar(session, stok) -> list[dict]:
    sema = _sema(session)
    sid, kod = int(stok.id), stok.stok_kodu
    ekler = []
    if "tedarikci_fiyatlari" in sema:
        for r in session.execute(text("SELECT id, birim, birim_fiyat FROM tedarikci_fiyatlari WHERE urun_kodu=:k"),
                                 {"k": kod}):
            ekler.append({"tablo": "tedarikci_fiyatlari", "id": r[0], "etiket": f"Tedarikçi fiyatı ({r[1]})",
                          "birim": r[1], "tutar": _d(r[2])})
    if "stok_standart_maliyetleri" in sema:
        for r in session.execute(text("SELECT id, birim_maliyet FROM stok_standart_maliyetleri WHERE stok_id=:i"),
                                 {"i": sid}):
            ekler.append({"tablo": "stok_standart_maliyetleri", "id": r[0], "etiket": "Standart maliyet",
                          "birim": stok.birim, "tutar": _d(r[1])})
    if "product_match_rules" in sema:
        for r in session.execute(text("SELECT id, birim_carpan FROM product_match_rules WHERE stok_id=:i"), {"i": sid}):
            ekler.append({"tablo": "product_match_rules", "id": r[0], "etiket": "Aktarım eşleştirme katsayısı",
                          "birim": stok.birim, "tutar": _d(r[1])})
    if "stok_uyari_ayarlari" in sema:
        for r in session.execute(text(
                "SELECT id, alim_birimi, minimum, hedef, paket_kati FROM stok_uyari_ayarlari WHERE stok_id=:i"),
                {"i": sid}):
            if r[1] or any(_d(x, Decimal(0)) for x in r[2:]):
                ekler.append({"tablo": "stok_uyari_ayarlari", "id": r[0], "etiket": "Stok uyarı ayarı",
                              "birim": r[1] or stok.birim, "tutar": None})
    if "hizli_satis_hizli_urunler" in sema:
        for r in session.execute(text(
                "SELECT id, varsayilan_birim FROM hizli_satis_hizli_urunler WHERE stok_id=:i"), {"i": sid}):
            if r[1]:
                ekler.append({"tablo": "hizli_satis_hizli_urunler", "id": r[0], "etiket": "Hızlı satış kısayolu",
                              "birim": r[1], "tutar": None})
    return ekler


def _ad(b) -> str:
    return str((b.get("birim_adi") or b.get("birim") or "") if isinstance(b, dict) else b[0]).strip()


def _dict(b, ana) -> dict:
    if isinstance(b, dict):
        return copy.deepcopy(b)
    return {"birim_adi": b[0], "carpan": b[1] if len(b) > 1 else "1",
            "referans_birim": b[2] if len(b) > 2 else ana, "aktif": True}


def _ana_kayit(ad: str) -> dict:
    return {"birim_adi": ad, "carpan": "1", "aktif": True, "alis_kullanilabilir": True, "satis_kullanilabilir": True}


def _bagli(b: dict, ana: str, carpan: Decimal) -> dict:
    c = carpan.quantize(Decimal("0.000001"))
    if c <= 0:
        raise ValueError(f"«{_ad(b)}» için hesaplanan katsayı çok küçük. Bu birimi kaldırın veya düzeltin.")
    b.update(carpan=_m(c), referans_birim=ana, referans_carpan=_m(c),
             ifade_kaynak="", ifade_hedef="", ifade_carpan="")
    return b


def birim_plani(eski: str, yeni: str, birimler, barkodlar=(), fiyatlar=None, ekler=()) -> dict:
    """Ana birim değişikliğinin etkisini çıkarır; hiçbir şeyi değiştirmez."""
    from database.stok_service import birim_temel_carpan_haritasi

    eski, yeni = " ".join(str(eski or "").split()), " ".join(str(yeni or "").split())
    if not yeni:
        raise ValueError("Ana birim boş olamaz.")
    if len(yeni) > 20:
        raise ValueError("Ana birim adı en fazla 20 karakter olabilir.")
    liste = [_dict(b, eski) for b in (birimler or []) if _ad(b)]
    altlar = [b for b in liste if _anahtar(_ad(b)) != _anahtar(eski)]
    try:
        harita = {_anahtar(k): v for k, v in birim_temel_carpan_haritasi(altlar, eski).items()}
    except ValueError:
        harita = {}
    hedef = next((b for b in altlar if _anahtar(_ad(b)) == _anahtar(yeni)), None)
    oran = harita.get(_anahtar(yeni)) if hedef is not None and hedef.get("aktif", True) else None
    fiyat = {k: _d(v) for k, v in (fiyatlar or {}).items() if _d(v, Decimal(0))}
    bk_fiyat = [b for b in (barkodlar or []) if _d(b.get("fiyat"), Decimal(0))]
    hedef_fiyat = {}
    if hedef is not None and not str(hedef.get("fiyat_modu") or "manuel").startswith("oto"):
        adaylar = dict(hedef.get("satis_fiyatlari") or {})
        adaylar["ALIŞ FİYATI"] = hedef.get("alis_fiyati")
        hedef_fiyat = {k: _d(v) for k, v in adaylar.items() if _d(v, Decimal(0))}
    return {
        "eski": eski, "yeni": _ad(hedef) if hedef is not None else yeni, "altlar": altlar,
        "harita": harita, "oran": oran, "fiyatlar": fiyat, "barkod_fiyatlari": bk_fiyat, "ekler": list(ekler),
        "hedef_fiyatlari": hedef_fiyat, "hedef_barkod": str((hedef or {}).get("birim_barkod") or "").strip(),
        "basit": not (altlar or fiyat or bk_fiyat or ekler),
    }


def plani_uygula(plan: dict, barkodlar=(), *, katsayilar=None, fiyat_modu: str = "koru") -> dict:
    """Kullanıcının seçimine göre yeni birim, barkod ve fiyat listesini üretir.

    katsayilar: {birim adı: yeni katsayı | None (kaldır)}. Doğrulanmış ilişkide boş bırakılabilir.
    """
    eski, yeni, oran = plan["eski"], plan["yeni"], plan["oran"]
    secim = {_anahtar(k): v for k, v in (katsayilar or {}).items()}
    yeni_liste = [_ana_kayit(yeni)]
    if oran:
        eski_kayit = _bagli({"birim_adi": eski, "aktif": True, "alis_kullanilabilir": True,
                             "satis_kullanilabilir": True}, yeni, Decimal(1) / oran)
        if fiyat_modu == "donustur":
            from database.stok_service import SATIS_FIYAT_ADLARI

            eski_kayit["fiyat_modu"] = "manuel"
            eski_kayit["satis_fiyatlari"] = {k: _m(v) for k, v in plan["fiyatlar"].items() if k in SATIS_FIYAT_ADLARI}
            if "ALIŞ FİYATI" in plan["fiyatlar"]:
                eski_kayit["alis_fiyati"] = _m(plan["fiyatlar"]["ALIŞ FİYATI"])
        if _anahtar(eski) in secim:
            v = secim[_anahtar(eski)]
            if v is not None:
                yeni_liste.append(_bagli(eski_kayit, yeni, _pozitif(v, eski)))
        else:
            yeni_liste.append(eski_kayit)
    for b in plan["altlar"]:
        ad = _ad(b)
        k = _anahtar(ad)
        if k == _anahtar(yeni):
            continue
        b = copy.deepcopy(b)
        if k in secim:
            v = secim[k]
            if v is None:
                continue
            c = _pozitif(v, ad)
        elif oran and k in plan["harita"]:
            c = plan["harita"][k] / oran
        else:
            raise ValueError(f"«{ad}» için 1 {ad} = kaç {yeni} olduğunu girin veya birimi kaldırın.")
        yeni_liste.append(_bagli(b, yeni, c))
    gecerli = {_anahtar(_ad(b)) for b in yeni_liste}
    carpan = oran if (fiyat_modu == "donustur" and oran) else Decimal(1)
    if fiyat_modu == "donustur" and not oran:
        raise ValueError("Doğrulanmış dönüşüm olmadan fiyatlar dönüştürülemez.")
    yeni_bk = []
    for bk in barkodlar or []:
        bk = dict(bk)
        b = bk.get("birim") or eski
        if not str(bk.get("barkod") or "").strip():
            if _anahtar(b) not in gecerli:
                bk["birim"] = yeni
        elif _anahtar(b) not in gecerli:
            if _anahtar(b) != _anahtar(eski):
                raise ValueError(f"{bk.get('barkod')} barkodu kaldırılan «{b}» birimine bağlı. "
                                 "Önce barkodun birimini değiştirin veya bu birimi koruyun.")
            bk["birim"] = yeni
            f = _d(bk.get("fiyat"), Decimal(0))
            if f and carpan != 1:
                bk["fiyat"] = _m((f * carpan).quantize(Decimal("0.0001")))
        yeni_bk.append(bk)
    hb = plan.get("hedef_barkod")
    if hb and not any(str(b.get("barkod") or "").strip() == hb for b in yeni_bk):
        yeni_bk.append({"barkod": hb, "birim": yeni, "fiyat_adi": "", "fiyat": "0", "aciklama": ""})
    fiyatlar = {k: (v * carpan).quantize(Decimal("0.0001")) for k, v in plan["fiyatlar"].items()}
    if fiyat_modu == "donustur":
        fiyatlar.update(plan.get("hedef_fiyatlari") or {})
    return {"birimler": yeni_liste, "barkodlar": yeni_bk, "fiyatlar": fiyatlar,
            "onay": {"eski": eski, "yeni": yeni, "fiyat_modu": fiyat_modu,
                     "oran": _m(oran) if oran else None}}


def _pozitif(v, ad) -> Decimal:
    c = _d(v)
    if c is None or c <= 0:
        raise ValueError(f"«{ad}» katsayısı sıfırdan büyük olmalıdır.")
    return c


def _harita(stok) -> dict[str, str]:
    h = {_anahtar(stok.birim): "1"}
    for b in stok.birimler or []:
        if b.aktif:
            h[_anahtar(b.birim_adi)] = _m(Decimal(str(b.carpan)))
    return h


def birim_degisimi_hazirla(session, stok, yeni: str, birimler, barkodlar, fiyatlar, onay, *, aktarim=False):
    """Kilitli kart üzerinde ana birim değişikliğini doğrular ve tutarlı alt kayıtları döner."""
    from database.stok_service import StokService, birim_temel_carpan_haritasi

    eski = (stok.birim or "").strip()
    yeni = " ".join(str(yeni or "").split())
    if len(yeni) > 20:
        raise ValueError("Ana birim adı en fazla 20 karakter olabilir.")
    durum = kullanim(session, stok)
    if not durum["birim_degisebilir"]:
        raise _engel_hatasi(f"{stok.stok_kodu} kartının ana birimi değiştirilemez. Kart şu kayıtlarda kullanılıyor:",
                            durum["birim_engelleri"])
    db_birim = StokService.birimleri_dict_listesi(stok)
    db_bk = [{"barkod": b.barkod, "birim": b.birim, "fiyat_adi": b.fiyat_adi or "", "fiyat": str(b.fiyat),
              "aciklama": b.aciklama or ""} for b in stok.barkodlar]
    db_fiyat = {f.fiyat_adi: f.tutar for f in stok.fiyatlar}
    ekler = _ek_tanimlar(session, stok)
    plan = birim_plani(eski, yeni, db_birim, db_bk, db_fiyat, ekler)
    onayli = bool(onay) and _anahtar(onay.get("eski")) == _anahtar(eski) and _anahtar(onay.get("yeni")) == _anahtar(yeni)
    if not plan["basit"] and not onayli and not aktarim:
        raise BirimOnayGerekli(
            f"Ana birim «{eski}» → «{yeni}» değişikliği karttaki alternatif birim, fiyat veya diğer tanımları "
            "etkiliyor. Bu tanımların yeni birime göre nasıl kalacağını onaylayın.")
    if birimler is None:
        if plan["altlar"]:
            raise BirimOnayGerekli("Alternatif birimleri olan kartın ana birimi yalnız Stok Kartı ekranından "
                                   "değiştirilebilir.")
        birimler = [_ana_kayit(yeni)]
    liste = [_dict(b, yeni) for b in birimler if _ad(b)]
    altlar = []
    for b in liste:
        if _anahtar(_ad(b)) == _anahtar(yeni):
            if _d(b.get("carpan"), Decimal(1)) != 1:
                raise ValueError("Ana birim dönüşüm katsayısı 1 olmalıdır.")
            continue
        altlar.append(b)
    gecerli = {_anahtar(yeni)} | {_anahtar(_ad(b)) for b in altlar}
    for b in altlar:
        for alan in ("referans_birim", "ifade_kaynak", "ifade_hedef"):
            v = b.get(alan)
            if v and _anahtar(v) not in gecerli:
                raise ValueError(f"«{_ad(b)}» birimi artık tanımlı olmayan «{v}» birimine bağlı. "
                                 f"Katsayıyı «{yeni}» birimine göre düzeltin veya birimi kaldırın.")
        if _anahtar(_ad(b)) == _anahtar(eski) and not onayli and not aktarim:
            raise BirimOnayGerekli(f"Eski ana birim «{eski}» alternatif birim olarak kalacaksa onaylayın.")
    birim_temel_carpan_haritasi(altlar, yeni)
    kaynak_bk = db_bk if barkodlar is None else barkodlar
    yeni_bk = []
    for bk in kaynak_bk:
        bk = dict(bk)
        b = (bk.get("birim") or yeni).strip()
        if _anahtar(b) not in gecerli and str(bk.get("barkod") or "").strip():
            if _anahtar(b) == _anahtar(eski) and (plan["basit"] or aktarim or not _d(bk.get("fiyat"), Decimal(0))):
                bk["birim"] = yeni
            else:
                raise ValueError(f"{bk.get('barkod')} barkodu tanımlı olmayan «{b}» birimine bağlı.")
        yeni_bk.append(bk)
    bilgi = {"eski": eski, "yeni": yeni, "eski_harita": _harita(stok), "gecerli": gecerli,
             "onay": onay if onayli else None, "oran": plan["oran"]}
    return [_ana_kayit(yeni), *altlar], (yeni_bk if (barkodlar is not None or yeni_bk) else None), bilgi


def birim_degisimi_tamamla(session, stok, bilgi: dict) -> None:
    eski, yeni, gecerli = bilgi["eski"], bilgi["yeni"], bilgi["gecerli"]
    for alan in ("varsayilan_goruntuleme_birim", "varsayilan_alis_birim", "varsayilan_satis_birim"):
        v = getattr(stok, alan)
        if v and _anahtar(v) not in gecerli:
            setattr(stok, alan, yeni)
    onay = bilgi.get("onay") or {}
    oran = bilgi.get("oran")
    donustur = bool(oran) and onay.get("fiyat_modu") == "donustur"
    sema = _sema(session)
    sid, kod = int(stok.id), stok.stok_kodu

    def tasinan(b):
        return yeni if (not b or _anahtar(b) not in gecerli) else b

    if "tedarikci_fiyatlari" in sema:
        for rid, b, f in session.execute(text("SELECT id, birim, birim_fiyat FROM tedarikci_fiyatlari WHERE urun_kodu=:k"),
                                         {"k": kod}).all():
            nb = tasinan(b)
            if nb != b:
                nf = (_d(f, Decimal(0)) * oran).quantize(Decimal("0.0001")) if donustur else f
                session.execute(text("UPDATE tedarikci_fiyatlari SET birim=:b, birim_fiyat=:f WHERE id=:i"),
                                {"b": nb, "f": str(nf) if nf is not None else None, "i": rid})
    if donustur and "stok_standart_maliyetleri" in sema:
        for rid, f in session.execute(text("SELECT id, birim_maliyet FROM stok_standart_maliyetleri WHERE stok_id=:i"),
                                      {"i": sid}).all():
            session.execute(text("UPDATE stok_standart_maliyetleri SET birim_maliyet=:f WHERE id=:i"),
                            {"f": str((_d(f, Decimal(0)) * oran).quantize(Decimal("0.0001"))), "i": rid})
    if donustur and "product_match_rules" in sema:
        for rid, c in session.execute(text("SELECT id, birim_carpan FROM product_match_rules WHERE stok_id=:i"),
                                      {"i": sid}).all():
            session.execute(text("UPDATE product_match_rules SET birim_carpan=:c WHERE id=:i"),
                            {"c": str((_d(c, Decimal(1)) / oran).quantize(Decimal("0.000001"))), "i": rid})
    if "stok_uyari_ayarlari" in sema:
        for rid, b, mn, hd, pk in session.execute(text(
                "SELECT id, alim_birimi, minimum, hedef, paket_kati FROM stok_uyari_ayarlari WHERE stok_id=:i"),
                {"i": sid}).all():
            nb = tasinan(b) if b else b
            deger = [(_d(x) / oran).quantize(Decimal("0.0001")) if (donustur and x is not None) else x
                     for x in (mn, hd, pk)]
            if nb != b or donustur:
                session.execute(text("UPDATE stok_uyari_ayarlari SET alim_birimi=:b, minimum=:m, hedef=:h, "
                                     "paket_kati=:p WHERE id=:i"),
                                {"b": nb, "m": None if deger[0] is None else str(deger[0]),
                                 "h": None if deger[1] is None else str(deger[1]),
                                 "p": None if deger[2] is None else str(deger[2]), "i": rid})
    if "hizli_satis_hizli_urunler" in sema:
        for rid, b in session.execute(text(
                "SELECT id, varsayilan_birim FROM hizli_satis_hizli_urunler WHERE stok_id=:i"), {"i": sid}).all():
            if b and tasinan(b) != b:
                session.execute(text("UPDATE hizli_satis_hizli_urunler SET varsayilan_birim=:b WHERE id=:i"),
                                {"b": yeni, "i": rid})
    _islem_yaz(session, stok, kilit.ISLEM_BIRIM, eski=eski, yeni=yeni, detay={"eski": bilgi["eski_harita"]})


def _islem_yaz(session, stok, islem, *, eski=None, yeni=None, detay=None) -> None:
    conn = session.connection()
    if not kilit.tablo_var(conn):
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(29122028)"))
        kilit.ISLEM.create(conn, checkfirst=True)
    conn.execute(kilit.ISLEM.insert().values(
        stok_id=int(stok.id), stok_kodu=stok.stok_kodu, stok_adi=stok.stok_adi or "", islem=islem,
        eski_birim=eski, yeni_birim=yeni, detay_json=json.dumps(detay or {}, ensure_ascii=False, default=str),
        firma_id=oturum.company_id, kullanici=oturum.kullanici_adi or oturum.ad_soyad, zaman=datetime.now()))


def kod_baglarini_tasi(session, eski_kod: str, yeni_kod: str) -> None:
    """Karta ait, kodla bağlı fiyat tanımlarını yeni koda taşır."""
    if not eski_kod or eski_kod == yeni_kod:
        return
    from sqlalchemy import inspect as sa_inspect

    if sa_inspect(session.connection()).has_table("tedarikci_fiyatlari"):
        session.execute(text("UPDATE tedarikci_fiyatlari SET urun_kodu=:y WHERE urun_kodu=:e"),
                        {"y": yeni_kod, "e": eski_kod})


# ----------------------------------------------------------------------------- kalıcı silme
def kalici_sil(stok_id: int, *, surum: str | None = None, kapsam=None) -> dict:
    from database.deleted_record_service import (
        ENTITY_STOK, AuditDeleteService, _company_id, _orm_to_dict, _user_meta, compute_integrity_hash, dumps_safe)
    from database.models.deleted_record import DeletedRecordLog
    from database.stok_service import StokService
    from database.user_audit import audit_document

    yazma_zorunlu("silme", mesaj="Stok kartını kalıcı silme yetkiniz yok.")
    kapsam_dogrula(kapsam)
    AuditDeleteService.schema_hazirla()
    sid = int(stok_id)
    try:
        with get_session() as s:
            if kilit.kart_kilitle(s, sid) is None:
                raise StokKartiSilinmis("Bu stok kartı zaten silinmiş.")
            stok = StokService._stok_yukle(s, stok_id=sid)
            if stok is None or stok.is_deleted:
                raise StokKartiSilinmis("Bu stok kartı zaten silinmiş.")
            surum_dogrula(stok, surum)
            durum = kullanim(s, stok)
            if not durum["silinebilir"]:
                raise _engel_hatasi(f"{stok.stok_kodu} — {stok.stok_adi} kalıcı silinemez. Kart şu kayıtlarda kullanılıyor:",
                                    durum["silme_engelleri"])
            kod, ad = stok.stok_kodu, stok.stok_adi
            resimler = [r.dosya_yolu for r in stok.resimler if r.dosya_yolu]
            sema = _sema(s)
            if "hizli_satis_hizli_urunler" in sema:
                resimler += [r for r in s.execute(text(
                    "SELECT gorsel_yolu FROM hizli_satis_hizli_urunler WHERE stok_id=:i"), {"i": sid}).scalars() if r]
            anlik = {"entity": _orm_to_dict(stok), "alt_kayitlar": durum["alt_kayitlar"]}
            snap = dumps_safe(anlik)
            uid, uname = _user_meta()
            cid = _company_id()
            simdi = datetime.now()
            neden = "Hareketsiz stok kartı kalıcı silindi"
            log = DeletedRecordLog(
                company_id=cid, module="stok", entity_type=ENTITY_STOK, record_id=str(sid), record_code=kod,
                record_title=ad, deletion_type="hard", deletion_reason=neden, is_critical=False, can_restore=False,
                deleted_at=simdi, deleted_by_user_id=uid, deleted_by_username=uname, snapshot_json=snap,
                related_records_json=dumps_safe(durum["alt_kayitlar"]),
                stock_impact_json=dumps_safe({"stok_id": sid, "stok_kodu": kod, "action": "hard_delete"}),
                restore_status="none")
            log.integrity_hash = compute_integrity_hash(
                company_id=cid, entity_type=ENTITY_STOK, record_id=str(sid), deleted_at=simdi,
                snapshot_json=snap, deletion_reason=neden, deleted_by_user_id=uid)
            s.add(log)
            _islem_yaz(s, stok, kilit.ISLEM_SIL, eski=stok.birim, detay={"alt_kayitlar": durum["alt_kayitlar"]})
            s.flush()
            s.expunge_all()
            if "stok_ihtiyaclari" in sema and "stok_ihtiyac_gecmisi" in sema:
                s.execute(text("DELETE FROM stok_ihtiyac_gecmisi WHERE ihtiyac_id IN "
                               "(SELECT id FROM stok_ihtiyaclari WHERE stok_id=:i)"), {"i": sid})
            for t, c, _e in ALT_KAYITLAR:
                if t in sema and c in sema[t]:
                    s.execute(text(f"DELETE FROM {_q(t)} WHERE {_q(c)} = :v"), {"v": sid if c == "stok_id" else kod})
            K = StokKarti.__table__
            n = s.execute(delete(K).where(K.c.id == sid)).rowcount
            if n != 1:
                raise ValueError("Stok kartı silinemedi; işlem geri alındı.")
            kalan_resim = _kullanilan_resimler(s, sema, resimler)
    except SQLAlchemyError as hata:
        LOG.exception("Stok kartı kalıcı silme")
        raise ValueError("Stok kartı silinemedi; beklenmeyen bir bağımlılık veya veritabanı hatası oluştu. "
                         "Hiçbir değişiklik yapılmadı.") from hata
    StokService.liste_surumunu_artir()
    audit_document("stok_kalici_sil", modul="stok", kayit_id=str(sid), belge_no=kod,
                   eski={"stok_id": sid, "stok_kodu": kod, "stok_adi": ad},
                   yeni={"islem": "kalici_sil", "stok_id": sid, "stok_kodu": kod, "stok_adi": ad,
                         "firma_id": cid, "firma_kodu": getattr(oturum, "firma_kodu", None),
                         "kullanici": uname, "zaman": simdi.isoformat(timespec="seconds")})
    _resimleri_temizle([r for r in resimler if r not in kalan_resim])
    return {"stok_id": sid, "stok_kodu": kod, "stok_adi": ad}


def _kullanilan_resimler(s, sema, yollar) -> set[str]:
    if not yollar:
        return set()
    kullanilan: set[str] = set()
    for t, kol in sema.items():
        for c in kol & {"dosya_yolu", "gorsel_yolu", "resim_yolu", "onizleme_yolu", "fotograf_yolu"}:
            for y in set(yollar) - kullanilan:
                if s.execute(text(f"SELECT 1 FROM {_q(t)} WHERE {_q(c)} = :y LIMIT 1"), {"y": y}).first():
                    kullanilan.add(y)
    return kullanilan


def _resimleri_temizle(yollar) -> None:
    from database.stok_service import RESIM_KLASORU

    kok = Path(RESIM_KLASORU).resolve()
    for y in set(yollar):
        try:
            p = Path(y).resolve()
            if kok in p.parents and p.is_file():
                p.unlink()
        except OSError:
            LOG.warning("Stok resmi temizlenemedi: %s", y)


def pasife_al(stok_id: int, *, kapsam=None) -> None:
    yazma_zorunlu("stok_duzenleme")
    kapsam_dogrula(kapsam)
    with get_session() as s:
        stok = kilit.kart_kilitle(s, int(stok_id))
        if stok is None or stok.is_deleted:
            raise StokKartiSilinmis("Bu stok kartı silinmiş.")
        stok.aktif = False
