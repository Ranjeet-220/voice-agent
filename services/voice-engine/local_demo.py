"""Serve the FastAPI demo and D1 worker together on loopback."""

import asyncio
import os
import sys
from pathlib import Path

import uvicorn
from worker import create_server


async def main(server: uvicorn.Server) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
    worker = create_server(
        "ws://127.0.0.1:7880",
        os.environ["LIVEKIT_API_KEY"],
        os.environ["LIVEKIT_API_SECRET"],
        captions=True,
    )
    ready = asyncio.Event()
    worker.on("worker_registered", lambda *_: ready.set())
    task = asyncio.create_task(worker.run(devmode=True))
    try:
        await asyncio.wait_for(ready.wait(), timeout=30)
        print("Tone worker registered", flush=True)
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
