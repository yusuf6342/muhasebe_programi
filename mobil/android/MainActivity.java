package com.cinmuhasebe.mobil;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.util.Base64;
import android.view.Gravity;
import android.view.WindowManager;
import android.webkit.*;
import android.widget.*;
import java.io.*;
import java.util.UUID;

public class MainActivity extends Activity {
    private WebView web;
    private SharedPreferences prefs;
    private PermissionRequest kameraIstegi;
    private static final int KAMERA = 10;

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE);
        getWindow().setStatusBarColor(Color.rgb(11, 31, 58));
        prefs = getSharedPreferences("kurulum", MODE_PRIVATE);
        temizle();
        String kayitli = prefs.getString("adres", "");
        String varsayilan = "";
        try (InputStream in = getAssets().open("adres.txt")) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[1024]; int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            varsayilan = out.toString("UTF-8").trim();
        } catch (IOException ignored) {}
        if (kayitli.isEmpty() && !varsayilan.isEmpty()) {
            prefs.edit().putString("adres", varsayilan).apply();
            kayitli = varsayilan;
        }
        if (kayitli.isEmpty()) kurulum(); else ac(kayitli);
        baglantiIsle(getIntent());
    }

    @Override protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        setIntent(i);
        baglantiIsle(i);
    }

    private boolean gecerli(String s) {
        try {
            Uri u = Uri.parse(s);
            return "https".equalsIgnoreCase(u.getScheme()) && u.getHost() != null && u.getUserInfo() == null;
        } catch (Exception e) { return false; }
    }

    private boolean ayni(Uri a, Uri b) {
        return a != null && b != null && "https".equalsIgnoreCase(a.getScheme())
            && a.getHost() != null && a.getHost().equalsIgnoreCase(b.getHost())
            && port(a) == port(b);
    }
    private int port(Uri u) { return u.getPort() == -1 ? 443 : u.getPort(); }

    private void baglantiIsle(Intent i) {
        if (i == null || i.getData() == null) return;
        Uri u = i.getData();
        if (!"cinmuhasebe".equals(u.getScheme())) return;
        String adres = u.getQueryParameter("adres");
        if (adres != null && gecerli(adres)) degistir(adres);
    }

    private void degistir(String adres) {
        String eski = prefs.getString("adres", "");
        if (!eski.isEmpty() && !ayni(Uri.parse(eski), Uri.parse(adres))) {
            new AlertDialog.Builder(this)
                .setTitle("Sunucu bağlantısını değiştir")
                .setMessage("Yeni adres: " + Uri.parse(adres).getHost()
                    + "\nYalnız yöneticinizin verdiği bağlantıyı onaylayın. Önceki sunucudaki bekleyen işlemler yeni sunucuya aktarılmaz.")
                .setNegativeButton("Vazgeç", null)
                .setPositiveButton("Onayla", (d, w) -> kaydet(adres)).show();
        } else kaydet(adres);
    }

    private void kaydet(String adres) {
        Uri u = Uri.parse(adres);
        String kok = "https://" + u.getEncodedAuthority() + "/";
        prefs.edit().putString("adres", kok).apply();
        ac(adres);
    }

    private void kurulum() {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(40, 80, 40, 40);
        l.setGravity(Gravity.CENTER_VERTICAL);
        l.setBackgroundColor(Color.rgb(247, 244, 236));
        TextView baslik = new TextView(this);
        baslik.setText("Cin Muhasebe");
        baslik.setTextSize(28);
        baslik.setTextColor(Color.rgb(11, 31, 58));
        TextView aciklama = new TextView(this);
        aciklama.setText("Yöneticinizin verdiği güvenli kurulum bağlantısını girin.");
        aciklama.setPadding(0, 24, 0, 24);
        EditText e = new EditText(this);
        e.setHint("https://");
        e.setSingleLine(true);
        e.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        Button b = new Button(this);
        b.setText("Bağlan");
        b.setOnClickListener(v -> {
            String s = e.getText().toString().trim();
            if (!gecerli(s)) { e.setError("Geçerli bir HTTPS bağlantısı girin."); return; }
            degistir(s);
        });
        l.addView(baslik); l.addView(aciklama); l.addView(e); l.addView(b);
        setContentView(l);
    }

    private void ac(String adres) {
        if (web != null) { web.destroy(); web = null; }
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setMediaPlaybackRequiresUserGesture(true);
        web.addJavascriptInterface(new Kopru(), "CinAndroid");
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                Uri kok = Uri.parse(prefs.getString("adres", ""));
                if (ayni(u, kok)) return false;
                String sc = u.getScheme();
                if ("https".equals(sc) || "tel".equals(sc) || "mailto".equals(sc)) {
                    try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) {}
                }
                return true;
            }
            @Override public void onReceivedSslError(WebView v, SslErrorHandler h, android.net.http.SslError e) {
                h.cancel();
                Toast.makeText(MainActivity.this, "Sunucu sertifikası doğrulanamadı.", Toast.LENGTH_LONG).show();
            }
            @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) {
                    Toast.makeText(MainActivity.this,
                        "Bağlantı kesintisi: ana makineye ulaşılamıyor. İnternet ve Tailscale bağlantısını kontrol edin.",
                        Toast.LENGTH_LONG).show();
                }
            }
            @Override public void onReceivedHttpError(WebView v, WebResourceRequest r,
                                                      android.webkit.WebResourceResponse y) {
                if (r.isForMainFrame() && y.getStatusCode() >= 500) {
                    Toast.makeText(MainActivity.this, "Sunucu hatası (HTTP " + y.getStatusCode() + ").",
                        Toast.LENGTH_LONG).show();
                }
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onPermissionRequest(PermissionRequest r) {
                runOnUiThread(() -> {
                    Uri kok = Uri.parse(prefs.getString("adres", ""));
                    boolean kamera = false;
                    for (String x : r.getResources())
                        if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(x)) kamera = true;
                    if (!kamera || !ayni(r.getOrigin(), kok)) { r.deny(); return; }
                    if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                        r.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
                    } else {
                        if (kameraIstegi != null) kameraIstegi.deny();
                        kameraIstegi = r;
                        requestPermissions(new String[]{Manifest.permission.CAMERA}, KAMERA);
                    }
                });
            }
        });
        setContentView(web);
        web.loadUrl(adres);
    }

    @Override public void onRequestPermissionsResult(int kod, String[] izinler, int[] sonuc) {
        super.onRequestPermissionsResult(kod, izinler, sonuc);
        if (kod == KAMERA && kameraIstegi != null) {
            if (sonuc.length > 0 && sonuc[0] == PackageManager.PERMISSION_GRANTED)
                kameraIstegi.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
            else kameraIstegi.deny();
            kameraIstegi = null;
        }
    }

    private void temizle() {
        File d = new File(getCacheDir(), "paylasim");
        File[] fs = d.listFiles();
        if (fs != null) for (File f : fs) {
            if (System.currentTimeMillis() - f.lastModified() > 10 * 60 * 1000) f.delete();
        }
    }

    public class Kopru {
        @JavascriptInterface public void pdf(String veri, String ad) {
            try {
                if (veri == null || veri.length() > 30 * 1024 * 1024) throw new IOException("Boyut");
                byte[] bytes = Base64.decode(veri, Base64.DEFAULT);
                if (bytes.length < 4 || bytes[0] != '%' || bytes[1] != 'P' || bytes[2] != 'D' || bytes[3] != 'F')
                    throw new IOException("PDF");
                File d = new File(getCacheDir(), "paylasim");
                d.mkdirs();
                String temiz = (ad == null ? "belge.pdf" : ad).replaceAll("[^A-Za-z0-9._-]", "_");
                if (!temiz.toLowerCase().endsWith(".pdf")) temiz += ".pdf";
                String token = UUID.randomUUID().toString();
                File alt = new File(d, token);
                alt.mkdirs();
                File f = new File(alt, temiz);
                try (FileOutputStream out = new FileOutputStream(f)) { out.write(bytes); }
                Uri uri = Uri.parse("content://com.cinmuhasebe.mobil.dosyalar/" + token + "/" + temiz);
                runOnUiThread(() -> {
                    Intent i = new Intent(Intent.ACTION_SEND);
                    i.setType("application/pdf");
                    i.putExtra(Intent.EXTRA_STREAM, uri);
                    i.setClipData(android.content.ClipData.newRawUri("PDF", uri));
                    i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                    startActivity(Intent.createChooser(i, "PDF paylaş"));
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(MainActivity.this, "PDF paylaşılamadı.", Toast.LENGTH_LONG).show());
            }
        }
    }

    @Override public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override protected void onDestroy() {
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
