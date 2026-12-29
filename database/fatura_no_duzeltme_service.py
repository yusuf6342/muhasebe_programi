"""Kayıtlı faturanın iç numarasını mali hareket üretmeden düzeltir."""
from __future__ import annotations

import importlib
import json
import pkgutil
import re
from datetime import datetime

from sqlalchemy import and_, func, inspect, or_, select, update
from sqlalchemy.exc import IntegrityError

from database import fatura_no_service as n
from database.alis_fatura_kimlik import sistem_no_anahtar
from database.database import Base

# Yalnız güncel belge bağlantıları. Denetim geçmişi, tedarikçi ve resmî belge
# numaraları değiştirilmez.
BAGLANTILAR = {
    "aktiviteler": ("kaynak_belge_no",),
    "alis_iade_faturasi_satirlari": ("onceki_fatura_no",),
    "alis_irsaliyesi_satirlari": ("fatura_belge_baglantisi",),
    "alis_siparisi_satirlari": ("fatura_belge_baglantisi",),
    "cari_haftalik_odeme_taksitleri": ("belge_no",),
    "cari_islemleri": ("belge_no",),
    "cari_kapatmalar": ("kaynak_belge_no", "hedef_belge_no"),
    "cari_risk_olaylari": ("belge_no",),
    "cari_satis_hareketleri": ("belge_no",),
    "cari_usd_karsiliklari": ("belge_no",),
    "cek_senet_evraklari": ("referans_belge_no",),
    "fatura_cari_odeme_paylari": ("belge_no",),
    "finans_evrak_kimlikleri": ("belge_no",),
    "finans_hareket_zamanlari": ("belge_no",),
    "finans_hareketleri": ("belge_no",),
    "fon_hareketleri": ("belge_no",),
    "fon_para_hareketleri": ("finans_belge_no",),
    "gelir_fisleri": ("bagli_belge_no",),
    "gider_fisleri": ("bagli_belge_no",),
    "hizmet_hareketleri": ("belge_no",),
    "konsinye_hareketler": ("belge_no",),
    "kredi_karti_odemeleri": ("belge_no",),
    "masraf_dagitim_satirlari": ("alis_fatura_no",),
    "masraf_dagitimlari": ("kaynak_no",),
    "muhasebe_belge_durumlari": ("belge_no",),
    "muhasebe_fis_satirlari": ("belge_no",),
    "muhasebe_fisleri": ("belge_no",),
    "muhasebe_kur_farki_kayitlari": ("kaynak_belge_no", "kapatma_belge_no"),
    "odeme_sozu_baglantilari": ("evrak_belge_no",),
    "odeme_sozu_faturalari": ("belge_no",),
    "personel_hesap_hareketleri": ("belge_no",),
    "pos_valor_kayitlari": ("belge_no",),
    "proje_belge_baglantilari": ("kaynak_no",),
    "sabit_gider_baglantilari": ("belge_no",),
    "satis_fatura_makbuz_baglari": ("fatura_no",),
    "satis_iade_faturasi_satirlari": ("onceki_fatura_no",),
    "satis_iade_odemeleri": ("belge_no",),
    "satis_irsaliyesi_satirlari": ("fatura_belge_baglantisi",),
    "satis_siparisi_satirlari": ("fatura_belge_baglantisi",),
    "stok_etiket_isleri": ("kaynak_belge_no",),
    "stok_fiyat_gecmisi": ("kaynak_fatura_no",),
    "stok_hareketleri": ("belge_no",),
    "stok_sayim_donusumleri": ("kaynak_no",),
}

DUZELTME_YETKILERI = {
    "alis": ("alis_fatura_duzenleme", "alis_duzenleme"),
    "satis": ("satis_duzenleme",),
    "hizmet": ("finans_duzenleme",),
}
CARI_TURLERI = {
    "alis": "alis_faturasi",
    "satis": "satis_faturasi",
    "hizmet": "hizmet_faturasi",
}


