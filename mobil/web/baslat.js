"use strict";
const K = {stream: null, aktif: false, fn: null, flash: false, timer: null, mesgul: false, gorulen: new Map(), no: 0};

let zxingP;
function zxingYukle() {
  if (!zxingP) zxingP = new Promise((ok, no) => {
    const s = document.createElement("script");
    s.src = "/zxing.min.js";
    s.onload = () => ok(window.ZXing);
    s.onerror = () => { zxingP = null; no(new Error("Barkod okuyucu yüklenemedi.")); };
    document.head.append(s);
  });
  return zxingP;
}

async function cozucuOlustur(qr = false) {
  if ("BarcodeDetector" in window) {
    try {
      const destek = await window.BarcodeDetector.getSupportedFormats();
      const istenen = qr ? ["qr_code"] : ["ean_13", "ean_8", "code_128"];
      if (istenen.every(f => destek.includes(f))) {
        const d = new window.BarcodeDetector({formats: istenen});
        return async video => {
          const r = await d.detect(video);
          return r.length ? String(r[0].rawValue) : null;
        };
      }
    } catch (_) {}
  }
  const Z = await zxingYukle();
  const hints = new Map();
  hints.set(Z.DecodeHintType.POSSIBLE_FORMATS, qr ? [Z.BarcodeFormat.QR_CODE] :
    [Z.BarcodeFormat.EAN_13, Z.BarcodeFormat.EAN_8, Z.BarcodeFormat.CODE_128]);
  hints.set(Z.DecodeHintType.TRY_HARDER, true);
  const reader = new Z.MultiFormatReader();
  reader.setHints(hints);
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", {willReadFrequently: true});
  return async video => {
    const w = video.videoWidth, h = video.videoHeight;
    if (!w || !h) return null;
    const olcek = Math.min(1, 1280 / w);
    canvas.width = Math.round(w * olcek); canvas.height = Math.round(h * olcek);
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    try {
      const kaynak = new Z.HTMLCanvasElementLuminanceSource(canvas);
      const bitmap = new Z.BinaryBitmap(new Z.HybridBinarizer(kaynak));
      return String(reader.decode(bitmap).getText());
    } catch (_) {
      return null;
    } finally {
      reader.reset();
    }
  };
}

