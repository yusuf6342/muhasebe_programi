"""Satın alma belge diyalogları (satış UI kalıplarının alış karşılığı)."""
from __future__ import annotations

import tkinter as tk
from datetime import date, datetime, timedelta
from decimal import Decimal
from tkinter import filedialog, messagebox, simpledialog, ttk
from birim_hatasi_ui import birim_hatasi_goster

import logging

from database.alis_faturasi_service import (
    ODEME_SEKILLERI,
    AlisFaturasiService,
    MukerrerTedarikciFaturaHatasi,
    alis_evrak_durumu,
    onay_hatalari,
)
from database.alis_iade_faturasi_service import AlisIadeFaturasiService
from database.alis_irsaliyesi_service import AlisIrsaliyesiService
from database.alis_siparisi_service import AlisSiparisiService
from database.fatura_kdv_service import kdv_oran_metni, satir_kdv_metin
from database.satis_siparisi_service import decimal
from database.stok_service import StokService
from doviz_fatura_panel import (
    doviz_ozet_guncelle,
    doviz_paneli_kur,
    doviz_satir_kaydet_oncesi,
    doviz_verilerini_doldur,
    doviz_verilerini_topla,
)
from product_provider import search_prices, search_products
from ui_takvim import saat_dogrula, saat_varsayilan, takvim_entry_bagla
from database.turkce_normalize import turkce_normalize
import fatura_tema as ftema
from cari_kart_tema import (
    ACIK_BG as T_ACIK_BG,
    BEYAZ as T_BEYAZ,
    CIZGI as T_CIZGI,
    IKINCIL as T_IKINCIL,
    LACIVERT as T_LACIVERT,
    SARI as T_SARI,
    font as t_font,
    stil_uygula as t_stil_uygula,
    tk_buton as t_buton,
)

BIRIM_SECENEKLERI = ("Adet", "Kg", "Metre", "Koli", "Paket", "Torba", "Boy", "Top")
ALIS_BELGE_BASLIGI = "ALIŞ FATURASI"
ALIS_TABLO_STILI = "AlisSatir.Treeview"


def _alis_miktar_birim_koru(eski: dict, yeni: dict) -> tuple:
    """Ürün değişiminde miktarı koru; birimler uyumsuzsa (1, yeni_birim, True)."""
    from database.stok_service import birim_anahtari

    yeni_birim = (yeni.get("birim") or "Adet").strip() or "Adet"
    eski_birim = (eski.get("birim") or "Adet").strip() or "Adet"
    try:
        eski_miktar = decimal(eski.get("miktar") or 1, "Miktar", Decimal("1"))
    except Exception:
        eski_miktar = Decimal("1")
    if birim_anahtari(eski_birim) == birim_anahtari(yeni_birim):
        return eski_miktar, yeni_birim, False
    yeni_kod = (yeni.get("urun_kodu") or "").strip()
    try:
        from fatura_satir_birim_service import stok_aktif_birimleri

        aktif = stok_aktif_birimleri(yeni_kod) if yeni_kod else []
        if any(birim_anahtari(b) == birim_anahtari(eski_birim) for b in aktif):
            return eski_miktar, eski_birim, False
    except Exception:
        pass
    return Decimal("1"), yeni_birim, True


def _alis_arti_yenile(dialog) -> None:
    try:
        from fatura_satir_yeni_urun import arti_butonlarini_yenile

        arti_butonlarini_yenile(dialog)
    except Exception:
        pass
# Geriye uyumluluk; gerçek değer form_pady() ile açılışta alınır (~1,5 mm / 2 kenar)
ALIS_UST_PADY = 3
SEVKIYAT_YONTEMLERI = ("", "Kara", "Hava", "Deniz", "Demiryolu", "Kurye", "Kendi Aracımız", "Tedarikçi Aracı")
_LOG = logging.getLogger("alis_ui")


def para_goster(tutar):
    """Parasal toplam (2 hane + TL). Birim fiyat → ``fiyat_birim_goster``."""
    return f"{float(tutar):,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")


def fiyat_birim_goster(tutar) -> str:
    from database.fiyat_gorunum_service import fiyat_goster

    return fiyat_goster(tutar)


def tarih_goster(tarih):
    return tarih.strftime("%d.%m.%Y")


def satin_alma_satir_ozellikleri(dialog) -> dict:
    """Satın alma evraklarında ortak: fiyat hücresine sağ tık geçmiş alışlar + kısa yeni ürün."""
    from alis_fiyat_gecmisi_ui import satirdan_fiyat_gecmisi

    tablo = dialog.satir_tablosu
    try:
        kolonlar = tuple(tablo["columns"])
    except tk.TclError:
        kolonlar = ()
    return {
        "fiyat_gecmisi": lambda i: satirdan_fiyat_gecmisi(dialog, dialog.satirlar, i, tablo),
        "fiyat_kolonu": "fiyat" if "fiyat" in kolonlar else None,
        "kisa_urun": True,
    }


def _tema_hazirla(pencere) -> None:
    """Lacivert/sarı tema: ttk stilleri + pencere arka planı."""
    try:
        t_stil_uygula(root=pencere)
    except Exception:  # noqa: BLE001
        pass
    try:
        pencere.configure(bg=T_ACIK_BG)
    except tk.TclError:
        pass


def _tema_baslik(pencere, baslik: str, alt_metin: str = "") -> dict:
    """Lacivert başlık şeridi + sarı çizgi; sağda sarı vurgulu tutar etiketi."""
    cubuk = tk.Frame(pencere, bg=T_LACIVERT)
    cubuk.pack(side="top", fill="x")
    sol = tk.Frame(cubuk, bg=T_LACIVERT)
    sol.pack(side="left", padx=(14, 8), pady=8)
    tk.Label(sol, text=baslik, bg=T_LACIVERT, fg=T_BEYAZ, font=t_font(16, "bold", pencere)).pack(anchor="w")
    alt = tk.Label(sol, text=alt_metin, bg=T_LACIVERT, fg=T_SARI, font=t_font(10, "bold", pencere))
    alt.pack(anchor="w")
    sag = tk.Label(cubuk, text="", bg=T_LACIVERT, fg=T_SARI, font=t_font(15, "bold", pencere))
    sag.pack(side="right", padx=16)
    tk.Frame(pencere, bg=T_SARI, height=3).pack(side="top", fill="x")
    return {"cubuk": cubuk, "alt": alt, "sag": sag}


def _tema_panel(parent, baslik: str) -> tuple[tk.Frame, tk.Frame]:
    """Başlıklı beyaz kart; (dış, iç) döner. İç çerçeveye grid ile alan eklenir."""
    dis = tk.Frame(parent, bg=T_BEYAZ, highlightthickness=1, highlightbackground=T_CIZGI)
    tk.Label(
        dis, text=baslik, bg=T_LACIVERT, fg=T_BEYAZ, font=t_font(10, "bold", parent),
        anchor="w", padx=10, pady=4,
    ).pack(fill="x")
    tk.Frame(dis, bg=T_SARI, height=2).pack(fill="x")
    ic = tk.Frame(dis, bg=T_BEYAZ)
    ic.pack(fill="both", expand=True, padx=10, pady=8)
    return dis, ic


def _tema_etiket(parent, metin: str) -> tk.Label:
    return tk.Label(parent, text=metin, bg=T_BEYAZ, fg=T_IKINCIL, font=t_font(9, root=parent), anchor="w")


def _tarih_opsiyonel(metin: str, alan: str):
    """Boş → None; dolu → gg.aa.yyyy date (hatalıysa ValueError)."""
    metin = (metin or "").strip()
    if not metin:
        return None
    try:
        return datetime.strptime(metin, "%d.%m.%Y").date()
    except ValueError as hata:
        raise ValueError(f"{alan} gg.aa.yyyy biçiminde olmalıdır.") from hata


def _depo_secenekleri() -> list[str]:
    """Depo adları (boş seçenek = firma varsayılan deposu)."""
    try:
        from database.stok_rapor_service import depo_adlari

        return [""] + list(depo_adlari())
    except Exception:  # noqa: BLE001
        return [""]


def _tedarikci_ekle(tedarikci_map: dict, cari) -> str | None:
    """Pasif/eksik tedarikçiyi haritaya ekler; combobox anahtarını döner."""
    if not cari:
        return None
    anahtar = f"{cari.cari_kodu} - {cari.unvan}"
    if anahtar not in tedarikci_map:
        tedarikci_map[anahtar] = cari
    return anahtar


def _satir_tablosu_kaydirma(alan, tablo) -> None:
    """Satır tablosu + yatay/dikey kaydırma; kolonlar sığmayınca okunamaz hale sıkışmaz."""
    dikey = ttk.Scrollbar(alan, orient="vertical", command=tablo.yview)
    yatay = ttk.Scrollbar(alan, orient="horizontal", command=tablo.xview)
    tablo.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
    tablo.grid(row=0, column=0, sticky="nsew")
    dikey.grid(row=0, column=1, sticky="ns")
    yatay.grid(row=1, column=0, sticky="ew")
    alan.rowconfigure(0, weight=1)
    alan.columnconfigure(0, weight=1)


def _satir_mali_metinler(satir: dict, hesapla, *, tek_iskonto: bool = False) -> dict:
    """Sipariş / irsaliye satırının salt okunur mali kolonları (belge motorundan)."""
    from fatura_satir_kolon_prefs import mali_metinler

    try:
        h = hesapla(satir)
        return mali_metinler(
            satir, matrah=h["iskonto_sonrasi_satir"], kdv=h["kdv_tutari"], tek_iskonto=tek_iskonto,
            para=para_goster, birim_fiyat=fiyat_birim_goster,
        )
    except (ImportError, ValueError):
        return {}


class _AlisSatirGirisi:
    """Alış sipariş / irsaliye: son satırda ürün girişi ve hücre düzenleme (alış fiyatıyla)."""

    _fiyat_alani = "birim_alis_fiyati"
    # True: "isk" hücresi 3 kademeli (10+5+2) iskonto girişi yapar (alış siparişi)
    _uclu_iskonto = False

    def destroy(self):
        """Sipariş / irsaliye Toplevel kapanışında ana ekranı geri yükle."""
        from ui_kapanis import grab_guvenli_birak, ust_pencereyi_geri_yukle

        ust = None
        try:
            ust = self.master
        except Exception:
            ust = None
        grab_guvenli_birak(self)
        super().destroy()
        ust_pencereyi_geri_yukle(ust)

    def _alis_siparis_kilitli(self) -> bool:
        """İptal / tamamen faturalı siparişte satır düzenleme kapalı."""
        try:
            durum = (self.durum.get() if hasattr(self, "durum") else "") or ""
        except (tk.TclError, AttributeError):
            durum = getattr(getattr(self, "siparis", None), "durum", "") or ""
        return durum.upper() in ("İPTAL", "IPTAL", "FATURALI")

    def _alis_girisi_kur(self):
        from satir_ici_urun_giris import (
            HucreAlani, SatirHucreDuzenleyici, SatirIciUrunGirisi, iskonto_metni, sayi_metni,
        )

        self._satir_ici_giris = SatirIciUrunGirisi(
            self,
            self.satir_tablosu,
            urun_ekle=self._alis_urun_ekle,
            kolonlar={"kod": "kod", "ad": "ad"},
            urun_degistir=self._alis_urun_degistir,
            miktara_git=lambda idx: self._hucre.duzenle(idx, "miktar"),
            fiyat_turu="alis",
            alis_fiyati=lambda kod: StokService.son_alis_fiyati(kod, None),
            satir_menusu=self._alis_satir_menusu,
            kilitli=self._alis_siparis_kilitli,
            **satin_alma_satir_ozellikleri(self),
        )
        self._hucre = SatirHucreDuzenleyici(
            self,
            self.satir_tablosu,
            [
                HucreAlani("miktar", deger=lambda i: sayi_metni(self.satirlar[i].get("miktar") or 0)),
                HucreAlani("birim", "secim", secenekler=self._alis_birimleri),
                HucreAlani("fiyat", deger=lambda i: sayi_metni(self.satirlar[i].get(self._fiyat_alani) or 0)),
                (
                    HucreAlani("isk", "iskonto3", deger=lambda i: iskonto_metni(self.satirlar[i]))
                    if self._uclu_iskonto
                    else HucreAlani("isk", deger=lambda i: sayi_metni(self.satirlar[i].get("iskonto_orani") or 0))
                ),
                HucreAlani("kdv", "secim", secenekler=lambda _i: ("0", "1", "10", "20"), serbest=True,
                           deger=lambda i: sayi_metni(self.satirlar[i].get("kdv_orani") or 0)),
                HucreAlani("tutar", deger=lambda i: sayi_metni(self._satir_tutari(self.satirlar[i]))),
            ],
            uygula=self.alis_hucre_uygula,
            satir_sayisi=lambda: len(self.satirlar),
            bitince=self._satir_ici_giris.odakla,
            kilitli=self._alis_siparis_kilitli,
        )
        self.satir_tablosu.bind("<Delete>", lambda _e: self.satir_sil())
        self._satir_ici_giris.tabloya_ekle()
        from fiyat_kaynagi_ui import fiyat_notu_bagla

        fiyat_notu_bagla(self, self.satir_tablosu, lambda: self.satirlar)
        self.after_idle(lambda: setattr(self, "_ilk_ozet", self._belge_ozeti()))
        from evrak_baslik_gezinme import baslik_gezinme_kur

        baslik_gezinme_kur(self, getattr(self, "_baslik_kaplari", None), son_hedef=self._satir_ici_giris.odakla)

    def _alis_yenile(self):
        raise NotImplementedError

    def _satir_toplu_yenile(self):
        self._alis_yenile()

    _liste_komutu = ""
    _belge_adi = "Belge"

    def _belge_ozeti(self):
        try:
            ted = self.tedarikci.get()
        except (AttributeError, tk.TclError):
            ted = ""
        return repr([sorted((k, str(v)) for k, v in s.items()) for s in self.satirlar]), ted

    def _kayitli_belge(self):
        return None

    def listeye_git(self):
        """İlgili listeye geçer; değişiklik varsa Kaydet / Kaydetmeden / Vazgeç sorulur."""
        from satin_alma_ui import belgeden_listeye_git

        app = self._root()
        liste_fn = getattr(app, self._liste_komutu, None)
        if not callable(liste_fn):
            return
        if self.satirlar and getattr(self, "_ilk_ozet", None) != self._belge_ozeti():
            cevap = messagebox.askyesnocancel(
                "Listeye Git",
                f"{self._belge_adi} kaydedilmemiş değişiklik içeriyor.\n\n"
                "Evet: Kaydet ve listeye git\nHayır: Kaydetmeden listeye git\nİptal: Belgede kal",
                parent=self,
            )
            if cevap is None:
                return
            if cevap:
                self.kaydet()
                try:
                    if self.winfo_exists():
                        return
                except tk.TclError:
                    pass
        belge = self._kayitli_belge()
        try:
            if self.winfo_exists():
                self.destroy()
        except tk.TclError:
            pass
        belgeden_listeye_git(app, liste_fn, getattr(belge, "id", None))

    @staticmethod
    def _alis_bagli(s: dict) -> bool:
        if s.get("siparis_satiri_id") or s.get("kaynak_fatura_satiri_id") or s.get("talep_paylari") or s.get("bagli_belge"):
            return True
        return any(
            decimal(s.get(k) or 0, "Miktar", Decimal("0")) > 0
            for k in ("irsaliyelenen_miktar", "faturalanan_miktar")
        )

    def _alis_birimleri(self, idx: int) -> list[str]:
        s = self.satirlar[idx]
        if self._alis_bagli(s):
            return [s.get("birim") or "Adet"]
        try:
            from birim_secim_ui import evrak_birim_secenekleri

            return evrak_birim_secenekleri(s.get("urun_kodu") or "") or list(BIRIM_SECENEKLERI)
        except Exception:
            return list(BIRIM_SECENEKLERI)

    def _alis_satiri(self, degerler) -> dict:
        from fiyat_kaynagi_ui import alis_fiyati_coz, sonucu_satira_yaz
        from satir_ici_urun_giris import ondalik

        kod = (degerler[0] if degerler else "") or ""
        if not kod:
            raise ValueError("Ürün kodu boş.")
        birim = (degerler[2] if len(degerler) > 2 else "") or "Adet"
        kdv_metin = degerler[6] if len(degerler) > 6 else None
        try:
            kdv = ondalik(kdv_metin, Decimal("0")) if kdv_metin not in (None, "") else Decimal("0")
        except ValueError:
            kdv = Decimal("0")
        sonuc = alis_fiyati_coz(self, kod, birim, kdv)
        pid = degerler[7] if len(degerler) > 7 else None
        try:
            pid = int(pid) if pid not in (None, "") else None
        except (TypeError, ValueError):
            pid = None
        veri = {
            "urun_kodu": kod, "urun_adi": (degerler[1] if len(degerler) > 1 else "") or "",
            "aciklama": "", "miktar": Decimal("1"), "birim": birim,
            self._fiyat_alani: sonuc.fiyat if sonuc.fiyat is not None else Decimal("0"),
            "iskonto_orani": Decimal("0"), "iskonto_orani_2": Decimal("0"), "iskonto_orani_3": Decimal("0"),
            "kdv_orani": kdv,
        }
        if pid:
            veri["product_id"] = pid
            veri["stok_id"] = pid
        return sonucu_satira_yaz(veri, sonuc)

    def _alis_fiyati_yenile(self, idx: int) -> None:
        from fiyat_kaynagi_ui import alis_fiyati_coz, fiyat_notu_goster, sonucu_satira_yaz, yenileme_onayi

        if not (0 <= idx < len(self.satirlar)):
            return
        s = self.satirlar[idx]
        if self._alis_bagli(s):
            messagebox.showinfo("Fiyatı Yenile", "Bağlı belgeden gelen satırın fiyatı korunur.", parent=self)
            return
        if not yenileme_onayi(self, s):
            return
        sonuc = alis_fiyati_coz(self, s.get("urun_kodu") or "", s.get("birim") or "", s.get("kdv_orani"))
        yeni = dict(s)
        if sonuc.fiyat is not None:
            yeni[self._fiyat_alani] = sonuc.fiyat
        sonucu_satira_yaz(yeni, sonuc)
        self.satirlar[idx] = yeni
        self._alis_yenile()
        fiyat_notu_goster(self, self.satir_tablosu, yeni)

    def _alis_urun_ekle(self, degerler, konum):
        from satir_ici_urun_giris import birlesecek_satir, giris_bileseni, toplu_ekleme_mi

        veri = self._alis_satiri(degerler)
        giris = giris_bileseni(self)
        if giris is not None and giris.son_islem == "barkod" and konum is None:
            adaylar = [s if not self._alis_bagli(s) else {**s, "siparis_satiri_id": -1} for s in self.satirlar]
            idx = birlesecek_satir(
                adaylar, veri, fiyat_alani=self._fiyat_alani,
                ek_alanlar=("iskonto_orani", "iskonto_orani_2", "iskonto_orani_3"),
            )
            if idx is not None and not self.satirlar[idx].get("satir_id"):
                s = self.satirlar[idx]
                s["miktar"] = decimal(s.get("miktar") or 0, "Miktar", Decimal("0")) + Decimal("1")
                if not toplu_ekleme_mi(self):
                    self._alis_yenile()
                return idx
        if konum is not None and 0 <= konum <= len(self.satirlar):
            self.satirlar.insert(konum, veri)
            idx = konum
        else:
            self.satirlar.append(veri)
            idx = len(self.satirlar) - 1
        if not toplu_ekleme_mi(self):
            self._alis_yenile()
            from fiyat_kaynagi_ui import fiyat_notu_goster

            fiyat_notu_goster(self, self.satir_tablosu, veri)
        return idx

    def _alis_urun_degistir(self, idx: int, degerler) -> bool:
        if getattr(self, "_alis_siparis_kilitli", lambda: False)():
            messagebox.showwarning(
                "Ürün",
                "Kilitli belgede ürün değiştirmek için önce belge durumunu açın.",
                parent=self,
            )
            return False
        if not (0 <= idx < len(self.satirlar)):
            return False
        eski = self.satirlar[idx]
        if self._alis_bagli(eski):
            messagebox.showwarning(
                "Bağlı satır", "Bağlı belgeden gelen / işlem görmüş satırın ürünü değiştirilemez.", parent=self
            )
            return False
        try:
            veri = self._alis_satiri(degerler)
        except ValueError as hata:
            messagebox.showwarning("Ürün", str(hata), parent=self)
            return False
        miktar, birim, birim_uyumsuz = _alis_miktar_birim_koru(eski, veri)
        veri["miktar"] = miktar
        veri["birim"] = birim
        # Birim değiştiyse alış fiyatını yeni birime göre yeniden çöz
        if (birim or "") != (eski.get("birim") or ""):
            try:
                from fiyat_kaynagi_ui import alis_fiyati_coz, sonucu_satira_yaz

                sonuc = alis_fiyati_coz(self, veri.get("urun_kodu") or "", birim, veri.get("kdv_orani"))
                if sonuc.fiyat is not None:
                    veri[self._fiyat_alani] = sonuc.fiyat
                sonucu_satira_yaz(veri, sonuc)
            except Exception:
                pass
        veri["aciklama"] = eski.get("aciklama") or ""
        if eski.get("kdv_orani") not in (None, ""):
            veri["kdv_orani"] = eski.get("kdv_orani")
        self.satirlar[idx] = veri
        self._alis_yenile()
        if birim_uyumsuz:
            messagebox.showinfo(
                "Birim",
                f"Eski birim «{eski.get('birim') or ''}» yeni üründe uyumlu değil.\n"
                f"Miktar 1 {birim} olarak ayarlandı — uygun birim ve miktarı siz belirleyin.",
                parent=self,
            )
            try:
                self._hucre.duzenle(idx, "miktar")
            except Exception:
                pass
        return True

    def alis_hucre_uygula(self, idx: int, kolon: str, metin: str) -> None:
        if not (0 <= idx < len(self.satirlar)):
            return
        s = self.satirlar[idx]
        yeni = dict(s)
        if kolon == "miktar":
            miktar = decimal(metin or 0, "Miktar")
            if miktar <= 0:
                raise ValueError("Miktar sıfırdan büyük olmalıdır.")
            islenen = max(
                decimal(s.get("irsaliyelenen_miktar") or 0, "M", Decimal("0")),
                decimal(s.get("faturalanan_miktar") or 0, "M", Decimal("0")),
                decimal(s.get("islenen_miktar") or 0, "M", Decimal("0")),
            )
            if miktar < islenen:
                raise ValueError(f"Miktar işlem görmüş miktarın ({islenen:f}) altına indirilemez.")
            yeni["miktar"] = miktar
        elif kolon == "birim":
            birim = (metin or "").strip()
            if not birim:
                raise ValueError("Birim zorunludur.")
            if birim.casefold() == (s.get("birim") or "").casefold():
                return
            if self._alis_bagli(s):
                raise ValueError("Bağlı satırın birimi değiştirilemez.")
            from birim_secim_ui import kart_birimini_hazirla

            if not kart_birimini_hazirla(self, s.get("urun_kodu") or "", birim):
                return
            from database.stok_service import BirimDonusumHatasi
            from fatura_satir_birim_service import alis_satir_birim_degistir

            try:
                yeni = alis_satir_birim_degistir(s, birim)
            except BirimDonusumHatasi as hata:
                raise ValueError(str(hata)) from hata
        elif kolon == "fiyat":
            from fiyat_kaynagi_ui import elle_isaretle

            if getattr(self, "_belge_adi", "") == "Alış irsaliyesi" and not (metin or "").strip():
                yeni[self._fiyat_alani] = None
                yeni["fiyat_bekleniyor"] = True
            else:
                yeni[self._fiyat_alani] = decimal(metin or 0, "Birim alış", Decimal("0"))
                yeni["fiyat_bekleniyor"] = False
                if yeni[self._fiyat_alani] != decimal(s.get(self._fiyat_alani) or 0, "Birim alış", Decimal("0")):
                    elle_isaretle(yeni)
        elif kolon == "isk" and self._uclu_iskonto:
            from satir_ici_urun_giris import iskonto_metni_coz

            i1, i2, i3 = iskonto_metni_coz(metin)
            yeni["iskonto_orani"], yeni["iskonto_orani_2"], yeni["iskonto_orani_3"] = i1, i2, i3
        elif kolon == "isk":
            isk = decimal((metin or "0").replace("%", ""), "İskonto", Decimal("0"))
            if isk > 100:
                raise ValueError("İskonto %100'den büyük olamaz.")
            yeni["iskonto_orani"] = isk
        elif kolon == "kdv":
            yeni["kdv_orani"] = decimal((metin or "0").replace("%", ""), "KDV", Decimal("0"))
        elif kolon == "tutar":
            from fiyat_esas_ui import satir_net_tutar_uygula

            satir_net_tutar_uygula(self, idx, metin)
            return
        else:
            return
        self.satirlar[idx] = yeni
        self._alis_yenile()

    def _alis_secili(self) -> int | None:
        from satir_ici_urun_giris import satir_indeksi

        secim = self.satir_tablosu.selection()
        return satir_indeksi(self.satir_tablosu, secim[0]) if secim else None

    def _alis_satir_menusu(self, idx: int) -> list:
        ogeler = [
            ("Satırı Düzenle (F2)", lambda: self._hucre.ilk_alana(idx)),
            ("Araya Satır Ekle", lambda: self._satir_ici_giris.araya_ekle(idx)),
            ("Satırı Sil (Del)", self.satir_sil),
        ]
        if 0 <= idx < len(self.satirlar) and not self._alis_bagli(self.satirlar[idx]):
            ogeler.insert(1, ("Ürünü Değiştir…", lambda: self._satir_ici_giris.urun_degistir_baslat(idx)))
            if self._fiyat_alani:
                ogeler.insert(2, ("Fiyatı Yenile", lambda: self._alis_fiyati_yenile(idx)))
        return ogeler

    def satir_duzenle(self):
        idx = self._alis_secili()
        if idx is not None:
            self._hucre.ilk_alana(idx)

    def satir_sil(self):
        from satir_ici_urun_giris import satir_editorlerini_kapat, satir_silme_sonrasi_temizle

        if getattr(self, "_alis_siparis_kilitli", lambda: False)():
            messagebox.showwarning("Sil", "Kilitli belgede satır silinemez.", parent=self)
            return "break"
        idx = self._alis_secili()
        if idx is None:
            return "break"
        satir_editorlerini_kapat(self)
        if self.satirlar[idx].get("bagli_belge"):
            messagebox.showwarning("Sil", "Bağlı belgesi olan satır silinemez.", parent=self)
            return "break"
        if messagebox.askyesno("Sil", "Satır silinsin mi?", parent=self):
            self.satirlar.pop(idx)
            self._alis_yenile()
            satir_silme_sonrasi_temizle(self, self.satir_tablosu)
        return "break"

    def _alis_bekleyenleri_uygula(self) -> bool:
        if not self._hucre.bekleyeni_uygula():
            return False
        self._satir_ici_giris.bekleyeni_uygula()
        return True


