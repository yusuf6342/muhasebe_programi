"""Finans > Banka İşlemleri > Tahsilat Evrakları.

Mevcut tahsilat makbuzu ve cari tahsilat işlemini okur. Açılış, arama ve
dışa aktarma para, avans veya kapatma yazmaz.
"""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from tkinter import messagebox, ttk

from sqlalchemy import func, select, text

from database.database import get_session
from database.kasa_hareket_cari import _modelleri_hazirla
from database.models.cari import Cari, CariIslem, CariKapatma
from database.models.finans import (
    FinansHesabi,
    KasaMakbuzu,
    KasaMakbuzSatiri,
    SatisFaturaMakbuzBagi,
)

TOLERANS = Decimal("0.01")
KOLONLAR = (
    "tarih",
    "saat",
    "belge",
    "cari",
    "kaynak",
    "odeme",
    "kullanilan",
    "kalan",
    "durum",
    "islem",
)
BASLIKLAR = {
    "tarih": "Tarih",
    "saat": "İşlem Saati",
    "belge": "Belge / Makbuz No",
    "cari": "Cari Kod / Adı",
    "kaynak": "Kaynak Türü / Hesap",
    "odeme": "Ödeme",
    "kullanilan": "Kullanılan Pay",
    "kalan": "Kalan Avans",
    "durum": "Durum",
    "islem": "İşlem",
}


def _kurus(v) -> Decimal:
    return Decimal(v or 0).quantize(TOLERANS)


def _para(v) -> str:
    metin = f"{_kurus(v):,.2f}"
    return metin.replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih(v) -> str:
    if isinstance(v, datetime):
        v = v.date()
    return v.strftime("%d.%m.%Y") if isinstance(v, date) else ""


def _tarih_oku(metin: str):
    raw = (metin or "").strip()
    if not raw:
        return None
    return datetime.strptime(raw, "%d.%m.%Y").date()


def _durum(odeme: Decimal, kullanilan: Decimal) -> str:
    kalan = _kurus(odeme - kullanilan)
    if kullanilan <= TOLERANS and odeme > TOLERANS:
        return "Avans"
    if kalan <= TOLERANS:
        return "Kapandı"
    return "Kısmi"


