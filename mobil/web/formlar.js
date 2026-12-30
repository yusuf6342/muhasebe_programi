"use strict";
const DURUMLAR = {
  taslak: "Taslak", bekliyor: "Gönderim bekliyor", dogrulaniyor: "Sonucu doğrulanıyor",
  kaydedildi: "Kaydedildi", hata: "Hata", mutabakat: "Mutabakat gerekli"
};
let kayitZinciri = Promise.resolve();

function taslakAnahtari(t) {
  return `taslak:${t.kullanici}|${t.firma_uid}|${t.id}`;
}
function taslakYaz(t) {
  const key = S.key;
  if (!key || t.kullanici !== kullaniciKapsami()) return Promise.reject(new Error("Taslak kaydedilemedi: oturum kapalı."));
  const kopya = JSON.parse(JSON.stringify(t));
  kopya.guncelleme = Date.now();
  const p = kayitZinciri.catch(() => {}).then(async () => {
    await Depo.yaz(taslakAnahtari(kopya), await Depo.sifrele(key, kopya));
  });
  kayitZinciri = p;
  return p.catch(e => {
    const m = "Taslak cihaza kaydedilemedi. Depolama alanını kontrol edin; bu ekranı kapatmayın.";
    const uyari = $("taslakDurum");
    if (uyari) { uyari.className = "hata"; uyari.textContent = m; }
    bildir(m);
    throw e;
  });
}
async function taslaklariBekle() {
  await kayitZinciri;
}
async function taslakListesi() {
  if (!S.key || !S.firma) return [];
  await kayitZinciri.catch(() => {});
  const prefix = `taslak:${firmaKapsami()}|`;
  const sonuc = [];
  const key = S.key;
  for (const k of await Depo.anahtarlar()) {
    if (!String(k).startsWith(prefix)) continue;
    const v = await Depo.al(k);
    if (v) sonuc.push(await Depo.coz(key, v));
  }
  return sonuc.sort((a, b) => b.guncelleme - a.guncelleme);
}
async function taslakAl(id) {
  await kayitZinciri.catch(() => {});
  const v = await Depo.al(`taslak:${firmaKapsami()}|${id}`);
  if (!v || !S.key) throw new Error("Taslak bulunamadı.");
  return Depo.coz(S.key, v);
}
async function taslakOlustur(tur, cari, veri) {
  const t = {
    id: uid(), tur, durum: "taslak", anahtar: uid(), nesil: S.nesil,
    kullanici: kullaniciKapsami(), firma_id: S.firma.id, firma_uid: S.firma.uid,
    donem_id: S.donem, cari: {id: cari.id, unvan: cari.unvan}, veri,
    olusturma: Date.now()
  };
  await taslakYaz(t);
  await git(tur === "tahsilat" ? "tahsilatForm" : "siparisForm", {id: t.id});
  return t;
}
function otomatikKaydet(t) {
  const d = $("taslakDurum");
  if (d) { d.className = "kucuk soluk"; d.textContent = "Taslak kaydediliyor…"; }
  taslakYaz(t).then(() => {
    const e = $("taslakDurum");
    if (e) { e.className = "kucuk soluk"; e.textContent = "Taslak bu cihazda şifreli olarak kaydedildi."; }
  }).catch(() => {});
}
function bagla(t, alanAdi, kontrol, olay = "input") {
  kontrol.addEventListener(olay, () => {
    t.veri[alanAdi] = kontrol.value;
    otomatikKaydet(t);
  });
  return kontrol;
}
function kilitli(t) {
  return !["taslak", "hata"].includes(t.durum);
}
function baglam(t) { return {firma_id: t.firma_id, donem_id: t.donem_id}; }

async function yeniSiparis(c) {
  const depo = S.ben.depolar.find(d => d.varsayilan) || S.ben.depolar[0];
  const g = simdiTR().tarih;
  return taslakOlustur("siparis", c, {
    cari_id: c.id, depo_id: depo ? depo.id : "", tarih: g, termin_tarihi: g,
    teslimat_adresi: [c.adres, c.ilce, c.il].filter(Boolean).join(", "),
    teslim_sekli: S.ben.teslim_sekilleri[0] || "", aciklama: "", para_birimi: "TRY", satirlar: []
  });
}
async function siparisDuzenle(s) {
  const mevcut = (await taslakListesi()).find(t => t.tur === "siparis_duzenle" &&
    t.veri.siparis_id === s.id && t.durum !== "kaydedildi");
  if (mevcut) return git("siparisForm", {id: mevcut.id});
  const satirlar = [];
  for (const r of s.satirlar) {
    if (!r.stok_id) throw new Error("Siparişte mobil olarak düzenlenemeyen bir satır var.");
    let birimler = [{birim: r.birim, carpan: "1", fiyat: r.birim_fiyat}];
    try {
      const u = await api(`stok/${r.stok_id}` + qs({cari_id: s.cari_id, para_birimi: s.para_birimi}));
      birimler = u.birimler;
    } catch (e) { if (e.status !== 0) throw e; }
    satirlar.push({
      id: r.id, stok_id: r.stok_id, urun_adi: r.urun_adi, birim: r.birim,
      miktar: girisMetni(r.miktar), birim_fiyat: girisMetni(r.birim_fiyat),
      iskonto: girisMetni(r.iskonto || "0"), iskonto_2: String(r.iskonto_2 || "0"),
      iskonto_3: String(r.iskonto_3 || "0"), manuel_fiyat: false,
      kdv_orani: r.kdv_orani, kdv_dahil: !!r.kdv_dahil, birimler
    });
  }
  return taslakOlustur("siparis_duzenle", {id: s.cari_id, unvan: s.cari}, {
    siparis_id: s.id, surum: s.surum, cari_id: s.cari_id, depo_id: s.depo_id || "",
    sube_id: s.sube_id, tarih: s.tarih, termin_tarihi: s.termin_tarihi || s.tarih,
    teslimat_adresi: s.teslimat_adresi || "", teslim_sekli: s.teslim_sekli || "",
    aciklama: s.aciklama || "", para_birimi: s.para_birimi, satirlar
  });
}

