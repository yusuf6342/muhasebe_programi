"""Fatura satır tablosu kolon tercihleri — firma / kullanıcı / ekran bazında.

Satış ve alış fatura satırları için ayrı ekran kodları.
Gizleme yalnızca displaycolumns ile; values / veri modeli değişmez.
"""

from __future__ import annotations

import json
import logging
import os
import tkinter as tk
from copy import deepcopy
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk
from typing import Any, Callable

logger = logging.getLogger(__name__)

EKRAN_SATIS = "satis_faturasi_satirlari"
EKRAN_SATIS_IADE = "satis_iade_faturasi_satirlari"
EKRAN_ALIS = "alis_faturasi_satirlari"
EKRAN_ALIS_IADE = "alis_iade_faturasi_satirlari"
# İç maliyet yetkisi olan kullanıcı; yetkisizde kolon ayar listesinde de görünmez.
EKRAN_ALIS_IADE_MALIYET = "alis_iade_faturasi_satirlari_maliyetli"
EKRAN_ALIS_IRSALIYE = "alis_irsaliyesi_satirlari"
EKRAN_SATIS_IRSALIYE = "satis_irsaliyesi_satirlari"
EKRAN_ALIS_SIPARIS = "alis_siparisi_satirlari"
EKRAN_SATIS_SIPARIS = "satis_siparisi_satirlari"
EKRAN_TALEP = "satin_alma_talep_satirlari"
EKRAN_STOK_UYARI = "stok_uyari_ihtiyac_listesi"
EKRAN_KK_HAREKET = "kredi_karti_hareket_listesi"
EKRAN_MEVDUAT_HAREKET = "mevduat_kmh_hareket_listesi"
EKRAN_KREDI_HAREKET = "banka_kredi_hareket_listesi"
EKRAN_POS_HAREKET = "pos_hareket_listesi"
EKRAN_IADE_GECMIS = "satis_iade_gecmis_satislar"
EKRAN_KK_EKSTRE_RAPOR = "kk_ekstre_odeme_raporu"
EKRAN_KREDI_TAKSIT_RAPOR = "kredi_taksit_odeme_raporu"

_SATIS_KOLONLARI: tuple[tuple[str, str, int, int, int, bool, bool], ...] = (
    ("sec", "☐", 36, 32, 48, True, True),
    ("sira", "Sıra", 48, 40, 80, True, False),
    ("urun_kodu", "Ürün Kodu", 95, 90, 220, True, False),
    ("urun_adi", "Ürün Adı", 220, 180, 500, True, True),
    ("barkod", "Barkod", 110, 80, 220, True, False),
    ("miktar", "Miktar", 78, 65, 140, True, False),
    ("birim", "Birim", 70, 50, 120, True, False),
    ("fiyat", "Birim Fiyat", 100, 70, 200, True, False),
    ("fiyat_tl", "Birim Fiyat (TL)", 120, 80, 220, False, False),
    ("fiyat_esasi", "Fiyat Esası", 95, 70, 160, False, False),
    ("para_birimi", "PB", 50, 40, 80, True, False),
    ("kur", "Kur", 70, 50, 120, True, False),
    ("iskonto", "İskonto (%)", 160, 100, 280, True, False),
    ("iskonto_tutar", "İskonto Tutarı (KDV Hariç) (TL)", 210, 90, 320, True, False),
    ("iskonto_tutar_dahil", "İskonto Tutarı (KDV Dahil) (TL)", 210, 90, 320, False, False),
    ("matrah", "Satır Matrahı (TL)", 130, 90, 240, True, False),
    ("kdv", "KDV (%)", 80, 72, 120, True, False),
    ("kdv_tutar", "KDV Tutarı (TL)", 120, 70, 180, True, False),
    ("net_birim_haric", "Net Birim Fiyat (KDV Hariç) (TL)", 215, 90, 320, False, False),
    ("net_birim", "Net Birim Fiyat (KDV Dahil) (TL)", 215, 90, 320, True, False),
    ("toplam", "Satır Toplamı (KDV Dahil) (TL)", 205, 90, 320, True, False),
    ("aciklama", "Açıklama", 140, 120, 400, True, False),
)

_FIYAT_EK = (("fiyat_esasi", "Fiyat Esası", 95, 70, 160, False, False),)
_DOVIZ_EK = (
    ("para_birimi", "Para Birimi", 90, 40, 140, False, False),
    ("kur", "Kur", 80, 50, 140, False, False),
    ("fiyat_doviz", "Birim Fiyat (Belge Dövizi)", 180, 80, 280, False, False),
)
_ISKONTO_MATRAH = (
    ("iskonto_tutar", "İskonto Tutarı (KDV Hariç)", 185, 90, 300, True, False),
    ("iskonto_tutar_dahil", "İskonto Tutarı (KDV Dahil)", 185, 90, 300, False, False),
    ("matrah", "Satır Matrahı", 115, 90, 240, True, False),
)
_KDV_TUTAR = ("kdv_tutar", "KDV Tutarı", 105, 70, 200, True, False)
_NET_HARIC = ("net_birim_haric", "Net Birim Fiyat (KDV Hariç)", 190, 90, 300, False, False)
_NET_DAHIL = ("net_birim", "Net Birim Fiyat (KDV Dahil)", 190, 90, 300, False, False)

_ALIS_IADE_KOLONLARI = (
    ("kod", "Kod", 90, 60, 220, True, False),
    ("barkod", "Barkod", 100, 60, 220, True, False),
    ("ad", "Ürün", 200, 140, 500, True, True),
    ("aciklama", "Açıklama", 140, 80, 400, False, False),
    ("miktar", "Miktar", 64, 50, 140, True, False),
    ("birim", "Birim", 56, 45, 120, True, False),
    ("temel", "Temel Karş.", 90, 60, 180, True, False),
    ("fiyat", "Birim Fiyat", 100, 70, 200, True, False),
    *_FIYAT_EK,
    *_DOVIZ_EK,
    ("isk", "İskonto (%)", 85, 60, 200, True, False),
    *_ISKONTO_MATRAH[:2],
    ("net_fiyat", "Net Birim Fiyat (KDV Hariç)", 190, 90, 300, True, False),
    _NET_DAHIL,
    ("net_tutar", "Satır Matrahı", 115, 90, 240, True, False),
    ("kdv", "KDV (%)", 65, 50, 120, True, False),
    _KDV_TUTAR,
    ("toplam", "Satır Toplamı (KDV Dahil)", 180, 90, 300, True, False),
    ("kaynak", "Kaynak", 190, 100, 360, True, False),
)

