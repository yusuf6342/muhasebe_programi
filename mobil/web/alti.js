"use strict";
const ALTI = {
  siparis: {ad: "Satış Siparişi", yeni: "Yeni Satış Siparişi", liste: "Satış Siparişleri"},
  satis_fatura: {ad: "Satış Faturası", yeni: "Yeni Satış Faturası", liste: "Satış Faturaları"},
  alis_siparis: {ad: "Alış Siparişi", yeni: "Yeni Alış Siparişi", liste: "Alış Siparişleri"},
  alis_fatura: {ad: "Alış Faturası", yeni: "Yeni Alış Faturası", liste: "Alış Faturaları"},
  tahsilat: {ad: "Tahsilat Makbuzu", yeni: "Tahsilat Al", liste: "Tahsilat Makbuzları"},
  odeme: {ad: "Ödeme Makbuzu", yeni: "Ödeme Yap", liste: "Ödeme Makbuzları"}
};
const ALTI_YETKI = {
  siparis: ["siparis_yaz", "stok", "cari", "fiyat"],
  satis_fatura: ["satis_fatura_yaz", "satis", "stok", "cari", "fiyat"],
  alis_siparis: ["alis_siparis_yaz", "alis_siparis", "stok", "cari", "alis_fiyat"],
  alis_fatura: ["alis_fatura_yaz", "alis", "stok", "cari", "alis_fiyat"],
  tahsilat: ["tahsilat", "cari"], odeme: ["odeme", "cari"]
};
const temelTur = t => t.replace(/_(duzenle|onay)$/, "");
const alisMi = t => temelTur(t).startsWith("alis") || temelTur(t) === "odeme";
const faturaMi = t => ["satis_fatura", "alis_fatura"].includes(temelTur(t));
const trNorm = s => String(s || "").toLocaleLowerCase("tr-TR");
function islemYetkili(t) {
  return (ALTI_YETKI[temelTur(t)] || ["yok"]).every(yetki);
}
function islemAcik(t) {
  t = temelTur(t);
  if (t === "cari_yeni") return !!(S.ben && S.ben.islemler && S.ben.islemler.cari_yeni);
  if (S.ben && S.ben.islemler) return !!S.ben.islemler[t];
  return !!(S.profil && S.profil.yazma && islemYetkili(t));
}
function islemAdi(t) {
  if (t === "avans_mahsup") return "Avans mahsubu";
  if (t === "cari_yeni") return "Yeni cari";
  if (SERVIS_ISLEM[t]) return SERVIS_ISLEM[t];
  const a = ALTI[temelTur(t)];
  if (!a) return t;
  return a.ad + (t.endsWith("_duzenle") ? " düzeltme" : t.endsWith("_onay") ? " onay" : "");
}
function cariyeUygun(t, c) {
  if (!c) return true;
  const n = trNorm(c.cari_turu);
  const musteri = n.includes("müşteri") || n.includes("musteri");
  const tedarik = n.includes("tedarik");
  if (tedarik && !musteri) return alisMi(t);
  if (musteri && !tedarik) return !alisMi(t);
  return true;
}
function yeniIslemDugmeleri(c = null) {
  const turler = Object.keys(ALTI).filter(t => islemYetkili(t) && cariyeUygun(t, c));
  return turler.map(t => btn(ALTI[t].yeni, () => {
    if ($("pencere").open) $("pencere").close();
    return altiBaslat(t, c);
  }, alisMi(t) ? "koyu" : "ana"));
}
function yeniIslemMenusu() {
  const b = yeniIslemDugmeleri();
  pencereAc(el("h2", {}, "Yeni İşlem"), el("div", {class: "alti-menu"}, b),
    btn("Kapat", () => $("pencere").close(), "tam"));
}

async function altiCariSec(tur, fn, filtre = false) {
  const ara = input("", {type: "search", placeholder: "Cari adı, kodu veya telefon", "aria-label": "Cari ara"});
  const sonuc = el("div");
  const tum = el("input", {type: "checkbox"});
  const baslik = filtre ? "Cari filtresi" : (alisMi(tur) ? "Tedarikçi seçin" : "Müşteri seçin");
  const p = pencereAc(el("div", {class: "arasi"}, el("h2", {}, baslik), btn("Kapat", () => p.close())),
    ara, !filtre ? el("label", {class: "check"}, tum, "Tüm cari türlerinde ara") : null, sonuc);
  if (!filtre && yetki("cari_yaz") && yetki("cari")) {
    p.insertBefore(btn("+ Yeni Kart", () => yeniCari(tur, fn), "ana tam"), ara);
  }
  let n = 0, timer, sayfa = 0;
  const listeEl = el("div"), daha = el("div");
  sonuc.append(listeEl, daha);
  async function yukle(sifirla = true) {
    const i = ++n;
    if (sifirla) { sayfa = 0; listeEl.replaceChildren(); }
    try {
      const yon = filtre || tum.checked ? "" : (alisMi(tur) ? "alis" : "satis");
      const r = await api("alti/cari" + qs({q: ara.value, yon, sayfa: sayfa + 1, adet: 20}));
      if (i !== n || !p.open) return;
      sayfa++;
      for (const c of r.kayitlar) {
        listeEl.append(btn(`${c.unvan} · ${c.cari_kodu}`, async () => {
          const d = await api(`cari/${c.id}`);
          p.close(); await fn(d);
        }, "kart tam"));
      }
      if (!listeEl.childNodes.length) listeEl.append(el("div", {class: "bos"}, "Cari bulunamadı."));
      daha.replaceChildren(r.devam ? btn("Daha fazla göster", () => yukle(false), "tam") : "");
    } catch (e) { if (i === n) daha.replaceChildren(el("div", {class: "hata"}, e.message)); }
  }
  ara.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => yukle(), 250); });
  tum.addEventListener("change", () => yukle());
  await yukle();
}

async function yeniCari(tur, fn) {
  const kapsam = firmaKapsami(), key = S.key;
  const depoAd = `cari-bekleyen:${kapsam}`;
  let bekleyen = null;
  const kayitli = await Depo.al(depoAd);
  if (kayitli) bekleyen = await Depo.coz(key, kayitli);
  const v = bekleyen ? bekleyen.veri : {};
  const alanlarC = {};
  const tanim = [["unvan", "Cari unvanı"], ["telefon", "Telefon"], ["email", "E-posta"],
    ["vergi_dairesi", "Vergi dairesi"], ["vergi_numarasi", "Vergi numarası"],
    ["adres", "Adres"], ["il", "İl"], ["ilce", "İlçe"]];
  const turSec = secim(["Müşteri", "Tedarikçi", "Müşteri/Tedarikçi"],
    v.cari_turu || (alisMi(tur) ? "Tedarikçi" : "Müşteri"));
  const form = el("div", {}, alan("Cari türü", turSec));
  for (const [a, ad] of tanim) {
    alanlarC[a] = input(v[a] || "");
    form.append(alan(ad, alanlarC[a]));
  }
  const mesaj = el("div");
  let mesgul = false;
  const kaydet = btn("Cari kartı kaydet", () => gonderCari(false), "ana tam", {disabled: !islemAcik("cari_yeni")});
  const p = pencereAc(el("h2", {}, "Yeni cari kart"), form, mesaj, kaydet,
    btn("Kapat", () => p.close(), "tam"));
  if (bekleyen) {
    mesaj.append(el("div", {class: "uyari"}, "Önceki cari kaydının sonucu bekleniyor. Aynı işlem tekrar gönderilecek."));
    for (const x of form.querySelectorAll("input,select")) x.disabled = true;
  }
  async function gonderCari(benzer) {
    if (mesgul) return;
    mesgul = true; kaydet.disabled = true;
    try {
      if (kapsam !== firmaKapsami()) throw new Error("Firma veya kullanıcı değişti.");
      if (!bekleyen) {
        const veri = {cari_turu: turSec.value};
        for (const [a] of tanim) if (alanlarC[a].value.trim()) veri[a] = alanlarC[a].value.trim();
        if (!veri.unvan) throw new Error("Cari unvanını girin.");
        if (benzer) veri.benzer_onay = true;
        bekleyen = {anahtar: uid(), veri, nesil: S.nesil};
        await Depo.yaz(depoAd, await Depo.sifrele(key, bekleyen));
      }
      const r = (await post("islem/cari_yeni", bekleyen)).veri;
      if (r.durum === "kaydedildi") {
        await Depo.sil(depoAd);
        bekleyen = null;
        p.close();
        await fn(await api(`cari/${r.sonuc.id}`));
      } else if (r.durum === "reddedildi") {
        await Depo.sil(depoAd);
        bekleyen = null;
        for (const x of form.querySelectorAll("input,select")) x.disabled = false;
        const h = r.hata || {};
        mesaj.replaceChildren(el("div", {class: "hata"}, h.mesaj || "Cari kaydedilemedi."));
        for (const c of (h.detay && h.detay.adaylar) || []) {
          mesaj.append(btn(`${c.unvan} · ${c.cari_kodu}`, async () => {
            const d = await api(`cari/${c.id}`); p.close(); await fn(d);
          }, "kart tam"));
        }
        if (h.kod === "benzer_cari") mesaj.append(btn("Farklı cari, yeni kart oluştur", () => gonderCari(true), "tam"));
      } else {
        for (const x of form.querySelectorAll("input,select")) x.disabled = true;
        mesaj.replaceChildren(el("div", {class: "uyari"}, "Sonuç henüz bilinmiyor. Aynı işlemi tekrar sorgulamak için kaydet düğmesine basın."));
      }
    } catch (e) {
      mesaj.replaceChildren(el("div", {class: "hata"}, e.message));
      if (bekleyen) for (const x of form.querySelectorAll("input,select")) x.disabled = true;
    } finally {
      mesgul = false; kaydet.disabled = !islemAcik("cari_yeni");
    }
  }
}

async function altiTaslakOlustur(tur, c, veri) {
  const t = {
    id: uid(), tur, alti: true, durum: "taslak", anahtar: uid(), nesil: S.nesil,
    kullanici: kullaniciKapsami(), firma_id: S.firma.id, firma_uid: S.firma.uid,
    donem_id: S.donem, cari: {id: c.id, unvan: c.unvan}, veri, olusturma: Date.now()
  };
  await taslakYaz(t);
  return t;
}
async function altiTaslak(tur, c, veri) {
  const t = await altiTaslakOlustur(tur, c, veri);
  await git("altiForm", {id: t.id});
  return t;
}
function taslakEkrani(t) {
  if (t.servis) return "servisForm";
  if (t.alti) return "altiForm";
  return t.tur === "tahsilat" ? "tahsilatForm" : "siparisForm";
}
async function altiBaslat(tur, c = null, ek = {}) {
  if (!islemYetkili(tur)) throw new Error("Bu işlem için yetkiniz yok.");
  if (!c) return altiCariSec(tur, x => altiBaslat(tur, x, ek));
  if (c.aktif === false) throw new Error("Cari pasif durumda.");
  const z = simdiTR();
  if (tur === "tahsilat" || tur === "odeme") {
    const f = ek.fatura;
    if (tur === "tahsilat" && f) return faturaTahsilati(f.id);
    return altiTaslak(tur, c, {
      cari_id: c.id, tarih: z.tarih, islem_saati: "", para_birimi: "TRY",
      aciklama: "", referans: "", mod: "fifo", secimler: {},
      odemeler: [{yontem: "nakit", hesap_id: "", tutar: ""}],
      fatura_id: f ? f.id : null, kaynak_kalemler: f ? (f.acik_kalemler || []) : [],
      kaynak_no: f ? f.belge_no : "", sube_id: f ? f.sube_id : "",
      masraf: "", masraf_hizmet: ""
    });
  }
  const depo = S.ben.depolar.find(d => d.varsayilan) || S.ben.depolar[0];
  const veri = {
    cari_id: c.id, depo_id: depo ? depo.id : "", sube_id: "", tarih: z.tarih,
    termin_tarihi: faturaMi(tur) ? "" : z.tarih, para_birimi: "TRY",
    referans: "", aciklama: "", not: "", islem_saati: "",
    teslimat_adresi: [c.adres, c.ilce, c.il].filter(Boolean).join(", "),
    teslim_sekli: tur === "siparis" ? (S.ben.teslim_sekilleri[0] || "") : "",
    tedarikci_fatura_no: "", tedarikci_fatura_tarihi: z.tarih,
    satirlar: [], odemeler: [], kaynak: null, kayit: "kesin"
  };
  if (tur === "satis_fatura") veri.tahsilat_tercihi = varsayilanTercih();
  if (ek.kaynak) kaynakUygula(veri, ek.kaynak);
  return altiTaslak(tur, c, veri);
}

