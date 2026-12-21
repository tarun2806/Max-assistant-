import os
import pickle
import numpy as np
import logging
import time
from datetime import datetime
from collections import deque
from typing import List, Dict, Any, Optional

logger = logging.getLogger("PREDICTOR")

try:
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.naive_bayes import GaussianNB
    HAS_SKLEARN = True
except ImportError:
    HAS_SKLEARN = False

class SystemPredictor:
    """
    MAX OS Lightweight Predictor
    Predicts user intent based on time and history.
    
    Target: Low Latency, Small Model
    """
    def __init__(self, data_dir="backend/data/ml"):
        self.data_dir = data_dir
        if not os.path.exists(self.data_dir):
            os.makedirs(self.data_dir)
            
        self.history_file = os.path.join(self.data_dir, "interaction_history.json")
        self.model_file = os.path.join(self.data_dir, "intent_model.pkl")
        
        self.enabled = True
        self.history = deque(maxlen=1000) # Keep last 1000 interactions
        self.model = None
        self.label_map = {} # int -> intent string
        
        # Load data if exists
        self._load_history()
        self._load_model()

    def opt_out(self):
        self.enabled = False
        logger.info("🚫 ML: User opted out of analytics.")

    def record_interaction(self, intent: str):
        """Log an event for training."""
        if not self.enabled: return
        
        now = datetime.now()
        # Features: [Hour, DayOfWeek (0-6)]
        # We can add Minute later, but Hour is usually enough for broad patterns
        entry = {
            "timestamp": time.time(),
            "hour": now.hour,
            "minute": now.minute,
            "day": now.weekday(),
            "intent": intent
        }
        self.history.append(entry)
        
        # Auto-train threshold
        if len(self.history) % 10 == 0:
            self._save_history() # Persist
        
        if len(self.history) % 50 == 0 and HAS_SKLEARN:
            self.train()

    def train(self):
        """Train a lightweight model on local history."""
        if not self.enabled or not HAS_SKLEARN or len(self.history) < 10:
            return
            
        logger.info("🧠 ML: Training local prediction model...")
        
        X = []
        y = []
        intents = set()
        
        for h in self.history:
            X.append([h["hour"], h["day"]])
            intents.add(h["intent"])
            y.append(h["intent"])
            
        # Map labels to integers
        unique_intents = sorted(list(intents))
        self.label_map = {i: intent for i, intent in enumerate(unique_intents)}
        reverse_map = {intent: i for i, intent in enumerate(unique_intents)}
        
        y_encoded = [reverse_map[val] for val in y]
        
        try:
            # Random Forest is robust and handles disjoint rules well
            clf = RandomForestClassifier(n_estimators=10, max_depth=5, random_state=42)
            clf.fit(X, y_encoded)
            self.model = clf
            self._save_model()
            logger.info(f"✅ ML: Model trained on {len(X)} events.")
        except Exception as e:
            logger.error(f"❌ ML Training failed: {e}")

    def predict_next(self) -> Optional[str]:
        """Predict the likely next intent right now."""
        if not self.enabled or not self.model or not HAS_SKLEARN:
            return None
            
        now = datetime.now()
        features = [[now.hour, now.weekday()]]
        
        try:
            prediction_idx = self.model.predict(features)[0]
            confidence = np.max(self.model.predict_proba(features))
            
            if confidence > 0.6: # Only return confident predictions
                predicted = self.label_map.get(prediction_idx)
                logger.info(f"🔮 Prediction: User likely wants to '{predicted}' ({confidence:.2f})")
                return predicted
        except Exception:
            return None
        return None

    def _save_history(self):
        import json
        try:
            with open(self.history_file, 'w') as f:
                json.dump(list(self.history), f)
        except: pass

    def _load_history(self):
        import json
        if os.path.exists(self.history_file):
            try:
                with open(self.history_file, 'r') as f:
                    data = json.load(f)
                    self.history = deque(data, maxlen=1000)
            except: pass

    def _save_model(self):
        if self.model:
            with open(self.model_file, 'wb') as f:
                pickle.dump((self.model, self.label_map), f)

    def _load_model(self):
        if os.path.exists(self.model_file):
            try:
                with open(self.model_file, 'rb') as f:
                    self.model, self.label_map = pickle.load(f)
            except: pass
