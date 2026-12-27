import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from core.control.browser_proxy import PinnedBrowserProxy

logger = logging.getLogger("BROWSER_MANAGER")

DEFAULT_CHROME_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)

_VALID_TAB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_VALID_ELEMENT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_MAX_CDP_HTTP_BYTES = 256_000
_SKIP_DOM_TAGS = frozenset({"SCRIPT", "STYLE", "NOSCRIPT", "SVG", "TEMPLATE", "IFRAME", "OBJECT", "EMBED"})
_ALLOWED_HEADING_TAGS = frozenset({"H1", "H2", "H3"})
_ALLOWED_CLICK_TAGS = frozenset({"BUTTON", "A", "INPUT"})
_ALLOWED_TYPE_TAGS = frozenset({"INPUT", "TEXTAREA"})
_ALLOWED_TYPE_INPUT_TYPES = frozenset({"", "text", "search", "email", "url", "tel", "number"})
_ALLOWED_CLICK_INPUT_TYPES = frozenset({"button", "submit", "reset"})


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Rejects all HTTP redirects on the loopback-only DevTools endpoint."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirects are disallowed on loopback CDP endpoint",
            headers,
            fp,
        )


def _build_loopback_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())


def _read_bounded_utf8(resp: Any, max_bytes: int) -> str:
    raw = resp.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("cdp_response_too_large")
    return raw.decode("utf-8")


def _extract_dom_attrs(node: Dict[str, Any]) -> Dict[str, str]:
    flat = node.get("attributes") or []
    attrs: Dict[str, str] = {}
    if isinstance(flat, list):
        for i in range(0, len(flat) - 1, 2):
            k = str(flat[i] or "").strip().lower()
            v = str(flat[i + 1] or "").strip()
            if k:
                attrs[k] = v[:300]
    return attrs


def _walk_cdp_dom_safe(
    root: Dict[str, Any],
    *,
    max_nodes: int = 120,
    max_text_chars: int = 4000,
    max_depth: int = 6,
) -> Dict[str, Any]:
    """
    Bounded traversal of a CDP DOM.getDocument tree.
    Skips script/style/iframe subtrees, never extracts passwords/hidden values/cookies,
    and caps node count, depth, and text size.
    """
    from core.control.browser_safety import is_sensitive_form_field

    node_cap = max(1, min(int(max_nodes), 300))
    text_cap = max(100, min(int(max_text_chars), 8000))
    depth_cap = max(1, min(int(max_depth), 10))
    item_cap = 30

    nodes_visited = 0
    truncated = False
    text_parts: List[str] = []
    text_len = 0
    headings: List[str] = []
    links: List[Dict[str, str]] = []
    inputs: List[Dict[str, Any]] = []

    stack: List[Tuple[Dict[str, Any], int]] = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        if not isinstance(node, dict):
            continue
        nodes_visited += 1
        if nodes_visited > node_cap:
            truncated = True
            break

        node_type = int(node.get("nodeType") or 0)
        node_name = str(node.get("nodeName") or "").upper()

        if node_name in _SKIP_DOM_TAGS:
            continue

        if node_type == 3:  # TEXT_NODE
            txt = re.sub(r"\s+", " ", str(node.get("nodeValue") or "")).strip()
            if txt and text_len < text_cap:
                remaining = text_cap - text_len
                piece = txt[:remaining]
                text_parts.append(piece)
                text_len += len(piece) + 1
                if len(txt) > remaining:
                    truncated = True
            continue

        if node_type == 1:  # ELEMENT_NODE
            attrs = _extract_dom_attrs(node)
            if node_name in _ALLOWED_HEADING_TAGS and len(headings) < item_cap:
                h_txt = _collect_inline_text(node, limit=120)
                if h_txt:
                    headings.append(h_txt)
            elif node_name == "A" and len(links) < item_cap:
                href = attrs.get("href", "")
                scheme = urlparse(href).scheme.lower()
                if scheme in ("http", "https"):
                    links.append({
                        "href": href[:300],
                        "label": _collect_inline_text(node, limit=120),
                    })
            elif node_name in ("INPUT", "TEXTAREA", "SELECT") and len(inputs) < item_cap:
                inp_type = (attrs.get("type") or ("textarea" if node_name == "TEXTAREA" else "select" if node_name == "SELECT" else "text")).lower()
                label = attrs.get("aria-label") or attrs.get("placeholder") or attrs.get("name") or attrs.get("id") or ""
                sensitive = is_sensitive_form_field(
                    f"{label} {attrs.get('name', '')} {attrs.get('id', '')}",
                    inp_type,
                )
                entry: Dict[str, Any] = {
                    "tag": node_name.lower(),
                    "type": inp_type,
                    "id": attrs.get("id", "")[:120],
                    "name": attrs.get("name", "")[:120],
                    "label": label[:120],
                    "sensitive": sensitive,
                }
                if sensitive:
                    entry["value_redacted"] = True
                inputs.append(entry)

        if depth < depth_cap:
            children = node.get("children")
            if isinstance(children, list):
                for child in reversed(children):
                    if isinstance(child, dict):
                        stack.append((child, depth + 1))

    return {
        "text": " ".join(text_parts).strip(),
        "headings": headings,
        "links": links,
        "inputs": inputs,
        "nodes_visited": min(nodes_visited, node_cap),
        "truncated": truncated,
    }


def _collect_inline_text(node: Dict[str, Any], limit: int = 120) -> str:
    parts: List[str] = []
    total = 0
    stack: List[Tuple[Dict[str, Any], int]] = [(node, 0)]
    while stack and total < limit:
        cur, depth = stack.pop()
        if not isinstance(cur, dict) or depth > 3:
            continue
        if str(cur.get("nodeName") or "").upper() in _SKIP_DOM_TAGS:
            continue
        if int(cur.get("nodeType") or 0) == 3:
            t = re.sub(r"\s+", " ", str(cur.get("nodeValue") or "")).strip()
            if t:
                parts.append(t[: limit - total])
                total += len(t) + 1
        children = cur.get("children")
        if isinstance(children, list):
            for ch in reversed(children):
                if isinstance(ch, dict):
                    stack.append((ch, depth + 1))
    return " ".join(parts).strip()[:limit]


