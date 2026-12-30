"""Mobil servis takibi: masaüstüyle aynı ortak servisi ve merkezi kaydı kullanır."""
from __future__ import annotations

import base64
import binascii
import re

from database import servis_takip_service as srv
from mobil import islem
from mobil.ortak import Hata, alanlar, kapsam, sayfalama, temiz

ISLEMLER = {"servis_kabul": ("kabul", srv.kabul_et), "servis_hareket": ("teslim", srv.hareket),
            "servis_guncelle": ("teslim", srv.guncelle), "servis_ek": ("teslim", None)}
MOBIL_GUNCEL = ("DURUM", "SONUC", "NOT", "TAKIP", "ILETISIM", "TEKLIF_BILDIR", "TEKLIF_KARAR")
YOK = object()


def _kapsamli():
    k = kapsam.get() or {}
    return any(k.get(a) is not None for a in ("subeler", "depolar"))


def _yazabilir(app):
    from mobil import alti
    return bool(app.yazma and alti.etkin(app)) and app.ayar.get("servis_yazma", True) is not False


def yetkiler(app) -> dict:
    gor = srv.izin("gor") and not _kapsamli()
    yaz = gor and _yazabilir(app)
    return {"gor": gor, "kabul": yaz and srv.izin("kabul"), "teslim": yaz and srv.izin("teslim")}


def _gerek(app, ad="gor"):
    if not yetkiler(app)[ad]:
        raise Hata(403, "yetkisiz", "Bu işlem için yetkiniz yok.")


def _cevir(fn, *a):
    try:
        return fn(*a)
    except srv.ServisHatasi as e:
        durum = {"bulunamadi": 404, "surum_cakismasi": 409, "anahtar_cakismasi": 409, "zincir": 409,
                 "benzer_kayit": 409}.get(e.kod, 422)
        raise Hata(durum, e.kod, str(e), temiz(e.detay)) from None


def _uygula(tur, v, ctx):
    if tur == "servis_ek":
        alanlar(v, {"id", "satir_id", "olay_id", "tur", "dosya_adi", "aciklama", "icerik"})
        try:
            icerik = base64.b64decode(v.get("icerik") or "", validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise Hata(400, "gecersiz", "Fotoğraf okunamadı.") from None
        if icerik[:3] != b"\xff\xd8\xff" and icerik[:8] != b"\x89PNG\r\n\x1a\n":
            raise Hata(422, "gecersiz", "Mobilden yalnız JPG veya PNG fotoğraf eklenebilir.")
        r = _cevir(srv.ek_ekle, {a: b for a, b in v.items() if a != "icerik"}, icerik, ctx["servis_anahtari"])
    else:
        if tur == "servis_guncelle" and v.get("tur") not in MOBIL_GUNCEL:
            raise Hata(403, "yetkisiz", "Bu işlem masaüstünden yapılır.")
        if tur == "servis_hareket" and (v.get("belge_id") or v.get("tur") in ("DEGISIM", "ISTISNA", "BULUNDU")):
            raise Hata(403, "yetkisiz", "Bu işlem masaüstünden yapılır.")
        if tur == "servis_kabul" and v.get("taslak_id"):
            raise Hata(400, "gecersiz", "Masaüstü taslağı mobilden kesinleştirilemez.")
        r = _cevir(ISLEMLER[tur][1], v, ctx["servis_anahtari"])
    return {**r, "tur": "servis", "belge_no": r.get("takip_no"), "islem": tur}


def rota(app, method, yol, q, body, o, u, f, eng):
    from mobil import alti
    m = re.fullmatch(r"islem/(servis_[a-z]+)(?:/([A-Za-z0-9_-]{16,80}))?", yol)
    if m and m[1] in ISLEMLER:
        tur = m[1]
        _gerek(app)
        if not srv.izin(ISLEMLER[tur][0]):
            raise Hata(403, "yetkisiz", "Bu işlem için yetkiniz yok.")
        if method == "GET" and m[2]:
            return islem.gorunum(islem.bul(eng, u["id"], f["id"], tur, m[2]) if islem.nesil(eng) else None)
        if method == "POST" and not m[2]:
            alanlar(body, {"anahtar", "veri", "nesil", "onceki_anahtar"})
            alti.yazma_kontrol(app, None)
            _gerek(app, ISLEMLER[tur][0])
            if islem.nesil(eng):
                srv.schema_hazirla(eng)
            with app.kaynak_baglami(o, f):
                r = islem.calistir(eng, kullanici=u["id"], firma=f["id"], cihaz=o["cihaz_id"], tur=tur,
                                   istek=body, hazirla=lambda v, c: v, uygula=lambda v, c: _uygula(tur, v, c),
                                   birlesik=True)
            app.revizyonlar.pop(("rev", f["id"]), None)
            app.denetle(o, f["id"], tur, r.get("durum"))
            return r
        return YOK
    if method != "GET" or not (yol == "servis" or yol.startswith("servis/")):
        return YOK
    _gerek(app)
    if yol == "servis":
        sayfa, adet = sayfalama(q)
        g = q.get("gorunum") or "acik"
        if g == "taslak":
            raise Hata(400, "gecersiz", "Görünüm geçersiz.")
        r = _cevir(srv.listele, {"gorunum": g, "q": q.get("q") or "", "bas": q.get("bas"), "son": q.get("son")},
                   sayfa, adet)
        for x in r["kayitlar"]:
            x["satir_kimligi"] = x["satir_id"]
        return r
    if yol == "servis/secenekler":
        s = srv.secenekler()
        s["yetki"] = {**yetkiler(app), "cari": srv.izin("cari"), "stok": srv.izin("stok")}
        s.update(durumlar=srv.ISLEM_DURUMLARI, sonuclar={a: b for a, b in srv.SONUCLAR.items() if a != "DEGISTI"},
                 garanti=srv.GARANTI, gorunumler={a: b for a, b in srv.GORUNUMLER.items() if a != "taslak"},
                 izinli={a: list(b) for a, b in srv._IZINLI.items() if a not in ("DEGISIM", "ISTISNA", "BULUNDU")},
                 roller=srv._PERSONEL_ROL)
        return s
    if yol == "servis/cari":
        return {"kayitlar": srv.cari_ara(q.get("q") or "", 20)}
    if yol == "servis/stok":
        return {"kayitlar": srv.stok_ara(q.get("q") or "", 20)}
    if yol == "servis/etiket":
        kid, sid = _cevir(srv.etiket_coz, q.get("kod"))
        return {"id": kid, "satir_id": sid}
    m = re.fullmatch(r"servis/(\d{1,10})", yol)
    if m:
        k = _cevir(srv.getir, int(m[1]))
        if k["durum"] == "TASLAK":
            raise Hata(404, "bulunamadi", "Servis kaydı bulunamadı.")
        return k
    m = re.fullmatch(r"servis/(\d{1,10})/ek/(\d{1,10})", yol)
    if m:
        from mobil.sunucu import Ikili
        e = _cevir(srv.ek_getir, int(m[1]), int(m[2]))
        return Ikili(e["icerik"], e["mime"], e["dosya_adi"])
    return YOK
