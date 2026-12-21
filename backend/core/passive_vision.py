import cv2
import numpy as np
import time
import logging
from typing import Dict, Any, List, Optional

logger = logging.getLogger("PASSIVE_VISION")

class PassiveVisionController:
    """
    MAX OS Passive Vision Controller
    Handles low-frequency, low-resource perception loops.
    
    Features:
    - Motion Detection (avoid expensive inference on static scenes)
    - Throttled Event Emission (don't spam 'person detected' every frame)
    - Lightweight state tracking
    """
    def __init__(self):
        self.last_frame = None
        self.last_semantic_event = {} # object -> timestamp
        self.motion_threshold = 5000 # Pixel difference threshold
        self.semantic_cooldown = 10.0 # Seconds before re-announcing same object
    
    def detect_motion(self, frame) -> bool:
        """
        Returns True if significant motion is detected compared to last frame.
        Uses lightweight grayscale differencing.
        """
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (21, 21), 0)
        
        if self.last_frame is None:
            self.last_frame = gray
            return True # Always process first frame
            
        # Compute difference
        frame_delta = cv2.absdiff(self.last_frame, gray)
        thresh = cv2.threshold(frame_delta, 25, 255, cv2.THRESH_BINARY)[1]
        
        # Dilate to fill holes
        thresh = cv2.dilate(thresh, None, iterations=2)
        
        # Find contours
        contours, _ = cv2.findContours(thresh.copy(), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        
        significant_motion = False
        for c in contours:
            if cv2.contourArea(c) > self.motion_threshold:
                significant_motion = True
                break
                
        if significant_motion:
            self.last_frame = gray
            
        return significant_motion

    def summarize_inference(self, detections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Filters YOLO detections to emit only 'new' or 'significant' events.
        Prevents event spamming.
        """
        current_time = time.time()
        events_to_emit = []
        
        detected_objects = set()
        
        for det in detections:
            obj_name = det['object']
            detected_objects.add(obj_name)
            
            last_seen = self.last_semantic_event.get(obj_name, 0)
            
            # Emit if haven't seen in X seconds
            if current_time - last_seen > self.semantic_cooldown:
                event = {
                    "type": "OBJECT_DETECTED",
                    "object": obj_name,
                    "confidence": det['confidence'],
                    "timestamp": current_time
                }
                events_to_emit.append(event)
                self.last_semantic_event[obj_name] = current_time
                
        # Optional: Logic for "Object Left" could go here if needed
        
        return events_to_emit

    def should_run_inference(self, frame) -> bool:
        """Gatekeeper function: Should we run expensive YOLO?"""
        return self.detect_motion(frame)
