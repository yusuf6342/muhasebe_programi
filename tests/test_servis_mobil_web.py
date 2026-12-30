"""Mobil servis ekranları: yalıtılmış sunucu ve başsız tarayıcıyla uçtan uca akış."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARAYICI = next((p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                             r"C:\Program Files\Google\Chrome\Application\chrome.exe") if Path(p).exists()), None)

SENARYO = r"""
(async () => {
  const bekle = ms => new Promise(r => setTimeout(r, ms));
  let adim = "baslangic";
  const metin = () => document.body.innerText;
  async function bul(fn, ad) {
    adim = ad;
    for (let i = 0; i < 150; i++) { const r = fn(); if (r) return r; await bekle(100); }
    throw new Error("Bulunamadı: " + ad);
  }
  const gor = s => bul(() => metin().includes(s), s);
  async function tikla(s) {
    const b = await bul(() => [...document.querySelectorAll("button")].find(b => !b.disabled && b.innerText.trim().startsWith(s)), s);
    b.click(); await bekle(150);
  }
  function yaz(s, v, i = 0) {
    adim = s;
    const l = [...document.querySelectorAll("label")].filter(l => l.firstChild && l.firstChild.textContent.startsWith(s))[i];
    if (!l) throw new Error("Alan yok: " + s);
    const c = l.querySelector("input,select,textarea");
    c.value = c.tagName === "SELECT" && v === "*" ? c.options[1].value : v;
    c.dispatchEvent(new Event(c.tagName === "SELECT" ? "change" : "input", {bubbles: true}));
  }
  async function onay() { await tikla("Onayla ve kaydet"); await gor("Ana makineye kaydedildi."); }
  const sonuc = r => fetch("/api/v1/test-sonuc", {method: "POST", body: JSON.stringify(r)});
  try {
    window.confirm = () => true;
    await bul(() => document.querySelector("input[name=username]"), "giris");
    document.querySelector("input[name=username]").value = "test";
    document.querySelector("input[name=password]").value = "yer-tutucu";
    document.querySelector("form").requestSubmit();
    await bul(() => S.firma || (S.oturum && document.querySelector("#app button.kart")), "firma");
    if (!S.firma) document.querySelector("#app button.kart").click();
    await tikla("Arızalı Ürün / Servis Takibi");
    await gor("Kayıt bulunamadı.");
    await tikla("Yeni Kabul");
    await gor("Ürün henüz kabul edilmedi");
    await tikla("Cari kart seç");
    (await bul(() => document.querySelector("#pencere button.kart"), "cari")).click();
    await gor("Cari bağlantısını kaldır");
    yaz("Ürün sahibi", "Web Müşteri");
    yaz("Müşteriden teslim alan", "*");
    yaz("Ürün adı", "Matkap");
    yaz("Miktar", "2");
    await tikla("+ Aksesuar");
    yaz("Aksesuar", "Çanta");
    await tikla("+ Aynı müşteriden");
    yaz("Ürün adı", "Testere", 1);
    // Fotoğraf yüklemesi ilk denemede reddedilsin.
    const asil = hamIstek; let boz = true;
    hamIstek = (p, o = {}) => {
      if (boz && p === "islem/servis_ek") { boz = false; o = {...o, body: {...o.body, veri: {...o.body.veri, icerik: btoa("bozuk")}}}; }
      return asil(p, o);
    };
    await tikla("Fotoğraf ekle");
    const c = document.createElement("canvas"); c.width = 60; c.height = 40;
    const blob = await new Promise(r => c.toBlob(r, "image/png"));
    const dt = new DataTransfer(); dt.items.add(new File([blob], "a.png", {type: "image/png"}));
    const fi = document.querySelector("input[type=file]"); fi.files = dt.files; fi.dispatchEvent(new Event("change"));
    await tikla("Bu fotoğrafı kullan");
    await gor("Fotoğrafı çıkar");
    await tikla("Kabulü tamamla");
    await onay();
    await gor("fotoğraf yüklenemedi");
    await tikla("Yalnız fotoğrafı yeniden dene");
    await tikla("Yalnız fotoğrafı yeniden yükle");
    await gor("Ana makineye kaydedildi.");
    await tikla("Servis kartını aç");
    await gor("a.jpg");
    await tikla("Aç");
    await bul(() => document.querySelector("img.servis-foto")?.naturalWidth, "foto");
    $("pencere").close();

    await tikla("Servise Gönder");
    await gor("Servis / tedarikçi");
    yaz("Servis / tedarikçi", "Teknik Servis");
    yaz("Miktar", "1");
    yaz("Teslim eden firma", "*");
    document.querySelector("label.check input[type=checkbox]:not(:checked)") && [...document.querySelectorAll("label.check")]
      .find(l => l.innerText.includes("Kargo")).querySelector("input").click();
    yaz("Kargo firması", "Hızlı");
    await tikla("Servise Gönder");
    await onay();
    await tikla("Servis kartını aç");
    await tikla("Servisin Teslim Aldığını Kaydet");
    await gor("Serviste teslim alan");
    await tikla("Servisin Teslim Aldığını Kaydet");
    await onay();
    await tikla("Servis kartını aç");
    await tikla("İşlem durumu");
    await gor("fiziksel konumunu değiştirmez");
    yaz("İşlem durumu", "PARCA");
    await tikla("Kaydet");
    await tikla("Servis kartını aç");
    await gor("Parça Bekliyor");
    await tikla("Sonuç");
    await gor("Sonuç yazmak");
    yaz("Servis sonucu", "ONARILDI");
    await tikla("Kaydet");
    await tikla("Servis kartını aç");
    await tikla("Sorumlu ve Takip");
    await gor("Takip saati");
    yaz("Sorumlu personel", "*"); yaz("Takip tarihi", "2030-01-01");
    await tikla("Kaydet");
    await tikla("Servis kartını aç");
    await tikla("Müşteri İletişimi");
    await gor("Görüşme sonucu");
    yaz("Görüşülen", "Web Müşteri"); yaz("Görüşme sonucu", "Bilgi verildi"); yaz("Kaydeden personel", "*");
    await tikla("Kaydet");
    await tikla("Servis kartını aç");
    await tikla("Servisten Teslim Al");
    await gor("Serviste teslim eden");
    yaz("Teslim alan firma", "*");
    await tikla("Servisten Teslim Al");
    await onay();
    await tikla("Servis kartını aç");
    await tikla("Kontrol Sonucu Gir");
    await gor("Kontrol sonrası");
    yaz("Kontrol eden", "*"); yaz("Kontrol sonucu", "Çalışıyor");
    await tikla("Kontrol Sonucu Gir");
    await onay();
    await tikla("Servis kartını aç");
    await tikla("Müşteriye Teslim Et");
    await gor("Ürünü fiilen");
    yaz("Teslim eden firma", "*");
    await tikla("Ürün sahibi alıyor");
    // Yanıt kaybı: sunucu kaydeder, istemci yanıtı alamaz.
    let kes = true;
    hamIstek = async (p, o) => { const r = await asil(p, o); if (kes && p === "islem/servis_hareket") { kes = false; throw new ApiHata(0, "baglanti", "koptu"); } return r; };
    await tikla("Müşteriye Teslim Et");
    await tikla("Onayla ve kaydet");
    await gor("Sonucu sorgula");
    await geri();
    await gor("Bu cihazda bekleyen yerel işlemler");
    await tikla("Müşteriye Teslim Et ·");
    await tikla("Sonucu sorgula");
    await gor("Ana makineye kaydedildi.");
    await tikla("Servis kartını aç");
    await gor("Kısmen Teslim");
    const kid = S.yigin[S.yigin.length - 1].id;
    const k = await api("servis/" + kid);
    if (k.olaylar.filter(o => o.tur === "TESLIM").length !== 1) throw new Error("Teslim çoğaldı");
    await sekme("ozet");
    await git("servis");
    await gor("2 ürün satırı");
    if (document.querySelectorAll("#app button.kart").length !== 2) throw new Error("Satırlar eksik");
    await git("taslaklar");
    await gor("Servis kabulü");
    const Z = await zxingYukle();
    if (Z.BarcodeFormat.QR_CODE === undefined) throw new Error("QR yok");
    await sonuc({ok: true});
  } catch (e) { await sonuc({ok: false, adim, hata: String(e.stack || e), ekran: metin().slice(0, 1500)}); }
})();
"""


@unittest.skipUnless(TARAYICI, "Tarayıcı yok")
class ServisMobilWebTest(unittest.TestCase):
    def test_akis(self):
        with tempfile.TemporaryDirectory(prefix="cin_srv_web_", ignore_cleanup_errors=True) as d:
            env = dict(os.environ, PYTHONIOENCODING="utf-8", MUHASEBE_BAGLANTI_KIPI="yerel_sqlite",
                       MUHASEBE_DB_DIR=str(Path(d) / "test" / "veri"))
            ayar = str(Path(d) / "test" / "ayar.json")
            for komut in ([sys.executable, "-m", "mobil", "test-hazirla", "--ayar", ayar],
                          [sys.executable, str(Path(__file__).resolve()), ayar]):
                r = subprocess.run(komut, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=300)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


def calistir(ayar_yolu):
    sys.path.insert(0, str(ROOT))
    from mobil.__main__ import _firma_motorlari, ayar_oku, olustur, ortam_hazirla
    a = ayar_oku(ayar_yolu)
    ortam_hazirla(a)
    app = olustur(a)
    from sqlalchemy.orm import Session
    from database.models.personel import Personel
    from mobil import sunucu
    t = Path(ayar_yolu).parent
    pw = json.loads((t / "test_giris.json").read_text(encoding="utf-8"))["parola"]
    for _f, eng in _firma_motorlari(app):
        Personel.__table__.create(eng, checkfirst=True)
        with Session(eng) as s:
            s.add(Personel(kod="PX", ad="Mobil", soyad="Personel"))
            s.commit()
    web = t / "web"
    shutil.copytree(sunucu.WEB, web)
    (web / "sw.js").write_text("", encoding="utf-8")
    (web / "senaryo.js").write_text(SENARYO, encoding="utf-8")
    h = (web / "index.html").read_text(encoding="utf-8")
    (web / "index.html").write_text(h.replace("</body>", '<script src="/senaryo.js"></script></body>'), encoding="utf-8")
    sunucu.WEB = web
    bitti, sonuc, asil = threading.Event(), {}, app.isle

    def isle(m, yol, q, hd, body, *x):
        if yol == "/api/v1/test-sonuc":
            sonuc.update(body)
            bitti.set()
            return 200, {}
        if yol == "/api/v1/giris":
            body = {**body, "parola": pw}
        return asil(m, yol, q, hd, body, *x)
    app.isle = isle
    srv = sunucu.Sunucu(("127.0.0.1", 0), app)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    p = subprocess.Popen([TARAYICI, "--headless=new", "--disable-gpu", "--no-first-run", "--window-size=420,900",
                          f"--user-data-dir={t / 'profil'}", f"http://127.0.0.1:{srv.server_address[1]}/"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        bitti.wait(150)
    finally:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
    print(json.dumps(sonuc, ensure_ascii=False, indent=1))
    return 0 if sonuc.get("ok") else 1


if __name__ == "__main__":
    sys.exit(calistir(sys.argv[1]))