const TERCIHLER = {sonra_tahsilat: "Faturadan Sonra Tahsilat", acik_hesap: "Açık Hesap"};
function tahsilatEngeli() {
  if (!islemYetkili("tahsilat")) return "Tahsilat yetkiniz olmadığı için Faturadan Sonra Tahsilat kullanılamaz.";
  if (!islemAcik("tahsilat")) return "Mobil tahsilat kaydı sunucuda kapalı olduğu için Faturadan Sonra Tahsilat kullanılamaz.";
  return "";
}
function varsayilanTercih() {
  return tahsilatEngeli() ? "" : "sonra_tahsilat";
}
function tercihSecimi(t, degisti) {
  const v = t.veri, engel = tahsilatEngeli();
  const kok = kart();
  const cizT = () => {
    kok.replaceChildren(el("div", {class: "tercih", role: "radiogroup", "aria-label": "Tahsilat tercihi"},
      Object.entries(TERCIHLER).map(([k, ad]) => {
        const r = el("input", {type: "radio", name: "tahsilat_tercihi", value: k,
          checked: v.tahsilat_tercihi === k, disabled: k === "sonra_tahsilat" && !!engel,
          onchange: () => { v.tahsilat_tercihi = k; cizT(); degisti(); }});
        return el("label", {class: "check" + (v.tahsilat_tercihi === k ? " secili" : "")}, r, ad);
      })),
      engel ? el("div", {class: "uyari"}, engel + " Satışı Açık Hesap olarak kaydedebilirsiniz.") : "",
      el("div", {class: "kucuk soluk"}, v.tahsilat_tercihi === "acik_hesap" ?
        "Fatura kaydedilir; tahsilat makbuzu oluşturulmaz." :
        v.tahsilat_tercihi === "sonra_tahsilat" ?
          "Fatura kaydedildikten sonra tahsilat makbuzu formu açılır. Tahsilat yalnız makbuz kaydedilince oluşur." :
          "Tahsilat tercihini seçin."));
  };
  cizT();
  return kok;
}

async function faturaTahsilatTaslagi(fid) {
  return (await taslakListesi()).find(t => t.alti && t.tur === "tahsilat" &&
    Number(t.veri.fatura_id) === Number(fid) && t.durum !== "kaydedildi");
}
function faturaTahsilatVerisi(f) {
  return {
    cari_id: f.cari_id, tarih: simdiTR().tarih, islem_saati: "", para_birimi: "TRY",
    aciklama: "", referans: "", mod: "secili", secimler: {},
    odemeler: [{yontem: "nakit", hesap_id: "", tutar: ""}],
    fatura_id: f.id, kaynak_kalemler: f.acik_kalemler || [], kaynak_no: f.belge_no,
    kaynak_surum: f.surum, kaynak_pb: f.para_birimi, kaynak_acik: String(f.acik_tutar),
    sube_id: f.sube_id || "", masraf: "", masraf_hizmet: ""
  };
}
const tahsilatAciliyor = new Set();
async function faturaTahsilati(fid) {
  if (!islemYetkili("tahsilat")) throw new Error("Tahsilat yetkiniz yok.");
  if (tahsilatAciliyor.has(fid)) return;
  tahsilatAciliyor.add(fid);
  const ekran = S.yigin[S.yigin.length - 1], kapsam = firmaKapsami();
  try {
    const mevcut = await faturaTahsilatTaslagi(fid);
    if (kapsam !== firmaKapsami() || S.yigin[S.yigin.length - 1] !== ekran) return;
    if (mevcut) return await git("altiForm", {id: mevcut.id});
    const f = await api(`fatura/satis/${fid}`);
    if (kapsam !== firmaKapsami() || S.yigin[S.yigin.length - 1] !== ekran) return;
    if (!f.tahsilata_uygun || sabit(f.acik_tutar || "0", 2) <= 0n) {
      bildir("Tahsilat gerekmiyor.");
      return await ciz();
    }
    const t = await altiTaslakOlustur("tahsilat", {id: f.cari_id, unvan: f.cari}, faturaTahsilatVerisi(f));
    if (kapsam !== firmaKapsami() || S.yigin[S.yigin.length - 1] !== ekran) return;
    await git("altiForm", {id: t.id});
  } finally { tahsilatAciliyor.delete(fid); }
}

async function satisSonrasiTahsilat(t, ekran) {
  const r = t.sonuc;
  if (t.tur !== "satis_fatura" || t.durum !== "kaydedildi" || t.yonlendirildi || !r) return false;
  if (!r.id || !r.belge_no || r.tutar == null || r.tahsilat_tercihi !== "sonra_tahsilat") return false;
  if (!r.onaylandi || !r.tahsilata_uygun || r.acik_tutar == null || sabit(r.acik_tutar, 2) <= 0n) return false;
  if (!islemAcik("tahsilat")) return false;
  const kapsam = firmaKapsami();
  const f = await api(`fatura/satis/${r.id}`);
  if (kapsam !== firmaKapsami() || S.yigin[S.yigin.length - 1] !== ekran) return true;
  t.yonlendirildi = true;
  await taslakYaz(t);
  if (!f.tahsilata_uygun || f.tahsilat_tercihi !== "sonra_tahsilat" || sabit(f.acik_tutar || "0", 2) <= 0n) return false;
  let m = await faturaTahsilatTaslagi(f.id);
  if (!m) {
    m = await altiTaslakOlustur("tahsilat", {id: f.cari_id, unvan: f.cari},
      {...faturaTahsilatVerisi(f), satis_sonrasi: true});
  }
  t.tahsilat_taslagi = m.id;
  await taslakYaz(t);
  if (kapsam !== firmaKapsami() || S.yigin[S.yigin.length - 1] !== ekran) return true;
  // Aynı sekmede ilerle; geri dönüş faturanın kendisine gider.
  S.yigin[S.yigin.length - 1] = {tur: "fatura", alt: "satis", id: f.id};
  await git("altiForm", {id: m.id});
  return true;
}

async function satisSonucKarti(t) {
  const r = t.sonuc;
  const k = kart(bilgi("Tahsilat tercihi", TERCIHLER[r.tahsilat_tercihi]));
  if (r.avans_mahsubu != null && sabit(r.avans_mahsubu, 2) > 0n)
    k.append(bilgi("Mevcut avans mahsubu", para(r.avans_mahsubu)));
  if (!r.onaylandi) {
    k.append(el("div", {class: "kucuk soluk"}, "Fatura onay bekliyor. Tahsilat onaydan sonra faturadan alınabilir."));
    return k;
  }
  if (r.acik_tutar != null) k.append(bilgi("Kayıt anındaki açık tutar", para(r.acik_tutar)));
  if (r.tahsilat_tercihi === "acik_hesap") {
    k.append(el("div", {class: "kucuk soluk"}, "Açık Hesap: tahsilat makbuzu oluşturulmadı."));
  } else if (r.acik_tutar != null && sabit(r.acik_tutar, 2) <= 0n) {
    k.append(el("strong", {}, "Tahsilat gerekmiyor"),
      btn("Mevcut makbuzları gör", () => belgeAc("satis", r.id), "tam"));
  } else if (r.belge_para_birimi && r.belge_para_birimi !== "TRY") {
    k.append(el("div", {class: "uyari"}, "Mobil tahsilat makbuzu yalnız TRY faturalar için kullanılabilir."));
  }
  if (islemYetkili("tahsilat") && r.tahsilata_uygun)
    k.append(btn("Tahsilat Al", () => faturaTahsilati(r.id), "koyu tam"));
  return k;
}

async function tahsilatSonrasiFatura(r) {
  let kalan = r.fatura_kalan, not = "";
  try { kalan = (await api(`fatura/satis/${r.fatura_id}`)).acik_tutar; }
  catch (_) { not = "Güncel kalan yenilenemedi; kayıt anındaki kalan gösteriliyor."; }
  return kart(bilgi("Kaynak fatura", r.fatura_no), bilgi("Faturanın kalanı", para(kalan)),
    not ? el("div", {class: "kucuk soluk"}, not) : null,
    btn("Faturaya dön", () => belgeAc("satis", r.fatura_id), "tam"));
}

function taslakOzeti(t) {
  const r = t.sonuc || {};
  if (t.servis) return el("div", {class: "kucuk soluk"}, [r.belge_no || t.takip_no, t.ozet].filter(Boolean).join(" · "));
  if (t.tur === "satis_fatura") {
    const tercih = TERCIHLER[r.tahsilat_tercihi || t.veri.tahsilat_tercihi];
    return el("div", {class: "kucuk soluk"}, [r.belge_no, tercih].filter(Boolean).join(" · "));
  }
  if (t.tur === "tahsilat" && t.veri.fatura_id)
    return el("div", {class: "kucuk soluk"}, `Kaynak fatura ${t.veri.kaynak_no}` + (r.makbuz_no ? ` · ${r.makbuz_no}` : ""));
  return null;
}

function kayitKaynagiKarti(k, giren = "Satışı Giren") {
  return kart(el("h3", {}, "Kayıt bilgisi"),
    bilgi(giren, k.kullanici), bilgi("Kayıt Kaynağı", k.kaynak), bilgi("Cihaz", k.cihaz),
    k.kayit_zamani ? bilgi("Kayıt zamanı", tarihYaz(k.kayit_zamani)) : null,
    k.son_duzenleyen ? bilgi("Son düzenleyen", k.son_duzenleyen) : null,
    k.son_duzenleme ? bilgi("Son düzenleme", tarihYaz(k.son_duzenleme)) : null);
}

function kaynakUygula(v, k) {
  v.cari_id = k.cari_id;
  v.kaynak = {tur: k.tur, id: k.id, surum: k.surum};
  v.kaynak_no = k.belge_no;
  if (k.depo_id) v.depo_id = k.depo_id;
  v.sube_id = k.sube_id || "";
  v.para_birimi = k.para_birimi || "TRY";
  v.teslimat_adresi = k.teslimat_adresi || v.teslimat_adresi || "";
  v.teslim_sekli = k.teslim_sekli || "";
  if (!v.aciklama) v.aciklama = k.aciklama || "";
  v.satirlar = k.satirlar.filter(r => sabit(r.kalan) > 0n).map(r => ({
    kaynak_satir_id: r.id, stok_id: r.stok_id, hizmet_id: r.hizmet_id,
    urun_adi: r.urun_adi, birim: r.birim, birimler: [r.birim],
    miktar: girisMetni(r.kalan), kalan: r.kalan,
    birim_fiyat: r.birim_fiyat != null && sabit(r.birim_fiyat) > 0n ? girisMetni(r.birim_fiyat) : "",
    iskonto: girisMetni(r.iskonto || "0"), iskonto_2: girisMetni(r.iskonto_2 || "0"),
    iskonto_3: girisMetni(r.iskonto_3 || "0"), manuel_fiyat: false,
    kdv_orani: girisMetni(r.kdv_orani || "0"), kdv_dahil: !!r.kdv_dahil,
    giris_turu: "birim", giris_tutari: "", aciklama: r.aciklama || ""
  }));
  if (!v.satirlar.length) throw new Error("Kaynak belgede faturalanabilir kalan miktar yok.");
}
async function kaynaktanFatura(tur, id) {
  const k = await api(`kaynak/${tur}/${id}`);
  const hedef = tur.startsWith("alis") ? "alis_fatura" : "satis_fatura";
  if (!k.satirlar.some(r => sabit(r.kalan) > 0n)) throw new Error("Bu belgede doğrudan faturalanabilir kalan miktar yok.");
  const c = await api(`cari/${k.cari_id}`);
  return altiBaslat(hedef, c, {kaynak: k});
}
async function kaynakSec(t) {
  const v = t.veri, tur = temelTur(t.tur);
  const secenekler = tur === "alis_fatura" ?
    [["alis_siparis", "Alış siparişi"], ["alis_irsaliye", "Alış irsaliyesi"]] :
    [["siparis", "Satış siparişi"], ["satis_irsaliye", "Satış irsaliyesi"]];
  const izinli = secenekler.filter(x => yetki(x[0] === "siparis" ? "satis" : x[0]));
  if (!izinli.length) throw new Error("Kaynak belge görüntüleme yetkiniz yok.");
  let kt = izinli[0][0], n = 0, sayfa = 0, timer;
  const ara = input("", {type: "search", placeholder: "Evrak numarası"});
  const sonuc = el("div"), daha = el("div");
  const sec = secim(izinli, kt, () => { kt = sec.value; yukle(); });
  const p = pencereAc(el("h2", {}, "Kaynak belge seçin"), el("p", {}, t.cari.unvan), sec, ara, sonuc, daha,
    btn("Kapat", () => p.close(), "tam"));
  async function yukle(sifirla = true) {
    const i = ++n;
    if (sifirla) { sayfa = 0; sonuc.replaceChildren(); }
    try {
      const r = await api(`kaynak/${kt}` + qs({cari_id: v.cari_id, q: ara.value, sayfa: sayfa + 1}));
      if (i !== n || !p.open) return;
      sayfa++;
      for (const k of r.kayitlar) sonuc.append(btn(`${k.belge_no} · ${tarihYaz(k.tarih)} · ${k.depo || ""}`, async () => {
        const d = await api(`kaynak/${k.tur}/${k.id}`);
        if (v.satirlar.length && !confirm("Formdaki satırlar seçilen kaynak belgenin kalan satırlarıyla değiştirilsin mi?")) return;
        kaynakUygula(v, d);
        await taslakYaz(t); p.close(); await ciz();
      }, "kart tam"));
      if (!sonuc.childNodes.length) sonuc.append(el("div", {class: "bos"}, "Aktarılabilir kaynak belge yok."));
      daha.replaceChildren(r.devam ? btn("Daha fazla göster", () => yukle(false), "tam") : "");
    } catch (e) { daha.replaceChildren(el("div", {class: "hata"}, e.message)); }
  }
  ara.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => yukle(), 250); });
  await yukle();
}

