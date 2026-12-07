"""Cari kapatma bakımı kabul örnekleri. Canlı veri yazılmaz."""

from datetime import date
from decimal import Decimal

from database.cari_kapatma_bakim import (
    Belge,
    Odeme,
    Pay,
    ertesi,
    planla,
    secim_uygula,
    valor_t_artisi,
)
from database.cari_ortalama_valor_service import valor_gun_tavan

D = Decimal
T = date(2026, 1, 31)


def _b(kimlik, gun, tutar, cari=1, para="TRY", yon="BORC"):
    return Belge(kimlik, cari, para, yon, date(2026, 1, gun), D(tutar), f"F{kimlik}")


def _o(kimlik, gun, tutar, hedef=None, kural="SERBEST", cari=1, para="TRY", yon="BORC", temsil=None):
    return Odeme(kimlik, cari, para, yon, date(2026, 1, gun), D(tutar), f"P{kimlik}", hedef, kural, temsil=temsil)


def _acik(plan, cari=1):
    return plan.acik[f"{cari}|TRY|BORC"]


def _kap(plan, cari=1):
    return plan.kapanan[f"{cari}|TRY|BORC"]


def test_a_evrak_onceligi_fifo_tasimaz():
    belgeler = [_b(1, 1, 1000), _b(2, 10, 1000)]
    odemeler = [_o(9, 20, 1000, hedef=2, kural="EVRAK")]
    plan = planla(belgeler, odemeler, [], T)
    assert Pay(9, 2, D("1000.00"), "EVRAK") in plan.paylar
    assert all(p.belge != 1 for p in plan.paylar)
    assert _acik(plan).gun == 30
    assert _kap(plan).gun == 10


def test_b_serbest_fifo():
    belgeler = [_b(1, 1, 1000), _b(2, 10, 2000)]
    plan = planla(belgeler, [_o(9, 20, 1500)], [], T)
    pay = {(p.belge, p.tutar) for p in plan.paylar}
    assert pay == {(1, D("1000.00")), (2, D("500.00"))}
    assert _acik(plan).gun == 21
    assert _kap(plan).ham == D(16)
    assert _kap(plan).gun == 16


def test_c_kismi_karismasin():
    plan = planla([_b(1, 1, 10000)], [_o(9, 11, 4000, hedef=1, kural="EVRAK")], [], T)
    assert _kap(plan).gun == 10
    assert _acik(plan).gun == 30
    assert _acik(plan).tutar == D("6000.00")
    assert _kap(plan).tutar == D("4000.00")


def test_d_tutar_agirligi_ve_tavan():
    parca = (D(1000) * 10 + D(9000) * 30) / D(10000)
    assert parca == D(28)
    assert valor_gun_tavan(parca) == 28
    assert valor_gun_tavan(D("33.001")) == 34
    assert valor_gun_tavan(D(33)) == 33


def test_e_avans_ve_negatif_kapanan():
    belge = Belge(1, 1, "TRY", "BORC", date(2026, 1, 11), D(1000), "F1")
    odeme = _o(9, 1, 1000, hedef=1, kural="EVRAK")
    once = planla([belge], [odeme], [], date(2026, 1, 5))
    assert all(p.belge != 1 for p in once.paylar)
    assert any(f.neden == "AVANS" for f in once.farklar)
    sonra = planla([belge], [odeme], [], date(2026, 1, 11))
    assert _kap(sonra).ham == D(-10)
    assert _kap(sonra).gun == -10


def test_f_iki_gercek_odeme_ve_mukerrer_temsil_ve_hag():
    iki = planla([_b(1, 1, 1000)], [_o(1, 5, 500), _o(2, 5, 500)], [], T)
    assert sum(p.tutar for p in iki.paylar) == D("1000.00")
    tek = planla([_b(1, 1, 1000)], [_o(1, 5, 1000), _o(2, 5, 1000, temsil=1)], [], T)
    assert sum(p.tutar for p in tek.paylar) == D("1000.00")
    hag = planla(
        [Belge(7, 246, "TRY", "BORC", date(2026, 12, 1), D(40000), "HAG000012")],
        [
            Odeme(1, 246, "TRY", "BORC", date(2026, 12, 5), D(10000), "FZO-HAG000012", 7, "EVRAK"),
            Odeme(2, 246, "TRY", "BORC", date(2026, 12, 5), D(10000), "FZO-HAG000012-2", 7, "EVRAK"),
        ],
        [],
        date(2026, 12, 5),
    )
    assert sum(p.tutar for p in hag.paylar) == D("20000.00")
    assert hag.acik["246|TRY|BORC"].tutar == D("20000.00")
    assert len(hag.paylar) == 2


def test_g_capraz_atomik_ve_korunan_kalir():
    belgeler = [_b(1, 1, 100), _b(2, 2, 100)]
    odemeler = [
        _o(1, 10, 100, hedef=1, kural="EVRAK"),
        _o(2, 10, 100, hedef=2, kural="EVRAK"),
    ]
    yanlis = [Pay(1, 2, D("100.00"), "EVRAK"), Pay(2, 1, D("100.00"), "EVRAK")]
    plan = planla(belgeler, odemeler, yanlis, T)
    assert len(gruplar_duz(plan)) == 1
    sonuc = secim_uygula(plan, gruplar_duz(plan), plan.parmak_izi, yanlis)
    assert {(p.odeme, p.belge) for p in sonuc["paylar"]} == {(1, 1), (2, 2)}
    yarim = secim_uygula(plan, ["yok"], plan.parmak_izi, yanlis)
    assert yarim["uygulandi"] == []
    assert yarim["paylar"] == yanlis


