"""Canlı veriden tamamen ayrı, sentetik mobil test ortamı."""
from __future__ import annotations

import importlib
import json
import os
import pkgutil
import secrets
import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path


def hazirla(ayar_yolu: Path, port: int = 8444):
    ayar_yolu = Path(ayar_yolu).resolve()
    kok = ayar_yolu.parent
    if ayar_yolu.exists():
        raise SystemExit("Ayar dosyası zaten var; mevcut test verisi korunuyor.")
    if kok.exists() and any(kok.iterdir()):
        raise SystemExit("Test ortamı yalnız boş bir klasörde oluşturulabilir.")
    kok.mkdir(parents=True, exist_ok=True)
    veri = kok / "veri"
    veri.mkdir()
    os.environ["MUHASEBE_BAGLANTI_KIPI"] = "yerel_sqlite"
    os.environ["MUHASEBE_DB_DIR"] = str(veri)

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    import database.models as modeller

    for b in pkgutil.iter_modules(modeller.__path__):
        importlib.import_module(f"database.models.{b.name}")
    from database.database import Base
    from database.models.alis_faturasi import AlisFaturasi, AlisFaturasiSatiri
    from database.models.cari import Cari, CariIslem, SatisHareketi
    from database.models.donem import Donem
    from database.models.finans import BankaKarti, FinansHesabi, KrediKartiTanimi
    from database.models.firma import Firma
    from database.models.satis_faturasi import SatisFaturasi, SatisFaturasiSatiri
    from database.models.stok import Depo, StokBirim, StokFiyati, StokKarti, StokLotu, StokResmi
    from database.models.sube import Sube
    from database.system.models import Company, Permission, Role, RolePermission, SystemBase, User, UserCompany
    from database.system.password import hash_parola
    from mobil import islem
    from mobil.__main__ import sertifika_uret
    from mobil.ortak import bugun

    g = bugun()
    D = Decimal
    sistem_yolu = veri / "system.db"
    se = create_engine(f"sqlite:///{sistem_yolu.as_posix()}")
    SystemBase.metadata.create_all(se)
    parola = secrets.token_urlsafe(12)
    kimlik = {}
    with sessionmaker(bind=se, expire_on_commit=False)() as ss:
        yonetici = Role(kod="YONETICI", ad="Yönetici")
        sinirli = Role(kod="SATIS", ad="Satış")
        ss.add_all([yonetici, sinirli])
        ss.flush()
        for kod in ("stok_goruntuleme", "cari_goruntuleme", "satis_goruntuleme"):
            p = Permission(kod=kod, ad=kod, modul="test")
            ss.add(p)
            ss.flush()
            ss.add(RolePermission(role_id=sinirli.id, permission_id=p.id))
        firmalar = []
        for n in (1, 2):
            yol = veri / f"test_firma_{n}.db"
            ad = f"TEST ORTAMI — Firma {n}"
            f = Company(firma_uid=str(uuid.uuid4()), firma_kodu=f"TEST{n}", unvan=ad,
                        aktif=True, db_path=str(yol))
            ss.add(f)
            ss.flush()
            firmalar.append(f)
            eng = create_engine(f"sqlite:///{yol.as_posix()}")
            Base.metadata.create_all(eng)
            with sessionmaker(bind=eng, expire_on_commit=False)() as s:
                firma = Firma(firma_kodu=f"TEST{n}", unvan=ad, aktif=True)
                s.add(firma)
                s.flush()
                sube = Sube(firma_id=firma.id, sube_kodu="MERKEZ", sube_adi="Merkez", merkez=True, aktif=True)
                s.add(sube)
                s.add(Donem(firma_id=firma.id, donem_adi=str(g.year), baslangic_tarihi=date(g.year, 1, 1),
                            bitis_tarihi=date(g.year, 12, 31), aktif=True, kapali=False, varsayilan=True))
                depo = Depo(kod="ANA", ad="ANA DEPO", aktif=True, varsayilan=True)
                depo2 = Depo(kod="D2", ad="DEPO 2", aktif=True)
                s.add_all([depo, depo2])
                s.flush()
                urunler = []
                for i, (kod, uad, barkod, fiyat) in enumerate((
                    ("U001", "Test Menteşe", "0123456789012", "100"),
                    ("U002", "Test Kulp", "01234565", "50"),
                    ("U003", "Test Vida", "000TEST-003", "25"),
                )):
                    st = StokKarti(stok_kodu=kod, stok_adi=uad if n == 1 else f"Firma 2 {uad}",
                                   barkod=barkod, birim="Adet", kdv_orani=D("20"), aktif=True,
                                   is_deleted=False, minimum_stok=D("0"))
                    s.add(st)
                    s.flush()
                    s.add(StokFiyati(stok_id=st.id, fiyat_adi="SATIŞ FİYATI 1", tutar=D(fiyat),
                                     para_birimi="TL", kdv_durumu="HARIC"))
                    s.add(StokBirim(stok_id=st.id, birim_adi="Koli", carpan=D("12"),
                                    satis_1=D(fiyat) * 12, birim_barkod=f"000KOLI-{i+1}"))
                    s.add(StokLotu(stok_id=st.id, depo_id=depo.id, lot_no="TEST-1", giris_tarihi=g,
                                   kalan_miktar=D("120"), birim_maliyet=D(fiyat) / 2))
                    s.add(StokLotu(stok_id=st.id, depo_id=depo2.id, lot_no="TEST-2", giris_tarihi=g,
                                   kalan_miktar=D("24"), birim_maliyet=D(fiyat) / 2))
                    urunler.append(st)
                from PIL import Image, ImageDraw

                resim = veri / f"urun_{n}.png"
                im = Image.new("RGB", (240, 240), "#f4c430")
                ImageDraw.Draw(im).rounded_rectangle((60, 40, 180, 200), radius=20, fill="#102a43")
                im.save(resim)
                s.add(StokResmi(stok_id=urunler[0].id, dosya_yolu=str(resim), sira=0))

                ted = Cari(cari_kodu="T001", unvan="TEST TEDARİKÇİ", cari_turu="Tedarikçi", aktif=True)
                s.add(ted)
                cariler = []
                for i, ad_c in enumerate(("Seçimli", "FIFO", "Avans", "POS", "Eşzamanlı", "Tekrar"), 1):
                    c = Cari(cari_kodu=f"M00{i}", unvan=f"TEST MÜŞTERİ {ad_c}", cari_turu="Müşteri",
                             aktif=True, adres="Test Mahallesi, Test Sokak No: 1")
                    s.add(c)
                    cariler.append(c)
                from hizli_satis_musteri import PERAKENDE_MUSTERI_KOD, PERAKENDE_MUSTERI_UNVAN

                perakende = Cari(cari_kodu=PERAKENDE_MUSTERI_KOD, unvan=PERAKENDE_MUSTERI_UNVAN,
                                 cari_turu="Müşteri", aktif=True)
                s.add(perakende)
                s.flush()
                faturalar = []
                for i, c in enumerate(cariler + [perakende], 1):
                    for j, tutar in enumerate(("1000", "2000"), 1):
                        no = f"TEST-SF-{i}-{j}"
                        gun = g - timedelta(days=3 - j)
                        toplam = D(tutar)
                        matrah = (toplam / D("1.2")).quantize(D("0.01"))
                        fat = SatisFaturasi(
                            fatura_no=no, fatura_tarihi=gun, vade_tarihi=gun, cari_id=c.id,
                            sube_id=sube.id, depo="ANA DEPO", durum="ONAYLANDI", onaylandi=True,
                            para_birimi="TRY", kur=D("1"), tl_matrah=matrah, tl_kdv=toplam - matrah,
                            tl_genel_toplam=toplam, tl_brut_toplam=toplam,
                        )
                        s.add(fat)
                        s.flush()
                        s.add(SatisFaturasiSatiri(
                            fatura_id=fat.id, urun_kodu="U001", urun_adi="Test Menteşe", miktar=D("1"),
                            birim="Adet", birim_fiyat=toplam, kdv_orani=D("20"), fiyat_kdv_dahil=True,
                        ))
                        s.add(CariIslem(cari_id=c.id, tarih=gun, islem_turu="Satış Faturası",
                                        belge_no=no, borc=toplam, alacak=D("0")))
                        s.add(SatisHareketi(cari_id=c.id, satis_tarihi=gun, belge_no=no,
                                            satis_tutari=toplam, kalan_acik_tutar=toplam))
                        faturalar.append(fat.id)
                alis = AlisFaturasi(
                    fatura_no="TEST-AF-1", tedarikci_fatura_no="TED-0001", fatura_tarihi=g,
                    vade_tarihi=g + timedelta(days=7), cari_id=ted.id, sube_id=sube.id,
                    depo="ANA DEPO", durum="ONAYLANDI", onaylandi=True, para_birimi="TRY", kur=D("1"),
                    tl_matrah=D("500"), tl_kdv=D("100"), tl_genel_toplam=D("600"),
                    tl_brut_toplam=D("600"), odeme_tutari=D("0"),
                )
                s.add(alis)
                s.flush()
                s.add(AlisFaturasiSatiri(fatura_id=alis.id, urun_kodu="U001", urun_adi="Test Menteşe",
                                         miktar=D("10"), birim="Adet", birim_fiyat=D("50"), kdv_orani=D("20")))
                s.add(CariIslem(cari_id=ted.id, tarih=g, islem_turu="Alış Faturası",
                                belge_no=alis.fatura_no, borc=D("0"), alacak=D("600")))
                kasa = FinansHesabi(hesap_adi="TEST KASA", hesap_turu="KASA", acilis_bakiyesi=D("5000"))
                banka = BankaKarti(banka_adi="TEST BANK", kk_komisyon_orani=D("2"), pos_valor_gun=1)
                s.add_all([kasa, banka])
                s.flush()
                hesaplar = {"nakit": kasa}
                for tur, alt, ht in (("havale", "MEVDUAT", "BANKA"), ("pos", "POS", "BANKA"),
                                     ("kart", "KREDI_KARTI", "KREDİ KARTI")):
                    h = FinansHesabi(hesap_adi=f"TEST BANK — {alt}", hesap_turu=ht,
                                     banka_karti_id=banka.id, alt_hesap_turu=alt, acilis_bakiyesi=D("0"))
                    s.add(h)
                    hesaplar[tur] = h
                s.add(KrediKartiTanimi(banka_karti_id=banka.id, kart_adi="TEST ŞİRKET KARTI",
                                       kart_limiti=D("20000"), aktif=True))
                s.commit()
                if n == 1:
                    kimlik = {
                        "firma": f.id, "depo": depo.id, "depo2": depo2.id,
                        "urunler": [x.id for x in urunler], "cariler": [x.id for x in cariler],
                        "perakende": perakende.id, "tedarikci": ted.id, "faturalar": faturalar,
                        "alis": alis.id, "hesaplar": {k: v.id for k, v in hesaplar.items()},
                    }
                else:
                    kimlik["firma2"] = f.id
            islem.gecis(eng)
            eng.dispose()

        ph = hash_parola(parola)
        for i, (ad, rol, fi) in enumerate((
            ("test", yonetici, 0), ("sinirli", sinirli, 0), ("firma2", sinirli, 1)
        ), 1):
            u = User(kullanici_kodu=f"T{i}", ad_soyad=f"Test {ad}", kullanici_adi=ad,
                     parola_hash=ph, role_id=rol.id, aktif=True, sifre_degistirmeli=False)
            ss.add(u)
            ss.flush()
            ss.add(UserCompany(user_id=u.id, company_id=firmalar[fi].id))
            kimlik[f"kullanici_{ad}"] = u.id
        ss.commit()
    se.dispose()

    sertifika_uret(kok / "tls", ["localhost", "127.0.0.1"])
    (kok / "TEST_ORTAMI").write_text("Yalnız sentetik test verisi", encoding="utf-8")
    ayar = {
        "etkin": True, "ortam": "test", "ortam_kimligi": "test-" + uuid.uuid4().hex,
        "durum_klasoru": str(kok), "sistem_db": str(sistem_yolu), "yazma": True,
        "host": "127.0.0.1", "port": port, "genel_adres": f"https://localhost:{port}",
        "sertifika": str(kok / "tls" / "sunucu.pem"), "ozel_anahtar": str(kok / "tls" / "sunucu.key"),
        "resim_klasorleri": [str(veri)],
    }
    ayar_yolu.write_text(json.dumps(ayar, ensure_ascii=False, indent=2), encoding="utf-8")
    (kok / "test_verileri.json").write_text(json.dumps(kimlik, indent=2), encoding="utf-8")
    (kok / "test_giris.json").write_text(json.dumps({"parola": parola}), encoding="utf-8")
    print("Ayrı test ortamı oluşturuldu:", ayar_yolu)
