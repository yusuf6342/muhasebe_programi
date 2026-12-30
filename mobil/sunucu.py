"""Cin Muhasebe mobil HTTPS API."""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import re
import secrets
import sqlite3
import ssl
import struct
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from sqlalchemy import event, select, text
from sqlalchemy.orm import sessionmaker

from database import database as db
from database.session_manager import oturum
from mobil import MIN_ISTEMCI, SURUM, API_SURUM, islem, okuma, pdf, yazma
from mobil.baglanti import hata_turu, havuzu_yenile, motoru_dayanikli_yap, veritabani_hatasi_mi
from mobil.ortak import (
    Hata, YETKILER, alanlar, bugun, gerekli, izin, json_metin, kapsam, kimlik,
    metin, simdi,
)

LOG = logging.getLogger("mobil")
KOK = Path(__file__).resolve().parents[1]
WEB = Path(__file__).resolve().parent / "web"
ERISIM_SURESI = 600
YENILEME_SURESI = 7 * 24 * 3600


def _h(v: str) -> str:
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def totp(gizli: str, adim: int | None = None) -> str:
    adim = int(time.time() // 30) if adim is None else adim
    anahtar = base64.b32decode(gizli.upper() + "=" * (-len(gizli) % 8))
    d = hmac.new(anahtar, struct.pack(">Q", adim), hashlib.sha1).digest()
    o = d[-1] & 15
    n = (struct.unpack(">I", d[o:o + 4])[0] & 0x7FFFFFFF) % 1000000
    return f"{n:06d}"


def salt_okunur_yap(engine) -> None:
    def baglan(conn, _):
        cur = conn.cursor()
        try:
            if engine.dialect.name == "postgresql":
                cur.execute("SET default_transaction_read_only = on")
            elif engine.dialect.name == "sqlite":
                cur.execute("PRAGMA query_only = ON")
        finally:
            cur.close()
        if engine.dialect.name == "postgresql":
            conn.commit()

    event.listen(engine, "connect", baglan)
    engine.dispose()


class Uygulama:
    def __init__(self, ayar: dict, sistem_engine, firma_engine_ac):
        import importlib
        import pkgutil
        import database.models as modeller

        for bilgi in pkgutil.iter_modules(modeller.__path__):
            importlib.import_module(f"database.models.{bilgi.name}")
        from sqlalchemy.orm import configure_mappers

        configure_mappers()
        self.ayar = ayar
        self.ortam = str(ayar.get("ortam_kimligi") or "")
        if not self.ortam:
            raise ValueError("ortam_kimligi gerekli.")
        self.test = ayar.get("ortam") == "test"
        self.yazma = bool(ayar.get("yazma", False))
        self.durum_dir = Path(ayar["durum_klasoru"])
        self.durum_dir.mkdir(parents=True, exist_ok=True)
        motoru_dayanikli_yap(sistem_engine)
        self.sistem = sistem_engine
        self.Sistem = sessionmaker(bind=sistem_engine, autoflush=False, expire_on_commit=False)
        db.system_engine = sistem_engine
        db.SystemSessionLocal = self.Sistem
        self.firma_engine_ac = firma_engine_ac
        self.motorlar = {}
        self.kilit = threading.RLock()
        self.aktif_firma = None
        self.son_hata = None
        self.baslangic = simdi().isoformat()
        self.revizyonlar = {}
        self.sqlite = self.durum_dir / "mobil_oturum.db"
        with self._db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS oturumlar(
              id TEXT PRIMARY KEY, kullanici_id INTEGER NOT NULL, cihaz_id TEXT NOT NULL,
              cihaz_ad TEXT, erisim TEXT UNIQUE, yenileme TEXT UNIQUE,
              erisim_son REAL, yenileme_son REAL, parola_izi TEXT, mfa INTEGER DEFAULT 0,
              iptal INTEGER DEFAULT 0, olusturma TEXT, son_kullanim TEXT, izin_izi TEXT);
            CREATE TABLE IF NOT EXISTS eski_yenilemeler(iz TEXT PRIMARY KEY, oturum_id TEXT);
            CREATE TABLE IF NOT EXISTS engelli_cihazlar(cihaz_id TEXT PRIMARY KEY, zaman TEXT);
            CREATE TABLE IF NOT EXISTS istemciler(
              no INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
              cihaz_id TEXT UNIQUE NOT NULL, takma_ad TEXT, kayit TEXT NOT NULL,
              kaydeden_id INTEGER, guncelleyen_id INTEGER, guncelleme TEXT);
            CREATE TABLE IF NOT EXISTS denemeler(anahtar TEXT, zaman REAL);
            CREATE TABLE IF NOT EXISTS eslestirme(iz TEXT PRIMARY KEY, son REAL);
            CREATE TABLE IF NOT EXISTS mfa(kullanici_id INTEGER PRIMARY KEY, gizli TEXT, son_adim INTEGER);
            CREATE TABLE IF NOT EXISTS denetim(
              id INTEGER PRIMARY KEY AUTOINCREMENT, zaman TEXT, kullanici_id INTEGER,
              firma_id INTEGER, cihaz TEXT, islem TEXT, sonuc TEXT);
            """)

    @contextmanager
    def _db(self):
        c = sqlite3.connect(self.sqlite, timeout=30)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def _fernet(self):
        from cryptography.fernet import Fernet

        p = self.durum_dir / "mfa.key"
        if not p.exists():
            p.write_bytes(Fernet.generate_key())
        return Fernet(p.read_bytes())

    def mfa_ekle(self, kullanici_id: int) -> str:
        gizli = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
        sifreli = self._fernet().encrypt(gizli.encode()).decode()
        with self._db() as c:
            c.execute("INSERT OR REPLACE INTO mfa VALUES(?,?,0)", (int(kullanici_id), sifreli))
            c.execute("UPDATE oturumlar SET iptal=1 WHERE kullanici_id=?", (int(kullanici_id),))
        return gizli

    def eslestirme_olustur(self) -> str:
        kod = secrets.token_urlsafe(18)
        with self._db() as c:
            c.execute("DELETE FROM eslestirme WHERE son < ?", (time.time(),))
            c.execute("INSERT INTO eslestirme VALUES(?,?)", (_h(kod), time.time() + 300))
        return kod

    def profil(self) -> dict:
        return {
            "uygulama": "Cin Muhasebe", "api": API_SURUM, "surum": SURUM,
            "min_istemci": MIN_ISTEMCI, "ortam_kimligi": self.ortam,
            "ortam": self.ayar.get("ortam", "uretim"), "test": self.test,
            "yazma": self.yazma, "yazma_turleri": self._yazma_turleri(), "adres": self.ayar.get("genel_adres") or "",
            "alternatif_adresler": self.ayar.get("alternatif_adresler") or [],
            "vpn": self.ayar.get("vpn") or "",
        }

    def _yazma_turleri(self):
        from mobil import alti
        return alti.etkin(self)

    def denetle(self, o, firma, yol, sonuc):
        try:
            with self._db() as c:
                c.execute(
                    "INSERT INTO denetim(zaman,kullanici_id,firma_id,cihaz,islem,sonuc) VALUES(?,?,?,?,?,?)",
                    (simdi().isoformat(), o["kullanici_id"] if o else None, firma,
                     o["cihaz_id"] if o else None, yol[:160], str(sonuc)),
                )
        except Exception:
            LOG.error("Mobil denetim kaydı yazılamadı.")

    def _sinir(self, anahtarlar):
        t = time.time()
        with self._db() as c:
            c.execute("DELETE FROM denemeler WHERE zaman < ?", (t - 900,))
            for a, limit in anahtarlar:
                n = c.execute("SELECT count(*) FROM denemeler WHERE anahtar=?", (a,)).fetchone()[0]
                if n >= limit:
                    raise Hata(429, "cok_deneme", "Çok fazla başarısız deneme. 15 dakika sonra tekrar deneyin.")

    def _basarisiz(self, anahtarlar):
        with self._db() as c:
            for a, _ in anahtarlar:
                c.execute("INSERT INTO denemeler VALUES(?,?)", (a, time.time()))

    def _kullanici(self, s, uid):
        from database.system.models import User

        u = s.get(User, int(uid))
        if u is None or not u.aktif:
            raise Hata(401, "oturum_gecersiz", "Kullanıcı oturumu geçersiz. Yeniden giriş yapın.")
        return u

    def _firmalar(self, s, u):
        from database.system.auth_service import AuthService

        izinli = self.ayar.get("firmalar")
        sonuc = []
        for f in AuthService.kullanici_firmalari(s, u):
            if izinli is not None and str(f.firma_uid) not in {str(x) for x in izinli} \
                    and str(f.firma_kodu) not in {str(x) for x in izinli}:
                continue
            sonuc.append(f)
        return sonuc

    def giris(self, v, ip):
        from database.system.models import User
        from database.system.password import parola_dogrula

        alanlar(v, {"kullanici_adi", "parola", "cihaz_id", "cihaz_ad", "otp"})
        ad = metin(v.get("kullanici_adi"), "Kullanıcı adı", 80)
        parola = v.get("parola")
        if not isinstance(parola, str) or not parola or len(parola) > 500:
            raise Hata(400, "gecersiz", "Kullanıcı adı ve parola girin.")
        cihaz = metin(v.get("cihaz_id"), "Cihaz", 120)
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,120}", cihaz):
            raise Hata(400, "gecersiz", "Cihaz kimliği geçersiz.")
        sinirlar = [("u:" + ad.lower(), 8), ("ip:" + ip, 30)]
        self._sinir(sinirlar)
        with self._db() as c:
            if c.execute("SELECT 1 FROM engelli_cihazlar WHERE cihaz_id=?", (cihaz,)).fetchone():
                raise Hata(403, "cihaz_engelli", "Bu cihazın erişimi yönetici tarafından kapatıldı.")
        with self.Sistem() as s:
            u = s.scalar(select(User).where(User.kullanici_adi == ad))
            if u is None or not u.aktif or not parola_dogrula(parola, u.parola_hash):
                self._basarisiz(sinirlar)
                self.denetle(None, None, "giris", "reddedildi")
                raise Hata(401, "giris_hatali", "Kullanıcı adı veya parola hatalı.")
            if u.sifre_degistirmeli:
                raise Hata(403, "parola_degistir", "Devam etmeden önce masaüstü programından parolanızı değiştirin.")
            with self._db() as c:
                m = c.execute("SELECT * FROM mfa WHERE kullanici_id=?", (u.id,)).fetchone()
            mfa_var = m is not None
            if mfa_var:
                kod = str(v.get("otp") or "")
                if not kod:
                    raise Hata(401, "otp_gerekli", "Doğrulama uygulamasındaki kodu girin.")
                gizli = self._fernet().decrypt(m["gizli"].encode()).decode()
                simdi_adim = int(time.time() // 30)
                bulunan = next((a for a in (simdi_adim - 1, simdi_adim, simdi_adim + 1)
                                if a > (m["son_adim"] or 0) and hmac.compare_digest(totp(gizli, a), kod)), None)
                if bulunan is None:
                    self._basarisiz(sinirlar)
                    raise Hata(401, "otp_hatali", "Doğrulama kodu hatalı veya kullanılmış.")
                with self._db() as c:
                    c.execute("UPDATE mfa SET son_adim=? WHERE kullanici_id=?", (bulunan, u.id))
            elif self.ayar.get("mfa_zorunlu"):
                raise Hata(403, "mfa_gerekli", "Bu servis için yöneticinin iki aşamalı doğrulamayı tanımlaması gerekiyor.")
            firmalar = [{"id": f.id, "uid": f.firma_uid, "kod": f.firma_kodu, "ad": f.unvan}
                        for f in self._firmalar(s, u)]
            if not firmalar:
                raise Hata(403, "yetkisiz", "Bu serviste erişebileceğiniz firma yok.")
            erisim, yenileme = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
            oid = uuid.uuid4().hex
            t = time.time()
            with self._db() as c:
                c.execute("DELETE FROM denemeler WHERE anahtar=?", ("u:" + ad.lower(),))
                c.execute(
                    """INSERT INTO oturumlar(id,kullanici_id,cihaz_id,cihaz_ad,erisim,yenileme,
                    erisim_son,yenileme_son,parola_izi,mfa,olusturma,son_kullanim)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (oid, u.id, cihaz, metin(v.get("cihaz_ad"), "Cihaz adı", 120), _h(erisim), _h(yenileme),
                     t + ERISIM_SURESI, t + YENILEME_SURESI, _h(u.parola_hash), int(mfa_var),
                     simdi().isoformat(), simdi().isoformat()),
                )
                self._istemci_kaydi(c, cihaz, u.id)
            self.denetle({"kullanici_id": u.id, "cihaz_id": cihaz}, None, "giris", "basarili")
            return {
                "erisim": erisim, "yenileme": yenileme, "sure": ERISIM_SURESI,
                "kullanici": {"id": u.id, "ad": u.ad_soyad, "kullanici_adi": u.kullanici_adi},
                "firmalar": firmalar, "profil": self.profil(),
            }

    @staticmethod
    def _istemci_kaydi(c, cihaz, kullanici_id):
        r = c.execute("SELECT * FROM istemciler WHERE cihaz_id=?", (cihaz,)).fetchone()
        if r is None:
            c.execute("INSERT OR IGNORE INTO istemciler(id,cihaz_id,kayit,kaydeden_id) VALUES(?,?,?,?)",
                      (uuid.uuid4().hex, cihaz, simdi().isoformat(), kullanici_id))
            r = c.execute("SELECT * FROM istemciler WHERE cihaz_id=?", (cihaz,)).fetchone()
        return dict(r)

    def istemci(self, o) -> dict:
        """Oturuma bağlı kayıtlı istemci; istek gövdesinden alınmaz."""
        with self._db() as c:
            r = self._istemci_kaydi(c, o["cihaz_id"], o["kullanici_id"])
        return {"id": r["id"], "ad": r["takma_ad"] or f'Mobil İstemci {r["no"]}',
                "takma_ad": r["takma_ad"] or "", "kayit": r["kayit"]}

    def kaynak_baglami(self, o, f, tahsilat_tercihi=None):
        from database import kayit_kaynagi

        try:
            i = self.istemci(o)
        except sqlite3.Error:
            LOG.error("Mobil istemci kaydı okunamadı.")
            i = {"id": None, "ad": None}
        return kayit_kaynagi.baglam("mobil", cihaz_id=i["id"], cihaz_adi=i["ad"],
                                    tahsilat_tercihi=tahsilat_tercihi, firma_id=f["id"])

    def _gecerli_kullanici(self, o):
        from database.system.bootstrap import kullanici_izinlerini_yukle

        if o is None or o["iptal"] or o["yenileme_son"] < time.time():
            raise Hata(401, "oturum_gecersiz", "Oturum sona erdi. Yeniden giriş yapın.")
        with self._db() as c:
            if c.execute("SELECT 1 FROM engelli_cihazlar WHERE cihaz_id=?", (o["cihaz_id"],)).fetchone():
                raise Hata(401, "oturum_gecersiz", "Bu cihazın erişimi kapatıldı.")
        with self.Sistem() as s:
            u = self._kullanici(s, o["kullanici_id"])
            if not hmac.compare_digest(o["parola_izi"] or "", _h(u.parola_hash)) or u.sifre_degistirmeli:
                with self._db() as c:
                    c.execute("UPDATE oturumlar SET iptal=1 WHERE id=?", (o["id"],))
                raise Hata(401, "oturum_gecersiz", "Parola değişti. Yeniden giriş yapın.")
            if self.ayar.get("mfa_zorunlu") and not o["mfa"]:
                raise Hata(401, "oturum_gecersiz", "İki aşamalı doğrulamayla yeniden giriş yapın.")
            izinler = kullanici_izinlerini_yukle(s, u)
            firmalar = [
                {"id": f.id, "uid": f.firma_uid, "kod": f.firma_kodu, "ad": f.unvan, "db": f.db_path}
                for f in self._firmalar(s, u)
            ]
            return {
                "id": u.id, "ad": u.ad_soyad, "kullanici_adi": u.kullanici_adi,
                "rol": u.role.kod if u.role else "", "rol_ad": u.role.ad if u.role else "",
                "izinler": izinler, "firmalar": firmalar,
            }

    def yenile(self, v):
        alanlar(v, {"yenileme"})
        token = v.get("yenileme")
        if not isinstance(token, str) or not token:
            raise Hata(401, "oturum_gecersiz", "Yeniden giriş yapın.")
        iz = _h(token)
        with self._db() as c:
            o = c.execute("SELECT * FROM oturumlar WHERE yenileme=?", (iz,)).fetchone()
            eski = c.execute("SELECT oturum_id FROM eski_yenilemeler WHERE iz=?", (iz,)).fetchone()
            if o is None and eski:
                c.execute("UPDATE oturumlar SET iptal=1 WHERE id=?", (eski["oturum_id"],))
        self._gecerli_kullanici(o)
        erisim, yenileme = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        with self._db() as c:
            c.execute("INSERT INTO eski_yenilemeler VALUES(?,?)", (iz, o["id"]))
            c.execute("UPDATE oturumlar SET erisim=?,yenileme=?,erisim_son=?,son_kullanim=? WHERE id=?",
                      (_h(erisim), _h(yenileme), time.time() + ERISIM_SURESI, simdi().isoformat(), o["id"]))
        return {"erisim": erisim, "yenileme": yenileme, "sure": ERISIM_SURESI}

    def dogrula(self, headers):
        a = headers.get("Authorization") or ""
        if not a.startswith("Bearer "):
            raise Hata(401, "oturum_gerekli", "Giriş yapın.")
        with self._db() as c:
            o = c.execute("SELECT * FROM oturumlar WHERE erisim=?", (_h(a[7:].strip()),)).fetchone()
        u = self._gecerli_kullanici(o)
        if o["erisim_son"] < time.time():
            raise Hata(401, "erisim_suresi", "Erişim süresi doldu.")
        return dict(o), u

    def firma_ac(self, f):
        fid = int(f["id"])
        eng = self.motorlar.get(fid)
        if eng is None:
            eng = self.firma_engine_ac(f)
            if eng is None:
                raise Hata(503, "veritabani", "Firma veritabanı açılamadı.")
            motoru_dayanikli_yap(eng)
            self.motorlar[fid] = eng
        if self.aktif_firma != fid or db.company_db.engine is not eng:
            fabrika = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
            db.engine = eng
            db.SessionLocal = fabrika
            db.company_db._engine = eng
            db.company_db._session_factory = fabrika
            db.company_db._company_id = fid
            db.company_db._db_path = f["db"]
            self.aktif_firma = fid
            try:
                from database.giris_ozet_service import onbellegi_temizle
                onbellegi_temizle()
            except Exception:
                pass
        return eng

    def baglam(self, headers, u):
        from database.models.donem import Donem

        ham = headers.get("X-Firma-Id")
        if not ham:
            raise Hata(400, "firma_gerekli", "Firma seçin.")
        fid = kimlik(ham, "Firma")
        f = next((x for x in u["firmalar"] if x["id"] == fid), None)
        if f is None:
            raise Hata(403, "firma_yetkisiz", "Bu firmaya erişim yetkiniz yok.")
        ortam = headers.get("X-Ortam")
        if ortam and ortam != self.ortam:
            raise Hata(409, "ortam_farkli", "Sunucu ortamı telefondaki kurulum profilinden farklı.")
        oturum.clear()
        oturum.set_user(user_id=u["id"], kullanici_adi=u["kullanici_adi"], ad_soyad=u["ad"],
                        role_kod=u["rol"], role_ad=u["rol_ad"], permissions=u["izinler"])
        oturum.set_company(company_id=fid, firma_kodu=f["kod"], firma_unvan=f["ad"],
                           firma_uid=f["uid"], db_path=f["db"])
        eng = self.firma_ac(f)
        with db.get_session() as s:
            donemler = list(s.scalars(select(Donem).order_by(Donem.baslangic_tarihi.desc())).all())
            dh = headers.get("X-Donem-Id")
            if dh:
                did = kimlik(dh, "Dönem")
                d = next((x for x in donemler if x.id == did), None)
                if d is None:
                    raise Hata(403, "donem", "Dönem bulunamadı.")
            else:
                g = bugun()
                uygun = [x for x in donemler if x.baslangic_tarihi <= g <= x.bitis_tarihi and x.aktif]
                d = next((x for x in uygun if x.varsayilan), None) or (uygun[0] if uygun else None)
                if d is None:
                    d = next((x for x in donemler if x.varsayilan), None)
            if d is not None:
                oturum.set_period(d.id, d.donem_adi)
            dl = [{"id": x.id, "ad": x.donem_adi, "bas": x.baslangic_tarihi,
                   "son": x.bitis_tarihi, "kapali": bool(x.kapali)} for x in donemler]
        k = ((self.ayar.get("kapsamlar") or {}).get(str(fid)) or {}).get(str(u["id"])) or {}
        return f, eng, dl, k

    def isle(self, method, path, q, headers, body, ip="127.0.0.1"):
        with self.kilit:
            o = None
            fid = None
            token = None
            try:
                if not path.startswith("/api/v1/"):
                    raise Hata(404, "bulunamadi", "İstek bulunamadı.")
                yol = path[len("/api/v1/"):].strip("/")
                istemci = headers.get("X-Istemci-Surum")
                if istemci:
                    try:
                        eski = tuple(int(x) for x in istemci.split(".")) < tuple(int(x) for x in MIN_ISTEMCI.split("."))
                    except ValueError:
                        eski = True
                    if eski:
                        raise Hata(426, "guncelleme_gerekli", "Mobil uygulamayı güncelleyin. Taslaklarınız korunur.")
                if method == "GET" and yol == "profil":
                    return 200, self.profil()
                if method == "GET" and yol == "saglik":
                    try:
                        with self.sistem.connect() as c:
                            c.execute(text("SELECT 1"))
                        veritabani = True
                    except Exception:
                        veritabani = False
                        havuzu_yenile(self.sistem)
                    return 200, {
                        "api": "calisiyor", "veritabani": veritabani, "surum": SURUM,
                        "bakim": (self.durum_dir / "bakim").exists(),
                        "son_hata": self.son_hata,
                    }
                if method == "POST" and yol == "giris":
                    return 200, self.giris(body, ip)
                if method == "POST" and yol == "yenile":
                    return 200, self.yenile(body)
                if method == "POST" and yol == "eslestir":
                    alanlar(body, {"kod"})
                    iz = _h(str(body.get("kod") or ""))
                    with self._db() as c:
                        r = c.execute("SELECT son FROM eslestirme WHERE iz=?", (iz,)).fetchone()
                        c.execute("DELETE FROM eslestirme WHERE iz=?", (iz,))
                    if not r or r["son"] < time.time():
                        raise Hata(401, "eslestirme", "Eşleştirme kodu geçersiz veya süresi dolmuş.")
                    return 200, self.profil()

                o, u = self.dogrula(headers)
                if method == "POST" and yol == "cikis":
                    with self._db() as c:
                        c.execute("UPDATE oturumlar SET iptal=1 WHERE id=?", (o["id"],))
                    return 200, {"tamam": True}
                if method == "GET" and yol == "firmalar":
                    return 200, {"firmalar": [{k: f[k] for k in ("id", "uid", "kod", "ad")} for f in u["firmalar"]]}

                f, eng, donemler, k = self.baglam(headers, u)
                fid = f["id"]
                token = kapsam.set(k)
                sonuc = self.rota(method, yol, q, body, o, u, f, eng, donemler)
                if isinstance(sonuc, Ikili):
                    self.denetle(o, fid, f"{method} {yol}", 200)
                    return 200, sonuc
                nesil = self._nesil(eng)
                return 200, {
                    "veri": sonuc,
                    "meta": {"firma_id": fid, "firma_uid": f["uid"], "firma": f["ad"],
                             "donem_id": oturum.period_id, "ortam_kimligi": self.ortam,
                             "test": self.test, "nesil": nesil, "zaman": simdi().isoformat()},
                }
            except Hata as exc:
                if o:
                    self.denetle(o, fid, f"{method} {path}", exc.kod)
                return exc.durum, {"hata": {"kod": exc.kod, "mesaj": exc.mesaj, "detay": exc.detay,
                                            "tur": hata_turu(exc.durum, exc.kod)}}
            except PermissionError:
                return 403, {"hata": {"kod": "yetkisiz", "mesaj": "Bu işlem için yetkiniz yok.",
                                      "tur": "dogrulama"}}
            except ValueError as exc:
                return 422, {"hata": {"kod": "dogrulama", "mesaj": str(exc), "tur": "istek"}}
            except Exception as exc:
                self.son_hata = {"zaman": simdi().isoformat(), "tur": type(exc).__name__}
                LOG.error("Mobil API hatası %s %s: %s", method, path.split("?")[0], type(exc).__name__)
                if self.test:
                    import traceback
                    LOG.error("%s", traceback.format_exc())
                if veritabani_hatasi_mi(exc):
                    havuzu_yenile(self.sistem)
                    for motor in list(self.motorlar.values()):
                        havuzu_yenile(motor)
                    return 503, {"hata": {"kod": "veritabani", "tur": "veritabani",
                                          "mesaj": "Veritabanı bağlantısı kesildi. Ana makinedeki veritabanına şu anda erişilemiyor."}}
                return 500, {"hata": {"kod": "sunucu", "tur": "sunucu",
                                      "mesaj": "Sunucu hatası: işlem tamamlanamadı."}}
            finally:
                if token is not None:
                    kapsam.reset(token)
                oturum.clear()

    def _nesil(self, eng):
        # Salt okunur canlı bağlantıda mobil tablolar henüz bulunmayabilir.
        anahtar = id(eng)
        c = self.revizyonlar.get(("nesil", anahtar))
        if c and time.time() - c[0] < 5:
            return c[1]
        n = islem.nesil(eng)
        self.revizyonlar[("nesil", anahtar)] = (time.time(), n)
        return n

    def rota(self, method, yol, q, body, o, u, f, eng, donemler):
        from mobil import alti, servis_takip

        ek = servis_takip.rota(self, method, yol, q, body, o, u, f, eng)
        if ek is not servis_takip.YOK:
            return ek
        ek = alti.rota(self, method, yol, q, body, o, u, f, eng)
        if ek is not alti.YOK:
            return ek
        if method == "GET":
            if yol == "ben":
                from database.models.sube import Sube

                with db.get_session() as s:
                    from mobil.ortak import sube_izinli
                    subeler = [{"id": x.id, "ad": x.sube_adi} for x in s.scalars(
                        select(Sube).where(Sube.aktif.is_(True)).order_by(Sube.id)) if sube_izinli(x.id)]
                yetkiler = {a: izin(a) for a in YETKILER}
                return {
                    "kullanici": {"id": u["id"], "ad": u["ad"], "kullanici_adi": u["kullanici_adi"]},
                    "firma": {k: f[k] for k in ("id", "uid", "kod", "ad")},
                    "yetkiler": yetkiler,
                    "islemler": alti.kullanici_islemleri(self),
                    "servis": servis_takip.yetkiler(self),
                    "yetki_izi": _h(json_metin({"y": yetkiler, "k": kapsam.get(), "p": sorted(u["izinler"])}))[:20],
                    "donemler": donemler, "donem_id": oturum.period_id,
                    "depolar": okuma.depolar() if (izin("stok") or izin("satis")) else [],
                    "subeler": subeler, "teslim_sekilleri": list(yazma.TESLIM_SEKILLERI),
                    "bugun": bugun(), "profil": self.profil(),
                    "istemci": {k: v for k, v in self.istemci(o).items() if k != "id"},
                }
            sabit = {
                "ozet": okuma.ozet, "stok": okuma.stok_liste, "barkod": okuma.barkod,
                "cari": okuma.cari_liste, "siparis": okuma.siparis_liste,
                "finans": okuma.finans_liste, "tahsilat": okuma.tahsilat_liste,
                "gunluk-tahsilat": okuma.gunluk_tahsilat_liste,
                "odemeler": okuma.odemeler,
            }
            if yol in sabit:
                return sabit[yol](q)
            if yol == "tahsilat-hesaplari":
                return yazma.tahsilat_hesaplari()
            if yol == "kur":
                gerekli("fiyat")
                return okuma.kur_bilgisi(q.get("para_birimi") or "TRY")
            if yol == "revizyon":
                anahtar = ("rev", f["id"])
                c = self.revizyonlar.get(anahtar)
                if not c or time.time() - c[0] > 8:
                    c = (time.time(), okuma.revizyon(eng))
                    self.revizyonlar[anahtar] = c
                return {"revizyon": c[1]}
            if yol == "cihazlar":
                with self._db() as c:
                    if izin("yonetim") and q.get("tumu") == "1":
                        rows = c.execute("SELECT * FROM oturumlar ORDER BY olusturma DESC LIMIT 200").fetchall()
                    else:
                        rows = c.execute("SELECT * FROM oturumlar WHERE kullanici_id=? ORDER BY olusturma DESC LIMIT 100",
                                         (u["id"],)).fetchall()
                    adlar = {x["cihaz_id"]: x["takma_ad"] or f'Mobil İstemci {x["no"]}'
                             for x in c.execute("SELECT cihaz_id, takma_ad, no FROM istemciler")}
                return {"kayitlar": [
                    {"id": r["id"], "kullanici_id": r["kullanici_id"], "cihaz_id": r["cihaz_id"],
                     "cihaz_ad": adlar.get(r["cihaz_id"]) or r["cihaz_ad"], "olusturma": r["olusturma"],
                     "son_kullanim": r["son_kullanim"], "iptal": bool(r["iptal"]),
                     "bu_cihaz": r["id"] == o["id"]} for r in rows]}
            if yol == "yonetim/durum":
                gerekli("yonetim")
                with eng.connect() as c:
                    c.execute(text("SELECT 1"))
                return {"api": "calisiyor", "veritabani": "erisilebilir", "surum": SURUM,
                        "baslangic": self.baslangic, "son_hata": self.son_hata,
                        "bakim": (self.durum_dir / "bakim").exists(), "yazma": self.yazma,
                        "sertifika_son": self.ayar.get("_sertifika_son")}
            if yol == "yonetim/denetim":
                gerekli("yonetim")
                with self._db() as c:
                    rows = c.execute(
                        "SELECT * FROM denetim WHERE firma_id=? ORDER BY id DESC LIMIT 100", (f["id"],)).fetchall()
                return {"kayitlar": [dict(r) for r in rows]}

            m = re.fullmatch(r"islem/(siparis|siparis_duzenle|tahsilat)/([A-Za-z0-9_-]{16,80})", yol)
            if m:
                gerekli("tahsilat" if m[1] == "tahsilat" else "siparis_yaz")
                if not islem.nesil(eng):
                    return islem.gorunum(None)
                return islem.gorunum(islem.bul(eng, u["id"], f["id"], m[1], m[2]))
            m = re.fullmatch(r"fatura/(satis|alis)", yol)
            if m:
                return okuma.fatura_liste(m[1], q)
            m = re.fullmatch(r"fatura/(satis|alis)/(\d+)", yol)
            if m:
                return okuma.fatura_detay(m[1], int(m[2]), q)
            m = re.fullmatch(r"pdf/(satis|alis|siparis|alis_siparis|tahsilat|odeme|ekstre)/(\d+)", yol)
            if m:
                try:
                    veri, ad = pdf.uret(m[1], int(m[2]), q, test=self.test)
                except Hata:
                    raise
                except Exception as exc:
                    LOG.error("PDF üretilemedi: %s", type(exc).__name__)
                    if self.test:
                        raise
                    raise Hata(503, "pdf", "Kayıt tamamlandı; belge PDF'i şu anda hazırlanamadı. PDF'i yeniden deneyin.")
                return Ikili(veri, "application/pdf", ad)
            m = re.fullmatch(r"stok/(\d+)/resim", yol)
            if m:
                return self.resim(int(m[1]))
            m = re.fullmatch(r"cari/(\d+)/acik-kalemler", yol)
            if m:
                return yazma.acik_kalemler(int(m[1]), q)
            m = re.fullmatch(r"cari/(\d+)/hareketler", yol)
            if m:
                return okuma.cari_hareketleri(int(m[1]), q)
            m = re.fullmatch(r"finans/(\d+)/hareketler", yol)
            if m:
                return okuma.finans_detay(int(m[1]), q)["hareketler"]
            m = re.fullmatch(r"(stok|cari|siparis|finans|tahsilat)/(\d+)", yol)
            if m:
                fn = {"stok": okuma.stok_detay, "cari": okuma.cari_detay, "siparis": okuma.siparis_detay,
                      "finans": okuma.finans_detay, "tahsilat": okuma.tahsilat_detay}[m[1]]
                if m[1] == "tahsilat":
                    return alti.makbuz_detay(int(m[2]), q, "tahsilat")
                return fn(int(m[2]), q)

        if method == "POST":
            if yol == "istemci/ad":
                alanlar(body, {"ad"})
                ad = " ".join(metin(body.get("ad"), "Cihaz adı", 60).split())
                if len(ad) < 2:
                    raise Hata(422, "gecersiz", "Cihaz adı en az 2 karakter olmalıdır.")
                with self._db() as c:
                    r = self._istemci_kaydi(c, o["cihaz_id"], o["kullanici_id"])
                    cakisan = c.execute("SELECT takma_ad FROM istemciler WHERE id<>? AND takma_ad IS NOT NULL",
                                        (r["id"],)).fetchall()
                    from mobil.ortak import norm
                    if any(norm(x[0]) == norm(ad) for x in cakisan):
                        raise Hata(409, "cihaz_adi", "Bu cihaz adı başka bir istemcide kullanılıyor.")
                    c.execute("UPDATE istemciler SET takma_ad=?, guncelleyen_id=?, guncelleme=? WHERE id=?",
                              (ad, u["id"], simdi().isoformat(), r["id"]))
                self.denetle(o, f["id"], "istemci_ad", "basarili")
                return {k: v for k, v in self.istemci(o).items() if k != "id"}
            m = re.fullmatch(r"cihazlar/([a-f0-9]{32})/iptal", yol)
            if m:
                alanlar(body, {"engelle"})
                with self._db() as c:
                    r = c.execute("SELECT * FROM oturumlar WHERE id=?", (m[1],)).fetchone()
                    if r is None or (r["kullanici_id"] != u["id"] and not izin("yonetim")):
                        raise Hata(404, "bulunamadi", "Cihaz oturumu bulunamadı.")
                    c.execute("UPDATE oturumlar SET iptal=1 WHERE id=?", (m[1],))
                    if body.get("engelle"):
                        gerekli("yonetim")
                        c.execute("INSERT OR REPLACE INTO engelli_cihazlar VALUES(?,?)",
                                  (r["cihaz_id"], simdi().isoformat()))
                        c.execute("UPDATE oturumlar SET iptal=1 WHERE cihaz_id=?", (r["cihaz_id"],))
                self.denetle(o, f["id"], "cihaz_iptal", "basarili")
                return {"tamam": True}
            if yol == "yonetim/eslestirme":
                gerekli("yonetim")
                return {"kod": self.eslestirme_olustur(), "sure": 300}
            if yol == "siparis/onizleme":
                return yazma.siparis_hazirla(body, onizleme=True)
            if yol == "tahsilat/onizleme":
                return yazma.tahsilat_hazirla(body, onizleme=True)
            m = re.fullmatch(r"islem/(siparis|siparis_duzenle|tahsilat)", yol)
            if m:
                tur = m[1]
                gerekli("tahsilat" if tur == "tahsilat" else "siparis_yaz")
                alanlar(body, {"anahtar", "veri", "nesil", "onceki_anahtar"})
                alti.yazma_kontrol(self, "tahsilat" if tur == "tahsilat" else "siparis")
                if (self.durum_dir / "bakim").exists() or (self.durum_dir / "durdur").exists():
                    raise Hata(503, "bakim", "Servis bakımda. Taslağınız korunuyor.")
                veri = body.get("veri")
                if isinstance(veri, dict):
                    if tur == "siparis" and veri.get("siparis_id"):
                        raise Hata(400, "gecersiz", "Yeni sipariş mevcut belge kimliği içeremez.")
                    if tur == "siparis_duzenle" and not veri.get("siparis_id"):
                        raise Hata(400, "gecersiz", "Düzenlenecek sipariş belirtilmedi.")
                if tur == "tahsilat":
                    hazirla, uygula = yazma.tahsilat_hazirla, yazma.tahsilat_uygula
                else:
                    hazirla, uygula = yazma.siparis_hazirla, yazma.siparis_uygula
                alti.kaynak_semasi(eng)
                with self.kaynak_baglami(o, f):
                    sonuc = islem.calistir(eng, kullanici=u["id"], firma=f["id"], cihaz=o["cihaz_id"],
                                           tur=tur, istek=body, hazirla=hazirla, uygula=uygula)
                self.revizyonlar.pop(("rev", f["id"]), None)
                self.denetle(o, f["id"], tur, sonuc.get("durum"))
                return sonuc
        raise Hata(404, "bulunamadi", "İstek bulunamadı.")

    def resim(self, sid):
        from PIL import Image
        from database.models.stok import StokKarti

        gerekli("stok")
        with db.get_session() as s:
            st = s.get(StokKarti, sid)
            if st is None or st.is_deleted or not st.resimler:
                raise Hata(404, "bulunamadi", "Ürün görseli yok.")
            r = sorted(st.resimler, key=lambda x: (x.sira or 0, x.id))[0]
            yol = Path(r.dosya_yolu or "")
        kokler = [Path(x).resolve() for x in (self.ayar.get("resim_klasorleri") or [str(db.DB_DIR), str(KOK / "data")])]
        adaylar = [yol] if yol.is_absolute() else [k / yol for k in kokler]
        for a in adaylar:
            try:
                a = a.resolve()
                if not any(a == k or k in a.parents for k in kokler):
                    continue
                if not a.is_file() or a.stat().st_size > 15 * 1024 * 1024:
                    continue
                with Image.open(a) as im:
                    im.thumbnail((800, 800))
                    out = io.BytesIO()
                    im.convert("RGB").save(out, "JPEG", quality=82)
                return Ikili(out.getvalue(), "image/jpeg", "urun.jpg")
            except (OSError, ValueError):
                continue
        raise Hata(404, "bulunamadi", "Ürün görseli sunucuda bulunamadı.")