class ManagedChromeBrowser:
    """
    Launches a controlled headless Google Chrome instance pinned to a
    `PinnedBrowserProxy` with an isolated temporary user-data-dir and
    ephemeral loopback-only CDP `Fetch.authRequired` proxy credential injection.

    Security notes:
      - Proxy credentials are NEVER placed in Chrome argv, URLs, page JS,
        localStorage, or logs.
      - CDP binds strictly to 127.0.0.1 on an ephemeral port (`0`).
      - Stopping the browser revokes the proxy session credentials immediately,
        closes the CDP channel, terminates Chrome, and deletes the temp profile.
      - Chrome flags provide application-level egress restriction; OS-level
        firewalling (`pf` / Network Extension) requires root/Apple signing.
    """

    def __init__(self, proxy: PinnedBrowserProxy, chrome_binary: Optional[str] = None):
        self.proxy = proxy
        self.chrome_binary = chrome_binary or self._find_chrome()
        self._proc: Optional[subprocess.Popen] = None
        self._user_data_dir: Optional[str] = None
        self._cdp_thread: Optional[threading.Thread] = None
        self._cdp_stop = threading.Event()
        self._cdp_ready = threading.Event()
        self._state_lock = threading.Lock()
        self._doc_generations: Dict[str, int] = {}
        self._tab_locks: Dict[str, threading.Lock] = {}
        self.debug_port: Optional[int] = None

    def _get_tab_lock(self, tab_id: str) -> threading.Lock:
        with self._state_lock:
            lock = self._tab_locks.get(tab_id)
            if lock is None:
                lock = threading.Lock()
                self._tab_locks[tab_id] = lock
            return lock

    def _is_alive(self) -> bool:
        """True only when our own managed Chrome process is running on a valid loopback port."""
        if self._proc is None or self._proc.poll() is not None:
            return False
        if self.debug_port is None:
            return False
        try:
            port = int(self.debug_port)
        except (TypeError, ValueError):
            return False
        return 1 <= port <= 65535

    def _get_doc_generation(self, tab_id: str) -> int:
        with self._state_lock:
            return int(self._doc_generations.get(tab_id, 0))

    def _bump_doc_generation(self, tab_id: str) -> int:
        with self._state_lock:
            nxt = int(self._doc_generations.get(tab_id, 0)) + 1
            self._doc_generations[tab_id] = nxt
            return nxt

    def _is_valid_loopback_ws_url(self, ws_url: str) -> bool:
        if not ws_url or not self.debug_port:
            return False
        parsed = urlparse(ws_url)
        return (
            parsed.scheme == "ws"
            and parsed.hostname == "127.0.0.1"
            and parsed.port == int(self.debug_port)
            and parsed.path.startswith("/devtools/page/")
        )

    @staticmethod
    def _find_chrome() -> Optional[str]:
        for path in DEFAULT_CHROME_PATHS:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return shutil.which("google-chrome") or shutil.which("chromium")

    def build_args(self, target_url: str, user_data_dir: str, enable_cdp: bool = True) -> List[str]:
        """Builds explicit proxy-pinned Chrome launch arguments (no credentials in argv)."""
        if not self.chrome_binary:
            raise RuntimeError("Google Chrome binary not found.")
        args = [
            self.chrome_binary,
            "--headless=new",
            f"--proxy-server=http://{self.proxy.host}:{self.proxy.port}",
            "--proxy-bypass-list=<-loopback>",
            f"--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE {self.proxy.host}",
            "--disable-quic",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--disable-background-networking",
            "--disable-sync",
            "--disable-extensions",
            "--no-first-run",
            "--no-default-browser-check",
            f"--user-data-dir={user_data_dir}",
        ]
        if enable_cdp:
            args.extend([
                "--remote-debugging-address=127.0.0.1",
                "--remote-debugging-port=0",
            ])
        args.append(target_url)
        return args

    def _wait_for_devtools_port(self, timeout_s: float = 5.0) -> Optional[int]:
        if not self._user_data_dir:
            return None
        port_file = Path(self._user_data_dir) / "DevToolsActivePort"
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and not self._cdp_stop.is_set():
            if port_file.exists():
                try:
                    lines = port_file.read_text(encoding="utf-8").splitlines()
                    if lines and lines[0].strip().isdigit():
                        return int(lines[0].strip())
                except OSError:
                    pass
            time.sleep(0.05)
        return None

    def _get_page_ws_url(self, port: int, timeout_s: float = 5.0) -> Optional[str]:
        opener = _build_loopback_opener()
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and not self._cdp_stop.is_set():
            try:
                with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=1.0) as resp:
                    targets = json.loads(_read_bounded_utf8(resp, _MAX_CDP_HTTP_BYTES))
                if not isinstance(targets, list):
                    time.sleep(0.05)
                    continue
                for t in targets:
                    if isinstance(t, dict) and t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        ws = str(t["webSocketDebuggerUrl"])
                        parsed = urlparse(ws)
                        if parsed.scheme == "ws" and parsed.hostname == "127.0.0.1" and parsed.port == int(port):
                            return ws
            except Exception:
                time.sleep(0.05)
        return None

    def _run_cdp_auth_loop(self, ws_url: str, initial_url: Optional[str] = None) -> None:
        async def _loop():
            import websockets

            msg_id = 0
            async with websockets.connect(ws_url, open_timeout=3.0, close_timeout=1.0) as ws:
                msg_id += 1
                await ws.send(json.dumps({
                    "id": msg_id,
                    "method": "Fetch.enable",
                    "params": {"handleAuthRequests": True, "patterns": [{"urlPattern": "*"}]},
                }))
                self._cdp_ready.set()

                if initial_url:
                    msg_id += 1
                    await ws.send(json.dumps({
                        "id": msg_id,
                        "method": "Page.navigate",
                        "params": {"url": initial_url},
                    }))

                while not self._cdp_stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=0.2)
                    except asyncio.TimeoutError:
                        continue
                    except Exception:
                        break
                    msg = json.loads(raw)
                    method = msg.get("method")
                    params = msg.get("params") or {}

                    if method == "Fetch.authRequired":
                        req_id = params.get("requestId")
                        challenge = params.get("authChallenge") or {}
                        msg_id += 1
                        if challenge.get("source") == "Proxy":
                            await ws.send(json.dumps({
                                "id": msg_id,
                                "method": "Fetch.continueWithAuth",
                                "params": {
                                    "requestId": req_id,
                                    "authChallengeResponse": {
                                        "response": "ProvideCredentials",
                                        "username": "max",
                                        "password": self.proxy.auth_token,
                                    },
                                },
                            }))
                        else:
                            await ws.send(json.dumps({
                                "id": msg_id,
                                "method": "Fetch.continueWithAuth",
                                "params": {
                                    "requestId": req_id,
                                    "authChallengeResponse": {"response": "CancelAuth"},
                                },
                            }))
                    elif method == "Fetch.requestPaused":
                        req_id = params.get("requestId")
                        msg_id += 1
                        await ws.send(json.dumps({
                            "id": msg_id,
                            "method": "Fetch.continueRequest",
                            "params": {"requestId": req_id},
                        }))

        try:
            asyncio.run(_loop())
        except Exception as exc:
            logger.debug("CDP auth loop exited: %s", type(exc).__name__)
        finally:
            self._cdp_ready.set()

    def start(self, target_url: str, authenticate_via_cdp: bool = True) -> subprocess.Popen:
        if self._is_alive() and self._proc is not None:
            return self._proc
        if not self.chrome_binary:
            raise RuntimeError("Google Chrome binary not found.")
        if self.proxy.port <= 0:
            raise RuntimeError("PinnedBrowserProxy must be started before launching Chrome.")
        self._user_data_dir = tempfile.mkdtemp(prefix="max_chrome_")
        os.chmod(self._user_data_dir, 0o700)
        self._cdp_stop.clear()
        self._cdp_ready.clear()

        launch_url = "about:blank" if authenticate_via_cdp else target_url
        args = self.build_args(launch_url, self._user_data_dir, enable_cdp=authenticate_via_cdp)
        self._proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )

        if authenticate_via_cdp:
            port = self._wait_for_devtools_port(timeout_s=5.0)
            if port is None:
                self.stop()
                raise RuntimeError("Chrome DevTools loopback port did not become available.")
            self.debug_port = port
            ws_url = self._get_page_ws_url(port, timeout_s=3.0)
            if ws_url is None:
                self.stop()
                raise RuntimeError("Chrome CDP page target did not become available.")
            self._cdp_thread = threading.Thread(
                target=self._run_cdp_auth_loop,
                args=(ws_url, target_url if target_url != "about:blank" else None),
                daemon=True,
            )
            self._cdp_thread.start()
            self._cdp_ready.wait(timeout=3.0)

        return self._proc

    def _fetch_raw_page_targets(self, timeout_s: float = 2.0) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
        """
        Internal helper to read /json/list over loopback without redirects and with
        strict size/type validation. Keeps webSocketDebuggerUrl strictly private.
        """
        if not self._is_alive():
            return None, "browser_not_running"
        opener = _build_loopback_opener()
        try:
            with opener.open(f"http://127.0.0.1:{int(self.debug_port)}/json/list", timeout=timeout_s) as resp:
                status = getattr(resp, "status", 200)
                if status != 200:
                    return None, f"cdp_http_{status}"
                raw_targets = json.loads(_read_bounded_utf8(resp, _MAX_CDP_HTTP_BYTES))
        except ValueError as exc:
            return None, str(exc) if "too_large" in str(exc) else "cdp_malformed_json"
        except urllib.error.HTTPError as exc:
            if 300 <= getattr(exc, "code", 0) < 400:
                return None, "cdp_redirect_blocked"
            return None, f"cdp_list_failed:HTTPError"
        except Exception as exc:
            return None, f"cdp_list_failed:{type(exc).__name__}"

        if not isinstance(raw_targets, list):
            return None, "cdp_invalid_target_list"

        pages: List[Dict[str, Any]] = []
        for t in raw_targets:
            if not isinstance(t, dict):
                continue
            if t.get("type") != "page":
                continue
            tab_id = str(t.get("id") or "").strip()
            if not _VALID_TAB_ID_RE.match(tab_id):
                continue
            pages.append(t)
        return pages, None

    def _run_cdp_session(self, ws_url: str, session_fn: Callable[[Any], Any], timeout_s: float = 10.0) -> Any:
        """
        Executes a narrowly scoped async CDP WebSocket operation with a bounded timeout.
        Validates that ws_url points strictly to our managed loopback DevTools port.
        """
        if not self._is_valid_loopback_ws_url(ws_url):
            raise ValueError("invalid_cdp_ws_url")

        async def _runner():
            import websockets

            async with websockets.connect(
                ws_url,
                open_timeout=min(3.0, timeout_s),
                close_timeout=1.0,
                max_size=2_000_000,
            ) as ws:
                return await asyncio.wait_for(session_fn(ws), timeout=timeout_s)

        return asyncio.run(_runner())

    @staticmethod
    async def _cdp_send(ws: Any, msg_id: int, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"id": msg_id, "method": method}
        if params:
            payload["params"] = params
        await ws.send(json.dumps(payload))
        while True:
            raw = await ws.recv()
            msg = json.loads(raw)
            if isinstance(msg, dict) and msg.get("id") == msg_id:
                if "error" in msg:
                    err = msg["error"]
                    code = err.get("code") if isinstance(err, dict) else "unknown"
                    raise RuntimeError(f"cdp_error_{code}")
                return msg.get("result") or {}

    def list_tabs(self, timeout_s: float = 2.0, max_tabs: int = 30) -> dict:
        """
        Enumerates active page tabs over the loopback-only DevTools endpoint.
        Never exposes webSocketDebuggerUrl, cookies, or profile secrets.
        """
        pages, err = self._fetch_raw_page_targets(timeout_s=timeout_s)
        if err is not None or pages is None:
            return {"ok": False, "error": err or "cdp_list_failed", "tabs": []}

        cap = max(1, min(int(max_tabs), 50))
        tabs = []
        for t in pages:
            tab_id = str(t.get("id") or "").strip()
            url = str(t.get("url") or "")[:500]
            parsed = urlparse(url)
            origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
            tabs.append({
                "tab_id": tab_id,
                "title": str(t.get("title") or "")[:200],
                "url": url,
                "origin": origin,
                "document_generation": self._get_doc_generation(tab_id),
            })
            if len(tabs) >= cap:
                break
        return {"ok": True, "tabs": tabs}

    def switch_tab_verified(self, tab_id: str, timeout_s: float = 2.0) -> dict:
        """Activates a tab only after confirming its stable CDP target ID exists."""
        clean_id = (tab_id or "").strip()
        if not clean_id:
            return {"ok": False, "verified": False, "error": "target_identity_insufficient"}
        if not _VALID_TAB_ID_RE.match(clean_id):
            return {"ok": False, "verified": False, "error": "invalid_tab_id"}
        if not self._is_alive():
            return {"ok": False, "verified": False, "error": "browser_not_running"}

        listing = self.list_tabs(timeout_s=timeout_s)
        if not listing.get("ok"):
            return {"ok": False, "verified": False, "error": listing.get("error") or "cdp_list_failed"}
        match = next((t for t in listing["tabs"] if t["tab_id"] == clean_id), None)
        if match is None:
            return {"ok": False, "verified": False, "error": "tab_not_found"}

        opener = _build_loopback_opener()
        try:
            with opener.open(f"http://127.0.0.1:{int(self.debug_port)}/json/activate/{clean_id}", timeout=timeout_s) as resp:
                _read_bounded_utf8(resp, 4096)
                ok = getattr(resp, "status", 200) == 200
        except urllib.error.HTTPError as exc:
            if 300 <= getattr(exc, "code", 0) < 400:
                return {"ok": False, "verified": False, "error": "cdp_redirect_blocked"}
            return {"ok": False, "verified": False, "error": "cdp_activate_failed:HTTPError"}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": f"cdp_activate_failed:{type(exc).__name__}"}

        return {"ok": ok, "verified": ok, "tab": match, "error": None if ok else "activate_failed"}

    def navigate_verified(self, tab_id: str, url: str, timeout_s: float = 10.0) -> dict:
        """
        Navigates a verified managed Chrome tab using CDP Page.navigate (NOT HTTP fetch).
        Validates destination and final URLs with validate_public_url(), never runs
        Runtime.evaluate, and verifies document generation / loaderId transition.
        """
        from skills.scraper_skill import UnsafeURLError, validate_public_url

        clean_id = (tab_id or "").strip()
        if not clean_id:
            return {"ok": False, "verified": False, "error": "target_identity_insufficient", "mode": "cdp_navigation"}
        if not _VALID_TAB_ID_RE.match(clean_id):
            return {"ok": False, "verified": False, "error": "invalid_tab_id", "mode": "cdp_navigation"}
        if not self._is_alive():
            return {"ok": False, "verified": False, "error": "browser_not_running", "mode": "cdp_navigation"}

        try:
            validate_public_url(url)
        except UnsafeURLError as exc:
            return {"ok": False, "verified": False, "error": "ssrf_blocked", "message": str(exc), "mode": "cdp_navigation"}

        pages, err = self._fetch_raw_page_targets(timeout_s=min(3.0, timeout_s))
        if err is not None or pages is None:
            return {"ok": False, "verified": False, "error": err or "cdp_list_failed", "mode": "cdp_navigation"}
        target = next((t for t in pages if str(t.get("id") or "").strip() == clean_id), None)
        if target is None:
            return {"ok": False, "verified": False, "error": "tab_not_found", "mode": "cdp_navigation"}

        ws_url = str(target.get("webSocketDebuggerUrl") or "")
        if not self._is_valid_loopback_ws_url(ws_url):
            return {"ok": False, "verified": False, "error": "invalid_cdp_ws_url", "mode": "cdp_navigation"}

        parsed_req = urlparse(url)
        req_origin = f"{parsed_req.scheme}://{parsed_req.netloc}".lower()

        async def _do_nav(ws: Any) -> Dict[str, Any]:
            before_tree = await self._cdp_send(ws, 1, "Page.getFrameTree")
            before_frame = (before_tree.get("frameTree") or {}).get("frame") or {}
            before_loader = str(before_frame.get("loaderId") or "")
            before_url = str(before_frame.get("url") or "")

            nav_res = await self._cdp_send(ws, 2, "Page.navigate", {"url": url})
            if nav_res.get("errorText"):
                return {"ok": False, "error": f"navigation_error:{str(nav_res['errorText'])[:80]}"}
            nav_loader = str(nav_res.get("loaderId") or "")

            msg_id = 3
            deadline = time.monotonic() + max(0.5, min(float(timeout_s), 20.0))
            after_url = before_url
            after_loader = before_loader
            while time.monotonic() < deadline:
                tree = await self._cdp_send(ws, msg_id, "Page.getFrameTree")
                msg_id += 1
                frame = (tree.get("frameTree") or {}).get("frame") or {}
                after_url = str(frame.get("url") or "")
                after_loader = str(frame.get("loaderId") or "")
                if (nav_loader and after_loader == nav_loader) or (after_url and after_url != before_url and after_url != "about:blank"):
                    break
                await asyncio.sleep(0.1)

            return {
                "ok": True,
                "before_url": before_url,
                "after_url": after_url,
                "loader_changed": bool(after_loader and after_loader != before_loader),
                "url_changed": bool(after_url and after_url != before_url),
            }

        try:
            nav_out = self._run_cdp_session(ws_url, _do_nav, timeout_s=timeout_s)
        except Exception as exc:
            return {"ok": False, "verified": False, "error": f"cdp_navigate_failed:{type(exc).__name__}", "mode": "cdp_navigation"}

        if not nav_out.get("ok"):
            return {"ok": False, "verified": False, "error": nav_out.get("error") or "navigation_failed", "mode": "cdp_navigation"}

        final_url = str(nav_out.get("after_url") or "")
        try:
            validate_public_url(final_url)
        except UnsafeURLError as exc:
            return {"ok": False, "verified": False, "error": "ssrf_blocked_redirect", "message": str(exc), "mode": "cdp_navigation"}

        parsed_final = urlparse(final_url)
        final_origin = f"{parsed_final.scheme}://{parsed_final.netloc}".lower() if parsed_final.scheme and parsed_final.netloc else ""
        changed = bool(nav_out.get("loader_changed") or nav_out.get("url_changed"))
        doc_gen = self._bump_doc_generation(clean_id) if changed else self._get_doc_generation(clean_id)

        return {
            "ok": True,
            "verified": changed,
            "mode": "cdp_navigation",
            "tab_id": clean_id,
            "requested_url": url,
            "url": final_url[:500],
            "origin": final_origin,
            "document_generation": doc_gen,
            "loader_changed": bool(nav_out.get("loader_changed")),
            "origin_changed": final_origin != req_origin,
        }

    def inspect_tab_safe(
        self,
        tab_id: str,
        *,
        max_nodes: int = 120,
        max_text_chars: int = 4000,
        timeout_s: float = 5.0,
    ) -> dict:
        """
        Bounded live DOM inspection via CDP Page.getFrameTree + DOM.getDocument only.
        Never uses Runtime.evaluate, ignores scripts/styles, redacts sensitive inputs,
        detects navigation during inspection, and marks all content untrusted.
        """
        from core.control.browser_safety import (
            detect_page_challenge,
            detect_prompt_injection,
            sanitize_untrusted_page_text,
        )

        clean_id = (tab_id or "").strip()
        if not clean_id:
            return {"ok": False, "error": "target_identity_insufficient", "mode": "cdp_dom_inspection", "untrusted": True}
        if not _VALID_TAB_ID_RE.match(clean_id):
            return {"ok": False, "error": "invalid_tab_id", "mode": "cdp_dom_inspection", "untrusted": True}
        if not self._is_alive():
            return {"ok": False, "error": "browser_not_running", "mode": "cdp_dom_inspection", "untrusted": True}

        pages, err = self._fetch_raw_page_targets(timeout_s=min(3.0, timeout_s))
        if err is not None or pages is None:
            return {"ok": False, "error": err or "cdp_list_failed", "mode": "cdp_dom_inspection", "untrusted": True}
        target = next((t for t in pages if str(t.get("id") or "").strip() == clean_id), None)
        if target is None:
            return {"ok": False, "error": "tab_not_found", "mode": "cdp_dom_inspection", "untrusted": True}

        ws_url = str(target.get("webSocketDebuggerUrl") or "")
        if not self._is_valid_loopback_ws_url(ws_url):
            return {"ok": False, "error": "invalid_cdp_ws_url", "mode": "cdp_dom_inspection", "untrusted": True}

        async def _do_inspect(ws: Any) -> Dict[str, Any]:
            before_tree = await self._cdp_send(ws, 1, "Page.getFrameTree")
            before_frame = (before_tree.get("frameTree") or {}).get("frame") or {}
            before_url = str(before_frame.get("url") or "")
            before_loader = str(before_frame.get("loaderId") or "")

            doc = await self._cdp_send(ws, 2, "DOM.getDocument", {"depth": 6, "pierce": False})
            root = doc.get("root") or {}
            summary = _walk_cdp_dom_safe(root, max_nodes=max_nodes, max_text_chars=max_text_chars, max_depth=6)

            after_tree = await self._cdp_send(ws, 3, "Page.getFrameTree")
            after_frame = (after_tree.get("frameTree") or {}).get("frame") or {}
            after_url = str(after_frame.get("url") or "")
            after_loader = str(after_frame.get("loaderId") or "")

            if after_url != before_url or after_loader != before_loader:
                return {"ok": False, "error": "navigation_during_inspection"}
            return {"ok": True, "url": after_url, "summary": summary}

        try:
            insp = self._run_cdp_session(ws_url, _do_inspect, timeout_s=timeout_s)
        except Exception as exc:
            return {"ok": False, "error": f"cdp_inspect_failed:{type(exc).__name__}", "mode": "cdp_dom_inspection", "untrusted": True}

        if not insp.get("ok"):
            return {"ok": False, "error": insp.get("error") or "inspect_failed", "mode": "cdp_dom_inspection", "untrusted": True}

        summary = insp["summary"]
        url = str(insp["url"])[:500]
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}".lower() if parsed.scheme and parsed.netloc else ""
        challenge = detect_page_challenge(summary["text"])
        sanitized = sanitize_untrusted_page_text(summary["text"], max_chars=max_text_chars)
        injections = detect_prompt_injection(sanitized)

        return {
            "ok": True,
            "mode": "cdp_dom_inspection",
            "data": {
                "tab_id": clean_id,
                "url": url,
                "origin": origin,
                "document_generation": self._get_doc_generation(clean_id),
                "content": sanitized,
                "outline": {
                    "headings": summary["headings"],
                    "links": summary["links"],
                    "inputs": summary["inputs"],
                    "nodes_visited": summary["nodes_visited"],
                    "truncated": summary["truncated"],
                },
                "challenge": challenge,
                "prompt_injection_detected": bool(injections),
                "injection_match_count": len(injections),
                "trust_level": "untrusted",
                "untrusted": True,
                "instructions_executable": False,
            },
        }

    def click_tab_verified(
        self,
        tab_id: str,
        *,
        session_id: str,
        expected_origin: str,
        expected_generation: int,
        identifier: str,
        role: str = "button",
        label: str = "",
        discovered_at: Optional[float] = None,
        max_age_s: float = 10.0,
        timeout_s: float = 5.0,
    ) -> dict:
        """
        Performs a verified click on an exact DOM element ID using narrowly scoped
        CDP DOM + Input protocol calls. Never uses Runtime.evaluate or stale coordinates.
        """
        from core.control.browser_safety import VerifiedBrowserTarget

        clean_id = (tab_id or "").strip()
        ident = (identifier or "").strip()
        if not clean_id or not ident:
            return {"ok": False, "verified": False, "error": "target_identity_insufficient", "mode": "cdp_input_click"}
        if not _VALID_TAB_ID_RE.match(clean_id):
            return {"ok": False, "verified": False, "error": "invalid_tab_id", "mode": "cdp_input_click"}
        if not _VALID_ELEMENT_ID_RE.match(ident):
            return {"ok": False, "verified": False, "error": "invalid_element_identifier", "mode": "cdp_input_click"}
        if not self._is_alive():
            return {"ok": False, "verified": False, "error": "browser_not_running", "mode": "cdp_input_click"}

        vt = VerifiedBrowserTarget(
            session_id=str(session_id or ""),
            tab_id=clean_id,
            origin=str(expected_origin or ""),
            role=str(role or "button").strip().lower(),
            label=str(label or ""),
            identifier=ident,
            document_generation=int(expected_generation),
            discovered_at=time.monotonic() if discovered_at is None else float(discovered_at),
        )
        ok_vt, vt_err = vt.is_valid_for(
            expected_session=str(session_id or ""),
            expected_tab=clean_id,
            expected_origin=str(expected_origin or ""),
            expected_generation=self._get_doc_generation(clean_id),
            now_monotonic=time.monotonic(),
            max_age_s=max_age_s,
        )
        if not ok_vt:
            return {"ok": False, "verified": False, "error": vt_err, "mode": "cdp_input_click"}

        tab_lock = self._get_tab_lock(clean_id)
        if not tab_lock.acquire(timeout=min(2.0, timeout_s)):
            return {"ok": False, "verified": False, "error": "tab_mutation_in_progress", "mode": "cdp_input_click"}

        try:
            pages, err = self._fetch_raw_page_targets(timeout_s=min(3.0, timeout_s))
            if err is not None or pages is None:
                return {"ok": False, "verified": False, "error": err or "cdp_list_failed", "mode": "cdp_input_click"}
            target = next((t for t in pages if str(t.get("id") or "").strip() == clean_id), None)
            if target is None:
                return {"ok": False, "verified": False, "error": "tab_not_found", "mode": "cdp_input_click"}
            ws_url = str(target.get("webSocketDebuggerUrl") or "")
            if not self._is_valid_loopback_ws_url(ws_url):
                return {"ok": False, "verified": False, "error": "invalid_cdp_ws_url", "mode": "cdp_input_click"}

            norm_expected_origin = expected_origin.rstrip("/").lower()

            async def _do_click(ws: Any) -> Dict[str, Any]:
                before_tree = await self._cdp_send(ws, 1, "Page.getFrameTree")
                before_frame = (before_tree.get("frameTree") or {}).get("frame") or {}
                before_url = str(before_frame.get("url") or "")
                before_loader = str(before_frame.get("loaderId") or "")
                bp = urlparse(before_url)
                before_origin = f"{bp.scheme}://{bp.netloc}".rstrip("/").lower() if bp.scheme and bp.netloc else ""
                if before_origin != norm_expected_origin:
                    return {"ok": False, "error": "origin_mismatch"}

                doc = await self._cdp_send(ws, 2, "DOM.getDocument", {"depth": 1, "pierce": False})
                root_id = int((doc.get("root") or {}).get("nodeId") or 0)
                if root_id <= 0:
                    return {"ok": False, "error": "dom_unavailable"}

                q = await self._cdp_send(ws, 3, "DOM.querySelectorAll", {"nodeId": root_id, "selector": f'[id="{ident}"]'})
                node_ids = q.get("nodeIds") or []
                if len(node_ids) == 0:
                    return {"ok": False, "error": "target_not_found"}
                if len(node_ids) > 1:
                    return {"ok": False, "error": "target_ambiguous"}
                node_id = int(node_ids[0])

                desc = await self._cdp_send(ws, 4, "DOM.describeNode", {"nodeId": node_id, "depth": 1})
                node = desc.get("node") or {}
                tag = str(node.get("nodeName") or "").upper()
                attrs = _extract_dom_attrs(node)
                if attrs.get("id") != ident:
                    return {"ok": False, "error": "target_identity_mismatch"}
                if tag not in _ALLOWED_CLICK_TAGS:
                    return {"ok": False, "error": "unsupported_element_tag"}
                if tag == "INPUT" and attrs.get("type", "").lower() not in _ALLOWED_CLICK_INPUT_TYPES:
                    return {"ok": False, "error": "unsupported_input_type"}
                if "disabled" in attrs or attrs.get("aria-disabled", "").lower() == "true":
                    return {"ok": False, "error": "target_disabled"}
                if label:
                    node_label = (attrs.get("aria-label") or attrs.get("value") or _collect_inline_text(node, limit=120)).strip()
                    if node_label and label.strip().lower() not in node_label.lower():
                        return {"ok": False, "error": "label_mismatch"}

                try:
                    await self._cdp_send(ws, 5, "DOM.scrollIntoViewIfNeeded", {"nodeId": node_id})
                except Exception:
                    pass

                try:
                    box = await self._cdp_send(ws, 6, "DOM.getBoxModel", {"nodeId": node_id})
                except Exception:
                    return {"ok": False, "error": "target_not_visible"}
                quad = (box.get("model") or {}).get("content") or []
                if len(quad) < 8:
                    return {"ok": False, "error": "target_not_visible"}
                xs = [float(quad[i]) for i in (0, 2, 4, 6)]
                ys = [float(quad[i]) for i in (1, 3, 5, 7)]
                width = max(xs) - min(xs)
                height = max(ys) - min(ys)
                if width <= 0.5 or height <= 0.5:
                    return {"ok": False, "error": "target_not_visible"}
                cx = (min(xs) + max(xs)) / 2.0
                cy = (min(ys) + max(ys)) / 2.0

                mid_tree = await self._cdp_send(ws, 7, "Page.getFrameTree")
                mid_frame = (mid_tree.get("frameTree") or {}).get("frame") or {}
                if str(mid_frame.get("url") or "") != before_url or str(mid_frame.get("loaderId") or "") != before_loader:
                    return {"ok": False, "error": "navigation_during_action"}

                await self._cdp_send(ws, 8, "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy})
                await self._cdp_send(ws, 9, "Input.dispatchMouseEvent", {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": 1})
                await self._cdp_send(ws, 10, "Input.dispatchMouseEvent", {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": 1})

                after_tree = await self._cdp_send(ws, 11, "Page.getFrameTree")
                after_frame = (after_tree.get("frameTree") or {}).get("frame") or {}
                after_loader = str(after_frame.get("loaderId") or "")
                navigated = bool(after_loader and after_loader != before_loader)
                return {"ok": True, "navigated": navigated}

            try:
                out = self._run_cdp_session(ws_url, _do_click, timeout_s=timeout_s)
            except Exception as exc:
                return {"ok": False, "verified": False, "error": f"cdp_click_failed:{type(exc).__name__}", "mode": "cdp_input_click"}

            if not out.get("ok"):
                return {"ok": False, "verified": False, "error": out.get("error") or "click_failed", "mode": "cdp_input_click"}

            new_gen = self._bump_doc_generation(clean_id) if out.get("navigated") else self._get_doc_generation(clean_id)
            return {
                "ok": True,
                "verified": True,
                "mode": "cdp_input_click",
                "tab_id": clean_id,
                "identifier": ident,
                "navigated": bool(out.get("navigated")),
                "document_generation": new_gen,
                "error": None,
            }
        finally:
            tab_lock.release()

    def type_tab_verified(
        self,
        tab_id: str,
        *,
        session_id: str,
        expected_origin: str,
        expected_generation: int,
        identifier: str,
        text: str,
        role: str = "textbox",
        label: str = "",
        input_type: str = "",
        discovered_at: Optional[float] = None,
        max_age_s: float = 10.0,
        timeout_s: float = 5.0,
    ) -> dict:
        """
        Enters non-sensitive text into an exact verified DOM field using CDP
        DOM.focus + Input.insertText, and verifies live AX value without logging
        or returning the text payload. Never submits forms.
        """
        from core.control.browser_safety import VerifiedBrowserTarget, is_sensitive_form_field

        if not text or len(text) > 1000:
            return {"ok": False, "verified": False, "error": "invalid_text_length", "mode": "cdp_input_type"}

        clean_id = (tab_id or "").strip()
        ident = (identifier or "").strip()
        if not clean_id or not ident:
            return {"ok": False, "verified": False, "error": "target_identity_insufficient", "mode": "cdp_input_type"}
        if not _VALID_TAB_ID_RE.match(clean_id):
            return {"ok": False, "verified": False, "error": "invalid_tab_id", "mode": "cdp_input_type"}
        if not _VALID_ELEMENT_ID_RE.match(ident):
            return {"ok": False, "verified": False, "error": "invalid_element_identifier", "mode": "cdp_input_type"}
        if is_sensitive_form_field(f"{label} {ident}", input_type):
            return {"ok": False, "verified": False, "error": "sensitive_field_blocked", "mode": "cdp_input_type"}
        if not self._is_alive():
            return {"ok": False, "verified": False, "error": "browser_not_running", "mode": "cdp_input_type"}

        vt = VerifiedBrowserTarget(
            session_id=str(session_id or ""),
            tab_id=clean_id,
            origin=str(expected_origin or ""),
            role=str(role or "textbox").strip().lower(),
            label=str(label or ""),
            identifier=ident,
            document_generation=int(expected_generation),
            discovered_at=time.monotonic() if discovered_at is None else float(discovered_at),
        )
        ok_vt, vt_err = vt.is_valid_for(
            expected_session=str(session_id or ""),
            expected_tab=clean_id,
            expected_origin=str(expected_origin or ""),
            expected_generation=self._get_doc_generation(clean_id),
            now_monotonic=time.monotonic(),
            max_age_s=max_age_s,
        )
        if not ok_vt:
            return {"ok": False, "verified": False, "error": vt_err, "mode": "cdp_input_type"}

        tab_lock = self._get_tab_lock(clean_id)
        if not tab_lock.acquire(timeout=min(2.0, timeout_s)):
            return {"ok": False, "verified": False, "error": "tab_mutation_in_progress", "mode": "cdp_input_type"}

        try:
            pages, err = self._fetch_raw_page_targets(timeout_s=min(3.0, timeout_s))
            if err is not None or pages is None:
                return {"ok": False, "verified": False, "error": err or "cdp_list_failed", "mode": "cdp_input_type"}
            target = next((t for t in pages if str(t.get("id") or "").strip() == clean_id), None)
            if target is None:
                return {"ok": False, "verified": False, "error": "tab_not_found", "mode": "cdp_input_type"}
            ws_url = str(target.get("webSocketDebuggerUrl") or "")
            if not self._is_valid_loopback_ws_url(ws_url):
                return {"ok": False, "verified": False, "error": "invalid_cdp_ws_url", "mode": "cdp_input_type"}

            norm_expected_origin = expected_origin.rstrip("/").lower()

            async def _do_type(ws: Any) -> Dict[str, Any]:
                before_tree = await self._cdp_send(ws, 1, "Page.getFrameTree")
                before_frame = (before_tree.get("frameTree") or {}).get("frame") or {}
                before_url = str(before_frame.get("url") or "")
                before_loader = str(before_frame.get("loaderId") or "")
                bp = urlparse(before_url)
                before_origin = f"{bp.scheme}://{bp.netloc}".rstrip("/").lower() if bp.scheme and bp.netloc else ""
                if before_origin != norm_expected_origin:
                    return {"ok": False, "error": "origin_mismatch"}

                doc = await self._cdp_send(ws, 2, "DOM.getDocument", {"depth": 1, "pierce": False})
                root_id = int((doc.get("root") or {}).get("nodeId") or 0)
                if root_id <= 0:
                    return {"ok": False, "error": "dom_unavailable"}

                q = await self._cdp_send(ws, 3, "DOM.querySelectorAll", {"nodeId": root_id, "selector": f'[id="{ident}"]'})
                node_ids = q.get("nodeIds") or []
                if len(node_ids) == 0:
                    return {"ok": False, "error": "target_not_found"}
                if len(node_ids) > 1:
                    return {"ok": False, "error": "target_ambiguous"}
                node_id = int(node_ids[0])

                desc = await self._cdp_send(ws, 4, "DOM.describeNode", {"nodeId": node_id, "depth": 1})
                node = desc.get("node") or {}
                tag = str(node.get("nodeName") or "").upper()
                attrs = _extract_dom_attrs(node)
                if attrs.get("id") != ident:
                    return {"ok": False, "error": "target_identity_mismatch"}
                if tag not in _ALLOWED_TYPE_TAGS:
                    return {"ok": False, "error": "unsupported_element_tag"}
                dom_type = attrs.get("type", "").lower()
                if tag == "INPUT" and dom_type not in _ALLOWED_TYPE_INPUT_TYPES:
                    return {"ok": False, "error": "sensitive_field_blocked" if dom_type in ("password", "hidden") else "unsupported_input_type"}
                if is_sensitive_form_field(f"{attrs.get('aria-label', '')} {attrs.get('placeholder', '')} {attrs.get('name', '')} {ident}", dom_type):
                    return {"ok": False, "error": "sensitive_field_blocked"}
                if "disabled" in attrs or "readonly" in attrs or attrs.get("aria-disabled", "").lower() == "true":
                    return {"ok": False, "error": "target_disabled"}
                if label:
                    node_label = (attrs.get("aria-label") or attrs.get("placeholder") or attrs.get("name") or "").strip()
                    if node_label and label.strip().lower() not in node_label.lower():
                        return {"ok": False, "error": "label_mismatch"}

                try:
                    box = await self._cdp_send(ws, 5, "DOM.getBoxModel", {"nodeId": node_id})
                except Exception:
                    return {"ok": False, "error": "target_not_visible"}
                quad = (box.get("model") or {}).get("content") or []
                if len(quad) < 8:
                    return {"ok": False, "error": "target_not_visible"}

                await self._cdp_send(ws, 6, "DOM.focus", {"nodeId": node_id})

                mid_tree = await self._cdp_send(ws, 7, "Page.getFrameTree")
                mid_frame = (mid_tree.get("frameTree") or {}).get("frame") or {}
                if str(mid_frame.get("url") or "") != before_url or str(mid_frame.get("loaderId") or "") != before_loader:
                    return {"ok": False, "error": "navigation_during_action"}

                await self._cdp_send(ws, 8, "Input.insertText", {"text": text})

                # Read back via Accessibility domain (no Runtime.evaluate, never expose value)
                value_verified = False
                try:
                    ax_res = await self._cdp_send(ws, 9, "Accessibility.getPartialAXTree", {"nodeId": node_id, "fetchRelatives": False})
                    for ax_node in ax_res.get("nodes") or []:
                        val_obj = ax_node.get("value")
                        if isinstance(val_obj, dict) and str(val_obj.get("value") or "") == text:
                            value_verified = True
                            break
                except Exception:
                    value_verified = False

                return {"ok": True, "value_verified": value_verified}

            try:
                out = self._run_cdp_session(ws_url, _do_type, timeout_s=timeout_s)
            except Exception as exc:
                return {"ok": False, "verified": False, "error": f"cdp_type_failed:{type(exc).__name__}", "mode": "cdp_input_type"}

            if not out.get("ok"):
                return {"ok": False, "verified": False, "error": out.get("error") or "type_failed", "mode": "cdp_input_type"}

            return {
                "ok": True,
                "verified": bool(out.get("value_verified")),
                "mode": "cdp_input_type",
                "tab_id": clean_id,
                "identifier": ident,
                "typed_length": len(text),
                "document_generation": self._get_doc_generation(clean_id),
                "error": None,
            }
        finally:
            tab_lock.release()

    def stop(self) -> None:
        self._cdp_stop.set()
        self.proxy.revoke_credentials()
        if self._cdp_thread is not None:
            self._cdp_thread.join(timeout=2.0)
            self._cdp_thread = None
        if self._proc is not None:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=1.0)
            self._proc = None
        self.debug_port = None
        if self._user_data_dir:
            profile_dir = Path(self._user_data_dir)
            # Chrome helper subprocesses may briefly hold files after parent exit on macOS.
            deadline = time.monotonic() + 3.0
            while profile_dir.exists() and time.monotonic() < deadline:
                try:
                    shutil.rmtree(profile_dir)
                except OSError:
                    time.sleep(0.1)
            if profile_dir.exists():
                shutil.rmtree(profile_dir, ignore_errors=True)
            self._user_data_dir = None


_shared_browser_lock = threading.Lock()
_shared_browser_manager: Optional[ManagedChromeBrowser] = None


def get_shared_browser_manager() -> ManagedChromeBrowser:
    """
    Returns the single lazy process-wide ManagedChromeBrowser instance.
    Does NOT start Chrome or bind a proxy port until `start()` is explicitly called.
    """
    global _shared_browser_manager
    with _shared_browser_lock:
        if _shared_browser_manager is None:
            _shared_browser_manager = ManagedChromeBrowser(proxy=PinnedBrowserProxy())
        return _shared_browser_manager


def shutdown_shared_browser_manager() -> None:
    """Idempotently stops the shared managed Chrome instance and its proxy."""
    global _shared_browser_manager
    with _shared_browser_lock:
        mgr = _shared_browser_manager
    if mgr is not None:
        try:
            mgr.stop()
        finally:
            try:
                mgr.proxy.stop()
            except Exception:
                pass