function siparisVerisi(t) {
  const v = t.veri;
  const d = {
    cari_id: v.cari_id, depo_id: Number(v.depo_id), tarih: v.tarih,
    termin_tarihi: v.termin_tarihi, teslimat_adresi: v.teslimat_adresi || "",
    teslim_sekli: v.teslim_sekli || "", aciklama: v.aciklama || "",
    para_birimi: v.para_birimi || "TRY",
    satirlar: v.satirlar.map(r => {
      const x = {
        stok_id: r.stok_id, birim: r.birim, miktar: ondalik(r.miktar, "Miktar"),
        iskonto: ondalik(r.iskonto || "0", "İskonto"),
        iskonto_2: String(r.iskonto_2 || "0"), iskonto_3: String(r.iskonto_3 || "0"),
        manuel_fiyat: !!r.manuel_fiyat
      };
      if (r.id) x.id = r.id;
      if (r.birim_fiyat !== "" && r.birim_fiyat !== null && r.birim_fiyat !== undefined)
        x.birim_fiyat = ondalik(r.birim_fiyat, "Birim fiyat");
      return x;
    })
  };
  if (v.sube_id) d.sube_id = v.sube_id;
  if (v.siparis_id) { d.siparis_id = v.siparis_id; d.surum = v.surum; }
  if (!d.depo_id) throw new Error("Depo seçin.");
  if (!d.satirlar.length) throw new Error("En az bir ürün ekleyin.");
  return d;
}

function subeSecimi(t) {
  const subeler = S.ben.subeler || [];
  if (subeler.length < 2) return null;
  const k = secim([["", "Varsayılan şube"], ...subeler.map(s => [s.id, s.ad])], t.veri.sube_id || "");
  if (t.tur === "siparis_duzenle" && t.veri.sube_id) k.options[0].disabled = true;
  k.addEventListener("change", () => {
    if (k.value) t.veri.sube_id = Number(k.value);
    else delete t.veri.sube_id;
    otomatikKaydet(t);
  });
  return alan("Şube", k);
}

function ayniSayi(a, b) {
  try { return sabit(ondalik(a || "0")) === sabit(ondalik(b || "0")); }
  catch (_) { return false; }
}

