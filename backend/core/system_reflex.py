import re
import datetime
import logging
import random
from typing import Optional, Dict, Any, List, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger("SYSTEM_REFLEX")

# Deterministic offline location/alias -> IANA timezone mapping (no LLM guessing)
_LOCATION_TIMEZONES: Dict[str, Tuple[str, str]] = {
    "japan": ("Asia/Tokyo", "Japan"),
    "tokyo": ("Asia/Tokyo", "Tokyo"),
    "osaka": ("Asia/Tokyo", "Osaka"),
    "jst": ("Asia/Tokyo", "Japan"),
    "india": ("Asia/Kolkata", "India"),
    "ist": ("Asia/Kolkata", "India"),
    "mumbai": ("Asia/Kolkata", "Mumbai"),
    "delhi": ("Asia/Kolkata", "New Delhi"),
    "new delhi": ("Asia/Kolkata", "New Delhi"),
    "bangalore": ("Asia/Kolkata", "Bengaluru"),
    "bengaluru": ("Asia/Kolkata", "Bengaluru"),
    "chennai": ("Asia/Kolkata", "Chennai"),
    "kolkata": ("Asia/Kolkata", "Kolkata"),
    "hyderabad": ("Asia/Kolkata", "Hyderabad"),
    "finland": ("Europe/Helsinki", "Finland"),
    "helsinki": ("Europe/Helsinki", "Helsinki"),
    "sweden": ("Europe/Stockholm", "Sweden"),
    "stockholm": ("Europe/Stockholm", "Stockholm"),
    "norway": ("Europe/Oslo", "Norway"),
    "oslo": ("Europe/Oslo", "Oslo"),
    "uk": ("Europe/London", "United Kingdom"),
    "united kingdom": ("Europe/London", "United Kingdom"),
    "england": ("Europe/London", "England"),
    "britain": ("Europe/London", "United Kingdom"),
    "london": ("Europe/London", "London"),
    "gmt": ("Europe/London", "London"),
    "bst": ("Europe/London", "London"),
    "new york": ("America/New_York", "New York"),
    "nyc": ("America/New_York", "New York"),
    "miami": ("America/New_York", "Miami"),
    "boston": ("America/New_York", "Boston"),
    "atlanta": ("America/New_York", "Atlanta"),
    "washington": ("America/New_York", "Washington, D.C."),
    "est": ("America/New_York", "US Eastern"),
    "edt": ("America/New_York", "US Eastern"),
    "chicago": ("America/Chicago", "Chicago"),
    "dallas": ("America/Chicago", "Dallas"),
    "houston": ("America/Chicago", "Houston"),
    "texas": ("America/Chicago", "Texas"),
    "cst": ("America/Chicago", "US Central"),
    "denver": ("America/Denver", "Denver"),
    "colorado": ("America/Denver", "Colorado"),
    "mst": ("America/Denver", "US Mountain"),
    "mdt": ("America/Denver", "US Mountain"),
    "los angeles": ("America/Los_Angeles", "Los Angeles"),
    "san francisco": ("America/Los_Angeles", "San Francisco"),
    "seattle": ("America/Los_Angeles", "Seattle"),
    "california": ("America/Los_Angeles", "California"),
    "pst": ("America/Los_Angeles", "US Pacific"),
    "pdt": ("America/Los_Angeles", "US Pacific"),
    "canada": ("America/Toronto", "Toronto"),
    "toronto": ("America/Toronto", "Toronto"),
    "vancouver": ("America/Vancouver", "Vancouver"),
    "germany": ("Europe/Berlin", "Germany"),
    "berlin": ("Europe/Berlin", "Berlin"),
    "france": ("Europe/Paris", "France"),
    "paris": ("Europe/Paris", "Paris"),
    "italy": ("Europe/Rome", "Italy"),
    "rome": ("Europe/Rome", "Rome"),
    "spain": ("Europe/Madrid", "Spain"),
    "madrid": ("Europe/Madrid", "Madrid"),
    "netherlands": ("Europe/Amsterdam", "Netherlands"),
    "amsterdam": ("Europe/Amsterdam", "Amsterdam"),
    "switzerland": ("Europe/Zurich", "Switzerland"),
    "zurich": ("Europe/Zurich", "Zurich"),
    "dubai": ("Asia/Dubai", "Dubai"),
    "uae": ("Asia/Dubai", "UAE"),
    "singapore": ("Asia/Singapore", "Singapore"),
    "thailand": ("Asia/Bangkok", "Thailand"),
    "bangkok": ("Asia/Bangkok", "Bangkok"),
    "indonesia": ("Asia/Jakarta", "Indonesia"),
    "jakarta": ("Asia/Jakarta", "Jakarta"),
    "australia": ("Australia/Sydney", "Sydney"),
    "sydney": ("Australia/Sydney", "Sydney"),
    "melbourne": ("Australia/Melbourne", "Melbourne"),
    "new zealand": ("Pacific/Auckland", "New Zealand"),
    "auckland": ("Pacific/Auckland", "Auckland"),
    "china": ("Asia/Shanghai", "China"),
    "beijing": ("Asia/Shanghai", "Beijing"),
    "shanghai": ("Asia/Shanghai", "Shanghai"),
    "korea": ("Asia/Seoul", "South Korea"),
    "south korea": ("Asia/Seoul", "South Korea"),
    "seoul": ("Asia/Seoul", "Seoul"),
    "russia": ("Europe/Moscow", "Moscow"),
    "moscow": ("Europe/Moscow", "Moscow"),
    "brazil": ("America/Sao_Paulo", "Brazil"),
    "sao paulo": ("America/Sao_Paulo", "São Paulo"),
    "utc": ("UTC", "UTC"),
}

