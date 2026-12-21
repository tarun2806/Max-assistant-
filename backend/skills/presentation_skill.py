import logging
import os
from typing import Dict, Any, List
from pptx import Presentation
from core.agent_bus import AgentBus
from core.security_manager import SecurityManager

from core.capabilities import capability_manager

logger = logging.getLogger("PRESENTATION_SKILL")

class PresentationSkill:
    """
    MAX OS v4.5 Presentation Skill
    Responsibility: Automatically generate PowerPoint presentations from text or data.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("CREATE_PRESENTATION", self.handle_create_pptx)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "create_presentation",
            "Generates a PowerPoint (.pptx) file from a list of slide contents.",
            {"title": "Presentation title", "slides": "List of slide dicts with 'title' and 'content'"},
            "CREATE_PRESENTATION"
        )

    def handle_create_pptx(self, payload: Dict[str, Any]):
        title = payload.get("title", "Presentation")
        safe_title = os.path.basename(str(title)).replace("..", "").strip() or "Presentation"
        slides = payload.get("slides", [])
        raw_output_path = payload.get("output_path", os.path.expanduser(f"~/Desktop/{safe_title}.pptx"))
        output_path = os.path.expanduser(str(raw_output_path))
        request_id = payload.get("request_id")

        if not SecurityManager.validate_path(output_path, "write"):
            logger.warning("Security Block: Denied presentation write to %s", output_path)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Security protocols prevent me from saving a presentation to that location, Sir.",
                "error": "access_denied",
                "request_id": request_id
            })
            return

        if not slides:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I need some content to create a presentation, Sir.",
                "request_id": request_id
            })
            return

        logger.info(f"📊 Presentation: Creating {title} with {len(slides)} slides.")

        try:
            prs = Presentation()
            
            # Title Slide
            title_slide_layout = prs.slide_layouts[0]
            slide = prs.slides.add_slide(title_slide_layout)
            slide.shapes.title.text = title
            if payload.get("subtitle"):
                slide.placeholders[1].text = payload.get("subtitle")

            # Content Slides
            bullet_slide_layout = prs.slide_layouts[1]
            for s_data in slides:
                slide = prs.slides.add_slide(bullet_slide_layout)
                slide.shapes.title.text = s_data.get("title", "")
                
                content = s_data.get("content", "")
                if isinstance(content, list):
                    tf = slide.placeholders[1].text_frame
                    for line in content:
                        p = tf.add_paragraph()
                        p.text = str(line)
                        p.level = 0
                else:
                    slide.placeholders[1].text = str(content)

            prs.save(output_path)
            logger.info(f"✅ Presentation: Saved to {output_path}")

            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I've generated the presentation '{title}' for you. You can find it on your Desktop.",
                "data": {"path": output_path},
                "request_id": request_id
            })

        except Exception as e:
            logger.error(f"❌ Presentation Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I failed to create the presentation: {str(e)}",
                "request_id": request_id
            })