EKRAN.siparisForm = async (kok, view, aktif) => {
  const t = await taslakAl(view.id);
  if (!aktif()) return;
  if (kilitli(t)) { kok.append(await gonderimGorunumu(t)); return; }
  const v = t.veri;
  kok.append(el("h1", {}, t.tur === "siparis_duzenle" ? "Siparişi düzenle" : "Yeni sipariş"));
  kok.append(hataKutusu(t) || "", el("div", {id: "taslakDurum", class: "kucuk soluk"}, "Taslak"));
  const depo = secim([["", "Depo seçin"], ...S.ben.depolar.map(d => [d.id, d.ad])], v.depo_id);
  bagla(t, "depo_id", depo, "change");
  const paraBirimi = secim(["TRY", "USD", "EUR"], v.para_birimi || "TRY");
  if (![...paraBirimi.options].some(o => o.value === v.para_birimi)) {
    paraBirimi.append(el("option", {value: v.para_birimi}, v.para_birimi));
    paraBirimi.value = v.para_birimi;
  }
  const kurAlan = el("div", {class: "kucuk soluk"});
  async function kurGoster() {
    kurAlan.textContent = "Para birimi: " + v.para_birimi;
    if (v.para_birimi === "TRY") return;
    try {
      const k = await api("kur" + qs({para_birimi: v.para_birimi}));
      kurAlan.textContent = `Kur: ${miktar(k.kur)} · ${tarihYaz(k.kur_tarihi)} · ${k.kur_kaynagi || "Kaynak belirtilmemiş"}`;
    } catch (e) { kurAlan.textContent = e.message; }
  }
  paraBirimi.addEventListener("change", async () => {
    const eski = v.para_birimi;
    try {
      const yeni = paraBirimi.value;
      const urunler = await Promise.all(v.satirlar.map(r =>
        api(`stok/${r.stok_id}` + qs({cari_id: v.cari_id, para_birimi: yeni}))));
      v.para_birimi = yeni;
      v.satirlar.forEach((r, i) => {
        r.birimler = urunler[i].birimler;
        const b = r.birimler.find(x => x.birim === r.birim);
        r.birim_fiyat = b && b.fiyat != null ? girisMetni(b.fiyat) : "";
        r.manuel_fiyat = false;
        delete r.id;
      });
      await taslakYaz(t);
      await kurGoster();
      satirCiz(); onizle();
    } catch (e) { paraBirimi.value = eski; bildir(e.message); }
  });
  kok.append(kart(el("h3", {}, t.cari.unvan), subeSecimi(t), alan("Depo", depo),
    el("div", {class: "izgara"},
      alan("Sipariş tarihi", bagla(t, "tarih", input(v.tarih, {type: "date"}))),
      alan("Para birimi", paraBirimi)), kurAlan));
  kurGoster();

  const satirlar = el("div");
  const toplam = el("div", {class: "toplam"}, el("span", {}, "Genel toplam"), el("strong", {class: "orta"}, "—"));
  const onizlemeMesaj = el("div");
  let timer, onizlemeNo = 0;

  async function onizleSimdi() {
    const n = ++onizlemeNo;
    if (!v.satirlar.length) { toplam.lastChild.textContent = para("0", v.para_birimi); return; }
    try {
      const r = (await post("siparis/onizleme", siparisVerisi(t), baglam(t))).veri;
      if (n !== onizlemeNo) return;
      toplam.lastChild.textContent = para(r.toplamlar.genel_toplam, r.para_birimi);
      onizlemeMesaj.replaceChildren(...(r.farklar || []).map(f =>
        el("div", {class: "uyari"}, `${f.urun}: fiyat ${para(f.eski_fiyat, r.para_birimi)} → ${para(f.yeni_fiyat, r.para_birimi)}`)));
    } catch (e) {
      if (n === onizlemeNo) {
        toplam.lastChild.textContent = "—";
        onizlemeMesaj.replaceChildren(el("div", {class: "kucuk soluk"}, e.message));
      }
    }
  }
  function onizle() { clearTimeout(timer); timer = setTimeout(onizleSimdi, 350); }

  async function urunEkle(u, birim, barkodlu = false) {
    const detay = await api(`stok/${u.id}` + qs({cari_id: v.cari_id, para_birimi: v.para_birimi, depo_id: v.depo_id || ""}));
    if (!detay.aktif) throw new Error("Ürün pasif.");
    const ad = birim || detay.birim;
    const b = detay.birimler.find(x => x.birim === ad);
    if (!b) throw new Error("Ürün birimi bulunamadı.");
    if (b.satis === false) throw new Error("Bu birim satışta kullanılamaz.");
    if (b.fiyat === null || b.fiyat === undefined) throw new Error(`${detay.ad}: satış fiyatı tanımlı değil.`);
    const fiyat = girisMetni(b.fiyat);
    const mevcut = v.satirlar.find(r => r.stok_id === detay.id && r.birim === ad &&
      ayniSayi(r.birim_fiyat, fiyat) && ayniSayi(r.iskonto, "0") &&
      sabit(r.iskonto_2 || "0") === 0n && sabit(r.iskonto_3 || "0") === 0n && !r.kdv_dahil);
    if (mevcut) {
      mevcut.miktar = girisMetni(cozSabit(sabit(ondalik(mevcut.miktar, "Miktar")) + sabit("1")));
    } else {
      v.satirlar.push({
        stok_id: detay.id, urun_adi: detay.ad, birim: ad, miktar: "1",
        birim_fiyat: fiyat, iskonto: "0", iskonto_2: "0", iskonto_3: "0",
        manuel_fiyat: false, kdv_orani: detay.kdv_orani, kdv_dahil: false, birimler: detay.birimler
      });
    }
    await taslakYaz(t);
    satirCiz(); onizle();
    return detay;
  }

  function satirCiz() {
    satirlar.replaceChildren(...v.satirlar.map((r, i) => {
      const birim = secim((r.birimler || [{birim: r.birim}]).filter(b => b.satis !== false || b.birim === r.birim)
        .map(b => [b.birim, b.birim]), r.birim);
      birim.addEventListener("change", () => {
        r.birim = birim.value;
        const b = (r.birimler || []).find(x => x.birim === r.birim);
        r.birim_fiyat = b && b.fiyat != null ? girisMetni(b.fiyat) : "";
        r.manuel_fiyat = false;
        otomatikKaydet(t); satirCiz(); onizle();
      });
      const degistir = (ad, etiket, disabled = false) => {
        const x = input(r[ad], {inputmode: "decimal", disabled});
        x.addEventListener("input", () => {
          r[ad] = x.value;
          if (ad === "birim_fiyat") r.manuel_fiyat = true;
          otomatikKaydet(t); onizle();
        });
        return alan(etiket, x);
      };
      const b = (r.birimler || []).find(x => x.birim === r.birim);
      return kart(el("div", {class: "arasi"}, el("h3", {}, r.urun_adi),
        btn("Kaldır", () => { v.satirlar.splice(i, 1); otomatikKaydet(t); satirCiz(); onizle(); }, "tehlike")),
        el("div", {class: "izgara"}, alan("Birim", birim), degistir("miktar", "Miktar"),
          degistir("birim_fiyat", `Birim fiyat (${v.para_birimi})`, !yetki("fiyat_degistir")),
          degistir("iskonto", "İskonto %", !yetki("fiyat_degistir"))),
        el("div", {class: "kucuk soluk"},
          `${r.kdv_dahil ? "KDV dahil" : "KDV hariç"} · KDV %${miktar(r.kdv_orani ?? 20)}` +
          (b && sabit(b.carpan) !== sabit("1") ? ` · 1 ${r.birim} = ${miktar(b.carpan)} temel birim` : "")));
    }));
  }

  const arama = input("", {type: "search", placeholder: "Ürün adı veya koduyla ekle", id: "siparisArama"});
  const aramaSonuc = el("div");
  let aramaTimer, aramaNo = 0;
  arama.addEventListener("input", () => {
    clearTimeout(aramaTimer);
    aramaTimer = setTimeout(async () => {
      const n = ++aramaNo;
      if (!arama.value.trim()) { aramaSonuc.replaceChildren(); return; }
      try {
        const r = await api("stok" + qs({q: arama.value, cari_id: v.cari_id, depo_id: v.depo_id || ""}));
        if (n !== aramaNo) return;
        aramaSonuc.replaceChildren(...r.kayitlar.map(u => btn(
          `${u.ad} · ${miktar(u.miktar)} ${u.birim}` + ("fiyat" in u ? " · " + para(u.fiyat) : ""),
          async () => { await urunEkle(u, u.birim); arama.value = ""; aramaSonuc.replaceChildren(); }, "kart tam")));
        if (!r.kayitlar.length) aramaSonuc.append(el("div", {class: "bos"}, "Ürün bulunamadı."));
      } catch (e) { aramaSonuc.replaceChildren(el("div", {class: "hata"}, e.message)); }
    }, 300);
  });
  const barkodIsle = async kod => {
    const r = await api("barkod" + qs({kod, cari_id: v.cari_id}));
    if (!r.urunler.length) return barkodYok(r, kod);
    if (r.urunler.length > 1) {
      kameraKapat();
      urunSecimi(r.urunler, u => urunEkle(u, u.okunan_birim, true));
      return true;
    }
    const u = await urunEkle(r.urunler[0], r.urunler[0].okunan_birim, true);
    return u.ad;
  };
  const elle = input("", {placeholder: "Barkodu elle yazın", autocomplete: "off", "aria-label": "Elle barkod"});
  kok.append(el("h2", {}, "Ürünler"), arama,
    el("div", {class: "satir"}, btn("Kamera ile okut", () => kameraAc(barkodIsle), "ana")),
    el("details", {class: "filtre"}, el("summary", {}, "Elle barkod gir"),
      el("div", {class: "satir"}, el("div", {class: "buyu"}, elle), btn("Ekle", async () => {
        const kod = elle.value.trim();
        if (!kod) return;
        const r = await barkodIsle(kod);
        if (r === false) arama.focus(); else { elle.value = ""; if (typeof r === "string") bildir(r); }
      }))),
    aramaSonuc, satirlar);
  // Kamera düğmesi ile arama arasındaki boşluk.
  const teslimler = [...S.ben.teslim_sekilleri];
  if (v.teslim_sekli && !teslimler.includes(v.teslim_sekli)) teslimler.push(v.teslim_sekli);
  const not = el("textarea", {}, v.aciklama || "");
  const adres = el("textarea", {}, v.teslimat_adresi || "");
  kok.append(el("h2", {}, "Teslimat"), kart(
    alan("Teslimat adresi", bagla(t, "teslimat_adresi", adres)),
    alan("Teslimat türü", bagla(t, "teslim_sekli", secim(teslimler, v.teslim_sekli), "change")),
    alan("Planlanan teslim tarihi", bagla(t, "termin_tarihi", input(v.termin_tarihi, {type: "date"}))),
    alan("Not", bagla(t, "aciklama", not))), onizlemeMesaj, toplam);

  kok.append(btn("Özeti göster", async () => {
    clearTimeout(timer);
    await taslakYaz(t);
    const d = siparisVerisi(t);
    const r = (await post("siparis/onizleme", d, baglam(t))).veri;
    const ozet = [
      el("h2", {}, "Sipariş özeti"),
      kart(bilgi("Cari", r.cari), bilgi("Depo", r.depo), bilgi("Teslimat türü", d.teslim_sekli),
        bilgi("Teslimat adresi", d.teslimat_adresi), bilgi("Teslim tarihi", tarihYaz(d.termin_tarihi)),
        r.para_birimi !== "TRY" ? bilgi("Kur", `${miktar(r.kur)} · ${tarihYaz(r.kur_tarihi)} · ${r.kur_kaynagi || ""}`) : null),
      ...r.satirlar.map(x => kart(el("strong", {}, x.urun_adi),
        el("div", {class: "arasi"}, el("span", {}, `${miktar(x.miktar)} ${x.birim} × ${para(x.birim_fiyat, r.para_birimi)}`),
          el("strong", {}, para(x.toplam, r.para_birimi))))),
      ...(r.uyarilar || []).map(x => el("div", {class: "uyari"}, x)),
      ...(r.farklar || []).map(x => el("div", {class: "uyari"},
        `${x.urun}: fiyat değişti. ${para(x.eski_fiyat, r.para_birimi)} → ${para(x.yeni_fiyat, r.para_birimi)}`)),
      toplamlar(r.toplamlar, r.para_birimi)
    ];
    if (r.farklar && r.farklar.length) {
      ozet.push(btn("Güncel fiyatları taslağa uygula", async () => {
        r.farklar.forEach(f => {
          const x = v.satirlar[f.satir - 1];
          if (x) { x.birim_fiyat = girisMetni(f.yeni_fiyat); x.manuel_fiyat = false; }
        });
        await taslakYaz(t); $("pencere").close(); await ciz();
      }, "ana tam"));
    } else {
      ozet.push(el("p", {class: "kucuk soluk"}, t.tur === "siparis" ? "Yeni sipariş, masaüstü onayı için taslak belge olarak kaydedilir." : ""),
        btn("Onayla ve kaydet", async () => {
          $("pencere").close();
          await gonder(t, {...d, onay_toplam: String(r.toplamlar.genel_toplam)});
        }, "ana tam", {disabled: !S.profil.yazma}));
    }
    if (!S.profil.yazma) ozet.push(el("div", {class: "uyari"}, "Bu bağlantı salt okunur."));
    ozet.push(btn("Düzenlemeye dön", () => $("pencere").close(), "tam"));
    pencereAc(ozet);
  }, "ana tam"));
  satirCiz(); onizle();
};

