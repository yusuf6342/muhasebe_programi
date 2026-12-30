"""Arızalı ürün / servis takibi tabloları.

Ayrı MetaData kullanır; tam açılış geçişini tetiklemez ve mevcut tablolara dokunmaz.
"""
from __future__ import annotations

from sqlalchemy import (
    Boolean, Column, Date, DateTime, ForeignKey, Index, Integer, LargeBinary, MetaData,
    Numeric, String, Table, Text, UniqueConstraint,
)

meta = MetaData()


def _aktor():
    return [
        Column("kullanici_id", Integer),
        Column("kullanici_adi", String(80)),
        Column("kullanici", String(120)),
        Column("kanal", String(20)),
        Column("cihaz", String(120)),
        Column("kayit_zamani", DateTime, nullable=False),
    ]


K = Table(
    "servis_kabulleri", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("takip_no", String(30), unique=True),
    Column("durum", String(20), nullable=False, index=True),  # TASLAK | ACIK | KAPALI
    Column("surum", Integer, nullable=False, default=1),
    Column("cari_id", Integer, index=True),
    Column("cari_unvan", String(200)),
    Column("ortak_cari", Boolean, nullable=False, default=False),
    Column("sahip_ad", String(200)),
    Column("sahip_surum", Integer, nullable=False, default=1),
    Column("telefon", String(40)),
    Column("getiren", String(200)),
    Column("irtibat_ad", String(200)),
    Column("irtibat_telefon", String(40)),
    Column("kabul_tarihi", Date),
    Column("kabul_saati", String(8)),
    Column("teslim_alan_id", Integer),
    Column("teslim_alan_ad", String(170)),
    Column("sorumlu_id", Integer),
    Column("sorumlu_ad", String(170)),
    Column("takip_tarihi", Date),
    Column("takip_saati", String(8)),
    Column("son_tarih", Date, index=True),
    Column("son_saat", String(8)),
    Column("veri", Text, nullable=False, default="{}"),
    *_aktor(),
)

S = Table(
    "servis_satirlari", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kabul_id", Integer, ForeignKey("servis_kabulleri.id"), nullable=False, index=True),
    Column("sira", Integer, nullable=False),
    Column("stok_id", Integer, index=True),
    Column("urun_kodu", String(60)),
    Column("urun_adi", String(250), nullable=False),
    Column("marka", String(120)),
    Column("model", String(120)),
    Column("seri_no", String(120), index=True),
    Column("barkod", String(80)),
    Column("miktar", Numeric(18, 3), nullable=False),
    Column("birim", String(30), nullable=False),
    Column("onceki_satir_id", Integer, index=True),
    Column("veri", Text, nullable=False, default="{}"),
    Column("ozet", Text, nullable=False, default="{}"),
)

O = Table(
    "servis_olaylari", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kabul_id", Integer, ForeignKey("servis_kabulleri.id"), nullable=False, index=True),
    Column("satir_id", Integer, ForeignKey("servis_satirlari.id"), index=True),
    Column("grup", String(40), nullable=False),
    Column("tur", String(30), nullable=False),
    Column("fiziksel", Boolean, nullable=False, default=False),
    Column("gecerli", Boolean, nullable=False, default=True),
    Column("tarih", Date),
    Column("saat", String(8)),
    Column("saat_kaynak", String(20)),
    Column("miktar", Numeric(18, 3)),
    Column("varlik", String(30)),
    Column("kaynak", String(200)),
    Column("hedef", String(200)),
    Column("personel_id", Integer),
    Column("personel_ad", String(170)),
    Column("karsi_kisi", String(200)),
    Column("veri", Text, nullable=False, default="{}"),
    *_aktor(),
)

E = Table(
    "servis_ekleri", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kabul_id", Integer, ForeignKey("servis_kabulleri.id"), nullable=False, index=True),
    Column("satir_id", Integer, ForeignKey("servis_satirlari.id")),
    Column("olay_id", Integer, ForeignKey("servis_olaylari.id")),
    Column("tur", String(30), nullable=False),
    Column("dosya_adi", String(200), nullable=False),
    Column("mime", String(60), nullable=False),
    Column("boyut", Integer, nullable=False),
    Column("ozet_hash", String(64), nullable=False),
    Column("aciklama", String(300)),
    Column("icerik", LargeBinary, nullable=False),
    *_aktor(),
)

I = Table(
    "servis_istekleri", meta,
    Column("anahtar", String(80), primary_key=True),
    Column("kullanici_id", Integer, nullable=False),
    Column("islem", String(30), nullable=False),
    Column("icerik_hash", String(64), nullable=False),
    Column("sonuc", Text, nullable=False),
    Column("zaman", DateTime, nullable=False),
)

P = Table(
    "servis_personel_eslesme", meta,
    Column("kullanici_id", Integer, primary_key=True),
    Column("personel_id", Integer, nullable=False),
    Column("esleyen", String(120)),
    Column("zaman", DateTime, nullable=False),
    UniqueConstraint("personel_id", name="uq_servis_personel_eslesme"),
)

Index("ix_servis_olay_grup", O.c.kabul_id, O.c.grup)
TABLOLAR = (K, S, O, E, I, P)
