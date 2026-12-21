import subprocess
import webbrowser
from typing import List, Dict, Any
from .base import Skill

class AppSkill(Skill):
    """
    MAX OS APP AGENT
    ----------------
    Controls application life-cycles and website launches.
    """
    
    @property
    def skill_name(self) -> str:
        return "app_control"

    @property
    def description(self) -> str:
        return "Launch and manage applications and websites."

    @property
    def entities(self) -> List[str]:
        return ["app_name", "url"]

    @property
    def intents(self) -> List[str]:
        return ["open_app", "close_app", "switch_app"]

    # --- APP MAPPING (Robust) ---
    APP_MAP = {
        "chrome": "Google Chrome",
        "browser": "Google Chrome",
        "safari": "Safari",
        "whatsapp": "WhatsApp",
        "code": "Visual Studio Code",
        "vs code": "Visual Studio Code",
        "vsc": "Visual Studio Code",
        "finder": "Finder",
        "files": "Finder",
        "terminal": "Terminal",
        "iterm": "iTerm",
        "spotify": "Spotify",
        "slack": "Slack",
        "discord": "Discord",
        "notes": "Notes",
        "reminders": "Reminders",
        "calendar": "Calendar",
        "excel": "Microsoft Excel",
        "word": "Microsoft Word",
        "powerpoint": "Microsoft PowerPoint"
    }

    SITE_MAP = {
        "google": "https://google.com",
        "youtube": "https://youtube.com",
        "gmail": "https://mail.google.com",
        "github": "https://github.com",
        "reddit": "https://reddit.com",
        "chatgpt": "https://chatgpt.com",
        "claude": "https://claude.ai",
        "notion": "https://notion.so"
    }

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        app_query = entities.get("app_name", "").lower().strip()
        if not app_query:
            return "Which app should I handle?"

        # Normalize app name
        app_name = self.APP_MAP.get(app_query, app_query)

        if intent == "open_app":
            # Check Site Map first
            if app_query in self.SITE_MAP:
                url = self.SITE_MAP[app_query]
                webbrowser.open(url)
                return f"Opening {app_query.capitalize()} in your browser."

            # Try to open as local app
            try:
                # Use 'open' command on Mac
                cmd = ["open", "-a", app_name]
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"Neural link established. Launching {app_name}."
            except Exception as e:
                return f"Unable to launch {app_query}. Is it installed?"

        elif intent == "close_app":
            try:
                # Use AppleScript for graceful quit
                script = f'tell application "{app_name}" to quit'
                subprocess.run(["osascript", "-e", script], check=True, capture_output=True)
                return f"{app_name} has been terminated."
            except:
                # Fallback to pkill if AppleScript fails (more aggressive)
                try:
                    subprocess.run(["pkill", "-x", app_name], check=True)
                    return f"Force-closed {app_name}."
                except:
                    return f"I couldn't find a running instance of {app_name}."

        elif intent == "switch_app":
            try:
                script = f'tell application "{app_name}" to activate'
                subprocess.run(["osascript", "-e", script], check=True)
                return f"Focusing {app_name}."
            except:
                return f"Switching to {app_name} failed."

        return "App control intent not recognized."