async function yeniTahsilat(c, fatura = null) {
  const z = simdiTR();
  return taslakOlustur("tahsilat", c, {
    cari_id: c.id, tarih: z.tarih, islem_saati: z.saat, saat_kaynagi: "cihaz",
    tutar: "", para_birimi: "TRY", yontem: "nakit", hesap_id: "", aciklama: "",
    secimler: {}, fatura_id: fatura ? fatura.id : null,
    kaynak_kalemler: fatura ? fatura.acik_kalemler : [], taksit_sayisi: 1, kart_tipi: "KREDI_KARTI"
  });
}

function tahsilatVerisi(t) {
  const v = t.veri;
  const d = {
    cari_id: v.cari_id, tarih: v.tarih, islem_saati: v.islem_saati,
    saat_kaynagi: v.saat_kaynagi || "cihaz", tutar: ondalik(v.tutar),
    para_birimi: v.para_birimi, yontem: v.yontem, hesap_id: Number(v.hesap_id),
    aciklama: v.aciklama || "",
    dagitim: Object.entries(v.secimler || {}).map(([id, tutar]) => ({
      hareket_id: Number(id), tutar: ondalik(tutar, "Kapama payı")
    }))
  };
  if (!d.hesap_id) throw new Error("Tahsilat hesabı seçin.");
  if (v.fatura_id) d.fatura_id = v.fatura_id;
  if (v.sube_id) d.sube_id = Number(v.sube_id);
  if (v.yontem === "pos") {
    d.taksit_sayisi = Number(v.taksit_sayisi || 1);
    d.kart_tipi = v.kart_tipi || "KREDI_KARTI";
  }
  return d;
}