async function altiDuzenle(tur, d) {
  const islem = tur + "_duzenle";
  const mevcut = (await taslakListesi()).find(t => t.alti && t.tur === islem &&
    (t.veri.belge_id || t.veri.siparis_id) === d.id && t.durum !== "kaydedildi");
  if (mevcut) return git("altiForm", {id: mevcut.id});
  let kaynak = null;
  if (d.kaynak_kimlik) {
    const k = await api(`kaynak/${d.kaynak_kimlik.tur}/${d.kaynak_kimlik.id}`);
    kaynak = {tur: k.tur, id: k.id, surum: k.surum};
  }
  const satirlar = d.satirlar.map(r => {
    if (!r.stok_id && !r.hizmet_id) throw new Error("Belgede mobil olarak düzenlenemeyen satır var.");
    const fiyat = d.para_birimi !== "TRY" && r.birim_fiyat_doviz != null ? r.birim_fiyat_doviz : r.birim_fiyat;
    const x = {
      id: r.id, stok_id: r.stok_id, hizmet_id: r.hizmet_id || null, urun_adi: r.urun_adi,
      birim: r.birim, birimler: [r.birim], miktar: girisMetni(r.miktar),
      birim_fiyat: girisMetni(fiyat), iskonto: girisMetni((r.iskonto ?? r.iskonto_orani) || "0"),
      iskonto_2: girisMetni((r.iskonto_2 ?? r.iskonto_orani_2) || "0"),
      iskonto_3: girisMetni((r.iskonto_3 ?? r.iskonto_orani_3) || "0"),
      manuel_fiyat: false, kdv_orani: girisMetni(r.kdv_orani || "0"),
      kdv_dahil: !!(r.kdv_dahil ?? r.fiyat_kdv_dahil), giris_turu: "birim",
      giris_tutari: "", aciklama: r.aciklama || ""
    };
    if (kaynak) x.kaynak_satir_id = kaynak.tur.endsWith("irsaliye") ? r.irsaliye_satiri_id : r.siparis_satiri_id;
    return x;
  });
  const v = {
    cari_id: d.cari_id, depo_id: d.depo_id || "", sube_id: d.sube_id || "", tarih: d.tarih,
    termin_tarihi: d.termin_tarihi || d.vade_tarihi || d.tarih, para_birimi: d.para_birimi || "TRY",
    referans: "", aciklama: d.aciklama || "", not: "", islem_saati: d.islem_saati || "",
    teslimat_adresi: d.teslimat_adresi || "", teslim_sekli: d.teslim_sekli || "",
    satirlar, odemeler: [], kaynak, surum: d.surum,
    kayit: d.durum === "TASLAK" || (tur === "satis_fatura" && !d.onaylandi) ? "onaya_gonder" : "kesin"
  };
  if (tur === "siparis") v.siparis_id = d.id; else v.belge_id = d.id;
  if (d.duzeltme) {
    v.duzeltme = true; v.kayit = "kesin"; v.kayitli_satirlar = satirlar.map(r => r.id);
    v.tedarikci_fatura_no = d.tedarikci_fatura_no || "";
    if (v.para_birimi !== "TRY" && d.kur) v.kur = String(d.kur);
  }
  return altiTaslak(islem, {id: d.cari_id, unvan: d.cari}, v);
}

function odemeToplami(odemeler) {
  return (odemeler || []).reduce((a, p) => a + sabit(ondalik(p.tutar || "0", "Ödeme tutarı"), 2), 0n);
}
function odemeVerisi(p) {
  if (!p.hesap_id) throw new Error("Ödeme hesabını seçin.");
  const tutar = ondalik(p.tutar, "Ödeme tutarı");
  if (sabit(tutar, 2) <= 0n) throw new Error("Ödeme tutarı sıfırdan büyük olmalı.");
  const x = {yontem: p.yontem, hesap_id: Number(p.hesap_id), tutar};
  if (p.yontem === "pos") {
    x.kart_tipi = p.kart_tipi || "KREDI_KARTI";
    x.taksit_sayisi = x.kart_tipi === "BANKA_KARTI" ? 1 : Number(p.taksit_sayisi || 1);
  } else if (p.yontem === "kart") x.taksit_sayisi = Number(p.taksit_sayisi || 1);
  return x;
}
function odemeEditoru(t, yon, hesaplar, degisti, enAz = 0) {
  const v = t.veri;
  const kok = el("div");
  const yontemler = yon === "odeme" ?
    [["nakit", "Nakit Ödeme"], ["havale", "Gönderilen Havale / EFT / FAST"], ["kart", "Kartla Ödeme — Firma kartı"]] :
    [["nakit", "Nakit Tahsilat"], ["havale", "Alınan Havale / EFT / FAST"], ["pos", "POS Tahsilatı"]];
  function cizO() {
    kok.replaceChildren();
    v.odemeler.forEach((p, i) => {
      const uygun = hesaplar.filter(h => h.tur === p.yontem);
      if (p.hesap_id && !uygun.some(h => String(h.id) === String(p.hesap_id))) {
        // Kayıtlı taslaktaki hesap artık kullanılamıyorsa kullanıcı yeniden seçer.
      }
      const y = secim(yontemler, p.yontem, () => {
        p.yontem = y.value; p.hesap_id = ""; delete p.taksit_sayisi; delete p.kart_tipi;
        otomatikKaydet(t); cizO(); degisti();
      }, {"aria-label": `Ödeme yöntemi ${i + 1}`});
      const h = secim([["", "Hesap seçin"], ...uygun.map(a => [a.id, a.ad])], p.hesap_id || "", () => {
        p.hesap_id = h.value ? Number(h.value) : ""; otomatikKaydet(t); degisti();
      }, {"aria-label": `Ödeme hesabı ${i + 1}`});
      const tutar = input(p.tutar, {inputmode: "decimal", placeholder: "0,00", "aria-label": `Ödeme tutarı ${i + 1}`});
      tutar.addEventListener("input", () => { p.tutar = tutar.value; otomatikKaydet(t); degisti(); });
      const k = el("div", {class: "alt-kart"},
        alan("Yöntem", y), alan("Hesap", h), alan("Tutar (₺)", tutar));
      if (p.yontem === "pos") {
        const tip = secim([["KREDI_KARTI", "Kredi Kartı"], ["BANKA_KARTI", "Banka Kartı"]], p.kart_tipi || "KREDI_KARTI",
          () => { p.kart_tipi = tip.value; if (tip.value === "BANKA_KARTI") p.taksit_sayisi = 1; otomatikKaydet(t); cizO(); degisti(); });
        k.append(alan("Kart tipi", tip));
      }
      if (p.yontem === "pos" || p.yontem === "kart") {
        const tak = secim(Array.from({length: 12}, (_, j) => [j + 1, String(j + 1)]), p.taksit_sayisi || 1,
          () => { p.taksit_sayisi = Number(tak.value); otomatikKaydet(t); degisti(); });
        tak.disabled = p.kart_tipi === "BANKA_KARTI";
        k.append(alan("Taksit", tak));
      }
      if (p.yontem !== "nakit") k.append(el("div", {class: "kucuk soluk"}, "Yalnız muhasebe kaydı oluşturulur; karttan çekim veya banka transferi yapılmaz."));
      if (v.odemeler.length > enAz) k.append(btn("Ödeme satırını kaldır", () => {
        v.odemeler.splice(i, 1); otomatikKaydet(t); cizO(); degisti();
      }, "tehlike"));
      kok.append(k);
    });
    kok.append(btn(v.odemeler.length ? "Karma ödeme satırı ekle" :
      (yon === "odeme" ? "+ Ödeme Yap" : "+ Tahsilat Al"), () => {
      v.odemeler.push({yontem: "nakit", hesap_id: "", tutar: ""});
      otomatikKaydet(t); cizO(); degisti();
    }, "tam"));
  }
  cizO();
  return kok;
}

function altiTicariVeri(t) {
  const v = t.veri, tur = temelTur(t.tur);
  if (!Number(v.depo_id)) throw new Error("Depo seçin.");
  if (!v.satirlar.length) throw new Error("En az bir ürün veya hizmet ekleyin.");
  const d = {
    cari_id: Number(v.cari_id), depo_id: Number(v.depo_id), tarih: v.tarih,
    para_birimi: v.para_birimi || "TRY", aciklama: v.aciklama || "",
    kayit: v.kayit || "kesin",
    satirlar: v.satirlar.map(r => {
      const x = {
        birim: r.birim, miktar: ondalik(r.miktar, "Miktar"),
        iskonto: ondalik(r.iskonto || "0", "İskonto"),
        iskonto_2: ondalik(r.iskonto_2 || "0", "İskonto 2"),
        iskonto_3: ondalik(r.iskonto_3 || "0", "İskonto 3"),
        manuel_fiyat: !!r.manuel_fiyat, kdv_dahil: !!r.kdv_dahil
      };
      if (tur === "siparis") x.stok_id = r.stok_id;
      else if (r.hizmet_id) x.hizmet_id = r.hizmet_id;
      else x.stok_id = r.stok_id;
      if (r.id) x.id = r.id;
      else if (v.duzeltme && r.satir_uid) x.satir_uid = r.satir_uid;
      if (r.kaynak_satir_id && tur !== "siparis") x.kaynak_satir_id = r.kaynak_satir_id;
      if (r.kdv_orani !== "" && r.kdv_orani != null) x.kdv_orani = ondalik(r.kdv_orani, "KDV");
      if (r.giris_turu && r.giris_turu !== "birim") {
        x.giris_turu = r.giris_turu;
        x.giris_tutari = ondalik(r.giris_tutari, "Girilen tutar");
        x.manuel_fiyat = true;
      } else if (r.birim_fiyat !== "" && r.birim_fiyat != null) {
        if (r.manuel_fiyat || !r.kdv_esasi_degisti) x.birim_fiyat = ondalik(r.birim_fiyat, "Birim fiyat");
      }
      if (r.aciklama) x.aciklama = r.aciklama;
      if (r.barkod) x.barkod = r.barkod;
      return x;
    })
  };
  if (v.sube_id) d.sube_id = Number(v.sube_id);
  if (v.termin_tarihi) d.termin_tarihi = v.termin_tarihi;
  if (v.referans) d.referans = v.referans;
  if (v.not) d.not = v.not;
  if (v.kur && v.para_birimi !== "TRY") d.kur = String(v.kur);
  if (tur !== "alis_siparis" || v.teslimat_adresi || v.teslim_sekli) {
    d.teslimat_adresi = v.teslimat_adresi || "";
    d.teslim_sekli = v.teslim_sekli || "";
  }
  if (tur === "alis_siparis") {
    // Satın alma teslim adresi yalnız kullanıcı girdiyse gönderilir.
    d.teslimat_adresi = v.alis_teslim_adresi || "";
  }
  if (tur === "siparis") {
    if (v.siparis_id) { d.siparis_id = v.siparis_id; d.surum = v.surum; }
  } else {
    if (v.belge_id) { d.belge_id = v.belge_id; d.surum = v.surum; }
    if (v.duzeltme) d.silinen_satirlar = (v.kayitli_satirlar || []).filter(id => !v.satirlar.some(r => r.id === id));
    if (v.kaynak) d.kaynak = v.kaynak;
    if (v.islem_saati) d.islem_saati = v.islem_saati;
    if (tur === "alis_fatura") {
      d.tedarikci_fatura_no = (v.tedarikci_fatura_no || "").trim();
      if (v.tedarikci_fatura_tarihi) d.tedarikci_fatura_tarihi = v.tedarikci_fatura_tarihi;
    }
    if (tur === "alis_fatura" && (v.odemeler || []).length) d.odemeler = v.odemeler.map(odemeVerisi);
    if (t.tur === "satis_fatura" && v.tahsilat_tercihi) d.tahsilat_tercihi = v.tahsilat_tercihi;
  }
  return d;
}

function formAltDugmeler(t) {
  return el("div", {class: "satir"},
    btn("Taslak Kaydet", async () => {
      await taslakYaz(t);
      bildir("Taslak bu cihazda kaydedildi. Mali kayıt oluşturulmadı.");
    }),
    btn("Vazgeç", async () => {
      if (!confirm("Bu yerel taslak silinsin mi?")) return;
      await taslaklariBekle();
      const g = await taslakAl(t.id);
      if (kilitli(g)) throw new Error("Gönderilmiş işlemin sonucu önce sorgulanmalı.");
      await Depo.sil(taslakAnahtari(t));
      await geri();
    }, "tehlike"));
}

EKRAN.altiForm = async (kok, view, aktif) => {
  const t = await taslakAl(view.id);
  if (!aktif()) return;
  if (kilitli(t)) { kok.append(await gonderimGorunumu(t)); return; }
  const tur = temelTur(t.tur);
  if (tur === "tahsilat" || tur === "odeme") return altiMakbuzForm(kok, t, aktif);
  return altiTicariForm(kok, t, aktif);
};

