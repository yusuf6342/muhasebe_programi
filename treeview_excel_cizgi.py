"""Treeview Excel ızgarası — yatay/dikey çizgiler yalnızca satır/sütun sınırlarında.

Çizgiler Treeview'un kendi koordinat sisteminde (bbox ile aynı) place edilir;
tree.master + winfo_x/y ofseti kullanılmaz (padding/bordermode sapması olmaz).
Yatay çizgi satır alt sınırında; dikey çizgi sütun kenarında. Overlay tıklamaları
Treeview'a iletilir; metin etiketleri yenile_sonrasi ile üstte kalır.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable


# İnce açık gri hücre sınırı (ekran ölçeğinde ~1 px Frame/Canvas çizgisi)
CIZGI_RENK = "#C6CCD3"


class TreeviewExcelCizgi:
    """Bir Treeview için ince Excel ızgara overlay'i."""

    def __init__(
        self,
        host: tk.Misc,
        tree: ttk.Treeview,
        *,
        style_name: str = "Treeview",
        bag_adi: str = "excel",
        tiklama_sonrasi: Callable[[], None] | None = None,
        yenile_sonrasi: Callable[[], None] | None = None,
    ):
        self.host = host
        self.tree = tree
        self.style_name = style_name
        self.bag_adi = bag_adi
        self.tiklama_sonrasi = tiklama_sonrasi
        self.yenile_sonrasi = yenile_sonrasi
        self._cizgiler: list[tk.Frame] = []
        self._bos_canvas: tk.Canvas | None = None
        self._after: Any = None
        self._kurulu = False
        self._onceki_yscroll = None
        self._onceki_xscroll = None
        self._yukleme_bekliyor = False
        self._ciziyor = False
        self._son_boyut = None
        self._imza = None
        self.renk = CIZGI_RENK
        self.kalinlik = 1
        self.yatay_acik = True
        self.dikey_acik = True
        self.baslik_var = True

    def temizle(self) -> None:
        for w in self._cizgiler:
            try:
                w.destroy()
            except tk.TclError:
                pass
        self._cizgiler = []
        if self._bos_canvas is not None:
            try:
                self._bos_canvas.destroy()
            except tk.TclError:
                pass
            self._bos_canvas = None
        if self._after is not None:
            try:
                self.host.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None

    def kur(self) -> None:
        if self._kurulu:
            self.yenile()
            return
        tree = self.tree
        parent = tree.master
        dikey = None
        yatay_sb = None
        for w in parent.winfo_children():
            if not isinstance(w, ttk.Scrollbar):
                continue
            try:
                orient = str(w.cget("orient"))
            except tk.TclError:
                continue
            if orient == "vertical" and dikey is None:
                dikey = w
            elif orient == "horizontal" and yatay_sb is None:
                yatay_sb = w

        def planla(_event=None):
            # Hücre editörü / fatura açılışı sırasında çizgi yenilemesi UI'yi kilitlemesin
            if self._ciziyor:
                return
            host = self.host
            if getattr(host, "_satir_editor_aciliyor", False):
                return
            if getattr(host, "_fatura_yukleniyor", False):
                self._yukleme_bekliyor = True
                return
            ed = getattr(host, "_satir_hucre_editor", None)
            if ed is not None:
                try:
                    if ed.winfo_exists():
                        return
                except tk.TclError:
                    pass
            if _event is not None:
                try:
                    boyut = (int(_event.width), int(_event.height))
                except (TypeError, ValueError, AttributeError):
                    boyut = None
                if boyut is not None and boyut != self._son_boyut:
                    self._son_boyut = boyut
                    self._imza = None
                    self._overlay_gizle()
            if self._after is not None:
                try:
                    self.host.after_cancel(self._after)
                except tk.TclError:
                    pass
            # Configure fırtınasını tek yenilemede birleştir (15 ms yetmiyordu)
            self._after = self.host.after(50, self.yenile)

        onceki_y = tree.cget("yscrollcommand")
        onceki_x = tree.cget("xscrollcommand")
        self._onceki_yscroll = onceki_y
        self._onceki_xscroll = onceki_x

        def _scroll_cagir(onceki, sb, *args):
            if onceki:
                try:
                    tree.tk.call(onceki, *args)
                    return
                except tk.TclError:
                    try:
                        if callable(onceki):
                            onceki(*args)
                            return
                    except Exception:
                        pass
            if sb is not None:
                try:
                    sb.set(*args)
                except tk.TclError:
                    pass

        def yscroll_birlesik(*args):
            _scroll_cagir(onceki_y, dikey, *args)
            planla()

        def xscroll_birlesik(*args):
            _scroll_cagir(onceki_x, yatay_sb, *args)
            planla()

        tree.configure(yscrollcommand=yscroll_birlesik, xscrollcommand=xscroll_birlesik)
        tree.bind("<Configure>", planla, add="+")
        tree.bind("<MouseWheel>", planla, add="+")
        tree.bind("<Shift-MouseWheel>", planla, add="+")
        tree.bind("<ButtonRelease-1>", planla, add="+")
        tree.bind("<<TreeviewSelect>>", planla, add="+")
        parent.bind("<Configure>", planla, add="+")
        self._icerik_degisimini_izle(planla)
        self._kurulu = True
        planla()

    def _icerik_degisimini_izle(self, planla: Callable[..., None]) -> None:
        """Satır ekleme/silme sonrası ızgarayı yenile.

        Satır yokken «boş alan» katmanı tüm tabloyu kaplar. Az satır eklenince ne Configure ne de
        kaydırma çubuğu değişir (0..1 aynı kalır); katman yenilenmeyip satırı beyaz boyar ve satır
        yalnız pencere boyutu değişince görünürdü (ör. 1 sonuçlu arama). Treeview'un satır
        değiştiren yöntemleri sarılır; yenileme zaten 50 ms'de birleştirilir.
        """
        tree = self.tree
        if getattr(tree, "_excel_izgara_icerik_izleme", False):
            return
        for ad in ("insert", "delete", "detach", "reattach", "move"):
            orijinal = getattr(tree, ad, None)
            if orijinal is None:
                continue

            def sarmal(*args, _orijinal=orijinal, **kw):
                try:
                    return _orijinal(*args, **kw)
                finally:
                    try:
                        planla()
                    except tk.TclError:
                        pass

            setattr(tree, ad, sarmal)
        try:
            setattr(tree, "_excel_izgara_icerik_izleme", True)
        except Exception:
            pass

    def _stil_rowheight(self) -> int:
        stil = ttk.Style(self.host)
        try:
            return max(8, int(float(stil.lookup(self.style_name, "rowheight") or 28)))
        except (TypeError, ValueError):
            return 28

    def _baslik_yuksekligi(self, tablo_h: int, dcols: list[str]) -> int:
        if not self.baslik_var:
            return 0
        tree = self.tree
        children = list(tree.get_children())
        for item in children:
            for col in dcols:
                try:
                    box = tree.bbox(item, col)
                except tk.TclError:
                    box = None
                if box:
                    y = int(box[1])
                    if y > 2:
                        return y
                    break

        son_baslik = 0
        ust = min(max(8, tablo_h), 160)
        for y in range(0, ust):
            try:
                bolge = tree.identify_region(4, y)
            except tk.TclError:
                continue
            if bolge == "heading":
                son_baslik = y
            elif son_baslik > 0 and bolge in ("cell", "tree", "nothing"):
                return son_baslik + 1
        if son_baslik > 0:
            return son_baslik + 1
        return max(18, int(round(self._stil_rowheight() * 0.9)))

    def _gorunen_kolonlar(self, dcols: list[str]) -> list[str]:
        """Ağaç sütunu (#0) görünüyorsa çizgi hesabına kat. Başlıksız raporlarda ekleme."""
        try:
            goster = set(str(self.tree.cget("show")).split())
        except tk.TclError:
            goster = set()
        if "tree" in goster and "#0" not in dcols:
            return ["#0", *dcols]
        return dcols

    def _kolon_kenarlari(
        self, dcols: list[str], children: list[str]
    ) -> list[tuple[int, int]]:
        tree = self.tree
        for item in children:
            kenarlar: list[tuple[int, int]] = []
            eksik = False
            for col in dcols:
                try:
                    box = tree.bbox(item, col)
                except tk.TclError:
                    box = None
                if box and int(box[2]) > 1:
                    kenarlar.append((int(box[0]), int(box[2])))
                else:
                    eksik = True
                    break
            if not eksik and kenarlar:
                return kenarlar

        toplam_w = sum(max(20, int(tree.column(c, "width") or 20)) for c in dcols) or 1
        try:
            sol = float(tree.xview()[0]) * toplam_w
        except (tk.TclError, ValueError, IndexError):
            sol = 0.0
        kenarlar = []
        cum = 0
        for col in dcols:
            w = max(20, int(tree.column(col, "width") or 20))
            kenarlar.append((int(cum - sol), w))
            cum += w
        return kenarlar

    def yukleme_bitince_yenile(self) -> None:
        """Fatura açılışı bittikten sonra ertelenmiş çizgi yenilemesini çalıştır."""
        self._yukleme_bekliyor = False
        if self._after is not None:
            try:
                self.host.after_cancel(self._after)
            except tk.TclError:
                pass
        self._after = self.host.after(30, self.yenile)

    def _overlay_gizle(self) -> None:
        """Boyut değişirken eski konumdaki çizgi izlerini hemen kaldır."""
        for fr in self._cizgiler:
            try:
                fr.place_forget()
            except tk.TclError:
                pass
        if self._bos_canvas is not None:
            try:
                self._bos_canvas.place_forget()
            except tk.TclError:
                pass

    def yenile(self) -> None:
        self._after = None
        tree = self.tree
        host = self.host
        if getattr(host, "_fatura_yukleniyor", False):
            self._yukleme_bekliyor = True
            return
        self._ciziyor = True
        try:
            self._yenile_govde()
        finally:
            self._ciziyor = False

    def _yenile_govde(self) -> None:
        tree = self.tree
        host = self.host
        try:
            if not tree.winfo_ismapped():
                return
        except tk.TclError:
            return

        dcols = tree["displaycolumns"]
        if not dcols or dcols in ("#all", ("#all",)):
            dcols = tree["columns"]
        dcols = self._gorunen_kolonlar(list(dcols or ()))
        if not dcols:
            return
        try:
            tablo_h = int(tree.winfo_height())
            tablo_w = int(tree.winfo_width())
        except tk.TclError:
            return
        if tablo_h < 8 or tablo_w < 8:
            return

        havuz = self._cizgiler
        self._cizgiler = []
        kullanilan = 0

        def _tiklama_aktar(event, cift=False):
            try:
                rx, ry = int(event.x_root), int(event.y_root)
                x = rx - tree.winfo_rootx()
                y = ry - tree.winfo_rooty()
            except (tk.TclError, TypeError, ValueError):
                return "break"
            row = tree.identify_row(y)
            if row:
                try:
                    tree.selection_set(row)
                    tree.focus(row)
                except tk.TclError:
                    pass
            try:
                tree.event_generate(
                    "<Double-1>" if cift else "<Button-1>",
                    x=x,
                    y=y,
                    rootx=rx,
                    rooty=ry,
                )
            except tk.TclError:
                pass
            if self.tiklama_sonrasi is not None:
                try:
                    self.tiklama_sonrasi()
                except Exception:
                    pass
            return "break"

        def _sag_tik(event):
            try:
                rx, ry = int(event.x_root), int(event.y_root)
                x = rx - tree.winfo_rootx()
                y = ry - tree.winfo_rooty()
            except (tk.TclError, TypeError, ValueError):
                return "break"
            row = tree.identify_row(y)
            if row:
                try:
                    tree.selection_set(row)
                    tree.focus(row)
                except tk.TclError:
                    pass
            try:
                tree.event_generate("<Button-3>", x=x, y=y, rootx=rx, rooty=ry)
            except tk.TclError:
                pass
            return "break"

        def cizgi() -> tk.Frame:
            nonlocal kullanilan
            if kullanilan < len(havuz):
                fr = havuz[kullanilan]
            else:
                # Doğrudan Treeview üzerinde: bbox ile aynı koordinat sistemi
                fr = tk.Frame(tree, bg=self.renk, highlightthickness=0, bd=0)
                fr.bind("<Button-1>", _tiklama_aktar)
                fr.bind("<Double-1>", lambda e: _tiklama_aktar(e, cift=True))
                fr.bind("<Button-3>", _sag_tik)
            try:
                fr.configure(bg=self.renk)
            except tk.TclError:
                pass
            kullanilan += 1
            self._cizgiler.append(fr)
            return fr

        kal = max(1, int(self.kalinlik or 1))

        def yatay_sinir(x: int, y_tree: int, w: int) -> None:
            """y_tree: Treeview içi Y (bbox ile aynı)."""
            if not self.yatay_acik or w <= 1:
                return
            if y_tree < 0 or y_tree >= tablo_h:
                return
            # bordermode=ignore: tree iç kenar boşluğu tekrar eklenmez
            cizgi().place(
                x=x, y=y_tree, width=max(1, w), height=kal, bordermode="ignore"
            )

        def dikey_sinir(x_tree: int, y_tree: int, h: int) -> None:
            if not self.dikey_acik or h <= 1:
                return
            if x_tree < -2 or x_tree >= tablo_w + 2:
                return
            cizgi().place(
                x=x_tree, y=y_tree, width=kal, height=max(1, h), bordermode="ignore"
            )

        rh_stil = self._stil_rowheight()
        children = list(tree.get_children())
        baslik_h = self._baslik_yuksekligi(tablo_h, dcols)
        kolon_xw = self._kolon_kenarlari(dcols, children)

        # Satır bantları: bbox üst + gerçek alt (sonraki satır üstü veya y+h)
        satir_bantlari: list[tuple[int, int, int]] = []  # ust, alt, bbox_h
        for item in children:
            ustler: list[int] = []
            bbox_hs: list[int] = []
            for col in dcols:
                try:
                    box = tree.bbox(item, col)
                except tk.TclError:
                    box = None
                if not box:
                    continue
                _x, y, _w, h = (int(v) for v in box)
                if h <= 1:
                    continue
                ustler.append(y)
                bbox_hs.append(h)
            if not ustler:
                continue
            ust = min(ustler)
            bbox_h = max(bbox_hs) if bbox_hs else rh_stil
            # max(h, rh_stil) ile altı şişirme: çizgiyi sonraki satıra taşıyabilir — kullanma
            satir_bantlari.append((ust, ust + bbox_h, bbox_h))

        for i in range(len(satir_bantlari)):
            ust, alt, bh = satir_bantlari[i]
            if i + 1 < len(satir_bantlari):
                sonraki_ust = satir_bantlari[i + 1][0]
                if sonraki_ust > ust:
                    satir_bantlari[i] = (ust, sonraki_ust, bh)

        # Başlık
        if baslik_h > 2 and kolon_xw:
            for sira, (x, w) in enumerate(kolon_xw):
                if x + w < 0:
                    continue
                yatay_sinir(x, 0, w)
                yatay_sinir(x, baslik_h, w)
                dikey_sinir(x + w - 1, 0, baslik_h)
                if sira == 0:
                    dikey_sinir(x, 0, baslik_h)

        # Veri satırları
        for ust, alt, _bh in satir_bantlari:
            h_band = max(1, alt - ust)
            for sira, (x, w) in enumerate(kolon_xw):
                if x + w < 0:
                    continue
                dikey_sinir(x + w - 1, ust, h_band)
                if sira == 0:
                    dikey_sinir(x, ust, h_band)
                yatay_sinir(x, alt, w)

        # Boş alan — tek Canvas ile görünür yüksekliği doldur (yüzlerce Frame yok)
        if satir_bantlari:
            y = satir_bantlari[-1][1]
            if len(satir_bantlari) >= 2:
                rh = max(8, satir_bantlari[-1][0] - satir_bantlari[-2][0])
            else:
                rh = max(8, satir_bantlari[-1][2], rh_stil)
        else:
            y = baslik_h
            rh = rh_stil

        kalan_h = tablo_h - y
        if kalan_h >= max(4, rh // 2) and kolon_xw and rh >= 8:
            if self._bos_canvas is None or not self._bos_canvas.winfo_exists():
                bg = "#FFFFFF"
                try:
                    stil = ttk.Style(self.host)
                    bg = stil.lookup(self.style_name, "background") or bg
                except tk.TclError:
                    pass
                cv = tk.Canvas(tree, highlightthickness=0, bd=0, bg=bg)
                cv.bind("<Button-1>", _tiklama_aktar)
                cv.bind("<Double-1>", lambda e: _tiklama_aktar(e, cift=True))
                cv.bind("<Button-3>", _sag_tik)
                self._bos_canvas = cv
            else:
                cv = self._bos_canvas
            try:
                cv.configure(width=max(1, tablo_w), height=max(1, kalan_h))
                cv.place(x=0, y=y, width=tablo_w, height=kalan_h, bordermode="ignore")
                cv.delete("all")
                # Yatay satır sınırları
                yy = rh
                while yy <= kalan_h + 1:
                    for x, w in kolon_xw:
                        if x + w < 0 or x >= tablo_w:
                            continue
                        x0 = max(0, x)
                        x1 = min(tablo_w, x + w)
                        if self.yatay_acik and x1 > x0:
                            cv.create_line(x0, yy, x1, yy, fill=self.renk, width=kal)
                    yy += rh
                # Dikey sütun sınırları
                if self.dikey_acik:
                    for sira, (x, w) in enumerate(kolon_xw):
                        if x + w < 0:
                            continue
                        x_right = x + w - 1
                        if 0 <= x_right < tablo_w:
                            cv.create_line(x_right, 0, x_right, kalan_h, fill=self.renk, width=kal)
                        if sira == 0 and 0 <= x < tablo_w:
                            cv.create_line(x, 0, x, kalan_h, fill=self.renk, width=kal)
                cv.lift()
            except tk.TclError:
                pass
        elif self._bos_canvas is not None:
            try:
                self._bos_canvas.place_forget()
            except tk.TclError:
                pass

        # Kullanılmayan havuz çerçevelerini kaldır
        for fr in havuz[kullanilan:]:
            try:
                fr.destroy()
            except tk.TclError:
                pass

        # Çizgiler Treeview seçim boyasının üstünde kalsın; vurgulu/edit
        # etiketleri yenile_sonrasi ile çizgilerin üstüne alınır.
        for fr in self._cizgiler:
            try:
                fr.lift()
            except tk.TclError:
                pass
        if self._bos_canvas is not None:
            try:
                if self._bos_canvas.winfo_ismapped():
                    self._bos_canvas.lift()
            except tk.TclError:
                pass

        if self.yenile_sonrasi is not None:
            try:
                self.yenile_sonrasi()
            except Exception:
                pass

        # Açık hücre editörü çizgi/overlay yenilemesinden sonra üstte kalsın
        ed = getattr(self.host, "_satir_hucre_editor", None)
        if ed is not None:
            try:
                if ed.winfo_ismapped():
                    ed.lift()
            except tk.TclError:
                pass


def excel_cizgi_bagla(
    host: tk.Misc,
    tree: ttk.Treeview,
    *,
    style_name: str = "Treeview",
    bag_adi: str = "excel",
    renk: str | None = None,
    tiklama_sonrasi: Callable[[], None] | None = None,
    yenile_sonrasi: Callable[[], None] | None = None,
) -> TreeviewExcelCizgi:
    """Host üzerinde tek örnek sakla ve kur.

    Aynı Treeview'a ikinci bağ ikinci katman eklemez; mevcut overlay güncellenir.
    """
    attr = f"_{bag_adi}_excel_overlay"
    mevcut = getattr(tree, "_excel_izgara_overlay", None)
    if not (isinstance(mevcut, TreeviewExcelCizgi) and mevcut.tree is tree):
        mevcut = getattr(host, attr, None)
    if isinstance(mevcut, TreeviewExcelCizgi) and mevcut.tree is tree:
        mevcut.style_name = style_name
        mevcut.tiklama_sonrasi = tiklama_sonrasi
        if yenile_sonrasi is not None:
            mevcut.yenile_sonrasi = yenile_sonrasi
        if renk:
            mevcut.renk = renk
        mevcut.kur()
        try:
            setattr(tree, "_excel_izgara_overlay", mevcut)
        except Exception:
            pass
        setattr(host, attr, mevcut)
        return mevcut
    overlay = TreeviewExcelCizgi(
        host,
        tree,
        style_name=style_name,
        bag_adi=bag_adi,
        tiklama_sonrasi=tiklama_sonrasi,
        yenile_sonrasi=yenile_sonrasi,
    )
    if renk:
        overlay.renk = renk
    try:
        setattr(tree, "_excel_izgara_overlay", overlay)
    except Exception:
        pass
    setattr(host, attr, overlay)
    overlay.kur()
    return overlay


def tabloya_izgara_bagla(
    host: tk.Misc | None,
    tree: ttk.Treeview,
    *,
    style_name: str | None = None,
    bag_adi: str | None = None,
    renk: str = CIZGI_RENK,
    baslik_var: bool | None = None,
    tiklama_sonrasi: Callable[[], None] | None = None,
    yenile_sonrasi: Callable[[], None] | None = None,
) -> TreeviewExcelCizgi | None:
    """Kart hareket / rapor tablolarına standart ince yatay+dikey ızgara bağla."""
    if tree is None:
        return None
    if host is None:
        try:
            host = tree.winfo_toplevel()
        except tk.TclError:
            return None
    if style_name is None:
        try:
            style_name = str(tree.cget("style") or "Treeview") or "Treeview"
        except tk.TclError:
            style_name = "Treeview"
    if not bag_adi:
        bag_adi = f"izg_{abs(id(tree)) % 10_000_000}"
    if baslik_var is None:
        try:
            baslik_var = "headings" in set(str(tree.cget("show") or "").split())
        except tk.TclError:
            baslik_var = True
    try:
        ov = excel_cizgi_bagla(
            host,
            tree,
            style_name=style_name,
            bag_adi=bag_adi,
            renk=renk,
            tiklama_sonrasi=tiklama_sonrasi,
            yenile_sonrasi=yenile_sonrasi,
        )
        ov.renk = renk
        ov.baslik_var = bool(baslik_var)
        return ov
    except Exception:
        return None
