"""Serve the FastAPI demo and mock voice dialogue worker together on loopback.

Do not run this simultaneously with local_demo.py against the same LiveKit server,
because both workers register under the local-tone agent name.
"""

import asyncio
import os
import sys
from pathlib import Path

import uvicorn
from bridge import create_dialogue_server


async def main(server: uvicorn.Server) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
    worker = create_dialogue_server(
        "ws://127.0.0.1:7880",
        os.environ["LIVEKIT_API_KEY"],
        os.environ["LIVEKIT_API_SECRET"],
    )
    ready = asyncio.Event()
    worker.on("worker_registered", lambda *_: ready.set())
    task = asyncio.create_task(worker.run(devmode=True))
    try:
        await asyncio.wait_for(ready.wait(), timeout=30)
        print("Voice dialogue worker registered", flush=True)
        await server.serve()
    finally:
        await worker.aclose()
        await task


if __name__ == "__main__":
    asyncio.run(
        main(
            uvicorn.Server(
                uvicorn.Config(
                    "main:app", host="127.0.0.1", port=8000, access_log=False
                )
            )
        )
    )
