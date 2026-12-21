import json
import time
import os
import requests
from typing import List, Dict

# Dependency Handling
try:
    import cv2
    import numpy as np
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False

class VisionServer:
    """
    MAX OS ORCHESTRATOR - High-Fidelity Vision Module
    -------------------------------------------
    Uses OpenCV DNN + YOLOv8 (ONNX) for Python 3.14 stability.
    """
    
    def __init__(self):
        self.camera_index = 0
        self.status = "online" if CV2_AVAILABLE else "offline"
        self.model = None
        self.classes = [
            "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat",
            "traffic light", "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat",
            "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe", "backpack",
            "umbrella", "handbag", "tie", "suitcase", "frisbee", "skis", "snowboard", "sports ball",
            "kite", "baseball bat", "baseball glove", "skateboard", "surfboard", "tennis racket",
            "bottle", "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple",
            "sandwich", "orange", "broccoli", "carrot", "hot dog", "pizza", "donut", "cake",
            "chair", "couch", "potted plant", "bed", "dining table", "toilet", "tv", "laptop",
            "mouse", "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
            "refrigerator", "book", "clock", "vase", "scissors", "teddy bear", "hair drier", "toothbrush"
        ]
        
        if CV2_AVAILABLE:
            # Lazy load the engine only when needed (Fix 5)
            self.net = None
            print("👁️ Vision MCP: Neural Engine Ready (Lazy Mode)")
        else:
            print("👁️ Vision MCP: OpenCV Missing.")

    def _initialize_neural_engine(self):
        """Loads the pre-trained ONNX model (YOLOv5n - ultra compatible)"""
        base_dir = os.path.dirname(os.path.abspath(__file__))
        model_path = os.path.join(base_dir, "yolov5n.onnx")
        
        # Stable URL for YOLOv5n (High compatibility with OpenCV DNN)
        url = "https://github.com/ultralytics/yolov5/releases/download/v7.0/yolov5n.onnx"
        
        should_download = not os.path.exists(model_path)
        if not should_download:
            file_size = os.path.getsize(model_path)
            if file_size < 1000000:
                print(f"👁️ Vision MCP: Existing model file is too small ({file_size} bytes). Redownloading...")
                should_download = True

        if should_download:
            print(f"👁️ Vision MCP: Downloading YOLOv5 Neural Weights from {url}...")
            try:
                r = requests.get(url, stream=True, timeout=60)
                r.raise_for_status()
                with open(model_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        f.write(chunk)
                print("👁️ Vision MCP: Weights Downloaded Successfully.")
            except Exception as e:
                print(f"👁️ Vision MCP: Download Failed: {e}")
                return

        try:
            self.net = cv2.dnn.readNetFromONNX(model_path)
            self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
            self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
            print("👁️ Vision MCP: Neural Engine Initialized (YOLOv5 Mode).")
        except Exception as e:
            print(f"👁️ Vision MCP: Engine Load Error: {e}")
            if os.path.exists(model_path):
                os.remove(model_path)

    def capture_and_analyze(self) -> Dict[str, any]:
        """Snaps a photo from the camera and analyzes it"""
        if not CV2_AVAILABLE:
            return {"error": "OpenCV not installed."}

        cap = cv2.VideoCapture(self.camera_index)
        if not cap.isOpened():
            return {"error": "Camera hardware locked or missing."}
            
        ret, frame = cap.read()
        cap.release()
        
        if not ret:
            return {"error": "Buffer stream empty."}

        return self.analyze_image_frame(frame)

    def analyze_image_bytes(self, image_bytes: bytes) -> Dict[str, any]:
        """Analyzes an image provided as raw bytes (from frontend)"""
        if not CV2_AVAILABLE:
            return {"error": "OpenCV not installed."}

        nparr = np.frombuffer(image_bytes, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        
        if frame is None:
            return {"error": "Failed to decode image bytes."}
            
        return self.analyze_image_frame(frame)

    def analyze_image_frame(self, frame) -> Dict[str, any]:
        """Core analysis logic shared by camera and byte inputs"""
        if self.net is None:
            self._initialize_neural_engine()
            if self.net is None:
                return {"error": "Failed to initialize vision engine."}

        # --- 1. PREPROCESSING ---
        frame_proc = cv2.convertScaleAbs(frame, alpha=1.2, beta=20)
        brightness = frame_proc.mean()
        
        # --- 2. YOLOv5 INFERENCE ---
        detected = []
        confidences = []
        
        try:
            # YOLOv5 expects 640x640 input with 1/255 normalization
            blob = cv2.dnn.blobFromImage(frame_proc, 1/255.0, (640, 640), swapRB=True, crop=False)
            self.net.setInput(blob)
            outputs = self.net.forward()
            
            predictions = outputs[0]
            for row in predictions:
                obj_conf = row[4]
                if obj_conf > 0.4:
                    class_scores = row[5:]
                    class_id = class_scores.argmax()
                    class_conf = class_scores[class_id]
                    
                    if class_conf > 0.4:
                        label = self.classes[class_id]
                        if label not in detected:
                            detected.append(label)
                            confidences.append(float(class_conf * obj_conf))
        except Exception as e:
            print(f"Inference Error: {e}")

        # Simple report
        vision_report = "shining" if brightness > 150 else "dim"
        if brightness < 50: vision_report = "dark"

        return {
            "status": "success",
            "detected_objects": detected if detected else ["nothing specific"],
            "confidences": confidences,
            "brightness": float(brightness),
            "report": vision_report,
            "resolution": f"{frame.shape[1]}x{frame.shape[0]}",
            "timestamp": time.time()
        }

# Singleton
vision_service = VisionServer()
