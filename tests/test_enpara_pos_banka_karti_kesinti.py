"""Enpara banka kartı kesintisi: aynı fiş ikinci kez yazılmaz, brüt karışmaz."""

from decimal import Decimal

from tools.dnm_d2.d2_enpara_pos_banka_karti_kesinti import (
    DUZELTMELER,
    banka_karti_net,
    karar,
)


def _kayit(hedef, **degis):
    kayit = {
        "pos_id": hedef["pos_id"],
        "brut": hedef["brut"],
        "komisyon": hedef["eski_komisyon"],
        "bsmv": Decimal("0"),
        "net": hedef["eski_net"],
        "gercek": hedef["eski_net"],
        "kart_tipi": "KREDI_KARTI",
        "durum": "AKTARILDI",
        "pva": hedef["pva"],
        "pva_adet": 1,
    }
    kayit.update(degis)
    return kayit


def test_banka_orani_ekstre_netine_esit():
    for hedef in DUZELTMELER:
        hesap = banka_karti_net(hedef["brut"], bsmv=hedef["bsmv"])
        assert hesap["komisyon"] == hedef["komisyon"]
        assert hesap["net"] == hedef["net"]
        assert hedef["brut"] - hedef["komisyon"] - hedef["bsmv"] == hedef["net"]


def test_eski_kesinti_uygulanir_ikinci_kez_atlanir():
    hedef = DUZELTMELER[0]
    assert karar(_kayit(hedef), hedef) == "uygula"
    assert karar(
        _kayit(
            hedef,
            kart_tipi="BANKA_KARTI",
            komisyon=hedef["komisyon"],
            bsmv=hedef["bsmv"],
            net=hedef["net"],
            gercek=hedef["net"],
        ),
        hedef,
    ) == "atla"


def test_yeni_banka_karti_kredi_oranini_almaz():
    """Sözleşmede iki oran varsa banka kartı %1,04, kredi kartı %3,19 kalır."""
    from decimal import Decimal
    from types import SimpleNamespace

    from database.finans_service import FinansService
    from database.hizli_satis_service import HizliSatisService

    kart = SimpleNamespace(
        banka_karti_komisyon_orani=Decimal("1.0400"),
        kk_komisyon_orani=Decimal("3.1900"),
        pos_taksit_komisyonlari=[
            SimpleNamespace(taksit_sayisi=1, komisyon_orani=Decimal("3.1900"))
        ],
    )
    assert FinansService._pos_komisyon_orani(kart, "BANKA_KARTI", 1) == Decimal("1.0400")
    assert FinansService._pos_komisyon_orani(kart, "KREDI_KARTI", 1) == Decimal("3.1900")
    satirlar, _toplam = HizliSatisService._tahsilatlari_normalize(
        [{
            "odeme_sekli": "KREDİ KARTIYLA TAHSİLAT",
            "hesap": "POS",
            "tutar": "100",
            "kart_tipi": "BANKA_KARTI",
            "taksit_sayisi": 6,
        }],
        genel_toplam=Decimal("100"),
        tarih=__import__("datetime").date(2026, 12, 3),
    )
    assert satirlar[0]["kart_tipi"] == "BANKA_KARTI"
    assert satirlar[0]["taksit_sayisi"] == 1


def test_farkli_brut_veya_ortak_pva_reddedilir():
    hedef = DUZELTMELER[1]
    assert karar(_kayit(hedef, brut=Decimal("2000.01")), hedef) == "reddet"
    assert karar(_kayit(hedef, pva_adet=2), hedef) == "reddet"
    assert karar(_kayit(hedef, gercek=Decimal("1.00")), hedef) == "reddet"
