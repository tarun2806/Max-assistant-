#!/bin/bash

# MAX OS v3.0 Boot Script
echo "🔥 INITIALIZING MAX OS v3.0 KERNEL..."

# 1. Kill any existing processes on port 8000
lsof -ti :8000 | xargs kill -9 2>/dev/null || true

# 2. Set Python Path
export PYTHONPATH=$PYTHONPATH:$(pwd)/backend

# 3. Start Backend (The Bootloader)
python3 backend/main.py
