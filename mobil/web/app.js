"use strict";
const SURUM = "1.2.1";
const $ = id => document.getElementById(id);
const S = {
  profil: null, oturum: null, firma: null, donem: null, ben: null, key: null,
  nesil: null, yigin: [], seq: 0, rev: null, son: null, baglanti: "Bağlanıyor",
  firmalar: [], urls: new Set(), gonderiliyor: new Set(), sonKullanici: null
};

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else if (k === "checked") e.checked = !!v;
    else if (k === "disabled") e.disabled = !!v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return e;
}
const btn = (ad, fn, cls = "", attrs = {}) => el("button", {
  type: "button", class: cls, ...attrs,
  onclick: async ev => {
    try { await fn(ev); } catch (e) { bildir(e.message || String(e)); }
  }
}, ad);
const kart = (...c) => el("section", {class: "kart"}, ...c);
let bildirimTimer;
function bildir(m) {
  const b = $("bildirim");
  b.replaceChildren(el("div", {}, m));
  clearTimeout(bildirimTimer);
  bildirimTimer = setTimeout(() => b.replaceChildren(), 4500);
}
function uid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2, "0")).join("");
}
function para(v, pb = "TRY") {
  if (v === null || v === undefined || v === "") return "—";
  const s = String(v);
  const neg = s.startsWith("-");
  const [a, b = ""] = s.replace(/^-/, "").split(".");
  if (!/^\d+$/.test(a)) return s;
  let kesir = b.replace(/0+$/, "");
  if (kesir.length < 2) kesir = (b + "00").slice(0, 2);
  return (neg ? "-" : "") + a.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + "," + kesir + " " + (pb === "TRY" || !pb ? "₺" : pb);
}
function miktar(v) {
  if (v === null || v === undefined || v === "") return "—";
  const s = String(v);
  if (!/^-?\d+(\.\d+)?$/.test(s)) return s;
  const [a, b] = s.split(".");
  const k = (b || "").replace(/0+$/, "");
  return a.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + (k ? "," + k : "");
}
function girisMetni(v) {
  return v === null || v === undefined ? "" : miktar(v).replace(/\./g, "");
}
function ondalik(v, ad = "Tutar") {
  let s = String(v ?? "").trim().replace(/\s/g, "");
  if (!s) throw new Error(ad + " girin.");
  if (s.includes(",")) {
    if (!/^-?(\d{1,3}(\.\d{3})+|\d+),\d+$/.test(s)) throw new Error(ad + " geçersiz.");
    s = s.replace(/\./g, "").replace(",", ".");
  } else if (/^-?\d{1,3}(\.\d{3})+$/.test(s)) {
    s = s.replace(/\./g, "");
  }
  if (!/^-?\d+(\.\d+)?$/.test(s)) throw new Error(ad + " geçersiz.");
  return s;
}
// Sabit ölçekli tam sayılar; parasal karşılaştırmalarda kayan nokta kullanılmaz.
function sabit(v, olcek = 6) {
  let s = String(v ?? "0");
  if (!s) s = "0";
  const neg = s.startsWith("-");
  if (neg) s = s.slice(1);
  const [a, b = ""] = s.split(".");
  const n = BigInt(a || "0") * (10n ** BigInt(olcek)) + BigInt((b + "0".repeat(olcek)).slice(0, olcek) || "0");
  return neg ? -n : n;
}
function cozSabit(n, olcek = 6) {
  const neg = n < 0n;
  if (neg) n = -n;
  const p = 10n ** BigInt(olcek);
  return (neg ? "-" : "") + (n / p).toString() + (olcek ? "." + (n % p).toString().padStart(olcek, "0") : "");
}
function tarihYaz(v) {
  if (!v) return "—";
  const s = String(v);
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (m) return `${m[3]}.${m[2]}.${m[1]}`;
  const d = new Date(s);
  if (isNaN(d)) return s;
  return d.toLocaleString("tr-TR", {timeZone: "Europe/Istanbul"});
}
function simdiTR() {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-CA", {
    timeZone: "Europe/Istanbul", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
  }).formatToParts(new Date()).map(x => [x.type, x.value]));
  return {tarih: `${p.year}-${p.month}-${p.day}`, saat: `${p.hour}:${p.minute}:${p.second}`};
}
function bilgi(ad, deger) {
  if (deger === null || deger === undefined || deger === "") return null;
  return el("div", {class: "bilgi"}, el("span", {class: "soluk"}, ad), el("span", {}, deger));
}
function alan(ad, input) { return el("label", {}, ad, input); }
function input(value = "", attrs = {}) { return el("input", {value: value ?? "", ...attrs}); }
function secim(options, value, onchange, attrs = {}) {
  const s = el("select", {...attrs, onchange}, options.map(o => {
    const [v, ad] = Array.isArray(o) ? o : [o, o];
    return el("option", {value: String(v)}, ad);
  }));
  if (value !== null && value !== undefined) s.value = String(value);
  return s;
}
const yetki = ad => !!(S.ben && S.ben.yetkiler && S.ben.yetkiler[ad]);
const kullaniciKapsami = () => S.profil && S.oturum ? `${S.profil.ortam_kimligi}:${S.oturum.kullanici.id}` : null;
const firmaKapsami = () => `${kullaniciKapsami()}|${S.firma ? S.firma.uid : ""}`;

class ApiHata extends Error {
  constructor(status, kod, mesaj, detay, tur) {
    super(mesaj); this.status = status; this.kod = kod; this.detay = detay;
    this.tur = tur || hataTuru(status, kod);
  }
}
function hataTuru(status, kod) {
  if (status === 0 || kod === "baglanti") return "baglanti";
  if (kod === "veritabani") return "veritabani";
  if (kod === "bakim") return "bakim";
  if (status >= 500) return "sunucu";
  if (status === 401 || status === 403 || status === 429) return "dogrulama";
  return "istek";
}
function hataMesaji(status, kod, mesaj) {
  const tur = hataTuru(status, kod);
  if (tur === "veritabani") return mesaj || "Veritabanı bağlantısı kesildi. Biraz sonra tekrar deneyin.";
  if (tur === "sunucu") {
    if (kod === "pdf" && mesaj) return mesaj;
    if (!mesaj || kod === "sunucu") return `Sunucu hatası (HTTP ${status}). Ana makineye ulaşıldı ancak işlem tamamlanamadı.`;
    return mesaj;
  }
  if (tur === "dogrulama") {
    const m = mesaj || (status === 403 ? "Bu işlem için yetkiniz yok." : "Kullanıcı doğrulaması başarısız.");
    if (kod === "giris_hatali" || !mesaj) return "Kullanıcı doğrulaması başarısız: " + m;
    return m;
  }
  return mesaj || `İstek tamamlanamadı (HTTP ${status}).`;
}
function baglantiMesaji(zamanAsimi) {
  if (navigator.onLine === false) return "Bağlantı kesintisi: cihazda internet bağlantısı yok.";
  const vpn = S.profil && S.profil.vpn ? ` ${S.profil.vpn} bağlantısının açık olduğunu kontrol edin.` : "";
  if (zamanAsimi) return "Bağlantı kesintisi: ana makine zamanında yanıt vermedi." + vpn;
  return "Bağlantı kesintisi: ana makineye ulaşılamıyor." + vpn;
}
function durumYaz(d) {
  if (d) S.baglanti = d;
  const e = $("durum");
  e.hidden = !S.oturum;
  e.replaceChildren(
    el("span", {}, S.baglanti),
    el("span", {}, S.son ? "Son güncelleme: " + tarihYaz(S.son) : "Henüz veri alınmadı")
  );
}
async function hamIstek(path, {method = "GET", body, headers = {}, ikili = false} = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 20000);
  let yanit = null;
  try {
    const h = {"X-Istemci-Surum": SURUM, ...headers};
    if (body !== undefined) h["Content-Type"] = "application/json";
    const r = await fetch("/api/v1/" + path, {
      method, headers: h, body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store", credentials: "same-origin", signal: ctrl.signal
    });
    yanit = r;
    if (!r.ok) {
      let j = {};
      try { j = await r.json(); } catch (_) {}
      const e = (j && j.hata) || {};
      const kod = e.kod || (r.status >= 500 ? "sunucu" : r.status === 401 ? "oturum_gecersiz" : "istek");
      throw new ApiHata(r.status, kod, hataMesaji(r.status, kod, e.mesaj), e.detay, e.tur);
    }
    if (ikili) {
      const blob = await r.blob();
      const cd = r.headers.get("Content-Disposition") || "";
      const m = /filename\*=UTF-8''([^;]+)/.exec(cd);
      return {blob, ad: m ? decodeURIComponent(m[1]) : "belge.pdf"};
    }
    return await r.json();
  } catch (e) {
    if (e instanceof ApiHata) {
      if (e.tur === "bakim") durumYaz("Bakımda");
      else if (e.tur === "veritabani") durumYaz("Veritabanı bağlantısı yok");
      else if (e.tur === "sunucu" && e.kod !== "pdf") durumYaz("Sunucu hatası");
      throw e;
    }
    if (yanit && e instanceof SyntaxError) {
      durumYaz("Sunucu hatası");
      throw new ApiHata(502, "sunucu", "Sunucu hatası: ana makineden geçersiz yanıt alındı.");
    }
    durumYaz("Çevrimdışı");
    throw new ApiHata(0, "baglanti", baglantiMesaji(e && e.name === "AbortError"));
  } finally { clearTimeout(timer); }
}