class AlisSiparisOdemeDialog(tk.Toplevel):
    """Alış ödeme ekle — hesap listesi FinansService.odeme_hesaplari ile (Hizmet ile aynı kaynak)."""

    def __init__(self, parent, odeme=None, *, max_tutar: Decimal | None = None):
        super().__init__(parent)
        self.result = None
        self.max_tutar = (
            Decimal(str(max_tutar)).quantize(Decimal("0.01")) if max_tutar is not None else None
        )
        self.title("Ödeme Ekle")
        self.geometry("460x320")
        self.transient(parent)
        self.grab_set()
        try:
            from ui_pencere import popup_ortala

            popup_ortala(self, parent, genislik=460, yukseklik=320)
        except Exception:
            pass
        self.girdiler = {}
        self._hesap_secenekleri: list[str] = []
        self._hesap_id_map: dict[str, int] = {}
        self._hesap_bilgi: dict[str, str] = {}
        self._sekil_turu: str | None = None
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        self._hesap_etiket = ttk.Label(frame, text="Hesap")
        for sira, (etiket, alan) in enumerate((
            ("Ödeme Tarihi", "odeme_tarihi"),
            ("Tutar", "tutar"),
            ("Ödeme Şekli", "odeme_sekli"),
            ("Hesap", "hesap"),
            ("Açıklama", "aciklama"),
        )):
            lbl = self._hesap_etiket if alan == "hesap" else ttk.Label(frame, text=etiket)
            lbl.grid(row=sira, column=0, sticky="w", pady=4)
            if alan == "odeme_sekli":
                w = ttk.Combobox(frame, values=ODEME_SEKILLERI, state="readonly", width=32)
                w.set((odeme or {}).get(alan) or ODEME_SEKILLERI[0])
                w.bind("<<ComboboxSelected>>", lambda _e: self._sekil_degisti(), add="+")
                w.grid(row=sira, column=1, padx=6, pady=4, sticky="w")
            elif alan == "hesap":
                w = ttk.Combobox(frame, values=(), width=32)
                w.grid(row=sira, column=1, padx=6, pady=4, sticky="w")
            elif alan == "odeme_tarihi":
                from ui_takvim import takvim_butonu

                tarih_fr = ttk.Frame(frame)
                w = ttk.Entry(tarih_fr, width=34)
                if odeme and odeme.get(alan) is not None:
                    deger = odeme[alan]
                    w.insert(
                        0,
                        deger.strftime("%d.%m.%Y") if hasattr(deger, "strftime") else str(deger),
                    )
                else:
                    w.insert(0, date.today().strftime("%d.%m.%Y"))
                w.pack(side="left")
                takvim_butonu(tarih_fr, w)
                tarih_fr.grid(row=sira, column=1, padx=6, pady=4, sticky="w")
            else:
                w = ttk.Entry(frame, width=34)
                if odeme and odeme.get(alan) is not None:
                    deger = odeme[alan]
                    w.insert(
                        0,
                        deger.strftime("%d.%m.%Y") if hasattr(deger, "strftime") else str(deger),
                    )
                elif alan == "tutar" and self.max_tutar is not None and not (odeme or {}).get("tutar"):
                    w.insert(0, f"{self.max_tutar:.2f}".replace(".", ","))
                w.grid(row=sira, column=1, padx=6, pady=4, sticky="w")
            self.girdiler[alan] = w
        self._uyari_lbl = ttk.Label(frame, text="", foreground="#a33", wraplength=320)
        self._uyari_lbl.grid(row=5, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._bilgi_lbl = ttk.Label(frame, text="", foreground="#555", wraplength=320)
        self._bilgi_lbl.grid(row=6, column=0, columnspan=2, sticky="w")
        self._onceki_hesap = ((odeme or {}).get("hesap") or "").strip()
        self._onceki_hesap_id = (odeme or {}).get("hesap_id")
        self.girdiler["hesap"].bind("<<ComboboxSelected>>", lambda _e: self._hesap_bilgi_goster(), add="+")
        self._sekil_degisti(ilk=True)
        alt = ttk.Frame(frame)
        alt.grid(row=7, column=0, columnspan=2, sticky="e", pady=10)
        ttk.Button(alt, text="İptal", command=self.destroy).pack(side="right")
        ttk.Button(alt, text="Kaydet", command=self.tamam).pack(side="right", padx=8)

    def _sekil_degisti(self, ilk: bool = False):
        from database.finans_service import FinansService
        from database.hizmet_faturasi_service import odeme_sekli_hesap_uygun_mu

        sekil = (self.girdiler["odeme_sekli"].get() or "").strip()
        onceki = (self.girdiler["hesap"].get() or "").strip()
        self._sekil_turu = FinansService.odeme_sekil_turu(sekil, gelir_mi=False)
        etiket_map = {
            "KART": "Kredi Kartı",
            "HAVALE": "Banka Hesabı",
            "KASA": "Kasa",
        }
        self._hesap_etiket.configure(text=etiket_map.get(self._sekil_turu or "", "Hesap"))
        self._hesap_secenekleri = []
        self._hesap_id_map = {}
        self._hesap_bilgi = {}
        okuma_hatasi = None
        try:
            for h in FinansService.odeme_hesaplari(sekil):
                if not getattr(h, "aktif", True):
                    continue
                ad = (h.hesap_adi or "").strip()
                if not ad:
                    continue
                tur = (getattr(h, "alt_hesap_turu", None) or getattr(h, "hesap_turu", None) or "").strip()
                pb = (getattr(h, "para_birimi", None) or "TL").strip() or "TL"
                etiket = ad
                if ad in self._hesap_id_map and int(self._hesap_id_map[ad]) != int(h.id):
                    etiket = f"{ad} · #{int(h.id)}"
                if etiket not in self._hesap_secenekleri:
                    self._hesap_secenekleri.append(etiket)
                if getattr(h, "id", None) is not None:
                    self._hesap_id_map[etiket] = int(h.id)
                self._hesap_bilgi[etiket] = f"{tur} · {pb}".strip(" ·") if (tur or pb) else ""
        except Exception as hata:
            okuma_hatasi = str(hata)
            self._hesap_secenekleri = []
            self._hesap_id_map = {}
        w = self.girdiler["hesap"]
        w.configure(values=self._hesap_secenekleri)
        aday = ""
        if self._onceki_hesap_id is not None:
            for ad, hid in self._hesap_id_map.items():
                if int(hid) == int(self._onceki_hesap_id):
                    aday = ad
                    break
        if not aday:
            aday = onceki if onceki in self._hesap_secenekleri else (
                self._onceki_hesap if self._onceki_hesap in self._hesap_secenekleri else ""
            )
        if not aday and len(self._hesap_secenekleri) == 1:
            aday = self._hesap_secenekleri[0]
        if not ilk and onceki and onceki not in self._hesap_secenekleri:
            aday = ""
        w.set(aday)
        if okuma_hatasi:
            self._uyari_lbl.configure(text=f"Hesap listesi okunamadı: {okuma_hatasi}")
        elif not self._hesap_secenekleri:
            msg = odeme_sekli_hesap_uygun_mu(sekil, "", gelir_mi=False) or ""
            if not msg or "Hesap seçin" in msg:
                if self._sekil_turu == "KART":
                    msg = "Bu ödeme şekli için tanımlı kredi kartı hesabı yok."
                elif self._sekil_turu == "HAVALE":
                    msg = "Bu şekil için uygun mevduat/KMH hesabı yok."
                elif self._sekil_turu == "KASA":
                    msg = "Bu şekil için uygun kasa hesabı yok."
                else:
                    msg = "Bu ödeme şekli için uygun hesap yok."
            self._uyari_lbl.configure(text=msg)
        else:
            self._uyari_lbl.configure(text="")
        self._hesap_bilgi_goster()

    def _hesap_bilgi_goster(self):
        ad = (self.girdiler["hesap"].get() or "").strip()
        self._bilgi_lbl.configure(text=self._hesap_bilgi.get(ad, ""))

    def tamam(self):
        from database.hizmet_faturasi_service import odeme_sekli_hesap_uygun_mu

        try:
            veri = {a: w.get().strip() for a, w in self.girdiler.items()}
            veri["odeme_tarihi"] = datetime.strptime(veri["odeme_tarihi"], "%d.%m.%Y").date()
            veri["tutar"] = decimal(veri["tutar"], "Tutar", Decimal("0.01"))
            if veri["tutar"] <= 0:
                raise ValueError("Ödeme tutarı sıfır veya negatif olamaz.")
            if self.max_tutar is not None and veri["tutar"] > self.max_tutar:
                raise ValueError(
                    f"Tutar kalanı aşamaz (kalan {self.max_tutar:.2f} TL)."
                )
            hesap = (veri.get("hesap") or "").strip()
            hesap_id = self._hesap_id_map.get(hesap)
            uyum = odeme_sekli_hesap_uygun_mu(
                veri.get("odeme_sekli"),
                hesap,
                gelir_mi=False,
                finans_hesap_id=hesap_id,
            )
            if uyum:
                raise ValueError(uyum)
            if hesap_id is None:
                raise ValueError("Listeden kayıtlı bir hesap seçin; serbest metin kabul edilmez.")
            veri["hesap_id"] = int(hesap_id)
            veri["finans_hesap_id"] = int(hesap_id)
            self.result = veri
            self.destroy()
        except ValueError as hata:
            messagebox.showerror("Ödeme", str(hata), parent=self)


from evrak_acilis import acilis_korumasi as _acilis_korumasi  # noqa: E402


class AlisSiparisiDialog(_AlisSatirGirisi, tk.Toplevel):
    _uclu_iskonto = True
    _liste_komutu = "alis_siparisleri_goster"
    _belge_adi = "Alış siparişi"

    def _kayitli_belge(self):
        return self.result or self.siparis

    @_acilis_korumasi("Alış siparişi", "siparis")
    def __init__(self, parent, siparis=None, cari=None, hazir_satirlar=None):
        super().__init__(parent)
        self.siparis = siparis
        self.result = None
        self.mevcut_borc = Decimal("0")
        self.title("ALIŞ SİPARİŞİ")
        self.geometry("1180x720")
        self.minsize(980, 580)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        self.satirlar = []
        self.odemeler = []
        self.girdiler = {}
        tedarikciler = AlisSiparisiService.aktif_tedarikcileri()
        if siparis and siparis.cari and siparis.cari not in tedarikciler:
            tedarikciler.append(siparis.cari)
        if cari and cari not in tedarikciler:
            tedarikciler.append(cari)
        self.tedarikci_map = {f"{c.cari_kodu} - {c.unvan}": c for c in tedarikciler}
        self.tedarikci = tk.StringVar()

        _tema_hazirla(self)
        baslik = _tema_baslik(self, "SATIN ALMA SİPARİŞİ", "Alış siparişi")
        self._baslik_tutar = baslik["sag"]
        self._baslik_alt = baslik["alt"]
        from satis_irsaliyesi_ui import _AkisCubugu

        cubuk = _AkisCubugu(self, bg=T_ACIK_BG)
        cubuk.pack(side="top", fill="x", padx=8, pady=(4, 0))
        self.aktarim_btn = {
            "irsaliye": cubuk.ekle(t_buton(cubuk, "İrsaliyeye Aktar", lambda: self.aktar("irsaliye"), rol="ara")),
            "fatura": cubuk.ekle(t_buton(cubuk, "Faturaya Aktar", lambda: self.aktar("fatura"), rol="ara")),
            "bagli": cubuk.ekle(t_buton(cubuk, "Bağlı Belgeler", self.bagli_belgeleri_goster, rol="ikincil")),
        }
        self._ilerleme_lbl = cubuk.ekle(tk.Label(cubuk, text="", bg=T_ACIK_BG, fg=T_LACIVERT,
                                                 font=t_font(9, "bold", self)))
        self._takip = {}

        # Alt kısım (butonlar + toplam şeridi) önce pack edilir; böylece pencere küçülünce de görünür kalır.
        alt = tk.Frame(self, bg=T_ACIK_BG, padx=10, pady=8)
        alt.pack(side="bottom", fill="x")
        t_buton(alt, "Listeye Git", self.listeye_git, rol="ikincil").pack(side="left")
        t_buton(alt, "Kapat", self.destroy, rol="ikincil").pack(side="right")
        t_buton(alt, "Kaydet", self.kaydet, rol="vurgu").pack(side="right", padx=8)

        toplam_seridi = tk.Frame(self, bg=T_LACIVERT, padx=14, pady=6)
        toplam_seridi.pack(side="bottom", fill="x")
        self._brut_lbl = tk.Label(
            toplam_seridi, text="Brüt: 0,00", bg=T_LACIVERT, fg=T_BEYAZ, font=t_font(9, root=self),
        )
        self._brut_lbl.pack(side="left", padx=(0, 12))
        self._iskonto_toplam_lbl = tk.Label(
            toplam_seridi, text="İskonto: 0,00", bg=T_LACIVERT, fg=T_BEYAZ, font=t_font(9, root=self),
        )
        self._iskonto_toplam_lbl.pack(side="left", padx=(0, 12))
        self._ara_lbl = tk.Label(
            toplam_seridi, text="Ara: 0,00", bg=T_LACIVERT, fg=T_BEYAZ, font=t_font(9, root=self),
        )
        self._ara_lbl.pack(side="left", padx=(0, 12))
        self._kdv_lbl = tk.Label(
            toplam_seridi, text="KDV: 0,00", bg=T_LACIVERT, fg=T_BEYAZ, font=t_font(9, root=self),
        )
        self._kdv_lbl.pack(side="left", padx=(0, 16))
        tk.Label(
            toplam_seridi, text="SİPARİŞ TOPLAMI", bg=T_LACIVERT, fg=T_BEYAZ, font=t_font(10, "bold", self),
        ).pack(side="left")
        self._tutar_lbl = tk.Label(
            toplam_seridi, text="0,00 TL", bg=T_LACIVERT, fg=T_SARI, font=t_font(18, "bold", self),
        )
        self._tutar_lbl.pack(side="left", padx=(12, 24))
        self._odeme_lbl = tk.Label(
            toplam_seridi, text="Ödeme / Avans: 0,00 TL", bg=T_LACIVERT, fg=T_BEYAZ, font=t_font(10, root=self),
        )
        self._odeme_lbl.pack(side="right")

        ust = tk.Frame(self, bg=T_ACIK_BG)
        ust.pack(fill="x", padx=10, pady=(8, 4))
        self._genel_olustur(ust)

        aciklama_fr = tk.Frame(self, bg=T_ACIK_BG, padx=10)
        aciklama_fr.pack(fill="x")
        tk.Label(aciklama_fr, text="Açıklama", bg=T_ACIK_BG, fg=T_LACIVERT, font=t_font(10, "bold", self)).pack(side="left")
        self.girdiler["aciklama"] = ttk.Entry(aciklama_fr)
        self.girdiler["aciklama"].pack(side="left", fill="x", expand=True, padx=8)
        self._baslik_kaplari = [ust, aciklama_fr]

        self._sekmeler = ttk.Notebook(self)
        self._sekmeler.pack(fill="both", expand=True, padx=10, pady=4)
        orta = ttk.Frame(self._sekmeler, padding=8)
        self._sekmeler.add(orta, text="Ürün Satırları")
        try:
            import siparis_tema as stema

            stema.stil_uygula(root=self)
            stil_adi = "SiparisSatir.Treeview"
        except Exception:
            stil_adi = "Treeview"
            ttk.Style(self).configure(
                "Treeview",
                rowheight=ftema.tablo_satir_rowheight(self),
            )
        from fatura_satir_kolon_prefs import EKRAN_ALIS_SIPARIS, evrak_kolonlari_kur

        tablo_alan = ttk.Frame(orta)
        tablo_alan.pack(fill="both", expand=True)
        self.satir_tablosu = ttk.Treeview(tablo_alan, show="headings", height=10, style=stil_adi)
        evrak_kolonlari_kur(self, self.satir_tablosu, EKRAN_ALIS_SIPARIS)
        _satir_tablosu_kaydirma(tablo_alan, self.satir_tablosu)
        try:
            from treeview_excel_cizgi import excel_cizgi_bagla

            self.after_idle(
                lambda: excel_cizgi_bagla(
                    self, self.satir_tablosu, style_name=stil_adi, bag_adi="alis_siparis"
                )
            )
        except Exception:
            pass
        self._alis_girisi_kur()
        satir_btn = ttk.Frame(orta)
        satir_btn.pack(side="bottom", fill="x", pady=4, before=tablo_alan)
        ttk.Label(
            satir_btn, text="Son satıra ürün kodu/adı yazın veya barkod okutun · F10 stok listesi",
            foreground="#627D98",
        ).pack(side="left")
        ttk.Button(satir_btn, text="Satır Sil (Del)", command=self.satir_sil).pack(side="left", padx=6)
        ttk.Button(satir_btn, text="Talepten Aktar", command=self.talepten_aktar).pack(side="left", padx=6)
        ttk.Button(satir_btn, text="Bağlı Talepler", command=self.bagli_talepler).pack(side="left")
        ttk.Button(satir_btn, text="Kolon Ayarları", command=self.kolon_ayarlari_ac).pack(side="left", padx=6)
        self.satir_ozet = ttk.Label(satir_btn, text="Sipariş tutarı: 0,00 TL")
        self.satir_ozet.pack(side="right")

        odeme_cerceve = ttk.Frame(self._sekmeler, padding=8)
        self._sekmeler.add(odeme_cerceve, text="Ödemeler / Avans")
        self.odeme_tablosu = ttk.Treeview(
            odeme_cerceve, columns=("tarih", "tutar", "sekil", "hesap"), show="headings", height=6,
        )
        for kolon, baslik_metni in (("tarih", "Tarih"), ("tutar", "Tutar"), ("sekil", "Şekil"), ("hesap", "Hesap")):
            self.odeme_tablosu.heading(kolon, text=baslik_metni)
            self.odeme_tablosu.column(kolon, width=120)
        self.odeme_tablosu.pack(fill="both", expand=True)
        odeme_btn = ttk.Frame(odeme_cerceve)
        odeme_btn.pack(fill="x", pady=4)
        ttk.Button(odeme_btn, text="Ödeme Ekle", command=self.odeme_ekle).pack(side="left")
        ttk.Button(odeme_btn, text="Ödeme Sil", command=self.odeme_sil).pack(side="left", padx=6)
        from alis_siparis_aktarim_ui import AlisTakipPaneli

        self._takip_paneli = AlisTakipPaneli(self._sekmeler)
        self._sekmeler.add(self._takip_paneli, text="Teslim / Fatura Takibi", state="hidden")

        if siparis:
            self._doldur()
        elif cari:
            anahtar = _tedarikci_ekle(self.tedarikci_map, cari)
            self.tedarikci_combo["values"] = list(self.tedarikci_map)
            if anahtar:
                self.tedarikci.set(anahtar)
                self._tedarikci_kart_uygula()
        else:
            self._bakiye_guncelle()
        if hazir_satirlar:
            self.talep_satirlarini_ekle(hazir_satirlar)

    def talep_satirlarini_ekle(self, satirlar: list[dict]) -> None:
        """Talep servisinden hazırlanan satırlar; aynı ürün/birimdeki talep satırıyla birleşir."""
        for yeni in satirlar:
            hedef = next(
                (s for s in self.satirlar
                 if s.get("talep_paylari") and s["urun_kodu"] == yeni["urun_kodu"]
                 and (s.get("birim") or "").casefold() == (yeni.get("birim") or "").casefold()
                 and not any(decimal(s.get(k) or 0, "M", Decimal("0")) > 0
                             for k in ("irsaliyelenen_miktar", "faturalanan_miktar"))),
                None,
            )
            if hedef is None:
                self.satirlar.append(dict(yeni, talep_paylari=list(yeni.get("talep_paylari") or [])))
                continue
            hedef["miktar"] = decimal(hedef["miktar"], "Miktar", Decimal("0")) + decimal(yeni["miktar"], "Miktar")
            hedef["talep_paylari"] = list(hedef["talep_paylari"]) + list(yeni.get("talep_paylari") or [])
        self._satir_listesini_yenile()

    def bagli_talepler(self):
        from satin_alma_talep_ui import SiparisTalepleriDialog

        if not self.siparis:
            messagebox.showinfo("Bağlı Talepler", "Sipariş henüz kaydedilmedi.", parent=self)
            return None
        return SiparisTalepleriDialog(self, self.siparis.id, self.siparis.siparis_no)

    def talepten_aktar(self):
        from database.satin_alma_talep_service import SatinAlmaTalepService
        from satin_alma_talep_ui import TalepAktarDialog

        if not self._alis_bekleyenleri_uygula():
            return
        dlg = TalepAktarDialog(self)
        self.wait_window(dlg)
        if not dlg.result:
            return
        mevcut: dict[int, Decimal] = {}
        for s in self.satirlar:
            for p in s.get("talep_paylari") or []:
                mevcut[int(p["talep_satiri_id"])] = mevcut.get(int(p["talep_satiri_id"]), Decimal("0")) + Decimal(
                    str(p["miktar"]))
        if self.siparis:
            onceki = SatinAlmaTalepService.siparis_paylari(self.siparis.id)
            for paylar in onceki.values():
                for p in paylar:
                    mevcut[int(p["talep_satiri_id"])] = mevcut.get(int(p["talep_satiri_id"]), Decimal("0")) - p["miktar"]
        cakisan = [sid for sid in dlg.result if mevcut.get(sid, Decimal("0")) > 0]
        if cakisan:
            messagebox.showwarning(
                "Talepten Aktar", "Seçilen talep satırlarının bir kısmı bu siparişe zaten eklenmiş (henüz kaydedilmemiş).",
                parent=self,
            )
            return
        try:
            hazir = SatinAlmaTalepService.siparis_satirlari_hazirla(dlg.result)
        except (ValueError, PermissionError) as hata:
            birim_hatasi_goster(self, hata) or messagebox.showerror("Talepten Aktar", str(hata), parent=self)
            return
        self.talep_satirlarini_ekle(hazir["satirlar"])

    def _genel_olustur(self, parent):
        """Üst kısım: 3 kısa panel (~41/29/30) — Tedarikçi ve Cari | Sipariş Bilgileri | Teslimat ve Organizasyon."""
        parent.columnconfigure(0, weight=41, uniform="alis_siparis_ust")
        parent.columnconfigure(1, weight=29, uniform="alis_siparis_ust")
        parent.columnconfigure(2, weight=30, uniform="alis_siparis_ust")
        parent.rowconfigure(0, weight=1)

        def _grid_panel(sutun, baslik):
            dis, ic = _tema_panel(parent, baslik)
            dis.grid(row=0, column=sutun, sticky="nsew", padx=(0 if sutun == 0 else 6, 0))
            ic.columnconfigure(0, weight=1, uniform=f"alis_siparis_ic{sutun}")
            ic.columnconfigure(1, weight=1, uniform=f"alis_siparis_ic{sutun}")
            return ic

        # 1) Tedarikçi ve Cari Hesap
        ic1 = _grid_panel(0, "Tedarikçi ve Cari Hesap")
        _tema_etiket(ic1, "Tedarikçi Adı (en az 2 harf yazın)").grid(row=0, column=0, columnspan=2, sticky="w")
        self.tedarikci_combo = ttk.Combobox(
            ic1, textvariable=self.tedarikci, values=list(self.tedarikci_map), state="normal",
        )
        self.tedarikci_combo.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self.tedarikci_combo.bind("<<ComboboxSelected>>", self._tedarikci_kart_uygula)
        self.tedarikci_combo.bind("<KeyRelease>", self._tedarikci_arama_filtrele)
        _tema_etiket(ic1, "Kod").grid(row=2, column=0, columnspan=2, sticky="w")
        self.girdiler["tedarikci_kodu"] = ttk.Entry(ic1, state="readonly")
        self.girdiler["tedarikci_kodu"].grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        _tema_etiket(ic1, "Mevcut Bakiye").grid(row=4, column=0, sticky="w")
        _tema_etiket(ic1, "Valör (gün)").grid(row=4, column=1, sticky="w", padx=(6, 0))
        self.girdiler["mevcut_bakiye"] = ttk.Entry(ic1, state="readonly")
        self.girdiler["mevcut_bakiye"].insert(0, "—")
        self.girdiler["mevcut_bakiye"].grid(row=5, column=0, sticky="ew", pady=(0, 4))
        self.girdiler["valor_gun"] = ttk.Entry(ic1)
        self.girdiler["valor_gun"].grid(row=5, column=1, sticky="ew", padx=(6, 0), pady=(0, 4))
        if self.siparis is not None and self.siparis.valor_gun is not None:
            self.girdiler["valor_gun"].insert(0, str(int(self.siparis.valor_gun)))
        _tema_etiket(ic1, "Sipariş dahil tahmini bakiye").grid(row=6, column=0, columnspan=2, sticky="w")
        self.girdiler["yeni_bakiye"] = ttk.Entry(ic1, state="readonly")
        self.girdiler["yeni_bakiye"].insert(0, "—")
        self.girdiler["yeni_bakiye"].grid(row=7, column=0, columnspan=2, sticky="ew")

        # 2) Sipariş Bilgileri
        ic2 = _grid_panel(1, "Sipariş Bilgileri")
        _tema_etiket(ic2, "Sipariş No").grid(row=0, column=0, columnspan=2, sticky="w")
        self.girdiler["siparis_no"] = ttk.Entry(ic2)
        siparis_no = self.siparis.siparis_no if self.siparis else AlisSiparisiService.siparis_no()
        self.girdiler["siparis_no"].insert(0, siparis_no)
        self.girdiler["siparis_no"].grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        if self.siparis:
            self.girdiler["siparis_no"].configure(state="readonly")
        _tema_etiket(ic2, "Sipariş Tarihi").grid(row=2, column=0, columnspan=2, sticky="w")
        self.girdiler["siparis_tarihi"] = ttk.Entry(ic2)
        siparis_tarihi = (
            tarih_goster(self.siparis.siparis_tarihi)
            if self.siparis
            else date.today().strftime("%d.%m.%Y")
        )
        self.girdiler["siparis_tarihi"].insert(0, siparis_tarihi)
        self.girdiler["siparis_tarihi"].grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self.girdiler["siparis_tarihi"].bind("<FocusOut>", self._termin_tarih_uygula)
        _tema_etiket(ic2, "Durum").grid(row=4, column=0, columnspan=2, sticky="w")
        durum_satiri = tk.Frame(ic2, bg=T_BEYAZ)
        durum_satiri.grid(row=5, column=0, columnspan=2, sticky="ew")
        self.durum = ttk.Combobox(
            durum_satiri,
            values=("TASLAK", "AÇIK", "KISMİ İRSALİYELİ", "İRSALİYELİ", "KISMİ FATURALI", "FATURALI", "İPTAL"),
            state="readonly",
            width=18,
        )
        self.durum.pack(side="left", fill="x", expand=True)
        self.durum.set(self.siparis.durum if self.siparis else "AÇIK")
        t_buton(durum_satiri, "Tanımla", self._durum_tanimla, rol="ikincil").pack(side="left", padx=(6, 0))

        # 3) Teslimat ve Organizasyon
        ic3 = _grid_panel(2, "Teslimat ve Organizasyon")
        _tema_etiket(ic3, "Termin Günü").grid(row=0, column=0, sticky="w")
        _tema_etiket(ic3, "Beklenen Teslim Tarihi").grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.girdiler["termin_gun"] = ttk.Entry(ic3)
        self.girdiler["termin_gun"].grid(row=1, column=0, sticky="ew", pady=(0, 4))
        self.girdiler["termin_gun"].bind("<KeyRelease>", self._termin_tarih_uygula)
        if self.siparis and self.siparis.siparis_tarihi and self.siparis.termin_tarihi:
            termin_gun = (self.siparis.termin_tarihi - self.siparis.siparis_tarihi).days
            self.girdiler["termin_gun"].insert(0, str(termin_gun))
        else:
            self.girdiler["termin_gun"].insert(0, "0")
        self.girdiler["termin_tarihi"] = ttk.Entry(ic3)
        termin_tarihi = (
            tarih_goster(self.siparis.termin_tarihi)
            if self.siparis
            else date.today().strftime("%d.%m.%Y")
        )
        self.girdiler["termin_tarihi"].insert(0, termin_tarihi)
        self.girdiler["termin_tarihi"].grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=(0, 4))
        _tema_etiket(ic3, "Şube").grid(row=2, column=0, columnspan=2, sticky="w")
        from sube_ui import sube_secim_hazirla

        self.sube, self._sube_map = sube_secim_hazirla(
            ic3, getattr(self.siparis, "sube_id", None) if self.siparis else None
        )
        self.sube.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        _tema_etiket(ic3, "Teslim Alınacak Depo").grid(row=4, column=0, columnspan=2, sticky="w")
        self.teslim_depo = ttk.Combobox(ic3, values=_depo_secenekleri(), state="readonly")
        self.teslim_depo.grid(row=5, column=0, columnspan=2, sticky="ew")
        self.teslim_depo.set((getattr(self.siparis, "teslim_depo", None) or "") if self.siparis else "")

    def _durum_tanimla(self):
        messagebox.showinfo(
            "Durum Tanımla",
            "Sipariş durum kataloğu şimdilik sabit durum değerleriyle yönetilir "
            "(TASLAK, AÇIK, KISMİ İRSALİYELİ, İRSALİYELİ, KISMİ FATURALI, FATURALI, İPTAL).\n\n"
            "İrsaliye / fatura işlendikçe durum otomatik güncellenir; özel durum tanımları ileride eklenecek.",
            parent=self,
        )

    def _valor_yaz(self, gun) -> None:
        widget = self.girdiler.get("valor_gun")
        if widget is None:
            return
        widget.delete(0, "end")
        if gun not in (None, ""):
            widget.insert(0, str(int(gun)))

    def _termin_tarih_uygula(self, _event=None):
        try:
            gun = self.girdiler["termin_gun"].get().strip()
            if not gun:
                return
            termin_gun = int(gun)
            tarih_metin = self.girdiler["siparis_tarihi"].get().strip()
            siparis_tarihi = (
                datetime.strptime(tarih_metin, "%d.%m.%Y").date() if tarih_metin else date.today()
            )
            yeni_tarih = siparis_tarihi + timedelta(days=termin_gun)
            self.girdiler["termin_tarihi"].delete(0, "end")
            self.girdiler["termin_tarihi"].insert(0, tarih_goster(yeni_tarih))
        except (KeyError, TypeError, ValueError):
            pass

    def _tedarikci_kart_uygula(self, _event=None, valor_yaz: bool = True):
        secili = self.tedarikci_map.get(self.tedarikci.get())
        if valor_yaz:
            # Valör varsayılanı: carinin alış vade günü (siparişte elle değiştirilebilir)
            self._valor_yaz(getattr(secili, "alis_vade_gunu", None) if secili else None)
        for alan, deger in (
            ("tedarikci_kodu", secili.cari_kodu if secili else ""),
        ):
            widget = self.girdiler.get(alan)
            if widget is None:
                continue
            widget.configure(state="normal")
            widget.delete(0, "end")
            widget.insert(0, deger)
            widget.configure(state="readonly")
        self._bakiye_guncelle()

    def _tedarikci_arama_filtrele(self, _event=None):
        sorgu = turkce_normalize(self.tedarikci.get().strip())
        if len(sorgu) < 2:
            self.tedarikci_combo.configure(values=())
            return
        eslesenler = [
            etiket
            for etiket, cari in self.tedarikci_map.items()
            if sorgu in turkce_normalize(cari.unvan or "") or sorgu in turkce_normalize(cari.cari_kodu or "")
        ]
        self.tedarikci_combo.configure(values=eslesenler)
        if eslesenler:
            try:
                self.tedarikci_combo.tk.call("ttk::combobox::Post", self.tedarikci_combo._w)
            except tk.TclError:
                pass

    def _readonly_yaz(self, alan, deger):
        widget = self.girdiler.get(alan)
        if widget is None:
            return
        widget.configure(state="normal")
        widget.delete(0, "end")
        widget.insert(0, deger)
        widget.configure(state="readonly")

    def _siparis_tutari(self) -> Decimal:
        """Sipariş genel toplamı (KDV dahil); satır tutarlarının toplamı."""
        return sum((self._satir_tutari(s) for s in self.satirlar), Decimal("0"))

    def kolon_ayarlari_ac(self):
        from fatura_satir_kolon_prefs import EKRAN_ALIS_SIPARIS, evrak_kolon_ayarlari_ac

        return evrak_kolon_ayarlari_ac(self, self.satir_tablosu, EKRAN_ALIS_SIPARIS, "Alış Siparişi")

    @staticmethod
    def _satir_hesap(s: dict) -> dict:
        """Satır matrahı / KDV — sipariş tutarıyla aynı motor."""
        from database.iskonto_hesap_service import satir_iskonto_hesapla

        return satir_iskonto_hesapla(
            miktar=s.get("miktar") or 0,
            brut_birim_fiyat=s.get("birim_alis_fiyati") or 0,
            iskonto1=s.get("iskonto_orani") or 0,
            iskonto2=s.get("iskonto_orani_2") or 0,
            iskonto3=s.get("iskonto_orani_3") or 0,
            kdv_orani=s.get("kdv_orani") or 0,
            kdv_dahil=bool(s.get("fiyat_kdv_dahil")),
        )

    def _satir_tutari(self, s: dict) -> Decimal:
        """Satır tutarı (KDV dahil): ardışık 3 iskonto — iskonto_hesap_service.satir_iskonto_hesapla."""
        try:
            h = self._satir_hesap(s)
            return h["iskonto_sonrasi_satir"] + h["kdv_tutari"]
        except (ImportError, ValueError):
            miktar = decimal(s.get("miktar") or 0, "Miktar", Decimal("0"))
            fiyat = decimal(s.get("birim_alis_fiyati") or 0, "Fiyat", Decimal("0"))
            isk = decimal(s.get("iskonto_orani") or 0, "İskonto", Decimal("0"))
            kdv_o = decimal(s.get("kdv_orani") or 0, "KDV", Decimal("0"))
            net = miktar * fiyat * (Decimal("1") - isk / Decimal("100"))
            return net + (net * kdv_o / Decimal("100"))

    def _bakiye_guncelle(self):
        from database.cari_service import CariService

        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        if not tedarikci:
            self.mevcut_borc = Decimal("0")
            self._readonly_yaz("mevcut_bakiye", "—")
            self._readonly_yaz("yeni_bakiye", "—")
            self._toplamlari_guncelle()
            return
        ozet = next(
            (o for o in CariService.listele(hizli=True) if o["cari"].id == tedarikci.id),
            None,
        )
        self.mevcut_borc = ozet["bakiye"] if ozet else Decimal("0")
        self._readonly_yaz("mevcut_bakiye", para_goster(self.mevcut_borc))
        self._toplamlari_guncelle()

    def _toplamlari_guncelle(self):
        siparis_tutari = self._siparis_tutari()
        odeme = sum(
            (decimal(o.get("tutar") or 0, "Ödeme", Decimal("0")) for o in self.odemeler),
            Decimal("0"),
        )
        brut = Decimal("0")
        iskonto = Decimal("0")
        ara = Decimal("0")
        kdv = Decimal("0")
        try:
            from database.iskonto_hesap_service import satir_iskonto_hesapla

            from database.fiyat_esas_service import fiyat_kdv_dahil_mi, haric_birim_fiyat

            for s in self.satirlar:
                fiyat = haric_birim_fiyat(
                    s.get("birim_alis_fiyati") or 0,
                    s.get("kdv_orani") or 0,
                    fiyat_kdv_dahil_mi(s),
                )
                h = satir_iskonto_hesapla(
                    miktar=s.get("miktar") or 0,
                    brut_birim_fiyat=fiyat,
                    iskonto1=s.get("iskonto_orani") or 0,
                    iskonto2=s.get("iskonto_orani_2") or 0,
                    iskonto3=s.get("iskonto_orani_3") or 0,
                    kdv_orani=s.get("kdv_orani") or 0,
                    kdv_dahil=False,
                )
                brut += h.get("brut_satir", Decimal("0"))
                iskonto += h.get("iskonto_tutari", Decimal("0"))
                ara += h.get("iskonto_sonrasi_satir", Decimal("0"))
                kdv += h.get("kdv_tutari", Decimal("0"))
        except (ImportError, ValueError, KeyError):
            pass
        if hasattr(self, "satir_ozet"):
            self.satir_ozet.configure(
                text=f"Sipariş tutarı: {para_goster(siparis_tutari)} | Ödeme: {para_goster(odeme)}"
            )
        for ad, metin in (
            ("_brut_lbl", f"Brüt: {para_goster(brut)}"),
            ("_iskonto_toplam_lbl", f"İskonto: {para_goster(iskonto)}"),
            ("_ara_lbl", f"Ara: {para_goster(ara)}"),
            ("_kdv_lbl", f"KDV: {para_goster(kdv)}"),
            ("_tutar_lbl", para_goster(siparis_tutari)),
            ("_baslik_tutar", f"Sipariş Tutarı: {para_goster(siparis_tutari)}"),
            ("_odeme_lbl", f"Ödeme / Avans: {para_goster(odeme)}"),
        ):
            widget = getattr(self, ad, None)
            if widget is not None:
                widget.configure(text=metin)
        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        if not tedarikci:
            self._readonly_yaz("yeni_bakiye", "—")
            return
        # Yeni bakiye = mevcut bakiye + siparişin faturalanmamış kısmı (− ödeme/avans)
        from alis_siparis_aktarim_ui import acik_siparis_orani

        acik = sum((self._satir_tutari(s) * acik_siparis_orani(s) for s in self.satirlar), Decimal("0"))
        yeni = self.mevcut_borc + acik - odeme
        self._readonly_yaz("yeni_bakiye", para_goster(yeni))

    @staticmethod
    def _iskonto_gosterim(s: dict) -> str:
        """isk1/isk2/isk3 → «%10 + %5 + %2»; iskonto yoksa «0»."""
        try:
            from database.iskonto_hesap_service import iskonto_goster_metin

            return iskonto_goster_metin(
                s.get("iskonto_orani") or 0, s.get("iskonto_orani_2") or 0, s.get("iskonto_orani_3") or 0,
                bos_goster="0",
            )
        except (ImportError, ValueError):
            return str(s.get("iskonto_orani", 0))

    def _satir_listesini_yenile(self):
        from fatura_satir_kolon_prefs import degerleri_sirala

        for item in self.satir_tablosu.get_children():
            self.satir_tablosu.delete(item)
        for sira, s in enumerate(self.satirlar):
            self.satir_tablosu.insert("", "end", iid=str(sira), values=degerleri_sirala(self.satir_tablosu, {
                "kod": s["urun_kodu"], "ad": s["urun_adi"], "aciklama": s.get("aciklama") or "",
                "miktar": s["miktar"], "birim": s["birim"],
                "fiyat": fiyat_birim_goster(s["birim_alis_fiyati"]) + (" dahil" if s.get("fiyat_kdv_dahil") else " +KDV"),
                "isk": self._iskonto_gosterim(s), "kdv": s.get("kdv_orani", 0),
                "tutar": para_goster(self._satir_tutari(s)),
                "irsaliye": s.get("irsaliyelenen_miktar") or 0, "fatura": s.get("faturalanan_miktar") or 0,
                "kalan_fatura": self._kalan_fatura_metni(s),
                **_satir_mali_metinler(s, self._satir_hesap),
            }))
        self._satir_ici_giris.tabloya_ekle()
        self._toplamlari_guncelle()
        _alis_arti_yenile(self)

    def _alis_yenile(self):
        self._satir_listesini_yenile()

    def _odeme_listesini_yenile(self):
        for item in self.odeme_tablosu.get_children():
            self.odeme_tablosu.delete(item)
        for sira, o in enumerate(self.odemeler):
            self.odeme_tablosu.insert("", "end", iid=str(sira), values=(
                tarih_goster(o["odeme_tarihi"]), para_goster(o["tutar"]),
                o["odeme_sekli"], o.get("hesap") or "",
            ))
        self._toplamlari_guncelle()

    def odeme_ekle(self):
        dialog = AlisSiparisOdemeDialog(self)
        self.wait_window(dialog)
        if dialog.result:
            self.odemeler.append(dialog.result)
            self._odeme_listesini_yenile()

    def odeme_sil(self):
        secim = self.odeme_tablosu.selection()
        if secim:
            self.odemeler.pop(int(secim[0]))
            self._odeme_listesini_yenile()

    def _doldur(self):
        s = self.siparis
        anahtar = _tedarikci_ekle(self.tedarikci_map, s.cari)
        self.tedarikci_combo["values"] = list(self.tedarikci_map)
        if anahtar:
            self.tedarikci.set(anahtar)
        self.girdiler["siparis_tarihi"].configure(state="normal")
        self.girdiler["siparis_tarihi"].delete(0, "end")
        self.girdiler["siparis_tarihi"].insert(0, tarih_goster(s.siparis_tarihi))
        self.girdiler["termin_tarihi"].delete(0, "end")
        self.girdiler["termin_tarihi"].insert(0, tarih_goster(s.termin_tarihi))
        self.girdiler["aciklama"].delete(0, "end")
        self.girdiler["aciklama"].insert(0, s.aciklama or "")
        if hasattr(self, "durum"):
            self.durum.set(s.durum or "AÇIK")
        self.satirlar.clear()
        self.odemeler.clear()
        from database.satin_alma_talep_service import SatinAlmaTalepService

        talep_paylari = SatinAlmaTalepService.siparis_paylari(s.id)
        from database import alis_siparis_aktarim_service as akt
        from database.database import get_session

        takip = akt.siparis_takibi(s.id)
        self._takip = takip["satirlar"]
        with get_session() as session:
            bagli = akt.siparis_baglari(session, [x.id for x in s.satirlar])
        self._sekmeler.tab(self._takip_paneli, state="normal")
        self._takip_paneli.doldur(s, takip)
        self._ilerleme_lbl.configure(text=f"Teslim: {takip['teslim_durumu']}  ·  Fatura: {takip['fatura_durumu']}")
        for satir in s.satirlar:
            t = self._takip.get(int(satir.id)) or {}
            islenen = max(t.get("siparis", Decimal("0")) - t.get("teslim_aktarilabilir", Decimal("0")),
                          satir.faturalanan_miktar or Decimal("0"))
            self.satirlar.append({
                "satir_id": int(satir.id),
                "bagli_belge": int(satir.id) in bagli or islenen > 0,
                "islenen_miktar": islenen,
                "talep_paylari": talep_paylari.get(int(satir.id), []),
                "urun_kodu": satir.urun_kodu, "urun_adi": satir.urun_adi,
                "aciklama": satir.aciklama or "", "miktar": satir.miktar, "birim": satir.birim,
                "birim_alis_fiyati": satir.birim_alis_fiyati,
                "iskonto_orani": satir.iskonto_orani,
                "iskonto_orani_2": getattr(satir, "iskonto_orani_2", 0) or 0,
                "iskonto_orani_3": getattr(satir, "iskonto_orani_3", 0) or 0,
                "kdv_orani": satir.kdv_orani,
                "fiyat_kdv_dahil": bool(getattr(satir, "fiyat_kdv_dahil", False)),
                "irsaliyelenen_miktar": satir.irsaliyelenen_miktar,
                "faturalanan_miktar": satir.faturalanan_miktar,
            })
        for odeme in s.odemeler:
            self.odemeler.append({
                "odeme_tarihi": odeme.odeme_tarihi, "tutar": odeme.tutar,
                "odeme_sekli": odeme.odeme_sekli, "hesap": odeme.hesap or "",
                "aciklama": odeme.aciklama or "",
            })
        self._tedarikci_kart_uygula(valor_yaz=False)
        # Valör: siparişte kayıtlı değer; yoksa carinin alış vade günü
        self._valor_yaz(s.valor_gun if s.valor_gun is not None else getattr(s.cari, "alis_vade_gunu", None))
        if hasattr(self, "teslim_depo"):
            self.teslim_depo.set(s.teslim_depo or "")
        self._satir_listesini_yenile()
        self._odeme_listesini_yenile()

    def _kalan_fatura_metni(self, s: dict) -> str:
        from database.alis_siparis_aktarim_service import miktar_metni

        try:
            miktar = decimal(s.get("miktar") or 0, "M", Decimal("0"))
            fat = decimal(s.get("faturalanan_miktar") or 0, "M", Decimal("0"))
        except ValueError:
            return ""
        return miktar_metni(max(Decimal("0"), miktar - fat))

    def _belge_ozeti(self):
        temel = super()._belge_ozeti()
        try:
            baslik = tuple(self.girdiler[a].get() for a in
                           ("siparis_tarihi", "termin_tarihi", "aciklama", "valor_gun"))
            baslik += (self.teslim_depo.get(), self.sube.get(), repr(self.odemeler))
        except (AttributeError, KeyError, tk.TclError):
            baslik = ()
        return temel + (baslik,)

    def _yeniden_yukle(self, siparis_id: int):
        guncel = AlisSiparisiService.getir(int(siparis_id))
        if guncel is None:
            return
        self.siparis = guncel
        no = self.girdiler["siparis_no"]
        no.configure(state="normal")
        no.delete(0, "end")
        no.insert(0, guncel.siparis_no)
        no.configure(state="readonly")
        self.girdiler["termin_gun"].delete(0, "end")
        self.girdiler["termin_gun"].insert(0, str((guncel.termin_tarihi - guncel.siparis_tarihi).days))
        for ad, sid in self._sube_map.items():
            if sid == guncel.sube_id:
                self.sube.set(ad)
                break
        self._doldur()
        self._ilk_ozet = self._belge_ozeti()

    def aktar(self, hedef: str):
        from alis_siparis_aktarim_ui import ISLEM, siparisten_aktar

        if getattr(self, "_alis_aktarim_suruyor", False) or not self._alis_bekleyenleri_uygula():
            return
        islem = ISLEM[hedef]
        if self.siparis is None or getattr(self, "_ilk_ozet", None) != self._belge_ozeti():
            mesaj = "Sipariş henüz kaydedilmedi." if self.siparis is None else "Siparişte kaydedilmemiş değişiklikler var."
            if not messagebox.askyesno(islem, f"{mesaj}\n«{islem}» için önce kaydedilmesi gerekir. Kaydedilsin mi?",
                                       parent=self):
                return
            if not self.kaydet(kapat=False):
                return
        if siparisten_aktar(self, self.siparis.id, hedef):
            self.result = True
        if self.winfo_exists():
            self._yeniden_yukle(self.siparis.id)

    def bagli_belgeleri_goster(self):
        from alis_siparis_aktarim_ui import bagli_belgeleri_goster

        if self.siparis is None:
            messagebox.showinfo("Bağlı Belgeler", "Sipariş henüz kaydedilmedi.", parent=self)
            return
        temiz = getattr(self, "_ilk_ozet", None) == self._belge_ozeti()
        if bagli_belgeleri_goster(self, self.siparis.id):
            self.result = True
        if temiz and self.winfo_exists():
            self._yeniden_yukle(self.siparis.id)

    def kaydet(self, kapat: bool = True):
        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        if not tedarikci:
            messagebox.showwarning("Eksik", "Tedarikçi seçin.", parent=self)
            return
        if not self._alis_bekleyenleri_uygula():
            return
        if not self.satirlar:
            messagebox.showwarning("Eksik", "En az bir satır ekleyin.", parent=self)
            return
        valor_metin = self.girdiler["valor_gun"].get().strip()
        try:
            valor_gun = int(valor_metin) if valor_metin else None
            if valor_gun is not None and valor_gun < 0:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Valör", "Valör gün sayısı 0 veya pozitif tam sayı olmalıdır.", parent=self)
            return
        try:
            veriler = {
                "valor_gun": valor_gun,
                "teslim_depo": self.teslim_depo.get().strip(),
                "durum": self.durum.get(),
                "siparis_no": self.girdiler["siparis_no"].get().strip(),
                "siparis_tarihi": datetime.strptime(self.girdiler["siparis_tarihi"].get(), "%d.%m.%Y").date(),
                "termin_tarihi": datetime.strptime(self.girdiler["termin_tarihi"].get(), "%d.%m.%Y").date(),
                "cari_id": tedarikci.id,
                "sube_id": self._sube_map.get(self.sube.get()),
                "aciklama": self.girdiler["aciklama"].get().strip() or None,
                "row_version": int(getattr(self.siparis, "row_version", 1) or 1) if self.siparis else None,
            }
            kayit = AlisSiparisiService.kaydet(
                veriler, self.satirlar, self.odemeler,
                self.siparis.id if self.siparis else None,
            )
        except ValueError as hata:
            birim_hatasi_goster(self, hata) or messagebox.showerror("Kayıt", str(hata), parent=self)
            return False
        self.result = True
        if kapat:
            self.destroy()
        else:
            self._yeniden_yukle(kayit.id)
        return True