def _modeller():
    import database.models as modeller

    for bilgi in pkgutil.iter_modules(modeller.__path__):
        importlib.import_module(f"database.models.{bilgi.name}")
    import database.fatura_cari_tasima_service  # noqa: F401
    import database.finans_zaman_service  # noqa: F401


def _donustur(deger: str, eski: str, yeni: str) -> str | None:
    if deger == eski:
        return yeni
    for onek in ("FZO-", "KF-", "IPT-"):
        if deger == onek + eski:
            return onek + yeni
        bas = onek + eski + "-"
        if deger.startswith(bas) and re.fullmatch(r"[0-9]+(?:-[0-9]+)*", deger[len(bas):]):
            return onek + yeni + deger[len(onek + eski):]
    return None


def _kosul(kol, no):
    kosullar = [kol == no]
    for onek in ("FZO-", "KF-", "IPT-"):
        kosullar.append(kol == onek + no)
        bas = onek + no + "-"
        kacis = bas.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        kosullar.append(kol.like(kacis + "%", escape="\\"))
    return or_(*kosullar)


def kisitlama(session, tur: str, fatura) -> str | None:
    if fatura is None or getattr(fatura, "is_deleted", False):
        return "Fatura bulunamadı."
    if (getattr(fatura, "durum", None) or "") in ("İPTAL", "IPTAL"):
        return "İptal edilmiş faturanın kayıt numarası değiştirilemez."
    if getattr(fatura, "onaylandi", False):
        return "Onaylı faturanın kayıt numarası değiştirilemez. Önce onayı kaldırın."
    from database.muhasebe_service import kapali_donem_mi

    if kapali_donem_mi(session, fatura.fatura_tarihi):
        return "Faturanın bulunduğu dönem kapalı. Kayıt numarası değiştirilemez."
    return None


def _diger_belgeler(conn, mevcut_tablolar, tur, fid, no):
    from database.fatura_cari_tasima_service import _turler

    for ad, (m, alan) in _turler().items():
        t = m.__table__
        if t.name not in mevcut_tablolar:
            continue
        q = select(t.c.id).where(func.lower(func.trim(t.c[alan])) == sistem_no_anahtar(no))
        if ad == CARI_TURLERI[tur]:
            q = q.where(t.c.id != int(fid))
        bulunan = conn.execute(q.limit(1)).scalar()
        if bulunan is not None:
            return ad, int(bulunan)
    return None


