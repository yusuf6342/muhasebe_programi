"use strict";
// Arızalı ürün / servis takibi. Kesin kayıt yalnız ana makinede oluşur.
const SERVIS_ISLEM = {
  servis_kabul: "Servis kabulü", servis_hareket: "Servis teslim hareketi",
  servis_guncelle: "Servis bilgisi", servis_ek: "Servis fotoğrafı"
};
const SERVIS_HAREKET = {
  GONDER: "Servise Gönder", SERVIS_ALDI: "Servisin Teslim Aldığını Kaydet", DONUS: "Servisten Teslim Al",
  KONTROL: "Kontrol Sonucu Gir", TESLIM: "Müşteriye Teslim Et", YONLENDIR: "Başka Servise Yönlendir",
  DOGRUDAN: "Servisten Doğrudan Müşteriye Teslim"
};
const SERVIS_GUNCEL = {
  DURUM: "İşlem Durumu", SONUC: "Servis Sonucu", NOT: "İç Not", TAKIP: "Sorumlu ve Takip Tarihi",
  ILETISIM: "Müşteri İletişimi", TEKLIF_BILDIR: "Teklif Bildirildi", TEKLIF_KARAR: "Teklif Kararı"
};
const SERVIS_KARSI = {
  GONDER: "Karşı firmada teslim alan / kurye (bilinmiyorsa boş)", SERVIS_ALDI: "Serviste teslim alan kişi",
  YONLENDIR: "Yeni serviste teslim alan kişi", DONUS: "Serviste teslim eden kişi",
  TESLIM: "Ürünü fiilen teslim alan kişi *", DOGRUDAN: "Ürünü fiilen teslim alan kişi *"
};
const SERVIS_TEKLIF = {HAZIR: "Hazırlandı", BILDIRILDI: "Bildirildi", ONAY: "Onaylandı", RET: "Reddedildi"};
const SERVIS_KANAL = ["Telefon", "WhatsApp", "Yüz yüze", "E-posta", "Diğer"];

const servisYetki = ad => !!(S.ben && S.ben.servis && S.ben.servis[ad]);
const srvSaat = s => s ? String(s).slice(0, 5) : "";
const srvZaman = (t, s) => t ? `${tarihYaz(t)} ${srvSaat(s) || "(saati bilinmiyor)"}` : "—";
const srvId = v => v ? Number(v) : null;
const srvEkle = (kok, ...c) => kok.append(...c.flat().filter(x => x !== null && x !== undefined && x !== false));
const srvKucuk = m => m ? el("div", {class: "kucuk soluk"}, m) : null;

function srvHedef(g) {
  if (g.hedef_durum === "TAMAM") return "";
  if (!g.hedef) return "Takip tarihi belirlenmemiş";
  const ek = g.hedef_durum === "GECIKTI" ? " (gecikti)" : g.hedef_durum === "BUGUN" ? " (bugün)" : "";
  return `${g.hedef_tur}: ${tarihYaz(g.hedef)} ${srvSaat(g.hedef_saat)}`.trim() + ek;
}

async function srvTaslaklar(kid) {
  return (await taslakListesi()).filter(t => t.servis && t.durum !== "kaydedildi" &&
    (kid === undefined || (t.veri && t.veri.id === kid)));
}
function srvBekleyenler(liste) {
  if (!liste.length) return null;
  return el("div", {class: "uyari"}, el("strong", {}, "Bu cihazda bekleyen yerel işlemler"),
    el("div", {class: "kucuk"}, "Aşağıdaki merkezi bilgiler bu işlemleri içermeyebilir."),
    liste.map(t => btn(`${t.ozet || SERVIS_ISLEM[t.tur]} · ${DURUMLAR[t.durum] || t.durum}`,
      () => git("servisForm", {id: t.id}), "tam")));
}

async function srvTaslak(tur, ad, veri, ek = {}) {
  const t = {
    id: ek.id || uid(), tur, servis: true, durum: "taslak", anahtar: uid(), nesil: S.nesil,
    kullanici: kullaniciKapsami(), firma_id: S.firma.id, firma_uid: S.firma.uid,
    donem_id: S.donem, cari: {id: null, unvan: ad || "Servis kaydı"}, veri, olusturma: Date.now(), ...ek
  };
  await taslakYaz(t);
  return t;
}

// ---------------------------------------------------------------- liste
EKRAN.servis = async (kok, v, aktif) => {
  const sec = await api("servis/secenekler");
  const bekleyen = await srvTaslaklar();
  if (!aktif()) return;
  srvEkle(kok, el("h1", {}, "Arızalı Ürün / Servis Takibi"),
    el("div", {class: "satir"},
      servisYetki("kabul") ? btn("Yeni Kabul", () => srvKabulBaslat(sec), "ana") : null,
      btn("QR etiket okut", () => kameraAc(async kod => {
        const r = await api("servis/etiket" + qs({kod}));
        kameraKapat();
        await git("servisKart", {id: r.id, satir: r.satir_id});
        return true;
      }, true))),
    srvBekleyenler(bekleyen));
  const zaman = srvKucuk(" ");
  kok.append(zaman);
  const sira = ["acik", "serviste", "onay", "hazir", "geciken", "hedefsiz", "kapali", "tumu"];
  await liste(kok, v, aktif, "servis", x => el("button", {
    type: "button", class: "kart", onclick: () => git("servisKart", {id: x.id, satir: x.satir_id})
  }, el("div", {class: "arasi"}, el("h3", {}, x.sahip_ad), el("span", {class: "etiket"}, x.takip_no)),
    el("div", {}, `${x.urun_adi} · ${miktar(x.miktar)} ${x.birim}`),
    srvKucuk([x.marka_model, x.seri_no && "Seri: " + x.seri_no].filter(Boolean).join(" · ")),
    el("div", {}, el("strong", {}, x.durum)),
    el("div", {class: "kucuk"}, "Şu anda: " + x.konum),
    srvKucuk(`Kabul ${tarihYaz(x.kabul_tarihi)} · ${x.teslim_alan}`),
    srvKucuk(srvHedef(x))), {
    placeholder: "Takip no, müşteri, telefon, ürün, seri", tarihAdi: "Kabul tarihi aralığı",
    ekVeri: r => { zaman.textContent = `Son merkezi bilgi: ${tarihYaz(r.zaman)} · ${r.toplam} ürün satırı`; },
    ekFiltre: (f, yenile) => {
      f.gorunum = f.gorunum || "acik";
      return alan("Görünüm", secim(sira.map(g => [g, sec.gorunumler[g]]), f.gorunum,
        e => { f.gorunum = e.target.value; yenile(); }));
    }
  });
};

