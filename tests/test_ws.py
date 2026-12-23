import asyncio
import json
import os
import urllib.request
import websockets


async def main():
    token = os.getenv("MAX_ACCESS_TOKEN")
    if not token:
        print("Set MAX_ACCESS_TOKEN to run this manual WebSocket check.")
        return

    req = urllib.request.Request(
        "http://127.0.0.1:8000/ws/ticket",
        data=b"{}",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Origin": "http://127.0.0.1:5173",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        ticket = json.loads(resp.read().decode("utf-8"))["ticket"]

    uri = f"ws://127.0.0.1:8000/ws?ticket={ticket}"
    async with websockets.connect(uri, origin="http://127.0.0.1:5173") as ws:
        greeting = await ws.recv()
        assert "SYSTEM_STATE" in greeting, f"Unexpected WS greeting: {greeting}"
        print(f"Connected and verified: {greeting}")


if __name__ == "__main__":
    asyncio.run(main())