let yenilemeP = null;
async function oturumYenile(eskiErisim) {
  if (yenilemeP) return yenilemeP;
  const calis = async () => {
    const kayitli = await Depo.gizliAl("oturum");
    if (kayitli && S.oturum && kayitli.kullanici.id === S.oturum.kullanici.id &&
        kayitli.erisim !== eskiErisim) {
      S.oturum = kayitli;
      return;
    }
    if (!S.oturum) throw new ApiHata(401, "oturum_gerekli", "Giriş yapın.");
    const r = await hamIstek("yenile", {method: "POST", body: {yenileme: S.oturum.yenileme}});
    S.oturum = {...S.oturum, erisim: r.erisim, yenileme: r.yenileme};
    await Depo.gizliYaz("oturum", S.oturum);
  };
  yenilemeP = (navigator.locks ? navigator.locks.request("cin-oturum-yenile", calis) : calis())
    .finally(() => { yenilemeP = null; });
  return yenilemeP;
}

function basliklar(baglam) {
  const b = baglam || {};
  const h = {};
  if (S.oturum) h.Authorization = "Bearer " + S.oturum.erisim;
  const firma = b.firma_id || (S.firma && S.firma.id);
  if (firma) h["X-Firma-Id"] = String(firma);
  const donem = b.donem_id || S.donem;
  if (donem) h["X-Donem-Id"] = String(donem);
  if (S.profil) h["X-Ortam"] = S.profil.ortam_kimligi;
  return h;
}

async function apiHam(path, opts = {}) {
  const kapsam = firmaKapsami();
  const h = basliklar(opts.baglam);
  let r;
  try {
    r = await hamIstek(path, {...opts, headers: h});
  } catch (e) {
    if (e.status === 401 && e.kod === "erisim_suresi") {
      try {
        await oturumYenile((h.Authorization || "").slice(7));
      } catch (y) {
        if (y.status === 401 || y.status === 403) await kilitleVeCik(y.message);
        throw y;
      }
      if (kapsam !== firmaKapsami()) throw new ApiHata(409, "kapsam", "Firma veya kullanıcı değişti.");
      r = await hamIstek(path, {...opts, headers: {...h, Authorization: "Bearer " + S.oturum.erisim}})
        .catch(async x => {
          if (x.status === 401) await kilitleVeCik(x.message);
          throw x;
        });
    } else {
      if (e.status === 401) await kilitleVeCik(e.message);
      throw e;
    }
  }
  if (kapsam !== firmaKapsami()) throw new ApiHata(409, "kapsam", "Firma veya kullanıcı değişti.");
  durumYaz("Bağlı");
  if (r && r.meta) {
    if (S.nesil && r.meta.nesil !== S.nesil) {
      await onbellekTemizle();
      bildir("Sunucu verisi geri yüklenmiş. Bekleyen işlemler yönetici mutabakatı gerektiriyor.");
    }
    S.nesil = r.meta.nesil;
    if (path !== "revizyon") S.son = r.meta.zaman;
    durumYaz();
  }
  return r;
}

async function api(path, opts = {}) {
  const kapsam = firmaKapsami();
  const donem = S.donem;
  const cacheKey = `onbellek:${kapsam}|${donem}|${path}`;
  const onbellek = !opts.method && /^(stok|cari|servis)(\/|\?|$)/.test(path) && !path.startsWith("servis/etiket");
  try {
    const r = await apiHam(path, opts);
    if (onbellek && S.key && kapsam === firmaKapsami()) {
      try {
        await Depo.yaz(cacheKey, await Depo.sifrele(S.key, {
          veri: r.veri, zaman: Date.now(), sunucu: r.meta.zaman, nesil: r.meta.nesil,
          yetki: S.ben && S.ben.yetki_izi
        }));
        await onbellekSinirla();
      } catch (_) { /* Önbellek yazılamaması güncel verinin gösterilmesini engellemez. */ }
    }
    return r.veri;
  } catch (e) {
    if (onbellek && (e.status === 0 || e.status === 503) && S.key && kapsam === firmaKapsami()) {
      const c = await Depo.al(cacheKey);
      if (c) {
        const v = await Depo.coz(S.key, c);
        if (Date.now() - v.zaman < 24 * 3600 * 1000 && kapsam === firmaKapsami()) {
          const uyari = el("div", {class: "uyari onbellek-uyari"},
            "Çevrimdışı kayıt. Son alınan veri: " + tarihYaz(v.sunucu));
          setTimeout(() => {
            if (kapsam === firmaKapsami() && !$("app").querySelector(".onbellek-uyari")) $("app").prepend(uyari);
          }, 0);
          return v.veri;
        }
        await Depo.sil(cacheKey);
      }
      throw new ApiHata(e.status, e.kod, e.message + " Bu ekran için cihazda kayıtlı veri bulunmuyor.", e.detay, e.tur);
    }
    throw e;
  }
}
const post = (path, body = {}, baglam) => apiHam(path, {method: "POST", body, baglam});
function qs(o) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o || {})) if (v !== "" && v !== null && v !== undefined) p.set(k, String(v));
  const s = p.toString();
  return s ? "?" + s : "";
}
async function onbellekTemizle(tumKullanici = false) {
  const prefix = tumKullanici ? `onbellek:${kullaniciKapsami()}|` : `onbellek:${firmaKapsami()}|`;
  for (const k of await Depo.anahtarlar()) if (String(k).startsWith(prefix)) await Depo.sil(k);
}
async function onbellekSinirla() {
  const ks = (await Depo.anahtarlar()).filter(k => String(k).startsWith("onbellek:"));
  for (const k of ks.slice(0, Math.max(0, ks.length - 80))) await Depo.sil(k);
}

async function kilitleVeCik(mesaj) {
  const id = kullaniciKapsami();
  kameraKapat();
  S.seq++;
  S.oturum = null; S.ben = null; S.key = null; S.firma = null; S.donem = null;
  S.yigin = []; S.nesil = null; S.son = null; S.rev = null;
  for (const u of S.urls) URL.revokeObjectURL(u);
  S.urls.clear();
  if ($("pencere").open) $("pencere").close();
  try {
    await Depo.sil("oturum");
    await Depo.kilitle(id);
  } finally {
    girisEkrani(mesaj);
  }
}

function ustBilgi() {
  $("firma").textContent = S.firma ? S.firma.ad : "";
  $("hesapBtn").hidden = !S.oturum;
  $("menu").hidden = !S.firma;
  const o = $("ortam");
  o.hidden = !S.profil;
  o.textContent = S.profil && S.profil.test ? "TEST ORTAMI — Canlı muhasebe verisi değildir"
    : "CANLI ORTAM" + (S.profil && !S.profil.yazma ? " — Salt okunur" : "");
  o.style.background = S.profil && !S.profil.test ? "var(--soft)" : "";
  durumYaz();
}

