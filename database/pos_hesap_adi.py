"""Eski POS hesap adı → güncel ad yönlendirmesi.

Hızlı Satış / fatura tahsilatı nakit-havale-POS ortak yolu bu çözümü kullanır.
Ağır birleştirme/migration modülünden ayrı tutulur; EXE gizli import kaçırmasın.
"""

from __future__ import annotations

# Eski POS adı → yeni (Hızlı Satış / tahsilat metin yönlendirme)
POS_HESAP_ADI_YONLENDIR = {
    "Yapı Kredi Beylikdüzü POS": "003 YAPI KREDİ BEYLİKDÜZÜ POS HESABI — POS Hesabı",
    "01 ENPARA MEHMET CAN — POS Hesabı": "002  ENPARA ŞİRKET POS BAĞLI — POS Hesabı",
}


def pos_hesap_adi_coz(hesap_adi: str | None) -> str:
    """Eski POS hesap adını güncel ada çevirir; bilinmeyen adları olduğu gibi bırakır."""
    ad = (hesap_adi or "").strip()
    return POS_HESAP_ADI_YONLENDIR.get(ad, ad)
