"""İşletme sarf tüketim fişi. Üretim emrine bağlı sarftan bağımsızdır."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.database import Base
from database.models.sube import Sube  # noqa: F401

DURUM_TASLAK = "TASLAK"
DURUM_ONAYLI = "ONAYLI"
DURUM_IPTAL = "IPTAL"
DURUM_ETIKET = {DURUM_TASLAK: "Taslak", DURUM_ONAYLI: "Onaylı", DURUM_IPTAL: "İptal"}

KULLANIM_YERLERI = ("Sevkiyat/Paketleme", "Ofis", "Temizlik/Bakım", "Diğer")


class SarfTuketimFisi(Base):
    __tablename__ = "sarf_tuketim_fisleri"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sube_id: Mapped[int | None] = mapped_column(ForeignKey("subeler.id"), nullable=True, index=True)
    fis_no: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    fis_tarihi: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    depo_id: Mapped[int] = mapped_column(ForeignKey("depolar.id"), nullable=False, index=True)
    kullanim_yeri: Mapped[str] = mapped_column(String(40), nullable=False)
    aciklama: Mapped[str | None] = mapped_column(Text, nullable=True)
    durum: Mapped[str] = mapped_column(String(20), nullable=False, default=DURUM_TASLAK, index=True)
    toplam_maliyet: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    gider_tutari: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    maliyet_tahmini: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    istek_anahtari: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    olusturan: Mapped[str | None] = mapped_column(String(100), nullable=True)
    olusturma_tarihi: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    guncelleme_tarihi: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    onaylayan: Mapped[str | None] = mapped_column(String(100), nullable=True)
    onay_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    iptal_eden: Mapped[str | None] = mapped_column(String(100), nullable=True)
    iptal_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    iptal_nedeni: Mapped[str | None] = mapped_column(String(300), nullable=True)

    satirlar: Mapped[list["SarfTuketimSatiri"]] = relationship(
        "SarfTuketimSatiri", back_populates="fis", cascade="all, delete-orphan",
        order_by="SarfTuketimSatiri.sira_no",
    )
    depo = relationship("Depo")


class SarfTuketimSatiri(Base):
    __tablename__ = "sarf_tuketim_satirlari"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    fis_id: Mapped[int] = mapped_column(ForeignKey("sarf_tuketim_fisleri.id"), nullable=False, index=True)
    sira_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    stok_id: Mapped[int] = mapped_column(ForeignKey("stok_kartlari.id"), nullable=False, index=True)
    stok_kodu: Mapped[str] = mapped_column(String(50), nullable=False)
    stok_adi: Mapped[str] = mapped_column(String(250), nullable=False)
    birim: Mapped[str] = mapped_column(String(30), nullable=False)
    birim_carpani: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=1)
    miktar: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    temel_miktar: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    # Belge birimi başına maliyet; bilinmiyorsa NULL
    birim_maliyet: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    tutar: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    gider_disi_tutar: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    aciklama: Mapped[str | None] = mapped_column(String(300), nullable=True)

    fis: Mapped["SarfTuketimFisi"] = relationship("SarfTuketimFisi", back_populates="satirlar")
    stok = relationship("StokKarti")
    katmanlar: Mapped[list["SarfTuketimKatmani"]] = relationship(
        "SarfTuketimKatmani", back_populates="satir", cascade="all, delete-orphan",
        order_by="SarfTuketimKatmani.id",
    )


class SarfTuketimKatmani(Base):
    """Onayda tüketilen FIFO katmanı ve ona bağlı stok hareketi."""

    __tablename__ = "sarf_tuketim_katmanlari"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    fis_id: Mapped[int] = mapped_column(ForeignKey("sarf_tuketim_fisleri.id"), nullable=False, index=True)
    satir_id: Mapped[int] = mapped_column(ForeignKey("sarf_tuketim_satirlari.id"), nullable=False, index=True)
    lot_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    lot_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    stok_hareket_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    miktar: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    birim_maliyet: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    alista_gider: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    satir: Mapped["SarfTuketimSatiri"] = relationship("SarfTuketimSatiri", back_populates="katmanlar")


class SarfTuketimHesapAyari(Base):
    """Firma bazında sarf tüketim hesap eşleştirmesi."""

    __tablename__ = "sarf_tuketim_hesap_ayarlari"
    __table_args__ = (UniqueConstraint("firma_id", "anahtar", name="uq_sarf_tuketim_hesap_ayar"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    firma_id: Mapped[int] = mapped_column(ForeignKey("firmalar.id"), nullable=False, index=True)
    anahtar: Mapped[str] = mapped_column(String(60), nullable=False)
    hesap_kodu: Mapped[str] = mapped_column(String(30), nullable=False)
    guncelleyen: Mapped[str | None] = mapped_column(String(100), nullable=True)
    guncelleme_tarihi: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