EKRAN.tahsilatForm = async (kok, view, aktif) => {
  const t = await taslakAl(view.id);
  if (!aktif()) return;
  if (kilitli(t)) { kok.append(await gonderimGorunumu(t)); return; }
  const v = t.veri;
  kok.append(el("h1", {}, "Tahsilat al"), hataKutusu(t) || "",
    el("div", {id: "taslakDurum", class: "kucuk soluk"}, "Taslak"));
  let hesaplar = [], acik = null, yuklemeHatasi = null;
  try {
    [hesaplar, acik] = await Promise.all([
      api("tahsilat-hesaplari").then(r => r.hesaplar),
      api(`cari/${v.cari_id}/acik-kalemler`)
    ]);
  } catch (e) { yuklemeHatasi = e; }
  if (!aktif()) return;

  const tutar = bagla(t, "tutar", input(v.tutar, {inputmode: "decimal", placeholder: "0,00"}));
  const yontem = secim([["nakit", "Nakit"], ["havale", "Havale"], ["pos", "Kart / POS kaydı"]], v.yontem);
  const hesap = el("select");
  const pos = el("div");
  function hesapCiz() {
    const uygun = hesaplar.filter(h => h.tur === v.yontem);
    if (!uygun.some(h => String(h.id) === String(v.hesap_id))) v.hesap_id = uygun.length ? uygun[0].id : "";
    hesap.replaceChildren(...(uygun.length ? uygun.map(h => el("option", {value: h.id}, h.ad)) :
      [el("option", {value: ""}, "Uygun hesap yok")]));
    hesap.value = String(v.hesap_id);
    pos.replaceChildren();
    if (v.yontem === "pos") {
      const taksit = secim(Array.from({length: 12}, (_, i) => [i + 1, String(i + 1)]), v.taksit_sayisi || 1);
      taksit.disabled = v.kart_tipi === "BANKA_KARTI";
      taksit.addEventListener("change", () => { v.taksit_sayisi = Number(taksit.value); otomatikKaydet(t); });
      const tip = secim([["KREDI_KARTI", "Kredi Kartı"], ["BANKA_KARTI", "Banka Kartı"]], v.kart_tipi || "KREDI_KARTI");
      tip.addEventListener("change", () => {
        v.kart_tipi = tip.value;
        if (v.kart_tipi === "BANKA_KARTI") v.taksit_sayisi = 1;
        otomatikKaydet(t); hesapCiz();
      });
      pos.append(el("div", {class: "uyari"}, "Bu işlem yalnız muhasebe kaydıdır. Karttan çekim veya banka transferi yapılmaz."),
        el("div", {class: "izgara"}, alan("Kart tipi", tip), alan("Taksit", taksit)));
    }
  }
  yontem.addEventListener("change", () => { v.yontem = yontem.value; hesapCiz(); otomatikKaydet(t); });
  hesap.addEventListener("change", () => { v.hesap_id = Number(hesap.value); otomatikKaydet(t); });
  hesapCiz();
  const saat = input(v.islem_saati, {type: "time", step: "1"});
  saat.addEventListener("input", () => { v.islem_saati = saat.value; v.saat_kaynagi = "kullanici"; otomatikKaydet(t); });
  kok.append(kart(el("h3", {}, t.cari.unvan), subeSecimi(t),
    el("div", {class: "izgara"}, alan("Tutar", tutar),
      alan("Para birimi", secim([["TRY", "TRY — Türk lirası"]], "TRY"))),
    el("div", {class: "izgara"},
      alan("İşlem tarihi", bagla(t, "tarih", input(v.tarih, {type: "date"}))),
      alan("İşlem saati", saat)),
    el("div", {class: "kucuk soluk"}, "Saat kaynağı: " + (v.saat_kaynagi === "kullanici" ? "kullanıcı girişi" : "telefon saati")),
    alan("Ödeme yöntemi", yontem), alan("Kasa / banka / POS hesabı", hesap), pos,
    alan("Açıklama", bagla(t, "aciklama", el("textarea", {}, v.aciklama || "")))));

  kok.append(el("h2", {}, "Kapanacak evraklar"));
  if (yuklemeHatasi) {
    kok.append(el("div", {class: "hata"}, "Açık evraklar alınamadı. Tahsilat gönderilemez. " + yuklemeHatasi.message),
      btn("Tekrar dene", () => ciz(), "tam"));
    return;
  }
  if (acik.evrak_secimi_zorunlu) kok.append(el("div", {class: "uyari"}, "Bu cari için kapatılacak evrakları seçin."));
  else kok.append(el("p", {class: "kucuk soluk"}, "Evrak seçmezseniz mevcut FIFO kuralı uygulanır. Seçim yaparsanız artan tutar avans olarak kalır."));

  if (v.fatura_id && !v.kaynak_hazir) {
    for (const k of acik.kalemler) {
      if ((v.kaynak_kalemler || []).includes(k.hareket_id)) v.secimler[k.hareket_id] = girisMetni(k.kalan);
    }
    if (!v.tutar) {
      const top = Object.values(v.secimler).reduce((a, x) => a + sabit(ondalik(x), 2), 0n);
      v.tutar = girisMetni(cozSabit(top, 2)); tutar.value = v.tutar;
    }
    v.kaynak_hazir = true;
    await taslakYaz(t);
  }

  const dagilimOzeti = el("div", {id: "dagilimOzeti", class: "kart"});
  const satirGuncelle = [];
  const dagilimGoster = () => {
    const secilen = Object.values(v.secimler || {});
    try {
      const toplam = sabit(ondalik(v.tutar || "0"), 2);
      if (!secilen.length) {
        dagilimOzeti.replaceChildren(el("div", {class: "kucuk soluk"},
          acik.evrak_secimi_zorunlu ? "Kapatılacak evrakları seçin." :
          "Seçilen evrak yok. FIFO dağılımını ve avansı görmek için Dağılımı göster düğmesine basın."));
        return;
      }
      const kapanan = secilen.reduce((a, x) => a + sabit(ondalik(x || "0"), 2), 0n);
      const fark = toplam - kapanan;
      dagilimOzeti.replaceChildren(bilgi("Evraklara uygulanan", para(cozSabit(kapanan, 2))),
        fark >= 0n ? bilgi("Kalan avans", para(cozSabit(fark, 2))) :
        el("div", {class: "hata"}, "Evraklara dağıtılan tutar tahsilatı aşıyor: " + para(cozSabit(-fark, 2))));
    } catch (_) {
      dagilimOzeti.replaceChildren(el("div", {class: "kucuk soluk"}, "Geçerli tutar ve kapama payı girin."));
    }
  };
  tutar.addEventListener("input", dagilimGoster);

  for (const k of acik.kalemler) {
    const secili = Object.prototype.hasOwnProperty.call(v.secimler, k.hareket_id);
    const check = el("input", {type: "checkbox", checked: secili});
    const pay = input(secili ? v.secimler[k.hareket_id] : "", {inputmode: "decimal", disabled: !secili});
    const kalan = el("div", {class: "kucuk soluk"});
    const hesapla = () => {
      try {
        const p = check.checked ? sabit(ondalik(pay.value || "0"), 2) : 0n;
        kalan.textContent = "İşlem sonrası kalan: " + para(cozSabit(sabit(k.kalan, 2) - p, 2));
      } catch (_) { kalan.textContent = "Kapama payı geçersiz."; }
      dagilimGoster();
    };
    satirGuncelle.push((kalanTutar) => {
      if (!check.checked) return kalanTutar;
      const acikTutar = sabit(k.kalan, 2);
      const p = kalanTutar < acikTutar ? kalanTutar : acikTutar;
      if (p <= 0n) {
        check.checked = false;
        pay.disabled = true;
        pay.value = "";
        delete v.secimler[k.hareket_id];
        hesapla();
        return 0n;
      }
      pay.value = girisMetni(cozSabit(p, 2));
      v.secimler[k.hareket_id] = pay.value;
      hesapla();
      return kalanTutar - p;
    });
    check.addEventListener("change", () => {
      if (check.checked) {
        let p = sabit(k.kalan, 2);
        try {
          const toplam = sabit(ondalik(v.tutar), 2);
          const diger = Object.entries(v.secimler).reduce((a, [id, x]) =>
            a + (Number(id) === k.hareket_id ? 0n : sabit(ondalik(x), 2)), 0n);
          const bos = toplam - diger;
          if (bos > 0n && bos < p) p = bos;
        } catch (_) {}
        pay.value = girisMetni(cozSabit(p, 2));
        v.secimler[k.hareket_id] = pay.value;
      } else {
        delete v.secimler[k.hareket_id];
        pay.value = "";
      }
      pay.disabled = !check.checked;
      hesapla(); otomatikKaydet(t);
    });
    pay.addEventListener("input", () => { v.secimler[k.hareket_id] = pay.value; hesapla(); otomatikKaydet(t); });
    hesapla();
    kok.append(kart(el("label", {class: "check"}, check, `${k.evrak_no} · ${tarihYaz(k.tarih)}`),
      bilgi("Açık tutar", para(k.kalan, k.para_birimi)),
      alan("Bu tahsilatla kapanacak", pay), kalan));
  }
  if (!acik.kalemler.length) kok.append(el("div", {class: "bos"}, "Açık evrak yok. Tahsilat avans olarak kaydedilir."));
  const eksik = Object.keys(v.secimler).filter(id => !acik.kalemler.some(k => String(k.hareket_id) === String(id)));
  if (eksik.length) kok.append(el("div", {class: "hata"}, "Seçilen bazı evraklar artık açık değil.",
    btn("Kapanmış seçimleri kaldır", async () => {
      eksik.forEach(id => delete v.secimler[id]); await taslakYaz(t); await ciz();
    }, "tam")));

  dagilimGoster();
  kok.append(dagilimOzeti);
  if (acik.kalemler.length) kok.append(btn("Tutarı seçili evraklara dağıt", async () => {
    if (!Object.keys(v.secimler).length) throw new Error("Önce kapatılacak evrakları seçin.");
    let kalanTutar = sabit(ondalik(v.tutar), 2);
    if (kalanTutar <= 0n) throw new Error("Tahsilat tutarı sıfırdan büyük olmalı.");
    for (const guncelle of satirGuncelle) kalanTutar = guncelle(kalanTutar);
    dagilimGoster();
    await taslakYaz(t);
  }, "tam"));

  kok.append(btn("Dağılımı göster", async () => {
    await taslakYaz(t);
    const d = tahsilatVerisi(t);
    const r = (await post("tahsilat/onizleme", d, baglam(t))).veri;
    const onay = {...d, beklenen: r.beklenen};
    if (r.pos) onay.pos_onay = {komisyon: String(r.pos.komisyon), valor_tarihi: r.pos.valor_tarihi};
    pencereAc(el("h2", {}, "Tahsilat özeti"),
      kart(bilgi("Cari", r.cari), bilgi("Tahsilat", para(r.tutar)),
        ...r.dagitim.map(x => bilgi(x.evrak_no, `${para(x.tutar)} · kalan ${para(x.kalan)}`)),
        bilgi("Evraklara uygulanan", para(r.kapanan)), bilgi("Kalan avans", para(r.avans)), posBilgi(r.pos)),
      !S.profil.yazma ? el("div", {class: "uyari"}, "Bu bağlantı salt okunur.") : null,
      btn("Onayla ve tahsilatı kaydet", async () => {
        $("pencere").close();
        await gonder(t, onay);
      }, "ana tam", {disabled: !S.profil.yazma}),
      btn("Düzenlemeye dön", () => $("pencere").close(), "tam"));
  }, "ana tam"));
};

