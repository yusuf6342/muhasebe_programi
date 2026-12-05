"""Stok barkod etiket basımı — üstte barkod, altta ad / birim / satış fiyatı."""

from __future__ import annotations

from decimal import Decimal
from html import escape
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from database.stok_service import StokService

# Code 128B patterns (start B=104, stop=106); her değer 11 bit (son stop 13)
_CODE128 = [
    "11011001100", "11001101100", "11001100110", "10010011000", "10010001100",
    "10001001100", "10011001000", "10011000100", "10001100100", "11001001000",
    "11001000100", "11000100100", "10110011100", "10011011100", "10011001110",
    "10111001100", "10011101100", "10011100110", "11001110010", "11001011100",
    "11001001110", "11011100100", "11001110100", "11101101110", "11101001100",
    "11100101100", "11100100110", "11101100100", "11100110100", "11100110010",
    "11011011000", "11011000110", "11000110110", "10100011000", "10001011000",
    "10001000110", "10110001000", "10001101000", "10001100010", "11010001000",
    "11000101000", "11000100010", "10110111000", "10110001110", "10001101110",
    "10111011000", "10111000110", "10001110110", "11101110110", "11010001110",
    "11000101110", "11011101000", "11011100010", "11011101110", "11101011000",
    "11101000110", "11100010110", "11101101000", "11101100010", "11100011010",
    "11101111010", "11001000010", "11110001010", "10100110000", "10100001100",
    "10010110000", "10010000110", "10000101100", "10000100110", "10110010000",
    "10110000100", "10011010000", "10011000010", "10000110100", "10000110010",
    "11000010010", "11001010000", "11110111010", "11000010100", "10001111010",
    "10100111100", "10010111100", "10010011110", "10111100100", "10011110100",
    "10011110010", "11110100100", "11110010100", "11110010010", "11011011110",
    "11011110110", "11110110110", "10101111000", "10100011110", "10001011110",
    "10111101000", "10111100010", "11110101000", "11110100010", "10111011110",
    "10111101110", "11101011110", "11110101110", "11010000100", "11010010000",
    "11010011100", "1100011101011",
]


def _para(tutar):
    return f"{float(tutar):,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")


def etiket_barkod_durumu(barkod) -> str | None:
    """Etikete basılabilirlik: None = Code 128 ile basılır; aksi halde neden.

    Barkod metin olarak ele alınır (baştaki sıfırlar korunur). EAN-13 kontrol
    basamağı uyuşmazlığı baskı engeli değildir; numara değiştirilmeden Code 128 basılır.
    """
    kod = str(barkod or "").strip()
    if not kod:
        return "Stokta barkod tanımlı değil."
    if any(not (32 <= ord(ch) <= 126) for ch in kod):
        return f"«{kod}» barkodunda etikete basılamayan karakter var (Türkçe harf / özel karakter)."
    return None


def etiket_barkod_aciklama(barkod) -> str:
    """Liste durumu. Baskıyı kesen neden ile Code 128 yedek yolu ayrıdır."""
    neden = etiket_barkod_durumu(barkod)
    if neden:
        return neden
    from database.stok_kodu_barkod_service import gs1_kontrol_basamagi_dogru

    kod = str(barkod or "").strip()
    if kod.isdigit() and len(kod) == 13 and not gs1_kontrol_basamagi_dogru(kod):
        return "Basılabilir — Code 128 (mevcut kod aynen korunur)"
    return "Basılabilir"


def code128_bitleri(metin: str) -> str:
    """Code 128B çubuk deseni ('1' = siyah modül)."""
    veri = (metin or "").strip()
    if not veri:
        return ""
    # Code 128B: ASCII 32–127
    kodlar = [104]  # Start B
    for ch in veri:
        kod = ord(ch) - 32
        if kod < 0 or kod > 95:
            kod = ord("?") - 32
        kodlar.append(kod)
    toplam = kodlar[0]
    for i, k in enumerate(kodlar[1:], start=1):
        toplam += k * i
    kodlar.append(toplam % 103)
    kodlar.append(106)  # Stop
    return "".join(_CODE128[k] for k in kodlar)


def code128_svg(
    metin: str,
    yukseklik: int = 70,
    modul: int | None = 2,
    *,
    hedef_genislik_px: int | None = None,
    quiet_modul: int = 10,
) -> str:
    """Code 128B barkod SVG üretir.

    ``hedef_genislik_px`` verilirse çubuklar + iki yan quiet zone (ISO/IEC 15417)
    bu genişliğe sığacak şekilde ölçeklenir; SVG ``width=100%`` ile etikete yayılır
    ve barkod + altındaki numara aynı eksende ortalanır.
    """
    veri = (metin or "").strip()
    if not veri:
        return ""
    bits = code128_bitleri(veri)
    if not bits:
        return ""
    quiet = max(0, int(quiet_modul))
    modul_adet = len(bits) + 2 * quiet
    if hedef_genislik_px and hedef_genislik_px > 0:
        # Modül biriminde viewBox; CSS width:100% etikete yayar (daralmayı önler)
        modul_w = 1
        svg_w_attr = 'width="100%"'
        vb_w = modul_adet
    else:
        modul_w = max(1, int(modul or 2))
        vb_w = modul_adet * modul_w
        svg_w_attr = f'width="{vb_w}"'
    # Kısa çubuklarda (lot etiketi) numara çubuğu geçmesin
    metin_h = max(8, min(14, int(yukseklik * 0.5) + 2))
    svg_h = yukseklik + metin_h + 2
    dikeyler = []
    x = quiet * modul_w
    for bit in bits:
        if bit == "1":
            dikeyler.append(
                f'<rect x="{x}" y="0" width="{modul_w}" height="{yukseklik}" fill="#000"/>'
            )
        x += modul_w
    # Quiet zone sağda: x zaten quiet sonrası bits bitince + quiet boş kalır (viewBox)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" {svg_w_attr} height="{svg_h}" '
        f'viewBox="0 0 {vb_w} {svg_h}" preserveAspectRatio="xMidYMid meet" '
        f'style="display:block;margin:0 auto;max-width:100%;height:auto">'
        f'{"".join(dikeyler)}'
        f'<text x="{vb_w / 2}" y="{yukseklik + metin_h - 2}" text-anchor="middle" '
        f'font-family="Consolas, monospace" font-size="{metin_h - 2}">{escape(veri)}</text>'
        f"</svg>"
    )


