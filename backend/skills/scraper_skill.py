import ipaddress
import logging
import socket
import urllib.parse
from typing import Any, Dict, Optional

import requests
from bs4 import BeautifulSoup

from core.agent_bus import AgentBus
from core.capabilities import capability_manager

logger = logging.getLogger("SCRAPER_SKILL")

MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MB
FORBIDDEN_HOSTNAMES = {
    "localhost",
    "metadata.google.internal",
    "metadata",
}


class UnsafeURLError(ValueError):
    """Raised when a URL fails SSRF validation."""


def _is_public_ip(ip_str: str) -> bool:
    """Returns True only for globally routable public IPv4/IPv6 addresses."""
    addr = ipaddress.ip_address(ip_str)
    # Unwrap IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def validate_public_url(url: str) -> str:
    """
    Validates that url uses http/https and resolves exclusively to public IPs.
    Raises UnsafeURLError for localhost, private, loopback, link-local, metadata,
    reserved, or non-http(s) destinations.
    """
    if not url or not isinstance(url, str):
        raise UnsafeURLError("URL must be a non-empty string.")

    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError(f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are allowed.")
    if not parsed.hostname:
        raise UnsafeURLError("URL is missing a valid hostname.")

    hostname = parsed.hostname.strip().lower().rstrip(".")
    if hostname in FORBIDDEN_HOSTNAMES or hostname.endswith(".localhost"):
        raise UnsafeURLError(f"Hostname '{hostname}' is forbidden by SSRF policy.")

    # Reject literal non-public IPs directly before DNS lookup
    try:
        ipaddress.ip_address(hostname)
        if not _is_public_ip(hostname):
            raise UnsafeURLError(f"IP address '{hostname}' is not publicly routable.")
        return url.strip()
    except ValueError as exc:
        if isinstance(exc, UnsafeURLError):
            raise
        # Not an IP literal; proceed to DNS resolution

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    if not infos:
        raise UnsafeURLError(f"No DNS records found for '{hostname}'.")

    for _, _, _, _, sockaddr in infos:
        resolved_ip = sockaddr[0]
        if not _is_public_ip(resolved_ip):
            raise UnsafeURLError(
                f"Hostname '{hostname}' resolved to forbidden non-public address."
            )

    return url.strip()


def validate_redirect_chain(initial_url: str, redirect_urls: list[str] | None = None) -> str:
    """
    Validates an initial URL and every redirect hop against SSRF policy.
    Raises UnsafeURLError if any hop violates scheme, hostname, DNS, or public-IP rules.
    """
    hops = [initial_url] + list(redirect_urls or [])
    if len(hops) - 1 > MAX_REDIRECTS:
        raise UnsafeURLError(f"Too many redirects (max {MAX_REDIRECTS}).")
    last_safe = ""
    for hop in hops:
        last_safe = validate_public_url(hop)
    return last_safe


def resolve_and_pin_public_ip(url: str) -> tuple[str, str, int, str]:
    """
    Validates URL scheme/hostname/DNS and returns (normalized_url, pinned_ip, port, hostname).
    Raises UnsafeURLError if hostname resolves to any non-public IPv4/IPv6 (including
    IPv4-mapped IPv6, loopback, private, link-local, multicast, reserved, unspecified).
    """
    if not url or not isinstance(url, str):
        raise UnsafeURLError("URL must be a non-empty string.")

    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError(f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are allowed.")
    if not parsed.hostname:
        raise UnsafeURLError("URL is missing a valid hostname.")

    hostname = parsed.hostname.strip().lower().rstrip(".")
    if hostname in FORBIDDEN_HOSTNAMES or hostname.endswith(".localhost"):
        raise UnsafeURLError(f"Hostname '{hostname}' is forbidden by SSRF policy.")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    # Reject literal non-public IPs directly before DNS lookup
    try:
        ipaddress.ip_address(hostname)
        if not _is_public_ip(hostname):
            raise UnsafeURLError(f"IP address '{hostname}' is not publicly routable.")
        return url.strip(), hostname, port, hostname
    except ValueError as exc:
        if isinstance(exc, UnsafeURLError):
            raise

    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    if not infos:
        raise UnsafeURLError(f"No DNS records found for '{hostname}'.")

    pinned_ip = None
    for _, _, _, _, sockaddr in infos:
        resolved_ip = sockaddr[0]
        if not _is_public_ip(resolved_ip):
            raise UnsafeURLError(
                f"Hostname '{hostname}' resolved to forbidden non-public address."
            )
        if pinned_ip is None:
            pinned_ip = resolved_ip

    return url.strip(), pinned_ip, port, hostname  # type: ignore[return-value]


def pinned_http_get(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 10.0,
    max_redirects: int = MAX_REDIRECTS,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> tuple[str, bytes]:
    """
    Connection-time IP-pinned HTTP/HTTPS GET client.
    Connects directly to the validated pinned IP (preventing TOCTOU DNS rebinding),
    preserves TLS SNI and full certificate/hostname verification for HTTPS, disables
    automatic redirects, and re-validates + re-pins every redirect hop independently.
    """
    import http.client
    import ssl

    current_url = url
    req_headers = dict(headers or {})

    for _ in range(max_redirects + 1):
        safe_url, pinned_ip, port, hostname = resolve_and_pin_public_ip(current_url)
        parsed = urllib.parse.urlparse(safe_url)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        req_headers["Host"] = hostname if port in (80, 443) else f"{hostname}:{port}"
        sock = None
        conn = None
        try:
            sock = socket.create_connection((pinned_ip, port), timeout=timeout)
            if parsed.scheme == "https":
                ctx = ssl.create_default_context()
                ctx.check_hostname = True
                ctx.verify_mode = ssl.CERT_REQUIRED
                tls_sock = ctx.wrap_socket(sock, server_hostname=hostname)
                conn = http.client.HTTPSConnection(hostname, port=port, timeout=timeout, context=ctx)
                conn.sock = tls_sock
            else:
                conn = http.client.HTTPConnection(hostname, port=port, timeout=timeout)
                conn.sock = sock

            conn.request("GET", path, headers=req_headers)
            resp = conn.getresponse()

            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                if not loc:
                    raise UnsafeURLError("Redirect response missing Location header.")
                current_url = urllib.parse.urljoin(safe_url, loc)
                continue

            body = resp.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise UnsafeURLError(f"Response exceeded {max_bytes} bytes limit.")
            return safe_url, body
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
            elif sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    raise UnsafeURLError(f"Too many redirects (max {max_redirects}).")


def scrape_public_url_pinned(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 10.0,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> tuple[str, str]:
    """
    Fetches a public URL through connection-time IP-pinned `pinned_http_get()`
    with redirect re-validation, timeout, and size limits (no unpinned fallback).
    """
    final_url, raw_body = pinned_http_get(
        url,
        headers=headers or {"User-Agent": "MAX-Desktop-Assistant/1.0"},
        timeout=timeout,
        max_bytes=max_bytes,
    )
    return final_url, raw_body.decode("utf-8", errors="replace")


def fetch_public_url(url: str, headers: Dict[str, str], timeout: float = 10.0) -> tuple[str, str]:
    """
    Fetches a public URL through connection-time IP-pinned `pinned_http_get()`
    with redirect re-validation, TLS hostname verification, timeout, and size limits.
    Never uses unpinned HTTP clients.
    """
    final_url, raw_body = pinned_http_get(
        url,
        headers=headers or {"User-Agent": "MAX-Desktop-Assistant/1.0"},
        timeout=timeout,
        max_bytes=MAX_RESPONSE_BYTES,
    )
    return final_url, raw_body.decode("utf-8", errors="replace")


class ScraperSkill:
    """
    MAX OS Scraper Skill with SSRF validation on every request and redirect hop.
    """

    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("SCRAPE_WEBSITE", self.handle_scrape)

        capability_manager.register(
            "scrape_website",
            "Extracts and cleans text content from a public http/https URL.",
            {"url": "The public website address to scrape"},
            "SCRAPE_WEBSITE",
        )

    def handle_scrape(self, payload: Dict[str, Any]):
        url = payload.get("url")
        if not url:
            return

        request_id = payload.get("request_id")
        logger.info("Scraper: Validating and scraping URL.")

        try:
            headers = {
                "User-Agent": "MAX-Desktop-Assistant/1.0"
            }
            final_url, html = fetch_public_url(url, headers=headers, timeout=10.0)

            soup = BeautifulSoup(html, "html.parser")
            for script in soup(["script", "style"]):
                script.decompose()

            text = soup.get_text(separator=" ")
            lines = (line.strip() for line in text.splitlines())
            chunks = (phrase.strip() for line in lines for phrase in line.split("  "))
            clean_text = "\n".join(chunk for chunk in chunks if chunk)

            summary = clean_text[:5000] + ("..." if len(clean_text) > 5000 else "")
            logger.info("Scraper: Extracted %d characters.", len(clean_text))

            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I've extracted the data from {final_url}. Here's a preview:\n\n{summary}",
                "data": {
                    "url": final_url,
                    "full_text": clean_text,
                    "title": soup.title.string if soup.title else "No Title",
                },
                "request_id": request_id,
            })
        except UnsafeURLError as e:
            logger.warning("Scraper SSRF Block: %s", e)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I cannot access that URL due to security policy: {e}",
                "error": "ssrf_blocked",
                "request_id": request_id,
            })
        except Exception as e:
            logger.error("Scraper Error: %s", e)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I'm sorry, I couldn't scrape that URL. Error: {e}",
                "request_id": request_id,
            })