function basariSinyali() {
  try { if (navigator.vibrate) navigator.vibrate(80); } catch (_) {}
  try {
    const A = window.AudioContext || window.webkitAudioContext;
    if (A) {
      if (!K.audio) K.audio = new A();
      const o = K.audio.createOscillator(), g = K.audio.createGain();
      o.frequency.value = 1050; g.gain.value = 0.06;
      o.connect(g); g.connect(K.audio.destination);
      o.start(); o.stop(K.audio.currentTime + 0.09);
    }
  } catch (_) {}
}
function barkodYok(r, kod) {
  const m = r.mesaj || `Barkod bulunamadı: ${kod}`;
  if ($("kamera").open) $("kameraMesaj").textContent = m;
  else bildir(m);
  return false;
}
async function kameraSonucu(kod, manuel = false) {
  if (K.mesgul) return;
  const simdi = Date.now();
  const onceki = K.gorulen.get(kod);
  K.gorulen.set(kod, simdi);
  if (!manuel && onceki && simdi - onceki < 1800) return;
  K.mesgul = true;
  try {
    const fn = K.fn;
    if (!fn) return;
    const r = await fn(kod);
    if (r !== false && r !== undefined) {
      basariSinyali();
      if ($("kamera").open) $("kameraMesaj").textContent = typeof r === "string" ? "Eklendi: " + r : "Okundu: " + kod;
    }
  } catch (e) {
    if ($("kamera").open) $("kameraMesaj").textContent = e.message;
    else bildir(e.message);
  } finally {
    K.gorulen.set(kod, Date.now());
    K.mesgul = false;
  }
}
async function kameraAc(fn, qr = false) {
  kameraKapat();
  const no = ++K.no;
  K.fn = fn; K.aktif = true; K.gorulen.clear(); K.flash = false;
  $("kameraMesaj").textContent = "Kamera açılıyor…";
  $("kameraKod").value = "";
  $("kamera").showModal();
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia)
      throw new Error("Bu bağlantıda kamera kullanılamıyor.");
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: false, video: {facingMode: {ideal: "environment"}, width: {ideal: 1280}, height: {ideal: 720}}
    });
    if (!K.aktif || no !== K.no) { stream.getTracks().forEach(t => t.stop()); return; }
    K.stream = stream;
    const video = $("video");
    video.srcObject = stream;
    await video.play();
    const coz = await cozucuOlustur(qr);
    if (!K.aktif || no !== K.no) return;
    $("kameraMesaj").textContent = qr ? "Servis etiketindeki QR kodu okutun." : "Barkodu çerçevenin içine getirin.";
    const dongu = async () => {
      if (!K.aktif || no !== K.no) return;
      try {
        if (video.readyState >= 2 && !K.mesgul) {
          const kod = await coz(video);
          if (kod && K.aktif && no === K.no) await kameraSonucu(kod);
        }
      } catch (_) {}
      if (K.aktif && no === K.no) K.timer = setTimeout(dongu, 180);
    };
    dongu();
  } catch (e) {
    if (no !== K.no) return;
    $("kameraMesaj").textContent = e.name === "NotAllowedError" ?
      "Kamera izni verilmedi. Barkodu elle yazabilir veya isimle arayabilirsiniz." :
      "Kamera açılamadı. Barkodu elle yazabilir veya isimle arayabilirsiniz.";
  }
}
function kameraKapat() {
  K.aktif = false; K.no++;
  clearTimeout(K.timer);
  if (K.stream) K.stream.getTracks().forEach(t => t.stop());
  K.stream = null; K.flash = false;
  const v = $("video");
  if (v) v.srcObject = null;
  const d = $("kamera");
  if (d && d.open) d.close();
}
$("kameraKapat").addEventListener("click", kameraKapat);
$("kamera").addEventListener("cancel", e => { e.preventDefault(); kameraKapat(); });
$("kameraAra").addEventListener("click", () => {
  kameraKapat();
  const a = $("siparisArama") || $("arama");
  if (a) a.focus();
});
$("flas").addEventListener("click", async () => {
  try {
    const track = K.stream && K.stream.getVideoTracks()[0];
    const caps = track && track.getCapabilities ? track.getCapabilities() : {};
    if (!caps.torch) {
      $("kameraMesaj").textContent = "Bu cihazda veya tarayıcıda flaş kontrolü desteklenmiyor.";
      return;
    }
    K.flash = !K.flash;
    await track.applyConstraints({advanced: [{torch: K.flash}]});
  } catch (_) { $("kameraMesaj").textContent = "Flaş açılamadı."; }
});
$("kameraForm").addEventListener("submit", e => {
  e.preventDefault();
  const kod = $("kameraKod").value.trim();
  if (kod) kameraSonucu(kod, true);
});
$("hesapBtn").addEventListener("click", () => git("hesap").catch(e => bildir(e.message)));