def etiket_fiyati(stok, barkod_kayit=None) -> Decimal:
    """Etikette gösterilecek satış fiyatı."""
    if barkod_kayit is not None:
        bf = Decimal(str(barkod_kayit.fiyat or 0))
        if bf > 0:
            return bf
        fiyat_adi = (barkod_kayit.fiyat_adi or "").strip()
        if fiyat_adi:
            for f in stok.fiyatlar:
                if (f.fiyat_adi or "").strip().upper() == fiyat_adi.upper():
                    return Decimal(str(f.tutar))
    return StokService.satis_fiyati_1(stok.stok_kodu, Decimal("0"))


def etiket_kayitlari(stoklar=None):
    """Yazdırılabilir etiket satırları listesi."""
    kayitlar = []
    for stok in stoklar if stoklar is not None else StokService.stoklari_ara():
        birimler = []
        if stok.barkodlar:
            for b in stok.barkodlar:
                kod = (b.barkod or "").strip()
                if not kod:
                    continue
                birimler.append(
                    {
                        "stok_id": stok.id,
                        "stok_kodu": stok.stok_kodu,
                        "stok_adi": stok.stok_adi,
                        "barkod": kod,
                        "birim": (b.birim or stok.birim or "Adet"),
                        "fiyat": etiket_fiyati(stok, b),
                        "fiyat_metin": _para(etiket_fiyati(stok, b)),
                        "para_birimi": str(getattr(stok, "para_birimi", "") or ""),
                    }
                )
        ana = (stok.barkod or "").strip()
        if ana and not any(k["barkod"] == ana for k in birimler):
            birimler.insert(
                0,
                {
                    "stok_id": stok.id,
                    "stok_kodu": stok.stok_kodu,
                    "stok_adi": stok.stok_adi,
                    "barkod": ana,
                    "birim": stok.birim or "Adet",
                    "fiyat": etiket_fiyati(stok, None),
                    "fiyat_metin": _para(etiket_fiyati(stok, None)),
                    "para_birimi": str(getattr(stok, "para_birimi", "") or ""),
                },
            )
        kayitlar.extend(birimler)
    return kayitlar


# Fiziksel medya (23.11.2026 kabul): 58×30 mm; içerik 54×26 mm (4 kenar × 2 mm).
ETIKET_MEDYA_EN_MM = 58.0
ETIKET_MEDYA_BOY_MM = 30.0
ETIKET_KENAR_MM = 2.0
# Önceki ~40 mm şablonda çubuklar ≈14 mm fiziksel → %50 hedef = 7 mm (yalnız çizgiler).
ETIKET_CUBUK_ESKI_MM = 14.0
ETIKET_CUBUK_YENI_MM = 7.0


def etiket_yerlesim(genislik_mm: float, yukseklik_mm: float) -> dict:
    """Medya mm + 2 mm kenar → içerik alanı ve sabit dikey bütçe (taşmayı önler)."""
    en = max(20.0, float(genislik_mm))
    boy = max(15.0, float(yukseklik_mm))
    kenar = min(ETIKET_KENAR_MM, en / 4, boy / 4)
    ic_en = round(en - 2 * kenar, 3)
    ic_boy = round(boy - 2 * kenar, 3)
    # Çubuk yüksekliği: 30 mm medyada %50 azaltılmış 7 mm; daha kısa etikette orantılı küçült.
    cubuk_mm = round(min(ETIKET_CUBUK_YENI_MM, max(4.0, ic_boy * 0.27)), 2)
    numara_mm = 2.6
    barkod_blok_mm = round(cubuk_mm + numara_mm, 2)
    ad_mm = 4.2
    alt_mm = 4.0
    # Kalan boşluk üst/alt denge (negatif olmasın)
    kullanilan = barkod_blok_mm + ad_mm + alt_mm
    if kullanilan > ic_boy:
        fazla = kullanilan - ic_boy
        cubuk_mm = max(4.0, round(cubuk_mm - fazla * 0.6, 2))
        ad_mm = max(3.2, round(ad_mm - fazla * 0.25, 2))
        alt_mm = max(3.0, round(alt_mm - fazla * 0.15, 2))
        barkod_blok_mm = round(cubuk_mm + numara_mm, 2)
    ad_pt = 7.5 if ic_en >= 50 else 6.5
    alt_pt = 8.0 if ic_en >= 50 else 7.0
    # SVG çubuk px (viewBox); CSS mm ile basılır — yatay oran bozulmaz.
    barkod_h_px = max(12, int(round(cubuk_mm * 3.78)))
    hedef_px = max(80, int(round(ic_en * 3.78)))
    return {
        "en": en,
        "boy": boy,
        "kenar": kenar,
        "ic_en": ic_en,
        "ic_boy": ic_boy,
        "cubuk_mm": cubuk_mm,
        "cubuk_eski_mm": ETIKET_CUBUK_ESKI_MM,
        "numara_mm": numara_mm,
        "barkod_blok_mm": barkod_blok_mm,
        "ad_mm": ad_mm,
        "alt_mm": alt_mm,
        "ad_pt": ad_pt,
        "alt_pt": alt_pt,
        "barkod_h_px": barkod_h_px,
        "hedef_px": hedef_px,
        "orta_eksen_mm": round(en / 2.0, 2),
    }