# id, baslik, genislik, min_w, max_w, gorunur, zorunlu
FATURA_SATIR_KOLON_TANIM: dict[str, tuple[tuple[str, str, int, int, int, bool, bool], ...]] = {
    EKRAN_SATIS: _SATIS_KOLONLARI[:7]
    + (("stok_kaynagi", "Stok Kaynağı", 150, 90, 320, True, False),
       ("lot_secimi", "Lot No", 110, 70, 280, True, False))
    + _SATIS_KOLONLARI[7:],
    EKRAN_SATIS_IADE: _SATIS_KOLONLARI
    + (("kaynak", "Kaynak Satış", 140, 100, 260, True, False),),
    EKRAN_ALIS: (
        ("barkod", "Barkod", 110, 80, 220, True, False),
        ("kod", "Ürün Kodu", 100, 90, 220, True, False),
        ("ad", "Ürün Adı", 220, 180, 500, True, True),
        ("aciklama", "Açıklama", 140, 120, 400, True, False),
        ("miktar", "Miktar", 78, 65, 140, True, False),
        ("birim", "Birim", 70, 50, 120, True, False),
        ("fiyat", "Alış Fiyatı", 100, 70, 200, True, False),
        *_FIYAT_EK,
        *_DOVIZ_EK,
        ("iskonto", "İskonto (%)", 160, 100, 280, True, False),
        *_ISKONTO_MATRAH,
        ("kdv", "KDV (%)", 80, 72, 120, True, False),
        _KDV_TUTAR,
        _NET_HARIC,
        ("net_birim", "Net Birim Fiyat (KDV Dahil)", 190, 90, 300, True, False),
        ("lot", "Lot No", 90, 60, 160, True, False),
        ("lot_girisi", "Lot Girişi", 90, 60, 160, True, False),
        ("toplam", "Satır Toplamı (KDV Dahil)", 180, 90, 300, True, False),
        ("siparis_miktar", "Sipariş Miktarı", 100, 70, 160, True, False),
        ("irsaliye_miktar", "İrsaliye Miktarı", 100, 70, 160, True, False),
        ("fatura_miktar", "Fatura Miktarı", 100, 70, 160, True, False),
    ),
    EKRAN_ALIS_IADE: _ALIS_IADE_KOLONLARI,
    EKRAN_ALIS_IADE_MALIYET: _ALIS_IADE_KOLONLARI + (("maliyet", "İç Maliyet", 95, 60, 200, True, False),),
    EKRAN_ALIS_IRSALIYE: (
        ("kod", "Ürün Kodu", 100, 60, 220, True, False),
        ("ad", "Ürün Adı", 220, 140, 500, True, True),
        ("aciklama", "Açıklama", 140, 80, 400, False, False),
        ("miktar", "Miktar", 80, 55, 140, True, False),
        ("birim", "Birim", 70, 45, 120, True, False),
        ("fiyat", "Alış Fiyatı", 130, 70, 200, True, False),
        *_FIYAT_EK,
        ("isk", "İskonto (%)", 85, 60, 160, True, False),
        *_ISKONTO_MATRAH,
        ("kdv", "KDV (%)", 65, 50, 120, True, False),
        _KDV_TUTAR,
        _NET_HARIC,
        _NET_DAHIL,
        ("tutar", "Satır Toplamı (KDV Dahil)", 180, 90, 300, True, False),
    ),
    EKRAN_SATIS_IRSALIYE: (
        ("sira", "#", 40, 36, 80, True, False),
        ("kod", "Ürün Kodu", 110, 60, 220, True, False),
        ("ad", "Ürün Adı", 240, 140, 500, True, True),
        ("miktar", "Miktar", 80, 55, 140, True, False),
        ("birim", "Birim", 70, 45, 120, True, False),
        ("fiyat", "Birim Fiyat", 125, 70, 200, True, False),
        *_FIYAT_EK,
        ("iskonto", "İskonto (%)", 85, 60, 160, True, False),
        *_ISKONTO_MATRAH,
        ("kdv", "KDV (%)", 65, 50, 120, True, False),
        _KDV_TUTAR,
        _NET_HARIC,
        _NET_DAHIL,
        ("toplam", "Satır Toplamı (KDV Dahil)", 180, 90, 300, True, False),
        ("siparis", "Sipariş", 110, 60, 200, True, False),
        ("fatura", "Faturalanan", 90, 60, 160, True, False),
        ("kalan", "Fatura Kalanı", 105, 60, 160, True, False),
        ("lot", "Lot", 80, 50, 200, True, False),
        ("aciklama", "Açıklama", 150, 80, 400, True, False),
    ),
    EKRAN_ALIS_SIPARIS: (
        ("kod", "Ürün Kodu", 100, 60, 220, True, False),
        ("ad", "Ürün Adı", 220, 140, 500, True, True),
        ("aciklama", "Açıklama", 140, 80, 400, False, False),
        ("miktar", "Miktar", 80, 55, 140, True, False),
        ("birim", "Birim", 70, 45, 120, True, False),
        ("fiyat", "Alış Fiyatı", 130, 70, 200, True, False),
        *_FIYAT_EK,
        ("isk", "İskonto (%) (10+5+2)", 165, 100, 280, True, False),
        *_ISKONTO_MATRAH,
        ("kdv", "KDV (%)", 65, 50, 120, True, False),
        _KDV_TUTAR,
        _NET_HARIC,
        _NET_DAHIL,
        ("tutar", "Satır Toplamı (KDV Dahil)", 180, 90, 300, True, False),
        ("irsaliye", "İrsaliyelenen", 95, 60, 160, False, False),
        ("fatura", "Faturalanan", 90, 60, 160, False, False),
        ("kalan_fatura", "Kalan Fatura", 95, 60, 160, False, False),
    ),
    EKRAN_SATIS_SIPARIS: (
        ("sira", "#", 36, 36, 80, True, False),
        ("kod", "Ürün Kodu", 100, 60, 220, True, False),
        ("ad", "Ürün Adı", 200, 140, 500, True, True),
        ("stok_durumu", "Stok Durumu", 100, 72, 160, True, False),
        ("depolar_toplami", "Depolar Toplamı", 125, 80, 200, True, False),
        ("miktar", "Miktar", 70, 50, 140, True, False),
        ("birim", "Birim", 60, 45, 120, True, False),
        ("fiyat", "Birim Fiyat", 150, 70, 200, True, False),
        *_FIYAT_EK,
        *_DOVIZ_EK[:2],
        ("iskonto", "İskonto (%)", 90, 70, 280, True, False),
        *_ISKONTO_MATRAH[:2],
        ("net", "Satır Matrahı", 115, 90, 240, True, False),
        ("kdv", "KDV (%)", 65, 45, 120, True, False),
        _KDV_TUTAR,
        _NET_HARIC,
        _NET_DAHIL,
        ("toplam", "Satır Toplamı (KDV Dahil)", 180, 90, 300, True, False),
        ("toplam_tl", "Satır Toplamı (TL Karşılığı)", 185, 90, 300, False, False),
        ("termin", "Termin", 80, 60, 140, True, False),
        ("sevk", "Sevk Edilen", 95, 60, 160, True, False),
        ("fatura", "Faturalanan", 95, 60, 160, True, False),
        ("kalan_sevk", "Kalan Sevk", 90, 60, 160, True, False),
        ("kalan_fatura", "Kalan Fatura", 100, 60, 160, True, False),
        ("aciklama", "Açıklama", 140, 80, 400, True, False),
    ),
    EKRAN_TALEP: (
        ("kod", "Stok Kodu", 90, 70, 200, True, False),
        ("ad", "Ürün Adı", 190, 140, 450, True, True),
        ("aciklama", "Teknik Açıklama", 170, 100, 400, True, False),
        ("birim", "Birim", 60, 45, 110, True, False),
        ("miktar", "Miktar", 70, 55, 130, True, True),
        ("siparis", "Sipariş", 65, 50, 120, True, False),
        ("teslim", "Teslim", 65, 50, 120, True, False),
        ("iade", "İade", 55, 45, 110, True, False),
        ("iptal", "İptal", 55, 45, 110, True, False),
        ("kalan", "Kalan", 65, 50, 120, True, False),
        ("stok", "Depo Stok", 75, 55, 130, True, False),
        ("diger", "Diğer Depolar", 85, 55, 140, True, False),
        ("bekleyen", "Bekleyen Sip.", 85, 60, 140, True, False),
        ("termin", "Bekl. Termin", 90, 70, 130, True, False),
        ("tedarikci", "Önerilen Tedarikçi", 140, 90, 300, True, False),
        ("ihtiyac", "İhtiyaç", 80, 70, 120, True, False),
        ("fiyat", "Tahmini B.Fiyat", 95, 70, 160, True, False),
        ("pb", "Döviz", 50, 40, 80, True, False),
        ("kur", "Kur", 65, 50, 120, True, False),
        ("kaynak", "Fiyat Kaynağı", 105, 70, 200, True, False),
        ("tutar", "Tahmini Tutar", 95, 70, 170, True, False),
    ),
    EKRAN_STOK_UYARI: (
        ("oncelik", "Öncelik", 150, 60, 260, True, False),
        ("kod", "Stok Kodu", 95, 70, 200, True, False),
        ("ad", "Ürün Adı", 220, 140, 500, True, True),
        ("marka", "Marka", 90, 50, 200, False, False),
        ("grup", "Grup", 110, 50, 260, False, False),
        ("depo", "Depo", 100, 60, 200, True, False),
        ("birim", "Temel Birim", 70, 45, 120, True, False),
        ("fiziksel", "Fiziksel", 75, 55, 130, True, False),
        ("rezerve", "Rezerve", 65, 50, 120, False, False),
        ("satilabilir", "Satılabilir", 80, 55, 130, True, False),
        ("beklenen", "Beklenen Alım", 90, 55, 140, True, False),
        ("minimum", "Minimum", 70, 50, 120, True, False),
        ("hedef", "Hedef", 70, 50, 120, True, False),
        ("neden", "Neden", 120, 80, 240, True, False),
        ("tukendigi_tarih", "Tükendiği Tarih", 110, 80, 160, True, False),
        ("oneri", "Önerilen Alım", 130, 90, 240, True, False),
        ("oneri_temel", "Öneri (temel)", 90, 60, 150, False, False),
        ("durum", "Durum", 150, 90, 280, True, False),
        ("takip", "Takip", 75, 50, 120, False, False),
        ("tedarikci", "Tedarikçi", 160, 90, 320, True, False),
        ("ted_kaynak", "Tedarikçi Kaynağı", 110, 70, 200, False, False),
        ("son_alis_tarih", "Son Alış (tüm geçmiş)", 120, 70, 160, True, False),
        ("son_alis_fiyat", "Son Alış Net Fiyat", 150, 70, 220, True, False),
        ("son_alis_ted", "Son Alış Tedarikçisi", 150, 80, 300, False, False),
        ("son_satis_tarih", "Son Satış (tüm geçmiş)", 120, 70, 160, True, False),
        ("son_satis_fiyat", "Son Satış Net Fiyat", 150, 70, 220, False, False),
        ("son_satis_musteri", "Son Satış Müşterisi", 150, 80, 300, False, False),
        ("donem_son_alis", "Dönemdeki Son Alış", 120, 70, 160, False, False),
        ("donem_son_satis", "Dönemdeki Son Satış", 120, 70, 160, False, False),
        ("donem_alis", "Dönem Alış", 85, 55, 140, False, False),
        ("donem_alis_iade", "Dönem Alış İade", 95, 55, 150, False, False),
        ("donem_satis", "Dönem Satış", 85, 55, 140, True, False),
        ("donem_satis_iade", "Dönem Satış İade", 100, 55, 150, False, False),
        ("donem_net_satis", "Dönem Net Satış", 100, 55, 150, False, False),
        ("musteri_talebi", "Bekleyen Müşteri Sip.", 110, 60, 160, True, False),
        ("diger_depo", "Diğer Depolar", 90, 55, 140, True, False),
        ("tahmini_fiyat", "Tahmini B.Fiyat", 100, 70, 170, False, False),
        ("tahmini_bedel", "Tahmini Bedel", 110, 70, 180, True, False),
        ("pb", "Döviz", 50, 40, 80, True, False),
        ("ilk_olusma", "İlk Oluşma", 120, 80, 170, False, False),
        ("son_degerlendirme", "Son Değerlendirme", 120, 80, 170, False, False),
        ("ayar_kaynak", "Ayar Kaynağı", 140, 80, 280, False, False),
    ),
    # Banka hareket listeleri (görünürlük / sıra / genişlik)
    EKRAN_KK_HAREKET: (
        ("islem_tarihi", "İşlem tarihi", 95, 70, 160, True, False),
        ("saat", "İşlem Saati", 110, 80, 160, True, False),
        ("tarih", "Yansıma", 90, 70, 150, True, False),
        ("belge", "Belge", 110, 80, 200, True, True),
        ("cari_kodu", "Cari Hesap Kodu", 100, 70, 180, True, False),
        ("cari_adi", "Cari Hesap Adı", 160, 100, 320, True, False),
        ("hesap", "Hesap", 120, 80, 220, True, False),
        ("kart", "Kart", 110, 70, 200, True, False),
        ("tur", "Hareket", 110, 70, 200, True, False),
        ("taksit", "Taksit", 55, 45, 100, True, False),
        ("kesim", "Ekstre kesim", 95, 70, 160, True, False),
        ("son_odeme", "Son ödeme", 95, 70, 160, True, False),
        ("tutar", "Tutar", 90, 70, 160, True, True),
        ("yon", "Yön", 55, 45, 90, True, False),
        ("durum", "Durum", 80, 55, 140, True, False),
        ("aciklama", "Açıklama", 160, 100, 400, True, False),
    ),
    EKRAN_MEVDUAT_HAREKET: (
        ("tarih", "İşlem tarihi", 95, 70, 160, True, True),
        ("saat", "İşlem saati", 110, 80, 160, True, False),
        ("tur", "Hareket / Evrak", 150, 100, 260, True, False),
        ("belge", "Belge No", 110, 80, 200, True, True),
        ("cari", "Cari / Banka", 200, 120, 360, True, False),
        ("giris", "Giriş", 100, 70, 160, True, False),
        ("cikis", "Çıkış", 100, 70, 160, True, False),
        ("bakiye", "Bakiye", 110, 80, 180, True, False),
        ("aciklama", "Açıklama", 180, 100, 400, True, False),
    ),
    EKRAN_KREDI_HAREKET: (
        ("tarih", "İşlem tarihi", 95, 70, 160, True, True),
        ("saat", "İşlem Saati", 110, 80, 160, True, False),
        ("tur", "Hareket", 130, 90, 240, True, False),
        ("belge", "Belge", 110, 80, 200, True, True),
        ("hesap", "Hesap", 130, 90, 240, True, False),
        ("kredi", "Kredi", 120, 80, 220, True, False),
        ("giris", "Borç (+)", 95, 70, 160, True, False),
        ("cikis", "Ödeme (−)", 95, 70, 160, True, False),
        ("esleme", "Eşleme", 90, 60, 160, True, False),
        ("aciklama", "Açıklama", 200, 100, 400, True, False),
    ),
    EKRAN_POS_HAREKET: (
        ("tarih", "İşlem tarihi", 95, 70, 160, True, True),
        ("saat", "İşlem saati", 110, 80, 160, True, False),
        ("tur", "Hareket", 150, 100, 260, True, False),
        ("belge", "Belge", 110, 80, 200, True, True),
        ("cari", "Cari", 160, 100, 320, True, False),
        ("giris", "Giriş", 100, 70, 160, True, False),
        ("cikis", "Çıkış", 100, 70, 160, True, False),
        ("bakiye", "Bakiye", 105, 80, 180, True, False),
        ("aciklama", "Açıklama", 180, 100, 400, True, False),
    ),
    # Satıştan iade ekranındaki «Geçmiş Satış Bilgisi» (belge satır tablosundan bağımsız)
    EKRAN_IADE_GECMIS: (
        ("tarih", "Tarih", 85, 70, 140, True, False),
        ("fatura", "Fatura No", 130, 90, 240, True, True),
        ("odeme", "Ödeme Şekli", 200, 90, 380, True, False),
        ("miktar", "Satılan Miktar", 110, 70, 180, True, False),
        ("net_fiyat", "Net Birim Fiyat (KDV Hariç)", 180, 90, 300, True, False),
        ("net_tutar", "Net Satır Tutarı (KDV Hariç)", 180, 90, 300, True, False),
        ("kdv_dahil", "Satır Tutarı (KDV Dahil)", 160, 90, 280, True, False),
        ("iade", "Önceki İade", 95, 70, 180, True, False),
        ("kalan", "Kalan İade Edilebilir", 140, 80, 220, True, False),
        ("durum", "İade Durumu", 125, 80, 220, True, False),
    ),
    EKRAN_KK_EKSTRE_RAPOR: (
        ("banka", "Banka", 110, 70, 200, True, True),
        ("kart", "Kart", 150, 90, 260, True, True),
        ("donem", "Ekstre Dönemi", 150, 90, 240, True, False),
        ("son_odeme_tarihi", "Son Ödeme", 95, 70, 160, True, True),
        ("ekstre_borcu", "Ekstre Borcu", 100, 70, 180, True, True),
        ("toplam_odenen", "Toplam Ödenen", 110, 70, 180, True, True),
        ("kalan", "Kalan Borç", 100, 70, 180, True, True),
        ("odeme_durumu", "Durum", 150, 90, 240, True, True),
        ("sirket_sahis", "Şirket/Şahıs", 90, 60, 160, False, False),
        ("kesim_tarihi", "Kesim Tarihi", 95, 70, 160, False, False),
        ("para_birimi", "PB", 50, 40, 80, False, False),
        ("aralikta_odenen", "Aralıkta Ödenen", 110, 70, 180, False, False),
        ("mahsup", "Mahsup/İade", 95, 70, 160, False, False),
        ("gecikme", "Gecikmişlik", 90, 60, 140, False, False),
        ("son_fiili_odeme", "Son Fiili Ödeme", 110, 70, 180, False, False),
        ("odeme_hesabi", "Ödeme Hesabı", 120, 70, 220, False, False),
        ("odeme_yontemi", "Yöntem", 90, 60, 160, False, False),
        ("belge", "Kaynak Belge", 120, 70, 220, False, False),
    ),
    EKRAN_KREDI_TAKSIT_RAPOR: (
        ("banka", "Banka", 110, 70, 200, True, True),
        ("kredi", "Kredi", 160, 90, 280, True, True),
        ("taksit_no", "Taksit No", 70, 50, 120, True, True),
        ("vade_tarihi", "Vade", 95, 70, 160, True, True),
        ("plan_tutar", "Taksit Tutarı", 100, 70, 180, True, True),
        ("toplam_odenen", "Toplam Ödenen", 110, 70, 180, True, True),
        ("kalan", "Kalan Borç", 100, 70, 180, True, True),
        ("odeme_durumu", "Durum", 150, 90, 240, True, True),
        ("hesap", "Hesap", 120, 70, 220, False, False),
        ("para_birimi", "PB", 50, 40, 80, False, False),
        ("anapara", "Anapara", 90, 60, 160, False, False),
        ("faiz", "Faiz", 80, 55, 140, False, False),
        ("vergi", "Vergi", 80, 55, 140, False, False),
        ("masraf", "Masraf", 80, 55, 140, False, False),
        ("aralikta_odenen", "Aralıkta Ödenen", 110, 70, 180, False, False),
        ("mahsup", "Diğer Kapama", 95, 70, 160, False, False),
        ("gecikme", "Gecikmişlik", 90, 60, 140, False, False),
        ("son_fiili_odeme", "Son Fiili Ödeme", 110, 70, 180, False, False),
        ("odeme_hesabi", "Ödeme Hesabı", 120, 70, 220, False, False),
        ("odeme_yontemi", "Yöntem", 90, 60, 160, False, False),
        ("belge", "Kaynak Belge", 120, 70, 220, False, False),
    ),
}

