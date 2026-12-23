import base64
import hmac
import logging
import secrets
import select
import socket
import socketserver
import threading
import time
import urllib.parse
from typing import Optional

from skills.scraper_skill import UnsafeURLError, resolve_and_pin_public_ip

logger = logging.getLogger("BROWSER_PROXY")

MAX_HEADER_BYTES = 16 * 1024
DEFAULT_PROXY_TIMEOUT_S = 10.0


class _ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class PinnedBrowserProxy:
    """
    Loopback-only, proxy-auth-gated HTTP & HTTPS CONNECT forwarding proxy.

    Security properties:
      - Binds strictly to 127.0.0.1 on an ephemeral port.
      - Requires `Proxy-Authorization: Basic <ephemeral token>` (rejects unauthorized
        local processes with 407 Proxy Authentication Required).
      - Resolves DNS once per connection / redirect via `resolve_and_pin_public_ip()`,
        rejects loopback, private, link-local, metadata, multicast, reserved, unspecified,
        and IPv4-mapped IPv6 targets with 403 Forbidden.
      - Connects directly to the validated pinned IP (preventing DNS rebinding).
      - For HTTPS CONNECT, tunnels raw TLS directly to the pinned socket so the browser
        performs full end-to-end certificate and hostname verification.
    """

    def __init__(self, auth_token: Optional[str] = None, timeout_s: float = DEFAULT_PROXY_TIMEOUT_S, credential_ttl_s: float = 3600.0):
        self.auth_token = auth_token or secrets.token_urlsafe(24)
        self.timeout_s = timeout_s
        self._credential_expires_at = time.time() + max(0.05, float(credential_ttl_s))
        self._revoked = False
        self._cred_lock = threading.Lock()
        self._server: Optional[_ThreadedTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.host = "127.0.0.1"
        self.port = 0

    def revoke_credentials(self) -> None:
        """Immediately revokes this proxy session's ephemeral credentials."""
        with self._cred_lock:
            self._revoked = True

    def _expected_auth_header(self) -> str:
        raw = f"max:{self.auth_token}".encode("utf-8")
        return "Basic " + base64.b64encode(raw).decode("ascii")

    def _is_authorized(self, header_value: Optional[str]) -> bool:
        if not header_value:
            return False
        with self._cred_lock:
            if self._revoked or time.time() > self._credential_expires_at:
                return False
        return hmac.compare_digest(header_value.strip(), self._expected_auth_header())

    def _make_handler(self):
        proxy = self

        class _ProxyHandler(socketserver.BaseRequestHandler):
            def _send_error(self, code: int, reason: str, extra: str = "") -> None:
                msg = f"HTTP/1.1 {code} {reason}\r\nConnection: close\r\n{extra}\r\n".encode("ascii")
                try:
                    self.request.sendall(msg)
                except OSError:
                    pass

            def _relay(self, client_sock: socket.socket, upstream_sock: socket.socket) -> None:
                sockets = [client_sock, upstream_sock]
                while True:
                    try:
                        readable, _, _ = select.select(sockets, [], [], proxy.timeout_s)
                    except OSError:
                        break
                    if not readable:
                        break
                    for sock in readable:
                        try:
                            data = sock.recv(16384)
                        except OSError:
                            return
                        if not data:
                            return
                        other = upstream_sock if sock is client_sock else client_sock
                        try:
                            other.sendall(data)
                        except OSError:
                            return

            def handle(self) -> None:
                self.request.settimeout(proxy.timeout_s)
                buf = b""
                while b"\r\n\r\n" not in buf and len(buf) < MAX_HEADER_BYTES:
                    try:
                        chunk = self.request.recv(4096)
                    except OSError:
                        return
                    if not chunk:
                        return
                    buf += chunk

                header_end = buf.find(b"\r\n\r\n")
                if header_end == -1:
                    self._send_error(400, "Bad Request")
                    return

                head_bytes = buf[:header_end]
                body_rest = buf[header_end + 4 :]
                lines = head_bytes.decode("latin-1").split("\r\n")
                if not lines:
                    self._send_error(400, "Bad Request")
                    return

                parts = lines[0].split(" ")
                if len(parts) < 3:
                    self._send_error(400, "Bad Request")
                    return
                method, target, version = parts[0].upper(), parts[1], parts[2]

                headers = {}
                for line in lines[1:]:
                    if ":" in line:
                        k, v = line.split(":", 1)
                        headers[k.strip().lower()] = v.strip()

                if not proxy._is_authorized(headers.get("proxy-authorization")):
                    self._send_error(
                        407,
                        "Proxy Authentication Required",
                        extra='Proxy-Authenticate: Basic realm="MAX"\r\n',
                    )
                    return

                if method == "CONNECT":
                    connect_url = f"https://{target}"
                    try:
                        _, pinned_ip, port, _ = resolve_and_pin_public_ip(connect_url)
                    except UnsafeURLError:
                        self._send_error(403, "Forbidden")
                        return
                    upstream = None
                    try:
                        upstream = socket.create_connection((pinned_ip, port), timeout=proxy.timeout_s)
                        self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                        self._relay(self.request, upstream)
                    except OSError:
                        self._send_error(502, "Bad Gateway")
                    finally:
                        if upstream is not None:
                            try:
                                upstream.close()
                            except OSError:
                                pass
                    return

                # Plain HTTP forwarding with pinned IP
                try:
                    safe_url, pinned_ip, port, hostname = resolve_and_pin_public_ip(target)
                except UnsafeURLError:
                    self._send_error(403, "Forbidden")
                    return

                parsed = urllib.parse.urlparse(safe_url)
                rel_path = parsed.path or "/"
                if parsed.query:
                    rel_path = f"{rel_path}?{parsed.query}"

                out_lines = [f"{method} {rel_path} {version}"]
                for line in lines[1:]:
                    if line.lower().startswith("proxy-"):
                        continue
                    out_lines.append(line)
                out_lines.append("Connection: close")
                raw_req = ("\r\n".join(out_lines) + "\r\n\r\n").encode("latin-1") + body_rest

                upstream = None
                try:
                    upstream = socket.create_connection((pinned_ip, port), timeout=proxy.timeout_s)
                    upstream.settimeout(proxy.timeout_s)
                    upstream.sendall(raw_req)
                    while True:
                        data = upstream.recv(16384)
                        if not data:
                            break
                        self.request.sendall(data)
                except OSError:
                    self._send_error(502, "Bad Gateway")
                finally:
                    if upstream is not None:
                        try:
                            upstream.close()
                        except OSError:
                            pass

        return _ProxyHandler

    def start(self) -> tuple[str, int]:
        if self._server is not None:
            return self.host, self.port
        self._server = _ThreadedTCPServer((self.host, 0), self._make_handler())
        self.host, self.port = self._server.server_address[:2]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        logger.info("PinnedBrowserProxy listening on %s:%d", self.host, self.port)
        return self.host, self.port

    def proxy_url(self) -> str:
        return f"http://max:{self.auth_token}@{self.host}:{self.port}"

    def stop(self) -> None:
        self.revoke_credentials()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