_MULTI_ZONE_REGIONS: Dict[str, List[Tuple[str, str]]] = {
    "usa": [
        ("America/New_York", "Eastern"),
        ("America/Chicago", "Central"),
        ("America/Denver", "Mountain"),
        ("America/Los_Angeles", "Pacific"),
    ],
    "united states": [
        ("America/New_York", "Eastern"),
        ("America/Chicago", "Central"),
        ("America/Denver", "Mountain"),
        ("America/Los_Angeles", "Pacific"),
    ],
    "us": [
        ("America/New_York", "Eastern"),
        ("America/Chicago", "Central"),
        ("America/Denver", "Mountain"),
        ("America/Los_Angeles", "Pacific"),
    ],
    "america": [
        ("America/New_York", "Eastern"),
        ("America/Chicago", "Central"),
        ("America/Denver", "Mountain"),
        ("America/Los_Angeles", "Pacific"),
    ],
}

_TIME_LOCATION_RE = re.compile(
    r"\b(?:time|timme|tyme|tme)\b(?:\s+(?:is\s+it|now|currently))?\s+(?:in|at|for)\s+(?:the\s+)?([a-zA-Z][a-zA-Z0-9 _/-]{1,40})",
    re.IGNORECASE,
)
_FOLLOWUP_TIME_LOC_RE = re.compile(
    r"^\s*(?:no[,\s]+i\s+(?:meant|asked(?:\s+about)?)|i\s+(?:meant|asked(?:\s+about)?)|what\s+about|how\s+about|no[,\s]+|and)\s+(?:the\s+)?([a-zA-Z][a-zA-Z0-9 _/-]{1,40})\s*[.?!]*\s*$",
    re.IGNORECASE,
)
_CORRECTION_RE = re.compile(
    r"^\s*(?:i\s+(?:asked|meant|said)|no[,\s]+(?:i\s+meant\s+|i\s+asked(?:\s+about)?\s+)?|not\s+(?:here|local))\b",
    re.IGNORECASE,
)


