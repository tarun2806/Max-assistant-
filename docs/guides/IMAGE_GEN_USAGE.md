# 🎨 Image Generation Guide

## Overview
MAX OS v4.5 now supports isolated Image Generation powered by **Pollinations.ai** (default) or configurable API adapters.

## 🛠️ Usage

### 1. Via Voice / Chat
The intent detection system in `LocalNeuralEngine` has been upgraded to recognize art commands.

**Triggers:**
*   "Generate an image of..."
*   "Create a picture of..."
*   "Draw..."
*   "Paint..."

**Example:**
> **User**: "Generate an image of a futuristic city with neon lights."
> **MAX**: "I have generated the image for 'futuristic city with neon lights', Sir. It is saved to your gallery."

### 2. Capabilities (Code Access)

The `ImageGenerationAgent` exposes the `generate_image` capability to other agents (e.g., Cognition).

```json
{
  "name": "generate_image",
  "description": "Create visual art or images based on a description.",
  "parameters": {
    "prompt": "Detailed description",
    "style": "cinematic" 
  }
}
```

### 3. File Location
Generated images are saved to:
`backend/data/generated_images/`

## 🧠 Cognition Agent Integration
The Cognition Agent automatically discovers this capability.

**How it works:**
1.  **User**: "Draw a cat."
2.  **Intent Router**: Detects `GENERATE_IMAGE`.
3.  **Command Agent**: Routes to `ImageGenerationAgent`.
4.  **Agent**: Calls Adapter -> Pollinations API.
5.  **Result**: File saved -> Path returned -> User notified.

## ⚠️ Limitations
*   Requires Internet Access (Pollinations.ai).
*   Generation takes 2-5 seconds depending on network.
*   No NSFW content (Provider filtered).
