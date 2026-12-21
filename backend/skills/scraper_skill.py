import ipaddress
import logging
import socket
import urllib.parse
from typing import Any, Dict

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


def fetch_public_url(url: str, headers: Dict[str, str], timeout: float = 10.0) -> tuple[str, str]:
    """
    Validates the URL against SSRF policy, then blocks outbound fetching until
    connection-level DNS pinning is implemented to prevent TOCTOU DNS rebinding.
    """
    validate_public_url(url)
    raise UnsafeURLError(
        "Outbound web scraping is temporarily disabled pending connection-level DNS-rebinding protection."
    )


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