function girisEkrani(mesaj) {
  ustBilgi();
  $("menu").hidden = true;
  const ad = input("", {autocomplete: "username", autocapitalize: "none", required: true, name: "username"});
  const pw = input("", {type: "password", autocomplete: "current-password", required: true, name: "password"});
  const otp = input("", {inputmode: "numeric", autocomplete: "one-time-code", maxlength: 6});
  const otpAlan = alan("Doğrulama kodu", otp);
  otpAlan.hidden = true;
  const hata = el("div", {class: "hata", hidden: !mesaj}, mesaj || "");
  const gonder = el("button", {type: "submit", class: "ana tam"}, "Giriş yap");
  const baglanti = el("p", {class: "kucuk soluk"},
    `${S.profil && S.profil.test ? "Test" : "Canlı"} API: ${location.origin}`);
  const form = el("form", {class: "kart giris"}, el("h1", {}, "Giriş"), baglanti, hata,
    alan("Kullanıcı adı", ad), alan("Parola", pw), otpAlan, gonder);
  if (S.profil && S.profil.test)
    form.insertBefore(el("p", {class: "kucuk"}, "Bu test ortamında yalnız test kullanıcıları giriş yapabilir. Canlı hesaplarınız burada tanımlı değildir."), hata);
  form.addEventListener("submit", async ev => {
    ev.preventDefault();
    gonder.disabled = true; hata.hidden = true;
    try {
      if (!window.isSecureContext || !crypto.subtle) throw new Error("Güvenli HTTPS bağlantısı gerekli.");
      const profil = await hamIstek("profil");
      profilDogrula(profil);
      let cihaz = await Depo.al("cihaz");
      if (!cihaz) { cihaz = uid(); await Depo.yaz("cihaz", cihaz); }
      const r = await hamIstek("giris", {method: "POST", body: {
        kullanici_adi: ad.value.trim(), parola: pw.value,
        cihaz_id: cihaz, cihaz_ad: cihazAdi(), ...(otp.value ? {otp: otp.value.trim()} : {})
      }});
      S.profil = profil;
      S.oturum = {erisim: r.erisim, yenileme: r.yenileme, kullanici: r.kullanici, firmalar: r.firmalar};
      try {
        S.key = await Depo.kullaniciAc(kullaniciKapsami(), pw.value);
      } catch (e) {
        try { await hamIstek("cikis", {method: "POST", body: {}, headers: {Authorization: "Bearer " + r.erisim}}); } catch (_) {}
        S.oturum = null;
        throw e;
      }
      pw.value = "";
      await Depo.gizliYaz("oturum", S.oturum);
      await Depo.yaz("profil", profil);
      S.firmalar = r.firmalar;
      if (r.firmalar.length === 1) await firmaSec(r.firmalar[0]);
      else firmaEkrani();
    } catch (e) {
      if (e.kod === "otp_gerekli" || e.kod === "otp_hatali") { otpAlan.hidden = false; otp.focus(); }
      hata.textContent = e.message; hata.hidden = false;
    } finally { gonder.disabled = false; }
  });
  $("app").replaceChildren(form);
}
function cihazAdi() {
  const u = navigator.userAgent;
  return /iPhone|iPad/.test(u) ? "iPhone / iPad" : /Android/.test(u) ? "Android telefon" : "Web tarayıcısı";
}
function profilDogrula(p) {
  if (S.profil && S.profil.ortam_kimligi !== p.ortam_kimligi)
    throw new Error("Sunucu ortamı değişti. Yöneticiyle iletişime geçin.");
}

async function firmaEkrani() {
  try {
    const r = await hamIstek("firmalar", {headers: {Authorization: "Bearer " + S.oturum.erisim}});
    S.firmalar = r.firmalar;
  } catch (e) {
    if (e.status === 401 && e.kod === "erisim_suresi") {
      await oturumYenile(S.oturum.erisim);
      S.firmalar = (await hamIstek("firmalar", {headers: {Authorization: "Bearer " + S.oturum.erisim}})).firmalar;
    } else S.firmalar = S.oturum.firmalar || [];
  }
  $("app").replaceChildren(el("h1", {}, "Firma seçin"),
    ...S.firmalar.map(f => btn(f.ad, () => firmaSec(f), "kart")));
  if (S.firma) $("app").append(btn("Geri", () => ciz()));
}
async function firmaSec(f, donem = null) {
  await taslaklariBekle();
  S.seq++;
  S.firma = f; S.donem = donem; S.ben = null; S.nesil = null; S.rev = null; S.son = null;
  for (const u of S.urls) URL.revokeObjectURL(u);
  S.urls.clear();
  ustBilgi();
  try {
    const ben = await api("ben");
    await benAyarla(ben);
  } catch (e) {
    if (e.status !== 0 && e.status !== 503) throw e;
    const c = await Depo.al(`onbellek:${firmaKapsami()}|ben`);
    if (!c || !S.key) throw e;
    const v = await Depo.coz(S.key, c);
    if (Date.now() - v.zaman > 24 * 3600 * 1000) throw new Error("Çevrimdışı erişim süresi doldu. Bağlanıp giriş yapın.");
    S.ben = v.ben; S.donem = v.ben.donem_id; S.nesil = v.nesil;
  }
  await Depo.yaz("secim:" + kullaniciKapsami(), {firma: f.id, donem: S.donem});
  sekme("ozet");
}
async function benAyarla(ben) {
  const eski = S.ben && S.ben.yetki_izi;
  const onceki = await Depo.al(`onbellek:${firmaKapsami()}|ben`);
  let oncekiIz = eski;
  if (!oncekiIz && onceki && S.key) {
    try { oncekiIz = (await Depo.coz(S.key, onceki)).ben.yetki_izi; } catch (_) {}
  }
  if (oncekiIz && oncekiIz !== ben.yetki_izi) await onbellekTemizle();
  S.ben = ben;
  S.donem = ben.donem_id;
  S.profil = ben.profil;
  await Depo.yaz(`onbellek:${firmaKapsami()}|ben`,
    await Depo.sifrele(S.key, {ben, zaman: Date.now(), nesil: S.nesil}));
  ustBilgi();
}

const SEKMELER = [["ozet", "Özet", "⌂"], ["stok", "Stok", "▦"], ["cari", "Cari", "♙"],
                  ["belgeler", "Belgeler", "▤"], ["finans", "Finans", "₺"]];
function menuCiz() {
  const kok = S.yigin[0] && S.yigin[0].tur;
  $("menu").replaceChildren(...SEKMELER.map(([t, ad, ikon]) =>
    btn([el("span", {"aria-hidden": "true"}, ikon), ad], () => sekme(t), kok === t ? "aktif" : "")));
}
async function sekme(t, params = {}) {
  await taslaklariBekle();
  S.yigin = [{tur: t, ...params}];
  history.replaceState({cin: 1}, "");
  await ciz();
}
async function git(tur, params = {}) {
  await taslaklariBekle();
  S.yigin.push({tur, ...params});
  history.pushState({cin: S.yigin.length}, "");
  window.scrollTo(0, 0);
  await ciz();
}
async function geri() {
  await taslaklariBekle();
  if (S.yigin.length > 1) S.yigin.pop();
  await ciz();
}
window.addEventListener("popstate", async () => {
  if ($("kamera").open) { kameraKapat(); return; }
  if (S.firma && S.yigin.length > 1) await geri();
});

async function ciz(koru = false) {
  if (!S.firma || !S.oturum) return;
  const v = S.yigin[S.yigin.length - 1];
  if (!v) return;
  const seq = ++S.seq;
  const y = window.scrollY;
  menuCiz();
  const kok = el("div");
  const aktif = () => seq === S.seq;
  if (S.yigin.length > 1) kok.append(btn("‹ Geri", geri, "", {style: null}));
  if (!koru) $("app").replaceChildren(el("div", {class: "bos"}, "Yükleniyor…"));
  try {
    const fn = EKRAN[v.tur];
    if (!fn) throw new Error("Ekran bulunamadı.");
    await fn(kok, v, aktif);
    if (!aktif()) return;
    $("app").replaceChildren(...kok.childNodes);
    if (koru) window.scrollTo(0, y);
    resimleriYukle(seq);
  } catch (e) {
    if (!aktif()) return;
    if (koru && (e.status === 0 || e.status === 503)) { bildir(e.message); return; }
    kok.append(el("div", {class: "hata"}, e.message), btn("Tekrar dene", () => ciz()));
    $("app").replaceChildren(...kok.childNodes);
  }
}
function formMu() {
  const v = S.yigin[S.yigin.length - 1];
  return v && (v.tur === "siparisForm" || v.tur === "tahsilatForm" || v.tur === "altiForm" || v.tur === "servisForm");
}

