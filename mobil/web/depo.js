"use strict";
const Depo = (() => {
  let dbp;
  const enc = new TextEncoder(), dec = new TextDecoder();
  function db() {
    if (!dbp) dbp = new Promise((ok, no) => {
      const r = indexedDB.open("cin-muhasebe-mobil", 1);
      r.onupgradeneeded = () => r.result.createObjectStore("veri");
      r.onsuccess = () => ok(r.result);
      r.onerror = () => no(r.error);
      r.onblocked = () => no(new Error("Yerel depolama başka bir pencere tarafından engellendi."));
    });
    return dbp;
  }
  async function islem(mod, fn) {
    const d = await db();
    return new Promise((ok, no) => {
      const t = d.transaction("veri", mod);
      const s = t.objectStore("veri");
      let sonuc;
      const r = fn(s);
      if (r) r.onsuccess = () => { sonuc = r.result; };
      t.oncomplete = () => ok(sonuc);
      t.onerror = () => no(t.error || new Error("Yerel kayıt başarısız."));
      t.onabort = () => no(t.error || new Error("Yerel kayıt başarısız."));
    });
  }
  const al = k => islem("readonly", s => s.get(k));
  const yaz = (k, v) => islem("readwrite", s => s.put(v, k));
  const sil = k => islem("readwrite", s => s.delete(k));
  const anahtarlar = () => islem("readonly", s => s.getAllKeys());

  async function sifrele(key, v) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const veri = await crypto.subtle.encrypt({name: "AES-GCM", iv}, key, enc.encode(JSON.stringify(v)));
    return {iv, veri};
  }
  async function coz(key, v) {
    const b = await crypto.subtle.decrypt({name: "AES-GCM", iv: v.iv}, key, v.veri);
    return JSON.parse(dec.decode(b));
  }
  let cihazKeyP;
  function cihazKey() {
    if (!cihazKeyP) cihazKeyP = (async () => {
      let k = await al("cihaz-anahtari");
      if (!k) {
        const yeni = await crypto.subtle.generateKey({name: "AES-GCM", length: 256}, false, ["encrypt", "decrypt", "wrapKey", "unwrapKey"]);
        const d = await db();
        k = await new Promise((ok, no) => {
          const t = d.transaction("veri", "readwrite"), s = t.objectStore("veri");
          let sonuc;
          const r = s.get("cihaz-anahtari");
          r.onsuccess = () => {
            sonuc = r.result || yeni;
            if (!r.result) s.put(yeni, "cihaz-anahtari");
          };
          t.oncomplete = () => ok(sonuc);
          t.onerror = () => no(t.error);
        });
      }
      return k;
    })();
    return cihazKeyP;
  }
  async function gizliAl(k) {
    const v = await al(k);
    return v ? coz(await cihazKey(), v) : null;
  }
  async function gizliYaz(k, v) {
    await yaz(k, await sifrele(await cihazKey(), v));
  }

  async function parolaKey(parola, tuz) {
    const temel = await crypto.subtle.importKey("raw", enc.encode(parola), "PBKDF2", false, ["deriveKey"]);
    return crypto.subtle.deriveKey({name: "PBKDF2", salt: tuz, iterations: 150000, hash: "SHA-256"},
      temel, {name: "AES-GCM", length: 256}, false, ["wrapKey", "unwrapKey"]);
  }

  // Kullanıcı verisi parola ile sarılan ayrı anahtarla korunur.
  async function kullaniciAc(id, parola) {
    const kayit = await al("kasa:" + id);
    if (kayit) {
      const pk = await parolaKey(parola, kayit.tuz);
      try {
        const key = await crypto.subtle.unwrapKey("raw", kayit.sarili, pk, {name: "AES-GCM", iv: kayit.iv},
          {name: "AES-GCM", length: 256}, true, ["encrypt", "decrypt"]);
        await yaz("aktif:" + id, await sabit(key));
        return await sabit(key);
      } catch (e) {
        // Parola değiştiyse açık oturumdaki anahtar yeni parolayla yeniden sarılabilir.
        const aktif = await al("aktif:" + id);
        if (aktif) {
          const ham = await al("gecis:" + id);
          if (ham) {
            const key = await crypto.subtle.unwrapKey("raw", ham.veri, await cihazKey(),
              {name: "AES-GCM", iv: ham.iv}, {name: "AES-GCM", length: 256}, true, ["encrypt", "decrypt"]);
            await sar(id, key, parola);
            return await sabit(key);
          }
        }
        throw new Error("Bu cihazdaki yerel verinin kilidi açılamadı. Önceki parolanızla kaydedilmiş taslaklar korunuyor.");
      }
    }
    const key = await crypto.subtle.generateKey({name: "AES-GCM", length: 256}, true, ["encrypt", "decrypt"]);
    await sar(id, key, parola);
    const k = await sabit(key);
    await yaz("aktif:" + id, k);
    return k;
  }
  async function sabit(key) {
    const ham = await crypto.subtle.exportKey("raw", key);
    return crypto.subtle.importKey("raw", ham, {name: "AES-GCM"}, false, ["encrypt", "decrypt"]);
  }
  async function sar(id, key, parola) {
    const tuz = crypto.getRandomValues(new Uint8Array(16));
    const pk = await parolaKey(parola, tuz);
    const parolaIv = crypto.getRandomValues(new Uint8Array(12));
    const sarili = await crypto.subtle.wrapKey("raw", key, pk, {name: "AES-GCM", iv: parolaIv});
    await yaz("kasa:" + id, {tuz, sarili, iv: parolaIv});
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const veri = await crypto.subtle.wrapKey("raw", key, await cihazKey(), {name: "AES-GCM", iv});
    await yaz("gecis:" + id, {iv, veri});
  }
  async function kilitle(id) {
    if (!id) return;
    await sil("aktif:" + id);
    await sil("gecis:" + id);
    for (const k of await anahtarlar()) {
      if (String(k).startsWith("onbellek:" + id + "|")) await sil(k);
    }
  }
  return {al, yaz, sil, anahtarlar, sifrele, coz, gizliAl, gizliYaz, kullaniciAc, kilitle};
})();