def etiket_html(etiketler, kopya=1, genislik_mm=58, yukseklik_mm=30) -> str:
    """Üstte barkod+numara, tek satır ad, altta birim+fiyat — tek fiziksel etiket = tek sayfa.

    Medya ``genislik×yukseklik`` mm; içerik dört kenarda 2 mm boşlukla
    ``(en-4)×(boy-4)`` mm kutuya sığdırılır. Taşan içerik ikinci sayfaya
    akıtılmaz (overflow:hidden + sabit mm yükseklikler).
    """
    kopya = max(1, int(kopya))
    try:
        genislik_mm = max(20.0, float(genislik_mm))
        yukseklik_mm = max(15.0, float(yukseklik_mm))
    except (TypeError, ValueError):
        genislik_mm, yukseklik_mm = ETIKET_MEDYA_EN_MM, ETIKET_MEDYA_BOY_MM

    y = etiket_yerlesim(genislik_mm, yukseklik_mm)
    genislik_mm, yukseklik_mm = y["en"], y["boy"]

    kartlar = []
    for et in etiketler:
        # SVG <text> = çubuk altı numara (korunur). En alta ikinci .kod satırı yok.
        svg = code128_svg(
            et["barkod"], yukseklik=y["barkod_h_px"], hedef_genislik_px=y["hedef_px"]
        )
        ad = escape(et["stok_adi"] or "")
        birim = escape(et.get("birim") or "Adet")
        fiyat = escape(_para(et.get("fiyat") or 0))
        for _ in range(kopya):
            kartlar.append(
                f"""
                <div class="etiket" data-sayfa="1">
                  <div class="icerik">
                    <div class="barkod" data-alan="cubuk-ve-numara">{svg}</div>
                    <div class="ad" title="{ad}">{ad}</div>
                    <div class="alt">
                      <span class="birim">{birim}</span>
                      <span class="fiyat">{fiyat}</span>
                    </div>
                  </div>
                </div>
                """
            )
    govde = "\n".join(kartlar)
    n_etiket = len(kartlar)
    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8"/>
