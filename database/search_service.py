"""Çoklu blok, sıra bağımsız arama — ortak servis.

Bloklar AND; her blok izinli alanlarda OR. Türkçe normalize + min 2 karakter.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from database.sqlite_funcs import tr_herhangi_icerir, tr_icerir
from database.turkce_normalize import arama_like_varyantlari, turkce_normalize  # noqa: F401


def _get_session():
    """Testlerin monkeypatch'i için her çağrıda database.database üzerinden alınır."""
    from database.database import get_session

    return get_session()

# Noktalama → boşluk (aramayı bozmayan ayırıcılar)
_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_WS_RE = re.compile(r"\s+")


def normalize_text(metin: str | None) -> str:
    """Türkçe karakter + harf büyüklüğü + boşluk/noktalama normalizasyonu."""
    if not metin:
        return ""
    # NFKC + noktalama ayırıcı
    s = unicodedata.normalize("NFKC", str(metin))
    s = _PUNCT_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    return turkce_normalize(s)


def tokenize_query(metin: str | None, *, min_len: int = 2) -> list[str]:
    """En az min_len karakterli bloklar; mükerrerler tekilleşir (normalize anahtarla)."""
    ham = (metin or "").strip()
    if not ham:
        return []
    # Noktalama → boşluk, fazla boşluk temizle
    s = unicodedata.normalize("NFKC", ham)
    s = _PUNCT_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    bloklar: list[str] = []
    gorulen: set[str] = set()
    for parca in s.split(" "):
        p = parca.strip()
        if len(p) < min_len:
            continue
        anahtar = normalize_text(p)
        if not anahtar or anahtar in gorulen:
            continue
        gorulen.add(anahtar)
        bloklar.append(p)
    return bloklar


def _alan_havuzu_stok(stok) -> str:
    """Normalize edilmiş birleşik alan metni (Python eşleşme)."""
    parcalar = [
        getattr(stok, "stok_kodu", None),
        getattr(stok, "stok_adi", None),
        getattr(stok, "barkod", None),
        getattr(stok, "marka", None),
        getattr(stok, "rapor_grubu", None),
        getattr(stok, "birim", None),
        getattr(stok, "aciklama", None),
        getattr(stok, "model", None),
        getattr(stok, "renk", None),
        getattr(stok, "raf_yeri", None),
    ]
    for b in getattr(stok, "barkodlar", None) or []:
        parcalar.append(getattr(b, "barkod", None))
    # Grup adları (yüklüyse)
    for attr in ("ana_grup", "tali_grup", "alt_grup"):
        g = getattr(stok, attr, None)
        if g is not None:
            parcalar.append(getattr(g, "ad", None) or getattr(g, "adi", None))
    return " ".join(normalize_text(p) for p in parcalar if p)


def _alan_havuzu_cari(cari) -> str:
    parcalar = [
        getattr(cari, "cari_kodu", None),
        getattr(cari, "unvan", None),
        getattr(cari, "telefon", None),
        getattr(cari, "telefon2", None),
        getattr(cari, "telefon3", None),
        getattr(cari, "whatsapp", None),
        getattr(cari, "vergi_numarasi", None),
        getattr(cari, "tc_kimlik", None),
        getattr(cari, "il", None),
        getattr(cari, "ilce", None),
        getattr(cari, "adres", None),
        getattr(cari, "il2", None),
        getattr(cari, "ilce2", None),
        getattr(cari, "adres2", None),
        getattr(cari, "il3", None),
        getattr(cari, "ilce3", None),
        getattr(cari, "adres3", None),
        getattr(cari, "email", None),
        getattr(cari, "musteri_grubu", None),
    ]
    return " ".join(normalize_text(p) for p in parcalar if p)


def kayit_bloklari_eslesir(havuz_norm: str, bloklar: list[str]) -> bool:
    """Tüm bloklar havuzda (AND)."""
    if not bloklar:
        return True
    for b in bloklar:
        nb = normalize_text(b)
        if not nb or nb not in havuz_norm:
            return False
    return True


