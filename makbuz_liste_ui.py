"""Ortak tahsilat / ödeme makbuz listesi ekranı."""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk


def kasa_makbuzlari_sayfasi(app, makbuz_turu=None, geri_fn=None):
    """Ortak makbuz listesi: makbuzlar, eski cari ödemeleri ve fatura içi ödemeler tek listede."""
    from kasa_makbuz_ui import (
        BEYAZ, CARI_VIRMAN_SEKLI, DURUM_FILTRELERI, IKINCIL, KK_ODEME_SEKLI, METIN, ODEME_MAKBUZ_SEKILLERI,
        TAHSILAT_MAKBUZ_SEKILLERI, UYARI, CariVirmanMakbuzService, FinansService, KasaMakbuzDialog,
        KkCekimiService, _para, _tablo_stili, _tarih_oku, _tarih_yazi, takvim_butonu, tk_buton,
    )
    import ortak_makbuz_ui as oui
    from database import ortak_makbuz_service as om
    from database.islem_saati import saat_metni
    from finans_ui import _finans_menu_isaretle, finans_menusu_goster
    from ui_bg import arka_planda

    app._icerigi_temizle()
    _finans_menu_isaretle(app)
    geri = geri_fn or finans_menusu_goster

    if makbuz_turu == "TAHSILAT":
        baslik = "TAHSİLAT MAKBUZLARI LİSTESİ"
        alt = (
            "Kayıtlı tahsilat, fatura tahsilatı, cari virman ve müşteriden tedarikçiye kredi kartı ile ödeme kayıtları — "
            "makbuz no, cari, belge no, fatura no veya açıklamanın herhangi bir yerinden arayın."
        )
    elif makbuz_turu == "ODEME":
        baslik = "ÖDEME MAKBUZLARI LİSTESİ"
        alt = ("Kayıtlı ödeme makbuzları, fatura ödemeleri ve eski ödemeler — makbuz no, cari, belge no, "
               "fatura no veya açıklamanın herhangi bir yerinden arayın.")
    else:
        baslik = "KASA MAKBUZLARI"
        alt = "Tahsilat (TMK), ödeme (OMK) ve cari virman (CVR) makbuzları ile fatura ödemeleri."
    ozel_sekiller = (CARI_VIRMAN_SEKLI, KK_ODEME_SEKLI)
    if makbuz_turu == "ODEME":
        sekil_filtreleri = ODEME_MAKBUZ_SEKILLERI
    elif makbuz_turu == "TAHSILAT":
        sekil_filtreleri = tuple(TAHSILAT_MAKBUZ_SEKILLERI) + ozel_sekiller
    else:
        sekil_filtreleri = tuple(dict.fromkeys(tuple(TAHSILAT_MAKBUZ_SEKILLERI) + ODEME_MAKBUZ_SEKILLERI)) + ozel_sekiller

    from satis_tema import ekran_ust_cubugu

    govde = ekran_ust_cubugu(app, baslik, alt_baslik=alt, geri_komut=lambda: geri(app), geri_metin="← Geri")

    filtre = tk.Frame(govde, bg=BEYAZ)
    filtre.pack(fill="x", pady=(0, 6))
    tk.Label(filtre, text="Ara", bg=BEYAZ, fg=METIN).pack(side="left")
    arama_var = tk.StringVar()
    arama = ttk.Entry(filtre, textvariable=arama_var, width=28)
    arama.pack(side="left", padx=(6, 12))
    tk.Label(filtre, text="Başlangıç", bg=BEYAZ, fg=METIN).pack(side="left")
    bas_entry = ttk.Entry(filtre, width=11)
    bas_entry.pack(side="left", padx=(6, 0))
    takvim_butonu(filtre, bas_entry, on_select=lambda *_: yenile(), text="📅", width=3)
    tk.Label(filtre, text="Bitiş", bg=BEYAZ, fg=METIN).pack(side="left", padx=(12, 0))
    bit_entry = ttk.Entry(filtre, width=11)
    bit_entry.pack(side="left", padx=(6, 0))
    takvim_butonu(filtre, bit_entry, on_select=lambda *_: yenile(), text="📅", width=3)
    tk_buton(filtre, "Bu Ay", lambda: tarih_araligi(True), rol="geri").pack(side="left", padx=(8, 4))
    tk_buton(filtre, "Tümü", lambda: tarih_araligi(False), rol="geri").pack(side="left")
    tk.Label(filtre, text="Durum", bg=BEYAZ, fg=METIN).pack(side="left", padx=(12, 0))
    durum_cb = ttk.Combobox(filtre, values=tuple(DURUM_FILTRELERI), state="readonly", width=8)
    durum_cb.set("Tümü")
    durum_cb.pack(side="left", padx=(6, 12))
    filtre2 = tk.Frame(govde, bg=BEYAZ)
    filtre2.pack(fill="x", pady=(0, 6))
    tk.Label(filtre2, text="Ödeme yöntemi", bg=BEYAZ, fg=METIN).pack(side="left")
    sekil_cb = ttk.Combobox(filtre2, values=("Tümü",) + tuple(sekil_filtreleri), state="readonly", width=30)
    sekil_cb.set("Tümü")
    sekil_cb.pack(side="left", padx=(6, 10))
    tk.Label(filtre2, text="Cari", bg=BEYAZ, fg=METIN).pack(side="left")
    cari_cb = ttk.Combobox(filtre2, width=24)
    cari_cb.pack(side="left", padx=(6, 10))
    tk.Label(filtre2, text="Hesap", bg=BEYAZ, fg=METIN).pack(side="left")
    hesap_cb = ttk.Combobox(filtre2, values=("Tümü",), state="readonly", width=22)
    hesap_cb.set("Tümü")
    hesap_cb.pack(side="left", padx=(6, 10))
    tk.Label(filtre2, text="Şube", bg=BEYAZ, fg=METIN).pack(side="left")
    sube_cb = ttk.Combobox(filtre2, values=("Tümü",), state="readonly", width=14)
    sube_cb.set("Tümü")
    sube_cb.pack(side="left", padx=(6, 10))
    tk_buton(filtre2, "Filtrele", lambda: yenile(), rol="ara").pack(side="left")
    tk_buton(filtre2, "Filtreleri Temizle", lambda: temizle(), rol="geri").pack(side="left", padx=6)

    butonlar = tk.Frame(govde, bg=BEYAZ)
    butonlar.pack(fill="x", pady=(0, 4))
    butonlar2 = tk.Frame(govde, bg=BEYAZ)
    butonlar2.pack(fill="x", pady=(0, 6))

    alt_cerceve = tk.Frame(govde, bg=BEYAZ)
    alt_cerceve.pack(side="bottom", fill="x", pady=(6, 0))
    ayrinti_lbl = tk.Label(alt_cerceve, bg=BEYAZ, fg=METIN, anchor="w", justify="left", wraplength=1400)
    ayrinti_lbl.pack(fill="x")
    ozet_satir = tk.Frame(alt_cerceve, bg=BEYAZ)
    ozet_satir.pack(fill="x")
    ozet_lbl = tk.Label(ozet_satir, bg=BEYAZ, fg=IKINCIL, anchor="w", justify="left")
    ozet_lbl.pack(side="left", fill="x", expand=True)

    kolonlar = (
        ("makbuz_no", "Makbuz No", 100, "w"),
        ("belge", "Belge No", 120, "w"),
        ("tarih", "Tarih", 85, "w"),
        ("saat", "İşlem Saati", 110, "w"),
        ("cari", "Cari", 220, "w"),
        ("odeme", "Ödeme yöntemi", 190, "w"),
        ("hesap", "Hesap", 170, "w"),
        ("tutar", "Tutar", 115, "e"),
        ("pb", "Para Birimi", 80, "w"),
        ("kur", "Kur", 70, "e"),
        ("tl", "TL Karşılığı", 115, "e"),
        ("fatura", "Kaynak / Bağlı Fatura", 150, "w"),
        ("durum", "Durum", 65, "w"),
        ("muhasebe", "Muhasebe", 120, "w"),
        ("aciklama", "Açıklama", 220, "w"),
    )
    sira_alani = {"belge": "belge_no", "odeme": "yontem", "pb": "para_birimi", "fatura": "fatura_yazi",
                  "durum": "iptal"}
    cerceve = ttk.Frame(govde)
    cerceve.pack(fill="both", expand=True)
    tablo = ttk.Treeview(cerceve, columns=tuple(k[0] for k in kolonlar), show="headings", selectmode="extended")
    _tablo_stili(tablo)
    tablo.tag_configure("iptal", foreground=UYARI)
    for k, b, w, a in kolonlar:
        tablo.heading(k, text=b, command=(lambda k=k: sirala(k)) if k != "muhasebe" else "")
        tablo.column(k, width=w, minwidth=50, anchor=a, stretch=k == "aciklama")
    kaydir = ttk.Scrollbar(cerceve, orient="vertical", command=tablo.yview)
    yatay = ttk.Scrollbar(cerceve, orient="horizontal", command=tablo.xview)
    tablo.configure(yscrollcommand=kaydir.set, xscrollcommand=yatay.set)
    tablo.grid(row=0, column=0, sticky="nsew")
    kaydir.grid(row=0, column=1, sticky="ns")
    yatay.grid(row=1, column=0, sticky="ew")
    cerceve.columnconfigure(0, weight=1)
    cerceve.rowconfigure(0, weight=1)

    durum = {"token": 0, "arama_after": None, "kayitlar": {}, "limit": om.SAYFA, "siralama": None,
             "subeler": {}, "kriter": {}, "mesgul": False}

    def _tarih_filtresi(entry, ad):
        metin = entry.get().strip()
        return _tarih_oku(metin, ad) if metin else None

    def _saat(r):
        return saat_metni(r["saat"])

    def _kur(r):
        return f"{r['kur']:.4f}".replace(".", ",") if r["kur"] is not None else "—"

    def _degerler(r, muhasebe=""):
        return (
            r["makbuz_no"] or "—", r["belge_no"], _tarih_yazi(r["tarih"]), _saat(r), r["cari"], r["yontem"],
            r["hesap"], oui.tutar_yazi(r["tutar"], r["para_birimi"]),
            "TL" if r["para_birimi"] == "TRY" else r["para_birimi"], _kur(r), oui.tutar_yazi(r["tl"]),
            r["fatura_yazi"] or "—", "İPTAL" if r["iptal"] else "Açık", muhasebe, r["aciklama"],
        )

    def _muhasebe(kayitlar):
        from muhasebe_durum_ui import toplu_durum

        sonuc = {}
        for kaynak, evrak in (("makbuz", "kasa_makbuzu"), ("virman", "cari_virman_makbuzu")):
            grup = {r["id"]: r["iid"] for r in kayitlar if r["kaynak"] == kaynak}
            if grup:
                sonuc.update({grup[int(i)]: v for i, v in toplu_durum(evrak, list(grup)).items() if int(i) in grup})
        return sonuc

    def _toplam_metni(s):
        parcalar = [oui.tutar_yazi(t, pb) for pb, t in sorted(s["toplamlar"].items())] or [_para(0)]
        metin = " + ".join(parcalar)
        if any(pb != "TRY" for pb in s["toplamlar"]):
            metin += f" (TL karşılığı {_para(s['tl_toplam'])}"
            metin += f", {s['tl_eksik']} kayıtta kur yok)" if s["tl_eksik"] else ")"
        return metin

    def yenile(devam=False):
        if not tablo.winfo_exists():
            return
        try:
            bas = _tarih_filtresi(bas_entry, "Başlangıç tarihi")
            bit = _tarih_filtresi(bit_entry, "Bitiş tarihi")
        except ValueError as hata:
            messagebox.showerror("Filtre", str(hata), parent=app)
            return
        kriter = dict(
            arama=arama_var.get().strip() or None, baslangic=bas, bitis=bit,
            durum=DURUM_FILTRELERI.get(durum_cb.get()),
            yontem=None if sekil_cb.get() == "Tümü" else sekil_cb.get(),
            cari=cari_cb.get().strip() or None,
            hesap=None if hesap_cb.get() == "Tümü" else hesap_cb.get(),
            sube_id=durum["subeler"].get(sube_cb.get()),
            siralama=durum["siralama"],
        )
        if devam:
            durum["limit"] += om.SAYFA
        elif kriter != durum["kriter"]:
            durum["limit"] = om.SAYFA
        durum["kriter"] = kriter
        durum["token"] += 1
        token, limit = durum["token"], durum["limit"]
        ozet_lbl.configure(text="Yükleniyor…")

        def is_():
            s = om.listele(makbuz_turu, limit=limit, **kriter)
            return s, _muhasebe(s["satirlar"])

        def bitti(sonuc):
            s, muhasebe = sonuc
            if token != durum["token"] or not tablo.winfo_exists():
                return
            sec = s["secenekler"]
            cari_cb.configure(values=sec["cariler"])
            hesaplar = list(sec["hesaplar"])
            if kriter["hesap"] and kriter["hesap"] not in hesaplar:
                hesaplar.append(kriter["hesap"])
            hesap_cb.configure(values=("Tümü", *hesaplar))
            durum["subeler"] = {ad: i for i, ad in sec["subeler"].items()}
            sube_cb.configure(values=("Tümü", *durum["subeler"]))
            secili = tablo.selection()
            konum = tablo.yview()[0]
            tablo.delete(*tablo.get_children())
            durum["kayitlar"] = {}
            for i, r in enumerate(s["satirlar"]):
                durum["kayitlar"][r["iid"]] = r
                degerler = list(_degerler(r, muhasebe.get(r["iid"], "")))
                degerler[-1] = degerler[-1][:80]
                tablo.insert("", "end", iid=r["iid"], values=degerler,
                             tags=("iptal",) if r["iptal"] else ("cift" if i % 2 else "tek",))
            kalan = [i for i in secili if tablo.exists(i)]
            tablo.yview_moveto(konum)
            if kalan:
                tablo.selection_set(kalan)
                if konum > 0.0 and not devam:
                    tablo.see(kalan[0])
            ayrinti()
            gosterilen = len(s["satirlar"])
            if gosterilen < s["adet"]:
                daha_btn.pack(side="right")
            else:
                daha_btn.pack_forget()
            if not s["adet"] and (bas or bit):
                metin = "Seçili tarih aralığında kayıt yok. Geçmiş belgeler için Tümü düğmesini kullanın."
            else:
                metin = (f"{s['adet']} kayıt (gösterilen {gosterilen}) · Filtrelenen tüm kayıtların toplamı "
                         f"(iptaller hariç): {_toplam_metni(s)} · Toplu çıktı için Ctrl veya Shift ile seçin.")
            ozet_lbl.configure(text=metin, fg=IKINCIL)

        def hata(exc):
            if token == durum["token"] and ozet_lbl.winfo_exists():
                ozet_lbl.configure(text=f"Liste yüklenemedi: {exc}", fg=UYARI)

        arka_planda(tablo, is_, bitti, hata)

    daha_btn = tk_buton(ozet_satir, "Daha Fazla Göster", lambda: yenile(devam=True), rol="geri")

    def sirala(k):
        alan = sira_alani.get(k, k)
        onceki, azalan = durum["siralama"] or (None, False)
        durum["siralama"] = (alan, not azalan if onceki == alan else alan in ("tarih", "saat", "tutar", "tl"))
        for kod, b, _w, _a in kolonlar:
            tablo.heading(kod, text=b + ((" ▼" if durum["siralama"][1] else " ▲") if kod == k else ""))
        yenile()

    def tarih_araligi(bu_ay):
        bas_entry.delete(0, "end")
        bit_entry.delete(0, "end")
        if bu_ay:
            bugun = date.today()
            bas_entry.insert(0, _tarih_yazi(bugun.replace(day=1)))
            bit_entry.insert(0, _tarih_yazi(bugun))
        yenile()

    def temizle():
        arama_var.set("")
        bas_entry.delete(0, "end")
        bit_entry.delete(0, "end")
        cari_cb.set("")
        for cb in (durum_cb, sekil_cb, hesap_cb, sube_cb):
            cb.set("Tümü")
        yenile()

    def arama_gecikmeli(*_):
        if durum["arama_after"]:
            try:
                app.after_cancel(durum["arama_after"])
            except tk.TclError:
                pass
        durum["arama_after"] = app.after(300, yenile)

    arama_var.trace_add("write", arama_gecikmeli)
    for cb in (durum_cb, sekil_cb, cari_cb, hesap_cb, sube_cb):
        cb.bind("<<ComboboxSelected>>", lambda _e: yenile())
    for e in (bas_entry, bit_entry, arama, cari_cb):
        e.bind("<Return>", lambda _e: yenile())

    def ayrinti(_e=None):
        secim = tablo.selection()
        r = durum["kayitlar"].get(secim[0]) if len(secim) == 1 else None
        if r is None:
            ayrinti_lbl.configure(text="")
            return
        metin = f"{om.KAYNAK_ADLARI[r['kaynak']]} #{r['id']}"
        if r["finans_turu"]:
            metin += f" · {r['finans_turu']}"
        if len(r["satirlar"]) > 1:
            metin += " · " + " | ".join(f"{x['yontem']} / {x['hesap']}: {_para(x['tutar'])}" for x in r["satirlar"])
        if r["bag_hatasi"]:
            metin += f" · {r['bag_hatasi']}"
        ayrinti_lbl.configure(text=metin)

    def _secili():
        secim = tablo.selection()
        if not secim:
            messagebox.showinfo("Seçim", "Bir makbuz seçin.", parent=app)
            return None
        if len(secim) > 1:
            messagebox.showinfo("Seçim", "Bu işlem için tek bir makbuz seçin.", parent=app)
            return None
        return durum["kayitlar"].get(secim[0])

    def _secililer():
        secim = set(tablo.selection())
        return [durum["kayitlar"][i] for i in tablo.get_children() if i in secim and i in durum["kayitlar"]]

    def secili_makbuzlar() -> list:
        """Liste sırasıyla seçilen makbuzlar: kasa makbuzu id (int), cari virman "V{id}"."""
        return [r["id"] if r["kaynak"] == "makbuz" else f"V{r['id']}"
                for r in _secililer() if r["kaynak"] in ("makbuz", "virman")]

    def yeni(tur, islem_turu=None):
        KasaMakbuzDialog(app, makbuz_turu=tur, on_kayit=lambda _m: yenile(), islem_turu=islem_turu)

    def kk_fisi_ac():
        from app import KkCekimiDialog

        dlg = KkCekimiDialog(app, belge_no=None)
        if dlg.winfo_exists():
            app.wait_window(dlg)
        if dlg.result:
            yenile()

    def goruntule(_event=None, duzenle=False):
        r = _secili()
        if not r:
            return
        try:
            oui.ac(app, r, duzenle=duzenle, on_degisti=yenile)
        except Exception as hata:
            messagebox.showerror("Makbuz", str(hata), parent=app)

    def kaynak_fatura():
        r = _secili()
        if not r:
            return
        try:
            if oui.kaynak_fatura_ac(app, r):
                yenile()
        except Exception as hata:
            messagebox.showinfo("Kaynak Fatura", str(hata), parent=app)

    def yazdir():
        idler = secili_makbuzlar()
        if not idler:
            secilen = _secililer()
            if any(r["kaynak"] == "kk_cekimi" for r in secilen):
                messagebox.showinfo(
                    "Çıktı", "Kredi kartı ile ödeme (KK çekim) fişlerinin makbuz çıktısı yoktur.", parent=app
                )
                return None
            if len(secilen) == 1:
                from belge_onizleme_ui import belgeyi_yazdir

                r = secilen[0]
                alanlar = [(k[1], str(v)) for k, v in zip(kolonlar, _degerler(r)) if k[0] != "muhasebe"]
                return belgeyi_yazdir("Tahsilat Belgesi" if r["tur"] == "TAHSILAT" else "Ödeme Belgesi",
                                      alanlar, parent=app)
            if secilen:
                messagebox.showinfo("Çıktı", "Toplu çıktı yalnız makbuzlar içindir. Diğer kayıtları tek tek yazdırın.",
                                    parent=app)
                return None
            messagebox.showinfo("Seçim", "Çıktı almak için bir veya daha fazla makbuz seçin.", parent=app)
            return None
        from makbuz_cikti_ui import makbuz_ciktisi_ac

        return makbuz_ciktisi_ac(app, idler)

    def excel():
        kriter = dict(durum["kriter"])

        def is_():
            s = om.listele(makbuz_turu, limit=None, **kriter)
            muhasebe = _muhasebe(s["satirlar"])
            satirlar = []
            for r in s["satirlar"]:
                v = list(_degerler(r, muhasebe.get(r["iid"], "")))
                v[7] = float(r["tutar"])
                v[9] = float(r["kur"]) if r["kur"] is not None else ""
                v[10] = float(r["tl"]) if r["tl"] is not None else ""
                satirlar.append(v)
            return s, satirlar

        def bitti(sonuc):
            from banka_hareket_araclar_ui import excel_e_gonder

            s, satirlar = sonuc
            excel_e_gonder(app, baslik, [f"{s['adet']} kayıt", f"Toplam (iptaller hariç): {_toplam_metni(s)}"],
                           [k[1] for k in kolonlar], satirlar)

        arka_planda(tablo, is_, bitti, lambda e: messagebox.showerror("Excel", str(e), parent=app))

    def tumunu_sec(_e=None):
        tablo.selection_set(tablo.get_children())
        return "break"

    def kalici_sil():
        if durum["mesgul"]:
            return
        r = _secili()
        if not r:
            return
        durum["mesgul"] = True
        try:
            silindi = oui.kalici_sil(app, r)
        finally:
            durum["mesgul"] = False
        if silindi:
            yenile()

    def iptal():
        r = _secili()
        if not r:
            return
        if r["kaynak"] not in ("makbuz", "virman", "kk_cekimi"):
            messagebox.showinfo("İptal", f"{r['belge_no']} için iptal durumu yoktur. Kalıcı Sil kullanın.", parent=app)
            return
        no = r["makbuz_no"] or r["belge_no"]
        etki = (
            "Müşteri ve tedarikçi cari hareketleri birlikte geri alınır."
            if r["kaynak"] != "makbuz"
            else "Cari, kasa/banka ve kart hareketleri geri alınır."
        )
        if not messagebox.askyesno(
            "Makbuzu İptal Et", f"{no} numaralı makbuz iptal edilsin mi?\n\n{etki}", parent=app
        ):
            return
        try:
            om.dogrula(r)
            if r["kaynak"] == "kk_cekimi":
                KkCekimiService.iptal_et(r["belge_no"])
            elif r["kaynak"] == "virman":
                CariVirmanMakbuzService.iptal(r["id"])
            else:
                FinansService.kasa_makbuz_iptal(r["id"])
        except (ValueError, PermissionError) as hata:
            messagebox.showerror("İptal", str(hata), parent=app)
            return
        yenile()

    def muhasebe_fisi():
        r = _secili()
        if not r:
            return
        evrak = {"makbuz": "kasa_makbuzu", "virman": "cari_virman_makbuzu"}.get(r["kaynak"])
        if not evrak:
            messagebox.showinfo("Muhasebe fişi", "Bu kaydın muhasebe fişi bu ekrandan açılmaz.", parent=app)
            return
        from muhasebe_durum_ui import fisi_ac

        fisi_ac(app, evrak, r["id"])

    def dugme(yer, metin, komut, rol):
        tk_buton(yer, metin, komut, rol=rol).pack(side="left", padx=(0, 6))

    if makbuz_turu in (None, "TAHSILAT"):
        dugme(butonlar, "Yeni Tahsilat Makbuzu", lambda: yeni("TAHSILAT"), "yeni")
    if makbuz_turu in (None, "ODEME"):
        dugme(butonlar, "Yeni Ödeme Makbuzu", lambda: yeni("ODEME"), "yeni")
    dugme(butonlar, "Görüntüle", goruntule, "duzenle")
    dugme(butonlar, "Düzenle", lambda: goruntule(duzenle=True), "duzenle")
    dugme(butonlar, "Kalıcı Sil", kalici_sil, "iptal")
    dugme(butonlar, "Kaynak Faturayı Aç", kaynak_fatura, "geri")
    dugme(butonlar, "Yenile", yenile, "geri")
    dugme(butonlar2, "Yazdır / PDF / Word", yazdir, "yazdir")
    dugme(butonlar2, "Excel'e Aktar", excel, "geri")
    dugme(butonlar2, "Muhasebe Fişi", muhasebe_fisi, "geri")
    dugme(butonlar2, "İptal Et", iptal, "iptal")
    if makbuz_turu in (None, "TAHSILAT"):
        dugme(butonlar2, "Yeni Cari Virman", lambda: yeni("TAHSILAT", "VIRMAN"), "yeni")
        dugme(butonlar2, "Yeni KK ile Tedarikçiye Ödeme", kk_fisi_ac, "yeni")
    tablo.bind("<<TreeviewSelect>>", ayrinti)
    tablo.bind("<Double-1>", lambda e: goruntule() if tablo.identify_row(e.y) else None)
    tablo.bind("<Return>", goruntule)
    tablo.bind("<Control-a>", tumunu_sec)
    tablo.bind("<Control-p>", lambda _e: (yazdir(), "break")[1])

    yenile()
    arama.focus_set()
    if hasattr(app, "nav_sayfa_isaretle"):
        app.nav_sayfa_isaretle(
            lambda: kasa_makbuzlari_sayfasi(app, makbuz_turu=makbuz_turu, geri_fn=geri_fn)
        )
    return {"tablo": tablo, "yenile": yenile, "sirala": sirala, "arama": arama_var, "kayitlar": durum,
            "ozet": ozet_lbl}
