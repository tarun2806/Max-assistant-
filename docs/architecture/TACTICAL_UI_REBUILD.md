# MAX OS - Tactical UI Complete Rebuild Plan

## ✅ Completed Files
1. `/frontend/src/styles/tactical-theme.css` - Global theme & design system
2. `/frontend/src/pages/TacticalHome.jsx` - Main layout container
3. `/frontend/src/pages/TacticalHome.css` - Layout grid styles
4. `/frontend/src/components/tactical/TopBar.jsx` - Top navigation
5. `/frontend/src/components/tactical/TopBar.css` - TopBar styles

## 📝 Remaining Components (To Create)

### Left Panel Components
- `LeftPanel.jsx` - Container for video feed + metrics
- `LeftPanel.css`
- `VisualInput.jsx` - Video feed placeholder/camera
- `SystemMetrics.jsx` - CPU, GPU, temp, network stats

### Center Panel Components
- `CenterPanel.jsx` - Core system container
- `CenterPanel.css`
- `NeuralOrb.jsx` - Animated particle orb visualization
- `NeuralOrb.css`

### Right Panel Components
- `RightPanel.jsx` - Transcript container
- `RightPanel.css`
- `TranscriptMessage.jsx` - Individual message bubble
- `TranscriptMessage.css`

### Bottom Bar Components
- `BottomBar.jsx` - Control buttons
- `BottomBar.css`

## 🔧 Integration Steps
1. Update `/frontend/src/App.jsx` to use `TacticalHome`
2. Ensure all WebSocket hooks remain connected
3. Map existing state to new components
4. Test all interactions

## 🎨 Design Specifications
- Color: Dark industrial theme (browns, oranges)
- Typography: Monospace for data, Sans for UI
- Layout: Fixed 3-panel grid
- Orb: Particle system with ~1000 dots
- Metrics: Real-time CPU/GPU/Network bars
- Transcript: Chat bubbles with timestamps

## Next: Creating all remaining files...
