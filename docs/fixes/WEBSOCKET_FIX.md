# WebSocket Connection Fix - 2026-01-08

## Problem
WebSocket connections from the frontend were failing with error code 1006 (abnormal closure) and the message:
```
WebSocket connection to 'ws://127.0.0.1:8000/ws?token=max_secure_v4_2026' failed
⚠️ WS: Protocol Error (will auto-reconnect)
🔌 WS: Connection Closed (Code: 1006)
```

## Root Cause
**WebSocket protocol violation**: The server was attempting to send a close frame **before** accepting the WebSocket handshake. According to the WebSocket protocol (RFC 6455), you cannot close a connection that hasn't been established yet.

### Original Code (Incorrect)
```python
async def connect(self, websocket: WebSocket, token: Optional[str] = None):
    """Accepts connection ONLY if token is valid."""
    if token != ACCESS_TOKEN:
        logger.warning(f"⛔ WS: Denied connection attempt with invalid token: {token}")
        await websocket.close(code=4003)  # ❌ CLOSING BEFORE ACCEPTING
        return False
        
    await websocket.accept()  # Never reached if token invalid
```

## Solution Applied

### 1. **Fixed WebSocket Authentication Flow** (`backend/api/http_server.py`)
Changed the connection manager to **accept first, then validate**:

```python
async def connect(self, websocket: WebSocket, token: Optional[str] = None):
    """Accepts connection and then validates token."""
    await websocket.accept()  # ✅ ACCEPT FIRST
    
    if token != ACCESS_TOKEN:
        logger.warning(f"⛔ WS: Denied connection attempt with invalid token: '{token}'")
        await websocket.close(code=4003)
        return False
        
    self.active_connections.append(websocket)
    logger.info("🔌 WS: Client Connected Securely.")
    return True
```

### 2. **Added Explicit Query Parameter Extraction**
Updated the WebSocket endpoint to properly extract the token from query parameters:

```python
from fastapi import Query

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str = Query(None)):
    logger.info(f"🔌 WS: Connection attempt with token: {token}")
    is_allowed = await manager.connect(websocket, token)
```

### 3. **Frontend IPv6 Fix** (Preventive)
Modified both `TacticalHome.jsx` and `Home.jsx` to force `127.0.0.1` instead of `localhost` to avoid potential IPv6 resolution issues on macOS:

```javascript
const getApiBaseUrl = () => {
  const host = typeof window !== 'undefined' ? window.location.hostname : '127.0.0.1';
  // Force 127.0.0.1 for local dev to avoid IPv6 issues on Mac
  return `http://${host === 'localhost' ? '127.0.0.1' : host}:8000`;
};
```

### 4. **Added Debug Logging** (`frontend/src/hooks/useWebSocket.js`)
```javascript
console.log(`🔌 WS: Initializing connection to: ${url}`);
```

## Verification
✅ Python WebSocket test script connects successfully
✅ Backend logs show proper connection flow:
```
🔌 WS: Connection attempt with token: max_secure_v4_2026
🔌 WS: Client Connected Securely.
```

## Key Takeaway
**WebSocket Protocol Rule**: Always `accept()` the WebSocket handshake **before** attempting to `close()` it, even for authentication failures. Send the close frame only after the connection is established.

## Files Modified
- `backend/api/http_server.py` (WebSocket authentication logic)
- `backend/main.py` (host binding - reverted to 0.0.0.0)
- `frontend/src/pages/TacticalHome.jsx` (URL generation)
- `frontend/src/pages/Home.jsx` (URL generation)
- `frontend/src/hooks/useWebSocket.js` (debug logging)