let yoklama = false;
async function yokla() {
  if (yoklama || !S.oturum || !S.firma || document.hidden) return;
  yoklama = true;
  const kapsam = firmaKapsami();
  try {
    const r = await api("revizyon");
    if (kapsam !== firmaKapsami()) return;
    const profil = await hamIstek("profil");
    if (kapsam !== firmaKapsami()) return;
    let kayitDegisti = false;
    if (profil.surum && profil.surum !== SURUM && !$("app").querySelector(".surum-uyari")) {
      $("app").prepend(el("div", {class: "uyari surum-uyari"}, "Mobil uygulamanın yeni sürümü var. Taslaklarınız korunacak.",
        btn("Yenile", async () => {
          await taslaklariBekle();
          if ("serviceWorker" in navigator) {
            const sw = await navigator.serviceWorker.getRegistration();
            if (sw) await sw.update();
          }
          location.reload();
        }, "tam")));
    }
    if (S.profil && profil.ortam_kimligi === S.profil.ortam_kimligi &&
        (!!profil.yazma !== !!S.profil.yazma ||
         JSON.stringify(profil.yazma_turleri || []) !== JSON.stringify(S.profil.yazma_turleri || []))) {
      const ben = await api("ben");
      if (kapsam !== firmaKapsami()) return;
      await benAyarla(ben);
      kayitDegisti = true;
    }
    const degisti = kayitDegisti || (S.rev !== null && S.rev !== r.revizyon);
    const geriGeldi = S.kesinti;
    S.rev = r.revizyon; S.kesinti = false;
    if (degisti || geriGeldi) {
      const eskiYetki = S.ben && S.ben.yetki_izi;
      const ben = await api("ben");
      await benAyarla(ben);
      if (formMu()) {
        if (eskiYetki !== ben.yetki_izi) {
          await taslaklariBekle();
          await ciz();
        } else if (!$("app").querySelector(".degisiklik-uyari")) {
          $("app").prepend(el("div", {class: "uyari degisiklik-uyari"},
            "Sunucudaki veriler güncellendi. Formdaki girdileriniz korunuyor; kaydetmeden önce güncel özeti kontrol edin."));
        }
      } else if (!$("kamera").open && !$("pencere").open) {
        const a = document.activeElement;
        if (!(a && ["INPUT", "TEXTAREA", "SELECT"].includes(a.tagName))) await ciz(true);
      }
    }
  } catch (_) {
    S.kesinti = true;
  } finally { yoklama = false; }
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    kameraKapat();
    $("gizlilik").hidden = !S.oturum;
  } else {
    $("gizlilik").hidden = true;
    yokla();
  }
});
window.addEventListener("offline", () => { S.kesinti = true; durumYaz("Çevrimdışı"); });
window.addEventListener("online", () => { S.kesinti = true; yokla(); });

async function baslat() {
  try {
    if (!window.isSecureContext || !window.crypto || !crypto.subtle) {
      $("app").replaceChildren(el("div", {class: "hata"}, "Cin Muhasebe yalnız güvenli HTTPS bağlantısıyla açılır."));
      return;
    }
    const kayitliProfil = await Depo.al("profil");
    S.profil = kayitliProfil || null;
    const eslesme = /[#&]eslestir=([^&]+)/.exec(location.hash);
    let eslesmeMesaji = null;
    try {
      const p = await hamIstek("profil");
      if (eslesme) {
        const r = await hamIstek("eslestir", {method: "POST", body: {kod: decodeURIComponent(eslesme[1])}});
        history.replaceState(null, "", location.pathname);
        if (S.profil && S.profil.ortam_kimligi !== r.ortam_kimligi) {
          throw new Error("Bu eşleştirme farklı bir ortama ait. Mevcut taslaklar korunuyor.");
        }
        S.profil = r;
        eslesmeMesaji = null;
      }
      profilDogrula(p);
      S.profil = p;
      await Depo.yaz("profil", p);
    } catch (e) {
      if (eslesme) {
        history.replaceState(null, "", location.pathname);
        eslesmeMesaji = e.message;
      } else if (e instanceof ApiHata && e.tur !== "istek") {
        eslesmeMesaji = e.message;
      }
      if (!S.profil && !eslesme) {
        $("app").replaceChildren(el("div", {class: "hata"}, e.message), btn("Tekrar dene", () => location.reload()));
        return;
      }
      if (e.message && e.message.startsWith("Sunucu ortamı")) {
        $("app").replaceChildren(el("div", {class: "hata"}, e.message));
        return;
      }
    }
    S.oturum = await Depo.gizliAl("oturum");
    if (S.oturum && S.profil) {
      S.key = await Depo.al("aktif:" + kullaniciKapsami());
      if (!S.key) { await kilitleVeCik(); return; }
      const sec = await Depo.al("secim:" + kullaniciKapsami());
      const f = (S.oturum.firmalar || []).find(x => sec && x.id === sec.firma);
      if (f) {
        try { await firmaSec(f, sec.donem); }
        catch (e) { if (S.oturum) await firmaEkrani(); }
      } else await firmaEkrani();
    } else girisEkrani(eslesmeMesaji);
    if (eslesmeMesaji && S.oturum) bildir(eslesmeMesaji);
  } catch (e) {
    girisEkrani(e.message);
  } finally {
    setInterval(yokla, 10000);
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
}
baslat();