def calculate_relevance(
    *,
    bloklar: list[str],
    kod: str = "",
    ad: str = "",
    barkod: str = "",
    ek_barkodlar: list[str] | None = None,
    havuz_norm: str = "",
    aktif: bool = True,
    stokta: bool | None = None,
) -> int:
    """Yüksek = daha iyi. Dokümandaki öncelik sırası."""
    if not bloklar:
        return 0
    q_birlesik = " ".join(bloklar)
    nq = normalize_text(q_birlesik)
    n_kod = normalize_text(kod)
    n_ad = normalize_text(ad)
    n_barkod = normalize_text(barkod)
    puan = 0
    # 1 Tam barkod
    if len(bloklar) == 1:
        b0 = normalize_text(bloklar[0])
        if b0 and (b0 == n_barkod or any(b0 == normalize_text(x) for x in (ek_barkodlar or []))):
            puan += 10_000
        # 2 Tam kod
        if b0 and b0 == n_kod:
            puan += 8_000
        # 3 Tam ad
        if b0 and b0 == n_ad:
            puan += 6_000
        # 4 Ad başlangıcı
        if b0 and n_ad.startswith(b0):
            puan += 4_000
    # 5 Tüm bloklar ad içinde
    if all(normalize_text(b) in n_ad for b in bloklar):
        puan += 2_000
    # 6 Farklı alanlarda (havuzda)
    if kayit_bloklari_eslesir(havuz_norm or n_ad, bloklar):
        puan += 500
    # 7 Aktif / stokta
    if aktif:
        puan += 50
    if stokta:
        puan += 30
    # 8 Alfabetik denge için küçük negatif yok — sıralamada ad kullanılır
    # Sorgu ile ad yakınlığı
    if nq and n_ad.startswith(nq):
        puan += 100
    return puan


def _blok_sql_kosullari_stok(blok: str):
    """Tek blok için parametreli OR alan koşulları."""
    from database.models.stok import StokBarkod, StokBirim, StokKarti

    alanlar = tr_herhangi_icerir(
        (
            StokKarti.stok_kodu,
            StokKarti.stok_adi,
            StokKarti.barkod,
            StokKarti.marka,
            StokKarti.rapor_grubu,
            StokKarti.birim,
            StokKarti.aciklama,
            StokKarti.model,
            StokKarti.renk,
            StokKarti.raf_yeri,
        ),
        blok,
    )
    barkod_alt = select(StokBarkod.stok_id).where(tr_icerir(StokBarkod.barkod, blok))
    birim_alt = select(StokBirim.stok_id).where(
        StokBirim.birim_barkod.is_not(None), tr_icerir(StokBirim.birim_barkod, blok)
    )
    return or_(alanlar, StokKarti.id.in_(barkod_alt), StokKarti.id.in_(birim_alt))


def stok_arama_kosullari(metin: str | None) -> list:
    """Bütün blokların AND koşulları. Aktiflik kapsamını çağıran ekler."""
    return [_blok_sql_kosullari_stok(b) for b in tokenize_query(metin)]


def _ek_barkod_haritasi(session, idler) -> dict[int, list[str]]:
    from database.models.stok import StokBarkod, StokBirim

    harita: dict[int, list[str]] = {}
    idler = list(idler)
    for i in range(0, len(idler), 900):
        parca = idler[i : i + 900]
        for sid, kod in session.execute(
            select(StokBarkod.stok_id, StokBarkod.barkod).where(StokBarkod.stok_id.in_(parca))
        ).all():
            harita.setdefault(int(sid), []).append(kod or "")
        for sid, kod in session.execute(
            select(StokBirim.stok_id, StokBirim.birim_barkod).where(
                StokBirim.stok_id.in_(parca), StokBirim.birim_barkod.is_not(None)
            )
        ).all():
            harita.setdefault(int(sid), []).append(kod or "")
    return harita


