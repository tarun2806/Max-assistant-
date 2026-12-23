import ApplicationServices
import CoreGraphics
import Foundation

/// Minimal native macOS host helper for MAX.
/// Checks TCC permission status honestly and communicates over a 0o600 AF_UNIX IPC socket.
struct PermissionStatus: Codable {
    let accessibility: Bool
    let screenRecording: Bool
}

func checkPermissions() -> PermissionStatus {
    let ax = AXIsProcessTrusted()
    let sr = CGPreflightScreenCaptureAccess()
    return PermissionStatus(accessibility: ax, screenRecording: sr)
}

func sendUnixIPC(socketPath: String, jsonPayload: String) -> String? {
    let fd = socket(AF_UNIX, SOCK_STREAM, 0)
    guard fd >= 0 else { return nil }
    defer { close(fd) }

    var addr = sockaddr_un()
    addr.sun_family = sa_family_t(AF_UNIX)
    let pathBytes = Array(socketPath.utf8)
    guard pathBytes.count < MemoryLayout.size(ofValue: addr.sun_path) else {
        return nil
    }
    withUnsafeMutablePointer(to: &addr.sun_path) { ptr in
        ptr.withMemoryRebound(to: CChar.self, capacity: pathBytes.count + 1) { dst in
            for i in 0..<pathBytes.count {
                dst[i] = CChar(bitPattern: pathBytes[i])
            }
            dst[pathBytes.count] = 0
        }
    }

    let addrLen = socklen_t(MemoryLayout<sockaddr_un>.size)
    let connected = withUnsafePointer(to: &addr) { ptr in
        ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPtr in
            connect(fd, sockPtr, addrLen)
        }
    }
    guard connected == 0 else { return nil }

    let data = Array(jsonPayload.utf8)
    _ = data.withUnsafeBytes { rawBuf in
        send(fd, rawBuf.baseAddress, data.count, 0)
    }

    var buffer = [UInt8](repeating: 0, count: 4096)
    let n = recv(fd, &buffer, buffer.count, 0)
    guard n > 0 else { return nil }
    return String(bytes: buffer.prefix(n), encoding: .utf8)
}

let args = CommandLine.arguments
if args.contains("--check-permissions") {
    let status = checkPermissions()
    let encoder = JSONEncoder()
    if let encoded = try? encoder.encode(status), let str = String(data: encoded, encoding: .utf8) {
        print(str)
        exit(0)
    }
    exit(1)
} else if let idx = args.firstIndex(of: "--issue-session"), idx + 1 < args.count {
    let socketPath = args[idx + 1]
    if let resp = sendUnixIPC(socketPath: socketPath, jsonPayload: "{\"op\":\"issue\"}") {
        print(resp)
        exit(0)
    }
    fputs("{\"ok\":false,\"error\":\"ipc_unreachable\"}\n", stderr)
    exit(2)
} else {
    print("{\"ok\":true,\"host\":\"MaxHost\",\"commands\":[\"--check-permissions\",\"--issue-session <socket_path>\"]}")
}
