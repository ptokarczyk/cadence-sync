// SPDX-License-Identifier: GPL-3.0-only
import Cocoa
import WebKit

final class LoginDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    private var window: NSWindow!
    private var web: WKWebView!
    private var status: NSTextField!
    private var timer: Timer?
    private var sending = false
    private var inspecting = false
    private var rejectedToken: String?
    private var redirects = 0
    private let loginURL = URL(string: "https://event.mywhoosh.com/auth/login")!
    private let args = CommandLine.arguments

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        let bar = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Zamknij logowanie", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        bar.addItem(appItem)
        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edycja")
        edit.addItem(withTitle: "Kopiuj", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Wklej", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Zaznacz wszystko", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        bar.addItem(editItem)
        NSApp.mainMenu = bar

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1100, height: 860),
                          styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
        window.title = "Cadence Sync — logowanie MyWhoosh"
        window.minSize = NSSize(width: 800, height: 650)
        let content = window.contentView!
        status = NSTextField(labelWithString: "Otwieram formularz logowania na event.mywhoosh.com…")
        status.frame = NSRect(x: 18, y: 812, width: 780, height: 30)
        status.autoresizingMask = [.width, .minYMargin]
        let retry = NSButton(title: "Pokaż formularz logowania", target: self, action: #selector(resetLogin))
        retry.bezelStyle = .rounded
        retry.frame = NSRect(x: 825, y: 807, width: 255, height: 38)
        retry.autoresizingMask = [.minXMargin, .minYMargin]
        let configuration = WKWebViewConfiguration()
        // A fresh temporary website session prevents old cookies from redirecting to events.
        configuration.websiteDataStore = .nonPersistent()
        web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1100, height: 796), configuration: configuration)
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        content.addSubview(web)
        content.addSubview(status)
        content.addSubview(retry)
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        web.load(URLRequest(url: loginURL))
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.capture() }
    }

    @objc private func resetLogin() {
        guard !sending else { return }
        rejectedToken = nil
        redirects = 0
        status.stringValue = "Otwieram nowy formularz logowania…"
        web.configuration.websiteDataStore.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast) { [weak self] in
            guard let self = self else { return }
            self.web.load(URLRequest(url: self.loginURL))
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView.url?.host == loginURL.host else { return }
        webView.evaluateJavaScript("({form: Boolean(document.querySelector('input[type=password]')), session: Boolean(localStorage.getItem('webToken') && localStorage.getItem('uuid'))})") { [weak self] result, _ in
            guard let self = self else { return }
            let page = result as? [String: Bool]
            if page?["form"] == true {
                self.status.stringValue = "Zaloguj się poniżej. Dane wpisujesz na oficjalnej stronie MyWhoosh."
            } else if page?["session"] == true {
                self.capture()
            } else if webView.url?.path != self.loginURL.path && self.redirects < 1 {
                self.redirects += 1
                self.web.load(URLRequest(url: self.loginURL))
            } else if !self.sending {
                self.status.stringValue = "Jeżeli nie widzisz pól e-mail i hasła, kliknij „Pokaż formularz logowania”."
            }
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        status.stringValue = "Nie udało się otworzyć strony MyWhoosh. Sprawdź internet i spróbuj ponownie."
    }

    private func capture() {
        guard !sending, !inspecting, web.url?.scheme == "https", web.url?.host == loginURL.host else { return }
        inspecting = true
        web.evaluateJavaScript("JSON.stringify({token:localStorage.getItem('webToken'),uuid:localStorage.getItem('uuid')})") { [weak self] result, _ in
            guard let self = self else { return }
            self.inspecting = false
            guard let text = result as? String, let data = text.data(using: .utf8),
                  let values = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let token = values["token"] as? String, token.count > 30, token != self.rejectedToken,
                  let uuid = values["uuid"] as? String, !uuid.isEmpty, self.args.count >= 3,
                  let endpoint = URL(string: self.args[1] + "/api/whoosh-session"),
                  endpoint.scheme == "http", endpoint.host == "127.0.0.1" else { return }
            self.sending = true
            self.status.stringValue = "Sprawdzam połączenie z kontem MyWhoosh…"
            var request = URLRequest(url: endpoint)
            request.httpMethod = "POST"
            request.httpBody = data
            request.timeoutInterval = 45
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.setValue(self.args[2], forHTTPHeaderField: "X-Cadence-Key")
            URLSession.shared.dataTask(with: request) { body, response, _ in
                let payload = body.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
                DispatchQueue.main.async {
                    if (response as? HTTPURLResponse)?.statusCode == 200 && payload?["ok"] as? Bool == true {
                        self.timer?.invalidate()
                        NSApp.terminate(nil)
                    } else {
                        self.sending = false
                        self.rejectedToken = token
                        self.status.stringValue = "Sesja nie została zaakceptowana. Kliknij „Pokaż formularz logowania” i zaloguj się ponownie."
                    }
                }
            }.resume()
        }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
let delegate = LoginDelegate()
NSApplication.shared.delegate = delegate
NSApplication.shared.run()
