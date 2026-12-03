# -*- coding: utf-8 -*-
"""Banka ekstre borcu ile PC harcama farkının ödeme yükünden ayrılması."""
from decimal import Decimal

from database.kredi_karti_ekstre_service import (
    KrediKartiEkstreService,
    _kapama_belgesi_mi,
)


def _k(**kwargs):
    return KrediKartiEkstreService.banka_ekstre_kapama(**kwargs)


def test_referans_yoksa_kalan_pc_eksi_odeme():
    a = _k(pc_harcama=Decimal("100"), kesime_bagli_odeme=Decimal("40"))
    assert a["odeme_yuku"] == Decimal("60.00")
    assert a["banka_kapandi"] is False
    assert a["eslesme_bekleyen"] == Decimal("0.00")


def test_banka_odemesi_pcden_buyukse_yuk_sifir_bekleyen_ayri():
    a = _k(
        pc_harcama=Decimal("73516.97"),
        kesime_bagli_odeme=Decimal("89065.90"),
        banka_referans=Decimal("89065.90"),
        belge_odeme_toplam=Decimal("89065.90"),
    )
    assert a["odeme_yuku"] == Decimal("0.00")
    assert a["banka_kapandi"] is True
    assert a["eslesen"] == Decimal("73516.97")
    assert a["eslesme_bekleyen"] == Decimal("15548.93")


def test_kapama_belgesi_baska_dilimde_de_ekstre_kapali():
    a = _k(
        pc_harcama=Decimal("118693.08"),
        kesime_bagli_odeme=Decimal("107712.75"),
        banka_referans=Decimal("118692.44"),
        belge_odeme_toplam=Decimal("118692.44"),
    )
    assert a["odeme_yuku"] == Decimal("0.00")
    assert a["banka_kapandi"] is True
    assert a["eslesme_bekleyen"] == Decimal("0.00")
    assert a["pc_fark"] == Decimal("10980.33")


def test_dilim_belgesi_kok_ile_eslesir():
    assert _kapama_belgesi_mi("KKE-EVO-20866-S11", "KKE-EVO-20866")
    assert _kapama_belgesi_mi("KKE-2026-0009", "KKE-2026-0009")
    assert not _kapama_belgesi_mi("KKE-EVO-20867", "KKE-EVO-20866")
    assert not _kapama_belgesi_mi("EVB-BN-208660", "EVB-BN-20866")


def test_referans_karsilanmazsa_yuk_banka_kalanidir():
    a = _k(
        pc_harcama=Decimal("100"),
        kesime_bagli_odeme=Decimal("20"),
        banka_referans=Decimal("80"),
        belge_odeme_toplam=Decimal("20"),
    )
    assert a["odeme_yuku"] == Decimal("60.00")
    assert a["banka_kapandi"] is False
