import AppKit
import Foundation
import WebKit

/// Native macOS desktop host for MAX.app (AppKit + WKWebView).
/// Owns both backend and loopback-only frontend static server child processes,
/// enforces single-instance locking, separates mutable user data into
/// ~/Library/Application Support/MAX, and restricts WebView navigation strictly
/// to loopback (127.0.0.1 / localhost). No JS-to-native command bridges exist.
enum LaunchState: String {
    case starting = "STARTING"
    case ready = "READY"
    case degraded = "DEGRADED"
    case failed = "FAILED"
    case shuttingDown = "SHUTTING_DOWN"
}

func appSupportRoot() -> URL {
    let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
    return base.appendingPathComponent("MAX", isDirectory: true)
}

func logsRoot() -> URL {
    let base = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask).first!
    return base.appendingPathComponent("Logs/MAX", isDirectory: true)
}

func ensureSecureDir(_ url: URL) throws {
    try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: url.path)
}

func acquireInstanceLock(lockURL: URL) -> Int32? {
    let fd = open(lockURL.path, O_CREAT | O_RDWR, 0o600)
    guard fd >= 0 else { return nil }
    if flock(fd, LOCK_EX | LOCK_NB) != 0 {
        close(fd)
        return nil
    }
    return fd
}

func isPortInUse(port: UInt16) -> Bool {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    guard fd >= 0 else { return false }
    defer { close(fd) }
    var addr = sockaddr_in()
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = port.bigEndian
    addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
    let rc = withUnsafePointer(to: &addr) { ptr in
        ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPtr in
            connect(fd, sockPtr, socklen_t(MemoryLayout<sockaddr_in>.size))
        }
    }
    return rc == 0
}

func waitForHTTP(url: URL, timeoutSeconds: TimeInterval) -> Bool {
    let deadline = Date().addingTimeInterval(timeoutSeconds)
    let sem = DispatchSemaphore(value: 0)
    while Date() < deadline {
        var ok = false
        let task = URLSession.shared.dataTask(with: url) { _, resp, _ in
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                ok = true
            }
            sem.signal()
        }
        task.resume()
        _ = sem.wait(timeout: .now() + 1.0)
        if ok { return true }
        Thread.sleep(forTimeInterval: 0.25)
    }
    return false
}

func appendLog(_ message: String, to logURL: URL) {
    let line = "[\(ISO8601DateFormatter().string(from: Date()))] \(message)\n"
    if let data = line.data(using: .utf8) {
        if let fh = try? FileHandle(forWritingTo: logURL) {
            fh.seekToEndOfFile()
            fh.write(data)
            try? fh.close()
        } else {
            try? data.write(to: logURL)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: logURL.path)
        }
    }
}

func findPython(resourcesURL: URL?, allowHostFallback: Bool) -> (path: String, bundled: Bool)? {
    if let bundled = resourcesURL?.appendingPathComponent("python/bin/python3").path,
       FileManager.default.isExecutableFile(atPath: bundled) {
        return (bundled, true)
    }
    guard allowHostFallback else { return nil }
    for candidate in ["/usr/local/bin/python3", "/opt/homebrew/bin/python3", "/Library/Frameworks/Python.framework/Versions/3.14/bin/python3", "/usr/bin/python3"] {
        if FileManager.default.isExecutableFile(atPath: candidate) {
            return (candidate, false)
        }
    }
    return nil
}

func statusHTML(title: String, message: String) -> String {
    let safeTitle = title.replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;")
    let safeMsg = message.replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;")
    return """
    <!DOCTYPE html>
    <html>
    <head><meta charset="utf-8"><style>
      body { margin:0; height:100vh; display:flex; align-items:center; justify-content:center;
             background:#0b0e11; color:#e8eaed; font-family:-apple-system,BlinkMacSystemFont,sans-serif; }
      .card { max-width:440px; padding:28px 32px; border-radius:16px; background:rgba(255,255,255,0.03);
              border:1px solid rgba(255,255,255,0.08); text-align:center; }
      h1 { margin:0 0 10px; font-size:16px; letter-spacing:0.18em; color:#d4af37; }
      p { margin:0; font-size:13px; line-height:1.5; color:rgba(232,234,237,0.7); }
    </style></head>
    <body><div class="card"><h1>\(safeTitle)</h1><p>\(safeMsg)</p></div></body>
    </html>
    """
}