def _stoklu_idler(session, idler) -> set[int]:
    from database.models.stok import StokLotu

    sonuc: set[int] = set()
    idler = list(idler)
    for i in range(0, len(idler), 900):
        sonuc.update(
            int(x)
            for x in session.scalars(
                select(StokLotu.stok_id)
                .where(StokLotu.stok_id.in_(idler[i : i + 900]), StokLotu.kalan_miktar > 0)
                .distinct()
            ).all()
        )
    return sonuc


def stok_sirali_idler(session, kosullar, bloklar: list[str], *, tam_metin: str = "") -> list[int]:
    """Koşullara uyan bütün kartları ilgi sırasıyla döndürür; limit uygulanmaz."""
    from database.models.stok import StokKarti

    satirlar = session.execute(
        select(StokKarti.id, StokKarti.stok_kodu, StokKarti.stok_adi, StokKarti.barkod, StokKarti.aktif)
        .where(*kosullar)
    ).all()
    if not satirlar:
        return []
    idler = [int(r[0]) for r in satirlar]
    ek = _ek_barkod_haritasi(session, idler) if len(bloklar) == 1 else {}
    stoklu = _stoklu_idler(session, idler)
    tam = turkce_normalize((tam_metin or "").strip())
    havuz = " ".join(normalize_text(b) for b in bloklar)
    skorlu = []
    for sid, kod, ad, barkod, aktif in satirlar:
        sid = int(sid)
        ek_b = ek.get(sid, [])
        puan = calculate_relevance(
            bloklar=bloklar,
            kod=kod or "",
            ad=ad or "",
            barkod=barkod or "",
            ek_barkodlar=ek_b,
            havuz_norm=havuz,
            aktif=bool(aktif),
            stokta=sid in stoklu,
        )
        if tam and len(bloklar) > 1 and tam in (turkce_normalize(kod or ""), turkce_normalize(barkod or "")):
            puan += 8_000
        skorlu.append((-puan, (ad or "").casefold(), sid))
    skorlu.sort()
    return [sid for _, _, sid in skorlu]


def stoklari_sirayla_yukle(session, idler: list[int]) -> list:
    from database.models.stok import StokKarti

    if not idler:
        return []
    kartlar = {}
    for i in range(0, len(idler), 900):
        for k in session.scalars(
            select(StokKarti)
            .where(StokKarti.id.in_(idler[i : i + 900]))
            .options(
                selectinload(StokKarti.fiyatlar),
                selectinload(StokKarti.lotlar),
                selectinload(StokKarti.barkodlar),
            )
        ).all():
            kartlar[int(k.id)] = k
    return [kartlar[i] for i in idler if i in kartlar]


def _aktif_istenen(sadece_aktif: bool, aktif_durum: str | None) -> bool | None:
    """None: aktif ve pasif. True: yalnız aktif. False: yalnız pasif."""
    durum = (aktif_durum or "").strip().casefold()
    if durum in {"tumu", "hepsi", "*"}:
        return None
    if durum in {"aktif", "active"}:
        return True
    if durum in {"pasif", "passive"}:
        return False
    if sadece_aktif:
        return True
    return None


def _blok_sql_kosullari_cari(blok: str):
    from database.models.cari import Cari

    return tr_herhangi_icerir(
        (
            Cari.cari_kodu,
            Cari.unvan,
            Cari.telefon,
            Cari.telefon2,
            Cari.telefon3,
            Cari.whatsapp,
            Cari.vergi_numarasi,
            Cari.tc_kimlik,
            Cari.il,
            Cari.ilce,
            Cari.adres,
            Cari.email,
        ),
        blok,
    )


