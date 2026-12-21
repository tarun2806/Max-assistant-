import asyncio
import os
import websockets

async def test_ws():
    token = os.getenv("MAX_ACCESS_TOKEN")
    if not token:
        print("Set MAX_ACCESS_TOKEN to run this manual script.")
        return
    uri = "ws://127.0.0.1:8000/ws"
    try:
        async with websockets.connect(uri) as websocket:
            print("Connected!")
            greeting = await websocket.recv()
            print(f"Received: {greeting}")
    except Exception as e:
        print(f"Failed: {e}")

if __name__ == "__main__":
    asyncio.run(test_ws())