function hataKutusu(t) {
  if (!t.hata) return null;
  const bagliTahsilat = t.tur === "tahsilat" && t.veri.fatura_id && t.durum === "hata";
  const d = el("div", {class: "hata"}, bagliTahsilat ? el("strong", {}, "Fatura kaydedildi, tahsilat kaydedilemedi") : null,
    el("div", {}, t.hata.mesaj || "İşlem kaydedilemedi."));
  const det = t.hata.detay;
  if (det && det.farklar) for (const f of det.farklar)
    d.append(el("div", {}, `${f.urun}: ${para(f.eski_fiyat)} → ${para(f.yeni_fiyat)}`));
  if (t.hata.kod === "surum_cakismasi" && t.veri.siparis_id) {
    d.append(btn("Güncel siparişi aç", () => git("siparisDetay", {id: t.veri.siparis_id}), "tam"));
  }
  return d;
}

async function kilitliCalis(t, fn) {
  const ad = taslakAnahtari(t);
  if (S.gonderiliyor.has(ad)) throw new Error("Bu işlem gönderiliyor.");
  S.gonderiliyor.add(ad);
  try {
    if (navigator.locks) return await navigator.locks.request(ad, {ifAvailable: true}, lock => {
      if (!lock) throw new Error("Bu işlem başka bir pencerede gönderiliyor.");
      return fn();
    });
    return await fn();
  } finally { S.gonderiliyor.delete(ad); }
}