def gruplar_duz(plan):
    return sorted({f.grup for f in plan.farklar if f.duzeltilebilir})


def test_h_para_yon_pasif_sifir_ve_eksik_tarih():
    belgeler = [
        _b(1, 1, "0.01", cari=3),
        Belge(2, 4, "USD", "BORC", date(2026, 1, 1), D(10), "U"),
        Belge(3, 4, "TRY", "ALACAK", date(2026, 1, 1), D(10), "A"),
        Belge(5, 8, "TRY", "BORC", date(2026, 1, 1), D(50), "P", pasif_cari=True),
        Belge(6, 9, "TRY", "BORC", None, D(20), "E"),
    ]
    odemeler = [
        _o(1, 1, "0.01", hedef=1, kural="EVRAK", cari=3),
        _o(2, 1, 10, hedef=2, kural="EVRAK", cari=4, para="USD"),
        Odeme(3, 4, "TRY", "ALACAK", date(2026, 1, 1), D(10), "PA", 3, "EVRAK"),
        _o(4, 1, 50, hedef=5, kural="EVRAK", cari=8),
        Odeme(5, 9, "TRY", "BORC", None, D(20), "PE", 6, "EVRAK"),
    ]
    plan = planla(belgeler, odemeler, [], T)
    assert _kap(plan, 3).gun == 0
    assert "4|USD|BORC" in plan.kapanan
    assert "4|TRY|ALACAK" in plan.kapanan
    assert any(f.neden == "KAYNAK_EKSIK" and f.cari_id == 9 for f in plan.farklar)
    assert _kap(plan, 8).gun == 0


def test_i_gelecek_devir_ve_donem_oncesi():
    belge = _b(1, 1, 1000)
    gelecek = Odeme(9, 1, "TRY", "BORC", date(2026, 2, 1), D(1000), "G", 1, "EVRAK")
    plan = planla([belge], [gelecek], [], T)
    assert plan.paylar == []
    assert _acik(plan).tutar == D("1000.00")
    devir = Odeme(8, 1, "TRY", "BORC", None, D(1000), "DEV", 1, "DEVIR")
    devir_plan = planla([belge], [devir], [], T)
    assert devir_plan.kapanan["1|TRY|BORC"].sebep == "TARIH_EKSIK"
    assert devir_plan.kapanan["1|TRY|BORC"].gun is None


def test_j_ikinci_calisma_ve_t_artisi_ve_geri_alma():
    belgeler = [_b(1, 1, 1000), _b(2, 10, 1000)]
    odeme = [_o(9, 20, 1000)]
    ilk = planla(belgeler, odeme, [], T)
    ikinci = planla(belgeler, odeme, ilk.paylar, T)
    assert not any(f.duzeltilebilir for f in ikinci.farklar)
    artis = valor_t_artisi(ilk, ertesi(T))
    anahtar = "1|TRY|BORC"
    assert artis[anahtar][0].ham == ilk.acik[anahtar].ham + 1
    assert artis[anahtar][1].ham == ilk.kapanan[anahtar].ham
    uygulanan = secim_uygula(ilk, ["1|TRY|BORC"], ilk.parmak_izi, [])
    assert uygulanan["uygulandi"] == ["1|TRY|BORC"]
    eski = secim_uygula(ilk, ["1|TRY|BORC"], "baska", [])
    assert eski["catisma"] == ["1|TRY|BORC"]
    assert eski["paylar"] == []


def test_kismi_serbest_artan_fifo_ve_kisitli_artan_kalir():
    belgeler = [_b(1, 1, 6000), _b(2, 10, 3000)]
    serbest = Odeme(9, 1, "TRY", "BORC", date(2026, 1, 20), D(10000), "P9", 1, "EVRAK", artan_serbest=True)
    plan = planla(belgeler, [serbest], [], T)
    pay = {(p.belge, p.tutar) for p in plan.paylar}
    assert pay == {(1, D("6000.00")), (2, D("3000.00"))}
    assert any(f.neden == "AVANS" and f.tutar == D("1000.00") for f in plan.farklar)
    kisitli = planla(
        belgeler,
        [Odeme(9, 1, "TRY", "BORC", date(2026, 1, 20), D(10000), "P9", 1, "EVRAK")],
        [],
        T,
    )
    assert {(p.belge, p.tutar) for p in kisitli.paylar} == {(1, D("6000.00"))}
    assert any(f.neden == "KISITLI_ARTAN" and f.tutar == D("4000.00") for f in kisitli.farklar)
    assert all(p.belge != 2 for p in kisitli.paylar)


def test_kullanilabilir_tutar_ikinci_kez_kullanilmaz():
    belgeler = [_b(1, 1, 6000)]
    odeme = Odeme(
        9, 1, "TRY", "BORC", date(2026, 1, 20), D(10000), "P9", 1, "EVRAK",
        kullanilmis=D(6000),
    )
    plan = planla(belgeler, [odeme], [], T)
    assert {(p.belge, p.tutar) for p in plan.paylar} == {(1, D("4000.00"))}
    assert _acik(plan).tutar == D("2000.00")


def test_k_toplamlar_degismez():
    belgeler = [_b(1, 1, 1000), _b(2, 10, 2000)]
    odeme = [_o(9, 20, 1500)]
    plan = planla(belgeler, odeme, [], T)
    assert sum(b.tutar for b in belgeler) == D(3000)
    assert sum(o.tutar for o in odeme) == D(1500)
    assert sum(p.tutar for p in plan.paylar) + _acik(plan).tutar == D(3000)