// ---------------------------------------------------------------- kart
EKRAN.servisKart = async (kok, v, aktif) => {
  const [k, sec, bekleyen] = await Promise.all([api(`servis/${v.id}`), api("servis/secenekler"), srvTaslaklar(v.id)]);
  if (!aktif()) return;
  const yaz = servisYetki("teslim");
  const acik = k.durum === "ACIK";
  const ad = id => { const x = k.satirlar.find(s => s.id === id); return x ? `${x.sira}. ${x.urun_adi}` : ""; };
  srvEkle(kok, el("h1", {}, k.takip_no), srvKucuk("Son merkezi bilgi: " + tarihYaz(k.zaman)),
    srvBekleyenler(bekleyen),
    kart(el("h2", {}, k.sahip_ad), el("div", {}, el("strong", {}, k.durum_metni)),
      k.satirlar.map(x => bilgi(k.satirlar.length > 1 ? `${x.sira}. ${x.urun_adi} şu anda` : "Şu anda kimde/nerede?", x.g.konum)),
      bilgi("Sorumlu", k.sorumlu_ad || "Belirlenmemiş"),
      acik ? bilgi("Sonraki takip", k.takip_tarihi ? `${tarihYaz(k.takip_tarihi)} ${srvSaat(k.takip_saati)}` : "Takip tarihi belirlenmemiş") : null,
      bilgi("Telefon", k.telefon || k.guncel_telefon || "Bilinmiyor")));

  if (yaz && acik) {
    const turler = Object.keys(SERVIS_HAREKET).filter(t => srvAdaylar(k, sec, t).length);
    srvEkle(kok, el("div", {class: "alti-menu"}, turler.map(t =>
      btn(SERVIS_HAREKET[t], () => srvHareketBaslat(k, sec, t, v.satir), t === "TESLIM" ? "ana" : "koyu"))));
  }

  kok.append(el("h2", {}, "Ürünler"));
  for (const x of k.satirlar) {
    const d = x.veri, g = x.g;
    const c = kart(el("h3", {}, `${x.sira}. ${x.urun_adi}`), v.satir === x.id && k.satirlar.length > 1 ? el("span", {class: "etiket"}, "Seçili ürün") : null,
      bilgi("Durum", g.durum), bilgi("Miktar", `${miktar(x.miktar)} ${x.birim}`),
      bilgi("Marka / model", g.marka_model), bilgi("Seri no", x.seri_no), bilgi("Barkod", x.barkod),
      x.ozet.konumlar.map(a => bilgi((a.varlik !== "A" ? `Yeni ürün ${a.urun} ${a.seri_no || ""}: ` : a.tur === "K" ? "Eski ürün: " : "") + a.ad,
        `${miktar(a.miktar)} ${x.birim}`)),
      x.ozet.aksesuarlar.map(a => bilgi("Aksesuar: " + a.ad, `${miktar(a.miktar)} alındı, ${miktar(a.verilen)} verildi, ${miktar(a.kalan)} kalan`)),
      x.ozet.istisnalar.map(i => el("div", {class: "uyari"}, `Eksik aksesuar: ${i.gerekce} (${i.teyit})`)),
      bilgi("Müşterinin bildirdiği arıza", d.ariza), bilgi("İlk gözlem", d.gozlem), bilgi("Görünür hasar", d.hasar),
      bilgi("Garanti", sec.garanti[d.garanti]), bilgi("Servis teşhisi", d.teshis), bilgi("Kontrol", d.kontrol),
      bilgi("Sonuç", g.sonuc), bilgi("Servis", g.servisler.join(", ")), bilgi("Dış servis fiş no", g.fisler.join(", ")),
      g.gonderim ? bilgi("Servise gönderim", tarihYaz(g.gonderim)) : null,
      g.donus ? bilgi("Servisten dönüş", tarihYaz(g.donus)) : null,
      g.teslim ? bilgi("Müşteriye teslim", tarihYaz(g.teslim)) : null,
      g.bekleme !== null ? bilgi("Bekleme", `${g.bekleme} gün · ${g.bekleme_kaynak}`) : null,
      bilgi("Hedef", srvHedef(g)),
      x.onceki ? btn("Önceki kayıt: " + x.onceki.takip_no, () => git("servisKart", {id: x.onceki.id}), "tam") : null,
      x.sonrakiler.map(s => btn("Sonraki kayıt: " + s.takip_no, () => git("servisKart", {id: s.id}), "tam")),
      yaz ? el("div", {class: "satir"},
        !x.ozet.tamam ? btn("İşlem durumu", () => srvGuncelBaslat(k, sec, "DURUM", x)) : null,
        !x.ozet.tamam ? btn("Sonuç", () => srvGuncelBaslat(k, sec, "SONUC", x)) : null,
        btn("Fotoğraf ekle", () => srvFotoSec(`${x.urun_adi} (${k.takip_no})`, f => srvFotoGonder(k, x, f)))) : null);
    kok.append(c);
  }
  if (yaz) kok.append(el("div", {class: "satir"}, ["NOT", "TAKIP", "ILETISIM"].map(t =>
    btn(SERVIS_GUNCEL[t], () => srvGuncelBaslat(k, sec, t)))));

  kok.append(el("h2", {}, "Kabul bilgileri"), kart(
    bilgi("Kabul zamanı", srvZaman(k.kabul_tarihi, k.kabul_saati)),
    bilgi("Teslim alan firma personeli", k.teslim_alan_ad || "Bilinmiyor (eksik)"),
    bilgi("Getiren kişi", k.getiren || "Bilinmiyor"), bilgi("Cari kart", k.cari_unvan),
    bilgi("Teslim irtibatı", [k.irtibat_ad, k.irtibat_telefon].filter(Boolean).join(" · ")),
    bilgi("Not", k.veri.not), bilgi("Kaydı giren", `${k.kullanici || "—"} (${k.kanal || "—"})`),
    bilgi("Kayıt zamanı", tarihYaz(k.kayit_zamani))));

  kok.append(el("h2", {}, "Geçmiş"), ...k.olaylar.slice().reverse().map(o => {
    const d = o.veri;
    return kart(el("div", {class: "arasi"}, el("h3", {}, o.etiket),
      !o.gecerli ? el("span", {class: "etiket"}, "İptal") : !o.fiziksel ? el("span", {class: "etiket"}, "Bilgi") : null),
      o.tarih ? el("div", {}, srvZaman(o.tarih, o.saat)) : null,
      o.fiziksel ? bilgi(d.goruntu ? d.goruntu.urun_adi : ad(o.satir_id), miktar(o.miktar)) : srvKucuk(ad(o.satir_id)),
      o.fiziksel ? bilgi("Nereden → nereye", `${d.kaynak_ad || "—"} → ${d.hedef_ad || "—"}`) : null,
      d.rol || o.tur === "KABUL" ? bilgi(d.rol || "Teslim alan firma personeli", o.personel_ad || "Bilinmiyor (eksik)") : bilgi("Personel", o.personel_ad),
      o.fiziksel && o.tur !== "KONTROL" ? bilgi("Karşı taraf", o.karsi_kisi || "Bilinmiyor") : bilgi("Kişi", o.karsi_kisi),
      bilgi("Adına", d.adina), bilgi("Teslim yetkisi", d.yetki_teyit), bilgi("Teyit", d.teyit),
      bilgi("Kargo", [d.kargo_firma, d.kargo_no].filter(Boolean).join(" · ")),
      bilgi("Dış fiş no", d.dis_fis_no), bilgi("Referans", d.referans),
      bilgi("Yeni ürün", d.yeni_urun ? `${d.yeni_urun} ${d.yeni_seri || ""}` : ""),
      bilgi("Kanal", d.kanal), bilgi("Bilgi", d.metin), bilgi("Açıklama", d.aciklama),
      srvKucuk(`Kaydeden: ${o.kullanici || "—"} (${o.kanal || "—"}) · ${tarihYaz(o.kayit_zamani)}`));
  }));

  kok.append(el("h2", {}, "Fotoğraflar ve belgeler"));
  if (!k.ekler.length) kok.append(srvKucuk("Ek yok."));
  for (const e of k.ekler) kok.append(kart(el("h3", {}, e.dosya_adi),
    srvKucuk([ad(e.satir_id), e.kullanici, tarihYaz(e.kayit_zamani)].filter(Boolean).join(" · ")),
    btn("Aç", () => srvEkAc(k.id, e), "tam")));

  const m = k.mali, t = m.aktif;
  kok.append(el("h2", {}, "Ücret"), kart(
    bilgi("Ücret durumu", {BELIRSIZ: "Belirsiz", UCRETSIZ: "Ücretsiz", UCRETLI: "Ücretli"}[m.ucret]),
    m.tahmini ? bilgi("Tahmini ücret", para(m.tahmini, m.tahmini_pb)) : null,
    m.teklifler.map(q => bilgi(`Teklif ${q.surum}${q.gecerli ? " (güncel)" : " (eski)"}`, `${para(q.tutar, q.pb)} · ${SERVIS_TEKLIF[q.durum]}`)),
    t ? bilgi("Onaylı tutar", m.onayli !== null ? para(m.onayli, t.pb) : "Onay yok") : null,
    bilgi("Tahsil edilen (bağlı makbuz)", para(m.tahsil)),
    m.fatura_kalan !== null ? bilgi("Bağlı fatura kalanı", para(m.fatura_kalan)) : null,
    m.belgeler.map(b => bilgi(b.etiket, b.no)),
    yaz && t && ["HAZIR", "BILDIRILDI"].includes(t.durum) ? el("div", {class: "satir"},
      t.durum === "HAZIR" ? btn("Bildirildi olarak kaydet", () => srvGuncelBaslat(k, sec, "TEKLIF_BILDIR")) : null,
      btn("Müşteri kararını kaydet", () => srvGuncelBaslat(k, sec, "TEKLIF_KARAR"), "ana")) : null));
};

