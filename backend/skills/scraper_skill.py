import requests
from bs4 import BeautifulSoup
import logging
from typing import Dict, Any
from core.agent_bus import AgentBus

from core.capabilities import capability_manager

logger = logging.getLogger("SCRAPER_SKILL")

class ScraperSkill:
    """
    MAX OS v4.0 Scraper Skill
    Responsibility: Extract data from websites.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("SCRAPE_WEBSITE", self.handle_scrape)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "scrape_website",
            "Extracts and cleans all text content from a given URL.",
            {"url": "The website address to scrape"},
            "SCRAPE_WEBSITE"
        )

    def handle_scrape(self, payload: Dict[str, Any]):
        url = payload.get("url")
        if not url: return

        request_id = payload.get("request_id")
        logger.info(f"🕸️ Scraper: Scraping {url}")

        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
            }
            response = requests.get(url, headers=headers, timeout=10)
            response.raise_for_status()

            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Remove script and style elements
            for script in soup(["script", "style"]):
                script.decompose()

            # Get text
            text = soup.get_text(separator=' ')
            
            # Clean up whitespace
            lines = (line.strip() for line in text.splitlines())
            chunks = (phrase.strip() for line in lines for phrase in line.split("  "))
            clean_text = '\n'.join(chunk for chunk in chunks if chunk)

            # Limit text size to avoid overloading LLM
            summary = clean_text[:5000] + ("..." if len(clean_text) > 5000 else "")

            logger.info(f"✅ Scraper: Successfully extracted {len(clean_text)} characters.")
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I've extracted the data from {url}. Here's a preview:\n\n{summary}",
                "data": {
                    "url": url,
                    "full_text": clean_text,
                    "title": soup.title.string if soup.title else "No Title"
                },
                "request_id": request_id
            })

        except Exception as e:
            logger.error(f"❌ Scraper Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I'm sorry, I couldn't scrape {url}. Error: {str(e)}",
                "request_id": request_id
            })