from evrak_acilis import acilis_korumasi as _acilis_korumasi  # noqa: E402


class AlisIrsaliyesiDialog(_AlisSatirGirisi, tk.Toplevel):
    _fiyat_alani = "birim_fiyat"
    _uclu_iskonto = True
    _liste_komutu = "alis_irsaliyeleri_goster"
    _belge_adi = "Alış irsaliyesi"

    def _kayitli_belge(self):
        return self.result or self.irsaliye

    @_acilis_korumasi("Alış irsaliyesi", "irsaliye")
    def __init__(self, parent, irsaliye=None, siparis=None, cari=None, aktarim=None):
        super().__init__(parent)
        self.irsaliye = irsaliye
        self._aktarim_istegi = (aktarim or {}).get("istek")
        self.result = None
        self.title("SATIN ALMA İRSALİYESİ")
        self.geometry("1280x820")
        self.minsize(1000, 620)
        self.grab_set()
        from ui_pencere import pencere_os_krom_ac

        pencere_os_krom_ac(self)
        self.satirlar = []
        tedarikciler = list(AlisIrsaliyesiService.aktif_tedarikcileri())
        for belge in (irsaliye, siparis):
            if belge and belge.cari and belge.cari not in tedarikciler:
                tedarikciler.append(belge.cari)
        if cari and cari not in tedarikciler:
            tedarikciler.append(cari)
        self.tedarikci_map = {f"{c.cari_kodu} - {c.unvan}": c for c in tedarikciler}
        acik_siparisler = list(AlisIrsaliyesiService.acik_siparisler())
        if siparis and siparis.siparis_no not in {s.siparis_no for s in acik_siparisler}:
            acik_siparisler.append(siparis)
        if irsaliye and irsaliye.siparis and irsaliye.siparis.siparis_no not in {s.siparis_no for s in acik_siparisler}:
            acik_siparisler.append(irsaliye.siparis)
        self.siparis_map = {s.siparis_no: s for s in acik_siparisler}
        self.tedarikci = tk.StringVar()
        self.siparis_secimi = tk.StringVar()
        self.mevcut_borc = Decimal("0")
        self.sevk = {}

        _tema_hazirla(self)
        baslik = _tema_baslik(self, "SATIN ALMA İRSALİYESİ", irsaliye.irsaliye_no if irsaliye else "Yeni irsaliye")
        self._baslik_tutar = baslik["sag"]

        # Alt kısım önce pack edilir (pencere küçülünce de görünür kalsın)
        alt = tk.Frame(self, bg=T_ACIK_BG, padx=10, pady=8)
        alt.pack(side="bottom", fill="x")
        t_buton(alt, "Listeye Git", self.listeye_git, rol="ikincil").pack(side="left")
        t_buton(alt, "Kapat", self.destroy, rol="ikincil").pack(side="right")
        self._kaydet_btn = t_buton(alt, "Kaydet", self.kaydet, rol="vurgu")
        self._kaydet_btn.pack(side="right", padx=8)
        if irsaliye is not None and getattr(irsaliye, "durum", "") != "İPTAL":
            t_buton(alt, "İptal Et", self.evraki_iptal_et, rol="ikincil").pack(side="right", padx=8)
        elif irsaliye is not None and getattr(irsaliye, "durum", "") == "İPTAL":
            self._kaydet_btn.configure(state="disabled")

        toplam_seridi = tk.Frame(self, bg=T_LACIVERT, padx=14, pady=6)
        toplam_seridi.pack(side="bottom", fill="x")
        tk.Label(
            toplam_seridi, text="İRSALİYE TUTARI", bg=T_LACIVERT, fg=T_BEYAZ, font=t_font(10, "bold", self),
        ).pack(side="left")
        self._tutar_lbl = tk.Label(
            toplam_seridi, text="0,00 TL", bg=T_LACIVERT, fg=T_SARI, font=t_font(16, "bold", self),
        )
        self._tutar_lbl.pack(side="left", padx=12)

        ust = tk.Frame(self, bg=T_ACIK_BG)
        ust.pack(fill="x", padx=10, pady=(8, 4))
        ust.columnconfigure(0, weight=48, uniform="alis_irs_ust")
        ust.columnconfigure(1, weight=52, uniform="alis_irs_ust")
        ust.rowconfigure(0, weight=1)

        # ── SOL: irsaliye / tedarikçi / depo / sipariş ──
        sol_dis, sol = _tema_panel(ust, "İrsaliye ve Tedarikçi")
        sol_dis.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        sol.columnconfigure(0, weight=1, uniform="alis_irs_sol")
        sol.columnconfigure(1, weight=1, uniform="alis_irs_sol")

        _tema_etiket(sol, "İç İrsaliye No").grid(row=0, column=0, sticky="w")
        _tema_etiket(sol, "Tarih").grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.irsaliye_no_giris = ttk.Entry(sol)
        self.irsaliye_no_giris.insert(
            0, irsaliye.irsaliye_no if irsaliye else f"{AlisIrsaliyesiService.irsaliye_no()} (otomatik)",
        )
        self.irsaliye_no_giris.configure(state="readonly")
        self.irsaliye_no_giris.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        self.tarih = ttk.Entry(sol)
        self.tarih.insert(0, date.today().strftime("%d.%m.%Y"))
        self.tarih.grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=(0, 4))

        _tema_etiket(sol, "Tedarikçi (en az 2 harf yazın)").grid(row=2, column=0, columnspan=2, sticky="w")
        self.tedarikci_combo = ttk.Combobox(sol, textvariable=self.tedarikci, values=list(self.tedarikci_map))
        self.tedarikci_combo.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self.tedarikci_combo.bind("<<ComboboxSelected>>", self._tedarikci_secildi)
        self.tedarikci_combo.bind("<KeyRelease>", self._tedarikci_arama_filtrele)

        _tema_etiket(sol, "Bakiye").grid(row=4, column=0, sticky="w")
        _tema_etiket(sol, "Giriş Deposu").grid(row=4, column=1, sticky="w", padx=(6, 0))
        self.bakiye_giris = ttk.Entry(sol, state="readonly")
        self.bakiye_giris.grid(row=5, column=0, sticky="ew", pady=(0, 4))
        self.giris_depo = ttk.Combobox(sol, values=_depo_secenekleri(), state="readonly")
        self.giris_depo.grid(row=5, column=1, sticky="ew", padx=(6, 0), pady=(0, 4))

        _tema_etiket(sol, "Bağlı Alış Siparişi").grid(row=6, column=0, columnspan=2, sticky="w")
        siparis_satiri = tk.Frame(sol, bg=T_BEYAZ)
        siparis_satiri.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self.siparis_combo = ttk.Combobox(
            siparis_satiri, textvariable=self.siparis_secimi, values=list(self.siparis_map),
        )
        self.siparis_combo.pack(side="left", fill="x", expand=True)
        t_buton(siparis_satiri, "Siparişten Doldur", self.siparisten_doldur, rol="ara").pack(side="left", padx=(6, 0))
        t_buton(siparis_satiri, "Siparişi Aç", self.kaynak_siparisi_ac, rol="ikincil").pack(side="left", padx=(6, 0))

        _tema_etiket(sol, "Tedarikçi İrsaliye No").grid(row=8, column=0, sticky="w")
        _tema_etiket(sol, "Tedarikçi İrsaliye Tarihi").grid(row=8, column=1, sticky="w", padx=(6, 0))
        self.harici_no = ttk.Entry(sol)
        self.harici_no.grid(row=9, column=0, sticky="ew", pady=(0, 4))
        self.harici_tarih = ttk.Entry(sol)
        self.harici_tarih.grid(row=9, column=1, sticky="ew", padx=(6, 0), pady=(0, 4))

        _tema_etiket(sol, "Açıklama").grid(row=10, column=0, sticky="w")
        _tema_etiket(sol, "Şube").grid(row=10, column=1, sticky="w", padx=(6, 0))
        self.aciklama = ttk.Entry(sol)
        self.aciklama.grid(row=11, column=0, sticky="ew")
        from sube_ui import sube_secim_hazirla

        self.sube, self._sube_map = sube_secim_hazirla(
            sol, getattr(irsaliye, "sube_id", None) if irsaliye else getattr(siparis, "sube_id", None)
        )
        self.sube.grid(row=11, column=1, sticky="ew", padx=(6, 0))

        # ── SAĞ: Teslim Alma / Sevkiyat (12 alan) ──
        sag_dis, sag = _tema_panel(ust, "Teslim Alma / Sevkiyat")
        sag_dis.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        for kol in range(3):
            sag.columnconfigure(kol, weight=1, uniform="alis_irs_sag")

        def _sevk_alani(satir, kolon, etiket, alan, *, span=1, secenekler=None):
            _tema_etiket(sag, etiket).grid(
                row=satir, column=kolon, columnspan=span, sticky="w", padx=(0 if kolon == 0 else 6, 0),
            )
            if secenekler is not None:
                w = ttk.Combobox(sag, values=secenekler)
            else:
                w = ttk.Entry(sag)
            w.grid(
                row=satir + 1, column=kolon, columnspan=span, sticky="ew",
                padx=(0 if kolon == 0 else 6, 0), pady=(0, 4),
            )
            self.sevk[alan] = w
            return w

        _sevk_alani(0, 0, "Teslim Alma Adresi", "teslim_adresi", span=3)
        _sevk_alani(2, 0, "İl", "teslim_il")
        _sevk_alani(2, 1, "İlçe", "teslim_ilce")
        _sevk_alani(2, 2, "Planlanan Teslim Tarihi", "planlanan_teslim")
        _sevk_alani(4, 0, "Teslim Alacak Kişi", "teslim_kisi")
        _sevk_alani(4, 1, "Telefon", "teslim_telefon")
        _sevk_alani(4, 2, "Sevkiyat Yöntemi", "sevkiyat_yontemi", secenekler=SEVKIYAT_YONTEMLERI)
        _sevk_alani(6, 0, "Nakliyeci", "nakliyeci")
        _sevk_alani(6, 1, "Plaka", "arac_plaka")
        _sevk_alani(6, 2, "Şoför", "sofor_adi")
        _sevk_alani(8, 0, "Şoför Telefonu", "sofor_telefon")
        _sevk_alani(8, 1, "Takip No", "takip_no")
        tk.Label(
            sag, text="Sevkiyat bilgileri alış faturasında «Sevkiyat ve Teslimat Bilgileri» ile görüntülenir.",
            bg=T_BEYAZ, fg=T_IKINCIL, font=t_font(8, root=self), anchor="w", wraplength=420, justify="left",
        ).grid(row=10, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self._baslik_kaplari = [sol, sag]

        orta = ttk.LabelFrame(self, text="Ürün Satırları", padding=8)
        orta.pack(fill="both", expand=True, padx=10, pady=(4, 0))
        from fatura_satir_kolon_prefs import EKRAN_ALIS_IRSALIYE, evrak_kolonlari_kur

        tablo_alan = ttk.Frame(orta)
        tablo_alan.pack(fill="both", expand=True)
        self.satir_tablosu = ttk.Treeview(tablo_alan, show="headings", height=8)
        evrak_kolonlari_kur(self, self.satir_tablosu, EKRAN_ALIS_IRSALIYE)
        _satir_tablosu_kaydirma(tablo_alan, self.satir_tablosu)
        self._alis_girisi_kur()
        btn = ttk.Frame(orta)
        btn.pack(side="bottom", fill="x", pady=4, before=tablo_alan)
        ttk.Label(
            btn, text="Son satıra ürün kodu/adı yazın veya barkod okutun · F10 stok listesi",
            foreground="#627D98",
        ).pack(side="left")
        ttk.Button(btn, text="Satır Sil (Del)", command=self.satir_sil).pack(side="left", padx=6)
        ttk.Button(btn, text="Kolon Ayarları", command=self.kolon_ayarlari_ac).pack(side="left")

        if irsaliye:
            self._doldur()
        elif siparis:
            self.siparis_secimi.set(siparis.siparis_no)
            self.siparisten_doldur(aktarim["satirlar"] if aktarim else None)
        elif cari:
            anahtar = _tedarikci_ekle(self.tedarikci_map, cari)
            self.tedarikci_combo["values"] = list(self.tedarikci_map)
            if anahtar:
                self.tedarikci.set(anahtar)
                self._tedarikci_secildi()

    def kolon_ayarlari_ac(self):
        from fatura_satir_kolon_prefs import EKRAN_ALIS_IRSALIYE, evrak_kolon_ayarlari_ac

        return evrak_kolon_ayarlari_ac(self, self.satir_tablosu, EKRAN_ALIS_IRSALIYE, "Alış İrsaliyesi")

    @staticmethod
    def _satir_hesap(s: dict) -> dict:
        """Satır matrahı / KDV; ardışık 3 iskonto."""
        from database.iskonto_hesap_service import satir_iskonto_hesapla

        return satir_iskonto_hesapla(
            miktar=s.get("miktar") or 0,
            brut_birim_fiyat=s.get("birim_fiyat") or 0,
            iskonto1=s.get("iskonto_orani") or 0,
            iskonto2=s.get("iskonto_orani_2") or 0,
            iskonto3=s.get("iskonto_orani_3") or 0,
            kdv_orani=s.get("kdv_orani") or 0,
            kdv_dahil=bool(s.get("fiyat_kdv_dahil")),
        )

    def _satir_tutari(self, s: dict) -> Decimal:
        """Satır tutarı (KDV dahil)."""
        try:
            h = self._satir_hesap(s)
            return h["iskonto_sonrasi_satir"] + h["kdv_tutari"]
        except (ImportError, ValueError):
            return Decimal("0")

    def _yenile(self):
        from fatura_satir_kolon_prefs import degerleri_sirala

        for item in self.satir_tablosu.get_children():
            self.satir_tablosu.delete(item)
        toplam = Decimal("0")
        for sira, s in enumerate(self.satirlar):
            tutar = self._satir_tutari(s)
            toplam += tutar
            self.satir_tablosu.insert("", "end", iid=str(sira), values=degerleri_sirala(self.satir_tablosu, {
                "kod": s["urun_kodu"], "ad": s["urun_adi"], "aciklama": s.get("aciklama") or "",
                "miktar": s["miktar"], "birim": s["birim"],
                "fiyat": (
                    "Fiyat bekleniyor"
                    if s.get("fiyat_bekleniyor") or s.get("birim_fiyat") in (None, "")
                    else fiyat_birim_goster(s["birim_fiyat"]) + (" dahil" if s.get("fiyat_kdv_dahil") else " +KDV")
                ),
                "isk": AlisSiparisiDialog._iskonto_gosterim(s), "kdv": s.get("kdv_orani", 0), "tutar": para_goster(tutar),
                **_satir_mali_metinler(s, self._satir_hesap),
            }))
        self._satir_ici_giris.tabloya_ekle()
        for ad, metin in (("_tutar_lbl", para_goster(toplam)), ("_baslik_tutar", f"İrsaliye Tutarı: {para_goster(toplam)}")):
            widget = getattr(self, ad, None)
            if widget is not None:
                widget.configure(text=metin)

    def _tedarikci_secildi(self, _event=None):
        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        metin = "—"
        if tedarikci is not None:
            try:
                metin = para_goster(AlisIrsaliyesiService.mevcut_bakiye(tedarikci.id))
            except Exception:  # noqa: BLE001
                _LOG.exception("Tedarikçi bakiyesi okunamadı")
        self.bakiye_giris.configure(state="normal")
        self.bakiye_giris.delete(0, "end")
        self.bakiye_giris.insert(0, metin)
        self.bakiye_giris.configure(state="readonly")

    def _tedarikci_arama_filtrele(self, _event=None):
        sorgu = turkce_normalize(self.tedarikci.get().strip())
        if len(sorgu) < 2:
            self.tedarikci_combo.configure(values=())
            return
        eslesenler = [
            etiket
            for etiket, cari in self.tedarikci_map.items()
            if sorgu in turkce_normalize(cari.unvan or "") or sorgu in turkce_normalize(cari.cari_kodu or "")
        ]
        self.tedarikci_combo.configure(values=eslesenler)
        if eslesenler:
            try:
                self.tedarikci_combo.tk.call("ttk::combobox::Post", self.tedarikci_combo._w)
            except tk.TclError:
                pass

    def _sevk_oku(self) -> dict:
        """Teslim alma / sevkiyat alanlarını servis sözlüğüne çevirir (boş → None, tarihler date)."""
        veri = {}
        for alan, widget in self.sevk.items():
            metin = widget.get().strip()
            if alan == "planlanan_teslim":
                veri[alan] = _tarih_opsiyonel(metin, "Planlanan teslim tarihi")
            else:
                veri[alan] = metin or None
        return veri

    def _sevk_yaz(self, kaynak) -> None:
        for alan, widget in self.sevk.items():
            deger = getattr(kaynak, alan, None)
            widget.delete(0, "end")
            if deger is None:
                continue
            widget.insert(0, tarih_goster(deger) if hasattr(deger, "strftime") else str(deger))

    def _alis_yenile(self):
        self._yenile()

    def _siparis_coz(self):
        no = self.siparis_secimi.get().strip()
        if not no:
            return None
        siparis = self.siparis_map.get(no)
        if siparis:
            return siparis
        siparis = next(
            (s for s in AlisIrsaliyesiService.acik_siparisler() if s.siparis_no == no),
            None,
        )
        if siparis:
            self.siparis_map[siparis.siparis_no] = siparis
            self.siparis_combo["values"] = list(self.siparis_map)
        return siparis

    def kaynak_siparisi_ac(self):
        from alis_siparis_aktarim_ui import kaynak_siparisi_ac

        siparis = self._siparis_coz()
        baslik = siparis.id if siparis else getattr(self.irsaliye, "siparis_id", None)
        if kaynak_siparisi_ac(self, self.satirlar, baslik):
            self.result = True

    def siparisten_doldur(self, hazir=None):
        from database import alis_siparis_aktarim_service as akt

        siparis = self._siparis_coz()
        if not siparis:
            return
        if hazir is None:
            try:
                sonuc = akt.aktarim_adaylari(
                    siparis.id, "irsaliye",
                    kayitli_satirlar=list(self.irsaliye.satirlar) if self.irsaliye else ())
            except ValueError as hata:
                messagebox.showwarning("Siparişten Doldur", str(hata), parent=self)
                return
            if not sonuc["adaylar"]:
                messagebox.showinfo("Siparişten Doldur", sonuc["neden"], parent=self)
                return
            hazir = akt.hedef_satirlari(sonuc["adaylar"], "irsaliye")
        anahtar = _tedarikci_ekle(self.tedarikci_map, siparis.cari)
        self.tedarikci_combo["values"] = list(self.tedarikci_map)
        if anahtar:
            self.tedarikci.set(anahtar)
            self._tedarikci_secildi()
        if getattr(siparis, "teslim_depo", None) and not self.giris_depo.get():
            self.giris_depo.set(siparis.teslim_depo)
        if getattr(siparis, "aciklama", None) and not self.aciklama.get().strip():
            self.aciklama.insert(0, siparis.aciklama)
        if self.irsaliye is None:
            for ad, sid in self._sube_map.items():
                if sid == getattr(siparis, "sube_id", None):
                    self.sube.set(ad)
                    break
            if not self._aktarim_istegi:
                import uuid

                self._aktarim_istegi = uuid.uuid4().hex
        self.satirlar.clear()
        self.satirlar.extend(dict(s) for s in hazir)
        self._yenile()

    def _doldur(self):
        i = self.irsaliye
        anahtar = _tedarikci_ekle(self.tedarikci_map, i.cari)
        self.tedarikci_combo["values"] = list(self.tedarikci_map)
        if anahtar:
            self.tedarikci.set(anahtar)
        self._tedarikci_secildi()
        self.tarih.delete(0, "end")
        self.tarih.insert(0, tarih_goster(i.irsaliye_tarihi))
        self.aciklama.insert(0, i.aciklama or "")
        self.giris_depo.set(getattr(i, "giris_depo", None) or "")
        self.harici_no.delete(0, "end")
        self.harici_no.insert(0, getattr(i, "harici_irsaliye_no", None) or "")
        self.harici_tarih.delete(0, "end")
        if getattr(i, "harici_irsaliye_tarihi", None):
            self.harici_tarih.insert(0, tarih_goster(i.harici_irsaliye_tarihi))
        self._sevk_yaz(i)
        if i.siparis:
            self.siparis_map[i.siparis.siparis_no] = i.siparis
            self.siparis_combo["values"] = list(self.siparis_map)
            self.siparis_secimi.set(i.siparis.siparis_no)
        from database.alis_siparis_aktarim_service import irsaliye_baglari
        from database.database import get_session

        with get_session() as session:
            bagli = irsaliye_baglari(session, [x.id for x in i.satirlar])
        for satir in i.satirlar:
            self.satirlar.append({
                "satir_id": int(satir.id),
                "bagli_belge": int(satir.id) in bagli,
                "hizmet_id": getattr(satir, "hizmet_id", None),
                "hizmet_satiri": bool(getattr(satir, "hizmet_satiri", False)),
                "siparis_satiri_id": satir.siparis_satiri_id,
                "urun_kodu": satir.urun_kodu, "urun_adi": satir.urun_adi,
                "aciklama": satir.aciklama or "", "miktar": satir.miktar, "birim": satir.birim,
                "birim_fiyat": None if getattr(satir, "fiyat_bekleniyor", False) else satir.birim_fiyat,
                "fiyat_bekleniyor": bool(getattr(satir, "fiyat_bekleniyor", False)),
                "iskonto_orani": satir.iskonto_orani,
                "iskonto_orani_2": getattr(satir, "iskonto_orani_2", 0) or 0,
                "iskonto_orani_3": getattr(satir, "iskonto_orani_3", 0) or 0,
                "kdv_orani": satir.kdv_orani,
                "fiyat_kdv_dahil": bool(getattr(satir, "fiyat_kdv_dahil", False)),
            })
        self._yenile()

    def kaydet(self):
        if getattr(self, "_kaydediliyor", False) or not self.winfo_exists():
            return
        if self.irsaliye is not None and getattr(self.irsaliye, "durum", "") == "İPTAL":
            messagebox.showinfo("İptal", "İptal edilmiş irsaliye kaydedilemez.", parent=self)
            return
        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        if not tedarikci:
            messagebox.showwarning("Eksik", "Tedarikçi seçin.", parent=self)
            return
        if not self._alis_bekleyenleri_uygula():
            return
        siparis = self._siparis_coz()
        siparis_id = siparis.id if siparis else (self.irsaliye.siparis_id if self.irsaliye else None)
        try:
            veriler = {
                "irsaliye_tarihi": datetime.strptime(self.tarih.get(), "%d.%m.%Y").date(),
                "cari_id": tedarikci.id,
                "sube_id": self._sube_map.get(self.sube.get()),
                "siparis_id": siparis_id,
                "aciklama": self.aciklama.get().strip() or None,
                "ayrintili_notlar": None,
                "giris_depo": self.giris_depo.get().strip() or None,
                "harici_irsaliye_no": self.harici_no.get().strip() or None,
                "harici_irsaliye_tarihi": _tarih_opsiyonel(self.harici_tarih.get(), "Tedarikçi irsaliye tarihi"),
                "row_version": int(getattr(self.irsaliye, "row_version", 1) or 1)
                if self.irsaliye
                else None,
            }
            veriler.update(self._sevk_oku())
            if self.irsaliye is None and self._aktarim_istegi:
                veriler["aktarim_istegi"] = self._aktarim_istegi
            self._kaydediliyor = True
            AlisIrsaliyesiService.kaydet(
                veriler,
                self.satirlar,
                self.irsaliye.id if self.irsaliye else None,
            )
        except ValueError as hata:
            self._kaydediliyor = False
            birim_hatasi_goster(self, hata) or messagebox.showerror("Kayıt", str(hata), parent=self)
            return
        except Exception:
            self._kaydediliyor = False
            raise
        self.result = True
        self.destroy()

    def evraki_iptal_et(self):
        """Belgeyi iptal eder. Satır Sil yalnız ürün satırını kaldırır."""
        if not self.irsaliye or not getattr(self.irsaliye, "id", None):
            messagebox.showinfo("İptal", "Kayıtlı irsaliye yok.", parent=self)
            return
        if getattr(self.irsaliye, "durum", "") == "İPTAL":
            messagebox.showinfo("İptal", f"{self.irsaliye.irsaliye_no} zaten iptal.", parent=self)
            return
        if not messagebox.askyesno(
            "İptal Et",
            f"{self.irsaliye.irsaliye_no} iptal edilsin mi?\n\n"
            "Belge silinmez; durumu İPTAL olur ve işlem kaydı kalır.\n"
            "Faturalanmamış ve tüketilmemiş stok girişi bir kez geri alınır.\n"
            "Satır Sil yalnız ürün satırını kaldırır; bu işlem belgenin tamamını iptal eder.",
            parent=self,
        ):
            return
        try:
            AlisIrsaliyesiService.iptal_et(int(self.irsaliye.id))
        except ValueError as hata:
            messagebox.showerror("İptal", str(hata), parent=self)
            return
        self.result = True
        self.destroy()


SEVKIYAT_ALAN_ETIKETLERI = (
    ("teslim_adresi", "Teslim Alma Adresi"),
    ("teslim_il", "İl"),
    ("teslim_ilce", "İlçe"),
    ("planlanan_teslim", "Planlanan Teslim Tarihi"),
    ("teslim_kisi", "Teslim Alacak Kişi"),
    ("teslim_telefon", "Telefon"),
    ("sevkiyat_yontemi", "Sevkiyat Yöntemi"),
    ("nakliyeci", "Nakliyeci"),
    ("arac_plaka", "Plaka"),
    ("sofor_adi", "Şoför"),
    ("sofor_telefon", "Şoför Telefonu"),
    ("takip_no", "Takip No"),
)


class SevkiyatBilgiDialog(tk.Toplevel):
    """Alış faturası için sevkiyat/teslimat bilgileri.

    Bağlı irsaliye varsa alanlar irsaliyeden gelir ve salt okunurdur; yoksa elle girilebilir.
    «Uygula» yalnızca sözlüğü (result) döndürür; stok/hareket üretmez.
    """

    def __init__(self, parent, irsaliye=None, mevcut: dict | None = None):
        super().__init__(parent)
        self.result: dict | None = None
        self._salt_okunur = irsaliye is not None
        self.title("Sevkiyat ve Teslimat Bilgileri")
        self.transient(parent)
        self.resizable(False, False)
        try:
            self.configure(bg=T_ACIK_BG)
        except tk.TclError:
            pass
        self.grab_set()

        kaynak = {}
        if irsaliye is not None:
            kaynak = {a: getattr(irsaliye, a, None) for a, _e in SEVKIYAT_ALAN_ETIKETLERI}
        elif mevcut:
            kaynak = dict(mevcut)

        baslik = "Bağlı irsaliyeden (salt okunur)" if irsaliye is not None else "Elle giriş (bağlı irsaliye yok)"
        tk.Label(
            self, text=baslik, bg=T_LACIVERT, fg=T_SARI, font=t_font(11, "bold", self), anchor="w", padx=12, pady=8,
        ).pack(fill="x")
        govde = tk.Frame(self, bg=T_BEYAZ, padx=14, pady=10)
        govde.pack(fill="both", expand=True)
        govde.columnconfigure(1, weight=1)
        self.alanlar = {}
        for sira, (alan, etiket) in enumerate(SEVKIYAT_ALAN_ETIKETLERI):
            _tema_etiket(govde, etiket).grid(row=sira, column=0, sticky="w", pady=3, padx=(0, 10))
            w = ttk.Entry(govde, width=46)
            deger = kaynak.get(alan)
            if deger is not None:
                w.insert(0, tarih_goster(deger) if hasattr(deger, "strftime") else str(deger))
            if self._salt_okunur:
                w.configure(state="readonly")
            w.grid(row=sira, column=1, sticky="ew", pady=3)
            self.alanlar[alan] = w
        alt = tk.Frame(self, bg=T_ACIK_BG, padx=12, pady=8)
        alt.pack(fill="x")
        t_buton(alt, "Vazgeç", self.destroy, rol="ikincil").pack(side="right")
        t_buton(alt, "Uygula", self._uygula, rol="vurgu").pack(side="right", padx=8)
        try:
            from ui_pencere import popup_ortala

            popup_ortala(self, parent, genislik=560, yukseklik=520)
        except Exception:  # noqa: BLE001
            pass

    def _uygula(self):
        veri = {}
        try:
            for alan, w in self.alanlar.items():
                metin = w.get().strip()
                veri[alan] = _tarih_opsiyonel(metin, "Planlanan teslim tarihi") if alan == "planlanan_teslim" else (metin or None)
        except ValueError as hata:
            messagebox.showwarning("Sevkiyat", str(hata), parent=self)
            return
        self.result = veri
        self.destroy()


from evrak_acilis import acilis_korumasi as _acilis_korumasi  # noqa: E402


class AlisFaturasiDialog(tk.Toplevel):
    """Satış faturası kartına denk, satın alma (alış) faturası kartı."""

    _print_belge_turu = ALIS_BELGE_BASLIGI
    _print_belge_no_etiketi = "Kayıt No"
    _print_ters_renk = True
    _hizli_stok_kaynak = "Alış Faturası – Hızlı Stok Oluşturma"

    @_acilis_korumasi("Alış faturası", "fatura")
    def __init__(self, parent, fatura=None, siparis=None, irsaliye=None, cari=None, cari_ac=None, aktarim=None):
        super().__init__(parent)
        self.fatura = fatura
        self._aktarim_istegi = (aktarim or {}).get("istek")
        self.kaynak_siparis = siparis
        self.kaynak_irsaliye = irsaliye
        self.cari_ac = cari_ac
        self.result = None
        # «Sevkiyat ve Teslimat Bilgileri» taslağı (henüz faturaya kalıcı yazılmaz)
        self._sevkiyat_kopya: dict | None = None
        self._fatura_form_kirli = False
        self._fatura_yukleniyor = True
        self.title("Alış Fatura Kartı")
        from ui_pencere import belge_penceresini_hazirla, pencere_os_krom_ac

        # maximize=False: widget'lar zoomed pencerede kurulursa her pack pahalı layout tetikler
        belge_penceresini_hazirla(
            self,
            min_genislik=900,
            min_yukseklik=520,
            varsayilan_genislik=1200,
            varsayilan_yukseklik=720,
            maximize=False,
        )
        self.grab_set()
        # transient/grab sonrası Windows —/□ düğmeleri: kromu yeniden aç
        pencere_os_krom_ac(self)
        self.after_idle(lambda: pencere_os_krom_ac(self) if self.winfo_exists() else None)
        self.satirlar = []
        self.odemeler = []
        self.mevcut_borc = Decimal("0")

        # İlk boyamada tüm tedarikçi listesini bekletme — açık belge/cari hemen, kalanı idle
        self.tedarikci_map: dict = {}
        for belge in (fatura, siparis, irsaliye):
            if belge and getattr(belge, "cari", None) is not None:
                _tedarikci_ekle(self.tedarikci_map, belge.cari)
        if cari is not None:
            _tedarikci_ekle(self.tedarikci_map, cari)
        self.girdiler = {}
        self._cari_ozet = {"bakiye": Decimal("0"), "ortalama_vade": None}

        try:
            ftema.stil_uygula(root=self)
        except Exception:
            pass
        try:
            self.configure(bg=ftema.ACIK_BG)
        except tk.TclError:
            pass
        self._alis_stilleri_kur()
        self._alis_toolbar_kur()
        self.bind("<F1>", self._f1_kaydet)
        self.bind("<F3>", self._f3_fatura_listesi)
        self.bind_all("<F1>", self._f1_kaydet)
        self.bind("<Escape>", self._alis_escape)
        self.protocol("WM_DELETE_WINDOW", self.kapat_istegi)
        self.bind("<KeyRelease>", self._form_tus_degisti, add="+")
        self.bind("<<ComboboxSelected>>", self._form_degisti, add="+")
        from kapatma_detay_ui import OdemeKapatmaBilgisi

        self._odeme_kapatma_bilgisi = OdemeKapatmaBilgisi(
            self,
            fatura_turu="ALIS",
            fatura_id_getir=lambda: getattr(self.fatura, "id", None) if self.fatura else None,
        )
        if not fatura:  # kayıtlı faturada _faturayi_doldur yeniler
            self._odeme_kapatma_bilgisi.yenile()

        # Orta alan: kaydırma canvas yok — ürün satırları kalan yüksekliği doldurur,
        # alt toplam sticky bandda her zaman görünür kalır (talimat 2026-11-04).
        kaydirma_alani = ttk.Frame(self, padding=(6, 4))
        self._kaydirma_alani = kaydirma_alani
        self.canvas = None
        self.icerik = kaydirma_alani

        self._ust_paneller_olustur()
        self._doviz_cerceve = ttk.LabelFrame(
            self.icerik, text="Döviz / Kur", padding=6, style="AlisUst.TLabelframe"
        )
        self._doviz_fiyat_alani = "birim_fiyat"
        doviz_paneli_kur(self, self._doviz_cerceve)
        satir_sayfasi = ttk.LabelFrame(
            self.icerik, text="ÜRÜN SATIRLARI", padding=8, style="AlisUst.TLabelframe"
        )
        satir_sayfasi.pack(fill="both", expand=True, pady=4)
        self._satir_sayfasi = satir_sayfasi
        self._satir_olustur(satir_sayfasi)
        from evrak_baslik_gezinme import baslik_gezinme_kur

        baslik_gezinme_kur(
            self, [self._fatura_ust_panel, self._doviz_cerceve], son_hedef=self._satir_ici_giris.odakla
        )
        self._alis_scroll_alt = None

        from database.kapatma_izleme_service import tek_okuma_kapsami

        self._alis_acilis_suruyor = True
        with tek_okuma_kapsami():
            if fatura:
                self._faturayi_doldur()
            elif irsaliye:
                self._irsaliyeyi_doldur(irsaliye)
            elif siparis:
                self._siparis_yukle(siparis, aktarim=aktarim)
            elif cari:
                self._tedarikci_sec(cari)
                if self.tedarikci.get():
                    self._bakiye_guncelle()
            self.vade_tarih_degisti()
            self._toplamlari_guncelle()
        self._alis_acilis_suruyor = False
        self._alis_sticky_footer_kur()
        self._doviz_gorunumu_guncelle()
        self._toolbar_guncelle()
        ftema.renkleri_tersle(self, haric=[self._alis_toolbar["rozet"]])
        self._fatura_yukleniyor = False
        self._fatura_form_kirli = False
        self.after(80, self._tedarikci_haritasini_doldur)
        try:
            # Kimliği sakla: pencere kapanırken bekleyen iş iptal edilir (destroy ortasında
            # state/footer kurulumu çalışırsa Tk "ButtonProc called on an invalid HWND" ile düşer).
            self._acilis_idle_id = self.after_idle(self._alis_acilis_sonrasi)
        except tk.TclError:
            pass

    def _alis_kayit_no_ata(self) -> None:
        """Yeni belgede kayıt no'yu ilk boyamadan sonra üretir."""
        if not self.winfo_exists() or self.fatura is not None:
            return
        e = self.girdiler.get("fatura_no")
        if e is None:
            return
        try:
            k = getattr(self, "_fatura_no_kontrol", None)
            if k is None:
                return
            no = k.acilis()
            if not self.winfo_exists() or self.fatura is not None:
                return
            if k.elle:
                return
            k.goster(no)
        except Exception:
            _LOG.exception("Alış fatura no atanamadı")

    def _tedarikci_haritasini_doldur(self) -> None:
        """Aktif tedarikçileri ilk boyamadan sonra haritaya ekler (açılış hızı)."""
        if not self.winfo_exists():
            return
        try:
            for c in AlisFaturasiService.aktif_tedarikcileri():
                _tedarikci_ekle(self.tedarikci_map, c)
        except Exception:
            _LOG.exception("Tedarikçi haritası doldurulamadı")

    def _tooltip_bagla(self, widget, metin: str):
        tip = {"win": None}

        def _goster(_e=None):
            if tip["win"] is not None:
                return
            try:
                x = widget.winfo_rootx() + 8
                y = widget.winfo_rooty() + widget.winfo_height() + 4
            except tk.TclError:
                return
            win = tk.Toplevel(widget)
            win.wm_overrideredirect(True)
            win.wm_geometry(f"+{x}+{y}")
            tk.Label(
                win,
                text=metin,
                bg="#fff8dc",
                fg="#1a1a1a",
                relief="solid",
                bd=1,
                padx=6,
                pady=3,
                font=("Segoe UI", 9),
            ).pack()
            tip["win"] = win

        def _gizle(_e=None):
            win = tip["win"]
            tip["win"] = None
            if win is not None:
                try:
                    win.destroy()
                except tk.TclError:
                    pass

        widget.bind("<Enter>", _goster)
        widget.bind("<Leave>", _gizle)

    def _alis_sticky_footer_kur(self):
        """Üst araç çubuğu + orta ürün alanı + alt toplam bandı (kaydırmadan görünür)."""
        from ui_pencere import sticky_footer_layout, calisma_alani

        footer = getattr(self, "_alis_toplam_cerceve", None)
        alt = getattr(self, "_alis_sticky_alt", None)
        if footer is None or alt is None:
            return
        try:
            if footer.winfo_manager():
                footer.pack_forget()
        except tk.TclError as exc:
            _LOG.warning("Alış toplam paneli pack_forget: %s", exc)
        try:
            footer.pack(fill="x", padx=6, pady=(2, 2))
        except tk.TclError as exc:
            _LOG.exception("Alış toplam paneli pack başarısız: %s", exc)
            raise
        sticky_footer_layout(
            self,
            ust=getattr(self, "_alis_ust_butonlar", None),
            orta=getattr(self, "_kaydirma_alani", None),
            alt=alt,
        )
        # Ödeme kapatma şeridi en alta (sticky alt zaten bottom; sonraki bottom onun altına iner)
        okb = getattr(self, "_odeme_kapatma_bilgisi", None)
        if okb is not None:
            try:
                if okb.winfo_manager():
                    okb.pack_forget()
            except tk.TclError as exc:
                _LOG.warning("Ödeme kapatma şeridi pack_forget: %s", exc)
            try:
                okb.pack(side="bottom", fill="x", padx=10, pady=(0, 4))
            except tk.TclError as exc:
                _LOG.exception("Ödeme kapatma şeridi pack: %s", exc)
                raise
        try:
            _, _, _, ah = calisma_alani(self)
            if hasattr(self, "satir_tablosu"):
                self.satir_tablosu.configure(height=8 if ah < 800 else 12)
            if hasattr(self, "odeme_tablosu"):
                self.odeme_tablosu.configure(height=2 if ah < 800 else 3)
            if hasattr(self, "ayrintili_notlar"):
                self.ayrintili_notlar.configure(height=2 if ah < 800 else 3)
        except Exception as exc:
            _LOG.warning("Alış sticky yükseklik ayarı: %s", exc)
        try:
            from ui_pencere import pencere_os_krom_ac

            pencere_os_krom_ac(self)
        except Exception as exc:
            _LOG.warning("Alış pencere krom: %s", exc)

    def _alis_acilis_sonrasi(self) -> None:
        """Zoom sonrası sticky band ve ürün alanı yüksekliğini yenile."""
        self._acilis_idle_id = None
        if getattr(self, "_alis_kapaniyor", False):
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            self.state("zoomed")
        except tk.TclError:
            pass
        try:
            self._alis_sticky_footer_kur()
        except Exception:
            pass

    def _fare_tekerlegi(self, event):
        canvas = getattr(self, "canvas", None)
        if canvas is None:
            return
        try:
            canvas.yview_scroll(-int(event.delta / 120), "units")
        except tk.TclError:
            pass

    def _f1_kaydet(self, _event=None):
        """F1 = Kaydet (alan odaktayken de)."""
        try:
            if not self.winfo_exists():
                return
            odak = self.focus_get()
            if odak is None:
                return
            # Bu diyaloğun parçası değilse yok say
            w = odak
            while w is not None:
                if w == self:
                    self.kaydet()
                    return "break"
                w = w.master if hasattr(w, "master") else None
        except tk.TclError:
            return
        return "break"

    def _f3_fatura_listesi(self, _event=None):
        self._fatura_listesini_ac()
        return "break"

    def _fatura_listesini_ac(self):
        from fatura_liste_pencere import DOC_ALIS, fatura_listesi_ac

        fatura_listesi_ac(self, document_type=DOC_ALIS)

    def _alis_onizleme_ac(self):
        """Geçici PDF önizleme — kalıcı kayıt yok."""
        try:
            if hasattr(self, "_toplamlari_guncelle"):
                self._toplamlari_guncelle()
            from invoice_print.service import InvoicePrintService

            InvoicePrintService.open_pdf_preview(kart=self)
        except ValueError as hata:
            messagebox.showerror("Ön İzleme", str(hata), parent=self)
        except Exception as hata:
            messagebox.showerror(
                "Ön İzleme",
                f"PDF önizleme oluşturulamadı:\n{hata}",
                parent=self,
            )

    def _alis_pdf_kaydet(self):
        """Kalıcı PDF kaydı (kullanıcı klasör seçer)."""
        from pathlib import Path
        from tkinter import filedialog

        from invoice_print.pdf_service import render_invoice_to_pdf, safe_pdf_filename
        from invoice_print.service import InvoicePrintService
        from invoice_print.settings import load_print_settings, save_print_settings

        try:
            if hasattr(self, "_toplamlari_guncelle"):
                self._toplamlari_guncelle()
            vm = InvoicePrintService.build_from_kart(self)
        except ValueError as exc:
            messagebox.showerror("PDF", str(exc), parent=self)
            return
        ayar = load_print_settings()
        baslangic = ayar.get("son_pdf_klasoru") or str(Path.home() / "Documents")
        yol = filedialog.asksaveasfilename(
            parent=self,
            title="PDF Kaydet",
            initialdir=baslangic,
            initialfile=safe_pdf_filename(vm),
            defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")],
        )
        if not yol:
            return
        try:
            render_invoice_to_pdf(vm, Path(yol))
            ayar["son_pdf_klasoru"] = str(Path(yol).parent)
            save_print_settings(ayar)
            messagebox.showinfo("PDF", f"PDF kaydedildi:\n{yol}", parent=self)
        except ValueError as exc:
            messagebox.showerror("PDF", str(exc), parent=self)

    def _fatura_kirli_mi(self) -> bool:
        if self._alis_kilitli():
            return False
        if getattr(self, "_fatura_form_kirli", False):
            return True
        if self.fatura is None:
            return bool(self.satirlar) or bool((self.tedarikci.get() or "").strip())
        return False

    def _kaydet_kapatmadan(self, *, kapatirken: bool = False) -> bool:
        """Kaydet; destroy yok. kapatirken=True ise UI yenilemeyi atlar (çıkış yolu)."""
        if getattr(self, "_kaydet_isleniyor", False):
            return False
        if self._kilit_uyar():
            return False
        self._kaydet_isleniyor = True
        try:
            self._alis_editorleri_uygula()
            tedarikci = self.tedarikci_map.get(self.tedarikci.get())
            if not tedarikci:
                raise ValueError("Aktif bir tedarikçi seçin.")
            if not self.satirlar:
                raise ValueError("En az bir fatura satırı ekleyin.")
            satirlar_hesap = [
                {
                    **dict(s),
                    "birim_fiyat": s.get("birim_alis_fiyati", s.get("birim_fiyat", 0)),
                }
                for s in self.satirlar
            ]
            satir_genel = AlisFaturasiService.toplam(satirlar_hesap)["genel_toplam"]
            self._alis_satir_brut = satir_genel
            self._alis_net_toplam = satir_genel
            fatura_tarihi = datetime.strptime(self.girdiler["fatura_tarihi"].get(), "%d.%m.%Y").date()
            vade_tarihi = datetime.strptime(self.girdiler["vade_tarihi"].get(), "%d.%m.%Y").date()
            from ui_islem_saati import saat_alani_degeri

            islem_saati = saat_alani_degeri(self.girdiler["islem_saati"])
            satirlar = []
            for satir in self.satirlar:
                veri = dict(satir)
                if not veri.get("lot_no") and not veri.get("konsinye_teslim_satiri_id") \
                        and not veri.get("hizmet_satiri"):
                    veri["lot_no"] = StokService.otomatik_lot_no(tedarikci.unvan, fatura_tarihi)
                veri["birim_fiyat"] = veri.get("birim_fiyat", veri.get("birim_alis_fiyati", 0))
                if veri.get("birim_fiyat_doviz") in (None, "", 0, "0"):
                    pb = getattr(self, "_doviz_para_birimi", None)
                    if pb and (pb.get() or "TRY").upper() != "TRY":
                        veri["birim_fiyat_doviz"] = veri["birim_fiyat"]
                satirlar.append(veri)
            odeme_tutari = sum((decimal(o["tutar"], "Ödeme") for o in self.odemeler), Decimal("0"))
            ilk_odeme = self.odemeler[0] if self.odemeler else {}
            if not self.odemeler and self.fatura is not None:
                mevcut_odeme = Decimal(str(getattr(self.fatura, "odeme_tutari", 0) or 0))
                mevcut_hesap = (getattr(self.fatura, "odeme_hesabi", None) or "").strip()
                if mevcut_odeme > 0 and mevcut_hesap:
                    odeme_tutari = mevcut_odeme
                    ilk_odeme = {
                        "odeme_sekli": getattr(self.fatura, "odeme_sekli", None),
                        "hesap": mevcut_hesap,
                    }
            if odeme_tutari > 0 and not (ilk_odeme.get("hesap") or "").strip():
                raise ValueError(
                    "Ödeme satırında kasa/banka hesabı seçin. "
                    "Ödeme eklemediyseniz satırı silip yeniden kaydedin."
                )
            siparis_id = self.kaynak_siparis.id if self.kaynak_siparis else (
                self.fatura.siparis_id if self.fatura else None
            )
            irsaliye_id = self.kaynak_irsaliye.id if self.kaynak_irsaliye else (
                self.fatura.irsaliye_id if self.fatura else None
            )
            if not siparis_id and self.kaynak_irsaliye and self.kaynak_irsaliye.siparis_id:
                siparis_id = self.kaynak_irsaliye.siparis_id
            yazilan_siparis = self.siparis_no.get().strip()
            yazilan_irsaliye = self.irsaliye_no.get().strip()
            if yazilan_siparis and not siparis_id:
                eslesen = next(
                    (s for s in AlisFaturasiService.acik_siparisler() if s.siparis_no == yazilan_siparis),
                    None,
                )
                if not eslesen:
                    raise ValueError("Yazılan sipariş numarası bulunamadı.")
                if eslesen.cari_id != tedarikci.id:
                    raise ValueError("Sipariş numarası seçilen tedarikçiye ait değil.")
                siparis_id = eslesen.id
            if yazilan_irsaliye and not irsaliye_id:
                eslesen = next(
                    (i for i in AlisFaturasiService.acik_irsaliyeler() if i.irsaliye_no == yazilan_irsaliye),
                    None,
                )
                if not eslesen:
                    raise ValueError("Yazılan irsaliye numarası bulunamadı.")
                if eslesen.cari_id != tedarikci.id:
                    raise ValueError("İrsaliye numarası seçilen tedarikçiye ait değil.")
                irsaliye_id = eslesen.id
            notlar = self.ayrintili_notlar.get("1.0", "end").strip()
            aciklama = self.girdiler["aciklama"].get().strip()
            if notlar:
                aciklama = f"{aciklama}\n{notlar}".strip() if aciklama else notlar
            gelis_tarihi = None
            gelis_metin = ""
            try:
                gelis_metin = (self.girdiler.get("gelis_tarihi") and self.girdiler["gelis_tarihi"].get() or "").strip()
            except (tk.TclError, KeyError, AttributeError):
                gelis_metin = ""
            if gelis_metin:
                gelis_tarihi = datetime.strptime(gelis_metin, "%d.%m.%Y").date()
            veriler = {
                "fatura_no": self.girdiler["fatura_no"].get().strip(),
                "fatura_tarihi": fatura_tarihi,
                "gelis_tarihi": gelis_tarihi,
                "islem_saati": islem_saati,
                "vade_tarihi": vade_tarihi,
                "cari_id": tedarikci.id,
                "sube_id": self._sube_map.get(self.sube.get()),
                "tedarikci_fatura_no": self.girdiler["tedarikci_fatura_no"].get().strip() or None,
                "siparis_id": siparis_id,
                "irsaliye_id": irsaliye_id,
                "depo": self.depo.get(),
                "odeme_tutari": odeme_tutari,
                "odeme_sekli": ilk_odeme.get("odeme_sekli"),
                "odeme_hesabi": ilk_odeme.get("hesap"),
                "aciklama": aciklama or None,
                "dokuman_yolu": self.dokuman.get().strip() or None,
                "row_version": int(getattr(self.fatura, "row_version", 1) or 1)
                if self.fatura
                else None,
                "tl_brut_toplam": getattr(self, "_alis_satir_brut", Decimal("0")),
                "tl_genel_toplam": getattr(self, "_alis_net_toplam", Decimal("0")),
                "genel_islem_turu": None,
                "genel_islem_orani": Decimal("0"),
                "genel_islem_tutari": Decimal("0"),
            }
            if hasattr(self, "_doviz_para_birimi"):
                veriler.update(doviz_verilerini_topla(self))
            if self.fatura is None and getattr(self, "_aktarim_istegi", None):
                veriler["aktarim_istegi"] = self._aktarim_istegi
            from database.fatura_cari_tasima_service import form_imzasi_al, form_imzasi_ekle

            form_imzasi_ekle(self, veriler)
            import fatura_duzeltme_ui as fdu
            from fatura_no_ui import kaydet as _numarali_kaydet

            duzeltme = fdu.aktif(self)
            fdu.kimlikler(self, self.fatura, veriler, satirlar, self.satirlar)
            if self.fatura is not None and getattr(self.fatura, "id", None):
                fdu.istek_ekle(self, veriler, satirlar)
            self.result = fdu.guvenli(
                veriler, AlisFaturasiService.getir,
                lambda: _numarali_kaydet(self, "alis", AlisFaturasiService, veriler, satirlar))
            fdu.bitir(self)
            form_imzasi_al(self, "alis_faturasi", self.result)
            # DB yazıldı — kimliği hemen sabitle; UI yenileme hatası kaydı başarısız sayılmaz
            self.fatura = AlisFaturasiService.getir(self.result.id) or self.result
            from ui_islem_saati import saat_alani_bagla

            saat_alani_bagla(self.girdiler["islem_saati"], self.girdiler["fatura_tarihi"],
                             yeni=False, mevcut=getattr(self.fatura, "islem_saati", None))
            self.kaynak_siparis = None
            self.kaynak_irsaliye = None
            self._fatura_persisted = True
            self._fatura_form_kirli = False
            if kapatirken:
                return True
            try:
                self._faturayi_doldur()
                self._toolbar_guncelle()
            except Exception:
                _LOG.exception("Kayıt sonrası ekran yenileme hatası (kayıt başarılı, id=%s)", getattr(self.fatura, "id", None))
                self._fatura_form_kirli = False
            if duzeltme:
                fdu.sonuc_goster(self, self.result)
                return True
            fdu.notlari_bildir(self, self.result)
            # Mal girişi tamam — lot barkod + etiket penceresi (hata girişi geri almaz)
            try:
                from database.lot_barkod_service import LotBarkodService
                from lot_etiket_ui import lot_etiket_sonrasi_ac

                is_ozeti = LotBarkodService.alis_faturasi_sonrasi(self.fatura)
                if is_ozeti:
                    self.after(80, lambda o=is_ozeti: lot_etiket_sonrasi_ac(self, o))
            except Exception:
                _LOG.exception("Lot etiket sonrası açılamadı")
            return True
        except MukerrerTedarikciFaturaHatasi as hata:
            self._mukerrer_kaydi_goster(
                hata.fatura_id, hata.fatura_no, self.girdiler["tedarikci_fatura_no"].get().strip()
            )
            return False
        except ValueError as hata:
            import fatura_duzeltme_ui as fdu

            fdu.hata_satiri(self, hata)
            birim_hatasi_goster(self, hata) or messagebox.showerror("Fatura kaydedilemedi", str(hata), parent=self)
            return False
        except Exception as hata:
            _LOG.exception("Alış fatura kaydı başarısız")
            messagebox.showerror("Fatura kaydedilemedi", str(hata), parent=self)
            return False
        finally:
            self._kaydet_isleniyor = False

    def bagli_listeden_fatura_ac(self, fatura_id: int, *, document_type: str):
        from fatura_liste_pencere import DOC_ALIS
        from database.alis_faturasi_service import AlisFaturasiService

        if document_type != DOC_ALIS:
            raise ValueError("Alış faturası ekranına yalnız alış faturası açılabilir.")
        if self.fatura is not None and getattr(self.fatura, "id", None) == fatura_id:
            return
        if self._fatura_kirli_mi():
            dlg = tk.Toplevel(self)
            dlg.title("Kaydedilmemiş değişiklikler")
            dlg.transient(self)
            dlg.grab_set()
            ttk.Label(
                dlg,
                text="Açık faturada kaydedilmemiş değişiklikler var.\nNe yapmak istersiniz?",
                padding=12,
            ).pack()
            sonuc = {"secim": None}

            def _sec(s):
                sonuc["secim"] = s
                dlg.destroy()

            alt = ttk.Frame(dlg, padding=8)
            alt.pack(fill="x")
            ttk.Button(alt, text="Kaydet ve Aç", command=lambda: _sec("kaydet")).pack(
                side="left", padx=4
            )
            ttk.Button(alt, text="Değişiklikleri At ve Aç", command=lambda: _sec("at")).pack(
                side="left", padx=4
            )
            ttk.Button(alt, text="Vazgeç", command=lambda: _sec("vazgec")).pack(
                side="left", padx=4
            )
            dlg.wait_window()
            if sonuc["secim"] in (None, "vazgec"):
                return
            if sonuc["secim"] == "kaydet":
                if not self._kaydet_kapatmadan():
                    return
        fatura = AlisFaturasiService.getir(fatura_id)
        if not fatura:
            raise ValueError("Fatura bulunamadı.")
        self.fatura = fatura
        self._fatura_form_kirli = False
        self._faturayi_doldur()

    def destroy(self):
        from ui_kapanis import grab_guvenli_birak, ust_pencereyi_geri_yukle

        ust = None
        try:
            ust = self.master
        except Exception:
            ust = None
        try:
            self.unbind_all("<F1>")
        except tk.TclError:
            pass
        # Kapanış başladı: bu pencerenin bekleyen açılış işini iptal et (yıkım ortasında
        # çalışırsa Tk ButtonProc çökmesi). Yalnız bu pencerenin kendi işi iptal edilir.
        self._alis_kapaniyor = True
        bekleyen = getattr(self, "_acilis_idle_id", None)
        if bekleyen:
            try:
                self.after_cancel(bekleyen)
            except Exception:
                pass
            self._acilis_idle_id = None
        self._kaynak_sayim_nesil = getattr(self, "_kaynak_sayim_nesil", 0) + 1
        # Bekleyen «+» düğmesi çizimi yıkım sırasında çalışmasın.
        try:
            from fatura_satir_yeni_urun import arti_butonlarini_kapat

            arti_butonlarini_kapat(self)
        except Exception:
            pass
        grab_guvenli_birak(self)
        super().destroy()
        ust_pencereyi_geri_yukle(ust)

    def _alis_escape(self, _event=None):
        """Önce açık takvimi kapat; fatura Esc ile kapanmasın."""
        try:
            from ui_takvim import _acik_takvim

            if _acik_takvim is not None and _acik_takvim.winfo_exists():
                _acik_takvim.destroy()
                return "break"
        except (tk.TclError, ImportError):
            pass
        self.kapat_istegi()
        return "break"

    def _girdi(self, parent, satir, baslik, alan, deger="", sutun=0, genislik=35, readonly=False):
        py = getattr(self, "_alis_form_pady", ALIS_UST_PADY)
        ttk.Label(parent, text=baslik, style="AlisUst.TLabel").grid(
            row=satir, column=sutun, padx=(0, 6), pady=py, sticky="w"
        )
        widget = ttk.Entry(parent, width=genislik, style="FaturaUst.TEntry")
        widget.grid(row=satir, column=sutun + 1, padx=(0, 8), pady=py, sticky="ew")
        widget.insert(0, deger)
        if readonly:
            widget.configure(state="readonly")
        self.girdiler[alan] = widget
        return widget

    def _alis_stilleri_kur(self):
        stil = ttk.Style(self)
        stil.configure("AlisUst.TLabel", font=ftema.font(9, root=self), foreground="#334155")
        stil.configure("AlisUst.TLabelframe", padding=(6, 2))
        stil.configure(
            "AlisUst.TLabelframe.Label", font=ftema.font(9, "bold", self), foreground=ftema.LACIVERT
        )
        try:
            stil.configure(
                "FaturaUst.TLabel",
                font=ftema.font(9, root=self),
                foreground=ftema.IKINCIL,
            )
            stil.configure("FaturaUst.TLabelframe", padding=(6, 2))
        except tk.TclError:
            pass
        kaynak = "FaturaSatir.Treeview"
        ayar = {}
        for secenek in ("rowheight", "font", "borderwidth", "relief", "fieldbackground", "background", "foreground"):
            deger = stil.lookup(kaynak, secenek)
            if deger not in ("", None):
                ayar[secenek] = deger
        # Metrik satır yüksekliği — FaturaSatir ile aynı (ızgara/yazı çakışmasın)
        ayar["rowheight"] = ftema.tablo_satir_rowheight(self)
        ayar["borderwidth"] = 0
        ayar["relief"] = "flat"
        stil.configure(ALIS_TABLO_STILI, **ayar)
        stil.configure(
            f"{ALIS_TABLO_STILI}.Heading",
            font=ftema.font(9, "bold", self),
            background=ftema.SARI,
            foreground=ftema.LACIVERT,
            relief="flat",
            borderwidth=0,
            padding=(4, ftema.scale_height(ftema.TABLO_BASLIK_PAD_TABAN)),
        )
        stil.map(
            f"{ALIS_TABLO_STILI}.Heading",
            background=[("active", ftema.LACIVERT), ("pressed", ftema.LACIVERT)],
            foreground=[("active", ftema.SARI), ("pressed", ftema.SARI)],
        )
        stil.map(
            ALIS_TABLO_STILI,
            background=[("selected", ftema.SECIM)],
            foreground=[("selected", ftema.LACIVERT)],
        )

    def _alis_toolbar_kur(self):
        refs = ftema.ust_toolbar(
            self,
            baslik=ALIS_BELGE_BASLIGI,
            fatura_no=getattr(self.fatura, "fatura_no", "") or "Yeni",
            musteri_kisa="",
            durum=getattr(self.fatura, "durum", None) or "YENİ",
        )
        self._alis_toolbar = refs
        self._fatura_toolbar = refs  # arac_cubugu_sigdir_kur
        self._alis_ust_butonlar = refs["cubuk"]
        sag = refs["sag"]
        bp = refs.get("sag_dis") or sag
        ftema.fatura_buton_olcu_sifirla()
        ftema.fatura_buton_olculeri(self, grup="dis")
        ftema.fatura_buton_olculeri(self, grup="panel")

        def _pack(btn):
            btn.pack(side="left", padx=2, in_=sag)

        liste_btn = ftema.oval_buton(
            bp, "Fatura Listesi (F3)", self._fatura_listesini_ac, rol="yardimci", grup="dis"
        )
        _pack(liste_btn)
        self._tooltip_bagla(liste_btn, "Alış Fatura Listesini Aç")
        self.yeni_fatura_btn = ftema.oval_buton(
            bp, "Yeni Fatura", self._alis_yeni_fatura_ac, rol="petrol", grup="dis"
        )
        _pack(self.yeni_fatura_btn)
        self._tooltip_bagla(
            self.yeni_fatura_btn,
            "Yeni boş alış faturası aç (mevcut belge kopyalanmaz)",
        )
        self.kaydet_btn = ftema.oval_buton(bp, "Kaydet (F1)", self.kaydet, rol="kaydet", grup="dis")
        _pack(self.kaydet_btn)
        self.onayla_btn = ftema.oval_buton(bp, "Onayla", self.onayla, rol="onayla", grup="dis")
        _pack(self.onayla_btn)
        self._tooltip_bagla(
            self.onayla_btn,
            "Faturayı doğrular, kaydedilmemiş değişiklikleri kaydeder ve onaylar.\n"
            "Onaylı faturada «Düzelt» ile onay korunarak değişiklik yapılabilir.",
        )
        self.duzelt_btn = ftema.oval_buton(bp, "Düzelt", self.duzelt, rol="yardimci", grup="dis")
        self._tooltip_bagla(self.duzelt_btn, "Onaylı faturaya satır ekle veya satırları düzelt.\n"
                                             "Onay ve mevcut ödemeler korunur; yalnız fark işlenir.")
        self.onay_kaldir_btn = ftema.oval_buton(
            bp, "Onayı Kaldır", self.onay_kaldir, rol="yardimci", grup="dis"
        )
        # Onayı Kaldır yalnız onaylı belgede pack edilir (_toolbar_guncelle)
        # İşlemler: Kaydet/Onayla hemen yanında — dar şeritte ikinci satıra inse de erken sırada kalır
        self._alis_islemler_menu_kur(bp, _pack)
        onizleme_btn = ftema.oval_buton(bp, "Önizleme", self._alis_onizleme_ac, rol="yardimci", grup="dis")
        _pack(onizleme_btn)
        pdf_btn = ftema.oval_buton(bp, "PDF", self._alis_pdf_kaydet, rol="yardimci", grup="dis")
        _pack(pdf_btn)
        masraf_btn = ftema.oval_buton(bp, "Masraflar", self._masraf_dagitimlari, rol="yardimci", grup="dis")
        _pack(masraf_btn)
        self._tooltip_bagla(masraf_btn, "Bağlı Masraflar — bu faturaya bağlı masraf dağıtımları")
        iade_btn = ftema.oval_buton(bp, "İadeler", self._bagli_iadeler, rol="yardimci", grup="dis")
        _pack(iade_btn)
        self._tooltip_bagla(iade_btn, "Bağlı İadeler — bu faturaya bağlı alış iade faturaları")
        mahsup_btn = ftema.oval_buton(
            bp, "Fatura ile Kapat", self._fatura_ile_kapat_ac, rol="yardimci", grup="dis"
        )
        _pack(mahsup_btn)
        self._tooltip_bagla(
            mahsup_btn,
            "Açık alış iade / alacak belgeleriyle mahsup (nakit hareketi oluşmaz)",
        )
        sevk_btn = ftema.oval_buton(
            bp, "Sevkiyat", self._sevkiyat_bilgileri_ac, rol="yardimci", grup="dis"
        )
        _pack(sevk_btn)
        self._tooltip_bagla(sevk_btn, "Sevkiyat ve Teslimat Bilgileri")
        self._sevkiyat_btn = sevk_btn
        aktar_btn = ftema.oval_buton(
            bp, "Dosyadan Aktar", self._fatura_dosyadan_aktar, rol="yardimci", grup="dis"
        )
        _pack(aktar_btn)
        self._dosyadan_aktar_btn = aktar_btn
        self.iptal_btn = ftema.oval_buton(bp, "İptal Et", self.faturayi_iptal_et, rol="sil", grup="dis")
        _pack(self.iptal_btn)
        kalici_btn = ftema.oval_buton(
            bp, "Faturayı Kalıcı Sil", self._fatura_kalici_sil_ac, rol="sil", grup="dis"
        )
        _pack(kalici_btn)
        self._tooltip_bagla(
            kalici_btn,
            "Faturayı veritabanından kalıcı sil (satır silmeden ayrı; Onayla/Vazgeç)",
        )
        listeye_btn = ftema.oval_buton(bp, "Listeye Git", self.fatura_listeye_git, rol="yardimci", grup="dis")
        _pack(listeye_btn)
        kapat_btn = ftema.oval_buton(bp, "Kapat (Esc)", self.kapat_istegi, rol="yardimci", grup="dis")
        kapat_btn.pack(side="right", padx=(6, 0))
        try:
            from fatura_yerlesim import arac_cubugu_sigdir_kur

            arac_cubugu_sigdir_kur(self)
        except Exception:
            pass

    def _alis_islemler_menu_kur(self, parent, pack_fn):
        """İşlemler ▾ — Çoğalt alt menüsü + Toplu Fiyat Güncelle."""
        from database.alis_fatura_islem_service import cogalt_hedefleri

        menu = tk.Menu(parent, tearoff=0)
        menu.add_command(label="Faturayı Düzelt", command=self.duzelt)
        menu.add_command(label="İnceleme Notları / Düzeltme Geçmişi", command=self._inceleme_notlari)
        menu.add_separator()
        cogalt = tk.Menu(menu, tearoff=0)
        for hedef in cogalt_hedefleri():
            kod = hedef["kod"]
            etiket = hedef["etiket"]
            if hedef.get("destek"):
                cogalt.add_command(
                    label=etiket,
                    command=lambda k=kod: self._alis_cogalt(k),
                )
            else:
                neden = (hedef.get("neden") or "Desteklenmiyor")[:80]
                cogalt.add_command(label=f"{etiket} — {neden}", state="disabled")
        menu.add_cascade(label="Çoğalt", menu=cogalt)
        menu.add_separator()
        menu.add_command(label="Toplu Fiyat Güncelle", command=self._alis_toplu_fiyat_ac)
        mb = ftema.oval_buton(parent, "İşlemler ▾", rol="yardimci", menu=menu, grup="dis")
        pack_fn(mb)
        self._tooltip_bagla(
            mb,
            "Çoğalt → yeni taslak (kaynak değişmez)\n"
            "Toplu Fiyat Güncelle → stok satış fiyatı önizlemesi (fatura tutarı değişmez)",
        )
        self._islemler_mb = mb
        self._islemler_menu = menu
        # Dar/kısa şeritte ikincil gizleme listesine alınmaz (_sevkiyat/_aktar gizlenebilir)

    def _alis_kaynak_hazir_mi(self, islem_adi: str) -> bool:
        """Kayıtlı kaynak + kirli form uyarısı. True = devam."""
        if self.fatura is None or not getattr(self.fatura, "id", None):
            messagebox.showwarning(
                islem_adi,
                "Önce alış faturasını kaydedin. Kaydedilmemiş belgeden işlem yapılamaz.",
                parent=self,
            )
            return False
        if self._fatura_kirli_mi():
            secim = messagebox.askyesnocancel(
                islem_adi,
                "Kaydedilmemiş değişiklikler var.\n\n"
                "Evet = Kaydet ve devam et\nHayır = Kaydetmeden devam et\nİptal = Vazgeç",
                parent=self,
            )
            if secim is None:
                return False
            if secim is True:
                if not self._kaydet_kapatmadan():
                    return False
        return True

    def _alis_cogalt(self, hedef_kod: str):
        if getattr(self, "_cogalt_isleniyor", False):
            return
        if not self._alis_kaynak_hazir_mi("Çoğalt"):
            return
        from database.alis_fatura_islem_service import cogalt_taslak

        self._cogalt_isleniyor = True
        try:
            try:
                taslak = cogalt_taslak(int(self.fatura.id), hedef_kod)
            except ValueError as hata:
                messagebox.showerror("Çoğalt", str(hata), parent=self)
                return
            for uyari in taslak.get("uyarilar") or []:
                messagebox.showwarning("Çoğalt", uyari, parent=self)
            if hedef_kod == "ALIS_FATURA":
                self._alis_cogalt_alis_fatura_ac(taslak)
            elif hedef_kod == "ALIS_IADE":
                self._alis_cogalt_alis_iade_ac(taslak)
            else:
                messagebox.showinfo(
                    "Çoğalt",
                    "Bu hedef henüz bağlı değil.",
                    parent=self,
                )
        finally:
            self._cogalt_isleniyor = False

    def _alis_cogalt_alis_fatura_ac(self, taslak: dict):
        """Yeni Alış Faturası taslağı — kullanıcı Kaydet demeden kalıcı kayıt yok."""
        parent = self.master
        cari = taslak.get("cari")
        dlg = AlisFaturasiDialog(parent, cari=cari)
        try:
            dlg._fatura_yukleniyor = True
            dlg.fatura = None
            dlg.kaynak_siparis = None
            dlg.kaynak_irsaliye = None
            _kopya_no = getattr(dlg, "_fatura_no_kontrol", None)
            if _kopya_no is not None:
                _kopya_no.goster(_kopya_no.acilis())
            else:
                dlg._readonly_yaz("fatura_no", "")
            dlg._entry_yaz("fatura_tarihi", tarih_goster(taslak["fatura_tarihi"]))
            dlg._entry_yaz("vade_tarihi", tarih_goster(taslak["vade_tarihi"]))
            dlg.girdiler["vade_gunu"].delete(0, "end")
            dlg.girdiler["vade_gunu"].insert(0, "0")
            if taslak.get("depo"):
                dlg.depo.set(taslak["depo"])
            dlg._entry_yaz("aciklama", taslak.get("aciklama") or "")
            dlg._entry_yaz("tedarikci_fatura_no", "")
            dlg.siparis_no.delete(0, "end")
            dlg.irsaliye_no.delete(0, "end")
            dlg.satirlar.clear()
            for s in taslak.get("satirlar") or []:
                dlg.satirlar.append(dict(s))
            dlg.odemeler.clear()
            if hasattr(dlg, "_doviz_para_birimi") and taslak.get("para_birimi"):
                try:
                    dlg._doviz_para_birimi.set(taslak["para_birimi"])
                except Exception:
                    pass
            dlg._bakiye_guncelle()
            dlg._satir_listesini_yenile()
            dlg._odeme_listesini_yenile()
            dlg._toplamlari_guncelle()
            dlg._toolbar_guncelle()
            dlg._fatura_form_kirli = True
        finally:
            dlg._fatura_yukleniyor = False
        try:
            dlg.lift()
            dlg.focus_force()
        except tk.TclError:
            pass

    def _alis_cogalt_alis_iade_ac(self, taslak: dict):
        """Alış iade — kaynak fatura ile yeni iade penceresi (mevcut iade UI)."""
        from alis_iade_ui import AlisIadeFaturasiPenceresi

        try:
            kaynak = AlisFaturasiService.getir(int(taslak["kaynak_fatura_id"]))
            if kaynak is None:
                raise ValueError("Kaynak alış faturası bulunamadı.")
            AlisIadeFaturasiPenceresi(self.master, kaynak_fatura=kaynak)
        except Exception as hata:
            messagebox.showerror("Çoğalt", str(hata), parent=self)

    def _alis_toplu_fiyat_ac(self):
        if not self._alis_kaynak_hazir_mi("Toplu Fiyat Güncelle"):
            return
        from alis_toplu_fiyat_ui import alis_toplu_fiyat_ac

        alis_toplu_fiyat_ac(
            self,
            int(self.fatura.id),
            fatura_no=getattr(self.fatura, "fatura_no", "") or "",
        )

    def _sevkiyat_kaynak_irsaliye(self):
        """Faturanın bağlı olduğu irsaliye (yeni faturada kaynak, kayıtlıda irsaliye_id)."""
        irsaliye = self.kaynak_irsaliye
        if irsaliye is None and self.fatura is not None and getattr(self.fatura, "irsaliye_id", None):
            try:
                irsaliye = AlisIrsaliyesiService.getir(int(self.fatura.irsaliye_id))
            except Exception:  # noqa: BLE001
                _LOG.exception("Bağlı irsaliye okunamadı")
                irsaliye = None
        return irsaliye

    def _sevkiyat_bilgileri_ac(self):
        irsaliye = self._sevkiyat_kaynak_irsaliye()
        dlg = SevkiyatBilgiDialog(self, irsaliye=irsaliye, mevcut=self._sevkiyat_kopya)
        self.wait_window(dlg)
        if dlg.result is not None:
            self._sevkiyat_kopya = dlg.result
            self._fatura_form_kirli = True

    def _fatura_dosyadan_aktar(self):
        from fatura_dosyadan_aktar_ui import fatura_dosyadan_aktar_calistir

        try:
            kart_dolu = bool(self.satir_tablosu.get_children())
        except Exception:
            kart_dolu = bool(getattr(self, "fatura", None))
        fatura_dosyadan_aktar_calistir(self, yon="ALIS", kart_dolu=kart_dolu)

    def _pencere_basligi(self) -> str:
        no = getattr(self.fatura, "fatura_no", "") if self.fatura else ""
        return (f"{ALIS_BELGE_BASLIGI} — {no}" if no else f"{ALIS_BELGE_BASLIGI} — Yeni") + self._muhasebe_eki()

    def _muhasebe_eki(self) -> str:
        f = self.fatura
        anahtar = (getattr(f, "id", None), getattr(f, "durum", None), getattr(f, "row_version", None))
        if getattr(self, "_muhasebe_eki_anahtari", None) != anahtar:
            from database.muhasebelestirme_service import MuhasebelestirmeService

            self._muhasebe_eki_anahtari = anahtar
            self._muhasebe_eki_metni = MuhasebelestirmeService.baslik_eki("alis_faturasi", anahtar[0])
        return self._muhasebe_eki_metni or ""

    def _toolbar_guncelle(self):
        refs = getattr(self, "_alis_toolbar", None)
        self.title(self._pencere_basligi())
        if not refs:
            return
        try:
            _yeni_no = ""
            if self.fatura is None and getattr(self, "_fatura_no_kontrol", None) is not None:
                _yeni_no = self.girdiler["fatura_no"].get().strip()
                if _yeni_no == "…":
                    _yeni_no = ""
            refs["fatura_no"].configure(text=getattr(self.fatura, "fatura_no", "") or _yeni_no or "Yeni")
            tedarikci = self.tedarikci_map.get(self.tedarikci.get()) if hasattr(self, "tedarikci") else None
            refs["musteri"].configure(text=(f"Tedarikçi: {tedarikci.unvan}" if tedarikci else "")[:60])
            if self.fatura is not None and getattr(self.fatura, "id", None):
                rozet = alis_evrak_durumu(self.fatura.durum, getattr(self.fatura, "onaylandi", False))
            else:
                rozet = "YENİ"
            ftema.rozet_guncelle(refs["rozet"], rozet)
        except tk.TclError:
            return
        iptal = bool(self.fatura and self.fatura.durum == "İPTAL")
        onayli = self._alis_onayli()
        onay_btn = getattr(self, "onayla_btn", None)
        if onay_btn is not None:
            try:
                if onayli and not iptal:
                    # DB'de onaylı: yeşil «Onaylı» — yeniden tıklama ikinci hareket üretmesin
                    onay_btn.configure(text="Onaylı", rol="onayli", state="disabled")
                else:
                    onay_btn.configure(text="Onayla", rol="onayla", state="disabled" if iptal else "normal")
            except tk.TclError:
                pass
        for dugme, kapali in (
            (getattr(self, "kaydet_btn", None), iptal or (onayli and self._alis_kilitli())),
            (getattr(self, "iptal_btn", None), iptal),
        ):
            if dugme is not None:
                dugme.configure(state="disabled" if kapali else "normal")
        duzelt_btn = getattr(self, "duzelt_btn", None)
        if duzelt_btn is not None:
            try:
                if onayli and not iptal and self._alis_kilitli():
                    if not duzelt_btn.winfo_manager():
                        hedef = getattr(self, "_alis_toolbar", {}).get("sag") or self.onayla_btn.master
                        duzelt_btn.pack(side="left", padx=2, in_=hedef, before=self.onayla_btn)
                elif duzelt_btn.winfo_manager():
                    duzelt_btn.pack_forget()
            except tk.TclError:
                pass
        kaldir = getattr(self, "onay_kaldir_btn", None)
        if kaldir is not None:
            try:
                if onayli and not iptal:
                    if not kaldir.winfo_manager():
                        hedef = getattr(self, "_alis_toolbar", {}).get("sag") or self.onayla_btn.master
                        kaldir.pack(side="left", padx=2, in_=hedef, after=self.onayla_btn)
                elif kaldir.winfo_manager():
                    kaldir.pack_forget()
            except tk.TclError:
                pass
        self._kilit_uygula()

    def _form_degisti(self, _event=None):
        if not getattr(self, "_fatura_yukleniyor", False):
            self._fatura_form_kirli = True

    def _form_tus_degisti(self, event):
        if self._alis_kilitli():
            return
        if event.char and event.char.isprintable() or event.keysym in ("BackSpace", "Delete"):
            self._form_degisti()

    # ─── onay ve kilit
    def _alis_onayli(self) -> bool:
        return bool(self.fatura is not None and getattr(self.fatura, "onaylandi", False))

    def _alis_kilitli(self) -> bool:
        """İptal fatura ve düzeltme kipi açılmamış onaylı fatura kilitlidir."""
        f = getattr(self, "fatura", None)
        if f is None:
            return False
        if (f.durum or "") == "İPTAL":
            return True
        fid = getattr(self, "_duzeltme_id", None)
        return bool(getattr(f, "onaylandi", False)) and not (fid and fid == getattr(f, "id", None))

    def duzelt(self, _event=None):
        """Onaylı faturayı, onayı kaldırmadan fark düzeltmesine açar."""
        import fatura_duzeltme_ui as fdu

        if self.fatura is not None and getattr(self.fatura, "id", None) and not self._alis_kilitli():
            return True
        if not fdu.baslat(self, "alis_fatura_duzenleme", "alis_duzenleme"):
            return False
        self._toolbar_guncelle()
        return True

    def _inceleme_notlari(self):
        import fatura_duzeltme_ui as fdu

        fdu.notlari_goster(self, "alis_faturasi")

    def _kilit_uyar(self) -> bool:
        """Kilitliyse kullanıcıyı uyarır ve True döner."""
        if not self._alis_kilitli():
            return False
        if self._alis_onayli():
            metin = "Onaylı fatura kilitli.\nSatır eklemek veya düzeltmek için «Düzelt» düğmesini kullanın."
        else:
            metin = "İptal edilmiş fatura değiştirilemez."
        messagebox.showinfo("Fatura kilitli", metin, parent=self)
        return True

    # Kilitte açık kalan (yalnızca bakma / gezinme) düğmeler
    _KILITTE_ACIK = frozenset({
        "Cari Kartına Geç", "Cari Kart", "Alış Evrakları", "Kaynak Sipariş", "Döviz / Kur", "Kolon Ayarları",
    })

    def _alis_ust_yukseklik_esitle(self):
        """Dört üst paneli ortak (en küçük gerekli) yüksekliğe getirir."""
        paneller = [
            p
            for p in (
                getattr(self, "_alis_ust_tedarikci", None),
                getattr(self, "_alis_ust_fatura", None),
                getattr(self, "_alis_ust_depo", None),
                getattr(self, "_alis_ust_borc", None),
            )
            if p is not None
        ]
        if not paneller:
            return
        try:
            self.update_idletasks()
            hedef = max(int(p.winfo_reqheight()) for p in paneller)
            genislikler = [max(120, int(p.winfo_width()) or int(p.winfo_reqwidth())) for p in paneller]
            for panel, gen in zip(paneller, genislikler):
                try:
                    panel.grid_propagate(False)
                    panel.configure(width=gen, height=hedef)
                except tk.TclError:
                    pass
            self._alis_ust_yukseklik_px = hedef
            # H: Kayıt No gerçek yüksekliği
            kn = self.girdiler.get("fatura_no")
            if kn is not None:
                try:
                    self._alis_h_ref = int(kn.winfo_height()) or self._alis_h_ref
                except tk.TclError:
                    pass
        except tk.TclError:
            pass

    def _kilit_hedefleri(self):
        kokler = [w for w in (getattr(self, "icerik", None),) if w is not None]
        yigin = list(kokler)
        while yigin:
            w = yigin.pop()
            try:
                yigin.extend(w.winfo_children())
            except tk.TclError:
                continue
            if isinstance(w, (ttk.Treeview, ttk.Scrollbar, ttk.Label, tk.Label)):
                continue
            if isinstance(w, (ttk.Button, tk.Button)):
                try:
                    if str(w.cget("text")) in self._KILITTE_ACIK:
                        continue
                except tk.TclError:
                    continue
            if isinstance(w, (ttk.Entry, ttk.Combobox, ttk.Button, tk.Button, tk.Text, ttk.Checkbutton, ttk.Radiobutton)):
                yield w

    def _kilit_uygula(self, zorla: bool | None = None) -> None:
        """Onay/iptal durumuna göre form alanlarını kilitler veya eski durumuna döndürür."""
        if not hasattr(self, "icerik") or not hasattr(self, "satir_tablosu"):
            return
        kilitli = self._alis_kilitli() if zorla is None else zorla
        eski = getattr(self, "_kilit_eski_durum", None)
        if kilitli and eski is None:
            eski = {}
            for w in self._kilit_hedefleri():
                if getattr(self, "_satir_ici_giris", None) is not None and w is self._satir_ici_giris.entry:
                    continue
                try:
                    eski[w] = str(w.cget("state"))
                    w.configure(state="disabled")
                except tk.TclError:
                    continue
            self._kilit_eski_durum = eski
        elif not kilitli and eski is not None:
            for w, durum in eski.items():
                try:
                    if w.winfo_exists():
                        w.configure(state=durum)
                except tk.TclError:
                    pass
            self._kilit_eski_durum = None
        alt = getattr(self, "_alt_kaydet_btn", None)
        if alt is not None:
            try:
                alt.configure(state="disabled" if kilitli else "normal")
            except tk.TclError:
                pass
        try:
            if kilitli and getattr(self, "_hucre", None) is not None:
                self._hucre.kapat()
            if getattr(self, "_satir_ici_giris", None) is not None:
                self._satir_ici_giris.tabloya_ekle()
        except Exception:
            pass
        if kilitli and self._alis_onayli():
            for dugme in (
                getattr(self, "_odeme_ekle_btn", None),
                getattr(self, "_odeme_duzenle_btn", None),
                getattr(self, "_odeme_kaldir_btn", None),
            ):
                if dugme is not None:
                    try:
                        dugme.configure(state="normal")
                    except tk.TclError:
                        pass
        _alis_arti_yenile(self)
        etiket = getattr(self, "_onay_bilgi_lbl", None)
        if etiket is not None:
            try:
                if self._alis_onayli():
                    zaman = getattr(self.fatura, "onay_tarihi", None)
                    ek = f" · {zaman:%d.%m.%Y %H:%M}" if zaman else ""
                    if kilitli:
                        etiket.configure(text=f"ONAYLI{ek} — içerik kilitli (Düzelt ile açılır)",
                                         foreground=ftema.BASARI)
                    else:
                        etiket.configure(text=f"ONAYLI{ek} — düzeltme kipi, Kaydet ile fark işlenir",
                                         foreground="#B45309")
                elif self.fatura is not None and getattr(self.fatura, "id", None) and not kilitli:
                    etiket.configure(text="Onaysız — kaydedildi, onay bekliyor", foreground="#B45309")
                elif kilitli:
                    etiket.configure(text="İPTAL — içerik kilitli", foreground=ftema.IKINCIL)
                else:
                    etiket.configure(text="Yeni — kaydedilmedi", foreground=ftema.IKINCIL)
            except tk.TclError:
                pass

    def onay_dogrula(self) -> list[str]:
        """Ekrandaki (kaydedilmemiş olabilir) bilgilerle onay kontrolü."""
        try:
            fatura_tarihi = datetime.strptime(self.girdiler["fatura_tarihi"].get(), "%d.%m.%Y").date()
        except ValueError:
            fatura_tarihi = None
        try:
            vade_tarihi = datetime.strptime(self.girdiler["vade_tarihi"].get(), "%d.%m.%Y").date()
        except ValueError:
            vade_tarihi = None
        pb, kur = "TRY", 1
        if hasattr(self, "_doviz_para_birimi"):
            pb = (self._doviz_para_birimi.get() or "TRY").upper()
            try:
                kur = self._doviz_kur.get()
            except (AttributeError, tk.TclError):
                kur = 0
        satirlar = [
            {**s, "birim_fiyat": s.get("birim_fiyat", s.get("birim_alis_fiyati", 0))}
            for s in self.satirlar
        ]
        return onay_hatalari(
            cari=self.tedarikci_map.get(self.tedarikci.get()),
            satirlar=satirlar,
            fatura_tarihi=fatura_tarihi,
            vade_tarihi=vade_tarihi,
            depo=self.depo.get(),
            para_birimi=pb,
            kur=kur,
        )

    def onayla(self, _event=None):
        """Doğrula → gerekirse kaydet → onayla. Kayıt başarısızsa onay yapılmaz."""
        if getattr(self, "_onay_isleniyor", False):
            return False
        if self._alis_onayli():
            messagebox.showinfo("Onay", "Bu fatura zaten onaylı.", parent=self)
            return False
        if self.fatura is not None and (self.fatura.durum or "") == "İPTAL":
            messagebox.showwarning("Onay", "İptal edilmiş fatura onaylanamaz.", parent=self)
            return False
        self._onay_isleniyor = True
        btn = getattr(self, "onayla_btn", None)
        if btn is not None:
            btn.configure(state="disabled")
        try:
            try:
                self._alis_editorleri_uygula()
            except ValueError as hata:
                messagebox.showwarning("Fatura onaylanamadı", str(hata), parent=self)
                return False
            hatalar = self.onay_dogrula()
            if hatalar:
                messagebox.showwarning(
                    "Fatura onaylanamadı",
                    "Onay için şu alanları düzeltin:\n\n• " + "\n• ".join(hatalar),
                    parent=self,
                )
                return False
            if self.fatura is None or not getattr(self.fatura, "id", None) or self._fatura_kirli_mi():
                if not self._kaydet_kapatmadan():
                    return False
            try:
                self.fatura = AlisFaturasiService.onayla(
                    self.fatura.id, row_version=getattr(self.fatura, "row_version", None)
                )
            except Exception as hata:  # AccessError dahil
                messagebox.showerror("Fatura onaylanamadı", str(hata), parent=self)
                return False
            self._faturayi_doldur()
            self.result = self.fatura
            return True
        finally:
            self._onay_isleniyor = False
            self._toolbar_guncelle()

    def onay_kaldir(self, _event=None):
        if not self._alis_onayli():
            return False
        if not messagebox.askyesno(
            "Onayı Kaldır",
            "Faturanın onayı kaldırılsın mı?\n\nOnay kaldırılınca fatura yeniden düzenlenebilir; "
            "stok ve cari hareketleri bir sonraki kayıtta güncellenir.",
            parent=self,
        ):
            return False
        try:
            self.fatura = AlisFaturasiService.onay_kaldir(self.fatura.id)
        except Exception as hata:
            messagebox.showerror("Onay kaldırılamadı", str(hata), parent=self)
            return False
        self._faturayi_doldur()
        self._toolbar_guncelle()
        return True

    def _alis_yeni_fatura_ac(self):
        """Üst çubuk: kaydedilmemiş işi sorar, sonra boş alış faturası açar."""
        if getattr(self, "_yeni_fatura_aciliyor", False):
            return
        if getattr(self, "_kaydet_isleniyor", False) or getattr(self, "_onay_isleniyor", False):
            return
        self._yeni_fatura_aciliyor = True
        try:
            if self._fatura_kirli_mi():
                secim = messagebox.askyesnocancel(
                    "Yeni fatura",
                    "Kaydedilmemiş değişiklikler var.\n\n"
                    "Evet = Kaydet ve devam et\n"
                    "Hayır = Kaydetmeden devam et\n"
                    "İptal = Vazgeç",
                    parent=self,
                )
                if secim is None:
                    return
                if secim is True and not self._kaydet_kapatmadan():
                    return
            parent = self.master
            cari_ac = getattr(self, "cari_ac", None)
            try:
                self.destroy()
            except tk.TclError:
                pass
            try:
                AlisFaturasiDialog(parent, cari_ac=cari_ac)
            except Exception as hata:
                messagebox.showerror(
                    "Yeni fatura",
                    f"Yeni alış faturası açılamadı:\n{hata}",
                    parent=parent,
                )
        finally:
            try:
                if self.winfo_exists():
                    self._yeni_fatura_aciliyor = False
            except tk.TclError:
                pass

    def kapat_istegi(self):
        """Kaydedilmemiş değişiklik varsa sorar; kayıt başarısızsa pencere açık kalır."""
        if getattr(self, "_kapat_isleniyor", False):
            return
        self._kapat_isleniyor = True
        try:
            if self._fatura_kirli_mi():
                cevap = messagebox.askyesnocancel(
                    "Kaydedilmemiş değişiklikler",
                    "Alış faturasında kaydedilmemiş değişiklikler var.\nKaydetmek ister misiniz?",
                    parent=self,
                )
                if cevap is None:
                    return
                if cevap:
                    if not self._kaydet_kapatmadan(kapatirken=True):
                        return
                    # Kayıt başarılı — soruyu yeniden açmadan kapat
                    self._fatura_form_kirli = False
            self.destroy()
        finally:
            try:
                if self.winfo_exists():
                    self._kapat_isleniyor = False
            except tk.TclError:
                pass

    def fatura_listeye_git(self):
        """Alış Faturaları listesine geçer ve bu faturayı listede seçer."""
        from satin_alma_ui import belgeden_listeye_git

        app = self._root()
        liste_fn = getattr(app, "alis_faturalari_goster", None)
        self.kapat_istegi()
        try:
            if self.winfo_exists():
                return
        except tk.TclError:
            pass
        if callable(liste_fn):
            belge = getattr(self, "result", None) or getattr(self, "fatura", None)
            belgeden_listeye_git(app, liste_fn, getattr(belge, "id", None))

    def _ust_paneller_olustur(self):
        """Üst dört panel: Tedarikçi | Fatura | Depo | Borç — eşit genişlik/yükseklik, 1,5 mm aralık."""
        py = ftema.form_pady()
        self._alis_form_pady = py
        self._alis_satir_h = ftema.form_satir_dis_yukseklik()
        self._alis_satir_yuvasi = self._alis_satir_h + 2 * py
        gap = 6

        ust = tk.Frame(self.icerik, bg=ftema.ACIK_BG)
        ust.pack(fill="x", pady=(0, 4))
        self._fatura_ust_panel = ust
        for _c in range(4):
            ust.columnconfigure(_c, weight=1, minsize=160, uniform="alis_ust")
        ust.rowconfigure(0, weight=0)

        def _satir_yuva(panel, n):
            for _r in range(n):
                panel.rowconfigure(_r, weight=0, minsize=self._alis_satir_yuvasi)

        # ========== 1 — Tedarikçi ve Cari (sol) ==========
        p_ted = ttk.LabelFrame(ust, text="Tedarikçi ve Cari", style="AlisUst.TLabelframe")
        p_ted.grid(row=0, column=0, sticky="nsew", padx=(0, gap))
        self._alis_ust_tedarikci = p_ted
        p_ted.columnconfigure(1, weight=1)
        _satir_yuva(p_ted, 6)

        ttk.Label(p_ted, text="Tedarikçi", style="AlisUst.TLabel").grid(
            row=0, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        self.tedarikci = tk.StringVar()
        self._tedarikci_metin = tk.StringVar()
        self.tedarikci_ad = ttk.Entry(
            p_ted, textvariable=self._tedarikci_metin, width=22, style="FaturaUst.TEntry"
        )
        self.tedarikci_ad.grid(row=0, column=1, padx=0, pady=py, sticky="ew")
        self.tedarikci_combo = self.tedarikci_ad
        from cari_kart_ui import cari_arti_dugmesi

        self.tedarikci_arti_btn = cari_arti_dugmesi(p_ted, self.yeni_tedarikci_ekle)
        self.tedarikci_arti_btn.grid(row=0, column=2, padx=(4, 0), pady=py)
        self.tedarikci_ara_btn = ttk.Button(
            p_ted, text="Ara", width=4, command=self._tedarikci_listeden_sec, style="FaturaUst.TButton"
        )
        self.tedarikci_ara_btn.grid(row=0, column=3, padx=(4, 0), pady=py)
        self.yeni_tedarikci_btn = ttk.Button(
            p_ted, text="Yeni Tedarikçi", command=self.yeni_tedarikci_ekle, style="FaturaUst.TButton"
        )
        self.yeni_tedarikci_btn.grid(row=0, column=4, padx=(4, 0), pady=py)
        self._tooltip_bagla(
            self.tedarikci_ad,
            "Adın bir bölümünü yazın — sonuçlar altta listelenir (↑↓, Enter, Esc).\n"
            "F10 veya sağ tık: tam tedarikçi listesi",
        )
        for olay in ("<F10>", "<Button-3>"):
            self.tedarikci_ad.bind(olay, self._tedarikci_listeden_sec)
        from cari_arama_alani import CariAramaAlani

        self._tedarikci_arama = CariAramaAlani(
            self,
            self.tedarikci_ad,
            cari_turu="EVRAK",
            on_secim=self._tedarikci_aramadan_sec,
            on_temizle=self._tedarikci_secimi_temizle,
            secili_ad=self._secili_tedarikci_adi,
            on_yeni=self.yeni_tedarikci_ekle,
            kayit_adi="Cari",
            bakiye_label=None,  # satır 1'de salt okunur birleşik etiket
        )
        ttk.Label(p_ted, text="Tedarikçi Kodu", style="AlisUst.TLabel").grid(
            row=1, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        self._tedarikci_kod = ttk.Entry(p_ted, width=18, style="FaturaUst.TEntry")
        self._tedarikci_kod.insert(0, "— seçilmedi")
        self._tedarikci_kod.configure(state="readonly")
        self._tedarikci_kod.grid(row=1, column=1, padx=0, pady=py, sticky="ew")
        self._tedarikci_kod_lbl = self._tedarikci_kod  # geriye uyumluluk
        self._tedarikci_bakiye_lbl = ttk.Label(
            p_ted, text="", style="AlisUst.TLabel", foreground="#1E3A8A",
            font=("Segoe UI", 9, "bold"),
        )
        self._tedarikci_bakiye_lbl.grid(row=1, column=3, columnspan=2, padx=(6, 0), pady=py, sticky="w")
        self._tedarikci_arama.bakiye_label = self._tedarikci_bakiye_lbl
        self.tedarikci.trace_add("write", lambda *_a: self._tedarikci_gorunumu_esitle())
        ttk.Label(p_ted, text="Sipariş No", style="AlisUst.TLabel").grid(
            row=2, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        self.siparis_no = ttk.Entry(p_ted, width=18, style="FaturaUst.TEntry")
        self.siparis_no.grid(row=2, column=1, columnspan=3, padx=0, pady=py, sticky="ew")
        ttk.Label(p_ted, text="İrsaliye No", style="AlisUst.TLabel").grid(
            row=3, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        self.irsaliye_no = ttk.Entry(p_ted, width=18, style="FaturaUst.TEntry")
        self.irsaliye_no.grid(row=3, column=1, columnspan=3, padx=0, pady=py, sticky="ew")
        ttk.Label(p_ted, text="Şube", style="AlisUst.TLabel").grid(
            row=4, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        from sube_ui import sube_secim_hazirla

        kaynak_sube_id = (
            getattr(self.fatura, "sube_id", None)
            or getattr(self.kaynak_irsaliye, "sube_id", None)
            or getattr(self.kaynak_siparis, "sube_id", None)
        )
        self.sube, self._sube_map = sube_secim_hazirla(p_ted, kaynak_sube_id)
        self.sube.configure(style="FaturaUst.TCombobox")
        self.sube.grid(row=4, column=1, columnspan=3, padx=0, pady=py, sticky="ew")
        dugmeler = tk.Frame(p_ted, bg=ftema.ACIK_BG)
        dugmeler.grid(row=5, column=0, columnspan=4, sticky="w", pady=py)
        ftema.oval_buton(
            dugmeler, "Cari Kart", self.cariye_git, rol="kaydet", grup="panel"
        ).pack(side="left")
        ftema.oval_buton(
            dugmeler, "Alış Evrakları", self._tedarikci_evraklari, rol="yardimci", grup="panel"
        ).pack(side="left", padx=(6, 0))
        self._kaynak_siparis_btn = ttk.Button(
            p_ted, text="Kaynak Sipariş", command=self._kaynak_siparisi_ac, style="FaturaUst.TButton"
        )
        self._kaynak_siparis_btn.grid(row=2, column=4, padx=(4, 0), pady=py, sticky="ew")
        self._tooltip_bagla(self._kaynak_siparis_btn, "Bu faturanın bağlı olduğu satın alma siparişini aç")
        self.girdiler["siparis_no"] = self.siparis_no
        self.girdiler["irsaliye_no"] = self.irsaliye_no
        if self.kaynak_siparis:
            self.siparis_no.insert(0, self.kaynak_siparis.siparis_no)
        if self.kaynak_irsaliye:
            self.irsaliye_no.insert(0, self.kaynak_irsaliye.irsaliye_no)
            if self.kaynak_irsaliye.siparis:
                self.siparis_no.delete(0, "end")
                self.siparis_no.insert(0, self.kaynak_irsaliye.siparis.siparis_no)

        # ========== 2 — Fatura Bilgileri ==========
        p_fat = ttk.LabelFrame(ust, text="Fatura Bilgileri", style="AlisUst.TLabelframe")
        p_fat.grid(row=0, column=1, sticky="nsew", padx=(0, gap))
        self._alis_ust_fatura = p_fat
        p_fat.columnconfigure(1, weight=1)
        p_fat.columnconfigure(3, weight=1)
        _satir_yuva(p_fat, 6)

        # Yeni belgede numara idle'da alınır — açılışta DB max sorgusu UI kurulumunu bloklamasın
        fatura_no = self.fatura.fatura_no if self.fatura else "…"
        self._girdi(p_fat, 0, "Kayıt No", "fatura_no", fatura_no, genislik=14, readonly=bool(self.fatura))
        from fatura_no_ui import kontrol as _numara_kontrol

        _numara_kontrol(self, "alis", self.girdiler["fatura_no"])
        if self.fatura is None:
            self.after_idle(self._alis_kayit_no_ata)
        self._girdi(
            p_fat,
            1,
            "Tedarikçi Fat. No",
            "tedarikci_fatura_no",
            (getattr(self.fatura, "tedarikci_fatura_no", None) or "") if self.fatura else "",
            genislik=14,
        )
        self.girdiler["tedarikci_fatura_no"].bind("<FocusOut>", self._mukerrer_uyar, add="+")

        # Satır 2: Fatura Tarihi | İşlem Saati — Takvim düğmesi yok; tıkla → takvim
        ttk.Label(p_fat, text="Fatura Tarihi", style="AlisUst.TLabel").grid(
            row=2, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        e_ft = ttk.Entry(p_fat, width=12, style="FaturaUst.TEntry")
        e_ft.insert(
            0,
            tarih_goster(self.fatura.fatura_tarihi)
            if self.fatura
            else date.today().strftime("%d.%m.%Y"),
        )
        takvim_entry_bagla(e_ft, on_select=self.vade_gun_degisti)
        e_ft.grid(row=2, column=1, padx=(0, 8), pady=py, sticky="ew")
        self.girdiler["fatura_tarihi"] = e_ft
        ttk.Label(p_fat, text="İşlem Saati", style="AlisUst.TLabel").grid(
            row=2, column=2, padx=(0, 6), pady=py, sticky="w"
        )
        from ui_islem_saati import saat_alani_bagla

        e_saat = ttk.Entry(p_fat, width=8, style="FaturaUst.TEntry")
        saat_alani_bagla(e_saat, e_ft, yeni=not self.fatura,
                         mevcut=getattr(self.fatura, "islem_saati", None))
        e_saat.grid(row=2, column=3, padx=0, pady=py, sticky="ew")
        self.girdiler["islem_saati"] = e_saat

        # Satır 3: Fatura Geliş Tarihi (stok fiyat/bilgi filtresi; fatura tarihinden ayrı)
        ttk.Label(p_fat, text="Geliş Tarihi", style="AlisUst.TLabel").grid(
            row=3, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        e_gel = ttk.Entry(p_fat, width=12, style="FaturaUst.TEntry")
        gelis_mevcut = getattr(self.fatura, "gelis_tarihi", None) if self.fatura else None
        if gelis_mevcut:
            e_gel.insert(0, tarih_goster(gelis_mevcut))
        takvim_entry_bagla(e_gel)
        e_gel.grid(row=3, column=1, padx=(0, 8), pady=py, sticky="ew")
        self.girdiler["gelis_tarihi"] = e_gel
        ttk.Label(
            p_fat, text="(işletmeye geliş)", style="AlisUst.TLabel"
        ).grid(row=3, column=2, columnspan=2, padx=(0, 6), pady=py, sticky="w")

        # Satır 4: Vade Tarihi | Vade Günü
        ttk.Label(p_fat, text="Vade Tarihi", style="AlisUst.TLabel").grid(
            row=4, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        e_vt = ttk.Entry(p_fat, width=12, style="FaturaUst.TEntry")
        e_vt.insert(
            0,
            tarih_goster(self.fatura.vade_tarihi)
            if self.fatura
            else date.today().strftime("%d.%m.%Y"),
        )
        takvim_entry_bagla(e_vt, on_select=self.vade_tarih_degisti)
        e_vt.grid(row=4, column=1, padx=(0, 8), pady=py, sticky="ew")
        self.girdiler["vade_tarihi"] = e_vt
        ttk.Label(p_fat, text="Vade Günü", style="AlisUst.TLabel").grid(
            row=4, column=2, padx=(0, 6), pady=py, sticky="w"
        )
        e_vg = ttk.Entry(p_fat, width=7, style="FaturaUst.TEntry")
        e_vg.insert(0, str(self.fatura.vade_gunu if self.fatura else 0))
        e_vg.grid(row=4, column=3, padx=0, pady=py, sticky="ew")
        self.girdiler["vade_gunu"] = e_vg
        e_ft.bind("<FocusOut>", self.vade_gun_degisti)
        e_vt.bind("<FocusOut>", self.vade_tarih_degisti)
        e_vg.bind("<KeyRelease>", self.vade_gun_degisti)

        # Satır 5: Durum | Onay
        ttk.Label(p_fat, text="Durum", style="AlisUst.TLabel").grid(
            row=5, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        self.durum = ttk.Combobox(
            p_fat,
            values=("AÇIK", "KAPALI", "İPTAL"),
            state="readonly",
            width=10,
            style="FaturaUst.TCombobox",
        )
        self.durum.grid(row=5, column=1, padx=(0, 8), pady=py, sticky="ew")
        self.durum.set(self.fatura.durum if self.fatura else "AÇIK")
        self.durum.configure(state="disabled")
        ttk.Label(p_fat, text="Onay", style="AlisUst.TLabel").grid(
            row=5, column=2, padx=(0, 6), pady=py, sticky="w"
        )
        self._onay_bilgi_lbl = ttk.Label(p_fat, text="", style="AlisUst.TLabel")
        self._onay_bilgi_lbl.grid(row=5, column=3, padx=0, pady=py, sticky="w")

        # H referansı: Kayıt No kutusu
        try:
            self.update_idletasks()
            self._alis_h_ref = max(
                self._alis_satir_h, int(self.girdiler["fatura_no"].winfo_reqheight())
            )
        except tk.TclError:
            self._alis_h_ref = self._alis_satir_h

        # ========== 3 — Depo, Belge ve Döviz (+ Açıklama) ==========
        p_depo = ttk.LabelFrame(ust, text="Depo, Belge ve Döviz", style="AlisUst.TLabelframe")
        p_depo.grid(row=0, column=2, sticky="nsew", padx=(0, gap))
        self._alis_ust_depo = p_depo
        p_depo.columnconfigure(1, weight=1)
        _satir_yuva(p_depo, 5)

        ttk.Label(p_depo, text="Giriş Deposu", style="AlisUst.TLabel").grid(
            row=0, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        depo_satir = ttk.Frame(p_depo)
        depo_satir.grid(row=0, column=1, columnspan=2, sticky="ew", pady=py)
        depolar = tuple(d.ad for d in StokService.depolar()) or ("ANA DEPO",)
        self.depo = ttk.Combobox(
            depo_satir, values=depolar, state="readonly", width=14, style="FaturaUst.TCombobox"
        )
        self.depo.pack(side="left", fill="x", expand=True)
        if self.fatura and self.fatura.depo in depolar:
            self.depo.set(self.fatura.depo)
        else:
            self.depo.set(depolar[0])
        ttk.Button(depo_satir, text="Yeni", width=5, command=self.depo_ekle, style="FaturaUst.TButton").pack(
            side="left", padx=(4, 0)
        )
        self.girdiler["depo"] = self.depo

        ttk.Label(p_depo, text="Doküman", style="AlisUst.TLabel").grid(
            row=1, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        dok_satir = ttk.Frame(p_depo)
        dok_satir.grid(row=1, column=1, columnspan=2, sticky="ew", pady=py)
        self.dokuman = ttk.Entry(dok_satir, width=14, style="FaturaUst.TEntry")
        self.dokuman.pack(side="left", fill="x", expand=True)
        ttk.Button(dok_satir, text="Seç", width=4, command=self.dokuman_sec, style="FaturaUst.TButton").pack(
            side="left", padx=(4, 0)
        )
        self.girdiler["dokuman"] = self.dokuman

        ttk.Label(p_depo, text="Para Birimi", style="AlisUst.TLabel").grid(
            row=2, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        dov_satir = ttk.Frame(p_depo)
        dov_satir.grid(row=2, column=1, columnspan=2, sticky="ew", pady=py)
        self._doviz_ozet_lbl = ttk.Label(dov_satir, text="TRY", style="AlisUst.TLabel")
        self._doviz_ozet_lbl.pack(side="left")
        self._doviz_ac_btn = ttk.Button(
            dov_satir, text="Döviz / Kur", command=self._doviz_alani_ac_kapat, style="FaturaUst.TButton"
        )
        self._doviz_ac_btn.pack(side="left", padx=(8, 0))

        ttk.Label(p_depo, text="Açıklama", style="AlisUst.TLabel").grid(
            row=3, column=0, padx=(0, 6), pady=py, sticky="w"
        )
        self.girdiler["aciklama"] = ttk.Entry(p_depo, width=22, style="FaturaUst.TEntry")
        self.girdiler["aciklama"].grid(row=3, column=1, columnspan=2, padx=0, pady=py, sticky="ew")

        ttk.Label(
            p_depo,
            text="Stok girişi ve lot bu depoya yazılır.",
            style="AlisUst.TLabel",
            foreground=ftema.IKINCIL,
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=py)

        # ========== 4 — Cari hesap özeti (tüm cari; bu faturanın ödemeleri altta) ==========
        p_borc = ttk.LabelFrame(ust, text="Cari Hesap Özeti", style="AlisUst.TLabelframe")
        p_borc.grid(row=0, column=3, sticky="nsew")
        self._alis_ust_borc = p_borc
        from cari_borc_alacak_ozet import EvrakCariOzetPaneli

        self._cari_borc_alacak = EvrakCariOzetPaneli(
            p_borc,
            bg=ftema.BEYAZ,
            font_fn=lambda boy, kalin: ftema.font(boy, kalin, self),
            tedarikci_modu=True,
            kompakt=True,
        )
        gizli = tk.Frame(p_borc)
        self.girdiler["mevcut_bakiye"] = ttk.Entry(gizli)
        self.girdiler["tahmini_bakiye"] = ttk.Entry(gizli)

        self.after(80, self._alis_ust_yukseklik_esitle)

    def _tedarikci_degisti(self):
        self._form_degisti()
        self._bakiye_guncelle()
        self._toolbar_guncelle()
        self._kaynak_butonlarini_yenile()

    def _tedarikci_listeden_sec(self, _event=None):
        """F10 / sağ tık / Ara: tam tedarikçi listesi (yazılan metinle filtreli açılır)."""
        if self._alis_kilitli() or str(self.tedarikci_ad.cget("state")) == "disabled":
            return "break"
        arama = getattr(self, "_tedarikci_arama", None)
        if arama is not None:
            arama.kapat()
        from app import MusteriSecimDialog

        metin = (self._tedarikci_metin.get() or "").strip()
        if metin == self._secili_tedarikci_adi():
            metin = ""
        try:
            tedarikciler = list(AlisFaturasiService.aktif_tedarikcileri())
        except Exception:
            tedarikciler = []
        for c in tedarikciler:
            _tedarikci_ekle(self.tedarikci_map, c)
        tedarikciler = list(dict.fromkeys(self.tedarikci_map.values()))
        try:
            dialog = MusteriSecimDialog(
                self, musteriler=tedarikciler, baslik="Tedarikçi Seçimi", kayit_adi="tedarikçi",
                ara=metin,
            )
        except Exception as hata:  # noqa: BLE001
            from uygulama_log import hata_yaz

            hata_yaz("Alış faturası — tedarikçi listesi", hata)
            messagebox.showerror("Tedarikçi", f"Tedarikçi listesi açılamadı:\n{hata}", parent=self)
            return "break"
        self._tedarikci_liste_pencere = dialog
        self.wait_window(dialog)
        self._tedarikci_liste_pencere = None
        try:
            self.grab_set()
            self.tedarikci_ad.focus_set()
        except tk.TclError:
            pass
        cari = getattr(dialog, "result", None)
        if cari is not None:
            self._tedarikci_sec(cari)
            self._tedarikci_degisti()
        return "break"

    # ─── tedarikçi seçimi (kart kimliğine bağlı)
    def _secili_tedarikci(self):
        return self.tedarikci_map.get(self.tedarikci.get())

    def _secili_tedarikci_adi(self) -> str:
        cari = self._secili_tedarikci()
        return (cari.unvan or "").strip() if cari is not None else ""

    def _tedarikci_gorunumu_esitle(self) -> None:
        cari = self._secili_tedarikci()
        kod_w = getattr(self, "_tedarikci_kod", None) or getattr(self, "_tedarikci_kod_lbl", None)
        try:
            if cari is not None:
                if (self._tedarikci_metin.get() or "").strip() != (cari.unvan or "").strip():
                    self._tedarikci_metin.set(cari.unvan or "")
                kod = cari.cari_kodu or ""
            else:
                metin = (self._tedarikci_metin.get() or "").strip()
                kod = "— geçerli kart seçin" if metin else "— seçilmedi"
            if kod_w is None:
                return
            if isinstance(kod_w, (ttk.Entry, tk.Entry)):
                once = str(kod_w.cget("state") or "readonly")
                kod_w.configure(state="normal")
                kod_w.delete(0, "end")
                kod_w.insert(0, kod)
                kod_w.configure(state="readonly" if once != "disabled" else "disabled")
            else:
                kod_w.configure(
                    text=kod,
                    foreground=ftema.LACIVERT if cari is not None else "#B45309",
                )
        except (tk.TclError, AttributeError):
            pass

    def _tedarikci_aramadan_sec(self, cari) -> None:
        from cari_arama_alani import cari_bakiye_label_yaz

        self._tedarikci_sec(cari)
        self._tedarikci_degisti()
        onbellek = getattr(getattr(self, "_tedarikci_arama", None), "_bakiyeler", None)
        cari_bakiye_label_yaz(getattr(self, "_tedarikci_bakiye_lbl", None), cari, bakiyeler=onbellek)

    def _tedarikci_secimi_temizle(self) -> None:
        """Ad elle değiştirildi: eski kart kimliği bağlı kalmasın."""
        from cari_arama_alani import cari_bakiye_label_yaz

        cari_bakiye_label_yaz(getattr(self, "_tedarikci_bakiye_lbl", None), None)
        if not self.tedarikci.get():
            return
        self.tedarikci.set("")
        self._tedarikci_degisti()
        self._kaynak_butonlarini_yenile()

    def yeni_tedarikci_ekle(self):
        """Mevcut tedarikçi cari kartını açar; kaydedilirse faturada seçer. İptalde değişiklik yok."""
        if self._kilit_uyar():
            return None
        from database.access import yetki_var

        if not yetki_var("cari_duzenleme", "yeni_kayit"):
            messagebox.showwarning("Yetki", "Cari kart oluşturma yetkiniz yok.", parent=self)
            return None
        arama = getattr(self, "_tedarikci_arama", None)
        if arama is not None:
            arama.kapat()
        ad = (self._tedarikci_metin.get() or "").strip()
        if ad == self._secili_tedarikci_adi():
            ad = ""
        try:
            from cari_kart_ui import CariDialog

            dialog = CariDialog(self, cari_turu="Tedarikçi", secim_icin=True, yeni_kayit=True)
            self._yeni_tedarikci_pencere = dialog
            if ad and "unvan" in getattr(dialog, "degerler", {}):
                try:
                    w = dialog.degerler["unvan"]
                    w.delete(0, "end")
                    w.insert(0, ad)
                except (tk.TclError, AttributeError):
                    pass
            arama = getattr(dialog, "_unvan_arama", None)
            if arama is not None:
                arama.aramayi_kes()
            self.wait_window(dialog)
            yeni = getattr(dialog, "result", None)
        except Exception as hata:  # noqa: BLE001
            from uygulama_log import hata_yaz

            hata_yaz("Alış faturası — Yeni Tedarikçi", hata)
            messagebox.showerror("Yeni Tedarikçi", f"Tedarikçi kartı açılamadı:\n{hata}", parent=self)
            return None
        self._yeni_tedarikci_pencere = None
        try:
            self.grab_set()
            self.lift()
        except tk.TclError:
            pass
        if yeni is None or not getattr(yeni, "id", None):
            return None
        from database.cari_service import CariService

        if not CariService.evrak_cari_mi(getattr(yeni, "cari_turu", None)):
            messagebox.showwarning(
                "Yeni Cari",
                "Kaydedilen kart belge carisi değil (stok/ürün kartı seçilemez).",
                parent=self,
            )
            return None
        if not getattr(yeni, "aktif", True):
            messagebox.showwarning("Yeni Cari", "Kaydedilen cari kartı pasif; seçilmedi.", parent=self)
            return None
        self._tedarikci_sec(yeni)
        self._tedarikci_degisti()
        return yeni

    def _tedarikci_evraklari(self):
        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        if not tedarikci:
            messagebox.showinfo("Tedarikçi", "Önce tedarikçi seçin.", parent=self)
            return
        from tedarikci_evrak_ui import TedarikciEvraklariDialog

        self.wait_window(TedarikciEvraklariDialog(self, tedarikci))

    def _mukerrer_uyar(self, _event=None):
        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        no = self.girdiler["tedarikci_fatura_no"].get().strip()
        if not tedarikci or not no:
            return
        try:
            mevcut = AlisFaturasiService.mukerrer_kontrol(
                tedarikci.id, no, getattr(self.fatura, "id", None) if self.fatura else None
            )
        except Exception:
            return
        if mevcut:
            self._mukerrer_kaydi_goster(mevcut[0], mevcut[1], no)

    def _mukerrer_kaydi_goster(self, fatura_id: int, kayit_no: str, ted_no: str):
        fatura = AlisFaturasiService.getir(fatura_id)
        ayrinti = ""
        if fatura is not None:
            cari = getattr(getattr(fatura, "cari", None), "unvan", "") or ""
            ayrinti = (
                f"Cari: {cari}\n"
                f"Fatura numarası: {getattr(fatura, 'tedarikci_fatura_no', None) or ted_no}\n"
                f"Tarih: {getattr(fatura, 'fatura_tarihi', '')}\n"
                f"Tutar: {getattr(fatura, 'tl_genel_toplam', '')}\n"
                f"Durum: {getattr(fatura, 'durum', '')}\n"
                f"Kayıt no: {kayit_no}\n"
            )
        if messagebox.askyesno(
            "Mükerrer tedarikçi faturası",
            "Bu tedarikçi için bu numaralı fatura zaten kayıtlı. Yeni kayıt oluşturulmadı.\n"
            f"{ayrinti}Mevcut faturayı açmak ister misiniz?",
            parent=self,
        ):
            fatura = AlisFaturasiService.getir(fatura_id)
            if fatura:
                self.wait_window(AlisFaturasiDialog(self, fatura=fatura, cari_ac=self.cari_ac))

    def _doviz_alani_ac_kapat(self):
        cerceve = self._doviz_cerceve
        if cerceve.winfo_manager():
            cerceve.pack_forget()
        else:
            cerceve.pack(fill="x", pady=(0, 6), after=self._fatura_ust_panel)

    def _doviz_gorunumu_guncelle(self):
        pb = (self._doviz_para_birimi.get() if hasattr(self, "_doviz_para_birimi") else "TRY") or "TRY"
        self._doviz_ozet_lbl.configure(text=pb.upper())
        if pb.upper() != "TRY" and not self._doviz_cerceve.winfo_manager():
            self._doviz_alani_ac_kapat()

    def _satir_olustur(self, parent):
        butonlar = ttk.Frame(parent)
        butonlar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(
            butonlar,
            text="Son satıra barkod okutun, ürün kodu veya adı yazın · F10 stok listesi · "
            "F6 yeni stok · Enter/Tab alanlar arasında ilerler · sağ tık: satır işlemleri",
            foreground="#627D98",
        ).pack(side="left")
        ttk.Button(butonlar, text="Kolon Ayarları", command=self._alis_kolon_ayarlari_ac).pack(side="right", padx=4)
        self.yeni_stok_btn = ttk.Button(
            butonlar, text="Yeni Stok Oluştur (F6)", command=self.yeni_stok_olustur
        )
        self.yeni_stok_btn.pack(side="right", padx=4)
        self._alis_kaynak_stilleri_kur()
        self._alis_kaynak_aciklama = ttk.Label(butonlar, text="", foreground="#9A3412")
        self._alis_kaynak_aciklama.pack(side="right", padx=(0, 6))
        self._alis_irsaliye_getir_btn = ttk.Button(
            butonlar,
            text="İrsaliyeden Getir (Alt+I)",
            command=self._alis_irsaliyeden_getir,
            style="AlisKaynakNotr.TButton",
            width=36,
        )
        self._alis_irsaliye_getir_btn.pack(side="right", padx=4)
        self._alis_siparis_getir_btn = ttk.Button(
            butonlar,
            text="Siparişten Getir (Alt+S)",
            command=self._alis_siparisten_getir,
            style="AlisKaynakNotr.TButton",
            width=36,
        )
        self._alis_siparis_getir_btn.pack(side="right", padx=4)
        self._kaynak_sayim_nesil = 0
        if hasattr(self, "sube"):
            self.sube.bind("<<ComboboxSelected>>", self._kaynak_sube_degisti, add="+")
        self._kaynak_butonlarini_yenile()
        ttk.Button(butonlar, text="Çoklu İskonto", command=self._alis_iskonto_ac).pack(side="right", padx=4)
        ttk.Button(butonlar, text="Araya Satır Ekle", command=self._alis_araya_ekle).pack(side="right", padx=4)
        ttk.Button(butonlar, text="Satırı Sil (Del)", command=self.satir_sil).pack(side="right", padx=4)
        self.bind("<Alt-s>", self._alis_siparisten_getir)
        self.bind("<Alt-S>", self._alis_siparisten_getir)
        self.bind("<Alt-i>", self._alis_irsaliyeden_getir)
        self.bind("<Alt-I>", self._alis_irsaliyeden_getir)

        # Firma/kullanıcı kolon tercihleri (displaycolumns; values kesilmez)
        from fatura_satir_kolon_prefs import EKRAN_ALIS, evrak_kolonlari_kur

        self.satir_tablosu = ttk.Treeview(parent, show="headings", height=10, style=ALIS_TABLO_STILI)
        evrak_kolonlari_kur(self, self.satir_tablosu, EKRAN_ALIS)
        dikey = ttk.Scrollbar(parent, orient="vertical", command=self.satir_tablosu.yview)
        yatay = ttk.Scrollbar(parent, orient="horizontal", command=self.satir_tablosu.xview)
        self.satir_tablosu.configure(yscrollcommand=dikey.set, xscrollcommand=yatay.set)
        self.satir_tablosu.grid(row=1, column=0, sticky="nsew")
        dikey.grid(row=1, column=1, sticky="ns")
        yatay.grid(row=2, column=0, sticky="ew")
        parent.rowconfigure(1, weight=1)
        parent.columnconfigure(0, weight=1)
        try:
            from treeview_excel_cizgi import excel_cizgi_bagla

            self.after_idle(
                lambda: excel_cizgi_bagla(
                    self,
                    self.satir_tablosu,
                    style_name=ALIS_TABLO_STILI,
                    bag_adi="alis_fatura",
                )
            )
        except Exception:
            pass
        self._alis_fatura_girisi_kur()

        # Açık zemin sticky alt özet (satış düzeni) — Toplevel çocuğu olmalı
        self._alis_alt_ozet_kur()

    def _alis_alt_ozet_kur(self):
        """Satıştaki gibi açık zemin: solda Notlar/Ödemeler, sağda hizalı toplamlar + Net."""
        # Sticky taşıyıcı önce; toplam paneli onun gerçek çocuğu olmalı (pack(in_=) kardeş örtmesi yok).
        alt = getattr(self, "_alis_sticky_alt", None)
        if alt is None or not alt.winfo_exists():
            alt = tk.Frame(self, bg=ftema.ACIK_BG)
            self._alis_sticky_alt = alt
        dis = tk.Frame(alt, bg=ftema.ACIK_BG, padx=4, pady=2)
        self._alis_toplam_cerceve = dis
        self._alis_satir_brut = Decimal("0")
        self._alis_net_toplam = Decimal("0")
        self._fatura_persisted = bool(
            getattr(self, "fatura", None) and getattr(self.fatura, "id", None)
        )

        kart = tk.Frame(dis, bg=ftema.BEYAZ, highlightthickness=1, highlightbackground=ftema.CIZGI)
        kart.pack(fill="x", expand=True, padx=2, pady=2)
        kart.columnconfigure(0, weight=3)
        kart.columnconfigure(1, weight=2)

        sol = tk.Frame(kart, bg=ftema.BEYAZ)
        sol.grid(row=0, column=0, sticky="nsew", padx=(6, 4), pady=4)
        try:
            stil = ttk.Style(self)
            stil.configure(
                "AlisDetay.TNotebook",
                background=ftema.BEYAZ,
                borderwidth=0,
                tabmargins=(0, 0, 0, 0),
            )
            stil.configure(
                "AlisDetay.TNotebook.Tab",
                padding=(10, 2),
                font=ftema.font(9, "bold", root=self),
            )
        except tk.TclError:
            pass
        nb = ttk.Notebook(sol, style="AlisDetay.TNotebook")
        nb.pack(fill="both", expand=True)
        not_fr = ttk.Frame(nb, padding=4)
        odeme_fr = ttk.Frame(nb, padding=4)
        nb.add(not_fr, text="Ayrıntılı Notlar")
        nb.add(odeme_fr, text="Bu Faturanın Ödemeleri")
        if "aciklama" not in self.girdiler:
            self.girdiler["aciklama"] = ttk.Entry(not_fr)
        self.ayrintili_notlar = tk.Text(not_fr, height=2, width=40, relief="flat", bd=0)
        self.ayrintili_notlar.pack(fill="both", expand=True)
        kolonlar = ("tarih", "tutar", "sekil", "hesap", "belge", "durum", "aciklama")
        self.odeme_tablosu = ttk.Treeview(odeme_fr, columns=kolonlar, show="headings", height=2)
        for kolon, baslik, genislik in (
            ("tarih", "Tarih", 90),
            ("tutar", "Tutar", 90),
            ("sekil", "Ödeme Şekli", 110),
            ("hesap", "Kart / Hesap", 140),
            ("belge", "Belge No", 120),
            ("durum", "Durum", 80),
            ("aciklama", "Açıklama", 160),
        ):
            self.odeme_tablosu.heading(kolon, text=baslik)
            self.odeme_tablosu.column(kolon, width=genislik)
        self.odeme_tablosu.pack(fill="both", expand=True)
        odeme_alt = ttk.Frame(odeme_fr)
        odeme_alt.pack(fill="x", pady=(4, 0))
        self._odeme_ekle_btn = ttk.Button(odeme_alt, text="Ödeme Ekle", command=self.odeme_ekle)
        self._odeme_ekle_btn.pack(side="left")
        self._odeme_duzenle_btn = ttk.Button(odeme_alt, text="Ödeme Düzenle", command=self.odeme_duzenle)
        self._odeme_duzenle_btn.pack(side="left", padx=6)
        self._odeme_kaldir_btn = ttk.Button(odeme_alt, text="Ödeme Kaldır", command=self.odeme_kaldir)
        self._odeme_kaldir_btn.pack(side="left")
        self.odeme_ozet = ttk.Label(odeme_fr, text="Bu fatura — Ödenen: 0,00 TL | Kalan: 0,00 TL")
        self.odeme_ozet.pack(anchor="w", pady=(2, 0))

        sag = tk.Frame(kart, bg=ftema.BEYAZ)
        sag.grid(row=0, column=1, sticky="ne", padx=(4, 8), pady=4)
        self._alis_ozet_lbls: dict[str, tk.Label] = {}
        kucuk = ftema.font(9, root=self)
        kalin = ftema.font(9, "bold", root=self)
        ozet_satirlar = (
            (0, 0, "ara", "Ara Toplam"),
            (1, 0, "iskonto", "İskonto"),
            (2, 0, "brut", "Brüt Toplam"),
            (0, 1, "matrah", "KDV Matrahı"),
            (1, 1, "kdv", "KDV"),
            (2, 1, "doviz", "Döviz Karşılığı"),
        )
        for satir, grup, anahtar, baslik in ozet_satirlar:
            k = grup * 3
            tk.Label(
                sag, text=baslik, bg=ftema.BEYAZ, fg=ftema.IKINCIL, font=kucuk, anchor="e"
            ).grid(row=satir, column=k, sticky="e", padx=(12 if grup else 0, 6), pady=0)
            deger = tk.Label(
                sag,
                text="—" if anahtar == "doviz" else "0,00 TL",
                bg=ftema.BEYAZ,
                fg=ftema.METIN,
                font=kalin,
                anchor="e",
                width=14,
            )
            deger.grid(row=satir, column=k + 1, sticky="e", pady=0)
            self._alis_ozet_lbls[anahtar] = deger
        tk.Frame(sag, bg=ftema.CIZGI, height=1).grid(
            row=3, column=0, columnspan=6, sticky="ew", pady=(4, 2)
        )
        tk.Label(
            sag,
            text="Net Toplam",
            bg=ftema.BEYAZ,
            fg=ftema.LACIVERT,
            font=ftema.font(11, "bold", root=self),
            anchor="e",
        ).grid(row=4, column=0, columnspan=4, sticky="e", padx=(0, 8))
        self._alis_net_lbl = tk.Label(
            sag,
            text="0,00 TL",
            bg=ftema.BEYAZ,
            fg=ftema.LACIVERT,
            font=ftema.font(13, "bold", root=self),
            anchor="e",
            width=14,
        )
        self._alis_net_lbl.grid(row=4, column=4, columnspan=2, sticky="e")
        self._alis_brut_lbl = self._alis_ozet_lbls["brut"]
        # Geriye uyumluluk
        self.satir_ozet = tk.Label(sag, text="", bg=ftema.BEYAZ, fg=ftema.IKINCIL, font=kucuk)

        dugme = tk.Frame(dis, bg=ftema.ACIK_BG)
        dugme.pack(fill="x", padx=4, pady=(0, 2))
        ftema.oval_buton(dugme, "Kapat (Esc)", self.kapat_istegi, rol="yardimci", grup="dis").pack(
            side="right", padx=(8, 0)
        )
        self._alt_kaydet_btn = ftema.oval_buton(
            dugme, "Kaydet (F1)", self.kaydet, rol="kaydet", grup="dis"
        )
        self._alt_kaydet_btn.pack(side="right", padx=(8, 0))

    def _odeme_olustur(self, parent):
        """Eski çağrılar için yedek — sticky alt özet kurulmuşsa no-op."""
        if getattr(self, "odeme_tablosu", None) is not None:
            return
        cerceve = ttk.LabelFrame(parent, text="ÖDEMELER", padding=8)
        cerceve.grid(row=0, column=0, sticky="nsew")
        kolonlar = ("tarih", "tutar", "sekil", "hesap", "aciklama")
        self.odeme_tablosu = ttk.Treeview(cerceve, columns=kolonlar, show="headings", height=6)
        for kolon, baslik in zip(kolonlar, ("Tarih", "Tutar", "Ödeme Şekli", "Hesap", "Açıklama")):
            self.odeme_tablosu.heading(kolon, text=baslik)
            self.odeme_tablosu.column(kolon, width=140)
        self.odeme_tablosu.pack(fill="both", expand=True)
        alt = ttk.Frame(cerceve)
        alt.pack(fill="x", pady=8)
        ttk.Button(alt, text="Ödeme Ekle", command=self.odeme_ekle).pack(side="left")
        ttk.Button(alt, text="Ödeme Düzenle", command=self.odeme_duzenle).pack(side="left", padx=8)
        ttk.Button(alt, text="Ödeme Kaldır", command=self.odeme_kaldir).pack(side="left")
        self.odeme_ozet = ttk.Label(cerceve, text="Ödenen: 0,00 TL | Kalan: 0,00 TL")
        self.odeme_ozet.pack(anchor="w")

    def _notlar_olustur(self, parent):
        """Eski çağrılar için yedek — sticky alt özet kurulmuşsa no-op."""
        if getattr(self, "ayrintili_notlar", None) is not None:
            return
        cerceve = ttk.LabelFrame(parent, text="AYRINTILI NOTLAR", padding=8)
        cerceve.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        if "aciklama" not in self.girdiler:
            self.girdiler["aciklama"] = ttk.Entry(cerceve)
        self.ayrintili_notlar = tk.Text(cerceve, height=5, width=45)
        self.ayrintili_notlar.pack(fill="both", expand=True, pady=(2, 0))

    def _readonly_yaz(self, alan, deger):
        w = self.girdiler[alan]
        w.configure(state="normal")
        w.delete(0, "end")
        w.insert(0, deger)
        w.configure(state="readonly")

    def _entry_yaz(self, alan, deger):
        self.girdiler[alan].delete(0, "end")
        self.girdiler[alan].insert(0, deger)

    def _tedarikci_sec(self, cari):
        anahtar = _tedarikci_ekle(self.tedarikci_map, cari)
        if anahtar:
            self.tedarikci.set(anahtar)
            self._tedarikci_gorunumu_esitle()
        self._kaynak_butonlarini_yenile()

    def depo_ekle(self):
        ad = simpledialog.askstring("Yeni Depo", "Depo adı:", parent=self)
        if not ad:
            return
        try:
            depo = StokService.depo_ekle(ad)
        except ValueError as hata:
            messagebox.showerror("Depo eklenemedi", str(hata), parent=self)
            return
        self.depo["values"] = tuple(d.ad for d in StokService.depolar())
        self.depo.set(depo.ad)

    def vade_gun_degisti(self, _event=None):
        try:
            fatura_tarihi = datetime.strptime(self.girdiler["fatura_tarihi"].get(), "%d.%m.%Y").date()
            vade_tarihi = fatura_tarihi + timedelta(days=int(self.girdiler["vade_gunu"].get() or 0))
        except (ValueError, TypeError):
            return
        self._entry_yaz("vade_tarihi", tarih_goster(vade_tarihi))
        self._toplamlari_guncelle()

    def vade_tarih_degisti(self, _event=None):
        try:
            fatura_tarihi = datetime.strptime(self.girdiler["fatura_tarihi"].get(), "%d.%m.%Y").date()
            vade_tarihi = datetime.strptime(self.girdiler["vade_tarihi"].get(), "%d.%m.%Y").date()
        except ValueError:
            return
        self.girdiler["vade_gunu"].delete(0, "end")
        self.girdiler["vade_gunu"].insert(0, str((vade_tarihi - fatura_tarihi).days))
        self._toplamlari_guncelle()

    def dokuman_sec(self):
        yol = filedialog.askopenfilename(parent=self, title="Faturaya doküman ekle")
        if yol:
            self.dokuman.delete(0, "end")
            self.dokuman.insert(0, yol)

    def cariye_git(self):
        cari = self.tedarikci_map.get(self.tedarikci.get())
        if not cari:
            messagebox.showinfo("Cari", "Önce tedarikçi seçin.", parent=self)
            return
        if self.cari_ac:
            self.cari_ac(cari)
        else:
            messagebox.showinfo("Cari", "Cari kartı bu ekrandan açılamıyor.", parent=self)

    def _onerilen_lot(self):
        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        adi = tedarikci.unvan if tedarikci else ""
        try:
            tarih = datetime.strptime(self.girdiler["fatura_tarihi"].get(), "%d.%m.%Y").date()
        except ValueError:
            tarih = date.today()
        return StokService.otomatik_lot_no(adi, tarih)

    # ─── satır içi ürün girişi
    def _alis_fatura_girisi_kur(self):
        from satir_ici_urun_giris import HucreAlani, SatirHucreDuzenleyici, SatirIciUrunGirisi, iskonto_metni, sayi_metni

        self._satir_ici_giris = SatirIciUrunGirisi(
            self,
            self.satir_tablosu,
            urun_ekle=self._alis_fatura_urun_ekle,
            kolonlar={"barkod": "barkod", "kod": "kod", "ad": "ad"},
            urun_degistir=self._alis_fatura_urun_degistir,
            miktara_git=lambda idx: self._hucre.duzenle(idx, "miktar"),
            fiyat_turu="alis",
            alis_fiyati=lambda kod: StokService.son_alis_fiyati(kod, None),
            satir_menusu=self._alis_fatura_satir_menusu,
            ilk_rol="barkod",
            kilitli=self._alis_kilitli,
            yeni_stok_eklendi=self._yeni_stok_faturaya_ekle,
            **satin_alma_satir_ozellikleri(self),
        )

        def _fiyat_degeri(i):
            s = self.satirlar[i]
            if self._alis_doviz_aktif() and s.get("birim_fiyat_doviz") not in (None, ""):
                return sayi_metni(s["birim_fiyat_doviz"])
            return sayi_metni(s.get("birim_fiyat", s.get("birim_alis_fiyati", 0)) or 0)

        self._hucre = SatirHucreDuzenleyici(
            self,
            self.satir_tablosu,
            [
                HucreAlani("aciklama", "metin", deger=lambda i: self.satirlar[i].get("aciklama") or ""),
                HucreAlani("miktar", deger=lambda i: sayi_metni(self.satirlar[i].get("miktar") or 0)),
                HucreAlani("birim", "secim", secenekler=self._alis_fatura_birimleri),
                HucreAlani("fiyat", deger=_fiyat_degeri),
                HucreAlani("iskonto", "iskonto3", deger=lambda i: iskonto_metni(self.satirlar[i])),
                HucreAlani("kdv", "secim", secenekler=lambda _i: ("0", "1", "10", "20"), serbest=True,
                           deger=lambda i: sayi_metni(self.satirlar[i].get("kdv_orani") or 0)),
                HucreAlani("lot", "metin", deger=lambda i: self.satirlar[i].get("lot_no") or ""),
                HucreAlani("toplam", deger=lambda i: sayi_metni(self._alis_satir_net_tutari(i))),
            ],
            uygula=self.alis_fatura_hucre_uygula,
            satir_sayisi=lambda: len(self.satirlar),
            bitince=self._satir_ici_giris.odakla,
            kilitli=self._alis_kilitli,
        )
        self.satir_tablosu.bind("<Delete>", lambda _e: self.satir_sil())
        self.bind("<F6>", self.yeni_stok_olustur)
        self._satir_ici_giris.tabloya_ekle()
        from fiyat_kaynagi_ui import fiyat_notu_bagla

        fiyat_notu_bagla(self, self.satir_tablosu, lambda: self.satirlar)

    def yeni_stok_olustur(self, _event=None):
        """Stokta olmayan ürün için hızlı stok kartı; kaydedilirse faturaya eklenir."""
        if self._kilit_uyar():
            return "break"
        giris = getattr(self, "_satir_ici_giris", None)
        if giris is None:
            return "break"
        try:
            giris.yeni_stok_karti()
        except Exception as hata:  # noqa: BLE001
            from uygulama_log import hata_yaz

            hata_yaz("Alış faturası — Yeni Stok Oluştur", hata)
            messagebox.showerror("Yeni Stok", f"Stok kartı penceresi açılamadı:\n{hata}", parent=self)
        return "break"

    def _yeni_stok_faturaya_ekle(self, stok) -> None:
        """Hızlı stok kartı kaydedildi ama satır eklenmediyse karttaki ürünü satıra alır."""
        giris = getattr(self, "_satir_ici_giris", None)
        if giris is None or stok is None or self._alis_kilitli():
            return
        giris.stoktan_ekle(stok)

    def _alis_editorleri_uygula(self) -> None:
        """Kayıt öncesi açık hücreyi yazar; yarım kalan arama metni satır olmaz."""
        if not self._hucre.bekleyeni_uygula():
            raise ValueError("Düzenlenen hücredeki değer geçersiz; düzeltin veya Esc ile vazgeçin.")
        self._satir_ici_giris.bekleyeni_uygula()

    @staticmethod
    def _alis_hesap_satiri(veri: dict) -> dict:
        """Belge toplamı ile satır kolonlarının ortak hesap girdisi."""
        return {
            "miktar": veri.get("miktar", 0),
            "birim_fiyat": veri.get("birim_fiyat", veri.get("birim_alis_fiyati", 0)),
            "iskonto_orani": veri.get("iskonto_orani", 0),
            "iskonto_orani_2": veri.get("iskonto_orani_2", 0),
            "iskonto_orani_3": veri.get("iskonto_orani_3", 0),
            "kdv_orani": veri.get("kdv_orani", 0),
            "fiyat_kdv_dahil": bool(veri.get("fiyat_kdv_dahil")),
        }

    def _alis_satir_net_tutari(self, idx: int):
        """Satır toplamı (KDV dahil) — belge toplamına giren tutar."""
        return AlisFaturasiService.toplam([self._alis_hesap_satiri(self.satirlar[idx])])["genel_toplam"]

    def _alis_doviz_metinleri(self, veri: dict, fiyat) -> dict:
        """Belge dövizi, kuru ve dövizli birim fiyat (tutar kolonları TL kalır)."""
        esas = " dahil" if veri.get("fiyat_kdv_dahil") else " +KDV"
        if not self._alis_doviz_aktif():
            return {"para_birimi": "TRY", "kur": "1", "fiyat_doviz": f"{fiyat_birim_goster(fiyat)} TRY{esas}"}
        pb = self._doviz_para_birimi.get().upper()
        try:
            kur = (self._doviz_kur.get() or "").strip()
        except (AttributeError, tk.TclError):
            kur = ""
        doviz = veri.get("birim_fiyat_doviz")
        if doviz in (None, ""):
            try:
                kur_d = decimal(kur or 0, "Kur")
            except ValueError:
                kur_d = Decimal("0")
            doviz = decimal(fiyat, "Fiyat") / kur_d if kur_d > 0 else None
        return {
            "para_birimi": pb, "kur": kur,
            "fiyat_doviz": f"{fiyat_birim_goster(doviz)} {pb}{esas}" if doviz is not None else "",
        }

    def _alis_doviz_aktif(self) -> bool:
        pb = getattr(self, "_doviz_para_birimi", None)
        try:
            return bool(pb) and (pb.get() or "TRY").upper() != "TRY"
        except (tk.TclError, AttributeError):
            return False

    def _satir_toplu_yenile(self):
        self._satir_listesini_yenile()
        if hasattr(self, "_doviz_para_birimi"):
            doviz_ozet_guncelle(self)

    def _alis_fatura_yenile(self):
        from satir_ici_urun_giris import toplu_ekleme_mi

        if not getattr(self, "_fatura_yukleniyor", False):
            self._form_degisti()
        if not toplu_ekleme_mi(self):
            self._satir_toplu_yenile()

    @staticmethod
    def _alis_fatura_bagli(s: dict) -> bool:
        return bool(s.get("siparis_satiri_id") or s.get("irsaliye_satiri_id") or s.get("konsinye_teslim_satiri_id"))

    def _alis_fatura_birimleri(self, idx: int) -> list[str]:
        s = self.satirlar[idx]
        if self._alis_fatura_bagli(s):
            return [s.get("birim") or "Adet"]
        kod = (s.get("urun_kodu") or "").strip()
        try:
            from birim_secim_ui import evrak_birim_secenekleri
            from fatura_satir_birim_service import _stok_yukle, stok_aktif_birimleri

            # Faturada yalnız stok kartının birimleri; kartsız satırda genel birim listesi
            if kod and _stok_yukle(kod) is not None:
                return stok_aktif_birimleri(kod)
            return evrak_birim_secenekleri(kod) or list(BIRIM_SECENEKLERI)
        except Exception:
            return list(BIRIM_SECENEKLERI)

    def _alis_fatura_satiri(self, degerler) -> dict:
        from fiyat_kaynagi_ui import alis_fiyati_coz, sonucu_satira_yaz

        kod = ((degerler[0] if degerler else "") or "").strip()
        if not kod:
            raise ValueError("Ürün kodu boş.")
        birim = (degerler[2] if len(degerler) > 2 else "") or "Adet"
        stok = StokService.stok_kodla_getir(kod, kapsam="aktif")
        # Yeni alış satırı KDV %0; stok kartı / ürün seçimi oranı otomatik yazmaz
        kdv_metin = "0"
        # Fiyat belge para biriminde gelir; doviz_satir_kaydet_oncesi başlık kuruyla TL'ye çevirir
        sonuc = alis_fiyati_coz(self, kod, birim, decimal(kdv_metin or 0, "KDV", Decimal("0")))
        fiyat = sonuc.fiyat if sonuc.fiyat is not None else Decimal("0")
        lot = self._onerilen_lot()
        pid = degerler[7] if len(degerler) > 7 else None
        try:
            pid = int(pid) if pid not in (None, "") else None
        except (TypeError, ValueError):
            pid = None
        if pid is None and stok is not None:
            try:
                pid = int(getattr(stok, "id", 0) or 0) or None
            except (TypeError, ValueError):
                pid = None
        veri = {
            "barkod": (getattr(stok, "barkod", None) or "") if stok else "",
            "urun_kodu": kod,
            "urun_adi": (degerler[1] if len(degerler) > 1 else "") or "",
            "aciklama": "",
            "miktar": "1",
            "birim": birim,
            "birim_fiyat": f"{fiyat:f}",
            "birim_alis_fiyati": f"{fiyat:f}",
            "iskonto_orani": "0", "iskonto_orani_2": "0", "iskonto_orani_3": "0",
            "kdv_orani": kdv_metin,
            "lot_no": lot,
            "lot_girisi": lot,
        }
        if pid:
            veri["product_id"] = pid
            veri["stok_id"] = pid
        sonucu_satira_yaz(veri, sonuc)
        return doviz_satir_kaydet_oncesi(self, veri)

    def _alis_fatura_fiyati_yenile(self, idx: int) -> None:
        from fiyat_kaynagi_ui import alis_fiyati_coz, fiyat_notu_goster, sonucu_satira_yaz, yenileme_onayi

        if self._kilit_uyar() or not (0 <= idx < len(self.satirlar)):
            return
        s = self.satirlar[idx]
        if self._alis_fatura_bagli(s):
            messagebox.showinfo(
                "Fiyatı Yenile", "Sipariş / irsaliyeden gelen satırın anlaşılan fiyatı korunur.", parent=self
            )
            return
        if not yenileme_onayi(self, s):
            return
        sonuc = alis_fiyati_coz(self, s.get("urun_kodu") or "", s.get("birim") or "", decimal(
            s.get("kdv_orani") or 0, "KDV", Decimal("0")))
        yeni = dict(s)
        if sonuc.fiyat is not None:
            yeni["birim_fiyat"] = yeni["birim_alis_fiyati"] = f"{sonuc.fiyat:f}"
            yeni.pop("birim_fiyat_doviz", None)
            yeni = doviz_satir_kaydet_oncesi(self, yeni)
        sonucu_satira_yaz(yeni, sonuc)
        self.satirlar[idx] = yeni
        self._alis_fatura_yenile()
        fiyat_notu_goster(self, self.satir_tablosu, yeni)

    def _alis_fatura_urun_ekle(self, degerler, konum):
        from satir_ici_urun_giris import birlesecek_satir, giris_bileseni

        if self._alis_kilitli():
            raise ValueError("Onaylı veya iptal faturaya satır eklenemez. Onaylı faturada «Düzelt» kullanın.")
        veri = self._alis_fatura_satiri(degerler)
        giris = giris_bileseni(self)
        if giris is not None and giris.son_islem == "barkod" and konum is None:
            idx = birlesecek_satir(
                self.satirlar, veri, fiyat_alani="birim_fiyat",
                ek_alanlar=("iskonto_orani", "iskonto_orani_2", "iskonto_orani_3"),
            )
            if idx is not None:
                s = self.satirlar[idx]
                s["miktar"] = str(decimal(s.get("miktar") or 0, "Miktar", Decimal("0")) + 1)
                self._alis_fatura_yenile()
                return idx
        if konum is not None and 0 <= konum <= len(self.satirlar):
            self.satirlar.insert(konum, veri)
            idx = konum
        else:
            self.satirlar.append(veri)
            idx = len(self.satirlar) - 1
        self._alis_fatura_yenile()
        from fiyat_kaynagi_ui import fiyat_notu_goster

        fiyat_notu_goster(self, self.satir_tablosu, veri)
        return idx

    def _alis_fatura_urun_degistir(self, idx: int, degerler) -> bool:
        if not (0 <= idx < len(self.satirlar)) or self._kilit_uyar():
            return False
        eski = self.satirlar[idx]
        if self._alis_fatura_bagli(eski):
            messagebox.showwarning(
                "Bağlı satır", "Sipariş / irsaliyeden gelen satırın ürünü değiştirilemez.", parent=self
            )
            return False
        try:
            veri = self._alis_fatura_satiri(degerler)
        except ValueError as hata:
            messagebox.showwarning("Ürün", str(hata), parent=self)
            return False
        miktar, birim, birim_uyumsuz = _alis_miktar_birim_koru(eski, veri)
        veri["miktar"] = f"{miktar:f}"
        veri["birim"] = birim
        if (birim or "") != ((eski.get("birim") or "").strip() or "Adet"):
            try:
                from fiyat_kaynagi_ui import alis_fiyati_coz, sonucu_satira_yaz

                sonuc = alis_fiyati_coz(
                    self, veri.get("urun_kodu") or "", birim,
                    decimal(veri.get("kdv_orani") or 0, "KDV", Decimal("0")),
                )
                if sonuc.fiyat is not None:
                    veri["birim_fiyat"] = veri["birim_alis_fiyati"] = f"{sonuc.fiyat:f}"
                    veri.pop("birim_fiyat_doviz", None)
                    veri = doviz_satir_kaydet_oncesi(self, veri)
                sonucu_satira_yaz(veri, sonuc)
            except Exception:
                pass
        veri["aciklama"] = eski.get("aciklama") or ""
        if eski.get("satir_id"):
            veri["satir_id"] = eski["satir_id"]
        veri["lot_no"] = eski.get("lot_no") or veri.get("lot_no")
        veri["lot_girisi"] = veri["lot_no"]
        # Ürün değişince kullanıcının satır KDV oranını koru
        if eski.get("kdv_orani") not in (None, ""):
            veri["kdv_orani"] = eski.get("kdv_orani")
        self.satirlar[idx] = veri
        self._alis_fatura_yenile()
        if birim_uyumsuz:
            messagebox.showinfo(
                "Birim",
                f"Eski birim «{eski.get('birim') or ''}» yeni üründe uyumlu değil.\n"
                f"Miktar 1 {birim} olarak ayarlandı — uygun birim ve miktarı siz belirleyin.",
                parent=self,
            )
            try:
                self._hucre.duzenle(idx, "miktar")
            except Exception:
                pass
        return True

    def alis_fatura_hucre_uygula(self, idx: int, kolon: str, metin: str) -> None:
        from satir_ici_urun_giris import iskonto_metni_coz

        if not (0 <= idx < len(self.satirlar)):
            return
        if self._alis_kilitli():
            raise ValueError("Onaylı veya iptal faturada satır değiştirilemez. Onaylı faturada «Düzelt» kullanın.")
        s = self.satirlar[idx]
        yeni = dict(s)
        if kolon == "aciklama":
            yeni["aciklama"] = metin
        elif kolon == "miktar":
            miktar = decimal(metin or 0, "Miktar")
            if miktar <= 0:
                raise ValueError("Miktar sıfırdan büyük olmalıdır.")
            yeni["miktar"] = f"{miktar:f}"
        elif kolon == "birim":
            birim = (metin or "").strip()
            if not birim:
                raise ValueError("Birim zorunludur.")
            if birim.casefold() == (s.get("birim") or "").casefold():
                return
            if self._alis_fatura_bagli(s):
                raise ValueError("Sipariş / irsaliyeden gelen satırın birimi değiştirilemez.")
            from birim_secim_ui import kart_birimini_hazirla

            if not kart_birimini_hazirla(self, s.get("urun_kodu") or "", birim):
                return
            from database.stok_service import BirimDonusumHatasi
            from fatura_satir_birim_service import alis_satir_birim_degistir

            try:
                yeni = alis_satir_birim_degistir(s, birim)
            except BirimDonusumHatasi as hata:
                raise ValueError(str(hata)) from hata
            yeni["miktar"] = f"{Decimal(str(yeni.get('miktar') or 0)):f}"
            fiyat = Decimal(str(yeni.get("birim_fiyat") or yeni.get("birim_alis_fiyati") or 0))
            yeni["birim_fiyat"] = yeni["birim_alis_fiyati"] = f"{fiyat:f}"
            if yeni.get("birim_fiyat_doviz") not in (None, ""):
                yeni["birim_fiyat_doviz"] = f"{Decimal(str(yeni['birim_fiyat_doviz'])):f}"
            yeni = doviz_satir_kaydet_oncesi(self, yeni)
        elif kolon == "fiyat":
            from fiyat_kaynagi_ui import elle_isaretle

            fiyat = decimal(metin or 0, "Birim alış", Decimal("0"))
            eski_metin = s.get("birim_fiyat_doviz") if self._alis_doviz_aktif() else s.get("birim_fiyat")
            yeni["birim_fiyat"] = yeni["birim_alis_fiyati"] = f"{fiyat:f}"
            yeni = doviz_satir_kaydet_oncesi(self, yeni)
            if fiyat != decimal(eski_metin or 0, "Birim alış", Decimal("0")):
                elle_isaretle(yeni)
        elif kolon == "iskonto":
            i1, i2, i3 = iskonto_metni_coz(metin)
            yeni["iskonto_orani"], yeni["iskonto_orani_2"], yeni["iskonto_orani_3"] = f"{i1:f}", f"{i2:f}", f"{i3:f}"
        elif kolon == "kdv":
            kdv = decimal((metin or "0").replace("%", ""), "KDV", Decimal("0"))
            yeni["kdv_orani"] = f"{kdv:f}"
        elif kolon == "lot":
            yeni["lot_no"] = yeni["lot_girisi"] = metin or self._onerilen_lot()
            if yeni.get("satir_id") and metin:
                yeni["lot_elle"] = True
        elif kolon == "toplam":
            from fiyat_esas_ui import satir_net_tutar_uygula

            satir_net_tutar_uygula(self, idx, metin)
            return
        else:
            return
        self.satirlar[idx] = yeni
        self._alis_fatura_yenile()

    def _alis_secili_index(self) -> int | None:
        from satir_ici_urun_giris import satir_indeksi

        secim = self.satir_tablosu.selection() if hasattr(self, "satir_tablosu") else ()
        return satir_indeksi(self.satir_tablosu, secim[0]) if secim else None

    def _alis_fatura_satir_menusu(self, idx: int) -> list:
        ogeler = [
            ("Satırı Düzenle (F2)", lambda: self._hucre.ilk_alana(idx)),
            ("Alış Fiyatı Seç…", lambda: self.satir_fiyat_secimi_ac(idx=idx)),
            ("Çoklu İskonto Düzenle", lambda: self._alis_iskonto_ac(idx=idx)),
            ("İskontoları Temizle", lambda: self._alis_iskonto_temizle(idx)),
            ("Araya Satır Ekle", lambda: self._satir_ici_giris.araya_ekle(idx)),
            ("Satırı Sil (Del)", self.satir_sil),
        ]
        if 0 <= idx < len(self.satirlar) and not self._alis_fatura_bagli(self.satirlar[idx]):
            ogeler.insert(1, ("Ürünü Değiştir…", lambda: self._satir_ici_giris.urun_degistir_baslat(idx)))
            ogeler.insert(2, ("Fiyatı Yenile", lambda: self._alis_fatura_fiyati_yenile(idx)))
        return ogeler

    def _alis_araya_ekle(self):
        if self._kilit_uyar():
            return
        idx = self._alis_secili_index()
        if idx is None:
            self._satir_ici_giris.odakla()
        else:
            self._satir_ici_giris.araya_ekle(idx)

    def satir_sil(self):
        from satir_ici_urun_giris import satir_editorlerini_kapat, satir_silme_sonrasi_temizle

        idx = self._alis_secili_index()
        if idx is None:
            return "break"
        if self._kilit_uyar():
            return "break"
        satir_editorlerini_kapat(self)
        if messagebox.askyesno("Sil", "Satır silinsin mi?", parent=self):
            self.satirlar.pop(idx)
            self._alis_fatura_yenile()
            satir_silme_sonrasi_temizle(self, self.satir_tablosu)
        return "break"

    def stok_listesi_ac(self):
        self._satir_ici_giris.stok_listesi_ac("")

    def satir_fiyat_secimi_ac(self, _event=None, idx: int | None = None):
        """Seçili satır için stok kartındaki ALIŞ fiyatlarını listeler."""
        if self._kilit_uyar():
            return "break"
        if idx is None:
            idx = self._alis_secili_index()
        if idx is None or not (0 <= idx < len(self.satirlar)):
            messagebox.showinfo("Alış Fiyatı", "Önce ürün satırı seçin.", parent=self)
            return "break"
        from app import PriceSelectionDialog

        def _secildi(fiyat):
            self.alis_fatura_hucre_uygula(idx, "fiyat", f"{Decimal(str(fiyat.tutar)):f}")

        dialog = PriceSelectionDialog(self, self.satirlar[idx]["urun_kodu"], on_select=_secildi, fiyat_turu="alis")
        self.wait_window(dialog)
        return "break"

    def _alis_iskonto_temizle(self, idx: int | None = None):
        if self._kilit_uyar():
            return
        if idx is None:
            idx = self._alis_secili_index()
        if idx is None or not (0 <= idx < len(self.satirlar)):
            return
        self.satirlar[idx].update({"iskonto_orani": "0", "iskonto_orani_2": "0", "iskonto_orani_3": "0"})
        self._alis_fatura_yenile()

    def _alis_kolon_ayarlari_ac(self):
        from fatura_satir_kolon_prefs import EKRAN_ALIS, evrak_kolon_ayarlari_ac

        return evrak_kolon_ayarlari_ac(self, self.satir_tablosu, EKRAN_ALIS, "Alış Faturası")

    def _alis_iskonto_ac(self, _event=None, idx: int | None = None):
        from fatura_iskonto_ui import satir_iskontolari_ac

        if self._kilit_uyar():
            return "break"
        if idx is None:
            idx = self._alis_secili_index()
        if idx is None or not (0 <= idx < len(self.satirlar)):
            messagebox.showinfo("Çoklu İskonto", "Önce ürün satırı seçin.", parent=self)
            return "break"

        def _uygula(oranlar):
            if 0 <= idx < len(self.satirlar):
                self.satirlar[idx].update(oranlar)
                self._alis_fatura_yenile()

        satir_iskontolari_ac(
            self,
            belge_turu="Alış",
            satir=dict(self.satirlar[idx]),
            fiyat_alani="birim_fiyat",
            on_uygula=_uygula,
            satir_kimlik=idx,
        )
        return "break"

    def _satir_listesini_yenile(self):
        from database.iskonto_hesap_service import iskonto_goster_metin
        from fatura_satir_kolon_prefs import degerleri_sirala, mali_metinler

        for item in self.satir_tablosu.get_children():
            self.satir_tablosu.delete(item)
        for sira, veri in enumerate(self.satirlar):
            miktar = decimal(veri.get("miktar", 0), "Miktar")
            fiyat = decimal(veri.get("birim_fiyat", veri.get("birim_alis_fiyati", 0)), "Fiyat")
            hesap = self._alis_hesap_satiri(veri)
            t = AlisFaturasiService.toplam([hesap])
            lot = veri.get("lot_no") or ""
            isk_metin = iskonto_goster_metin(
                veri.get("iskonto_orani", 0),
                veri.get("iskonto_orani_2", 0),
                veri.get("iskonto_orani_3", 0),
                bos_goster="",
            )
            self.satir_tablosu.insert("", "end", iid=str(sira), values=degerleri_sirala(self.satir_tablosu, {
                "barkod": veri.get("barkod", ""),
                "kod": veri["urun_kodu"],
                "ad": veri["urun_adi"],
                "aciklama": veri.get("aciklama", ""),
                "miktar": miktar,
                "birim": veri.get("birim", "Adet"),
                "fiyat": fiyat_birim_goster(fiyat) + (" dahil" if veri.get("fiyat_kdv_dahil") else " +KDV"),
                "iskonto": isk_metin,
                "kdv": kdv_oran_metni(veri.get("kdv_orani", 0)),
                "lot": lot,
                "lot_girisi": veri.get("lot_girisi") or lot,
                "toplam": para_goster(t["genel_toplam"]),
                "siparis_miktar": veri.get("siparis_miktar", 0),
                "irsaliye_miktar": veri.get("irsaliye_miktar", 0),
                "fatura_miktar": miktar,
                **self._alis_doviz_metinleri(veri, fiyat),
                **mali_metinler(
                    hesap, matrah=t["ara_toplam"] - t["iskonto"], kdv=t["kdv"], iskonto=t["iskonto"],
                    para=para_goster, birim_fiyat=fiyat_birim_goster,
                ),
            }))
        giris = getattr(self, "_satir_ici_giris", None)
        if giris is not None:
            giris.tabloya_ekle()
        self._toplamlari_guncelle()
        _alis_arti_yenile(self)

    def _bakiye_guncelle(self):
        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        if not tedarikci:
            self.mevcut_borc = Decimal("0")
            self._cari_ozet = {"bakiye": Decimal("0"), "ortalama_vade": None}
            self._readonly_yaz("mevcut_bakiye", "0,00 TL")
            self._cari_borc_alacak_yenile()
            self._toplamlari_guncelle(Decimal("0"))
            return
        alan = self.girdiler.get("mevcut_bakiye")
        if alan is not None and not alan.master.winfo_manager():
            # Eski bakiye alanları gizli; görünen özeti EvrakCariOzetPaneli yükler
            self._cari_borc_alacak_yenile()
            self._toplamlari_guncelle(self.mevcut_borc)
            return
        ozet = AlisFaturasiService.bakiye_ozeti(
            tedarikci.id, Decimal("0"), None, self.fatura.fatura_no if self.fatura else None
        )
        self._cari_ozet = ozet
        self.mevcut_borc = ozet["bakiye"]
        self._readonly_yaz("mevcut_bakiye", para_goster(self.mevcut_borc))
        self._cari_borc_alacak_yenile()
        self._toplamlari_guncelle(self.mevcut_borc)

    def _alis_odeme_ozet_yenile(self):
        taslak = sum((decimal(o["tutar"], "Ödeme") for o in self.odemeler), Decimal("0"))
        net = getattr(self, "_alis_net_toplam", Decimal("0"))
        odeme = taslak
        kalan = net - taslak
        fid = getattr(getattr(self, "fatura", None), "id", None)
        if fid:
            try:
                from database.kapatma_izleme_service import fatura_odeme_ozeti

                ozet = fatura_odeme_ozeti(int(fid), "ALIS")
                odeme = decimal(ozet.get("kapanan") or 0, "Ödeme") + taslak
                kalan = decimal(ozet.get("kalan") or 0, "Kalan") - taslak
            except Exception:
                pass
        if kalan < 0:
            kalan = Decimal("0")
        if hasattr(self, "odeme_ozet"):
            self.odeme_ozet.configure(
                text=f"Bu fatura — Ödenen: {para_goster(odeme)} | Kalan: {para_goster(kalan)}"
            )

    def _toplamlari_guncelle(self, borc=None):
        """Satırlardan doğal alış fatura toplamlarını yeniden hesapla.

        Yalnızca görüntü yenilemesi — kaydedilmemiş değişiklik sayılmaz.
        """
        satirlar_hesap = [self._alis_hesap_satiri(veri) for veri in self.satirlar]
        toplam = AlisFaturasiService.toplam(satirlar_hesap)
        satir_genel = toplam["genel_toplam"]
        matrah = toplam["ara_toplam"] - toplam["iskonto"]
        self._alis_satir_brut = toplam["ara_toplam"]
        self._alis_net_toplam = satir_genel
        ozet_lbls = getattr(self, "_alis_ozet_lbls", None) or {}
        degerler = {
            "ara": toplam["ara_toplam"],
            "iskonto": toplam["iskonto"],
            "brut": toplam["ara_toplam"],  # alışta satır brütü (iskonto öncesi)
            "matrah": matrah,
            "kdv": toplam["kdv"],
        }
        for anahtar, tutar in degerler.items():
            lbl = ozet_lbls.get(anahtar)
            if lbl is not None:
                try:
                    lbl.configure(text=para_goster(tutar))
                except tk.TclError:
                    pass
        doviz_lbl = ozet_lbls.get("doviz")
        if doviz_lbl is not None:
            try:
                pb = "TRY"
                if hasattr(self, "_doviz_para_birimi"):
                    pb = (self._doviz_para_birimi.get() or "TRY").upper()
                if pb != "TRY":
                    kur = Decimal("1")
                    if hasattr(self, "_doviz_kur"):
                        try:
                            kur = decimal(self._doviz_kur.get() or 1, "Kur")
                        except Exception:
                            kur = Decimal("1")
                    if kur > 0:
                        doviz_lbl.configure(text=f"{para_goster(satir_genel / kur)} {pb}")
                    else:
                        doviz_lbl.configure(text="—")
                else:
                    doviz_lbl.configure(text="—")
            except tk.TclError:
                pass
        if hasattr(self, "satir_ozet"):
            try:
                self.satir_ozet.configure(text="")
            except tk.TclError:
                pass
        if getattr(self, "_alis_net_lbl", None) is not None:
            try:
                self._alis_net_lbl.configure(text=para_goster(satir_genel))
            except tk.TclError:
                pass
        try:
            self._alis_odeme_ozet_yenile()
        except Exception:
            pass
        self._cari_ozet_yenile(satir_genel)

    def _cari_ozet_yenile(self, fatura_toplami: Decimal):
        if "tahmini_bakiye" not in getattr(self, "girdiler", {}):
            return
        ozet = getattr(self, "_cari_ozet", None) or {}
        mevcut = decimal(ozet.get("bakiye") or 0, "Bakiye")
        odeme = sum((decimal(o["tutar"], "Ödeme") for o in getattr(self, "odemeler", [])), Decimal("0"))
        try:
            self._readonly_yaz("tahmini_bakiye", para_goster(mevcut + fatura_toplami - odeme))
        except (tk.TclError, KeyError):
            pass

    def _cari_borc_alacak_yenile(self, *, hemen: bool = False):
        """Üst paneldeki Borç / Alacak özetini seçili tedarikçi için yeniler (cari kart değerleri)."""
        panel = getattr(self, "_cari_borc_alacak", None)
        if panel is None:
            return
        tedarikci = self.tedarikci_map.get(self.tedarikci.get())
        if getattr(self, "_alis_acilis_suruyor", False) and not hemen:
            panel.yenile(getattr(tedarikci, "id", None), arka_plan=True)
            return
        panel.yenile(getattr(tedarikci, "id", None), hemen=hemen)

    def _fatura_db_kalan(self):
        fid = getattr(getattr(self, "fatura", None), "id", None)
        if not fid:
            return None
        from database.kapatma_izleme_service import fatura_odeme_ozeti

        ozet = fatura_odeme_ozeti(int(fid), "ALIS")
        return decimal(ozet.get("kalan") or 0, "Kalan")

    def odeme_ekle(self):
        """Ödeme Kaydet → fatura + ödeme birlikte (ekran açık kalır).

        Kredi kartı seçilirse ortak KK formu kullanılır (taksit/yansıma).
        """
        kalan = None
        try:
            db_kalan = self._fatura_db_kalan()
            if db_kalan is not None:
                kalan = db_kalan
            else:
                satirlar_hesap = [
                    {**dict(s), "birim_fiyat": s.get("birim_alis_fiyati", s.get("birim_fiyat", 0))}
                    for s in self.satirlar
                ]
                toplam = AlisFaturasiService.toplam(satirlar_hesap)["genel_toplam"]
                odenen = sum(
                    (decimal(o["tutar"], "Ödeme") for o in self.odemeler), Decimal("0")
                )
                kalan = (toplam - odenen).quantize(Decimal("0.01"))
            if kalan is not None and kalan < 0:
                kalan = Decimal("0.00")
        except Exception:
            kalan = None
        if kalan is not None and kalan <= 0:
            self._odeme_listesini_yenile()
            messagebox.showinfo(
                "Fatura kapalı",
                "Bu faturanın kalanı yok. Mevcut ödemeler listelenir.\n"
                "Cari avans için ayrı avans akışını kullanın.",
                parent=self,
            )
            return
        dialog = AlisSiparisOdemeDialog(self, max_tutar=kalan)
        self.wait_window(dialog)
        if not dialog.result:
            return
        sekil = (dialog.result.get("odeme_sekli") or "").strip().upper()
        if "KREDİ KART" in sekil or "KREDI KART" in sekil:
            self._alis_kartla_odeme(
                tutar=dialog.result.get("tutar"),
                aciklama=dialog.result.get("aciklama") or "",
            )
            return
        if self._alis_onayli() and getattr(self.fatura, "id", None):
            from database.cari_service import CariService
            from database.database import get_session
            from database.models.cari import SatisHareketi
            from sqlalchemy import select

            tutar = decimal(dialog.result.get("tutar"), "Tutar", Decimal("0.01"))
            kalan_db = self._fatura_db_kalan()
            if kalan_db is not None and tutar > kalan_db:
                messagebox.showerror("Ödeme", "Ödeme faturanın güncel kalanını aşamaz.", parent=self)
                return
            with get_session() as session:
                hareket = session.scalar(
                    select(SatisHareketi).where(
                        SatisHareketi.belge_no == self.fatura.fatura_no,
                        SatisHareketi.cari_id == int(self.fatura.cari_id),
                    )
                )
                hareket_id = int(hareket.id) if hareket is not None else None
            if hareket_id is None:
                messagebox.showerror("Ödeme", "Bu faturanın açık kalemi bulunamadı.", parent=self)
                return
            try:
                import uuid

                if not getattr(self, "_nakit_istek", None):
                    self._nakit_istek = uuid.uuid4().hex
                from database import ortak_makbuz_service as om

                if om.faturadan_kaydedilebilir("alis", self.fatura.id, dialog.result.get("odeme_sekli"),
                                               dialog.result.get("hesap")):
                    om.faturadan_kaydet(
                        "alis", int(self.fatura.id), tarih=dialog.result.get("odeme_tarihi") or date.today(),
                        tutar=tutar, odeme_sekli=dialog.result.get("odeme_sekli") or "",
                        hesap=dialog.result.get("hesap") or "", aciklama=dialog.result.get("aciklama") or "",
                        islem_saati=dialog.result.get("islem_saati"), istek_anahtari=self._nakit_istek,
                        cari_id=int(self.fatura.cari_id),
                    )
                else:
                    CariService.odeme_yap(
                        int(self.fatura.cari_id),
                        dialog.result.get("odeme_tarihi") or date.today(),
                        tutar,
                        dialog.result.get("odeme_sekli") or "",
                        dialog.result.get("hesap") or "",
                        dialog.result.get("aciklama") or f"Alış fatura {self.fatura.fatura_no}",
                        dagitim=[(hareket_id, tutar)],
                        fazla="REDDET",
                        istek_anahtari=self._nakit_istek,
                    )
                self._nakit_istek = None
            except (ValueError, PermissionError) as hata:
                messagebox.showerror("Ödeme", str(hata), parent=self)
                return
            self.fatura = AlisFaturasiService.getir(int(self.fatura.id)) or self.fatura
            self._faturayi_doldur()
            self._bakiye_guncelle()
            return
        self.odemeler.append(dialog.result)
        self._form_degisti()
        if not self._kaydet_kapatmadan():
            self.odemeler.pop()
            self._odeme_listesini_yenile()
            return
        self._odeme_listesini_yenile()
        messagebox.showinfo(
            "Ödeme kaydedildi",
            "Fatura ve ödeme birlikte kaydedildi.",
            parent=self,
        )

    def _alis_kartla_odeme(self, *, tutar=None, aciklama: str = ""):
        """Faturayı kaydet → Kredi Kartıyla Ödeme (cari borç kapanır, kart taksitleri ayrı)."""
        tedarikci = self.tedarikci_map.get(self.tedarikci.get()) if hasattr(self, "tedarikci") else None
        if not tedarikci:
            messagebox.showwarning("Kredi Kartıyla Ödeme", "Önce tedarikçi seçin.", parent=self)
            return
        if not self.satirlar:
            messagebox.showwarning("Kredi Kartıyla Ödeme", "En az bir satır ekleyin.", parent=self)
            return
        kayitli = getattr(getattr(self, "fatura", None), "id", None)
        if not kayitli and not self._kaydet_kapatmadan():
            return
        if kayitli and not self._alis_onayli() and not self._kaydet_kapatmadan():
            return
        from database.finans_service import FinansService
        from finans_ui import KrediKartiOdemeDialog

        kalan = None
        try:
            if tutar is not None:
                kalan = decimal(tutar, "Tutar", Decimal("0.01"))
        except Exception:
            kalan = None
        try:
            db_kalan = self._fatura_db_kalan()
        except Exception:
            db_kalan = None
        if db_kalan is not None:
            kalan = db_kalan if kalan is None else min(kalan, db_kalan)
        elif kalan is None:
            try:
                satirlar_hesap = [
                    {**dict(s), "birim_fiyat": s.get("birim_alis_fiyati", s.get("birim_fiyat", 0))}
                    for s in self.satirlar
                ]
                toplam = AlisFaturasiService.toplam(satirlar_hesap)["genel_toplam"]
                odenen = sum(
                    (decimal(o["tutar"], "Ödeme") for o in self.odemeler), Decimal("0")
                )
                kalan = (toplam - odenen).quantize(Decimal("0.01"))
            except Exception:
                kalan = None
        if kalan is not None and kalan <= 0:
            self._odeme_listesini_yenile()
            messagebox.showinfo(
                "Fatura kapalı",
                "Bu faturanın kalanı yok. Mevcut ödemeler listelenir.",
                parent=self,
            )
            return
        banka_id = None
        try:
            for h in FinansService.odeme_hesaplari("KREDİ KARTIYLA ÖDEME"):
                bid = getattr(h, "banka_karti_id", None)
                if bid:
                    banka_id = int(bid)
                    break
        except Exception:
            pass
        fno = ""
        try:
            fno = (self.girdiler.get("fatura_no").get() or "").strip()
        except Exception:
            fno = getattr(self.fatura, "fatura_no", "") or ""
        kaynak_id = getattr(self.fatura, "id", None)
        dlg = KrediKartiOdemeDialog(
            self,
            banka_id,
            cari_id=int(tedarikci.id),
            tutar=kalan,
            aciklama=(aciklama or f"Alış fatura {fno}").strip(),
            kaynak_tur="ALIS_FATURA",
            kaynak_id=int(kaynak_id) if kaynak_id else None,
            kaynak_belge_no=fno or None,
        )
        self.wait_window(dlg)
        if getattr(dlg, "result", None):
            try:
                fid = getattr(self.fatura, "id", None)
                if fid:
                    self.fatura = AlisFaturasiService.getir(int(fid)) or self.fatura
                    self._faturayi_doldur()
                    self._bakiye_guncelle()
                    self._cari_borc_alacak_yenile(hemen=True)
                    if hasattr(self, "_odeme_kapatma_bilgisi"):
                        self._odeme_kapatma_bilgisi.yenile()
            except Exception:
                self._odeme_listesini_yenile()

    def _secili_kayitli_odeme(self):
        secim = self.odeme_tablosu.selection()
        if not secim:
            return None
        iid = str(secim[0])
        if iid.startswith("k:"):
            for satir in getattr(self, "_kayitli_odemeler", []):
                if str(satir.get("kayit_id")) == iid[2:]:
                    return satir
        return None

    def _ortak_odeme_kaydi(self, kayitli):
        from database import ortak_makbuz_service as om

        try:
            return om.fatura_odemesini_bul(kayitli.get("cari_islem_id"), int(self.fatura.id))
        except Exception:
            return None

    def _ortak_odeme_sonrasi(self, _m=None):
        self.fatura = AlisFaturasiService.getir(int(self.fatura.id)) or self.fatura
        self._faturayi_doldur()
        self._bakiye_guncelle()

    def odeme_duzenle(self):
        kayitli = self._secili_kayitli_odeme()
        if kayitli is not None:
            belge = (kayitli.get("belge_no") or "").strip()
            ortak = self._ortak_odeme_kaydi(kayitli)
            if ortak is not None:
                import ortak_makbuz_ui

                try:
                    ortak_makbuz_ui.ac(self, ortak, duzenle=True, on_degisti=self._ortak_odeme_sonrasi, bekle=True)
                except Exception as hata:
                    messagebox.showerror("Ödeme", str(hata), parent=self)
                return
            if belge.startswith("KKO-"):
                from finans_ui import KrediKartiOdemeDialog

                dlg = KrediKartiOdemeDialog(self, odeme_belge_no=belge)
                self.wait_window(dlg)
                self._faturayi_doldur()
                return
            messagebox.showinfo("Ödeme", f"{belge or 'Bu ödeme'} kaynak belgesinden düzenlenir.", parent=self)
            return
        secim = self.odeme_tablosu.selection()
        if not secim or not str(secim[0]).startswith("t:"):
            return
        idx = int(str(secim[0])[2:])
        dialog = AlisSiparisOdemeDialog(self, self.odemeler[idx])
        self.wait_window(dialog)
        if dialog.result:
            self.odemeler[idx] = dialog.result
            self._form_degisti()
            self._odeme_listesini_yenile()

    def odeme_kaldir(self):
        kayitli = self._secili_kayitli_odeme()
        if kayitli is not None:
            belge = (kayitli.get("belge_no") or "").strip()
            ortak = self._ortak_odeme_kaydi(kayitli)
            if ortak is not None and ortak["kaynak"] == "cari" and not ortak.get("hareket_id"):
                ortak = None  # Finans hareketi olmayan eski satır mevcut yetim ödeme yoluyla kaldırılır.
            if ortak is not None:
                import ortak_makbuz_ui

                if ortak_makbuz_ui.kalici_sil(self, ortak):
                    self._ortak_odeme_sonrasi()
                return
            from database.fatura_kart_odeme_service import fatura_odeme_kaldir, yetim_odeme_ozeti
            from database.gider_kart_odeme_service import kk_odeme_silme_ozeti

            try:
                try:
                    ozet = kk_odeme_silme_ozeti(kk_odeme_belge_no=belge)
                    metin = "\n".join(ozet.get("etkilenecek") or [])
                except ValueError:
                    ozet = yetim_odeme_ozeti(belge)
                    metin = (
                        f"Yetim cari satır: {ozet['cari_islem_ids']}\n"
                        f"Tutar: {ozet['tutar']}\n"
                        f"Kart borcu: {ozet['kart_borcu']}"
                    )
            except ValueError as hata:
                messagebox.showerror("Ödeme kaldırılamadı", str(hata), parent=self)
                return
            if not messagebox.askyesno("Ödeme kaldır", f"{belge}\n\n{metin}\n\nKaldırılsın mı?", parent=self):
                return
            try:
                fatura_odeme_kaldir(belge, "Fatura ödemesi kullanıcı tarafından kaldırıldı")
            except ValueError as hata:
                messagebox.showerror("Ödeme kaldırılamadı", str(hata), parent=self)
                return
            fid = getattr(self.fatura, "id", None)
            if fid:
                self.fatura = AlisFaturasiService.getir(int(fid)) or self.fatura
                self._faturayi_doldur()
            return
        secim = self.odeme_tablosu.selection()
        if secim and str(secim[0]).startswith("t:"):
            self.odemeler.pop(int(str(secim[0])[2:]))
            self._form_degisti()
            self._odeme_listesini_yenile()

    def _odeme_listesini_yenile(self):
        for item in self.odeme_tablosu.get_children():
            self.odeme_tablosu.delete(item)
        self._kayitli_odemeler = []
        fid = getattr(getattr(self, "fatura", None), "id", None)
        if fid:
            try:
                from database.fatura_kart_odeme_service import fatura_odemelerini_listele

                self._kayitli_odemeler = fatura_odemelerini_listele(int(fid))
            except Exception:
                self._kayitli_odemeler = []
        for satir in self._kayitli_odemeler:
            tarih = satir.get("odeme_tarihi")
            tarih_metin = tarih.strftime("%d.%m.%Y") if hasattr(tarih, "strftime") else str(tarih or "")
            self.odeme_tablosu.insert("", "end", iid=f"k:{satir.get('kayit_id')}", values=(
                tarih_metin,
                para_goster(decimal(satir.get("tutar") or 0, "Tutar")),
                satir.get("odeme_sekli") or "",
                satir.get("hesap") or "",
                satir.get("belge_no") or "",
                satir.get("durum") or "",
                satir.get("aciklama") or "",
            ))
        for sira, o in enumerate(self.odemeler):
            tarih = o.get("odeme_tarihi")
            tarih_metin = tarih.strftime("%d.%m.%Y") if hasattr(tarih, "strftime") else str(tarih or "")
            self.odeme_tablosu.insert("", "end", iid=f"t:{sira}", values=(
                tarih_metin,
                para_goster(decimal(o["tutar"], "Tutar")),
                o.get("odeme_sekli") or "",
                o.get("hesap", ""),
                "",
                "Kaydedilmedi",
                o.get("aciklama", ""),
            ))
        self._toplamlari_guncelle()

    def _alis_kilitli_mi(self) -> bool:
        return bool(self._alis_kilitli()) if hasattr(self, "_alis_kilitli") else False

    def _secili_tedarikci(self):
        return self.tedarikci_map.get(self.tedarikci.get()) if hasattr(self, "tedarikci") else None

    def _alis_kaynak_stilleri_kur(self):
        stil = ttk.Style(self)
        stil.configure("AlisKaynakNotr.TButton", padding=(8, 3))
        stil.map("AlisKaynakNotr.TButton", foreground=[], background=[])
        for ad, zemin, yazi, hover, basili in (
            ("AlisIrsaliyeBekleyen.TButton", "#F59E0B", "#1F2937", "#D97706", "#B45309"),
            ("AlisSiparisBekleyen.TButton", "#2563EB", "#FFFFFF", "#1D4ED8", "#1E40AF"),
        ):
            stil.configure(
                ad,
                background=zemin,
                foreground=yazi,
                padding=(8, 3),
                focusthickness=1,
                focuscolor=yazi,
            )
            stil.map(
                ad,
                background=[
                    ("pressed", basili),
                    ("active", hover),
                    ("focus", zemin),
                    ("!disabled", zemin),
                ],
                foreground=[
                    ("pressed", yazi),
                    ("active", yazi),
                    ("focus", yazi),
                    ("!disabled", yazi),
                ],
            )

    def _kaynak_sube_degisti(self, _event=None):
        self._kaynak_butonlarini_yenile()

    def _kaynak_buton_uygula(self, tur: str, durum: str, adet: int | None = None):
        from alis_kaynak_buton import (
            HATA_ACIKLAMA,
            IRSALIYE_ETIKET,
            IRSALIYE_KISAYOL,
            SIPARIS_ETIKET,
            SIPARIS_KISAYOL,
            kaynak_buton_bekliyor,
            kaynak_buton_metni,
        )

        if tur == "irsaliye":
            btn = getattr(self, "_alis_irsaliye_getir_btn", None)
            etiket, kisayol = IRSALIYE_ETIKET, IRSALIYE_KISAYOL
            bekleyen_stil = "AlisIrsaliyeBekleyen.TButton"
        else:
            btn = getattr(self, "_alis_siparis_getir_btn", None)
            etiket, kisayol = SIPARIS_ETIKET, SIPARIS_KISAYOL
            bekleyen_stil = "AlisSiparisBekleyen.TButton"
        if btn is None:
            return
        try:
            btn.configure(
                text=kaynak_buton_metni(etiket, kisayol, durum=durum, adet=adet),
                style=bekleyen_stil if kaynak_buton_bekliyor(durum, adet) else "AlisKaynakNotr.TButton",
            )
        except tk.TclError:
            return
        aciklama = getattr(self, "_alis_kaynak_aciklama", None)
        if aciklama is None:
            return
        irs_hata = str(getattr(self, "_alis_irsaliye_getir_btn", None) and self._alis_irsaliye_getir_btn.cget("text") or "")
        sip_hata = str(getattr(self, "_alis_siparis_getir_btn", None) and self._alis_siparis_getir_btn.cget("text") or "")
        try:
            if "(?)" in irs_hata or "(?)" in sip_hata:
                aciklama.configure(text=HATA_ACIKLAMA)
            else:
                aciklama.configure(text="")
        except tk.TclError:
            pass

    def _kaynak_butonlarini_yenile(self):
        if not hasattr(self, "_alis_irsaliye_getir_btn"):
            return
        self._kaynak_sayim_nesil = getattr(self, "_kaynak_sayim_nesil", 0) + 1
        nesil = self._kaynak_sayim_nesil
        tedarikci = self._secili_tedarikci()
        if tedarikci is None or getattr(tedarikci, "id", None) is None:
            self._kaynak_buton_uygula("irsaliye", "yok")
            self._kaynak_buton_uygula("siparis", "yok")
            return
        cari_id = int(tedarikci.id)
        self._kaynak_buton_uygula("irsaliye", "sayiliyor")
        self._kaynak_buton_uygula("siparis", "sayiliyor")
        try:
            self.after(1, lambda: self._kaynak_sayimini_uygula(nesil, cari_id))
        except tk.TclError:
            pass

    def _kaynak_sayimini_uygula(self, nesil: int, cari_id: int):
        if getattr(self, "_alis_kapaniyor", False):
            return
        if nesil != getattr(self, "_kaynak_sayim_nesil", 0):
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        mevcut = self._secili_tedarikci()
        if mevcut is None or int(getattr(mevcut, "id", 0) or 0) != int(cari_id):
            return
        from database.alis_kaynak_sayim_service import (
            alis_getirilebilir_irsaliye_adedi,
            alis_getirilebilir_siparis_adedi,
        )

        try:
            irs_adet = alis_getirilebilir_irsaliye_adedi(cari_id)
            self._kaynak_buton_uygula("irsaliye", "hazir", irs_adet)
        except Exception:
            _LOG.exception("Alış irsaliye sayısı alınamadı")
            self._kaynak_buton_uygula("irsaliye", "hata")
        if nesil != getattr(self, "_kaynak_sayim_nesil", 0):
            return
        try:
            sip_adet = alis_getirilebilir_siparis_adedi(cari_id)
            self._kaynak_buton_uygula("siparis", "hazir", sip_adet)
        except Exception:
            _LOG.exception("Alış sipariş sayısı alınamadı")
            self._kaynak_buton_uygula("siparis", "hata")

    def _alis_siparisten_getir(self, _event=None):
        if self._alis_kilitli_mi():
            messagebox.showinfo(
                "Siparişten Getir",
                "Onaylı faturada sipariş aktarmak için önce Onayı Kaldır yapın.",
                parent=self,
            )
            return "break"
        tedarikci = self._secili_tedarikci()
        if not tedarikci:
            messagebox.showinfo(
                "Siparişten Getir",
                "Önce tedarikçi seçin; ardından bekleyen alış siparişleri listelenecek.",
                parent=self,
            )
            return "break"
        from fatura_siparis_secim_ui import fatura_icin_siparis_sec

        siparis_id = fatura_icin_siparis_sec(self, tedarikci, yon="alis")
        if not siparis_id:
            return "break"
        siparis = AlisSiparisiService.getir(int(siparis_id))
        if not siparis:
            messagebox.showerror("Sipariş", "Sipariş bulunamadı.", parent=self)
            return "break"
        if int(getattr(siparis, "cari_id", 0) or 0) != int(tedarikci.id):
            messagebox.showerror("Sipariş", "Seçilen sipariş bu tedarikçiye ait değil.", parent=self)
            return "break"
        self._siparis_yukle(siparis, ekle=True)
        self._kaynak_butonlarini_yenile()
        return "break"

    def _alis_irsaliyeden_getir(self, _event=None):
        if self._alis_kilitli_mi():
            messagebox.showinfo(
                "İrsaliyeden Getir",
                "Onaylı faturada irsaliye aktarmak için önce Onayı Kaldır yapın.",
                parent=self,
            )
            return "break"
        tedarikci = self._secili_tedarikci()
        if not tedarikci:
            messagebox.showinfo(
                "İrsaliyeden Getir",
                "Önce tedarikçi seçin; ardından faturalanacak alış irsaliyeleri listelenecek.",
                parent=self,
            )
            return "break"
        from fatura_irsaliye_secim_ui import fatura_icin_irsaliye_sec

        irsaliye_id = fatura_icin_irsaliye_sec(self, tedarikci, yon="alis")
        if not irsaliye_id:
            return "break"
        irsaliye = AlisIrsaliyesiService.getir(int(irsaliye_id))
        if not irsaliye:
            messagebox.showerror("İrsaliye", "İrsaliye bulunamadı.", parent=self)
            return "break"
        if int(getattr(irsaliye, "cari_id", 0) or 0) != int(tedarikci.id):
            messagebox.showerror("İrsaliye", "Seçilen irsaliye bu tedarikçiye ait değil.", parent=self)
            return "break"
        self._irsaliyeyi_doldur(irsaliye, ekle=True)
        self._kaynak_butonlarini_yenile()
        return "break"

    def _kaynak_siparisi_ac(self):
        from alis_siparis_aktarim_ui import kaynak_siparisi_ac

        baslik = (getattr(self.kaynak_siparis, "id", None) or getattr(self.fatura, "siparis_id", None)
                  or getattr(self.kaynak_irsaliye, "siparis_id", None))
        if kaynak_siparisi_ac(self, self.satirlar, baslik) and self.result is None:
            self.result = self.fatura or True

    def _kaynak_secimi(self, sonuc, baslik, kaynak_no, ekle):
        """Kaynak adaylarından editör satırları; vazgeçilirse None."""
        from alis_siparis_aktarim_ui import secim_yap
        from database.alis_siparis_aktarim_service import hedef_satirlari

        if not sonuc["adaylar"]:
            messagebox.showinfo(baslik, sonuc["neden"], parent=self)
            return None
        secim = secim_yap(self, sonuc, "fatura", kaynak_no) if ekle else sonuc["adaylar"]
        if not secim:
            return None
        return {"satirlar": hedef_satirlari(secim, "fatura"), "secim": secim}

    def _kaynak_baglami(self, ekle):
        kayitli = list(self.fatura.satirlar) if self.fatura is not None and ekle else ()
        return {"form_satirlari": list(self.satirlar) if ekle else (), "kayitli_satirlar": kayitli}

    def _kaynak_satirlarini_ekle(self, aktarim, ekle, *, depo="", aciklama="", sube_id=None):
        import uuid

        if not ekle:
            self.satirlar.clear()
        self.satirlar.extend(dict(s) for s in aktarim["satirlar"])
        if self.fatura is None and not self._aktarim_istegi:
            self._aktarim_istegi = uuid.uuid4().hex
        irsaliyeler = [s for s in aktarim["secim"] if s.get("irsaliye_id")]
        if irsaliyeler and self.kaynak_irsaliye is None and not getattr(self.fatura, "irsaliye_id", None):
            self.kaynak_irsaliye = AlisIrsaliyesiService.getir(int(irsaliyeler[0]["irsaliye_id"]))
            if self.kaynak_irsaliye is not None:
                self.irsaliye_no.delete(0, "end")
                self.irsaliye_no.insert(0, self.kaynak_irsaliye.irsaliye_no)
        if self.fatura is None:
            depo = depo or next((s.get("depo") for s in irsaliyeler if s.get("depo")), "")
            if depo and depo in tuple(self.depo.cget("values") or ()):
                self.depo.set(depo)
            if aciklama and not self.girdiler["aciklama"].get().strip():
                self._entry_yaz("aciklama", aciklama)
            for ad, sid in self._sube_map.items():
                if sube_id and sid == sube_id:
                    self.sube.set(ad)
                    break
        self._form_degisti()
        self._bakiye_guncelle()
        self._satir_listesini_yenile()

    def _siparis_yukle(self, siparis, *, ekle: bool = False, aktarim=None):
        from database.alis_siparis_aktarim_service import aktarim_adaylari

        baslik = "Siparişten Getir" if ekle else "Fatura"
        if aktarim is None:
            try:
                sonuc = aktarim_adaylari(siparis.id, "fatura", **self._kaynak_baglami(ekle))
            except ValueError as hata:
                messagebox.showwarning(baslik, str(hata), parent=self)
                return
            aktarim = self._kaynak_secimi(sonuc, baslik, siparis.siparis_no, ekle)
            if aktarim is None:
                if not ekle:
                    self._tedarikci_sec(siparis.cari)
                    self._bakiye_guncelle()
                return
        self.kaynak_siparis = siparis
        self._tedarikci_sec(siparis.cari)
        self.siparis_no.delete(0, "end")
        self.siparis_no.insert(0, siparis.siparis_no)
        valor = getattr(siparis, "valor_gun", None)
        if self.fatura is None and valor is not None and not ekle:
            self._entry_yaz("vade_gunu", str(int(valor)))
            self.vade_gun_degisti()
        irs_depo = next((s.get("depo") for s in aktarim["secim"] if s.get("depo")), "")
        self._kaynak_satirlarini_ekle(aktarim, ekle, depo=irs_depo or getattr(siparis, "teslim_depo", None) or "",
                                      aciklama=getattr(siparis, "aciklama", None) or "",
                                      sube_id=getattr(siparis, "sube_id", None))

    def _irsaliyeyi_doldur(self, irsaliye, *, ekle: bool = False):
        from database.alis_siparis_aktarim_service import irsaliye_adaylari

        baslik = "İrsaliyeden Getir" if ekle else "Fatura"
        try:
            sonuc = irsaliye_adaylari(irsaliye.id, **self._kaynak_baglami(ekle))
        except ValueError as hata:
            messagebox.showwarning(baslik, str(hata), parent=self)
            return
        aktarim = self._kaynak_secimi(sonuc, baslik, irsaliye.irsaliye_no, ekle)
        if aktarim is None:
            if not ekle:
                self._tedarikci_sec(irsaliye.cari)
                self._bakiye_guncelle()
            return
        self.kaynak_irsaliye = irsaliye
        self._tedarikci_sec(irsaliye.cari)
        self.irsaliye_no.delete(0, "end")
        self.irsaliye_no.insert(0, irsaliye.irsaliye_no)
        if irsaliye.siparis:
            self.kaynak_siparis = irsaliye.siparis
            self.siparis_no.delete(0, "end")
            self.siparis_no.insert(0, irsaliye.siparis.siparis_no)
        self._kaynak_satirlarini_ekle(aktarim, ekle, depo=getattr(irsaliye, "giris_depo", None) or "",
                                      aciklama=getattr(irsaliye, "aciklama", None) or "",
                                      sube_id=getattr(irsaliye, "sube_id", None))

    def _faturayi_doldur(self):
        from database.kapatma_izleme_service import tek_okuma_kapsami

        with tek_okuma_kapsami():
            return self._faturayi_doldur_govde()

    def _faturayi_doldur_govde(self):
        self._fatura_yukleniyor = True
        # Kilitli alanlara değer yazılabilsin; sonunda _toolbar_guncelle yeniden kilitler
        self._kilit_uygula(zorla=False)
        bilgi = getattr(self, "_odeme_kapatma_bilgisi", None)
        if bilgi is not None:
            try:
                bilgi.yenile()
            except Exception:
                pass
        try:
            fatura = self.fatura
            from database.fatura_cari_tasima_service import form_imzasi_al

            form_imzasi_al(self, "alis_faturasi", fatura)
            self._tedarikci_sec(fatura.cari)
            self._readonly_yaz("fatura_no", fatura.fatura_no or "")
            self._entry_yaz("tedarikci_fatura_no", getattr(fatura, "tedarikci_fatura_no", None) or "")
            self._entry_yaz("fatura_tarihi", tarih_goster(fatura.fatura_tarihi))
            from ui_islem_saati import saat_alani_bagla

            saat_alani_bagla(self.girdiler["islem_saati"], self.girdiler["fatura_tarihi"],
                             yeni=False, mevcut=fatura.islem_saati)
            self._entry_yaz("vade_tarihi", tarih_goster(fatura.vade_tarihi))
            self.girdiler["vade_gunu"].delete(0, "end")
            self.girdiler["vade_gunu"].insert(0, str(fatura.vade_gunu or 0))
            self.durum.configure(state="readonly")
            self.durum.set(fatura.durum)
            self.durum.configure(state="disabled")
            self._entry_yaz("aciklama", fatura.aciklama or "")
            self.siparis_no.delete(0, "end")
            self.siparis_no.insert(0, fatura.siparis.siparis_no if fatura.siparis else "")
            self.irsaliye_no.delete(0, "end")
            self.irsaliye_no.insert(0, fatura.irsaliye.irsaliye_no if fatura.irsaliye else "")
            if fatura.depo:
                self.depo.set(fatura.depo)
            self.dokuman.delete(0, "end")
            self.dokuman.insert(0, fatura.dokuman_yolu or "")
            self.satirlar.clear()
            import fatura_duzeltme_ui as fdu

            fdu.yukle(self, fatura)
            fatura_pb = (getattr(fatura, "para_birimi", None) or "TRY").upper()
            for satir in fatura.satirlar:
                bf = satir.birim_fiyat
                bf_doviz = getattr(satir, "birim_fiyat_doviz", None) or 0
                if fatura_pb != "TRY" and bf_doviz:
                    bf = bf_doviz
                self.satirlar.append({
                    "satir_id": getattr(satir, "id", None),
                    "hizmet_id": getattr(satir, "hizmet_id", None),
                    "hizmet_satiri": bool(getattr(satir, "hizmet_satiri", False)),
                    "siparis_satiri_id": satir.siparis_satiri_id,
                    "irsaliye_satiri_id": satir.irsaliye_satiri_id,
                    "konsinye_teslim_satiri_id": getattr(satir, "konsinye_teslim_satiri_id", None),
                    "urun_kodu": satir.urun_kodu,
                    "urun_adi": satir.urun_adi,
                    "barkod": satir.barkod or "",
                    "aciklama": satir.aciklama or "",
                    "miktar": satir.miktar,
                    "birim": satir.birim,
                    "birim_fiyat": bf,
                    "birim_alis_fiyati": bf,
                    "birim_fiyat_doviz": bf_doviz or None,
                    "iskonto_orani": satir.iskonto_orani,
                    "iskonto_orani_2": getattr(satir, "iskonto_orani_2", 0) or 0,
                    "iskonto_orani_3": getattr(satir, "iskonto_orani_3", 0) or 0,
                "kdv_orani": satir.kdv_orani,
                "fiyat_kdv_dahil": bool(getattr(satir, "fiyat_kdv_dahil", False)),
                "lot_no": satir.lot_no or "",
                "lot_girisi": satir.lot_girisi or satir.lot_no or "",
                    "siparis_miktar": satir.miktar if satir.siparis_satiri_id else 0,
                    "irsaliye_miktar": satir.miktar if satir.irsaliye_satiri_id else 0,
                    "faturalanan_miktar": satir.miktar,
                })
            # Kaydedilmiş tahsisler kalıcı listeden gelir. Taslak liste yalnız henüz
            # kaydedilmemiş girişleri tutar; Kaydet bunları yeniden ödeme olarak yazmaz.
            self.odemeler.clear()
            self._bakiye_guncelle()
            self._satir_listesini_yenile()
            self._odeme_listesini_yenile()
            # Legacy override yok; toplam satırlardan
            self._toplamlari_guncelle()
            if hasattr(self, "_alis_toolbar"):
                self._toolbar_guncelle()
                self._doviz_gorunumu_guncelle()
        finally:
            self._fatura_yukleniyor = False
            self._fatura_form_kirli = False
            self._kaynak_butonlarini_yenile()

    def kaydet(self):
        """Kaydeder; pencere açık kalır ve kayıt yeniden yüklenir."""
        return self._kaydet_kapatmadan()

    def _masraf_dagitimlari(self):
        if not self.fatura:
            messagebox.showinfo("Masraf Dağıtımı", "Önce faturayı kaydedin.", parent=self)
            return
        from masraf_dagitim_ui import bagli_dagitimlar_goster

        bagli_dagitimlar_goster(self, alis_fatura_id=int(self.fatura.id))

    def _bagli_iadeler(self):
        if not self.fatura:
            messagebox.showinfo("Bağlı İadeler", "Önce faturayı kaydedin.", parent=self)
            return None
        from alis_iade_ui import BagliIadelerDialog

        pencere = BagliIadelerDialog(self, int(self.fatura.id), fatura_no=self.fatura.fatura_no or "")
        try:
            self.wait_window(pencere)
        finally:
            try:
                if self.winfo_exists():
                    self.grab_set()
            except tk.TclError:
                pass
        return pencere

    def _fatura_ile_kapat_ac(self):
        from fatura_mahsup_ui import fatura_mahsup_ac

        if not self.fatura or not getattr(self.fatura, "id", None):
            messagebox.showwarning(
                "Fatura ile Kapat", "Önce faturayı kaydedip onaylayın.", parent=self
            )
            return
        if (getattr(self.fatura, "durum", None) or "") == "İPTAL":
            messagebox.showerror(
                "Fatura ile Kapat", "İptal edilmiş belgede mahsup yapılamaz.", parent=self
            )
            return
        if (getattr(self.fatura, "durum", None) or "") in ("TASLAK", "YENİ", "YENI", ""):
            messagebox.showwarning(
                "Fatura ile Kapat",
                "Mahsup yalnız onaylı (cari hareketi oluşmuş) belgelerde yapılabilir.",
                parent=self,
            )
            return
        cari_id = getattr(self.fatura, "cari_id", None)
        if not cari_id:
            messagebox.showwarning("Fatura ile Kapat", "Cari seçili değil.", parent=self)
            return
        cari = getattr(self.fatura, "cari", None)

        def _yenile():
            try:
                kb = getattr(self, "_odeme_kapatma_bilgisi", None)
                if kb is not None:
                    kb.yenile()
            except Exception:
                pass
            try:
                if hasattr(self, "_toolbar_guncelle"):
                    self._toolbar_guncelle()
            except Exception:
                pass

        fatura_mahsup_ac(
            self,
            cari_id=int(cari_id),
            belge_no=self.fatura.fatura_no or "",
            belge_turu="ALIS",
            para_birimi=getattr(self.fatura, "para_birimi", None) or "TRY",
            cari_adi=getattr(cari, "unvan", "") or "",
            yenile_callback=_yenile,
        )

    def faturayi_iptal_et(self):
        if not self.fatura:
            self.destroy()
            return
        if messagebox.askyesno("Faturayı iptal et", "Bu fatura iptal edilsin mi?", parent=self):
            try:
                AlisFaturasiService.iptal_et(self.fatura.id)
            except ValueError as hata:
                messagebox.showerror("İşlem yapılamadı", str(hata), parent=self)
                return
            self.result = True
            self.destroy()

    def _fatura_kalici_sil_ac(self):
        from fatura_kalici_sil_ui import fatura_kalici_sil_ac

        if not self.fatura or not getattr(self.fatura, "id", None):
            messagebox.showwarning(
                "Faturayı Kalıcı Sil", "Önce kaydedilmiş bir fatura açın.", parent=self
            )
            return
        fatura_kalici_sil_ac(
            self,
            tur="ALIS",
            fatura_id=int(self.fatura.id),
            kapat_callback=lambda: (setattr(self, "result", True), self.destroy()),
        )


class _ListeSecDialog(tk.Toplevel):
    def __init__(self, parent, baslik, etiketler):
        super().__init__(parent)
        self.result = None
        self.title(baslik)
        self.geometry("480x320")
        self.transient(parent)
        self.grab_set()
        self.liste = tk.Listbox(self)
        self.liste.pack(fill="both", expand=True, padx=10, pady=10)
        for e in etiketler:
            self.liste.insert("end", e)
        ttk.Button(self, text="Seç", command=self.sec).pack(pady=8)

    def sec(self):
        secim = self.liste.curselection()
        if secim:
            self.result = secim[0]
            self.destroy()


# Alış iade faturası ekranı ayrı modülde (taslak → onay, kaynak kontrolü); eski ad korunur.
from alis_iade_ui import AlisIadeFaturasiPenceresi as AlisIadeFaturasiDialog  # noqa: E402,F401
