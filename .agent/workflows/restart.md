---
description: Automatically restart MAX OS backend after structural changes
---

// turbo-all
1. Identify and terminate existing processes on port 8000 and 5173
```
lsof -ti :8000,5173 | xargs kill -9 2>/dev/null || true
```

2. Restart the core backend script
```
./scripts/start_max.sh
```

3. Ensure frontend is running (will auto-refresh if already active)
```
cd frontend && npm run dev
```