async function altiTicariForm(kok, t, aktif) {
  const v = t.veri, tur = temelTur(t.tur), alis = alisMi(tur), fatura = faturaMi(tur);
  if (!islemYetkili(tur)) throw new Error("Bu işlem için yetkiniz yok.");
  const fiyatDegistir = alis ? yetki("alis_fiyat") : yetki("fiyat_degistir");
  const duzenleme = t.tur.endsWith("_duzenle");
  kok.append(el("h1", {}, duzenleme ? ALTI[tur].ad + " düzeltme" : ALTI[tur].yeni),
    hataKutusu(t) || "", el("div", {id: "taslakDurum", class: "kucuk soluk"}, "Yerel taslak — mali kayıt değildir."));
  const satirlar = el("div"), mesaj = el("div"), hesaplar = new Map();
  const toplam = el("div", {class: "toplam"}, el("span", {}, "Genel toplam"), el("strong", {class: "orta"}, "—"));
  let timer, no = 0;
  const kaydet = () => { otomatikKaydet(t); onizle(); };
  const bag = (a, kontrol, olay = "input") => {
    kontrol.addEventListener(olay, () => { v[a] = kontrol.value; kaydet(); });
    return kontrol;
  };
  async function fiyatAl(r, birim = r.birim) {
    return api("alti/fiyat" + qs({
      tur, cari_id: v.cari_id, para_birimi: v.para_birimi, tarih: v.tarih,
      stok_id: r.hizmet_id ? "" : r.stok_id, hizmet_id: r.hizmet_id || "", birim: birim || ""
    }));
  }
  async function onizleSimdi() {
    const n = ++no;
    if (!v.satirlar.length) { toplam.lastChild.textContent = para("0"); mesaj.replaceChildren(); return null; }
    try {
      const d = altiTicariVeri(t);
      const r = (await post(`alti/${tur}/onizleme`, d, baglam(t))).veri;
      if (n !== no) return null;
      const pb = tur === "siparis" ? r.para_birimi : "TRY";
      toplam.lastChild.textContent = para(r.toplamlar.genel_toplam, pb);
      r.satirlar.forEach((x, i) => {
        const h = hesaplar.get(i);
        if (h) h.replaceChildren(
          bilgi("İskonto tutarı", para(x.iskonto_tutari)),
          bilgi("Net tutar (KDV hariç)", para(x.net)),
          bilgi("KDV", para(x.kdv)), bilgi("Satır toplamı", para(x.toplam, pb)));
      });
      mesaj.replaceChildren(...(r.farklar || []).map(f => el("div", {class: "uyari"},
        `${f.urun}: fiyat ${para(f.eski_fiyat, v.para_birimi)} → ${para(f.yeni_fiyat, v.para_birimi)}`)));
      return r;
    } catch (e) {
      if (n === no) {
        toplam.lastChild.textContent = "—";
        mesaj.replaceChildren(el("div", {class: "kucuk soluk"}, e.message));
      }
      return null;
    }
  }
  function onizle() { clearTimeout(timer); timer = setTimeout(onizleSimdi, 400); }

  const cariKart = kart(el("div", {class: "soluk"}, alis ? "Tedarikçi" : "Müşteri"), el("h3", {}, t.cari.unvan));
  if (!duzenleme) {
    const secC = async c => {
      if (v.kaynak && Number(v.cari_id) !== Number(c.id)) throw new Error("Cariyi değiştirmek için önce kaynak bağlantısını kaldırın.");
      if (t.tur === "satis_fatura" && Number(v.cari_id) !== Number(c.id)) v.tahsilat_tercihi = varsayilanTercih();
      t.cari = {id: c.id, unvan: c.unvan}; v.cari_id = c.id;
      v.teslimat_adresi = [c.adres, c.ilce, c.il].filter(Boolean).join(", ");
      for (const r of v.satirlar) if (!r.manuel_fiyat) {
        const p = await fiyatAl(r);
        r.birim_fiyat = p.birim_fiyat == null ? "" : girisMetni(p.birim_fiyat);
        r.kdv_dahil = !!p.kdv_dahil;
      }
      await taslakYaz(t); await ciz();
    };
    cariKart.append(el("div", {class: "satir"}, btn("Cari değiştir", () => altiCariSec(tur, secC)),
      yetki("cari_yaz") ? btn("+ Yeni Kart", () => yeniCari(tur, secC)) : null));
  }
  const depo = secim([["", "Depo seçin"], ...S.ben.depolar.map(d => [d.id, d.ad])], v.depo_id,
    () => { v.depo_id = Number(depo.value); kaydet(); satirCiz(); });
  depo.disabled = !!v.kaynak;
  const paraBirimi = secim(tur === "alis_siparis" ? ["TRY"] : ["TRY", "USD", "EUR"], v.para_birimi || "TRY");
  if (![...paraBirimi.options].some(o => o.value === v.para_birimi)) {
    paraBirimi.append(el("option", {value: v.para_birimi}, v.para_birimi)); paraBirimi.value = v.para_birimi;
  }
  paraBirimi.disabled = !!v.kaynak;
  const kurAlan = el("div", {class: "kucuk soluk"});
  async function kurGoster(guncelle = false) {
    if (v.para_birimi === "TRY") { delete v.kur; kurAlan.textContent = ""; return; }
    try {
      const k = await api("alti/kur" + qs({para_birimi: v.para_birimi, tarih: v.tarih}));
      if (guncelle || !v.kur) { v.kur = String(k.kur); otomatikKaydet(t); }
      kurAlan.replaceChildren(el("span", {}, `Kur: ${miktar(v.kur)} · ${tarihYaz(k.kur_tarihi)} · ${k.kur_kaynagi || "Kaynak belirtilmemiş"} `));
      if (sabit(v.kur) !== sabit(k.kur)) kurAlan.append(btn("Güncel kuru kullan", async () => {
        v.kur = String(k.kur); await taslakYaz(t); await kurGoster(); onizle();
      }));
    } catch (e) { kurAlan.textContent = e.message; }
  }
  paraBirimi.addEventListener("change", async () => {
    const eski = v.para_birimi;
    try {
      v.para_birimi = paraBirimi.value;
      delete v.kur;
      const fiyatlar = await Promise.all(v.satirlar.map(r => fiyatAl(r)));
      v.satirlar.forEach((r, i) => {
        const p = fiyatlar[i];
        r.birim_fiyat = p.birim_fiyat == null ? "" : girisMetni(p.birim_fiyat);
        r.manuel_fiyat = false; r.giris_turu = "birim"; r.kdv_dahil = false;
        delete r.kdv_esasi_degisti;
        if (tur === "siparis") delete r.id;
      });
      await kurGoster(true); await taslakYaz(t); satirCiz(); onizle();
    } catch (e) { v.para_birimi = eski; paraBirimi.value = eski; delete v.kur; await kurGoster(); bildir(e.message); }
  });
  cariKart.append(subeSecimi(t) || "", alan("Depo", depo),
    el("div", {class: "izgara"},
      alan("İş tarihi", bag("tarih", input(v.tarih, {type: "date"}))),
      alan(fatura ? "Vade tarihi" : "Planlanan teslim", bag("termin_tarihi", input(v.termin_tarihi, {type: "date"})))),
    alan("Para birimi", paraBirimi), kurAlan);
  if (fatura && !v.termin_tarihi) cariKart.append(el("div", {class: "kucuk soluk"}, "Vade boşsa cari kartındaki vade süresi uygulanır."));
  if (tur === "alis_fatura") cariKart.append(el("div", {class: "izgara"},
    alan("Tedarikçi fatura no", bag("tedarikci_fatura_no", input(v.tedarikci_fatura_no, {autocomplete: "off"}))),
    alan("Tedarikçi fatura tarihi", bag("tedarikci_fatura_tarihi", input(v.tedarikci_fatura_tarihi, {type: "date"})))));
  cariKart.append(alan("Belge referansı", bag("referans", input(v.referans || ""))));
  kok.append(cariKart);
  kurGoster();

  if (fatura) {
    if (v.kaynak) {
      const k = kart(bilgi(v.kaynak.tur.endsWith("irsaliye") ? "Kaynak irsaliye" : "Kaynak sipariş", v.kaynak_no || String(v.kaynak.id)));
      if (!duzenleme) k.append(el("div", {class: "satir"},
        btn("Kaynağı yenile", async () => {
          const d = await api(`kaynak/${v.kaynak.tur}/${v.kaynak.id}`);
          if (!confirm("Satırlar kaynağın güncel kalan miktarlarıyla yenilensin mi?")) return;
          kaynakUygula(v, d); await taslakYaz(t); await ciz();
        }),
        btn("Kaynak bağlantısını kaldır", async () => {
          if (!confirm("Kaynak bağlantısı ve bağlı satırlar kaldırılsın mı?")) return;
          v.kaynak = null; v.kaynak_no = ""; v.satirlar = []; await taslakYaz(t); await ciz();
        })));
      kok.append(k);
    } else if (!duzenleme) kok.append(btn("Siparişten / irsaliyeden çağır", () => kaynakSec(t), "tam"));
  }

  async function urunEkle(u, birim, hizmet = false) {
    if (v.kaynak) throw new Error("Kaynak belgeye bağlı faturaya yeni satır eklenemez.");
    const temel = hizmet ? {hizmet_id: u.id} : {stok_id: u.id};
    const p = await fiyatAl(temel, birim || "");
    const yeni = {
      stok_id: hizmet ? null : u.id, hizmet_id: hizmet ? u.id : null, urun_adi: p.ad,
      birim: p.birim, birimler: p.birimler, miktar: "1",
      birim_fiyat: p.birim_fiyat == null ? "" : girisMetni(p.birim_fiyat),
      iskonto: "0", iskonto_2: "0", iskonto_3: "0", manuel_fiyat: false,
      kdv_orani: girisMetni(p.kdv_orani), kdv_dahil: !!p.kdv_dahil,
      giris_turu: "birim", giris_tutari: "", aciklama: "", barkod: u.okunan_barkod || ""
    };
    if (v.duzeltme) yeni.satir_uid = Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
    const mevcut = v.satirlar.find(r =>
      (hizmet ? r.hizmet_id === yeni.hizmet_id : (!r.hizmet_id && r.stok_id === yeni.stok_id)) &&
      r.birim === yeni.birim && !r.kaynak_satir_id && !r.id &&
      (r.giris_turu || "birim") === "birim" &&
      ayniSayi(r.birim_fiyat, yeni.birim_fiyat) &&
      ["iskonto", "iskonto_2", "iskonto_3"].every(a => ayniSayi(r[a], yeni[a])) &&
      ayniSayi(r.kdv_orani, yeni.kdv_orani) && !!r.kdv_dahil === !!yeni.kdv_dahil && !r.aciklama);
    if (mevcut) mevcut.miktar = girisMetni(cozSabit(sabit(ondalik(mevcut.miktar, "Miktar")) + sabit("1")));
    else v.satirlar.push(yeni);
    await taslakYaz(t); satirCiz(); onizle();
    return yeni;
  }

  function satirCiz() {
    hesaplar.clear();
    satirlar.replaceChildren(...v.satirlar.map((r, i) => {
      const bagli = !!(r.kaynak_satir_id || r.hizmet_id);
      const birimler = [...(r.birimler || [])];
      if (!birimler.includes(r.birim)) birimler.push(r.birim);
      const birim = secim(birimler, r.birim, async () => {
        try {
          const p = await fiyatAl(r, birim.value);
          r.birim = birim.value; r.birim_fiyat = p.birim_fiyat == null ? "" : girisMetni(p.birim_fiyat);
          r.manuel_fiyat = false; r.giris_turu = "birim"; r.kdv_dahil = false;
          delete r.kdv_esasi_degisti;
          kaydet(); satirCiz();
        } catch (e) { birim.value = r.birim; bildir(e.message); }
      }, {disabled: bagli});
      const sayisal = (a, ad, disabled = false, sonra = null) => {
        const x = input(r[a] ?? "", {inputmode: "decimal", disabled});
        x.addEventListener("input", () => { r[a] = x.value; if (sonra) sonra(); kaydet(); });
        return alan(ad, x);
      };
      const girisAdlari = {
        net: `Satır net tutarı — KDV hariç (${v.para_birimi})`,
        brut: `Satır toplamı — KDV dahil (${v.para_birimi})`,
        B: "B — Toplam tutar, miktara bölünür",
        H: "H — KDV dahil birim fiyat; KDV hariç fiyat bulunur",
        D: "D — KDV dahil birim fiyat"
      };
      const giris = secim([["birim", "Birim fiyat"], ["net", "Satır net tutarı (KDV hariç)"],
        ["brut", "Satır toplamı (KDV dahil)"], ["B", "B — Miktara böl"],
        ["H", "H — Çıplak fiyatı bul, +KDV"], ["D", "D — Girilen fiyat KDV dahil"]],
        r.giris_turu || "birim", () => {
          r.giris_turu = giris.value;
          if (r.giris_turu === "birim") r.manuel_fiyat = !!r.manuel_fiyat;
          else r.manuel_fiyat = true;
          kaydet(); satirCiz();
        }, {disabled: !fiyatDegistir});
      const kdvEsas = secim([["0", "KDV hariç (+KDV)"], ["1", "KDV dahil"]], r.kdv_dahil ? "1" : "0", () => {
        r.kdv_dahil = kdvEsas.value === "1";
        r.kdv_esasi_degisti = !r.kdv_esasi_degisti;
        kaydet(); satirCiz();
      }, {disabled: !fiyatDegistir || ["net", "brut", "H", "D"].includes(r.giris_turu)});
      const hesap = el("div", {class: "kucuk"});
      hesaplar.set(i, hesap);
      const detay = el("details", {class: "filtre", open: !!r.acik},
        el("summary", {}, "Ayrıntılar"),
        alan("Fiyat giriş şekli", giris),
        (r.giris_turu && r.giris_turu !== "birim") ? sayisal("giris_tutari", girisAdlari[r.giris_turu], !fiyatDegistir) : null,
        el("div", {class: "izgara"},
          alan("KDV oranı %", (() => {
            const x = input(r.kdv_orani ?? "", {inputmode: "decimal", disabled: !fiyatDegistir});
            x.addEventListener("input", () => { r.kdv_orani = x.value; kaydet(); }); return x;
          })()), alan("KDV esası", kdvEsas),
          sayisal("iskonto_2", "İskonto 2 %", !fiyatDegistir),
          sayisal("iskonto_3", "İskonto 3 %", !fiyatDegistir)),
        bilgi("Depo", (S.ben.depolar.find(d => String(d.id) === String(v.depo_id)) || {}).ad || "—"),
        alan("Satır açıklaması", (() => {
          const x = input(r.aciklama || "");
          x.addEventListener("input", () => { r.aciklama = x.value; kaydet(); }); return x;
        })()), hesap);
      detay.addEventListener("toggle", () => { r.acik = detay.open; });
      const ozet = el("div", {class: "kucuk soluk satir-ozet"});
      hesaplar.set(i, hesap);
      return kart(el("div", {class: "arasi"}, el("h3", {}, r.urun_adi),
        btn("Kaldır", () => { v.satirlar.splice(i, 1); kaydet(); satirCiz(); }, "tehlike")),
        r.kalan != null ? el("div", {class: "kucuk soluk"}, `Kaynakta kalan: ${miktar(r.kalan)} ${r.birim}`) : null,
        el("div", {class: "izgara"}, alan("Birim", birim), sayisal("miktar", "Miktar"),
          sayisal("birim_fiyat", `Birim fiyat (${v.para_birimi}, ${r.kdv_dahil ? "KDV dahil" : "KDV hariç"})`,
            !fiyatDegistir || (r.giris_turu && r.giris_turu !== "birim"), () => { r.manuel_fiyat = true; }),
          sayisal("iskonto", "İskonto %", !fiyatDegistir)),
        ozet, detay);
    }));
  }

  kok.append(el("h2", {}, "Satırlar"));
  if (!v.kaynak) {
    const arama = input("", {type: "search", placeholder: "Ürün adı, kodu veya barkod", id: "siparisArama"});
    const aramaSonuc = el("div");
    let at, an = 0;
    arama.addEventListener("input", () => {
      clearTimeout(at);
      at = setTimeout(async () => {
        const n = ++an;
        if (!arama.value.trim()) { aramaSonuc.replaceChildren(); return; }
        try {
          const r = await api("stok" + qs({q: arama.value, cari_id: v.cari_id, depo_id: v.depo_id || ""}));
          if (n !== an) return;
          aramaSonuc.replaceChildren(...r.kayitlar.map(u => btn(`${u.ad} · ${u.kod} · ${miktar(u.miktar)} ${u.birim}`,
            async () => { await urunEkle(u, u.birim); arama.value = ""; aramaSonuc.replaceChildren(); }, "kart tam")));
          if (!r.kayitlar.length) aramaSonuc.append(el("div", {class: "bos"}, "Ürün bulunamadı."));
        } catch (e) { aramaSonuc.replaceChildren(el("div", {class: "hata"}, e.message)); }
      }, 300);
    });
    const barkodIsle = async kod => {
      const r = await api("barkod" + qs({kod, cari_id: v.cari_id}));
      if (!r.urunler.length) return barkodYok(r, kod);
      if (r.urunler.length > 1) {
        kameraKapat(); urunSecimi(r.urunler, u => urunEkle(u, u.okunan_birim)); return true;
      }
      return (await urunEkle(r.urunler[0], r.urunler[0].okunan_birim)).urun_adi;
    };
    const elle = input("", {placeholder: "Barkodu elle yazın", autocomplete: "off", "aria-label": "Elle barkod"});
    const elleEkle = async () => {
      const kod = elle.value.trim(); if (!kod) return;
      const r = await barkodIsle(kod);
      if (r === false) arama.focus(); else { elle.value = ""; if (typeof r === "string") bildir(r); }
    };
    elle.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); elleEkle().catch(x => bildir(x.message)); } });
    const dugmeler = el("div", {class: "satir"}, btn("Kamera ile okut", () => kameraAc(barkodIsle), "ana"));
    if (fatura) dugmeler.append(btn("Hizmet / masraf ekle", async () => {
      const a = input("", {type: "search", placeholder: "Hizmet ara"});
      const l = el("div");
      const p = pencereAc(el("h2", {}, "Hizmet / masraf"), a, l, btn("Kapat", () => p.close(), "tam"));
      const yukle = async () => {
        const r = await api("alti/hizmetler" + qs({tur, q: a.value, adet: 100}));
        l.replaceChildren(...r.kayitlar.map(h => btn(`${h.ad} · ${h.kod}`, async () => {
          await urunEkle(h, h.birim, true); p.close();
        }, "kart tam")));
        if (!r.kayitlar.length) l.append(el("div", {class: "bos"}, "Hizmet kartı bulunamadı."));
      };
      let tm; a.addEventListener("input", () => { clearTimeout(tm); tm = setTimeout(() => yukle().catch(e => bildir(e.message)), 250); });
      await yukle();
    }));
    kok.append(arama, dugmeler, el("details", {class: "filtre"}, el("summary", {}, "Elle barkod gir"),
      el("div", {class: "satir"}, el("div", {class: "buyu"}, elle), btn("Ekle", elleEkle))), aramaSonuc);
  }
  kok.append(satirlar);

  const teslimler = ["", ...S.ben.teslim_sekilleri];
  if (v.teslim_sekli && !teslimler.includes(v.teslim_sekli)) teslimler.push(v.teslim_sekli);
  const ek = kart(
    alan("Teslimat adresi", bag(tur === "alis_siparis" ? "alis_teslim_adresi" : "teslimat_adresi",
      el("textarea", {}, (tur === "alis_siparis" ? v.alis_teslim_adresi : v.teslimat_adresi) || ""))),
    alan("Teslimat türü", bag("teslim_sekli", secim(teslimler.map(x => [x, x || "Belirtilmedi"]), v.teslim_sekli || ""), "change")),
    alan("Açıklama", bag("aciklama", el("textarea", {}, v.aciklama || ""))),
    alan("Not", bag("not", el("textarea", {}, v.not || ""))));
  if (fatura) ek.append(alan("Gerçek işlem saati (isteğe bağlı)", bag("islem_saati", input(v.islem_saati || "", {type: "time", step: "1"}))));
  kok.append(el("h2", {}, "Teslimat ve açıklamalar"), ek);

  if (tur === "satis_fatura") {
    if (!duzenleme) {
      if (v.tahsilat_tercihi === undefined) v.tahsilat_tercihi = varsayilanTercih();
      if ((v.odemeler || []).length) {
        v.odemeler = [];
        kok.append(el("div", {class: "uyari"}, "Taslaktaki eski tahsilat satırları kaldırıldı. Tahsilat, fatura kaydından sonra makbuzla alınır."));
        otomatikKaydet(t);
      }
      kok.append(el("h2", {}, "Tahsilat"), tercihSecimi(t, kaydet));
    }
  } else if (fatura && !v.duzeltme) {
    const yon = "odeme";
    const odemeKok = el("div");
    kok.append(el("h2", {}, alis ? "Ödeme" : "Tahsilat"), odemeKok);
    if (yetki(yon)) {
      try {
        const h = await api(`makbuz/${yon}/hesaplar`);
        odemeKok.append(el("p", {class: "kucuk soluk"}, "Ödeme eklemezseniz fatura açık olarak kaydedilir."),
          odemeEditoru(t, yon, h.hesaplar, onizle));
      } catch (e) { odemeKok.append(el("div", {class: "hata"}, e.message)); }
    } else odemeKok.append(el("p", {class: "kucuk soluk"}, "Fatura ödeme kaydı olmadan oluşturulur."));
  }
  if (!aktif()) return;
  kok.append(mesaj, toplam, formAltDugmeler(t));

  async function ozetGoster(kayit) {
    clearTimeout(timer);
    v.kayit = kayit;
    await taslakYaz(t);
    const d = altiTicariVeri(t);
    if (t.tur === "satis_fatura") {
      if (!d.tahsilat_tercihi) throw new Error(tahsilatEngeli() ? tahsilatEngeli() + " Açık Hesap seçin." : "Tahsilat tercihini seçin.");
      if (d.tahsilat_tercihi === "sonra_tahsilat" && tahsilatEngeli()) throw new Error(tahsilatEngeli());
    }
    const r = (await post(`alti/${tur}/onizleme`, d, baglam(t))).veri;
    const pb = tur === "siparis" ? r.para_birimi : "TRY";
    const icerik = [
      el("h2", {}, ALTI[tur].ad + " özeti"),
      kart(bilgi("Cari", r.cari), bilgi("Depo", r.depo), bilgi("İş tarihi", tarihYaz(d.tarih)),
        bilgi(fatura ? "Vade" : "Teslim tarihi", tarihYaz(r.termin_tarihi || d.termin_tarihi)),
        d.para_birimi !== "TRY" ? bilgi("Kur", miktar(r.kur)) : null,
        bilgi("Tedarikçi fatura no", d.tedarikci_fatura_no),
        bilgi("Kayıt", v.duzeltme ? "Düzeltme (onay durumu ve ödemeler korunur)" : kayit === "kesin" ? "Kesin kayıt" : "Onaya gönder")),
      ...r.satirlar.map(x => kart(el("strong", {}, x.urun_adi),
        el("div", {class: "arasi"}, el("span", {}, `${miktar(x.miktar)} ${x.birim} × ${para(x.birim_fiyat, d.para_birimi)}`),
          el("strong", {}, para(x.toplam, pb))))),
      ...(r.uyarilar || []).map(x => el("div", {class: "uyari"}, x)),
      ...(r.farklar || []).map(x => el("div", {class: "uyari"},
        `${x.urun}: fiyat değişti. ${para(x.eski_fiyat, d.para_birimi)} → ${para(x.yeni_fiyat, d.para_birimi)}`)),
      toplamlar(r.toplamlar, pb)
    ];
    if (t.tur === "satis_fatura") icerik.push(kart(
      bilgi("Tahsilat tercihi", TERCIHLER[r.tahsilat_tercihi || d.tahsilat_tercihi]),
      el("div", {class: "kucuk soluk"}, d.tahsilat_tercihi === "acik_hesap" ? "Tahsilat makbuzu oluşturulmayacak." :
        kayit === "kesin" ? "Fatura kaydından sonra tahsilat makbuzu formu açılacak." :
          "Onay bekleyen fatura için tahsilat formu açılmaz."),
      r.mevcut_avans != null && sabit(r.mevcut_avans, 2) > 0n ? el("div", {class: "uyari"},
        `Carinin ${para(r.mevcut_avans)} kayıtlı avansı var. Ortak onay kuralı bu avansı açık evraklara uygulayabilir.`) : null));
    if (tur === "alis_fatura" && !v.duzeltme) icerik.push(kart(bilgi("Ödeme", para(r.odeme_toplami || "0")),
      bilgi("Açık kalacak", para(cozSabit(sabit(r.toplamlar.genel_toplam, 2) - sabit(r.odeme_toplami || "0", 2), 2)))));
    if (r.farklar && r.farklar.length) {
      icerik.push(btn("Güncel fiyatları taslağa uygula", async () => {
        r.farklar.forEach(f => {
          const x = v.satirlar[f.satir - 1];
          if (x) { x.birim_fiyat = girisMetni(f.yeni_fiyat); x.manuel_fiyat = false; }
        });
        await taslakYaz(t); $("pencere").close(); await ciz();
      }, "ana tam"));
    } else {
      let gonderildi = false;
      icerik.push(btn(v.duzeltme ? "Düzeltmeyi Kaydet" : kayit === "kesin" ? "Onayla ve Kesin Kaydet" : "Onaya Gönder", async () => {
        if (gonderildi) return;
        gonderildi = true;
        $("pencere").close();
        const onay = {...d, onay_toplam: String(r.toplamlar.genel_toplam)};
        if (d.para_birimi !== "TRY") onay.kur = String(r.kur);
        await gonder(t, onay);
      }, "ana tam", {disabled: !islemAcik(tur)}));
    }
    if (!islemAcik(tur)) icerik.push(el("div", {class: "uyari"}, "Bu işlem türü sunucuda kayıt için kapalı. Taslağınız korunur."));
    icerik.push(btn("Düzenlemeye dön", () => $("pencere").close(), "tam"));
    pencereAc(icerik);
  }
  const onayYetkisi = tur === "satis_fatura" ? yetki("satis_fatura_onay") :
    tur === "alis_fatura" ? yetki("alis_fatura_onay") : true;
  kok.append(v.duzeltme ? el("div", {class: "alti-menu"}, btn("Düzeltmeyi Kaydet", () => ozetGoster("kesin"), "ana tam"))
    : el("div", {class: "alti-menu"},
    onayYetkisi ? btn("Kesin Kaydet", () => ozetGoster("kesin"), "ana tam") : null,
    btn("Onaya Gönder", () => ozetGoster("onaya_gonder"), "tam")));
  satirCiz(); onizle();
}
function altiMakbuzVeri(t) {
  const v = t.veri;
  const odemeler = v.odemeler.map(odemeVerisi);
  const d = {
    cari_id: Number(v.cari_id), tarih: v.tarih, para_birimi: "TRY",
    tutar: cozSabit(odemeToplami(v.odemeler), 2), odemeler,
    aciklama: v.aciklama || "", referans: v.referans || "",
    dagitim: v.mod === "secili" ? Object.entries(v.secimler || {}).map(([id, tutar]) => ({
      hareket_id: Number(id), tutar: ondalik(tutar, "Kapama payı")
    })) : [],
    avans: v.mod === "avans"
  };
  if (v.mod === "secili" && !d.dagitim.length) throw new Error("Kapatılacak evrakları seçin.");
  if (v.islem_saati) { d.islem_saati = v.islem_saati; d.saat_kaynagi = "kullanici"; }
  if (v.sube_id) d.sube_id = Number(v.sube_id);
  if (v.fatura_id) d.fatura_id = v.fatura_id;
  if (t.tur === "odeme" && v.masraf && sabit(ondalik(v.masraf, "Banka masrafı"), 2) > 0n) {
    if (!v.masraf_hizmet) throw new Error("Banka masrafı için gider kartı seçin.");
    d.masraf = {tutar: ondalik(v.masraf, "Banka masrafı"), hizmet_id: Number(v.masraf_hizmet)};
  }
  return d;
}

