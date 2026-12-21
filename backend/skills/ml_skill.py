import logging
import numpy as np
import pandas as pd
from typing import Dict, Any, List
from core.agent_bus import AgentBus
from core.capabilities import capability_manager
try:
    from sklearn.linear_model import LinearRegression
    from sklearn.ensemble import RandomForestRegressor
    HAS_SKLEARN = True
except ImportError:
    HAS_SKLEARN = False

logger = logging.getLogger("ML_SKILL")

class MLSkill:
    """
    MAX OS v4.5 Machine Learning Skill
    Responsibility: Utilize machine learning for predictive analysis and personalized interactions.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("PERFORM_PREDICTION", self.handle_prediction)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "predict_trend",
            "Performs time-series predictive analysis on a list of numerical values.",
            {"data": "List of numerical values to analyze"},
            "PERFORM_PREDICTION"
        )

    def handle_prediction(self, payload: Dict[str, Any]):
        data = payload.get("data") # Expected list of values or dict
        request_id = payload.get("request_id")
        
        if not HAS_SKLEARN:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Machine Learning libraries are not fully initialized, Sir.",
                "request_id": request_id
            })
            return

        if not data:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I need data to perform predictive analysis, Sir.",
                "request_id": request_id
            })
            return

        logger.info(f"🧠 ML: Performing prediction on data of length {len(data)}")

        try:
            # Simplified Predictive Analysis (e.g., Linear Trend)
            # Assuming data is a list of [x, y] or just [y] values
            if isinstance(data, list):
                if all(isinstance(i, (int, float)) for i in data):
                    # Time series prediction
                    X = np.array(range(len(data))).reshape(-1, 1)
                    y = np.array(data)
                    
                    model = LinearRegression()
                    model.fit(X, y)
                    
                    next_val = float(model.predict([[len(data)]])[0])
                    trend = "increasing" if model.coef_[0] > 0 else "decreasing"
                    
                    response_text = f"Based on the data, the trend is {trend}. The next predicted value is approximately {next_val:.2f}."
                else:
                    response_text = "I received the data, but it's not in a format I can analyze yet. I'm working on expanding my ML models."
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": response_text,
                "data": {"predicted_value": next_val if 'next_val' in locals() else None},
                "request_id": request_id
            })

        except Exception as e:
            logger.error(f"❌ ML Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"I couldn't complete the predictive analysis: {str(e)}",
                "request_id": request_id
            })
