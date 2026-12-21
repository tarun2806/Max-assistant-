# GUI Orchestration Capabilities for MAX OS v5.0

## NEW INTELLIGENT GUI CAPABILITIES

These capabilities allow MAX to intelligently interact with GUI applications by
combining OCR (text detection) with mouse/keyboard automation.

### 1. GUI_SMART_SEARCH
**Purpose**: Automatically find and use search boxes in applications
**Use Case**: "Search for Telegram in App Store"

Event: GUI_SMART_SEARCH
Payload: 
- query: "Telegram" (what to search for)
- app: "App Store" (which application)
- request_id: string

Workflow:
1. Takes screenshot of current screen
2. Uses OCR to find search box (looks for "Search", "Find", etc.)
3. Clicks on search box
4. Types the query
5. Presses Enter

Example LLM Response:
```json
{
  "action": "emit_event",
  "event": "GUI_SMART_SEARCH",
  "payload": {
    "query": "Telegram",
    "app": "App Store"
  }
}
```

### 2. GUI_FIND_AND_CLICK
**Purpose**: Find a UI element by text label and click it
**Use Case**: "Click the Submit button"

Event: GUI_FIND_AND_CLICK
Payload:
- text: "Submit" (text to find)
- request_id: string

Workflow:
1. Screenshot + OCR
2. Finds element containing "Submit"
3. Clicks center of that element

### 3. GUI_FIND_AND_TYPE
**Purpose**: Find a text field and type into it
**Use Case**: "Type my email into the username field"

Event: GUI_FIND_AND_TYPE
Payload:
- field: "Username" OR "Email"
- text: "user@example.com"
- request_id: string

Workflow:
1. Screenshot + OCR
2. Finds text field by label
3. Clicks to focus
4. Selects all (Cmd+A)
5. Types new text

## INTEGRATION WITH COGNITION AGENT

The cognition agent can now plan multi-step GUI interactions:

User: "Search for Telegram in the App Store"

Plan:
1. Open App Store (existing AppSkill)
2. Wait 1 second for app to load
3. GUI_SMART_SEARCH with query="Telegram", app="App Store"
4. Respond to user

User: "Fill out the contact form"

Plan:
1. GUI_FIND_AND_TYPE field="Name", text="John Doe"
2. GUI_FIND_AND_TYPE field="Email", text="john@example.com"
3. GUI_FIND_AND_CLICK text="Submit"

## CAPABILITY REGISTRATION

These capabilities should be automatically exposed to the LLM brain
through the existing capability manager system.