async function faturaTahsilatFormu(kok, t, aktif) {
  const v = t.veri;
  const vazgec = async () => {
    await taslaklariBekle();
    const g = await taslakAl(t.id);
    if (kilitli(g)) throw new Error("Gönderilmiş tahsilatın sonucu önce sorgulanmalı.");
    await Depo.sil(taslakAnahtari(t));
    const mesaj = "Fatura kaydedildi, tahsilat yapılmadı";
    const onceki = S.yigin[S.yigin.length - 2];
    if (onceki && onceki.tur === "fatura" && onceki.alt === "satis" && Number(onceki.id) === Number(v.fatura_id)) {
      onceki.mesaj = mesaj;
      return geri();
    }
    S.yigin[S.yigin.length - 1] = {tur: "fatura", alt: "satis", id: v.fatura_id, mesaj};
    await ciz();
  };
  kok.append(el("h1", {}, "Tahsilat Makbuzu"),
    v.satis_sonrasi && !t.hata ? el("div", {class: "basari"}, `Fatura ${v.kaynak_no} kaydedildi. Tahsilat henüz yapılmadı.`) : "",
    hataKutusu(t) || "",
    el("div", {id: "taslakDurum", class: "kucuk soluk"}, "Yerel taslak — mali kayıt değildir."));
  let hesap, acik, f;
  try {
    [hesap, acik, f] = await Promise.all([api("makbuz/tahsilat/hesaplar"),
      api(`makbuz/tahsilat/cari/${v.cari_id}`), api(`fatura/satis/${v.fatura_id}`)]);
  } catch (e) {
    if (!aktif()) return;
    kok.append(el("div", {class: "hata"}, "Fatura veya hesap bilgileri alınamadı. Tahsilat gönderilemez. " + e.message),
      btn("Tekrar dene", () => ciz(), "tam"), btn("Vazgeç", vazgec, "tam"));
    return;
  }
  if (!aktif()) return;
  const kalemler = acik.kalemler.filter(k => (f.acik_kalemler || []).includes(k.hareket_id));
  const acikTop = kalemler.reduce((a, k) => a + sabit(k.kalan, 2), 0n);
  const sube = (S.ben.subeler || []).find(s => String(s.id) === String(f.sube_id));
  kok.append(kart(
    el("div", {class: "soluk"}, "Kaynak Fatura / Kapatılacak Evrak"),
    el("h3", {}, "✓ " + f.belge_no),
    bilgi("Cari", f.cari), bilgi("Firma", S.firma.ad), bilgi("Şube", sube ? sube.ad : null),
    bilgi("Para birimi", f.para_birimi), bilgi("Fatura toplamı", para(f.tutar)),
    bilgi("Güncel kalan", para(cozSabit(acikTop, 2)))));
  const degisti = v.kaynak_surum && (v.kaynak_surum !== f.surum || Number(v.cari_id) !== Number(f.cari_id) ||
    v.kaynak_pb !== f.para_birimi || sabit(v.kaynak_acik || "0", 2) !== acikTop);
  if (!f.tahsilata_uygun || acikTop <= 0n) {
    kok.append(el("div", {class: "uyari"}, "Faturanın tahsil edilebilir açık tutarı kalmadı."),
      btn("Faturayı aç", () => belgeAc("satis", f.id), "ana tam"),
      btn("Taslağı kapat", async () => {
        await taslaklariBekle();
        if (kilitli(await taslakAl(t.id))) throw new Error("Gönderilmiş tahsilatın sonucu önce sorgulanmalı.");
        await Depo.sil(taslakAnahtari(t));
        S.yigin[S.yigin.length - 1] = {tur: "fatura", alt: "satis", id: f.id};
        await ciz();
      }, "tam"));
    return;
  }
  if (degisti) {
    kok.append(el("div", {class: "hata"}, "Kaynak fatura veya kalan tutar bu taslak açıldıktan sonra değişti. Eski taslak kaydedilmez."),
      btn("Güncel bilgilerle yeniden başla", async () => {
        if (kilitli(await taslakAl(t.id))) throw new Error("Gönderilmiş tahsilatın sonucu önce sorgulanmalı.");
        t.cari = {id: f.cari_id, unvan: f.cari};
        t.veri = {...faturaTahsilatVerisi(f), satis_sonrasi: v.satis_sonrasi};
        await taslakYaz(t); await ciz();
      }, "ana tam"), btn("Vazgeç", vazgec, "tam"));
    return;
  }
  Object.assign(v, {kaynak_surum: f.surum, kaynak_pb: f.para_birimi, kaynak_acik: cozSabit(acikTop, 2),
    kaynak_kalemler: kalemler.map(k => k.hareket_id), kaynak_no: f.belge_no, mod: "secili", sube_id: f.sube_id || ""});
  if (!v.kaynak_hazir) {
    if (!v.odemeler[0].tutar) v.odemeler[0].tutar = girisMetni(cozSabit(acikTop, 2));
    v.kaynak_hazir = true;
    await taslakYaz(t);
  }
  const toplam = el("div", {class: "toplam"}), ozet = kart();
  const fazla = el("input", {type: "checkbox", checked: !!v.fazla_avans,
    onchange: () => { v.fazla_avans = fazla.checked; otomatikKaydet(t); }});
  const fazlaAlan = el("label", {class: "check"}, fazla, "Fazla tutar avans olarak kaydedilsin");
  const dagit = top => {
    let kalan = top;
    v.secimler = {};
    for (const k of kalemler) {
      const a = sabit(k.kalan, 2), p = kalan < a ? kalan : a;
      if (p > 0n) v.secimler[k.hareket_id] = girisMetni(cozSabit(p, 2));
      kalan -= p > 0n ? p : 0n;
    }
  };
  const guncelle = () => {
    try {
      const top = odemeToplami(v.odemeler);
      dagit(top);
      toplam.replaceChildren(el("span", {}, "Makbuz toplamı"), el("strong", {class: "orta"}, para(cozSabit(top, 2))));
      const sonra = top < acikTop ? acikTop - top : 0n;
      ozet.replaceChildren(bilgi("Bu faturaya uygulanacak", para(cozSabit(top < acikTop ? top : acikTop, 2))),
        bilgi("Kayıttan sonra kalan borç", para(cozSabit(sonra, 2))));
      if (top > acikTop) ozet.append(el("div", {class: "uyari"}, `Tutar açık tutarı ${para(cozSabit(top - acikTop, 2))} aşıyor.`), fazlaAlan);
      else { v.fazla_avans = false; fazla.checked = false; }
    } catch (e) { ozet.replaceChildren(el("div", {class: "kucuk soluk"}, e.message)); }
  };
  const tarihK = input(v.tarih, {type: "date"});
  const saat = bagla(t, "islem_saati", input(v.islem_saati || "", {type: "time", step: "1"}));
  tarihK.addEventListener("change", () => {
    v.tarih = tarihK.value;
    if (v.tarih !== simdiTR().tarih) { v.islem_saati = ""; saat.value = ""; }
    otomatikKaydet(t);
  });
  kok.append(el("h2", {}, "Tahsilat yöntemi ve hesap"),
    odemeEditoru(t, "tahsilat", hesap.hesaplar, guncelle, 1), toplam, ozet,
    kart(el("div", {class: "izgara"}, alan("Tahsilat tarihi", tarihK), alan("Tahsilat saati", saat)),
      el("div", {class: "kucuk soluk"}, "Saat boşsa bugünkü tahsilat için sunucu saati kullanılır."),
      alan("Açıklama", bagla(t, "aciklama", el("textarea", {}, v.aciklama || "")))));
  const avanslar = acik.avanslar || [];
  if (avanslar.length) kok.append(el("details", {class: "filtre"}, el("summary", {}, `Mevcut avanslar (${avanslar.length})`),
    ...avanslar.map(a => kart(bilgi(a.belge_no, para(a.tutar)), bilgi("Tarih", tarihYaz(a.tarih)),
      btn("Avansı evraka mahsup et", () => avansPenceresi(t, a, kalemler), "tam")))));
  let mesgul = false;
  kok.append(el("div", {class: "alti-menu"}, btn("Kaydet", async () => {
    if (mesgul) return;
    mesgul = true;
    try {
      const top = odemeToplami(v.odemeler);
      dagit(top);
      await taslakYaz(t);
      if (top > acikTop && !v.fazla_avans) throw new Error("Tahsilat tutarı açık tutarı aşıyor. Tutarı düzeltin veya fazla tutarın avans olmasını seçin.");
      const d = {...altiMakbuzVeri(t), fatura_surum: v.kaynak_surum, fatura_para_birimi: v.kaynak_pb,
        fazla_avans: top > acikTop && !!v.fazla_avans};
      const r = (await post("alti/tahsilat/onizleme", d, baglam(t))).veri;
      for (const x of r.dagitim) {
        const k = kalemler.find(y => Number(y.hareket_id) === Number(x.hareket_id));
        if (!k || sabit(k.kalan, 2) !== sabit(x.acik, 2)) {
          bildir("Faturanın kalan tutarı değişti. Güncel bilgiler gösteriliyor.");
          return await ciz();
        }
      }
      const onay = {...d, beklenen: r.beklenen};
      if (r.pos) onay.pos_onay = {komisyon: String(r.pos.komisyon), valor_tarihi: r.pos.valor_tarihi};
      let gonderildi = false;
      pencereAc(el("h2", {}, "Tahsilat Makbuzu özeti"),
        kart(bilgi("Cari", r.cari), bilgi("Kaynak fatura", v.kaynak_no), bilgi("Tutar", para(r.tutar)),
          ...r.dagitim.map(x => bilgi(x.evrak_no, `${para(x.tutar)} · kalan ${para(x.kalan)}`)),
          sabit(r.avans || "0", 2) > 0n ? bilgi("Avans", para(r.avans)) : null,
          ...(r.poslar || []).map(posBilgi)),
        !islemAcik("tahsilat") ? el("div", {class: "uyari"}, "Bu işlem türü sunucuda kayıt için kapalı. Taslağınız korunur.") : null,
        btn("Onayla ve Kesin Kaydet", async () => {
          if (gonderildi) return;
          gonderildi = true;
          $("pencere").close();
          await gonder(t, onay);
        }, "ana tam", {disabled: !islemAcik("tahsilat")}),
        btn("Düzenlemeye dön", () => $("pencere").close(), "tam"));
    } finally { mesgul = false; }
  }, "ana tam"),
  btn("Vazgeç", vazgec, "tam"),
  btn("Taslak Kaydet", async () => { await taslakYaz(t); bildir("Taslak bu cihazda kaydedildi. Mali kayıt oluşturulmadı."); }, "tam")));
  guncelle();
}