async function srvEkAc(kid, e) {
  const r = await apiHam(`servis/${kid}/ek/${e.id}`, {ikili: true});
  const url = URL.createObjectURL(r.blob);
  S.urls.add(url);
  const resimMi = String(e.mime).startsWith("image/");
  const p = pencereAc(el("div", {class: "arasi"}, el("h2", {}, e.dosya_adi), btn("Kapat", () => p.close())),
    resimMi ? el("img", {src: url, alt: e.dosya_adi, class: "servis-foto"}) : el("iframe", {class: "pdf", src: url, title: e.dosya_adi}),
    el("a", {class: "dugme", href: url, download: e.dosya_adi}, "İndir"));
  p.onclose = () => { URL.revokeObjectURL(url); S.urls.delete(url); if (!p.open) p.replaceChildren(); };
}

// ---------------------------------------------------------------- fotoğraf
function srvKucult(kaynak, w, h, ad) {
  if (!w || !h) throw new Error("Fotoğraf okunamadı.");
  const o = Math.min(1, 1600 / Math.max(w, h));
  const c = document.createElement("canvas");
  c.width = Math.round(w * o); c.height = Math.round(h * o);
  c.getContext("2d").drawImage(kaynak, 0, 0, c.width, c.height);
  let q = 0.82, veri = c.toDataURL("image/jpeg", q);
  while (veri.length > 2500000 && q > 0.4) { q -= 0.15; veri = c.toDataURL("image/jpeg", q); }
  if (!veri.startsWith("data:image/jpeg")) throw new Error("Fotoğraf hazırlanamadı.");
  return {anahtar: uid(), ad: (ad || "foto").replace(/\.[^.]*$/, "") + ".jpg", icerik: veri.split(",")[1]};
}
async function srvDosyaOku(f) {
  const url = URL.createObjectURL(f);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    return srvKucult(img, img.naturalWidth, img.naturalHeight, f.name);
  } catch (_) { throw new Error("Fotoğraf okunamadı. JPG veya PNG seçin."); }
  finally { URL.revokeObjectURL(url); }
}
const srvOnizleme = f => el("img", {class: "resim buyuk", src: "data:image/jpeg;base64," + f.icerik, alt: f.ad});

// Kamera akışı mevcut uygulama kabuğunda da çalışır; yalnız kullanıcının çektiği kare alınır.
function srvFotoSec(baslik, fn) {
  let stream = null, kapandi = false;
  const durdur = () => { if (stream) stream.getTracks().forEach(t => t.stop()); stream = null; };
  const govde = el("div");
  const onizle = f => {
    durdur();
    govde.replaceChildren(srvOnizleme(f), btn("Bu fotoğrafı kullan", async ev => {
      ev.target.disabled = true;
      p.close();
      await fn(f);
    }, "ana tam"), btn("Yeniden seç", secenek, "tam"));
  };
  const kamera = async () => {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("Bu bağlantıda kamera kullanılamıyor.");
    const s = await navigator.mediaDevices.getUserMedia({audio: false, video: {facingMode: {ideal: "environment"}, width: {ideal: 1600}}});
    if (kapandi) { s.getTracks().forEach(t => t.stop()); return; }
    stream = s;
    const video = el("video", {autoplay: true, playsinline: true});
    video.muted = true; video.srcObject = s;
    govde.replaceChildren(el("div", {class: "video"}, video),
      btn("Çek", () => onizle(srvKucult(video, video.videoWidth, video.videoHeight, "foto-" + Date.now())), "ana tam"));
    await video.play();
  };
  const secenek = () => {
    const dosya = el("input", {type: "file", accept: "image/*", onchange: async () => {
      if (!dosya.files[0]) return;
      try { onizle(await srvDosyaOku(dosya.files[0])); } catch (e) { bildir(e.message); }
    }});
    govde.replaceChildren(btn("Kamerayla çek", kamera, "ana tam"), window.CinAndroid ? "" : alan("Galeriden seç", dosya));
  };
  const p = pencereAc(el("div", {class: "arasi"}, el("h2", {}, "Fotoğraf"), btn("Kapat", () => p.close())),
    el("p", {}, baslik), govde);
  p.onclose = () => { kapandi = true; durdur(); if (!p.open) p.replaceChildren(); };
  secenek();
}
const srvFotoVeri = (f, id, satir_id, tur, olay_id) =>
  ({id, satir_id, tur, dosya_adi: f.ad, icerik: f.icerik, ...(olay_id ? {olay_id} : {})});

async function srvFotoGonder(k, x, f) {
  const t = await srvTaslak("servis_ek", k.sahip_ad, srvFotoVeri(f, k.id, x.id, "FOTO"),
    {takip_no: k.takip_no, ozet: "Fotoğraf: " + x.urun_adi});
  await git("servisForm", {id: t.id});
  await gonder(t, t.veri);
}