class Ikili:
    def __init__(self, veri: bytes, tur: str, ad: str):
        self.veri, self.tur, self.ad = veri, tur, ad


class Sunucu(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, adres, uygulama, tls=None):
        self.uygulama = uygulama
        self.tls = tls
        self.sinir = threading.BoundedSemaphore(32)
        super().__init__(adres, Istek)

    def process_request(self, request, client_address):
        if not self.sinir.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.sinir.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(30)
            if self.tls:
                yenile = getattr(self, "tls_kontrol", None)
                if yenile:
                    yenile()
                request = self.tls.wrap_socket(request, server_side=True)
            self.finish_request(request, client_address)
        except (ssl.SSLError, OSError):
            pass
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)
            self.sinir.release()

    def handle_error(self, request, client_address):
        LOG.error("Mobil bağlantı hatası.")


class Istek(BaseHTTPRequestHandler):
    server_version = "CinMobil"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def _cors(self):
        origin = self.headers.get("Origin")
        izinli = set(self.server.uygulama.ayar.get("izinli_kaynaklar") or [])
        if origin and origin in izinli:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers",
                             "Authorization, Content-Type, X-Firma-Id, X-Donem-Id, X-Ortam, X-Istemci-Surum")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Expose-Headers", "Content-Disposition")

    def _gonder(self, durum, veri, tur="application/json; charset=utf-8", ad=None):
        self.send_response(durum)
        self.send_header("Content-Type", tur)
        self.send_header("Content-Length", str(len(veri)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Strict-Transport-Security", "max-age=31536000")
        self.send_header("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob: mediastream:; "
            "style-src 'self'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; manifest-src 'self'; worker-src 'self'",
        )
        if ad:
            from urllib.parse import quote
            self.send_header("Content-Disposition", "inline; filename*=UTF-8''" + quote(ad))
        self._cors()
        self.end_headers()
        self.wfile.write(veri)

    def do_OPTIONS(self):
        self._gonder(204, b"")

    def do_GET(self):
        self._calistir("GET")

    def do_POST(self):
        self._calistir("POST")

    def _calistir(self, method):
        try:
            u = urlsplit(self.path)
            app = self.server.uygulama
            if u.path.startswith("/api/"):
                body = {}
                if method == "POST":
                    try:
                        n = int(self.headers.get("Content-Length") or 0)
                    except ValueError:
                        n = -1
                    sinir = 256 * 1024
                    if u.path == "/api/v1/islem/servis_ek" and (self.headers.get("Authorization") or "").startswith("Bearer "):
                        sinir = 4 * 1024 * 1024
                    if n < 0 or n > sinir:
                        self._gonder(413, b'{"hata":{"kod":"boyut","mesaj":"Istek cok buyuk."}}')
                        return
                    try:
                        body = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
                        if not isinstance(body, dict):
                            raise ValueError()
                    except (ValueError, UnicodeDecodeError):
                        self._gonder(400, json_metin({"hata": {"kod": "gecersiz", "mesaj": "İstek içeriği geçersiz."}}).encode())
                        return
                q = {k: v[-1] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
                durum, sonuc = app.isle(method, u.path, q, self.headers, body, self.client_address[0])
                if isinstance(sonuc, Ikili):
                    self._gonder(durum, sonuc.veri, sonuc.tur, sonuc.ad)
                else:
                    try:
                        govde = json_metin(sonuc).encode("utf-8")
                    except Exception as exc:
                        LOG.error("Mobil yanıt hazırlanamadı: %s", type(exc).__name__)
                        durum = 500
                        govde = json_metin({"hata": {"kod": "sunucu", "tur": "sunucu",
                                                     "mesaj": "Sunucu hatası: yanıt hazırlanamadı."}}).encode("utf-8")
                    self._gonder(durum, govde)
                return
            if method != "GET":
                self._gonder(405, b"")
                return
            yol = unquote(u.path)
            if yol.startswith("/indir/"):
                klasor = app.ayar.get("indir_klasoru")
                ad = yol[len("/indir/"):]
                if klasor and re.fullmatch(r"CinMuhasebe-[0-9.]+\.apk", ad):
                    p = Path(klasor) / ad
                    if p.is_file():
                        self._gonder(200, p.read_bytes(), "application/vnd.android.package-archive", ad)
                        return
                self._gonder(404, b"")
                return
            if yol == "/logo.png":
                p = KOK / "assets" / "branding" / "CinLogo.png"
            else:
                ad = "index.html" if yol in ("/", "") else yol.lstrip("/")
                p = (WEB / ad).resolve()
                if WEB.resolve() not in p.parents:
                    self._gonder(404, b"")
                    return
            if not p.is_file():
                self._gonder(404, b"")
                return
            tur = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                   ".html": "text/html; charset=utf-8", ".webmanifest": "application/manifest+json",
                   ".wasm": "application/wasm"}.get(p.suffix) or mimetypes.guess_type(str(p))[0] or "application/octet-stream"
            self._gonder(200, p.read_bytes(), tur)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            pass