async function altiMakbuzForm(kok, t, aktif) {
  const v = t.veri, tur = t.tur;
  if (!islemYetkili(tur)) throw new Error("Bu işlem için yetkiniz yok.");
  if (tur === "tahsilat" && v.fatura_id) return faturaTahsilatFormu(kok, t, aktif);
  kok.append(el("h1", {}, ALTI[tur].yeni), hataKutusu(t) || "",
    el("div", {id: "taslakDurum", class: "kucuk soluk"}, "Yerel taslak — mali kayıt değildir."));
  let hesap = {hesaplar: [], giderler: []}, acik = null, hata = null;
  try {
    [hesap, acik] = await Promise.all([
      api(`makbuz/${tur}/hesaplar`), api(`makbuz/${tur}/cari/${v.cari_id}`)
    ]);
  } catch (e) { hata = e; }
  if (!aktif()) return;
  const toplam = el("div", {class: "toplam"});
  const ozet = el("div", {class: "kart"});
  function guncelle() {
    try {
      const top = odemeToplami(v.odemeler);
      toplam.replaceChildren(el("span", {}, "Makbuz toplamı"), el("strong", {class: "orta"}, para(cozSabit(top, 2))));
      if (v.mod === "secili") {
        const k = Object.values(v.secimler).reduce((a, x) => a + sabit(ondalik(x || "0"), 2), 0n);
        ozet.replaceChildren(bilgi("Seçili evraklara uygulanan", para(cozSabit(k, 2))),
          top >= k ? bilgi("Kalan avans", para(cozSabit(top - k, 2))) :
            el("div", {class: "hata"}, "Dağıtılan tutar makbuz tutarını aşıyor."));
      } else ozet.replaceChildren(el("div", {class: "kucuk soluk"},
        v.mod === "avans" ? "Tutarın tamamı avans olarak kaydedilir." :
          "Evrak seçilmedi. Sunucu uygun açık evrakları FIFO sırasıyla kapatır."));
    } catch (e) { ozet.replaceChildren(el("div", {class: "kucuk soluk"}, e.message)); }
  }
  const tarihK = input(v.tarih, {type: "date"});
  tarihK.addEventListener("change", () => {
    v.tarih = tarihK.value;
    if (v.tarih !== simdiTR().tarih) { v.islem_saati = ""; saat.value = ""; }
    otomatikKaydet(t);
  });
  const saat = bagla(t, "islem_saati", input(v.islem_saati || "", {type: "time", step: "1"}));
  const baslik = kart(el("h3", {}, t.cari.unvan));
  if (!v.fatura_id) baslik.append(el("div", {class: "satir"},
    btn("Cari değiştir", () => altiCariSec(tur, async c => {
      t.cari = {id: c.id, unvan: c.unvan}; v.cari_id = c.id; v.secimler = {}; v.mod = "fifo";
      await taslakYaz(t); await ciz();
    })),
    yetki("cari_yaz") ? btn("+ Yeni Kart", () => yeniCari(tur, async c => {
      t.cari = {id: c.id, unvan: c.unvan}; v.cari_id = c.id; v.secimler = {}; v.mod = "fifo";
      await taslakYaz(t); await ciz();
    })) : null));
  baslik.append(subeSecimi(t) || "",
    el("div", {class: "izgara"}, alan("İş tarihi", tarihK), alan("Gerçek işlem saati", saat)),
    el("div", {class: "kucuk soluk"}, "Saat boşsa bugünkü işlem için sunucu saati kullanılır; geçmiş tarihli işleme saat eklenmez."),
    bilgi("Para birimi", "TRY — Türk lirası"),
    alan("Referans", bagla(t, "referans", input(v.referans || ""))),
    alan("Açıklama", bagla(t, "aciklama", el("textarea", {}, v.aciklama || ""))));
  kok.append(baslik, el("h2", {}, tur === "odeme" ? "Ödeme yöntemi ve hesap" : "Tahsilat yöntemi ve hesap"),
    odemeEditoru(t, tur, hesap.hesaplar, guncelle, 1), toplam);

  if (tur === "odeme") {
    const hizmet = secim([["", "Gider kartı seçin"], ...(hesap.giderler || []).map(h => [h.id, h.ad])], v.masraf_hizmet || "");
    kok.append(el("details", {class: "filtre", open: !!v.masraf}, el("summary", {}, "Ayrı banka masrafı"),
      alan("Banka masrafı (₺)", bagla(t, "masraf", input(v.masraf || "", {inputmode: "decimal"}))),
      alan("Gider kartı", bagla(t, "masraf_hizmet", hizmet, "change")),
      el("div", {class: "kucuk soluk"}, "Masraf ayrı gider olarak kaydedilir; tedarikçi ödemesine eklenmez.")));
  }
  kok.append(el("h2", {}, "Kapanacak Evrak Seç"));
  if (hata) {
    kok.append(el("div", {class: "hata"}, "Açık evraklar alınamadı. Makbuz gönderilemez. " + hata.message),
      btn("Tekrar dene", () => ciz(), "tam"), formAltDugmeler(t));
    return;
  }
  if (v.fatura_id && !v.kaynak_hazir) {
    v.mod = "secili"; v.secimler = {};
    for (const k of acik.kalemler) {
      if ((v.kaynak_kalemler || []).includes(k.hareket_id)) v.secimler[k.hareket_id] = girisMetni(k.kalan);
    }
    if (!v.odemeler[0].tutar) {
      const top = Object.values(v.secimler).reduce((a, x) => a + sabit(ondalik(x), 2), 0n);
      v.odemeler[0].tutar = girisMetni(cozSabit(top, 2));
    }
    v.kaynak_hazir = true;
    await taslakYaz(t);
    // İlk ödeme satırının değerini kaynak tutarla yenile.
    const ilk = [...kok.querySelectorAll("input")].find(x => x.getAttribute("aria-label") === "Ödeme tutarı 1");
    if (ilk) ilk.value = v.odemeler[0].tutar;
  }
  if (v.fatura_id) kok.append(el("div", {class: "uyari"}, "Kaynak fatura: " + (v.kaynak_no || v.fatura_id)));
  const modlar = [["fifo", "Seçim yok — FIFO"], ["secili", "Seçili evraklar"], ["avans", "Tamamı avans"]];
  const mod = secim(v.fatura_id ? [["secili", "Kaynak fatura"]] : modlar, v.mod, async () => {
    v.mod = mod.value;
    if (v.mod !== "secili") v.secimler = {};
    await taslakYaz(t); await ciz();
  });
  kok.append(alan("Dağıtım", mod));
  if (acik.evrak_secimi_zorunlu) kok.append(el("div", {class: "uyari"}, "Bu cari için kapatılacak evrakları seçin."));

  const ara = input("", {type: "search", placeholder: "Evrak no veya tür ara", "aria-label": "Açık evrak ara"});
  const buAy = el("input", {type: "checkbox"});
  const evraklar = el("div");
  let sayfa = 1;
  const kaynaklar = acik.kalemler.filter(k => !v.fatura_id || (v.kaynak_kalemler || []).includes(k.hareket_id));
  function evrakCiz() {
    const ay = simdiTR().tarih.slice(0, 7);
    const q = trNorm(ara.value.trim());
    const uygun = kaynaklar.filter(k => (!q || trNorm(`${k.evrak_no} ${k.tur}`).includes(q)) &&
      (!buAy.checked || String(k.tarih || "").startsWith(ay)));
    evraklar.replaceChildren();
    for (const k of uygun.slice(0, sayfa * 20)) {
      const secili = Object.prototype.hasOwnProperty.call(v.secimler, k.hareket_id);
      const check = el("input", {type: "checkbox", checked: secili});
      const pay = input(secili ? v.secimler[k.hareket_id] : "", {inputmode: "decimal", disabled: !secili});
      const kalan = el("div", {class: "kucuk soluk"});
      const hesapla = () => {
        try {
          const p = check.checked ? sabit(ondalik(pay.value || "0"), 2) : 0n;
          kalan.textContent = "İşlem sonrası kalan: " + para(cozSabit(sabit(k.kalan, 2) - p, 2));
        } catch (_) { kalan.textContent = "Kapama payı geçersiz."; }
        guncelle();
      };
      check.addEventListener("change", () => {
        if (check.checked) {
          v.mod = "secili"; mod.value = "secili";
          let p = sabit(k.kalan, 2);
          try {
            const top = odemeToplami(v.odemeler);
            const diger = Object.values(v.secimler).reduce((a, x) => a + sabit(ondalik(x || "0"), 2), 0n);
            if (top > 0n && top - diger > 0n && top - diger < p) p = top - diger;
          } catch (_) {}
          pay.value = girisMetni(cozSabit(p, 2));
          v.secimler[k.hareket_id] = pay.value;
        } else {
          delete v.secimler[k.hareket_id]; pay.value = "";
        }
        pay.disabled = !check.checked; hesapla(); otomatikKaydet(t);
      });
      pay.addEventListener("input", () => { v.secimler[k.hareket_id] = pay.value; hesapla(); otomatikKaydet(t); });
      evraklar.append(kart(el("label", {class: "check"}, check, `${k.tur || "Evrak"} · ${k.evrak_no}`),
        bilgi("Tarih", tarihYaz(k.tarih)), bilgi("Açık tutar", para(k.kalan, k.para_birimi)),
        alan("Bu işlemle kapanacak", pay), kalan));
      hesapla();
    }
    if (!uygun.length) evraklar.append(el("div", {class: "bos"},
      kaynaklar.length ? "Filtreye uygun evrak yok." : "Açık evrak yok. Makbuz avans olarak kaydedilir."));
    if (uygun.length > sayfa * 20) evraklar.append(btn("Daha fazla göster", () => { sayfa++; evrakCiz(); }, "tam"));
  }
  ara.addEventListener("input", () => { sayfa = 1; evrakCiz(); });
  buAy.addEventListener("change", () => { sayfa = 1; evrakCiz(); });
  kok.append(ara, el("label", {class: "check"}, buAy, "Bu Ay"), evraklar);
  evrakCiz();
  const eksik = Object.keys(v.secimler).filter(id => !kaynaklar.some(k => String(k.hareket_id) === String(id)));
  if (eksik.length) kok.append(el("div", {class: "hata"}, "Seçilen bazı evraklar artık açık değil.",
    btn("Kapanmış seçimleri kaldır", async () => {
      eksik.forEach(id => delete v.secimler[id]); await taslakYaz(t); await ciz();
    }, "tam")));
  kok.append(ozet);
  if (kaynaklar.length) kok.append(btn("Tutarı seçili evraklara dağıt", async () => {
    const ids = Object.keys(v.secimler);
    if (!ids.length) throw new Error("Önce kapatılacak evrakları seçin.");
    let kalan = odemeToplami(v.odemeler);
    if (kalan <= 0n) throw new Error("Makbuz tutarı sıfırdan büyük olmalı.");
    for (const k of kaynaklar) {
      if (!ids.includes(String(k.hareket_id))) continue;
      const a = sabit(k.kalan, 2), p = kalan < a ? kalan : a;
      if (p <= 0n) delete v.secimler[k.hareket_id];
      else v.secimler[k.hareket_id] = girisMetni(cozSabit(p, 2));
      kalan -= p;
    }
    await taslakYaz(t); evrakCiz(); guncelle();
  }, "tam"));

  const avanslar = (acik.avanslar || []);
  if (avanslar.length && kaynaklar.length) {
    kok.append(el("details", {class: "filtre"}, el("summary", {}, `Mevcut avanslar (${avanslar.length})`),
      ...avanslar.map(a => kart(bilgi(a.belge_no, para(a.tutar)), bilgi("Tarih", tarihYaz(a.tarih)),
        btn("Avansı evraka mahsup et", () => avansPenceresi(t, a, kaynaklar), "tam")))));
  }
  kok.append(formAltDugmeler(t), btn("Kesin Kaydet", async () => {
    await taslakYaz(t);
    const d = altiMakbuzVeri(t);
    const r = (await post(`alti/${tur}/onizleme`, d, baglam(t))).veri;
    const onay = {...d, beklenen: r.beklenen};
    if (r.pos) onay.pos_onay = {komisyon: String(r.pos.komisyon), valor_tarihi: r.pos.valor_tarihi};
    pencereAc(el("h2", {}, ALTI[tur].ad + " özeti"),
      kart(bilgi("Cari", r.cari), bilgi("Tutar", para(r.tutar)),
        ...r.dagitim.map(x => bilgi(x.evrak_no, `${para(x.tutar)} · kalan ${para(x.kalan)}`)),
        bilgi("Evraklara uygulanan", para(r.kapanan)), bilgi("Kalan avans", para(r.avans)),
        sabit(r.masraf || "0") > 0n ? bilgi("Ayrı banka masrafı", para(r.masraf)) : null,
        ...(r.poslar || []).map(posBilgi)),
      !islemAcik(tur) ? el("div", {class: "uyari"}, "Bu işlem türü sunucuda kayıt için kapalı. Taslağınız korunur.") : null,
      btn("Onayla ve Kesin Kaydet", async () => { $("pencere").close(); await gonder(t, onay); },
        "ana tam", {disabled: !islemAcik(tur)}),
      btn("Düzenlemeye dön", () => $("pencere").close(), "tam"));
  }, "ana tam"));
  guncelle();
}