const EKRAN = {};
function resim(u, buyuk = false) {
  const d = el("div", {class: "resim" + (buyuk ? " buyuk" : "")}, u.resim ? "" : "Görsel yok");
  if (u.resim) d.dataset.resim = String(u.id);
  return d;
}
async function resimleriYukle(seq) {
  for (const d of document.querySelectorAll("[data-resim]")) {
    if (seq !== S.seq) return;
    try {
      const r = await apiHam(`stok/${d.dataset.resim}/resim`, {ikili: true});
      if (seq !== S.seq) return;
      const u = URL.createObjectURL(r.blob);
      S.urls.add(u);
      d.replaceChildren(el("img", {src: u, alt: "", class: d.className}));
    } catch (_) { d.textContent = "Görsel yok"; }
  }
}

EKRAN.ozet = async (kok, v, aktif) => {
  const o = await api("ozet" + qs({tarih: v.tarih || ""}));
  if (!aktif()) return;
  kok.append(el("h1", {}, "Özet"));
  if (Object.keys(ALTI).some(islemYetkili)) kok.append(btn("Yeni İşlem", yeniIslemMenusu, "ana tam"));
  if (servisYetki("gor")) kok.append(btn("Arızalı Ürün / Servis Takibi", () => git("servis"), "koyu tam"));
  const gun = input(o.tarih, {type: "date", onchange: e => { v.tarih = e.target.value; ciz(); }});
  kok.append(alan("Gün", gun));
  const g = el("div", {class: "izgara"});
  const ozetKart = (ad, deger, alt, fn) => el("button", {type: "button", class: "kart", onclick: fn},
    el("div", {class: "soluk"}, ad), el("div", {class: "tutar"}, deger), el("div", {class: "kucuk soluk"}, alt));
  if (o.satis) g.append(ozetKart("Günlük satış", para(o.satis.tutar), o.satis.adet + " fatura",
    () => git("belgeler", {alt: "satis", bas: o.tarih, son: o.tarih, kesin: "1"})));
  if (o.tahsilat) g.append(ozetKart("Günlük tahsilat", para(o.tahsilat.tutar), o.tahsilat.adet + " tahsilat",
    () => git("tahsilatlar", {bas: o.tarih, son: o.tarih, kesin: "1", gunluk: true})));
  if (o.siparis) g.append(ozetKart("Bekleyen siparişler", String(o.siparis.adet), "Bekleyen ve kısmen teslim edilen",
    () => git("belgeler", {alt: "siparis", durum: "acik"})));
  if (o.odemeler) g.append(ozetKart("Yaklaşan ödemeler", String(o.odemeler.adet), "Önümüzdeki 30 gün",
    () => git("odemeler")));
  kok.append(g);
  const taslak = (await taslakListesi()).filter(t => t.durum !== "kaydedildi");
  if (taslak.length) kok.append(btn(`Taslaklar ve bekleyen işlemler (${taslak.length})`, () => git("taslaklar"), "tam"));
  if (o.siparis && o.siparis.kayitlar.length) {
    kok.append(el("h2", {}, "Bekleyen siparişler"), ...o.siparis.kayitlar.map(belgeKart));
  }
  if (o.odemeler && o.odemeler.kayitlar.length) {
    kok.append(el("h2", {}, "Yaklaşan ödemeler"), ...o.odemeler.kayitlar.map(x =>
      el("button", {class: "kart", type: "button", onclick: () => git("fatura", {alt: "alis", id: x.id})},
        el("div", {class: "arasi"}, el("div", {}, el("h3", {}, x.cari), el("div", {class: "kucuk"}, x.belge_no + " · Vade " + tarihYaz(x.vade_tarihi))),
          el("strong", {}, para(x.tutar))))));
  }
};

function liste(kok, v, aktif, path, cizKart, opts = {}) {
  const filtre = v.filtre || (v.filtre = {
    q: v.q || "", bas: v.bas || "", son: v.son || "", ...(v.ek || {})
  });
  const sonuclar = el("div");
  const daha = el("div");
  let sayfa = 0, istek = 0, timer;
  const gorulen = new Set();
  const ara = input(filtre.q, {type: "search", placeholder: opts.placeholder || "Ara", "aria-label": "Ara", id: "arama"});
  async function yukle(sifirla = false) {
    const n = ++istek;
    if (sifirla) { sayfa = 0; gorulen.clear(); sonuclar.replaceChildren(); }
    try {
      const r = await api(path + qs({...filtre, ...(opts.sabit || {}), sayfa: sayfa + 1, adet: 20}));
      if (!aktif() || n !== istek) return;
      sayfa++;
      if (opts.ekVeri) opts.ekVeri(r, sayfa);
      for (const x of r.kayitlar || []) {
        const id = String(x.satir_kimligi || x.id);
        if (gorulen.has(id)) continue;
        gorulen.add(id);
        sonuclar.append(cizKart(x));
      }
      if (!gorulen.size) sonuclar.replaceChildren(el("div", {class: "bos"}, "Kayıt bulunamadı."));
      daha.replaceChildren(r.devam ? btn("Daha fazla göster", () => yukle(false), "tam") : "");
      resimleriYukle(S.seq);
    } catch (e) {
      if (!aktif() || n !== istek) return;
      daha.replaceChildren(el("div", {class: "hata"}, e.message), btn("Tekrar dene", () => yukle(sayfa === 0)));
    }
  }
  ara.addEventListener("input", () => {
    filtre.q = ara.value;
    clearTimeout(timer);
    timer = setTimeout(() => yukle(true), 300);
  });
  const bas = input(filtre.bas, {type: "date"});
  const son = input(filtre.son, {type: "date"});
  const det = el("details", {class: "filtre", open: !!(filtre.bas || filtre.son)},
    el("summary", {}, opts.tarihAdi || "Tarih aralığı"),
    el("div", {class: "izgara"}, alan("Başlangıç", bas), alan("Bitiş", son)),
    el("div", {class: "satir"},
      btn("Filtrele", () => {
        if (bas.value && son.value && bas.value > son.value) throw new Error("Başlangıç tarihi bitişten sonra olamaz.");
        filtre.bas = bas.value; filtre.son = son.value; return yukle(true);
      }),
      btn("Temizle", () => { bas.value = son.value = filtre.bas = filtre.son = ""; return yukle(true); })));
  const ust = el("div", {class: "satir"}, el("div", {class: "buyu"}, ara));
  if (opts.kamera) ust.append(btn("Kamera ile okut", () => kameraAc(async kod => {
    const r = await api("barkod" + qs({kod}));
    if (!r.urunler.length) return barkodYok(r, kod);
    kameraKapat();
    if (r.urunler.length === 1) await git("stokDetay", {id: r.urunler[0].id, birim: r.urunler[0].okunan_birim});
    else urunSecimi(r.urunler, u => git("stokDetay", {id: u.id, birim: u.okunan_birim}));
    return true;
  }), "ana"));
  kok.append(ust);
  if (opts.ekFiltre) kok.append(opts.ekFiltre(filtre, () => yukle(true)));
  kok.append(det, sonuclar, daha);
  return yukle(true);
}
function cipler(options, value, change) {
  const d = el("div", {class: "sekmeler"});
  for (const [v, ad] of options) {
    d.append(btn(ad, () => {
      for (const b of d.children) b.classList.remove("aktif");
      d.children[options.findIndex(o => o[0] === v)].classList.add("aktif");
      return change(v);
    }, value === v ? "aktif" : ""));
  }
  return d;
}

EKRAN.stok = async (kok, v, aktif) => {
  kok.append(el("h1", {}, "Stok"));
  const manuel = input("", {placeholder: "Barkodu elle yazın", autocomplete: "off", "aria-label": "Elle barkod"});
  const barkodDetay = el("details", {class: "filtre"}, el("summary", {}, "Elle barkod gir"),
    el("div", {class: "satir"}, el("div", {class: "buyu"}, manuel), btn("Bul", async () => {
      const kod = manuel.value.trim();
      if (!kod) return;
      const r = await api("barkod" + qs({kod}));
      if (!r.urunler.length) {
        bildir(r.mesaj || "Barkod bulunamadı.");
        const a = $("arama"); if (a) a.focus();
        return;
      }
      if (r.urunler.length === 1) await git("stokDetay", {id: r.urunler[0].id, birim: r.urunler[0].okunan_birim});
      else urunSecimi(r.urunler, u => git("stokDetay", {id: u.id, birim: u.okunan_birim}));
    })));
  kok.append(barkodDetay);
  await liste(kok, v, aktif, "stok", u => el("button", {
    type: "button", class: "kart", onclick: () => git("stokDetay", {id: u.id})
  }, el("div", {class: "urun"}, resim(u), el("div", {class: "buyu"},
    el("h3", {}, u.ad), el("div", {class: "kucuk soluk"}, u.kod),
    el("div", {class: "arasi"}, el("span", {}, `${miktar(u.miktar)} ${u.birim}`),
      "fiyat" in u ? el("strong", {}, para(u.fiyat, u.para_birimi)) : null)))), {
    kamera: true, placeholder: "Ürün adı, kodu veya barkod", tarihAdi: "Kart açılış tarihi",
    ekFiltre: (f, yenile) => secim([["", "Tüm depolar"], ...S.ben.depolar.map(d => [d.id, d.ad])],
      f.depo_id || "", e => { f.depo_id = e.target.value; yenile(); }, {"aria-label": "Depo"})
  });
};

