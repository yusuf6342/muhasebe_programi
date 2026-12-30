"""Kurulu test EXE'si için ekran açılış denetimi.

    CinMuhasebe.exe --ekran-testi C:\\yol\\rapor.txt [--kayit-dene]

Yalnız test kurulumunda (veya MUHASEBE_DB_DIR ile) çalışır; gerçek veri klasöründe reddeder.
İlk yönetici parolasıyla otomatik giriş yapar, ana menüleri ve belge/kart ekranlarını
ekran dışında açıp kapatır, sonucu rapor dosyasına yazar. Parolayı değiştirmez, kayıt yapmaz.
``--kayit-dene`` yalnız MUHASEBE_DB_DIR ile verilen geçici klasörde kabul edilir: Satın Alma
talebi ve masraf dağıtımı test kaydı oluşturup listeden yeniden açar.
"""

from __future__ import annotations

import tkinter as tk
import traceback
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

ANA_MENULER = (
    "giris",
    "satislar",
    "satin_alma",
    "stoklar",
    "finans",
    "gelir_gider",
    "ozet_tablolar",
    "genel_muhasebe",
)


def _ilk_parola(veri_klasoru: Path) -> str:
    dosya = veri_klasoru / "ILK_YONETICI_SIFRE.txt"
    for satir in dosya.read_text(encoding="utf-8").splitlines():
        if satir.startswith("Parola:"):
            return satir.split(":", 1)[1].strip()
    raise RuntimeError(f"İlk parola bulunamadı: {dosya}")


def _otomatik_giris(_parent) -> bool:
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    import auth_ui
    from database.database import DB_DIR, get_system_session
    from database.session_manager import oturum
    from database.system.auth_service import AuthService
    from database.system.models import User

    AuthService.cikis()
    with get_system_session() as session:
        AuthService.giris(session, "admin", _ilk_parola(DB_DIR))
    with get_system_session() as session:
        user = session.scalar(
            select(User)
            .options(selectinload(User.role), selectinload(User.companies))
            .where(User.id == oturum.user_id)
        )
        firmalar = [auth_ui.firma_ozet(f) for f in AuthService.kullanici_firmalari(session, user)]
    auth_ui.firma_oturumu_ac(firmalar[0])
    return True