function avansPenceresi(t, a, kaynaklar) {
  const sec = secim(kaynaklar.map(k => [k.hareket_id, `${k.evrak_no} · ${para(k.kalan)}`]), kaynaklar[0].hareket_id);
  const tutar = input("", {inputmode: "decimal"});
  const ayarla = () => {
    const k = kaynaklar.find(x => String(x.hareket_id) === sec.value);
    const x = sabit(a.tutar, 2), y = sabit(k.kalan, 2);
    tutar.value = girisMetni(cozSabit(x < y ? x : y, 2));
  };
  sec.addEventListener("change", ayarla); ayarla();
  pencereAc(el("h2", {}, "Avans mahsubu"), el("p", {}, "Yeni kasa veya banka hareketi oluşturulmaz."),
    bilgi("Avans", `${a.belge_no} · ${para(a.tutar)}`), alan("Kapatılacak evrak", sec), alan("Tutar", tutar),
    btn("Mahsubu kaydet", async () => {
      const d = {tur: t.tur, cari_id: Number(t.veri.cari_id), avans_id: a.hareket_id,
        hareket_id: Number(sec.value), tutar: ondalik(tutar.value), tarih: simdiTR().tarih};
      $("pencere").close();
      await altiKomut("avans_mahsup", t.cari, d);
    }, "ana tam", {disabled: !islemAcik(t.tur)}),
    btn("Vazgeç", () => $("pencere").close(), "tam"));
}

