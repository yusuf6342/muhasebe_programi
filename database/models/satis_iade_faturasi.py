from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.database import Base


class SatisIadeFaturasi(Base):
    __tablename__ = "satis_iade_faturalari"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    iade_no: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    iade_tarihi: Mapped[date] = mapped_column(Date, nullable=False)
    # Belge işlem saati (HH:MM veya HH:MM:SS); düzenlemede kaynak verilmezse korunur
    islem_saati: Mapped[str | None] = mapped_column(String(8), nullable=True)
    cari_id: Mapped[int] = mapped_column(ForeignKey("cari_kartlar.id"), nullable=False, index=True)
    sube_id: Mapped[int | None] = mapped_column(ForeignKey("subeler.id"), nullable=True, index=True)
    kaynak_fatura_id: Mapped[int | None] = mapped_column(ForeignKey("satis_faturalari.id"), nullable=True, index=True)
    durum: Mapped[str] = mapped_column(String(20), nullable=False, default="AÇIK")
    depo: Mapped[str] = mapped_column(String(100), nullable=False, default="ANA DEPO")
    iade_odeme_tutari: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    iade_odeme_sekli: Mapped[str | None] = mapped_column(String(50), nullable=True)
    iade_odeme_hesabi: Mapped[str | None] = mapped_column(String(100), nullable=True)
    aciklama: Mapped[str | None] = mapped_column(Text, nullable=True)
    para_birimi: Mapped[str] = mapped_column(String(3), nullable=False, default="TRY")
    kur: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=1)
    kur_tarihi: Mapped[date | None] = mapped_column(Date, nullable=True)
    kur_turu: Mapped[str] = mapped_column(String(30), nullable=False, default="forex_selling")
    kur_kaynagi: Mapped[str] = mapped_column(String(20), nullable=False, default="TCMB")
    kur_sabitlendi: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    borc_esasi: Mapped[str] = mapped_column(String(20), nullable=False, default="TL_SABIT")
    doviz_ara_toplam: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    # Satış faturası ile aynı: satırlardan hesaplanan kalıcı TL toplamları (KDV 0 olsa da matrah yazılır)
    tl_matrah: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    tl_kdv: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    tl_genel_toplam: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    adres_no: Mapped[int | None] = mapped_column(nullable=True)
    adres_tipi: Mapped[str | None] = mapped_column(String(40), nullable=True)
    adres_metni: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # İade edilen ek fon bedeli ve KDV'si (kaynak faturanın kayıtlı oranıyla); cari alacağa dahil
    fon_ek_bedel_tutari: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    fon_ek_bedel_kdv: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=0)
    olusturma_tarihi: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    cari = relationship("Cari")
    kaynak_fatura = relationship("SatisFaturasi")
    satirlar: Mapped[list["SatisIadeFaturasiSatiri"]] = relationship(
        "SatisIadeFaturasiSatiri", back_populates="iade", cascade="all, delete-orphan"
    )


class SatisIadeFaturasiSatiri(Base):
    __tablename__ = "satis_iade_faturasi_satirlari"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    iade_id: Mapped[int] = mapped_column(ForeignKey("satis_iade_faturalari.id"), nullable=False, index=True)
    kaynak_fatura_satiri_id: Mapped[int | None] = mapped_column(
        ForeignKey("satis_faturasi_satirlari.id"), nullable=True, index=True
    )
    urun_kodu: Mapped[str] = mapped_column(String(50), nullable=False)
    urun_adi: Mapped[str] = mapped_column(String(200), nullable=False)
    miktar: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    birim: Mapped[str] = mapped_column(String(20), nullable=False)
    birim_fiyat: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    iskonto_orani: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False, default=0)
    kdv_orani: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False, default=20)
    fiyat_kdv_dahil: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    onceki_alis_fiyati: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    onceki_fatura_no: Mapped[str | None] = mapped_column(String(30), nullable=True)
    fifo_birim_maliyeti: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    # Belge birimi → temel birim katsayısı (kayıt anında; kart sonradan değişse de eski belge değişmez)
    birim_carpani: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    lot_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    birim_fiyat_doviz: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=0)
    # Kayıtlı satış bulunamadan devam kararı (satır kaynaksız olduğu açıkça işaretlenir)
    kaynak_yok_onay: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    kaynak_yok_gerekce: Mapped[str | None] = mapped_column(String(300), nullable=True)
    kaynak_yok_kullanici: Mapped[str | None] = mapped_column(String(120), nullable=True)
    kaynak_yok_tarih: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    iade: Mapped["SatisIadeFaturasi"] = relationship("SatisIadeFaturasi", back_populates="satirlar")

class SatisIadeOdemesi(Base):
    """Müşteriye para iadesi ↔ kaynak satış, kaynak ödeme ve iade belgesi bağı.

    Her satır tek yöntem / tek hesaptır; kendi belge numarasıyla (iade no + «-O1») bir kasa/banka/POS
    hareketi ve bir cari borç yazar. Kimlikler bilinçli olarak FK değildir: kaynak kayıt sonradan
    yeniden yazılsa da iz kalır. ``kaynak_satir_idleri`` satış satırı kimlikleridir (iade düzenlenince
    iade satırları yeniden yazılır, satış satırı kimliği değişmez).
    """

    __tablename__ = "satis_iade_odemeleri"
    __table_args__ = (UniqueConstraint("islem_kimligi", "sira", name="uq_satis_iade_odeme_islem"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    islem_kimligi: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    sira: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    iade_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    iade_no: Mapped[str] = mapped_column(String(30), nullable=False)
    belge_no: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    kaynak_fatura_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    kaynak_satir_idleri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    kaynak_odeme_anahtari: Mapped[str | None] = mapped_column(String(80), nullable=True)
    kaynak_kanal_anahtari: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    kaynak_referans: Mapped[str | None] = mapped_column(String(200), nullable=True)
    kaynak_yontem: Mapped[str | None] = mapped_column(String(20), nullable=True)
    kaynak_hesap_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    yontem: Mapped[str] = mapped_column(String(20), nullable=False)  # NAKIT | KART | HAVALE
    hesap_id: Mapped[int] = mapped_column(Integer, nullable=False)
    hesap_adi: Mapped[str] = mapped_column(String(100), nullable=False)
    tutar: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    tarih: Mapped[date] = mapped_column(Date, nullable=False)
    aciklama: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Program kaydı bankadaki gerçek işlem değildir: kart/havalede TEYİT BEKLİYOR
    banka_durumu: Mapped[str | None] = mapped_column(String(30), nullable=True)
    iptal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    iptal_zamani: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    iptal_nedeni: Mapped[str | None] = mapped_column(String(300), nullable=True)
    kullanici_adi: Mapped[str | None] = mapped_column(String(120), nullable=True)
    olusturma: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
