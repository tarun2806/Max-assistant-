import Foundation

/// Lightweight native macOS application launcher for MAX.app.
/// Owns backend child process lifecycle, enforces single-instance locking,
/// separates mutable user data into ~/Library/Application Support/MAX,
/// and distinguishes STARTING / READY / DEGRADED / FAILED / SHUTTING_DOWN.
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

func waitForBackend(port: UInt16, timeoutSeconds: TimeInterval) -> Bool {
    let deadline = Date().addingTimeInterval(timeoutSeconds)
    let url = URL(string: "http://127.0.0.1:\(port)/status")!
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

func findPython(resourcesURL: URL?) -> (path: String, bundled: Bool)? {
    if let bundled = resourcesURL?.appendingPathComponent("python/bin/python3").path,
       FileManager.default.isExecutableFile(atPath: bundled) {
        return (bundled, true)
    }
    for candidate in ["/usr/local/bin/python3", "/opt/homebrew/bin/python3", "/Library/Frameworks/Python.framework/Versions/3.14/bin/python3", "/usr/bin/python3"] {
        if FileManager.default.isExecutableFile(atPath: candidate) {
            return (candidate, false)
        }
    }
    return nil
}

let args = CommandLine.arguments
let support = appSupportRoot()
let logs = logsRoot()
let port: UInt16 = UInt16(ProcessInfo.processInfo.environment["PORT"] ?? "8000") ?? 8000
let bundleResources = Bundle.main.resourceURL
let backendDir = bundleResources?.appendingPathComponent("backend", isDirectory: true)
let frontendDir = bundleResources?.appendingPathComponent("frontend", isDirectory: true)
let pythonInfo = findPython(resourcesURL: bundleResources)
let pythonBin = pythonInfo?.path

if args.contains("--check-env") {
    let hasBackend = backendDir.map { FileManager.default.fileExists(atPath: $0.appendingPathComponent("main.py").path) } ?? false
    let hasFrontend = frontendDir.map { FileManager.default.fileExists(atPath: $0.appendingPathComponent("index.html").path) } ?? false
    let info: [String: Any] = [
        "ok": (pythonBin != nil) && hasBackend && hasFrontend,
        "state": ((pythonBin != nil) && hasBackend && hasFrontend) ? LaunchState.ready.rawValue : LaunchState.degraded.rawValue,
        "app_support_dir": support.path,
        "logs_dir": logs.path,
        "python_found": pythonBin != nil,
        "python_bundled": pythonInfo?.bundled ?? false,
        "backend_bundled": hasBackend,
        "frontend_bundled": hasFrontend,
        "port": Int(port),
        "port_in_use": isPortInUse(port: port),
    ]
    if let data = try? JSONSerialization.data(withJSONObject: info, options: []),
       let json = String(data: data, encoding: .utf8) {
        print(json)
    }
    exit(0)
}

do {
    try ensureSecureDir(support)
    try ensureSecureDir(support.appendingPathComponent("data", isDirectory: true))
    try ensureSecureDir(support.appendingPathComponent("memory", isDirectory: true))
    try ensureSecureDir(support.appendingPathComponent("secure", isDirectory: true))
    try ensureSecureDir(logs)
} catch {
    fputs("{\"state\":\"FAILED\",\"error\":\"user_data_dir_init_failed\"}\n", stderr)
    exit(1)
}

let logFile = logs.appendingPathComponent("launcher.log")
appendLog("state=\(LaunchState.starting.rawValue) port=\(port)", to: logFile)

guard let lockFd = acquireInstanceLock(lockURL: support.appendingPathComponent("max.lock")) else {
    appendLog("state=\(LaunchState.failed.rawValue) reason=already_running", to: logFile)
    fputs("{\"state\":\"FAILED\",\"error\":\"already_running\"}\n", stderr)
    exit(2)
}
defer { close(lockFd) }

guard let python = pythonBin, let bDir = backendDir,
      FileManager.default.fileExists(atPath: bDir.appendingPathComponent("main.py").path) else {
    appendLog("state=\(LaunchState.failed.rawValue) reason=missing_runtime", to: logFile)
    fputs("{\"state\":\"FAILED\",\"error\":\"missing_runtime\"}\n", stderr)
    exit(3)
}

if isPortInUse(port: port) {
    appendLog("state=\(LaunchState.failed.rawValue) reason=port_in_use port=\(port)", to: logFile)
    fputs("{\"state\":\"FAILED\",\"error\":\"port_in_use\"}\n", stderr)
    exit(4)
}

let backendProc = Process()
backendProc.executableURL = URL(fileURLWithPath: python)
backendProc.arguments = ["-B", bDir.appendingPathComponent("main.py").path]
backendProc.currentDirectoryURL = bDir
var env = ProcessInfo.processInfo.environment
env["MAX_USER_DATA_DIR"] = support.path
env["MAX_LOGS_DIR"] = logs.path
env["MAX_HOST"] = "127.0.0.1"
env["PORT"] = String(port)
backendProc.environment = env

var shuttingDown = false
func cleanupBackend(_ proc: Process) {
    if shuttingDown { return }
    shuttingDown = true
    appendLog("state=\(LaunchState.shuttingDown.rawValue)", to: logFile)
    if proc.isRunning {
        proc.terminate()
        let waitDeadline = Date().addingTimeInterval(3.0)
        while proc.isRunning && Date() < waitDeadline {
            Thread.sleep(forTimeInterval: 0.1)
        }
        if proc.isRunning {
            kill(proc.processIdentifier, SIGKILL)
        }
    }
}

signal(SIGTERM) { _ in exit(0) }
signal(SIGINT) { _ in exit(0) }

do {
    try backendProc.run()
} catch {
    appendLog("state=\(LaunchState.failed.rawValue) reason=spawn_failed", to: logFile)
    exit(5)
}
defer { cleanupBackend(backendProc) }

let ready = waitForBackend(port: port, timeoutSeconds: 20.0)
if ready {
    appendLog("state=\(LaunchState.ready.rawValue) pid=\(backendProc.processIdentifier)", to: logFile)
} else {
    appendLog("state=\(LaunchState.degraded.rawValue) reason=readiness_timeout", to: logFile)
}

backendProc.waitUntilExit()
appendLog("backend_exited code=\(backendProc.terminationStatus)", to: logFile)