_BELGE_DOVIZI_NOTU = " Tutar siparişin para birimindedir; dövizli siparişte hücrede döviz kodu yazar."
_TL_NOTU = " Tutar TL'dir."
_MALI_KOLONLAR = frozenset({
    "iskonto_tutar", "iskonto_tutar_dahil", "matrah", "net", "net_tutar", "kdv_tutar",
    "net_birim_haric", "net_fiyat", "net_birim", "toplam", "tutar",
})
KOLON_ACIKLAMALARI: dict[str, str] = {
    "fiyat": "Yazılan birim fiyat; yanında dahil / +KDV esası görünür.",
    "fiyat_tl": "Yazılan birim fiyatın TL karşılığı.",
    "fiyat_esasi": "Yazılan birim fiyat KDV dahil mi, +KDV mi.",
    "fiyat_doviz": "Yazılan birim fiyat, belgenin para biriminde.",
    "iskonto": "Satır iskontosu oranı. Birden çok oran sırayla uygulanır, toplanmaz.",
    "isk": "Satır iskontosu oranı. Birden çok oran sırayla uygulanır, toplanmaz.",
    "iskonto_tutar": "Satır iskontosunun KDV hariç tutarı. Belge altı genel indirim dahil değildir.",
    "iskonto_tutar_dahil": "Aynı satır iskontosunun KDV dahil karşılığı; ayrı bir indirim değildir.",
    "matrah": "Satır iskontosu düşüldükten sonra KDV hesaplanan tutar.",
    "net": "Satır iskontosu düşüldükten sonra KDV hesaplanan tutar.",
    "net_tutar": "Satır iskontosu düşüldükten sonra KDV hesaplanan tutar.",
    "kdv": "Satırın KDV oranı.",
    "kdv_tutar": "Satırın KDV tutarı.",
    "net_birim_haric": "İskonto sonrası birim fiyat, KDV hariç.",
    "net_fiyat": "İskonto sonrası birim fiyat, KDV hariç.",
    "net_birim": "İskonto sonrası birim fiyat, KDV dahil.",
    "toplam": "Satırın son tutarı: matrah + KDV.",
    "tutar": "Satırın son tutarı: matrah + KDV.",
    "toplam_tl": "Satır toplamının belge kuruyla TL karşılığı.",
    "kur": "Belge para biriminin TL kuru.",
}
MALI_EKRANLAR = frozenset({
    EKRAN_SATIS, EKRAN_SATIS_IADE, EKRAN_ALIS, EKRAN_ALIS_IADE, EKRAN_ALIS_IADE_MALIYET,
    EKRAN_ALIS_IRSALIYE, EKRAN_SATIS_IRSALIYE, EKRAN_ALIS_SIPARIS, EKRAN_SATIS_SIPARIS,
})


