import webbrowser
import logging
import urllib.parse
from typing import Dict, Any
from core.agent_bus import AgentBus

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
        if not url: return
        
        # Ensure url has protocol
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
            
        logger.info(f"🌐 Browser: Opening URL -> {url}")
        webbrowser.open(url)
        
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": f"Redirecting to {url}, Sir.",
            "request_id": payload.get("request_id")
        })

    def handle_search(self, payload: Dict[str, Any]):
        query = payload.get("query")
        if not query: return
        
        search_url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
        logger.info(f"🔍 Browser: Searching for -> {query}")
        webbrowser.open(search_url)
        
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": f"Searching for '{query}' in your browser, Sir.",
            "request_id": payload.get("request_id")
        })
