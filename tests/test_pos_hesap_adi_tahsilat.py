"""pos_hesap_adi: nakit/havale banka_pos_birlestir'e bağımlı olmamalı; yönlendirme çalışmalı."""
from __future__ import annotations

import importlib
import pkgutil
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database.database import (  # noqa: E402
    Base,
    _aktif_engine_bagla,
    company_db,
    finans_hesap_schemasini_guncelle,
    get_session,
)
from database.finans_service import FinansService  # noqa: E402
from database.models.cari import Cari  # noqa: E402
from database.models.donem import Donem  # noqa: E402
from database.models.finans import FinansHareketi, FinansHesabi  # noqa: E402
from database.models.firma import Firma  # noqa: E402
from database.models.sube import Sube  # noqa: E402
from database.pos_hesap_adi import POS_HESAP_ADI_YONLENDIR, pos_hesap_adi_coz  # noqa: E402
from database.session_manager import oturum  # noqa: E402


def _pragma(dbapi_connection, _record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


class PosHesapAdiTahsilatTest(unittest.TestCase):
    def test_yonlendir_ve_bilinmeyen(self):
        eski = next(iter(POS_HESAP_ADI_YONLENDIR))
        self.assertEqual(pos_hesap_adi_coz(eski), POS_HESAP_ADI_YONLENDIR[eski])
        self.assertEqual(pos_hesap_adi_coz("ANA KASA"), "ANA KASA")
        self.assertEqual(pos_hesap_adi_coz(None), "")

    def test_fatura_tahsilati_pos_hesap_adi_kullanir(self):
        """Kaynak: fatura_tahsilati banka_pos_birlestir değil pos_hesap_adi import eder."""
        import inspect

        src = inspect.getsource(FinansService.fatura_tahsilati)
        self.assertIn("from database.pos_hesap_adi import pos_hesap_adi_coz", src)
        self.assertNotIn("from database.banka_pos_birlestir import", src)

    def test_nakit_tahsilat_yazilir(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "nakit.db"
        eng = create_engine(
            f"sqlite:///{db_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        event.listen(eng, "connect", _pragma)
        import database.models as modeller

        for bilgi in pkgutil.iter_modules(modeller.__path__):
            importlib.import_module(f"database.models.{bilgi.name}")
        Base.metadata.create_all(eng)
        finans_hesap_schemasini_guncelle(eng)
        Session = sessionmaker(
            bind=eng, autoflush=False, autocommit=False, expire_on_commit=False
        )
        with Session() as s:
            firma = Firma(firma_kodu="NT", unvan="Nakit Test", aktif=True)
            s.add(firma)
            s.flush()
            s.add(
                Sube(
                    firma_id=firma.id,
                    sube_kodu="MERKEZ",
                    sube_adi="Merkez",
                    merkez=True,
                    aktif=True,
                )
            )
            s.add(
                Donem(
                    firma_id=firma.id,
                    donem_adi="2026",
                    baslangic_tarihi=date(2000, 1, 1),
                    bitis_tarihi=date(2099, 12, 31),
                    aktif=True,
                    kapali=False,
                    varsayilan=True,
                )
            )
            s.add(Cari(cari_kodu="M1", unvan="Müşteri", cari_turu="Müşteri"))
            s.add(FinansHesabi(hesap_adi="ANA KASA", hesap_turu="KASA", aktif=True))
            s.commit()

        _aktif_engine_bagla(eng)
        company_db.Session = Session
        oturum.firma_id = 1
        oturum.sube_id = 1
        oturum.donem_id = 1
        self.addCleanup(eng.dispose)

        with get_session() as s:
            FinansService.fatura_tahsilati(
                s,
                "HS-NAKIT-1",
                date.today(),
                Decimal("50.00"),
                "NAKİT",
                "ANA KASA",
                cari_id=1,
            )
            s.commit()

        with get_session() as s:
            har = list(
                s.scalars(
                    select(FinansHareketi).where(FinansHareketi.belge_no == "HS-NAKIT-1")
                ).all()
            )
            self.assertEqual(len(har), 1)
            self.assertEqual(Decimal(str(har[0].tutar)), Decimal("50.00"))

class FaturaListeUygunTest(unittest.TestCase):
    def test_filtreli_satirlar_uygun_unbound_yok(self):
        """Tarih içinde kalan satırda 'uygun' atanmadan okunmamalı."""
        import types
        from datetime import date as d
        from decimal import Decimal as D

        from app import MuhasebeApp

        class _Entry:
            def __init__(self, v=""):
                self._v = v

            def get(self):
                return self._v

        app = types.SimpleNamespace()
        app._fatura_liste_kolonlar = (
            "no",
            "tarih",
            "saat",
            "vade",
            "cari",
            "bakiye",
            "siparis",
            "irsaliye",
            "depo",
            "toplam",
            "tahsilat",
            "kalan",
            "odeme",
            "personel",
            "islem",
            "onaylayan",
            "evrak",
            "onay",
        )
        app._fatura_liste_filtre = {}
        app.fatura_tarih_bas = _Entry("01.01.2020")
        app.fatura_tarih_bit = _Entry("31.12.2099")
        app.fatura_vade_bas = _Entry("")
        app.fatura_vade_bit = _Entry("")
        app.fatura_tutar_min = None
        app.fatura_tutar_max = None
        app._fatura_cari_ara_metin = lambda: ""
        bugun = d.today()
        app._fatura_liste_ham = [
            {
                "id": 1,
                "cari_unvan": "A",
                "cari_kodu": "M1",
                "values": ("F1",) + ("",) * 17,
                "sort": (
                    "f1",
                    bugun,
                    "",
                    bugun,
                    "a",
                    D("0"),
                    "",
                    "",
                    "",
                    D("100"),
                    D("0"),
                    D("100"),
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ),
            }
        ]
        app._fatura_liste_siralama = None
        for ad in (
            "_fatura_filtreli_satirlar",
            "_fatura_entry_tarih",
            "_fatura_cari_ara_metin",
        ):
            if ad == "_fatura_cari_ara_metin":
                continue
            setattr(app, ad, types.MethodType(getattr(MuhasebeApp, ad), app))

        sonuc = MuhasebeApp._fatura_filtreli_satirlar(app)
        self.assertEqual(len(sonuc), 1)

        # Aralık dışı → 0
        app.fatura_tarih_bas = _Entry("01.01.2090")
        app.fatura_tarih_bit = _Entry("31.12.2099")
        sonuc2 = MuhasebeApp._fatura_filtreli_satirlar(app)
        self.assertEqual(len(sonuc2), 0)

        # Filtre yok → tüm satırlar (uygun hiç tanımlanmasa bile)
        app.fatura_tarih_bas = _Entry("")
        app.fatura_tarih_bit = _Entry("")
        sonuc3 = MuhasebeApp._fatura_filtreli_satirlar(app)
        self.assertEqual(len(sonuc3), 1)


if __name__ == "__main__":
    unittest.main()
