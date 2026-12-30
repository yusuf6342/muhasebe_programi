"""Fatura formlarında satır kimliği, düzeltme kipi ve inceleme notları."""

from __future__ import annotations

import uuid
from decimal import Decimal
from tkinter import messagebox

GENEL_ALANLAR = ("tl_brut_toplam", "tl_genel_toplam", "genel_islem_turu", "genel_islem_orani",
                 "genel_islem_tutari", "rounding_applied", "rounding_target_total",
                 "rounding_version", "invoice_rounding_adjustment")


def yukle(dialog, belge):
    """Forma yüklenen kalıcı satır kimliklerini saklar."""
    dialog._duzeltme_kayit = (int(belge.id), [int(s.id) for s in belge.satirlar if getattr(s, "id", None)]) \
        if getattr(belge, "id", None) else None


def aktif(dialog) -> bool:
    fid = getattr(dialog, "_duzeltme_id", None)
    return bool(fid) and fid == getattr(getattr(dialog, "fatura", None), "id", None)


def baslat(dialog, *yetkiler, belge=None) -> bool:
    from database.access import yazma_zorunlu

    f = belge if belge is not None else getattr(dialog, "fatura", None)
    if f is None or not getattr(f, "id", None):
        messagebox.showinfo("Faturayı Düzelt", "Önce faturayı kaydedin.", parent=dialog)
        return False
    if (f.durum or "") == "İPTAL":
        messagebox.showinfo("Faturayı Düzelt", "İptal edilmiş fatura düzeltilemez.", parent=dialog)
        return False
    try:
        yazma_zorunlu(*yetkiler)
    except Exception as hata:  # noqa: BLE001
        messagebox.showerror("Faturayı Düzelt", str(hata), parent=dialog)
        return False
    dialog._duzeltme_id = f.id
    dialog._duzeltme_net_elle = False
    return True


def bitir(dialog):
    dialog._duzeltme_id = None
    dialog._duzeltme_net_elle = False


def kimlikler(dialog, belge, veriler, satirlar, kaynak=None):
    """Kayıt paketine satır kimliklerini ve açık silme listesini ekler."""
    kayit = getattr(dialog, "_duzeltme_kayit", None)
    if not kayit or belge is None or kayit[0] != getattr(belge, "id", None):
        for s in satirlar:
            s.pop("satir_id", None)
        return
    gecerli = set(kayit[1])
    gorulen, uidler = set(), set()
    for i, s in enumerate(satirlar):
        sid = s.get("satir_id") or s.get("lot_satir_id")
        if sid and (int(sid) not in gecerli or int(sid) in gorulen):
            s.pop("satir_id", None)
            s.pop("lot_satir_id", None)
            sid = None
        if sid:
            gorulen.add(int(sid))
        uid = s.get("satir_uid")
        if not uid or uid in uidler:
            uid = s["satir_uid"] = uuid.uuid4().hex
            if kaynak is not None and i < len(kaynak):
                kaynak[i]["satir_uid"] = uid
        uidler.add(uid)
    veriler["silinen_satirlar"] = [i for i in kayit[1] if i not in gorulen]


def istek_ekle(dialog, veriler, satirlar):
    """Aynı içerik yeniden gönderilirse aynı işlem kimliği kullanılır."""
    from database.fatura_duzeltme_service import icerik_ozeti

    ozet = icerik_ozeti(veriler, satirlar)
    onceki = getattr(dialog, "_duzeltme_istek", None)
    if not onceki or onceki[0] != ozet:
        onceki = dialog._duzeltme_istek = (ozet, uuid.uuid4().hex)
    veriler["_guncelleme_kimligi"] = onceki[1]


def _satir_toplami(dialog) -> Decimal:
    """Formun kendi toplam hesabıyla aynı satır toplamı."""
    t = Decimal("0")
    for s in dialog.satirlar:
        _, _, net, kdv, *_ = dialog._satir_hesapla(s)
        t += Decimal(str(net)).quantize(Decimal("0.01")) + Decimal(str(kdv)).quantize(Decimal("0.01"))
    return t


def satis_baslat(dialog) -> bool:
    from database.fatura_duzeltme_service import k2
    from database.satis_faturasi_service import SatisFaturasiService as S

    if not baslat(dialog, "satis_duzenleme"):
        return False
    f = dialog.fatura
    dialog._duzeltme_fark = k2(S.urun_net_toplam(f)) - k2(S.toplam(f.satirlar)["genel_toplam"])
    dialog._duzeltme_adres = (dialog._fatura_secili_adres() or {}).get("metin") or ""
    dialog._duzeltme_aciklama = dialog._aciklama_metni_oku() or ""
    return True


def net_korunuyor(dialog) -> bool:
    return aktif(dialog) and not getattr(dialog, "_duzeltme_net_elle", False)


def neti_koru(dialog):
    """Düzeltmede kayıtlı genel indirim/yuvarlama korunur; net yalnız satır farkı kadar değişir."""
    if not net_korunuyor(dialog):
        return False
    try:
        brut = _satir_toplami(dialog)
    except Exception:  # noqa: BLE001
        return True
    fark = getattr(dialog, "_duzeltme_fark", Decimal("0"))
    net = brut + fark if fark else None
    dialog._uzlasilan_fiyat_snapshot = None
    dialog._uzlasilan_snapshot_brut = None
    dialog._uzlasilan_tutar = net
    dialog._uzlasilan_ui_kilit = True
    try:
        dialog._uzlasilan_tutar_yaz(net)
    finally:
        dialog._uzlasilan_ui_kilit = False
    return True