// Fotoğraflar ayrı işlem anahtarlarıyla, ana kayıt kesinleştikten sonra gönderilir.
async function srvFotolariAktar(t) {
  if (!t.fotolar || !t.fotolar.length || t.durum !== "kaydedildi") return;
  const r = t.sonuc;
  for (const f of t.fotolar) {
    const id = "ek-" + f.anahtar;
    if ((t.aktarilan || []).includes(id)) continue;
    const kabul = t.tur === "servis_kabul";
    const sid = kabul ? r.satir_idler[f.sira] : f.satir_id;
    const oid = kabul ? null : r.olay_idler[Math.max(0, t.gonderim.veri.kalemler.findIndex(k => k.satir_id === sid))];
    let e;
    if (await Depo.al(taslakAnahtari({...t, id}))) e = await taslakAl(id);
    else e = await srvTaslak("servis_ek", t.cari.unvan, srvFotoVeri(f, r.id, sid, kabul ? "KABUL_FOTO" : "FOTO", oid),
      {id, anahtar: f.anahtar, nesil: t.nesil, takip_no: r.takip_no, ozet: "Fotoğraf: " + f.ad, donem_id: t.donem_id});
    if (e.durum === "taslak") {
      await kilitliCalis(e, async () => {
        const g = await taslakAl(id);
        if (g.durum !== "taslak") { Object.assign(e, g); return; }
        e.gonderim = {anahtar: e.anahtar, veri: e.veri, nesil: e.nesil};
        e.durum = "dogrulaniyor";
        await taslakYaz(e);
        await ilkGonderim(e);
      });
    }
    t.aktarilan = [...(t.aktarilan || []), id];
    await taslakYaz(t);
  }
}

// ---------------------------------------------------------------- form yardımcıları
function srvAlan(t, o, ad, etiket, attrs = {}) {
  const c = attrs.uzun ? el("textarea", {maxlength: attrs.maxlength || 2000}) : input(o[ad] || "", attrs);
  if (attrs.uzun) c.value = o[ad] || "";
  c.addEventListener("input", () => { o[ad] = c.value; otomatikKaydet(t); });
  return alan(etiket, c);
}
function srvSec(t, o, ad, etiket, secenekler, sonra) {
  return alan(etiket, secim(secenekler, o[ad] ?? "", e => {
    o[ad] = e.target.value; otomatikKaydet(t); if (sonra) sonra();
  }));
}
function srvPersonel(t, sec, ad, etiket) {
  return el("div", {}, srvSec(t, t.veri, ad, etiket, [["", "Personel seçin"], ...sec.personeller.map(p => [p.id, p.ad])]),
    sec.personeller.length ? null : el("div", {class: "uyari"}, "Bu firmada aktif personel kartı yok. Önce masaüstünden personel tanımlayın."));
}
function srvZamanAlan(t, etiket) {
  const v = t.veri;
  const gun = input(v.tarih, {type: "date"}), saat = input(v.saat, {type: "time"});
  gun.addEventListener("input", () => {
    v.tarih = gun.value;
    // Geçmiş güne şimdiki saat taşınmaz.
    if (v.saat_otomatik && v.tarih !== v.ilk_tarih) { v.saat = saat.value = ""; }
    v.saat_otomatik = false;
    otomatikKaydet(t);
  });
  saat.addEventListener("input", () => { v.saat = saat.value; v.saat_otomatik = false; otomatikKaydet(t); });
  return el("div", {}, el("div", {class: "izgara"}, alan(etiket, gun), alan("Saat", saat)),
    srvKucuk("Saat bilinmiyorsa boş bırakın."));
}
const srvSimdi = sec => ({tarih: sec.bugun, ilk_tarih: sec.bugun, saat: sec.saat, saat_otomatik: true});
const srvZamanVeri = v => ({tarih: v.tarih, saat: v.saat || null, saat_otomatik: !!(v.saat_otomatik && v.saat)});

async function srvAra(baslik, yol, metin, fn) {
  const ara = input("", {type: "search", placeholder: "Ara", "aria-label": "Ara"});
  const sonuc = el("div");
  const p = pencereAc(el("div", {class: "arasi"}, el("h2", {}, baslik), btn("Kapat", () => p.close())), ara, sonuc);
  let n = 0, timer;
  const yukle = async () => {
    const i = ++n;
    try {
      const r = await api(yol + qs({q: ara.value}));
      if (i !== n || !p.open) return;
      sonuc.replaceChildren(...r.kayitlar.map(x => btn(metin(x), () => { p.close(); return fn(x); }, "kart tam")));
      if (!r.kayitlar.length) sonuc.append(el("div", {class: "bos"}, "Kayıt bulunamadı."));
    } catch (e) { if (i === n) sonuc.replaceChildren(el("div", {class: "hata"}, e.message)); }
  };
  ara.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(yukle, 250); });
  await yukle();
}
const srvCariAra = fn => srvAra("Cari seçin", "servis/cari", c => `${c.unvan} · ${c.kod}`, fn);

function srvFotoListesi(t, eslesir, ek, baslik) {
  const d = el("div");
  const cizF = () => d.replaceChildren(...t.fotolar.filter(eslesir).map(f => el("div", {}, srvOnizleme(f),
    btn("Fotoğrafı çıkar", () => { t.fotolar = t.fotolar.filter(x => x !== f); otomatikKaydet(t); cizF(); }, "tehlike tam"))),
    btn("Fotoğraf ekle", () => srvFotoSec(baslik(), async f => {
      t.fotolar.push({...f, ...ek()}); await taslakYaz(t); cizF();
    }), "tam"), srvKucuk("Fotoğraflar ana kayıt tamamlandıktan sonra ayrıca yüklenir."));
  cizF();
  return d;
}

function srvOnayla(t, baslik, ozet, veri) {
  const b = btn("Onayla ve kaydet", async () => {
    b.disabled = true;
    $("pencere").close();
    await gonder(t, veri);
  }, "ana tam");
  pencereAc(el("h2", {}, baslik), kart(ozet), b, btn("Düzenlemeye dön", () => $("pencere").close(), "tam"));
}

EKRAN.servisForm = async (kok, view, aktif) => {
  const t = await taslakAl(view.id);
  if (!aktif()) return;
  if (t.durum === "kaydedildi") return srvSonuc(kok, t, aktif);
  if (kilitli(t)) {
    kok.append(await gonderimGorunumu(t), srvKucuk(t.ozet));
    if (t.tur === "servis_ek") kok.prepend(el("div", {class: "uyari"}, "Yalnız fotoğraf yüklemesi bekliyor. Servis kaydı etkilenmedi."));
    return;
  }
  const sec = await api("servis/secenekler");
  if (!aktif()) return;
  srvEkle(kok, el("h1", {}, t.ozet || SERVIS_ISLEM[t.tur]),
    el("div", {class: "uyari"}, t.tur === "servis_kabul" ? "Yerel taslak. Ürün henüz kabul edilmedi." : "Yerel taslak. Henüz ana makineye kaydedilmedi."),
    el("div", {id: "taslakDurum", class: "kucuk soluk"}, "Taslak bu cihazda şifreli saklanır."), hataKutusu(t));
  if (t.tur === "servis_kabul") srvKabulForm(kok, t, sec);
  else if (t.tur === "servis_ek") {
    srvEkle(kok, srvOnizleme({icerik: t.veri.icerik, ad: t.veri.dosya_adi}),
      btn("Yalnız fotoğrafı yeniden yükle", () => gonder(t, t.veri), "ana tam"),
      btn("Başka fotoğraf seç", () => srvFotoSec(t.ozet, async f => {
        t.veri.icerik = f.icerik; t.veri.dosya_adi = f.ad; await taslakYaz(t); await gonder(t, t.veri);
      }), "tam"));
  } else {
    if (t.hata && ["surum_cakismasi", "zincir"].includes(t.hata.kod)) {
      kok.append(btn("Güncel kaydı aç (bu taslağı bırak)", async () => {
        await Depo.sil(taslakAnahtari(t));
        await srvKartaDon(t.veri.id);
      }, "ana tam"));
    }
    srvEkle(kok, kart(el("h3", {}, `${t.takip_no} · ${t.cari.unvan}`), srvKucuk("Formdaki merkezi bilgi: " + tarihYaz(t.kart.zaman))));
    if (t.tur === "servis_hareket") srvHareketForm(kok, t, sec);
    else srvGuncelForm(kok, t, sec);
  }
  kok.append(el("div", {class: "satir"},
    btn("Taslak Kaydet", async () => { await taslakYaz(t); bildir("Taslak bu cihazda kaydedildi. Merkezi kayıt oluşturulmadı."); }),
    btn("Vazgeç", async () => {
      if (!confirm("Bu yerel taslak silinsin mi?")) return;
      const g = await taslakAl(t.id);
      if (kilitli(g)) throw new Error("Gönderilmiş işlemin sonucu önce sorgulanmalı.");
      await Depo.sil(taslakAnahtari(t));
      await geri();
    }, "tehlike")));
};

