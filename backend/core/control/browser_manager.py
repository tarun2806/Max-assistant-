import asyncio
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import List, Optional

from core.control.browser_proxy import PinnedBrowserProxy

logger = logging.getLogger("BROWSER_MANAGER")

DEFAULT_CHROME_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)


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
        self.debug_port: Optional[int] = None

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
            "--proxy-bypass-list=",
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
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and not self._cdp_stop.is_set():
            try:
                with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=1.0) as resp:
                    targets = json.loads(resp.read().decode("utf-8"))
                for t in targets:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        return t["webSocketDebuggerUrl"]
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