def tahsilat_evraklarini_oku(session) -> list[dict]:
    """Makbuz ve cari tahsilatını tek satırda birleştirir. Yazmaz."""
    _modelleri_hazirla()
    cariler = {
        int(i): (kod or "", unvan or "")
        for i, kod, unvan in session.execute(select(Cari.id, Cari.cari_kodu, Cari.unvan)).all()
    }
    hesaplar = {
        int(i): ad or ""
        for i, ad in session.execute(select(FinansHesabi.id, FinansHesabi.hesap_adi)).all()
    }
    islemler = session.execute(
        select(
            CariIslem.id,
            CariIslem.belge_no,
            CariIslem.cari_id,
            CariIslem.tarih,
            CariIslem.alacak,
            CariIslem.hesap_adi,
        ).where(CariIslem.islem_turu == "Tahsilat", CariIslem.alacak > 0)
    ).all()
    makbuzlar = session.execute(
        select(
            KasaMakbuzu.id,
            KasaMakbuzu.belge_no,
            KasaMakbuzu.cari_id,
            KasaMakbuzu.tarih,
            KasaMakbuzu.tutar,
            KasaMakbuzu.finans_hesap_id,
            KasaMakbuzu.durum,
        ).where(KasaMakbuzu.makbuz_turu == "TAHSILAT", KasaMakbuzu.durum != "IPTAL")
    ).all()
    sekiller: dict[int, set[str]] = {}
    for mid, sekil in session.execute(
        select(KasaMakbuzSatiri.makbuz_id, KasaMakbuzSatiri.odeme_sekli)
    ).all():
        if sekil:
            sekiller.setdefault(int(mid), set()).add(str(sekil))
    kap_hedef: dict[tuple, Decimal] = {}
    kap_top: dict[tuple, Decimal] = {}
    for belge, cari, hedef, tutar in session.execute(
        select(
            CariKapatma.kaynak_belge_no,
            CariKapatma.cari_id,
            CariKapatma.hedef_belge_no,
            func.sum(CariKapatma.tutar),
        ).where(CariKapatma.iptal.is_(False)).group_by(
            CariKapatma.kaynak_belge_no, CariKapatma.cari_id, CariKapatma.hedef_belge_no
        )
    ).all():
        kap_hedef[(belge, int(cari), hedef)] = _kurus(tutar)
        anahtar = (belge, int(cari))
        kap_top[anahtar] = kap_top.get(anahtar, Decimal("0")) + _kurus(tutar)
    baglar: dict[tuple, list[tuple[str, Decimal]]] = {}
    for belge, cari, fatura, kapanan in session.execute(
        select(
            KasaMakbuzu.belge_no,
            KasaMakbuzu.cari_id,
            SatisFaturaMakbuzBagi.fatura_no,
            SatisFaturaMakbuzBagi.fatura_kapanan,
        ).join(SatisFaturaMakbuzBagi, SatisFaturaMakbuzBagi.makbuz_id == KasaMakbuzu.id)
    ).all():
        baglar.setdefault((belge, int(cari)), []).append((fatura, _kurus(kapanan)))

    def kullanilan_pay(belge: str, cari: int) -> Decimal:
        toplam = kap_top.get((belge, cari), Decimal("0"))
        for fatura, kapanan in baglar.get((belge, cari), []):
            kayitli = kap_hedef.get((belge, cari, fatura), Decimal("0"))
            fark = _kurus(kapanan - kayitli)
            if fark > TOLERANS:
                toplam += fark
        return _kurus(toplam)

    def cari_metin(cid: int) -> str:
        kod, ad = cariler.get(int(cid), ("", ""))
        return f"{kod} {ad}".strip()

    grup: dict[tuple, dict] = {}
    for iid, belge, cari, tarih, alacak, hesap_adi in islemler:
        anahtar = ((belge or "").strip(), int(cari))
        satir = grup.get(anahtar)
        if satir is None:
            satir = {
                "belge": anahtar[0],
                "cari_id": anahtar[1],
                "cari": cari_metin(anahtar[1]),
                "tarih": tarih,
                "odeme": Decimal("0"),
                "islem_idler": [],
                "makbuz_id": None,
                "hesap": (hesap_adi or "").strip(),
                "sekiller": set(),
            }
            grup[anahtar] = satir
        satir["odeme"] += _kurus(alacak)
        satir["islem_idler"].append(int(iid))
        if tarih and (satir["tarih"] is None or tarih < satir["tarih"]):
            satir["tarih"] = tarih
        if hesap_adi and not satir["hesap"]:
            satir["hesap"] = hesap_adi.strip()
    for mid, belge, cari, tarih, tutar, hesap_id, _makbuz_durum in makbuzlar:
        anahtar = ((belge or "").strip(), int(cari))
        satir = grup.get(anahtar)
        if satir is None:
            satir = {
                "belge": anahtar[0],
                "cari_id": anahtar[1],
                "cari": cari_metin(anahtar[1]),
                "tarih": tarih,
                "odeme": _kurus(tutar),
                "islem_idler": [],
                "makbuz_id": int(mid),
                "hesap": hesaplar.get(int(hesap_id), ""),
                "sekiller": set(sekiller.get(int(mid), set())),
            }
            grup[anahtar] = satir
            continue
        satir["makbuz_id"] = int(mid)
        satir["sekiller"] = set(sekiller.get(int(mid), set()))
        if not satir["hesap"]:
            satir["hesap"] = hesaplar.get(int(hesap_id), "")
    satirlar = []
    for satir in grup.values():
        odeme = _kurus(satir["odeme"])
        kullanilan = kullanilan_pay(satir["belge"], satir["cari_id"])
        kalan = _kurus(odeme - kullanilan)
        tur = "Tahsilat Makbuzu" if satir["makbuz_id"] else "Cari işlem"
        sekil = ", ".join(sorted(satir["sekiller"]))
        kaynak = " · ".join(p for p in (tur, sekil, satir["hesap"]) if p)
        islem = ", ".join(str(i) for i in satir["islem_idler"])
        if satir["makbuz_id"]:
            islem = (islem + f" · makbuz {satir['makbuz_id']}").strip(" ·")
        satirlar.append(
            {
                **satir,
                "odeme": odeme,
                "kullanilan": kullanilan,
                "kalan": kalan,
                "durum": _durum(odeme, kullanilan),
                "kaynak": kaynak,
                "islem": islem or "—",
            }
        )
    from database.islem_saati import BILINMIYOR
    from database.tahsilat_saati import belge_saatleri

    saatler = belge_saatleri(session, [s["belge"] for s in satirlar])
    for satir in satirlar:
        saat = saatler.get(satir["belge"])
        satir["saat"] = saat or ""
        satir["saat_goster"] = saat or BILINMIYOR
    from database.islem_siralama import zaman_sirala

    return zaman_sirala(satirlar, lambda s: s["tarih"], lambda s: s.get("saat"),
                        lambda s: _kimlik(s)[1], kaynak=lambda s: _kimlik(s)[0])


def _kimlik(s: dict) -> tuple[str, int]:
    if s.get("makbuz_id"):
        return ("kasa_makbuzlari", int(s["makbuz_id"]))
    return ("cari_islemleri", max(s.get("islem_idler") or [0]))