def calistir(rapor_yolu: str | Path, bootstrap, *, kayit_dene: bool = False) -> int:
    from database import database as db

    rapor = Path(rapor_yolu)
    rapor.parent.mkdir(parents=True, exist_ok=True)
    satirlar: list[str] = [
        f"Cin Muhasebe ekran testi — {datetime.now():%d.%m.%Y %H:%M:%S}",
        f"Program: {db.program_klasoru()}",
        f"Veri klasörü: {db.veri_konumu_ozeti()}",
    ]
    if not (db.TEST_KURULUMU or db.DB_DIR_KAYNAGI == "MUHASEBE_DB_DIR"):
        satirlar.append("REDDEDİLDİ: yalnız test kurulumunda çalışır.")
        rapor.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
        return 2

    mesajlar: list[tuple[str, str, str]] = []

    def _kaydet(tur, sonuc):
        def f(baslik="", metin="", **_k):
            mesajlar.append((tur, str(baslik), str(metin)))
            return sonuc

        return f

    yedek = {}
    for ad, sonuc in (
        ("showinfo", "ok"),
        ("showwarning", "ok"),
        ("showerror", "ok"),
        ("askyesno", True),
        ("askokcancel", True),
        ("askyesnocancel", False),
        ("askretrycancel", False),
        ("askquestion", "yes"),
    ):
        yedek[ad] = getattr(messagebox, ad)
        setattr(messagebox, ad, _kaydet(ad, sonuc))

    import auth_ui
    import branding
    import ui_pencere

    yedek_giris = auth_ui.oturum_akisi_calistir
    yedek_splash = branding.run_startup_with_splash
    yedek_pencere = ui_pencere.belge_penceresini_hazirla
    auth_ui.oturum_akisi_calistir = _otomatik_giris
    branding.run_startup_with_splash = lambda _root, fn: fn(lambda *_a, **_k: None)

    def _ekran_disi(win, **_k):
        try:
            win.geometry("1200x720+-6000+-6000")
        except tk.TclError:
            pass
        return {}

    ui_pencere.belge_penceresini_hazirla = _ekran_disi

    basarisiz = 0
    app = None
    geri_cagri_hatalari: list[str] = []
    try:
        from app import MuhasebeApp

        app = MuhasebeApp(startup_bootstrap=bootstrap)
        if not getattr(app, "_cin_basarili", False):
            raise RuntimeError("Giriş / açılış tamamlanamadı")
        app.geometry("1360x760+-6000+-6000")
        app.report_callback_exception = lambda *e: geri_cagri_hatalari.append(
            "".join(traceback.format_exception(*e))
        )

        from database.session_manager import oturum

        satirlar.append(f"Firma: {oturum.firma_unvan} (kod {oturum.firma_kodu})")
        satirlar.append(f"Kullanıcı: {oturum.kullanici_adi}")
        try:
            from sqlalchemy import func, select

            from database.database import get_session
            from database.models.cari import Cari
            from database.models.stok import StokKarti

            with get_session() as s:
                cari_n = s.scalar(select(func.count(Cari.id))) or 0
                stok_n = s.scalar(select(func.count(StokKarti.id))) or 0
                orn_c = s.scalar(select(func.count(Cari.id)).where(Cari.unvan.like("ÖRNEK VERİ%"))) or 0
                orn_s = s.scalar(
                    select(func.count(StokKarti.id)).where(StokKarti.stok_adi.like("ÖRNEK VERİ%"))
                ) or 0
                ilk_cari = s.scalar(select(Cari.id).order_by(Cari.id))
                ilk_stok = s.scalar(select(StokKarti.id).order_by(StokKarti.id))
            from database.models.stok import StokLotu
            from database.satis_faturasi_service import SatisFaturasiService

            with get_session() as s:
                stoklu = s.scalar(
                    select(func.count(func.distinct(StokLotu.stok_id))).where(StokLotu.kalan_miktar > 0)
                ) or 0
            satirlar.append(
                f"Kayıtlar: {cari_n} cari ({orn_c} ÖRNEK VERİ), {stok_n} stok ({orn_s} ÖRNEK VERİ), "
                f"{stoklu} üründe stok var"
            )
            satirlar.append(f"Sıradaki satış fatura no: {SatisFaturasiService.fatura_no()}")
        except Exception as exc:
            ilk_cari = ilk_stok = None
            satirlar.append(f"Kayıt sayımı yapılamadı: {exc}")
        satirlar.append("")

        def _dene(ad, fn):
            nonlocal basarisiz
            once_m, once_g = len(mesajlar), len(geri_cagri_hatalari)
            w = None
            try:
                w = fn()
                _olaylari_isle(app)
                hatalar = [m for m in mesajlar[once_m:] if m[0] == "showerror"]
                hatalar += [("geri çağrı", "", g) for g in geri_cagri_hatalari[once_g:]]
                acik = w is None or (isinstance(w, tk.Misc) and bool(w.winfo_exists()))
                if hatalar or not acik:
                    basarisiz += 1
                    satirlar.append(f"HATA  {ad}")
                    for h in hatalar:
                        satirlar.append(f"      {h[0]}: {h[1]} — {h[2]}".rstrip())
                    if not acik:
                        satirlar.append("      pencere açılır açılmaz kapandı")
                else:
                    baslik = ""
                    if isinstance(w, (tk.Toplevel, tk.Tk)):
                        baslik = f" — «{w.title()}»"
                    satirlar.append(f"OK    {ad}{baslik}")
                for m in mesajlar[once_m:]:
                    if m[0] != "showerror":
                        satirlar.append(f"      (bilgi {m[0]}: {m[1]} — {m[2][:160]})")
            except Exception:
                basarisiz += 1
                satirlar.append(f"HATA  {ad}")
                satirlar.extend("      " + s for s in traceback.format_exc().rstrip().splitlines())
            finally:
                if isinstance(w, tk.Toplevel):
                    try:
                        w.grab_release()
                        w.destroy()
                    except tk.TclError:
                        pass
                try:
                    _olaylari_isle(app)
                except tk.TclError:
                    pass

        def _menu(anahtar):
            def f():
                import time

                app.sayfa_goster(anahtar, ust_duzey=True)
                bitis = time.monotonic() + 30
                ekran = None
                while time.monotonic() < bitis:
                    _olaylari_isle(app)
                    ekran = app._ekran_yoneticisi.getir(anahtar)
                    if (
                        not getattr(app, "_busy_pending", False)
                        and ekran is not None
                        and ekran.cerceve.winfo_children()
                    ):
                        break
                    time.sleep(0.05)
                if ekran is None or not ekran.cerceve.winfo_children():
                    raise RuntimeError("ekran içeriği çizilmedi")
                return None

            return f

        for anahtar in ANA_MENULER:
            _dene(f"Ana menü → {anahtar}", _menu(anahtar))

        from alis_ui import AlisFaturasiDialog
        from app import SatisFaturasiDialog
        from satis_siparisi_ui import SatisSiparisiKarti
        from cari_kart_ui import CariDialog
        from database.cari_service import CariService
        from stok_ui import StokKartiDialog
        from teklif_ui import TeklifDialog

        _dene("Satış faturası (yeni)", lambda: SatisFaturasiDialog(app, cari_ac=lambda c: CariDialog(app, c)))
        _dene("Alış faturası (yeni)", lambda: AlisFaturasiDialog(app))
        _dene("Teklif (yeni)", lambda: TeklifDialog(app))
        _dene("Satış siparişi (yeni)", lambda: SatisSiparisiKarti(app))
        from alis_ui import AlisIadeFaturasiDialog, AlisIrsaliyesiDialog, AlisSiparisiDialog
        from satin_alma_ui import SatinAlmaTalepDialog, TedarikciTeklifDialog
        from satis_irsaliyesi_ui import SatisIrsaliyesiDialog

        _dene("Satış irsaliyesi (yeni)", lambda: SatisIrsaliyesiDialog(app))
        _dene("Alış siparişi (yeni)", lambda: AlisSiparisiDialog(app))
        _dene("Alış irsaliyesi (yeni)", lambda: AlisIrsaliyesiDialog(app))
        _dene("Alış iade faturası (yeni)", lambda: AlisIadeFaturasiDialog(app))
        _dene("Satın alma talebi (yeni)", lambda: SatinAlmaTalepDialog(app))
        _dene("Tedarikçi teklifi (yeni)", lambda: TedarikciTeklifDialog(app))
        _dene("Stok kartı (yeni)", lambda: StokKartiDialog(app))
        if ilk_stok is not None:
            _dene("Stok kartı (mevcut kayıt)", lambda: StokKartiDialog(app, stok=_stok_yukle(ilk_stok)))
        _dene("Cari kart (yeni)", lambda: CariDialog(app))
        if ilk_cari is not None:
            _dene("Cari kart (mevcut kayıt)", lambda: CariDialog(app, CariService.getir(ilk_cari)))

        _dene("Müşteri ekstresi: TL / USD karşılığı", lambda: _ekstre_denetimi(app, "rapor_musteri_ekstresi"))
        _dene("Tedarikçi ekstresi: TL / USD karşılığı", lambda: _ekstre_denetimi(app, "rapor_tedarikci_ekstresi"))
        _satin_alma_menuleri(app, _dene)
        _dene("Raporlar menüsü", lambda: _rapor_menusu(app))
        _dene("Stok raporları menüsü", lambda: _stok_raporlari(app))
        _dene("Stok yatırım verimliliği (hesapla)", lambda: _stok_verimlilik(app))
        _dene("KDV raporu (hesapla)", lambda: _kdv_raporu(app))
        _dene("Rapor PDF çıktısı", lambda: _pdf_denetimi(app, rapor.parent))
        _dene("Yeni modüller ve işlem sıralaması", _yeni_moduller)
        _dene("Finans → Tahsilat Makbuzları", lambda: _makbuz_listesi(app, "TAHSILAT"))
        _dene("Finans → Ödeme Makbuzları", lambda: _makbuz_listesi(app, "ODEME"))
        _dene("Sarf tüketim fişleri", lambda: _sarf_listesi(app))
        if kayit_dene:
            if db.DB_DIR_KAYNAGI != "MUHASEBE_DB_DIR":
                basarisiz += 1
                satirlar.append("HATA  --kayit-dene yalnız MUHASEBE_DB_DIR geçici klasöründe çalışır")
            else:
                _dene("Satın alma talebi: kaydet → listeden yeniden aç", lambda: _talep_kayit_denetimi(app))
                _dene("Masraf dağıtımı: kaydet → listeden yeniden aç", lambda: _masraf_kayit_denetimi(app))
                _dene("Çoklu lot + faturadan makbuz → yeniden aç", lambda: _lot_makbuz_denetimi(app, satirlar))
                _dene("Fatura düzeltme: listeden aç → satır ekle → yeniden aç",
                      lambda: _duzeltme_denetimi(app, satirlar, mesajlar))
    except Exception:
        basarisiz += 1
        satirlar.append("HATA  Program açılışı")
        satirlar.extend("      " + s for s in traceback.format_exc().rstrip().splitlines())
        for m in mesajlar:
            satirlar.append(f"      {m[0]}: {m[1]} — {m[2]}")
    finally:
        for ad, f in yedek.items():
            setattr(messagebox, ad, f)
        auth_ui.oturum_akisi_calistir = yedek_giris
        branding.run_startup_with_splash = yedek_splash
        ui_pencere.belge_penceresini_hazirla = yedek_pencere
        if app is not None:
            try:
                app.destroy()
            except tk.TclError:
                pass

    satirlar.append("")
    satirlar.append("SONUÇ: " + ("BAŞARILI" if basarisiz == 0 else f"{basarisiz} HATA"))
    rapor.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
    return 0 if basarisiz == 0 else 1