async function srvKartaDon(id) {
  S.yigin.pop();
  const onceki = S.yigin[S.yigin.length - 1];
  if (onceki && onceki.tur === "servisKart" && onceki.id === id) return ciz();
  if (!onceki) S.yigin.push({tur: "ozet"});
  return git("servisKart", {id});
}

async function srvSonuc(kok, t, aktif) {
  const r = t.sonuc;
  if (t.tur === "servis_ek" && t.veri.icerik) {
    t.veri.icerik = ""; if (t.gonderim) t.gonderim.veri.icerik = "";
    await taslakYaz(t);
  }
  try { await srvFotolariAktar(t); } catch (e) { bildir("Fotoğraflar aktarılamadı: " + e.message); }
  const ekler = [];
  for (const f of t.fotolar || []) {
    try { ekler.push(await taslakAl("ek-" + f.anahtar)); } catch (_) { ekler.push(null); }
  }
  if (ekler.length && ekler.every(e => e && e.durum === "kaydedildi") && t.fotolar.some(f => f.icerik)) {
    for (const e of ekler) { e.veri.icerik = ""; if (e.gonderim) e.gonderim.veri.icerik = ""; await taslakYaz(e); }
    for (const f of t.fotolar) f.icerik = "";
    await taslakYaz(t);
  }
  if (!aktif()) return;
  srvEkle(kok, el("h1", {}, "Kaydedildi"), el("div", {class: "basari"}, "Ana makineye kaydedildi."),
    kart(el("div", {class: "tutar"}, r.takip_no), bilgi("İşlem", t.ozet || SERVIS_ISLEM[t.tur]), bilgi("Müşteri", t.cari.unvan)));
  ekler.forEach((e, i) => {
    if (e && e.durum === "kaydedildi") kok.append(srvKucuk(`Fotoğraf yüklendi: ${t.fotolar[i].ad}`));
    else kok.append(el("div", {class: "uyari"}, `Kayıt tamamlandı; fotoğraf yüklenemedi (${t.fotolar[i].ad}). Kaydı yeniden oluşturmayın.`,
      e && e.hata ? srvKucuk(e.hata.mesaj) : null,
      btn("Yalnız fotoğrafı yeniden dene", () => e ? git("servisForm", {id: e.id}) : ciz(), "tam")));
  });
  kok.append(btn("Servis kartını aç", () => srvKartaDon(r.id), "ana tam"));
}

// ---------------------------------------------------------------- kabul
const srvYeniSatir = () => ({yerel: uid(), urun_adi: "", miktar: "1", birim: "Adet", garanti: "DOGRULANMADI", aksesuarlar: []});
async function srvKabulBaslat(sec) {
  const t = await srvTaslak("servis_kabul", "Yeni servis kabulü",
    {...srvSimdi(sec), teslim_alan_id: sec.benim_personel_id || "", satirlar: [srvYeniSatir()]},
    {ozet: "Yeni Kabul", fotolar: []});
  await git("servisForm", {id: t.id});
}
const srvMetinler = (o, adlar) => Object.fromEntries(adlar.filter(a => o[a]).map(a => [a, String(o[a]).trim()]));

function srvKabulVeri(t) {
  const v = t.veri;
  if (!String(v.sahip_ad || "").trim()) throw new Error("Ürün sahibinin adını yazın.");
  if (!v.teslim_alan_id) throw new Error("Müşteriden teslim alan firma personelini seçin.");
  if (!v.tarih) throw new Error("Kabul tarihini girin.");
  return {
    ...srvMetinler(v, ["sahip_ad", "telefon", "getiren", "irtibat_ad", "irtibat_telefon", "takip_tarihi", "not"]),
    ...srvZamanVeri(v), cari_id: srvId(v.cari_id), teslim_alan_id: srvId(v.teslim_alan_id), sorumlu_id: srvId(v.sorumlu_id),
    ...(t.benzer_onay ? {benzer_onay: true} : {}),
    satirlar: v.satirlar.map(x => {
      if (!String(x.urun_adi || "").trim()) throw new Error("Ürün adını yazın.");
      const q = ondalik(x.miktar, "Miktar");
      if (sabit(q) <= 0n) throw new Error("Miktar sıfırdan büyük olmalıdır.");
      return {
        ...srvMetinler(x, ["urun_adi", "marka", "model", "seri_no", "barkod", "birim", "ariza", "gozlem", "hasar", "garanti"]),
        stok_id: srvId(x.stok_id), miktar: q,
        aksesuarlar: x.aksesuarlar.filter(a => String(a.ad || "").trim()).map(a => ({ad: a.ad.trim(), miktar: ondalik(a.miktar, "Aksesuar miktarı")}))
      };
    })
  };
}