def net_elle(dialog, yeni=...) -> bool:
    """Kullanıcı neti gerçekten değiştirdiyse elle düzeltmeye geçer. False: değişiklik yok."""
    if not net_korunuyor(dialog):
        return True
    if yeni is not ... and yeni == getattr(dialog, "_uzlasilan_tutar", None):
        return False
    dialog._duzeltme_net_elle = True
    return True


def kimlik_tasi(dialog, eski, yeni):
    if aktif(dialog) and eski.get("lot_satir_id"):
        yeni["lot_satir_id"] = eski["lot_satir_id"]
    elif eski.get("satir_id"):
        yeni["satir_id"] = eski["satir_id"]


def satis_paketi(dialog, veriler, satirlar):
    if not aktif(dialog):
        return
    kimlikler(dialog, dialog.fatura, veriler, satirlar, dialog.satirlar)
    veriler.pop("fatura_no", None)
    for a in ("tahsilat_tutari", "tahsilat_sekli", "tahsilat_hesabi", "sales_person_id",
              "sales_person_full_name"):
        veriler.pop(a, None)
    if not getattr(dialog, "_duzeltme_net_elle", False):
        for a in GENEL_ALANLAR:
            veriler.pop(a, None)
    if (veriler.get("aciklama") or "") == getattr(dialog, "_duzeltme_aciklama", None):
        veriler.pop("aciklama", None)
    if (veriler.get("adres_metni") or "") == getattr(dialog, "_duzeltme_adres", "") \
            and int(veriler.get("cari_id") or 0) == int(dialog.fatura.cari_id):
        for a in ("adres_no", "adres_tipi", "adres_metni"):
            veriler.pop(a, None)
    else:
        veriler["_adres_degisti"] = True


def hata_satiri(dialog, hata):
    i = getattr(hata, "satir", None)
    if isinstance(i, int):
        try:
            t = getattr(dialog, "satir_tablosu", None) or dialog.tablo
            iid = t.get_children()[i]
            t.selection_set(iid)
            t.see(iid)
        except Exception:  # noqa: BLE001
            pass


def _para(v) -> str:
    try:
        return f"{Decimal(str(v)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:  # noqa: BLE001
        return str(v)


def sonuc_metni(belge) -> str:
    d = getattr(belge, "_duzeltme", None)
    if not d:
        return "Değişiklik yok; kayıtlar olduğu gibi korundu."
    m = f"Düzeltme kaydedildi.\nÖnceki toplam: {_para(d['once']['toplam'])}\n" \
        f"Yeni toplam: {_para(d['sonra']['toplam'])}\nFark: {_para(d['fark'])}"
    return "\n".join([m, *d.get("notlar", [])])


def notlari_goster(dialog, tur, belge=None):
    from database import fatura_duzeltme_service as fds

    f = belge if belge is not None else getattr(dialog, "fatura", None)
    if f is None or not getattr(f, "id", None):
        messagebox.showinfo("İnceleme Notları", "Önce kayıtlı bir fatura açın.", parent=dialog)
        return
    try:
        notlar = fds.inceleme_notlari(tur, f.id)
        gecmis = fds.gecmis(tur, f.id)
    except Exception as hata:  # noqa: BLE001
        messagebox.showerror("İnceleme Notları", str(hata), parent=dialog)
        return
    metin = "\n".join(f"• {n}" for n in notlar[:20]) or "İnceleme gerektiren eski bağlantı bulunmadı."
    if gecmis:
        metin += "\n\nDüzeltme geçmişi:\n" + "\n".join(
            f"{g['zaman']:%d.%m.%Y %H:%M}  {g['kullanici'] or ''}  "
            f"{_para(g['once']['toplam'])} → {_para(g['sonra']['toplam'])}" for g in gecmis[:10])
    messagebox.showinfo("İnceleme Notları ve Düzeltme Geçmişi", metin, parent=dialog)


def guvenli(veriler, getir, kaydet):
    """Yanıt kaybolursa aynı isteğin kaydedilip kaydedilmediğini sorgular."""
    try:
        return kaydet()
    except ValueError:
        raise
    except Exception:
        istek = veriler.get("_guncelleme_kimligi")
        if istek:
            try:
                from database.fatura_duzeltme_service import istek_sonucu

                fid = istek_sonucu(istek)
                belge = getir(int(fid)) if fid else None
                if belge is not None:
                    return belge
            except Exception:  # noqa: BLE001
                pass
        raise


def sonuc_goster(dialog, belge):
    try:
        from fatura_no_ui import listeleri_yenile

        listeleri_yenile(dialog)
    except Exception:  # noqa: BLE001
        pass
    messagebox.showinfo("Fatura Düzeltme", sonuc_metni(belge), parent=dialog)


def notlari_bildir(dialog, belge):
    notlar = (getattr(belge, "_duzeltme", None) or {}).get("notlar")
    if notlar:
        messagebox.showinfo("Fatura Düzeltme", "\n".join(notlar[:10]), parent=dialog)


def son_gecmis(tur, fid, onceki_surum):
    from database.fatura_duzeltme_service import gecmis

    try:
        g = gecmis(tur, fid)
    except Exception:  # noqa: BLE001
        return None
    return g[0] if g and str(g[0].get("onceki_surum")) == str(onceki_surum) else None
