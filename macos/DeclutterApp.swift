import AppKit
import Foundation
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var statusItem: NSStatusItem?
    private var window: NSWindow?
    private var webView: WKWebView?
    private var serverProcess: Process?
    private var serverPort: Int?
    private var serverToken: String?
    private var statusSummaryItem: NSMenuItem?

    private let fallbackProjectRoot = (FileManager.default.homeDirectoryForCurrentUser.path as NSString).appendingPathComponent("projects/declutter")

    private func resolveAppPythonRoot() -> String {
        if let resURL = Bundle.main.resourceURL {
            let bundled = resURL.appendingPathComponent("app")
            let initFile = bundled.appendingPathComponent("declutter/__init__.py")
            if FileManager.default.fileExists(atPath: initFile.path) {
                return bundled.path
            }
        }
        if let envRoot = ProcessInfo.processInfo.environment["DECLUTTER_PROJECT_ROOT"], !envRoot.isEmpty {
            return envRoot
        }
        return fallbackProjectRoot
    }

    private func findPython() -> String {
        var candidates: [String] = []
        if let resURL = Bundle.main.resourceURL {
            candidates.append(resURL.appendingPathComponent("python/bin/python3").path)
        }
        let homeBin = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".local/bin/python3").path
        candidates.append(contentsOf: [
            homeBin,
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
            "/usr/bin/python3",
        ])
        for cand in candidates {
            if FileManager.default.isExecutableFile(atPath: cand) {
                return cand
            }
        }
        return "/usr/bin/python3"
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        setupMainMenu()
        setupStatusBar()
        setupWindow()
        startBackendServer()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showDashboard()
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopBackendServer()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        // Hide to Menu Bar instead of quitting
        sender.orderOut(nil)
        return false
    }

    private func setupMainMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Open Dashboard", action: #selector(showDashboard), keyEquivalent: "o")
        appMenu.addItem(withTitle: "Reload Scan", action: #selector(reloadDashboard), keyEquivalent: "r")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Hide Declutter Pro", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit Declutter Pro", action: #selector(quitApp), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        // Standard Edit menu so Cmd+C / Cmd+V / Cmd+A work inside WKWebView inputs
        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        NSApp.mainMenu = mainMenu
    }

    private func setupStatusBar() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = item.button {
            if let img = NSImage(systemSymbolName: "tray.and.arrow.down.fill", accessibilityDescription: "Declutter") {
                img.isTemplate = true
                button.image = img
            } else {
                button.title = "DC"
            }
            button.toolTip = "Declutter Pro — Calm macOS File Organizer"
        }

        let menu = NSMenu()
        let summary = NSMenuItem(title: "Declutter Pro: Starting...", action: nil, keyEquivalent: "")
        summary.isEnabled = false
        menu.addItem(summary)
        self.statusSummaryItem = summary

        menu.addItem(NSMenuItem.separator())
        menu.addItem(withTitle: "Open Dashboard", action: #selector(showDashboard), keyEquivalent: "")
        menu.addItem(withTitle: "Rescan Folders", action: #selector(triggerQuickScan), keyEquivalent: "")
        menu.addItem(withTitle: "Run Safe Auto-Tidy...", action: #selector(triggerSafeAutoTidy), keyEquivalent: "")
        menu.addItem(withTitle: "Undo Last Run", action: #selector(triggerUndoLast), keyEquivalent: "")
        menu.addItem(NSMenuItem.separator())
        menu.addItem(withTitle: "Reveal Config Folder", action: #selector(revealConfig), keyEquivalent: "")
        menu.addItem(withTitle: "Quit Declutter Pro", action: #selector(quitApp), keyEquivalent: "q")

        item.menu = menu
        self.statusItem = item
    }

    private func setupWindow() {
        let rect = NSRect(x: 0, y: 0, width: 1240, height: 820)
        let win = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        win.title = "Declutter Pro"
        win.minSize = NSSize(width: 920, height: 600)
        win.center()
        win.setFrameAutosaveName("DeclutterMainWindow")
        win.delegate = self

        let config = WKWebViewConfiguration()
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")
        let wv = WKWebView(frame: rect, configuration: config)
        wv.autoresizingMask = [.width, .height]
        wv.loadHTMLString(
            """
            <html><body style="margin:0;height:100vh;display:grid;place-items:center;
            background:#111113;color:#f4f4f6;font-family:-apple-system,sans-serif;">
            <div style="text-align:center;">
              <h2 style="margin:0 0 8px;">Starting Declutter Pro…</h2>
              <p style="margin:0;color:#9898a2;font-size:13px;">Preparing read-only scan of Downloads &amp; Desktop</p>
            </div></body></html>
            """,
            baseURL: nil
        )
        win.contentView = wv
        win.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        self.window = win
        self.webView = wv
    }

    private func startBackendServer() {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: findPython())
        proc.arguments = ["-m", "declutter", "ui", "--no-open", "--ready-banner"]
        var env = ProcessInfo.processInfo.environment
        env["PYTHONPATH"] = resolveAppPythonRoot()
        env["DECLUTTER_BUNDLE_MACOS"] = Bundle.main.bundleURL.appendingPathComponent("Contents/MacOS").path
        env["PYTHONUNBUFFERED"] = "1"
        proc.environment = env

        let pipe = Pipe()
        proc.standardOutput = pipe
        let errPipe = Pipe()
        proc.standardError = errPipe

        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let line = String(data: data, encoding: .utf8) else { return }
            for raw in line.components(separatedBy: .newlines) {
                if raw.hasPrefix("DECLUTTER_READY ") {
                    let parts = raw.components(separatedBy: " ")
                    var portVal: Int?
                    var tokenVal: String?
                    for part in parts {
                        if part.hasPrefix("port=") {
                            portVal = Int(part.dropFirst(5))
                        } else if part.hasPrefix("token=") {
                            tokenVal = String(part.dropFirst(6))
                        }
                    }
                    if let p = portVal, let t = tokenVal {
                        DispatchQueue.main.async {
                            self?.onServerReady(port: p, token: t)
                        }
                    }
                }
            }
        }

        do {
            try proc.run()
            self.serverProcess = proc
        } catch {
            DispatchQueue.main.async {
                self.statusSummaryItem?.title = "Engine failed to start"
                let alert = NSAlert()
                alert.messageText = "Declutter Engine Failed to Start"
                alert.informativeText = error.localizedDescription
                alert.runModal()
            }
        }
    }

    private func onServerReady(port: Int, token: String) {
        self.serverPort = port
        self.serverToken = token
        if let url = URL(string: "http://127.0.0.1:\(port)/?token=\(token)") {
            self.webView?.load(URLRequest(url: url))
        }
        refreshMenuSummary()
    }

    private func stopBackendServer() {
        guard let proc = serverProcess else { return }
        if proc.isRunning {
            proc.terminate()
            proc.waitUntilExit()
        }
        serverProcess = nil
    }

    private func apiRequest(
        path: String,
        method: String = "GET",
        body: [String: Any]? = nil,
        completion: @escaping ([String: Any]?) -> Void
    ) {
        guard let port = serverPort, let token = serverToken,
              let url = URL(string: "http://127.0.0.1:\(port)\(path)") else {
            completion(nil)
            return
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue(token, forHTTPHeaderField: "X-Declutter-Token")
        if let b = body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try? JSONSerialization.data(withJSONObject: b)
        }
        URLSession.shared.dataTask(with: req) { data, _, _ in
            guard let d = data,
                  let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else {
                DispatchQueue.main.async { completion(nil) }
                return
            }
            DispatchQueue.main.async { completion(obj) }
        }.resume()
    }

    private func formatBytes(_ bytes: Int64) -> String {
        let formatter = ByteCountFormatter()
        formatter.countStyle = .file
        return formatter.string(fromByteCount: bytes)
    }

    private func refreshMenuSummary() {
        apiRequest(path: "/api/scan") { [weak self] data in
            guard let self = self,
                  let summary = data?["summary"] as? [String: Any],
                  let total = summary["total_items"] as? Int,
                  let reclaimable = summary["reclaimable_bytes"] as? Int64 ?? (summary["reclaimable_bytes"] as? Int).map({ Int64($0) }) else {
                return
            }
            self.statusSummaryItem?.title = "\(total) items · \(self.formatBytes(reclaimable)) reclaimable"
        }
    }

    @objc private func showDashboard() {
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func reloadDashboard() {
        webView?.reload()
        refreshMenuSummary()
    }

    @objc private func triggerQuickScan() {
        refreshMenuSummary()
        webView?.reload()
    }

    @objc private func triggerSafeAutoTidy() {
        let alert = NSAlert()
        alert.messageText = "Run Safe Auto-Tidy?"
        alert.informativeText = "Applies only rules marked Auto-Apply. Protected files are never auto-trashed, and all deletions go to macOS Trash with 1-click Undo."
        alert.addButton(withTitle: "Run Safe Auto-Tidy")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }

        apiRequest(path: "/api/apply", method: "POST", body: ["safe_only": true, "dry_run": false]) { [weak self] res in
            guard let self = self else { return }
            let moved = res?["moved"] as? Int ?? 0
            let trashed = res?["trashed"] as? Int ?? 0
            self.statusSummaryItem?.title = "Last run: \(moved) sorted · \(trashed) trashed"
            self.webView?.reload()
        }
    }

    @objc private func triggerUndoLast() {
        apiRequest(path: "/api/undo", method: "POST", body: [:]) { [weak self] res in
            let ok = res?["ok"] as? Bool ?? false
            let alert = NSAlert()
            if ok {
                let restored = res?["restored"] as? Int ?? 0
                alert.messageText = "Undo Complete"
                alert.informativeText = "Restored \(restored) items to their original locations."
            } else {
                alert.messageText = "Nothing to Undo"
                alert.informativeText = (res?["error"] as? String) ?? "No undoable runs available."
            }
            alert.runModal()
            self?.webView?.reload()
            self?.refreshMenuSummary()
        }
    }

    @objc private func revealConfig() {
        let dir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Declutter")
        NSWorkspace.shared.open(dir)
    }

    @objc private func quitApp() {
        stopBackendServer()
        NSApp.terminate(nil)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
