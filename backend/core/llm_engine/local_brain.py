import logging
import re
from typing import Dict, Any, List

logger = logging.getLogger("MAX_BRAIN")

class MaxBrain:
    """
    MAX BRAIN: Specialized Neural Engine for fast Local OS Operations.
    Replaces Ollama for command execution.
    """
    def __init__(self):
        self.name = "MAX_BRAIN_V1"
        logger.info(f"🧠 Max Brain ({self.name}): Online & Ready.")

    async def classify_intent(self, text: str) -> str:
        """
        Fast, word-boundary regex intent classification.
        Much faster than an LLM call and avoids substring false positives (e.g. 'tarun' matching 'run').
        """
        text = text.lower().strip()

        # Messaging / chat workflows (must run BEFORE OPEN_APP so WhatsApp/chat commands never launch bogus apps)
        _wa_re = r"(?:whatsapp|whstapp|whatapp|whatsap|watsapp|watsap|whastapp|whatspp|messages|imessage|slack|discord|telegram)"
        if re.search(
            r"\b(?:send\s+(?:a\s+|another\s+)?(?:message|msg|text)|message|text|whatsapp|whstapp|whatapp|whatsap|watsapp|dm)\s+(?:to\s+)?[a-z0-9]"
            r"|\bsend\s+.+?\s+to\s+[a-z0-9]"
            + rf"|\b(?:search|find|open)\s+.+?\s+(?:in|on)\s+{_wa_re}\b"
            + rf"|\bopen\s+{_wa_re}\s+.+",
            text,
        ) and not re.match(rf"^\s*(?:open|launch|start)\s+{_wa_re}\s*$", text) and "printer" not in text:
            return "SEND_MESSAGE"

        # Direct screenshot command
        if re.search(r"\b(?:take|capture)\s+(?:a\s+)?screen\s*shot\b|\bscreen\s*shot\b", text):
            return "TAKE_SCREENSHOT"

        # Camera questions / visual inspection (must run BEFORE CAMERA_CONTROL so "what can you see in camera" never turns camera off!)
        if re.search(
            r"\b(?:what|who|how many|is there|can (?:you|u) (?:see|access|read|check|scan|identify)|describe|tell me|read|scan|identify|explain)\b.*\b(?:camera|webcam|holding|showing|object|this|qr|barcode|hand|face|in front of me|looking at)\b"
            r"|\b(?:what (?:can|do) (?:you|u) see|what am i (?:holding|doing|showing)|what is this|read this|scan this|look at (?:this|me|the camera)|check (?:the )?camera)\b",
            text,
        ):
            return "CAMERA_QUERY"

        # System / OS Commands (word boundaries prevent substring false positives)
        if re.search(r"\b(?:turn|switch|toggle|open|close|start|stop|enable|disable|activate|deactivate)\b.*\b(camera|vision|webcam)\b|\b(camera|webcam)\s+(on|off|start|stop|enable|disable)\b", text):
            return "CAMERA_CONTROL"
        if re.search(r"\b(open|launch|start)\b", text):
            return "OPEN_APP"
        if re.search(r"\b(close|quit|exit|kill)\b", text):
            return "CLOSE_APP"
        if re.search(r"\b(search|google|find)\b", text):
            return "WEB_SEARCH"
        if re.search(r"\b(generate image|create image|draw|paint|make a picture)\b", text):
            return "GENERATE_IMAGE"
        if re.search(r"\b(presentation|slides|pptx|powerpoint|deck)\b", text):
            return "CREATE_PRESENTATION"
        if re.search(r"\b(predict|prediction|what next|user stats)\b", text):
            return "ML_PREDICTION"
        if re.search(r"\b(disable analytics|stop tracking|opt out|no ml)\b", text):
            return "DISABLE_ANALYTICS"
        if re.search(r"\b(diagnose|system health|status report|self check)\b", text):
            return "SYSTEM_DIAGNOSIS"

        # Fallback to Reasoning if no direct command found
        return "GENERAL_REASONING"

    async def execute_command(self, intent: str, text: str) -> Dict[str, Any]:
        """
        Extracts parameters for the command instantly.
        """
        raw = text.strip()
        text = raw.lower()

        if intent == "SEND_MESSAGE":
            app_name = "WhatsApp"
            contact = ""
            message = ""
            _app_pat = r"(whatsapp|whstapp|whatapp|whatsap|watsapp|watsap|whastapp|whatspp|messages|imessage|slack|discord|telegram|mail)"
            _app_map = {
                "whatsapp": "WhatsApp",
                "whstapp": "WhatsApp",
                "whatapp": "WhatsApp",
                "whatsap": "WhatsApp",
                "watsapp": "WhatsApp",
                "watsap": "WhatsApp",
                "whastapp": "WhatsApp",
                "whatspp": "WhatsApp",
                "messages": "Messages",
                "imessage": "Messages",
                "slack": "Slack",
                "discord": "Discord",
                "telegram": "Telegram",
                "mail": "Mail",
            }

            head = raw

            # 1. Extract optional app: "... on/in whatsapp" / "... on/in messages" / "... on/in slack"
            app_match = re.search(rf"\s+(?:on|in)\s+{_app_pat}\b", head, re.I)
            if app_match:
                app_name = _app_map.get(app_match.group(1).lower(), app_match.group(1).title())
                head = (head[:app_match.start()] + head[app_match.end():]).strip()

            # 1b. "open whatsapp [open|search|find|message] <contact> [chat] [and send ...]"
            wa_prefix = re.match(
                rf"^(?:open|launch)\s+{_app_pat}\s+(?:(?:open|search(?:\s+for)?|find|chat(?:\s+with)?|message|text)\s+)*(.+)$",
                head,
                re.I,
            )
            if wa_prefix:
                app_name = _app_map.get(wa_prefix.group(1).lower(), wa_prefix.group(1).title())
                head = "message " + wa_prefix.group(2).strip()

            # 1c. "... and send [a] [message|msg|text] [as|saying|that] <msg>"
            and_send = re.search(
                r"\s+(?:and\s+)?send\s+(?:a\s+|the\s+)?(?:(?:message|msg|text)\s+)?(?:as|saying|that|:)\s*(.+)$"
                r"|\s+and\s+send\s+(.+)$",
                head,
                re.I,
            )
            if and_send:
                message = (and_send.group(1) or and_send.group(2) or "").strip()
                head = head[:and_send.start()].strip()

            # 2. Pattern A: "send/message/text <message> to <contact>"
            #    (e.g. "message how are to kruthik", "send hello to tarun")
            msg_to_contact = re.match(
                r"^(?:send\s+(?:a\s+)?(?:message|msg|text)\s+)?(?:message|text|send|whatsapp|dm)\s+(.+?)\s+to\s+([a-zA-Z0-9 ._-]{1,40})\s*$",
                head,
                re.I,
            )
            if msg_to_contact and not re.match(r"^(?:a\s+)?(?:message|msg|text)$", msg_to_contact.group(1).strip(), re.I):
                if not message:
                    message = msg_to_contact.group(1).strip()
                contact = msg_to_contact.group(2).strip().strip(".,!?")
                return {"contact": contact, "app_name": app_name, "message": message}

            # 3. Pattern B: Extract optional message body: "saying <msg>", "that <msg>", "as <msg>", ": <msg>"
            if not message:
                body_match = re.search(r"\s+(?:saying|that|with\s+message|with\s+text|as)\s+(.+)$|:\s*(.+)$", head, re.I)
                if body_match:
                    message = (body_match.group(1) or body_match.group(2) or "").strip()
                    head = head[:body_match.start()].strip()

            # 4. Pattern C: "send a message to <contact>" / "search <contact>" / "open <contact> chat"
            contact_match = re.search(
                r"(?:send\s+(?:a\s+|another\s+)?(?:message|msg|text)\s+to|search(?:\s+for)?|find|open|message|text|whatsapp|whstapp|whatapp|whatsap|watsapp|dm)\s+(.+)$",
                head,
                re.I,
            )
            if contact_match:
                contact = contact_match.group(1).strip().strip(".,!?")
                contact = re.sub(r"^(?:(?:open|search(?:\s+for)?|find|chat(?:\s+with)?)\s+)+", "", contact, flags=re.I)
                contact = re.sub(r"(?:'s)?\s+chat\s*$", "", contact, flags=re.I).strip()

            return {"contact": contact, "app_name": app_name, "message": message}

        if intent == "CAMERA_QUERY":
            return {"question": raw}

        if intent == "CAMERA_CONTROL":
            if re.search(r"\b(on|enable|start|activate|open)\b", text):
                return {"action": "on"}
            return {"action": "off"}

        if intent == "OPEN_APP":
            app = re.sub(r"^\s*(?:please\s+)?(?:open|launch|start)\s+", "", text, flags=re.I).strip()
            return {"app_name": app}

        if intent == "CLOSE_APP":
            app = re.sub(r"^\s*(?:please\s+)?(?:close|quit|exit|kill)\s+", "", raw, flags=re.I).strip().strip(".,!?")
            return {"app_name": app}

        if intent == "GENERATE_IMAGE":
             # Simple heuristic prompt extraction
             prompt = text
             for prefix in ["generate image of", "create image of", "draw a", "make a picture of", "paint", "draw"]:
                 if prefix in text:
                     prompt = text.split(prefix)[-1].strip()
             return {"prompt": prompt}

        if intent == "CREATE_PRESENTATION":
             topic = text
             for prefix in ["presentation on", "slides about", "deck for", "presentation about"]:
                 if prefix in text:
                     topic = text.split(prefix)[-1].strip()
             return {"topic": topic}

        return {}