EKRAN.stokDetay = async (kok, v, aktif) => {
  const u = await api(`stok/${v.id}` + qs({depo_id: v.depo_id || ""}));
  if (!aktif()) return;
  const b = u.birimler.find(x => x.birim === v.birim) || u.birimler[0] || {};
  kok.append(el("h1", {}, u.ad), kart(u.resim ? resim(u, true) : null,
    bilgi("Stok kodu", u.kod), bilgi("Barkod", u.barkod),
    el("div", {class: "tutar"}, `${miktar(u.miktar)} ${u.birim}`),
    "fiyat" in b ? el("div", {}, el("div", {class: "orta"}, `${para(b.fiyat, b.para_birimi)} / ${b.birim}`),
      el("div", {class: "kucuk soluk"}, "KDV hariç satış fiyatı · KDV %" + miktar(u.kdv_orani))) : null,
    !u.aktif ? el("span", {class: "etiket"}, "Pasif") : null));
  kok.append(el("h2", {}, "Depolar"), kart(u.depolar.length ?
    u.depolar.map(d => bilgi(d.depo, `${miktar(d.miktar)} ${u.birim}`)) : el("div", {class: "soluk"}, "Stok bulunmuyor.")));
  kok.append(el("h2", {}, "Birimler"), kart(u.birimler.map(x =>
    bilgi(`${x.birim} (${miktar(x.carpan)} ${u.birim})`,
      "fiyat" in x ? para(x.fiyat, x.para_birimi) : (x.barkod || "—")))));
  if ("maliyet" in u) kok.append(kart(el("h3", {}, "Maliyet"),
    bilgi("Birim maliyet", u.maliyet === null ? u.maliyet_durumu : para(u.maliyet)),
    "maliyet_toplami" in u ? bilgi("Toplam maliyet", para(u.maliyet_toplami)) : null));
};

function telefonTemizle(t) {
  let s = String(t || "").replace(/[^\d+]/g, "");
  if (s.startsWith("+")) return s.slice(1);
  if (s.startsWith("00")) return s.slice(2);
  if (s.startsWith("0")) return "90" + s.slice(1);
  if (s.length === 10) return "90" + s;
  return s;
}
EKRAN.cari = async (kok, v, aktif) => {
  kok.append(el("h1", {}, "Cari"));
  await liste(kok, v, aktif, "cari", c => el("button", {
    type: "button", class: "kart", onclick: () => git("cariDetay", {id: c.id})
  }, el("div", {class: "arasi"}, el("div", {class: "buyu"}, el("h3", {}, c.unvan),
    el("div", {class: "kucuk soluk"}, `${c.cari_kodu} · ${c.cari_turu || ""}`)),
    el("div", {}, el("div", {class: "orta"}, para(c.bakiye, c.para_birimi)), el("div", {class: "kucuk soluk"}, c.yon)))), {
    placeholder: "Cari adı, kodu veya telefon", tarihAdi: "Kart açılış tarihi",
    ekFiltre: (f, yenile) => cipler([["", "Tümü"], ["musteri", "Müşteriler"], ["tedarikci", "Tedarikçiler"]],
      f.tur || "", x => { f.tur = x; return yenile(); })
  });
};

function hareketKart(h, finans = false) {
  return kart(el("div", {class: "arasi"},
    el("div", {class: "buyu"}, el("strong", {}, finans ? (h.hareket_turu || "Hareket") : (h.tur || h.aciklama || "Hareket")),
      el("div", {class: "kucuk"}, h.belge_no || ""),
      el("div", {class: "kucuk soluk"}, tarihYaz(h.tarih) + (h.islem_saati ? " " + h.islem_saati : "")),
      h.aciklama && (finans || h.aciklama !== h.tur) ? el("div", {class: "kucuk"}, h.aciklama) : null),
    el("div", {}, finans ? el("strong", {}, para(h.tutar, h.para_birimi)) :
      [sabit(h.borc) !== 0n ? el("div", {}, "Borç ", para(h.borc)) : null,
       sabit(h.alacak) !== 0n ? el("div", {}, "Alacak ", para(h.alacak)) : null,
       h.bakiye != null ? el("div", {class: "kucuk soluk"}, "Bakiye ", para(h.bakiye)) : null])));
}

EKRAN.cariDetay = async (kok, v, aktif) => {
  const c = await api(`cari/${v.id}`);
  if (!aktif()) return;
  kok.append(el("h1", {}, c.unvan), kart(
    el("div", {class: "soluk"}, c.yon), el("div", {class: "tutar"}, para(c.bakiye, c.para_birimi)),
    bilgi("Vadesi geçen", para(c.vadesi_gecen)), bilgi("Cari kodu", c.cari_kodu),
    bilgi("Telefon", c.telefon), bilgi("Adres", [c.adres, c.ilce, c.il].filter(Boolean).join(", "))));
  const islemler = el("div", {class: "satir"});
  if (c.telefon) islemler.append(el("a", {class: "dugme", href: "tel:" + c.telefon.replace(/[^\d+]/g, "")}, "Ara"));
  const wa = telefonTemizle(c.whatsapp || c.telefon);
  if (wa) islemler.append(el("a", {class: "dugme", href: "https://wa.me/" + wa, target: "_blank", rel: "noopener noreferrer"}, "WhatsApp"));
  if (yetki("pdf")) islemler.append(btn("Ekstre paylaş", () => pdfAc("ekstre", c.id, v.filtre || {})));
  if (c.aktif) islemler.append(...yeniIslemDugmeleri(c));
  kok.append(islemler, el("h2", {}, "Son hareketler"));
  await liste(kok, v, aktif, `cari/${c.id}/hareketler`, h => hareketKart(h), {placeholder: "Hareketlerde ara"});
};

function belgeKart(b) {
  if (b.tur === "gunluk_tahsilat") {
    return el("div", {class: "kart arasi"},
      el("div", {class: "buyu"}, el("h3", {}, b.cari || b.belge_no),
        el("div", {class: "kucuk"}, b.belge_no), el("div", {class: "kucuk soluk"}, tarihYaz(b.tarih))),
      el("div", {}, el("div", {class: "orta"}, para(b.tutar, b.para_birimi)),
        el("span", {class: "etiket"}, b.durum || "")));
  }
  return el("button", {type: "button", class: "kart", onclick: () => {
    belgeAc(b.tur, b.id);
  }}, el("div", {class: "arasi"}, el("div", {class: "buyu"},
    el("h3", {}, b.cari || b.belge_no), el("div", {class: "kucuk"}, b.makbuz_no || b.belge_no),
    el("div", {class: "kucuk soluk"}, tarihYaz(b.tarih)),
    b.acik_tutar != null ? el("div", {class: "kucuk"}, `${b.tur === "alis" ? "Ödenen" : "Tahsil edilen"}: ${para(b.odenen)} · Açık: ${para(b.acik_tutar)}`) : null,
    b.tur === "alis_siparis" ? el("div", {class: "kucuk"}, `Teslim alınan: ${miktar(b.teslim_miktari)} · Sipariş: ${miktar(b.siparis_miktari)}`) : null),
    el("div", {}, "tutar" in b ? el("div", {class: "orta"}, para(b.tutar, b.tutar_para_birimi || b.para_birimi)) : null,
      el("span", {class: "etiket"}, b.ilerleme || b.durum || ""))));
}