async function sonucIsle(t, r) {
  if (r.durum === "kaydedildi") {
    t.durum = "kaydedildi"; t.sonuc = r.sonuc; t.hata = null;
  } else if (r.durum === "reddedildi") {
    t.durum = "hata"; t.hata = r.hata || {mesaj: "İşlem reddedildi."};
  } else {
    t.durum = "dogrulaniyor";
  }
  await taslakYaz(t);
}

async function ilkGonderim(t) {
  try {
    const r = await post("islem/" + t.tur, t.gonderim, baglam(t));
    await sonucIsle(t, r.veri);
  } catch (e) {
    if (e.kod === "mutabakat") {
      t.durum = "mutabakat";
      t.hata = {kod: e.kod, mesaj: e.message};
    } else if (e.kod === "bakim") {
      t.durum = t.dahaOnceGonderildi ? "dogrulaniyor" : "bekliyor";
      t.hata = {kod: e.kod, mesaj: e.message};
    } else {
      t.durum = "dogrulaniyor";
      t.hata = {kod: e.kod || "baglanti", mesaj: e.message};
    }
    if (S.key && t.kullanici === kullaniciKapsami()) await taslakYaz(t);
  }
}

async function gonder(t, veri) {
  const ekran = S.yigin[S.yigin.length - 1];
  await kilitliCalis(t, async () => {
    const guncel = await taslakAl(t.id);
    if (kilitli(guncel)) throw new Error("Bu işlemin sonucu önce sorgulanmalı.");
    if (t.durum === "hata") {
      t.onceki_anahtar = t.anahtar;
      t.anahtar = uid();
    }
    if (!t.nesil) {
      // Salt okunur dönemde oluşturulan, hiç gönderilmemiş taslak.
      if (t.durum !== "taslak" || t.gonderim || t.dahaOnceGonderildi || t.onceki_anahtar)
        throw new Error("Sunucuda mobil kayıt hazırlığı yapılmamış. Taslak korunuyor.");
      const guncelSunucu = await apiHam("ben", {baglam: baglam(t)});
      if (!guncelSunucu.veri.profil.yazma || !guncelSunucu.meta.nesil)
        throw new Error("Sunucuda mobil kayıt hazırlığı yapılmamış. Taslak korunuyor.");
      t.nesil = guncelSunucu.meta.nesil;
    }
    t.gonderim = {anahtar: t.anahtar, veri: JSON.parse(JSON.stringify(veri)), nesil: t.nesil};
    if (t.onceki_anahtar) t.gonderim.onceki_anahtar = t.onceki_anahtar;
    t.durum = "bekliyor";
    t.hata = null;
    t.dahaOnceGonderildi = false;
    // Onaylanan içerik ve işlem anahtarı ağ isteğinden önce kalıcı yazılır.
    await taslakYaz(t);
    t.durum = "dogrulaniyor";
    await taslakYaz(t);
    if (t.tur === "tahsilat" && t.veri.fatura_id && S.yigin[S.yigin.length - 1] === ekran) {
      ++S.seq;
      $("app").replaceChildren(el("h1", {}, "Kaydediliyor / Sonucu doğrulanıyor"),
        kart(bilgi("Kaynak fatura", t.veri.kaynak_no), bilgi("Tutar", para(t.gonderim.veri.tutar))));
    }
    await ilkGonderim(t);
  });
  await gonderimSonrasi(t, ekran);
}

async function gonderimSonrasi(t, ekran) {
  // Geç gelen yanıt başka bir satış, firma veya kullanıcı ekranını değiştirmez.
  if (!S.firma || !S.oturum || t.kullanici !== kullaniciKapsami() || t.firma_uid !== S.firma.uid) return;
  if (S.yigin[S.yigin.length - 1] !== ekran) return;
  try {
    if (await satisSonrasiTahsilat(t, ekran)) return;
    if (S.yigin[S.yigin.length - 1] !== ekran) return;
    await ciz();
  } catch (e) {
    if (t.durum !== "kaydedildi") throw e;
    const no = t.sonuc && (t.sonuc.makbuz_no || t.sonuc.belge_no);
    bildir(`Kayıt tamamlandı${no ? " (" + no + ")" : ""}; çıktı/görünüm yenilenemedi.`);
    if (S.yigin[S.yigin.length - 1] === ekran) {
      if (t.tur === "tahsilat" && t.sonuc && t.sonuc.id) await belgeAc("tahsilat", t.sonuc.id);
      else await ciz();
    }
  }
}