def _olaylari_isle(app, sure: float = 1.0) -> None:
    """Tk olaylarını süre sınırıyla işler; sürekli zamanlayıcılar ``update()`` çağrısını bekletebilir."""
    import _tkinter
    import time

    bitis = time.monotonic() + sure
    while time.monotonic() < bitis and app.dooneevent(_tkinter.ALL_EVENTS | _tkinter.DONT_WAIT):
        pass


def _bekle(app, kosul, sure: float = 20.0) -> bool:
    import time

    bitis = time.monotonic() + sure
    while time.monotonic() < bitis:
        _olaylari_isle(app)
        if not getattr(app, "_busy_pending", False) and kosul():
            return True
        time.sleep(0.05)
    return False


def _alt_widgetlar(kok):
    yigin = list(kok.winfo_children())
    while yigin:
        w = yigin.pop()
        yield w
        yigin.extend(w.winfo_children())


def _ekstre_denetimi(app, metod: str):
    """Müşteri/tedarikçi ekstresi: ilk cari ile TL ve USD karşılığı görünümlerini getirir."""
    from cari_usd_rapor_ui import GORUNUM_TL, GORUNUM_USD

    getattr(app, metod)()
    _olaylari_isle(app)
    degerler = list(app.ekstre_musteri.cget("values") or ())
    if not degerler:
        return None
    app.ekstre_musteri.set(degerler[0])
    dugme = next(
        w for w in _alt_widgetlar(app.icerik)
        if isinstance(w, ttk.Button) and str(w.cget("text")) == "Raporu Getir / Uygula"
    )
    app.ekstre_gorunum.set(GORUNUM_TL)
    dugme.invoke()
    _olaylari_isle(app)
    app.ekstre_gorunum.set(GORUNUM_USD)
    dugme.invoke()
    _olaylari_isle(app)
    if app._ekstre_usd is None or not app._ekstre_usd.winfo_ismapped():
        raise RuntimeError("USD karşılığı görünümü açılmadı")
    if not app._ekstre_usd.tablo.get_children():
        raise RuntimeError("USD karşılığı tablosu boş (toplam satırı bile yok)")
    return None


