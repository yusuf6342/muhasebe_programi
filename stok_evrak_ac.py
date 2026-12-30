"""Stok hareketinden kaynak evrakı kalıcı kimlikle açar."""

from __future__ import annotations

from tkinter import messagebox

from database.database import get_session
from database.models.stok import StokHareketi
from database.stok_service import StokService


def hareket_kaynagi(hareket_id) -> tuple[str, str] | None:
    """Hareket kimliğinden belge no ve tür. Görünen kolon veya satır sırası kullanılmaz."""
    try:
        kimlik = int(hareket_id)
    except (TypeError, ValueError):
        return None
    with get_session() as session:
        hareket = session.get(StokHareketi, kimlik)
        if hareket is None:
            return None
        return (hareket.belge_no or "").strip(), (hareket.hareket_turu or "").strip()


def ac_stok_hareket_evragi(parent, hareket_id) -> bool:
    """Doğru evrakı açar. Kaynak yoksa uyarır; başka evrak açmaz."""
    kaynak = hareket_kaynagi(hareket_id)
    if not kaynak:
        messagebox.showinfo(
            "Evrak",
            "Bu stok hareketinin kaynak kaydı bulunamadı.",
            parent=parent,
        )
        return False
    belge_no, hareket_turu = kaynak
    if not belge_no or hareket_turu.upper() in ("DEVRİ", "DEVRI", "DEVİR"):
        messagebox.showinfo("Evrak", "Bu satırda açılabilir belge yok.", parent=parent)
        return False
    bulunan = StokService.belge_bul(belge_no, hareket_turu)
    if not bulunan:
        messagebox.showinfo(
            "Evrak",
            f"{hareket_turu} / {belge_no} için açılabilir evrak bulunamadı.",
            parent=parent,
        )
        return False
    tur, kimlik = bulunan
    try:
        if tur == "satis_fatura":
            from app import CariDialog, SatisFaturasiDialog
            from database.satis_faturasi_service import SatisFaturasiService

            fatura = SatisFaturasiService.getir(kimlik)
            if not fatura:
                raise ValueError("Satış faturası bulunamadı.")
            dialog = SatisFaturasiDialog(
                parent, fatura=fatura, cari_ac=lambda cari: CariDialog(parent, cari)
            )
            parent.wait_window(dialog)
        elif tur == "alis_fatura":
            from alis_ui import AlisFaturasiDialog
            from app import CariDialog
            from database.alis_faturasi_service import AlisFaturasiService

            fatura = AlisFaturasiService.getir(kimlik)
            if not fatura:
                raise ValueError("Alış faturası bulunamadı.")
            dialog = AlisFaturasiDialog(
                parent,
                fatura=fatura,
                cari_ac=lambda c: CariDialog(parent, c, cari_turu="Tedarikçi"),
            )
            parent.wait_window(dialog)
        elif tur == "alis_irsaliye":
            from alis_ui import AlisIrsaliyesiDialog
            from database.alis_irsaliyesi_service import AlisIrsaliyesiService

            irsaliye = AlisIrsaliyesiService.getir(int(kimlik))
            if not irsaliye:
                raise ValueError("Alış irsaliyesi bulunamadı.")
            if (irsaliye.irsaliye_no or "").strip() != belge_no:
                raise ValueError("Hareket ile irsaliye numarası eşleşmiyor.")
            dialog = AlisIrsaliyesiDialog(parent, irsaliye=irsaliye)
            parent.wait_window(dialog)
        elif tur == "satis_iade":
            from app import SatisIadeFaturasiDialog
            from database.satis_iade_faturasi_service import SatisIadeFaturasiService

            iade = SatisIadeFaturasiService.getir(kimlik)
            if not iade:
                raise ValueError("Satış iade faturası bulunamadı.")
            dialog = SatisIadeFaturasiDialog(parent, iade=iade)
            parent.wait_window(dialog)
        elif tur == "alis_iade":
            from alis_ui import AlisIadeFaturasiDialog
            from database.alis_iade_faturasi_service import AlisIadeFaturasiService

            iade = AlisIadeFaturasiService.getir(kimlik)
            if not iade:
                raise ValueError("Alış iade faturası bulunamadı.")
            dialog = AlisIadeFaturasiDialog(parent, iade=iade)
            parent.wait_window(dialog)
        elif tur == "sarf_tuketim":
            from sarf_tuketim_ui import sarf_fisi_ac

            return sarf_fisi_ac(parent, int(kimlik), belge_no=belge_no)
        elif tur == "stok_sayim":
            from stok_sayim_detay_ui import sayim_fis_detay_penceresi

            sayim_fis_detay_penceresi(parent, int(kimlik), lambda: None, sekme="fisler")
        elif tur == "stok_giris":
            messagebox.showinfo(
                "Stok girişi",
                f"Bu hareket manuel stok girişidir.\nBelge / Lot: {kimlik}",
                parent=parent,
            )
            return False
        else:
            messagebox.showinfo(
                "Evrak",
                f"Bu belge türü ({tur}) için açılış tanımlı değil.",
                parent=parent,
            )
            return False
    except ValueError as hata:
        messagebox.showerror("Evrak açılamadı", str(hata), parent=parent)
        return False
    return True