def _format_utc_offset(dt: datetime.datetime) -> str:
    offset = dt.utcoffset()
    if offset is None:
        return "UTC"
    total_mins = int(offset.total_seconds() // 60)
    sign = "+" if total_mins >= 0 else "-"
    abs_mins = abs(total_mins)
    hours, mins = divmod(abs_mins, 60)
    return f"UTC{sign}{hours}" if mins == 0 else f"UTC{sign}{hours}:{mins:02d}"


def resolve_world_time(
    text: str,
    now_utc: Optional[datetime.datetime] = None,
    allow_followup: bool = False,
) -> Optional[str]:
    """
    Deterministically resolves 'time in <location>' using Python's IANA zoneinfo database.
    Also handles multi-zone regions (e.g. USA) and conversational follow-ups/corrections
    ('what about finland?', 'no, i meant japan') when allow_followup=True.
    Never silently falls back to local system time.
    """
    match = _TIME_LOCATION_RE.search(text or "")
    if not match and allow_followup:
        match = _FOLLOWUP_TIME_LOC_RE.match(text or "")
    if not match:
        return None

    raw_loc = match.group(1).strip()
    cleaned_loc = re.sub(
        r"\b(?:country|city|region|timezone|time zone|right now|currently|now|please)\b",
        "",
        raw_loc,
        flags=re.IGNORECASE,
    ).strip(" .,?!;:")
    key = re.sub(r"\s+", " ", cleaned_loc).lower()
    if not key:
        return None

    base_utc = now_utc if now_utc is not None else datetime.datetime.now(datetime.timezone.utc)
    if base_utc.tzinfo is None:
        base_utc = base_utc.replace(tzinfo=datetime.timezone.utc)

    # Multi-timezone region (e.g., USA): list major zones instead of guessing one
    if key in _MULTI_ZONE_REGIONS:
        parts = []
        for zone_id, label in _MULTI_ZONE_REGIONS[key]:
            dt = base_utc.astimezone(ZoneInfo(zone_id))
            t_str = dt.strftime("%I:%M %p").lstrip("0")
            parts.append(f"{label}: {t_str} ({dt.tzname()})")
        prefix = "My apologies, Sir. " if _CORRECTION_RE.search(text or "") else ""
        return f"{prefix}The United States spans multiple time zones — " + ", ".join(parts) + ". Let me know a specific city or state if you need one."

    tz_name: Optional[str] = None
    display_name = cleaned_loc.title()
    if key in _LOCATION_TIMEZONES:
        tz_name, display_name = _LOCATION_TIMEZONES[key]
    else:
        # Allow explicit IANA timezone names (e.g. "Asia/Tokyo")
        try:
            ZoneInfo(cleaned_loc)
            tz_name = cleaned_loc
            display_name = cleaned_loc.split("/")[-1].replace("_", " ")
        except (ZoneInfoNotFoundError, ValueError):
            tz_name = None

    if tz_name is None:
        return f"I couldn't resolve the timezone for '{cleaned_loc}', Sir. Please specify a city or IANA timezone (e.g. Asia/Tokyo, Europe/Helsinki)."

    local_dt = base_utc.astimezone(ZoneInfo(tz_name))
    time_str = local_dt.strftime("%I:%M %p").lstrip("0")
    tz_abbr = local_dt.tzname() or tz_name
    offset_str = _format_utc_offset(local_dt)

    if _CORRECTION_RE.search(text or ""):
        return f"My apologies, Sir. {display_name} is currently at {time_str} ({tz_abbr}, {offset_str})."
    return f"{display_name} is currently at {time_str}, Sir. ({tz_abbr}, {offset_str})."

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

def check_reflex(text: str, allow_world_time_followup: bool = False) -> Optional[ReflexIntent]:
    """
    Tier-0 Reflex Engine v4.5
    Executes intent matching with confidence scoring and multi-step detection.
    """
    # 🧠 TIER-0 WORLD TIME CHECK: Never hijack 'time in <location>' with local system time
    world_time_reply = resolve_world_time(text, allow_followup=allow_world_time_followup)
    if world_time_reply is not None:
        logger.info("⚡ Tier-0 Reflex Confirmed: WORLD_TIME_CHECK (1.00)")
        return ReflexIntent(
            action="TIME_CHECK",
            params={"world_time": True},
            confidence=1.0,
            response=world_time_reply,
        )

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
