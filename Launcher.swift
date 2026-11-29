// SPDX-License-Identifier: GPL-3.0-only
import Cocoa
import Foundation

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var window: NSWindow!
    private var serverProcess: Process?
    private var timer: Timer?
    private var attempts = 0
    private let port = ProcessInfo.processInfo.environment["CADENCE_PORT"] ?? "18764"

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 430, height: 210),
                          styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        window.title = "Cadence Sync"
        window.isReleasedWhenClosed = false
        let title = NSTextField(labelWithString: "Twoje treningi, bez Terminala.")
        title.font = .boldSystemFont(ofSize: 22)
        title.frame = NSRect(x: 25, y: 145, width: 390, height: 35)
        let subtitle = NSTextField(wrappingLabelWithString: "Panel otwiera się w przeglądarce. Wybierz jazdy i kliknij Synchronizuj.")
        subtitle.frame = NSRect(x: 25, y: 85, width: 380, height: 50)
        let button = NSButton(title: "Otwórz panel", target: self, action: #selector(openPanel))
        button.bezelStyle = .rounded
        button.frame = NSRect(x: 25, y: 25, width: 160, height: 40)
        [title, subtitle, button].forEach { window.contentView!.addSubview($0) }
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        openPanel()
    }

    @objc private func openPanel() {
        guard timer == nil else { return }
        let url = URL(string: "http://127.0.0.1:\(port)")!
        let process = Process()
        process.executableURL = Bundle.main.resourceURL!.appendingPathComponent("backend/cadence-server/cadence-server")
        process.environment = ProcessInfo.processInfo.environment.merging(["PYTHONDONTWRITEBYTECODE": "1"]) { _, new in new }
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            serverProcess = process
        } catch {
            showError("Nie znaleziono serwera w pakiecie aplikacji. Pobierz lub zbuduj pełny pakiet CadenceSync.app.")
            return
        }
        attempts = 0
        timer = Timer.scheduledTimer(withTimeInterval: 0.3, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            self.attempts += 1
            var request = URLRequest(url: url.appendingPathComponent("health"))
            request.timeoutInterval = 1
            URLSession.shared.dataTask(with: request) { data, _, _ in
                let json = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
                DispatchQueue.main.async {
                    guard self.timer != nil else { return }
                    if json?["app"] as? String == "cadence-sync" {
                        self.timer?.invalidate(); self.timer = nil
                        NSWorkspace.shared.open(url)
                    } else if self.attempts > 50 {
                        self.timer?.invalidate(); self.timer = nil
                        self.showError("Nie udało się uruchomić panelu. Port \(self.port) może być zajęty.")
                    }
                }
            }.resume()
        }
    }

    private func showError(_ message: String) {
        let alert = NSAlert()
        alert.messageText = "Cadence Sync"
        alert.informativeText = message
        alert.runModal()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        openPanel()
        return true
    }
}
let delegate = AppDelegate()
NSApplication.shared.delegate = delegate
NSApplication.shared.run()
