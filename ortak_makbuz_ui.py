"""Ortak makbuz katmanının ekran işlemleri: aç, düzenle, kalıcı sil, kaynak faturayı aç."""
from __future__ import annotations

import uuid
import tkinter as tk
from tkinter import messagebox, simpledialog

from database import ortak_makbuz_service as om


def tutar_yazi(tutar, pb="TRY") -> str:
    if tutar is None:
        return "—"
    metin = f"{float(tutar):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{metin} {'TL' if pb == 'TRY' else pb}"


def finans_alt_sayfa_ac(app, anahtar: str) -> None:
    """Sol menü ve Finans ana ekranı için tek yönlendirme."""
    from database.access import yetki_var

    if not yetki_var("finans_goruntuleme", "goruntuleme"):
        raise PermissionError("Bu ekranı görüntüleme yetkiniz yok.")
    if anahtar == "kasalar_sayfasi_ac":
        from finans_ui import kasalar_sayfasi_goster

        kasalar_sayfasi_goster(app)
    elif anahtar in ("tahsilat_makbuzlari_ac", "odeme_makbuzlari_ac"):
        from kasa_makbuz_ui import kasa_makbuzlari_sayfasi

        kasa_makbuzlari_sayfasi(app, makbuz_turu="TAHSILAT" if anahtar.startswith("tahsilat") else "ODEME")
    else:
        raise ValueError(f"Bilinmeyen finans ekranı: {anahtar}")
    kabuk = getattr(app, "_ana_panel_kabuk", None)
    if kabuk is not None and hasattr(kabuk, "_alt_oge_isaretle"):
        kabuk._alt_oge_isaretle(anahtar)


def _bekle(parent, dlg):
    try:
        if dlg is not None and dlg.winfo_exists():
            parent.wait_window(dlg)
    except tk.TclError:
        pass


def ac(parent, kayit: dict, *, duzenle=False, on_degisti=None, bekle=False) -> None:
    from database.access import yetki_var

    om.dogrula(kayit)
    if duzenle:
        if not yetki_var("finans_duzenleme"):
            raise PermissionError("Düzenleme için finans düzenleme yetkisi gerekir.")
        if kayit["iptal"]:
            raise ValueError(f"{kayit['belge_no']} iptal edilmiş; düzenlenemez.")
    k, no = kayit["kaynak"], kayit["belge_no"]
    geri = (lambda _m=None: on_degisti()) if on_degisti else None

    if k in ("makbuz", "virman"):
        from kasa_makbuz_ui import KasaMakbuzDialog

        if k == "virman":
            dlg = KasaMakbuzDialog(parent, makbuz_turu="TAHSILAT", virman_id=kayit["id"], on_kayit=geri)
        else:
            dlg = KasaMakbuzDialog(parent, makbuz_turu=kayit["tur"], makbuz_id=kayit["id"], on_kayit=geri)
        if duzenle:
            dlg.duzenlemeye_gec()
        if bekle:
            _bekle(parent, dlg)
        return

    import belge_onizleme_ui as bo

    if k == "kk_cekimi":
        if kayit["iptal"]:
            raise ValueError("İptal edilmiş fiş görüntülenemez / güncellenemez.")
        from app import KkCekimiDialog

        dlg = KkCekimiDialog(parent, belge_no=no)
        _bekle(parent, dlg)
        if not dlg.result:
            return
    elif k == "kk_odeme":
        if not bo._kk_odeme_formu_ac(parent, no):
            raise ValueError(f"{no} kart ödemesi açılamadı.")
    elif k == "pos":
        bo.pos_fisi_ac(parent, belge_no=no, pos_valor_id=kayit["id"], cari_id=kayit["cari_id"])
    elif k == "finans" and kayit["finans_turu"] in om.HAVALE_TURLERI:
        if not bo.hareket_belgeyi_ac(parent, kayit["finans_turu"], no, cari_id=kayit["cari_id"]):
            raise ValueError(f"{no} havale evrakı açılamadı.")
    elif k == "cari" and (not kayit["hareket_id"] or kayit.get("evo_es")):
        if duzenle:
            raise ValueError(f"{no} aktarım/eski cari kaydıdır ve bu listeden düzenlenemez. "
                             "Kaydı cari kartından veya Banka Hareketleri ekranından inceleyin.")
        bo.cari_islem_onizle(parent, no, islem_id=kayit["id"])
    else:
        from database import kasa_evrak_service as ks
        from kasa_evrak_ui import KasaEvrakDialog

        d = ks.getir(kayit["hareket_id"])
        if d["firma"] != kayit["firma"] or d["belge_no"] != no:
            raise ValueError(f"{no} değişmiş. Listeyi yenileyin.")
        if duzenle and d["tur"] not in ("fatura", "iade", "cari", "aktarim"):
            raise ValueError(d.get("hata") or f"{no} kaydı bu listeden düzenlenemez; kaynak evrakını kullanın.")
        dlg = KasaEvrakDialog(parent, d)
        if duzenle:
            dlg.duzenle()
        _bekle(parent, dlg)
        if not dlg.degisti:
            return
    if on_degisti:
        on_degisti()


