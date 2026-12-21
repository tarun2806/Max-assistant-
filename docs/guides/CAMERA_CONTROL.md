# Camera Control Commands - MAX OS

## ✨ Feature: Voice/Text Camera Control

You can now control the camera using voice or text commands!

## 📋 Supported Commands

### Turn Camera ON:
- "Turn on camera"
- "Enable camera"
- "Start camera"
- "Activate camera"
- "Open camera"

### Turn Camera OFF:
- "Turn off camera"
- "Disable camera"
- "Stop camera"
- "Deactivate camera"
- "Close camera"

## 🎬 How It Works

### Example Conversation:

```
👤 YOU: "Turn on the camera"

🤖 MAX: [Internal Processing]
   1. CommandAgent receives CAMERA_CONTROL event
   2. Emits START_VISION to VisionAgent
   3. Emits UI_CAMERA_CONTROL to frontend
   4. Frontend toggles camera state
   5. Camera activates with visual feed

🤖 MAX: "Camera activated, Sir. Visual processing online."
```

```
👤 YOU: "Turn off camera"

🤖 MAX: [Internal Processing]
   1. CommandAgent receives CAMERA_CONTROL event
   2. Emits STOP_VISION to VisionAgent
   3. Emits UI_CAMERA_CONTROL to frontend
   4. Frontend stops camera stream
   5. Camera deactivated

🤖 MAX: "Camera deactivated, Sir."
```

## 🔧 Technical Implementation

### Backend (`command_agent.py`)
```python
def handle_camera_control(self, payload):
    action = payload.get("action")
    
    if action in ["on", "start", "enable"]:
        self.bus.emit("START_VISION", {...})
        self.bus.emit("UI_CAMERA_CONTROL", {"action": "on"})
        # Responds: "Camera activated, Sir."
        
    elif action in ["off", "stop", "disable"]:
        self.bus.emit("STOP_VISION", {...})
        self.bus.emit("UI_CAMERA_CONTROL", {"action": "off"})  
        # Responds: "Camera deactivated, Sir."
```

### Frontend (`Home.jsx`)
```javascript
case 'UI_CAMERA_CONTROL':
    if (payload.action === 'on' && !isCameraActive) {
        toggleCamera(); // Activates camera
    } else if (payload.action === 'off' && isCameraActive) {
        toggleCamera(); // Deactivates camera
    }
    break;
```

## 🎯 Capabilities Registered

The LLM brain can now use the `control_camera` capability:

```json
{
  "capability": "control_camera",
  "description": "Turns the camera on or off for visual processing.",
  "parameters": {
    "action": "Either 'on', 'off', 'start', 'stop', 'enable', or 'disable'"
  },
  "event": "CAMERA_CONTROL"
}
```

## 🔗 Integration Points

1. **CommandAgent** - Handles camera control commands
2. **VisionAgent** - Starts/stops object detection
3. **Frontend (Home.jsx)** - Toggles camera hardware
4. **AgentBus** - Routes control events

## ✅ Status

- ✅ Backend camera control capability added
- ✅ Frontend event listener implemented
- ✅ Capability registered with LLM
- ✅ Vision agent integration complete
- ✅ System restarted and verified

## 🧪 Test Commands

Try these now:
1. "Turn on the camera"
2. "Enable visual processing"
3. "Activate camera"
4. "Turn off camera"
5. "Stop the camera"

## 🎁 Benefits

- **Hands-free control**: No need to click camera button
- **Voice-first**: Natural language interface
- **Integrated**: Works with vision processing pipeline
- **Smart**: Backend can auto-enable camera when needed
- **Flexible**: Multiple command variations supported

---

**🎉 You can now say "Turn on camera" and MAX will activate it!**