function srvKabulForm(kok, t, sec) {
  const v = t.veri;
  const govde = el("div");
  kok.append(govde);
  const yeniden = () => { otomatikKaydet(t); cizF(); };
  function cizF() {
    const sahip = srvAlan(t, v, "sahip_ad", "Ürün sahibi (müşteri) *", {maxlength: 200});
    sahip.addEventListener("input", () => { t.cari.unvan = v.sahip_ad || "Yeni servis kabulü"; });
    govde.replaceChildren(
      kart(el("h3", {}, "Müşteri"),
        v.cari_id ? el("div", {}, bilgi("Cari kart", v.cari_unvan),
          v.ortak ? el("div", {class: "uyari"}, "Ortak cari kartı. Gerçek ürün sahibini ve telefonunu ayrıca yazın.") : null,
          btn("Cari bağlantısını kaldır", () => { Object.assign(v, {cari_id: null, cari_unvan: "", ortak: false}); yeniden(); }, "tam"))
          : sec.yetki.cari ? btn("Cari kart seç (isteğe bağlı)", () => srvCariAra(c => {
            Object.assign(v, {cari_id: c.id, cari_unvan: c.unvan, ortak: c.ortak, sahip_ad: c.ortak ? "" : c.unvan, telefon: c.telefon || ""});
            t.cari.unvan = v.sahip_ad || "Yeni servis kabulü"; yeniden();
          }), "tam") : null,
        sahip, srvAlan(t, v, "telefon", "Telefon", {type: "tel", maxlength: 40}),
        srvAlan(t, v, "getiren", "Ürünü getiren kişi"),
        el("details", {class: "filtre", open: !!(v.irtibat_ad || v.irtibat_telefon)}, el("summary", {}, "Farklı teslim irtibatı"),
          srvAlan(t, v, "irtibat_ad", "İrtibat kişisi"), srvAlan(t, v, "irtibat_telefon", "İrtibat telefonu", {type: "tel"}))),
      kart(el("h3", {}, "Kabul"), srvPersonel(t, sec, "teslim_alan_id", "Müşteriden teslim alan firma personeli *"),
        srvZamanAlan(t, "Kabul tarihi *"), srvPersonel(t, sec, "sorumlu_id", "Sorumlu personel"),
        srvAlan(t, v, "takip_tarihi", "Sonraki takip tarihi", {type: "date"}),
        srvKucuk("Kaydı giren kullanıcı: " + (sec.kullanici || "—"))));
    v.satirlar.forEach((x, i) => {
      govde.append(kart(el("h3", {}, `Ürün ${i + 1}`),
        x.stok_id ? el("div", {}, bilgi("Stok kartı", x.stok_kodu), btn("Stok bağlantısını kaldır", () => { x.stok_id = null; yeniden(); }, "tam"))
          : sec.yetki.stok ? btn("Stok kartıyla eşleştir (isteğe bağlı)", () => srvAra("Stok kartı seçin", "servis/stok",
            s => `${s.stok_adi} · ${s.stok_kodu}`, s => {
              Object.assign(x, {stok_id: s.id, stok_kodu: s.stok_kodu, urun_adi: s.stok_adi, marka: s.marka, model: s.model,
                barkod: s.barkod, birim: s.birim || x.birim}); yeniden();
            }), "tam") : null,
        srvAlan(t, x, "urun_adi", "Ürün adı *", {maxlength: 250}),
        el("div", {class: "izgara"}, srvAlan(t, x, "miktar", "Miktar *", {inputmode: "decimal"}), srvAlan(t, x, "birim", "Birim *")),
        srvAlan(t, x, "ariza", "Müşterinin bildirdiği arıza", {uzun: true}),
        srvAlan(t, x, "seri_no", "Seri no (varsa)"),
        el("details", {class: "filtre", open: !!(x.marka || x.model || x.gozlem || x.hasar)}, el("summary", {}, "Diğer ürün bilgileri"),
          srvAlan(t, x, "marka", "Marka"), srvAlan(t, x, "model", "Model"), srvAlan(t, x, "barkod", "Ürün barkodu"),
          srvAlan(t, x, "gozlem", "İlk gözlem", {uzun: true}), srvAlan(t, x, "hasar", "Görünür hasar", {uzun: true, maxlength: 1000}),
          srvSec(t, x, "garanti", "Garanti", Object.entries(sec.garanti))),
        x.aksesuarlar.map((a, j) => el("div", {class: "satir"},
          el("div", {class: "buyu"}, srvAlan(t, a, "ad", "Aksesuar")),
          el("div", {class: "buyu"}, srvAlan(t, a, "miktar", "Adet", {inputmode: "decimal"})),
          btn("Sil", () => { x.aksesuarlar.splice(j, 1); yeniden(); }, "tehlike"))),
        btn("+ Aksesuar", () => { x.aksesuarlar.push({ad: "", miktar: "1"}); yeniden(); }, "tam"),
        srvFotoListesi(t, f => f.yerel === x.yerel, () => ({yerel: x.yerel}), () => x.urun_adi || `Ürün ${i + 1}`),
        v.satirlar.length > 1 ? btn("Ürünü çıkar", () => {
          v.satirlar.splice(i, 1); t.fotolar = t.fotolar.filter(f => f.yerel !== x.yerel); yeniden();
        }, "tehlike tam") : null));
    });
    govde.append(btn("+ Aynı müşteriden başka ürün", () => { v.satirlar.push(srvYeniSatir()); yeniden(); }, "tam"),
      srvAlan(t, v, "not", "Not", {uzun: true}));
  }
  cizF();
  if (t.hata && t.hata.kod === "benzer_kayit") {
    const c = el("input", {type: "checkbox", checked: !!t.benzer_onay, onchange: e => { t.benzer_onay = e.target.checked; otomatikKaydet(t); }});
    srvEkle(kok, ((t.hata.detay && t.hata.detay.adaylar) || []).map(a =>
      btn(`Mevcut kaydı aç: ${a.takip_no} · ${a.urun_adi} · ${a.sahip_ad}`, () => git("servisKart", {id: a.kabul_id, satir: a.satir_id}), "tam")),
      el("label", {class: "check"}, c, "Bu ayrı bir kabul, yine de kaydet"));
  }
  kok.append(btn("Kabulü tamamla", () => {
    const veri = srvKabulVeri(t);
    for (const f of t.fotolar) f.sira = v.satirlar.findIndex(x => x.yerel === f.yerel);
    t.cari.unvan = veri.sahip_ad;
    const p = sec.personeller.find(p => p.id === veri.teslim_alan_id);
    srvOnayla(t, "Kabulü onaylayın", [bilgi("Ürün sahibi", veri.sahip_ad), bilgi("Teslim alan personel", p && p.ad),
      bilgi("Kabul zamanı", srvZaman(veri.tarih, veri.saat)),
      veri.satirlar.map(x => bilgi(x.urun_adi, `${miktar(x.miktar)} ${x.birim}`))], veri);
  }, "ana tam", {disabled: !servisYetki("kabul")}));
}

// ---------------------------------------------------------------- hareket
function srvAdaylar(k, sec, tur) {
  return k.satirlar.flatMap(x => x.ozet.konumlar.filter(a => (sec.izinli[tur] || []).includes(a.tur)).map(a => ({x, a})));
}
async function srvMevcut(tur, kid, islem, sid) {
  return (await srvTaslaklar(kid)).find(t => t.tur === tur && t.veri.tur === islem && (t.veri.satir_id || null) === (sid || null));
}
const srvOzetKart = k => ({id: k.id, zaman: k.zaman, sahip_ad: k.sahip_ad, sahip_surum: k.sahip_surum,
  sorumlu_id: k.sorumlu_id, sorumlu_ad: k.sorumlu_ad, teklif: k.mali.aktif});

async function srvHareketBaslat(k, sec, tur, secili) {
  const m = await srvMevcut("servis_hareket", k.id, tur);
  if (m) return git("servisForm", {id: m.id});
  const adaylar = srvAdaylar(k, sec, tur);
  const ilk = adaylar.find(c => c.x.id === secili) || adaylar[0];
  const kalemler = adaylar.map(c => ({
    satir_id: c.x.id, varlik: c.a.varlik, kaynak: c.a.konum, urun: c.a.urun, seri: c.a.seri_no, yer: c.a.ad,
    birim: c.x.birim, mevcut: c.a.miktar, miktar: girisMetni(c.a.miktar), secili: c === ilk,
    aks: c.x.ozet.aksesuarlar.filter(a => a.dagilim[c.a.konum]).map(a => ({id: a.id, ad: a.ad,
      mevcut: a.dagilim[c.a.konum], miktar: girisMetni(a.dagilim[c.a.konum])}))
  }));
  const t = await srvTaslak("servis_hareket", k.sahip_ad, {
    id: k.id, surum: k.surum, tur, ...srvSimdi(sec), kalemler, hazir: "1",
    personel_id: sec.roller[tur] ? sec.benim_personel_id || "" : "",
    servis_ad: tur === "GONDER" ? ilk.x.veri.onerilen_servis || "" : ""
  }, {takip_no: k.takip_no, ozet: SERVIS_HAREKET[tur], kart: srvOzetKart(k), fotolar: []});
  await git("servisForm", {id: t.id});
}