final class MAXAppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var backendProc: Process?
    private var frontendProc: Process?
    private var lockFd: Int32 = -1
    private var shuttingDown = false

    private let support: URL
    private let logs: URL
    private let logFile: URL
    private let backendPort: UInt16
    private let frontendPort: UInt16
    private let backendDir: URL?
    private let frontendDir: URL?
    private let pythonBin: String?

    init(
        support: URL,
        logs: URL,
        backendPort: UInt16,
        frontendPort: UInt16,
        backendDir: URL?,
        frontendDir: URL?,
        pythonBin: String?
    ) {
        self.support = support
        self.logs = logs
        self.logFile = logs.appendingPathComponent("launcher.log")
        self.backendPort = backendPort
        self.frontendPort = frontendPort
        self.backendDir = backendDir
        self.frontendDir = frontendDir
        self.pythonBin = pythonBin
        super.init()
    }

    private func buildMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About MAX", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Quit MAX", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        NSApp.mainMenu = mainMenu
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()

        let config = WKWebViewConfiguration()
        config.defaultWebpagePreferences.allowsContentJavaScript = true
        // Zero WKScriptMessageHandler registrations: no JS -> native command execution.
        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")

        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1280, height: 800),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "MAX"
        window.minSize = NSSize(width: 780, height: 560)
        window.backgroundColor = NSColor(calibratedRed: 0.043, green: 0.055, blue: 0.067, alpha: 1.0)
        window.center()
        window.contentView = webView
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        webView.loadHTMLString(statusHTML(title: "MAX", message: "Starting local services..."), baseURL: nil)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            self?.startServices()
        }
    }

    private func showError(_ title: String, _ message: String) {
        DispatchQueue.main.async { [weak self] in
            self?.webView.loadHTMLString(statusHTML(title: title, message: message), baseURL: nil)
        }
    }

    private func startServices() {
        do {
            try ensureSecureDir(support)
            try ensureSecureDir(support.appendingPathComponent("data", isDirectory: true))
            try ensureSecureDir(support.appendingPathComponent("memory", isDirectory: true))
            try ensureSecureDir(support.appendingPathComponent("secure", isDirectory: true))
            try ensureSecureDir(logs)
        } catch {
            appendLog("state=\(LaunchState.failed.rawValue) reason=user_data_dir_init_failed", to: logFile)
            showError("STARTUP FAILED", "Could not initialize user data directories in Application Support.")
            return
        }

        appendLog("state=\(LaunchState.starting.rawValue) backend_port=\(backendPort) frontend_port=\(frontendPort)", to: logFile)

        guard let fd = acquireInstanceLock(lockURL: support.appendingPathComponent("max.lock")) else {
            appendLog("state=\(LaunchState.failed.rawValue) reason=already_running", to: logFile)
            showError("ALREADY RUNNING", "Another MAX instance is already active. Please switch to the existing window.")
            return
        }
        lockFd = fd

        guard let python = pythonBin,
              let bDir = backendDir,
              let fDir = frontendDir,
              FileManager.default.fileExists(atPath: bDir.appendingPathComponent("main.py").path),
              FileManager.default.fileExists(atPath: fDir.appendingPathComponent("index.html").path) else {
            appendLog("state=\(LaunchState.failed.rawValue) reason=missing_runtime", to: logFile)
            showError("RUNTIME UNAVAILABLE", "The bundled Python runtime or frontend assets are missing.")
            return
        }

        if isPortInUse(port: backendPort) {
            appendLog("state=\(LaunchState.failed.rawValue) reason=backend_port_in_use port=\(backendPort)", to: logFile)
            showError("PORT IN USE", "Port \(backendPort) is already occupied by another process. Close it before launching MAX.")
            return
        }

        if isPortInUse(port: frontendPort) {
            appendLog("state=\(LaunchState.failed.rawValue) reason=frontend_port_in_use port=\(frontendPort)", to: logFile)
            showError("PORT IN USE", "Local UI port \(frontendPort) is already occupied by another process.")
            return
        }

        var cleanEnv = ProcessInfo.processInfo.environment
        cleanEnv.removeValue(forKey: "PYTHONPATH")
        cleanEnv["PYTHONNOUSERSITE"] = "1"
        cleanEnv["MAX_USER_DATA_DIR"] = support.path
        cleanEnv["MAX_LOGS_DIR"] = logs.path
        cleanEnv["MAX_HOST"] = "127.0.0.1"
        cleanEnv["PORT"] = String(backendPort)

        let bProc = Process()
        bProc.executableURL = URL(fileURLWithPath: python)
        bProc.arguments = ["-B", bDir.appendingPathComponent("main.py").path]
        bProc.currentDirectoryURL = bDir
        bProc.environment = cleanEnv

        let fProc = Process()
        fProc.executableURL = URL(fileURLWithPath: python)
        fProc.arguments = ["-B", "-m", "http.server", String(frontendPort), "--bind", "127.0.0.1", "--directory", fDir.path]
        fProc.currentDirectoryURL = fDir
        fProc.environment = cleanEnv

        do {
            try bProc.run()
            backendProc = bProc
            try fProc.run()
            frontendProc = fProc
        } catch {
            appendLog("state=\(LaunchState.failed.rawValue) reason=spawn_failed", to: logFile)
            stopOwnedProcesses()
            showError("STARTUP FAILED", "Failed to start local MAX services.")
            return
        }

        let backendReady = waitForHTTP(url: URL(string: "http://127.0.0.1:\(backendPort)/status")!, timeoutSeconds: 25.0)
        let frontendReady = waitForHTTP(url: URL(string: "http://127.0.0.1:\(frontendPort)/")!, timeoutSeconds: 10.0)

        if backendReady && frontendReady {
            appendLog("state=\(LaunchState.ready.rawValue) backend_pid=\(bProc.processIdentifier) frontend_pid=\(fProc.processIdentifier)", to: logFile)
            let uiURL = URL(string: "http://127.0.0.1:\(frontendPort)/")!
            DispatchQueue.main.async { [weak self] in
                self?.webView.load(URLRequest(url: uiURL))
            }
        } else {
            appendLog("state=\(LaunchState.failed.rawValue) backend_ready=\(backendReady) frontend_ready=\(frontendReady)", to: logFile)
            stopOwnedProcesses()
            showError("STARTUP FAILED", "Local MAX services did not respond in time. Check ~/Library/Logs/MAX/launcher.log.")
        }
    }

    private func terminateProcess(_ proc: Process?) {
        guard let p = proc, p.isRunning else { return }
        p.terminate()
        let deadline = Date().addingTimeInterval(3.0)
        while p.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.1)
        }
        if p.isRunning {
            kill(p.processIdentifier, SIGKILL)
        }
    }

    private func stopOwnedProcesses() {
        if shuttingDown { return }
        shuttingDown = true
        appendLog("state=\(LaunchState.shuttingDown.rawValue)", to: logFile)
        terminateProcess(frontendProc)
        terminateProcess(backendProc)
        frontendProc = nil
        backendProc = nil
        if lockFd >= 0 {
            close(lockFd)
            lockFd = -1
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopOwnedProcesses()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            window?.makeKeyAndOrderFront(nil)
        }
        return true
    }

    // Restrict in-window navigation strictly to loopback; open external links in system browser.
    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.cancel)
            return
        }
        let scheme = (url.scheme ?? "").lowercased()
        if scheme == "about" || scheme == "data" || scheme == "" {
            decisionHandler(.allow)
            return
        }
        let host = (url.host ?? "").lowercased()
        if (scheme == "http" || scheme == "https") && (host == "127.0.0.1" || host == "localhost") {
            decisionHandler(.allow)
            return
        }
        if scheme == "http" || scheme == "https" {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel)
    }
}

