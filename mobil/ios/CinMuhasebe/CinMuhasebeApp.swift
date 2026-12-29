import SwiftUI
import WebKit

@main
struct CinMuhasebeApp: App {
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            ZStack {
                KokGorunum()
                if phase != .active {
                    Color(red: 11/255, green: 31/255, blue: 58/255)
                        .ignoresSafeArea()
                    Text("Cin Muhasebe").foregroundColor(.yellow).font(.title)
                }
            }
        }
    }
}

struct KokGorunum: View {
    @AppStorage("sunucuAdresi") private var adres = ""
    @State private var giris = ""
    @State private var hata = ""
    @State private var acilis = ""

    private func gecerli(_ s: String) -> URL? {
        guard let u = URL(string: s), u.scheme?.lowercased() == "https",
              u.host != nil, u.user == nil, u.password == nil else { return nil }
        return u
    }

    var body: some View {
        Group {
            if let u = gecerli(acilis.isEmpty ? adres : acilis) {
                WebGorunum(url: u).ignoresSafeArea(.container, edges: .bottom)
            } else {
                VStack(spacing: 16) {
                    Text("Cin Muhasebe").font(.largeTitle).bold()
                    Text("Yöneticinizin verdiği güvenli kurulum bağlantısını girin.")
                    TextField("https://", text: $giris)
                        .textInputAutocapitalization(.never)
                        .keyboardType(.URL)
                        .autocorrectionDisabled()
                        .textFieldStyle(.roundedBorder)
                    if !hata.isEmpty { Text(hata).foregroundColor(.red) }
                    Button("Bağlan") { kaydet(giris) }
                        .buttonStyle(.borderedProminent)
                }.padding()
            }
        }
        .onAppear {
            if adres.isEmpty,
               let s = Bundle.main.object(forInfoDictionaryKey: "CinSunucuAdresi") as? String,
               gecerli(s) != nil {
                kaydet(s)
            }
        }
        .onOpenURL { url in
            guard url.scheme == "cinmuhasebe",
                  let c = URLComponents(url: url, resolvingAgainstBaseURL: false),
                  let s = c.queryItems?.first(where: { $0.name == "adres" })?.value,
                  let yeni = gecerli(s) else { return }
            if let eski = gecerli(adres), eski.host != yeni.host || eski.port != yeni.port {
                // Farklı sunucuya bağlantı dışarıdan sessizce değiştirilmez.
                return
            }
            kaydet(s)
        }
    }

    private func kaydet(_ s: String) {
        guard let u = gecerli(s.trimmingCharacters(in: .whitespacesAndNewlines)),
              let host = u.host else {
            hata = "Geçerli bir HTTPS bağlantısı girin."
            return
        }
        var c = URLComponents()
        c.scheme = "https"
        c.host = host
        c.port = u.port
        c.path = "/"
        adres = c.url?.absoluteString ?? ""
        acilis = u.absoluteString
    }
}

struct WebGorunum: UIViewRepresentable {
    let url: URL

    func makeCoordinator() -> Koordinator { Koordinator(kok: url) }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        cfg.allowsInlineMediaPlayback = true
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.userContentController.add(context.coordinator, name: "cinPDF")
        let js = """
        window.CinAndroid = { pdf: function(veri, ad) {
          window.webkit.messageHandlers.cinPDF.postMessage({veri: veri, ad: ad});
        }};
        """
        cfg.userContentController.addUserScript(
            WKUserScript(source: js, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        let w = WKWebView(frame: .zero, configuration: cfg)
        w.navigationDelegate = context.coordinator
        w.uiDelegate = context.coordinator
        w.allowsBackForwardNavigationGestures = true
        w.load(URLRequest(url: url))
        return w
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    final class Koordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
        let kok: URL
        init(kok: URL) { self.kok = kok }

        func ayni(_ u: URL?) -> Bool {
            guard let u = u else { return false }
            return u.scheme == "https" && u.host == kok.host && (u.port ?? 443) == (kok.port ?? 443)
        }

        func ust() -> UIViewController? {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            var v = scenes.flatMap { $0.windows }.first(where: { $0.isKeyWindow })?.rootViewController
            while let p = v?.presentedViewController { v = p }
            return v
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            let u = action.request.url
            if ayni(u) || u?.scheme == "blob" || u?.scheme == "about" {
                decisionHandler(.allow)
                return
            }
            if let u = u, ["https", "tel", "mailto"].contains(u.scheme ?? "") {
                UIApplication.shared.open(u)
            }
            decisionHandler(.cancel)
        }

        func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                     initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                     decisionHandler: @escaping (WKPermissionDecision) -> Void) {
            if type == .camera && origin.protocol == "https" && origin.host == kok.host
                && (origin.port == 0 ? 443 : origin.port) == (kok.port ?? 443) {
                decisionHandler(.grant)
            } else {
                decisionHandler(.deny)
            }
        }

        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
            let a = UIAlertController(title: "Cin Muhasebe", message: message, preferredStyle: .alert)
            a.addAction(UIAlertAction(title: "Vazgeç", style: .cancel) { _ in completionHandler(false) })
            a.addAction(UIAlertAction(title: "Tamam", style: .default) { _ in completionHandler(true) })
            guard let v = ust() else { completionHandler(false); return }
            v.present(a, animated: true)
        }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.frameInfo.isMainFrame,
                  message.frameInfo.securityOrigin.host == kok.host,
                  message.frameInfo.securityOrigin.protocol == "https",
                  let d = message.body as? [String: String],
                  let s = d["veri"], let data = Data(base64Encoded: s),
                  data.starts(with: Data("%PDF".utf8)) else { return }
            let ad = (d["ad"] ?? "belge.pdf") as NSString
            let temiz = ad.lastPathComponent.replacingOccurrences(of: "/", with: "_")
            let klasor = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            do {
                try FileManager.default.createDirectory(at: klasor, withIntermediateDirectories: true)
                let f = klasor.appendingPathComponent(temiz.hasSuffix(".pdf") ? temiz : "belge.pdf")
                try data.write(to: f, options: [.atomic, .completeFileProtection])
                let p = UIActivityViewController(activityItems: [f], applicationActivities: nil)
                p.completionWithItemsHandler = { _, _, _, _ in
                    try? FileManager.default.removeItem(at: klasor)
                }
                if let pop = p.popoverPresentationController, let v = ust() {
                    pop.sourceView = v.view
                    pop.sourceRect = CGRect(x: v.view.bounds.midX, y: v.view.bounds.midY, width: 1, height: 1)
                }
                ust()?.present(p, animated: true)
            } catch {}
        }
    }
}