def kolon_aciklamasi(ekran_kodu: str, kolon: str) -> str:
    """Başlık araç ipucu: açık başlık + anlamı + para birimi."""
    baslik = kolon_tanim_map(ekran_kodu).get(kolon, {}).get("baslik", "")
    if ekran_kodu not in MALI_EKRANLAR:
        return baslik
    metin = KOLON_ACIKLAMALARI.get(kolon, "")
    if metin and kolon in _MALI_KOLONLAR:
        metin += _BELGE_DOVIZI_NOTU if ekran_kodu == EKRAN_SATIS_SIPARIS else _TL_NOTU
    return f"{baslik} — {metin}" if metin else baslik


_SAG_HIZA = frozenset(
    {"kdv_dahil", "fiyat_tl", "fiyat_doviz", "iskonto_tutar_dahil", "matrah", "net_birim_haric", "net", "net_fiyat",
     "net_tutar", "toplam_tl", "temel", "maliyet", "sevk", "fatura", "irsaliye", "kalan_sevk",
     "kalan_fatura", "depolar_toplami", "siparis_miktar", "irsaliye_miktar", "fatura_miktar",
     "fiyat", "toplam", "miktar", "iskonto_tutar", "kdv_tutar", "kur", "net_birim",
     "stok", "diger", "bekleyen", "tutar", "siparis", "teslim", "iade", "iptal", "kalan",
     "fiziksel", "rezerve", "satilabilir", "beklenen", "minimum", "hedef", "oneri_temel",
     "son_alis_fiyat", "son_satis_fiyat", "donem_alis", "donem_alis_iade", "donem_satis", "donem_satis_iade",
     "donem_net_satis", "musteri_talebi", "diger_depo", "tahmini_fiyat", "tahmini_bedel",
     "giris", "cikis", "bakiye"}
)
_ORTA_HIZA = frozenset({"fiyat_esasi", "stok_durumu", "sec", "sira", "birim", "para_birimi", "kdv", "pb", "termin", "ihtiyac",
                        "son_alis_tarih", "son_satis_tarih", "donem_son_alis", "donem_son_satis",
                        "tukendigi_tarih", "tarih", "islem_tarihi", "kesim", "son_odeme", "vade",
                        "taksit", "yon", "saat"})