def _cari_relevance(
    *,
    bloklar: list[str],
    kod: str = "",
    unvan: str = "",
    telefon: str = "",
    vergi: str = "",
    havuz_norm: str = "",
) -> int:
    """Tam kod/telefon/vergi > kelime başı > alt metin."""
    if not bloklar:
        return 0
    n_kod = normalize_text(kod)
    n_unvan = normalize_text(unvan)
    n_tel = normalize_text(telefon)
    n_vergi = normalize_text(vergi)
    puan = 0
    if len(bloklar) == 1:
        b0 = normalize_text(bloklar[0])
        if b0 and b0 == n_kod:
            puan += 10_000
        if b0 and (b0 == n_tel or b0 == n_vergi):
            puan += 9_000
        if b0 and n_unvan.startswith(b0):
            puan += 4_000
        # Tam kelime / başlangıç
        for parca in n_unvan.split():
            if b0 and parca.startswith(b0):
                puan += 2_500
                break
    if all(normalize_text(b) in n_unvan for b in bloklar):
        puan += 2_000
    if kayit_bloklari_eslesir(havuz_norm or n_unvan, bloklar):
        puan += 500
    return puan


class SearchService:
    """Ortak arama API'si."""

    @staticmethod
    def normalize_text(metin: str | None) -> str:
        return normalize_text(metin)

    @staticmethod
    def tokenize_query(metin: str | None, *, min_len: int = 2) -> list[str]:
        return tokenize_query(metin, min_len=min_len)

    @staticmethod
    def search_stocks(
        arama: str = "",
        *,
        limit: int = 80,
        sadece_aktif: bool = True,
        sadece_stokta: bool = False,
        depo_ad: str | None = None,
        barkod_tam_once: bool = True,
        kapsam: str | None = None,
        offset: int = 0,
        ek_kosullar=(),
        tam_eslesme_kisayolu: bool = True,
    ) -> dict[str, Any]:
        """Stok çoklu blok arama.

        Dönüş: {urunler: [StokKarti], bloklar: [...], toplam: int, barkod_tam: bool}
        ``kapsam`` verilirse aktif/pasif/tumu uygulanır; verilmezse ``sadece_aktif`` geçerlidir.
        """
        from database.models.stok import Depo, StokBarkod, StokBirim, StokKarti, StokLotu
        from database.stok_kapsam import AKTIF, TUMU, kapsam_kosullari

        limit = max(1, min(int(limit or 80), 500))
        offset = max(0, int(offset or 0))
        ham = (arama or "").strip()
        bloklar = tokenize_query(ham)
        if not bloklar:
            return {
                "urunler": [],
                "bloklar": [],
                "toplam": 0,
                "barkod_tam": False,
                "mesaj": "En az 2 karakterli bir blok yazın." if ham else "",
            }
        if kapsam is None:
            kapsam = AKTIF if sadece_aktif else TUMU

        with _get_session() as session:
            temel = [*kapsam_kosullari(kapsam), *ek_kosullar]
            if sadece_stokta:
                stoklu = select(StokLotu.stok_id).where(StokLotu.kalan_miktar > 0)
                if depo_ad:
                    depo = session.scalar(select(Depo).where(Depo.ad == depo_ad.strip()))
                    if depo is not None:
                        stoklu = stoklu.where(StokLotu.depo_id == depo.id)
                temel.append(StokKarti.id.in_(stoklu.distinct()))

            # Tam barkod / tam kod. Aynı değer bir kartın barkodu, başka kartın kodu ise
            # iki kart da gösterilir; biri diğerini gizlemez.
            if tam_eslesme_kisayolu and (len(bloklar) == 1 or not _WS_RE.search(ham)):
                barkod_idleri: list[int] = []
                if barkod_tam_once:
                    barkod_idleri = [
                        int(x)
                        for x in session.scalars(
                            select(StokKarti.id)
                            .where(
                                *temel,
                                or_(
                                    StokKarti.barkod == ham,
                                    StokKarti.id.in_(select(StokBarkod.stok_id).where(StokBarkod.barkod == ham)),
                                    StokKarti.id.in_(
                                        select(StokBirim.stok_id).where(
                                            StokBirim.birim_barkod == ham, StokBirim.aktif.is_(True)
                                        )
                                    ),
                                ),
                            )
                            .order_by(StokKarti.id)
                        ).all()
                    ]
                kod_idleri = [
                    int(x)
                    for x in session.scalars(
                        select(StokKarti.id).where(*temel, StokKarti.stok_kodu == ham).order_by(StokKarti.id)
                    ).all()
                ]
                tam_idler = list(dict.fromkeys(barkod_idleri + kod_idleri))
                if tam_idler:
                    return {
                        "urunler": stoklari_sirayla_yukle(session, tam_idler[offset : offset + limit]),
                        "bloklar": bloklar,
                        "toplam": len(tam_idler),
                        "barkod_tam": bool(barkod_idleri) and len(tam_idler) == 1,
                        "tam_cakisma": len(tam_idler) > 1,
                        "mesaj": "",
                    }

            kosullar = [*temel, *(_blok_sql_kosullari_stok(b) for b in bloklar)]
            sirali = stok_sirali_idler(session, kosullar, bloklar, tam_metin=ham)
            urunler = stoklari_sirayla_yukle(session, sirali[offset : offset + limit])
            return {
                "urunler": urunler,
                "bloklar": bloklar,
                "toplam": len(sirali),
                "barkod_tam": False,
                "mesaj": ""
                if urunler
                else f"Bloklar eşleşmedi: {', '.join(bloklar)}",
            }

    @staticmethod
    def search_customers(
        arama: str = "",
        *,
        limit: int = 50,
        cari_turu: str | None = "EVRAK",
        sadece_aktif: bool = True,
        min_blok_len: int = 2,
        aktif_durum: str | None = None,
    ) -> list[dict[str, Any]]:
        """Cari çoklu blok arama. Dönüş: [{cari, kod, unvan}, ...]

        Varsayılan EVRAK: satış/alış belgelerinde tür kısıtı yok.
        Bloklar AND; her blok cari alanları VEYA yetkili alanlarında OR.
        Aynı cari tekilleşir.
        ``min_blok_len``: tek harfle açılan belge alanları için 1 verilebilir.
        """
        from database.cari_service import CariService
        from database.models.cari import Cari

        limit = max(1, min(int(limit or 50), 100))
        ham = (arama or "").strip()
        bloklar = tokenize_query(ham, min_len=max(1, int(min_blok_len or 2)))
        if not bloklar:
            return []
        istenen_aktif = _aktif_istenen(bool(sadece_aktif), aktif_durum)

        with _get_session() as session:
            # Tam kod / telefon / vergi (tek blok) — üstte
            if len(bloklar) == 1:
                kod = bloklar[0]
                tam = session.scalar(
                    select(Cari).where(
                        Cari.cari_kodu == kod,
                        or_(Cari.is_deleted.is_(False), Cari.is_deleted.is_(None)),
                    )
                )
                if tam is None:
                    tam = session.scalar(
                        select(Cari).where(
                            or_(
                                Cari.telefon == kod,
                                Cari.telefon2 == kod,
                                Cari.telefon3 == kod,
                                Cari.whatsapp == kod,
                                Cari.vergi_numarasi == kod,
                                Cari.tc_kimlik == kod,
                            ),
                            or_(Cari.is_deleted.is_(False), Cari.is_deleted.is_(None)),
                        )
                    )
                if tam is not None and (
                    istenen_aktif is None or bool(tam.aktif) is istenen_aktif
                ):
                        ok = True
                        if cari_turu:
                            # Tür filtresi: mevcut yardımcıyı kullan
                            q = select(Cari).where(Cari.id == tam.id)
                            q = CariService._cari_turu_filtresi(q, cari_turu)
                            ok = session.scalar(q) is not None
                        if ok:
                            return [
                                {
                                    "cari": tam,
                                    "kod": (tam.cari_kodu or "").strip(),
                                    "unvan": (tam.unvan or "").strip(),
                                }
                            ]

            # Her blok için (cari alan OR yetkili) → id kümeleri kesişimi (AND)
            try:
                from database.cari_yetkili_service import CariYetkiliService
            except Exception:
                CariYetkiliService = None  # type: ignore

            temel = [
                or_(Cari.is_deleted.is_(False), Cari.is_deleted.is_(None)),
            ]
            if istenen_aktif is True:
                temel.append(Cari.aktif.is_(True))
            elif istenen_aktif is False:
                temel.append(Cari.aktif.is_(False))

            id_kume: set[int] | None = None
            for blok in bloklar:
                q = select(Cari.id).where(*temel, _blok_sql_kosullari_cari(blok))
                if cari_turu:
                    q = CariService._cari_turu_filtresi(q, cari_turu)
                cari_ids = set(int(x) for x in session.scalars(q.limit(2000)).all())
                yetkili_ids: set[int] = set()
                if CariYetkiliService is not None:
                    try:
                        yetkili_ids = set(
                            int(i)
                            for i in CariYetkiliService.cari_ids_yetkili_arama([blok])
                        )
                    except Exception:
                        yetkili_ids = set()
                birlesik = cari_ids | yetkili_ids
                id_kume = birlesik if id_kume is None else (id_kume & birlesik)
                if not id_kume:
                    return []

            adaylar = list(
                session.scalars(
                    select(Cari)
                    .where(Cari.id.in_(list(id_kume)), *temel)
                    .order_by(Cari.unvan)
                    .limit(min(400, max(limit * 5, 100)))
                ).all()
            )
            if cari_turu and adaylar:
                # Tür filtresi (yetkili kaynağından gelen id'ler için)
                tur_q = select(Cari.id).where(Cari.id.in_([c.id for c in adaylar]))
                tur_q = CariService._cari_turu_filtresi(tur_q, cari_turu)
                izinli = set(int(x) for x in session.scalars(tur_q).all())
                adaylar = [c for c in adaylar if c.id in izinli]

            # Yetkili eşleşen id'ler (tüm bloklar yetkilide) — skor için
            yetkili_tam: set[int] = set()
            if CariYetkiliService is not None:
                try:
                    yetkili_tam = set(
                        int(i)
                        for i in CariYetkiliService.cari_ids_yetkili_arama(bloklar)
                    )
                except Exception:
                    yetkili_tam = set()

            skorlu: list[tuple[int, str, str, dict[str, Any]]] = []
            gorulen: set[int] = set()
            for cari in adaylar:
                if cari.id in gorulen:
                    continue
                gorulen.add(cari.id)
                havuz = _alan_havuzu_cari(cari)
                puan = _cari_relevance(
                    bloklar=bloklar,
                    kod=cari.cari_kodu or "",
                    unvan=cari.unvan or "",
                    telefon=cari.telefon or "",
                    vergi=cari.vergi_numarasi or "",
                    havuz_norm=havuz,
                )
                if cari.id in yetkili_tam:
                    puan += 300
                skorlu.append(
                    (
                        puan,
                        normalize_text(cari.unvan or ""),
                        normalize_text(cari.cari_kodu or ""),
                        {
                            "cari": cari,
                            "kod": (cari.cari_kodu or "").strip(),
                            "unvan": (cari.unvan or "").strip(),
                        },
                    )
                )

            skorlu.sort(key=lambda x: (-x[0], x[1], x[2]))
            return [x[3] for x in skorlu[:limit]]

    @staticmethod
    def search_suppliers(arama: str = "", *, limit: int = 50) -> list[dict[str, Any]]:
        # Alış belgeleri de tüm gerçek cari türlerini arar (müşteri kartı seçilebilir).
        return SearchService.search_customers(
            arama, limit=limit, cari_turu="EVRAK"
        )


# Geriye uyum takma adları
build_search_conditions = _blok_sql_kosullari_stok