function srvHareketVeri(t, sec) {
  const v = t.veri, tur = v.tur;
  const kalemler = v.kalemler.filter(c => c.secili).map(c => {
    const q = ondalik(c.miktar, "Miktar");
    if (sabit(q) <= 0n || sabit(q) > sabit(c.mevcut)) throw new Error(`${c.urun}: miktar 0'dan büyük ve en fazla ${miktar(c.mevcut)} olmalı.`);
    const aksesuarlar = {};
    for (const a of c.aks) {
      const n = ondalik(a.miktar || "0", "Aksesuar miktarı");
      if (sabit(n) < 0n || sabit(n) > sabit(a.mevcut)) throw new Error(`${a.ad}: en fazla ${miktar(a.mevcut)} aktarılabilir.`);
      if (sabit(n) > 0n) aksesuarlar[a.id] = n;
    }
    return {satir_id: c.satir_id, varlik: c.varlik, kaynak: c.kaynak, miktar: q, aksesuarlar};
  });
  if (!kalemler.length) throw new Error("En az bir ürün seçin.");
  if (!v.tarih) throw new Error("İşlem tarihini girin.");
  const r = {id: v.id, surum: v.surum, tur, ...srvZamanVeri(v), kalemler,
    ...srvMetinler(v, ["karsi_kisi", "referans", "dis_fis_no", "aciklama", "sonuc", "teshis", "teyit", "yetki_teyit", "eksik_gerekce", "eksik_teyit"])};
  if (sec.roller[tur]) {
    if (!v.personel_id) throw new Error(sec.roller[tur] + " seçilmelidir.");
    r.personel_id = srvId(v.personel_id);
  }
  if (tur === "GONDER" || tur === "YONLENDIR") {
    if (!String(v.servis_ad || "").trim()) throw new Error("Servis firmasını yazın.");
    Object.assign(r, srvMetinler(v, ["servis_ad", "servis_tel", "hedef_donus"]));
    if (v.servis_cari_id) r.servis_cari_id = v.servis_cari_id;
    if (v.kargo) Object.assign(r, {kargo: true}, srvMetinler(v, ["kargo_firma", "kargo_no"]));
  }
  if (tur === "TESLIM" || tur === "DOGRUDAN") {
    if (!r.karsi_kisi) throw new Error("Ürünü teslim alan kişinin adını yazın.");
    r.sahip_surum = t.kart.sahip_surum;
  }
  if (tur === "KONTROL") r.hazir = v.hazir === "1";
  return r;
}

function srvHareketForm(kok, t, sec) {
  const v = t.veri, tur = v.tur;
  const teslim = tur === "TESLIM" || tur === "DOGRUDAN";
  const fotoKutu = el("div");
  const fotoCiz = () => {
    const ids = [...new Set(v.kalemler.filter(c => c.secili).map(c => c.satir_id))];
    t.fotolar = t.fotolar.filter(f => ids.includes(f.satir_id));
    fotoKutu.replaceChildren(...ids.map(id => {
      const ad = v.kalemler.find(c => c.satir_id === id).urun;
      return kart(el("h3", {}, "Fotoğraf: " + ad), srvFotoListesi(t, f => f.satir_id === id, () => ({satir_id: id}), () => ad));
    }));
  };
  for (const c of v.kalemler) {
    const ic = el("div", {hidden: !c.secili}, srvAlan(t, c, "miktar", `Miktar (en fazla ${miktar(c.mevcut)} ${c.birim})`, {inputmode: "decimal"}),
      c.aks.map(a => srvAlan(t, a, "miktar", `${a.ad} (en fazla ${miktar(a.mevcut)})`, {inputmode: "decimal"})));
    const kutu = el("input", {type: "checkbox", checked: c.secili, onchange: e => {
      c.secili = e.target.checked; ic.hidden = !c.secili; fotoCiz(); otomatikKaydet(t);
    }});
    kok.append(kart(el("label", {class: "check"}, kutu, c.urun + (c.seri ? " · " + c.seri : "")), srvKucuk("Kaynak: " + c.yer), ic));
  }
  const f = kart(srvZamanAlan(t, "İşlem tarihi *"));
  if (tur === "GONDER" || tur === "YONLENDIR") {
    const hedef = el("div");
    const hedefCiz = () => hedef.replaceChildren(
      v.servis_cari_id ? el("div", {}, bilgi("Servis carisi", v.servis_ad),
        btn("Cari bağlantısını kaldır", () => { v.servis_cari_id = null; otomatikKaydet(t); hedefCiz(); }, "tam"))
        : el("div", {}, srvAlan(t, v, "servis_ad", "Servis / tedarikçi firması *", {maxlength: 150}),
          sec.yetki.cari ? btn("Cariden seç", () => srvCariAra(c => {
            Object.assign(v, {servis_cari_id: c.id, servis_ad: c.unvan, servis_tel: c.telefon || ""});
            otomatikKaydet(t); hedefCiz();
          }), "tam") : null),
      srvAlan(t, v, "servis_tel", "Servis telefonu", {type: "tel"}));
    hedefCiz();
    const kargo = el("div", {hidden: !v.kargo}, srvAlan(t, v, "kargo_firma", "Kargo firması *"), srvAlan(t, v, "kargo_no", "Kargo takip no"),
      srvKucuk("Ürün yolda görünür. Servisin teslim aldığı tarih ayrıca kaydedilir."));
    f.append(hedef, el("label", {class: "check"}, el("input", {type: "checkbox", checked: !!v.kargo, onchange: e => {
      v.kargo = e.target.checked; kargo.hidden = !v.kargo; otomatikKaydet(t);
    }}), "Kargo ile gönderiliyor"), kargo, srvAlan(t, v, "dis_fis_no", "Dış servis fiş no"),
      srvAlan(t, v, "hedef_donus", "Hedef dönüş tarihi", {type: "date"}));
  }
  if (sec.roller[tur]) f.append(srvPersonel(t, sec, "personel_id", sec.roller[tur] + " *"));
  if (SERVIS_KARSI[tur]) {
    const karsi = srvAlan(t, v, "karsi_kisi", SERVIS_KARSI[tur], {maxlength: 200});
    f.append(karsi);
    if (teslim) f.append(btn(`Ürün sahibi alıyor: ${t.kart.sahip_ad}`, () => {
      v.karsi_kisi = t.kart.sahip_ad; karsi.querySelector("input").value = v.karsi_kisi; otomatikKaydet(t);
    }, "tam"), srvAlan(t, v, "yetki_teyit", `Başkası alıyorsa ${t.kart.sahip_ad} adına teslim yetkisi`, {maxlength: 300}));
  }
  if (teslim) f.append(srvAlan(t, v, "teyit", tur === "DOGRUDAN" ? "Teslim teyidi *" : "Teslim teyidi", {maxlength: 300}));
  if (tur === "SERVIS_ALDI" || tur === "DONUS") f.append(srvAlan(t, v, "dis_fis_no", "Dış servis fiş no"));
  if (["DONUS", "DOGRUDAN", "KONTROL"].includes(tur)) {
    f.append(srvSec(t, v, "sonuc", "Servis sonucu", [["", "Belirtilmedi"], ...Object.entries(sec.sonuclar)]));
    if (tur !== "KONTROL") f.append(srvAlan(t, v, "teshis", "Servis teşhisi / raporu", {uzun: true}));
  }
  if (tur === "KONTROL") f.append(srvSec(t, v, "hazir", "Kontrol sonrası", [["1", "Teslime hazır"], ["0", "Hazır değil"]]));
  f.append(srvAlan(t, v, "aciklama", tur === "KONTROL" ? "Kontrol sonucu *" : "Açıklama", {uzun: true}),
    srvAlan(t, v, "referans", "Belge referansı", {maxlength: 120}));
  if (teslim) f.append(el("details", {class: "filtre", open: !!(t.hata && t.hata.kod === "eksik_aksesuar") || !!v.eksik_gerekce},
    el("summary", {}, "Eksik aksesuarla teslim"), srvAlan(t, v, "eksik_gerekce", "Gerekçe", {maxlength: 500}),
    srvAlan(t, v, "eksik_teyit", "Teyit", {maxlength: 300})));
  fotoCiz();
  kok.append(f, fotoKutu, btn(SERVIS_HAREKET[tur], () => {
    const r = srvHareketVeri(t, sec);
    const p = sec.personeller.find(p => p.id === r.personel_id);
    srvOnayla(t, SERVIS_HAREKET[tur], [bilgi("Kayıt", t.takip_no), bilgi("Ürün sahibi", t.kart.sahip_ad),
      r.kalemler.map((c, i) => { const k = v.kalemler.filter(x => x.secili)[i]; return bilgi(`${k.urun} (${k.yer})`, `${miktar(c.miktar)} ${k.birim}`); }),
      bilgi("Hedef servis", r.servis_ad), bilgi(sec.roller[tur] || "", p && p.ad), bilgi("Karşı taraf", r.karsi_kisi),
      bilgi("Zaman", srvZaman(r.tarih, r.saat))], r);
  }, "ana tam", {disabled: !servisYetki("teslim")}));
}