def silme_metni(o: dict) -> str:
    no = f"{o['makbuz_no']} / {o['belge_no']}" if o["makbuz_no"] else o["belge_no"]
    if o["iptal"]:
        etki = "Kayıt daha önce iptal edilmiş; bakiyeler ikinci kez değişmez."
    else:
        etki = "Yalnız bu kaydın cari, kasa/banka ve kapama etkileri geri alınır."
        if o.get("etki"):
            etki += "\n" + o["etki"]
    fatura = ", ".join(f[2] for f in o["faturalar"])
    return (f"Belge: {no}\nCari: {o['cari']}\nTarih: {o['tarih']:%d.%m.%Y}\n"
            f"Tutar: {tutar_yazi(o['tutar'], o['para_birimi'])}\n"
            + (f"Bağlı fatura: {fatura} (fatura silinmez)\n" if fatura else "")
            + f"\n{etki}\n\nKayıt kalıcı olarak silinsin mi? Bu işlem geri alınamaz.")


def kalici_sil(parent, kayit: dict) -> bool:
    try:
        ozet = om.silme_ozeti(kayit)
    except Exception as hata:
        messagebox.showerror("Kalıcı Sil", str(hata), parent=parent)
        return False
    anahtar = uuid.uuid4().hex
    if not messagebox.askyesno("Kalıcı Sil", silme_metni(ozet), parent=parent, icon="warning", default="no"):
        return False
    try:
        om.kalici_sil(ozet, istek_anahtari=anahtar)
    except Exception as hata:
        messagebox.showerror("Kalıcı Sil", f"{kayit['belge_no']} silinmedi.\n\n{hata}", parent=parent)
        return False
    try:
        from belge_onizleme_ui import _cari_ve_pos_yenile

        _cari_ve_pos_yenile(parent)
    except Exception:
        pass
    return True


def kaynak_fatura_ac(parent, kayit: dict) -> bool:
    guncel = om.bul(kayit["kaynak"], om.dogrula(kayit)["id"])
    faturalar = guncel["faturalar"]
    if not faturalar:
        raise ValueError(guncel["bag_hatasi"] or f"{kayit['belge_no']} bir faturaya bağlı değil.")
    secim = faturalar[0]
    if len(faturalar) > 1:
        liste = "\n".join(f"{i}. {f[2]}" for i, f in enumerate(faturalar, 1))
        n = simpledialog.askinteger("Kaynak Fatura", f"Açılacak faturanın sıra numarası:\n{liste}",
                                    parent=parent, minvalue=1, maxvalue=len(faturalar), initialvalue=1)
        if not n:
            return False
        secim = faturalar[n - 1]
    kt, kid, _no = secim
    if kt == "hizmet":
        from database.hizmet_faturasi_service import HizmetFaturasiService
        from hizmet_fatura_ui import HizmetFaturaDialog

        f = HizmetFaturasiService.getir(kid)
        if not f:
            raise ValueError("Hizmet faturası bulunamadı.")
        _bekle(parent, HizmetFaturaDialog(parent, hizmet_turu=f.fatura_turu, fatura=f))
        return True
    from belge_onizleme_ui import belge_id_ile_ac

    if not belge_id_ile_ac(parent, belge_id=kid, belge_turu=kt):
        raise ValueError("Kaynak fatura açılamadı.")
    return True