def _hub_karti(app, baslik: str):
    return next(
        (w for w in _alt_widgetlar(app.icerik)
         if w.__class__.__name__ == "HubKart" and getattr(w, "_baslik", "") == baslik),
        None,
    )


def _gorunur_metinler(kok) -> list[str]:
    return [
        str(w.cget("text")) for w in _alt_widgetlar(kok)
        if isinstance(w, tk.Label) and w.winfo_ismapped()
    ]


def _satin_alma_hubuna_don(app) -> None:
    from satin_alma_ui import satin_alma_hub_goster

    app.sayfa_goster("satin_alma", ust_duzey=True)
    _bekle(app, lambda: app._ekran_yoneticisi.aktif_anahtar() == "satin_alma")
    satin_alma_hub_goster(app)
    if not _bekle(app, lambda: _hub_karti(app, "MASRAF DAĞITIMI") is not None):
        raise RuntimeError("Satın Alma hub kartları çizilmedi")


def _kart_tikla_liste(app, kart: str, baslik: str):
    _satin_alma_hubuna_don(app)
    _hub_karti(app, kart)._click()
    if not _bekle(app, lambda: _hub_karti(app, kart) is None and baslik in _gorunur_metinler(app.icerik)):
        raise RuntimeError(
            f"«{baslik}» ekranı görünür olmadı; içerikte {len(app.icerik.winfo_children())} çerçeve var"
        )
    return next(w for w in _alt_widgetlar(app.icerik) if w.winfo_class() == "Treeview")


def _kart_tikla_pencere(app, kart: str):
    _satin_alma_hubuna_don(app)
    once = {str(w) for w in app.winfo_children()}
    _hub_karti(app, kart)._click()
    yeni: list = []

    def acildi():
        yeni[:] = [w for w in app.winfo_children() if isinstance(w, tk.Toplevel) and str(w) not in once]
        return bool(yeni)

    if not _bekle(app, acildi):
        raise RuntimeError("kart tıklandı ama pencere açılmadı")
    if not yeni[0].winfo_viewable():
        raise RuntimeError("pencere açıldı ama görünür değil")
    return yeni[0]


def _satin_alma_menuleri(app, dene) -> None:
    def liste(baslik):
        def ac():
            _kart_tikla_liste(app, baslik, baslik)

        return ac

    dene("Satın Alma → MASRAF DAĞITIMI kartı (liste görünür)", liste("MASRAF DAĞITIMI"))
    dene("Satın Alma → SATIN ALMA TALEP LİSTESİ kartı (liste görünür)", liste("SATIN ALMA TALEP LİSTESİ"))
    dene("Satın Alma → SATIN ALMA TALEPLERİ kartı (form)", lambda: _kart_tikla_pencere(app, "SATIN ALMA TALEPLERİ"))


def _rapor_menusu(app):
    from ana_panel_ui import raporlar_menusu_goster

    raporlar_menusu_goster(app)
    _olaylari_isle(app)
    return None


def _stok_raporlari(app):
    from stok_rapor_ui import stok_raporlari_menusu_goster

    stok_raporlari_menusu_goster(app)
    _olaylari_isle(app)
    return None


def _stok_verimlilik(app):
    import stok_raporlari_ui

    ekran = stok_raporlari_ui.yatirim_verimliligi_goster(app, otomatik=False)
    if ekran is None:
        raise RuntimeError("Stok yatırım verimliliği açılmadı")
    ekran.raporla(senkron=True)
    if "toplam" not in (ekran.sonuc or {}):
        raise RuntimeError("Stok yatırım verimliliği hesaplanmadı")
    return None


def _kdv_raporu(app):
    import kdv_raporu_ui

    ekran = kdv_raporu_ui.kdv_raporu_goster(app, "raporlar", otomatik=False)
    if ekran is None:
        raise RuntimeError("KDV raporu açılmadı")
    ekran.raporla(senkron=True)
    if "toplamlar" not in (ekran.sonuc or {}):
        raise RuntimeError("KDV raporu hesaplanmadı")
    app._ekran_testi_rapor = ekran
    return None


def _pdf_denetimi(app, klasor: Path):
    """Rapor HTML'inden PDF (yazdırma / PDF altyapısı: Edge / Chrome başsız)."""
    from invoice_print.pdf_service import html_metnini_pdfe_cevir

    ekran = getattr(app, "_ekran_testi_rapor", None)
    hedef = Path(klasor) / "ekran_testi_rapor.pdf"
    if ekran is not None:
        ekran.pdf_yaz(str(hedef))
    else:
        html_metnini_pdfe_cevir("<html><body>Cin Muhasebe PDF denemesi</body></html>", hedef, belge_adi="Rapor")
    if not hedef.is_file() or hedef.read_bytes()[:4] != b"%PDF":
        raise RuntimeError("PDF oluşmadı")
    return None


