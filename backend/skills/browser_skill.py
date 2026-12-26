import webbrowser
import logging
import urllib.parse
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager

logger = logging.getLogger("BROWSER_SKILL")

class BrowserSkill:
    """
    MAX OS v3.0 Browser Skill
    Responsibility: Web navigation and search.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("OPEN_URL", self.handle_open_url)
        self.bus.subscribe("BROWSER_SEARCH", self.handle_search)

    def handle_open_url(self, payload: Dict[str, Any]):
        url = payload.get("url")
        if not url:
            return
        raw_url = str(url).strip()
        parsed = urllib.parse.urlparse(raw_url)
        if not parsed.scheme:
            raw_url = "https://" + raw_url
            parsed = urllib.parse.urlparse(raw_url)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            logger.warning("BrowserSkill: Rejected unsafe URL scheme '%s'.", parsed.scheme)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Only http and https URLs are permitted, Sir.",
                "error": "invalid_url_scheme",
                "request_id": payload.get("request_id")
            })
            return

        perm = permission_manager.check(
            PermissionAction(
                tool_id="browser_skill",
                action="open_url",
                risk_level=RiskLevel.LOW,
                target=raw_url,
                session_id=str(payload.get("session_id") or ""),
            )
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Opening external URLs is blocked by permission policy.",
                "error": "permission_denied",
                "request_id": payload.get("request_id"),
            })
            return

        logger.info("Browser: Opening URL -> %s", raw_url)
        webbrowser.open(raw_url)

        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": f"Redirecting to {raw_url}, Sir.",
            "request_id": payload.get("request_id")
        })

    def handle_search(self, payload: Dict[str, Any]):
        query = payload.get("query")
        if not query: return

        perm = permission_manager.check(
            PermissionAction(
                tool_id="browser_skill",
                action="search",
                risk_level=RiskLevel.LOW,
                target=str(query)[:120],
                session_id=str(payload.get("session_id") or ""),
            )
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Browser search is blocked by permission policy.",
                "error": "permission_denied",
                "request_id": payload.get("request_id"),
            })
            return
        
        search_url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
        logger.info(f"🔍 Browser: Searching for -> {query}")
        webbrowser.open(search_url)
        
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": f"Searching for '{query}' in your browser, Sir.",
            "request_id": payload.get("request_id")
        })