// ---------------------------------------------------------------- bilgi güncelleme
async function srvGuncelBaslat(k, sec, tur, x) {
  const m = await srvMevcut("servis_guncelle", k.id, tur, x && x.id);
  if (m) return git("servisForm", {id: m.id});
  const v = {id: k.id, surum: k.surum, tur, ...srvSimdi(sec), personel_id: sec.benim_personel_id || "", kanal: "Telefon"};
  if (x) Object.assign(v, {satir_id: x.id, islem_durumu: x.veri.islem_durumu || "", sonuc: x.veri.sonuc || "",
    teshis: x.veri.teshis || "", garanti: x.veri.garanti || "DOGRULANMADI"});
  if (tur === "TAKIP") Object.assign(v, {sorumlu_id: k.sorumlu_id || "", takip_tarihi: k.takip_tarihi || "", takip_saati: srvSaat(k.takip_saati)});
  if (tur.startsWith("TEKLIF")) v.teklif_surum = k.mali.aktif.surum;
  const t = await srvTaslak("servis_guncelle", k.sahip_ad, v,
    {takip_no: k.takip_no, ozet: SERVIS_GUNCEL[tur] + (x ? ": " + x.urun_adi : ""), kart: srvOzetKart(k)});
  await git("servisForm", {id: t.id});
}

function srvGuncelForm(kok, t, sec) {
  const v = t.veri, tur = v.tur;
  const f = kart();
  const aciklama = ad => srvAlan(t, v, "aciklama", ad, {uzun: true});
  const r = {id: v.id, surum: v.surum, tur};
  let topla;
  if (tur === "DURUM") {
    f.append(srvKucuk("Bu bilgi ürünün fiziksel konumunu değiştirmez."),
      srvSec(t, v, "islem_durumu", "İşlem durumu", Object.entries(sec.durumlar)), aciklama("Açıklama"));
    topla = () => ({satir_id: v.satir_id, islem_durumu: v.islem_durumu});
  } else if (tur === "SONUC") {
    const s = [["", "Belirtilmedi"], ...Object.entries(sec.sonuclar)];
    if (v.sonuc === "DEGISTI") s.push(["DEGISTI", "Ürün Değiştirildi"]);
    f.append(srvKucuk("Sonuç yazmak ürünü teslim edilmiş saymaz."), srvSec(t, v, "sonuc", "Servis sonucu", s),
      srvAlan(t, v, "teshis", "Servis teşhisi", {uzun: true}), srvSec(t, v, "garanti", "Garanti", Object.entries(sec.garanti)),
      aciklama("Açıklama"));
    topla = () => ({satir_id: v.satir_id, sonuc: v.sonuc, teshis: v.teshis, garanti: v.garanti});
  } else if (tur === "NOT") {
    f.append(aciklama("İç not *"));
    topla = () => ({});
  } else if (tur === "TAKIP") {
    const p = [["", "Belirlenmemiş"], ...sec.personeller.map(p => [p.id, p.ad])];
    if (t.kart.sorumlu_id && !sec.personeller.some(p => p.id === t.kart.sorumlu_id)) p.push([t.kart.sorumlu_id, t.kart.sorumlu_ad]);
    f.append(srvSec(t, v, "sorumlu_id", "Sorumlu personel", p), srvAlan(t, v, "takip_tarihi", "Takip tarihi", {type: "date"}),
      srvAlan(t, v, "takip_saati", "Takip saati (isteğe bağlı)", {type: "time"}), aciklama("Açıklama"));
    topla = () => ({sorumlu_id: srvId(v.sorumlu_id), takip_tarihi: v.takip_tarihi || null, takip_saati: v.takip_saati || null});
  } else {
    const q = t.kart.teklif;
    if (tur.startsWith("TEKLIF")) f.append(bilgi(`Teklif sürümü ${q.surum}`, para(q.tutar, q.pb)));
    if (tur === "TEKLIF_KARAR") f.append(srvSec(t, v, "karar", "Müşteri kararı *", [["", "Seçin"], ["ONAY", "Onayladı"], ["RET", "Reddetti"]]));
    f.append(srvSec(t, v, "kanal", "Kanal", SERVIS_KANAL), srvAlan(t, v, "kisi", "Görüşülen kişi *"), srvZamanAlan(t, "Tarih *"));
    if (tur === "ILETISIM") f.append(srvAlan(t, v, "sonuc_metin", "Görüşme sonucu *", {maxlength: 500}));
    if (tur !== "TEKLIF_BILDIR") f.append(srvPersonel(t, sec, "personel_id", "Kaydeden personel *"), aciklama("Açıklama"));
    topla = () => ({...srvZamanVeri(v), kanal: v.kanal, kisi: v.kisi || "",
      ...(tur === "ILETISIM" ? {sonuc_metin: v.sonuc_metin || ""} : {teklif_surum: v.teklif_surum}),
      ...(tur === "TEKLIF_KARAR" ? {karar: v.karar || ""} : {}),
      ...(tur !== "TEKLIF_BILDIR" ? {personel_id: srvId(v.personel_id)} : {})});
  }
  const b = btn("Kaydet", async () => {
    Object.assign(r, topla());
    if (tur !== "TEKLIF_BILDIR") r.aciklama = v.aciklama || "";
    b.disabled = true;
    try { await gonder(t, r); } finally { b.disabled = false; }
  }, "ana tam", {disabled: !servisYetki("teslim")});
  kok.append(f, b);
}