async function altiKomut(tur, c, veri) {
  const mevcut = (await taslakListesi()).find(t => t.tur === tur && t.durum !== "kaydedildi" &&
    t.durum !== "hata" && JSON.stringify(t.veri) === JSON.stringify(veri));
  if (mevcut) return git("altiForm", {id: mevcut.id});
  const t = await altiTaslak(tur, c, veri);
  await gonder(t, veri);
}
async function altiOnayla(tur, d) {
  if (!confirm(`${d.belge_no} onaylansın mı?`)) return;
  return altiKomut(tur + "_onay", {id: d.cari_id, unvan: d.cari}, {belge_id: d.id, surum: d.surum});
}

function belgeHedefi(tur, id) {
  if (tur === "siparis") return ["siparisDetay", {id}];
  if (tur === "alis_siparis") return ["alisSiparisDetay", {id}];
  if (tur === "satis_fatura" || tur === "satis") return ["fatura", {alt: "satis", id}];
  if (tur === "alis_fatura" || tur === "alis") return ["fatura", {alt: "alis", id}];
  if (tur === "tahsilat") return ["tahsilatDetay", {id}];
  if (tur === "odeme") return ["odemeDetay", {id}];
  if (tur === "cari") return ["cariDetay", {id}];
  if (tur === "satis_irsaliye" || tur === "alis_irsaliye") return ["kaynakDetay", {alt: tur, id}];
  return null;
}
function belgeAc(tur, id) {
  const h = belgeHedefi(tur, id);
  if (!h) throw new Error("Belge türü açılamadı.");
  return git(h[0], h[1]);
}
const pdfTuru = tur => tur === "satis_fatura" ? "satis" : tur === "alis_fatura" ? "alis" : tur;

function altiFiltre(tur) {
  return (f, yenile) => {
    const cari = el("div", {class: "satir"});
    const cizC = () => cari.replaceChildren(
      btn(f.cari_id ? "Cari: " + (f._cariAd || f.cari_id) : "Cari seç", () => altiCariSec(tur, c => {
        f.cari_id = c.id; f._cariAd = c.unvan; cizC(); return yenile();
      }, true)),
      f.cari_id ? btn("Cari filtresini kaldır", () => { delete f.cari_id; delete f._cariAd; cizC(); return yenile(); }) : "");
    cizC();
    let durumlar;
    if (tur === "siparis") durumlar = [["", "Tümü"], ["taslak", "Taslak"], ["bekleyen", "Bekleyen"], ["kismi", "Kısmi"], ["tamamlanan", "Tamamlanan"]];
    else if (faturaMi(tur)) durumlar = [["", "Tümü"], ["acik", "Açık"], ["kapali", "Kapalı"], ["onay_bekliyor", "Onay bekliyor"], ["iptal", "İptal"]];
    else if (tur === "alis_siparis") durumlar = [["", "Tümü"], ["TASLAK", "Taslak"], ["AÇIK", "Açık"], ["KISMİ FATURALANDI", "Kısmi faturalandı"], ["TAMAMLANDI", "Tamamlandı"], ["İPTAL", "İptal"]];
    else durumlar = [["", "Tümü"], ["AÇIK", "Açık"], ["IPTAL", "İptal"]];
    const durum = secim(durumlar, f.durum || "", () => { f.durum = durum.value; yenile(); }, {"aria-label": "Durum"});
    if (f.durum && ![...durum.options].some(o => o.value === f.durum)) {
      durum.append(el("option", {value: f.durum}, f.durum)); durum.value = f.durum;
    }
    const no = input(f.belge_no || "", {type: "search", placeholder: "Evrak no", "aria-label": "Evrak no"});
    let tm;
    no.addEventListener("input", () => {
      f.belge_no = no.value; clearTimeout(tm); tm = setTimeout(yenile, 300);
    });
    let kaynak = null;
    if (tur === "satis_fatura") {
      const k = input(f.kaynak || "", {type: "search", placeholder: "Kullanıcı, kaynak veya cihaz"});
      let tk;
      k.addEventListener("input", () => { f.kaynak = k.value; clearTimeout(tk); tk = setTimeout(yenile, 300); });
      kaynak = alan("Satışı giren / kaynak", k);
    }
    return el("div", {}, cari, el("div", {class: "izgara"}, alan("Evrak no", no), alan("Durum", durum)), kaynak);
  };
}

function altiListeDugmeleri(tur) {
  return el("div", {class: "satir"},
    islemYetkili(tur) ? btn(ALTI[tur].yeni, () => altiBaslat(tur), alisMi(tur) ? "koyu" : "ana") : null,
    btn("Taslaklar", () => git("taslaklar")));
}

EKRAN.makbuzlar = async (kok, v, aktif) => {
  const tur = v.alt || "tahsilat";
  kok.append(el("h1", {}, ALTI[tur].liste), altiListeDugmeleri(tur));
  await liste(kok, v, aktif, `makbuz/${tur}`, m => el("button", {
    type: "button", class: "kart", onclick: () => belgeAc(tur, m.id)
  }, el("div", {class: "arasi"}, el("div", {class: "buyu"},
    el("h3", {}, m.cari || m.belge_no), el("div", {class: "kucuk"}, m.makbuz_no || m.belge_no),
    el("div", {class: "kucuk soluk"}, tarihYaz(m.tarih) + (m.islem_saati ? " " + m.islem_saati : "")),
    el("div", {class: "kucuk"}, [m.yontem, m.hesap].filter(Boolean).join(" · "))),
    el("div", {}, el("div", {class: "orta"}, para(m.tutar)), el("span", {class: "etiket"}, m.durum || "")))),
  {placeholder: "Cari veya makbuz numarası", ekFiltre: altiFiltre(tur)});
};

EKRAN.alisSiparisDetay = async (kok, v, aktif) => {
  const s = await api(`alis-siparis/${v.id}`);
  if (!aktif()) return;
  kok.append(el("h1", {}, s.belge_no), kart(
    bilgi("Tür", "Alış Siparişi"), bilgi("Tedarikçi", s.cari), bilgi("Tarih", tarihYaz(s.tarih)),
    bilgi("Beklenen teslim", tarihYaz(s.termin_tarihi)), bilgi("Durum", s.durum),
    bilgi("Depo", s.depo), bilgi("Açıklama", s.aciklama)));
  kok.append(el("h2", {}, "Satırlar"), ...s.satirlar.map(r => kart(el("h3", {}, r.urun_adi),
    bilgi("Sipariş", `${miktar(r.miktar)} ${r.birim}`),
    bilgi("Teslim alınan", `${miktar(r.teslim_edilen)} ${r.birim}`),
    bilgi("Bekleyen", `${miktar(r.kalan)} ${r.birim}`),
    bilgi("Faturalanan", `${miktar(r.faturalanan)} ${r.birim}`),
    "birim_fiyat" in r ? bilgi(`${para(r.birim_fiyat)} · İskonto %${miktar(r.iskonto)}`, para(r.toplam)) : null)));
  if (s.toplamlar) kok.append(toplamlar(s.toplamlar, "TRY"));
  if ("tutar" in s) kok.append(pdfDugmeleri("alis_siparis", s.id) || "");
  if (islemYetkili("alis_fatura") && !["TASLAK", "İPTAL", "IPTAL"].includes(s.durum) &&
      s.satirlar.some(r => sabit(r.fatura_kalani) > 0n))
    kok.append(btn("Alış Faturası Oluştur", () => kaynaktanFatura("alis_siparis", s.id), "ana tam"));
  if (s.duzenlenebilir && islemYetkili("alis_siparis") && "tutar" in s)
    kok.append(btn("Siparişi düzenle", () => altiDuzenle("alis_siparis", s), "tam"));
  if (s.durum === "TASLAK" && islemAcik("alis_siparis"))
    kok.append(btn("Siparişi onayla", () => altiOnayla("alis_siparis", s), "koyu tam"));
};

EKRAN.kaynakDetay = async (kok, v, aktif) => {
  const k = await api(`kaynak/${v.alt}/${v.id}`);
  if (!aktif()) return;
  kok.append(el("h1", {}, k.belge_no), kart(bilgi("Cari", k.cari), bilgi("Tarih", tarihYaz(k.tarih)),
    bilgi("Durum", k.durum), bilgi("Depo", k.depo)),
    ...k.satirlar.map(r => kart(el("h3", {}, r.urun_adi), bilgi("Miktar", `${miktar(r.miktar)} ${r.birim}`),
      bilgi("Faturalanan", `${miktar(r.faturalanan)} ${r.birim}`),
      bilgi("Faturalanabilir kalan", `${miktar(r.kalan)} ${r.birim}`))));
  const hedef = v.alt.startsWith("alis") ? "alis_fatura" : "satis_fatura";
  if (islemYetkili(hedef) && k.satirlar.some(r => sabit(r.kalan) > 0n))
    kok.append(btn(hedef === "alis_fatura" ? "Alış Faturası Oluştur" : "Satış Faturası Oluştur",
      () => kaynaktanFatura(v.alt, k.id), "ana tam"));
};

function altiFaturaEkleri(kok, f, alt) {
  const tur = alt === "satis" ? "satis_fatura" : "alis_fatura";
  const k = kart(
    f.odenen != null ? bilgi(alt === "satis" ? "Tahsil edilen / kapanan" : "Ödenen / kapanan", para(f.odenen)) : null,
    f.acik_tutar != null ? bilgi("Açık tutar", para(f.acik_tutar)) : null,
    bilgi("İşlem saati", f.islem_saati),
    bilgi("Sunucu kayıt zamanı", f.kayit_zamani ? tarihYaz(f.kayit_zamani) : null),
    bilgi("E-Fatura / e-Arşiv", f.e_belge ? f.e_belge.aciklama : null));
  for (const x of f.kaynaklar || []) k.append(btn(`Kaynak: ${x.belge_no}`, () => belgeAc(x.tur, x.id), "tam"));
  if (alt === "satis" && f.tahsilat_makbuzlari) {
    const durum = {acik: "Açık", kismi: "Kısmi", kapali: "Kapalı", onay_bekliyor: "Onay bekliyor", iptal: "İptal"}[f.odeme_durumu];
    if (durum) k.prepend(bilgi("Ödeme durumu", durum));
    if (f.tahsilat_tercihi) k.append(bilgi("Oluşturma tercihi", TERCIHLER[f.tahsilat_tercihi]));
    kok.append(k, el("h2", {}, "Tahsilat Makbuzları"));
    for (const m of f.tahsilat_makbuzlari) {
      const ayri = sabit(m.tutar, 2) !== sabit(m.fatura_kapanan, 2);
      kok.append(el("button", {type: "button", class: "kart", onclick: () => belgeAc("tahsilat", m.makbuz_id)},
        el("div", {class: "arasi"}, el("h3", {}, m.makbuz_no), el("strong", {}, para(m.fatura_kapanan))),
        bilgi("Tarih / saat", tarihYaz(m.tarih) + " " + (m.islem_saati || "Saati bilinmiyor")),
        bilgi("Yöntem / hesap", [m.yontem, m.hesap].filter(Boolean).join(" · ")),
        ayri ? bilgi("Makbuz toplamı", para(m.tutar)) : null,
        ayri ? bilgi("Bu faturaya uygulanan", para(m.fatura_kapanan)) : null,
        sabit(m.avans_mahsubu || "0", 2) > 0n ? bilgi("Avans mahsubu", para(m.avans_mahsubu)) : null,
        ["IPTAL", "İPTAL"].includes(m.durum) ? bilgi("Durum", "İptal") : null,
        bilgi("Tahsilatı giren", m.kullanici)));
    }
    if (!f.tahsilat_makbuzlari.length && !f.gizli_makbuz_sayisi)
      kok.append(el("div", {class: "kucuk soluk"}, "Bu faturaya bağlı tahsilat makbuzu yok."));
    if (f.gizli_makbuz_sayisi) kok.append(el("div", {class: "kucuk soluk"},
      `${f.gizli_makbuz_sayisi} makbuz yetkiniz dışında olduğu için gösterilmiyor.`));
    if ((f.diger_kapamalar || []).length) kok.append(kart(el("h3", {}, "Diğer kapamalar"),
      ...f.diger_kapamalar.map(x => bilgi(x.belge_no, para(x.tutar)))));
  } else {
    for (const x of f.kapamalar || []) {
      if (x.id) k.append(btn(`${x.makbuz_no || x.belge_no} · ${para(x.tutar)}`, () => belgeAc(x.tur, x.id), "tam"));
      else k.append(bilgi(x.belge_no, para(x.tutar)));
    }
    kok.append(k);
  }
  if (f.kayit_kaynagi) kok.append(kayitKaynagiKarti(f.kayit_kaynagi));
  if (alt === "alis" && islemYetkili("odeme") && f.acik_kalemler && f.acik_kalemler.length)
    kok.append(btn("Ödeme Yap", async () => altiBaslat("odeme", await api(`cari/${f.cari_id}`), {fatura: f}), "koyu tam"));
  if (f.duzenlenebilir && islemYetkili(tur) && "tutar" in f)
    kok.append(btn("Faturayı düzenle", () => altiDuzenle(tur, f), "tam"));
  if (!f.onaylandi && !["İPTAL", "IPTAL"].includes(f.durum) && islemAcik(tur) &&
      yetki(alt === "satis" ? "satis_fatura_onay" : "alis_fatura_onay"))
    kok.append(btn("Faturayı onayla", () => altiOnayla(tur, f), "koyu tam"));
}