def _ekran_testi_kayitlari() -> dict:
    """Geçici test klasöründe masraf dağıtımı için tedarikçi, ürün, alış ve gider belgesi."""
    from datetime import date
    from decimal import Decimal

    from sqlalchemy import select

    from database.alis_faturasi_service import AlisFaturasiService
    from database.database import get_session
    from database.hizmet_faturasi_service import HizmetFaturasiService
    from database.models.alis_faturasi import AlisFaturasiSatiri
    from database.models.cari import Cari
    from database.models.hizmet import HizmetKarti
    from database.models.stok import StokKarti

    with get_session() as s:
        if s.scalar(select(StokKarti.id).where(StokKarti.stok_kodu == "EKRANTEST")) is None:
            s.add(StokKarti(stok_kodu="EKRANTEST", stok_adi="Ekran Testi Ürünü", birim="Adet", aktif=True,
                            is_deleted=False))
        if s.scalar(select(HizmetKarti.id).where(HizmetKarti.hizmet_kodu == "EKRANNAK")) is None:
            s.add(HizmetKarti(hizmet_kodu="EKRANNAK", hizmet_adi="Ekran Testi Nakliye", hizmet_turu="GIDER",
                              birim="Adet", aktif=True))
        for kod, unvan in (("EKRANTED", "Ekran Testi Tedarikçi"), ("EKRANNAKL", "Ekran Testi Nakliyeci")):
            if s.scalar(select(Cari.id).where(Cari.cari_kodu == kod)) is None:
                s.add(Cari(cari_kodu=kod, unvan=unvan, cari_turu="Tedarikçi", aktif=True))
    with get_session() as s:
        tedarikci = s.scalar(select(Cari.id).where(Cari.cari_kodu == "EKRANTED"))
        nakliyeci = s.scalar(select(Cari.id).where(Cari.cari_kodu == "EKRANNAKL"))
    bugun = date.today()
    alis = AlisFaturasiService.kaydet(
        {"fatura_tarihi": bugun, "vade_tarihi": bugun, "cari_id": tedarikci, "depo": "ANA DEPO",
         "odeme_tutari": Decimal("0")},
        [{"urun_kodu": "EKRANTEST", "urun_adi": "Ekran Testi Ürünü", "miktar": Decimal("10"), "birim": "Adet",
          "birim_fiyat": Decimal("100"), "iskonto_orani": Decimal("0"), "kdv_orani": Decimal("20")}],
    )
    gider = HizmetFaturasiService.kaydet(
        {"fatura_tarihi": bugun, "vade_tarihi": bugun, "cari_id": nakliyeci, "fatura_turu": "GIDER",
         "odeme_tutari": Decimal("0")},
        [{"hizmet_kodu": "EKRANNAK", "miktar": Decimal("1"), "birim_fiyat": Decimal("100"),
          "kdv_orani": Decimal("20")}],
    )
    with get_session() as s:
        alis_satir = s.scalar(select(AlisFaturasiSatiri.id).where(AlisFaturasiSatiri.fatura_id == alis.id))
    return {"alis_satir": int(alis_satir), "gider_id": int(gider.id)}


def _talep_kayit_denetimi(app):
    from decimal import Decimal

    from satin_alma_talep_ui import talep_formu_ac

    d = _kart_tikla_pencere(app, "SATIN ALMA TALEPLERİ")
    satir = d._yeni_satir(("EKRANTEST", "Ekran Testi Ürünü", "Adet"))
    satir["miktar"] = Decimal("3")
    d.satirlar.append(satir)
    d._satirlari_yenile()
    d.departman.insert(0, "Ekran testi")
    if not d._kaydet():
        raise RuntimeError(f"talep kaydedilemedi: {d.mesaj_lbl.cget('text')}")
    tid = d.talep_id
    d.destroy()
    tablo = _kart_tikla_liste(app, "SATIN ALMA TALEP LİSTESİ", "SATIN ALMA TALEP LİSTESİ")
    if str(tid) not in tablo.get_children():
        raise RuntimeError(f"kaydedilen talep (id={tid}) listede yok")
    d2 = talep_formu_ac(app, tid)
    if d2 is None or d2.departman.get() != "Ekran testi" or len(d2.satirlar) != 1:
        raise RuntimeError("yeniden açılan talep kaydedilen bilgileri göstermiyor")
    return d2


def _masraf_kayit_denetimi(app):
    from database.masraf_dagitim_service import MasrafDagitimService
    from masraf_dagitim_ui import MasrafDagitimDialog
    from satin_alma_ui import pencere_ac

    veri = _ekran_testi_kayitlari()
    d = pencere_ac(app, MasrafDagitimDialog, baslik="Masraf dağıtımı")
    if d is None:
        raise RuntimeError("masraf dağıtımı kartı açılmadı")
    d.kaynak_ayarla(veri["gider_id"])
    d.hedef_ekle([h for h in MasrafDagitimService.hedef_satirlar() if h["satir_id"] == veri["alis_satir"]])
    if not d.taslak_kaydet(sessiz=True):
        raise RuntimeError("masraf dağıtımı taslağı kaydedilemedi")
    did = d.dagitim_id
    d.destroy()
    tablo = _kart_tikla_liste(app, "MASRAF DAĞITIMI", "MASRAF DAĞITIMI")
    if str(did) not in tablo.get_children():
        raise RuntimeError(f"kaydedilen dağıtım (id={did}) listede yok")
    d2 = pencere_ac(app, MasrafDagitimDialog, dagitim_id=did, baslik="Masraf dağıtımı")
    if d2 is None or d2.kaynak["id"] != veri["gider_id"] or [h["satir_id"] for h in d2.hedefler] != [
        veri["alis_satir"]
    ]:
        raise RuntimeError("yeniden açılan dağıtım kaydedilen bilgileri göstermiyor")
    return d2


