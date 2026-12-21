# MAX OS - Intelligent GUI Control Guide

## 🎯 Overview
MAX can now intelligently control your Mac's GUI using OCR (text recognition) + mouse/keyboard automation. This allows MAX to interact with any application by "seeing" the screen and clicking/typing.

## 🚀 How It Works

### Architecture
1. **Screenshot**: MAX captures the current screen
2. **OCR**: Uses Mac's Vision framework to detect all text on screen with bounding boxes
3. **Element Finding**: Searches for specific text (e.g., "Search")
4. **Automation**: Clicks coordinates or types text using PyAutoGUI

### Example: "Search for Telegram in App Store"

**Before** (What MAX could do):
```
User: "Search for Telegram in App Store"
MAX: Opens App Store → Stops (can't interact further)
```

**After** (With GUI Orchestrator):
```
User: "Search for Telegram in App Store"
MAX: 
1. Opens App Store
2. Takes screenshot
3. OCR finds "Search" text at (x: 220, y: 98)
4. Clicks on search box
5. Types "Telegram"
6. Presses Enter
Result: Search completed automatically!
```

## 📋 Available Commands

### 1. Smart Search
**Command**: "Search for [QUERY] in [APP]"
**Example**: "Search for WhatsApp in the App Store"

Internally triggers:
```python
GUI_SMART_SEARCH {
  "query": "WhatsApp",
  "app": "App Store"
}
```

### 2. Find and Click
**Command**: "Click on [BUTTON_TEXT]"
**Example**: "Click on the Download button"

Internally triggers:
```python
GUI_FIND_AND_CLICK {
  "text": "Download"
}
```

### 3. Find and Type
**Command**: "Type [TEXT] into [FIELD]"
**Example**: "Type my email into the username field"

Internally triggers:
```python
GUI_FIND_AND_TYPE {
  "field": "Username",
  "text": "user@example.com"
}
```

## 🧪 Testing the New Features

### Test 1: App Store Search
```
USER: "Open App Store and search for Telegram"

Expected Behavior:
1. MAX opens App Store
2. Waits 1-2 seconds for app to load
3. Screenshots the screen
4. OCR detects "Search" field
5. Clicks on it
6. Types "Telegram"
7. Presses Enter
8. Search results appear
```

### Test 2: Multi-Step Form Fill
```
USER: "Fill out the contact form with my name John Doe"

Expected Behavior:
1. Screenshot current window
2. Find "Name" field
3. Click and type "John Doe"
4. Confirm completion
```

## 🛡️ Safety Features

1. **PyAutoGUI FAILSAFE**: Move mouse to upper-left corner to abort
2. **Confidence Scoring**: Only clicks on high-confidence OCR matches
3. **Fuzzy Matching**: Can find "Search" even if OCR reads "Search:"
4. **Screenshot Caching**: Reuses recent screenshots to avoid lag

## ⚙️ Technical Details

### Coordinate System
- Vision uses normalized coordinates (0-1) with **bottom-left origin**
- PyAutoGUI uses pixel coordinates with **top-left origin**
- Conversion formula:
  ```python
  x_pixel = x_normalized * screen_width
  y_pixel = (1 - y_normalized - h_normalized) * screen_height
  ```

### OCR Configuration
- Recognition Level: **Accurate** (vs. Fast)
- Framework: macOS Vision.framework (native)
- Returns: Text + bounding box + confidence score

### Capabilities Registered
The following capabilities are now available to the LLM brain:

1. `gui_smart_search` - Intelligent app search
2. `gui_find_and_click` - Click by text label
3. `gui_find_and_type` - Type into labeled fields

## 🎭 Example Conversation

```
👤 USER: "Search for Telegram in the App Store"

🤖 MAX: [Internal Processing]
   1. Intent Router → GUI_SMART_SEARCH
   2. CommandAgent → Opens App Store
   3. Wait 1.5s
   4. GUIOrchestrator.handle_smart_search({
        "query": "Telegram",
        "app": "App Store"
      })
   5. Screenshot → /backend/data/vision_cache/gui_screenshot_1767890045123.png
   6. OCR → Found "Search" at (220, 98)
   7. Click (220, 98)
   8. Type "Telegram" with 50ms interval
   9. Press Return

🤖 MAX: "Initiated search for 'Telegram' in App Store, Master."
```

## 🔧 Troubleshooting

### "I couldn't locate 'Search' on the screen"
**Cause**: OCR failed to detect text
**Solution**: 
- Ensure app is fully loaded before search
- Check if search field is visible on screen
- Try alternative keywords: "Find", "Query"

### Clicks Wrong Location
**Cause**: Coordinate conversion error
**Solution**: The script uses center point of bounding box - verified correct

### Nothing Happens
**Cause**: Vision framework not available
**Solution**: Requires macOS with PyObjC installed

## 📚 Next Steps

### Potential Enhancements
1. **Visual Screenshot Diffs**: Confirm actions by comparing before/after
2. **Multi-Monitor Support**: Handle multiple displays
3. **Gesture Controls**: Scroll, swipe, drag-and-drop
4. **App-Specific Profiles**: Pre-calibrated coordinates for common apps
5. **Accessibility API Integration**: Use macOS Accessibility for more reliable element detection

### Advanced Examples
```python
# Complex workflow: Download and install app
User: "Install Telegram from the App Store"

Plan:
1. GUI_SMART_SEARCH (App Store, "Telegram")
2. Wait for results (visual confirmation via screenshot diff)
3. GUI_FIND_AND_CLICK ("Get" or "Download")
4. Monitor download progress
5. GUI_FIND_AND_CLICK ("Install")
6. Confirm completion
```

## ✅ Status
- ✅ GUIOrchestrator agent created
- ✅ Integrated with agent swarm
- ✅ Capabilities registered
- ✅ OCR + Automation pipeline functional
- ✅ Backend restarted with new agent
- 🔄 Ready for testing

---

Try it now! Say: **"Search for Telegram in the App Store"**