# Satış irsaliyesinde «Sipariş» miktar değil sipariş numarasıdır.
_SOL_HIZA_ISTISNA = frozenset({(EKRAN_SATIS_IRSALIYE, "siparis"), (EKRAN_IADE_GECMIS, "fatura")})


def _ayar_kimlik() -> tuple[str, str]:
    firma, kullanici = "0", "0"
    try:
        from database.session_manager import oturum

        firma = str(
            getattr(oturum, "company_id", None)
            or getattr(oturum, "firma_kodu", None)
            or "0"
        )
        kullanici = str(
            getattr(oturum, "user_id", None)
            or getattr(oturum, "kullanici_adi", None)
            or "0"
        )
    except Exception:
        pass
    return firma, kullanici


def kolon_tanim_map(ekran_kodu: str) -> dict[str, dict[str, Any]]:
    tanim = FATURA_SATIR_KOLON_TANIM[ekran_kodu]
    return {
        k: {
            "baslik": b,
            "genislik": g,
            "min_width": mn,
            "max_width": mx,
            "gorunur": gor,
            "zorunlu": zor,
        }
        for k, b, g, mn, mx, gor, zor in tanim
    }


def zorunlu_kolonlar(ekran_kodu: str) -> frozenset[str]:
    return frozenset(k for k, *_, zor in FATURA_SATIR_KOLON_TANIM[ekran_kodu] if zor)


def ayar_dosyasi(ekran_kodu: str) -> Path:
    firma, kullanici = _ayar_kimlik()
    base = (
        Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
        / "MuhasebeProgrami"
        / "ayarlar"
    )
    base.mkdir(parents=True, exist_ok=True)
    safe_f = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(firma))
    safe_u = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(kullanici))
    return base / f"{ekran_kodu}_f{safe_f}_u{safe_u}.json"


def varsayilan_ayarlar(ekran_kodu: str) -> dict:
    tanim = FATURA_SATIR_KOLON_TANIM[ekran_kodu]
    sira = [k for k, *_ in tanim]
    kolonlar = {
        k: {
            "baslik": b,
            "genislik": g,
            "min_width": mn,
            "max_width": mx,
            "gorunur": gor,
            "zorunlu": zor,
        }
        for k, b, g, mn, mx, gor, zor in tanim
    }
    return {"sira": sira, "kolonlar": kolonlar, "_sira": sira}


def _eski_format_birlestir(kayit: dict) -> dict:
    if "kolonlar" in kayit and isinstance(kayit.get("kolonlar"), dict):
        return kayit
    sira = kayit.get("_sira") or kayit.get("sira")
    kolonlar = {
        k: v
        for k, v in kayit.items()
        if k not in ("_sira", "sira", "ekran", "firma_id", "kullanici_id", "profil")
        and isinstance(v, dict)
    }
    return {"sira": sira or [], "kolonlar": kolonlar}