def _yeni_moduller():
    import importlib
    from datetime import date

    from database.islem_siralama import kayitlari_sirala

    for ad in ("alis_siparis_aktarim_ui", "evrak_acilis", "fatura_kaynak_ui", "islem_liste_sira_ui",
               "konsinye_kaynak_ui", "rapor_izleyici_ui", "sarf_tuketim_cikti", "satis_lot_ui",
               "stok_kapsam_ui", "fatura_duzeltme_ui", "database.fatura_duzeltme_service", "stok_kart_islem_ui", "ui_islem_saati", "valor_gun_ui",
               "database.kar_zarar_izleme", "database.olay_zaman_service", "database.valor_gun_service"):
        importlib.import_module(ad)
    g = date(2026, 1, 5)
    sira = kayitlari_sirala([{"id": 1, "tarih": g, "islem_saati": "09:00"},
                             {"id": 2, "tarih": g, "islem_saati": "15:30"}])
    if [k["id"] for k in sira] != [2, 1]:
        raise RuntimeError("en yeni işlem üstte değil")


def _makbuz_listesi(app, tur):
    from makbuz_liste_ui import kasa_makbuzlari_sayfasi

    e = kasa_makbuzlari_sayfasi(app, makbuz_turu=tur)
    if not _bekle(app, lambda: str(e["ozet"].cget("text")) != "Yükleniyor…"):
        raise RuntimeError("makbuz listesi yüklenmedi")
    if "yüklenemedi" in str(e["ozet"].cget("text")):
        raise RuntimeError(str(e["ozet"].cget("text")))


def _sarf_listesi(app):
    from sarf_tuketim_ui import sarf_listesi_goster

    sarf_listesi_goster(app)
    _olaylari_isle(app)


def _lot_makbuz_denetimi(app, rapor: list):
    import time
    import uuid
    from datetime import date
    from decimal import Decimal as D

    from sqlalchemy import select

    from app import SatisFaturasiDialog
    from database import kayit_kaynagi, ortak_makbuz_service as om, satis_lot_service as sls
    from database.alis_faturasi_service import AlisFaturasiService
    from database.database import get_session
    from database.models.cari import Cari
    from database.models.finans import FinansHesabi
    from database.models.stok import StokKarti
    from database.satis_faturasi_service import SatisFaturasiService

    kod = "LOT" + uuid.uuid4().hex[:6].upper()
    bugun = date.today()
    with get_session() as s:
        s.add(StokKarti(stok_kodu=kod, stok_adi="Lot Deneme", birim="Adet", aktif=True, is_deleted=False))
        for ek, tur in (("T", "Tedarikçi"), ("M", "Müşteri")):
            if s.scalar(select(Cari.id).where(Cari.cari_kodu == "LOT" + ek)) is None:
                s.add(Cari(cari_kodu="LOT" + ek, unvan=f"Lot Deneme {tur}", cari_turu=tur, aktif=True))
    with get_session() as s:
        ted = s.scalar(select(Cari.id).where(Cari.cari_kodu == "LOTT"))
        mus = s.scalar(select(Cari.id).where(Cari.cari_kodu == "LOTM"))
        kasa = s.scalar(select(FinansHesabi.hesap_adi).where(FinansHesabi.hesap_turu == "KASA"))

    def satir(m, f, **ek):
        return {"urun_kodu": kod, "urun_adi": "Lot Deneme", "miktar": D(m), "birim": "Adet",
                "birim_fiyat": D(f), "iskonto_orani": D(0), "kdv_orani": D(20), **ek}

    bas = {"fatura_tarihi": bugun, "vade_tarihi": bugun, "depo": "ANA DEPO"}
    for ad, fiyat in (("A", 40), ("B", 60)):
        a = AlisFaturasiService.kaydet({**bas, "cari_id": ted, "odeme_tutari": D(0)},
                                       [satir(10, fiyat, lot_no=f"{kod}{ad}")])
        if not AlisFaturasiService.getir(a.id).onaylandi:
            AlisFaturasiService.onayla(a.id)
    lotlar = [x["lot_id"] for x in sls.secenekler(kod, "Adet", "ANA DEPO", bugun)["lotlar"]]
    if len(lotlar) != 2:
        raise RuntimeError(f"iki lot bekleniyordu: {lotlar}")
    istenen = {lotlar[0]: D(3), lotlar[1]: D(4)}
    f = SatisFaturasiService.kaydet({**bas, "cari_id": mus}, [satir(
        7, 100, lot_secim=sls.MANUEL, lot_tahsisleri=[{"lot_id": k, "miktar": v} for k, v in istenen.items()])])
    SatisFaturasiService.onayla(f.id)
    f = SatisFaturasiService.getir(f.id)
    gelen = {t["lot_id"]: t["miktar"] for t in sls.ozet_oku(f.id).get(f.satirlar[0].id, [])}
    if gelen != istenen:
        raise RuntimeError(f"lot dağılımı farklı: {gelen}")
    if f.id not in kayit_kaynagi.satis_kaynaklari([f.id]):
        raise RuntimeError("kayıt kaynağı okunamadı")
    if kasa:
        m = om.faturadan_kaydet("satis", f.id, tarih=bugun, tutar=D(100), odeme_sekli="NAKİT / KASA",
                                hesap=kasa, istek_anahtari=uuid.uuid4().hex)
        r = om.bul("makbuz", m.id)
        if [x[1] for x in r["faturalar"]] != [f.id]:
            raise RuntimeError("makbuz faturaya bağlanmadı")
        om.kalici_sil(om.silme_ozeti(r))
    t = time.monotonic()
    d = SatisFaturasiDialog(app, fatura=SatisFaturasiService.getir(f.id))
    _olaylari_isle(app)
    rapor.append(f"      kayıtlı satış faturası açılışı {time.monotonic() - t:.2f} sn; makbuz={'var' if kasa else 'kasa yok'}")
    return d


