import UIKit
import WebKit
import Capacitor

/// Aurora POS — iOS shell around the web counter at server.url
/// (https://aurorablings.com/pos by default, see capacitor.config.ts).
///
/// The iOS twin of android/.../MainActivity.java. Everything POS-specific lives
/// in the web app; this only adds what a counter device needs from iOS:
///
///  - The screen stays on while the app is in front.
///  - "Print receipt" works. A web page's window.print() does nothing inside an
///    iOS app, so print() is replaced in every frame (the receipt is printed from
///    a hidden iframe) and the page is handed to the iOS print sheet: AirPrint
///    printers, or "Save to Files" / share as PDF.
///  - Invoice PDFs and other /api or /media files open in Safari (print / share)
///    instead of replacing the counter. wa.me, upi:// and other sites already go
///    to their own apps through Capacitor's allowNavigation rules.
///  - window.AuroraPos.retry() lets the offline page reconnect.
///
/// The barcode camera needs no code here: Capacitor grants the page's camera
/// request and iOS asks once, using NSCameraUsageDescription from Info.plist.
class AuroraPOSViewController: CAPBridgeViewController {

    private static let printHandler = "auroraPrint"
    private static let posHandler = "auroraPos"

    private var printer: ReceiptPrinter?

    override func capacitorDidLoad() {
        super.capacitorDidLoad()

        bridge?.registerPluginInstance(AuroraPosNavigation())

        guard let contentController = webView?.configuration.userContentController else { return }
        let relay = MessageRelay(owner: self)
        contentController.add(relay, name: Self.printHandler)
        contentController.add(relay, name: Self.posHandler)
        contentController.addUserScript(WKUserScript(source: Self.pageScript,
                                                     injectionTime: .atDocumentStart,
                                                     forMainFrameOnly: false))

        NotificationCenter.default.addObserver(self,
                                               selector: #selector(keepScreenOn),
                                               name: UIApplication.willEnterForegroundNotification,
                                               object: nil)
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        keepScreenOn()
    }

    override func viewWillDisappear(_ animated: Bool) {
        super.viewWillDisappear(animated)
        UIApplication.shared.isIdleTimerDisabled = false
    }

    @objc private func keepScreenOn() {
        UIApplication.shared.isIdleTimerDisabled = true
    }

    fileprivate func handle(_ message: WKScriptMessage) {
        switch message.name {
        case Self.printHandler:
            guard let body = message.body as? [String: Any], let html = body["html"] as? String else { return }
            let title = (body["title"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "Aurora Blings"
            // The receipt iframe is about:blank; resolve its links against the site.
            var base = message.frameInfo.request.url
            if base?.scheme != "http" && base?.scheme != "https" { base = bridge?.config.serverURL }
            printHTML(html, title: title, baseURL: base)
        case Self.posHandler:
            if (message.body as? String) == "retry", let url = bridge?.config.appStartServerURL {
                webView?.load(URLRequest(url: url))
            }
        default:
            break
        }
    }

    private func printHTML(_ html: String, title: String, baseURL: URL?) {
        // One job at a time; a second tap while the sheet is up is ignored.
        guard printer == nil else { return }
        let job = ReceiptPrinter(html: html, title: title, baseURL: baseURL, presenter: self)
        printer = job
        job.start { [weak self] in self?.printer = nil }
    }

    /// Runs in every frame, including the receipt's about:blank iframe.
    private static var pageScript: String {
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? ""
        return """
        (function () {
          var handlers = window.webkit && window.webkit.messageHandlers;
          if (!handlers) return;
          function sendToPrinter(win) {
            try {
              var doc = win.document;
              handlers.\(printHandler).postMessage({
                html: '<!DOCTYPE html>' + doc.documentElement.outerHTML,
                title: doc.title || ''
              });
            } catch (e) {}
          }
          function patch(win) {
            try {
              if (!win || win.__auroraPrint) return;
              win.__auroraPrint = true;
              win.print = function () { sendToPrinter(win); };
            } catch (e) {}
          }
          patch(window);
          // Same-origin iframes made with document.write may not get this script,
          // so also patch them as the page reaches for their window.
          try {
            var desc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, 'contentWindow');
            if (desc && desc.get) {
              Object.defineProperty(HTMLIFrameElement.prototype, 'contentWindow', {
                configurable: true,
                enumerable: desc.enumerable,
                get: function () { var w = desc.get.call(this); patch(w); return w; }
              });
            }
          } catch (e) {}
          if (window === window.top) {
            window.AuroraPos = {
              retry: function () { handlers.\(posHandler).postMessage('retry'); },
              version: function () { return '\(version)'; }
            };
          }
        })();
        """
    }
}

/// Breaks the WKUserContentController → handler retain cycle.
private final class MessageRelay: NSObject, WKScriptMessageHandler {
    weak var owner: AuroraPOSViewController?
    init(owner: AuroraPOSViewController) { self.owner = owner }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        owner?.handle(message)
    }
}

/// Lays the page out in an offscreen web view (full CSS, unlike the markup
/// formatter) and hands it to the iOS print sheet.
private final class ReceiptPrinter: NSObject, WKNavigationDelegate {
    private let html: String
    private let title: String
    private let baseURL: URL?
    private weak var presenter: UIViewController?
    private var webView: WKWebView?
    private var done: (() -> Void)?

    init(html: String, title: String, baseURL: URL?, presenter: UIViewController) {
        self.html = html
        self.title = title
        self.baseURL = baseURL
        self.presenter = presenter
    }

    func start(done: @escaping () -> Void) {
        self.done = done
        // 80 mm receipt width at 96 dpi; the print sheet paginates to the paper.
        let view = WKWebView(frame: CGRect(x: 0, y: 0, width: 302, height: 800))
        view.navigationDelegate = self
        webView = view
        view.loadHTMLString(html, baseURL: baseURL)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let info = UIPrintInfo.printInfo()
        info.outputType = .general
        info.jobName = title

        let controller = UIPrintInteractionController.shared
        controller.printInfo = info
        controller.printFormatter = webView.viewPrintFormatter()
        _ = controller.present(animated: true) { [weak self] _, _, _ in self?.finish() }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        finish()
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        finish()
    }

    private func finish() {
        webView?.navigationDelegate = nil
        webView = nil
        let callback = done
        done = nil
        callback?()
    }
}

/// Files and API responses belong in Safari, not in the counter web view.
private final class AuroraPosNavigation: CAPPlugin, CAPBridgedPlugin {
    let identifier = "AuroraPosNavigation"
    let jsName = "AuroraPosNavigation"
    let pluginMethods: [CAPPluginMethod] = []

    override func shouldOverrideLoad(_ navigationAction: WKNavigationAction) -> NSNumber? {
        guard let url = navigationAction.request.url,
              let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else { return nil }
        let topLevel = navigationAction.targetFrame == nil || navigationAction.targetFrame?.isMainFrame == true
        guard topLevel else { return nil }

        let path = url.path.lowercased()
        guard path.hasPrefix("/api/") || path.hasPrefix("/media/") || path.hasSuffix(".pdf") else { return nil }

        DispatchQueue.main.async { UIApplication.shared.open(url) }
        return true
    }
}