def ayarlari_yukle(ekran_kodu: str) -> dict:
    varsayilan = varsayilan_ayarlar(ekran_kodu)
    bilinen = kolon_tanim_map(ekran_kodu)
    yol = ayar_dosyasi(ekran_kodu)
    kayit: dict | None = None
    if yol.exists():
        try:
            kayit = json.loads(yol.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as hata:
            logger.warning("Kolon ayarı okunamadı (%s): %s — varsayılan", yol, hata)
            return varsayilan
    else:
        if ekran_kodu == EKRAN_SATIS:
            eski = yol.parent / "fatura_satir_kolonlari.json"
            if eski.exists():
                try:
                    kayit = json.loads(eski.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    kayit = None
            if kayit is None:
                # Eski firma_kullanici dosyası
                for aday in yol.parent.glob("fatura_satir_kolonlari_*.json"):
                    try:
                        kayit = json.loads(aday.read_text(encoding="utf-8"))
                        break
                    except (OSError, json.JSONDecodeError):
                        continue
        if kayit is None:
            return varsayilan

    try:
        kayit = _eski_format_birlestir(kayit)
        ham_kolon = kayit.get("kolonlar") or {}
        tanim_sira = list(bilinen.keys())
        sira = [k for k in (kayit.get("sira") or kayit.get("_sira") or []) if k in bilinen]
        for k in bilinen:
            if k not in sira:
                if k == "sec":
                    sira.insert(0, k)
                elif k == "net_birim" and "toplam" in sira:
                    sira.insert(sira.index("toplam"), k)
                else:
                    # Yeni kolon: tanımdaki bir önceki bilinen kolonun hemen arkasına koy
                    idx = tanim_sira.index(k)
                    insert_at = len(sira)
                    for prev in reversed(tanim_sira[:idx]):
                        if prev in sira:
                            insert_at = sira.index(prev) + 1
                            break
                    sira.insert(insert_at, k)
        if "sec" in sira and sira[0] != "sec":
            sira = ["sec"] + [k for k in sira if k != "sec"]
        zorunlu = zorunlu_kolonlar(ekran_kodu)
        kolonlar: dict = {}
        for anahtar, meta in bilinen.items():
            kayitli = anahtar in ham_kolon
            cfg = ham_kolon.get(anahtar) or {}
            try:
                w = int(cfg.get("genislik", meta["genislik"]))
            except (TypeError, ValueError):
                w = meta["genislik"]
            w = max(meta["min_width"], min(w, meta["max_width"]))
            # Kayıtta hiç olmayan yeni kolon: mevcut kullanıcı ayarı gizlemesin → tanım varsayılanı
            g = meta["gorunur"] if not kayitli else bool(cfg.get("gorunur", meta["gorunur"]))
            if anahtar in zorunlu:
                g = True
            kolonlar[anahtar] = {
                "baslik": meta["baslik"],
                "genislik": w,
                "min_width": meta["min_width"],
                "max_width": meta["max_width"],
                "gorunur": g,
                "zorunlu": anahtar in zorunlu,
            }
        if not any(c["gorunur"] for c in kolonlar.values()):
            for k in zorunlu or list(kolonlar)[:1]:
                if k in kolonlar:
                    kolonlar[k]["gorunur"] = True
        return {"sira": sira, "kolonlar": kolonlar, "_sira": sira}
    except Exception as hata:
        logger.exception("Kolon ayarı doğrulanamadı (%s): %s", ekran_kodu, hata)
        return varsayilan


def ayarlari_kaydet(ekran_kodu: str, ayarlar: dict) -> None:
    bilinen = kolon_tanim_map(ekran_kodu)
    zorunlu = zorunlu_kolonlar(ekran_kodu)
    sira = [k for k in (ayarlar.get("sira") or ayarlar.get("_sira") or []) if k in bilinen]
    for k in bilinen:
        if k not in sira:
            sira.append(k)
    ham = ayarlar.get("kolonlar") or ayarlar
    temiz: dict = {}
    for anahtar, meta in bilinen.items():
        cfg = ham.get(anahtar) or {}
        if not isinstance(cfg, dict):
            cfg = {}
        try:
            w = int(cfg.get("genislik", meta["genislik"]))
        except (TypeError, ValueError):
            w = meta["genislik"]
        w = max(meta["min_width"], min(w, meta["max_width"]))
        g = bool(cfg.get("gorunur", meta["gorunur"]))
        if anahtar in zorunlu:
            g = True
        temiz[anahtar] = {"genislik": w, "gorunur": g}
    if not any(c["gorunur"] for c in temiz.values()):
        for k in zorunlu:
            temiz[k]["gorunur"] = True
    firma, kullanici = _ayar_kimlik()
    yol = ayar_dosyasi(ekran_kodu)
    yol.write_text(
        json.dumps(
            {
                "ekran": ekran_kodu,
                "firma_id": firma,
                "kullanici_id": kullanici,
                "sira": sira,
                "kolonlar": temiz,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def flat_to_nested(flat: dict, ekran_kodu: str) -> dict:
    bilinen = kolon_tanim_map(ekran_kodu)
    sira = [k for k in (flat.get("_sira") or flat.get("sira") or []) if k in bilinen]
    for k in bilinen:
        if k not in sira:
            if k == "sec":
                sira.insert(0, k)
            else:
                sira.append(k)
    if "sec" in sira and sira[0] != "sec":
        sira = ["sec"] + [k for k in sira if k != "sec"]
    kolonlar = {}
    for k, meta in bilinen.items():
        cfg = flat.get(k) or {}
        if not isinstance(cfg, dict):
            cfg = {}
        kolonlar[k] = {
            "baslik": meta["baslik"],
            "genislik": int(cfg.get("genislik", meta["genislik"])),
            "gorunur": bool(cfg.get("gorunur", True)),
            "min_width": meta["min_width"],
            "max_width": meta["max_width"],
            "zorunlu": meta["zorunlu"],
        }
    if "sec" in kolonlar:
        kolonlar["sec"]["gorunur"] = True
    return {"sira": sira, "kolonlar": kolonlar, "_sira": sira}


def nested_to_flat(ayar: dict, ekran_kodu: str) -> dict:
    bilinen = kolon_tanim_map(ekran_kodu)
    flat: dict = {}
    for k, meta in bilinen.items():
        cfg = (ayar.get("kolonlar") or {}).get(k) or {}
        flat[k] = {
            "baslik": meta["baslik"],
            "genislik": int(cfg.get("genislik", meta["genislik"])),
            "gorunur": bool(cfg.get("gorunur", meta["gorunur"])),
            "min_width": meta["min_width"],
            "max_width": meta["max_width"],
            "zorunlu": meta["zorunlu"],
        }
    flat["_sira"] = list(ayar.get("sira") or ayar.get("_sira") or list(bilinen))
    return flat


def tabloya_uygula(tree: ttk.Treeview, ekran_kodu: str, ayarlar: dict | None = None) -> dict:
    """displaycolumns + genişlik; columns listesini kesmez."""
    ayar = ayarlar or ayarlari_yukle(ekran_kodu)
    if "kolonlar" not in ayar:
        ayar = flat_to_nested(ayar, ekran_kodu)
    bilinen = kolon_tanim_map(ekran_kodu)
    sira = [k for k in (ayar.get("sira") or []) if k in bilinen]
    for k in bilinen:
        if k not in sira:
            if k == "sec":
                sira.insert(0, k)
            else:
                sira.append(k)
    if "sec" in sira and sira[0] != "sec":
        sira = ["sec"] + [k for k in sira if k != "sec"]
    ayar["sira"] = sira
    ayar["_sira"] = sira

    tum = tuple(k for k, *_ in FATURA_SATIR_KOLON_TANIM[ekran_kodu])
    try:
        mevcut = tuple(tree.cget("columns") or ())
    except tk.TclError:
        mevcut = ()
    if mevcut != tum:
        try:
            tree.configure(columns=tum)
        except tk.TclError:
            pass

    gorunen: list[str] = []
    for anahtar in sira:
        meta = bilinen[anahtar]
        cfg = (ayar.get("kolonlar") or {}).get(anahtar) or {}
        try:
            w = int(cfg.get("genislik", meta["genislik"]))
        except (TypeError, ValueError):
            w = meta["genislik"]
        w = max(meta["min_width"], min(w, meta["max_width"]))
        if (ekran_kodu, anahtar) in _SOL_HIZA_ISTISNA:
            anchor = "w"
        elif anahtar in _SAG_HIZA:
            anchor = "e"
        elif anahtar in _ORTA_HIZA:
            anchor = "center"
        else:
            anchor = "w"
        tree.heading(anahtar, text=meta["baslik"], anchor=anchor)
        tree.column(
            anahtar,
            width=w,
            minwidth=meta["min_width"],
            stretch=(anahtar in ("urun_adi", "ad", "aciklama")),
            anchor=anchor,
        )
        gorunur = bool(cfg.get("gorunur", True)) or meta["zorunlu"]
        ayar.setdefault("kolonlar", {})[anahtar] = {
            **meta,
            "genislik": w,
            "gorunur": gorunur,
        }
        if gorunur:
            gorunen.append(anahtar)
    if not gorunen:
        zor = list(zorunlu_kolonlar(ekran_kodu)) or [tum[0]]
        gorunen = zor
        for k in gorunen:
            ayar["kolonlar"][k]["gorunur"] = True
    tree["displaycolumns"] = gorunen
    return ayar


def tree_genislikleri_oku(tree: ttk.Treeview, ekran_kodu: str, ayar: dict) -> dict:
    ayar = deepcopy(ayar)
    if "kolonlar" not in ayar:
        ayar = flat_to_nested(ayar, ekran_kodu)
    bilinen = kolon_tanim_map(ekran_kodu)
    for anahtar in bilinen:
        try:
            w = int(tree.column(anahtar, "width"))
        except tk.TclError:
            continue
        meta = bilinen[anahtar]
        w = max(meta["min_width"], min(w, meta["max_width"]))
        ayar["kolonlar"].setdefault(anahtar, {})["genislik"] = w
    return ayar


def otomatik_sigdir(tree: ttk.Treeview, kolon_id: str, *, max_ornek: int = 40) -> int:
    try:
        f = tkfont.nametofont("TkDefaultFont")
    except tk.TclError:
        f = tkfont.Font(family="Segoe UI", size=10)
    baslik = tree.heading(kolon_id, "text") or kolon_id
    genislik = f.measure(str(baslik)) + 28
    say = 0
    for iid in tree.get_children(""):
        if say >= max_ornek:
            break
        try:
            deger = tree.set(iid, kolon_id)
        except tk.TclError:
            continue
        genislik = max(genislik, f.measure(str(deger)) + 24)
        say += 1
    return max(40, min(genislik, 480))


def resize_bagla(
    tree: ttk.Treeview,
    ekran_kodu: str,
    *,
    ayar_getter: Callable[[], dict],
    ayar_setter: Callable[[dict], None],
    parent: tk.Misc | None = None,
) -> None:
    """Fare sürükleme bitince debounce kayıt; ayırıcıya çift tık = otomatik sığdır."""
    durum = {"surukleniyor": False, "after": None}

    def _kaydet_genislik():
        durum["after"] = None
        try:
            ayar = tree_genislikleri_oku(tree, ekran_kodu, ayar_getter())
            ayar_setter(ayar)
            ayarlari_kaydet(ekran_kodu, ayar)
        except Exception:
            logger.exception("Kolon genişliği kaydedilemedi")

    def _debounce_kaydet():
        widget = parent or tree
        if durum["after"] is not None:
            try:
                widget.after_cancel(durum["after"])
            except tk.TclError:
                pass
        durum["after"] = widget.after(350, _kaydet_genislik)

    def _btn1(event):
        if tree.identify_region(event.x, event.y) == "separator":
            durum["surukleniyor"] = True
        else:
            durum["surukleniyor"] = False

    def _release(_event=None):
        if durum["surukleniyor"]:
            durum["surukleniyor"] = False
            _debounce_kaydet()

    def _cift(event):
        if tree.identify_region(event.x, event.y) != "separator":
            return
        col = tree.identify_column(event.x)
        try:
            idx = int(str(col).replace("#", "")) - 1
        except ValueError:
            return
        gorunen = list(tree["displaycolumns"] or tree["columns"] or ())
        if idx < 0 or idx >= len(gorunen):
            return
        hedef = gorunen[idx]
        w = otomatik_sigdir(tree, hedef)
        bilinen = kolon_tanim_map(ekran_kodu)
        meta = bilinen.get(hedef) or {}
        w = max(int(meta.get("min_width", 40)), min(w, int(meta.get("max_width", 500))))
        tree.column(hedef, width=w)
        _debounce_kaydet()
        return "break"

    tree.bind("<ButtonPress-1>", _btn1, add="+")
    tree.bind("<ButtonRelease-1>", _release, add="+")
    tree.bind("<Double-Button-1>", _cift, add="+")


class FaturaSatirKolonAyarDialog(tk.Toplevel):
    """Kolon görünürlük / sıra / genişlik — Uygula / Vazgeç / Varsayılana Dön."""

    def __init__(
        self,
        parent,
        ekran_kodu: str,
        mevcut: dict,
        *,
        on_uygula: Callable[[dict], None] | None = None,
        baslik: str | None = None,
    ):
        super().__init__(parent)
        self.ekran_kodu = ekran_kodu
        if "kolonlar" not in mevcut:
            mevcut = flat_to_nested(mevcut, ekran_kodu)
        self.ayarlar = deepcopy(mevcut)
        self.on_uygula = on_uygula
        self._zorunlu = zorunlu_kolonlar(ekran_kodu)
        self._bilinen = kolon_tanim_map(ekran_kodu)
        self.title(baslik or "Kolon Ayarları")
        self.geometry("660x620")
        self.minsize(600, 440)
        self.transient(parent)
        self.grab_set()

        ttk.Label(
            self,
            text="Kolonları göster/gizle, genişlik ve sırayı ayarlayın.\n"
            "Ayarlar bu firma ve kullanıcı için kalıcıdır.",
            font=("Segoe UI", 10),
        ).pack(anchor="w", padx=12, pady=(12, 6))

        ust = ttk.Frame(self)
        ust.pack(fill="x", padx=12, pady=(0, 6))
        ttk.Button(ust, text="Tümünü Göster", command=self._tumunu_goster).pack(side="left")
        ttk.Button(ust, text="Varsayılana Dön", command=self._varsayilan).pack(side="left", padx=6)

        liste = ttk.Frame(self, padding=8)
        liste.pack(fill="both", expand=True, padx=8, pady=4)
        baslik_f = ttk.Frame(liste)
        baslik_f.pack(fill="x")
        ttk.Label(baslik_f, text="Görünür", width=8).pack(side="left")
        ttk.Label(baslik_f, text="Kolon", width=36).pack(side="left")
        ttk.Label(baslik_f, text="Genişlik", width=10).pack(side="left")
        ttk.Label(baslik_f, text="Sıra", width=8).pack(side="left")

        canvas = tk.Canvas(liste, highlightthickness=0)
        kaydir = ttk.Scrollbar(liste, orient="vertical", command=canvas.yview)
        self._ic = ttk.Frame(canvas)
        self._ic.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self._ic, anchor="nw")
        canvas.configure(yscrollcommand=kaydir.set)
        canvas.pack(side="left", fill="both", expand=True)
        kaydir.pack(side="right", fill="y")
        self.bind(
            "<MouseWheel>",
            lambda e: None if isinstance(e.widget, ttk.Spinbox) else canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"),
        )

        self._satirlar: dict = {}
        self._sira = list(self.ayarlar.get("sira") or list(self._bilinen))
        self._listeyi_ciz()

        alt = ttk.Frame(self, padding=12)
        alt.pack(fill="x")
        ttk.Button(alt, text="Vazgeç", command=self.destroy).pack(side="right")
        ttk.Button(alt, text="Uygula", command=self._uygula_kaydet).pack(side="right", padx=8)

    def _listeyi_ciz(self):
        for w in list(self._ic.winfo_children()):
            w.destroy()
        self._satirlar = {}
        for anahtar in self._sira:
            meta = self._bilinen.get(anahtar) or {}
            cfg = (self.ayarlar.get("kolonlar") or {}).get(anahtar) or meta
            satir = ttk.Frame(self._ic)
            satir.pack(fill="x", pady=2)
            gorunur = tk.BooleanVar(value=bool(cfg.get("gorunur", True)))
            genislik = tk.IntVar(value=int(cfg.get("genislik", meta.get("genislik", 90))))
            cb = ttk.Checkbutton(satir, variable=gorunur, width=4)
            cb.pack(side="left", padx=(4, 8))
            if anahtar in self._zorunlu:
                gorunur.set(True)
                try:
                    cb.state(["disabled"])
                except tk.TclError:
                    pass
            ttk.Label(satir, text=meta.get("baslik") or anahtar, width=36).pack(side="left")
            mn = int(meta.get("min_width", 40))
            mx = int(meta.get("max_width", 600))
            ttk.Spinbox(satir, from_=mn, to=mx, textvariable=genislik, width=8).pack(
                side="left", padx=8
            )
            ttk.Button(satir, text="↑", width=3, command=lambda k=anahtar: self._tasi(k, -1)).pack(
                side="left", padx=2
            )
            ttk.Button(satir, text="↓", width=3, command=lambda k=anahtar: self._tasi(k, 1)).pack(
                side="left"
            )
            self._satirlar[anahtar] = (gorunur, genislik)

    def _tasi(self, anahtar, yon):
        self._degerleri_yaz()
        i = self._sira.index(anahtar)
        j = i + yon
        if j < 0 or j >= len(self._sira):
            return
        self._sira[i], self._sira[j] = self._sira[j], self._sira[i]
        self._listeyi_ciz()

    def _degerleri_yaz(self):
        kolonlar = self.ayarlar.setdefault("kolonlar", {})
        for anahtar, (gorunur, genislik) in self._satirlar.items():
            meta = self._bilinen[anahtar]
            try:
                w = int(genislik.get())
            except (tk.TclError, ValueError, TypeError):
                w = meta["genislik"]
            w = max(meta["min_width"], min(w, meta["max_width"]))
            g = True if anahtar in self._zorunlu else bool(gorunur.get())
            kolonlar[anahtar] = {**meta, "genislik": w, "gorunur": g}
        self.ayarlar["sira"] = list(self._sira)
        self.ayarlar["_sira"] = list(self._sira)

    def _tumunu_goster(self):
        for gorunur, _ in self._satirlar.values():
            gorunur.set(True)

    def _varsayilan(self):
        self.ayarlar = varsayilan_ayarlar(self.ekran_kodu)
        self._sira = list(self.ayarlar["sira"])
        self._listeyi_ciz()

    def _uygula_kaydet(self):
        self._degerleri_yaz()
        gorunen = [k for k, c in self.ayarlar["kolonlar"].items() if c.get("gorunur")]
        if not gorunen:
            messagebox.showwarning(
                "Kolon",
                "En az bir kolon görünür olmalıdır. Ürün Adı gizlenemez.",
                parent=self,
            )
            return
        if self.ekran_kodu in (EKRAN_SATIS, EKRAN_SATIS_IADE):
            sira_g = (self.ayarlar["kolonlar"].get("sira") or {}).get("gorunur", True)
            ad_g = (self.ayarlar["kolonlar"].get("urun_adi") or {}).get("gorunur", True)
            if not sira_g and not ad_g:
                messagebox.showwarning(
                    "Kolon",
                    "Sıra ve Ürün Adı aynı anda gizlenemez.",
                    parent=self,
                )
                return
        ayarlari_kaydet(self.ekran_kodu, self.ayarlar)
        if self.on_uygula:
            self.on_uygula(self.ayarlar)
        self.destroy()


# ─── evrak satır tabloları: ortak bağlama ─────────────────────────


def degerleri_sirala(tree: ttk.Treeview, degerler: dict[str, Any]) -> tuple:
    """Kolon kimliği → değer sözlüğünü tablonun gerçek kolon sırasına çevirir."""
    return tuple(degerler.get(k, "") for k in tree["columns"])


def mali_metinler(
    satir: dict, *, matrah, kdv, para: Callable, birim_fiyat: Callable, iskonto=None, tek_iskonto: bool = False,
) -> dict[str, str]:
    """Salt okunur mali kolonlar. Matrah / KDV / iskonto ekranın belge motorundan gelir."""
    from database.fiyat_esas_service import fiyat_esas_etiketi, fiyat_kdv_dahil_mi
    from database.iskonto_hesap_service import satir_gosterim_alanlari

    g = satir_gosterim_alanlari(satir, tek_iskonto=tek_iskonto)
    return {
        "fiyat_esasi": fiyat_esas_etiketi(fiyat_kdv_dahil_mi(satir)),
        "iskonto_tutar": para(g["iskonto_haric"] if iskonto is None else iskonto),
        "iskonto_tutar_dahil": para(g["iskonto_dahil"]),
        "matrah": para(matrah),
        "kdv_tutar": para(kdv),
        "net_birim_haric": birim_fiyat(g["net_birim_haric"]),
        "net_birim": birim_fiyat(g["net_birim_dahil"]),
    }


def baslik_ipucu_bagla(tree: ttk.Treeview, ekran_kodu: str) -> None:
    """Kolon başlığının üzerinde açık adını ve anlamını gösterir (dar kolonda başlık kesilebilir)."""
    if getattr(tree, "_kolon_baslik_ipucu", None) is not None:
        return
    pencere = tree.winfo_toplevel()
    tip = tk.Label(
        pencere, text="", bg="#FFF8DC", fg="#1F2933", font=("Segoe UI", 9), relief="solid", bd=1,
        padx=6, pady=2, justify="left", wraplength=420,
    )
    tree._kolon_baslik_ipucu = tip

    def _gizle(_e=None):
        try:
            tip.place_forget()
        except tk.TclError:
            pass

    def _hareket(event):
        try:
            if tree.identify_region(event.x, event.y) != "heading":
                _gizle()
                return
            kolon = str(tree.column(tree.identify_column(event.x), "id"))
            metin = kolon_aciklamasi(ekran_kodu, kolon)
            if not metin:
                _gizle()
                return
            tip.configure(text=metin)
            tip.update_idletasks()
            x = event.x_root - pencere.winfo_rootx() + 12
            x = max(2, min(x, pencere.winfo_width() - tip.winfo_reqwidth() - 4))
            tip.place(x=x, y=event.y_root - pencere.winfo_rooty() + 20)
            tip.lift()
        except (tk.TclError, KeyError):
            _gizle()

    tree.bind("<Motion>", _hareket, add="+")
    tree.bind("<Leave>", _gizle, add="+")
    tree.bind("<ButtonPress-1>", _gizle, add="+")


def izgara_yenile(tree: ttk.Treeview) -> None:
    ov = getattr(tree, "_excel_izgara_overlay", None)
    if ov is not None:
        try:
            ov.yenile()
        except tk.TclError:
            pass


def evrak_kolonlari_kur(dialog, tree: ttk.Treeview, ekran_kodu: str) -> None:
    """Kayıtlı düzeni uygular; elle sürüklenen genişliği kaydeder."""
    dialog._evrak_kolon_ayar = tabloya_uygula(tree, ekran_kodu, ayarlari_yukle(ekran_kodu))
    resize_bagla(
        tree, ekran_kodu,
        ayar_getter=lambda: dialog._evrak_kolon_ayar,
        ayar_setter=lambda a: setattr(dialog, "_evrak_kolon_ayar", a),
        parent=dialog,
    )
    baslik_ipucu_bagla(tree, ekran_kodu)


def gorunumu_tazele(dialog, tree: ttk.Treeview) -> None:
    """Kolonlar değişince tablo üstündeki parçalar (giriş kutusu, + düğmeleri, çizgiler) yeni yerine oturur."""
    giris = getattr(dialog, "_satir_ici_giris", None)
    if giris is not None:
        giris.tabloya_ekle()

    def _yerlestir():
        try:
            if not tree.winfo_exists():
                return
            if giris is not None and giris.acik_mi():
                giris._yeniden_yerlestir()
            from fatura_satir_yeni_urun import arti_butonlarini_yenile

            arti_butonlarini_yenile(dialog)
        except (tk.TclError, AttributeError):
            pass
        izgara_yenile(tree)

    tree.after_idle(_yerlestir)


def acik_hucreyi_birak(dialog) -> bool:
    """Kolonlar yer değiştirmeden önce açık hücredeki değer satıra yazılır; geçersizse False."""
    hucre = getattr(dialog, "_hucre", None)
    if hucre is not None and hucre.acik_mi() and not hucre.bekleyeni_uygula():
        return False
    if getattr(dialog, "_satir_hucre_editor", None) is not None:
        from fatura_satir_hucre_edit import editoru_birak

        return editoru_birak(dialog)
    return True


def evrak_kolon_ayarlari_ac(
    dialog, tree: ttk.Treeview, ekran_kodu: str, belge_adi: str, sonra: Callable[[], None] | None = None,
) -> FaturaSatirKolonAyarDialog | None:
    """Ortak Kolon Ayarları penceresi; yalnız görünüm tercihini değiştirir."""
    if not acik_hucreyi_birak(dialog):
        return None

    def _uygula(ayar):
        dialog._evrak_kolon_ayar = tabloya_uygula(tree, ekran_kodu, ayar)
        if sonra is not None:
            sonra()
        gorunumu_tazele(dialog, tree)

    return FaturaSatirKolonAyarDialog(
        dialog, ekran_kodu, dialog._evrak_kolon_ayar, on_uygula=_uygula, baslik=f"{belge_adi} — Kolon Ayarları",
    )
