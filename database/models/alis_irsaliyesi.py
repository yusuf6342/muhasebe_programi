from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.database import Base

if TYPE_CHECKING:
    from database.models.cari import Cari
    from database.models.alis_siparisi import AlisSiparisi


class AlisIrsaliyesi(Base):
    __tablename__ = "alis_irsaliyeleri"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    irsaliye_no: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    irsaliye_tarihi: Mapped[date] = mapped_column(Date, nullable=False)
    cari_id: Mapped[int] = mapped_column(ForeignKey("cari_kartlar.id"), nullable=False, index=True)
    sube_id: Mapped[int | None] = mapped_column(ForeignKey("subeler.id"), nullable=True, index=True)
    siparis_id: Mapped[int | None] = mapped_column(ForeignKey("alis_siparisleri.id"), nullable=True, index=True)
    durum: Mapped[str] = mapped_column(String(30), nullable=False, default="AÇIK")
    aciklama: Mapped[str | None] = mapped_column(Text, nullable=True)
    ayrintili_notlar: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_version: Mapped[int] = mapped_column(nullable=False, default=1)
    olusturma_tarihi: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    # Giriş deposu ve tedarikçinin kendi (harici) irsaliye bilgisi
    giris_depo: Mapped[str | None] = mapped_column(String(100), nullable=True)
    harici_irsaliye_no: Mapped[str | None] = mapped_column(String(50), nullable=True)
    harici_irsaliye_tarihi: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Teslim alma / sevkiyat bilgileri
    teslim_adresi: Mapped[str | None] = mapped_column(String(500), nullable=True)
    teslim_il: Mapped[str | None] = mapped_column(String(50), nullable=True)
    teslim_ilce: Mapped[str | None] = mapped_column(String(50), nullable=True)
    planlanan_teslim: Mapped[date | None] = mapped_column(Date, nullable=True)
    teslim_kisi: Mapped[str | None] = mapped_column(String(100), nullable=True)
    teslim_telefon: Mapped[str | None] = mapped_column(String(30), nullable=True)
    sevkiyat_yontemi: Mapped[str | None] = mapped_column(String(50), nullable=True)
    nakliyeci: Mapped[str | None] = mapped_column(String(100), nullable=True)
    arac_plaka: Mapped[str | None] = mapped_column(String(20), nullable=True)
    sofor_adi: Mapped[str | None] = mapped_column(String(100), nullable=True)
    sofor_telefon: Mapped[str | None] = mapped_column(String(30), nullable=True)
    takip_no: Mapped[str | None] = mapped_column(String(50), nullable=True)

    cari: Mapped["Cari"] = relationship("Cari")
    siparis: Mapped["AlisSiparisi | None"] = relationship("AlisSiparisi")
    satirlar: Mapped[list["AlisIrsaliyesiSatiri"]] = relationship(
        "AlisIrsaliyesiSatiri", back_populates="irsaliye", cascade="all, delete-orphan"
    )


class AlisIrsaliyesiSatiri(Base):
    __tablename__ = "alis_irsaliyesi_satirlari"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    irsaliye_id: Mapped[int] = mapped_column(ForeignKey("alis_irsaliyeleri.id"), nullable=False, index=True)
    siparis_satiri_id: Mapped[int | None] = mapped_column(ForeignKey("alis_siparisi_satirlari.id"), nullable=True, index=True)
    urun_kodu: Mapped[str] = mapped_column(String(50), nullable=False)
    urun_adi: Mapped[str] = mapped_column(String(200), nullable=False)
    aciklama: Mapped[str | None] = mapped_column(String(500), nullable=True)
    miktar: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    birim: Mapped[str] = mapped_column(String(20), nullable=False)
    birim_fiyat: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    iskonto_orani: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False, default=0)
    iskonto_orani_2: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False, default=0)
    iskonto_orani_3: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False, default=0)
    kdv_orani: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False, default=20)
    fiyat_kdv_dahil: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    faturalanan_miktar: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    fatura_belge_baglantisi: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Boş fiyat: kayıt ve stok girişi serbest; gerçek sıfır fiyattan ayrıdır.
    fiyat_bekleniyor: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stok_girildi: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    lot_girisi: Mapped[str | None] = mapped_column(String(100), nullable=True)
    maliyet_kesin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    hizmet_id: Mapped[int | None] = mapped_column(nullable=True)
    hizmet_satiri: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    irsaliye: Mapped["AlisIrsaliyesi"] = relationship("AlisIrsaliyesi", back_populates="satirlar")
