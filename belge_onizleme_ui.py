"""Belge önizleme / yazdırma — kasa makbuz, gider fişi ve diğer finans evrakları."""

from __future__ import annotations

import html
import tempfile
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk


def _para(tutar) -> str:
    return f"{float(tutar or 0):,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")


def _tarih(t) -> str:
    return t.strftime("%d.%m.%Y") if t else ""


def belge_html(baslik: str, alanlar: list[tuple[str, str]], dipnot: str | None = None) -> str:
    satirlar = "".join(
        f"<tr><th>{html.escape(etiket)}</th><td>{html.escape(str(deger or '—'))}</td></tr>"
        for etiket, deger in alanlar
    )
    dip = f"<p class='dip'>{html.escape(dipnot)}</p>" if dipnot else ""
    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8"/>
<title>{html.escape(baslik)}</title>
<style>
  body {{ font-family: 'Segoe UI', Tahoma, sans-serif; margin: 24px; color: #111; }}
  .toolbar {{ margin-bottom: 16px; }}
  .toolbar button {{ padding: 6px 14px; font-size: 14px; cursor: pointer; }}
  h1 {{ font-size: 20px; margin: 0 0 16px; }}
  table {{ border-collapse: collapse; width: 100%; max-width: 640px; }}
  th, td {{ border-bottom: 1px solid #ccc; padding: 8px 10px; text-align: left; vertical-align: top; }}
  th {{ width: 38%; color: #444; font-weight: 600; }}
  .dip {{ margin-top: 24px; color: #555; font-size: 12px; }}
  @media print {{
    .toolbar {{ display: none; }}
    body {{ margin: 12mm; }}
  }}
</style>
</head>
<body>
  <div class="toolbar">
    <button type="button" onclick="window.print()">Yazdır</button>
  </div>
  <h1>{html.escape(baslik)}</h1>
  <table>{satirlar}</table>
  {dip}
</body>
</html>
"""


def belgeyi_yazdir(baslik: str, alanlar: list[tuple[str, str]], parent=None, dipnot: str | None = None):
    """HTML önizlemeyi tarayıcıda açar (window.print)."""
    klasor = Path(tempfile.gettempdir()) / "muhasebe_belge"
    klasor.mkdir(exist_ok=True)
    guvenli = "".join(c if c.isalnum() or c in "-_" else "_" for c in baslik)[:40] or "belge"
    dosya = klasor / f"{guvenli}.html"
    dosya.write_text(belge_html(baslik, alanlar, dipnot=dipnot), encoding="utf-8")
    webbrowser.open(dosya.as_uri())
    if parent is not None:
        messagebox.showinfo(
            "Yazdırma",
            "Belge tarayıcıda açıldı.\nYazdır iletişim kutusu için Yazdır düğmesine basın veya Ctrl+P kullanın.",
            parent=parent,
        )


class BelgeOnizlemeDialog(tk.Toplevel):
    """Belge kartı + Yazdır (+ isteğe bağlı Düzenle / ek düğmeler / Kalıcı Sil).

    Alt şerit sabit yükseklikte tutulur; Windows ölçeklemesinde etiketler kesilmesin diye
    ``tk.Button`` (açık zemin, koyu yazı) kullanılır.
    """

    def __init__(
        self,
        parent,
        baslik: str,
        alanlar: list[tuple[str, str]],
        *,
        dipnot: str | None = None,
        geometry: str = "640x520",
        muhasebe: tuple[str, int | None] | None = None,
        duzenle_komut=None,
        sil_komut=None,
        sil_etiket: str = "Kalıcı Sil",
        ek_butonlar: list[tuple[str, object]] | None = None,
    ):
        super().__init__(parent)
        self.baslik = baslik
        self.alanlar = list(alanlar)
        self.dipnot = dipnot
        self._deger_etiketleri: list[ttk.Label] = []
        self.title(baslik)
        if muhasebe and muhasebe[1]:
            from muhasebe_durum_ui import baslik_guncelle

            baslik_guncelle(self, baslik, *muhasebe)
        self.geometry(geometry)
        self.minsize(560, 420)
        self.transient(parent)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)

        # Alt şerit önce — govde expand ile üstte kalır, düğmeler her zaman görünür
        alt = tk.Frame(self, bg="#f0f0f0", padx=12, pady=10)
        alt.pack(fill="x", side="bottom")
        self._alt_serit = alt

        def _btn(metin, komut, *, tehlike=False):
            return tk.Button(
                alt,
                text=metin,
                command=komut,
                padx=12,
                pady=6,
                font=("Segoe UI", 10),
                bg="#c62828" if tehlike else "#e8e8e8",
                fg="#ffffff" if tehlike else "#111111",
                activebackground="#b71c1c" if tehlike else "#d0d0d0",
                activeforeground="#ffffff" if tehlike else "#111111",
                relief="raised",
                bd=1,
                cursor="hand2",
            )

        _btn("Kapat", self.destroy).pack(side="right", padx=(6, 0))
        _btn("Yazdır", self.yazdir).pack(side="right", padx=(6, 0))
        if muhasebe and muhasebe[1]:
            from muhasebe_durum_ui import fis_dugmesi

            try:
                fis_dugmesi(alt, muhasebe[0], lambda: muhasebe[1]).pack(side="right", padx=(6, 0))
            except Exception:
                pass
        if sil_komut:
            _btn(sil_etiket or "Kalıcı Sil", sil_komut, tehlike=True).pack(side="right", padx=(6, 0))
        for etiket, komut in reversed(list(ek_butonlar or [])):
            if etiket and komut:
                _btn(str(etiket), komut).pack(side="right", padx=(6, 0))
        if duzenle_komut:
            _btn("Düzenle", duzenle_komut).pack(side="right", padx=(6, 0))

        govde = ttk.Frame(self, padding=14)
        govde.pack(fill="both", expand=True)
        ttk.Label(govde, text=baslik, style="Baslik.TLabel").pack(anchor="w", pady=(0, 10))

        tablo = ttk.Frame(govde)
        tablo.pack(fill="both", expand=True)
        tablo.columnconfigure(1, weight=1)
        for i, (etiket, deger) in enumerate(self.alanlar):
            ttk.Label(tablo, text=f"{etiket}:", foreground="#444").grid(
                row=i, column=0, sticky="nw", padx=(0, 10), pady=4
            )
            deger_lbl = ttk.Label(tablo, text=str(deger or "—"), wraplength=420)
            deger_lbl.grid(row=i, column=1, sticky="nw", pady=4)
            self._deger_etiketleri.append(deger_lbl)

        if dipnot:
            ttk.Label(govde, text=dipnot, foreground="#666", wraplength=560).pack(
                anchor="w", pady=(12, 0)
            )

    def alanlari_yenile(self, alanlar: list[tuple[str, str]]):
        """Detay alanlarını yerinde günceller (düzenleme sonrası)."""
        self.alanlar = list(alanlar)
        for i, (_etiket, deger) in enumerate(self.alanlar):
            if i < len(self._deger_etiketleri):
                self._deger_etiketleri[i].configure(text=str(deger or "—"))

    def yazdir(self):
        belgeyi_yazdir(self.baslik, self.alanlar, parent=self, dipnot=self.dipnot)


def kasa_makbuz_onizle(parent, belge_no: str) -> bool:
    """Makbuz çıktısı / önizleme (yeni mali hareket üretmez)."""
    from database.finans_service import FinansService

    makbuz = FinansService.kasa_makbuz_belge_no_ile(belge_no)
    if not makbuz:
        return False
    from makbuz_cikti_ui import makbuz_ciktisi_ac

    makbuz_ciktisi_ac(parent, [int(makbuz.id)], bekle=True)
    return True


def kasa_makbuz_duzenle(parent, belge_no: str) -> bool:
    """Tahsilat/ödeme makbuzunu belge kimliğiyle düzenleme ekranında açar."""
    from database.finans_service import FinansService

    makbuz = FinansService.kasa_makbuz_belge_no_ile(belge_no)
    if not makbuz:
        # MKB-00046 gibi kullanıcıya görünen makbuz no
        try:
            makbuz = FinansService.kasa_makbuz_makbuz_no_ile(belge_no)
        except AttributeError:
            makbuz = None
    if not makbuz:
        return False
    from kasa_makbuz_ui import KasaMakbuzDialog

    tur = (makbuz.makbuz_turu or "TAHSILAT").upper()
    dialog = KasaMakbuzDialog(parent, makbuz_turu=tur, makbuz_id=int(makbuz.id))
    try:
        dialog.lift()
        dialog.focus_force()
    except Exception:
        pass
    parent.wait_window(dialog)
    return True


def cari_virman_onizle(parent, belge_no: str) -> bool:
    """CVR-… makbuzu veya bağlı -T / -O cari evrakı: cari virman makbuzu çıktısı."""
    from database.cari_virman_makbuz_service import CariVirmanMakbuzService

    kayit = CariVirmanMakbuzService.belge_no_ile(belge_no)
    if not kayit:
        return False
    from makbuz_cikti import virman_kimligi
    from makbuz_cikti_ui import makbuz_ciktisi_ac

    makbuz_ciktisi_ac(parent, [virman_kimligi(kayit.id)], bekle=True)
    return True


def gider_fisi_onizle(parent, belge_no: str, *, fis_id: int | None = None) -> bool:
    from database.finans_service import FinansService
    from database.kredi_gider_fisi_service import KrediGiderFisiService
    from database.models.hizmet import gider_sinifi_etiket

    belge_no = (belge_no or "").strip()
    if not belge_no and not fis_id:
        return False

    zorla_fis = None
    if fis_id:
        from database.evrak_kimlik import EvrakKimlikHatasi, gider_fisi_id_ile

        try:
            zorla_fis = gider_fisi_id_ile(int(fis_id), belge_no)
        except EvrakKimlikHatasi as hata:
            messagebox.showerror("Belge açılamadı", str(hata), parent=parent)
            return True
        belge_no = (zorla_fis.belge_no or "").strip()
        if KrediGiderFisiService._finansman_fisi_mi(zorla_fis):
            from kredi_gider_fisi_ui import kredi_gider_fisini_ac

            return kredi_gider_fisini_ac(parent, fis_id=int(zorla_fis.id))

    # Kredi / nakit avans: yalnız gerçek finansman gider türleri (kartla HIZMET gideri değil)
    ozet = None
    if zorla_fis is None:
        try:
            ozet = KrediGiderFisiService.ozet(gider_belge_no=belge_no)
            if ozet is None:
                ozet = KrediGiderFisiService.ozet(odeme_belge_no=belge_no)
        except Exception:
            ozet = None
        if ozet and ozet.get("satirlar"):
            nolar = {(s.get("belge_no") or "").strip() for s in ozet["satirlar"]}
            if belge_no not in nolar:
                from database.evrak_kimlik import gider_fisi_birebir

                if gider_fisi_birebir(belge_no):
                    ozet = None
    if ozet and ozet.get("satirlar"):
        finansman_satir = any(
            KrediGiderFisiService.finansman_turu_mi(s.get("gider_turu"))
            or s.get("kaynak_kredi_id")
            for s in ozet["satirlar"]
        )
        if not finansman_satir and not ozet.get("kredi_id"):
            ozet = None
    if ozet and ozet.get("satirlar"):
        taksit_yazi = "—"
        if ozet.get("taksit_no"):
            taksit_yazi = f"{ozet['taksit_no']}/{ozet.get('taksit_sayisi') or '?'}"
        alanlar = [
            ("Firma", ozet.get("firma") or "—"),
            ("Banka", ozet.get("banka") or "—"),
            ("Kredi", ozet.get("kredi_adi") or "—"),
            ("Kredi belge", ozet.get("kredi_belge") or "—"),
            ("Taksit", taksit_yazi),
            ("Ödeme belgesi", ozet.get("odeme_belge_no") or "—"),
            ("Ödeme tarihi", _tarih(ozet.get("odeme_tarihi"))),
            ("Ödeme hesabı", ozet.get("odeme_hesabi") or "—"),
            ("Anapara (gider değil)", _para(ozet.get("anapara"))),
            ("Faiz gideri", _para(ozet.get("faiz"))),
            ("Masraf gideri", _para(ozet.get("masraf"))),
            ("Toplam gider", _para(ozet.get("toplam_gider"))),
            ("Muhasebe", ozet.get("muhasebe_durum_etiket") or "—"),
        ]
        for s in ozet["satirlar"]:
            hesap = s.get("muhasebe_hesap_kodu") or "—"
            if s.get("muhasebe_hesap_adi"):
                hesap = f"{hesap} — {s['muhasebe_hesap_adi']}"
            alanlar.append(
                (
                    f"{s.get('gider_turu') or 'Gider'} ({s.get('belge_no')})",
                    f"{_para(s.get('tutar'))} | {hesap} | {s.get('muhasebe_durum_etiket') or '—'}",
                )
            )
        ilk_id = ozet["satirlar"][0].get("id")
        dialog = BelgeOnizlemeDialog(
            parent,
            "Kredi / Finansman Gider Fişi",
            alanlar,
            muhasebe=("gider_fisi", ilk_id) if ilk_id else None,
        )
        from kredi_erisim_ui import belge_cubugu, gider_kaynagi

        secili = next((s.get("id") for s in ozet["satirlar"] if (s.get("belge_no") or "").strip() == belge_no), ilk_id)
        if secili:
            belge_cubugu(dialog, gider_kaynagi(secili), once=dialog._alt_serit)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    fis = zorla_fis or FinansService.gider_fisi_belge_no_ile(belge_no)
    if not fis:
        return False
    if (fis.belge_no or "").strip() != belge_no:
        messagebox.showerror(
            "Belge açılamadı",
            f"Seçilen evrak {belge_no} ile bulunan gider fişi {fis.belge_no} aynı değil. "
            "Başka evrak açılmadı.",
            parent=parent,
        )
        return True

    def _alanlar_kur(f):
        hiz = getattr(f, "hizmet", None)
        if hiz:
            hizmet_yazi = f"{hiz.hizmet_kodu} — {hiz.hizmet_adi}"
            sinif = gider_sinifi_etiket(hiz.gider_sinifi)
            if sinif:
                hizmet_yazi = f"{hizmet_yazi} ({sinif})"
        else:
            hizmet_yazi = "—"
        hesap = f.finans_hesap
        if hesap:
            if (hesap.hesap_turu or "").upper() == "KASA":
                hesap_yazi = f"Kasa — {hesap.hesap_adi}"
            else:
                hesap_yazi = hesap.hesap_adi
        else:
            hesap_yazi = "—"
        mh_kod = getattr(f, "muhasebe_hesap_kodu", None) or "—"
        mh_durum = KrediGiderFisiService.durum_etiket(getattr(f, "muhasebe_durum", None))
        from database.gider_kart_odeme_service import gider_baglanti_ozeti

        bag = gider_baglanti_ozeti(gider_fisi_id=int(f.id)) or {}
        return [
            ("Belge no", f.belge_no),
            ("Tarih", _tarih(f.tarih)),
            ("Ödeme hesabı", hesap_yazi),
            ("Gider hizmeti", hizmet_yazi),
            ("Gider türü", f.gider_turu or "—"),
            ("Tutar", _para(f.tutar)),
            ("Ödenen (mahsup)", _para(bag.get("mahsup"))),
            ("Kalan", _para(bag.get("kalan"))),
            ("Durum", bag.get("durum") or f.durum or "—"),
            ("Muhasebe hesabı", mh_kod),
            ("Muhasebe durumu", mh_durum),
            ("Bağlı ödeme", bag.get("kk_odeme_belge") or f.bagli_belge_no or "—"),
            ("Açıklama", f.aciklama or "—"),
        ]

    alanlar = _alanlar_kur(fis)

    def _duzenle():
        from kredi_erisim_ui import gider_kaynagi, islem_calistir

        kredi_k = gider_kaynagi(fis.id)
        if kredi_k:
            islem_calistir(dialog, "odemeler" if kredi_k.get("odeme_id") else "masraf", kredi_k)
            return
        from gider_fisi_ui import GiderFisiDuzenleDialog

        dlg = GiderFisiDuzenleDialog(dialog, fisi_id=int(fis.id))
        dialog.wait_window(dlg)
        if dlg.result:
            yen = FinansService.gider_fisi_getir(int(fis.id))
            if yen:
                dialog.alanlari_yenile(_alanlar_kur(yen))

    def _sil():
        if gider_fisi_sil(dialog, gider_fisi_id=int(fis.id)):
            dialog.destroy()

    def _odeme_duzenle():
        from database.gider_kart_odeme_service import gider_baglanti_ozeti
        from finans_ui import KrediKartiOdemeDialog

        bag = gider_baglanti_ozeti(gider_fisi_id=int(fis.id)) or {}
        bn = (bag.get("kk_odeme_belge") or fis.bagli_belge_no or "").strip()
        if not bn:
            messagebox.showinfo("Ödeme", "Bağlı kart ödemesi yok.", parent=dialog)
            return
        dlg = KrediKartiOdemeDialog(dialog, odeme_belge_no=bn)
        try:
            dlg.lift()
            dlg.focus_force()
        except Exception:
            pass
        dialog.wait_window(dlg)
        yen = FinansService.gider_fisi_getir(int(fis.id))
        if yen:
            dialog.alanlari_yenile(_alanlar_kur(yen))

    def _odeme_kalici_sil():
        from database.gider_kart_odeme_service import gider_baglanti_ozeti

        bag = gider_baglanti_ozeti(gider_fisi_id=int(fis.id)) or {}
        bn = (bag.get("kk_odeme_belge") or fis.bagli_belge_no or "").strip()
        if not bn:
            messagebox.showinfo("Ödeme", "Bağlı kart ödemesi yok.", parent=dialog)
            return
        if kk_odeme_kalici_sil_ui(dialog, belge_no=bn):
            yen = FinansService.gider_fisi_getir(int(fis.id))
            if yen:
                dialog.alanlari_yenile(_alanlar_kur(yen))

    bag0 = None
    try:
        from database.gider_kart_odeme_service import gider_baglanti_ozeti as _gbo

        bag0 = _gbo(gider_fisi_id=int(fis.id))
    except Exception:
        bag0 = None
    dip = (
        "Düzenle aynı gider kimliğini korur; ödeme tutarını sessizce değiştirmez. "
        "Ödeme değişikliği «Ödemeyi Düzenle» ile yapılır. "
        "Kalıcı Sil = veritabanından silme (IPTAL/arşiv değil); bağlı ödeme korunur."
    )
    if bag0 and bag0.get("kk_odeme_belge"):
        dip = (
            f"Bağlı ödeme: {bag0['kk_odeme_belge']} · mahsup {_para(bag0.get('mahsup'))} · "
            f"kalan {_para(bag0.get('kalan'))}. "
        ) + dip

    ek = []
    if bag0 and bag0.get("kk_odeme_belge"):
        ek.append(("Ödemeyi Düzenle", _odeme_duzenle))
        ek.append(("Ödemeyi Kalıcı Sil", _odeme_kalici_sil))

    dialog = BelgeOnizlemeDialog(
        parent,
        "Gider Fişi",
        alanlar,
        geometry="720x560",
        muhasebe=("gider_fisi", fis.id),
        duzenle_komut=_duzenle if (fis.durum or "") != "IPTAL" else None,
        sil_komut=_sil,
        sil_etiket="Gideri Kalıcı Sil",
        ek_butonlar=ek,
        dipnot=dip,
    )
    from kredi_erisim_ui import belge_cubugu, gider_kaynagi

    def _kredi_yenile():
        yen = FinansService.gider_fisi_getir(int(fis.id))
        if yen:
            dialog.alanlari_yenile(_alanlar_kur(yen))

    belge_cubugu(dialog, gider_kaynagi(fis.id), once=dialog._alt_serit, yenile=_kredi_yenile)
    if dialog.winfo_exists():
        parent.wait_window(dialog)
    return True


def _kalici_sil_uyari_penceresi(
    parent,
    *,
    baslik: str,
    metin: str,
    onay_etiket: str = "Kalıcı Sil",
) -> str | None:
    """Varsayılan Vazgeç. Onayda neden metni döner; vazgeçte None."""
    win = tk.Toplevel(parent)
    win.title(baslik)
    win.transient(parent)
    win.grab_set()
    from ui_pencere import pencere_os_krom_ac

    pencere_os_krom_ac(win)
    win.geometry("620x420")
    win.minsize(520, 360)
    sonuc: dict = {"neden": None}
    ttk.Label(win, text=metin, wraplength=580, justify="left").pack(anchor="w", padx=14, pady=14)
    ttk.Label(win, text="Neden (zorunlu):").pack(anchor="w", padx=14)
    neden = ttk.Entry(win, width=64)
    neden.pack(fill="x", padx=14, pady=4)
    neden.insert(0, "Kullanıcı kalıcı silme onayı")

    def _vazgec():
        sonuc["neden"] = None
        win.destroy()

    def _onay():
        n = neden.get().strip()
        if not n:
            messagebox.showerror("Sil", "Silme nedeni yazın.", parent=win)
            return
        sonuc["neden"] = n
        win.destroy()

    alt = tk.Frame(win, bg="#f0f0f0", padx=12, pady=10)
    alt.pack(fill="x", side="bottom")
    vazgec = tk.Button(
        alt, text="Vazgeç", command=_vazgec, padx=14, pady=6, font=("Segoe UI", 10),
        bg="#e8e8e8", fg="#111",
    )
    vazgec.pack(side="right")
    tk.Button(
        alt, text=onay_etiket, command=_onay, padx=14, pady=6, font=("Segoe UI", 10),
        bg="#c62828", fg="#fff", activebackground="#b71c1c", activeforeground="#fff",
    ).pack(side="right", padx=(0, 8))
    vazgec.focus_set()
    parent.wait_window(win)
    return sonuc["neden"]


def gider_fisi_sil(parent, *, gider_fisi_id: int | None = None, belge_no: str | None = None) -> bool:
    """Gider fişi kalıcı silme: uyarı (varsayılan Vazgeç) → DB DELETE; bağlı ödeme korunur."""
    from database import gider_kart_odeme_service as gk
    from database.access import yetki_var
    from database.finans_service import FinansService

    if not yetki_var("finans_duzenleme", "iptal"):
        messagebox.showerror("Yetki", "Gider fişi silme yetkiniz yok.", parent=parent)
        return False
    try:
        if gider_fisi_id is None:
            fis = FinansService.gider_fisi_belge_no_ile((belge_no or "").strip())
            if not fis:
                raise ValueError("Gider fişi bulunamadı.")
            gider_fisi_id = int(fis.id)
        from kredi_erisim_ui import gider_kaynagi, kredi_silme_yonlendir

        if kredi_silme_yonlendir(parent, gider_kaynagi(int(gider_fisi_id))):
            return False
        ozet = gk.gider_fisi_silme_ozeti(int(gider_fisi_id))
    except (ValueError, TypeError) as hata:
        messagebox.showerror("Silinemedi", str(hata), parent=parent)
        return False

    tarih_yazi = ozet["tarih"].strftime("%d.%m.%Y") if ozet.get("tarih") else "—"
    korunan = ozet.get("korunan") or []
    metin = (
        f"Evrak türü: Gider fişi\n"
        f"Belge: {ozet['belge_no']} — {tarih_yazi} — {ozet['cari']} — {_para(ozet['tutar'])}\n"
        f"Durum: {ozet.get('durum') or '—'}\n"
        f"Bağlı ödeme: {ozet.get('bagli_odeme') or 'yok'}\n\n"
        f"Etkilenecekler:\n- " + "\n- ".join(ozet.get("etkilenecek") or []) + "\n\n"
        + (
            ("Korunacaklar:\n- " + "\n- ".join(korunan) + "\n\n")
            if korunan
            else ""
        )
        + "Bu işlem IPTAL/arşiv değildir; kayıt veritabanından kalıcı silinir.\n"
        "Bankadaki gerçek kart çekimi iptal olmaz."
    )
    n = _kalici_sil_uyari_penceresi(
        parent, baslik="Gideri Kalıcı Sil", metin=metin, onay_etiket="Kalıcı Sil"
    )
    if not n:
        return False
    try:
        gk.gider_fisi_kalici_sil(int(gider_fisi_id), n)
    except (ValueError, PermissionError) as hata:
        messagebox.showerror("Silinemedi", str(hata), parent=parent)
        return False
    messagebox.showinfo(
        "Kalıcı silindi",
        f"{ozet['belge_no']} veritabanından silindi. Bağlı ödeme korunur.",
        parent=parent,
    )
    return True


def kk_odeme_kalici_sil_ui(parent, *, belge_no: str) -> bool:
    """Ödeme evrakı kalıcı silme uyarı + DB DELETE; bağlı gider korunur."""
    from database import gider_kart_odeme_service as gk
    from database.access import yetki_var

    if not yetki_var("finans_duzenleme", "iptal"):
        messagebox.showerror("Yetki", "Ödeme silme yetkiniz yok.", parent=parent)
        return False
    try:
        ozet = gk.kk_odeme_silme_ozeti(kk_odeme_belge_no=(belge_no or "").strip())
    except (ValueError, TypeError) as hata:
        messagebox.showerror("Silinemedi", str(hata), parent=parent)
        return False
    tarih_yazi = ozet["tarih"].strftime("%d.%m.%Y") if ozet.get("tarih") else "—"
    metin = (
        f"Evrak türü: Kredi kartı ödemesi\n"
        f"Belge: {ozet['belge_no']} — {tarih_yazi} — {_para(ozet['tutar'])} — "
        f"{ozet.get('taksit_sayisi') or 1} taksit\n"
        f"Bağlı gider: {ozet.get('bagli_gider') or 'yok'}\n\n"
        f"Etkilenecekler:\n- " + "\n- ".join(ozet.get("etkilenecek") or []) + "\n\n"
        f"Korunacaklar:\n- " + "\n- ".join(ozet.get("korunan") or []) + "\n\n"
        "Bankadaki gerçek çekim iptal olmaz; yalnız program kaydı silinir."
    )
    n = _kalici_sil_uyari_penceresi(
        parent, baslik="Ödemeyi Kalıcı Sil", metin=metin, onay_etiket="Kalıcı Sil"
    )
    if not n:
        return False
    try:
        gk.kk_odeme_kalici_sil(kk_odeme_belge_no=ozet["belge_no"], neden=n)
    except (ValueError, PermissionError) as hata:
        messagebox.showerror("Silinemedi", str(hata), parent=parent)
        return False
    messagebox.showinfo(
        "Kalıcı silindi",
        f"{ozet['belge_no']} silindi. Bağlı gider korunur.",
        parent=parent,
    )
    return True


def _cari_virman_alanlari(belge_no: str) -> list[tuple[str, str]]:
    from database.cari_service import CariService

    from database.islem_saati import saat_metni

    kayit = CariService.virman_getir(belge_no)
    return [
        ("Belge no", belge_no),
        ("Tür", "Cari Virman"),
        ("Tarih", _tarih(kayit["tarih"])),
        ("İşlem Saati", saat_metni(kayit.get("islem_saati"))),
        ("Kaynak cari", f"{kayit['kaynak_kodu']} — {kayit['kaynak_unvan']}"),
        ("Hedef cari", f"{kayit['hedef_kodu']} — {kayit['hedef_unvan']}"),
        ("Tutar", _para(kayit["tutar"])),
        ("Açıklama", kayit["aciklama"] or "—"),
    ]


def _virman_listesi_yenile(parent) -> None:
    """Virman listesi / giriş paneli / cari ekranlarını mümkünse yenile."""
    kok = parent
    try:
        kok = parent.winfo_toplevel()
    except tk.TclError:
        pass
    if hasattr(kok, "virman_listesini_yenile"):
        try:
            kok.virman_listesini_yenile()
        except Exception:
            pass
    if hasattr(kok, "cari_hareketlerini_yenile"):
        try:
            kok.cari_hareketlerini_yenile()
        except Exception:
            pass
    if hasattr(kok, "ekstre_yenile"):
        try:
            kok.ekstre_yenile()
        except Exception:
            pass


def _cari_ve_pos_yenile(parent) -> None:
    """Tahsilat Sil sonrası cari kart ve POS listesini yenile."""
    _virman_listesi_yenile(parent)
    adaylar = [parent]
    try:
        adaylar.append(parent.winfo_toplevel())
    except tk.TclError:
        pass
    try:
        master = getattr(parent, "master", None)
        if master is not None:
            adaylar.append(master)
            adaylar.append(master.winfo_toplevel())
    except tk.TclError:
        pass
    gorulen = set()
    for w in adaylar:
        if w is None:
            continue
        wid = id(w)
        if wid in gorulen:
            continue
        gorulen.add(wid)
        for ad in (
            "yenile",
            "hareketleri_yenile",
            "_hareketleri_yukle",
            "listeyi_yenile",
            "_pos_islemleri_yenile",
        ):
            fn = getattr(w, ad, None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass


def _pos_evrak_secici(parent, adaylar: list[dict]) -> dict | None:
    """Birden fazla bağlı evrak varsa kullanıcıya seçtirir."""
    if not adaylar:
        return None
    if len(adaylar) == 1:
        return adaylar[0]
    win = tk.Toplevel(parent)
    win.title("Bağlı evraklar")
    win.transient(parent)
    win.grab_set()
    from ui_pencere import pencere_os_krom_ac

    pencere_os_krom_ac(win)
    secim: dict = {"kayit": None}
    ttk.Label(
        win,
        text="Bu satıra birden fazla evrak bağlı. Açılacak kaydı seçin:",
        wraplength=420,
    ).pack(anchor="w", padx=12, pady=(12, 6))
    liste = tk.Listbox(win, height=min(8, len(adaylar) + 1), width=64)
    liste.pack(fill="both", expand=True, padx=12, pady=4)
    for a in adaylar:
        liste.insert("end", a.get("etiket") or a.get("belge_no") or "—")
    liste.selection_set(0)

    def _ac(_e=None):
        ix = liste.curselection()
        if not ix:
            return
        secim["kayit"] = adaylar[int(ix[0])]
        win.destroy()

    def _vazgec():
        secim["kayit"] = None
        win.destroy()

    liste.bind("<Double-1>", _ac)
    alt = ttk.Frame(win, padding=10)
    alt.pack(fill="x")
    vazgec = ttk.Button(alt, text="Vazgeç", command=_vazgec)
    vazgec.pack(side="right")
    ttk.Button(alt, text="Aç", command=_ac).pack(side="right", padx=(0, 8))
    vazgec.focus_set()
    parent.wait_window(win)
    return secim["kayit"]


def pos_fisi_ac(
    parent,
    *,
    belge_no: str | None = None,
    pos_valor_id=None,
    cari_id=None,
) -> bool:
    """Program genelinde ortak POS tahsilat fişi açma / düzenleme.

    Makbuza bağlı kayıtta makbuz düzenleme ekranına yönlendirir.
    """
    from database.finans_service import FinansService

    belge_no = (belge_no or "").strip() or None
    try:
        if pos_valor_id is not None:
            kayit = FinansService.pos_valor_aktif_bul(pos_valor_id=pos_valor_id)
        elif belge_no:
            kayit = FinansService.pos_valor_aktif_bul(belge_no, cari_id=cari_id)
        else:
            return False
    except Exception as hata:
        messagebox.showerror("POS fişi", str(hata), parent=parent)
        return True
    if not kayit:
        return False
    if kayit.get("makbuz_bagli") and kayit.get("makbuz_belge_no"):
        messagebox.showinfo(
            "POS fişi",
            (
                f"{kayit['belge_no']} makbuza bağlı POS tahsilatıdır.\n"
                f"Düzenleme için makbuz açılıyor: {kayit['makbuz_belge_no']}"
            ),
            parent=parent,
        )
        return bool(kasa_makbuz_duzenle(parent, kayit["makbuz_belge_no"]))
    from finans_ui import BankaIslemPosTahsilatDialog

    dialog = BankaIslemPosTahsilatDialog(
        parent,
        belge_no=kayit["belge_no"],
        pos_valor_id=int(kayit["id"]),
    )
    if dialog.winfo_exists():
        parent.wait_window(dialog)
    if getattr(dialog, "result", None):
        _cari_ve_pos_yenile(parent)
    return True


def pos_fisi_sil(
    parent,
    *,
    belge_no: str | None = None,
    pos_valor_id=None,
    cari_id=None,
) -> bool:
    """Ortak POS silme: uyarı (varsayılan Vazgeç) → kalıcı kayıt silme."""
    from database.access import yetki_var
    from database.finans_service import FinansService

    if not yetki_var("finans_duzenleme", "iptal"):
        messagebox.showerror("Yetki", "POS tahsilatı silme yetkiniz yok.", parent=parent)
        return False
    belge_no = (belge_no or "").strip() or None
    try:
        if pos_valor_id is None and belge_no:
            hedef = FinansService.pos_valor_aktif_bul(belge_no, cari_id=cari_id)
            if not hedef:
                raise ValueError(f"{belge_no} için aktif POS tahsilatı bulunamadı.")
            pos_valor_id = hedef["id"]
        ozet = FinansService.pos_silme_ozeti(int(pos_valor_id))
    except (ValueError, TypeError) as hata:
        messagebox.showerror("Silinemedi", str(hata), parent=parent)
        return False
    if ozet.get("makbuz_bagli"):
        messagebox.showinfo(
            "Silinemedi",
            "Bu POS kaydı tahsilat makbuzuna bağlı; makbuz kartındaki Sil ile iptal edin.",
            parent=parent,
        )
        return False

    win = tk.Toplevel(parent)
    win.title("POS tahsilatını tamamen sil")
    win.transient(parent)
    win.grab_set()
    from ui_pencere import pencere_os_krom_ac

    pencere_os_krom_ac(win)
    onay: dict = {"ok": False}
    govde = ttk.Frame(win, padding=14)
    govde.pack(fill="both", expand=True)
    ttk.Label(govde, text="POS tahsilatı tamamen silinsin mi?", style="Baslik.TLabel").pack(
        anchor="w", pady=(0, 8)
    )
    satirlar = [
        f"Belge: {ozet['belge_no']}",
        f"Tarih: {_tarih(ozet['tarih'])}",
        f"Cari: {ozet['cari']}",
        f"Brüt tutar: {_para(ozet['brut'])}",
        f"POS hesabı: {ozet['pos_hesap']}",
        f"Komisyon: {_para(ozet['komisyon'])} · Net: {_para(ozet['net'])}",
        "",
        "Etkilenecek bağlı kayıtlar:",
    ]
    for b in ozet.get("baglilar") or []:
        satirlar.append(f"• {b}")
    satirlar.append("")
    if ozet.get("zaten_iptal"):
        satirlar.append(
            "Onaylanırsa bu POS kaydı listeden kalıcı olarak silinir.\n"
            "Kayıt zaten iptal olduğu için cari, banka ve komisyon etkisi yeniden çevrilmez.\n"
            "Satış faturası silinmez. Bankaya otomatik iade talimatı gönderilmez."
        )
    else:
        satirlar.append(
            "Onaylanırsa bu POS kaydı listeden kalıcı olarak silinir.\n"
            "Cari, POS ve banka aktarım payı bir kez geri alınır; satış faturası silinmez.\n"
            "Banka veya POS sağlayıcısına otomatik iade talimatı gönderilmez."
        )
    ttk.Label(govde, text="\n".join(satirlar), justify="left", wraplength=480).pack(
        anchor="w"
    )
    alt = ttk.Frame(win, padding=(14, 10))
    alt.pack(fill="x")

    def _sil():
        onay["ok"] = True
        win.destroy()

    def _vazgec():
        onay["ok"] = False
        win.destroy()

    vazgec = ttk.Button(alt, text="Vazgeç", command=_vazgec)
    vazgec.pack(side="right")
    ttk.Button(alt, text="Tamamen Sil", command=_sil).pack(side="right", padx=(0, 8))
    vazgec.focus_set()
    win.bind("<Escape>", lambda _e: _vazgec())
    parent.wait_window(win)
    if not onay["ok"]:
        return False
    try:
        FinansService.pos_tamamen_sil(
            int(ozet["id"]),
            neden=f"POS tahsilatı tamamen silindi {ozet['belge_no']}",
        )
    except (ValueError, PermissionError, RuntimeError) as hata:
        messagebox.showerror("Silinemedi", str(hata), parent=parent)
        return False
    messagebox.showinfo("Silindi", f"{ozet['belge_no']} tamamen silindi.", parent=parent)
    _cari_ve_pos_yenile(parent)
    return True


def cari_islem_onizle(
    parent, belge_no: str, tur: str = "", *, islem_id: int | None = None
) -> bool:
    from database.cari_service import CariService

    if islem_id is not None:
        from database.database import get_session
        from database.models.cari import CariIslem
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        with get_session() as session:
            kayit = session.scalar(
                select(CariIslem)
                .options(selectinload(CariIslem.cari))
                .where(CariIslem.id == int(islem_id))
            )
            if kayit is None:
                return False
            bulunan = (kayit.belge_no or "").strip()
            istenen = (belge_no or "").strip()
            if istenen and bulunan and istenen != bulunan:
                raise ValueError(
                    f"Seçilen evrak {istenen} ile cari hareket {int(kayit.id)} "
                    f"({bulunan}) aynı belge değil. Başka evrak açılmadı."
                )
            session.expunge(kayit)
            if kayit.cari is not None:
                session.expunge(kayit.cari)
            kayitlar = [kayit]
            belge_no = bulunan or istenen
            tur = tur or (kayit.islem_turu or "")
    else:
        kayitlar = CariService.islemler_belge_no_ile(belge_no)
    if not kayitlar:
        return False
    duzenle_komut = None
    sil_komut = None
    dialog_ref: dict = {"dlg": None}
    if belge_no.startswith("VRM-") or (tur or "").casefold() in ("cari virman", "virman"):
        try:
            alanlar = _cari_virman_alanlari(belge_no)
        except ValueError:
            return False
        baslik = "Cari Virman"

        def duzenle_komut():
            from app import CariVirmanDialog

            dlg = dialog_ref["dlg"]
            if dlg is None or not dlg.winfo_exists():
                return
            form = CariVirmanDialog(dlg, belge_no=belge_no)
            if not form.winfo_exists():
                return
            dlg.wait_window(form)
            if not form.result:
                return
            try:
                dlg.alanlari_yenile(_cari_virman_alanlari(belge_no))
            except ValueError as hata:
                messagebox.showerror("Virman", str(hata), parent=dlg)
                dlg.destroy()
                return
            _virman_listesi_yenile(parent)

        def sil_komut():
            dlg = dialog_ref["dlg"]
            if dlg is None or not dlg.winfo_exists():
                return
            try:
                kayit = CariService.virman_getir(belge_no)
            except ValueError as hata:
                messagebox.showerror("Silinemedi", str(hata), parent=dlg)
                return
            kaynak = f"{kayit['kaynak_kodu']} — {kayit['kaynak_unvan']}"
            hedef = f"{kayit['hedef_kodu']} — {kayit['hedef_unvan']}"
            metin = (
                f"Belge türü: Cari Virman Fişi\n"
                f"Belge: {belge_no}\n"
                f"Tarih: {_tarih(kayit['tarih'])}\n"
                f"Tutar: {_para(kayit['tutar'])}\n"
                f"Alacak cari: {kaynak}\n"
                f"Borç cari: {hedef}\n\n"
                "Bu fiş ve fişe ait iki cari hareketi kalıcı silinecek."
            )
            neden = _kalici_sil_uyari_penceresi(
                dlg, baslik="Fişi Kalıcı Sil", metin=metin, onay_etiket="Kalıcı Sil"
            )
            if not neden:
                return
            try:
                CariService.virman_kalici_sil(belge_no, neden=neden)
            except (ValueError, PermissionError) as hata:
                messagebox.showerror("Silinemedi", str(hata), parent=dlg)
                return
            _virman_listesi_yenile(parent)
            dlg.destroy()
    else:
        islem = kayitlar[0]
        cari = getattr(islem, "cari", None)
        tutar = islem.alacak if float(islem.alacak or 0) else islem.borc
        alanlar = [
            ("Belge no", islem.belge_no),
            ("Tür", islem.islem_turu or tur or "—"),
            ("Tarih", _tarih(islem.tarih)),
            ("Cari", f"{cari.cari_kodu} — {cari.unvan}" if cari else "—"),
            ("Hesap", islem.hesap_adi or "—"),
            ("Tutar", _para(tutar)),
            ("Borç", _para(islem.borc) if float(islem.borc or 0) else "—"),
            ("Alacak", _para(islem.alacak) if float(islem.alacak or 0) else "—"),
            ("Açıklama", islem.aciklama or "—"),
        ]
        baslik = islem.islem_turu or "Cari İşlem"
        tur_u = (islem.islem_turu or tur or "").strip()
        if tur_u in ("Tahsilat", "Ödeme", "CARİ TAHSİLAT", "CARİ ÖDEME"):
            from database.access import yetki_var
            from database.finans_service import FinansService

            cari_id = int(islem.cari_id) if islem.cari_id else None
            pos_kaynak = None
            try:
                pos_kaynak = FinansService.pos_valor_aktif_bul(belge_no, cari_id=cari_id)
            except Exception:
                pos_kaynak = None
            if pos_kaynak and not pos_kaynak.get("makbuz_bagli"):

                def duzenle_komut():
                    dlg = dialog_ref["dlg"]
                    if dlg is None or not dlg.winfo_exists():
                        return
                    if pos_fisi_ac(
                        dlg,
                        belge_no=pos_kaynak["belge_no"],
                        pos_valor_id=int(pos_kaynak["id"]),
                        cari_id=cari_id,
                    ):
                        try:
                            yeniler = CariService.islemler_belge_no_ile(belge_no)
                            if yeniler:
                                y = yeniler[0]
                                yc = getattr(y, "cari", None)
                                yt = y.alacak if float(y.alacak or 0) else y.borc
                                dlg.alanlari_yenile(
                                    [
                                        ("Belge no", y.belge_no),
                                        ("Tür", y.islem_turu or tur or "—"),
                                        ("Tarih", _tarih(y.tarih)),
                                        (
                                            "Cari",
                                            f"{yc.cari_kodu} — {yc.unvan}" if yc else "—",
                                        ),
                                        ("Hesap", y.hesap_adi or "—"),
                                        ("Tutar", _para(yt)),
                                        ("Borç", _para(y.borc) if float(y.borc or 0) else "—"),
                                        (
                                            "Alacak",
                                            _para(y.alacak) if float(y.alacak or 0) else "—",
                                        ),
                                        ("Açıklama", y.aciklama or "—"),
                                    ]
                                )
                        except Exception:
                            pass

            if yetki_var("finans_duzenleme", "iptal"):

                def sil_komut():
                    dlg = dialog_ref["dlg"]
                    if dlg is None or not dlg.winfo_exists():
                        return
                    # EVB-BNC/THS/ODM: cari-kart THS/ODM kimliği yok; kalıcı sil = evo_cari_hareket_sil
                    # (iptal/ters hareket üretmez; eş banka EVB-BN + engel yazar).
                    if belge_no.upper().startswith(("EVB-BNC-", "EVB-THS-", "EVB-ODM-")):
                        n = _kalici_sil_uyari_penceresi(
                            dlg,
                            baslik="Kalıcı Sil",
                            metin=(
                                f"Belge: {belge_no}\n"
                                f"Cari: {alanlar[3][1] if len(alanlar) > 3 else '—'}\n"
                                f"Tutar: {_para(tutar)}\n\n"
                                "Bu Evo aktarım tahsilat/ödeme satırı kalıcı silinsin mi?\n"
                                "Bağlı açık kalem ve eş banka hareketi (EVB-BN) kaldırılır;\n"
                                "yeniden aktarım engellenir. İptal/ters hareket üretilmez."
                            ),
                            onay_etiket="Kalıcı Sil",
                        )
                        if not n:
                            return
                        try:
                            CariService.evo_cari_hareket_sil(int(islem.id), neden=n)
                        except (ValueError, PermissionError) as hata:
                            messagebox.showerror("Silinemedi", str(hata), parent=dlg)
                            return
                        _cari_ve_pos_yenile(parent)
                        dlg.destroy()
                        return
                    try:
                        hedef = FinansService.tahsilat_detay_hedef_coz(
                            belge_no, cari_id=cari_id
                        )
                    except ValueError as hata:
                        messagebox.showerror("Silinemedi", str(hata), parent=dlg)
                        return
                    if hedef["tur"] == "pos_valor":
                        if pos_fisi_sil(
                            dlg,
                            pos_valor_id=int(hedef["id"]),
                            belge_no=hedef["belge_no"],
                            cari_id=cari_id,
                        ):
                            dlg.destroy()
                        return
                    no_goster = hedef.get("makbuz_no") or hedef["belge_no"]
                    if not messagebox.askyesno(
                        "Tahsilatı Sil",
                        (
                            f"Belge no: {hedef['belge_no']}\n"
                            f"Makbuz / kayıt: {no_goster}\n"
                            f"Cari: {hedef['cari']}\n"
                            f"Tarih: {_tarih(hedef['tarih'])}\n"
                            f"Tutar: {_para(hedef['tutar'])}\n"
                            f"Bağlı hesap: {hedef['hesap']}\n"
                            f"Kayıt kimliği: {hedef['tur']} #{hedef['id']}\n\n"
                            "Bu tahsilat aktif cari hareketlerden çıkarılsın mı?\n"
                            "Fatura kapamaları çözülür; aktarılmamış POS net/komisyon etkisi kaldırılır.\n"
                            "Aktarılmış veya muhasebeleştirilmiş kayıtta ters kayıt uygulanır."
                        ),
                        parent=dlg,
                        default=messagebox.NO,
                    ):
                        return
                    try:
                        kwargs = {"neden": f"Tahsilat silindi {hedef['belge_no']}"}
                        if hedef["tur"] == "makbuz":
                            kwargs["makbuz_id"] = hedef["id"]
                        else:
                            kwargs["cari_islem_id"] = hedef["id"]
                        FinansService.tahsilat_detay_iptal(**kwargs)
                    except (ValueError, PermissionError) as hata:
                        messagebox.showerror("Silinemedi", str(hata), parent=dlg)
                        return
                    _cari_ve_pos_yenile(parent)
                    dlg.destroy()
    muhasebe = None
    try:
        from muhasebe_durum_ui import belge_no_kaynagi, cari_islem_kaynagi

        if baslik == "Cari Virman":
            muhasebe = ("cari_virman", belge_no_kaynagi("cari_virman", belge_no))
        else:
            muhasebe = cari_islem_kaynagi(kayitlar[0].id)
    except Exception:
        muhasebe = None
    dialog = BelgeOnizlemeDialog(
        parent,
        baslik,
        alanlar,
        muhasebe=muhasebe,
        duzenle_komut=duzenle_komut,
        sil_komut=sil_komut,
    )
    dialog_ref["dlg"] = dialog
    if dialog.winfo_exists():
        parent.wait_window(dialog)
    return True


def _kredi_belge_ac(parent, belge_no: str, *, tur: str = "") -> bool:
    """KRK/KTO/KTI → kaynak id ile önizleme; Sil = iptal (bağlı etkilerle)."""
    from database.banka_kredi_service import BankaKrediService

    kaynak = BankaKrediService.odeme_kaynak_cozumle(belge_no)
    if not kaynak:
        return False

    def _sil_kredi():
        if not messagebox.askyesno(
            "Kullandırım iptal",
            f"Kaynak: {kaynak.get('belge_no')} (id={kaynak.get('kaynak_id')})\n"
            f"Kredi: {kaynak.get('kredi_adi') or '—'}\n"
            "Mevduat ve krediler bakiyeleri birlikte geri alınacak.\n"
            "Aktif ödeme varsa önce ödemeler iptal edilmelidir.\n\nDevam?",
            parent=parent,
        ):
            return
        neden = "Kullanıcı — banka hareketinden kullandırım iptal"
        try:
            BankaKrediService.kredi_kullandirim_iptal(
                kredi_id=int(kaynak["kaynak_id"]), neden=neden
            )
        except Exception as exc:
            messagebox.showerror("İptal", str(exc), parent=parent)
            return
        messagebox.showinfo("İptal", "Kredi kullandırım iptal edildi.", parent=parent)
        dialog.destroy()

    def _sil_odeme():
        bagli = []
        try:
            from database.database import get_session
            from database.models.finans import GiderFisi
            from sqlalchemy import select

            with get_session() as s:
                for f in s.scalars(
                    select(GiderFisi).where(
                        GiderFisi.bagli_belge_no == kaynak.get("belge_no"),
                        GiderFisi.durum != "IPTAL",
                    )
                ).all():
                    bagli.append(f"{f.belge_no} ({f.gider_turu or 'gider'}) {_para(f.tutar)}")
        except Exception:
            pass
        bagli_yazi = "\n".join(f"· {x}" for x in bagli) if bagli else "· (bağlı aktif gider fişi yok)"
        if not messagebox.askyesno(
            "Ödeme iptal",
            f"Kaynak ödeme: {kaynak.get('belge_no')} (id={kaynak.get('kaynak_id')})\n"
            f"Tutar: {_para(kaynak.get('toplam'))}\n"
            f"Etkilenecek gider fişleri:\n{bagli_yazi}\n\n"
            "Banka çıkışı ters kayıtla geri alınır; anapara ve taksit durumu yenilenir.\n\nDevam?",
            parent=parent,
        ):
            return
        from database.kredi_erisim_service import kayit_baglami
        from kredi_erisim_ui import kayit_sonrasi

        try:
            with kayit_baglami(baglam_kutu[0]):
                BankaKrediService.odeme_iptal(
                    odeme_id=int(kaynak["kaynak_id"]),
                    neden="Kullanıcı — banka hareketinden ödeme iptal",
                )
        except Exception as exc:
            messagebox.showerror("İptal", str(exc), parent=parent)
            return
        messagebox.showinfo("İptal", "Kredi ödemesi iptal edildi.", parent=parent)
        kayit_sonrasi(dialog, baglam, mesaj="Kredi ödemesi iptal edildi.")

    if kaynak.get("kaynak_turu") == "BANKA_KREDI":
        det = BankaKrediService.kredi_detay(int(kaynak["kaynak_id"])) or {}
        alanlar = [
            ("Kaynak türü", "BANKA_KREDI"),
            ("Kayıt id", str(kaynak["kaynak_id"])),
            ("Belge no", det.get("belge_no") or belge_no),
            ("Kredi adı", det.get("kredi_adi") or "—"),
            ("Durum", det.get("durum") or "—"),
            ("Ana para", _para(det.get("ana_para"))),
            ("Kalan anapara", _para(det.get("kalan_anapara"))),
            ("Kullandırım", _tarih(det.get("kullandirim_tarihi"))),
            ("Banka", det.get("banka_adi") or "—"),
        ]
        sil = _sil_kredi if (det.get("durum") or "").upper() != "IPTAL" else None
        dialog = BelgeOnizlemeDialog(
            parent,
            "Kredi Kullandırım",
            alanlar,
            sil_komut=sil,
            dipnot="Sil = kullandırım iptal (iki hesap etkisi birlikte). Düzenleme: Krediler ekranı.",
        )
        from kredi_erisim_ui import belge_cubugu, kaynak_kapsam

        belge_cubugu(dialog, kaynak_kapsam(kredi_idler=[int(kaynak["kaynak_id"])], baslik="Kredinin taksitleri"),
                     once=dialog._alt_serit)
    else:
        odeme_id = int(kaynak["kaynak_id"])
        from database.database import get_session
        from database.models.finans import BankaKrediOdeme

        with get_session() as s:
            od = s.get(BankaKrediOdeme, odeme_id)
            od_tur = od.odeme_turu if od else None
            od_tarih = od.odeme_tarihi if od else None
            od_acik = (od.aciklama or "—") if od else "—"
            kredi_id = int(od.kredi_id) if od else int(kaynak.get("kredi_id") or 0)
        kredi = BankaKrediService.kredi_detay(kredi_id) if kredi_id else None
        alanlar = [
            ("Kaynak türü", "BANKA_KREDI_ODEME"),
            ("Kayıt id", str(odeme_id)),
            ("Ödeme belge", kaynak.get("belge_no") or belge_no),
            ("İptal belge", kaynak.get("iptal_belge_no") or "—"),
            ("Tür", kaynak.get("odeme_turu") or od_tur or "—"),
            ("Durum", kaynak.get("durum") or "—"),
            ("Toplam", _para(kaynak.get("toplam"))),
            ("Kredi", (kredi or {}).get("kredi_adi") or "—"),
            ("Kredi belge", (kredi or {}).get("belge_no") or "—"),
            ("Ödeme tarihi", _tarih(od_tarih)),
            ("Açıklama", od_acik),
        ]

        from database import kredi_erisim_service as KE
        from kredi_erisim_ui import belge_cubugu, islem_calistir

        try:
            baglam = KE.baglam_al(odeme_id=odeme_id)
        except (ValueError, PermissionError) as hata:
            messagebox.showerror("Kredi Ödemesi", str(hata), parent=parent)
            return True
        baglam_kutu = [baglam]
        k = {"kredi_id": baglam.kredi_id, "taksit_id": baglam.taksit_id, "odeme_id": odeme_id}

        def _duzenle_odeme():
            islem_calistir(dialog, "odemeler", dict(k), firma=baglam.firma)

        def _yenile():
            baglam_kutu[0] = KE.baglam_yenile(baglam)
            o = KE.odeme_detay(odeme_id)
            yeni = dict(dialog.alanlar)
            yeni["Durum"] = o["durum"]
            yeni["Toplam"] = _para(o["pay"])
            yeni["Açıklama"] = o["aciklama"] or "—"
            dialog.alanlari_yenile(list(yeni.items()))

        sil = _sil_odeme if (kaynak.get("durum") or "").upper() != "IPTAL" else None
        dialog = BelgeOnizlemeDialog(
            parent,
            "Kredi Ödemesi",
            alanlar,
            duzenle_komut=_duzenle_odeme,
            sil_komut=sil,
            dipnot="Düzenle = bu ödeme; Sil = ödeme iptal (anapara + faiz/masraf birlikte).",
        )
        belge_cubugu(dialog, k, once=dialog._alt_serit, yenile=_yenile)
    if dialog.winfo_exists():
        parent.wait_window(dialog)
    return True


def _kk_ekstre_odeme_ac(parent, belge_no: str) -> bool:
    """KKE- ekstre ödemesini kaynak id ile aç / iptal onayı ver."""
    from database.database import get_session
    from database.models.finans import KrediKartiEkstreOdeme
    from sqlalchemy import select

    with get_session() as s:
        kayit = s.scalar(
            select(KrediKartiEkstreOdeme).where(KrediKartiEkstreOdeme.belge_no == belge_no)
        )
        if not kayit:
            return False
        det = {
            "id": int(kayit.id),
            "belge_no": kayit.belge_no,
            "tarih": kayit.tarih,
            "tutar": kayit.tutar,
            "aciklama": kayit.aciklama,
            "durum": getattr(kayit, "durum", None) or "AKTIF",
            "kredi_karti_id": getattr(kayit, "kredi_karti_id", None),
            "finans_hesap_id": getattr(kayit, "finans_hesap_id", None),
        }

    def _sil():
        from tkinter import simpledialog

        neden = simpledialog.askstring(
            "Kalıcı Sil",
            f"Kaynak: {det['belge_no']} (id={det['id']})\n"
            f"Tutar: {_para(det['tutar'])}\n\n"
            "Bu ödeme ve ona ait banka/kart mali hareketleri kalıcı silinecek.\n"
            "İptal belgesi veya ters hareket oluşturulmaz.\n\nSilme nedeni:",
            parent=parent,
        )
        if neden is None:
            return
        if not (neden or "").strip():
            messagebox.showerror("Kalıcı Sil", "Silme nedeni yazın.", parent=parent)
            return
        if not messagebox.askyesno(
            "Kalıcı Sil",
            f"{det['belge_no']} kalıcı silinsin mi?\nTers hareket üretilmez.",
            parent=parent,
        ):
            return
        try:
            from database.kredi_karti_ekstre_service import KrediKartiEkstreService

            KrediKartiEkstreService.odeme_kalici_sil(det["belge_no"], neden.strip())
        except Exception as exc:
            messagebox.showerror("Kalıcı Sil", str(exc), parent=parent)
            return
        messagebox.showinfo("Kalıcı Sil", "Kalıcı silindi.", parent=parent)
        dialog.destroy()

    alanlar = [
        ("Kaynak türü", "KK_EKSTRE_ODEME"),
        ("Kayıt id", str(det["id"])),
        ("Belge no", det["belge_no"]),
        ("Tarih", _tarih(det["tarih"])),
        ("Tutar", _para(det["tutar"])),
        ("Durum", det["durum"]),
        ("Açıklama", det.get("aciklama") or "—"),
    ]
    # IPTAL işaretli eski kayıt da kalıcı silinebilir (asıl+ters birlikte kalkar)
    dialog = BelgeOnizlemeDialog(
        parent,
        "KK Ekstre Ödemesi",
        alanlar,
        sil_komut=_sil,
        sil_etiket="Kalıcı Sil",
    )
    if dialog.winfo_exists():
        parent.wait_window(dialog)
    return True


def _acilis_belge_ac(parent, belge_no: str, *, tur: str = "") -> bool:
    """Açılış bakiyesi satırı → ilgili finans hesabı düzenleme diyaloğu."""
    from database.database import get_session
    from database.finans_service import FinansService
    from database.models.finans import FinansHareketi, FinansHesabi
    from sqlalchemy import select

    hesap = None
    with get_session() as s:
        har = s.scalar(
            select(FinansHareketi).where(FinansHareketi.belge_no == belge_no).limit(1)
        )
        if har is not None:
            hesap = s.get(FinansHesabi, int(har.hesap_id))
        if hesap is None and belge_no.isdigit():
            hesap = s.get(FinansHesabi, int(belge_no))
    if hesap is None:
        # Belge no yoksa / yalnızca tür AÇILIŞ: seçim yok → False
        return False
    from finans_ui import AltHesapDuzenleDialog, HesapDialog

    if getattr(hesap, "banka_karti_id", None) and getattr(hesap, "alt_hesap_turu", None):
        dialog = AltHesapDuzenleDialog(parent, int(hesap.id))
    else:
        dialog = HesapDialog(parent, hesap_turu=hesap.hesap_turu or "KASA", hesap=hesap)
    if dialog.winfo_exists():
        parent.wait_window(dialog)
    return True


def _kk_odeme_formu_ac(parent, belge_no: str) -> bool:
    """KrediKartiOdeme kaydını ortak formda açar (KKO / EVB-KKD / OMK-…-K1 / taksit -Tn).

    True = kaynak bulundu ve form açıldı.
    False = bu belge KK ödeme tablosunda yok; başka çözücüye devam edilmeli.
    """
    import logging

    from database.finans_service import FinansService
    from finans_ui import KrediKartiOdemeDialog

    bn = (belge_no or "").strip()
    if not bn:
        return False
    try:
        ana = FinansService.kk_odeme_belge_coz(bn)
    except ValueError:
        return False
    dialog = KrediKartiOdemeDialog(parent, odeme_belge_no=ana)
    if not getattr(dialog, "winfo_exists", lambda: False)():
        # Yükleme başarısız → destroy edilmiş; kaynak bulundu ama form açılamadı
        logging.getLogger("cin_muhasebe.belge").warning(
            "KK ödeme formu açılamadı: giriş=%s ana=%s", bn, ana
        )
        messagebox.showerror(
            "Belge açılamadı",
            (
                f"Kaynak belge: {bn}\n"
                f"Çözülen ödeme: {ana}\n"
                f"Tür: kredi kartı ödemesi / taksit planı\n\n"
                "Kayıt bulundu ancak form yüklenemedi. "
                "Durum AÇIK değilse veya kart bağlantısı eksikse düzenleme engellenmiş olabilir."
            ),
            parent=parent,
        )
        return True  # yönlendirme bu belgeye aitti; başka çözücüye düşme
    try:
        dialog.lift()
        dialog.focus_force()
    except Exception:
        pass
    parent.wait_window(dialog)
    return True


def _makbuz_kart_satiri_mi(belge_no: str) -> bool:
    """OMK-/TMK-…-K1 gibi makbuz satırından üretilmiş kart ödeme belge no'su."""
    import re

    return bool(re.match(r"^(OMK|TMK)-.+-K\d+$", (belge_no or "").strip(), re.I))


def _kk_hareket_turu_mu(tur: str) -> bool:
    """Hareket türü kredi kartı ödeme / taksit / plan satırı mı?"""
    u = (tur or "").strip().upper()
    if not u:
        return False
    if u in (
        "KK TAKSİT",
        "KK TAKSIT",
        "KK TAKSİT DETAY",
        "KK TAKSIT DETAY",
        "KK ÖDEME",
        "KK ODEME",
        "KK ÖDEME İPTAL",
        "KK ODEME IPTAL",
        "PLANLI TAKSİT",
        "PLANLI TAKSIT",
        "KK PLAN",
        "EVO DEVİR",
        "EVO DEVIR",
    ):
        return True
    if "KK TAKS" in u or "KK ÖDEME" in u or "KK ODEME" in u:
        return True
    if "PLANLI TAKS" in u:
        return True
    return False


def finans_belge_ac(parent, tur: str, belge_no: str) -> bool:
    """
    Finans / kasa / banka / cari fişlerini açar.
    True = işlendi (açıldı). False = bu belge türü burada karşılanmıyor.
    """
    belge_no = (belge_no or "").strip()
    tur = (tur or "").strip()
    if not belge_no:
        return False

    tur_u = (tur or "").upper()
    if "BANKA BORÇ DEKONTU" in tur_u or "BANKA ALACAK DEKONTU" in tur_u:
        from banka_dekont_ui import banka_dekont_belge_ac

        return banka_dekont_belge_ac(parent, belge_no)

    if belge_no.startswith("KKC-") or tur == "KK Çekimi":
        from app import KkCekimiDialog

        dialog = KkCekimiDialog(parent, belge_no=belge_no)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    if belge_no.startswith("VRM-") or (tur or "").casefold() in ("cari virman", "virman"):
        from app import CariVirmanDialog

        dialog = CariVirmanDialog(parent, belge_no=belge_no)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    if belge_no.startswith("AHV-"):
        from finans_ui import HavaleFisDialog

        dialog = HavaleFisDialog(parent, tur="ahv", belge_no=belge_no)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    if belge_no.startswith("GHV-"):
        from finans_ui import HavaleFisDialog

        dialog = HavaleFisDialog(parent, tur="ghv", belge_no=belge_no)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    # POS tahsilat: prefix, hareket türü veya PosValorKaydi eşleşmesi (RAY-/TMK- dahil)
    tur_u_pos = (tur or "").strip().upper()
    if (
        belge_no.startswith("POS-")
        or tur_u_pos in ("POS TAHSİLAT", "POS TAHSILAT", "POS KOMİSYON", "POS KOMISYON")
        or "POS TAHSİL" in tur_u_pos
        or "POS TAHSIL" in tur_u_pos
    ):
        if pos_fisi_ac(parent, belge_no=belge_no):
            return True
        if belge_no.startswith("POS-"):
            messagebox.showinfo("Belge", f"{belge_no} POS tahsilatı bulunamadı.", parent=parent)
            return True

    if belge_no.startswith("PVA-") or (tur or "").upper().startswith("POS VALÖR"):
        from finans_ui import PosAktarimBelgeDialog

        dialog = PosAktarimBelgeDialog(parent, belge_no)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    # Cari Tahsilat/Ödeme önizlemesi cari_islem_onizle içinde; POS varsa Düzenle → pos_fisi_ac

    # Kart ödeme / Evo devir taksit planı (KKO, EVB-KKD, OMK-…-K1, KK ÖDEME / TAKSİT)
    kk_aday = (
        belge_no.startswith("KKO-")
        or belge_no.startswith("EVB-KKD-")
        or _makbuz_kart_satiri_mi(belge_no)
        or _kk_hareket_turu_mu(tur)
    )
    if kk_aday:
        if _kk_odeme_formu_ac(parent, belge_no):
            return True
        if (
            belge_no.startswith(("KKO-", "EVB-KKD-"))
            or _makbuz_kart_satiri_mi(belge_no)
            or _kk_hareket_turu_mu(tur)
        ):
            import logging

            logging.getLogger("cin_muhasebe.belge").warning(
                "KK ödeme çözülemedi: belge=%s tur=%s", belge_no, tur
            )
            from database.fatura_kart_odeme_service import yetim_odeme_kaldir, yetim_odeme_ozeti

            try:
                ozet = yetim_odeme_ozeti(belge_no)
            except ValueError:
                messagebox.showerror(
                    "Belge açılamadı",
                    (
                        f"Kaynak belge: {belge_no}\n"
                        f"Hareket türü: {tur or '—'}\n"
                        f"Beklenen: kredi_karti_odemeleri / taksit planı\n\n"
                        "Bağlı ödeme kaydı bulunamadı. Sahte evrak üretilmedi."
                    ),
                    parent=parent,
                )
                return True
            metin = (
                f"Kaynak belge: {belge_no}\n"
                f"Hareket türü: {tur or '—'}\n"
                f"Kart ödeme ana kaydı yok; cari satır {', '.join(str(i) for i in ozet['cari_islem_ids'])}\n"
                f"Tutar: {ozet['tutar']} · Hesap: {ozet['hesap'] or '—'}\n"
                f"Kart borcu etkisi: {ozet['kart_borcu']}\n"
                f"Tahsisler: {', '.join(k['hedef_belge_no'] + ' ' + k['tutar'] for k in ozet['kapatmalar']) or 'yok'}\n\n"
                "Bu yetim kayıt kaldırılsın mı? Banka çekimi iptal edilmez."
            )
            if messagebox.askyesno("Yetim ödeme", metin, parent=parent):
                yetim_odeme_kaldir(belge_no, "Kullanıcı yetim ödeme kaydını kaldırdı")
                messagebox.showinfo("Kaldırıldı", f"{belge_no} yetim etkisi geri alındı.", parent=parent)
            return True

    # Nakit avans: NAV = ana evrak, NAT = karta işlenen taksit hareketi → aynı kaynak form
    if belge_no.startswith(("NAV-", "NAT-")) or (tur or "").upper().startswith("KK NAKİT AVANS"):
        from database.nakit_avans_service import NakitAvansService
        from nakit_avans_ui import NakitAvansDialog

        av = NakitAvansService.belgeden_getir(belge_no)
        if not av:
            messagebox.showinfo("Belge", f"{belge_no} nakit avans kaydı bulunamadı.", parent=parent)
            return True
        dialog = NakitAvansDialog(
            parent,
            int(av["kredi_karti_id"]),
            kart_adi=av.get("kart_adi") or "",
            avans_id=int(av["id"]),
        )
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    # Kredi kartı ekstre ödemesi
    if belge_no.startswith("KKE-") or (tur or "").upper().startswith("KK EKSTRE"):
        if _kk_ekstre_odeme_ac(parent, belge_no):
            return True
        messagebox.showinfo("Belge", f"{belge_no} ekstre ödemesi bulunamadı.", parent=parent)
        return True

    # Kredi kullandırım / taksit ödeme / ödeme iptal — kaynak id ile
    if (
        belge_no.startswith(("KRK-", "KTO-", "KTI-"))
        or (tur or "").upper().startswith("KREDİ KULLANDIRIM")
        or (tur or "").upper().startswith("KREDI KULLANDIRIM")
        or (tur or "").upper().startswith("KREDİ TAKSİT")
        or (tur or "").upper().startswith("KREDI TAKSIT")
        or (tur or "").upper().startswith("KREDİ ANAPARA")
        or (tur or "").upper().startswith("KREDI ANAPARA")
        or (tur or "").upper().startswith("KREDİ ÖDEME İPTAL")
        or (tur or "").upper().startswith("KREDI ODEME IPTAL")
    ):
        if _kredi_belge_ac(parent, belge_no, tur=tur):
            return True
        messagebox.showinfo("Belge", f"{belge_no} kredi kaydı bulunamadı.", parent=parent)
        return True

    # Açılış / hesap açılış bakiyesi — hesap kartını aç
    tur_u0 = (tur or "").strip().upper()
    if tur_u0 in ("AÇILIŞ", "ACILIS", "AÇILIŞ BAKİYESİ", "ACILIS BAKİYESİ", "ACILIS BAKİYESI") or (
        belge_no.upper().startswith("AÇILIŞ") or belge_no.upper().startswith("ACILIS")
    ):
        if _acilis_belge_ac(parent, belge_no, tur=tur):
            return True
        messagebox.showinfo(
            "Belge",
            "Açılış bakiyesi hesap kartından düzenlenir; ayrı fiş bulunamadı.",
            parent=parent,
        )
        return True

    if belge_no.startswith("KBY-"):
        from finans_ui import KasadanBankayaYatirDialog

        dialog = KasadanBankayaYatirDialog(parent, belge_no=belge_no)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    if belge_no.startswith("BNC-"):
        from finans_ui import BankadanCekilenDialog

        dialog = BankadanCekilenDialog(parent, belge_no=belge_no)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    if belge_no.startswith("BVR-"):
        from finans_ui import BankalarArasiVirmanDialog

        dialog = BankalarArasiVirmanDialog(parent, belge_no=belge_no)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    if belge_no.startswith("KVR-") or tur.upper() in (
        "KASA VİRMAN GİRİŞ",
        "KASA VİRMAN ÇIKIŞ",
        "KASA VİRMAN",
    ):
        from finans_ui import KasalarArasiVirmanDialog

        dialog = KasalarArasiVirmanDialog(parent, belge_no=belge_no)
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    if belge_no.startswith("CVR-"):
        if cari_virman_onizle(parent, belge_no):
            return True
        messagebox.showinfo("Belge", f"{belge_no} cari virman makbuzu bulunamadı.", parent=parent)
        return True

    if belge_no.startswith(("TMK-", "OMK-")) or tur.upper() in (
        "TAHSİLAT MAKBUZU",
        "ÖDEME MAKBUZU",
        "TAHSILAT MAKBUZU",
        "ODEME MAKBUZU",
    ):
        # Makbuz satırından üretilmiş kart ödemesi (…-K1) → kart formu; aksi halde makbuz.
        if _makbuz_kart_satiri_mi(belge_no) and _kk_odeme_formu_ac(parent, belge_no):
            return True
        # Çift tık / Belgeyi Aç → gerçek makbuz kaydı (düzenleme); çıktı ayrı menüde.
        # EVB-BNC / THS eski tahsilatlar aşağıda cari_islem yoluna düşer.
        if kasa_makbuz_duzenle(parent, belge_no):
            return True
        # Ana makbuz no (OMK-2026-0107) — satır eki -K1 düşülerek
        import re

        ana_m = re.sub(r"-K\d+$", "", belge_no, flags=re.I)
        if ana_m != belge_no and kasa_makbuz_duzenle(parent, ana_m):
            return True
        if _kk_odeme_formu_ac(parent, belge_no):
            return True
        messagebox.showinfo(
            "Belge",
            f"{belge_no} makbuzu bulunamadı.",
            parent=parent,
        )
        return True

    if belge_no.startswith("GLF-") or tur.upper() in ("GELİR FİŞİ", "GELIR FISI"):
        from database.gelir_fisi_service import GelirFisiService
        from gelir_fisi_ui import gelir_fisi_onizle

        try:
            birebir = GelirFisiService.birebir_id(belge_no)
        except ValueError as hata:
            messagebox.showerror("Belge açılamadı", str(hata), parent=parent)
            return True
        if birebir and gelir_fisi_onizle(parent, belge_no, fis_id=birebir):
            return True
        messagebox.showinfo("Belge", f"{belge_no} gelir fişi bulunamadı.", parent=parent)
        return True

    if belge_no.startswith("GDF-") or tur.upper() in ("GİDER FİŞİ", "GIDER FISI"):
        # Birebir gider fişi. Numara benzerliği (…-FZ) başka evrak açmaz.
        from database.evrak_kimlik import gider_fisi_birebir
        from database.kredi_gider_fisi_service import KrediGiderFisiService

        birebir_id = gider_fisi_birebir(belge_no)
        if birebir_id:
            from database.finans_service import FinansService

            fis = FinansService.gider_fisi_getir(birebir_id)
            if fis and KrediGiderFisiService._finansman_fisi_mi(fis):
                from kredi_gider_fisi_ui import kredi_gider_fisini_ac

                if kredi_gider_fisini_ac(parent, fis_id=int(fis.id)):
                    return True
            if gider_fisi_onizle(parent, belge_no, fis_id=birebir_id):
                return True
        else:
            try:
                from kredi_gider_fisi_ui import kredi_gider_fisini_ac

                if kredi_gider_fisini_ac(parent, gider_belge_no=belge_no):
                    return True
            except Exception:
                pass
            if gider_fisi_onizle(parent, belge_no):
                return True
        messagebox.showinfo(
            "Belge",
            f"{belge_no} gider fişi bulunamadı.",
            parent=parent,
        )
        return True

    if (
        belge_no.startswith(("THS-", "ODM-", "EVB-BNC-", "EVB-THS-", "EVB-ODM-"))
        or tur in (
            "Tahsilat",
            "Ödeme",
            "CARİ TAHSİLAT",
            "CARİ ÖDEME",
            "Avans kullanımı",
        )
    ):
        if cari_islem_onizle(parent, belge_no, tur=tur if tur != "Avans kullanımı" else "Ödeme"):
            return True
        messagebox.showinfo(
            "Belge",
            f"{belge_no} ({tur}) için kayıt bulunamadı.",
            parent=parent,
        )
        return True

    # Prefix tanımsız EVB / eski belgeler: hareket türü veya fiş içeriğiyle aç
    tur_u = (tur or "").strip().upper()
    dialog = None
    if tur_u in ("KASADAN BANKAYA YATAN", "KASADAN BANKAYA (KASA)"):
        from finans_ui import KasadanBankayaYatirDialog

        dialog = KasadanBankayaYatirDialog(parent, belge_no=belge_no)
    elif tur_u in ("BANKADAN NAKİT ÇEKİLEN", "BANKADAN NAKİT (KASA)"):
        from finans_ui import BankadanCekilenDialog

        dialog = BankadanCekilenDialog(parent, belge_no=belge_no)
    elif "BANKA VİRMAN" in tur_u:
        from finans_ui import BankalarArasiVirmanDialog

        dialog = BankalarArasiVirmanDialog(parent, belge_no=belge_no)
    elif tur_u == "ALINAN HAVALE":
        from finans_ui import HavaleFisDialog

        dialog = HavaleFisDialog(parent, tur="ahv", belge_no=belge_no)
    elif tur_u == "GÖNDERİLEN HAVALE":
        from finans_ui import HavaleFisDialog

        dialog = HavaleFisDialog(parent, tur="ghv", belge_no=belge_no)
    else:
        try:
            from database.finans_service import FinansService

            fis = FinansService.banka_islem_fis_getir(belge_no)
        except ValueError:
            fis = None
        if fis:
            kod = fis.get("tur")
            if kod == "kby":
                from finans_ui import KasadanBankayaYatirDialog

                dialog = KasadanBankayaYatirDialog(parent, belge_no=belge_no)
            elif kod == "bnc":
                from finans_ui import BankadanCekilenDialog

                dialog = BankadanCekilenDialog(parent, belge_no=belge_no)
            elif kod == "bvr":
                from finans_ui import BankalarArasiVirmanDialog

                dialog = BankalarArasiVirmanDialog(parent, belge_no=belge_no)
            elif kod == "kvr":
                from finans_ui import KasalarArasiVirmanDialog

                dialog = KasalarArasiVirmanDialog(parent, belge_no=belge_no)
            elif kod in ("ahv", "ghv"):
                from finans_ui import HavaleFisDialog

                dialog = HavaleFisDialog(parent, tur=kod, belge_no=belge_no)
    if dialog is not None:
        if dialog.winfo_exists():
            parent.wait_window(dialog)
        return True

    # EvoBulut banka hareketi (EVB-BN-*): native fiş yoksa önizleme + kalıcı sil
    if belge_no.upper().startswith("EVB-BN-") and not belge_no.upper().startswith("EVB-BNC-"):
        if evo_banka_hareket_onizle(parent, belge_no, tur=tur):
            return True

    # Son çare: belge no kredi_karti_odemeleri'nde ise ortak kart formu (prefix bağımsız)
    if _kk_odeme_formu_ac(parent, belge_no):
        return True

    # Prefix bağımsız: BANKA GİRİŞ/ÇIKIŞ EVB satırları (belge no değişmiş olsa da)
    tur_banka = (tur or "").strip().upper()
    if tur_banka in ("BANKA GİRİŞ", "BANKA GIRIS", "BANKA ÇIKIŞ", "BANKA CIKIS", "BANKA GİRİŞİ", "BANKA ÇIKIŞI"):
        if evo_banka_hareket_onizle(parent, belge_no, tur=tur):
            return True

    return False


def evo_banka_hareket_onizle(parent, belge_no: str, tur: str = "", *, hareket_id: int | None = None) -> bool:
    """Aktarım banka hareketi önizleme; native AHV/BVR formu yoksa da açılır / silinir."""
    from database.evo_banka_hareket_service import (
        evo_banka_hareket_onizleme,
        evo_banka_hareket_sil,
    )

    oniz = evo_banka_hareket_onizleme(hareket_id=hareket_id, belge_no=belge_no)
    if not oniz.get("bulundu"):
        return False
    har = oniz["hareket"]
    bagli_metin = "—"
    if oniz.get("bagli"):
        bagli_metin = "; ".join(
            f"{b.get('tur')} {b.get('belge_no') or b.get('id')}" for b in oniz["bagli"]
        )
    alanlar = [
        ("Belge no", har.get("belge_no") or "—"),
        ("Tür", har.get("hareket_turu") or tur or "—"),
        ("Tarih", _tarih(har.get("tarih"))),
        ("Banka", har.get("banka_adi") or "—"),
        ("Hesap", har.get("hesap_adi") or "—"),
        ("Alt hesap", har.get("alt_hesap_turu") or "—"),
        ("Tutar", _para(har.get("tutar"))),
        ("Açıklama", har.get("aciklama") or "—"),
        ("Bağlı kayıtlar", bagli_metin),
        ("Hareket id", str(har.get("id") or "—")),
    ]
    dialog_ref: dict = {"dlg": None}

    def sil_komut():
        dlg = dialog_ref["dlg"]
        if dlg is None or not dlg.winfo_exists():
            return
        from kredi_erisim_ui import hareket_kaynagi, kredi_silme_yonlendir

        if kredi_silme_yonlendir(dlg, hareket_kaynagi(har.get("id"))):
            return
        n = _kalici_sil_uyari_penceresi(
            dlg,
            baslik="Evrakı Sil",
            metin=(
                f"Banka: {har.get('banka_adi') or '—'}\n"
                f"Hesap: {har.get('hesap_adi') or '—'}\n"
                f"Belge: {har.get('belge_no') or '—'}\n"
                f"Tarih: {_tarih(har.get('tarih'))}\n"
                f"Tür: {har.get('hareket_turu') or '—'}\n"
                f"Tutar: {_para(har.get('tutar'))}\n"
                f"Bağlı: {bagli_metin}\n\n"
                "Bu banka hareketi kalıcı silinsin mi?\n"
                "Eş cari EVB-BNC (varsa) ve açık kalem bağlantıları kaldırılır;\n"
                "yeniden aktarım engellenir. İptal/ters hareket üretilmez."
            ),
            onay_etiket="Evrakı Sil",
        )
        if not n:
            return
        try:
            evo_banka_hareket_sil(
                hareket_id=int(har["id"]),
                neden=n,
                virman_karsiyi_de_sil=False,
            )
        except (ValueError, PermissionError) as hata:
            messagebox.showerror("Silinemedi", str(hata), parent=dlg)
            return
        messagebox.showinfo("Silindi", f"Belge silindi: {har.get('belge_no')}", parent=dlg)
        dlg.destroy()

    from database.access import yetki_var

    dlg = BelgeOnizlemeDialog(
        parent,
        baslik=har.get("hareket_turu") or "Banka Hareketi",
        alanlar=alanlar,
        dipnot="EvoBulut aktarım kaydı — native fiş formu yok; önizleme ve kalıcı silme.",
        sil_komut=sil_komut if yetki_var("finans_duzenleme", "iptal") else None,
        sil_etiket="Evrakı Sil",
    )
    dialog_ref["dlg"] = dlg
    from kredi_erisim_ui import belge_cubugu, hareket_kaynagi

    belge_cubugu(dlg, hareket_kaynagi(har.get("id")), once=dlg._alt_serit)
    if dlg.winfo_exists():
        parent.wait_window(dlg)
    return True


def belge_id_ile_ac(parent, *, belge_id: int | None, belge_turu: str | None = None,
                    kaynak: str | None = None) -> bool:
    """Kayıt kimliğiyle satış/iade evrakını düzenleme ekranında aç (numaraya güvenmez)."""
    if not belge_id:
        return False
    tur = (belge_turu or "").strip().casefold()
    kay = (kaynak or "").strip().casefold()
    if tur in {"satis", "satış", "satis_faturasi", "satış faturası"} or kay in {
        "satış faturası",
        "satis faturasi",
    }:
        from app import CariDialog, SatisFaturasiDialog
        from database.satis_faturasi_service import SatisFaturasiService

        fatura = SatisFaturasiService.getir(int(belge_id))
        if not fatura:
            raise ValueError("Satış faturası bulunamadı.")
        if getattr(fatura, "is_deleted", False):
            raise ValueError("Silinmiş fatura açılamaz.")
        dialog = SatisFaturasiDialog(
            parent,
            fatura=fatura,
            cari_ac=lambda cari: CariDialog(parent, cari),
        )
        try:
            dialog.lift()
            dialog.focus_force()
        except tk.TclError:
            pass
        parent.wait_window(dialog)
        return True
    if tur in {"iade", "satis_iade", "satış iadesi", "satis iadesi"} or kay in {
        "satış iadesi",
        "satis iadesi",
    }:
        from app import SatisIadeFaturasiDialog
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        iade = SatisIadeFaturasiService.getir(int(belge_id))
        if not iade:
            raise ValueError("Satış iade faturası bulunamadı.")
        if getattr(iade, "is_deleted", False):
            raise ValueError("Silinmiş iade faturası açılamaz.")
        dialog = SatisIadeFaturasiDialog(parent, iade=iade)
        try:
            dialog.lift()
            dialog.focus_force()
        except tk.TclError:
            pass
        parent.wait_window(dialog)
        return True
    if tur in {"alis", "alış", "alis_faturasi", "alış faturası"} or kay in {
        "alış faturası",
        "alis faturasi",
    }:
        from alis_ui import AlisFaturasiDialog
        from app import CariDialog
        from database.alis_faturasi_service import AlisFaturasiService

        fatura = AlisFaturasiService.getir(int(belge_id))
        if not fatura:
            raise ValueError("Alış faturası bulunamadı.")
        dialog = AlisFaturasiDialog(
            parent, fatura=fatura, cari_ac=lambda c: CariDialog(parent, c, cari_turu="Tedarikçi"),
        )
        try:
            dialog.lift()
            dialog.focus_force()
        except tk.TclError:
            pass
        parent.wait_window(dialog)
        return True
    if tur in {"alis_iade", "alış iadesi", "alis iadesi"} or kay in {"alış iadesi", "alis iadesi"}:
        from alis_ui import AlisIadeFaturasiDialog
        from database.alis_iade_faturasi_service import AlisIadeFaturasiService

        iade = AlisIadeFaturasiService.getir(int(belge_id))
        if not iade:
            raise ValueError("Alış iade faturası bulunamadı.")
        dialog = AlisIadeFaturasiDialog(parent, iade=iade)
        try:
            dialog.lift()
            dialog.focus_force()
        except tk.TclError:
            pass
        parent.wait_window(dialog)
        return True
    return False


def hareket_belgeyi_ac(
    parent,
    tur: str,
    belge_no: str,
    *,
    kaynak: str | None = None,
    kayit_id: int | None = None,
    cari_id: int | None = None,
    yazdir: bool = False,
) -> bool:
    """Cari/kasa hareket satırından belge aç — finans + fatura/iade.

    ``kaynak`` + ``kayit_id`` varsa açılmadan önce o kaydın belge numarası
    doğrulanır. Uyuşmazlıkta başka evrak açılmaz.
    """
    belge_no = (belge_no or "").strip()
    tur = (tur or "").strip()
    if not belge_no:
        return False
    tur_u = tur.upper()
    if kayit_id and (kaynak or "") == "finans_hareketi" and (
        "BANKA BORÇ DEKONTU" in tur_u or "BANKA ALACAK DEKONTU" in tur_u
    ):
        from banka_dekont_ui import banka_dekont_belge_ac

        return banka_dekont_belge_ac(parent, belge_no, hareket_id=int(kayit_id))
    if kayit_id:
        from database.evrak_kimlik import (
            cari_islem_dogrula,
            finans_hareketi_dogrula,
            satis_hareketi_dogrula,
        )

        kaynak_ad = (kaynak or "").strip()
        if kaynak_ad == "cari_islem":
            cari_islem_dogrula(int(kayit_id), belge_no, tur)
        elif kaynak_ad == "satis_hareketi":
            satis_hareketi_dogrula(int(kayit_id), belge_no)
        elif kaynak_ad == "finans_hareketi":
            finans_hareketi_dogrula(int(kayit_id), belge_no)
            from kredi_erisim_ui import hareket_kaynagi, islem_calistir

            kredi_k = None if yazdir else hareket_kaynagi(int(kayit_id))
            if kredi_k:
                w = islem_calistir(parent, "ayrinti", kredi_k)
                if w is not None and w.winfo_exists():
                    parent.wait_window(w)
                return True
        if kaynak_ad in ("cari_islem", "satis_hareketi") and cari_id is not None:
            from database.evrak_kimlik import cari_hareket_sahibini_dogrula

            cari_hareket_sahibini_dogrula(kaynak_ad, int(kayit_id), belge_no, cari_id)

    # Aynı numarada birden fazla kaynak varsa önce seçtir (POS + satış faturası vb.)
    tur_cf = (tur or "").casefold()
    coklu_aday = tur_cf in {
        "satış",
        "satis",
        "tahsilat",
        "cari tahsilat",
    } or belge_no.startswith(("RAY-", "SRAY", "SF-", "POS-", "TMK-"))
    if coklu_aday:
        try:
            from database.finans_service import FinansService

            baglilar = FinansService.pos_bagli_evraklar(belge_no)
        except Exception:
            baglilar = []
        if len(baglilar) > 1:
            sec = _pos_evrak_secici(parent, baglilar)
            if sec is None:
                return True
            if sec.get("tur") == "pos_tahsilat":
                return pos_fisi_ac(
                    parent,
                    belge_no=sec.get("belge_no"),
                    pos_valor_id=sec.get("pos_valor_id"),
                )
            if sec.get("tur") == "makbuz":
                return bool(kasa_makbuz_duzenle(parent, sec.get("belge_no") or belge_no))
            if sec.get("tur") == "satis_faturasi" and sec.get("belge_id"):
                return belge_id_ile_ac(
                    parent, belge_id=int(sec["belge_id"]), belge_turu="satis"
                )
        elif (
            len(baglilar) == 1
            and baglilar[0].get("tur") == "pos_tahsilat"
            and tur_cf not in {"tahsilat", "cari tahsilat", "ödeme", "odeme", "cari ödeme"}
        ):
            # Satış satırı değilse ve tek kaynak POS ise doğrudan fiş formu
            if not tur_cf.startswith("sat"):
                return pos_fisi_ac(
                    parent,
                    belge_no=baglilar[0].get("belge_no"),
                    pos_valor_id=baglilar[0].get("pos_valor_id"),
                )

    from database.cari_dekont_service import acilis_satiri_acilir

    if acilis_satiri_acilir(tur, belge_no, kaynak):
        from cari_acilis_ui import acilis_evragi_ac
        from database.database import get_session
        from database.models.cari import CariIslem
        from sqlalchemy import func, select

        hedef_id = int(kayit_id) if kayit_id and (kaynak or "") == "cari_islem" else None
        if hedef_id is None:
            with get_session() as session:
                aday = list(
                    session.scalars(
                        select(CariIslem.id).where(func.upper(CariIslem.belge_no) == belge_no.upper())
                    ).all()
                )
            if len(aday) != 1:
                messagebox.showerror(
                    "Açılış evrakı",
                    f"{belge_no} için tek kayıt bulunamadı. Satır kimliği olmadan başka evrak açılmadı.",
                    parent=parent,
                )
                return True
            hedef_id = int(aday[0])
        return acilis_evragi_ac(parent, hedef_id)

    from database.cari_dekont_service import CariDekontService, dekont_mi

    dekont_hedef = None
    if kayit_id and (kaynak or "") == "cari_islem":
        try:
            kayit = CariDekontService.dekont_getir(int(kayit_id))
            dekont_hedef = int(kayit["id"])
        except ValueError:
            if dekont_mi(tur):
                messagebox.showerror(
                    "Dekont",
                    f"{belge_no} seçilen cari hareket dekontu değil. Başka evrak açılmadı.",
                    parent=parent,
                )
                return True
    elif dekont_mi(tur):
        try:
            dekont_hedef = CariDekontService.dekont_id_bul(
                belge_no=belge_no, cari_id=cari_id, islem_turu=tur
            )
        except ValueError as exc:
            messagebox.showerror("Dekont", str(exc), parent=parent)
            return True
    if dekont_hedef is not None:
        from cari_dekont_ui import dekont_evragi_ac

        return dekont_evragi_ac(parent, dekont_hedef, duzenle=False)

    if (
        kayit_id
        and (kaynak or "") == "cari_islem"
        and not belge_no.startswith(("TMK-", "OMK-", "VRM-", "KKC-", "CVR-", "POS-"))
        and tur in ("Tahsilat", "Ödeme", "CARİ TAHSİLAT", "CARİ ÖDEME")
    ):
        from database.database import get_session
        from database.models.cari import CariIslem
        from sqlalchemy import select

        with get_session() as session:
            secilen = session.get(CariIslem, int(kayit_id))
            if secilen is None:
                raise ValueError(
                    f"Cari hareket kaydı {kayit_id} bulunamadı. Başka evrak açılmadı."
                )
            ayni = list(session.scalars(
                select(CariIslem.id).where(CariIslem.belge_no == belge_no)
            ).all())
        if len(ayni) > 1:
            return cari_islem_onizle(parent, belge_no, tur=tur, islem_id=int(kayit_id))

    if finans_belge_ac(parent, tur, belge_no):
        return True

    from database.database import get_session
    from sqlalchemy import select

    def _id_bul(model, alan_adi, deger):
        with get_session() as session:
            kayit = session.scalar(select(model).where(getattr(model, alan_adi) == deger))
            return kayit.id if kayit else None

    if (
        belge_no.startswith("IAD-")
        or belge_no.upper().startswith("EVB-SI-")
        or tur in ("Satış İadesi", "Satış İade Faturası")
    ):
        from app import SatisIadeFaturasiDialog
        from database.models.satis_iade_faturasi import SatisIadeFaturasi
        from database.satis_iade_faturasi_service import SatisIadeFaturasiService

        iade_id = _id_bul(SatisIadeFaturasi, "iade_no", belge_no)
        if not iade_id:
            return False
        iade = SatisIadeFaturasiService.getir(iade_id)
        if not iade:
            raise ValueError("Satış iade faturası bulunamadı.")
        dialog = SatisIadeFaturasiDialog(parent, iade=iade)
        parent.wait_window(dialog)
        return True

    if belge_no.startswith("AIAD-") or tur == "Alış İadesi":
        from alis_ui import AlisIadeFaturasiDialog
        from database.alis_iade_faturasi_service import AlisIadeFaturasiService
        from database.models.alis_iade_faturasi import AlisIadeFaturasi

        iade_id = _id_bul(AlisIadeFaturasi, "iade_no", belge_no)
        if not iade_id:
            return False
        iade = AlisIadeFaturasiService.getir(iade_id)
        if not iade:
            raise ValueError("Alış iade faturası bulunamadı.")
        dialog = AlisIadeFaturasiDialog(parent, iade=iade)
        parent.wait_window(dialog)
        return True

    if tur == "Alış" or belge_no.startswith(("AFAT-", "ARAY")):
        from alis_ui import AlisFaturasiDialog
        from app import CariDialog
        from database.alis_faturasi_service import AlisFaturasiService
        from database.models.alis_faturasi import AlisFaturasi

        from database.database import get_session

        with get_session() as session:
            adaylar = list(
                session.scalars(
                    select(AlisFaturasi).where(AlisFaturasi.fatura_no == belge_no)
                ).all()
            )
        if cari_id is not None:
            adaylar = [f for f in adaylar if int(f.cari_id) == int(cari_id)]
        if len(adaylar) != 1:
            messagebox.showerror(
                "Alış faturası",
                f"{belge_no} için bu cariye ait tek fatura bulunamadı. Başka carinin belgesi açılmadı.",
                parent=parent,
            )
            return True
        fatura_id = int(adaylar[0].id)
        fatura = AlisFaturasiService.getir(fatura_id)
        if not fatura:
            raise ValueError("Alış faturası bulunamadı.")
        dialog = AlisFaturasiDialog(
            parent,
            fatura=fatura,
            cari_ac=lambda c: CariDialog(parent, c, cari_turu="Tedarikçi"),
        )
        parent.wait_window(dialog)
        return True

    if tur == "Satış" or belge_no.startswith(("SRAY", "SF-", "RAY-")):
        from app import CariDialog, SatisFaturasiDialog
        from database.models.satis_faturasi import SatisFaturasi
        from database.satis_faturasi_service import SatisFaturasiService

        fatura_id = _id_bul(SatisFaturasi, "fatura_no", belge_no)
        if not fatura_id:
            return False
        fatura = SatisFaturasiService.getir(fatura_id)
        if not fatura:
            raise ValueError("Satış faturası bulunamadı.")
        dialog = SatisFaturasiDialog(
            parent,
            fatura=fatura,
            cari_ac=lambda cari: CariDialog(parent, cari),
        )
        parent.wait_window(dialog)
        return True

    # Hizmet alış/satış — önek, etiket veya kaynak faturası (EVB-GG / Gider satırı dahil)
    tur_cf = (tur or "").casefold()
    from database.evrak_kimlik import hizmet_fatura_kaynak_id

    hizmet_aday = (
        belge_no.upper().startswith(("HAG", "HSG", "HAI", "HSI"))
        or "hizmet" in tur_cf
    )
    fatura_id = None
    if hizmet_aday or belge_no:
        try:
            fatura_id = hizmet_fatura_kaynak_id(belge_no, cari_id=cari_id)
        except ValueError:
            if hizmet_aday:
                raise
            fatura_id = None
    if fatura_id:
        from database.hizmet_faturasi_service import HizmetFaturasiService
        from hizmet_fatura_ui import HizmetFaturaDialog

        fatura = HizmetFaturasiService.getir(fatura_id)
        if not fatura:
            raise ValueError("Hizmet faturası bulunamadı.")
        dialog = HizmetFaturaDialog(
            parent,
            hizmet_turu=fatura.fatura_turu,
            fatura=fatura,
        )
        parent.wait_window(dialog)
        return True
    if hizmet_aday:
        return False

    from database.models.cari import CariIslem
    from sqlalchemy import select as _select

    with get_session() as session:
        tahsilatlar = list(
            session.scalars(
                _select(CariIslem).where(
                    CariIslem.belge_no == belge_no,
                    CariIslem.islem_turu == "Tahsilat",
                    CariIslem.alacak > 0,
                )
            ).all()
        )
    cariler = {int(i.cari_id) for i in tahsilatlar}
    if len(cariler) == 1:
        from kapatma_detay_ui import kapatma_detayi_ac

        kapatma_detayi_ac(parent, belge_no, cariler.pop())
        return True

    # Aktarılmış veya ayrı formu olmayan cari hareket: kaynak kayıt kimliğiyle aç
    from database.evrak_kimlik import cari_islem_kaynak_id

    kaynak_id = cari_islem_kaynak_id(
        belge_no, cari_id=cari_id, kayit_id=kayit_id, kaynak=kaynak
    )
    if kaynak_id is not None:
        return cari_islem_onizle(parent, belge_no, tur=tur, islem_id=kaynak_id)

    return False