EKRAN.belgeler = async (kok, v, aktif) => {
  kok.append(el("h1", {}, "Belgeler"));
  const opts = [];
  if (yetki("satis")) opts.push(["siparis", "Satış Siparişleri"], ["satis", "Satış Faturaları"]);
  if (yetki("alis_siparis")) opts.push(["alis_siparis", "Alış Siparişleri"]);
  if (yetki("alis")) opts.push(["alis", "Alış Faturaları"]);
  if (!opts.length) { kok.append(el("div", {class: "bos"}, "Belge görüntüleme yetkiniz yok.")); return; }
  if (!opts.some(o => o[0] === v.alt)) v.alt = opts[0][0];
  kok.append(cipler(opts, v.alt, x => {
    v.alt = x; delete v.filtre; delete v.ek; delete v.durum; delete v.kesin;
    return ciz();
  }));
  const tur = {siparis: "siparis", satis: "satis_fatura", alis_siparis: "alis_siparis", alis: "alis_fatura"}[v.alt];
  kok.append(el("h2", {}, ALTI[tur].liste), altiListeDugmeleri(tur));
  if (!v.filtre) v.ek = {...(v.durum ? {durum: v.durum} : {}), ...(v.kesin ? {kesin: v.kesin} : {})};
  const path = v.alt === "siparis" ? "siparis" : v.alt === "alis_siparis" ? "alis-siparis" : "fatura/" + v.alt;
  await liste(kok, v, aktif, path, belgeKart, {
    placeholder: "Cari veya belge numarası", ekFiltre: altiFiltre(tur)
  });
};

function toplamlar(t, pb) {
  if (!t) return null;
  return kart(bilgi("Ara toplam / matrah", para(t.ara_toplam ?? t.matrah, pb)),
    t.iskonto !== undefined ? bilgi("İskonto", para(t.iskonto, pb)) : null,
    bilgi("KDV", para(t.kdv, pb)),
    el("div", {class: "arasi"}, el("strong", {}, "Genel toplam"), el("strong", {class: "orta"}, para(t.genel_toplam, pb))));
}
function pdfDugmeleri(tur, id) {
  if (!yetki("pdf")) return null;
  return el("div", {class: "satir"}, btn("PDF görüntüle", () => pdfAc(tur, id)),
    btn("PDF paylaş", () => pdfAc(tur, id, {}, true), "ana"));
}

EKRAN.fatura = async (kok, v, aktif) => {
  const f = await api(`fatura/${v.alt}/${v.id}`);
  if (!aktif()) return;
  kok.append(el("h1", {}, f.belge_no), v.mesaj ? el("div", {class: "uyari"}, v.mesaj) : "", kart(
    bilgi("Tür", v.alt === "satis" ? "Satış faturası" : "Alış faturası"),
    bilgi("Cari", f.cari), bilgi("Tarih", tarihYaz(f.tarih)), bilgi("Vade", tarihYaz(f.vade_tarihi)),
    bilgi("Tedarikçi fatura no", f.tedarikci_fatura_no), bilgi("Durum", f.durum), bilgi("Depo", f.depo),
    bilgi("Para birimi", f.para_birimi),
    f.para_birimi !== "TRY" ? bilgi("Kur", `${miktar(f.kur)} · ${tarihYaz(f.kur_tarihi)} · ${f.kur_kaynagi || "Kaynak belirtilmemiş"}`) : null,
    bilgi("Not", f.aciklama)));
  kok.append(el("h2", {}, "Satırlar"), ...f.satirlar.map(r => kart(el("h3", {}, r.urun_adi),
    el("div", {}, `${miktar(r.miktar)} ${r.birim}`),
    "birim_fiyat" in r ? el("div", {class: "arasi"},
      el("span", {class: "kucuk"}, `${para(r.birim_fiyat, f.para_birimi)} · İskonto %${miktar(r.iskonto_orani || 0)} · KDV %${miktar(r.kdv_orani || 0)}`),
      el("strong", {}, para(r.toplam, f.para_birimi))) : null)));
  if (f.toplamlar) kok.append(toplamlar(f.toplamlar, "TRY"));
  kok.append(pdfDugmeleri(v.alt, f.id) || "");
  altiFaturaEkleri(kok, f, v.alt);
  if (v.alt === "satis" && islemYetkili("tahsilat")) {
    const bekleyen = await faturaTahsilatTaslagi(f.id);
    if (!aktif()) return;
    if (bekleyen) kok.append(btn(kilitli(bekleyen) ? "Bekleyen tahsilatın sonucunu aç" : "Tahsilat taslağına devam et",
      () => git("altiForm", {id: bekleyen.id}), "koyu tam"));
    else if (f.tahsilata_uygun) kok.append(btn("Tahsilat Al", () => faturaTahsilati(f.id), "koyu tam"));
    else if (f.acik_kalemler && f.acik_kalemler.length)
      kok.append(el("div", {class: "kucuk soluk"}, "Mobil tahsilat makbuzu yalnız TRY faturalar için kullanılabilir."));
  }
};

EKRAN.siparisDetay = async (kok, v, aktif) => {
  const s = await api(`siparis/${v.id}`);
  if (!aktif()) return;
  kok.append(el("h1", {}, s.belge_no), kart(
    bilgi("Cari", s.cari), bilgi("Tarih", tarihYaz(s.tarih)), bilgi("Durum", s.durum),
    bilgi("İlerleme", s.ilerleme), bilgi("Depo", s.depo), bilgi("Teslimat adresi", s.teslimat_adresi),
    bilgi("Teslimat türü", s.teslim_sekli), bilgi("Planlanan teslim", tarihYaz(s.termin_tarihi)),
    s.para_birimi !== "TRY" ? bilgi("Kur", `${miktar(s.kur)} ${s.para_birimi}`) : null,
    bilgi("Not", s.aciklama)));
  kok.append(el("h2", {}, "Satırlar"), ...s.satirlar.map(r => kart(el("h3", {}, r.urun_adi),
    bilgi("Sipariş", `${miktar(r.miktar)} ${r.birim}`),
    bilgi("Teslim edilen", `${miktar(r.teslim_edilen)} ${r.birim}`),
    bilgi("Kalan", `${miktar(r.kalan)} ${r.birim}`),
    "birim_fiyat" in r ? bilgi(`${para(r.birim_fiyat, s.para_birimi)} · İskonto %${miktar(r.iskonto)}`, para(r.toplam, s.para_birimi)) : null)));
  if (s.toplamlar) kok.append(toplamlar(s.toplamlar, s.para_birimi));
  kok.append(pdfDugmeleri("siparis", s.id) || "");
  if (islemYetkili("satis_fatura") && !["TASLAK", "İPTAL", "IPTAL"].includes(s.durum) &&
      s.satirlar.some(r => sabit(r.miktar) > sabit(r.faturalanan || "0")))
    kok.append(btn("Fatura Oluştur", () => kaynaktanFatura("siparis", s.id), "ana tam"));
  if (s.duzenlenebilir && islemYetkili("siparis")) kok.append(btn("Siparişi düzenle", () => altiDuzenle("siparis", s), "tam"));
  if (s.durum === "TASLAK" && islemAcik("siparis"))
    kok.append(btn("Siparişi onayla", () => altiOnayla("siparis", s), "koyu tam"));
};

