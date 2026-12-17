"""Stok sayım fişi — sistem vs sayılan miktar düzeltmesi + geçmiş sayım faturası dönüşüm izi."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.database import Base
from database.models.sube import Sube  # noqa: F401

# Fiş durumları
DURUM_TASLAK = "TASLAK"
DURUM_IPTAL = "İPTAL"
# Uygulanmış fişler (eski kayıtlarla uyumlu): fark var / tamam
DURUM_FARK_VAR = "FARK VAR"
DURUM_TAMAM = "TAMAM"
UYGULANMIS_DURUMLAR = (DURUM_FARK_VAR, DURUM_TAMAM)


class StokSayimFisi(Base):
    __tablename__ = "stok_sayim_fisleri"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sube_id: Mapped[int | None] = mapped_column(ForeignKey("subeler.id"), nullable=True, index=True)
    fis_no: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    fis_tarihi: Mapped[date] = mapped_column(Date, nullable=False)
    depo_id: Mapped[int] = mapped_column(ForeignKey("depolar.id"), nullable=False, index=True)
    durum: Mapped[str] = mapped_column(String(30), nullable=False, default="TASLAK")
    aciklama: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Kullanıcının verdiği kısa sayım başlığı (liste ve fiş başlığında görünür)
    baslik: Mapped[str | None] = mapped_column(String(150), nullable=True)
    olusturma_tarihi: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, nullable=False
    )
    # Sayımın geçerli olduğu an (sistem miktarı bu ana göre okunur); boşsa uygulama anı
    sayim_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    uygulama_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    uygulayan: Mapped[str | None] = mapped_column(String(100), nullable=True)
    iptal_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    iptal_nedeni: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Geçmiş sayım faturasından dönüştürülen fişlerde kaynak belge
    eski_belge_tur: Mapped[str | None] = mapped_column(String(20), nullable=True)
    eski_belge_no: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    # Genel muhasebe fişi önerisi tekrar üretilmesin
    muhasebe_onerildi: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Yalnız takip: kullanıcı parasal özeti kendi muhasebe kaydına işledi. Stok / muhasebe hareketi ÜRETMEZ;
    # Taslak / Uygulandı / İptal durumundan bağımsızdır.
    muhasebe_islendi: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    muhasebe_islem_tarihi: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    muhasebe_belge_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)
    muhasebe_islem_kullanici: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # İşaretlendiği andaki parasal özet (sonradan iptal/düzeltme olursa değişiklik görünür kalır)
    muhasebe_islenen_giris: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    muhasebe_islenen_cikis: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)

    satirlar: Mapped[list["StokSayimSatiri"]] = relationship(
        "StokSayimSatiri", back_populates="fis", cascade="all, delete-orphan"
    )
    depo = relationship("Depo")

    @property
    def donusturuldu(self) -> bool:
        return bool(self.eski_belge_no)


class StokSayimSatiri(Base):
    __tablename__ = "stok_sayim_satirlari"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    fis_id: Mapped[int] = mapped_column(
        ForeignKey("stok_sayim_fisleri.id"), nullable=False, index=True
    )
    stok_id: Mapped[int] = mapped_column(ForeignKey("stok_kartlari.id"), nullable=False, index=True)
    # Dönüştürülmüş eski belge satırında sistem/sayılan bilinmez → None; taslakta sayılmamış → sayılan None
    sistem_miktar: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    sayilan_miktar: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    fark: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    fark_nedeni: Mapped[str | None] = mapped_column(String(200), nullable=True)
    birim_maliyet: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    maliyet_kaynagi: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # Eski belgeden aktarılan fark (sistem/sayılan geçmişi bilinmiyor)
    eski_fark: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Çakışma notu (sayımdan sonra gerçek hareket oldu)
    cakisma_notu: Mapped[str | None] = mapped_column(String(300), nullable=True)

    fis: Mapped["StokSayimFisi"] = relationship("StokSayimFisi", back_populates="satirlar")
    stok = relationship("StokKarti")


SONUC_FAZLA = "FAZLA"      # 397 → gelir (veya uygun hesap)
SONUC_NOKSAN = "NOKSAN"    # gider / personel / tedarikçi düzeltmesi → 197
SONUC_DURUMLARI = ("Taslak", "Kesinleşmiş", "İptal")


class StokSayimSonuc(Base):
    """Geçici 197/397 hesaplarında bekleyen sayım farkının gerekçeli sonuçlandırılması (kullanıcı onaylı).

    Stok hareketi ÜRETMEZ. Her kayıt bir mahsup fişine (``mahsup_fis_id``) bağlıdır; iptal edilince
    ters kayıtla çözülür.
    """

    __tablename__ = "stok_sayim_sonuclari"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sayim_fis_id: Mapped[int] = mapped_column(ForeignKey("stok_sayim_fisleri.id"), nullable=False, index=True)
    taraf: Mapped[str] = mapped_column(String(10), nullable=False)          # FAZLA | NOKSAN
    tutar: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    neden_turu: Mapped[str] = mapped_column(String(20), nullable=False, default="GELIR_GIDER")
    neden: Mapped[str] = mapped_column(String(300), nullable=False)
    belge_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)
    donem_tarihi: Mapped[date] = mapped_column(Date, nullable=False)
    karsi_hesap_kodu: Mapped[str] = mapped_column(String(30), nullable=False)
    mahsup_fis_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    durum: Mapped[str] = mapped_column(String(20), nullable=False, default="Taslak")
    olusturma: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    kullanici: Mapped[str | None] = mapped_column(String(100), nullable=True)
    iptal_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    iptal_nedeni: Mapped[str | None] = mapped_column(String(300), nullable=True)


class StokSayimDonusum(Base):
    """Eski sayım faturası → yeni sayım fişi eşlemesi ve özgün veri arşivi (aktif fatura DEĞİLDİR)."""

    __tablename__ = "stok_sayim_donusumleri"
    __table_args__ = (UniqueConstraint("kaynak_tur", "kaynak_no", name="uq_sayim_donusum_kaynak"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    kaynak_tur: Mapped[str] = mapped_column(String(20), nullable=False)  # SATIS | ALIS
    kaynak_id: Mapped[int] = mapped_column(Integer, nullable=False)
    kaynak_no: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    kaynak_tarih: Mapped[date | None] = mapped_column(Date, nullable=True)
    kaynak_sistem: Mapped[str | None] = mapped_column(String(40), nullable=True)
    kaynak_kimlik: Mapped[str | None] = mapped_column(String(100), nullable=True)
    cari_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    cari_unvan: Mapped[str | None] = mapped_column(String(200), nullable=True)
    kaynak_toplam: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    stok_yonu: Mapped[str | None] = mapped_column(String(10), nullable=True)  # GIRIS | CIKIS
    satir_sayisi: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fis_id: Mapped[int | None] = mapped_column(ForeignKey("stok_sayim_fisleri.id"), nullable=True, index=True)
    fis_no: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # DONUSTURULDU (fiş var, fatura duruyor) | SILINDI | ISTISNA
    durum: Mapped[str] = mapped_column(String(20), nullable=False, default="DONUSTURULDU")
    istisna_nedeni: Mapped[str | None] = mapped_column(Text, nullable=True)
    arsiv_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    olusturma: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    silinme_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    kullanici: Mapped[str | None] = mapped_column(String(100), nullable=True)