<title>Stok Barkod Etiketleri ({genislik_mm:g}×{yukseklik_mm:g} mm)</title>
<meta name="cin-etiket-sablon" content="v2-58x30-icerik-54x26"/>
<meta name="cin-etiket-adet" content="{n_etiket}"/>
<meta name="cin-cubuk-mm" content="{y['cubuk_mm']}"/>
<meta name="cin-cubuk-eski-mm" content="{y['cubuk_eski_mm']}"/>
<style>
  @page {{
    size: {genislik_mm:g}mm {yukseklik_mm:g}mm;
    margin: 0;
  }}
  * {{ box-sizing: border-box; }}
  html, body {{
    font-family: "Segoe UI", Arial, sans-serif;
    margin: 0;
    padding: 0;
  }}
  body {{
    padding: 8px;
    background: #f0f0f0;
  }}
  .toolbar {{
    background: #fff;
    padding: 10px 14px;
    margin-bottom: 12px;
    border: 1px solid #ccc;
    border-radius: 6px;
  }}
  .toolbar button {{
    font-size: 14px;
    padding: 8px 16px;
    cursor: pointer;
  }}
  .sayfa {{
    display: block;
    margin: 0;
    padding: 0;
  }}
  /* Medya formu = etiket mm; içerik = 2 mm kenarlı kutu (medya boyu olarak GÖNDERİLMEZ). */
  .etiket {{
    width: {genislik_mm}mm;
    height: {yukseklik_mm}mm;
    min-height: {yukseklik_mm}mm;
    max-height: {yukseklik_mm}mm;
    background: #fff;
    border: 1px dashed #999;
    padding: {y['kenar']}mm;
    margin: 0;
    text-align: center;
    page-break-after: always;
    break-after: page;
    page-break-inside: avoid;
    break-inside: avoid;
    overflow: hidden;
  }}
  .etiket:last-of-type {{
    page-break-after: auto;
    break-after: auto;
  }}
    .icerik {{
    width: {y['ic_en']:g}mm;
    height: {y['ic_boy']:g}mm;
    max-width: {y['ic_en']:g}mm;
    max-height: {y['ic_boy']:g}mm;
    margin: 0 auto;
    padding: 0;
    overflow: hidden;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: flex-start;
    gap: 0.4mm;
  }}
  .barkod {{
    width: {y['ic_en']}mm;
    height: {y['barkod_blok_mm']}mm;
    max-height: {y['barkod_blok_mm']}mm;
    flex: 0 0 {y['barkod_blok_mm']}mm;
    display: flex;
    justify-content: center;
    align-items: flex-start;
    overflow: hidden;
  }}
  .barkod svg {{
    width: {y['ic_en']}mm !important;
    max-width: {y['ic_en']}mm !important;
    height: {y['barkod_blok_mm']}mm !important;
    max-height: {y['barkod_blok_mm']}mm !important;
    display: block;
    margin: 0 auto;
  }}
  .ad {{
    width: {y['ic_en']}mm;
    height: {y['ad_mm']}mm;
    max-height: {y['ad_mm']}mm;
    flex: 0 0 {y['ad_mm']}mm;
    margin: 0;
    padding: 0;
    font-size: {y['ad_pt']}pt;
    font-weight: 700;
    line-height: {y['ad_mm']}mm;
    text-align: center;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: clip;
  }}
  .alt {{
    width: {y['ic_en']}mm;
    height: {y['alt_mm']}mm;
    max-height: {y['alt_mm']}mm;
    flex: 0 0 {y['alt_mm']}mm;
    display: flex;
    justify-content: center;
    align-items: center;
    gap: 2.5mm;
    font-size: {y['alt_pt']}pt;
    margin: 0;
    padding: 0;
    overflow: hidden;
  }}
  .birim {{ color: #333; white-space: nowrap; }}
  .fiyat {{
    font-weight: 700;
    white-space: nowrap;
  }}
  @media print {{
    html, body {{
      background: #fff !important;
      padding: 0 !important;
      margin: 0 !important;
      width: {genislik_mm}mm;
    }}
    .toolbar {{ display: none !important; }}
    .sayfa {{ width: {genislik_mm}mm; margin: 0; padding: 0; }}
    .etiket {{
      border: none !important;
      margin: 0 !important;
      padding: {y['kenar']}mm !important;
      width: {genislik_mm}mm !important;
      height: {yukseklik_mm}mm !important;
      min-height: {yukseklik_mm}mm !important;
      max-height: {yukseklik_mm}mm !important;
      page-break-after: always;
      break-after: page;
      page-break-inside: avoid !important;
      break-inside: avoid !important;
      overflow: hidden !important;
    }}
    .etiket:last-of-type {{
      page-break-after: auto !important;
      break-after: auto !important;
    }}
  }}
</style>
<script>
(function () {{
  var basildi = false;
  var beklenen = {n_etiket};
  function yazdir() {{
    if (basildi) return;
    basildi = true;
    var btn = document.getElementById("btn-yazdir");
    if (btn) {{ btn.disabled = true; btn.textContent = "Yazdırılıyor…"; }}
    var n = document.querySelectorAll(".etiket").length;
    if (n !== beklenen) {{
      alert("Etiket sayısı tutarsız: DOM=" + n + " beklenen=" + beklenen);
      basildi = false;
      if (btn) {{ btn.disabled = false; btn.textContent = "Yazdır"; }}
      return;
    }}
    var go = function () {{
      try {{ window.print(); }} finally {{
        setTimeout(function () {{
          basildi = false;
          if (btn) {{ btn.disabled = false; btn.textContent = "Yazdır"; }}
        }}, 1500);
      }}
    }};
    if (document.fonts && document.fonts.ready) {{
      document.fonts.ready.then(go).catch(go);
    }} else {{ go(); }}
  }}
  window.__etiketYazdir = yazdir;
  document.addEventListener("DOMContentLoaded", function () {{
    var btn = document.getElementById("btn-yazdir");
    if (btn) btn.addEventListener("click", yazdir);
  }});
}})();
</script>
</head>
<body>
  <div class="toolbar" data-print="no">
    <strong>Etiket v2:</strong> medya {genislik_mm:g}×{yukseklik_mm:g} mm ·
    içerik {y['ic_en']:g}×{y['ic_boy']:g} mm (kenar {y['kenar']:g} mm) ·
    çubuk {y['cubuk_mm']:g} mm (eski ≈{y['cubuk_eski_mm']:g} mm, %50) ·
    beklenen dolu=<span id="adet">{n_etiket}</span>.
    Yazıcı medya={genislik_mm:g}×{yukseklik_mm:g}; kopya=1. Tek etiket = tek sayfa.
    &nbsp; <button type="button" id="btn-yazdir">Yazdır</button>
  </div>
  <div class="sayfa">
    {govde}
  </div>
</body>
</html>
"""


ETIKET_HAZIR_BOYUTLAR = (
    ("58 × 30 mm", 58, 30),
    ("50 × 30 mm", 50, 30),
    ("40 × 30 mm", 40, 30),
    ("40 × 25 mm", 40, 25),
    ("30 × 20 mm", 30, 20),
    ("58 × 40 mm", 58, 40),
    ("60 × 40 mm", 60, 40),
    ("70 × 50 mm", 70, 50),
    ("100 × 50 mm", 100, 50),
    ("Özel…", None, None),
)


def _etiket_ayar_yolu() -> Path:
    from database.database import BASE_DIR

    return BASE_DIR / "data" / "etiket_ayarlari.json"


def etiket_ayarlarini_yukle() -> dict:
    yol = _etiket_ayar_yolu()
    varsayilan = {
        "genislik_mm": ETIKET_MEDYA_EN_MM,
        "yukseklik_mm": ETIKET_MEDYA_BOY_MM,
        "kopya": 1,
    }
    if not yol.exists():
        return varsayilan
    try:
        import json

        veri = json.loads(yol.read_text(encoding="utf-8"))
        varsayilan.update({k: veri[k] for k in varsayilan if k in veri})
    except Exception:
        pass
    # Eski 58×36/40 profil fiziksel 30 mm medyayı eziyordu → dönüşümlü boş etiket.
    try:
        en = float(varsayilan.get("genislik_mm") or ETIKET_MEDYA_EN_MM)
        boy = float(varsayilan.get("yukseklik_mm") or ETIKET_MEDYA_BOY_MM)
    except (TypeError, ValueError):
        return {
            "genislik_mm": ETIKET_MEDYA_EN_MM,
            "yukseklik_mm": ETIKET_MEDYA_BOY_MM,
            "kopya": int(varsayilan.get("kopya") or 1),
        }
    if abs(en - 58.0) < 0.6 and boy > 32.0:
        varsayilan["genislik_mm"] = ETIKET_MEDYA_EN_MM
        varsayilan["yukseklik_mm"] = ETIKET_MEDYA_BOY_MM
    return varsayilan


def etiket_ayarlarini_kaydet(ayarlar: dict) -> None:
    try:
        import json

        yol = _etiket_ayar_yolu()
        yol.parent.mkdir(parents=True, exist_ok=True)
        yol.write_text(json.dumps(ayarlar, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


class StokBarkodBasimSayfasi:
    """MuhasebeApp içine gömülen barkod basım ekranı."""

    def __init__(self, app):
        self.app = app
        self.secimler = {}  # iid -> etiket dict
        self._kur()

    def _kur(self):
        app = self.app
        app._icerigi_temizle()
        for dugme_anahtari, dugme in app.menu_dugmeleri.items():
            dugme.configure(
                style="SeciliMenu.TButton" if dugme_anahtari == "stoklar" else "Menu.TButton"
            )
        ttk.Label(app.icerik, text="STOK BARKOD BASIMI", style="Baslik.TLabel").pack(anchor="w")
        ttk.Label(
            app.icerik,
            text=(
                "Şablon v2: 58×30 mm medya, 54×26 mm içerik (2 mm kenar). "
                "Üstte barkod (çubuk %50) + numara, tek satır ad, altta birim·fiyat — "
                "hepsi aynı etikette. Yazıcıda medya = 58×30 mm; kopya=1."
            ),
            wraplength=820,
            justify="left",
        ).pack(anchor="w", pady=(10, 6))

        ayar = etiket_ayarlarini_yukle()

        ust = ttk.Frame(app.icerik)
        ust.pack(fill="x", pady=6)
        ttk.Label(ust, text="Ara:").pack(side="left")
        self.arama = ttk.Entry(ust, width=22)
        self.arama.pack(side="left", padx=6)
        self.arama.bind("<Return>", lambda _e: self.listeyi_yenile())
        ttk.Button(ust, text="Ara", command=self.listeyi_yenile).pack(side="left")

        ttk.Label(ust, text="Boyut:").pack(side="left", padx=(12, 4))
        self.boyut_secim = ttk.Combobox(
            ust,
            values=[b[0] for b in ETIKET_HAZIR_BOYUTLAR],
            state="readonly",
            width=14,
        )
        self.boyut_secim.pack(side="left")
        self.boyut_secim.bind("<<ComboboxSelected>>", self._boyut_secildi)

        ttk.Label(ust, text="En mm").pack(side="left", padx=(10, 2))
        self.genislik_mm = ttk.Spinbox(ust, from_=20, to=200, increment=1, width=6)
        self.genislik_mm.set(str(ayar.get("genislik_mm", ETIKET_MEDYA_EN_MM)))
        self.genislik_mm.pack(side="left")
        ttk.Label(ust, text="Boy mm").pack(side="left", padx=(8, 2))
        self.yukseklik_mm = ttk.Spinbox(ust, from_=15, to=200, increment=1, width=6)
        self.yukseklik_mm.set(str(ayar.get("yukseklik_mm", ETIKET_MEDYA_BOY_MM)))
        self.yukseklik_mm.pack(side="left")

        # Kaydedilmiş ölçüye en yakın hazır boyutu seç
        self._boyut_eslestir(
            float(ayar.get("genislik_mm", ETIKET_MEDYA_EN_MM)),
            float(ayar.get("yukseklik_mm", ETIKET_MEDYA_BOY_MM)),
        )

        ttk.Label(ust, text="Kopya:").pack(side="left", padx=(12, 4))
        self.kopya = ttk.Spinbox(ust, from_=1, to=99, width=5)
        self.kopya.set(str(ayar.get("kopya", 1)))
        self.kopya.pack(side="left")
        ttk.Label(ust, text="Basılacak Etiket").pack(side="left", padx=(12, 4))
        from database.etiket_tasarim import secenekler

        self._sablon_secenek = secenekler()
        self.sablon_secim = ttk.Combobox(
            ust, values=[ad for _i, ad in self._sablon_secenek], state="readonly", width=34
        )
        self.sablon_secim.current(0)
        self.sablon_secim.pack(side="left")
        self.sablon_secim.bind("<<ComboboxSelected>>", self._sablon_secildi)
        ttk.Button(ust, text="Etiket Tasarımcısı", command=self._tasarimci).pack(side="left", padx=4)
        ttk.Button(ust, text="← Stoklar Menüsü", command=lambda: app.sayfa_goster("stoklar")).pack(
            side="right"
        )

        orta = ttk.Frame(app.icerik)
        orta.pack(fill="both", expand=True, pady=6)
        kolonlar = ("sec", "barkod", "kod", "ad", "birim", "fiyat", "durum")
        self.tablo = ttk.Treeview(orta, columns=kolonlar, show="headings", selectmode="extended")
        for k, b, w in (
            ("sec", "Seç", 45),
            ("barkod", "Barkod", 140),
            ("kod", "Stok Kodu", 110),
            ("ad", "Stok Adı", 260),
            ("birim", "Birim", 70),
            ("fiyat", "Satış Fiyatı", 110),
            ("durum", "Etiket Durumu", 260),
        ):
            self.tablo.heading(k, text=b)
            self.tablo.column(k, width=w, anchor="w")
        self.tablo.column("sec", width=45, anchor="center", stretch=False)
        kaydirma = ttk.Scrollbar(orta, orient="vertical", command=self.tablo.yview)
        self.tablo.configure(yscrollcommand=kaydirma.set)
        self.tablo.pack(side="left", fill="both", expand=True)
        kaydirma.pack(side="right", fill="y")
        self.tablo.bind("<Button-1>", self._secim_tikla)
        self.tablo.bind("<Double-1>", self._satir_cift_tik)

        onizleme = ttk.LabelFrame(app.icerik, text="Etiket şablonu (önizleme)", padding=10)
        onizleme.pack(fill="x", pady=6)
        self.onizleme_cerceve = tk.Canvas(onizleme, height=150, bg="white", highlightthickness=1)
        self.onizleme_cerceve.pack(fill="x")
        self._sablon_ciz(None)

        alt = ttk.Frame(app.icerik)
        alt.pack(fill="x", pady=8)
        ttk.Button(alt, text="Tümünü Seç", command=self.tumunu_sec).pack(side="left")
        ttk.Button(alt, text="Seçimi Temizle", command=self.secimi_temizle).pack(side="left", padx=6)
        ttk.Button(alt, text="Önizleme", command=self.onizle_secili).pack(side="left", padx=6)
        ttk.Button(alt, text="Etiket Yazdır…", command=self.yazdir).pack(side="right")

        self._kayitlar = []
        self.listeyi_yenile()

    def _boyut_eslestir(self, en, boy):
        for ad, w, h in ETIKET_HAZIR_BOYUTLAR:
            if w is not None and abs(w - en) < 0.1 and abs(h - boy) < 0.1:
                self.boyut_secim.set(ad)
                return
        self.boyut_secim.set("Özel…")

    def _boyut_secildi(self, _e=None):
        sec = self.boyut_secim.get()
        for ad, w, h in ETIKET_HAZIR_BOYUTLAR:
            if ad == sec and w is not None:
                self.genislik_mm.delete(0, "end")
                self.genislik_mm.insert(0, str(w))
                self.yukseklik_mm.delete(0, "end")
                self.yukseklik_mm.insert(0, str(h))
                return

    def _boyut_oku(self):
        try:
            en = float(str(self.genislik_mm.get()).replace(",", "."))
            boy = float(str(self.yukseklik_mm.get()).replace(",", "."))
        except ValueError as hata:
            raise ValueError("Etiket en/boy mm sayı olmalıdır.") from hata
        if en < 20 or boy < 15:
            raise ValueError("Etiket eni en az 20 mm, boyu en az 15 mm olmalıdır.")
        return en, boy

    def listeyi_yenile(self):
        arama = self.arama.get().strip()
        stoklar = StokService.stoklari_ara(arama)
        self._kayitlar = etiket_kayitlari(stoklar)
        self.secimler.clear()
        for item in self.tablo.get_children():
            self.tablo.delete(item)
        for i, k in enumerate(self._kayitlar):
            neden = etiket_barkod_durumu(k["barkod"])
            durum = etiket_barkod_aciklama(k["barkod"])
            self.tablo.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    "—" if neden else "☐",
                    k["barkod"],
                    k["stok_kodu"],
                    k["stok_adi"],
                    k["birim"],
                    _para(k["fiyat"]),
                    durum,
                ),
            )

    def _gecerli_mi(self, idx: int) -> bool:
        return etiket_barkod_durumu(self._kayitlar[idx]["barkod"]) is None

    def _secim_tikla(self, event):
        if self.tablo.identify_region(event.x, event.y) != "cell":
            return
        if self.tablo.identify_column(event.x) != "#1":
            return
        satir = self.tablo.identify_row(event.y)
        if not satir:
            return
        idx = int(satir)
        if not self._gecerli_mi(idx):
            messagebox.showinfo(
                "Etiket", etiket_barkod_durumu(self._kayitlar[idx]["barkod"]), parent=self.app
            )
            return "break"
        if idx in self.secimler:
            del self.secimler[idx]
            self.tablo.set(satir, "sec", "☐")
        else:
            self.secimler[idx] = self._kayitlar[idx]
            self.tablo.set(satir, "sec", "☑")
            self._sablon_ciz(self._kayitlar[idx])
        return "break"

    def tumunu_sec(self):
        self.secimler = {i: k for i, k in enumerate(self._kayitlar) if self._gecerli_mi(i)}
        for iid in self.tablo.get_children():
            if int(iid) in self.secimler:
                self.tablo.set(iid, "sec", "☑")

    def secimi_temizle(self):
        self.secimler.clear()
        for iid in self.tablo.get_children():
            if self._gecerli_mi(int(iid)):
                self.tablo.set(iid, "sec", "☐")
        self._sablon_ciz(None)

    def _secili_liste(self):
        if self.secimler:
            return [self.secimler[i] for i in sorted(self.secimler)]
        # Seçim yoksa treeview seçimi
        sonuc = []
        for iid in self.tablo.selection():
            try:
                sonuc.append(self._kayitlar[int(iid)])
            except (ValueError, IndexError):
                pass
        return sonuc

    def onizle_secili(self):
        liste = self._secili_liste()
        if not liste:
            messagebox.showinfo("Seçim", "Önizlemek için bir barkod seçin.", parent=self.app)
            return
        self._sablon_ciz(liste[0])

    def _satir_cift_tik(self, event):
        """Çift tık: satırın stok kartını düzenleme modunda aç (geçersiz barkod dahil)."""
        if self.tablo.identify_region(event.x, event.y) == "heading":
            return
        # Seç sütunundaki çift tık yalnızca seçim yapsın
        if self.tablo.identify_column(event.x) == "#1":
            return
        satir = self.tablo.identify_row(event.y) or (
            self.tablo.selection()[0] if self.tablo.selection() else ""
        )
        if not satir:
            return
        try:
            idx = int(satir)
            kayit = self._kayitlar[idx]
        except (ValueError, IndexError):
            return
        stok_id = kayit.get("stok_id")
        if not stok_id:
            messagebox.showwarning("Stok", "Bu satırda stok kimliği yok.", parent=self.app)
            return
        from stok_ui import StokKartiDialog

        stok_ref = type("StokRef", (), {"id": int(stok_id)})()

        def _kayit_sonrasi(_stok=None):
            self.listeyi_yenile()
            # Aynı stok satırını yeniden seç / önizle
            for i, k in enumerate(self._kayitlar):
                if int(k.get("stok_id") or 0) == int(stok_id):
                    self.tablo.selection_set(str(i))
                    self.tablo.see(str(i))
                    if etiket_barkod_durumu(k["barkod"]) is None:
                        self._sablon_ciz(k)
                    break

        dlg = StokKartiDialog(self.app, stok_ref, on_saved=_kayit_sonrasi)
        self.app.wait_window(dlg)
        # Kaydetmeden çıkışta on_saved çağrılmaz → eski barkod listede kalır

    def _sablon_ciz(self, etiket):
        c = self.onizleme_cerceve
        c.delete("all")
        try:
            en_mm, boy_mm = self._boyut_oku()
        except ValueError:
            en_mm, boy_mm = ETIKET_MEDYA_EN_MM, ETIKET_MEDYA_BOY_MM
        y = etiket_yerlesim(en_mm, boy_mm)
        # Önizleme kartı seçilen etiket oranında (çubuk ≈ %50)
        kart_x0, kart_y0 = 20, 8
        kart_w = 280
        kart_h = max(90, int(kart_w * (boy_mm / max(en_mm, 1))))
        kart_h = min(kart_h, 138)
        cx = kart_x0 + kart_w / 2
        c.create_rectangle(
            kart_x0, kart_y0, kart_x0 + kart_w, kart_y0 + kart_h,
            outline="#888", dash=(3, 2),
        )
        c.create_text(
            cx, kart_y0 + 10,
            text=f"ETİKET {en_mm:g}×{boy_mm:g} · içerik {y['ic_en']:g}×{y['ic_boy']:g}",
            font=("Segoe UI", 8), fill="#888",
        )
        if not etiket:
            c.create_text(cx, kart_y0 + kart_h / 2, text="Barkod seçince önizleme burada", fill="#999")
            c.create_text(
                kart_x0 + kart_w + 24, kart_y0 + 40, anchor="w", justify="left",
                text=self._onizleme_aciklama(),
                font=("Segoe UI", 10),
            )
            return
        barkod = etiket["barkod"]
        bits = code128_bitleri(barkod)
        quiet = 10
        pad = 8
        kullanilabilir = kart_w - 2 * pad
        modul_adet = max(1, len(bits) + 2 * quiet)
        modul = max(1, kullanilabilir // modul_adet)
        gercek_w = modul_adet * modul
        x0 = int(cx - gercek_w / 2) + quiet * modul
        # Önizlemede çubuk yüksekliği yeni orana yakın (~%50 eski)
        bar_ust = kart_y0 + 16
        bar_alt = bar_ust + max(18, int(kart_h * (y["cubuk_mm"] / max(boy_mm, 1))))
        x = x0
        for bit in bits:
            if bit == "1":
                c.create_rectangle(x, bar_ust, x + modul, bar_alt, fill="#000", outline="")
            x += modul
        c.create_text(cx, bar_alt + 11, text=barkod, font=("Consolas", 9))
        ad = (etiket["stok_adi"] or "")
        c.create_text(cx, bar_alt + 26, text=ad, font=("Segoe UI", 8, "bold"))
        if self._secili_sablon() == "":
            c.create_text(
                cx, bar_alt + 40,
                text=f"{etiket['birim']}    {_para(etiket['fiyat'])}",
                font=("Segoe UI", 8),
            )
        c.create_text(
            kart_x0 + kart_w + 24, kart_y0 + 40, anchor="w", justify="left",
            text=self._onizleme_aciklama() + "\n\nÇift tık → stok kartı",
            font=("Segoe UI", 10),
        )

    def _onizleme_aciklama(self) -> str:
        kimlik = self._secili_sablon() if hasattr(self, "sablon_secim") else ""
        if not kimlik:
            return "Mevcut etiket:\nbarkod, ürün adı,\nbirim ve fiyat"
        from database.etiket_tasarim import sablon_bul

        sablon = sablon_bul(kimlik)
        if sablon is None:
            return "Seçilen etiket bulunamadı"
        if {a.tur for a in sablon.alanlar} <= {"urun_adi", "barkod"}:
            return f"{sablon.ad}\nYalnız ürün adı ve barkod"
        return sablon.ad

    def _sablon_secildi(self, _e=None):
        from database.etiket_tasarim import sablon_bul

        kimlik = self._secili_sablon()
        if not kimlik:
            self._sablon_ciz(self._secili_liste()[:1][0] if self._secili_liste() else None)
            return
        sablon = sablon_bul(kimlik)
        if sablon is None:
            messagebox.showwarning(
                "Etiket",
                "Seçilen etiket şablonu bulunamadı. Başka etikete geçilmedi; listeden yeniden seçin.",
                parent=self.app,
            )
            self.sablon_secim.current(0)
            return
        self.genislik_mm.delete(0, "end")
        self.genislik_mm.insert(0, f"{sablon.en_mm:g}")
        self.yukseklik_mm.delete(0, "end")
        self.yukseklik_mm.insert(0, f"{sablon.boy_mm:g}")
        self._boyut_eslestir(sablon.en_mm, sablon.boy_mm)
        self._sablon_ciz(self._secili_liste()[:1][0] if self._secili_liste() else None)

    def _secili_sablon(self) -> str:
        idx = self.sablon_secim.current()
        if idx <= 0:
            return ""
        return self._sablon_secenek[idx][0]

    def _tasarimci(self):
        from etiket_tasarimci_ui import etiket_tasarimci_ac

        kayit = self._secili_liste()[:1]
        etiket_tasarimci_ac(self.app, kayit[0] if kayit else None)

    def _sablon_yazdir(self, liste, kopya, en, boy):
        from database.etiket_tasarim import sablon_bul
        from etiket_tasarimci_ui import sablon_pdf_ac

        kimlik = self._secili_sablon()
        sablon = sablon_bul(kimlik)
        if sablon is not None and (abs(sablon.en_mm - en) > 0.05 or abs(sablon.boy_mm - boy) > 0.05):
            sablon.en_mm, sablon.boy_mm = en, boy
        yol, atlanan, kullanilan = sablon_pdf_ac(kimlik, liste, [kopya] * len(liste), en, boy)
        if atlanan:
            messagebox.showwarning("Atlanan", "\n".join(atlanan), parent=self.app)
        if yol and kullanilan:
            fiyat = any(a.tur == "fiyat" for a in kullanilan.alanlar)
            messagebox.showinfo(
                "Yazdırma",
                f"{len(liste)} ürün × {kopya} — {kullanilan.ad}\n"
                f"{kullanilan.en_mm:g}×{kullanilan.boy_mm:g} mm PDF. "
                + ("Seçilen etikette fiyat var." if fiyat else "Bu etikette fiyat basılmaz.")
                + " Tarayıcı kopyasını 1 bırakın.",
                parent=self.app,
            )

    def yazdir(self):
        tum = self._secili_liste()
        liste = [k for k in tum if etiket_barkod_durumu(k["barkod"]) is None]
        if len(liste) < len(tum):
            messagebox.showwarning(
                "Etiket",
                f"{len(tum) - len(liste)} seçili barkod geçersiz olduğu için atlandı "
                "(nedeni «Etiket Durumu» sütununda).",
                parent=self.app,
            )
        if not liste:
            messagebox.showwarning("Seçim", "Yazdırılacak barkod etiketlerini seçin.", parent=self.app)
            return
        try:
            kopya = int(self.kopya.get())
            en, boy = self._boyut_oku()
        except ValueError as hata:
            messagebox.showerror("Boyut", str(hata), parent=self.app)
            return
        etiket_ayarlarini_kaydet({"genislik_mm": en, "yukseklik_mm": boy, "kopya": kopya})
        if self._secili_sablon():
            self._sablon_yazdir(liste, kopya, en, boy)
            return
        html = etiket_html(liste, kopya=kopya, genislik_mm=en, yukseklik_mm=boy)
        klasor = Path(tempfile.gettempdir()) / "muhasebe_etiket"
        klasor.mkdir(exist_ok=True)
        dosya = klasor / "barkod_etiketleri.html"
        dosya.write_text(html, encoding="utf-8")
        webbrowser.open(dosya.as_uri())
        messagebox.showinfo(
            "Yazdırma",
            f"{len(liste)} etiket (×{kopya}) — {en:g}×{boy:g} mm\n"
            "Tarayıcıda açıldı. Yazdırırken kağıt/etiket boyutunu aynı mm değere ayarlayın.",
            parent=self.app,
        )


def etiket_dosyasi_ac(etiketler, kopya: int) -> tuple[Path, float, float]:
    """Etiket HTML'ini (tarayıcıda yazdırma önizlemesi) kayıtlı boyutla açar."""
    ayar = etiket_ayarlarini_yukle()
    en = float(ayar.get("genislik_mm", ETIKET_MEDYA_EN_MM))
    boy = float(ayar.get("yukseklik_mm", ETIKET_MEDYA_BOY_MM))
    html = etiket_html(etiketler, kopya=kopya, genislik_mm=en, yukseklik_mm=boy)
    klasor = Path(tempfile.gettempdir()) / "muhasebe_etiket"
    klasor.mkdir(exist_ok=True)
    dosya = klasor / "barkod_etiketleri.html"
    dosya.write_text(html, encoding="utf-8")
    webbrowser.open(dosya.as_uri())
    return dosya, en, boy


class EtiketYazdirDialog(tk.Toplevel):
    """Tek stok etiketi: barkod seçimi (birden fazlaysa), adet, önizleme, sonra yazdırma.

    etiketler: yalnız geçerli barkodlu kayıtlar ({barkod, stok_kodu, stok_adi, birim, fiyat}).
    """

    def __init__(self, parent, etiketler: list[dict]):
        super().__init__(parent)
        self.etiketler = list(etiketler)
        self.yazdirildi = False
        self.title("Etiket Yazdır")
        self.transient(parent)
        self.resizable(False, False)
        govde = ttk.Frame(self, padding=12)
        govde.pack(fill="both", expand=True)

        ttk.Label(govde, text="Barkod").grid(row=0, column=0, sticky="w")
        self._secenekler = [f"{e['barkod']}  ·  {e.get('birim') or ''}" for e in self.etiketler]
        self.barkod_cb = ttk.Combobox(govde, values=self._secenekler, state="readonly", width=34)
        self.barkod_cb.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.barkod_cb.current(0)
        self.barkod_cb.bind("<<ComboboxSelected>>", lambda _e: self._ciz())
        if len(self.etiketler) > 1:
            ttk.Label(
                govde, text=f"Bu stokta {len(self.etiketler)} barkod var; basılacak olanı seçin."
            ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

        ttk.Label(govde, text="Etiket adedi").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.adet = ttk.Spinbox(govde, from_=1, to=999, width=6)
        self.adet.set("1")
        self.adet.grid(row=2, column=1, sticky="w", padx=(6, 0), pady=(8, 0))

        self.onizleme = tk.Canvas(govde, width=340, height=150, bg="white", highlightthickness=1)
        self.onizleme.grid(row=3, column=0, columnspan=2, pady=(10, 0))

        alt = ttk.Frame(govde)
        alt.grid(row=4, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(alt, text="Kapat", command=self.destroy).pack(side="right")
        ttk.Button(alt, text="Yazdır…", command=self.yazdir).pack(side="right", padx=(0, 8))
        ttk.Button(alt, text="Şablonu Düzenle", command=self._tasarimci).pack(side="right", padx=(0, 8))
        from database.etiket_tasarim import secenekler

        self._sablon_secenek = secenekler()
        self.sablon_secim = ttk.Combobox(
            govde, values=[ad for _i, ad in self._sablon_secenek], state="readonly", width=34
        )
        self.sablon_secim.current(0)
        self.sablon_secim.grid(row=5, column=1, sticky="w", padx=(6, 0), pady=(8, 0))
        self.sablon_secim.bind("<<ComboboxSelected>>", lambda _e: self._ciz())
        ttk.Label(govde, text="Basılacak Etiket").grid(row=5, column=0, sticky="w", pady=(8, 0))
        self.bind("<Escape>", lambda _e: self.destroy())
        self._ciz()
        self.grab_set()

    def _tasarimci(self):
        from etiket_tasarimci_ui import etiket_tasarimci_ac

        etiket_tasarimci_ac(self, self.secili())

    def secili(self) -> dict:
        return self.etiketler[max(0, self.barkod_cb.current())]

    def _ciz(self):
        et = self.secili()
        c = self.onizleme
        c.delete("all")
        bits = code128_bitleri(et["barkod"])
        quiet = 10
        alan = 320
        modul_adet = max(1, len(bits) + 2 * quiet)
        modul = max(1, alan // modul_adet)
        gercek = modul_adet * modul
        x = (340 - gercek) // 2 + quiet * modul
        for bit in bits:
            if bit == "1":
                c.create_rectangle(x, 12, x + modul, 72, fill="#000", outline="")
            x += modul
        c.create_text(170, 84, text=et["barkod"], font=("Consolas", 10))
        c.create_text(170, 106, text=(et.get("stok_adi") or "")[:40], font=("Segoe UI", 10, "bold"))
        if self.sablon_secim.current() <= 0:
            c.create_text(
                170, 128, text=f"{et.get('birim') or 'Adet'}    {_para(et.get('fiyat') or 0)}", font=("Segoe UI", 9)
            )

    def yazdir(self):
        try:
            adet = int(str(self.adet.get()).strip())
        except ValueError:
            adet = 0
        if adet < 1:
            messagebox.showwarning("Etiket", "Etiket adedi en az 1 olmalıdır.", parent=self)
            return
        if self.sablon_secim.current() > 0:
            from etiket_tasarimci_ui import sablon_pdf_ac

            kimlik = self._sablon_secenek[self.sablon_secim.current()][0]
            yol, atlanan, sablon = sablon_pdf_ac(kimlik, [self.secili()], [adet])
            if atlanan:
                messagebox.showwarning("Atlanan", "\n".join(atlanan), parent=self)
            if not yol:
                return
            self.yazdirildi = True
            messagebox.showinfo(
                "Yazdırma",
                f"{adet} etiket — {sablon.en_mm:g}×{sablon.boy_mm:g} mm PDF.",
                parent=self,
            )
            self.destroy()
            return
        _dosya, en, boy = etiket_dosyasi_ac([self.secili()], adet)
        self.yazdirildi = True
        messagebox.showinfo(
            "Yazdırma",
            f"{adet} etiket — {en:g}×{boy:g} mm\n"
            "Tarayıcıda yazdırma önizlemesi açıldı; «Yazdır» ile basın.",
            parent=self,
        )
        self.destroy()


def stok_etiket_yazdir(parent, stok) -> None:
    """Kayıtlı stok için etiket: geçerli barkod yoksa nedeni söyler, varsa seçim/adet/önizleme açar."""
    kayitlar = etiket_kayitlari([StokService.stok_getir(stok.id)])
    gecerli = [k for k in kayitlar if etiket_barkod_durumu(k["barkod"]) is None]
    if not gecerli:
        neden = (
            etiket_barkod_durumu(kayitlar[0]["barkod"]) if kayitlar else etiket_barkod_durumu("")
        )
        messagebox.showwarning("Etiket Yazdır", f"Etiket basılamaz: {neden}", parent=parent)
        return
    parent.wait_window(EtiketYazdirDialog(parent, gecerli))


def stok_barkod_basimi_goster(app):
    StokBarkodBasimSayfasi(app)