EKRAN.finans = async (kok, v, aktif) => {
  kok.append(el("h1", {}, "Finans"));
  for (const tur of ["tahsilat", "odeme"]) {
    if (yetki("finans") || yetki(tur)) kok.append(kart(el("h3", {}, ALTI[tur].liste),
      el("div", {class: "satir"}, btn("Listeyi aç", () => git("makbuzlar", {alt: tur})),
        islemYetkili(tur) ? btn(ALTI[tur].yeni, () => altiBaslat(tur), tur === "odeme" ? "koyu" : "ana") : null)));
  }
  if (!yetki("finans")) return;
  const kartlar = el("div");
  // Tarih filtresi hesap hareketlerinde uygulanır; finans listesinde de seçilen aralık detaya taşınır.
  const bas = input(v.bas || "", {type: "date"});
  const son = input(v.son || "", {type: "date"});
  bas.addEventListener("change", () => v.bas = bas.value);
  son.addEventListener("change", () => v.son = son.value);
  kok.append(el("details", {class: "filtre", open: !!(v.bas || v.son)},
    el("summary", {}, "Hesap hareketleri için tarih aralığı"),
    el("div", {class: "izgara"}, alan("Başlangıç", bas), alan("Bitiş", son))));
  const ic = el("div");
  kok.append(ic, kartlar);
  await liste(ic, v, aktif, "finans", h => el("button", {
    type: "button", class: "kart", onclick: () => {
      if (v.bas && v.son && v.bas > v.son) { bildir("Tarih aralığı geçersiz."); return; }
      git("finansDetay", {id: h.id, bas: v.bas || "", son: v.son || ""});
    }
  }, el("div", {class: "arasi"}, el("div", {}, el("h3", {}, h.ad), el("div", {class: "kucuk soluk"}, h.hesap_turu)),
    el("div", {class: "orta"}, para(h.bakiye, h.para_birimi)))), {
    placeholder: "Kasa veya banka ara",
    ekVeri: (r, sayfa) => {
      if (sayfa !== 1) return;
      kartlar.replaceChildren();
      if (r.kartlar && r.kartlar.length) {
        kartlar.append(el("h2", {}, "Kredi kartları"), ...r.kartlar.map(k => kart(
          el("h3", {}, k.ad + (k.son_dort_hane ? " · " + k.son_dort_hane : "")),
          bilgi("Borç", para(k.borc, k.para_birimi)),
          bilgi("Kullanılabilir limit", para(k.kullanilabilir_limit, k.para_birimi)),
          bilgi("Son ödeme tarihi", k.son_odeme_tarihi ? tarihYaz(k.son_odeme_tarihi) : "—"))));
      }
    }
  });
  // Finans listesi bakiyeleri günceldir; tarih aralığı yukarıdaki ortak alandan seçilir.
  const d = ic.querySelector("details.filtre");
  if (d) d.remove();
};
EKRAN.finansDetay = async (kok, v, aktif) => {
  const f = await api(`finans/${v.id}`);
  if (!aktif()) return;
  kok.append(el("h1", {}, f.hesap.ad), kart(el("div", {class: "soluk"}, "Güncel bakiye"),
    el("div", {class: "tutar"}, para(f.hesap.bakiye, f.hesap.para_birimi))), el("h2", {}, "Hareketler"));
  await liste(kok, v, aktif, `finans/${v.id}/hareketler`, h => hareketKart(h, true), {placeholder: "Hareketlerde ara"});
};
EKRAN.tahsilatlar = async (kok, v, aktif) => {
  kok.append(el("h1", {}, v.gunluk ? "Günlük tahsilatlar" : "Tahsilatlar"));
  if (v.gunluk) {
    const toplam = el("div");
    kok.append(toplam);
    await liste(kok, v, aktif, "gunluk-tahsilat", belgeKart, {
      placeholder: "Cari veya belge numarası",
      ekVeri: (r, sayfa) => {
        if (!r.ozet) return;
        if (sayfa === 1) {
          v.gunlukToplam = String(r.ozet.tutar);
          toplam.replaceChildren(kart(bilgi("Toplam tahsilat", para(r.ozet.tutar, r.ozet.para_birimi)),
            bilgi("Tahsilat adedi", String(r.ozet.adet))));
        } else if (v.gunlukToplam !== String(r.ozet.tutar)) {
          toplam.replaceChildren(el("div", {class: "uyari"}, "Tahsilatlar güncellendi. Listeyi yenileyin.",
            btn("Yenile", () => ciz(), "tam")));
        }
      }
    });
    return;
  }
  if (!v.filtre && v.kesin) v.ek = {kesin: v.kesin};
  await liste(kok, v, aktif, "tahsilat", belgeKart, {placeholder: "Cari veya makbuz numarası"});
};
EKRAN.odemeler = async (kok, v, aktif) => {
  kok.append(el("h1", {}, "Yaklaşan ödemeler"));
  await liste(kok, v, aktif, "odemeler", x => el("button", {
    type: "button", class: "kart", onclick: () => git("fatura", {alt: "alis", id: x.id})
  }, el("div", {class: "arasi"}, el("div", {}, el("h3", {}, x.cari), el("div", {class: "kucuk"}, x.belge_no),
    el("div", {class: "kucuk soluk"}, "Vade: " + tarihYaz(x.vade_tarihi))), el("strong", {}, para(x.tutar)))),
  {tarihAdi: "Vade aralığı"});
};
function posBilgi(p) {
  if (!p) return null;
  return el("div", {}, bilgi("POS brüt", para(p.brut)), bilgi("POS komisyonu", para(p.komisyon)),
    bilgi("Bankaya geçecek net", para(p.net)), bilgi("Taksit", String(p.taksit_sayisi || 1)),
    bilgi("Valör tarihi", tarihYaz(p.valor_tarihi)));
}
EKRAN.odemeDetay = (kok, v, aktif) => EKRAN.tahsilatDetay(kok, {...v, alt: "odeme"}, aktif);
EKRAN.tahsilatDetay = async (kok, v, aktif) => {
  const tur = v.alt === "odeme" ? "odeme" : "tahsilat";
  const t = await api(`makbuz/${tur}/${v.id}`);
  if (!aktif()) return;
  kok.append(el("h1", {}, t.makbuz_no), kart(
    el("div", {class: "tutar"}, para(t.tutar, t.para_birimi)),
    bilgi("Yöntem", t.yontem),
    bilgi("Cari", t.cari), bilgi("İşlem tarihi", tarihYaz(t.tarih) + (t.islem_saati ? " " + t.islem_saati : "")),
    bilgi("Sunucu kayıt zamanı", t.kayit_zamani ? tarihYaz(t.kayit_zamani) : null),
    bilgi("Durum", t.durum), bilgi("Açıklama", t.aciklama),
    ...t.satirlar.map(r => el("div", {}, bilgi(r.odeme_sekli, `${r.hesap} · ${para(r.tutar)}`), posBilgi(r.pos)))));
  kok.append(kart(el("h3", {}, "Kapatılan evraklar"),
    ...t.dagitim.map(d => bilgi(d.evrak_no, para(d.tutar))), bilgi("Avans", para(t.avans))));
  for (const m of t.masraflar || []) kok.append(kart(bilgi("Ayrı banka masrafı", para(m.tutar)), bilgi("Masraf belgesi", m.belge_no)));
  if (t.kaynak_fatura) kok.append(btn(`Kaynak fatura: ${t.kaynak_fatura.belge_no}`,
    () => belgeAc("satis", t.kaynak_fatura.id), "tam"));
  if (t.kayit_kaynagi) kok.append(kayitKaynagiKarti(t.kayit_kaynagi, tur === "odeme" ? "Ödemeyi Giren" : "Tahsilatı Giren"));
  kok.append(pdfDugmeleri(tur, t.id) || "");
};

async function pdfAc(tur, id, filtre = {}, paylas = false) {
  const kapsam = firmaKapsami();
  let r;
  try {
    r = await apiHam(`pdf/${tur}/${id}` + qs({bas: filtre.bas || "", son: filtre.son || ""}), {ikili: true});
  } catch (e) {
    if (kapsam !== firmaKapsami()) return;
    if (tur !== "ekstre" && ![401, 403, 404].includes(e.status)) {
      pencereAc(el("h2", {}, "Kayıt tamamlandı"),
        el("p", {}, "Kayıt tamamlandı; çıktı/görünüm yenilenemedi."),
        el("p", {class: "kucuk soluk"}, e.message),
        btn("PDF'i yeniden hazırla", () => { $("pencere").close(); return pdfAc(tur, id, filtre, paylas); }, "ana tam"),
        btn("Kapat", () => $("pencere").close(), "tam"));
      return;
    }
    throw e;
  }
  if (kapsam !== firmaKapsami()) return;
  const url = URL.createObjectURL(r.blob);
  S.urls.add(url);
  const dosya = new File([r.blob], r.ad, {type: "application/pdf"});
  const p = $("pencere");
  const kapat = () => p.close();
  p.onclose = () => { URL.revokeObjectURL(url); S.urls.delete(url); p.replaceChildren(); };
  const paylasFn = async () => {
    if (window.CinAndroid && window.CinAndroid.pdf) {
      const veri = await new Promise((ok, no) => {
        const fr = new FileReader();
        fr.onload = () => ok(String(fr.result).split(",")[1]);
        fr.onerror = () => no(new Error("PDF okunamadı."));
        fr.readAsDataURL(r.blob);
      });
      window.CinAndroid.pdf(veri, r.ad);
      return;
    }
    if (navigator.canShare && navigator.canShare({files: [dosya]})) {
      try { await navigator.share({files: [dosya], title: r.ad}); }
      catch (e) { if (e.name !== "AbortError") throw e; }
    } else {
      const a = el("a", {href: url, download: r.ad});
      document.body.append(a); a.click(); a.remove();
      bildir("PDF indirildi. İndirilen dosyayı istediğiniz kişiyle paylaşabilirsiniz.");
    }
  };
  p.replaceChildren(el("div", {class: "arasi"}, el("h2", {}, r.ad), btn("Kapat", kapat)),
    el("iframe", {class: "pdf", src: url, title: "PDF belgesi"}),
    el("div", {class: "satir"}, btn("Paylaş", paylasFn, "ana"),
      el("a", {class: "dugme", href: url, target: "_blank", rel: "noopener"}, "Ayrı aç"),
      el("a", {class: "dugme", href: url, download: r.ad}, "İndir")));
  if (!p.open) p.showModal();
  if (paylas) {
    try { await paylasFn(); }
    catch (e) {
      // Tarayıcı kullanıcı etkinliği sona erdiyse açık penceredeki Paylaş düğmesi kullanılır.
      if (e.name !== "NotAllowedError") bildir(e.message);
    }
  }
}

