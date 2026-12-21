#!/usr/bin/env python3
"""
Test script for GUI Orchestration capabilities
"""
import time
import asyncio
from core.agent_bus import bus_instance as bus

def test_smart_search():
    """Test the smart search capability"""
    print("🧪 Testing GUI_SMART_SEARCH...")
    
    # Emit the smart search event
    bus.emit("GUI_SMART_SEARCH", {
        "query": "Telegram",
        "app": "App Store",
        "request_id": "test_123"
    }, sender="test_script")
    
    print("✅ Event emitted. Check logs for results.")
    time.sleep(5)  # Wait for processing

def test_find_and_click():
    """Test finding and clicking on text"""
    print("🧪 Testing GUI_FIND_AND_CLICK...")
    
    bus.emit("GUI_FIND_AND_CLICK", {
        "text": "Search",
        "request_id": "test_456"
    }, sender="test_script")
    
    print("✅ Event emitted. Watch for click action.")
    time.sleep(5)

if __name__ == "__main__":
    print("=" * 50)
    print("MAX OS - GUI Orchestrator Test Suite")
    print("=" * 50)
    
    # Wait for bus to stabilize
    print("⏳ Waiting for neural bus to stabilize...")
    time.sleep(2)
    
    # Test 1: Smart Search
    test_smart_search()
    
    print("\n✨ Tests complete! Check backend logs for detailed results.")
