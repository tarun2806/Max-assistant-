import asyncio
import websockets
import sys

async def test_ws():
    uri = "ws://127.0.0.1:8000/ws?token=max_secure_v4_2026"
    try:
        async with websockets.connect(uri) as websocket:
            print("Successfully connected!")
            greeting = await websocket.recv()
            print(f"Received: {greeting}")
    except Exception as e:
        print(f"Failed: {e}")

if __name__ == "__main__":
    asyncio.run(test_ws())
