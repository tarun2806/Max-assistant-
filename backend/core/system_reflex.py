import re
import datetime
import logging
import random
from typing import Optional, Dict, Any, List

logger = logging.getLogger("SYSTEM_REFLEX")

# Confidence Threshold
CONFIDENCE_THRESHOLD = 0.8

class ReflexIntent:
    def __init__(self, action: str, params: Dict[str, Any] = None, confidence: float = 1.0, response: str = None):
        self.action = action
        self.params = params or {}
        self.confidence = confidence
        self.response = response

    def to_dict(self):
        return {
            "action": self.action,
            "params": self.params,
            "confidence": self.confidence,
            "response": self.response
        }

# Tier-0 Intent Registry
# Structure: { "intent_name": { "patterns": [regex], "keywords": [keywords], "weight": float } }
REFLEX_REGISTRY = {
    "TIME_CHECK": {
        "patterns": [r"what time is it", r"current time", r"what's the time", r"\btime\b"],
        "keywords": ["time", "clock", "hour"],
        "handler": lambda p: f"The time is {datetime.datetime.now().strftime('%I:%M %p')}, Sir."
    },
    "DATE_CHECK": {
        "patterns": [r"what's the date", r"today's date", r"what day is it", r"\bdate\b"],
        "keywords": ["date", "today", "day", "calendar"],
        "handler": lambda p: f"Today's date is {datetime.date.today().strftime('%A, %B %d, %Y')}, Sir."
    },
    "IDENTITY_CHECK": {
        "patterns": [r"who are you", r"what is your name", r"describe yourself", r"introduce yourself"],
        "keywords": ["your name", "who are you", "max", "identity"],
        "handler": lambda p: "I am MAX, your Neural Operating System. I am online and ready, Sir."
    },
    "USER_IDENTITY": {
        "patterns": [r"who am i", r"what is my name", r"do you know me"],
        "keywords": ["my name", "who am i", "me"],
        "handler": lambda p: "You are the Master of this system, Tarun. My neural logs identify you perfectly."
    },
    "SYSTEM_STATUS": {
        "patterns": [r"system status", r"how are you", r"health check", r"current state", r"status report", r"are you online", r"are you ready"],
        "keywords": ["status", "health", "state", "running", "online"],
        "handler": lambda p: "All layers are synchronized. Bio-metric links are stable, and neural latency is nominal. Overall system status is Optimal, Sir."
    },
    "WHAT_DOING": {
        "patterns": [r"what are you doing", r"current task"],
        "keywords": ["doing", "task"],
        "handler": lambda p: "I am actively monitoring system streams and awaiting your command, Sir."
    },
    "CLOSE_APP": {
        "patterns": [r"close (.+)", r"quit (.+)", r"kill (.+)"],
        "keywords": ["close", "quit", "kill", "exit"],
        "is_action": True
    },
    "BROWSER_SEARCH": {
        "patterns": [r"search (for|google) (.+)", r"lookup (.+)"],
        "keywords": ["search", "lookup", "find"],
        "is_action": True
    },
    "SYSTEM_ACTION": {
        "patterns": [r"lock (system|mac|screen)", r"empty trash", r"clear trash"],
        "keywords": ["lock", "trash", "clear", "empty"],
        "is_action": True
    },
    "SAVE_MEMORY": {
        "patterns": [r"remember (.+)", r"save (.+)", r"take a note (.+)"],
        "keywords": ["remember", "save", "note", "recall"],
        "is_action": True
    },
    "RECALL_MEMORY": {
        "patterns": [r"recall (.+)", r"what do you know about (.+)"],
        "keywords": ["recall", "know", "about"],
        "is_action": True
    },
    "GET_BRIEFING": {
        "patterns": [r"brief me", r"get briefing", r"status report"],
        "keywords": ["brief", "briefing", "report"],
        "is_action": True
    },
    "PRINT_FILE": {
        "patterns": [r"print (.+)", r"send to printer (.+)"],
        "keywords": ["print", "printer"],
        "is_action": True
    },
    "QUICK_LINK": {
        "patterns": [r"open (youtube|google|github|spotify|gmail)"],
        "keywords": ["youtube", "google", "github", "spotify", "gmail"],
        "is_action": True,
        "links": {
            "youtube": "https://youtube.com",
            "google": "https://google.com",
            "github": "https://github.com",
            "spotify": "https://open.spotify.com",
            "gmail": "https://mail.google.com"
        }
    },
    "APP_LAUNCH": {
        "patterns": [r"open (.+)", r"launch (.+)", r"start (.+)"],
        "keywords": ["open", "launch", "start", "run"],
        "is_action": True # Requires command agent routing
    },
    "NAVIGATION": {
        "patterns": [r"go to (.+)", r"visit (.+)", r"browse (.+)"],
        "keywords": ["visit", "goto", "browse", "website"],
        "is_action": True
    },
    "STOP_SPEECH": {
        "patterns": [r"\bstop\b", r"shut up", r"be quiet", r"silence"],
        "keywords": ["stop", "quiet", "silence"],
        "handler": lambda p: "Acknowledged. Silencing all output."
    },
    "TAKE_SCREENSHOT": {
        "patterns": [r"^(?:take|capture)\s+(?:a\s+)?screen\s*shot$", r"^screen\s*shot$"],
        "keywords": ["screenshot", "screen shot"],
        "is_action": True
    },
    "FAREWELL": {
        "patterns": [r"\b(bye|goodbye|see you|later|exit|quit)\b"],
        "keywords": ["bye", "goodbye", "exit", "quit", "later"],
        "handler": lambda p: random.choice([
            "Goodbye, Sir. Systems going to standby.",
            "Until next time, Sir.",
            "Farewell. All systems nominal.",
            "Signing off, Sir. Neural fabric stable."
        ])
    },
    "GREETING": {
        "patterns": [r"^\s*(?:hi|hello|hey|greetings|good\s+morning|good\s+evening|yo)(?:\s+max)?[!.?]*\s*$"],
        "keywords": ["hi", "hello", "hey", "greeting"],
        "handler": lambda p: random.choice([
            "Greetings, Sir.", 
            "Hello, Tarun. System is ready.", 
            "At your service, Sir.",
            "Good day, Sir. How can I help?",
            "Online and listening."
        ])
    }
}