function pencereAc(...icerik) {
  const p = $("pencere");
  if (p.open) p.close();
  p.onclose = () => { if (!p.open) p.replaceChildren(); };
  p.replaceChildren(...icerik.flat().filter(x => x !== null && x !== undefined && x !== false));
  p.showModal();
  return p;
}
function urunSecimi(urunler, sec) {
  const p = pencereAc(el("h2", {}, "Ürün seçin"), ...urunler.map(u =>
    btn(`${u.ad} · ${u.kod}`, () => { p.close(); return sec(u); }, "kart")),
    btn("Kapat", () => p.close(), "tam"));
}
async function cariSec(fn) {
  const ara = input("", {type: "search", placeholder: "Müşteri ara"});
  const sonuc = el("div");
  const p = pencereAc(el("div", {class: "arasi"}, el("h2", {}, "Müşteri seçin"), btn("Kapat", () => p.close())), ara, sonuc);
  let n = 0, timer;
  const yukle = async () => {
    const i = ++n;
    try {
      const r = await api("cari" + qs({q: ara.value, tur: "musteri"}));
      if (i !== n || !p.open) return;
      sonuc.replaceChildren(...r.kayitlar.map(c => btn(c.unvan, async () => {
        p.close(); await fn(await api(`cari/${c.id}`));
      }, "kart tam")));
      if (!r.kayitlar.length) sonuc.append(el("div", {class: "bos"}, "Cari bulunamadı."));
    } catch (e) { sonuc.replaceChildren(el("div", {class: "hata"}, e.message)); }
  };
  ara.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(yukle, 250); });
  await yukle();
}

EKRAN.hesap = async (kok, v, aktif) => {
  kok.append(el("h1", {}, "Hesap"), kart(bilgi("Kullanıcı", S.ben.kullanici.ad),
    bilgi("Firma", S.firma.ad), bilgi("Uygulama sürümü", SURUM),
    bilgi("Bağlantı", S.profil.vpn || "HTTPS")));
  const bekleyen = (await taslakListesi()).filter(t => !["kaydedildi"].includes(t.durum));
  kok.append(btn(`Taslaklar ve bekleyen işlemler (${bekleyen.length})`, () => git("taslaklar"), "tam"));
  kok.append(btn("Firma değiştir", firmaEkrani, "tam"));
  kok.append(alan("Çalışma dönemi", secim(S.ben.donemler.map(d => [d.id, d.ad + (d.kapali ? " (kapalı)" : "")]),
    S.donem, e => firmaSec(S.firma, Number(e.target.value)))));
  kok.append(btn("Güncellemeleri kontrol et", async () => {
    const p = await hamIstek("profil");
    const n = (await taslakListesi()).filter(t => t.durum !== "kaydedildi").length;
    if (p.surum !== SURUM || p.min_istemci > SURUM) {
      if (confirm(`${n} bekleyen taslak/işlem korunacak. Uygulama güncellensin mi?`)) {
        await taslaklariBekle();
        if ("serviceWorker" in navigator) {
          const r = await navigator.serviceWorker.getRegistration();
          if (r) await r.update();
        }
        location.reload();
      }
    } else bildir(`Uygulama güncel. Bekleyen taslak/işlem: ${n}`);
  }, "tam"));

  const tum = yetki("yonetim");
  const cihazlar = await api("cihazlar" + qs({tumu: tum ? "1" : ""}));
  if (!aktif()) return;
  kok.append(el("h2", {}, "Cihazlar ve oturumlar"));
  if (S.ben.istemci) {
    const ad = input(S.ben.istemci.takma_ad || "", {maxlength: "60", placeholder: "Örn. Melih Telefon 1"});
    kok.append(kart(bilgi("Bu cihazın adı", S.ben.istemci.ad), alan("Cihaz adı", ad),
      el("div", {class: "kucuk soluk"}, "Bu ad yeni satış ve makbuz kayıtlarında görünür. Önceki kayıtlar değişmez."),
      btn("Cihaz adını kaydet", async () => {
        S.ben.istemci = (await post("istemci/ad", {ad: ad.value})).veri;
        bildir("Cihaz adı kaydedildi.");
        await ciz();
      }, "ana tam")));
  }
  for (const c of cihazlar.kayitlar.filter(x => !x.iptal)) {
    kok.append(kart(el("h3", {}, c.cihaz_ad + (c.bu_cihaz ? " (bu cihaz)" : "")),
      el("div", {class: "kucuk soluk"}, `Kullanıcı ${c.kullanici_id} · ${tarihYaz(c.olusturma)}`),
      el("div", {class: "satir"},
        btn("Oturumu kapat", async () => {
          await post(`cihazlar/${c.id}/iptal`, {});
          if (c.bu_cihaz) await kilitleVeCik("Oturum kapatıldı."); else await ciz();
        }),
        tum ? btn("Kayıp cihazı engelle", async () => {
          if (!confirm("Bu cihazın uygulama erişimi engellensin mi? VPN erişimini de yönetim panelinden kaldırın.")) return;
          await post(`cihazlar/${c.id}/iptal`, {engelle: true});
          if (c.bu_cihaz) await kilitleVeCik("Cihaz engellendi."); else await ciz();
        }, "tehlike") : null)));
  }
  if (tum) {
    const d = await api("yonetim/durum");
    if (!aktif()) return;
    kok.append(el("h2", {}, "Servis durumu"), kart(
      bilgi("API", d.api), bilgi("Veritabanı", d.veritabani), bilgi("Sürüm", d.surum),
      bilgi("Başlangıç", tarihYaz(d.baslangic)), bilgi("Bakım", d.bakim ? "Evet" : "Hayır"),
      bilgi("Mobil kayıt", d.yazma ? "Açık" : "Salt okunur"),
      bilgi("Sertifika bitişi", d.sertifika_son ? tarihYaz(d.sertifika_son) : null),
      bilgi("Son hata", d.son_hata ? `${tarihYaz(d.son_hata.zaman)} · ${d.son_hata.tur}` : "Yok")));
    kok.append(btn("Telefon eşleştirme bağlantısı oluştur", async () => {
      const r = (await post("yonetim/eslestirme")).veri;
      const link = location.origin + "/#eslestir=" + encodeURIComponent(r.kod);
      pencereAc(el("h2", {}, "Telefon eşleştirme"),
        el("p", {}, "Bu bağlantı 5 dakika geçerlidir ve tek kullanımlıktır. Giriş yerine geçmez."),
        el("textarea", {readonly: true}, link),
        btn("Kopyala", async () => { await navigator.clipboard.writeText(link); bildir("Kopyalandı."); }),
        btn("Kapat", () => $("pencere").close()));
    }, "tam"));
  }
  kok.append(btn("Çıkış yap", async () => {
    await taslaklariBekle();
    const n = (await taslakListesi()).filter(t => t.durum !== "kaydedildi").length;
    if (n && !confirm(`${n} taslak/işlem bu kullanıcı için şifreli olarak saklanacak. Çıkış yapılsın mı?`)) return;
    try { await post("cikis"); }
    catch (e) { if (e.status !== 0) throw e; }
    await kilitleVeCik();
  }, "tehlike tam"));
};
