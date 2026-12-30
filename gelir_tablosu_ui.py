"""Özet Tablolar → Gelir Tablosu — otomatik yenileme, karşılaştırma, gider grubu ağacı."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from tkinter import messagebox, ttk
import tkinter as tk

from database.rapor_service import MALIYET_YONTEMLERI_RAPOR, RaporService
from database.gider_rapor_service import onceki_es_donem
from ui_takvim import takvim_butonu


def _para(tutar) -> str:
    if tutar is None:
        return "—"
    return f"{float(tutar or 0):,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")


def _yuz(v) -> str:
    if v is None:
        return "—"
    return f"%{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih_oku(entry, *, zorunlu: bool = True) -> date | None:
    metin = (entry.get() or "").strip()
    if not metin:
        if zorunlu:
            raise ValueError("Tarih zorunludur.")
        return None
    return datetime.strptime(metin, "%d.%m.%Y").date()


def gelir_tablosu_sayfasi_goster(app, *, baslangic=None, bitis=None, maliyet_yontemi=None):
    from ozet_tablolar_ui import _ozet_tablolar_menu_isaretle, ozet_tablolar_menusu_goster

    app._icerigi_temizle()
    _ozet_tablolar_menu_isaretle(app)

    ust = ttk.Frame(app.icerik)
    ust.pack(fill="x")
    ttk.Label(ust, text="GELİR TABLOSU", style="Baslik.TLabel").pack(side="left")
    ttk.Button(ust, text="← Özet Tablolar Menüsü", command=lambda: ozet_tablolar_menusu_goster(app)).pack(
        side="right"
    )

    ttk.Label(
        app.icerik,
        text=(
            "Ürün brüt kârı = maliyeti bilinen ürün neti − ürün SMM. Hizmet geliri bu rakamın dışındadır. "
            "Toplam brüt kâr = ürün brüt kârı + doğrulanmış hizmet katkısı + banka geliri. "
            "Maliyeti bulunamayan tutar kesin kâr değildir. "
            "Giderler karttaki güncel gider sınıfına göredir (eski rapor grubu kullanılmaz). "
            "Gelir veya gider tutarına bir kez tıklayınca o kalemin evrakları açılır."
        ),
    ).pack(anchor="w", pady=(8, 4))

    filtre = ttk.Frame(app.icerik)
    filtre.pack(fill="x", pady=(4, 2))

    ttk.Label(filtre, text="A başlangıç:").pack(side="left")
    b_c = ttk.Frame(filtre)
    b_c.pack(side="left")
    baslangic_e = ttk.Entry(b_c, width=11)
    baslangic_e.pack(side="left")
    bugun = date.today()
    bas_ilk = baslangic or date(bugun.year, 1, 1)
    bit_ilk = bitis or bugun
    baslangic_e.insert(0, bas_ilk.strftime("%d.%m.%Y") if hasattr(bas_ilk, "strftime") else str(bas_ilk))
    takvim_butonu(b_c, baslangic_e)

    ttk.Label(filtre, text="A bitiş:").pack(side="left", padx=(8, 0))
    e_c = ttk.Frame(filtre)
    e_c.pack(side="left")
    bitis_e = ttk.Entry(e_c, width=11)
    bitis_e.pack(side="left")
    bitis_e.insert(0, bit_ilk.strftime("%d.%m.%Y") if hasattr(bit_ilk, "strftime") else str(bit_ilk))
    takvim_butonu(e_c, bitis_e)
    baslangic = baslangic_e
    bitis = bitis_e

    karsilastir_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(filtre, text="Karşılaştır", variable=karsilastir_var).pack(side="left", padx=(12, 4))

    ttk.Label(filtre, text="B başlangıç:").pack(side="left")
    bb_c = ttk.Frame(filtre)
    bb_c.pack(side="left")
    b_bas = ttk.Entry(bb_c, width=11)
    b_bas.pack(side="left")
    takvim_butonu(bb_c, b_bas)

    ttk.Label(filtre, text="B bitiş:").pack(side="left", padx=(8, 0))
    be_c = ttk.Frame(filtre)
    be_c.pack(side="left")
    b_bit = ttk.Entry(be_c, width=11)
    b_bit.pack(side="left")
    takvim_butonu(be_c, b_bit)

    def _onceki_es():
        try:
            a, z = onceki_es_donem(_tarih_oku(baslangic), _tarih_oku(bitis))
            b_bas.delete(0, "end")
            b_bas.insert(0, a.strftime("%d.%m.%Y"))
            b_bit.delete(0, "end")
            b_bit.insert(0, z.strftime("%d.%m.%Y"))
            karsilastir_var.set(True)
            _zamanla_yenile()
        except Exception as exc:
            messagebox.showwarning("Tarih", str(exc), parent=app)

    ttk.Button(filtre, text="Önceki eş dönem", command=_onceki_es).pack(side="left", padx=6)

    filtre2 = ttk.Frame(app.icerik)
    filtre2.pack(fill="x", pady=(2, 4))
    ttk.Label(filtre2, text="Sınıf:").pack(side="left")
    sinif_var = tk.StringVar(value="Tümü")
    sinif_kutu = ttk.Combobox(
        filtre2,
        textvariable=sinif_var,
        width=28,
        state="readonly",
        values=(
            "Tümü",
            "İşletme giderleri",
            "Personel giderleri",
            "Finans ve mali giderler",
            "Araç giderleri",
            "Sınıflandırılmamış giderler",
        ),
    )
    sinif_kutu.pack(side="left", padx=(4, 10))
    ttk.Label(filtre2, text="Kısayol:").pack(side="left")

    def _kisayol(mod: str):
        from database.islem_saati import bugun_istanbul
        from database.rapor_donem import donem_hesap_araligi

        anahtar = {"bu_ay": "bu_ay", "onceki_ay": "gecen_ay", "yilbasi": "bu_yil"}.get(mod)
        if anahtar is None:
            return
        b, e = donem_hesap_araligi(anahtar, bugun_istanbul())
        baslangic.delete(0, "end")
        baslangic.insert(0, b.strftime("%d.%m.%Y"))
        bitis.delete(0, "end")
        bitis.insert(0, e.strftime("%d.%m.%Y"))
        _zamanla_yenile()

    for metin, mod in (("Bu ay", "bu_ay"), ("Önceki ay", "onceki_ay"), ("Yılbaşından bugüne", "yilbasi")):
        ttk.Button(filtre2, text=metin, command=lambda m=mod: _kisayol(m)).pack(side="left", padx=2)

    def _ortak_kisayol(anahtar):
        from database.islem_saati import bugun_istanbul
        from database.rapor_donem import donem_hesap_araligi

        b, e = donem_hesap_araligi(anahtar, bugun_istanbul())
        baslangic.delete(0, "end")
        baslangic.insert(0, b.strftime("%d.%m.%Y"))
        bitis.delete(0, "end")
        bitis.insert(0, e.strftime("%d.%m.%Y"))
        _zamanla_yenile()

    for anahtar, etiket in (("bugun", "Bugün"), ("bu_hafta", "Bu Hafta"), ("gecen_hafta", "Geçen Hafta")):
        ttk.Button(filtre2, text=etiket, command=lambda a=anahtar: _ortak_kisayol(a)).pack(side="left", padx=2)

    ttk.Label(filtre2, text="Stok maliyet:").pack(side="left", padx=(12, 0))
    yontem = ttk.Combobox(filtre2, values=list(MALIYET_YONTEMLERI_RAPOR), state="readonly", width=28)
    yontem.set(maliyet_yontemi if maliyet_yontemi in MALIYET_YONTEMLERI_RAPOR else "FIFO")
    yontem.pack(side="left", padx=6)

    ttk.Label(filtre2, text="Kalem ara:").pack(side="left", padx=(12, 0))
    kalem_ara = ttk.Entry(filtre2, width=16)
    kalem_ara.pack(side="left", padx=4)
    kalem_ara_btn = ttk.Frame(filtre2)
    kalem_ara_btn.pack(side="left")

    durum_etiket = ttk.Label(app.icerik, text="", font=("Segoe UI", 9))
    durum_etiket.pack(anchor="w")
    ozet_etiket = ttk.Label(app.icerik, text="", font=("Segoe UI", 10, "bold"))
    ozet_etiket.pack(anchor="w", pady=(0, 4))
    gorunum_ozet = ttk.Label(app.icerik, text="", font=("Segoe UI", 9), foreground="#1a237e")
    gorunum_ozet.pack(anchor="w")

    govde = ttk.Frame(app.icerik)
    govde.pack(fill="both", expand=True, pady=(4, 0))
    govde.columnconfigure(0, weight=1)
    govde.rowconfigure(0, weight=1)

    kolonlar = ("kalem", "b_tutar", "a_tutar", "fark", "yuzde")
    tablo = ttk.Treeview(govde, columns=kolonlar, show="tree headings", selectmode="browse")
    tablo.heading("#0", text="")
    tablo.column("#0", width=28, minwidth=24, stretch=False)
    tablo.heading("kalem", text="Gelir / Gider kalemi", anchor="w")
    tablo.heading("b_tutar", text="B tutarı", anchor="e")
    tablo.heading("a_tutar", text="A tutarı", anchor="e")
    tablo.heading("fark", text="Fark (A−B)", anchor="e")
    tablo.heading("yuzde", text="Değişim %", anchor="e")
    for k, w in (("kalem", 360), ("b_tutar", 120), ("a_tutar", 120), ("fark", 110), ("yuzde", 90)):
        tablo.column(k, width=w, anchor="e" if k != "kalem" else "w", stretch=(k == "kalem"))
    dikey = ttk.Scrollbar(govde, orient="vertical", command=tablo.yview)
    tablo.configure(yscrollcommand=dikey.set)
    tablo.grid(row=0, column=0, sticky="nsew")
    dikey.grid(row=0, column=1, sticky="ns")

    stil = ttk.Style()
    stil.configure("GelirTablo.Treeview", font=("Segoe UI", 9), rowheight=24)
    stil.configure("GelirTablo.Treeview.Heading", font=("Segoe UI", 9, "bold"))
    tablo.configure(style="GelirTablo.Treeview")
    tablo.tag_configure("baslik", font=("Segoe UI", 9, "bold"), background="#d9e2ec")
    tablo.tag_configure("ara_toplam", font=("Segoe UI", 9, "bold"), background="#eef2f6")
    tablo.tag_configure("toplam", font=("Segoe UI", 10, "bold"), background="#c5d4e8")
    tablo.tag_configure("eski", foreground="#888888")

    not_etiket = ttk.Label(app.icerik, text="", wraplength=960, foreground="#555555")
    not_etiket.pack(anchor="w", pady=(6, 0))

    durum = {"istek": 0, "timer": None, "son_basarili": None, "kapali": False}

    def _sinif_kodu() -> str:
        return {
            "Tümü": "",
            "İşletme giderleri": "ISLETME",
            "Personel giderleri": "PERSONEL",
            "Finans ve mali giderler": "FINANS_MALI",
            "Araç giderleri": "ARAC",
            "Sınıflandırılmamış giderler": "SINIFSIZ",
        }.get(sinif_var.get(), "")

    def _kalem_ara_uygula(_e=None):
        veri = durum.get("son_basarili")
        if not veri:
            return
        kf = (kalem_ara.get() or "").strip()
        _tabloyu_doldur(
            tablo,
            veri,
            karsilastir=bool(veri.get("karsilastirma")),
            kalem_filtre=kf,
            sinif_kod=_sinif_kodu(),
        )
        if kf:
            gorunum_ozet.configure(
                text=f"Görüntü filtresi: «{kf}» — ara toplam / net sonuç satırları korunur"
            )
        else:
            gorunum_ozet.configure(text="")

    def _kalem_ara_temizle():
        kalem_ara.delete(0, "end")
        _kalem_ara_uygula()

    ttk.Button(kalem_ara_btn, text="Ara", command=_kalem_ara_uygula).pack(side="left", padx=2)
    ttk.Button(kalem_ara_btn, text="Temizle", command=_kalem_ara_temizle).pack(side="left", padx=2)
    kalem_ara.bind("<Return>", _kalem_ara_uygula)
    sinif_kutu.bind("<<ComboboxSelected>>", _kalem_ara_uygula)

    def _sutun_gorunum():
        if karsilastir_var.get():
            tablo.heading("a_tutar", text="A tutarı")
            tablo.heading("b_tutar", text="B tutarı")
            for k in ("b_tutar", "fark", "yuzde"):
                tablo.column(k, width=110 if k != "yuzde" else 90)
        else:
            tablo.heading("a_tutar", text="Tutar")
            for k in ("b_tutar", "fark", "yuzde"):
                tablo.column(k, width=0, minwidth=0, stretch=False)

    def _istek_param():
        b = _tarih_oku(baslangic, zorunlu=True)
        e = _tarih_oku(bitis, zorunlu=True)
        if b > e:
            raise ValueError("A başlangıcı bitişten sonra olamaz.")
        bb = be = None
        if karsilastir_var.get():
            bb = _tarih_oku(b_bas, zorunlu=True)
            be = _tarih_oku(b_bit, zorunlu=True)
            if bb > be:
                raise ValueError("B başlangıcı bitişten sonra olamaz.")
        return b, e, bb, be, (yontem.get() or "FIFO").strip()

    def doldur():
        if durum["kapali"] or not app.winfo_exists():
            return
        durum["istek"] += 1
        istek = durum["istek"]
        try:
            b, e, bb, be, yontem_adi = _istek_param()
        except ValueError as exc:
            durum_etiket.configure(text=f"Hata: {exc}")
            return
        _sutun_gorunum()
        durum_etiket.configure(text="Hesaplanıyor…")
        if durum["son_basarili"]:
            # Eski sonuç soluk kalabilir; yeni sonuç gelince değişir
            pass

        def _yukle():
            return RaporService.gelir_tablosu(
                baslangic=b,
                bitis=e,
                maliyet_yontemi=yontem_adi,
                karsilastirma_baslangic=bb,
                karsilastirma_bitis=be,
            )

        def _ok(veri):
            if istek != durum["istek"] or durum["kapali"] or not app.winfo_exists():
                return
            durum["son_basarili"] = veri
            _tabloyu_doldur(
                tablo,
                veri,
                karsilastir=bool(veri.get("karsilastirma")),
                kalem_filtre=(kalem_ara.get() or "").strip(),
                sinif_kod=_sinif_kodu(),
            )
            o = veri["ozet"]
            k = o.get("yonetim_sonucu", o.get("net_kar"))
            # Özet her zaman servis toplamı — görünür kalem satırlarından yeniden hesaplanmaz
            ozet_etiket.configure(
                text=(
                    f"A {veri['baslangic'].strftime('%d.%m.%Y')}–{veri['bitis'].strftime('%d.%m.%Y')}"
                    + (
                        f"  |  B {veri['karsilastirma']['baslangic'].strftime('%d.%m.%Y')}–"
                        f"{veri['karsilastirma']['bitis'].strftime('%d.%m.%Y')}"
                        if veri.get("karsilastirma")
                        else ""
                    )
                    + f"  |  {veri['maliyet_yontemi']}  |  "
                    f"Net satış {_para(o['net_satislar'])}  |  SMM {_para(o['smm'])}  |  "
                    f"Brüt kâr {_para(o['brut_kar'])}  |  "
                    f"Toplam brüt kâr {_para(o.get('toplam_brut_kar'))}"
                    + (
                        f" (kapsam; bulunamayan {_para(o.get('sifir_eksik_satis'))} TL kesin değil)"
                        if o.get("kar_eksik")
                        else ""
                    )
                    + f"  |  Vergi öncesi yönetim sonucu {_para(k)}"
                )
            )
            kf = (kalem_ara.get() or "").strip()
            if kf:
                gorunum_ozet.configure(
                    text=f"Görüntü filtresi: «{kf}» — ara toplam / net sonuç satırları korunur"
                )
            else:
                gorunum_ozet.configure(text="")
            durum_etiket.configure(
                text=f"Güncel · {veri.get('hesap_zamani', datetime.now()).strftime('%H:%M:%S')}"
            )
            not_etiket.configure(text=veri.get("notlar") or "")

        def _err(exc):
            if istek != durum["istek"] or not app.winfo_exists():
                return
            durum_etiket.configure(text="Güncel değil — sorgu hatası")
            messagebox.showerror("Gelir Tablosu", str(exc), parent=app)

        from ui_bg import arka_planda

        arka_planda(app, _yukle, on_ok=_ok, on_err=_err)

    def _zamanla_yenile(_e=None):
        if durum["timer"] is not None:
            try:
                app.after_cancel(durum["timer"])
            except Exception:
                pass
        durum["timer"] = app.after(400, doldur)

    def _focus_yenile(_e=None):
        # Tamamlanmış tarihlerde yenile
        try:
            _istek_param()
        except ValueError:
            return
        _zamanla_yenile()

    alt = ttk.Frame(app.icerik)
    alt.pack(fill="x", pady=8)
    ttk.Button(alt, text="Yenile", command=doldur).pack(side="right")

    for w in (baslangic, bitis, b_bas, b_bit):
        w.bind("<FocusOut>", _focus_yenile)
        w.bind("<Return>", _focus_yenile)
    yontem.bind("<<ComboboxSelected>>", lambda _e: _zamanla_yenile())
    karsilastir_var.trace_add("write", lambda *_a: _zamanla_yenile())

    def _surum_kontrol():
        if durum["kapali"] or not app.winfo_exists():
            return
        # Hafif yenileme — hareketli «bu ay / yılbaşı» gün değişimi
        try:
            b = _tarih_oku(baslangic)
            e = _tarih_oku(bitis)
            if e == date.today() - timedelta(days=1) or b.day == 1:
                pass
        except Exception:
            pass
        app.after(15000, _surum_kontrol)

    def _kapanis(e=None):
        if e is None or e.widget in (app, tablo):
            durum["kapali"] = True

    def _satir_meta(iid):
        return (getattr(tablo, "_gt_meta", None) or {}).get(iid) or {}

    def _detay_ac(iid, taraf):
        bilgi = _satir_meta(iid)
        if not bilgi or bilgi.get("detay") == "yok" or bilgi.get("seviye") == "baslik":
            durum_etiket.configure(text="Bu satırın gelir/gider evrak listesi yok.")
            return
        veri = durum.get("son_basarili") or {}
        _kalem_detay_goster(
            app,
            bilgi,
            veri,
            taraf=taraf,
            yenile_rapor=doldur,
        )

    def _tikla(olay):
        region = tablo.identify_region(olay.x, olay.y)
        if region in ("nothing", "heading", "separator", "tree"):
            return
        iid = tablo.identify_row(olay.y)
        if not iid:
            return
        kolon = tablo.identify_column(olay.x)
        if kolon == "#2":
            taraf = "B"
        elif kolon == "#4":
            taraf = "AB"
        else:
            taraf = "A"
        _detay_ac(iid, taraf)

    def _enter(_olay=None):
        sec = tablo.selection()
        if sec:
            _detay_ac(sec[0], "A")
        return "break"

    tablo.bind("<ButtonRelease-1>", _tikla)
    tablo.bind("<Return>", _enter)

    app.bind("<Destroy>", _kapanis, add="+")
    _sutun_gorunum()
    doldur()
    from rapor_izleyici_ui import rapor_izle

    rapor_izle(tablo, _focus_yenile)
    app.after(15000, _surum_kontrol)

    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(lambda: gelir_tablosu_sayfasi_goster(app))


def _degisim_metin(a: Decimal, b: Decimal | None) -> str:
    if b is None:
        return ""
    if b > 0:
        return _yuz(((a - b) / b) * Decimal("100"))
    if b == 0 and a > 0:
        return "Yeni tutar"
    if b == 0 and a == 0:
        return "—"
    if b == 0 and a < 0:
        return "Yeni negatif"
    return "Uygun değil"


def _tabloyu_doldur(
    tablo: ttk.Treeview,
    veri: dict,
    *,
    karsilastir: bool,
    kalem_filtre: str = "",
    sinif_kod: str = "",
):
    from database.turkce_normalize import turkce_normalize

    for item in tablo.get_children():
        tablo.delete(item)
    meta: dict[str, dict] = {}
    sira = {"n": 0}

    def _koy(parent, text, vals, tags, satir, *, acik=False):
        sira["n"] += 1
        iid = f"gt{sira['n']}"
        tablo.insert(parent, "end", iid=iid, text=text, values=vals, tags=tags, open=acik)
        meta[iid] = {
            "kaynak": satir.get("kaynak") or "",
            "etiket": satir.get("etiket") or "",
            "detay": satir.get("detay") or "yok",
            "bilesen": satir.get("bilesen"),
            "tutar": satir.get("tutar"),
            "tutar_b": satir.get("tutar_b"),
            "seviye": satir.get("seviye") or "",
        }
        return iid

    satirlar = veri.get("satirlar") or []
    parent_stack: list[str] = []
    ara = turkce_normalize((kalem_filtre or "").strip())
    for s in satirlar:
        seviye = s.get("seviye") or "kalem"
        etiket = s.get("etiket") or ""
        # DOC5: formül / ara toplam / başlık her zaman; yalnız detay kalemleri görüntüde süzülür
        kaynak = s.get("kaynak") or ""
        if sinif_kod and seviye in ("grup", "alt"):
            parca = kaynak.split(":")
            grup_kod = parca[1] if len(parca) > 1 else ""
            if grup_kod != sinif_kod:
                continue
        if ara and seviye in ("kalem", "alt", "grup") and ara not in turkce_normalize(etiket):
            if seviye == "grup":
                # Grup başlığı eşleşmezse altları da atlanır; ara_toplam/toplam aşağıda kalır
                continue
            if seviye in ("kalem", "alt"):
                continue
        a = Decimal(str(s.get("tutar") or 0))
        b = s.get("tutar_b")
        b_dec = Decimal(str(b)) if b is not None else None
        fark = (a - b_dec) if b_dec is not None else None
        if seviye == "baslik":
            vals = (etiket, "", "", "", "")
            tags = ("baslik",)
            iid = _koy("", "", vals, tags, s, acik=True)
            parent_stack = [iid]
            continue
        a_txt = _para(a)
        b_txt = _para(b_dec) if karsilastir and b_dec is not None else ("" if karsilastir else "")
        fark_txt = _para(fark) if karsilastir and fark is not None else ""
        yuz_txt = _degisim_metin(a, b_dec) if karsilastir else ""
        if not karsilastir:
            b_txt = fark_txt = yuz_txt = ""
            # tek dönem: A sütununda tutar
        vals = (etiket, b_txt, a_txt, fark_txt, yuz_txt)
        if seviye == "toplam":
            tags = ("toplam",)
            parent = ""
        elif seviye == "ara_toplam":
            tags = ("ara_toplam",)
            parent = ""
        elif seviye == "grup":
            tags = ("ara_toplam",)
            kok = parent_stack[0] if parent_stack else ""
            iid = _koy(kok, "▸", vals, tags, s, acik=True)
            s["_iid"] = iid
            if parent_stack:
                parent_stack[:] = [parent_stack[0], iid]
            else:
                parent_stack[:] = [iid]
            continue
        elif seviye == "alt":
            tags = ("kalem",)
            parent = s.get("_parent_iid") or (parent_stack[-1] if parent_stack else "")
        else:
            tags = ("kalem",)
            parent = s.get("_parent_iid") or ""
        _koy(parent or "", "", vals, tags, s)
    tablo._gt_meta = meta


def _kalem_detay_goster(app, bilgi: dict, veri: dict, *, taraf: str, yenile_rapor) -> None:
    """Seçilen gelir/gider kaleminin evraklarını tek pencerede gösterir."""
    from database.gelir_tablosu_detay import belge_detay, bilesen_detay

    kaynak = bilgi.get("kaynak") or ""
    etiket = (bilgi.get("etiket") or "").strip()
    a0, a1 = veri.get("baslangic"), veri.get("bitis")
    kars = veri.get("karsilastirma") or {}
    b0, b1 = kars.get("baslangic"), kars.get("bitis")
    yontem = veri.get("maliyet_yontemi") or "FIFO"
    if taraf == "B" and (b0 is None or b1 is None):
        messagebox.showinfo("Gelir Tablosu", "Karşılaştırma dönemi seçili değil.", parent=app)
        return

    pencere = getattr(app, "_gt_detay", None)
    if pencere is None or not pencere.winfo_exists():
        pencere = tk.Toplevel(app)
        pencere.title("Kalem evrakları")
        pencere.geometry("1100x560")
        app._gt_detay = pencere
        bas = ttk.Label(pencere, text="", font=("Segoe UI", 10, "bold"), wraplength=1060)
        bas.pack(anchor="w", padx=8, pady=(8, 2))
        uyari = ttk.Label(pencere, text="", foreground="#b71c1c", wraplength=1060)
        uyari.pack(anchor="w", padx=8)
        govde = ttk.Frame(pencere)
        govde.pack(fill="both", expand=True, padx=8, pady=4)
        kolonlar = (
            "tarih",
            "tur",
            "belge",
            "cari",
            "grup",
            "aciklama",
            "belge_tutar",
            "katki",
            "katki_b",
        )
        agac = ttk.Treeview(govde, columns=kolonlar, show="headings", selectmode="browse")
        basliklar = (
            ("tarih", "Tarih", 90),
            ("tur", "Evrak türü", 140),
            ("belge", "Belge no", 140),
            ("cari", "Cari / banka", 180),
            ("grup", "Hesap / grup", 160),
            ("aciklama", "Açıklama", 180),
            ("belge_tutar", "Belge tutarı", 110),
            ("katki", "Katkı", 110),
            ("katki_b", "Katkı B", 110),
        )
        for k, ad, w in basliklar:
            agac.heading(k, text=ad)
            agac.column(k, width=w, anchor="e" if k in ("belge_tutar", "katki", "katki_b") else "w")
        dik = ttk.Scrollbar(govde, orient="vertical", command=agac.yview)
        agac.configure(yscrollcommand=dik.set)
        agac.pack(side="left", fill="both", expand=True)
        dik.pack(side="right", fill="y")
        alt = ttk.Frame(pencere)
        alt.pack(fill="x", padx=8, pady=6)
        ozet = ttk.Label(alt, text="")
        ozet.pack(side="left")
        ttk.Button(alt, text="Evrak Aç", command=lambda: _evrak_ac()).pack(side="right")
        pencere._gt = {"bas": bas, "uyari": uyari, "agac": agac, "ozet": ozet, "kayit": {}}
        agac.bind("<Double-1>", lambda _e: _evrak_ac())

        def _evrak_ac(_e=None):
            sec = agac.selection()
            if not sec:
                return
            kayit = pencere._gt["kayit"].get(sec[0]) or {}
            ac = kayit.get("ac") or {}
            if not ac.get("id"):
                messagebox.showinfo("Evrak", "Bu satır açılacak bir kaynak evrak değil.", parent=pencere)
                return
            modul = ac.get("modul")
            belge = ac.get("belge_no") or ""
            try:
                if modul == "gelir_fis":
                    from gelir_fisi_ui import gelir_fisi_onizle

                    gelir_fisi_onizle(pencere, belge, fis_id=int(ac["id"]))
                elif modul == "gider_fis":
                    from belge_onizleme_ui import gider_fisi_onizle

                    gider_fisi_onizle(pencere, belge, fis_id=int(ac["id"]))
                elif modul == "hizmet_fatura":
                    from hizmet_fatura_ui import HizmetFaturaDialog

                    dlg = HizmetFaturaDialog(pencere, fatura_id=int(ac["id"]))
                    pencere.wait_window(dlg)
                elif modul == "satis_fatura":
                    from app import SatisFaturasiDialog
                    from database.satis_faturasi_service import SatisFaturasiService

                    fatura = SatisFaturasiService.getir(int(ac["id"]))
                    if fatura is None or (belge and (fatura.fatura_no or "") != belge):
                        messagebox.showerror("Evrak", "Seçilen satış faturası bulunamadı.", parent=pencere)
                        return
                    dlg = SatisFaturasiDialog(pencere, fatura=fatura)
                    pencere.wait_window(dlg)
                elif modul in ("satis_iade", "banka_dekont", "sarf_tuketim", "cari_dekont"):
                    from kar_zarar_tablo_ui import kaynak_evrak_ac

                    if not kaynak_evrak_ac(pencere, ac):
                        return
                else:
                    messagebox.showinfo("Evrak", "Bu evrak türü bu listeden açılmıyor.", parent=pencere)
                    return
            except Exception as exc:
                messagebox.showerror("Evrak", str(exc), parent=pencere)
                return
            yukleyici = getattr(pencere, "_gt_yukle", None)
            if callable(yukleyici):
                yukleyici(zorla=True)

        from kredi_erisim_ui import GiderKaynaklari, cubuk_bagla

        def _gider_id(iid):
            ac = (pencere._gt["kayit"].get(iid) or {}).get("ac") or {}
            return int(ac["id"]) if ac.get("modul") == "gider_fis" and ac.get("id") else None

        def _kredi_yenile():
            yukleyici = getattr(pencere, "_gt_yukle", None)
            if callable(yukleyici):
                pencere._gt_koru = (_gider_id(agac.selection()[0]) if agac.selection() else None, agac.yview()[0])
                yukleyici(zorla=True)

        cubuk_bagla(agac, GiderKaynaklari(_gider_id), _kredi_yenile, kap=pencere, karma=True, cift_tik=False,
                    secimde=True, ad="gelir_tablosu_detay")

    else:
        pencere.deiconify()
        pencere.lift()

    def _anahtar_kalem():
        return (kaynak, str(a0), str(a1), str(b0), str(b1), taraf, yontem, etiket)

    def _yukleniyor_goster() -> None:
        if not pencere.winfo_exists():
            return
        agac = pencere._gt["agac"]
        for i in agac.get_children():
            agac.delete(i)
        pencere._gt["kayit"] = {}
        donem = f"{a0:%d.%m.%Y}–{a1:%d.%m.%Y}" if taraf != "B" else f"{b0:%d.%m.%Y}–{b1:%d.%m.%Y}"
        if taraf == "AB":
            donem = f"A {a0:%d.%m.%Y}–{a1:%d.%m.%Y}  ·  B {b0:%d.%m.%Y}–{b1:%d.%m.%Y}"
        pencere._gt["bas"].configure(text=f"{etiket}  ·  {donem}  ·  {yontem}")
        pencere._gt["uyari"].configure(text="")
        pencere._gt["ozet"].configure(text="Evraklar yükleniyor…")

    def _yukle(zorla: bool = False):
        anahtar = _anahtar_kalem()
        if (
            not zorla
            and getattr(pencere, "_gt_gosterilen", None) == anahtar
            and not getattr(pencere, "_gt_yuklenen", None)
        ):
            pencere.lift()
            return
        if not zorla and getattr(pencere, "_gt_yuklenen", None) == anahtar:
            pencere.lift()
            return
        pencere._gt_nesil = int(getattr(pencere, "_gt_nesil", 0)) + 1
        nesil = pencere._gt_nesil
        pencere._gt_yuklenen = anahtar
        pencere._gt_gosterilen = None
        _yukleniyor_goster()

        def _is():
            if bilgi.get("detay") == "bilesen":
                if taraf == "AB" and b0 and b1:
                    return ("ab", bilesen_detay(bilgi.get("bilesen") or [], taraf="A"), bilesen_detay(bilgi.get("bilesen") or [], taraf="B"))
                return ("tek", bilesen_detay(bilgi.get("bilesen") or [], taraf="B" if taraf == "B" else "A"), None)
            bek_a = bilgi.get("tutar")
            bek_b = bilgi.get("tutar_b")
            if taraf == "B":
                return ("tek", belge_detay(kaynak, b0, b1, beklenen=bek_b, maliyet_yontemi=yontem), None)
            if taraf == "AB" and b0 and b1:
                return (
                    "ab",
                    belge_detay(kaynak, a0, a1, beklenen=bek_a, maliyet_yontemi=yontem),
                    belge_detay(kaynak, b0, b1, beklenen=bek_b, maliyet_yontemi=yontem),
                )
            return ("tek", belge_detay(kaynak, a0, a1, beklenen=bek_a, maliyet_yontemi=yontem), None)

        def _ok(sonuc):
            if not pencere.winfo_exists() or getattr(pencere, "_gt_nesil", None) != nesil:
                return
            pencere._gt_yuklenen = None
            pencere._gt_gosterilen = anahtar
            mod, bir, iki = sonuc
            _doldur(mod, bir, iki)

        def _err(exc):
            if not pencere.winfo_exists() or getattr(pencere, "_gt_nesil", None) != nesil:
                return
            pencere._gt_yuklenen = None
            pencere._gt["ozet"].configure(text="")
            messagebox.showerror("Kalem evrakları", str(exc), parent=pencere)

        from ui_bg import arka_planda

        def _sirali_is():
            mod, bir, iki = _is()
            if bilgi.get("detay") == "bilesen":
                return mod, bir, iki
            from database.islem_siralama import kaynakli_sirala

            def sirala(d):
                if d is None:
                    return d
                return {**d, "satirlar": kaynakli_sirala(d.get("satirlar") or [], lambda s: s.get("ac"))}

            return mod, sirala(bir), sirala(iki)

        arka_planda(pencere, _sirali_is, on_ok=_ok, on_err=_err)

    def _anahtar(kayit):
        ac = kayit.get("ac") or {}
        return (ac.get("modul"), ac.get("id"), kayit.get("satir_id"), kayit.get("belge_no"), kayit.get("hesap"))

    def _doldur(mod, bir, iki):
        agac = pencere._gt["agac"]
        for i in agac.get_children():
            agac.delete(i)
        kayitlar = {}
        if mod == "ab" and iki is not None:
            birlesik: dict[tuple, dict] = {}
            for s in bir.get("satirlar") or []:
                birlesik[_anahtar(s)] = {**s, "katki_b": Decimal("0")}
            for s in iki.get("satirlar") or []:
                k = _anahtar(s)
                if k in birlesik:
                    birlesik[k]["katki_b"] = s.get("katki") or 0
                else:
                    birlesik[k] = {**s, "katki": Decimal("0"), "katki_b": s.get("katki") or 0}
            satirlar = list(birlesik.values())
            if bilgi.get("detay") != "bilesen":
                from database.islem_siralama import kaynakli_sirala

                satirlar = kaynakli_sirala(satirlar, lambda s: s.get("ac"))
            uyari = " ".join(p for p in (bir.get("uyari"), iki.get("uyari")) if p)
            adet = len(satirlar)
            toplam = sum((Decimal(str(s.get("katki") or 0)) for s in satirlar), Decimal("0"))
            toplam_b = sum((Decimal(str(s.get("katki_b") or 0)) for s in satirlar), Decimal("0"))
            ozet_txt = f"{adet} kayıt · A {_para(toplam)} · B {_para(toplam_b)}"
        else:
            satirlar = bir.get("satirlar") or []
            uyari = bir.get("uyari") or ""
            ozet_txt = f"{bir.get('adet') or 0} kayıt · katkı {_para(bir.get('katki_toplam'))}"
        donem = f"{a0:%d.%m.%Y}–{a1:%d.%m.%Y}" if taraf != "B" else f"{b0:%d.%m.%Y}–{b1:%d.%m.%Y}"
        if taraf == "AB":
            donem = f"A {a0:%d.%m.%Y}–{a1:%d.%m.%Y}  ·  B {b0:%d.%m.%Y}–{b1:%d.%m.%Y}"
        pencere._gt["bas"].configure(text=f"{etiket}  ·  {donem}  ·  {yontem}  ·  {taraf}")
        pencere._gt["uyari"].configure(text=uyari or ("Bu filtrede kayıt yok." if not satirlar else ""))
        pencere._gt["ozet"].configure(text=ozet_txt)
        for n, s in enumerate(satirlar, 1):
            tarih = s.get("tarih")
            iid = f"d{n}"
            agac.insert(
                "",
                "end",
                iid=iid,
                values=(
                    tarih.strftime("%d.%m.%Y") if hasattr(tarih, "strftime") else "—",
                    s.get("evrak_turu") or "",
                    s.get("belge_no") or "",
                    s.get("cari_banka") or "",
                    s.get("hesap") or "",
                    s.get("aciklama") or "",
                    _para(s.get("belge_tutar")),
                    _para(s.get("katki")),
                    _para(s.get("katki_b")) if mod == "ab" else "",
                ),
            )
            kayitlar[iid] = s
        pencere._gt["kayit"] = kayitlar
        koru = getattr(pencere, "_gt_koru", None)
        if koru is not None:
            pencere._gt_koru = None
            for iid, s in kayitlar.items():
                ac = s.get("ac") or {}
                if koru[0] and ac.get("modul") == "gider_fis" and ac.get("id") == koru[0]:
                    agac.selection_set(iid)
                    break
            agac.yview_moveto(koru[1])
        if uyari and callable(yenile_rapor):
            yenile_rapor()

    pencere._gt_yukle = _yukle
    _yukle()