def _duzeltme_denetimi(app, rapor: list, mesajlar: list):
    import uuid
    from datetime import date
    from decimal import Decimal as D

    from sqlalchemy import select

    from alis_ui import AlisFaturasiDialog
    from app import SatisFaturasiDialog
    from database import kayit_kaynagi, satis_lot_service as sls
    from database.alis_faturasi_service import AlisFaturasiService as A
    from database.database import get_session
    from database.models.cari import Cari, SatisHareketi
    from database.models.finans import FinansHareketi, FinansHesabi
    from database.models.stok import StokHareketi, StokKarti
    from database.satis_faturasi_service import SatisFaturasiService as S
    from fatura_urun_aktar_service import urun_seciminden_aktar

    def kontrol(kosul, metin):
        if not kosul:
            raise RuntimeError(f"{metin} | son mesajlar: {mesajlar[-3:]}")

    ek = uuid.uuid4().hex[:5].upper()
    k1, k2 = f"R45{ek}", f"R35{ek}"
    adlar = {k1: "CANEX 45 CM RAY", k2: "CANEX 35 CM RAY"}
    bugun = date.today()
    with get_session() as s:
        for k, ad in adlar.items():
            s.add(StokKarti(stok_kodu=k, stok_adi=ad, birim="Takım", aktif=True, is_deleted=False))
        t = Cari(cari_kodu="DT" + ek, unvan=f"Düzeltme Tedarikçi {ek}", cari_turu="Tedarikçi", aktif=True)
        m = Cari(cari_kodu="DM" + ek, unvan=f"Düzeltme Müşteri {ek}", cari_turu="Müşteri", aktif=True)
        s.add_all([t, m])
        s.flush()
        ted, mus = t.id, m.id
        kasa = s.scalar(select(FinansHesabi.hesap_adi).where(FinansHesabi.hesap_turu == "KASA"))
        if not kasa:
            kasa = "DENEME KASA"
            s.add(FinansHesabi(hesap_adi=kasa, hesap_turu="KASA", aktif=True))

    def satir(k, miktar, fiyat):
        return {"urun_kodu": k, "urun_adi": adlar[k], "miktar": D(miktar), "birim": "Takım",
                "birim_fiyat": D(fiyat), "iskonto_orani": D(0), "kdv_orani": D(0)}

    def durum(no):
        with get_session() as s:
            h = [(x.id, x.lot_id, D(x.miktar)) for x in s.scalars(
                select(StokHareketi).where(StokHareketi.belge_no == no).order_by(StokHareketi.id))]
            c = [(abs(D(x.satis_tutari)), abs(D(x.kalan_acik_tutar))) for x in s.scalars(
                select(SatisHareketi).where(SatisHareketi.belge_no == no))]
            f = [(x.id, D(x.tutar)) for x in s.scalars(select(FinansHareketi).order_by(FinansHareketi.id))]
        return h, c, f

    def ac(sinif, fid, once=None):
        d = sinif(app)
        _olaylari_isle(app)
        d._fatura_listesini_ac()
        liste = d._bagli_fatura_liste_pencere
        kontrol(_bekle(app, lambda: liste.tablo.exists(str(fid))), f"fatura {fid} listede yok")
        if once:
            once(liste)
        liste.tablo.selection_set(str(fid))
        # Yeni satış formu varsayılan müşteriyle açılabilir; boş formdan geçişi onayla.
        d._fatura_form_kirli = False
        d._fatura_kirli_mi = lambda: False
        try:
            liste.seciliyi_ac()
        finally:
            del d._fatura_kirli_mi
        kontrol(_bekle(app, lambda: getattr(d.fatura, "id", None) == fid), "fatura listeden açılmadı")
        _bekle(app, lambda: False, 0.6)
        return d

    bas = {"fatura_tarihi": bugun, "vade_tarihi": bugun, "depo": "ANA DEPO"}
    a = A.kaydet({**bas, "cari_id": ted, "odeme_tutari": D(0)}, [satir(k1, 300, 240)])
    if not A.getir(a.id).onaylandi:
        A.onayla(a.id)
    a = A.getir(a.id)
    f = S.kaydet({**bas, "cari_id": mus}, [satir(k1, 100, 300)], tahsilat_verileri=[
        {"tahsilat_tarihi": bugun, "tutar": D(30000), "odeme_sekli": "NAKİT / KASA", "hesap": kasa}])
    S.onayla(f.id)
    f = S.getir(f.id)
    h0, c0, fin0 = durum(a.fatura_no)
    s0, sc0, _ = durum(f.fatura_no)
    kontrol(c0 == [(D(72000), D(72000))] and sc0 == [(D(30000), D(0))], f"başlangıç {c0} {sc0}")

    d = ac(AlisFaturasiDialog, a.id)
    kontrol(d._alis_kilitli() and d.duzelt_btn.winfo_manager(), "Düzelt düğmesi yok")
    kontrol(d.duzelt() and not d._alis_kilitli(), "düzeltme kipi açılmadı")
    i = d._alis_fatura_urun_ekle((k2, adlar[k2], "Takım"), None)
    d.alis_fatura_hucre_uygula(i, "miktar", "36")
    d.alis_fatura_hucre_uygula(i, "fiyat", "220")
    d.alis_fatura_hucre_uygula(i, "kdv", "0")
    kontrol(d.kaydet(), "alış düzeltmesi kaydedilemedi")
    d.destroy()
    h1, c1, fin1 = durum(a.fatura_no)
    kontrol(c1 == [(D(79920), D(79920))], f"cari farkı {c1}")
    kontrol(len(h1) == 2 and h1[:1] == h0 and h1[1][2] == 36, f"stok {h1}")
    kontrol(durum(f.fatura_no)[0] == s0 and fin1 == fin0, "bağlı satış veya ödeme değişti")

    d = ac(AlisFaturasiDialog, a.id)
    kontrol(len(d.satirlar) == 2 and d.satirlar[0]["satir_id"] == a.satirlar[0].id, "satırlar korunmadı")
    kontrol(D(d._alis_net_toplam) == D(79920), f"ekran toplamı {d._alis_net_toplam}")
    surum = d.fatura.row_version
    d.duzelt()
    kontrol(d.kaydet(), "tekrar kayıt başarısız")
    d.destroy()
    g = A.getir(a.id)
    kontrol(g.onaylandi and g.row_version == surum and durum(a.fatura_no) == (h1, c1, fin1),
            "değişikliksiz kayıt veriyi değiştirdi")
    rapor.append(f"      alış {a.fatura_no}: 72.000,00 → 79.920,00; cari farkı 7.920,00; "
                 "yeniden açma ve değişikliksiz kayıt doğru")

    kaynak = kayit_kaynagi.satis_kaynaklari([f.id])[f.id]

    def sutunlar(liste):
        gor = [liste.tablo.set(str(f.id), k) for k in ("satisi_giren", "kayit_kaynagi", "kayit_cihazi")]
        kontrol(not kaynak["eski"] and gor == [kaynak["kullanici"], kaynak["kaynak"], kaynak["cihaz"]],
                f"kaynak sütunları {gor} {kaynak}")
        rapor.append("      Satışı Giren / Kayıt Kaynağı / Cihaz: " + " / ".join(gor))

    d = ac(SatisFaturasiDialog, f.id, sutunlar)
    kontrol(d.duzelt_btn.winfo_manager() and d.duzelt() and not d._fatura_kilitli, "satış düzeltmesi açılmadı")
    lot = sls.secenekler(k1, "Takım", "ANA DEPO", bugun, duzeltme=(f.id, f.satirlar[0].id))["lotlar"]
    kontrol(lot and lot[0]["kullanilabilir"] == 300, f"lot seçimi kendi çıkışını saymadı {lot}")
    kontrol(d._duzeltmeyi_kaydet(bildirim=False), "satış değişikliksiz kayıt başarısız")
    kontrol(S.getir(f.id).row_version == f.row_version, "değişikliksiz satış kaydı veriyi değiştirdi")
    d.duzelt()
    i = urun_seciminden_aktar(d, (k2, adlar[k2], "Takım", 36, 300, "", 0))
    d.satirlar[i].update(miktar="2", birim_satis_fiyati="300", kdv_orani="0", fiyat_kdv_dahil=False)
    d._satir_listesini_yenile()
    d._toplamlari_guncelle()
    kontrol(D(d._hesaplanan_genel) == D(30600), f"satış ekran toplamı {d._hesaplanan_genel}")
    kontrol(d._duzeltmeyi_kaydet(bildirim=False), "satış düzeltmesi kaydedilemedi")
    d.destroy()
    s1, sc1, fin2 = durum(f.fatura_no)
    g = S.getir(f.id)
    kontrol(g.onaylandi and len(g.satirlar) == 2 and sc1 == [(D(30600), D(600))], f"satış farkı {sc1}")
    kontrol(s1[:1] == s0 and len(s1) == 2 and fin2 == fin0 and len(g.tahsilatlar) == 1,
            "satış stoğu veya tahsilat bozuldu")
    rapor.append(f"      tahsil edilmiş satış {f.fatura_no}: 30.000,00 → 30.600,00; açık 600,00; "
                 "tahsilat değişmedi")
    return ac(SatisFaturasiDialog, f.id)


def _stok_yukle(stok_id: int):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from database.database import get_session
    from database.models.stok import StokKarti

    with get_session() as session:
        stok = session.scalar(
            select(StokKarti)
            .where(StokKarti.id == stok_id)
            .options(
                selectinload(StokKarti.fiyatlar),
                selectinload(StokKarti.lotlar),
                selectinload(StokKarti.birimler),
                selectinload(StokKarti.barkodlar),
                selectinload(StokKarti.resimler),
            )
        )
        session.expunge(stok)
        return stok