async function sonucuSorgula(t, tekrar = false) {
  const ekran = S.yigin[S.yigin.length - 1];
  await kilitliCalis(t, async () => {
    const guncel = await taslakAl(t.id);
    Object.assign(t, guncel);
    if (t.durum === "kaydedildi" || t.durum === "hata") return;
    const r = await apiHam(`islem/${t.tur}/${t.anahtar}`, {baglam: baglam(t)});
    if (r.veri.durum === "kaydedildi" || r.veri.durum === "reddedildi") {
      await sonucIsle(t, r.veri);
      return;
    }
    if (r.meta.nesil !== t.nesil) {
      t.durum = "mutabakat";
      t.hata = {kod: "mutabakat", mesaj: "Sunucu verisi geri yüklenmiş. Yönetici mutabakatı yapılmadan bu işlem gönderilemez."};
      await taslakYaz(t);
      return;
    }
    if (tekrar) {
      t.dahaOnceGonderildi = true;
      await taslakYaz(t);
      await ilkGonderim(t);
    } else {
      bildir(r.veri.mesaj || "İşlem sonucu henüz bilinmiyor.");
    }
  });
  await gonderimSonrasi(t, ekran);
}

async function gonderimGorunumu(t) {
  const d = el("div");
  const bagliTahsilat = t.tur === "tahsilat" && t.veri.fatura_id;
  d.append(el("h1", {}, bagliTahsilat && ["bekliyor", "dogrulaniyor"].includes(t.durum) ?
    "Kaydediliyor / Sonucu doğrulanıyor" : (DURUMLAR[t.durum] || t.durum)));
  if (t.durum === "kaydedildi") {
    const r = t.sonuc;
    const makbuz = r.tur === "tahsilat" || r.tur === "odeme";
    d.append(el("div", {class: "basari"}, "Ana makineye kaydedildi."),
      kart(el("div", {class: "tutar"}, r.makbuz_no || r.belge_no),
        bilgi("Cari", t.cari.unvan), bilgi("Tutar", para(r.tutar, r.para_birimi)),
        bilgi("Belge durumu", r.belge_durumu),
        makbuz && !r.mahsup ? bilgi("Kapatılan", para(r.kapanan)) : null,
        makbuz && !r.mahsup ? bilgi("Avans", para(r.avans)) : null,
        makbuz && r.tarih ? bilgi("İşlem zamanı", tarihYaz(r.tarih) + " " + (r.islem_saati || "Saati bilinmiyor")) : null,
        ...(r.dagitim || []).map(x => bilgi(x.evrak_no, para(x.tutar))),
        ...(r.poslar && r.poslar.length ? r.poslar.map(posBilgi) : [posBilgi(r.pos)]),
        r.masraf ? bilgi("Ayrı banka masrafı", para(r.masraf.tutar)) : null,
        bilgi("Kayıt zamanı", tarihYaz(r.kayit_zamani))),
      ...(r.makbuzlar || []).map(m => kart(el("h3", {}, `Makbuz ${m.makbuz_no || m.belge_no}`),
        bilgi("Tutar", para(m.tutar)), pdfDugmeleri(m.tur, m.id) || "",
        btn("Makbuzu aç", () => belgeAc(m.tur, m.id), "tam"))),
      pdfDugmeleri(pdfTuru(r.tur), r.id) || "",
      btn(makbuz ? "Makbuzu görüntüle" : "Belgeyi aç", () => belgeAc(r.tur, r.id), "tam"));
    if (t.tur === "satis_fatura") d.append(await satisSonucKarti(t));
    if (bagliTahsilat && r.fatura_id) d.append(await tahsilatSonrasiFatura(r));
  } else {
    d.append(kart(bilgi("Cari", t.cari.unvan),
      bilgi("İşlem", islemAdi(t.tur)),
      bagliTahsilat ? bilgi("Kaynak fatura", t.veri.kaynak_no) : null,
      t.gonderim && t.gonderim.veri.tutar ? bilgi("Tutar", para(t.gonderim.veri.tutar)) : null,
      bilgi("İşlem anahtarı", t.anahtar)),
      hataKutusu(t) || "");
    if (t.durum !== "mutabakat") {
      d.append(el("p", {}, "Sonuç doğrulanana kadar içerik değiştirilemez. Yeni bir kayıt oluşturmayın."),
        btn("Sonucu sorgula", () => sonucuSorgula(t, false), "ana tam"),
        btn("Aynı işlemi tekrar gönder", () => {
          if (confirm("Önce sonuç sorgulanacak. Gerekirse aynı işlem aynı anahtarla tekrar gönderilecek. Devam edilsin mi?"))
            return sonucuSorgula(t, true);
        }, "tam"));
    }
  }
  return d;
}

EKRAN.taslaklar = async (kok, v, aktif) => {
  const liste = await taslakListesi();
  if (!aktif()) return;
  kok.append(el("h1", {}, "Taslaklar ve işlemler"));
  if (!liste.length) kok.append(el("div", {class: "bos"}, "Bu firmada kayıtlı taslak yok."));
  for (const t of liste) {
    kok.append(kart(
      el("div", {class: "arasi"}, el("h3", {}, islemAdi(t.tur)),
        el("span", {class: "etiket"}, DURUMLAR[t.durum] || t.durum)),
      el("p", {}, t.cari.unvan),
      taslakOzeti(t),
      el("div", {class: "kucuk soluk"}, tarihYaz(new Date(t.guncelleme).toISOString())),
      el("div", {class: "satir"},
        btn("Aç", () => git(taslakEkrani(t), {id: t.id})),
        ["taslak", "hata", "kaydedildi"].includes(t.durum) ? btn("Cihazdan kaldır", async () => {
          if (!confirm("Bu yerel kayıt cihazdan kaldırılsın mı?")) return;
          await taslaklariBekle();
          await Depo.sil(taslakAnahtari(t));
          await ciz();
        }, "tehlike") : null)));
  }
};