def duzelt(tur: str, fatura_id: int, yeni_no: str, neden: str, *,
           beklenen_versiyon=None, beklenen_no=None, oturum=None):
    from database.access import yazma_zorunlu

    if tur not in DUZELTME_YETKILERI:
        raise ValueError("Bu belge türünün numarası burada değiştirilemez.")
    yazma_zorunlu(*DUZELTME_YETKILERI[tur])
    yeni = n.dogrula(yeni_no)
    neden = (neden or "").strip()
    if not neden:
        raise ValueError("Kayıtlı faturanın numarasını değiştirmek için gerekçe yazın.")

    from database.masraf_dagitim_service import MasrafDagitimService

    if tur == "alis":
        MasrafDagitimService.kilit_kontrol(alis_fatura_id=int(fatura_id))
    elif tur == "hizmet":
        MasrafDagitimService.kilit_kontrol(kaynak_id=int(fatura_id))

    _modeller()
    m = n.model(tur)
    try:
        with n._session() as s:
            conn = s.connection()
            n.kilit(conn, tur)
            q = select(m).where(m.id == int(fatura_id)).with_for_update()
            f = s.scalar(q)
            engel = kisitlama(s, tur, f)
            if engel:
                raise ValueError(engel)
            eski = f.fatura_no
            if beklenen_no is not None and eski != beklenen_no:
                raise ValueError("Faturanın numarası başka bir kullanıcı tarafından değiştirilmiş. Faturayı tekrar açın.")
            if beklenen_versiyon is not None and hasattr(f, "row_version"):
                if int(beklenen_versiyon) != int(f.row_version or 1):
                    raise ValueError(
                        "Bu fatura başka bir kullanıcı tarafından değiştirilmiş. Listeyi yenileyip tekrar açın."
                    )
            if yeni == eski:
                return n._servis(tur).getir(int(fatura_id))

            tablolar = set(inspect(conn).get_table_names())
            diger = _diger_belgeler(conn, tablolar, tur, f.id, eski)
            if diger:
                raise ValueError(
                    f"{eski} numarası başka bir belge türünde de kullanılıyor. "
                    "Bağlantılar karışmaması için numara değiştirilmedi."
                )
            diger = _diger_belgeler(conn, tablolar, tur, f.id, yeni)
            if diger:
                raise n.NumaraCakismasi(
                    f"{yeni} numarası başka bir belgede kayıtlı. Başka bir numara seçin.",
                    numara=yeni,
                    fatura_id=diger[1] if diger[0] == CARI_TURLERI[tur] else None,
                    tur=tur, elle=True,
                )
            r = n._rezerv(conn, tur, yeni)
            ayni = sistem_no_anahtar(yeni) == sistem_no_anahtar(eski)
            if r is not None and not ayni:
                kendi_rezervi = r["durum"] == "AKTIF" and oturum and r["oturum"] == str(oturum)
                kendi_eskisi = r["durum"] == "ESKI" and r["fatura_id"] == int(f.id)
                if not (kendi_rezervi or kendi_eskisi):
                    raise n.NumaraCakismasi(
                        f"{yeni} numarası başka bir formda ayrılmış veya daha önce kullanılmış. "
                        "Başka bir numara seçin.",
                        numara=yeni, tur=tur, elle=True,
                    )
            if not ayni and n._silinmis(conn, yeni):
                raise n.NumaraCakismasi(
                    f"{yeni} numarası silinmiş bir belgede kullanılmış. Başka bir numara seçin.",
                    numara=yeni, tur=tur, elle=True,
                )

            degisecek = []
            for tablo_adi, kolonlar in BAGLANTILAR.items():
                if tablo_adi not in tablolar:
                    continue
                t = Base.metadata.tables.get(tablo_adi)
                if t is None:
                    continue
                pk = list(t.primary_key.columns)
                if not pk:
                    raise ValueError(f"{tablo_adi} bağlantıları doğrulanamadı; numara değiştirilmedi.")
                for kolon in kolonlar:
                    if kolon not in t.c:
                        continue
                    kol = t.c[kolon]
                    filtre = []
                    if tablo_adi == "satis_fatura_makbuz_baglari":
                        if tur != "satis":
                            continue
                        filtre.append(t.c.fatura_id == int(f.id))
                    if tablo_adi in ("alis_irsaliyesi_satirlari", "alis_siparisi_satirlari") and tur != "alis":
                        continue
                    if tablo_adi in ("satis_irsaliyesi_satirlari", "satis_siparisi_satirlari") and tur != "satis":
                        continue
                    if tablo_adi == "alis_iade_faturasi_satirlari" and tur != "alis":
                        continue
                    if tablo_adi == "satis_iade_faturasi_satirlari" and tur != "satis":
                        continue
                    if tablo_adi == "proje_belge_baglantilari":
                        beklenen = {"alis": "alis_fatura", "satis": "satis_fatura", "hizmet": "hizmet_fatura"}[tur]
                        filtre.extend([
                            t.c.kaynak_tip == beklenen,
                            t.c.kaynak_id == str(int(f.id)),
                        ])

                    rows = conn.execute(
                        select(*pk, kol).where(_kosul(kol, eski), *filtre).with_for_update()
                    ).all()
                    if not ayni:
                        hedef = conn.execute(
                            select(kol).where(_kosul(kol, yeni)).limit(1)
                        ).first()
                        if hedef is not None:
                            raise ValueError(
                                f"{yeni} numarasına bağlı başka kayıtlar var ({tablo_adi}). "
                                "Numara değiştirilmedi; başka bir numara seçin."
                            )
                    for row in rows:
                        deger = row[len(pk)]
                        hedef_deger = _donustur(deger, eski, yeni)
                        if hedef_deger is None:
                            continue
                        uzunluk = getattr(kol.type, "length", None)
                        if uzunluk and len(hedef_deger) > uzunluk:
                            raise ValueError(
                                f"Yeni numara {tablo_adi} bağlantısı için çok uzun. Daha kısa bir numara seçin."
                            )
                        kimlik = and_(*[p == row[i] for i, p in enumerate(pk)])
                        degisecek.append((t, kol, kimlik, hedef_deger, tuple(row[i] for i in range(len(pk)))))

            # Başlık ve bağlı kayıtlar yalnız numara alanında güncellenir.
            ft = m.__table__
            baslik = {"fatura_no": yeni}
            if "row_version" in ft.c:
                baslik["row_version"] = int(f.row_version or 1) + 1
            conn.execute(update(ft).where(ft.c.id == int(f.id)).values(**baslik))

            iz = []
            for t, kol, kimlik, hedef_deger, kimlik_degeri in degisecek:
                sonuc = conn.execute(update(t).where(kimlik).values({kol.name: hedef_deger}))
                if sonuc.rowcount != 1:
                    raise ValueError("Bağlı belge bağlantısı güncellenemedi; işlem geri alındı.")
                iz.append({"tablo": t.name, "kolon": kol.name, "kimlik": list(kimlik_degeri)})

            simdi = datetime.now()
            uid, ad = n._kullanici()
            eski_r = n._rezerv(conn, tur, eski)
            if eski_r is None:
                conn.execute(n._R.insert().values(
                    belge_turu=tur, seri=n.numara_serisi(tur, eski), fatura_no=eski,
                    anahtar=sistem_no_anahtar(eski), durum="ESKI", fatura_id=int(f.id), zaman=simdi,
                ))
            else:
                conn.execute(update(n._R).where(n._R.c.id == eski_r["id"]).values(durum="ESKI", zaman=simdi))
            seri = n.numara_serisi(tur, yeni)
            if seri:
                n._ileri(conn, seri, int(n.sira_coz(seri, yeni)))
            yeni_r = n._rezerv(conn, tur, yeni)
            if yeni_r is None:
                conn.execute(n._R.insert().values(
                    belge_turu=tur, seri=seri, fatura_no=yeni, anahtar=sistem_no_anahtar(yeni),
                    durum="KULLANILDI", fatura_id=int(f.id), zaman=simdi,
                    kullanici=str(ad)[:120] if ad else None,
                ))
            else:
                conn.execute(update(n._R).where(n._R.c.id == yeni_r["id"]).values(
                    fatura_no=yeni, durum="KULLANILDI", fatura_id=int(f.id), zaman=simdi,
                ))
            conn.execute(n._D.insert().values(
                belge_turu=tur, fatura_id=int(f.id), eski_no=eski, yeni_no=yeni,
                kullanici_id=uid, kullanici=str(ad)[:120] if ad else None,
                zaman=simdi, neden=neden, baglantilar=json.dumps(iz, ensure_ascii=False, default=str),
            ))
            s.expire_all()
    except IntegrityError as exc:
        if n.ic_numara_hatasi(exc, tur):
            raise n.NumaraCakismasi(
                f"{yeni} numarası başka bir faturada kayıtlı. Başka bir numara seçin.",
                numara=yeni, tur=tur, elle=True,
            ) from exc
        n.log.exception("Fatura numarası düzeltilemedi")
        raise ValueError("Fatura numarası değiştirilemedi; işlem geri alındı.") from exc
    return n._servis(tur).getir(int(fatura_id))