def _uygun(satir: dict, belge: str, cari: str, kaynak: str, durum: str, bas, bit) -> bool:
    if belge and belge.casefold() not in (satir["belge"] or "").casefold():
        return False
    if cari and cari.casefold() not in (satir["cari"] or "").casefold():
        return False
    if kaynak and kaynak.casefold() not in (satir["kaynak"] or "").casefold():
        return False
    if durum and durum != "Tümü" and satir["durum"] != durum:
        return False
    if bas and satir["tarih"] and satir["tarih"] < bas:
        return False
    if bit and satir["tarih"] and satir["tarih"] > bit:
        return False
    return True


def tahsilat_evraklari_sayfasi_goster(app):
    app._icerigi_temizle()
    if hasattr(app, "nav_sayfa_isaretle"):
        from finans_ui import banka_islemleri_menusu_goster

        app.nav_sayfa_isaretle(lambda: tahsilat_evraklari_sayfasi_goster(app))
    else:
        banka_islemleri_menusu_goster = None
    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="TAHSİLAT EVRAKLARI", style="Baslik.TLabel").pack(side="left")

    def geri():
        from finans_ui import banka_islemleri_menusu_goster as menu

        menu(app)

    ttk.Button(ust, text="← Banka İşlemleri", command=geri).pack(side="right")
    ttk.Label(
        app.icerik,
        text=(
            "Kayıtlı tahsilat makbuzları ve cari tahsilat işlemleri. "
            "Açılışta tüm tarihler gelir. Satış iadesi bu listede yoktur. "
            "Arama ve evrak açma para yazmaz."
        ),
        wraplength=920,
    ).pack(anchor="w", pady=(8, 4))

    filtre = ttk.Frame(app.icerik)
    filtre.pack(fill="x", pady=(0, 6))
    ttk.Label(filtre, text="Belge").pack(side="left")
    belge_var = tk.StringVar()
    ttk.Entry(filtre, textvariable=belge_var, width=18).pack(side="left", padx=(4, 8))
    ttk.Label(filtre, text="Cari").pack(side="left")
    cari_var = tk.StringVar()
    ttk.Entry(filtre, textvariable=cari_var, width=18).pack(side="left", padx=(4, 8))
    ttk.Label(filtre, text="Kaynak / hesap").pack(side="left")
    kaynak_var = tk.StringVar()
    ttk.Entry(filtre, textvariable=kaynak_var, width=16).pack(side="left", padx=(4, 8))
    ttk.Label(filtre, text="Durum").pack(side="left")
    durum_var = tk.StringVar(value="Tümü")
    ttk.Combobox(
        filtre, textvariable=durum_var, width=10, state="readonly",
        values=("Tümü", "Kapandı", "Kısmi", "Avans"),
    ).pack(side="left", padx=(4, 8))
    ttk.Label(filtre, text="Tarih").pack(side="left")
    bas_var = tk.StringVar()
    bit_var = tk.StringVar()
    ttk.Entry(filtre, textvariable=bas_var, width=12).pack(side="left", padx=(4, 2))
    ttk.Label(filtre, text="–").pack(side="left")
    ttk.Entry(filtre, textvariable=bit_var, width=12).pack(side="left", padx=(2, 8))

    ozet = ttk.Label(app.icerik, text="")
    ozet.pack(anchor="w")
    cerceve = ttk.Frame(app.icerik)
    cerceve.pack(fill="both", expand=True, pady=4)
    tablo = ttk.Treeview(cerceve, columns=KOLONLAR, show="headings", selectmode="browse")
    for kolon, gen in (
        ("tarih", 90), ("saat", 110), ("belge", 150), ("cari", 220), ("kaynak", 220),
        ("odeme", 110), ("kullanilan", 110), ("kalan", 110), ("durum", 80), ("islem", 160),
    ):
        tablo.heading(kolon, text=BASLIKLAR[kolon])
        tablo.column(kolon, width=gen, anchor="e" if kolon in ("odeme", "kullanilan", "kalan") else "w")
    kaydir = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
    tablo.configure(yscrollcommand=kaydir.set)
    tablo.pack(side="left", fill="both", expand=True)
    kaydir.pack(side="right", fill="y")

    tum: list[dict] = []
    gorunen: list[dict] = []
    by_iid: dict[str, dict] = {}

    def yukle():
        tum.clear()
        try:
            with get_session() as session:
                session.execute(text("SET TRANSACTION READ ONLY"))
                tum.extend(tahsilat_evraklarini_oku(session))
        except Exception as hata:
            messagebox.showerror("Tahsilat evrakları", str(hata), parent=app)
            return
        goster()

    def goster():
        try:
            bas = _tarih_oku(bas_var.get())
            bit = _tarih_oku(bit_var.get())
        except ValueError:
            messagebox.showerror("Tarih", "Tarih GG.AA.YYYY olmalıdır. Boş bırakılırsa tüm tarihler aranır.", parent=app)
            return
        from islem_liste_sira_ui import gorunum_al, gorunum_ver

        gorunum = gorunum_al(tablo)
        gorunen.clear()
        by_iid.clear()
        for item in tablo.get_children():
            tablo.delete(item)
        for satir in tum:
            if not _uygun(
                satir, belge_var.get().strip(), cari_var.get().strip(),
                kaynak_var.get().strip(), durum_var.get(), bas, bit,
            ):
                continue
            kaynak_t, kid = _kimlik(satir)
            iid = f"{kaynak_t}:{kid}"
            gorunen.append(satir)
            by_iid[iid] = satir
            tablo.insert(
                "",
                "end",
                iid=iid,
                values=(
                    _tarih(satir["tarih"]),
                    satir.get("saat_goster") or "Saati bilinmiyor",
                    satir["belge"],
                    satir["cari"],
                    satir["kaynak"],
                    _para(satir["odeme"]),
                    _para(satir["kullanilan"]),
                    _para(satir["kalan"]),
                    satir["durum"],
                    satir["islem"],
                ),
            )
        gorunum_ver(tablo, gorunum)
        ozet.configure(
            text=f"{len(gorunen)} evrak listeleniyor · kaynak {len(tum)} tahsilat · tüm eşleşen satırlar ekranda"
        )

    def secili():
        secim = tablo.selection()
        if not secim:
            messagebox.showinfo("Tahsilat", "Bir evrak satırı seçin.", parent=app)
            return None
        return by_iid.get(secim[0])

    def evrak_ac(_e=None):
        satir = secili()
        if not satir:
            return "break"
        from belge_onizleme_ui import hareket_belgeyi_ac

        if satir["makbuz_id"]:
            from database.database import get_session as _get_session
            from database.models.finans import KasaMakbuzu

            with _get_session() as session:
                mk = session.get(KasaMakbuzu, int(satir["makbuz_id"]))
                uyumlu = (
                    mk is not None
                    and (mk.belge_no or "").strip() == str(satir["belge"] or "").strip()
                    and int(mk.cari_id or 0) == int(satir["cari_id"] or 0)
                )
            if not uyumlu:
                messagebox.showerror(
                    "Evrak",
                    f"{satir['belge']} makbuzunun kaydı silinmiş veya değişmiş. "
                    "Listeyi yenileyin. Başka evrak açılmadı.",
                    parent=app,
                )
                return "break"
            acildi = hareket_belgeyi_ac(
                app, "Tahsilat Makbuzu", satir["belge"], kaynak="tahsilat_evraklari",
                cari_id=satir["cari_id"],
            )
        else:
            from kapatma_detay_ui import kapatma_detayi_ac

            kapatma_detayi_ac(app, satir["belge"], satir["cari_id"])
            acildi = True
        if not acildi:
            messagebox.showinfo(
                "Evrak",
                f"{satir['belge']} için açılabilir evrak bulunamadı. İşlem: {satir['islem']}",
                parent=app,
            )
        return "break"

    def kapatma_ac():
        satir = secili()
        if not satir:
            return
        from kapatma_detay_ui import kapatma_detayi_ac

        kapatma_detayi_ac(app, satir["belge"], satir["cari_id"])

    def excel():
        from banka_hareket_araclar_ui import excel_e_gonder

        excel_e_gonder(
            app,
            "Tahsilat evrakları",
            [ozet.cget("text"), "Satış iadesi dahil değildir. Tutarlar okuma anındaki kayıtlardır."],
            [
                (BASLIKLAR[k], "sayi" if k in ("odeme", "kullanilan", "kalan") else "tarih" if k == "tarih" else "metin")
                for k in KOLONLAR
            ],
            [
                (
                    s["tarih"], s.get("saat_goster") or s.get("saat") or "", s["belge"], s["cari"], s["kaynak"],
                    float(s["odeme"]), float(s["kullanilan"]), float(s["kalan"]),
                    s["durum"], s["islem"],
                )
                for s in gorunen
            ],
            dosya_adi="tahsilat_evraklari",
        )

    tablo.bind("<Double-1>", evrak_ac)
    tablo.bind("<Return>", evrak_ac)
    alt = ttk.Frame(app.icerik)
    alt.pack(fill="x", pady=6)
    ttk.Button(alt, text="Göster", command=goster).pack(side="left")
    ttk.Button(alt, text="Yenile", command=yukle).pack(side="left", padx=8)
    ttk.Button(alt, text="Evrakı Aç", command=evrak_ac).pack(side="left")
    ttk.Button(alt, text="Kapatma Detayı", command=kapatma_ac).pack(side="left", padx=8)
    ttk.Button(alt, text="Excel", command=excel).pack(side="left")
    yukle()
