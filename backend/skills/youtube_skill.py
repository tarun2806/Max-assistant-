import logging
import re
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.capabilities import capability_manager

# Note: Requires 'youtube-transcript-api'
try:
    from youtube_transcript_api import YouTubeTranscriptApi
    HAS_YT_API = True
except ImportError:
    HAS_YT_API = False

logger = logging.getLogger("YOUTUBE_SKILL")

class YouTubeSkill:
    """
    MAX OS v5.0 YouTube Intelligence Skill
    Responsibility: Extracting transcripts and metadata from YouTube videos for analysis.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("YOUTUBE_TRANSCRIPT", self.handle_transcript)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "get_youtube_transcript",
            "Fetches the transcript/subtitles of a YouTube video given its URL or ID.",
            {"url_or_id": "The YouTube video URL or ID"},
            "YOUTUBE_TRANSCRIPT"
        )

    def handle_transcript(self, payload: Dict[str, Any]):
        url_or_id = payload.get("url_or_id")
        request_id = payload.get("request_id")
        
        if not url_or_id:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Sir, I need a YouTube URL to extract the transcript.",
                "request_id": request_id
            })
            return

        video_id = self._extract_video_id(url_or_id)
        if not video_id:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "That doesn't look like a valid YouTube link, Master.",
                "request_id": request_id
            })
            return

        logger.info(f"📺 YouTube Skill: Fetching transcript for {video_id}")

        if not HAS_YT_API:
             self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "The YouTube intelligence module is partially offline (youtube-transcript-api missing).",
                "request_id": request_id
            })
             return

        try:
            transcript_list = YouTubeTranscriptApi.get_transcript(video_id)
            full_text = " ".join([t['text'] for t in transcript_list])
            
            # Truncate for the chat preview
            preview = full_text[:1000] + ("..." if len(full_text) > 1000 else "")
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I've successfully retrieved the transcript for that video, Sir. Preview:\n\n{preview}",
                "data": {
                    "video_id": video_id,
                    "transcript": full_text
                },
                "request_id": request_id
            })
            
        except Exception as e:
            logger.error(f"❌ YouTube Transcript Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I was unable to retrieve the transcript, Sir. It might be because subtitles are disabled for this video.",
                "request_id": request_id
            })

    def _extract_video_id(self, url_or_id: str) -> str:
        # Regex to handle various YT URL formats
        regex = r'(?:youtube\.com\/(?:[^\/]+\/.+\/|(?:v|e(?:mbed)?)\/|.*[?&]v=)|youtu\.be\/)([^"&?\/\s]{11})'
        match = re.search(regex, url_or_id)
        if match:
            return match.group(1)
        # If it's just the 11 char ID
        if len(url_or_id) == 11:
            return url_or_id
        return None