let args = CommandLine.arguments
let support = appSupportRoot()
let logs = logsRoot()
let backendPort: UInt16 = UInt16(ProcessInfo.processInfo.environment["PORT"] ?? "8000") ?? 8000
let frontendPort: UInt16 = UInt16(ProcessInfo.processInfo.environment["MAX_UI_PORT"] ?? "5173") ?? 5173
let isReleaseMode = args.contains("--mode=release") || (ProcessInfo.processInfo.environment["MAX_LAUNCH_MODE"]?.lowercased() == "release")
let bundleResources = Bundle.main.resourceURL
let backendDir = bundleResources?.appendingPathComponent("backend", isDirectory: true)
let frontendDir = bundleResources?.appendingPathComponent("frontend", isDirectory: true)
let pythonInfo = findPython(resourcesURL: bundleResources, allowHostFallback: !isReleaseMode)
let pythonBin = pythonInfo?.path

if args.contains("--check-env") {
    let hasBackend = backendDir.map { FileManager.default.fileExists(atPath: $0.appendingPathComponent("main.py").path) } ?? false
    let hasFrontend = frontendDir.map { FileManager.default.fileExists(atPath: $0.appendingPathComponent("index.html").path) } ?? false
    let ok = (pythonBin != nil) && hasBackend && hasFrontend
    let state: String = ok ? LaunchState.ready.rawValue : (isReleaseMode ? LaunchState.failed.rawValue : LaunchState.degraded.rawValue)
    let info: [String: Any] = [
        "ok": ok,
        "mode": isReleaseMode ? "release" : "dev",
        "state": state,
        "window_host": "wkwebview",
        "app_support_dir": support.path,
        "logs_dir": logs.path,
        "python_found": pythonBin != nil,
        "python_bundled": pythonInfo?.bundled ?? false,
        "python_path": pythonBin ?? "",
        "backend_bundled": hasBackend,
        "frontend_bundled": hasFrontend,
        "port": Int(backendPort),
        "frontend_port": Int(frontendPort),
        "port_in_use": isPortInUse(port: backendPort),
    ]
    if let data = try? JSONSerialization.data(withJSONObject: info, options: []),
       let json = String(data: data, encoding: .utf8) {
        print(json)
    }
    exit(ok || !isReleaseMode ? 0 : 3)
}

let app = NSApplication.shared
let delegate = MAXAppDelegate(
    support: support,
    logs: logs,
    backendPort: backendPort,
    frontendPort: frontendPort,
    backendDir: backendDir,
    frontendDir: frontendDir,
    pythonBin: pythonBin
)
app.setActivationPolicy(.regular)
app.delegate = delegate
app.run()
