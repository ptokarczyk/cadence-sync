// SPDX-License-Identifier: GPL-3.0-only
import Cocoa
import WebKit
import Darwin

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    private var window: NSWindow!
    private var web: WKWebView!
    private var serverProcess: Process?
    private var timer: Timer?
    private var attempts = 0
    private var checking = false
    private var address: URL!

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        let menu = NSMenu()
        let item = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Pokaż Cadence Sync", action: #selector(showWindow), keyEquivalent: "0").target = self
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Zakończ Cadence Sync", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        item.submenu = appMenu
        menu.addItem(item)
        NSApp.mainMenu = menu
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 820),
                          styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
        window.title = "Cadence Sync"
        window.minSize = NSSize(width: 780, height: 600)
        window.isReleasedWhenClosed = false
        web = WKWebView(frame: window.contentView!.bounds)
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        window.contentView!.addSubview(web)
        web.loadHTMLString("<html><body style='background:#101715;color:#d6fa72;font:22px -apple-system;padding:60px'><h1>Cadence Sync</h1><p>Uruchamianie aplikacji…</p></body></html>", baseURL: nil)
        showWindow()
        startServer()
    }

    private func freePort() throws -> UInt16 {
        let descriptor = socket(AF_INET, SOCK_STREAM, 0)
        guard descriptor >= 0 else { throw NSError(domain: "CadenceSync", code: 1) }
        defer { close(descriptor) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        let result = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(descriptor, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        guard result == 0 else { throw NSError(domain: "CadenceSync", code: 2) }
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        let named = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(descriptor, $0, &length) }
        }
        guard named == 0 else { throw NSError(domain: "CadenceSync", code: 3) }
        return UInt16(bigEndian: addr.sin_port)
    }

    private func startServer() {
        do {
            let port = try freePort()
            address = URL(string: "http://127.0.0.1:\(port)")!
            let process = Process()
            process.executableURL = Bundle.main.resourceURL!.appendingPathComponent("backend/cadence-server/cadence-server")
            process.environment = ProcessInfo.processInfo.environment.merging([
                "PYTHONDONTWRITEBYTECODE": "1", "CADENCE_PORT": String(port)
            ]) { _, new in new }
            if let localData = Bundle.main.infoDictionary?["CadenceDataDirectory"] as? String {
                process.environment?["CADENCE_DATA"] = localData
            }
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            try process.run()
            serverProcess = process
            timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in self?.checkServer() }
        } catch { showError("Nie udało się uruchomić lokalnego serwera. Sprawdź, czy pakiet aplikacji jest kompletny.") }
    }

    private func checkServer() {
        guard !checking else { return }
        attempts += 1
        checking = true
        var request = URLRequest(url: address.appendingPathComponent("health"))
        request.timeoutInterval = 1
        URLSession.shared.dataTask(with: request) { [weak self] data, _, _ in
            guard let self = self else { return }
            let json = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async {
                self.checking = false
                guard self.timer != nil else { return }
                if json?["app"] as? String == "cadence-sync" && json?["version"] as? String == "0.3.1" {
                    self.timer?.invalidate(); self.timer = nil
                    self.web.load(URLRequest(url: self.address))
                } else if self.attempts > 60 || self.serverProcess?.isRunning == false {
                    self.timer?.invalidate(); self.timer = nil
                    self.showError("Nie udało się otworzyć aplikacji. Zamknij ją i uruchom ponownie.")
                }
            }
        }.resume()
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if url.scheme == "about" || (url.scheme == "http" && url.host == "127.0.0.1" && url.port == address?.port) {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
            if url.scheme == "https" { NSWorkspace.shared.open(url) }
        }
    }

    private func showError(_ message: String) {
        let alert = NSAlert(); alert.messageText = "Cadence Sync"; alert.informativeText = message
        alert.runModal()
    }
    @objc private func showWindow() { window.center(); window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true) }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool { showWindow(); return true }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) { timer?.invalidate(); if serverProcess?.isRunning == true { serverProcess?.terminate() } }
}
let delegate = AppDelegate()
NSApplication.shared.delegate = delegate
NSApplication.shared.run()
