import hashlib
import os
import pwd
import re
from dataclasses import dataclass
from typing import Dict

ANCHOR_NAME = "com.max.browser_egress"
ANCHOR_FILE = "/etc/pf.anchors/com.max.browser_egress"
DEFAULT_BROWSER_USER = "_maxbrowser"
_SAFE_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,31}$")
_DISALLOWED_USERNAMES = frozenset({"root", "nobody", "daemon"})
_DISALLOWED_UIDS = frozenset({0, 65534, 4294967294})


class BrowserIdentityError(RuntimeError):
    """Raised when the dedicated restricted browser identity is unavailable or unsafe."""


@dataclass(frozen=True)
class BrowserIdentity:
    username: str
    uid: int
    gid: int
    home_dir: str


def resolve_browser_identity(username: str = DEFAULT_BROWSER_USER) -> BrowserIdentity:
    """
    Resolves and validates the dedicated restricted browser system account.
    Never falls back to the current user, root, or nobody.
    """
    user = (username or "").strip()
    if not _SAFE_USER_RE.match(user) or user in _DISALLOWED_USERNAMES:
        raise BrowserIdentityError(f"Browser user '{user}' is not a permitted dedicated identity.")
    try:
        entry = pwd.getpwnam(user)
    except KeyError as exc:
        raise BrowserIdentityError(
            f"Dedicated browser account '{user}' does not exist; fail-closed."
        ) from exc
    if entry.pw_uid in _DISALLOWED_UIDS or entry.pw_uid == os.getuid():
        raise BrowserIdentityError(
            f"Account '{user}' (uid={entry.pw_uid}) cannot be used as the restricted browser identity."
        )
    return BrowserIdentity(
        username=entry.pw_name,
        uid=entry.pw_uid,
        gid=entry.pw_gid,
        home_dir=entry.pw_dir,
    )


def build_updated_pf_conf(existing_pf_conf: str, anchor_file: str = ANCHOR_FILE) -> str:
    """
    Appends the MAX PF anchor reference to an existing `/etc/pf.conf` without
    altering Apple anchors or unrelated rules. Idempotent when both lines already
    match; raises ValueError on partial/conflicting MAX anchor declarations.
    """
    anchor_line = f'anchor "{ANCHOR_NAME}"'
    load_line = f'load anchor "{ANCHOR_NAME}" from "{anchor_file}"'

    has_anchor = anchor_line in existing_pf_conf
    has_load = load_line in existing_pf_conf
    if ANCHOR_NAME in existing_pf_conf and not (has_anchor and has_load):
        raise ValueError("Existing /etc/pf.conf contains partial or conflicting MAX anchor lines.")
    if has_anchor and has_load:
        return existing_pf_conf

    suffix = "" if existing_pf_conf.endswith("\n") or not existing_pf_conf else "\n"
    return f"{existing_pf_conf}{suffix}\n# MAX managed browser egress anchor\n{anchor_line}\n{load_line}\n"


def can_safely_rollback(current_pf_conf: str, installed_sha256: str) -> bool:
    """Returns True only if /etc/pf.conf has not been altered since MAX installed its anchor."""
    actual = hashlib.sha256(current_pf_conf.encode("utf-8")).hexdigest()
    return actual == (installed_sha256 or "").strip().lower()


def validate_egress_params(browser_user: str, proxy_host: str, proxy_port: int) -> tuple[str, str, int]:
    """Strictly validates PF egress-policy parameters to prevent rule injection."""
    user = (browser_user or "").strip()
    if not _SAFE_USER_RE.match(user):
        raise ValueError("Invalid browser_user identifier.")
    if proxy_host != "127.0.0.1":
        raise ValueError("proxy_host must be strictly loopback '127.0.0.1'.")
    if not isinstance(proxy_port, int) or isinstance(proxy_port, bool) or not (1 <= proxy_port <= 65535):
        raise ValueError("proxy_port must be an integer between 1 and 65535.")
    return user, proxy_host, proxy_port


def render_pf_anchor_rules(browser_user: str, proxy_host: str, proxy_port: int) -> str:
    """
    Renders a minimal, fail-closed macOS PF anchor ruleset restricting a dedicated
    browser user (and all its forked renderer/GPU/utility subprocesses) to reach
    ONLY 127.0.0.1:<proxy_port> over TCP.

    Blocks all direct outbound IPv4/IPv6 TCP, UDP (QUIC, WebRTC, DoH, direct DNS),
    and ICMP from that user.
    """
    user, host, port = validate_egress_params(browser_user, proxy_host, proxy_port)
    return "\n".join([
        f"# MAX managed browser egress policy (anchor: {ANCHOR_NAME})",
        f"pass out quick on lo0 inet proto tcp from any to {host} port {port} user {user} keep state",
        f"block drop out quick inet proto {{ tcp udp icmp }} from any to any user {user}",
        f"block drop out quick inet6 from any to any user {user}",
        "",
    ])


def provisioning_commands(anchor_file: str = "/etc/pf.anchors/com.max.browser_egress") -> Dict[str, str]:
    """Returns exact manual administrator commands for install, verify, and rollback."""
    return {
        "validate": f"sudo pfctl -nf {anchor_file}",
        "install": f"sudo pfctl -a {ANCHOR_NAME} -f {anchor_file} && sudo pfctl -e",
        "verify": f"sudo pfctl -a {ANCHOR_NAME} -s rules",
        "rollback": f"sudo pfctl -a {ANCHOR_NAME} -F all",
    }