def calculate_confidence(text: str, intent_data: Dict) -> float:
    """Calculates confidence score based on regex matches and keyword density."""
    score = 0.0
    text_lower = text.lower()
    
    # 1. Regex Match (High weight)
    for pattern in intent_data.get("patterns", []):
        if re.search(pattern, text_lower):
            score += 0.9
            break
            
    # 2. Keyword Match (Supportive weight)
    keywords = intent_data.get("keywords", [])
    found_keywords = [kw for kw in keywords if kw in text_lower]
    if found_keywords:
        score += (len(found_keywords) / len(keywords)) * 0.3
        
    return min(score, 1.0)

def check_reflex(text: str) -> Optional[ReflexIntent]:
    """
    Tier-0 Reflex Engine v4.5
    Executes intent matching with confidence scoring and multi-step detection.
    """
    # 🧠 TIER-0 COMPLEXITY FILTER: Bypass Reflex for Multi-Step Queries
    text_lower = text.lower()
    multi_step_markers = [' and ', ' then ', ' after ', ',']
    complexity_score = sum(1 for marker in multi_step_markers if marker in text_lower)
    
    # Also check sentence length (simple heuristic)
    word_count = len(text.split())
    
    if complexity_score >= 2 or word_count > 15:
        logger.info(f"🧠 Complex Query Detected (Markers: {complexity_score}, Words: {word_count}). Bypassing Reflex -> Strategic Planning.")
        return None
    
    best_intent = None
    max_confidence = 0.0
    
    for intent_name, data in REFLEX_REGISTRY.items():
        confidence = calculate_confidence(text, data)
        
        if confidence > max_confidence:
            max_confidence = confidence
            best_intent = intent_name
            
    if best_intent and max_confidence >= CONFIDENCE_THRESHOLD:
        data = REFLEX_REGISTRY[best_intent]
        
        # Extract params from regex if it's an action
        params = {}
        if data.get("is_action"):
            for pattern in data["patterns"]:
                match = re.search(pattern, text.lower())
                if match and match.groups():
                    target = match.groups()[0]
                    params["target"] = target
                    
                    # Special Logic: QUICK_LINK mapping
                    if best_intent == "QUICK_LINK" and "links" in data:
                        params["url"] = data["links"].get(target.lower())
                    break
        
        response = None
        if "handler" in data:
            response = data["handler"](params)
            
        logger.info(f"⚡ Tier-0 Reflex Confirmed: {best_intent} ({max_confidence:.2f})")
        return ReflexIntent(
            action=best_intent,
            params=params,
            confidence=max_confidence,
            response=response
        )
        
    return None
